// Buildings from OpenStreetMap footprints (osm.py): walls, roofs and facades as plain arrays,
// with no Three.js, so the geometry can be tested under node (tests/js/buildings.test.mjs).
//
// Roofs follow the mapped roof:shape (flat, gabled, hipped, half-hipped, pyramidal, skillion,
// gambrel, mansard, round, dome, onion), roof:height, roof:orientation and roof:direction;
// unmapped ones are guessed from the kind of building, its size and footprint, and the region.
// Every roof except domes is a height field over the footprint: the lowest of a few planes
// (two for a gable, four for a hip, one per side for a pyramid...). Each plane's face is the
// footprint clipped to where that plane is the lowest, so the roof covers the real footprint
// exactly and the walls rise to meet it, whatever the footprint's shape.
//
// Facades are textured from one atlas (drawAtlas): a cell per wall material with a window,
// the same without (gable ends, barns), one with a door, and the roof materials. UVs count
// window bays across and storeys up, so the windows line up with the building's levels.

export const WALLS = ['plaster', 'brick', 'stone', 'wood', 'concrete', 'glass', 'metal', 'barn'];
export const ROOFS = ['tiles', 'slate', 'metal', 'shingle', 'flat', 'thatch', 'glass', 'copper'];
export const ATLAS = { cols: 8, rows: 5, cell: 256 };
export const cell = {
  window: (m) => WALLS.indexOf(m),
  plain: (m) => 8 + WALLS.indexOf(m),
  door: (m) => 16 + WALLS.indexOf(m),
  roof: (r) => 24 + ROOFS.indexOf(r),
  shopWindow: 32,
  shopDoor: 33,
};
// a shop's sign band and a café's awning: plain colours (no atlas cell)
const SIGN_COLOURS = ['#1f3d2b', '#1d2b4a', '#5a1a22', '#202020', '#1f4e52', '#7a5a14', '#3b2a4f'];
const AWNING_COLOURS = ['#9c1f24', '#1f5a32', '#1d3a6a', '#6a1f3a', '#2a2a2a', '#b0601a'];
const ROOF_CELL_M = 2.5;            // metres of roof per atlas cell

const HOUSES = new Set(['house', 'detached', 'semidetached_house', 'terrace', 'residential', 'bungalow', 'farm',
  'yes', 'hut', 'cabin', 'villa', 'farmhouse', 'static_caravan', 'dormitory']);
const FARM = new Set(['barn', 'farm_auxiliary', 'stable', 'shed', 'cowshed', 'sty', 'hut']);
const CHURCHES = new Set(['church', 'cathedral', 'chapel']);
const TOWERS = new Set(['bell_tower', 'tower', 'campanile']);
const NO_WINDOWS = new Set(['barn', 'farm_auxiliary', 'stable', 'shed', 'cowshed', 'sty', 'garage', 'garages',
  'carport', 'roof', 'service', 'greenhouse', 'industrial', 'warehouse', 'hangar', 'manufacture', 'storage_tank',
  'transformer_tower', 'silo', 'parking', 'toilets']);
const OFFICES = new Set(['office', 'commercial', 'retail', 'supermarket', 'hotel', 'hospital', 'university', 'college']);
const INDUSTRY = new Set(['industrial', 'warehouse', 'hangar', 'manufacture', 'service', 'storage_tank']);

export function hashStr(s) { let h = 7; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; }
const pick = (arr, h) => arr[h % arr.length];

// ------------------------------------------------------------- regions --
export function regionOf(lat, lon) {
  if (lat > 34 && lat < 45 && lon > -10 && lon < 30) return 'med';
  if (lat > -45 && lat < -10 && lon > 112 && lon < 155) return 'au';
  if (lat > 24 && lat < 60 && lon > -130 && lon < -60) return 'na';
  return 'other';
}

// Wall colours of plastered houses by region (whitewash around the Mediterranean, brick and
// render in Australia, timber elsewhere), and roof colours: what the earlier flat-colour
// buildings used, and what a texture is tinted with.
const PLASTER = {
  med: ['#efe9dd', '#e8dcc4', '#f4f1ea', '#dccbaa', '#e6d3b3', '#f1e4cf'],
  au: ['#c9b79c', '#d8d2c4', '#b4a48c', '#e3ddd0', '#cfc6b4'],
  na: ['#e3ddd0', '#d7cfc1', '#c4b8a5', '#efeae0', '#b8b1a4'],
  other: ['#d7cfc1', '#e0dbd0', '#c4b8a5', '#ece6da', '#cfc5b3'],
};
const WALL_COLOURS = {
  brick: ['#a0553b', '#8f4a35', '#b56a4c', '#9a5b45', '#a8644a', '#7f4a3a'],
  stone: ['#b8ad98', '#a49a88', '#c9bfa8', '#958a7a', '#bdb29c'],
  wood: ['#8a6a4a', '#a7865f', '#e6e0d4', '#7f8f96', '#c9c3b5', '#d9d2bf'],
  concrete: ['#b5b2ab', '#c8c5bd', '#a19e98', '#bdb7aa'],
  glass: ['#8ea2b3', '#7d93a6', '#97a9b5'],
  metal: ['#a9aeb1', '#c4c7c4', '#8d989c', '#a5ad9f', '#d0ccc0'],
  barn: ['#8a3b2c', '#7a5a3e', '#9a9488', '#6b4c35', '#a39c8c'],
};
const ROOF_COLOURS = {
  tiles: ['#a9553a', '#b8643f', '#9a4a32', '#b06a4a', '#a35b40'],
  slate: ['#4a4f57', '#3d4248', '#565b61', '#43474d'],
  metal: ['#7a8186', '#5b6770', '#8d3b2c', '#4f5d55', '#9a9e9e'],
  'metal-au': ['#5b6770', '#3b4a52', '#7a8b80', '#8d3b2c', '#c2c5c4', '#4f5d55'],
  shingle: ['#4a4a4a', '#5c4a3d', '#3d4248', '#6b6b6b', '#704c3b'],
  flat: ['#8e8b85', '#a29f98', '#7c7a76', '#b3afa6'],
  thatch: ['#a68a5a', '#947a4f'],
  glass: ['#c5d3d8', '#b8c8cc'],
  copper: ['#6f9f8a', '#5f8f7f', '#7a8a8a'],
};
export function safeColour(c) { return typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c) ? c : null; }

// ------------------------------------------------------------ footprints --
// Area (x east, z south: positive = counter-clockwise in x/z), centroid, convexity, and the
// smallest rectangle around it (its long axis u, half-length L, half-width W).
export function analyse(ring) {
  const n = ring.length;
  let a = 0, cx = 0, cz = 0;
  for (let i = 0; i < n; i++) {
    const [x1, z1] = ring[i], [x2, z2] = ring[(i + 1) % n], k = x1 * z2 - x2 * z1;
    a += k; cx += (x1 + x2) * k; cz += (z1 + z2) * k;
  }
  a /= 2;
  if (Math.abs(a) < 1e-9) return null;
  cx /= 6 * a; cz /= 6 * a;
  const hull = convexHull(ring);
  let best = null;
  for (let i = 0; i < hull.length; i++) {
    const [x1, z1] = hull[i], [x2, z2] = hull[(i + 1) % hull.length];
    const L0 = Math.hypot(x2 - x1, z2 - z1);
    if (L0 < 1e-6) continue;
    const ux = (x2 - x1) / L0, uz = (z2 - z1) / L0;
    let s0 = Infinity, s1 = -Infinity, t0 = Infinity, t1 = -Infinity;
    for (const [x, z] of hull) {
      const s = x * ux + z * uz, t = -x * uz + z * ux;
      if (s < s0) s0 = s; if (s > s1) s1 = s; if (t < t0) t0 = t; if (t > t1) t1 = t;
    }
    const area = (s1 - s0) * (t1 - t0);
    if (!best || area < best.area - 1e-9) best = { area, ux, uz, s0, s1, t0, t1 };
  }
  let { ux, uz, s0, s1, t0, t1 } = best;
  if (s1 - s0 < t1 - t0) {          // u along the long side
    [ux, uz] = [-uz, ux];
    [s0, s1, t0, t1] = [t0, t1, -s1, -s0];
  }
  const sm = (s0 + s1) / 2, tm = (t0 + t1) / 2;
  const obb = { cx: sm * ux - tm * uz, cz: sm * uz + tm * ux, ux, uz, L: (s1 - s0) / 2, W: (t1 - t0) / 2 };
  const area = Math.abs(a);
  return { area, ccw: a > 0, cx, cz, n, convex: hull.length === n && isConvex(ring), obb,
    rect: area / Math.max(1e-9, 4 * obb.L * obb.W) };
}

function isConvex(ring) {
  let sign = 0;
  for (let i = 0; i < ring.length; i++) {
    const [ax, az] = ring[i], [bx, bz] = ring[(i + 1) % ring.length], [cx, cz] = ring[(i + 2) % ring.length];
    const c = (bx - ax) * (cz - bz) - (bz - az) * (cx - bx);
    if (Math.abs(c) < 1e-9) continue;
    if (sign && Math.sign(c) !== sign) return false;
    sign = Math.sign(c);
  }
  return true;
}

export function convexHull(pts) {
  const p = pts.map(q => [q[0], q[1]]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (p.length < 3) return p;
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo = [], hi = [];
  for (const q of p) { while (lo.length >= 2 && cross(lo[lo.length - 2], lo[lo.length - 1], q) <= 1e-12) lo.pop(); lo.push(q); }
  for (let i = p.length - 1; i >= 0; i--) { const q = p[i]; while (hi.length >= 2 && cross(hi[hi.length - 2], hi[hi.length - 1], q) <= 1e-12) hi.pop(); hi.push(q); }
  lo.pop(); hi.pop();
  return lo.concat(hi);
}

// Counter-clockwise (positive area in x/z), without repeated or collinear points.
export function cleanRing(ring) {
  let r = [];
  for (const p of ring) { const q = r[r.length - 1]; if (!q || Math.hypot(p[0] - q[0], p[1] - q[1]) > 0.05) r.push(p); }
  while (r.length > 1 && Math.hypot(r[0][0] - r[r.length - 1][0], r[0][1] - r[r.length - 1][1]) <= 0.05) r.pop();
  let changed = true;
  while (changed && r.length > 3) {
    changed = false;
    for (let i = 0; i < r.length && r.length > 3; i++) {
      const a = r[(i + r.length - 1) % r.length], b = r[i], c = r[(i + 1) % r.length];
      const cr = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]);
      if (Math.abs(cr) < 0.02 * Math.hypot(c[0] - a[0], c[1] - a[1])) { r.splice(i, 1); changed = true; i--; }
    }
  }
  let a = 0;
  for (let i = 0; i < r.length; i++) { const [x1, z1] = r[i], [x2, z2] = r[(i + 1) % r.length]; a += x1 * z2 - x2 * z1; }
  if (a < 0) r = r.slice().reverse();
  return r;
}

