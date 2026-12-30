"""netcap.py - network recording of NovaStar's own apps, passive: what NovaLCT, VMP and Unico say to the processors is recorded
while the tester works in them as usual, and Open Nova is never in the way. Stdlib only. Docs: docs/VENDOR_CAPTURE.md §0b.

User, 2026-11-17: "we dont want to get in his way at all that is the whole point". No relay, no second processor entry in the
vendor app, nothing in the traffic's path: Windows' own packet recorder (pktmon, Windows 10 2004+ / 11, built in) listens,
the way Wireshark does. If recording fails, the vendor app never notices. The relay (vendortap) stays as the expert option.

How (Windows): pktmon only lets administrators record, so the helper (never elevated) starts tools/netcap_worker.py ONCE per
session through Windows' permission prompt — the tester's one "Allow recording" — and tells it on / off / cut / quit through a
control file. The worker records only NovaStar traffic (win_filters: the main ports + every processor's address; pktmon
allows 32 filters, single ports, no ranges), whole packets, one copy
per network adapter, into %LOCALAPPDATA%\\OpenNova\\netcap-work\\<session>\\run<N>\\ (win_work_root: out of the Open Nova folder,
which may be a synced one); every SAVE_EVERY_S while it records (and for Report a
problem) it saves what it has so far without stopping for long (a cut), and when the vendor app closes it stops; each part is
converted to .pcapng.
The helper moves each .pcapng to diagnostics/<day>/vendor/captures/ and decodes it next to it into the recorder's .nwl
(wirelog.from_capture: Tools ▸ Diagnostics opens it, Report a problem carries it). Each record says which program on this
computer it was (app: NovaLCT / VMP / Unico / Open Nova …, from Windows' connection table, sampled while recording).
macOS [I] untested: tcpdump, started the same way once with the tester's admin password (osascript), files kept as .pcap.
The Mac's root process never uses the Open Nova folder: macOS may keep it out of Desktop / Documents / Downloads / cloud
folders and external disks. So a private copy of the worker (and of Python, when that is in such a folder: mac_python) and
the run folder are in ~/Library/Application Support/OpenNova/netcap-work/<session> (this user's only, 0700); the helper
moves the finished files to vendor/captures as on Windows and copies the recorder's own logs to
diagnostics/netcap-work/<session>/ (for a report). Linux: NovaStar's apps don't run there: off.

Record now, by hand (user, 2026-12-17: everything the H's own web page does, "since in the future we could replace it"):
record(on, hosts) / net-record. Starts with or without a NovaStar program open (a browser on the H's page never starts a
recording by itself) and goes on until it is stopped: ALL traffic to and from those processors, any port. The click is the
consent, so the permission prompt follows at once; a No only ends this one (click again = asked again). Files are named
H_web_page (HAND). Saving every SAVE_EVERY_S cuts the recording, and a long answer or a WebSocket that goes on over a cut
can't be decoded from one part alone, so once it is stopped the parts are also decoded together: …_whole.nwl (_whole).

The coordinator (run(), a helper thread like tools/usbauto.py) looks every POLL_S s:
  off / idle      no NovaStar app open (or OPENNOVA_NET_CAPTURE=0, or Linux): nothing shown
  needs-consent   NovaLCT / VMP / Unico open, not allowed yet this session: the line offers "Allow recording"
  asking          Windows' prompt (or the Mac's password dialog) is up
  starting / recording   the worker records (from the moment the app is seen; it goes on while the app stays open), and
                  saves what it has every SAVE_EVERY_S ("· saved 14:05" on the line): nothing needs closing
  saving          the app closed: the recording is stopped, converted and decoded
  saved           done (shown a few minutes): the files are in vendor/captures
  refused         the prompt was answered No: not asked again this session (start Open Nova again)
  busy            pktmon is recording for another program: left alone
  failed          it didn't start / stopped by itself: "Allow recording" tries again (a new prompt)
  unsupported     an app is open but this computer has no usable recorder (Windows before 10 2004 …)
Every change is a recorder mark (source 'vendor').

Which programs: NovaLCT, VMP, Unico, CabinetTool by name, and ANY other NovaStar program that has a window (its folder
"Nova Star" / "NovaStar", its publisher, its macOS bundle id: vendortap.nova_program), named by its executable. Their
background services (UCenter, XCenter, MarsServerProvider …) never start a recording; they are tagged in it.

  PORT_RANGES / PORTS      everything NovaStar's programs use; win_filters(ips) = pktmon's 32 filters (the main ports +
                           the processors' addresses), tcpdump_ranges() = the Mac's filter (all of them)
  Coordinator(env) / Env   the logic and the real world (tests pass a fake one)
  status() / allow() / flush(timeout)   the app's line, its button, Report a problem's "what was recorded so far"
  record(on, hosts)        Record now / Stop (by hand, for these processor addresses)
  handle(path, body)       /api/hw/vendor/net-auto, net-auto-allow, net-record, net-status (vendortap.handle passes them on)
  report_md()              REPORT.md's lines: a table per program (open / recorded from-to, why not), what was filtered,
                           and what is never recorded (loopback: LOOPBACK_NOTE)

Live feedback (2026-12-18): while it records (state 'recording': a NovaStar program, or Record now), the Coordinator also
follows the recorder's files as they grow (tools/livetap.py: the Mac's tcpdump files; on Windows the worker's live tap,
netcap_worker.RawTap -> live<N>.pcap) and feeds NovaLCT's frames to tools/livestate.py, so the app shows what NovaLCT does
to a processor about a second later, without sending it anything. Open Nova's own connections are left out (own_port).
"""
import json
import os
import re
import shlex
import shutil
import socket
import stat
import struct
import subprocess
import sys
import threading
import time

import livetap
import wirelog

IS_WIN, IS_MAC = sys.platform == 'win32', sys.platform == 'darwin'
HERE = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(HERE, 'netcap_worker.py')

# Everything NovaStar's programs use on the network (VENDOR_CAPTURE.md §3 + the audit of 2026-12-03):
# NovaLCT: discovery UDP 3800, TG on TCP 5200 (MCTRL / VX …) and 5201-5232 (one per H output card), 16602-16605 to a
# Taurus; H series: its web API on TCP 80; Unico: 5600 discovery, UDP 4001 / 5353 (mDNS) / 5800, 8088 REST + WebSocket,
# 15200 central control; VMP / COEX: 54622-54624 + 54700 announcements, 8001 REST + WS, 9001 HTTPS; XCenter's FTP 31220.
PORT_RANGES = [(80, 80), (3800, 3800), (4001, 4001), (5200, 5232), (5353, 5353), (5600, 5600), (5800, 5800), (8001, 8001), (8088, 8088),
               (9001, 9001), (15200, 15200), (16602, 16605), (31220, 31220), (54622, 54624), (54700, 54700)]
PORTS = sorted(set(p for a, b in PORT_RANGES for p in range(a, b + 1)))     # all of them, single (tags, the connection table)
PORTS_SET = set(PORTS)
# Windows' pktmon takes at most 32 filters, each a single port or address (no port ranges), and the 52 ports above don't
# fit. So (Windows): FILTER_PORTS = the discovery / control ports every conversation starts on (19 filters), and the other
# 13 go to the PROCESSORS THEMSELVES: every private address a NovaStar program talks to on one of PORTS (the connection
# table, sampled every POLL_S while an app is open) gets an address filter, which records ALL of that processor's traffic
# (the H's 5201-5232 output cards, its web API on 80, a Taurus' 16602-16605 …) and nothing of the PC's other traffic.
# Until 13 processors are known, the free filters take FILL_PORTS (the first H output cards) so they are there from the
# first packet. A new processor address = a cut (stop, new filters, start: about a second, like the save every
# SAVE_EVERY_S), at most every FILTER_GAP_S. Port 80 on its own is never filtered (all web browsing): only through the
# processors' addresses. [I] pktmon live-unconfirmed: "-i <address>" matching source OR destination, and an address
# filter counting as one of the 32. macOS / Linux tcpdump take port ranges: there the filter is all of PORT_RANGES
# (port 80 only to private addresses).
# Not recorded at all: what stays inside this computer (loopback, 127.0.0.1): VMP <-> XCenter (19100), NovaLCT <-> its
# XCenter / MarsServer, Unico's window <-> UCenter, CabinetTool <-> its UCenter. pktmon records the network adapters only
# (--comp nics) and tcpdump the en* / bridge interfaces. LOOPBACK_NOTE says so in the app and REPORT.md.
FILTER_PORTS = [3800, 5200, 5600, 8088, 15200, 54622, 54623, 54624, 54700, 8001, 9001, 4001, 5353, 5800, 16602, 16603, 16604, 16605, 31220]
FILL_PORTS = list(range(5201, 5233))
MAX_FILTERS = 32
MAX_IPS = MAX_FILTERS - len(FILTER_PORTS)
FILTER_GAP_S = 15.0
LOOPBACK_NOTE = ('Not recorded: what NovaStar’s programs say inside this computer (loopback 127.0.0.1: VMP ↔ XCenter, NovaLCT ↔ '
                 'its XCenter / MarsServer, Unico’s and CabinetTool’s window ↔ UCenter). pktmon / tcpdump record the network adapters only; '
                 'their logs (vendor/logs) are what there is of it.')
