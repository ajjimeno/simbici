import assert from 'node:assert/strict';
import { Traffic, trafficAt, AHEAD, BEHIND } from '../../simbici/web/traffic.js';

let seed = 7; const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const road = (gap, speed, length = 20000, loop = false) => ({ gapAt: () => gap, speedAt: () => speed, length, loop });

// a fresh road fills ahead: about AHEAD / gap cars, all ahead, none past AHEAD
const t = new Traffic(rand);
let cars = t.update(0, 1000, road(160, 11));
assert.ok(cars.length >= 3 && cars.length <= 8, String(cars.length));
assert.ok(cars.every((c) => c.d > 1000 && c.d <= 1000 + AHEAD));
assert.ok(cars.every((c, i) => i === 0 || c.d > cars[i - 1].d));
// they drive toward the rider; once behind by BEHIND they go; new ones come ahead
const first = cars[0].d;
cars = t.update(1, 1000, road(160, 11));
assert.ok(Math.abs(cars[0].d - (first - 11)) < 1e-9);
let seen = 0;
for (let s = 0; s < 600; s++) { cars = t.update(0.1, 1000 + s * 0.8, road(160, 11)); seen = Math.max(seen, cars.length); }
assert.ok(cars.every((c) => c.d > 1000 + 599 * 0.8 - BEHIND - 1e-6));
assert.ok(cars.length >= 2 && seen <= 10, cars.length + ' ' + seen);
// the road's end: none past it (not a loop), none behind its start
const e = new Traffic(rand);
assert.ok(e.update(0, 19800, road(100, 11)).every((c) => c.d <= 20000));
const s0 = new Traffic(rand);
for (let i = 0; i < 300; i++) s0.update(0.1, 10, road(100, 11));
assert.ok(s0.cars.every((c) => c.d > 0));
// a jump back drops what is far ahead and refills
const j = new Traffic(rand); j.update(0, 5000, road(160, 11));
assert.ok(j.update(0, 1000, road(160, 11)).every((c) => c.d < 1000 + AHEAD + 300));
// out of town sparser and faster; narrow roads sparsest
assert.ok(trafficAt(true, 4).gap < trafficAt(false, 4).gap && trafficAt(false, 4).gap < trafficAt(false, 2).gap);
assert.ok(trafficAt(false, 4).speed > trafficAt(true, 4).speed);
console.log('traffic ok');