// ------------------------------------------------------------ triangulate --
// Ear clipping: enough for footprints and roof faces. world.js passes Three.js's earcut instead.
export function earClip(poly) {
  const n = poly.length;
  if (n < 3) return [];
  let area = 0;
  for (let i = 0; i < n; i++) { const [x1, z1] = poly[i], [x2, z2] = poly[(i + 1) % n]; area += x1 * z2 - x2 * z1; }
  const idx = [...Array(n).keys()];
  if (area < 0) idx.reverse();
  const out = [];
  const cross = (a, b, c) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  const inside = (p, a, b, c) => cross(a, b, p) > 1e-12 && cross(b, c, p) > 1e-12 && cross(c, a, p) > 1e-12;
  let guard = 0;
  while (idx.length > 3 && guard++ < 4 * n * n) {
    let cut = false;
    for (let i = 0; i < idx.length; i++) {
      const i0 = idx[(i + idx.length - 1) % idx.length], i1 = idx[i], i2 = idx[(i + 1) % idx.length];
      const a = poly[i0], b = poly[i1], c = poly[i2];
      if (cross(a, b, c) <= 1e-12) continue;
      let ok = true;
      for (const j of idx) if (j !== i0 && j !== i1 && j !== i2 && inside(poly[j], a, b, c)) { ok = false; break; }
      if (!ok) continue;
      out.push([i0, i1, i2]); idx.splice(i, 1); cut = true; break;
    }
    if (!cut) {                      // degenerate leftovers: drop a flat vertex and go on
      const i = idx.findIndex((_, k) => Math.abs(cross(poly[idx[(k + idx.length - 1) % idx.length]], poly[idx[k]], poly[idx[(k + 1) % idx.length]])) <= 1e-9);
      if (i < 0) break;
      idx.splice(i, 1);
    }
  }
  if (idx.length === 3 && cross(poly[idx[0]], poly[idx[1]], poly[idx[2]]) > 1e-12) out.push([idx[0], idx[1], idx[2]]);
  return out;
}
let triangulate = earClip;
export function setTriangulator(fn) { triangulate = fn || earClip; }

function convexPoly(poly) { return isConvex(poly); }
function triangles(poly) {
  if (poly.length === 3) return [[0, 1, 2]];
  if (convexPoly(poly)) { const t = []; for (let i = 1; i < poly.length - 1; i++) t.push([0, i, i + 1]); return t; }
  return triangulate(poly);
}

// ------------------------------------------------------------ roof planes --
// A plane: height above the eaves = a*x + b*z + c.
const plane = (c0, k, dx, dz, ox, oz) => ({ a: k * dx, b: k * dz, c: c0 - k * (ox * dx + oz * dz) });
const at = (p, x, z) => p.a * x + p.b * z + p.c;

// Keep the part of poly where f(x, z) = a*x + b*z + c <= 0.
function clip(poly, a, b, c) {
  const out = [];
  for (let i = 0; i < poly.length; i++) {
    const P = poly[i], Q = poly[(i + 1) % poly.length];
    const fp = a * P[0] + b * P[1] + c, fq = a * Q[0] + b * Q[1] + c;
    if (fp <= 1e-9) out.push(P);
    if ((fp < -1e-9 && fq > 1e-9) || (fp > 1e-9 && fq < -1e-9)) {
      const t = fp / (fp - fq);
      out.push([P[0] + (Q[0] - P[0]) * t, P[1] + (Q[1] - P[1]) * t]);
    }
  }
  return out;
}

function polyArea(poly) {
  let a = 0;
  for (let i = 0; i < poly.length; i++) { const [x1, z1] = poly[i], [x2, z2] = poly[(i + 1) % poly.length]; a += x1 * z2 - x2 * z1; }
  return a / 2;
}

// The roof's shape (mapped or guessed) and height, and its planes over the footprint.
// region: regionOf(); h: a number in [0, 1) for the random choices.
export const PITCH = { med: 22, au: 22, na: 28, other: 35 };

export function roofPlan(b, info, region = 'other', h = 0.5) {
  const k = b.k || 'yes';
  let shape = b.r || null, rh = b.rh;
  const { obb } = info;
  if (!shape) shape = guessShape(b, info, region, h);
  if (shape === 'flat' || rh === 0) return { shape: 'flat', rh: 0 };
  // footprints a shape can't sit on: domes and pyramids need a compact one, the rest a
  // rectangle-like one (or any convex one for hips); otherwise flat
  if ((shape === 'dome' || shape === 'onion') && (obb.L > 1.8 * obb.W || info.rect < 0.6)) shape = 'flat';
  if (['gabled', 'half-hipped', 'gambrel', 'round', 'skillion', 'mansard'].includes(shape) && info.rect < 0.55) shape = 'flat';
  if ((shape === 'hipped' || shape === 'pyramidal') && !info.convex && info.rect < 0.55) shape = 'flat';
  if (shape === 'flat') return { shape, rh: 0 };
  // the ridge runs along the long side unless mapped across it
  let ux = obb.ux, uz = obb.uz, Lr = obb.L, Wp = obb.W;
  if (b.ro === 'across') { [ux, uz] = [-obb.uz, obb.ux]; [Lr, Wp] = [obb.W, obb.L]; }
  const px = -uz, pz = ux;                         // across the ridge
  let pitch = PITCH[region] || 30;
  if (CHURCHES.has(k)) pitch = 42;
  else if (INDUSTRY.has(k) || OFFICES.has(k)) pitch = 12;
  else if (k === 'greenhouse') pitch = 26;
  else if (FARM.has(k)) pitch = 28;
  const tan = Math.tan(pitch * Math.PI / 180);
  const capH = CHURCHES.has(k) ? 16 : Math.max(1.5, Math.min(9, 0.9 * (b.h || 6) + 1.5));
  if (rh == null) {
    if (shape === 'dome') rh = Math.min(obb.L, obb.W);
    else if (shape === 'onion') rh = 2.2 * Math.min(obb.L, obb.W);
    else if (shape === 'skillion') rh = Math.min(capH, Math.tan(12 * Math.PI / 180) * 2 * Wp);
    else if (shape === 'pyramidal') rh = Math.min(capH * (TOWERS.has(k) ? 2 : 1), tan * Math.min(obb.L, obb.W) * (TOWERS.has(k) ? 2.2 : 1));
    else rh = Math.min(capH, tan * Wp);
  }
  rh = Math.max(0.3, rh);
  const { cx, cz } = obb, planes = [];
  const side = (c0, k2) => { planes.push(plane(c0, -k2, px, pz, cx, cz), plane(c0, k2, px, pz, cx, cz)); };
  const ends = (c0, k2) => { planes.push(plane(c0, -k2, ux, uz, cx, cz), plane(c0, k2, ux, uz, cx, cz)); };
  let cap = null;
  switch (shape) {
    case 'gabled': side(rh, rh / Wp); break;
    case 'hipped':
      if (info.convex && info.rect < 0.85 && info.n <= 16) edgePlanes(planes, info.ring, rh / Math.max(0.5, Wp), null);
      else { side(rh, rh / Wp); ends(rh * Lr / Wp, rh / Wp); }
      break;
    case 'half-hipped': side(rh, rh / Wp); ends(0.55 * rh + rh * Lr / Wp, rh / Wp); break;
    case 'pyramidal':
      if (info.convex && info.n <= 24 && info.rect < 0.9) edgePlanes(planes, info.ring, 0, { x: info.cx, z: info.cz, h: rh });
      else { side(rh, rh / Wp); ends(rh, rh / Lr); }
      break;
    case 'skillion': {
      let dx = px, dz = pz;                       // the way the roof slopes down
      if (b.rd != null) { const r = b.rd * Math.PI / 180; dx = Math.sin(r); dz = -Math.cos(r); }
      let lo = Infinity, hi = -Infinity;
      for (const [x, z] of info.ring) { const s = x * dx + z * dz; if (s < lo) lo = s; if (s > hi) hi = s; }
      const span = Math.max(0.5, hi - lo);
      planes.push({ a: -rh / span * dx, b: -rh / span * dz, c: rh * hi / span });
      break;
    }
    case 'gambrel': {
      const db = 0.35 * Wp, hb = 0.7 * rh, k1 = hb / db, k2 = (rh - hb) / (Wp - db);
      side(k1 * Wp, k1); side(hb + k2 * (Wp - db), k2);
      break;
    }
    case 'mansard': {
      const db = 0.25 * Wp, hb = 0.8 * rh, k1 = hb / db, k2 = (rh - hb) / Math.max(0.5, Wp - db);
      side(k1 * Wp, k1); side(hb + k2 * (Wp - db), k2);
      ends(k1 * Lr, k1); ends(hb + k2 * (Lr - db), k2);
      break;
    }
    case 'round': {                              // a barrel: chords of a half ellipse
      const N = 4;
      for (let j = 0; j < N; j++) {
        const f0 = j / N * Math.PI / 2, f1 = (j + 1) / N * Math.PI / 2;
        const t0 = Wp * Math.sin(f0), z0 = rh * Math.cos(f0), t1 = Wp * Math.sin(f1), z1 = rh * Math.cos(f1);
        const slope = (z0 - z1) / (t1 - t0);
        side(z0 + slope * t0, slope);
      }
      break;
    }
    case 'dome': case 'onion':
      return { shape, rh, lathe: true };
    default:
      return { shape: 'flat', rh: 0 };
  }
  if (!planes.length && cap == null) return { shape: 'flat', rh: 0 };
  return { shape, rh, planes: dedupe(planes), cap, ux, uz };
}

// One plane per footprint side (convex footprints): rising from the side at slope k (hips:
// a straight-skeleton roof), or reaching an apex (pyramids).
function edgePlanes(out, ring, k, apex) {
  const n = ring.length;
  for (let i = 0; i < n; i++) {
    const [ax, az] = ring[i], [bx, bz] = ring[(i + 1) % n];
    const L = Math.hypot(bx - ax, bz - az);
    if (L < 1e-6) continue;
    const ix = -(bz - az) / L, iz = (bx - ax) / L;     // inward (counter-clockwise ring)
    let slope = k;
    if (apex) { const d = (apex.x - ax) * ix + (apex.z - az) * iz; if (d < 0.05) continue; slope = apex.h / d; }
    out.push({ a: slope * ix, b: slope * iz, c: -slope * (ax * ix + az * iz) });
  }
}

