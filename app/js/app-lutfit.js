// app-lutfit.js - a LUT on a NovaLCT processor (user, 2026-10-30 / 2026-11-06: "we would only control the gamut from the
// brightness in Gamma screens and the gamma using custom"; "take the lut and modify the gamut to get the "same" result within
// reason"). The cards have no 3-D LUT: what they can do is one table per colour (Custom gamma, 256 entries) and one 3×3 colour
// matrix with coefficients from 0 to 1 (the gamut). lutFit finds the closest tables + matrix to a .cube / .3dl and says how close
// it got; Screen Settings ▸ Load LUT… shows that and Sends it. Nothing touches calibration coefficients or receiving-card files,
// and nothing is saved: Remove puts the colours from before back. (Not a power cycle: NovaLCT saves whatever is on the cards as it closes.)
// Model, in light: out = M · (tR(r), tG(g), tB(b)), each table holding the screen's gamma, what a LUT output means on that screen
// (its gamma as output^gamma). The cards apply the matrix in light, after the table (measured on the user's H2 wall,
// 2026-12-23). Curves alone are preferred when the matrix adds little.
// Greys come first (2026-12-23, the user's CalMAN LUT): black, greys and white are the LUT's own whatever the matrix, and only the
// colours are a best match. The fit before spread its error over everything in light: black glowed red at 9 % signal and codes
// under 40 went dark in green and blue.
// How close is counted as a meter does, in ΔE 2000 (2026-12-23, that LUT on the user's wall): in signal, the trace of green that a
// calibration LUT puts into red (12 of 255 in light) counts as next to nothing, and leaving it out made red measure ΔE 3.6.
// The dark end is shown before Send (user, 2026-12-23: "the low gamma values matter most"): the table values and the light they give at
// the lowest codes, and a warning when the dark greys don't follow the rest of the LUT's own greys (a profile with no dark points: the
// fill-in below its first one is far too dark). Only a warning; no value is changed. The LUT's gamma is asked for when the screen's isn't known.
// The fit uses no DOM, so tests/lutfit_test.js runs it in node.
// Owns: lf, LF_PTS, LF_ORIG, LF_LED, LF_CHECK, lfLab, lfDe, lfBetween, lfInput, lfInv, lfCurves, lfMatrix, lfTable, lfTables, lfScore, lutFit, lfVerdict, lfRecord, lfHex, lfTableHex,
// lfCube, LF_DARK, lfDark, lfDarkText, lfOpen, lfGamma, lfLoad, lfFit, lfParts, lfTop, lfReadTops, lfShow, lfFill, lfSend, lfRemove, lfFieldHtml, bindLutFit.
// Depends on: app-lut3d (lutCloud, lutPick, lutParse, lutDraw), app-gamut (gmRecord), and in the app: app-core ($, esc, toast, commit, renderAll), app-log
// (log), app-hardware (hwBegin, hwEnd), app-save (hwMarkUnsaved), app-colorcopy (ccMake, ccRestore, ccScope, ccScopes, ccById, ccSplit, ccHint), app-screen (scr, scrKey, scrLc, scrDevices, scrApplied, scrLocked), drv-core (DRV).
// Classic script, not an ES module (see app-core.js); every top-level name is a shared global.
'use strict';

var lf = { name: '', L: null, fit: null, lc: null, ask: '', timer: 0 };   // ask: why the gamma has to be typed in ('' = known)
var LF_PTS = 17;   // lattice points per axis used for the fit
// NovaLCT's default LED primaries, x y Y (its DefaultColorRestore.bin): the record's "original" side
var LF_ORIG = [[.675, .33, 900], [.19, .78, 1800], [.13, .04, 300]];
// A typical LED wall's red, green and blue in XYZ (rows X Y Z): what turns light into a colour to compare. Only differences are judged,
// so the exact LEDs hardly matter: the user's wall with its own measured ones fits the same to 0.01 ΔE.
var LF_LED = [[.69, .31, .45], [.17, .73, 1], [.13, .07, .13]].map(function (p) { return [p[2] * p[0] / p[1], p[2], p[2] * (1 - p[0] - p[1]) / p[1]]; });
LF_LED = [0, 1, 2].map(function (k) { return LF_LED.map(function (c) { return c[k]; }); });

