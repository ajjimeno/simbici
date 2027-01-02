// Which trees grow where: the forest the imagery shows gets the region's trees, mixed by
// altitude. No three.js here (tests/js/trees.test.mjs runs it under node): world.js draws them.
//
// Kinds: 'conifer' (spruce, fir, Douglas fir, redwood: a tiered cone), and four on the lumpy
// broadleaf crown, told apart by size, shape and colour: 'pine' (Aleppo and stone pines: a
// tall bare trunk under a flat, open crown), 'oak' (a short trunk, a wide spreading crown),
// 'broadleaf' (beech, maple: tall and rounded) and 'eucalypt' (Australia).

export const TREE_KINDS = ['conifer', 'redwood', 'pine', 'oak', 'broadleaf', 'eucalypt'];
export const CONE = new Set(['conifer', 'redwood']);   // drawn with the cone; the rest with the lumpy crown

// The region the route is in, from where it starts. Boxes, not borders: what matters is the
// kind of forest, and that changes slowly.
export function treeRegion(lat, lon) {
  if (lat > -45 && lat < -10 && lon > 112 && lon < 155) return 'australia';
  if (californiaCoast(lat, lon)) return 'california-coast';
  if (lat > 32 && lat < 42 && lon > -124.6 && lon < -117) return 'california';
  if (lat >= 42 && lat < 60 && lon > -135 && lon < -116) return 'pacific-nw';
  if (lat > 30 && lat < 44.5 && lon > -10 && lon < 37) return 'mediterranean';
  if (lat >= 44.5 && lat < 58 && lon > -11 && lon < 32) return 'temperate-europe';
  if (lat > 25 && lat < 50 && lon > -100 && lon < -60) return 'eastern-na';
  if (Math.abs(lat) >= 58) return 'boreal';
  return 'other';
}

// California's fog belt: the coast ranges facing the ocean, where redwood and Douglas fir grow
// with tanoak, madrone and bay (Big Sur, the Santa Cruz Mountains west of the bay, Marin, the
// north coast); inland of it (the East Bay hills, Diablo, Hamilton) oak woodland and grey pine.
function californiaCoast(lat, lon) {
  if (lon < -124.6) return false;
  return (lat >= 35.8 && lat < 36.9 && lon < -121.4) || (lat >= 36.9 && lat < 37.82 && lon < -122.15)
    || (lat >= 37.82 && lat < 38.3 && lon < -122.45) || (lat >= 38.3 && lat < 42 && lon < -122.9);
}

// The share of each kind at an elevation (m) in a region; the shares add up to 1.
export function treeMix(region, elev) {
  const e = Number.isFinite(elev) ? elev : 0;
  switch (region) {
    case 'australia': return { eucalypt: 1 };
    case 'mediterranean':      // Aleppo and maritime pines with holm oak; firs and black pine high up
      return e < 1000 ? { pine: 0.7, oak: 0.3 } : e < 1600 ? { pine: 0.5, conifer: 0.3, oak: 0.2 } : { conifer: 0.8, pine: 0.2 };
    case 'california-coast':   // redwood in the valleys, Douglas fir, tanoak and madrone; oaks on the dry ridges
      return e < 700 ? { redwood: 0.35, conifer: 0.25, broadleaf: 0.25, oak: 0.15 } : { conifer: 0.55, broadleaf: 0.2, oak: 0.2, redwood: 0.05 };
    case 'california':         // oak woodland and grey pine low; Douglas fir, redwood and pines higher
      return e < 700 ? { oak: 0.65, pine: 0.2, conifer: 0.15 } : e < 1500 ? { conifer: 0.5, oak: 0.3, pine: 0.2 } : { conifer: 1 };
    case 'pacific-nw': return { conifer: 0.85, broadleaf: 0.15 };
    case 'temperate-europe':   // beech and oak low, spruce and fir in the mountains
      return e < 700 ? { broadleaf: 0.7, conifer: 0.3 } : e < 1300 ? { conifer: 0.55, broadleaf: 0.45 } : { conifer: 0.9, broadleaf: 0.1 };
    case 'eastern-na': return e < 1000 ? { broadleaf: 0.7, conifer: 0.3 } : { conifer: 0.6, broadleaf: 0.4 };
    case 'boreal': return { conifer: 0.9, broadleaf: 0.1 };
    default: return e > 1500 ? { conifer: 0.7, broadleaf: 0.3 } : { broadleaf: 0.6, conifer: 0.4 };
  }
}

// One kind from a mix, r in [0, 1).
export function pickKind(mix, r) {
  let acc = 0, last = 'conifer';
  for (const [k, w] of Object.entries(mix)) { acc += w; last = k; if (r < acc) return k; }
  return last;
}