function dedupe(planes) {
  const out = [];
  for (const p of planes) if (!out.some(q => Math.abs(q.a - p.a) < 1e-6 && Math.abs(q.b - p.b) < 1e-6 && Math.abs(q.c - p.c) < 1e-4)) out.push(p);
  return out;
}

export function guessShape(b, info, region, h) {
  const k = b.k || 'yes';
  // parts without a mapped roof are flat (Simple 3D Buildings), as are canopies
  if (b.pt || b.mh > 0 || k === 'roof' || k === 'carport') return 'flat';
  if (TOWERS.has(k)) return info.obb.L / info.obb.W > 1.6 ? 'flat' : 'pyramidal';
  const area = info.area, wall = b.h || 6;
  let pitched = false;
  if (CHURCHES.has(k) || FARM.has(k) || k === 'greenhouse') pitched = area < 3000;
  else if (HOUSES.has(k)) pitched = area < (k === 'yes' ? 300 : 600) && wall < (region === 'med' ? 9 : 13) && (region !== 'med' || h < 0.75);
  else if (k === 'apartments') pitched = region !== 'med' && area < 500 && wall < 16 && h < 0.6;
  else if (INDUSTRY.has(k)) pitched = area < 1500 && info.rect > 0.85 && h < 0.5;
  else if (k === 'garage' || k === 'garages') pitched = area < 45 && h < 0.4;
  if (!pitched) return 'flat';
  if (info.rect >= 0.85 && info.n <= 8) {
    if (CHURCHES.has(k) || FARM.has(k) || k === 'greenhouse' || INDUSTRY.has(k)) return 'gabled';
    const hips = { au: 0.7, na: 0.45, med: 0.35, other: 0.3 }[region] ?? 0.3;
    if (info.obb.L < 1.2 * info.obb.W && h < hips) return 'pyramidal';
    return h < hips ? 'hipped' : 'gabled';
  }
  if (info.convex && info.n <= 16 && info.obb.L < 1.6 * info.obb.W) return 'pyramidal';
  if (info.rect >= 0.7) return 'gabled';
  return 'flat';
}

// --------------------------------------------------------------- mesher --
// Growable vertex arrays: position, normal, colour, and (textured) uv + atlas cell + the
// occlusion heights: metres above the wall's foot and below its eaves (the shader darkens the
// foot of a wall and the band under its roof). Set `occl` to [foot, eaves] while adding a
// wall's triangles; null (roofs) gives heights that never darken.
const NO_OCCL = 99;
export class Mesher {
  constructor(textured = true, size = 1 << 14) {
    this.textured = textured;
    this.n = 0;
    this.occl = null;
    this.pos = new Float32Array(size * 3); this.nor = new Float32Array(size * 3); this.col = new Float32Array(size * 3);
    if (textured) { this.uv = new Float32Array(size * 2); this.tile = new Float32Array(size); this.oc = new Float32Array(size * 2); }
  }

  grow(k) {
    const cap = this.pos.length / 3;
    if (this.n + k <= cap) return;
    const m = Math.max(cap * 2, this.n + k);
    const g = (a, w) => { const b = new Float32Array(m * w); b.set(a); return b; };
    this.pos = g(this.pos, 3); this.nor = g(this.nor, 3); this.col = g(this.col, 3);
    if (this.textured) { this.uv = g(this.uv, 2); this.tile = g(this.tile, 1); this.oc = g(this.oc, 2); }
  }

  // A triangle; its front faces the way of `hint` (outwards / up). uvs: [u, v] per corner.
  tri(a, b, c, rgb, tile = -1, ua = null, ub = null, uc = null, hint = null) {
    let nx = (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]);
    let ny = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]);
    let nz = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
    const L = Math.hypot(nx, ny, nz);
    if (!(L > 1e-9)) return false;                 // degenerate (or NaN): skipped
    nx /= L; ny /= L; nz /= L;
    if (hint && nx * hint[0] + ny * hint[1] + nz * hint[2] < 0) {
      [b, c] = [c, b]; [ub, uc] = [uc, ub]; nx = -nx; ny = -ny; nz = -nz;
    }
    this.grow(3);
    let i = this.n;
    for (const [p, u] of [[a, ua], [b, ub], [c, uc]]) {
      this.pos[i * 3] = p[0]; this.pos[i * 3 + 1] = p[1]; this.pos[i * 3 + 2] = p[2];
      this.nor[i * 3] = nx; this.nor[i * 3 + 1] = ny; this.nor[i * 3 + 2] = nz;
      this.col[i * 3] = rgb[0]; this.col[i * 3 + 1] = rgb[1]; this.col[i * 3 + 2] = rgb[2];
      if (this.textured) {
        this.uv[i * 2] = u ? u[0] : 0; this.uv[i * 2 + 1] = u ? u[1] : 0; this.tile[i] = tile;
        const o = this.occl;
        this.oc[i * 2] = o ? p[1] - o[0] : NO_OCCL; this.oc[i * 2 + 1] = o ? o[1] - p[1] : NO_OCCL;
      }
      i++;
    }
    this.n = i;
    return true;
  }

  arrays() {
    const n = this.n;
    const out = { position: this.pos.subarray(0, n * 3), normal: this.nor.subarray(0, n * 3), color: this.col.subarray(0, n * 3) };
    if (this.textured) { out.uv = this.uv.subarray(0, n * 2); out.tile = this.tile.subarray(0, n); out.occl = this.oc.subarray(0, n * 2); }
    return out;
  }
}

// a roof triangle's texture coordinates: across the slope and up it, in roof cells
function roofUv(a, b, c) {
  let nx = (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]);
  let ny = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]);
  let nz = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  const L = Math.hypot(nx, ny, nz) || 1; nx /= L; ny /= L; nz /= L;
  if (ny < 0) { nx = -nx; ny = -ny; nz = -nz; }
  const g = Math.hypot(nx, nz);
  if (g < 0.02) return [a, b, c].map(p => [p[0] / ROOF_CELL_M, p[2] / ROOF_CELL_M]);
  const gx = nx / g, gz = nz / g, ex = -gz, ez = gx, cs = Math.max(0.05, ny);
  return [a, b, c].map(p => [(p[0] * ex + p[2] * ez) / ROOF_CELL_M, -(p[0] * gx + p[2] * gz) / cs / ROOF_CELL_M]);
}

const UP = [0, 1, 0], DOWN = [0, -1, 0];

// ------------------------------------------------------------- building --
// What a building is made of and its colours (mapped, else by kind and region).
export function looks(b, region, h, shape = b.r) {
  const k = b.k || 'yes';
  const r = (n) => ((h >>> n) & 1023) / 1024;
  let wall = b.wm;
  if (!WALLS.includes(wall)) wall = null;
  if (!wall) {
    if (FARM.has(k)) wall = 'barn';
    else if (k === 'greenhouse') wall = 'glass';
    else if (INDUSTRY.has(k)) wall = 'metal';
    else if (CHURCHES.has(k) || TOWERS.has(k) || k === 'castle') wall = 'stone';
    else if (OFFICES.has(k)) wall = r(3) < (k === 'office' ? 0.45 : 0.2) ? 'glass' : 'concrete';
    else if (k === 'garage' || k === 'garages') wall = region === 'au' ? 'brick' : 'plaster';
    else {
      const x = r(5);
      const mix = { med: [['plaster', 0.85], ['stone', 0.95], ['brick', 1]], au: [['brick', 0.55], ['plaster', 0.8], ['wood', 1]],
        na: [['wood', 0.5], ['plaster', 0.8], ['brick', 1]], other: [['plaster', 0.45], ['brick', 0.85], ['wood', 1]] }[region] || [['plaster', 1]];
      wall = mix.find(([, p]) => x < p)[0];
      if (k === 'apartments' && wall === 'wood') wall = 'concrete';
    }
  }
  let roof = b.rm;
  if (!ROOFS.includes(roof)) roof = null;
  if (!roof) {
    if (shape === 'flat') roof = 'flat';
    else if (shape === 'dome' || shape === 'onion') roof = 'copper';
    else if (k === 'greenhouse') roof = 'glass';
    else if (FARM.has(k) || INDUSTRY.has(k)) roof = 'metal';
    else if (region === 'med') roof = 'tiles';
    else if (region === 'au') roof = r(7) < 0.55 ? 'metal' : 'tiles';
    else if (region === 'na') roof = r(7) < 0.85 ? 'shingle' : 'metal';
    else roof = CHURCHES.has(k) ? 'slate' : (r(7) < 0.5 ? 'tiles' : r(7) < 0.8 ? 'slate' : 'shingle');
  }
  const wc = safeColour(b.wc) || (wall === 'plaster' ? pick(PLASTER[region] || PLASTER.other, h) : pick(WALL_COLOURS[wall], h));
  const rc = safeColour(b.rc) || pick(ROOF_COLOURS[roof === 'metal' && region === 'au' ? 'metal-au' : roof], h >>> 4);
  const windows = !NO_WINDOWS.has(k) && wall !== 'barn';
  return { wall, roof, wc, rc, windows };
}

function levelHeight(k) {
  if (CHURCHES.has(k)) return 6;
  if (OFFICES.has(k)) return 3.6;
  if (INDUSTRY.has(k)) return 5;
  return 3;
}

export function hexRgb(c) {
  const n = parseInt(c.slice(1), 16);
  // sRGB -> linear, as Three.js does for vertex colours set with Color.set()
  const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  return [lin((n >> 16) & 255), lin((n >> 8) & 255), lin(n & 255)];
}

