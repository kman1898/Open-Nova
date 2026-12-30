"""hweb.py - the H series' own web API (HTTP port 80: what the H's web page uses; Unico shows that same page), read-only.
Open Nova uses it for what the TG link can't say (docs/OPEN_NOVA_DESIGN.md, online Add processor): which chassis this is and which
output cards sit in which slot. Stdlib only (Mac, Windows, Linux).

Protocol (the H web page's own traffic, seen on an H2 / H5 with V2.2.0.1, 2026-10-11; Unico 2.8 logs in to an H
with the same call and then shows the H's own page in a frame):
  POST /api/user/login {username, password, verifyId: '', verifyCode: '', deviceId: 0}: username and password each
       DES-ECB / PKCS7 with the web page's fixed key, base64 (checked: "admin" -> OlEjflmqZcU= as in the capture).
       Reply {status, msg, data: {token, userName, isAdmin …}}; status 0 = ok, 101 = no such user, 102 = wrong password.
  every other call: header "token: <data.token>", body {deviceId: 0}:
  POST /api/main/initStatus    -> data.mainModelId (29965 = 0x750D H2, 29963 = 0x750B H5), hwVersion, softwareVersion
  POST /api/output/readAllList -> data [{outputId, slotId, modelId, cardCategory (1 = LED, 7 = HDMI out), interfaceId,
       isSubcardSupportDynamicSubpixel, dynamicSubpixelMode, name}] (one entry per output connector)
Every call goes into the recorder (wirelog 'http'); the login request is recorded as "<login>" and tokens as "<token>".
pages(host) saves the web page's own files (HTML, scripts, styles, source maps; GET only, no login) under
diagnostics/<day>/vendor/web/, so tools/hwebmap.py can list the functions of exactly that firmware (docs/H_WEB_API.md).

Logins are kept on THIS computer only, never in a project and never under the Open Nova folder (it may be a synced
folder such as Nextcloud): <config dir>/h-logins.json, where the config dir is %APPDATA%\\OpenNova (Windows),
~/Library/Application Support/OpenNova (macOS), $XDG_CONFIG_HOME/opennova or ~/.config/opennova (Linux);
OPENNOVA_CONFIG_DIR overrides it (tests). The file holds, per H address, the user name and password in the web page's
own DES form — what the H asks for. The key is public (it's in the H's web page), so the file is as good as a saved
password: it is created 0600 on Mac / Linux and nothing of it is ever logged. A login is only ever sent to the address it
was saved for.

    python hweb.py info <host>          what the H reports (uses the saved login)
    python hweb.py forget <host>        remove the saved login for <host>
    python hweb.py pages <host>         save the web page's own files (GET only)
"""
import base64
import hashlib
import http.client
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

import wirelog

HERE = os.path.dirname(os.path.abspath(__file__))
NOVA = os.path.dirname(HERE)
WEB_KEY = b'mHAxsLYz'            # the H web page's DES key (the same in the web page and in Unico 2.8)
TIMEOUT = 3.0
PORT = int(os.environ.get('OPENNOVA_HWEB_PORT') or 80)   # 80 on every H; another only for a stand-in (tests)
_TOKENS, _LOCK = {}, threading.Lock()   # host -> token of the current web session (memory only)
_ABOUT = {}                             # host -> {modelId, softwareVersion} as last read (memory only)


class HWebError(Exception):
    pass


class HWebRefused(HWebError):
    """The H refused the saved login before: not tried again until the user logs in (or, for a passing reason, for a while)."""


class HWebBusy(HWebError):
    """A NovaStar program on this computer holds a connection to this H (tools/netyield.py): Open Nova sent it nothing."""
    busy = True

    def __init__(self, why):
        HWebError.__init__(self, why); self.why = why


WEB_HOLDS = ()   # NET_YIELD sources that keep the web page alone too: none (netyield / the relay are NovaLCT-protocol holds)


def _yielded(host):
    """Why Open Nova leaves this H's web page alone now ('' = it doesn't). The network yield (tools/netyield.py) is about
    NovaLCT's own connection (TCP 5200+): Open Nova keeps off that while NovaLCT has it. The web page is another service
    on the H (HTTP, port 80) that NovaLCT doesn't use, so it stays usable alongside NovaLCT (user, 2026-12-18: "We need to
    be able to connect to the web UI and LCT at the same time"). Only a hold from a source in WEB_HOLDS stops it.
    The helper's own novalink (it runs as __main__, vendortap._links()), never a second copy."""
    if not WEB_HOLDS: return ''
    try:
        import vendortap
        nl = vendortap._links()
        cur = nl.NET_YIELD.get(nl._host_of(str(host or '') + ':0')) or {}
        return next((w for s, w in cur.items() if s in WEB_HOLDS), '')
    except Exception: return ''   # noqa: BLE001 - no helper loaded: nothing is yielded


