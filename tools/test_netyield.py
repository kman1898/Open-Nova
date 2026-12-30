"""Tests for tools/netyield.py + novalink.net_yield: while a NovaStar program on this computer is connected to a processor,
Open Nova sends it nothing (idle link closed, a running read stops at its next frame, new requests "busy" with the reason,
its own Send already running not cut), and uses it again once the program let go. Who holds what: from the connection
table (Windows' rows with states, macOS lsof). A stand-in single-connection controller; no real hardware.
    python -I -X utf8 tools/test_netyield.py   (exit 0 = all passed)
"""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

TMP = tempfile.mkdtemp(prefix='opennova_netyield_test_')
os.environ['OPENNOVA_DIAG'] = TMP
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netyield   # noqa: E402
import novalink   # noqa: E402
import wirelog    # noqa: E402

fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


# ------------------------------------------------------------------ who holds which processor
P = {101: 'NovaLCT', 102: 'MarsServerProvider', 103: 'Unico'}
PORTS = {80, 3800, 5200, 5201, 8088}
rows = [('10.20.30.10', 50001, '10.20.30.50', 5200, 102, 5),     # Mars -> NovaPro HD (ESTABLISHED)
        ('10.20.30.10', 50002, '10.20.30.50', 5200, 101, 5),     # NovaLCT itself too: NovaLCT is named, not its server
        ('10.20.30.10', 50003, '10.20.30.60', 5201, 102, 3),     # SYN_SENT counts (connecting)
        ('10.20.30.10', 50004, '10.20.30.70', 5200, 999, 5),     # not a NovaStar program (Open Nova's helper …)
        ('10.20.30.10', 50005, '10.20.30.80', 5200, 101, 2),     # LISTEN / other states: no
        ('10.20.30.10', 50006, '122.112.193.213', 8081, 103, 5),  # NovaStar's cloud on 8081: not a processor port
        ('127.0.0.1', 50007, '127.0.0.42', 5200, 101, 5),          # through Open Nova's bridge (loopback): both work, no yield
        ('10.20.30.10', 50008, '10.20.30.10', 5200, 101, 5)]     # this computer's own address: no
h = netyield.holders_from_rows(rows, P, PORTS)
ok(sorted(h) == ['10.20.30.50', '10.20.30.60'], 'held: the processors NovaStar programs connect to on NovaStar ports (%s)' % sorted(h))
ok(h['10.20.30.50'] == {'program': 'NovaLCT', 'port': 5200}, 'NovaLCT named before its MarsServerProvider, the same every look')
ok(h['10.20.30.60']['program'] == 'MarsServerProvider' and 'NovaLCT (its MarsServerProvider)' in netyield.why_text('MarsServerProvider', '10.20.30.60', 5201),
   'Mars alone: named as NovaLCT’s server')
LSOF = ('COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n'
        'Unico    3301 me   21u  IPv4 0x1      0t0  TCP 10.20.30.10:50100->10.20.30.90:8088 (ESTABLISHED)\n'
        'Unico    3301 me   22u  IPv6 0x2      0t0  TCP [::1]:50101->[::1]:19999 (ESTABLISHED)\n')
lr = netyield.lsof_rows(LSOF)
ok(netyield.holders_from_rows(lr, {3301: 'Unico'}, PORTS) == {'10.20.30.90': {'program': 'Unico', 'port': 8088}}, 'macOS lsof rows: the same (%s)' % lr)

# ------------------------------------------------------------------ the coordinator
class FakeEnv:
    on = True
    def __init__(self): self.t, self.cur, self.calls, self.marks, self.fail = 1000.0, {}, [], [], None
    def now(self): return self.t
    def holders(self):
        if self.fail: raise OSError(self.fail)
        return dict(self.cur)
    running = ''
    arounds = []
    def yield_host(self, host, why): self.calls.append((host, why))
    def around(self, name): self.arounds.append(name)
    def mark(self, text): self.marks.append(text)


E = FakeEnv(); C = netyield.Coordinator(E)
C.tick(); ok(not E.calls and not C.status()['held'], 'nothing held: nothing yielded')
E.cur = {'10.20.30.50': {'program': 'NovaLCT', 'port': 5200}}; E.t += 2.5; C.tick()
ok(len(E.calls) == 1 and E.calls[0][0] == '10.20.30.50' and 'NovaLCT is connected to 10.20.30.50:5200' in E.calls[0][1],
   'NovaLCT connects -> Open Nova yields that processor (%s)' % (E.calls[0][1][:60] if E.calls else None))
