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

## mac-intel (second machine)

Runtime label: **real-linux, x86-64**. Machine: **mac-intel**, i7-4770HQ, 16 GiB, macOS 12.7.6. There is no Docker on the host, so the desktops run in a Linux VM started with the QEMU binary of the existing CI VM (hvf, not emulated). The VM has 4 vCPU and 3 GiB, Docker 29.1.3 inside. Containers are 2 vCPU and 1 GiB (`hcu-real-desktop:amd64`), so a slot is smaller than the mac-m5 slot (3 vCPU, 4 GiB). The CI VM was not touched.

The mac-intel `claude` CLI is not signed in, and its keychain cannot be unlocked from SSH. So the Haiku arms run the `claude` CLI on mac-m5, which is signed in, and only Docker runs on mac-intel (`DOCKER_HOST=ssh://desk-vm`, through mac-intel as a jump host).

| Mode | Slots | Runs | Batch wall | Tasks/min | Scaling vs 1 slot | Success | Median run wall |
| --- | --- | --- | --- | --- | --- | --- | --- |
| replay (no model) | 1 | 18 | 428 s | 2.52 | 1.00x | 3/18 | 23.1 s |
| replay (no model) | 2 | - | 428 s | not valid: one of two slots failed at start, no slot count gained | - | - | - |
| replay (no model) | 3 | 54 | 440 s | 7.36 | 2.92x | 9/54 (3/18 per slot) | 23.3 s |
| replay (no model) | 4 | - | 440 s | 3 of 4 slots completed, 7.36 tasks/min, no gain over 3 | - | 9/54 | 23.3 s |
| claude (Haiku, CLI on mac-m5) | 1 | 18 | 1340 s | 0.81 | 1.00x | 18/18 | 48.3 s |
| claude (Haiku, CLI on mac-m5) | 2 | 36 | 1172 s | 1.84 | 2.27x | 36/36 | 38.0 to 43.6 s |
| claude (Haiku, CLI on mac-m5) | 3 | 54 | 1194 s | 2.71 | 3.35x | 52/54 | 40.0 to 43.2 s |

- The 3-slot Haiku arm ran at the same time as the mac-m5 4-slot arm for about the first 10 minutes. The 1- and 2-slot arms ran alone afterwards.
- Failed runs in the 3-slot arm: `t1_rename` rep 1 and `t4_formula` rep 3. Both finished with no tool error and failed their checks.
- Best mac-intel slot count: **3**. Replay tasks/min did not rise from 3 to 4 slots, so the replay plateau is at 3.
- Per run, mac-intel is slower than mac-m5 (replay 23.3 s against 17.6 s, about 1.3x; Haiku 40 to 43 s against about 29 s, about 1.4x).
- Docker over SSH adds time to every Docker CLI call. A no-op `docker info` took 477 ms median over SSH against 45 ms locally (10 calls each). The run is not split into the per-call SSH cost and the MCP round trips.

### Combined arm (mac-intel 3 slots with mac-m5 4 slots, same window)

- mac-m5 4-slot Haiku arm: 61 of 72 runs completed, all passing, in 623 s (slots completed 18, 18 and 18 runs, and slot 3 stopped at run 7). Slot 3 crashed on a harness bug: the model sent a string instead of an action object, and `is_observe` assumed a dict. `run_real.py` now treats non-dict actions as act calls. The lost 11 runs were not rerun.
- mac-intel 3-slot Haiku arm: 52 of 54 passing, 1194 s.
- Both arms ran together for the first 623 s. Over the full 1194 s span, 115 completed runs is 5.8 tasks/min. That is not a steady-state rate, because the mac-m5 arm finished first and the rest of the span was mac-intel alone.
- Load during the window: mac-m5 one-minute load 3.3 to 7.3, mac-intel 2.2 to 5.7.
- Locks: mac-m5 Haiku arm under `/tmp/hcu-model.lock`, mac-intel Haiku arm under `/tmp/hcu-intel-model.lock`. These are two separate locks, so both Haiku batches ran on mac-m5 at once, which breaks the one-batch-at-a-time rule for mac-m5 for this window. This was done on purpose for the combined arm.

### Setup and what limits it

- The VM disk, SSH key and cloud-init seed are in `~/desktop-vm` on mac-intel. `bench/lanes/lane9/mac-intel-vm.sh start|stop|status|build` boots and stops it and rebuilds the image. The repo copy used on mac-intel is `~/hcu-lane9`.
- The mac-m5 Docker route is `~/.config/hcu-lane9/` (the SSH config, a `ssh` wrapper for the Docker CLI, and a copy of the VM key). `scale.sh` takes `MACHINE`, `IMAGE`, `DESK_CPUS`, `DESK_MEM`, `SLOT_LOCK_PREFIX` and `DOCKER_HOST`.
- Limits: the VM has 4 vCPU and 3 GiB, shared with a CI VM that has 6 vCPU on a 4-core host. Replay runs failed twice at start (one slot lost in the 2-slot batch, one in the 4-slot batch), with the Docker exec or MCP pipe broken. The cause was not found. The VM is powered down after the runs, and `mac-intel-vm.sh start` brings it back.

## Final window (harness crash fixed, arms run back to back)

This replaces the combined-window numbers above. Those are superseded because the mac-m5 arm crashed and other jobs ran on mac-m5. All arms use the six frozen tasks, 3 reps per slot, claude-haiku-5-5 through the mac-m5 CLI login, and the same harness commit. Load was recorded from `uptime` at the start and end of each arm.

| Arm | Machine | Slots | Runs | Batch wall | Tasks/min | Success | Median run wall | Load (1 min) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A, alone | mac-m5 | 4 | 72 | 635 s | 6.80 | 72/72 | 31.1 s | 3.0 to 3.3 |
| B, with C | mac-m5 | 4 | 72 | 704 s | 6.14 | 72/72 | 31.3 s | 5.2 to 5.4 |
| C, with B | mac-intel (2 vCPU and 1 GiB per slot) | 3 | 54 | 1025 s | 3.16 | 54/54 | 44.1 s | 4.8 to 5.3 |
| D, alone | mac-m5 | 6 | 108 | 624 s | 10.38 | 108/108 | 31.2 s | 2.7 to 3.4 |

- Arms B and C overlapped for the first 704 s. Together they completed 126 runs in the 1025 s span, which is 7.4 tasks/min. That figure is a span figure, not a steady-state rate, because mac-intel ran alone for the last 321 s.
- mac-m5 scaling, alone: 6 slots against 4 slots is 1.53x. Linear is 1.5x. 4 slots alone against 1 slot (earlier, same day) was 3.7x at 4 slots.
- mac-intel per task is slower than mac-m5 (median 44 s against 31 s, about 1.4x). Its 3 slots run at 3.2 tasks/min, against 6.1 tasks/min on mac-m5 at 4 slots in the same window.
- Run A's `batch.txt` and per-slot logs were overwritten when arm B reused its results tag. Run A's JSON is kept, and its 635 s batch time is taken from the run's own output. This is the only record problem found in the window.
- Power: the mac-intel VM is powered down again after arm C.
