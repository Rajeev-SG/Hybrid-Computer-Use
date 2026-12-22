# Bottlenecks: measured baseline and floors

Every number is labelled with its runtime:

- **real-linux**: the upstream `computer-use` MCP server (repo HEAD) inside an Ubuntu 24.04 XFCE desktop container on mac-m5 (linux/arm64, OrbStack). Harness: `bench/realrun/`.
- **simulated**: the JSON desktop in `bench/`, with Pillow rendering. It measures the loop shape, not HCU. Harness: `bench/`.

The model is claude-haiku-5-5 through the Claude subscription CLI. No API key is used.

## Status of each runtime

| Runtime | Status |
| --- | --- |
| real-linux, mac-m5 (OrbStack, arm64) | Run: 6 tasks x 3 reps with Haiku (18/18), and 6 x 3 replay of the recorded calls (6/18) |
| real-linux, vps-hetzner (x86-64, reference) | **Not run.** The host has 0.9 GiB available memory, a 12 GiB disk and 14 production Coolify containers. A desktop container would risk the production services. It needs a decision from the owner. |
| real-macOS, mac-intel | **Blocked by the provider.** `computer-use/native/macos/Package.swift` requires macOS 14 and swift-tools 6.2. mac-intel runs macOS 12.7.6 with Swift 5.7.2, and has no Go. |
| real-macOS, mac-m5 | Binary built, not run. It needs Screen Recording and Accessibility grants on the HCU binary (see Fallback below). |
| simulated, mac-m5 | Run: 9 tasks x 3 reps with Haiku (27/27), and stub replay (27/27). |

## 1. Real-linux baseline (mac-m5, Haiku, 6 tasks x 3 reps)

Per task, median wall time (seconds) and median tool calls:

| Task | Wall s | Calls |
| --- | --- | --- |
| t1 rename | 22.0 | 11 |
| t2 move | 32.0 | 12 |
| t3 cell | 32.3 | 13 |
| t4 formula | 34.3 | 14 |
| t5 setting | 16.7 | 8 |
| t6 copy-paste | 48.1 | 22 |

Overall median 32.2 s per task, mean 30.4 s. Success 18/18 (checks pass and the model signalled done).

The first version of this table was wrong. The harness started each tool call at the previous turn's stop, so a tool time included the previous tool, the time to first token and the turn's decode; shares summed to more than 100%. The stages below do not overlap and sum to the wall time. Tool times come from the server's own timers. This is a rerun of the baseline, so its wall time differs slightly from the table above.

Harness timeline, claude-haiku-5-5, real-linux, mac-m5, 6 tasks x 3 reps (n = 18, 18/18 success). Median wall 32.9 s per run.

| Stage | Median per run | Share of wall |
| --- | --- | --- |
| model_ttft (CLI, request and wait for first token) | 7.8 s | 27.4% |
| model_decode (first token to message stop) | 4.7 s | 18.7% |
| tool_observe (AX and GUI screenshot calls) | 3.8 s | 11.9% |
| tool_act (AX and GUI action calls) | 12.5 s | 42.0% |
| finish | 0.0 s | 0.0% |

Server timers, per run (median, n = 18, about 12.5 calls and 9.5 model turns per run):

| Server stage | Median per run | Share of wall |
| --- | --- | --- |
| all AX and GUI calls, total | 17.9 s | 54% |
| GUI model-requested `wait` actions | 12.0 s | 36% |
| GUI settle after a batch | 2.2 s | 7% |
| GUI real input (click, type, key, pacing) | 1.0 s | 3% |
| AX calls other than the wait | 0.7 s | 2% |
| GUI capture, layout | 0.5 s | 2% |
| GUI encode | 0.2 s | 1% |

Per call, server medians: observe 0.11 s (104 calls), act 2.46 s (144 calls). Most act time is the model's own `wait` actions (116 of 156 GUI calls contain one).

Token profile (real-linux, per run median): new input 20 tokens, cache creation 14.5k, cache read 114k, output 1.9k. The large cache reads are the tool schemas, the system prompt and the growing conversation. Caching works: almost every input token is a cache read.

## 2. Replay (real-linux, mac-m5, no model)

Same runtime, recorded tool calls, no model. Success 6/18: the recorded GUI actions use fixed coordinates and assume the first run's window layout. Failures are layout drift, not runtime errors. The stage costs are still valid for runtime-only measurement.

The per-stage replay figures this section used to carry had the same attribution error and are removed. Replay is not used for before and after comparisons: a faster server changes the moment at which each recorded click lands, so the layouts drift further apart.

