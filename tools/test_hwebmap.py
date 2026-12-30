"""Tests for hwebmap.py (which functions of the H's web page the recordings hold), against recordings made here and the
stand-in H (fake_hweb.py); nothing goes to real hardware.   python -I -X utf8 tools/test_hwebmap.py   (exit 0 = all passed)
"""
import gzip
import http.client
import json
import os
import re
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix='opennova_hwebmap_test_')
os.environ['OPENNOVA_DIAG'] = DIAG = os.path.join(TMP, 'diagnostics')
os.environ['OPENNOVA_CONFIG_DIR'] = os.path.join(TMP, 'cfg')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_hweb   # noqa: E402
import hweb        # noqa: E402
import hwebmap     # noqa: E402
import wirelog     # noqa: E402

fails = []
IP, IP2 = '10.20.30.40', '10.20.30.41'


def ok(cond, what):
    print(('PASS ' if cond else 'FAIL ') + what)
    if not cond: fails.append(what)


# ---------------------------------------------------------------- the map itself
M = hwebmap.load_map(); E = M['endpoints']; paths = [e['path'] for e in E if e['path']]
ok(len(E) >= 200 and len(paths) == len(set(paths)), 'the map: %d functions, %d with an address, none twice' % (len(E), len(paths)))
ok(all(e['name'] and e['where'] and e['area'] in M['areas'] and e['confidence'] in M['confidence'] and isinstance(e['write'], bool) and (e['write'] or not e['dangerous']) for e in E), 'every entry: name, area, where, how sure, reads / changes / danger')
ok(all(re.match(r'^/api/\w+(/\w+)+$', p) for p in paths) and all(bool(e['path']) != bool(e.get('match')) for e in E), 'an address, or a pattern to recognise it by, never both')
bad = [p for p in paths for e in E if e['path'] == p and not e['write'] and hwebmap.classify(p)[0]]
ok(not bad, 'what the map calls reading is also read by its name (%s)' % bad)
bad = [e['path'] for e in E if e['path'] and e['dangerous'] and not hwebmap.classify(e['path'])[1] and e['path'] != '/api/user/forgetSetPwd']
ok(not bad, 'what the map calls dangerous is recognised by its name too (%s)' % bad)
ok([hwebmap.classify('/api/' + p) for p in ('device/restart', 'system/factoryReset', 'upgrade/uploadFile', 'device/writeIp', 'device/importConfig', 'zz/fooBar', 'log/pageList', 'screen/writeHdr')]
   == [(True, True)] * 5 + [(True, False), (False, False), (True, False)], 'a call nobody knows: danger and changes by its name, a change when in doubt')

# ---------------------------------------------------------------- no recordings at all
r = hwebmap.coverage([])
ok(r['ok'] and r['seen'] == 0 and r['total'] == len(E) == len(r['unseen']) and r['unknown'] == [] and r['md'].startswith('# '), 'no recordings: ok, 0 seen, the whole list unseen')
ok(all(set(u) == {'area', 'name', 'path', 'write', 'dangerous', 'where'} for u in r['unseen']), 'the fields of an unseen function')
ix = {a: i for i, a in enumerate(M['areas'])}; k = [(ix[u['area']], u['dangerous'], u['write']) for u in r['unseen']]
ok(k == sorted(k), 'unseen: by area, what only reads first, dangerous last')
ok(hwebmap.recordings(os.path.join(TMP, 'nothing')) == [] and hwebmap.coverage([os.path.join(TMP, 'nothing')])['seen'] == 0, 'a folder that isn’t there')

# ---------------------------------------------------------------- recordings: a capture, the relay's, the recorder's own
SECRETS = ['tok-SECRET-1', 'Main Wall Secret Show', 'SN55501234567', '02:00:00:AA:BB:CC', 'Camera Lobby', 'operator7', 'hunter2hunter2', '555-0100']


def http_rec(seq, link, path, req, resp, ref='/Edit', method='POST', status=200, **f):
    b = lambda o: o if o is None or isinstance(o, dict) and ('same' in o or 'text' in o or 'b64' in o or 'file' in o) and 'n' in o else {'n': 1, 'text': json.dumps(o)}
    r = {'seq': seq, 't': 1000.0 + seq, 'kind': 'http', 'link': link, 'cli': '10.20.30.5:5000', 'method': method, 'url': 'http://%s%s' % (link, path), 'req': b(req), 'status': status, 'resp': b(resp),
         'ms': 1, 'imported': True, 'reqh': {'token': '<hidden>', 'Referer': 'http://%s%s' % (link.split(':')[0], ref)} if ref else {'n': 2, 'same': seq - 1}}
    r.update(f); return r


