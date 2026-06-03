"""
JS8-app — JS8Call monitoring frontend.
Connects to JS8Call TCP JSON API (port 2237) and presents decoded HF traffic.
Port: 5500
"""

import json
import os
import queue
import re
import socket
import subprocess
import threading
import time

from flask import Flask, Response, jsonify, render_template, request

app = Flask(__name__)

JS8CALL_HOST = os.environ.get('JS8CALL_HOST', '127.0.0.1')
JS8CALL_PORT = int(os.environ.get('JS8CALL_PORT', 2237))
PORT = int(os.environ.get('JS8_APP_PORT', 5500))

# ── JS8 message parser ───────────────────────────────────────────────────────

_CALL_RE = r'[A-Z0-9]{3,12}'

def _parse_js8(message):
    """Extract (from, to, text) from a raw JS8 decoded message string."""
    if not message:
        return '', '', ''
    m = re.match(r'^(' + _CALL_RE + r'):\s*(.*)$', message.strip())
    if not m:
        return '', '', message.strip()
    from_call = m.group(1)
    rest = m.group(2).strip()
    m2 = re.match(r'^(@?' + _CALL_RE + r')\s+(.*)$', rest)
    if m2:
        return from_call, m2.group(1), m2.group(2).strip()
    return from_call, '', rest

# ── In-memory state ──────────────────────────────────────────────────────────

_lock       = threading.Lock()
_messages   = []
_stations   = {}
_js8_status = {'connected': False, 'dial_freq': None, 'band': None, 'mode': None}
MAX_MESSAGES = 500

BANDS = {
    '80m': 3578000, '40m': 7078000,  '30m': 10130000,
    '20m': 14078000, '17m': 18104000, '15m': 21078000, '10m': 28078000,
}

def _freq_to_band(hz):
    if hz is None: return None
    mhz = hz / 1e6
    if   mhz < 4:  return '80m'
    elif mhz < 8:  return '40m'
    elif mhz < 11: return '30m'
    elif mhz < 15: return '20m'
    elif mhz < 19: return '17m'
    elif mhz < 22: return '15m'
    elif mhz < 30: return '10m'
    return None

# ── SSE broadcast ────────────────────────────────────────────────────────────

_sse_clients = []
_sse_lock    = threading.Lock()

def _broadcast(event_type, data):
    payload = f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
    with _sse_lock:
        dead = []
        for q in _sse_clients:
            try: q.put_nowait(payload)
            except Exception: dead.append(q)
        for q in dead: _sse_clients.remove(q)

# ── JS8Call TCP JSON handler ─────────────────────────────────────────────────
# Data is in msg['params'], not msg['value']

def _handle_msg(msg):
    try:
        msg_type = msg.get('type', '')
        params   = msg.get('params', {})
        if not isinstance(params, dict):
            params = {}
        ts = int(time.time())

        if msg_type == 'RIG.FREQ':
            dial = params.get('DIAL')
            with _lock:
                _js8_status['dial_freq'] = dial
                _js8_status['band']      = _freq_to_band(dial)
            _broadcast('status', dict(_js8_status))

        elif msg_type == 'RX.CALL_ACTIVITY':
            ts_now = int(time.time())
            with _lock:
                for callsign, info in params.items():
                    if callsign.startswith('_'):
                        continue
                    snr  = info.get('SNR', 0)
                    grid = info.get('GRID', '')
                    _stations[callsign] = {
                        'last_heard': ts_now,
                        'snr':  snr,
                        'freq': None,
                        'grid': grid,
                    }
            _broadcast('stations', {k: dict(v) for k, v in _stations.items()})

        elif msg_type in ('RX.ACTIVITY', 'RX.DIRECTED'):
            # text may be in params['TEXT'] or in the top-level 'value' string
            value_str = msg.get('value', '')
            text      = params.get('TEXT', '') or (value_str if isinstance(value_str, str) else '')
            snr       = params.get('SNR', 0)
            freq      = params.get('OFFSET', params.get('FREQ', 0))
            dial      = params.get('DIAL')
            from_call = params.get('FROM', '')
            to_call   = params.get('TO', '')

            if not from_call:
                from_call, to_call, text = _parse_js8(text)

            # Drop empty-from RX.ACTIVITY — these are fragment decodes with no
            # identified callsign (garbled noise, "……" end markers, etc.)
            if msg_type == 'RX.ACTIVITY' and not from_call:
                if dial:
                    with _lock:
                        _js8_status['dial_freq'] = dial
                        _js8_status['band']      = _freq_to_band(dial)
                    _broadcast('status', dict(_js8_status))
                return

            out = {
                'ts':       ts,
                'type':     msg_type,
                'from':     from_call,
                'to':       to_call,
                'text':     text,
                'raw':      params.get('TEXT', ''),
                'snr':      snr,
                'freq':     freq,
                'grid':     params.get('GRID', ''),
                'directed': msg_type == 'RX.DIRECTED',
            }
            with _lock:
                _messages.append(out)
                if len(_messages) > MAX_MESSAGES:
                    del _messages[:-MAX_MESSAGES]
                if from_call:
                    _stations[from_call] = {
                        'last_heard': ts,
                        'snr':  snr,
                        'freq': freq,
                        'grid': params.get('GRID', ''),
                    }
            _broadcast('message', out)

            if dial:
                with _lock:
                    _js8_status['dial_freq'] = dial
                    _js8_status['band']      = _freq_to_band(dial)
                _broadcast('status', dict(_js8_status))

    except Exception:
        pass