POLL_S = 2.5
PART_MB = 32             # one recorded file at most (each is decoded into memory: keep it modest)
MAX_MB = 4000            # one recording stops by itself beyond this
SAVED_SHOW_S = 300       # "recording saved" stays on the line this long
# User, 2026-12-02: "i shouldnt need to close nova or vmp to get the recording to save". While it records, what is recorded
# so far is saved this often (a cut: the worker restarts the recorder into a new file first, then converts the old one), so
# Tools ▸ Diagnostics and a report have it with NovaLCT / VMP / Unico and Open Nova still open, and closing Open Nova's
# window (which can't wait for a save) loses at most these last minutes until its next start picks them up.
SAVE_EVERY_S = 120
# the apps whose being open starts a recording (their services — UCenter, XCenter — run all the time and don't). Besides
# these, ANY other NovaStar program with a window starts one too (vendortap.nova_program: its folder / publisher / bundle
# id, a visible window, not a service-like name), named by its executable (CabinetTool, SmartLCT, ViPlex …).
APP_EXES = {'novalct.exe': 'NovaLCT', 'novalct lite.exe': 'NovaLCT Lite', 'vmp.exe': 'VMP', 'unico.exe': 'Unico', 'cabinettool.exe': 'CabinetTool'}
MAC_APPS = {'NovaLCT': 'NovaLCT', 'VMP': 'VMP', 'Coex VMP': 'VMP', 'Unico': 'Unico', 'CabinetTool': 'CabinetTool'}
HAND = 'H web page'       # what a recording by hand is called (file names, the line, REPORT.md); alpha.py never cleans up H_web files
WHOLE_MAX = 100 << 20    # parts of one recording by hand decoded together: in lots of this much
OWNER_S = 15.0           # a local port's program, as last seen in the connection table, counts this long
LEFT_AGAIN_S = 60.0      # an earlier session that was still going is looked at again after this
START_S = 30.0           # the Mac's recorder says nothing for this long after the password: it didn't start
PKTMON_MIN_BUILD = 19041  # Windows 10 2004: pktmon start --capture, etl2pcap


def win_filters(ips):
    """The 32 pktmon filters for these processor addresses -> {'ports': [...], 'ips': [...]} (FILTER_PORTS first)."""
    ips = [x for x in ips if _private(x)][:MAX_IPS]
    return {'ports': FILTER_PORTS + FILL_PORTS[:MAX_FILTERS - len(FILTER_PORTS) - len(ips)], 'ips': ips}


def tcpdump_ranges():
    """PORT_RANGES as the worker's --ranges ('80,3800,5200-5232,…'): the Mac / Linux filter."""
    return ','.join('%d' % a if a == b else '%d-%d' % (a, b) for a, b in PORT_RANGES)


def _private(ip):
    """A processor's address: private / link-local IPv4, not loopback, multicast, broadcast or 0.0.0.0."""
    import ipaddress
    try: a = ipaddress.IPv4Address(str(ip))
    except ValueError: return False
    return a.is_private and not (a.is_loopback or a.is_multicast or a.is_unspecified or a.is_reserved or str(a).endswith('.255'))


def check_hosts(v, own=lambda ip: False):
    """The addresses to record by hand -> ([addresses], '') or ([], why not): private IPv4 only, not this computer's own."""
    if isinstance(v, str): v = [v]
    out = []
    for x in v if isinstance(v, (list, tuple)) else []:
        ip = x.strip() if isinstance(x, str) else ''
        if not _private(ip): return [], '“%s” isn’t a processor’s address (a private IPv4 address like 10.20.30.40)' % str(x)[:40]
        if own(ip): return [], '%s is this computer’s own address: all of its traffic would be recorded' % ip
        if ip not in out: out.append(ip)
    if not out: return [], 'which processor? No address was given'
    if len(out) > MAX_IPS: return [], '%d processors at most at once' % MAX_IPS
    return out, ''


def _vt():
    import vendortap
    return vendortap


def _work_root():
    """diagnostics/netcap-work: where the recorder's own logs are copied for a report (_mirror; never packets). Until
    2026-12-18 the Windows recorder also worked here; its leftover folders are left as they are."""
    return os.path.join(wirelog.DIAG_DIR, 'netcap-work')


def win_work_root():
    """The Windows recorder's folder: %LOCALAPPDATA%\\OpenNova\\netcap-work, on this computer's own disk, out of the Open
    Nova folder. Why (tester PC, 2026-12-18): Open Nova ran from a Nextcloud folder, Nextcloud uploaded the .etl files
    while pktmon still wrote them and held them open, so they couldn't be removed after their conversion ("[WinError 32]
    … being used by another process") and netcap-work grew by 289 MB in 15 minutes. The finished recordings
    (vendor/captures .pcapng + .nwl) are still moved to diagnostics, where they sync."""
    base = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    return os.path.join(base, 'OpenNova', 'netcap-work')


# ------------------------------------------------------------------ macOS [I]: what the one root process may touch
def mac_work_root(home=None):
    """The Mac recorder's folder: this user's own, on the Mac's disk, where macOS lets root read and write (unlike Desktop,
    Documents, Downloads, cloud folders, external disks), kept over a restart (a crashed recording is found again)."""
    return os.path.join(home or os.path.expanduser('~'), 'Library', 'Application Support', 'OpenNova', 'netcap-work')


def mac_guarded(p, home=None):
    """Is p in a folder macOS's privacy protection may keep a root process out of? (The real path: links resolved.)"""
    home = os.path.realpath(home or os.path.expanduser('~')).replace(os.sep, '/').rstrip('/').lower()
    p = os.path.realpath(p).replace(os.sep, '/').lower()
    if re.match(r'^(?:[a-z]:)?/volumes/', p): return True             # external and network disks
    return any(p.startswith(home + '/' + x + '/') for x in ('desktop', 'documents', 'downloads', '.trash', 'library/cloudstorage', 'library/mobile documents'))


def mac_open_to_others(p):
    """The first part of p that any user of this Mac may write to ('' = none): nothing there may run as root."""
    p = os.path.realpath(p)
    while True:
        try: m = os.stat(p).st_mode
        except OSError: return p
        if m & stat.S_IWOTH and not (stat.S_ISDIR(m) and m & stat.S_ISVTX): return p
        up = os.path.dirname(p)
        if up == p: return ''
        p = up


def mac_python(d, exe=None, base=None, home=None):
    """The Python that runs the worker as root: the one running now, or, when it is where root may not reach it or others
    could replace it (Open Nova unpacked in Downloads or on a USB stick, with its own Python in it), a copy of it in d."""
    exe, base = exe or sys.executable, base or sys.base_prefix
    bad = mac_open_to_others(exe)
    if not bad and not mac_guarded(exe, home): return exe
    v = 'python%d.%d' % sys.version_info[:2]
    src, lib = os.path.join(base, 'bin', v), os.path.join(base, 'lib', v)
    if not (os.path.isfile(src) and os.path.isdir(lib)):
        if bad: raise OSError('%s can be changed by every user of this Mac, so it isn’t started as administrator: move Open Nova to your own folder' % bad)
        return exe                                                    # not a Python that can be copied: tried as it is
    dst = os.path.join(d, 'python')
    os.makedirs(os.path.join(dst, 'bin')); os.makedirs(os.path.join(dst, 'lib'))
    shutil.copy2(src, os.path.join(dst, 'bin', v))
    for f in os.listdir(os.path.join(base, 'lib')):
        if f.startswith('libpython') and f.endswith('.dylib'): shutil.copy2(os.path.join(base, 'lib', f), os.path.join(dst, 'lib', f))
    shutil.copytree(lib, os.path.join(dst, 'lib', v), symlinks=True, ignore=shutil.ignore_patterns(
        'test', 'tests', 'idlelib', 'tkinter', 'ensurepip', 'site-packages', 'turtledemo', 'lib2to3', '__pycache__', 'config-*'))
    return os.path.join(dst, 'bin', v)


MAC_PROMPT = "Open Nova records what is said to your processors on the network (NovaLCT, VMP, Unico, the H's web page). It only listens."


def mac_command(py, w, args, uid):
    """The Mac worker's command line. -I -S -B: nothing of the user's own Python setup is loaded, and root writes no
    compiled files. --uid: whom it works as once the password was typed (netcap_worker.mac_drop)."""
    return [py, '-I', '-S', '-B', w] + list(args) + ['--uid', str(uid)]


def mac_shell(worker):
    """The shell line run as root. worker: the recorder's command line as a list. It is first run with --check 1 (a second;
    what it says becomes the error the app shows), then for good in the background, cut loose from osascript."""
    c = ' '.join(shlex.quote(x) for x in worker)
    return '%s --check 1 < /dev/null && { %s < /dev/null > /dev/null 2>&1 & }' % (c, c)


def mac_script(worker):
    """The AppleScript for osascript -e: that line, after macOS's password dialog."""
    q = lambda t: t.replace('\\', '\\\\').replace('"', '\\"')   # noqa: E731
    return 'do shell script "%s" with prompt "%s" with administrator privileges' % (q(mac_shell(worker)), q(MAC_PROMPT))


def mac_error(err):
    """osascript's error text -> (state, plain words)."""
    t = re.sub(r'^\s*[\d:]+\s*execution error:\s*', '', str(err or '').strip())
    m = re.search(r'\((-?\d+)\)\s*$', t)
    code, t = int(m.group(1)) if m else 0, (t[:m.start()] if m else t).strip()
    if code == -128: return 'refused', 'the password dialog was cancelled'
    if code in (-60005, -60006): return 'failed', 'the name or password wasn’t accepted (it must be an administrator of this Mac)'
    if code == -60007: return 'failed', 'macOS couldn’t show its password dialog (start Open Nova on the Mac itself, not over ssh)'
    return 'failed', t[-400:] or 'macOS didn’t start it (osascript error %d)' % code


