# Lane 8 result: container boot and warm pool

**Target met:** task start to agent-ready from a warm pool is 0.28 s median, against a 2 s limit. The cold start it replaces is 8.96 s median.

## Numbers

Runtime: real-linux-container (upstream computer-use MCP server in the Ubuntu 24.04 XFCE desktop image, linux/arm64), machine mac-m5 (OrbStack). No model is called. Raw results: `bench/results/mac-m5/lane8/`.

Task start is when a task is given a desktop. Agent-ready is the first successful GUI screenshot through a fresh MCP child. Both paths include the task reset (`setup.sh`).

| Path | n | Median | p90 | Max |
| --- | --- | --- | --- | --- |
| Cold start, container created per task | 10 | 8961 ms | 9003 ms | 9118 ms |
| Warm pool claim | 10 | 278 ms | 292 ms | 295 ms |

Cold start breakdown (medians):

- Create the container: 142 ms.
- Start the desktop and copy task files: 176 ms.
- XFCE settle until the first GUI call succeeds: 8333 ms. This is 46 to 48 fail-closed GUI calls before the first success. It is most of the cold cost.
- Reset plus the first GUI call on the claimed container: 0.28 s, as in the pool row.

Pool claim breakdown (medians): reset 115 ms, fresh MCP child and first screenshot about 165 ms.

Pool replacement, off the claim path: 8662 ms median (n=10). The next claim waits for it, untimed. It is shorter than the real-linux baseline task median of 32.2 s, so it can finish during a task.

## Method

`measure_starts.py` runs the cold path 10 times, then a pool of one warm container claimed 10 times. Each claim is followed by a replacement in the background, and the replacement is joined before the next claim. The timed window is never overlapped by another container's start. Every container started by the run is removed.

Run under the browser lock: `lockf -k /tmp/m5-browser.lock uv run python bench/lanes/lane8/measure_starts.py --cold 10 --pool 10`.

## Trade-offs

- **Idle cost.** A warm pool slot holds a running 3 CPU / 4 GiB container while idle. On mac-m5 that is 4 GiB per slot out of 48 GiB, against the three CI runners already running.
- **State reuse.** `setup.sh` resets only known paths and kills known apps. A claimed container can carry app state from the previous task. This lane measures start time only. It does not measure task success on pooled containers. Running the six tasks on pooled containers is the check that is still missing.
- **Crash recovery.** A claim does not restart the desktop. If the previous task left XFCE in a bad state, the claim waits for the readiness deadline and then fails. The pool would need to discard that container and cold-start instead.
- **Product code not changed.** `hcu/osworld/guest_lifecycle.py` and `launcher.py` drive the OSWorld QEMU guest, and the fleet has no KVM host, so a pool there cannot be measured. The pool is implemented only in the bench (`bench/lanes/lane8/measure_starts.py`).

## What broke

Nothing in the runtime. An early version gave up after 10 GUI attempts, before XFCE settled, which is why the readiness check is a deadline now.

`make test` fails on mac-m5 in Go packages `internal/core`, `internal/provider` and `internal/transport` (darwin provider and a Python SDK test), and `pytest tests` reports 16 failures. The same failures occur on unmodified HEAD, checked in a temporary worktree. This lane changes no Go or SDK file. `make test` stops at the first failing Go package, so its later Python steps were run on their own: `runtime_test.py` needs the Linux `gi` module and cannot run on mac-m5.
