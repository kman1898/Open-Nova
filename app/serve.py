"""serve.py - Open Nova's app server for Windows, macOS and Linux (Python 3.8+, stdlib only). Same endpoints, files and
behaviour as serve.ps1 (Windows PowerShell), which stays for the existing Windows setup.

    python3 serve.py [port] [--local-only] [--bind all|localhost|<interface>] [--data-dir DIR] [--log-max-mb 20] [--helper-port 8790]

Usually started by ..\\opennova.py together with the hardware helper (tools/novalink.py).
http://localhost:port/ here, http://<this-computer's-ip>:port/ from other devices (unless --local-only).
Which networks it listens on: Settings > Network "App reachable from" (this computer's tools/netif.py settings, read at
start), or --bind: all = every interface (the default, IPv4 + IPv6), localhost = this computer only (= --local-only),
an interface name ("Ethernet 2", en7, eth0) or one of its IPv4 addresses = that network and this computer. What it listens
on is written to the settings folder (network-applied-<port>.json) for the dialog's "now" line.

Shared projects (as Unico's project list / VMP's projects): the server keeps a list of projects, one of them "current";
every browser that opens the app from this server works on the current one, and switching switches every browser.
  <DataDir>/projects/index.json   {"current":"<id>","projects":[{"id","name","created","opened","mode"}]}  (ms since 1970)
  <DataDir>/projects/<id>.json    one project; <id>.rev its revision number
  <DataDir>/projects/removed/     Remove moves a project's files here (<name>_<id>.json / .rev) - nothing is deleted
At start an old single <DataDir>/project.json (+ project.rev) becomes a project of the list (moved in, nothing lost), and
project files in projects/ the index doesn't know are added back to it.
Workspaces, as VMP's Online Project / Offline Project: every project is "online" or "offline" (its "mode", kept in the index;
the app lists only the current project's workspace). A project without one gets it from its file: its "mode" when set,
else online when a processor is linked to hardware, offline when it has processors but none linked, online when empty.

Endpoints
  GET  /<file>              static files under this folder; never the data folder (projects, logs), and version.json without the
                            reports' upload link and the unlock hashes
  GET  /api/project         the current project (404 if none yet); headers X-Rev = its revision, X-Project = its id
  PUT  /api/project         save a project (body = JSON; headers X-Client = sender id, X-Project = the project's id - the
                            current one when missing, 410 when it was removed -, X-Project-Name = its name, URL-encoded,
                            kept in the index, X-Project-Mode = online / offline, its workspace) -> 200, X-Rev, X-Project;
                            every live-update listener then gets
                            data: {"rev":n,"from":"<X-Client>","project":"<id>"}
  GET  /api/projects        {"current":"<id>","projects":[{"id","name","rev","bytes","modified","opened","mode"}]}
  POST /api/projects/new?name=N&mode=M  body = the new project (JSON; M = its workspace, else from the body) -> it becomes
                            current -> {"ok","id","current","rev"}
  POST /api/projects/open?id=X       make X current (404 unknown)
  POST /api/projects/remove?id=X     move X to removed/ (409 for the only project); the most recently opened one (of X's
                            workspace when it has another) becomes current if X was.
  GET  /api/projects/removed         {"removed":[{"file","id","name","bytes","modified","mode"}]} (projects/removed/, newest first)
  POST /api/projects/restore?file=F  move removed/F.json (+ .rev) back into the list (its old id when free) and make it
                            current (404 unknown). These four: only from the app's own page (Origin), and every
                            live-update listener gets data: {"switch":"<current id>","rev":n,"from":"<X-Client>"}
  GET  /api/errors?project=X        the monitor errors kept until the user's Clear (app-health.js), per project, beside it in
                            <id>.errors.json (not in the project: no unsaved mark, no undo) -> {"project","rev","held":{key:
                            record},"gone":{key:t},"base":{key:{...}}} (X = the current one when missing; 404 unknown)
  POST /api/errors?project=X        body {"held":{key: record | null},"gone":{key:t},"base":{key: {...} | null}} = only what
                            changed (null = cleared; gone keeps the newest time) -> {"ok","project","rev","held":n}; keeps every
                            open error and the newest 500 ended ones (1000 gone times); only from the app's own page (Origin);
                            every live-update listener gets data: {"errors":rev,"from":"<X-Client>","project":"<id>"}. 410 unknown
                            project. Remove / restore move the file with its project (removed/<name>_<id>.errors).
  GET  /api/preview?project=X&screen=L   the Layout canvas's content-preview picture of screen L (app-preview.js), a JPEG beside
                            the project (<id>.preview.<L>.jpg; never in the project, never sent to a processor) -> image/jpeg, 404 none
  PUT  /api/preview?project=X&screen=L   body = the JPEG (the app scales it to <= 2048 px; max 8 MB) -> {"ok","project","screen","bytes"};
                            only from the app's own page (Origin); every live-update listener gets data: {"preview":"<L>","project":
                            "<id>","from":"<X-Client>"}. Remove / restore move the pictures with their project.
  GET  /api/events          Server-Sent Events stream of those saves and switches (": ping" every 15 s)
  PUT  /out/<path>          test hook: write a file into app/out (this computer only, else 403)
  POST /api/log             client log batch: NDJSON (max 500 lines, 64 KB each; lines not {…} are skipped) -> 204
  GET  /api/logs?lines=N&since=MS&until=MS&q=TEXT   read the log (see serve.ps1)
  DELETE /api/logs          start a new log file: the current one is archived, never erased -> 204 (this computer only)
  POST /api/logs/reveal     open the log folder in Explorer / Finder / the file manager -> 204 (this computer only)
  *    /api/(hw|unico|coex|rcv)/…   passed to the hardware helper on 127.0.0.1:<helper-port>, only from the app's own
                            page (Origin = http://<Host>) and only with a JSON body. While the helper isn't running, this
                            server answers the alpha's state and Help > Report a problem itself (../tools/alpha.py: the
                            report says the helper's part is missing; Show in folder and the download too).
  GET  /api/mvr/find?h=&mvr=&app=&stream=   where an H's MVR stream is: the usual ports on both, and the addresses the H's web
                            page builds (read-only) -> {"ok","found":[url],"tried":[{"url","result"}],"hints":[text]}
  GET  /api/mvr/flv?host=&port=&app=&stream=[&probe=1]   an H MVR card's HTTP-FLV stream passed on as it comes (a card
                            on the local network only; probe=1: does it answer -> {"ok"} / {"ok": false, "error"})

Log file: <DataDir>/logs/open_nova.log, one JSON object per line, as serve.ps1 writes it; rotated over --log-max-mb
(archives kept while all of them together stay under 2 x that; the newest always). Reopening the app appends; Clear in
the log viewer archives the file instead of erasing it.
"""
import datetime
import errno
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))   # real path: requested files are compared with it
TOOLS = os.path.join(os.path.dirname(ROOT), 'tools')   # tools/alpha.py: Report a problem while the helper is down (helper_down)
MAX_BODY = 64 * 1024 * 1024
LOG_TAIL = 4 * 1024 * 1024
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css', '.json': 'application/json',
         '.md': 'text/plain; charset=utf-8', '.scr': 'application/octet-stream', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2', '.jpg': 'image/jpeg',
         '.ico': 'image/x-icon', '.txt': 'text/plain; charset=utf-8'}
HELPER_TIMEOUT = 15 * 60          # a Save waits for the receiving cards (up to 10 min)
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # the helper on 127.0.0.1: never through a (system) proxy
HELPER_RX = re.compile(r'^api/(hw|unico|coex|rcv)/')
MVR_NAME = re.compile(r'^[A-Za-z0-9_.-]{1,64}$')
MVR_APP = re.compile(r'^[A-Za-z0-9_.-]{1,64}(/[A-Za-z0-9_.-]{1,64}){0,3}$')   # app, or a path before it (a proxy on the H)
MVR_LOOPBACK = os.environ.get('OPENNOVA_TEST_MVR_LOOPBACK') == '1'   # tests only (tools/test_mvr_relay.py): a stand-in card on this computer


