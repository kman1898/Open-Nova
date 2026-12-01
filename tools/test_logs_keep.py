"""Reopening Open Nova never overwrites a log (alpha testers send their history in reports).
    python -I -X utf8 tools/test_logs_keep.py      (exit 0 = all passed)
Checks, each on temporary folders (never app/data):
  - app/serve.py and app/serve.ps1 (where PowerShell runs): started, a line logged, stopped and started again: open_nova.log
    holds both runs; Clear (DELETE /api/logs) archives the file instead of erasing it; archives are pruned by size (2 x the
    log cap), so a few small Clears can't push a full archive out, and the newest archive always stays.
  - opennova.py's console.txt: every start appends; over 1 MB it becomes console_<stamp>.txt, never overwriting one (two
    rotations in the same second both stay), the newest 5 kept.
  - the helper's day log (tools/novalink.py logfile()): a second start the same day appends; the version header once.
"""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
NOVA = os.path.dirname(HERE)
TMP = tempfile.mkdtemp(prefix='opennova_logs_keep_')
os.environ['OPENNOVA_HELPER_LOGS'] = os.path.join(TMP, 'helper_logs')
sys.path.insert(0, HERE)
sys.path.insert(0, NOVA)
fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


def req(url, method='GET', body=None, timeout=3):
    r = urllib.request.Request(url, data=body, method=method, headers={'Content-Type': 'text/plain'} if body is not None else {})
    with urllib.request.urlopen(r, timeout=timeout) as x: return x.status, x.read()


def wait(url, secs=60):
    end = time.time() + secs
    while time.time() < end:
        try: return req(url)
        except OSError: time.sleep(0.3)
    return None, b''


def stop(p):
    if p.poll() is not None: return
    if os.name == 'nt': subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True)
    else: p.terminate()
    try: p.wait(10)
    except subprocess.TimeoutExpired: p.kill(); p.wait(5)


def read(p):
    try:
        with open(p, encoding='utf-8-sig', errors='replace') as f: return f.read()
    except OSError: return ''


def settle(path, needle, secs=5):
    end = time.time() + secs
    while time.time() < end:
        if needle in read(path): return True
        time.sleep(0.1)
    return False


