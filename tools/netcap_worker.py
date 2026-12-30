"""netcap_worker.py - the one elevated part of network recording (tools/netcap.py starts it; never run by hand).

User, 2026-11-17: "we dont want to get in his way at all that is the whole point". NovaLCT / VMP / Unico talk to the processor
directly, as always; this only listens, the way Wireshark does. If anything here fails, the vendor app never notices.

Windows: pktmon (Windows 10 2004+ / 11, built in; nothing installed). Only administrators may start it, so Open Nova's helper
starts THIS script once per session through Windows' permission prompt (ShellExecute "runas", the tester's one "Allow
recording", or Record now for a processor's web page); the helper itself is never elevated. macOS [I] untested: tcpdump,
started the same way with the tester's admin password (osascript), one tcpdump per network interface, filtered on every
NovaStar port range (--ranges; tcpdump takes ranges) and on each address recorded by hand (control.json "ips": all of its
traffic, any port). There this script gives root up at once (mac_drop): it runs as the tester's own user and is root only for
the moment a tcpdump is started or stopped, so every file here is the tester's and no file is ever written as root;
tcpdump itself also goes on as that user (-Z) once the interface is open. netcap.py starts a private copy of this script.

What it does, and nothing else (it never runs anything the helper asks for: the commands are fixed here, the helper's
control file only says on / off / cut / quit):
  - at start: pktmon already running? Ours from an earlier session that crashed (its log file is in our netcap-work
    folder) -> stopped and converted. Anyone else's -> state "busy", nothing touched, exit.
  - "on": packet filters (pktmon allows 32; single ports, no ranges): the NovaStar ports, and an address filter for each
    processor the helper has seen (control.json "ips"; checked here: private IPv4 only; a change = a cut with new filters),
    then
    pktmon start --capture --comp nics --pkt-size 0 -f <run>\\nova.etl -s <MB> -m multi-file   (whole packets, one copy
    per network adapter, a new file every <MB>)
  - "off": pktmon stop, each .etl -> .pcapng (pktmon etl2pcap; the .etl, our own temporary file, goes once its .pcapng is
    written), filters removed. The helper picks the .pcapng files up (worker.json "converted") and decodes them.
  - "cut": save what is recorded so far while the recording goes on (every few minutes, Report a problem, new filters):
    pktmon restarts into a new run first and the old run is converted after (win_cut), so nothing waits on the conversion.
    macOS: the new tcpdumps listen before the old ones stop (mac_cut), so nothing is missed; the two files overlap by a
    second or two.
  - Windows, while pktmon records: the live tap (RawTap), a raw socket that only listens, writes NovaLCT's packets to the
    known processors (TCP 5200-5232) to <dir>/live<N>.pcap at once, for the app's feedback (tools/livetap.py ->
    livestate); pktmon's own files are only readable every few minutes. Its failure is logged; pktmon goes on.
  - "quit", or the helper's process gone (Open Nova closed or crashed): off, then exit. pktmon is never left running.
Status: <dir>/worker.json (rewritten whole, atomically), a log: <dir>/worker.log. Stdlib only, run with python -I.
"""
import contextlib
import glob
import json
import os
import re
import signal
import struct
import subprocess
import sys
import time

IS_WIN, IS_MAC = sys.platform == 'win32', sys.platform == 'darwin'
TICK = 0.5
A = {}
S = {'state': 'starting', 'pid': os.getpid(), 'at': 0, 'run': 0, 'runDir': '', 'bytes': 0, 'error': '', 'converted': [],
     'started': 0, 'backend': 'pktmon' if IS_WIN else 'tcpdump', 'cut': 0}
LOG = []


def args(argv):
    a, i = {}, 0
    while i < len(argv):
        if argv[i].startswith('--') and i + 1 < len(argv): a[argv[i][2:]] = argv[i + 1]; i += 2
        else: i += 1
    return a


def log(t):
    line = time.strftime('%H:%M:%S ') + t
    LOG.append(line)
    try:
        with open(os.path.join(A['dir'], 'worker.log'), 'a', encoding='utf-8') as f: f.write(line + '\n')
    except OSError: pass


def save():
    S['at'] = time.time(); S['log'] = LOG[-12:]
    p = os.path.join(A['dir'], 'worker.json')
    try:
        with open(p + '.tmp', 'w', encoding='utf-8') as f: json.dump(S, f)
        for _ in range(5):
            try: return os.replace(p + '.tmp', p)
            except PermissionError: time.sleep(0.02)                  # Windows: the helper reads it just now
    except OSError: pass


_CTL = {'c': {}}


def control():
    """What the helper wants. Windows refuses to open the file for the moment it is being replaced: tried again, and then
    what it said last still holds (read as "nothing said" = off, a recording stopped by itself). Only no file at all is off."""
    gone = 0
    for _ in range(8):
        try:
            with open(os.path.join(A['dir'], 'control.json'), encoding='utf-8') as f: c = json.load(f)
            if isinstance(c, dict): _CTL['c'] = c; return c
        except FileNotFoundError: gone += 1
        except (OSError, ValueError): pass
        time.sleep(0.02)
    if gone == 8: _CTL['c'] = {}
    return _CTL['c']


# ------------------------------------------------------------------ the helper still there?
_parent = {'h': None, 'start': None, 'next': 0}


