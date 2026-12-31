"""test_h5report.py - what the H5 session of 2026-12-29 showed, helper side: every cabinet answered its power-supply
status 00 00 and all 402 were shown with both supplies failed (a card that answers is powered: "not monitored"); a reply
full of stale bytes gave cabinets of 0 x 0 pixels ("sizes changed"); the read-only sending-card read (Tools ▸ Read Sending
Cards) reads every area, goes on past one that doesn't answer, keeps a file and writes nothing. (The late-answer fix of
the same day is in test_h9report.py.) Stdlib only, stand-ins only (no hardware)."""
import json
import os
import socket
import struct
import sys
import tempfile
import threading

DIAG = tempfile.mkdtemp(prefix='opennova_diag_test_')
os.environ['OPENNOVA_DIAG'] = DIAG
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import novalink    # noqa: E402
import wirelog     # noqa: E402

fails = 0


def ok(cond, text, *more):
    global fails
    print(('PASS ' if cond else 'FAIL ') + text + ('' if cond or not more else '  %r' % (more,)))
    if not cond: fails += 1


def tg_server(answer, seen):
    """A stand-in TG processor: answer(dst, dev, port, card, addr, n) -> (status, data) or None (silent); seen gets
    every request as (op, dst, dev, port, card, addr, n)."""
    s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(4)
    def run():
        while True:
            try: c, _ = s.accept()
            except OSError: return
            buf = b''
            while True:
                try: d = c.recv(65536)
                except OSError: break
                if not d: break
                buf += d
                while len(buf) >= 20:
                    n = struct.unpack_from('<H', buf, 16)[0]; op = buf[10]; ln = 20 + (n if op == 1 else 0)
                    if len(buf) < ln: break
                    req, buf = buf[:ln], buf[ln:]
                    dst, dev, port = req[5], req[6], req[7]
                    card, addr = struct.unpack_from('<H', req, 8)[0], struct.unpack_from('<I', req, 12)[0]
                    seen.append((op, dst, dev, port, card, addr, n))
                    got = answer(dst, dev, port, card, addr, n) if op == 0 else (0, b'')
                    if got is None: continue
                    st, data = got
                    h = bytearray(req[:18]); h[0], h[1], h[2] = 0xAA, 0x55, st
                    struct.pack_into('<H', h, 16, len(data)); b = bytes(h) + data
                    c.sendall(b + struct.pack('<H', (0x5555 + sum(b[2:])) & 0xFFFF))
            c.close()
    threading.Thread(target=run, daemon=True).start()
    return s


# ------------------------------------------------------------------ power supplies
ok(novalink.psu_state(bytes(8)) is None, 'power supplies 00 00 on a card that answers: not monitored (None), not "both failed"')
ok(novalink.psu_state(bytes([1, 1, 0, 0, 0, 0, 0, 0])) == [1, 1], 'power supplies 01 01: both ok')
ok(novalink.psu_state(bytes([1, 0, 0, 0, 0, 0, 0, 0])) == [1, 0], 'power supplies 01 00: supply 2 failed (the other one reads ok)')
ok(novalink.psu_state(bytes([0, 1] + [0] * 6)) == [0, 1], 'power supplies 00 01: supply 1 failed')
ok(novalink.psu_state(bytes([0xFF, 1] + [0] * 6)) == [None, 1], 'power supplies FF 01: supply 1 unknown, 2 ok')
ok(novalink.psu_state(bytes([0xFF, 0xFF] + [0] * 6)) is None and novalink.psu_state(b'\x01') is None and novalink.psu_state(None) is None,
   'no supply reads ok / short / nothing read: None')

# ------------------------------------------------------------------ a reply of stale bytes (0 x 0) isn't a cabinet size
state = {'zero': 0}
def chains(dst, dev, port, card, addr, n):
    if dev == 0 and addr == 0x02000000: b = bytearray(n); b[31] = 0b0011; return 0, bytes(b)   # ports 1 and 2 linked
    if dev == 0: return 0, bytes(n)
    if dev == 1 and addr == 0x02000000 and port in (0, 1):
        if card < 6:
            b = bytearray(32)
            if port == 1 and card == 3 and state['zero'] < (1 if not state.get('twice') else 2):
                state['zero'] += 1; b[0] = 0xB1; b[1] = 0x57; return 0, bytes(b)            # the H5's stale-bytes reply
            b[0x17] = 84; b[0x19] = 168; return 0, bytes(b)
        return 1, b''
    if dev == 1: return 1, b''
    return 2, b''