// Add one building to the mesher. ring: [[x, z], ...] in local metres; base: the ground (m);
// opts: { region, street: [x, z] (the nearest road point: the door faces it), low (the lowest ground under it: the walls reach down there), textured,
// detail: 'low' | 'high', hash }. Returns a summary used by the tests (roof shape and height,
// storeys, eave and ridge heights), or null when the footprint is unusable.
export function addBuilding(m, b, ring0, base, opts = {}) {
  // a theatre or cinema: rendered walls in cream unless mapped
  if (b.sh === 'theatre' && !b.tower) b = { ...b, wc: b.wc || '#e6d9bc', wm: b.wm || 'plaster' };
  const ring = cleanRing(ring0);
  if (ring.length < 3) return null;
  const info = analyse(ring);
  if (!info || info.area < 4) return null;
  info.ring = ring;
  const region = opts.region || 'other';
  const hh = opts.hash ?? hashStr(ring0[0].join(','));
  const k = b.k || 'yes';
  const plan = roofPlan(b, info, region, (hh % 997) / 997);
  const look = looks(b, region, hh, plan.shape);
  const wallRgb = hexRgb(look.wc), roofRgb = hexRgb(look.rc);
  const flatRgb = plan.shape === 'flat' && !b.rc && !b.rm ? wallRgb.map((v, i) => v * 0.55 + roofRgb[i] * 0.45) : roofRgb;
  const mh = b.mh > 0 ? b.mh : 0;
  // walls start below the ground (opts.low: the lowest ground under the footprint): no gaps on slopes
  const top = base + b.h, bottom = mh > 0 ? base + mh : Math.min(base, opts.low ?? base) - 3;
  const lh0 = levelHeight(k);
  const levels = b.lv > 0 ? b.lv : Math.max(1, Math.round(b.h / lh0));
  const lh = b.h / levels;                       // storey height: v = storeys up from the ground
  const tex = m.textured;
  const winCell = tex ? (look.windows ? cell.window(look.wall) : cell.plain(look.wall)) : -1;
  const plainCell = tex ? cell.plain(look.wall) : -1;
  const roofCell = tex ? cell.roof(look.roof) : -1;
  const bay = look.wall === 'glass' ? 1.6 : look.wall === 'metal' ? 4 : 3;
  const roofH = (x, z) => {
    if (!plan.planes) return 0;
    let v = Infinity;
    for (const p of plan.planes) { const y = at(p, x, z); if (y < v) v = y; }
    if (plan.cap != null && plan.cap < v) v = plan.cap;
    return Math.max(0, v);
  };
  // --- walls: up to the eaves (windows), then up to the roof line (gable ends)
  let door = -1, best = Infinity;
  if (opts.street && mh === 0 && tex && lh >= 2.4) {
    for (let i = 0; i < ring.length; i++) {
      const [x1, z1] = ring[i], [x2, z2] = ring[(i + 1) % ring.length];
      if (Math.hypot(x2 - x1, z2 - z1) < 2.6) continue;
      const d = Math.hypot((x1 + x2) / 2 - opts.street[0], (z1 + z2) / 2 - opts.street[1]);
      if (d < best) { best = d; door = i; }
    }
  }
  // a shop or café (osm.py: sh) on the ground: the street side's ground floor is its front
  const shop = door >= 0 && (b.sh === 'shop' || b.sh === 'food') && lh <= 6 && lh < b.h + 1e-6;
  const theatre = door >= 0 && b.sh === 'theatre' && b.h >= 5;
  let ridge = top;
  // occlusion: the foot of the walls (none for a part in the air) and the eaves (a flat roof's
  // parapet shades less: its line is put a little higher)
  const foot = mh > 0 ? -1e4 : base, eaves = plan.shape === 'flat' ? top + 0.35 : top;
  for (let i = 0; i < ring.length; i++) {
    const A = ring[i], B = ring[(i + 1) % ring.length];
    const len = Math.hypot(B[0] - A[0], B[1] - A[1]);
    const out = [(B[1] - A[1]) / len, 0, -(B[0] - A[0]) / len];   // outward (counter-clockwise ring)
    const bays = Math.max(1, Math.round(len / bay));
    // breakpoints along the side where the roof line bends
    const ts = [0, 1];
    if (plan.planes) {
      const ps = plan.planes.concat(plan.cap != null ? [{ a: 0, b: 0, c: plan.cap }] : []);
      for (let p = 0; p < ps.length; p++) for (let q = p + 1; q < ps.length; q++) {
        const fa = at(ps[p], A[0], A[1]) - at(ps[q], A[0], A[1]), fb = at(ps[p], B[0], B[1]) - at(ps[q], B[0], B[1]);
        if (Math.abs(fa - fb) > 1e-12) { const t = fa / (fa - fb); if (t > 1e-6 && t < 1 - 1e-6) ts.push(t); }
      }
      ts.sort((x, y) => x - y);
    }
    const vOf = (y) => (y - base) / lh;
    const P = (t) => [A[0] + (B[0] - A[0]) * t, A[1] + (B[1] - A[1]) * t];
    // a gable end has no eaves over it: only the sides the roof comes down to get the shade
    const gable = ts.some((t) => { const p = P(t); return roofH(p[0], p[1]) >= 0.02; });
    const sideOccl = [foot, gable ? 1e4 : eaves];
    m.occl = sideOccl;
    // the wall to the eaves, one quad; a shop's street side: its ground floor is the shop front
    const shopHere = i === door && shop;
    const w0 = shopHere ? base + lh : bottom;
    const a0 = [A[0], w0, A[1]], b0 = [B[0], w0, B[1]], a1 = [A[0], top, A[1]], b1 = [B[0], top, B[1]];
    const uA = [0, vOf(w0)], uB = [bays, vOf(w0)], uA1 = [0, vOf(top)], uB1 = [bays, vOf(top)];
    if (top - w0 > 0.01) {
      m.tri(a0, b0, b1, wallRgb, winCell, uA, uB, uB1, out);
      m.tri(a0, b1, a1, wallRgb, winCell, uA, uB1, uA1, out);
    }
    if (shopHere) shopFront(m, A, B, len, out, bottom, base, base + lh, wallRgb, plainCell, sideOccl, b.sh, hh, opts.gap ?? Infinity);
    if (i === door && region === 'med' && BALCONY_KINDS.has(k) && levels >= 3 && lh >= 2.6 && lh <= 4 && len >= 5
      && look.wall !== 'glass' && look.wall !== 'metal') balconies(m, A, B, len, out, base, lh, levels, bays, wallRgb, plainCell, hh, opts.gap ?? Infinity);
    if (i === door && theatre) theatreFront(m, A, B, len, out, base, top, wallRgb, sideOccl, hh, opts.gap ?? Infinity);
    m.occl = [foot, 1e4];
    // above the eaves, up to the roof line
    for (let j = 0; j < ts.length - 1; j++) {
      const t0 = ts[j], t1 = ts[j + 1];
      const p0 = P(t0), p1 = P(t1), h0 = roofH(p0[0], p0[1]), h1 = roofH(p1[0], p1[1]);
      if (h0 < 0.02 && h1 < 0.02) continue;
      const q0 = [p0[0], top, p0[1]], q1 = [p1[0], top, p1[1]], r0 = [p0[0], top + h0, p0[1]], r1 = [p1[0], top + h1, p1[1]];
      const w0 = [t0 * bays, vOf(top)], w1 = [t1 * bays, vOf(top)], s0 = [t0 * bays, vOf(top + h0)], s1 = [t1 * bays, vOf(top + h1)];
      if (h1 >= 0.02) m.tri(q0, q1, r1, wallRgb, plainCell, w0, w1, s1, out);
      if (h0 >= 0.02) m.tri(q0, r1, r0, wallRgb, plainCell, w0, s1, s0, out);
    }
    // the door: the middle bay of the ground floor on the side nearest the road
    if (i === door && !shop && !theatre) {
      const mid = Math.floor(bays / 2), d0 = P(mid / bays), d1 = P((mid + 1) / bays), off = 0.04;
      const o = (p, y) => [p[0] + out[0] * off, y, p[1] + out[2] * off];
      const dc = cell.door(INDUSTRY.has(k) || k === 'garage' || k === 'garages' ? 'metal' : FARM.has(k) ? 'barn' : look.wall);
      const y0 = base, y1 = base + Math.min(lh, b.h);
      m.occl = sideOccl;                   // shaded as the wall behind it
      m.tri(o(d0, y0), o(d1, y0), o(d1, y1), wallRgb, dc, [0.002, 0.002], [0.998, 0.002], [0.998, 0.998], out);
      m.tri(o(d0, y0), o(d1, y1), o(d0, y1), wallRgb, dc, [0.002, 0.002], [0.998, 0.998], [0.002, 0.998], out);
    }
  }
  m.occl = null;
  // --- the underside of a part that starts above the ground
  if (mh > 0) {
    for (const [i, j, l] of triangles(ring)) {
      m.tri([ring[i][0], bottom, ring[i][1]], [ring[j][0], bottom, ring[j][1]], [ring[l][0], bottom, ring[l][1]], wallRgb, plainCell, null, null, null, DOWN);
    }
  }
  // --- the roof (its vertices: roofV, recoloured from the aerial picture in world.js)
  const roofFrom = m.n;
  const roofTri = (a, b2, c, rgb) => {
    if (!tex) return m.tri(a, b2, c, rgb, -1, null, null, null, UP);
    const [ua, ub, uc] = roofUv(a, b2, c);
    return m.tri(a, b2, c, rgb, roofCell, ua, ub, uc, UP);
  };
  if (plan.shape === 'flat') {
    for (const [i, j, l] of triangles(ring)) roofTri([ring[i][0], top, ring[i][1]], [ring[j][0], top, ring[j][1]], [ring[l][0], top, ring[l][1]], flatRgb);
  } else if (plan.lathe) {
    ridge = top + plan.rh;
    lathe(m, ring, info, top, plan, roofRgb, roofCell, tex, opts.detail === 'low' ? 4 : 8);
  } else {
    const ps = plan.planes;
    const faces = [];
    for (let p = 0; p < ps.length; p++) {
      let poly = ring;
      for (let q = 0; q < ps.length && poly.length >= 3; q++) {
        if (q === p) continue;
        poly = clip(poly, ps[p].a - ps[q].a, ps[p].b - ps[q].b, ps[p].c - ps[q].c);
      }
      if (plan.cap != null && poly.length >= 3) poly = clip(poly, ps[p].a, ps[p].b, ps[p].c - plan.cap);
      if (poly.length >= 3 && Math.abs(polyArea(poly)) > 1e-4) faces.push([poly, (x, z) => at(ps[p], x, z)]);
    }
    if (plan.cap != null) {
      let poly = ring;
      for (const q of ps) if (poly.length >= 3) poly = clip(poly, -q.a, -q.b, plan.cap - q.c);
      if (poly.length >= 3 && Math.abs(polyArea(poly)) > 1e-4) faces.push([poly, () => plan.cap]);
    }
    for (const [poly, f] of faces) {
      const pts = poly.map(([x, z]) => { const y = top + Math.max(0, f(x, z)); if (y > ridge) ridge = y; return [x, y, z]; });
      for (const [i, j, l] of triangles(poly)) roofTri(pts[i], pts[j], pts[l], roofRgb);
    }
  }
  const roofTo = m.n;
  // --- a big theatre: a domed tower at each end of its front
  if (theatre && b.h >= 12 && !b.pt) {
    const A = ring[door], B = ring[(door + 1) % ring.length], len = Math.hypot(B[0] - A[0], B[1] - A[1]);
    if (len >= 16) {
      const ux = (B[0] - A[0]) / len, uz = (B[1] - A[1]) / len, nx = uz, nz = -ux;   // along, and out
      const s = Math.min(6, Math.max(4, len * 0.14)), hs = s / 2;
      const towerH = Math.max(ridge - base + 4, b.h + 5);
      for (const t of [hs + 0.2, len - hs - 0.2]) {
        const cx = A[0] + ux * t - nx * (hs - 0.6), cz = A[1] + uz * t - nz * (hs - 0.6);
        const sq = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, c]) => [cx + ux * a * hs + nx * c * hs, cz + uz * a * hs + nz * c * hs]);
        addBuilding(m, { k: 'tower', h: towerH, r: 'dome', rh: s * 0.75, wm: look.wall, wc: look.wc, rc: b.rc || '#7f8c7a',
          rm: 'metal', tower: true, lv: Math.max(2, Math.round(towerH / 4.5)) }, sq, base, { ...opts, street: null, hash: hh + 3 });
      }
    }
  }
  // --- a bell tower on a church without one mapped
  if (CHURCHES.has(k) && !b.tower && b.tw !== 'no' && (k !== 'chapel' || b.tw) && !b.pt && info.area > 60) {
    const { obb } = info, s = Math.max(3, Math.min(7, obb.W * 0.9));
    const ox = obb.cx - obb.ux * (obb.L - s / 2), oz = obb.cz - obb.uz * (obb.L - s / 2);
    const vx = -obb.uz, vz = obb.ux, hs = s / 2;
    const sq = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, c]) => [ox + obb.ux * a * hs + vx * c * hs, oz + obb.uz * a * hs + vz * c * hs]);
    const spire = b.tw === 'spire';
    const towerH = Math.max(ridge - base + 4, b.h * 2.2, 14);
    addBuilding(m, { k: 'bell_tower', h: towerH, r: 'pyramidal', rh: spire ? s * 2.8 : s * 0.7, wm: b.wm || look.wall,
      wc: b.wc || look.wc, rc: b.rc || (spire ? '#4a4f57' : look.rc), rm: spire ? 'slate' : (b.rm || look.roof), tower: true, lv: Math.max(2, Math.round(towerH / 5)) },
    sq, base, { ...opts, street: null, hash: hh + 1 });
  }
  return { shape: plan.shape, rh: plan.rh || 0, levels, lh, eave: top, ridge, wall: look.wall, roof: look.roof, info,
    roofV: [roofFrom, roofTo], roofMapped: !!safeColour(b.rc) };
}