# ---- the app server (serve.py; serve.ps1 on Windows)
servers = [('serve.py', [sys.executable, '-I', os.path.join(NOVA, 'app', 'serve.py')], '--local-only', '--data-dir', '--helper-port', '--log-max-mb')]
ps = shutil.which('powershell.exe')
if ps: servers.append(('serve.ps1', [ps, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', os.path.join(NOVA, 'app', 'serve.ps1')],
                       '-LocalOnly', '-DataDir', '-HelperPort', '-LogMaxMB'))
else: print('SKIP serve.ps1 (Windows PowerShell is not here: serve.ps1 runs on Windows)')

for name, cmd, local, dd, hp, lm in servers:
    data = os.path.join(TMP, name)
    logs = os.path.join(data, 'logs'); log = os.path.join(logs, 'open_nova.log')

    def start(max_mb='20'):
        port = free_port()
        p = subprocess.Popen(cmd + [str(port), local, dd, data, hp, str(free_port()), lm, max_mb], cwd=os.path.join(NOVA, 'app'),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        st, _ = wait('http://127.0.0.1:%d/version.json' % port)
        return p, port, st == 200

    for run in (1, 2):
        p, port, up = start()
        try:
            ok(up, '%s run %d starts' % (name, run))
            req('http://127.0.0.1:%d/api/log' % port, 'POST', ('{"action":"keep_marker_%d"}\n' % run).encode())
            ok(settle(log, 'keep_marker_%d' % run), '%s run %d: its line is in open_nova.log' % (name, run))
        finally:
            stop(p)
    text = read(log)
    ok('keep_marker_1' in text and 'keep_marker_2' in text and text.count('"server_start"') >= 2,
       '%s reopened: open_nova.log still holds the first run (2 starts, both markers)' % name)

    # Clear in the log viewer = a new file; the old one archived, not erased
    p, port, up = start()
    try:
        st, _ = req('http://127.0.0.1:%d/api/logs' % port, 'DELETE')
        arch = sorted(n for n in os.listdir(logs) if n.startswith('open_nova_'))
        held = ''.join(read(os.path.join(logs, n)) for n in arch)
        ok(st == 204 and 'keep_marker_1' in held and 'keep_marker_2' in held and 'keep_marker' not in read(log),
           '%s Clear archives the log (%s) instead of erasing it' % (name, ', '.join(arch)))
        ok(settle(log, '"logs_cleared"'), '%s the new log starts with logs_cleared' % name)
    finally:
        stop(p)

    # pruning by size: cap 0.002 MB (~2 KB) -> archives kept while together under ~4 KB, the newest always
    for n in os.listdir(logs):
        if n.startswith('open_nova_'): os.remove(os.path.join(logs, n))
    big = os.path.join(logs, 'open_nova_20200101_000000.log')
    with open(big, 'w', encoding='utf-8') as f: f.write('{"old":"%s"}\n' % ('x' * 3000))
    p, port, up = start('0.002')
    try:
        for i in range(3):   # three small Clears
            req('http://127.0.0.1:%d/api/log' % port, 'POST', ('{"action":"small_%d"}\n' % i).encode()); settle(log, 'small_%d' % i)
            req('http://127.0.0.1:%d/api/logs' % port, 'DELETE'); time.sleep(0.05)
        arch = sorted(n for n in os.listdir(logs) if n.startswith('open_nova_'))
        ok(os.path.exists(big) and len(arch) >= 4, '%s three small Clears keep the full archive from before (%d archives)' % (name, len(arch)))
        with open(log, 'a', encoding='utf-8') as f: f.write('{"filler":"%s"}\n' % ('y' * 3500))   # the next line rotates (over the cap)
        req('http://127.0.0.1:%d/api/log' % port, 'POST', b'{"action":"after_rotate"}\n'); settle(log, 'after_rotate')
        arch = sorted(n for n in os.listdir(logs) if n.startswith('open_nova_'))
        total = sum(os.path.getsize(os.path.join(logs, n)) for n in arch[:-1])
        ok(not os.path.exists(big) and any('y' * 100 in read(os.path.join(logs, n)) for n in arch[-1:]),
           '%s past 2 x the cap the oldest archive goes; the newest stays (%s)' % (name, ', '.join(arch)))
    finally:
        stop(p)

# ---- opennova.py console.txt
import opennova   # noqa: E402  (its main only runs as a script)
cdata = os.path.join(TMP, 'console')
for run in (1, 2):
    f = opennova.console_log(cdata); f.write('console run %d\n' % run); f.close()
cpath = os.path.join(cdata, 'logs', 'console.txt')
c = read(cpath)
ok('console run 1' in c and 'console run 2' in c and c.count('\n==== ') == 2, 'console.txt: a second start appends (both runs there)')
names = []
for run in range(12):   # 12 rotations, most in the same second (_10 must sort after _9)
    with open(cpath, 'a', encoding='utf-8') as f: f.write('rot %d %s\n' % (run, 'z' * (1024 * 1024)))
    f = opennova.console_log(cdata); f.close()
names = sorted(n for n in os.listdir(os.path.join(cdata, 'logs')) if n.startswith('console_'))
kept = sorted((re.search(r'^rot (\d+) ', read(os.path.join(cdata, 'logs', n)), re.M).group(1) for n in names), key=int)
ok(kept == ['7', '8', '9', '10', '11'], 'console rotations (several in one second) never overwrite one another; the newest %d kept: rot %s (%s)'
   % (opennova.CONSOLE_ARCHIVES, ','.join(kept), ', '.join(names)))

# ---- the helper's day log
import novalink   # noqa: E402
p1 = novalink.logfile()
with open(p1, 'a', encoding='utf-8') as f: f.write('helper start 1\n')
p2 = novalink.logfile()
with open(p2, 'a', encoding='utf-8') as f: f.write('helper start 2\n')
h = read(p2)
ok(p1 == p2 and 'helper start 1' in h and 'helper start 2' in h and h.count('# Open Nova') == 1,
   "helper day log: a second start the same day appends (version header once)")

shutil.rmtree(TMP, ignore_errors=True)
print('\n%d failed' % len(fails) if fails else '\nall passed')
sys.exit(1 if fails else 0)
