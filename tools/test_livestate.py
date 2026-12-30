"""Tests for tools/livestate.py: NovaLCT's own colour writes and read-backs, seen in its traffic, become the processor's
live state for the app (nothing is sent to the processor). Frames are made here; no network, no hardware.
    python -I -X utf8 tools/test_livestate.py   (exit 0 = all passed)
"""
import os
import struct
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import livestate   # noqa: E402
import livetap     # noqa: E402

fails = []


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


def frame(req, serial, dev, dst, port, op, addr, data=b'', ln=None, status=0):
    """A NovaLCT-protocol frame: request 55 AA (status byte 0), reply AA 55 (bytes 4 / 5 swapped)."""
    a, b = (0x55, 0xAA) if req else (0xAA, 0x55)
    four, five = (0xFE, dst) if req else (dst, 0xFE)
    h = bytes([a, b, 0 if req else status, serial, four, five, dev, port]) + struct.pack('<HBBIH', 0xFFFF if req and op == 1 else 0, op, 0, addr,
                                                                                         len(data) if ln is None else ln)
    if not (req and op == 0): h += data
    return h + struct.pack('<H', (0x5555 + sum(h[2:])) & 0xFFFF)


H = '10.20.30.15'
livestate.reset()
# NovaLCT sets brightness to 85 % (217 / 255) on every card of sender 0 port 2: a write of 0x02000001
livestate.feed(H, 'c1', 'tx', frame(True, 7, 1, 0, 2, 1, 0x02000001, bytes([217])), t=1000.0)
s = livestate.get(H, now=1002.0)
ok(s and s['brightness'] == round(217 / 255, 3) and s['how'] == 'set' and s['by'] == 'NovaLCT' and s['port'] == 2 and s['ago'] == 2.0,
   'a brightness write: the state says 85 %%, set by NovaLCT, port 2, 2 s ago (%s)' % s)
# colour temperature: R G B in one write of 0x02000002, split across two pieces of the stream
f = frame(True, 8, 1, 0, 2, 1, 0x02000002, bytes([254, 205, 116]))
livestate.feed(H, 'c1', 'tx', f[:9], t=1003.0); livestate.feed(H, 'c1', 'tx', f[9:], t=1003.0)
s = livestate.get(H, now=1003.0)
ok(s['rgb'] == [254, 205, 116] and s['brightness'] == round(217 / 255, 3), 'R G B written in two pieces: kept, brightness unchanged (%s)' % s['rgb'])
# NovaLCT reads the block back (its windows do): the reply's values are taken (how 'read'), matched by serial
livestate.feed(H, 'c1', 'tx', frame(True, 9, 1, 0, 0, 0, 0x02000000, ln=0x30), t=1010.0)
blk = bytes([22, 128, 255, 255, 255]) + bytes(0x30 - 5)
livestate.feed(H, 'c1', 'rx', frame(False, 9, 1, 0, 0, 0, 0x02000000, blk), t=1010.1)
s = livestate.get(H, now=1010.1)
ok(s['brightness'] == round(128 / 255, 3) and s['gamma'] == 2.2 and s['rgb'] == [255, 255, 255] and s['how'] == 'read',
   'a read-back of 0x02000000: brightness 50 %%, gamma 2.2, 6500 K, how "read" (%s)' % s)
# a reply with an error status (an H's "no card there", 20 bytes without its data) changes nothing and doesn't desync
livestate.feed(H, 'c1', 'tx', frame(True, 10, 1, 1, 0, 0, 0x02000000, ln=0x30), t=1011.0)
err = frame(False, 10, 1, 1, 0, 0, 0x02000000, b'', ln=0x30, status=1)
livestate.feed(H, 'c1', 'rx', err + frame(False, 11, 1, 0, 0, 0, 0x02000000, b''), t=1011.0)   # 11 was never asked
livestate.feed(H, 'c1', 'tx', frame(True, 12, 1, 0, 3, 1, 0x02000001, bytes([64])), t=1012.0)
s = livestate.get(H, now=1012.0)
ok(len(err) == 20 and s['brightness'] == round(64 / 255, 3) and s['how'] == 'set',
   'an error reply without data, an unasked reply: nothing taken from them, the next write still read (%s)' % s['brightness'])
# the sending card's registers and other cards' registers aren't colour
livestate.feed(H, 'c1', 'tx', frame(True, 13, 0, 0, 0, 1, 0x02000001, bytes([1])), t=1013.0)        # dev 0: the sender
livestate.feed(H, 'c1', 'tx', frame(True, 14, 1, 0, 0, 1, 0x02000051, bytes([1])), t=1013.0)       # calibration switch
ok(livestate.get(H, now=1013.0)['brightness'] == round(64 / 255, 3), 'sender writes and other registers leave the colour alone')
# gamma custom (FE / FF)
livestate.feed(H, 'c1', 'tx', frame(True, 15, 1, 0, 0, 1, 0x02000000, bytes([0xFE])), t=1014.0)
s = livestate.get(H, now=1014.0)
ok(s['gamma'] is None and s['gammaCustom'], 'gamma FE: a custom curve, no number')
# junk between frames, a second processor
livestate.feed('10.20.30.16', 'c2', 'tx', b'\x00\x01junk' + frame(True, 1, 1, 0, 0, 1, 0x02000001, bytes([255])), t=1015.0)
ok(livestate.get('10.20.30.16', now=1015.0)['brightness'] == 1.0 and set(livestate.snapshot(now=1015.0)) == {H, '10.20.30.16'},
   'bytes before a frame skipped; each processor its own state')
