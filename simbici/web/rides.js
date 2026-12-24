// Fairground rides (osm.py: rides): a roller coaster's track on white wooden trestles or steel
// columns, spinning rides, swing and drop towers, big wheels, carousels and swinging ships, as
// plain triangles with a colour each (world.js makes one mesh of them, lit from both sides).
// No three.js here: tests/js/rides.test.mjs runs it under node.

const PAINT = [[0.85, 0.12, 0.12], [0.95, 0.75, 0.1], [0.12, 0.35, 0.85], [0.1, 0.62, 0.3],
  [0.55, 0.2, 0.7], [0.95, 0.45, 0.08], [0.1, 0.65, 0.75], [0.92, 0.3, 0.55]];
const WHITE = [0.92, 0.91, 0.87], STEEL = [0.55, 0.56, 0.58], DARK = [0.18, 0.18, 0.2];
const WOOD_RAIL = [0.32, 0.27, 0.22], CANVAS = [0.95, 0.93, 0.88];

function hash(x, z) {
  const s = Math.sin(x * 12.9898 + z * 78.233) * 43758.5453;
  return s - Math.floor(s);
}

export class Out {
  constructor() { this.pos = []; this.col = []; }
  tri(a, b, c, k) {
    this.pos.push(...a, ...b, ...c);
    for (let i = 0; i < 3; i++) this.col.push(k[0], k[1], k[2]);
  }
  quad(a, b, c, d, k) { this.tri(a, b, c, k); this.tri(a, c, d, k); }
  // a square beam of width w from p to q
  beam(p, q, w, k) {
    const d = [q[0] - p[0], q[1] - p[1], q[2] - p[2]], L = Math.hypot(...d);
    if (L < 1e-4) return;
    const f = d.map((v) => v / L);
    const ref = Math.abs(f[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0];
    let u = [f[1] * ref[2] - f[2] * ref[1], f[2] * ref[0] - f[0] * ref[2], f[0] * ref[1] - f[1] * ref[0]];
    const ul = Math.hypot(...u); u = u.map((v) => v / ul * w / 2);
    const v = [f[1] * u[2] - f[2] * u[1], f[2] * u[0] - f[0] * u[2], f[0] * u[1] - f[1] * u[0]];
    const c = [[1, 1], [-1, 1], [-1, -1], [1, -1]].map(([a, b]) => [a * u[0] + b * v[0], a * u[1] + b * v[1], a * u[2] + b * v[2]]);
    for (let i = 0; i < 4; i++) {
      const s = c[i], t = c[(i + 1) % 4];
      this.quad([p[0] + s[0], p[1] + s[1], p[2] + s[2]], [q[0] + s[0], q[1] + s[1], q[2] + s[2]],
        [q[0] + t[0], q[1] + t[1], q[2] + t[2]], [p[0] + t[0], p[1] + t[1], p[2] + t[2]], k);
    }
  }
  // an upright n-sided prism (a cylinder) of radius r from y0 to y1, its top closed
  prism(x, z, r, y0, y1, n, k, top = true) {
    for (let i = 0; i < n; i++) {
      const a = i / n * Math.PI * 2, b = (i + 1) / n * Math.PI * 2;
      const A = [x + Math.cos(a) * r, z + Math.sin(a) * r], B = [x + Math.cos(b) * r, z + Math.sin(b) * r];
      const kk = typeof k === 'function' ? k(i) : k;
      this.quad([A[0], y0, A[1]], [B[0], y0, B[1]], [B[0], y1, B[1]], [A[0], y1, A[1]], kk);
      if (top) this.tri([x, y1, z], [A[0], y1, A[1]], [B[0], y1, B[1]], kk);
    }
  }
  // a cone (a tent roof) from radius r at y0 to a point at y1
  cone(x, z, r, y0, y1, n, k) {
    for (let i = 0; i < n; i++) {
      const a = i / n * Math.PI * 2, b = (i + 1) / n * Math.PI * 2;
      const kk = typeof k === 'function' ? k(i) : k;
      this.tri([x + Math.cos(a) * r, y0, z + Math.sin(a) * r], [x + Math.cos(b) * r, y0, z + Math.sin(b) * r], [x, y1, z], kk);
    }
  }
  box(x, y, z, sx, sy, sz, k) {
    const X = [x - sx / 2, x + sx / 2], Y = [y, y + sy], Z = [z - sz / 2, z + sz / 2];
    const P = (i, j, l) => [X[i], Y[j], Z[l]];
    this.quad(P(0, 0, 0), P(1, 0, 0), P(1, 1, 0), P(0, 1, 0), k);
    this.quad(P(0, 0, 1), P(1, 0, 1), P(1, 1, 1), P(0, 1, 1), k);
    this.quad(P(0, 0, 0), P(0, 0, 1), P(0, 1, 1), P(0, 1, 0), k);
    this.quad(P(1, 0, 0), P(1, 0, 1), P(1, 1, 1), P(1, 1, 0), k);
    this.quad(P(0, 1, 0), P(1, 1, 0), P(1, 1, 1), P(0, 1, 1), k);
  }
}

// [x, z] centre and radius of a ring (its area's), the longest side's direction
function outline(ring) {
  let a = 0, cx = 0, cz = 0;
  const n = ring.length;
  for (let i = 0; i < n; i++) {
    const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % n], c = x0 * z1 - x1 * z0;
    a += c; cx += (x0 + x1) * c; cz += (z0 + z1) * c;
  }
  if (Math.abs(a) < 1e-6) {
    const m = ring.reduce((s, p) => [s[0] + p[0] / n, s[1] + p[1] / n], [0, 0]);
    return { x: m[0], z: m[1], r: 4, dir: 0 };
  }
  let best = 0, dir = 0;
  for (let i = 0; i < n; i++) {
    const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % n], L = Math.hypot(x1 - x0, z1 - z0);
    if (L > best) { best = L; dir = Math.atan2(z1 - z0, x1 - x0); }
  }
  return { x: cx / (3 * a), z: cz / (3 * a), r: Math.sqrt(Math.abs(a) / 2 / Math.PI), dir };
}

