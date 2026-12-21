# Lane 10: replay with AX re-resolution, result

**Target not met.** Acceptance was replay success 18/18 (baseline 6/18). With AX re-resolution the replay runs 0/18, because it stops at the first recorded click that the AX tree does not expose.

## Numbers

Runtime: real-linux, upstream `computer-use` MCP (repo HEAD) in an Ubuntu 24.04 XFCE desktop container, arm64. Machine: vps-oracle. Model: none (replay). n = 3 reps for each of the 6 frozen tasks, 18 runs per mode. Both modes were re-run after the final code change.

| Mode | Success | Median wall per run | Per task (success of 3) |
| --- | --- | --- | --- |
| `replay` (recorded coordinates, baseline) | 6/18 | 21.0 s | t2 3, t5 3, t1/t3/t4/t6 0 |
| `replay-ax` (targets re-resolved through AX) | 0/18 | 0.8 s | t1-t4, t6 stop at the first unresolved click; t5 runs all 14 calls and fails its check |

The median wall time is not comparable across the two modes. `replay-ax` stops early, so its wall time is the time to the first failure.

Stage medians per run, `replay-ax`: observe 120 ms, act 123 ms, eval 254 ms. Observe is slower than in the baseline replay because it calls `computer-use observe --json`, which returns bounds, on each resolution.

## Why it stops: AX coverage of the recorded clicks

Annotation (`annotate.py`) read the live AX tree under each recorded click:

- 14 of 34 recorded clicks (41%) have an AX target.
- Desktop icons are not in the AX tree. `xfdesktop` exposes only the window. Clicks on desktop icons (t1, t2, t3, t4, t6 start there) have no target.
- Thunar icon-view items are not in the AX tree. Clicks on files (t1, t2) have no target.
- t4 has a GUI `click` with a `ref`. The GUI schema has no `ref`, so the recording cannot replay it.
- t6 has `select` and `set_value` on refs. The replay has no GUI route for them, so it fails them.
- Two annotated clicks in t2 hit a stray `xfce4-mime-helper` error dialog. The annotation saw a state the recording did not have.

## What changed

- `hcu/osworld/replay.py`: `Replayer` re-resolves each click target through the live AX tree and clicks the element's current centre, in screenshot pixels. A click with no target is never sent, and the recorded coordinates are never used. The first failed step stops the replay. Observe and find calls are not replayed, and fields the public GUI schema rejects are dropped (the baseline replay sends `wait` with `timeout_ms`, which the server rejects).
- `bench/lanes/lane10/annotate.py`, `desktop_ax.py`: annotate the recordings with AX targets, and read AX with bounds.
- `bench/lanes/lane10/recordings/`: the six recordings with the targets (or `null`) on each click.
- `bench/realrun/run_real.py`: `--model replay-ax`. The `replay` mode is unchanged. The runtime label now also covers the arm64 lane machine.
- `tests/test_replay.py`: 15 unit tests for hit testing, ordinal resolution, the no-coordinate rule and the step-stop rule. All pass (`python3 -m unittest tests.test_replay`).
- `bench/results/vps-oracle/real-linux-container/`: the two result files above.

## Trade-offs

- Targets are re-resolved through `computer-use observe --json`, which needs `XDG_RUNTIME_DIR` set to a writable path (the default `/run/user` is not writable in the container). Each resolution costs one observe call (about 0.1 to 0.8 s).
- The MCP text output has no bounds, so the JSON observe is the only way to place a click without its recorded coordinates.
- The annotation runs once on a reset desktop. A target chosen on a different desktop state would be wrong, so each recording is tied to the environment it was annotated in.

## Not done, and what would close the gap

1. Compiled alternatives for the uncovered clicks: launch the app from the harness (desktop icons), and keyboard routes in Thunar (type-ahead, F2) for icon-view files. Each one needs its own check against the frozen checks.
2. A GUI route for ref actions (`select`, `set_value`): resolve the element by name, then use the AX act on that ref.
3. t5 resolves all 4 of its targets and still fails its check. The recording ends with a `find`, so nothing in the replay selects the theme. This needs a closer look at which click selects it.

No model was called. No real OSWorld run was started.
