// Cars parked along the side streets in towns (side-roads.js SideRoads; roadside.js townCells):
// in slots one car long at both kerbs of a paved street, some empty, none near a junction nor
// on the ridden road's corner. No three.js here: plain arrays (tests/js/cars.test.mjs).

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

function meshBuilder() {
  const pos = [], col = [], paint = [];
  // a triangle facing away from ref (a point inside the part it belongs to)
  const tri = (a, b, c, rgb, p, ref, rgbB = rgb, rgbC = rgb) => {
    const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
    const n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
    const o = [(a[0] + b[0] + c[0]) / 3 - ref[0], (a[1] + b[1] + c[1]) / 3 - ref[1], (a[2] + b[2] + c[2]) / 3 - ref[2]];
    if (n[0] * o[0] + n[1] * o[1] + n[2] * o[2] < 0) { [b, c] = [c, b]; [rgbB, rgbC] = [rgbC, rgbB]; }
    pos.push(...a, ...b, ...c); col.push(...rgb, ...rgbB, ...rgbC); paint.push(p, p, p);
  };
  // sections: rings of [x, y, z] with the same count; edges i..i+1 (closed: the last to the first
  // too); look(seg, edge) -> [rgb, paint]; refY: the height of the part's axis
  const loft = (rings, look, refY, closed = false) => {
    for (let s = 0; s + 1 < rings.length; s++) {
      const A = rings[s], B = rings[s + 1], m = A.length;
      for (let e = 0; e < (closed ? m : m - 1); e++) {
        const [rgb, p] = look(s, e), a = A[e], b = A[(e + 1) % m], c = B[(e + 1) % m], d = B[e];
        const ref = [0, refY, (a[2] + b[2] + c[2] + d[2]) / 4];
        tri(a, b, c, rgb, p, ref); tri(a, c, d, rgb, p, ref);
      }
    }
  };
  // a flat convex polygon as a fan, facing away from ref
  const cap = (ring, rgb, p, ref) => { for (let i = 1; i + 1 < ring.length; i++) tri(ring[0], ring[i], ring[i + 1], rgb, p, ref); };
  const quad = (x0, x1, y0, y1, z, rgb, side) => {     // a light on the end face (side -1 front)
    const a = [x0, y0, z], b = [x1, y0, z], c = [x1, y1, z], d = [x0, y1, z], ref = [0, 0.6, 0];
    tri(a, b, c, rgb, 0, ref); tri(a, c, d, rgb, 0, ref);
  };
  return { tri, loft, cap, quad, out: () => ({ pos: new Float32Array(pos), col: new Float32Array(col), paint: new Float32Array(paint) }) };
}

// the body: [z, half width, bottom, belt line] from the nose to the tail
const BODY = [[-2.2, 0.78, 0.33, 0.74], [-2.06, 0.88, 0.31, 0.84], [-0.95, 0.9, 0.31, 0.95], [1.95, 0.9, 0.31, 0.98], [2.2, 0.82, 0.35, 0.9]];
// the glasshouse: [z, half width at the belt, at the top, top]
const GLASSHOUSE = [[-0.95, 0.84, 0.82, 0.965], [-0.12, 0.83, 0.7, 1.45], [0.95, 0.83, 0.7, 1.45], [1.75, 0.84, 0.8, 0.99]];
const RIM_R = 0.2, WHEEL_R = 0.32, WHEEL_X = 0.8, WHEEL_Z = 1.35;

function bodyRing([z, w, y0, yb], round) {
  const pts = round
    ? [[-w * 0.9, y0], [-w, y0 + 0.1], [-w, yb - 0.07], [-w * 0.94, yb], [w * 0.94, yb], [w, yb - 0.07], [w, y0 + 0.1], [w * 0.9, y0]]
    : [[-w, y0], [-w, yb], [w, yb], [w, y0]];
  return pts.map(([x, y]) => [x, y, z]);
}

function addBody(b, round) {
  const secs = round ? BODY : [BODY[0], BODY[2], BODY[4]];
  const rings = secs.map((s) => bodyRing(s, round));
  b.loft(rings, () => [[1, 1, 1], 1], 0.6);
  b.cap(rings[0], [1, 1, 1], 1, [0, 0.6, -1]);
  b.cap(rings[rings.length - 1], [1, 1, 1], 1, [0, 0.6, 1]);
  const rings2 = GLASSHOUSE.map(([z, wb, wt, yt]) => {
    const yb = BODY[2][3] + (BODY[3][3] - BODY[2][3]) * (z - BODY[2][0]) / (BODY[3][0] - BODY[2][0]);
    return [[-wb, yb, z], [-wt, yt, z], [wt, yt, z], [wb, yb, z]];
  });
  b.loft(rings2, (s, e) => (s === 1 && e === 1 ? [[1, 1, 1], 1] : [GLASS, 0]), 1.0);
}

export function carMesh() {
  const hi = meshBuilder(), lo = meshBuilder();
  addBody(hi, true); addBody(lo, false);
  // wheels: octagons across the car: the tread where it shows below the body (the upper half is
  // inside it) and the outer face, a dark tyre ring round a lighter rim
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    const cz = sz * WHEEL_Z, xi = sx * (WHEEL_X - 0.1), xo = sx * (WHEEL_X + 0.11);
    const pt = (k, x, r = WHEEL_R) => [x, WHEEL_R - r * Math.cos(k * Math.PI / 4), cz + r * Math.sin(k * Math.PI / 4)];
    const out = [sx * 0.4, WHEEL_R, cz];
    for (let k = 0; k < 8; k++) {
      if (k <= 1 || k >= 6) {
        const a = pt(k, xi), b2 = pt(k + 1, xi), c = pt(k + 1, xo), d = pt(k, xo), ref = [a[0], WHEEL_R, cz];
        hi.tri(a, b2, c, TYRE, 0, ref); hi.tri(a, c, d, TYRE, 0, ref);
      }
      const o0 = pt(k, xo), o1 = pt(k + 1, xo), i0 = pt(k, xo + sx * 0.005, RIM_R), i1 = pt(k + 1, xo + sx * 0.005, RIM_R);
      hi.tri(o0, o1, i1, TYRE, 0, out); hi.tri(o0, i1, i0, TYRE, 0, out);
      hi.tri([xo + sx * 0.005, WHEEL_R, cz], i0, i1, RIM_HUB, 0, out, RIM, RIM);
    }
  }
  // lights and grille on the end faces, a few mm proud of them
  for (const sx of [-1, 1]) {
    hi.quad(sx * 0.42, sx * 0.7, 0.57, 0.67, -2.205, HEAD);
    hi.quad(sx * 0.5, sx * 0.76, 0.7, 0.8, 2.205, TAIL);
  }
  hi.quad(-0.36, 0.36, 0.44, 0.58, -2.205, GRILLE);
  return { hi: hi.out(), lo: lo.out() };
}