// Balconies on a Mediterranean block of flats, on the street side: on every floor but the
// ground, a slab 0.9 m deep (less over a narrow pavement) with a solid parapet a metre high,
// one a window bay, or (a building in three) one run along the whole floor. Solid parapets,
// in the wall's colour a shade lighter, a dark band for the rail's shadow: the usual
// Spanish block; seen from the road, their depth and the shade under them are what the flat
// facade missed. gap: metres from the building to the road's edge.
export const BALCONY_KINDS = new Set(['apartments', 'residential', 'yes', 'dormitory']);
export function balconyPlan(len, bays, levels, lh, hh, gap) {
  const depth = Math.min(0.9, gap - 0.4);
  if (!(depth >= 0.5)) return [];
  const run = hh % 3 === 0, bw = len / bays, out = [];
  for (let f = 1; f < levels; f++) {
    const y = f * lh - 0.15;
    if (run) out.push({ t0: 0.3 / len, t1: 1 - 0.3 / len, y, depth });
    else for (let j = 0; j < bays; j++) {
      if (bays > 2 && (j + f + hh) % 5 === 0) continue;       // (a few bays without one)
      const mid = (j + 0.5) / bays, half = Math.min(bw * 0.42, 1.6) / len;
      out.push({ t0: mid - half, t1: mid + half, y, depth });
    }
  }
  return out;
}
function balconies(m, A, B, len, out, base, lh, levels, bays, rgb, plainCell, hh, gap) {
  const slab = rgb.map((v) => Math.min(1, v * 1.06)), under = rgb.map((v) => v * 0.55), band = rgb.map((v) => v * 0.7);
  const P = (t, y, d) => [A[0] + (B[0] - A[0]) * t + out[0] * d, base + y, A[1] + (B[1] - A[1]) * t + out[2] * d];
  const uv = [0.002, 0.002];
  const ux = (B[0] - A[0]) / len, uz = (B[1] - A[1]) / len;
  // (wound to face n: the facade's material draws front faces only)
  const quad = (a, b, c, d, col, n) => {
    const e1 = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], e2 = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
    const x = e1[1] * e2[2] - e1[2] * e2[1], y = e1[2] * e2[0] - e1[0] * e2[2], z = e1[0] * e2[1] - e1[1] * e2[0];
    if (x * n[0] + y * n[1] + z * n[2] < 0) [b, d] = [d, b];
    m.tri(a, b, c, col, plainCell, uv, uv, uv, n); m.tri(a, c, d, col, plainCell, uv, uv, uv, n);
  };
  for (const { t0, t1, y, depth } of balconyPlan(len, bays, levels, lh, hh, gap)) {
    const y1 = y + 0.15, yr = y1 + 1.0;
    quad(P(t0, y, 0), P(t0, y, depth), P(t1, y, depth), P(t1, y, 0), under, [0, -1, 0]);            // the slab's underside, in shade
    quad(P(t0, y, depth), P(t0, y1, depth), P(t1, y1, depth), P(t1, y, depth), slab, out);            // its edge
    quad(P(t0, y1, depth), P(t0, yr - 0.12, depth), P(t1, yr - 0.12, depth), P(t1, y1, depth), slab, out);   // the parapet
    quad(P(t0, yr - 0.12, depth), P(t0, yr, depth), P(t1, yr, depth), P(t1, yr - 0.12, depth), band, out);  // its rail
    quad(P(t0, y, 0), P(t0, yr, 0), P(t0, yr, depth), P(t0, y, depth), slab, [-ux, 0, -uz]);          // the ends
    quad(P(t1, y, depth), P(t1, yr, depth), P(t1, yr, 0), P(t1, y, 0), slab, [ux, 0, uz]);
  }
}

// A shop front along the side A-B (outward `out`): the wall below the ground, the ground
// floor in shop-window bays with the door in the middle, a sign band over them and, for a
// café or now and then a shop, a striped awning. The band and the awning are two-sided thin
// sheets (in front of the wall; seen from under the awning too). The awning stays 2.2 m up
// and half a metre short of the road (gap: metres from the building to the road's edge).
function shopFront(m, A, B, len, out, bottom, y0, y1, rgb, plainCell, occl, kind, hh, gap) {
  const P = (t, off = 0, y = y0) => [A[0] + (B[0] - A[0]) * t + out[0] * off, y, A[1] + (B[1] - A[1]) * t + out[2] * off];
  const bays = Math.max(1, Math.round(len / 3)), mid = Math.floor(bays / 2);
  m.occl = occl;
  // below the ground
  m.tri(P(0, 0, bottom), P(1, 0, bottom), P(1, 0, y0), rgb, plainCell, [0, -1], [bays, -1], [bays, 0], out);
  m.tri(P(0, 0, bottom), P(1, 0, y0), P(0, 0, y0), rgb, plainCell, [0, -1], [bays, 0], [0, 0], out);
  for (let k = 0; k < bays; k++) {
    const t0 = k / bays, t1 = (k + 1) / bays, c = k === mid ? cell.shopDoor : cell.shopWindow;
    m.tri(P(t0), P(t1), P(t1, 0, y1), rgb, c, [0.002, 0.002], [0.998, 0.002], [0.998, 0.998], out);
    m.tri(P(t0), P(t1, 0, y1), P(t0, 0, y1), rgb, c, [0.002, 0.002], [0.998, 0.998], [0.002, 0.998], out);
  }
  m.occl = null;
  const sheet = (a, b2, c, d, col, hint) => {      // both faces of a quad
    const neg = [-hint[0], -hint[1], -hint[2]];
    m.tri(a, b2, c, col, -1, null, null, null, hint); m.tri(a, c, d, col, -1, null, null, null, hint);
    m.tri(a, c, b2, col, -1, null, null, null, neg); m.tri(a, d, c, col, -1, null, null, null, neg);
  };
  const e = Math.min(0.15, len * 0.05), te = e / len;
  const sign = hexRgb(SIGN_COLOURS[(hh >>> 3) % SIGN_COLOURS.length]);
  const s0 = y1 - Math.min(0.45, (y1 - y0) * 0.15), s1 = y1 - 0.06;
  sheet(P(te, 0.06, s0), P(1 - te, 0.06, s0), P(1 - te, 0.06, s1), P(te, 0.06, s1), sign, out);
  if (kind !== 'food' && (hh >>> 5) % 3) return;
  // the awning: from under the sign out up to 1.3 m, falling 0.5 m (less if that's too low);
  // stripes ~0.5 m wide
  const ya = s0 - 0.05, reach = Math.min(1.3, gap - 0.5);
  if (reach < 0.6 || ya - y0 < 2.4) return;
  const drop = Math.min(0.5, ya - y0 - 2.2) * reach / 1.3, yb = ya - drop;
  const col = hexRgb(AWNING_COLOURS[(hh >>> 7) % AWNING_COLOURS.length]), white = hexRgb('#eeeae0');
  const n = Math.max(2, Math.round(len / 0.5));
  const slope = [out[0] * drop, reach, out[2] * drop];      // the awning's upper face: up and out
  for (let k = 0; k < n; k++) {
    const t0 = te + (1 - 2 * te) * k / n, t1 = te + (1 - 2 * te) * (k + 1) / n;
    sheet(P(t0, 0.08, ya), P(t0, reach, yb), P(t1, reach, yb), P(t1, 0.08, ya), k % 2 ? white : col, slope);
  }
}