def _started(pid):
    """When that process started, as ps says it ('' = not known): a reused process number can't pass for the helper."""
    try: r = subprocess.run(['ps', '-o', 'lstart=', '-p', str(pid)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError): return ''
    return r.stdout.decode('utf-8', 'replace').strip()


def parent_alive():
    pid = int(A.get('parent') or 0)
    if not pid: return True
    if IS_WIN:
        import ctypes
        from ctypes import wintypes as W
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.restype = W.HANDLE; k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
        if _parent['h'] is None:
            h = k.OpenProcess(0x00100000, False, pid)       # SYNCHRONIZE: held, so a reused pid can't fool us
            if not h: return False
            _parent['h'] = h
        return k.WaitForSingleObject(_parent['h'], 0) != 0   # WAIT_OBJECT_0 = it has ended
    try: os.kill(pid, 0)
    except PermissionError: pass
    except OSError: return False
    if time.time() >= _parent['next']:
        _parent['next'] = time.time() + 10
        st = _started(pid)
        if _parent['start'] is None: _parent['start'] = st
        elif st and _parent['start'] and st != _parent['start']: _parent['next'] = 0; return False
    return True


# ------------------------------------------------------------------ running pktmon (or a stand-in, for the tests)
def pm(*a, timeout=120):
    exe = A['pktmon']
    cmd = ([sys.executable, exe] if exe.endswith('.py') else [exe]) + list(a)
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=timeout,
                           **({'creationflags': 0x08000000} if IS_WIN else {}))
        out = r.stdout.decode('utf-8', 'replace') if r.stdout else ''
        try: out = r.stdout.decode('oem') if IS_WIN and r.stdout else out
        except (UnicodeDecodeError, LookupError): pass
        return r.returncode, out.strip()
    except (OSError, subprocess.SubprocessError) as e:
        return -1, str(e)


def pm_status():
    """-> ('idle' | 'running', log file or '', text)"""
    rc, out = pm('status', timeout=30)
    for line in out.splitlines():
        t = line.strip()
        if t.lower().startswith('log file:'): return 'running', t.split(':', 1)[1].strip(), out
    return 'idle', '', out


def ours(path):
    """A pktmon log file of Open Nova's recorder: in a netcap-work folder (this root, or the one in diagnostics an earlier
    version used)."""
    return 'netcap-work' in path.replace('/', '\\').lower()


def mine(path):
    """Is path inside this worker's own work root (the folder above --dir), through no link / junction? Only there does it
    convert and remove files."""
    root = os.path.normcase(os.path.abspath(os.path.dirname(A['dir'])))
    p = os.path.normcase(os.path.abspath(path))
    if not p.startswith(root + os.sep): return False
    while len(p) > len(root):
        if linked(p): return False
        p = os.path.dirname(p)
    return True


def _parts(p):
    return str(p).replace('/', '\\').lower().rstrip('\\').split('\\')


def own(path):
    """A pktmon log file of this very session (…\\<session>\\run<N>\\nova.etl), not of another Open Nova's."""
    return bool(path) and _parts(A['dir'])[-1] in _parts(path)[:-1]


def pid_alive(pid):
    try: pid = int(pid)
    except (TypeError, ValueError): return False
    if not IS_WIN:
        try: os.kill(pid, 0); return True
        except PermissionError: return True
        except OSError: return False
    import ctypes
    from ctypes import wintypes as W
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = W.HANDLE; k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]; k.CloseHandle.argtypes = [W.HANDLE]
    h = k.OpenProcess(0x00100000, False, pid)
    if not h: return ctypes.get_last_error() == 5             # access denied: it is there
    try: return k.WaitForSingleObject(h, 0) != 0
    finally: k.CloseHandle(h)


def session_alive(d):
    """Is the worker of session folder d still at work? (it says so in its worker.json every TICK; a long conversion may
    keep it silent for minutes, hence the process too)"""
    try:
        with open(os.path.join(d, 'worker.json'), encoding='utf-8') as f: ws = json.load(f)
        return ws.get('state') != 'done' and time.time() - ws.get('at', 0) < 900 and pid_alive(ws.get('pid'))
    except (OSError, ValueError, AttributeError, TypeError): return False


def linked(p):
    """A symbolic link or (Windows) a junction / any reparse point: never followed by the elevated worker."""
    try: st = os.lstat(p)
    except OSError: return False
    return os.path.islink(p) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)   # FILE_ATTRIBUTE_REPARSE_POINT


def check_dir():
    """Windows: --dir must be <root>\\<session> with root a folder named netcap-work (netcap.win_work_root), neither of
    them a link or junction. -> '' or why not."""
    d = os.path.abspath(A['dir'])
    if os.path.basename(os.path.dirname(d)).lower() != 'netcap-work': return 'not a recorder folder: %s' % d
    for p in (d, os.path.dirname(d)):
        if linked(p): return 'a link, not followed: %s' % p
    return ''


def etl_dir_of(path):
    return os.path.dirname(path) if path else ''


# ------------------------------------------------------------------ Windows: pktmon
MAX_FILTERS = 32


def _ports(v):
    """Port numbers from the helper (a list, or '3800,5200'): only whole numbers 1-65535, in order, once each."""
    items = v if isinstance(v, list) else str(v or '').split(',')
    out = []
    for p in items:
        p = str(p).strip()
        if p.isdigit() and 0 < int(p) < 65536 and int(p) not in out: out.append(int(p))
    return out


def _ips(v):
    """Processor addresses from the helper: only private IPv4 addresses (never loopback / multicast / broadcast / any)."""
    import ipaddress
    out = []
    for x in (v if isinstance(v, list) else []):
        try: a = ipaddress.IPv4Address(str(x).strip())
        except ValueError: continue
        if a.is_private and not (a.is_loopback or a.is_multicast or a.is_unspecified or a.is_reserved or str(a).endswith('.255')) \
                and str(a) not in out: out.append(str(a))
    return out[:MAX_FILTERS]


def filter_spec():
    """(ports, addresses) to filter: control.json's (the helper adds each processor it sees), else --ports. At most 32
    filters in all, the ports first (the helper already makes them fit)."""
    c = control()
    ports = (_ports(c.get('ports')) or _ports(A.get('ports')))[:MAX_FILTERS]
    return ports, _ips(c.get('ips'))[:MAX_FILTERS - len(ports)]


def filters_on():
    """pktmon's filters: one per port (-p) and one per processor address (-i: [I] live-unconfirmed that it matches source
    or destination, as the docs say). -> how many were set."""
    pm('filter', 'remove')
    ports, ips = filter_spec()
    n = 0
    for port in ports:
        rc, out = pm('filter', 'add', 'OpenNova%d' % port, '-p', str(port), timeout=30)
        if rc == 0: n += 1
        else: log('filter %s not added: %s' % (port, out[-200:]))
    for i, ip in enumerate(ips):
        rc, out = pm('filter', 'add', 'OpenNovaIP%d' % (i + 1), '-i', ip, timeout=30)
        if rc == 0: n += 1
        else: log('filter %s not added: %s' % (ip, out[-200:]))
    S['spec'] = [ports, ips]
    if ips: log('filters: %d ports + processors %s' % (len(ports), ', '.join(ips)))
    return n


