// app-preshow.js - the pre-show check (design phase 9): one button on the Monitor tab that goes through everything
// that can bite before doors open, per processor, and says what to do: not linked or not answering, panels placed
// ≠ detected, the processor's layout ≠ the project (where it can be read back), unsaved changes, backup not verified or
// its cables down, cabinets on backup / dark / hot / with bit errors, the project's own problems (capacity, wiring),
// and a blackout / freeze / test pattern still on. Read-only: it never writes to a processor.
// The result can be downloaded as an HTML report.
// Owns: pre, preCheck, preHtml, preReportDownload, preProgressHtml (+ preStage, preOf, preDraw, prePoll, PRE_STEPS).
// Depends on: app-core (P, ui, $, esc, fmt, toast), app-log (log), app-geometry (allCells), app-capacity (portUsage,
// problems, portLabel), app-hardware (hw, hwPortCells, hwTileProblem, hwDetectedOf), app-health (hlt, hltPoll, hltWhere),
// app-redundancy (rd), app-display (disp), app-hardware (HW_HELPER), app-dashboard (renderDashboard), app-processors (cardsOfDevice, deviceLabel, procModel), drv-core (DRV), all at run time.
// Classic script, not an ES module (see app-core.js); every top-level name is a shared global.
'use strict';

var pre = { running: false, result: null, stage: {}, prog: {} };   // result = { at, items: [{level: ok|warn|err, dev, text, fix}] }

// ---- progress (user, 2026-12-30: "We need a check progress bar"; an H5's 402 cabinets took 85 s with nothing moving)
// Per processor the step it is on (pre.stage[id] = waiting | detect | health | layout | done); within a step the helper's
// own count (GET /api/hw/progress: per link "host:port" {what, done, total}), polled while the check runs.
var PRE_STEPS = { waiting: [0, 0, 'Waiting for a reading in progress'], detect: [0, 0.12, 'Finding cabinets'], health: [0.12, 0.78, 'Reading cabinets'],
  layout: [0.9, 0.1, 'Reading the layout'], done: [1, 0, 'Done'], failed: [1, 0, 'Not answering — skipped'] };
function preStage(d, k) { pre.stage[d.id] = k; preDraw(); }
function preOf(d) {   // -> {f (0..1), text} for processor d
  var k = pre.stage[d.id] || 'waiting', st = PRE_STEPS[k], g = d.hw && pre.prog[d.hw.host + ':' + d.hw.port];
  var mine = g && g.total && ((k === 'detect' && /^Finding/.test(g.what)) || (k === 'health' && /^Reading cab/.test(g.what)) || (k === 'layout' && /layout/.test(g.what)));
  var f = st[0] + st[1] * (mine ? Math.min(1, g.done / g.total) : 0);
  return { f: f, text: st[2] + (mine && k === 'health' ? ' · ' + Math.min(g.done + 1, g.total) + ' of ' + g.total : mine && k === 'detect' ? ' · port ' + Math.min(g.done + 1, g.total) + ' of ' + g.total : '') };
}
// the processors the check goes through: online, the ones shown (a processor of the project not found on the network is
// one line, not checked: an old H2 left in the project showed as a second processor in the check, 2026-12-30)
function preDevices() { return typeof olShownDevices === 'function' ? olShownDevices() : P.devices; }
function preProgressHtml() {
  var ds = preDevices().filter(function (d) { return d.hw; });
  var all = ds.length ? ds.reduce(function (a, d) { return a + preOf(d).f; }, 0) / ds.length : 0;
  return '<div class="pre-prog" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + Math.round(all * 100) + '">' +
    '<div class="pre-bar"><i style="width:' + (all * 100).toFixed(1) + '%"></i></div>' +
    ds.map(function (d) { var o = preOf(d); return '<p class="pre-step"><b>' + esc(deviceLabel(d)) + '</b> <span class="hint">' + esc(o.text) + '</span><span class="grow"></span><span class="hint">' + Math.round(o.f * 100) + ' %</span></p>'; }).join('') + '</div>';
}
// only the bar and its lines are redrawn (the Monitor page around it stays as it is)
function preDraw() {
  var els = document.querySelectorAll('.pre-prog'); if (!els.length || !pre.running) return;
  var h = preProgressHtml(); Array.prototype.forEach.call(els, function (e) { e.outerHTML = h; });
}
function prePoll() {
  if (!pre.running) return;
  fetch(HW_HELPER + '/api/hw/progress').then(function (r) { return r.json(); }).then(function (j) { pre.prog = (j && j.progress) || {}; preDraw(); }, function () {})
    .then(function () { if (pre.running) pre.timer = setTimeout(prePoll, 500); });
}