ok(any('NovaLCT connected to 10.20.30.50:5200' in m for m in E.marks), 'recorder mark: who connected to what')
E.t += 2.5; C.tick(); ok(len(E.calls) == 1, 'still connected: no second yield, no new mark')
E.cur = {}; E.t += 2.5; C.tick(); ok(len(E.calls) == 1 and C.status()['held'], 'gone for one look: still held (NovaLCT reconnects now and then)')
E.fail = 'table unreadable'; E.t += 10; C.tick()
ok(len(E.calls) == 1 and C.status()['held'] and any('could not read the connections' in m for m in E.marks), 'the table can’t be read: what is held stays held')
E.fail = None; E.t += netyield.RELEASE_S; C.tick()
ok(E.calls[-1] == ('10.20.30.50', None) and not C.status()['held'] and any('let go of 10.20.30.50' in m for m in E.marks),
   'gone RELEASE_S -> Open Nova takes it back')
E.running = 'NovaLCT'; E.t += 1; C.tick()
ok(E.arounds == ['NovaLCT'] and C.status()['running'] == 'NovaLCT' and any('closes its processor connections after each request' in m for m in E.marks),
   'NovaLCT runs: the pool is told (connections closed after each request), recorded')
E.t += 1; C.tick(); ok(E.arounds == ['NovaLCT'], 'still running: told once')
E.fail = 'x'; E.running = ''; E.t += 1; C.tick(); ok(E.arounds == ['NovaLCT'], 'a look that failed changes nothing')
E.fail = None; E.t += 1; C.tick(); ok(E.arounds == ['NovaLCT', ''] and C.status()['running'] is None, 'NovaLCT closed: connections kept open again')

# the connections can't be read (lsof hangs, the process list fails): Env.holders says so, and what is held stays held
import subprocess   # noqa: E402
import netcap       # noqa: E402
import vendortap    # noqa: E402
keep = netyield.IS_WIN, netcap.Env.processes, netcap.Env._pidnames, netcap.Env.apps, vendortap.subprocess.run
ran = []
def hangs(cmd, **k): ran.append(cmd[0]); raise subprocess.TimeoutExpired(cmd, k.get('timeout'))
try:
    netyield.IS_WIN = False
    netcap.Env.processes = lambda s: [{'name': 'NovaLCT', 'pid': 101}]
    netcap.Env._pidnames = lambda s, p: {101: 'NovaLCT'}; netcap.Env.apps = lambda s, p: {'NovaLCT': [101]}
    vendortap.subprocess.run = hangs
    try: netyield.Env().holders(); ok(False, 'lsof hangs: holders() says so')
    except OSError as e: ok(ran == ['lsof'] and 'timed out' in str(e), 'lsof hangs: holders() raises, not "nobody holds anything" (%s)' % str(e)[:60])
    class Half(FakeEnv):
        holders = netyield.Env.holders
    E2 = Half(); C2 = netyield.Coordinator(E2)
    C2.held['10.20.30.50'] = {'program': 'NovaLCT', 'port': 5200, 'since': 0, 'last': 0, 'why': 'x'}
    E2.t += 600; C2.tick()
    ok(C2.status()['held'] and not E2.calls, 'NovaLCT still holds it as far as anyone knows: not taken back after 10 minutes of failing looks')
    vendortap.subprocess.run = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, stdout=b'')     # lsof: nothing matches = exit code 1
    ok(netyield.Env().holders() == {}, 'lsof says there is no connection (exit code 1, no text): nobody holds anything')
    netcap.Env.processes = keep[1]; vendortap.subprocess.run = hangs
    e = netcap.Env(); e.win = False
    try: e.processes(); ok(False, 'no process list (ps hangs): said')
    except OSError: ok(True, 'no process list (ps hangs): said, never "no program runs"')
finally: netyield.IS_WIN, netcap.Env.processes, netcap.Env._pidnames, netcap.Env.apps, vendortap.subprocess.run = keep

# the helper's thread outlives an error in a look
class Bad:
    env = type('E', (), {'on': True}); running = ''; n = 0
    def tick(self):
        self.n += 1
        if self.n == 1: raise RuntimeError('one bad look')
bad, stop, poll = Bad(), threading.Event(), netyield.POLL_S
netyield.AUTO, netyield.POLL_S = bad, 0.02
th = threading.Thread(target=netyield.run, args=(stop,), daemon=True); th.start(); time.sleep(0.5)
ok(bad.n > 3 and th.is_alive(), 'an error in one look: the thread goes on looking (%d looks)' % bad.n)
stop.set(); th.join(3); netyield.AUTO, netyield.POLL_S = None, poll; netyield._started.clear()

# ------------------------------------------------------------------ the link pool against a single-connection controller
def reply(req, status=0, data=b''):
    hh = bytearray(req[:18]); hh[0], hh[1], hh[2] = 0xAA, 0x55, status
    struct.pack_into('<H', hh, 16, len(data)); b = bytes(hh) + data
    return b + struct.pack('<H', (0x5555 + sum(b[2:])) & 0xFFFF)


