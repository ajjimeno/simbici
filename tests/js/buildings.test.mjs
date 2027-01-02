// Building geometry (simbici/web/buildings.js) under node, run by tests/test_buildings.py:
// every roof shape is closed and sane, sits on its walls, gables follow roof:orientation and
// the long side, and the window rows match the storeys.
import assert from 'node:assert/strict';

const B = await import(new URL('../../simbici/web/buildings.js', import.meta.url));
const { Mesher, addBuilding, analyse, roofPlan, cell, earClip, cleanRing } = B;

const rect = (w, d, x0 = 0, z0 = 0) => [[x0, z0], [x0 + w, z0], [x0 + w, z0 + d], [x0, z0 + d]];
const rot = (ring, deg) => { const a = deg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a); return ring.map(([x, z]) => [x * c - z * s, x * s + z * c]); };
const octagon = (r) => Array.from({ length: 8 }, (_, i) => [r * Math.cos(i * Math.PI / 4), r * Math.sin(i * Math.PI / 4)]);
const BASE = 100;

function build(b, ring, opts = {}) {
  const m = new Mesher(opts.textured ?? true);
  const r = addBuilding(m, { ...b }, ring, BASE, { region: 'other', street: [0, -50], ...opts });
  return { m, r, tris: tris(m) };
}

function tris(m) {
  const out = [], p = m.pos, n = m.nor;
  for (let i = 0; i < m.n; i += 3) {
    out.push({ v: [0, 1, 2].map(k => [p[(i + k) * 3], p[(i + k) * 3 + 1], p[(i + k) * 3 + 2]]),
      n: [n[i * 3], n[i * 3 + 1], n[i * 3 + 2]], tile: m.tile ? m.tile[i] : -1,
      uv: m.uv ? [0, 1, 2].map(k => [m.uv[(i + k) * 2], m.uv[(i + k) * 2 + 1]]) : null });
  }
  return out;
}

const area3 = (t) => {
  const [a, b, c] = t.v;
  const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2], vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
  return [(uy * vz - uz * vy) / 2, (uz * vx - ux * vz) / 2, (ux * vy - uy * vx) / 2];
};
const footArea = (ring) => { let a = 0; for (let i = 0; i < ring.length; i++) { const [x1, z1] = ring[i], [x2, z2] = ring[(i + 1) % ring.length]; a += x1 * z2 - x2 * z1; } return Math.abs(a) / 2; };

// Closed, with no floor: the area vectors of all faces add up to the missing floor's, i.e.
// (0, footprint area, 0), and every face is outward (stored normal = winding).
function assertClosed(tri, ring, what) {
  const doorCells = new Set(B.WALLS.map(w => cell.door(w)));
  const s = [0, 0, 0];
  for (const t of tri) {
    for (const p of t.v) for (const c of p) assert.ok(Number.isFinite(c), `${what}: NaN vertex`);
    const A = area3(t), L = Math.hypot(...A);
    assert.ok(L > 0, `${what}: degenerate triangle`);
    const dot = (A[0] * t.n[0] + A[1] * t.n[1] + A[2] * t.n[2]) / L;
    assert.ok(dot > 0.999, `${what}: normal against the winding`);
    if (doorCells.has(t.tile)) continue;        // the door is a decal in front of the wall
    s[0] += A[0]; s[1] += A[1]; s[2] += A[2];
  }
  const fa = footArea(ring);
  assert.ok(Math.abs(s[0]) < 1e-6 * fa + 1e-6 && Math.abs(s[2]) < 1e-6 * fa + 1e-6, `${what}: not closed (${s.map(v => v.toFixed(4))})`);
  assert.ok(Math.abs(s[1] - fa) < 1e-4 * fa, `${what}: roof/walls don't close over the footprint (${s[1].toFixed(3)} vs ${fa.toFixed(3)})`);
}