def pktmon_path():
    root = os.environ.get('SystemRoot', r'C:\Windows')
    for sub in ('Sysnative', 'System32'):                    # a 32-bit Python on 64-bit Windows sees System32 as SysWOW64
        p = os.path.join(root, sub, 'pktmon.exe')
        if os.path.isfile(p): return p
    return ''


def win_build():
    try: return sys.getwindowsversion().build
    except AttributeError: return 0


def _owner_names():
    """exe (lower case) -> a name, for every NovaStar program vendortap knows, plus Open Nova's helper."""
    out = {}
    try:
        for a in _vt().APPS:
            for x in a['exe']: out[x.lower()] = a['name']
    except Exception:  # noqa: BLE001
        pass
    out.update(APP_EXES)
    return out


def win_table(states=False):
    """Windows' IPv4 connection table (iphlpapi, read-only, no child process): ([(local ip, local port, remote ip,
    remote port, pid)] TCP, [(local port, pid)] UDP). states=True: each TCP row ends with its MIB state too
    (2 LISTEN, 3 SYN_SENT, 5 ESTABLISHED …), and a TCP table that can't be read raises OSError: netyield must know "no
    connections" from "not known"."""
    import ctypes
    from ctypes import wintypes as W
    iph = ctypes.WinDLL('iphlpapi')
    tcp, udp = [], []
    for fn, cls, row in ((iph.GetExtendedTcpTable, 5, 24), (iph.GetExtendedUdpTable, 1, 12)):   # *_OWNER_PID(_ALL)
        for _ in range(3):                              # it may grow between the two calls
            size = W.DWORD(0)
            fn(None, ctypes.byref(size), False, 2, cls, 0)
            buf = ctypes.create_string_buffer(size.value + 4096); size = W.DWORD(len(buf))
            rc = fn(buf, ctypes.byref(size), False, 2, cls, 0)
            if rc == 0: break
        else:
            if states and row == 24: raise OSError('the connection table couldn’t be read (error %d)' % rc)
            continue
        raw = buf.raw; n = struct.unpack_from('<I', raw, 0)[0]
        for i in range(n):
            o = 4 + i * row
            if row == 24:
                st, la, lp, ra, rp, pid = struct.unpack_from('<IIIIII', raw, o)
                tcp.append((socket.inet_ntoa(struct.pack('<I', la)), socket.ntohs(lp & 0xFFFF), socket.inet_ntoa(struct.pack('<I', ra)),
                            socket.ntohs(rp & 0xFFFF), pid) + ((st,) if states else ()))
            else:
                _, lp, pid = struct.unpack_from('<III', raw, o)
                udp.append((socket.ntohs(lp & 0xFFFF), pid))
    return tcp, udp


def win_owners(want_pids, table=None):
    """{local port: pid} of this computer's IPv4 TCP connections to / from PORTS and UDP sockets of want_pids."""
    tcp, udp = table or win_table()
    out, ps = {}, set(PORTS)
    for _, lp, _, rp, pid in tcp:
        if rp in ps or lp in ps: out[lp] = pid
    for lp, pid in udp:
        if pid in want_pids: out[lp] = pid
    return out


def peers_of(tcp, pids):
    """The processors these programs talk to: private remote addresses on one of PORTS (not this computer's own), in the
    order seen. tcp: win_table()'s TCP rows."""
    own = set(r[0] for r in tcp)
    out = []
    for la, lp, ra, rp, pid in tcp:
        if pid in pids and rp in PORTS_SET and ra not in own and _private(ra) and ra not in out: out.append(ra)
    return out


class Env:
    """The real world for the Coordinator. Tests replace it with a fake that has the same methods."""
    win, mac = IS_WIN, IS_MAC

    def now(self): return time.time()

    def disabled(self): return os.environ.get('OPENNOVA_NET_CAPTURE') == '0'

    def work_root(self): return mac_work_root() if self.mac else win_work_root()

    def own(self, ip):
        """Is that this computer's own address? (Which address it would use to reach it: nothing is sent.)"""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try: s.connect((ip, 9)); return s.getsockname()[0] == ip
        except OSError: return False
        finally: s.close()

    def session_dir(self):
        """A new folder for one recorder (the Mac's: this user's only)."""
        root, kw = self.work_root(), {'mode': 0o700} if self.mac else {}
        os.makedirs(root, exist_ok=True, **kw)
        if self.mac: os.chmod(root, 0o700)
        d = base = os.path.join(root, time.strftime('%Y%m%d-%H%M%S') + '-%d' % os.getpid())
        k = 1
        while True:
            try: os.mkdir(d, **kw); return d
            except FileExistsError: k += 1; d = '%s-%d' % (base, k)

    def supported(self):
        """-> (ok, why not)"""
        if self.win:
            if win_build() < PKTMON_MIN_BUILD: return False, 'needs Windows 10 version 2004 or newer (its packet recorder, pktmon)'
            if not pktmon_path(): return False, 'Windows’ packet recorder (pktmon.exe) isn’t on this computer'
            return True, ''
        if self.mac:
            return (True, '') if os.path.isfile('/usr/sbin/tcpdump') else (False, 'tcpdump isn’t on this Mac')
        return False, 'NovaStar’s apps don’t run on Linux'

    def processes(self):
        """[{name, pid, path, window, session …}] of every process (vendortap.win_enrich / mac_enrich: what nova_program needs)."""
        vt = _vt()
        if self.win:
            import usbauto
            procs = usbauto.win_processes()
            try: vt.win_enrich(procs)
            except Exception:  # noqa: BLE001 - without paths only the known names count
                pass
            return procs
        procs = vt.parse_ps(vt._run(['ps', '-axo', 'pid=,comm='], 10, strict=True))
        if not procs: raise OSError('the process list couldn’t be read')     # never empty: "nothing runs" would be a guess
        return vt.mac_enrich(procs)

    def apps(self, procs):
        """{app name: [pids]} of the NovaStar apps open now (the ones that start a recording): the known ones by name, and
        any other NovaStar program with a window (vendortap.nova_program, ui), named by its executable."""
        out, vt = {}, _vt()
        for p in procs:
            n = str(p['name'])
            name = APP_EXES.get(n.lower()) if self.win else MAC_APPS.get(n.replace('.app', ''))
            if not name:
                g = vt.nova_program(p, win=self.win)
                if g and g['ui']: name = g['name']
            if name: out.setdefault(name, []).append(p['pid'])
        return out

    def _pidnames(self, procs):
        """{pid: program} of every NovaStar program (services too) and Open Nova."""
        names, vt = _owner_names(), _vt()
        out = {}
        for p in procs:
            n = names.get(str(p['name']).lower())
            if not n:
                g = vt.nova_program(p, win=self.win)
                n = g['name'] if g else None
            if n: out[p['pid']] = n
        out[os.getpid()] = 'Open Nova'
        return out

    def owners(self, procs):
        """{local port: program name} for the record tags (Windows only; {} elsewhere)."""
        if not self.win: return {}
        pidname = self._pidnames(procs)
        try: ports = win_owners(set(pidname))
        except (OSError, AttributeError, ValueError):
            return {}
        return {lp: pidname.get(pid) or 'pid %d' % pid for lp, pid in ports.items() if pidname.get(pid) or pid}

    def peers(self, procs):
        """[processor address] the NovaStar programs talk to now, then the ones Open Nova itself talks to (likely the same
        walls: their filters are then there before the vendor app connects). Windows: for the address filters; elsewhere
        tcpdump records every NovaStar port anyway: []."""
        if not self.win: return []
        pids = set(self._pidnames(procs)) - {os.getpid()}
        try: tcp, _ = win_table()
        except (OSError, AttributeError, ValueError):
            return []
        out = peers_of(tcp, pids)
        return out + [x for x in peers_of(tcp, {os.getpid()}) if x not in out]

    def launch(self, d):
        """Start the worker elevated (blocks while Windows' prompt / the Mac's password dialog is up).
        -> {ok, handle?} or {ok: False, state: 'refused' / 'failed', error}"""
        args = worker_args(d)
        if self.win:
            import usbcap
            exe = sys.executable
            w = os.path.join(os.path.dirname(exe), 'pythonw.exe')
            if os.path.isfile(w): exe = w                                  # no console window
            pm = pktmon_path()
            params = subprocess.list2cmdline(['-I', WORKER] + args + (['--pktmon', pm] if pm else []))
            h, err = usbcap._runas(exe, params, 0)
            if h: return {'ok': True, 'handle': h}
            if err == 1223: return {'ok': False, 'state': 'refused', 'error': 'Windows’ prompt was answered No'}
            return {'ok': False, 'state': 'failed', 'error': 'the recorder didn’t start (Windows error %s)' % err}
        if self.mac:   # [I] untested: the tester types their own password in macOS's dialog
            w = os.path.join(d, 'netcap_worker.py')
            try: shutil.copyfile(WORKER, w); os.chmod(w, 0o600); py = mac_python(d)
            except (OSError, shutil.Error) as e: return {'ok': False, 'state': 'failed', 'error': str(e)[:400]}
            try: r = subprocess.run(['/usr/bin/osascript', '-e', mac_script(mac_command(py, w, args, os.getuid()))],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, timeout=600)
            except subprocess.TimeoutExpired: return {'ok': False, 'state': 'failed', 'error': 'the password dialog wasn’t answered within 10 minutes'}
            except (OSError, subprocess.SubprocessError) as e: return {'ok': False, 'state': 'failed', 'error': str(e)}
            if r.returncode == 0: return {'ok': True, 'handle': None}
            st, err = mac_error(r.stderr.decode('utf-8', 'replace'))
            return {'ok': False, 'state': st, 'error': err}
        return {'ok': False, 'state': 'failed', 'error': 'not supported here'}

    def alive(self, handle, ws):
        """Is the worker still running?"""
        if self.win and handle:
            import ctypes
            from ctypes import wintypes as W
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
            return k.WaitForSingleObject(handle, 0) != 0
        pid = (ws or {}).get('pid')
        if not pid: return True                     # not started yet (the Mac's dialog): asking
        try: os.kill(int(pid), 0); return True
        except PermissionError: return True         # root's process: it's there
        except OSError: return False

    def mark(self, text):
        wirelog.mark('Network recording: ' + text, source='vendor')

    def own_port(self, lport):
        """Is this local TCP port one of Open Nova's own connections (this process)? For the live feedback: Open Nova's own
        requests aren't what NovaLCT did. Windows: the connection table; macOS [I]: lsof; else no."""
        if self.win:
            tcp, _ = win_table()
            return any(r[1] == lport and r[4] == os.getpid() for r in tcp)
        if self.mac:
            try: r = subprocess.run(['/usr/sbin/lsof', '-nP', '-a', '-p', str(os.getpid()), '-iTCP:%d' % int(lport), '-t'],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=3)
            except (OSError, subprocess.SubprocessError): return False
            return bool(r.stdout.strip())
        return False


