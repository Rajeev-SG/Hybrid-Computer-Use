"""Simulated desktop for the HCU bench.

One JSON-like world holds files, spreadsheets, settings, the clipboard and a
widget list. The accessibility view, the rendered screenshot, the action
vocabulary and the checks all read that state. It models the shape of the
observe -> act -> verify loop; it is not XFCE, Thunar or LibreOffice.
"""

from __future__ import annotations

import base64
import copy
import io
import json
import re
import time

from PIL import Image, ImageDraw

SCREEN_W, SCREEN_H = 1280, 800
# Same base64 budget as computer-use/native/linux/provider/foundation.py.
SCREENSHOT_MAX_BASE64_CHARS = 480000
ENCODE_VARIANTS = [
    ("PNG", {"compress_level": 3}, "image/png", "png-compression-3"),
    ("JPEG", {"quality": 85}, "image/jpeg", "jpeg-quality-85"),
    ("JPEG", {"quality": 70}, "image/jpeg", "jpeg-quality-70"),
    ("JPEG", {"quality": 55}, "image/jpeg", "jpeg-quality-55"),
    ("JPEG", {"quality": 40}, "image/jpeg", "jpeg-quality-40"),
]
_WORDS = ["display", "audio", "power", "network", "keyboard", "mouse", "privacy", "fonts",
          "printers", "storage", "update", "language", "region", "accessibility", "theme"]


class ActionError(Exception):
    pass


def new_world(task: dict) -> dict:
    """Return a fresh copy of a task's initial world (generator expanded)."""
    world = copy.deepcopy(task["world"])
    gen = world.pop("generator", None)
    if gen and gen.get("kind") == "settings_rows":
        world["widgets"] = settings_rows(gen["n"], gen["target"], gen["target_index"])
    world.setdefault("sheets", {})
    world.setdefault("doc", None)
    world.setdefault("doc_path", None)
    world.setdefault("sheet", None)
    world.setdefault("selection", None)
    world.setdefault("clipboard", None)
    world.setdefault("submissions", [])
    world.setdefault("opened", None)
    world["_export_started"] = None
    return world


def settings_rows(n: int, target: str, target_index: int) -> list[dict]:
    rows = []
    for i in range(n):
        if i == target_index:
            rows.append({"ref": "w_target", "role": "toggle", "name": target, "value": "off"})
            continue
        word = _WORDS[i % len(_WORDS)]
        if i % 3 == 0:
            rows.append({"ref": f"w{i:04d}", "role": "toggle", "name": f"{word.title()} option {i:04d}", "value": "off"})
        else:
            rows.append({"ref": f"w{i:04d}", "role": "list item", "name": f"{word.title()} section {i:04d}"})
    return rows


# ---------------------------------------------------------------- observation

def export_status(world: dict) -> str:
    started = world.get("_export_started")
    if started is None:
        return "idle"
    ready_ms = world.get("async_ready_ms", 1500)
    return "done" if (time.monotonic() - started) * 1000 >= ready_ms else "running"


def widget_value(world: dict, widget: dict) -> str | None:
    if widget.get("computed") == "export_status":
        return export_status(world)
    return widget.get("value")


def a11y_tree(world: dict) -> dict:
    """The accessibility view of the focused window (the AX-style observation)."""
    children: list[dict] = []
    app = world["app"]
    if app == "thunar":
        cwd = world["cwd"].rstrip("/") + "/"
        for path in sorted(world["fs"]):
            if path.startswith(cwd) and "/" not in path[len(cwd):].rstrip("/"):
                children.append({"role": "list item", "name": path[len(cwd):].rstrip("/"), "path": path,
                                 "kind": "folder" if path.endswith("/") else "file"})
    elif app == "editor" and world["doc_path"]:
        children.append({"role": "text", "name": world["doc_path"], "value": world["doc"],
                         "selection": world["selection"]})
    elif app == "calc" and world["sheet"]:
        for addr, value in sorted(world["sheets"].get(world["sheet"], {}).items()):
            children.append({"role": "cell", "name": addr, "value": value})
    elif app == "settings":
        theme = world["settings"].get("/general/theme", "Default")
        children.append({"role": "combo box", "name": "Style", "value": theme, "key": "/general/theme"})
    for widget in world.get("widgets", []):
        node = {"ref": widget["ref"], "role": widget["role"], "name": widget["name"]}
        value = widget_value(world, widget)
        if value is not None:
            node["value"] = value
        children.append(node)
    title = {"thunar": world["cwd"], "editor": world["doc_path"] or "Text editor",
             "calc": world["sheet"] or "Calc", "settings": "Settings Manager",
             "form": "Form", "export": "Export"}.get(app, app)
    return {"app": app, "title": title, "children": children}


