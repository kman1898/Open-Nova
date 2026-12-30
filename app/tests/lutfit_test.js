// node app/tests/lutfit_test.js — a LUT on NovaLCT cards (js/app-lutfit.js): what fits as curves, what needs the gamut matrix, what
// can't be done and says so, the card's tables and NovaLCT's colour-space record.
var path = require('path'), V = require(path.join(__dirname, '..', 'js', 'app-lut3d.js'));
global.lutCloud = V.lutCloud; global.lutPick = V.lutPick;
var X = require(path.join(__dirname, '..', 'js', 'app-lutfit.js'));
global.lfHex = X.lfHex; global.gmRecord = require(path.join(__dirname, '..', 'js', 'app-gamut.js')).gmRecord;
var fails = 0, G = 2.8;
function ok(cond, text) { console.log((cond ? 'PASS ' : 'FAIL ') + text); if (!cond) fails++; }
function cube(N, f) {
  var t = ['LUT_3D_SIZE ' + N];
  for (var b = 0; b < N; b++) for (var g = 0; g < N; g++) for (var r = 0; r < N; r++) t.push(f(r / (N - 1), g / (N - 1), b / (N - 1)).map(function (v) { return Math.max(0, Math.min(1, v)).toFixed(6); }).join(' '));
  return t.join('\n');
}
function fit(N, f) { return X.lutFit(V.lutParse(cube(N, f), 't.cube').lut, G); }
var pow = Math.pow, lin = function (v) { return pow(v, G); }, enc = function (v) { return pow(Math.max(0, Math.min(1, v)), 1 / G); };

var a = fit(17, function (r, g, b) { return [r, g, b]; });
ok(!a.matrix && a.mean < .05 && a.max < .3, 'identity: curves only, nothing moves (' + a.mean.toFixed(3) + ' %)');
var g28 = a.tables[0], off = 0;
for (var i = 0; i < 256; i++) off = Math.max(off, Math.abs(g28[i] - Math.round(65535 * pow(i / 255, G))));
ok(off <= 1 && a.tables[0][255] === 65535 && a.tables[0][0] === 0, 'identity: the table is the plain gamma, as the closed form (off by ' + off + ')');

var b = fit(33, function (r, g, c) { return [pow(r, 1.2), g * .9, pow(c, .85)]; });
ok(!b.matrix && b.mean < .4, 'per-colour curves and gain: exact without the matrix (' + b.mean.toFixed(2) + ' %)');
ok(b.tables[0][128] !== b.tables[1][128] && b.tables[1][128] !== b.tables[2][128], 'the three tables differ');

var M = [[.8, .15, .05], [.05, .9, .05], [.02, .08, .9]];   // a gamut pull in light
var c = fit(33, function (r, g, bl) { var l = [lin(r), lin(g), lin(bl)]; return M.map(function (m) { return enc(m[0] * l[0] + m[1] * l[1] + m[2] * l[2]); }); });
ok(!!c.matrix && c.mean < .6, 'a gamut change: found as a matrix (' + c.mean.toFixed(2) + ' %, ' + (c.matrix || []).join(' ') + ')');
ok(c.matrix && M.every(function (m, i) { return m.every(function (v, j) { return Math.abs(c.matrix[i * 3 + j] / 255 - v) < .04; }); }), 'the matrix found is the one in the LUT');
ok(c.matrix && c.matrix.every(function (v) { return v >= 0 && v <= 255; }), 'matrix bytes stay 0-255 (the cards take 0 to 1)');

var d = fit(33, function (r, g, bl) { return [(r > .5 && g < .4) ? 1 - r : r, g, bl > g ? g : bl]; });   // colour-range twists
ok(d.de > 3 && !/close/i.test(d.verdict), 'a LUT that bends one colour range is called out (ΔE ' + d.de.toFixed(1) + ': ' + d.verdict + ')');

// Greys first (2026-12-23): a gamut pull that isn't additive, as a measured LUT is (blue alone much darker than blue in white). The old
// fit lifted black (red at 9 % signal) and lost the darkest greys there.
var N2 = [[.55, .32, .03], [.03, .94, .01], [.01, .02, .92]], nonAdd = function (lift) { return function (r, g, bl) {
  var l = [lin(r), lin(g), lin(bl)], o = N2.map(function (m) { return enc(m[0] * l[0] + m[1] * l[1] + m[2] * l[2]); });
  if (bl > 0) o[2] *= 1 - .18 * Math.max(0, bl - Math.max(r, g)) / bl;
  return o.map(function (v) { return lift + v * (1 - lift); }); }; };
