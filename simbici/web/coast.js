// Piers and breakwaters (Overture's base map: /api/surface, surface.py) as 3D meshes.
//
// A pier is a deck 1.3 m above the water on posts: an outline mapped as an area is its deck's
// shape; one mapped as a line, a walkway 2.6 m wide along it (a marina's pontoons, a jetty). A
// breakwater (or a groyne) is a mound of big rocks: one mapped as an area gets a rough core to
// its outline with rocks all along the edge; one mapped as a line, rocks heaped 5 m wide along it.
// Points are [x, z] in scene metres; `base` the water's height there (0: the sea).
import * as THREE from 'three';
import { mergeGeometries } from './vendor/jsm/utils/BufferGeometryUtils.js';

export const DECK_Y = 1.3, DECK_T = 0.35, WALK_W = 2.6, POST_EVERY = 4, ROCK_EVERY = 2.2;

// A small, fast, repeatable random number from two coordinates (the same rocks every visit).
export function hash2(x, z) {
  const h = Math.sin(x * 12.9898 + z * 78.233) * 43758.5453;
  return h - Math.floor(h);
}

// Points every `step` metres along a path (closed: back to its start), with the direction there.
export function along(pts, step, closed = false) {
  const out = [], n = pts.length, last = closed ? n : n - 1;
  for (let i = 0; i < last; i++) {
    const [x0, z0] = pts[i], [x1, z1] = pts[(i + 1) % n];
    const L = Math.hypot(x1 - x0, z1 - z0);
    if (L < 1e-6) continue;
    const k = Math.max(1, Math.round(L / step)), ux = (x1 - x0) / L, uz = (z1 - z0) / L;
    for (let j = 0; j < k; j++) out.push([x0 + (x1 - x0) * j / k, z0 + (z1 - z0) * j / k, ux, uz]);
  }
  if (!closed && n) { const [x, z] = pts[n - 1], p = out[out.length - 1]; out.push([x, z, p ? p[2] : 1, p ? p[3] : 0]); }
  return out;
}

// A flat slab of the outline's shape, from y0 to y1.
function slab(ring, y0, y1) {
  const shape = new THREE.Shape(ring.map(([x, z]) => new THREE.Vector2(x, -z)));
  const g = new THREE.ExtrudeGeometry(shape, { depth: y1 - y0, bevelEnabled: false });
  g.rotateX(-Math.PI / 2);
  g.translate(0, y0, 0);
  return g.toNonIndexed();
}

// The pier decks and their posts: { deck, posts } geometries (null when there are none).
export function pierGeometry(areas, lines, base = 0) {
  const decks = [], posts = [];
  const y = base + DECK_Y;
  const post = (x, z) => {
    // five sides and no ends (its top is under the deck, its foot under water): 10 triangles, not 24
    const p = new THREE.CylinderGeometry(0.14, 0.16, DECK_Y + 2.5, 5, 1, true);
    p.translate(x, base + (DECK_Y - 2.5) / 2, z);
    posts.push(p.toNonIndexed());
  };
  for (const ring of areas) {
    if (ring.length < 3) continue;
    decks.push(slab(ring, y - DECK_T, y));
    for (const [x, z] of along(ring, POST_EVERY, true)) post(x, z);
  }
  for (const line of lines) {
    for (let i = 0; i < line.length - 1; i++) {
      const [x0, z0] = line[i], [x1, z1] = line[i + 1], L = Math.hypot(x1 - x0, z1 - z0);
      if (L < 0.2) continue;
      const b = new THREE.BoxGeometry(L + WALK_W * 0.5, DECK_T, WALK_W);
      b.rotateY(-Math.atan2(z1 - z0, x1 - x0));
      b.translate((x0 + x1) / 2, y - DECK_T / 2, (z0 + z1) / 2);
      decks.push(b.toNonIndexed());
    }
    for (const [x, z, ux, uz] of along(line, POST_EVERY)) for (const s of [-1, 1]) post(x - uz * s * WALK_W * 0.42, z + ux * s * WALK_W * 0.42);
  }
  const strip = (list) => list.map((g) => { for (const k of Object.keys(g.attributes)) if (k !== 'position' && k !== 'normal') g.deleteAttribute(k); return g; });
  return { deck: decks.length ? mergeGeometries(strip(decks)) : null, posts: posts.length ? mergeGeometries(strip(posts)) : null };
}

// The breakwaters: { core, rocks: [[x, y, z, size, yaw, shade], ...] }.
export function breakwaterParts(areas, lines, base = 0) {
  const cores = [], rocks = [];
  const rock = (x, z, size, lift = 0) => rocks.push([x, base + lift + size * 0.3, z, size, hash2(z, x) * 6.28, hash2(x + 3.1, z) ]);
  for (const ring of areas) {
    if (ring.length < 3) continue;
    cores.push(slab(ring, base - 2, base + 1.4));
    for (const [x, z] of along(ring, ROCK_EVERY, true)) rock(x, z, 1.3 + hash2(x, z) * 1.1, 0.2);
  }
  for (const line of lines) {
    for (const [x, z, ux, uz] of along(line, ROCK_EVERY)) {
      for (const s of [-1, 0, 1]) {
        const off = s * 1.8 + (hash2(x, z + s) - 0.5) * 0.8;
        rock(x - uz * off, z + ux * off, (s ? 1.2 : 1.6) + hash2(z, x + s) * 0.9, s ? 0 : 0.6);
      }
    }
  }
  const strip = (g) => { for (const k of Object.keys(g.attributes)) if (k !== 'position' && k !== 'normal') g.deleteAttribute(k); return g; };
  return { core: cores.length ? mergeGeometries(cores.map(strip)) : null, rocks };
}

// The longest side's direction of an outline, in [0, pi): the way a field's rows run.
export function rowAngle(ring) {
  let best = 0, ang = 0;
  for (let i = 0; i < ring.length; i++) {
    const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % ring.length], L = Math.hypot(x1 - x0, z1 - z0);
    if (L > best) { best = L; ang = Math.atan2(z1 - z0, x1 - x0); }
  }
  return ((ang % Math.PI) + Math.PI) % Math.PI;
}