def mvr_ip(v):
    """A literal IP on the local network (private / link-local, not this computer), or ValueError."""
    import ipaddress
    try: ip = ipaddress.ip_address(v)
    except ValueError: raise ValueError('the MVR card\u2019s address must be an IP (MVR tab \u25b8 Setup)')
    if (ip.is_loopback and not MVR_LOOPBACK) or not (ip.is_private or ip.is_link_local or ip.is_loopback): raise ValueError('the MVR card must be on the local network (%s isn\u2019t)' % ip)
    return str(ip)


def mvr_target(q):
    """(host, port, path) of an MVR card's HTTP-FLV stream from the query, or ValueError: a literal IP on the local network
    only (private / link-local, not this computer), so the relay can't be pointed anywhere else."""
    import ipaddress
    one = lambda k, d='': (q.get(k) or [d])[0].strip()
    try: ip = ipaddress.ip_address(one('host'))
    except ValueError: raise ValueError('the MVR card\u2019s address must be an IP (MVR tab \u25b8 Setup)')
    if (ip.is_loopback and not MVR_LOOPBACK) or not (ip.is_private or ip.is_link_local or ip.is_loopback): raise ValueError('the MVR card must be on the local network (%s isn\u2019t)' % ip)
    try: port = int(one('port', '8000'))
    except ValueError: port = 0
    if not 0 < port < 65536: raise ValueError('bad port')
    app, stream = one('app', 'echo'), one('stream')
    if not MVR_APP.match(app) or not MVR_NAME.match(stream) or '..' in app + stream: raise ValueError('bad app / stream name')
    return str(ip), port, '/%s/%s.flv' % (app, stream)
TS_RX = re.compile(r'^\{\s*"timestamp"\s*:\s*"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})"')
ID_RX = re.compile(r'^[a-z0-9]{1,32}$')
REMOVED_RX = re.compile(r'_([a-z0-9]{1,32})(?:_\d{8}_\d{6})?$')   # <name>_<id>[_<stamp>] in projects/removed/
REMOVED_FILE_RX = re.compile(r'^[A-Za-z0-9 _.-]{1,120}$')
PRIVATE_TOP = ('data', 'data-home')        # folders beside the app's files that are never served: the projects and logs have their own /api/ routes
ERR_ENDED_MAX, ERR_GONE_MAX = 500, 1000     # kept monitor errors: every open one + the newest 500 ended; cleared alarm-log times


def ms_now():
    return int(time.time() * 1000)


def clean_name(s):
    return re.sub(r'[\x00-\x1f\x7f]', '', s or '').strip()[:120]


def file_name(s):               # a project name as part of a file name (removed/)
    return re.sub(r'[^A-Za-z0-9 _.-]', '_', s).strip(' .')[:60].strip(' .') or 'project'


def read_int(path):
    try:
        with open(path, encoding='utf-8-sig') as f: return int(f.read().strip() or 0)
    except (OSError, ValueError): return 0


def name_in(path):              # the "name" a project file carries ('' if none / unreadable)
    return meta_in(path)[0]


def mode_of(o):                 # a project's workspace (see the top): its "mode", else from its processors' links
    if not isinstance(o, dict): return 'online'
    if o.get('mode') in ('online', 'offline'): return o['mode']
    devs = [d for d in (o.get('devices') if isinstance(o.get('devices'), list) else []) if isinstance(d, dict)]
    if any(isinstance(d.get('hw'), dict) and d['hw'].get('kind') != 'offline' for d in devs): return 'online'
    return 'offline' if devs else 'online'


class CutBody(Exception):
    """The browser went away (or the network dropped) before the whole request body arrived: nothing of it is used."""


def is_project(data):           # a whole project: a JSON object (a cut-off or empty save is not one)
    try: return isinstance(json.loads(data.decode('utf-8-sig')), dict)
    except (ValueError, RecursionError): return False


def mode_in(data):              # the workspace of a project sent as bytes
    try: return mode_of(json.loads(data.decode('utf-8-sig')))
    except ValueError: return 'online'


def meta_in(path):              # (name, workspace) of a project file (('', 'online') if unreadable)
    try:
        with open(path, encoding='utf-8-sig') as f: o = json.load(f)
    except (OSError, ValueError): return '', 'online'
    return (clean_name(o['name']) if isinstance(o, dict) and isinstance(o.get('name'), str) else ''), mode_of(o)


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def errors_merge(doc, ch):
    # One browser's changes into the kept errors: records set / cleared (null) by key, cleared alarm-log times (newest
    # wins), counter baselines; then the cap (every open error, the newest ended ones). Returns [set, cleared].
    n = [0, 0]
    for part in ('held', 'base'):
        for k, v in (ch.get(part) if isinstance(ch.get(part), dict) else {}).items():
            if len(k) > 400: continue
            if isinstance(v, dict): doc[part][k] = v; n[0] += part == 'held'
            elif v is None and k in doc[part]: del doc[part][k]; n[1] += part == 'held'
    for k, v in (ch.get('gone') if isinstance(ch.get('gone'), dict) else {}).items():
        if num(v) and len(k) <= 400: doc['gone'][k] = max(num(doc['gone'].get(k)), v)
    ended = [k for k, r in doc['held'].items() if isinstance(r, dict) and num(r.get('ended'))]
    if len(ended) > ERR_ENDED_MAX:
        for k in sorted(ended, key=lambda k: -num(doc['held'][k].get('ended')))[ERR_ENDED_MAX:]: del doc['held'][k]
    if len(doc['gone']) > ERR_GONE_MAX:
        for k in sorted(doc['gone'], key=lambda k: -num(doc['gone'][k]))[ERR_GONE_MAX:]: del doc['gone'][k]
    doc['rev'] += 1
    return n


