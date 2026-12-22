"""Does a wait after a click end before a slow web page is there?

usage, inside the desktop container: python3 slow_pages.py <reps> <binary>...
A local server holds the page back in three ways. Each run clicks a link in a warm, idle Epiphany and asks for
three waits. Prints one JSON line per run: how long the call took, and whether the page had arrived by then.
"""
import http.server
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse

from mcp_client import Client

STYLE = "<body style='font:40px sans-serif'>"
KINDS = {
    "hold": "no byte before the delay",
    "script": "the page at once, its content by script after the delay",
    "partial": "a heading at once, the rest of the same response after the delay",
}


class Pages(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def write(self, text):
        self.wfile.write(text.encode())
        self.wfile.flush()

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        kind, _, delay = url.path.strip("/").partition("/")
        if kind in ("hold", "data"):
            time.sleep(float(delay))
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            if kind == "start":
                self.write(f"<title>start</title>{STYLE}<a href='/{url.query}' "
                           "style='position:fixed;inset:0;background:#cde'>Go on</a>")
            elif kind == "script":
                self.write(f"<title>shell</title>{STYLE}<h1>Orders</h1><p id=x></p><script>fetch('/data/{delay}')"
                           ".then(r=>r.text()).then(t=>{x.innerHTML=t;document.title='READY'})</script>")
            elif kind == "partial":
                self.write(f"<title>shell</title>{STYLE}<h1>Orders</h1>" + " " * 2048)
                time.sleep(float(delay))
                self.write("<p style='background:#fc8'>Content</p><script>document.title='READY'</script>")
            else:
                self.write(f"<title>READY</title>{STYLE}<p style='background:#8cf'>Content</p>")
        except BrokenPipeError:
            pass


def browser_cpu():
    total = 0
    for entry in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{entry}/stat") as stream:
                line = stream.read()
        except OSError:
            continue
        if "epiphany" in line or "WebKit" in line:
            total += sum(map(int, line[line.rfind(")") + 2:].split()[11:13]))
    return total


def go_to(url):
    """Type the address and wait until the browser is idle: a busy one keeps every wait at full length."""
    subprocess.run(["xdotool", "key", "ctrl+l"])
    time.sleep(0.3)
    subprocess.run(["xdotool", "type", "--delay", "5", url])
    subprocess.run(["xdotool", "key", "Return"])
    end, quiet, last = time.time() + 15, 0, browser_cpu()
    while time.time() < end and quiet < 4:
        time.sleep(0.2)
        now = browser_cpu()
        quiet, last = quiet + 1 if now - last <= 1 else 0, now


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"
subprocess.run(["pkill", "-x", "epiphany"])
time.sleep(1)
subprocess.Popen(["epiphany", "--incognito-mode", base + "/start?plain/0"],
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(6)
clients = {path: Client(path) for path in sys.argv[2:]}
for rep in range(int(sys.argv[1])):
    for kind in KINDS:
        for delay in ("0.3", "0.8", "1.5", "2.5"):
            for path, client in clients.items():
                go_to(f"{base}/start?{kind}/{delay}")
                client.tool("GUI", actions=[{"type": "screenshot"}])
                started = time.time()
                client.tool("GUI", actions=[{"type": "click", "x": 600, "y": 450}] + [{"type": "wait"}] * 3)
                elapsed = time.time() - started
                titles = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True).stdout
                print(json.dumps({"binary": path.rsplit("/", 1)[-1], "page": kind, "delay_s": float(delay),
                                  "call_s": round(elapsed, 1), "arrived": "READY" in titles}), flush=True)
subprocess.run(["pkill", "-x", "epiphany"])
