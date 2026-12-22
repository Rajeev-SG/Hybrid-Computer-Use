"""Objective checks for the held-out tasks in other applications. usage: check.py <task_id> -> one JSON line."""
import json, os, subprocess, sys
from openpyxl import load_workbook

HOME = os.path.expanduser("~/")
D = HOME + "Documents/"


def a1():
    text = open(D + "todo.txt").read()
    return text.strip() == "Call the plumber on Tuesday", f"text={text!r}"


def a2():
    names = sorted(os.listdir(HOME + "Downloads")), sorted(os.listdir(HOME + "Downloads/Old"))
    return names == (["Old", "alpha.txt", "gamma.txt"], ["beta.txt"]), f"names={names}"


def a3():
    orders = [json.loads(line) for line in open("/tmp/order_site.json")]
    return orders == [{"quantity": "3", "delivery": "express"}], f"orders={orders}"


def a4():
    ws = load_workbook(D + "sales.xlsx").active
    bold = {name: bool(ws[name].font.b) for name in ("A1", "B1", "A2", "B2")}
    ok = bold == {"A1": True, "B1": True, "A2": False, "B2": False} and ws["B4"].value == 2000
    return ok, f"bold={bold}"


def a5():
    out = subprocess.run(["xfconf-query", "-c", "keyboards", "-p", "/Default/KeyRepeat"],
                         capture_output=True, text=True).stdout.strip()
    return out == "false", f"KeyRepeat={out}"


def a6():
    names = sorted(name for name in os.listdir(D) if name.endswith(".txt"))
    return names == ["KX-7741.txt", "report_draft.txt"], f"names={names}"


try:
    ok, detail = globals()[sys.argv[1].split("_")[0]]()
except Exception as e:
    ok, detail = False, f"check error: {type(e).__name__}: {e}"
print(json.dumps({"pass": bool(ok), "detail": detail}))
