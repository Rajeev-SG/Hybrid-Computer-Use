# Lanes

Eleven lanes for the parallel workers. Baselines are from [BOTTLENECKS.md](BOTTLENECKS.md). Capacity is from [CAPACITY.md](CAPACITY.md).

Rules for every lane:

- Benchmark on the real runtime (`bench/realrun/`) first. The simulated bench (`bench/`) is only for loop shape.
- `bench/tasks.json` and `bench/realrun/tasks/` are frozen. A lane adds its own file under `bench/lanes/<lane>/`.
- Do not change `instructions/` without a new evaluation attempt. Do not mix instruction revisions in one run.
- MCP-visible changes (tool schemas, descriptions, errors) need the contract golden regenerated, and that change is its own review.
- Builds take `lockf -k /tmp/m5-build.lock`. Desktop and browser runs take `lockf -k /tmp/m5-browser.lock`.
- Claude subscription calls share one quota. Lanes that call the model run one at a time per machine.

## Lane 1: real-runtime instrumentation (do first)

- **Hypothesis:** the 2.8 s median observe and 5.3 s median act calls cannot be split into capture, tree, encode, dispatch and settle, because the server reports only round trips. In-server timers make every later lane measurable.
- **Files:** `computer-use/internal/core/` (timing fields in the result record only), `computer-use/native/linux/provider/gui_dispatch.py` (timer hooks), a new `bench/lanes/lane1/`.
- **Machine:** mac-m5 (Linux arm64 container). Cross-check on Instabox (x86-64).
- **Acceptance (frozen):** every AX and GUI result carries stage times that sum to within 10% of the round trip, on all six real tasks.
- **Benchmark:** `bench/realrun/run_real.py --model replay` (no model, noise-free).

## Lane 2: settle tuning (event-driven wait)

- **Hypothesis:** GUI calls end in fixed `wait` actions, median act call 5.3 s. An event-driven settle (wait for the AX change or the frame change, with a cap) removes most of that.
- **Files:** `computer-use/native/linux/provider/gui_dispatch.py` (`wait_for_gui_settle`), `computer-use/internal/core/ax_settle.go`, `computer-use/runtime_tests/test_gui_settle_frames.py`.
- **Machine:** Instabox (x86-64 XFCE, a second architecture for the settle numbers).
- **Acceptance (frozen):** median act-call time on the six real tasks down at least 40%, with no added failures in 18 runs.
- **Benchmark:** `run_real.py --model replay` before and after, then one `--model claude` batch.

## Lane 3: observation pipeline (capture, encode, diff, downscale)

- **Hypothesis:** frame capture and encode are not yet split out, and a changed-frame check could skip re-encoding an unchanged screen. JPEG at 1280x800 is about 2.5x faster than PNG.
- **Files:** `computer-use/native/linux/provider/gui_capture.py`, `computer-use/native/linux/provider/foundation.py` (`SCREENSHOT_MAX_BASE64_CHARS`), `computer-use/runtime_tests/test_gui_capture.py`.
- **Machine:** mac-m5 (desktop container).
- **Acceptance (frozen):** observe-call median down 30% on the six real tasks, screenshot bytes down 50%, and no regression in the task checks.
- **Benchmark:** `bench/run.py --micro` (isolated encode) and `run_real.py --model claude` (end to end).

## Lane 4: accessibility token diet

- **Hypothesis:** the full tree is the largest prompt component (800 rows = 54.6k characters in the simulated h1 task). A compact projection (role, name, ref; subtree around the target) cuts tokens without losing the needed refs.
- **Files:** a new `computer-use/internal/core/ax_projection.go` and its test; no change to `ax_public_request.go`.
- **Machine:** mac-intel (Go build and unit tests; no model call needed for the size check).
- **Acceptance (frozen):** the AX result size on the real `apps`, `observe` and `find` calls is down 50%, with every ref the current runs used still present.
- **Benchmark:** `go test ./internal/core -run Projection -bench .`, plus one `run_real.py --model claude` batch to confirm success.

## Lane 5: semantic-first routing

- **Hypothesis:** GUI screenshots are the most expensive observe calls, and Haiku takes screenshots first even when AX already has the target. Making AX the default route for named controls cuts screenshot calls.
- **Files:** `instructions/hybrid.md` (needs a new evaluation attempt, see rules), `bench/lanes/lane5/`.
- **Machine:** mac-m5 (Haiku calls).
- **Acceptance (frozen):** screenshot calls per task down 30%, success 18/18 unchanged.
- **Benchmark:** `run_real.py --model claude` before and after, same six tasks, three reps.