function greyOut(x, i) {   // what the cards make of grey code i, as signal
  var t = [0, 1, 2].map(function (k) { return x.tables[k][i] / 65535; }), m = x.matrix;
  return [0, 1, 2].map(function (k) { return enc(m ? (m[k * 3] * t[0] + m[k * 3 + 1] * t[1] + m[k * 3 + 2] * t[2]) / 255 : t[k]); });
}
function greyOff(x, f, codes) { return Math.max.apply(null, codes.map(function (i) { var o = greyOut(x, i), w = f(i / 255, i / 255, i / 255); return Math.max.apply(null, o.map(function (v, k) { return Math.abs(v - w[k]); })); })); }
var h = fit(33, nonAdd(0)), dk = [8, 16, 24, 32, 48, 64], hd = greyOff(h, nonAdd(0), dk), hw = greyOff(h, nonAdd(0), [96, 128, 192, 255]);
ok(!!h.matrix && h.tables.every(function (t) { return t[0] === 0; }), 'a measured gamut LUT: black stays black (entry 0: ' + h.tables.map(function (t) { return t[0]; }).join(' ') + ')');
ok(hd < .006, '… dark greys (codes 8-64) within 0.6 % of the LUT (' + (hd * 100).toFixed(2) + ' %)');
ok(hw < .006, '… the other greys and white too (' + (hw * 100).toFixed(2) + ' %)');
ok(h.grey < .4 && h.mean < 3, '… and the colours as close as they get (' + h.mean.toFixed(2) + ' % average, greys ' + (h.grey || 0).toFixed(2) + ' %)');
var li = nonAdd(.08), hl = fit(33, li);
ok(hl.tables.some(function (t) { return t[0] > 0; }) && greyOff(hl, li, [0].concat(dk)) < .012, 'a LUT that does lift black still does (' + (greyOff(hl, li, [0].concat(dk)) * 100).toFixed(2) + ' %)');
ok(d.tables.every(function (t) { return t[0] === 0; }) && b.tables.every(function (t) { return t[0] === 0; }), 'curves only: black stays black too');
var z = fit(17, function (r, g, bl) { return [r, g, 0]; }), y3 = fit(17, function (r, g, bl) { var v = (r + g + bl) / 3; return [v, v, v]; });
ok(!z.matrix && z.tables[2][255] === 0, 'a LUT without blue: curves, no matrix, no crash');
ok(y3.tables.every(function (t) { return t.length === 256 && t.every(function (v) { return v >= 0 && v <= 65535; }); }) && y3.grey < 1, 'black and white (no inverse): greys still right (' + (y3.grey || 0).toFixed(2) + ' %, ' + y3.verdict + ')');

