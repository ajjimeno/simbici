// Roads beside the route (OpenStreetMap: osm.side_roads), for world.js to draw on the near
// tiles they cross, standing on that tile's drawn ground. Where one meets the ridden road it
// rises to it over the last 10 m and runs on under it, so the junction is filled. No three.js
// here: plain arrays (tests/js/side-roads.test.mjs runs it under node).

const ASPHALT_M = 4;                     // the asphalt texture's size (world.js)
export const SIDE_LOOKS = ['painted', 'plain', 'gravel', 'path'];
const SIDE_LIFT = [0.1, 0.08, 0.06, 0.04];     // where two cross, the bigger road is on top
const SIDE_STEP = 4;                     // m between the points that follow the ground
export class SideRoads {
  constructor(list, origin) {
    this.roads = []; this.cell = 40; this.grid = new Map();
    for (const r of list || []) {
      const look = Array.isArray(r) ? SIDE_LOOKS.indexOf(r[0]) : -1;
      if (look < 0 || !(r[1] > 0) || !Array.isArray(r[2]) || r[2].length < 2) continue;
      const n = r[2].length, x = new Float64Array(n), z = new Float64Array(n);
      const box = [Infinity, Infinity, -Infinity, -Infinity];
      let ok = true;
      r[2].forEach((p, i) => {
        if (!Array.isArray(p) || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) { ok = false; return; }
        [x[i], z[i]] = origin.toLocal(p[1], p[0]);
        box[0] = Math.min(box[0], x[i]); box[1] = Math.min(box[1], z[i]);
        box[2] = Math.max(box[2], x[i]); box[3] = Math.max(box[3], z[i]);
      });
      if (!ok) continue;
      const k = this.roads.push({ look, half: Math.max(1.1, Math.min(5, r[1] / 2)), n, x, z, box }) - 1;
      for (let i = 0; i < n - 1; i++) {
        const L = Math.hypot(x[i + 1] - x[i], z[i + 1] - z[i]), m = Math.max(1, Math.ceil(L / (this.cell / 2)));
        const seen = new Set();
        for (let s = 0; s <= m; s++) {
          const key = this.key(x[i] + (x[i + 1] - x[i]) * s / m, z[i] + (z[i + 1] - z[i]) * s / m);
          if (seen.has(key)) continue;
          seen.add(key);
          if (!this.grid.has(key)) this.grid.set(key, []);
          this.grid.get(key).push(k, i);
        }
      }
    }
  }
  key(x, z) { return Math.floor(x / this.cell) + ',' + Math.floor(z / this.cell); }
  // metres from (x, z) to the edge of the nearest side road (negative: on it); Infinity past maxD
  // how far (x, z) is from the nearest road's edge (m; negative inside it), or Infinity past
  // maxD; skip: a road's index to leave out (the road asking)
  edgeDist(x, z, maxD, skip = -1) {
    const r = Math.ceil(maxD / this.cell), cx = Math.floor(x / this.cell), cz = Math.floor(z / this.cell);
    let best = Infinity;
    for (let a = -r; a <= r; a++) for (let b = -r; b <= r; b++) {
      const list = this.grid.get((cx + a) + ',' + (cz + b));
      if (!list) continue;
      for (let j = 0; j < list.length; j += 2) {
        if (list[j] === skip) continue;
        const rd = this.roads[list[j]], i = list[j + 1];
        const ax = rd.x[i], az = rd.z[i], dx = rd.x[i + 1] - ax, dz = rd.z[i + 1] - az, L = dx * dx + dz * dz;
        const t = L > 0 ? Math.max(0, Math.min(1, ((x - ax) * dx + (z - az) * dz) / L)) : 0;
        best = Math.min(best, Math.hypot(x - ax - dx * t, z - az - dz * t) - rd.half);
      }
    }
    return best <= maxD ? best : Infinity;
  }
}

// The part of the step p -> q inside the tile's bounds, as [t0, t1] along it, or null. The
// bounds are half-open (x0 <= x < x1): a step along a shared tile edge belongs to one tile.
export function clipStep(px, pz, qx, qz, b) {
  let t0 = 0, t1 = 1;
  const dx = qx - px, dz = qz - pz;
  const sides = [[-dx, px - b.x0, false], [dx, b.x1 - px, true], [-dz, pz - b.z0, false], [dz, b.z1 - pz, true]];
  for (const [p, q, upper] of sides) {
    if (p === 0) { if (q < 0 || (upper && q === 0)) return null; continue; }
    const r = q / p;
    if (p < 0) { if (r > t1) return null; if (r > t0) t0 = r; } else { if (r < t0) return null; if (r < t1) t1 = r; }
  }
  return t1 - t0 > 1e-6 ? [t0, t1] : null;
}

