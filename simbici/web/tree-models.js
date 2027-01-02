// Tree crowns made of leaf clumps: small textured cards with the sky showing through their
// gaps, gathered in the masses of the kind's crown, with the limbs that carry them. Used for the
// kinds listed in LEAFY (world.js treeGroup); the others keep the solid crowns.
//
// A crown is unit-sized like the solid ones: centred on (0, 0, 0), about 1 across each way; an
// instance scales it by the tree's rx, ry, rx (trees.js treeShape). Three details: hi near the
// camera, mid further, lo in the distance (world.js updateTreeLod).
//
// Attributes: position, normal (out from the crown's middle, so a crown is lit as a whole, not
// card by card), uv (into leafAtlas), color (darker inside the crown and underneath: cheap
// ambient occlusion; the limbs' bark colour) and leaf (1 on leaves, 0 on limbs: the instance's
// colour tints only the leaves).
import * as THREE from 'three';

export const LEAFY = new Set(['eucalypt', 'pine', 'oak', 'broadleaf', 'conifer', 'redwood', 'shrub']);
// the trunks' bark (linear RGB): eucalypts pale and smooth, pines red-brown, oaks dark and
// furrowed, beeches and maples smooth grey
export const BARK = { eucalypt: [0.62, 0.58, 0.5], pine: [0.26, 0.15, 0.1], oak: [0.2, 0.17, 0.14], broadleaf: [0.42, 0.4, 0.37],
  conifer: [0.2, 0.14, 0.1], redwood: [0.34, 0.13, 0.07], shrub: [0.2, 0.16, 0.12] };

// The atlas: 2×2 cells of 256 px. 0: eucalyptus (long hanging leaves), 1: pine needles in
// tufts, 2: broad leaves, 3: bark (opaque, for the limbs). Leaves light grey-green: the
// instance's colour gives the kind's and the tree's hue.
const CELL = { eucalypt: 0, pine: 1, broad: 2, bark: 3 };
let atlas = null;
export function leafAtlas() {
  if (atlas) return atlas;
  const N = 512, H = 256, c = document.createElement('canvas');
  c.width = c.height = N;
  const g = c.getContext('2d');
  let seed = 7;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const shade = (l, a = 1) => { const v = Math.round(l * 255); return `rgba(${Math.round(v * 0.96)},${v},${Math.round(v * 0.88)},${a})`; };
  // 0: eucalyptus: thin twigs drooping from the top, long sickle-shaped leaves hanging off them,
  // nine twigs, few leaves missing (six, and a quarter missing: photos of gums are denser)
  g.save(); g.beginPath(); g.rect(0, 0, H, H); g.clip();
  for (let t = 0; t < 9; t++) {
    let x = 20 + rnd() * 216, y = 6 + rnd() * 30;
    const dx = (rnd() - 0.5) * 1.4;
    g.strokeStyle = 'rgba(120,105,90,1)'; g.lineWidth = 2;
    for (let s = 0; s < 9; s++) {
      const nx = x + dx * 22 + (rnd() - 0.5) * 10, ny = y + 22 + rnd() * 6;
      g.beginPath(); g.moveTo(x, y); g.lineTo(nx, ny); g.stroke();
      for (const side of [-1, 1]) {
        if (rnd() < 0.1) continue;
        const L = 34 + rnd() * 30, W = 5 + rnd() * 4, a = Math.PI / 2 + side * (0.25 + rnd() * 0.45);
        g.save(); g.translate(nx, ny); g.rotate(a - Math.PI / 2);
        g.fillStyle = shade(0.7 + rnd() * 0.25);
        g.beginPath(); g.moveTo(0, 0); g.quadraticCurveTo(W * 1.4, L * 0.45, side * 3, L); g.quadraticCurveTo(-W * 0.6, L * 0.5, 0, 0); g.fill();
        g.restore();
      }
      x = nx; y = ny;
      if (y > H - 20) break;
    }
  }
  g.restore();
  // 1: pine: tufts of needles radiating from short shoots, tight at the centre, open at the edge
  g.save(); g.beginPath(); g.rect(H, 0, H, H); g.clip();
  for (let k = 0; k < 26; k++) {
    const cx = H + 30 + rnd() * 196, cy = 30 + rnd() * 196, n = 40 + Math.floor(rnd() * 30);
    for (let i = 0; i < n; i++) {
      const a = rnd() * Math.PI * 2, L = 14 + rnd() * 26;
      g.strokeStyle = shade(0.36 + rnd() * 0.6); g.lineWidth = 1.6 + rnd();
      g.beginPath(); g.moveTo(cx, cy); g.lineTo(cx + Math.cos(a) * L, cy + Math.sin(a) * L * 0.8); g.stroke();
    }
  }
  g.restore();
  // 2: broad leaves: overlapping ovals with a darker vein, in a round spray, dense in the middle
  // and ragged at its edge, the corners empty (filling the square, a crown's cards showed as
  // boxes: straight edges, square corners against the sky)
  g.save(); g.beginPath(); g.rect(0, H, H, H); g.clip();
  // (small and many: at 11 to 19 px a leaf was a blob the size of a hand from the road; photos'
  // crowns have a fine texture)
  for (let k = 0; k < 560; k++) {
    const a = rnd() * Math.PI * 2, d = 112 * Math.pow(rnd(), 0.65);
    const x = H / 2 + Math.cos(a) * d, y = H + H / 2 + Math.sin(a) * d, L = 6 + rnd() * 5;
    g.save(); g.translate(x, y); g.rotate(rnd() * Math.PI * 2);
    const l = 0.3 + rnd() * 0.68;      // (leaves in sun and in shade: photos' light-and-shade spread)
    g.fillStyle = shade(l); g.beginPath(); g.ellipse(0, 0, L, L * 0.55, 0, 0, Math.PI * 2); g.fill();
    g.strokeStyle = shade(l * 0.8); g.lineWidth = 1; g.beginPath(); g.moveTo(-L, 0); g.lineTo(L, 0); g.stroke();
    g.restore();
  }
  g.restore();
  // 3: bark: grey-brown with vertical streaks (the limbs' vertex colour tints it per kind)
  const grey = (l, a = 1) => { const v = Math.round(l * 255); return `rgba(${v},${v},${v},${a})`; };
  g.fillStyle = grey(0.78); g.fillRect(H, H, H, H);
  for (let k = 0; k < 400; k++) {
    g.fillStyle = grey(0.55 + rnd() * 0.45, 0.5);
    g.fillRect(H + rnd() * H, H + rnd() * H, 1 + rnd() * 3, 6 + rnd() * 30);
  }
  atlas = new THREE.CanvasTexture(c);
  atlas.colorSpace = THREE.SRGBColorSpace;
  atlas.anisotropy = 4;
  return atlas;
}

