"""livetap.py - NovaLCT's traffic read live from the network recorder's files, into tools/livestate.py. Stdlib only.

While NovaLCT holds a processor, Open Nova sends it nothing (tools/netyield.py); the app's feedback comes from what NovaLCT
itself says to it (livestate). The relay feeds livestate at once; this feeds it from the passive recorder (tools/netcap.py,
docs/VENDOR_CAPTURE.md §0b), about POLL_S late, while a NovaStar program is recorded or a Record now runs:
  - macOS (Linux) [I] untested on a real Mac: the worker's tcpdumps write packet by packet (-U), so their files
    (<session>/run<N>/nova_<ifc>.pcap, .pcap1 … at -C, one chain per network adapter) are followed as they grow;
  - Windows: pktmon's files can't be read until they are converted (every netcap.SAVE_EVERY_S), so the elevated worker also
    keeps a listening raw socket (netcap_worker.RawTap) that writes only NovaLCT-port packets of the known processors to
    <session>/live<N>.pcap (LINKTYPE_RAW, 4 MB each, the last two kept); those are followed the same way.
Nothing is ever sent from here. Only TCP 5200-5232 (NovaLCT's TG ports, netcap.PORT_RANGES) is read; the processor is the
side on that port. Each TCP direction is put back in order (as wirelog.from_capture does: a retransmission keeps only its
new bytes, a segment that overtook another waits for it AHEAD_N segments / AHEAD_S s, then the gap is skipped and
livestate's half-read frames of that connection are dropped) and passed to livestate.feed(host, conn, 'tx' / 'rx', bytes).

    PcapTail(path)        one growing .pcap: .feed(bytes) / .read() -> [(t, linktype, packet)] (a record cut short waits)
    ip_of / l4_of         link layer -> IP packet (Ethernet + VLAN, raw, BSD loopback, Linux cooked) -> IPv4 / IPv6 + L4
    Reasm(deliver, gap, end)   per-direction TCP order
    LiveTail(dir, who)    follows a recorder session folder; .poll() one look, .start() / .stop() a thread every POLL_S
"""
import collections
import glob
import ipaddress
import os
import re
import socket
import struct
import threading
import time

import livestate
import wirelog

LO, HI = 5200, 5232                    # NovaLCT's TG ports (netcap.PORT_RANGES): MCTRL / VX … 5200, an H's output cards 5201+
POLL_S = 0.3
READ_MAX = 4 << 20                     # bytes read from one file in one look (a long backlog: the rest next time)
REC_MAX = 262144 + 65536               # a record longer than this: not a packet capture after all (the file is left alone)
FLOWS_MAX = 256
AHEAD_N, AHEAD_S = wirelog.AHEAD_N, wirelog.AHEAD_S
IDLE_S = 30.0                          # a file with nothing new this long, when a later one took its place, is no longer read
M32 = 0xFFFFFFFF
FIN, SYN, RST = 0x01, 0x02, 0x04
MAGICS = {b'\xd4\xc3\xb2\xa1': ('<', False), b'\x4d\x3c\xb2\xa1': ('<', True), b'\xa1\xb2\xc3\xd4': ('>', False), b'\xa1\xb2\x3c\x4d': ('>', True)}


# ------------------------------------------------------------------ one growing .pcap
class PcapTail:
    """A .pcap that is still being written: each read() returns the whole records added since the last one."""

    def __init__(self, path=''):
        self.path, self.off, self.buf, self.hdr = path, 0, b'', None
        self.bad, self.gone, self.seen = '', False, time.time()

    def feed(self, data):
        """The file's next bytes -> [(t, linktype, packet bytes)]; the start of a record cut short is kept for the next."""
        out = []
        if self.bad: return out
        b, o = self.buf + data, 0
        if self.hdr is None:
            if len(b) < 24: self.buf = b; return out
            m = MAGICS.get(b[:4])
            if not m: self.bad, self.buf = 'not a .pcap file', b''; return out
            self.hdr = (m[0], m[1], struct.unpack_from(m[0] + 'I', b, 20)[0] & 0x0FFFFFFF); o = 24
        e, ns, lt = self.hdr
        while len(b) - o >= 16:
            s, sub, cap, _ = struct.unpack_from(e + 'IIII', b, o)
            if cap > REC_MAX: self.bad = 'a record of %d bytes: not a packet capture' % cap; b, o = b'', 0; break
            if len(b) - o - 16 < cap: break
            out.append((s + sub / (1e9 if ns else 1e6), lt, b[o + 16:o + 16 + cap])); o += 16 + cap
        self.buf = b[o:]
        return out

    def read(self):
        """What was added to the file since the last look. A file that went (moved to vendor/captures) is .gone."""
        try: size = os.path.getsize(self.path)
        except OSError: self.gone = True; return []
        if size < self.off: self.off, self.buf, self.hdr, self.bad = 0, b'', None, ''   # written anew
        if size == self.off: return []
        try:
            with open(self.path, 'rb') as f:
                f.seek(self.off); data = f.read(min(size - self.off, READ_MAX))
        except OSError: return []
        self.off += len(data); self.seen = time.time()
        return self.feed(data)


