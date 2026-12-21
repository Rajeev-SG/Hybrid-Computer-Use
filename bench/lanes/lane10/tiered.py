"""Run a compiled lane 10 workflow in the container through the tiered resolver.

Each workflow step lists its tiers (hcu/osworld/replay.py: TieredRunner). This module supplies
the container side of the tiers:

- ax: click the step's AX target. The target is looked up in the live AX tree (bounds from
  `computer-use observe --json`), and the element's centre is clicked.
- route: a compiled route. `gui` sends GUI actions over MCP, `ax_act` sends AX act actions (for
  example `activate` a window by title), `launch` starts a program in the desktop session,
  `ax_wait` waits for a window through the AX act wait, and `command` runs a program in the
  container (a file operation the harness performs).
- post: the step's post-condition. `window` checks the AX app list, `command` runs a shell check.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from bench.realrun.run_real import dx
from desktop_ax import SCREEN_SIZE, AXError, cli_observe
from hcu.osworld.replay import Target, TieredRunner, center, resolve, screen_to_image


class LaneExecutor:
    def __init__(self, container: str, mcp_call, image: tuple[int, int]):
        self.container = container
        self.mcp_call = mcp_call  # (name, args) -> (ok, text)
        self.image = image
        self.calls: list[dict] = []  # one record per tier attempt, for timing

    # --- availability -----------------------------------------------------------------
    def available(self, tier: str, step: dict) -> bool:
        if tier == "ax":
            return "target" in step
        if tier == "route":
            return "route" in step
        return False  # visual and model tiers: not used by these workflows

    # --- tiers ------------------------------------------------------------------------
    def try_ax(self, step: dict) -> tuple[bool, str]:
        target = Target.from_json(step["target"])
        try:
            elements = cli_observe(self.container, target.app)
        except AXError as exc:
            return False, str(exc)[:160]
        bounds = resolve(elements, target)
        if bounds is None:
            return False, f"target not in AX tree: {target.role} {target.name!r}"
        p = center(bounds)
        img = screen_to_image(p.x, p.y, self.image, SCREEN_SIZE)
        action = {"type": step.get("action", "click"), "x": round(img.x), "y": round(img.y)}
        ok, text = self.mcp_call("GUI", {"actions": [action]})
        return ok, text[:160]

    def try_route(self, step: dict) -> tuple[bool, str]:
        route = step["route"]
        kind = route["kind"]
        if kind == "gui":
            ok, text = self.mcp_call("GUI", {"actions": route["actions"]})
            return ok, text[:160]
        if kind == "ax_wait":
            wait = {"type": "wait", "window": route["window"], "timeout_ms": route.get("timeout_ms", 30000)}
            ok, text = self.mcp_call("AX", {"mode": "act", "actions": [wait], "observe": "none"})
            return ok, text[:160]
        if kind == "ax_act":
            ok, text = self.mcp_call("AX", {"mode": "act", "actions": route["actions"], "observe": "none"})
            return ok, text[:160]
        if kind == "launch":
            cmd = "export DISPLAY=:1; nohup " + shlex.join(route["argv"]) + " >/tmp/launch.log 2>&1 &"
            out = self._shell(cmd)
            return out.returncode == 0, "launched"
        if kind == "command":
            out = self._shell(shlex.join(route["argv"]))
            return out.returncode == 0, (out.stdout + out.stderr)[-160:]
        return False, f"unknown route {kind}"

    def post(self, step: dict) -> bool:
        check = step.get("post")
        if not check:
            return True
        if "window" in check:
            ok, text = self.mcp_call("AX", {"mode": "apps"})
            return ok and check["window"] in text
        if "command" in check:
            return self._shell(check["command"]).returncode == 0
        return False

    # --- helpers ----------------------------------------------------------------------
    def _shell(self, command: str):
        return dx(self.container, ["bash", "-c", "source /tmp/session.env; " + command], timeout=120)


def run_workflow(container: str, mcp_call, image: tuple[int, int], steps: list[dict]):
    """Returns (outcomes, executor). Outcomes are in step order; a failed step ends the run."""
    executor = LaneExecutor(container, mcp_call, image)
    return TieredRunner(executor).run(steps), executor


def load_workflow(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["steps"]