class Server:
    def __init__(self, port, data_dir, log_max_mb, helper_port, local_only):
        self.port, self.helper_port, self.local_only = port, helper_port, local_only
        self.data = os.path.abspath(data_dir or os.path.join(ROOT, 'data'))
        os.makedirs(self.data, exist_ok=True)
        self.log_dir = os.path.join(self.data, 'logs'); os.makedirs(self.log_dir, exist_ok=True)
        self.log_file = os.path.join(self.log_dir, 'open_nova.log')
        self.log_max = int(log_max_mb * 1024 * 1024)
        self.log_lock, self.proj_lock, self.sse_lock = threading.Lock(), threading.Lock(), threading.Lock()
        self.sse = []                 # one queue per open live-update connection
        self.pdir = os.path.join(self.data, 'projects'); self.idxf = os.path.join(self.pdir, 'index.json')
        self.idx, self.revs = {'current': '', 'projects': []}, {}
        self.load_projects()

    # ---------------------------------------------------------------- project list
    def pfile(self, pid, ext='.json'): return os.path.join(self.pdir, pid + ext)

    def entry(self, pid):
        for p in self.idx['projects']:
            if p['id'] == pid: return p
        return None

    def new_id(self):
        while True:
            pid = os.urandom(4).hex()
            if not self.entry(pid) and not os.path.exists(self.pfile(pid)): return pid

    def add_entry(self, pid, name, mode='online'):
        n = ms_now(); e = {'id': pid, 'name': name or 'Project %d' % (len(self.idx['projects']) + 1), 'created': n, 'opened': n, 'mode': mode}
        self.idx['projects'].append(e); return e

    def latest(self, mode=None):        # the most recently opened project's id (of that workspace when it has one; '' if none)
        ps = [p for p in self.idx['projects'] if p['mode'] == mode] or self.idx['projects']
        return max(ps, key=lambda p: p['opened'])['id'] if ps else ''

    def write_idx(self):
        tmp = self.idxf + '.tmp'
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f: json.dump(self.idx, f, ensure_ascii=False, separators=(',', ':'))
        os.replace(tmp, self.idxf)

    def write_file(self, path, data):   # the old file stays whole until the new one is on the disk (a crash or a power cut in between)
        tmp = path + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(data); f.flush()
            try: os.fsync(f.fileno())
            except OSError: pass         # a drive that can't: as before
        os.replace(tmp, path)

    def load_projects(self):
        # The index; project files it doesn't know (index lost, or copied in) are added back; an old single project.json
        # is moved in as one more project. Entries whose file is gone are dropped. Nothing is ever deleted here.
        os.makedirs(self.pdir, exist_ok=True)
        if os.path.exists(self.idxf):
            try:
                with open(self.idxf, encoding='utf-8-sig') as f: x = json.load(f)
                for p in x.get('projects') or []:
                    if isinstance(p, dict) and ID_RX.match(str(p.get('id', ''))) and not self.entry(p['id']):
                        self.idx['projects'].append({'id': p['id'], 'name': clean_name(str(p.get('name') or '')) or p['id'],
                                                     'created': int(p.get('created') or 0), 'opened': int(p.get('opened') or 0),
                                                     'mode': p.get('mode') if p.get('mode') in ('online', 'offline') else ''})
                self.idx['current'] = str(x.get('current') or '')
            except (OSError, ValueError, TypeError, AttributeError) as e:
                self.log('projects_index_unreadable', {'file': self.idxf, 'error': str(e)})
        for p in list(self.idx['projects']):
            if not os.path.exists(self.pfile(p['id'])):
                self.idx['projects'].remove(p); self.log('project_missing', {'id': p['id'], 'name': p['name']})
        for f in sorted(os.listdir(self.pdir)):
            pid = f[:-5]
            if f.endswith('.json') and f != 'index.json' and ID_RX.match(pid) and not self.entry(pid):
                nm, md = meta_in(self.pfile(pid))
                e = self.add_entry(pid, nm, md); self.log('project_found', {'id': pid, 'name': e['name'], 'mode': md})
        legacy = os.path.join(self.data, 'project.json')
        if os.path.exists(legacy):           # the single shared project of earlier versions
            pid, lrev = self.new_id(), os.path.join(self.data, 'project.rev')
            (name, md), rev = meta_in(legacy), read_int(lrev)
            os.replace(legacy, self.pfile(pid))
            if os.path.exists(lrev): os.replace(lrev, self.pfile(pid, '.rev'))
            else:
                with open(self.pfile(pid, '.rev'), 'w', encoding='utf-8') as f: f.write(str(rev))
            e = self.add_entry(pid, name, md)
            if not self.entry(self.idx['current']): self.idx['current'] = pid
            self.log('projects_migrated', {'from': legacy, 'id': pid, 'name': e['name'], 'rev': rev})
        for p in self.idx['projects']:       # projects of before the workspaces: online or offline from their content
            if not p['mode']:
                p['mode'] = meta_in(self.pfile(p['id']))[1]; self.log('project_workspace', {'id': p['id'], 'name': p['name'], 'mode': p['mode'], 'why': 'from its content'})
        if not self.entry(self.idx['current']): self.idx['current'] = self.latest()
        for p in self.idx['projects']: self.revs[p['id']] = read_int(self.pfile(p['id'], '.rev'))
        self.write_idx()

    def listing(self):
        with self.proj_lock:
            out = []
            for p in self.idx['projects']:
                try: st = os.stat(self.pfile(p['id'])); size, mod = st.st_size, int(st.st_mtime * 1000)
                except OSError: size, mod = 0, 0
                out.append({'id': p['id'], 'name': p['name'], 'rev': self.revs.get(p['id'], 0), 'bytes': size, 'modified': mod, 'opened': p['opened'], 'mode': p['mode']})
            return {'current': self.idx['current'], 'projects': out}

    def removed(self):                  # projects/removed/: [{file (no .json), id, name, bytes, modified, mode}], newest first
        rdir, out = os.path.join(self.pdir, 'removed'), []
        if os.path.isdir(rdir):
            for f in os.listdir(rdir):
                if not f.endswith('.json'): continue
                p = os.path.join(rdir, f); m = REMOVED_RX.search(f[:-5])
                try: st = os.stat(p)
                except OSError: continue
                nm, md = meta_in(p)
                out.append({'file': f[:-5], 'id': m.group(1) if m else '', 'name': nm or f[:-5], 'bytes': st.st_size, 'modified': int(st.st_mtime * 1000), 'mode': md})
        out.sort(key=lambda r: -r['modified'])
        return {'removed': out}

    def errors_read(self, pid):         # <id>.errors.json (empty when none / unreadable)
        doc = {'rev': 0, 'held': {}, 'gone': {}, 'base': {}}
        try:
            with open(self.pfile(pid, '.errors.json'), encoding='utf-8-sig') as f: x = json.load(f)
            if isinstance(x, dict):
                doc['rev'] = int(num(x.get('rev')))
                for k in ('held', 'gone', 'base'):
                    if isinstance(x.get(k), dict): doc[k] = x[k]
        except (OSError, ValueError): pass
        return doc

    # ---------------------------------------------------------------- log
    @staticmethod
    def now():
        return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:23]

    def archives(self):
        ms = (re.match(r'^open_nova_(\d{8}_\d{6})(?:_(\d+))?\.log$', f) for f in os.listdir(self.log_dir))
        return [m.group(0) for m in sorted((m for m in ms if m), key=lambda m: (m.group(1), int(m.group(2) or 0)))]   # oldest first (_10 after _9)

    def archive_log(self):
        """The current log file becomes open_nova_<stamp>.log (never overwriting one); then the oldest archives go while
        all of them together pass 2 x log_max (the newest is always kept). By size, not count, so a few Clears can't
        push a full 20 MB archive out (as serve.ps1). Call with log_lock held."""
        if not (os.path.exists(self.log_file) and os.path.getsize(self.log_file) > 0): return
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        same = [int(m.group(1) or 0) for m in (re.match(r'^open_nova_%s(?:_(\d+))?\.log$' % stamp, n) for n in os.listdir(self.log_dir)) if m]
        # past the highest number this second (a pruned name is never reused, so the newest always sorts last)
        os.replace(self.log_file, os.path.join(self.log_dir, 'open_nova_%s_%d.log' % (stamp, max(same) + 1) if same else 'open_nova_%s.log' % stamp))
        total = 0
        for i, old in enumerate(reversed(self.archives())):    # newest first
            p = os.path.join(self.log_dir, old)
            try:
                total += os.path.getsize(p)
                if i and total > 2 * self.log_max: os.remove(p)
            except OSError: pass

    def add_lines(self, lines):
        with self.log_lock:
            try:
                if os.path.exists(self.log_file) and os.path.getsize(self.log_file) > self.log_max: self.archive_log()
            except OSError: pass
            try:
                with open(self.log_file, 'a', encoding='utf-8', newline='\n') as f: f.write('\n'.join(lines) + '\n')
            except OSError: pass

    def log(self, action, details=None, source='server'):
        try:
            line = '{"timestamp":"%s","source":%s,"action":%s,"details":%s}' % (
                self.now(), json.dumps(source), json.dumps(action), json.dumps(details if details is not None else {}, ensure_ascii=False, separators=(',', ':')))
            self.add_lines([line.replace('\r', '').replace('\n', '')])
        except (TypeError, ValueError): pass

    def read_log(self, mx, needle, since, until, filtered):
        out, matched = [], 0
        if os.path.exists(self.log_file):
            with open(self.log_file, 'rb') as f:
                skip = False
                if not filtered and os.path.getsize(self.log_file) > LOG_TAIL: f.seek(-LOG_TAIL, 2); skip = True
                lo = needle.lower() if needle else ''
                for i, raw in enumerate(f):
                    if skip and i == 0: continue             # partial first line
                    l = raw.decode('utf-8', 'replace').rstrip('\r\n')
                    if not l or (lo and lo not in l.lower()): continue
                    if since or until:
                        if l.startswith('{"timestamp":"') and len(l) >= 38: ts = l[14:37]
                        else:
                            m = TS_RX.match(l[:60])
                            if not m: continue
                            ts = m.group(1)
                        if since and ts < since: continue
                        if until and ts > until: continue
                    matched += 1; out.append(l)
                    if len(out) > mx: out.pop(0)
        return out, matched

    # ---------------------------------------------------------------- live updates
    def event(self, data):
        with self.sse_lock:
            for q in list(self.sse): q.put(data)

    def pinger(self):
        while True:
            time.sleep(15); self.event(None)


