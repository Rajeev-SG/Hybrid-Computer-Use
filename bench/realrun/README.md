# Real-runtime bench (Linux desktop container)

Runs the upstream `computer-use` MCP server (repo HEAD, built for linux/arm64 or linux/amd64 with
`CGO_ENABLED=0`) inside an Ubuntu 24.04 desktop container: Xvfb, XFCE, AT-SPI and the repo's embedded
Linux provider. Nothing in the path is simulated. The desktop, the accessibility tree, the screenshots,
the input and the checks are all real.

Haiku drives every run through the Claude subscription CLI. The task sets:

| Set | Files | Use |
| --- | --- | --- |
| `frozen` (t1-t6) | `tasks.json`, `tasks/` | development and headline numbers |
| `heldout` (h1-h6) | `heldout/` | an earlier held-out set; its transcripts have been read, so it is a development set now |
| `heldout_apps` (a1-a6) | `heldout_apps/` | headline numbers only, with a web browser and a PDF viewer; do not read its transcripts while tuning |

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

Run. Each arm is one server binary; build one per tree you want to compare:

```bash
uv run python bench/realrun/run_real.py --reps 5 --set frozen,heldout_apps --containers hcu-real \
  --arm base=artifacts/base --arm new=artifacts/new --out bench/results/<machine>/<name>.json
```

All arms run a task back to back in the same container, in an order that rotates, so a slow host or a slow
provider falls on every arm alike. Several containers (`--containers a,b`) finish sooner but share the CPU;
use one container on a quiet machine for headline numbers. The result file holds every run with its turns,
tool calls and server timers, a summary per arm and set, and the paired saving against the first arm with a
bootstrap 95% interval. Git ignores `bench/results/`.

`checks/` holds scripted checks without a model, for use inside a container: `menu_dialog_freeze.py` (does
Thunar survive a menu item that opens a dialog?), `slow_pages.py` (does a wait end before a slow page is
there?) and `open_ownership.py` (does `open` send later input only to the application it opened?). Copy the folder and the binaries in, load `/tmp/session.env`, and run them there.

`recordings/` holds recorded tool calls from the first baseline. This runner does not replay them.

## Things that were not obvious (and fixed in this recipe)

- The Claude CLI silently drops an MCP server named `computer-use`: it is reserved. The server is
  registered as `hcu`, so the tools are `mcp__hcu__AX` and `mcp__hcu__GUI`.
- The MCP child must load the desktop session first (`source /tmp/session.env; exec computer-use mcp`).
  Started bare, the provider fails with `provider_startup_failed`.
- XFCE needs 20 to 30 s after its start before the panel and the desktop icons are there. `prepare()` waits
  for both and for a screenshot that succeeds.
- The subscription CLI runs with `--tools ""`. Only the two MCP tools remain. Without it, the built-in
  tools (including a shell) come back, which the no-shell variant must not have.
- Each MCP result for a screenshot carries the base64 image as text in the JSON, so `result_chars` is
  not a token count. Use the turn usage for tokens.

## Stages

The stages partition the wall time, from sending the prompt to the result event, without overlap:

- `cli`: the CLI before each API request, and its tail after the last message;
- `api_ttft`: from the API request (`requesting` status event) to `message_start`;
- `api_decode`: `message_start` to `message_stop`;
- `tools`: `message_stop` to the last tool result of that message.

`server_ms` splits the tool time with the server's own timers: `gui.wait` is time inside requested waits,
`gui.settle` the stillness check after input, `snapshot.render_tree` the accessibility tree read, and so on.
A tool's time must not be measured from the `message_stop` of an earlier turn or by summing calls of one
message: the calls of one message run one after another, and the sum then exceeds the wall time.