// A theatre's front along the side A-B (outward `out`): glass doors along the middle of the
// ground floor, a marquee over them (lit underneath, a bright band round its edge) reaching
// towards the road, a vertical blade sign at one end and pilasters up to the eaves. Plain
// colours; the marquee and the sign are two-sided sheets.
function theatreFront(m, A, B, len, out, base, top, rgb, occl, hh, gap) {
  const P = (t, off = 0, y = base) => [A[0] + (B[0] - A[0]) * t + out[0] * off, y, A[1] + (B[1] - A[1]) * t + out[2] * off];
  const sheet = (a, b2, c, d, col, hint) => {
    const neg = [-hint[0], -hint[1], -hint[2]];
    m.tri(a, b2, c, col, -1, null, null, null, hint); m.tri(a, c, d, col, -1, null, null, null, hint);
    m.tri(a, c, b2, col, -1, null, null, null, neg); m.tri(a, d, c, col, -1, null, null, null, neg);
  };
  const t0 = len > 12 ? 0.2 : 0.1, t1 = 1 - t0, yDoor = base + Math.min(3.4, (top - base) * 0.5);
  // the doors: shop-door cells, one per 2.5 m, a little in front of the wall
  m.occl = occl;
  const n = Math.max(1, Math.round((t1 - t0) * len / 2.5));
  for (let k = 0; k < n; k++) {
    const a = t0 + (t1 - t0) * k / n, c = t0 + (t1 - t0) * (k + 1) / n;
    m.tri(P(a, 0.05), P(c, 0.05), P(c, 0.05, yDoor), rgb, cell.shopDoor, [0.002, 0.002], [0.998, 0.002], [0.998, 0.998], out);
    m.tri(P(a, 0.05), P(c, 0.05, yDoor), P(a, 0.05, yDoor), rgb, cell.shopDoor, [0.002, 0.002], [0.998, 0.998], [0.002, 0.998], out);
  }
  m.occl = null;
  // the marquee: a slab 0.7 m thick from above the doors out towards the road
  const reach = Math.max(1.2, Math.min(3.2, gap - 0.6)), y0 = yDoor + 0.3, y1 = y0 + 0.7;
  const lit = hexRgb('#fff1c8'), band = hexRgb(['#f4c542', '#e8e2d0', '#d94a3a'][hh % 3]), dark = hexRgb('#2b2622');
  const UPv = [0, 1, 0], DN = [0, -1, 0];
  sheet(P(t0 - 0.02, 0.05, y1), P(t1 + 0.02, 0.05, y1), P(t1 + 0.02, reach, y1), P(t0 - 0.02, reach, y1), dark, UPv);
  sheet(P(t0 - 0.02, 0.05, y0), P(t0 - 0.02, reach, y0), P(t1 + 0.02, reach, y0), P(t1 + 0.02, 0.05, y0), lit, DN);
  sheet(P(t0 - 0.02, reach, y0), P(t1 + 0.02, reach, y0), P(t1 + 0.02, reach, y1), P(t0 - 0.02, reach, y1), band, out);
  for (const t of [t0 - 0.02, t1 + 0.02]) {
    const side = [B[0] - A[0], 0, B[1] - A[1]];
    sheet(P(t, 0.05, y0), P(t, reach, y0), P(t, reach, y1), P(t, 0.05, y1), band, side);
  }
  // the blade sign: upright, sticking out from the wall at one end of the marquee
  const ys0 = y1 + 0.8, ys1 = Math.min(top - 0.4, ys0 + Math.max(4, (top - base) * 0.45));
  if (ys1 - ys0 > 2.5) {
    const ts = t0 * 0.6, w = 0.18 / len, red = hexRgb(['#a8201a', '#1d3a6a', '#7a1f4a'][(hh >>> 2) % 3]);
    for (const dt of [-w, w]) sheet(P(ts + dt, 0.1, ys0), P(ts + dt, 1.5, ys0), P(ts + dt, 1.5, ys1), P(ts + dt, 0.1, ys1), red, [B[0] - A[0], 0, B[1] - A[1]]);
    sheet(P(ts - w, 1.5, ys0), P(ts + w, 1.5, ys0), P(ts + w, 1.5, ys1), P(ts - w, 1.5, ys1), band, out);
  }
  // pilasters from the marquee to the eaves, a shade lighter than the wall
  if (top - y1 > 3) {
    const light = rgb.map((v) => Math.min(1, v * 1.12 + 0.04)), np = Math.max(2, Math.round(len / 4.5)), pw = 0.35 / len;
    for (let k = 0; k <= np; k++) {
      const t = Math.min(1 - pw, Math.max(pw, k / np));
      sheet(P(t - pw, 0.22, y1), P(t + pw, 0.22, y1), P(t + pw, 0.22, top), P(t - pw, 0.22, top), light, out);
      for (const dt of [-pw, pw]) sheet(P(t + dt, 0, y1), P(t + dt, 0.22, y1), P(t + dt, 0.22, top), P(t + dt, 0, top), light, [B[0] - A[0], 0, B[1] - A[1]]);
    }
  }
}

// Domes and onion domes: the footprint shrunk towards its centre ring by ring.
function lathe(m, ring, info, top, plan, rgb, roofCell, tex, steps) {
  const prof = plan.shape === 'onion'
    ? [[1, 0], [1.18, 0.18], [1.22, 0.32], [1.05, 0.5], [0.7, 0.66], [0.35, 0.8], [0.12, 0.92], [0, 1]]
    : Array.from({ length: steps + 1 }, (_, i) => { const a = i / steps * Math.PI / 2; return [Math.cos(a), Math.sin(a)]; });
  const { cx, cz } = info;
  const ringAt = ([s, f]) => ring.map(([x, z]) => [cx + (x - cx) * s, top + plan.rh * f, cz + (z - cz) * s]);
  let prev = ringAt(prof[0]);
  for (let j = 1; j < prof.length; j++) {
    const cur = ringAt(prof[j]);
    for (let i = 0; i < ring.length; i++) {
      const i2 = (i + 1) % ring.length;
      const a = prev[i], b = prev[i2], c = cur[i2], d = cur[i];
      const hint = [(a[0] + b[0]) / 2 - cx, 0.01, (a[2] + b[2]) / 2 - cz];
      const uvs = tex ? [[i, j], [i + 1, j], [i + 1, j + 1], [i, j + 1]].map(([u, v]) => [u * 0.5, v * 0.5]) : [null, null, null, null];
      m.tri(a, b, c, rgb, roofCell, uvs[0], uvs[1], uvs[2], hint);
      if (prof[j][0] > 1e-6) m.tri(a, c, d, rgb, roofCell, uvs[0], uvs[2], uvs[3], hint);
    }
    prev = cur;
  }
}

