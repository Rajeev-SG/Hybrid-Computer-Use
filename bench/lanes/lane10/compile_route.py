"""Compile one recorded Haiku trace into a parameterised route. One Haiku call per task.

    LANE10_SCRATCH=/tmp/lane10-scratch uv run --with opencv-python-headless --with numpy \\
        python -m bench.lanes.lane10.compile_route --tasks all

The model gets the task instruction and the trace, and returns a JSON route. The route is
checked against the desktop-only rules below before it is written to bench/lanes/lane10/compiled.
Visual templates are cut here from the trace's screenshot around each coordinate click, so no
step is written by hand.

Route step fields (each optional, at least one of keys / ax_act / ax_target / click_call):
  keys        GUI actions: keypress, type, wait (keyboard route)
  ax_act      AX act actions: activate (window by title), wait (window appears)
  ax_target   AX element {app, role, name, ordinal, action} resolved in the live tree (AX tier)
  click_call  trace call index of a coordinate click; click_xy is its point in screenshot pixels
              (visual tier: the template is cut from that call's screenshot)
  post        {"window": substring} checked in the AX app list after the step, or null
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import cv2

from bench.realrun.run_real import TASKS

LANE = Path(__file__).resolve().parent
COMPILED = LANE / "compiled"
SCRATCH = Path(os.environ.get("LANE10_SCRATCH", "/tmp/lane10-scratch"))
MODEL_ID = "claude-haiku-5-5"
TEMPLATE_W, TEMPLATE_H = 80, 40
ALLOWED_KEYS = {"keypress", "type", "wait"}
ALLOWED_AX_ACT = {"activate", "wait"}
STEP_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")
FORBIDDEN_FIELDS = {"command", "argv", "launch", "shell", "path", "file", "route"}

PROMPT = """You compile a recorded desktop run into a reusable route for the same task.

TASK INSTRUCTION (the model saw only this):
{instruction}

TRACE of the run that completed the task. Each call has an index i, the tool (AX or GUI), its input,
and the start of its result text. A GUI click's x and y are screenshot pixels. "frame" is the
screenshot that was current before the call, or null.
{trace}

Return ONLY one JSON object, no prose, with this shape:
{{"params": {{"name": "value"}}, "steps": [
  {{"id": "s1", "desc": "what the step does",
    "keys": [{{"type": "keypress", "keys": ["CTRL", "A"]}}, {{"type": "type", "text": "{{new_name}}"}}, {{"type": "wait"}}],
    "ax_act": [{{"type": "activate", "title": "window title substring"}}],
    "ax_target": {{"app": "thunar", "role": "...", "name": "...", "ordinal": 0, "action": "click"}},
    "click_call": 12, "click_xy": [737, 745],
    "post": {{"window": "Documents"}}}}
]}}

