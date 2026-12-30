"""Tests for vendortap.py (Tools ▸ Vendor apps): detection parsing, the vendor logs (days, caps, scrubbing), capture import
into vendor/, a stand-in dumpcap, and the relay byte for byte against stand-in processors (NovaLCT TG with discovery, Unico
HTTP + WebSocket with discovery, COEX HTTP with the announcement, NovaLCT bridged to a USB / COM controller through a
stand-in link), and that the relay records everything whole like
wirelog (5 MB bodies in side files, binary as base64, a 60 KB discovery answer, stray bytes, every ping, what is left at
the close; only passwords / tokens / logins masked). Never touches a real processor: every stand-in listens on
127.0.0.5, the relay on 127.0.0.42, on unusual ports.   python -I -X utf8 tools/test_vendortap.py   (exit 0 = all passed)
"""
import base64
import gzip
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time

TMP = tempfile.mkdtemp(prefix='opennova_vendor_test_')
os.environ['OPENNOVA_DIAG'] = os.path.join(TMP, 'diag')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wirelog    # noqa: E402
import vendortap as V   # noqa: E402

fails = []
DEV = '127.0.0.5'        # stand-in processors
RIP = '127.0.0.42'       # the relay


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


def tape_records(r, until=None, wait=8.0):
    """The relay's recording; with until(records): poll until it holds (slow CI machines record a little later)."""
    end = time.time() + wait
    while True:
        out = []
        for p in r.tape.files:
            with open(p, encoding='utf-8') as f: out += [json.loads(x) for x in f if x.strip()]
        if until is None or until(out) or time.time() > end: return out
        time.sleep(0.1)


# ------------------------------------------------------------------ parsing
def t_parsing():
    tl = '"System Idle Process","0","Services","0","8 K"\n"NovaLCT.exe","4412","Console","1","120,332 K"\n"ucenter_win.exe","3656","Services","0","53,448 K"\n'
    p = V.parse_tasklist(tl)
    ok(len(p) == 3 and p[1] == {'name': 'NovaLCT.exe', 'pid': 4412, 'session': 'Console'}, 'tasklist CSV parsed')
    ns = ('\nActive Connections\n\n  Proto  Local Address          Foreign Address        State           PID\n'
          '  TCP    0.0.0.0:19100          0.0.0.0:0              LISTENING       3676\n'
          '  TCP    192.168.0.20:50211     192.168.0.10:5200      ESTABLISHED     4412\n'
          '  TCP    127.0.0.1:50300        127.0.0.1:19999        ESTABLISHED     4412\n'
          '  TCP    [::]:8765              [::]:0                 LISTENING       7920\n'
          '  UDP    0.0.0.0:3800           *:*                                    4412\n')
    n = V.parse_netstat(ns)
    ok(len(n) == 5 and n[1]['remote'] == '192.168.0.10:5200' and n[1]['state'] == 'ESTABLISHED' and n[4]['proto'] == 'udp' and n[4]['pid'] == 4412, 'netstat -ano parsed (TCP + UDP)')
    to, ls = V._talks(n, {4412, 3676})
    ok(to == ['192.168.0.10:5200'] and ls == ['19100'], 'talks to: other computers only (loopback left out); listening ports')
    ps = V.parse_ps('  101 /Applications/Unico.app/Contents/MacOS/Unico\n  202 /usr/sbin/cfprefsd\n')
    ok(ps[0] == {'pid': 101, 'path': '/Applications/Unico.app/Contents/MacOS/Unico', 'name': 'Unico'}, 'ps -axo parsed')
    lo = V.parse_lsof('COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\nUnico 101 me 23u IPv4 0x1 0t0 TCP 192.168.1.5:50123->192.168.1.10:8088 (ESTABLISHED)\n')
    ok(lo == [{'proto': 'tcp', 'local': '192.168.1.5:50123', 'remote': '192.168.1.10:8088', 'state': 'ESTABLISHED', 'pid': 101}], 'lsof -nP -i parsed')
    dl = V.parse_dumpcap_list('1. \\Device\\NPF_{0A1B} (Ethernet0)\n2. \\Device\\NPF_Loopback (Adapter for loopback traffic capture)\n3. en0 [Up, Running]\n')
    ok([x['desc'] for x in dl] == ['Ethernet0', 'Adapter for loopback traffic capture', 'Up, Running'] and dl[0]['name'] == '\\Device\\NPF_{0A1B}', 'dumpcap -D parsed (Windows and macOS forms)')
    ok(V.version_from_name('NovaLCT V5.9.2') == '5.9.2' and V.version_from_name('Coex VMP V1.5.1') == '1.5.1' and V.version_from_name('Unico') == '', 'version from the installed-programs name')
    pv = b'MZ' + b'\0' * 100 + 'ProductVersion\0'.encode('utf-16-le') + b'\0\0' + '5.9.2.0\0'.encode('utf-16-le') + b'\0' * 20
    fx = b'MZ' + b'\0' * 50 + b'\xbd\x04\xef\xfe' + struct.pack('<III', 0x10000, (3 << 16) | 1, (1912 << 16) | 1001)
    ok(V.pe_version(pv) == '5.9.2.0' and V.pe_version(fx) == '3.1.1912.1001' and V.pe_version(b'MZ nothing') == '', 'executable version: ProductVersion text, else the fixed FileVersion')
    inst = [{'name': 'NovaLCT V5.9.2', 'version': '', 'location': 'C:\\x\\NovaLCT\\', 'publisher': 'Nova Star'},
            {'name': 'Unico V2.8.0', 'version': 'V2.8.0', 'location': '', 'publisher': '西安诺瓦星云科技股份有限公司'},
            {'name': 'VMP Player (another vendor)', 'version': '9', 'location': '', 'publisher': 'Someone Else'}]
    svc = [{'name': 'UCenter', 'path': 'C:\\Program Files\\UCenter\\ucenter\\ucenter_win.exe', 'state': 'running'}]
    procs = [{'name': 'NovaLCT.exe', 'pid': 4412}, {'name': 'ucenter_win.exe', 'pid': 3656}]
    apps = {a['id']: a for a in V.match_apps(inst, ['C:\\x\\NovaLCT\\Bin\\NovaLCT.exe', 'D:\\Lite\\Ucenter\\Ucenter_win.exe'], procs, n, svc)}
    ok(set(apps) == {'novalct', 'unico', 'ucenter'}, 'apps matched: NovaLCT, Unico, UCenter (another vendor’s "VMP" left out): %s' % sorted(apps))
    ok(apps['novalct']['version'] == '5.9.2' and apps['novalct']['running'] == [4412] and apps['novalct']['talksTo'] == ['192.168.0.10:5200']
       and apps['novalct']['path'].endswith('NovaLCT.exe'), 'NovaLCT: version, running PID, talks to the processor, exe path')
    ok(apps['ucenter']['service'] == 'UCenter (running)' and apps['ucenter']['path'].startswith('C:\\Program Files\\UCenter'), 'UCenter: the service and the path that runs')
    ok(apps['unico']['running'] == [] and apps['unico']['version'] == 'V2.8.0', 'Unico: installed, not running')


# ------------------------------------------------------------------ scrubbing + logs
def t_scrub():
    cases = [
        ('user = {"username":"admin","password":"MTIzNDU2","captcha":"x"}', '"password":"<hidden>"', 'MTIzNDU2'),
        ('{\\"token\\":\\"abc123def\\",\\"a\\":1}', '\\"token\\":\\"<hidden>\\"', 'abc123def'),
        ('GroupRule:{Device:[]} Token:fake-43f626d9319ba164c4b88e3a}', 'Token:<hidden>', 'fake-43f6'),
        ('login password=hunter22&next=1', 'password=<hidden>', 'hunter22'),
        ('Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.x.y', 'Authorization: <hidden>', 'eyJhbGci'),
        ('licenseKey = ABCD-EFGH-1234', 'licenseKey = <hidden>', 'ABCD-EFGH'),
        ('device token store successful:fake-43f626d9319ba164c', 'successful:<hidden>', 'fake-43f6'),
    ]
    for src, want, gone in cases:
        out = V.scrub(src)
        ok(want in out and gone not in out, 'scrubbed: %s -> %s' % (src[:40], out[:60]))
    keep = 'at System.ServiceModel.Security.SecurityTokenAuthenticator.Open(TimeSpan timeout); getDeviceToken, device.go:522; supports License applications.'
    ok(V.scrub(keep) == keep, 'left alone: TokenAuthenticator, getDeviceToken, "License applications"')


