"""Lane 7 bench adapter: block-level timing of the streamed model reply.

    lockf -k /tmp/hcu-model.lock lockf -k /tmp/m5-browser.lock \
      uv run python bench/lanes/lane7/stream_timing.py --reps 3 --machine mac-m5

Runs the same six real-runtime tasks as `bench/realrun/run_real.py --model claude`, through the
same claude CLI and MCP server, and records when each content block of each model message
starts and stops, relative to the message start. It reports, per message that contains a tool
call:

- `first_action_complete_ms`: message start -> the first tool_use block is complete (its input
  is fully streamed). This is the earliest point at which the first action could be dispatched.
- `dispatch_ms`: message start -> the CLI's `assistant` event for that message. The CLI emits it
  when the whole message is complete, so this is the earliest point the current loop dispatches.

Acceptance uses the ratio of the medians of these two values across messages with tool calls.
The adapter changes no product code; it measures the ceiling of what early dispatch can save.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import statistics
import subprocess
import sys
import tempfile
import time
import queue
import threading
import shutil
from pathlib import Path

LANE = Path(__file__).resolve().parent
REPO = LANE.parent.parent.parent
_spec = importlib.util.spec_from_file_location("run_real", REPO / "bench" / "realrun" / "run_real.py")
run_real = importlib.util.module_from_spec(_spec)
sys.modules["run_real"] = run_real
_spec.loader.exec_module(run_real)


def start_container(name: str) -> bool:
    """Create the lane's own desktop container if it is not running. Returns True if started."""
    listed = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True,
                            text=True).stdout.split()
    if name in listed:
        state = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name],
                               capture_output=True, text=True).stdout.strip()
        if state == "true":
            return False
        subprocess.run(["docker", "start", name], check=True, capture_output=True)
        return True
    subprocess.run(["docker", "run", "-d", "--name", name, "--shm-size=1g", "--memory=4g",
                    "--cpus=3", "hcu-real-desktop:arm64"], check=True, capture_output=True)
    return True


def run_claude_blocks(container: str, task: dict) -> dict:
    """One task through the model, keeping per-block timestamps for each message."""
    cwd = tempfile.mkdtemp(prefix="hcu-lane7-")
    proc = subprocess.Popen(run_real.claude_command(container), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                            bufsize=1, cwd=cwd)
    lines: queue.Queue = queue.Queue()

    def pump():
        for line in proc.stdout:
            lines.put((time.perf_counter(), line))
        lines.put((time.perf_counter(), None))

    threading.Thread(target=pump, daemon=True).start()
    proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": task["prompt"]}]}}) + "\n")
    proc.stdin.flush()

    messages: list[dict] = []
    current: dict | None = None
    blocks: dict[int, dict] = {}
    pending_tool_msgs: list[dict] = []
    result_event = None
    error = None
    t_send = time.perf_counter()
    while True:
        remaining = run_real.MAX_TASK_SECONDS - (time.perf_counter() - t_send)
        if remaining <= 0:
            error = "task time limit"
            break
        try:
            stamp, raw = lines.get(timeout=remaining)
        except queue.Empty:
            error = "task time limit"
            break
        if raw is None:
            error = error or "claude exited before a result"
            break
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        kind = obj.get("type")
        if kind == "stream_event":
            ev = obj.get("event", {})
            et = ev.get("type")
            if et == "message_start":
                current = {"start": stamp, "blocks": [], "stop": None, "assistant": None}
                blocks = {}
                messages.append(current)
            elif et == "content_block_start" and current is not None:
                cb = ev.get("content_block", {})
                blocks[ev.get("index")] = {"type": cb.get("type"), "name": cb.get("name"),
                                           "start": stamp}
            elif et == "content_block_stop" and current is not None:
                b = blocks.get(ev.get("index"))
                if b is not None:
                    current["blocks"].append({"type": b["type"], "name": b["name"],
                                              "start": b["start"], "stop": stamp})
            elif et == "message_stop" and current is not None:
                current["stop"] = stamp
                current = None
        elif kind == "assistant" and messages:
            # The CLI emits the assistant event for a message once that message is complete.
            msg = messages[-1]
            if msg["assistant"] is None:
                msg["assistant"] = stamp
                msg["tool_uses"] = [b.get("name") for b in obj.get("message", {}).get("content", [])
                                    if b.get("type") == "tool_use"]
        elif kind == "result":
            result_event = obj
            break
    t_end = time.perf_counter()
    try:
        proc.stdin.close()
        proc.wait(timeout=20)
    except (subprocess.TimeoutExpired, OSError):
        proc.kill()
    shutil.rmtree(cwd, ignore_errors=True)
    return {"messages": messages, "wall_ms": (t_end - t_send) * 1000, "result": result_event,
            "error": error}


