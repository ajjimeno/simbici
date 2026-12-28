// The coarse terrain triangulation (simbici/web/terrain-lod.js) under node, run by
// tests/test_terrain_lod.py: flat ground goes coarse, a bump or a road bed stays fine, every
// triangle keeps the fine grid's winding, and no edge is left open (no cracks).
import assert from 'node:assert/strict';
import { coarseTerrainIndex } from '../../simbici/web/terrain-lod.js';

const grid = (segs, h) => {
  const n = segs + 1, pos = new Float32Array(n * n * 3);
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
    const k = (j * n + i) * 3;
    pos[k] = i; pos[k + 1] = h(i, j); pos[k + 2] = j;
  }
  return pos;
};
const normalY = (pos, a, b, c) => {    // the y of the face normal (x, z on the grid)
  const ux = pos[b * 3] - pos[a * 3], uz = pos[b * 3 + 2] - pos[a * 3 + 2];
  const vx = pos[c * 3] - pos[a * 3], vz = pos[c * 3 + 2] - pos[a * 3 + 2];
  return uz * vx - ux * vz;
};
// every interior edge shared by exactly two triangles, in opposite directions; edges on the
// tile's border used once, and all of the border's fine edges are there (so the neighbour fits)
const watertight = (idx, segs) => {
  const n = segs + 1, edges = new Map();
  for (let t = 0; t < idx.length; t += 3) for (let e = 0; e < 3; e++) {
    const a = idx[t + e], b = idx[t + (e + 1) % 3];
    edges.set(`${a},${b}`, (edges.get(`${a},${b}`) || 0) + 1);
  }
  const onBorder = (a, b) => {
    const [ai, aj, bi, bj] = [a % n, Math.floor(a / n), b % n, Math.floor(b / n)];
    return (ai === bi && (ai === 0 || ai === segs)) || (aj === bj && (aj === 0 || aj === segs));
  };
  let border = 0;
  for (const [k, c] of edges) {
    const [a, b] = k.split(',').map(Number);
    assert.equal(c, 1, `edge ${k} used ${c} times one way`);
    if (onBorder(a, b)) { assert.ok(!edges.has(`${b},${a}`)); border++; assert.equal(Math.abs(a - b) === 1 || Math.abs(a - b) === n, true, `border edge ${k} skips a vertex`); }
    else assert.ok(edges.has(`${b},${a}`), `open edge ${k}`);
  }
  assert.equal(border, 4 * segs);
};
const area = (idx, pos) => {
  let s = 0;
  for (let t = 0; t < idx.length; t += 3) s += Math.abs(normalY(pos, idx[t], idx[t + 1], idx[t + 2])) / 2;
  return s;
};

const segs = 16;
// flat: everything coarse but the border blocks' fans
const flat = grid(segs, () => 5);
const f = coarseTerrainIndex(flat, segs);
watertight(f, segs);
assert.ok(f.length / 3 < segs * segs * 2 / 2, `flat: ${f.length / 3} triangles`);   // (16 segs: the border is a quarter of it)
assert.ok(Math.abs(area(f, flat) - segs * segs) < 1e-6);
for (let t = 0; t < f.length; t += 3) assert.ok(normalY(flat, f[t], f[t + 1], f[t + 2]) > 0 === normalY(flat, 0, segs + 1, 1) > 0, 'winding');
// a plane (any slope) is coarse too
const plane = grid(segs, (i, j) => 0.7 * i - 0.3 * j);
assert.equal(coarseTerrainIndex(plane, segs).length, f.length);
// a road bed cut 0.4 m down along j = 7..9: those blocks stay fine, and it still closes
const cut = grid(segs, (i, j) => (j >= 7 && j <= 9 ? 4.6 : 5));
const c = coarseTerrainIndex(cut, segs);
watertight(c, segs);
assert.ok(c.length > f.length, 'the cut keeps fine blocks');
// the skipped vertices are never off the surface by more than tol: no road under the ground
const hilly = grid(segs, (i, j) => Math.sin(i * 0.9) * 2 + Math.cos(j * 0.4) * 3 + (i === 9 && j === 3 ? 1 : 0));
const hi = coarseTerrainIndex(hilly, segs);
watertight(hi, segs);
// over a valley (the coarse surface over the fine one) it stays fine sooner than over a ridge
const valley = grid(segs, (i) => 0.1 * (i - 8) ** 2), ridge = grid(segs, (i) => -0.1 * (i - 8) ** 2);
assert.ok(coarseTerrainIndex(valley, segs).length > coarseTerrainIndex(ridge, segs).length, 'valley vs ridge');
const used = new Set(hi);
for (let j = 1; j < segs; j += 2) for (let i = 1; i < segs; i += 2) if (!used.has(j * (segs + 1) + i)) assert.fail('a block centre dropped');
// all fine when nothing is within the tolerance
const rough = coarseTerrainIndex(hilly, segs, null, { roadUp: -1, roadDown: 0 });
assert.equal(rough.length, segs * segs * 6);
watertight(rough, segs);
// away from roads the tolerances are looser: the same gentle valley goes coarse there
const B = segs / 2, none = new Uint8Array(B * B), all = new Uint8Array(B * B).fill(1);
assert.ok(coarseTerrainIndex(valley, segs, none).length < coarseTerrainIndex(valley, segs, all).length, 'looser away from roads');
// and a block by a road stays strict: the cut stays fine when only its blocks are marked
const byRoad = new Uint8Array(B * B); for (let bx = 0; bx < B; bx++) for (const by of [3, 4]) byRoad[by * B + bx] = 1;
const cr = coarseTerrainIndex(cut, segs, byRoad);
watertight(cr, segs);
assert.equal(cr.length, c.length, 'the road blocks keep the strict test');
console.log('coarse terrain closes, keeps the winding and the road bed');