// Light [r, g, b] → Lab, with the light W (the LUT's white) as white.
function lfLab(l, W) {
  var f = LF_LED.map(function (m) { var v = (m[0] * l[0] + m[1] * l[1] + m[2] * l[2]) / (m[0] * W[0] + m[1] * W[1] + m[2] * W[2]); return v > 216 / 24389 ? Math.cbrt(v) : (24389 / 27 * v + 16) / 116; });
  return [116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])];
}
// CIEDE2000 between two Labs.
function lfDe(p, q) {
  var D = Math.PI / 180, P7 = 6103515625, c7 = Math.pow((Math.hypot(p[1], p[2]) + Math.hypot(q[1], q[2])) / 2, 7), g = 1.5 - .5 * Math.sqrt(c7 / (c7 + P7));
  var a1 = p[1] * g, a2 = q[1] * g, c1 = Math.hypot(a1, p[2]), c2 = Math.hypot(a2, q[2]), hue = function (b, a) { var t = Math.atan2(b, a) / D; return t < 0 ? t + 360 : t; };
  var h1 = c1 ? hue(p[2], a1) : 0, h2 = c2 ? hue(q[2], a2) : 0, both = c1 * c2 > 0, dh = both ? (h2 - h1 + 540) % 360 - 180 : 0, L = (p[0] + q[0]) / 2, C = (c1 + c2) / 2;
  var H = !both ? h1 + h2 : Math.abs(h1 - h2) > 180 ? (h1 + h2 + 360) / 2 : (h1 + h2) / 2;
  var T = 1 - .17 * Math.cos((H - 30) * D) + .24 * Math.cos(2 * H * D) + .32 * Math.cos((3 * H + 6) * D) - .2 * Math.cos((4 * H - 63) * D), l5 = (L - 50) * (L - 50), C7 = Math.pow(C, 7);
  var x = (q[0] - p[0]) / (1 + .015 * l5 / Math.sqrt(20 + l5)), y = (c2 - c1) / (1 + .045 * C), z = 2 * Math.sqrt(c1 * c2) * Math.sin(dh / 2 * D) / (1 + .015 * C * T);
  var R = -2 * Math.sqrt(C7 / (C7 + P7)) * Math.sin(60 * D * Math.exp(-Math.pow((H - 275) / 25, 2)));
  return Math.sqrt(Math.max(0, x * x + y * y + z * z + R * y * z));
}

// The colours a fit is judged by, as signals: the ColorChecker's 18, and red to yellow at three levels. Real content and what a meter
// checks; over the whole LUT, deep blues no matrix can reach outweighed red.
var LF_CHECK = [[115, 82, 68], [194, 150, 130], [98, 122, 157], [87, 108, 67], [133, 128, 177], [103, 189, 170], [214, 126, 44], [80, 91, 166], [193, 90, 99],
  [94, 60, 108], [157, 188, 64], [224, 163, 46], [56, 61, 150], [70, 148, 73], [175, 54, 60], [231, 199, 31], [187, 86, 149], [8, 133, 161]].map(function (c) { return { c: c.map(function (v) { return v / 255; }), w: 1 }; });
[[1, 0, 0], [0, 1, 0], [0, 0, 1], [0, 1, 1], [1, 0, 1], [1, 1, 0]].forEach(function (c) { [1, .75, .5].forEach(function (l) { LF_CHECK.push({ c: c.map(function (v) { return v * l; }), w: l === 1 ? 1 : .5 }); }); });
// Where v sits on a rising grid of N points: [the point below, how far to the next].
function lfBetween(g, N, v) { var i = 0; while (i < N - 2 && v > g[i + 1]) i++; return [i, g[i + 1] > g[i] ? Math.max(0, Math.min(1, (v - g[i]) / (g[i + 1] - g[i]))) : 0]; }

