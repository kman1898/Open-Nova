"""Tests for netcap.py + netcap_worker.py (passive network recording of NovaLCT / VMP / Unico, docs/VENDOR_CAPTURE.md §0b).

The REAL worker runs (as this user, not elevated) against a stand-in pktmon (a small script written here that keeps its
state in a file: status / filter add / filter remove / start / stop / etl2pcap, with "packets" that are a ready-made
.pcapng), and a fake world for the coordinator (which programs run, Windows' prompt). Covered: nothing before "Allow
recording" (the consent rule), the prompt answered No (never asked again this session), start -> recording -> the app
closes -> stop + convert + decode into vendor/captures (.pcapng + .nwl, records tagged with the program, duplicate packets
counted once), two files (rotation), a report while recording (cut: saved so far, recording goes on), pktmon busy for
someone else (left alone), an earlier crashed Open Nova recording (stopped + converted), the helper's process gone (pktmon
stopped, files converted), a failed start + "Allow recording" again, filters (32 at most, all removed after), unsupported
computers, OPENNOVA_NET_CAPTURE=0, the helper routes, and Windows' real connection table read (iphlpapi, read-only).
Record now (by hand, a processor's web page): with no NovaStar app open, all traffic of the chosen addresses, going on when
an app opens and closes, stopped while one is open, a No that can be asked again, addresses checked twice. The Mac: the same
real worker against a stand-in tcpdump (one per interface, files .pcap / .pcap1, cut without a gap, its error text shown,
interfaces that come later), the osascript line (quoting, the shell part really run), giving root up, the copy of Python.
No UAC prompt, no password dialog, no real pktmon / tcpdump, no hardware.   python -I -X utf8 tools/test_netcap.py   (exit 0 = all passed)
"""
import collections
import gzip
import json
import os
import re
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix='opennova_netcap_test_')
os.environ['OPENNOVA_DIAG'] = os.path.join(TMP, 'diag')
os.environ['LOCALAPPDATA'] = os.path.join(TMP, 'local app data')   # the Windows recorder's folder (netcap.win_work_root), the workers' too
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netcap as N   # noqa: E402
import wirelog       # noqa: E402

fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what); sys.stdout.flush()
    if not cond: fails.append(what)


# ------------------------------------------------------------------ packets: a NovaLCT session as a .pcapng
def tg_frame(serial, addr, data=b'', op=1, dev=0, reply=False, status=0):
    if reply: h = bytearray(b'\xAA\x55') + bytes([status, serial, 0x00, 0xFE])
    else: h = bytearray(b'\x55\xAA') + bytes([0, serial, 0xFE, 0x00])
    h += bytes([dev, 0]) + struct.pack('<HBBIH', 0, op, 0, addr, len(data) if (op == 1 or reply) else 2)
    b = bytes(h) + (data if (op == 1 or reply) else b'')
    return b + struct.pack('<H', (0x5555 + sum(b[2:])) & 0xFFFF)


def ip_pkt(src, dst, proto, l4, ipid):
    ip = struct.pack('!BBHHHBBH4s4s', 0x45, 0, 20 + len(l4), ipid, 0x4000, 64, proto, 0, socket.inet_aton(src), socket.inet_aton(dst))
    return b'\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\x08\x00' + ip + l4


def tcp(sp, dp, seq, data):
    return struct.pack('!HHIIBBHHH', sp, dp, seq, 0, 0x50, 0x18, 65535, 0, 0) + data


def udp(sp, dp, data):
    return struct.pack('!HHHH', sp, dp, 8 + len(data), 0) + data


def pcapng(pkts):
    """[(t, bytes)] -> a .pcapng (Ethernet), as pktmon etl2pcap writes one."""
    def blk(bt, body):
        body += b'\0' * ((-len(body)) % 4)
        return struct.pack('<II', bt, len(body) + 12) + body + struct.pack('<I', len(body) + 12)
    out = blk(0x0A0D0D0A, struct.pack('<IHHq', 0x1A2B3C4D, 1, 0, -1)) + blk(1, struct.pack('<HHI', 1, 0, 0))
    for t, p in pkts:
        us = int(t * 1e6)
        out += blk(6, struct.pack('<IIIII', 0, us >> 32, us & 0xFFFFFFFF, len(p), len(p)) + p)
    return out


PC, H = '192.168.0.20', '192.168.0.10'
LCT_PORT, ON_PORT = 51000, 52000           # NovaLCT's and Open Nova's own connections to the H's 5201
MX, VMP_PORT = '192.168.0.11', 53000       # an MX40 Pro (COEX) and VMP's connection to its REST port 8001


def session(t0, serial0=1, with_dup=True):
    q, r = tg_frame(serial0, 0x00000002, op=0), tg_frame(serial0, 0x00000002, b'\x4A\x7B', reply=True)
    q2, r2 = tg_frame(serial0 + 1, 0x0A000000, op=0), tg_frame(serial0 + 1, 0x0A000000, b'\x01\x02', reply=True)
    p = [(t0, ip_pkt(PC, H, 17, udp(55000, 3800, b'rqProMI:'), 100 + serial0)),
         (t0 + .01, ip_pkt(H, PC, 17, udp(3800, 55000, b'rpProMI:App,0161'), 200 + serial0)),
         (t0 + .1, ip_pkt(PC, H, 6, tcp(LCT_PORT, 5201, 1000 * serial0, q), 300 + serial0)),
         (t0 + .12, ip_pkt(H, PC, 6, tcp(5201, LCT_PORT, 5000 * serial0, r), 400 + serial0)),
         (t0 + .2, ip_pkt(PC, H, 6, tcp(ON_PORT, 5201, 7000 * serial0, q2), 500 + serial0)),
         (t0 + .22, ip_pkt(H, PC, 6, tcp(5201, ON_PORT, 9000 * serial0, r2), 600 + serial0))]
    if with_dup: p.insert(1, (t0 + .001, p[0][1]))     # pktmon logs a packet once per edge: the same IP packet twice
    return pcapng(p)


def coex_session(t0):
    """VMP + an MX40 Pro: the controller's announcement (UDP 54622, broadcast), VMP's REST call on 8001 and its answer,
    and a TLS start on 9001 (HTTPS: recorded, but encrypted)."""
    ann = b'{"data":[{"apiPort":8001,"mac":"00:11:22:33:44:55","authType":0}]}'
    req = b'GET /api/v1/device/hw HTTP/1.1\r\nHost: ' + MX.encode() + b':8001\r\n\r\n'
    body = b'{"code":0,"data":{"modelId":"MX40 Pro"}}'
    resp = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % len(body) + body
    tls = b'\x16\x03\x01\x00\x30' + b'\x01' * 48
    return pcapng([(t0, ip_pkt(MX, '255.255.255.255', 17, udp(40000, 54622, ann), 700)),
                   (t0 + .002, ip_pkt(MX, '255.255.255.255', 17, udp(40000, 54622, ann), 700)),   # logged twice
                   (t0 + .1, ip_pkt(PC, MX, 6, tcp(VMP_PORT, 8001, 100, req), 701)),
                   (t0 + .12, ip_pkt(MX, PC, 6, tcp(8001, VMP_PORT, 900, resp), 702)),
                   (t0 + .3, ip_pkt(PC, MX, 6, tcp(VMP_PORT + 1, 9001, 100, tls), 703))])


# ------------------------------------------------------------------ the stand-in pktmon
STANDIN = os.path.join(TMP, 'pktmon_standin.py')
PMSTATE = os.path.join(TMP, 'pktmon_state.json')
with open(STANDIN, 'w', encoding='utf-8') as f:
    f.write(r'''import json, os, shutil, sys, time
S = os.environ.get('PM_STATE') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pktmon_state.json')
a = sys.argv[1:]
if a[:1] == ['etl2pcap']:   # it runs beside the others: its (slow) work before the state is read
    st = json.load(open(S)) if os.path.isfile(S) else {}
    time.sleep(st.get('etl_slow', 0))
for _ in range(1000):       # one at a time: the state is read, changed and written whole
    try: os.close(os.open(S + '.lock', os.O_CREAT | os.O_EXCL)); break
    except OSError: time.sleep(0.01)
import atexit; atexit.register(lambda: os.remove(S + '.lock'))
st = json.load(open(S)) if os.path.isfile(S) else {}
st.setdefault('running', False); st.setdefault('log', ''); st.setdefault('filters', []); st.setdefault('calls', [])
st['calls'].append(' '.join(a)); rc = 0
def save():   # whole or not at all: the test reads it meanwhile
    with open(S + '.new', 'w') as f: json.dump(st, f)
    for _ in range(200):
        try: return os.replace(S + '.new', S)
        except PermissionError: time.sleep(0.01)
if a[:1] == ['status']:
    print('Packet Monitor is running.\n\nLogger Parameters:\n    Logger name:        PktMon\n    Log file:           %s\n    Max file size:      32 MB' % st['log'] if st['running'] else 'Packet Monitor is not running.')
elif a[:2] == ['filter', 'remove']: st['filters'] = []; print('Removed all filters.')
elif a[:2] == ['filter', 'add']:
    if len(st['filters']) >= 32: print('Error: too many filters'); rc = 1
    else: st['filters'].append(a[2:])
elif a[:1] == ['start']:
    if st['running']: print('Error: An instance of PktMon is already running.'); rc = 1
    elif st.get('fail_start'): print('Error: the driver failed to start'); rc = 1
    else:
        f = a[a.index('-f') + 1]; st['running'] = True; st['log'] = f; st['starts'] = st.get('starts', 0) + 1
        src = st.get('packets') or []
        for i, p in enumerate(src):   # the "packets": ready-made .pcapng files, one per multi-file part
            shutil.copyfile(p, f if i == 0 else f[:-4] + '_%d.etl' % i)
        if not src: open(f, 'wb').write(b'ETL')
        if st.get('start_lies'): print('Error: timed out'); rc = 1
elif a[:1] == ['stop']:
    if not st['running']: print('Packet Monitor is not running.'); rc = 1
    elif st.get('stop_fails'): st['stop_fails'] -= 1; print('Error: Failed to stop'); rc = 1
    else: st['running'] = False; st['stops'] = st.get('stops', 0) + 1; print('Flushing logs...\nMerging metadata...')
elif a[:1] == ['etl2pcap']:
    src, out = a[1], a[a.index('--out') + 1]
    data = open(src, 'rb').read()
    if data == b'ETL': data = open(st['empty'], 'rb').read() if st.get('empty') else b''
    if data == b'BROKEN': print('Error: the file is corrupt'); rc = 1
    else: open(out, 'wb').write(data); print('Processed %d packets' % 1)
else: print('unknown'); rc = 2
save(); sys.exit(rc)
''')
os.environ['PM_STATE'] = PMSTATE


def pm_state(**kw):
    st = {}
    for _ in range(100):                                # Windows: not while the stand-in replaces it
        try:
            with open(PMSTATE) as f: st = json.load(f)
            break
        except FileNotFoundError: break
        except (PermissionError, ValueError): time.sleep(0.01)
    if kw:
        st.update(kw)
        with open(PMSTATE, 'w') as f: json.dump(st, f)
    return st


PKTS = []
for i, t0 in enumerate((1761600000.0, 1761600100.0)):
    p = os.path.join(TMP, 'part%d.pcapng' % i)
    with open(p, 'wb') as f: f.write(session(t0, serial0=1 + 2 * i))
    PKTS.append(p)
COEX = os.path.join(TMP, 'coex.pcapng')
with open(COEX, 'wb') as f: f.write(coex_session(1761600200.0))
EMPTY = os.path.join(TMP, 'empty.pcapng')
with open(EMPTY, 'wb') as f: f.write(pcapng([]))


# ------------------------------------------------------------------ the fake world (the worker is real)
class Fake(N.Env):
    win, mac = True, False

    def __init__(self):
        self.procs, self.sup, self.launches, self.uac, self.marks, self.parent = [], (True, ''), 0, 'yes', [], None
        self.t = time.time()
        self.peerlist = []

    def disabled(self): return os.environ.get('OPENNOVA_NET_CAPTURE') == '0'

    def supported(self): return self.sup

    def processes(self): return list(self.procs)

    def owners(self, procs): return {LCT_PORT: 'NovaLCT', ON_PORT: 'Open Nova', 55000: 'NovaLCT', VMP_PORT: 'VMP'} if procs else {}

    def peers(self, procs): return list(self.peerlist)

    def own_port(self, lport): return lport == ON_PORT      # Open Nova's own connection (the live feedback leaves it out)

    def launch(self, d):
        self.launches += 1
        if self.uac == 'no': return {'ok': False, 'state': 'refused', 'error': 'Windows’ prompt was answered No'}
        wa = N.worker_args(d)
        wa[wa.index('--parent') + 1] = str(self.parent or os.getpid())
        args = [sys.executable, '-I', N.WORKER] + wa + ['--partmb', '32', '--pktmon', STANDIN, '--backend', 'pktmon']   # the pktmon stand-in on Linux / macOS CI too
        p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=open(os.path.join(TMP, 'worker_err.txt'), 'a'))
        self.proc = p
        return {'ok': True, 'handle': p}

    def alive(self, handle, ws): return handle.poll() is None if hasattr(handle, 'poll') else True

    def mark(self, text): self.marks.append(text)


def until(c, cond, secs=20.0, what=''):
    t0 = time.time()
    while time.time() - t0 < secs:
        s = c.tick()
        if cond(s): return s
        time.sleep(0.25)
    print('   (timed out waiting for %s: state %s, worker %s, error %s, launching %s, handle %s)' % (what, c.state, (c.ws or {}).get('state'), c.error, c.launching, c.handle))
    for p in ([os.path.join(c.dir, 'worker.log')] if c.dir else []) + [os.path.join(TMP, 'worker_err.txt')]:   # why, on a CI runner
        try:
            with open(p, encoding='utf-8', errors='replace') as f: print('   %s: %s' % (os.path.basename(p), f.read()[-1500:].replace('\n', '\n      ')))
        except OSError: pass
    return c.status()


LCT = {'name': 'NovaLCT.exe', 'pid': 4242}


def captures():
    d = os.path.join(wirelog.DIAG_DIR, time.strftime('%Y-%m-%d'), 'vendor', 'captures')
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def nwl(name):
    d = os.path.join(wirelog.DIAG_DIR, time.strftime('%Y-%m-%d'), 'vendor', 'captures')
    with open(os.path.join(d, name), encoding='utf-8') as f: return [json.loads(l) for l in f]


def t_decode():
    recs = wirelog.from_capture(session(1761600000.0))
    udps = [r for r in recs if r['kind'] == 'udp']
    ok(len(udps) == 2, 'the same IP packet logged twice (pktmon) counts once: %d discovery records' % len(udps))
    tg = [r for r in recs if r['kind'] == 'tg']
    ok(len(tg) == 4 and all(r.get('cli') for r in tg), 'TG frames decoded with the program side (cli): %s' % [r.get('cli') for r in tg])
    ok(any(r.get('rtt') is not None for r in tg), 'round-trip times as for any capture')
    ok(udps[0].get('cli') == '%s:55000' % PC, 'discovery records say the program side too: %s' % udps[0].get('cli'))


