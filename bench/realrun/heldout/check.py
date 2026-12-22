"""Objective checks for the held-out tasks. usage: check.py <task_id> -> one JSON line {pass, detail}."""
import csv, json, os, subprocess, sys
from openpyxl import load_workbook

D = os.path.expanduser("~/Documents/")


def h1():
    ok = os.path.isfile(D + "Contracts/notes.txt") and os.path.isfile(D + "notes.txt")
    return ok and open(D + "Contracts/notes.txt").read() == open(D + "notes.txt").read(), f"copy and original present={ok}"


def h2():
    text = open(D + "memo.txt").read()
    ok = text.count("Globex") == 4 and "acme" not in text.lower() and text.count("no change.") == 40
    return ok, f"Globex={text.count('Globex')} Acme={text.count('Acme')}"


def h3():
    wb = load_workbook(D + "inventory.xlsx")
    ok = sorted(wb.sheetnames) == ["Stock", "Summary"] and wb["Summary"]["A1"].value == "Total"
    return ok and wb["Stock"]["B4"].value == 300, f"sheets={wb.sheetnames}"


def h4():
    out = subprocess.run(["xfconf-query", "-c", "xfwm4", "-p", "/general/workspace_count"],
                         capture_output=True, text=True).stdout.strip()
    return out == "6", f"workspace_count={out}"


def h5():
    rows = [r for r in csv.reader(open(D + "sales.csv")) if any(r)]
    want = [["Month", "Revenue"], ["Jan", "1000"], ["Feb", "1500"], ["Mar", "2000"], ["Apr", ""]]
    return rows == want and os.path.isfile(D + "sales.xlsx"), f"rows={rows}"


def h6():
    ws = load_workbook(D + "budget.xlsx").active
    v = ws["C4"].value
    return v is not None and float(v) == 1782 and ws["C3"].value == 380, f"C4={v!r}"


try:
    ok, detail = globals()[sys.argv[1].split("_")[0]]()
except Exception as e:
    ok, detail = False, f"check error: {type(e).__name__}: {e}"
print(json.dumps({"pass": bool(ok), "detail": detail}))
