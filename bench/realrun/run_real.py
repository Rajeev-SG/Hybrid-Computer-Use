"""Real-runtime bench: Haiku drives the computer-use MCP server inside a Linux desktop container.

    uv run python bench/realrun/run_real.py --reps 3 --containers hcu-a,hcu-b \\
        --arm base=artifacts/base-linux-arm64 --arm new=artifacts/new-linux-arm64

Each arm is one server binary, optionally with a system prompt addendum (name=binary@file) and server
environment (--arm-env name:KEY=VALUE). Every task and rep is one block: all arms run it back to back in
the same container, in an order that rotates per block, so drift in the host or the provider falls on every
arm alike. With several containers the blocks are spread over them; use one container for headline timings.

Stages partition the wall time (send of the prompt to the result event) without overlap:

- cli: the CLI before each API request (`requesting` status event), plus the tail after the last message;
- api_ttft: API request sent to message_start (upload, queue, prompt processing);
- api_decode: message_start to message_stop;
- tools: message_stop to the last tool result of that message. The server's own trace splits this further
  (server_ms): `wait` is time inside requested waits, `settle` the stillness check after input, and so on.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import queue
import random
import re
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path

REALRUN = Path(__file__).resolve().parent
REPO = REALRUN.parent.parent
MODEL_ID = "claude-haiku-5-5"
# "computer-use" is a reserved MCP server name in the Claude CLI, so the server is registered as "hcu".
TOOL_NAMES = ["mcp__hcu__AX", "mcp__hcu__GUI"]
# Product base policy verbatim, plus one line: this bench exposes no shell channel.
SYSTEM_PROMPT = (
    (REPO / "instructions" / "base.md").read_text(encoding="utf-8").rstrip()
    + "\n\nThis run exposes only the AX and GUI tools (no shell). When the task is done, "
      "end with TASK_COMPLETE.\n"
)
SETS = {name: json.loads((REALRUN / path).read_text(encoding="utf-8"))
        for name, path in (("frozen", "tasks.json"), ("heldout", "heldout/tasks.json"),
                           ("heldout_apps", "heldout_apps/tasks.json"))}
SET_FOLDERS = {"frozen": "tasks", "heldout": "heldout", "heldout_apps": "heldout_apps"}
MAX_TASK_SECONDS = 300.0
STAGES = ["cli", "api_ttft", "api_decode", "tools"]


def redact(text: str) -> str:
    """Remove the Docker host's address: ssh and docker name it in their errors, and result files are public."""
    host = re.sub(r"^\w+://", "", os.environ.get("DOCKER_HOST", "")).rpartition("@")[2].partition(":")[0]
    text = re.sub(r"ssh://[^\s\"'\\\\]+", "ssh://<host>", text)
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*", "<user>@<host>", text)
    text = re.sub(r"(ssh -l )\S+( -- )\S+", r"\1<user>\2<host>", text)
    text = re.sub(r"(?i)((?:connect to host|resolve hostname|connection (?:to|closed by|reset by)|known hosts for) )"
                  r"(?:(?:invalid|authenticating) user \S+ )?[\w.:-]+", r"\1<host>", text)
    text = re.sub(r"(?i)\binstabox-[\w-]+", "<host>", text)
    text = text.replace(host, "<host>") if host else text
    return re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<host>", text)


def failure_text(out: subprocess.CompletedProcess, limit: int = 300) -> str:
    return redact(out.stdout + out.stderr)[-limit:]


def dx(container: str, script: str, *, user: str = "agent", timeout: float = 120.0) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "exec", "-u", user, "-e", f"HOME={'/root' if user == 'root' else '/home/agent'}",
                           container, "bash", "-c", script], capture_output=True, text=True, timeout=timeout)


def docker_cp(src: Path, container: str, dst: str) -> None:
    subprocess.run(["docker", "cp", str(src), f"{container}:{dst}"], check=True, capture_output=True)


def prepare(container: str, arms: list[dict]) -> None:
    """Copy the binaries and task files in, make sure the desktop is up, and warm each server once."""
    dx(container, "mkdir -p /bench/trace", user="root")
    for folder in SET_FOLDERS.values():
        docker_cp(REALRUN / folder, container, "/bench/")
    for arm in arms:
        docker_cp(arm["binary"], container, f"/usr/local/bin/cu-{arm['name']}")
    dx(container, "chmod 0755 /usr/local/bin/cu-*; chown -R agent /bench", user="root")
    if dx(container, "pgrep -x xfwm4").returncode != 0:
        dx(container, "/usr/local/bin/start_desktop.sh", timeout=60)
    # XFCE draws its panel and desktop icons well after the window manager is up.
    for _ in range(3000):
        if dx(container, "pgrep -x xfdesktop && pgrep -x xfce4-panel").returncode == 0:
            break
    else:
        raise RuntimeError(f"{container}: XFCE did not start")
    for arm in arms:
        # Captures fail until XFCE has finished starting; each attempt is a full server call.
        for _ in range(60):
            out = dx(container, f"source /tmp/session.env; cu-{arm['name']} call GUI "
                                "--args '{\"actions\":[{\"type\":\"screenshot\"}]}'")
            if "screenshot_returned" in out.stdout:
                break
        else:
            raise RuntimeError(f"{container}: no screenshot from {arm['name']}: {failure_text(out)}")


