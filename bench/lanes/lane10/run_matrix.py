"""Run the compiled routes in the desktop container, per tier set, and write the result file.

    lockf -k /tmp/m5-browser.lock lockf -k /tmp/hcu-model.lock \\
        env DOCKER_HOST=ssh://<docker-host> uv run --with opencv-python-headless --with numpy \\
        python -m bench.lanes.lane10.run_matrix --sets default,visual,model --reps 3

Tier sets:
  default  ax, route, visual, model (the full resolver)
  visual   ax and route disabled, so visual then model (keyboard tier forced off)
  model    ax, route and visual disabled, so the model tier runs every step

Each run: reset the desktop, run the route, run the task's objective check. The check decides
success; the route's step post-conditions only gate tier fallback.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from bench.lanes.lane10.route_run import run_route
from bench.realrun.run_real import TASKS, eval_task, prepare, reset_task

LANE = Path(__file__).resolve().parent
COMPILED = LANE / "compiled"
RESULTS = LANE.parent.parent.parent / "bench" / "results" / "vps-oracle" / "real-linux-container"
TIER_SETS = {
    "default": {"ax", "route", "visual", "model"},
    "visual": {"visual", "model"},
    "model": {"model"},
}


def run_set(container: str, name: str, tasks: list[dict], reps: int) -> dict:
    enabled = TIER_SETS[name]
    runs = []
    for task in tasks:
        route_path = COMPILED / f"{task['id']}.json"
        for rep in range(1, reps + 1):
            reset_task(container)
            outcome = run_route(container, route_path, enabled)
            check, eval_ms = eval_task(container, task["id"])
            runs.append({"task": task["id"], "rep": rep, "set": name,
                         "success": bool(check.get("pass")) and outcome["ok"],
                         "route_ok": outcome["ok"], "check": check,
                         "wall_ms": outcome["wall_ms"], "eval_ms": round(eval_ms, 1),
                         "steps": outcome["steps"], "model_tokens": outcome["model_tokens"]})
            print(json.dumps({"set": name, "task": task["id"], "rep": rep,
                              "success": runs[-1]["success"], "wall_s": round(outcome["wall_ms"] / 1000, 2),
                              "tiers": [s["tier"] for s in outcome["steps"]]}), flush=True)
    return {"summary": summarize(name, runs), "runs": runs}


def summarize(name: str, runs: list[dict]) -> dict:
    tier_steps: Counter = Counter()
    tier_ms: dict[str, list[float]] = defaultdict(list)
    tier_fail: Counter = Counter()
    for run in runs:
        for step in run["steps"]:
            if step["tier"]:
                tier_steps[step["tier"]] += 1
            for attempt in step["attempts"]:
                tier_ms[attempt["tier"]].append(attempt["ms"])
                if not attempt["ok"]:
                    tier_fail[attempt["tier"]] += 1
    per_task = {}
    for run in runs:
        per_task.setdefault(run["task"], []).append(run["success"])
    tokens = {"input": sum(r["model_tokens"]["input"] for r in runs),
              "output": sum(r["model_tokens"]["output"] for r in runs),
              "calls": sum(r["model_tokens"]["calls"] for r in runs)}
    return {
        "set": name,
        "runs": len(runs),
        "success": sum(r["success"] for r in runs),
        "median_wall_ms": round(statistics.median(r["wall_ms"] for r in runs), 1) if runs else None,
        "per_task": {t: f"{sum(v)}/{len(v)}" for t, v in per_task.items()},
        "steps_resolved_by_tier": dict(tier_steps),
        "failed_attempts_by_tier": dict(tier_fail),
        "median_attempt_ms_by_tier": {t: round(statistics.median(v), 1) for t, v in tier_ms.items()},
        "model_tokens": tokens,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--container", default="hcu-lane10")
    parser.add_argument("--sets", default="default,visual,model")
    parser.add_argument("--tasks", default="all")
    parser.add_argument("--reps", type=int, default=3)
    args = parser.parse_args()
    prepare(args.container)
    tasks = [t for t in TASKS if args.tasks == "all" or t["id"] in args.tasks.split(",")]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    sets = {}
    for name in args.sets.split(","):
        sets[name] = run_set(args.container, name, tasks, args.reps)
        print(json.dumps(sets[name]["summary"]), flush=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"compiled-route-{stamp}.json"
    out.write_text(json.dumps({"sets": sets, "args": vars(args)}, indent=1) + "\n")
    print("wrote", out.name, flush=True)


if __name__ == "__main__":
    main()
