"""NovaLCT colour on the Screen Settings tab, checked against NovaLCT's own captures (no hardware, no helper):
  - colour temperature: Open Nova's writes (app\\js\\drv-lct.js screenSet 'colortemp') = NovaLCT's frames in
    FakeProcessor\\captures\\color_h20x2_20260927_172218 (3200 K then 6500 K, screen on d0 P1-4), byte for byte
    (frame header, address, data; the serial number and so the checksum left out);
  - the read-back (novalink.color_read + drv-lct.js colorOf): register bytes -> brightness %, gamma, colour temperature
    (NovaLCT's table match), gamut (0x02000130 + the 0x12009000 record NovaLCT wrote for PAL / NTSC).
    python -I -X utf8 tools\\test_lct_color.py      (exit code 0 = all passed; needs node)
"""
import json
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import novalink   # noqa: E402

CAP = os.path.join(HERE, 'FakeProcessor', 'captures')
DRV = os.path.join(HERE, '..', 'app', 'js', 'drv-lct.js')
fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


def raw_frames(path):
    """Request frames of a capture as raw bytes (55 AA … checksum), in order."""
    raw = open(path, 'rb').read(); i = 0; out = []
    while i + 20 <= len(raw):
        if raw[i] != 0x55 or raw[i + 1] != 0xAA: i += 1; continue
        op, dev = raw[i + 10], raw[i + 6]; ln = raw[i + 16] | raw[i + 17] << 8
        total = 20 + ln if op else 20
        if op > 1 or dev > 4 or i + total > len(raw): i += 1; continue
        if (0x5555 + sum(raw[i + 2:i + total - 2])) & 0xFFFF != raw[i + total - 2] | raw[i + total - 1] << 8: i += 1; continue
        out.append(raw[i:i + total]); i += total
    return out


def frame(dev, dst, port, card, addr, data):
    """A write frame as novalink sends it (Link._frame), serial 0."""
    h = bytes([0x55, 0xAA, 0, 0, 0xFE, dst, dev, port]) + struct.pack('<HBBIH', card, 1, 0, addr, len(data)) + data
    return h + struct.pack('<H', novalink.sum16(h[2:], 0x5555))


def unserial(f):
    f = bytearray(f); f[3] = 0
    struct.pack_into('<H', f, len(f) - 2, novalink.sum16(bytes(f[2:-2]), 0x5555))
    return bytes(f)


def node(js):
    """Run js with drv-lct.js loaded (stubs for the app's globals); it prints JSON."""
    pre = ("var vm = require('vm'), fs = require('fs'); var out = [];"
           "var ctx = { console: console, P: { bitDepth: 8 }, hwPairs: function () { return []; }, cardsOfDevice: function () { return [0]; },"
           " localStorage: { getItem: function () { return null; } },"
           " DRV: { register: function () {}, post: function (f, p, b) { out.push({ path: p, body: b }); return Promise.resolve(ctx.REPLY || { ok: true }); },"
           "        unsupported: function (w) { return Promise.resolve({ ok: false, error: w }); } },"
           " drvResult: function (ok, x) { var r = { ok: !!ok }; for (var k in x || {}) r[k] = x[k]; return r; } };"
           "vm.createContext(ctx); vm.runInContext(fs.readFileSync(%s, 'utf8') + '\\n;this.DRV_LCT = DRV_LCT;', ctx);" % json.dumps(DRV))
    r = subprocess.run(['node', '-e', pre + js], capture_output=True, text=True, encoding='utf-8')
    if r.returncode: raise RuntimeError(r.stderr)
    return json.loads(r.stdout)


# ------------------------------------------------------------------ colour temperature = NovaLCT's frames
# The captures are private (tools/FakeProcessor/captures, not in the repository): without them the byte-for-byte compare is
# left out (SKIP) and the read-back below uses records made here with the same targets.
CT_CAP = os.path.join(CAP, 'color_h20x2_20260927_172218', 'frames_L0.bin')
groups = []
if os.path.isfile(CT_CAP):
    cap = raw_frames(CT_CAP)
    ct = [f for f in cap if f[10] == 1 and f[6] == 1 and struct.unpack_from('<I', f, 12)[0] in (0x02000002, 0x02000003, 0x02000004, 0x02000005)]
    groups = [ct[i:i + 16] for i in range(0, 32, 16)]   # the first two changes: 3200 K, 6500 K (later ones = Factory Setting sliders)
    ok(len(ct) >= 32 and [g[0][18] for g in groups] == [0xFE, 0xFF], 'capture: two colour-temperature changes of 16 frames (R FE = 3200 K, FF = 6500 K)')
