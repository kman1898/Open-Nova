"""Tests for coexlink.panels() (Report a problem reads every panel of a COEX processor, read-only) and its REPORT.md
section, against a stand-in MX40 Pro answering the way a real one did for VMP (tester's capture, 2026-12-03: three
XA10-N cards, the new one with calibration off, effect mode 4, thermal amount 68).
    python -I -X utf8 tools/test_coex_panels.py   (exit 0 = all passed)
Nothing here reaches a real processor: the stand-in listens on 127.0.0.1."""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp(prefix='opennova_panels_test_')
os.environ['OPENNOVA_DIAG'] = os.path.join(TMP, 'diag')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import alpha      # noqa: E402
import coexlink   # noqa: E402

fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


IDS = [4075378637275136, 4075378637275137, 4075378637275138]


def dp(cid, on, mode, therm, peak):
    return {'cabinetID': cid, 'eighteenbitenable': True, 'xbitEnable': True, 'effectMode': mode, 'brightness': 1, 'colorTemperature': 6500,
            'gamma': {'r': 2.8, 'g': 2.8, 'b': 2.8}, 'rgbBrightness': {'r': 4095, 'g': 4095, 'b': 4095}, 'correctionSwitch': on,
            'correctionEffectSwitch': {'chromaSwitchEnable': on, 'multilayerSwitchEnable': False, 'lowGraySwitchEnable': False,
                                       'brightnessCorrectionSwitchEnable': False, 'adaptiveSwitchEnable': False},
            'thermaCalAmount': {'value': therm}, 'hdrEOTFInfo': {'peakLuminance': peak}, 'testPattern': 1, 'displayMode': 0}


ANSWERS = {
    'device/hw': {'modelID': 5141, 'name': 'MX40 Pro'},
    'device/outputcard/info': [],
    'screen': {'screens': []},
    'device/cabinet/displayparams': [dp(IDS[0], True, 6, 0, 0), dp(IDS[1], False, 4, 68, 1000), dp(IDS[2], True, 6, 0, 0)],
    'device/cabinet/baseinfo': [{'id': i, 'rvCardName': 'XA10-N', 'serialNo': 'SN-TEST-%d' % n, 'userVer': '1.3.0.9', 'mcuVer': '1.3.0.9'} for n, i in enumerate(IDS)],
    'device/cabinet/rx': [{'name': 'XA10-N', 'prgVer': '1.3.0.9', 'mcuVer': '1.3.0.9', 'cabinetID': i, 'portIndex': 1, 'cardIndex': n + 1} for n, i in enumerate(IDS)],
    'device/correctionop/cabinets/flashlinkstate': [{'rvcardId': i, 'flashCheckResults': [{'checkCode': 0}] * 8} for i in IDS],
    'device/correctionop/screens/0/characteristic': {'characteristic': 3},
    'device/correctionop/screens/0/imagequality/info': {'grayScale': True, 'xbit': {'enable': True, 'mode': 0}},
    'screen/displayparams': {'list': [{'screenId': '{x}', 'brightness': 1, 'colorTemperature': 6394, 'gamma': 2.8}]},
}
seen = []


class MX(BaseHTTPRequestHandler):
    def _any(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        path = self.path.split('/api/v1/', 1)[1].split('?')[0]
        seen.append((self.command, path, body))
        if path == 'device/cabinet/flags':   # an older firmware without this read: the others still come
            out = {'code': 5, 'message': 'not supported', 'data': None}
        else: out = {'code': 0, 'message': 'Success', 'data': ANSWERS.get(path)}
        b = json.dumps(out).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b))); self.end_headers()
        self.wfile.write(b)
    do_GET = do_PUT = do_POST = do_DELETE = _any

    def log_message(self, *a): pass


srv = ThreadingHTTPServer(('127.0.0.1', 0), MX); threading.Thread(target=srv.serve_forever, daemon=True).start()
r = coexlink.handle('/api/coex/panels', {'host': '127.0.0.1', 'port': srv.server_address[1]}, print)