// Every wall corner at the top of the walls meets the roof: the roof's lowest vertices sit at
// the eaves or above, and no roof vertex is outside the footprint's box.
function assertRoofOnWalls(res, ring, what, bulge = false) {
  const { tris: tri, r } = res;
  const roofCells = new Set(B.ROOFS.map(x => cell.roof(x)));
  const roof = tri.filter(t => roofCells.has(t.tile));
  assert.ok(roof.length, `${what}: no roof`);
  const xs = ring.map(p => p[0]), zs = ring.map(p => p[1]);
  let lo = Infinity, hi = -Infinity, cover = 0;
  for (const t of roof) for (const p of t.v) {
    lo = Math.min(lo, p[1]); hi = Math.max(hi, p[1]);
    if (!bulge) assert.ok(p[0] >= Math.min(...xs) - 1e-6 && p[0] <= Math.max(...xs) + 1e-6 && p[2] >= Math.min(...zs) - 1e-6 && p[2] <= Math.max(...zs) + 1e-6, `${what}: roof outside the footprint`);
  }
  for (const t of roof) cover += Math.abs(area3(t)[1]);
  assert.ok(Math.abs(lo - r.eave) < 1e-6, `${what}: roof starts at ${lo}, eaves at ${r.eave}`);
  assert.ok(hi >= r.eave - 1e-9, `${what}: roof below the walls`);
  if (!bulge) assert.ok(Math.abs(cover - footArea(ring)) < 1e-3 * footArea(ring), `${what}: roof covers ${cover.toFixed(2)} of ${footArea(ring).toFixed(2)} m²`);
  // the walls' tops are exactly where the roof is along the outline
  const wallTop = Math.max(...tri.filter(t => !roofCells.has(t.tile)).flatMap(t => t.v.map(p => p[1])));
  assert.ok(Math.abs(wallTop - Math.max(r.eave, Math.min(hi, wallTop))) < 1e-6, `${what}: wall top ${wallTop}`);
  return { lo, hi };
}

// --- every roof shape on a rectangle, a rotated rectangle and (where it fits) an octagon
const SHAPES = ['flat', 'gabled', 'hipped', 'half-hipped', 'pyramidal', 'skillion', 'gambrel', 'mansard', 'round', 'dome', 'onion'];
for (const shape of SHAPES) {
  for (const [name, ring] of [['rect', rect(14, 8)], ['rotated', rot(rect(14, 8, -7, -4), 33)], ['square', rect(9, 9)], ['octagon', octagon(6)]]) {
    const b = { k: 'house', h: 6, r: shape };
    const res = build(b, ring);
    const what = `${shape} on ${name}`;
    assert.ok(res.r, `${what}: nothing built`);
    assertClosed(res.tris, ring, what);
    if (res.r.shape !== 'flat') {
      const { hi } = assertRoofOnWalls(res, ring, what, shape === 'onion');   // an onion bulges out
      assert.ok(hi > res.r.eave + 0.3 && hi <= res.r.eave + res.r.rh + 1e-3, `${what}: ridge ${hi - res.r.eave} for roof height ${res.r.rh}`);
    }
    if (['gabled', 'hipped', 'pyramidal', 'skillion', 'dome'].includes(shape) && name !== 'octagon') assert.equal(res.r.shape, shape, what);
  }
}
console.log(`ok: ${SHAPES.length} roof shapes closed and on their walls`);

// --- a mapped roof height is the roof's height; untextured (low quality) builds the same shape
{
  const { r, tris: t } = build({ k: 'house', h: 5, r: 'gabled', rh: 3.5 }, rect(12, 7));
  const top = Math.max(...t.flatMap(x => x.v.map(p => p[1])));
  assert.ok(Math.abs(top - (BASE + 5 + 3.5)) < 1e-9 && r.rh === 3.5);
  const low = build({ k: 'house', h: 5, r: 'gabled', rh: 3.5 }, rect(12, 7), { textured: false });
  assert.equal(low.m.uv, undefined);
  assert.equal(low.tris.length + 2, t.length);       // the same, less the door
  assertClosed(low.tris, rect(12, 7), 'untextured');
}

