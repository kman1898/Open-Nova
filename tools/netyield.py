"""netyield.py - Open Nova steps aside on the network: while a NovaStar program on this computer (NovaLCT, its
MarsServerProvider, Unico, CabinetTool, any other NovaStar program) holds a TCP connection to a processor, Open Nova sends
that processor nothing (novalink.net_yield), and takes it back when the program has let go. Stdlib only.

User, 2026-12-03: a tester's receiving-card program update in NovaLCT (Send parameters to receiving cards ▸ Send By
Physical Address) failed with "In case of the failure of program updating …" while Open Nova's Monitor read the same
NovaPro HD (port 5200) every few seconds. NovaLCT pauses its own monitoring while it sends; Open Nova must too.
A VX1000 takes only one TCP connection and drops the others (live 2026-10-11), so on such a processor the two can't share
at all. Open Nova already did this for USB / COM controllers (tools/usbauto.py); this is the network half.

How: a helper thread (novalink serve) looks every POLL_S s: the NovaStar programs running here (netcap.Env: the process
list, vendortap.nova_program), then their TCP connections (Windows: iphlpapi's table, no child process; macOS: lsof for
those pids only). A connection to another computer on one of NovaStar's ports (netcap.PORTS) in state ESTABLISHED or
SYN_SENT = that program uses that processor. Open Nova's own helper is never one of them, and a program connected through
Open Nova (the bridge / proxy on 127.0.0.x) is loopback: both then work, as before.
  held      -> novalink.net_yield(address, why): idle connection closed, a running read stops at its next frame, new
               requests are refused "busy" with why (the Monitor shows it and keeps the last reading; nothing is raised as a
               wall error). Open Nova's own Send / Save that is already running is not cut.
  let go    -> RELEASE_S later (NovaLCT reconnects now and then) novalink.net_yield(address, None): Open Nova reads again.
Every change is a recorder mark (source 'vendor'). Only this computer's programs are seen: NovaLCT on another PC is not.
Linux: NovaStar's programs don't run there: off.

  Coordinator(env) / Env   the logic and the real world (tests pass a fake one)
  status()                 {held: [{host, program, port, since}]} for /api/hw/links and REPORT.md
"""
import os
import sys
import threading
import time

import wirelog

IS_WIN, IS_MAC = sys.platform == 'win32', sys.platform == 'darwin'
POLL_S = 2.5             # a look this often while no NovaStar program runs here
POLL_FAST = 0.5          # … and this often while one runs (Windows: the table is ~10 ms, no child process): a program that
                         # connects and starts at once finds Open Nova gone within about half a second
RELEASE_S = 15.0         # the program's connection gone this long -> Open Nova uses the processor again (NovaLCT may reconnect
                         # around a program update's restarts; live-unconfirmed how long it stays away)
TCP_HELD = (3, 5)        # MIB_TCP_STATE_SYN_SENT, ESTABLISHED (Windows' table)


def _nc():
    import netcap
    return netcap


def _loop(ip):
    return not ip or ip.startswith('127.') or ip in ('0.0.0.0', '::', '::1', '*')


def holders_from_rows(rows, pidnames, ports):
    """rows = [(local ip, local port, remote ip, remote port, pid, state)] (Windows' table with states, or lsof's, state 5)
    -> {processor address: {program, port}}: who holds which processor (first seen wins; own addresses / loopback never)."""
    own = set(r[0] for r in rows)
    out = {}
    for la, lp, ra, rp, pid, st in rows:
        if pid not in pidnames or st not in TCP_HELD or rp not in ports or _loop(ra) or ra in own: continue
        h = {'program': pidnames[pid], 'port': rp}
        rank = lambda x: (x['program'] == 'MarsServerProvider', x['program'], x['port'])   # the same answer every look
        if ra not in out or rank(h) < rank(out[ra]): out[ra] = h
    return out


def lsof_rows(text):
    """`lsof -nP -a -iTCP -sTCP:ESTABLISHED -p …` (macOS) -> rows as holders_from_rows takes them."""
    out = []
    for c in _vt().parse_lsof(text):
        lh, _, lp = c['local'].rpartition(':'); rh, _, rp = c['remote'].rpartition(':')
        if not rh or not rp.isdigit(): continue
        out.append((lh.strip('[]'), int(lp) if lp.isdigit() else 0, rh.strip('[]'), int(rp), c['pid'], 5 if c['state'] in ('ESTABLISHED', '') else 3))
    return out


def _vt():
    import vendortap
    return vendortap