def t_logs():
    base = os.path.join(TMP, 'vendorlogs'); a = os.path.join(base, 'AppA', 'log'); b = os.path.join(base, 'AppB', 'logs', 'sub')
    os.makedirs(a); os.makedirs(b)
    now = time.time()
    def put(p, data, age_days=0):
        with open(p, 'wb') as f: f.write(data)
        os.utime(p, (now - age_days * 86400, now - age_days * 86400))
    put(os.path.join(a, 'new.log'), b'line one\n{"password":"s3cret!!"}\nline three\n')
    put(os.path.join(a, 'old.log'), b'old stuff\n', age_days=10)
    put(os.path.join(a, 'big.log'), b''.join(b'%06d xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n' % i for i in range(20000)))   # ~1 MB
    put(os.path.join(a, 'rot.log.1'), b'rotated Token:abcdefgh1234\n')
    put(os.path.join(a, 'older.log'), b'y' * 50000 + b'\n', age_days=1)
    put(os.path.join(b, 'ucenter.log.gz'), gzip.compress(b'gz line\nsecret=topsecret99\n'))
    put(os.path.join(b, 'image.png'), b'\x89PNG not a log')
    put(os.path.join(b, 'utf16.log'), 'wide text log\r\n'.encode('utf-16'))
    places = [('AppA', a), ('AppB', os.path.join(base, 'AppB', 'logs')), ('Gone', os.path.join(base, 'nothere'))]
    out = dict(V.report_logs(days=3, max_each=64 * 1024, max_total=200 * 1024, places=places))
    names = sorted(out)
    ok('vendor/logs/INDEX.md' in out, 'INDEX.md is there')
    ok(not any('old.log' in n for n in names) and not any('image.png' in n for n in names), 'older than the days, and non-logs, left out')
    ok(any(n.endswith('AppB/AppB-logs/sub/ucenter.log') for n in names), '.gz unpacked, named by its place: %s' % [n for n in names if 'ucenter' in n])
    big = [t for n, t in out.items() if n.endswith('big.log')]
    ok(big and len(big[0]) <= 64 * 1024 and big[0].startswith('0') and big[0].rstrip().endswith('x') and '019999' in big[0], 'a big file: only its end, whole lines (%d bytes)' % (len(big[0]) if big else -1))
    allt = ''.join(out.values())
    ok('s3cret!!' not in allt and 'topsecret99' not in allt and 'abcdefgh1234' not in allt and allt.count('<hidden>') >= 3, 'passwords / tokens / secrets hidden in the logs')
    ok(any('wide text log' in t for t in out.values()), 'a UTF-16 log is read as text')
    ok('the last 64 KB' in out['vendor/logs/INDEX.md'] or 'the last 63 KB' in out['vendor/logs/INDEX.md'], 'INDEX says a file was cut')
    small = dict(V.report_logs(days=3, max_each=64 * 1024, max_total=40 * 1024, places=places))
    ok(sum(len(t) for n, t in small.items() if n != 'vendor/logs/INDEX.md') <= 40 * 1024 + 2000 and 'left out' in small['vendor/logs/INDEX.md'], 'the total cap holds; what didn’t fit is listed as left out')
    pl = {x['app']: x for x in V.log_places(3, places=places)}
    ok(set(pl) == {'AppA', 'AppB'} and pl['AppA']['files'] == 5 and pl['AppA']['recent'] == 4, 'log folders listed with counts (missing ones skipped): %s' % {k: (v['files'], v['recent']) for k, v in pl.items()})
    # VMP-like: a preview error 8 times a second (each with a source line) for 40 minutes, the calibration near the start.
    # Cut by size alone, the last 64 KB is a minute or two of spam; squeezed, the calibration lines are still in.
    v = os.path.join(base, 'VMP', 'log'); os.makedirs(v)
    rows = []
    for s in range(40 * 60):
        hh, mm, ss = 9, 20 + s // 60, s % 60
        for k in range(8):
            rows.append('2026-12-03 %02d:%02d:%02d.%03d [%d] [ERROR] [root] ------------_boundaryStartIndex error \n' % (hh, mm, ss, k * 125, 13472 if k % 2 else 9132))
            rows.append('//\\home\\jenkins\\lctpro\\src\\jpegreceiver.cpp:290 JpegReceiver::getOneFrame\n')
        if s == 120:
            for cid in (136, 137, 138):
                rows.append('2026-12-03 09:22:00.321 [14136] [INFO ] [root] UpLoadStatusChanged===1,cabid:4075378637275%d \n' % cid)
    put(os.path.join(v, 'vmp.log'), ''.join(rows).encode())
    vo = dict(V.report_logs(days=3, max_each=64 * 1024, max_total=200 * 1024, places=[('VMP', v)]))
    vt = next(t for n, t in vo.items() if n.endswith('vmp.log'))
    ok(len(vt.encode()) <= 64 * 1024 and all('cabid:4075378637275%d' % c in vt for c in (136, 137, 138)),
       'a spammy log is squeezed: the calibration 38 minutes back is still in, every cabinet id kept (%d bytes)' % len(vt))
    ok('2026-12-03 09:59:' in vt and 'more times in 2026-12-03 09:30' in vt and vt.count('09:30:') == 2,
       'each repeating line kept twice a minute, the rest counted; the newest minute still there')
    vi = vo['vendor/logs/INDEX.md']
    ok('whole, ' in vi and 'repeated lines squeezed' in vi, 'INDEX says it was squeezed (all 40 minutes fit): %s' % [x for x in vi.splitlines() if 'vmp.log' in x])
    s1, d1 = V.squeeze('2026-12-03 10:00:00 [1] a 1\n2026-12-03 10:00:01 [2] a 1\n2026-12-03 10:00:02 [3] a 1\n2026-12-03 10:00:03 [4] a 2\n')
    ok(d1 == 1 and 'a 2' in s1 and s1.count(' a 1') == 2 and '"a 1" 1 more times' in s1, 'thread ids ignored, numbers in the message kept apart: %r' % s1)
    ok('  @ jpegreceiver.cpp:290 JpegReceiver::getOneFrame\n' in vt and 'jenkins' not in vt, 'a build machine source path cut to file:line')
    wo = dict(V.report_logs(days=3, places=places + [('VMP', v)], whole=True))
    ok(all(isinstance(b, dict) and os.path.isfile(b['file']) for n, b in wo.items() if n != 'vendor/logs/INDEX.md') and any(n.endswith('vmp.log') for n in wo)
       and any(n.endswith('ucenter.log') and wo[n]['file'].endswith('.gz') for n in wo) and 'every file whole' in wo['vendor/logs/INDEX.md'],
       'whole (the default report): every log as its file, streamed whole by alpha (a .gz unpacked there)')
    s2, _ = V.squeeze('2026-12-03 10:00:00 x\n  at System.Net.Http.Send(HttpRequest r)\nC:\\Program Files\\Nova Star\\a.log written\n')
    ok('  at System.Net.Http.Send(HttpRequest r)' in s2 and 'C:\\Program Files\\Nova Star\\a.log written' in s2, 'other lines without a time left as they are')


