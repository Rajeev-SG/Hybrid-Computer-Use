# Lane 10: compiled routes, result

**Target not met.** The compiled routes pass 11 of 18 runs with all resolvers on, 10 of 18 with keyboard and AX off, and 8 of 18 with Haiku only. The round-2 result (18 of 18) used hand-written routes and was retracted.

## How the routes are made

- Recording: one claude-haiku-5-5 run per task, through the AX and GUI tools, given only the task instruction. All six passed on the first attempt.
- Compile: one Haiku call per task turns the trace into a route. The compiler rejects any step that is not keyboard or AX, any step that only waits, and any AX target without a role. Visual templates are cut from the recorded screenshots.
- Run: each step tries AX (target), then keyboard or AX act, then visual template match, then one Haiku step, and accepts a tier only when its post-condition holds.

## Numbers

Container: real-linux desktop on the lane's Oracle VPS, arm64. n = 3 reps per task, 18 runs per set.

| Set | Tiers on | Success | Median wall per run |
| --- | --- | --- | --- |
| default | AX, keyboard, visual, Haiku | 11/18 | 34.2 s |
| visual | visual, Haiku (AX and keyboard off) | 10/18 | 68.0 s |
| model | Haiku only | 8/18 | 83.0 s |

The keyboard tier alone was not run as a set. Its numbers are in the default set.

Per task, success of 3:

| Task | default | visual | model |
| --- | --- | --- | --- |
| t1 rename | 3 | 3 | 3 |
| t2 move | 3 | 1 | 2 |
| t3 cell | 0 | 0 | 0 |
| t4 formula | 2 | 3 | 1 |
| t5 setting | 3 | 3 | 3 |
| t6 copypaste | 0 | 0 | 0 |

Steps resolved by tier:

- default: keyboard 61, visual 15, Haiku 21.
- visual set: visual 18, Haiku 68.
- model set: Haiku 97.

## Compile and recording cost (one-off per task)

| Task | Compile seconds | Compile output tokens | Recording output tokens | Recording seconds |
| --- | --- | --- | --- | --- |
| t1 | 15.0 | 3094 | 1197 | 25.7 |
| t2 | 19.1 | 4146 | 1939 | 34.2 |
| t3 | 17.0 | 3697 | 1972 | 38.3 |
| t4 | 25.4 | 5697 | 2032 | 40.4 |
| t5 | 8.6 | 1582 | 1069 | 16.7 |
| t6 | 5.0 | 1050 | 3956 | 69.1 |

Totals: compile 90 s and 19,266 output tokens across six calls (about 76k cache-write and 30k cache-read tokens). Recording 224 s and 12,165 output tokens across six runs. t5 was compiled twice, because the first route had only wait steps and the compiler now rejects those.

## What fails

- t3 cell fails in every set. In the default set the ninth step has no tier that succeeds. In the visual and Haiku sets it fails at the same step or earlier.
- t6 copypaste fails in every set, at its fifth or sixth step.
- t2 and t4 pass only sometimes. Keyboard steps that report `input_emitted` as false now fail, so those steps move to the next tier.
- Keyboard steps with no post-condition can pass without effect. The route tier now rejects them when the app reports no input, but a silent failure of a window-changing step is still possible.

## Not done or not established

- The keyboard tier was not run as a set on its own.
- The Haiku tier is the only tier that can recover a failed step, and it does not recover t3 or t6.
- The visual tier resolves coordinate clicks from one recorded screen. It is only as good as that screen matching the run.
- No real OSWorld run was started.