// A coaster's track: every way of it (its pieces meet), resampled every 2 m, the height above
// its ground from a smooth field over the park (pieces that meet are at the same height),
// low where the track is covered (a station, a tunnel), on supports to the ground.
function coaster(o, rides, toLocal) {
  const covered = [];
  for (const r of rides) if (r.c) for (const p of r.pts) covered.push(p);
  for (const r of rides) {
    const g = r.g, top = r.h ?? (r.w ? 14 : 22), wood = !!r.w;
    const paint = wood ? WOOD_RAIL : PAINT[Math.floor(hash(r.pts[0][0], r.pts[0][1]) * PAINT.length)];
    const legs = wood ? WHITE : paint.map((c) => c * 0.8 + 0.15);
    const s = [];
    for (let i = 0; i < r.pts.length - 1; i++) {
      const [ax, az] = r.pts[i], [bx, bz] = r.pts[i + 1], L = Math.hypot(bx - ax, bz - az), m = Math.max(1, Math.ceil(L / 2));
      for (let k = i ? 1 : 0; k <= m; k++) s.push([ax + (bx - ax) * k / m, az + (bz - az) * k / m]);
    }
    const ys = s.map(([x, z]) => {
      const f = 0.5 + 0.5 * Math.sin(x * 0.085 + 1.3) * Math.sin(z * 0.07 + 0.4);
      let y = 3.5 + (top - 3.5) * f;
      let dc = Infinity;
      for (const [cx, cz] of covered) dc = Math.min(dc, Math.hypot(x - cx, z - cz));
      if (r.c) y = 1.6;
      else if (dc < 30) { const t = dc / 30, w = t * t * (3 - 2 * t); y = 1.6 + (y - 1.6) * w; }
      return g + y;
    });
    for (let i = 0; i < s.length - 1; i++) {
      const [ax, az] = s[i], [bx, bz] = s[i + 1], dx = bx - ax, dz = bz - az, L = Math.hypot(dx, dz) || 1;
      const nx = -dz / L, nz = dx / L;
      for (const side of [-0.55, 0.55]) {
        o.beam([ax + nx * side, ys[i], az + nz * side], [bx + nx * side, ys[i + 1], bz + nz * side], 0.14, paint);
      }
      o.beam([ax - nx * 0.75, ys[i] - 0.12, az - nz * 0.75], [ax + nx * 0.75, ys[i] - 0.12, az + nz * 0.75], 0.12, wood ? WOOD_RAIL : DARK);
      if (r.c) {                                       // a shed over the covered track
        o.quad([ax + nx * 2, g, az + nz * 2], [bx + nx * 2, g, bz + nz * 2], [bx + nx * 2, g + 4.2, bz + nz * 2], [ax + nx * 2, g + 4.2, az + nz * 2], WHITE);
        o.quad([ax - nx * 2, g, az - nz * 2], [bx - nx * 2, g, bz - nz * 2], [bx - nx * 2, g + 4.2, bz - nz * 2], [ax - nx * 2, g + 4.2, az - nz * 2], WHITE);
        o.quad([ax - nx * 2.3, g + 4.2, az - nz * 2.3], [bx - nx * 2.3, g + 4.2, bz - nz * 2.3], [bx + nx * 2.3, g + 4.2, bz + nz * 2.3], [ax + nx * 2.3, g + 4.2, az + nz * 2.3], [0.45, 0.2, 0.18]);
        continue;
      }
      const every = wood ? 2 : 5;                       // a bent every 4 m (wood) or a column every 10 m
      if (i % every) continue;
      const y = ys[i] - 0.2;
      if (y - g < 1) continue;
      if (!wood) { o.beam([ax, g - 1, az], [ax, y, az], 0.5, legs); continue; }
      const spread = 1.1 + (y - g) * 0.08;
      const L0 = [ax - nx * spread, az - nz * spread], R0 = [ax + nx * spread, az + nz * spread];
      o.beam([L0[0], g - 1, L0[1]], [ax - nx * 0.6, y, az - nz * 0.6], 0.22, legs);
      o.beam([R0[0], g - 1, R0[1]], [ax + nx * 0.6, y, az + nz * 0.6], 0.22, legs);
      for (let h = g + 2.5; h < y - 0.5; h += 2.5) {    // ledgers across, and an X to the next bent
        const f = (h - g) / (y - g), sp = spread + (0.6 - spread) * f;
        o.beam([ax - nx * sp, h, az - nz * sp], [ax + nx * sp, h, az + nz * sp], 0.12, legs);
        if (i + every < s.length && h + 2.5 < ys[i + every]) {
          const [cx, cz] = s[i + every];
          for (const sd of [-1, 1]) o.beam([ax + nx * sp * sd, h, az + nz * sp * sd], [cx + nx * sp * sd, h + 2.5, cz + nz * sp * sd], 0.1, legs);
        }
      }
      o.beam([ax - nx * 0.9, y, az - nz * 0.9], [ax + nx * 0.9, y, az + nz * 0.9], 0.2, legs);
    }
  }
}