['warm', 'teal'].forEach(function (k) { var w = X.lutFit(V.lutParse(V.lutMakeCube(k, 33, k), k + '.cube').lut, G); console.log('     ' + k + ' look: ' + w.verdict + ', ΔE ' + w.de.toFixed(1) + ' average, ' + w.deMax.toFixed(1) + ' worst, matrix ' + !!w.matrix); });
// Judged as a meter would (2026-12-23). The formula first: three of Sharma's published CIEDE2000 pairs.
ok([[[50, 2.6772, -79.7751], [50, 0, -82.7485], 2.0425], [[50, 2.5, 0], [73, 25, -18], 27.1492], [[2.0776, .0795, -1.135], [.9033, -.0636, -.5514], .9082]].every(function (t) { return Math.abs(X.lfDe(t[0], t[1]) - t[2]) < 1e-4; }), 'ΔE 2000 gives the published values');
// A wall's LEDs → the calibration LUT that makes it Rec.709 → the fit → what a meter would read off the wall, for LEDs that differ from
// the fit's typical ones. Blue is the hard one: LEDs whose blue isn't as deep as Rec.709's can't be matched by a matrix either.
var P709 = [[.4123908, .3575843, .1804808], [.212639, .7151687, .0721923], [.0193308, .1191948, .9505322]], mul = function (m, v) { return m.map(function (w) { return w[0] * v[0] + w[1] * v[1] + w[2] * v[2]; }); };
function inv3(m) { var c = function (i, j) { var a = (i + 1) % 3, b2 = (i + 2) % 3, d2 = (j + 1) % 3, e = (j + 2) % 3; return m[a][d2] * m[b2][e] - m[a][e] * m[b2][d2]; }, dt = m[0][0] * c(0, 0) + m[0][1] * c(0, 1) + m[0][2] * c(0, 2); return [0, 1, 2].map(function (i) { return [0, 1, 2].map(function (j) { return c(j, i) / dt; }); }); }
var SKIN = [[115, 82, 68], [194, 150, 130], [98, 122, 157], [87, 108, 67], [214, 126, 44], [193, 90, 99], [157, 188, 64], [224, 163, 46], [70, 148, 73], [175, 54, 60], [231, 199, 31], [8, 133, 161]], D65 = [.95047, 1, 1.08883];
var lab = function (x) { var f = x.map(function (v, i) { v /= D65[i]; return v > 216 / 24389 ? Math.cbrt(v) : (24389 / 27 * v + 16) / 116; }); return [116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])]; };
[['greenish blue', [.6906, .3092, .528], [.1527, .7311, 1], [.1278, .0779, .165], 1.3, 1.5], ['common SMD', [.69, .308, .42], [.19, .72, 1], [.135, .06, .12], .4, .8], ['wide green', [.7, .299, .4], [.15, .75, 1], [.13, .05, .11], .3, .8], ['narrow', [.67, .325, .38], [.26, .68, 1], [.145, .055, .11], .3, .8]].forEach(function (w) {
  var led = [w[1], w[2], w[3]].map(function (q) { return [q[2] * q[0] / q[1], q[2], q[2] * (1 - q[0] - q[1]) / q[1]]; }), N = [0, 1, 2].map(function (k) { return led.map(function (c) { return c[k]; }); });
  var A = inv3(N), ideal = function (v) { return mul(A, mul(P709, v)); }, k = 1 / Math.max.apply(null, ideal([1, 1, 1]));
  var x = fit(17, function (r, g, bl) { return ideal([lin(r), lin(g), lin(bl)]).map(function (v) { return enc(v * k); }); });
  var shown = function (rgb) { var t = rgb.map(function (v, c) { return x.tables[c][v] / 65535; }); return mul(N, x.matrix ? [0, 3, 6].map(function (i) { return (x.matrix[i] * t[0] + x.matrix[i + 1] * t[1] + x.matrix[i + 2] * t[2]) / 255; }) : t); };
  var white = shown([255, 255, 255])[1], off = function (rgb) { return X.lfDe(lab(mul(P709, rgb.map(function (v) { return lin(v / 255); }))), lab(shown(rgb).map(function (v) { return v / white; }))); };
  var avg = SKIN.reduce(function (s, q) { return s + off(q); }, 0) / SKIN.length, red = off([255, 0, 0]);
  ok(avg < w[4] && red < w[5] && off([255, 255, 255]) < .5, 'a calibration LUT on a wall with ' + w[0] + ' LEDs: chart colours ΔE ' + avg.toFixed(2) + ', red ' + red.toFixed(2) + ' (matrix ' + (x.matrix || []).join(' ') + ')');
});
// The dark end (2026-12-23): what is measured there must reach the cards, and a LUT with no dark points must say so.
var HAND = [[139, 69, 22], [13, 236, 0], [5, 4, 234]].map(function (m) { return m.map(function (v) { return v / 255; }); });
// a calibration LUT on a gamma g wall; up(level) = how much more or less light its greys have there
function calib(N, g, up) { return X.lutFit(V.lutParse(cube(N, function (r, gr, bl) {
  var k = up((r + gr + bl) / 3); return HAND.map(function (m) { return pow(Math.max(0, Math.min(1, (m[0] * pow(r, g) + m[1] * pow(gr, g) + m[2] * pow(bl, g)) * k)), 1 / g); });
}), 't.cube').lut, g); }
var near = function (a2, b2, by) { return a2.every(function (v, i) { return Math.abs(v - b2[i]) <= by; }); }, codes = function (D) { return D.bad.map(function (q) { return q.code; }); };
var hc = calib(33, 2.4, function () { return 1; });
ok(hc.matrix.every(function (v, i) { return Math.abs(v - HAND[i / 3 | 0][i % 3] * 255) <= 1; }) && hc.de < .1, 'a LUT that asks for the user’s hand matrix gives it back (' + hc.matrix.join(' ') + ', ΔE ' + hc.de.toFixed(2) + ')');
var bump = calib(65, 2.4, function (v) { return Math.abs(v - 3 / 64) < 1e-6 ? 1.25 : 1; }), bd = X.lfDark(bump), b12 = bd.at(12), b20 = bd.at(20);
ok(near(b12.light, b12.light.map(function (v, i) { return bd.ref[i] * 1.24; }), 3) && near(b20.light, bd.ref, 2), '65 points: a step on one dark grey point (code 12) reaches the cards, its neighbours stay (code 12 ' + b12.light.map(Math.round).join('/') + ' %, code 20 ' + b20.light.map(Math.round).join('/') + ' %)');
ok(codes(bd).indexOf(12) >= 0 && codes(bd).indexOf(20) < 0 && /too bright\.$/.test(X.lfDarkText(bd)) && !/dark\./.test(X.lfDarkText(bd)), '… and is pointed out as too bright: ' + X.lfDarkText(bd));
// a 9-point profile's fill-in below 12.5 %, as on the user's wall: 54 % of the light at 6.3 %, 73 % at 9.4 %
var FILL = [[0, .4], [1 / 32, .5], [2 / 32, .54], [3 / 32, .73], [4 / 32, .97], [5 / 32, 1], [2, 1]], fill = function (v) { for (var i = 0; i < FILL.length - 2 && v > FILL[i + 1][0]; ) i++; var p0 = FILL[i], p1 = FILL[i + 1]; return p0[1] + (p1[1] - p0[1]) * (v - p0[0]) / (p1[0] - p0[0]); };
[65535, 32768].forEach(function (top) {
  var D = X.lfDark(calib(33, 2.4, fill), top), cs = codes(D);
  ok([8, 16, 24].every(function (k) { return cs.indexOf(k) >= 0; }) && cs.indexOf(32) < 0 && /too dark\.$/.test(X.lfDarkText(D)), 'a LUT with no dark points is called out at codes 8, 16 and 24 (tables to ' + top + '): ' + X.lfDarkText(D));
  var wrong = [];
  [17, 33, 65].forEach(function (N) { [1.8, 2.2, 2.4, 2.6, 2.8, 3.2, 4].forEach(function (g) { var q = X.lfDark(calib(N, g, function () { return 1; }), top); if (q.bad.length) wrong.push(N + '@' + g + ': ' + X.lfDarkText(q)); }); });
  ok(!wrong.length, 'clean LUTs, 17 to 65 points, gamma 1.8 to 4: no warning from whole table steps (tables to ' + top + ') ' + wrong.join(' '));
});
var plainD = X.lfDark(calib(33, 2.4, function () { return 1; }), 32768).at(8);
ok(plainD.table.every(function (v) { return v >= 7 && v <= 9; }) && near(plainD.light, [90, 98, 95], 12), 'code 8 at gamma 2.4 on cards that end at 32768: ' + plainD.table.join('/') + ', light ' + plainD.light.map(Math.round).join('/') + ' %');
ok(X.lfDark(a).bad.length === 0 && X.lfDarkText(X.lfDark(z)) === '' && near(X.lfDark(a).at(128).light, [100, 100, 100], .1), 'plain LUT: 100 % everywhere; one without blue: no warning, no crash');
var cu = V.lutParse(X.lfCube(c), 'fit.cube');
ok(cu.ok && cu.lut.size === c.K, 'the fit as a .cube for the picture');
ok(X.lfTableHex(a.tables).length === 3072, 'tables as bytes: 1536 B (R, G, B, u16)');
ok(X.lfTableHex(a.tables).slice(-4) === 'FFFF', 'little-endian, top entry full');

