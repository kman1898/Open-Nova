// app-mvr.js - the H series MVR (preview) card's monitoring streams (user, 2026-12-30, confirmed live on their H: the MVR card
// runs ZLMediaKit and serves ws://<mvr>:8000/echo/stream.live.flv, also stream0.live). Two places show them:
//   - the MVR tab: one stream at a time, large, with a tab per stream (user: "We will have a MVR tab");
//   - the Monitor tab's cabinet map, Live view on: the screen output stream under the cabinets of the H's screen, which are
//     then drawn as status outlines over the picture (user: "the ability to switch on live view and will show the screen
//     output from the mvr").
// The browser plays a stream straight from the MVR card (Open Nova's helper isn't in the way): WebRTC first where the card
// allows it (ZLMediaKit /index/api/webrtc, sub-second, every browser), else WS-FLV with flv.js (app/vendor/flv.min.js,
// Apache-2.0, loaded only when needed; Safari on a Mac too), else the same stream as HTTP-FLV relayed by Open Nova's own
// server (app/serve.py /api/mvr/flv: for a browser that won't reach the card itself), else native HLS (iPhone). flv.js plays a cached GOP at 1x and
// stays that far behind, so a latency chaser seeks to the live edge and nudges the rate (about 1.1x). A player runs only
// while its view is shown. Settings (MVR card address, port, app, stream names, which one is the screen output, target lag)
// are kept per browser: they belong to the site, not the project. Read-only: it only receives video.
// Owns: MVR_DEFAULT, mvr, mvrCfg, mvrSaveCfg, mvrUrls, mvrFind, mvrPlayer, mvrFlvLib, renderMvr, mvrTabHtml, mvrTabDraw, mvrLivePlace,
// mvrLiveScreen, mvrLiveStatus, bindMvr.
// Depends on: app-core (P, ui, $, esc, toast), app-log (log), app-online (olIsH), app-health (hlt), all at run time.
// Classic script, not an ES module (see app-core.js); every top-level name is a shared global.
'use strict';

var MVR_DEFAULT = { port: 8000, app: 'echo', streams: ['stream.live', 'stream0.live'], screen: 0, target: 0.6 };
var mvr = { tab: 0, fill: false, setup: false, big: null, live: null, lib: null };   // big: the MVR tab's player, live: the map's

// ------------------------------------------------------------------ settings (this browser)
function mvrCfg() {
  var c = null;
  try { c = JSON.parse(localStorage.getItem('opennova.mvr') || 'null'); } catch (e) { c = null; }
  c = Object.assign({}, MVR_DEFAULT, c || {});
  if (!c.host) {   // an MVR card found on the network (app-online.js olTarget nonLed), else the first H's address + 1 (the user's H: .10, its MVR card: .11)
    var fm = ((typeof hw !== 'undefined' && hw.found) || []).filter(function (x) { return x && x.ip && typeof olTarget === 'function' && olTarget(x).nonLed; })[0];
    var h = (P.devices || []).filter(function (d) { return typeof olIsH === 'function' && olIsH(d); })[0], m = h && /^(\d+\.\d+\.\d+\.)(\d+)$/.exec(h.hw.host);
    c.host = fm ? String(fm.ip) : m ? m[1] + Math.min(254, +m[2] + 1) : '';
  }
  if (!Array.isArray(c.streams) || !c.streams.length) c.streams = MVR_DEFAULT.streams.slice();
  c.screen = Math.max(0, Math.min(c.streams.length - 1, +c.screen || 0));
  return c;
}
function mvrSaveCfg(c) { try { localStorage.setItem('opennova.mvr', JSON.stringify(c)); } catch (e) { /* private mode: this session only */ } }
function mvrUrls(c, s) {
  var base = c.host + ':' + c.port + '/' + String(c.app).split('/').map(encodeURIComponent).join('/') + '/' + encodeURIComponent(s);
  return { ws: 'ws://' + base + '.flv', hls: 'http://' + base + '/hls.m3u8',
    rtc: 'http://' + c.host + ':' + c.port + '/index/api/webrtc?app=' + encodeURIComponent(c.app) + '&stream=' + encodeURIComponent(s) + '&type=play' };
}
var mvrSafari = function () { return /^((?!chrome|android|crios|fxios|edg).)*safari/i.test(navigator.userAgent); };