def _pe_str(key, val):
    """One StringFileInfo String entry as Windows writes it (header, key, padding to 4 bytes, value)."""
    k = (key + '\0').encode('utf-16-le'); v = (val + '\0').encode('utf-16-le') if val else b''
    pad = (-(6 + len(k))) % 4
    body = struct.pack('<HHH', 6 + len(k) + pad + len(v), len(v) // 2, 1) + k + b'\0' * pad + v
    return body + b'\0' * ((-len(body)) % 4)


def t_generic_detect():
    """Every NovaStar program, not a fixed list: the publisher in the executable, the installed-programs list, rows for
    programs no list names, and CabinetTool."""
    exe = b'MZ' + b'\0' * 62 + _pe_str('CompanyName', 'Nova') + _pe_str('FileDescription', 'Coex VMP V1.5.1') + \
        _pe_str('LegalCopyright', "Xi'an NovaStar Tech Co.,Ltd. All Rights Reserved.") + _pe_str('ProductVersion', '1.5.1')
    ok(V.pe_company(exe) == "Nova | Xi'an NovaStar Tech Co.,Ltd. All Rights Reserved." and V.NOVA_COMPANY.search(V.pe_company(exe)),
       'who made an executable: CompanyName + LegalCopyright (VMP says only "Nova" as its company): %r' % V.pe_company(exe))
    empty = b'MZ' + b'\0' * 62 + _pe_str('CompanyName', '') + _pe_str('FileDescription', 'CabinetTool')
    ok(V.pe_company(empty) == '' and V._pe_string(empty, 'FileDescription') == 'CabinetTool', 'an empty CompanyName stays empty (CabinetTool has none)')
    p = os.path.join(TMP, 'vmp_like.exe')
    with open(p, 'wb') as f: f.write(exe)
    ok(V.exe_company(p) == V.pe_company(exe) and V.exe_company(p) == V.exe_company(p), 'read from the file (cached)')
    inst = [{'name': 'CabinetTool V1.1.4.D32', 'version': '1.1.4', 'location': r'C:\Users\you\AppData\Roaming\Nova Star\CabinetTool' + '\\', 'publisher': 'Nova Star'},
            {'name': 'SmartLCT V3.6', 'version': '', 'location': r'D:\SmartLCT', 'publisher': 'NovaStar'},
            {'name': 'NovaLCT V5.9.3', 'version': '', 'location': r'C:\Users\you\NovaLCT-5.9.3', 'publisher': 'Nova Star'},
            {'name': 'NovaBackup', 'version': '20', 'location': r'C:\NB', 'publisher': 'NovaStor'}]
    ok([e['name'] for e in V.nova_installed(inst)] == ['CabinetTool V1.1.4.D32', 'SmartLCT V3.6', 'NovaLCT V5.9.3'],
       'the installed-programs list: every entry whose publisher is NovaStar (CabinetTool lives in %APPDATA%, NovaLCT in the user folder)')
    procs = [{'name': 'CabinetTool.exe', 'pid': 31, 'path': r'C:\Users\you\AppData\Roaming\Nova Star\CabinetTool\Bin\CabinetTool.exe', 'window': True, 'session': 1},
             {'name': 'Ucenter_win.exe', 'pid': 32, 'path': r'C:\Users\you\AppData\Roaming\Nova Star\CabinetTool\Bin\Ucenter\Ucenter_win.exe', 'window': False, 'session': 1},
             {'name': 'SmartLCT.exe', 'pid': 33, 'path': r'D:\SmartLCT\Nova Star\SmartLCT.exe', 'window': True, 'session': 1},
             {'name': 'TestTool.exe', 'pid': 34, 'path': r'D:\Other\TestTool.exe', 'window': True, 'session': 1}]
    rows = V.match_apps(inst, [], procs, [])
    rows += V.nova_installed_rows(inst, rows)
    by = {r['name']: r for r in rows}
    ok(by['CabinetTool']['installed'] and by['CabinetTool']['running'] == [31] and by['CabinetTool']['family'] == 'coex' and by['UCenter']['running'] == [32],
       'CabinetTool: installed (its uninstall entry "CabinetTool V…"), running; its own UCenter is the UCenter row')
    ok(by.get('SmartLCT', {}).get('generic') and by['SmartLCT']['running'] == [33] and 'NovaStar folder' in by['SmartLCT']['about'],
       'a NovaStar program no list names, running: its own row (%s)' % by.get('SmartLCT', {}).get('about'))
    ok('NovaStar TestTool' not in by or not by['NovaStar TestTool']['running'], 'another vendor’s TestTool.exe isn’t NovaStar’s')
    ok('SmartLCT V3.6' in by and not by['SmartLCT V3.6']['running'] and 'NovaLCT V5.9.3' not in by, 'installed, not running: listed from the installed-programs list (NovaLCT is its known row)')


def t_generic_logs():
    """The NovaStar logs wherever they are: the whole "Nova Star" folder (log files only), the Log folders next to every
    NovaStar program, the Mac's NovaStar folders and containers; each file once, INDEX.md says where it came from."""
    root = os.path.join(TMP, 'gen'); appdata = os.path.join(root, 'Roaming'); ns = os.path.join(appdata, 'Nova Star')
    ct = os.path.join(ns, 'CabinetTool', 'Bin')
    now = time.time()
    def put(p, data=b'x\n', age=0):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as f: f.write(data)
        os.utime(p, (now - age * 86400, now - age * 86400))
    put(os.path.join(ct, 'Ucenter', 'logs', 'exceptionLog', '2026-12-03.txt'), b'ucenter exception token=abc123secret\n')   # 5 folders down
    put(os.path.join(ct, 'Ucenter', 'logs', 'ucenter.log'), b'ucenter line\n')
    put(os.path.join(ct, 'Log', 'CabinetTool.log'), b'cabinet tool started\n')
    put(os.path.join(ct, 'CommonData', 'default.txt'), b'old default\n', age=300)            # 2025 defaults: not logs, old
    put(os.path.join(ct, 'CommonData', 'fresh.txt'), b'a settings file\n')                   # new but not a log
    put(os.path.join(ct, 'NovaTestTool', 'logconfig', 'log4net.json'), b'{"level":"debug"}\n') # a log CONFIG folder
    put(os.path.join(ct, 'settings.json'), b'{}\n')
    put(os.path.join(ns, 'V2Log.txt'), b'v2 log line\n')                                      # %APPDATA%\Nova Star\V2Log.txt
    put(os.path.join(ns, 'NovaLCT', 'Bin', 'Log', 'lct.log'), b'lct\n')
    exe_dir = os.path.join(root, 'Programs', 'NovaLCT-5.9.3', 'Bin', 'MonitorDaemon')       # a NovaStar program outside any NovaStar folder
    put(os.path.join(exe_dir, 'MonitorDaemon.exe'), b'MZ')
    put(os.path.join(os.path.dirname(exe_dir), 'Log', 'monitor.txt'), b'monitor said hello\n')
    put(os.path.join(exe_dir, 'logs', 'daemon.log'), b'daemon\n')
    home = os.path.join(root, 'mac')
    put(os.path.join(home, 'Library', 'Logs', 'NovaStar ViPlex', 'viplex.log'), b'viplex\n')
    put(os.path.join(home, 'Library', 'Application Support', 'NovaStar', 'SmartLCT', 'logs', 'a.txt'), b'smartlct\n')
    put(os.path.join(home, 'Library', 'Application Support', 'NovaStar', 'SmartLCT', 'prefs.json'), b'{}\n')
    put(os.path.join(home, 'Library', 'Containers', 'com.novastar.vplayer', 'Data', 'Library', 'Logs', 'p.log'), b'player\n')
    put(os.path.join(home, 'Library', 'Logs', 'Novation', 'n.log'), b'not novastar\n')
    win = V.generic_log_places(win=True, mac=False, roots=[appdata], exes=[('NovaLCT monitoring', os.path.join(exe_dir, 'MonitorDaemon.exe'), 'running')])
    mac = V.generic_log_places(win=False, mac=True, home=home, exes=[])
    known = [('CabinetTool', os.path.join(ct, 'Log')), ('NovaLCT', os.path.join(ns, 'NovaLCT', 'Bin', 'Log'))]
    out = dict(V.report_logs(days=3, places=known + win + mac))
    names = sorted(n for n in out if n != 'vendor/logs/INDEX.md')
    def has(s): return any(n.lower().endswith(s.lower()) for n in names)     # Windows: Log / log are one folder
    ok(has('CabinetTool/Bin/Ucenter/logs/exceptionLog/2026-12-03.txt') and has('Ucenter/logs/ucenter.log') and has('Roaming-Nova_Star/V2Log.txt'),
       'the "Nova Star" folder walked: CabinetTool’s UCenter exceptionLog 5 folders down, V2Log.txt at its root')
    ok(not any(x in ' '.join(names) for x in ('default.txt', 'fresh.txt', 'log4net.json', 'settings.json', 'prefs.json', '/n.log', 'Novation')),
       'a broad folder gives only logs: not CabinetTool’s CommonData defaults, settings, a logconfig folder, a Mac prefs file, Novation: %s' % names)
    ok(has('NovaLCT_monitoring/Bin-Log/monitor.txt') and has('MonitorDaemon-logs/daemon.log'), 'the Log folders next to / one up from a NovaStar program outside any NovaStar folder')
    ok(has('viplex.log') and has('SmartLCT/logs/a.txt') and has('Logs/p.log'), 'macOS: ~/Library/Logs and Application Support NovaStar folders, com.novastar.* containers')
    ok(sum(1 for n in names if n.endswith('CabinetTool.log')) == 1 and any(n.startswith('vendor/logs/CabinetTool/') and n.endswith('CabinetTool.log') for n in names)
       and sum(1 for n in names if n.endswith('lct.log')) == 1, 'a file two places reach is in once, under the known place’s name')
    idx = out['vendor/logs/INDEX.md']
    ok('| Found by |' in idx and 'every NovaStar folder in' in idx and 'one folder up from MonitorDaemon.exe (running)' in idx and 'a known place' in idx,
       'INDEX.md says where each came from')
    ok('abc123secret' not in ''.join(t for t in out.values() if isinstance(t, str)), 'scrubbed as always')
    ok(V._logish('exceptionLog') and V._logish('V2Log') and V._logish('LogInfo') and V._logish('Logs') and not V._logish('logconfig')
       and not V._logish('login') and not V._logish('catalog') and not V._logish('Bin') and not V._logish('log4net') and V._logish('app_log'),
       'what counts as a log name')
    pl = V.log_places(3, places=known + win)
    g = [x for x in pl if x['how'].startswith('every NovaStar folder')]
    ok(g and g[0]['recent'] == 3, 'log_places lists them with where they came from (the files a known place has are counted there): %s' % [(x['app'], x['recent'], x['how']) for x in pl])


# ------------------------------------------------------------------ capture import + dumpcap stand-in
def tg_frame(serial, addr, data=b'', op=1, dev=0, reply=False, status=0):
    if reply: h = bytearray(b'\xAA\x55') + bytes([status, serial, 0x00, 0xFE])
    else: h = bytearray(b'\x55\xAA') + bytes([0, serial, 0xFE, 0x00])
    h += bytes([dev, 0]) + struct.pack('<HBBIH', 0, op, 0, addr, len(data) if (op == 1 or reply) else 2)
    b = bytes(h) + (data if (op == 1 or reply) else b'')
    return b + struct.pack('<H', (0x5555 + sum(b[2:])) & 0xFFFF)


def sample_pcap():
    t = 1761600000.0
    recs = [{'seq': 1, 't': t, 'kind': 'udp', 'dir': 'tx', 'peer': '192.168.0.10:3800', 'hex': b'rqProMI:'.hex(), 'proto': 'nova'},
            {'seq': 2, 't': t + .01, 'kind': 'udp', 'dir': 'rx', 'peer': '192.168.0.10:3800', 'hex': b'rpProMI:Hello'.hex(), 'proto': 'nova'}]
    q = tg_frame(1, 0x00000002, op=0); r = tg_frame(1, 0x00000002, b'\x4A\x7B', reply=True)
    recs += [{'seq': 3, 't': t + .1, 'kind': 'tg', 'link': '192.168.0.10:5200', 'dir': 'tx', 'hex': q.hex()},
             {'seq': 4, 't': t + .12, 'kind': 'tg', 'link': '192.168.0.10:5200', 'dir': 'rx', 'hex': r.hex()}]
    return wirelog.to_pcap(recs)


def t_import():
    pc = sample_pcap()
    r = V.import_capture('lct session.pcap', pc)
    ok(r['ok'] and r['total'] >= 4 and r['kinds'].get('tg') == 2 and r['kinds'].get('udp') == 2, 'pcap imported: 2 frames, 2 discovery packets (%s)' % r.get('kinds'))
    p = os.path.join(wirelog.DIAG_DIR, *r['nwl'].split('/'))
    ok(r['nwl'].startswith(time.strftime('%Y-%m-%d') + '/vendor/captures/') and os.path.isfile(p), 'the .nwl is in <day>/vendor/captures/: %s' % r['nwl'])
    recs = wirelog.load(r['nwl'])
    tg = [x for x in recs if x['kind'] == 'tg']
    ok(tg and tg[0]['dir'] == 'tx' and tg[1]['dir'] == 'rx' and 'ModelID' in tg[0].get('sum', '') + tg[0]['d'].get('name', '') or tg and tg[1].get('rtt') is not None,
       'decoded like the recorder’s (direction, names, round trip); Diagnostics opens it by name')
    orig = os.path.join(wirelog.DIAG_DIR, *r['original'].split('/'))
    ok(r['original'].endswith('.pcap') and open(orig, 'rb').read() == pc, 'the original capture is kept, unchanged')
    bad = V.handle('/api/hw/vendor/import', {'name': 'x.txt', 'data': base64.b64encode(b'hello, not a capture at all').decode()})
    ok(not bad['ok'] and 'not a Wireshark' in bad['error'], 'a file that isn’t a capture is refused')
    files = V.vendor_files()
    ok(any(f['name'] == r['nwl'] and f['kind'] == 'recording' for f in files), 'vendor_files lists it')


FAKE_DUMPCAP = r'''import sys, time, signal
a = sys.argv[1:]
if '-D' in a:
    print('1. \\Device\\NPF_{TEST} (Test adapter)'); print('2. \\Device\\NPF_Loopback (Adapter for loopback traffic capture)'); sys.exit(0)
if a[a.index('-i') + 1] == 'deny':
    print('dumpcap: The capture session could not be initiated (Access is denied; Npcap is restricted to administrators)'); sys.exit(2)
open(a[a.index('-w') + 1], 'wb').write(bytes.fromhex(open(%r).read()))
while True: time.sleep(0.2)
'''


def t_dumpcap():
    hexf = os.path.join(TMP, 'sample.hex')
    with open(hexf, 'w') as f: f.write(sample_pcap().hex())
    fd = os.path.join(TMP, 'fake_dumpcap.py')
    with open(fd, 'w', encoding='utf-8') as f: f.write(FAKE_DUMPCAP % hexf)
    os.environ['OPENNOVA_DUMPCAP'] = fd
    try:
        i = V.interfaces()
        ok(i['ok'] and [x['desc'] for x in i['interfaces']] == ['Test adapter', 'Adapter for loopback traffic capture'], 'interfaces from dumpcap -D')
        d = V.capture_start('deny', V.FILTERS['lct'], 1)
        ok(not d['ok'] and d.get('needsAdmin'), 'a capture that needs admin: no elevation, the error says so')
        s = V.capture_start('\\Device\\NPF_{TEST}', V.FILTERS['lct'], 1)
        ok(s['ok'] and s['capture']['running'], 'capture started (stand-in dumpcap)')
        r = V.capture_stop()
        ok(r['ok'] and r['kinds'].get('tg') == 2 and r['original'].endswith('_live.pcapng'), 'stopped and added like an import: %s' % r.get('nwl'))
    finally:
        os.environ.pop('OPENNOVA_DUMPCAP', None)


# ------------------------------------------------------------------ relay: NovaLCT TG
class TgDevice:
    """Stand-in processor: UDP discovery on DEV:udp (rpProMI with H_SUB_CARD ports), TCP on DEV:port; replies AA 55 to every
    request, and sends a request back (an H's echo) for address 0x0E000000. Keeps every byte it got."""
    def __init__(self, udp, tcp_ports):
        self.got, self.sent = b'', b''
        self.u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.u.bind((DEV, udp))
        self.text = b'rpProMI:' + b''.join(b'H_SUB_CARD@^^@%d' % p for p in tcp_ports)
        threading.Thread(target=self.udp, daemon=True).start()
        self.srvs = []
        for p in tcp_ports:
            s = socket.socket(); s.bind((DEV, p)); s.listen(4); self.srvs.append(s)
            threading.Thread(target=self.accept, args=(s,), daemon=True).start()

    def udp(self):
        while True:
            try: d, a = self.u.recvfrom(4096)
            except OSError: return
            if d.startswith(b'rqProMI'): self.u.sendto(self.text, a)

    def accept(self, s):
        while True:
            try: c, _ = s.accept()
            except OSError: return
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        buf = b''
        while True:
            try: d = c.recv(65536)
            except OSError: return
            if not d: return
            self.got += d; buf += d
            while True:
                i = buf.find(b'\x55\xAA')
                if i < 0 or len(buf) - i < 20: break
                n = struct.unpack_from('<H', buf, i + 16)[0] if buf[i + 10] == 1 else 0
                if len(buf) - i < 20 + n: break
                req, buf = buf[i:i + 20 + n], buf[i + 20 + n:]
                addr = struct.unpack_from('<I', req, 12)[0]
                out = b''
                if addr == 0x0E000000: out += req                      # the H returns it (an echo)
                out += tg_frame(req[3], addr, b'\x4A\x7B' if req[10] == 0 else b'', reply=True)
                self.sent += out; c.sendall(out)

    def close(self):
        for s in self.srvs + [self.u]: s.close()


def t_relay_lct():
    dev = TgDevice(13800, [5231, 5232])
    r = V.Relay('lct', DEV, RIP, discovery=True, disc_port=13801, target_disc_port=13800).start()
    try:
        ok(sorted(r.ports) == [5231, 5232], 'learned the ports from the processor’s discovery answer: %s' % r.ports)
        app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); app.bind(('127.0.0.1', 0)); app.settimeout(3)
        app.sendto(b'rqProMI:', ('127.0.0.1', 13801))                   # NovaLCT's loopback probe
        d, a = app.recvfrom(4096); app.close()
        ok(d == dev.text and a[0] == RIP, 'the vendor app got the processor’s own answer, unchanged, from the relay address %s' % a[0])
        c = socket.create_connection((RIP, 5231), 3); c.settimeout(3)
        frames = [tg_frame(1, 0x00000002, op=0), tg_frame(2, 0x02000001, b'\xFF'), tg_frame(3, 0x0E000000, b'\x01\x02')]
        blob = b''.join(frames) + b'\x00\x13\x37'                         # plus bytes that aren't a frame
        c.sendall(blob[:7]); time.sleep(0.05); c.sendall(blob[7:30]); time.sleep(0.05); c.sendall(blob[30:])   # split anywhere
        nl = V._links()
        ok('through Open Nova’s relay' in nl.net_yielded(DEV + ':5200', close=False),
           'a vendor app connected through the relay: Open Nova’s own requests leave that processor alone (%s)' % nl.net_yielded(DEV + ':5200', close=False)[:50])
        want = len(tg_frame(1, 2, b'\x4A\x7B', reply=True)) + len(tg_frame(2, 0x02000001, reply=True)) * 2 + len(frames[2])
        got = b''; end = time.time() + 3
        while len(got) < want and time.time() < end:
            try: got += c.recv(65536)
            except socket.timeout: break
        c.close(); time.sleep(0.3)
        end = time.time() + 12                                          # the relay gives the processor 10 s to finish first
        while nl.net_yielded(DEV + ':5200', close=False) and time.time() < end: time.sleep(0.1)
        ok(not nl.net_yielded(DEV + ':5200', close=False), 'the vendor app disconnected: Open Nova may use the processor again')
        ok(dev.got == blob, 'processor got exactly what the vendor app sent (%d bytes)' % len(dev.got))
        ok(got == dev.sent, 'vendor app got exactly what the processor sent (%d bytes)' % len(got))
        recs = tape_records(r, lambda rs: any(x['kind'] == 'echo' for x in rs) and len([x for x in rs if x['kind'] == 'tg']) >= 6)
        tg = [x for x in recs if x['kind'] == 'tg']
        ok(len([x for x in tg if x['dir'] == 'tx']) == 3 and len([x for x in tg if x['dir'] == 'rx']) == 3, 'recorded 3 requests and 3 replies')
        ok(all(x['link'] == '%s:5231' % DEV for x in tg) and any(x.get('rtt') is not None for x in tg if x['dir'] == 'rx'), 'recorded on the processor’s link, with round-trip times')
        ok(any(x['kind'] == 'echo' and x.get('of') for x in recs), 'the H-style echo recorded as an echo of its request')
        ok(any(x['kind'] == 'junk' and x['hex'] == '001337' for x in recs), 'the stray bytes recorded as junk')
        ok(any(x['kind'] == 'udp' and x['dir'] == 'rx' and 'H_SUB_CARD' in x.get('text', '') for x in recs), 'discovery recorded')
        ok(any(x['kind'] == 'conn' and x['event'] == 'open' and 'relay %s:5231' % RIP in x['via'] for x in recs), 'connection recorded with the relay path')
        loaded = wirelog.load(V._rel(r.tape.files[0]))
        ok(len(loaded) >= len(recs) - 1 and wirelog.to_pcap(loaded)[:4] == b'\xd4\xc3\xb2\xa1', 'the relay recording opens in Diagnostics and exports to Wireshark')
        st = r.status()
        ok(st['opened'] == 1 and st['up'] == len(blob) and st['down'] == len(got) and st['probes'] == 1 and st['answers'] == 1, 'status counts: %s' % {k: st[k] for k in ('opened', 'up', 'down', 'probes', 'answers')})
    finally:
        r.stop(); dev.close()
    try:
        socket.create_connection((RIP, 5231), 1).close(); ok(False, 'stopped relay no longer listens')
    except OSError:
        ok(True, 'stopped relay no longer listens')