def reset_task(container: str, task: dict) -> None:
    extra = "true" if task["set"] == "frozen" else f"bash /bench/{SET_FOLDERS[task['set']]}/setup.sh"
    # A reset that did not run would leave the last task's files and windows, so it has to confirm its end.
    for _ in range(5):
        out = dx(container, f"source /tmp/session.env; bash /bench/tasks/setup.sh; {extra}; echo reset-done")
        if "reset-done" in out.stdout:
            return
    raise RuntimeError(f"{container}: reset failed: {failure_text(out)}")


def eval_task(container: str, task: dict) -> dict:
    script = f"/bench/{SET_FOLDERS[task['set']]}/check.py"
    # A lost connection to the Docker host is no task failure: ask again, then stop instead of recording one.
    for _ in range(5):
        out = dx(container, f"source /tmp/session.env; python3 {script} {task['id']}")
        try:
            return json.loads(out.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            continue
    if dx(container, "true").returncode != 0:
        raise RuntimeError(f"{container} is unreachable: {failure_text(out)}")
    return {"pass": False, "detail": "check output unreadable: " + failure_text(out)}


def claude_command(container: str, arm: dict, trace: str) -> list[str]:
    env = {"HOME": "/home/agent", "COMPUTER_USE_PROVIDER_TIMING": "1", "COMPUTER_USE_TRACE_FILE": trace, **arm["env"]}
    # The server needs the desktop session variables; bash loads them, then execs the server.
    mcp = {"mcpServers": {"hcu": {"command": "docker", "args": [
        "exec", "-i", "-u", "agent", *[part for k, v in env.items() for part in ("-e", f"{k}={v}")], container,
        "bash", "-c", f"source /tmp/session.env; exec cu-{arm['name']} mcp"]}}}
    return [shutil.which("claude") or "claude", "-p", "--model", MODEL_ID,
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--include-partial-messages",
            "--restricted", "--strict-mcp-config", "--mcp-config", json.dumps(mcp),
            "--allowedTools", ",".join(TOOL_NAMES),
            "--tools", "", "--system-prompt", arm["system"],
            "--disable-slash-commands", "--exclude-dynamic-system-prompt-sections",
            "--no-session-persistence"]


def result_text(block: dict) -> str:
    content = block.get("content", "")
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", f"<{c.get('type')}>") for c in content if isinstance(c, dict))


def run_claude(container: str, arm: dict, task: dict, trace: str) -> dict:
    """Run one task through the model and return its timeline, tool calls and usage."""
    cwd = tempfile.mkdtemp(prefix="hcu-real-")
    proc = subprocess.Popen(claude_command(container, arm, trace), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, bufsize=1, cwd=cwd)
    lines: queue.Queue = queue.Queue()

    def pump() -> None:
        for line in proc.stdout:
            lines.put((time.perf_counter(), line))
        lines.put((time.perf_counter(), None))

    threading.Thread(target=pump, daemon=True).start()
    t_send = mark = time.perf_counter()
    proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": task["prompt"]}]}}) + "\n")
    proc.stdin.flush()

    stages = dict.fromkeys(STAGES, 0.0)
    turns: list[dict] = []
    calls: dict[str, dict] = {}
    result = error = None
    phase = "cli"  # the stage that the time since `mark` belongs to

    def close(stamp: float, next_phase: str) -> float:
        nonlocal mark, phase
        spent = (stamp - mark) * 1000
        stages[phase] += spent
        mark, phase = stamp, next_phase
        return spent

    while result is None:
        try:
            stamp, raw = lines.get(timeout=max(0.01, MAX_TASK_SECONDS - (time.perf_counter() - t_send)))
        except queue.Empty:
            error = "task time limit"
            break
        if raw is None:
            error = "claude exited before a result"
            break
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        kind = obj.get("type")
        if kind == "system" and obj.get("subtype") == "status" and obj.get("status") == "requesting":
            close(stamp, "api_ttft")
        elif kind == "stream_event":
            event = obj.get("event", {})
            if event.get("type") == "message_start":
                turns.append({"ttft_ms": round(close(stamp, "api_decode"), 1)})
            elif event.get("type") == "message_delta" and turns:
                turns[-1]["output_tokens"] = event.get("usage", {}).get("output_tokens")
            elif event.get("type") == "message_stop" and turns:
                turns[-1]["decode_ms"] = round(close(stamp, "cli"), 1)
        elif kind == "assistant":
            for block in obj.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    calls[block["id"]] = {"turn": len(turns), "name": block["name"].split("__")[-1],
                                          "input": block.get("input", {})}
        elif kind == "user" and isinstance(obj.get("message", {}).get("content"), list):
            for block in obj["message"]["content"]:
                if block.get("type") == "tool_result" and block["tool_use_id"] in calls:
                    phase = "tools"  # everything since message_stop, up to this result, was the tools
                    spent = close(stamp, "cli")
                    calls[block["tool_use_id"]].update(ms=round(spent, 1), is_error=bool(block.get("is_error")),
                                                       result=result_text(block)[:4000])
        elif kind == "result":
            close(stamp, "cli")
            result = obj
    wall = (mark if result else time.perf_counter()) - t_send
    try:
        proc.stdin.close()
        proc.wait(timeout=20)
    except (subprocess.TimeoutExpired, OSError):
        proc.kill()
    shutil.rmtree(cwd, ignore_errors=True)
    usage = (result or {}).get("usage", {})
    return {"wall_ms": round(wall * 1000, 1), "stages_ms": {k: round(v, 1) for k, v in stages.items()},
            "turns": turns, "tool_calls": list(calls.values()),
            "error": error or ("model error" if result.get("is_error") else None),
            "usage": {k: usage.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                   "cache_read_input_tokens", "output_tokens")},
            "final_text": str((result or {}).get("result", ""))[-600:]}


