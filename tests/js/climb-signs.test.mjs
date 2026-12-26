// Climb signs (simbici/web/climb-signs.js) under node, run by tests/test_cornering.py: where
// the km signs stand, the grade and colour band of the next km, the summit sign, miles and feet
// in imperial units, the out-and-back's way back, and the texts in English and Spanish.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const web = new URL('../../simbici/web/', import.meta.url);
const S = await import(new URL('climb-signs.js', web));
const i18n = await import(new URL('i18n.js', web));
const { signPlan, band, eleAt, baseName, signed } = S;
const { _install, _installUnits, M_PER_MI } = i18n;
const load = (code) => JSON.parse(readFileSync(new URL(`locales/${code}.json`, web), 'utf8'));
_install({ en: load('en'), es: load('es') }, 'en');
_installUnits('metric');

// A road: flat 500 m, then a 5.2 km climb in pitches of 3 / 5 / 8 / 11 / 6 % and 0.2 km at 6 %,
// then 500 m flat. Points every 10 m: [lat, lon, ele, dist].
const pitches = [3, 5, 8, 11, 6, 6];   // % for each km from the foot (the last one 200 m)
const START = 500, LEN = 5200, TOP = START + LEN;
const gradeAt = (d) => (d < START || d >= TOP ? 0 : pitches[Math.floor((d - START) / 1000)]);
const points = [];
let ele = 800;
for (let d = 0; d <= TOP + 500; d += 10) {
  points.push([45, 7, ele, d]);
  ele += gradeAt(d) / 100 * 10;
}
const topEle = eleAt(points, TOP);
const climb = { id: '500-5700', start_m: START, end_m: TOP, length_m: LEN, avg_grade: 6.8, category: 'Cat 2', top_ele: Math.round(topEle), name: 'The climb' };

// --- bands
assert.equal(band(2.5), 'green'); assert.equal(band(3.9), 'green');
assert.equal(band(4), 'blue'); assert.equal(band(6.9), 'blue');
assert.equal(band(7), 'red'); assert.equal(band(9.9), 'red');
assert.equal(band(10), 'black'); assert.equal(band(14), 'black');
assert.ok(signed(climb) && !signed({ category: 'Uncategorised' }) && !signed(null));
assert.equal(baseName('Col du Galibier (out and back ×3)'), 'Col du Galibier');
assert.equal(baseName('Mt Hamilton'), 'Mt Hamilton');

// --- metric: a sign every km before the top, counting down, and the summit sign
{
  const signs = signPlan([climb], points, { name: 'Col de Test' });
  const km = signs.filter(s => s.kind === 'km');
  assert.deepEqual(km.map(s => s.n), [5, 4, 3, 2, 1]);
  assert.deepEqual(km.map(s => s.d), [700, 1700, 2700, 3700, 4700]);
  // the next km from each sign: 5 km to go starts 200 m into the 3 % pitch, so 0.8 km at 3 %
  // and 0.2 km at 5 %; and so on
  const want = [0.8 * 3 + 0.2 * 5, 0.8 * 5 + 0.2 * 8, 0.8 * 8 + 0.2 * 11, 0.8 * 11 + 0.2 * 6, 6];
  km.forEach((s, i) => assert.ok(Math.abs(s.grade - want[i]) <= 0.11, `sign ${s.n}: ${s.grade} vs ${want[i]}`));
  assert.deepEqual(km.map(s => s.band), ['green', 'blue', 'red', 'black', 'blue']);
  assert.equal(km[0].label, '5 km · 3.4 %');
  assert.equal(km[0].unit, 'km');
  const top = signs.at(-1);
  assert.equal(top.kind, 'top'); assert.equal(top.d, TOP);
  assert.equal(top.name, 'Col de Test');
  assert.equal(top.altitude, `${Math.round(topEle).toLocaleString('en')} m`);
  assert.equal(top.category, 'Cat 2');
}

// --- uncategorised climbs get none; several climbs are named by number
{
  assert.deepEqual(signPlan([{ ...climb, category: 'Uncategorised' }], points), []);
  const two = signPlan([climb, { ...climb, id: 'b', start_m: 6000, end_m: 6500, category: 'Cat 4' }], points, { name: 'Route' });
  assert.deepEqual(two.filter(s => s.kind === 'top').map(s => s.name), ['Climb 1', 'Climb 2']);
  // a climb with its own name (a pass at the top) is called by it; the others keep their number
  const named = signPlan([climb, { ...climb, id: 'b', start_m: 6000, end_m: 6500, category: 'Cat 4' }], points,
    { name: 'Route', names: (c) => (c.id === 'b' ? 'Ebbetts Pass' : null) });
  assert.deepEqual(named.filter(s => s.kind === 'top').map(s => s.name), ['Climb 1', 'Ebbetts Pass']);
  // a climb shorter than a km has only its summit sign
  assert.equal(two.filter(s => s.climb === 'b').length, 1);
  // in ride order
  assert.deepEqual(two.map(s => s.d), [...two.map(s => s.d)].sort((a, b) => a - b));
}

// --- imperial: a sign every mile, altitude in feet
{
  _installUnits('imperial');
  const signs = signPlan([climb], points, { name: 'Col de Test' });
  const mi = signs.filter(s => s.kind === 'km');
  assert.deepEqual(mi.map(s => s.n), [3, 2, 1]);
  mi.forEach((s, i) => assert.ok(Math.abs(s.d - (TOP - (3 - i) * M_PER_MI)) < 1e-6));
  assert.equal(mi[0].unit, 'mi');
  assert.match(mi[0].label, /^3 mi · \d+\.\d %$/);
  assert.equal(signs.at(-1).altitude, `${Math.round(topEle / 0.3048).toLocaleString('en')} ft`);
  // explicit system wins over the one in use
  assert.equal(signPlan([climb], points, { system: 'metric' }).filter(s => s.kind === 'km').length, 5);
  _installUnits('metric');
}

// --- out and back: the way back's own climb (in ride distance past the turn) gets its own
// signs, counting down toward its own top (the way down of the first climb has none)
{
  const L = points.at(-1)[3];
  const back = points.slice(0, -1).reverse().map(p => [p[0], p[1], p[2], 2 * L - p[3]]);
  const oab = points.concat(back);
  // the server finds no climb on the way down of this road; a pretend climb on the way back
  // (a pass climbed from the other side) stands where it is in ride distance
  const other = { ...climb, id: 'back', start_m: 2 * L - 5000, end_m: 2 * L - 2000, category: 'Cat 3' };
  const signs = signPlan([climb, other], oab);
  const theirs = signs.filter(s => s.climb === 'back' && s.kind === 'km');
  assert.deepEqual(theirs.map(s => s.n), [3, 2, 1]);
  assert.ok(theirs.every(s => s.d > L && s.d < 2 * L));
  assert.ok(signs.filter(s => s.climb === climb.id).every(s => s.d <= L));
}

// --- Spanish
{
  _install({ en: load('en'), es: load('es') }, 'es');
  const signs = signPlan([climb], points, { category: (c) => c.replace('Cat ', '') + 'ª cat.' });
  assert.equal(signs[0].label, '5 km · 3,4 %');
  assert.equal(signs.at(-1).name, 'Subida 1');
  assert.equal(signs.at(-1).category, '2ª cat.');
  assert.equal(i18n.t('climb_signs.to_top'), 'a la cima');
  assert.equal(i18n.t('climb_signs.road_paint'), 'GPM');
  _install({ en: load('en'), es: load('es') }, 'en');
  assert.equal(i18n.t('climb_signs.road_paint'), 'KOM');
}

console.log('climb signs: ok');
