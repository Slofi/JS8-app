type:: project
status:: active
tags:: #js8call #ghostnet #HF #cyberdeck #flask
updated:: 2026-06-03

# JS8-app

> JS8Call receive-only monitoring frontend. Connects to JS8Call's TCP API (port 2237) and presents decoded HF digital traffic in the app-stack dark/amber style.
> Auto-synced to Logseq · managed by Claude · source: Projects/js8-app/js8-app.md

## State

| **Label** | Value |
|-----------|-------|
| Status | Active — receiving live JS8 traffic, feed filter working |
| Port | 5500 |
| Host | Cyberdeck (Rock 5B, 100.97.104.107) |
| JS8Call API | localhost:2237 (TCP, JSON events) |
| Venv | `~/Projects/js8-app/venv/` |
| Service | `js8-app.service` (user systemd, on-demand) |
| Launcher | Added to CD Dashboard as `JS8` tile |

## Access

| | |
|--|--|
| UI | `http://localhost:5500` (via Launcher tile) |
| SSH | `ssh slofi@100.97.104.107` |
| Service | `systemctl --user start/stop/restart js8-app` |

## Quick Commands

Start manually:
```bash
cd ~/Projects/js8-app && venv/bin/python app.py
```

Check logs:
```bash
journalctl --user -u js8-app -f
```

Install (first time on CD — JS8Call must be running first):
```bash
cd ~/Projects/js8-app
python3 -m venv venv
venv/bin/pip install -r requirements.txt
mkdir -p ~/.config/systemd/user
cp js8-app.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable js8-app.service
systemctl --user start js8-app.service
```

## Key Paths

| | |
|--|--|
| App | `~/Projects/js8-app/app.py` |
| Template | `~/Projects/js8-app/templates/index.html` |
| CSS | `~/Projects/js8-app/static/style.css` |
| Service | `~/Projects/js8-app/js8-app.service` |

## Pending

- Test 40m (7.078 MHz) evening/night when band opens — current decodes are 20m
- Consider persisting messages to SQLite for post-session review

## Audio Routing (current working setup)

**Signal flow:** RTL-SDR → SDR++ → PulseAudio JS8Call_Loopback sink → JS8Call_Loopback.monitor → JS8Call → TCP :2237 → js8-app

**What's persistent:**
- `snd-aloop` in `/etc/modules` — ALSA loopback loads at boot
- `sdrpp-launch.sh` — creates JS8Call_Loopback PulseAudio null sink if missing, starts SDR++, waits for its audio stream, auto-redirects it to the loopback
- JS8Call audio input: `JS8Call_Loopback.monitor`

**JS8Call is now installed via apt** (`sudo apt install js8call`, v2.2.0), at `/usr/bin/js8call`. Old compiled WSJT-X binary at `/usr/local/bin/wsjtx` removed.

## JS8Call compile notes (CD / aarch64 — SUPERSEDED, now using apt)

```bash
sudo apt install -y qt5-default qtmultimedia5-dev libqt5multimedia5-plugins \
    libfftw3-dev libgfortran5 gfortran cmake libhamlib-dev libboost-all-dev \
    libasound2-dev libpulse-dev git

git clone https://github.com/js8call/js8call.git
cd js8call
mkdir build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release
make -j$(nproc)
sudo make install
```

Compile time: ~20–30 min on Rock 5B. JS8Call binary ends up at `/usr/local/bin/js8call`.

Run headless (JS8Call needs a display — use Xvfb if no GNOME session):
```bash
# If GNOME is running (CD normal state), just launch normally:
js8call &
# TCP API starts automatically on port 2237
```

## Changelog

- **2026-06-03** — Feed noise filter: `RX.ACTIVITY` events with no decoded callsign are now dropped before storage and SSE broadcast (were ~90% of feed volume, all garbled fragments). Feed now shows only messages where a callsign was identified. Added `DIR`/`ACT` type tag on each feed row. `stripCallPrefix()` in frontend removes redundant `CALLSIGN: ` prefix from text column (JS8Call repeats it, already shown in From column).
- **2026-06-02** — Audio routing fixed. JS8Call reinstalled via apt (v2.2.0, `/usr/bin/js8call`). Old compiled WSJT-X binary removed. snd-aloop added to /etc/modules. sdrpp-launch.sh now auto-creates PulseAudio loopback sink and redirects SDR++ audio to it on start. JS8Call input: JS8Call_Loopback.monitor. Waterfall confirmed live, awaiting real traffic decode.
- **2026-06-01** — JS8Call compiled from source on CD (aarch64). Installed at `/usr/local/bin/wsjtx` + symlink `js8call`. js8-app venv + service deployed. Pending: audio routing.
- **2026-06-01** — Initial build. Flask SSE backend connecting to JS8Call TCP API. Feed tab (live messages, band tuning, directed filter), Stations tab, Info tab (stats, frequency reference, GhostNet notes, propagation guide). Dark/amber style matching app-stack. Launcher tile added.

---
---
# ////// FULL REFERENCE //////

## Architecture

- **No DSP in this app** — JS8Call does all the work. This app connects to its TCP JSON API on port 2237 and presents the decoded output.
- **SSE push** — backend maintains a persistent TCP connection to JS8Call, parses events, broadcasts to frontend via Server-Sent Events. Frontend reconnects automatically.
- **Receive-only** — tuning command (`RIG.SET_FREQ`) is sent to JS8Call via the same TCP API. No TX capability exposed.
- **In-memory only** — messages and stations are stored in RAM, not persisted to disk. Clear on restart.

## JS8Call TCP API

Port 2237. JSON objects, one per line, terminated by `\n`.

Key event types received:
- `RX.ACTIVITY` — raw fragment decodes. Only stored if a callsign was identified (`from` not empty); empty-from fragments are dropped as noise.
- `RX.DIRECTED` — fully decoded directed message with from/to/text. Always stored.
- `RX.CALL_ACTIVITY` — periodic list of heard callsigns; populates Stations tab.
- `RIG.FREQ` — dial frequency update.

Outgoing command to change frequency:
```json
{"type": "RIG.SET_FREQ", "value": {"DIAL": 14078000}}
```

## Tabs

| Tab | Contents |
|-----|----------|
| Feed | Live decoded message stream. Band buttons tune JS8Call. "Directed only" filter. Column headers: Time / From / To / Message / SNR / kHz. |
| Stations | Table of unique callsigns heard this session, sorted by most recent. Shows SNR (colour-coded), age, freq, grid. |
| Info | Session stats, standard JS8 calling frequency table, propagation guide, GhostNet notes. |

## Burger menu

- Font size (zoom ±)
- Accent colour picker (persisted in localStorage)
- Auto-scroll toggle
- Highlight directed msgs toggle
- Clear feed & stations
- Restart / Stop service