def message_metrics(messages: list[dict]) -> list[dict]:
    """Per message with a tool_use block: timing of the first action against the current dispatch."""
    rows = []
    for m in messages:
        if m.get("stop") is None or m.get("assistant") is None:
            continue
        tool_blocks = [b for b in m["blocks"] if b["type"] == "tool_use"]
        if not tool_blocks:
            continue
        first = min(tool_blocks, key=lambda b: b["stop"])
        t0 = m["start"]
        rows.append({
            "tool_uses_in_message": len(tool_blocks),
            "text_blocks_before_first_action": sum(
                1 for b in m["blocks"] if b["type"] == "text" and b["stop"] <= first["stop"]),
            "first_action_start_ms": (first["start"] - t0) * 1000,
            "first_action_complete_ms": (first["stop"] - t0) * 1000,
            "message_stop_ms": (m["stop"] - t0) * 1000,
            "dispatch_ms": (m["assistant"] - t0) * 1000,
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--tasks", default="all")
    parser.add_argument("--container", default="hcu-real-lane7")
    parser.add_argument("--machine", default="mac-m5")
    args = parser.parse_args()

    tasks = [t for t in run_real.TASKS if args.tasks == "all" or t["id"] in args.tasks.split(",")]
    started = start_container(args.container)
    prep = run_real.prepare(args.container)
    runs = []
    for task in tasks:
        for rep in range(1, args.reps + 1):
            run_real.reset_task(args.container)
            got = run_claude_blocks(args.container, task)
            check, _ = run_real.eval_task(args.container, task["id"])
            success = bool(check.get("pass")) and got["error"] is None and (
                (got["result"] or {}).get("is_error") is False)
            rows = message_metrics(got["messages"])
            runs.append({"task": task["id"], "rep": rep, "success": success, "error": got["error"],
                         "wall_ms": round(got["wall_ms"], 1), "messages": len(got["messages"]),
                         "messages_with_tool": len(rows), "per_message": rows})
            print(f"{task['id']:<14} rep{rep} success={success!s:<5} msgs={len(got['messages'])} "
                  f"tool_msgs={len(rows)} wall={got['wall_ms'] / 1000:6.2f}s err={got['error']}",
                  flush=True)

    all_rows = [r for run in runs for r in run["per_message"]]
    first_complete = [r["first_action_complete_ms"] for r in all_rows]
    dispatch = [r["dispatch_ms"] for r in all_rows]
    summary = {
        "runs": len(runs),
        "success": sum(r["success"] for r in runs),
        "messages_with_tool": len(all_rows),
        "single_tool_use_messages": sum(1 for r in all_rows if r["tool_uses_in_message"] == 1),
        "median_first_action_complete_ms": round(statistics.median(first_complete), 1) if all_rows else None,
        "median_dispatch_ms": round(statistics.median(dispatch), 1) if all_rows else None,
        "median_message_stop_ms": round(statistics.median(r["message_stop_ms"] for r in all_rows), 1) if all_rows else None,
        "median_first_action_start_ms": round(statistics.median(r["first_action_start_ms"] for r in all_rows), 1) if all_rows else None,
        "median_wall_ms": round(statistics.median(r["wall_ms"] for r in runs), 1) if runs else None,
    }
    if all_rows and summary["median_dispatch_ms"]:
        summary["reduction_pct_first_action_vs_dispatch"] = round(
            (1 - summary["median_first_action_complete_ms"] / summary["median_dispatch_ms"]) * 100, 1)
    meta = {"machine": args.machine, "runtime": "real-linux-container (lane 7 probe)",
            "model": run_real.MODEL_ID, "container": args.container,
            "container_started_now": started, "prepare": prep, "repo_rev": subprocess.run(
                ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True,
                text=True).stdout.strip(),
            "stamp": dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")}
    out = LANE / "results" / f"stream-{meta['stamp']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta, "summary": summary, "runs": runs}, indent=2) + "\n",
                   encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