const rng = (seed) => () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };

// One builder for every crown: clumps (centre, size, how flat: 0 hanging .. 1 lying), the cell of
// the atlas, limbs from the trunk's top to the masses, and how many cards a clump gets.
// cy: the height of the crown's middle, which the normals point out from (the cones stand on
// y 0; the others are about y 0)
function build(clumps, cell, limbs, bark, cardsPer, sides = 4, cy = 0, inner = 0.42, lift = 0.35) {
  const pos = [], nor = [], uv = [], col = [], leaf = [], idx = [];
  const u0 = (cell % 2) * 0.5, v0 = cell < 2 ? 0.5 : 0;     // (uv: v up; the canvas's row 0 is the top)
  const quad = (p, a, b, n, k, shadeAt, lit = 1) => {
    const base = pos.length / 3;
    const corners = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
    const rot = k % 4;
    for (let i = 0; i < 4; i++) {
      const [s, t] = corners[i];
      const x = p.x + a.x * s + b.x * t, y = p.y + a.y * s + b.y * t, z = p.z + a.z * s + b.z * t;
      pos.push(x, y, z);
      const [cs, ct] = corners[(i + rot) % 4];
      uv.push(u0 + (cs + 1) / 4, v0 + (ct + 1) / 4);
      const o = new THREE.Vector3(x, (y - cy) * 1.4, z);
      const m = o.length() || 1;
      nor.push(...n(o.divideScalar(m)));
      const g = shadeAt(x, y, z) * lit;
      col.push(g, g, g); leaf.push(1);
    }
    idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
  };
  // the crown's extent, for the shading
  let ylo = Infinity, yhi = -Infinity, rmax = 0;
  for (const c of clumps) { ylo = Math.min(ylo, c.p.y - c.s); yhi = Math.max(yhi, c.p.y + c.s); rmax = Math.max(rmax, Math.hypot(c.p.x, c.p.z) + c.s); }
  const shadeAt = (x, y, z) => {
    const up = (y - ylo) / Math.max(1e-6, yhi - ylo), out = Math.min(1, Math.hypot(x, z) / Math.max(0.2, rmax));
    return Math.min(1.05, inner + (0.82 - inner) * up + 0.28 * out);     // (inner: the darkest, low inside)
  };
  const normalOut = (o) => { const v = new THREE.Vector3(o.x, o.y + lift, o.z).normalize(); return [v.x, v.y, v.z]; };
  const r = rng(91);
  let k = 0;
  for (const c of clumps) {
    // cardsPer cards through the clump's centre, turned about; flat clumps' cards lie nearly level
    for (let j = 0; j < cardsPer; j++, k++) {
      const yaw = (c.yaw ?? r() * Math.PI * 2) + j * Math.PI / cardsPer;     // (a branch's sprays lie along it)
      const tilt = c.flat * (Math.PI / 2 - 0.35) + (r() - 0.5) * 0.5;     // 0: upright (hanging leaves), ~1.2: lying
      const a = new THREE.Vector3(Math.cos(yaw), 0, Math.sin(yaw)).multiplyScalar(c.s);
      const b = new THREE.Vector3(-Math.sin(yaw) * Math.sin(tilt), Math.cos(tilt), Math.cos(yaw) * Math.sin(tilt)).multiplyScalar(c.s);
      quad(c.p, a, b, normalOut, k, shadeAt, c.lit ?? 1);
    }
  }
  // limbs: open five-sided tapered tubes, bark from the atlas, the bark colour in the vertex colour
  for (const [from, to, r0, r1] of limbs) {
    const d = new THREE.Vector3().subVectors(to, from), L = d.length();
    const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), d.clone().normalize());
    const g = new THREE.CylinderGeometry(r1, r0, L, sides, 1, true).translate(0, L / 2, 0).applyQuaternion(q).translate(from.x, from.y, from.z);
    const base = pos.length / 3, P = g.attributes.position, Nn = g.attributes.normal, U = g.attributes.uv;
    for (let i = 0; i < P.count; i++) {
      pos.push(P.getX(i), P.getY(i), P.getZ(i)); nor.push(Nn.getX(i), Nn.getY(i), Nn.getZ(i));
      uv.push(0.5 + U.getX(i) * 0.5, U.getY(i) * 0.5);
      col.push(...bark); leaf.push(0);
    }
    for (let i = 0; i < g.index.count; i++) idx.push(base + g.index.getX(i));
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  geo.setAttribute('leaf', new THREE.Float32BufferAttribute(leaf, 1));
  geo.setIndex(idx);
  geo.computeBoundingSphere();
  return geo;
}