seen = []
srv = tg_server(chains, seen); h, pt = srv.getsockname()
lk = novalink.TcpLink(h, pt, 2.0)
out = novalink.detect(lk, [{'dst': 0, 'ports': 4}], lambda *a: None)
got = {p: [(c['w'], c['h']) for c in ch] for p, ch in out[0]['ports'].items()}
ok(got == {0: [(84, 168)] * 6, 1: [(84, 168)] * 6}, 'one reply of stale bytes (0 x 0): asked again, the chain stays whole with real sizes', got)
state.update(zero=0, twice=True); logs = []
out = novalink.detect(lk, [{'dst': 0, 'ports': 4}], logs.append)
ok(len(out[0]['ports'][1]) == 3 and any('0 x 0 twice' in l for l in logs), 'a card that reads 0 x 0 twice ends the chain there, and the log says so', out[0]['ports'][1], logs)
known = {'0:0': [{'w': 84, 'h': 168, 'name': '', 'via': 'primary'}] * 6}
rt = novalink.ReplyTimer(0.5)
state.update(zero=0, twice=False)
def zero_last(dst, dev, port, card, addr, n):
    if dev == 1 and addr == 0x02000000 and port == 0 and card == 5: b = bytearray(32); b[0] = 0x6B; b[1] = 0x57; return 0, bytes(b)
    return chains(dst, dev, port, card, addr, n)
srv2 = tg_server(zero_last, []); h2, pt2 = srv2.getsockname(); lk2 = novalink.TcpLink(h2, pt2, 2.0)
ok(novalink.port_unchanged(rt, lk2, 0, 0, known['0:0'], False) is False, 'live re-check: a 0 x 0 reading is no proof the port is unchanged (walked again)')
lk2.close(); srv2.close()

# ------------------------------------------------------------------ 2026-12-30: a split feed numbered from the backup end
# P12's primary reached cabinets 1-10; after "arrange addresses" cabinets 11-14 answered on backup port 28 as cards 0-3
# (cabinet 14 = card 0 there). P4's tail kept its numbers (cards 6-23 on port 20). Port pair 0<->2, 1<->3 here.
def split(dst, dev, port, card, addr, n):
    if dev == 0 and addr == 0x02000000:   # every port linked; the pair bytes as an H5 gives them
        b = bytearray(n); b[31] = 0x0F; return 0, bytes(b)
    if dev == 0: return 0, bytes(n)
    size = bytearray(32); size[0x17] = 84; size[0x19] = 168
    stat = bytes([0x80, 0x48, 0x00, 0xAA])   # 36 °C, 4.2 V
    ans = lambda: (0, bytes(size) if addr == 0x02000000 else stat if addr == 0x0A000000 else bytes(n))
    if port == 0 and card < 10: return ans()                    # P1 primary: cabinets 1-10
    if port == 2 and card < 4: return ans()                     # its backup: cabinets 14..11 as 0..3
    if port == 1 and card < 6: return ans()                     # P2 primary: 1-6
    if port == 3 and 6 <= card < 24: return ans()               # its backup: 7-24 with their own numbers
    return 1, b''
seen5 = []; logs = []
srv5 = tg_server(split, seen5); h5, pt5 = srv5.getsockname(); lk5 = novalink.TcpLink(h5, pt5, 2.0)
pairs = [{'ps': 0, 'pp': 0, 'bs': 0, 'bp': 2}, {'ps': 0, 'pp': 1, 'bs': 0, 'bp': 3}]
steps = []
whole = novalink.detect(lk5, [{'dst': 0, 'ports': 4}], logs.append, 0.3, pairs=pairs)
ok(len(whole[0]['ports'][0]) == 10, 'detect: without the project’s count it never looks from the backup end (a whole ring could be counted twice)')
out = novalink.detect(lk5, [{'dst': 0, 'ports': 4}], logs.append, 0.3, pairs=pairs, prog=lambda w, d, t: steps.append((w, d, t)), expect={'0:0': 14, '0:1': 24})
p0, p1 = out[0]['ports'].get(0, []), out[0]['ports'].get(1, [])
ok(len(p0) == 14 and [c['via'] for c in p0] == ['primary'] * 10 + ['backup'] * 4 and [c.get('bi') for c in p0[10:]] == [3, 2, 1, 0],
   'detect: a tail numbered from the backup end joins the chain in cable order (cabinet 11 = card 3 there … 14 = card 0)', [(c['via'], c.get('bi')) for c in p0])
