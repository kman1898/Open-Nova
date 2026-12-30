// app-colorcopy.js - saved colours: a copy of everything Open Nova changes on a screen's colours, and the way back (user,
// 2026-12-22: "we need to make sure we have a copy of all of the things that we adjust so that we can revert … each screen may
// have different values, so being able to apply it per screen or panel type").
//   - Made by itself before the first colour change to a screen (once per link while the app is open) and before every LUT; by hand
//     with Save a copy. Kept in the project (P.colorCopies; Undo never takes one away) and, for NovaLCT processors, as a
//     file beside the day's recordings (diagnostics/<day>/colors/).
//   - NovaLCT: the cards' own bytes per port and panel type (novalink.color_copy: gamma tables, brightness, R / G / B, colour
//     space, low latency), put back byte for byte. Unico / COEX: the screen's values, set again.
//   - Put back: onto the whole screen, or one panel type of it, or that panel type on every screen. The helper checks that each
//     card is the kind the copy came from. Nothing is saved to flash.
// Also here: which cabinets of a port are which panel type (ccSplit), so a gamma or LUT is scaled for each type by itself.
// Owns: cc, CC_PARTS, CC_AUTO_MAX, ccPlaces, ccTypes, ccSplit, ccHint, ccById, ccMake, ccBefore, ccKeep, ccMatch, ccScope, ccScopes, ccRestore, ccText,
// ccFieldHtml, ccList, ccOpen, ccShow, ccGo, ccSaveFile, ccLoad, bindColorCopy.
// Depends on (at run time): app-core (P, ui, $, uid, esc, toast, commit, renderAll), app-log (log), app-geometry (allCells), app-capacity
// (panelOf), app-devices (cardsOfDevice, deviceLabel), app-health (hltCellAt), app-hardware (hwBegin, hwEnd), app-save (hwMarkUnsaved),
// app-screen (scr, scrLc, scrDevices, scrKey, scrApplied, scrAppliedStore, scrField, scrFmt, scrSupports, scrLocked), app-scr-io (download),
// drv-core (DRV), drv-lct (DRV_LCT).
// Classic script, not an ES module (see app-core.js); every top-level name is a shared global.
'use strict';

var cc = { had: {}, sel: null, to: 'screen', lc: null };
var CC_PARTS = [['levels', 'Brightness and colour temperature'], ['gamma', 'Gamma'], ['gamut', 'Gamut'], ['latency', 'Low latency']];
var CC_AUTO_MAX = 12;   // automatic copies kept per screen: the oldest one always stays (the wall before Open Nova touched it)

// ------------------------------------------------------------------ panel types on the ports
// {'card:port': [{index, screen, type, name}]}: every wired cabinet in cable order. A type is a panel of the library, plus the
// size where a cabinet differs from it (read-back layouts); turned cabinets are the same type.
function ccPlaces() {
  var by = {}, cells = allCells(), asc = function (a, b) { return a - b; };
  P.screens.forEach(function (s) {
    var pn = panelOf(s), base = [pn.w, pn.h].sort(asc).join('x');
    (cells[s.id] || []).forEach(function (c) {
      var at = hltCellAt(c); if (!at) return;
      var size = [c.w, c.h].sort(asc).join('x'), odd = size !== base, k = at.card + ':' + at.port;
      (by[k] || (by[k] = [])).push({ index: at.index, screen: s.screenId, type: (pn.id || 'panel') + (odd ? ':' + size : ''), name: (pn.name || 'Panel') + (odd ? ' ' + c.w + '×' + c.h : '') });
    });
  });
  Object.keys(by).forEach(function (k) { by[k].sort(function (a, b) { return a.index - b.index; }); });
  return by;
}
function ccTypes(lc) {   // the panel types of a screen: [{type, name}]
  var by = ccPlaces(), seen = {}, out = [];
  Object.keys(by).forEach(function (k) { by[k].forEach(function (x) { if (x.screen === lc.id && !seen[x.type]) { seen[x.type] = 1; out.push({ type: x.type, name: x.name }); } }); });
  return out;
}
// Ports of processor d (as scrDevices gives them; lc on each = the screen) -> one part per panel type: {card, port, type, cards}, cards =
// null for the whole port, else the cabinets of that screen and type on it (their place on the cable). type: only that one.
function ccSplit(d, ports, type) {
  var by = ccPlaces(), idx = cardsOfDevice(d), out = [];
  ports.forEach(function (p) {
    var all = by[idx[p.card] + ':' + p.port] || [], types = {};
    all.forEach(function (x) { if (!p.lc || x.screen === p.lc) (types[x.type] || (types[x.type] = [])).push(x.index); });
    var keys = Object.keys(types);
    if (!keys.length) { if (!type) out.push({ card: p.card, port: p.port, type: '', cards: null }); return; }
    keys.forEach(function (t) { if (!type || t === type) out.push({ card: p.card, port: p.port, type: t, cards: types[t].length === all.length ? null : types[t] }); });
  });
  return out;
}
// The gamma top a part really has (for a table that now ends lower: a LUT), from its latest copy with a plain gamma: {peak, kind} or null.
function ccHint(d, part) {
  for (var i = (P.colorCopies || []).length - 1; i >= 0; i--) {
    var dv = P.colorCopies[i].devs.filter(function (x) { return x.dev === d.id; })[0];
    var g = dv && (dv.groups || []).filter(function (x) { return x.peak && x.gamma >= 10 && x.gamma <= 40 && x.at.some(function (a) { return a[0] === part.card && a[1] === part.port && a[2] === part.type; }); })[0];
    if (g) return { peak: g.peak, kind: g.kind };
  }
  return null;
}

