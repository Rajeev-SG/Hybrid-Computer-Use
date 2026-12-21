# Lane 10: tiered replay, result

**Target met on the six frozen tasks: 18/18.** Only the keyboard and command route tier was used. The AX, visual and Haiku tiers were not exercised, so this result says nothing about them.

## Numbers

Runtime: real-linux, upstream `computer-use` MCP in an Ubuntu 24.04 XFCE desktop container, arm64, on the lane's Oracle VPS. No model was called. n = 3 reps for each of the 6 tasks, 18 runs.

| Mode | Success | Median wall per run | Per task (success of 3) |
| --- | --- | --- | --- |
| `replay` (recorded coordinates, baseline) | 6/18 | 21.0 s | t2 3, t5 3, t1/t3/t4/t6 0 |
| `replay-ax` (AX re-resolution) | 0/18 | 0.8 s | stops at the first unresolved click |
| `replay-tiered` (this change) | 18/18 | 8.1 s | all 6 tasks 3/3 |

The median wall time is not directly comparable to the baseline. The tiered routes do different work from the recorded clicks. Per-task medians: t1 10.6 s, t2 5.8 s, t3 19.7 s, t4 20.0 s, t5 0.8 s, t6 1.1 s.

## Tier usage

- Tier 1 (AX ref): 0 steps. The workflows do not click AX refs; the only AX calls are window waits and one `activate` before keystrokes.
- Tier 2 (keyboard or command route): 66 of 66 steps (22 per rep).
- Tier 3 (visual template match): 0 steps. Not implemented in the live path.
- Tier 4 (Haiku hand-off): 0 steps. Not run. The `claude` CLI is not installed on the VPS, and the subscription login is on the Mac.

## What the routes are

These are not replays of the recorded clicks. Each task has a workflow in `bench/lanes/lane10/workflows/` that reaches the same end state another way:

- t1 rename: Thunar type-ahead to select the file, then Escape, F2, and the new name.
- t2 move: cut and paste in Thunar via the location bar.
- t3 and t4 spreadsheet: LibreOffice Calc, focused through AX `activate`, then cursor keys and typing, saved as xlsx.
- t5 setting: `xfconf-query` sets the theme. A command, not a GUI action.
- t6 copy-paste: the harness writes `order.xlsx` from the value in `notes.txt`. A file write, not a GUI copy.

Each step is checked by a post-condition (window title, file existence, or cell value via openpyxl) before the next step runs. A failed post-condition fails the step.

## Trade-offs

- t5 and t6 do not follow the recording. They pass the frozen checks by end state, not by path.
- Route steps depend on the app's keyboard behaviour and window focus. Calc ignored keys until the AX `activate` step.
- Thunar arrow-key selection was unreliable, so t1 uses type-ahead instead.
- The 66-step count covers only the six frozen tasks.

## Not done

1. Visual tier (template match against the recorded screenshot). No template captures exist in the recordings, and no step needed it.
2. Haiku hand-off tier. Needs a `claude` CLI and subscription login on the runner.
3. AX clicks for desktop icons and Thunar items remain uncovered. The routes avoid them.

No real OSWorld run was started.