def env(d, status=0): return {'status': status, 'msg': 'Success', 'data': d}


def write(rel, recs, gz=False):
    p = os.path.join(DIAG, *rel.split('/')); os.makedirs(os.path.dirname(p), exist_ok=True)
    b = ''.join(json.dumps(x, ensure_ascii=False, separators=(',', ':')) + '\n' for x in recs).encode('utf-8')
    with (gzip.open if gz else open)(p, 'wb') as f: f.write(b)
    return p


DAY = '2026-12-17'
side = os.path.join(DIAG, DAY, 'bodies', 'big_1_resp.bin'); os.makedirs(os.path.dirname(side))
with open(side, 'wb') as fh: fh.write(json.dumps(env({'deviceId': 0, 'inputs': [{'inputId': i, 'general': {'name': 'Camera Lobby', 'colorDepth': i % 3}} for i in range(50)]})).encode())
L = IP + ':80'
cap = [
    {'seq': 1, 't': 1.0, 'kind': 'mark', 'text': 'Record now'},
    http_rec(2, L, '/api/main/initStatus', {'deviceId': 0}, env({'mainModelId': 29965, 'hwVersion': 'V2.2.0.1', 'softwareVersion': '2.2.0.1', 'port': 8080}), '/Login'),
    http_rec(3, L, '/api/screen/readList', {'deviceId': 0}, env({'deviceId': 0, 'screens': [{'screenId': 0, 'name': 'Main Wall Secret Show'}, {'screenId': 4, 'name': 'B'}]})),
    http_rec(4, L, '/api/screen/readList', {'n': 14, 'same': 3}, {'n': 90, 'same': 3}, ref=None),
    http_rec(5, L, '/api/input/readList', {'deviceId': 0}, {'n': os.path.getsize(side), 'file': DAY + '/bodies/big_1_resp.bin', 'sha256': 'x', 'text': '{"status":0,"da', 'preview': True}),
    http_rec(6, L, '/api/device/readIp', {'deviceId': 0}, env({'ip': {'ip0': 10, 'ip3': 77}, 'sn': 'SN55501234567', 'mac': '02:00:00:AA:BB:CC', 'map': {'10.20.30.77': 1, 'Camera Lobby': 2}}), '/Settings/Communication'),
    http_rec(7, L, '/api/user/login', {'username': 'operator7', 'password': 'hunter2hunter2', 'deviceId': 0}, env({'token': 'tok-SECRET-1', 'phone': '555-0100'}), '/Login'),
    http_rec(8, L, '/api/bkg/upload/12', {'n': 99, 'text': '--x\r\nContent-Disposition: form-data; name="file"; filename="Camera Lobby.png"\r\n\r\nabc\r\n--x\r\nContent-Disposition: form-data; name="deviceId"\r\n\r\n0'}, env({'id': 3})),
    http_rec(9, L, '/api/layer/writeWindow', {'deviceId': 0, 'layerId': 2, 'x': -5, 'y': 100, 'live': True}, env(None)),
    http_rec(10, L, '/api/preset/play', {'deviceId': 0, 'presetId': 9}, env(None, 411)),
    http_rec(11, L, '/js/app.1.js', None, None, method='GET'), http_rec(12, L, '/nomarkdata/logo', None, None, method='GET'),
    {'seq': 13, 't': 9.0, 'kind': 'ws', 'link': IP + ':8080', 'dir': 'tx', 'op': 1, 'n': 9, 'imported': True, 'text': 'heartbeat'},
    {'seq': 14, 't': 9.1, 'kind': 'ws', 'link': IP + ':8080', 'dir': 'rx', 'op': 1, 'n': 60, 'imported': True, 'text': json.dumps({'cmd': 'W0605', 'screenId': 1, 'name': 'Main Wall Secret Show'})},
    {'seq': 15, 't': 9.2, 'kind': 'ws', 'link': IP + ':8080', 'dir': 'rx', 'op': 10, 'n': 0, 'imported': True},
    http_rec(16, '10.20.30.50:8001', '/api/v1/screen', None, {'code': 0, 'data': {}}), http_rec(17, '10.20.30.51:8088', '/unico/v1/node/detail', None, {'code': 0}),
    http_rec(18, '10.20.30.52:8050', '/api/layer/add', {'name': 'x'}, {'id': 1})]