// a limb from the trunk (at height y0 of the crown's frame) to a mass at c: up and out, then
// bending toward it; two pieces, thinner at the end
function limb(limbs, y0, c, r0, r1, bend = 0.25, pieces = 2) {
  const a = V(0, y0, 0), mid = V(c.x * 0.45, y0 + (c.y - y0) * (0.55 + bend), c.z * 0.45), end = V(c.x * 0.85, c.y - 0.05, c.z * 0.85);
  const rm = (r0 + r1) / 2;
  if (pieces === 1) limbs.push([a, end, r0, r1]);
  else limbs.push([a, mid, r0, rm], [mid, end, rm, r1]);
}

// clumps scattered in an ellipsoid mass (centre c, radii rx, ry), n of them, size s, flatness f
function mass(r, c, rx, ry, n, s, f, out, floor = -Infinity) {
  for (let i = 0; i < n; i++) {
    let x, y, z, L;
    do { x = r() * 2 - 1; y = r() * 2 - 1; z = r() * 2 - 1; L = Math.hypot(x, y, z); } while (L > 1 || L < 1e-3);
    const k = (0.45 + 0.55 * L) / L;       // more at the outside, where the light is
    // each clump lit on its top and outside, in shade under and inside it: the crown lumpy in
    // light and shade, as in photos (lit all alike, it was flat)
    const lit = Math.min(1, 0.2 + 0.55 * L * k + 0.45 * y * k);
    out.push({ p: new THREE.Vector3(c.x + x * rx * k, Math.max(floor, c.y + y * ry * k), c.z + z * rx * k), s: s * (0.8 + r() * 0.4), flat: f, lit: Math.max(0.24, lit) });
  }
}

const V = (x, y, z) => new THREE.Vector3(x, y, z);
// share of the clumps, cards per clump, sides of a limb's tube, pieces of a limb
const COUNTS = { hi: [1, 2, 4, 2], mid: [0.45, 1, 3, 1], lo: [0.1, 2, 3, 1] };

// A curving limb through points, thinner toward its end (r0 to r1), each piece a tube.
function bough(limbs, pts, r0, r1) {
  for (let i = 1; i < pts.length; i++) {
    const t0 = (i - 1) / (pts.length - 1), t1 = i / (pts.length - 1);
    limbs.push([pts[i - 1], pts[i], r0 + (r1 - r0) * t0, r0 + (r1 - r0) * t1]);
  }
}
// a limb leaving the trunk at height y0, at angle a, reaching d out and rising to y1: steeply
// up first, then arching out (ease: how soon it turns out, 0..1); pieces: its tubes
function arc(y0, a, d, y1, ease = 0.5, pieces = 3) {
  const out = [];
  for (let i = 0; i <= pieces; i++) {
    const t = i / pieces, h = 1 - (1 - t) ** (1.6 + ease * 1.6), w = t ** (1.3 + ease);
    out.push(V(Math.cos(a) * d * w, y0 + (y1 - y0) * h, Math.sin(a) * d * w));
  }
  return out;
}

