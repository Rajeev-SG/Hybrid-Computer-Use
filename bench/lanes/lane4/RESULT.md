# Lane 4: accessibility token diet, result

**Target not met.** The frozen target was AX result size down 50% on the real `apps`, `observe` and `find` calls, with every ref still present. A ref-preserving projection reaches about 29% at most on the measured output, so the lane's projection was not built.

## Measurement (real-linux, mac-m5, no model)

- Runtime: upstream `computer-use` at this branch's base (`moonshot`), Linux arm64 binary in the `hcu-real-desktop:arm64` container, XFCE desktop.
- Apps: Thunar, LibreOffice Calc, gedit, XFCE settings. The task set's apps, one MCP session.
- Calls: 88 AX calls (21 observe, 63 find, plus apps). All succeeded. Harness: `bench/lanes/lane4/dump_ax.py`.
- n is one session over four apps, not the six-task batch.

| Call | n | Median chars |
| --- | --- | --- |
| observe | 21 | 561 |
| find | 63 | 849 |

Output bytes by line type (baseline, 101,324 chars in total):

| Line type | Share |
| --- | --- |
| Node lines with a ref | 24% |
| Property lines (`/description`, `/match`, `/value`, states) | 28% |
| find match header | 12% |
| Duplicate `match=N ref=` lines in find | 6% |
| Other (envelope, notes, window list) | 31% |

## Simulated projections (same dumps, text-level, refs compared)

| Projection | Reduction | Refs lost |
| --- | --- | --- |
| Drop the duplicate `match=N ref=` lines and `/match: "true"` in find | 17% | 0 |
| Also drop every `/description` line | 29% | 0 |

Node lines carry the refs, and the duplicated menu bar and group lines each have their own ref. Removing them would lose refs, so no ref-preserving projection gets to 50%.

## Not done

- No Go change and no `ax_projection.go`. The projection was not implemented because it cannot meet the target without losing refs.
- No `go test -bench` projection benchmark.
- No `run_real.py --model claude` batch. The model lock was busy with other lanes and this lane's result does not depend on it.

## Trade-offs for a future attempt

- Dropping `/description` removes the help text the model uses to pick controls, so it is a behaviour risk, not a free saving.
- The find duplicate lines (6%) are the only pure dedupe found. They change model-visible text, so they need the contract golden regenerated and their own review.