class Fake:
    def __init__(self):
        self.srv = socket.socket(); self.srv.bind(('127.0.0.1', 0)); self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.accepted = self.rejected = self.live = self.frames = 0
        self.lock = threading.Lock()
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try: c, _ = self.srv.accept()
            except OSError: return
            with self.lock:
                if self.live: self.rejected += 1; c.close(); continue
                self.live = 1; self.accepted += 1
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        buf = b''
        try:
            while True:
                d = c.recv(65536)
                if not d: break
                buf += d
                while len(buf) >= 20:
                    n = 20 + (struct.unpack_from('<H', buf, 16)[0] if buf[10] == 1 else 0)
                    if len(buf) < n: break
                    f, buf = buf[:n], buf[n:]
                    self.frames += 1
                    c.sendall(reply(f) if f[10] == 1 else reply(f, data=bytes(struct.unpack_from('<H', f, 16)[0])))
        except OSError: pass
        finally:
            c.close()
            with self.lock: self.live = 0


A = Fake(); KEY = '127.0.0.1:%d' % A.port; WHY = netyield.why_text('NovaLCT', '127.0.0.1', A.port)
http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
hs = novalink.ThreadingHTTPServer(('127.0.0.1', 0), novalink.Handler); threading.Thread(target=hs.serve_forever, daemon=True).start()


def post(path, body):
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (hs.server_address[1], path), json.dumps(body).encode(), {'Content-Type': 'application/json'})
    try: return json.loads(http.open(req, timeout=60).read())
    except urllib.error.HTTPError as e: return json.loads(e.read())


def until(f, t=3.0):
    end = time.time() + t
    while time.time() < end and not f(): time.sleep(0.02)
    return f()


L = novalink.open_link('127.0.0.1', A.port); L.read(0, 0, 0, 0, 0x02000000, 4); L.close()
ok(A.accepted == 1 and A.live == 1, 'Open Nova reads it: one connection, kept open (the pool)')
running = novalink.open_link('127.0.0.1', A.port)     # a request in the middle of its reads when NovaLCT connects
running.read(0, 0, 0, 0, 0x02000000, 4)
novalink.net_yield('127.0.0.1', WHY)
try: running.read(0, 0, 0, 0, 0x02000000, 4); ok(False, 'a running read stops at its next frame')
except novalink.LinkBusy as e: ok('NovaLCT is connected' in str(e), 'a running read stops at its next frame: busy with the reason')
try: running.close(); ok(False, 'its close() says busy (never a half-read answer)')
except novalink.LinkBusy: ok(True, 'its close() says busy too: a route that shrugged off the failed reads answers busy, never half a reading')
ok(until(lambda: A.live == 0), 'the connection is closed (NovaLCT can have the processor)')
n0 = A.frames
try: novalink.open_link('127.0.0.1', A.port); ok(False, 'a new request is refused')
except novalink.LinkBusy as e: ok(str(e) == WHY, 'a new request is refused with the reason, nothing opened')
r = post('/api/hw/health', {'host': '127.0.0.1', 'port': A.port, 'cards': [{'dst': 0, 'ports': 2}], 'known': {}})
ok(not r.get('ok') and r.get('busy') and 'NovaLCT is connected' in r.get('error', ''), 'Monitor poll: busy + why (the app shows "Paused", no wall error)')
r = post('/api/hw/run', {'host': '127.0.0.1', 'port': A.port, 'plan': {'senders': 1, 'ops': [{'op': 'w', 'dev': 0, 'dst': 0, 'port': 0, 'card': 0, 'addr': 0x02000100, 'hex': '01'}]}})
ok(not r.get('ok') and r.get('busy') and 'NovaLCT is connected' in r.get('error', ''), 'a Send is refused too (%s)' % r.get('error', '')[:50])
ok(A.frames == n0 and A.accepted == 1, 'while yielded the processor got not one frame, no connection')
lk = [x for x in post('/api/hw/links', {}).get('links', []) if x['target'] == KEY]
ok(lk and lk[0]['yielded'] == WHY and not lk[0]['open'], '/api/hw/links: the target shows why it is left alone')
novalink.net_yield('127.0.0.1', None)
L = novalink.open_link('127.0.0.1', A.port); L.read(0, 0, 0, 0, 0x02000000, 4); L.close()
ok(A.accepted == 2 and A.rejected == 0, 'taken back: Open Nova connects again; never two connections at once')

# Open Nova's own Send already running when NovaLCT connects: not cut in the middle; refused only after it
ex = novalink.open_link('127.0.0.1', A.port, exclusive='a send')
ex.write(0, 0, 0, 0, 0x02000100, b'\x01')
novalink.net_yield('127.0.0.1', WHY)
try:
    for _ in range(5): ex.write(0, 0, 0, 0, 0x02000100, b'\x02')
    ok(True, 'a Send already running goes on to its end')