C1 = write(DAY + '/vendor/captures/101010_hweb.nwl', cap)
relay = [http_rec(1, L, '/api/layer/addLayer', {'deviceId': 0, 'layerId': 7}, env({'id': 7})), http_rec(2, L, '/api/screen/writeHdr', {'deviceId': 0, 'hdrEn': 1}, env(None), '/Screen'),
         http_rec(3, L, '/api/screen/readList', {'deviceId': 0}, env({'screens': []})), http_rec(4, L, '/api/fakeThing/writeWidget', {'deviceId': 0}, env(None), '/Settings/EDID')]
for x in relay: x.pop('imported')
C2 = write(DAY + '/vendor/relay/111111_hweb_%s.nwl' % IP, relay)
C3 = write('2026-12-16/20261216-090000_1.nwl.gz', [http_rec(1, IP2 + ':80', '/api/main/initStatus', {'deviceId': 0}, env({'mainModelId': 29963, 'softwareVersion': '2.1.0.0'})) for _ in (1, 2)], gz=True)

rec = hwebmap.recordings(DIAG)
ok(set(rec) == {C1, C2, C3} and rec[-1] == C3, 'recordings(): captures, relay, then the recorder’s own days (gzipped too)')
r = hwebmap.coverage(rec); un = {u['path']: u for u in r['unseen'] if u['path']}; unn = {u['name'] for u in r['unseen']}
ok(r['host'] == IP and r['model'] == 'H2' and r['version'] == '2.2.0.1' and len(r['machines']) == 2, 'model and version of the H recorded last, and that there were two')
ok(not set(un) & {'/api/main/initStatus', '/api/screen/readList', '/api/input/readList', '/api/device/readIp', '/api/user/login', '/api/layer/writeWindow', '/api/preset/play'} and '/api/layer/clear' in un, 'recorded calls are seen, the others aren’t')
ok('Add a layer' not in unn and '/api/layer/create' not in un, 'the same function under another name counts (addLayer for create)')
ok('Set HDR' not in unn, 'a function whose address wasn’t known is recognised when its call appears')
ok([u['path'] for u in r['unknown']] == ['/api/bkg/upload/{n}', '/api/fakeThing/writeWidget', '/api/layer/addLayer', '/api/screen/writeHdr'], 'unknown: every recorded call the map lacks (%s)' % [u['path'] for u in r['unknown']])
ok(r['unknown'][1]['where'] == 'Settings ▸ EDID management' and r['unknown'][1]['write'], 'with the page it was used on')
ok(r['seen'] + len(r['unseen']) == r['total'] and r['total'] == len(E) + 2, 'the total: the map and the two calls it didn’t have')
ok(not any(m['host'] in ('10.20.30.50', '10.20.30.51', '10.20.30.52') for m in r['machines']), 'COEX, Unico and another program’s /api addresses aren’t taken for an H')
ok([(s['port'], s['sent'], s['received'], s['messages']) for s in r['sockets']] == [(8080, 1, 1, ['rx cmd W0605'])], 'the WebSocket: what came and how often')
ok(hwebmap.coverage(rec, host=IP2)['seen'] == 1, 'host= counts one H only')