def log_stamp(ms):
    try: return datetime.datetime.fromtimestamp(int(ms) / 1000.0).strftime('%Y-%m-%d %H:%M:%S.%f')[:23]
    except (TypeError, ValueError, OverflowError, OSError): return ''


def reveal(path):
    if sys.platform == 'win32': subprocess.Popen(['explorer', path])
    elif sys.platform == 'darwin': subprocess.Popen(['open', path])
    else: subprocess.Popen(['xdg-open', path])


def public_version(data):
    """version.json as browsers get it: without the reports' upload link (the app only shows its host, from the helper's
    /api/hw/alpha/state; the helper reads the file itself to send) and the unlock hashes (from the same state)."""
    try: v = json.loads(data.decode('utf-8-sig'))
    except ValueError: return b'{}'
    if isinstance(v, dict):
        for k in ('reportUpload', 'unlock'): v.pop(k, None)
    return (json.dumps(v, indent=1, ensure_ascii=False) + '\n').encode('utf-8')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    S = None                           # the Server

    def log_message(self, fmt, *args): pass

    def reply(self, code, ctype=None, body=b'', extra=None):
        self.send_response(code)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        if ctype: self.send_header('Content-Type', ctype)
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers()
        if body and self.command != 'HEAD': self.wfile.write(body)
        self.close_connection = True

    def json_reply(self, code, obj):
        self.reply(code, 'application/json; charset=utf-8', json.dumps(obj, ensure_ascii=False).encode('utf-8'))

    def ip(self):
        a = self.client_address[0]
        return a[7:] if a.startswith('::ffff:') else a

    def is_local(self):
        a = self.ip(); return a.startswith('127.') or a == '::1'

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > MAX_BODY: raise ValueError('too large')
        data = self.rfile.read(n) if n > 0 else b''
        if len(data) < n: raise CutBody('%d of %d bytes arrived' % (len(data), n))
        return data

    def stream(self, code, ctype, f, n, extra=None):
        """n bytes of the open file / answer f, piece by piece (a report's .zip can be hundreds of MB). Past the headers
        nothing else can be said: when f ends early the connection is closed, and the browser sees a failed download."""
        self.send_response(code)
        for k, v in dict({'Content-Length': str(n), 'Cache-Control': 'no-store', 'Connection': 'close', 'Content-Type': ctype}, **(extra or {})).items(): self.send_header(k, v)
        self.end_headers(); self.close_connection = True
        try:
            while n > 0 and self.command != 'HEAD':
                b = f.read(min(n, 1 << 18))
                if not b: raise OSError('%d bytes missing' % n)
                self.wfile.write(b); n -= len(b)
        except Exception as e:  # noqa: BLE001 - the browser cancelled, or the helper stopped
            self.S.log('download_cut', {'path': self.path.split('?')[0], 'error': '%s: %s' % (type(e).__name__, e), 'ip': self.ip()})

    def do_GET(self): self.route()
    def do_HEAD(self): self.route()
    def do_POST(self): self.route()
    def do_PUT(self): self.route()
    def do_DELETE(self): self.route()

    def route(self):
        S = self.S
        try:
            if int(self.headers.get('Content-Length') or 0) > MAX_BODY: return self.reply(413)
            u = urlsplit(self.path); rel = unquote(u.path).lstrip('/') or 'index.html'
            m = self.command
            if HELPER_RX.match(rel): return self.helper(rel)
            if rel == 'api/mvr/flv' and m == 'GET': return self.mvr(parse_qs(u.query))
            if rel == 'api/mvr/find' and m == 'GET': return self.mvr_find(parse_qs(u.query))
            if rel == 'api/log' and m == 'POST': return self.client_log()
            if rel == 'api/logs' and m == 'GET': return self.logs(parse_qs(u.query))
            if rel == 'api/logs' and m == 'DELETE':
                if not self.is_local(): return self.reply(403)
                with S.log_lock:      # Clear starts a new file; the old one is archived, never erased (alpha testers' history)
                    try: S.archive_log()
                    except OSError: pass
                S.log('logs_cleared', {'ip': self.ip()}); return self.reply(204)
            if rel == 'api/logs/reveal' and m == 'POST':
                if not self.is_local(): return self.reply(403)
                reveal(S.log_dir); return self.reply(204)
            if rel == 'api/events' and m == 'GET': return self.events()
            if rel == 'api/project' and m == 'GET':
                with S.proj_lock:
                    pid = S.idx['current']; hdr = {'X-Rev': str(S.revs.get(pid, 0)), 'X-Project': pid}
                    if not pid or not os.path.exists(S.pfile(pid)): return self.reply(404, 'text/plain', b'', hdr)
                    with open(S.pfile(pid), 'rb') as f: data = f.read()
                return self.reply(200, 'application/json', data, hdr)
            if rel == 'api/project' and m == 'PUT': return self.save_project()
            if rel == 'api/projects' and m == 'GET': return self.json_reply(200, S.listing())
            if rel == 'api/projects/removed' and m == 'GET':
                with S.proj_lock: return self.json_reply(200, S.removed())
            if rel.startswith('api/projects/') and m == 'POST': return self.project_action(rel[13:], parse_qs(u.query))
            if rel == 'api/errors' and m in ('GET', 'POST'): return self.errors(m, parse_qs(u.query))
            if rel == 'api/preview' and m in ('GET', 'PUT'): return self.preview(m, parse_qs(u.query))
            path = os.path.realpath(os.path.join(ROOT, rel))
            inside = path == ROOT or path.startswith(ROOT + os.sep)
            if m == 'PUT' and rel.startswith('out/'):          # test hook: this computer only
                if not self.is_local() or not path.startswith(os.path.join(ROOT, 'out') + os.sep): return self.reply(403)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                data = self.body()
                with open(path, 'wb') as f: f.write(data)
                return self.reply(204)
            if m in ('GET', 'HEAD') and inside and os.path.isfile(path) and not self.private(path):
                ext = os.path.splitext(path)[1].lower()
                with open(path, 'rb') as f: data = f.read()
                if os.path.samefile(path, os.path.join(ROOT, 'version.json')): data = public_version(data)
                return self.reply(200, TYPES.get(ext, 'application/octet-stream'), data)
            if rel.startswith('api/'): S.log('api_not_found', {'method': m, 'path': '/' + rel, 'ip': self.ip()})
            return self.reply(404, 'text/plain', b'Not found')
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except CutBody as e:
            S.log('request_cut', {'method': self.command, 'path': self.path.split('?')[0], 'error': str(e), 'ip': self.ip()})
            try: self.reply(400, 'text/plain', b'the request was cut off')
            except OSError: pass
        except Exception as e:  # noqa: BLE001 - one bad request must never stop the server
            S.log('http_error', {'status': 500, 'method': self.command, 'path': self.path.split('?')[0], 'error': str(e), 'ip': self.ip()})
            try: self.reply(500, 'text/plain', str(e).encode('utf-8', 'replace'))
            except OSError: pass

    def private(self, path):   # the data folder (projects, logs), wherever it is, and its usual names beside the app's files
        top = os.path.relpath(path, ROOT).split(os.sep)[0].lower()
        return top in PRIVATE_TOP or os.path.normcase(path).startswith(os.path.normcase(os.path.realpath(self.S.data)) + os.sep)

    # ---------------------------------------------------------------- an H MVR card's stream, relayed (app-mvr.js)
    def mvr(self, q):
        """GET /api/mvr/flv?host=&port=&app=&stream=[&probe=1]: the MVR card's HTTP-FLV stream (ZLMediaKit,
        http://<card>:<port>/<app>/<stream>.flv; the user's ffplay test, 2026-12-30), passed on as it comes, so the page plays it
        from its own address (Safari on a Mac refused every straight connection to the card, 2026-12-31). probe=1: only
        whether the card answers -> {"ok"} / {"ok": false, "error"}. Only cards on the local network, only the app's own page.
        Read-only: it only receives video."""
        S = self.S
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + (self.headers.get('Host') or ''):
            S.log('mvr_relay_refused', {'ip': self.ip(), 'origin': origin})
            return self.json_reply(403, {'ok': False, 'error': 'refused: not the app\'s own page'})
        probe = (q.get('probe') or [''])[0] == '1'
        try: host, port, path = mvr_target(q)
        except ValueError as e: return self.json_reply(200 if probe else 400, {'ok': False, 'error': str(e)})
        import http.client
        t0, where = time.time(), '%s:%d' % (host, port)
        try:
            c = http.client.HTTPConnection(host, port, timeout=4)
            c.request('GET', path, headers={'User-Agent': 'Open Nova'}); r = c.getresponse()
        except (OSError, http.client.HTTPException) as e:
            why = 'the MVR card at %s didn\u2019t answer (%s)' % (where, e)
            S.log('mvr_relay', {'event': 'failed', 'card': where, 'path': path, 'error': str(e), 'ip': self.ip()})
            return self.json_reply(200 if probe else 502, {'ok': False, 'error': why})
        if r.status != 200:
            c.close()
            S.log('mvr_relay', {'event': 'failed', 'card': where, 'path': path, 'status': r.status, 'ip': self.ip()})
            return self.json_reply(200 if probe else 502, {'ok': False, 'error': 'the MVR card answered HTTP %d for %s (stream name?)' % (r.status, path)})
        if probe:
            c.close(); return self.json_reply(200, {'ok': True, 'type': r.getheader('Content-Type') or ''})
        S.log('mvr_relay', {'event': 'open', 'card': where, 'path': path, 'ip': self.ip()})
        self.send_response(200)
        for k, v in (('Content-Type', 'video/x-flv'), ('Cache-Control', 'no-store'), ('Connection', 'close')): self.send_header(k, v)
        self.end_headers(); self.close_connection = True
        n, why = 0, 'the card ended it'
        try:
            c.sock.settimeout(10)
            while True:
                b = r.read1(65536)
                if not b: break
                self.wfile.write(b); n += len(b)
        except Exception as e:  # noqa: BLE001 - the browser stopped watching, or the card went away
            why = '%s: %s' % (type(e).__name__, e)
        finally:
            c.close()
            S.log('mvr_relay', {'event': 'closed', 'card': where, 'path': path, 'bytes': n, 's': round(time.time() - t0, 1), 'why': why})

    def mvr_find(self, q):
        """GET /api/mvr/find?h=<the H>&mvr=<its MVR card>&app=&stream=: where the MVR stream is (user, 2026-12-31: the H's own
        Multiviewer page plays it while <card>:8000 refused the relay). Asks for <app>/<stream>.flv on both addresses and the
        usual ports, and reads the H's web page and its scripts for the stream addresses they build. Read-only; local network
        only. -> {"ok", "tried": [{"url", "result"}], "found": [url], "hints": [text]}"""
        import http.client
        S = self.S
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + (self.headers.get('Host') or ''): return self.json_reply(403, {'ok': False, 'error': 'refused: not the app\'s own page'})
        one = lambda k, d='': (q.get(k) or [d])[0].strip()
        hosts = []
        for k in ('mvr', 'h'):
            try: hosts.append(mvr_ip(one(k)))
            except ValueError: pass
        app, stream = one('app', 'echo'), one('stream', 'stream.live')
        if not hosts or not MVR_APP.match(app) or not MVR_NAME.match(stream): return self.json_reply(400, {'ok': False, 'error': 'no address to look at'})
        hosts = list(dict.fromkeys(hosts))
        tried, found, lock = [], [], threading.Lock()
        def ask(host, port, path):
            url = 'http://%s:%d%s' % (host, port, path)
            try:
                c = http.client.HTTPConnection(host, port, timeout=1.5); c.request('GET', path, headers={'User-Agent': 'Open Nova'}); r = c.getresponse()
                res = 'HTTP %d %s' % (r.status, r.getheader('Content-Type') or ''); ok = r.status == 200 and 'flv' in (r.getheader('Content-Type') or '').lower() or (r.status == 200 and r.read(3) == b'FLV')
                c.close()
            except (OSError, http.client.HTTPException) as e:
                res, ok = type(e).__name__ + (': ' + str(e) if str(e) else ''), False
            with lock:
                tried.append({'url': url, 'result': res})
                if ok: found.append(url)
        jobs = []
        for host in hosts:
            extra = [int(x) for x in one('ports').split(',') if x.strip().isdigit() and 0 < int(x) < 65536][:4]   # more ports to try (tests)
            for port in list(dict.fromkeys([8000, 80, 8080, 8001, 8088, 8888, 1985, 9000] + extra)):
                for pre in ('', '/mvr', '/zlm', '/live'):
                    if pre and port not in (80, 8080): continue
                    jobs.append(threading.Thread(target=ask, args=(host, port, '%s/%s/%s.flv' % (pre, app, stream)), daemon=True))
        for t in jobs: t.start()
        for t in jobs: t.join(6)
        hints = []
        try: h = mvr_ip(one('h'))
        except ValueError: h = None
        if h:   # the H's own web page: the stream addresses its scripts build
            def get(path, cap):
                try:
                    c = http.client.HTTPConnection(h, int(one('webport', '80')) if one('webport', '80').isdigit() else 80, timeout=3); c.request('GET', path, headers={'User-Agent': 'Open Nova'}); r = c.getresponse()
                    b = r.read(cap) if r.status == 200 else b''; c.close(); return b.decode('utf-8', 'replace')
                except (OSError, http.client.HTTPException): return ''
            page = get('/', 1 << 20)
            srcs = list(dict.fromkeys(re.findall(r'src=["\']([^"\']+\.js)["\']', page)))[:8]
            rx = re.compile(r'.{0,90}(?:\.flv|stream\.live|stream0|:8000|ws://|wss://|zlmediakit|/index/api/|getMediaList|echo/).{0,90}', re.I)
            seen = set()
            for src in [None] + srcs:
                text = page if src is None else get(src if src.startswith('/') else '/' + src.lstrip('./'), 16 << 20)
                for m in rx.finditer(text):
                    t = m.group(0).strip()
                    if t not in seen and len(hints) < 40: seen.add(t); hints.append(('(page) ' if src is None else src.split('/')[-1] + ': ') + t)
        tried.sort(key=lambda x: x['url'])
        S.log('mvr_find', {'hosts': hosts, 'found': found, 'tried': ['%s %s' % (x['url'], x['result']) for x in tried][:60], 'hints': hints[:40], 'ip': self.ip()})
        return self.json_reply(200, {'ok': True, 'found': found, 'tried': tried, 'hints': hints})

    # ---------------------------------------------------------------- hardware helper pass-through
    def helper(self, rel):
        S = self.S
        # Only the app's own page may drive the hardware: a browser always sends Origin on a POST, another site's page
        # would carry its own origin, and a JSON body can't be sent cross-site without a preflight (never granted here).
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + (self.headers.get('Host') or ''):
            S.log('helper_refused', {'ip': self.ip(), 'path': rel, 'origin': origin})
            return self.json_reply(403, {'ok': False, 'error': 'refused: not the app\'s own page'})
        if self.command == 'POST' and not (self.headers.get('Content-Type') or '').startswith('application/json'):
            return self.json_reply(415, {'ok': False, 'error': 'JSON only'})
        data = self.body() if self.command in ('POST', 'PUT') else None
        q = urlsplit(self.path).query   # downloads carry their name in the query (diagnostics)
        req = urllib.request.Request('http://127.0.0.1:%d/%s%s' % (S.helper_port, rel, '?' + q if q else ''), data=data, method=self.command)
        if data is not None: req.add_header('Content-Type', 'application/json')
        try:
            with LOCAL.open(req, timeout=HELPER_TIMEOUT) as r:
                cd = r.headers.get('Content-Disposition')
                if cd and (r.headers.get('Content-Length') or '').isdigit():   # a download: passed on as it comes, with its name
                    return self.stream(r.status, r.headers.get('Content-Type') or 'application/octet-stream', r, int(r.headers['Content-Length']), {'Content-Disposition': cd})
                return self.reply(r.status, 'application/json', r.read())
        except urllib.error.HTTPError as e:
            return self.reply(e.code, 'application/json', e.read())
        except socket.timeout:
            why = 'the hardware helper didn\'t answer within %d minutes (it may still be working)' % (HELPER_TIMEOUT // 60)
        except (urllib.error.URLError, OSError) as e:
            why = 'the hardware helper is not running (%s)' % str(getattr(e, 'reason', e)).replace('"', "'")
            try:
                done = self.helper_down(rel, data, why)
                if done is not None: return done
            except Exception as e2:  # noqa: BLE001 - the plain "not running" answer below
                S.log('helper_down_error', {'path': rel, 'error': '%s: %s' % (type(e2).__name__, e2)})
        return self.json_reply(502, {'ok': False, 'error': why})

    def helper_down(self, rel, data, why):
        """The helper isn't running: Help > Report a problem still works (tools/alpha.py run here: what this server can
        collect, the helper's part said to be missing), with the alpha's state, Show in folder and the download. None =
        nothing to do here (the caller answers 502)."""
        m = self.command
        if rel not in ('api/hw/report', 'api/hw/report/upload', 'api/hw/report/upload-status', 'api/hw/alpha/state', 'api/hw/alpha/set', 'api/hw/alpha/reveal') and not rel.startswith('api/hw/report/download'): return None
        if not os.path.isdir(TOOLS): return None
        if TOOLS not in sys.path: sys.path.insert(0, TOOLS)
        import alpha
        body = json.loads(data.decode('utf-8-sig') or '{}') if data else {}
        if rel == 'api/hw/alpha/state' and m == 'POST': return self.json_reply(200, dict(alpha.state(), helperDown=why))
        if rel == 'api/hw/alpha/set' and m == 'POST': return self.json_reply(200, dict(alpha.set_settings(body), helperDown=why))
        if rel == 'api/hw/report' and m == 'POST':
            self.S.log('report_without_helper', {'why': why})
            return self.json_reply(200, alpha.build_report(dict(body, helperDown=why)))
        if rel == 'api/hw/report/upload' and m == 'POST':   # Send report while the helper is down: the app server uploads it
            try: return self.json_reply(200, alpha.upload_report(str(body.get('name') or '')))
            except KeyError as e: return self.json_reply(404, {'ok': False, 'error': str(e)})
        if rel == 'api/hw/report/upload-status' and m == 'POST': return self.json_reply(200, alpha.upload_status())
        if rel == 'api/hw/alpha/reveal' and m == 'POST':
            if not self.is_local(): return self.json_reply(403, {'ok': False, 'error': 'only on the computer running Open Nova'})
            try: path = alpha.report_path(body['name']) if body.get('name') else alpha.report_dir()
            except KeyError as e: return self.json_reply(404, {'ok': False, 'error': str(e)})
            alpha.reveal(path); return self.json_reply(200, {'ok': True, 'path': path})
        if rel.startswith('api/hw/report/download') and m == 'GET':
            try: path = alpha.report_path((parse_qs(urlsplit(self.path).query).get('name') or [''])[0])
            except KeyError as e: return self.json_reply(404, {'ok': False, 'error': str(e)})
            with open(path, 'rb') as f:
                self.stream(200, 'application/zip', f, os.fstat(f.fileno()).st_size, {'Content-Disposition': 'attachment; filename="%s"' % os.path.basename(path)})
            return True
        return None

    # ---------------------------------------------------------------- logs
    def client_log(self):
        S = self.S
        prefix = '{"timestamp":"%s","source":"client","ip":"%s",' % (S.now(), self.ip())
        text = self.body().decode('utf-8', 'replace').lstrip('\ufeff')
        out, n = [], 0
        for ln in text.split('\n'):
            ln = ln.replace('\r', '').strip()
            if not ln: continue
            n += 1
            if n > 500: break
            if len(ln) > 65536 or not ln.startswith('{') or not ln.endswith('}'): continue
            rest = ln[1:]
            out.append(prefix.rstrip(',') + '}' if rest.strip() == '}' else prefix + rest)
        if out: S.add_lines(out)
        return self.reply(204)

    def logs(self, q):
        S = self.S
        g = lambda k: (q.get(k) or [''])[0]
        try: mx = max(1, min(20000, int(g('lines'))))
        except ValueError: mx = 500
        since, until, needle = log_stamp(g('since')) if g('since') else '', log_stamp(g('until')) if g('until') else '', g('q')
        filtered = bool(since or until or needle)
        lines, matched = S.read_log(mx, needle, since, until, filtered)
        return self.json_reply(200, {'lines': lines, 'file_size_bytes': os.path.getsize(S.log_file) if os.path.exists(S.log_file) else 0,
                                     'file_path': S.log_file, 'dir_path': S.log_dir, 'archive_count': len(S.archives()),
                                     'matched_count': matched, 'returned_count': len(lines), 'filtered': filtered})

    # ---------------------------------------------------------------- project + live updates
    def save_project(self):
        # The server's copy is the project; the latest save wins and every other browser is told. A save names its
        # project (X-Project), so one that arrives after another browser switched projects still lands where it belongs.
        S = self.S
        data = self.body()
        frm = re.sub(r'[^A-Za-z0-9_-]', '', self.headers.get('X-Client') or '')
        if not is_project(data):   # never over the good one: no new revision, nobody told; the browser says so and tries again
            S.log('project_save_refused', {'why': 'not a whole project (%d bytes)' % len(data), 'from': frm, 'ip': self.ip()})
            return self.reply(400, 'text/plain', b'the project must be a JSON object')
        want, name = (self.headers.get('X-Project') or '').strip(), clean_name(unquote(self.headers.get('X-Project-Name') or ''))
        mode = self.headers.get('X-Project-Mode') if self.headers.get('X-Project-Mode') in ('online', 'offline') else ''
        with S.proj_lock:
            if want and not S.entry(want):
                S.log('project_save_refused', {'project': want[:40], 'why': 'no such project (removed?)', 'from': frm, 'ip': self.ip()})
                return self.reply(410, 'text/plain', b'that project was removed', {'X-Project': S.idx['current']})
            pid = want or S.idx['current']
            try:
                if not pid:                      # nothing on the server yet: this becomes the first project
                    pid = S.new_id(); S.add_entry(pid, name, mode or mode_in(data)); S.idx['current'] = pid; S.write_idx()
                S.write_file(S.pfile(pid), data)
                S.revs[pid] = S.revs.get(pid, 0) + 1
                with open(S.pfile(pid, '.rev'), 'w', encoding='utf-8') as f: f.write(str(S.revs[pid]))
                e = S.entry(pid)
                if mode and e['mode'] != mode:   # the app moved it to the other workspace
                    S.log('project_workspace', {'id': pid, 'name': name or e['name'], 'mode': mode, 'was': e['mode'], 'from': frm}); e['mode'] = mode; S.write_idx()
                if name and e['name'] != name: e['name'] = name; S.write_idx()
            except OSError as e:
                S.log('project_save_failed', {'error': str(e), 'project': pid, 'ip': self.ip()}); raise
            rev = S.revs[pid]
        self.reply(200, 'text/plain', b'', {'X-Rev': str(rev), 'X-Project': pid})
        S.log('project_saved', {'rev': rev, 'bytes': len(data), 'project': pid, 'from': frm, 'ip': self.ip()})
        S.event('{"rev":%d,"from":"%s","project":"%s"}' % (rev, frm, pid))

    def project_action(self, act, q):
        # New / Open / Remove: the project every browser is on changes, so every browser is told to switch.
        S = self.S
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + (self.headers.get('Host') or ''):
            S.log('projects_refused', {'ip': self.ip(), 'action': act, 'origin': origin})
            return self.json_reply(403, {'ok': False, 'error': 'refused: not the app\'s own page'})
        g = lambda k: (q.get(k) or [''])[0]
        frm = re.sub(r'[^A-Za-z0-9_-]', '', self.headers.get('X-Client') or '')
        pid, info = g('id').strip(), {}
        data = self.body() if act == 'new' else b''   # before the lock: a slow browser must not hold up the others
        with S.proj_lock:
            e = S.entry(pid) if pid else None
            if act == 'new':
                if not is_project(data): return self.json_reply(400, {'ok': False, 'error': 'the project must be JSON'})
                pid = S.new_id(); S.write_file(S.pfile(pid), data); S.revs[pid] = 1
                with open(S.pfile(pid, '.rev'), 'w', encoding='utf-8') as f: f.write('1')
                md = g('mode') if g('mode') in ('online', 'offline') else mode_in(data)
                e = S.add_entry(pid, clean_name(g('name')), md); S.idx['current'] = pid
                info = {'bytes': len(data)}
            elif act in ('open', 'remove'):
                if not e: return self.json_reply(404, {'ok': False, 'error': 'no such project'})
                if act == 'open': e['opened'] = ms_now(); S.idx['current'] = pid
                else:
                    if len(S.idx['projects']) < 2: return self.json_reply(409, {'ok': False, 'error': 'the only project can\'t be removed'})
                    rdir = os.path.join(S.pdir, 'removed'); os.makedirs(rdir, exist_ok=True)
                    base = os.path.join(rdir, '%s_%s' % (file_name(e['name']), pid))
                    if os.path.exists(base + '.json'): base += '_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
                    os.replace(S.pfile(pid), base + '.json')
                    if os.path.exists(S.pfile(pid, '.rev')): os.replace(S.pfile(pid, '.rev'), base + '.rev')
                    if os.path.exists(S.pfile(pid, '.errors.json')): os.replace(S.pfile(pid, '.errors.json'), base + '.errors')
                    for pf in os.listdir(S.pdir):   # the content-preview pictures go with it
                        if pf.startswith(pid + '.preview.') and pf.endswith('.jpg'): os.replace(os.path.join(S.pdir, pf), base + pf[len(pid):])
                    S.idx['projects'].remove(e); S.revs.pop(pid, None); info = {'moved_to': base + '.json'}
                    if S.idx['current'] == pid: S.idx['current'] = S.latest(e['mode'])
            elif act == 'restore':               # a removed project back into the list (its old id when free), made current
                f = g('file'); rdir = os.path.join(S.pdir, 'removed'); src = os.path.join(rdir, f + '.json')
                if not REMOVED_FILE_RX.match(f) or f in ('.', '..') or not os.path.isfile(src):
                    return self.json_reply(404, {'ok': False, 'error': 'no such removed project'})
                mm = REMOVED_RX.search(f); pid = mm.group(1) if mm else ''
                if not pid or S.entry(pid) or os.path.exists(S.pfile(pid)): pid = S.new_id()
                name, md = meta_in(src); name = name or (f[:mm.start()] if mm else f)
                os.replace(src, S.pfile(pid))
                if os.path.exists(os.path.join(rdir, f + '.rev')): os.replace(os.path.join(rdir, f + '.rev'), S.pfile(pid, '.rev'))
                else:
                    with open(S.pfile(pid, '.rev'), 'w', encoding='utf-8') as fh: fh.write('1')
                S.revs[pid] = read_int(S.pfile(pid, '.rev'))
                if os.path.isfile(os.path.join(rdir, f + '.errors')) and not os.path.exists(S.pfile(pid, '.errors.json')):
                    os.replace(os.path.join(rdir, f + '.errors'), S.pfile(pid, '.errors.json'))
                for pf in os.listdir(rdir):
                    if pf.startswith(f + '.preview.') and pf.endswith('.jpg') and not os.path.exists(S.pfile(pid, pf[len(f):-4] + '.jpg')):
                        os.replace(os.path.join(rdir, pf), S.pfile(pid, pf[len(f):-4] + '.jpg'))
                e = S.add_entry(pid, name, md); S.idx['current'] = pid; info = {'from_file': f + '.json'}
            else:
                return self.json_reply(404, {'ok': False, 'error': 'unknown action'})
            S.write_idx()
            cur = S.idx['current']; rev = S.revs.get(cur, 0)
        info.update({'id': pid, 'name': e['name'], 'mode': e['mode'], 'current': cur, 'from': frm, 'ip': self.ip()})
        S.log({'new': 'project_created', 'open': 'project_opened', 'remove': 'project_removed', 'restore': 'project_restored'}[act], info)
        self.json_reply(200, {'ok': True, 'id': pid, 'current': cur, 'rev': rev})
        S.event('{"switch":"%s","rev":%d,"from":"%s"}' % (cur, rev, frm))

    def errors(self, m, q):
        # The monitor errors kept until the user's Clear, per project, beside it (not in it: no unsaved mark, no undo).
        # Every browser sends only what it changed; the server merges, so a Clear in one browser clears it in all.
        S = self.S
        frm = re.sub(r'[^A-Za-z0-9_-]', '', self.headers.get('X-Client') or '')
        if m == 'POST':
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + (self.headers.get('Host') or ''):
                S.log('errors_refused', {'ip': self.ip(), 'origin': origin})
                return self.json_reply(403, {'ok': False, 'error': 'refused: not the app\'s own page'})
        raw = self.body() if m == 'POST' else b''
        with S.proj_lock:
            pid = (q.get('project') or [''])[0].strip() or S.idx['current']
            if not pid or not S.entry(pid): return self.json_reply(404 if m == 'GET' else 410, {'ok': False, 'error': 'no such project'})
            doc = S.errors_read(pid)
            if m == 'GET': doc['project'] = pid; return self.json_reply(200, doc)
            try: ch = json.loads(raw.decode('utf-8-sig'))
            except ValueError: ch = None
            if not isinstance(ch, dict): return self.json_reply(400, {'ok': False, 'error': 'the change must be a JSON object'})
            n = errors_merge(doc, ch)
            S.write_file(S.pfile(pid, '.errors.json'), json.dumps(doc, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
            rev, held = doc['rev'], len(doc['held'])
        self.json_reply(200, {'ok': True, 'project': pid, 'rev': rev, 'held': held})
        S.log('errors_saved', {'project': pid, 'rev': rev, 'set': n[0], 'cleared': n[1], 'held': held, 'from': frm, 'ip': self.ip()})
        S.event('{"errors":%d,"from":"%s","project":"%s"}' % (rev, frm, pid))

    def preview(self, m, q):
        # The Layout canvas's content-preview picture per project and screen (PRO_LOOK_PLAN §5.2), beside the project: the
        # bytes stay out of the project (synced to every browser, kept in localStorage) and are never sent to a processor.
        S = self.S
        frm = re.sub(r'[^A-Za-z0-9_-]', '', self.headers.get('X-Client') or '')
        if m == 'PUT':
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + (self.headers.get('Host') or ''):
                S.log('preview_refused', {'ip': self.ip(), 'origin': origin})
                return self.json_reply(403, {'ok': False, 'error': 'refused: not the app\'s own page'})
        sid = re.sub(r'[^A-Za-z0-9_-]', '', (q.get('screen') or [''])[0])[:40]
        data = self.body() if m == 'PUT' else b''
        with S.proj_lock:
            pid = (q.get('project') or [''])[0].strip() or S.idx['current']
            if not pid or not S.entry(pid) or not sid: return self.json_reply(404, {'ok': False, 'error': 'no such project / screen'})
            f = S.pfile(pid, '.preview.%s.jpg' % sid)
            if m == 'GET':
                if not os.path.isfile(f): return self.reply(404, 'text/plain', b'no picture')
                with open(f, 'rb') as fh: data = fh.read()
                return self.reply(200, 'image/jpeg', data)
            if len(data) < 4 or data[:2] != b'\xff\xd8' or len(data) > 8 * 1024 * 1024:
                return self.json_reply(400, {'ok': False, 'error': 'a JPEG of at most 8 MB'})
            S.write_file(f, data)
        S.log('preview_saved', {'project': pid, 'screen': sid, 'bytes': len(data), 'from': frm, 'ip': self.ip()})
        self.json_reply(200, {'ok': True, 'project': pid, 'screen': sid, 'bytes': len(data)})
        S.event('{"preview":"%s","project":"%s","from":"%s"}' % (sid, pid, frm))

    def events(self):
        S = self.S
        q = queue.Queue()
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream'); self.send_header('Cache-Control', 'no-store'); self.send_header('Connection', 'keep-alive')
        self.end_headers()
        self.wfile.write(b'retry: 2000\n\n'); self.wfile.flush()
        with S.sse_lock: S.sse.append(q); n = len(S.sse)
        S.log('events_connect', {'ip': self.ip(), 'open': n})
        try:
            while True:
                d = q.get()
                self.wfile.write(('data: %s\n\n' % d).encode('utf-8') if d else b': ping\n\n'); self.wfile.flush()
        except OSError:
            pass
        finally:
            with S.sse_lock:
                if q in S.sse: S.sse.remove(q)
                n = len(S.sse)
            S.log('events_disconnect', {'ip': self.ip(), 'open': n})
            self.close_connection = True


ThreadingHTTPServer.request_queue_size = 256   # connections waiting to be answered: the default 5 refuses some of a page's ~70 files when a few devices open the app at once (a half-loaded page, 2026-12-21)


class DualStackServer(ThreadingHTTPServer):
    daemon_threads = True
    address_family = socket.AF_INET6

    def server_bind(self):
        try: self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)   # IPv4 and IPv6 on every interface
        except (OSError, AttributeError): pass
        super().server_bind()


def addresses(port):
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(ROOT), 'tools'))
        import netif
        return ['http://%s:%d/' % (n['ip'], port) for n in netif.networks()]
    except Exception:  # noqa: BLE001 - only for the startup message
        return []