// flv.js, loaded the first time it's needed (it stays out of the page otherwise)
function mvrFlvLib() {
  if (window.flvjs) return Promise.resolve(window.flvjs);
  return mvr.lib || (mvr.lib = new Promise(function (ok, no) {
    var sc = document.createElement('script'); sc.src = 'vendor/flv.min.js';
    sc.onload = function () { window.flvjs ? ok(window.flvjs) : no(new Error('flv.js didn’t load')); };
    sc.onerror = function () { mvr.lib = null; no(new Error('flv.js is missing (app/vendor/flv.min.js)')); };
    document.head.appendChild(sc);
  }));
}

// ------------------------------------------------------------------ one player
// video() -> the <video> to play into; status(state, text, why) for its pill. p.play(stream) tries the transports best first;
// a failure moves on, the last one retries with a growing wait (2, 4, 8 … 15 s); p.stop() ends it (no retry left running).
function mvrPlayer(name, video, status) {
  var p = { name: name, on: false, stream: '', kind: '', state: 'idle', text: 'off', why: '', gen: 0, tries: 0, timer: null, chase: null, flv: null, pc: null };
  var say = function (state, text, why) { p.state = state; p.text = text; if (why != null) p.why = why; status(state, text, p.why || ''); };
  p.stop = function () {
    p.gen++; p.on = false; clearTimeout(p.timer); clearInterval(p.chase); p.chase = null;
    if (p.flv) { try { p.flv.pause(); p.flv.unload(); p.flv.detachMediaElement(); p.flv.destroy(); } catch (e) { /* already gone */ } p.flv = null; }
    if (p.pc) { try { p.pc.close(); } catch (e) { /* closed */ } p.pc = null; }
    var v = video();
    if (v) { v.onerror = null; try { v.pause(); } catch (e) { /* none */ } v.removeAttribute('src'); v.srcObject = null; try { v.load(); } catch (e) { /* none */ } }
    p.kind = ''; say('idle', 'off', '');
  };
  var retry = function (why) {
    if (!p.on) return;
    var g = p.gen, wait = Math.min(15, Math.pow(2, Math.min(4, ++p.tries)));
    say('bad', 'no stream — again in ' + wait + ' s', why || '');
    if (p.tries === 1 || p.tries % 5 === 0) log('mvr_error', { view: name, stream: p.stream, error: why, tries: p.tries });
    clearTimeout(p.timer); p.timer = setTimeout(function () { if (g === p.gen && p.on) p.play(p.stream, true); }, wait * 1000);
  };
  var chase = function (v, target) {   // stay near the live edge: a hard seek when far behind, about 1.1x while a little behind
    clearInterval(p.chase);
    p.chase = setInterval(function () {
      if (!v.buffered.length) return;
      var end = v.buffered.end(v.buffered.length - 1), lag = end - v.currentTime;
      if (lag > target + 1.5) v.currentTime = Math.max(0, end - target);
      else v.playbackRate = lag > target + 0.15 ? 1.1 : 1;
      if (p.state === 'live') say('live', p.kind + (v.videoWidth ? ' · ' + v.videoWidth + '×' + v.videoHeight : '') + ' · ' + lag.toFixed(1) + ' s behind');
    }, 500);
  };
  p.play = function (stream, again) {
    var tries = again ? p.tries : 0;
    p.stop(); p.on = true; p.tries = tries; p.stream = stream;
    var g = p.gen, c = mvrCfg(), u = mvrUrls(c, stream), v = video();
    if (!v || !c.host) { say('bad', 'set the MVR card’s address (MVR tab ▸ Setup)', ''); return; }
    var alive = function () { return g === p.gen && p.on; };
    var cur = '', waiting = null, errs = [];
    var playing = function (kind) {
      if (!alive()) return;
      p.kind = kind; p.tries = 0;
      say('live', kind + (v.videoWidth ? ' · ' + v.videoWidth + '×' + v.videoHeight : ''), '');
      log('mvr_playing', { view: name, transport: kind, stream: stream, w: v.videoWidth, h: v.videoHeight });
    };
    // a transport has ms to show a picture; failed(why) ends the wait early (before a picture) or retries (after one)
    var waitPlay = function (kind, ms) {
      return new Promise(function (ok, no) {
        var done = function () { clearTimeout(t); v.removeEventListener('playing', on); waiting = null; };
        var t = setTimeout(function () { done(); no(new Error(kind + ': no picture within ' + ms / 1000 + ' s')); }, ms);
        var on = function () { done(); playing(kind); ok(); };
        waiting = function (why) { done(); no(new Error(why)); };
        v.addEventListener('playing', on);
      });
    };
    var failed = function (why) { if (!alive()) return; if (waiting) waiting(why); else if (p.kind) retry(why); };
    v.onerror = function () { if (alive() && v.error && (cur === 'HLS' || p.kind)) failed((p.kind || cur) + ': ' + (v.error.message || 'error ' + v.error.code)); };
    var tryRtc = function () {
      if (typeof RTCPeerConnection !== 'function') return Promise.reject(new Error('no WebRTC here'));
      say('wait', 'WebRTC…');
      var pc = p.pc = new RTCPeerConnection({ iceServers: [] });
      pc.onconnectionstatechange = function () { if (pc === p.pc && /failed|disconnected|closed/.test(pc.connectionState)) failed('WebRTC: ' + pc.connectionState); };
      pc.addTransceiver('video', { direction: 'recvonly' }); pc.addTransceiver('audio', { direction: 'recvonly' });
      pc.ontrack = function (e) { if (alive() && e.track.kind === 'video') { v.srcObject = e.streams[0] || new MediaStream([e.track]); v.play().catch(function () {}); } };
      return pc.createOffer().then(function (o) { return pc.setLocalDescription(o).then(function () { return o; }); }).then(function (o) {
        return fetch(u.rtc, { method: 'POST', body: o.sdp, headers: { 'Content-Type': 'text/plain;charset=utf-8' } });
      }).then(function (r) { return r.json(); }).then(function (j) {
        if (!alive()) return;
        if (!j || j.code !== 0 || !j.sdp) throw new Error('the MVR card answered ' + (j ? (j.msg || 'code ' + j.code) : 'nothing') + ' (WebRTC off?)');
        return pc.setRemoteDescription({ type: 'answer', sdp: j.sdp }).then(function () { return waitPlay('WebRTC', 5000); });
      });
    };
    // flv.js on a URL (kind: 'WS-FLV' straight from the card, 'Relay' through Open Nova's server)
    var startFlv = function (flvjs, url, kind) {
      if (!flvjs.isSupported()) throw new Error('this browser can’t play FLV' + (mvrSafari() ? ' (no Media Source: HLS next)' : ''));
      say('wait', kind + '…');
      var f = p.flv = flvjs.createPlayer({ type: 'flv', isLive: true, hasAudio: false, url: url },
        { enableWorker: false, enableStashBuffer: false, stashInitialSize: 128, lazyLoad: false, autoCleanupSourceBuffer: true,
          liveBufferLatencyChasing: true, liveBufferLatencyMaxLatency: c.target + 1, liveBufferLatencyMinRemain: Math.max(0.2, c.target / 2) });
      f.on(flvjs.Events.ERROR, function (type, detail) { failed(kind + ': ' + type + (detail ? ' (' + detail + ')' : '')); });
      f.attachMediaElement(v); f.load(); v.play().catch(function () {});
      return waitPlay(kind, 8000).then(function () { chase(v, c.target); });
    };
    var tryFlv = function () {
      // Safari on a Mac plays it too (Media Source; user, 2026-12-30: alpha.28 skipped it there, and nothing else answered); only
      // a browser without Media Source (iPhone) goes on to HLS
      return mvrFlvLib().then(function (flvjs) { if (alive()) return startFlv(flvjs, u.ws, 'WS-FLV'); });
    };
    // the same stream as HTTP-FLV through Open Nova's own server (app/serve.py /api/mvr/flv): the page then talks only to its
    // own address (user, 2026-12-31: Safari on the Mac refused all three straight connections to the card within 60 ms:
    // "WebRTC: Load failed · WS-FLV: NetworkError · HLS: error 4"). The server says why when the card doesn't answer.
    var tryRelay = function () {
      if (!/^https?:$/.test(location.protocol)) return Promise.reject(new Error('needs Open Nova’s own page'));
      var q = 'host=' + encodeURIComponent(c.host) + '&port=' + encodeURIComponent(c.port) + '&app=' + encodeURIComponent(c.app) + '&stream=' + encodeURIComponent(stream);
      say('wait', 'Relay…');
      return fetch('/api/mvr/flv?probe=1&' + q, { cache: 'no-store' }).then(function (r) {
        return r.json().catch(function () { throw new Error('Open Nova’s server answered HTTP ' + r.status); });
      }).then(function (j) {
        if (!alive()) return;
        if (!j.ok) throw new Error(j.error || 'no answer');
        return mvrFlvLib().then(function (flvjs) { if (alive()) return startFlv(flvjs, location.origin + '/api/mvr/flv?' + q, 'Relay'); });
      });
    };
    var tryHls = function () {
      if (!v.canPlayType('application/vnd.apple.mpegurl')) return Promise.reject(new Error('no native HLS in this browser'));
      say('wait', 'HLS…');
      v.src = u.hls; v.play().catch(function () {});
      return waitPlay('HLS', 10000);
    };
    var names = ['WebRTC', 'WS-FLV', 'Relay', 'HLS'];
    var next = function (fns) {
      if (!alive()) return;
      if (!fns.length) return retry(errs.join(' · '));
      cur = names[names.length - fns.length];
      fns[0]().catch(function (e) {
        var m = String(e && e.message || e); errs.push(m.indexOf(cur) === 0 ? m : cur + ': ' + m);
        if (p.pc && fns[0] === tryRtc) { var pc = p.pc; p.pc = null; try { pc.close(); } catch (x) { /* closed */ } v.srcObject = null; }
        if (p.flv && (fns[0] === tryFlv || fns[0] === tryRelay)) { var fl = p.flv; p.flv = null; try { fl.unload(); fl.detachMediaElement(); fl.destroy(); } catch (x) { /* gone */ } }
        next(fns.slice(1));
      });
    };
    next([tryRtc, tryFlv, tryRelay, tryHls]);
  };
  return p;
}

