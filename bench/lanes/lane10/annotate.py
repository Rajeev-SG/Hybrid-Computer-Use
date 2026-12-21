"""Annotate recorded runs with AX targets for the replay.

For every recorded click, the annotator reads the live AX tree (with bounds) of every app in the
desktop, finds the element under the click point, and stores it on the action as `target`
(app, role, name, ordinal). Clicks no AX element covers get `target: null`; the replay fails those
steps rather than click the recorded coordinates.

The recorded calls are executed once in the container, from a reset desktop, so the annotation
sees the same screen the recording was made on. Known-invalid fields are removed as the replay
would remove them.

    uv run python bench/lanes/lane10/annotate.py --container hcu-lane10 --tasks all
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

LANE = Path(__file__).resolve().parent
REPO = LANE.parent.parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(LANE))

from bench.realrun.run_real import Mcp, RECORDINGS, reset_task, dx  # noqa: E402
from desktop_ax import AXError, SCREEN_SIZE, apps_from_text, cli_observe, image_size_from  # noqa: E402
from hcu.osworld.replay import (CLICK_TYPES, Point, clean_gui_action,  # noqa: E402
                                hit_candidates, image_to_screen)

OUT = LANE / "recordings"


def click_target(container: str, apps: list[str], image: tuple[int, int],
                 x: float, y: float) -> dict | None:
    p = image_to_screen(x, y, image, SCREEN_SIZE)
    best = None
    for app in apps:
        try:
            elements = cli_observe(container, app)
        except AXError:
            continue
        for area, target in hit_candidates(elements, Point(p.x, p.y), app):
            if best is None or area < best[0]:
                best = (area, target)
            break  # smallest candidate of this app only
    return best[1].to_json() if best else None


def gui_screenshot(m: Mcp, image: tuple[int, int] | None) -> tuple[int, int]:
    if image is not None:
        return image
    r = m.call({"jsonrpc": "2.0", "id": m._next(), "method": "tools/call",
                "params": {"name": "GUI", "arguments": {"actions": [{"type": "screenshot"}]}}})
    text = " ".join(t.get("text", "") for t in r.get("result", {}).get("content", []))
    size = image_size_from(text)
    if size is None:
        raise RuntimeError("no screenshot size in the GUI result")
    return size


def annotate_task(container: str, task_id: str) -> dict:
    calls = json.loads((RECORDINGS / f"{task_id}.json").read_text(encoding="utf-8"))["tool_calls"]
    reset_task(container)
    m = Mcp(container)
    image = gui_screenshot(m, None)
    out_calls, stats = [], {"clicks": 0, "annotated": 0, "unannotated": 0}
    for call in calls:
        call = copy.deepcopy(call)
        if call["name"] == "GUI":
            apps = _apps(m)
            for action in call["input"].get("actions", []):
                if action.get("type") in CLICK_TYPES and "x" in action:
                    stats["clicks"] += 1
                    action["target"] = click_target(container, apps, image, action["x"], action["y"])
                    stats["annotated" if action["target"] else "unannotated"] += 1
        out_calls.append(call)
        _execute(m, call)
    m.close()
    return {"task": task_id, "tool_calls": out_calls, "stats": stats}


def _apps(m: Mcp) -> list[str]:
    r = m.call({"jsonrpc": "2.0", "id": m._next(), "method": "tools/call",
                "params": {"name": "AX", "arguments": {"mode": "apps"}}})
    text = " ".join(t.get("text", "") for t in r.get("result", {}).get("content", []))
    return apps_from_text(text)


def _execute(m: Mcp, call: dict) -> None:
    args = {k: v for k, v in call["input"].items()}
    if call["name"] == "GUI" and "actions" in args:
        args["actions"] = [clean_gui_action({k: v for k, v in a.items() if k != "target"})
                           for a in args["actions"]]
    m.call({"jsonrpc": "2.0", "id": m._next(), "method": "tools/call",
            "params": {"name": call["name"], "arguments": args}})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--container", default="hcu-lane10")
    parser.add_argument("--tasks", default="all")
    args = parser.parse_args()
    ids = [p.stem for p in sorted(RECORDINGS.glob("*.json")) if not p.name.startswith("._")]
    if args.tasks != "all":
        ids = [t for t in ids if t in args.tasks.split(",")]
    OUT.mkdir(parents=True, exist_ok=True)
    for task_id in ids:
        result = annotate_task(args.container, task_id)
        (OUT / f"{task_id}.json").write_text(json.dumps(
            {"task": task_id, "source": "bench/realrun/recordings", "tool_calls": result["tool_calls"],
             "annotation": result["stats"]}, indent=1) + "\n", encoding="utf-8")
        print(task_id, result["stats"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