def server_split(container: str, trace: str) -> dict:
    """Sum the server's own stage timers over the run (see core/tool_timing.go and phase_timing.py)."""
    totals: collections.Counter = collections.Counter()
    for line in dx(container, f"cat {trace}").stdout.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("kind") == "tool_timing":
            totals["total"] += record["total_ms"]
            totals["host"] += record["host_ms"]
        elif record.get("stage") == "timing":
            try:
                phases = json.loads(record["diagnostic"]).get("phasesMs", {})
            except (KeyError, TypeError, json.JSONDecodeError):
                continue
            for name, value in phases.items():
                totals[name] += value
    return {k: round(v, 1) for k, v in totals.items()}


def summarise(runs: list[dict]) -> dict:
    out: dict = {}
    for arm in dict.fromkeys(r["arm"] for r in runs):
        for group in dict.fromkeys(r["set"] for r in runs):
            rows = [r for r in runs if r["arm"] == arm and r["set"] == group]
            if not rows:
                continue
            tasks = {}
            for task in dict.fromkeys(r["task"] for r in rows):
                walls = [r["wall_ms"] / 1000 for r in rows if r["task"] == task]
                tasks[task] = {"n": len(walls), "success": sum(r["success"] for r in rows if r["task"] == task),
                               "median_s": round(statistics.median(walls), 1), "mean_s": round(statistics.mean(walls), 1),
                               "min_s": round(min(walls), 1), "max_s": round(max(walls), 1)}
            walls = [r["wall_ms"] / 1000 for r in rows]
            out.setdefault(arm, {})[group] = {
                "n": len(rows), "success": sum(r["success"] for r in rows),
                "median_s": round(statistics.median(walls), 1), "mean_s": round(statistics.mean(walls), 1),
                "mean_turns": round(statistics.mean(len(r["turns"]) for r in rows), 1),
                "mean_stage_s": {k: round(statistics.mean(r["stages_ms"][k] for r in rows) / 1000, 2) for k in STAGES},
                "mean_server_s": {k: round(sum(r["server_ms"].get(k, 0) for r in rows) / len(rows) / 1000, 2)
                                  for k in sorted({k for r in rows for k in r["server_ms"]})},
                "tasks": tasks}
    return out


