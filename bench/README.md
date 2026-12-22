# HCU bench (simulated desktop)

A frozen task set and a per-stage timer for the observe -> model -> act ->
settle -> verify loop. It runs in two modes: `stub` (a recorded plan replays,
no model, noise-free non-model stages) and `claude` (claude-haiku-5-5 through
the Claude subscription login of the `claude` CLI; no API key).

```bash
make bench MACHINE=mac-m5          # stub: 3 reps of every task, then the isolated micro-timings
make bench-claude MACHINE=mac-m5   # claude-haiku-5-5: 3 reps of every task
uv run --with pillow python -m bench.run --list
```

Results: `bench/results/<machine>/simulated/<model>-<UTC time>.json`, one file per run,
with per-run stage times, model tokens and TTFT, per-step logs, and a summary.
Git ignores `bench/results/`: raw runs stay out of the repository.
`micro-<UTC time>.json` holds isolated render, accessibility and encode costs.

## What it is, and what it is not

This is the simulated-desktop bench. Real-runtime numbers (upstream MCP server in a Linux
desktop container) are in `bench/realrun/`.


- **It is a simulated desktop.** The world is JSON (files, spreadsheets,
  settings, a widget list). The accessibility view, the rendered screenshot,
  the actions and the checks all read that one state. The screenshot is drawn
  with Pillow and encoded with the same cascade and base64 budget as the
  Linux provider (`computer-use/native/linux/provider/gui_capture.py`).
- **It is not the real HCU runtime.** Upstream HCU's desktop needs an Xvfb or
  XFCE desktop, AT-SPI or macOS Accessibility grants, and OSWorld needs
  x86-64 KVM. None of that can run on the mac-m5 baseline machine without new
  macOS permission grants, which are out of bounds. So the non-model stages
  here measure the *shape* of the loop, not the real capture, AT-SPI walk or
  input path. Real-runtime numbers need a Linux x86 or arm64 desktop container;
  see `bench/realrun/`.
- **Stage timings are wall clock.** `time.perf_counter` around each stage.
  The `settle` stage is the in-process poll loop of `wait_for` (25 ms steps),
  the same shape as the provider's settle loop.

## Stages

Top level (sum to the task wall time, less loop overhead):

| Stage | What is timed |
| --- | --- |
| `setup` | copy the task world, start the model session |
| `capture` | render the focused window to a PIL image (the screenshot analogue) |
| `a11y` | serialise the accessibility tree of the focused window to JSON |
| `encode` | PNG, then JPEG qualities, until base64 fits 480000 chars; base64 |
| `prompt_build` | assemble the text observation |
| `model_call` | one model turn, including retries after an unparseable reply |
| `parse` | extract and validate the JSON reply |
| `dispatch` | apply the non-wait actions to the world |
| `settle` | apply `wait_for` actions (poll until the value matches or times out) |
| `eval` | run the task checks |
| `teardown` | close the model session (for claude: the CLI process exit) |

Sub-stages inside `model_call`: `model_ttft` (request written to first text
delta) and `model_decode` (the rest of the turn). They are in the per-step log
and are not added to the top-level total.

Per run: `steps`, `retries`, `success` (checks pass, the model signalled
`done`, no error), `wall_ms`, token counts (`input_tokens`,
`cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`),
and `cost_usd` as reported by the CLI. The CLI cost is list price and is
not what the subscription charges; treat it as relative only.

## Tasks (`tasks.json`, frozen)

The file's SHA-256 is written into every result (`meta.tasks_sha256`). Change
the file only with a new hash and a note.

| id | Source | Done when |
| --- | --- | --- |
| t1_rename | cua-benchmark t1 | a file is renamed in the file manager |
| t2_move | cua-benchmark t2 | three .txt files move into Archive |
| t3_cell | cua-benchmark t3 | B5 = 4200 and the sheet is saved |
| t4_formula | cua-benchmark t4 | B6 holds `=SUM(B2:B4)` and evaluates to 4500 |
| t5_setting | cua-benchmark t5 | the window theme is Kokodi (a settings store, not xfconf) |
| t6_copypaste | cua-benchmark t6 | order number copied into a new sheet, saved as order.xlsx |
| h1_ax_find | new | a toggle named "Network proxy" in an 800-row list is turned on |
| h2_form_fill | new | three fields typed, Submit clicked |
| h3_wait_async | new | Export started, wait for the status to say done, then open the file |

Dropped from cua-benchmark: t7 (apt install), which needs network access and
sudo inside a Linux guest.

## Stub plans

Each task's `plan` is the minimum number of model turns a correct agent
needs. The stub model replays it, so the replay is the lower bound on steps,
and the stub run is the floor for the non-model stages.

## Caveats

- One model (claude-haiku-5-5), one simulated desktop, 27 runs per mode.
- The `claude` mode runs in a temp directory with `--restricted`, an empty MCP
  config, no tools and no hooks. This keeps the cold context at about 0.7k
  tokens. The default CLI context is about 190k tokens of hook and user
  context, which would dominate any measurement.
- The image goes in as a base64 block over `--input-format stream-json`. The
  CLI path does not use the Anthropic API directly, so `token_source` is
  `reported` (from the CLI usage block), and `stub` uses an estimate.