# ------------------------------------------------------------------ DES (FIPS 46-3), encryption only
_IP = [58, 50, 42, 34, 26, 18, 10, 2, 60, 52, 44, 36, 28, 20, 12, 4, 62, 54, 46, 38, 30, 22, 14, 6, 64, 56, 48, 40, 32, 24, 16, 8,
       57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3, 61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7]
_FP = [40, 8, 48, 16, 56, 24, 64, 32, 39, 7, 47, 15, 55, 23, 63, 31, 38, 6, 46, 14, 54, 22, 62, 30, 37, 5, 45, 13, 53, 21, 61, 29,
       36, 4, 44, 12, 52, 20, 60, 28, 35, 3, 43, 11, 51, 19, 59, 27, 34, 2, 42, 10, 50, 18, 58, 26, 33, 1, 41, 9, 49, 17, 57, 25]
_E = [32, 1, 2, 3, 4, 5, 4, 5, 6, 7, 8, 9, 8, 9, 10, 11, 12, 13, 12, 13, 14, 15, 16, 17, 16, 17, 18, 19, 20, 21, 20, 21, 22, 23, 24, 25,
      24, 25, 26, 27, 28, 29, 28, 29, 30, 31, 32, 1]
_P = [16, 7, 20, 21, 29, 12, 28, 17, 1, 15, 23, 26, 5, 18, 31, 10, 2, 8, 24, 14, 32, 27, 3, 9, 19, 13, 30, 6, 22, 11, 4, 25]
_PC1 = [57, 49, 41, 33, 25, 17, 9, 1, 58, 50, 42, 34, 26, 18, 10, 2, 59, 51, 43, 35, 27, 19, 11, 3, 60, 52, 44, 36,
        63, 55, 47, 39, 31, 23, 15, 7, 62, 54, 46, 38, 30, 22, 14, 6, 61, 53, 45, 37, 29, 21, 13, 5, 28, 20, 12, 4]
_PC2 = [14, 17, 11, 24, 1, 5, 3, 28, 15, 6, 21, 10, 23, 19, 12, 4, 26, 8, 16, 7, 27, 20, 13, 2,
        41, 52, 31, 37, 47, 55, 30, 40, 51, 45, 33, 48, 44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32]
_SH = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]
_S = [
    '14 4 13 1 2 15 11 8 3 10 6 12 5 9 0 7 0 15 7 4 14 2 13 1 10 6 12 11 9 5 3 8 4 1 14 8 13 6 2 11 15 12 9 7 3 10 5 0 15 12 8 2 4 9 1 7 5 11 3 14 10 0 6 13',
    '15 1 8 14 6 11 3 4 9 7 2 13 12 0 5 10 3 13 4 7 15 2 8 14 12 0 1 10 6 9 11 5 0 14 7 11 10 4 13 1 5 8 12 6 9 3 2 15 13 8 10 1 3 15 4 2 11 6 7 12 0 5 14 9',
    '10 0 9 14 6 3 15 5 1 13 12 7 11 4 2 8 13 7 0 9 3 4 6 10 2 8 5 14 12 11 15 1 13 6 4 9 8 15 3 0 11 1 2 12 5 10 14 7 1 10 13 0 6 9 8 7 4 15 14 3 11 5 2 12',
    '7 13 14 3 0 6 9 10 1 2 8 5 11 12 4 15 13 8 11 5 6 15 0 3 4 7 2 12 1 10 14 9 10 6 9 0 12 11 7 13 15 1 3 14 5 2 8 4 3 15 0 6 10 1 13 8 9 4 5 11 12 7 2 14',
    '2 12 4 1 7 10 11 6 8 5 3 15 13 0 14 9 14 11 2 12 4 7 13 1 5 0 15 10 3 9 8 6 4 2 1 11 10 13 7 8 15 9 12 5 6 3 0 14 11 8 12 7 1 14 2 13 6 15 0 9 10 4 5 3',
    '12 1 10 15 9 2 6 8 0 13 3 4 14 7 5 11 10 15 4 2 7 12 9 5 6 1 13 14 0 11 3 8 9 14 15 5 2 8 12 3 7 0 4 10 1 13 11 6 4 3 2 12 9 5 15 10 11 14 1 7 6 0 8 13',
    '4 11 2 14 15 0 8 13 3 12 9 7 5 10 6 1 13 0 11 7 4 9 1 10 14 3 5 12 2 15 8 6 1 4 11 13 12 3 7 14 10 15 6 8 0 5 9 2 6 11 13 8 1 4 10 7 9 5 0 15 14 2 3 12',
    '13 2 8 4 6 15 11 1 10 9 3 14 5 0 12 7 1 15 13 8 10 3 7 4 12 5 6 11 0 14 9 2 7 11 4 1 9 12 14 2 0 6 10 13 15 3 5 8 2 1 14 7 4 10 8 13 15 12 9 0 3 5 6 11']