def a11y_text(world: dict) -> str:
    return json.dumps(a11y_tree(world), separators=(",", ":"), ensure_ascii=False)


def render(world: dict) -> Image.Image:
    """Draw the focused window the way a screenshot would show it (viewport only)."""
    img = Image.new("RGB", (SCREEN_W, SCREEN_H), (46, 52, 64))
    draw = ImageDraw.Draw(img)
    draw.rectangle([120, 60, 1160, 740], fill=(245, 245, 245))
    draw.rectangle([120, 60, 1160, 92], fill=(70, 90, 120))
    tree = a11y_tree(world)
    draw.text((132, 70), str(tree["title"])[:120], fill=(255, 255, 255))
    y = 110
    for node in tree["children"][:40]:
        label = f"{node.get('name', '')}  {node.get('value', '') if node.get('value') is not None else ''}"
        draw.text((140, y), label[:150], fill=(20, 20, 20))
        y += 16
        if y > 720:
            break
    return img


def encode(img: Image.Image) -> tuple[str, str, str]:
    """Encode with the provider's cascade: PNG first, then JPEG qualities until under budget."""
    best = None
    for fmt, kwargs, mime, label in ENCODE_VARIANTS:
        buf = io.BytesIO()
        source = img if fmt == "PNG" else img.convert("RGB")
        source.save(buf, format=fmt, **kwargs)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        if best is None or len(b64) < len(best[0]):
            best = (b64, mime, label)
        if len(b64) <= SCREENSHOT_MAX_BASE64_CHARS:
            break
    return best


# ---------------------------------------------------------------- actions

def _num_or_text(value):
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return float(text) if "." in text else int(text)
    return text


def _sheet_for(world: dict, file: str | None) -> str:
    target = file or world.get("sheet")
    if not target or target not in world["sheets"]:
        raise ActionError("no spreadsheet is open for this cell change")
    return target


def apply(world: dict, action: dict) -> str:
    """Apply one action to the world. Raises ActionError on a refused action."""
    kind = action.get("type")
    if kind == "open_app":
        world["app"] = action["app"]
        return f"opened {action['app']}"
    if kind == "open_file":
        path = action["path"]
        if path.endswith(".txt"):
            if path not in world["fs"]:
                raise ActionError(f"no such file {path}")
            world["app"], world["doc_path"], world["doc"] = "editor", path, world["fs"][path]
            world["selection"] = None
        elif path.endswith(".xlsx"):
            if path not in world["sheets"]:
                raise ActionError(f"no such spreadsheet {path}")
            world["app"], world["sheet"] = "calc", path
        else:
            raise ActionError("unsupported file type")
        return f"opened {path}"
    if kind == "rename":
        src, dst = action["from"], action["to"]
        if src not in world["fs"]:
            raise ActionError(f"no such file {src}")
        if dst in world["fs"]:
            raise ActionError(f"{dst} already exists")
        world["fs"][dst] = world["fs"].pop(src)
        return f"renamed {src} -> {dst}"
    if kind == "move":
        dest_dir = action["to"].rstrip("/")
        if dest_dir + "/" not in world["fs"]:
            raise ActionError(f"no such folder {dest_dir}")
        for src in action["paths"]:
            if src not in world["fs"]:
                raise ActionError(f"no such file {src}")
            world["fs"][f"{dest_dir}/{src.rsplit('/', 1)[1]}"] = world["fs"].pop(src)
        return f"moved {len(action['paths'])} item(s) to {dest_dir}"
    if kind == "select_text":
        if world["doc"] is None:
            raise ActionError("no text document is open")
        match = re.search(action["pattern"], world["doc"])
        if not match:
            raise ActionError("pattern not found in document")
        world["selection"] = match.group(0)
        return f"selected {world['selection']}"
    if kind == "copy":
        if world["selection"] is None:
            raise ActionError("nothing is selected")
        world["clipboard"] = world["selection"]
        return "copied selection"
    if kind == "new_sheet":
        world["sheets"][action["path"]] = {}
        world["app"], world["sheet"] = "calc", action["path"]
        return f"new spreadsheet {action['path']}"
    if kind == "paste":
        if world["clipboard"] is None:
            raise ActionError("clipboard is empty")
        target = _sheet_for(world, None)
        world["sheets"][target][action["cell"]] = _num_or_text(world["clipboard"])
        return f"pasted into {action['cell']}"
    if kind == "set_cell":
        target = _sheet_for(world, action.get("file"))
        world["sheets"][target][action["cell"]] = _num_or_text(action["value"])
        return f"set {action['cell']}"
    if kind == "save":
        target = _sheet_for(world, None)
        world["fs"][target] = None
        return f"saved {target}"
    if kind == "set_setting":
        world["settings"][action["key"]] = action["value"]
        return f"set {action['key']}"
    if kind == "click":
        widget = _widget(world, action["ref"])
        if widget["role"] == "toggle":
            widget["value"] = "on" if widget.get("value") == "off" else "off"
            return f"toggled {widget['name']} -> {widget['value']}"
        if widget["name"] == "Export":
            world["_export_started"] = time.monotonic()
            return "export started"
        if widget["name"] == "Submit":
            fields = {w["name"]: w["value"] for w in world["widgets"] if w["role"] == "textfield"}
            world["submissions"].append(fields)
            return "submitted"
        if widget["name"] == "Open exported file":
            if export_status(world) != "done":
                raise ActionError("export is not finished")
            world["opened"] = "export.pdf"
            return "opened export.pdf"
        return f"clicked {widget['name']}"
    if kind == "type":
        widget = _widget(world, action["ref"])
        if widget["role"] != "textfield":
            raise ActionError(f"{action['ref']} is not a text field")
        widget["value"] = action["text"]
        return f"typed into {widget['name']}"
    if kind == "wait_for":
        return _wait(world, action)
    raise ActionError(f"unknown action type {kind!r}")


