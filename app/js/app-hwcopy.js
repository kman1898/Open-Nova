// app-hwcopy.js - what a processor held before Open Nova replaced it, and the way back (user, 2026-12-22: "we need to make sure we
// have a copy of all of the things that we adjust so that we can revert"). Colours have their own copies (app-colorcopy.js).
//   - Layout + port backup: read from the processor before every Send, before Send backup, before the first live edit (Unico /
//     COEX) and before a factory reset. Kept in the project (P.hwCopies; Undo never takes one away) and as a file beside the
//     day's recordings (diagnostics/<day>/layouts/). A copy equal to the newest one isn't kept twice. When the processor's
//     layout can't be read, the Send asks first.
//   - Put back: the copy goes into the project (Ctrl+Z undoes that) and out through the normal Send, with its checks and its
//     question. Registers are never replayed.
//   - Receiving-card files (.rcfgx / NCP): the cards don't give their file back, so what is kept is which file they run:
//     an NCP by its name, found in the library; otherwise the last file Open Nova sent. Each file sent joins the library, so the
//     next one has a way back. Put back opens the normal send dialog with that file and its check. Their colours are copied too.
// Owns: hc, HC_MAX, hcKey, hcPack, hcUnpack, hcSig, hcOf, hcAdd, hcMake, hcPairs, hcBefore, hcLive, hcText, hcLastFile, hcBackHtml, hcFileBefore, hcFileSent,
// hcOpen, hcShow, hcGo, hcLoad, bindHwCopy.
// Depends on (at run time): app-core (P, $, uid, esc, toast, commit, renderAll), app-log (log), app-devices (cardsOfDevice, deviceLabel,
// deviceById), app-hardware (hw, hwSend, hwPairs), app-readback (rbApply), app-redundancy (rdSendBackup, rdSentGet, rdReduPending, rdReduSet), app-rcvguard (rcvStart),
// app-colorcopy (ccMake), app-screen (scrDevices, scrLocked), drv-core (DRV).
// Classic script, not an ES module (see app-core.js); every top-level name is a shared global.
'use strict';

var hc = { dev: null, sel: null, what: 'all', live: {} }, HC_MAX = 6;   // live[processor @ address] = copied before its first live edit
function hcKey(d) { return d.id + '@' + d.hw.host + ':' + d.hw.port; }