// ------------------------------------------------------------- textures --
// The atlas: ATLAS.cols x ATLAS.rows cells of ATLAS.cell px, light greys to be tinted by
// the building's colours. g: a CanvasRenderingContext2D of the atlas's size.
// The atlas is drawn for the route's region: its windows and doors as they are built there
// (Mediterranean: tall windows, roller blinds half down, an iron rail; North America: timber
// siding, white trim, sash windows and shutters; Australia: wide aluminium windows).
export function drawAtlas(g, region = 'other') {
  const C = ATLAS.cell;
  let seed = 12345;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) >>> 0) >>> 8) / 16777216;
  const grey = (v, a = 1) => `rgba(${v | 0},${v | 0},${v | 0},${a})`;
  const at = (idx, fn) => { const x = (idx % ATLAS.cols) * C, y = Math.floor(idx / ATLAS.cols) * C; g.save(); g.translate(x, y); g.beginPath(); g.rect(0, 0, C, C); g.clip(); fn(); g.restore(); };
  const noise = (base, amp, n = 900, s = 3) => { g.fillStyle = grey(base); g.fillRect(0, 0, C, C); for (let i = 0; i < n; i++) { g.fillStyle = grey(base + (rnd() - 0.5) * amp, 0.5); g.fillRect(rnd() * C, rnd() * C, s, s); } };
  const surface = {
    plaster() { noise(236, 26, 1400, 2); },
    brick() {
      g.fillStyle = grey(238); g.fillRect(0, 0, C, C);
      const rows = 32, bh = C / rows, bw = C / 8;
      for (let r = 0; r < rows; r++) for (let c = -1; c < 9; c++) {
        g.fillStyle = grey(200 + rnd() * 40); g.fillRect(c * bw + (r % 2) * bw / 2 + 1, r * bh + 1, bw - 2, bh - 2);
      }
    },
    stone() {
      g.fillStyle = grey(215); g.fillRect(0, 0, C, C);
      const rows = 10, bh = C / rows;
      for (let r = 0; r < rows; r++) { let x = -rnd() * 40; while (x < C) { const w = 30 + rnd() * 50; g.fillStyle = grey(212 + rnd() * 40); g.fillRect(x + 2, r * bh + 2, w - 4, bh - 4); x += w; } }
    },
    wood() { g.fillStyle = grey(236); g.fillRect(0, 0, C, C); for (let y = 0; y < C; y += C / 16) { g.fillStyle = grey(190); g.fillRect(0, y, C, 2); g.fillStyle = grey(250); g.fillRect(0, y + 2, C, 2); } },
    concrete() { noise(226, 20, 900, 3); g.fillStyle = grey(196); g.fillRect(0, C - 3, C, 3); g.fillRect(C - 3, 0, 3, C); },
    glass() {
      const gr = g.createLinearGradient(0, 0, C, C); gr.addColorStop(0, 'rgb(130,150,170)'); gr.addColorStop(0.5, 'rgb(185,205,225)'); gr.addColorStop(1, 'rgb(115,132,150)');
      g.fillStyle = gr; g.fillRect(0, 0, C, C); g.fillStyle = grey(90); g.fillRect(0, 0, C, 6); g.fillRect(0, 0, 6, C); g.fillRect(0, C * 0.7, C, 4);
    },
    metal() { g.fillStyle = grey(228); g.fillRect(0, 0, C, C); for (let x = 0; x < C; x += C / 12) { g.fillStyle = grey(196); g.fillRect(x, 0, 5, C); g.fillStyle = grey(245); g.fillRect(x + 5, 0, 3, C); } },
    barn() { g.fillStyle = grey(225); g.fillRect(0, 0, C, C); for (let x = 0; x < C; x += C / 10) { g.fillStyle = grey(212 + rnd() * 30); g.fillRect(x + 2, 0, C / 10 - 4, C); g.fillStyle = grey(150); g.fillRect(x, 0, 2, C); } },
  };
  const windowAt = (x0, y0, x1, y1, frame = 245) => {   // fractions of the cell, y from the top
    const X0 = x0 * C, Y0 = y0 * C, W = (x1 - x0) * C, H = (y1 - y0) * C;
    g.fillStyle = grey(frame); g.fillRect(X0 - 5, Y0 - 5, W + 10, H + 10);
    const gr = g.createLinearGradient(X0, Y0, X0 + W, Y0 + H); gr.addColorStop(0, 'rgb(62,80,100)'); gr.addColorStop(0.55, 'rgb(32,42,58)'); gr.addColorStop(1, 'rgb(52,66,84)');
    g.fillStyle = gr; g.fillRect(X0, Y0, W, H);
    g.fillStyle = grey(frame); g.fillRect(X0 + W / 2 - 2, Y0, 4, H); g.fillRect(X0, Y0 + H * 0.4 - 2, W, 4);
    g.fillStyle = grey(170, 0.8); g.fillRect(X0 - 7, Y0 + H + 4, W + 14, 5);   // sill shadow
  };
  // Mediterranean: a tall window, its roller blind (persiana) part way down, a juliet rail
  // (on the ground floor, the window's grille) in wrought iron
  const medWindow = (frame, blind) => {
    const X0 = C * 0.33, X1 = C * 0.67, Y0 = C * 0.1, Y1 = C * 0.8, W = X1 - X0;
    g.fillStyle = grey(frame); g.fillRect(X0 - 7, Y0 - 9, W + 14, Y1 - Y0 + 12);
    const gr = g.createLinearGradient(X0, Y0, X1, Y1); gr.addColorStop(0, 'rgb(58,74,92)'); gr.addColorStop(1, 'rgb(30,38,52)');
    g.fillStyle = gr; g.fillRect(X0, Y0, W, Y1 - Y0);
    g.fillStyle = grey(frame); g.fillRect(X0 + W / 2 - 2, Y0, 4, Y1 - Y0);
    const bl = Y0 + (Y1 - Y0) * blind;              // the blind: slats, a darker bottom rail
    for (let y = Y0; y < bl; y += 6) { g.fillStyle = 'rgb(176,140,96)'; g.fillRect(X0, y, W, 4); g.fillStyle = 'rgb(128,98,64)'; g.fillRect(X0, y + 4, W, 2); }
    g.fillStyle = 'rgb(96,72,48)'; g.fillRect(X0, bl - 3, W, 5);
    g.fillStyle = grey(200); g.fillRect(X0 - 12, Y1 + 2, W + 24, 6);     // the sill
    g.fillStyle = grey(140, 0.6); g.fillRect(X0 - 12, Y1 + 8, W + 24, 4);
    const ry = Y0 + (Y1 - Y0) * 0.62;                // the rail
    g.fillStyle = 'rgb(34,34,34)'; g.fillRect(X0 - 8, ry, W + 16, 4); g.fillRect(X0 - 8, Y1 - 2, W + 16, 3);
    for (let x = X0 - 6; x <= X1 + 6; x += 8) g.fillRect(x, ry, 2, Y1 - ry);
  };
  // North America: white trim, a double-hung sash (two panes over two), dark louvred shutters
  const naWindow = (shutters) => {
    const X0 = C * 0.33, X1 = C * 0.67, Y0 = C * 0.2, Y1 = C * 0.74, W = X1 - X0, H = Y1 - Y0;
    if (shutters) for (const x of [X0 - 10 - C * 0.11, X1 + 10]) {
      g.fillStyle = 'rgb(54,60,50)'; g.fillRect(x, Y0 - 4, C * 0.11, H + 8);
      for (let y = Y0; y < Y1; y += 7) { g.fillStyle = 'rgb(38,42,34)'; g.fillRect(x + 4, y, C * 0.11 - 8, 2); }
    }
    g.fillStyle = grey(250); g.fillRect(X0 - 10, Y0 - 12, W + 20, H + 22);   // trim, a head board on top
    g.fillStyle = grey(250); g.fillRect(X0 - 14, Y0 - 16, W + 28, 6);
    const gr = g.createLinearGradient(X0, Y0, X1, Y1); gr.addColorStop(0, 'rgb(64,82,104)'); gr.addColorStop(1, 'rgb(34,44,60)');
    g.fillStyle = gr; g.fillRect(X0, Y0, W, H);
    g.fillStyle = grey(250); g.fillRect(X0, Y0 + H / 2 - 3, W, 6); g.fillRect(X0 + W / 2 - 2, Y0, 4, H);
    g.fillStyle = grey(150, 0.6); g.fillRect(X0 - 12, Y1 + 10, W + 24, 4);
  };
  // Australia: a wide aluminium-framed sliding window
  const auWindow = () => {
    const X0 = C * 0.2, X1 = C * 0.8, Y0 = C * 0.26, Y1 = C * 0.66, W = X1 - X0, H = Y1 - Y0;
    g.fillStyle = grey(222); g.fillRect(X0 - 6, Y0 - 6, W + 12, H + 12);
    const gr = g.createLinearGradient(X0, Y0, X1, Y1); gr.addColorStop(0, 'rgb(66,84,104)'); gr.addColorStop(1, 'rgb(36,46,62)');
    g.fillStyle = gr; g.fillRect(X0, Y0, W, H);
    g.fillStyle = grey(222); g.fillRect(X0 + W / 2 - 3, Y0, 6, H);
    g.fillStyle = grey(185); g.fillRect(X0 - 10, Y1 + 6, W + 20, 6);
  };
  const regional = (w) => {
    if (region === 'med' && (w === 'plaster' || w === 'stone')) { medWindow(w === 'stone' ? 220 : 248, 0.38); return true; }
    if (region === 'med' && w === 'brick') { medWindow(236, 0.3); return true; }
    if (region === 'na' && w === 'wood') { naWindow(true); return true; }
    if (region === 'na' && (w === 'plaster' || w === 'brick')) { naWindow(w === 'brick'); return true; }
    if (region === 'au' && (w === 'brick' || w === 'plaster')) { auWindow(); return true; }
    return false;
  };
  // the front door: a Mediterranean double door of planks under a stone lintel; a panelled
  // door with a glass fanlight elsewhere
  const medDoor = () => {
    g.fillStyle = grey(205); g.fillRect(C * 0.24, C * 0.1, C * 0.52, C * 0.08);
    g.fillStyle = 'rgb(104,70,44)'; g.fillRect(C * 0.27, C * 0.18, C * 0.46, C * 0.82);
    for (let x = C * 0.27; x < C * 0.73; x += C * 0.046) { g.fillStyle = 'rgb(80,52,32)'; g.fillRect(x, C * 0.18, 2, C * 0.82); }
    g.fillStyle = 'rgb(60,40,26)'; g.fillRect(C * 0.497, C * 0.18, 3, C * 0.82);
    g.fillStyle = 'rgb(40,40,40)'; g.fillRect(C * 0.44, C * 0.56, 6, 6); g.fillRect(C * 0.54, C * 0.56, 6, 6);
  };
  const naDoor = () => {
    g.fillStyle = grey(250); g.fillRect(C * 0.28, C * 0.14, C * 0.44, C * 0.86);
    g.fillStyle = 'rgb(58,74,92)'; g.fillRect(C * 0.32, C * 0.18, C * 0.36, C * 0.08);
    g.fillStyle = 'rgb(122,40,36)'; g.fillRect(C * 0.32, C * 0.28, C * 0.36, C * 0.72);
    g.fillStyle = 'rgb(96,30,28)'; for (const [x, y] of [[0.35, 0.32], [0.51, 0.32], [0.35, 0.62], [0.51, 0.62]]) g.fillRect(C * x, C * y, C * 0.14, C * 0.24);
    g.fillStyle = 'rgb(200,170,90)'; g.fillRect(C * 0.62, C * 0.6, 7, 7);
  };
  WALLS.forEach((w, i) => {
    at(cell.plain(w), () => surface[w]());
    at(cell.window(w), () => {
      surface[w]();
      if (regional(w)) { /* drawn the region's way */ }
      else if (w === 'concrete') windowAt(0.06, 0.3, 0.94, 0.72, 225);
      else if (w === 'glass') { /* the curtain wall is the window */ }
      else if (w === 'metal') windowAt(0.1, 0.12, 0.9, 0.24, 215);
      else if (w !== 'barn') windowAt(0.3, 0.22, 0.7, 0.68, w === 'stone' ? 225 : 245);
    });
    at(cell.door(w), () => {
      surface[w]();
      if (w === 'metal') {                  // roller door
        g.fillStyle = grey(205); g.fillRect(C * 0.1, C * 0.2, C * 0.8, C * 0.8);
        for (let y = C * 0.2; y < C; y += 8) { g.fillStyle = grey(175); g.fillRect(C * 0.1, y, C * 0.8, 2); }
      } else if (w === 'barn') {
        g.fillStyle = grey(170); g.fillRect(C * 0.15, C * 0.15, C * 0.7, C * 0.85);
        g.strokeStyle = grey(235); g.lineWidth = 8; g.beginPath(); g.moveTo(C * 0.15, C * 0.15); g.lineTo(C * 0.85, C); g.moveTo(C * 0.85, C * 0.15); g.lineTo(C * 0.15, C); g.moveTo(C * 0.5, C * 0.15); g.lineTo(C * 0.5, C); g.stroke();
      } else if (w === 'concrete' || w === 'glass') {     // a shop front
        windowAt(0.06, 0.18, 0.94, 1.05, 200);
        g.fillStyle = grey(200); g.fillRect(C * 0.42, C * 0.18, C * 0.16, C * 0.82);
        g.fillStyle = 'rgb(40,54,72)'; g.fillRect(C * 0.44, C * 0.22, C * 0.12, C * 0.78);
      } else if (region === 'med' && w !== 'wood') medDoor();
      else if (region === 'na' && (w === 'wood' || w === 'plaster' || w === 'brick')) naDoor();
      else {
        g.fillStyle = grey(250); g.fillRect(C * 0.3, C * 0.2, C * 0.4, C * 0.8);
        g.fillStyle = 'rgb(92,64,46)'; g.fillRect(C * 0.33, C * 0.23, C * 0.34, C * 0.77);
        g.fillStyle = 'rgb(70,48,34)'; g.fillRect(C * 0.37, C * 0.3, C * 0.11, C * 0.25); g.fillRect(C * 0.52, C * 0.3, C * 0.11, C * 0.25);
        g.fillStyle = grey(210); g.fillRect(C * 0.6, C * 0.6, 8, 8);
      }
    });
  });
  // a shop front: a plinth, big panes with thin frames, the top left plain for the sign
  const shopGlass = (x0, x1) => {
    const X0 = x0 * C, W = (x1 - x0) * C, Y0 = C * 0.16, H = C * 0.74;
    const gr = g.createLinearGradient(X0, Y0, X0 + W, Y0 + H); gr.addColorStop(0, 'rgb(70,90,112)'); gr.addColorStop(0.6, 'rgb(36,48,64)'); gr.addColorStop(1, 'rgb(56,72,92)');
    g.fillStyle = gr; g.fillRect(X0, Y0, W, H);
  };
  at(cell.shopWindow, () => {
    g.fillStyle = grey(205); g.fillRect(0, 0, C, C);
    shopGlass(0.04, 0.96);
    g.fillStyle = grey(190); g.fillRect(0, C * 0.9, C, C * 0.1);          // the plinth
    g.fillStyle = grey(225); g.fillRect(C * 0.5 - 3, C * 0.16, 6, C * 0.74);
  });
  at(cell.shopDoor, () => {
    g.fillStyle = grey(205); g.fillRect(0, 0, C, C);
    shopGlass(0.04, 0.3); shopGlass(0.7, 0.96);
    g.fillStyle = grey(190); g.fillRect(0, C * 0.9, C * 0.32, C * 0.1); g.fillRect(C * 0.68, C * 0.9, C * 0.32, C * 0.1);
    g.fillStyle = grey(225); g.fillRect(C * 0.34, C * 0.16, C * 0.32, C * 0.84);   // the door's frame
    const gr = g.createLinearGradient(0, C * 0.2, C, C); gr.addColorStop(0, 'rgb(64,84,108)'); gr.addColorStop(1, 'rgb(34,46,62)');
    g.fillStyle = gr; g.fillRect(C * 0.37, C * 0.2, C * 0.26, C * 0.78);
    g.fillStyle = grey(200); g.fillRect(C * 0.58, C * 0.55, 6, 22);       // the handle
  });
  const roofs = {
    tiles() { g.fillStyle = grey(200); g.fillRect(0, 0, C, C); const rh = C / 8, tw = C / 10;
      for (let r = 0; r < 8; r++) for (let c = -1; c < 11; c++) { const x = c * tw + (r % 2) * tw / 2; const gr = g.createLinearGradient(x, 0, x + tw, 0);
        const v = 215 + rnd() * 30; gr.addColorStop(0, grey(v - 40)); gr.addColorStop(0.5, grey(v)); gr.addColorStop(1, grey(v - 50)); g.fillStyle = gr; g.fillRect(x, r * rh, tw - 1, rh - 3); } },
    slate() { g.fillStyle = grey(170); g.fillRect(0, 0, C, C); const rh = C / 12, tw = C / 8;
      for (let r = 0; r < 12; r++) for (let c = -1; c < 9; c++) { g.fillStyle = grey(205 + rnd() * 40); g.fillRect(c * tw + (r % 2) * tw / 2 + 1, r * rh + 1, tw - 2, rh - 2); } },
    metal() { g.fillStyle = grey(230); g.fillRect(0, 0, C, C); for (let x = 0; x < C; x += C / 5) { g.fillStyle = grey(180); g.fillRect(x, 0, 4, C); g.fillStyle = grey(250); g.fillRect(x + 4, 0, 3, C); } },
    shingle() { g.fillStyle = grey(180); g.fillRect(0, 0, C, C); const rh = C / 14, tw = C / 9;
      for (let r = 0; r < 14; r++) for (let c = -1; c < 10; c++) { g.fillStyle = grey(190 + rnd() * 55); g.fillRect(c * tw + ((r * 37) % 7) * 4, r * rh, tw - 2, rh - 2); } },
    flat() { noise(220, 40, 2500, 2); },
    thatch() { g.fillStyle = grey(210); g.fillRect(0, 0, C, C); for (let i = 0; i < 1600; i++) { g.fillStyle = grey(170 + rnd() * 80, 0.7); g.fillRect(rnd() * C, rnd() * C, 2, 10 + rnd() * 20); } },
    glass() { g.fillStyle = grey(225); g.fillRect(0, 0, C, C); g.fillStyle = grey(140); for (let x = 0; x < C; x += C / 4) g.fillRect(x, 0, 5, C); g.fillRect(0, 0, C, 5); },
    copper() { noise(225, 30, 1200, 3); for (let x = 0; x < C; x += C / 6) { g.fillStyle = grey(190); g.fillRect(x, 0, 3, C); } },
  };
  ROOFS.forEach((r) => at(cell.roof(r), () => roofs[r]()));
}

