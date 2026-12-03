"""Tests for novalink.panels() (Report a problem reads every panel of a NovaLCT-protocol processor, read-only) through
the helper's real HTTP route /api/hw/panels, and its REPORT.md section, against a stand-in processor that answers the TG
protocol: sender 1, port 1 = three cards (the second with calibration off and gamma 2.2, the third refuses the 256-byte
0x02000000 read with status 4 -> the 48-byte fallback), port 2 = two cards with a dead primary port, read through backup
port 4 (the second one counts bit errors).
    python -I -X utf8 tools/test_lct_panels.py   (exit 0 = all passed)
Nothing here reaches a real processor: the stand-in listens on 127.0.0.1."""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import urllib.request

TMP = tempfile.mkdtemp(prefix='opennova_lct_panels_test_')
for k, v in {'OPENNOVA_DIAG': 'diag', 'OPENNOVA_VERSION_FILE': 'version.json', 'OPENNOVA_ALPHA_SETTINGS': 'alpha-settings.json',
             'OPENNOVA_REPORT_DIR': 'reports', 'OPENNOVA_HELPER_LOGS': 'logs'}.items():
    os.environ[k] = os.path.join(TMP, v)
os.environ.pop('OPENNOVA_ALPHA', None)
with open(os.environ['OPENNOVA_VERSION_FILE'], 'w', encoding='utf-8') as f:   # a dev build: the route isn't in the alpha's READ set yet
    json.dump({'name': 'Open Nova', 'version': '9.9.9-dev', 'build': 'test', 'channel': 'dev', 'readOnly': False}, f)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import alpha      # noqa: E402
import novalink   # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


# ------------------------------------------------------------------ the stand-in's cards
REC709 = bytes.fromhex('026C330703A90301074B')


def card(gamma=28, cal=0x01, ber=False, temp=36.5, no256=False):
    b = bytearray(256)
    b[0], b[1], b[2], b[3], b[4], b[5] = gamma, 0xFF, 0xFE, 0xB3, 0x42, 0xFE           # gamma x10, brightness 100 %, 3200 K
    b[0x15], b[0x16] = 4, 2                                                             # 4 x 2 modules
    struct.pack_into('<HH', b, 0x17, 128, 256); b[0x25] = 16; b[0x51] = cal
    b2 = bytearray(256); b2[0x30:0x3A] = REC709; b2[0x9C] = 5; b2[0xD5] = 0x55; b2[0xF9] = 0x51; b2[0xFA] = 128
    ncp = bytearray(320); ncp[0] = 0x5A
    ncp[192:192 + 7] = b'CAB-500'; ncp[234:234 + 5] = b'A8s-N'; ncp[288:288 + 7] = b'ICN2153'; ncp[0x110:0x120] = bytes(range(16))
    fw = bytearray(256); fw[4:8] = bytes([4, 7, 6, 0x98])
    cap = bytearray(64); cap[2] = 0x80 | (0x02 if ber else 0)
    st = bytes([0x80, int(temp * 2), 0x80 | 45, 0x80 | 50])
    return {'blk': bytes(b), 'no256': no256, 0x02000100: bytes(b2), 0x00000000: b'\x28\x45', 0x06000200: bytes(ncp),
            0x08000000: bytes(fw), 0x09000000: bytes(fw), 0x02000220: bytes(cap), 0x0A000000: st, 0x0200014A: b'\x05\x07\x00'}


# (sender, port, card index) -> card; port 1 (index 1) answers nothing: its cards are on backup port 4 (index 3)
CARDS = {(0, 0, 0): card(), (0, 0, 1): card(gamma=22, cal=0x00, temp=41.0), (0, 0, 2): card(no256=True, temp=38.0),
         (0, 3, 0): card(temp=35.0), (0, 3, 1): card(ber=True, temp=35.5)}
PAIRS = [{'ps': 0, 'pp': 1, 'bs': 0, 'bp': 3}]
seen = []


def reply(req, data=b'', status=0):
    h = bytearray(req[:18]); h[0], h[1], h[2] = 0xAA, 0x55, status
    struct.pack_into('<H', h, 16, len(data)); b = bytes(h) + data
    return b + struct.pack('<H', (0x5555 + sum(b[2:])) & 0xFFFF)


def answer(req):
    dst, dev, port = req[5], req[6], req[7]
    cardn, op, _r2, addr, ln = struct.unpack_from('<HBBIH', req, 8)
    seen.append((op, dev, dst, port, cardn, addr, ln))
    if op != 0: return reply(req)                       # (a write: the test fails on it below)
    c = CARDS.get((dst, port, cardn)) if dev == 1 else None
    if c is None: return reply(req, status=1)           # nobody at that place: the sending card's ack 1
    if addr == 0x02000000:
        if c['no256'] and ln > 0x30: return reply(req, status=4)
        return reply(req, c['blk'][:ln])
    if addr == 0x02000051: return reply(req, c['blk'][0x51:0x52])
    if addr in c and ln <= len(c[addr]): return reply(req, c[addr][:ln])
    return reply(req, status=4)