def clear_way():
    """Before pktmon is started: is it recording already? For another program, or for another Open Nova that is still at
    work: left alone -> why not. This session's own, or one a crashed Open Nova left running: stopped -> ''."""
    st, path, _ = pm_status()
    if st != 'running': return ''
    if not ours(path): return 'pktmon is already recording for another program (%s): left alone' % (path or 'unknown log file')
    if not own(path):
        if session_alive(os.path.dirname(etl_dir_of(path))): return 'another Open Nova on this computer is recording (%s): left alone' % path
        log('an earlier Open Nova recording was still running (%s): stopped' % path)
        if not mine(etl_dir_of(path)): log('its files are left where they are (not this recorder’s folder): %s' % etl_dir_of(path))
    if pm_stop('left running', ours, True) == 'running': return 'pktmon is still recording (%s) and couldn’t be stopped' % path
    pm('filter', 'remove')
    return ''


def pm_stop(why, which=None, asked=False):
    """pktmon stop, and make sure: tried again while it still records. Never when what it records isn't ours (which(log
    file), own by default; asked: just checked). -> 'stopped' / 'running' (it wouldn't) / 'other' (someone else's: left alone)"""
    for i in range(4):
        if i: time.sleep(0.5)
        if i or not asked:
            st, path, _ = pm_status()
            if st == 'running' and not (which or own)(path): log('pktmon records for someone else now (%s): left alone' % path); return 'other'
            if i and st != 'running': return 'stopped'
        rc, out = pm('stop', timeout=120)
        log('pktmon stop (%s): %s' % (why, (out.splitlines() or [''])[-1][:200]))
        if rc == 0: return 'stopped'
    return 'running' if pm_status()[0] == 'running' else 'stopped'


def _pm_start(run):
    return pm('start', '--capture', '--comp', 'nics', '--pkt-size', '0', '-f', os.path.join(run, 'nova.etl'),
              '-s', str(int(A.get('partmb') or 32)), '-m', 'multi-file', timeout=60)


def _runs_in(run):
    """pktmon records into this run of this session."""
    st, path, _ = pm_status()
    return st == 'running' and own(path) and os.path.basename(run).lower() in _parts(path)[:-1]


def win_start(keep_filters=False):
    """keep_filters: a cut — the filters set for the run before are still there (pktmon stop leaves them), so the
    recorder is back after one call instead of 30 or so; unless the helper asked for other filters (a new processor)."""
    S['run'] += 1
    run = os.path.join(A['dir'], 'run%d' % S['run']); os.makedirs(run, exist_ok=True)
    if linked(run): S['state'], S['error'] = 'failed', 'its folder is a link: %s' % run; log(S['error']); return False
    why = '' if keep_filters else clear_way()                  # before the filters: they are pktmon's, shared by whoever uses it
    if why: S['state'], S['error'] = 'busy', why; log(why); return False
    same = list(map(list, filter_spec())) == S.get('spec')
    n = S.get('filters', 0) if keep_filters and S.get('filters') and same else filters_on()
    S['filters'] = n
    if not n: S['state'], S['error'] = 'failed', 'no packet filter could be set'; log(S['error']); return False
    rc, out = _pm_start(run)
    if rc != 0 and _runs_in(run): log('pktmon start said %s (%s), but it records' % (rc, out[-200:])); rc = 0
    if rc != 0:
        st, path, _ = pm_status()
        if st == 'running' and own(path) and pm_stop('still running from before', None, True) == 'stopped': rc, out = _pm_start(run)   # its stop had failed
    if rc != 0:
        st, path, _ = pm_status()
        if st != 'running' or own(path): pm('filter', 'remove')
        S['filters'] = 0
        low = out.lower()
        S['state'] = 'busy' if 'already' in low or 'in use' in low or st == 'running' and not own(path) else 'failed'
        S['error'] = out[-400:] or 'pktmon start: exit code %s' % rc
        log('pktmon start failed (%s): %s' % (rc, out[-400:])); return False
    S['state'], S['runDir'], S['started'], S['error'] = 'capturing', run, time.time(), ''
    log('capturing into %s (%d filters)' % (run, n))
    return True


