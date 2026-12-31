// app-vendor.js - Tools ▸ Vendor Apps: learn how NovaStar's own apps (NovaLCT, VMP, Unico) talk to processors Open Nova
// hasn't met yet (tools/vendortap.py, docs/VENDOR_CAPTURE.md). User, 2026-10-28: "what about a tool in it that will detect LCT,
// VMP and Unico to diagnose what all they send and receive from there too".
//   - On this computer: which of them are installed / running, versions, whom they talk to (read-only).
//   - Their logs: listed here; every problem report carries them whole (no opt-in since 2026-12-03).
//   - Wireshark capture: the filter per family and the steps; Add capture… imports a .pcap / .pcapng into the day's
//     diagnostics/<day>/vendor/ (decoded like the recorder's .nwl, the original kept) so the next report carries it.
//     With dumpcap here, Start / Stop runs it (never elevated: when it needs admin, the steps are the way).
//   - Relay (experimental — needs a live check): Open Nova stands in for the processor, passes every byte on unchanged and
//     records both directions into vendor/relay/ (opens in Tools ▸ Diagnostics). NovaLCT also to a controller on USB / a COM
//     port (NovaPro HD has no Ethernet): the processor field takes "USB" or a COM port (vnd.tg: what the helper found).
//   - USB capture (tools/usbcap.py, docs/USB_CAPTURE.md): USBPcap records NovaLCT <-> a USB-only controller while NovaLCT
//     keeps it; Install USB capture… (USBPcap's own installer, once, then a restart), Start (Windows asks once) / Stop.
//   - H web page (user, 2026-12-17: "what i want is to see all web gui stuff so that needs to be built as well since in the
//     future we could replace it"): Record now (everything to and from that H, only a browser needed: netcap net-record),
//     Through the relay (its page at the relay's address: vendortap hweb), Save its files (hweb.pages, GET only), and
//     how many of its functions the recordings hold (tools/hwebmap.py). Also from the H's Hardware card: Web page….
//   - USB, automatic (tools/usbauto.py; user, 2026-11-16: "i dont want them to have to choose the bridge"): the helper decides
//     between Open Nova + the bridge and USB capture by itself. One status line (vndAutoHtml) in the Device panel, the Add
//     processor list and here; its only buttons are the two one-time steps (Install USB capture, Allow USB recording). The
//     hand controls (USB capture, Relay) sit under Advanced.
//   - Network, automatic (tools/netcap.py; user, 2026-11-17: "we dont want to get in his way at all"): while NovaLCT, VMP or
//     Unico is open, Windows' own packet recorder (pktmon; macOS: tcpdump) records what it says to the processors — Open Nova
//     only listens, nothing is in the way. Its line (vndNet) sits under the USB one; its only button: Allow recording
//     (Windows asks once per session). The relay is the expert option under Advanced.
// Owns: vnd, VND_FAM, vndPost, vndKb, vndOpen, vndClose, vndLoad, vndRender, vndSteps, vndImport, vndCapture,
// vndRelay, vndPoll, vndBindDlg, bindVendor, vndUsbSec, vndUsb, vndUsbWait, vndAuto, vndAutoPoll, vndAutoHtml, vndAutoShow, vndAutoGo,
// vndNet, vndNetGo, vndWeb, vndWebHs, vndWebHost, vndWebHosts, vndWebOpen, vndWebHtml, vndWebGo, vndWebSeen.
// Depends on: app-core ($, esc, toast), app-log (log), drv-core (DRV), app-rcvguard (rcvB64), app-shell (setTab),
// app-diag (dgOpen), app-hardware (hw), app-devices (devPick), all at run time. Builds its own dialog (#vndDlg) on first open.
// Classic script, not an ES module (see app-core.js); every top-level name is a shared global.
'use strict';

var vnd = { det: null, logs: null, files: [], ifaces: null, cap: null, fam: 'lct', ip: '', iface: '', minutes: 30,
  kind: 'lct', target: '', relayIp: '', busy: '', timer: 0, open: {}, tg: null, usb: null };
var vndAuto = { st: null, timer: 0, key: '', fails: 0 };   // the USB coordinator's last status (helper: usb-auto)
var vndNet = { st: null, key: '' };                         // network recording's last status (helper: net-auto)
var vndWeb = { host: '', cov: null, busy: '', files: null, area: {} };   // the H web page: which H, hwebmap's last answer
var VND_FAM = [['lct', 'NovaLCT'], ['unico', 'Unico'], ['coex', 'VMP / COEX'], ['host', 'One processor']];