# ------------------------------------------------------------------ relay: Unico (HTTP + WebSocket) and COEX
def ws_frame(op, payload, mask=None):
    n = len(payload)
    m = 0x80 if mask else 0
    h = bytes([0x80 | op]) + (bytes([m | n]) if n < 126 else bytes([m | 126]) + struct.pack('>H', n) if n < 65536 else bytes([m | 127]) + struct.pack('>Q', n))
    if mask: return h + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return h + payload


class HttpDevice:
    """Stand-in Unico / COEX device on DEV:port: a JSON POST, a chunked GET, then a WebSocket (101) that answers with a
    binary NOVA push and a ping. Keeps every byte. Unico discovery on DEV:udp (NOVA reply naming the port)."""
    def __init__(self, port, udp=None):
        self.got, self.sent = b'', b''
        self.s = socket.socket(); self.s.bind((DEV, port)); self.s.listen(4); self.port = port
        threading.Thread(target=self.accept, daemon=True).start()
        self.u = None
        if udp:
            self.u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.u.bind((DEV, udp))
            self.reply = V.nova_frame([(0x00010001, 0, json.dumps({'SN': 'TESTSN1', 'modelId': 25132, 'protocols': [
                {'linkType': 'http', 'port': port}, {'linkType': 'websocket', 'port': port}, {'linkType': 'udp', 'port': 5600}]}).encode())], response=True)
            threading.Thread(target=self.udp, daemon=True).start()

    def udp(self):
        while True:
            try: d, a = self.u.recvfrom(4096)
            except OSError: return
            if V.is_probe('unico', d): self.u.sendto(self.reply, a)

    def accept(self):
        while True:
            try: c, _ = self.s.accept()
            except OSError: return
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def out(self, c, b): self.sent += b; c.sendall(b)

    def serve(self, c):
        buf = b''
        while True:
            try: d = c.recv(65536)
            except OSError: return
            if not d: return
            self.got += d; buf += d
            while b'\r\n\r\n' in buf:
                head, rest = buf.split(b'\r\n\r\n', 1); first = head.split(b'\r\n')[0]
                n = int(([l.split(b':')[1] for l in head.split(b'\r\n') if l.lower().startswith(b'content-length')] or [b'0'])[0])
                if len(rest) < n: break
                body, buf = rest[:n], rest[n:]
                if first.startswith(b'POST'):
                    j = b'{"code":0,"data":{"token":"tok-SECRET-123"},"message":"ok"}'
                    self.out(c, b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % len(j) + j)
                elif b'chunked' in first:
                    self.out(c, b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n5\r\n{"a":\r\n3\r\n12}\r\n0\r\n\r\n')
                elif b'/ws' in first:
                    k = [l.split(b':', 1)[1].strip() for l in head.split(b'\r\n') if l.lower().startswith(b'sec-websocket-key')][0]
                    acc = base64.b64encode(hashlib.sha1(k + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
                    self.out(c, b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + acc + b'\r\n\r\n')
                    push = V.nova_frame([(0x00102101, 0, b'{"seq":0,"sn":"TESTSN1"}'), (327936, 0, b'{"status":1}')])
                    self.out(c, ws_frame(2, push) + ws_frame(9, b''))
                    self.wsloop(c, buf); return
                else:
                    j = b'{"code":0,"data":{"mac":"02:00:00:00:51:41"}}'
                    self.out(c, b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % len(j) + j)

    def wsloop(self, c, buf):
        while True:
            try: d = c.recv(65536)
            except OSError: return
            if not d: return
            self.got += d

    def close(self):
        self.s.close()
        if self.u: self.u.close()


def http_exchange(port, ws=True):
    c = socket.create_connection((RIP, port), 3); c.settimeout(3)
    sent = b''
    def send(b):
        nonlocal sent; sent += b; c.sendall(b)
    body = b'{"username":"admin","password":"MTIzNDU2"}'
    send(b'POST /unico/v1/system/auth/login HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % len(body) + body)
    send(b'GET /unico/v1/chunked HTTP/1.1\r\nHost: x\r\nAuthorization: tok-SECRET-123\r\n\r\n')
    if ws:
        send(b'GET /unico/v1/ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n')
    got = b''; end = time.time() + 2
    while time.time() < end:
        try: d = c.recv(65536)
        except socket.timeout: break
        if not d: break
        got += d
        if (not ws and got.count(b'HTTP/1.1') >= 2 and got.endswith(b'0\r\n\r\n')) or (ws and got.endswith(b'\x89\x00')): break
    if ws:
        send(ws_frame(1, b'{"hello":"device","password":"pw123456"}', mask=b'\x11\x22\x33\x44'))
        send(ws_frame(10, b'', mask=b'\x01\x02\x03\x04'))
        time.sleep(0.2)
    c.close(); time.sleep(0.3)
    return sent, got


def t_relay_unico():
    dev = HttpDevice(18088, udp=15600)
    r = V.Relay('unico', DEV, RIP, discovery=True, disc_port=15601, target_disc_port=15600).start()
    try:
        ok(r.ports == [18088], 'Unico: port learned from the NOVA discovery answer: %s' % r.ports)
        app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); app.bind(('127.0.0.1', 0)); app.settimeout(3)
        probe = V.nova_frame([(0x00010001, 0, V.NOVA_SEARCH)], seq=77)
        app.sendto(probe, ('127.0.0.1', 15601)); d, a = app.recvfrom(4096); app.close()
        ok(d == dev.reply and a[0] == RIP, 'UCenter-style probe answered with the device’s own reply, from %s' % a[0])
        sent, got = http_exchange(18088)
        ok(dev.got == sent, 'device got exactly what the app sent (%d bytes, incl. WebSocket frames)' % len(dev.got))
        ok(got == dev.sent, 'app got exactly what the device sent (%d bytes)' % len(got))
        recs = tape_records(r, lambda rs: len([x for x in rs if x['kind'] == 'http']) >= 3)
        h = [x for x in recs if x['kind'] == 'http']
        ok(len(h) == 3 and [x['status'] for x in h] == [200, 200, 101], 'three HTTP calls paired with their answers: %s' % [(x['method'], x['url'], x['status']) for x in h])
        ok(h and h[0]['url'] == 'http://%s:18088/unico/v1/system/auth/login' % DEV, 'URL on the processor’s link')
        ok(h and h[1]['resp']['text'] == '{"a":12}', 'chunked answer put together')
        alltext = json.dumps(recs)
        ok('MTIzNDU2' not in alltext and 'tok-SECRET-123' not in alltext and 'pw123456' not in alltext, 'no login, token or password in the recording')
        w = [x for x in recs if x['kind'] == 'ws']
        ok(any(x['dir'] == 'rx' and x.get('nova') and x['nova'][1][0] == '0x%08X' % 327936 for x in w), 'WebSocket push decoded (NOVA frame, tag 327936)')
        ok(any(x['dir'] == 'tx' and x['op'] == 1 and 'hello' in x.get('text', '') for x in w), 'masked client text frame unmasked and recorded')
        ok(any(x['op'] == 9 for x in w) and any(x['op'] == 10 for x in w), 'ping / pong recorded')
    finally:
        r.stop(); dev.close()


def t_relay_hweb():
    """The H's own web page through the relay, as a browser uses it: several kept-open connections at once, compressed
    scripts, the login and the token header of every call, a write; a listen port other than the H's."""
    import gzip, http.client, http.server
    js = b'var api="/api/layer/readAllList";' * 4000; seen = []

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def log_message(self, *a): pass
        def out(self, b, ct, enc=None):
            self.send_response(200); self.send_header('Content-Type', ct); self.send_header('Content-Length', str(len(b)))
            if enc: self.send_header('Content-Encoding', enc)
            self.end_headers(); self.wfile.write(b)
        def do_GET(self):
            seen.append((self.path, self.headers.get('Host')))
            if self.path.endswith('.js'): return self.out(gzip.compress(js), 'application/javascript', 'gzip')
            self.out(b'<html><script src="/app.js"></script></html>', 'text/html')
        def do_POST(self):
            q = json.loads(self.rfile.read(int(self.headers['Content-Length']))); seen.append((self.path, q))
            if self.path == '/api/user/login': return self.out(b'{"status":0,"data":{"token":"tok-SECRET-9","userName":"bob-the-user"}}', 'application/json')
            self.out(json.dumps({'status': 0, 'msg': '', 'data': [{'layerId': 1, 'x': q.get('x', 0)}]}).encode(), 'application/json')
    srv = http.server.ThreadingHTTPServer((DEV, 0), H); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start(); dport = srv.server_address[1]
    nl = V._links(); keep = V.WEB_LISTEN; fp = V.socket.create_connection; kdp = V.DEF_PORTS
    ok(V.DEF_PORTS['hweb'] == [80, 8080], 'the H’s page (80) and its WebSocket (8080)')
    V.WEB_LISTEN = (18880, 18881); V.DEF_PORTS = dict(kdp, hweb=[80, 18082]); wsd = HttpDevice(18082)
    V.socket.create_connection = lambda addr, *a, **k: fp((DEV, dport) if tuple(addr) == (DEV, 80) else addr, *a, **k)   # the H's port 80
    r = None
    try:
        hold = socket.socket()
        if V.IS_WIN: hold.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        hold.bind((RIP, 18880)); hold.listen(1)                   # the first choice is taken (macOS: 127.0.0.1:80 is refused)
        r = V.Relay('hweb', DEV, RIP).start(); st = r.status()
        ok(r.ports == [18881, 18082] and st['url'] == 'http://%s:18881/' % RIP and not st['errors'], 'H web page: the next free port is used, the address to open says so, no error shown: %s' % st['url'])
        res = []
        def browse(n):
            c = http.client.HTTPConnection(RIP, 18881, timeout=5); tok = 'tok-SECRET-9'
            for k in range(5):
                c.request('POST', '/api/layer/readAllList', json.dumps({'deviceId': 0, 'x': n * 100 + k}), {'Content-Type': 'application/json', 'token': tok})
                x = c.getresponse(); res.append(json.loads(x.read())['data'][0]['x'] == n * 100 + k)
            c.close()
        c = http.client.HTTPConnection(RIP, 18881, timeout=5)
        c.request('GET', '/'); page = c.getresponse().read()
        c.request('GET', '/app.js', headers={'Accept-Encoding': 'gzip'}); got = c.getresponse().read()
        c.request('POST', '/api/user/login', json.dumps({'username': 'OlEjflmqZcU=', 'password': 'c2VjcmV0cHc=', 'deviceId': 0}), {'Content-Type': 'application/json'})
        tok = json.loads(c.getresponse().read())['data']['token']; c.close()
        ts = [threading.Thread(target=browse, args=(i,)) for i in range(6)]
        for t in ts: t.start()
        ok(not nl.net_yielded(DEV + ':5201', close=False), 'the page in a browser doesn’t pause Open Nova (the H serves both at once)')
        for t in ts: t.join(10)
        ok(b'app.js' in page and gzip.decompress(got) == js and tok == 'tok-SECRET-9' and len(res) == 30 and all(res), 'page, compressed script, login and 30 calls on 6 connections arrive unchanged')
        ok(seen[0][1] == '%s:18881' % RIP, 'the request is passed on as the browser sent it')
        recs = tape_records(r, lambda rs: len([x for x in rs if x['kind'] == 'http']) >= 33)
        h = [x for x in recs if x['kind'] == 'http']; alltext = json.dumps(recs)
        ok(len(h) == 33 and all(x['url'].startswith('http://%s:80/' % DEV) and x['status'] == 200 for x in h), 'all 33 calls recorded on the H’s own address, port 80')
        ok(not any(x in alltext for x in ('tok-SECRET-9', 'OlEjflmqZcU', 'c2VjcmV0cHc', 'bob-the-user')), 'no login or token in the recording')
        ok(any(x['url'].endswith('/app.js') and x['resp']['n'] for x in h) and any('"x": 503' in json.dumps(x['req']) or '\\"x\\": 503' in json.dumps(x['req']) for x in h), 'scripts and request bodies recorded')
        sent, back = http_exchange(18082)
        ok(wsd.got == sent and back == wsd.sent and any(x['kind'] == 'ws' for x in tape_records(r, lambda rs: any(x['kind'] == 'ws' for x in rs))), 'the page’s WebSocket on its own port: unchanged both ways, recorded')
        r.stop(); r2 = V.Relay('hweb', DEV, RIP).start(); ok(r2.ports == [18881, 18082], 'started again right away: the same address'); r2.stop()
        hold.close()
    finally:
        V.WEB_LISTEN = keep; V.socket.create_connection = fp; V.DEF_PORTS = kdp; wsd.close()
        if r: r.stop()
        srv.shutdown(); srv.server_close()


def t_relay_coex():
    dev = HttpDevice(18001)
    lis = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); lis.bind(('127.0.0.1', 0)); lis.settimeout(4)
    r = V.Relay('coex', DEV, RIP, ports=[18001], announce_to=[('127.0.0.1', lis.getsockname()[1])], coex_mac='02:00:00:00:51:41').start()
    try:
        d, a = lis.recvfrom(4096)
        j = json.loads(d)
        ok(a[0] == RIP and j['data'][0]['apiPort'] == '18001' and j['data'][0]['mac'] == '02:00:00:00:51:41' and j['data'][0]['authType'] == 0,
           'COEX: XCenter-style announcement from the relay address: %s' % d.decode())
        sent, got = http_exchange(18001, ws=False)
        ok(dev.got == sent and got == dev.sent and got, 'COEX: HTTP passed both ways unchanged (%d / %d bytes)' % (len(sent), len(got)))
        ok(len([x for x in tape_records(r) if x['kind'] == 'http']) == 2, 'COEX: two calls recorded')
    finally:
        r.stop(); dev.close(); lis.close()


# ------------------------------------------------------------------ relay: everything recorded whole (as wirelog does)
def http_resp(ctype, body, extra=b''):
    return b'HTTP/1.1 200 OK\r\nContent-Type: %s\r\n%sContent-Length: %d\r\n\r\n' % (ctype, extra, len(body)) + body


class BodyDevice:
    """Stand-in HTTP device for the lossless checks: answers a path from `routes` (whole response bytes), /ws with 101 and
    then only listens, /noanswer never. Keeps every byte it got and sent."""
    def __init__(self, port, routes):
        self.routes, self.got, self.sent = routes, b'', b''
        self.s = socket.socket(); self.s.bind((DEV, port)); self.s.listen(4)
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try: c, _ = self.s.accept()
            except OSError: return
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        buf, ws = b'', False
        while True:
            try: d = c.recv(1 << 20)
            except OSError: break
            if not d: break
            self.got += d
            if ws: continue
            buf += d
            while b'\r\n\r\n' in buf:
                head, rest = buf.split(b'\r\n\r\n', 1)
                n = int(([l.split(b':')[1] for l in head.split(b'\r\n') if l.lower().startswith(b'content-length')] or [b'0'])[0])
                if len(rest) < n: break
                buf = rest[n:]; path = head.split(b' ')[1].decode()
                out = b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n' if path == '/ws' else self.routes.get(path, b'')
                if out: self.sent += out; c.sendall(out)
                if path == '/ws': ws = True; break
        c.close()

    def close(self):
        self.s.close()


def side_or_inline(b):
    return wirelog.body_bytes(b)


def t_relay_lossless_http():
    big_req = b'{"password":"bigsecret9","blob":"' + b'a' * (5 * 1024 * 1024) + b'"}'
    big_resp = json.dumps({'code': 0, 'data': ''.join(chr(48 + i % 40) for i in range(5 * 1024 * 1024 + 7))}).encode()
    bin_req = bytes(range(256)) * 64 + b'\xff\xfe\x00'
    bin_resp = b'\x00\x01\xfe\xff' + bytes((i * 31 + 7) & 0xFF for i in range(70000))
    login_resp = b'{"code":0,"data":{"token":"tok-LOGIN-777","userName":"admin"}}'
    routes = {'/big': http_resp(b'application/json', big_resp), '/bin': http_resp(b'application/octet-stream', bin_resp),
              '/unico/v1/system/auth/login': http_resp(b'application/json', login_resp, b'Set-Cookie: sid=cookie-SECRET-1\r\n'),
              '/gz': http_resp(b'application/json', gzip.compress(b'{"zipped":true}'), b'Content-Encoding: gzip\r\n')}
    dev = BodyDevice(18090, routes)
    r = V.Relay('unico', DEV, RIP, ports=[18090], discovery=False).start()
    try:
        c = socket.create_connection((RIP, 18090), 3); c.settimeout(5)
        login = b'{"username":"admin","password":"hunter22"}'
        reqs = [b'POST /big HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % len(big_req) + big_req,
                b'POST /bin HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nContent-Length: %d\r\n\r\n' % len(bin_req) + bin_req,
                b'POST /unico/v1/system/auth/login HTTP/1.1\r\nHost: x\r\nCookie: sid=cookie-SECRET-0\r\nContent-Length: %d\r\n\r\n' % len(login) + login,
                b'GET /gz HTTP/1.1\r\nHost: x\r\nAuthorization: tok-HEADER-SECRET\r\n\r\n']
        sent = b''.join(reqs); c.sendall(sent)
        want = sum(len(routes[p]) for p in ('/big', '/bin', '/unico/v1/system/auth/login', '/gz'))
        got = b''; end = time.time() + 20
        while len(got) < want and time.time() < end:
            try: got += c.recv(1 << 20)
            except socket.timeout: break
        up = b'GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n\r\n'
        c.sendall(up); sent += up
        while not got.endswith(b'Connection: Upgrade\r\n\r\n') and time.time() < end:
            try: got += c.recv(65536)
            except socket.timeout: break
        time.sleep(0.3)
        ws_bin = bytes((i * 13 + 5) & 0xFF for i in range(100000))
        frames = [ws_frame(9, b'p%d' % i, mask=b'\x01\x02\x03\x04') for i in range(6)] + [ws_frame(2, ws_bin, mask=b'\x05\x06\x07\x08'),
                  ws_frame(1, b'{"cmd":"login","password":"pw-WS-555"}', mask=b'\x09\x0a\x0b\x0c')]
        for f in frames: c.sendall(f); sent += f
        time.sleep(0.3); c.close()
        c2 = socket.create_connection((RIP, 18090), 3)                       # a request the device never answers
        lone = b'POST /noanswer HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\n\r\nhello'
        c2.sendall(lone); time.sleep(0.3); c2.close(); time.sleep(1.0)
        ok(dev.got == sent + lone and got == dev.sent, 'lossless relay: both ways passed on byte for byte (%d up, %d down)' % (len(sent) + len(lone), len(got)))
        recs = tape_records(r, lambda rs: any(x['kind'] == 'http' and x['url'].endswith('/big') and (x.get('resp') or {}).get('file') for x in rs)
                            and any(x['kind'] == 'http' and x['url'].endswith('/noanswer') for x in rs), wait=15)
        h = {x['url'].split(':18090')[1]: x for x in recs if x['kind'] == 'http'}
        b = h.get('/big', {})
        day = time.strftime('%Y-%m-%d') + '/bodies/'
        ok(b.get('req', {}).get('file', '').startswith(day) and b.get('resp', {}).get('file', '').startswith(day),
           'a 5 MB body each way goes to a side file under <day>/bodies/ (%s, %s)' % (b.get('req', {}).get('file'), b.get('resp', {}).get('file')))
        ok(b and side_or_inline(b['resp']) == big_resp and b['resp']['n'] == len(big_resp), 'the big answer is in its side file byte for byte (%d bytes)' % len(big_resp))
        ok(b and side_or_inline(b['req']) == big_req.replace(b'bigsecret9', b'<hidden>'), 'the big request too, byte for byte, with only its password masked')
        bi = h.get('/bin', {})
        ok(bi.get('req', {}).get('b64') and side_or_inline(bi['req']) == bin_req and side_or_inline(bi.get('resp')) == bin_resp,
           'binary bodies are kept as base64 and come back whole (%d / %d bytes)' % (len(bin_req), len(bin_resp)))
        ok(h.get('/gz', {}).get('resp', {}).get('text') == '{"zipped":true}' and h['/gz']['resp'].get('gzip'), 'a gzipped answer is recorded unpacked (its wire size in "gzip")')
        lg = h.get('/unico/v1/system/auth/login', {})
        ok('"username":"<hidden>"' in lg.get('req', {}).get('text', '') and '"password":"<hidden>"' in lg.get('req', {}).get('text', '')
           and '"token":"<hidden>"' in lg.get('resp', {}).get('text', ''), 'login: user name, password and the token answered are masked')
        ok(lg.get('reqh', {}).get('Cookie') == '<hidden>' and lg.get('resph', {}).get('Set-Cookie') == '<hidden>' and h.get('/gz', {}).get('reqh', {}).get('Authorization') == '<hidden>'
           and h.get('/big', {}).get('reqh', {}).get('Content-Type') == 'application/json', 'headers recorded both ways, cookie / authorization masked')
        na = h.get('/noanswer', {})
        ok(na.get('status') is None and 'no answer' in na.get('error', '') and na.get('req', {}).get('text') == 'hello', 'a request that never got an answer is recorded when the connection closes')
        w = [x for x in recs if x['kind'] == 'ws' and x['dir'] == 'tx']
        ok(len([x for x in w if x['op'] == 9]) == 6, 'every ping recorded (%d of 6), not only the first few' % len([x for x in w if x['op'] == 9]))
        wb = [x for x in w if x['op'] == 2]
        ok(wb and wb[0]['n'] == len(ws_bin) and side_or_inline(wb[0].get('data')) == ws_bin, 'a 100 KB binary WebSocket frame is recorded whole (base64)')
        ok(any(x['op'] == 1 and '"password":"<hidden>"' in x.get('text', '') for x in w), 'a WebSocket text frame with a password: masked')
        alltext = json.dumps(recs) + ''.join(side_or_inline(x[k]).decode('latin1') for x in recs if x['kind'] == 'http' for k in ('req', 'resp') if x.get(k))
        gone = [s for s in ('hunter22', 'tok-LOGIN-777', 'bigsecret9', 'cookie-SECRET', 'tok-HEADER-SECRET', 'pw-WS-555') if s in alltext]
        ok(not gone, 'no password, token, cookie or login anywhere in the recording or its side files%s' % (': ' + ', '.join(gone) if gone else ''))
    finally:
        r.stop(); dev.close()


def t_relay_lossless_lct():
    big = b'rpProMI:' + b'x' * 60000 + b'H_SUB_CARD@^^@5233'          # a 60 KB discovery answer
    dev = TgDevice(13810, [5233]); dev.text = big
    r = V.Relay('lct', DEV, RIP, discovery=True, disc_port=13811, target_disc_port=13810).start()
    try:
        ok(r.ports == [5233], 'LCT: the port learned from a 60 KB discovery answer')
        app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); app.bind(('127.0.0.1', 0)); app.settimeout(3)
        app.sendto(b'rqProMI:', ('127.0.0.1', 13811)); d, _ = app.recvfrom(65535); app.close()
        ok(d == big, 'the vendor app got the 60 KB answer unchanged')
        stray = bytes(i % 50 + 1 for i in range(5000))                    # no 55 AA / AA 55 in it
        tail = tg_frame(9, 0x02000001, b'\x01')[:10]                         # a frame cut off by the close
        c = socket.create_connection((RIP, 5233), 3); c.settimeout(3)
        c.sendall(stray + tg_frame(1, 0x00000002, op=0)); time.sleep(0.3); c.sendall(tail); time.sleep(0.3); c.close()
        recs = tape_records(r, lambda rs: any(x['kind'] == 'junk' and 'closed' in x.get('note', '') for x in rs))
        u = [x for x in recs if x['kind'] == 'udp' and x['dir'] == 'rx']
        ok(len(u) >= 2 and all(bytes.fromhex(x['hex']) == big and x['n'] == len(big) and len(x.get('text', '')) == len(big) for x in u),
           'every 60 KB discovery answer recorded whole (%d of them: hex and text)' % len(u))
        j = [x for x in recs if x['kind'] == 'junk']
        ok(any(bytes.fromhex(x['hex']) == stray and x['n'] == 5000 for x in j), 'stray TCP bytes recorded whole (5000, not the first 512)')
        ok(any(bytes.fromhex(x['hex']) == tail and 'closed' in x.get('note', '') for x in j), 'bytes left when the connection closed are recorded too')
        ok(dev.got == stray + tg_frame(1, 0x00000002, op=0) + tail, 'LCT: the processor got every byte unchanged')
    finally:
        r.stop(); dev.close()


def t_relay_live():
    """NovaLCT through the relay sets brightness on the receiving cards: the app's live feedback (tools/livestate.py) has
    it at once, and the bytes still pass unchanged."""
    import livestate
    livestate.reset()
    dev = TgDevice(13820, [5234])
    r = V.Relay('lct', DEV, RIP, discovery=True, disc_port=13821, target_disc_port=13820).start()
    try:
        c = socket.create_connection((RIP, 5234), 3); c.settimeout(3)
        w = tg_frame(5, 0x02000001, b'\xD9', dev=1)                        # receiving cards: brightness 217 = 85 %
        c.sendall(w[:9]); time.sleep(0.05); c.sendall(w[9:])
        end = time.time() + 3
        while livestate.get(DEV) is None and time.time() < end: time.sleep(0.05)
        s = livestate.get(DEV)
        ok(s is not None and s['brightness'] == round(217 / 255, 3) and s['how'] == 'set' and 'relay' in s['by'] and s['raw'][1] == 217,
           'relay: NovaLCT\'s brightness write is the live state at once (%s)' % s)
        end = time.time() + 3
        while dev.got != w and time.time() < end: time.sleep(0.05)
        ok(dev.got == w, 'relay: the processor still got the write unchanged')
        c.close()
    finally:
        r.stop(); dev.close()


def t_relay_refusals():
    for kind, tgt, ip, why in (('nova', DEV, RIP, 'kind'), ('lct', '', RIP, 'address'), ('lct', RIP, RIP, 'address'), ('lct', DEV, '0.0.0.0', 'one address')):
        r = V.relay_start({'kind': kind, 'target': tgt, 'relayIp': ip})
        ok(not r['ok'] and why in r['error'], 'refused: %s %r via %r (%s)' % (kind, tgt, ip, r['error']))
    st = V.relay_status()
    ok(st['ok'] and st['relays'] == [], 'nothing left running')


# ------------------------------------------------------------------ relay as a USB / COM bridge (stand-in link, no hardware)
class LinkBusy(Exception):
    pass


class FakeLinks:
    """Stand-in for novalink's link layer: open_link -> a handle like PooledLink (tag, raw, read-less, close), close_links.
    The controller behind it answers every request AA 55 with the LINK's serial (the link renumbers, as PooledLink.raw),
    ModelID 0x6101 (NovaPro HD) at 0x00000002; `silent` addresses never answer (raw -> None), `busy` ones raise LinkBusy
    (an Open Nova Send holds the device). fail: opening fails with that text (NovaLCT holds the device)."""
    def __init__(self, fail=None, silent=(), busy=(), location='1-3'):
        self.fail, self.silent, self.busy, self.loc = fail, set(silent), set(busy), location
        self.got, self.opened, self.closed, self.cleared, self.serial, self.bad = [], [], 0, [], 0, []
        self.holds = []   # (exclusive name / 'shared', guest text) as the bridge takes and gives the link
        self.lock = threading.Lock()

    def open_link(self, host, port=None, timeout=3.0, wait=20.0, exclusive=None):
        if self.fail: raise OSError(self.fail)
        self.opened.append(host); return FakeHandle(self, host)

    def close_links(self, idle=0.0, key=None, why='closed'):
        self.cleared.append((key, why)); return [key]


class FakeHandle:
    def __init__(self, L, host):
        self.L = L; self.tag = 'usb:0483:5720@' + L.loc if host == 'usb:' else host

    def raw(self, frame, timeout=None):
        L = self.L
        if frame[:2] != b'\x55\xAA' or struct.unpack_from('<H', frame, len(frame) - 2)[0] != (0x5555 + sum(frame[2:-2])) & 0xFFFF: L.bad.append(frame)
        with L.lock:
            L.serial = (L.serial + 1) & 0xFF; f = bytearray(frame); f[3] = L.serial
            struct.pack_into('<H', f, len(f) - 2, (0x5555 + sum(f[2:-2])) & 0xFFFF); L.got.append(bytes(f))
        addr = struct.unpack_from('<I', frame, 12)[0]
        if addr in L.busy: raise LinkBusy('busy: a send is running on %s' % self.tag)
        if addr in L.silent: time.sleep(timeout or 0.1); return None
        data = (b'\x01\x61' if addr == 2 else bytes(range(struct.unpack_from('<H', frame, 16)[0]))) if frame[10] == 0 else b''
        return tg_frame(L.serial, addr, data, reply=True)

    guest = ''

    def exclusive(self, name, wait=None): self.L.holds.append((name, self.guest)); return self

    def shared(self): self.L.holds.append(('shared', self.guest))

    def close(self): self.L.closed += 1


def t_bridge_parts():
    ok([V.bridge_target(x) for x in ('USB', 'usb:', 'usb:0483:5720@1-3', 'COM7', 'serial:COM3@1048576', '/dev/cu.usbserial-1', '192.168.0.10', '')] ==
       ['usb:', 'usb:', 'usb:0483:5720@1-3', 'serial:COM7', 'serial:COM3@1048576', 'serial:/dev/cu.usbserial-1', None, None], 'bridge targets: USB / COMx / serial: / /dev/… (an IP is not one)')
    ok(V.model_name(0x6101) == 'NovaPro HD' and V.model_name(0x7B4A) and V.model_name(0x1234) == '', 'model names from the app’s own table (hwsend.js): 0x6101 = NovaPro HD')
    a = V.lct_answer('NovaPro HD (USB via Open Nova relay)')
    ok(a == b'rpProMI:NovaPro HD (USB via Open Nova relay)' and V.ports_from_reply('lct', a) == [5200], 'made discovery answer: rpProMI:<name>, one link on 5200 (no H_SUB_CARD)')
    ok(V.ports_from_reply('lct', V.lct_answer('H_SUB_CARD@^^@5201 ü')) == [5200], 'a name can never smuggle H_SUB_CARD ports or non-ASCII in')
    q = V.lct_read(0, 0, 2, 2)
    ok(wirelog.decode(q) and wirelog.decode(q)[0]['kind'] == 'req' and q == tg_frame(0, 2, op=0), 'Open Nova’s own ModelID read is a proper request frame')
    r = V.relay_start({'kind': 'unico', 'target': 'usb:'})
    ok(not r['ok'] and 'NovaLCT only' in r['error'], 'USB / COM only for the NovaLCT relay: %s' % r.get('error'))
    keep = V._links
    class NL:
        @staticmethod
        def serial_ports(): return [{'name': 'COM7', 'label': 'COM7', 'driver': 'Silabser'}]
        @staticmethod
        def usb_devices(): return [{'host': 'usb:0483:5720@1-3', 'label': 'USB 1-3', 'location': '1-3'}], ''
    V._links = lambda: NL
    try: t = V.handle('/api/hw/vendor/relay-targets', {})
    finally: V._links = keep
    ok(t['ok'] and [x['host'] for x in t['usb']] == ['usb:0483:5720@1-3'] and [x['host'] for x in t['ports']] == ['serial:COM7'], 'relay-targets: USB devices and COM ports for the window: %s' % t)


def t_bridge_usb():
    L = FakeLinks(silent={0x0A000000}, busy={0x0B000000})
    r = V.BridgeRelay('usb:', RIP, ports=[5241], disc_port=13821, reply_wait=0.4, links=L).start()
    try:
        ok(L.opened[0] == 'usb:' and r.key == 'usb:0483:5720@1-3' and r.status()['held'], 'the device is opened (and held) at start, by the link layer’s own target: %s' % r.key)
        ok(r.model_id == 0x6101 and r.model == 'NovaPro HD', 'ModelID read over the link at start: 0x%04X %s' % (r.model_id or 0, r.model))
        app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); app.bind(('127.0.0.1', 0)); app.settimeout(3)
        app.sendto(b'rqProMI:', ('127.0.0.1', 13821)); d, a = app.recvfrom(4096); app.close()
        ok(d == b'rpProMI:NovaPro HD (USB via Open Nova relay)' and a[0] == RIP, 'NovaLCT’s search answered by the relay itself, from %s: %r' % (a[0], d))
        S = [0x31, 0x32, 0x33, 0x34, 0x35]
        frames = [tg_frame(S[0], 0x00000002, op=0), tg_frame(S[1], 0x02000001, b'\xFF\x00'), tg_frame(S[2], 0x0A000000, op=0),
                  tg_frame(S[3], 0x0B000000, op=0), tg_frame(S[4], 0x00000010, op=0)]
        blob = frames[0] + b'\x00\x13\x37' + frames[1] + tg_frame(0x77, 0x2, b'\x01\x02', reply=True) + frames[2] + frames[3] + frames[4]
        c = socket.create_connection((RIP, 5241), 3); c.settimeout(4)
        for a_, b_ in ((0, 5), (5, 23), (23, 24), (24, 41), (41, 77), (77, len(blob))):   # split anywhere
            c.sendall(blob[a_:b_]); time.sleep(0.03)
        want = [tg_frame(S[0], 2, b'\x01\x61', reply=True), tg_frame(S[1], 0x02000001, reply=True), tg_frame(S[4], 0x10, bytes(range(2)), reply=True)]
        got = b''; end = time.time() + 6
        while len(got) < sum(map(len, want)) and time.time() < end:
            try: got += c.recv(65536)
            except socket.timeout: break
        ok(got == b''.join(want), 'NovaLCT got the replies in its order, with its own serial numbers (%d bytes; none for the silent / refused ones)' % len(got))
        sent = L.got[1:]                                                  # the first one was Open Nova's own ModelID read
        ok(not L.bad, 'only whole, well-summed request frames reached the link')
        addrs = [struct.unpack_from('<I', x, 12)[0] for x in sent]
        ok(addrs == [2, 0x02000001, 0x0A000000, 0x0B000000, 0x10], 'the controller got the 5 requests, in order, nothing else (no junk): %s' % ['0x%X' % x for x in addrs])
        ok([x[3] for x in sent] == [2, 3, 4, 5, 6] and all(bytes(x[:3]) + bytes(x[4:-2]) == bytes(f[:3]) + bytes(f[4:-2]) for x, f in zip(sent, frames)),
           'each request went over unchanged but for the link’s own serial number')
        ok(r.has and L.holds[:1] == [('NovaLCT through the bridge', '')] and 'Open Nova leaves it alone' in r.keeper.guest,
           'NovaLCT connected: the keeper takes the device exclusively as a guest hold (Open Nova’s own requests refused meanwhile)')
        c.close()
        end = time.time() + 3
        while r.has and time.time() < end: time.sleep(0.02)
        ok(not r.has and L.holds[-1][0] == 'shared' and r.keeper.guest == '', 'NovaLCT disconnected: shared again, the guest text cleared')
        recs = tape_records(r, lambda rs: any(x['kind'] == 'conn' and x.get('event') == 'close' for x in rs))
        tg = [x for x in recs if x['kind'] == 'tg' and not x.get('note')]
        ok(len([x for x in tg if x['dir'] == 'tx']) == 5 and len([x for x in tg if x['dir'] == 'rx']) == 3, 'recorded 5 requests and 3 replies (as NovaLCT saw them)')
        ok(all(x.get('rtt') is not None for x in tg if x['dir'] == 'rx') and [x['d']['serial'] for x in tg if x['dir'] == 'rx'] == [S[0], S[1], S[4]], 'replies recorded with NovaLCT’s serials and round-trip times')
        own = [x for x in recs if x['kind'] == 'tg' and 'own ask' in x.get('note', '')]
        ok(len(own) == 2 and own[1]['dir'] == 'rx', 'Open Nova’s own ModelID read recorded, marked as its own')
        j = [x for x in recs if x['kind'] == 'junk']
        ok(any(x['hex'] == '001337' and 'not sent over USB' in x['note'] for x in j), 'stray bytes recorded as junk, marked not sent')
        ok(any('reply-type' in x['note'] for x in j), 'a reply-type frame from NovaLCT recorded, not sent')
        e = [x for x in recs if x['kind'] == 'err']
        ok(any('no reply over USB within 0.4 s' in x['error'] and 'req' in x for x in e), 'a reply timeout recorded with its request')
        ok(any('LinkBusy' in x['error'] for x in e) and r.status()['refused'] == 1, 'a request refused while an Open Nova Send holds the device: recorded, counted')
        u = [x for x in recs if x['kind'] == 'udp' and x['dir'] == 'rx']
        ok(u and u[0].get('made') == 'relay' and 'made by the relay' in u[0]['note'] and u[0]['text'].startswith('rpProMI:NovaPro HD'), 'the made discovery answer recorded, marked as made by the relay')
        ok(any(x['kind'] == 'conn' and x['event'] == 'open' and 'over USB' in x.get('via', '') for x in recs), 'connection recorded with the bridge path')
        loaded = wirelog.load(V._rel(r.tape.files[0]))
        ok(len(loaded) >= len(recs) - 1 and wirelog.to_pcap(loaded)[:4] == b'\xd4\xc3\xb2\xa1', 'the bridge recording opens in Diagnostics and exports to Wireshark')
        st = r.status()
        ok(st['bridge'] == 'USB' and st['frames'] == 3 and st['timeouts'] == 1 and st['up'] == len(blob) and st['answers'] == 1 and st['device'] == r.key,
           'status: %s' % {k: st[k] for k in ('bridge', 'frames', 'timeouts', 'refused', 'up', 'down', 'answers', 'device', 'model')})
    finally:
        r.stop()
    ok(L.closed >= 1 and L.cleared == [('usb:0483:5720@1-3', 'the vendor relay stopped')] and not r.status()['held'], 'stopped: the keeper (NovaLCT’s frames went over its hold) let go, the device closed for NovaLCT')


