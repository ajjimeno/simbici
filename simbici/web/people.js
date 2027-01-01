// People on the town's pavements beside the road ridden (world.js pavementWidths): some
// standing, facing the road, most walking up and down their stretch of pavement. Where they
// are at a time comes from their stretch, speed and phase alone, so nothing is kept per frame
// and a place looks the same each time it is passed. No three.js here (tests/js/people.test.mjs).

import { meshBuilder, yRing } from './mesh-build.js';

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

// Spectators near the top of each signed climb (climb-signs.js top signs: { d, category }):
// standing a step or two off the road on both sides, close together just below the line and
// thinning out down the last FAN_M metres, a few just over it. More of them on the bigger
// climbs. Each { fan: true, side, d, off (m beyond the road's edge), turn, cheer (a phase) }
// and the colours of a pavement person (a: d, which buildOf draws their size from).
const FAN_M = 300;
export function summitFans(tops, length, rand = Math.random) {
  const out = [];
  for (const s of tops || []) {
    const c = String(s.category || ''), size = /HC/i.test(c) ? 1.6 : ({ 1: 1.3, 2: 1, 3: 0.7, 4: 0.5 })[(c.match(/[1-4]/) || [])[0]] || 0.5;
    for (const side of [1, -1]) {
      // x: metres below the top (negative: past it); 2.5 m apart at the top, ~25 m at FAN_M
      for (let x = -25 + 8 * rand(); x < FAN_M;) {
        const d = s.d - x;
        if (d > 20 && d < length - 20 && Math.abs(x) > 5) {       // (clear of the KOM plate and line)
          out.push({ fan: true, side, d, a: d, off: 0.6 + 1.8 * rand(), turn: (rand() - 0.5) * 0.8, cheer: rand() * 6.283,
            shirt: Math.floor(rand() * SHIRTS.length), trousers: Math.floor(rand() * TROUSERS.length), skin: Math.floor(rand() * SKIN.length) });
        }
        x += (2.5 + 22 * Math.max(0, x / FAN_M) ** 1.5) * (0.5 + rand()) / size;
      }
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

// A person (1.75 m) in four parts, each one merged mesh drawn per person (world.js
// updatePeople), facing +z with the feet at y = 0:
// - body: the torso, tapering from the shoulders to the waist and out to the hips (shirt);
// - head: the neck, the head with the jaw narrower than the skull, the hair on top and at the
//   back (skin; the hair in the person's hair colour, the tone);
// - leg: thigh to knee to ankle from the hip (its origin) down, a shoe at the foot (trousers;
//   the shoe dark), drawn twice and swung about the hip;
// - arm: from the shoulder (its origin) down to the wrist, the hand at its end (shirt; the hand
//   in the person's skin, the tone), drawn twice and swung opposite the legs.
// Each { pos, col, paint } (mesh-build.js); paint -1: the instance's tone (world.js).
export const PERSON = { hip: 0.88, legApart: 0.09, shoulder: 1.42, armApart: 0.215 };
const SHOE = [0.05, 0.05, 0.055], WHITE = [1, 1, 1], TONE = -1;
// hair: black, dark brown, brown, light brown, blond, grey
export const HAIRS = [0x16120f, 0x2e1f16, 0x4a3221, 0x7a5a3a, 0xc8a66a, 0x9a9894];
// a person's hair colour (an index in HAIRS), from what they already have (no new random draw:
// the same people stand in the same places); darker skins, dark hair
export const hairOf = (p) => (p.skin >= 3 ? (p.shirt + p.trousers) % 2 : (p.shirt * 7 + p.trousers * 3 + p.skin) % HAIRS.length);

// A person's size: [across, tall] scales of the figure (1.75 m), 0.9..1.08 tall (1.58-1.89 m),
// some broader, some slimmer; from what they already have, like their hair.
export function buildOf(p) {
  const h = (k) => { const v = Math.sin((p.a + 1) * 12.9898 + k * 78.233 + p.shirt * 3.7 + p.skin * 1.3) * 43758.5453; return v - Math.floor(v); };
  const tall = 0.9 + 0.18 * (h(1) + h(2)) / 2;
  return [tall * (0.9 + 0.2 * h(3)), tall];
}

export function personMesh() {
  const body = meshBuilder(), head = meshBuilder(), leg = meshBuilder(), arm = meshBuilder();
  const axis = (cx = 0, cz = 0) => (q) => [cx, q[1], cz];
  // the torso: [y, half width, half depth] from the hips up to the shoulders
  const T = [[0.84, 0.17, 0.11], [1.02, 0.15, 0.1], [1.27, 0.18, 0.12], [1.42, 0.2, 0.1], [1.48, 0.1, 0.08]];
  const tr = T.map(([y, wx, wz]) => yRing(6, y, wx, wz));
  body.loft(tr, () => [WHITE, 1], axis(), true);
  body.cap(tr[0], WHITE, 1, [0, 1.2, 0]); body.cap(tr[tr.length - 1], WHITE, 1, [0, 1.2, 0]);
  // the head: neck, jaw, cheek, brow, crown; [y, half width, half depth, z of the centre]
  const H = [[1.46, 0.05, 0.05, 0], [1.54, 0.055, 0.06, 0.005], [1.57, 0.075, 0.09, 0.01], [1.65, 0.085, 0.1, 0], [1.71, 0.08, 0.095, -0.005], [1.75, 0.04, 0.05, -0.01]];
  const hr = H.map(([y, wx, wz, cz]) => yRing(6, y, wx, wz, 0, cz));
  // ring points 0 front, 1-2 right, 3 back, 4-5 left: edges 1..4 face back and sides
  head.loft(hr, (s, e) => (s >= 4 || (s === 3 && e >= 1 && e <= 3) || (s === 2 && e === 2) ? [WHITE, TONE] : [WHITE, 1]), axis(), true);
  head.cap(hr[hr.length - 1], WHITE, TONE, [0, 1.6, 0]);
  // a leg from the hip down: [y, half width, half depth]
  const L = [[0, 0.085, 0.09], [-0.44, 0.06, 0.065], [-0.8, 0.045, 0.05]];
  const lr = L.map(([y, wx, wz]) => yRing(6, y, wx, wz));
  leg.loft(lr, () => [WHITE, 1], axis(), true);
  // the shoe: a wedge from the heel to the toe under the ankle
  const shoe = [[-0.06, 0.045, 0.06], [0.06, 0.05, 0.075], [0.15, 0.04, 0.035]].map(([z, w, h]) => [[-w, -0.88, z], [-w, -0.88 + h, z], [w, -0.88 + h, z], [w, -0.88, z]]);
  leg.loft(shoe, () => [SHOE, 0], (q) => [0, -0.85, q[2]]);
  leg.cap(shoe[0], SHOE, 0, [0, -0.85, 0.05]); leg.cap(shoe[2], SHOE, 0, [0, -0.85, 0.05]);
  // an arm from the shoulder down: the sleeve to the wrist, the hand
  const A = [[0, 0.05, 0.055], [-0.3, 0.042, 0.045], [-0.56, 0.035, 0.035]];
  const ar = A.map(([y, wx, wz]) => yRing(4, y, wx, wz));
  arm.loft(ar, () => [WHITE, 1], axis(), true);
  const hand = [yRing(4, -0.56, 0.03, 0.035), yRing(4, -0.66, 0.025, 0.03)];
  arm.loft(hand, () => [WHITE, TONE], axis(), true);
  arm.cap(hand[1], WHITE, TONE, [0, -0.6, 0]);
  return { body: body.out(), head: head.out(), leg: leg.out(), arm: arm.out() };
}
