#!/bin/bash
# Reset desktop state to a known baseline. Run as user 'agent' inside the container.
export DISPLAY=:1
[ -f /tmp/session.env ] && source /tmp/session.env
pkill -f xfwm4-settings; pkill -f xfce4-appearance-settings; pkill -fi soffice; pkill -fi thunar; pkill -fi xfce4-terminal; pkill -fi gedit; pkill -f xfce4-settings-manager; pkill -f xfce4-appearance
pkill -x mousepad; pkill -f xfwm4-workspace-settings; pkill -f xfce4-keyboard-settings; pkill -x epiphany; pkill -x evince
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
xfconf-query -c xfwm4 -p /general/workspace_count -s 4 2>/dev/null || xfconf-query -c xfwm4 -p /general/workspace_count -n -t int -s 4
# Without a window manager no window gets the focus. It can lose a race with the session at the start.
if ! wmctrl -m >/dev/null 2>&1; then
  setsid xfwm4 --compositor=off --replace >/tmp/xfwm4.log 2>&1 &
  for _ in $(seq 50); do wmctrl -m >/dev/null 2>&1 && break; sleep 0.1; done
fi
exit 0