ok(len(p1) == 24 and [c['via'] for c in p1].count('backup') == 18 and not any('bi' in c for c in p1),
   'detect: a tail that kept its numbers still reads at the same index', len(p1))
ok(2 not in out[0]['ports'] and 3 not in out[0]['ports'], 'detect: the backup ports are not listed as ports of their own')
ok(steps and steps[-1] == ('Finding cabinets', 4, 4) and all(w == 'Finding cabinets' for w, _, _ in steps), 'detect reports its progress, ending at all ports done', steps[-3:])
steps = []
hh = novalink.health(lk5, [{'dst': 0, 'ports': 4}], pairs, {'0:0': p0, '0:1': p1}, logs.append, 0.3, prog=lambda w, d, t: steps.append((w, d, t)))
c0 = [c for c in hh['cabinets'] if c['port'] == 0]
ok([c['side'] for c in c0] == ['primary'] * 10 + ['backup'] * 4 and not any(c['dark'] for c in c0) and [c.get('backupIndex') for c in c0[10:]] == [3, 2, 1, 0],
   'health: the renumbered tail is read through the backup port (fed from backup, not dark)', [(c['side'], c.get('backupIndex')) for c in c0])
ok(any('data break before cabinet 11' in e['text'] for e in hh['events']) and any('data break before cabinet 7' in e['text'] for e in hh['events']),
   'health: both splits named at the right cabinet', [e['text'] for e in hh['events']])
nb = {k: dict(c) for k, c in enumerate(p0)}
for k in nb: nb[k].pop('bi', None)
hh2 = novalink.health(lk5, [{'dst': 0, 'ports': 4}], pairs, {'0:0': list(nb.values())}, logs.append, 0.3)
ok(all(not c['dark'] for c in hh2['cabinets']), 'health: without detection’s hint it finds the numbering from the end by itself')
ok(steps and steps[0] == ('Reading cabinets', 0, 38) and steps[-1] == ('Reading cabinets', 38, 38), 'health reports cabinets done of all', steps[:1] + steps[-1:])
ok(not [q for q in seen5 if q[0] == 1 and q[5] != 0x01000000], 'only reads (and LCT’s arrange-addresses broadcast)')
one = novalink.read_cabinet(lk5, 0, 0, 12, 14, [0, 2], logs.append, 0.3)
ok(one['side'] == 'backup' and one.get('backupIndex') == 1 and one['temp'] == 36.0 and abs(one['voltage'] - 4.2) < 1e-9 and not one['dark'],
   'Read now: one cabinet past the break, through the backup port numbered from its end (cabinet 13 = card 1 there)', one)
one = novalink.read_cabinet(lk5, 0, 0, 3, 14, [0, 2], logs.append, 0.3)
ok(one['side'] == 'primary' and 'backupIndex' not in one, 'Read now: a cabinet on the primary side reads there')
one = novalink.read_cabinet(lk5, 0, 1, 30, 24, [0, 3], logs.append, 0.3)
ok(one['dark'] and one['side'] == 'none', 'Read now: a cabinet nobody answers for is dark, not an error')
ok('/api/hw/read-cabinet' in alpha.READ if 'alpha' in dir() else __import__('alpha').READ.__contains__('/api/hw/read-cabinet'), 'Read now passes the read-only gate (it only reads)')
# ------------------------------------------------------------------ 2026-12-30 later: split chains blank while on backup
# P6 showed 29 of 42 cabinets: a check made while the H5 was added again (no backup pairs in the project yet) cut it at the
# break, and the quick check kept it so; a dropped read at the switch to the backup port did the same now and then.
cut = [dict(c, via='primary') for c in p1[:6]]
del seen5[:]
rw = novalink.detect(lk5, [{'dst': 0, 'ports': 4}], logs.append, 0.3, pairs=pairs, known={'0:0': p0, '0:1': cut}, expect={'0:0': 14, '0:1': 24}, key='cut-test')
ok(len(rw[0]["ports"][1]) == 24, 'live detect: a paired port cut short of the layout (a check without the pairs) is walked again and gets its backup-fed cabinets back', len(rw[0]["ports"][1]))
drop = {'n': 0, 'silent': False}
def flaky(dst, dev, port, card, addr, n):
    if dev == 1 and port == 3:
        if drop['silent']: return None                                  # the backup side stops answering at all
        if addr == 0x02000000 and card == 6 and drop['n'] == 0: drop['n'] = 1; return None     # the first read at the switch is dropped
    return split(dst, dev, port, card, addr, n)
