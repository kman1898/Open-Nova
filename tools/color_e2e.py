"""color_e2e.py - the real app page, the real helper and a stand-in NovaLCT processor on 127.0.0.1 whose cards remember what is
written: brightness, gamma and a LUT on two screens (and the layout and port backup: app-hwcopy.js) with two panel types on one port; the copy made before; Remove and Put back,
compared byte for byte with the start (app/js/app-colorcopy.js, novalink.color_copy / color_restore). Run by browser_tests.py
(needs Playwright); --shots DIR keeps pictures. Exit 0 = all passed."""
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading

NOVA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(NOVA, 'tools'))
import browser_tests as B
import novalink
from playwright.sync_api import sync_playwright
tmp = tempfile.mkdtemp(prefix='on_cc_')
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else tmp
try: sys.stdout.reconfigure(errors='replace')
except AttributeError: pass
WRITES = []
MODEL = 0x1103   # MCTRL4K


def panel(top, gamma, bright, chip):
    m = {}
    def put(a, b): m.update((a + i, v) for i, v in enumerate(b))
    put(0x02000000, bytes([int(gamma * 10), bright, 255, 255, 255, 255])); put(0x0200000C, bytes([chip])); put(0x02000025, bytes([16]))
    put(0x0200005D, struct.pack('<H', top)); put(0x05000000, novalink.gamma_lut(gamma, top)); put(0x02000130, b'\xff' * 10)
    put(0x12009000, bytes((i * 7) & 255 for i in range(256))); put(0x060003CA, b'\x02'); put(0x020001D5, b'\x00')
    return m


A = lambda: panel(32768, 2.8, 25, 0x6B)
C = lambda: panel(65535, 2.4, 128, 0x21)
CARDS = {(0, 0): [A(), A(), C(), C()], (0, 1): [A(), A(), A(), A()]}
SND = {}
BEFORE = {k: [dict(m) for m in v] for k, v in CARDS.items()}


def serve(cn):
    buf = b''
    while True:
        try: d = cn.recv(65536)
        except OSError: return
        if not d: return
        buf += d
        while len(buf) >= 20:
            op, ln = buf[10], struct.unpack_from('<H', buf, 16)[0]
            L = 20 + (ln if op == 1 else 0)
            if len(buf) < L: break
            f, buf = buf[:L], buf[L:]
            dst, dev, port = f[5], f[6], f[7]; card, = struct.unpack_from('<H', f, 8); addr, = struct.unpack_from('<I', f, 12); data = f[18:18 + ln] if op == 1 else b''
            st, out = 0, b''
            cards = CARDS.get((dst, port), [])
            if op == 1:
                if ln > 1 or addr != 0x02000011: WRITES.append((dev, dst, port, card, addr, data))
                if dev == 0: SND.update(((0 if dst == 255 else dst, addr + i), v) for i, v in enumerate(data))
                else:
                    for i, m in enumerate(cards):
                        if card in (0xFFFF, i): m.update((addr + k, v) for k, v in enumerate(data))
            elif dev == 0: out = bytes(SND.get((dst, addr + i), 0) for i in range(ln))
            elif card < len(cards): out = bytes(cards[card].get(addr + i, 0xFF) for i in range(ln))
            else: continue
            h = b'\xAA\x55' + bytes([st, f[3], f[5], 0xFE, dev, port]) + f[8:12] + f[12:16] + struct.pack('<H', len(out) if op == 0 else 0) + out
            cn.sendall(h + struct.pack('<H', (sum(h[2:]) + 0x5555) & 0xFFFF))


ls = socket.socket(); ls.bind(('127.0.0.1', 0)); ls.listen(8); FP = ls.getsockname()[1]
def acc():
    while True:
        cn, _ = ls.accept(); threading.Thread(target=serve, args=(cn,), daemon=True).start()
threading.Thread(target=acc, daemon=True).start()

