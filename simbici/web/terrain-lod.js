// A coarser triangulation of a near terrain tile, for the tiles two rings or more from the rider
// (world.js tileDetail). Same vertices; only the index changes, so nothing standing on the ground
// moves and the tile needn't be rebuilt.
//
// The grid's cells go in 2×2 blocks. A block whose skipped vertices (its centre and the middles of
// its sides) lie within the tolerances of the two-triangle surface is drawn with 2 triangles
// instead of 8. By a road (strict[block]) the coarse surface may be 5 cm over the fine one and
// 25 cm under it: the ground under a road is as little as 2 cm under it, and must not come
// through. Elsewhere 40 cm over and 60 cm under: under a pixel at the 1.8 km these tiles start at;
// the others (a road bed, a cutting, a cliff, a sharp ridge) keep the fine ones. A coarse block
// next to a fine block or on the tile's edge keeps the middle of that side and is drawn as a fan
// from its centre, so no crack opens between neighbours, whatever their detail.

export const COARSE_TOL = { up: 0.4, down: 0.6, roadUp: 0.05, roadDown: 0.25 };

// pos: the tile's positions (x, y, z; grid vertex (i, j) at j * (segs + 1) + i, then the skirts);
// segs even; strict: per block (by * segs / 2 + bx), 1 where a road crosses or passes near it
// (null: everywhere). Returns the grid's triangles (no skirts), in the winding of the fine grid.
export function coarseTerrainIndex(pos, segs, strict = null, tol = COARSE_TOL) {
  const n = segs + 1, B = segs / 2;
  const y = (i, j) => pos[(j * n + i) * 3 + 1];
  const coarse = new Uint8Array(B * B);
  for (let by = 0; by < B; by++) for (let bx = 0; bx < B; bx++) {
    const i = 2 * bx, j = 2 * by;
    const A = y(i, j), Bv = y(i + 2, j), C = y(i, j + 2), D = y(i + 2, j + 2);
    // how far the coarse surface is over (> 0) or under each skipped vertex
    const d = [(Bv + C) / 2 - y(i + 1, j + 1),           // the centre, on the diagonal
      (A + C) / 2 - y(i, j + 1), (Bv + D) / 2 - y(i + 2, j + 1), (A + Bv) / 2 - y(i + 1, j), (C + D) / 2 - y(i + 1, j + 2)];
    const road = !strict || strict[by * B + bx];
    coarse[by * B + bx] = Math.max(...d) <= (road ? tol.roadUp : tol.up) && Math.min(...d) > -(road ? tol.roadDown : tol.down) ? 1 : 0;
  }
  const out = [];
  const v = (i, j) => j * n + i;
  for (let by = 0; by < B; by++) for (let bx = 0; bx < B; bx++) {
    const i = 2 * bx, j = 2 * by;
    if (!coarse[by * B + bx]) {
      for (let dj = 0; dj < 2; dj++) for (let di = 0; di < 2; di++) {
        const a = v(i + di, j + dj), b = a + 1, c = a + n, d = c + 1;
        out.push(a, c, b, b, c, d);
      }
      continue;
    }
    const fine = (x, z) => x < 0 || z < 0 || x >= B || z >= B || !coarse[z * B + x];
    const left = fine(bx - 1, by), right = fine(bx + 1, by), top = fine(bx, by - 1), bottom = fine(bx, by + 1);
    if (!left && !right && !top && !bottom) {
      const a = v(i, j), b = v(i + 2, j), c = v(i, j + 2), d = v(i + 2, j + 2);
      out.push(a, c, b, b, c, d);
      continue;
    }
    // round the block, keeping the middles of the sides that need them; a fan from the centre
    const ring = [v(i, j)];
    if (left) ring.push(v(i, j + 1));
    ring.push(v(i, j + 2));
    if (bottom) ring.push(v(i + 1, j + 2));
    ring.push(v(i + 2, j + 2));
    if (right) ring.push(v(i + 2, j + 1));
    ring.push(v(i + 2, j));
    if (top) ring.push(v(i + 1, j));
    const m = v(i + 1, j + 1);
    for (let k = 0; k < ring.length; k++) out.push(m, ring[k], ring[(k + 1) % ring.length]);
  }
  return out;
}