// The fit's input: K points per axis, code = the LUT's output there; grey = the LUT's grey axis in light, at every one of its points (at).
function lfInput(L, gamma) {
  var C = lutCloud(L), N = C.N, idx = lutPick(N, LF_PTS), K = idx.length, n = K * K * K, g = idx.map(function (i) { return C.grid[i]; });
  var code = new Float64Array(n * 3), p = 0, val = function (i) { return Math.max(0, Math.min(1, C.out[i])); }, grey = [];
  for (var b = 0; b < K; b++) for (var gi = 0; gi < K; gi++) for (var r = 0; r < K; r++, p++) {
    var at = (idx[b] * N * N + idx[gi] * N + idx[r]) * 3;
    for (var c = 0; c < 3; c++) code[p * 3 + c] = val(at + c);
  }
  for (var i = 0; i < N; i++) { var q = (i * N * N + i * N + i) * 3; grey.push([0, 1, 2].map(function (k) { return Math.pow(val(q + k), gamma); })); }
  // the LUT anywhere between its points, as a signal
  var look = function (rgb) {
    var q = rgb.map(function (v) { return lfBetween(C.grid, N, v); }), o = [0, 0, 0];
    for (var k = 0; k < 8; k++) {
      var w = 1, i = 0;
      for (var a = 0; a < 3; a++) { var up = k >> a & 1; w *= up ? q[a][1] : 1 - q[a][1]; i += (q[a][0] + up) * Math.pow(N, a); }
      if (w) for (var c = 0; c < 3; c++) o[c] += w * val(i * 3 + c);
    }
    return o;
  };
  return { look: look, K: K, n: n, g: g, idx: idx, code: code, grey: grey, at: C.grid.slice ? C.grid.slice(0, N) : C.grid, gamma: gamma };
}
// Inverse of a 3×3 (rows), null when it has none to speak of.
function lfInv(m) {
  var a = m[0], b = m[1], c = m[2], x = b[1] * c[2] - b[2] * c[1], y = b[2] * c[0] - b[0] * c[2], z = b[0] * c[1] - b[1] * c[0], d = a[0] * x + a[1] * y + a[2] * z;
  if (!(Math.abs(d) > 1e-4)) return null;
  return [[x, a[2] * c[1] - a[1] * c[2], a[1] * b[2] - a[2] * b[1]], [y, a[0] * c[2] - a[2] * c[0], a[2] * b[0] - a[0] * b[2]], [z, a[1] * c[0] - a[0] * c[1], a[0] * b[1] - a[1] * b[0]]]
    .map(function (r) { return r.map(function (v) { return v / d; }); });
}
// The curves f[c][i] that give the LUT's greys through this matrix (inverse · grey), kept within 0..1 and rising. null: no inverse.
function lfCurves(I, M) {
  var inv = lfInv(M); if (!inv) return null;
  return inv.map(function (r) {
    var last = 0;
    return I.grey.map(function (t) { last = Math.max(last, Math.min(1, Math.max(0, r[0] * t[0] + r[1] * t[1] + r[2] * t[2]))); return last; });
  });
}
// The matrix: every row adds up to the LUT's white (so white is right and every table ends at full), each coefficient 0 or more. The
// other six are searched, largest steps first, alone and in pairs, for the smallest colour difference
// (ΔE to the power 1.5: no single colour decides) over LF_CHECK. null: a colour is missing from white.
function lfMatrix(I) {
  var W = I.grey[I.grey.length - 1], G = I.gamma, i, j;
  if (!W.every(function (v) { return v > .01; })) return null;
  var pts = LF_CHECK.map(function (q) {
    return { w: q.w, lab: lfLab(I.look(q.c).map(function (v) { return Math.pow(v, G); }), W), at: q.c.map(function (v) { return lfBetween(I.at, I.at.length, v); }) };
  });
  var mk = function (p) { return [[W[0] - p[0] - p[1], p[0], p[1]], [p[2], W[1] - p[2] - p[3], p[3]], [p[4], p[5], W[2] - p[4] - p[5]]]; };
  var cost = function (p) {
    var M = mk(p); if (p.some(function (v) { return v < 0; }) || M[0][0] < 0 || M[1][1] < 0 || M[2][2] < 0) return Infinity;
    var f = lfCurves(I, M), s = 0; if (!f) return Infinity;
    pts.forEach(function (q) {
      var v = q.at.map(function (t, c) { var a = Math.pow(f[c][t[0]], 1 / G), b = Math.pow(f[c][t[0] + 1], 1 / G); return Math.pow(a + (b - a) * t[1], G); });
      s += q.w * Math.pow(lfDe(q.lab, lfLab(M.map(function (m) { return Math.min(1, m[0] * v[0] + m[1] * v[1] + m[2] * v[2]); }), W)), 1.5);
    });
    return s;
  };
  var p = [0, 0, 0, 0, 0, 0], best = cost(p);
  for (var st = .1; st > .0015; st /= 2) for (var again = true, n = 0; again && n < 20; n++) {
    again = false;
    for (i = 0; i < 6; i++) for (j = 0; j < 6; j++) for (var sg = 1; sg >= -1; sg -= 2) {
      var q = p.slice(); q[i] = Math.max(0, q[i] + sg * st); if (j !== i) q[j] = Math.max(0, q[j] - sg * st);
      var v = cost(q); if (v < best - 1e-9) { best = v; p = q; again = true; }
    }
  }
  return best < Infinity ? mk(p) : null;
}
// 256 entries per colour, 0–65535, between the knots along the gamma curve (so a plain gamma stays exact).
function lfTable(fc, g, gamma) {
  var out = [], k = 0;
  for (var i = 0; i < 256; i++) {
    var t = i / 255; while (k < g.length - 2 && t > g[k + 1]) k++;
    var a = Math.pow(fc[k], 1 / gamma), b = Math.pow(fc[k + 1], 1 / gamma), w = g[k + 1] > g[k] ? (t - g[k]) / (g[k + 1] - g[k]) : 0;
    var v = Math.round(65535 * Math.pow(Math.max(0, Math.min(1, a + (b - a) * w)), gamma));
    out.push(i && v < out[i - 1] ? out[i - 1] : v);
  }
  return out;
}
function lfTables(f, I) { return f.map(function (fc) { return lfTable(fc, I.at, I.gamma); }); }
// What the card would really do with these tables and matrix bytes, against the LUT: de / deMax in ΔE 2000, mean / max in %
// of full scale; grey = the mean % on greys alone. A LUT whose white has a colour missing has no white to judge by: plain white then.
function lfScore(I, tables, mb) {
  var K = I.K, sum = 0, max = 0, grey = 0, de = 0, deMax = 0, W = I.grey[I.grey.length - 1], lit = W.every(function (v) { return v > .01; }) ? W : [1, 1, 1], approx = new Float64Array(I.n * 3), at = I.g.map(function (t) { return t * 255; });
  var val = function (c, k) { var x = at[k], i = Math.min(254, Math.floor(x)), w = x - i; return (tables[c][i] * (1 - w) + tables[c][i + 1] * w) / 65535; };
  for (var p = 0; p < I.n; p++) {
    var F = [val(0, p % K), val(1, Math.floor(p / K) % K), val(2, Math.floor(p / (K * K)))];
    var was = [0, 0, 0], got = [0, 0, 0];
    for (var i = 0; i < 3; i++) {
      var o = mb ? (mb[i * 3] * F[0] + mb[i * 3 + 1] * F[1] + mb[i * 3 + 2] * F[2]) / 255 : F[i];
      var v = Math.pow(Math.max(0, Math.min(1, o)), 1 / I.gamma), e = Math.abs(v - I.code[p * 3 + i]);
      approx[p * 3 + i] = v; sum += e; if (e > max) max = e; if (p % (K * K + K + 1) === 0) grey += e;
      was[i] = Math.pow(I.code[p * 3 + i], I.gamma); got[i] = Math.max(0, Math.min(1, o));
    }
    var d = lfDe(lfLab(was, lit), lfLab(got, lit)); de += d; if (d > deMax) deMax = d;
  }
  return { de: de / I.n, deMax: deMax, mean: sum / (I.n * 3) * 100, max: max * 100, grey: grey / (K * 3) * 100, approx: approx };
}
// A parsed LUT and the screen's gamma → { tables [R, G, B], matrix (9 bytes, null = curves are enough), de, deMax (ΔE 2000), mean, max, grey (% of full scale),
// verdict, approx, K, gamma }.
function lutFit(L, gamma) {
  var I = lfInput(L, gamma), tc = lfTables(lfCurves(I, [[1, 0, 0], [0, 1, 0], [0, 0, 1]]), I), sc = lfScore(I, tc, null);
  var M = lfMatrix(I), mb = [], tm = null, sm = null;
  if (M) {
    // whole bytes: the diagonal takes up the rounding, so each row still adds up to white; the curves are then for the bytes sent
    M.forEach(function (rw, i) {
      var q = rw.map(function (v) { return Math.round(v * 255); }), sum = Math.round((rw[0] + rw[1] + rw[2]) * 255);
      q[i] = Math.max(0, Math.min(255, q[i] + sum - q[0] - q[1] - q[2])); mb = mb.concat(q);
    });
    var cv = lfCurves(I, [0, 3, 6].map(function (i) { return [mb[i] / 255, mb[i + 1] / 255, mb[i + 2] / 255]; })) || lfCurves(I, M);
    tm = lfTables(cv, I); sm = lfScore(I, tm, mb);
  }
  // the matrix earns its place: it depends on more of the card than the tables do
  var useM = !!sm && sm.de < sc.de * .8 && sc.de - sm.de > .15, s2 = useM ? sm : sc;
  return { tables: useM ? tm : tc, matrix: useM ? mb : null, de: s2.de, deMax: s2.deMax, mean: s2.mean, max: s2.max, grey: s2.grey, verdict: lfVerdict(s2.de), approx: s2.approx, K: I.K, gamma: gamma };
}
function lfVerdict(de) { return de <= 1 ? 'Very close' : de <= 3 ? 'Close' : de <= 6 ? 'Rough' : 'Poor: this LUT does things the cards can’t'; }
// The 0x12009000 record NovaLCT reads back (magic, type FF = custom, original and target xy / Y, the matrix): the target is what
// the matrix makes of the original primaries, so its Color Gamut window shows a matching custom gamut.
function lfRecord(mb) {
  var o = LF_ORIG.slice(0, 3), xyz = o.map(function (p) { return [p[2] * p[0] / p[1], p[2], p[2] * (1 - p[0] - p[1]) / p[1]]; });
  var T = [0, 1, 2].map(function (i) { return [0, 1, 2].map(function (k) { return mb[i] / 255 * xyz[0][k] + mb[3 + i] / 255 * xyz[1][k] + mb[6 + i] / 255 * xyz[2][k]; }); });
  return gmRecord(o, T.map(function (t) { var n = t[0] + t[1] + t[2] || 1; return [t[0] / n, t[1] / n, t[1]]; }), mb, 'custom');
}
function lfHex(bytes) { var h = ''; for (var i = 0; i < bytes.length; i++) h += ('0' + bytes[i].toString(16).toUpperCase()).slice(-2); return h; }
// The three tables as the 1536 bytes the cards take: R, G, B, u16 little-endian.
function lfTableHex(tables) {
  var b = []; tables.forEach(function (t) { t.forEach(function (v) { b.push(v & 255, v >> 8); }); });
  return lfHex(b);
}
// What the fit really gives, as .cube text (for the same picture as the LUT).
function lfCube(fit) {
  var t = ['LUT_3D_SIZE ' + fit.K];
  for (var p = 0; p < fit.K * fit.K * fit.K; p++) t.push(fit.approx[p * 3].toFixed(5) + ' ' + fit.approx[p * 3 + 1].toFixed(5) + ' ' + fit.approx[p * 3 + 2].toFixed(5));
  return t.join('\n') + '\n';
}

