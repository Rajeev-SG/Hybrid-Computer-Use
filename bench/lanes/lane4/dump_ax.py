"""Lane 4 measurement: size of the AX results on the real desktop apps.

    lockf -k /tmp/m5-browser.lock uv run python bench/lanes/lane4/dump_ax.py \
        --container hcu-lane4 --label baseline --out /tmp/hcu-lane4/dumps/baseline

For each of the six real tasks' apps (Thunar, LibreOffice Calc, gedit, XFCE settings), the script
keeps one MCP session open, reads `AX apps`, then for every window issues `AX observe` and three
`AX find` queries. It writes every result text to the output directory together with a summary.
The container's computer-use binary must already be the one under test (docker cp).
The raw texts stay outside the repository; only the summary is meant to be kept.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REALRUN = HERE.parent.parent / "realrun"
sys.path.insert(0, str(REALRUN))

import run_real as rr  # noqa: E402  (bench/realrun helper module)

# Apps the six tasks use, launched in the order the real runs met them.
APP_LAUNCH = {
    "thunar": "thunar /home/agent/Documents",
    "calc": "soffice --calc /home/agent/Documents/sales.xlsx",
    "gedit": "gedit /home/agent/Documents/notes.txt",
    "settings": "xfce4-settings-manager",
}
WINDOW_LINE = re.compile(r'^(w\d+) "')
FIND_QUERIES = [
    {"role": "button"},
    {"role": "menu item"},
    {"name_contains": "e"},
]


def tool_text(reply: dict) -> tuple[str, bool]:
    result = reply.get("result", {})
    parts = [item.get("text", "") for item in result.get("content", []) if item.get("type") == "text"]
    return "\n".join(parts), bool(result.get("isError")) or "error" in reply


def call(mcp: rr.Mcp, name: str, arguments: dict) -> dict:
    reply = mcp.call({"jsonrpc": "2.0", "id": mcp._next(), "method": "tools/call",
                      "params": {"name": name, "arguments": arguments}})
    text, is_error = tool_text(reply)
    return {"call": {"name": name, "input": arguments}, "text": text,
            "chars": len(text), "is_error": is_error}


def window_refs(apps_text: str) -> list[str]:
    refs = []
    for line in apps_text.splitlines():
        match = WINDOW_LINE.match(line.strip())
        if match:
            refs.append(match.group(1))
    return refs


def launch(container: str, command: str) -> None:
    rr.dx(container, ["bash", "-c", f"source /tmp/session.env; ({command} >/dev/null 2>&1 &)"], timeout=30)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--container", default="hcu-lane4")
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    rr.prepare(args.container)
    rr.reset_task(args.container)

    mcp = rr.Mcp(args.container)
    mcp.call({"jsonrpc": "2.0", "id": mcp._next(), "method": "tools/call", "params": {
        "name": "AX", "arguments": {"mode": "apps"}}})  # warm the provider once
    captures = []
    for app, command in APP_LAUNCH.items():
        launch(args.container, command)
        # A blocking screenshot gives the app a moment to map its window; no shell sleep.
        call(mcp, "GUI", {"actions": [{"type": "screenshot"}]})
        apps = call(mcp, "AX", {"mode": "apps"})
        captures.append({"app": app, **apps})
        for ref in window_refs(apps["text"]):
            captures.append({"app": app, **call(mcp, "AX", {"mode": "observe", "window_ref": ref})})
            for query in FIND_QUERIES:
                captures.append({"app": app, **call(mcp, "AX", {
                    "mode": "find", "query": query, "window_ref": ref})})
    mcp.close()

    rows = []
    for index, capture in enumerate(captures):
        name = f"{index:03d}_{capture['app']}_{capture['call']['input'].get('mode', capture['call']['name'])}.txt"
        (out_dir / name).write_text(capture["text"], encoding="utf-8")
        rows.append({"file": name, "app": capture["app"], "call": capture["call"]["input"],
                     "chars": capture["chars"], "is_error": capture["is_error"]})
    summary = {"label": args.label, "container": args.container, "results": rows}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    ok = [r for r in rows if not r["is_error"]]
    observe = [r["chars"] for r in ok if r["call"].get("mode") == "observe"]
    print(json.dumps({"label": args.label, "calls": len(rows), "ok": len(ok),
                      "observe_median_chars": statistics.median(observe) if observe else None}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