// A tree's size and colour (rnd: () => [0, 1)). hgt: m; trunk: the trunk's height as a share of
// hgt; for the cone, base: where the crown starts (share of hgt), rx: its radius, ry: its
// height; for the lumpy crown, at: its centre (share of hgt), rx and ry its radii. hsl: the
// crown's colour before the imagery under the tree tints it (lum adds to the lightness).
export function treeShape(kind, rnd = Math.random) {
  const u = () => rnd();
  switch (kind) {
    case 'conifer': {
      // (spruce and fir in photos: the crown 0.45 to 0.65 times as wide as the tree is tall)
      const hgt = 14 + u() * 22, rad = hgt * (0.155 + u() * 0.05);
      return { hgt, trunk: 0.65, base: 0.18, rx: rad * 2, ry: hgt * 0.85, hsl: [0.3 + u() * 0.08, 0.22 + u() * 0.12, 0.1 + u() * 0.04], lumK: 1 / 1400 };
    }
    case 'redwood': {          // coast redwood: very tall and straight, a narrow crown high up a bare red-brown trunk
      const hgt = 35 + u() * 25, rad = hgt * (0.09 + u() * 0.03);
      return { hgt, trunk: 0.5, base: 0.32, rx: rad * 2, ry: hgt * 0.7, hsl: [0.33 + u() * 0.06, 0.2 + u() * 0.1, 0.09 + u() * 0.03], lumK: 1 / 1500 };
    }
    case 'pine': {             // Aleppo and stone pines: an open, flattish crown on a long bare trunk
      // (an umbrella over the top half or so of the tree, about as wide as the tree is tall)
      const hgt = 9 + u() * 9, rad = hgt * (0.46 + u() * 0.14), ry = hgt * (0.26 + u() * 0.05);
      return { hgt, trunk: (hgt - 1.9 * ry + 0.9) / hgt, at: 1 - ry / hgt * 0.9, rx: rad, ry,    // (the trunk up into the limbs' first fork: it stands 0.5 m into the ground)
        hsl: [0.26 + u() * 0.05, 0.3 + u() * 0.14, 0.11 + u() * 0.04], lumK: 1 / 1100 };
    }
    case 'oak': {              // low and wide, dark olive
      // as wide as it's tall, or wider, the crown from low on the trunk: 0.8 to 0.95 of the
      // tree's height in photos of holm and valley oaks (it was 0.6: a cap on a pole)
      const hgt = 7 + u() * 7, rad = hgt * (0.5 + u() * 0.15);
      return { hgt, trunk: 0.32, at: 0.55, rx: rad, ry: hgt * (0.4 + u() * 0.06), hsl: [0.17 + u() * 0.06, 0.2 + u() * 0.12, 0.12 + u() * 0.04], lumK: 1 / 1100 };
    }
    case 'broadleaf': {        // beech, maple: tall, rounded, fresh green; the crown deep, from a quarter of the
      // way up (not a ball on a pole): about 0.55 times as wide as the tree is tall
      // (open-grown beech, lime and sycamore in photos: the crown 0.8 to 1.4 times as wide as the
      // tree is tall; it was 0.6, a column)
      const hgt = 15 + u() * 13, rad = hgt * (0.42 + u() * 0.1);
      return { hgt, trunk: 0.45, at: 0.57, rx: rad, ry: hgt * (0.42 + u() * 0.04), hsl: [0.24 + u() * 0.06, 0.34 + u() * 0.16, 0.16 + u() * 0.05], lumK: 1 / 1000 };
    }
    case 'shrub': {            // scrub, heath, maquis, coastal tea-tree: low, dense, wider than tall
      const hgt = 2.2 + u() * 2.6, rad = hgt * (0.55 + u() * 0.3);
      return { hgt, trunk: 0.2, at: 0.5, rx: rad, ry: hgt * (0.42 + u() * 0.12), hsl: [0.18 + u() * 0.07, 0.16 + u() * 0.14, 0.12 + u() * 0.05], lumK: 1 / 1100 };
    }
    default: {                 // eucalypt: as before
      // (forking at about half its height into limbs that spread: the crown about 0.6 times as
      // wide as the tree is tall)
      const hgt = 9 + u() * 16, rad = hgt * (0.3 + u() * 0.08), ry = Math.min(rad * (0.6 + u() * 0.2), hgt * 0.245);   // (the trunk a third of the tree or more)
      return { hgt, trunk: (hgt - 2.7 * ry + 0.9) / hgt, at: 1 - ry / hgt * 0.8, rx: rad, ry,     // (the trunk up into the limbs' first fork: it stands 0.5 m into the ground)
        hsl: [0.2 + u() * 0.09, 0.18 + u() * 0.14, 0.16 + u() * 0.05], lumK: 1 / 1000 };
    }
  }
}

// Whether a dark-green spot in the imagery by the sea is a tree at all (sea: metres to the
// shore; wood: the map marks a wood there). The wind and salt keep open coasts to grass and
// scrub, which the imagery shows as dark as a canopy: unmapped within 250 m, few are trees
// (1 in 10 at the shore, all at 250 m), most of the rest scrub, some bare. The map's woods by
// the sea (pinewoods, cypress) stand. rand: 0..1. 'tree', 'shrub' or null.
export function seaCover(sea, wood, rand) {
  if (wood || !(sea < 250)) return 'tree';
  const t = 0.1 + 0.9 * (sea / 250) ** 2;
  if (rand < t) return 'tree';
  return rand < t + (1 - t) * 0.6 ? 'shrub' : null;
}

