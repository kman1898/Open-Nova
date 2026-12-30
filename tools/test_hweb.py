"""Tests for hweb.py (the H series' web API: DES login form, saved logins on this computer only, chassis / output cards) and
novalink's MultiLink (one H chassis over several output-slot links), against stand-ins only (fake_hweb.py, small TG
servers on 127.0.0.1): nothing goes to real hardware.   python -I tools/test_hweb.py   (exit 0 = all passed)
"""
import glob
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import urllib.request

CFG = tempfile.mkdtemp(prefix='opennova_cfg_test_')
DIAG = tempfile.mkdtemp(prefix='opennova_diag_test_')
os.environ['OPENNOVA_CONFIG_DIR'] = CFG
os.environ['OPENNOVA_DIAG'] = DIAG
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hweb        # noqa: E402
import fake_hweb   # noqa: E402
import novalink    # noqa: E402
import wirelog     # noqa: E402

PW = 'pw-' + os.urandom(4).hex()   # a test password made up here
fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


# ---------------------------------------------------------------- DES / the web page's form
ok(hweb.des_block(bytes.fromhex('0123456789ABCDEF'), hweb._subkeys(bytes.fromhex('133457799BBCDFF1'))).hex().upper() == '85E813540F0AB405',
   'DES: the classic test vector')
ok(hweb.web_cipher('admin') == 'OlEjflmqZcU=', 'web form of "admin" is what the H web page sent')
ok(len(hweb.web_cipher('12345678')) == 24, 'PKCS7: a full block of padding after 8 bytes')

# ---------------------------------------------------------------- against the fake H
fake = fake_hweb.FakeH(model=29963, cards=[(1, 0x7B48)], password=PW)
srv = fake_hweb.serve(fake)
hweb.PORT = srv.server_address[1]
H = '127.0.0.1'
r = hweb.info(H)
ok(r == {'ok': False, 'login': False, 'error': r.get('error')} and fake.logins == 0, 'no saved login: nothing is sent, login:false')
r = hweb.login(H, 'admin', 'wrong')
ok(not r['ok'] and r['error'] == 'wrong password' and not hweb.has_login(H), 'wrong password: refused, not saved')
r = hweb.login(H, 'nobody', PW)
ok(not r['ok'] and 'user' in r['error'], 'unknown user: refused')
r = hweb.login(H, 'admin', PW)
ok(r['ok'] and r['modelId'] == 29963 and r['ledCards'] == [{'slot': 1, 'modelId': 0x7B48, 'dynSubpixel': 0}], 'login: saved, chassis model and LED cards read (%s)' % r.get('ledCards'))
ok(any(o['category'] == 7 for o in r['outputs']), 'the HDMI output card is listed but not counted as an LED card')
store = os.path.join(CFG, 'h-logins.json'); txt = open(store, encoding='utf-8').read()
ok(os.path.exists(store) and PW not in txt and hweb.web_cipher(PW) in txt, 'saved in the config dir in the web form only, not as typed')
if os.name == 'posix': ok(oct(os.stat(store).st_mode & 0o777) == '0o600', 'store is 0600')
n = fake.logins; r = hweb.info(H)
ok(r['ok'] and fake.logins == n, 'info reuses the session token')
fake.tokens.clear(); r = hweb.info(H)
ok(r['ok'] and fake.logins == n + 1, 'a refused token logs in again once')
# a call that fails for another reason: no login for it; "failed" (1, also what a refused token gives): one login, then none for a while
def polls(k, f=None):
    a = fake.posts.count('/api/user/login')
    rs = [(f or hweb.brightness)(H) for _ in range(k)]
    return rs, fake.posts.count('/api/user/login') - a
