// Railway tracks (osm.py: railways): two rails on sleepers on a ballast bed laid on the ground,
// flush with the road where a track crosses it, or on a viaduct's concrete deck on piers (a
// bridge's deck runs straight from one end to the other); masts for the overhead wires where a
// line has them. Plain triangles with a colour each (world.js makes one mesh of them).
// No three.js here: tests/js/railways.test.mjs runs it under node.

import { Out } from './rides.js';

const BALLAST = [0.45, 0.42, 0.38], SLEEPER = [0.36, 0.3, 0.25], RAIL = [0.52, 0.5, 0.48];
const DECK = [0.66, 0.65, 0.62], PIER = [0.6, 0.59, 0.56], MAST = [0.42, 0.44, 0.46];
const GAUGE = { rail: 0.72, light_rail: 0.72, subway: 0.72, narrow_gauge: 0.5 };   // half, m
const TOP = 0.35;             // the ballast's top over the ground (m)
const PIER_EVERY = 30, MAST_EVERY = 50;

// list: osm.py's railways; toLocal(lat, lon) -> [x, z]; groundAt(x, z) -> m (NaN: unknown);
// roadAt(x, z) -> {y, dist, half} | null: the ridden road there (level crossings);
// sleepers: their spacing in m (0: none, a low quality). Returns {pos, col, tracks} or null.
export function railwayArrays(list, toLocal, groundAt, roadAt = () => null, sleepers = 1.6) {
  const o = new Out();
  let tracks = 0;
  for (const r of list || []) {
    if (!r || !(r.k in GAUGE) || !Array.isArray(r.p) || r.p.length < 2) continue;
    const pts = [];
    for (let i = 0; i < r.p.length; i++) {
      const p = r.p[i];
      if (!Array.isArray(p) || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) continue;
      const [x, z] = toLocal(p[0], p[1]);
      const g = Array.isArray(r.g) && Number.isFinite(r.g[i]) ? r.g[i] : groundAt(x, z);
      if (Number.isFinite(g)) pts.push({ x, z, g });
    }
    if (pts.length < 2) continue;
    tracks++;
    const half = GAUGE[r.k], bridge = !!r.b;
    // distances along, and the top of the bed at each point
    const s = [0];
    for (let i = 1; i < pts.length; i++) s.push(s[i - 1] + Math.hypot(pts[i].x - pts[i - 1].x, pts[i].z - pts[i - 1].z));
    const L = s[s.length - 1] || 1;
    const y0 = pts[0].g + TOP, y1 = pts[pts.length - 1].g + TOP;
    const top = pts.map((p, i) => {
      if (bridge) return y0 + (y1 - y0) * s[i] / L;
      const rd = roadAt(p.x, p.z);
      return rd && rd.dist < rd.half + 1.5 ? rd.y + 0.14 : p.g + TOP;
    });
    const level = pts.map((p) => { const rd = !bridge && roadAt(p.x, p.z); return !!(rd && rd.dist < rd.half + 1.5); });
    let nextPier = PIER_EVERY / 2, nextMast = MAST_EVERY / 2, nextSleeper = 0;
    for (let i = 0; i + 1 < pts.length; i++) {
      const a = pts[i], b = pts[i + 1], ya = top[i], yb = top[i + 1];
      const dx = b.x - a.x, dz = b.z - a.z, len = Math.hypot(dx, dz);
      if (len < 1e-3) continue;
      const nx = -dz / len, nz = dx / len;
      const P = (p, y, u) => [p.x + nx * u, y, p.z + nz * u];
      const flat = level[i] || level[i + 1];
      if (bridge) {
        // the deck: a slab 1 m thick, 5.2 m wide, with low parapets
        o.quad(P(a, ya, -2.6), P(b, yb, -2.6), P(b, yb, 2.6), P(a, ya, 2.6), DECK);
        for (const u of [-2.6, 2.6]) {
          o.quad(P(a, ya - 1, u), P(b, yb - 1, u), P(b, yb, u), P(a, ya, u), DECK);
          o.beam(P(a, ya + 0.5, u * 0.98), P(b, yb + 0.5, u * 0.98), 0.25, DECK);
        }
        o.quad(P(a, ya - 1, 2.6), P(b, yb - 1, 2.6), P(b, yb - 1, -2.6), P(a, ya - 1, -2.6), DECK);
        // piers where the deck stands clear of the ground
        while (nextPier <= s[i + 1]) {
          const f = (nextPier - s[i]) / len, x = a.x + dx * f, z = a.z + dz * f, y = ya + (yb - ya) * f;
          const g = a.g + (b.g - a.g) * f;
          if (y - g > 2.5) o.box(x, g - 1, z, 1.6, y - 1 - (g - 1), 1.6, PIER);
          nextPier += PIER_EVERY;
        }
      } else if (!flat) {
        // the ballast bed: its top and sloping sides down into the ground
        o.quad(P(a, ya, -1.6), P(b, yb, -1.6), P(b, yb, 1.6), P(a, ya, 1.6), BALLAST);
        o.quad(P(a, ya - 0.8, -2.6), P(b, yb - 0.8, -2.6), P(b, yb, -1.6), P(a, ya, -1.6), BALLAST);
        o.quad(P(a, ya, 1.6), P(b, yb, 1.6), P(b, yb - 0.8, 2.6), P(a, ya - 0.8, 2.6), BALLAST);
      }
      // sleepers (not across a road)
      if (sleepers > 0 && !flat) {
        while (nextSleeper <= s[i + 1]) {
          const f = (nextSleeper - s[i]) / len, p = { x: a.x + dx * f, z: a.z + dz * f }, y = ya + (yb - ya) * f + 0.06;
          o.beam(P(p, y, -half - 0.55), P(p, y, half + 0.55), 0.24, SLEEPER);
          nextSleeper += sleepers;
        }
      } else nextSleeper = s[i + 1];
      // the rails
      const rh = flat ? 0.02 : 0.2;
      for (const u of [-half, half]) o.beam(P(a, ya + rh, u), P(b, yb + rh, u), flat ? 0.07 : 0.1, RAIL);
      // masts for the overhead wires, on one side, with an arm over the track
      if (r.e) {
        while (nextMast <= s[i + 1]) {
          const f = (nextMast - s[i]) / len, p = { x: a.x + dx * f, z: a.z + dz * f }, y = ya + (yb - ya) * f;
          if (!flat) {
            o.beam(P(p, y - 1, 2.8), P(p, y + 6.6, 2.8), 0.22, MAST);
            o.beam(P(p, y + 6.3, 2.8), P(p, y + 6.3, -0.6), 0.12, MAST);
          }
          nextMast += MAST_EVERY;
        }
      }
    }
  }
  if (!tracks || !o.pos.length) return null;
  return { pos: new Float32Array(o.pos), col: new Float32Array(o.col), tracks };
}