def t_bridge_more():
    L = FakeLinks(fail='USB claim interface 0: LIBUSB_ERROR_BUSY (another program has it: close NovaLCT / VMP)')
    try: V.BridgeRelay('usb:', RIP, ports=[5242], discovery=False, links=L).start(); ok(False, 'a device held elsewhere must not start')
    except OSError as e:
        ok('close NovaLCT, start the relay, then open NovaLCT again' in str(e) and 'LIBUSB_ERROR_BUSY' in str(e), 'held by NovaLCT: plain refusal: %s' % e)
    try: socket.create_connection((RIP, 5242), 0.5).close(); ok(False, 'nothing listens after a refused start')
    except OSError: ok(True, 'nothing listens after a refused start')
    L = FakeLinks()
    r = V.BridgeRelay('COM7', RIP, ports=[5243], discovery=False, reply_wait=0.3, links=L).start()
    try:
        ok(r.key == 'serial:COM7' and r.via == 'the COM port', 'a COM port target: serial:COM7')
        c = socket.create_connection((RIP, 5243), 3); c.settimeout(3)
        many = [tg_frame(0x40 + i, 0x02000000 + i, bytes([i]) * (i + 1)) for i in range(8)]
        c.sendall(b''.join(many))                                      # several requests in a row, in one TCP write
        want = b''.join(tg_frame(0x40 + i, 0x02000000 + i, reply=True) for i in range(8))
        got = b''; end = time.time() + 4
        while len(got) < len(want) and time.time() < end:
            try: got += c.recv(65536)
            except socket.timeout: break
        c.close()
        ok(got == want, 'COM: 8 requests in one write, 8 replies in order (%d bytes)' % len(got))
        ok([struct.unpack_from('<I', x, 12)[0] for x in L.got[1:]] == [0x02000000 + i for i in range(8)], 'COM: the controller got them in NovaLCT’s order')
    finally:
        r.stop()


