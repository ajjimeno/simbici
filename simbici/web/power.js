// Overhead power lines (osm.py: power_lines): steel lattice pylons or wooden poles at the line's
// supports, their cross-arms square to the line, and the wires sagging between them. Plain
// triangles with a colour each for the supports (world.js makes one mesh of them) and line
// segments for the wires. No three.js here: tests/js/power.test.mjs runs it under node.

import { Out } from './rides.js';

const STEEL = [0.6, 0.62, 0.64], WOOD = [0.34, 0.26, 0.18], ARM = [0.27, 0.23, 0.19];
const WIRE_SEGS = 8;          // straight pieces a span's sag is drawn with
const MAX_SPAN = 1500;        // m: wider is a mapping gap, not a span

// A steel pylon's height for its voltage (kV; unknown: a common 132 kV line's).
export function pylonHeight(kv) {
  if (!kv) return 30;
  return kv >= 300 ? 45 : kv >= 200 ? 38 : kv >= 100 ? 30 : 22;
}

// The points the wires hang from, across the line (a: [ax, az], unit, square to it): [across m, up m].
function attachments(kind, H) {
  if (kind === 'minor') return [[-0.9, H - 0.6], [0.9, H - 0.6], [0, H]];
  const w = H * 0.22;
  return [[-w, H * 0.62], [w, H * 0.62], [-w * 0.8, H * 0.8], [w * 0.8, H * 0.8], [0, H]];
}

function pylon(o, x, z, g, H, a) {
  const f = [-a[1], a[0]];                            // along the line
  const at = (u, v, y) => [x + a[0] * u + f[0] * v, y, z + a[1] * u + f[1] * v];
  const b = Math.max(2.5, H * 0.12), top = 0.9, yTop = H * 0.88;
  const half = (y) => b + (top - b) * Math.min(1, (y - g) / (yTop - g));
  const corners = [[1, 1], [-1, 1], [-1, -1], [1, -1]];
  for (const [s, t] of corners) o.beam(at(s * b, t * b, g - 2), at(s * top, t * top, g + yTop), 0.35, STEEL);   // the legs
  const levels = [0.3, 0.62, 0.8].map((k) => g + H * k);
  for (const y of levels) {                           // horizontal frames
    const h = half(y);
    for (let i = 0; i < 4; i++) {
      const [s, t] = corners[i], [s2, t2] = corners[(i + 1) % 4];
      o.beam(at(s * h, t * h, y), at(s2 * h, t2 * h, y), 0.18, STEEL);
    }
  }
  const h0 = half(g), h1 = half(levels[0]);
  for (let i = 0; i < 4; i++) {                       // a brace across each face, low down
    const [s, t] = corners[i], [s2, t2] = corners[(i + 1) % 4];
    o.beam(at(s * h0, t * h0, g), at(s2 * h1, t2 * h1, levels[0]), 0.18, STEEL);
  }
  const w = H * 0.22;
  o.beam(at(-w, 0, g + H * 0.62), at(w, 0, g + H * 0.62), 0.4, STEEL);          // the cross-arms
  o.beam(at(-w * 0.8, 0, g + H * 0.8), at(w * 0.8, 0, g + H * 0.8), 0.35, STEEL);
  o.beam(at(0, 0, g + yTop), at(0, 0, g + H), 0.3, STEEL);                     // the earth wire's peak
}

function pole(o, x, z, g, H, a) {
  o.prism(x, z, 0.13, g - 1, g + H, 6, WOOD);
  o.beam([x - a[0] * 1.05, g + H - 0.6, z - a[1] * 1.05], [x + a[0] * 1.05, g + H - 0.6, z + a[1] * 1.05], 0.12, ARM);
}

// list: osm.py's power lines; toLocal(lat, lon) -> [x, z]; groundAt(x, z) -> m (NaN: unknown),
// for a line without its "g". Returns {pos, col, wires, supports} or null: wires a flat
// [x, y, z, x, y, z, ...] list of segment ends.
export function powerArrays(list, toLocal, groundAt) {
  const o = new Out(), wires = [];
  let supports = 0;
  for (const r of list || []) {
    if (!r || (r.k !== 'line' && r.k !== 'minor') || !Array.isArray(r.p)) continue;
    const pts = r.p.map((p, i) => {
      if (!Array.isArray(p) || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) return null;
      const [x, z] = toLocal(p[0], p[1]);
      const g = Array.isArray(r.g) && Number.isFinite(r.g[i]) ? r.g[i] : groundAt(x, z);
      return Number.isFinite(g) ? { x, z, g } : null;
    });
    const H = r.k === 'minor' ? 9 : pylonHeight(r.v);
    const att = attachments(r.k, H);
    // each support's across direction: square to the line's mean heading there
    const across = pts.map((p, i) => {
      if (!p) return null;
      const A = pts[i - 1] || p, B = pts[i + 1] || p;
      let dx = B.x - A.x, dz = B.z - A.z;
      const L = Math.hypot(dx, dz);
      if (L < 1e-6) return [1, 0];
      dx /= L; dz /= L;
      return [-dz, dx];
    });
    pts.forEach((p, i) => {
      if (!p) return;
      (r.k === 'minor' ? pole : pylon)(o, p.x, p.z, p.g, H, across[i]);
      supports++;
    });
    for (let i = 0; i + 1 < pts.length; i++) {
      const p = pts[i], q = pts[i + 1];
      if (!p || !q) continue;
      const span = Math.hypot(q.x - p.x, q.z - p.z);
      if (span < 2 || span > MAX_SPAN) continue;
      const sag = Math.min(12, span * (r.k === 'minor' ? 0.02 : 0.03));
      const a = across[i], b = across[i + 1];
      for (const [u, h] of att) {
        const A = [p.x + a[0] * u, p.g + h, p.z + a[1] * u], B = [q.x + b[0] * u, q.g + h, q.z + b[1] * u];
        let prev = A;
        for (let s = 1; s <= WIRE_SEGS; s++) {
          const t = s / WIRE_SEGS;
          const P = [A[0] + (B[0] - A[0]) * t, A[1] + (B[1] - A[1]) * t - 4 * sag * t * (1 - t), A[2] + (B[2] - A[2]) * t];
          wires.push(...prev, ...P);
          prev = P;
        }
      }
    }
  }
  if (!supports) return null;
  return { pos: new Float32Array(o.pos), col: new Float32Array(o.col), wires: new Float32Array(wires), supports };
}