# ------------------------------------------------------------------ packets
def ip_of(lt, p):
    """The IP packet inside one captured packet of link type lt, or None. IPv4: wirelog._ip_of, the recorder's own (pktmon's
    Wi-Fi packets too: 802.11 data frames, bare IPv4 under Ethernet's link type); IPv6, which that leaves out: _ip6_of."""
    try: ip = wirelog._ip_of(lt, p)
    except (struct.error, IndexError, ValueError): ip = None
    return ip or _ip6_of(lt, p)


def _ip6_of(lt, p):
    """IPv6 (and plain IPv4) under the usual link types."""
    if lt == 1:                                                       # Ethernet (+ VLAN tags)
        if len(p) < 14: return None
        o, et = 14, struct.unpack_from('!H', p, 12)[0]
        while et in (0x8100, 0x88A8) and len(p) >= o + 4: et = struct.unpack_from('!H', p, o + 2)[0]; o += 4
        return p[o:] if et in (0x0800, 0x86DD) else None
    if lt in (0, 108): return p[4:] if len(p) > 4 and p[4] >> 4 in (4, 6) else None     # BSD loopback (macOS lo0)
    if lt == 113: return p[16:] if len(p) > 16 and struct.unpack_from('!H', p, 14)[0] in (0x0800, 0x86DD) else None   # Linux cooked
    if lt == 276: return p[20:] if len(p) > 20 and struct.unpack_from('!H', p, 0)[0] in (0x0800, 0x86DD) else None   # Linux cooked v2
    if lt in (101, 12, 14, 228, 229): return p if p[:1] and p[0] >> 4 in (4, 6) else None   # raw IP
    return None


def l4_of(ip):
    """IP packet -> (src, dst, protocol, the transport layer's bytes), or None (too short, a later fragment)."""
    if not ip: return None
    v = ip[0] >> 4
    if v == 4:
        ihl = (ip[0] & 15) * 4
        if ihl < 20 or len(ip) < ihl: return None
        if struct.unpack_from('!H', ip, 6)[0] & 0x1FFF: return None   # a later fragment: no TCP header in it
        tot = struct.unpack_from('!H', ip, 2)[0] or len(ip)           # 0: a large send seen before the adapter cut it up
        return socket.inet_ntoa(ip[12:16]), socket.inet_ntoa(ip[16:20]), ip[9], ip[ihl:max(ihl, min(tot, len(ip)))]
    if v == 6 and len(ip) >= 40:
        nh, o = ip[6], 40
        plen = struct.unpack_from('!H', ip, 4)[0]
        end = 40 + plen if plen else len(ip)
        while nh in (0, 43, 44, 51, 60) and len(ip) >= o + 8:         # extension headers
            if nh == 44:
                if struct.unpack_from('!H', ip, o + 2)[0] & 0xFFF8: return None   # a later fragment
                nh, o = ip[o], o + 8
            elif nh == 51: nh, o = ip[o], o + (ip[o + 1] + 2) * 4
            else: nh, o = ip[o], o + (ip[o + 1] + 1) * 8
        return socket.inet_ntop(socket.AF_INET6, ip[8:24]), socket.inet_ntop(socket.AF_INET6, ip[24:40]), nh, ip[o:min(end, len(ip))]
    return None


def is_tg(sp, dp):
    return LO <= sp <= HI or LO <= dp <= HI


def processor_side(src, sp, dst, dp):
    """-> (processor address, processor port, program address, program port, 'tx' (program -> processor) / 'rx'). The
    processor is the side on 5200-5232 (both: the lower port)."""
    if LO <= dp <= HI and not (LO <= sp <= HI and sp < dp): return dst, dp, src, sp, 'tx'
    return src, sp, dst, dp, 'rx'


def _proc_addr(a):
    try: x = ipaddress.ip_address(a)
    except ValueError: return False
    return not (x.is_loopback or x.is_multicast or x.is_unspecified)


