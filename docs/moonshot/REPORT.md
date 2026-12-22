# Report: a faster Haiku desktop agent

## Result

The integrated branch cuts the time per task by about 40 to 50% with no measured loss of reliability. On held-out tasks, chosen before any change was made, the median falls from 36.8 s to 19.1 s.

| Machine | Set | Runs per arm | Success before → after | Median before → after | Mean before → after |
| --- | --- | --- | --- | --- | --- |
| mac-m5 | frozen (t1-t6) | 30 | 30 → 30 | 30.9 → **16.2 s** | 34.4 → **20.1 s** |
| mac-m5 | held-out (h1-h6) | 30 | 30 → 30 | 36.8 → **19.1 s** | 44.8 → **22.1 s** |
| Instabox | frozen | 24 | 24 → 24 | 46.5 → **24.7 s** | 51.9 → **30.9 s** |
| Instabox | held-out | 24 | 23 → 23 | 52.5 → **31.5 s** | 57.0 → **41.2 s** |

Spread: middle half of the runs, and the mean saving per task with a bootstrap 95% interval over paired runs.

| Machine | Set | Middle half before | Middle half after | Mean saving (95% interval) |
| --- | --- | --- | --- | --- |
| mac-m5 | frozen | 22.5 to 38.5 s | 12.3 to 23.6 s | 14.4 s (12.0 to 16.4) |
| mac-m5 | held-out | 31.6 to 44.9 s | 16.7 to 26.5 s | 22.8 s (17.0 to 30.1) |
| Instabox | frozen | 32.6 to 67.6 s | 21.1 to 38.0 s | 21.0 s (15.6 to 26.7) |
| Instabox | held-out | 48.4 to 59.4 s | 25.9 to 37.1 s | 15.8 s (−3.8 to 30.4) |