function spinner(o, x, z, R, g, h) {
  const k = PAINT[Math.floor(h * PAINT.length)], k2 = PAINT[Math.floor(h * 7.3 * PAINT.length) % PAINT.length];
  o.prism(x, z, R * 0.95, g, g + 0.6, 20, DARK);
  const style = Math.floor(h * 3.999);
  if (style === 0) {                                 // a tilted wheel of cars on an arm
    const hub = [x, g + 3 + R * 0.35, z], tilt = 0.9, n = 14;
    o.beam([x, g + 0.6, z], hub, 0.9, k2);
    const P = (a, r) => [x + Math.cos(a) * r, hub[1] + Math.sin(a) * r * Math.sin(tilt), z + Math.sin(a) * r * Math.cos(tilt) * 0.2];
    for (let i = 0; i < n; i++) {
      const a = i / n * Math.PI * 2, b = (i + 1) / n * Math.PI * 2, r = R * 0.8;
      o.beam(P(a, r), P(b, r), 0.3, k);
      o.beam(hub, P(a, r), 0.12, STEEL);
      const c = P(a, r); o.box(c[0], c[1] - 0.6, c[2], 1.2, 1.2, 1.2, PAINT[i % PAINT.length]);
    }
  } else if (style === 1) {                          // arms reaching out from a hub, a car at each end
    const top = g + 3.5 + R * 0.2;
    o.prism(x, z, 0.6, g + 0.6, top, 8, k2);
    o.cone(x, z, 1.6, top, top + 1.2, 8, k);
    for (let i = 0; i < 8; i++) {
      const a = i / 8 * Math.PI * 2 + h, ex = x + Math.cos(a) * R * 0.8, ez = z + Math.sin(a) * R * 0.8;
      o.beam([x, top, z], [ex, g + 3, ez], 0.3, STEEL);
      o.beam([ex, g + 3, ez], [ex, g + 1.6, ez], 0.12, STEEL);
      o.box(ex, g + 0.9, ez, 1.8, 0.9, 1.6, PAINT[(i + 2) % PAINT.length]);
    }
  } else {                                           // an umbrella over a ring of cars
    const top = g + 4 + R * 0.15;
    o.prism(x, z, 0.5, g + 0.6, top, 8, STEEL);
    o.cone(x, z, R * 0.9, top, top + R * 0.35, 16, (i) => (i % 2 ? k : CANVAS));
    const n = Math.max(6, Math.round(R * 1.4));
    for (let i = 0; i < n; i++) {
      const a = i / n * Math.PI * 2, cx = x + Math.cos(a) * R * 0.7, cz = z + Math.sin(a) * R * 0.7;
      o.box(cx, g + 0.6, cz, 1.4, 1.0, 1.4, PAINT[i % PAINT.length]);
      if (i % 2 === 0) o.beam([cx, g + 1.6, cz], [cx, top, cz], 0.1, STEEL);
    }
  }
}

