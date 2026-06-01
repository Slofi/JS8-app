#!/bin/bash
export DISPLAY=:0
export XDG_RUNTIME_DIR=/run/user/1000
export XAUTHORITY=$(ls /run/user/1000/.mutter-Xwaylandauth.* 2>/dev/null | head -1)
export XAUTHORITY=${XAUTHORITY:-/home/slofi/.Xauthority}
exec sdrpp "$@"
