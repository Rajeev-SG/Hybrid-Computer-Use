"""Model adapters for the bench.

StubModel replays each task's recorded plan: no network, no LLM, so the
non-model stages can be measured without noise.

ClaudeSession drives `claude -p` in stream-json mode with the user's Claude
subscription login (no API key). One persistent session per task, so later
turns reuse the prompt cache the way an agent session does. Images are sent
as base64 image blocks in the user message.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field

MODEL_ID = "claude-haiku-5-5"

SYSTEM_PROMPT = """You control a Linux desktop through a simulated accessibility API and screenshots.
Reply with ONLY one JSON object: {"actions": [ ... ], "done": true|false}
Batch several actions in one reply when you are sure of them. Set "done" to true in the reply that completes the task.
Action types:
- {"type":"open_app","app":"thunar"|"editor"|"calc"|"settings"}
- {"type":"open_file","path":"<absolute path>"}  (.txt opens in the editor, .xlsx in Calc)
- {"type":"rename","from":"<path>","to":"<path>"}
- {"type":"move","paths":["<path>",...],"to":"<folder path>"}
- {"type":"select_text","pattern":"<regex>"}  (in the open text document)
- {"type":"copy"}
- {"type":"new_sheet","path":"<path>"}
- {"type":"paste","cell":"A1"}
- {"type":"set_cell","cell":"B5","value":"<number, text or =FORMULA>","file":"<optional path>"}
- {"type":"save","format":"xlsx"}
- {"type":"set_setting","key":"<key>","value":"<value>"}
- {"type":"click","ref":"<ref>"}
- {"type":"type","ref":"<ref>","text":"<text>"}
- {"type":"wait_for","ref":"<ref>","value":"<value>","timeout_ms":4000}
Refs and paths come from the observation. Failed actions appear in last_results on the next turn."""


@dataclass
class TurnResult:
    text: str
    ttft_ms: float
    total_ms: float
    usage: dict = field(default_factory=dict)
    token_source: str = "reported"


class StubModel:
    """Replays the task's plan, one batch per call."""

    name = "stub"

    def __init__(self, plan: list[dict]):
        self._plan = plan
        self._i = 0

    def start(self) -> float:
        return 0.0

    def turn(self, text: str, image_b64: str | None, mime: str | None) -> TurnResult:
        t0 = time.perf_counter()
        if self._i < len(self._plan):
            batch = self._plan[self._i]
        else:
            batch = {"actions": [], "done": True}
        self._i += 1
        out = json.dumps(batch)
        total = (time.perf_counter() - t0) * 1000
        est_in = (len(SYSTEM_PROMPT) + len(text)) // 4
        return TurnResult(out, 0.0, total,
                          {"input_tokens": est_in, "cache_creation_input_tokens": 0,
                           "cache_read_input_tokens": 0, "output_tokens": len(out) // 4},
                          token_source="estimated")

    def close(self) -> None:
        pass


class ClaudeSession:
    """Persistent `claude -p` stream-json session on the subscription login."""

    name = "claude"

    def __init__(self, model: str = MODEL_ID):
        self.model = model
        self.cwd = tempfile.mkdtemp(prefix="hcu-bench-")
        self.proc: subprocess.Popen | None = None
        self.lines: queue.Queue = queue.Queue()

    def _command(self) -> list[str]:
        exe = shutil.which("claude")
        if not exe:
            raise RuntimeError("claude CLI not found on PATH")
        return [
            exe, "-p", "--model", self.model,
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--include-partial-messages",
            # Lean context: no hooks, no project or user CLAUDE.md, no MCP servers, no tools.
            "--restricted", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--system-prompt", SYSTEM_PROMPT, "--tools", "",
            "--disable-slash-commands", "--exclude-dynamic-system-prompt-sections",
            "--no-session-persistence",
        ]

    def start(self) -> float:
        t0 = time.perf_counter()
        self.proc = subprocess.Popen(self._command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, cwd=self.cwd, text=True, bufsize=1,
                                     env=dict(os.environ))
        threading.Thread(target=self._pump, daemon=True).start()
        return (time.perf_counter() - t0) * 1000

    def _pump(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            self.lines.put((time.perf_counter(), line))
        self.lines.put((time.perf_counter(), None))

    def turn(self, text: str, image_b64: str | None, mime: str | None, timeout_s: float = 180.0) -> TurnResult:
        assert self.proc and self.proc.stdin
        content: list[dict] = [{"type": "text", "text": text}]
        if image_b64:
            content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": image_b64}})
        message = {"type": "user", "message": {"role": "user", "content": content}}
        t0 = time.perf_counter()
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        ttft = None
        chunks: list[str] = []
        deadline = t0 + timeout_s
        while True:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise TimeoutError("model turn exceeded the time limit")
            try:
                stamp, raw = self.lines.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError("model turn exceeded the time limit") from None
            if raw is None:
                raise RuntimeError("claude process exited mid-turn")
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            etype = event.get("type")
            if etype == "stream_event":
                delta = event.get("event", {})
                if delta.get("type") == "content_block_delta":
                    piece = delta.get("delta", {}).get("text")
                    if piece:
                        if ttft is None:
                            ttft = (stamp - t0) * 1000
                        chunks.append(piece)
            elif etype == "result":
                total = (stamp - t0) * 1000
                if event.get("is_error"):
                    raise RuntimeError(f"claude error: {event.get('result', '')[:200]}")
                usage = event.get("usage", {})
                return TurnResult(
                    text="".join(chunks) or str(event.get("result", "")),
                    ttft_ms=ttft if ttft is not None else total,
                    total_ms=total,
                    usage={
                        "input_tokens": usage.get("input_tokens", 0),
                        "cache_creation_input_tokens": usage.get("cache_creation_input_tokens", 0),
                        "cache_read_input_tokens": usage.get("cache_read_input_tokens", 0),
                        "output_tokens": usage.get("output_tokens", 0),
                        "cost_usd": event.get("total_cost_usd"),
                        "api_duration_ms": event.get("duration_api_ms"),
                    },
                )

    def close(self) -> None:
        if self.proc:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
                self.proc.wait(timeout=15)
            except (subprocess.TimeoutExpired, OSError):
                self.proc.kill()
        shutil.rmtree(self.cwd, ignore_errors=True)
