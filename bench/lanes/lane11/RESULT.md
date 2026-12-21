# Lane 11: transport overhead (MCP stdio vs daemon socket)

**Target met.** The daemon-socket round trip for a no-op AX call has a p50 of 55 to 71 µs, against the frozen limit of 2 ms. The stdio figures are reported beside it. Transport is not the bottleneck: it costs about 0.1 ms per call, against a 2.8 s observe and 5.3 s act median on the real runtime.

## Setup

- **Machine:** Intel Mac, x86-64, 4 cores, macOS 12.7.6 (no desktop, no model calls).
- **Runtime label:** real `computer-use` binary built for darwin/amd64, run as separate processes. The no-op call never reaches a desktop backend.
- **Call:** AX with `mode` set to `invalid`. The service rejects it before any desktop work, so the figure is transport and dispatch only. The Go benchmarks also assert that the fake backend received zero inputs.
- **Method:** 50 warm-up calls, then 5000 timed calls per path. Each timing runs from the write to the read of one newline-delimited JSON-RPC reply.

## Before and after

No product code changed, so before and after are the same code. These numbers are the baseline for any later transport change.

| Path | Probe run A p50 / p90 / p99 (µs) | Probe run B p50 / p90 / p99 (µs) | Go benchmark p50 (µs) |
| --- | --- | --- | --- |
| daemon socket, `call` (acceptance path) | 70.9 / 107.5 / 146.3 | 54.7 / 104.8 / 147.7 | 38 to 98 |
| daemon socket, `mcp` (attached MCP message) | 59.8 / 114.8 / 170.6 | 59.1 / 81.7 / 171.7 | 58 to 79 |
| stdio, `mcp --attach` (stdio plus daemon socket) | 116.8 / 155.2 / 257.3 | 158.3 / 205.6 / 326.3 | 101 to 119 |
| stdio, in-process `mcp` (no socket) | 35.0 / 46.0 / 89.8 | 35.6 / 47.6 / 73.6 | 32 to 39 |

The probe rows are the real binary over OS pipes and a Unix socket. The Go rows use in-process goroutines and `io.Pipe` instead of OS pipes, so they show the in-process cost only. The Go range is across the two runs (5000 and 20000 iterations).

## Key change

None. The lane's job was to measure. The probe and the Go benchmarks add two files:

- `computer-use/internal/transport/transport_noop_bench_test.go`: Go benchmarks for the daemon call, daemon `mcp`, in-process stdio and attached stdio.
- `bench/lanes/lane11/run_transport.py`: the process-level probe. It runs with `uv run python`.

`daemon_client.go` and `mcp_transport.go` are unchanged.

## Trade-offs and what broke

- **Probe bug, fixed.** The first probe read the socket through an unbuffered file, which costs one `recv` per byte. That put the daemon-socket p50 near 1.1 ms. The figure was a client artifact, so it is not reported above. The probe now uses a buffered socket file.
- **Pre-existing test failures on this Mac.** `go test ./internal/transport` fails three tests: `TestInvalidAblationStopsStartup` (the guard ablation is implemented only on Linux) and two Python SDK tests (the SDK tests run under the system Python 3.9, and the SDK needs 3.10 or later). I ran the same three tests with the new benchmark file removed, and they fail the same way, so they are not caused by this lane.
- **Gofmt and vet** are clean on the transport package.
- **Not measured:** the Claude CLI's own MCP client cost, and the Linux container runtime. The lane's acceptance is for this Intel Mac.

## What this means for the bottleneck

Transport is about 0.07 to 0.16 ms per call. The real-runtime medians are 2.8 s per observe call and 5.3 s per act call, and a run makes about 12.5 tool calls. Transport therefore accounts for roughly 1 to 2 ms of a 32 s task, under 0.01%. The hypothesis that MCP stdio and the daemon socket add a per-call cost to observe and act is not supported. The time is inside the desktop runtime, which Lane 1's in-server timers are meant to split.

## Reproduce

```sh
go test ./internal/transport -run NONE -bench Noop -benchtime 5000x -benchmem
uv run python bench/lanes/lane11/run_transport.py --binary <computer-use> --calls 5000 --out <file.json>
```

The two probe runs are in `bench/lanes/lane11/results/`.