_S = [[int(v) for v in s.split()] for s in _S]


def _perm(x, tab, n):
    out = 0
    for t in tab: out = (out << 1) | ((x >> (n - t)) & 1)
    return out


def _subkeys(key):
    k = _perm(int.from_bytes(key, 'big'), _PC1, 64); c, d = k >> 28, k & 0xFFFFFFF; out = []
    for s in _SH:
        c = ((c << s) | (c >> (28 - s))) & 0xFFFFFFF; d = ((d << s) | (d >> (28 - s))) & 0xFFFFFFF
        out.append(_perm((c << 28) | d, _PC2, 56))
    return out


def des_block(b, ks):
    x = _perm(int.from_bytes(b, 'big'), _IP, 64); l, r = x >> 32, x & 0xFFFFFFFF
    for k in ks:
        t = _perm(r, _E, 32) ^ k; f = 0
        for i in range(8):
            v = (t >> (42 - 6 * i)) & 63
            f = (f << 4) | _S[i][(((v & 32) >> 4) | (v & 1)) * 16 + ((v >> 1) & 15)]
        l, r = r, l ^ _perm(f, _P, 32)
    return _perm((r << 32) | l, _FP, 64).to_bytes(8, 'big')


def web_cipher(text, key=WEB_KEY):
    """The web page's form of a user name / password: DES-ECB, PKCS7, base64 (CryptoJS.DES.encrypt with a Utf8 key)."""
    data = text.encode('utf-8'); n = 8 - len(data) % 8; data += bytes([n]) * n; ks = _subkeys(key)
    return base64.b64encode(b''.join(des_block(data[i:i + 8], ks) for i in range(0, len(data), 8))).decode('ascii')


# ------------------------------------------------------------------ the saved logins (this computer only)
def config_dir():
    d = os.environ.get('OPENNOVA_CONFIG_DIR')
    if not d:
        if sys.platform == 'win32': d = os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'OpenNova')
        elif sys.platform == 'darwin': d = os.path.expanduser('~/Library/Application Support/OpenNova')
        else: d = os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config'), 'opennova')
    d = os.path.abspath(d)
    # never inside the Open Nova folder (a synced folder such as Nextcloud would carry the logins to other computers)
    if os.path.normcase(d + os.sep).startswith(os.path.normcase(NOVA + os.sep)):
        raise HWebError('the login store would be inside the Open Nova folder (%s) — set OPENNOVA_CONFIG_DIR elsewhere' % d)
    return d


def _store():
    return os.path.join(config_dir(), 'h-logins.json')


def _load():
    try:
        with open(_store(), encoding='utf-8') as f: j = json.load(f)
        return j if isinstance(j, dict) else {}
    except (OSError, ValueError): return {}


def _save(all_):
    p = _store(); os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f: json.dump(all_, f)
    os.replace(tmp, p)
    try: os.chmod(p, 0o600)
    except OSError: pass


def has_login(host): return str(host) in _load()


def forget(host):
    a = _load(); had = a.pop(str(host), None) is not None
    if had: _save(a)
    with _LOCK: _TOKENS.pop(str(host), None)
    _fresh_start(str(host))
    return had


# ------------------------------------------------------------------ the web API
def _host_ok(host):
    h = str(host or '')
    if not h or ':' in h or '/' in h or ' ' in h: raise HWebError('not an H address: %r' % h[:40])
    return h


_SECRET = re.compile(rb'("(?:token|accessToken|access_token|password|username)"\s*:\s*")[^"]*(")', re.I)


def _masked(raw):
    """The login's answer, whole, with its token (and any user name / password) masked: the only thing left out."""
    return _SECRET.sub(rb'\1<hidden>\2', raw or b'')


def _err_body(e):
    """An HTTP error's body (b'' when the connection broke while it came)."""
    try: return e.read(65536)
    except (OSError, http.client.HTTPException): return b''


NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # a processor on the show network: never through a (system) proxy


def _post(host, path, body, token=None, login=False):
    w = _yielded(host)                  # a NovaStar program holds this H (tools/netyield.py): nothing goes out
    if w: raise HWebBusy(w)
    url = 'http://%s%s/%s' % (host, '' if PORT == 80 else ':%d' % PORT, path.lstrip('/'))
    data = json.dumps(body, separators=(',', ':')).encode()
    r = urllib.request.Request(url, data=data, method='POST', headers={'Content-Type': 'application/json'})
    r.add_header('token', token or '')
    # the login's user name and password are never recorded (masked; the rest of the request is); the token header is masked too
    shown = json.dumps(dict(body, username='<hidden>', password='<hidden>'), separators=(',', ':')).encode() if login else data
    reqh = {'Content-Type': 'application/json', 'token': token or ''}
    t0 = time.time()
    try:
        with NOPROXY.open(r, timeout=TIMEOUT) as x: raw = x.read(); code = x.status; resph = dict(x.headers.items())
    except urllib.error.HTTPError as e:
        wirelog.http('POST', url, shown, e.code, _masked(_err_body(e)) if login else _err_body(e), (time.time() - t0) * 1000, 'HTTP %d' % e.code, reqh, dict(e.headers.items()) if e.headers else None)
        raise HWebError('%s: HTTP %d' % (path, e.code))
    except (OSError, ValueError, http.client.HTTPException) as e:   # also something that isn't a web server at that address
        wirelog.http('POST', url, shown, None, None, (time.time() - t0) * 1000, str(e), reqh)
        raise HWebError('%s: %s' % (path, getattr(e, 'reason', e)))
    try: j = json.loads(raw)
    except ValueError: j = None
    wirelog.http('POST', url, shown, code, _masked(raw) if login else raw, (time.time() - t0) * 1000, None, reqh, resph)
    if not isinstance(j, dict): raise HWebError('%s: the answer isn’t JSON' % path)
    return j


def _login(host, cred):
    j = _post(host, '/api/user/login', {'username': cred['u'], 'password': cred['p'], 'verifyId': '', 'verifyCode': '', 'deviceId': 0}, login=True)
    st = j.get('status')
    if st == 0 and isinstance(j.get('data'), dict) and j['data'].get('token'):
        with _LOCK: _TOKENS[host] = j['data']['token']
        return j['data']['token']
    e = HWebRefused({101: 'the H doesn’t know that user', 102: 'wrong password', 103: 'that user is switched off'}.get(st, 'login refused (status %s %s)' % (st, j.get('msg', ''))))
    e.final = st in (101, 102, 103)        # the login itself is wrong: the same one never works later
    raise e


# Open Nova asks the H every few seconds: a saved login that no longer works must not become a login attempt each time (the
# H can lock the user out, and its log fills up). In memory only, never the user name or password.
REFUSED_S = 60.0                # a login refused for another reason (still starting, too many sessions …): tried again after this
NOHELP_S = 600.0                # a call that still said "failed" right after a new login: no new login for it for this long
_REFUSED = {}                   # host -> (until, or None = until the user logs in; the text)
_NOHELP = {}                    # (host, path) -> when
_LOGINS = {}                    # host -> lock: one login at a time


def _fresh_start(host):
    """A new login (or none any more): what was remembered of the old one goes."""
    with _LOCK:
        _REFUSED.pop(host, None)
        for k in [k for k in _NOHELP if k[0] == host]: del _NOHELP[k]


def _relogin(host, cred, old):
    """Open Nova's own login with the saved user, unless the H refused it before. old = the token that didn't work: when
    another request has logged in meanwhile, that one's token is used."""
    with _LOCK: lk = _LOGINS.setdefault(host, threading.Lock())
    with lk:
        with _LOCK: tok, no = _TOKENS.get(host), _REFUSED.get(host)
        if tok and tok != old: return tok
        if no and (no[0] is None or time.time() < no[0]): raise HWebRefused(no[1])
        try: tok = _login(host, cred)
        except HWebRefused as e:
            with _LOCK: _REFUSED[host] = (None if e.final else time.time() + REFUSED_S, str(e))
            raise
        with _LOCK: _REFUSED.pop(host, None)
        return tok


