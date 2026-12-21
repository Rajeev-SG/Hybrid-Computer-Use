"""Corrected stage table for lane 1 from run_real.py results and their traces.

    uv run python bench/lanes/lane1/summarise.py bench/lanes/lane1/runs/after/claude-<stamp>.json

Stage shares are of wall, from the harness timeline (non-overlapping, summing to wall). The GUI
and AX split comes from the server's own timers in the trace (sums per run, then medians): input,
wait, settle, capture and encode inside GUI calls; everything else is AX.
A replay run is valid only when no GUI capture failed; the flag is printed so both sides are counted alike.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage_check import check_call, provider_timings, read_trace  # noqa: E402

GUI_GROUPS = {
    "gui_wait": ["gui.wait"],
    "gui_input": ["gui.input", "gui.input_barrier", "gui.input_pacing"],
    "gui_settle": ["gui.settle"],
    "gui_capture": ["gui.capture_pixels", "gui.layout", "gui.capture_after"],
    "gui_encode": ["gui.encode"],
}


def median(values):
    values = list(values)
    return round(statistics.median(values), 1) if values else None


def run_breakdown(run: dict) -> dict:
    """Server-side milliseconds for one run, by group, from its trace."""
    out = {k: 0.0 for k in GUI_GROUPS}
    out.update({"gui_other": 0.0, "ax": 0.0, "server_total": 0.0, "calls": 0})
    trace = run.get("trace_file")
    if not trace or not Path(trace).exists():
        return out
    records = read_trace(Path(trace))
    timings = provider_timings(records)
    for record in records:
        if record.get("kind") != "tool_timing":
            continue
        call = check_call(record, timings)
        out["calls"] += 1
        out["server_total"] += call["total_ms"]
        if record.get("tool") == "AX":
            out["ax"] += call["total_ms"]
            continue
        covered = 0.0
        for group, names in GUI_GROUPS.items():
            value = sum(call["phases_ms"].get(name, 0.0) for name in names)
            out[group] += value
            covered += value
        out["gui_other"] += call["total_ms"] - covered
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    path = Path(argv[1])
    result = json.loads(path.read_text(encoding="utf-8"))
    runs = result["runs"]
    model = result["meta"]["mode"]
    stage_keys = ["startup", "model_ttft", "model_decode", "tool_observe", "tool_act", "finish"]
    valid = []
    for run in runs:
        errors = [c.get("error_text", "") for c in run.get("tool_calls", []) if c.get("is_error")]
        capture_failed = any("capture is unavailable" in e for e in errors)
        valid.append(not capture_failed and run["success"])
    chosen = [r for r, ok in zip(runs, valid) if ok]
    wall = [r["wall_ms"] for r in chosen]
    median_wall = median(wall)
    lines = {
        "model": model,
        "machine": result["meta"]["machine"],
        "runs": len(runs),
        "success": sum(r["success"] for r in runs),
        "valid_for_timing": len(chosen),
        "median_wall_s": round(statistics.median(wall) / 1000, 2) if wall else None,
        "stage_median_ms": {},
        "stage_share_pct": {},
        "stage_sum_max_gap_pct": max(r["stage_sum_gap_pct"] for r in runs),
    }
    for key in stage_keys:
        values = [r["stages_ms"].get(key, 0.0) for r in chosen]
        lines["stage_median_ms"][key] = median(values)
        lines["stage_share_pct"][key] = round(100 * sum(values) / sum(wall), 1) if wall else None
    breakdown = [run_breakdown(r) for r in chosen]
    lines["server"] = {
        "median_server_total_ms_per_run": median(b["server_total"] for b in breakdown),
        "median_calls_per_run": median(b["calls"] for b in breakdown),
        **{f"median_{k}_ms_per_run": median(b[k] for b in breakdown)
           for k in list(GUI_GROUPS) + ["gui_other", "ax"]},
    }
    per_task = {}
    for run in chosen:
        per_task.setdefault(run["task"], []).append(run["wall_ms"])
    lines["per_task_median_wall_s"] = {t: round(statistics.median(v) / 1000, 2) for t, v in per_task.items()}
    out = path.with_suffix(".summary.json")
    out.write_text(json.dumps(lines, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(lines, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