// ------------------------------------------------------------------ the dark end
var LF_DARK = [4, 8, 12, 16, 20, 24, 28, 32, 64, 128];   // the grey codes shown
// What greys really give on the wall. top = where the cards' own gamma table ends (65535 or 32768): the helper scales the tables to it, so
// the lowest codes are rounded there. → { top, at(code) → { code, table [R, G, B], light [R, G, B] (after the matrix, % of the plain
// gamma) }, ref [R, G, B] (the mean light of codes 64–255), bad [{ code, off [R, G, B] }] }: codes 8–32 whose light is more than 15 % away
// from ref, off = how far in %, 0 = fine. A colour is only blamed for what whole table steps can't explain (half a step; a scaled
// table is rounded twice).
function lfDark(fit, top) {
  top = top || 65535;
  var m = fit.matrix, C = [0, 1, 2], plain = function (i) { return top * Math.pow(i / 255, fit.gamma); };
  var held = function (i) { return C.map(function (c) { return Math.floor((fit.tables[c][i] * top + 32767) / 65535); }); };   // as novalink.set_gamma
  var light = function (i) { var t = held(i); return C.map(function (c) { return m ? (m[c * 3] * t[0] + m[c * 3 + 1] * t[1] + m[c * 3 + 2] * t[2]) / 255 : t[c]; }); };
  var ref = [0, 0, 0], bad = [], step = top < 65535 ? .5 + .5 * top / 65535 : .5, i;
  for (i = 64; i < 256; i++) light(i).forEach(function (v, c) { ref[c] += v / plain(i) / 192; });
  for (i = 8; i <= 32; i++) {
    var off = light(i).map(function (v, c) { var want = ref[c] * plain(i), d = v - want; return want > 0 && Math.abs(d) > .15 * want + step ? d / want * 100 : 0; });
    if (off.some(Boolean)) bad.push({ code: i, off: off });
  }
  return { top: top, ref: ref.map(function (v) { return v * 100; }), bad: bad, at: function (k) { return { code: k, table: held(k), light: light(k).map(function (v) { return v / plain(k) * 100; }) }; } };
}
// The warning, '' when the dark greys follow the rest.
function lfDarkText(D) {
  if (!D.bad.length) return '';
  var all = [].concat.apply([], D.bad.map(function (b) { return b.off; })), lo = Math.round(-Math.min.apply(null, all)), hi = Math.round(Math.max.apply(null, all)), a = D.bad[0].code, z = D.bad[D.bad.length - 1].code;
  return 'The dark greys don’t follow the rest of this LUT: ' + (a === z ? 'code ' + a : 'codes ' + a + '–' + z) + ', up to ' + (lo > 0 ? lo + ' % too dark' : '') + (lo > 0 && hi > 0 ? ' and ' : '') + (hi > 0 ? hi + ' % too bright' : '') + '.';
}