# ------------------------------------------------------------------ TCP, back in order
class Reasm:
    """Each TCP direction (src, sport, dst, dport) in order, as wirelog.from_capture does: deliver(key, data, t) with the next
    bytes; gap(key) when bytes are missing for good (the stream goes on after them); end(key) at RST or both FINs."""

    def __init__(self, deliver, gap=None, end=None):
        self.deliver, self.gap, self.end = deliver, gap or (lambda k: None), end or (lambda k: None)
        self.flows = collections.OrderedDict()
        self.fins = {}

    def _flow(self, key):
        f = self.flows.get(key)
        if f is None:
            f = self.flows[key] = {'next': None, 'ahead': {}}
            while len(self.flows) > FLOWS_MAX: self.flows.popitem(last=False)
        return f

    @staticmethod
    def _behind(f, seq, data):
        """Old / overlapping (a retransmission, the same packet in two files): only its new part."""
        skip = (f['next'] - seq) & M32
        return (f['next'], data[skip:]) if 0 < skip < 0x80000000 else (seq, data)

    def _take(self, key, f, seq, data, t):
        f['next'] = (seq + len(data)) & M32
        self.deliver(key, data, t)

    def _drain(self, key, f, t, force=False):
        ah = f['ahead']
        while ah:
            seq = min(ah, key=lambda s: ((s - f['next'] + 0x80000000) & M32))
            d = (seq - f['next']) & M32
            if 0 < d < 0x80000000:
                if not force and len(ah) < AHEAD_N and t - min(x[0] for x in ah.values()) < AHEAD_S: return
                self.gap(key); f['next'] = seq                        # never came: go on after the gap
            t1, b = ah.pop(seq); s1, b = self._behind(f, seq, b)
            if b: self._take(key, f, s1, b, t1)

    def packet(self, t, src, sp, dst, dp, seq, flags, data):
        key = (src, sp, dst, dp)
        if flags & SYN:                                               # a new connection on these ports: what was before is gone
            if key in self.flows: self._close(key)                    # (a SYN-ACK leaves the program's side as it is)
            self.flows[key] = {'next': (seq + 1) & M32, 'ahead': {}}
            seq = (seq + 1) & M32
        f = self._flow(key)
        if data:
            if f['next'] is None: self._take(key, f, seq, data, t)
            else:
                self._drain(key, f, t)
                seq, data = self._behind(f, seq, data)
                if data:
                    if seq != f['next']:                              # something before it is missing: it may still come
                        if len(f['ahead'].get(seq, (0, b''))[1]) < len(data): f['ahead'][seq] = (t, data)
                        self._drain(key, f, t)
                    else:
                        self._take(key, f, seq, data, t)
                        if f['ahead']: self._drain(key, f, t)
        if flags & RST: self._close(key)
        elif flags & FIN:
            if f['ahead']: self._drain(key, f, t, force=True)
            ck = frozenset((key[:2], key[2:]))
            self.fins[ck] = self.fins.get(ck, 0) | (1 if key[:2] < key[2:] else 2)
            if self.fins[ck] == 3: self._close(key)

    def flush(self, t):
        """Segments still waiting for one that never came (by the time t of the latest packet): taken after their gap."""
        for key, f in list(self.flows.items()):
            if f['ahead']: self._drain(key, f, t)

    def _close(self, key):
        back = (key[2], key[3], key[0], key[1])
        for k in (key, back): self.flows.pop(k, None)
        self.fins.pop(frozenset((key[:2], key[2:])), None)
        self.end(key)