// Resolves once nothing is in flight for that test (a running reading must finish, so the check never judges stale data).
function preWait(busy) { return new Promise(function (ok) { (function loop(n) { if (!busy() || n > 600) ok(); else setTimeout(function () { loop(n + 1); }, 100); })(0); }); }
function preCheck() {
  if (pre.running) return pre.promise || Promise.resolve();
  pre.running = true; pre.stage = {}; pre.prog = {}; prePoll();
  if (typeof renderHealth === 'function') renderHealth();
  if (typeof renderDashboard === 'function' && ui.tab === 'dashboard') renderDashboard();
  var items = [], add = function (level, dev, text, fix) { items.push({ level: level, dev: dev, text: text, fix: fix || '' }); };
  var cellsBy = allCells(), use = portUsage(cellsBy), cells = hwPortCells();
  problems(cellsBy, use).forEach(function (p) { add('err', 'Project', p, 'Fix it on the Layout tab, then Send.'); });
  if (disp.mode !== 'normal' || disp.pattern) add('warn', 'Show', disp.pattern ? 'A test pattern is on' : disp.mode === 'blackout' ? 'Blackout is on' : 'Freeze is on', 'Press Normal (Alt+N).');
  (typeof olGone === 'function' ? olGone() : []).forEach(function (d) {
    add('warn', deviceLabel(d), 'In the project but not found on the network — not checked', 'Remove it from the project if it’s no longer used (Device tab), or check its network.');
  });
  var jobs = preDevices().map(function (d) {
    var name = deviceLabel(d), mine = cardsOfDevice(d);
    var placed = Object.keys(cells).filter(function (k) { return mine.indexOf(+k.split(':')[0]) >= 0; });
    if (!d.hw) { add('warn', name, 'Not linked — nothing on this processor was checked', 'Device tab → Hardware → Find processors.'); return Promise.resolve(); }
    preStage(d, 'waiting');
    if (DRV.caps(d).simulated) add('warn', name, 'Linked to a simulated processor', 'Link the real one before the show.');
    // health first (fresh read), then everything that uses it
    return preWait(function () { return (hw.watch[d.id] || {}).inflight; })
      .then(function () { if (hw.live[d.id]) return null; preStage(d, 'detect'); return hwDetect(d, true); })
      .then(function () { preStage(d, 'waiting'); return preWait(function () { return (hlt.watch[d.id] || {}).inflight; }); })
      .then(function () { preStage(d, 'health'); return hltPoll(d); }).then(function () {
      var w = hlt.watch[d.id] || {}, h = hlt.by[d.id];
      preStage(d, (w.busy && w.busyWhy) || w.err ? 'failed' : 'layout');   // one that doesn't answer stops here (not "Reading the layout")
      if (w.busy && w.busyWhy) { add('warn', name, 'Not checked: ' + w.busyWhy.split(' — ')[0].replace(/^busy: /, ''), 'Close that program, then run the check again.'); return; }
      if (w.err) { add('err', name, hwErrText(w.err), 'Check the network and the processor’s power; is the helper running?'); return; }
      // placed vs detected
      if (!hw.live[d.id]) add('warn', name, 'Cabinets not detected yet', 'Hardware card → Detect now.');
      else placed.forEach(function (k) {
        var sp = k.split(':'), why = hwTileProblem(+sp[0], +sp[1]);
        var det = hwPortDetected(+sp[0], +sp[1]) || [], nm = (cells[k] || []).length;
        if (why) add('err', name, portLabel(+sp[0], +sp[1]) + ': ' + why, /crossed/.test(why) ? (alarmInfo('ports 1 and 2 crossed') || {}).suggestion : 'Check the cabling on that port, or fix the layout.');
        else if (det.length > nm) add('warn', name, portLabel(+sp[0], +sp[1]) + ': ' + nm + ' cabinets mapped, ' + det.length + ' answer', 'The cable has cabinets the layout doesn’t map (they’re still monitored): check which cable is in which port, or fix the layout and Send.');
        else if (!(hwPortDetected(+sp[0], +sp[1]) || []).length) add('err', name, portLabel(+sp[0], +sp[1]) + ': cabinets placed, none detected', 'Check the cable and power on that port.');
      });
      if (hw.unsaved && hw.unsaved[d.id]) add('warn', name, 'Changes not saved on the processor (' + (hw.unsaved[d.id].why || 'edits') + ')', 'Save, or a power cycle can lose them.');
      // backup
      var pairs = P.backup && P.backup.mode === 'port' ? P.backup.pairs.filter(function (q) { return mine.indexOf(q.ms) >= 0; }) : [];
      if (pairs.length && !(rd.verified && rd.verified[d.id])) add('warn', name, pairs.length + ' backup pair(s) not verified this session', 'Backup tab → press Verify, look at the wall, then press Verify again.');
      if (h) {
        // a whole fibre down (app-health.js hltFiber) is one line, as on Monitor, not one per port
        h.events.forEach(function (e) {
          if (e.cardWide) add(e.level === 'error' ? 'err' : 'warn', name, hltWhere(e) + ': ' + e.text, (alarmInfo(e.text) || {}).suggestion || '');
        });
        h.ports.forEach(function (p) {
          if (p.backup && p.backup.link === false && !p.backupOpt) add('err', name, portLabel(p.card, p.port) + ': backup port ' + portLabel(p.backup.card, p.backup.port) + ' has no link', 'Plug in the backup cable.');
          if (!p.opt && !/^(ok|redundant, ok)$/.test(p.link || 'ok')) add('err', name, portLabel(p.card, p.port) + ': ' + p.link, (alarmInfo(p.link) || {}).suggestion || '');
        });
        var s = h.sum || {};
        if (s.dark) add('err', name, s.dark + ' cabinet(s) dark', (alarmInfo('dark') || {}).suggestion);
        if (s.backup) add('warn', name, s.backup + ' cabinet(s) fed from backup', (alarmInfo('running on backup') || {}).suggestion);
        if (s.err) add('err', name, s.err + ' cabinet(s) with temperature / voltage errors', 'See the Monitor events.');
        else if (s.warn) add('warn', name, s.warn + ' cabinet(s) with temperature / voltage warnings', 'See the Monitor events.');
        var be = h.cabinets.filter(function (c) { return c.bitErrors; }).length;
        if (be) add('warn', name, be + ' cabinet(s) report bit errors', (alarmInfo('bit errors') || {}).suggestion);
      }
      // the processor's own layout vs the project (drivers that can read it back)
      var drv = DRV.of(d);
      if (!drv.readLayout || DRV.caps(d).simulated) { preStage(d, 'done'); return; }
      return drv.readLayout(d).then(function (r) {
        preStage(d, 'done');
        if (!r.ok) { add('warn', name, 'Couldn’t read the layout back: ' + r.error); return; }
        var got = {}; r.cabinets.forEach(function (c) { var k = mine[c.card || 0] + ':' + c.port; got[k] = (got[k] || 0) + 1; });
        var diff = Object.keys(cells).filter(function (k) { return mine.indexOf(+k.split(':')[0]) >= 0; }).concat(Object.keys(got))
          .filter(function (k, i, a) { return a.indexOf(k) === i && (cells[k] || []).length !== (got[k] || 0); });
        if (diff.length) add('err', name, 'The processor’s layout differs from the project on ' + diff.length + ' port(s) (' + diff.slice(0, 3).map(function (k) { return portLabel(+k.split(':')[0], +k.split(':')[1]); }).join(', ') + ')', 'Send the layout (or Compare to see the differences).');
      }, function (e) { add('warn', name, 'Couldn’t read the layout back: ' + e.message); });
    });
  });
  return (pre.promise = Promise.all(jobs).then(function () {
    var order = { err: 0, warn: 1, ok: 2 };
    items.sort(function (a, b) { return order[a.level] - order[b.level]; });
    if (!items.length) add('ok', 'All', 'Everything checked is fine', '');
    pre.result = { at: Date.now(), items: items }; pre.running = false; clearTimeout(pre.timer);
    var n = items.filter(function (x) { return x.level === 'err'; }).length, m = items.filter(function (x) { return x.level === 'warn'; }).length;
    log('preshow_check', { errors: n, warnings: m });
    toast(n ? 'Pre-show check: ' + n + ' problem(s), ' + m + ' warning(s)' : m ? 'Pre-show check: ' + m + ' warning(s)' : 'Pre-show check: all fine');
    if (typeof renderHealth === 'function') renderHealth();
  }).catch(function (e) {   // never leave the check "running"
    pre.running = false; clearTimeout(pre.timer); log('preshow_check', { error: e.message }); toast('Pre-show check failed: ' + e.message);
    if (typeof renderHealth === 'function') renderHealth();
  }));
}

