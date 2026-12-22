"""A small shop whose server takes 1.5 s for every answer after the first page. Saves its state for check.py."""
import http.server
import json
import time
import urllib.parse

STATE = "/tmp/order_site.json"
PAGE = "<!doctype html><title>{0}</title><body style='font:20px sans-serif;margin:40px'><h1>{0}</h1>{1}"
FORM = """<form method=post action=/review>
<p><label>Quantity <input name=quantity type=number value=1 min=1></label></p>
<p><label><input type=radio name=delivery value=standard checked> Standard delivery</label></p>
<p><label><input type=radio name=delivery value=express> Express delivery</label></p>
<p><button>Place order</button></p></form>"""
REVIEW = """<p>{quantity} item(s), {delivery} delivery.</p>
<form method=post action=/complete><input type=hidden name=quantity value='{quantity}'>
<input type=hidden name=delivery value='{delivery}'><button>Confirm order</button></form>"""


class Shop(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, title, body):
        data = PAGE.format(title, body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.answer("Shop", FORM)

    def do_POST(self):
        fields = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        order = {key: "".join(c for c in fields.get(key, "") if c.isalnum()) for key in ("quantity", "delivery")}
        time.sleep(1.5)
        if self.path == "/review":
            return self.answer("Review your order", REVIEW.format(**order))
        with open(STATE, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(order) + "\n")
        self.answer("Order complete", "<p>Thank you. Your order is complete.</p>")


http.server.ThreadingHTTPServer(("127.0.0.1", 8099), Shop).serve_forever()
