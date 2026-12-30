"""fake_hweb.py - a stand-in for an H series' web API (tools/hweb.py), for tests and for trying Open Nova without an H.
Answers what Open Nova reads, shaped like an H2 / H5 (web UI V2.2.0.1): /api/user/login (user name
and password in the web page's DES form), /api/main/initStatus, /api/output/readAllList, and a few more the web page reads
(screens, inputs, network settings) for the tests of hwebmap; any other call or a missing / wrong token -> status 1.
GET serves a small made-up web page (PAGE): a script with a list of lazily loaded parts as webpack writes it, styles, a
source map, names that must never be asked for; like the H, any unknown address gets the page itself. Stdlib only.

    python fake_hweb.py [--bind 127.0.0.1] [--port 18080] [--model 29963] [--cards 1:0x7B46,2:0x7B48] [--password test1234]
--model = mainModelId (29965 H2, 29963 H5); --cards = slot:ModelID of each LED output card (an HDMI output card is added
in the next slot). The user is "admin". Point the helper at it with OPENNOVA_HWEB_PORT=<port> (hweb.PORT).
"""
import gzip
import json
import os
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hweb   # noqa: E402  (web_cipher)


# Made up for the tests: nothing of it is from an H. The calls are named the ways scripts name them.
_CALLS = ['screen/writeHdr', 'screen/readDetail', 'layer/addLayer', 'layer/writeWindow', 'preset/play', 'preset/readList', 'device/restart', 'device/writeIp',
          'output/writeTestPattern', 'fakeThing/writeWidget'] + ['filler/readPart%s' % c for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwx']
PAGE = {
    '/': ('text/html', '<!DOCTYPE html><html><head><link href=/css/app.11aa22bb.css rel=stylesheet><link rel=icon href=/favicon.ico></head><body><div id=app></div>'
          '<script src="/js/chunk-vendors.0a0b0c0d.js"></script><script src="/js/app.95aa0011.js"></script><script src="http://10.20.30.99/js/elsewhere.js"></script>'
          '<script src="/api/device/restart.js"></script><a href="/Settings/Reset">x</a></body></html>'),
    '/js/app.95aa0011.js': ('application/javascript', 'function u(e){return r.p+"js/"+({about:"about"}[e]||e)+"."+{about:"00ff00ff","chunk-1a2b3c4d":"deadbeef","chunk-gone":"01010101"}[e]+".js"}'
                            'var c={"chunk-1a2b3c4d":1};l.href="css/"+({about:"about"}[e]||e)+"."+{about:"31d6cfe0","chunk-1a2b3c4d":"feedf00d"}[e]+".css";'
                            'var routes=[{path:"/Login"},{path:"/Edit"},{path:"/Settings/EDID"}];var s=new WebSocket("ws://"+h+":8080/");var x="ws://10.20.30.40:7999/configVideo";'
                            'var lang="/lang/en.json",bad="/api/export/all.json",up="../../etc/hosts.json";post("/api/main/initStatus",{deviceId:0});\n//# sourceMappingURL=app.95aa0011.js.map'),
    '/js/app.95aa0011.js.map': ('application/json', '{"version":3,"sources":["src/api.js"],"sourcesContent":["request({url: \'/api/ndi/list\'})"]}'),
    '/js/chunk-vendors.0a0b0c0d.js': ('application/javascript', 'var Vue=1;' * 400),
    '/js/about.00ff00ff.js': ('application/javascript', 'x.post("/api/main/softwareVersion",{})'),
    '/js/chunk-1a2b3c4d.deadbeef.js': ('application/javascript', ';'.join(
        ('a.request({url:"/%s",method:"post"})' if i % 3 == 0 else 'b.post(`${base}/api/%s`,d)' if i % 3 == 1 else 'c({url:"/api/%s"})') % x for i, x in enumerate(_CALLS))),
    '/css/app.11aa22bb.css': ('text/css', '@import url("/css/base.css");body{margin:0}'),
    '/css/base.css': ('text/css', 'a{color:red}'),
    '/css/chunk-1a2b3c4d.feedf00d.css': ('text/css', 'b{color:blue}'),
    '/lang/en.json': ('application/json', '{"save":"Save"}'),
}


class FakeH:
    def __init__(self, model=29963, cards=((1, 0x7B46),), user='admin', password='test1234'):
        self.brightness = {}   # screenId -> brightness 0-100 (readList)
        self.model, self.cards, self.tokens, self.logins = model, list(cards), set(), 0
        self.gets, self.posts, self.page = [], [], dict(PAGE)
        self.fail = {}         # path -> the status it answers instead (with a good token)
        self.login_status = 0  # another one: every login is answered with it
        self.cred = (hweb.web_cipher(user), hweb.web_cipher(password))

    def answer(self, path, body, token):
        if path == '/api/user/login':
            if self.login_status: return {'status': self.login_status, 'msg': 'made to fail', 'data': None}
            if body.get('username') != self.cred[0]: return {'status': 101, 'msg': 'no user', 'data': None}
            if body.get('password') != self.cred[1]: return {'status': 102, 'msg': 'wrong password', 'data': None}
            t = uuid.uuid4().hex * 3; self.tokens.add(t); self.logins += 1
            return {'status': 0, 'msg': 'Success', 'data': {'token': t, 'userName': 'admin', 'isAdmin': 1, 'deviceId': 0}}
        if token not in self.tokens: return {'status': 1, 'msg': 'token invalid', 'data': None}
        if path in self.fail: return {'status': self.fail[path], 'msg': 'made to fail', 'data': None}
        if path == '/api/main/initStatus':
            return {'status': 0, 'msg': 'Success', 'data': {'mainModelId': self.model, 'hwVersion': 'V2.2.0.1', 'softwareVersion': '2.2.0.1',
                                                          'initStatus': 1, 'initDetail': {'rate': 100}}}
        if path == '/api/output/readAllList':
            out, oid = [], 0
            for slot, mid in self.cards:
                for i in range(4):
                    out.append({'outputId': oid, 'slotId': slot, 'interfaceId': i, 'modelId': mid, 'cardCategory': 1, 'name': 'output %d-%d' % (slot + 1, i + 1),
                                'isSubcardSupportDynamicSubpixel': 1 if mid == 0x7B46 else 0, 'dynamicSubpixelMode': 0}); oid += 1
            last = max([s for s, _ in self.cards] or [0]) + 1
            out.append({'outputId': oid, 'slotId': last, 'interfaceId': 0, 'modelId': 31553, 'cardCategory': 7, 'name': 'output %d-1' % (last + 1),
                        'isSubcardSupportDynamicSubpixel': 0, 'dynamicSubpixelMode': 0})
            return {'status': 0, 'msg': 'Success', 'data': out}
        if path == '/api/screen/readList':   # the shape a real H2 gave (tester PC 2026-12-18): a list, the name in general
            return {'status': 0, 'msg': 'Success', 'data': [
                {'screenId': 0, 'deviceId': 0, 'general': {'name': 'Main Wall Secret Show', 'createTime': '1791745093.006259'}, 'brightness': self.brightness.get(0, 85),
                 'screenBrightness': self.brightness.get(0, 85), 'gamma': 1.0, 'Ftb': {'enable': 0}, 'Freeze': {'enable': 0}},
                {'screenId': 3, 'deviceId': 0, 'general': {'name': 'Side', 'createTime': '1791745100.0'}, 'brightness': self.brightness.get(3, 40),
                 'screenBrightness': self.brightness.get(3, 40), 'gamma': 1.0, 'Ftb': {'enable': 0}, 'Freeze': {'enable': 0}}]}
        if path == '/api/device/readIp':
            return {'status': 0, 'msg': 'Success', 'data': {'deviceId': 0, 'dhcp': 0, 'ip': {'ip0': 10, 'ip1': 20, 'ip2': 30, 'ip3': 77}, 'mac': '02:00:00:AA:BB:CC', 'sn': 'SN55501234567'}}
        if path in ('/api/layer/writeWindow', '/api/layer/addLayer', '/api/preset/play', '/api/screen/writeHdr', '/api/fakeThing/writeWidget'): return {'status': 0, 'msg': 'Success', 'data': {'id': 1}}
        return {'status': 1, 'msg': 'not in the fake', 'data': None}


def serve(fake, bind='127.0.0.1', port=0):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            p = self.path; fake.gets.append(p); ct, t = fake.page.get(p) or fake.page['/']          # an unknown address: the page itself, as the H does
            if ct.isdigit(): return self.redirect(int(ct), t)
            b = t.encode(); z = 'gzip' in (self.headers.get('Accept-Encoding') or '') and len(b) > 2000
            if z: b = gzip.compress(b)
            self.send_response(200); self.send_header('Content-Type', ct); self.send_header('Set-Cookie', 'sid=cookie-secret-1')
            if z: self.send_header('Content-Encoding', 'gzip')
            self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

        def redirect(self, code, to):
            self.send_response(code); self.send_header('Location', to); self.send_header('Content-Length', '0'); self.end_headers()

        def do_POST(self):
            fake.posts.append(self.path)
            try: body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
            except ValueError: body = {}
            b = json.dumps(fake.answer(self.path, body, self.headers.get('token') or '')).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

        def log_message(self, *a): pass
    srv = ThreadingHTTPServer((bind, port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main(argv):
    a = dict(zip(argv[0::2], argv[1::2]))
    cards = [(int(x.split(':')[0]), int(x.split(':')[1], 0)) for x in a.get('--cards', '1:0x7B46').split(',') if x]
    f = FakeH(int(a.get('--model', 29963)), cards, password=a.get('--password', 'test1234'))
    srv = serve(f, a.get('--bind', '127.0.0.1'), int(a.get('--port', 18080)))
    print('fake H web API on http://%s:%d (model %d, LED cards %s)' % (srv.server_address[0], srv.server_address[1], f.model, cards)); sys.stdout.flush()
    try: threading.Event().wait()
    except KeyboardInterrupt: pass
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