function swing(o, x, z, R, g, h, hk) {
  const H = h ?? Math.max(12, R * 1.8), k = PAINT[Math.floor(hk * PAINT.length)];
  o.prism(x, z, R * 0.4, g, g + 0.5, 12, DARK);
  o.prism(x, z, 0.8, g, g + H, 10, STEEL, false);
  o.cone(x, z, R * 0.55, g + H, g + H + 2.5, 16, (i) => (i % 2 ? k : CANVAS));
  o.prism(x, z, R * 0.55, g + H - 1.2, g + H, 16, k, false);
  const n = 16, seatY = g + H * 0.45, out = R * 0.85;
  for (let i = 0; i < n; i++) {
    const a = i / n * Math.PI * 2, rx = x + Math.cos(a) * R * 0.5, rz = z + Math.sin(a) * R * 0.5;
    const sx = x + Math.cos(a) * out, sz = z + Math.sin(a) * out;
    o.beam([rx, g + H - 1.2, rz], [sx, seatY + 0.5, sz], 0.05, DARK);
    o.box(sx, seatY, sz, 0.6, 0.5, 0.6, PAINT[i % PAINT.length]);
  }
}

function drop(o, x, z, g, h, hk) {
  const H = h ?? 45, k = PAINT[Math.floor(hk * PAINT.length)];
  o.prism(x, z, 4, g, g + 0.6, 12, DARK);
  for (const [a, b] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) o.beam([x + a, g, z + b], [x + a, g + H, z + b], 0.3, WHITE);
  for (let y = g + 3; y < g + H; y += 3) {
    o.beam([x - 1, y, z - 1], [x + 1, y + 3, z - 1], 0.12, WHITE); o.beam([x + 1, y, z + 1], [x - 1, y + 3, z + 1], 0.12, WHITE);
    o.beam([x - 1, y, z - 1], [x - 1, y + 3, z + 1], 0.12, WHITE); o.beam([x + 1, y, z + 1], [x + 1, y + 3, z - 1], 0.12, WHITE);
  }
  o.prism(x, z, 2.2, g + H, g + H + 2.5, 12, k);
  o.prism(x, z, 3.0, g + H * 0.3, g + H * 0.3 + 1.6, 16, (i) => PAINT[i % PAINT.length]);
}

