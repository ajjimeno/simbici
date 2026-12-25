import assert from 'node:assert/strict';
import { SideRoads } from '../../simbici/web/side-roads.js';
import { parkedCars, parkedOnRoute, carParts, CAR_COLOURS } from '../../simbici/web/cars.js';

// a flat origin: lon/lat are metres
const origin = { toLocal: (lon, lat) => [lon, lat] };
let seed = 1; const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const town = { has: () => true }, nowhere = { has: () => false }, far = () => Infinity;
// points are [lat, lon] = [z, x]: a 300 m street, 8 m wide, along z at x 0; a crossing street at
// z 150; a path at x 50; a 4 m lane at x 100
const side = new SideRoads([
  ['plain', 8, [[0, 0], [300, 0]]],
  ['plain', 8, [[150, -40], [150, 40]]],
  ['path', 3, [[0, 50], [300, 50]]],
  ['plain', 4, [[0, 100], [300, 100]]],
], origin);
const cars = parkedCars(side, town, far, rand);
// on the main street, at both kerbs, about half the slots
const main = cars.filter((c) => Math.abs(c[0]) < 10 && Math.abs(c[1] - 150) > 30);
assert.ok(main.length > 40 && main.length < 70, String(main.length));   // 240 m: 39 slots a side, 70% taken
assert.ok(main.some((c) => c[0] > 0) && main.some((c) => c[0] < 0));
assert.ok(main.every((c) => Math.abs(Math.abs(c[0]) - 2.85) < 1e-6));
// none on the path; the 4 m lane is too narrow
assert.ok(!cars.some((c) => Math.abs(c[0] - 50) < 5));
assert.ok(!cars.some((c) => Math.abs(c[0] - 100) < 3));
// none at the junction
assert.ok(!cars.some((c) => Math.abs(c[1] - 150) < 9 && Math.abs(c[0]) < 6));
// none off the town, none by the ridden road
assert.equal(parkedCars(side, nowhere, far, rand).length, 0);
assert.equal(parkedCars(side, town, () => 0, rand).length, 0);
// headed along the street (either way), colours in range
assert.ok(main.every((c) => Math.abs(Math.sin(c[2])) < 0.05) && cars.every((c) => c[3] >= 0 && c[3] < CAR_COLOURS.length));
// the cap
assert.equal(parkedCars(side, town, far, rand, 10).length, 10);
// the parts: tyres on the ground, the roof the top at ~1.47 m
const parts = carParts();
assert.equal(parts.filter((p) => p.shade < 0.1).length, 4);
assert.ok(parts.every((p) => p.at[1] - p.size[1] / 2 >= -1e-9));
assert.ok(Math.abs(Math.max(...parts.map((p) => p.at[1] + p.size[1] / 2)) - 1.465) < 0.01);
// the ridden road: wide in town; narrow, a bridge, the start's 30 m: none
const N = 41, geo = { n: N, x: new Float64Array(N), z: Float64Array.from({ length: N }, (_, i) => i * 10),
  d: Float64Array.from({ length: N }, (_, i) => i * 10), half: new Float32Array(N).fill(5),
  bridge: new Uint8Array(N), tunnel: new Uint8Array(N), length: 400, y: Float64Array.from({ length: N }, (_, i) => i * 0.5) };
geo.x = new Float64Array(N).fill(1000);      // away from the side streets above
const rc = parkedOnRoute(geo, side, town, rand);
assert.ok(rc.length > 60 && rc.length < 100, String(rc.length));            // 340 m: 55 slots a side, 70%
assert.ok(rc.every((c) => Math.abs(Math.abs(c[0] - 1000) - 3.85) < 1e-6));  // at the kerb, 3.85 m out
assert.ok(rc.every((c) => c[1] >= 30 && c[1] <= 370));
geo.half.fill(3.8);
assert.equal(parkedOnRoute(geo, side, town, rand).length, 0);
geo.half.fill(5); geo.bridge.fill(1);
assert.equal(parkedOnRoute(geo, side, town, rand).length, 0);
geo.bridge.fill(0);
assert.equal(parkedOnRoute(geo, side, nowhere, rand).length, 0);
// a path alongside the kerb leaves it clear; a street across it does not
const by = new SideRoads([['path', 2, [[0, 1006], [400, 1006]]], ['plain', 8, [[200, 980], [200, 1020]]]], origin);
const rb = parkedOnRoute(geo, by, town, rand);
assert.ok(rb.length > 40, String(rb.length));
assert.ok(!rb.some((c) => Math.abs(c[1] - 200) < 8));
// a wide painted road (a through road) has none
assert.equal(parkedCars(new SideRoads([['painted', 12, [[0, 0], [300, 0]]]], origin), town, far, rand).length, 0);
assert.ok(parkedCars(new SideRoads([['painted', 7, [[0, 0], [300, 0]]]], origin), town, far, rand).length > 20);
// the ridden road's cars stand on its surface: its height and slope (5%, either way)
assert.ok(rc.every((c) => Math.abs(c[4] - c[1] * 0.05) < 1e-6 && Math.abs(Math.abs(c[5]) - 0.05) < 1e-9));
// none by a marked crossing
assert.ok(!parkedOnRoute(geo, side, town, rand, 20000, [200]).some((c) => Math.abs(c[1] - 200) < 8));
console.log('cars ok');