// Eucalypt (river red gum, blue gum, manna gum): the trunk forks at about half its height into
// two or three pale limbs that rise steeply and lean out, forking again; each branch ends in
// its own clump of hanging leaves: an open crown, the sky between the clumps, wider than deep.
// The crown's frame: y -1 is its bottom, the trunk reaches y -1.9 (trees.js: trunk).
export function eucalyptModel(detail = 'hi') {
  const [share, cards, sides, pieces] = COUNTS[detail];
  const r = rng(11), clumps = [], limbs = [];
  const size = (rx) => (detail === 'hi' ? 0.24 : detail === 'mid' ? 0.36 : 0.55) * (rx / 0.3);
  const np = detail === 'hi' ? 3 : 2;
  // main limbs: [angle, height they leave the trunk, reach, top]; a leader carries the trunk on
  // between the forks
  const main = [[0.3, -1.9, 0.8, 0.2], [2.5, -1.9, 0.88, 0.05], [4.3, -1.45, 0.66, 0.55]];
  if (detail !== 'lo') limbs.push([V(0, -1.9, 0), V(0, -1.45, 0), 0.03, 0.026]);
  main.forEach(([a, y0, d, y1], k) => {
    const pts = arc(y0, a, d, y1, 0.15, np);
    if (detail !== 'lo') bough(limbs, pts, k === 2 ? 0.024 : 0.028, 0.011);
    // the limb forks two-thirds of the way up: a branch off to the side, and on to the end
    const f = pts[Math.max(1, np - 1)], side = a + (k % 2 ? 0.9 : -0.9);
    const tip2 = V(f.x + Math.cos(side) * 0.45, y1 - 0.15 + 0.2 * (k % 2), f.z + Math.sin(side) * 0.45);
    if (detail === 'hi') limbs.push([f, tip2, 0.014, 0.007]);
    // leaves at the ends of the branches, and (photos: the crown half the tree's height, dense)
    // down the limb from its fork
    for (const [c, rx, n] of [[pts[pts.length - 1], 0.36, 9], [tip2, 0.3, 8], [pts[1], 0.3, detail === 'hi' ? 6 : 3]]) {
      const cc = V(c.x * 1.05, c.y + 0.12, c.z * 1.05);
      mass(r, cc, rx * 1.5, rx * 1.05, Math.max(1, Math.round(n * share)), size(rx) * 1.4, 0.15, clumps);
    }
  });
  // (inner leaves less dark: an open crown, lit through; photos' light-and-shade spread)
  return build(clumps, CELL.eucalypt, limbs, [0.95, 0.92, 0.86], cards, sides, 0, 0.62);
}

// Pine (stone and Aleppo pines): a broad umbrella, domed on top and flat beneath, of lobes of
// dense needle tufts making a lumpy outline; under it three or four thick limbs leave the trunk
// at different heights, rise steeply and arch out, one to each outer lobe. The tufts stand half
// upright (lying flat, they were edge-on from the road: a thin, see-through plate, an acacia's).
// The crown's frame: the tufts from about y -0.55 up; the limbs fork from y -1, where the trunk
// ends (trees.js: trunk).
export function pineModel(detail = 'hi') {
  const [share, cards, sides, pieces] = COUNTS[detail];
  const r = rng(23), clumps = [], limbs = [];
  const size = (rx) => (detail === 'hi' ? 0.3 : detail === 'mid' ? 0.42 : 0.6) * (rx / 0.34);
  const np = detail === 'hi' ? 3 : 1;      // (further, straight limbs: too small to see them bend)
  const masses = [[V(0.05, 0.42, -0.05), 0.48, 0.42]];
  const lobes = [[0.2, 0.62, 0.05], [1.5, 0.55, 0.2], [2.6, 0.66, 0.0], [3.7, 0.5, 0.18], [4.9, 0.6, 0.06]];
  for (const [a, d, y] of lobes) masses.push([V(Math.cos(a) * d, y, Math.sin(a) * d), 0.4, 0.36]);
  masses.forEach(([c, rx, ry]) => mass(r, c, rx, ry, Math.max(1, Math.round(11 * share)), size(rx), 0.5, clumps, -0.3));
  if (detail !== 'lo') {
    const starts = [-1.0, -0.85, -1.0, -0.7, -0.9];
    limbs.push([V(0, -1.0, 0), V(0, -0.7, 0), 0.03, 0.026]);       // the trunk on, between the forks
    lobes.forEach(([a, d, y], k) => {
      if (k === 3 && detail !== 'hi') return;
      bough(limbs, arc(starts[k], a, d * 0.8, y - 0.25, 0.55, np), 0.026, 0.01);
    });
  }
  return build(clumps, CELL.pine, limbs, [0.45, 0.27, 0.18], cards, sides);
}

