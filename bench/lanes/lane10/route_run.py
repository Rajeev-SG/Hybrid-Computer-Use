"""Run a compiled route through the four tiers, in order, for every step.

Tiers (hcu/osworld/replay.py: TieredRunner tries them in this order and accepts a tier only when
the step's post-condition holds):

  ax      the step's ax_target, looked up in the live AX tree; its centre is clicked (GUI click).
  route   the step's keyboard actions (GUI keypress, type, wait) and AX act actions (activate, wait).
  visual  the step's template (cut from the recorded screenshot) matched in a fresh screenshot
          by normalised cross-correlation; the match centre is clicked.
  model   the one step is handed to claude-haiku-5-5 with the AX and GUI tools, which performs it
          and replies STEP_DONE. The model never sees the rest of the route.

Each tier attempt is timed. The executor records the tier and the detail for every step.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

from bench.lanes.lane10.compile_route import substitute
from bench.realrun.run_real import (MODEL_ID, SYSTEM_PROMPT, TOOL_NAMES, Mcp, dx, mcp_config)
from bench.lanes.lane10.desktop_ax import SCREEN_SIZE, AXError, cli_observe
from hcu.osworld.replay import Target, TieredRunner, center, resolve, screen_to_image

LANE = Path(__file__).resolve().parent
COMPILED = LANE / "compiled"
MATCH_THRESHOLD = 0.9
MODEL_STEP_SECONDS = 120
MODEL_PROMPT = """You are performing one step of a desktop task. Do only this step, then stop.

Task the user gave: {task}
Step to do now: {step}