def worker_args(d):
    """netcap_worker.py's arguments: the first filters (Windows: FILTER_PORTS + FILL_PORTS; control.json then says the
    filters for the processors found), the Mac's port ranges, the file sizes."""
    return ['--dir', d, '--parent', str(os.getpid()), '--ports', ','.join(map(str, win_filters([])['ports'])), '--ranges', tcpdump_ranges(),
            '--partmb', str(PART_MB), '--maxmb', str(MAX_MB)]


def _read_json(p):
    for _ in range(3):
        try:
            with open(p, encoding='utf-8') as f: return json.load(f)
        except FileNotFoundError: return None
        except (OSError, ValueError): time.sleep(0.05)
    return None


def _write_json(p, o):
    """Whole or not at all; Windows refuses while the worker reads it: tried again for a second."""
    end = time.time() + 1.0
    while True:
        try:
            with open(p + '.tmp', 'w', encoding='utf-8') as f: json.dump(o, f)
            return os.replace(p + '.tmp', p)
        except PermissionError:
            if time.time() > end: raise
            time.sleep(0.02)


def _mb(n):
    return '%.1f MB' % (n / 1048576.0) if n >= 104858 else '%d KB' % max(1, n // 1024)


class Coordinator:
    def __init__(self, env=None):
        self.env = env or Env()
        self.lock = threading.RLock()
        self.state, self.say, self.tip, self.action = 'off', '', '', None
        self.consent, self.refused = False, False
        self.error = ''
        self.apps = {}              # {name: [pids]} open now
        self.names = []             # the apps of this recording (for the words, also after they closed)
        self.dir = None             # this session's worker folder
        self.handle = None
        self.launching = False
        self.ws = None              # the worker's last worker.json
        self.want = 'off'
        self.cut, self.retry = 0, 0
        self.cut_at, self.cut_why = None, ''   # when what was recorded so far was last saved (None: not recording)
        self.imported = set()       # converted files already taken
        self.importing = 0
        self.saved = None           # {at, files, records}
        self.owners = {}            # local port -> program, gathered while recording
        self.owner_at = {}          # local port -> when it was last seen there (a port is used again by another program)
        self.ctl = None             # what control.json should say (written again until the worker has it)
        self.last_err = ''
        self.history = []
        self.leftovers_done = False
        self.left_again, self.left_at = [], 0.0   # sessions that were still going when looked at: looked at again (LEFT_AGAIN_S)
        self.ips = []               # processor addresses the NovaStar programs talk to (Windows: address filters)
        self.ips_over = []          # more than MAX_IPS: only their NovaStar ports are recorded
        self.filters_sent = None    # the filters last written to control.json
        self.fcut_at = 0.0          # when the filters last changed during a recording
        self.progs = {}             # per program: {open: [[from, to]], rec: [[from, to]], why: [[at, text]], before}
        self.ticks = 0
        self.man = {'on': False, 'hosts': [], 'since': None}   # recording by hand (record)
        self.man_fail = None        # why the last one ended by itself: {state, error, at, hosts}, shown until the next click
        self.man_parts = []         # its saved files: [(network adapter, path)], decoded together at the end (_whole)
        self.man_end = None         # its addresses, from Stop until the last part is in
        self.hand_launch = False    # the permission prompt now up was asked for by Record now
        self.fnow = False           # Record now / Stop / other addresses: the recorder restarts at once (a cut)
        self.part = set()           # whose traffic is in the part being recorded now (its file name)
        self.launched = None        # when the recorder was started
        self.live = None            # livetap.LiveTail on this session's folder while it records (the app's live feedback)

    def _set(self, state):
        if state != self.state:
            self.history = (self.history + [{'at': round(self.env.now(), 1), 'state': state}])[-30:]
            self.env.mark('%s -> %s%s' % (self.state, state, ' (%s)' % ', '.join(self._who() or self.names) if self._who() or self.names else ''))
        self.state = state

    def _hosts(self):
        """The processors recorded whole: the ones chosen by hand first, then the ones NovaStar's programs talk to."""
        return self.man['hosts'] + [x for x in self.ips if x not in self.man['hosts']]

    def _filters(self):
        """What control.json tells the worker to filter. The Mac's port ranges are fixed (worker_args): only the addresses."""
        return win_filters(self._hosts()) if self.env.win else {'ips': list(self.man['hosts'])}

    def _who(self):
        """Whose traffic is recorded now: [HAND] when by hand, then the programs open."""
        return ([HAND] if self.man['on'] else []) + sorted(self.apps)

    def _control(self, want):
        self.want = want
        if self.dir:
            c = {'want': want, 'cut': self.cut, 'why': self.cut_why, 'retry': self.retry, 'at': self.env.now()}
            self.filters_sent = self._filters(); c.update(self.filters_sent, names=self._who())
            self.ctl = c; self._tell()

    def _tell(self):
        try: _write_json(os.path.join(self.dir, 'control.json'), self.ctl)
        except OSError as e: self.error = str(e)

    def _learn(self, procs):
        """Processor addresses seen now (the connection table) -> self.ips (Windows: they become address filters)."""
        if not self.env.win: return
        try: peers = self.env.peers(procs)
        except Exception:  # noqa: BLE001 - only the filters miss out
            return
        new = [x for x in peers if x not in self.ips and x not in self.ips_over and _private(x)]
        if not new: return
        fit = new[:max(0, MAX_IPS - len(self.ips))]
        over = new[len(fit):]
        if fit:
            self.ips += fit
            self.env.mark('processor address%s seen: %s (all of its traffic is recorded)' % ('es' if len(fit) > 1 else '', ', '.join(fit)))
        if over:
            self.ips_over += over
            self.env.mark('more processors than pktmon’s 32 filters hold: %s recorded on the NovaStar ports only' % ', '.join(over))

    # ---- one look
    def tick(self):
        with self.lock:
            try: self._tick(); self.last_err = ''
            except Exception as e:  # noqa: BLE001 - the coordinator never stops; the problem is recorded (once)
                if str(e) != self.last_err: self.env.mark('error: %s: %s' % (type(e).__name__, e))
                self.last_err = str(e)
            try: self._track()
            except Exception as e:  # noqa: BLE001
                self.env.mark('error (tracking): %s: %s' % (type(e).__name__, e))
            try: self._live_sync()
            except Exception as e:  # noqa: BLE001 - only the live feedback misses out
                self.env.mark('error (live feedback): %s: %s' % (type(e).__name__, e))
            self._words()
            return self.status()

    # ---- the live feedback: the recorder's files followed while it records (livetap -> livestate)
    def _live_sync(self):
        on = self.state == 'recording' and bool(self.dir) and (self.ws or {}).get('state') == 'capturing'
        if self.live is not None and (not on or self.live.dir != self.dir):
            self.live.stop(); self.live = None
        if on and self.live is None:
            self.live = livetap.LiveTail(self.dir, who=self._live_who).start()

    def _live_who(self, lport):
        """Who a connection seen live is from, by this computer's port: None = Open Nova's own (left out), else the program
        (the connection table's name when known, else the NovaStar program open: NovaLCT first)."""
        try: mine = self.env.own_port(lport)
        except Exception:  # noqa: BLE001
            mine = False
        if mine: return None
        n = self.owners.get(lport) if self.env.now() - self.owner_at.get(lport, 0) < OWNER_S else None   # (older: the port is someone else's by now)
        if n == 'Open Nova': return None                               # closed a moment ago
        apps = sorted(self.apps)
        return n or ('NovaLCT' if 'NovaLCT' in apps or not apps else apps[0])

    # ---- per program: open from / to, recorded from / to, and why not (REPORT.md)
    WHY = {'needs-consent': 'not allowed yet (Allow recording not clicked)', 'asking': 'waiting for the permission prompt',
           'starting': 'the recorder was starting', 'refused': 'the permission prompt was answered No',
           'busy': 'pktmon was in use by another program', 'failed': 'the recorder failed', 'unsupported': 'this computer can’t record',
           'off': 'recording is turned off', 'idle': '', 'saving': '', 'saved': ''}

    def _why(self):
        w = self.WHY.get(self.state, self.state)
        if w and self.state in ('failed', 'unsupported', 'busy') and self.error: w += ': ' + self.error[:200]
        return w

    def _track(self):
        now = self.env.now()
        self.ticks += 1
        rec, current = self.state == 'recording', set(self._who())
        for name in current | set(self.progs):
            p = self.progs.setdefault(name, {'open': [], 'rec': [], 'why': [], 'before': False})
            isopen = name in current
            for k, on in (('open', isopen), ('rec', isopen and rec)):
                segs = p[k]
                if on and (not segs or segs[-1][1] is not None): segs.append([now, None])
                elif not on and segs and segs[-1][1] is None: segs[-1][1] = now
            if isopen and name != HAND and self.ticks == 1 and not p['open'][:-1]: p['before'] = True     # open before Open Nova looked
            if isopen and not rec:
                w = self._why()
                if w and (not p['why'] or p['why'][-1][1] != w): p['why'] = (p['why'] + [[now, w]])[-12:]

    def _tick(self):
        env = self.env
        if env.disabled(): return self._set('off')
        if not self.leftovers_done:
            self.leftovers_done = True
            threading.Thread(target=self._leftovers, args=(self._sessions(),), daemon=True).start()   # listed now: never a folder made after this
        elif self.left_again and env.now() >= self.left_at:
            again, self.left_again = self.left_again, []
            threading.Thread(target=self._leftovers, args=(again,), daemon=True).start()
        procs = env.processes()
        apps = env.apps(procs)
        if sorted(apps) != sorted(self.apps):
            opened, closed = sorted(set(apps) - set(self.apps)), sorted(set(self.apps) - set(apps))
            if opened: env.mark('%s open' % ', '.join(opened))
            if closed: env.mark('%s closed' % ', '.join(closed))
        self.apps = apps
        want = bool(apps) or self.man['on']                            # something to record now
        if apps: self.names = sorted(set(self.names) | set(apps)) if self.state in ('recording', 'starting') else sorted(apps)
        ok, why = env.supported()
        if not ok:
            self.error = why
            return self._set('unsupported' if apps else 'off')
        if self.dir: self.ws = _read_json(os.path.join(self.dir, 'worker.json'))
        ws = self.ws or {}
        running = self.handle is not None or (self.dir and not env.win and ws.get('pid'))
        mute = not env.win and not ws.get('pid') and self.launched is not None and env.now() - self.launched > START_S   # the Mac's said nothing
        if running and not self.launching and (mute or not env.alive(self.handle, ws)):
            busy = ws.get('state') == 'busy'
            if busy: self.error = ws.get('error') or 'pktmon is in use by another program'
            elif mute: self.error = 'the recorder didn’t start (it never answered)'
            else: self.error = ws.get('error') or 'the recorder stopped by itself'
            self.env.mark('the recorder ended (%s)' % (ws.get('state') or 'no status'))
            self._take(ws); self._mirror(self.dir)
            self.handle, self.dir, running = None, None, False
            self.consent = False                                       # a new recorder = a new prompt: only after a click
            if self.man['on']: self._hand_failed('busy' if busy else 'failed')
            if busy: return self._set('busy' if want else 'idle')
            if want and self.state in ('recording', 'starting', 'asking', 'failed'): return self._set('failed')
        if running: self._take(ws)
        if running and self.ctl and ws.get('state') and (ws.get('want'), ws.get('cut')) != (self.ctl['want'], self.ctl['cut']): self._tell()   # it hasn't got it (yet)
        if running and want:
            owners = env.owners(procs)
            if owners: self.owners.update(owners); self.owner_at.update(dict.fromkeys(owners, env.now()))
            self.part |= set(self._who())
        if apps: self._learn(procs)
        self._hand_done(ws, running)
        mf = self.man_fail if self.man_fail and env.now() - self.man_fail['at'] < SAVED_SHOW_S else None
        if want:
            if mf and not self.consent: self.error = mf['error']; return self._set(mf['state'])
            if self.refused and not self.consent: return self._set('refused')
            if not self.consent: return self._set('failed' if self.state == 'failed' else 'busy' if self.state == 'busy' else 'needs-consent')
            if self.launching: return self._set('asking')
            if not running:
                return self._launch()
            if self.want != 'on':
                if self.filters_sent != self._filters(): self.cut += 1   # in case the worker never saw the "off": new filters all the same
                self.fnow = False; self._control('on')
            st = ws.get('state')
            if st == 'capturing':
                new = self._filters()
                if ws.get('cut') == self.cut and (self.fnow or new != self.filters_sent and env.now() - self.fcut_at >= FILTER_GAP_S):
                    # a processor seen for the first time, or recording by hand started / stopped / other addresses: the
                    # recorder restarts with the address filters (a cut: saved so far too)
                    self.cut += 1; self.cut_at = self.fcut_at = env.now(); self.fnow = False
                    self.cut_why = 'new filters: processor addresses %s' % (', '.join(new['ips']) or '—')
                    self._control('on')
                    env.mark('the filters change (%s): the recorder restarts with them' % self.cut_why)
                    return self._set('recording')
                if self.cut_at is None: self.cut_at = env.now()
                elif env.now() - self.cut_at >= SAVE_EVERY_S and ws.get('cut') == self.cut and not self.importing and ws.get('bytes'):
                    self.cut += 1; self.cut_at = env.now()
                    self.cut_why = 'saved every %d minutes while it records' % max(1, SAVE_EVERY_S // 60)
                    self._control('on')
                    env.mark('saving what is recorded so far (every %d min; the recording of %s goes on)' % (max(1, SAVE_EVERY_S // 60), ', '.join(self._who())))
                return self._set('recording')
            self.cut_at = None
            if st == 'busy' and ws.get('retried', self.retry) == self.retry:
                self.error = ws.get('error', '')
                if self.man['on']: self._hand_failed('busy')
                return self._set('busy')
            if st in ('failed', 'full') and ws.get('retried', 0) == self.retry:   # the worker runs; "Allow recording" = try again
                self.error = ws.get('error', '')
                if self.man['on']: self._hand_failed('failed')
                return self._set('failed')
            return self._set('starting')
        # no NovaStar app open, nothing recorded by hand
        self.cut_at = None
        if running and self.want != 'off': self._control('off')
        st = ws.get('state') if running else None
        if st in ('capturing', 'converting') or self.importing: return self._set('saving')
        if mf: self.error = mf['error']; return self._set(mf['state'])
        if self.man_end: return self._set('saving')
        if self.saved and env.now() - self.saved['at'] < SAVED_SHOW_S: return self._set('saved')
        return self._set('idle')

    def _launch(self):
        self.dir = self.env.session_dir()
        self.ws, self.error, self.launching, self.fnow, self.hand_launch = None, '', True, False, self.man['on']
        self._control('on')
        self.env.mark('asking for permission to record (%s)' % ', '.join(self._who()))
        threading.Thread(target=self._launch_run, daemon=True).start()
        return self._set('asking')

    def _launch_run(self):
        try: r = self.env.launch(self.dir)
        except Exception as e:  # noqa: BLE001
            r = {'ok': False, 'state': 'failed', 'error': '%s: %s' % (type(e).__name__, e)}
        with self.lock:
            self.launching, self.launched = False, self.env.now()
            if r.get('ok'):
                self.refused = False
                self.handle = r.get('handle') if r.get('handle') is not None else 0   # 0: the Mac's (followed by its pid)
                self.env.mark('the recorder started')
            else:
                self.error = r.get('error', '')
                self.consent = False
                st = 'refused' if r.get('state') == 'refused' else 'failed'
                if st == 'refused' and not self.hand_launch: self.refused = True      # not asked again this session
                if self.hand_launch or self.man['on']: self._hand_failed(st)          # by hand: the next click asks again
                if not self.env.win:                                                  # the Mac's private folder isn't needed (it may hold a copy of Python)
                    self._mirror(self.dir); shutil.rmtree(self.dir, ignore_errors=True); self.dir = None
                self.env.mark('the recorder didn’t start: %s' % self.error)
                self._set(st)
            self._words()

    # ---- recorded files -> vendor/captures + .nwl
    def _take(self, ws):
        new = [p for p in (ws or {}).get('converted') or [] if p not in self.imported]
        if not new: return
        for p in new: self.imported.add(p)
        here = os.path.normcase(self.dir or '') + os.sep
        mine = [p for p in new if os.path.normcase(p).startswith(here)]
        names = sorted(self.part, key=lambda x: (x != HAND, x)) or ([HAND] if self.man['on'] or self.man_end else list(self.names))
        hosts = list(self.man['hosts'] or self.man_end or []) if HAND in names else []
        jobs = [([p], _earlier(os.path.dirname(os.path.dirname(p))), []) for p in new if p not in mine]   # a crashed session's, found by the worker
        if mine: jobs.append((mine, names, hosts)); self.part = set()      # the next part: whoever is recorded from now on
        self.importing += 1
        threading.Thread(target=self._import, args=(jobs, dict(self.owners), self.dir), daemon=True).start()

    def _import(self, jobs, owners, d):
        recs, files, parts, names = 0, [], [], []
        try:
            for paths, names, hosts in jobs:
                for i, p in enumerate(paths):
                    ifc = _iface(p)
                    r = import_file(p, names, owners, i + 1, len(paths), hosts)
                    if r.get('original') and hosts and (r.get('total') or not r.get('ok')): parts.append((ifc, os.path.join(wirelog.DIAG_DIR, *r['original'].split('/'))))
                    if r.get('ok'): recs += r.get('total', 0); files.append(r.get('original'))
                    self.env.mark('saved %s: %s' % (os.path.basename(p), r.get('nwl') or r.get('error')))
            self._mirror(d)
        finally:
            with self.lock:
                self.man_parts += parts
                self.importing -= 1
                if files: self.saved = {'at': self.env.now(), 'files': (self.saved or {}).get('files', 0) + len(files) if self.saved and self.env.now() - self.saved['at'] < 60 else len(files),
                                        'records': recs, 'names': names}

    # ---- by hand: Record now / Stop
    def record(self, on, hosts=None):
        """Everything to and from these processors until stopped, whether or not a NovaStar program is open. The click is
        the consent: the permission prompt follows at once. Other addresses while it records = new filters. -> status()"""
        with self.lock:
            if on:
                hs, err = check_hosts(hosts, self.env.own)
                if not err and self.env.disabled(): err = 'recording is turned off (OPENNOVA_NET_CAPTURE=0)'
                if not err and not (self.env.win or self.env.mac): err = 'this can’t be recorded on Linux yet: use Wireshark and import its file (Tools ▸ Diagnostics)'
                if not err:
                    good, why = self.env.supported()
                    if not good: err = 'this computer can’t record it: %s' % why
                if err: return dict(self.status(), ok=False, error=err)
                if self.man['on']: self.fnow = self.fnow or hs != self.man['hosts']; self.man['hosts'] = hs
                else:
                    self.man, self.fnow = {'on': True, 'hosts': hs, 'since': self.env.now()}, True
                    if self.man_end is None: self.man_parts = []
                    self.man_end = None
                self.man_fail, self.consent, self.error = None, True, ''
                if self.handle is not None and (self.ws or {}).get('state') in ('failed', 'full', 'busy'): self.retry += 1; self._control('on')   # the worker runs: it tries again
                if self.state in ('busy', 'failed', 'refused'): self.state = 'needs-consent'
                self.env.mark('Record now: everything to and from %s' % ', '.join(hs))
            elif self.man['on']:
                self.env.mark('recording by hand stopped')
                self._hand_off()
        return dict(self.tick(), ok=True)

    def _hand_off(self):
        self.man_end = self.man['hosts'] or self.man_end or []
        self.man, self.fnow = {'on': False, 'hosts': [], 'since': None}, True

    def _hand_failed(self, state):
        """It ended by itself (the prompt answered No, the recorder failed): off, so Record now starts it again; why stays shown."""
        self._hand_off()
        self.man_fail = {'state': state, 'error': self.error, 'at': self.env.now(), 'hosts': self.man_end}

    def _hand_done(self, ws, running):
        """After Stop: once the last part is in, all its parts are decoded together (_whole)."""
        if self.man_end is None or self.importing or self.launching: return
        if running:
            if self.apps and self.consent:                             # NovaLCT … is still recorded: the cut made by Stop is done
                if self.fnow and ws.get('state') == 'capturing' or ws.get('cut') != self.cut: return
            elif self.want != 'off' or ws.get('want') != 'off' or ws.get('state') in ('capturing', 'converting'): return
        parts, hosts = self.man_parts, self.man_end
        self.man_parts, self.man_end = [], None
        if not parts and not self.man_fail:
            self.man_fail = {'state': 'failed', 'at': self.env.now(), 'hosts': hosts, 'empty': True,
                             'error': 'nothing to or from %s went through this computer: use its web page in a browser here while it records' % ', '.join(hosts)}
        if len(parts) < 2: return
        self.importing += 1
        threading.Thread(target=self._whole, args=(parts, hosts, dict(self.owners)), daemon=True).start()

    def _whole(self, parts, hosts, owners):
        try:
            for ifc in sorted({i for i, _ in parts}):
                for ps in _lots([p for i, p in parts if i == ifc]):
                    try: r = join_parts(ps, ifc, hosts, owners)
                    except Exception as e:  # noqa: BLE001 - the parts are there anyway
                        r = {'error': '%s: %s' % (type(e).__name__, e)}
                    self.env.mark('%d parts%s decoded as one: %s' % (len(ps), ' of ' + ifc if ifc else '', r.get('nwl') or r.get('error')))
        finally:
            with self.lock:
                self.importing -= 1
                if self.saved: self.saved['at'] = self.env.now()

    def _mirror(self, d):
        """The Mac's recorder works outside the diagnostics folder: its logs (never packets) go there too, for a report."""
        if not d or os.path.normcase(os.path.dirname(d)) == os.path.normcase(_work_root()): return
        to = os.path.join(_work_root(), os.path.basename(d))
        for root, dirs, fs in os.walk(d):
            dirs[:] = [x for x in dirs if re.match(r'^run\d+$', x)]
            for f in fs:
                if not (f in ('worker.log', 'worker.json', 'control.json') or re.match(r'^tcpdump_\w+\.txt$', f)): continue
                try: os.makedirs(to, exist_ok=True); shutil.copyfile(os.path.join(root, f), os.path.join(to, f if root == d else '%s_%s' % (os.path.basename(root), f)))
                except OSError: pass

    def _sessions(self):
        """[(root, folder)] of every recorder session so far."""
        return [(root, os.path.join(root, x)) for root in sorted({_work_root(), self.env.work_root()}) if os.path.isdir(root) for x in sorted(os.listdir(root))]

    def _leftovers(self, sessions=None):
        """Recordings a previous session converted but never decoded (Open Nova closed while it was saving): taken now. The
        Mac's own work folders go once nothing recorded is left in them. One still going (Open Nova closed and started again
        at once: the old recorder saves) is looked at again LEFT_AGAIN_S later."""
        again = []
        for root, d in self._sessions() if sessions is None else sessions:
            if not os.path.isdir(d) or (self.dir and os.path.normcase(d) == os.path.normcase(self.dir)): continue
            ws = _read_json(os.path.join(d, 'worker.json')) or {}
            if ws.get('state') not in ('done', 'busy', 'failed', None) and ws.get('at') and self.env.now() - ws['at'] < 30: again.append((root, d)); continue   # still going?
            for f in os.listdir(d):                                        # the Windows live tap's files: temporary, never saved
                if re.match(r'^live\d+\.pcap$', f):
                    try: os.remove(os.path.join(d, f))
                    except OSError: pass
            if not self.env.win and ws.get('pid'):
                if self.env.alive(None, ws): again.append((root, d)); continue   # another Open Nova's recorder, still at work
                for pid in ws.get('tcpdump') or []: _end_tcpdump(pid, d)   # its recorder was killed: nothing else ends these
            for r in sorted(os.listdir(d)):
                rd = os.path.join(d, r)
                if not os.path.isdir(rd): continue
                ps = sorted((os.path.join(rd, f) for f in os.listdir(rd) if f.endswith(('.pcapng', '.pcap')) or '.pcap' in f), key=_natural)
                ps = [p for p in ps if not p.endswith(('.tmp', '.txt')) and _size(p) > 24
                      and not os.path.exists(os.path.splitext(p)[0] + '.etl')]      # beside its .etl: half converted, the next worker does it
                if ps:
                    self.env.mark('an earlier recording that wasn’t saved yet: %s' % ', '.join(os.path.basename(p) for p in ps))
                    for i, p in enumerate(ps): import_file(p, _earlier(d), {}, i + 1, len(ps))
                try: os.rmdir(rd)                   # only when empty
                except OSError: pass
            if os.path.normcase(root) != os.path.normcase(_work_root()) and not os.path.islink(d):   # the recorder's own folder (Mac, Windows): only its things
                self._mirror(d)
                if not ws and time.time() - os.path.getmtime(d) < 900: continue     # another Open Nova's, its password dialog still up?
                if not any(('.pcap' in f and _size(os.path.join(x, f)) > 24) or f.endswith('.etl') for x, _, fs in os.walk(d) for f in fs):   # .etl: the next worker converts it
                    shutil.rmtree(d, ignore_errors=True)
        with self.lock: self.left_again, self.left_at = self.left_again + again, self.env.now() + LEFT_AGAIN_S

    # ---- the tester's button, Report a problem
    def allow(self):
        with self.lock:
            if self.refused:
                return dict(self.status(), ok=False, error='Windows’ prompt was answered No this session: recording stays off until Open Nova is started again.')
            self.consent, self.error, self.man_fail = True, '', None
            if self.state in ('failed', 'busy') and self.handle is not None: self.retry += 1; self._control('on')   # the worker runs: it tries again
            if self.state in ('busy', 'failed'): self.state = 'needs-consent'
            self.env.mark('the tester allowed recording (this session)')
        return dict(self.tick(), ok=True)

    def flush(self, timeout=40.0):
        """Report a problem while recording: what is recorded so far is saved now (the recording goes on)."""
        with self.lock:
            if self.state != 'recording' or self.handle is None: self._mirror(self.dir); return {'ok': True, 'flushed': False}
            n0 = len(((self.ws or {}).get('converted')) or [])
            self.cut += 1; self.cut_at = self.env.now(); self.cut_why = 'a problem report'; self._control('on')
            self.env.mark('saving what is recorded so far (a problem report)')
        t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(0.5)
            with self.lock:
                ws = _read_json(os.path.join(self.dir, 'worker.json')) or {}
                if ws.get('cut') == self.cut and ws.get('state') == 'capturing' and (len(ws.get('converted') or []) > n0 or time.time() - t0 > 5):
                    self.ws = ws; self._take(ws); break
        while self.importing and time.time() - t0 < timeout + 30: time.sleep(0.3)
        return {'ok': True, 'flushed': True, 'seconds': round(time.time() - t0, 1)}

    def quit(self):
        with self.lock:
            if self.live is not None: self.live.stop(); self.live = None
            if self.dir and (self.handle is not None or not self.env.win): self._control('quit')

    # ---- what the app shows
    def _words(self):
        mf = self.man_fail
        if self.man['on'] or (self.man_end and self.state == 'saving') or (mf and self.state == mf['state'] and not (self.apps and self.consent)): return self._hand_words()
        st, ns = self.state, self.names or sorted(self.apps)
        who = ' and '.join(ns) or 'NovaStar’s app'
        isopen = '%s %s open' % (who, 'are' if len(ns) > 1 else 'is')
        mac = not self.env.win
        ask = 'macOS asks for your password once' if mac else 'Windows asks for permission once'
        act, tip, say = None, '', ''
        ws = self.ws or {}
        if st in ('off', 'idle'): say = ''
        elif st == 'needs-consent':
            say, act = '%s · not recorded yet' % isopen, 'allow'
            tip = 'Open Nova records what %s says to your processors without getting in the way: it only listens, the way Wireshark does. %s (only administrators may record).' % (who, ask)
        elif st == 'asking': say, tip = '%s · %s' % (isopen, 'macOS is asking for your password' if mac else 'Windows is asking to allow recording'), \
            'Type your password: the recorder (tcpdump) needs it.' if mac else 'Click Yes (it names Python: Open Nova’s recorder).'
        elif st == 'starting': say = '%s · starting the recording…' % isopen
        elif st == 'recording':
            sv = self.saved or {}
            say = '%s · recording%s%s' % (isopen, ' (%s)' % _mb(ws.get('bytes') or 0) if ws.get('bytes') else '',
                                          ' · saved %s' % time.strftime('%H:%M', time.localtime(sv['at']))
                                          if sv.get('at') and self.env.now() - sv['at'] < 3 * SAVE_EVERY_S else '')
            tip = ('Open Nova listens; %s talks to the processors as always. What is recorded is saved every %d minutes as it goes '
                   '(Tools ▸ Diagnostics) and goes into Report a problem: nothing needs closing. What stays inside this computer '
                   '(loopback) isn’t recorded.') % (who, max(1, SAVE_EVERY_S // 60))
        elif st == 'saving': say = 'Saving the %s recording…' % who
        elif st == 'saved':
            s = self.saved or {}
            say = '%s recording saved' % ' and '.join(s.get('names') or self.names or ['NovaStar app'])
            tip = 'In diagnostics, vendor/captures (Tools ▸ Diagnostics opens it); Report a problem takes it along. %s records.' % s.get('records', 0)
        elif st == 'refused': say, tip = '%s · not recorded (%s)' % (isopen, 'the password dialog was cancelled' if mac else 'Windows’ prompt was answered No'), 'Start Open Nova again to be asked again.'
        elif st == 'busy': say, tip, act = '%s · not recorded: Windows’ packet recorder is in use by another program' % isopen, (self.error or '') + ' Open Nova leaves it alone; Allow recording tries again.', 'allow'
        elif st == 'failed': say, tip, act = '%s · not recorded: recording didn’t start' % isopen, self.error, 'allow'
        elif st == 'unsupported': say, tip = '%s · not recorded' % isopen, 'This computer can’t record it: %s.' % self.error
        self.say, self.tip, self.action = say, tip, act

    def _hand_words(self):
        """The line while something is recorded by hand, while that is saved, and when it ended by itself."""
        st, mac, ws, mf = self.state, not self.env.win, self.ws or {}, self.man_fail or {}
        hosts = self.man['hosts'] or self.man_end or mf.get('hosts') or []
        who = ', '.join(hosts[:3]) + (' and %d more' % (len(hosts) - 3) if len(hosts) > 3 else '')
        act, tip = None, ''
        if self.man['on'] and st == 'recording':
            sv = self.saved or {}
            say = 'Recording everything to %s%s%s%s' % (who, ' and what %s says' % ' and '.join(sorted(self.apps)) if self.apps else '', ' (%s)' % _mb(ws['bytes']) if ws.get('bytes') else '',
                                                        ' · saved %s' % time.strftime('%H:%M', time.localtime(sv['at'])) if sv.get('at') and sv['at'] >= (self.man['since'] or 0) else '')
            tip = ('Everything between this computer and the processor, whatever the program: use its web page in a browser here. Reload the page with '
                   '%s first, so its files are sent again and not taken from the browser’s cache. Saved every %d minutes (Tools ▸ Diagnostics). '
                   'The recorded packets (.pcap) hold the web page’s login; the decoded recording (.nwl) doesn’t.') % ('⌘⇧R' if mac else 'Ctrl+Shift+R', max(1, SAVE_EVERY_S // 60))
        elif self.man['on'] and st == 'asking':
            say = '%s · %s' % (who, 'macOS is asking for your password' if mac else 'Windows is asking to allow recording')
            tip = 'Type your password: the recorder (tcpdump) needs it.' if mac else 'Click Yes (it names Python: Open Nova’s recorder).'
        elif self.man['on']: say = '%s · starting the recording…' % who
        elif st == 'saving': say = 'Saving the recording of %s…' % who
        else:
            if self.apps and not self.refused and not self.consent: act = 'allow'
            if mf.get('empty'): say, tip = 'Nothing was recorded from %s' % who, self.error[:1].upper() + self.error[1:] + '.'
            elif st == 'refused': say, tip = '%s isn’t recorded: %s' % (who, 'the password dialog was cancelled' if mac else 'Windows’ prompt was answered No'), 'Record now asks again.'
            elif st == 'busy': say, tip = '%s isn’t recorded: Windows’ packet recorder is in use by another program' % who, (self.error or '') + ' Open Nova leaves it alone; Record now tries again.'
            else: say, tip = '%s isn’t recorded: recording didn’t work' % who, '%s. Record now tries again.' % (self.error or 'No reason was given').rstrip('.')
        self.say, self.tip, self.action = say, tip, act

    def status(self):
        ws = self.ws or {}
        return {'ok': True, 'state': self.state, 'say': self.say, 'tip': self.tip, 'action': self.action, 'apps': sorted(self.apps),
                'consent': self.consent, 'refused': self.refused, 'error': self.error, 'worker': {k: ws.get(k) for k in ('state', 'bytes', 'run', 'error', 'backend', 'log', 'live')} if ws else None,
                'live': self.live.status() if self.live is not None else None,
                'saved': self.saved, 'ports': PORTS, 'history': list(self.history[-10:]),
                'manual': {'on': self.man['on'], 'hosts': list(self.man['hosts']), 'since': self.man['since']},
                'filters': (self.filters_sent or self._filters()) if self.env.win else dict(self._filters(), ranges=tcpdump_ranges()),
                'processors': self._hosts(), 'processorsOver': list(self.ips_over), 'notRecorded': LOOPBACK_NOTE,
                'programs': {k: {'open': [list(x) for x in v['open']], 'recorded': [list(x) for x in v['rec']], 'why': [list(x) for x in v['why']],
                                 'openBeforeOpenNova': v['before']} for k, v in self.progs.items()}}


def _size(p):
    try: return os.path.getsize(p)
    except OSError: return 0


def _natural(p):
    """Sort key: nova_en0.pcap, .pcap1 … .pcap10 in the order they were written."""
    return [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', os.path.basename(p))]


def _iface(p):
    """The Mac's network adapter a recorded file is from (nova_en9.pcap1 -> en9); Windows' files are of all adapters: ''."""
    m = re.match(r'^nova_([a-z]+\d+)(?:-\d+)?\.pcap\d*$', os.path.basename(p))
    return m.group(1) if m else ''


def _earlier(d):
    """What to call a recording an earlier session (folder d) left behind: still findable as the H's web page's."""
    return [n for n in (_read_json(os.path.join(d, 'control.json')) or {}).get('names') or [] if n == HAND] + ['earlier session']


def _end_tcpdump(pid, d):
    """End a tcpdump a killed recorder left behind: only one that writes into that session's folder d."""
    import signal
    try:
        cmd = subprocess.run(['ps', '-ww', '-o', 'command=', '-p', str(int(pid))], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout.decode('utf-8', 'replace')
        if 'tcpdump' in cmd and os.path.join(d, 'run') in cmd: os.kill(int(pid), signal.SIGTERM); time.sleep(0.5)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError): pass


def _lots(paths):
    """The parts in lots of at most WHOLE_MAX (each lot is decoded in memory); a lot of one part is left out (it has its .nwl)."""
    out, n = [[]], 0
    for p in paths:
        z = _size(p)
        if out[-1] and n + z > WHOLE_MAX: out.append([]); n = 0
        out[-1].append(p); n += z
    return [x for x in out if len(x) > 1]


def join_parts(paths, ifc, hosts, owners):
    """The saved parts of one recording by hand, decoded once as one: what goes on over a save (a long answer, a WebSocket)
    is whole here. -> …_H_web_page_network[_en9]_whole.nwl (the packets stay in the parts). vendortap.import_capture's answer."""
    vt, data = _vt(), bytearray()
    for p in paths:
        with open(p, 'rb') as f: data += _pcap_body(f.read(), not data)
    with _imp_lock:
        base = _free_name(vt, time.strftime('%H%M%S_') + '%s_network%s_whole' % (vt._safe(HAND), '_' + ifc if ifc else ''), ('.nwl',))
        head = 'Recording by hand of everything to and from %s: %d saved parts decoded as one (%s): %s … %s' % (
            ', '.join(hosts), len(paths), _mb(len(data)), os.path.basename(paths[0]), os.path.basename(paths[-1]))
        return vt.import_capture(base, bytes(data), keep_original=False, tag=_tagger(owners), head_text=head, base=base)


def _pcap_body(b, first):
    """A capture file's bytes to put after another's. .pcapng: as it is (sections follow each other); .pcap: without its
    header unless it is the first, and without a last packet cut short."""
    if b[:4] == b'\x0a\x0d\x0d\x0a': return b
    e, o = '<' if b[:1] in (b'\xd4', b'\x4d') else '>', 24
    while o + 16 <= len(b):
        n = struct.unpack_from(e + 'I', b, o + 8)[0]
        if o + 16 + n > len(b): break
        o += 16 + n
    return b[0 if first else 24:o]


def _free_name(vt, stem, exts):
    d, base, k = vt.vendor_dir('captures'), stem, 1
    while any(os.path.exists(os.path.join(d, base + e)) for e in exts): k += 1; base = '%s-%d' % (stem, k)
    return base


def _tagger(owners):
    """import_capture's tag: which program on this computer a record is from, by its local port."""
    def tag(r):
        c = r.get('cli')
        if c and owners:
            try: who = owners.get(int(str(c).rsplit(':', 1)[1]))
            except (ValueError, IndexError): who = None
            if who: r['app'] = who
    return tag


def import_file(path, names, owners, n=1, of=1, hosts=()):
    """A recorded .pcapng / .pcap -> diagnostics/<day>/vendor/captures/<time>_<app>_network[_en9].<ext> + its .nwl (records
    tagged with the program on this computer: 'app'). hosts: recorded by hand, everything to and from these.
    -> vendortap.import_capture's answer."""
    vt = _vt()
    ext = '.pcapng' if path.endswith('.pcapng') else '.pcap'
    with _imp_lock:                                    # one at a time: names stay unique (two saves in the same second)
        d = vt.vendor_dir('captures')
        ifc = _iface(path)
        base = _free_name(vt, time.strftime('%H%M%S_') + vt._safe('_'.join(names) or 'vendor', 30) + '_network' + ('_' + ifc if ifc else '') + ('_%d' % n if of > 1 else ''), (ext, '.nwl'))
        dst = os.path.join(d, base + ext)
        try:
            os.replace(path, dst)
        except OSError:                                # on another disk: copied, then the original goes
            try: shutil.copyfile(path, dst)
            except OSError as e: return {'ok': False, 'error': 'couldn’t move %s: %s' % (path, e)}
            try: os.remove(path)
            except OSError: pass
        return _decode(vt, dst, base, ext, names, owners, n, of, ifc, hosts)


def _decode(vt, dst, base, ext, names, owners, n, of, ifc='', hosts=()):
    try: size = os.path.getsize(dst)
    except OSError: size = 0
    if size > vt.IMPORT_MAX: return {'ok': False, 'error': 'too big to decode here (%s): kept as it is' % _mb(size), 'original': vt._rel(dst)}
    with open(dst, 'rb') as f: data = f.read()
    progs = {}
    for lp, name in (owners or {}).items(): progs.setdefault(name, []).append(lp)
    head = 'Network recording of %s (%s%s, %s): only listened, nothing was in the way. Programs here: %s' % (
        (', '.join(names) or 'NovaStar apps') + (' (recorded by hand: everything to and from %s)' % ', '.join(hosts) if hosts else ''),
        'pktmon' if ext == '.pcapng' else 'tcpdump' + (' on ' + ifc if ifc else ''), ', part %d of %d' % (n, of) if of > 1 else '', _mb(size),
        '; '.join('%s (local ports %s)' % (k, ', '.join(map(str, sorted(v)[:12]))) for k, v in sorted(progs.items())) or 'not known')
    try: return vt.import_capture(os.path.basename(dst), data, keep_original=False, original_path=dst, tag=_tagger(owners), head_text=head, base=base)
    except ValueError as e: return {'ok': False, 'error': 'not readable as a capture: %s' % e, 'original': vt._rel(dst)}


AUTO = None
_started = threading.Event()
_imp_lock = threading.Lock()


def get():
    global AUTO
    if AUTO is None: AUTO = Coordinator()
    return AUTO


def run(stop=None):
    """The helper's thread (novalink serve): a look every POLL_S s, for as long as the helper runs."""
    if _started.is_set(): return
    _started.set()
    c = get()
    if c.env.disabled() or not (c.env.win or c.env.mac): c.tick(); return
    while not (stop and stop.is_set()):
        c.tick()
        time.sleep(POLL_S if c.env.win or c.man['on'] or c.man_end is not None or c.launching else 5.0)


def flush(timeout=40.0):
    return AUTO.flush(timeout) if AUTO is not None else {'ok': True, 'flushed': False}


def _atexit():
    if AUTO is not None:
        try: AUTO.quit()
        except Exception: pass  # noqa: BLE001


import atexit   # noqa: E402 - the worker also stops by itself when the helper's process is gone
atexit.register(_atexit)


def _hm(t, now=None):
    """A time for REPORT.md: 14:05:09, with the day when it isn't today."""
    if t is None: return 'now'
    lt, ln = time.localtime(t), time.localtime(now if now is not None else time.time())
    return time.strftime('%H:%M:%S' if lt[:3] == ln[:3] else '%Y-%m-%d %H:%M:%S', lt)


def _spans(segs, now=None):
    return ', '.join('%s–%s' % (_hm(a, now), _hm(b, now)) for a, b in segs) or '—'


def report_md(c=None):
    """REPORT.md's lines: the recorder's state, then one row per NovaStar program seen this session: when it was open, when
    it was recorded, and why not when it wasn't; what is never recorded (loopback)."""
    c = c or AUTO
    if c is None: return []
    a, now = c.status(), c.env.now()
    L = ['Network recording (pktmon / tcpdump, passive): %s%s; %s; recent: %s' % (
        a['state'], ' — ' + c.say if c.say else '', 'allowed this session' if a['consent'] else 'not allowed this session' + (' (prompt answered No)' if a['refused'] else ''),
        ', '.join('%s %s' % (h['state'], _hm(h['at'], now)) for h in a['history']) or '—') + (' Error: %s' % a['error'] if a['error'] else ''), '']
    if c.progs:
        L += ['| Program | Open | Recorded | Not recorded because |', '|---|---|---|---|']
        for name in sorted(c.progs):
            p = c.progs[name]
            why = ['%s %s' % (_hm(t, now), w) for t, w in p['why']]
            if p['before']: why.insert(0, 'already open when Open Nova started: before that, not recorded')
            if not c.env.win and c.env.mac: why.append('macOS recording is untested')
            if not c.env.win and not c.env.mac: why.append('NovaStar’s apps don’t run on Linux: no recording here')
            L.append('| %s | %s | %s | %s |' % (name, _spans(p['open'], now), _spans(p['rec'], now), '; '.join(why) or '—'))
        L.append('')
    f = a['filters']
    if c.env.win:
        L.append('Recorded (pktmon, network adapters): ports %s, and all traffic of the processors %s.' % (
            ', '.join(map(str, f['ports'])), ', '.join(f['ips']) or '(none seen yet)') +
            (' More processors than the filters hold, recorded on those ports only: %s.' % ', '.join(a['processorsOver']) if a['processorsOver'] else ''))
    else:
        L.append('Recorded (tcpdump, en* / bridge): ports %s (port 80 to private addresses only)%s.' % (
            f['ranges'], ', and by hand all traffic of %s' % ', '.join(f['ips']) if f['ips'] else ''))
    if a['manual']['on']: L.append('By hand since %s: everything to and from %s.' % (_hm(a['manual']['since'], now), ', '.join(a['manual']['hosts'])))
    if c.man_fail: L.append('The last recording by hand (%s, %s): %s.' % (', '.join(c.man_fail['hosts']), _hm(c.man_fail['at'], now), c.man_fail['error'] or c.man_fail['state']))
    return L + [LOOPBACK_NOTE, '']


def handle(p, body):
    """vendortap.handle passes /api/hw/vendor/net-* here."""
    c, p = get(), str(p).split('?')[0].rsplit('/', 1)[-1]
    if p == 'net-record': return c.record(bool((body or {}).get('on')), (body or {}).get('hosts'))
    if p == 'net-auto': return dict(c.status(), ok=True, running=_started.is_set())
    if p == 'net-auto-allow': return c.allow()
    if p == 'net-status': return dict(c.status(), ok=True, running=_started.is_set(), supported=c.env.supported()[0], why=c.env.supported()[1])
    return {'ok': False, 'error': 'unknown: ' + p}