def _call(host, path, cred):
    """One read with the session token. Status 1 = "failed", which is also what a refused token gives (docs/H_WEB_API.md):
    then a new login, once; when that doesn't help it wasn't the token, and this call asks for no login for a while. Any
    other status never logs in. Busy (HWebBusy) while a NovaStar program holds the H: no login, no read."""
    w = _yielded(host)
    if w: raise HWebBusy(w)
    with _LOCK: tok = _TOKENS.get(host)
    fresh = not tok
    if fresh: tok = _relogin(host, cred, None)
    j = _post(host, path, {'deviceId': 0}, tok)
    if j.get('status') == 1 and not fresh and time.time() - _NOHELP.get((host, path), 0) > NOHELP_S:
        tok = _relogin(host, cred, tok); fresh = True; j = _post(host, path, {'deviceId': 0}, tok)
    with _LOCK:
        if j.get('status') == 0: _NOHELP.pop((host, path), None)
        elif j.get('status') == 1 and fresh: _NOHELP[(host, path)] = time.time()
    if j.get('status') != 0: raise HWebError('%s: status %s %s' % (path, j.get('status'), j.get('msg', '')))
    return j.get('data')


def _read(host, cred):
    st = _call(host, '/api/main/initStatus', cred) or {}
    with _LOCK: _ABOUT[host] = {'modelId': st.get('mainModelId'), 'softwareVersion': st.get('softwareVersion')}
    outs = _call(host, '/api/output/readAllList', cred) or []
    outs = [{'outputId': o.get('outputId'), 'slot': o.get('slotId'), 'modelId': o.get('modelId'), 'category': o.get('cardCategory'),
             'interface': o.get('interfaceId'), 'name': o.get('name') or (o.get('general') or {}).get('name'),
             'dynSubpixel': o.get('isSubcardSupportDynamicSubpixel'), 'dynSubpixelMode': o.get('dynamicSubpixelMode')}
            for o in (outs if isinstance(outs, list) else []) if isinstance(o, dict)]
    led = {}   # LED output cards by slot (cardCategory 1), in slot order
    for o in outs:
        if o['category'] == 1 and o['slot'] is not None and o['slot'] not in led: led[o['slot']] = {'slot': o['slot'], 'modelId': o['modelId'], 'dynSubpixel': o['dynSubpixel']}
    return {'ok': True, 'login': True, 'modelId': st.get('mainModelId'), 'hwVersion': st.get('hwVersion'), 'softwareVersion': st.get('softwareVersion'),
            'ledCards': [led[k] for k in sorted(led)], 'outputs': outs}


def info(host):
    """What the H reports, with the saved login. {ok:false, login:false} when none is saved (nothing is sent then)."""
    host = _host_ok(host); cred = _load().get(host)
    if not cred: return {'ok': False, 'login': False, 'error': 'no H login saved for %s on this computer' % host}
    try: return _read(host, cred)
    except HWebBusy as e: return {'ok': False, 'login': True, 'busy': True, 'error': e.why}
    except HWebRefused as e: return {'ok': False, 'login': True, 'refused': True, 'error': str(e)}
    except HWebError as e:
        return {'ok': False, 'login': True, 'error': str(e)}


def brightness(host):
    """Each screen's brightness as the H itself has it, through its web page's own read (/api/screen/readList, seen on a
    real H2 2026-12-18: data = [{screenId, general {name}, brightness 0-100, screenBrightness, …}]). Read-only. Works while
    NovaLCT is connected (another service, _yielded). -> {ok, screens [{id, name, brightness}]} or {ok:false, login, error}"""
    host = _host_ok(host); cred = _load().get(host)
    if not cred: return {'ok': False, 'login': False, 'error': 'no H login saved for %s on this computer' % host}
    try: d = _call(host, '/api/screen/readList', cred)
    except HWebBusy as e: return {'ok': False, 'login': True, 'busy': True, 'error': e.why}
    except HWebRefused as e: return {'ok': False, 'login': True, 'refused': True, 'error': str(e)}
    except HWebError as e: return {'ok': False, 'login': True, 'error': str(e)}
    if isinstance(d, dict): d = d.get('screens') or []
    out = []
    for s in (d if isinstance(d, list) else []):
        if not isinstance(s, dict): continue
        b = s.get('brightness', s.get('screenBrightness'))
        out.append({'id': s.get('screenId'), 'name': (s.get('general') or {}).get('name') or s.get('name') or '',
                    'brightness': b if isinstance(b, (int, float)) else None})
    return {'ok': True, 'login': True, 'screens': out, 'at': time.time()}