env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', OPENNOVA_DIAG=tmp + '/diag', OPENNOVA_HELPER_LOGS=tmp + '/h', OPENNOVA_ALPHA_SETTINGS=tmp + '/a.json', OPENNOVA_REPORT_DIR=tmp + '/r', OPENNOVA_LIBRARY=tmp + '/l', OPENNOVA_CONFIG_DIR=tmp + '/c')
port, hp = B.free_port(), B.free_port()
hs = subprocess.Popen([sys.executable, NOVA + '/tools/novalink.py', 'serve', '--port', str(hp)], cwd=NOVA + '/tools', env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
sp = subprocess.Popen([sys.executable, NOVA + '/app/serve.py', str(port), '--local-only', '--data-dir', tmp + '/d', '--helper-port', str(hp)], cwd=NOVA + '/app', env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
fails = 0
def ok(c, t):
    global fails
    print(('PASS ' if c else 'FAIL ') + t); fails += not c
SETUP = """(fp)=>{pullProject=function(){};schedulePush=function(){};var pj=ensureLct(newProject());pj.mode='offline';pj.procsChosen=true;replaceProject(pj);
P.panels=[{id:'pa',name:'Tile A',w:128,h:256},{id:'pb',name:'Tile B',w:128,h:128}];
var d=addProcessor('mctrl4k');d.hw={kind:'lct',host:'127.0.0.1',port:fp,live:false};var c0=cardsOfDevice(d)[0],l0=P.lct[0];l0.name='Main';var l1=lctNew(d);l1.name='Side';
P.screens=[];var add=function(lc,pid,x,cols,port,k0){var s=newScreen();s.screenId=lc.id;s.panelId=pid;s.x=x;s.y=0;s.cols=cols;s.rows=1;s.wiring.mode='manual';s.manual={};for(var i=0;i<cols;i++)s.manual[key(i,0)]={sender:c0,port:port,connect:k0+i};P.screens.push(s)};
add(l0,'pa',0,2,0,0);add(l0,'pb',256,2,0,2);add(l1,'pa',0,4,1,0);ui.viewScreen=l0.id;commit();setTab('screen');renderAll();window.D=d;window.L0=l0;window.L1=l1;window.alphaGrey=function(){return false};
return JSON.stringify([ccSplit(d,scrDevices(l0)[0].ports),ccScopes(l0)])}"""
tb = lambda m: struct.unpack('<768H', bytes(m[0x05000000 + i] for i in range(1536)))
def same(only=None): return [(p, i, hex(a)) for p in BEFORE for i, m in enumerate(BEFORE[p]) if only is None or (p, i) in only for a, v in m.items() if CARDS[p][i].get(a) != v]
try:
    base = 'http://127.0.0.1:%d/' % port; assert B.wait_url(base + 'index.html', 'Open Nova') and B.wait_url('http://127.0.0.1:%d/api/hw/ping' % hp, 'novalink')
    with sync_playwright() as pw:
        b = pw.chromium.launch(); pg = b.new_page(viewport={'width': 1400, 'height': 950}); errs, calls = [], []
        pg.on('pageerror', lambda e: errs.append(str(e))); asked, answer = [], [True]
        pg.on('dialog', lambda d: (asked.append(d.message), d.accept() if (answer[0](d.message) if callable(answer[0]) else answer[0]) else d.dismiss()))
        KEEP = re.compile(r'/api/hw/(color-|gamma|gamma-top|run|read-layout|read-backup|keep-layout)')
        def route(r):
            u = r.request.url
            if '/api/hw/' in u or '/api/unico/' in u or '/api/coex/' in u:
                if not KEEP.search(u): return r.fulfill(status=200, content_type='application/json', body='{"ok":false,"error":"not in this test"}')
                calls.append((u.rsplit('/', 1)[1], json.loads(r.request.post_data or '{}')))
            r.continue_()
        pg.route('**/api/**', route)
        pg.goto(base, wait_until='load'); pg.wait_for_timeout(1500)
        print(pg.evaluate(SETUP, FP)); pg.wait_for_timeout(1500)
        print('read:', pg.evaluate("JSON.stringify(scrApplied(D,L0))"), [c[0] for c in calls]); ok(not WRITES, 'opening the tab writes nothing')
        calls.clear(); pg.evaluate("scrLive('brightness', 50)"); pg.wait_for_timeout(1500)
        print([c[0] for c in calls]); ok([c[0] for c in calls][:2] == ['color-copy', 'run'], 'the first brightness change: copied first, then sent')
        ok(CARDS[(0, 0)][0][0x02000001] == 128 and pg.evaluate("P.colorCopies.length") == 1, 'brightness on the cards, one copy kept')
        calls.clear(); pg.evaluate("scrLive('gamma', 2.2)"); pg.wait_for_timeout(1500)
        ok('color-copy' not in [c[0] for c in calls], 'the next change: no second copy')
        ok([max(tb(m)) for m in CARDS[(0, 0)]] == [32768, 32768, 65535, 65535] and all(m[0x02000000] == 22 for m in CARDS[(0, 0)]), 'gamma 2.2: each panel type to its own top')
        ok(all(m[0x02000000] == 28 for m in CARDS[(0, 1)]), 'the other screen untouched')
        cube = pg.evaluate("lutMakeCube('warm',17,'warm')")
        pg.evaluate("t=>{lf={name:'warm.cube',L:lutParse(t,'warm.cube').lut,lc:L0};lf.fit=lutFit(lf.L,2.2);lfShow()}", cube); pg.wait_for_timeout(1500)
        ok('gamma-top' in [c[0] for c in calls] and pg.evaluate("document.querySelector('#lfDark th[title]').textContent") == 'Gamma table, ends at 32768', 'the LUT window reads where the cards’ gamma tables end: %s' % pg.evaluate("lfTop(ccScope('screen',L0)).all.join()"))
        ok(pg.evaluate("lfTop(ccScope('screen',L0)).all.join()") == '32768,65535', 'and finds both panel types’ own')
        pg.screenshot(path=SHOTS + '/cc_lut.png'); print('onto:', pg.evaluate("[...document.querySelectorAll('#lfTo option')].map(o=>o.textContent)"))
        pre = [{p: [dict(m) for m in v] for p, v in CARDS.items()}][0]
        pg.select_option('#lfTo', 'a:pa'); pg.click('#lfGo'); pg.wait_for_timeout(3500)
        print('toast', pg.evaluate("document.getElementById('toast')&&document.getElementById('toast').textContent"))
        fe = {(p, i): m[0x02000000] for p, v in CARDS.items() for i, m in enumerate(v)}
        ok(all((v == 0xFE) == (k not in ((0, 2), (0, 3)) and not (k[0] == (0, 0) and k[1] >= 2)) for k, v in fe.items()), 'LUT onto Tile A on every screen: Tile B keeps its gamma')
        ok(max(tb(CARDS[(0, 1)][0])) <= 32768 and pg.evaluate("!!L0.lut&&!!L1.lut&&!!ccById(L0.lut.copyId)"), 'LUT inside each card’s own range, a copy for each screen')
        pg.evaluate("scr.tab='iq';renderScreenTab()"); pg.wait_for_timeout(600); pg.screenshot(path=SHOTS + '/cc_screen.png')
        pg.click('#scForm [data-lf="remove"]'); pg.wait_for_timeout(2500)
        ok(all(CARDS[(0, 0)][i].get(a) == v for i in range(4) for a, v in pre[(0, 0)][i].items()) and CARDS[(0, 1)][0][0x02000000] == 0xFE, 'Remove on Main: exactly as before the LUT; Side keeps its LUT')
        pg.evaluate("undo();undo()"); n = pg.evaluate("P.colorCopies.length"); ok(n >= 3, 'Undo keeps the copies (%d)' % n); pg.evaluate("redo();redo()")
        pg.evaluate("ui.viewScreen=P.lct[1].id;renderAll()"); pg.wait_for_timeout(800)
        # by hand: the oldest copy of Main back on Main; Side from the same copy by panel type
        pg.evaluate("ui.viewScreen=P.lct[0].id;renderAll()"); pg.wait_for_timeout(500); pg.click('#scForm [data-cc="open"]'); pg.wait_for_timeout(300)
        first = pg.evaluate("P.colorCopies.filter(c=>c.name==='Before changes')[0].id")
        pg.check('input[name=ccSel][value="%s"]' % first); pg.screenshot(path=SHOTS + '/cc_dlg.png'); pg.click('#ccGo'); pg.wait_for_timeout(3000)
        d = same([((0, 0), i) for i in range(4)]); ok(not d, 'Put back “Before changes” on Main: every cabinet byte for byte as at the start %s' % d[:4])
        pg.evaluate("ui.viewScreen=P.lct[0].id;ccOpen()"); pg.check('input[name=ccSel][value="%s"]' % first); pg.select_option('#ccTo', 'a:pa'); pg.click('#ccGo'); pg.wait_for_timeout(3500)
        d = same(); ok(not d, 'the same copy onto Tile A on every screen: Side is back too %s' % d[:4])
        files = [os.path.join(r, x) for r, _d, fs in os.walk(tmp + '/diag') for x in fs if os.sep + 'colors' in r]; print(len(files), 'files', [os.path.basename(x) for x in files][:3])
        n0 = pg.evaluate("P.colorCopies.length"); r = pg.evaluate("t=>!!ccLoad(t,'x.json')&&!ccLoad('{}','y.json')", open(files[0], encoding='utf-8').read()); ok(r and pg.evaluate("P.colorCopies.length") == n0 + 1, 'a copy file from the helper loads; a wrong file doesn’t')
        # the layout and port backup (app-hwcopy.js): copied before each Send, put back through the normal Send
        pg.evaluate("D=P.devices.filter(d=>d.hw&&d.hw.host==='127.0.0.1')[0];D.hw.senders=[MODEL];commit()".replace('MODEL', str(MODEL)))
        ASK = "async()=>{const d=P.devices[0],r=await DRV.of(d).readLayout(d),b=await DRV.of(d).readBackup(d);return JSON.stringify([r.ok,rbSig(d,r),b.pairs,b.flagged])}"
        SEND = "async()=>await hwSend(P.devices[0],false)"
        n = lambda: pg.evaluate("(P.hwCopies||[]).length")
        good = pg.evaluate(SEND); print('send 1', good, pg.evaluate("hw.last")); first = pg.evaluate(ASK)
        ok(good and n() == 0 and len(asked) == 1, 'an empty processor: nothing to copy, no extra question'); ok(json.loads(first)[1].count('|') == 7, 'the layout is on it: 8 cabinets')
        pg.evaluate("P.screens.forEach(s=>{if(s.screenId===P.lct[1].id)s.x=700});P.backup={mode:'port',pairs:[{ms:0,mp:0,bs:0,bp:8}],cards:[]};commit();renderAll()")
        good = pg.evaluate(SEND); second = pg.evaluate(ASK); ok(good and n() == 1 and second != first and json.loads(first)[3] == [] and json.loads(second)[3] == [[0, 8]], 'send 2 (moved, with a backup pair): the first layout was copied before it')
        pg.evaluate(SEND); ok(n() == 2 and pg.evaluate("P.hwCopies[1].pairs") == [[0, 0, 0, 8]] and json.loads(second)[2] == [], 'send 3: the second one too, with its pair although it was never saved'); pg.evaluate(SEND); ok(n() == 2, 'send 4, nothing changed since: no third copy')
        pg.evaluate("setTab('devices');renderAll()"); pg.evaluate("hcOpen(P.devices[0])"); pg.wait_for_timeout(300)
        pg.check('input[name=hcSel][value="%s"]' % pg.evaluate("P.hwCopies[0].id")); pg.screenshot(path=SHOTS + '/hc_dlg.png'); w = len(WRITES); answer[0] = False; pg.click('#hcGo'); pg.wait_for_timeout(1500)
        ok(len(WRITES) == w and pg.evaluate(ASK) == second, 'Put back, then No: nothing is sent'); pg.evaluate("undo()"); answer[0] = True
        pg.evaluate("hcOpen(P.devices[0])"); pg.check('input[name=hcSel][value="%s"]' % pg.evaluate("P.hwCopies[0].id")); pg.click('#hcGo'); pg.wait_for_function("!hw.busy", timeout=60000); pg.wait_for_timeout(1500)
        pg.wait_for_function("!hw.busy", timeout=60000); back = pg.evaluate(ASK); ok(back == first, 'Put back: the processor holds the first layout and no pairs again'); print(first, back, sep='\n') if back != first else None
        ok(pg.evaluate("rbProjectSig(P.devices[0])") == json.loads(first)[1], 'and so does the project'); k = n(); pg.evaluate("undo();undo()"); ok(n() >= k, 'Undo keeps the layout copies')
        pg.evaluate("hcOpen(P.devices[0])"); pg.check('input[name=hcSel][value="%s"]' % pg.evaluate("P.hwCopies[1].id")); pg.click('#hcGo'); pg.wait_for_timeout(1500); pg.wait_for_function("!hw.busy", timeout=60000)
        third = json.loads(pg.evaluate(ASK)); ok(third[1] == json.loads(second)[1] and third[2] == [[0, 0, 0, 8]] and third[3] == [[0, 8]], 'Put back the copy with the pair: layout, port flag and stored pair %s' % third[2:])
        pg.evaluate("setTab('backup');hcOpen(P.devices[0])"); pg.check('input[name=hcSel][value="%s"]' % pg.evaluate("P.hwCopies[0].id")); pg.select_option('#hcWhat', 'pairs'); pg.click('#hcGo'); pg.wait_for_timeout(1500); pg.wait_for_function("!hw.busy", timeout=60000)
        fourth = json.loads(pg.evaluate(ASK)); ok(fourth[3] == [] and fourth[1] == third[1], 'Port backup only: the pair goes, the layout stays')
        SND[(0, 0x02000098)] = 0x80; pg.evaluate("localStorage.removeItem(RD_SENT_KEY)"); r = pg.evaluate("async()=>{const r=await hcMake(P.devices[0],'x');return [!!r.copy,r.copy&&r.copy.pairs]}")
        ok(r == [True, None], 'a backup port nobody knows the pair of: the copy says so instead of guessing'); SND[(0, 0x02000098)] = 0
        SND.update(((0, 0x05000000 + i), v) for i, v in enumerate(b'DSCI')); w, a, answer[0] = len(WRITES), len(asked), (lambda m: 'be copied' not in m); good = pg.evaluate(SEND)
        ok(not good and len(WRITES) == w and len(asked) == a + 2 and 'format Open Nova can' in asked[-1], 'a layout that can’t be read, answered No: nothing is sent (%s)' % asked[-1][:60].replace('\n', ' ')); answer[0] = True
        files = [os.path.join(r, x) for r, _d, fs in os.walk(tmp + '/diag') for x in fs if os.sep + 'layouts' in r]
        ok(len(files) >= 1 and pg.evaluate("t=>!!hcLoad(t,'x.json')&&!hcLoad('{}','y.json')", open(files[0], encoding='utf-8').read()), 'a layout copy file from diagnostics loads, another file doesn’t (%d files)' % len(files))
        ok(not errs, 'no script errors %s' % errs[:3])
        b.close()
finally:
    B.stop(sp); B.stop(hs); shutil.rmtree(tmp, ignore_errors=True)
print('FAILED %d' % fails if fails else 'ALL PASSED')
sys.exit(1 if fails else 0)