function wheel(o, x, z, R, g, h, dir) {
  const D = h ? h * 0.92 : Math.max(18, Math.min(60, R * 2)), r = D / 2, hubY = g + r + 2;
  const ax = Math.cos(dir), az = Math.sin(dir);           // the wheel's plane: along the outline's long side
  const P = (a, rr, off = 0) => [x + ax * Math.cos(a) * rr - az * off, hubY + Math.sin(a) * rr, z + az * Math.cos(a) * rr + ax * off];
  const n = 32;
  for (const off of [-0.8, 0.8]) {
    for (let i = 0; i < n; i++) o.beam(P(i / n * Math.PI * 2, r, off), P((i + 1) / n * Math.PI * 2, r, off), 0.35, WHITE);
    for (let i = 0; i < n; i += 2) o.beam(P(0, 0, off), P(i / n * Math.PI * 2, r, off), 0.12, WHITE);
  }
  for (const off of [-2.5, 2.5]) {
    for (const s of [-1, 1]) o.beam([x + ax * s * r * 0.45 - az * off, g, z + az * s * r * 0.45 + ax * off], [x - az * off * 0.4, hubY, z + ax * off * 0.4], 0.6, STEEL);
  }
  const m = Math.max(12, Math.round(D / 2.4));
  for (let i = 0; i < m; i++) {
    const c = P(i / m * Math.PI * 2, r);
    o.box(c[0], c[1] - 2.2, c[2], 1.6, 1.8, 1.6, PAINT[i % PAINT.length]);
  }
}

function carousel(o, x, z, R, g, hk) {
  const k = PAINT[Math.floor(hk * PAINT.length)];
  o.prism(x, z, R, g, g + 0.7, 24, (i) => (i % 2 ? [0.85, 0.7, 0.3] : [0.7, 0.15, 0.15]));
  const top = g + 3.6;
  for (let i = 0; i < 16; i++) {
    const a = i / 16 * Math.PI * 2, px = x + Math.cos(a) * R * 0.85, pz = z + Math.sin(a) * R * 0.85;
    o.beam([px, g + 0.7, pz], [px, top, pz], 0.09, [0.9, 0.8, 0.4]);
    o.box(px, g + 1.3, pz, 0.35, 0.9, 1.2, i % 2 ? WHITE : [0.55, 0.35, 0.2]);   // a horse
  }
  o.prism(x, z, R * 1.02, top, top + 0.8, 24, (i) => (i % 2 ? k : [0.95, 0.85, 0.4]), false);
  o.cone(x, z, R * 1.05, top + 0.8, top + 0.8 + R * 0.5, 24, (i) => (i % 2 ? k : CANVAS));
  o.prism(x, z, 0.15, top + 0.8 + R * 0.5, top + 1.8 + R * 0.5, 6, [0.95, 0.8, 0.2]);
}