// --- the gable's ridge runs along the long side, or across it when mapped so
function ridgeDir(res) {
  const pts = res.tris.flatMap(t => t.v);
  const hi = Math.max(...pts.map(p => p[1]));
  const top = pts.filter(p => p[1] > hi - 1e-6);
  const xs = top.map(p => p[0]), zs = top.map(p => p[2]);
  return (Math.max(...xs) - Math.min(...xs)) > (Math.max(...zs) - Math.min(...zs)) ? 'x' : 'z';
}
assert.equal(ridgeDir(build({ k: 'house', h: 6, r: 'gabled' }, rect(16, 7))), 'x');
assert.equal(ridgeDir(build({ k: 'house', h: 6, r: 'gabled' }, rect(7, 16))), 'z');
assert.equal(ridgeDir(build({ k: 'house', h: 6, r: 'gabled', ro: 'across' }, rect(16, 7))), 'z');
assert.equal(ridgeDir(build({ k: 'house', h: 6, r: 'gabled', ro: 'along' }, rect(7, 16))), 'z');
{   // a ring along 30°: the ridge too
  const res = build({ k: 'house', h: 6, r: 'gabled' }, rot(rect(16, 7, -8, -3.5), 30));
  const pts = res.tris.flatMap(t => t.v), hi = Math.max(...pts.map(p => p[1]));
  const top = pts.filter(p => p[1] > hi - 1e-6);
  let far = [top[0], top[0]], d = 0;
  for (const a of top) for (const b of top) { const e = Math.hypot(a[0] - b[0], a[2] - b[2]); if (e > d) { d = e; far = [a, b]; } }
  const ang = Math.atan2(far[1][2] - far[0][2], far[1][0] - far[0][0]) * 180 / Math.PI;
  assert.ok(Math.abs(((ang % 180) + 180) % 180 - 30) < 0.5, `ridge at ${ang}°`);
}
// skillion: high side opposite roof:direction (the way it faces); 180 = facing south (+z)
{
  const res = build({ k: 'shed', h: 3, r: 'skillion', rd: 180, rh: 1 }, rect(6, 4));
  const roof = res.tris.filter(t => t.tile === cell.roof(res.r.roof)).flatMap(t => t.v);
  const north = roof.filter(p => p[2] < 1e-6), south = roof.filter(p => p[2] > 4 - 1e-6);
  assert.ok(Math.min(...north.map(p => p[1])) > Math.max(...south.map(p => p[1])) + 0.9, 'skillion slopes to the south');
}
console.log('ok: gables follow the long side and roof:orientation, skillions roof:direction');

