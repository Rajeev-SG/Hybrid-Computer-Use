#!/bin/bash
# Extra state for the held-out tasks in other applications. Runs after tasks/setup.sh, as user 'agent'.
export DISPLAY=:1
[ -f /tmp/session.env ] && source /tmp/session.env
rm -rf ~/Documents/todo.txt /tmp/order_site.json ~/.local/share/epiphany ~/.config/epiphany ~/.cache/epiphany
pkill -f [o]rder_site.py
setsid python3 "$(dirname "$0")/order_site.py" >/dev/null 2>&1 &
python3 - <<'P'
import os
lines = ["Dear customer,", "Thank you for renewing your service agreement.", "Contract reference: KX-7741",
         "Previous reference: KX-5520", "Please quote the contract reference in all letters."]
text = "BT /F1 16 Tf 72 740 Td 28 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
objects = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
           "<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
           f"<</Length {len(text)}>>stream\n{text}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
body, offsets = "%PDF-1.4\n", []
for number, item in enumerate(objects, 1):
    offsets.append(len(body))
    body += f"{number} 0 obj{item}endobj\n"
table = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
body += f"xref\n0 6\n0000000000 65535 f \n{table}trailer<</Size 6/Root 1 0 R>>\nstartxref\n{len(body)}\n%%EOF\n"
open(os.path.expanduser("~/Documents/letter.pdf"), "w").write(body)
P
xfconf-query -c keyboards -p /Default/KeyRepeat -s true 2>/dev/null || xfconf-query -c keyboards -p /Default/KeyRepeat -n -t bool -s true
exit 0
