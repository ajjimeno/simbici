// web/power.js under node (run by tests/test_power.py): pylons and poles at a line's supports,
// standing on their ground, cross-arms square to the line, the wires sagging between them.
import assert from 'node:assert/strict';

const { powerArrays, pylonHeight } = await import(new URL('../../simbici/web/power.js', import.meta.url));

const toLocal = (la, lo) => [lo, la];               // lat/lon straight through as metres
const flat = () => 10;

assert.equal(powerArrays([], toLocal, flat), null);
assert.equal(powerArrays([{ k: 'tower', p: [[0, 0], [0, 100]] }], toLocal, flat), null);
assert.ok(pylonHeight(400) > pylonHeight(132) && pylonHeight(132) > pylonHeight(33) && pylonHeight(undefined) === 30);

// a 132 kV line east along z = 0: three pylons 300 m apart, ground from the line's "g"
const hv = powerArrays([{ k: 'line', v: 132, p: [[0, 0], [0, 300], [0, 600]], g: [20, 25, 30] }], toLocal, () => NaN);
assert.equal(hv.supports, 3);
const ys = [], xs = [], zs = [];
for (let i = 0; i < hv.pos.length; i += 3) { xs.push(hv.pos[i]); ys.push(hv.pos[i + 1]); zs.push(hv.pos[i + 2]); }
assert.ok(Math.min(...ys) >= 20 - 2.1 && Math.max(...ys) <= 30 + 30 + 0.5, `${Math.min(...ys)} ${Math.max(...ys)}`);
// cross-arms square to the line: the pylon spreads further across (z) than along (x)
const near0 = xs.map((x, i) => [x, zs[i]]).filter(([x]) => Math.abs(x) < 10);
const spanZ = Math.max(...near0.map(([, z]) => Math.abs(z))), spanX = Math.max(...near0.map(([x]) => Math.abs(x)));
assert.ok(spanZ > 6 && spanZ > spanX * 1.5, `${spanZ} ${spanX}`);
// wires: 5 per span, 8 pieces each, 2 spans; they sag (lowest mid-span below the straight line)
assert.equal(hv.wires.length / 6, 5 * 8 * 2);
const w = [];
for (let i = 0; i < hv.wires.length; i += 3) w.push([hv.wires[i], hv.wires[i + 1], hv.wires[i + 2]]);
const mid = w.filter(([x]) => Math.abs(x - 150) < 1);
const ends = w.filter(([x]) => Math.abs(x) < 0.01 || Math.abs(x - 300) < 0.01);
assert.ok(mid.length && ends.length);
assert.ok(Math.min(...mid.map((p) => p[1])) < Math.min(...ends.map((p) => p[1])), 'the wires sag');
for (const [, y, z] of w) assert.ok(Number.isFinite(y) && Math.abs(z) < 8);

// wooden poles: from groundAt; 3 wires; a pole whose ground is unknown is left out, with its spans
const lv = powerArrays([{ k: 'minor', p: [[0, 0], [0, 40], [0, 80]] }], toLocal, (x) => (x > 60 ? NaN : 5));
assert.equal(lv.supports, 2);
assert.equal(lv.wires.length / 6, 3 * 8 * 1);
for (let i = 1; i < lv.pos.length; i += 3) assert.ok(lv.pos[i] >= 4 - 1e-3 && lv.pos[i] <= 5 + 9 + 0.2);

// a mapping gap (a 2 km "span") gets no wires
const gap = powerArrays([{ k: 'line', p: [[0, 0], [0, 2000]] }], toLocal, flat);
assert.equal(gap.supports, 2);
assert.equal(gap.wires.length, 0);
console.log('power ok');

// a steel pylon's wires hang from its insulator strings' foot, 1.8 m under the cross-arms, which
// are braced up to the body; its faces are latticed all the way up
{
  const one = powerArrays([{ k: 'line', v: 132, p: [[0, 0], [0, 300]], g: [0, 0] }], toLocal, () => NaN);
  const H = pylonHeight(132);
  const atX0 = [];
  for (let i = 0; i < one.wires.length; i += 3) if (Math.abs(one.wires[i]) < 1e-6) atX0.push(+one.wires[i + 1].toFixed(2));
  const want = [H * 0.62 - 1.8, H * 0.8 - 1.8, H].map((v) => +v.toFixed(2));
  assert.deepEqual([...new Set(atX0)].sort((a, b) => a - b), want, `wire ends at the first pylon ${[...new Set(atX0)]}`);
  // insulators: their glass colour, under the arms
  let glass = 0;
  for (let i = 0; i < one.col.length; i += 3) if (Math.abs(one.col[i] - 0.32) < 1e-6 && Math.abs(one.col[i + 1] - 0.4) < 1e-6) glass++;
  assert.ok(glass >= 4 * 3 * 8, `insulators: ${glass}`);
  // the lattice: braces meet the legs between the frames too (0.15 H and 0.46 H up), not only at them
  for (const k of [0.15, 0.46]) {
    let n = 0;
    for (let i = 1; i < one.pos.length; i += 3) if (Math.abs(one.pos[i] - H * k) < 0.3) n++;
    assert.ok(n >= 4 * 2 * 4, `lattice at ${k} H: ${n}`);
  }
}
console.log('power lattice ok');