def t_consent_and_record():
    pm_state(running=False, log='', filters=[], calls=[], packets=PKTS, empty=EMPTY, fail_start=False)
    env = Fake(); c = N.Coordinator(env)
    s = c.tick()
    ok(s['state'] == 'idle' and not c.say, 'no NovaStar app open: nothing shown')
    env.procs = [LCT, {'name': 'UCenter_win.exe', 'pid': 9}]
    s = c.tick()
    ok(s['state'] == 'needs-consent' and s['action'] == 'allow' and 'NovaLCT is open · not recorded yet' == c.say, 'NovaLCT opens: "%s" + Allow recording' % c.say)
    for _ in range(3): c.tick()
    ok(env.launches == 0, 'no prompt before the tester allows it (consent rule)')
    s = c.allow()
    ok(s['ok'] and env.launches == 1, 'Allow recording: Windows’ prompt once (the worker started)')
    s = until(c, lambda s: s['state'] == 'recording', what='recording')
    ok(s['state'] == 'recording' and c.say.startswith('NovaLCT is open · recording'), 'recording: "%s"' % c.say)
    st = pm_state()
    ok(len(st['filters']) == N.MAX_FILTERS == 32 and ['OpenNova5201', '-p', '5201'] in st['filters'] and ['OpenNova3800', '-p', '3800'] in st['filters'],
       'filters: %d (pktmon allows 32): the main ports, the free ones the first H output cards (no processor seen yet)' % len(st['filters']))
    start = [x for x in st['calls'] if x.startswith('start')][-1]
    ok('--capture' in start and '--comp nics' in start and '--pkt-size 0' in start and '-m multi-file' in start and 'netcap-work' in start,
       'pktmon start: whole packets, one copy per adapter, a new file every 32 MB, into netcap-work: %s' % start[:160])
    for _ in range(4): c.tick(); time.sleep(0.2)
    ok(env.launches == 1, 'one prompt per session (no new prompt while it records)')
    env.procs = [{'name': 'UCenter_win.exe', 'pid': 9}]
    s = until(c, lambda s: s['state'] == 'saved', what='saved')
    ok(s['state'] == 'saved' and 'NovaLCT recording saved' in c.say, 'NovaLCT closed: stopped, converted, saved: "%s"' % c.say)
    st = pm_state()
    ok(not st['running'] and st['filters'] == [], 'pktmon stopped and its filters removed after the app closed')
    cap = captures()
    pc = [x for x in cap if x.endswith('.pcapng')]; nw = [x for x in cap if x.endswith('.nwl')]
    ok(len(pc) == 2 and len(nw) == 2 and all('NovaLCT_network' in x for x in pc) and sorted(x[:-7] for x in pc) == sorted(x[:-4] for x in nw),
       'two recorded files (rotation) -> vendor/captures, each with its .nwl of the same name: %s' % cap)
    recs = nwl(nw[0])
    head = recs[0]
    ok(head['kind'] == 'mark' and 'only listened' in head['text'] and 'NovaLCT (local ports' in head['text'], 'the .nwl says what it is: %s' % head['text'][:150])
    tg = [r for r in recs if r['kind'] == 'tg']
    ok({r.get('app') for r in tg} == {'NovaLCT', 'Open Nova'}, 'each frame says which program sent it: %s' % sorted({r.get('app') for r in tg}))
    ok(len([r for r in recs if r['kind'] == 'udp']) == 2, 'duplicates counted once in the saved recording')
    work = N.win_work_root()
    left = [os.path.join(r, f) for r, _, fs in os.walk(work) for f in fs if f.endswith(('.etl', '.pcapng'))]
    ok(not left, 'nothing left in netcap-work (the .etl files are ours and temporary): %s' % left)
    # the app opens again: same worker, no new prompt
    env.procs = [LCT]
    s = until(c, lambda s: s['state'] == 'recording', what='recording again')
    ok(s['state'] == 'recording' and env.launches == 1, 'NovaLCT opened again: recording again without a new prompt')
    # saved as it goes, nothing closed (user, 2026-12-02: "i shouldnt need to close nova or vmp to get the recording to save")
    keep, N.SAVE_EVERY_S = N.SAVE_EVERY_S, 1
    try:
        n0, calls0 = len(captures()), len(pm_state()['calls'])
        s = until(c, lambda s: len(captures()) > n0 and not c.importing, 30, 'a save while recording')
        ok(len(captures()) > n0 and s['state'] == 'recording' and pm_state()['running'],
           'while NovaLCT stays open, what is recorded so far is saved by itself (%d new files) and the recording goes on' % (len(captures()) - n0))
        cl = [x.split(' ')[0] for x in pm_state()['calls'][calls0:] if x != 'status']      # (status only asks: the recording goes on)
        ok(cl[:2] == ['stop', 'start'] and 'etl2pcap' in cl and cl.index('start') < cl.index('etl2pcap') and 'filter' not in cl[:cl.index('etl2pcap')],
           'a save is stop + start straight away (the port filters kept), the old part converted after: %s' % cl[:6])
        ok(' · saved ' in c.say, 'the line says when it last saved: "%s"' % c.say)
    finally:
        N.SAVE_EVERY_S = keep
    # Report a problem while recording
    n0 = len(captures())
    r = c.flush(30)
    ok(r.get('flushed') and len(captures()) > n0, 'Report a problem while recording: what was recorded so far saved (%s s, %d new files)' % (r.get('seconds'), len(captures()) - n0))
    s = c.tick()
    ok(s['state'] == 'recording' and pm_state()['running'], 'the recording goes on after the report')
    route = N.handle('net-status', {})
    ok(route['ok'] and 'state' in route and route['ports'] == N.PORTS, 'helper route net-status')
    c.quit()
    t0 = time.time()
    while c.handle.poll() is None and time.time() - t0 < 15: time.sleep(0.2)
    ok(c.handle.poll() is not None and not pm_state()['running'], 'quit (Open Nova closing): worker ended, pktmon stopped')
    c.tick()


def t_vmp():
    """A second tester: VMP + an MX40 Pro. VMP's service (VMP_XCenter) runs all the time and doesn't start a recording;
    VMP's own window does. COEX ports filtered; the REST call on 8001 decoded, tagged VMP; 9001 (HTTPS) kept, not readable."""
    pm_state(running=False, log='', filters=[], calls=[], packets=[COEX], fail_start=False)
    env = Fake(); c = N.Coordinator(env)
    env.procs = [{'name': 'VMP_XCenter.exe', 'pid': 11}, {'name': 'NeoController.exe', 'pid': 12}]
    s = c.tick()
    ok(s['state'] == 'idle' and not c.say, 'only VMP’s service (XCenter) running: nothing recorded, nothing shown')
    env.procs.append({'name': 'VMP.exe', 'pid': 13})
    s = c.tick()
    ok(s['state'] == 'needs-consent' and c.say == 'VMP is open · not recorded yet', 'VMP’s window opens: "%s"' % c.say)
    c.allow()
    s = until(c, lambda s: s['state'] == 'recording', what='VMP recording')
    f = [x[2] for x in pm_state()['filters']]
    ok(s['state'] == 'recording' and all(p in f for p in ('54622', '54623', '54624', '54700', '8001', '9001')), 'recording VMP; the COEX ports are filtered: %s' % [p for p in f if int(p) > 8000])
    n0 = set(captures())
    env.procs = [{'name': 'VMP_XCenter.exe', 'pid': 11}]
    s = until(c, lambda s: s['state'] == 'saved', what='VMP saved')
    new = sorted(set(captures()) - n0)
    nw = [x for x in new if x.endswith('.nwl')]
    ok(s['state'] == 'saved' and 'VMP recording saved' in c.say and len(nw) == 1 and 'VMP_network' in nw[0], 'VMP closed: saved %s' % new)
    recs = nwl(nw[0]) if nw else []
    ann = [r for r in recs if r['kind'] == 'udp']
    ok(len(ann) == 1 and ann[0]['proto'] == 'coex' and '"apiPort":8001' in ann[0].get('text', ''), 'the MX’s announcement (UDP 54622) decoded once, as COEX: %s' % [(r['proto'], r.get('text', '')[:40]) for r in ann])
    http = [r for r in recs if r['kind'] == 'http']
    ok(len(http) == 1 and http[0]['method'] == 'GET' and http[0]['url'] == 'http://%s:8001/api/v1/device/hw' % MX and http[0]['link'] == MX + ':8001'
       and http[0]['status'] == 200 and (http[0].get('resp') or {}).get('text', '').startswith('{'),
       'VMP’s REST call on 8001 decoded with its answer, body and all: %s' % [(r['method'], r['url'][:50], r.get('status')) for r in http])
    ok(all(r.get('app') == 'VMP' for r in http), 'each says it was VMP: %s' % [r.get('app') for r in http])
    ok(not any(':9001' in str(r.get('link', '')) for r in recs), '9001 (HTTPS) is in the .pcapng but not readable: no records from it')
    c.quit()
    t0 = time.time()
    while c.handle.poll() is None and time.time() - t0 < 15: time.sleep(0.2)
    c.tick()


def t_refused():
    pm_state(running=False, log='', filters=[], calls=[])
    env = Fake(); env.uac = 'no'; env.procs = [LCT]; c = N.Coordinator(env)
    c.tick(); c.allow()
    s = until(c, lambda s: s['state'] == 'refused', 5, 'refused')
    ok(s['state'] == 'refused' and 'answered No' in c.say and not s['action'], 'prompt answered No: "%s"' % c.say)
    for _ in range(3): c.tick()
    r = c.allow()
    ok(env.launches == 1 and not r['ok'], 'not asked again this session (Allow refused: %s)' % r.get('error', '')[:60])


def t_busy():
    other = os.path.join(TMP, 'someone', 'their.etl')
    pm_state(running=True, log=other, filters=[['theirs', '-p', '443']], calls=[], packets=PKTS)
    env = Fake(); env.procs = [LCT]; c = N.Coordinator(env)
    c.tick(); c.allow()
    s = until(c, lambda s: s['state'] == 'busy', 15, 'busy')
    st = pm_state()
    ok(s['state'] == 'busy' and 'in use by another program' in c.say, 'pktmon recording for someone else: "%s"' % c.say)
    ok(st['running'] and st['log'] == other and st['filters'] == [['theirs', '-p', '443']] and not any(x.startswith(('stop', 'filter', 'start')) for x in st['calls']),
       'their recording left alone (no stop, no filter change): calls %s' % st['calls'])
    pm_state(running=False, log='', filters=[])


def t_crash_recovery_and_parent_gone():
    # an earlier Open Nova session crashed while pktmon recorded into netcap-work: stopped and converted by the next worker
    old = os.path.join(N.win_work_root(), '20261101-120000-1', 'run1')
    os.makedirs(old, exist_ok=True)
    with open(os.path.join(old, 'nova.etl'), 'wb') as f: f.write(open(PKTS[0], 'rb').read())
    pm_state(running=True, log=os.path.join(old, 'nova.etl'), filters=[['OpenNova5201', '-p', '5201']], calls=[], packets=PKTS)
    dummy = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    env = Fake(); env.procs = [LCT]; env.parent = dummy.pid; c = N.Coordinator(env)
    n0 = len(captures())
    c.tick(); c.allow()
    s = until(c, lambda s: s['state'] == 'recording', 15, 'recording after recovery')
    calls = pm_state()['calls']
    ok(calls[:3] == ['status', 'stop', 'filter remove'], 'our own pktmon left by a crashed session: stopped first: %s' % calls[:4])
    until(c, lambda s: len(captures()) >= n0 + 2 and not c.importing, 15, 'its files')
    ok(len(captures()) >= n0 + 2, 'its recording converted and saved (%d new files: .pcapng + .nwl)' % (len(captures()) - n0))
    ok(not os.path.exists(os.path.join(old, 'nova.etl')), 'the crashed session’s .etl converted (and gone)')
    dummy.kill(); dummy.wait()
    t0 = time.time()
    while c.handle.poll() is None and time.time() - t0 < 15: time.sleep(0.2)
    st = pm_state()
    ok(c.handle.poll() is not None and not st['running'] and st['filters'] == [], 'the helper’s process gone: the worker stopped pktmon, removed its filters and ended')
    s = until(c, lambda s: s['state'] in ('failed', 'needs-consent'), 5, 'failed')
    ok(s['state'] == 'failed' and s['action'] == 'allow', 'the line says recording stopped, with Allow recording to start again: "%s"' % c.say)


def t_failed_start_retry():
    pm_state(running=False, log='', filters=[], calls=[], packets=PKTS, fail_start=True)
    env = Fake(); env.procs = [LCT]; c = N.Coordinator(env)
    c.tick(); c.allow()
    s = until(c, lambda s: s['state'] == 'failed', 15, 'failed')
    ok(s['state'] == 'failed' and s['action'] == 'allow' and 'driver failed' in c.error, 'pktmon start failed: "%s" (%s)' % (c.say, c.error[:60]))
    ok(pm_state()['filters'] == [], 'filters removed after the failed start')
    pm_state(fail_start=False)
    c.allow()
    s = until(c, lambda s: s['state'] == 'recording', 15, 'recording after retry')
    ok(s['state'] == 'recording' and env.launches == 1, 'Allow recording again: the running worker tries again (no new prompt)')
    c.quit()
    t0 = time.time()
    while c.handle.poll() is None and time.time() - t0 < 15: time.sleep(0.2)
    c.tick()


def t_other():
    env = Fake(); env.sup = (False, 'needs Windows 10 version 2004 or newer'); env.procs = [LCT]; c = N.Coordinator(env)
    s = c.tick()
    ok(s['state'] == 'unsupported' and 'not recorded' in c.say and not s['action'], 'old Windows: "%s" (%s)' % (c.say, c.tip))
    env.procs = []
    ok(c.tick()['state'] == 'off', 'old Windows, no app open: nothing shown')
    os.environ['OPENNOVA_NET_CAPTURE'] = '0'
    env2 = Fake(); env2.procs = [LCT]; c2 = N.Coordinator(env2)
    ok(c2.tick()['state'] == 'off' and not c2.say, 'OPENNOVA_NET_CAPTURE=0: off')
    del os.environ['OPENNOVA_NET_CAPTURE']
    e = N.Env()
    apps = e.apps([{'name': 'NovaLCT.exe', 'pid': 1}, {'name': 'VMP.exe', 'pid': 2}, {'name': 'UCenter_win.exe', 'pid': 3}, {'name': 'Unico.exe', 'pid': 4}]) if e.win else {}
    if e.win:
        ok(apps == {'NovaLCT': [1], 'VMP': [2], 'Unico': [4]}, 'the apps that start a recording (not their services): %s' % apps)
        sup = e.supported()
        ok(sup[0] == (N.win_build() >= N.PKTMON_MIN_BUILD and bool(N.pktmon_path())), 'this PC: pktmon usable = %s (%s, build %d)' % (sup[0], N.pktmon_path(), N.win_build()))
        o = N.win_owners({os.getpid()})
        ok(isinstance(o, dict), 'Windows’ connection table read (iphlpapi, read-only): %d entries' % len(o))
        on = e.owners([{'name': 'python.exe', 'pid': os.getpid()}])
        ok(isinstance(on, dict), 'owners() works on this PC')
    ok(all(p in N.PORTS for p in (80, 3800, 4001, 5201, 5232, 5353, 5800, 8088, 8001, 16602, 16605, 31220, 54700)),
       'ports: %d, NovaLCT (H output cards to 5232, Taurus 16602-16605, H web 80) + Unico (4001 / 5353 / 5800) + COEX + XCenter FTP' % len(N.PORTS))
    ok(N.handle('net-auto', {})['ok'], 'helper route net-auto')


NS = r'C:\Program Files\Nova Star'


