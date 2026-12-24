// Fairground rides (simbici/web/rides.js) under node, run by tests/test_rides.py.
import assert from 'node:assert/strict';

const { rideArrays } = await import(new URL('../../simbici/web/rides.js', import.meta.url));

// a flat local frame: 1e-5 degrees ~ 1 m
const toLocal = (la, lo) => [lo * 1e5, -la * 1e5];
const flat = () => 2;
const ring = (cx, cz, r, n = 12) => Array.from({ length: n + 1 }, (_, i) => {
  const a = (i % n) / n * Math.PI * 2;
  return [-(cz + Math.sin(a) * r) / 1e5, (cx + Math.cos(a) * r) / 1e5];
});
const box = (a) => {
  let y0 = Infinity, y1 = -Infinity;
  for (let i = 1; i < a.pos.length; i += 3) { y0 = Math.min(y0, a.pos[i]); y1 = Math.max(y1, a.pos[i]); }
  return [y0, y1];
};

assert.equal(rideArrays([], toLocal, flat), null);
assert.equal(rideArrays([{ k: 'ride' }, { p: [1, 2] }, null], toLocal, flat), null);

// every kind draws, on its ground, finite, a colour per vertex
for (const k of ['ride', 'wheel', 'drop', 'swing', 'carousel', 'ship']) {
  const a = rideArrays([{ k, p: ring(0, 0, 8), g: 10 }], toLocal, flat);
  assert.ok(a && a.pos.length > 90 && a.pos.length % 9 === 0, k);
  assert.equal(a.col.length, a.pos.length, k);
  assert.ok(a.pos.every(Number.isFinite), k);
  const [y0, y1] = box(a);
  assert.ok(y0 >= 9 - 1e-6 && y1 > 13, `${k}: ${y0}..${y1}`);
}
// a point ride, and one with no ground of its own: the ground given
const p = rideArrays([{ k: 'ride', p: [0, 0] }], toLocal, flat);
assert.ok(p && box(p)[0] >= 2 - 1e-6);
// a drop tower as tall as it's mapped
assert.ok(Math.abs(box(rideArrays([{ k: 'drop', p: [0, 0], g: 0, h: 30 }], toLocal, flat))[1] - 32.5) < 0.01);

// a coaster: up off the ground on its supports, its pieces at one height where they meet,
// low where covered
const line = (x0, x1) => [[0, x0 / 1e5], [0, x1 / 1e5]];
const c = rideArrays([{ k: 'coaster', p: line(0, 200), g: 0, w: 1 }], toLocal, flat);
const [cy0, cy1] = box(c);
assert.ok(cy0 >= -1.2 && cy1 > 6 && cy1 < 15.5, `${cy0}..${cy1}`);
const two = rideArrays([{ k: 'coaster', p: line(0, 100), g: 0 }, { k: 'coaster', p: line(100, 200), g: 5 }], toLocal, flat);
assert.ok(box(two)[0] >= -1.2 && box(two)[0] < 0);            // both on the lower ground: they meet
const shed = rideArrays([{ k: 'coaster', p: line(0, 100), g: 0, c: 1 }], toLocal, flat);
assert.ok(box(shed)[1] < 4.5);

console.log('rides ok');