else:
    print('SKIP colour temperature frames = NovaLCT\'s, byte for byte (capture color_h20x2 not here: private)')
for K, g in zip((3200, 6500), groups):
    plan = node("var d = { hw: { host: 'x', port: 5200, senders: [1] } };"
                "ctx.DRV_LCT.screenSet(d, 'colortemp', %d, [0, 1, 2, 3].map(function (p) { return { card: 0, port: p }; }))"
                ".then(function () { console.log(JSON.stringify(out[0].body.plan.ops)); });" % K)
    ours = [frame(o['dev'], o['dst'], o['port'], o['card'], o['addr'], bytes.fromhex(o['hex'])) for o in plan if o['op'] == 'w']
    theirs = [unserial(f) for f in g]
    ok(ours == theirs, '%d K: %d frames, every byte equal to NovaLCT\'s (order: R + VR per port, then G, then B)' % (K, len(ours)))
    if ours != theirs:
        for a, b in zip(ours, theirs):
            if a != b: print('   ours  ', a.hex(' ')); print('   NovaLCT', b.hex(' ')); break
tbl = node("console.log(JSON.stringify(ctx.DRV_LCT.CT));")
doc = {1700: (254, 90, 1), 2000: (254, 113, 8), 2500: (254, 145, 28), 3000: (254, 170, 55), 3500: (254, 190, 85), 4000: (254, 205, 116),
       4500: (254, 217, 147), 5000: (254, 227, 177), 5500: (254, 234, 206), 6000: (254, 239, 229), 6500: (255, 255, 255), 7000: (231, 225, 254),
       7500: (215, 212, 254), 8000: (202, 201, 254), 8500: (192, 193, 254), 9000: (183, 185, 254), 9500: (175, 178, 254), 9900: (170, 174, 254)}
