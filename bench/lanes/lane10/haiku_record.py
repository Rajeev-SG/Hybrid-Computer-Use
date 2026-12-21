"""Record one Haiku run per task: the trace that the compiler turns into a route.

    LANE10_SCRATCH=/tmp/lane10-scratch uv run python -m bench.lanes.lane10.haiku_record --container <container>

claude-haiku-5-5 (claude CLI, subscription) gets only the task instruction and the AX and GUI
tools of `computer-use mcp` in the desktop container. The run is kept when its objective check
passes; a failed attempt is retried, up to three attempts.

The trace holds, per tool call: the tool name and input, the result text, and the index of the
latest screenshot taken before the call (frames are saved as image files in the scratch
directory, not in the repository).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from bench.realrun.run_real import TASKS, claude_command, eval_task, prepare, reset_task

SCRATCH = Path(os.environ.get("LANE10_SCRATCH", "/tmp/lane10-scratch"))
MAX_TASK_SECONDS = 420.0
TEXT_LIMIT = 600


def find_images(obj):
    """Yield (base64, extension) for every image block in a tool result."""
    if isinstance(obj, dict):
        if obj.get("type") == "image":
            src = obj.get("source") if isinstance(obj.get("source"), dict) else obj
            data = src.get("data")
            if data:
                ext = "jpg" if "jpeg" in str(src.get("media_type", "")) else "png"
                yield data, ext
                return
        for value in obj.values():
            yield from find_images(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from find_images(value)


def result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def record_once(container: str, task: dict, frames_dir: Path) -> dict:
    frames_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(claude_command(container), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, bufsize=1, cwd=str(frames_dir))
    lines: queue.Queue = queue.Queue()

    def pump():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": task["prompt"]}]}}) + "\n")
    proc.stdin.flush()

    calls: list[dict] = []
    by_id: dict[str, dict] = {}
    frame_count = 0
    latest_frame: int | None = None
    usage = None
    error = None
    t0 = time.perf_counter()
    while True:
        remaining = MAX_TASK_SECONDS - (time.perf_counter() - t0)
        if remaining <= 0:
            error = "task time limit"
            break
        try:
            raw = lines.get(timeout=remaining)
        except queue.Empty:
            error = "task time limit"
            break
        if raw is None:
            break
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if obj.get("type") == "assistant":
            for block in obj.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    call = {"i": len(calls), "name": block["name"].split("__")[-1],
                            "input": block.get("input", {}), "frame": latest_frame,
                            "ok": None, "text": ""}
                    calls.append(call)
                    by_id[block["id"]] = call
        elif obj.get("type") == "user":
            content = obj.get("message", {}).get("content")
            for block in content if isinstance(content, list) else []:
                if block.get("type") != "tool_result" or block.get("tool_use_id") not in by_id:
                    continue
                call = by_id[block["tool_use_id"]]
                call["ok"] = not block.get("is_error")
                call["text"] = result_text(block.get("content"))[:TEXT_LIMIT]
                for data, ext in find_images(block.get("content")):
                    path = frames_dir / f"{frame_count:03d}.{ext}"
                    path.write_bytes(base64.b64decode(data))
                    latest_frame = frame_count
                    frame_count += 1
        elif obj.get("type") == "result":
            usage = obj.get("usage")
            if obj.get("is_error"):
                error = str(obj.get("result", ""))[:200]
            break
    try:
        proc.stdin.close()
        proc.wait(timeout=20)
    except (subprocess.TimeoutExpired, OSError):
        proc.kill()
    return {"calls": calls, "frames": frame_count, "usage": usage, "error": error,
            "wall_s": round(time.perf_counter() - t0, 2)}


def record_task(container: str, task: dict, attempts: int = 3) -> dict:
    task_dir = SCRATCH / task["id"]
    last = None
    for attempt in range(1, attempts + 1):
        reset_task(container)
        frames_dir = task_dir / f"attempt{attempt}" / "frames"
        run = record_once(container, task, frames_dir)
        check, _ = eval_task(container, task["id"])
        trace = {"task": task["id"], "prompt": task["prompt"], "attempt": attempt,
                 "check": check, "frames_dir": str(frames_dir), **run}
        (task_dir / f"attempt{attempt}").mkdir(parents=True, exist_ok=True)
        (task_dir / f"attempt{attempt}" / "trace.json").write_text(json.dumps(trace, indent=1))
        last = trace
        if check.get("pass") and not run.get("error"):
            (task_dir / "trace.json").write_text(json.dumps(trace, indent=1))
            return trace
    (task_dir / "trace.json").write_text(json.dumps(last, indent=1))
    return last


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--container", default="hcu-lane10")
    parser.add_argument("--tasks", default="all")
    args = parser.parse_args()
    prepare(args.container)
    selected = [t for t in TASKS if args.tasks == "all" or t["id"] in args.tasks.split(",")]
    for task in selected:
        trace = record_task(args.container, task)
        print(json.dumps({"task": task["id"], "pass": trace["check"].get("pass"),
                          "attempt": trace["attempt"], "calls": len(trace["calls"]),
                          "frames": trace["frames"], "wall_s": trace["wall_s"],
                          "usage": trace.get("usage")}), flush=True)


if __name__ == "__main__":
    main()