def login(host, username, password):
    """Try the login on that H; saved (this computer only) when the H accepts it. -> info(host) or {ok:false, error}."""
    host = _host_ok(host)
    cred = {'u': web_cipher(str(username or 'admin')), 'p': web_cipher(str(password or ''))}
    w = _yielded(host)
    if w: return {'ok': False, 'login': False, 'busy': True, 'error': w}   # not tried, not saved, the session kept
    with _LOCK: _TOKENS.pop(host, None)
    try: _login(host, cred)
    except HWebBusy as e: return {'ok': False, 'login': False, 'busy': True, 'error': e.why}   # not tried, not saved
    except HWebError as e: return {'ok': False, 'login': False, 'error': str(e)}
    _fresh_start(host)
    a = _load(); a[host] = cred; _save(a)
    try: return _read(host, cred)
    except HWebBusy as e: return {'ok': False, 'login': True, 'busy': True, 'error': e.why}
    except HWebError as e: return {'ok': False, 'login': True, 'error': str(e)}


# ------------------------------------------------------------------ the web page's own files
PAGE_EXT = ('.html', '.htm', '.js', '.mjs', '.css', '.map', '.json', '.webmanifest')   # what is fetched: the page's code, nothing else
PAGE_TYPES = ('javascript', 'ecmascript', 'text/css', 'json', 'text/html', 'text/plain', 'octet-stream')
PAGE_FILES, PAGE_ONE, PAGE_ALL, PAGE_SECS = 500, 48 * 1024 * 1024, 160 * 1024 * 1024, 180.0
PAGE_TIMEOUT = 15.0                # a script of several MB on a busy H takes longer than a call


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None      # nothing is followed on its own: pages() decides


PAGE_OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
_RX_TAG = re.compile(r"""<(?:script|link|iframe)\b[^>]*?\b(?:src|href)\s*=\s*["']?([^"'\s>]+)""", re.I)
_RX_CSS = re.compile(r"""@import\s+(?:url\()?\s*["']?([^"')\s;]+)""", re.I)
_RX_MAP = re.compile(r"""[#@]\s*sourceMappingURL=([^\s*'"]+)""")
_RX_STR = re.compile(r"""["'`]([\w@~./\-]{1,200}\.(?:m?js|css|json|html?|map|webmanifest))["'`]""")
# webpack's list of lazily loaded parts: "js/" + ({names}[e] || e) + "." + {hashes}[e] + ".js"
_RX_CHUNK = re.compile(r"""["']([\w./\-]*)["']\s*\+\s*\(?\s*(?:\(?\s*(\{[^{}]*\})\s*\[\s*\w+\s*\]\s*\|\|\s*)?\w+\s*\)?\s*\+\s*["']([.\-_~])["']\s*\+\s*(\{[^{}]*\})\s*\[\s*\w+\s*\]\s*\+\s*["'](\.[\w.]+)["']""")
_RX_PAIR = re.compile(r"""["']?([\w\-~.]+)["']?\s*:\s*["']([\w\-~.]+)["']""")


def page_path(ref, base, host):
    """Where a reference in the page leads, as a path on the same H, or None: another host, anything under /api, an address
    with a question in it, or anything that isn't one of the page's own files (PAGE_EXT) is never asked for."""
    try: u = urllib.parse.urlsplit(urllib.parse.urljoin('http://%s%s' % (host, base), str(ref).strip()))
    except ValueError: return None
    if u.scheme != 'http' or u.hostname != host or u.port not in (None, 80, PORT) or u.username or '..' in str(ref): return None
    p = re.sub(r'/{2,}', '/', u.path or '/')
    if '%' in p or len(p) > 240 or not re.match(r'^/[\w@~./\-]*$', p): return None
    if re.search(r'(?:^|/)(?:open/)?api(?:/|$)', p, re.I): return None
    return p if p == '/' or p.lower().endswith(PAGE_EXT) else None


def page_refs(text, base, host, kind):
    """The page files a saved file names: tags (html), @import (css), the source map, and in scripts the quoted file names and
    webpack's list of lazily loaded parts."""
    refs = [m.group(1) for m in _RX_MAP.finditer(text)]
    if kind == 'html': refs += _RX_TAG.findall(text)
    if kind == 'css': refs += _RX_CSS.findall(text)
    out = [page_path(r, base, host) for r in refs]
    if kind in ('js', 'html'):
        for m in _RX_CHUNK.finditer(text):
            names = dict(_RX_PAIR.findall(m.group(2) or ''))
            out += [page_path('/' + (m.group(1) + names.get(k, k) + m.group(3) + v + m.group(5)).lstrip('/'), '/', host) for k, v in _RX_PAIR.findall(m.group(4))]
        for r in _RX_STR.findall(text):                     # "./x.js" is beside the script, "js/x.js" counts from the top
            if '/' in r: out.append(page_path(r, base if r.startswith('.') else '/', host))
    return [p for p in dict.fromkeys(out) if p]


