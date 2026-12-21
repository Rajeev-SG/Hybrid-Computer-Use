# Lane 6 result: fewer round trips (batched actions)

Runtime: real-linux (upstream `computer-use` MCP in an Ubuntu 24.04 XFCE arm64 container), machine mac-m5, model claude-haiku-5-5 through the claude CLI. Six frozen tasks, 3 reps each, n = 18 per arm.

## Target

Model turns per run down from about 10.7 to at most 8, success 18/18. **Not met.** Median turns fell from 10 to 9, and success rose from 17/18 to 18/18.

## Before and after

| Metric (median unless stated) | Baseline (no addendum) | Batching addendum |
| --- | --- | --- |
| Success | 17/18 | 18/18 |
| Model turns per run (median / mean) | 10 / 11.6 | 9 / 10.6 |
| Tool calls per run | 13 | 10.5 |
| AX and GUI observe calls per run | 5 | 4 |
| Wall time per task | 31.85 s | 31.84 s |
| Act call (median) | 4.7 s | 5.2 s |
| Observe call (median) | 1.5 s | 1.6 s |

The baseline median turn count is 10, not the 10.7 in the lane description. The 10.7 figure is not reproduced by this run; the mean is 11.6.

Results are in `baseline/` and `batching/` (per-run JSON, same harness).

## What changed

- `bench/realrun/run_real.py` gets a `--system-extra <file>` option. It appends a bench-only text to the system prompt. The product instructions under `instructions/` are not changed. Runs with the option do not overwrite the replay recordings.
- `bench/lanes/lane6/batching.md` is the addendum. It is generic: batch steps whose targets are already known into one GUI call, and read the AX act diff before calling observe again. It does not name any task, step or coordinate.

## Trade-offs and caveats

- Wall time did not change. The turns removed were cheap; the time is in the act calls.
- The success difference (17/18 vs 18/18) is not evidence for batching. The one baseline failure was the model signalling `TASK_COMPLETE` while the file was not yet renamed. With n = 18 the difference is noise.
- The addendum is a prompt change. Adopting it in product would need `instructions/` to change, which requires a new evaluation attempt under the lane rules. This result does not establish that.
- A run that stopped at the model lock was restarted; no partial data was kept.

## Not done

- No second batching variant was tried. Going from 9 to 8 turns would need a stronger lever, for example a contract change that lets an AX act return a post-action observation in the same call. That is an MCP-visible change and would need its own golden review.

## Checks

- `gofmt` clean. `go vet` and `go test` were not clean on this Mac, and the failures are in packages this lane did not touch (`internal/core` text read, `internal/provider` Darwin launch, `internal/transport`, and the Python SDK test).
- `tests/` (root pytest): 458 passed, 16 failed, 33 skipped. No failing test imports `bench/realrun`.
- `computer-use/runtime_test.py` could not run here: it needs the `gi` module.

## Runtime lever: GUI input results carry the focused window's tree (opt-in)

Step 1, from the 36 recorded runs above: 399 model turns, 79 act-then-observe pairs in the call sequence. 67 of those pairs are a GUI input batch followed by an AX observe. The pair count is an upper bound on removable turns, because a pair may share one model message.

Step 2: `COMPUTER_USE_GUI_SETTLED_TREE=1` makes a successful GUI input batch also return the tree of the focused window. The full-desktop screenshot that GUI results already carry stays the fallback. The switch is off by default, so the tool schema, descriptions and default results are unchanged and the contract golden is not regenerated. `run_real.py --gui-settled-tree` sets it.

Step 3: same six tasks, 3 reps per arm, same binary, no prompt addendum, mac-m5, claude-haiku-5-5, real-linux.

| Metric | Switch off | Switch on |
| --- | --- | --- |
| Success | 17/18 | 18/18 |
| Model turns per run (median / mean) | 9 / 10.9 | 10 / 11.6 |
| Tool calls per run (median) | 11.5 | 11.5 |
| Act-then-observe pairs (all 18 runs) | 44 | 45 |
| Wall time per task (median) | 31.0 s | 31.4 s |

Result: no turn saving. The model still issues the AX observe after a GUI batch even when the tree is already in the result. The turn-count difference is within run-to-run noise. The lever is not kept as a recommendation; it stays in the tree as an opt-in switch for later experiments.