fake.fail['/api/screen/readList'] = 82; rs, n = polls(6)
ok(n == 0 and all(not x['ok'] and '82' in x['error'] for x in rs), 'a call answered with status 82, polled 6 times: no login (%d)' % n)
fake.fail['/api/screen/readList'] = 1; rs, n = polls(12)
ok(n == 1 and not any(x['ok'] for x in rs), 'a call that always fails with status 1, polled 12 times: one login (%d)' % n)
rs, n = polls(3, hweb.info); ok(n == 0 and all(x['ok'] for x in rs), '... the other calls go on with the session')
fake.fail.clear(); rs, n = polls(1); ok(n == 0 and rs[0]['ok'], '... and it is read again once the H answers it')
fake.tokens.clear(); rs, n = polls(1); ok(n == 1 and rs[0]['ok'], 'a token that ran out later: one login again (%d)' % n)
# the password changed on the H: the saved login is tried once, not at every poll (the H locks users out)
fake.tokens.clear(); old = fake.cred; NEW = PW + 'n'; fake.cred = (old[0], hweb.web_cipher(NEW)); rs, n = polls(12); r2, n2 = polls(12, hweb.info)
ok(n == 1 and n2 == 0 and all(not x['ok'] and x['login'] and x['refused'] and x['error'] == 'wrong password' for x in rs + r2), 'the saved login refused: tried once in 24 polls, each one says why (%d + %d)' % (n, n2))
ok(NEW not in repr((hweb._REFUSED, hweb._NOHELP)) and PW not in repr(hweb._REFUSED) and hweb.web_cipher(PW) not in repr(hweb._REFUSED), 'what is remembered of it holds no password')
r = hweb.login(H, 'admin', 'wrong'); rs, n = polls(3); ok(not r['ok'] and n == 0, 'a new login that is refused too: the saved one stays refused')
r = hweb.login(H, 'admin', NEW); rs, n = polls(3); ok(r['ok'] and n == 0 and all(x['ok'] for x in rs), 'a new login: read again at once')
fake.tokens.clear(); fake.cred = old; polls(1); r = hweb.login(H, 'admin', PW); ok(r['ok'] and hweb.brightness(H)['ok'], 'refused once more, then logged in: works')
# refused for a passing reason (still starting, too many sessions): tried again after REFUSED_S
fake.tokens.clear(); fake.login_status = 82; rs, n = polls(5); keep, hweb.REFUSED_S = hweb.REFUSED_S, 0.0
hweb._REFUSED[H] = (0, hweb._REFUSED[H][1]); fake.login_status = 0; rs2, n2 = polls(1); hweb.REFUSED_S = keep
ok(n == 1 and n2 == 1 and rs2[0]['ok'], 'a login refused for a passing reason: once a minute, not at every poll (%d, %d)' % (n, n2))
fake.tokens.clear(); ts = [threading.Thread(target=hweb.brightness, args=(H,)) for _ in range(4)]; n = fake.logins
for t in ts: t.start()
for t in ts: t.join()
ok(fake.logins == n + 1, 'four calls at once with a token that ran out: one login (%d)' % (fake.logins - n))
# something that isn't a web server at that address: an error in the answer, never an exception
bs = socket.socket(); bs.bind(('127.0.0.1', 0)); bs.listen(8)
def babble():
    while True:
        try: c, _ = bs.accept()
        except OSError: return
        try: c.recv(4096); c.sendall(b'SSH-2.0-something\r\n\r\n'); c.close()
        except OSError: pass
threading.Thread(target=babble, daemon=True).start()
hweb.PORT = bs.getsockname()[1]
try: rs = [hweb.info(H), hweb.brightness(H), hweb.pages(H), hweb.login(H, 'admin', PW)]; err = None
except Exception as e: rs, err = [], e  # noqa: BLE001
hweb.PORT = srv.server_address[1]; bs.close()
ok(err is None and all(not x['ok'] and x['error'] for x in rs), 'not a web server there: said by info, brightness, pages and login (%s)' % (err or rs[0]['error']))
ok(hweb.info(H)['ok'], '... the saved login is still there')
ok(hweb.forget(H) and not hweb.has_login(H) and hweb.info(H)['login'] is False, 'forget removes it')
try: hweb._host_ok('usb:0483:5720@1-1'); ok(False, 'a USB location is not an H address')
except hweb.HWebError: ok(True, 'a USB location is not an H address')
os.environ['OPENNOVA_CONFIG_DIR'] = os.path.join(hweb.NOVA, 'app', 'data')
try: hweb.config_dir(); ok(False, 'a store inside the Open Nova folder is refused')
except hweb.HWebError: ok(True, 'a store inside the Open Nova folder (synced) is refused')
os.environ['OPENNOVA_CONFIG_DIR'] = CFG

# ---------------------------------------------------------------- the web page's own files (pages): GET only, the same H only
import hashlib      # noqa: E402
fake.gets.clear(); fake.posts.clear(); n0 = fake.logins
r = hweb.pages(H)
ok(r['ok'] and r['complete'] and r['dir'].count('/') == 3 and '/vendor/web/H5_2.2.0.1' in r['dir'], 'pages: saved under <day>/vendor/web/<model>_<version> (%s)' % r.get('dir', r))
WD = os.path.join(DIAG, *r['dir'].split('/')); ix = json.load(open(os.path.join(WD, 'index.json'), encoding='utf-8')); urls = {f['url'] for f in ix['files']}
ok(urls == set(fake_hweb.PAGE), 'every script, style, source map, lazily loaded part and JSON, and nothing else (%d)' % len(urls))
ok(not fake.posts and fake.logins == n0, 'only GET: no call, no login')
ok(not [g for g in fake.gets if 'api' in g or 'etc' in g or 'elsewhere' in g or 'favicon' in g or 'Reset' in g or '?' in g] and len(fake.gets) == len(set(fake.gets)),
   'nothing under /api, no other host, no link, no path upwards, each address once (%s)' % fake.gets)
