"""Objective checks. usage: check.py <task_id>  -> prints JSON {pass: bool, detail: str}; exit 0."""
import json, os, subprocess, sys, glob
from openpyxl import load_workbook
H = os.path.expanduser("~")
def xl(name, cell, data_only=False):
    return load_workbook(os.path.join(H, "Documents", name), data_only=data_only).active[cell].value
def c_t1(): 
    return os.path.exists(f"{H}/Documents/report_final.txt") and not os.path.exists(f"{H}/Documents/report_draft.txt"), "final exists, draft gone"
def c_t2():
    a = sorted(os.path.basename(p) for p in glob.glob(f"{H}/Documents/Archive/*.txt"))
    return a == ["alpha.txt","beta.txt","gamma.txt"] and not glob.glob(f"{H}/Downloads/*.txt"), f"archive={a}"
def c_t3():
    v = xl("sales.xlsx","B5"); return v is not None and float(v) == 4200, f"B5={v}"
def c_t4():
    f = xl("sales.xlsx","B6"); v = xl("sales.xlsx","B6",True)
    return isinstance(f,str) and f.replace(" ","").upper() == "=SUM(B2:B4)" and v is not None and float(v) == 4500, f"B6 formula={f} value={v}"
def c_t5():
    t = subprocess.run(["xfconf-query","-c","xfwm4","-p","/general/theme"],capture_output=True,text=True).stdout.strip()
    return t == "Kokodi", f"xfwm4 theme={t}"
def c_t6():
    v = xl("order.xlsx","A1"); return str(v).strip() == "ORD-48213", f"A1={v!r}"
def c_t7():
    r = subprocess.run(["dpkg","-s","tree"],capture_output=True,text=True)
    return "Status: install ok installed" in r.stdout, "dpkg status"
tid = sys.argv[1].split("_")[0]
try: ok, d = globals()["c_" + tid]()
except Exception as e: ok, d = False, f"check error: {type(e).__name__}: {e}"
print(json.dumps({"pass": bool(ok), "detail": d}))
