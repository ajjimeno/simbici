// Embankments: where the ground falls away beside the ridden road (a road built out from a
// mountainside, the outside of a hairpin), a bank of earth from the shoulder's edge down to the
// ground. The terrain mesh can't make one: its triangles (~19 m near the rider) are cleared
// under the road, so beside it they drop straight to the hillside and the road's edge hung over
// the ground (Sa Calobra, Cap de Formentor). No three.js: tests/js/embankment.test.mjs.

export const EMB_OUT = 1.0;     // m past the road's half-width where the bank starts (the shoulder's edge)
export const EMB_SLOPE = 1.0;   // m out for every metre down (45°: steep, as built on a mountainside)
export const EMB_MAX = 8;       // m out at most: where the ground is still further down, the bank's
                                // edge comes down to it there (a steep face: a wall, a rock cut)
export const EMB_MIN = 0.35;    // m the ground must lie under the shoulder for a bank

// geo: the ridden road (x, y, z, d, half, bridge, tunnel, n: RouteGeo); groundY(x, z): the
// drawn ground; b: the tile's bounds {x0, x1, z0, z1} (the points whose road is on the tile);
// surf: the road's drawn height over geo.y at the shoulder. Returns {pos, uv, idx} (uv: the
// tile's own, so the bank takes its picture) or null. roadNear(x, z): the nearest stretch of road
// ({dist, half}: RouteGeo.nearest), so a bank stops short of another (the other leg of a hairpin).
export function embankmentArrays(geo, groundY, b, surf = 0.02, roadNear = null) {
  const pos = [], uv = [], idx = [];
  const w = b.x1 - b.x0, h = b.z1 - b.z0;
  const push = (x, y, z) => { pos.push(x, y, z); uv.push((x - b.x0) / w, 1 - (z - b.z0) / h); return pos.length / 3 - 1; };
  for (const side of [1, -1]) {
    let prev = null;        // the last point's [inner, outer] vertex indices, when it had a bank
    for (let i = 0; i < geo.n; i++) {
      const x = geo.x[i], z = geo.z[i];
      if (x < b.x0 || x >= b.x1 || z < b.z0 || z >= b.z1 || geo.bridge[i] || (geo.tunnel && geo.tunnel[i])) { prev = null; continue; }
      const a = Math.max(0, i - 1), c = Math.min(geo.n - 1, i + 1);
      let dx = geo.x[c] - geo.x[a], dz = geo.z[c] - geo.z[a];
      const L = Math.hypot(dx, dz) || 1; dx /= L; dz /= L;
      const nx = -dz * side, nz = dx * side;
      const e = geo.half[i] + EMB_OUT, top = geo.y[i] + surf;
      const ix = x + nx * e, iz = z + nz * e;
      if (top - groundY(ix, iz) < EMB_MIN) { prev = null; continue; }
      // out down the slope until the bank meets the ground (or EMB_MAX)
      let s = 0;
      for (let k = 1; k <= EMB_MAX * 2; k++) {
        const r = roadNear && roadNear(ix + nx * (k / 2), iz + nz * (k / 2));
        if (r && r.dist < r.half + EMB_OUT) break;      // another stretch of road: stop short of it
        s = k / 2;
        if (top - s / EMB_SLOPE <= groundY(ix + nx * s, iz + nz * s)) break;
      }
      if (s === 0) { prev = null; continue; }
      const ox = ix + nx * s, oz = iz + nz * s;
      const cur = [push(ix, top, iz), push(ox, groundY(ox, oz) - 0.05, oz)];   // (a little into the ground: no seam)
      if (prev) {
        const [p0, p1] = prev, [c0, c1] = cur;
        // facing up and out, whichever side
        if (side > 0) idx.push(p0, p1, c0, c0, p1, c1); else idx.push(p0, c0, p1, c0, c1, p1);
      }
      prev = cur;
    }
  }
  return idx.length ? { pos: new Float32Array(pos), uv: new Float32Array(uv), idx } : null;
}