var pal = [0x6C, 0x33, 0x07, 0x03, 0xA9, 0x03, 0x01, 0x07, 0x4B], r = X.lfRecord(pal), u = function (o) { return parseInt(r.substr(o * 2 + 2, 2) + r.substr(o * 2, 2), 16); };
ok(r.length === 512 && r.slice(0, 10) === '4763096DFF', 'record: magic, type FF = custom');
ok(r.slice(32, 80) === '5E1AE40C6C07781E14059001240A590928235046B80B3075', 'record: original side = NovaLCT’s, byte for byte (from its recorded PAL record)');
// (8-bit coefficients: 1/255 of the blue primary alone moves x by about 0.01; this side of the record is for showing only)
ok(Math.abs(u(40) - 6400) < 150 && Math.abs(u(42) - 3300) < 150 && Math.abs(u(44) - 3000) < 150 && Math.abs(u(46) - 6000) < 150, 'record: NovaLCT’s PAL matrix gives back PAL’s primaries as the target (' + [u(40), u(42), u(44), u(46)].join(' ') + ')');
ok(r.slice(128, 192) === '6C003300070000000300A90003000000010007004B0000000000000000006C00', 'record: the matrix as NovaLCT stores it, m00 repeated at the end');
process.exit(fails ? 1 : 0);
