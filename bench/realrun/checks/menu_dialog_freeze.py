"""Does Thunar survive "File > Create Folder..." activated through AX?

The menu item runs a modal dialog inside its accessibility action, which can lock the application for good.
usage, inside the desktop container: python3 menu_dialog_freeze.py <reps> <binary>...
Prints one JSON line per run. "alive" means that Thunar still answers its accessibility interface afterwards and
that Escape closed the dialog.
"""
import json
import os
import re
import subprocess
import sys
import time

from mcp_client import Client


def ref(client, **query):
    match = re.search(r"\br\d+\b", client.tool("AX", mode="find", query=query))
    return match and match[0]


def windows():
    return subprocess.run(["wmctrl", "-l"], capture_output=True, text=True).stdout


def answers():
    """Ask Thunar for its windows, from another process with a time limit."""
    code = ("import gi; gi.require_version('Atspi','2.0'); from gi.repository import Atspi; d=Atspi.get_desktop(0)\n"
            "a=[d.get_child_at_index(i) for i in range(d.get_child_count())]\n"
            "a=[x for x in a if x and 'hunar' in (x.get_name() or '')]\n"
            "print(bool(a) and a[0].get_child_at_index(0).get_name())")
    try:
        out = subprocess.run(["/usr/bin/python3", "-c", code], capture_output=True, text=True, timeout=8)
    except subprocess.TimeoutExpired:
        return False
    return out.returncode == 0 and out.stdout.strip() not in {"", "False"}


def run(binary):
    subprocess.run(["pkill", "-9", "-i", "-x", "thunar"])
    time.sleep(0.5)
    subprocess.Popen(["thunar", os.path.expanduser("~/Documents")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.5)
    client = Client(binary)
    client.tool("AX", mode="act", actions=[{"type": "click", "ref": ref(client, name_equals="File", role="menu")}],
                observe="none")
    item = ref(client, name_contains="Create Folder")
    started = time.time()
    # As an agent does it: the result includes a look at the application, which now shows the dialog.
    client.tool("AX", mode="act", actions=[
        {"type": "click", "ref": item}, {"type": "wait", "window": "Create New Folder", "timeout_ms": 4000}])
    elapsed = time.time() - started
    time.sleep(1.5)
    dialog = "Create New Folder" in windows()
    subprocess.run(["xdotool", "key", "Escape"])
    time.sleep(1)
    closed, answered = "Create New Folder" not in windows(), answers()
    client.process.kill()
    return {"binary": binary.rsplit("/", 1)[-1], "call_s": round(elapsed, 1), "dialog": dialog,
            "dialog_closed": closed, "answers": answered, "alive": bool(item and dialog and closed and answered)}


for rep in range(int(sys.argv[1])):
    for path in sys.argv[2:]:
        print(json.dumps(run(path)), flush=True)
