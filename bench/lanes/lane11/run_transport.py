"""Lane 11: round trip of a no-op AX call through the real computer-use binary.

Four paths, each timed per call (write to read, wall clock):

- daemon_socket: the `call` method over the daemon's Unix socket (what the CLI
  and the Python SDK use).
- stdio_attached: `computer-use mcp --attach SOCKET`, MCP over the process's
  stdio, forwarded to the daemon socket.
- stdio_inprocess: `computer-use mcp`, MCP over stdio with no socket.
- daemon_mcp: the `mcp` method over the socket, carrying the MCP request.

The no-op call is AX with an invalid mode. The service rejects it before any
desktop work, so the figure is transport and dispatch only.

Usage (from the repository root, with the binary built):

    uv run python bench/lanes/lane11/run_transport.py \
        --binary artifacts/computer-use --calls 5000 --out bench/lanes/lane11/results/x.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import socket
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

NOOP_AX = {"mode": "invalid"}


def percentile(ordered: list[int], p: float) -> int:
    index = max(0, math.ceil(p / 100 * len(ordered)) - 1)
    return ordered[index]


def summarize(samples_ns: list[int]) -> dict[str, float | int]:
    ordered = sorted(samples_ns)
    return {
        "n": len(ordered),
        "p50_us": round(percentile(ordered, 50) / 1000, 1),
        "p90_us": round(percentile(ordered, 90) / 1000, 1),
        "p99_us": round(percentile(ordered, 99) / 1000, 1),
        "mean_us": round(statistics.fmean(ordered) / 1000, 1),
    }


class LineChannel:
    """Newline-delimited JSON over a binary file pair."""

    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer

    def round_trip(self, message: dict) -> tuple[int, bytes]:
        line = (json.dumps(message) + "\n").encode()
        start = time.perf_counter_ns()
        self.writer.write(line)
        self.writer.flush()
        reply = self.reader.readline()
        elapsed = time.perf_counter_ns() - start
        if not reply:
            raise RuntimeError("peer closed the connection")
        return elapsed, reply


def noop_mcp(request_id: int) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {"name": "AX", "arguments": dict(NOOP_AX)},
    }


def check_reply(reply: bytes) -> None:
    text = reply.decode()
    if "invalid_argument" not in text:
        raise RuntimeError(f"no-op call did not return invalid_argument: {text[:300]}")


def run_daemon_socket(binary: str, socket_path: str, env: dict, calls: int) -> list[int]:
    server = subprocess.Popen(
        [binary, "serve", "--socket", socket_path],
        env=env,
        stderr=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
    )
    try:
        # serve prints its listening line only after the socket is bound, so
        # this read blocks until the daemon is ready (no polling).
        server.stderr.readline()
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.connect(socket_path)
        stream = conn.makefile("rwb")  # buffered: unbuffered readline costs one recv per byte
        channel = LineChannel(stream, stream)
        channel.round_trip({"jsonrpc": "2.0", "id": 0, "method": "hello", "params": {"session": "lane11"}})
        call = {"tool": "AX", "args": dict(NOOP_AX)}
        samples = []
        for index in range(calls + 50):
            elapsed, reply = channel.round_trip(
                {"jsonrpc": "2.0", "id": index + 1, "method": "call", "params": call}
            )
            if index == 0:
                check_reply(reply)
            if index >= 50:
                samples.append(elapsed)
        conn.close()
        return samples
    finally:
        server.terminate()
        server.wait(timeout=10)


def run_stdio(binary: str, args: list[str], env: dict, calls: int) -> list[int]:
    proc = subprocess.Popen(
        [binary, "mcp", *args],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        channel = LineChannel(proc.stdout, proc.stdin)
        channel.round_trip({
            "jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "lane11-probe", "version": "0"}},
        })
        samples = []
        for index in range(calls + 50):
            elapsed, reply = channel.round_trip(noop_mcp(index + 1))
            if index == 0:
                check_reply(reply)
            if index >= 50:
                samples.append(elapsed)
        return samples
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)


def run_daemon_mcp(binary: str, socket_path: str, env: dict, calls: int) -> list[int]:
    server = subprocess.Popen(
        [binary, "serve", "--socket", socket_path],
        env=env,
        stderr=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
    )
    try:
        server.stderr.readline()
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.connect(socket_path)
        stream = conn.makefile("rwb")  # buffered: unbuffered readline costs one recv per byte
        channel = LineChannel(stream, stream)
        channel.round_trip({"jsonrpc": "2.0", "id": 0, "method": "hello", "params": {"session": "lane11-mcp"}})
        samples = []
        for index in range(calls + 50):
            elapsed, reply = channel.round_trip({
                "jsonrpc": "2.0", "id": index + 1, "method": "mcp",
                "params": {"message": noop_mcp(index + 1)},
            })
            if index == 0:
                check_reply(reply)
            if index >= 50:
                samples.append(elapsed)
        conn.close()
        return samples
    finally:
        server.terminate()
        server.wait(timeout=10)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", required=True, help="path to the computer-use binary")
    parser.add_argument("--calls", type=int, default=5000, help="timed calls per path (after 50 warm-up)")
    parser.add_argument("--out", required=True, help="JSON result path")
    parser.add_argument("--label", default="", help="runtime label stored with the result")
    args = parser.parse_args()

    binary = str(Path(args.binary).resolve())
    workdir = tempfile.mkdtemp(prefix="hcu11-", dir=os.path.expanduser("~"))
    socket_path = os.path.join(workdir, "d.sock")
    env = dict(os.environ)
    env["HCU_SOCKET"] = socket_path
    env["COMPUTER_USE_ERROR_CONTEXT"] = "off"
    env.pop("DISPLAY", None)

    results = {
        "daemon_socket": summarize(run_daemon_socket(binary, socket_path, env, args.calls)),
        "daemon_mcp": summarize(run_daemon_mcp(binary, os.path.join(workdir, "m.sock"), env, args.calls)),
        "stdio_attached": None,
        "stdio_inprocess": summarize(run_stdio(binary, [], env, args.calls)),
    }
    attached_socket = os.path.join(workdir, "a.sock")
    attached_server = subprocess.Popen(
        [binary, "serve", "--socket", attached_socket],
        env=env,
        stderr=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
    )
    try:
        attached_server.stderr.readline()
        results["stdio_attached"] = summarize(run_stdio(binary, ["--attach", attached_socket], env, args.calls))
    finally:
        attached_server.terminate()
        attached_server.wait(timeout=10)

    report = {
        "runtime": args.label or "real binary, no desktop backend exercised",
        "machine": f"{platform.machine()} {platform.system()} {platform.mac_ver()[0] or platform.release()}",
        "binary": Path(binary).name,
        "calls_per_path": args.calls,
        "call": "AX with mode invalid (rejected before desktop work)",
        "paths": results,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    print(f"workdir (remove with trash): {workdir}")


if __name__ == "__main__":
    main()
