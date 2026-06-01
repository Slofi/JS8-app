#!/bin/bash
export DISPLAY=:0
export XDG_RUNTIME_DIR=/run/user/1000
export QT_QPA_PLATFORM=xcb
export XAUTHORITY=$(ls /run/user/1000/.mutter-Xwaylandauth.* 2>/dev/null | head -1)
export XAUTHORITY=${XAUTHORITY:-/home/slofi/.Xauthority}
js8call >/dev/null 2>&1 &
sleep 2
systemctl --user start js8-app