seen7 = []
srv7 = tg_server(flaky, seen7); h7, pt7 = srv7.getsockname(); lk7 = novalink.TcpLink(h7, pt7, 2.0)
fl = novalink.detect(lk7, [{'dst': 0, 'ports': 4}], logs.append, 0.3, pairs=pairs, expect={'0:0': 14, '0:1': 24})
ok(drop['n'] == 1 and len(fl[0]['ports'][1]) == 24, 'detect: one dropped read at the switch to the backup port is asked again (the chain isn’t cut at its break)', len(fl[0]['ports'][1]))
drop['silent'] = True; logs7 = []
k1 = novalink.detect(lk7, [{'dst': 0, 'ports': 4}], logs7.append, 0.3, pairs=pairs, known={'0:0': fl[0]['ports'][0], '0:1': fl[0]['ports'][1]}, expect={'0:0': 14, '0:1': 24}, key='kept-test')
c1 = k1[0]['ports'][1]
ok(len(c1) == 24 and sum(1 for c in c1 if c.get('kept')) == 18 and any('kept from the last check' in m for m in logs7),
   'live detect: backup-fed cabinets it lost this time are kept from the last check (health still asks them)', (len(c1), sum(1 for c in c1 if c.get('kept'))))
k2 = novalink.detect(lk7, [{'dst': 0, 'ports': 4}], logs7.append, 0.3, pairs=pairs, known={'0:0': fl[0]['ports'][0], '0:1': c1}, expect={'0:0': 14, '0:1': 24}, key='kept-test')
ok(len(k2[0]['ports'][1]) == 6, '… once only: lost twice in a row, they are gone from the chain', len(k2[0]['ports'][1]))
hk = novalink.health(lk7, [{'dst': 0, 'ports': 4}], pairs, {'0:1': c1}, logs7.append, 0.3)
ok(sum(1 for c in hk['cabinets'] if c['dark']) == 18, 'health: kept cabinets that really stopped answering show dark (not left blank)', [(c['side'], c['dark']) for c in hk['cabinets']][:10], len(hk['cabinets']))
lk7.close(); srv7.close()
# ------------------------------------------------------------------ efficiency (review of 2026-12-30)
def ring(dst, dev, port, card, addr, n):   # a whole ring: port 0 has 8 cabinets, its backup port 2 the same far end
    if dev == 0 and addr == 0x02000000: b = bytearray(n); b[31] = 0x0F; return 0, bytes(b)
    if dev == 0: return 0, bytes(n)
    if port == 0 and card < 8:
        if addr == 0x02000000: b = bytearray(32); b[0x17] = 84; b[0x19] = 168; return 0, bytes(b)
        if addr == 0x02000220: t = bytearray(64); t[2] = 0x06; return 0, bytes(t)      # bit errors + two supplies
        if addr == 0x0200014A: return 0, bytes([5, 0, 0])
        if addr == 0x14000420: return 0, bytes(8)                                     # supplies not monitored
        return 0, bytes(n)
    return 1, b''
