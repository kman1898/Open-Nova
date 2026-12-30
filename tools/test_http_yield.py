"""Tests for the HTTP links giving way to NovaStar's own programs: while a NovaStar program on this computer holds a TCP
connection to a processor (tools/netyield.py -> novalink.net_yield), Unico (unicolink), COEX (coexlink) and the H web API
send that processor nothing and answer {ok: false, busy: true, error: why}; once it lets go they work again. The H web
page (hweb) is another service (HTTP, port 80) that NovaLCT doesn't use: it keeps working while NovaLCT holds the H
(user, 2026-12-18), unless a hold comes from a source in hweb.WEB_HOLDS.
Also: Unico keeps its login token per processor (one login, again only when the processor refuses the token).
    python -I -X utf8 tools/test_http_yield.py   (exit 0 = all passed)
Nothing here reaches a real processor: the stand-ins listen on 127.0.0.1."""
import json
import os
import re
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp(prefix='opennova_http_yield_test_')
os.environ['OPENNOVA_DIAG'] = os.path.join(TMP, 'diag')
os.environ['OPENNOVA_CONFIG_DIR'] = os.path.join(TMP, 'cfg')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import coexlink    # noqa: E402
import fake_hweb   # noqa: E402
import hweb        # noqa: E402
import unicolink   # noqa: E402
import vendortap   # noqa: E402

nl = vendortap._links()   # the helper's own novalink (here: the imported one, there is no __main__ copy)
HOST = '127.0.0.1'
WHY = 'NovaLCT is connected to %s' % HOST
fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


def hold(why=WHY): nl.net_yield(HOST, why, source='test')
def free(): nl.net_yield(HOST, None, source='test')
def busy(r, why=WHY): return isinstance(r, dict) and r.get('ok') is False and r.get('busy') is True and r.get('error') == why
def quiet(*a): pass


def routes(mod, prefix):
    """Every route a family's handle() answers (read from its source, so a route added later is covered too)."""
    src = open(os.path.join(HERE, mod + '.py'), encoding='utf-8').read()
    return sorted(set(re.findall(r"path == '(%s[a-z-]+)'" % re.escape(prefix), src)) - {prefix + 'discover'})


class Stand(BaseHTTPRequestHandler):
    """A small stand-in: ANSWERS[path] -> data in the {code, message, data} envelope; every request counted in SEEN."""
    def _any(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n: self.rfile.read(n)
        srv = self.server; srv.seen.append((self.command, self.path))
        if srv.yield_at and len(srv.seen) == srv.yield_at: hold()   # a NovaStar program connects meanwhile
        code, out = srv.answer(self)
        b = json.dumps(out).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b))); self.end_headers()
        self.wfile.write(b)
    do_GET = do_PUT = do_POST = do_DELETE = _any

    def log_message(self, *a): pass


def serve(answer):
    s = ThreadingHTTPServer((HOST, 0), Stand); s.seen = []; s.yield_at = 0; s.answer = answer
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


# ---------------------------------------------------------------- Unico (VX Pro): REST with a login token
U = {'/unico/v1/node/detail': {'modelId': 1, 'sn': 'TEST1', 'general': {'name': 'VX test'}, 'version': '1', 'status': 0, 'mode': {'workMode': 0}},
     '/unico/v1/node/ethernet': {'ethernet': {'infos': [{'mac': '00:11:22:33:44:55', 'ip': '10.20.30.40'}]}},
     '/unico/v1/screen/list-detail': {'list': [{'screenId': 1, 'guid': 'g1', 'general': {'name': 'S1'}, 'screenIdObj': {'type': 0}}]},
     '/unico/v1/screen/canvas-all': {'canvasList': []}, '/unico/v1/node/sender-netport': {'list': []},
     '/unico/v1/screen/topology': {'list': [{'screenId': 1, 'canvasInfoList': []}]},
     '/unico/v1/monitor/cabinet-runtime-info': [], '/unico/v1/monitor/device-runtime-info': [{}], '/unico/v1/monitor/alarm-info': []}
UT = {'token': 'tok-1', 'logins': 0, 'refuse': 'code'}   # refuse a stale token by a code (+ message) or by HTTP 401


def u_answer(h):
    p = h.path.split('?')[0]
    if p == '/unico/v1/system/auth/login':
        UT['logins'] += 1
        return 200, {'code': 0, 'message': 'ok', 'data': {'token': UT['token']}}
    if h.headers.get('Authorization') != UT['token']:
        if UT['refuse'] == 'http': return 401, {'code': 1, 'message': 'unauthorized'}
        if UT['refuse'] == 'code401': return 200, {'code': 401, 'message': 'please log in', 'data': None}
        return 200, {'code': 10001, 'message': 'token is not correct', 'data': None}
    return 200, {'code': 0, 'message': 'ok', 'data': U.get(p) if h.command == 'GET' else None}