ok(r.get('ok') and len(r['panels']) == 3 and [p['index'] for p in r['panels']] == [1, 2, 3], 'every panel read, in chain order: %s' % [p.get('index') for p in r.get('panels', [])])
ok(all(m == 'GET' for m, _, _ in seen), 'read-only: only GETs reached the processor (%s)' % sorted({m for m, _, _ in seen}))
cab = [b for m, p, b in seen if p == 'device/cabinet/displayparams'][0]
ok(cab['type'] == 1 and cab['portList'][0]['outputCardID'] == 8 and len(cab['portList'][0]['outputIDs']) == 20, 'asked the way VMP asks: type 1 + every port of the card')
fl = [b for m, p, b in seen if p.endswith('flashlinkstate')][0]
ok(fl == {'cids': IDS}, 'module flash check for every panel found')
p2 = r['panels'][1]
ok(p2['settings']['correctionSwitch'] is False and p2['settings']['thermaCalAmount.value'] == 68 and p2['serial'] == 'SN-TEST-1' and p2['fpga'] == '1.3.0.9' and p2['flashOk'] is True,
   'each panel: its settings (flattened), card, serial, firmware, module flash')
d = r['differ']
ok(d.get('correctionSwitch') == [True, False, True] and d.get('effectMode') == [6, 4, 6] and d.get('thermaCalAmount.value') == [0, 68, 0]
   and 'gamma.r' not in d and 'brightness' not in d, 'what differs between panels, and only that: %s' % sorted(d))
ok('error' in r['raw']['flags'] and all(p['modules'] is None for p in r['panels']), 'a read the firmware refuses is noted; the rest still read')
ok(r['screen']['characteristic'] == {'characteristic': 3} and r['raw']['displayparams'][1]['cabinetID'] == IDS[1], 'the screen-level reads and every raw answer kept too')
ok('/api/coex/panels' in alpha.READ, 'allowed in the read-only alpha (a read)')

# REPORT.md: the section, what differs first, a row per panel
hh = {'info': {'version': '0.0.0-test', 'build': 'test', 'alpha': True, 'channel': 'alpha', 'reportContact': ''}, 'readOnly': True, 'when': 'now',
      'tester': {}, 'firstContacts': [], 'line': 'Open Nova test', 'platform': 'test', 'python': '3', 'recorder': 'off', 'writes': [],
      'status': {'counts': {}, 'links': {}}, 'helperErrors': [], 'timeline': [], 'files': []}
dev = {'name': 'MX40 Pro', 'modelName': 'MX40 Pro', 'link': {'kind': 'coex', 'host': 'device-A', 'port': 8001}, 'panels': {'panels': r['panels'], 'differ': r['differ']}}
md = alpha.report_md({'summary': {'app': {}, 'devices': [dev]}}, hh)
sec = md.split('## Panels on MX40 Pro')[1] if '## Panels on MX40 Pro' in md else ''
ok(sec and '**Differs between panels:**' in sec and 'correctionSwitch: True / False / True' in sec and 'thermaCalAmount.value: 0 / 68 / 0' in sec,
   'REPORT.md: "Panels on MX40 Pro", what differs on top')
rows = [ln for ln in sec.splitlines() if ln.startswith('| ') and ln[2].isdigit()]
ok(len(rows) == 3 and '| **off** | **off** | 4 |' in rows[1] and '| 68 | 1000 |' in rows[1] and '| on | on | 6 |' in rows[0], 'a row per panel, calibration off in bold: %s' % rows[1:2])
same = alpha.report_md({'summary': {'app': {}, 'devices': [dict(dev, panels={'panels': r['panels'][:1], 'differ': {}})]}}, hh)
ok('All 1 panels have the same settings.' in same, 'nothing differs: said so')
err = alpha.report_md({'summary': {'app': {}, 'devices': [dict(dev, panels={'error': 'timed out'})]}}, hh)
ok('Not read: timed out' in err, 'not read: says why')
srv.shutdown()

print('\n%s' % ('All passed' if not fails else '%d FAILED' % len(fails)))
sys.exit(1 if fails else 0)