// Oak (holm, cork, valley oaks): a broad, low dome, dense, of broad leaves; dark limbs reaching
// out more than up from a short trunk.
export function oakModel(detail = 'hi') {
  const [share, cards, sides, pieces] = COUNTS[detail];
  const r = rng(37), clumps = [], limbs = [];
  // a dome: a ring of lobes round the rim, some lower than others, and a second, smaller ring
  // over them (one ring, it was a flat slab, the same on every tree)
  const masses = [[V(0, 0.28, 0), 0.5, 0.5]];
  for (let k = 0; k < 6; k++) {
    const a = k * 1.0472 + 0.25 * Math.sin(k * 2.3), d = 0.52 + 0.06 * (k % 2);
    masses.push([V(Math.cos(a) * d, -0.3 + 0.16 * ((k * 2) % 3) / 2, Math.sin(a) * d), 0.44, 0.42]);
  }
  for (let k = 0; k < 3; k++) {
    const a = 0.5 + k * 2.094;
    masses.push([V(Math.cos(a) * 0.36, 0.38, Math.sin(a) * 0.36), 0.38, 0.32]);
  }
  masses.forEach(([c, rx, ry], k) => {
    // (many small sprays: a fine texture with the sky in small gaps, as in photos; few big
    // ones were flat plates and no gaps)
    mass(r, c, rx, ry, Math.max(1, Math.round(6 * share)), (detail === 'hi' ? 0.22 : detail === 'mid' ? 0.38 : 0.5) * (rx / 0.4), 0.45, clumps);
    if (detail !== 'lo' && k > 0 && k < 7) limb(limbs, -0.85 + 0.1 * (k % 2), c, 0.05, 0.02, -0.15, pieces);
  });
  return build(clumps, CELL.broad, limbs, [0.42, 0.37, 0.32], cards, sides);
}

// Broadleaf (beech, maple, lime): a tall rounded crown, fresh green, in tiers up a central
// leader; bare in winter (world.js gives it the deciduous trunk and the leaves fall:
// leafShader's leafOff).
export function broadleafModel(detail = 'hi') {
  const [share, cards, sides, pieces] = COUNTS[detail];
  const r = rng(53), clumps = [], limbs = [];
  // three rings of lobes, five, five and four, narrower up the crown, turned from each other, and
  // one on top: an ovoid with a lumpy outline (two rings of four, it was a box with a hat)
  const masses = [[V(0, 0.72, 0), 0.32, 0.26]];
  for (const [y, d, n, off] of [[-0.5, 0.44, 5, 0], [0.02, 0.54, 5, 0.63], [0.45, 0.36, 4, 0.3]]) {
    for (let k = 0; k < n; k++) {
      const a = off + k * 2 * Math.PI / n + 0.2 * Math.sin(k * 1.7 + y);
      masses.push([V(Math.cos(a) * d, y + 0.06 * (k % 2), Math.sin(a) * d), 0.36, 0.32]);
    }
  }
  masses.forEach(([c, rx, ry], k) => {
    if (detail === 'lo' && k % 3 === 2) return;      // (far: fewer, the outline's lobes kept)
    mass(r, c, rx, ry, Math.max(1, Math.round(3 * share)), (detail === 'hi' ? 0.37 : detail === 'mid' ? 0.5 : 0.5) * (rx / 0.4), 0.4, clumps);
    // a limb to each lobe of the two lower rings (mid: the lowest only); twigs on the lowest
    if (detail !== 'lo' && k > 0 && k <= (detail === 'hi' ? 10 : 5)) {
      limb(limbs, -0.95 + 0.4 * (c.y > 0 ? 1 : 0), c, 0.045, 0.016, 0.15, pieces);
      // near, a twig on from the limb's end, up and out (the crown's shape in winter)
      if (detail === 'hi' && k <= 5) limbs.push([V(c.x * 0.85, c.y - 0.05, c.z * 0.85), V(c.x * 1.15, c.y + 0.3, c.z * 1.15), 0.016, 0.006]);
    }
  });
  if (detail === 'hi') limbs.push([V(0, -1.0, 0), V(0, 0.7, 0), 0.05, 0.02]);      // the leader, up the middle
  return build(clumps, CELL.broad, limbs, [0.62, 0.6, 0.56], cards, sides);
}