// One look's side roads on a near tile, merged into ribbon arrays ({pos, uv, road, idx}, as
// world.js's ribbon makes them), or null if none cross it. groundY(x, z): the tile's drawn
// ground; geo.nearest: the ridden road (RouteGeo).
// grid: the ground mesh's cells ({x0, z0, cw, ch}; each cell's diagonal from its (i + 1, j)
// corner to its (i, j + 1)), or null: a point is put wherever the road's middle, an edge or a
// quarter crosses a cell's side or diagonal, so the road lies on the ground's flat pieces, not
// under a fold of it between two points (the edge of a cutting, a crest).
export function sideRoadArrays(side, look, b, groundY, geo, step = SIDE_STEP, grid = null) {
  const pos = [], uv = [], road = [], idx = [];
  const emit = (P0, lift, ri) => {
    const P = grid ? drape(P0, grid) : P0;
    const n = P.x.length, base = pos.length / 3, half = P.half;
    for (let i = 0; i < n; i++) {
      // the direction of the whole road here (not of the clipped piece): the next tile's piece
      // ends on the same edge points
      const tx = P.tx[i], tz = P.tz[i], nx = -tz, nz = tx;
      const r = geo.nearest(P.x[i], P.z[i], 24);
      let w = 1;
      if (r && !r.bridge) { w = Math.max(0, Math.min(1, (r.dist - r.half - 0.5) / 9.5)); w = w * w * (3 - 2 * w); }
      // each edge on the ground under it (a road across a slope); near the ridden road, rising
      // to it (it runs on under that road)
      const ys = [1, -1].map((s) => {
        const x = P.x[i] + nx * half * s, z = P.z[i] + nz * half * s;
        const g = groundY(x, z) + lift;
        // (never under the ground: beside a road in a cutting the bank rises before it ends)
        return w < 1 ? Math.max(g, (r.y + 0.06) * (1 - w) + g * w) : g;
      });
      // the road is straight from edge to edge: over a crest between them, both edges go up as
      // much as the middle or a quarter would be under the ground
      let up = 0;
      for (const f of [0.25, 0.5, 0.75]) {
        const s = 1 - 2 * f, g = groundY(P.x[i] + nx * half * s, P.z[i] + nz * half * s) + lift;
        up = Math.max(up, g - (ys[0] + (ys[1] - ys[0]) * f));
      }
      ys.forEach((y, k) => { const s = k ? -1 : 1; pos.push(P.x[i] + nx * half * s, y + up, P.z[i] + nz * half * s); });
      const v = P.d[i] / ASPHALT_M;
      uv.push(half / ASPHALT_M, v, -half / ASPHALT_M, v);
      // its paint (edge lines, centre dashes) fades out over the last 3 m into a junction: on
      // the ridden road and across another road none of its lines go on
      const other = Math.min(r ? r.dist - r.half : Infinity, side.edgeDist ? side.edgeDist(P.x[i], P.z[i], 4, ri) : Infinity);
      const paint = Math.max(0, Math.min(1, other / 3));
      road.push(half, half, P.d[i], paint, -half, half, P.d[i], paint);
      if (i < n - 1) { const k = base + i * 2; idx.push(k, k + 2, k + 1, k + 1, k + 2, k + 3); }
    }
  };
  side.roads.forEach((r, ri) => {
    if (r.look !== look || r.box[2] < b.x0 || r.box[0] > b.x1 || r.box[3] < b.z0 || r.box[1] > b.z1) return;
    // where two roads of a look cross, one is a little higher (no flicker between them)
    const lift = SIDE_LIFT[look] + 0.006 * (ri % 7);
    let run = null, along = 0;
    const flush = () => { if (run && run.x.length >= 2) emit(run, lift, ri); run = null; };
    const add = (x, z, d, tx, tz) => { run.x.push(x); run.z.push(z); run.d.push(d); run.tx.push(tx); run.tz.push(tz); };
    const dir = (i) => {       // unit direction of segment i, or null
      if (i < 0 || i >= r.n - 1) return null;
      const dx = r.x[i + 1] - r.x[i], dz = r.z[i + 1] - r.z[i], L = Math.hypot(dx, dz);
      return L > 0.01 ? [dx / L, dz / L] : null;
    };
    const mean = (a, c) => {   // the direction at a vertex: between its two segments
      if (!a || !c) return a || c;
      const x = a[0] + c[0], z = a[1] + c[1], L = Math.hypot(x, z);
      return L > 1e-6 ? [x / L, z / L] : a;
    };
    for (let i = 0; i < r.n - 1; i++) {
      const u = dir(i);
      if (!u) continue;
      const ax = r.x[i], az = r.z[i], bx = r.x[i + 1], bz = r.z[i + 1], L = Math.hypot(bx - ax, bz - az);
      const k = Math.ceil(L / step), sl = L / k;
      const t0 = mean(dir(i - 1), u), t1 = mean(u, dir(i + 1));
      for (let s = 0; s < k; s++) {
        const px = ax + (bx - ax) * s / k, pz = az + (bz - az) * s / k;
        const qx = ax + (bx - ax) * (s + 1) / k, qz = az + (bz - az) * (s + 1) / k;
        const c = clipStep(px, pz, qx, qz, b);
        if (!c) { flush(); continue; }
        const d0 = along + sl * s;
        // the tangent at a point: the vertex's own at the segment's ends, the segment's between
        const tan = (f) => (s === 0 && f === 0 ? t0 : s === k - 1 && f === 1 ? t1 : u);
        if (!run) {
          run = { x: [], z: [], d: [], tx: [], tz: [], half: r.half };
          const t = tan(c[0]);
          add(px + (qx - px) * c[0], pz + (qz - pz) * c[0], d0 + sl * c[0], t[0], t[1]);
        }
        const t = tan(c[1]);
        add(px + (qx - px) * c[1], pz + (qz - pz) * c[1], d0 + sl * c[1], t[0], t[1]);
        if (c[1] < 1) flush();
      }
      along += L;
    }
    flush();
  });
  return idx.length ? { pos: new Float32Array(pos), uv: new Float32Array(uv), road: new Float32Array(road), idx } : null;
}

