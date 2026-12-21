"""Lane 8: task start to agent-ready, cold container versus a warm pool.

    lockf -k /tmp/m5-browser.lock uv run python bench/lanes/lane8/measure_starts.py --cold 10 --pool 10

Cold start: create a desktop container from the image, start the desktop, copy the task files in,
reset the task state (setup.sh), then start a fresh computer-use MCP child and take the first
screenshot. Agent-ready is the first successful GUI call.

Warm pool: a container with the desktop already up and the task files already copied is claimed.
The timed part is the same reset plus the fresh MCP child and first screenshot. Replacing the
claimed container (cold start, in the background) happens between timed claims and is recorded
separately, so it is not counted in the claim time.

No model is called. The runtime is the upstream computer-use MCP server in the same image that
bench/realrun uses. Raw results go to bench/results/<machine>/lane8/.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
REALRUN = REPO / "bench" / "realrun"
sys.path.insert(0, str(REALRUN))
import run_real as rr  # noqa: E402  (shared docker exec, MCP client and reset helpers)

IMAGE = "hcu-real-desktop:arm64"
RUN_FLAGS = ["--shm-size=1g", "--memory=4g", "--cpus=3"]
TASK_FILES = [(REALRUN / "tasks.json", "tasks.json"), (REALRUN / "tasks" / "check.py", "check.py"),
              (REALRUN / "tasks" / "setup.sh", "setup.sh")]
READY_DEADLINE_S = 120.0


def docker(*args: str, timeout: float = 120.0) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def create_container(name: str) -> None:
    done = docker("run", "-d", "--name", name, *RUN_FLAGS, IMAGE)
    if done.returncode:
        raise RuntimeError(f"docker run failed: {done.stderr.strip()}")


def remove_container(name: str) -> None:
    docker("rm", "-f", name)


def start_desktop(name: str) -> None:
    rr.dx(name, ["bash", "-c", "/usr/local/bin/start_desktop.sh"], timeout=60)


def copy_task_files(name: str) -> None:
    subprocess.run(["docker", "exec", "--user", "root", name, "bash", "-c",
                    "mkdir -p /bench && chown agent /bench"], check=True, capture_output=True)
    for src, dst in TASK_FILES:
        subprocess.run(["docker", "cp", str(src), f"{name}:/bench/{dst}"], check=True,
                       capture_output=True)
    subprocess.run(["docker", "exec", "--user", "root", name, "chown", "-R", "agent", "/bench"],
                   check=True, capture_output=True)


def reset(name: str) -> float:
    t0 = time.perf_counter()
    rr.reset_task(name)
    return (time.perf_counter() - t0) * 1000


def agent_ready(name: str) -> tuple[float, int]:
    """Fresh MCP child, first GUI screenshot. Returns (ms, attempts) at the first success.

    The GUI call fails closed while XFCE is still settling, so each attempt is a real MCP round
    trip, and the next attempt starts as soon as the last one returns. Attempts are bounded by a
    deadline, not a sleep.
    """
    t0 = time.perf_counter()
    attempt = 0
    while time.perf_counter() - t0 < READY_DEADLINE_S:
        attempt += 1
        mcp = None
        try:
            mcp = rr.Mcp(name)
            reply = mcp.call({"jsonrpc": "2.0", "id": mcp._next(), "method": "tools/call", "params": {
                "name": "GUI", "arguments": {"actions": [{"type": "screenshot"}]}}})
            if "screenshot_returned" in json.dumps(reply):
                return (time.perf_counter() - t0) * 1000, attempt
        except (OSError, ValueError):
            pass
        finally:
            if mcp is not None:
                mcp.close()
    raise RuntimeError(f"{name}: no successful GUI call within {READY_DEADLINE_S:.0f} s ({attempt} attempts)")


def prepare_warm(name: str) -> dict:
    """Everything a pool does before a container is claimed: create, desktop, files, first call."""
    t0 = time.perf_counter()
    create_container(name)
    t_created = time.perf_counter()
    start_desktop(name)
    copy_task_files(name)
    t_files = time.perf_counter()
    _, attempts = agent_ready(name)
    t_ready = time.perf_counter()
    return {"create_ms": (t_created - t0) * 1000, "desktop_and_files_ms": (t_files - t_created) * 1000,
            "warm_call_ms": (t_ready - t_files) * 1000, "prepare_total_ms": (t_ready - t0) * 1000,
            "warm_attempts": attempts}


def cold_run(name: str) -> dict:
    prep = prepare_warm(name)
    try:
        reset_ms = reset(name)
        ready_ms, attempts = agent_ready(name)
    finally:
        remove_container(name)
    # A cold start is the same preparation a pool does, plus the claim (reset and agent-ready).
    return {"reset_ms": reset_ms, "ready_ms": ready_ms, "ready_attempts": attempts,
            "total_ms": prep["prepare_total_ms"] + reset_ms + ready_ms, "prepare": prep}


def pool_run(tag: str, reps: int) -> list[dict]:
    """A pool of one warm container, replaced between claims."""
    runs: list[dict] = []
    current = f"lane8-{tag}-pool-0"
    warm_prep = prepare_warm(current)
    for i in range(1, reps + 1):
        claimed = current
        reset_ms = reset(claimed)
        ready_ms, attempts = agent_ready(claimed)
        runs.append({"rep": i, "reset_ms": reset_ms, "ready_ms": ready_ms, "ready_attempts": attempts,
                     "total_ms": reset_ms + ready_ms, "warm_prepare_ms": warm_prep["prepare_total_ms"]})
        # Replacement starts in the background; the next claim waits for it, untimed.
        current = f"lane8-{tag}-pool-{i}"
        replacement: dict = {}

        def replace(old=claimed, new=current, out=replacement):
            remove_container(old)
            out.update(prepare_warm(new))

        worker = threading.Thread(target=replace)
        worker.start()
        worker.join()
        warm_prep = replacement
        runs[-1]["replacement_prepare_ms"] = replacement["prepare_total_ms"]
    remove_container(current)
    return runs


def stats(values: list[float]) -> dict:
    ordered = sorted(values)
    p90 = ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))]
    return {"n": len(values), "median_ms": round(statistics.median(values), 1),
            "p90_ms": round(p90, 1), "max_ms": round(max(values), 1)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cold", type=int, default=10)
    parser.add_argument("--pool", type=int, default=10)
    parser.add_argument("--machine", default="mac-m5")
    args = parser.parse_args()

    tag = uuid.uuid4().hex[:6]
    cold: list[dict] = []
    pool: list[dict] = []
    try:
        for i in range(1, args.cold + 1):
            name = f"lane8-{tag}-cold-{i}"
            got = cold_run(name)
            cold.append({"rep": i, **got})
            print(f"cold {i:2d}: total {got['total_ms'] / 1000:6.2f}s  ready {got['ready_ms'] / 1000:5.2f}s "
                  f"reset {got['reset_ms'] / 1000:5.2f}s attempts {got['ready_attempts']}", flush=True)
        if args.pool:
            pool = pool_run(tag, args.pool)
            for run in pool:
                print(f"pool {run['rep']:2d}: total {run['total_ms'] / 1000:6.2f}s  ready {run['ready_ms'] / 1000:5.2f}s "
                      f"reset {run['reset_ms'] / 1000:5.2f}s replace {run['replacement_prepare_ms'] / 1000:6.2f}s",
                      flush=True)
    finally:
        listed = docker("ps", "-aq", "--filter", f"name=lane8-{tag}-")
        for cid in listed.stdout.split():
            docker("rm", "-f", cid)

    summary = {
        "cold_task_start_to_ready": stats([r["total_ms"] for r in cold]) if cold else None,
        "pool_claim_task_start_to_ready": stats([r["total_ms"] for r in pool]) if pool else None,
        "pool_claim_reset_only": stats([r["reset_ms"] for r in pool]) if pool else None,
        "pool_replacement_prepare": stats([r["replacement_prepare_ms"] for r in pool]) if pool else None,
    }
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = REPO / "bench" / "results" / args.machine / "lane8"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"starts-{stamp}.json"
    out_file.write_text(json.dumps({"machine": args.machine, "runtime": "upstream computer-use MCP in the "
                                    "Linux arm64 Ubuntu 24.04 desktop container", "image": IMAGE,
                                    "run_flags": RUN_FLAGS, "summary": summary, "cold": cold, "pool": pool},
                                   indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"wrote {out_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