// Fir, spruce and redwood: whorls of branches up a leader, each branch sprays of needles lying
// along it, drooping, shorter up the cone. Unit cone: base at y 0, top at y 1, radius 0.55 at
// the base, as world.js places the cones. Redwoods: a narrower, more ragged column, and more
// whorls of shorter branches.
function coneModel(detail, redwood) {
  // (most trees are far: the far ones cost what the solid cones did, 10 triangles)
  const whorls = { hi: 7, mid: 6, lo: 2 }[detail], per = { hi: 5, mid: 4, lo: 2 }[detail];
  const along = detail === 'hi' ? [0.45, 0.88] : [0.68];
  // one card a spray, half tilted (lying nearly level, they were slivers from the side: the cone a
  // few dark blobs up a bare pole, its outline in pieces); far, more upright
  const cards = 1, flat = detail === 'lo' ? 0.4 : 0.5, r = rng(redwood ? 71 : 67), clumps = [], limbs = [];
  for (let w = 0; w < whorls; w++) {
    const y = 0.04 + 0.9 * Math.pow((w + 0.5 * r()) / whorls, 0.9);    // (a little closer up the top: a pointed tip, not a bare leader)
    const R = redwood ? 0.5 * Math.pow(1 - y, 0.55) * (0.75 + 0.5 * r()) : 0.6 * Math.pow(1 - y / 1.03, 0.95) * (0.55 + 0.7 * r());   // (tiers uneven: the outline in steps, sky between them)
    for (let b = 0; b < per; b++) {
      const yaw = (w * 2.4 + b * 6.283 / per + 0.3 * r()), cx = Math.cos(yaw), cz = Math.sin(yaw);
      const len = R * (0.8 + 0.35 * r());
      for (const f of along) {
        const d = len * f;
        // (the inner sprays in the branches' shade, the tips lit)
        clumps.push({ lit: 0.08 + 0.9 * f * f, p: V(cx * d, y - 0.1 * f * f * len, cz * d), s: Math.max(0.045, len * (along.length > 1 ? 0.52 : detail === 'lo' ? 0.8 : 0.62)), flat, yaw });   // (the top's sprays not too small: a solid spire)
      }
    }
  }
  if (detail === 'lo') {
    // far: the cone's outline, not its branches: upright tufts up the middle, smaller upward
    clumps.length = 0;
    [[0.26, 0.5, 0], [0.56, 0.34, 1.6], [0.84, 0.18, 0.8]].forEach(([y, sz, yaw], i) =>
      clumps.push({ p: V(0, y, 0), s: sz * (redwood ? 0.8 : 1), flat: 0, yaw: yaw + i }));
    clumps.push({ p: V(0, 0.36, 0), s: 0.44, flat: 0, yaw: 2.4 });
  }
  clumps.push({ p: V(0, 0.93, 0), s: 0.09, flat: 0 });                                     // the spire
  if (detail === 'hi') limbs.push([V(0, 0.4, 0), V(0, 0.9, 0), 0.03, 0.008]);
  const bark = redwood ? [0.62, 0.36, 0.26] : [0.4, 0.33, 0.27];
  return build(clumps, CELL.pine, limbs, bark, cards, 3, 0.35, 0.5);
}
export const coniferModel = (detail = 'hi') => coneModel(detail, false);
export const redwoodModel = (detail = 'hi') => coneModel(detail, true);

// Scrub, heath, maquis: a low, dense, lumpy mound of small leaves, darker inside, no limbs.
export function shrubModel(detail = 'hi') {
  const [share, cards] = COUNTS[detail];
  const r = rng(83), clumps = [];
  const masses = [[V(0, 0.1, 0), 0.6, 0.55]];
  for (let k = 0; k < 5; k++) {
    const a = k * 1.2566 + 0.4 * Math.sin(k * 3.1), d = 0.45 + 0.12 * (k % 2);
    masses.push([V(Math.cos(a) * d, -0.15 + 0.1 * (k % 3) / 2, Math.sin(a) * d), 0.45, 0.42]);
  }
  for (const [c, rx, ry] of masses) mass(r, c, rx, ry, Math.max(1, Math.round(6 * share)), detail === 'hi' ? 0.32 : detail === 'mid' ? 0.45 : 0.52, 0.35, clumps);
  return build(clumps, CELL.broad, [], [0.4, 0.33, 0.27], cards);
}