function preHtml() {
  if (pre.running) return '<div class="pre-card"><div class="pre-h"><b>Pre-show check</b><span class="hint">checking…</span></div>' + preProgressHtml() + '</div>';
  var r = pre.result; if (!r) return '';
  var n = r.items.filter(function (x) { return x.level === 'err'; }).length, m = r.items.filter(function (x) { return x.level === 'warn'; }).length;
  return '<div class="pre-card"><div class="pre-h"><b>Pre-show check</b><span class="hint">' + new Date(r.at).toLocaleTimeString() + ' · ' + (n ? n + ' problem' + (n === 1 ? '' : 's') : 'no problems') + (m ? ', ' + m + ' warning' + (m === 1 ? '' : 's') : '') + '</span>' +
    '<span class="grow"></span><button class="mini" data-pre="report" title="Download this check as an HTML report">Report</button><button class="mini" data-pre="close">Close</button></div>' +
    '<ul class="pre-list">' + r.items.map(function (x) {
      return '<li class="' + x.level + '"><span class="pre-dot"></span><span><b>' + esc(x.dev) + '</b> · ' + esc(x.text) + (x.fix ? '<br><span class="hint">' + esc(x.fix) + '</span>' : '') + '</span></li>';
    }).join('') + '</ul></div>';
}
function preReportDownload() {
  var r = pre.result; if (!r) return;
  var lv = { err: 'Problem', warn: 'Warning', ok: 'OK' };
  var html = '<!doctype html><meta charset="utf-8"><title>Pre-show check — ' + esc(P.name) + '</title>' +
    '<style>body{font:14px system-ui,sans-serif;margin:24px;color:#222}td,th{padding:6px 10px;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}.err{color:#b42318}.warn{color:#9a6700}.ok{color:#1a7f37}</style>' +
    '<h1>Pre-show check — ' + esc(P.name) + '</h1><p>' + esc(new Date(r.at).toLocaleString()) + ' · Open Nova</p>' +
    '<h2>Processors</h2><ul>' + P.devices.map(function (d) { return '<li>' + esc(deviceLabel(d)) + ' — ' + esc(procModel(d.model).name) + (d.hw ? ' · ' + esc(d.hw.name + ' ' + d.hw.host) : ' · not linked') + '</li>'; }).join('') + '</ul>' +
    '<h2>Results</h2><table><tr><th>Level</th><th>Where</th><th>What</th><th>What to do</th></tr>' + r.items.map(function (x) {
      return '<tr class="' + x.level + '"><td>' + lv[x.level] + '</td><td>' + esc(x.dev) + '</td><td>' + esc(x.text) + '</td><td>' + esc(x.fix) + '</td></tr>';
    }).join('') + '</table>';
  var a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([html], { type: 'text/html' }));
  a.download = (P.name || 'project').replace(/[^\w.-]+/g, '_') + '_preshow_' + new Date(r.at).toISOString().slice(0, 16).replace(/[:T]/g, '-') + '.html';
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
}
