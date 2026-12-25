// Embankments (simbici/web/embankment.js) under node, run by tests/test_osm.py's js runner:
// a bank from the shoulder's edge down to the ground where it falls away, none where it doesn't.
import assert from 'node:assert/strict';

const { embankmentArrays, EMB_OUT, EMB_SLOPE, EMB_MAX } = await import(new URL('../../simbici/web/embankment.js', import.meta.url));

// a straight road north along x = 0, at height 100, 3 m half-width, points 5 m apart
const n = 41, geo = { n, x: new Float64Array(n), z: new Float64Array(n), y: new Float64Array(n).fill(100),
  d: new Float64Array(n), half: new Float32Array(n).fill(3), bridge: new Uint8Array(n), tunnel: new Uint8Array(n) };
for (let i = 0; i < n; i++) { geo.z[i] = i * 5; geo.d[i] = i * 5; }
const b = { x0: -100, x1: 100, z0: -10, z1: 300 };

// west (x < 0) the ground falls away 1:3 from the road's edge; east it's level with the road
const ground = (x) => (x < -3 ? 100 - (-3 - x) / 3 : 100);
const a = embankmentArrays(geo, ground, b);
assert.ok(a, 'a bank on the west');
const xs = [];
for (let i = 0; i < a.pos.length; i += 3) xs.push(a.pos[i]);
assert.ok(xs.every((x) => x < 0), 'only on the west, where the ground falls away');
// the inner edge at the shoulder's edge, at the road's height; the outer down on the ground
const inner = [], outer = [];
for (let i = 0; i < a.pos.length / 3; i += 2) { inner.push(i); outer.push(i + 1); }
for (const k of inner) {
  assert.ok(Math.abs(a.pos[k * 3] + (3 + EMB_OUT)) < 1e-6);
  assert.ok(Math.abs(a.pos[k * 3 + 1] - 100.02) < 1e-4);
}
for (const k of outer) {
  const x = a.pos[k * 3], y = a.pos[k * 3 + 1];
  assert.ok(Math.abs(y - (ground(x) - 0.05)) < 1e-4, `outer edge on the ground: ${x} ${y} ${ground(x)}`);
  // a 45° bank meets a 1:3 slope about half a metre past the shoulder's edge (half-metre steps)
  assert.ok(x <= -(3 + EMB_OUT) - 0.5 && x >= -(3 + EMB_OUT) - 1, `meets the slope: ${x}`);
}
// every triangle faces up
for (let t = 0; t < a.idx.length; t += 3) {
  const [p, q, r] = [a.idx[t], a.idx[t + 1], a.idx[t + 2]].map((k) => [a.pos[k * 3], a.pos[k * 3 + 1], a.pos[k * 3 + 2]]);
  const u = q.map((v, k) => v - p[k]), v = r.map((w, k) => w - p[k]);
  assert.ok(u[2] * v[0] - u[0] * v[2] > 0, 'faces up');
}
// the tile's own uv
assert.ok(Math.abs(a.uv[0] - (a.pos[0] + 100) / 200) < 1e-6);
console.log('bank where the ground falls away ok');

// the same on the east (the other winding still faces up)
{
  const e = embankmentArrays(geo, (x) => (x > 3 ? 100 - (x - 3) : 100), b);
  for (let t = 0; t < e.idx.length; t += 3) {
    const [p, q, r] = [e.idx[t], e.idx[t + 1], e.idx[t + 2]].map((k) => [e.pos[k * 3], e.pos[k * 3 + 1], e.pos[k * 3 + 2]]);
    const u = q.map((v, k) => v - p[k]), v = r.map((w, k) => w - p[k]);
    assert.ok(u[2] * v[0] - u[0] * v[2] > 0, 'faces up (east)');
  }
}
console.log('east ok');

// level ground: none; a cliff: the bank stops EMB_MAX out; a bridge: none
assert.equal(embankmentArrays(geo, () => 100, b), null);
{
  const c = embankmentArrays(geo, (x) => (x < -3.5 ? 40 : 100), b);
  for (let i = 1; i < c.pos.length / 3; i += 2) {
    assert.ok(Math.abs(c.pos[i * 3] + (3 + EMB_OUT + EMB_MAX)) < 1e-6);   // as far out as it goes
    assert.ok(Math.abs(c.pos[i * 3 + 1] - 39.95) < 1e-4);                 // and down to the ground there
  }
  const g2 = { ...geo, bridge: new Uint8Array(n).fill(1) };
  assert.equal(embankmentArrays(g2, ground, b), null);
}
// only the points on the tile
{
  const c = embankmentArrays(geo, ground, { x0: -100, x1: 100, z0: 50, z1: 100 });
  for (let i = 0; i < c.pos.length; i += 3) assert.ok(c.pos[i + 2] >= 45 && c.pos[i + 2] <= 105);
}
// another stretch of road 12 m west, down the cliff (a hairpin's other leg): the bank stops short of it
{
  const near = (x) => (Math.abs(x + 12) < Math.abs(x) ? { dist: Math.abs(x + 12), half: 3 } : { dist: Math.abs(x), half: 3 });
  const c = embankmentArrays(geo, (x) => (x < -3.5 ? 40 : 100), b, 0.02, near);
  for (let i = 1; i < c.pos.length / 3; i += 2) assert.ok(c.pos[i * 3] >= -12 + 3 + EMB_OUT, `short of the other road: ${c.pos[i * 3]}`);
  // right against it: no bank
  assert.equal(embankmentArrays(geo, (x) => (x < -3.5 ? 40 : 100), b, 0.02, (x) => ({ dist: Math.abs(x + 4.4), half: 0 })), null);
}
console.log('level, cliff, bridge, tile ok');
void EMB_SLOPE;