// A trunk's girth (a multiple of the shared trunk's 0.32 m at the base), thicker as the tree is
// taller, and its lean (radians; the pines and gums grow crooked, the cones straight): the
// photos' trees stand on trunks, not poles.
const GIRTH = { eucalypt: 1.4, pine: 1.3, oak: 2.0, broadleaf: 1.8, conifer: 1.0, redwood: 2.4, shrub: 0.6 };
const LEAN = { eucalypt: 0.12, pine: 0.16, oak: 0.06, broadleaf: 0.03 };
export function trunkPose(kind, hgt, rnd = Math.random) {
  const girth = (GIRTH[kind] ?? 1) * Math.min(1.5, Math.max(0.6, Math.sqrt(hgt / 16))) * (0.85 + rnd() * 0.3);
  return { girth, lean: (LEAN[kind] || 0) * rnd() * rnd() * 2, dir: rnd() * Math.PI * 2 };
}

// A eucalypt's "stocking": many gums (mountain ash, the boxes and peppermints) keep rough,
// fibrous grey-brown bark on the lower trunk, the smooth pale bark above. Vertex colours for
// the trunk cylinder (height 0..1, rows of vertices): the lowest quarter dark, the next a ragged
// edge (each vertex of the row its own height of stocking), pale above. Multiplies the bark.
export const STOCKING = [0.4, 0.34, 0.28];
export function stockingColours(P) {
  const out = new Float32Array(P.count * 3);
  for (let i = 0; i < P.count; i++) {
    const y = P.getY(i), ang = Math.atan2(P.getZ(i), P.getX(i));
    const edge = 0.5 + 0.5 * Math.sin(ang * 3 + 1.3) * Math.cos(ang * 2);   // ragged, the same all round the seam
    const k = y < 0.3 ? 1 : y < 0.6 ? 0.25 + 0.6 * edge : 0;
    for (let c = 0; c < 3; c++) out[i * 3 + c] = 1 + (STOCKING[c] - 1) * k;
  }
  return out;
}