def _page_get(host, path):
    """One GET of a page file -> (status, headers, bytes). Nothing goes out while a NovaStar program holds the H."""
    w = _yielded(host)
    if w: raise HWebBusy(w)
    url = 'http://%s%s%s' % (host, '' if PORT == 80 else ':%d' % PORT, path)
    reqh = {'Accept': '*/*', 'Accept-Encoding': 'gzip'}
    r = urllib.request.Request(url, method='GET', headers=reqh); t0 = time.time()
    try:
        with PAGE_OPEN.open(r, timeout=PAGE_TIMEOUT) as x: code, h, b = x.status, dict(x.headers.items()), x.read(PAGE_ONE + 1)
    except urllib.error.HTTPError as e: code, h, b = e.code, dict(e.headers.items()) if e.headers else {}, _err_body(e)
    except (OSError, ValueError, http.client.HTTPException) as e:
        wirelog.http('GET', url, None, None, None, (time.time() - t0) * 1000, str(e), reqh)
        raise HWebError('%s: %s' % (path, getattr(e, 'reason', e)))
    ms = (time.time() - t0) * 1000
    if b[:2] == b'\x1f\x8b' and len(b) <= PAGE_ONE:
        try:
            z = zlib.decompressobj(31); b = z.decompress(b, PAGE_ONE + 1)
        except zlib.error: pass
    return code, h, b, (url, ms, reqh)


def _page_dir(name, digest):
    """(folder, already there): diagnostics/<day>/vendor/web/<name>; another one (_2 …) when that holds other files."""
    day = time.strftime('%Y-%m-%d'); root = os.path.join(wirelog.DIAG_DIR, day, 'vendor', 'web')
    for k in range(1, 100):
        d = os.path.join(root, name + ('' if k == 1 else '_%d' % k))
        if not os.path.isdir(d): return d, False
        try:
            with open(os.path.join(d, 'index.json'), encoding='utf-8') as f:
                if json.load(f).get('digest') == digest: return d, True
        except (OSError, ValueError, AttributeError): pass
    raise HWebError('too many saved copies of the web page in %s' % root)


