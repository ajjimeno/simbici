// The U-turn path (simbici/web/uturn.js) under node, run by tests/test_road_ends.py: it
// starts in the lane of the way up and ends in the lane of the way down, stays on the road,
// turns through a smooth half circle with its far point where asked, and the turns of an
// out-and-back (repeated or not) are found where they are.
import assert from 'node:assert/strict';

const { UTURN_W, uturnRadius, uturnPath, uturnPathHere, uturnAt, uturnNear } = await import(new URL('../../simbici/web/uturn.js', import.meta.url));
const near = (a, b, eps = 0.05) => assert.ok(Math.abs(a - b) <= eps, `${a} != ${b}`);

// a 3.5 m half-width road: radius 3 (0.5 m from the edges); a narrow one never under 1.2 m
near(uturnRadius(3.5, -1.3), 3);
near(uturnRadius(1.6, -1.3), 1.3);
near(uturnRadius(0.5, 0), 1.2);
near(uturnRadius(9, -1.3), 4);
console.log('radius ok');

for (const [lane, apex] of [[-1.3, 0], [-1.3, 3], [1.3, 2], [0, 0]]) {
  const R = 3, p = uturnPath(lane, R, apex);
  // the ends: in the lane on the way up, the other lane on the way down, W metres back
  near(uturnAt(p, -UTURN_W)[0], -UTURN_W); near(uturnAt(p, -UTURN_W)[1], lane);
  near(uturnAt(p, UTURN_W)[0], -UTURN_W); near(uturnAt(p, UTURN_W)[1], -lane);
  // never past the apex, never off the road (|v| <= R), the far point at the turn's middle
  let maxU = -Infinity, maxV = 0;
  for (let i = 0; i < p.u.length; i++) { maxU = Math.max(maxU, p.u[i]); maxV = Math.max(maxV, Math.abs(p.v[i])); }
  near(maxU, apex, 0.01);
  assert.ok(maxV <= R + 1e-9);
  near(uturnAt(p, 0)[0], apex, 0.1); near(uturnAt(p, 0)[1], 0, 0.1);
  // smooth: no step between neighbouring points, no kink sharper than the circle's
  for (let i = 1; i < p.u.length; i++) assert.ok(Math.hypot(p.u[i] - p.u[i - 1], p.v[i] - p.v[i - 1]) < 0.3);
  for (let i = 2; i < p.u.length; i++) {
    const a1 = Math.atan2(p.v[i - 1] - p.v[i - 2], p.u[i - 1] - p.u[i - 2]), a2 = Math.atan2(p.v[i] - p.v[i - 1], p.u[i] - p.u[i - 1]);
    const turn = Math.abs(Math.atan2(Math.sin(a2 - a1), Math.cos(a2 - a1)));
    assert.ok(turn < 0.25 / R * 1.6 + 0.02, `kink ${turn} at ${i}`);
  }
  // the ride distance spread evenly: the path is only a little longer than 2 W
  assert.ok(p.P > 2 * UTURN_W && p.P < 2 * UTURN_W * 1.2, `${p.P}`);
  // it turns towards the side of the way down
  const mid = uturnAt(p, UTURN_W * 0.2);
  assert.ok(Math.sign(mid[1] || 1) === Math.sign(-lane || 1) || Math.abs(mid[1]) < 1e-6);
}
console.log('path ok');

// the turns of a 1000 m out and back: the top at 1000 (and 3000, repeated), back at the start at 2000
assert.equal(uturnNear(500, 1000), null);
assert.deepEqual(uturnNear(990, 1000), { top: true, off: -10, k: 0 });
assert.deepEqual(uturnNear(1020, 1000), { top: true, off: 20, k: 0 });
assert.deepEqual(uturnNear(1990, 1000), { top: false, off: -10, k: 1 });
assert.deepEqual(uturnNear(2010, 1000), { top: false, off: 10, k: 1 });
assert.deepEqual(uturnNear(3000, 1000), { top: true, off: 0, k: 1 });
assert.equal(uturnNear(10, 1000), null);          // the start of the ride is no turn
// a short out and back (60 m): the window shrinks to half of it
assert.deepEqual(uturnNear(40, 60, 30), { top: true, off: -20, k: 0 });
// turned around at 500 m by hand: only after it, never at the start again
assert.equal(uturnNear(490, 500, 35, true), null);
assert.deepEqual(uturnNear(510, 500, 35, true), { top: true, off: 10, k: 0 });
assert.equal(uturnNear(995, 500, 35, true), null);
console.log('uturn ok');