// Bark, painted once a kind (a 64 × 256 canvas, wrapped around the trunk): eucalypts smooth and
// pale, shedding in cream, grey and salmon patches; pines red-brown plates parted by dark
// cracks; oaks dark and deeply furrowed; broadleaf trees smooth grey with faint rings;
// the cones' bark rough and brown, the redwoods' red and stringy.
const barks = {};
export function barkTexture(kind) {
  if (barks[kind]) return barks[kind];
  const W = 64, H = 256, c = document.createElement('canvas');
  c.width = W; c.height = H;
  const g = c.getContext('2d'), r = rng(101 + kind.length * 7);
  const fill = (col) => { g.fillStyle = col; g.fillRect(0, 0, W, H); };
  const rgb = (a, k = 1) => `rgb(${a.map((v) => Math.round(Math.min(255, v * k))).join(',')})`;
  // (each patch drawn three times across, so the bark wraps without a seam)
  const blob = (x, y, w, h, col) => { g.fillStyle = col; for (const o of [-W, 0, W]) { g.beginPath(); g.ellipse(x + o, y, w, h, 0, 0, 7); g.fill(); } };
  const crack = (x, col, wob, wid) => {
    g.strokeStyle = col; g.lineWidth = wid;
    for (const o of [-W, 0, W]) { g.beginPath(); let xx = x + o; g.moveTo(xx, 0); for (let y = 0; y <= H; y += 8) { xx += (r() - 0.5) * wob; g.lineTo(xx, y); } g.stroke(); }
  };
  if (kind === 'eucalypt') {
    // (large soft patches, long up the trunk, of nearly the same pale tone)
    fill('rgb(214,208,194)');
    for (let i = 0; i < 22; i++) blob(r() * W, r() * H, 8 + r() * 14, 20 + r() * 40, `rgba(${[[190, 186, 176], [232, 228, 216], [206, 178, 156], [180, 178, 170]][i % 4]},0.55)`);
    for (let i = 0; i < 6; i++) blob(r() * W, r() * H, 1 + r() * 1.5, 4 + r() * 8, 'rgba(130,112,96,0.5)');
  } else if (kind === 'pine') {
    fill('rgb(72,56,46)');
    for (let y = 0; y < H; y += 14 + r() * 10) for (let x = 0; x < W; x += 12 + r() * 8)
      blob(x + r() * 5, y + r() * 6, 5 + r() * 3, 6 + r() * 5, rgb([176, 120, 90], 0.75 + r() * 0.4));
  } else if (kind === 'redwood') {
    fill('rgb(150,82,60)');
    for (let i = 0; i < 26; i++) crack(r() * W, rgb([70, 32, 22], 0.8 + r() * 0.4), 3, 1 + r() * 2.5);
    for (let i = 0; i < 14; i++) crack(r() * W, 'rgba(176,104,78,0.7)', 2, 1);
  } else if (kind === 'broadleaf') {
    fill('rgb(150,148,140)');
    for (let i = 0; i < 30; i++) blob(r() * W, r() * H, 4 + r() * 10, 3 + r() * 8, `rgba(${r() < 0.5 ? '120,124,112' : '178,176,166'},0.45)`);
    for (let y = 0; y < H; y += 18 + r() * 30) { g.fillStyle = 'rgba(90,88,82,0.35)'; g.fillRect(0, y, W, 1.5); }
  } else {      // oak, the cones, scrub: dark, furrowed
    const base = { oak: [96, 86, 74], conifer: [112, 92, 76] }[kind] || [100, 88, 76];
    fill(rgb(base));
    for (let i = 0; i < 18; i++) crack(r() * W, rgb(base, 0.45), 6, 2 + r() * 3);
    for (let i = 0; i < 14; i++) crack(r() * W, rgb(base, 1.3), 4, 1);
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(1, 3);
  t.colorSpace = THREE.SRGBColorSpace;
  return (barks[kind] = t);
}

export const LEAFY_MODELS = { eucalypt: eucalyptModel, pine: pineModel, oak: oakModel, broadleaf: broadleafModel,
  conifer: coniferModel, redwood: redwoodModel, shrub: shrubModel };

// A leaf crown's material changes for a MeshLambertMaterial (map: leafAtlas, alphaTest, double
// sided, vertex colours): the instance's colour tints the leaves only, brightened (the kinds'
// colours are dark: they were made for the solid crowns' darker shading). Call from the
// material's onBeforeCompile, after the other changes. leafOff (a uniform, 0 in leaf .. 1 bare;
// trees.js leafOff): for the trees that lose their leaves: they brown, then fall a clump at a
// time (cells of 1.2 m), leaving the limbs.
export function leafShader(sh, leafOff = null) {
  const chunk = THREE.ShaderChunk.color_vertex;
  if (!chunk.includes('vColor.xyz *= instanceColor.xyz;') || !sh.vertexShader.includes('#include <color_vertex>')) throw new Error('leafShader: shader changed ' + chunk.includes('vColor.xyz *= instanceColor.xyz;') + ' ' + sh.vertexShader.includes('#include <color_vertex>'));
  sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nattribute float leaf;')
    .replace('#include <color_vertex>', chunk.replace('vColor.xyz *= instanceColor.xyz;', 'vColor.xyz *= mix(vec3(1.0), instanceColor.xyz * 2.6, leaf);'));
  // a card's normal is the crown's outward one (build), both faces: two-sided, three turns it round
  // for the back face, and the cards seen from behind were lit from inside, nearly black (a
  // spruce's near half dark, its sprays all facing one way)
  if (!sh.fragmentShader.includes('#include <normal_fragment_begin>')) throw new Error('leafShader: no normal_fragment_begin');
  sh.fragmentShader = sh.fragmentShader.replace('#include <normal_fragment_begin>',
    '#include <normal_fragment_begin>\n#ifdef DOUBLE_SIDED\n\tnormal *= faceDirection;\n#endif');
  if (leafOff) leafFall(sh, leafOff);
}

// The leaves falling (see leafShader), also for the shadows' depth material (with depth, no
// colour: the shadows lose the leaves with the crown).
export function leafFall(sh, leafOff, depth = false) {
  sh.uniforms.leafOff = leafOff;
  if (depth) sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nattribute float leaf;');
  sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying float vLeaf;\nvarying vec3 vLeafW;')
    .replace('#include <project_vertex>', `#include <project_vertex>
      {
        mat4 wm = modelMatrix;
        #ifdef USE_INSTANCING
          wm = modelMatrix * instanceMatrix;
        #endif
        vLeafW = (wm * vec4(transformed, 1.0)).xyz;
        vLeaf = leaf;
      }`);
  sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying float vLeaf;\nvarying vec3 vLeafW;\nuniform float leafOff;')
    .replace(depth ? '#include <alphatest_fragment>' : '#include <color_fragment>', `${depth ? '#include <alphatest_fragment>' : '#include <color_fragment>'}
      if (vLeaf > 0.5 && leafOff > 0.0) {
        vec3 c = floor(mod(vLeafW, 4096.0) / 1.2);
        float h = fract(sin(dot(c, vec3(12.9898, 78.233, 37.719))) * 43758.5453);
        if (h < leafOff * 1.05 - 0.05) discard;
        ${depth ? '' : 'diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.62, 0.42, 0.2) * (0.6 + 0.5 * h), smoothstep(0.0, 0.5, leafOff) * 0.75);'}
      }`);
}