class HoldLinks(FakeLinks):
    """An Open Nova Send holds the controller: the first `refuse` tries to have it alone fail."""
    refuse, took = 1, []

    def open_link(self, host, port=None, timeout=3.0, wait=20.0, exclusive=None):
        h = FakeLinks.open_link(self, host); L = self; take = h.exclusive
        def exclusive(name, wait=None):
            L.took.append(wait)
            if L.refuse: L.refuse -= 1; raise LinkBusy('busy: a send is running on usb')
            return take(name, wait)
        h.exclusive = exclusive; return h


def t_tape_trouble():
    """The recording can't be written / its next file can't be opened: NovaLCT's bytes go on, its hold ends when it leaves."""
    keep = V.TAPE_ROTATE
    real = V.Tape._open
    def noopen(self):
        if self.part > 1: raise OSError(28, 'No space left on device')
        return real(self)
    dev = TgDevice(13830, [5235]); nl = V._links()
    r = V.Relay('lct', DEV, RIP, ports=[5235], discovery=False).start(); L = HoldLinks(); L.refuse = 0
    b = V.BridgeRelay('usb:', RIP, ports=[5245], discovery=False, reply_wait=0.4, links=L).start()
    try:
        V.Tape._open, V.TAPE_ROTATE = noopen, 1500
        w = [tg_frame(i, 0x02000001, bytes([i]), dev=1) for i in range(12)]
        for name, port, rel in (('relay', 5235, r), ('USB bridge', 5245, b)):
            c = socket.create_connection((RIP, port), 3); c.settimeout(3); got = b''
            for x in w:
                c.sendall(x); end = time.time() + 3; n = len(got) + 20
                while len(got) < n and time.time() < end:
                    try: d = c.recv(65536)
                    except OSError: break
                    if not d: break
                    got += d
            ok(len(got) == 20 * len(w), '%s: the recording\'s next file can\'t be opened: NovaLCT still gets all %d answers (%d bytes)' % (name, len(w), len(got)))
            s = rel.status()
            ok(s['counts'].get('write_error') and s['full'] is False and len(s['files']) == 1, '%s: the status counts it; the file there goes on (%s)' % (name, s['counts'].get('write_error')))
            c.close()
        end = time.time() + 14                                        # (the processor side gets 10 s to finish)
        while (nl.net_yielded(DEV + ':5235', close=False) or b.has) and time.time() < end: time.sleep(0.05)
        ok(not nl.net_yielded(DEV + ':5235', close=False) and not b.has, 'NovaLCT gone: Open Nova isn\'t kept away any longer (relay, bridge)')
        recs = tape_records(r)
        ok(len([x for x in recs if x['kind'] == 'tg' and x['dir'] == 'tx']) == len(w), 'all of it is in the recording that was open')
    finally:
        V.Tape._open, V.TAPE_ROTATE = real, keep
        r.stop(); b.stop(); dev.close()
    t = V.Tape('lct', 'trouble')
    class Full:
        def write(self, x=''): raise OSError(28, 'No space left on device')
        flush = close = write
    fh, t.fh = t.fh, Full(); t.rec('mark', text='x'); w = t.werr; t.fh = fh
    t.rec('mark', text='half a pair \ud83d'); t.rec('mark', text='after')
    ok('No space' in w and t.werr == '', 'a full disk: werr says so until writing works again')
    t.close(); t.fh = fh; t.rec('mark', text='x'); t.fh = Full(); t.close()
    with open(t.files[0], encoding='utf-8') as f: ok([json.loads(x)['text'] for x in f] == ['half a pair \ud83d', 'after'], 'half a surrogate pair is written escaped; a closed file raises nothing')


