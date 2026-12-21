# Real-runtime bench (Linux desktop container)

Runs the upstream `computer-use` MCP server (repo HEAD, built for linux/arm64 or linux/amd64 with
`CGO_ENABLED=0`) inside an Ubuntu 24.04 desktop container: Xvfb, XFCE, AT-SPI and the repo's embedded
Linux provider. Nothing in the path is simulated. The desktop, the accessibility tree, the screenshots,
the input and the checks are all real.

Two modes, same six tasks (`tasks.json`, the cua-benchmark prompts t1-t6 with `tasks/setup.sh` and
`tasks/check.py` from that set):

| Mode | Model | What it measures |
| --- | --- | --- |
| `claude` | claude-haiku-5-5 through the Claude subscription (claude CLI) | the whole loop: model turns, AX and GUI calls, checks |
| `replay` | none | the recorded tool calls of the first passing `claude` run of each task, sent to the same server with no model: runtime stages only |

## Setup (done once per Docker host)

```bash
# 1. the upstream binary for the container's architecture
cd computer-use && CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath \
  -ldflags "-s -w -X main.version=$(cat ../VERSION)" -o ../artifacts/computer-use-linux-arm64 ./cmd/computer-use
# 2. the desktop image (Dockerfile.desktop; COMPUTER_USE_PYTHON_BINARY is pinned to /usr/bin/python3)
bench/realrun/build_image.sh artifacts/computer-use-linux-arm64 hcu-real-desktop:arm64
# 3. one container, then the desktop starts on the first run
docker run -d --name hcu-real-m5 --shm-size=1g --memory=4g --cpus=3 hcu-real-desktop:arm64
```

Run:

```bash
lockf -k /tmp/m5-browser.lock uv run python bench/realrun/run_real.py --model claude --reps 3 --machine mac-m5
lockf -k /tmp/m5-browser.lock uv run python bench/realrun/run_real.py --model replay --reps 3 --machine mac-m5
```

Results: `bench/results/<machine>/real-linux-container/<model>-<UTC time>.json`.

## Things that were not obvious (and fixed in this recipe)

- The Claude CLI silently drops an MCP server named `computer-use`: it is reserved. The server is
  registered as `hcu`, so the tools are `mcp__hcu__AX` and `mcp__hcu__GUI`.
- The MCP child must load the desktop session first (`source /tmp/session.env; exec computer-use mcp`).
  Started bare, the provider fails with `provider_startup_failed`.
- The first screenshot right after the desktop starts can fail while XFCE settles. `prepare()` makes a
  bounded number of warm-up calls.
- The subscription CLI runs with `--tools ""`. Only the two MCP tools remain. Without it, the built-in
  tools (including a shell) come back, which the no-shell variant must not have.
- Each MCP result for a screenshot carries the base64 image as text in the JSON, so `result_chars` is
  not a token count. Use the turn usage for tokens.

## Stage definitions (real runtime)

- `startup`: from spawning the claude CLI to its first stream event (CLI start, MCP handshake, tool search).
- `model_call`: sum over model turns of message start to message stop (includes time to first token).
- `tool_observe`: sum over AX `apps`, `observe`, `find` calls and GUI calls whose actions are only
  `screenshot` or `zoom`. Round trip from the message that issued the call to its tool result.
- `tool_act`: all other AX and GUI calls, including the settle waits inside GUI calls (`wait` actions).
- `eval`: `check.py` run in the container after the task.
- `teardown`: closing the CLI after its result.

`tool_*` times are sums over calls. Parallel tool calls overlap, so their sum can exceed wall time.