// ------------------------------------------------------------------ the copy itself
// NovaLCT's layout record holds far more per cabinet than a Send needs: only what rbModelOf reads, cabinets as plain lists.
function hcPack(r) {
  if (!r.cards) return { cabinets: (r.cabinets || []).map(function (c) { return [c.card || 0, c.port, c.index, c.x, c.y, c.w, c.h]; }) };
  return { cards: r.cards.map(function (c) {
    return { dst: c.dst, screens: (c.screens || []).map(function (s) {
      return { UUID: s.UUID, ScreenIndex: s.ScreenIndex, ScrType: s.ScrType, CabinetCol: s.CabinetCol, CabinetRow: s.CabinetRow, ScrX: s.ScrX, ScrY: s.ScrY, VirMode: s.VirMode, DVIlist: s.DVIlist,
        cab: (s.CabinetInDevice || []).map(function (k) { return [k.DevID, k.NetPort, k.ConnectID, k.XPos, k.YPos, k.Width, k.Height, k.ColIndexInScreen, k.RowIndexInScreen, k.DviIndex]; }) };
    }) };
  }) };
}
function hcUnpack(l) {   // -> the shape readLayout answers
  if (!l.cards) return { ok: true, cabinets: l.cabinets.map(function (c) { return { card: c[0], port: c[1], index: c[2], x: c[3], y: c[4], w: c[5], h: c[6] }; }) };
  var cabs = [], cards = l.cards.map(function (c) {
    return { dst: c.dst, screens: c.screens.map(function (s) {
      var o = {}; for (var k in s) if (k !== 'cab') o[k] = s[k];
      o.CabinetInDevice = s.cab.map(function (a) {
        if (a[0] !== 255) cabs.push({ card: a[0], port: a[1], index: a[2], x: a[3], y: a[4], w: a[5], h: a[6] });
        return { DevID: a[0], NetPort: a[1], ConnectID: a[2], XPos: a[3], YPos: a[4], Width: a[5], Height: a[6], ColIndexInScreen: a[7], RowIndexInScreen: a[8], DviIndex: a[9] };
      });
      return o;
    }) };
  });
  return { ok: true, cards: cards, cabinets: cabs };
}
function hcSig(c) { return JSON.stringify([c.layout, c.pairs]); }
function hcOf(d) { return (P.hwCopies || []).filter(function (c) { return c.dev === d.id || !c.dev; }).sort(function (a, b) { return b.at - a.at; }); }
// Kept per processor and kind: the first ever, and the newest ones.
function hcAdd(c) {
  P.hwCopies = (P.hwCopies || []).concat([c]);
  var mine = P.hwCopies.filter(function (y) { return y.dev === c.dev && y.kind === c.kind; }), drop = mine.slice(1, Math.max(1, 1 + mine.length - HC_MAX));
  P.hwCopies = P.hwCopies.filter(function (y) { return drop.indexOf(y) < 0; });
  commit(); return c;
}
// -> {copy, why, empty}: copy null + empty = the processor holds nothing; copy null + why = it couldn't be read. Read-only.
function hcMake(d, name) {
  var x = DRV.of(d), ask = function (f) { try { return Promise.resolve(f()).then(null, function (e) { return { ok: false, error: e.message }; }); } catch (e) { return Promise.resolve({ ok: false, error: e.message }); } };
  if (!x.heldLayout && !x.readLayout) return Promise.resolve({ copy: null, why: 'its layout can’t be read' });
  return ask(function () { return x.heldLayout ? x.heldLayout(d) : x.readLayout(d); }).then(function (r) {
    return ask(function () { return x.heldLayout ? { ok: true, pairs: (r && r.pairs) || [] } : x.readBackup ? x.readBackup(d) : { ok: false, error: 'can’t be read' }; }).then(function (b) { return [r || {}, b || {}]; });
  }).then(function (a) {
    var r = a[0], b = a[1], why = r.ok ? '' : r.error || 'no answer';
    (r.cards || []).forEach(function (c) {   // a card that failed, or a record in another format, is not "empty"
      var m = /no layout record \((\w*)\)/.exec(c.note || '');
      if (c.error) why = why || c.error;
      else if (m && !/^(0*|f*)$/i.test(m[1])) why = why || 'it holds a layout in a format Open Nova can’t read';
    });
    var pairs = b.ok ? hcPairs(d, b) : null;
    var out = { copy: null, why: why, empty: !why && !(r.cabinets || []).length && !(pairs || []).length };
    if (!why && !out.empty) {
      var c = { id: uid(), at: Date.now(), kind: 'layout', name: name, dev: d.id, label: deviceLabel(d), model: d.model, layout: hcPack(r), pairs: pairs };
      var last = hcOf(d).filter(function (y) { return y.kind === 'layout' && y.dev === d.id; })[0];
      if (last && hcSig(last) === hcSig(c)) out.copy = last;
      else {
        out.copy = hcAdd(c);
        if (!x.heldLayout) ask(function () { return DRV.post('lct', '/api/hw/keep-layout', { name: c.label, copy: c }); });   // the file beside the recordings
      }
    }
    log('hw_copy', { processor: deviceLabel(d), name: name, cabinets: (r.cabinets || []).length, pairs: pairs ? pairs.length : null, copy: out.copy ? out.copy.id : null, empty: out.empty, error: why || undefined, backupError: b.ok ? undefined : b.error });
    return out;
  });
}
// The pairs a processor uses now. NovaLCT's record (REDU) is only written by a Save, so it is held against the sending cards' own
// backup flags; when it doesn't fit, the pairs Open Nova last sent are tried; null = not known (never a guess).
function hcPairs(d, b) {
  var norm = (b.pairs || []).map(function (q) { return q.length >= 4 ? q.slice(0, 4) : [q[0], q[1], q[0], q[2]]; }); if (!b.flagged) return norm;
  var whole = {}; (b.roles || []).forEach(function (r) { if (r.role === 'backup') whole[r.sender] = 1; });   // a backup card flags every port
  var key = function (l) { return l.filter(function (q) { return !whole[q[0]]; }).map(function (q) { return q.join(':'); }).sort().join(); }, has = key(b.flagged);
  var ends = function (l) { return key(l.map(function (q) { return [q[2], q[3]]; })); };
  if (ends(norm) === has) return norm;
  var sent = (rdSentGet(d) || []).map(function (q) { return [q.ps, q.pp, q.bs, q.bp]; });
  return ends(sent) === has ? sent : null;
}
// Before a write that replaces the layout or the pairs of processor d. Resolves to true = go on.
function hcBefore(d, name) {
  return hcMake(d, name).then(function (r) {
    if (r.copy && !r.copy.pairs) toast('⚠ ' + deviceLabel(d) + ': its port backup couldn’t be copied, only the layout');
    return !r.why || confirm('What ' + deviceLabel(d) + ' holds now couldn’t be copied: ' + r.why + '.\n\nGo on anyway? Open Nova couldn’t put the old layout back.');
  });
}
// The live edits (Unico / COEX): once per link while the app is open.
function hcLive(d) {
  var k = hcKey(d); if (hc.live[k]) return Promise.resolve(true);
  return hcBefore(d, 'Before live edits').then(function (go) { if (go) hc.live[k] = 1; return go; });
}