## Lane 6: fewer round trips (batched and speculative actions)

- **Hypothesis:** the model takes about 2.5 turns per task against 1.2 for the minimal plan. Batching the known steps (rename: open, select, rename, confirm) in one GUI call removes turns, and the model-call time goes with them.
- **Files:** `bench/lanes/lane6/` (prompt and batch plan), `computer-use/internal/contract/published_values.go` only if a batch limit changes (golden regen required).
- **Machine:** mac-m5 (Haiku).
- **Acceptance (frozen):** model turns per run down from about 10.7 to at most 8, success 18/18.
- **Benchmark:** `run_real.py --model claude`, turns counted from the stream events.

## Lane 7: streaming parse (act on the first action early)

- **Hypothesis:** a turn's actions are dispatched only after the whole reply. Acting on the first complete action while the rest streams hides decode time.
- **Files:** `hcu/osworld/agent_loop.py` (turn loop, product side), `bench/lanes/lane7/` (bench adapter).
- **Machine:** mac-m5 (Haiku, streamed).
- **Acceptance (frozen):** time from reply start to first action dispatched down at least 30%, no action lost or reordered in 18 runs.
- **Benchmark:** the stream-json events from `run_real.py --model claude`.

## Lane 8: container boot, snapshot and pool reuse

- **Hypothesis:** the desktop container starts in seconds, and the 0.9 s startup per run plus session setup can be amortised by a warm pool. OSWorld QEMU VM timings cannot be measured: no KVM host exists in the fleet, so this lane covers Linux containers only.
- **Files:** `hcu/osworld/guest_lifecycle.py`, `hcu/osworld/launcher.py`, a new `bench/lanes/lane8/`.
- **Machine:** mac-m5 (OrbStack).
- **Acceptance (frozen):** task-start to agent-ready from a warm pool at most 2 s, down from a cold container start (measure the cold baseline first).
- **Benchmark:** time the start-to-ready for 10 cold and 10 pooled starts.

## Lane 9: parallel task throughput per machine

- **Hypothesis:** runs are serial. Each container takes about 3 vCPU and 4 GiB, so the number of safe parallel desktops per machine is a measured question, not a guess.
- **Files:** `hcu/osworld/run_queue.py`, `hcu/osworld/run_task.py`, `bench/lanes/lane9/`.
- **Machine:** Instabox (2 slots), mac-m5 (3 slots, lock-wrapped), vps-oracle (1 slot, 2 GiB, outside the CI slice).
- **Acceptance (frozen):** tasks per minute at the slot count within 80% of linear scaling, success unchanged.
- **Benchmark:** `run_real.py` with one container per slot, same six tasks.

## Lane 10: replay and compiled workflows

- **Hypothesis:** the same six tasks repeat. A recorded, parameter-checked replay with a live verify step should need no model calls for the fixed part.
- **Files:** a new `hcu/osworld/replay.py` and its test, `bench/lanes/lane10/`. The replay in `bench/realrun/` already exists as the baseline.
- **Machine:** vps-oracle (stub-replay runs, one container).
- **Acceptance (frozen):** replay success 18/18 (today 6/18, because of coordinate drift). Replay must re-resolve targets through AX before it clicks coordinates.
- **Benchmark:** `run_real.py --model replay`, success and wall time.

## Lane 11: transport overhead (MCP stdio vs daemon socket)

- **Hypothesis:** the MCP stdio path and the daemon socket add a per-call cost that the observe and act round trips include. Measuring it separates transport from the runtime.
- **Files:** `computer-use/internal/transport/daemon_client.go`, `computer-use/internal/transport/mcp_transport.go` (not core).
- **Machine:** mac-intel (Go on Intel, no desktop needed for a no-op call).
- **Acceptance (frozen):** p50 round trip for a no-op AX call at most 2 ms on the daemon path, with the stdio figure reported beside it.
- **Benchmark:** `go test ./internal/transport -bench .` plus the no-op loop.

## Machine assignment

| Machine | Lanes | Notes |
| --- | --- | --- |
| mac-m5 | 1, 3, 5, 6, 7, 8 | Haiku calls and containers; one model-calling lane at a time |
| Instabox | 2, 9 | Real XFCE, second architecture; start and stop per run |
| mac-intel | 4, 11 | Go builds and unit benchmarks only |
| vps-oracle | 10 (and 9, one slot) | Under 2 GiB, outside the CI slice; one job at a time |
| vps-hetzner | none | Production; no lane work until the owner decides on the reference run |
