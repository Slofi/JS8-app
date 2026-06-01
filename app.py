"""
JS8-app — JS8Call monitoring frontend.
Receives WSJT-X UDP protocol datagrams from JS8Call (port 2237).
Port: 5500
"""

import json
import os
import queue
import re
import socket
import struct
import subprocess
import threading
import time

from flask import Flask, Response, jsonify, render_template, request

app = Flask(__name__)

JS8CALL_UDP_PORT = int(os.environ.get('JS8CALL_PORT', 2237))
PORT = int(os.environ.get('JS8_APP_PORT', 5500))

# ── WSJT-X UDP protocol parser ───────────────────────────────────────────────

MAGIC = 0xADBCCBDA
MSG_STATUS = 1
MSG_DECODE = 2

def _ru32(d, o): return struct.unpack_from('>I', d, o)[0], o + 4
def _ri32(d, o): return struct.unpack_from('>i', d, o)[0], o + 4
def _ru64(d, o): return struct.unpack_from('>Q', d, o)[0], o + 8
def _rf32(d, o): return struct.unpack_from('>f', d, o)[0], o + 4
def _rbool(d, o): return bool(d[o]), o + 1

def _rba(d, o):
    """QByteArray: uint32 length + UTF-8 bytes. 0xFFFFFFFF = null/empty."""
    length, o = _ru32(d, o)
    if length == 0xFFFFFFFF:
        return '', o
    s = d[o:o+length].decode('utf-8', errors='replace')
    return s, o + length

def _rqtime(d, o):
    """QTime: uint32 ms since midnight → HHMMSS string."""
    ms, o = _ru32(d, o)
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    return f"{h:02d}{m:02d}{s:02d}", o

def _parse_udp(data):
    try:
        o = 0
        magic, o   = _ru32(data, o)
        if magic != MAGIC:
            return None
        _schema, o = _ru32(data, o)
        msg_type, o = _ru32(data, o)
        station_id, o = _rba(data, o)

        if msg_type == MSG_DECODE:
            _is_new, o  = _rbool(data, o)
            time_s, o   = _rqtime(data, o)
            snr, o      = _ri32(data, o)
            _dt, o      = _rf32(data, o)
            delta_f, o  = _ru32(data, o)
            mode, o     = _rba(data, o)
            message, o  = _rba(data, o)
            low_conf, o = _rbool(data, o)
            off_air, o  = _rbool(data, o)
            return {'raw': 'decode', 'id': station_id, 'time': time_s,
                    'snr': snr, 'delta_f': delta_f, 'mode': mode,
                    'message': message, 'off_air': off_air}

        elif msg_type == MSG_STATUS:
            dial_freq, o = _ru64(data, o)
            mode, o      = _rba(data, o)
            return {'raw': 'status', 'id': station_id,
                    'dial_freq': dial_freq, 'mode': mode}

    except Exception:
        return None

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

# ── UDP listener ─────────────────────────────────────────────────────────────

_last_rx = 0  # timestamp of last received packet

def _listener():
    global _last_rx
    while True:
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.settimeout(10)
            sock.bind(('0.0.0.0', JS8CALL_UDP_PORT))

            while True:
                try:
                    data, _ = sock.recvfrom(65536)
                except socket.timeout:
                    # Mark disconnected if nothing heard for 15s
                    if _last_rx and time.time() - _last_rx > 15:
                        with _lock:
                            if _js8_status['connected']:
                                _js8_status['connected'] = False
                        _broadcast('status', dict(_js8_status))
                    continue

                _last_rx = time.time()
                pkt = _parse_udp(data)
                if not pkt:
                    continue

                was_connected = _js8_status['connected']
                if not was_connected:
                    with _lock:
                        _js8_status['connected'] = True
                    _broadcast('status', dict(_js8_status))

                ts = int(time.time())

                if pkt['raw'] == 'decode' and not pkt.get('off_air'):
                    from_call, to_call, text = _parse_js8(pkt['message'])
                    msg = {
                        'ts':      ts,
                        'type':    'RX.DIRECTED' if (to_call and not to_call.startswith('@')) else 'RX.ACTIVITY',
                        'from':    from_call,
                        'to':      to_call,
                        'text':    text,
                        'raw':     pkt['message'],
                        'snr':     pkt['snr'],
                        'freq':    pkt.get('delta_f'),
                        'grid':    '',
                        'directed': bool(to_call and not to_call.startswith('@')),
                    }
                    with _lock:
                        _messages.append(msg)
                        if len(_messages) > MAX_MESSAGES:
                            del _messages[:-MAX_MESSAGES]
                        if from_call:
                            _stations[from_call] = {
                                'last_heard': ts,
                                'snr':  pkt['snr'],
                                'freq': pkt.get('delta_f'),
                                'grid': '',
                            }
                    _broadcast('message', msg)

                elif pkt['raw'] == 'status':
                    dial = pkt.get('dial_freq')
                    with _lock:
                        _js8_status['dial_freq'] = dial
                        _js8_status['band'] = _freq_to_band(dial)
                        _js8_status['mode'] = pkt.get('mode')
                    _broadcast('status', dict(_js8_status))

        except Exception:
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
