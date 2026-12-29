import assert from 'node:assert/strict';
import { SideRoads } from '../../simbici/web/side-roads.js';
import { parkedCars, parkedOnRoute, carMesh, carTypeOf, CAR_TYPES, CAR_TYPE_NAMES, CAR_COLOURS, CAR_LEN, CAR_WIDTH } from '../../simbici/web/cars.js';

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
// the mesh: on the ground, the roof at 1.45 m, the car's length and width; within budget
const { hi, lo } = carMesh();
for (const m of [hi, lo]) {
  const n = m.pos.length / 3, ax = (k) => Array.from({ length: n }, (_, i) => m.pos[3 * i + k]);
  const [xs, ys, zs] = [ax(0), ax(1), ax(2)];
  assert.equal(m.col.length, 3 * n); assert.equal(m.paint.length, n); assert.equal(n % 3, 0);
  assert.ok(Math.abs(Math.max(...ys) - 1.45) < 0.01 && Math.min(...ys) > -1e-6, String([Math.min(...ys), Math.max(...ys)]));
  assert.ok(Math.max(...zs) - Math.min(...zs) <= CAR_LEN + 0.02 && Math.max(...zs) - Math.min(...zs) > CAR_LEN - 0.05);
  assert.ok(Math.max(...xs) - Math.min(...xs) <= CAR_WIDTH + 0.04);
  // every triangle faces outward: away from the car's middle line, in the main (not the wheels')
  assert.ok([...m.paint].some((p) => p === 1) && [...m.paint].some((p) => p === 0));
}
const tris = (m) => m.pos.length / 9;
assert.ok(tris(hi) <= 240 && tris(lo) <= 40 && tris(lo) < tris(hi) / 4, `${tris(hi)} ${tris(lo)}`);
// the wheels touch the ground (y = 0) under the car
assert.ok(Array.from({ length: hi.pos.length / 3 }, (_, i) => hi.pos[3 * i + 1]).filter((y) => y < 1e-6).length >= 4);
// faces of the body's top point up: no flipped triangles on the roof and bonnet
for (let t = 0; t < tris(hi); t++) {
  const p = (k, c) => hi.pos[9 * t + 3 * k + c];
  const u = [0, 1, 2].map((c) => p(1, c) - p(0, c)), v = [0, 1, 2].map((c) => p(2, c) - p(0, c));
  const ny = u[2] * v[0] - u[0] * v[2], nx = u[1] * v[2] - u[2] * v[1], nz = u[0] * v[1] - u[1] * v[0];
  const cy = (p(0, 1) + p(1, 1) + p(2, 1)) / 3, cx = (p(0, 0) + p(1, 0) + p(2, 0)) / 3;
  if (cy > 1.4) assert.ok(ny > 0, `roof triangle ${t} faces down`);
  if (Math.abs(cx) > 0.89 && cy > 0.45 && cy < 0.9 && Math.abs(nx) > Math.abs(ny) + Math.abs(nz)) assert.ok(nx * cx > 0, `side triangle ${t} faces in`);
}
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

// the body types: one shape (the same vertices), each its own size; every type's roof faces up
// and its sides out with the saloon's vertex order
assert.equal(hi.posTypes.length, CAR_TYPE_NAMES.length - 1);
const tops = [hi.pos, ...hi.posTypes].map((pos) => {
  assert.equal(pos.length, hi.pos.length);
  const ys = Array.from({ length: pos.length / 3 }, (_, i) => pos[3 * i + 1]), top = Math.max(...ys);
  assert.ok(Math.min(...ys) > -1e-6);
  for (let t = 0; t < pos.length / 9; t++) {
    const p = (k, c) => pos[9 * t + 3 * k + c];
    const u = [0, 1, 2].map((c) => p(1, c) - p(0, c)), v = [0, 1, 2].map((c) => p(2, c) - p(0, c));
    const ny = u[2] * v[0] - u[0] * v[2], cy = (p(0, 1) + p(1, 1) + p(2, 1)) / 3;
    if (cy > top - 0.02) assert.ok(ny > 0, `roof triangle ${t} faces down (top ${top})`);
  }
  const zs = Array.from({ length: pos.length / 3 }, (_, i) => pos[3 * i + 2]);
  assert.ok(Math.max(...zs) - Math.min(...zs) < 4.6);
  return top;
});
assert.ok(tops[CAR_TYPE_NAMES.indexOf('van')] > 1.85 && tops[CAR_TYPE_NAMES.indexOf('suv')] > 1.65 && tops[0] < 1.5, String(tops));
// the mix: saloons and hatchbacks most, some SUVs, a few vans
const mix = [0, 0, 0, 0];
for (let i = 0; i < 2000; i++) mix[carTypeOf(i * 3.17 + 0.5)]++;
assert.ok(mix[0] > 500 && mix[1] > 500 && mix[2] > 200 && mix[3] > 100 && mix[3] < mix[2], String(mix));
console.log('car types ok');