class Env:
    """The real world for the Coordinator. Tests replace it with a fake that has the same methods."""
    on = IS_WIN or IS_MAC

    running = ''         # after holders(): the NovaStar program with a window (or NovaLCT's Mars) running here, '' = none

    def now(self): return time.time()

    def holders(self):
        """{processor address: {program, port}} of the NovaStar programs on this computer now."""
        nc = _nc(); e = nc.Env()
        procs = e.processes()
        pidnames = {pid: n for pid, n in e._pidnames(procs).items() if pid != os.getpid() and n != 'Open Nova'}
        apps = sorted(e.apps(procs)) + sorted(set(n for n in pidnames.values() if n == 'MarsServerProvider'))
        self.running = apps[0] if apps else ''
        if not pidnames: return {}
        if IS_WIN:
            rows = nc.win_table(states=True)[0]
        else:
            vt = _vt()
            rows = lsof_rows(vt._run(['lsof', '-nP', '-a', '-iTCP', '-sTCP:ESTABLISHED', '-p', ','.join(str(p) for p in sorted(pidnames))], 10,
                                     strict=True))   # not run / too slow: raises, and what is held stays held
        return holders_from_rows(rows, pidnames, nc.PORTS_SET)

    def yield_host(self, host, why):
        _vt()._links().net_yield(host, why)        # the helper's own copy (it runs as __main__): `import novalink` would be a second pool

    def around(self, name):
        """A NovaStar program runs here ('' = none): the TCP links are then closed after each request (novalink.release)."""
        _vt()._links().VENDOR_AROUND[0] = name

    def mark(self, text):
        wirelog.mark('Processor sharing: ' + text, source='vendor')


def why_text(program, host, port):
    who = 'NovaLCT (its MarsServerProvider)' if program == 'MarsServerProvider' else program
    return ('%s is connected to %s:%s — Open Nova leaves this processor alone until %s lets go (so the two never talk to it '
            'at once)' % (who, host, port, who))


class Coordinator:
    def __init__(self, env=None):
        self.env = env or Env()
        self.lock = threading.RLock()
        self.held = {}     # address -> {program, port, since, last, why}
        self.error = ''
        self.running = ''  # a NovaStar program runs here (env.running): Open Nova's TCP links close after each request

    def tick(self):
        with self.lock:
            now = self.env.now()
            try: cur = self.env.holders(); self.error = ''
            except Exception as e:  # noqa: BLE001 - nothing seen this look: what is held stays held until RELEASE_S
                if str(e) != self.error: self.env.mark('could not read the connections: %s: %s' % (type(e).__name__, e))
                self.error = str(e); cur = None
            run = getattr(self.env, 'running', '') if cur is not None else self.running
            if run != self.running:
                self.running = run
                try: self.env.around(run)
                except Exception: pass  # noqa: BLE001
                self.env.mark(('%s runs here: Open Nova closes its processor connections after each request (one-connection '
                               'processors stay free for it)' % run) if run else 'no NovaStar program runs here: connections kept open again')
            for host, h in (cur or {}).items():
                old = self.held.get(host)
                why = why_text(h['program'], host, h['port'])
                if old is None or old['why'] != why:
                    self.env.yield_host(host, why)
                    self.env.mark('%s connected to %s:%s: Open Nova stops talking to it' % (h['program'], host, h['port']))
                self.held[host] = dict(h, since=old['since'] if old else now, last=now, why=why)
            for host, h in list(self.held.items()):
                if cur is not None and host not in cur and now - h['last'] >= RELEASE_S:
                    self.env.yield_host(host, None); del self.held[host]
                    self.env.mark('%s let go of %s (%.0f s): Open Nova reads it again' % (h['program'], host, now - h['since']))
            return self.status()

    def status(self):
        return {'held': [{'host': k, 'program': v['program'], 'port': v['port'], 'since': round(v['since'], 1), 'why': v['why']}
                         for k, v in sorted(self.held.items())], 'running': self.running or None, 'error': self.error or None}


AUTO = None
_started = threading.Event()


def get():
    global AUTO
    if AUTO is None: AUTO = Coordinator()
    return AUTO


def status():
    return get().status() if AUTO is not None else {'held': [], 'running': None, 'error': None}


def run(stop=None):
    """The helper's thread (novalink serve)."""
    if _started.is_set(): return
    _started.set()
    c = get()
    if not c.env.on or os.environ.get('OPENNOVA_NET_YIELD') == '0': return
    bad = ''
    while not (stop and stop.is_set()):
        try: c.tick(); bad = ''
        except Exception as e:  # noqa: BLE001 - this thread never ends: without it Open Nova would talk to a processor NovaLCT holds
            if str(e) != bad: wirelog.mark('Processor sharing: error: %s: %s' % (type(e).__name__, e), source='vendor')
            bad = str(e)
        time.sleep(POLL_FAST if c.running and IS_WIN else POLL_S)


def report_md():
    """REPORT.md's lines (empty when nothing holds a processor)."""
    s = status()
    if not s['held']: return []
    out = ['', '## Processors a NovaStar program holds (Open Nova stays off them)', '']
    for h in s['held']:
        out.append('- %s:%s — %s, since %s' % (h['host'], h['port'], h['program'], time.strftime('%H:%M:%S', time.localtime(h['since']))))
    return out
