"""test_mvr_relay.py - app/serve.py's /api/mvr/flv (app-mvr.js "Relay"; user, 2026-12-31: Safari on a Mac refused every
straight connection from the page to the H's MVR card): the card's HTTP-FLV stream passed on as it comes, probe=1 says
whether the card answers and why not, only cards on the local network, only the app's own page. A stand-in card on this
computer (allowed for the test only, OPENNOVA_TEST_MVR_LOOPBACK=1). Stdlib only, never app/data.
    python -I tools/test_mvr_relay.py      (exit code 0 = all passed)
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app')
fails = []


def ok(cond, what, *more):
    print(('PASS ' if cond else 'FAIL ') + what + ('' if cond or not more else '  %r' % (more,)))
    if not cond: fails.append(what)


FLV = b'FLV\x01\x01\x00\x00\x00\x09\x00\x00\x00\x00' + bytes(range(256)) * 40
seen = []


PAGE = b'<html><script src="./js/app.123.js"></script></html>'
APPJS = b'var a=1;function mvr(h){return "ws://"+h+":8000/echo/"+s+".flv"}var z=2;'


class Card(BaseHTTPRequestHandler):   # a stand-in ZLMediaKit: /echo/stream.live.flv streams, chunked; anything else 404
    protocol_version = 'HTTP/1.1'
    def log_message(self, *a): pass
    def do_GET(self):
        seen.append(self.path)
        if self.path in ('/', '/js/app.123.js'):   # and a stand-in H web page, for Find the stream
            b = PAGE if self.path == '/' else APPJS; self.send_response(200); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b); return
        if self.path != '/echo/stream.live.flv':
            b = b'resource not found'; self.send_response(404); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b); return
        self.send_response(200); self.send_header('Content-Type', 'video/x-flv'); self.send_header('Transfer-Encoding', 'chunked'); self.end_headers()
        for i in range(0, len(FLV), 1000):
            part = FLV[i:i + 1000]; self.wfile.write(b'%x\r\n' % len(part) + part + b'\r\n')
        self.wfile.write(b'0\r\n\r\n')


card = ThreadingHTTPServer(('127.0.0.1', 0), Card); cport = card.server_address[1]
card.handle_error = lambda *a: None   # a probe hangs up mid-stream: not an error here
threading.Thread(target=card.serve_forever, daemon=True).start()


def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


def start(loopback):
    port, data = free_port(), tempfile.mkdtemp(prefix='opennova_mvr_test_')
    env = dict(os.environ, OPENNOVA_TEST_MVR_LOOPBACK='1' if loopback else '')
    p = subprocess.Popen([sys.executable, '-I', os.path.join(APP, 'serve.py'), str(port), '--local-only', '--data-dir', data, '--helper-port', '1'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    base = 'http://127.0.0.1:%d/' % port
    for _ in range(150):
        try: urllib.request.urlopen(base + 'api/projects', timeout=2).read(); break
        except urllib.error.HTTPError: break
        except (urllib.error.URLError, OSError): time.sleep(0.1)
    return p, base


def get(base, path, headers=None):
    r = urllib.request.Request(base + path, headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=10) as res: return res.status, dict(res.headers), res.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


p, base = start(True)
try:
    q = 'host=127.0.0.1&port=%d&app=echo&stream=stream.live' % cport
    st, h, b = get(base, 'api/mvr/flv?probe=1&' + q)
    ok(st == 200 and json.loads(b) == {'ok': True, 'type': 'video/x-flv'}, 'probe: the card answers -> ok', st, b[:200])
    st, h, b = get(base, 'api/mvr/flv?' + q)
    ok(st == 200 and b == FLV and h.get('Content-Type') == 'video/x-flv', 'the stream is passed on byte for byte (chunked from the card)', st, len(b))
    st, h, b = get(base, 'api/mvr/flv?probe=1&host=127.0.0.1&port=%d&app=echo&stream=nope.live' % cport)
    j = json.loads(b)
    ok(st == 200 and not j['ok'] and 'HTTP 404' in j['error'] and '/echo/nope.live.flv' in j['error'], 'probe: a wrong stream name says HTTP 404 and the path', j)
    dead = free_port()
    st, h, b = get(base, 'api/mvr/flv?probe=1&host=127.0.0.1&port=%d&app=echo&stream=stream.live' % dead)
    j = json.loads(b)
    ok(not j['ok'] and 'didn' in j['error'] and str(dead) in j['error'], 'probe: a card that doesn’t answer says so, with the address', j)
    st, h, b = get(base, 'api/mvr/flv?' + q.replace('stream.live', '..%2Fx'))
    ok(st == 400, 'a stream name with a path in it is refused', st)
    st, h, b = get(base, 'api/mvr/flv?' + q, {'Origin': 'http://example.invalid'})
    ok(st == 403, 'another site’s page is refused', st)
    for host in ('8.8.8.8', 'example.com'):
        st, h, b = get(base, 'api/mvr/flv?probe=1&host=%s&port=80&app=echo&stream=stream.live' % host)
        ok(not json.loads(b)['ok'], 'only a card on the local network: %s refused' % host, b[:120])
    st, h, b = get(base, 'api/mvr/find?mvr=127.0.0.1&h=127.0.0.1&app=echo&stream=stream.live&ports=%d&webport=%d' % (cport, cport))
    j = json.loads(b)
    ok(j['ok'] and j['found'] == ['http://127.0.0.1:%d/echo/stream.live.flv' % cport] and any('Connection' in x['result'] or 'Error' in x['result'] or 'HTTP' in x['result'] for x in j['tried']),
       'Find the stream: tries the usual ports and finds the one that streams', j.get('found'), len(j.get('tried', [])))
    ok(any(':8000/echo/' in x and 'app.123.js' in x for x in j['hints']), 'Find the stream: reads the H web page’s scripts for the stream address they build', j.get('hints'))
    st, h, b = get(base, 'api/mvr/find?mvr=8.8.8.8&h=example.com&app=echo&stream=stream.live')
    ok(st == 400, 'Find the stream: nothing off the local network', st)
finally:
    p.kill(); p.wait()
p, base = start(False)
try:
    st, h, b = get(base, 'api/mvr/flv?probe=1&host=127.0.0.1&port=%d&app=echo&stream=stream.live' % cport)
    ok(not json.loads(b)['ok'], 'outside the test this computer itself is refused (not a proxy to local services)', b[:120])
finally:
    p.kill(); p.wait()
ok(seen.count('/echo/stream.live.flv') == 3 and '/echo/nope.live.flv' in seen, 'the card was only asked for what the page asked', seen)
card.shutdown()
print('All passed' if not fails else '%d FAILED' % len(fails))
sys.exit(1 if fails else 0)