// A run of points with more where its middle, an edge or a quarter crosses a line
// of the ground mesh (see sideRoadArrays).
export function drape(P, grid) {
  const { x0, z0, cw, ch } = grid, half = P.half;
  const out = { x: [], z: [], d: [], tx: [], tz: [], half };
  // (the tangent interpolated, not made a unit again: the edges then pass exactly through the
  // crossings found on the straight lines between the two points' edges)
  const push = (i, j, f) => {
    out.x.push(P.x[i] + (P.x[j] - P.x[i]) * f); out.z.push(P.z[i] + (P.z[j] - P.z[i]) * f);
    out.d.push(P.d[i] + (P.d[j] - P.d[i]) * f);
    out.tx.push(P.tx[i] + (P.tx[j] - P.tx[i]) * f); out.tz.push(P.tz[i] + (P.tz[j] - P.tz[i]) * f);
  };
  // the t in (0, 1) where a - b's grid coordinate (u, v or u + v) passes a whole number
  const cross = (a, c, ts) => {
    if (Math.abs(c - a) < 1e-9) return;
    const lo = Math.min(a, c), hi = Math.max(a, c);
    for (let k = Math.floor(lo) + 1; k < hi && ts.length < 512; k++) ts.push((k - a) / (c - a));
  };
  const n = P.x.length;
  for (let i = 0; i < n; i++) {
    push(i, i, 0);
    if (i === n - 1) break;
    const ts = [];
    for (const s of [0, 1, -1, 0.5, -0.5]) {
      const ax = P.x[i] - P.tz[i] * half * s, az = P.z[i] + P.tx[i] * half * s;
      const bx = P.x[i + 1] - P.tz[i + 1] * half * s, bz = P.z[i + 1] + P.tx[i + 1] * half * s;
      const ua = (ax - x0) / cw, va = (az - z0) / ch, ub = (bx - x0) / cw, vb = (bz - z0) / ch;
      cross(ua, ub, ts); cross(va, vb, ts); cross(ua + va, ub + vb, ts);
    }
    ts.sort((p, q) => p - q);
    const len = Math.hypot(P.x[i + 1] - P.x[i], P.z[i + 1] - P.z[i]);
    let last = 0;
    for (const t of ts) {
      if (t <= 0 || t >= 1 || (t - last) * len < 0.05 || (1 - t) * len < 0.05) continue;
      push(i, i + 1, t); last = t;
    }
  }
  return out;
}
