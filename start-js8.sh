#!/bin/bash
export DISPLAY=:0
export XDG_RUNTIME_DIR=/run/user/1000
export QT_QPA_PLATFORM=xcb
export XAUTHORITY=$(ls /run/user/1000/.mutter-Xwaylandauth.* 2>/dev/null | head -1)
export XAUTHORITY=${XAUTHORITY:-/home/slofi/.Xauthority}

# Ensure PulseAudio JS8Call loopback sink exists
pactl list short sinks | grep -q JS8Call_Loopback || \
  pactl load-module module-null-sink sink_name=JS8Call_Loopback sink_properties=device.description=JS8Call_Loopback

# Start JS8Call in background
js8call >/dev/null 2>&1 &
JS8CALL_PID=$!

# Wait for JS8Call to open audio input, then redirect it to JS8Call_Loopback.monitor
for i in $(seq 1 20); do
  sleep 1
  SOURCE_OUTPUT=$(pactl list short source-outputs | awk -v pid="$JS8CALL_PID" '$3 == pid {print $1}')
  if [ -n "$SOURCE_OUTPUT" ]; then
    pactl move-source-output "$SOURCE_OUTPUT" JS8Call_Loopback.monitor
    break
  fi
done

sleep 1
systemctl --user start js8-app