// --- windows: one row per storey, whole bays across every side
for (const [b, levels] of [[{ k: 'apartments', h: 15.6, lv: 5, r: 'flat' }, 5], [{ k: 'house', h: 9, r: 'flat' }, 3],
  [{ k: 'office', h: 36, lv: 10, r: 'flat', wm: 'glass' }, 10], [{ k: 'house', h: 3.2, r: 'gabled' }, 1]]) {
  const res = build(b, rect(12, 9));
  assert.equal(res.r.levels, levels);
  const wallCell = cell.window(res.r.wall);
  const walls = res.tris.filter(t => t.tile === wallCell);
  assert.ok(walls.length >= 8, 'window walls');
  for (const t of walls) for (let k = 0; k < 3; k++) {
    const y = t.v[k][1], v = t.uv[k][1];
    assert.ok(Math.abs(v - (y - BASE) / (b.h / levels)) < 1e-6, 'v counts storeys from the ground');
  }
  const vTop = Math.max(...walls.flatMap(t => t.uv.map(u => u[1])));
  assert.ok(Math.abs(vTop - levels) < 1e-6, `${levels} rows of windows, got ${vTop}`);
  for (const t of walls) for (const u of t.uv) assert.ok(Math.abs(u[0] - Math.round(u[0])) < 1e-9, 'whole bays across a wall');
}
{   // windowless kinds and gable ends get the plain wall; the door faces the street
  const barn = build({ k: 'barn', h: 5, r: 'gabled' }, rect(20, 10));
  assert.ok(!barn.tris.some(t => B.WALLS.some(w => t.tile === cell.window(w))), 'no windows on a barn');
  const house = build({ k: 'house', h: 6, r: 'gabled', wm: 'brick' }, rect(14, 8), { street: [7, 30] });
  const gable = house.tris.filter(t => t.tile === cell.plain('brick'));
  assert.ok(gable.length >= 2 && gable.every(t => t.v.every(p => p[1] >= BASE + 6 - 1e-9)), 'gable ends above the eaves');
  const door = house.tris.filter(t => t.tile === cell.door('brick'));
  assert.equal(door.length, 2);
  assert.ok(door.every(t => t.v.every(p => p[2] > 8)), 'door on the side facing the road');
  assert.ok(door.every(t => t.n[2] > 0.99), 'door faces out');
}
console.log('ok: window rows match storeys');

