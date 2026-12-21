"""Check that every AX and GUI call's stage times account for its round trip (lane 1 acceptance).

    uv run python bench/lanes/lane1/stage_check.py bench/results/mac-m5/real-linux-container/replay-<stamp>.json

Reads the per-run trace files named in a run_real.py result (--trace-dir). Each tool call has:

- a `tool_timing` line from the server: total_ms (the call's round trip inside the server),
  provider_roundtrip_ms (every provider request it made) and request_ids;
- one `linux_provider_diagnostic` stage=timing line per provider request: the provider's totalMs and
  its named phases (phasesMs).

Stages per call: host_ms (server time outside provider requests), ipc_ms (provider round trip minus
the provider's own total: pipes, JSON, stderr and the decode), and the provider phases. The provider
total minus its named phases is `unlapped`. The call passes when host + ipc + named phases is within
10% of total, and every provider request has a timing line.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

TOLERANCE = 0.10


def read_trace(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def provider_timings(records: list[dict]) -> dict[str, dict]:
    timings: dict[str, dict] = {}
    for record in records:
        if record.get("kind") != "linux_provider_diagnostic" or record.get("stage") != "timing":
            continue
        try:
            body = json.loads(record.get("diagnostic", ""))
        except (TypeError, json.JSONDecodeError):
            continue
        timings[record.get("request_id", "")] = body
    return timings


def check_call(call: dict, timings: dict[str, dict]) -> dict:
    total = float(call["total_ms"])
    roundtrip = float(call["provider_roundtrip_ms"])
    host = float(call["host_ms"])
    request_ids = call.get("request_ids") or []
    missing = [rid for rid in request_ids if rid not in timings]
    phases: dict[str, float] = {}
    provider_total = 0.0
    for rid in request_ids:
        body = timings.get(rid)
        if body is None:
            continue
        provider_total += float(body.get("totalMs", 0.0))
        for name, value in (body.get("phasesMs") or {}).items():
            phases[name] = phases.get(name, 0.0) + float(value)
    named = sum(phases.values())
    ipc = roundtrip - provider_total
    unlapped = provider_total - named
    accounted = host + ipc + named
    gap = abs(accounted - total) / total if total > 0 else 0.0
    ok = not missing and gap <= TOLERANCE and ipc >= -0.5 and host >= -0.5
    return {
        "tool": call.get("tool"), "action": call.get("action"),
        "total_ms": total, "host_ms": host, "ipc_ms": ipc, "provider_total_ms": provider_total,
        "phases_ms": phases, "unlapped_ms": unlapped, "accounted_ms": accounted,
        "gap_pct": round(gap * 100, 2), "missing_provider_timing": missing, "ok": ok,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    result = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    calls: list[dict] = []
    runs_checked = 0
    count_mismatch = []
    for run in result["runs"]:
        trace = run.get("trace_file")
        if not trace or not Path(trace).exists():
            continue
        runs_checked += 1
        records = read_trace(Path(trace))
        timings = provider_timings(records)
        run_calls = [check_call(r, timings) for r in records if r.get("kind") == "tool_timing"]
        # The server logs its calls in the order the client sent them, so the
        # i-th tool_timing line is the i-th client tool call.
        client = run.get("tool_calls", [])
        if len(client) != len(run_calls):
            count_mismatch.append((run["task"], run["rep"], len(client), len(run_calls)))
        for index, item in enumerate(run_calls):
            item["task"] = run["task"]
            item["rep"] = run["rep"]
            item["client_ms"] = client[index]["ms"] if index < len(client) and len(client) == len(run_calls) else None
            calls.append(item)

    if not calls:
        print("no tool_timing lines found; run with --trace-dir")
        return 1
    passed = sum(c["ok"] for c in calls)

    def med(key: str) -> float:
        return round(statistics.median(c[key] for c in calls), 2)

    phase_names = sorted({name for c in calls for name in c["phases_ms"]})
    paired = [c for c in calls if c["client_ms"] is not None]
    summary = {
        "source": argv[1],
        "runs_with_trace": runs_checked,
        "runs_with_call_count_mismatch": count_mismatch,
        "calls": len(calls),
        "calls_passing": passed,
        "tolerance_pct": TOLERANCE * 100,
        "unlapped_share_pct": round(100 * sum(c["unlapped_ms"] for c in calls) / sum(c["total_ms"] for c in calls), 2),
        "median_client_round_trip_ms": round(statistics.median(c["client_ms"] for c in paired), 2) if paired else None,
        "median_server_total_ms_paired": round(statistics.median(c["total_ms"] for c in paired), 2) if paired else None,
        "median_total_ms": med("total_ms"),
        "median_host_ms": med("host_ms"),
        "median_ipc_ms": med("ipc_ms"),
        "median_unlapped_ms": med("unlapped_ms"),
        "median_gap_pct": round(statistics.median(c["gap_pct"] for c in calls), 2),
        "max_gap_pct": max(c["gap_pct"] for c in calls),
        "phase_median_ms": {name: round(statistics.median(c["phases_ms"].get(name, 0.0) for c in calls), 2)
                            for name in phase_names},
        "failures": [c for c in calls if not c["ok"]][:10],
    }
    out = Path(argv[1]).with_suffix(".stage_check.json")
    out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "failures"}, indent=2))
    print(f"wrote {out}")
    return 0 if passed == len(calls) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