ok({m['url'] for m in ix['missing']} >= {'/js/chunk-gone.01010101.js'} and all(m['why'] == 'the H has no such file' for m in ix['missing']), 'a part the H answers with the page itself is listed as missing, not saved')
ok(all(open(os.path.join(WD, *f['file'].split('/')), 'rb').read() == fake_hweb.PAGE[f['url']][1].encode() and f['size'] == len(fake_hweb.PAGE[f['url']][1].encode())
       and f['sha256'] == hashlib.sha256(fake_hweb.PAGE[f['url']][1].encode()).hexdigest() for f in ix['files']), 'saved byte for byte (a compressed one unpacked), with size and sha256')
ok(r['files'] == len(urls) and r['bytes'] == sum(f['size'] for f in ix['files']) and r['endpoints'] == len(ix['endpoints']), 'the counts in the answer')
ok({'/api/screen/writeHdr', '/api/main/initStatus', '/api/ndi/list', '/api/layer/addLayer'} <= set(ix['endpoints']) and '/Edit' in ix['routes'] and any('8080' in w for w in ix['ws']), 'the calls, sockets and pages its scripts name')
ok('cookie-secret' not in json.dumps(ix), 'no cookie in index.json')
r2 = hweb.pages(H); ok(r2['ok'] and r2['dir'] == r['dir'], 'the same files again: the same folder')
fake.page['/lang/en.json'] = ('application/json', '{"save":"Store"}')
r2 = hweb.pages(H); ok(r2['ok'] and r2['dir'] == r['dir'] + '_2', 'other files under the same version: a folder of their own')
hweb._ABOUT.clear(); r2 = hweb.pages(H); ok(r2['ok'] and r2['dir'].endswith('/127.0.0.1_95aa0011') and r2['version'] == '', 'model and version not known: named after the address and the app file')
fake.page['/'] = ('302', 'https://127.0.0.1/'); r2 = hweb.pages(H); ok(not r2['ok'] and 'https' in r2['error'], 'an H that only serves https says so (%s)' % r2.get('error'))
fake.page['/'] = fake_hweb.PAGE['/']; fake.gets.clear()
keep = hweb._yielded; hweb._yielded = lambda h: 'NovaLCT is connected to %s' % h
r2 = hweb.pages(H); ok(not r2['ok'] and r2['busy'] and not fake.gets, 'a NovaStar program holds the H: nothing is asked')
hweb._yielded = lambda h: 'NovaLCT is connected' if len(fake.gets) >= 3 else ''
r2 = hweb.pages(H); ok(r2.get('busy') and len(fake.gets) == 3, 'one that connects meanwhile: stopped at once, nothing half saved')
hweb._yielded = keep
keep, hweb.PAGE_FILES = hweb.PAGE_FILES, 4; r2 = hweb.pages(H); hweb.PAGE_FILES = keep
ok(r2['ok'] and r2['files'] <= 4 and not r2['complete'] and 'limit' in r2['note'], 'a limit stops it and is said')
ok(hweb.page_path('/js/a.js?x=1', '/', H) == '/js/a.js' and all(hweb.page_path(x, '/', H) is None for x in (
    '/api/a.js', '/open/api/b.js', '/Settings/Reset', 'http://10.20.30.99/a.js', 'https://127.0.0.1/a.js', '//10.20.30.99/a.js', '/a/%2e%2e/api/x.js', 'data:text/javascript,1', '/x.exe')), 'page_path: page files of this H only')

# ---------------------------------------------------------------- MultiLink: one H over several links
def tg_server(model, seen):
    s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(4)
    def run():
        while True:
            try: c, _ = s.accept()
            except OSError: return
            buf = b''
            while True:
                try: d = c.recv(65536)
                except OSError: break
                if not d: break
                buf += d
                while len(buf) >= 20:
                    n = struct.unpack_from('<H', buf, 16)[0]; op = buf[10]; ln = 20 + (n if op == 1 else 0)
                    if len(buf) < ln: break
                    req, buf = buf[:ln], buf[ln:]
                    dst, addr = req[5], struct.unpack_from('<I', req, 12)[0]
                    seen.append((dst, op, addr))
                    st, data = 0, b''
                    if op == 0: st, data = (0, struct.pack('<H', model)[:n]) if dst == 0 and addr == 2 else (2, b'')
                    elif dst not in (0, 255): st = 2
                    h = bytearray(req[:18]); h[0], h[1], h[2] = 0xAA, 0x55, st
                    struct.pack_into('<H', h, 16, len(data)); b = bytes(h) + data
                    c.sendall(b + struct.pack('<H', (0x5555 + sum(b[2:])) & 0xFFFF))
            c.close()
    threading.Thread(target=run, daemon=True).start()
    return s