function ship(o, x, z, R, g, dir, hk) {
  const k = PAINT[Math.floor(hk * PAINT.length)], ax = Math.cos(dir), az = Math.sin(dir), L = Math.max(10, R * 1.6), H = L * 0.75;
  for (const s of [-1, 1]) for (const e of [-1, 1]) {
    o.beam([x + ax * e * L * 0.35 - az * s * 3, g, z + az * e * L * 0.35 + ax * s * 3], [x - az * s * 1.5, g + H, z + ax * s * 1.5], 0.5, STEEL);
  }
  const y = g + H * 0.3, P = (t, w, yy) => [x + ax * t - az * w, yy, z + az * t + ax * w];
  for (const s of [-1, 1]) {
    o.quad(P(-L / 2, s * 0.6, y + 2.6), P(L / 2, s * 0.6, y + 2.6), P(L * 0.4, s * 1.6, y + 0.8), P(-L * 0.4, s * 1.6, y + 0.8), k);
    o.quad(P(-L * 0.4, s * 1.6, y + 0.8), P(L * 0.4, s * 1.6, y + 0.8), P(L * 0.3, 0, y), P(-L * 0.3, 0, y), [0.45, 0.25, 0.12]);
  }
  for (const s of [-1, 1]) o.beam(P(s * L * 0.2, 0, y + 1.5), [x, g + H, z], 0.2, STEEL);
}

// All the rides as triangles: {pos, col} (flat arrays), from the scenery's list, toLocal(lat,
// lon) -> [x, z] and groundAt(x, z) -> the ground when a ride has none of its own.
export function rideArrays(list, toLocal, groundAt) {
  const o = new Out(), pieces = [];
  for (const r of list || []) {
    if (!r || typeof r.k !== 'string' || !Array.isArray(r.p) || !r.p.length) continue;
    const pts = (Array.isArray(r.p[0]) ? r.p : [r.p]).filter((p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]))
      .map(([la, lo]) => toLocal(la, lo));
    if (!pts.length) continue;
    const ol = pts.length >= 3 ? outline(pts.slice(0, pts.length - 1)) : { x: pts[0][0], z: pts[0][1], r: 0, dir: 0 };
    const g = Number.isFinite(r.g) ? r.g : groundAt(ol.x, ol.z);
    if (!Number.isFinite(g)) continue;
    const hk = hash(ol.x, ol.z), h = Number.isFinite(r.h) ? r.h : null;
    const R = Math.max(3, Math.min(18, ol.r || 5));
    if (r.k === 'coaster') {
      if (pts.length < 2) continue;
      pieces.push({ ...r, pts, g });
    } else if (r.k === 'wheel') wheel(o, ol.x, ol.z, Math.max(R, 10), g, h, ol.dir);
    else if (r.k === 'drop') drop(o, ol.x, ol.z, g, h, hk);
    else if (r.k === 'swing') swing(o, ol.x, ol.z, Math.max(R, 6), g, h, hk);
    else if (r.k === 'carousel') carousel(o, ol.x, ol.z, Math.min(R, 9), g, hk);
    else if (r.k === 'ship') ship(o, ol.x, ol.z, R, g, ol.dir, hk);
    else spinner(o, ol.x, ol.z, R, g, hk);
  }
  // a coaster's pieces: the ones whose ends meet (within 4 m), on one ground
  const group = pieces.map((_, i) => i), find = (i) => (group[i] === i ? i : (group[i] = find(group[i])));
  const ends = (p) => [p.pts[0], p.pts[p.pts.length - 1]];
  for (let i = 0; i < pieces.length; i++) for (let j = i + 1; j < pieces.length; j++) {
    if (ends(pieces[i]).some((a) => ends(pieces[j]).some((b) => Math.hypot(a[0] - b[0], a[1] - b[1]) < 4))) group[find(i)] = find(j);
  }
  const coasters = new Map();
  pieces.forEach((p, i) => { const k = find(i); if (!coasters.has(k)) coasters.set(k, []); coasters.get(k).push(p); });
  for (const rides of coasters.values()) {
    const g = Math.min(...rides.map((r) => r.g)), w = rides.some((r) => r.w);
    coaster(o, rides.map((r) => ({ ...r, g, w: w ? 1 : 0 })), toLocal);
  }
  return o.pos.length ? { pos: new Float32Array(o.pos), col: new Float32Array(o.col) } : null;
}
