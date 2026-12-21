# Lane 1: in-server stage timers

Runtime: real-linux (upstream `computer-use` MCP server in an Ubuntu 24.04 XFCE container, linux/arm64, on mac-m5). Model: claude-haiku-5-5 through the Claude subscription CLI. Tasks: the six frozen tasks in `bench/realrun/tasks.json`.

## Acceptance

Target: every AX and GUI result carries stage times that sum to within 10% of the round trip, on all six real tasks.

**Met.** Every AX and GUI call in both batches passes:

| Batch | Calls | Passing | Max gap | Median server total | Median client round trip |
| --- | --- | --- | --- | --- | --- |
| claude, n = 18 runs | 248 | 248 | 0.32% | 808 ms | 1529 ms |
| replay, n = 18 runs | 246 | 246 | 0.38% | 947 ms | 949 ms |

"Round trip" is the server's own total for the call. The client-side figure is what the harness measured. In replay the two differ by about 1 ms, the stdio transport. In claude mode the client figure is about 0.7 s higher. That gap is the CLI's dispatch and stream handling, not the MCP pipe.

The sum check is partly by construction: host time and IPC time are differences of measured spans. The substantive check is coverage. Provider time not covered by a named phase is 0.0% of the server total, because each operation ends with a named lap for its response assembly and each failure path has its own laps.

## Before and after

| | Before | After |
| --- | --- | --- |
| claude, 6 tasks x 3 reps, median wall | 32.2 s, 18/18 (committed baseline, earlier harness) | 32.9 s, 18/18 |
| replay, t5 only (the one task both sides ran cleanly) | 8.48 s, n = 3 | 8.62 s, n = 3 |

The before figure for claude is the committed baseline. The base binary was not re-run with the model in the same window, so the wall-time overhead of the timers is not measured directly. The t5 replay pair suggests about 2%, which is within the spread of n = 3.

## Corrected stage table (claude, n = 18, 18/18)

The harness timeline has non-overlapping stages that sum to wall. Median per run:

| Stage | Median | Share of wall |
| --- | --- | --- |
| model_ttft (CLI, request and wait for first token) | 7.8 s | 27.4% |
| model_decode | 4.7 s | 18.7% |
| tool_observe | 3.8 s | 11.9% |
| tool_act | 12.5 s | 42.0% |
| finish | 0.0 s | 0.0% |

Server timers, per run (median): all AX and GUI calls 17.9 s, of which GUI model-requested `wait` actions 12.0 s, GUI settle 2.2 s, GUI real input 1.0 s, AX calls other than wait 0.7 s, GUI capture and layout 0.5 s, GUI encode 0.2 s. Median calls per run 12.5, model turns per run 9.5.

Per call (server, median): observe 0.11 s (104 calls), act 2.46 s (144 calls). 116 of 156 GUI calls contain a model-requested wait.

The earlier table in `docs/moonshot/BOTTLENECKS.md` is wrong: it attributed each tool call to the previous turn, so shares overlapped. The corrected table replaces it.

## Replay state on this host

Replay is not usable for before-and-after comparison at present. In most replay runs, the first full-desktop screenshot fails with "full-desktop screenshot capture is unavailable" (the pixel grab returns nothing), and every GUI call in that run then fails. The base binary fails the same way, so this is not caused by the timers. Manual probes of the same calls in a fresh server session passed, so the trigger is not yet identified. Valid replay runs (no capture failure): after, 6 of 18; base, 3 of 18. The replay summaries above use only those.

## What changed

- `computer-use/internal/core/tool_timing.go`: a per-call collector. Each AX and GUI call writes one `tool_timing` line to `COMPUTER_USE_TRACE_FILE`, with total time, time outside provider requests, the provider round trip and its request ids. The MCP result is unchanged: no schema, description or golden change.
- `computer-use/internal/provider/linux_runtime_executor.go`: records each provider round trip.
- `computer-use/native/linux/provider/`: GUI laps (validate, layout, capture, wait, input, input barrier and pacing, settle, capture after, encode, failure paths, response assembly). Also a lap for the first request's provider initialization and for the apps listing.
- `bench/realrun/run_real.py`: sets the timing and trace variables per run, copies each trace out (`--trace-dir`), and attributes stages on one timeline. A tool call now starts when the message that issued it stops, not when the assistant event arrives. Time to first token is its own stage. The stage sum is checked against wall per run.
- `bench/lanes/lane1/stage_check.py` (accounting check) and `summarise.py` (stage table).

## Trade-offs

- Timers are opt-in through the two environment variables. With them off, the provider does no extra work and writes nothing.
- The timings are in the trace file, not the MCP result. Other lanes that need them in process can read the collector; a lane that needs them in the model-visible result would need a golden change and its own review.
- `model_ttft` includes the CLI and the request until the first token. The stream does not split those.
- GUI laps are taken on the normal path and on the error paths. Laps are not taken inside the per-action input helpers, so time inside one input action is one lap.

## Not done

- Instabox (x86-64) cross-check: skipped. The x86 image and the amd64 binary were not built on that box.
- The provider Python tests (1113) pass inside the Linux container. `make test` on the macOS host fails the same way at the base commit: Linux-only Go tests (text read, darwin launch, transport SDK).

## Findings for other lanes

- Model-requested `wait` actions are the largest single item: 12 s of a 33 s run. Lane 2's settle work targets the GUI settle (2.2 s); the waits are a separate target.
- Model time to first token is 27% of wall, with decode 19%.
