// Cars parked along the side streets in towns (side-roads.js SideRoads; roadside.js townCells):
// in slots one car long at both kerbs of a paved street, some empty, none near a junction nor
// on the ridden road's corner. No three.js here: plain arrays (tests/js/cars.test.mjs).

import { meshBuilder } from './mesh-build.js';

export const CAR_LEN = 4.4, CAR_WIDTH = 1.8;
const SLOT = 6.2;            // m of kerb per car (with the gap to the next)
const FULL = 0.7;            // share of the slots taken (town kerbs are mostly full)
const JUNCTION = 9;          // m kept clear of the ridden road's edge (side streets)
const CROSSING = 8;          // m along the road kept clear each side of a marked crossing
const REACH = 5.2;           // m along the kerb past the car's middle that no other road may cross
const PAVED = new Set([0, 1]);     // SIDE_LOOKS: painted, plain (not gravel nor paths)
// what colours cars are (white, black, greys and silver most; some blue, red, others)
export const CAR_COLOURS = [0xe8e8e6, 0xe8e8e6, 0x1c1d20, 0x1c1d20, 0x8a8d91, 0xb6b9bc, 0xb6b9bc,
  0x5a5e63, 0x2b4a7a, 0x8c1c1c, 0x2f4f3c, 0x9a8a6a];

// Whether no other road (side: SideRoads; skip: the street's own index) crosses the kerb line
// at the car or within a car length of it: a junction. Roads running alongside, such as a
// path by the kerb, cross the line nowhere and leave the place clear.
function kerbClear(side, x, z, ux, uz, skip = -1) {
  if (!side) return true;
  for (const t of [-REACH, -REACH / 2, 0, REACH / 2, REACH]) if (side.edgeDist(x + ux * t, z + uz * t, 2, skip) < 0.3) return false;
  return true;
}

// side: a SideRoads; town: { has(x, z) }; ridden(x, z): m to the ridden road's edge (Infinity
// far off); rand: () => 0..1; max: at most this many. Returns [[x, z, yaw, colourIndex], ...].
export function parkedCars(side, town, ridden, rand = Math.random, max = 20000) {
  const out = [];
  if (!side || !town) return out;
  side.roads.forEach((r, k) => {
    if (!PAVED.has(r.look) || r.half < 2.4) return;
    if (r.look === 0 && r.half > 4) return;        // a wide road with lines: a through road, no parking
    const both = r.half >= 3.2;                    // narrow: one side only
    const off = r.half - CAR_WIDTH / 2 - 0.25;     // the car's centre from the street's middle
    let carry = SLOT / 2;
    for (let i = 0; i < r.n - 1; i++) {
      const ax = r.x[i], az = r.z[i], dx = r.x[i + 1] - ax, dz = r.z[i + 1] - az, L = Math.hypot(dx, dz);
      if (!(L > 0)) continue;
      const ux = dx / L, uz = dz / L;
      for (let s = carry; s < L; s += SLOT) {
        const cx = ax + ux * s, cz = az + uz * s;
        if (!town.has(cx, cz)) continue;
        for (const sideSign of both ? [1, -1] : [1]) {
          if (rand() > FULL) continue;
          const x = cx - uz * off * sideSign, z = cz + ux * off * sideSign;
          if (!kerbClear(side, x, z, ux, uz, k)) continue;     // clear of junctions
          if (ridden(x, z) < JUNCTION) continue;
          const yaw = Math.atan2(ux, uz) + (sideSign < 0 ? Math.PI : 0) + (rand() - 0.5) * 0.06;
          out.push([x, z, yaw, Math.floor(rand() * CAR_COLOURS.length)]);
        }
      }
      carry = ((carry - L) % SLOT + SLOT) % SLOT;
    }
  });
  if (out.length > max) out.length = max;
  return out;
}

