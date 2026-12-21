# Lane 9: parallel task throughput per machine

Runtime label: **real-linux** (upstream `computer-use` MCP server in an Ubuntu 24.04 XFCE container, linux/arm64).
Machine: **mac-m5**, one container per slot, 3 vCPU and 4 GiB each (the `bench/realrun/` recipe).
Model: claude-haiku-5-5 through the Claude subscription CLI (claude batches only).
Tasks: the six frozen tasks in `bench/realrun/tasks.json`, 3 reps each, so n = 18 per slot.

Driver: `bench/lanes/lane9/scale.sh <slots> <replay|claude> <reps>`. It starts one container per slot, waits until each desktop takes captures, then runs `run_real.py` per slot under `/tmp/hcu-slot-<i>.lock`. Claude batches also run under `/tmp/hcu-model.lock`.

## Result: target met

Acceptance: tasks per minute within 80% of linear scaling, success unchanged.

| Mode | Slots | Runs | Batch wall | Tasks/min | Scaling vs 1 slot | Success | Median run wall |
| --- | --- | --- | --- | --- | --- | --- | --- |
| claude (Haiku) | 1 | 18 | 621 s | 1.74 | 1.00x | 18/18 | 31.2 s |
| claude (Haiku) | 4 | 72 | 670 s | 6.45 | 3.71x (93% of linear) | 72/72 | 28.6 s |
| replay (no model) | 1 | 18 | 299 s | 3.61 | 1.00x | 3/18 | 17.6 s |
| replay (no model) | 2 | 36 | 297 s | 7.27 | 2.01x (100%) | 3/18 per slot | 17.6 s |
| replay (no model) | 3 | 54 | 299 s | 10.82 | 3.00x (100%) | 3/18 per slot | 18.0 s |
| replay (no model) | 4 | 72 | 299 s | 14.45 | 4.00x (100%) | 3/18 per slot | 18.0 s |

- Claude success is 18/18 at 1 slot and 72/72 at 4 slots. The frozen baseline was 18/18.
- Replay success is 3/18 at every slot count. It is not 6/18 as in `docs/moonshot/BOTTLENECKS.md`, which replays a different run. Parallelism does not change replay success.
- Batch wall includes container start and the desktop readiness wait.

## Trade-offs and what broke

- A fresh container needs about 9 s before it takes captures. The first attempt timed runs without that wait and gave 1/18 replay success. Those results were discarded, and `scale.sh` now waits per slot.
- The four-slot claude batch made 72 Haiku runs in one batch under the model lock. It uses the same subscription quota as serial runs.
- Each slot used about 330 MiB against its 4 GiB limit (`docker stats`, idle). Memory was not measured under load.
- Other lanes' containers were running on mac-m5 during these batches, and load stayed between about 5 and 9. Their load is not isolated from these numbers.
- Only mac-m5 was used. vps-oracle had `hcu-lane10` running, so it was not free. Instabox is lane 2's box and was not started. Neither is measured.
- `make test` fails in `internal/core`, `internal/provider` and `internal/transport`. The same packages fail on the base commit with this lane's files absent, so the failures are pre-existing and not caused by this lane.

## Files

- `bench/lanes/lane9/scale.sh`: slot driver.
- `bench/lanes/lane9/results/<mode>-k<slots>-reps<n>/`: `batch.txt`, `warmup.txt`, per-slot JSON, and the per-slot logs for the replay batches. The replay k2–k4 batches wrote one JSON each, because the slots' timestamped files collided, so their numbers come from the logs.
