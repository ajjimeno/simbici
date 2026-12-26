import assert from 'node:assert/strict';
import { solarHour, sunVector, golden, TIMES } from '../../simbici/web/sun.js';

const el = v => Math.asin(v.y) * 180 / Math.PI;
const midsummer = new Date(2027, 5, 21), midwinter = new Date(2027, 11, 21);

assert.deepEqual(TIMES, ['morning', 'noon', 'evening']);
assert.equal(solarHour(38, midsummer, 'morning'), 10.5);
assert.equal(solarHour(38, midsummer, 'noon'), 12);
// the evening comes later in summer than in winter, and in the afternoon
const hs = solarHour(38.5, midsummer, 'evening'), hw = solarHour(38.5, midwinter, 'evening');
assert.ok(hs > 18.5 && hs < 19.5, hs);
assert.ok(hw > 15.5 && hw < 16.5, hw);
// the evening sun is low in the west; noon is the highest
for (const d of [midsummer, midwinter]) {
  const e = sunVector(38.5, d, 'evening'), m = sunVector(38.5, d, 'morning'), n = sunVector(38.5, d, 'noon');
  assert.ok(Math.abs(el(e) - 7) < 0.5, el(e));
  assert.ok(e.x < -0.3, 'west');
  assert.ok(el(n) >= el(m));
  for (const v of [e, m, n]) assert.ok(Math.abs(Math.hypot(v.x, v.y, v.z) - 1) < 1e-9);
}
// noon: due south in the north, due north in the south
assert.ok(sunVector(45, midwinter, 'noon').z > 0.5);
assert.ok(sunVector(-37, midsummer, 'noon').z < -0.5);
// polar days and nights still give an evening
assert.equal(solarHour(78, midsummer, 'evening'), 19);
assert.equal(solarHour(78, midwinter, 'evening'), 13);
assert.ok(el(sunVector(78, midwinter, 'evening')) >= 4 - 1e-9);
// gold: none with a high sun, all of it at the horizon
assert.equal(golden(30), 0); assert.equal(golden(4), 1); assert.ok(golden(7) > 0.5);
console.log('sun ok');