// ------------------------------------------------------------------ Screen Settings ▸ Load LUT… (the app)
// Under the gamut control, for processors that take it (caps.color.lut).
function lfFieldHtml(lc, devs) {
  if (!devs.some(function (e) { return (DRV.caps(e.d).color || {}).lut; })) return '';
  var u = lc.lut;
  return '<div class="sc-lut"><button type="button" data-lf="gamut" title="NovaLCT’s Configure Color Space: your LEDs’ colours, the target, its white">Custom gamut…</button><button type="button" data-lf="open" title="Fit a .cube or .3dl LUT to what the cards can do: Custom gamma per colour, plus the gamut matrix when it helps. You see how close it gets before anything is sent.">Load LUT…</button>' +
    (u ? '<span class="hint" title="' + esc((u.de != null ? 'Average ΔE ' + u.de.toFixed(1) + ' from the LUT, worst ' + u.deMax.toFixed(1) : 'Average difference ' + u.mean.toFixed(1) + ' %, worst ' + u.max.toFixed(1) + ' %') + (u.matrix ? ', with the gamut matrix' : ', curves only')) + '">' + esc(u.name) + '</span><button type="button" data-lf="remove" title="Put back the colours from before this LUT">Remove</button>' : '') + '</div>';
}
function lfOpen() { var i = $('lfFile'); i.value = ''; i.click(); }
function lfLoad(file) {
  var lc = scrLc(); if (!file || !lc) return;
  if ((P.bitDepth || 8) !== 8) return toast('A LUT needs an 8-bit source for now (custom gamma is confirmed for 8-bit only)');
  var rd = new FileReader();
  rd.onerror = function () { toast('Couldn’t read ' + file.name); };
  rd.onload = function () {
    var r = lutParse(rd.result, file.name);
    if (!r.ok) { log('lut_fit', { file: file.name, error: r.error }); return toast(file.name + ' can’t be read: ' + r.error); }
    var g = lfGamma(lc);
    lf = { name: file.name, L: r.lut, fit: null, lc: lc, ask: g.ask, timer: 0 };
    if (g.gamma) lfFit(g.gamma); else log('lut_fit', { file: file.name, screen: lc.name, gamma: null, ask: g.ask });
    lfShow();
  };
  rd.readAsText(file);
}
// The gamma the screen is at: what is set here, what its processors hold, and what the LUT on it was made at. → { gamma, ask }: gamma null =
// none known or they disagree, and ask says so. Never a default (user, 2026-12-23: a 2.4 LUT fitted at 2.8 has every curve wrong).
function lfGamma(lc) {
  var got = [], add = function (v) { v = +v; if (v && got.indexOf(v) < 0) got.push(v); }, mixed = false;
  if (lc.color) add(lc.color.gamma);
  scrDevices(lc).forEach(function (e) {
    if (!e.d.hw) return;
    var rd = scr.read[scrKey(e.d, lc)];
    if (rd && (rd.mixed || []).indexOf('gamma') >= 0) mixed = true;
    if (!(rd && rd.values && rd.values.gamma === null)) add(scrApplied(e.d, lc).gamma);   // null: a custom table is on the cards now
  });
  if (lc.lut) add(lc.lut.gamma);
  if (mixed) return { gamma: null, ask: 'This screen’s ports hold different gammas.' };
  if (got.length > 1) return { gamma: null, ask: 'This screen’s gamma isn’t clear (' + got.join(' or ') + ').' };
  return got.length ? { gamma: got[0], ask: '' } : { gamma: null, ask: 'This screen has no gamma set.' };
}
function lfFit(gamma) {
  var t0 = Date.now(), x = lf.fit = lutFit(lf.L, gamma), D = lfDark(x);
  log('lut_fit', { file: lf.name, screen: lf.lc && lf.lc.name, gamma: gamma, de: +x.de.toFixed(2), deMax: +x.deMax.toFixed(2), mean: +x.mean.toFixed(2), max: +x.max.toFixed(2), matrix: x.matrix, dark: LF_DARK.map(function (k) { return [k].concat(D.at(k).table); }), warn: lfDarkText(D), ms: Date.now() - t0 });
}
// The panel-type parts it goes to: [{ d, p (ccSplit's part), k (its key in lf.tops) }].
function lfParts(scope) {
  var out = [];
  scope.lcs.forEach(function (lc) { scrDevices(lc).forEach(function (e) {
    if (e.d.hw && DRV.of(e.d).lutApply) ccSplit(e.d, e.ports, scope.type).forEach(function (p) { out.push({ d: e.d, p: p, k: [e.d.id, p.card, p.port, p.type].join('|') }); });
  }); });
  return out;
}
// Where those cards' gamma tables end: as read from the cards, else their last copy (app-colorcopy.js). → { top (the lowest of several;
// 0 = not known), all (each different one), unsure (a custom table is on and no copy says where theirs ends) }.
function lfTop(scope) {
  var all = [], unsure = false;
  lfParts(scope).forEach(function (q) {
    var r = (lf.tops || {})[q.k], h = r && r.peak ? r : ccHint(q.d, q.p); if (!h || !h.peak) return;
    if (r && !r.sure) unsure = true; if (all.indexOf(h.peak) < 0) all.push(h.peak);
  });
  all.sort(function (x, y) { return x - y; });
  return { top: all[0] || 0, all: all, unsure: unsure };
}
// Read them (nothing is written), once per window and place; the numbers follow. Never assumed: panel types differ.
function lfReadTops(scope) {
  var L0 = lf, by = {}, tops = lf.tops || (lf.tops = {});
  lfParts(scope).forEach(function (q) { if (!DRV.of(q.d).lutTops || q.k in tops) return; tops[q.k] = null; (by[q.d.id] || (by[q.d.id] = { d: q.d, parts: [] })).parts.push(q.p); });
  return Promise.all(Object.keys(by).map(function (id) {
    var d = by[id].d; return DRV.of(d).lutTops(d, by[id].parts).then(function (r) { r.forEach(function (o) { tops[[id, o.dst, o.port, o.type].join('|')] = o; }); }, function () { /* the copy's value, or the full scale, stays */ });
  })).then(function () { if (lf === L0 && Object.keys(by).length && !$('lfDlg').hidden && !lf.timer) lfFill(); });
}
function lfShow() {
  var x = lf.fit, locked = scrLocked();
  $('lfTitle').textContent = 'Load LUT: ' + lf.name;
  $('lfBody').innerHTML = '<label class="lf-g" title="The plain gamma the wall ran at while this LUT was measured. The curves are worked out for it.">LUT made at gamma <input id="lfG" type="number" min="1" max="4" step="0.1" value="' + (x ? x.gamma : '') + '"><span class="hint" id="lfGh"></span></label>' +
    '<div id="lfOut"></div>' +
    '<label class="cc-to">Onto <select id="lfTo">' + ccScopes(lf.lc).map(function (s) { return '<option value="' + esc(s[0]) + '">' + esc(s[1]) + '</option>'; }).join('') + '</select></label>' +
    '<p class="hint">Live, not saved until Save (or until NovaLCT closes: it saves by itself). The colours there now are copied first. Once sent, Remove (beside Load LUT…) puts them back.' + (locked ? ' Unlock sending to send it (Settings ▸ Alpha ▸ Allow sending).' : '') + '</p>';
  // the picture and the numbers follow the typing; Send waits for them
  $('lfG').oninput = function () {
    var v = +this.value; clearTimeout(lf.timer); $('lfGo').disabled = true;
    lf.timer = setTimeout(function () { lf.timer = 0; if (v >= 1 && v <= 4) lfFit(v); else lf.fit = null; lfFill(); }, 350);
  };
  var tops = function () { lfFill(); lfReadTops(ccScope($('lfTo').value || 'screen', lf.lc)); };
  $('lfTo').onchange = tops;
  $('lfDlg').hidden = false;
  tops();
  if (!x) $('lfG').focus();
}
// The part that depends on the gamma and on where it goes.
function lfFill() {
  var x = lf.fit, out = $('lfOut'), pct = function (v) { return '<td>' + v + ' <span class="hint">(' + Math.round(v / 2.55) + ' %)</span></td>'; };
  $('lfGo').disabled = !x || !!lf.timer || scrLocked();
  $('lfGh').textContent = x ? '' : $('lfG').value ? '1 to 4' : lf.ask + ' What was the wall at when this LUT was measured?';
  if (!x) { out.innerHTML = ''; return; }
  var m = x.matrix, T = lfTop(ccScope($('lfTo').value || 'screen', lf.lc)), D = lfDark(x, T.top), warn = lfDarkText(D), off = {};
  D.bad.forEach(function (b) { off[b.code] = b.off; });
  out.innerHTML = '<p><b>' + esc(x.verdict) + '</b> — average ΔE ' + x.de.toFixed(1) + ' from the LUT, worst ' + x.deMax.toFixed(1) + ', at gamma ' + x.gamma + '.</p>' +
    (T.unsure ? '<p class="rcv-back warn">⚠ A custom gamma is on the cards and there is no copy from before it: their table may go higher than ' + T.top + '. Set a plain gamma first to be sure.</p>' : '') +
    (warn ? '<p class="rcv-back warn" id="lfWarn">⚠ ' + esc(warn) + '</p>' : '') +
    '<div class="lf-pics"><figure><canvas id="lfA" width="220" height="180"></canvas><figcaption>The LUT</figcaption></figure><figure><canvas id="lfB" width="220" height="180"></canvas><figcaption>What the cards will do</figcaption></figure></div>' +
    '<div class="gm-scroll"><table class="cmp lf-dark" id="lfDark"><tr><th rowspan="2">Grey code</th><th colspan="3" title="' + (T.top ? 'As the cards hold them: read from their own table' + (T.all.length > 1 ? ' (ends found: ' + T.all.join(', ') + '; the lowest is shown, each panel type gets its own)' : '') : 'Not read from the cards yet: on the full scale. Each card gets them scaled to where its own table ends.') + '">Gamma table, ends at ' + (T.top || 65535) + (T.unsure ? '?' : '') + '</th><th colspan="3" title="After the matrix, against a plain gamma ' + x.gamma + '">Light, % of plain gamma</th></tr><tr>' + 'RGBRGB'.split('').map(function (c) { return '<th>' + c + '</th>'; }).join('') + '</tr>' +
    LF_DARK.map(function (k) {
      var r = D.at(k); return '<tr><td>' + k + '</td>' + r.table.map(function (v) { return '<td>' + v + '</td>'; }).join('') + r.light.map(function (v, c) { return '<td' + (off[k] && off[k][c] ? ' class="lf-off"' : '') + '>' + Math.round(v) + '</td>'; }).join('') + '</tr>';
    }).join('') + '</table></div>' +
    (m ? '<p class="hint">Custom gamma per colour, plus this gamut matrix (of 255):</p><table class="cmp lf-m">' + [0, 3, 6].map(function (i) { return '<tr>' + pct(m[i]) + pct(m[i + 1]) + pct(m[i + 2]) + '</tr>'; }).join('') + '</table>'
      : '<p class="hint">Custom gamma per colour is enough: the gamut stays off.</p>');
  lutDraw($('lfA'), lf.L, 220, 180); lutDraw($('lfB'), lutParse(lfCube(x), 'fit.cube').lut, 220, 180);
}
// Every screen it goes to is copied first (app-colorcopy.js): no copy, no LUT there. A screen that has a LUT already keeps the
// copy from before the first one, so Remove always ends at the wall's own colours.
function lfSend() {
  if (!lf.fit || lf.timer) return;
  var x = lf.fit, name = lf.name, scope = ccScope(($('lfTo') || {}).value || 'screen', lf.lc), msgs = [], done = 0, chain = Promise.resolve();
  var work = scope.lcs.map(function (lc) { return { lc: lc, devs: scrDevices(lc).filter(function (e) { return e.d.hw && DRV.of(e.d).lutApply; }) }; }).filter(function (w) { return w.devs.length; });
  if (!work.length) return toast('Link this screen’s processor first (Processors ▸ Hardware)');
  if (!hwBegin('service')) return;
  $('lfGo').disabled = true;
  work.forEach(function (w) {
    var lc = w.lc, was = lc.lut ? lc.lut.was || lc.lut.gamma : lfGamma(lc).gamma || x.gamma, old = lc.lut && (lc.lut.type || '') === scope.type && ccById(lc.lut.copyId);
    chain = chain.then(function () { return old ? { copy: old, failed: [] } : ccMake(lc, 'Before LUT ' + name, true); }).then(function (c) {
      return Promise.all(w.devs.map(function (e) {
        if (DRV.of(e.d).colorCopy && !(c.copy && c.copy.devs.some(function (y) { return y.dev === e.d.id; }))) return msgs.push(deviceLabel(e.d) + ': not sent, its colours couldn’t be copied first (' + (c.failed[0] || 'no answer') + ')');
        return DRV.of(e.d).lutApply(e.d, e.ports, x, scope.type).then(function (r) { return r; }, function (err) { return { ok: false, error: err.message }; }).then(function (r) {
          log('lut_send', { file: name, screen: lc.name, type: scope.type, device: deviceLabel(e.d), matrix: !!x.matrix, ok: r.ok, error: r.error, skipped: r.skipped });
          if (!r.ok) msgs.push(deviceLabel(e.d) + ': ' + (r.error || 'refused'));
          (r.skipped || []).forEach(function (k) { msgs.push('not on ' + k); });
          if (!r.ok && !r.wrote) return;
          // the cards no longer have the plain gamma / gamut: setting either again must go out
          var ap = scrApplied(e.d, lc); delete ap.gamma; delete ap.gamut; scrAppliedStore();
          hwMarkUnsaved(e.d, 'LUT'); done++;
          lc.lut = { name: name, de: x.de, deMax: x.deMax, mean: x.mean, max: x.max, matrix: !!x.matrix, gamma: x.gamma, was: was, copyId: c.copy ? c.copy.id : '', type: scope.type };
        });
      }));
    });
  });
  return chain.then(null, function (e) { msgs.push(e.message); }).then(function () {
    hwEnd('service'); $('lfDlg').hidden = true;
    if (done) commit();
    renderAll();
    toast(msgs.length ? '⚠ ' + (done ? name + ' sent, but ' : 'LUT failed: ') + msgs[0] + (msgs.length > 1 ? ' (+' + (msgs.length - 1) + ' more)' : '') : name + ' sent — not saved');
  });
}
// The colours from before the LUT, byte for byte. A LUT without a copy (sent before 2026-12-22, or a simulated processor): gamut off
// and the plain gamma.
function lfRemove() {
  var lc = scrLc(); if (!lc || !lc.lut) return;
  var L = lc.lut, was = L.was || L.gamma, copy = ccById(L.copyId), raw = copy && copy.devs.some(function (x) { return x.groups; });
  if (!hwBegin('service')) return;
  var end = function (bad, text) {
    hwEnd('service');
    log('lut_remove', { screen: lc.name, file: L.name, copy: !!raw, failed: bad.length, error: bad[0] });
    if (bad.length) lc.lut = L; else delete lc.lut;   // some of it may still be on: Remove stays
    commit(); renderAll(); toast(bad.length ? 'Remove failed: ' + bad[0] : text);
  };
  if (raw) return ccRestore(copy, { lcs: [lc], type: L.type || '' }, ['gamma', 'gamut']).then(function (r) { end(r.msgs, 'LUT removed — the colours from before are back'); }, function (e) { end([e.message]); });
  return Promise.all(scrDevices(lc).filter(function (e) { return e.d.hw; }).map(function (e) {
    var x = DRV.of(e.d);
    return x.screenSet(e.d, 'gamut', 'original', e.ports).then(function (g) {
      if (!g || !g.ok) return g;   // the matrix is still on the cards: the LUT isn't off
      scrApplied(e.d, lc).gamut = 'original';
      return x.screenSet(e.d, 'gamma', was, e.ports).then(function (r) { if (r && r.ok) scrApplied(e.d, lc).gamma = was; hwMarkUnsaved(e.d, 'LUT removed'); return r; });
    }).then(function (r) { scrAppliedStore(); return r; }, function (err) { return { ok: false, error: err.message }; });
  })).then(function (rs) { end(rs.filter(function (r) { return !r || !r.ok; }).map(function (r) { return (r && r.error) || 'refused'; }), 'LUT removed — gamut off, gamma ' + was); });
}
function bindLutFit() {
  var d = document.createElement('div'); d.id = 'lfDlg'; d.className = 'logdlg rcv-dlg'; d.hidden = true;
  d.setAttribute('role', 'dialog'); d.setAttribute('aria-label', 'Load LUT');
  d.innerHTML = '<div class="logbox keysbox svc-box"><div class="loghead"><b id="lfTitle">Load LUT</b><span class="grow"></span><button id="lfClose" title="Close (Esc)">×</button></div>' +
    '<div id="lfBody" class="keysbody"></div><div class="rcv-foot"><button id="lfCancel" class="primary-outline">Cancel</button><button id="lfGo" class="primary" title="Send it to this screen’s processor. Not saved.">Send</button></div></div>';
  document.body.appendChild(d);
  var i = document.createElement('input'); i.type = 'file'; i.id = 'lfFile'; i.accept = '.cube,.3dl'; i.hidden = true; document.body.appendChild(i);
  i.onchange = function () { lfLoad(this.files[0]); };
  $('lfClose').onclick = $('lfCancel').onclick = function () { clearTimeout(lf.timer); lf.timer = 0; d.hidden = true; };
  $('lfGo').onclick = function () { lfSend(); };
  $('scForm').addEventListener('click', function (e) {
    var b = e.target.closest('[data-lf]'); if (!b) return;
    if (b.dataset.lf === 'gamut') return gmOpen();
    if (b.dataset.lf === 'open') lfOpen(); else lfRemove();
  });
}

if (typeof module !== 'undefined' && module.exports) module.exports = { lutFit: lutFit, lfDe: lfDe, lfRecord: lfRecord, lfTableHex: lfTableHex, lfCube: lfCube, lfHex: lfHex, lfDark: lfDark, lfDarkText: lfDarkText };
