#!/bin/bash
# Extra state for the held-out tasks. Runs after tasks/setup.sh, as user 'agent' inside the container.
export DISPLAY=:1
[ -f /tmp/session.env ] && source /tmp/session.env
pkill -f xfwm4-workspace-settings; pkill -fi mousepad
rm -rf ~/.config/Mousepad ~/.local/share/Mousepad
python3 - <<'P'
import os
from openpyxl import Workbook
docs = os.path.expanduser("~/Documents/")
open(docs + "memo.txt", "w").write(
    "To: all staff\nFrom: Operations\n\n"
    "Acme signed the renewal on Monday. From next month Acme will bill quarterly.\n"
    "Send questions about the Acme account to the finance desk.\n"
    + "".join(f"Item {i}: no change.\n" for i in range(1, 41))
    + "Reminder: the Acme portal closes on Friday.\n")
open(docs + "invoice.txt", "w").write(
    "INVOICE 2291\nConsulting   1,250\nTravel         310\nDiscount       -75\n"
    "Subtotal     1,485\nTax            297\nTotal amount due: 1782\nPaid to date: 0\n")
wb = Workbook(); ws = wb.active; ws.title = "Stock"
for row in [("Item", "Count"), ("Bolts", 120), ("Nuts", 95), ("Washers", 300)]: ws.append(row)
wb.save(docs + "inventory.xlsx")
wb = Workbook(); ws = wb.active; ws.title = "Budget"
for row in [("Line", "Plan", "Actual"), ("Rent", 900, 900), ("Software", 400, 380), ("Consulting", 1800, None)]: ws.append(row)
wb.save(docs + "budget.xlsx")
P
xfconf-query -c xfwm4 -p /general/workspace_count -s 4 2>/dev/null || xfconf-query -c xfwm4 -p /general/workspace_count -n -t int -s 4
exit 0