seen6 = []
srv6 = tg_server(ring, seen6); h6, pt6 = srv6.getsockname(); lk6 = novalink.TcpLink(h6, pt6, 2.0)
rp = [{'ps': 0, 'pp': 0, 'bs': 0, 'bp': 2}]
first = novalink.detect(lk6, [{'dst': 0, 'ports': 4}], logs.append, 0.3, pairs=rp)
del seen6[:]
again = novalink.detect(lk6, [{'dst': 0, 'ports': 4}], logs.append, 0.3, pairs=rp, known={'0:0': first[0]['ports'][0]}, key='ring-test')
cab_reads = [q for q in seen6 if q[2] == 1 and q[3] in (0, 2)]   # ports 1 / 3 are linked and empty: walked once, as any new port
ok(len(again[0]['ports'][0]) == 8 and len(cab_reads) == 2, 'live detect: a paired port with a whole chain takes the quick check (last card + end probe), not a re-walk', len(cab_reads))
broken = [dict(c) for c in first[0]['ports'][0]]; broken[-1]['via'] = 'backup'
del seen6[:]
novalink.detect(lk6, [{'dst': 0, 'ports': 4}], logs.append, 0.3, pairs=rp, known={'0:0': broken}, key='ring-test2')
ok(len([q for q in seen6 if q[2] == 1 and q[3] == 0]) >= 8, 'live detect: a port whose last chain was split is walked again in full')
known6 = {'0:0': first[0]['ports'][0]}
del seen6[:]
novalink.health(lk6, [{'dst': 0, 'ports': 4}], rp, known6, logs.append, 0.3, extras=True)
n1 = (len([q for q in seen6 if q[5] == 0x02000220]), len([q for q in seen6 if q[5] == 0x14000420]))
del seen6[:]
novalink.health(lk6, [{'dst': 0, 'ports': 4}], rp, known6, logs.append, 0.3, extras=True)
n2 = (len([q for q in seen6 if q[5] == 0x02000220]), len([q for q in seen6 if q[5] == 0x14000420]), len([q for q in seen6 if q[5] == 0x0200014A]))
ok(n1 == (1, 8) and n2 == (0, 0, 8), 'extras: the capability table and "supplies not monitored" are kept between passes; bit errors are read every time', (n1, n2))
lk6.late = True
budgets = []
keep_rot = dict(novalink.ROTATE)
del seen6[:]
novalink.detect(lk6, [{'dst': 0, 'ports': 4}], logs.append, 0.3, pairs=rp, known={'0:0': first[0]['ports'][0], '0:1': [], '0:3': []}, key='late-test')
ok(novalink.ROTATE.get('late-test') == 3 and novalink._answers_late(lk6), 'live detect on a processor that answers late: end probes on 3 ports per check, not all', novalink.ROTATE.get('late-test'))
lk6.close(); srv6.close()
pg = novalink.progress_fn('10.20.30.40:5200'); pg('Reading cabinets', 5, 402)
snap = novalink.progress_snapshot()
ok(snap.get('10.20.30.40:5200', {}).get('done') == 5 and snap['10.20.30.40:5200']['total'] == 402, 'the progress of a read is kept per link while it runs')
pg.end(); ok('10.20.30.40:5200' not in novalink.progress_snapshot(), '… and gone when it ends')
lk5.close(); srv5.close()

# ------------------------------------------------------------------ Read Sending Cards (read-only)
del seen[:]
def senders(dst, dev, port, card, addr, n):
    if dev != 0 or dst > 1: return None
    if dst == 1 and 0x03200000 <= addr < 0x03204000: return None      # one area silent on the second card
    return 0, bytes((addr + k) & 0xFF for k in range(n))
srv3 = tg_server(senders, seen); h3, pt3 = srv3.getsockname(); lk3 = novalink.TcpLink(h3, pt3, 0.3); logs = []
r = novalink.read_senders(lk3, 2, logs.append, 'H5 test')
areas = dict(novalink.SENDER_AREAS)
c0, c1 = r['cards'][0]['areas'], r['cards'][1]['areas']
ok(len(r['cards']) == 2 and all(c0['0x%08X' % a] is not None and len(c0['0x%08X' % a]) == 2 * n for a, n in areas.items()),
   'every area of the first sending card read whole', {k: (len(v) // 2 if v else v) for k, v in c0.items()})
ok(bytes.fromhex(c0['0x03000000'])[:4] == bytes([0, 1, 2, 3]) and bytes.fromhex(c0['0x03000000'])[0x1000:0x1002] == bytes([0, 1]),
   'the bytes are the card’s, in order (256-byte reads at rising addresses)')
ok(c1['0x03200000'] is None and c1['0x03000000'] is not None and any('without an answer' in l for l in logs),
   'an area that doesn’t answer is None and the read goes on (the log says so)', logs)
ok(not [q for q in seen if q[0] == 1], 'Read Sending Cards writes nothing', [q for q in seen if q[0] == 1][:3])
ok(all(q[2] == 0 for q in seen), 'only sending cards are asked (dev 0)')
f = os.path.join(DIAG, __import__('time').strftime('%Y-%m-%d'), 'senders', r['file'])
ok(r['file'].endswith('_H5_test.json') and os.path.isfile(f) and json.load(open(f, encoding='utf-8'))['format'] == 'open-nova-senders',
   'kept as a file beside the day’s recordings (diagnostics/<day>/senders/)', r['file'])
import alpha   # noqa: E402
ok('/api/hw/read-senders' in alpha.READ, 'the read-only gate lets it through without the unlock (it only reads)')
lk3.close(); srv3.close(); lk.close(); srv.close()

print('All passed' if not fails else '%d FAILED' % fails)
sys.exit(1 if fails else 0)