us = serve(u_answer)
UB = {'host': HOST, 'port': us.server_address[1]}
UR = routes('unicolink', '/api/unico/')
ok(len(UR) >= 25 and '/api/unico/health' in UR and '/api/unico/send' in UR and '/api/unico/restart' in UR, 'Unico: the routes found in handle(): %d' % len(UR))

hold()
got = {r: unicolink.handle(r, dict(UB), quiet) for r in UR}
ok(all(busy(x) for x in got.values()), 'Unico, held: every route answers busy with the reason (%s)' % [r for r, x in got.items() if not busy(x)][:4])
ok(us.seen == [], 'Unico, held: the stand-in got no request at all (%s)' % us.seen[:3])
try:
    nl.calib_rest({'kind': 'unico', 'host': HOST, 'port': UB['port'], 'op': 'read'}, quiet); ok(False, 'Unico Correction read, held: refused')
except Exception as e:   # noqa: BLE001
    ok(isinstance(e, nl.LinkBusy) and isinstance(e, unicolink.UnicoError) and str(e) == WHY and us.seen == [],
       'Unico Correction read (calib_rest), held: refused as the helper\'s LinkBusy (answered busy, no traceback), nothing sent')
free()

r = unicolink.handle('/api/unico/info', dict(UB), quiet)
ok(r.get('ok') and r['info']['sn'] == 'TEST1', 'Unico, let go: info works again')
r = unicolink.handle('/api/unico/health', dict(UB), quiet)
ok(r.get('ok') and 'health' in r, 'Unico, let go: health works again')
r = nl.calib_rest({'kind': 'unico', 'host': HOST, 'port': UB['port'], 'op': 'read'}, quiet)
ok(r.get('ok') and r.get('cabinets') == [], 'Unico, let go: the Correction read works again')
ok(UT['logins'] == 1, 'Unico: one login for all those requests (the token is kept per processor): %d' % UT['logins'])

UT['token'] = 'tok-2'; n = len(us.seen)   # the processor rebooted: the old token is refused
r = unicolink.handle('/api/unico/info', dict(UB), quiet)
ok(r.get('ok') and UT['logins'] == 2, 'Unico: a refused token ("token is not correct") logs in again once and the call goes on')
UT['token'] = 'tok-3'; UT['refuse'] = 'http'
r = unicolink.handle('/api/unico/info', dict(UB), quiet)
ok(r.get('ok') and UT['logins'] == 3, 'Unico: an HTTP 401 also logs in again once')
UT['token'] = 'tok-4'; UT['refuse'] = 'code401'
r = unicolink.handle('/api/unico/info', dict(UB), quiet)
ok(r.get('ok') and UT['logins'] == 4, 'Unico: code 401 in the answer ("please log in", no word of a token) logs in again once too (%s)' % (r.get('error') or UT['logins']))
UT['refuse'] = 'code'
# the processor gone (a reboot, a cable): its token isn't used again
uk = unicolink.Unico(HOST, UB['port']); uk.login()
had, real = unicolink._TOKENS.get(uk.key), unicolink._open
def gone(*a, **k): raise ConnectionRefusedError('refused')
unicolink._open = gone
try: uk.get('node/detail?nodeId=1'); ok(False, 'the processor gone: the read fails')
except unicolink.UnicoError: ok(had and uk.key not in unicolink._TOKENS, 'Unico: no connection: the kept token is dropped')
finally: unicolink._open = real
r = unicolink.handle('/api/unico/info', dict(UB), quiet)
ok(r.get('ok') and UT['logins'] == 5, 'Unico: back again: one login, the read works')

us.seen[:] = []; us.yield_at = 3          # a NovaStar program connects while a health read is running
r = unicolink.handle('/api/unico/health', dict(UB), quiet)
ok(busy(r) and len(us.seen) == 3, 'Unico: a read running when the program connects stops at its next request (%d sent)' % len(us.seen))
free(); us.seen[:] = []; us.yield_at = 2  # ... but an Open Nova write already running isn't cut (as novalink's Send / Save)
r = unicolink.handle('/api/unico/save', dict(UB), quiet)
ok(r.get('ok') and ('PUT', '/unico/v1/cabinet/solid') in us.seen, 'Unico: a Save already running finishes (%s)' % r)
free(); us.yield_at = 0