sa, sb = [], []
A, B = tg_server(0x7B46, sa), tg_server(0x7B48, sb)
spec = '%d+%d' % (A.getsockname()[1], B.getsockname()[1])
link = novalink.open_link('127.0.0.1', spec, timeout=1.0)
try:
    ok(novalink.senders_on(link) == [0x7B46, 0x7B48], 'MultiLink: sending cards numbered across the links in port order')
    sa.clear(); sb.clear()
    link.write(0, 1, 0, 0, 0x02000074, b'\x78')
    ok(sb == [(0, 1, 0x02000074)] and not sa, 'a write to sending card 1 goes to the second link as its card 0')
    sa.clear(); sb.clear()
    link.write(1, 255, 255, 65535, 0x02000100, b'\xFF')
    ok(sa == [(255, 1, 0x02000100)] and sb == [(255, 1, 0x02000100)], 'dst 255 (all sending cards) goes to every link')
    try: link.read(0, 2, 0, 0, 2, 2); ok(False, 'a card past the last link fails')
    except novalink.LinkError: ok(True, 'a card past the last link fails (LinkError)')
finally: link.close()
l2 = novalink.open_link('127.0.0.1', '%d*2+%d' % (A.getsockname()[1], B.getsockname()[1]), timeout=1.0)
try:
    sb.clear(); l2.write(0, 2, 0, 0, 0x02000074, b'\x00')
    ok(sb == [(0, 1, 0x02000074)], '"5201*2+5202": card 2 is the second link\'s card 0')
finally: l2.close()
t = novalink.open_link('127.0.0.1', A.getsockname()[1], wait=0.3); t.close()
ok(True, 'MultiLink released its links (the target opens again)')

# ---------------------------------------------------------------- the helper's routes; nothing of the login is recorded
ok(novalink._brief({'host': H, 'username': 'admin', 'password': PW})['req'] == {'host': H, 'username': '<hidden>', 'password': '<hidden>'},
   'the recorder\'s op line hides user and password')
hs = novalink.ThreadingHTTPServer(('127.0.0.1', 0), novalink.Handler); threading.Thread(target=hs.serve_forever, daemon=True).start()
def post(path, body):
    rq = urllib.request.Request('http://127.0.0.1:%d%s' % (hs.server_address[1], path), data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(rq, timeout=10) as x: return json.loads(x.read())
r = post('/api/hw/hweb/login', {'host': H, 'username': 'admin', 'password': PW})
ok(r['ok'] and r['modelId'] == 29963, 'route /api/hw/hweb/login')
ok(post('/api/hw/hweb/info', {'host': H})['ok'], 'route /api/hw/hweb/info')
ok(post('/api/hw/hweb/info', {'host': 'usb:0483:5720@1-1'})['ok'] is False, 'route refuses a non-IP host')
r = post('/api/hw/info', {'host': '127.0.0.1', 'port': spec})
ok(r.get('senders') == [0x7B46, 0x7B48], 'route /api/hw/info over a multi-link port spec')
ok(post('/api/hw/hweb/forget', {'host': H})['removed'] is True, 'route /api/hw/hweb/forget')
hs.shutdown()
blob = ''
for f in glob.glob(os.path.join(DIAG, '**', '*'), recursive=True):
    if os.path.isfile(f):
        with open(f, 'rb') as fh: blob += fh.read().decode('utf-8', 'replace')
http = [json.loads(l) for l in blob.splitlines() if l.startswith('{') and '"http"' in l]
ok(len(http) >= 6, 'the H web calls are in the recorder (%d http records)' % len(http))
gets = [h for h in http if h.get('method') == 'GET']
ok(gets and all(h.get('sha256') or h.get('error') for h in gets) and 'cookie-secret' not in blob, 'the page files are in the recorder too, cookies masked (%d)' % len(gets))
ok(PW not in blob and hweb.web_cipher(PW) not in blob, 'the password (typed or web form) is nowhere in the recording')
ok(not any(t in blob for t in fake.tokens), 'no session token in the recording')
lg = [json.loads(h['req']['text']) for h in http if h['url'].endswith('/api/user/login')]
ok(lg and all(x['username'] == '<hidden>' and x['password'] == '<hidden>' and 'deviceId' in x for x in lg), 'login requests are recorded whole, user name and password masked')
ok(all(h.get('reqh', {}).get('token') in ('<hidden>', '') for h in http if h.get('method') != 'GET'), 'the token header is masked in every recorded call')

srv.shutdown(); A.close(); B.close()
print('\n%d failed' % len(fails) if fails else '\nAll passed')
sys.exit(1 if fails else 0)