def t_relay_stop_connecting():
    """Stop while the relay is still connecting to the processor: nothing goes through afterwards, no hold stays."""
    dev = TgDevice(13831, [5236]); nl = V._links(); real = V.socket.create_connection; at, go = threading.Event(), threading.Event()
    r = V.Relay('lct', DEV, RIP, ports=[5236], discovery=False).start()
    def slow(addr, *a, **k):
        if addr[0] != DEV: return real(addr, *a, **k)
        s = real(addr, *a, **k); at.set(); go.wait(5); return s
    V.socket.create_connection = slow
    try:
        c = real((RIP, 5236), 3); c.settimeout(2); at.wait(3)
        r.stop(); go.set(); time.sleep(0.3)
        try: c.sendall(tg_frame(1, 2, op=0)); d = c.recv(100)
        except OSError: d = b''
        ok(d == b'' and dev.got == b'', 'stopped while connecting: not one byte goes through')
        end = time.time() + 3
        while nl.net_yielded(DEV + ':5236', close=False) and time.time() < end: time.sleep(0.05)
        ok(not nl.net_yielded(DEV + ':5236', close=False) and r.status()['clients'] == 0 and not r.conns, 'and Open Nova may use the processor again')
        c.close()
    finally:
        V.socket.create_connection = real; go.set(); r.stop(); dev.close()