Rules:
1. Every step must act on the desktop the way a person would: GUI keypress or type actions, or AX act actions. Never emit a shell command, a file write, a command-line launch, or any action a person could not do by typing or clicking in the app.
2. Prefer "keys" and "ax_act". Use "ax_target" only when the trace shows the element's name in an AX result. Use "click_call" and "click_xy" only for a click that has no keyboard or AX equivalent.
3. Put values that come from the instruction into "params" and refer to them as {{name}} in the steps, so the route is reusable.
4. Keep a step to one observable change. Use "post" with a window substring only when a window title changes.
5. Use only these GUI action types: keypress (keys like CTRL, A, ENTER, ESCAPE, F2, TAB, HOME, DOWN, RIGHT), type (text), wait. Do not use click in "keys".
6. Leave out steps that only observe the screen or that failed in the trace.
"""


def compact_trace(trace: dict) -> str:
    lines = []
    for call in trace["calls"]:
        lines.append(json.dumps({"i": call["i"], "tool": call["name"], "input": call["input"],
                                 "ok": call.get("ok"), "result": (call.get("text") or "")[:300],
                                 "frame": call.get("frame")}, ensure_ascii=False))
    return "\n".join(lines)


def run_haiku(prompt: str) -> tuple[str, dict, float]:
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("claude CLI not found on PATH")
    t0 = time.perf_counter()
    proc = subprocess.run([exe, "-p", prompt, "--model", MODEL_ID, "--output-format", "json",
                           "--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                           "--disable-slash-commands", "--no-session-persistence"],
                          capture_output=True, text=True, timeout=900)
    wall = time.perf_counter() - t0
    envelope = json.loads(proc.stdout)
    if envelope.get("is_error"):
        raise RuntimeError(f"compile call failed: {str(envelope.get('result'))[:200]}")
    return envelope["result"], envelope.get("usage", {}), wall


def parse_route(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object in compile output")
    return json.loads(text[start:end + 1])


def validate(route: dict) -> None:
    steps = route.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("route has no steps")
    ids = set()
    for step in steps:
        if FORBIDDEN_FIELDS & set(step):
            raise ValueError(f"step {step.get('id')}: forbidden field {sorted(FORBIDDEN_FIELDS & set(step))}")
        if not isinstance(step.get("id"), str) or not STEP_ID.fullmatch(step["id"]):
            raise ValueError(f"step id {step.get('id')!r} is not a plain identifier")
        if step.get("id") in ids:
            raise ValueError(f"duplicate step id {step.get('id')}")
        ids.add(step.get("id"))
        if not any(k in step for k in ("keys", "ax_act", "ax_target", "click_call")):
            raise ValueError(f"step {step.get('id')} has no tier")
        acts = [k for k in step.get("keys", []) if k.get("type") != "wait"]
        has_target = bool(step.get("ax_target", {}).get("role")) if "ax_target" in step else False
        if not (acts or step.get("ax_act") or has_target or "click_call" in step):
            raise ValueError(f"step {step.get('id')} does nothing but wait")
        for action in step.get("keys", []):
            if action.get("type") not in ALLOWED_KEYS:
                raise ValueError(f"step {step['id']}: key action {action.get('type')!r} not allowed")
        for action in step.get("ax_act", []):
            if action.get("type") not in ALLOWED_AX_ACT:
                raise ValueError(f"step {step['id']}: ax action {action.get('type')!r} not allowed")
        if "ax_target" in step and step["ax_target"].get("action", "click") not in ("click", "double_click"):
            raise ValueError(f"step {step['id']}: ax action not allowed")


def substitute(value, params: dict):
    if isinstance(value, str):
        for key, val in params.items():
            value = value.replace("{" + key + "}", str(val))
        return value
    if isinstance(value, list):
        return [substitute(v, params) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, params) for k, v in value.items()}
    return value


def cut_templates(route: dict, trace: dict, task_id: str) -> None:
    out_dir = COMPILED / task_id / "templates"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    by_index = {c["i"]: c for c in trace["calls"]}
    for step in route["steps"]:
        step.pop("template", None)
        if "click_call" not in step or "click_xy" not in step:
            continue
        call = by_index.get(step["click_call"])
        if not call or call.get("frame") is None:
            continue
        frames = sorted(Path(trace["frames_dir"]).glob(f"{call['frame']:03d}.*"))
        if not frames:
            continue
        img = cv2.imread(str(frames[0]))
        x, y = step["click_xy"]
        h, w = img.shape[:2]
        left = max(0, min(w - TEMPLATE_W, int(x) - TEMPLATE_W // 2))
        top = max(0, min(h - TEMPLATE_H, int(y) - TEMPLATE_H // 2))
        crop = img[top:top + TEMPLATE_H, left:left + TEMPLATE_W]
        name = f"{step['id']}.png"
        target = (out_dir / name).resolve()
        if target.parent != out_dir.resolve():
            raise ValueError(f"template path escapes {out_dir}")
        cv2.imwrite(str(target), crop)
        step["template"] = f"templates/{name}"
        step["template_origin"] = [left, top]


def compile_task(task: dict) -> dict:
    trace = json.loads((SCRATCH / task["id"] / "trace.json").read_text())
    if not trace["check"].get("pass"):
        raise RuntimeError(f"{task['id']}: recorded trace did not pass its check")
    prompt = PROMPT.format(instruction=task["prompt"], trace=compact_trace(trace))
    text, usage, wall = run_haiku(prompt)
    route = parse_route(text)
    validate(route)
    route.setdefault("params", {})
    cut_templates(route, trace, task["id"])
    route["task"] = task["id"]
    route["instruction"] = task["prompt"]
    route["compile"] = {"model": MODEL_ID, "seconds": round(wall, 2),
                        "input_tokens": usage.get("input_tokens"),
                        "output_tokens": usage.get("output_tokens"),
                        "cache_read_tokens": usage.get("cache_read_input_tokens"),
                        "cache_write_tokens": usage.get("cache_creation_input_tokens"),
                        "trace_calls": len(trace["calls"])}
    COMPILED.mkdir(parents=True, exist_ok=True)
    (COMPILED / f"{task['id']}.json").write_text(json.dumps(route, indent=2, ensure_ascii=False) + "\n")
    return route


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", default="all")
    args = parser.parse_args()
    for task in TASKS:
        if args.tasks != "all" and task["id"] not in args.tasks.split(","):
            continue
        route = compile_task(task)
        print(json.dumps({"task": task["id"], "steps": len(route["steps"]),
                          "compile": route["compile"]}), flush=True)


if __name__ == "__main__":
    main()
