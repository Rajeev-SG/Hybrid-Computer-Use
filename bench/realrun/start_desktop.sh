#!/bin/bash
# Start Xvfb, a D-Bus session and XFCE for the agent user. Writes /tmp/session.env for the bench driver.
export DISPLAY=:1 XDG_RUNTIME_DIR=/run/user/$(id -u)
mkdir -p "$XDG_RUNTIME_DIR" && chmod 700 "$XDG_RUNTIME_DIR"
Xvfb :1 -screen 0 1280x800x24 >/tmp/xvfb.log 2>&1 &
eval "$(dbus-launch --sh-syntax)"
export GTK_MODULES=gail:atk-bridge SAL_USE_VCLPLUGIN=gtk3
# A container has no user namespaces for the browser's own sandbox.
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1
printf 'export DISPLAY=:1\nexport XDG_RUNTIME_DIR=%s\nexport DBUS_SESSION_BUS_ADDRESS=%s\nexport GTK_MODULES=gail:atk-bridge\nexport SAL_USE_VCLPLUGIN=gtk3\nexport WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1\n' \
  "$XDG_RUNTIME_DIR" "$DBUS_SESSION_BUS_ADDRESS" > /tmp/session.env
xfwm4 --compositor=off --replace >/tmp/xfwm4.log 2>&1 &
startxfce4 >/tmp/xfce.log 2>&1 &