# ── JS8Call command sender ───────────────────────────────────────────────────

def _send_cmd(cmd: dict):
    """Open a short-lived TCP connection and send one JSON command to JS8Call."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(3)
        s.connect((JS8CALL_HOST, JS8CALL_PORT))
        s.sendall((json.dumps(cmd) + '\n').encode())
        data = s.recv(4096)
        s.close()
        if data:
            try:
                _handle_msg(json.loads(data.split(b'\n')[0]))
            except Exception:
                pass
    except Exception:
        pass

# ── TCP listener ─────────────────────────────────────────────────────────────

def _listener():
    while True:
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(15)
            sock.connect((JS8CALL_HOST, JS8CALL_PORT))

            with _lock:
                _js8_status['connected'] = True
            _broadcast('status', dict(_js8_status))
            _send_cmd({'type': 'RIG.GET_FREQ', 'value': '', 'params': {}})

            buf = b''
            last_poll = 0
            while True:
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    chunk = b''

                if chunk:
                    buf += chunk
                    while b'\n' in buf:
                        line, buf = buf.split(b'\n', 1)
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            _handle_msg(json.loads(line))
                        except json.JSONDecodeError:
                            pass

                # poll every 15s
                if time.time() - last_poll > 15:
                    _send_cmd({'type': 'RIG.GET_FREQ', 'value': '', 'params': {}})
                    _send_cmd({'type': 'RX.GET_CALL_ACTIVITY', 'value': '', 'params': {}})
                    last_poll = time.time()

        except (ConnectionRefusedError, OSError):
            pass
        finally:
            if sock:
                try: sock.close()
                except Exception: pass

        with _lock:
            _js8_status['connected'] = False
        _broadcast('status', dict(_js8_status))
        time.sleep(3)


threading.Thread(target=_listener, daemon=True).start()

# ── Routes ───────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/status')
def api_status():
    with _lock:
        return jsonify(dict(_js8_status))

@app.route('/api/messages')
def api_messages():
    try:
        limit = min(int(request.args.get('limit', 100)), MAX_MESSAGES)
    except (ValueError, TypeError):
        limit = 100
    ftype   = request.args.get('type')
    station = request.args.get('station')
    with _lock:
        msgs = list(_messages)
    if ftype:
        msgs = [m for m in msgs if m['type'] == ftype]
    if station:
        s = station.upper()
        msgs = [m for m in msgs if m['from'] == s or m['to'] == s]
    return jsonify(msgs[-limit:])

@app.route('/api/stations')
def api_stations():
    with _lock:
        out = [
            {'callsign': k, **v}
            for k, v in sorted(_stations.items(), key=lambda x: -(x[1]['last_heard'] or 0))
        ]
    return jsonify(out)

@app.route('/api/clear', methods=['POST'])
def api_clear():
    with _lock:
        _messages.clear()
        _stations.clear()
    _broadcast('clear', {})
    return jsonify({'ok': True})

@app.route('/api/tune', methods=['POST'])
def api_tune():
    data = request.get_json(silent=True) or {}
    freq = data.get('freq')
    if not freq:
        return jsonify({'ok': False, 'error': 'missing freq'}), 400
    _send_cmd({'type': 'RIG.SET_FREQ', 'value': '', 'params': {'DIAL': int(freq), 'FREQ': int(freq)}})
    return jsonify({'ok': True})

@app.route('/api/bands')
def api_bands():
    return jsonify(BANDS)

@app.route('/api/system/restart', methods=['POST'])
def api_restart():
    def _do():
        time.sleep(0.5)
        subprocess.Popen(['systemctl', '--user', 'restart', 'js8-app'])
    threading.Thread(target=_do, daemon=True).start()
    return jsonify({'ok': True})

@app.route('/api/system/stop', methods=['POST'])
def api_stop():
    def _do():
        time.sleep(0.5)
        subprocess.Popen(['systemctl', '--user', 'stop', 'js8-app'])
    threading.Thread(target=_do, daemon=True).start()
    return jsonify({'ok': True})

@app.route('/stream')
def stream():
    q = queue.Queue(maxsize=100)
    with _sse_lock:
        _sse_clients.append(q)

    def generate():
        with _lock:
            status = dict(_js8_status)
            msgs   = list(_messages[-50:])
            stns   = {k: dict(v) for k, v in _stations.items()}
        yield f"event: init\ndata: {json.dumps({'status': status, 'messages': msgs, 'stations': stns})}\n\n"
        while True:
            try:
                payload = q.get(timeout=25)
                yield payload
            except queue.Empty:
                yield ': keepalive\n\n'

    return Response(
        generate(),
        mimetype='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=PORT, debug=False, threaded=True)
