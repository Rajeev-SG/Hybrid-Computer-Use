"""Real-runtime bench: the upstream computer-use MCP server inside a Linux desktop container.

    uv run python bench/realrun/run_real.py --model claude --reps 3 --machine mac-m5
    uv run python bench/realrun/run_real.py --model replay --reps 3 --machine mac-m5

--model claude  claude-haiku-5-5 (Claude subscription, claude CLI) drives the AX and GUI
                tools of `computer-use mcp`, which runs as an MCP child inside the container.
--model replay  the tool calls recorded from the first passing claude run of each task are
                sent to the same server with no model, so the runtime stages are measured alone.
--model replay-tiered  the lane 10 compiled workflows through the tiered resolver (AX, route, visual, model).
--model replay-ax  the lane 10 replay: the annotated recordings in bench/lanes/lane10/recordings.
                Every click target is re-resolved through the live AX tree before it is clicked, and
                a step with no AX target fails instead of clicking recorded coordinates.

Stage times come from the runtime itself: MCP round trips for each AX or GUI call, classed
observe (screen or tree read) or act (input, including the settle inside GUI calls). Model
turns come from the stream-json event timestamps. Every number is labelled real-runtime.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import queue
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path

REALRUN = Path(__file__).resolve().parent
REPO = REALRUN.parent.parent
TASKS = json.loads((REALRUN / "tasks.json").read_text(encoding="utf-8"))
RECORDINGS = REALRUN / "recordings"
LANE10_RECORDINGS = REPO / "bench" / "lanes" / "lane10" / "recordings"
LANE10_WORKFLOWS = REPO / "bench" / "lanes" / "lane10" / "workflows"
MODEL_ID = "claude-haiku-5-5"
# "computer-use" is a reserved MCP server name in the Claude CLI, so the server is registered as "hcu".
TOOL_NAMES = ["mcp__hcu__AX", "mcp__hcu__GUI"]
# The server needs the desktop session variables from the container's session file (without them
# the provider fails to start); bash loads them, then execs the server.
MCP_SERVER_CMD = "source /tmp/session.env; exec computer-use mcp"
# Product base policy verbatim, plus one line: this bench exposes no shell channel.
SYSTEM_PROMPT = (
    (REPO / "instructions" / "base.md").read_text(encoding="utf-8").rstrip()
    + "\n\nThis run exposes only the AX and GUI tools (no shell). When the task is done, "
      "end with TASK_COMPLETE.\n"
)
OBSERVE_AX_MODES = {"apps", "observe", "find"}
OBSERVE_GUI_TYPES = {"screenshot", "zoom"}
MAX_TASK_SECONDS = 300.0
STAGES = ["startup", "model_call", "tool_observe", "tool_act", "eval", "teardown"]


def dx(container: str, argv: list[str], *, stdin: str | None = None, timeout: float = 120.0,
       interactive: bool = False) -> subprocess.CompletedProcess:
    cmd = ["docker", "exec"] + (["-i"] if interactive else []) + [
        "-u", "agent", "-e", "HOME=/home/agent", container] + argv
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)


def prepare(container: str) -> dict:
    """Copy task files in, make sure the XFCE desktop is up, and warm the GUI capture."""
    info = {"desktop_started": False, "warmup_attempts": 0}
    subprocess.run(["docker", "exec", "--user", "root", container, "bash", "-c",
                    "mkdir -p /bench && chown agent /bench"], check=True, capture_output=True)
    for name in ("tasks.json", "check.py", "setup.sh"):
        src = REALRUN / ("tasks" if name != "tasks.json" else "") / name
        subprocess.run(["docker", "cp", str(src), f"{container}:/bench/{name}"], check=True,
                       capture_output=True)
    subprocess.run(["docker", "exec", "--user", "root", container, "chown", "-R", "agent", "/bench"],
                   capture_output=True)
    alive = dx(container, ["bash", "-c", "pgrep -x xfwm4 >/dev/null && echo up || echo down"])
    if alive.stdout.strip() != "up":
        dx(container, ["bash", "-c", "/usr/local/bin/start_desktop.sh"], timeout=60)
        info["desktop_started"] = True
    # The first capture right after the session starts can fail while XFCE settles; retry a
    # bounded number of times (each attempt is a full MCP call, not a shell sleep).
    for attempt in range(1, 4):
        info["warmup_attempts"] = attempt
        out = dx(container, ["bash", "-c", "source /tmp/session.env; computer-use call GUI "
                 "--args '{\"actions\":[{\"type\":\"screenshot\"}]}'"], timeout=120)
        if '\\"ok\\":true' in out.stdout or '"ok\\":true' in out.stdout or "screenshot_returned" in out.stdout:
            break
    info["warmup_ok"] = "screenshot_returned" in out.stdout
    return info


def reset_task(container: str) -> float:
    t0 = time.perf_counter()
    dx(container, ["bash", "-c", "source /tmp/session.env; bash /bench/setup.sh"], timeout=120)
    return (time.perf_counter() - t0) * 1000


def eval_task(container: str, task_id: str) -> tuple[dict, float]:
    t0 = time.perf_counter()
    out = dx(container, ["bash", "-c", f"source /tmp/session.env; python3 /bench/check.py {task_id}"], timeout=120)
    elapsed = (time.perf_counter() - t0) * 1000
    try:
        return json.loads(out.stdout.strip().splitlines()[-1]), elapsed
    except (ValueError, IndexError):
        return {"pass": False, "detail": "check output unreadable: " + out.stderr[-200:]}, elapsed


def is_observe(name: str, args: dict) -> bool:
    if name.endswith("GUI"):
        actions = args.get("actions") or []
        return bool(actions) and all(a.get("type") in OBSERVE_GUI_TYPES for a in actions)
    if name.endswith("AX"):
        return args.get("mode") in OBSERVE_AX_MODES
    return False


def mcp_config(container: str) -> str:
    return json.dumps({"mcpServers": {"hcu": {
        "command": "docker",
        "args": ["exec", "-i", "-u", "agent", "-e", "HOME=/home/agent", container,
                 "bash", "-c", MCP_SERVER_CMD]}}})


def claude_command(container: str) -> list[str]:
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("claude CLI not found on PATH")
    return [exe, "-p", "--model", MODEL_ID,
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--include-partial-messages",
            "--restricted", "--strict-mcp-config", "--mcp-config", mcp_config(container),
            "--allowedTools", ",".join(TOOL_NAMES),
            "--tools", "", "--system-prompt", SYSTEM_PROMPT,
            "--disable-slash-commands", "--exclude-dynamic-system-prompt-sections",
            "--no-session-persistence"]


def run_claude(container: str, task: dict) -> dict:
    """One task through the model. Returns timings, tool calls and the final result event."""
    cwd = tempfile.mkdtemp(prefix="hcu-real-")
    t_spawn = time.perf_counter()
    proc = subprocess.Popen(claude_command(container), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                            bufsize=1, cwd=cwd)
    lines: queue.Queue = queue.Queue()

    def pump():
        for line in proc.stdout:
            lines.put((time.perf_counter(), line))
        lines.put((time.perf_counter(), None))

    threading.Thread(target=pump, daemon=True).start()
    t_send = time.perf_counter()
    proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": task["prompt"]}]}}) + "\n")
    proc.stdin.flush()

    turns: list[dict] = []
    current: dict | None = None
    last_stop: float | None = None
    first_start: float | None = None
    tool_uses: dict[str, dict] = {}
    tool_results: dict[str, tuple[float, bool, int]] = {}
    result_event: dict | None = None
    error = None
    while True:
        remaining = MAX_TASK_SECONDS - (time.perf_counter() - t_send)
        if remaining <= 0:
            error = "task time limit"
            break
        try:
            stamp, raw = lines.get(timeout=remaining)
        except queue.Empty:
            error = "task time limit"
            break
        if raw is None:
            if result_event is None:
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
                current = {"start": stamp, "ttft": None}
                if first_start is None:
                    first_start = stamp
            elif et == "content_block_delta" and current is not None and current["ttft"] is None:
                current["ttft"] = stamp
            elif et == "message_stop" and current is not None:
                current["stop"] = stamp
                last_stop = stamp
                turns.append(current)
                current = None
        elif kind == "assistant":
            for block in obj.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    tool_uses[block["id"]] = {"name": block["name"], "input": block.get("input", {}),
                                              "t_start": last_stop}
        elif kind == "user":
            content = obj.get("message", {}).get("content")
            if isinstance(content, list):
                for block in content:
                    if block.get("type") == "tool_result":
                        size = len(json.dumps(block.get("content", "")))
                        tool_results[block["tool_use_id"]] = (stamp, bool(block.get("is_error")), size)
        elif kind == "result":
            result_event = obj
            break
    t_end = time.perf_counter()
    try:
        proc.stdin.close()
        proc.wait(timeout=20)
    except (subprocess.TimeoutExpired, OSError):
        proc.kill()
    t_closed = time.perf_counter()
    shutil.rmtree(cwd, ignore_errors=True)

    tool_timing = []
    for tid, call in tool_uses.items():
        result = tool_results.get(tid)
        if result is None:
            continue
        start = call["t_start"] if call["t_start"] is not None else t_send
        tool_timing.append({"name": call["name"].split("__")[-1], "input": call["input"],
                            "observe": is_observe(call["name"], call["input"]),
                            "ms": (result[0] - start) * 1000, "is_error": result[1],
                            "result_chars": result[2]})
    return {
        "stages_ms": {
            "startup": ((first_start or t_send) - t_spawn) * 1000,
            "model_call": sum((t["stop"] - t["start"]) * 1000 for t in turns if "stop" in t),
            "tool_observe": sum(c["ms"] for c in tool_timing if c["observe"]),
            "tool_act": sum(c["ms"] for c in tool_timing if not c["observe"]),
            "teardown": (t_closed - t_end) * 1000,
        },
        "wall_ms": (t_end - t_send) * 1000,
        "turns": [{"ttft_ms": (t["ttft"] - t["start"]) * 1000 if t["ttft"] else None,
                   "ms": (t["stop"] - t["start"]) * 1000} for t in turns if "stop" in t],
        "tool_calls": tool_timing,
        "result": result_event,
        "error": error,
    }


class Mcp:
    """Minimal JSON-RPC client over `docker exec -i ... computer-use mcp`."""

    def __init__(self, container: str):
        self.proc = subprocess.Popen(
            ["docker", "exec", "-i", "-u", "agent", "-e", "HOME=/home/agent", container,
             "bash", "-c", MCP_SERVER_CMD], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self._id = 0
        self.call({"jsonrpc": "2.0", "id": self._next(), "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "hcu-real-bench", "version": "0"}}})
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.proc.stdin.flush()

    def _next(self) -> int:
        self._id += 1
        return self._id

    def call(self, message: dict) -> dict:
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        return json.loads(line) if line else {"error": "server closed"}

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=20)
        except (subprocess.TimeoutExpired, OSError):
            self.proc.kill()


def run_replay(container: str, task: dict, calls: list[dict]) -> dict:
    timings = []
    t_start = time.perf_counter()
    mcp = Mcp(container)
    t_init = time.perf_counter()
    errors = 0
    for call in calls:
        t0 = time.perf_counter()
        reply = mcp.call({"jsonrpc": "2.0", "id": mcp._next(), "method": "tools/call", "params": {
            "name": call["name"], "arguments": call["input"]}})
        ms = (time.perf_counter() - t0) * 1000
        is_error = bool(reply.get("result", {}).get("isError")) or "error" in reply
        errors += int(is_error)
        timings.append({"name": call["name"], "observe": is_observe("mcp__hcu__" + call["name"],
                                                                     call["input"]),
                        "ms": ms, "is_error": is_error})
    mcp.close()
    return {
        "stages_ms": {
            "startup": (t_init - t_start) * 1000,
            "model_call": 0.0,
            "tool_observe": sum(c["ms"] for c in timings if c["observe"]),
            "tool_act": sum(c["ms"] for c in timings if not c["observe"]),
            "teardown": 0.0,
        },
        "wall_ms": (time.perf_counter() - t_start) * 1000,
        "turns": [],
        "tool_calls": timings,
        "result": None,
        "error": None if errors == 0 else f"{errors} tool call(s) returned an error",
    }


def run_replay_ax(container: str, calls: list[dict]) -> dict:
    """Replay the annotated recording with AX re-resolution (see hcu/osworld/replay.py)."""
    import sys
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REALRUN.parent / "lanes" / "lane10"))
    from desktop_ax import AXError, SCREEN_SIZE, apps_from_text, cli_observe, image_size_from
    from hcu.osworld.replay import Replayer

    timings: list[dict] = []
    t_start = time.perf_counter()
    mcp = Mcp(container)
    t_init = time.perf_counter()

    def timed(name, observe, fn):
        t0 = time.perf_counter()
        try:
            value = fn()
            is_error = False
        except Exception as exc:  # noqa: BLE001 - recorded as a failed call
            value, is_error = exc, True
        timings.append({"name": name, "observe": observe, "ms": (time.perf_counter() - t0) * 1000,
                        "is_error": is_error})
        if is_error:
            raise value
        return value

    def mcp_call(name, args):
        reply = mcp.call({"jsonrpc": "2.0", "id": mcp._next(), "method": "tools/call",
                          "params": {"name": name, "arguments": args}})
        result = reply.get("result", {})
        text = " ".join(t.get("text", "") for t in result.get("content", []) if t.get("type") == "text")
        ok = not result.get("isError") and '"ok":false' not in text
        return ok, text

    def observe(app):
        return timed("observe", True, lambda: cli_observe(container, app))

    def gui(actions):
        return timed("GUI", False, lambda: mcp_call("GUI", {"actions": actions}))

    def ax(args):
        return timed("AX", True, lambda: mcp_call("AX", args))

    image = image_size_from(mcp_call("GUI", {"actions": [{"type": "screenshot"}]})[1])
    replayer = Replayer(observe, gui, ax, image or (1229, 768), SCREEN_SIZE)
    report = None
    error = None
    try:
        report = replayer.run(calls)
        if not report.ok:
            failed = [s for s in report.steps if not s.ok]
            error = failed[-1].detail if failed else "replay failed"
    except AXError as exc:
        error = str(exc)
    finally:
        mcp.close()
    t_end = time.perf_counter()
    return {
        "stages_ms": {
            "startup": (t_init - t_start) * 1000,
            "model_call": 0.0,
            "tool_observe": sum(c["ms"] for c in timings if c["observe"]),
            "tool_act": sum(c["ms"] for c in timings if not c["observe"]),
            "teardown": 0.0,
        },
        "wall_ms": (t_end - t_start) * 1000,
        "turns": [],
        "tool_calls": [{"name": c["name"], "observe": c["observe"], "ms": c["ms"], "is_error": c["is_error"]}
                       for c in timings],
        "result": None,
        "error": error,
        "replay": {"resolved": report.resolved, "unresolved": report.unresolved} if report else None,
    }


def run_replay_tiered(container: str, steps: list[dict]) -> dict:
    """Run a compiled lane 10 workflow through the tiered resolver (bench/lanes/lane10/tiered.py)."""
    import sys
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REALRUN.parent / "lanes" / "lane10"))
    from tiered import run_workflow
    from desktop_ax import image_size_from

    t_start = time.perf_counter()
    mcp = Mcp(container)
    t_init = time.perf_counter()

    def mcp_call(name, args):
        reply = mcp.call({"jsonrpc": "2.0", "id": mcp._next(), "method": "tools/call",
                          "params": {"name": name, "arguments": args}})
        result = reply.get("result", {})
        text = " ".join(t.get("text", "") for t in result.get("content", []) if t.get("type") == "text")
        return (not result.get("isError") and '"ok":false' not in text), text

    try:
        image = image_size_from(mcp_call("GUI", {"actions": [{"type": "screenshot"}]})[1]) or (1229, 768)
        outcomes, _ = run_workflow(container, mcp_call, image, steps)
    finally:
        mcp.close()
    t_end = time.perf_counter()
    tiers: dict[str, int] = {}
    for o in outcomes:
        if o.ok:
            tiers[o.tier] = tiers.get(o.tier, 0) + 1
    failed = [o for o in outcomes if not o.ok]
    error = None
    if failed:
        error = f"step {steps[failed[0].index].get('id')}: {failed[0].detail}"
    elif len(outcomes) < len(steps):
        error = "workflow ended early"
    return {
        "stages_ms": {"startup": (t_init - t_start) * 1000, "model_call": 0.0,
                      "tool_observe": 0.0, "tool_act": (t_end - t_init) * 1000, "teardown": 0.0},
        "wall_ms": (t_end - t_start) * 1000,
        "turns": [],
        "tool_calls": [{"name": steps[o.index].get("id", ""), "observe": False, "ms": 0.0,
                        "is_error": not o.ok, "tier": o.tier, "tried": list(o.tried)} for o in outcomes],
        "result": None,
        "error": error,
        "replay": {"steps": len(steps), "ok_steps": sum(o.ok for o in outcomes), "tiers": tiers},
    }


def summarise(runs: list[dict]) -> dict:
    by_task: dict[str, list[dict]] = {}
    for run in runs:
        by_task.setdefault(run["task"], []).append(run)
    per_task = {}
    for task_id, rs in by_task.items():
        per_task[task_id] = {
            "reps": len(rs), "success": sum(r["success"] for r in rs),
            "median_wall_ms": round(statistics.median(r["wall_ms"] for r in rs), 1),
            "median_tool_calls": statistics.median(r["tool_call_count"] for r in rs),
        }
    total = sum(r["wall_ms"] for r in runs) or 1.0
    totals = {k: sum(r["stages_ms"].get(k, 0.0) for r in runs) for k in STAGES}
    return {
        "runs": len(runs), "success": sum(r["success"] for r in runs),
        "median_wall_ms": round(statistics.median(r["wall_ms"] for r in runs), 1),
        "mean_wall_ms": round(statistics.mean(r["wall_ms"] for r in runs), 1),
        "per_task": per_task,
        "stage_median_ms_per_run": {k: round(statistics.median(r["stages_ms"].get(k, 0.0) for r in runs), 2)
                                    for k in STAGES},
        "stage_share_pct_of_wall": {k: round(v / total * 100, 2) for k, v in totals.items()},
        "top3_stages_by_share": sorted(totals, key=totals.get, reverse=True)[:3],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", choices=["claude", "replay", "replay-ax", "replay-tiered"], default="claude")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--tasks", default="all")
    parser.add_argument("--container", default="hcu-real-m5")
    parser.add_argument("--machine", default="mac-m5")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    tasks = [t for t in TASKS if args.tasks == "all" or t["id"] in args.tasks.split(",")]
    prep = prepare(args.container)
    out_dir = Path(args.out) if args.out else REPO / "bench" / "results" / args.machine / "real-linux-container"
    out_dir.mkdir(parents=True, exist_ok=True)
    runs = []
    for task in tasks:
        recording = RECORDINGS / f"{task['id']}.json"
        if args.model == "replay-ax":
            recording = LANE10_RECORDINGS / f"{task['id']}.json"
        if args.model == "replay-tiered":
            recording = LANE10_WORKFLOWS / f"{task['id']}.json"
        if args.model.startswith("replay") and not recording.exists():
            print(f"{task['id']}: no recording yet (run --model claude first)")
            continue
        for rep in range(1, args.reps + 1):
            reset_ms = reset_task(args.container)
            if args.model == "claude":
                got = run_claude(args.container, task)
            elif args.model == "replay-ax":
                got = run_replay_ax(args.container, json.loads(recording.read_text())["tool_calls"])
            elif args.model == "replay-tiered":
                got = run_replay_tiered(args.container, json.loads(recording.read_text())["steps"])
            else:
                got = run_replay(args.container, task, json.loads(recording.read_text())["tool_calls"])
            check, eval_ms = eval_task(args.container, task["id"])
            got["stages_ms"]["eval"] = eval_ms
            success = bool(check.get("pass")) and got["error"] is None and (
                args.model != "claude" or (got["result"] or {}).get("is_error") is False)
            run = {"task": task["id"], "rep": rep, "runtime": "real-linux-container",
                   "model": MODEL_ID if args.model == "claude" else "replay (no model)",
                   "success": success, "check": check, "error": got["error"],
                   "reset_ms": round(reset_ms, 1), "wall_ms": round(got["wall_ms"], 1),
                   "stages_ms": {k: round(v, 2) for k, v in got["stages_ms"].items()},
                   "tool_call_count": len(got["tool_calls"]),
                   "tool_calls": got["tool_calls"], "turns": got["turns"],
                   "replay": got.get("replay")}
            if args.model == "claude" and got["result"]:
                usage = got["result"].get("usage", {})
                run["usage"] = {k: usage.get(k, 0) for k in (
                    "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")}
                run["final_text_tail"] = str(got["result"].get("result", ""))[-200:]
            runs.append(run)
            print(f"{task['id']:<14} rep{rep} {args.model:<6} success={success!s:<5} calls={run['tool_call_count']} "
                  f"wall={run['wall_ms'] / 1000:6.2f}s model={run['stages_ms']['model_call'] / 1000:5.2f}s "
                  f"observe={run['stages_ms']['tool_observe'] / 1000:5.2f}s act={run['stages_ms']['tool_act'] / 1000:5.2f}s "
                  f"eval={run['stages_ms']['eval']:.0f}ms err={run['error']}")
            if args.model == "claude" and success:
                # Keep the first passing run's calls as the replay recording for this task.
                RECORDINGS.mkdir(exist_ok=True)
                if not recording.exists() or args.reps == 1:
                    recording.write_text(json.dumps({"task": task["id"], "source_model": MODEL_ID,
                                                     "tool_calls": [{"name": c["name"], "input": c["input"]}
                                                                    for c in got["tool_calls"]]},
                                                    indent=1) + "\n", encoding="utf-8")

    summary = summarise(runs) if runs else {}
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    meta = {"machine": args.machine, "runtime": "upstream computer-use MCP (repo HEAD) in a Linux arm64 "
            "Ubuntu 24.04 desktop container (Xvfb, XFCE, AT-SPI)" if args.machine in ("mac-m5", "vps-oracle") else
            "upstream computer-use MCP (repo HEAD) in a Linux x86-64 Ubuntu 24.04 desktop container",
            "mode": args.model, "model": MODEL_ID if args.model == "claude" else "replay (no model)",
            "system_prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest(),
            "tasks_sha256": hashlib.sha256((REALRUN / "tasks.json").read_bytes()).hexdigest(),
            "repo_rev": subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                                       capture_output=True, text=True).stdout.strip(),
            "prepare": prep}
    out_file = out_dir / f"{args.model}-{stamp}.json"
    out_file.write_text(json.dumps({"meta": meta, "summary": summary, "runs": runs}, indent=2,
                                   ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nwrote {out_file}")
    if summary:
        print(f"success {summary['success']}/{summary['runs']}  median wall {summary['median_wall_ms'] / 1000:.2f}s")
        print("top stages by share of wall:", ", ".join(
            f"{k} {summary['stage_share_pct_of_wall'][k]}%" for k in summary["top3_stages_by_share"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
