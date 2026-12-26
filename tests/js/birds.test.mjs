import assert from 'node:assert/strict';
import { makeFlock, flockAt } from '../../simbici/web/birds.js';

const f = makeFlock(42);
assert.ok(f.n >= 5 && f.n <= 12 && f.birds.length === f.n);
assert.ok(f.r >= 45 && f.r <= 135 && f.h >= 15 && f.h <= 40);
assert.deepEqual(makeFlock(42), f);                      // the same seed, the same flock
const a = flockAt(f, 10), b = flockAt(f, 10.1);
assert.equal(a.length, f.n);
for (let i = 0; i < f.n; i++) {
  const r = Math.hypot(a[i].x, a[i].z);
  assert.ok(Math.abs(r - f.r) < 5, `bird ${i} on its circle`);
  assert.ok(a[i].flap >= -1 && a[i].flap <= 1);
  // it flies the way it faces: from a to b along (-sin yaw, -cos yaw)
  const dx = b[i].x - a[i].x, dz = b[i].z - a[i].z, L = Math.hypot(dx, dz);
  assert.ok((dx * -Math.sin(a[i].yaw) + dz * -Math.cos(a[i].yaw)) / L > 0.95, `bird ${i} faces its way`);
}
// some glide, some flap, over a minute
let glides = 0, beats = 0;
for (let t = 0; t < 60; t += 0.5) for (const x of flockAt(f, t)) (Math.abs(x.flap) <= 0.15 ? glides++ : beats++);
assert.ok(glides > 0 && beats > 0);
console.log('birds ok');