def bind_plan(choice, local):
    """Settings > Network's "App reachable from" (or --bind / --local-only) -> netif.bind_plan: {choice, hosts, note}."""
    if local: return {'choice': 'localhost', 'hosts': ['127.0.0.1'], 'note': ''}
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(ROOT), 'tools'))
        import netif
        return netif.bind_plan(choice)
    except Exception as e:  # noqa: BLE001 - no settings: every interface, as before
        return {'choice': 'all', 'hosts': None, 'note': 'network settings not read (%s): every interface' % e}


def listen_error(port, e):
    """One line in plain words for a port that can't be listened on (Windows says "access permissions", 10013, for a
    port another program holds)."""
    taken = e.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(e, 'winerror', None) in (10048, 10013)
    if taken: return "The app server can't use port %d: another program is using it. Close that program, or start Open Nova with --port <another port>." % port
    return "The app server can't use port %d: %s. Start Open Nova with --port <another port>." % (port, e.strerror or e)


def main(argv):
    for s in (sys.stdout, sys.stderr):   # output redirected to a file in a code page without the folder's characters
        try: s.reconfigure(errors='replace')
        except (AttributeError, ValueError, OSError): pass
    port, a, opts = 8765, list(argv), {}
    if a and a[0].isdigit(): port = int(a.pop(0))
    while a:
        k = a.pop(0)
        if k == '--local-only': opts['local'] = True
        elif k in ('--data-dir', '--log-max-mb', '--helper-port', '--port', '--bind') and a: opts[k] = a.pop(0)
        else: print(__doc__); return 2
    port = int(opts.get('--port', port))
    plan = bind_plan(opts.get('--bind'), opts.get('local', False))
    S = Server(port, opts.get('--data-dir', ''), float(opts.get('--log-max-mb', 20)), int(opts.get('--helper-port', 8790)), plan['hosts'] == ['127.0.0.1'])
    Handler.S = S
    servers = []
    try:
        if plan['hosts'] is None:
            try: servers = [DualStackServer(('::', port), Handler)]
            except OSError: servers = [ThreadingHTTPServer(('0.0.0.0', port), Handler)]
        else:
            for h in plan['hosts']:                    # loopback first: localhost always works
                try: servers.append(ThreadingHTTPServer((h, port), Handler))
                except OSError as e:
                    if h == '127.0.0.1': raise
                    plan['note'] = (plan['note'] + '; ' if plan['note'] else '') + 'cannot listen on %s (%s)' % (h, e)
    except OSError as e:                           # no traceback: one line the tester can act on
        print(listen_error(port, e)); sys.stdout.flush()
        S.log('server_listen_failed', {'port': port, 'error': str(e)})
        for x in servers: x.server_close()
        return 1
    for x in servers: x.daemon_threads = True
    httpd = servers[0]
    if os.environ.get('OPENNOVA_PARENT'):          # started by opennova.py: ends with it (its window closed, killed, a crash)
        try:
            if TOOLS not in sys.path: sys.path.insert(0, TOOLS)
            import netif
            netif.watch_parent()
        except Exception as e: S.log('parent_not_watched', {'error': str(e)})  # noqa: BLE001
    adds = [] if S.local_only else addresses(port) if plan['hosts'] is None else ['http://%s:%d/' % (h, port) for h in plan['hosts'][1:]]
    print('Serving %s on http://localhost:%d/' % (ROOT, port))
    for x in adds: print('                 and %s' % x)
    if plan['choice'] != 'all': print('Reachable from: %s (Settings > Network)' % ('this computer only' if S.local_only else plan['choice'] + ' and this computer'))
    if plan['note']: print('Note: %s' % plan['note'])
    try:
        import netif
        netif.save_applied(port, {'choice': plan['choice'], 'hosts': plan['hosts'], 'note': plan['note'], 'server': 'serve.py', 'pid': os.getpid(), 'at': ms_now()})
    except Exception: pass  # noqa: BLE001 - only for the dialog's "now" line
    print('Log file: %s' % S.log_file); sys.stdout.flush()
    try:   # which Open Nova this is (app/version.json, the one version source; make_package.py stamps it)
        with open(os.path.join(ROOT, 'version.json'), encoding='utf-8-sig') as f: ver = json.load(f)
        ver = '%s (build %s, %s)' % (ver.get('version'), ver.get('build'), ver.get('channel'))
    except (OSError, ValueError, AttributeError): ver = 'unknown'
    print('Open Nova %s' % ver)
    S.log('server_start', {'port': port, 'data_dir': S.data, 'log_file': S.log_file, 'addresses': adds, 'local_only': S.local_only, 'bind': plan['choice'], 'bind_note': plan['note'] or None,
                           'python': sys.version.split()[0], 'os': sys.platform, 'server': 'serve.py', 'version': ver})
    threading.Thread(target=S.pinger, daemon=True).start()
    for x in servers[1:]: threading.Thread(target=x.serve_forever, daemon=True).start()   # one interface: its address beside loopback
    try: httpd.serve_forever()
    except KeyboardInterrupt: pass
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