function vndPost(path, body) {   // straight to the helper (not DRV.post: nothing here writes to a processor)
  return fetch(DRV.HELPER + '/api/hw/vendor/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) })
    .then(function (r) { return r.json(); });
}
// Help ▸ Report a problem's "NovaStar apps' logs" box starts ticked when the tester asked for it here (this browser only).
function vndKb(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(n ? 1 : 0, Math.round(n / 1024)) + ' KB'; }

function vndOpen() {
  var d = $('vndDlg');
  if (!d) {
    d = document.createElement('div'); d.id = 'vndDlg'; d.className = 'logdlg'; d.setAttribute('role', 'dialog'); d.setAttribute('aria-label', 'Vendor apps');
    d.innerHTML = '<div class="logbox keysbox vnd-box"><div class="loghead"><b>Vendor apps</b> <span class="hint">NovaLCT · VMP · Unico</span><span class="grow"></span>' +
      '<button id="vndClose" title="Close (Esc)">×</button></div><div id="vndBody" class="keysbody"></div>' +
      '<div class="rcv-foot"><button id="vndFolder" title="Open today’s vendor folder (diagnostics/&lt;day&gt;/vendor) on the computer running Open Nova">Folder</button>' +
      '<button id="vndRefresh" title="Look again">Refresh</button><span class="grow"></span><button id="vndDone" class="primary">Close</button></div></div>';
    document.body.appendChild(d); vndBindDlg(d);
  }
  d.hidden = false; log('vendor_open', {}); vndLoad(true); if (vndWebHs().length) vndWebSeen();
}
function vndClose() { var d = $('vndDlg'); if (d) d.hidden = true; clearTimeout(vnd.timer); }
function vndLoad(refresh) {
  vnd.busy = 'load'; vndRender();
  return Promise.all([vndPost('detect', { refresh: !!refresh }), vndPost('logs', {}), vndPost('files', {}), vndPost('capture-status', {}),
    vndPost('relay-targets', {}).catch(function () { return null; }), vndPost('usb-detect', {}).catch(function () { return null; })]).then(function (r) {
    vnd.busy = ''; vnd.det = r[0]; vnd.logs = r[1]; vnd.files = (r[2] && r[2].files) || []; vnd.cap = r[3] && r[3].capture; vnd.tg = r[4] && r[4].ok ? r[4] : null; vnd.usb = r[5];
    if (vnd.det && vnd.det.capture && vnd.det.capture.dumpcap && !vnd.ifaces) vndPost('interfaces', {}).then(function (x) { vnd.ifaces = x; vndRender(); });
    vndRender(); vndPoll();
  }, function (e) { vnd.busy = ''; vnd.det = { ok: false, error: e.message }; vndRender(); });
}
function vndPoll() {   // relay / capture counters while the window is open and something runs
  clearTimeout(vnd.timer);
  var d = $('vndDlg'), run = vnd.det && (vnd.det.relays || []).length || vnd.cap && vnd.cap.running || vnd.usb && vnd.usb.capture && vnd.usb.capture.running;
  if (!d || d.hidden || !run) return;
  vnd.timer = setTimeout(function () {
    Promise.all([vndPost('relay-status', {}), vndPost('capture-status', {}), vndPost('usb-status', {})]).then(function (r) {
      if (vnd.det) vnd.det.relays = r[0].relays || []; vnd.cap = r[1].capture; if (vnd.usb) vnd.usb.capture = r[2].capture;
      var a = document.activeElement;   // a redraw would close the list / drop the text being typed: next round
      if (!(a && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName) && a.closest('#vndBody'))) vndRender();
      vndPoll();
    }, function () { vndPoll(); });
  }, 2000);
}
// The capture steps for this family on the helper's computer.
function vndSteps(filter) {
  var c = vnd.det && vnd.det.capture || {}, mac = vnd.det && vnd.det.platform === 'darwin';
  var have = c.wireshark || c.dumpcap;
  var s = [have ? 'Open Wireshark' + (mac && c.bpfReadable === false ? ' (it asks once to install ChmodBPF so it may capture — say yes)' : '') + '.'
    : 'Install Wireshark from wireshark.org' + (mac ? ' (say yes to ChmodBPF)' : ' (with Npcap)') + ', then open it.'];
  s.push('Pick the network adapter that reaches the processor (the one with the moving line). The vendor app and the processor on this computer only: the loopback adapter.');
  s.push('Paste the filter into “Enter a capture filter…” and start (the blue fin).');
  s.push('In ' + (vnd.fam === 'host' ? 'the NovaStar app' : (VND_FAM.filter(function (f) { return f[0] === vnd.fam; })[0] || [0, 'the app'])[1]) +
    ': connect to the processor and do what you want us to learn (one thing at a time is easiest to read).');
  s.push('Stop (the red square), then File ▸ Save As… (.pcapng).');
  s.push('Here: <b>Add capture…</b> — it goes into your next problem report.');
  if (mac) s.push('Without Wireshark: Terminal, <code>sudo tcpdump -i en0 -w ~/Desktop/nova.pcap \'' + esc(filter) + '\'</code>, Ctrl+C to stop (you type your own password).');
  return '<ol class="vnd-steps">' + s.map(function (x) { return '<li>' + x + '</li>'; }).join('') + '</ol>';
}
function vndRender() {
  var box = $('vndBody'); if (!box) return;
  var D = vnd.det, h = '';
  if (!D) { box.innerHTML = '<p class="hint">Looking…</p>'; return; }
  if (!D.ok) { box.innerHTML = '<p class="hint bk-err">The helper didn’t answer: ' + esc(D.error || '') + '</p>'; return; }
  var sec = function (id, title, sum, body) {
    return '<details class="vnd-sec" data-vsec="' + id + '"' + (vnd.open[id] ? ' open' : '') + '><summary><b>' + title + '</b>' + (sum ? ' <span class="hint">' + sum + '</span>' : '') + '</summary>' + body + '</details>';
  };
  h += '<div id="vndAutoBox">' + vndAutoHtml('vnd') + '</div>' + vndWebHtml(sec);
  // on this computer
  h += '<h3>On this computer' + (vnd.busy === 'load' ? ' <span class="hint">looking…</span>' : '') + '</h3>';
  if (D.apps.length) {
    h += '<table class="vnd-apps"><thead><tr><th>App</th><th>Version</th><th>Running</th><th>Talks to</th></tr></thead><tbody>' + D.apps.map(function (a) {
      return '<tr><td title="' + esc((a.about ? a.name + ': ' + a.about + '\n' : '') + (a.path || '')) + '">' + esc(a.name) + '</td><td>' + esc(a.version || '—') + '</td><td>' +
        (a.running.length ? 'yes' : a.service ? '<span class="hint">service</span>' : '<span class="hint">no</span>') + '</td><td title="' +
        esc(a.listens.length ? 'Listens on ' + a.listens.join(', ') : '') + '">' + esc(a.talksTo.join(', ') || '—') + '</td></tr>';
    }).join('') + '</tbody></table>';
  } else h += '<p class="hint">No NovaLCT, VMP or Unico found here.' + (D.note ? ' ' + esc(D.note) : '') + '</p>';
  // their logs
  var L = vnd.logs && vnd.logs.places || [], rb = 0, rn = 0;
  L.forEach(function (p) { rb += p.recentBytes; rn += p.recent; });
  h += sec('logs', 'Their logs', L.length ? rn + ' files, ' + vndKb(rb) + ' changed in the last ' + (vnd.logs.days || 3) + ' days' : 'none found',
    (L.length ? '<ul class="vnd-list">' + L.map(function (p) { return '<li title="' + esc(p.path) + '">' + esc(p.app) + ': ' + esc(p.path.split(/[\\/]/).slice(-3).join('/')) +
      ' <span class="hint">' + p.recent + ' / ' + p.files + ' files' + (p.newest ? ', newest ' + esc(p.newest) : '') + '</span></li>'; }).join('') + '</ul>' : '') +
    '<p class="hint">Every problem report carries them whole (passwords and keys hidden).</p>');
  // Wireshark
  var c = D.capture || {}, f = vnd.fam === 'host' ? (vnd.ip ? 'host ' + vnd.ip : 'host <processor IP>') : D.filters[vnd.fam];
  var tools = [c.wireshark ? 'Wireshark' : '', c.dumpcap ? 'dumpcap' : '', c.tcpdump ? 'tcpdump' : ''].filter(Boolean).join(', ');
  var np = c.npcap ? (c.npcap.installed ? (c.npcap.adminOnly ? 'Npcap for admins only' : 'Npcap') : 'no Npcap') : '';
  var cap = vnd.cap && vnd.cap.running ? vnd.cap : null;
  h += sec('cap', 'Wireshark capture', (tools || 'Wireshark not found') + (np ? ' · ' + np : '') + (cap ? ' · capturing' : ''),
    '<div class="seg vnd-fam" role="group" aria-label="What to capture">' + VND_FAM.map(function (x) { return '<button type="button" data-vfam="' + x[0] + '"' + (vnd.fam === x[0] ? ' class="on"' : '') + '>' + x[1] + '</button>'; }).join('') + '</div>' +
    (vnd.fam === 'host' ? '<label class="vnd-row">Processor IP <input id="vndHostIp" type="text" spellcheck="false" placeholder="192.168.0.10" value="' + esc(vnd.ip) + '" title="Everything to and from this one processor — best for a model or feature nobody has captured yet"></label>' : '') +
    '<div class="vnd-row"><code id="vndFilter" class="vnd-filter" title="Wireshark capture filter">' + esc(f) + '</code><button type="button" class="mini" id="vndCopy" title="Copy the filter">Copy</button></div>' +
    vndSteps(f) +
    '<div class="vnd-row"><label class="btn mini" title="A Wireshark / tcpdump file (.pcapng / .pcap): kept as it is and decoded next to it, in today’s vendor folder — the next problem report carries both (each up to 16 MB)">Add capture…<input type="file" id="vndFile" accept=".pcap,.pcapng,.cap" hidden></label>' +
    (vnd.busy === 'import' ? ' <span class="hint">reading…</span>' : '') + '</div>' +
    (c.dumpcap ? '<div class="vnd-row" title="dumpcap runs as you, never as administrator: if it can’t open the adapter, use the steps above">' +
      (cap ? '<span class="hint">Capturing on ' + esc(cap.iface) + ': ' + vndKb(cap.bytes) + ', ' + cap.seconds + ' s</span><span class="grow"></span><button type="button" id="vndCapStop" class="primary">Stop</button>' :
        '<select id="vndIface" title="Network adapter">' + ((vnd.ifaces && vnd.ifaces.interfaces) || []).map(function (i) { return '<option value="' + esc(i.name) + '"' + (vnd.iface === i.name ? ' selected' : '') + '>' + esc(i.desc || i.name) + '</option>'; }).join('') + '</select>' +
        '<label title="Stops by itself after this long">min <input id="vndMin" type="number" min="1" max="240" value="' + vnd.minutes + '"></label><button type="button" id="vndCapGo">Start here</button>') + '</div>' : ''));
  // Advanced: the hand controls (USB capture, the relay); the automatic USB handling above needs none of them
  var R = (D.relays || []), on = R.filter(function (r) { return r.kind === vnd.kind; })[0], adv = vndUsbSec(sec);
  adv += sec('relay', 'Relay <span class="vnd-exp">expert option · experimental</span>', R.length ? R.map(function (r) { return esc(r.name) + ' running' + (r.full ? ' — recording full, not recorded any more' : r.writeError ? ' — not recorded: ' + esc(r.writeError) : ''); }).join(', ') : '',
    '<p class="hint" title="NovaLCT: the relay answers NovaLCT’s search from the relay address with the processor’s own reply. Unico: the same for UCenter. VMP: XCenter is told about the relay address. The vendor app may still find the real processor too — then use the relay’s entry, or a second network adapter / another computer for the vendor app. Nothing is changed on the way; what the vendor app sends is sent (Open Nova’s read-only lock doesn’t cover it).">' +
    'Not needed to record NovaLCT, VMP or Unico: that happens by itself while they’re open (the line at the top). The relay puts Open Nova in the middle instead — the NovaStar app connects to the relay address and every byte goes on unchanged. Hover for the limits.</p>' +
    '<div class="vnd-row"><select id="vndKind" title="Which NovaStar app"' + (on ? ' disabled' : '') + '>' + VND_FAM.slice(0, 3).concat([['hweb', 'H web page']]).map(function (x) { return '<option value="' + x[0] + '"' + (vnd.kind === x[0] ? ' selected' : '') + '>' + x[1] + '</option>'; }).join('') + '</select>' +
    '<input id="vndTarget" type="text" spellcheck="false" list="vndTargets" placeholder="' + (vnd.kind === 'lct' ? 'processor IP, USB or COM' : 'processor IP') + '" title="The real processor’s address.' +
    (vnd.kind === 'lct' ? ' NovaLCT: also USB (NovaStar’s USB device, e.g. NovaPro HD) or a COM port — Open Nova then holds it, so close NovaLCT first and open it again once the relay runs' : '') + '" value="' + esc(on ? on.target : vnd.target) + '"' + (on ? ' disabled' : '') + '>' +
    '<datalist id="vndTargets">' + (vnd.kind === 'lct' && vnd.tg ? [['USB', (vnd.tg.usb.length ? '' : 'none found · ') + 'NovaStar USB device']].concat(vnd.tg.usb.length > 1 ? vnd.tg.usb.map(function (u) { return [u.host, u.label]; }) : [],
      vnd.tg.ports.map(function (p) { return [p.host.slice(7), p.label + (p.driver ? ' · ' + p.driver : '')]; })).map(function (o) { return '<option value="' + esc(o[0]) + '">' + esc(o[1]) + '</option>'; }).join('') : '') + '</datalist>' +
    '<input id="vndRelayIp" type="text" spellcheck="false" placeholder="' + esc(D.relayIp || (D.platform === 'darwin' ? '127.0.0.1' : '127.0.0.42')) + '" title="The relay’s address on this computer: a 127.x address when the NovaStar app runs here, or this computer’s address on a second network adapter" value="' + esc(on ? on.relayIp : vnd.relayIp) + '"' + (on ? ' disabled' : '') + '>' +
    (on ? '<button type="button" id="vndRelayStop" class="primary">Stop</button>' : '<button type="button" id="vndRelayGo"' + (vnd.busy === 'relay' ? ' disabled' : '') + '>Start</button>') + '</div>' +
    R.map(function (r) {
      var cn = r.counts || {};
      return '<p class="hint vnd-st">' + esc(r.name) + ': ' + esc(r.relayIp) + ':' + esc(r.ports.join('+')) + ' → ' + esc(r.bridge ? r.bridge + (r.model ? ' (' + r.model + ')' : '') : r.target) +
        (r.bridge ? ' <span title="' + esc(r.device + ' · NovaLCT’s search is answered by the relay: ' + r.answer + ' · ' + (r.timeouts || 0) + ' requests without a reply') + '">ⓘ</span>' : '') + ' · ' + r.clients + ' connected (' + r.opened + ' so far) · ' +
        (cn.tg || 0) + ' frames, ' + (cn.http || 0) + ' web calls, ' + (cn.ws || 0) + ' WebSocket · ' + vndKb(r.up) + ' up, ' + vndKb(r.down) + ' down' +
        (r.url ? ' · <a href="' + esc(r.url) + '" target="_blank" rel="noopener">' + esc(r.url) + '</a>' : '') +
        (r.kind !== 'coex' && r.kind !== 'hweb' ? ' · searches answered ' + r.answers : '') + (r.notes.length ? '<br>' + esc(r.notes.join(' · ')) : '') +
        (r.errors.length ? '<br><span class="bk-err">' + esc(r.errors[r.errors.length - 1]) + '</span>' : '') + '</p>';
    }).join(''));
  h += sec('adv', 'Advanced', R.length ? R.map(function (r) { return r.name + ' relay running'; }).join(', ') : 'by hand', '<p class="hint">USB and NovaLCT / VMP / Unico on the network are recorded by themselves (the lines at the top). These are for doing it by hand.</p>' + adv);
  // recorded here
  var F = vnd.files || [];
  h += sec('files', 'Recorded', F.length ? F.length + ' file' + (F.length === 1 ? '' : 's') + ' in the last 3 days' : 'nothing yet',
    F.length ? '<ul class="vnd-list">' + F.slice(0, 40).map(function (x) {
      return '<li><span title="' + esc(x.name) + '">' + esc(x.name.split('/').slice(-2).join('/')) + '</span> <span class="hint">' + vndKb(x.size) + '</span>' +
        (x.kind === 'recording' ? ' <button type="button" class="mini" data-vopen="' + esc(x.name) + '" title="Open in Tools ▸ Diagnostics">Open</button>' : '') + '</li>';
    }).join('') + '</ul>' : '<p class="hint">Captures you add and relay recordings show here.</p>');
  box.innerHTML = h;
}
function vndImport(file) {
  if (!file) return;
  if (file.size > 300 * 1024 * 1024) return toast('That capture is over 300 MB — cut it down in Wireshark first (File ▸ Export Specified Packets)');
  vnd.busy = 'import'; vndRender();
  file.arrayBuffer().then(function (buf) { return vndPost('import', { name: file.name, data: rcvB64(buf) }); }).then(function (r) {
    vnd.busy = '';
    if (!r.ok) { vndRender(); return toast('Couldn’t add that capture: ' + r.error); }
    log('vendor_capture_add', { file: file.name, records: r.total, kinds: r.kinds, nwl: r.nwl });
    toast(file.name + ': ' + r.total + ' records' + (r.kinds && (r.kinds.tg || r.kinds.http || r.kinds.udp) ? '' : ' — no NovaStar traffic found in it (wrong adapter or filter?)') + '. It goes into your next report.');
    vnd.open.files = true; vndLoad(false);
  }, function (e) { vnd.busy = ''; vndRender(); toast('Adding the capture failed: ' + e.message); });
}
function vndCapture(go) {
  if (!go) {
    log('vendor_capture_stop', {});
    return vndPost('capture-stop', {}).then(function (r) {
      toast(r.ok ? 'Capture added: ' + r.total + ' records' : 'Capture: ' + r.error); vnd.cap = null; vnd.open.files = true; vndLoad(false);
    }, function (e) { toast(e.message); });
  }
  var f = vnd.fam === 'host' ? (vnd.ip ? 'host ' + vnd.ip : '') : vnd.det.filters[vnd.fam];
  vnd.iface = ($('vndIface') || {}).value || ''; vnd.minutes = +(($('vndMin') || {}).value) || 30;
  log('vendor_capture_start', { iface: vnd.iface, filter: f, minutes: vnd.minutes });
  vndPost('capture-start', { iface: vnd.iface, filter: f, minutes: vnd.minutes }).then(function (r) {
    if (!r.ok) return toast(r.error + (r.needsAdmin ? ' — use Wireshark with the steps instead' : ''));
    vnd.cap = r.capture; vndRender(); vndPoll();
  }, function (e) { toast(e.message); });
}
// USB capture: the state detect() gives (not-installed / reboot / no-cmd / ready), Install / Start / Stop
function vndUsbSec(sec) {
  var U = vnd.usb; if (!U || !U.supported) return '';
  var c = U.capture || {}, run = c.running;
  return sec('usb', 'USB capture', U.state !== 'ready' ? U.state.replace(/-/g, ' ') : run ? 'capturing · ' + (c.frames || 0) + ' frames' : U.nova ? 'ready' : 'ready · controller not plugged in',
    '<p class="hint">' + esc(run ? c.say : U.say) + '</p><div class="vnd-row">' +
    (U.state === 'not-installed' ? '<button type="button" id="vndUsbInstall"' + (vnd.busy === 'usbinst' ? ' disabled' : '') + ' title="Opens USBPcap ' + esc(U.pin.version) +
      '’s own installer (Windows asks for permission first). Restart the computer afterwards.">Install USB capture…</button>' :
     U.state !== 'ready' ? '' : run ? '<span class="hint">' + vndKb(c.bytes) + ', ' + c.seconds + ' s</span><span class="grow"></span><button type="button" id="vndUsbStop" class="primary">Stop</button>' :
      '<button type="button" id="vndUsbGo" title="Windows asks for permission once: USBPcap only lets administrators capture. NovaLCT keeps the controller.">Start</button>') + '</div>');
}
function vndUsb(go) {
  if (go === 'install') {
    log('vendor_usb_install', {}); vnd.busy = 'usbinst'; vndRender();
    return vndPost('usb-install', {}).then(function (r) {
      if (!r.ok) { vnd.busy = ''; vndRender(); return toast(r.error); }
      toast(r.say); vndUsbWait();
    }, function (e) { vnd.busy = ''; vndRender(); toast(e.message); });
  }
  if (!go) {
    log('vendor_usb_stop', {});
    return vndPost('usb-stop', {}).then(function (r) {
      toast(r.ok ? (r.total != null ? 'USB capture added: ' + r.total + ' records' : r.say) : 'USB capture: ' + r.error); vnd.open.files = true; vndLoad(false);
    }, function (e) { toast(e.message); });
  }
  log('vendor_usb_start', { hub: vnd.usb && vnd.usb.nova && vnd.usb.nova.hub });
  vndPost('usb-start', { consent: true, retry: true }).then(function (r) {   // the click is the tester's OK for Windows' prompt
    if (!r.ok) return toast(r.error);
    vnd.usb.capture = r.capture; vndRender(); vndPoll();
  }, function (e) { toast(e.message); });
}
function vndUsbWait() {   // USBPcap's installer runs in its own window: ask until it is closed
  setTimeout(function () {
    vndPost('usb-install-status', {}).then(function (s) {
      if (s.running) return vndUsbWait();
      var r = s.result || {}; vnd.busy = '';
      log('vendor_usb_installed', { ok: !!r.ok, exitCode: r.exitCode, state: r.state });
      toast(r.ok ? (r.rebootNeeded ? 'USBPcap is installed — restart the computer, then USB capture works' : 'USBPcap is installed') : (r.error || r.say || 'USBPcap wasn’t installed'));
      vndLoad(true);
    }, function () { vnd.busy = ''; vndRender(); });
  }, 2000);
}
// The USB coordinator's line: what happens with a NovaStar USB / COM controller, and at most one button (Install USB capture /
// Allow USB recording). '' when there is nothing to say (no controller, macOS / Linux).
function vndAutoHtml(where) {   // the USB line, then the network-recording line (each only when it has something to say)
  var a = vndAuto.st, n = vndNet.st, h = '';
  if (n && n.say) h = '<p class="usb-auto hint net-auto" data-where="' + where + '" title="' + esc(n.tip || '') + '"><span>' + esc(n.say) + '</span>' +
    (n.action === 'allow' ? '<button type="button" class="mini" data-netauto="allow" title="' + esc(n.tip || 'Windows asks for permission once (only administrators may record network traffic). NovaLCT, VMP and Unico work as always: Open Nova only listens.') + '">Allow recording</button>' : '') + '</p>';
  if (!a || !a.say) return h;
  var b = a.action === 'install' ? '<button type="button" class="mini" data-usbauto="install" title="USBPcap (free, open source: the USB recorder Wireshark uses). Windows asks for permission, then its installer opens; restart the computer afterwards.">Install USB capture</button>' :
    a.action === 'allow' ? '<button type="button" class="mini" data-usbauto="allow" title="Windows asks for permission once (USBPcap only lets administrators record). NovaLCT keeps the controller.">Allow USB recording</button>' : '';
  return '<p class="usb-auto hint" data-where="' + where + '" title="' + esc(a.tip || '') + '"><span>' + esc(a.say) + '</span>' + b + '</p>' + h;
}
function vndAutoShow() {   // the line in the Device panel (under the processor cards), the Add processor list and Vendor apps
  var cards = $('devCards'), box = $('usbAuto'), h = vndAutoHtml('dev');
  if (cards && !box && h) { box = document.createElement('div'); box.id = 'usbAuto'; cards.parentNode.insertBefore(box, ($('olGone') || cards).nextSibling); }
  if (box) { box.hidden = !h; box.innerHTML = h; }
  var lead = $('dpLead'), pk = $('dpUsbAuto');
  if (lead && !pk) { pk = document.createElement('div'); pk.id = 'dpUsbAuto'; lead.parentNode.insertBefore(pk, lead.nextSibling); }
  if (pk) { pk.hidden = !h || lead.parentNode.querySelector('#dpFound').hidden; pk.innerHTML = vndAutoHtml('pick'); }
  var d = $('vndDlg');
  if (d && !d.hidden) { var w = $('vndAutoBox'), n = vndAutoHtml('vnd');
    if (w && w.innerHTML !== n) w.innerHTML = n; }
}
function vndAutoPoll() {   // every 3 s while the helper answers and the page is shown (it costs the helper nothing: a status read)
  clearTimeout(vndAuto.timer);
  vndAuto.timer = setTimeout(vndAutoPoll, vndAuto.fails > 3 ? 30000 : 3000);
  if (document.hidden || typeof hw === 'undefined' || hw.helper !== true) return;
  vndPost('net-auto', {}).then(function (a) {
    var k = a && a.ok ? a.state : '';
    if (k !== vndNet.key) { if (vndNet.key || (a && a.say)) log('net_record_state', { state: a && a.state, say: a && a.say }); vndNet.key = k; }
    var was = vndNet.st && vndNet.st.say; vndNet.st = a && a.ok ? a : null;
    if ((vndNet.st && vndNet.st.say) !== was) vndAutoShow();
  }, function () { /* an older helper: no network recording */ });
  vndPost('usb-auto', {}).then(function (a) {
    vndAuto.fails = 0;
    var k = a && a.ok ? a.state + '/' + a.sub : '';
    if (k !== vndAuto.key) { if (vndAuto.key || a.say) log('usb_auto_state', { state: a.state, sub: a.sub, say: a.say }); vndAuto.key = k; }
    vndAuto.st = a && a.ok ? a : null; vndAutoShow();
  }, function () { vndAuto.fails++; });
}
function vndAutoGo(what) {   // the tester's one-time step: Install USB capture / Allow USB recording (this one shows Windows' prompt)
  log('usb_auto_' + what, { state: vndAuto.st && vndAuto.st.state, sub: vndAuto.st && vndAuto.st.sub });
  vndPost('usb-auto-' + what, {}).then(function (a) {
    if (!a.ok && a.error) toast(a.error); else if (a.message) toast(a.message);
    vndAuto.st = a; vndAuto.key = a.state + '/' + a.sub; vndAutoShow();
  }, function (e) { toast(e.message); });
}
function vndNetGo() {   // "Allow recording": Windows' permission prompt for the recorder (once per session)
  log('net_record_allow', { state: vndNet.st && vndNet.st.state, apps: vndNet.st && vndNet.st.apps });
  vndPost('net-auto-allow', {}).then(function (a) {
    if (!a.ok && a.error) toast(a.error);
    vndNet.st = a; vndNet.key = a.state; vndAutoShow();
  }, function (e) { toast(e.message); });
}
function vndRelay(go) {
  if (!go) {
    log('vendor_relay_stop', { kind: vnd.kind });
    return vndPost('relay-stop', { kind: vnd.kind }).then(function (r) { vnd.det.relays = r.relays || []; vnd.open.files = true; vndLoad(false); }, function (e) { toast(e.message); });
  }
  vnd.kind = $('vndKind').value; vnd.target = $('vndTarget').value.trim(); vnd.relayIp = $('vndRelayIp').value.trim();
  var bridge = vnd.kind === 'lct' && /^(usb(:.*)?|serial:.+|COM\d+|\/dev\/.+)$/i.test(vnd.target);
  if (!bridge && !/^\d{1,3}(\.\d{1,3}){3}$/.test(vnd.target)) return toast(vnd.kind === 'lct' ? 'Type the processor’s IP address, USB or a COM port' : 'Type the processor’s IP address');
  vnd.busy = 'relay'; vndRender();
  log('vendor_relay_start', { kind: vnd.kind, target: vnd.target, relayIp: vnd.relayIp || 'default' });
  vndPost('relay-start', { kind: vnd.kind, target: vnd.target, relayIp: vnd.relayIp || undefined }).then(function (r) {
    vnd.busy = '';
    if (!r.ok) { vndRender(); return toast('Relay: ' + r.error); }
    vnd.det.relays = r.relays || [];
    var x = r.relay, app = (VND_FAM.filter(function (f) { return f[0] === x.kind; })[0] || [0, 'the app'])[1];
    if (x.url) toast('Relay running — open ' + x.url + ' in a browser on this computer');
    else toast('Relay on ' + x.relayIp + (x.bridge ? ' for the ' + (x.model || 'controller') + ' on ' + x.bridge + ' — now open NovaLCT and use the one at ' + x.relayIp :
      ' — now find the processor in ' + app + (x.kind === 'coex' ? ' (it appears at ' + x.relayIp + ':' + x.ports[0] + ')' : ' (use the one at ' + x.relayIp + ')')));
    vndRender(); vndPoll();
  }, function (e) { vnd.busy = ''; vndRender(); toast(e.message); });
}
// ---- the H's own web page
function vndWebHs() { return typeof P === 'undefined' ? [] : P.devices.filter(function (d) { return olIsH(d); }); }
function vndWebHost() {
  var hs = vndWebHs().map(function (d) { return String(d.hw.host); });
  return hs.indexOf(vndWeb.host) >= 0 ? vndWeb.host : hs[0] || '';
}
// What Record now records for the H web page (user, 2026-12-31: "we should capture all of the web gui"): the H, and its MVR
// card (MVR tab ▸ Setup, and any found on the network as one: app-online.js olTarget nonLed), whose stream the page's
// Multiviewer plays straight from the card (it was missing from a recording of the H alone).
function vndWebHosts(host) {
  var out = [host], priv = function (ip) { return /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.)\d+\.\d+(\.\d+)?$/.test(String(ip || '')); };
  if (typeof mvrCfg === 'function') { var mh = mvrCfg().host; if (priv(mh)) out.push(mh); }
  ((typeof hw !== 'undefined' && hw.found) || []).forEach(function (x) { if (x && x.ip && typeof olTarget === 'function' && olTarget(x).nonLed && priv(x.ip)) out.push(String(x.ip)); });
  return out.filter(function (x, i) { return x && out.indexOf(x) === i; }).slice(0, 6);
}
function vndWebOpen(d) { vndWeb.host = d && d.hw ? String(d.hw.host) : ''; vnd.open.web = true; vndOpen(); }
function vndWebHtml(sec) {
  var hs = vndWebHs(); if (!hs.length) return '';
  var host = vndWebHost(), m = vndNet.st && vndNet.st.manual || {}, on = m.on && (m.hosts || []).indexOf(host) >= 0, c = vndWeb.cov;
  var rl = (vnd.det && vnd.det.relays || []).filter(function (r) { return r.kind === 'hweb'; })[0];
  var sum = (on ? 'recording' : rl ? 'relay running' : 'not recording') + (c && c.ok ? ' · ' + c.seen + ' of ' + c.total + ' functions recorded' : '');
  var by = {}; ((c && c.unseen) || []).forEach(function (u) { (by[u.area] = by[u.area] || []).push(u); });
  return sec('web', 'H web page', sum,
    '<div class="vnd-row">' + (hs.length > 1 ? '<select id="vndWebSel" title="Which H">' + hs.map(function (d) { return '<option value="' + esc(d.hw.host) + '"' + (d.hw.host === host ? ' selected' : '') + '>' + esc(d.name + ' · ' + d.hw.host) + '</option>'; }).join('') + '</select>' : '') +
    (on ? '<button type="button" class="primary" data-vweb="stop">Stop recording</button>' :
      '<button type="button" class="primary" data-vweb="record"' + (vndWeb.busy === 'record' ? ' disabled' : '') + ' title="Records everything to and from ' + esc(vndWebHosts(host).join(', ')) + ' (the H' + (vndWebHosts(host).length > 1 ? ' and its MVR card: its Multiviewer picture makes the recording big, a minute of it is enough' : '') + ') while you use its web page in a browser on this computer. Open Nova only listens. ' + (vnd.det && vnd.det.platform === 'darwin' ? 'macOS asks for your password.' : 'Windows asks for permission.') + '">Record now</button>') +
    '<a class="btn" href="http://' + esc(host) + '/" target="_blank" rel="noopener" data-vweb="page" title="The H’s own web page, in a new tab">Open web page</a>' +
    (rl ? '<button type="button" data-vweb="relaystop" title="' + esc(rl.url) + '">Stop relay</button><a class="btn" href="' + esc(rl.url) + '" target="_blank" rel="noopener">Open through relay</a>' :
      '<button type="button" data-vweb="relay" title="Without the recorder: opens the same page at an address on this computer and records it on the way. Use this if Record now doesn’t start.">Use the relay</button>') +
    '<button type="button" data-vweb="files"' + (vndWeb.busy === 'files' ? ' disabled' : '') + ' title="Saves the page’s own files from this H (read-only), so its functions can be listed for exactly this firmware">' + (vndWeb.busy === 'files' ? 'Saving…' : 'Save its files') + '</button></div>' +
    (c && !c.ok ? '<p class="hint bk-err">' + esc(c.error || 'The recordings couldn’t be read') + '</p>' : '') +
    (c && c.ok && c.unseen.length ? '<details class="vnd-sec" data-varea="*"' + (vndWeb.area['*'] ? ' open' : '') + '><summary title="Use these on the H’s web page while it records. Leave the ⚠ ones unless the H is spare.">Not recorded yet <span class="hint">' + c.unseen.length + '</span></summary>' + Object.keys(by).map(function (a) {
      return '<details class="vnd-sec" data-varea="' + esc(a) + '"' + (vndWeb.area[a] ? ' open' : '') + '><summary>' + esc(a) + ' <span class="hint">' + by[a].length + '</span></summary><ul class="vnd-list">' + by[a].map(function (u) {
        return '<li title="' + esc(u.path) + '">' + esc(u.name || u.path) + (u.where ? ' <span class="hint">' + esc(u.where) + '</span>' : '') +
          (u.dangerous ? ' <span class="bk-err">⚠ restarts or erases</span>' : u.write ? ' <span class="hint">· changes a setting</span>' : '') + '</li>';
      }).join('') + '</ul></details>';
    }).join('') + '</details>' : ''));
}
function vndWebSeen() {   // what the recordings hold (the helper reads the files: no processor involved)
  return DRV.post('lct', '/api/hw/hweb/coverage', {}).then(function (r) { vndWeb.cov = r; vndRender(); }, function (e) { vndWeb.cov = { ok: false, error: e.message }; vndRender(); });
}
function vndWebGo(what) {
  var host = vndWebHost(), fail = function (e) { vndWeb.busy = ''; vndRender(); toast(e.message); };
  log('h_web_page', { what: what, host: host });
  if (what === 'page') return;                                   // the link itself opens it
  if (what === 'record' || what === 'stop') {
    vndWeb.busy = 'record'; vndRender();
    var hosts = what === 'record' ? vndWebHosts(host) : [];
    if (what === 'record') log('h_web_record', { hosts: hosts });
    return vndPost('net-record', { on: what === 'record', hosts: hosts }).then(function (a) {
      vndWeb.busy = ''; if (!a.ok && a.error) toast(a.error);
      vndNet.st = a; vndNet.key = a.state; vndAutoShow(); vndRender();
      if (what === 'stop') setTimeout(vndWebSeen, 6000);          // saved and decoded by then
    }, fail);
  }
  if (what === 'relay') return vndPost('relay-start', { kind: 'hweb', target: host }).then(function (r) {
    if (!r.ok) return toast('Relay: ' + r.error);
    vnd.det.relays = r.relays || []; vndRender(); vndPoll(); toast('Relay running: Open through relay');
  }, fail);
  if (what === 'relaystop') return vndPost('relay-stop', { kind: 'hweb' }).then(function (r) { vnd.det.relays = r.relays || []; vndRender(); vndWebSeen(); }, fail);
  if (what === 'files') {
    vndWeb.busy = 'files'; vndRender();
    return DRV.post('lct', '/api/hw/hweb/pages', { host: host }).then(function (r) {
      vndWeb.busy = ''; toast(r.ok ? 'Saved ' + r.files + ' files (' + vndKb(r.bytes) + ')' : 'Couldn’t save them: ' + r.error); return vndWebSeen();
    }, fail);
  }
}
function vndBindDlg(d) {
  d.addEventListener('click', function (e) {
    var t = e.target, id = t.id;
    if (id === 'vndClose' || id === 'vndDone' || t === d) return vndClose();
    if (id === 'vndRefresh') { vnd.ifaces = null; return vndLoad(true); }
    if (id === 'vndFolder') return vndPost('open-folder', {}).then(function (r) { if (!r.ok) toast(r.error); }, function (x) { toast(x.message); });
    if (t.dataset.vfam) { vnd.fam = t.dataset.vfam; return vndRender(); }
    if (id === 'vndCopy') {
      var txt = $('vndFilter').textContent;
      if (navigator.clipboard) navigator.clipboard.writeText(txt).then(function () { toast('Filter copied'); }, function () { toast(txt); });
      else toast(txt);
      return log('vendor_filter_copy', { fam: vnd.fam });
    }
    if (id === 'vndCapGo') return vndCapture(true);
    if (id === 'vndCapStop') return vndCapture(false);
    if (id === 'vndUsbInstall') return vndUsb('install');
    if (id === 'vndUsbGo') return vndUsb(true);
    if (id === 'vndUsbStop') return vndUsb(false);
    if (id === 'vndRelayGo') return vndRelay(true);
    if (id === 'vndRelayStop') return vndRelay(false);
    var w = t.closest && t.closest('[data-vweb]'); if (w) return vndWebGo(w.dataset.vweb);
    if (t.dataset.vopen) { log('vendor_open_recording', { name: t.dataset.vopen }); vndClose(); setTab('diag'); return dgOpen(t.dataset.vopen); }
  });
  d.addEventListener('toggle', function (e) { if (e.target.dataset && e.target.dataset.vsec) vnd.open[e.target.dataset.vsec] = e.target.open; else if (e.target.dataset && e.target.dataset.varea) vndWeb.area[e.target.dataset.varea] = e.target.open; }, true);
  d.addEventListener('change', function (e) {
    var t = e.target;
    if (t.id === 'vndFile') { vndImport(t.files[0]); t.value = ''; }
    else if (t.id === 'vndKind') { vnd.kind = t.value; vndRender(); }
    else if (t.id === 'vndIface') vnd.iface = t.value;
    else if (t.id === 'vndWebSel') { vndWeb.host = t.value; vndRender(); }
  });
  d.addEventListener('input', function (e) {
    if (e.target.id === 'vndHostIp') { vnd.ip = e.target.value.trim(); var f = $('vndFilter'); if (f) f.textContent = vnd.ip ? 'host ' + vnd.ip : 'host <processor IP>'; }
    else if (e.target.id === 'vndTarget') vnd.target = e.target.value.trim();
    else if (e.target.id === 'vndRelayIp') vnd.relayIp = e.target.value.trim();
  });
  d.addEventListener('keydown', function (e) { if (e.key === 'Escape') vndClose(); });
}
function bindVendor() {
  var b = $('mbVendor'); if (b) b.onclick = vndOpen;
  document.addEventListener('click', function (e) {   // the status line's button, wherever it shows
    var t = e.target.closest && e.target.closest('[data-usbauto]'); if (t && !t.disabled) { t.disabled = true; vndAutoGo(t.dataset.usbauto); }
    t = e.target.closest && e.target.closest('[data-netauto]'); if (t && !t.disabled) { t.disabled = true; vndNetGo(); }
  });
  vndAutoPoll();
}