The last interval includes zero because of one 244 s failed run after the change (see [Failures](#failures)). Without that task, h1, the held-out saving on Instabox is 21.8 s (18.4 to 26.0).

Per task on mac-m5, five runs per arm, median / mean seconds. Every task is faster.

| Task | Before | After |
| --- | --- | --- |
| t1 rename a file | 22.7 / 24.6 | 14.5 / 13.5 |
| t2 move files | 32.7 / 33.2 | 21.0 / 21.2 |
| t3 edit a cell | 29.8 / 30.0 | 16.1 / 18.1 |
| t4 add a formula | 38.2 / 37.5 | 15.9 / 15.9 |
| t5 change a setting | 16.3 / 15.8 | 9.2 / 9.2 |
| t6 copy between applications | 67.9 / 65.5 | 39.0 / 42.5 |
| h1 folder and copy | 33.5 / 33.9 | 25.1 / 23.7 |
| h2 find and replace | 37.1 / 37.6 | 18.9 / 19.2 |
| h3 add a sheet | 42.1 / 46.8 | 19.3 / 21.6 |
| h4 workspaces | 14.5 / 15.5 | 10.9 / 10.9 |
| h5 save as CSV | 83.2 / 99.3 | 31.4 / 38.3 |
| h6 look up a value | 37.3 / 35.9 | 16.8 / 18.7 |

## How it was measured

- Model claude-haiku-5-5 through the subscription CLI, with the same prompt in both arms. Before is the original server plus timers. After is this branch's server; its tool descriptions and server instructions differ, because they are part of the change.
- Both arms run each task back to back in one container, in rotating order. The runner is described in `bench/realrun/README.md`; raw runs are in `bench/results/`.
- **mac-m5 was not idle.** Other work ran on it at the start (load 8 of 15 cores, falling to 3), and the model client of the Instabox run ran there too. The arms are interleaved, so this falls on both.
- **Instabox was idle**, but the model client ran on mac-m5, so every tool call also crosses the network. That adds about 3 s per run at the start and 0.3 to 0.7 s per call, in both arms. Use it to confirm the effect on a second machine and architecture, not for absolute times.
- On Instabox, the fifth repetition is excluded in both arms: access to the machine expired during it, so most of its runs never reached the desktop.
- The held-out tasks use the same applications as the frozen ones. They show that the changes are not fitted to single tasks, not that they carry over to other applications. With 24 to 30 runs per cell, a small loss of reliability would go unnoticed.
- The held-out tasks were written after reading the frozen baseline runs, but before any change to the server. The changes were tuned on the frozen tasks only. One held-out transcript was read before the end, to diagnose the failed run; nothing was changed because of it.

## Where the time went, and where it goes now

Mean seconds per run on mac-m5, all twelve tasks (60 runs per arm). The first four rows add up to the wall time.

| Part | Before | After | Practical floor |
| --- | --- | --- | --- |
| Waiting for the first token | 8.8 | 6.8 | about 0.7 s per turn, set by the provider |
| Model output | 8.4 | 5.2 | about 0.5 s per turn, set by the provider |
| Desktop tools | 22.3 | 9.0 | see below |
| Client | 0.2 | 0.2 | 0.2 |
| **Wall** | **39.6** | **21.1** | |
| Model turns | 12.1 | 9.5 | 4 to 5 for the simplest tasks; the best runs of t1, t4 and t5 reached it |

Inside the tool time, after the change:

| Part | Seconds | Practical floor |
| --- | --- | --- |
| Requested waits | 3.5 (baseline: about 12) | the application's own reaction time plus 0.3 s of confirmed stillness per wait |
| Opening applications and files | 1.3 | the application's start: about 1 s for a small one, 2 s for a cold LibreOffice Calc |
| Reading accessibility trees and window lists | 1.4 | about 0.05 s for small windows, 0.5 s for Calc |
| Input, pacing and stillness checks | 1.2 | about 0.5 |
| Screen capture, layout and encoding | 0.6 | about 0.05 s per screenshot |

The first breakdown in [BOTTLENECKS.md](BOTTLENECKS.md) was wrong and is corrected there: it charged model time to the tools. On the baseline, the model took 46% of the wall time and requested waits 36%.

**What a faster model would add.** The model is now 57% of the wall time (11.9 of 21.1 s). Halving its latency would save about 6 s per task; at the baseline it would have been a smaller share. Fewer turns save the same way, at about 1.3 s per turn plus the tool call.

## What each change contributed

Separate run: six frozen tasks, 24 runs per arm on mac-m5, each arm adding one change to the one before. All 120 runs succeeded.

| Arm | Median | Mean | Turns | Saving over the arm before (95% interval) |
| --- | --- | --- | --- | --- |
| Before | 32.2 s | 35.6 s | 11.2 | |
| + waits end when the desktop is ready | 23.1 s | 25.7 s | 11.0 | **9.9 s** (6.0 to 13.8) |
| + closed menus skipped, waits stop at a dialog | 22.7 s | 26.1 s | 11.2 | −0.5 s (−3.2 to 2.4): no measurable effect |
| + argument repair | 23.1 s | 25.4 s | 10.6 | 0.7 s (−1.5 to 2.9): no measurable effect |
| + `open`, and the text that announces it | 16.2 s | 21.7 s | 8.5 | **3.7 s** (1.0 to 6.6) |

1. **Waits end when the desktop is ready.** Haiku asks for fixed one-second waits and stacks them. A wait now ends once the screen has changed since the last input, has been still for 0.3 s, and no application is working. If nothing changes, it ends after one idle second. The requested time stays the limit. This is the largest gain.
2. **`open` action.** One call opens an application, file or folder and returns when its window is ready, instead of several turns of icons and menus.
3. **Closed menus are skipped in tree reads.** Four fifths of the nodes read in a LibreOffice window were items of closed menus, which were then thrown away. A read takes about half the time, with the same output. Too few reads happen per task to show in the wall time.
4. **Waits for a window stop when the application shows a dialog instead.** Rare; no measurable effect.
5. **Argument repair.** Calls with one possible meaning are accepted instead of rejected; a field with a value is never dropped. Alone it shows no effect, but `open` relies on it: Haiku often gives the target under another field name.

## Failures

One run failed in each arm on Instabox, both on h1, both for the same reason: Thunar freezes when "Create Folder…" is activated through accessibility, and does not recover. A scripted reproduction froze it in 8 of 8 attempts with the old server and 8 of 8 with the new one. It is a defect that was there before, not an effect of this work, and it is not fixed here.

Early waits were also checked directly. After 28 desktop actions (menus, dialogs, saves, starting applications), the screen at the end of the wait was compared with the screen three seconds later. Only the panel at the top had changed, in 3 cases; no window had.

The scripts of these two checks are not kept in the repository, nor is the raw data of the lanes quoted under [Tried and left out](#tried-and-left-out).

## Changes after the measurement

Review found three cases in which the measured server could act on the wrong thing. All are corrected. The first two do not occur in the recorded runs. The third adds no time when a window appears, and the recordings do not show how often none did. The timings were not repeated:

- **A wait with a position or keys** was accepted as a plain wait. It is rejected again. No call in the 360 recorded runs has one, and every recorded `open` call is still read the same way.
- **`open` raised a window whose title merely contained the file name**, so `notes.txt` could raise `meeting-notes.txt`. Now the title must give the folder too, and only one window may match. The text editor in the tasks shows the folder. LibreOffice does not, but no run opened a spreadsheet that was already open.
- **`open` without a window** let the rest of the batch through, to whatever window was in front. The batch now stops there with an error that says no window appeared.

## Trade-offs

- A wait can end too early if an application goes idle and changes again later by itself, for example when it waits for a server. The model then sees the intermediate screen and has to wait again. None of the test tasks uses the network, so this is not measured.
- On a desktop with constant activity, the ready signal never comes and waits take their full time, as before.
- Early waits and `open` work on Linux only. The macOS and Windows providers are unchanged.
- The public tool contract grows by one action, and the tool descriptions and server instructions change. Results from before cannot be mixed with new evaluation runs.
- `open` starts only installed desktop entries, including ones hidden from the menu, and the applications registered for a file type; it is not a shell. If no window comes to the front, the batch stops before any later input and says so. An application that was already in front and shows nothing new is stopped the same way, which costs a turn. It still lets the agent skip steps on screen, which matters when a task requires a particular way of doing something.

## Tried and left out

| Idea | Outcome |
| --- | --- |
| Return the window list and the new window's tree with every GUI result | Slower: 3 to 6 s more tree reading per task and no fewer turns. A separate lane found the same. |
| Extra prompt text asking for batches | 19.4 s against 21.1 s mean (18 runs each): within the spread, so left out |
| AX-first instructions | Fewer screenshots, but no change in the mean, and copy-paste got slower |
| Automatic replay of a recorded run | Not ready: 11 of 18 runs passed at a median of 34.2 s |
| Token diet, streaming parse, transport and image encoding | Ruled out by their lanes: too small to matter |

Two results help throughput or start-up, not the time per task, and are not part of this branch: four desktops in parallel finish 3.7 times as many tasks per minute, and a warm container is ready in 0.3 s instead of 9 s. The bench reuses one desktop for all runs, resetting files in between, and passed 120 of 120 on mac-m5 that way.

## What is left

1. **Turns.** About 9.5 per task, and 4 to 5 only in the best runs of the simplest tasks. Copying between applications (t6) still needs about 17, mostly in the file dialog.
2. **The Thunar freeze**, and any other menu item that opens a dialog while its accessibility call is still running. Clicking such items with the pointer is the likely fix.
3. **Network-bound applications.** Test early waits on a browser before relying on them there.
4. **macOS and Windows.** The same readiness rule needs a native version for each.
