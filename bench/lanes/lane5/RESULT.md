# Lane 5: semantic-first routing

Result: **acceptance met** on the screenshot target (total screenshot calls down 38%, target 30%) with success unchanged at 18/18. Median screenshots per run stayed at 1, so the gain is in the tail of runs, not the typical run. **No overall speed gain was shown:** mean wall time is 43.4 s before and 43.2 s after. The median (46.7 s to 37.5 s) looks faster, but the mean does not, and n=3 per task is too few to separate it from noise. t6 got slower (mean 61.8 s to 74.7 s).

## Change

`instructions/hybrid.md`: the screenshot bullet in "Work Efficiently" now starts with AX. The first observation is `apps` or `observe`, a named control listed by AX is acted on by its ref, and a GUI screenshot is taken only when the question is visual, one `find` still lists no match, or the target has no AX ref. The base policy and the other guides are unchanged.

## Runs

Real runtime: upstream `computer-use` MCP (repo HEAD, 60e24af, same server source as the lane baseline) in an Ubuntu 24.04 XFCE container, arm64, 2 vCPU, 1.9 GiB cap, on a vps-oracle host outside the CI slice. Model: claude-haiku-5-5 through the claude CLI, driven from mac-m5 with `DOCKER_HOST` pointing at the container. Six frozen tasks, three reps each, n=18 per side, both batches on the same container and host.

- Before: base plus `instructions/hybrid.md` at 60e24af (sha256 72bed1cb85...).
- After: base plus the edited `hybrid.md` (sha256 750ebc7464...).
- Raw results: `results/before-claude.json`, `results/after-claude.json`.

Screenshot calls count GUI calls with a `screenshot` action, plus AX `observe` calls with `full` or `screenshot`.

| Task | Screenshots per run before (median, all) | after (median, all) | Wall before, mean (median) | Wall after, mean (median) |
| --- | --- | --- | --- | --- |
| t1 rename | 1 [1,1,1] | 1 [1,1,1] | 25.5 s (25.5) | 26.2 s (25.8) |
| t2 move | 6 [2,6,9] | 1 [1,1,3] | 54.5 s (46.9) | 36.5 s (37.5) |
| t3 cell | 1 [1,1,2] | 1 [2,1,1] | 38.3 s (35.2) | 49.2 s (37.5) |
| t4 formula | 2 [1,3,2] | 1 [1,1,1] | 65.2 s (64.0) | 51.2 s (42.2) |
| t5 setting | 1 [1,1,1] | 1 [1,1,1] | 15.3 s (15.5) | 21.7 s (19.1) |
| t6 copy-paste | 1 [1,2,1] | 2 [1,2,2] | 61.8 s (61.8) | 74.7 s (76.0) |
| **All (n=18)** | **median 1, mean 2.06, total 37** | **median 1, mean 1.28, total 23** | **mean 43.4 s (median 46.7)** | **mean 43.2 s (median 37.5)** |

Success: 18/18 before, 18/18 after (all six checks passed in every run).

Stage medians per run (ms, before to after): model_call 10052 to 6451, tool_observe 16429 to 14716, tool_act 60493 to 53372, startup, eval and teardown unchanged.

## Trade-offs and caveats

- The screenshot drop is concentrated in t2 (median 6 to 1) and t4 (2 to 1). t6 rose slightly (1 to 2), and t3 is unchanged. The effect is therefore task-dependent.
- Only three reps per task. Per-task medians move by a single call, so the per-task differences are not reliable on their own; the total count is more stable.
- Wall time: mean is 43.4 s before and 43.2 s after, so no overall speed gain was shown. Per task, t2 and t4 are faster and t3, t5 and t6 slower; t6 is the largest (mean 61.8 s to 74.7 s). Stage medians show lower model-call time, but the turn count was not recorded, and the wall-time noise at n=3 per task is larger than these differences.
- The before and after batches ran back to back on one container, not interleaved, so host load differs between them.
- Model calls ran from mac-m5 (claude CLI, Haiku) against the vps container, as directed. Results are not comparable to the mac-m5 container baseline (32.2 s median), which ran on a different host.
- The JSON `meta.runtime` string says "x86-64" because `run_real.py` only names arm64 for mac-m5. The machine is arm64.
- A one-rep canary (t1) ran first and passed (1/1, 30.4 s). It is not counted in the results. Its single-rep run overwrote `bench/realrun/recordings/t1_rename.json`; that file was restored from git and is not changed in this branch.
- Screenshots are still taken in most runs (median 1), so the routing rule did not remove the first observation. A stronger rule, or a model-side change, would be needed to remove it entirely.

## Not done

- No instruction revision beyond this one was tested. Product text change needs its own evaluation attempt before merge, which this run is.