// Cars at the kerbs of the ridden road in towns, where it is wide enough to park on and keep
// the riders' lanes clear (half-width 4 m or more: a car from 2.1 m off the middle): not on bridges nor in tunnels, not within
// 30 m of the start or the finish, nor at a side road's junction. geo: { n, x, z, d, half,
// bridge, tunnel, length, y }; crossings: the marked crossings' distances along it. As parkedCars, each with the road's height and its slope along
// the car's heading: [x, z, yaw, colourIndex, y, slope].
export const RIDDEN_HALF = 4;
export function parkedOnRoute(geo, side, town, rand = Math.random, max = 20000, crossings = []) {
  const out = [];
  if (!geo || !town) return out;
  const off = (i) => geo.half[i] - CAR_WIDTH / 2 - 0.25;
  let carry = SLOT / 2;
  for (let i = 0; i < geo.n - 1 && out.length < max; i++) {
    const ax = geo.x[i], az = geo.z[i], dx = geo.x[i + 1] - ax, dz = geo.z[i + 1] - az, L = Math.hypot(dx, dz);
    if (!(L > 0)) continue;
    const ux = dx / L, uz = dz / L;
    const ok = geo.half[i] >= RIDDEN_HALF && !geo.bridge[i] && !geo.bridge[i + 1] && !geo.tunnel[i] && !geo.tunnel[i + 1];
    for (let s = carry; ok && s < L; s += SLOT) {
      const d = geo.d[i] + (geo.d[i + 1] - geo.d[i]) * s / L, y = geo.y[i] + (geo.y[i + 1] - geo.y[i]) * s / L;
      if (d < 30 || d > geo.length - 30) continue;
      if (crossings.some((c) => Math.abs(c - d) < CROSSING)) continue;     // the zebra and its approach
      const cx = ax + ux * s, cz = az + uz * s;
      if (!town.has(cx, cz)) continue;
      for (const sideSign of [1, -1]) {
        if (rand() > FULL) continue;
        const x = cx - uz * off(i) * sideSign, z = cz + ux * off(i) * sideSign;
        if (!kerbClear(side, x, z, ux, uz)) continue;
        const yaw = Math.atan2(ux, uz) + (sideSign < 0 ? Math.PI : 0) + (rand() - 0.5) * 0.04;
        // on the road's own surface (the ground beside a road can lie below it), level across
        out.push([x, z, yaw, Math.floor(rand() * CAR_COLOURS.length), y, (geo.y[i + 1] - geo.y[i]) / L * sideSign]);
      }
    }
    carry = ((carry - L) % SLOT + SLOT) % SLOT;
  }
  return out;
}

// A car as triangles for one merged mesh, front at -z, wheels on y = 0:
// - the body lofted through cross-sections: a short nose, the bonnet rising to the windscreen,
//   the boot, the lower edges and the shoulders rounded off;
// - the glasshouse on it: raked windscreen and rear window, side windows, the roof in the paint;
// - four round wheels (a dark tyre, the rim lighter toward the hub);
// - headlights and grille at the front, red lights at the back.
// hi: all of it (~224 triangles); lo: a plainer body and the glasshouse (~34), for the far cars.
// Each { pos, col, paint } per vertex: paint 1 takes the car's colour (times col), 0 keeps col.
const GLASS = [0.05, 0.065, 0.08], TYRE = [0.035, 0.035, 0.04], RIM = [0.42, 0.44, 0.47], RIM_HUB = [0.22, 0.23, 0.25];
const HEAD = [0.95, 0.93, 0.82], TAIL = [0.62, 0.03, 0.03], GRILLE = [0.05, 0.05, 0.055];

