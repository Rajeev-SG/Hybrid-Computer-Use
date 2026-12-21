# Lane 7 result: streaming parse (act on the first action early)

**Target: not met, and the lane's premise does not hold on this runtime.** No product code changed.

## Numbers

Runtime: real-linux (upstream `computer-use` MCP in an Ubuntu 24.04 XFCE container, linux/arm64), machine mac-m5, model claude-haiku-5-5 through the claude CLI. Frozen tasks t1-t6, 3 reps each, n = 18 runs, 18/18 success, 166 model messages that contain a tool call.

| Quantity (median over messages with a tool call) | ms |
| --- | --- |
| message start -> first tool_use block starts | 164 |
| message start -> the CLI's `assistant` event (current dispatch point) | 222 |
| message start -> first tool_use block complete (input fully streamed) | 428 |
| message start -> message stop | 458 |

Run wall time, median over 18 runs: 25.5 s (the moonshot baseline was 32.2 s; this batch ran at lower load, so the two are not directly comparable).

Acceptance asked for at least 30% less time from reply start to first action dispatched. The measured ceiling is zero or negative, not 30%:

- The CLI already issues the action when the first tool_use block opens. Its `assistant` event (222 ms) lands at about the block start (164 ms), not at message end.
- A streaming parser has to wait for the block's arguments to finish streaming before it can act (428 ms). Dispatching on the complete block would be about 200 ms later than the CLI does now.
- `reduction_pct` by the adapter's own formula reads -92.5%. That is the same gap seen from the other side.

## Why there is no product change

`hcu/osworld/agent_loop.py` does not dispatch actions. It starts the guest agent turn and reads the trace and done files after the turn ends. Actions are dispatched by the agent CLI running inside the guest, and the bench's claude CLI dispatches its own MCP calls. A streaming change would have to live in the CLI, which this repo does not own.

## What remains

The only headroom in the reply is the decode before the first action: 164 ms median to the block start, and more when the model writes text first. Shortening that needs a smaller reply or fewer text tokens before the call, which is a prompt or routing change (lanes 5 and 6), not streaming parse.

## Trade-offs and breakage

- Nothing broke: 18/18 success, and no action was lost or reordered, because nothing changed in the action path.
- Limit of the measurement: the `assistant` event is taken as the dispatch point. The MCP call's own start time is not visible in the stream, so the 222 ms figure is a proxy for dispatch, not a measured dispatch.
- `make test` fails in `computer-use/internal/transport` (Go) and `sdk/python` (test_code). This branch touches only `bench/lanes/lane7/`, so these failures are unrelated to this change. I did not check them against the base commit.

## Files

- `bench/lanes/lane7/stream_timing.py`: block-level timing adapter. It reuses `bench/realrun/run_real.py` for the container, the claude command and the checks.
- `bench/lanes/lane7/results/stream-20261221T195116Z.json`: the 18-run batch with per-message rows.