def t_bridge_hold_later():
    """NovaLCT connects through the bridge while an Open Nova Send runs: it gets the controller to itself once that ends."""
    L = HoldLinks(); L.refuse, L.took = 2, []
    r = V.BridgeRelay('usb:', RIP, ports=[5246], discovery=False, reply_wait=0.4, links=L).start()
    try:
        c = socket.create_connection((RIP, 5246), 3); c.settimeout(3)
        for i in (1, 2, 3): c.sendall(tg_frame(i, 0x02000001, b'\x01'))
        got = b''; end = time.time() + 5
        while len(got) < 40 and time.time() < end: got += c.recv(100)
        ok(r.has and len(L.took) == 3 and max(L.took) <= 5, 'refused twice, then had: NovaLCT\'s next request tries again (waits %s s)' % L.took)
        ok([got[3], got[23]] == [2, 3] and r.status()['refused'] == 1 and len(L.got) == 3, 'the request during the Send isn\'t passed on, the next ones are answered')
        errs = [x for x in tape_records(r) if x['kind'] == 'err' and 'given to NovaLCT alone' in x['error']]
        ok(len(errs) == 1, 'said once in the recording')
        c.close(); end = time.time() + 3
        while r.has and time.time() < end: time.sleep(0.02)
        ok(not r.has, 'NovaLCT gone: shared again')
        # Stop doesn't wait for a hold that is still being waited for
        L.refuse = 0; wait, slow = threading.Event(), L
        k = r.keeper; k.exclusive = lambda name, wait_=None, **kw: (wait.wait(4), k)[1]
        c = socket.create_connection((RIP, 5246), 3); time.sleep(0.2); t0 = time.time(); r.stop(); dt = time.time() - t0
        wait.set(); time.sleep(0.2)
        ok(dt < 2 and not r.has, 'Stop while the hold is being waited for: at once (%.1f s), nothing held after it' % dt)
        c.close()
    finally: r.stop()


def t_report():
    md = '\n'.join(V.report_md({'apps': [{'name': 'NovaLCT', 'version': '5.9.2', 'running': [1], 'service': '', 'talksTo': ['192.168.0.10:5200'], 'listens': []}],
                                 'capture': {'wireshark': '', 'dumpcap': '', 'tcpdump': '', 'npcap': {'installed': False}}, 'note': ''}))
    ok('## NovaStar apps on this computer' in md and '| NovaLCT | 5.9.2 | yes (PID 1) | 192.168.0.10:5200 |' in md and 'vendor/captures/' in md, 'REPORT.md section')


for t in (t_parsing, t_scrub, t_logs, t_generic_detect, t_generic_logs, t_import, t_dumpcap, t_relay_lct, t_relay_unico, t_relay_hweb, t_relay_coex, t_relay_lossless_http, t_relay_lossless_lct, t_relay_live,
          t_relay_refusals, t_bridge_parts, t_bridge_usb, t_bridge_more, t_tape_trouble, t_relay_stop_connecting, t_bridge_hold_later, t_report):
    try: t()
    except Exception as e:  # noqa: BLE001
        import traceback; traceback.print_exc(); ok(False, '%s raised %s: %s' % (t.__name__, type(e).__name__, e))
print('\n%d failed' % len(fails) if fails else '\nall passed')
sys.exit(1 if fails else 0)