# ------------------------------------------------------------------ a recorder session folder, followed
def _natural(p):
    return [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', p.replace('\\', '/'))]


def session_files(d):
    """The files the recorder writes packet by packet in session folder d, oldest first: Windows' live tap
    (live<N>.pcap), the Mac's tcpdumps (run<N>/nova_<ifc>[-k].pcap[N])."""
    fs = glob.glob(os.path.join(glob.escape(d), 'live*.pcap')) + glob.glob(os.path.join(glob.escape(d), 'run*', 'nova_*.pcap*'))
    fs = [p for p in fs if re.search(r'\.pcap\d*$', p)]
    return sorted(fs, key=lambda p: _natural(os.path.relpath(p, d)))


def _chain(d, p):
    """(run number, adapter) of a recorder file: files of one adapter's tcpdump follow each other (-C); another adapter's
    file beside them says nothing about this one (en0 quiet for 30 s while en7 is recorded is still being written)."""
    m = re.match(r'(?:run(\d+)/)?(nova_.+|live)(?:(?<=live)\d+)?\.pcap\d*$', os.path.relpath(p, d).replace('\\', '/'))
    return (int(m.group(1) or 0), m.group(2)) if m else (0, '')


class LiveTail:
    """Follows one recorder session folder and feeds livestate. who(program's local port) -> the program's name for
    livestate's 'by', or None when the connection is Open Nova's own (left out); asked once per connection."""

    def __init__(self, d, who=None, sink=None):
        self.dir, self.who, self.sink = d, who, sink or livestate
        self.tails, self.done = {}, set()                             # files followed now / finished with (never read again)
        self.src = collections.OrderedDict()                          # conn -> program name / None (Open Nova's own)
        self.reasm = Reasm(self._data, self._gap, self._over)
        self.n = {'packets': 0, 'tg': 0, 'bytes': 0, 'gaps': 0, 'files': 0}
        self.error, self.last = '', None
        self.thread, self.halt = None, threading.Event()

    def _conn(self, key):
        h, hp, c, cp, d = processor_side(*key)
        return h, (c, cp, hp), d

    def _source(self, conn):
        if conn not in self.src:
            try: self.src[conn] = self.who(conn[1]) if self.who else 'NovaLCT'
            except Exception: self.src[conn] = 'NovaLCT'  # noqa: BLE001 - a name is all it costs
            while len(self.src) > 1024: self.src.popitem(last=False)
        return self.src[conn]

    def _data(self, key, data, t):
        h, conn, d = self._conn(key)
        by = self._source(conn)
        if by is None: return                                         # Open Nova's own: not what NovaLCT did
        self.n['bytes'] += len(data)
        self.sink.feed(h, conn, d, data, t=t, source=by)

    def _gap(self, key):
        """Bytes of this connection were never recorded: livestate's half-read frames of it are dropped (it finds the next)."""
        self.n['gaps'] += 1
        self._end(key)

    def _end(self, key):
        h, conn, _ = self._conn(key)
        self.sink.close(h, conn)

    def _over(self, key):
        """The connection ended: the next one from the same port may be another program's."""
        self._end(key); self.src.pop(self._conn(key)[1], None)

    def packet(self, t, lt, pkt):
        """One captured packet: a TCP segment to / from a NovaLCT port goes on to its connection."""
        x = l4_of(ip_of(lt, pkt))
        if not x or x[2] != 6 or len(x[3]) < 20: return
        src, dst, _, l4 = x
        sp, dp, seq = struct.unpack_from('!HHI', l4, 0)
        if not is_tg(sp, dp): return
        off = (l4[12] >> 4) * 4
        if off < 20: return
        h = processor_side(src, sp, dst, dp)[0]
        if not _proc_addr(h): return
        self.n['tg'] += 1
        self.reasm.packet(t, src, sp, dst, dp, seq, l4[13], bytes(l4[off:]))
        self.last = t

    def poll(self):
        """One look: new files, new bytes in each (oldest first), fed on. -> packets read."""
        for p in session_files(self.dir):
            if p not in self.tails and p not in self.done: self.tails[p] = PcapTail(p)
        n, order, now = 0, sorted(self.tails, key=lambda p: _natural(os.path.relpath(p, self.dir))), time.time()
        chains = [_chain(self.dir, p) for p in order]
        for i, p in enumerate(order):
            tl = self.tails[p]
            later = any(c == chains[i] or c[0] > chains[i][0] for c in chains[i + 1:])   # the same adapter's next file, or a newer run
            pk = tl.read()
            for t, lt, pkt in pk:
                try: self.packet(t, lt, pkt)
                except (struct.error, IndexError, ValueError): pass   # one odd packet
            n += len(pk)
            if tl.gone or (tl.bad and i < len(order) - 1) or (later and now - tl.seen > IDLE_S and not tl.buf):
                del self.tails[p]; self.done.add(p)                   # moved away (saved), or done: a later file goes on
        self.n['packets'] += n
        self.n['files'] = len(self.tails)
        if self.last is not None: self.reasm.flush(self.last)
        return n

    def _run(self):
        while not self.halt.is_set():
            try: self.poll(); self.error = ''
            except Exception as e:  # noqa: BLE001 - the feedback stops for a moment, the recording never
                self.error = '%s: %s' % (type(e).__name__, e)
            self.halt.wait(POLL_S)

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name='livetap', daemon=True)
            self.thread.start()
        return self

    def stop(self):
        self.halt.set()

    def status(self):
        return dict(self.n, error=self.error, conns=len([1 for v in self.src.values() if v]))
