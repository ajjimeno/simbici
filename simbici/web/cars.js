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

// A car: body, cabin with its windows, four tyres, as boxes for one merged mesh. Returns
// [{ size: [w, h, l], at: [x, y, z], shade }]: shade 1 takes the car's colour, below dark.
export function carParts() {
  const W = CAR_WIDTH, L = CAR_LEN;
  const parts = [
    { size: [W, 0.62, L], at: [0, 0.62, 0], shade: 1 },                    // body, 0.31..0.93 m
    { size: [W * 0.86, 0.5, L * 0.5], at: [0, 1.17, -0.15], shade: 0.16 },  // cabin: glass
    { size: [W * 0.84, 0.05, L * 0.46], at: [0, 1.44, -0.15], shade: 1 },   // its roof
  ];
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) parts.push({ size: [0.24, 0.62, 0.62], at: [sx * (W / 2 - 0.14), 0.31, sz * (L / 2 - 0.85)], shade: 0.08 });
  return parts;
}