// ends exactly W back whatever the radius (no jump on leaving the path)
for (const R of [2.7, 3.13, 1.2]) {
  const p = uturnPath(-1.3, R, 0);
  assert.equal(p.u[p.u.length - 1], -UTURN_W); assert.equal(p.v[p.v.length - 1], 1.3);
  near(uturnAt(p, 0)[0], 0, 0.15);
}
// turned around where the rider was: in the lane at the turn, the half circle ahead
{
  const R = 3, p = uturnPath(-1.3, R, R + 7.5, 20, 0);
  near(uturnAt(p, 0)[0], 0, 1e-9); near(uturnAt(p, 0)[1], -1.3, 1e-9);
  near(uturnAt(p, 20)[0], -20); near(uturnAt(p, 20)[1], 1.3);
  let maxU = -Infinity; for (const x of p.u) maxU = Math.max(maxU, x);
  near(maxU, R + 7.5, 0.01);
  for (let i = 1; i < p.u.length; i++) assert.ok(Math.hypot(p.u[i] - p.u[i - 1], p.v[i] - p.v[i - 1]) < 0.3);
}
// a short window: still from the lane to the other lane without a jump
{
  const p = uturnPath(-1.3, 3, 0, 12);
  near(p.v[0], -1.3, 1e-6); near(p.v[p.v.length - 1], 1.3, 1e-6);
  for (let i = 1; i < p.u.length; i++) assert.ok(Math.hypot(p.u[i] - p.u[i - 1], p.v[i] - p.v[i - 1]) < 0.3);
}
// turned around by hand: the half circle begins at once, stays on the road, and the rider
// never runs visibly faster than the ride (the path at most 6 % longer than 150 m)
for (const [lane, half] of [[-1.3, 3.5], [1.3, 3.5], [-1.3, 1.6], [-1.3, 5]]) {
  const p = uturnPathHere(lane, half, 150);
  near(uturnAt(p, 0)[0], 0, 1e-9); near(uturnAt(p, 0)[1], lane, 1e-9);
  near(uturnAt(p, 150)[0], -150, 1e-9); near(uturnAt(p, 150)[1], -lane, 1e-9);
  for (let i = 0; i < p.v.length; i++) assert.ok(Math.abs(p.v[i]) <= Math.max(Math.abs(lane), half - 0.5) + 1e-9);
  for (let i = 1; i < p.u.length; i++) assert.ok(Math.hypot(p.u[i] - p.u[i - 1], p.v[i] - p.v[i - 1]) < 0.3);
  assert.ok(p.P / 150 < 1.06, `${p.P}`);
  // it starts off straight on, in the direction ridden: the heading over ±1 m has no jump
  const a = uturnAt(p, 0), b = uturnAt(p, 0, 0.2), back = uturnAt(p, 0, -0.3), fwd = uturnAt(p, 0, 0.3);
  assert.ok(b[0] - a[0] > 0.19);
  near(back[0], -0.3, 0.01); near(back[1], lane, 0.05);                // behind: on along the lane
  assert.ok(Math.abs(Math.atan2(fwd[1] - back[1], fwd[0] - back[0])) < 0.12);    // under 7° over the world's ±0.3 m heading
  // past the far end: on along the lane of the way down
  const beyond = uturnAt(p, 150, 1); near(beyond[0], -151, 1e-9); near(beyond[1], -lane, 1e-9);
  // a turn with little road ahead keeps to it
  const tight = uturnPathHere(lane, half, 150, 1.0);
  for (const x of tight.u) assert.ok(x <= 1.0 + 1e-9);
}
console.log('paths ok');