// ------------------------------------------------------------------ the MVR tab
function mvrTabHtml() {
  var c = mvrCfg();
  return '<div class="mvr-h">' +
    '<span class="mvr-tabs" role="tablist">' + c.streams.map(function (s, i) { return '<button class="mini' + (i === mvr.tab ? ' on' : '') + '" role="tab" aria-selected="' + (i === mvr.tab) + '" data-mvr="tab" data-i="' + i + '" title="' + esc(s) + (i === c.screen ? ' · the screen output (Live view on the Monitor tab)' : '') + '">' + esc(s.replace(/\.live$/, '')) + (i === c.screen ? ' · screen' : '') + '</button>'; }).join('') + '</span>' +
    '<span id="mvrPill" class="mvr-pill ' + (mvr.big ? mvr.big.state : 'idle') + '">' + esc(mvr.big && mvr.big.text || 'off') + '</span><span class="grow"></span>' +
    '<button class="mini" data-mvr="fill" title="Fit the whole picture, or fill the area">' + (mvr.fill ? 'Fill' : 'Fit') + '</button>' +
    '<button class="mini" data-mvr="setup" aria-expanded="' + mvr.setup + '" title="The MVR card’s address, port, app and streams (kept in this browser)">Setup</button></div>' +
    (mvr.setup ? '<form class="mvr-setup" id="mvrSetup">' +
      '<label>MVR card <input name="host" value="' + esc(c.host) + '" placeholder="the MVR card’s IP" spellcheck="false"></label>' +
      '<label>Port <input name="port" type="number" min="1" max="65535" value="' + esc(String(c.port)) + '"></label>' +
      '<label>App <input name="app" value="' + esc(c.app) + '" spellcheck="false"></label>' +
      '<label>Streams <input name="streams" value="' + esc(c.streams.join(', ')) + '" spellcheck="false" title="Comma-separated"></label>' +
      '<label>Screen output <select name="screen" title="The stream that shows the screen (Live view on the Monitor tab)">' + c.streams.map(function (s, i) { return '<option value="' + i + '"' + (i === c.screen ? ' selected' : '') + '>' + esc(s) + '</option>'; }).join('') + '</select></label>' +
      '<label>Target lag <input name="target" type="number" min="0.2" max="5" step="0.1" value="' + esc(String(c.target)) + '"> s</label>' +
      '<button class="mini primary" type="submit">Play</button>' +
      '<button class="mini" type="button" data-mvr="find" title="Look for the stream: the usual ports on the MVR card and on the H, and the addresses the H’s own web page uses (read-only)"' + (mvr.finding ? ' disabled' : '') + '>' + (mvr.finding ? 'Looking…' : 'Find the stream') + '</button></form>' +
      (mvr.found ? '<div class="mvr-found hint">' + mvr.found + '</div>' : '') : '') +
    '<p class="hint mvr-why" id="mvrWhy">' + esc(mvr.big && mvr.big.why || '') + '</p>';
}
// Find the stream (MVR ▸ Setup; user, 2026-12-31: the H's own Multiviewer page plays it while <card>:8000 refused): Open
// Nova's server asks the usual ports on the card and the H, and reads the H's web page for the addresses it builds
// (app/serve.py /api/mvr/find). The first that answers is used; all of it goes in the log.
function mvrFind() {
  var c = mvrCfg(), h = (P.devices || []).filter(function (d) { return typeof olIsH === 'function' && olIsH(d); })[0];
  mvr.finding = true; mvr.found = ''; mvrTabDraw();
  var q = 'mvr=' + encodeURIComponent(c.host) + '&h=' + encodeURIComponent(h ? h.hw.host : '') + '&app=' + encodeURIComponent(c.app) + '&stream=' + encodeURIComponent(c.streams[Math.min(mvr.tab, c.streams.length - 1)]);
  log('mvr_find', { mvr: c.host, h: h ? h.hw.host : '' });
  return fetch('/api/mvr/find?' + q, { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (j) {
    mvr.finding = false;
    if (!j.ok) { mvr.found = esc(j.error || 'nothing'); return mvrTabDraw(); }
    var m = j.found[0] && /^http:\/\/([\d.]+):(\d+)\/(.+)\/[^/]+\.flv$/.exec(j.found[0]);
    log('mvr_find_done', { found: j.found, hints: (j.hints || []).length });
    if (m) {
      c.host = m[1]; c.port = +m[2]; c.app = m[3]; mvrSaveCfg(c);
      mvr.found = 'Found: <b>' + esc(j.found[0]) + '</b> — using it.';
      mvr.setup = false; mvrTabDraw(); mvr.big.stop(); if (mvr.live.on) mvr.live.stop(); return renderMvr();
    }
    var ref = j.tried.filter(function (x) { return /^HTTP/.test(x.result); });
    mvr.found = 'No stream on the usual ports' + (ref.length ? ' (answering: ' + ref.slice(0, 4).map(function (x) { return esc(x.url.replace(/^http:\/\//, '') + ' ' + x.result); }).join(', ') + ')' : ' (nothing answered)') + '.' +
      (j.hints && j.hints.length ? '<br>The H’s page mentions:<br><code>' + j.hints.slice(0, 8).map(esc).join('</code><br><code>') + '</code>' : '');
    mvrTabDraw();
  }, function (e) { mvr.finding = false; mvr.found = 'Open Nova’s server: ' + esc(e.message); mvrTabDraw(); });
}
function mvrTabDraw() { var h = $('mvrHead'); if (h) h.innerHTML = mvrTabHtml(); var st = $('mvrStage'); if (st) st.classList.toggle('fill', mvr.fill); }

// ------------------------------------------------------------------ Live view on the Monitor tab's map
// The screen it goes under: the first screen on the map that an H drives (its MVR card watches that H's output).
function mvrLiveScreen() {
  var els = document.querySelectorAll('#hmBody .hm-screen[data-h="1"]');
  return els.length ? els[0] : null;
}
// Place the live video exactly over that screen's cabinets: the SVG keeps its aspect (xMidYMid meet), the cabinets' bounding
// box (data-box = x y w h in the SVG's units) is mapped to the page, and the video stretched to it (the stream is that screen).
function mvrLivePlace() {
  var lay = $('hmLive'), sc = mvrLiveScreen();
  if (!lay) return;
  if (!hlt.live || !sc || ui.tab !== 'health') { lay.hidden = true; return; }
  lay.hidden = false;
  var svg = sc.querySelector('.hm-svg'), box = (sc.dataset.box || '').split(' ').map(Number), host = lay.offsetParent;
  if (!svg || box.length !== 4 || !host || !svg.viewBox.baseVal) { lay.hidden = true; return; }
  var vb = svg.viewBox.baseVal, r = svg.getBoundingClientRect(), hr = host.getBoundingClientRect();
  var s = Math.min(r.width / vb.width, r.height / vb.height), ox = r.left + (r.width - vb.width * s) / 2, oy = r.top + (r.height - vb.height * s) / 2;
  lay.style.left = (ox + (box[0] - vb.x) * s - hr.left + host.scrollLeft) + 'px';
  lay.style.top = (oy + (box[1] - vb.y) * s - hr.top + host.scrollTop) + 'px';
  lay.style.width = box[2] * s + 'px'; lay.style.height = box[3] * s + 'px';
  // zoomed in (app-health.js hltZoom): only the part over the map shows
  var lx = ox + (box[0] - vb.x) * s, ly = oy + (box[1] - vb.y) * s, lw = box[2] * s, lh = box[3] * s;
  var ct = Math.max(0, r.top - ly), cl = Math.max(0, r.left - lx), cr = Math.max(0, lx + lw - r.right), cb = Math.max(0, ly + lh - r.bottom);
  lay.style.clipPath = ct || cl || cr || cb ? 'inset(' + ct + 'px ' + cr + 'px ' + cb + 'px ' + cl + 'px)' : '';
}
function mvrLiveStatus(state, text, why) {
  var e = $('hmLivePill'); if (e) { e.className = 'hm-pill mvr-pill ' + state; e.textContent = 'Live · ' + text; e.title = why || ''; }
}

// ------------------------------------------------------------------ which players run (renderAll: tab changes, Live view on / off)
function renderMvr() {
  if (!mvr.big) return;
  var c = mvrCfg(), wantBig = ui.tab === 'mvr', wantLive = ui.tab === 'health' && !!hlt.live && !!mvrLiveScreen();
  if (wantBig) {
    if (!$('mvrHead').innerHTML) mvrTabDraw();
    var s = c.streams[Math.min(mvr.tab, c.streams.length - 1)];
    if (!mvr.big.on || mvr.big.stream !== s) { log('mvr_open', { view: 'tab', host: c.host, stream: s }); mvr.big.play(s); }
  } else if (mvr.big.on) mvr.big.stop();
  if (wantLive) {
    var ls = c.streams[c.screen];
    if (!mvr.live.on || mvr.live.stream !== ls) { log('mvr_open', { view: 'live', host: c.host, stream: ls }); mvr.live.play(ls); }
    else mvrLiveStatus(mvr.live.state, mvr.live.text, mvr.live.why);   // the pill was drawn again with the map
    mvrLivePlace();
  } else {
    if (mvr.live.on) mvr.live.stop();
    var lay = $('hmLive'); if (lay) lay.hidden = true;
  }
}

function bindMvr() {
  mvr.big = mvrPlayer('tab', function () { return $('mvrVideo'); }, function (state, text, why) {
    var e = $('mvrPill'); if (e) { e.className = 'mvr-pill ' + state; e.textContent = text; }
    var w = $('mvrWhy'); if (w) w.textContent = why || '';
  });
  mvr.live = mvrPlayer('live', function () { return $('hmLiveVideo'); }, mvrLiveStatus);
  var head = $('mvrHead');
  if (head) {
    head.addEventListener('click', function (e) {
      var t = e.target.closest('[data-mvr]'); if (!t) return;
      var a = t.dataset.mvr;
      if (a === 'fill') { mvr.fill = !mvr.fill; return mvrTabDraw(); }
      if (a === 'setup') { mvr.setup = !mvr.setup; return mvrTabDraw(); }
      if (a === 'find') return mvrFind();
      if (a === 'tab') { mvr.tab = +t.dataset.i; log('mvr_stream', { stream: mvrCfg().streams[mvr.tab] }); mvrTabDraw(); return renderMvr(); }
    });
    head.addEventListener('submit', function (e) {
      if (e.target.id !== 'mvrSetup') return;
      e.preventDefault();
      var f = e.target, c = mvrCfg();
      c.host = f.host.value.trim(); c.port = Math.max(1, Math.min(65535, parseInt(f.port.value, 10) || MVR_DEFAULT.port)); c.app = f.app.value.trim() || MVR_DEFAULT.app;
      c.streams = f.streams.value.split(',').map(function (x) { return x.trim(); }).filter(Boolean); if (!c.streams.length) c.streams = MVR_DEFAULT.streams.slice();
      c.screen = Math.min(c.streams.length - 1, +f.screen.value || 0);
      c.target = Math.max(0.2, Math.min(5, parseFloat(f.target.value) || MVR_DEFAULT.target));
      if (!/^[\w.-]+$/.test(c.host)) return toast('That isn’t an address (like the MVR card’s IP)');
      mvrSaveCfg(c); mvr.setup = false; mvr.tab = Math.min(mvr.tab, c.streams.length - 1);
      log('mvr_setup', { host: c.host, port: c.port, app: c.app, streams: c.streams.length, screen: c.screen, target: c.target });
      mvr.big.stop(); if (mvr.live.on) mvr.live.stop();
      mvrTabDraw(); renderMvr();
    });
  }
  var st = $('mvrStage');
  if (st) st.addEventListener('dblclick', function () { var v = $('mvrVideo'); if (v && v.requestFullscreen) v.requestFullscreen().catch(function () {}); });
  // the live layer follows the map when the page is resized
  window.addEventListener('resize', function () { if (hlt.live) mvrLivePlace(); });
  if (typeof ResizeObserver === 'function' && $('hmBody')) new ResizeObserver(function () { if (hlt.live) mvrLivePlace(); }).observe($('hmBody'));
}
