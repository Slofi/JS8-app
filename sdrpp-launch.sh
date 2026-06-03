#!/bin/bash
export DISPLAY=:0
export XDG_RUNTIME_DIR=/run/user/1000
export XAUTHORITY=$(ls /run/user/1000/.mutter-Xwaylandauth.* 2>/dev/null | head -1)
export XAUTHORITY=${XAUTHORITY:-/home/slofi/.Xauthority}

# Ensure PulseAudio JS8Call loopback sink exists
pactl list short sinks | grep -q JS8Call_Loopback || \
  pactl load-module module-null-sink sink_name=JS8Call_Loopback sink_properties=device.description=JS8Call_Loopback

# Start SDR++ in background
sdrpp "$@" &
SDRPP_PID=$!

# Wait for SDR++ to open an audio stream, then redirect it to the loopback
for i in $(seq 1 20); do
  sleep 1
  SINK_INPUT=$(pactl list short sink-inputs | awk -v pid="$SDRPP_PID" '$3 == pid {print $1}')
  if [ -n "$SINK_INPUT" ]; then
    pactl move-sink-input "$SINK_INPUT" JS8Call_Loopback
    break
  fi
done

wait "$SDRPP_PID"