// The body types, all one shape with the same triangles in the same order (world.js draws one
// mesh and moves each car's vertices to its type's): for each, the body [z, half width, bottom,
// belt line] from the nose to the tail, the glasshouse [z, half width at the belt, at the top,
// top], the wheels' radius, and where the lights are (front and back faces, light heights).
export const CAR_TYPES = {
  saloon: {
    body: [[-2.2, 0.78, 0.33, 0.74], [-2.06, 0.88, 0.31, 0.84], [-0.95, 0.9, 0.31, 0.95], [1.95, 0.9, 0.31, 0.98], [2.2, 0.82, 0.35, 0.9]],
    glass: [[-0.95, 0.84, 0.82, 0.965], [-0.12, 0.83, 0.7, 1.45], [0.95, 0.83, 0.7, 1.45], [1.75, 0.84, 0.8, 0.99]],
    wheel: 0.32, head: 0.57, tail: 0.7,
  },
  hatchback: {     // shorter, the tailgate nearly upright
    body: [[-2.0, 0.78, 0.33, 0.74], [-1.86, 0.87, 0.31, 0.84], [-0.8, 0.88, 0.31, 0.95], [1.75, 0.88, 0.31, 1.0], [1.95, 0.84, 0.33, 0.98]],
    glass: [[-0.8, 0.82, 0.8, 0.965], [0.0, 0.82, 0.7, 1.48], [1.25, 0.82, 0.7, 1.48], [1.9, 0.83, 0.74, 1.0]],
    wheel: 0.31, head: 0.57, tail: 0.74,
  },
  suv: {           // taller, higher off the ground, bigger wheels
    body: [[-2.25, 0.82, 0.47, 0.9], [-2.1, 0.92, 0.45, 1.0], [-1.0, 0.93, 0.45, 1.08], [2.0, 0.93, 0.45, 1.1], [2.25, 0.88, 0.47, 1.06]],
    glass: [[-1.0, 0.88, 0.86, 1.095], [-0.25, 0.87, 0.78, 1.72], [1.7, 0.87, 0.78, 1.72], [2.15, 0.88, 0.82, 1.12]],
    wheel: 0.37, head: 0.74, tail: 0.86,
  },
  van: {           // a small van or people carrier: a short bonnet, a tall box, the back upright
    body: [[-2.25, 0.84, 0.4, 0.85], [-2.1, 0.92, 0.38, 0.95], [-1.45, 0.93, 0.38, 1.05], [2.15, 0.93, 0.38, 1.08], [2.25, 0.92, 0.4, 1.06]],
    glass: [[-1.45, 0.89, 0.87, 1.07], [-0.75, 0.9, 0.84, 1.9], [2.15, 0.92, 0.88, 1.9], [2.25, 0.92, 0.9, 1.1]],
    wheel: 0.33, head: 0.62, tail: 0.82,
  },
};
export const CAR_TYPE_NAMES = Object.keys(CAR_TYPES);
const RIM_K = 0.62, WHEEL_X = 0.8, WHEEL_Z = 1.35;

// What a car is, from where it is (parked) or its number (traffic): saloons and hatchbacks most,
// some SUVs, a few vans. An index in CAR_TYPE_NAMES.
export function carTypeOf(seed) {
  const h = ((Math.imul(Math.floor(seed * 1000) | 0, 2654435761) >>> 0) % 1000) / 1000;
  return h < 0.36 ? 0 : h < 0.72 ? 1 : h < 0.9 ? 2 : 3;
}

function bodyRing([z, w, y0, yb], round) {
  const pts = round
    ? [[-w * 0.9, y0], [-w, y0 + 0.1], [-w, yb - 0.07], [-w * 0.94, yb], [w * 0.94, yb], [w, yb - 0.07], [w, y0 + 0.1], [w * 0.9, y0]]
    : [[-w, y0], [-w, yb], [w, yb], [w, y0]];
  return pts.map(([x, y]) => [x, y, z]);
}

