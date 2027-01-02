// Grass tufts beside the road near the rider: the aerial picture, ~0.5 m a pixel, is a smear at
// the rider's feet, where a photo shows blades, straw and clumps with height. A tuft stands on a
// fixed spot of a grid laid along the road (the same tufts come back when you ride the same
// stretch), where the picture shows grass: green, or the straw of a dry summer. world.js
// updateGrass places them; this module decides where and in what colour.

export const GRASS = { cell: 1.6, from: 1.7, to: 26, behind: 20, ahead: 90, max: 4200 };

// A number 0..1 from integers (the same every time).
export function hash3(a, b, c) {
  let h = Math.imul(a | 0, 0x27d4eb2d) ^ Math.imul(b | 0, 0x165667b1) ^ Math.imul(c | 0, 0x9e3779b1);
  h = Math.imul(h ^ (h >>> 15), 0x85ebca6b); h ^= h >>> 13; h = Math.imul(h, 0xc2b2ae35); h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

// Whether the picture's colour (sRGB 0..255) is grass, and how sure (0..1): green (greener than
// red or blue), or straw (red over green over blue, not grey, not dark, not bright like a roof or
// a road in the sun).
export function grassiness(r, g, b) {
  const lum = 0.299 * r + 0.587 * g + 0.114 * b;
  if (lum < 30 || lum > 200) return 0;
  const green = g - Math.max(r, b);
  if (green > 2) return Math.min(1, green / 14);
  const straw = Math.min(r - g, g - b);
  if (r > g && g > b && r - b > 22 && straw > 4) return Math.min(1, (r - b - 22) / 30) * Math.min(1, straw / 10);
  return 0;
}

// The tuft's colour (linear 0..1): the picture's, darker at the base as the blades shade it, and
// as dry as the season (dry 0..1: green turns straw-gold, as DRY_GLSL does to the ground).
export function tuftColour(r, g, b, dry) {
  const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  let R = lin(r), G = lin(g), B = lin(b);
  const lum = 0.299 * R + 0.587 * G + 0.114 * B, green = G - Math.max(R, B);
  const w = dry * Math.min(1, Math.max(0, green / 0.035)) * 0.85;
  R += (1.36 * lum - R) * w; G += (0.94 * lum - G) * w; B += (0.37 * lum - B) * w;
  return [R * 1.05, G * 1.05, B * 1.05];
}

// The cells of the grid near distance d: for each step along the road (cell metres) and each
// row out from it on both sides, a tuft's spot: { i (step), k (row), side, along, out, h }.
// `h` (0..1) says where in the cell it stands and how big it is. Rows from `from` to `to` metres
// beyond the road's edge; a few fewer further out (a tuft every cell near the road, three in five
// at `to`: sparse there, they stood apart on the hillside like dots; beyond, the picture's own
// detail takes over).
export function cellsNear(d0, d1, o = {}) {
  const { cell, from, to } = { ...GRASS, ...o };
  const out = [];
  const rows = Math.floor((to - from) / cell);
  for (let i = Math.floor(d0 / cell); i * cell <= d1; i++) {
    for (const side of [1, -1]) {
      for (let k = 0; k <= rows; k++) {
        const h = hash3(i, k, side);
        const keep = 1 - 0.4 * (k / rows);
        if (h > keep) continue;
        const j = hash3(i + 7, k, side * 3);
        out.push({ i, k, side, along: (i + j) * cell, out: from + (k + hash3(i, k + 11, side)) * cell, h: j });
      }
    }
  }
  return out;
}