except novalink.LinkError as e: ok(False, 'a Send already running goes on to its end (%s)' % e)
ex.close()
try: novalink.open_link('127.0.0.1', A.port).read(0, 0, 0, 0, 0x02000000, 4); ok(False, 'after it: refused')
except novalink.LinkBusy: ok(True, 'after it: refused')
ok(until(lambda: A.live == 0), 'and its connection closed')
novalink.net_yield('127.0.0.1', None)
ev = [r['event'] for r in wirelog.frames(0, 100000) if r.get('kind') == 'conn' and r.get('link') == '127.0.0.1']
ok(any(e.startswith('yielded: NovaLCT is connected') for e in ev) and 'taken back' in ev, 'recorder: yielded (why) and taken back')

# several reasons at once (the connection table and a vendor app through the relay): free only when both let go
novalink.net_yield('127.0.0.1', WHY)
novalink.net_yield('127.0.0.1', 'VMP through the relay', source='relay:1')
novalink.net_yield('127.0.0.1', None)
ok(novalink.net_yielded(KEY, close=False) == 'VMP through the relay', 'two reasons: one let go, the other still holds it')
novalink.net_yield('127.0.0.1', None, source='relay:1')
ok(novalink.net_yielded(KEY, close=False) == '', 'both let go: free')
ok(novalink._host_of('10.20.30.50%Ethernet 3:5200') == '10.20.30.50' and novalink._host_of('[fe80::1]:5200') == 'fe80::1' and
   novalink._host_of('usb:0483:5720@1-3') == '' and novalink._host_of('10.20.30.50') == '10.20.30.50', '_host_of: zone suffix, IPv6, USB, bare address')
novalink.net_yield('10.20.30.50%Ethernet 3', 'x')
ok(novalink.net_yielded('10.20.30.50%Ethernet 3:5200', close=False) == 'x' and novalink.net_yielded('10.20.30.50:5201', close=False) == 'x',
   'an address with an interface suffix is the same processor')
novalink.net_yield('10.20.30.50', None)

# a NovaStar program runs here: each request lets go of a TCP processor at its end (a VX1000 takes one connection only)
L = novalink.open_link('127.0.0.1', A.port); L.read(0, 0, 0, 0, 0x02000000, 4); L.close()
ok(A.live == 1, 'nothing NovaStar runs: the connection stays open between requests')
novalink.VENDOR_AROUND[0] = 'NovaLCT'
L = novalink.open_link('127.0.0.1', A.port); L.read(0, 0, 0, 0, 0x02000000, 4); L.close()
ok(until(lambda: A.live == 0), 'NovaLCT runs: closed right after the request, the processor free for NovaLCT between polls')
a0 = A.accepted
L = novalink.open_link('127.0.0.1', A.port); L.read(0, 0, 0, 0, 0x02000000, 4); L.close()
ok(A.accepted == a0 + 1 and A.rejected == 0, 'the next request connects again (one connection at a time)')
novalink.VENDOR_AROUND[0] = ''

# the bridge's guest hold (vendortap.BridgeRelay._hold): Open Nova's own requests refused at once, NovaLCT's frames go over the keeper
keeper = novalink.open_link('127.0.0.1', A.port)
keeper.exclusive('NovaLCT through the bridge'); keeper.guest = 'NovaLCT is connected to the controller through Open Nova’s bridge'
t0 = time.time()
try: novalink.open_link('127.0.0.1', A.port).read(0, 0, 0, 0, 0x02000000, 4); ok(False, 'guest hold: Open Nova refused')
except novalink.LinkBusy as e: ok('through Open Nova’s bridge' in str(e) and time.time() - t0 < 1.0, 'guest hold: Open Nova’s own request refused at once (%.2f s)' % (time.time() - t0))
try: keeper.read(0, 0, 0, 0, 0x02000000, 4); ok(True, 'guest hold: NovaLCT’s frames still go through')
except novalink.LinkError as e: ok(False, 'guest hold: NovaLCT’s frames still go through (%s)' % e)
keeper.guest = ''; keeper.shared(); keeper.close()
L = novalink.open_link('127.0.0.1', A.port); L.read(0, 0, 0, 0, 0x02000000, 4); L.close()
ok(True, 'after the guest hold: Open Nova reads again')

# ------------------------------------------------------------------ the real table on this computer (read-only)
if netyield.Env.on:
    try: got = netyield.Env().holders(); ok(isinstance(got, dict), 'this computer’s connection table reads (%d held now)' % len(got))
    except Exception as e: ok(False, 'this computer’s connection table reads (%s: %s)' % (type(e).__name__, e))  # noqa: BLE001

print('\n%d failed' % len(fails) if fails else '\nall passed')
sys.exit(1 if fails else 0)