## 3. Simulated baseline (mac-m5)

Simulated desktop, so only the shape of the loop: 9 tasks x 3 reps, 27/27 success for both modes.

- Stub replay: wall about 3 ms per task, except h3 (1.5 s of wait in its export settle). Capture 0.3 ms, encode 2.6 ms (PNG, 1280x800), accessibility serialise 0.005 ms for small trees and 0.27 ms for the 800-row tree.
- Haiku: median 2.7 s per task. Model call 82% of wall, teardown 12% (the CLI process exit, an adapter cost), settle 5% (h3 only). Model turns 68 for 27 runs, against 33 for the minimal plan.

The simulated numbers do not transfer to HCU. Use the real-linux numbers for decisions.

## 4. Per-stage floors and the gap

| Stage | Measured (real-linux unless marked) | Theoretical floor | Gap and what closes it |
| --- | --- | --- | --- |
| Observe: screenshot capture and AX tree | 0.11 s median per observe call (server timers, n = 104) | one display frame, about 17 ms at 60 Hz, plus the tree walk | A screenshot observe costs about 50 ms of server time in the replay: layout sampling about 20 ms, encode about 23 ms, pixel capture about 3 ms. The AX application listing costs about 60 ms. |
| Encode (PNG/JPEG, base64) | not split out in real-linux; simulated 2.6 ms PNG, 1.1 ms JPEG at 1280x800 | about 1 ms JPEG | Small. Matters more at full-screen size; a JPEG first-pass could halve it. |
| Accessibility tree size | simulated: 800 rows = 54.6k characters (about 13.7k tokens at 4 chars/token, estimated) | the subtree the action needs | Smaller than it looked: on the real desktop a median `observe` is 561 characters and a `find` 849. At most 29% can go without losing a reference. |
| Action and settle | act median 2.5 s per call (server, n = 144); the model's `wait` actions are about 12 s per run | the app's real readiness time, 0 for a ready UI | Large. The waits are fixed and the model stacks them. Ending them when the desktop is ready is the target. |
| Model call | about 0.8 s time to first token and 0.5 s decode per turn (harness timeline, n = 18 runs) | provider TTFT plus output length / decode speed | Provider-side. The first token includes the CLI and request, which the stream does not split. About 9.5 turns per run. |
| Round trips | 9.5 model turns and 12.5 tool calls per run (n = 18) | the minimal plan: 1 to 2 turns per task in the simulated plans | Fewer rejected calls, and actions that do more per turn. |
| VM or container boot / snapshot | Linux container: 9.0 s cold, 0.3 s from a warm pool. OSWorld VM: not measured, no x86 KVM host | container restore from a warm desktop | Blocked for OSWorld QEMU timings (no KVM anywhere in the fleet). |
| Teardown | 0.2 s per run | 0 for a warm session | Minor. |
| Startup (CLI and MCP handshake) | 0.9 s per run (real-linux) | 0 when the session stays warm | Minor; a persistent MCP session removes it. |

## 5. What is out of our control, and what a faster provider would change

Out of our control: provider time to first token and decode speed. In the simulated loop, model calls were 82% of wall time. In the real-linux run, the corrected harness timeline puts model time (first token plus decode) at 46% of wall and tool time at 54%, so model speed is a real lever, though the model-requested waits are larger.

On the baseline, halving time to first token and decode would save about 6 s of a 33 s run. [REPORT.md](REPORT.md) gives the estimate after the desktop waits are gone, when the model is the largest share.

## 6. Where the time goes, in order

Corrected shares of wall (real-linux, claude-haiku-5-5, n = 18):

1. Model time: 46% (first token 27%, decode 19%).
2. Model-requested `wait` actions inside GUI calls: 36%.
3. Observe calls (AX and screenshot): 12%.
4. Settle after GUI batches: 7%. Real input, capture, layout and encode are each 3% or less.

The in-server timers split these stages. The waits are the first target: they are the model's own pauses. REPORT.md says what replaced them.

## Fallback: mac-m5 real macOS binary

Built on mac-m5 (Swift 6.3.3, macOS 26) with `make build-macos`. Nothing has been launched, so no prompt has fired.

- HCU binary to grant: `artifacts/macos/computer-use` (repo checkout path)
- Provider it loads: `artifacts/macos/computer-use-macos-provider` and `artifacts/macos/libComputerUseProviderKit.dylib`

Both binaries are ad-hoc signed by the build script (`codesign --sign -`). The grants needed are **Screen Recording** and **Accessibility** for the host app that runs the binary. Those are the single Touch ID step to arrange with the owner.