def paired(runs: list[dict], base: str, other: str, rounds: int = 5000) -> dict:
    """Mean saving of `other` over `base` within blocks, with a bootstrap 95% interval over blocks."""
    walls = {(r["task"], r["rep"], r["arm"]): r["wall_ms"] / 1000 for r in runs}
    diffs = collections.defaultdict(list)
    for task, rep, arm in walls:
        if arm == base and (task, rep, other) in walls:
            diffs[task].append(walls[task, rep, base] - walls[task, rep, other])
    rng = random.Random(0)
    means = sorted(statistics.mean(statistics.mean(rng.choices(d, k=len(d))) for d in diffs.values())
                   for _ in range(rounds)) if diffs else [0.0]
    return {"mean_saving_s": round(statistics.mean(statistics.mean(d) for d in diffs.values()), 2) if diffs else None,
            "ci95_s": [round(means[int(len(means) * q)], 2) for q in (0.025, 0.975)]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arm", action="append", required=True, help="name=linux-binary[@system-addendum-file]")
    parser.add_argument("--arm-env", action="append", default=[], help="name:KEY=VALUE for that arm's server")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--set", default="frozen", help="comma-separated: " + ", ".join(SETS) + ", or all")
    parser.add_argument("--tasks", default="all", help="comma-separated task ids")
    parser.add_argument("--containers", default="hcu-real")
    parser.add_argument("--out", required=True, help="result file")
    args = parser.parse_args()

    arms = []
    for spec in args.arm:
        name, _, rest = spec.partition("=")
        binary, _, addendum = rest.partition("@")
        arms.append({"name": name, "binary": Path(binary), "env": {}, "addendum": addendum or None,
                     "system": SYSTEM_PROMPT + ("\n" + Path(addendum).read_text(encoding="utf-8") if addendum else "")})
    for spec in args.arm_env:
        name, _, pair = spec.partition(":")
        key, _, value = pair.partition("=")
        next(a for a in arms if a["name"] == name)["env"][key] = value
    tasks = [dict(t, set=group) for group, items in SETS.items() if group in args.set.split(",") or args.set == "all"
             for t in items if args.tasks == "all" or t["id"] in args.tasks.split(",")]
    containers = args.containers.split(",")
    with concurrent.futures.ThreadPoolExecutor() as pool:
        list(pool.map(lambda c: prepare(c, arms), containers))

    # Rotate the arm order by block so that no arm always runs first.
    blocks: queue.Queue = queue.Queue()
    for index, (rep, task) in enumerate((rep, task) for rep in range(1, args.reps + 1) for task in tasks):
        shift = (index + rep) % len(arms)
        blocks.put((rep, task, arms[shift:] + arms[:shift]))
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    runs: list[dict] = []
    lock = threading.Lock()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    def save() -> None:
        meta = {"model": MODEL_ID, "started": stamp, "containers": len(containers), "reps": args.reps,
                "arms": [{"name": a["name"], "binary_sha256": hashlib.sha256(a["binary"].read_bytes()).hexdigest()[:16],
                          "system_sha256": hashlib.sha256(a["system"].encode()).hexdigest()[:16],
                          "addendum": a["addendum"], "env": a["env"]} for a in arms]}
        summary = {"arms": summarise(runs), "paired_vs_" + arms[0]["name"]: {
            a["name"]: {g: paired([r for r in runs if r["set"] == g], arms[0]["name"], a["name"])
                        for g in dict.fromkeys(t["set"] for t in tasks)} for a in arms[1:]}}
        out.write_text(json.dumps({"meta": meta, "summary": summary, "runs": runs}, indent=1, ensure_ascii=False) + "\n",
                       encoding="utf-8")

    def work(container: str) -> None:
        while True:
            try:
                rep, task, order = blocks.get_nowait()
            except queue.Empty:
                return
            for arm in order:
                trace = f"/bench/trace/{stamp}-{task['id']}-{rep}-{arm['name']}.jsonl"
                reset_task(container, task)
                got = run_claude(container, arm, task, trace)
                check = eval_task(container, task)
                run = {"arm": arm["name"], "set": task["set"], "task": task["id"], "rep": rep, "container": container,
                       "success": bool(check.get("pass")) and got["error"] is None, "check": check,
                       "server_ms": server_split(container, trace), **got}
                with lock:
                    runs.append(run)
                    save()
                    print(f"{task['id']:<14} rep{rep} {arm['name']:<10} {'ok  ' if run['success'] else 'FAIL'} "
                          f"wall={run['wall_ms'] / 1000:5.1f}s turns={len(run['turns']):>2} "
                          + " ".join(f"{k}={v / 1000:.1f}" for k, v in run["stages_ms"].items())
                          + ("" if run["success"] else f"  {run['error'] or check['detail']}"), flush=True)

    with concurrent.futures.ThreadPoolExecutor(len(containers)) as pool:
        for future in [pool.submit(work, c) for c in containers]:
            future.result()
    summary = json.loads(out.read_text(encoding="utf-8"))["summary"]
    for arm, groups in summary["arms"].items():
        for group, row in groups.items():
            print(f"{arm:<10} {group:<8} n={row['n']} ok={row['success']} median={row['median_s']}s mean={row['mean_s']}s "
                  f"turns={row['mean_turns']} {row['mean_stage_s']}")
    print({k: v for k, v in summary.items() if k != "arms"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