// ------------------------------------------------------------------ making a copy
function ccById(id) { return (P.colorCopies || []).filter(function (c) { return c.id === id; })[0] || null; }
// -> {copy, failed: ['processor: why']} (copy null = nothing could be read). Read-only on the processors.
function ccMake(lc, name, auto) {
  var devs = scrDevices(lc).filter(function (e) { return e.d.hw; }), failed = [], got = [];
  return Promise.all(devs.map(function (e) {
    var x = DRV.of(e.d), call;
    try { call = x.colorCopy ? x.colorCopy(e.d, ccSplit(e.d, e.ports), lc.name) : x.readColor ? x.readColor(e.d, e.ports) : { ok: false, error: 'its colours can’t be read' }; } catch (err) { call = { ok: false, error: err.message }; }
    return Promise.resolve(call).then(function (r) { return r; }, function (err) { return { ok: false, error: err.message }; }).then(function (r) {
      if (!r || !r.ok) return failed.push(deviceLabel(e.d) + ': ' + ((r && r.error) || 'no answer'));
      (r.failed || []).forEach(function (f) { failed.push(deviceLabel(e.d) + ' ' + f); });
      var vals = null;
      if (!r.groups) { vals = {}; Object.keys(r.values || {}).forEach(function (k) { if (scrField(k) && r.values[k] !== null && r.values[k] !== undefined) vals[k] = r.values[k]; }); }
      if (r.groups || Object.keys(vals).length) got.push({ dev: e.d.id, label: deviceLabel(e.d), groups: r.groups || null, values: vals, file: r.file || '' });
    });
  })).then(function () {
    log('color_copy', { screen: lc.name, name: name, auto: !!auto, processors: got.map(function (g) { return g.label; }), files: got.map(function (g) { return g.file; }), failed: failed });
    if (!got.length) return { copy: null, failed: failed.length ? failed : ['no linked processor drives ' + lc.name] };
    var c = { id: uid(), at: Date.now(), name: name, auto: !!auto, screen: lc.id, screenName: lc.name, types: ccTypes(lc), devs: got };
    P.colorCopies = (P.colorCopies || []).concat([c]);
    var used = {}; (P.lct || []).forEach(function (l) { if (l.lut) used[l.lut.copyId] = 1; });
    var autos = P.colorCopies.filter(function (y) { return y.auto && y.screen === lc.id; });
    var drop = autos.slice(1, Math.max(1, 1 + autos.length - CC_AUTO_MAX)).filter(function (y) { return !used[y.id]; });
    P.colorCopies = P.colorCopies.filter(function (y) { return drop.indexOf(y) < 0; });
    commit(); return { copy: c, failed: failed };
  });
}
// Before a colour change goes to processor d: the copy, once per link and screen while the app is open. Resolves to '' (go on)
// or why not: on NovaLCT processors a change other than brightness waits for a copy that worked.
function ccBefore(d, lc, action) {
  var key = scrKey(d, lc);
  if (!cc.had[key]) {
    var p = ccMake(lc, 'Before changes', true).then(function (r) {
      var mine = !!r.copy && r.copy.devs.some(function (x) { return x.dev === d.id; });
      if (r.failed.length) toast('⚠ Not everything on ' + lc.name + ' could be copied first: ' + r.failed[0]);
      if (!mine) setTimeout(function () { delete cc.had[key]; }, 5000);   // tried again with a later change
      return { devs: r.copy ? r.copy.devs.map(function (x) { return x.dev; }) : [], why: r.failed[0] || 'no answer' };
    }, function (e) { delete cc.had[key]; return { devs: [], why: e.message }; });
    scrDevices(lc).forEach(function (e) { if (e.d.hw) cc.had[scrKey(e.d, lc)] = p; });
    cc.had[key] = p;
  }
  return cc.had[key].then(function (r) { return r.devs.indexOf(d.id) >= 0 || action === 'brightness' || !DRV.of(d).colorCopy ? '' : 'not sent: its colours couldn’t be copied first (' + r.why + ')'; });
}
function ccKeep(before) {   // Undo / Redo change the project, never the copies of what is on the wall
  try { var was = JSON.parse(before); if (was.colorCopies) P.colorCopies = was.colorCopies; if (was.hwCopies) P.hwCopies = was.hwCopies; } catch (e) { /* not a project */ }
}

