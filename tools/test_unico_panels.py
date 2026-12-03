"""Tests for unicolink.panels() (Report a problem reads every panel of a Unico processor, read-only) against a stand-in
that replays NovaStar's VX2000 Pro simulator as Unico saw it (tools/FakeUServer/personas/vx2000pro/snapshot.json, 640
cards), with one card changed so there is something to find.   python -I -X utf8 tools/test_unico_panels.py
Nothing here reaches a real processor: the stand-in listens on 127.0.0.1."""
import copy
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ['OPENNOVA_DIAG'] = os.path.join(tempfile.mkdtemp(prefix='opennova_upanels_test_'), 'diag')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import alpha       # noqa: E402
import unicolink   # noqa: E402

fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


SNAP = json.load(open(os.path.join(HERE, 'FakeUServer', 'personas', 'vx2000pro', 'snapshot.json'), encoding='utf-8'))
GETS = {}
for path, g in SNAP['gets'].items():
    b = SNAP['blobs'].get(g.get('blob')) if isinstance(g, dict) else None
    if b and 'body' in b: GETS[path] = b['body']
info = json.loads(GETS['/unico/v1/cabinet/info-v2'])
cards = info['data']
odd = cards[5]   # the "new receiving card": calibration on, its own thermal amount
odd['cabinetCorrectionParam']['correctionSwitch'] = 1 - int(odd['cabinetCorrectionParam'].get('correctionSwitch') or 0)
odd['cabinetDisplayParam']['colorTemperature'] = 5000
GETS['/unico/v1/cabinet/info-v2'] = json.dumps(info)
rk = [k for k in GETS if 'cabinet-runtime-info' in k][0]   # the snapshot's monitor answer is empty: two cards' readings, as seen live (s6_online)
rt = json.loads(GETS[rk])
rt['data'][0]['monitorInfos'] = [{'cabinetId': cards[i]['cabinetID'], 'temperature': {'value': 40 + i, 'status': 0}, 'voltage': {'value': 4.9, 'status': 0},
                                  'errorBit': [{'value': i}], 'backupStatus': {'mode': 0, 'status': 0}} for i in (0, 1)]
GETS[rk] = json.dumps(rt)
seen = []


class U(BaseHTTPRequestHandler):
    def _send(self, body):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b))); self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        seen.append(('GET', self.path))
        if 'cabinet-runtime-info' in self.path: return self._send(GETS[rk])   # the snapshot's screen guid and its monitor query were saved apart
        self._send(GETS.get(self.path) or GETS.get(self.path.split('?')[0]) or json.dumps({'code': 0, 'message': 'ok', 'data': None}))

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0); self.rfile.read(n); seen.append(('POST', self.path))
        self._send(json.dumps({'code': 0, 'message': 'ok', 'data': {'token': 'fake-token'}}))

    def do_PUT(self):
        n = int(self.headers.get('Content-Length') or 0); self.rfile.read(n); seen.append(('PUT', self.path))
        self._send(json.dumps({'code': 0, 'message': 'ok', 'data': None}))

    def log_message(self, *a): pass


srv = ThreadingHTTPServer(('127.0.0.1', 0), U); threading.Thread(target=srv.serve_forever, daemon=True).start()
r = unicolink.handle('/api/unico/panels', {'host': '127.0.0.1', 'port': srv.server_address[1]}, print)
P = r.get('panels') or []
writes = [x for x in seen if x[0] != 'GET' and 'auth/login' not in x[1]]
ok(r.get('ok') and len(P) == len(cards), 'every card read: %d of %d' % (len(P), len(cards)))
ok(not writes and not any('cabinet/refresh' in p for _, p in seen), 'read-only: only GETs (and the login), never a rescan: %s' % writes[:3])
s0 = P[0]['settings']
ok(0 < s0.get('brightness', 0) <= 1 and 1 < s0.get('gamma', 0) < 4 and 'correctionSwitch' in s0 and 'colorTemperature' in s0 and 'control.lowDelayEnable' in s0,
   'each panel: every correction / display / control setting, brightness 0-1 and gamma as numbers (%s, %s)' % (s0.get('brightness'), s0.get('gamma')))
ok(P[0]['fpga'] and P[0]['mcu'] and P[0]['modules'] and P[0]['flashOk'] is None, 'card firmware and modules; module flash not read (a POST on Unico)')
d = r['differ']
ok(set(d) == {'correctionSwitch', 'colorTemperature'} and sum(1 for v in d['colorTemperature'] if v == 5000) == 1,
   'what differs, and only that (readings like temperature never count): %s' % sorted(d))
runtime = [p for p in P if 'temp' in p['settings']]
ok(len(runtime) == 2 and runtime[1]['settings']['temp'] == 41 and runtime[1]['settings']['voltage'] == 4.9 and runtime[1]['settings']['bitErrors'] == 1 and runtime[0]['settings']['side'] == 'primary',
   'temperature / voltage / bit errors / side per card from the runtime monitor (%d cards)' % len(runtime))
ok(all(P[i]['port'] is not None for i in range(len(P))) and P == sorted(P, key=lambda p: (p['port'], p['index'])), 'in port / cable order')
ok('/api/unico/panels' in alpha.READ, 'allowed in the read-only alpha (a read)')
hh = {'info': {'version': '0.0.0-test', 'build': 'test', 'alpha': True, 'channel': 'alpha', 'reportContact': ''}, 'readOnly': True, 'when': 'now',
      'tester': {}, 'firstContacts': [], 'line': 'Open Nova test', 'platform': 'test', 'python': '3', 'recorder': 'off', 'writes': [],
      'status': {'counts': {}, 'links': {}}, 'helperErrors': [], 'timeline': [], 'files': []}
md = alpha.report_md({'summary': {'app': {}, 'devices': [{'name': 'VX2000 Pro', 'link': {'kind': 'unico', 'host': 'device-A', 'port': 8088},
                                                          'panels': {'panels': P, 'differ': d}}]}}, hh)
ok('## Panels on VX2000 Pro' in md and 'colorTemperature:' in md.split('## Panels on VX2000 Pro')[1][:400], 'REPORT.md: the section, what differs on top')
srv.shutdown()
print('\n%s' % ('All passed' if not fails else '%d FAILED' % len(fails)))
sys.exit(1 if fails else 0)