// --- parts start above the ground (min_height) and are closed with an underside
{
  const ring = rect(6, 6);
  const res = build({ k: 'yes', h: 20, mh: 12, r: 'pyramidal', pt: 1 }, ring);
  const ys = res.tris.flatMap(t => t.v.map(p => p[1]));
  assert.ok(Math.abs(Math.min(...ys) - (BASE + 12)) < 1e-9, 'a part starts at min_height');
  const s = [0, 0, 0];
  for (const t of res.tris) { if (B.WALLS.some(w => t.tile === cell.door(w))) continue; const A = area3(t); s[0] += A[0]; s[1] += A[1]; s[2] += A[2]; }
  assert.ok(Math.hypot(...s) < 1e-6, 'a part is fully closed');
}
// --- a church gets a bell tower unless one is mapped, a spire if tagged
{
  const ring = rect(30, 12);
  const plain = build({ k: 'church', h: 12 }, ring), none = build({ k: 'church', h: 12, tw: 'no' }, ring), spire = build({ k: 'church', h: 12, tw: 'spire' }, ring);
  const top = (res) => Math.max(...res.tris.flatMap(t => t.v.map(p => p[1])));
  assert.ok(top(plain) > top(none) + 5, 'bell tower above the nave');
  assert.ok(top(spire) > top(plain) + 5, 'a spire is taller');
  assert.equal(none.r.shape, 'gabled');
}
// --- guesses: houses pitched, big or complex buildings flat, compact ones pyramidal
{
  const info = (ring) => { const i = analyse(cleanRing(ring)); i.ring = cleanRing(ring); return i; };
  assert.equal(roofPlan({ k: 'house', h: 6 }, info(rect(12, 8)), 'other', 0.9).shape, 'gabled');
  assert.equal(roofPlan({ k: 'house', h: 6 }, info(rect(12, 8)), 'au', 0.1).shape, 'hipped');
  assert.equal(roofPlan({ k: 'commercial', h: 8 }, info(rect(40, 30)), 'other', 0.5).shape, 'flat');
  assert.equal(roofPlan({ k: 'yes', h: 6, pt: 1 }, info(rect(12, 8)), 'other', 0.9).shape, 'flat');   // a part
  assert.equal(roofPlan({ k: 'house', h: 6 }, info(rect(60, 40)), 'other', 0.5).shape, 'flat');
  assert.equal(roofPlan({ k: 'house', h: 6 }, info(octagon(6)), 'other', 0.9).shape, 'pyramidal');
  const ell = [[0, 0], [20, 0], [20, 6], [6, 6], [6, 20], [0, 20]];
  assert.equal(roofPlan({ k: 'house', h: 6 }, info(ell), 'other', 0.9).shape, 'flat');
  assert.equal(roofPlan({ k: 'house', h: 6, r: 'gabled' }, info(ell), 'other', 0.9).shape, 'flat');   // can't sit on it
  // an L-shaped flat roof is still closed (ear clipping, concave)
  assertClosed(build({ k: 'house', h: 6 }, ell).tris, ell, 'L-shaped flat');
  assert.equal(earClip(ell).length, ell.length - 2);
}
console.log('ok: parts, church towers, guessed roofs');
// --- occlusion heights: walls carry metres above their foot and below the eaves; roofs never
// darken; gable ends and parts in the air are left out; the glass in the shader is the blue
{
  const occ = (res) => {
    const { m } = res, out = [];
    for (let i = 0; i < m.n; i++) out.push({ y: m.pos[i * 3 + 1], ny: m.nor[i * 3 + 1], nx: m.nor[i * 3], foot: m.oc[i * 2], eave: m.oc[i * 2 + 1] });
    return out;
  };
  const gab = build({ k: 'house', h: 6, r: 'gabled', ro: 'along' }, rect(12, 8));
  const vs = occ(gab);
  const walls = vs.filter(v => Math.abs(v.ny) < 1e-6), roof = vs.filter(v => v.ny > 0.05);
  assert.ok(walls.length && roof.length);
  for (const v of roof) assert.ok(v.foot >= 99 && v.eave >= 99, 'a roof is never darkened');
  for (const v of walls) assert.ok(Math.abs(v.foot - (v.y - BASE)) < 1e-4, 'foot: metres above the ground');
  // the long sides (normals across x for a ridge along x... whichever): the sides that the roof
  // comes down to have their eaves at the top of the walls; the gable ends have none
  const eaveSides = walls.filter(v => v.eave < 99), gableEnds = walls.filter(v => v.eave >= 99);
  assert.ok(eaveSides.length && gableEnds.length, 'both eave sides and gable ends');
  for (const v of eaveSides) assert.ok(Math.abs(v.eave - (BASE + 6 - v.y)) < 1e-4, 'eave: metres below the eaves');
  const dirs = new Set(eaveSides.map(v => Math.round(Math.abs(v.nx))));
  assert.equal(dirs.size, 1, 'eaves on two opposite sides only');
  // hipped: every side has eaves
  for (const v of occ(build({ k: 'house', h: 6, r: 'hipped' }, rect(12, 8))).filter(v => Math.abs(v.ny) < 1e-6)) assert.ok(v.eave < 99);
  // a part in the air: no foot shade
  for (const v of occ(build({ k: 'yes', h: 10, mh: 4, r: 'flat', pt: 1 }, rect(6, 6))).filter(v => Math.abs(v.ny) < 1e-6)) assert.ok(v.foot >= 99);
  // untextured: no occlusion array at all
  assert.equal(build({ k: 'house', h: 6 }, rect(10, 8), { textured: false }).m.oc, undefined);
  assert.match(B.ATLAS_GLSL.light, /outgoingLight/);
}
console.log('ok: occlusion heights');
// --- the atlas's glass goes to alpha (0: glass), rows bottom first
{
  // 1 x 2 pixels: top a grey wall, bottom a window pane (blue-tinted)
  const px = B.atlasPixels(new Uint8ClampedArray([200, 200, 200, 255, 32, 42, 58, 255]), 1, 2);
  assert.deepEqual([...px.slice(0, 4)], [32, 42, 58, 0], 'the bottom row first, glass: alpha 0');
  assert.deepEqual([...px.slice(4, 8)], [200, 200, 200, 255], 'a grey wall stays opaque');
  const brown = B.atlasPixels(new Uint8ClampedArray([92, 64, 46, 255]), 1, 1);
  assert.equal(brown[3], 255, 'a wooden door is not glass');
}
console.log('ok: glass in the atlas alpha');
// --- roof colours from the aerial picture: the median inside the (shrunk) footprint, trees
// and shadow left out, null when there is too little roof; roofV covers the roof's vertices
{
  const W = 40, px = new Uint8Array(W * W * 4);
  const fill = (x0, y0, x1, y1, rgb) => { for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) px.set([...rgb, 255], (y * W + x) * 4); };
  fill(0, 0, W, W, [90, 110, 70]);                  // lawn all round
  fill(10, 10, 30, 30, [180, 80, 60]);              // a red-tiled roof, 20 x 20 px
  fill(18, 18, 20, 20, [30, 60, 30]);               // a small tree over it
  const sq = [[10, 10], [30, 10], [30, 30], [10, 30]];
  const c = B.sampleRoof(px, W, W, sq);
  // the roof's red (#b4503c), a little more saturated: not the lawn or the tree
  const sat = (h) => { const v = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)), l = 0.299 * v[0] + 0.587 * v[1] + 0.114 * v[2];
    return B.hexRgb('#' + v.map((x) => Math.round(Math.min(255, Math.max(0, l + (x - l) * B.ROOF_SATURATION))).toString(16).padStart(2, '0')).join('')); };
  assert.deepEqual(c, sat('#b4503c'), 'the roof red, not the lawn or the tree');
  // the outline a few pixels off the picture: the shrunk footprint still lands on the roof
  assert.deepEqual(B.sampleRoof(px, W, W, sq.map(([x, y]) => [x + 3, y - 2])), c);
  // all trees: no colour
  assert.equal(B.sampleRoof(px, W, W, [[0, 0], [8, 0], [8, 8], [0, 8]]), null);
  // off the picture, or mostly off it
  assert.equal(B.sampleRoof(px, W, W, [[50, 50], [60, 50], [60, 60]]), null);
  assert.equal(B.sampleRoof(px, W, W, [[30, 10], [50, 10], [50, 30], [30, 30]].map(([x, y]) => [x + 4, y])), null);
  // a shaded slope: the darker third is left out, the sunlit side's colour comes back
  fill(10, 10, 20, 30, [120, 50, 40]);
  assert.deepEqual(B.sampleRoof(px, W, W, sq), sat('#b4503c'));
  // a corner of a bigger picture: W is the row length, H the rows
  const sub = new Uint8Array(20 * 10 * 4);
  for (let y = 0; y < 10; y++) for (let x = 0; x < 20; x++) sub.set([200, 200, 210, 255], (y * 20 + x) * 4);
  assert.deepEqual(B.sampleRoof(sub, 20, 10, [[2, 2], [18, 2], [18, 8], [2, 8]]), sat('#c8c8d2'));
  // roofV: the roof's vertices, after the walls
  const res = build({ k: 'house', h: 6, r: 'gabled' }, rect(12, 8));
  const [a, b] = res.r.roofV;
  assert.ok(b > a && a > 0 && b <= res.m.n);
  for (let i = a; i < b; i++) assert.ok(res.m.nor[i * 3 + 1] > 0.05, 'only roof faces');
  assert.equal(res.r.roofMapped, false);
  assert.equal(build({ k: 'house', h: 6, rc: '#336699' }, rect(12, 8)).r.roofMapped, true);
}
console.log('ok: roof colours from the aerial picture');
// --- shop fronts (osm.py: sh): the street side's ground floor in shop windows with the door in
// the middle, a sign band, an awning for a café; still closed; none without a street
{
  const ring = rect(12, 8);                     // the street is at z = -50: the side z = 0 faces it
  const cafe = build({ k: 'retail', h: 9, lv: 3, sh: 'food' }, ring);
  assertClosed(cafe.tris, ring, 'café');
  const shopT = cafe.tris.filter(t => t.tile === cell.shopWindow || t.tile === cell.shopDoor);
  assert.equal(shopT.filter(t => t.tile === cell.shopDoor).length, 2, 'one door bay');
  assert.equal(shopT.length, 2 * 4, 'four bays on 12 m');
  for (const t of shopT) {
    assert.ok(t.n[2] < -0.99, 'on the street side');
    for (const p of t.v) assert.ok(p[1] >= BASE - 1e-6 && p[1] <= BASE + 3 + 1e-6, 'the ground floor');
  }
  assert.equal(cafe.tris.filter(t => B.WALLS.some(w => t.tile === cell.door(w))).length, 0, 'no house door as well');
  const sheets = cafe.tris.filter(t => t.tile === -1 && !(Math.abs(t.n[1]) > 0.99));
  const awning = sheets.filter(t => Math.abs(t.n[1]) > 0.3);
  assert.ok(awning.length > 20, 'a striped awning');
  for (const t of awning) for (const p of t.v) assert.ok(p[2] < 0.01 && p[2] > -1.5, 'over the pavement');
  // the windows above still start a storey up
  const upper = cafe.tris.filter(t => t.tile === cell.window(cafe.r.wall) && t.n[2] < -0.99);
  assert.ok(upper.length && upper.every(t => t.v.every(p => p[1] >= BASE + 3 - 1e-6)));
  // a shop: a sign, an awning only sometimes; none without a street to face
  const shop = build({ k: 'retail', h: 3, sh: 'shop' }, ring);
  assertClosed(shop.tris, ring, 'shop');
  assert.ok(shop.tris.some(t => t.tile === cell.shopWindow));
  const none = build({ k: 'retail', h: 3, sh: 'shop' }, ring, { street: null });
  assert.ok(!none.tris.some(t => t.tile === cell.shopWindow || t.tile === cell.shopDoor));
}
console.log('ok: shop fronts');
// --- a theatre (osm.py: sh 'theatre'): cream walls, doors under a marquee on the street side,
// a blade sign and pilasters; a big one gets a domed tower at each end of its front
{
  const ring = rect(30, 40);
  const th = build({ k: 'hall', h: 18, sh: 'theatre' }, ring, { gap: 8 });
  const plain = build({ k: 'hall', h: 18 }, ring, { gap: 8 });
  const doors = th.tris.filter(t => t.tile === cell.shopDoor);
  assert.ok(doors.length >= 2 * 6, 'glass doors along the front');
  for (const t of doors) assert.ok(t.n[2] < -0.99 && t.v.every(p => p[1] <= BASE + 3.4 + 1e-3), 'on the ground floor, street side');
  const marquee = th.tris.filter(t => t.tile === -1 && t.n[1] < -0.99);
  assert.ok(marquee.length && marquee.every(t => t.v.every(p => p[2] < 0.1 && p[2] > -3.3)), 'a lit marquee over the pavement');
  const topOf = (res) => Math.max(...res.tris.flatMap(t => t.v.map(p => p[1])));
  assert.ok(topOf(th) > BASE + 18 + 4, 'towers over the roof');
  assert.ok(th.tris.length > plain.tris.length + 100);
  assert.equal(th.tris.filter(t => B.WALLS.some(w => t.tile === cell.door(w)) && t.v.every(p => p[1] < BASE + 4)).length, 0, 'no house door');
  // a small cinema: a front, no towers; without a street, none
  const small = build({ k: 'yes', h: 8, sh: 'theatre' }, rect(12, 20), { gap: 5 });
  assert.ok(small.tris.some(t => t.tile === cell.shopDoor));
  assert.ok(Math.abs(topOf(small) - topOf(build({ k: 'yes', h: 8 }, rect(12, 20), { gap: 5 }))) < 1e-3, 'no towers');
  const none = build({ k: 'hall', h: 18, sh: 'theatre' }, ring, { street: null });
  assert.ok(!none.tris.some(t => t.tile === cell.shopDoor));
}
console.log('ok: theatres');
// --- the awning keeps 2.2 m clear overhead and half a metre off the road
{
  const ring = rect(12, 8);
  const awning = (res) => res.tris.filter(t => t.tile === -1 && Math.abs(t.n[1]) > 0.3 && Math.abs(t.n[1]) < 0.999 || (t.tile === -1 && t.v.some(p => p[2] < -0.2)));
  const ys = (res) => awning(res).flatMap(t => t.v.map(p => p[1]));
  const wide = build({ k: 'retail', h: 3, sh: 'food' }, ring);
  assert.ok(awning(wide).length && Math.min(...ys(wide)) >= BASE + 2.2 - 1e-3);
  const near = build({ k: 'retail', h: 3, sh: 'food' }, ring, { gap: 1.5 });
  assert.ok(awning(near).length && awning(near).every(t => t.v.every(p => p[2] >= -1.0 - 1e-3)), 'reaches 1 m: half a metre short of the road');
  assert.equal(awning(build({ k: 'retail', h: 3, sh: 'food' }, ring, { gap: 1.0 })).length, 0, 'no room: none');
  assert.equal(awning(build({ k: 'retail', h: 2.6, lv: 1, sh: 'food' }, ring)).length, 0, 'too low: none');
}
console.log('ok: awning clearance');