def t_generic_programs():
    """ANY NovaStar program with a window starts a recording (not a fixed list); services, installers, Open Nova itself and
    look-alike names (NovaBackup, Novation, a user called NovaStar) never do."""
    import vendortap as V
    e = Fake()
    procs = [
        {'name': 'CabinetTool.exe', 'pid': 101, 'path': r'C:\Users\you\AppData\Roaming\Nova Star\CabinetTool\Bin\CabinetTool.exe', 'window': True, 'session': 1},
        {'name': 'SmartLCT.exe', 'pid': 102, 'path': NS + r'\SmartLCT\SmartLCT.exe', 'window': True, 'session': 1},
        {'name': 'Hidden.exe', 'pid': 103, 'path': NS + r'\Hidden\Hidden.exe', 'window': False, 'session': 1},
        {'name': 'MarsServerProvider.exe', 'pid': 104, 'path': NS + r'\x\MarsServerProvider.exe', 'window': True, 'session': 1},
        {'name': 'DeviceCenter.exe', 'pid': 105, 'path': NS + r'\x\DeviceCenter.exe', 'window': True, 'session': 1},
        {'name': 'Nova.CabinetLightTool.AutoUpdater.exe', 'pid': 106, 'path': NS + r'\CabinetTool\Bin\AutoUpdater\Nova.CabinetLightTool.AutoUpdater.exe', 'window': True, 'session': 1},
        {'name': 'unins000.exe', 'pid': 107, 'path': NS + r'\CabinetTool\unins000.exe', 'window': True, 'session': 1},
        {'name': 'NovaBackup.exe', 'pid': 108, 'path': r'C:\Program Files\NovaBackup\NovaBackup.exe', 'window': True, 'session': 1},
        {'name': 'Components.exe', 'pid': 109, 'path': r'C:\Program Files\Novation\Components.exe', 'window': True, 'session': 1},
        {'name': 'python.exe', 'pid': 110, 'path': NS + r'\Open Nova\python\python.exe', 'window': True, 'session': 1},
        {'name': 'ViPlex Express.exe', 'pid': 111, 'path': r'D:\Apps\ViPlex\ViPlex Express.exe', 'window': True, 'session': 1, 'company': "Nova | Xi'an NovaStar Tech Co.,Ltd. All Rights Reserved."},
        {'name': 'Other.exe', 'pid': 112, 'path': r'D:\Apps\Other\Other.exe', 'window': True, 'session': 1, 'company': 'Nova'},
        {'name': 'Svc.exe', 'pid': 113, 'path': NS + r'\x\Svc.exe', 'window': True, 'session': 0},
        {'name': 'NoDesk.exe', 'pid': 114, 'path': NS + r'\x\NoDesk.exe', 'window': None, 'session': 1},
        {'name': 'TestTool.exe', 'pid': 115, 'path': r'D:\Someone\TestTool.exe', 'window': True, 'session': 1},
        {'name': 'TestTool.exe', 'pid': 116, 'path': NS + r'\CabinetTool\Bin\NovaTestTool\TestTool.exe', 'window': True, 'session': 1},
        {'name': 'NovaLCT.exe', 'pid': 117},
        {'name': 'whatever.exe', 'pid': os.getpid(), 'path': NS + r'\x\whatever.exe', 'window': True, 'session': 1},
    ]
    apps = e.apps(procs)
    ok(apps == {'CabinetTool': [101], 'SmartLCT': [102], 'ViPlex Express': [111], 'NoDesk': [114], 'NovaStar TestTool': [116], 'NovaLCT': [117]},
       'recording starts for CabinetTool, any NovaStar program with a window (by its folder / publisher), not for services, '
       'updaters, uninstallers, NovaBackup, Novation, a bare "Nova" publisher, a session-0 program, Open Nova, another vendor’s TestTool: %s' % sorted(apps))
    pn = e._pidnames(procs)
    ok(pn.get(104) == 'MarsServerProvider' and pn.get(102) == 'SmartLCT' and pn.get(103) == 'Hidden' and pn.get(os.getpid()) == 'Open Nova' and 108 not in pn,
       'recordings are tagged with every NovaStar program, services and windowless ones too, by name: %s' % {k: v for k, v in pn.items() if k in (102, 103, 104)})
    hns = '\\'.join(('C:', 'Users', 'NovaStar'))   # a tester whose own home folder is called NovaStar (built from parts: no real home path in the repo)
    ok(not V.is_nova_path(hns + r'\AppData\Local\Programs\Code\Code.exe', home=hns)
       and V.is_nova_path(hns + r'\AppData\Roaming\Nova Star\X\X.exe', home=hns)
       and not V.is_nova_path(r'C:\Program Files\Nova Starling\x.exe') and V.is_nova_path('/Applications/NovaStar VMP.app/Contents/MacOS/VMP'),
       'whole words only: a user named NovaStar, "Nova Starling" don’t count; "NovaStar VMP.app" does')
    # macOS [I]: the main executable of an .app from NovaStar (folder / bundle id), not its helpers
    class FakeMac(Fake):
        win, mac = False, True
    m = FakeMac()
    mp = [{'name': 'SmartLCT', 'pid': 1, 'path': '/Applications/NovaStar SmartLCT.app/Contents/MacOS/SmartLCT'},
          {'name': 'ViPlex', 'pid': 2, 'path': '/Applications/ViPlex.app/Contents/MacOS/ViPlex', 'bundle': 'com.novastar.viplex'},
          {'name': 'Helper', 'pid': 3, 'path': '/Applications/NovaStar X.app/Contents/Frameworks/H.app/Contents/MacOS/Helper'},
          {'name': 'Components', 'pid': 4, 'path': '/Applications/Novation Components.app/Contents/MacOS/Components', 'bundle': 'com.novationmusic.components'},
          {'name': 'Unico', 'pid': 5, 'path': '/Applications/Unico.app/Contents/MacOS/Unico'},
          {'name': 'CabinetTool', 'pid': 6, 'path': '/Applications/CabinetTool.app/Contents/MacOS/CabinetTool'}]
    ma = m.apps(mp)
    ok(ma == {'SmartLCT': [1], 'ViPlex': [2], 'Unico': [5], 'CabinetTool': [6]}, 'macOS: NovaStar .apps by folder name / bundle id, not their helpers or Novation: %s' % sorted(ma))


def t_filters():
    """pktmon's 32 filters: the main ports, then the processors' addresses (all of their traffic), then the first H cards."""
    f0 = N.win_filters([])
    ok(len(f0['ports']) == 32 and not f0['ips'] and 80 not in f0['ports'] and 5201 in f0['ports'], 'no processor seen: 32 port filters, never port 80 on its own')
    ips = ['192.168.0.%d' % i for i in range(10, 30)]
    f = N.win_filters(['8.8.8.8', '127.0.0.1', '224.0.0.1', '192.168.0.255'] + ips)
    ok(len(f['ports']) + len(f['ips']) == 32 and f['ips'] == ips[:N.MAX_IPS] and f['ports'] == N.FILTER_PORTS,
       'processors seen: an address filter each (%d at most, private only), the main ports always kept' % N.MAX_IPS)
    f1 = N.win_filters(['10.0.0.5'])
    ok(f1['ips'] == ['10.0.0.5'] and len(f1['ports']) == 31 and 5212 in f1['ports'] and 5213 not in f1['ports'], 'one processor: one H card port filter makes room for it')
    tcp = [('192.168.0.20', 51000, '192.168.0.10', 5201, 7), ('192.168.0.20', 51001, '192.168.0.11', 80, 7), ('192.168.0.20', 51002, '8.8.8.8', 5200, 7),
           ('127.0.0.1', 51003, '127.0.0.1', 19100, 7), ('192.168.0.20', 51004, '192.168.0.12', 443, 7), ('192.168.0.20', 51005, '192.168.0.12', 5200, 99),
           ('192.168.0.20', 51006, '192.168.0.20', 8001, 7)]
    ok(N.peers_of(tcp, {7}) == ['192.168.0.10', '192.168.0.11'], 'processors from the connection table: private, on a NovaStar port, '
       'of the NovaStar programs (not loopback, internet, 443, others, this PC): %s' % N.peers_of(tcp, {7}))
    import netcap_worker as W
    W.A.clear(); W.A['ranges'] = N.tcpdump_ranges()
    mf = W.mac_filter()
    ok('portrange 5200-5232' in mf and 'portrange 16602-16605' in mf and 'port 3800' in mf and '(tcp port 80 and (net 10.0.0.0/8' in mf and ' port 80 or' not in mf,
       'macOS / Linux tcpdump: every NovaStar port range, port 80 to private addresses only: %s…' % mf[:90])
    ok(W._ips(['192.168.0.10', '8.8.8.8', '127.0.0.1', '10.1.2.3; rm -rf /', 'x']) == ['192.168.0.10'] and W._ports(['5200', '0', '70000', 'a', 5200, 3800]) == [5200, 3800],
       'the elevated worker takes only private IPv4 addresses and real port numbers from the control file')


def t_generic_record():
    """A NovaStar program not in any list (SmartLCT) is recorded: its processor gets an address filter (a cut with the new
    filters, the recording goes on), files are named after it, and REPORT.md has its row with times."""
    pm_state(running=False, log='', filters=[], calls=[], packets=PKTS, empty=EMPTY, fail_start=False)
    env = Fake(); smart = {'name': 'SmartLCT.exe', 'pid': 5151, 'path': NS + r'\SmartLCT\SmartLCT.exe', 'window': True, 'session': 1}
    env.procs = [smart]
    c = N.Coordinator(env)
    s = c.tick()
    ok(s['state'] == 'needs-consent' and c.say == 'SmartLCT is open · not recorded yet', 'SmartLCT (no list knows it) open: "%s"' % c.say)
    c.allow()
    s = until(c, lambda s: s['state'] == 'recording', what='SmartLCT recording')
    starts0 = pm_state().get('starts', 0)
    keep, N.FILTER_GAP_S = N.FILTER_GAP_S, 0
    try:
        env.peerlist = ['192.168.0.10', '8.8.8.8']
        s = until(c, lambda s: ['OpenNovaIP1', '-i', '192.168.0.10'] in pm_state()['filters'] and pm_state().get('running') and s['state'] == 'recording', 20, 'the address filter')
        st = pm_state()
        ok(['OpenNovaIP1', '-i', '192.168.0.10'] in st['filters'] and len(st['filters']) == 32 and not any('8.8.8.8' in x for x in st['filters'])
           and ['OpenNova5213', '-p', '5213'] not in st['filters'] and st.get('starts', 0) > starts0 and s['state'] == 'recording',
           'a processor seen: the recorder restarts with its address filter (32 filters, an internet address never), and goes on')
        ok(any('192.168.0.10' in m for m in env.marks), 'the recorder marks say which processor was added')
        n = len(pm_state()['calls']); c.tick(); c.tick()
        ok(not any(x.startswith('filter') for x in pm_state()['calls'][n:]), 'the same processor again: no new filters')
    finally:
        N.FILTER_GAP_S = keep
    st = c.status()
    ok(st['processors'] == ['192.168.0.10'] and st['notRecorded'] == N.LOOPBACK_NOTE and 'SmartLCT' in st['programs'], 'status: processors, what isn’t recorded (loopback), the programs')
    n0 = set(captures())
    env.procs = []
    s = until(c, lambda s: s['state'] == 'saved', what='SmartLCT saved')
    new = sorted(set(captures()) - n0)
    ok(any('SmartLCT_network' in x and x.endswith('.nwl') for x in new), 'its recording is named after it: %s' % new)
    md = '\n'.join(N.report_md(c))
    row = [l for l in md.splitlines() if l.startswith('| SmartLCT |')]
    ok('| Program | Open | Recorded | Not recorded because |' in md and row and row[0].count('–') >= 2 and 'now' not in row[0],
       'REPORT.md: a row per program with open from–to and recorded from–to: %s' % (row[:1]))
    ok(row and 'already open when Open Nova started' in row[0] and 'not allowed yet' in row[0], 'and why not: open before Open Nova, Allow recording not clicked yet')
    ok(N.LOOPBACK_NOTE in md and '192.168.0.10' in md and 'loopback' in md, 'REPORT.md says what is filtered and that loopback isn’t recorded')
    c.quit()
    t0 = time.time()
    while c.handle.poll() is None and time.time() - t0 < 15: time.sleep(0.2)
    c.tick()


def t_report_reasons():
    env = Fake(); env.uac = 'no'; c = N.Coordinator(env)
    c.tick()
    env.procs = [LCT]
    c.tick(); c.allow()
    until(c, lambda s: s['state'] == 'refused', 5, 'refused')
    env.procs = []; c.tick()
    md = '\n'.join(N.report_md(c))
    row = [l for l in md.splitlines() if l.startswith('| NovaLCT |')]
    ok(row and '| — |' in row[0] and 'answered No' in row[0] and 'already open' not in row[0], 'a refused prompt: never recorded, and why: %s' % row[:1])
    env2 = Fake(); env2.sup = (False, 'needs Windows 10 version 2004 or newer'); env2.procs = [LCT]; c2 = N.Coordinator(env2)
    c2.tick()
    row = [l for l in '\n'.join(N.report_md(c2)).splitlines() if l.startswith('| NovaLCT |')]
    ok(row and 'this computer can’t record: needs Windows 10' in row[0], 'unsupported: said so: %s' % row[:1])


# ------------------------------------------------------------------ Record now: a processor's web page, by hand
HW, BR = '10.20.30.40', '10.20.30.5'                                # an H and this computer's browser
USER, PW, TOKEN = 'OlEjflmqZcU=', 'c2VjcmV0cGFzcw==', 'eyJ0b2tlbi5hYmMtMTIz'   # a login as the web page sends it, and its session


class Web:
    """The packets of one TCP connection between the browser and the H's web page (or any other port)."""
    def __init__(self, port, cport): self.p, self.c, self.a, self.b, self.n, self.pk = port, cport, 1000, 9000, cport % 1000, []

    def put(self, t, data, up):
        for i in range(0, len(data), 1400):
            d = data[i:i + 1400]; self.n += 1
            if up: self.pk.append((t, ip_pkt(BR, HW, 6, tcp(self.c, self.p, self.a, d), self.n))); self.a += len(d)
            else: self.pk.append((t, ip_pkt(HW, BR, 6, tcp(self.p, self.c, self.b, d), self.n))); self.b += len(d)

    def ask(self, t, first, body=b'', head=''): self.put(t, ('%s HTTP/1.1\r\nHost: %s\r\n%sContent-Length: %d\r\n\r\n' % (first, HW, head, len(body))).encode() + body, True)

    def say(self, t, body, head=''): self.put(t, ('HTTP/1.1 200 OK\r\n%sContent-Length: %d\r\n\r\n' % (head, len(body))).encode() + body, False)


def ws_frame(b, mask=None):
    h = bytes([0x81, (0x80 if mask else 0) | (len(b) if len(b) < 126 else 126)]) + (struct.pack('>H', len(b)) if len(b) >= 126 else b'')
    return h + (mask + bytes(x ^ mask[i % 4] for i, x in enumerate(b)) if mask else b)


def pcap(pkts):
    """[(t, bytes)] -> a .pcap (Ethernet), as tcpdump -w writes one."""
    return b'\xd4\xc3\xb2\xa1' + struct.pack('<HHiIII', 2, 4, 0, 0, 262144, 1) + b''.join(
        struct.pack('<IIII', int(t), int(round(t % 1 * 1e6)) % 1000000, len(p), len(p)) + p for t, p in pkts)


BIG = b'function page(){return 1}\n' * 4000                        # a script of the page (104 KB)