// ------------------------------------------------------------------ receiving-card files
function hcLastFile(d) { var c = hcOf(d).filter(function (y) { return y.kind === 'file' && y.dev === d.id && y.sent; })[0]; return c ? c.sent : null; }
// The way back shown in the send dialog. back = rcvlib.current's groups for d's cards (null = not known). ncp = the file about to go is an NCP.
function hcBackHtml(d, back, ncp) {
  var last = hcLastFile(d), bad = [], good = [];
  (back || []).forEach(function (g) {
    var f = g.files[0] || (g.ncp ? null : last);
    if (f) good.push(f.name + (g.files[0] ? '' : ', the last one Open Nova sent them')); else bad.push(g.ncp ? g.text : '');
  });
  if (!back) bad.push('');
  var once = function (n, i, a) { return a.indexOf(n) === i; }, names = bad.filter(Boolean).filter(once).join(', ');
  return '<p class="' + (bad.length ? 'rcv-back warn' : 'rcv-back hint') + '">' + (good.length ? 'To go back: ' + esc(good.filter(once).join(', ')) + ' (in the library).' : '') +
    (bad.length ? (good.length ? ' ' : '') + '⚠ The file these cabinets run now' + (names ? ' (' + esc(names) + ')' : '') + ' isn’t in the library. ' +
      (ncp ? 'Add it first, or there is no way back.' : 'Until Save, restarting the cabinets goes back; after Save there is no way back.') : '') + '</p>';
}
// Just before a file goes to d's cards: what they run now, and the colours of its screens (a file replaces those too).
function hcFileBefore(d, back, count, file) {
  var last = hcLastFile(d), had = (back || []).map(function (g) { return { text: g.text, count: g.count, ncp: g.ncp, file: g.files[0] || (g.ncp ? null : last) || null }; });
  var c = hcAdd({ id: uid(), at: Date.now(), kind: 'file', name: 'Before ' + file, dev: d.id, label: deviceLabel(d), had: had, count: count, sent: null });
  log('hw_copy_file', { processor: c.label, file: file, had: had.map(function (h) { return h.text + (h.file ? ' = ' + h.file.name : ' (no file)'); }) });
  return P.lct.filter(function (lc) { return scrDevices(lc).some(function (e) { return e.d.id === d.id; }); }).reduce(function (p, lc) {
    return p.then(function () { return ccMake(lc, 'Before ' + file, true); }).then(null, function () { /* a file is allowed without a colour copy: it brings its own colours */ });
  }, Promise.resolve()).then(function () { return c.id; });
}
// It went: the file joins the library, so the next one has a way back.
function hcFileSent(id, name, data, cabinet) {
  return DRV.post('rcv', '/api/rcv/lib/add', { name: name, data: data }).then(function (r) {
    var c = (P.hwCopies || []).filter(function (y) { return y.id === id; })[0];
    if (c && r.ok) { c.sent = { id: r.entry.id, name: r.entry.name, cabinet: cabinet }; commit(); }
  }).then(null, function () { /* helper gone */ });
}