ok(livestate.get(H, now=1014.0 + livestate.KEEP_S + 1) is None, 'an old state is dropped after %d s' % livestate.KEEP_S)

# joined in the middle of a frame: 55 AA inside its data claims 60 000 bytes; the first good frame after it is taken at once
livestate.reset()
false = b'\x55\xAA\x00\x09\xFE\x00\x01\x00\xFF\xFF\x01\x00\x00\x00\x00\x02' + struct.pack('<H', 60000)
livestate.feed(H, 'c3', 'tx', false + bytes(200), t=2000.0)
for i in range(3): livestate.feed(H, 'c3', 'tx', frame(True, 20 + i, 1, 0, 0, 1, 0x02000001, bytes([100 + i])), t=2001.0 + i)
s = livestate.get(H, now=2003.0)
ok(s and s['raw'][1] == 102, 'a false header claiming 60 000 bytes: the next brightness write is taken at once (%s)' % (s and s['raw'][1]))
# a big real frame in many pieces is still taken whole, and the write after it too
big = frame(True, 30, 1, 0, 0, 1, 0x05000000, bytes(range(256)) * 160) + frame(True, 31, 1, 0, 0, 1, 0x02000001, bytes([77]))
for i in range(0, len(big), 1400): livestate.feed(H, 'c3', 'tx', big[i:i + 1400], t=2010.0)
ok(livestate.get(H, now=2010.0)['raw'][1] == 77, 'a 40 KB frame in 1 400-byte pieces, then a brightness write: read')

# tools/livetap.py: which files are finished. Two adapters recorded side by side (tcpdump writes one file each): the quiet
# one is still followed; only a later file of the same adapter, or a newer run, takes its place
def rec(t, payload, seq):
    tcp = struct.pack('!HHIIBBHHH', 50000, 5200, seq, 0, 5 << 4, 0x18, 65535, 0, 0) + payload
    ip = struct.pack('!BBHHHBBH4s4s', 0x45, 0, 20 + len(tcp), 0, 0, 64, 6, 0, bytes([10, 20, 30, 200]), bytes([10, 20, 30, 15])) + tcp
    return struct.pack('<IIII', t, 0, len(ip), len(ip)) + ip


HDR = struct.pack('<IHHiIII', 0xA1B2C3D4, 2, 4, 0, 0, 65535, 101)
with tempfile.TemporaryDirectory() as d:
    livestate.reset()
    run = os.path.join(d, 'run1'); os.makedirs(run)
    def put(name, data):
        with open(os.path.join(d, name), 'ab') as fh: fh.write(data)
    f1, f2 = (frame(True, i, 1, 0, 0, 1, 0x02000001, bytes([v])) for i, v in ((1, 50), (2, 60)))
    now = int(time.time())
    put('run1/nova_en0.pcap', HDR + rec(now, f1, 1)); put('run1/nova_en7.pcap', HDR)
    T = livetap.LiveTail(d); T.poll()
    for tl in T.tails.values(): tl.seen -= livetap.IDLE_S + 1
    T.poll()
    put('run1/nova_en0.pcap', rec(now + 1, f2, 1 + len(f1))); T.poll()
    s = livestate.get(H)
    ok(s and s['raw'][1] == 60 and len(T.tails) == 2, 'livetap: en0 quiet for 31 s beside en7 is still followed (%s)' % (s and s['raw'][1]))
    put('run1/nova_en0.pcap1', HDR); T.poll()
    for tl in T.tails.values(): tl.seen -= livetap.IDLE_S + 1
    T.poll()
    left = sorted(os.path.basename(p) for p in T.tails)
    ok(left == ['nova_en0.pcap1', 'nova_en7.pcap'], 'livetap: en0\'s next file took the place of its first (%s)' % left)
    os.makedirs(os.path.join(d, 'run2')); put('run2/nova_en0.pcap', HDR); T.poll()
    for tl in T.tails.values(): tl.seen -= livetap.IDLE_S + 1
    T.poll()
    ok([os.path.basename(os.path.dirname(p)) for p in T.tails] == ['run2'], 'livetap: a newer run takes the place of all of them')
    ok(livetap._chain(d, os.path.join(d, 'live3.pcap')) == livetap._chain(d, os.path.join(d, 'live12.pcap')) == (0, 'live'), 'livetap: the Windows live files are one chain')

print('\nAll passed' if not fails else '\n%d FAILED' % len(fails))
sys.exit(1 if fails else 0)
