"""Run the HCU bench: one observe -> model -> parse -> act -> settle -> verify loop per task.

    uv run --with pillow python -m bench.run --model stub --reps 3 --machine mac-m5
    uv run --with pillow python -m bench.run --model claude --reps 3 --machine mac-m5

--model stub    replays each task's recorded plan (no LLM; noise-free non-model stages)
--model claude  claude-haiku-5-5 through the Claude subscription login (claude CLI)

Results go to bench/results/<machine>/simulated/<model>-<UTC time>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import platform
import socket
import statistics
import subprocess
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from bench import desktop
from bench.models import MODEL_ID, ClaudeSession, StubModel

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
TASKS_FILE = HERE / "tasks.json"
# Top-level stages. model_call contains the TTFT and decode sub-stages.
STAGES = ["setup", "capture", "a11y", "encode", "prompt_build", "model_call",
          "parse", "dispatch", "settle", "eval", "teardown"]


def parse_reply(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the reply")
    obj = json.loads(text[start:end + 1])
    if not isinstance(obj, dict) or not isinstance(obj.get("actions"), list):
        raise ValueError('reply has no "actions" list')
    return obj


def step_text(task: dict, step: int, last_results: list, tree: str) -> str:
    parts = []
    if step == 1:
        parts.append("TASK: " + task["prompt"])
    parts.append(f"STEP {step}")
    parts.append("LAST_RESULTS: " + json.dumps(last_results))
    parts.append("OBSERVATION (accessibility tree of the focused window):\n" + tree)
    parts.append("The attached image is the screenshot of the desktop.")
    return "\n".join(parts)


class Stages:
    def __init__(self, sink: dict):
        self.sink = sink

    @contextmanager
    def __call__(self, key: str):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.sink[key] = self.sink.get(key, 0.0) + (time.perf_counter() - t0) * 1000


def run_task(task: dict, rep: int, mode: str, args) -> dict:
    stages: dict[str, float] = {}
    timed = Stages(stages)
    usage: dict[str, float] = defaultdict(float)
    ttfts: list[float] = []
    step_log: list[dict] = []
    retries = 0
    error = None
    done = False
    last_results: list = []

    wall0 = time.perf_counter()
    with timed("setup"):
        world = desktop.new_world(task)
        model = StubModel(task["plan"]) if mode == "stub" else ClaudeSession(MODEL_ID)
        model.start()

    try:
        for step in range(1, args.max_steps + 1):
            if (time.perf_counter() - wall0) > args.task_timeout:
                error = "task timeout"
                break
            slog: dict[str, float] = {}
            st = Stages(slog)
            with st("capture"):
                img = desktop.render(world)
            with st("a11y"):
                tree = desktop.a11y_text(world)
            with st("encode"):
                b64, mime, variant = desktop.encode(img)
            with st("prompt_build"):
                text = step_text(task, step, last_results, tree)

            batch = None
            image = b64
            for attempt in range(3):
                with st("model_call"):
                    res = model.turn(text, image, mime)
                for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"):
                    usage[key] += float(res.usage.get(key) or 0)
                if res.usage.get("cost_usd"):
                    usage["cost_usd"] += float(res.usage["cost_usd"])
                ttfts.append(res.ttft_ms)
                slog["model_ttft"] = slog.get("model_ttft", 0.0) + res.ttft_ms
                slog["model_decode"] = slog.get("model_decode", 0.0) + max(res.total_ms - res.ttft_ms, 0.0)
                try:
                    with st("parse"):
                        batch = parse_reply(res.text)
                    break
                except (ValueError, json.JSONDecodeError) as exc:
                    retries += 1
                    text = f"Your reply was not valid ({exc}). Reply with ONLY the JSON object."
                    image = None
            if batch is None:
                error = "unparseable model reply after retries"
                step_log.append({"step": step, "stages_ms": {k: round(v, 2) for k, v in slog.items()}})
                break

            results = []
            for action in batch["actions"]:
                key = "settle" if action.get("type") == "wait_for" else "dispatch"
                try:
                    with st(key):
                        info = desktop.apply(world, action)
                    results.append({"action": action.get("type"), "ok": True, "info": info})
                except desktop.ActionError as exc:
                    results.append({"action": action.get("type"), "ok": False, "error": str(exc)})
            last_results = results

            for key, value in slog.items():
                if key in ("model_ttft", "model_decode"):
                    continue
                stages[key] = stages.get(key, 0.0) + value
            step_log.append({"step": step, "actions": len(batch["actions"]),
                             "stages_ms": {k: round(v, 2) for k, v in slog.items()},
                             "a11y_chars": len(tree), "image_b64_chars": len(b64),
                             "results": results, "variant": variant})
            if batch.get("done"):
                done = True
                break
    finally:
        with timed("teardown"):
            model.close()

    with timed("eval"):
        checks = []
        for spec in task["checks"]:
            ok, detail = desktop.check(world, spec)
            checks.append({"kind": spec["kind"], "pass": bool(ok), "detail": detail})
    checks_pass = all(c["pass"] for c in checks)
    wall_ms = (time.perf_counter() - wall0) * 1000

    return {
        "task": task["id"], "rep": rep, "mode": mode,
        "success": bool(checks_pass and done and error is None),
        "checks_pass": checks_pass, "done_signalled": done, "checks": checks,
        "steps": len(step_log), "retries": retries, "error": error,
        "wall_ms": round(wall_ms, 2),
        "stages_ms": {k: round(stages.get(k, 0.0), 2) for k in STAGES},
        "model": {
            "calls": len(ttfts),
            "ttft_ms_median": round(statistics.median(ttfts), 2) if ttfts else None,
            "ttft_ms_sum": round(sum(ttfts), 2),
            "decode_ms_sum": round(sum(s.get("model_decode", 0.0) for s in step_log_stage_dicts(step_log)), 2),
            "input_tokens": int(usage["input_tokens"]),
            "cache_creation_input_tokens": int(usage["cache_creation_input_tokens"]),
            "cache_read_input_tokens": int(usage["cache_read_input_tokens"]),
            "output_tokens": int(usage["output_tokens"]),
            "cost_usd": round(usage["cost_usd"], 6) if usage.get("cost_usd") else None,
            "token_source": "reported" if mode == "claude" else "estimated",
        },
        "steps_log": step_log,
    }


def step_log_stage_dicts(step_log: list[dict]) -> list[dict]:
    return [entry.get("stages_ms", {}) for entry in step_log]


def summarise(runs: list[dict]) -> dict:
    by_task: dict[str, list[dict]] = defaultdict(list)
    for run in runs:
        by_task[run["task"]].append(run)
    per_task = {}
    for task_id, rs in by_task.items():
        per_task[task_id] = {
            "reps": len(rs),
            "success": sum(r["success"] for r in rs),
            "median_wall_ms": round(statistics.median(r["wall_ms"] for r in rs), 1),
            "median_steps": statistics.median(r["steps"] for r in rs),
            "median_retries": statistics.median(r["retries"] for r in rs),
            "median_total_input_tokens": statistics.median(
                r["model"]["input_tokens"] + r["model"]["cache_creation_input_tokens"]
                + r["model"]["cache_read_input_tokens"] for r in rs),
            "median_new_input_tokens": statistics.median(r["model"]["input_tokens"] for r in rs),
            "median_output_tokens": statistics.median(r["model"]["output_tokens"] for r in rs),
        }
    total_wall = sum(r["wall_ms"] for r in runs) or 1.0
    stage_totals = {k: sum(r["stages_ms"].get(k, 0.0) for r in runs) for k in STAGES}
    stage_share = {k: round(v / total_wall * 100, 2) for k, v in stage_totals.items()}
    stage_median = {k: round(statistics.median(r["stages_ms"].get(k, 0.0) for r in runs), 2) for k in STAGES}
    ttft_all = [r["model"]["ttft_ms_median"] for r in runs if r["model"]["ttft_ms_median"] is not None]
    model_share = round(stage_totals["model_call"] / total_wall * 100, 2)
    return {
        "runs": len(runs),
        "success": sum(r["success"] for r in runs),
        "median_wall_ms": round(statistics.median(r["wall_ms"] for r in runs), 1),
        "per_task": per_task,
        "stage_median_ms_per_run": stage_median,
        "stage_share_pct_of_wall": stage_share,
        "top3_stages_by_share": sorted(stage_share, key=stage_share.get, reverse=True)[:3],
        "model_ttft_ms_median_of_runs": round(statistics.median(ttft_all), 1) if ttft_all else None,
        "model_call_share_pct": model_share,
    }


def micro_stages(tasks: list[dict], n: int = 30) -> dict:
    """Median cost of render, accessibility serialise and encode with nothing else running."""
    out = {}
    for task in tasks:
        world = desktop.new_world(task)
        render, tree_ms, enc = [], [], []
        for _ in range(n):
            t0 = time.perf_counter()
            img = desktop.render(world)
            t1 = time.perf_counter()
            desktop.a11y_text(world)
            t2 = time.perf_counter()
            b64, mime, variant = desktop.encode(img)
            t3 = time.perf_counter()
            render.append((t1 - t0) * 1000)
            tree_ms.append((t2 - t1) * 1000)
            enc.append((t3 - t2) * 1000)
        variants = {}
        for fmt, kwargs, _mime, label in desktop.ENCODE_VARIANTS:
            times = []
            for _ in range(n):
                t0 = time.perf_counter()
                buf = io.BytesIO()
                source = img if fmt == "PNG" else img.convert("RGB")
                source.save(buf, format=fmt, **kwargs)
                times.append((time.perf_counter() - t0) * 1000)
            variants[label] = {"encode_ms": round(statistics.median(times), 3), "bytes": len(buf.getvalue())}
        out[task["id"]] = {
            "encode_variants": variants,
            "render_ms": round(statistics.median(render), 3),
            "a11y_ms": round(statistics.median(tree_ms), 3),
            "encode_ms": round(statistics.median(enc), 3),
            "encode_variant": variant,
            "image_b64_chars": len(b64),
            "a11y_chars": len(desktop.a11y_text(world)),
        }
    return out


def machine_meta(machine: str, mode: str) -> dict:
    try:
        rev = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        rev = "unknown"
    meta = {
        "machine": machine,
        "platform": platform.platform(), "arch": platform.machine(),
        "cpu_count": os.cpu_count(), "python": platform.python_version(),
        "repo_rev": rev, "mode": mode,
        "tasks_sha256": hashlib.sha256(TASKS_FILE.read_bytes()).hexdigest(),
    }
    if mode == "claude":
        meta["model"] = MODEL_ID
        meta["claude_cli"] = subprocess.run(["claude", "--version"], capture_output=True, text=True,
                                            timeout=20).stdout.strip()
    return meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", choices=["stub", "claude"], default="stub")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--tasks", default="all", help="comma-separated task ids, or all")
    parser.add_argument("--machine", default=socket.gethostname().split(".")[0])
    parser.add_argument("--out", default=None, help="results directory (default bench/results/<machine>)")
    parser.add_argument("--max-steps", type=int, default=10)
    parser.add_argument("--task-timeout", type=float, default=240.0)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--micro", action="store_true",
                        help="time render, accessibility serialise and encode alone, 30 iterations per task")
    args = parser.parse_args(argv)

    tasks = json.loads(TASKS_FILE.read_text(encoding="utf-8"))
    if args.list:
        for task in tasks:
            print(task["id"], "-", task["prompt"][:90])
        return 0
    if args.tasks != "all":
        wanted = set(args.tasks.split(","))
        tasks = [t for t in tasks if t["id"] in wanted]
    out_dir = Path(args.out) if args.out else HERE / "results" / args.machine / "simulated"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    if args.micro:
        micro = micro_stages(tasks)
        out_file = out_dir / f"micro-{stamp}.json"
        out_file.write_text(json.dumps({"meta": machine_meta(args.machine, "micro"), "micro": micro},
                                       indent=2) + "\n", encoding="utf-8")
        for task_id, row in micro.items():
            print(f"{task_id:<14} render {row['render_ms']:6.2f} ms  a11y {row['a11y_ms']:6.3f} ms  "
                  f"encode {row['encode_ms']:6.2f} ms  ({row['encode_variant']}, {row['image_b64_chars']} chars)")
        print(f"\nwrote {out_file}")
        return 0

    runs = []
    for task in tasks:
        for rep in range(1, args.reps + 1):
            run = run_task(task, rep, args.model, args)
            runs.append(run)
            print(f"{task['id']:<14} rep{rep} success={run['success']!s:<5} steps={run['steps']} "
                  f"wall={run['wall_ms'] / 1000:6.2f}s retries={run['retries']} "
                  f"model={run['stages_ms']['model_call'] / 1000:6.2f}s err={run['error']}")

    summary = summarise(runs)
    out_file = out_dir / f"{args.model}-{stamp}.json"
    payload = {"meta": machine_meta(args.machine, args.model), "summary": summary, "runs": runs}
    out_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"\nwrote {out_file}")
    print(f"success {summary['success']}/{summary['runs']}  median wall {summary['median_wall_ms'] / 1000:.2f}s")
    print("top stages by share of wall:", ", ".join(
        f"{k} {summary['stage_share_pct_of_wall'][k]}%" for k in summary["top3_stages_by_share"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
