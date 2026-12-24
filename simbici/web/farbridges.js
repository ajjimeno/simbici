// The long bridges within 25 km (skyline.py: bridges, cables), seen across the water like the
// skyline's towers: each carriageway's deck as a slab with girder sides at the height
// skyline.py worked out, on piers where it doesn't hang free, and a suspension bridge's main
// cables with their hangers as thin lines. Plain triangles and line segments with a colour
// each (world.js makes one mesh and one set of lines of them).
// No three.js here: tests/js/farbridges.test.mjs runs it under node.

import { Out } from './rides.js';

const CONCRETE = [0.64, 0.63, 0.6], CABLE = [0.36, 0.37, 0.39];
const GIRDER = 3.0;           // m: the deck's depth
const PIER_EVERY = 60, PIER_W = 3.0;
const ROUTE_GAP = 14;         // m: a deck this near the route is the route's own (osm.py draws it)

// '#rrggbb' -> [r, g, b] 0..1, or the fallback
export function rgb(hex, fallback = CONCRETE) {
  if (typeof hex !== 'string' || !/^#[0-9a-fA-F]{6}$/.test(hex)) return fallback;
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
}

// bridges: [[width, colour, [[lat, lon, deck, ground|null], ...]], ...]; cables: [[colour, [[lat,
// lon, height, deck|null], ...]], ...]; toLocal(lat, lon) -> [x, z]; nearRoute(x, z) -> true where
// the route is within ROUTE_GAP. Returns {pos, col, lines, lineCol, decks} or null.
export function farBridgeArrays(bridges, cables, toLocal, nearRoute = () => false) {
  const o = new Out(), lines = [], lineCol = [];
  let decks = 0;
  for (const b of Array.isArray(bridges) ? bridges : []) {
    if (!Array.isArray(b) || !(b[0] > 0) || !Array.isArray(b[2])) continue;
    const half = b[0] / 2, top = rgb(b[1]), side = top.map((c) => c * 0.78), under = top.map((c) => c * 0.6);
    const pts = [];
    for (const p of b[2]) {
      if (!Array.isArray(p) || !Number.isFinite(p[0]) || !Number.isFinite(p[1]) || !Number.isFinite(p[2])) continue;
      const [x, z] = toLocal(p[0], p[1]);
      pts.push({ x, z, y: p[2], g: Number.isFinite(p[3]) ? p[3] : null });
    }
    if (pts.length < 2) continue;
    let drawn = false, run = 0;
    for (let i = 0; i + 1 < pts.length; i++) {
      const a = pts[i], c = pts[i + 1];
      const dx = c.x - a.x, dz = c.z - a.z, L = Math.hypot(dx, dz);
      if (L < 0.01) continue;
      if (nearRoute((a.x + c.x) / 2, (a.z + c.z) / 2)) { run = 0; continue; }
      const nx = -dz / L * half, nz = dx / L * half;
      const al = [a.x + nx, a.y, a.z + nz], ar = [a.x - nx, a.y, a.z - nz];
      const cl = [c.x + nx, c.y, c.z + nz], cr = [c.x - nx, c.y, c.z - nz];
      const down = (q) => [q[0], q[1] - GIRDER, q[2]];
      o.quad(al, cl, cr, ar, top);
      o.quad(al, down(al), down(cl), cl, side);
      o.quad(ar, cr, down(cr), down(ar), side);
      o.quad(down(al), down(ar), down(cr), down(cl), under);
      drawn = true;
      // piers every PIER_EVERY m where the deck stands on the ground below (not hanging free)
      for (let s = PIER_EVERY - (run % PIER_EVERY); s < L; s += PIER_EVERY) {
        const u = s / L, g = a.g !== null && c.g !== null ? a.g + (c.g - a.g) * u : null;
        const y = a.y + (c.y - a.y) * u;
        if (g === null || y - GIRDER - g < 4) continue;
        const x = a.x + dx * u, z = a.z + dz * u;
        o.beam([x, g - 1, z], [x, y - GIRDER, z], Math.min(PIER_W, b[0] * 0.5), under);
      }
      run += L;
    }
    if (drawn) decks++;
  }
  for (const cb of Array.isArray(cables) ? cables : []) {
    if (!Array.isArray(cb) || !Array.isArray(cb[1])) continue;
    const k = rgb(cb[0], CABLE);
    let prev = null;
    for (const p of cb[1]) {
      if (!Array.isArray(p) || !Number.isFinite(p[0]) || !Number.isFinite(p[1]) || !Number.isFinite(p[2])) { prev = null; continue; }
      const [x, z] = toLocal(p[0], p[1]);
      const q = [x, p[2], z];
      if (prev) { lines.push(...prev, ...q); lineCol.push(...k, ...k); }
      if (Number.isFinite(p[3]) && p[2] - p[3] > 1) {          // a hanger down to the deck
        lines.push(x, p[2], z, x, p[3], z); lineCol.push(...k, ...k);
      }
      prev = q;
    }
  }
  if (!decks && !lines.length) return null;
  return { pos: new Float32Array(o.pos), col: new Float32Array(o.col), lines: new Float32Array(lines), lineCol: new Float32Array(lineCol), decks };
}
