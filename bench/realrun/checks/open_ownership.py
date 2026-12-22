"""Does `open` send later input only to the application it opened?

usage, inside the desktop container: python3 open_ownership.py <reps> <binary>...
Every case opens something and types a word into it in the same batch. Prints one JSON line per run: whether the
call succeeded, which window was in front, and whether the case went as it should. In the cases "dialog" and "page"
another application would take the input, so nothing may be typed there.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

from mcp_client import Client

HOME = os.path.expanduser("~")
NOTES, SHEET = HOME + "/Documents/notes.txt", HOME + "/Documents/sales.xlsx"
WORD = "zebra"
CATCHER = """
import gi, sys; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk, GLib
def show():
    window = Gtk.Window(title="Update available"); entry = Gtk.Entry(); window.add(entry)
    entry.connect("changed", lambda e: open("/tmp/caught", "w").write(e.get_text()))
    window.show_all(); window.present_with_time(0)
GLib.timeout_add(int(sys.argv[1]), show); Gtk.main()
"""


def quiet(argv):
    return subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def titles():
    return subprocess.run(["wmctrl", "-l"], capture_output=True, text=True).stdout


def until(condition, seconds=20.0, steady=2.0):
    """Wait until something holds and stays so: a browser can show a title briefly before the page has loaded."""
    end, since = time.monotonic() + seconds, None
    while time.monotonic() < end:
        since = (since or time.monotonic()) if condition() else None
        if since and time.monotonic() - since >= steady:
            return
        time.sleep(0.1)
    raise RuntimeError("the desktop did not get ready:\n" + titles())


def in_front():
    root = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True, text=True).stdout
    window = re.search(r"0x[0-9a-f]+", root)
    text = window and subprocess.run(["xprop", "-id", window[0], "WM_NAME"], capture_output=True, text=True).stdout
    found = re.search(r'= "(.*)"', text or "")
    return found[1] if found else ""


def dialog():
    """An unrelated dialog appears while a slow application starts."""
    quiet(["/usr/bin/python3", "-c", CATCHER, os.environ.get("DIALOG_MS", "1500")])
    return "libreoffice calc", None


def page():
    """A page titled like the path of a spreadsheet that is open behind the browser."""
    quiet(["libreoffice", "--calc", SHEET])
    until(lambda: "sales.xlsx" in titles())
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False) as file:
        file.write("<title>{} - LibreOffice Calc</title><input autofocus oninput='document.title=\"CAUGHT \"+value'>"
                   .format(SHEET))
    quiet(["epiphany", file.name])
    until(lambda: in_front().startswith(SHEET))
    return SHEET, None


def running():
    """A new window from a process that was already running."""
    quiet(["thunar", HOME])
    until(lambda: "Thunar" in titles())
    return HOME + "/Downloads", ("Downloads",)


def handed_over():
    """The desktop's general launcher, in front of a terminal that is already running."""
    quiet(["xfce4-terminal"])
    until(lambda: "Terminal" in titles())
    quiet(["mousepad"])
    until(lambda: "Mousepad" in titles())
    return "terminal emulator", ("Terminal",)


def child():
    """The start script of LibreOffice opens its window from a child process."""
    return "libreoffice calc", ("LibreOffice Calc", "Tip of the Day")


def raised():
    """A file that is already open, behind another window."""
    quiet(["mousepad", NOTES])
    until(lambda: "notes.txt" in titles())
    quiet(["thunar", HOME])
    until(lambda: "Thunar" in titles())
    return NOTES, ("notes.txt",)


def run(case, binary):
    # oosplash starts a killed soffice.bin again, with a recovery dialog.
    for name in ("epiphany", "mousepad", "xfce4-terminal", "oosplash", "soffice.bin"):
        subprocess.run(["pkill", "-9", "-x", name])
    subprocess.run(["pkill", "-9", "-i", "-x", "thunar"])
    subprocess.run(["pkill", "-f", "Update available"])
    # A killed application offers to recover its documents at the next start.
    subprocess.run("rm -rf /tmp/caught ~/Documents/.~lock* ~/.config/libreoffice ~/.local/share/Mousepad; sleep 0.5",
                   shell=True)
    client = Client(binary)
    target, wanted = case()
    text = client.tool("GUI", actions=[{"type": "open", "path": target}, {"type": "type", "text": WORD}])
    front = in_front()
    time.sleep(0.5)
    caught = os.path.exists("/tmp/caught") or "CAUGHT" in titles()
    ok = '"ok":true' in text
    client.close()
    error = re.search(r"failed after[^:]*: ([^\"]*)", text)
    return {"binary": os.path.basename(binary), "case": case.__name__, "ok": ok, "in_front": front, "caught": caught,
            "as_it_should": not caught and (wanted is None or ok and any(name in front for name in wanted)),
            **({"error": error[1][:160]} if error else {})}


def warm_up(binary):
    """Captures fail until the desktop has finished starting."""
    client = Client(binary)
    until(lambda: '"ok":true' in client.tool("GUI", actions=[{"type": "screenshot"}]), 60)
    client.close()


for path in sys.argv[2:]:
    warm_up(path)
for rep in range(int(sys.argv[1])):
    for each in (dialog, page, running, handed_over, child, raised):
        for path in sys.argv[2:]:
            print(json.dumps(run(each, path)), flush=True)