// A roof's colour from the aerial picture: px, RGBA pixels W wide and H high (top row first);
// pts, the footprint in those pixels. Samples the footprint shrunk towards its middle (aerial
// pictures and map outlines are a metre or two apart), drops trees over the roof, shadow and
// the darker third (the shaded slope), and returns the median as linear RGB; null when too
// little of the roof is in the picture or too little of it looks like roof.
export const ROOF_SATURATION = 1.22;
export function sampleRoof(px, W, H, pts, inset = 0.5) {
  if (!pts || pts.length < 3) return null;
  let cx = 0, cy = 0;
  for (const [x, y] of pts) { cx += x; cy += y; }
  cx /= pts.length; cy /= pts.length;
  const inner = pts.map(([x, y]) => [cx + (x - cx) * inset, cy + (y - cy) * inset]);
  const inside = (poly, x, y) => {
    let c = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi, yi] = poly[i], [xj, yj] = poly[j];
      if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) c = !c;
    }
    return c;
  };
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [x, y] of inner) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
  x0 = Math.floor(x0); y0 = Math.floor(y0); x1 = Math.ceil(x1); y1 = Math.ceil(y1);
  const step = Math.max(1, Math.ceil(Math.sqrt((x1 - x0 + 1) * (y1 - y0 + 1) / 400)));   // at most ~400 samples
  const S = [];
  let want = 0, seen = 0;
  for (let y = y0; y <= y1; y += step) for (let x = x0; x <= x1; x += step) {
    const sx = x + 0.5, sy = y + 0.5;
    if (!inside(inner, sx, sy) || !inside(pts, sx, sy)) continue;
    want++;
    if (x < 0 || y < 0 || x >= W || y >= H) continue;                    // off the picture
    seen++;
    const k = (y * W + x) * 4, r = px[k], g = px[k + 1], b = px[k + 2];
    const lum = 0.3 * r + 0.59 * g + 0.11 * b;
    if (lum < 28) continue;                                               // deep shadow
    if (g > r * 1.03 && g > b * 1.05 && g - Math.min(r, b) > 8) continue;  // trees, lawn
    S.push([lum, r, g, b]);
  }
  if (seen < 0.8 * want || S.length < 4 || S.length < 0.5 * seen) return null;
  S.sort((p, q) => p[0] - q[0]);
  const lit = S.slice(Math.floor(S.length / 3));
  const med = (c) => { const a = lit.map((v) => v[c]).sort((p, q) => p - q); return a[a.length >> 1]; };
  // aerial pictures are hazy: as much more saturation as the ground gets (world.js GRADE_GLSL)
  const rgb = [med(1), med(2), med(3)], l = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2];
  return hexRgb('#' + rgb.map((v) => Math.round(Math.min(255, Math.max(0, l + (v - l) * ROOF_SATURATION))).toString(16).padStart(2, '0')).join(''));
}

// The atlas's pixels for the texture: rgba (a canvas's ImageData, top row first) with the
// glass marked in alpha (0: glass; the window panes are the only blue-tinted greys), rows
// bottom first (the texture is uploaded unflipped). Alpha keeps how much of a texel is glass
// exactly through the mipmaps, whatever its brightness.
export function atlasPixels(rgba, w, h) {
  const out = new Uint8Array(w * h * 4);
  for (let y = 0; y < h; y++) {
    const src = y * w * 4, dst = (h - 1 - y) * w * 4;
    for (let x = 0; x < w * 4; x += 4) {
      const r = rgba[src + x], g = rgba[src + x + 1], b = rgba[src + x + 2];
      out[dst + x] = r; out[dst + x + 1] = g; out[dst + x + 2] = b;
      out[dst + x + 3] = 255 - Math.round(255 * Math.min(1, Math.max(0, (b - r - 4) / 12)));
    }
  }
  return out;
}

// The atlas lookup in the facade shader: uv repeats inside the cell given by `atile`, with
// gradients from the unwrapped uv (no seams at the cell's edges). Shared with world.js.
// The glass is the atlas's alpha (atlasPixels): the lookup keeps how much of a texel is glass
// (bGlass), and `light` (with BUILDING_GLASS defined) mixes the sky into it, reflected about the wall (Fresnel: more
// at a glancing angle), with the sun's glint. `occlusion` darkens the foot of a wall and the
// band under its eaves (vOccl: metres above the foot, below the eaves).
export const ATLAS_GLSL = {
  vertexHead: 'attribute float atile;\nattribute vec2 occl;\nvarying float vTile;\nvarying vec2 vBUv;\nvarying vec2 vOccl;',
  vertexBody: 'vTile = atile; vBUv = uv; vOccl = occl;',
  fragmentHead: `varying float vTile;
varying vec2 vBUv;
varying vec2 vOccl;
uniform vec3 bSkyTop;
uniform vec3 bSkyHorizon;
uniform vec3 bSunDir;
uniform vec3 bSunColor;
float bGlass;`,
  fragment: `
  bGlass = 0.0;
#ifdef USE_MAP
  if (vTile >= 0.0) {
    const vec2 GRID = vec2(${ATLAS.cols}.0, ${ATLAS.rows}.0);
    const float PAD = 0.02;
    vec2 cellXY = vec2(mod(vTile, GRID.x), GRID.y - 1.0 - floor(vTile / GRID.x));
    vec2 k = (1.0 - 2.0 * PAD) / GRID;
    vec2 auv = (cellXY + PAD) / GRID + fract(vBUv) * k;
    vec4 tx = textureGrad(map, auv, dFdx(vBUv) * k, dFdy(vBUv) * k);
    bGlass = 1.0 - tx.a;
    diffuseColor.rgb *= tx.rgb;
  }
#endif
  diffuseColor.rgb *= (0.6 + 0.4 * smoothstep(0.0, 1.6, vOccl.x)) * (0.74 + 0.26 * smoothstep(0.0, 0.9, vOccl.y));`,
  light: `
#ifdef BUILDING_GLASS
  if (bGlass > 0.0) {
    vec3 bV = normalize(vViewPosition);
    vec3 bN = normalize(normal);
    vec3 bR = inverseTransformDirection(reflect(-bV, bN), viewMatrix);
    float bF = 0.04 + 0.96 * pow(1.0 - clamp(dot(bN, bV), 0.0, 1.0), 5.0);
    vec3 bSky = mix(bSkyHorizon * 0.3, mix(bSkyHorizon, bSkyTop, smoothstep(0.0, 0.45, bR.y)), smoothstep(-0.04, 0.04, bR.y));
    bSky += bSunColor * pow(max(dot(bR, bSunDir), 0.0), 300.0) * 3.0;
    outgoingLight = mix(outgoingLight, bSky, bGlass * clamp(0.22 + bF, 0.0, 0.85));
  }
#endif
`,
};