Use the AX and GUI tools. Take a screenshot first if you need to see the screen. Do not do anything
beyond this step. When the step is done, reply with the single word STEP_DONE."""


def image_from_reply(result: dict) -> np.ndarray | None:
    for block in result.get("content", []):
        if isinstance(block, dict) and block.get("type") == "image" and block.get("data"):
            buf = np.frombuffer(base64.b64decode(block["data"]), dtype=np.uint8)
            return cv2.imdecode(buf, cv2.IMREAD_COLOR)
    return None


class RouteExecutor:
    def __init__(self, container: str, mcp: Mcp, enabled: set[str], task_prompt: str):
        self.container = container
        self.mcp = mcp
        self.enabled = enabled
        self.task_prompt = task_prompt
        self.image_size: tuple[int, int] | None = None
        self.attempts: list[dict] = []  # one entry per tier attempt, in order
        self.model_tokens = {"input": 0, "output": 0, "calls": 0}
        self.step_index = -1
        self.step_id = ""

    # --- MCP helpers --------------------------------------------------------------------
    def call(self, name: str, args: dict) -> tuple[bool, str, dict]:
        reply = self.mcp.call({"jsonrpc": "2.0", "id": self.mcp._next(), "method": "tools/call",
                               "params": {"name": name, "arguments": args}})
        result = reply.get("result", {}) if isinstance(reply, dict) else {}
        ok = bool(result) and not result.get("isError") and "error" not in reply
        text = " ".join(b.get("text", "") for b in result.get("content", [])
                        if isinstance(b, dict) and b.get("type") == "text")
        return ok, text, result

    def screenshot(self) -> np.ndarray | None:
        ok, _, result = self.call("GUI", {"actions": [{"type": "screenshot"}]})
        img = image_from_reply(result)
        if img is not None and self.image_size is None:
            self.image_size = (img.shape[1], img.shape[0])
        return img

    def ensure_size(self) -> tuple[int, int]:
        if self.image_size is None:
            self.screenshot()
        return self.image_size or (1229, 768)

    def record(self, tier: str, ok: bool, detail: str, ms: float) -> None:
        self.attempts.append({"step": self.step_id, "tier": tier, "ok": ok,
                              "detail": detail[:200], "ms": round(ms, 1)})

    # --- TieredRunner interface ------------------------------------------------------------
    def available(self, tier: str, step: dict) -> bool:
        if tier not in self.enabled:
            return False
        if tier == "ax":
            target = step.get("ax_target") or {}
            return bool(target.get("role")) and bool(target.get("name")) and "{" not in str(target.get("name"))
        if tier == "route":
            return "keys" in step or "ax_act" in step
        if tier == "visual":
            return "template" in step and self._template_path(step) is not None
        if tier == "model":
            return True
        return False

    def _template_path(self, step: dict) -> Path | None:
        """The template inside the route's directory, or None if the path escapes it."""
        root = (self.route_dir / "templates").resolve()
        path = (self.route_dir / step["template"]).resolve()
        if path.parent != root or not path.exists():
            return None
        return path

    def try_ax(self, step: dict) -> tuple[bool, str]:
        t0 = time.perf_counter()
        target_json = step["ax_target"]
        target = Target.from_json(target_json)
        try:
            elements = cli_observe(self.container, target.app)
        except AXError as exc:
            ok, detail = False, str(exc)[:160]
            self.record("ax", ok, detail, (time.perf_counter() - t0) * 1000)
            return ok, detail
        bounds = resolve(elements, target)
        if bounds is None:
            ok, detail = False, f"not in AX tree: {target.role} {target.name!r}"
        else:
            img = self.ensure_size()
            c = center(bounds)
            p = screen_to_image(c.x, c.y, img, SCREEN_SIZE)
            kind = target_json.get("action", "click")
            ok, text, _ = self.call("GUI", {"actions": [{"type": kind, "x": round(p.x), "y": round(p.y)}]})
            detail = f"{kind} at ({round(p.x)},{round(p.y)}) {text[:80]}"
        self.record("ax", ok, detail, (time.perf_counter() - t0) * 1000)
        return ok, detail

    def try_route(self, step: dict) -> tuple[bool, str]:
        t0 = time.perf_counter()
        ok, detail = True, ""
        if step.get("ax_act"):
            ok, text, _ = self.call("AX", {"mode": "act", "actions": step["ax_act"], "observe": "none"})
            detail += f"ax_act:{ok} {text[:60]} "
        if not any(a.get("type") != "wait" for a in step.get("keys", [])) and not step.get("ax_act"):
            ok = False  # a step with nothing but waits has no effect, so it cannot succeed
            detail = "no keyboard or AX action in step"
        if ok and step.get("keys"):
            ok, text, _ = self.call("GUI", {"actions": step["keys"]})
            # A keypress or type step that reports no emitted input did nothing in the app.
            needs_input = any(a.get("type") in ("keypress", "type") for a in step["keys"])
            if needs_input and '"input_emitted":false' in text.replace(" ", ""):
                ok = False
            detail += f"keys:{ok} {text[:60]}"
        self.record("route", ok, detail, (time.perf_counter() - t0) * 1000)
        return ok, detail

    def try_visual(self, step: dict) -> tuple[bool, str]:
        t0 = time.perf_counter()
        shot = self.screenshot()
        path = self._template_path(step)
        template = cv2.imread(str(path)) if path else None
        if shot is None or template is None:
            ok, detail = False, "no screenshot or template"
        else:
            scores = cv2.matchTemplate(shot, template, cv2.TM_CCOEFF_NORMED)
            _, best, _, loc = cv2.minMaxLoc(scores)
            if best < MATCH_THRESHOLD:
                ok, detail = False, f"best match {best:.2f} below {MATCH_THRESHOLD}"
            else:
                x = loc[0] + template.shape[1] // 2
                y = loc[1] + template.shape[0] // 2
                ok, text, _ = self.call("GUI", {"actions": [{"type": "click", "x": int(x), "y": int(y)}]})
                detail = f"match {best:.2f} click ({x},{y}) {text[:60]}"
        self.record("visual", ok, detail, (time.perf_counter() - t0) * 1000)
        return ok, detail

    def try_model(self, step: dict) -> tuple[bool, str]:
        t0 = time.perf_counter()
        exe = shutil.which("claude")
        if not exe:
            raise RuntimeError("claude CLI not found on PATH")
        prompt = MODEL_PROMPT.format(task=self.task_prompt, step=step["desc"])
        try:
            proc = subprocess.run([exe, "-p", prompt, "--model", MODEL_ID, "--output-format", "json",
                               "--system-prompt", SYSTEM_PROMPT, "--strict-mcp-config",
                               "--mcp-config", mcp_config(self.container),
                               "--allowedTools", ",".join(TOOL_NAMES), "--tools", "",
                               "--disable-slash-commands",
                               "--no-session-persistence"],
                                  capture_output=True, text=True, timeout=MODEL_STEP_SECONDS)
            env = json.loads(proc.stdout)
        except (subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            env = {"is_error": True, "result": f"model step failed: {type(exc).__name__}"}
        usage = env.get("usage") or {}
        self.model_tokens["input"] += (usage.get("input_tokens") or 0)
        self.model_tokens["output"] += (usage.get("output_tokens") or 0)
        self.model_tokens["calls"] += 1
        ok = not env.get("is_error") and "STEP_DONE" in str(env.get("result", ""))
        detail = str(env.get("result", ""))[:120]
        self.record("model", ok, detail, (time.perf_counter() - t0) * 1000)
        return ok, detail

    def post(self, step: dict) -> bool:
        check = step.get("post")
        if not check or "window" not in check:
            return True
        ok, text, _ = self.call("AX", {"mode": "apps"})
        return ok and check["window"] in text


def run_route(container: str, route_path: Path, enabled: set[str], params_override: dict | None = None) -> dict:
    """One pass over a compiled route. Returns per-step outcomes and timings."""
    route = json.loads(route_path.read_text())
    params = {**route.get("params", {}), **(params_override or {})}
    steps = [substitute(s, params) for s in route["steps"]]
    mcp = Mcp(container)
    try:
        executor = RouteExecutor(container, mcp, enabled, route["instruction"])
        executor.route_dir = route_path.parent / route["task"]
        t0 = time.perf_counter()
        outcomes = []
        for index, step in enumerate(steps):
            executor.step_index, executor.step_id = index, step["id"]
            before = len(executor.attempts)
            outcome = TieredRunner(executor).run([step])[0]
            outcome.index = index
            outcomes.append({"id": step["id"], "tier": outcome.tier, "ok": outcome.ok,
                             "tried": list(outcome.tried), "detail": outcome.detail[:200],
                             "attempts": executor.attempts[before:]})
            if not outcome.ok:
                break
        wall = (time.perf_counter() - t0) * 1000
    finally:
        mcp.close()
    all_ok = len(outcomes) == len(steps) and all(o["ok"] for o in outcomes)
    return {"ok": all_ok, "wall_ms": round(wall, 1), "steps": outcomes,
            "model_tokens": executor.model_tokens}
