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
No UAC prompt, no real pktmon, no hardware.   python -I -X utf8 tools/test_netcap.py   (exit 0 = all passed)
"""
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix='opennova_netcap_test_')
os.environ['OPENNOVA_DIAG'] = os.path.join(TMP, 'diag')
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
    f.write(r'''import json, os, shutil, sys
S = os.environ.get('PM_STATE') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pktmon_state.json')
st = json.load(open(S)) if os.path.isfile(S) else {}
st.setdefault('running', False); st.setdefault('log', ''); st.setdefault('filters', []); st.setdefault('calls', [])
a = sys.argv[1:]
st['calls'].append(' '.join(a)); rc = 0
def save(): json.dump(st, open(S, 'w'))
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
elif a[:1] == ['stop']:
    if not st['running']: print('Packet Monitor is not running.'); rc = 1
    else: st['running'] = False; st['stops'] = st.get('stops', 0) + 1; print('Flushing logs...\nMerging metadata...')
elif a[:1] == ['etl2pcap']:
    src, out = a[1], a[a.index('--out') + 1]
    data = open(src, 'rb').read()
    if data == b'ETL': data = open(st['empty'], 'rb').read() if st.get('empty') else b''
    open(out, 'wb').write(data); print('Processed %d packets' % 1)
else: print('unknown'); rc = 2
save(); sys.exit(rc)
''')
os.environ['PM_STATE'] = PMSTATE


def pm_state(**kw):
    st = json.load(open(PMSTATE)) if os.path.isfile(PMSTATE) else {}
    if kw: st.update(kw); json.dump(st, open(PMSTATE, 'w'))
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

    def launch(self, d):
        self.launches += 1
        if self.uac == 'no': return {'ok': False, 'state': 'refused', 'error': 'Windows’ prompt was answered No'}
        wa = N.worker_args(d)
        wa[wa.index('--parent') + 1] = str(self.parent or os.getpid())
        args = [sys.executable, '-I', N.WORKER] + wa + ['--partmb', '32', '--pktmon', STANDIN, '--backend', 'pktmon']   # the pktmon stand-in on Linux / macOS CI too
        p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=open(os.path.join(TMP, 'worker_err.txt'), 'a'))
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
    work = os.path.join(wirelog.DIAG_DIR, 'netcap-work')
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
        cl = [x.split(' ')[0] for x in pm_state()['calls'][calls0:]]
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
    old = os.path.join(wirelog.DIAG_DIR, 'netcap-work', '20261101-120000-1', 'run1')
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
    time.sleep(1.0); c.tick()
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
    print('\n%d failed' % len(fails) if fails else '\nall passed')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