m = hwebmap.merged(rec); by = {e['path']: e for e in m['endpoints']}; blob = json.dumps(m, ensure_ascii=False) + r['md']
s = by['/api/screen/readList']['seen']
ok(s['count'] == 3 and s['pages'] == {'/Edit': 3} and s['status'] == {0: 3}, 'counted over captures and relay; a body or header set written once still counts (%s)' % s['pages'])
ok(s['answer']['screens'][0]['screenId'] == 'int 0, 4' and s['answer']['screens'][0]['name'] == 'str 1-21 (text)', 'an answer’s shape: types, the numbers, how long a text is')
ok(by['/api/input/readList']['seen']['answer']['inputs'][0]['inputId'] == 'int 0-49' and by['/api/input/readList']['seen']['answer']['inputs'][0]['general']['colorDepth'] == 'int 0, 1, 2', 'an answer kept in a side file is read; many numbers become a range')
ok(by['/api/device/readIp']['seen']['answer']['ip']['ip0'] == 'int (hidden)' and set(by['/api/device/readIp']['seen']['answer']['map']) == {'<key>'}, 'numbers of an address, and names used as keys, are masked')
ok(by['/api/bkg/upload/{n}']['seen']['upload'] == {'file': 'a file (.png)', 'deviceId': 'a field'}, 'an upload: its fields, not the file')
ok(by['/api/preset/play']['seen']['status'] == {411: 1} and by['/api/layer/writeWindow']['seen']['request']['x'] == 'int -5', 'a refused call counts and says so')
ok(m['sockets']['8080']['messages']['rx cmd W0605']['shape']['cmd'] == 'str W0605', 'a message’s command name is kept')
ok('80 /nomarkdata/logo' in m['otherAddresses'] and not any('app.1.js' in k for k in m['otherAddresses']), 'other addresses the page uses (files left out)')
ok(not [x for x in SECRETS if x in blob] and not re.search(r'10\.20\.30\.\d', blob), 'no name, serial number, address, login or token in the map or the checklist')

# a recording still being written: only its new lines are read, nothing counts twice
with open(C2, 'ab') as f: f.write(json.dumps(http_rec(5, L, '/api/layer/freeze', {'layerId': 1}, env(None)), separators=(',', ':')).encode()); f.flush()
ok('/api/layer/freeze' in {u['path'] for u in hwebmap.coverage(rec)['unseen']}, 'a line not finished yet waits')
with open(C2, 'ab') as f: f.write(b'\n')
r3 = hwebmap.coverage(rec)
ok('/api/layer/freeze' not in {u['path'] for u in r3['unseen']} and r3['calls'] == r['calls'] + 1, 'the finished line counts, the others aren’t counted again')
ok(hwebmap.coverage([DIAG])['calls'] == r3['calls'] == hwebmap.coverage([os.path.join(DIAG, DAY), C1, C3])['calls'], 'folders and files together: each recording once')
ok('layer' in hwebmap.coverage([C1])['md'].lower() and hwebmap.coverage(C1)['seen'] >= 7, 'one file alone, as a list or by name')

# ---------------------------------------------------------------- the page's own files
x = hwebmap.extract('a({url:"/screen/readList"});k.post("/user/logout");q(`/api/${m}`);t="/api/v1/old/x";import("./views/a/b");path:"/Edit";z="input/file.js";w="layer/thing";n=`${p}://${h}/api/ndi/list`')
ok(x['api'] == ['/api/ndi/list', '/api/screen/readList', '/api/user/logout'] and '/Edit' in x['routes'], 'extract: full, relative and built addresses; other words aren’t calls (%s)' % x['api'])
fake = fake_hweb.FakeH(model=29965, password='test1234'); srv = fake_hweb.serve(fake); hweb.PORT = srv.server_address[1]
ok(hweb.login('127.0.0.1', 'admin', 'test1234')['ok'], 'the stand-in H answers')
p = hweb.pages('127.0.0.1'); WEB = os.path.join(DIAG, *p['dir'].split('/'))
rec = hwebmap.recordings(DIAG)
ok(p['ok'] and rec[0] == WEB and p['endpoints'] >= hwebmap.PAGE_MIN, 'recordings(): the saved page comes first')
r = hwebmap.coverage(rec); un = {u['path'] for u in r['unseen']}
ok(r['page'] and r['page']['version'] == '2.2.0.1' and r['page']['complete'], 'the page’s files are used')
ok('/api/bkg/delete' not in un and '`/api/bkg/delete`' in r['md'] and '/api/bkg/delete' in hwebmap.merged(rec)['notInThisFirmware'], 'expected calls this firmware doesn’t name leave the list, and are told')
ok('/api/role/menu/data/all' in un and '/api/user/updatePwd' in un, 'calls known for certain stay')
ok('/api/device/restart' in un and [u for u in r['unseen'] if u['path'] == '/api/device/restart'][0]['name'] == 'Restart the H', 'a function without a known address gets it from the page’s files')
ok(any(u['path'] == '/api/filler/readPartA' and u['name'] == 'Filler: read part a' and not u['write'] for u in r['unseen']), 'calls nobody described are listed with a name made from the address')
ok('Set HDR' not in {u['name'] for u in r['unseen']} and r['seen'] + len(r['unseen']) == r['total'], 'recordings and page files together')
bare = os.path.join(TMP, 'bare'); os.makedirs(bare)
with open(os.path.join(bare, 'app.js'), 'w', encoding='utf-8') as f: f.write('p({url:"/api/zoo/writeThing"})')
b = hwebmap.coverage([bare])
ok(b['page']['endpoints'] == 1 and not b['page']['complete'] and b['total'] == len(E) + 1, 'a page saved by hand works too; one this small doesn’t rule anything out')

