"""hwebmap.py - which functions of the H series' own web page are known, and which of them have been recorded. Stdlib only.

The H2 / H5 / H9 … serve their own web page. To replace it one day, Open Nova needs to know everything it does and how.
tools/hweb_api.json is the map made without an H (docs/H_WEB_API.md says from what, and how sure each entry is). This module
completes it from recordings of the real page, files only: nothing here talks to a processor.

    coverage(paths)      -> {ok, host, model, version, seen, total, unseen, unknown, md, …}   (what is recorded, what isn't)
    recordings(diag_dir) -> the paths coverage() should read: saved page files (newest firmware first), then recordings
    merged(paths)        -> the whole map for that machine as a dict (what --out writes): every function with the shapes seen
    extract(text)        -> {api, ws, routes}: the web page's calls, sockets and pages named in a script

paths: recordings (.nwl / .nwl.gz of tools/wirelog.py: the recorder's own, captures, the relay's), saved page folders
(hweb.pages: <day>/vendor/web/<model>_<version>/ with index.json, or any folder with the page's .js files), or folders that
hold such files (a diagnostics day). A function is "seen" when a recording has its call. What is kept of a call is its SHAPE:
field names, types and number ranges. Texts are never kept, only what kind they are and how long; numbers of addresses,
serial numbers, phone numbers and the like are left out too, so the result can be shared.

    python tools/hwebmap.py <files or folders> [--out DIR]    prints the checklist; --out also writes it there with the map
    python tools/hwebmap.py --static                          the map without recordings, as tables
"""
import gzip
import json
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
API_FILE = os.path.join(HERE, 'hweb_api.json')
MODELS = {29965: 'H2', 29963: 'H5', 15728932: 'H9', 15728931: 'H9 Enhanced', 29966: 'H15', 29968: 'H15 Enhanced', 29982: 'H20'}
EXTRACT_VER = 1                    # what index.json's 'endpoints' were found with
PAGE_MIN = 40                      # a saved page naming at least this many calls is complete enough to say what ISN'T in it
OWN_MAX = 300 * 1024 * 1024        # of the recorder's own daily files at most this much is read (newest first)
BODY_READ = 64 * 1024 * 1024
STATIC_EXT = ('.js', '.mjs', '.css', '.map', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.woff', '.woff2', '.ttf', '.eot', '.wasm', '.html', '.webp')
AREA_OF = {'user': 'Login & users', 'role': 'Login & users', 'security': 'Login & users', 'device': 'Device', 'main': 'Device', 'input': 'Inputs', 'edid': 'Inputs',
           'output': 'Outputs', 'screen': 'Screens', 'matrix': 'Screens', 'layer': 'Layers', 'preset': 'Presets', 'bkg': 'BKG & OSD', 'osd': 'BKG & OSD', 'audio': 'Audio',
           'mvr': 'Multiviewer', 'multiviewer': 'Multiviewer', 'ipc': 'IPC', 'ndi': 'NDI & other sources', 'fusionsource': 'NDI & other sources', 'network': 'NDI & other sources',
           'genlock': 'Genlock', 'backup': 'Backup', 'log': 'Monitoring & logs', 'monitor': 'Monitoring & logs', 'upgrade': 'Firmware', 'firmware': 'Firmware', 'update': 'Firmware',
           'openapi': 'Settings', 'open': 'Settings', 'project': 'Settings', 'system': 'Settings', 'setting': 'Settings', 'settings': 'Settings'}

_lock = threading.Lock()
_cache = {}                        # path -> {sig, off, acc} (recordings) / {sig, page} (saved pages)
_map = {'sig': None, 'j': None}


def load_map():
    """tools/hweb_api.json (read again when it changed). Never change what this returns."""
    st = os.stat(API_FILE); sig = (st.st_mtime_ns, st.st_size)
    if _map['sig'] != sig:
        with open(API_FILE, encoding='utf-8') as f: _map['j'] = json.load(f)
        _map['sig'] = sig
    return _map['j']


# ------------------------------------------------------------------ paths: what a call's name says
def norm(path):
    """A call's path without its query, numbers and ids: /api/x/12 -> /api/x/{n}."""
    p = re.sub(r'/{2,}', '/', str(path).split('?')[0].split('#')[0]).rstrip('/') or '/'
    out = []
    for s in p.split('/'):
        if s.isdigit(): s = '{n}'
        elif re.match(r'^[0-9a-fA-F-]{16,}$', s) or len(s) > 60: s = '{id}'
        elif re.match(r'^\d{1,3}(?:\.\d{1,3}){3}$', s): s = '{ip}'
        out.append(s)
    return '/'.join(out)


def words(s):
    return [w.lower() for w in re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', s)]


DANGER = {'delete', 'del', 'remove', 'clear', 'reset', 'factory', 'reboot', 'restart', 'shutdown', 'poweroff', 'upgrade', 'firmware', 'recover', 'recovery',
          'restore', 'format', 'erase', 'sleep', 'ungroup', 'uninstall', 'standby'}
READ1 = {'read', 'get', 'query', 'list', 'check', 'search', 'find', 'detail', 'details', 'status', 'is', 'has', 'count', 'export', 'download', 'scan', 'login', 'logout', 'all'}
WRITE1 = {'write', 'set', 'update', 'create', 'add', 'new', 'edit', 'modify', 'change', 'save', 'play', 'enable', 'disable', 'switch', 'start', 'stop', 'apply', 'rename',
          'import', 'upload', 'copy', 'open', 'close', 'move', 'sort', 'order', 'lock', 'freeze', 'send', 'bind', 'sync', 'over'}
READ9 = {'list', 'detail', 'details', 'status', 'info', 'version', 'count', 'rule', 'all', 'progress', 'conf', 'config', 'state', 'enum', 'tree'}


def classify(path):
    """(write, dangerous) from a call's name. A name that says neither counts as a write: better careful than sorry."""
    seg = [s for s in path.split('/') if s and s != 'api']
    last = words(seg[-1]) if seg else []; rest = [w for s in seg[1:] for w in words(s)]
    if 'sleep' in rest and 'read' in rest: return False, False
    danger = bool(set(rest) & DANGER) or (('write' in rest or 'set' in rest or 'update' in rest) and bool(last) and last[-1] in ('ip', 'network'))
    if 'import' in rest and not (set(rest) & {'edid', 'bkg', 'image', 'img', 'logo'}): danger = True
    if not danger and seg and seg[0].lower() in ('upgrade', 'firmware') and last and not (last[0] in READ1 or last[-1] in READ9): danger = True
    if danger: return True, True
    if last and last[0] in WRITE1: return True, False
    if last and (last[0] in READ1 or last[-1] in READ9): return False, False
    return not (set(last) & {'list', 'check', 'detail', 'status'} and not set(rest) & WRITE1), False


VERBS = {}
for _g in (('create', 'add', 'new', 'insert'), ('delete', 'del', 'remove'), ('write', 'update', 'edit', 'set', 'modify', 'change'), ('read', 'get', 'query', 'fetch')):
    for _v in _g: VERBS[_v] = _g[0]


def alias(path):
    """What a call does, whatever its exact name: /api/layer/create and /api/layer/addLayer give the same."""
    seg = [s for s in path.split('/') if s and s != 'api']
    if len(seg) < 2: return None
    mod = seg[0].lower(); ws = [w for s in seg[1:] for w in words(s)]
    verb = [VERBS[w] for w in ws if w in VERBS][:1]
    return (mod, verb[0] if verb else '', frozenset(w.rstrip('s') for w in ws if w not in VERBS and w.rstrip('s') != mod.rstrip('s') and w not in ('info', 'data')))


def area_of(path):
    seg = [s for s in path.split('/') if s and s != 'api']
    return AREA_OF.get(seg[0].lower(), 'Other') if seg else 'Other'


def name_of(path):
    """A plain name for a call nobody has described yet: /api/screen/writeHdr -> "Screen: write hdr"."""
    seg = [s for s in path.split('/') if s and s != 'api']
    t = ' '.join(w for s in seg[1:] for w in words(s))
    return (seg[0][:1].upper() + seg[0][1:] + (': ' + t if t else '')) if seg else path


# ------------------------------------------------------------------ the page's own scripts
_AREAS = '|'.join(sorted(set(AREA_OF) | {'fusionSource', 'openApi', 'openAPI'}))
RX_API = re.compile(r'''(?:["'`]|\$\{[^}`]*\})/{0,2}api/((?!v\d)[A-Za-z][\w\-]*(?:/[A-Za-z][\w\-]*)*)''')
RX_REL = re.compile(r'''["'`]/?((?:%s)/[a-zA-Z][\w\-]*(?:/[a-zA-Z][\w\-]*)*)["'`]''' % _AREAS)
RX_WS = re.compile(r'''["'`](wss?://[^"'`\s]{0,80})["'`]?(?:\s?\+\s?[\w.$()\[\]]{1,60}\s?\+\s?["'`]([^"'`\s]{0,40}))?''')   # "ws://" + h + ":8080/" too
RX_ROUTE = re.compile(r'''\bpath:\s?["'`](/?[A-Za-z][\w\-/:]*)["'`]''')


def extract(text):
    """The calls (/api/<area>/<name>), WebSocket addresses and page routes a script names. The same for the H's own page files
    and for other NovaStar pages that call an H. A call written without /api (an address relative to a base) is found too when
    its first word is one of the known areas and the script uses it as an address (url: …, post(…) …)."""
    api = {'/api/' + m.group(1) for m in RX_API.finditer(text)}
    for m in RX_REL.finditer(text):
        pre = text[max(0, m.start() - 24):m.start()]
        if re.search(r'(?:url\s?:\s?|(?:post|get|put|delete|request|axios|http|fetch|ajax|\$\w+|\b\w{1,2})\(\s?)$', pre, re.I) and not re.search(r'\.\w{2,4}$', m.group(1)):
            if not re.search(r'(?:import|require|component\w*)\(\s?$', pre): api.add('/api/' + m.group(1))
    ws = sorted({re.sub(r'\$\{[^}]*\}?', '<H>', m.group(1)) + ('<H>' + m.group(2) if m.group(2) else '') for m in RX_WS.finditer(text)})
    return {'api': sorted(p for p in api if p.count('/') >= 3), 'ws': ws[:20], 'routes': sorted({m.group(1) for m in RX_ROUTE.finditer(text)})[:200]}


def extract_files(paths):
    out = {'api': set(), 'ws': set(), 'routes': set()}
    for p in paths:
        try:
            if os.path.getsize(p) > BODY_READ: continue
            with open(p, encoding='utf-8', errors='replace') as f: r = extract(f.read())
        except OSError: continue
        for k in out: out[k].update(r[k])
    return {k: sorted(v) for k, v in out.items()}


# ------------------------------------------------------------------ shapes: names, types and ranges, never the texts
SECRET_KEY = re.compile(r'^(?:ip|mac|dns|gate?way|gw|mask|netmask|subnet\w*)\d*$|(?:^|[a-z_])(?:sn|SN)$|^sn|serial|phone|tel$|mail|passw|pwd|secret|token|user_?name|stamp$|lat$|lng$|^cmdSn$', re.I)
KEY_OK = re.compile(r'^[A-Za-z_][\w.\-]{0,40}$')
NAMED = {'cmd', 'action', 'event', 'topic', 'msgType', 'lang', 'langName'}   # a protocol word, not a text somebody typed


def _kind(s):
    if not s: return 'empty'
    if s in ('<hidden>', '<token>', '<login>'): return 'hidden'
    if re.match(r'^\d{1,3}(?:\.\d{1,3}){3}$', s): return 'address'
    if re.match(r'^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$', s): return 'mac'
    if re.match(r'^V?\d+(?:\.\d+){1,5}(?:[._-]?[A-Za-z]\w{0,6})?$', s): return 'version'
    if re.match(r'^-?\d+(?:\.\d+)?$', s): return 'number'
    if re.match(r'^\d{4}-\d\d-\d\d', s): return 'date'
    if re.match(r'^(?:https?|wss?|rtsp)://', s): return 'url'
    if s.startswith('data:') or (len(s) > 200 and re.match(r'^[A-Za-z0-9+/=\s]+$', s[:400])): return 'base64'
    if re.match(r'^/[\w./-]+$', s): return 'path'
    return 'text'


def obs(n, v, key='', depth=0):
    """Add one value to a shape node (made here: {}), in place."""
    if isinstance(v, bool): n.setdefault('bool', 0); n['bool'] += 1
    elif isinstance(v, (int, float)):
        k = n.setdefault('num', {'f': False, 'lo': None, 'hi': None, 'v': [], 'x': False})
        if isinstance(v, float): k['f'] = True
        if key and SECRET_KEY.search(key): k['x'] = True; k['v'] = []; k['lo'] = k['hi'] = None
        if not k['x']:
            k['lo'] = v if k['lo'] is None else min(k['lo'], v); k['hi'] = v if k['hi'] is None else max(k['hi'], v)
            if v not in k['v'] and len(k['v']) < 13: k['v'].append(v)
    elif isinstance(v, str):
        k = n.setdefault('str', {'k': [], 'lo': len(v), 'hi': len(v), 'w': []})
        t = 'hidden' if key and SECRET_KEY.search(key) and v else _kind(v)
        if t not in k['k']: k['k'].append(t)
        k['lo'], k['hi'] = min(k['lo'], len(v)), max(k['hi'], len(v))
        if key in NAMED and re.match(r'^[A-Za-z_][\w.\-:/]{0,40}$', v) and v not in k['w'] and len(k['w']) < 40: k['w'].append(v)
    elif v is None: n['null'] = n.get('null', 0) + 1
    elif isinstance(v, list):
        k = n.setdefault('list', {'lo': len(v), 'hi': len(v), 'i': {}})
        k['lo'], k['hi'] = min(k['lo'], len(v)), max(k['hi'], len(v))
        if depth < 12:
            for x in v[:200]: obs(k['i'], x, key, depth + 1)
    elif isinstance(v, dict):
        k = n.setdefault('obj', {})
        if depth < 12:
            for a, x in v.items(): obs(k.setdefault(a if KEY_OK.match(str(a)) else '<key>', {}), x, str(a), depth + 1)
    return n


def join(a, b):
    """Shape node b into a (a changes, b never does and shares nothing with a afterwards)."""
    for t, y in b.items():
        x = a.get(t)
        if t in ('bool', 'null'): a[t] = (x or 0) + y
        elif t == 'num':
            x = a.setdefault(t, {'f': False, 'lo': None, 'hi': None, 'v': [], 'x': False})
            x['f'] = x['f'] or y['f']; x['x'] = x['x'] or y['x']
            if x['x']: x['lo'] = x['hi'] = None; x['v'] = []
            elif y['lo'] is not None:
                x['lo'] = y['lo'] if x['lo'] is None else min(x['lo'], y['lo']); x['hi'] = y['hi'] if x['hi'] is None else max(x['hi'], y['hi'])
                x['v'] = (x['v'] + [v for v in y['v'] if v not in x['v']])[:13]
        elif t == 'str':
            x = a.setdefault(t, {'k': [], 'lo': y['lo'], 'hi': y['hi'], 'w': []})
            x['k'] += [v for v in y['k'] if v not in x['k']]; x['w'] = (x['w'] + [v for v in y['w'] if v not in x['w']])[:40]
            x['lo'], x['hi'] = min(x['lo'], y['lo']), max(x['hi'], y['hi'])
        elif t == 'list':
            x = a.setdefault(t, {'lo': y['lo'], 'hi': y['hi'], 'i': {}})
            x['lo'], x['hi'] = min(x['lo'], y['lo']), max(x['hi'], y['hi']); join(x['i'], y['i'])
        elif t == 'obj':
            x = a.setdefault(t, {})
            for k, v in y.items(): join(x.setdefault(k, {}), v)
    return a


def show(n):
    """A shape node as the map writes it: {field: 'int 0-5'}, [item], 'str 3-12 (text)'."""
    out = []
    if 'obj' in n: out.append({k: show(v) for k, v in sorted(n['obj'].items())})
    if 'list' in n: out.append([show(n['list']['i'])] if n['list']['i'] else [])
    if 'num' in n:
        k = n['num']; t = 'num' if k['f'] else 'int'
        out.append(t + ' (hidden)' if k['x'] else t + ' ' + (', '.join(map(str, sorted(k['v']))) if len(k['v']) < 13 else '%s-%s' % (k['lo'], k['hi'])))
    if 'str' in n:
        k = n['str']; out.append('str' + (' ' + ' | '.join(sorted(k['w'])) if k['w'] else ' %s (%s)' % (k['lo'] if k['lo'] == k['hi'] else '%d-%d' % (k['lo'], k['hi']), ', '.join(sorted(k['k'])))))
    if 'bool' in n: out.append('bool')
    if 'null' in n: out.append('null')
    return None if not out else out[0] if len(out) == 1 else {'either': out}


# ------------------------------------------------------------------ reading a recording
RX_URL = re.compile(rb'"url":\s?"https?://([^/":]+)(?::(\d+))?(/[^"?#]*)')
RX_LINK = re.compile(rb'"link":\s?"([^":]+):(\d+)"')
RX_HTTP, RX_WSK = re.compile(rb'"kind":\s?"http"'), re.compile(rb'"kind":\s?"ws"')
RX_ENV = re.compile(rb'\\"status\\":\s?(\d+)')
WS_PORTS = (80, 8080, 8001, 8000, 7999)


def _body(b, path):
    """The bytes of a recorded body; one over 4 MB is in a side file named relative to the diagnostics folder."""
    if not b or 'same' in b: return None
    if b.get('file'):
        rel = [x for x in str(b['file']).replace('\\', '/').split('/') if x]
        if '..' in rel or any(':' in x for x in rel): return None
        d = os.path.dirname(os.path.abspath(path))
        for _ in range(7):
            p = os.path.join(d, *rel)
            if os.path.isfile(p):
                try:
                    if os.path.getsize(p) > BODY_READ: return None
                    with open(p, 'rb') as f: return f.read()
                except OSError: return None
            up = os.path.dirname(d)
            if up == d: break
            d = up
        return None                                   # only its beginning is in the record: no shape can be read from that
    if 'b64' in b:
        import base64
        try: return base64.b64decode(b['b64'])
        except ValueError: return None
    t = b.get('text')
    return None if t is None else t.encode('utf-8', 'replace') if isinstance(t, str) else None


def _parse(b):
    if not b: return None
    try: return json.loads(b)
    except (ValueError, RecursionError): return None


def _form(b):
    """An upload's field names and file type (never the contents, nor the file's name)."""
    out = {}
    for m in re.finditer(rb'form-data;\s*name="([^"]{1,60})"(?:;\s*filename="([^"]*)")?', b[:1 << 20]):
        k = m.group(1).decode('utf-8', 'replace'); k = k if KEY_OK.match(k) else '<key>'
        ext = os.path.splitext((m.group(2) or b'').decode('utf-8', 'replace'))[1].lower()
        out[k] = 'a file' + (' (%s)' % ext if re.match(r'^\.\w{1,8}$', ext) else '') if m.group(2) is not None else 'a field'
    return out


def _ep():
    return {'n': 0, 'ours': 0, 'noans': 0, 'first': None, 'last': None, 'methods': {}, 'http': {}, 'env': {}, 'pages': {}, 'ports': {}, 'req': {}, 'rep': {}, 'form': {}, 'bad': {}}


def _host():
    return {'eps': {}, 'ws': {}, 'other': {}, 'about': {}, 'env': 0}


def _count(d, k, n=1):
    if k in d or len(d) < 60: d[k] = d.get(k, 0) + n


def _new_acc():
    return {'hosts': {}, 'ref': {}}


def _line(acc, ln, path):
    head = ln[:1600]
    if RX_HTTP.search(head):
        m = RX_URL.search(head)
        if not m: return
        host, port, p = m.group(1).decode('latin-1'), int(m.group(2) or 80), m.group(3).decode('utf-8', 'replace')
        if not p.startswith('/api/') or re.match(r'/api/v\d', p):
            if p.startswith(('/api/', '/unico/')) or os.path.splitext(p)[1].lower() in STATIC_EXT: return
            _count(acc['hosts'].setdefault(host, _host())['other'], '%d %s' % (port, norm(p))); return
        h = acc['hosts'].setdefault(host, _host()); e = h['eps'].setdefault(norm(p), _ep()); e['n'] += 1; _count(e['ports'], port)
        if e['n'] > 60 and e['n'] % 10:                  # the page asks some things every second: their shape is known by now
            s = RX_ENV.findall(ln[-4000:])
            if s: _count(e['env'], int(s[-1]))
            return
        try: r = json.loads(ln)
        except ValueError: return
        t = r.get('t'); e['first'] = t if e['first'] is None else e['first']; e['last'] = t
        _count(e['methods'], str(r.get('method') or '?'))
        if r.get('ours') or (not r.get('imported') and 'cli' not in r and 'resph' in r and 'Referer' not in (r.get('reqh') or {})): e['ours'] += 1
        rh = r.get('reqh') or {}
        ref = acc['ref'].get(rh['same']) if 'same' in rh else next((v for k, v in rh.items() if k.lower() == 'referer'), None)
        if ref:
            acc['ref'][r.get('seq')] = ref
            q = re.match(r'https?://[^/]+(/[^?#]*)?', str(ref))
            if q: _count(e['pages'], norm(q.group(1) or '/'))
        if r.get('status') is None: e['noans'] += 1
        else: _count(e['http'], int(r['status']))
        b = _body(r.get('req'), path)
        if b:
            j = _parse(b)
            if j is not None: obs(e['req'], j)
            elif b'form-data' in b[:4096]: e['form'].update(_form(b))
        resp = r.get('resp') or {}
        if 'same' in resp:
            if e.get('lastenv') is not None: _count(e['env'], e['lastenv'])
            return
        j = _parse(_body(resp, path))
        if isinstance(j, dict) and 'status' in j and ('msg' in j or 'data' in j):
            h['env'] += 1
            if isinstance(j['status'], int): _count(e['env'], j['status']); e['lastenv'] = j['status']
            if j.get('data') is not None and j['status'] == 0: obs(e['rep'], j['data'])
            elif j.get('data') is not None: obs(e['bad'], j['data'])
            d = j.get('data')
            if isinstance(d, dict) and j['status'] == 0 and norm(p) in ('/api/main/initStatus', '/api/main/softwareVersion'):
                for a, k in (('modelId', 'mainModelId'), ('hw', 'hwVersion'), ('version', 'softwareVersion'), ('version', 'version')):
                    if d.get(k): h['about'][a] = d[k]
                h['about']['t'] = t or 0
        elif j is not None: obs(e['rep'], j)
        return
    if RX_WSK.search(head[:400]):
        m = RX_LINK.search(head)
        if not m: return
        host, port = m.group(1).decode('latin-1'), int(m.group(2))
        if port not in WS_PORTS and host not in acc['hosts']: return
        h = acc['hosts'].setdefault(host, _host())
        try: r = json.loads(ln)
        except ValueError: return
        w = h['ws'].setdefault(port, {'tx': 0, 'rx': 0, 'ping': 0, 'tx_n': {}, 'rx_n': {}, 'msg': {}})
        if r.get('op') in (8, 9, 10): w['ping'] += 1; return
        d = 'tx' if r.get('dir') == 'tx' else 'rx'; w[d] += 1; _count(w[d + '_n'], int(r.get('n') or 0))
        if sum(x['n'] for x in w['msg'].values()) > 5000 and w[d] % 10: return
        j = _parse((r.get('text') or '').encode('utf-8', 'replace')) if r.get('text') and not (r.get('data') or {}).get('file') else _parse(_body(r.get('data'), path))
        if not isinstance(j, (dict, list)): return
        o = j[0] if isinstance(j, list) and j and isinstance(j[0], dict) else j
        k = next(('%s %s' % (a, o[a]) for a in ('cmd', 'action', 'event', 'topic', 'type', 'msgType', 'code') if isinstance(o, dict) and re.match(r'^[\w.\-/]{1,40}$', str(o.get(a, '')))), 'message')
        x = w['msg'].setdefault(d + ' ' + k, {'n': 0, 'shape': {}}) if len(w['msg']) < 200 else None
        if x: x['n'] += 1; obs(x['shape'], j)


def _scan(path):
    """What one recording holds; read once (a recording still growing: only its new lines)."""
    st = os.stat(path); sig = (st.st_mtime_ns, st.st_size); c = _cache.get(path)
    if c and c['sig'] == sig: return c['acc']
    if path.endswith('.gz'):
        acc = _new_acc()
        try:
            with gzip.open(path, 'rb') as f:
                for ln in f: _line(acc, ln, path)
        except (OSError, EOFError): pass              # cut off: what could be read counts
        _cache[path] = {'sig': sig, 'off': 0, 'acc': acc}; return acc
    grown = c and st.st_size > c['sig'][1] and c['off'] <= st.st_size
    acc, off = (c['acc'], c['off']) if grown else (_new_acc(), 0)
    with open(path, 'rb') as f:
        f.seek(off)
        for ln in f:
            if not ln.endswith(b'\n') and st.st_size - off < (1 << 26): break       # a line being written: next time
            off += len(ln); _line(acc, ln, path)
    _cache[path] = {'sig': sig, 'off': off, 'acc': acc}
    return acc


def _page(folder):
    """A saved copy of the web page: {api, ws, routes, modelId, model, version, host, complete}; None when it isn't one."""
    ix = os.path.join(folder, 'index.json'); j = {}
    try:
        with open(ix, encoding='utf-8') as f: j = json.load(f)
        if not isinstance(j, dict) or j.get('kind') != 'h-web-pages': j = {}
    except (OSError, ValueError): j = {}
    js = [os.path.join(r, f) for r, _, fs in os.walk(folder) for f in fs if f.endswith(('.js', '.mjs', '.html', '.map'))]
    if not j and not any(p.endswith('.js') for p in js): return None
    sig = (len(js), max([os.path.getmtime(p) for p in js] + ([os.path.getmtime(ix)] if j else [])) if js or j else 0); c = _cache.get(folder)
    if c and c['sig'] == sig: return c['page']
    r = {k: j.get('endpoints' if k == 'api' else k) or [] for k in ('api', 'ws', 'routes')} if j.get('extract') == EXTRACT_VER else extract_files(js)
    p = dict(r, host=j.get('host') or '', modelId=j.get('modelId'), model=j.get('model') or '', version=j.get('version') or '', complete=bool(j.get('complete', True)), time=j.get('time') or sig[1])
    _cache[folder] = {'sig': sig, 'page': p}
    return p


def _vkey(v): return tuple(int(x) for x in re.findall(r'\d+', str(v))[:5])


def recordings(diag_dir):
    """The paths coverage() should read: every saved page (newest firmware first), every capture and relay recording, and the
    recorder's own daily files (newest first, up to OWN_MAX)."""
    web, rec, own = [], [], []
    try: days = sorted((d for d in os.listdir(diag_dir) if os.path.isdir(os.path.join(diag_dir, d))), reverse=True)
    except OSError: return []
    for day in days:
        d = os.path.join(diag_dir, day); w = os.path.join(d, 'vendor', 'web')
        if os.path.isdir(w): web += [os.path.join(w, x) for x in sorted(os.listdir(w)) if os.path.isdir(os.path.join(w, x))]
        for r, ds, fs in os.walk(os.path.join(d, 'vendor')):
            if os.path.basename(r) == 'vendor' and 'web' in ds: ds.remove('web')
            rec += [os.path.join(r, f) for f in sorted(fs, reverse=True) if f.endswith(('.nwl', '.nwl.gz'))]
        own += [os.path.join(d, f) for f in sorted(os.listdir(d), reverse=True) if f.endswith(('.nwl', '.nwl.gz'))]
    def ver(p):
        try:
            with open(os.path.join(p, 'index.json'), encoding='utf-8') as f: j = json.load(f)
            return _vkey(j.get('version') or ''), str(j.get('time') or '')
        except (OSError, ValueError, AttributeError): return (), ''
    web.sort(key=ver, reverse=True)
    left, few = OWN_MAX, []
    for p in own:
        left -= os.path.getsize(p) * (10 if p.endswith('.gz') else 1)
        if left < 0: break
        few.append(p)
    return web + rec + few


def _sources(paths):
    """Files and folders -> (recordings, saved pages), each once, in the order given."""
    recs, pages, done = [], [], set()
    def one(p, out):
        k = os.path.normcase(os.path.realpath(p))
        if k not in done: done.add(k); out.append(p)
    for p in [paths] if isinstance(paths, str) else list(paths or []):
        if os.path.isfile(p):
            if p.endswith(('.nwl', '.nwl.gz')): one(p, recs)
            continue
        if not os.path.isdir(p): continue
        if os.path.isfile(os.path.join(p, 'index.json')) or any(f.endswith('.js') for f in os.listdir(p)): one(p, pages); continue
        for r, ds, fs in os.walk(p):
            if 'index.json' in fs or (os.path.basename(os.path.dirname(r)) == 'web'): one(r, pages); ds[:] = []; continue
            for f in sorted(fs):
                if f.endswith(('.nwl', '.nwl.gz')): one(os.path.join(r, f), recs)
    return recs, pages


def _join_host(a, b):
    for p, y in b['eps'].items():
        x = a['eps'].setdefault(p, _ep())
        for k in ('n', 'ours', 'noans'): x[k] += y[k]
        for k in ('methods', 'http', 'env', 'pages', 'ports'):
            for q, n in y[k].items(): _count(x[k], q, n)
        x['form'].update(y['form'])
        for k in ('req', 'rep', 'bad'): join(x[k], y[k])
        for k, f in (('first', min), ('last', max)):
            if y[k] is not None: x[k] = y[k] if x[k] is None else f(x[k], y[k])
    for port, y in b['ws'].items():
        x = a['ws'].setdefault(port, {'tx': 0, 'rx': 0, 'ping': 0, 'tx_n': {}, 'rx_n': {}, 'msg': {}})
        for k in ('tx', 'rx', 'ping'): x[k] += y[k]
        for k in ('tx_n', 'rx_n'):
            for q, n in y[k].items(): _count(x[k], q, n)
        for k, m in y['msg'].items(): z = x['msg'].setdefault(k, {'n': 0, 'shape': {}}); z['n'] += m['n']; join(z['shape'], m['shape'])
    for k, n in b['other'].items(): _count(a['other'], k, n)
    if b['about'].get('t', 0) >= a['about'].get('t', -1) and b['about']: a['about'] = dict(a['about'], **b['about'])
    a['env'] += b['env']
    return a


def _is_h(h, known):
    """An H, and not another program with addresses under /api: it answers {status, msg, data} or is called by names we know."""
    return bool(h['eps']) and (h['env'] > 0 or bool(h['about']) or sum(p in known for p in h['eps']) >= 2)


def _merge(paths, host=None):
    """Everything together: (entries, unknown, machines, all hosts joined, the saved page used or None, counts)."""
    j = load_map(); ents = [dict(e) for e in j['endpoints']]; known = {e['path'] for e in ents if e['path']}
    recs, folders = _sources(paths); hosts = {}
    for p in recs:
        try: acc = _scan(p)
        except OSError: continue
        for h, x in acc['hosts'].items(): _join_host(hosts.setdefault(h, _host()), x)
    hosts = {h: x for h, x in hosts.items() if _is_h(x, known) and (host is None or h == host)}
    pages = [x for x in (_page(f) for f in folders) if x]
    pages.sort(key=lambda x: _vkey(x['version']), reverse=True)
    if pages: top = pages[0]; pages = [x for x in pages if x['version'] == top['version']]
    code = sorted({a for x in pages for a in x['api']}); full = bool(pages) and len(code) >= PAGE_MIN and any(x['complete'] for x in pages)
    live = _host()
    for x in hosts.values(): _join_host(live, x)
    unknown = sorted(p for p in live['eps'] if p not in known); extra = [p for p in code if p not in known]
    # an address not in the map that plainly does what an entry says (create / add …), or that fits a function without a known address
    for e in ents:
        if e['path'] and (e['path'] in live['eps']): e['seenAs'] = e['path']
    free = set(unknown) | set(extra)
    def give(e, p, how):
        free.discard(p)
        if p in live['eps']: e['seenAs'] = p
        e['path'], e['how'] = p, how
    by = {}
    for e in ents:
        if e['confidence'] == 'twin' and 'seenAs' not in e and e['path'] not in code: by.setdefault(alias(e['path']), []).append(e)
    for p in sorted(free):
        c = by.get(alias(p)) or []
        if len(c) == 1 and 'how' not in c[0] and classify(p)[0] == c[0]['write']: give(c[0], p, 'same function under another name')
    for e in ents:
        if not e.get('match'): continue
        rx = re.compile(e['match'], re.I)
        c = [p for p in sorted(free, key=lambda p: (p not in live['eps'], p)) if rx.search(p[4:]) and classify(p)[0] == e['write']]
        if c: give(e, c[0], 'probably this one, by its name')
    absent = []
    if full:
        absent = [e for e in ents if e['confidence'] == 'twin' and 'seenAs' not in e and e['path'] not in code]
        ents = [e for e in ents if e not in absent]
    for p in sorted(free):                                # calls of this very firmware that nobody has described yet
        w, d = classify(p); ents.append({'area': area_of(p), 'name': name_of(p), 'path': p, 'method': next(iter(live['eps'].get(p, {}).get('methods') or ['POST'])), 'write': w, 'dangerous': d,
                                         'where': _where(p, live, j), 'confidence': 'live' if p in live['eps'] else 'page', **({'seenAs': p} if p in live['eps'] else {})})
    mach = [{'host': h, 'model': MODELS.get(x['about'].get('modelId'), ''), 'modelId': x['about'].get('modelId'), 'version': str(x['about'].get('version') or ''), 'calls': sum(e['n'] for e in x['eps'].values()),
             'functions': len(x['eps']), 'last': max([e['last'] or 0 for e in x['eps'].values()] or [0])} for h, x in hosts.items()]
    mach.sort(key=lambda m: -m['last'])
    return ents, unknown, mach, live, (pages[0] if pages else None), {'code': len(code), 'absent': absent, 'recordings': len(recs), 'full': full}


def _where(p, live, j):
    """The page(s) a call was made from (the browser names it), as the map calls them."""
    r = {s['route'].lower(): s['name'] for s in j['screens'] if s['route']}
    return '; '.join(dict.fromkeys(r.get(x.lower(), x) for x in (live['eps'].get(p) or {'pages': {}})['pages'])) [:160]


def _order(areas):
    ix = {a: i for i, a in enumerate(areas)}
    return lambda e: (ix.get(e['area'], 99), e['dangerous'], e['write'], e['name'])


def coverage(paths=(), host=None):
    """What the recordings hold of the web page's functions (host: only that H's). unseen is in the map's order of areas, in
    each area what only reads first and what restarts or erases last. Always ok, also without any recording."""
    with _lock:
        j = load_map(); ents, unknown, mach, live, page, c = _merge(paths, host)
        ents.sort(key=_order(j['areas'])); seen = [e for e in ents if 'seenAs' in e]; un = [e for e in ents if 'seenAs' not in e]
        m = mach[0] if mach else {}
        model = m.get('model') or (page or {}).get('model') or ''; version = m.get('version') or (page or {}).get('version') or ''
        out = {'ok': True, 'host': m.get('host') or (page or {}).get('host') or '', 'model': model, 'version': version, 'seen': len(seen), 'total': len(ents),
               'unseen': [{'area': e['area'], 'name': e['name'], 'path': e['path'], 'write': e['write'], 'dangerous': e['dangerous'], 'where': e['where']} for e in un],
               'unknown': [{'path': p, 'count': live['eps'][p]['n'], 'write': classify(p)[0], 'dangerous': classify(p)[1], 'where': _where(p, live, j)} for p in unknown],
               'machines': mach, 'recordings': c['recordings'], 'calls': sum(e['n'] for e in live['eps'].values()),
               'page': {'version': page['version'], 'endpoints': c['code'], 'routes': page['routes'], 'complete': c['full']} if page else None,
               'sockets': [{'port': p, 'sent': w['tx'], 'received': w['rx'], 'messages': sorted(w['msg'])[:60]} for p, w in sorted(live['ws'].items())]}
        out['md'] = _md(out, ents, live, c, j)
        return out


def merged(paths, host=None):
    """The whole map for the machine(s) in the recordings: each function with how often it was seen, from which pages, and the
    shapes of its request and answer. No addresses, names, serial numbers or other texts."""
    with _lock:
        j = load_map(); ents, unknown, mach, live, page, c = _merge(paths, host); ents.sort(key=_order(j['areas']))
        eps = []
        for e in ents:
            e = {k: v for k, v in e.items() if k != 'match'}; x = live['eps'].get(e.pop('seenAs', None) or '')
            if x:
                e['seen'] = {'count': x['n'], 'byOpenNova': x['ours'], 'methods': x['methods'], 'http': x['http'], 'status': x['env'], 'pages': x['pages'], 'ports': x['ports'], 'unanswered': x['noans']}
                for a, b in (('request', x['req']), ('answer', x['rep']), ('answerWhenRefused', x['bad'])):
                    if b: e['seen'][a] = show(b)
                if x['form']: e['seen']['upload'] = x['form']
            eps.append(e)
        m = mach[0] if mach else {}
        return {'about': j['about'], 'model': m.get('model') or (page or {}).get('model') or '', 'version': m.get('version') or (page or {}).get('version') or '',
                'machines': [{k: v for k, v in x.items() if k not in ('host', 'last')} for x in mach], 'channels': j['channels'], 'screens': j['screens'], 'status': j['status'],
                'page': {'version': page['version'], 'routes': page['routes'], 'sockets': page['ws'], 'endpoints': c['code'], 'complete': c['full']} if page else None,
                'notInThisFirmware': [e['path'] for e in c['absent']], 'notInTheMap': unknown,
                'sockets': {str(p): {'sent': w['tx'], 'received': w['rx'], 'pings': w['ping'], 'sentLengths': w['tx_n'], 'receivedLengths': w['rx_n'],
                                     'messages': {k: {'count': v['n'], 'shape': show(v['shape'])} for k, v in sorted(w['msg'].items())}} for p, w in sorted(live['ws'].items())},
                'otherAddresses': live['other'], 'endpoints': eps}


# ------------------------------------------------------------------ the checklist
def _tag(e): return ' **(restarts, erases or disconnects)**' if e['dangerous'] else ' *(changes something)*' if e['write'] else ''


def _md(r, ents, live, c, j):
    """The checklist by page: what to click next, what only reads first, and what to leave for last."""
    L = ['# The H web page: recorded so far', '', '%s%s: **%d of %d functions recorded** (%d recordings, %d calls).' % (
        r['model'] or 'H series', ' ' + r['version'] if r['version'] else '', r['seen'], r['total'], r['recordings'], r['calls'])]
    if r['page']: L.append('The page’s own files (%s) name %d calls%s.' % (r['page']['version'] or 'version unknown', r['page']['endpoints'], '' if r['page']['complete'] else '; they are too few to say what this firmware doesn’t have'))
    else: L.append('The page’s own files aren’t saved yet: Save its files makes the list exact for this firmware.')
    page = lambda e: re.split(r' ▸ (?!EDID|IPC|NDI|User|Backup|Communication|OpenAPI|Other|Logs|About|Help|Firmware|Reset)|; ', e['where'] or 'Not known where')[0]
    order = {s['name']: i for i, s in enumerate(j['screens'])}; groups = {}
    for e in ents: groups.setdefault(page(e), []).append(e)
    key = lambda g: (order.get(g, min([i for n, i in order.items() if n.startswith(g)] or [90])), g)
    for head, pick in (('## Click next (reading changes nothing)', lambda e: not e['write']), ('## Then, on an H nobody is using (these change something)', lambda e: e['write'] and not e['dangerous'])):
        L += ['', head]
        for g in sorted(groups, key=key):
            es = [e for e in groups[g] if pick(e)]
            if not es: continue
            n = sum('seenAs' in e for e in es); L += ['', '### %s (%d of %d)' % (g, n, len(es)), '']
            L += ['- [%s] %s%s' % ('x' if 'seenAs' in e else ' ', e['name'], '' if 'seenAs' in e or e['where'] in ('', g) else ' — ' + e['where']) for e in es]
    es = [e for e in ents if e['dangerous']]
    L += ['', '## Last, and only if you can do without that H (these restart, erase or disconnect it)', '']
    L += ['- [%s] %s%s' % ('x' if 'seenAs' in e else ' ', e['name'], ' — ' + e['where'] if e['where'] else '') for e in es]
    if r['unknown']: L += ['', '## Recorded, but not in the map before', ''] + ['- `%s` (%d×)%s%s' % (u['path'], u['count'], _tag(u), ' — ' + u['where'] if u['where'] else '') for u in r['unknown']]
    if c['absent']: L += ['', '## Expected, but not in this firmware’s page', ''] + ['- %s (`%s`)' % (e['name'], e['path']) for e in c['absent']]
    if r['sockets']: L += ['', '## WebSocket', ''] + ['- port %d: %d sent, %d received%s' % (s['port'], s['sent'], s['received'], ': ' + ', '.join(s['messages']) if s['messages'] else '') for s in r['sockets']]
    if live['other']: L += ['', '## Other addresses the page used', ''] + ['- `%s` (%d×)' % (k, n) for k, n in sorted(live['other'].items())[:60]]
    return '\n'.join(L) + '\n'


def _fields(s, depth=0, room=900):
    """A map shape on one line: outputId, general {name, colorDepth} …"""
    def f(x, d):
        if isinstance(x, list): return '[' + (f(x[0], d) if x else '') + ']'
        if isinstance(x, dict): return '{' + ', '.join(k + ('' if v in ('int', 'num') else ': ' + v if isinstance(v, str) else (' ' + f(v, d + 1) if d < 3 else ' {…}')) for k, v in x.items()) + '}'
        return str(x)
    t = f(s, depth); return t if len(t) <= room else t[:room].rsplit(',', 1)[0] + ', …'


def static_md():
    """The map as Markdown tables (docs/H_WEB_API.md is made with it)."""
    j = load_map(); L = []
    sure = {'live': 'seen on an H', 'code': 'Unico', 'public': 'public program', 'twin': 'open interface', 'function': '?'}
    for a in j['areas']:
        es = sorted((e for e in j['endpoints'] if e['area'] == a), key=lambda e: (e['dangerous'], e['write'], e['name']))
        L += ['### ' + a, '', '| Function | Address (POST) | Does | Where in the page | Known from | Command |', '|---|---|---|---|---|---|']
        for e in es:
            L.append('| %s | %s | %s | %s | %s | %s |' % (e['name'], '`%s`' % e['path'] if e['path'] else 'not known', 'danger' if e['dangerous'] else 'changes' if e['write'] else 'reads', e['where'],
                                                          sure[e['confidence']] + (' + open interface' if e.get('open') and e['confidence'] != 'twin' else ''), e.get('cmd', '')))
        L.append('')
        for e in es:
            if not (e.get('note') or e.get('req') or e.get('rep')): continue
            L.append('- **%s**%s' % (e['name'], ': ' + e['note'] if e.get('note') else ''))
            rq = e.get('req'); rq = {k: v for k, v in rq.items() if k != 'deviceId'} if isinstance(rq, dict) else rq
            if rq: L.append('  - sends `%s`' % _fields(rq))
            if e.get('rep'): L.append('  - gets `%s`' % _fields(e['rep']))
        L.append('')
    return '\n'.join(L)


def main(argv):
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError): pass
    out = None
    if '--out' in argv: i = argv.index('--out'); out = argv[i + 1] if i + 1 < len(argv) else None; argv = argv[:i] + argv[i + 2:]
    if '--static' in argv: print(static_md()); return 0
    if not argv: print(__doc__); return 2
    r = coverage(argv)
    if not out: print(r['md']); return 0
    os.makedirs(out, exist_ok=True); base = os.path.join(out, re.sub(r'[^\w.-]+', '_', 'H_WEB_%s_%s' % (r['model'] or 'H', r['version'] or 'unknown')))
    for p, t in ((base + '.md', r['md']), (base + '.json', json.dumps(merged(argv), ensure_ascii=False, indent=1) + '\n')):
        with open(p, 'w', encoding='utf-8', newline='\n') as f: f.write(t)
        print(p)
    print('%d of %d functions recorded, %d not in the map before' % (r['seen'], r['total'], len(r['unknown'])))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
