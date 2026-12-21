#!/bin/bash
# Reset desktop state to a known baseline. Run as user 'agent' inside the container.
export DISPLAY=:1
[ -f /tmp/session.env ] && source /tmp/session.env
pkill -f xfwm4-settings; pkill -f xfce4-appearance-settings; pkill -fi soffice; pkill -fi thunar; pkill -fi xfce4-terminal; pkill -fi gedit; pkill -f xfce4-settings-manager; pkill -f xfce4-appearance
touch ~/.Xauthority
rm -rf ~/Documents ~/Downloads ~/.config/libreoffice ~/.gitconfig
mkdir -p ~/Documents/Archive ~/Downloads
echo "Draft report body." > ~/Documents/report_draft.txt
printf "Customer: Acme Ltd\nOrder number: ORD-48213\nShip to: 12 Test Street\n" > ~/Documents/notes.txt
for n in alpha beta gamma; do echo "$n" > ~/Downloads/$n.txt; done
python3 - <<'P'
from openpyxl import Workbook
import os
wb=Workbook(); ws=wb.active; ws.title="Sales"
ws.append(["Month","Revenue"]); [ws.append([m,v]) for m,v in [("Jan",1000),("Feb",1500),("Mar",2000),("Apr",None)]]
wb.save(os.path.expanduser("~/Documents/sales.xlsx"))
P
xfconf-query -c xfwm4 -p /general/theme -s Default 2>/dev/null || xfconf-query -c xfwm4 -p /general/theme -n -t string -s Default
exit 0