def pages(host):
    """Save the H's own web page files: GET / and then every script, style, source map, lazily loaded part and JSON the page
    names on the same H (PAGE_FILES / PAGE_ONE / PAGE_ALL bound it). Needs no login and changes nothing; never asks for an
    address under /api or one that isn't a page file. -> {ok, files, bytes, dir, endpoints, …} (dir under the diagnostics
    folder), or {ok: false, error}. A part the H doesn't have comes back as the page itself: that is listed as missing."""
    host = _host_ok(host); t0 = time.time(); todo, done, got, miss, total, why = ['/'], {'/'}, [], [], 0, ''
    import hwebmap
    try:
        while todo:
            if len(got) + len(miss) >= PAGE_FILES or total >= PAGE_ALL or time.time() - t0 > PAGE_SECS: why = 'stopped at a limit, %d files not fetched' % len(todo); break
            p = todo.pop(0)
            try: code, h, b, (url, ms, reqh) = _page_get(host, p)
            except HWebBusy: raise
            except HWebError as e:
                if p == '/': raise
                miss.append({'url': p, 'why': str(e)}); continue
            ct = next((v for k, v in h.items() if k.lower() == 'content-type'), '').lower(); loc = next((v for k, v in h.items() if k.lower() == 'location'), '')
            html = 'text/html' in ct or b.lstrip()[:15].lower().startswith((b'<!doctype html', b'<html'))
            bad = 'the H has no such file' if code == 404 else 'HTTP %d' % code if code != 200 else 'over %d MB' % (PAGE_ONE >> 20) if len(b) > PAGE_ONE else \
                  'the H has no such file' if html and not (p == '/' or p.lower().endswith(('.html', '.htm'))) else \
                  'not a page file (%s)' % ct if ct and not any(t in ct for t in PAGE_TYPES) else ''
            extra = {} if bad else {'saved': p, 'n': len(b), 'sha256': hashlib.sha256(b).hexdigest()}   # the bytes are in the saved copy
            wirelog.http('GET', url, None, code, b[:65536] if bad and not html else None, ms, bad or None, reqh, h, **extra)
            if bad:
                if p == '/' and code in (301, 302, 303, 307, 308) and loc:
                    q = page_path(loc, '/', host)
                    if q and q not in done: done.add(q); todo.append(q); continue
                    raise HWebError('the H sends its web page elsewhere (%s)' % ('https' if loc.lower().startswith('https:') else 'another address'))
                if p == '/': raise HWebError('the H gave no web page: %s' % bad)
                miss.append({'url': p, 'why': bad}); continue
            kind = 'html' if html else 'css' if p.endswith('.css') else 'map' if p.endswith('.map') else 'json' if p.endswith(('.json', '.webmanifest')) else 'js'
            got.append({'url': p, 'b': b, 'sha256': extra['sha256'], 'type': ct, 'headers': wirelog.headers_of(h), 'kind': kind}); total += len(b)
            if kind in ('html', 'css', 'js'):
                for q in page_refs(b.decode('utf-8', 'replace'), p, host, kind):
                    if q not in done and len(done) < PAGE_FILES * 4: done.add(q); todo.append(q)
    except HWebBusy as e: return {'ok': False, 'busy': True, 'error': e.why}
    except HWebError as e: return {'ok': False, 'error': str(e)}
    if not got: return {'ok': False, 'error': 'the H gave no web page'}
    with _LOCK: a = dict(_ABOUT.get(host) or {})
    model = hwebmap.MODELS.get(a.get('modelId'), ''); version = str(a.get('softwareVersion') or '')
    digest = hashlib.sha256('\n'.join(sorted(g['url'] + ' ' + g['sha256'] for g in got)).encode()).hexdigest()
    app = next((m.group(1) for g in got for m in [re.search(r'/app\.([0-9a-f]{6,})\.js$', g['url'])] if m), digest[:8])
    name = re.sub(r'[^\w.-]+', '_', '%s_%s' % (model or host, version or app)).strip('.')
    try:
        d, there = _page_dir(name, digest); files, used = [], set()
        for g in got:
            f = 'index.html' if g['url'] == '/' else '/'.join(re.sub(r'[^\w.@~-]', '_', s).strip('. ')[:100] or '_' for s in g['url'].strip('/').split('/'))
            if f.lower() in used or f.lower() == 'index.json': f = os.path.splitext(f)[0] + '.' + g['sha256'][:8] + os.path.splitext(f)[1]
            used.add(f.lower()); q = os.path.join(d, *f.split('/'))
            if not there:
                os.makedirs(os.path.dirname(q), exist_ok=True)
                with open(q, 'wb') as fh: fh.write(g['b'])
            files.append({'url': g['url'], 'file': f, 'size': len(g['b']), 'sha256': g['sha256'], 'type': g['type'], 'headers': g['headers']})
        ex = hwebmap.extract_files([os.path.join(d, *f['file'].split('/')) for f in files if not f['file'].endswith('.css')])
        j = {'kind': 'h-web-pages', 'host': host, 'model': model, 'modelId': a.get('modelId'), 'version': version, 'app': app, 'time': time.strftime('%Y-%m-%dT%H:%M:%S'),
             'complete': not why and not any(not m['url'].endswith(('.map', '.css')) and m['why'] != 'the H has no such file' for m in miss), 'note': why, 'digest': digest,
             'extract': hwebmap.EXTRACT_VER, 'endpoints': ex['api'], 'ws': ex['ws'], 'routes': ex['routes'], 'files': files, 'missing': miss}
        tmp = os.path.join(d, 'index.json.tmp')
        with open(tmp, 'w', encoding='utf-8', newline='\n') as fh: json.dump(j, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, os.path.join(d, 'index.json'))
    except HWebError as e: return {'ok': False, 'error': str(e)}
    except OSError as e: return {'ok': False, 'error': 'the files could not be saved: %s' % e}
    rel = os.path.relpath(d, wirelog.DIAG_DIR).replace(os.sep, '/')
    wirelog.mark('The H web page of %s: %d files saved in %s, %d calls named' % (host, len(files), rel, len(ex['api'])), source='helper')
    return {'ok': True, 'files': len(files), 'bytes': total, 'dir': rel, 'endpoints': len(ex['api']), 'missing': len(miss), 'complete': j['complete'], 'model': model, 'version': version, 'note': why}


def main(argv):
    if len(argv) < 2 or argv[0] not in ('info', 'forget', 'pages'): print(__doc__); return 2
    if argv[0] == 'pages': print(json.dumps(pages(argv[1]), indent=1)); return 0
    if argv[0] == 'info': print(json.dumps(info(argv[1]), indent=1)); return 0
    print('removed' if forget(argv[1]) else 'nothing saved for %s' % argv[1]); return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