// ------------------------------------------------------------------ putting one back
// Which saved group a part takes: its own place on its own processor; else the same panel type; a loaded file (no processor):
// its place, else its only group. The helper still checks the kind of card. -1 = none.
function ccMatch(list, d, part) {
  var at = function (g, loose) { return g.at.some(function (a) { return a[0] === part.card && a[1] === part.port && (loose || a[2] === part.type); }); }, i;
  for (i = 0; i < list.length; i++) if (list[i].dev === d.id && at(list[i].g)) return i;
  if (part.type) for (i = 0; i < list.length; i++) if (list[i].g.at.some(function (a) { return a[2] === part.type; })) return i;
  for (i = 0; i < list.length; i++) if (!list[i].dev && at(list[i].g, true)) return i;
  return list.length === 1 && !list[0].dev ? 0 : -1;
}
// The screens and panel type behind a choice of "Onto": 'screen' | 't:<type>' (on lc) | 'a:<type>' (on every screen).
function ccScope(v, lc) {
  var t = v.slice(2);
  if (v.slice(0, 2) === 't:') return { lcs: [lc], type: t };
  if (v.slice(0, 2) === 'a:') return { lcs: P.lct.filter(function (l) { return ccTypes(l).some(function (x) { return x.type === t; }); }), type: t };
  return { lcs: [lc], type: '' };
}
function ccScopes(lc) {
  var mine = ccTypes(lc), out = [['screen', lc.name + (mine.length > 1 ? ' (all panel types)' : '')]];
  if (mine.length > 1) mine.forEach(function (t) { out.push(['t:' + t.type, t.name + ' on ' + lc.name]); });
  mine.forEach(function (t) { if (P.lct.some(function (l) { return l !== lc && ccTypes(l).some(function (x) { return x.type === t.type; }); })) out.push(['a:' + t.type, t.name + ' on every screen']); });
  return out;
}
// -> {ok, done, msgs}. Writes; not saved to flash.
function ccRestore(copy, scope, parts) {
  var list = [], msgs = [], done = 0, chain = Promise.resolve(), has = function (p) { return parts.indexOf(p) >= 0; };
  var GROUP = { brightness: 'levels', colorTemp: 'levels', gamma: 'gamma', gamut: 'gamut', llSender: 'latency', llRx: 'latency', bitDepth: 'latency' };
  copy.devs.forEach(function (x) { (x.groups || []).forEach(function (g) { list.push({ dev: x.dev, g: g }); }); });
  var one = function (lc, e) {
    var d = e.d, x = DRV.of(d), say = function (t) { msgs.push(deviceLabel(d) + ': ' + t); };
    var after = function () {   // what is applied is read again; nothing wanted here overrides it
      var ap = scrApplied(d, lc);
      Object.keys(GROUP).forEach(function (k) { if (k !== 'bitDepth' && has(GROUP[k])) { delete ap[k]; if (lc.color) delete lc.color[k]; } });
      delete scr.readDone[scrKey(d, lc)];
      if (lc.lut && has('gamma') && has('gamut') && (!scope.type || scope.type === lc.lut.type)) delete lc.lut;
      done++; hwMarkUnsaved(d, 'Saved colours'); scrAppliedStore();
    };
    if (x.colorRestore) {
      var use = [], sp = ccSplit(d, e.ports, scope.type).filter(function (p) {
        var i = ccMatch(list, d, p); if (i < 0) return false;
        if (use.indexOf(i) < 0) use.push(i);
        p.use = use.indexOf(i); return true;
      });
      if (!sp.length) return say('nothing in this copy for it');
      return x.colorRestore(d, sp, use.map(function (i) { return list[i].g; }), parts).then(function (r) {
        if (!r.ok) return say(r.error || 'refused');
        after(); (r.skipped || []).forEach(say);
        if ((r.unverified || []).length) say('reads back differently on ' + r.unverified.join(', '));
      }, function (err) { say(err.message); });
    }
    var vals = copy.devs.filter(function (y) { return y.values; }), src = vals.filter(function (y) { return y.dev === d.id; })[0] || vals[0];
    if (!src) return say('this copy is from another kind of processor');
    if (scope.type && ccTypes(lc).length > 1) return say('its colours are for the whole screen, not one panel type');
    var had = 0, c2 = Promise.resolve();
    Object.keys(src.values).forEach(function (k) {
      var f = scrField(k), v = src.values[k]; if (!has(GROUP[k]) || !scrSupports(d, f) || (k === 'bitDepth' && v === P.bitDepth)) return;
      c2 = c2.then(function () { return f.cap === 'll' ? x.lowLatency(d, f.which, !!v, e.ports) : x.screenSet(d, f.act, v, e.ports); }).then(function (r) {
        if (!r || !r.ok) return say(f.label + ' — ' + ((r && r.error) || 'refused'));
        had++; if (k === 'bitDepth') P.bitDepth = v;
      }, function (err) { say(f.label + ' — ' + err.message); });
    });
    return c2.then(function () { if (had) after(); });
  };
  scope.lcs.forEach(function (lc) { scrDevices(lc).forEach(function (e) { if (e.d.hw) chain = chain.then(function () { return one(lc, e); }); }); });
  return chain.then(function () {
    log('color_restore', { copy: copy.name, made: copy.at, screens: scope.lcs.map(function (l) { return l.name; }), type: scope.type, parts: parts, processors: done, problems: msgs });
    if (!done && !msgs.length) msgs.push('no linked processor');
    if (done) commit();
    return { ok: done > 0, done: done, msgs: msgs };
  });
}

