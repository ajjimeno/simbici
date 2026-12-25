// People on the town's pavements beside the road ridden (world.js pavementWidths): some
// standing, facing the road, most walking up and down their stretch of pavement. Where they
// are at a time comes from their stretch, speed and phase alone, so nothing is kept per frame
// and a place looks the same each time it is passed. No three.js here (tests/js/people.test.mjs).

const SPACING = 12;          // m of pavement per person (a side), on average
const WALKING = 0.6;         // share walking
export const SHIRTS = [0x2b4a7a, 0x8c1c1c, 0xe8e8e6, 0x1c1d20, 0x6b8e5a, 0xc89b3c, 0x5a5e63, 0x7a4b8c, 0x3c7a8c, 0xd8c8a8, 0xb34a3c, 0x2f3f2f];
export const TROUSERS = [0x1c2433, 0x1c1d20, 0x3a3f47, 0x2b3a55, 0x6b5e4a, 0xb8a888, 0x4a4a4a];
export const SKIN = [0xf0d0b8, 0xe0b898, 0xc89878, 0xa87858, 0x7a5038, 0x5a3a28];

// geo: { n, d, length }; pave: { left, right } (m of pavement at each point; world.js
// pavementWidths); town: (i) => whether point i is in a town. Returns people
// [{ side: 1 left / -1 right, a, b (their stretch, m along the route), d (standing) or speed
// and phase (walking), f (0..1 across the pavement), shirt, trousers, skin, turn (radians) }].
export function pavementPeople(geo, pave, town, rand = Math.random) {
  const out = [];
  for (const [side, w] of [[1, pave.left], [-1, pave.right]]) {
    if (!w) continue;
    for (let i = 0; i < geo.n;) {
      if (!(w[i] > 0)) { i++; continue; }
      let j = i;
      while (j + 1 < geo.n && w[j + 1] > 0) j++;
      // (clear of the ride's first and last 20 m: the start and finish arches)
      const a = Math.max(geo.d[i], 20), b = Math.min(geo.d[j], geo.length - 20), L = b - a;
      // in the town's stretches only
      if (L >= 15 && town(Math.floor((i + j) / 2))) {
        const n = Math.floor(L / SPACING + rand());
        for (let k = 0; k < n; k++) {
          const p = { side, a, b, f: 0.25 + 0.5 * rand(), shirt: Math.floor(rand() * SHIRTS.length),
            trousers: Math.floor(rand() * TROUSERS.length), skin: Math.floor(rand() * SKIN.length) };
          if (rand() < WALKING) { p.speed = 1.1 + 0.5 * rand(); p.phase = rand() * 2 * L; }
          else { p.d = a + rand() * L; p.turn = (rand() - 0.5) * 1.2; }
          out.push(p);
        }
      }
      i = j + 1;
    }
  }
  return out;
}

// Where a person is at time t (s): { d, dir: +1 along the route, -1 back, 0 standing }. Walkers
// go to the end of their stretch and back.
export function personAt(p, t) {
  if (p.speed === undefined) return { d: p.d, dir: 0 };
  const L = p.b - p.a, s = ((p.phase + p.speed * t) % (2 * L) + 2 * L) % (2 * L);
  return s < L ? { d: p.a + s, dir: 1 } : { d: p.b - (s - L), dir: -1 };
}

// A person (1.72 m) as boxes: the body (torso and arms, in the shirt's colour), the head, and
// one leg (drawn twice, swung about the hip). [{ size: [w, h, d], at: [x, y, z] }]
export const PERSON = {
  body: [{ size: [0.4, 0.58, 0.22], at: [0, 1.17, 0] }, { size: [0.09, 0.56, 0.1], at: [-0.25, 1.13, 0] }, { size: [0.09, 0.56, 0.1], at: [0.25, 1.13, 0] }],
  head: [{ size: [0.19, 0.23, 0.21], at: [0, 1.6, 0] }],
  leg: [{ size: [0.14, 0.86, 0.15], at: [0, -0.43, 0] }],     // from the hip (its origin) down
  hip: 0.88, legApart: 0.1,
};