ok(len(tbl) == 83 and all(tuple(tbl[(k - 1700) // 100]) == v for k, v in doc.items()), 'the 83-row table matches the rows in COLOR_BRIGHTNESS.md §4.1')


# ------------------------------------------------------------------ read-back
class Cards:
    """Receiving-card memory per (sender, port) (card 0 = what card 0 answers); a port in `dead` doesn't answer."""
    def __init__(self, mem, dead=(), src=None):
        self.mem, self.dead, self.src, self.reads = mem, set(dead), src, []

    def read(self, dev, dst, port, card, addr, length, r2=0, timeout=None):
        self.reads.append((dev, dst, port, addr, length))
        if dev == 0:
            if self.src is None: raise novalink.LinkError('no reply (timeout)')
            return bytes([self.src])
        if (dst, port) in self.dead: raise novalink.LinkError('no reply (timeout)')
        m = self.mem.get((dst, port), {})
        for base, data in m.items():
            if base <= addr and addr + length <= base + len(data): return bytes(data[addr - base:addr - base + length])
        return bytes(length)


def block(gamma, bright, r, g, b, grey=16):
    x = bytearray(0x30); x[0], x[1], x[2], x[3], x[4], x[5], x[0x25] = gamma, bright, r, g, b, r, grey
    return bytes(x)


rec = {}   # the 0x12009000 records NovaLCT wrote for PAL and NTSC (lct_h20x4 capture)
REC_CAP = os.path.join(CAP, 'lct_h20x4_20261006_214532', 'frames_L0.bin')
if os.path.isfile(REC_CAP):
    for f in raw_frames(REC_CAP):
        if f[10] == 1 and f[6] == 1 and struct.unpack_from('<I', f, 12)[0] == 0x12009000 and f[18 + 4] == 0:
            tx = struct.unpack_from('<H', f, 18 + 40)[0]
            rec.setdefault({6400: 'pal', 6700: 'ntsc'}.get(tx, tx), f[18:18 + 256])
    ok('pal' in rec and 'ntsc' in rec, 'capture: NovaLCT\'s colour-space records for PAL and NTSC found')
else:   # made here: 256 B with the target primaries (xy ·10000, u16 LE at [40..51], what colorOf reads), the rest 0
    print('SKIP colour-space records from NovaLCT\'s capture (lct_h20x4 not here: private); made-up records with the same targets used')
    for k, xy in (('pal', (6400, 3300, 3000, 6000, 1500, 600)), ('ntsc', (6700, 3300, 2100, 7100, 1400, 800))):
        r = bytearray(256); struct.pack_into('<6H', r, 40, *xy); rec[k] = bytes(r)

log = []
pal = {0x02000000: block(0x16, 0x8C, 254, 179, 66), 0x02000130: b'\x02', 0x12009000: rec['pal']}
link = Cards({(0, 0): pal, (0, 1): pal, (0, 3): pal}, dead=[(0, 1)], src=0x05)   # P2's cable is out: its backup is P4
targets = [{'dst': 0, 'port': 0}, {'dst': 0, 'port': 1}, {'dst': 0, 'port': 3, 'backupOf': [0, 1]}]
got = novalink.color_read(link, targets, log.append)
ok(len(got) == 2 and got[1]['via'] == [0, 3], 'a port whose card doesn\'t answer is read through its backup port')
ok(all(r[0] == 1 or r[3] == 0x03100109 for r in link.reads) and not any(r[3] in (0x02000001, 0x05000000) and r[0] == 1 and r[4] != 0x30 for r in link.reads),
   'reads only: 0x02000000 (0x30 B), 0x02000130, 0x12009000 (when 02), sender 0x03100109 once')
ok(sum(1 for r in link.reads if r[0] == 0) == 1, 'the sending card\'s gamma source depth is read once per sending card')

js = ("var e = %s; console.log(JSON.stringify(e.map(function (x) { return ctx.DRV_LCT.colorOf(x); })));")
cases = [dict(got[0])]
cases.append({'hex': block(0x16, 0x8C, 254, 179, 66).hex(), 'gamut': '02', 'record': rec['ntsc'].hex(), 'src': 5})
cases.append({'hex': block(0x1C, 0xFF, 255, 255, 255).hex(), 'gamut': 'ff', 'record': None, 'src': 0x5A})
cases.append({'hex': block(0xFE, 0x7B, 205, 195, 187).hex(), 'gamut': '00', 'record': None, 'src': 5})
v = node(js % json.dumps(cases))
ok(v[0]['v'] == {'brightness': 55, 'gamma': 2.2, 'colorTemp': 3200, 'gamut': 'rec709'}, 'read: 8C = 55 %%, 16 = gamma 2.2, FE B3 42 = 3200 K, colour space on with PAL = Rec.709 (%s)' % v[0]['v'])
ok(v[1]['v']['gamut'] == 'ntsc', 'read: colour space on with NTSC')
if os.path.isfile(REC_CAP):
    drv = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app', 'js', 'drv-lct.js'), encoding='utf-8').read()
    ok(rec['pal'].hex().upper() in drv and rec['ntsc'].hex().upper() in drv, 'gamut: the records Open Nova writes = NovaLCT\'s PAL and NTSC, byte for byte')
ok(v[2]['v']['gamut'] == 'original' and v[2]['v']['colorTemp'] == 6500 and v[2]['v']['brightness'] == 100 and v[2]['v']['gamma'] is None and '10-bit' in v[2]['n']['gamma'],
   'read: FF = colour space off (Original), FF FF FF = 6500 K, a 10-bit source leaves gamma unknown')
ok(v[3]['v']['gamma'] is None and 'custom' in v[3]['n']['gamma'] and v[3]['v']['colorTemp'] is None and v[3]['v']['brightness'] == 48,
   'read: 254 = custom gamma table, hand-set R/G/B = no temperature, 7B = 48 %')
rt = node("var r = []; for (var p = 0; p <= 100; p++) { var b = Math.max(0, Math.min(255, Math.round(p * 255 / 100))); r.push(ctx.DRV_LCT.colorOf({ hex: ('0' + b.toString(16)).slice(-2).replace(/^/, '1c') + '00'.repeat(46), gamut: 'ff', src: 5 }).v.brightness === p); } console.log(JSON.stringify(r.every(Boolean)));")
ok(rt is True, 'every brightness % written from here reads back as the same %')

# Gamma, custom gamma tables (a LUT) and the colour copies on cards with memory: the table's top is the card's own
class Wall:
    """Receiving cards that remember: cards[(dst, port)] = [memory of cabinet 1, 2, …]; card 0xFFFF = all; a backup port shows its primary's."""
    def __init__(self, cards, same=None, dead=()): self.c, self.same, self.dead, self.w, self.snd = cards, same or {}, set(dead), [], {}
    def _p(self, dst, port): return self.c[self.same.get((dst, port), (dst, port))]
    def read(self, dev, dst, port, card, addr, n, r2=0, timeout=None):
        if dev == 0: return self.snd.get((dst, addr), b'\x00' * n)
        if (dst, port) in self.dead or card >= len(self._p(dst, port)): raise novalink.LinkError('no reply (timeout)')
        m = self._p(dst, port)[card]; return bytes(m.get(addr + i, 0xFF) for i in range(n))
    def write(self, dev, dst, port, card, addr, data, r2=0, no_reply=False):
        self.w.append((dev, dst, port, card, addr, bytes(data)))
        if dev == 0: self.snd[(dst, addr)] = bytes(data); return
        if (dst, port) in self.dead: return
        for i, m in enumerate(self._p(dst, port)):
            if card in (0xFFFF, i): m.update((addr + k, v) for k, v in enumerate(data))


def panel(top, gamma=2.8, bright=25, chip=0x6B, grey=16, maxg=None, tables=None, func=None):
    m = {}
    def put(a, b): m.update((a + i, v) for i, v in enumerate(b))
    put(0x02000000, bytes([int(gamma * 10), bright, 255, 250, 240, 255])); put(0x0200000C, bytes([chip])); put(0x02000025, bytes([grey]))
    put(0x0200005D, struct.pack('<H', top if maxg is None else maxg)); put(0x05000000, tables if tables is not None else novalink.gamma_lut(gamma, top))
    put(0x12009000, bytes((i * 7) & 255 for i in range(256))); put(0x060003CA, b'\x02')
    if func: put(0x02000220, bytes.fromhex(func).ljust(64, b'\0'))
    return m


tabs = lambda m: struct.unpack('<768H', bytes(m[0x05000000 + i] for i in range(1536)))
quiet = lambda s: None
ramp = struct.pack('<768H', *([i * 257 for i in range(256)] + [i * 200 for i in range(256)] + [i * 128 for i in range(256)]))
P0 = [{'dst': 0, 'port': 0, 'type': 'a'}]
g28 = struct.unpack('<256H', novalink.gamma_lut(2.8, 32768)[:512])
ok(g28[:12] == (0, 0, 0, 0, 0, 1, 1, 1, 2, 3, 4, 5) and g28[-3:] == (32053, 32409, 32768), 'gamma 2.8 up to 32768 = the table NovaLCT wrote on the user\'s H2 wall')
W = Wall({(0, 0): [panel(32768), panel(32768)]})
novalink.set_gamma(W, P0, 2.2, quiet)
ok(max(tabs(W.c[(0, 0)][1])) == 32768 and W.c[(0, 0)][1][0x02000000] == 22, 'gamma on a wall whose tables end at 32768: the new ones end there too, on every cabinet (it was 65535)')
ok(not any(w[4] == 0x060003CA for w in W.w), '… and no low-gray write there, as NovaLCT')
W = Wall({(0, 0): [panel(65535, 1.9)]}); novalink.set_gamma(W, P0, 2.4, quiet)
ok(max(tabs(W.c[(0, 0)][0])) == 65535 and (0x060003CA, b'\x00') in [w[4:] for w in W.w], 'a wall that ends at 65535: up to 65535, then low-gray grade 0, as recorded')
W = Wall({(0, 0): [panel(65535, maxg=4096)]}); novalink.set_gamma(W, P0, 2.4, quiet)
ok(max(tabs(W.c[(0, 0)][0])) == 65535, 'MaxGammaValue alone isn\'t trusted (real files: 4096 with tables up to 65535): the table is')
for t, what in ((b'\0' * 1536, 'an empty table'), (struct.pack('<512H', *range(512)) + b'\0' * 512, 'a table with another layout')):
    W = Wall({(0, 0): [panel(32768, tables=t)]})
    try: novalink.set_gamma(W, P0, 2.4, quiet); ok(False, what + ' is refused')
    except novalink.LinkError as e: ok(not W.w, '%s: refused, nothing written (%s)' % (what, e))
try: novalink.set_gamma(W, P0, 0, quiet, 'AA'); ok(False, 'a short table is refused')
except novalink.LinkError: ok(True, 'a short table is refused')

# two panel types on one port + its backup port; copy, LUT, put back
mk = lambda: {(0, 0): [panel(32768), panel(65535, 2.4, 40, chip=0x21), panel(32768)], (0, 1): [panel(32768)]}
W = Wall(mk(), {(0, 2): (0, 0)}); W0 = mk(); W.snd[(0, 0x02000074)] = b'\x00'
T = [{'dst': 0, 'port': 0, 'type': 'a', 'cards': [0, 2]}, {'dst': 0, 'port': 0, 'type': 'b', 'cards': [1]}, {'dst': 0, 'port': 1, 'type': 'a', 'cards': None}, {'dst': 0, 'port': 2, 'backupOf': [0, 0]}]
groups, failed = novalink.color_copy(W, T, quiet)
ok(not W.w and not failed and [g['at'] for g in groups] == [[[0, 0, 'a'], [0, 1, 'a']], [[0, 0, 'b']]], 'copy: only reads; the same colours kept once with their places, each panel type its own')
ok(groups[0]['peak'] == 32768 and groups[1]['peak'] == 65535 and groups[0]['levels'] == '19fffaf0ff', 'copy: each type its own top, brightness and R / G / B')
wr = []
n, k, sk = novalink.set_gamma(W, T, 0, quiet, ramp.hex(), wr)
A, B, A2 = W.c[(0, 0)]
ok(k == 3 and not sk and max(tabs(A)[:256]) == 32768 and max(tabs(B)[:256]) == 65535 and tabs(A) == tabs(A2), 'a LUT: each panel type on a shared port is scaled to its own top')
ok(tabs(A)[511] == round(255 * 200 * 32768 / 65535) and A[0x02000000] == 0xFE and wr == [[0, 0, 'a'], [0, 0, 'b'], [0, 1, 'a']], 'a LUT: each colour its own curve, gamma byte FE, and which ports took it')
ok(any(w[2] == 2 and w[3] == 1 for w in W.w) and not any(w[2] in (0, 2) and w[3] == 0xFFFF for w in W.w), 'a mixed port is written per cabinet, on the backup port too')
low = struct.pack('<768H', *([i * 100 for i in range(256)] * 3))
# the Load LUT window's read: the same tops a Send scales to, whatever the panel type
W5 = Wall({(0, 0): [panel(32768), panel(65535, 2.4, 40, chip=0x21), panel(32768)], (0, 1): [panel(12345)], (0, 3): [panel(8192, grey=13)]}, dead=[(0, 4)])
T5 = T[:3] + [{'dst': 0, 'port': 3, 'type': 'c', 'cards': None}, {'dst': 0, 'port': 4, 'type': 'c', 'cards': None}]
tp = novalink.gamma_tops(W5, T5, quiet)
ok([(o['peak'], o['sure']) for o in tp] == [(32768, True), (65535, True), (12345, True), (0, False), (0, False)] and '13-bit' in tp[3]['why'] and 'answered' in tp[4]['why'] and not W5.w, 'where the tables end is read from the cards, each panel type its own, any value; nothing written')
novalink.set_gamma(W5, T5[:3], 0, quiet, low.hex())
tp = novalink.gamma_tops(W5, [dict(T5[0], peak=32768, kind=groups[0]['kind']), T5[2]], quiet)
ok((tp[0]['peak'], tp[0]['sure']) == (32768, True) and tp[1]['peak'] < 12345 and not tp[1]['sure'], '… with a custom table on: the copy says the real top; without a copy it is not sure')
W2 = Wall({(0, 0): [panel(32768)]}); novalink.set_gamma(W2, P0, 0, quiet, low.hex())
novalink.set_gamma(W2, [dict(P0[0], peak=32768, kind=groups[0]['kind'])], 2.8, quiet)
ok(max(tabs(W2.c[(0, 0)][0])) == 32768, 'gamma after a LUT that ends lower: the top comes from the copy')
W2 = Wall({(0, 0): [panel(32768)]}); novalink.set_gamma(W2, P0, 0, quiet, low.hex())
novalink.set_gamma(W2, [dict(P0[0], peak=65535, kind='21-16-65535')], 2.8, quiet)
ok(max(tabs(W2.c[(0, 0)][0])) < 32768, '… never from a copy of another kind of card')
W.write(1, 0, 0, 0xFFFF, 0x02000130, bytes.fromhex('02C81E0A0ADC0A050FE1')); W.write(1, 0, 0, 0xFFFF, 0x12009000, bytes(256)); W.write(1, 0, 0, 0xFFFF, 0x02000001, b'\x80'); W.write(1, 0, 1, 0xFFFF, 0x020001D5, b'\x55'); W.write(0, 0, 0, 0, 0x02000074, b'\x78')
use = [dict(T[0], use=0), dict(T[1], use=1), dict(T[2], use=0), T[3]]
part = novalink.color_restore(W, [use[1], T[3]], groups, quiet, ['gamma', 'gamut'])
ok(part[1] == 1 and not part[3] and tabs(B) == tabs(W0[(0, 0)][1]) and B[0x02000001] == 0x80 and A[0x02000000] == 0xFE, 'one panel type put back, gamma and gamut only: the other type and the brightness stay')
n, k, sk, bad = novalink.color_restore(W, use, groups, quiet)
diff = [(p, i, hex(a)) for p in W0 for i, m in enumerate(W0[p]) for a in list(m) + [0x02000130 + j for j in range(10)] + [0x020001D5] if W.c[p][i].get(a, 0xFF) != m.get(a, 0xFF)]
ok(k == 3 and not sk and not bad and not [x for x in diff if x[2] != '0x20001e3'] and W.snd[(0, 0x02000074)] == b'\x00', 'everything put back: every cabinet byte for byte as before (%s)' % diff[:4])
W3 = Wall({(0, 0): [panel(65535, chip=0x21)]})
try: novalink.color_restore(W3, [dict(P0[0], use=0)], groups, quiet); ok(False, 'a copy of another kind of panel is refused')
except novalink.LinkError as e: ok('different kind' in str(e) and not W3.w, 'a copy of another kind of panel is refused, nothing written')
W4 = Wall({(0, 0): [panel(32768)]}, {(0, 2): (0, 0)}, dead=[(0, 0)])
g4, f4 = novalink.color_copy(W4, [P0[0], T[3]], quiet); ok(g4 and g4[0]['peak'] == 32768 and not f4, 'the primary cable out: copied through the backup port')
W5 = Wall({(0, 0): [panel(32768)]}, dead=[(0, 0)]); g5, f5 = novalink.color_copy(W5, P0, quiet)
ok(not g5 and f5 == ['S1 P1: no receiving card answered'], 'no card answering: no copy, and it says so')

# Infinity panels (TBSilicon driver chips, function table byte 8 bit 4): their tables are at 0x33000000, so nothing goes to 0x05000000
H2F, TBS = 'ffff8efbef37b50302000000', 'ffff8efbef37b50312000000'   # the user's H2 wall (2026-12-18); the same with the TBSilicon bit
W6 = Wall({(0, 0): [panel(32768, func=H2F)], (0, 1): [panel(32768, func=TBS)]})
T6 = [{'dst': 0, 'port': 0, 'type': 'a'}, {'dst': 0, 'port': 1, 'type': 'b'}]
n, k, sk = novalink.set_gamma(W6, T6, 2.2, quiet)
ok(k == 1 and len(sk) == 1 and sk[0].startswith('S1 P2: Infinity') and not any(w[2] == 1 for w in W6.w) and W6.c[(0, 0)][0][0x02000000] == 22,
   'an Infinity (TBSilicon) panel is skipped and named, the user\'s H2 wall beside it takes the gamma')
try: novalink.set_gamma(W6, T6[1:], 0, quiet, ramp.hex()); ok(False, 'a LUT for Infinity panels only is refused')
except novalink.LinkError as e: ok('Infinity' in str(e) and not any(w[2] == 1 for w in W6.w), 'a LUT for Infinity panels only: refused, nothing written')
g6, f6 = novalink.color_copy(W6, T6, quiet)
a6 = [g for g in g6 if [0, 1, 'b'] in g['at']][0]
ok(a6['tables'] is None and a6['peak'] is None and a6['levels'] and [g for g in g6 if [0, 0, 'a'] in g['at']][0]['tables'], 'its copy keeps the brightness but doesn\'t claim the gamma tables; the other panel\'s does')
W7 = Wall({(0, 0): [panel(32768, func=TBS)]})
novalink.color_restore(W7, [dict(P0[0], use=0)], groups, quiet)
ok(not any(0x05000000 <= w[4] < 0x05000600 or w[4] == 0x02000000 for w in W7.w), 'an older copy that does hold tables isn\'t written there either')

print('\n%s (%d failed)' % ('ALL PASSED' if not fails else 'FAILED', len(fails)))
sys.exit(1 if fails else 0)