def _widget(world: dict, ref: str) -> dict:
    for widget in world.get("widgets", []):
        if widget["ref"] == ref:
            return widget
    raise ActionError(f"no element with ref {ref}")


def _wait(world: dict, action: dict) -> str:
    """Poll the widget until its value matches. This is the settle wait."""
    widget = _widget(world, action["ref"])
    deadline = time.monotonic() + action.get("timeout_ms", 4000) / 1000.0
    while True:
        if widget_value(world, widget) == action["value"]:
            return f"{widget['name']} is {action['value']}"
        if time.monotonic() >= deadline:
            raise ActionError(f"timed out waiting for {widget['name']} to be {action['value']}")
        time.sleep(0.025)


# ---------------------------------------------------------------- checks

def _names(world: dict, directory: str, ext: str) -> list[str]:
    prefix = directory.rstrip("/") + "/"
    out = []
    for path in world["fs"]:
        if path.startswith(prefix) and "/" not in path[len(prefix):].rstrip("/"):
            name = path[len(prefix):]
            if name.endswith(ext):
                out.append(name)
    return sorted(out)


def _sum_formula(world: dict, sheet: str, formula: str):
    match = re.fullmatch(r"=SUM\(([A-Z])(\d+):([A-Z])(\d+)\)", formula.replace(" ", "").upper())
    if not match:
        return None
    col, start, end = match.group(1), int(match.group(2)), int(match.group(4))
    total = 0
    for row in range(start, end + 1):
        value = world["sheets"].get(sheet, {}).get(f"{col}{row}")
        if isinstance(value, (int, float)):
            total += value
    return total


def check(world: dict, spec: dict) -> tuple[bool, str]:
    kind = spec["kind"]
    if kind == "fs_exists":
        return spec["path"] in world["fs"], spec["path"]
    if kind == "fs_missing":
        return spec["path"] not in world["fs"], spec["path"]
    if kind == "fs_names":
        names = _names(world, spec["dir"], spec["ext"])
        return names == sorted(spec["names"]), f"names={names}"
    if kind == "cell_eq":
        value = world["sheets"].get(spec["file"], {}).get(spec["cell"])
        return value == spec["value"], f"{spec['cell']}={value!r}"
    if kind == "cell_formula":
        value = world["sheets"].get(spec["file"], {}).get(spec["cell"])
        return value == spec["formula"], f"{spec['cell']}={value!r}"
    if kind == "cell_value":
        value = _sum_formula(world, spec["file"], world["sheets"].get(spec["file"], {}).get(spec["cell"]) or "")
        return value == spec["value"], f"{spec['cell']} evaluates to {value!r}"
    if kind == "setting_eq":
        value = world["settings"].get(spec["key"])
        return value == spec["value"], f"{spec['key']}={value!r}"
    if kind == "widget_eq":
        return _widget(world, spec["ref"]).get("value") == spec["value"], f"{spec['ref']}"
    if kind == "submission_eq":
        ok = spec["value"] in world["submissions"]
        return ok, f"submissions={world['submissions']}"
    if kind == "opened_eq":
        return world["opened"] == spec["value"], f"opened={world['opened']!r}"
    raise ValueError(f"unknown check kind {kind}")
