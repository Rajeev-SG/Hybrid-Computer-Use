"""AX access to the lane container for replay and annotation.

The MCP server (`computer-use mcp`) answers AX calls as text, which has no bounds. The same AX
tree with bounds comes from `computer-use observe <app> --json`, which runs in the container
under the same session. That is the only AX source the replay uses to re-resolve a target.
"""

from __future__ import annotations

import json
import re
import shlex

from bench.realrun.run_real import dx

SCREEN_SIZE = (1280, 800)  # Xvfb geometry in start_desktop.sh
_APP_LINE = re.compile(r'app=(\S+)')


class AXError(RuntimeError):
    pass


def cli_observe(container: str, app: str) -> list[dict]:
    """Elements (role, name, bounds, depth, ...) of the app's window, in document order."""
    out = dx(container, ["bash", "-c",
                         "source /tmp/session.env; export XDG_RUNTIME_DIR=/tmp/xdg-agent; "
                         f"computer-use observe {shlex.quote(app)} --json"], timeout=60)
    try:
        payload = json.loads(out.stdout)
    except json.JSONDecodeError as exc:
        raise AXError(f"observe {app}: unreadable output: {out.stdout[:120]!r} {out.stderr[-120:]!r}") from exc
    if not payload.get("ok"):
        raise AXError(f"observe {app}: {payload.get('code')}: {str(payload.get('message', ''))[:160]}")
    return payload.get("elements", [])


def apps_from_text(text: str) -> list[str]:
    """App names in an `apps` listing, one per window line, de-duplicated in order."""
    seen: list[str] = []
    for line in text.splitlines():
        m = _APP_LINE.search(line)
        if m and m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def image_size_from(text: str) -> tuple[int, int] | None:
    """Screenshot size from a GUI result: `"screen":{"height":768,...,"width":1229}`."""
    m = re.search(r'"screen":\{[^}]*"height":(\d+)[^}]*"width":(\d+)', text)
    if m:
        return int(m.group(2)), int(m.group(1))
    m = re.search(r'"width":(\d+),"height":(\d+)', text)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None