// --- on ground falling away behind: the floor at the front's ground, the walls down to the lowest
{
  const minY = (res) => Math.min(...res.tris.flatMap(t => t.v.map(p => p[1])));
  const shop = (opts) => build({ k: 'retail', h: 3, sh: 'shop' }, rect(12, 8), opts);
  assert.ok(Math.abs(minY(shop()) - (BASE - 3)) < 1e-4, 'level ground: 3 m below');
  const fall = shop({ low: BASE - 2.4 });
  assert.ok(Math.abs(minY(fall) - (BASE - 5.4)) < 1e-4, 'walls reach 3 m below the lowest ground');
  const front = fall.tris.filter(t => t.tile === cell.shopWindow || t.tile === cell.shopDoor);
  assert.ok(front.length && Math.min(...front.flatMap(t => t.v.map(p => p[1]))) >= BASE - 1e-4, 'shop windows from the front ground up');
  assert.ok(Math.abs(minY(shop({ low: BASE + 2 })) - (BASE - 3)) < 1e-4, 'a higher back: still 3 m below the front');
}
console.log('ok: floor at the front');

// the atlas draws for every region, each region's windows its own way
{
  const calls = {};
  const ctx = (region) => new Proxy({}, {
    get: (o, k) => k === 'createLinearGradient' ? () => ({ addColorStop() {} })
      : typeof k === 'string' && /^[a-z]/i.test(k) && !['fillStyle', 'strokeStyle', 'lineWidth'].includes(k)
        ? (...a) => { (calls[region] ??= []).push(k + ':' + a.map(v => Math.round(v)).join(',')); } : o[k],
    set: (o, k, v) => { o[k] = v; return true; },
  });
  for (const r of ['med', 'na', 'au', 'other']) B.drawAtlas(ctx(r), r);
  const sig = (r) => calls[r].join('|');
  assert.notEqual(sig('med'), sig('other'));
  assert.notEqual(sig('na'), sig('other'));
  assert.notEqual(sig('au'), sig('other'));
  console.log('ok: regional facades');
}

// balconies: on floors 1.., none over a narrow pavement, a run per floor or one a bay
{
  const { balconyPlan } = await import('../../simbici/web/buildings.js');
  const each = balconyPlan(20, 6, 5, 3, 7, 5), run = balconyPlan(20, 6, 5, 3, 9, 5);
  assert.ok(each.length > 12 && each.every((b) => b.y > 2 && b.t0 > 0 && b.t1 < 1 && b.t1 > b.t0 && b.depth <= 0.9), JSON.stringify(each[0]));
  assert.equal(run.length, 4);
  assert.equal(balconyPlan(20, 6, 5, 3, 9, 0.6).length, 0);
  console.log('balconies ok');
}