# a page really used: the stand-in called as a browser does, recorded by the recorder, counted by coverage
c = http.client.HTTPConnection('127.0.0.1', hweb.PORT, timeout=5); tok = next(iter(fake.tokens))
for q, body in (('/api/screen/readList', {'deviceId': 0}), ('/api/device/readIp', {'deviceId': 0}), ('/api/screen/writeHdr', {'deviceId': 0, 'hdrEn': 1})):
    raw = json.dumps(body).encode(); h = {'Content-Type': 'application/json', 'token': tok, 'Referer': 'http://127.0.0.1/Screen'}
    c.request('POST', q, raw, h); a = c.getresponse(); wirelog.http('POST', 'http://127.0.0.1:%d%s' % (hweb.PORT, q), raw, a.status, a.read(), 1, None, h, dict(a.getheaders()))
c.close()
r = hwebmap.coverage(hwebmap.recordings(DIAG), host='127.0.0.1'); blob = json.dumps(hwebmap.merged(hwebmap.recordings(DIAG), host='127.0.0.1')) + r['md']
ok(r['model'] == 'H2' and not {'/api/screen/readList', '/api/device/readIp', '/api/screen/writeHdr', '/api/output/readAllList'} & {u['path'] for u in r['unseen']}, 'end to end: used, recorded, counted')
ok(not [x for x in SECRETS + [tok] if x in blob] and '127.0.0.1' not in blob, 'and masked')

# ---------------------------------------------------------------- the command line writes only where it is told
out = os.path.join(TMP, 'out'); before = {f: os.path.getmtime(os.path.join(HERE, f)) for f in os.listdir(HERE)}
import contextlib   # noqa: E402
import io           # noqa: E402
with contextlib.redirect_stdout(io.StringIO()) as t: rc = hwebmap.main([DIAG, '--out', out])
ok(rc == 0 and sorted(os.listdir(out)) == ['H_WEB_H2_2.2.0.1.json', 'H_WEB_H2_2.2.0.1.md'], '--out: the map and the checklist (%s)' % sorted(os.listdir(out)))
ok(json.load(open(os.path.join(out, 'H_WEB_H2_2.2.0.1.json'), encoding='utf-8'))['model'] == 'H2' and b'\r' not in open(os.path.join(out, 'H_WEB_H2_2.2.0.1.md'), 'rb').read(), 'both can be read, LF only')
ok(before == {f: os.path.getmtime(os.path.join(HERE, f)) for f in before if os.path.exists(os.path.join(HERE, f))}, 'nothing in tools/ changes')

# ---------------------------------------------------------------- speed: 120 MB, mostly other traffic
big = os.path.join(TMP, 'big.nwl'); other = (json.dumps({'seq': 1, 't': 1.0, 'kind': 'tg', 'link': '10.20.30.9:5200', 'dir': 'tx', 'hex': '55aa' * 200}, separators=(',', ':')) + '\n').encode() * 500
poll = ''.join(json.dumps(http_rec(i, L, '/api/device/readDetail', {'deviceId': 0}, env({'slotList': [{'slotId': n, 'temp': 30 + i % 9} for n in range(20)]}))) + '\n' for i in range(40)).encode()
with open(big, 'wb') as f:
    while f.tell() < 120 << 20: f.write(other); f.write(poll)
t0 = time.time(); r = hwebmap.coverage([big]); t1 = time.time(); hwebmap.coverage([big]); t2 = time.time()
ok(r['seen'] == 1 and t1 - t0 < 15 and t2 - t1 < 0.5, '120 MB in %.1f s, again in %.3f s' % (t1 - t0, t2 - t1))
os.remove(big)

srv.shutdown()
print('\n%d failed' % len(fails) if fails else '\nAll passed')
sys.exit(1 if fails else 0)
