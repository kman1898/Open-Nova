"""livestate.py - what NovaStar's own program (NovaLCT) is doing to a processor right now, read from its traffic.

While NovaLCT is connected to a processor, Open Nova sends that processor nothing (tools/netyield.py). The user still wants
feedback in the app (2026-12-18: "I would assume that we would have feedback in our app while LCT is running"). This reads
the NovaLCT-protocol frames that pass by and keeps, per processor, the last colour values NovaLCT wrote or read back.
Nothing is ever sent to the processor from here.

Sources (each calls feed() with the bytes of one direction of one TCP connection, in order):
  - the relay (vendortap TgSide): every byte, at once;
  - the network recorder's live tap (netcap): what Windows' / macOS's recorder hears.

Receiving-card registers (dev 1; docs/COLOR_BRIGHTNESS.md §1, novalink.color_read): 0x02000000 +0 gamma x10 (FE / FF =
custom), +1 brightness 0-255, +2..+4 R / G / B brightness (colour temperature). A write that covers any of them, or the
reply to a read that does, updates the state. Stdlib only.

    feed(host, conn, direction, data, t=None, source='NovaLCT')   direction 'tx' = program -> processor, 'rx' = back
    get(host) -> {brightness, rgb, gamma, raw [+0..+4 bytes or None], at, ago, how ('set' | 'read'), by, port, dst} or None
    snapshot() -> {host: state}
"""
import struct
import threading
import time

import wirelog

BASE = 0x02000000
FIELDS = {0: 'gamma', 1: 'brightness', 2: 'r', 3: 'g', 4: 'b'}
KEEP_S = 600.0          # a state this old is dropped (the program has long gone)
_lock = threading.Lock()
_state = {}             # host -> state
_feed_lock = threading.RLock()   # feed() runs on the relay's threads and the live tap's (one connection at a time)
_conns = {}             # (host, conn) -> {'tx': bytes, 'rx': bytes, 'asked': {serial: (addr, len, dev, dst, port)}}


def _apply(host, off0, data, how, by, t, dst, port):
    """data starts at register BASE + off0 (dev 1): keep the colour fields it covers."""
    got = {}
    for off, name in FIELDS.items():
        i = off - off0
        if 0 <= i < len(data): got[name] = data[i]
    if not got: return False
    with _lock:
        s = _state.setdefault(host, {'brightness': None, 'rgb': [None, None, None], 'gamma': None, 'raw': [None] * 5})
        for off, v in ((o, got[n]) for o, n in FIELDS.items() if n in got): s['raw'][off] = v   # +0..+4 as on the card
        if 'brightness' in got: s['brightness'] = round(got['brightness'] / 255.0, 3)
        for k, j in (('r', 0), ('g', 1), ('b', 2)):
            if k in got: s['rgb'][j] = got[k]
        if 'gamma' in got: s['gamma'] = None if got['gamma'] in (0xFE, 0xFF) else round(got['gamma'] / 10.0, 1)
        if 'gamma' in got: s['gammaCustom'] = got['gamma'] in (0xFE, 0xFF)
        s.update(at=t, how=how, by=by, dst=dst, port=port)
    return True


def _frame(host, key, f, t, by):
    d = wirelog.decode(f)
    if not d: return
    d, data = d
    addr = int(d['addr'], 16)
    c = _conns[key]
    if d['kind'] == 'req':
        if f[6] != 1: return                                   # only the receiving cards' colour registers
        if d['op'] == 'write' and BASE <= addr <= BASE + 4 and data:
            _apply(host, addr - BASE, data, 'set', by, t, d['dst'], d['port'])
        elif d['op'] == 'read' and addr <= BASE + 4 and addr + d['len'] > BASE and addr >= BASE - 0x100:
            c['asked'][d['serial']] = (addr, d['dst'], d['port'])
            if len(c['asked']) > 256: c['asked'].pop(next(iter(c['asked'])))
    else:
        a = c['asked'].pop(d['serial'], None)
        if a and d.get('status') == 0 and data and not d.get('badsum'):
            _apply(host, a[0] - BASE, data, 'read', by, t, a[1], a[2])


def feed(host, conn, direction, data, t=None, source='NovaLCT'):
    """The next bytes of one direction of one connection to processor `host` (conn: any key for the connection)."""
    with _feed_lock: _feed(host, conn, direction, data, t, source)


def _feed(host, conn, direction, data, t, source):
    t = t or time.time()
    key = (host, conn)
    if key not in _conns:
        _conns[key] = {'tx': b'', 'rx': b'', 'asked': {}}
        if len(_conns) > 64: _conns.pop(next(iter(_conns)))
    c = _conns[key]
    b = c[direction] + data
    while True:
        i = min([x for x in (b.find(b'\x55\xAA'), b.find(b'\xAA\x55')) if x >= 0], default=-1)
        if i < 0: b = b[-1:]; break
        b = b[i:]
        # A 55 AA / AA 55 inside other bytes (the live tap starts in the middle of a connection; a gap) isn't a frame: the
        # same plausibility test as wirelog.from_capture, then the checksum once it is all here.
        if len(b) >= 20 and (wirelog.frame_data_len(b[:20]) > 65000 or b[0] == 0x55 and b[4] not in (0xFE, 0x00)): b = b[1:]; continue
        L = wirelog.frame_len(b)
        if L is None:
            j = wirelog.good_after(b)
            if j > 0: b = b[j:]; continue                         # a good frame inside what this one claims: it was no header
            if len(b) > 70000: b = b[2:]; continue                # not a frame after all
            break
        if L > 70000: b = b[2:]; continue
        if struct.unpack_from('<H', b, L - 2)[0] != (0x5555 + sum(b[2:L - 2])) & 0xFFFF: b = b[1:]; continue
        f, b = b[:L], b[L:]
        try: _frame(host, key, f, t, source)
        except Exception: pass  # noqa: BLE001,S110 - one odd frame never stops the feed
    c[direction] = b


def close(host, conn):
    with _feed_lock: _conns.pop((host, conn), None)


def get(host, now=None):
    now = now or time.time()
    with _lock:
        s = _state.get(host)
        if not s: return None
        if now - s.get('at', 0) > KEEP_S: _state.pop(host, None); return None
        return dict(s, rgb=list(s['rgb']), raw=list(s['raw']), ago=round(now - s['at'], 1))


def snapshot(now=None):
    with _lock: hosts = list(_state)
    return {h: s for h in hosts for s in [get(h, now)] if s}


def reset():
    with _lock: _state.clear()
    with _feed_lock: _conns.clear()