def fake(srv):
    def one(s):
        buf = b''
        while True:
            try: d = s.recv(4096)
            except OSError: break
            if not d: break
            buf += d
            while len(buf) >= 20:
                n = struct.unpack_from('<H', buf, 16)[0] if buf[10] == 1 else 0
                if len(buf) < 20 + n: break
                req, buf = buf[:20 + n], buf[20 + n:]
                s.sendall(answer(req))
        s.close()
    while True:
        s, _ = srv.accept(); threading.Thread(target=one, args=(s,), daemon=True).start()


ps = socket.socket(); ps.bind(('127.0.0.1', 0)); ps.listen(4); PPORT = ps.getsockname()[1]
threading.Thread(target=fake, args=(ps,), daemon=True).start()
hs = ThreadingHTTPServer(('127.0.0.1', 0), novalink.Handler); HPORT = hs.server_address[1]
threading.Thread(target=hs.serve_forever, daemon=True).start()


def post(path, body):
    rq = urllib.request.Request('http://127.0.0.1:%d%s' % (HPORT, path), data=json.dumps(body).encode(), method='POST', headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(rq, timeout=60) as x: return json.loads(x.read())
    except urllib.error.HTTPError as e: return json.loads(e.read())


# the chains the app sends (drv-lct.js readPanels: hw.live of this session's detect, as identify)
chains = [{'dst': 0, 'ports': {'0': 3, '1': 2}}]
r = post('/api/hw/panels', {'host': '127.0.0.1', 'port': PPORT, 'chains': chains, 'pairs': PAIRS})
P = r.get('panels') or []
ok(r.get('ok') and [(p['port'], p['index']) for p in P] == [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)],
   'every panel read, in chain order: %s' % [(p.get('port'), p.get('index')) for p in P])
ok([p['cabinetId'] for p in P] == ['S1-P1-#1', 'S1-P1-#2', 'S1-P1-#3', 'S1-P2-#1', 'S1-P2-#2'], 'cabinet ids S<sender>-P<port>-#<index>')

# read-only: only reads, never a forbidden address
ok(seen and all(op == 0 for op, *_ in seen), 'read-only: only reads (op 0) reached the stand-in (%d frames)' % len(seen))
FORBIDDEN = {0x01000000, 0x16000000, 0x0100009D, 0x01000074, 0x01000006, 0x01000007, 0x01000076, 0x010000A5}
ok(not FORBIDDEN & {a for *_, a, _ in seen}, 'no detect / SortCommand, cabinet info, flash check, reload, clear, 0x010000A5')
ALLOWED = {(0x02000000, 256), (0x02000100, 256), (0x00000000, 2), (0x06000200, 320), (0x08000000, 256), (0x09000000, 256),
           (0x02000220, 64), (0x0A000000, 4), (0x0200014A, 3), (0x14000420, 8), (0x02000000, 0x30), (0x02000051, 1)}
odd = sorted({(hex(a), n) for *_, a, n in seen} - {(hex(a), n) for a, n in ALLOWED})
ok(not odd and all(dev == 1 for _, dev, *_ in seen), 'only the listed card reads, all to receiving cards: %s' % (odd or 'ok'))

# values
p1, p2, p3, p4, p5 = P
s1, s2 = p1['settings'], p2['settings']
ok(s1['correctionSwitch'] is True and s1['lct.calibration'] == 'chroma' and s1['correctionEffectSwitch.chromaSwitchEnable'] is True
   and s1['correctionEffectSwitch.brightnessCorrectionSwitchEnable'] is False, 'calibration on (0x02000051 = 01: chroma, as cal_state reads it)')
ok(s2['correctionSwitch'] is False and s2['lct.calibration'] == 'off' and s2['gamma.r'] == 2.2, 'card 2: calibration off, gamma 2.2')
ok(s1['gamma.r'] == 2.8 and s1['brightness'] == 1.0 and s1['lct.rgb'] == [0xFE, 0xB3, 0x42] and s1['lct.grey'] == 16 and s1['lct.size'] == '128x256',
   'gamma, brightness 0-1, R/G/B, grey depth, size from 0x02000000')