function addBody(b, T, round) {
  const B = T.body, secs = round ? B : [B[0], B[2], B[4]];
  const rings = secs.map((s) => bodyRing(s, round));
  b.loft(rings, () => [[1, 1, 1], 1], (q) => [0, 0.6, q[2]]);
  b.cap(rings[0], [1, 1, 1], 1, [0, 0.6, -1]);
  b.cap(rings[rings.length - 1], [1, 1, 1], 1, [0, 0.6, 1]);
  const rings2 = T.glass.map(([z, wb, wt, yt]) => {
    const yb = B[2][3] + (B[3][3] - B[2][3]) * (z - B[2][0]) / (B[3][0] - B[2][0]);
    return [[-wb, yb, z], [-wt, yt, z], [wt, yt, z], [wb, yb, z]];
  });
  b.loft(rings2, (s, e) => (s === 1 && e === 1 ? [[1, 1, 1], 1] : [GLASS, 0]), (q) => [0, 1.1, q[2]]);
}

// a light on an end face (z), facing out of the car
function light(b, x0, x1, y0, y1, z, rgb) {
  const a = [x0, y0, z], c = [x1, y1, z], ref = [0, 0.6, 0];
  b.tri(a, [x1, y0, z], c, rgb, 0, ref); b.tri(a, c, [x0, y1, z], rgb, 0, ref);
}

function buildCar(T, flips) {
  const hi = meshBuilder(flips?.hi), lo = meshBuilder(flips?.lo), R = T.wheel, RIM_R = R * RIM_K;
  addBody(hi, T, true); addBody(lo, T, false);
  // wheels: octagons across the car: the tread where it shows below the body (the upper half is
  // inside it) and the outer face, a dark tyre ring round a lighter rim
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    const cz = sz * WHEEL_Z, xi = sx * (WHEEL_X - 0.1), xo = sx * (WHEEL_X + 0.11);
    const pt = (k, x, r = R) => [x, R - r * Math.cos(k * Math.PI / 4), cz + r * Math.sin(k * Math.PI / 4)];
    const out = [sx * 0.4, R, cz];
    for (let k = 0; k < 8; k++) {
      if (k <= 1 || k >= 6) {
        const a = pt(k, xi), b2 = pt(k + 1, xi), c = pt(k + 1, xo), d = pt(k, xo), ref = [a[0], R, cz];
        hi.tri(a, b2, c, TYRE, 0, ref); hi.tri(a, c, d, TYRE, 0, ref);
      }
      const o0 = pt(k, xo), o1 = pt(k + 1, xo), i0 = pt(k, xo + sx * 0.005, RIM_R), i1 = pt(k + 1, xo + sx * 0.005, RIM_R);
      hi.tri(o0, o1, i1, TYRE, 0, out); hi.tri(o0, i1, i0, TYRE, 0, out);
      hi.tri([xo + sx * 0.005, R, cz], i0, i1, RIM_HUB, 0, out, RIM, RIM);
    }
  }
  // lights and grille on the end faces, a few mm proud of them
  const zf = T.body[0][0] - 0.005, zb = T.body[4][0] + 0.005;
  for (const sx of [-1, 1]) {
    light(hi, sx * 0.42, sx * 0.7, T.head, T.head + 0.1, zf, HEAD);
    light(hi, sx * 0.5, sx * 0.76, T.tail, T.tail + 0.1, zb, TAIL);
  }
  light(hi, -0.36, 0.36, T.head - 0.13, T.head + 0.01, zf, GRILLE);
  return { hi: hi.out(), lo: lo.out() };
}

// A car of each type, front at -z, wheels on y = 0; hi: all of it (~224 triangles), lo: a plainer
// body and the glasshouse (34), for far cars. { hi, lo } of { pos, col, paint } for the saloon,
// with posTypes: [positions of each other type, in CAR_TYPE_NAMES order after the saloon].
export function carMesh() {
  const types = CAR_TYPE_NAMES.map((k) => CAR_TYPES[k]);
  const base = buildCar(types[0]);
  const rest = types.slice(1).map((T) => buildCar(T, { hi: base.hi.flips, lo: base.lo.flips }));
  for (const k of ['hi', 'lo']) base[k].posTypes = rest.map((r) => r[k].pos);
  return base;
}