// ------------------------------------------------------------------ Screen Settings ▸ Saved colours (the app)
function ccText(copy) {   // what a copy holds, in one line (each panel type named when there are several)
  var names = {}, many = (copy.types || []).length > 1; (copy.types || []).forEach(function (t) { names[t.type] = t.name; });
  var out = [], add = function (t) { if (out.indexOf(t) < 0) out.push(t); };
  copy.devs.forEach(function (x) {
    (x.groups || []).forEach(function (g) {
      var lv = g.levels || 'ffffffffff', v = DRV_LCT.colorOf({ hex: ('0' + g.gamma.toString(16)).slice(-2) + lv, gamut: g.gamut ? g.gamut.slice(0, 2) : null, record: g.record, src: null }).v;
      var f = function (k) { return v[k] !== null && v[k] !== undefined ? scrFmt(scrField(k), v[k]) : ''; };
      var who = many ? g.at.map(function (a) { return names[a[2]]; }).filter(function (n, i, a) { return n && a.indexOf(n) === i; }).join(', ') : '';
      add((who ? who + ': ' : '') + [f('brightness'), 'gamma ' + (f('gamma') || 'custom') + (g.tables ? '' : ' (table not copied)'), f('colorTemp') || 'R/G/B ' + [2, 4, 6].map(function (o) { return parseInt(lv.substr(o, 2), 16); }).join('/'), 'gamut ' + (f('gamut') || 'custom')].join(' · '));
    });
    if (x.values) add(Object.keys(x.values).map(function (k) { return scrField(k).label.toLowerCase() + ' ' + scrFmt(scrField(k), x.values[k]); }).join(' · '));
  });
  return out.slice(0, 3).join(' | ') + (out.length > 3 ? ' | +' + (out.length - 3) + ' more' : '');
}
function ccFieldHtml(lc, devs) {
  if (!devs.some(function (e) { return e.d.hw; }) && !(P.colorCopies || []).length) return '';
  return '<div class="sc-field"><label><span>Saved colours</span></label><div class="sc-lut"><button type="button" data-cc="save" title="Copy what the processors hold now: brightness, colour temperature, gamma, gamut and low latency, per panel type. One is made by itself before the first change to a screen and before every LUT.">Save a copy</button>' +
    '<button type="button" data-cc="open" title="Put a saved copy back: on this screen, or on one panel type">Put back…</button></div></div>';
}
function ccList() { return (P.colorCopies || []).slice().sort(function (a, b) { return (b.screen === cc.lc.id) - (a.screen === cc.lc.id) || b.at - a.at; }); }   // this screen's first, the newest on top
function ccOpen() {
  cc.lc = scrLc(); if (!cc.lc) return;
  var l = ccList(); cc.to = 'screen'; cc.sel = l[0] ? l[0].id : null; ccShow(); $('ccDlg').hidden = false;
}
function ccShow() {
  var L = ccList(), locked = scrLocked();
  $('ccBody').innerHTML = (L.length ? '<div class="cc-list" role="radiogroup" aria-label="Copies">' + L.map(function (c) {
    return '<label class="cc-row"><input type="radio" name="ccSel" value="' + esc(c.id) + '"' + (c.id === cc.sel ? ' checked' : '') + '><span><b>' + esc(c.name) + '</b> <span class="hint">' + esc(new Date(c.at).toLocaleString()) + ' · ' + esc(c.screenName) + '</span><br><span class="hint">' + esc(ccText(c)) + '</span></span></label>';
  }).join('') + '</div>' : '<p class="hint">No copies yet. One is made before the first change to a screen.</p>') +
    '<label class="cc-to">Onto <select id="ccTo">' + ccScopes(cc.lc).map(function (s) { return '<option value="' + esc(s[0]) + '"' + (s[0] === cc.to ? ' selected' : '') + '>' + esc(s[1]) + '</option>'; }).join('') + '</select></label>' +
    '<div class="cc-parts">' + CC_PARTS.map(function (p) { return '<label class="chk"><input type="checkbox" data-ccp="' + p[0] + '" checked> ' + p[1] + '</label>'; }).join('') + '</div>' +
    '<p class="hint">Live, not saved until Save.' + (locked ? ' Unlock sending first (Settings ▸ Alpha ▸ Allow sending).' : '') + '</p>';
  $('ccGo').disabled = !cc.sel || locked; $('ccSave').disabled = !cc.sel;
}
function ccGo() {
  var c = ccById(cc.sel), parts = Array.prototype.filter.call(document.querySelectorAll('#ccBody [data-ccp]'), function (x) { return x.checked; }).map(function (x) { return x.dataset.ccp; });
  if (!c || !parts.length) return toast('Choose what to put back');
  if (!hwBegin('service')) return;
  $('ccGo').disabled = true;
  var scope = ccScope(cc.to, cc.lc), chain = Promise.resolve();
  // what is there now is copied first: putting the wrong one back can be undone too
  scope.lcs.forEach(function (lc) { chain = chain.then(function () { return ccMake(lc, 'Before “' + c.name.slice(0, 40) + '” was put back', true); }); });
  return chain.then(function () { return ccRestore(c, scope, parts); }).then(function (r) { return r; }, function (e) { return { ok: false, msgs: [e.message] }; }).then(function (r) {
    hwEnd('service'); $('ccDlg').hidden = true; renderAll();
    toast(r.msgs.length ? '⚠ ' + (r.ok ? 'Put back, but ' : 'Not put back: ') + r.msgs[0] + (r.msgs.length > 1 ? ' (+' + (r.msgs.length - 1) + ' more)' : '') : '“' + c.name + '” put back — not saved');
    return r;
  });
}
function ccSaveFile() {
  var c = ccById(cc.sel); if (!c) return;
  var at = new Date(c.at).toISOString();
  download(new Blob([JSON.stringify({ format: 'open-nova-colors', made: at, name: c.name, screen: c.screenName, types: c.types, devs: c.devs }, null, 1)], { type: 'application/json' }), (c.screenName + ' colours ' + at.slice(0, 16)).replace(/[^\w\- ]+/g, '-') + '.json');
}
// A copy from a file: one saved here, or one the helper keeps in diagnostics/<day>/colors (no processor named in it).
function ccLoad(text, name) {
  var j; try { j = JSON.parse(text); } catch (e) { j = null; }
  var devs = j && j.format === 'open-nova-colors' ? j.devs || (j.groups ? [{ dev: null, label: '', groups: j.groups, values: null }] : []) : [];
  var ok = Array.isArray(devs) && devs.length && devs.every(function (x) {
    return x && (x.groups || x.values) && (!x.groups || (Array.isArray(x.groups) && x.groups.every(function (g) { return g && Array.isArray(g.at) && typeof g.gamma === 'number' && (!g.tables || /^[0-9a-f]{3072}$/i.test(g.tables)); })));
  });
  if (!ok) { toast(name + ' isn’t a saved colour copy'); return null; }
  devs.forEach(function (x) { if (x.values) Object.keys(x.values).forEach(function (k) { if (!scrField(k)) delete x.values[k]; }); });
  var c = { id: uid(), at: Date.parse(String(j.made || '').replace(' ', 'T')) || Date.now(), name: String(j.name || name).slice(0, 60) + ' (file)', auto: false, screen: '', screenName: String(j.screen || name).slice(0, 60), types: j.types || [], devs: devs };
  P.colorCopies = (P.colorCopies || []).concat([c]); commit(); log('color_copy_loaded', { file: name, processors: devs.length });
  return c;
}
function bindColorCopy() {
  var d = document.createElement('div'); d.id = 'ccDlg'; d.className = 'logdlg rcv-dlg'; d.hidden = true;
  d.setAttribute('role', 'dialog'); d.setAttribute('aria-label', 'Saved colours');
  d.innerHTML = '<div class="logbox keysbox svc-box"><div class="loghead"><b>Saved colours</b><span class="grow"></span><button id="ccClose" title="Close (Esc)">×</button></div>' +
    '<div id="ccBody" class="keysbody"></div><div class="rcv-foot"><button id="ccOpenFile" title="A copy saved to a file, or one from diagnostics ▸ day ▸ colors">Load file…</button><button id="ccSave" title="Save this copy to a file">Save to file</button><span class="grow"></span><button id="ccGo" class="primary" title="Put it back now. What is there is copied first. Not saved.">Put back</button></div></div>';
  document.body.appendChild(d);
  var i = document.createElement('input'); i.type = 'file'; i.id = 'ccFileIn'; i.accept = '.json'; i.hidden = true; document.body.appendChild(i);
  i.onchange = function () {
    var f = this.files[0], rd = new FileReader(); if (!f) return;
    rd.onload = function () { var c = ccLoad(rd.result, f.name); if (c) { cc.sel = c.id; ccShow(); } };
    rd.onerror = function () { toast('Couldn’t read ' + f.name); };
    rd.readAsText(f);
  };
  $('ccClose').onclick = function () { d.hidden = true; }; $('ccGo').onclick = function () { ccGo(); }; $('ccSave').onclick = ccSaveFile;
  $('ccOpenFile').onclick = function () { i.value = ''; i.click(); };
  d.addEventListener('change', function (e) {
    if (e.target.name === 'ccSel') { cc.sel = e.target.value; $('ccGo').disabled = scrLocked(); $('ccSave').disabled = false; }
    if (e.target.id === 'ccTo') cc.to = e.target.value;
  });
  $('scForm').addEventListener('click', function (e) {
    var b = e.target.closest('[data-cc]'), lc = scrLc(); if (!b || !lc) return;
    if (b.dataset.cc === 'open') return ccOpen();
    b.disabled = true;
    ccMake(lc, 'Saved by hand', false).then(function (r) {
      b.disabled = false; toast(r.copy ? 'Copy of ' + lc.name + '’s colours saved' + (r.failed.length ? ' — except ' + r.failed[0] : '') : 'No copy: ' + r.failed[0]);
    }, function (x) { b.disabled = false; toast('No copy: ' + x.message); });
  });
}