# ---------------------------------------------------------------- COEX (MX): REST, no login
C = {'device/hw': {'name': 'MX40 Pro', 'modelID': 1, 'sn': 'MX1', 'mac': '00:11:22:33:44:66'}, 'device/outputcard/info': [],
     'screen': {'screens': []}, 'device/input/inputcard/info': [], 'device/hw/lock': {}}


def c_answer(h):
    return 200, {'code': 0, 'message': 'Success', 'data': C.get(h.path.split('/api/v1/', 1)[1].split('?')[0])}


cs = serve(c_answer)
CB = {'host': HOST, 'port': cs.server_address[1]}
CR = routes('coexlink', '/api/coex/')
ok(len(CR) >= 25 and '/api/coex/health' in CR and '/api/coex/send' in CR and '/api/coex/cabinet-restart' in CR, 'COEX: the routes found in handle(): %d' % len(CR))
hold()
got = {r: coexlink.handle(r, dict(CB), quiet) for r in CR}
ok(all(busy(x) for x in got.values()), 'COEX, held: every route answers busy with the reason (%s)' % [r for r, x in got.items() if not busy(x)][:4])
ok(cs.seen == [], 'COEX, held: the stand-in got no request at all (%s)' % cs.seen[:3])
try:
    nl.calib_rest({'kind': 'coex', 'host': HOST, 'port': CB['port'], 'op': 'read'}, quiet); ok(False, 'COEX Correction read, held: refused')
except Exception as e:   # noqa: BLE001
    ok(isinstance(e, nl.LinkBusy) and isinstance(e, coexlink.CoexError) and cs.seen == [], 'COEX Correction read (calib_rest), held: refused as LinkBusy, nothing sent')
free()
r = coexlink.handle('/api/coex/info', dict(CB), quiet)
ok(r.get('ok') and r['info']['sn'] == 'MX1' and cs.seen, 'COEX, let go: info works again')
cs.seen[:] = []; cs.yield_at = 2
r = coexlink.handle('/api/coex/info', dict(CB), quiet)
ok(busy(r) and len(cs.seen) == 2, 'COEX: a read running when the program connects stops (its swallowed parts too): %d sent' % len(cs.seen))
free(); cs.yield_at = 0

# ---------------------------------------------------------------- H series web API
PW = 'pw-' + os.urandom(4).hex()   # a test password made up here
fake = fake_hweb.FakeH(model=29963, cards=[(1, 0x7B48)], password=PW)
hseen = []
_answer = fake.answer
fake.answer = lambda path, body, token: hseen.append(path) or _answer(path, body, token)
hs = fake_hweb.serve(fake)
hweb.PORT = hs.server_address[1]
hold()   # NovaLCT holds the H (its own connection, TCP 5200+): the web page is another service and stays usable
r = hweb.login(HOST, 'admin', PW)
ok(r.get('ok') and r['modelId'] == 29963 and hweb.has_login(HOST) and hseen, 'H web page while NovaLCT holds the H: the login works')
n = len(hseen)
r = hweb.info(HOST)
ok(r.get('ok') and len(hseen) > n, 'H web page while NovaLCT holds the H: info works')
fake.brightness[0] = 72
r = hweb.brightness(HOST)
ok(r.get('ok') and [(x['id'], x['name'], x['brightness']) for x in r['screens']] == [(0, 'Main Wall Secret Show', 72), (3, 'Side', 40)],
   'H web page while NovaLCT holds the H: each screen\'s brightness, as the H has it (%s)' % r.get('screens'))
ok(hweb.brightness('10.20.30.99').get('login') is False, 'no login saved for that H: nothing sent, login false')
# a hold from a web-page source (hweb.WEB_HOLDS) still stops it, nothing sent
hweb.WEB_HOLDS = ('test',)   # this test's hold() source
n = len(hseen)
r = hweb.info(HOST)
ok(busy(r) and r.get('login') is True and len(hseen) == n, 'H, held by a WEB_HOLDS source: info answers busy, nothing sent')
try: hweb._call(HOST, '/api/main/initStatus', {'u': '', 'p': ''}); ok(False, 'H _call, held: refused')
except hweb.HWebBusy as e: ok(e.why == WHY and len(hseen) == n, 'H _call, held: HWebBusy with the reason, nothing sent')
hweb.WEB_HOLDS = ()
free()
r = hweb.info(HOST)
ok(r.get('ok') and len(hseen) > n, 'H, let go: info works again')

for s in (us, cs, hs): s.shutdown()
print('all passed' if not fails else '%d FAILED' % len(fails))
sys.exit(1 if fails else 0)