def convert(run):
    """Every .etl in run -> .pcapng next to it; the .etl goes once its .pcapng is there. One that can't be converted stays,
    with a note beside it (<name>.etl.txt, a line per try; after ETL_TRIES it is left alone). -> [pcapng paths]"""
    done = []
    if not mine(run): log('not converted (outside this recorder’s folder, or through a link): %s' % run); return done
    for etl in sorted(glob.glob(os.path.join(run, '*.etl')), key=os.path.getmtime):
        if etl_tries(etl) >= ETL_TRIES: continue
        out = etl[:-4] + '.pcapng'
        rc, txt = pm('etl2pcap', etl, '--out', out, timeout=600)
        if os.path.isfile(out) and os.path.getsize(out) > 0:
            done.append(out)
            try: os.remove(etl)
            except OSError as e: log('kept %s: %s' % (etl, e))
        else:
            log('etl2pcap %s failed (%s): %s' % (os.path.basename(etl), rc, txt[-300:]))
            try:
                with open(etl + '.txt', 'a', encoding='utf-8') as f:
                    f.write('%s not converted to .pcapng (%s): %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), rc, ' '.join(txt.split())[-300:]))
            except OSError: pass
    return done


ETL_TRIES = 2


def etl_tries(etl):
    """How often its conversion failed so far (the lines of the note beside it)."""
    try:
        with open(etl + '.txt', encoding='utf-8', errors='replace') as f: return sum(1 for _ in f)
    except OSError: return 0


def win_cut(why):
    """Save what is recorded so far while the recording goes on (every few minutes, and Report a problem): pktmon stops and
    starts again into a new run straight away, and only then is the old run converted, so the gap is just the stop + start
    (about a second), not the conversion."""
    old, r = S['runDir'], pm_stop(why)
    if r == 'running': log('not saved now (pktmon wouldn’t stop): the recording goes on in %s' % os.path.basename(old)); return
    S['runDir'], S['bytes'] = '', 0
    win_start(keep_filters=r == 'stopped'); save()
    if old:
        conv = convert(old)
        S['converted'] = (S['converted'] + conv)[-200:]
        log('converted %d file(s) from %s' % (len(conv), os.path.basename(old)))


def win_stop(why):
    S['state'] = 'converting'; save()
    run, r = S['runDir'], pm_stop(why)
    LEFT['at'] = time.time() + LEFT_S if r == 'running' else 0        # it wouldn't: win_left tries again, its files are still being written
    if r == 'stopped': pm('filter', 'remove')
    S['filters'] = 0
    if run and r != 'running':
        conv = convert(run)
        S['converted'] = (S['converted'] + conv)[-200:]
        log('converted %d file(s) from %s' % (len(conv), os.path.basename(run)))
    S['state'], S['runDir'], S['bytes'] = 'idle', '', 0


LEFT, LEFT_S = {'at': 0}, 10.0


def win_left():
    """pktmon must not go on recording for this session once nothing here follows it (a stop that failed, the worker's end):
    asked, stopped, its files converted."""
    LEFT['at'] = 0
    st, path, _ = pm_status()
    if st != 'running' or not own(path): return
    if pm_stop('still running', None, True) == 'running': LEFT['at'] = time.time() + LEFT_S; return
    pm('filter', 'remove')
    S['converted'] = (S['converted'] + convert(etl_dir_of(path)))[-200:]


RECOVER = {'thread': None, 'files': [], 'halt': False}


def recover():
    """.etl files a crashed earlier session left in netcap-work (ours only): converted now, in a thread beside the recording
    (a big one takes minutes; the recording used to start after them). RECOVER['files'] -> worker.json (recover_tick)."""
    root, here = os.path.dirname(A['dir']), os.path.normcase(A['dir']) + os.sep
    for run in sorted({os.path.dirname(p) for p in glob.glob(os.path.join(glob.escape(root), '*', 'run*', '*.etl'))}):
        if RECOVER['halt']: return
        if os.path.normcase(run).startswith(here) or session_alive(os.path.dirname(run)): continue
        left = [os.path.basename(p) for p in glob.glob(os.path.join(glob.escape(run), '*.etl')) if etl_tries(p) >= ETL_TRIES]
        if left: log('not convertible (tried before), left in %s: %s' % (run, ', '.join(left)))
        try: conv = convert(run)
        except OSError as e: log('%s: %s' % (run, e)); continue
        if conv: RECOVER['files'] += conv; log('recovered %d file(s) from %s' % (len(conv), run))


def recovered():
    while RECOVER['files']: S['converted'] = (S['converted'] + [RECOVER['files'].pop(0)])[-200:]


def recover_tick():
    """The loop, every TICK, after its first start: what an earlier session left is converted beside it, and told."""
    if RECOVER['thread'] is None:
        import threading
        RECOVER['thread'] = threading.Thread(target=recover, name='recover', daemon=True); RECOVER['thread'].start()
    recovered()


def win_main():
    why = clear_way()
    if why: S['state'], S['error'] = 'busy', why; log(why); save(); return 3
    if A.get('livetap') != '0': TAP['t'] = RawTap(A['dir'])
    return loop(win_start, win_stop, win_bytes, win_alive, win_cut)


def win_bytes():
    return sum(os.path.getsize(p) for p in glob.glob(os.path.join(S['runDir'], '*.etl')) if os.path.isfile(p)) if S['runDir'] else 0


# ------------------------------------------------------------------ Windows: the live tap (for the app's feedback, livestate)
# pktmon's files can only be read once converted (every netcap.SAVE_EVERY_S), so while it records, a listening raw socket
# (Winsock SIO_RCVALL: every IPv4 packet of one network adapter) hears the same traffic at once; only NovaLCT's packets to
# and from the processors the helper knows (control.json "ips": TCP 5200-5232 on their side, live_keep) are written to
# <dir>/live<N>.pcap (LINKTYPE_RAW, LIVE_MAX each, LIVE_KEEP kept) for the helper's tools/livetap.py to follow. The socket
# only listens (nothing is ever sent on it). If it can't be had (not administrator, a security product, an adapter that
# refuses), worker.log / worker.json "live" say why and pktmon records as always: the live tap never stops a recording.
# Verified by tests: live_keep, LiveWriter, RawTap with a stand-in socket (tools/test_netcap.py). [I] untested on a real
# PC (the tests aren't elevated): that SIO_RCVALL works with RCVALL_ON (else RCVALL_IPLEVEL is tried) on every adapter
# type; that it hands over OUTGOING packets (NovaLCT's writes, 'tx') as well as incoming ones on every Windows version
# (worker.json "live" counts both: tx 0 with rx > 0 = only incoming heard); that Windows' firewall lets incoming packets
# reach a raw socket of an elevated python without a prompt; large sends seen before the adapter cuts them up (IP total
# length 0 or > MTU: handled, the helper takes the bytes there are).
LIVE_LO, LIVE_HI = 5200, 5232
LIVE_MAX = 4 << 20
LIVE_KEEP = 2
LIVE_RETRY_S = 60.0


def live_keep(p, procs):
    """Is this IPv4 packet (bytes from the raw socket) NovaLCT talking to a known processor? TCP, the processor's address
    (procs: 4-byte packed addresses) on one side with its port in 5200-5232; not a later fragment."""
    if len(p) < 20 or p[0] >> 4 != 4 or p[9] != 6: return False
    ihl = (p[0] & 15) * 4
    if ihl < 20 or len(p) < ihl + 4 or (p[6] & 0x1F) or p[7]: return False   # a later fragment has no TCP header
    sp, dp = struct.unpack_from('!HH', p, ihl)
    return (p[12:16] in procs and LIVE_LO <= sp <= LIVE_HI) or (p[16:20] in procs and LIVE_LO <= dp <= LIVE_HI)


class LiveWriter:
    """<dir>/live1.pcap, live2.pcap …: LINKTYPE_RAW (101) pcap records, a new file past max_bytes, only the last `keep`
    kept. Written whole per packet and flushed, so the helper reading it meanwhile sees whole records (or waits for the rest)."""

    def __init__(self, d, max_bytes=LIVE_MAX, keep=LIVE_KEEP):
        self.d, self.max, self.keep, self.n, self.f, self.size = d, max_bytes, keep, 0, None, 0

    def path(self, n): return os.path.join(self.d, 'live%d.pcap' % n)

    def _next(self):
        if self.f: self.f.close()
        self.n += 1
        self.f = open(self.path(self.n), 'wb')
        self.f.write(struct.pack('<IHHiIII', 0xA1B2C3D4, 2, 4, 0, 0, 65535, 101)); self.size = 24
        for p in glob.glob(os.path.join(glob.escape(self.d), 'live*.pcap')):
            m = re.match(r'^live(\d+)\.pcap$', os.path.basename(p))
            if m and int(m.group(1)) <= self.n - self.keep:
                try: os.remove(p)
                except OSError: pass                                  # the helper reads it right now: next time

    def write(self, pkt, t):
        if self.f is None or self.size + 16 + len(pkt) > self.max and self.size > 24: self._next()
        us = int(t * 1e6)
        rec = struct.pack('<IIII', us // 1000000, us % 1000000, len(pkt), len(pkt)) + pkt
        self.f.write(rec); self.f.flush(); self.size += len(rec)

    def close(self, remove=True):
        if self.f:
            try: self.f.close()
            except OSError: pass
        self.f = None
        if remove:
            for p in glob.glob(os.path.join(glob.escape(self.d), 'live*.pcap')):
                try: os.remove(p)
                except OSError: pass


def local_for(ip):
    """This computer's own address toward ip: the adapter the system would use (a UDP connect sends nothing)."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.connect((ip, 9)); return s.getsockname()[0]
    except OSError: return ''
    finally: s.close()


def open_raw(addr):
    """[I] A raw socket that hears every IPv4 packet of the adapter with this address (Winsock SIO_RCVALL; administrators
    only). It only listens."""
    import socket
    if not hasattr(socket, 'SIO_RCVALL'): raise OSError('the live tap is Windows only (SIO_RCVALL)')
    s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_IP)
    try:
        s.bind((addr, 0))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_HDRINCL, 1)
        try: s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
        except OSError: pass
        try: s.ioctl(socket.SIO_RCVALL, socket.RCVALL_ON)
        except OSError: s.ioctl(socket.SIO_RCVALL, 3)                 # RCVALL_IPLEVEL: this computer's packets, no promiscuous mode
        s.setblocking(False)
    except BaseException:
        s.close(); raise
    return s


def close_raw(s):
    import socket
    try: s.ioctl(socket.SIO_RCVALL, socket.RCVALL_OFF)
    except (OSError, AttributeError, ValueError): pass
    try: s.close()
    except OSError: pass


class RawTap:
    """The live tap: one raw socket per local address that reaches a known processor, a thread reading them all."""

    def __init__(self, d, opener=None, local=None, closer=None):
        self.d, self.open, self.local, self.close_s = d, opener or open_raw, local or local_for, closer or close_raw
        self.socks, self.failed, self.procs, self.mine = {}, {}, frozenset(), frozenset()
        self.writer, self.thread, self.halt = None, None, False
        self.n = {'tx': 0, 'rx': 0, 'other': 0}
        self.state, self.error = 'off', ''
        import threading
        self.lock = threading.Lock()

    def update(self, ips):
        """While pktmon records (the worker's loop, every TICK): listen on the adapters toward these processors."""
        import socket
        procs = frozenset(socket.inet_aton(x) for x in ips)
        want = {}
        for ip in ips:
            a = self.local(ip)
            if a and not a.startswith('127.') and a != ip: want.setdefault(a, ip)
        now = time.time()
        for a in sorted(set(want) - set(self.socks)):
            if self.failed.get(a, (0, ''))[0] > now: continue
            try: s = self.open(a)
            except Exception as e:  # noqa: BLE001 - recording goes on without it
                self.failed[a] = (now + LIVE_RETRY_S, '%s: %s' % (type(e).__name__, e))
                self.error = self.failed[a][1]
                log('live tap on %s (toward %s) not possible, pktmon records as always: %s' % (a, want[a], self.error))
                continue
            with self.lock: self.socks[a] = s
            self.failed.pop(a, None)
            log('live tap listening on %s (toward %s)' % (a, want[a]))
        for a in sorted(set(self.socks) - set(want)):
            with self.lock: s = self.socks.pop(a)
            self.close_s(s); log('live tap on %s closed' % a)
        self.procs, self.mine = procs, frozenset(socket.inet_aton(a) for a in self.socks)
        if self.socks and self.thread is None:
            import threading
            self.halt = False
            self.thread = threading.Thread(target=self._run, name='livetap', daemon=True); self.thread.start()
        # on / failed (why: error) / waiting (no processor known yet) / no-route (no adapter of this computer reaches them)
        self.state = 'on' if self.socks else 'failed' if self.failed else 'waiting' if not ips else 'no-route'
        S['live'] = self.status()

    def take(self, pkt, t):
        """One packet heard: kept (written) when it is NovaLCT's to a known processor."""
        if not live_keep(pkt, self.procs): return False
        if self.writer is None: self.writer = LiveWriter(self.d)
        self.writer.write(pkt, t)
        k = 'tx' if pkt[12:16] in self.mine else 'rx' if pkt[16:20] in self.mine else 'other'
        self.n[k] += 1
        return True

    def _dead(self, s, e):
        """A socket that only gives errors (its adapter went away): closed, tried again after LIVE_RETRY_S (update)."""
        with self.lock:
            a = next((k for k, v in self.socks.items() if v is s), None)
            if a is None: return                                          # update / stop closed it
            self.error = '%s: %s' % (type(e).__name__, e)
            self.failed[a] = (time.time() + LIVE_RETRY_S, self.error)
            del self.socks[a]
        self.close_s(s); log('live tap on %s ended (%s), pktmon records as always; tried again in %g s' % (a, self.error, LIVE_RETRY_S))

    def _run(self):
        import select
        while not self.halt:
            with self.lock: socks = list(self.socks.values())
            if not socks: time.sleep(0.2); continue
            try: ready = select.select(socks, [], [], 0.5)[0]
            except (OSError, ValueError):                                 # a socket closed meanwhile, or gone bad: which one?
                time.sleep(0.2)
                for s in socks:
                    try: select.select([s], [], [], 0)
                    except (OSError, ValueError) as e: self._dead(s, e)
                continue
            for s in ready:
                for _ in range(256):
                    try: pkt = s.recv(65535)
                    except BlockingIOError: break
                    except OSError as e: self._dead(s, e); break
                    try: self.take(pkt, time.time())
                    except Exception as e:  # noqa: BLE001 - the file couldn't be written: say so once, go on
                        if not self.error.startswith('writing'): self.error = 'writing: %s' % e; log('live tap: %s' % self.error)

    def stop(self, why=''):
        """Off (the recording stopped, quit): sockets closed, the thread ends, the live files go (ours, temporary)."""
        self.halt = True
        with self.lock: socks, self.socks = list(self.socks.values()), {}
        for s in socks: self.close_s(s)
        if self.thread is not None: self.thread.join(2.0); self.thread = None
        (self.writer or LiveWriter(self.d)).close(remove=True); self.writer = None
        if socks: log('live tap stopped%s' % (' (%s)' % why if why else ''))
        self.failed, self.state = {}, 'off'
        S['live'] = self.status()

    def status(self):
        return {'state': self.state, 'on': sorted(self.socks), 'error': self.error, 'packets': dict(self.n),
                'file': os.path.basename(self.writer.path(self.writer.n)) if self.writer and self.writer.n else ''}


TAP = {'t': None}


def live_tick(c):
    """The worker's loop, every TICK: the live tap follows the recording (Windows' pktmon only). Never raises."""
    t = TAP['t']
    if t is None: return
    try:
        if S['state'] == 'capturing' and c.get('want') == 'on': t.update(_ips(c.get('ips')))
        elif t.state != 'off' or t.socks: t.stop('the recording stopped')
    except Exception as e:  # noqa: BLE001 - recording goes on without it
        t.error = '%s: %s' % (type(e).__name__, e); log('live tap: %s' % t.error)


_alive = {'next': 0}


def win_alive():
    """Still recording? (someone may have run pktmon stop) — asked every 10 s."""
    if time.time() < _alive['next']: return True
    _alive['next'] = time.time() + 10
    return _runs_in(S['runDir'])


# ------------------------------------------------------------------ macOS [I]: tcpdump, one per interface
PROCS = []                                  # [{p: the process, ifc, txt: the file with what it says}]
R = {'root': False, 'uid': 0, 'user': ''}   # mac_drop: started as root, working as this user
_mac = {'retry': {}, 'look': 0, 'lost': 0}
LISTEN_S, LAST_S, LOOK_S, LOST_S = 4.0, 1.2, 5.0, 60.0
# LISTEN_S: how long a new tcpdump may take to say it listens. LAST_S: macOS hands packets to tcpdump up to a second late,
# so one is stopped this long after the last packet it must have. LOOK_S: how often the interfaces are looked at again (a
# USB network adapter plugged in later, one that went away). LOST_S: no tcpdump running at all this long = failed.


def mac_drop():
    """Started as root by macOS's password dialog: from here on as the tester's user (--uid, checked: a real user, the
    owner of --dir, a folder nobody else can write in). -> '' or why not. Elsewhere (tests) nothing to do."""
    if not IS_MAC or os.geteuid() != 0: return ''
    import pwd
    import stat
    try: pw = pwd.getpwuid(int(A.get('uid') or 0))
    except (KeyError, ValueError): return 'no such user'
    if pw.pw_uid <= 0: return 'no user to record for'
    try: st = os.lstat(A['dir'])
    except OSError as e: return 'its folder can’t be opened: %s' % e
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != pw.pw_uid or st.st_mode & 0o022: return 'its folder isn’t private: %s' % A['dir']
    os.umask(0o077)
    os.setegid(pw.pw_gid); os.seteuid(pw.pw_uid)
    R.update(root=True, uid=pw.pw_uid, user=pw.pw_name)
    return ''


@contextlib.contextmanager
def as_root():
    """Root again, only around starting / stopping a tcpdump."""
    if not R['root']: yield; return
    os.seteuid(0)
    try: yield
    finally: os.seteuid(R['uid'])


def mac_check():
    """--check (run first, its answer shown in the app): can the recorder work here? -> '' or why not."""
    if IS_MAC and os.geteuid() != 0: return 'it wasn’t started as administrator'
    why = mac_drop()
    if why: return why
    if not os.path.isfile(mac_exe()): return 'tcpdump isn’t on this Mac'
    p = os.path.join(A['dir'], 'check.tmp')
    try:
        with open(p, 'w') as f: f.write('x')
        os.remove(p)
        with open(os.path.join(A['dir'], 'control.json'), encoding='utf-8') as f: json.load(f)
    except (OSError, ValueError) as e: return 'its folder can’t be used: %s' % e
    return ''


def mac_exe():
    """macOS's own tcpdump; another (--tcpdump, the tests' stand-in) only when this isn't running as root."""
    return '/usr/sbin/tcpdump' if R['root'] or not A.get('tcpdump') else A['tcpdump']


def mac_ifaces():
    """The network adapters: en* (Wi-Fi, Ethernet, USB adapters), bridges, VLANs, bonds."""
    import socket
    if A.get('ifaces'): names = A['ifaces'].split(',')                # tests
    else:
        try: names = [n for _, n in socket.if_nameindex()]
        except (OSError, AttributeError): names = []
    return [n for n in names if re.match(r'^(?:en|bridge|vlan|bond)\d{1,4}$', n)] or ['en0']


PRIVATE_NETS = '(net 10.0.0.0/8 or net 172.16.0.0/12 or net 192.168.0.0/16 or net 169.254.0.0/16)'


def mac_filter(ips=()):
    """tcpdump's filter from --ranges ('80,3800,5200-5232,…'; tcpdump takes ranges, so every NovaStar port is in), else
    --ports. Port 80 (the H's web API) only to private addresses: not the Mac's web browsing. ips (recorded by hand):
    everything to and from each, any port. One argument for tcpdump, made of checked numbers and addresses only."""
    out = []
    for t in str(A.get('ranges') or '').split(','):
        t = t.strip()
        a, _, b = t.partition('-')
        if not (a.isdigit() and (not b or b.isdigit())): continue
        if b and int(b) > int(a): out.append('portrange %d-%d' % (int(a), int(b)))
        elif int(a) == 80: out.append('(tcp port 80 and %s)' % PRIVATE_NETS)
        else: out.append('port %d' % int(a))
    if not out: out = ['port %d' % p for p in _ports(A.get('ports'))]
    return ' or '.join((out or ['port 5200']) + ['host %s' % ip for ip in _ips(list(ips))])


def natural(p):
    """Sort key: nova_en0.pcap, .pcap1, .pcap2 … .pcap10 in the order they were written."""
    return [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', os.path.basename(p))]


def mac_one(run, ifc, flt):
    """One tcpdump on ifc into run/nova_<ifc>.pcap (then .pcap1, .pcap2 … every --partmb MB: tcpdump's own names)."""
    k, name = 1, 'nova_%s.pcap' % ifc
    while glob.glob(os.path.join(glob.escape(run), name + '*')): k += 1; name = 'nova_%s-%d.pcap' % (ifc, k)   # started again: never over a file
    exe, txt = mac_exe(), os.path.join(run, 'tcpdump_%s.txt' % ifc)
    cmd = ([sys.executable, exe] if exe.endswith('.py') else [exe]) + ['-i', ifc, '-s', '0', '-U', '-n', '-C', str(int(A.get('partmb') or 32)), '-w', os.path.join(run, name)]
    if R['root']: cmd += ['-Z', R['user']]
    cmd.append(flt)
    try:
        with open(txt, 'a', encoding='utf-8') as err, as_root():
            p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err, stdin=subprocess.DEVNULL, **({'cwd': '/'} if IS_MAC else {}))
    except OSError as e: log('tcpdump on %s: %s' % (ifc, e)); return None
    return {'p': p, 'ifc': ifc, 'txt': txt}


_NOISE = re.compile(r'listening on|packets? (?:captured|received|dropped)|dropped privs|verbose output|^\s*$', re.I)


def _said(txt):
    try:
        with open(txt, encoding='utf-8', errors='replace') as f: return f.read()
    except OSError: return ''


def mac_why(run):
    """What the tcpdumps of a run complained about, in their own words ('' = nothing)."""
    out = []
    for t in sorted(glob.glob(os.path.join(glob.escape(run), 'tcpdump_*.txt'))):
        for ln in _said(t).splitlines():
            if not _NOISE.search(ln) and ln.strip() not in out: out.append(ln.strip())
    return '; '.join(out)[:400]


def mac_open(run):
    """A tcpdump per interface, and wait until each listens (or has given up). -> the ones running"""
    os.makedirs(run, exist_ok=True)
    ips = _ips(control().get('ips')); flt = mac_filter(ips)
    S['spec'] = ips
    new = [x for x in (mac_one(run, i, flt) for i in mac_ifaces()) if x]
    t0 = time.time()
    while time.time() - t0 < LISTEN_S and any(x['p'].poll() is None and 'listening on' not in _said(x['txt']) for x in new): time.sleep(0.1)
    live = [x for x in new if x['p'].poll() is None]
    if ips: log('everything to and from %s is recorded' % ', '.join(ips))
    if live: log('capturing on %s into %s' % (', '.join(x['ifc'] for x in live), run))
    if len(live) < len(new): log('not on %s: %s' % (', '.join(x['ifc'] for x in new if x not in live), mac_why(run)))
    return live


def mac_start():
    S['run'] += 1
    run = os.path.join(A['dir'], 'run%d' % S['run'])
    live = mac_open(run)
    if not live:
        S['state'], S['error'] = 'failed', 'tcpdump didn’t start: %s' % (mac_why(run) or 'it said nothing'); log(S['error']); return False
    PROCS[:] = live; _mac.update(retry={}, look=time.time() + LOOK_S, lost=0)
    S['state'], S['runDir'], S['started'], S['error'] = 'capturing', run, time.time(), ''
    S['tcpdump'] = [x['p'].pid for x in live]
    return True


def mac_end(procs):
    """Stop these tcpdumps, LAST_S after now (so the packets still on their way to them are in)."""
    if any(x['p'].poll() is None for x in procs): time.sleep(LAST_S)
    with as_root():
        for x in procs:
            if x['p'].poll() is None:
                try: x['p'].terminate()
                except OSError: pass
        for x in procs:
            try: x['p'].wait(5)
            except subprocess.TimeoutExpired: x['p'].kill(); x['p'].wait(5)
    for x in procs:
        m = re.findall(r'(\d+) packets? dropped by kernel', _said(x['txt']))
        if m and int(m[-1]): log('%s: %s packets missed (the Mac was too busy)' % (x['ifc'], m[-1]))


def mac_files(run):
    """The run's files with packets in them, in the order written; a file with none (only its 24-byte start) goes."""
    out = []
    for p in sorted(glob.glob(os.path.join(glob.escape(run), 'nova_*.pcap*')), key=natural):
        try:
            if os.path.getsize(p) > 24: out.append(p)
            else: os.remove(p)
        except OSError as e: log('%s: %s' % (os.path.basename(p), e))
    return out


def mac_cut(why):
    """Save what is recorded so far (and take new filters): the new tcpdumps listen first, then the old ones stop."""
    old, run = list(PROCS), S['runDir']
    del PROCS[:]
    mac_start(); save()
    mac_end(old)
    files = mac_files(run) if run else []
    S['converted'] = (S['converted'] + files)[-200:]
    log('saved (%s): %d file(s)' % (why, len(files)))


def mac_stop(why):
    S['state'] = 'converting'; save()
    mac_end(PROCS); del PROCS[:]
    if S['runDir']:
        files = mac_files(S['runDir'])
        S['converted'] = (S['converted'] + files)[-200:]
        log('stopped (%s): %d file(s)' % (why, len(files)))
    S['state'], S['runDir'], S['bytes'], S['tcpdump'] = 'idle', '', 0, []


def mac_bytes():
    n = 0
    for p in glob.glob(os.path.join(glob.escape(S['runDir']), 'nova_*.pcap*')) if S['runDir'] else []:
        try: n += os.path.getsize(p)
        except OSError: pass
    return n


def mac_alive():
    """Still recording? Every LOOK_S s also: an interface that came (a USB network adapter plugged in, a cable back) gets its
    tcpdump; one whose tcpdump ended is tried again, less and less often. False: none has run for LOST_S s."""
    now = time.time()
    if now >= _mac['look']:
        _mac['look'] = now + LOOK_S
        PROCS[:] = [x for x in PROCS if x['p'].poll() is None]
        live = {x['ifc'] for x in PROCS}
        for ifc in mac_ifaces():
            if ifc in live: continue
            at, gap = _mac['retry'].get(ifc, (0, 5.0))
            if now < at: continue
            _mac['retry'][ifc] = (now + gap, min(gap * 2, 120.0))
            x = mac_one(S['runDir'], ifc, mac_filter(S.get('spec') or ()))
            if x:
                PROCS.append(x)
                if gap == 5.0: log('tcpdump started on %s (it came, or its tcpdump had ended)' % ifc)
        S['tcpdump'] = [x['p'].pid for x in PROCS]
    if any(x['p'].poll() is None for x in PROCS): _mac['lost'] = 0; return True
    if not _mac['lost']: _mac['lost'] = now
    return now - _mac['lost'] < LOST_S


# ------------------------------------------------------------------ the loop (both)
def loop(start, stop, nbytes, alive, cutfn=None):
    S['state'], pmon = 'idle', S['backend'] == 'pktmon'; save()
    S['total'] = 0                                       # bytes of this recording's earlier runs (every cut begins a new one)
    last_cut, maxb = None, int(A.get('maxmb') or 4000) << 20
    try:
        while True:
            if _sig: log('asked to end (signal %s)' % _sig[0]); break
            if not parent_alive():
                log('Open Nova’s helper has gone')
                break
            c = control(); want = c.get('want', 'off')
            if want == 'quit': log('asked to quit'); break
            cut = c.get('cut', 0)
            if last_cut is None: last_cut = cut
            capturing = S['state'] == 'capturing'
            if want == 'on' and not capturing:
                if S['state'] not in ('failed', 'full', 'busy') or c.get('retry') != S.get('retried'):
                    S['retried'] = c.get('retry'); S['total'] = 0; start()
            elif want == 'off' and S['state'] == 'busy': S['state'], S['error'] = 'idle', ''      # the next "on" looks again
            elif want == 'off' and capturing: stop('the vendor app closed')
            elif capturing and cut != last_cut:
                run, size = S['runDir'], nbytes()
                why = 'cut: %s' % (c.get('why') or 'saving what is recorded so far')
                if cutfn: cutfn(why)
                else: stop(why); start()
                if S['runDir'] != run: S['total'] += size
            elif capturing and not alive():
                said = mac_why(S['runDir']) if S['backend'] != 'pktmon' else ''
                log('recording ended by someone else'); stop('ended outside Open Nova'); S['state'] = 'failed'
                S['error'] = 'tcpdump ended: %s' % said if said else 'the recorder was stopped outside Open Nova'
            elif capturing:
                S['bytes'] = nbytes()
                if S['total'] + S['bytes'] > maxb: stop('over %d MB' % (maxb >> 20)); S['state'], S['error'] = 'full', 'stopped at %d MB' % (maxb >> 20)
            last_cut = cut; S['cut'], S['want'] = cut, want     # done with these
            if pmon and LEFT['at'] and time.time() >= LEFT['at'] and S['state'] != 'capturing': win_left()
            live_tick(c)
            if pmon: recover_tick()
            save()
            time.sleep(TICK)
    finally:
        if TAP['t'] is not None:
            try: TAP['t'].stop('quit')
            except Exception: pass  # noqa: BLE001
        RECOVER['halt'] = True
        if S['state'] == 'capturing': stop('Open Nova closed' if not parent_alive() else 'quit')
        if pmon:
            win_left()
            if RECOVER['thread'] is not None: RECOVER['thread'].join(60)      # the file it converts now
            recovered()
        S['state'] = 'done'; save()
    return 0


_sig = []


def main(argv):
    A.update(args(argv))
    if not A.get('dir'): print('netcap_worker: --dir is needed (tools/netcap.py starts this)'); return 2
    if A.get('check'):                                  # macOS, before the recorder itself: the answer goes to the app
        why = mac_check()
        if why: sys.stderr.buffer.write((why + '\n').encode('utf-8')); return 1
        return 0
    why = mac_drop()                                    # nothing is written before this
    if why: return 1
    os.makedirs(A['dir'], exist_ok=True)
    if not IS_WIN:                                      # the Mac shutting down / someone ending it: tcpdump is never left running
        for g in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP): signal.signal(g, lambda n, f: _sig.append(n))
    A.setdefault('pktmon', os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'pktmon.exe'))
    S['backend'] = A.get('backend') or S['backend']     # tests: --backend pktmon with a stand-in on any system
    if S['backend'] == 'pktmon':                        # elevated: only its own folder, nothing written anywhere else
        why = check_dir()
        if why: sys.stderr.write('netcap_worker: %s\n' % why); return 1
    log('worker %d started (%s), helper pid %s' % (os.getpid(), S['backend'], A.get('parent')))
    try:
        if S['backend'] == 'pktmon': return win_main()
        return loop(mac_start, mac_stop, mac_bytes, mac_alive, mac_cut)
    except Exception as e:  # noqa: BLE001 - say why, and never leave pktmon running
        S['state'], S['error'] = 'failed', '%s: %s' % (type(e).__name__, e); log('error: ' + S['error'])
        if TAP['t'] is not None:
            try: TAP['t'].stop('error')
            except Exception: pass  # noqa: BLE001
        if S['backend'] == 'pktmon':
            try: win_left()
            except Exception: pass  # noqa: BLE001
        elif PROCS:
            try: mac_end(PROCS)
            except Exception: pass  # noqa: BLE001
        save()
        return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