// ------------------------------------------------------------------ Hardware card ▸ Put back…
function hcText(c) {
  if (c.kind === 'file') return (c.had || []).map(function (h) { return h.count + ' × ' + h.text + (h.file ? ' · ' + h.file.name : ' · its file isn’t in the library'); }).join(' | ') || 'the cabinets didn’t say what they run';
  var n = hcUnpack(c.layout).cabinets, ports = {}; n.forEach(function (k) { ports[k.card + ':' + k.port] = 1; });
  var p = Object.keys(ports).length;
  return n.length + ' cabinet' + (n.length === 1 ? '' : 's') + ' on ' + p + ' port' + (p === 1 ? '' : 's') + ' · ' + (c.pairs ? (c.pairs.length || 'no') + ' backup pair' + (c.pairs.length === 1 ? '' : 's') : 'port backup not copied');
}
function hcOpen(d) { hc.dev = d.id; hc.what = 'all'; var l = hcOf(d); hc.sel = l[0] ? l[0].id : null; hcShow(); $('hcDlg').hidden = false; }
function hcShow() {
  var d = deviceById(hc.dev), L = d ? hcOf(d) : [], c = L.filter(function (y) { return y.id === hc.sel; })[0], locked = scrLocked(), files = c && c.kind === 'file' ? c.had.filter(function (h) { return h.file; }) : [];
  $('hcBody').innerHTML = (L.length ? '<div class="cc-list" role="radiogroup" aria-label="Copies">' + L.map(function (y) {
    return '<label class="cc-row"><input type="radio" name="hcSel" value="' + esc(y.id) + '"' + (y.id === hc.sel ? ' checked' : '') + '><span><b>' + esc(y.name) + '</b> <span class="hint">' + esc(new Date(y.at).toLocaleString()) + (y.dev ? '' : ' · ' + esc(y.label)) + '</span><br><span class="hint">' + esc(hcText(y)) + '</span></span></label>';
  }).join('') + '</div>' : '<p class="hint">No copies yet. One is made before every Send.</p>') +
    (c && c.kind === 'layout' && c.pairs && d && DRV.caps(d).backupSend ? '<label class="cc-to">Put back <select id="hcWhat"><option value="all">Layout and port backup</option><option value="pairs"' + (hc.what === 'pairs' ? ' selected' : '') + '>Port backup only</option></select></label>' : '') +
    (c ? '<p class="hint">' + (c.kind === 'file' ? (files.length ? 'Opens the send dialog with ' + esc(files[0].file.name) + '.' : 'No file to put back.') : 'It goes into the project (Ctrl+Z undoes that), then to the processor: it asks first.') + (locked ? ' Unlock sending first (Settings ▸ Alpha ▸ Allow sending).' : '') + '</p>' : '');
  $('hcGo').disabled = !c || locked || (c.kind === 'file' && !files.length);
}
function hcGo() {
  var d = deviceById(hc.dev), c = d && hcOf(d).filter(function (y) { return y.id === hc.sel; })[0]; if (!c) return Promise.resolve(false);
  if (hw.busy) { toast('Wait — another operation is still running'); return Promise.resolve(false); }
  if (c.kind === 'file') {
    var h = c.had.filter(function (x) { return x.file; })[0]; if (!h) return Promise.resolve(false);
    return DRV.post('rcv', '/api/rcv/lib/get', { id: h.file.id }).then(function (r) {
      if (!r.ok) { toast(h.file.name + ' is no longer in the library'); return false; }
      $('hcDlg').hidden = true; rcvStart(r.name, r.data, h.file.cabinet || 0, [d.id]); return true;
    }, function (e) { toast('Helper not reachable: ' + e.message); return false; });
  }
  var r = hcUnpack(c.layout), n = cardsOfDevice(d).length, over = function (i) { return i >= n; };
  if (r.cabinets.some(function (k) { return over(k.card); }) || (c.pairs || []).some(function (q) { return over(q[0]) || over(q[2]); })) { toast('This copy is from a processor with more cards than ' + deviceLabel(d)); return Promise.resolve(false); }
  $('hcDlg').hidden = true; log('hw_copy_put_back', { processor: deviceLabel(d), copy: c.name, made: c.at, what: hc.what });
  var send;
  if (hc.what === 'pairs' && c.pairs) {
    var cards = cardsOfDevice(d), mine = function (i) { return cards.indexOf(i) >= 0; }, b = P.backup || (P.backup = { mode: 'port', pairs: [], cards: [] });
    b.mode = 'port'; b.pairs = (b.pairs || []).filter(function (q) { return !mine(q.ms) && !mine(q.bs); }).concat(c.pairs.map(function (q) { return { ms: cards[q[0]], mp: q[1], bs: cards[q[2]], bp: q[3] }; }));
    commit(); renderAll(); send = rdSendBackup(d);
  } else {
    rbApply([{ d: d, r: r, bk: c.pairs ? { ok: true, pairs: c.pairs } : null }], 'put back: ' + c.name);
    d = deviceById(hc.dev);   // rbApply replaced the project: the processor's object is a new one
    // NovaLCT's stored pairs record must follow, or its next start would show the pairs just taken off: this Send writes it (rdReduPending)
    var was = rdReduPending(d), redo = c.pairs && DRV.caps(d).backupSend && !DRV.caps(d).simulated; if (redo) rdReduSet(d, hwPairs(d).slice());
    send = hwSend(d, false).then(function (ok) { if (!ok && redo) rdReduSet(d, was); return ok; });
  }
  return send.then(function (ok) {
    if (!ok) toast('⚠ Not sent to ' + deviceLabel(d) + '. The project has the old layout now — Ctrl+Z goes back');
    return ok;
  });
}
function hcLoad(text, name) {   // a file from diagnostics/<day>/layouts
  var j; try { j = JSON.parse(text); } catch (e) { j = null; }
  var c = j && j.format === 'open-nova-layout' ? j.copy : null, l = c && c.layout, good = false, num = function (v) { return typeof v === 'number'; };
  try {
    good = !!l && !!(l.cards || l.cabinets) && hcUnpack(l).cabinets.every(function (k) { return [k.card, k.port, k.index, k.x, k.y, k.w, k.h].every(num); }) &&
      (!c.pairs || c.pairs.every(function (q) { return q.length === 4 && q.every(num); }));
  } catch (e) { good = false; }
  if (!good) { toast(name + ' isn’t a saved layout copy'); return null; }
  return hcAdd({ id: uid(), at: +c.at || Date.now(), kind: 'layout', name: String(c.name || name).slice(0, 60) + ' (file)', dev: null, label: String(c.label || '').slice(0, 60), model: c.model, layout: l, pairs: c.pairs || null });
}
function bindHwCopy() {
  var d = document.createElement('div'); d.id = 'hcDlg'; d.className = 'logdlg rcv-dlg'; d.hidden = true;
  d.setAttribute('role', 'dialog'); d.setAttribute('aria-label', 'Put back');
  d.innerHTML = '<div class="logbox keysbox svc-box"><div class="loghead"><b>Put back what it held</b><span class="grow"></span><button id="hcClose" title="Close (Esc)">×</button></div>' +
    '<div id="hcBody" class="keysbody"></div><div class="rcv-foot"><button id="hcOpenFile" title="A copy from diagnostics ▸ day ▸ layouts">Load file…</button><span class="grow"></span><button id="hcGo" class="primary">Put back</button></div></div>';
  document.body.appendChild(d);
  var i = document.createElement('input'); i.type = 'file'; i.id = 'hcFileIn'; i.accept = '.json'; i.hidden = true; document.body.appendChild(i);
  i.onchange = function () {
    var f = this.files[0], rd = new FileReader(); if (!f) return;
    rd.onload = function () { var c = hcLoad(rd.result, f.name); if (c) { hc.sel = c.id; hcShow(); } };
    rd.onerror = function () { toast('Couldn’t read ' + f.name); };
    rd.readAsText(f);
  };
  $('hcClose').onclick = function () { d.hidden = true; }; $('hcGo').onclick = function () { hcGo(); };
  $('hcOpenFile').onclick = function () { i.value = ''; i.click(); };
  d.addEventListener('change', function (e) {
    if (e.target.name === 'hcSel') { hc.sel = e.target.value; hc.what = 'all'; hcShow(); }
    if (e.target.id === 'hcWhat') hc.what = e.target.value;
  });
}
