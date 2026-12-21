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

Stage time per run, with each stage's share of wall time. Shares add to more than 100% because tool calls are summed and can overlap.

| Stage | Median per run | Share of wall | What it is |
| --- | --- | --- | --- |
| tool_act | 45.6 s | 133% | 141 AX and GUI action calls, median 5.3 s each. Includes the settle waits in GUI calls. |
| tool_observe | 18.0 s | 69% | 103 observe calls (AX apps/observe/find, GUI screenshot), median 2.8 s each |
| model_call | 6.2 s | 21% | about 10.7 model turns per run, median 0.54 s per turn |
| startup | 0.9 s | 3% | claude CLI start and MCP handshake, including one ToolSearch round trip |
| teardown | 0.2 s | 1% | closing the CLI |
| eval | 0.2 s | 0.6% | `check.py` in the container |

Top three stages by share of wall: tool_act, tool_observe, model_call. Those are the runtime's own costs, so the bottleneck is the desktop runtime, not the model.

Token profile (real-linux, per run median): new input 20 tokens, cache creation 14.5k, cache read 114k, output 1.9k. The large cache reads are the tool schemas, the system prompt and the growing conversation. Caching works: almost every input token is a cache read.

## 2. Replay (real-linux, mac-m5, no model)

Same runtime, recorded tool calls, no model. Success 6/18: the recorded GUI actions use fixed coordinates and assume the first run's window layout. Failures are layout drift, not runtime errors. The stage costs are still valid for runtime-only measurement.

| Stage | Replay median per run |
| --- | --- |
| tool_act | 19.4 s (median call 2.6 s) |
| tool_observe | 0.5 s (median call 87 ms) |
| startup (MCP start) | 46 ms |

Comparing with the Haiku run: a replayed observe call takes 87 ms against 2.8 s in the model run, and a replayed act call takes 2.6 s against 5.3 s. Part of that gap is the model run's concurrent load (the CLI, the MCP server and the desktop contending on 3 vCPU), and part is probably different window states (a rename dialog that waits longer). The replay does not separate those causes; a controlled re-measure would.

## 3. Simulated baseline (mac-m5)

Simulated desktop, so only the shape of the loop: 9 tasks x 3 reps, 27/27 success for both modes.

- Stub replay: wall about 3 ms per task, except h3 (1.5 s of wait in its export settle). Capture 0.3 ms, encode 2.6 ms (PNG, 1280x800), accessibility serialise 0.005 ms for small trees and 0.27 ms for the 800-row tree.
- Haiku: median 2.7 s per task. Model call 82% of wall, teardown 12% (the CLI process exit, an adapter cost), settle 5% (h3 only). Model turns 68 for 27 runs, against 33 for the minimal plan.

The simulated numbers do not transfer to HCU. Use the real-linux numbers for decisions.

## 4. Per-stage floors and the gap

| Stage | Measured (real-linux unless marked) | Theoretical floor | Gap and what closes it |
| --- | --- | --- | --- |
| Observe: screenshot capture and AX tree | 2.8 s median per observe call | one display frame, about 17 ms at 60 Hz, plus the tree walk | About 160x. Most of it is in the AX and capture path. Not yet split by stage: the server does not report its own timings, so the round trip is all we have. A lane should add in-server timers. |
| Encode (PNG/JPEG, base64) | not split out in real-linux; simulated 2.6 ms PNG, 1.1 ms JPEG at 1280x800 | about 1 ms JPEG | Small. Matters more at full-screen size; a JPEG first-pass could halve it. |
| Accessibility tree size | simulated: 800 rows = 54.6k characters (about 13.7k tokens at 4 chars/token, estimated) | the subtree the action needs | Token diet is the lever: the tree is the largest prompt component in the simulated h1 task. Real AX token counts not yet measured. |
| Action and settle | act median 5.3 s per call; GUI calls carry explicit `wait` actions | the app's real readiness time, 0 for a ready UI | Large. Each act call waits for fixed waits. Event-driven settle is the target. |
| Model call | median 0.54 s per turn (real-linux, includes TTFT and decode); TTFT not reliable from this log | provider TTFT plus output length / decode speed | Provider-side. About 10.7 turns per run. |
| Round trips | 10.7 model turns and 12.5 tool calls per run | the minimal plan: 1 to 2 turns per task in the simulated plans | Batching and speculative actions. The simulated gap is 2x turns. |
| VM or container boot / snapshot | not measured: no x86 KVM host; the Linux container starts in seconds (not timed) | container restore from a warm desktop | Blocked for OSWorld QEMU timings (no KVM anywhere in the fleet). |
| Teardown | 0.2 s per run | 0 for a warm session | Minor. |
| Startup (CLI and MCP handshake) | 0.9 s per run (real-linux) | 0 when the session stays warm | Minor; a persistent MCP session removes it. |

## 5. What is out of our control, and what a faster provider would change

Out of our control: provider time to first token and decode speed. In the simulated loop, model calls were 82% of wall time; in the real-linux run they were 21%, because the desktop runtime dominates. So model speed is a minor lever on the real runtime: observe and act stages account for about 200% of wall time (summed), against 21% for the model.

Quantified (simulated loop, to bound the effect, not a provider claim): the simulated Haiku model call averages about 1.1 s, with decode about 0.23 s (about 100 output tokens). A provider that decodes 3x faster would save about 0.15 s per call, or about 0.25 s per run for 1.7 calls per run. Against a real-linux run of 32 s per task, that is under 1%. Cutting time to first token by 100 ms saves about 0.1 s per call, similarly small. A faster provider does not change the bottleneck; the desktop stages do.

## 6. Where the time goes, in order

1. Act calls with fixed waits: 133% of wall (summed).
2. Observe calls (AX and screenshot round trips): 69%.
3. Model turns: 21%.

The first two stages are runtime. Lane 1 (see LANES.md) is the real-runtime instrumentation: in-server timers, so the observe and act stages can be split into capture, tree, encode, dispatch and settle.

## Fallback: mac-m5 real macOS binary

Built on mac-m5 (Swift 6.3.3, macOS 26) with `make build-macos`. Nothing has been launched, so no prompt has fired.

- HCU binary to grant: `artifacts/macos/computer-use` (repo checkout path)
- Provider it loads: `artifacts/macos/computer-use-macos-provider` and `artifacts/macos/libComputerUseProviderKit.dylib`

Both binaries are ad-hoc signed by the build script (`codesign --sign -`). The grants needed are **Screen Recording** and **Accessibility** for the host app that runs the binary. Those are the single Touch ID step to arrange with the owner.