import re  # noqa: E402
with open(os.path.join(HERE, '..', 'app', 'js', 'drv-lct.js'), encoding='utf-8') as f: m = re.search(r'\bCT: (\[\[[\d,\[\] ]+\]\])', f.read())
JS_CT = json.loads(m.group(1)) if m else []
ok(len(JS_CT) == 83 and [list(x) for x in novalink.LCT_CT] == JS_CT, 'the colour temperature table is the same as drv-lct.js DRV_LCT.CT (83 rows)')
ok(JS_CT[(3200 - 1700) // 100] == [0xFE, 0xB3, 0x42] and s1['colorTemperature'] == 3200 and novalink.lct_color_temp([255, 255, 255]) == 6500
   and novalink.lct_color_temp([254, 90, 1]) == 1700 and novalink.lct_color_temp([170, 174, 254]) == 9900 and novalink.lct_color_temp([1, 2, 3]) is None,
   'colour temperature as the app shows it: FE B3 42 = 3200 K (JS row), 255/255/255 = 6500 K, not a table row = None')
ok(s1['lct.gamut'] == 'rec709' and s1['lct.bitDepth'] == '18bit+' and s1['lct.lowLatency'] is True and s1['thermaCalAmount.enable'] is True
   and s1['thermaCalAmount.value'] == 50, 'gamut (NovaLCT PAL bytes), 18-bit+, low latency, thermal on 50 % from 0x02000100')
ok(p1['card'] == 'A8s-N' and p1['fpga'] == '4.7.6.98' and p1['mcu'] == '4.7.6.98' and p1['modules'] == 8 and p1['serial'] is None and p1['flashOk'] is None
   and s1['lct.cabinet'] == 'CAB-500' and s1['lct.ic'] == 'ICN2153' and s1['lct.ncpFileId'] == bytes(range(16)).hex(),
   'card name, firmware, modules = cols x rows, NCP cabinet / IC / file ID')
ok(s1['temp'] == 36.5 and s1['voltage'] == 5.0 and s1['lct.humidity'] == 45 and 'bitErrors' not in s1 and s1['lct.moduleFlash'] is True,
   'temperature / voltage / humidity; no bit-error read without the capability')
ok(p3['settings']['correctionSwitch'] is True and p3['settings']['gamma.r'] == 2.8 and p3['modules'] == 8
   and 'error' in r['raw']['S1-P1-#3']['0x02000000/256'] and '0x02000000/48' in r['raw']['S1-P1-#3'] and '0x02000051/1' in r['raw']['S1-P1-#3'],
   'status 4 on the 256 B read: 48 B + 0x02000051 instead, the error kept in raw')
ok(p4['side'] == 'backup' and p5['side'] == 'backup' and p4['settings']['gamma.r'] == 2.8 and p4['card'] == 'A8s-N',
   'dead primary port: read through its backup port')
ok(p5['settings']['bitErrors'] == 7 and any(a == 0x0200014A and port == 3 for _, _, _, port, _, a, _ in seen), 'BER card: its bit errors read (05 07 00 = 7)')
ok(not any(port == 1 and a != 0x02000000 for _, _, _, port, _, a, _ in seen), 'the dead primary port is asked only once per card, then the backup')

d = r['differ']
ok(sorted(d) == ['correctionEffectSwitch.chromaSwitchEnable', 'correctionSwitch', 'gamma.r', 'lct.calibration'] and d['correctionSwitch'] == [True, False, True, True, True]
   and d['gamma.r'] == [2.8, 2.2, 2.8, 2.8, 2.8], 'differ: exactly the changed settings (not temperature, humidity or bit errors): %s' % sorted(d))
ok(isinstance(r.get('ms'), int) and r['screen'] == {} and len(r['raw']) == 5, 'timing, screen, raw per card')

# a card that answers on neither side: listed dark, its other reads not sent
n0 = len(seen)
r2 = post('/api/hw/panels', {'host': '127.0.0.1', 'port': PPORT, 'chains': [{'dst': 0, 'ports': {'2': 1}}], 'pairs': []})
ok(r2.get('ok') and r2['panels'][0]['settings'] == {'lct.dark': True} and len(seen) - n0 == 1, 'a dark card: one read, listed dark')

# REPORT.md: the section, what differs first, calibration off in bold for card 2
hh = {'info': {'version': '0.0.0-test', 'build': 'test', 'alpha': True, 'channel': 'alpha', 'reportContact': ''}, 'readOnly': True, 'when': 'now',
      'tester': {}, 'firstContacts': [], 'line': 'Open Nova test', 'platform': 'test', 'python': '3', 'recorder': 'off', 'writes': [],
      'status': {'counts': {}, 'links': {}}, 'helperErrors': [], 'timeline': [], 'files': []}
dev = {'name': 'VX4S-N', 'modelName': 'VX4S-N', 'link': {'kind': 'lct', 'host': 'device-A', 'port': 5200}, 'panels': {'panels': P, 'differ': d}}
md = alpha.report_md({'summary': {'app': {}, 'devices': [dev]}}, hh)
sec = md.split('## Panels on VX4S-N')[1] if '## Panels on VX4S-N' in md else ''
ok(sec and '**Differs between panels:**' in sec and 'correctionSwitch: True / False / True / True / True' in sec and 'gamma.r: 2.8 / 2.2 / 2.8 / 2.8 / 2.8' in sec,
   'REPORT.md: "Panels on VX4S-N", what differs on top')
rows = [ln for ln in sec.splitlines() if ln.startswith('| ') and ln[2].isdigit()]
ok(len(rows) == 5 and '| **off** | **off** |' in rows[1] and '| on | on |' in rows[0] and '| A8s-N |' in rows[1] and '| 2.2 |' in rows[1],
   'a row per panel, calibration off in bold: %s' % (rows[1:2] or rows))
ok('Colour temp' in sec and all('| 3200 |' in x for x in rows), 'REPORT.md: the colour temperature column (3200 K on every panel)')
ok('/api/hw/panels' in alpha.READ, 'allowed in the read-only alpha (a read)')
hs.shutdown()

print('\n%s' % ('All passed' if not fails else '%d FAILED' % len(fails)))
sys.exit(1 if fails else 0)