def web_parts(t0=1766000000.0):
    """The H's page being used, cut in two by a save: a login, calls with its token, a gzipped chunked answer; a script whose
    answer goes on over the cut; a WebSocket on a port nobody knows, opened before the cut and used after it."""
    w = Web(80, 50001)
    w.ask(t0, 'POST /api/user/login', json.dumps({'username': USER, 'password': PW, 'verifyId': '', 'verifyCode': '', 'deviceId': 0}).encode())
    w.say(t0 + .1, json.dumps({'status': 0, 'msg': 'ok', 'data': {'token': TOKEN, 'userName': 'admin'}}).encode())
    w.ask(t0 + .2, 'POST /api/main/initStatus', b'{"deviceId":0}', 'token: %s\r\n' % TOKEN)
    z = gzip.compress(b'{"data":{"mainModelId":29965}}')
    w.put(t0 + .3, b'HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nTransfer-Encoding: chunked\r\n\r\n' + b'%x\r\n' % 10 + z[:10] + b'\r\n%x\r\n' % (len(z) - 10) + z[10:] + b'\r\n0\r\n\r\n', False)
    w.ask(t0 + 1, 'GET /js/app.js'); n = len(w.pk); w.say(t0 + 1.1, BIG)
    half = n + (len(w.pk) - n) // 2
    s = Web(8899, 50002)
    s.put(t0 + .5, b'GET /live HTTP/1.1\r\nHost: h\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n', True)
    s.put(t0 + .6, b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n' + ws_frame(b'{"screen":1}'), False)
    k = len(s.pk)
    s.put(t0 + 2, ws_frame(json.dumps({'cmd': 'brightness', 'value': 40, 'token': TOKEN}).encode(), b'abcd'), True)
    s.put(t0 + 2.1, ws_frame(b'{"brightness":40}'), False)
    a, b = w.pk[:half] + s.pk[:k], w.pk[half:] + s.pk[k:]
    key = lambda x: x[0]   # noqa: E731
    return [sorted(a, key=key), sorted(a[-2:] + b, key=key)]          # the new file starts before the old one ends


def secrets_in(name):
    with open(os.path.join(wirelog.DIAG_DIR, time.strftime('%Y-%m-%d'), 'vendor', 'captures', name), encoding='utf-8') as f: t = f.read()
    return [x for x in (USER, PW, TOKEN) if x in t]


def ended(c, env):
    c.quit(); t0 = time.time()
    while env.proc.poll() is None and time.time() - t0 < 20: time.sleep(0.2)
    return env.proc.poll() is not None


def t_hosts():
    """Which addresses may be recorded by hand: checked in the helper, and again in the elevated worker."""
    import netcap_worker as W
    ok(N.check_hosts(['10.20.30.40', ' 10.20.30.41 ', '10.20.30.40']) == (['10.20.30.40', '10.20.30.41'], ''), 'private addresses, once each')
    bad = ['8.8.8.8', '127.0.0.1', '0.0.0.0', '224.0.0.1', '255.255.255.255', '10.20.30.255', '10.20.30.40:80', 'h2.local', '', None, 7, '::1', '10.20.30.40 or 1=1', '10.20.30.40; reboot', "10.20.30.40'", '10.20.30', '10.20.30.040']
    got = [x for x in bad if N.check_hosts([x])[0] or not N.check_hosts([x])[1]]
    ok(not got and not W._ips(bad), 'internet, loopback, broadcast, ports, names, IPv6, shell text: refused by both: %s' % got)
    ok(not N.check_hosts([])[0] and not N.check_hosts(None)[0] and 'at most' in N.check_hosts(['10.20.30.%d' % i for i in range(1, 30)])[1], 'none or too many: said so')
    ok('own address' in N.check_hosts(['10.20.30.40'], lambda ip: True)[1], 'this computer’s own address: refused (all of its traffic would be recorded)')
    ok(N.Env().own('127.0.0.1') is True and N.Env().own('203.0.113.9') is False, 'own(): told from the address this computer would use')
    f = N.win_filters(['10.20.30.40'] + ['10.20.31.%d' % i for i in range(1, 20)])
    ok(f['ips'][0] == '10.20.30.40' and len(f['ips']) + len(f['ports']) == 32, 'Windows: the address chosen by hand is ahead of the others when the 32 filters run out')
    W.A.clear(); W.A['ranges'] = N.tcpdump_ranges()
    m = W.mac_filter(['10.20.30.40', '10.20.30.41', '8.8.8.8', 'x; y'])
    ok(m.startswith(W.mac_filter()) and m.endswith(' or port 54700 or host 10.20.30.40 or host 10.20.30.41') and '8.8' not in m and ';' not in m,
       'Mac: the port ranges, or everything to and from the addresses: …%s' % m[-70:])


def t_by_hand_windows():
    """No NovaStar app open: Record now records everything of the H; an app opens and closes meanwhile; Stop while one is open
    goes on with the normal recording; the files are named after it."""
    pm_state(running=False, log='', filters=[], calls=[], packets=[EMPTY], empty=EMPTY, fail_start=False)
    env = Fake(); env.own = lambda ip: False; c = N.Coordinator(env)
    s = c.tick()
    ok(s['manual'] == {'on': False, 'hosts': [], 'since': None} and s['state'] == 'idle', 'status has "manual": off')
    for body in ({'on': True, 'hosts': ['8.8.8.8']}, {'on': True}, {'on': True, 'hosts': 'x'}):
        r = c.record(body.get('on'), body.get('hosts'))
        ok(not r['ok'] and r['error'] and not r['manual']['on'] and env.launches == 0, 'not started: %s' % r.get('error'))
    part = os.path.join(TMP, 'hweb.pcapng')
    with open(part, 'wb') as f: f.write(pcapng(web_parts()[0]))
    pm_state(packets=[part])
    s = c.record(True, [HW])
    ok(s['ok'] and s['manual']['on'] and s['manual']['hosts'] == [HW] and s['manual']['since'] and env.launches == 1 and s['state'] == 'asking', 'Record now: the permission prompt at once (%s)' % c.say)
    s = until(c, lambda s: s['state'] == 'recording' and (c.ws or {}).get('bytes'), what='recording by hand')
    ok(c.say.startswith('Recording everything to 10.20.30.40 (') and 'login' in c.tip and s['action'] is None, 'the line: "%s"' % c.say)
    ok(['OpenNovaIP1', '-i', HW] in pm_state()['filters'] and len(pm_state()['filters']) == 32 and s['processors'] == [HW], 'pktmon: an address filter for it (all ports)')
    n0 = set(captures())
    env.procs = [LCT]; env.peerlist = ['10.20.30.41']; keep, N.FILTER_GAP_S = N.FILTER_GAP_S, 0
    try:
        until(c, lambda s: ['OpenNovaIP2', '-i', '10.20.30.41'] in pm_state()['filters'] and s['state'] == 'recording', what='NovaLCT meanwhile')
    finally: N.FILTER_GAP_S = keep
    ok(env.launches == 1 and 'NovaLCT' in c.say and ['OpenNovaIP1', '-i', HW] in pm_state()['filters'], 'NovaLCT opens meanwhile: recorded too, no new prompt: "%s"' % c.say)
    env.procs = []
    for _ in range(6): s = c.tick(); time.sleep(0.2)
    ok(s['state'] == 'recording' and s['manual']['on'] and pm_state()['running'], 'NovaLCT closes: the recording by hand goes on')
    s = c.record(True, [HW, '10.20.30.42'])
    s = until(c, lambda s: any('10.20.30.42' in x for x in pm_state()['filters']) and pm_state()['running'], what='a second address')
    ok(env.launches == 1 and s['manual']['hosts'] == [HW, '10.20.30.42'], 'another address added while it records: new filters, no new prompt')
    env.procs = [LCT]; c.tick()
    s = c.record(False)
    ok(s['ok'] and not s['manual']['on'], 'Stop while NovaLCT is open')
    s = until(c, lambda s: s['state'] == 'recording' and c.man_end is None and not c.importing, 30, 'on with NovaLCT')
    ok(s['state'] == 'recording' and c.say.startswith('NovaLCT is open · recording') and pm_state()['running'] and not any(HW in x for x in pm_state()['filters']),
       'the normal recording goes on, without the address filter: "%s"' % c.say)
    new = sorted(set(captures()) - n0)
    hw = [x for x in new if 'H_web_page' in x]
    ok(any('H_web_page_NovaLCT_network' in x and x.endswith('.pcapng') for x in hw) and any(x.endswith('_whole.nwl') for x in hw),
       'files named H_web_page (with NovaLCT in it while that was open), and one .nwl of the whole: %s' % hw)
    head = nwl([x for x in hw if x.endswith('.nwl') and 'whole' not in x][0])[0]['text']
    ok('recorded by hand: everything to and from 10.20.30.40' in head, 'the .nwl says so: %s' % head[:120])
    md = '\n'.join(N.report_md(c))
    ok('| H web page |' in md, 'REPORT.md has its row')
    env.procs = []
    until(c, lambda s: s['state'] in ('saved', 'idle'), 30, 'NovaLCT saved')
    last = sorted(set(captures()) - set(new) - n0)
    ok(last and all('NovaLCT_network' in x and 'H_web' not in x for x in last), 'what came after Stop is NovaLCT’s only: %s' % last)
    ok(ended(c, env), 'quit: the recorder ends')


def t_by_hand_refused():
    """A No to Record now only ends that one; a No to Allow recording stays for the automatic recording, not for Record now."""
    pm_state(running=False, log='', filters=[], calls=[], packets=[EMPTY], empty=EMPTY, fail_start=False)
    env = Fake(); env.own = lambda ip: False; env.uac = 'no'; c = N.Coordinator(env)
    c.tick(); c.record(True, [HW])
    s = until(c, lambda s: s['state'] == 'refused', 5, 'refused')
    ok(s['state'] == 'refused' and not s['manual']['on'] and not s['refused'] and 'isn’t recorded' in c.say and 'asks again' in c.tip, 'Record now answered No: "%s" (%s)' % (c.say, c.tip))
    for _ in range(3): c.tick()
    ok(env.launches == 1, 'no new prompt by itself')
    c.record(True, [HW]); until(c, lambda s: s['state'] == 'refused' and env.launches == 2, 5, 'refused again')
    ok(env.launches == 2, 'Record now again: asked again')
    env.procs = [LCT]; s = c.tick()
    ok(s['action'] == 'allow', 'NovaLCT opens after that: Allow recording is offered (%s)' % c.say)
    c.allow(); s = until(c, lambda s: s['refused'], 5, 'the automatic one refused')
    n = env.launches; r = c.allow()
    ok(not r['ok'] and env.launches == n, 'Allow recording answered No: that stays for this session')
    env.uac = 'yes'; c.record(True, [HW])
    s = until(c, lambda s: s['state'] == 'recording', what='recording after a No')
    ok(s['state'] == 'recording' and env.launches == n + 1 and not s['refused'], 'Record now still asks, and records')
    env.procs = []; c.record(False)
    s = until(c, lambda s: c.man_end is None and s['state'] not in ('saving', 'recording'), 30, 'stopped')
    ok('Nothing was recorded from 10.20.30.40' in c.say or s['state'] in ('saved', 'failed'), 'stopped with nothing heard: "%s"' % c.say)
    ended(c, env)
    # stopped while the prompt is still up, then answered No: nothing sticks
    env = Fake(); env.own = lambda ip: False; env.uac = 'no'; c = N.Coordinator(env); go = []
    real = env.launch
    env.launch = lambda d: (time.sleep(0.8), go.append(1), real(d))[2]
    c.record(True, [HW]); c.record(False)
    until(c, lambda s: go and not c.launching and c.man_end is None, 5, 'the late No')
    ok(not c.refused and not c.man['on'] and c.man_end is None, 'Stop while the prompt is up, then No: Allow recording isn’t used up')
    # pktmon in use by another program
    pm_state(running=True, log=os.path.join(TMP, 'x', 'their.etl'))
    env = Fake(); env.own = lambda ip: False; c = N.Coordinator(env); c.record(True, [HW])
    s = until(c, lambda s: s['state'] == 'busy', 15, 'busy')
    ok(s['state'] == 'busy' and not s['manual']['on'] and 'in use by another program' in c.say and pm_state()['running'], 'pktmon busy: "%s"' % c.say)
    pm_state(running=False, log='', filters=[])
    s = c.record(True, [HW]); s = until(c, lambda s: s['state'] == 'recording', 15, 'recording once it is free')
    ok(s['state'] == 'recording' and env.launches == 2, 'and once it is free, Record now works')
    c.record(False); ended(c, env)
    # what can't: turned off, too old, Linux
    os.environ['OPENNOVA_NET_CAPTURE'] = '0'
    r = N.Coordinator(env).record(True, [HW]); del os.environ['OPENNOVA_NET_CAPTURE']
    ok(not r['ok'] and 'turned off' in r['error'], 'OPENNOVA_NET_CAPTURE=0: %s' % r['error'])
    env = Fake(); env.own = lambda ip: False; env.sup = (False, 'needs Windows 10 version 2004 or newer')
    ok('needs Windows 10' in N.Coordinator(env).record(True, [HW])['error'], 'old Windows: said so')
    env = Fake(); env.own = lambda ip: False; env.win = env.mac = False
    ok('Wireshark' in N.Coordinator(env).record(True, [HW])['error'], 'Linux: said so')
    keep, N.AUTO = N.AUTO, N.Coordinator(env)
    ok(N.handle('/api/hw/vendor/net-record', {'on': True, 'hosts': [HW]})['error'] == N.handle('net-record', {'on': True, 'hosts': [HW]})['error']
       and N.handle('net-record', {'on': False})['ok'] and 'manual' in N.handle('net-status', {}), 'helper route net-record (with or without its path)')
    N.AUTO = keep


# ------------------------------------------------------------------ the Mac: the real worker, a stand-in tcpdump
TD = os.path.join(TMP, 'tcpdump_standin.py')
TDSTATE = os.path.join(TMP, 'tcpdump_state.json')
with open(TD, 'w', encoding='utf-8', newline='\n') as f:
    f.write(r"""import json, os, sys, time
a = sys.argv[1:]; ifc = a[a.index('-i') + 1]; w = a[a.index('-w') + 1]
d = os.path.dirname(os.path.abspath(__file__)); st = json.load(open(os.path.join(d, 'tcpdump_state.json')))
n = len([x for x in os.listdir(d) if x.startswith('tdcall_%s_' % ifc)])
json.dump({'argv': a, 'at': time.time()}, open(os.path.join(d, 'tdcall_%s_%d.json' % (ifc, n)), 'w'))
if ifc in st['fail']: sys.stderr.write('tcpdump: %s\n' % st['fail'][ifc]); sys.exit(1)
files = st['packets'].get(ifc) or []
src = files[n] if n < len(files) else []
for k, p in enumerate(src or ['']):
    with open(w + (str(k) if k else ''), 'wb') as o: o.write(open(p, 'rb').read() if p else bytes.fromhex('d4c3b2a1020004000000000000000000' + '0000040001000000'))
sys.stderr.write('tcpdump: listening on %s, link-type EN10MB (Ethernet), capture size 262144 bytes\n' % ifc); sys.stderr.flush()
t0 = time.time()
while time.time() - t0 < 90: time.sleep(0.1)
""")


def td_state(**kw):
    with open(TDSTATE, 'w', encoding='utf-8') as f: json.dump(dict({'fail': {}, 'packets': {}}, **kw), f)
    for x in os.listdir(TMP):
        if x.startswith('tdcall_'): os.remove(os.path.join(TMP, x))


def td_calls(ifc):
    out = []
    for i in range(50):
        p = os.path.join(TMP, 'tdcall_%s_%d.json' % (ifc, i))
        if not os.path.isfile(p): break
        with open(p, encoding='utf-8') as f: out.append(json.load(f))
    return out


class FakeMacRec(Fake):
    win, mac = False, True
    ifaces = 'en0,en9'

    def __init__(self): Fake.__init__(self); self.proc = None

    def own(self, ip): return False

    def work_root(self): return os.path.join(TMP, 'mac home', 'Library', 'Application Support', 'OpenNova', 'netcap-work')   # a space, as on a Mac

    def owners(self, procs): return {}

    def peers(self, procs): return []

    def launch(self, d):
        self.launches += 1
        if self.uac == 'no': return {'ok': False, 'state': 'refused', 'error': 'the password dialog was cancelled'}
        if self.uac == 'mute': return {'ok': True, 'handle': None}
        self.proc = subprocess.Popen([sys.executable, '-I', '-S', '-B', N.WORKER] + N.worker_args(d) + ['--tcpdump', TD, '--backend', 'tcpdump', '--ifaces', self.ifaces],
                                     stdout=subprocess.DEVNULL, stderr=open(os.path.join(TMP, 'worker_err.txt'), 'a'))
        return {'ok': True, 'handle': None}

    def alive(self, handle, ws): return self.proc is not None and self.proc.poll() is None if (ws or {}).get('pid') else True


def pcap_file(name, pkts):
    p = os.path.join(TMP, name)
    with open(p, 'wb') as f: f.write(pcap(pkts))
    return p


def t_mac_record():
    """Record now on the Mac, the H on a USB network adapter (en9): two files by size, a cut, Stop, everything decoded."""
    a, b = web_parts()
    td_state(packets={'en9': [[pcap_file('web0.pcap', a[:6]), pcap_file('web1.pcap', a[6:])], [pcap_file('web2.pcap', b)]]})
    env = FakeMacRec(); c = N.Coordinator(env); n0 = set(captures())
    s = c.record(True, [HW])
    ok(s['state'] == 'asking' and 'macOS is asking for your password' in c.say and env.launches == 1, 'Mac, Record now: "%s"' % c.say)
    s = until(c, lambda s: s['state'] == 'recording' and (c.ws or {}).get('bytes'), what='Mac recording')
    ok(s['state'] == 'recording' and c.say.startswith('Recording everything to 10.20.30.40 (') and s['manual']['on'], 'recording: "%s"' % c.say)
    v = td_calls('en9')[0]['argv']
    ok(v[:9] == ['-i', 'en9', '-s', '0', '-U', '-n', '-C', '32', '-w'] and v[9].endswith('nova_en9.pcap') and v[-1].endswith(' or host 10.20.30.40') and 'portrange 5200-5232' in v[-1] and len(td_calls('en0')) == 1,
       'one tcpdump per interface, the filter one argument (ports, or the whole H): … %s' % v[-1][-40:])
    ok(s['filters']['ips'] == [HW] and 'ranges' in s['filters'], 'status: filters')
    work = c.dir
    s = c.record(True, [HW, '10.20.30.41'])                    # other addresses: tcpdump's filter is fixed, so a cut
    s = until(c, lambda s: len(td_calls('en9')) == 2 and c.ws.get('cut') == c.cut and not c.importing and s['state'] == 'recording', 30, 'the cut')
    v = td_calls('en9')
    ok(len(v) == 2 and v[1]['argv'][-1].endswith(' or host 10.20.30.40 or host 10.20.30.41') and env.launches == 1 and s['state'] == 'recording', 'another address: tcpdump again with the new filter, no new password, still recording')
    with open(os.path.join(work, 'worker.log'), encoding='utf-8') as f: lg = f.read()
    ok(lg.count('capturing on en0, en9') == 2 and lg.rindex('capturing on') < lg.index('saved (cut'), 'the new tcpdumps listen before the old ones stop (no gap)')
    new = sorted(x for x in set(captures()) - n0 if 'earlier' not in x)     # an earlier test's leftovers may come in meanwhile
    ok([x for x in new if x.endswith('.pcap')] and all('H_web_page_network_en9_' in x for x in new) and len(new) == 4, 'saved as it goes: both files (.pcap and .pcap1), named for the adapter; en0’s empty one not: %s' % new)
    ok(' · saved ' in c.say, '"%s"' % c.say)
    s = c.record(False)
    s = until(c, lambda s: s['state'] == 'saved' and c.man_end is None and not c.importing, 30, 'Mac saved')
    new = sorted(set(captures()) - n0)
    whole = [x for x in new if x.endswith('_network_en9_whole.nwl')]
    ok(s['state'] == 'saved' and 'H web page recording saved' in c.say and len(whole) == 1 and not s['manual']['on'], 'Stop: "%s", %d files' % (c.say, len(new)))
    nw = [x for x in new if x.endswith('.nwl')]
    ok(not [x for x in nw if secrets_in(x)], 'no login, password or token in any .nwl: %s' % [secrets_in(x) for x in nw])
    R = nwl(whole[0]) if whole else []
    http = {r['url'].split(HW, 1)[1]: r for r in R if r['kind'] == 'http'}
    ok(sorted(http) == [':80/api/main/initStatus', ':80/api/user/login', ':80/js/app.js', ':8899/live'], 'decoded: the web page on 80 and a port nobody knows: %s' % sorted(http))
    ok('29965' in json.dumps(http[':80/api/main/initStatus']['resp']) and http[':80/api/main/initStatus']['reqh']['token'] == '<hidden>', 'a chunked gzipped answer unpacked; the token header masked')
    ok((http[':80/js/app.js'].get('resp') or {}).get('text', '').encode() == BIG and not http[':80/js/app.js'].get('incomplete'), 'an answer that went on over the cut is whole (%d bytes)' % len(BIG))
    wsr = [r for r in R if r['kind'] == 'ws']
    ok([r['dir'] for r in wsr] == ['rx', 'tx', 'rx'] and '"brightness"' in wsr[1]['text'] and wsr[2]['text'] == '{"brightness":40}', 'the WebSocket’s frames after the cut too, the browser’s unmasked: %s' % [r.get('text', '')[:40] for r in wsr])
    ok('2 saved parts' in R[0]['text'] or '3 saved parts' in R[0]['text'], R[0]['text'][:110])
    mir = os.path.join(wirelog.DIAG_DIR, 'netcap-work', os.path.basename(work))
    got = sorted(os.listdir(mir)) if os.path.isdir(mir) else []
    ok({'worker.log', 'worker.json', 'control.json', 'run1_tcpdump_en9.txt'} <= set(got) and not any('.pcap' in x for x in got), 'the recorder’s own logs are in diagnostics for a report: %s' % got)
    ok(not [f for _, _, fs in os.walk(work) for f in fs if '.pcap' in f], 'no packets left in the Mac’s work folder')
    # again without a new password; NovaLCT (not by hand) after it
    td_state(packets={'en9': [[pcap_file('web3.pcap', a)]]})
    env.procs = [{'name': 'NovaLCT', 'pid': 77}]
    s = until(c, lambda s: s['state'] == 'recording', what='NovaLCT on the Mac')
    ok(env.launches == 1 and c.say.startswith('NovaLCT is open · recording') and 'host ' not in td_calls('en9')[0]['argv'][-1], 'NovaLCT opens later: recorded as always, no new password, no address in the filter')
    env.procs = []
    until(c, lambda s: s['state'] == 'saved' and not c.importing, 30, 'NovaLCT saved')
    ok(ended(c, env), 'quit: the worker ends')
    c.leftovers_done = False; c2 = N.Coordinator(env); env.proc = None; c2.env.alive = lambda h, ws: False; c2._leftovers()
    ok(not os.path.exists(work), 'the next start removes the finished session’s work folder')


def t_mac_fails():
    """Why it doesn't record, in plain words, with tcpdump's own; and clicking Record now again tries again."""
    no = 'en0: You don’t have permission to capture on that device'
    td_state(fail={'en0': no, 'en9': no})
    env = FakeMacRec(); c = N.Coordinator(env); c.record(True, [HW])
    s = until(c, lambda s: s['state'] == 'failed', 20, 'Mac failed')
    ok(s['state'] == 'failed' and 'permission to capture' in s['error'] and 'permission to capture' in c.tip and not s['manual']['on'], 'tcpdump didn’t start: "%s" (%s)' % (c.say, c.tip))
    time.sleep(1.2); s = c.tick()
    ok(s['state'] == 'failed' and 'permission' in c.tip, 'it stays said')
    td_state(packets={'en9': [[pcap_file('w.pcap', web_parts()[0])]]}, fail={'en0': 'en0: That device is not up'})
    c.record(True, [HW]); s = until(c, lambda s: s['state'] == 'recording', 20, 'recording the second time')
    ok(s['state'] == 'recording' and env.launches == 1, 'Record now again: the running recorder tries again, no new password')
    with open(os.path.join(c.dir, 'worker.log'), encoding='utf-8') as f: lg = f.read()
    ok('not on en0: tcpdump: en0: That device is not up' in lg, 'one interface that can’t be recorded doesn’t stop the others; the log says why')
    # Open Nova closes (crashes): the worker stops its tcpdumps and ends; the next start finds the file
    c.env.proc.terminate() if os.name != 'nt' else c.quit()
    t0 = time.time()
    while env.proc.poll() is None and time.time() - t0 < 20: time.sleep(0.2)
    ws = N._read_json(os.path.join(c.dir, 'worker.json'))
    ok(env.proc.poll() is not None and ws['state'] == 'done' and ws['converted'], 'ended from outside: tcpdump stopped, the file kept')
    n0 = set(captures())
    c2 = N.Coordinator(env); c2.env.alive = lambda h, w: False; c2._leftovers()
    new = sorted(set(captures()) - n0)
    ok(any('H_web_page_earlier_session_network_en9' in x for x in new), 'a recording not yet saved is found at the next start, still named for the H: %s' % new)
    # the password dialog cancelled
    env = FakeMacRec(); env.uac = 'no'; c = N.Coordinator(env); c.record(True, [HW])
    s = until(c, lambda s: s['state'] == 'refused', 10, 'cancelled')
    left = os.listdir(env.work_root())
    ok('the password dialog was cancelled' in c.say and c.dir is None and not any(os.listdir(os.path.join(env.work_root(), x)) == ['control.json'] for x in left), 'cancelled: "%s"; its private folder is gone' % c.say)
    fresh, old = (os.path.join(env.work_root(), x) for x in ('fresh', 'old'))
    for x in (fresh, old): os.makedirs(x)
    os.utime(old, (time.time() - 3600,) * 2); c._leftovers()
    ok(os.path.isdir(fresh) and not os.path.exists(old), 'a folder just made (another Open Nova’s password dialog) is left alone, an old empty one goes')
    # the recorder never answers
    env = FakeMacRec(); env.uac = 'mute'; c = N.Coordinator(env); keep, N.START_S = N.START_S, 0.5
    try:
        c.record(True, [HW]); s = until(c, lambda s: s['state'] == 'failed', 10, 'mute')
        ok(s['state'] == 'failed' and 'never answered' in s['error'] and not s['manual']['on'], 'nothing heard from the recorder: "%s"' % c.tip)
        for _ in range(3): s = c.tick()
        ok(env.launches == 1 and s['state'] == 'failed', 'no new password dialog by itself')
        N.START_S = 30.0; env.uac = 'yes'; td_state(packets={'en9': [[pcap_file('w.pcap', web_parts()[0])]]})
        c.record(True, [HW]); s = until(c, lambda s: s['state'] == 'recording', 20, 'after mute')
        ok(s['state'] == 'recording' and env.launches == 2, 'Record now again: a new password dialog, and it records')
    finally: N.START_S = keep
    c.record(False); until(c, lambda s: s['state'] == 'saved', 20, 'saved'); ended(c, env)
    c.tick(); c.tick()
    ok(c.dir is None and not c.consent, 'a recorder that ended is forgotten: the next one needs a click')


def t_mac_worker_parts():
    """The worker's pieces: an interface that comes later, giving root up, the order of the files."""
    import netcap_worker as W
    run = os.path.join(TMP, 'run [1]'); os.makedirs(run, exist_ok=True)
    for x in ('nova_en0.pcap', 'nova_en0.pcap1', 'nova_en0.pcap2', 'nova_en0.pcap10', 'nova_en9.pcap'):
        with open(os.path.join(run, x), 'wb') as f: f.write(b'x' * (24 if x == 'nova_en9.pcap' else 60))
    ok([os.path.basename(p) for p in W.mac_files(run)] == ['nova_en0.pcap', 'nova_en0.pcap1', 'nova_en0.pcap2', 'nova_en0.pcap10'] and not os.path.exists(os.path.join(run, 'nova_en9.pcap')),
       'files in the order tcpdump wrote them (2 before 10), an empty one removed')
    ok([N._iface(x) for x in ('nova_en9.pcap', 'nova_en9.pcap12', 'nova_en9-2.pcap1', 'nova_bridge0.pcap', 'nova.pcapng')] == ['en9', 'en9', 'en9', 'bridge0', ''], 'the adapter from the file name')
    W.A.clear(); W.A.update(dir=TMP, tcpdump=TD, ifaces='en0', ranges='5200', partmb='32'); td_state()
    keep = W.S.copy(); W.S.update(runDir=run, spec=[HW]); W.PROCS[:] = []; W._mac.update(retry={}, look=0, lost=0)
    try:
        W.A['ifaces'] = 'en0,en9,lo0,utun3,x;y'
        ok(W.mac_ifaces() == ['en0', 'en9'], 'only network adapters (no loopback, VPN tunnel, odd names)')
        ok(W.mac_alive() and len(W.PROCS) == 2, 'an interface that came while recording gets its tcpdump')
        t0 = time.time()
        while not (td_calls('en0') and td_calls('en9')) and time.time() - t0 < 10: time.sleep(0.1)
        v = td_calls('en0')[0]['argv']
        ok(v[9].endswith('nova_en0-2.pcap') and v[-1] == 'port 5200 or host 10.20.30.40' and '-Z' not in v, 'into a new file (nothing overwritten), the same filter: %s' % os.path.basename(v[9]))
        for x in W.PROCS: x['p'].kill(); x['p'].wait()
        W._mac.update(retry={'en0': (1e12, 5), 'en9': (1e12, 5)}, look=0)
        ok(W.mac_alive(), 'no tcpdump left: given a minute (a cable, a Mac waking up) …')
        W._mac['lost'] = time.time() - W.LOST_S - 1
        ok(not W.mac_alive(), '… then it says it ended')
    finally: W.S.clear(); W.S.update(keep); W.PROCS[:] = []
    # root: given up at once, only for the tester's own private folder; tcpdump then runs as that user
    class Pw: pw_uid, pw_gid, pw_name = 501, 20, 'you'
    class Pwd:
        @staticmethod
        def getpwuid(u):
            if u != 501: raise KeyError(u)
            return Pw
    class St: st_uid, st_mode = 501, 0o40700
    did = []
    fake = {'geteuid': lambda: 0, 'seteuid': lambda u: did.append(('uid', u)), 'setegid': lambda g: did.append(('gid', g)), 'umask': lambda m: did.append(('umask', m)), 'lstat': lambda p: St}
    had, pw0, keepR = {k: getattr(os, k, None) for k in fake}, sys.modules.get('pwd'), dict(W.R)
    try:
        for k, f in fake.items(): setattr(os, k, f)
        sys.modules['pwd'] = Pwd; W.IS_MAC = True
        W.A.clear(); W.A.update(dir='/x', uid='502', tcpdump='/tmp/evil')
        ok(W.mac_drop() and not did, 'an unknown user: refused')
        W.A['uid'] = '0'; ok(W.mac_drop() and not did, 'root itself: refused')
        W.A['uid'] = '501'; St.st_mode = 0o40777; ok('private' in W.mac_drop() and not did, 'a folder others can write in: refused')
        St.st_mode = 0o120700; ok(W.mac_drop() and not did, 'a link: refused'); St.st_mode = 0o40700
        St.st_uid = 99; ok(W.mac_drop() and not did, 'somebody else’s folder: refused'); St.st_uid = 501
        ok(W.mac_drop() == '' and did == [('umask', 0o77), ('gid', 20), ('uid', 501)] and W.R['user'] == 'you', 'root given up for the tester’s user (group first), private files')
        ok(W.mac_exe() == '/usr/sbin/tcpdump', 'as root only macOS’s own tcpdump, whatever it was told')
        del did[:]
        with W.as_root(): did.append('tcpdump')
        ok(did == [('uid', 0), 'tcpdump', ('uid', 501)], 'root again only around starting / stopping tcpdump')
        seen = []; pop = W.subprocess.Popen
        try:
            W.subprocess.Popen = lambda cmd, **k: seen.append((cmd, k)) or pop([sys.executable, '-c', ''])
            x = W.mac_one(run, 'en5', 'port 1 or host 10.20.30.40'); x['p'].wait()
        finally: W.subprocess.Popen = pop
        ok(seen[0][0][0] == '/usr/sbin/tcpdump' and seen[0][0][-3:] == ['-Z', 'you', 'port 1 or host 10.20.30.40'] and not seen[0][1].get('shell'), 'tcpdump … -Z <user> <filter>, never through a shell')
    finally:
        for k, f in had.items():
            if f is None: delattr(os, k)
            else: setattr(os, k, f)
        sys.modules.pop('pwd', None)
        if pw0: sys.modules['pwd'] = pw0
        W.IS_MAC = sys.platform == 'darwin'; W.R.clear(); W.R.update(keepR); W.A.clear()


def t_mac_script():
    """What osascript gets: odd folder names survive AppleScript and the shell; the shell line really runs."""
    cmd = N.mac_command('/Users/you/LED Wall Tech/Open Nova Mac/python/bin/python3', '/Users/you/Library/Application Support/it\'s "x" $HOME `a` \\b/w.py', N.worker_args('/tmp/a b'), 501)
    t = N.mac_script(cmd)
    ok(t.startswith('do shell script "') and t.endswith('" with administrator privileges') and '" with prompt "Open Nova records' in t and t.isascii(), 'do shell script "…" with prompt "…" with administrator privileges')
    body, i = '', len('do shell script "')
    while t[i] != '"':
        if t[i] == '\\': i += 1
        body += t[i]; i += 1
    ok(body == N.mac_shell(cmd), 'AppleScript’s quotes and backslashes undone = the shell line')
    first = body[:body.index(' --check 1 < /dev/null && { ')]
    ok(shlex.split(first) == cmd and body.endswith(' < /dev/null > /dev/null 2>&1 & }') and cmd[1:4] == ['-I', '-S', '-B'] and cmd[-2:] == ['--uid', '501'], 'the shell’s quotes undone = the command, spaces and all')
    sh = shutil.which('sh')
    if sh:
        d = os.path.join(TMP, "a b's"); os.makedirs(d, exist_ok=True); w = os.path.join(d, 'w.py'); out = os.path.join(d, 'out.txt')
        with open(w, 'w', encoding='utf-8', newline='\n') as f:
            f.write("import sys, time\nif '--check' in sys.argv:\n    sys.stderr.write('why not'); sys.exit(int(sys.argv[1]))\ntime.sleep(1.5); open(sys.argv[2], 'w').write('ran')\n")
        t0 = time.time(); r = subprocess.run([sh, '-c', N.mac_shell([sys.executable, w, '0', out])], stdout=subprocess.PIPE, stderr=subprocess.PIPE); dt = time.time() - t0
        t0 = time.time()
        while not os.path.isfile(out) and time.time() - t0 < 10: time.sleep(0.1)
        ok(r.returncode == 0 and os.path.isfile(out), 'run by a shell: the check, then the recorder in the background (the dialog is back after %.1f s)' % dt)
        os.remove(out); r = subprocess.run([sh, '-c', N.mac_shell([sys.executable, w, '1', out])], stdout=subprocess.PIPE, stderr=subprocess.PIPE); time.sleep(2)
        ok(r.returncode == 1 and r.stderr == b'why not' and not os.path.isfile(out), 'a failed check: its words come back, nothing is started')
    e = [N.mac_error(x) for x in ('0:215: execution error: User canceled. (-128)', '0:9: execution error: The administrator user name or password was incorrect. (-60005)',
                                  '12:99: execution error: its folder can’t be used: x (1)', '')]
    ok([x[0] for x in e] == ['refused', 'failed', 'failed', 'failed'] and 'administrator' in e[1][1] and e[2][1] == 'its folder can’t be used: x' and e[3][1], 'osascript’s errors in plain words: %s' % [x[1] for x in e])
    # the worker's own check (not root here)
    import netcap_worker as W
    d = os.path.join(TMP, 'chk'); os.makedirs(d, exist_ok=True); N._write_json(os.path.join(d, 'control.json'), {'want': 'on'})
    r = subprocess.run([sys.executable, '-I', '-S', '-B', N.WORKER, '--dir', d, '--tcpdump', TD, '--check', '1'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    ok((r.returncode == 0 and not r.stderr) if not W.IS_MAC else b'administrator' in r.stderr, '--check: fine here (on a Mac without root it says so)')
    r = subprocess.run([sys.executable, '-I', '-S', '-B', N.WORKER, '--dir', os.path.join(d, 'gone'), '--tcpdump', TD, '--check', '1'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    ok(r.returncode == 1 and r.stderr, '--check: a folder it can’t use is said: %s' % r.stderr.decode('utf-8', 'replace').strip()[:80])


def t_mac_places():
    """Where the Mac's root process reads and writes: never in a folder macOS guards, never what others can change."""
    home = os.path.join(TMP, 'home'); j = lambda *a: os.path.join(home, *a)   # noqa: E731
    ok(N.mac_work_root(home) == j('Library', 'Application Support', 'OpenNova', 'netcap-work') and not N.mac_guarded(N.mac_work_root(home) + '/x', home), 'the work folder: Application Support, not guarded')
    g = [N.mac_guarded(x, home) for x in (j('Downloads', 'ON', 'python'), j('Desktop', 'x'), j('documents', 'x'), j('Library', 'CloudStorage', 'x', 'y'), '/Volumes/STICK/x', j('Nextcloud', 'LED Wall Tech', 'python'), j('DocumentsOld', 'x'), '/usr/local/bin/python3')]
    ok(g == [True] * 5 + [False] * 3, 'guarded: Downloads, Desktop, Documents, cloud folders, external disks; not a plain folder in the home (Nextcloud)')
    v = 'python%d.%d' % sys.version_info[:2]
    base = j('Downloads', 'Open Nova', 'python')
    for f in (('bin', v), ('lib', 'lib%s.dylib' % v), ('lib', 'libtcl8.dylib'), ('lib', v, 'json', '__init__.py'), ('lib', v, 'test', 'big.py'), ('lib', v, 'site-packages', 'x.pth')):
        os.makedirs(os.path.dirname(os.path.join(base, *f)), exist_ok=True)
        with open(os.path.join(base, *f), 'w') as fh: fh.write('x')
    d = os.path.join(TMP, 'sess'); os.makedirs(d, exist_ok=True)
    keep = N.mac_open_to_others
    try:
        N.mac_open_to_others = lambda p: ''
        exe = N.mac_python(d, os.path.join(base, 'bin', v), base, home)
        got = sorted(os.path.relpath(os.path.join(r, f), d).replace('\\', '/') for r, _, fs in os.walk(d) for f in fs)
        ok(exe == os.path.join(d, 'python', 'bin', v) and got == sorted(['python/bin/' + v, 'python/lib/lib%s.dylib' % v, 'python/lib/%s/json/__init__.py' % v]),
           'Open Nova in Downloads: its Python is copied to the private folder (without tests, site-packages): %s' % got)
        ok(N.mac_python(d, '/usr/local/bin/python3', base, home) == '/usr/local/bin/python3', 'a Python elsewhere: used as it is')
        N.mac_open_to_others = lambda p: '/open'
        try: N.mac_python(d, '/open/python3', '/nothing', home); why = ''
        except OSError as e: why = str(e)
        ok('every user of this Mac' in why, 'a Python everyone can change: not started as administrator: %s' % why[:80])
    finally: N.mac_open_to_others = keep
    if os.name != 'nt':
        o = os.path.join(TMP, 'open'); os.makedirs(o, exist_ok=True); f = os.path.join(o, 'f'); open(f, 'w').close(); os.chmod(f, 0o755); os.chmod(o, 0o777)
        ok(N.mac_open_to_others(f) == os.path.realpath(o), 'a folder everyone can write in is found')
        os.chmod(o, 0o700); ok(N.mac_open_to_others(f) == '', 'a private one is fine (/tmp’s sticky bit too)')
        class M(N.Env):
            win, mac = False, True
            def work_root(self): return os.path.join(TMP, 'wr', 'netcap-work')
        x = M().session_dir(); y = M().session_dir()
        ok(x != y and os.stat(x).st_mode & 0o777 == 0o700 and os.stat(os.path.dirname(x)).st_mode & 0o777 == 0o700, 'the session folder is this user’s only (0700)')


def t_win_places():
    """Windows: the recorder works in %LOCALAPPDATA%\\OpenNova\\netcap-work, out of the (maybe synced) Open Nova folder;
    its logs are copied to diagnostics for a report; the elevated worker only touches its own folder, never through a link;
    an earlier version's folders in diagnostics are left as they are."""
    import netcap_worker as W
    keep = os.environ.get('LOCALAPPDATA')
    try:
        os.environ['LOCALAPPDATA'] = r'C:\Users\you\AppData\Local'
        ok(N.win_work_root() == os.path.join(r'C:\Users\you\AppData\Local', 'OpenNova', 'netcap-work'), 'the work folder: %LOCALAPPDATA%\\OpenNova\\netcap-work')
        del os.environ['LOCALAPPDATA']
        ok(N.win_work_root() == os.path.join(os.path.expanduser('~'), 'AppData', 'Local', 'OpenNova', 'netcap-work'), 'without LOCALAPPDATA: the same under the home folder')
    finally:
        if keep is None: os.environ.pop('LOCALAPPDATA', None)
        else: os.environ['LOCALAPPDATA'] = keep
    class Win(N.Env):
        win, mac = True, False
    d = Win().session_dir()
    ok(os.path.dirname(d) == N.win_work_root() and not os.path.normcase(d).startswith(os.path.normcase(wirelog.DIAG_DIR)) and os.path.isdir(d),
       'a Windows session folder is made there, not in diagnostics: %s' % d)
    for f in ('worker.log', 'worker.json', 'control.json'):
        with open(os.path.join(d, f), 'w') as fh: fh.write('{}')
    os.makedirs(os.path.join(d, 'run1')); open(os.path.join(d, 'run1', 'nova.etl'), 'wb').close()
    N.Coordinator(Fake())._mirror(d)
    mir = os.path.join(wirelog.DIAG_DIR, 'netcap-work', os.path.basename(d))
    ok(sorted(os.listdir(mir)) == ['control.json', 'worker.json', 'worker.log'], 'its logs copied to diagnostics/netcap-work for a report, never packets: %s' % sorted(os.listdir(mir)))
    old = os.path.join(wirelog.DIAG_DIR, 'netcap-work', '20261201-100000-1', 'run1'); os.makedirs(old)
    with open(os.path.join(old, 'nova.etl'), 'wb') as fh: fh.write(b'ETL')
    c = N.Coordinator(Fake()); c._leftovers()
    ok(os.path.isfile(os.path.join(old, 'nova.etl')) and os.path.isfile(os.path.join(d, 'run1', 'nova.etl')),
       'an earlier version’s .etl in diagnostics is left alone; one in the work folder too (the next worker converts it)')
    # the elevated worker: its own folder only
    keepA = dict(W.A)
    try:
        W.A.clear(); W.A['dir'] = d
        ok(W.check_dir() == '' and W.mine(os.path.join(d, 'run1')) and W.mine(os.path.join(os.path.dirname(d), 'other', 'run1'))
           and not W.mine(old) and not W.mine(os.path.join(os.path.dirname(d), '..', 'x')), 'the worker converts only in its work root (not diagnostics, not above it)')
        W.A['dir'] = os.path.join(TMP, 'elsewhere', 'sess')
        ok('not a recorder folder' in W.check_dir(), 'a --dir not in a netcap-work folder: refused')
        link = os.path.join(os.path.dirname(d), 'linked'); target = os.path.join(TMP, 'target'); os.makedirs(target)
        made = False
        try: os.symlink(target, link, target_is_directory=True); made = True
        except (OSError, NotImplementedError):
            if os.name == 'nt': made = subprocess.run(['cmd', '/c', 'mklink', '/J', link, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if made:
            W.A['dir'] = link
            ok('a link' in W.check_dir() and not W.mine(os.path.join(link, 'run1')), 'a session folder that is a link / junction: refused, nothing converted through it')
            r = subprocess.run([sys.executable, '-I', N.WORKER, '--dir', link, '--backend', 'pktmon', '--pktmon', STANDIN], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            ok(r.returncode == 1 and b'a link' in r.stderr and not os.listdir(target), 'the worker started on it ends at once and writes nothing there')
        else: print('     (no link could be made here: the link checks are skipped)')
    finally: W.A.clear(); W.A.update(keepA)


def t_join():
    """Parts put together: without the later headers, without a packet cut short."""
    a, b = web_parts()
    x, y = pcap(a), pcap(b)
    j = N._pcap_body(x + b'\1\2\3', True) + N._pcap_body(y, False)
    ok(len(list(wirelog._packets(j))) == len(a) + len(b) and N._pcap_body(pcapng(a), False) == pcapng(a), 'every packet once, in order; .pcapng parts as they are')
    ps = [pcap_file('lot%d.pcap' % i, a) for i in range(5)]; keep, N.WHOLE_MAX = N.WHOLE_MAX, int(os.path.getsize(ps[0]) * 2.5)
    try: ok([len(v) for v in N._lots(ps)] == [2, 2], 'a long recording is decoded in lots; a lot of one part has its .nwl already')
    finally: N.WHOLE_MAX = keep


# ------------------------------------------------------------------ live feedback: the recorder's files -> livestate
LPC, LPROC = '10.20.30.20', '10.20.30.15'     # this computer (NovaLCT) and a processor


def lct_tcp(t, sp, dp, seq, data=b'', flags=0x18, src=LPC, dst=LPROC):
    """(t, an Ethernet packet): one TCP segment between NovaLCT and the processor."""
    return t, ip_pkt(src, dst, 6, struct.pack('!HHIIBBHHH', sp, dp, seq, 0, 0x50, flags, 65535, 0, 0) + data, 1)


def bright(serial, v):
    """NovaLCT's brightness write to every receiving card (dev 1, 0x02000001)."""
    return tg_frame(serial, 0x02000001, bytes([v]), dev=1)


def ip6_pkt(src, dst, l4):
    return (b'\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\x86\xdd' + struct.pack('!IHBB', 0x60000000, len(l4), 6, 64)
            + socket.inet_pton(socket.AF_INET6, src) + socket.inet_pton(socket.AF_INET6, dst) + l4)


def rawpcap(pkts):
    """[(t, Ethernet packet)] -> a LINKTYPE_RAW .pcap, as the Windows live tap writes one (IP packets only)."""
    return b'\xd4\xc3\xb2\xa1' + struct.pack('<HHiIII', 2, 4, 0, 0, 65535, 101) + b''.join(
        struct.pack('<IIII', int(t), int(t % 1 * 1e6), len(p) - 14, len(p) - 14) + p[14:] for t, p in pkts)


def t_live_tail():
    """A tcpdump file followed as it grows (a header and a record cut short, -C's next file), TCP back in order (a
    segment that overtook the one before it, a retransmission, a gap that never fills), NovaLCT's writes and read-backs in
    livestate; Open Nova's own connection, other ports and IPv6 too."""
    import livestate
    import livetap
    livestate.reset()
    T = time.time() - 5
    w1 = bright(1, 217)
    q, r = tg_frame(2, 0x02000000, op=0, dev=1), tg_frame(2, 0x02000000, bytes([22, 128]), dev=1, reply=True)
    a = [lct_tcp(T, LCT_PORT, 5201, 999, flags=0x02),                                    # SYN
         lct_tcp(T + .01, 5201, LCT_PORT, 4999, flags=0x12, src=LPROC, dst=LPC),           # SYN-ACK
         lct_tcp(T + .1, LCT_PORT, 5201, 1009, w1[9:]),                                    # the frame's second half overtook its first
         lct_tcp(T + .11, LCT_PORT, 5201, 1000, w1[:9]),
         lct_tcp(T + .12, LCT_PORT, 5201, 1000, w1[:9])]                                   # sent again (a retransmission)
    d = os.path.join(TMP, 'live mac'); run = os.path.join(d, 'run1'); os.makedirs(run)
    f1, f2 = os.path.join(run, 'nova_en0.pcap'), os.path.join(run, 'nova_en0.pcap1')
    x = pcap(a)
    ends = [24]
    for _, p in a: ends.append(ends[-1] + 16 + len(p))
    tail = livetap.LiveTail(d, who=lambda lp: None if lp == ON_PORT else 'NovaLCT')
    with open(f1, 'wb') as f: f.write(x[:10])
    n0 = tail.poll()
    with open(f1, 'ab') as f: f.write(x[10:ends[3] + 30])                                 # up to the middle of the first half
    n1 = tail.poll()
    ok(n0 == 0 and n1 == 3 and livestate.get(LPROC) is None and tail.tails[f1].buf, 'a header and a record cut short wait for their rest; '
       'the second half alone is no frame yet (%d, %d packets)' % (n0, n1))
    with open(f1, 'ab') as f: f.write(x[ends[3] + 30:])
    tail.poll(); s = livestate.get(LPROC) or {}
    ok(s.get('brightness') == round(217 / 255, 3) and s.get('how') == 'set' and s.get('by') == 'NovaLCT' and tail.n['bytes'] == len(w1),
       'the first half came: the brightness write reaches livestate (85 %%, set by NovaLCT), the retransmission fed no byte twice (%s, %d bytes)' % (s.get('brightness'), tail.n['bytes']))
    # tcpdump -C: the next file, its own header; NovaLCT reads the block back
    b = [lct_tcp(T + .2, LCT_PORT, 5201, 1000 + len(w1), q), lct_tcp(T + .21, 5201, LCT_PORT, 5000, r, src=LPROC, dst=LPC)]
    with open(f2, 'wb') as f: f.write(pcap(b))
    tail.poll(); s = livestate.get(LPROC) or {}
    ok(s.get('brightness') == round(128 / 255, 3) and s.get('gamma') == 2.2 and s.get('how') == 'read', 'the next file (rotation): the reply to its read-back: 50 %%, gamma 2.2 (%s)' % s)
    # a gap that never fills; Open Nova's own connection; another port; IPv6
    nxt = 1000 + len(w1) + len(q) + 30
    c = [lct_tcp(T + .3, LCT_PORT, 5201, nxt, bright(3, 64)),
         lct_tcp(T + 1.5, LCT_PORT, 5201, nxt + 21, bright(4, 70)),
         lct_tcp(T + 1.6, ON_PORT, 5201, 7000, bright(5, 5)),
         lct_tcp(T + 1.7, 50000, 80, 1, bright(6, 1), dst='10.20.30.16'),
         (T + 1.8, ip6_pkt('fd00::20', 'fd00::15', struct.pack('!HHIIBBHHH', 50001, 5200, 1, 0, 0x50, 0x18, 65535, 0, 0) + bright(7, 33)))]
    with open(f2, 'ab') as f: f.write(pcap(c)[24:])
    tail.poll(); s = livestate.get(LPROC) or {}
    ok(s.get('brightness') == round(70 / 255, 3) and tail.n['gaps'] == 1, '30 bytes never recorded: after %.1f s reading goes on after the gap (%s, gaps %d)' % (livetap.AHEAD_S, s.get('brightness'), tail.n['gaps']))
    ok(s.get('by') == 'NovaLCT' and livestate.get('10.20.30.16') is None, 'Open Nova’s own write (its own port) and a frame on port 80 are left out')
    ok((livestate.get('fd00::15') or {}).get('brightness') == round(33 / 255, 3), 'IPv6 too')
    os.remove(f1); tail.poll()
    ok(f1 not in tail.tails and f1 in tail.done and f2 in tail.tails, 'a file moved away (saved) is let go; the next goes on')
    # the pieces
    t = livetap.PcapTail(); got = t.feed(pcap(a)[:24] + b'\0' * 5)
    ok(got == [] and t.feed(b'')== [] and livetap.PcapTail().feed(b'\x0a\x0d\x0d\x0a' + bytes(30)) == [], 'no packet before one is whole; a .pcapng isn’t taken for a .pcap')
    ok(livetap.processor_side(LPC, 51000, LPROC, 5201)[4] == 'tx' and livetap.processor_side(LPROC, 5200, LPC, 51000)[:2] == (LPROC, 5200), 'the processor is the side on 5200-5232')


def t_live_worker():
    """Windows' live tap, in the elevated worker: which packets are kept, the live files (rotation, the last two kept),
    and the tap with a stand-in socket (a UDP socket the test sends IP packets to): written, followed by the helper,
    in livestate. The real SIO_RCVALL raw socket needs an administrator: not tested here."""
    import livestate
    import livetap
    import netcap_worker as W
    livestate.reset()
    raw = lambda x: x[1][14:]   # noqa: E731 - the IP packet of (t, Ethernet packet)
    procs = {socket.inet_aton(LPROC)}
    yes = [raw(lct_tcp(0, LCT_PORT, 5201, 1, b'x')), raw(lct_tcp(0, 5232, LCT_PORT, 1, b'x', src=LPROC, dst=LPC))]
    frag = bytearray(yes[0]); frag[6:8] = struct.pack('!H', 0x0010)
    no = [raw(lct_tcp(0, LCT_PORT, 80, 1, b'x')), raw(lct_tcp(0, LCT_PORT, 5233, 1, b'x')), raw(lct_tcp(0, LCT_PORT, 5201, 1, b'x', dst='10.20.30.99')),
          raw((0, ip_pkt(LPC, LPROC, 17, udp(LCT_PORT, 5201, b'x'), 1))), bytes(frag), b'\x60' + bytes(60), b'\x45']
    ok(all(W.live_keep(p, procs) for p in yes) and not any(W.live_keep(p, procs) for p in no),
       'kept: TCP 5200-5232 on a known processor’s side, either way; not port 80 / 5233, another address, UDP, a later fragment, IPv6, junk')
    d = os.path.join(TMP, 'live win'); os.makedirs(d)
    lw = W.LiveWriter(d, max_bytes=300, keep=2)
    for i in range(12): lw.write(raw(lct_tcp(0, LCT_PORT, 5201, 1 + 21 * i, bright(i, 10 + i))), 1766000000.0 + i)
    fs = sorted(os.listdir(d), key=lambda x: int(re.sub(r'\D', '', x)))
    with open(os.path.join(d, fs[-1]), 'rb') as f: pk = list(wirelog._packets(f.read()))
    ok(len(fs) == 2 and fs[-1] == 'live%d.pcap' % lw.n and lw.n > 3 and pk and pk[0][1] == 101 and all(os.path.getsize(os.path.join(d, x)) <= 300 for x in fs),
       'live files of at most their size, a new one after it, only the last two kept (LINKTYPE_RAW, readable as a capture): %s' % fs)
    lw.close(remove=True)
    ok(not os.listdir(d), 'closed: the live files go (ours, temporary)')
    keepA, keepS, n0 = dict(W.A), dict(W.S), len(W.LOG)
    W.A.clear(); W.A['dir'] = d
    socks = []

    def opener(a):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('127.0.0.1', 0)); s.setblocking(False); socks.append(s); return s
    try:
        tap = W.RawTap(d, opener=opener, local=lambda ip: LPC, closer=lambda s: s.close())
        tap.update([])
        ok(tap.state == 'waiting' and not socks, 'no processor known yet: nothing opened')
        tap.update([LPROC])
        ok(tap.state == 'on' and list(tap.socks) == [LPC] and W.S['live']['on'] == [LPC] and 'live tap listening on %s' % LPC in W.LOG[-1],
           'a processor known: one socket on the adapter toward it (worker.json "live", worker.log)')
        T0 = time.time(); w = bright(1, 200); q, r = tg_frame(2, 0x02000000, op=0, dev=1), tg_frame(2, 0x02000000, bytes([23, 100]), dev=1, reply=True)
        pk = [lct_tcp(T0, LCT_PORT, 5201, 1, w[:5]), lct_tcp(T0, LCT_PORT, 5201, 6, w[5:]), lct_tcp(T0, LCT_PORT, 5201, 22, q),
              lct_tcp(T0, 5201, LCT_PORT, 900, r, src=LPROC, dst=LPC), lct_tcp(T0, LCT_PORT, 443, 1, b'web'), (T0, ip_pkt(LPC, LPROC, 17, udp(1, 3800, b'x'), 1))]
        snd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        for p in pk: snd.sendto(raw(p), socks[0].getsockname()); time.sleep(0.02)
        snd.close()
        t0 = time.time()
        while sum(tap.n.values()) < 4 and time.time() - t0 < 5: time.sleep(0.05)
        ok(tap.n == {'tx': 3, 'rx': 1, 'other': 0} and sorted(os.listdir(d)) == ['live1.pcap', 'worker.log'],
           'heard: NovaLCT’s 3 segments out, the processor’s 1 in; the web and the UDP packet not kept (%s, %s)' % (tap.n, sorted(os.listdir(d))))
        tail = livetap.LiveTail(d, who=lambda lp: 'NovaLCT'); tail.poll(); s = livestate.get(LPROC) or {}
        ok(s.get('brightness') == round(100 / 255, 3) and s.get('gamma') == 2.3 and s.get('how') == 'read' and tail.n['tg'] == 4,
           'the helper follows live1.pcap: the write, then the read-back, in livestate (%s)' % s)
        tap.update([])
        ok(not tap.socks and socks[0].fileno() == -1 and tap.state == 'waiting', 'no processor any more: its socket closed')
        tap.stop('the recording stopped')
        ok(tap.state == 'off' and not [x for x in os.listdir(d) if x.endswith('.pcap')] and tap.thread is None, 'off: the thread ends, the live files go')
        # it can't be had (not an administrator, a security product …): said once, pktmon goes on
        def no(a): raise PermissionError(10013, 'An attempt was made to access a socket in a way forbidden by its access permissions')
        bad = W.RawTap(d, opener=no, local=lambda ip: LPC)
        bad.update([LPROC]); bad.update([LPROC])
        said = [x for x in W.LOG[n0:] if 'not possible' in x]
        ok(bad.state == 'failed' and 'PermissionError' in W.S['live']['error'] and len(said) == 1 and 'pktmon records as always' in said[0],
           'a raw socket refused: state failed, the reason in worker.json / worker.log, once a minute at most: %s' % said[-1:])
        # the real one, here (the tests run without elevation): refused or not on this system, never an exception out of RawTap
        real = W.RawTap(d, local=lambda ip: LPC)
        try: real.update([LPROC]); st = real.state
        finally: real.stop()
        ok(st in ('failed', 'on') and real.state == 'off', 'the real raw socket here: %s (%s)' % (st, (real.error or 'opened: elevated?')[:120]))
    finally:
        W.A.clear(); W.A.update(keepA); W.S.clear(); W.S.update(keepS)


def t_live_coordinator():
    """The helper follows the live files while it records, and only then: the real worker (stand-in pktmon), its live tap
    tried (it can't open a raw socket here: logged, pktmon records as always), a live file put in its folder."""
    import livestate
    import glob as G
    livestate.reset()
    pm_state(running=False, log='', filters=[], calls=[], packets=[PKTS[0]], empty=EMPTY, fail_start=False)
    env = Fake(); env.peerlist = [LPROC]; c = N.Coordinator(env)
    env.procs = [LCT]; c.tick()
    ok(c.live is None, 'not recording: nothing followed')
    c.allow()
    s = until(c, lambda s: s['state'] == 'recording' and (c.ws or {}).get('live'), what='recording with the live tap tried')
    lv = (c.ws or {}).get('live') or {}
    with open(os.path.join(c.dir, 'worker.log'), encoding='utf-8') as f: lg = f.read()
    ok(c.live is not None and c.live.dir == c.dir and lv.get('state') in ('failed', 'on', 'no-route') and ('live tap' in lg or lv.get('state') == 'no-route'),
       'recording: the helper follows the session folder; the worker tried its live tap (%s: %s)' % (lv.get('state'), (lv.get('error') or '')[:90]))
    ok(s['state'] == 'recording' and pm_state()['running'], 'pktmon records whatever the live tap did')
    T0 = time.time()
    with open(os.path.join(c.dir, 'live9.pcap'), 'wb') as f:
        f.write(rawpcap([lct_tcp(T0, LCT_PORT, 5201, 1, bright(1, 150)), lct_tcp(T0 + .1, ON_PORT, 5201, 1, bright(2, 3))]))
    s = until(c, lambda s: (livestate.get(LPROC) or {}).get('brightness') == round(150 / 255, 3), 10, 'the live feedback')
    time.sleep(1.0); st = livestate.get(LPROC) or {}
    ok(st.get('brightness') == round(150 / 255, 3) and st.get('by') == 'NovaLCT' and (c.status()['live'] or {}).get('bytes') == 21,
       'NovaLCT’s brightness write in the live file reaches livestate within a second; Open Nova’s own write (its own port) doesn’t (%s)' % st)
    env.procs = []
    s = until(c, lambda s: s['state'] == 'saved', what='saved')
    ok(c.live is None and s['live'] is None and not G.glob(os.path.join(c.dir, 'live*.pcap')), 'the app closed: nothing followed, the live files gone (the worker’s)')
    c.quit(); t0 = time.time()
    while c.handle.poll() is None and time.time() - t0 < 15: time.sleep(0.2)
    ok(c.handle.poll() is not None, 'quit: worker ended')


def t_live_mac():
    """The Mac: the stand-in tcpdump's file, followed while NovaLCT is recorded, reaches livestate."""
    import livestate
    livestate.reset()
    T0 = time.time()
    td_state(packets={'en9': [[pcap_file('lct_live.pcap', [lct_tcp(T0, LCT_PORT, 5201, 1, bright(1, 99))])]]})
    env = FakeMacRec(); c = N.Coordinator(env)
    env.procs = [{'name': 'NovaLCT', 'pid': 77}]; c.tick(); c.allow()
    s = until(c, lambda s: (livestate.get(LPROC) or {}).get('brightness') == round(99 / 255, 3), 20, 'the Mac’s live feedback')
    ok(s['state'] == 'recording' and c.live is not None and (livestate.get(LPROC) or {}).get('port') == 0, 'Mac: NovaLCT’s write in tcpdump’s file reaches livestate while it records')
    env.procs = []
    until(c, lambda s: s['state'] == 'saved' and not c.importing, 30, 'Mac saved')
    ok(c.live is None and ended(c, env), 'stopped: nothing followed; quit: the worker ends')


def t_worker_stops():
    """The worker's pktmon calls that go wrong (audit 2026-12-21): a stop that fails, a start that says no but records,
    another Open Nova's recording, .etl files that can't be converted, the control file read while it is written."""
    import threading
    import netcap_worker as W
    keepA, keepS = dict(W.A), dict(W.S)
    root = os.path.join(TMP, 'stops', 'netcap-work'); me = os.path.join(root, '20261221-100000-11'); them = os.path.join(root, '20261221-100000-22')
    os.makedirs(me); os.makedirs(them)
    W.A.clear(); W.A.update(dir=me, pktmon=STANDIN, ports='3800,5200'); W.S.update(state='idle', run=0, runDir='', converted=[], error='', filters=0); W.S.pop('spec', None)
    fresh = lambda **k: pm_state(**dict(dict(running=False, log='', filters=[], calls=[], packets=PKTS, empty=EMPTY, fail_start=False, stop_fails=0, start_lies=False), **k))
    def theirs(at, pid):
        with open(os.path.join(them, 'worker.json'), 'w') as f: json.dump({'state': 'capturing', 'at': at, 'pid': pid}, f)
    try:
        fresh(); W.win_start(); pm_state(stop_fails=1); W.win_cut('test')
        st = pm_state()
        ok(W.S['state'] == 'capturing' and st['running'] and 'run2' in st['log'] and len(W.S['converted']) == 2 and W.win_alive(), 'a stop that fails once at a save: tried again, the recording goes on in a new run')
        pm_state(stop_fails=99); W.win_cut('test')
        ok(W.S['state'] == 'capturing' and W.S['runDir'].endswith('run2') and pm_state()['running'], 'a stop that keeps failing at a save: the recording just goes on, nothing converted from under it')
        W.win_stop('test'); left = pm_state()['running'] and W.LEFT['at'] > 0
        pm_state(stop_fails=0); W.win_left()
        st = pm_state()
        ok(left and not st['running'] and st['filters'] == [] and len(W.S['converted']) == 4, 'a stop that keeps failing at the end: remembered, stopped and saved later (%s)' % st['running'])
        fresh(start_lies=True); W.win_start()
        st = pm_state()
        ok(W.S['state'] == 'capturing' and st['running'] and st['filters'], 'a start that reports an error but records (a time-out): taken as recording, its filters kept')
        W.win_stop('test')
        # a second Open Nova on this computer
        W.S.update(state='idle', runDir=''); log2 = os.path.join(them, 'run1', 'nova.etl'); os.makedirs(os.path.dirname(log2))
        fresh(running=True, log=log2, filters=[['theirs', '-p', '1']]); theirs(time.time(), os.getpid()); W.win_start()
        st = pm_state()
        ok(W.S['state'] == 'busy' and 'another Open Nova' in W.S['error'] and st['running'] and st['filters'] == [['theirs', '-p', '1']] and set(st['calls']) == {'status'},
           'another Open Nova records: busy, its recording and filters left alone (%s)' % W.S['error'][:60])
        W.S.update(state='capturing', runDir=os.path.join(me, 'run9')); W._alive['next'] = 0
        ok(not W.win_alive(), 'pktmon recording for another session isn\'t "still recording" here')
        W.win_stop('ended outside'); st = pm_state()
        ok(st['running'] and st['filters'] == [['theirs', '-p', '1']] and 'stop' not in st['calls'], 'stopping here never stops the other one')
        W.win_left(); ok(pm_state()['running'], 'nor does the worker\'s end')
        theirs(time.time() - 3600, os.getpid()); W.win_start()
        ok(W.S['state'] == 'capturing' and pm_state()['log'].startswith(me), 'its recorder dead for an hour: stopped, recording here')
        W.win_stop('test')
        # leftovers: one that can't be converted is tried twice, then left, never removed
        run = os.path.join(them, 'run1'); bad = os.path.join(run, 'bad.etl')
        with open(bad, 'wb') as f: f.write(b'BROKEN')
        with open(os.path.join(run, 'good.etl'), 'wb') as f: f.write(open(PKTS[0], 'rb').read())
        n = []
        for _ in range(4): fresh(); W.recover(); n.append(len([x for x in pm_state()['calls'] if x.startswith('etl2pcap') and 'bad.etl' in x]))
        with open(bad + '.txt', encoding='utf-8') as f: note = f.read()
        ok(n == [1, 1, 0, 0] and os.path.isfile(bad) and note.count('not converted') == 2 and [os.path.basename(p) for p in W.RECOVER['files']] == ['good.pcapng'],
           'an .etl that can\'t be converted: tried twice (%s), kept with a note beside it; the good one converted' % n)
        del W.RECOVER['files'][:]
        # control.json: half a file / no answer = what it said last; read while it is written = never "off"
        cp = os.path.join(me, 'control.json'); N._write_json(cp, {'want': 'on', 'cut': 1})
        ok(W.control() == {'want': 'on', 'cut': 1}, 'control.json read')
        with open(cp, 'w') as f: f.write('{"wa')
        ok(W.control().get('want') == 'on', 'control.json unreadable for a moment: what it said last holds (it was read as "off")')
        stop, bad_w, seen = threading.Event(), [], collections.Counter()
        def writer():
            i = 0
            while not stop.is_set():
                i += 1
                try: N._write_json(cp, {'want': 'on', 'cut': i})
                except OSError as e: bad_w.append(str(e))
                time.sleep(0.002)
        N._write_json(cp, {'want': 'on', 'cut': 0}); W._CTL['c'] = {}
        th = threading.Thread(target=writer); th.start(); t0 = time.time()
        while time.time() - t0 < 3: seen[W.control().get('want')] += 1
        stop.set(); th.join()
        ok(set(seen) == {'on'} and not bad_w, 'control.json read %d times while it was written all the time: always "on", no write lost (%s)' % (seen['on'], bad_w[:1]))
        os.remove(cp); ok(W.control() == {}, 'no control.json at all: nothing asked for (off)')
    finally:
        W.A.clear(); W.A.update(keepA); W.S.clear(); W.S.update(keepS); W.LEFT['at'] = 0
        fresh()


def t_worker_limit():
    """The size limit counts a whole recording, not only the part since the last save (every save begins a new run)."""
    import threading
    import netcap_worker as W
    keepA, keepS = dict(W.A), dict(W.S)
    d = os.path.join(TMP, 'limit'); os.makedirs(d); cp = os.path.join(d, 'control.json')
    W.A.clear(); W.A.update(dir=d, maxmb='1'); W.S.update(backend='test', state='idle', runDir='', run=0)
    def start(): W.S['run'] += 1; W.S.update(state='capturing', runDir='run%d' % W.S['run'])
    def stop(why): W.S.update(state='idle', runDir='')
    N._write_json(cp, {'want': 'on', 'cut': 0, 'retry': 0})
    th = threading.Thread(target=W.loop, args=(start, stop, lambda: 600 << 10, lambda: True, lambda why: (stop(why), start())), daemon=True); th.start()
    def wait(f, s=8):
        t0 = time.time()
        while time.time() - t0 < s and not f(): time.sleep(0.05)
        return f()
    try:
        a = wait(lambda: W.S['state'] == 'capturing') and not wait(lambda: W.S['state'] == 'full', 1.5)
        N._write_json(cp, {'want': 'on', 'cut': 1, 'retry': 0})
        ok(a and wait(lambda: W.S['state'] == 'full'), '600 KB, a save, 600 KB more: over the 1 MB of one recording, stopped (%s)' % W.S['state'])
        N._write_json(cp, {'want': 'on', 'cut': 1, 'retry': 1})
        ok(wait(lambda: W.S['state'] == 'capturing') and not wait(lambda: W.S['state'] == 'full', 1.5), '"Allow recording" again: a new recording, counted from nothing')
    finally:
        N._write_json(cp, {'want': 'quit'}); th.join(10)
        W.A.clear(); W.A.update(keepA); W.S.clear(); W.S.update(keepS)


def t_worker_deaf_tap():
    """A live-tap socket whose adapter went away: closed once, tried again later, no busy loop."""
    import netcap_worker as W
    keepA, keepS = dict(W.A), dict(W.S); d = os.path.join(TMP, 'deaf'); os.makedirs(d)
    W.A.clear(); W.A['dir'] = d; n = [0]
    class Dead(socket.socket):
        def recv(self, *a): n[0] += 1; raise OSError(10050, 'the network is down')
    def opener(a):
        s = Dead(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('127.0.0.1', 0)); s.sendto(b'x', s.getsockname()); return s
    try:
        tap = W.RawTap(d, opener=opener, local=lambda ip: LPC, closer=lambda s: s.close())
        tap.update([LPROC]); t0 = time.time()
        while tap.socks and time.time() - t0 < 5: time.sleep(0.02)
        time.sleep(0.5); tap.update([LPROC])
        ok(n[0] == 1 and not tap.socks and tap.state == 'failed' and 'network is down' in W.S['live']['error'] and tap.thread.is_alive(),
           'a dead raw socket: read once (%d), closed, the state says why, tried again later (%s)' % (n[0], tap.state))
        tap.failed.clear(); tap.open = lambda a: socket.socket(socket.AF_INET, socket.SOCK_DGRAM); tap.update([LPROC])
        ok(tap.state == 'on', 'the adapter back: listening again')
        tap.stop('test')
    finally:
        W.A.clear(); W.A.update(keepA); W.S.clear(); W.S.update(keepS)


def t_busy_then_free():
    """pktmon taken by another program while the worker waits: busy, and recorded again once it is free."""
    pm_state(running=False, log='', filters=[], calls=[], packets=PKTS, empty=EMPTY, fail_start=False)
    env = Fake(); env.procs = [LCT]; c = N.Coordinator(env); c.tick(); c.allow()
    until(c, lambda s: s['state'] == 'recording', what='recording')
    # a control.json that couldn't be written (the worker reads it at that moment): the worker gets it all the same
    real, n = N._write_json, [0]
    def once(p, o):
        n[0] += 1
        if n[0] == 1: raise PermissionError(5, 'Access is denied')
        return real(p, o)
    N._write_json = once
    try: c.cut += 1; c.cut_why = 'test'; c._control('on')
    finally: N._write_json = real
    until(c, lambda s: (c.ws or {}).get('cut') == c.cut, 10, 'the cut')
    ok((c.ws or {}).get('cut') == c.cut, 'a control.json write that failed is made good at the next look (worker cut %s, helper %s)' % ((c.ws or {}).get('cut'), c.cut))
    env.procs = []; until(c, lambda s: s['state'] == 'saved', what='saved')
    other = os.path.join(TMP, 'someone', 'their.etl')
    pm_state(running=True, log=other, filters=[['theirs', '-p', '443']])
    env.procs = [LCT]; s = until(c, lambda s: s['state'] == 'busy', 15, 'busy')
    ok(s['state'] == 'busy' and s['action'] == 'allow' and pm_state()['filters'] == [['theirs', '-p', '443']], 'another program took pktmon meanwhile: busy, its filters left alone (%s)' % c.error[:60])
    pm_state(running=False, log='', filters=[]); c.allow()
    s = until(c, lambda s: s['state'] == 'recording', 15, 'recording after busy')
    ok(s['state'] == 'recording' and env.launches == 1, 'it is free again, Allow recording: records, no new prompt')
    env.procs = []; until(c, lambda s: s['state'] == 'saved', what='saved')
    pm_state(running=True, log=other); env.procs = [LCT]; until(c, lambda s: s['state'] == 'busy', 15, 'busy')
    env.procs = []; until(c, lambda s: s['state'] != 'busy' and (c.ws or {}).get('state') == 'idle', 15, 'idle')
    pm_state(running=False, log='', filters=[]); env.procs = [LCT]
    s = until(c, lambda s: s['state'] == 'recording', 15, 'recording after off and on')
    ok(s['state'] == 'recording', 'NovaLCT closed and opened again: looked at again by itself')
    ok(ended(c, env) and not pm_state()['running'], 'quit: pktmon stopped')


def t_owners_and_leftovers():
    env = Fake(); c = N.Coordinator(env)
    c.apps = {'NovaLCT': [1]}; now = env.now()
    c.owners, c.owner_at = {60001: 'Open Nova', 60002: 'Open Nova', 60003: 'VMP'}, {60001: now, 60002: now - 60, 60003: now}
    ok(c._live_who(60001) is None and c._live_who(ON_PORT) is None and c._live_who(60003) == 'VMP', 'live feedback: Open Nova\'s own connections left out (one closed a moment ago too)')
    ok(c._live_who(60002) == 'NovaLCT', 'a port that was Open Nova\'s a minute ago and is NovaLCT\'s now counts as NovaLCT\'s')
    # Open Nova closed and started again at once: the old recorder still saves; its files are taken once it is done
    c._leftovers()                                                    # what the tests before left
    old = os.path.join(N.win_work_root(), '20261220-090000-7'); run = os.path.join(old, 'run1'); os.makedirs(run)
    shutil.copyfile(PKTS[0], os.path.join(run, 'nova.pcapng')); shutil.copyfile(PKTS[1], os.path.join(run, 'half.pcapng'))
    with open(os.path.join(run, 'half.etl'), 'wb') as f: f.write(b'x')
    wj = os.path.join(old, 'worker.json'); N._write_json(wj, {'state': 'converting', 'at': time.time(), 'pid': 1})
    n0 = len(captures()); c = N.Coordinator(env); c.tick(); time.sleep(1.0)
    waits = len(captures()) == n0
    until(c, lambda s: c.left_again, 5, 'the session noted'); N._write_json(wj, {'state': 'done', 'at': time.time(), 'pid': 1}); c.left_at = 0
    until(c, lambda s: len(captures()) >= n0 + 2, 15, 'the earlier session')
    ok(waits and len(captures()) == n0 + 2 and not os.path.exists(os.path.join(run, 'nova.pcapng')), 'an earlier session still saving at the start is taken a minute later (%d new files)' % (len(captures()) - n0))
    ok(os.path.exists(os.path.join(run, 'half.pcapng')) and os.path.exists(os.path.join(run, 'half.etl')), 'a .pcapng beside its .etl (half converted) is left to the recorder')
    shutil.rmtree(old, ignore_errors=True)


def t_win_table():
    """The connection table can't be read: netyield (states=True) must hear that, not "no connections"; the others go on."""
    import ctypes
    class Dll:
        def __init__(self, bad): self.bad, self.n = bad, 0
        def GetExtendedTcpTable(self, buf, size, *a):
            self.n += 1
            return 122 if buf is None or self.n <= self.bad else 0
        def GetExtendedUdpTable(self, buf, size, *a): return 122 if buf is None else 0
    had, real = hasattr(ctypes, 'WinDLL'), getattr(ctypes, 'WinDLL', None)
    try:
        d = Dll(99); ctypes.WinDLL = lambda name: d
        try: N.win_table(states=True); said = ''
        except OSError as e: said = str(e)
        ok('couldn' in said and N.win_table() == ([], []), 'connection table unreadable: OSError for netyield (%s), nothing for the others' % said)
        d = Dll(2); ok(N.win_table(states=True) == ([], []), 'it grew between the two calls: asked again')
    finally:
        if had: ctypes.WinDLL = real
        else: del ctypes.WinDLL


def main():
    t_decode()
    t_generic_programs()
    t_filters()
    t_consent_and_record()
    t_generic_record()
    t_report_reasons()
    t_vmp()
    t_refused()
    t_busy()
    t_crash_recovery_and_parent_gone()
    t_failed_start_retry()
    t_other()
    t_hosts()
    t_join()
    t_win_places()
    t_by_hand_windows()
    t_by_hand_refused()
    t_mac_script()
    t_mac_places()
    t_mac_worker_parts()
    t_mac_record()
    t_mac_fails()
    t_live_tail()
    t_live_worker()
    t_live_coordinator()
    t_live_mac()
    t_worker_stops()
    t_worker_limit()
    t_worker_deaf_tap()
    t_busy_then_free()
    t_owners_and_leftovers()
    t_win_table()
    print('\n%d failed' % len(fails) if fails else '\nall passed')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