// How dry the open ground is (0 green .. 1 straw) on a day: where summers are dry (the
// A tree's kind by the sea (sea: metres to the shore): the wind keeps broadleaf trees and gums
// low, mostly scrub within 100 m; pines and firs stand tall by the shore (the Mediterranean's
// pinewoods, cypress on the bluffs); redwoods keep back from the salt spray, scrub or a lesser
// conifer within 300 m. rand: 0..1.
export function seaKind(kind, sea, rand) {
  if (kind === 'redwood') return sea < 300 ? (rand < 0.85 - sea / 400 ? 'shrub' : 'conifer') : kind;
  if (!CONE.has(kind) && kind !== 'pine' && sea < 100 && rand < 0.85 - sea / 200) return 'shrub';
  return kind;
}

// Mediterranean climates) the grass browns from late spring to the first autumn rains, whatever
// season the aerial picture happened to be taken in. Elsewhere it stays as the picture shows it.
// date: a Date; lat: for the hemisphere.
const DRY_MONTHS = [0, 0, 0, 0.15, 0.45, 0.8, 1, 1, 1, 0.8, 0.35, 0.05];   // Jan..Dec, northern hemisphere
const DRY_SUMMER = { mediterranean: 0.45, california: 1, 'california-coast': 1 };   // maquis and pines stay greener than grassland
export function groundDryness(region, lat, date = new Date(), lon = 0) {
  let k = DRY_SUMMER[region] || 0;
  // the dry-summer lands of the south: southern Australia west of the humid east coast,
  // central Chile, the Western Cape
  if (!k && region === 'australia' && lat < -30 && lon < 150) k = 0.6;
  if (!k && lat < -30 && lat > -39 && lon > -75 && lon < -70) k = 0.7;
  if (!k && lat < -31 && lat > -35 && lon > 17 && lon < 21) k = 0.7;
  if (!k) return 0;
  const m = date.getMonth() + (date.getDate() - 1) / 31, south = lat < 0;
  const mm = south ? (m + 6) % 12 : m, i = Math.floor(mm), f = mm - i;
  return k * (DRY_MONTHS[i] * (1 - f) + DRY_MONTHS[(i + 1) % 12] * f);
}

// Deciduous trees ('broadleaf': beech, maple; the oaks here are holm and live oaks, evergreen like
// the eucalypts and the conifers) lose their leaves in winter: how bare they are on `date` at
// latitude `lat` (0 in leaf, 1 bare), by month in the north and six months on in the south;
// none in the tropics, where they keep them.
export const DECIDUOUS = new Set(['broadleaf']);
const LEAF_OFF = [1, 1, 0.9, 0.45, 0.05, 0, 0, 0, 0, 0.1, 0.6, 0.95];   // the middle of Jan..Dec
export function leafOff(lat, date = new Date()) {
  if (Math.abs(lat) < 23.5) return 0;
  const m = date.getMonth() + (date.getDate() - 1) / 31, mm = lat < 0 ? (m + 6) % 12 : m;
  const i = Math.floor(mm), f = mm - i;
  return LEAF_OFF[i] * (1 - f) + LEAF_OFF[(i + 1) % 12] * f;
}

// The bushes along the road: maquis and chaparral (dense, dark olive or grey-green) where
// summers are dry, bramble and hazel (fresher green) elsewhere. rx: half-width, ry: half-height
// (metres), hsl the colour before the imagery's tint.
const BUSH = {
  mediterranean: { hue: [0.2, 0.25], sat: [0.25, 0.38], lit: [0.17, 0.23], w: [0.5, 1.2], h: [0.55, 0.9] },
  california: { hue: [0.17, 0.23], sat: [0.18, 0.3], lit: [0.19, 0.25], w: [0.8, 1.8], h: [0.5, 0.8] },
  australia: { hue: [0.2, 0.26], sat: [0.15, 0.27], lit: [0.19, 0.25], w: [0.6, 1.4], h: [0.55, 0.9] },
  default: { hue: [0.23, 0.3], sat: [0.35, 0.5], lit: [0.17, 0.24], w: [0.6, 1.5], h: [0.45, 0.8] },
};
export function bushShape(region, rand = Math.random) {
  const b = BUSH[region] || BUSH[region === 'california-coast' ? 'california' : ''] || BUSH.default, r = ([lo, hi]) => lo + (hi - lo) * rand();
  const rx = r(b.w);
  return { rx, ry: rx * r(b.h), hsl: [r(b.hue), r(b.sat), r(b.lit)] };
}

// where the bushes grow: from 3 m to 50 m off the road's edge (a tile has at most
// QUALITY.maxBushes of them, none on a tablet)
export const BUSH_BAND = [3, 50];
