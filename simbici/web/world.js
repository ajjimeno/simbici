// 3D world: real terrain (Terrarium DEM) draped with satellite imagery, the
// route as a road ribbon, procedural trees where the imagery shows forest,
// a rider, sky and a chase camera.
import * as THREE from 'three';
import { Sky } from './vendor/Sky.js';
import { sunVector, golden } from './sun.js';
import { makeFlock, flockAt, FLOCKS, SPAN } from './birds.js';

// Haze thins with height (aerosols, ~1.5 km scale height): the fog's density along each ray is
// the air's mean density on it, exp(-y / HAZE_H) at height y. So from a summit one sees farther,
// and the valleys below lie in their haze. sunLighting scales the density so that a level view
// at the route's start (where the weather's visibility was measured) is as before. Patched
// into three's own fog chunks, so every material with fog has it.
const HAZE_H = 1500;
{
  const C = THREE.ShaderChunk, swap = (k, a, b) => {
    if (!C[k].includes(a)) throw new Error('fog chunk ' + k + ' changed');
    C[k] = C[k].replace(a, b);
  };
  swap('fog_pars_vertex', 'varying float vFogDepth;', 'varying float vFogDepth;\n\tvarying float vFogDy;');
  // the height over the camera: world up in view space (the view matrix's 2nd column) . the offset
  swap('fog_vertex', 'vFogDepth = - mvPosition.z;', 'vFogDepth = - mvPosition.z;\n\tvFogDy = dot(viewMatrix[1].xyz, mvPosition.xyz);');
  swap('fog_pars_fragment', 'varying float vFogDepth;', 'varying float vFogDepth;\n\tvarying float vFogDy;');
  swap('fog_fragment', 'float fogFactor = 1.0 - exp( - fogDensity * fogDensity * vFogDepth * vFogDepth );',
    `float hazeK = exp(-cameraPosition.y / ${HAZE_H.toFixed(1)});
\t\tfloat hazeU = vFogDy / ${HAZE_H.toFixed(1)};
\t\tif (abs(hazeU) > 1e-3) hazeK *= (1.0 - exp(-hazeU)) / hazeU;
\t\tfloat fogFactor = 1.0 - exp( - fogDensity * fogDensity * vFogDepth * vFogDepth * hazeK );`);
}
import { makeRider, figureGeometry } from './rider.js';
import { LEAFY, LEAFY_MODELS, leafAtlas, leafShader, leafFall, trunkPose, barkTexture, stockingColours } from './tree-models.js';
import { coarseTerrainIndex } from './terrain-lod.js';
import { lodPlan, safeColor } from './race.js';
import { layoutLabels, LABEL } from './labels.js';
import { kitLook } from './look.js';
import { lodBands, budgetBands, pickDetail, pickShadow, animStep, roadGap } from './lod.js';
import { CELL as SIGN_CELL, drawSign, drawPaint } from './climb-signs.js';
import { SideRoads, SIDE_LOOKS, sideRoadArrays } from './side-roads.js';
import { embankmentArrays } from './embankment.js';
import { weatherLook } from './weather.js';
import { rideArrays } from './rides.js';
import { powerArrays } from './power.js';
import { railwayArrays } from './railways.js';
import { farBridgeArrays, rgb } from './farbridges.js';
import { levelRevisits } from './revisits.js';
import { UTURN_W, uturnRadius, uturnPath, uturnPathHere, uturnAt, uturnNear } from './uturn.js';
import { Traffic, Passing, passOffset, trafficAt, oncoming, CYCLIST_GAP, CYCLISTS_SHOWN, CYCLISTS_NEAR } from './traffic.js';
import { pavementPeople, summitFans, personAt, personMesh, hairOf, buildOf, PERSON, SHIRTS, TROUSERS, SKIN, HAIRS } from './people.js';
import { parkedCars, parkedOnRoute, carMesh, carTypeOf, CAR_COLOURS, CAR_LEN } from './cars.js';
import { GRASS, cellsNear, grassiness, tuftColour, hash3 } from './grass.js';
import { bendSigns } from './bends.js';
import { placeRoadside, barrierSegments, zebraBars, townCells, pickTrees, OBJECT_KINDS } from './roadside.js';
import { treeRegion, treeMix, pickKind, seaKind, seaCover, treeShape, CONE, groundDryness, bushShape, BUSH_BAND, leafOff, DECIDUOUS } from './trees.js';
import { mergeGeometries } from './vendor/jsm/utils/BufferGeometryUtils.js';
import { hash2, pierGeometry, breakwaterParts, rowAngle } from './coast.js';
import { Mesher, addBuilding, regionOf, drawAtlas, atlasPixels, sampleRoof, ATLAS, ATLAS_GLSL, setTriangulator, hashStr } from './buildings.js';

// roofs and footprints are triangulated with Three.js's earcut (robust on big, odd footprints)
setTriangulator((poly) => THREE.ShapeUtils.triangulateShape(poly.map(([x, z]) => new THREE.Vector2(x, z)), []));

const R = 6378137;
const NEAR_Z = 14, NEAR_SEGS = 128, NEAR_IMG_Z = 16;
const CORE_IMG_Z = 17;   // sharper imagery for the tiles right around the rider
const FRONT_DEPTH = 3;      // m: corners at most this much further from the road than a building's nearest are its front
const FAR_Z = 12, FAR_SEGS = 40, FAR_IMG_Z = 13;
// distant mountains: ~30 km tiles reaching 60-80 km out
const HORIZON_Z = 10, HORIZON_SEGS = 32, HORIZON_IMG_Z = 11;
const TWO_R = 2 * 6371000;   // for the Earth-curvature drop, d^2 / 2R (about 500 m at 80 km)

// Graphics presets. "medium" runs well on recent integrated GPUs.
// Trees: full crowns within treeHiM metres of the camera (at most treeHiMax of them: the
// distance shrinks when a forest has more), a low-poly crown beyond, and past treeThinM only
// every other tree.
const CAR_FULL_M = 150;      // parked cars further than this: no wheels or roof (updateCarLod)
const TREE_LOD = { treeHiM: 280, treeHiMax: 1500, treeThinM: 1100, treeFullM: 90 };   // treeFullM: the finest crown within
const TREES_NEAR_M = 150;   // a tile's trees within this of the road come first (makeTrees)
const ORIGIN = new THREE.Vector3(), UP = new THREE.Vector3(0, 1, 0);
export const QUALITY = {
  // budget tablets (Amazon Fire, entry Android): coarser terrain and imagery, few trees,
  // no antialiasing, 30 fps
  tablet: { maxBuildings: 2500, buildingGlass: false, nearRadius: 1, farRadius: 1, horizonRadius: 0, coreRadius: -1, treeRadius: 0, shadows: 0, pixelRatio: 0.85,
            maxTrees: 500, maxBushes: 0, maxShoreRocks: 500, farBlocks: 0, clouds: false, nearSegs: 64, nearImgZ: 15, antialias: false, maxFps: 30, rider: 'medium', signRange: 350, signRes: 0.5 , sleepers: 0 },
  low:    { nearRadius: 1, farRadius: 1, horizonRadius: 0, coreRadius: -1, treeRadius: 0, shadows: 0,    pixelRatio: 1, maxTrees: 1500, maxBushes: 300, maxShoreRocks: 1200, farBlocks: 2500, clouds: false, rider: 'medium', signRange: 500, signRes: 0.5 , sleepers: 0 },
  medium: { nearRadius: 2, farRadius: 2, horizonRadius: 2, coreRadius: 0,  treeRadius: 1, shadows: 1024, pixelRatio: 1.5, maxTrees: 2500, maxBushes: 800, farBlocks: 6000, clouds: true, signRange: 900, signRes: 1 , sleepers: 2.4 },
  high:   { nearRadius: 2, farRadius: 3, horizonRadius: 2, coreRadius: 1,  treeRadius: 1, shadows: 2048, pixelRatio: 2, maxTrees: 3500, maxBushes: 1500, farBlocks: 12000, clouds: true, signRange: 1400, signRes: 1 , sleepers: 1.6 },
};
const ROAD_HALF = 3.2;
// competitions: instanced figures and name tags at most; how many rider models depends on the
// graphics quality (lod.js LOD_BANDS full)
const GROUP_ADD_M = 2000, GROUP_DROP_M = 2200;   // group riders: drawn within / dropped past
const RACE_MAX = 150, RACE_TAGS = 12, RACE_VIEW_M = 2000;
const MAX_LEAN = 0.5;          // rad (29°): a little past what 0.45 g of cornering needs (24°)
const CAMERA_BANK = 0.3;       // the chase camera rolls this fraction of the rider's lean
const SIGNS_PER_CHUNK = 2;     // climb signs batched per mesh, so far-off ones can be hidden
const _lodC = new THREE.Vector3(), _lodS = new THREE.Sphere(), _lodM = new THREE.Matrix4();

const merc = (lon, lat) => [R * lon * Math.PI / 180,
  R * Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360))];

// Browsers refuse too many simultaneous requests, so tile fetches go through a
// small queue. Higher priority (lower number) = closer to the rider.
const queue = [];
let active = 0;
const MAX_ACTIVE = 12;
function pump() {
  while (active < MAX_ACTIVE && queue.length) {
    queue.sort((a, b) => a.prio - b.prio);
    const job = queue.shift();
    if (job.alive && !job.alive()) { job.resolve(null); continue; }   // tile no longer wanted
    active++;
    job.run().finally(() => { active--; pump(); });
  }
}
// Drop queued downloads for discarded tiles right away (keeps the loading count honest).
function purgeQueue() {
  for (let i = queue.length - 1; i >= 0; i--) {
    const job = queue[i];
    if (job.alive && !job.alive()) { queue.splice(i, 1); job.resolve(null); }
  }
}
// alive(): returns false once the tile was discarded (rider moved on / route changed),
// so stale downloads are dropped instead of delaying the ones that matter.
// A download holds one of the queue's slots only until its bytes are here: decoding the picture
// (slow on a weak tablet or a busy computer) happens after, while the next download runs.
function loadBitmap(url, prio = 5, alive = null) {
  return new Promise((resolve) => {
    queue.push({ prio, alive, resolve, run: async () => {
      let blob = null;
      try {
        const r = await fetch(url);
        if (r.ok) blob = await r.blob();
      } catch { /* offline, refused: no picture */ }
      if (!blob) { resolve(null); return; }
      createImageBitmap(blob).then(resolve, () => resolve(null));    // (not awaited: frees the slot)
    } });
    pump();
  });
}

async function loadDem(z, x, y, prio, alive, depth = 0) {
  const bmp = await loadBitmap(`/tiles/elevation/${z}/${x}/${y}`, prio, alive);
  const out = new Float32Array(256 * 256);
  if (!bmp) return null;
  const c = new OffscreenCanvas(256, 256);
  const g = c.getContext('2d', { willReadFrequently: true });
  g.drawImage(bmp, 0, 0);
  const d = g.getImageData(0, 0, 256, 256).data;
  let empty = 0;
  for (let i = 0, j = 0; i < out.length; i++, j += 4) {
    out[i] = d[j] * 256 + d[j + 1] + d[j + 2] / 256 - 32768;
    if (out[i] < -30000) empty++;
  }
  // Some tiles are published empty (all "no data", e.g. z14 along the prime meridian):
  // rebuild them from the matching quarter of the coarser tile instead of a 32 km deep pit.
  if (empty > out.length / 2 && z > 1 && depth < 4) {
    const parent = await loadDem(z - 1, x >> 1, y >> 1, prio, alive, depth + 1);
    if (!parent) return null;
    const ox = (x & 1) * 128, oy = (y & 1) * 128;
    for (let j = 0; j < 256; j++) for (let i = 0; i < 256; i++)
      out[j * 256 + i] = sampleDem(parent, (ox + (i + 0.5) / 2) / 256, (oy + (j + 0.5) / 2) / 256);
  }
  return out;
}

// Water and beaches under the terrain: a 256x256 RGBA mask per terrain tile, north at the top
// like its DEM and imagery. R: water (the sea, lakes, rivers), G: sand (beaches, dunes), B: the
// sea (laid flat at 0 m). From Overture's base map (/api/surface, surface.py) when the server has
// it; else the sea only, where the elevation tiles hold exactly 0 m (they do over open sea, while
// beaches are 0.5 m and more, polders below 0 and lakes at their own height).
const SURFACE_Z = [13, 10, 8];          // the base map's zoom for near, far and horizon tiles
const surfaceAnswers = new Map();       // "z/x/y" -> Promise of the answer (null: none)
function loadSurface(z, x, y) {
  const key = `${z}/${x}/${y}`;
  let p = surfaceAnswers.get(key);
  if (!p) {
    p = fetch(`/api/surface/${key}`).then((r) => (r.ok ? r.json() : null))
      .then((a) => (a && Array.isArray(a.f) ? a : null)).catch(() => null);      // {off} / {retry}: none
    p.then((a) => { if (!a) setTimeout(() => surfaceAnswers.delete(key), 600000); });   // ask again later
    surfaceAnswers.set(key, p);
    if (surfaceAnswers.size > 400) surfaceAnswers.delete(surfaceAnswers.keys().next().value);
  }
  return p;
}
// The buildings of an Overture buildings tile (zoom 14) as blocks (farbuildings.py), or null.
const farAnswers = new Map();
function loadFarBuildings(x, y) {
  const key = `${x}/${y}`;
  let p = farAnswers.get(key);
  if (!p) {
    p = fetch(`/api/farbuildings/${key}`).then((r) => (r.ok ? r.json() : null))
      .then((a) => (a && Array.isArray(a.b) ? a : null)).catch(() => null);
    p.then((a) => { if (!a) setTimeout(() => farAnswers.delete(key), 600000); });
    farAnswers.set(key, p);
    if (farAnswers.size > 200) farAnswers.delete(farAnswers.keys().next().value);
  }
  return p;
}
// Walls of the far blocks by region: whitewash and cream around the Mediterranean, brick and
// render in Australia, stucco and siding in North America, grey render elsewhere.
const FAR_WALLS = {
  med: [[0.86, 0.83, 0.76], [0.9, 0.88, 0.84], [0.82, 0.72, 0.58], [0.78, 0.76, 0.72]],
  au: [[0.62, 0.42, 0.33], [0.84, 0.8, 0.72], [0.7, 0.55, 0.45], [0.88, 0.87, 0.84]],
  na: [[0.85, 0.8, 0.7], [0.9, 0.9, 0.88], [0.72, 0.68, 0.6], [0.66, 0.6, 0.52]],
  other: [[0.78, 0.76, 0.72], [0.85, 0.83, 0.8], [0.7, 0.66, 0.6]],
};
const SURFACE_FILL = { sand: 'rgb(0,255,0)', water: 'rgb(255,0,0)', sea: 'rgb(255,0,255)' };
async function loadSurfaceMask(z, x, y, level) {
  const bz = Math.min(z, SURFACE_Z[level] ?? 13), sh = z - bz;
  const a = await loadSurface(bz, x >> sh, y >> sh);
  if (!a || !Array.isArray(a.f) || !a.f.length) return a ? 'none' : null;
  const c = new OffscreenCanvas(256, 256), g = c.getContext('2d', { willReadFrequently: true });
  g.fillStyle = '#000';
  g.fillRect(0, 0, 256, 256);          // opaque: an edge pixel's colour is how much of it is covered
  const k = 256 * (1 << sh) / (a.extent || 4096);
  g.setTransform(k, 0, 0, k, -(x - ((x >> sh) << sh)) * 256, -(y - ((y >> sh) << sh)) * 256);
  for (const kind of ['sand', 'water', 'sea']) {         // water over sand, the sea over both (green, paved: below)
    g.fillStyle = SURFACE_FILL[kind];
    for (const [kk, rings] of a.f) {
      if (kk !== kind) continue;
      g.beginPath();
      for (const r of rings) {
        g.moveTo(r[0], r[1]);
        for (let i = 2; i < r.length; i += 2) g.lineTo(r[i], r[i + 1]);
        g.closePath();
      }
      g.fill('evenodd');
    }
  }
  const px = g.getImageData(0, 0, 256, 256).data;
  for (let i = 3; i < px.length; i += 4) px[i] = 0;      // A: the town's (townDensity), none yet
  // the land's use, for the town's ground: R green (never paved), G paved (always)
  const LAND = ['green', 'scrub', 'forest', 'open', 'crop', 'orchard', 'vineyard'];
  const fill = (kinds, col) => {
    g.fillStyle = col;
    for (const [kk, rings] of a.f) {
      if (!kinds.includes(kk)) continue;
      g.beginPath();
      for (const r of rings) {
        g.moveTo(r[0], r[1]);
        for (let i = 2; i < r.length; i += 2) g.lineTo(r[i], r[i + 1]);
        g.closePath();
      }
      g.fill('evenodd');
    }
  };
  const black = () => { g.save(); g.setTransform(1, 0, 0, 1, 0, 0); g.fillStyle = '#000'; g.fillRect(0, 0, 256, 256); g.restore(); };
  if (a.f.some(([kk]) => kk === 'paved' || kk === 'rock' || LAND.includes(kk))) {
    black();
    fill(LAND, 'rgb(255,0,0)');
    fill(['paved'], 'rgb(0,255,0)');
    px.landUse = g.getImageData(0, 0, 256, 256).data;
    // the land's cover, for the trees: R woods (255) or scrub (110), G open ground, B planted
    // (orchards, vineyards)
    black();
    fill(['scrub'], 'rgb(110,0,0)');          // R 110: scrub (shrubs, not trees), under the woods
    fill(['forest'], 'rgb(255,0,0)');
    fill(['open', 'crop', 'rock'], 'rgb(0,255,0)');
    fill(['orchard', 'vineyard'], 'rgb(0,0,255)');
    px.cover = g.getImageData(0, 0, 256, 256).data;
    // the fields' rows (fieldTexture): R crops, B orchards (255) and vineyards (128), G the
    // way their rows run (the outline's longest side, 0..pi); bare rock and scree B 64
    black();
    fill(['rock'], 'rgb(0,0,64)');
    for (const [kk, rings] of a.f) {
      if (kk !== 'crop' && kk !== 'orchard' && kk !== 'vineyard') continue;
      const r0 = rings[0], pts = [];
      for (let i = 0; i < r0.length; i += 2) pts.push([r0[i], r0[i + 1]]);
      const ang = Math.round(rowAngle(pts) / Math.PI * 255);
      g.fillStyle = `rgb(${kk === 'crop' ? 255 : 0},${ang},${kk === 'orchard' ? 255 : kk === 'vineyard' ? 128 : 0})`;
      g.beginPath();
      for (const r of rings) {
        g.moveTo(r[0], r[1]);
        for (let i = 2; i < r.length; i += 2) g.lineTo(r[i], r[i + 1]);
        g.closePath();
      }
      g.fill('evenodd');
    }
    px.fields = g.getImageData(0, 0, 256, 256).data;
    // the orchards and vineyards themselves (rows of trees, of vines), in the tile's pixels
    const ox = (x - ((x >> sh) << sh)) * 256, oy = (y - ((y >> sh) << sh)) * 256;
    px.planted = [];
    for (const [kk, rings] of a.f) {
      if (kk !== 'orchard' && kk !== 'vineyard') continue;
      const rr = rings.map((r) => r.map((c, i) => c * k - (i % 2 ? oy : ox)));
      if (rr.some((r) => r.some((c) => c > -8 && c < 264))) px.planted.push([kk, rr]);
    }
  }
  // cliffs (lines, the top on their left), in the tile's pixels: terrainGeometry makes them steep
  const ox = (x - ((x >> sh) << sh)) * 256, oy = (y - ((y >> sh) << sh)) * 256;
  px.cliffs = [];
  for (const f of a.f) {
    if (f[0] !== 'cliff' || !f[2]) continue;
    for (const l of f[1]) {
      const ll = l.map((c, i) => c * k - (i % 2 ? oy : ox));
      if (ll.some((c) => c > -8 && c < 264)) px.cliffs.push(ll);
    }
  }
  return px;
}
// The tile's mask: Overture's, else the DEM's exact 0 m as the sea; null when it has neither.
export function surfaceMask(dem, overture) {
  if (overture && overture !== 'none') return overture;
  if (overture === 'none' || !dem) return null;          // the base map says: no water here
  let px = null;
  for (let i = 0; i < dem.length; i++)
    if (dem[i] === 0) { (px || (px = new Uint8ClampedArray(dem.length * 4)))[i * 4] = 255; px[i * 4 + 2] = 255; }
  return px;
}
// Whether a point of the tile (u, v in [0, 1]) is on water or sand, or within a pixel of it.
export function wetOrSand(px, u, v) {
  if (!px) return false;
  const x = Math.min(255, Math.max(0, Math.floor(u * 256))), y = Math.min(255, Math.max(0, Math.floor(v * 256)));
  for (let j = Math.max(0, y - 1); j <= Math.min(255, y + 1); j++)
    for (let i = Math.max(0, x - 1); i <= Math.min(255, x + 1); i++) {
      const q = (j * 256 + i) * 4;
      if (px[q] > 96 || px[q + 1] > 96) return true;
    }
  return false;
}
function seaAt(px, u, v) {           // 0..1: how much of the sea is under this point
  if (!px) return 0;
  const x = Math.min(255, Math.max(0, Math.round(u * 256 - 0.5))), y = Math.min(255, Math.max(0, Math.round(v * 256 - 0.5)));
  return px[(y * 256 + x) * 4 + 2] / 255;
}
// How built up the ground is: the map's buildings drawn on the tile (256 px) and blurred over
// ~20 m, 0..255. Dense blocks (old towns, city centres) reach 120 and more; detached houses
// in gardens stay well under. rings: [[x, z], ...] in scene metres; b: the tile's bounds.
export function townDensity(rings, b) {
  if (!rings.length) return null;
  // drawn with a margin (the neighbours' buildings too), blurred, then cut to the tile: no seams
  const P = 24, S = 256 + 2 * P;
  const c = new OffscreenCanvas(S, S), g = c.getContext('2d');
  const kx = 256 / (b.x1 - b.x0), kz = 256 / (b.z1 - b.z0);
  g.fillStyle = '#fff';
  g.beginPath();
  for (const r of rings) {
    g.moveTo(P + (r[0][0] - b.x0) * kx, P + (r[0][1] - b.z0) * kz);
    for (let i = 1; i < r.length; i++) g.lineTo(P + (r[i][0] - b.x0) * kx, P + (r[i][1] - b.z0) * kz);
    g.closePath();
  }
  g.fill('nonzero');
  const out = new OffscreenCanvas(S, S), o = out.getContext('2d', { willReadFrequently: true });
  o.filter = `blur(${Math.max(1, 14 * kx).toFixed(2)}px)`;
  o.drawImage(c, 0, 0);
  const a = o.getImageData(P, P, 256, 256).data, d = new Uint8ClampedArray(256 * 256);
  for (let i = 0; i < d.length; i++) d[i] = a[i * 4 + 3];
  return d;
}
const TOWN_MIN = 90;
// The map's cover at a point of the tile: [woods, open ground, planted], 0..255 each.
const NO_COVER = [0, 0, 0];
// How far a point of the tile (u, v) is from the sea, in metres, up to ~200 m (Infinity beyond,
// or with no sea in the mask): the mask's B channel read in eight directions at a few distances.
// m: metres per mask pixel.
const SEA_RINGS = [3, 7, 13, 20, 27];
export function seaDistance(px, u, v, m) {
  if (!px) return Infinity;
  const x0 = u * 256, y0 = v * 256;
  for (const r of SEA_RINGS) {
    for (let a = 0; a < 8; a++) {
      const x = Math.round(x0 + Math.cos(a * 0.785) * r), y = Math.round(y0 + Math.sin(a * 0.785) * r);
      if (x < 0 || y < 0 || x > 255 || y > 255) continue;
      if (px[(y * 256 + x) * 4 + 2] > 128) return r * m;
    }
  }
  return Infinity;
}
function coverAt(c, u, v) {
  if (!c) return NO_COVER;
  const x = Math.min(255, Math.max(0, Math.floor(u * 256))), y = Math.min(255, Math.max(0, Math.floor(v * 256)));
  const k = (y * 256 + x) * 4;
  return [c[k], c[k + 1], c[k + 2]];
}
// Whether (x, z) is inside the rings (even-odd: holes are out).
export function inRings(rings, x, z) {
  let inside = false;
  for (const r of rings) {
    for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
      const [xi, zi] = r[i], [xj, zj] = r[j];
      if ((zi > z) !== (zj > z) && x < (xj - xi) * (z - zi) / (zj - zi) + xi) inside = !inside;
    }
  }
  return inside;
}          // density (of 255) from which the ground is paved and no tree is guessed
function townAt(px, u, v) {
  if (!px) return 0;
  const x = Math.min(255, Math.max(0, Math.floor(u * 256))), y = Math.min(255, Math.max(0, Math.floor(v * 256)));
  return px[(y * 256 + x) * 4 + 3];
}

// Pavements along the route through towns: where buildings stand within a few metres of the
// road on a side, a kerb 13 cm high and a paved strip to (nearly) their fronts. rings: the
// buildings' outlines in scene metres. Returns { left, right }: the pavement's width at each
// route point (0: none).
export function pavementWidths(geo, rings) {
  const n = geo.n, gap = [new Float32Array(n).fill(Infinity), new Float32Array(n).fill(Infinity)];
  for (const ring of rings) {
    // along every wall, every 4 m or so: a long front by the road counts all along
    const pts = [];
    for (let i = 0; i < ring.length; i++) {
      const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % ring.length];
      const k = Math.max(1, Math.ceil(Math.hypot(x1 - x0, z1 - z0) / 4));
      for (let j = 0; j < k; j++) pts.push([x0 + (x1 - x0) * j / k, z0 + (z1 - z0) * j / k]);
    }
    for (const [x, z] of pts) {
      const r = geo.nearest(x, z, 20);
      if (!r || r.bridge) continue;
      const side = (x - r.x) * -r.tz + (z - r.z) * r.tx > 0 ? 0 : 1;    // 0: left of the direction of travel
      const g = r.dist - r.half;
      if (g < gap[side][r.i]) gap[side][r.i] = g;
      if (r.i + 1 < n && g < gap[side][r.i + 1]) gap[side][r.i + 1] = g;
    }
  }
  const out = [];
  for (const s of [0, 1]) {
    const w = new Float32Array(n);
    // a side is built up where a building stands within 12 m of the road's edge within 25 m
    // along the road (the gaps between buildings, side streets, keep their pavement)
    for (let i = 0; i < n; i++) {
      if (geo.bridge[i] || geo.d[i] < 0 || geo.d[i] > geo.length) continue;
      let m = Infinity;
      for (let k = i; k >= 0 && geo.d[i] - geo.d[k] <= 25; k--) m = Math.min(m, gap[s][k]);
      for (let k = i + 1; k < n && geo.d[k] - geo.d[i] <= 25; k++) m = Math.min(m, gap[s][k]);
      if (m <= 12) w[i] = Math.max(1.2, Math.min(3.5, m - 0.4));
    }
    // ease the width; drop stubs shorter than 15 m
    const e = Float32Array.from(w);
    for (let i = 0; i < n; i++) if (w[i] > 0) {
      let sum = 0, c = 0;
      for (let k = Math.max(0, i - 3); k <= Math.min(n - 1, i + 3); k++) if (w[k] > 0) { sum += w[k]; c++; }
      e[i] = sum / c;
    }
    for (let i = 0; i < n;) {
      if (!e[i]) { i++; continue; }
      let j = i;
      while (j + 1 < n && e[j + 1] > 0) j++;
      if (geo.d[j] - geo.d[i] < 15) for (let k = i; k <= j; k++) e[k] = 0;
      i = j + 1;
    }
    out.push(e);
  }
  return { left: out[0], right: out[1] };
}
const KERB = 0.13;
// The pavements as one mesh: the kerb's face, the paved top and its outer face down into the
// ground. `road` (as the road's ribbon): x metres from the kerb along the top, part (0 face,
// 1 top), metres along the route.
export function pavementGeometry(geo, widths) {
  const pos = [], road = [], idx = [];
  const n = geo.n;
  for (const [s, w] of [[1, widths.left], [-1, widths.right]]) {
    for (let i = 0; i < n - 1; i++) {
      if (!(w[i] > 0 && w[i + 1] > 0)) continue;
      const q = [];
      for (const j of [i, i + 1]) {
        const a = Math.max(0, j - 1), b = Math.min(n - 1, j + 1);
        let dx = geo.x[b] - geo.x[a], dz = geo.z[b] - geo.z[a];
        const L = Math.hypot(dx, dz) || 1; dx /= L; dz /= L;
        const nx = -dz * s, nz = dx * s, h0 = geo.half[j] - 0.05, h1 = geo.half[j] + w[j], y = geo.y[j] + 0.12;
        q.push([[geo.x[j] + nx * h0, y - 0.15, geo.z[j] + nz * h0], [geo.x[j] + nx * h0, y + KERB, geo.z[j] + nz * h0],
          [geo.x[j] + nx * h1, y + KERB, geo.z[j] + nz * h1], [geo.x[j] + nx * h1, y - 0.8, geo.z[j] + nz * h1], geo.d[j], w[j]]);
      }
      // three quads: kerb face (0-1), top (1-2), outer face (2-3)
      for (const [p0, p1, part] of [[0, 1, 0], [1, 2, 1], [2, 3, 0]]) {
        const k = pos.length / 3;
        const A = q[0], B = q[1];
        for (const [P, wd] of [[A, A[5]], [B, B[5]]]) {
          pos.push(...P[p0], ...P[p1]);
          const x0 = p0 === 1 ? 0 : p0 === 2 ? wd : 0, x1 = p1 === 2 ? wd : 0;
          road.push(x0, part, P[4], 0, x1, part, P[4], 0);
        }
        // winding: faces outward from the road on the left side, mirrored on the right
        if (s > 0) idx.push(k, k + 2, k + 1, k + 1, k + 2, k + 3); else idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2);
      }
    }
  }
  if (!pos.length) return null;
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('road', new THREE.Float32BufferAttribute(road, 4));
  g.setIndex(idx);
  g.computeVertexNormals();
  return g;
}
// Light concrete slabs (40 cm, their joints darker), a granite kerb, worn in places.
function pavementMaterial() {
  const m = new THREE.MeshStandardMaterial({ color: 0xb9b3a8, roughness: 0.95, side: THREE.DoubleSide });
  m.onBeforeCompile = (shader) => {
    cloudShadow(shader);      // the clouds' shadows drift over it
    withRoadVarying(shader);
    shader.fragmentShader = shader.fragmentShader.replace('#include <map_fragment>', `#include <map_fragment>
      {
        vec2 q = vec2(vRoad.x, vRoad.z) / 0.4;
        vec2 f = abs(fract(q) - 0.5), fw = max(fwidth(q), vec2(1e-4));
        float joint = (1.0 - smoothstep(0.47 - fw.x, 0.5, f.x) * 0.0) * max(smoothstep(0.5 - 1.5 * fw.x, 0.5, f.x), smoothstep(0.5 - 1.5 * fw.y, 0.5, f.y));
        float n = rNoise(vec2(vRoad.x * 0.7, vRoad.z * 0.25)) * 0.6 + rNoise(floor(q) * 0.37) * 0.4;
        vec3 slab = vec3(0.6, 0.58, 0.54) * (0.86 + 0.22 * n) * (1.0 - 0.28 * joint);
        float kerb = step(vRoad.y, 0.5) + (1.0 - smoothstep(0.0, 0.18, vRoad.x)) * step(0.5, vRoad.y);
        vec3 granite = vec3(0.55, 0.54, 0.52) * (0.9 + 0.15 * rNoise(vec2(vRoad.z * 3.0, vRoad.x * 9.0)));
        diffuseColor.rgb = mix(slab, granite, clamp(kerb, 0.0, 1.0));
      }`);
  };
  m.customProgramCacheKey = () => 'pavement';
  return m;
}

// The fields' rows for the near tiles' shader (FIELD_GLSL): sharp edges (no blending of the
// rows' directions), north at the top like the mask.
let noFields = null;
function fieldTexture(px) {
  if (!px) return noFields || (noFields = new THREE.DataTexture(new Uint8Array(4), 1, 1));
  const rows = new Uint8Array(256 * 256 * 4);
  for (let j = 0; j < 256; j++) rows.set(px.subarray(j * 1024, j * 1024 + 1024), (255 - j) * 1024);
  const tex = new THREE.DataTexture(rows, 256, 256);
  tex.magFilter = tex.minFilter = THREE.NearestFilter;
  tex.needsUpdate = true;
  return tex;
}

let noSurface = null;
function surfaceTexture(px) {
  if (!px) return noSurface || (noSurface = new THREE.DataTexture(new Uint8Array(4), 1, 1));
  const rows = new Uint8Array(256 * 256 * 4);
  for (let j = 0; j < 256; j++) rows.set(px.subarray(j * 1024, j * 1024 + 1024), (255 - j) * 1024);   // row 0: the south (uv.y = 0)
  const tex = new THREE.DataTexture(rows, 256, 256);
  tex.magFilter = tex.minFilter = THREE.LinearFilter;    // a soft shore, not 10 m steps
  tex.needsUpdate = true;
  return tex;
}

function sampleDem(dem, u, v) {  // u,v in [0,1] across the tile
  const gx = Math.min(255, Math.max(0, u * 256 - 0.5)), gy = Math.min(255, Math.max(0, v * 256 - 0.5));
  const x0 = Math.floor(gx), y0 = Math.floor(gy), x1 = Math.min(255, x0 + 1), y1 = Math.min(255, y0 + 1);
  const tx = gx - x0, ty = gy - y0;
  const a = dem[y0 * 256 + x0], b = dem[y0 * 256 + x1], c = dem[y1 * 256 + x0], d = dem[y1 * 256 + x1];
  return (a * (1 - tx) + b * tx) * (1 - ty) + (c * (1 - tx) + d * tx) * ty;
}

// Which server tile set the imagery comes from: "imagery" (settings.json URL) or "bing", and
// the deepest zoom it has (the server refuses deeper tiles: they would stay blank).
let imageryKind = 'imagery', imageryMaxZoom = 19;
export function setImageryKind(kind, maxZoom) {
  imageryKind = kind || 'imagery';
  if (Number.isFinite(maxZoom) && maxZoom > 0) imageryMaxZoom = maxZoom;
}

// Satellite image for tile (z,x,y) assembled from imagery tiles at zoom iz (capped at the
// source's max zoom; coarser than z, the covering tile is cropped and scaled up).
// Returns {canvas, missing}: missing counts the imagery tiles that didn't come (plain fill).
async function loadImagery(z, x, y, iz, prio, alive) {
  iz = Math.min(iz, imageryMaxZoom);
  const up = Math.max(0, z - iz);            // zoom levels to scale up
  const n = 2 ** Math.max(0, iz - z), size = Math.min(2048, 256 * n);
  const cell = size / n;
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const g = c.getContext('2d', { willReadFrequently: true });
  g.fillStyle = '#5d6b4a';
  g.fillRect(0, 0, size, size);
  let missing = 0;
  const jobs = [];
  if (up) {
    const k = 2 ** up, s = 256 / k;
    jobs.push(loadBitmap(`/tiles/${imageryKind}/${iz}/${x >> up}/${y >> up}`, prio, alive).then(b => {
      if (b) g.drawImage(b, (x % k) * s, (y % k) * s, s, s, 0, 0, size, size); else missing++;
    }));
  } else for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
    jobs.push(loadBitmap(`/tiles/${imageryKind}/${iz}/${x * n + i}/${y * n + j}`, prio, alive).then(b => {
      if (b) g.drawImage(b, i * cell, j * cell, cell, cell); else missing++;
    }));
  }
  await Promise.all(jobs);
  return { canvas: c, missing };
}

// Seconds before retrying a download that failed `n` times: 2, 4, 8 ... up to 2 minutes.
const retryDelay = (n) => Math.min(120, 2 ** n) * (0.8 + Math.random() * 0.4);

// rough left-hand-traffic regions: Australia/NZ, UK/Ireland, Japan, southern Africa, India...
function keepsLeft(lat, lon) {
  const boxes = [[-48, -9, 110, 180], [49.8, 61, -11, 2], [30, 46, 129, 146], [-35, -15, 15, 41], [5, 36, 68, 93]];
  return boxes.some(([a, b, c, d]) => lat >= a && lat <= b && lon >= c && lon <= d);
}

// Satellite imagery is shot in hazy, flat light: give it a little more saturation and
// contrast so slopes and forest read clearly.
const GRADE_GLSL = `{ float lum = dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114));
  diffuseColor.rgb = mix(vec3(lum), diffuseColor.rgb, 1.22);
  diffuseColor.rgb = max(vec3(0.0), (diffuseColor.rgb - 0.18) * 1.1 + 0.19); }`;

// Water where the tile's sea mask says so (after the grading: the sea isn't graded or dried):
// deep blue, lighter toward the horizon where it mirrors the sky. Colours are linear.
// Sand where the mask's G says so: warm and pale, keeping some of the picture's own light and
// dark (wet sand, footprints, seaweed). A paler line where the water meets the land: the surf.
// Fields: crops get furrows 75 cm apart along the field's rows, darker and lighter; orchards
// and vineyards bare, light soil between the rows of trees (6 m) and vines (2.6 m).
const FIELD_GLSL = `{ vec4 fd = texture2D(fieldMap, vMapUv);
  if (fd.r > 0.5 || fd.b > 0.15) {
    float a = fd.g * 3.14159265;
    float across = dot(vWXZ2, vec2(-sin(a), cos(a)));
    float lumF = dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114));
    if (fd.r > 0.5) {
      float q = across / 0.75, fw = fwidth(q);
      float f = abs(fract(q) - 0.5) * 2.0;
      float furrow = smoothstep(0.55 - fw, 0.55 + fw, f) * (1.0 - smoothstep(0.3, 1.0, fw));
      diffuseColor.rgb *= 1.0 + (0.1 - 0.22 * furrow) * fade;
    } else if (fd.b < 0.38) {        // bare rock, scree: grey stone, its grain and cracks
      float g0 = texture2D(detailMap, vWXZ2 / 1.3).r, g1 = texture2D(detailMap, vWXZ2 / 5.0).r;
      float crack = smoothstep(0.38, 0.30, g1 * 0.7 + g0 * 0.3);
      vec3 stone = vec3(0.36, 0.34, 0.31) * clamp(0.75 + lumF * 0.8, 0.75, 1.2);
      stone *= (0.6 + 0.4 * g0 + 0.35 * g1) * (1.0 - 0.5 * crack * fade);
      diffuseColor.rgb = mix(diffuseColor.rgb, stone, 0.8);
    } else {
      float sp = fd.b > 0.75 ? 6.0 : 2.6, q = across / sp, fw = fwidth(q);
      float f = abs(fract(q) - 0.5) * 2.0;
      float soil = smoothstep(0.2, 0.6, f) * (1.0 - smoothstep(0.25, 0.8, fw));
      vec3 dirt = vec3(0.56, 0.47, 0.36) * clamp(0.8 + lumF * 0.6, 0.8, 1.15);
      diffuseColor.rgb = mix(diffuseColor.rgb, dirt, 0.5 * soil);
    }
  } }`;

// town: the near tiles pave the ground where the map's buildings stand close together (A):
// a warm light grey keeping the picture's light and dark, slab joints up close.
const WATER_GLSL = (ripple, town = false) => `{ vec4 sf = texture2D(seaMap, vMapUv);
  ${town ? `{
    float tn = smoothstep(${(TOWN_MIN - 30) / 255}, ${(TOWN_MIN + 40) / 255}, sf.a) * (1.0 - sf.r) * (1.0 - sf.g);
    if (tn > 0.0) {
      float lum = dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114));
      vec2 q = vWXZ2 / 0.6, fq = abs(fract(q) - 0.5);
      float joint = smoothstep(0.42, 0.5, max(fq.x, fq.y)) * fade;
      vec3 pave = vec3(0.6, 0.57, 0.52) * clamp(0.9 + (lum - 0.3) * 0.5, 0.82, 1.1) * (1.0 - 0.1 * joint);
      diffuseColor.rgb = mix(diffuseColor.rgb, pave, tn * 0.82);
    }
  }` : ''}
  if (sf.g > 0.004) {
    float lum = dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114));
    vec3 sand = vec3(0.66, 0.55, 0.37) * clamp(0.75 + (lum - 0.3) * 0.6, 0.6, 1.1);
    diffuseColor.rgb = mix(diffuseColor.rgb, sand, smoothstep(0.2, 0.7, sf.g) * 0.85);
  }
  {
    float shore = smoothstep(0.01, 0.06, sf.b) * (1.0 - smoothstep(0.25, 0.45, sf.b)) * (1.0 - smoothstep(0.02, 0.12, sf.g))
      ${town ? `* (1.0 - smoothstep(${(TOWN_MIN - 30) / 255}, ${TOWN_MIN / 255}, sf.a))` : ''};
    if (shore > 0.0) {
      float lum = dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114));
      vec3 wet = vec3(0.13, 0.12, 0.11) * clamp(0.8 + lum, 0.8, 1.3);
      diffuseColor.rgb = mix(diffuseColor.rgb, wet, shore * 0.75);
    }
  }
  float sea = sf.r;
  if (sea > 0.004) {
    vec3 upV = normalize((viewMatrix * vec4(0.0, 1.0, 0.0, 0.0)).xyz);
    float cosT = abs(dot(normalize(vViewPosition), upV));
    vec3 w = mix(vec3(0.02, 0.1, 0.15), vec3(0.008, 0.05, 0.1), smoothstep(0.6, 1.0, sea));
    w = mix(w, vec3(0.22, 0.33, 0.45), pow(1.0 - cosT, 5.0) * 0.8);
    ${ripple}
    float surf = smoothstep(0.08, 0.3, sea) * (1.0 - smoothstep(0.3, 0.55, sea)) * sf.b;
    ${ripple ? SURF_GLSL : ''}
    w = mix(w, vec3(0.62, 0.66, 0.66), surf * 0.55);
    diffuseColor.rgb = mix(diffuseColor.rgb, w, smoothstep(0.15, 0.5, sea));
  } }`;

// Near the rider the surf moves: lines of foam roll in toward the beach (the mask's sea value
// grows away from the shore, so a wave of it falling with time runs landward), broken up by the
// detail texture, whiter as they reach the sand, with calm water between them.
const SURF_GLSL = `{
    float n = texture2D(detailMap, vWXZ2 / 31.0).r;
    float ph = sea * 46.0 + waterT * 0.9 + n * 5.0;
    float crest = smoothstep(0.55, 0.95, sin(ph)) * (0.55 + 0.9 * smoothstep(0.45, 0.6, texture2D(detailMap, vWXZ2 / 7.0 + vec2(waterT * 0.03, 0.0)).r));
    surf = surf * (0.35 + 1.1 * crest * fade) + crest * smoothstep(0.02, 0.12, sea) * (1.0 - smoothstep(0.35, 0.6, sea)) * sf.b * 0.6 * fade;
  }`;

// The water near the rider moves: two ripple layers drifting across each other with the wind
// (waterT: seconds), and where their crests meet, glints of the sky's light, fewer far off.
const RIPPLE_GLSL = `{
    float r1 = texture2D(detailMap, (vWXZ2 + vec2(0.55, 0.22) * waterT) / 23.0).r;
    float r2 = texture2D(detailMap, (vWXZ2 + vec2(-0.3, 0.45) * waterT) / 8.0).r;
    // (the detail texture is 0.47 on average, rarely 0.1 either side of it)
    w *= mix(1.0, 1.0 + 1.8 * (r1 * 0.6 + r2 * 0.4 - 0.47), fade);
    float gl = smoothstep(0.64, 0.72, r1 * 0.5 + r2 * 0.5) * (1.0 - smoothstep(40.0, 450.0, dd));
    w += vec3(0.12, 0.13, 0.14) * gl * (0.5 + 0.5 * (1.0 - cosT));
  }`;

// Snow on the ground above the snow line (snowLine: m above the sea, weather.js; h: this point's,
// ny: its normal's up): ragged along the line (jit: -0.5..0.5, metres x 80), thinner on steep
// ground, none on cliffs; the picture's light and dark kept a little.
const SNOW_GLSL = (h, ny, jit) => `if (snowLine < 1e5) {
    float above = smoothstep(snowLine - 50.0, snowLine + 50.0, ${h} + 80.0 * (${jit}));
    float s = above * smoothstep(0.35, 0.65, ${ny});
    if (s > 0.0) {
      float lum = dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114));
      vec3 snow = vec3(0.78, 0.81, 0.86) * clamp(0.8 + lum * 1.5, 0.8, 1.1);
      diffuseColor.rgb = mix(diffuseColor.rgb, snow, s * 0.92);
    }
  }`;

// Snow lying on the evergreen trees above the snow line (snowU, SNOW_GLSL's) after a fresh fall
// (treeSnowU: weather.js treeSnow): white on what faces up, the green showing through on the
// sides and underneath.
// Trees in the wind: the crowns lean downwind and sway (~0.4 Hz) in slow gusts, each tree in
// its own phase. Wind from the place's weather (setWeather), else a breeze.
export const SWAY_U = {
  swayT: { value: 0 },
  swayWind: { value: new THREE.Vector3(0.6, 0, 0) },   // downwind (x east, z south) times m/s
};
const SWAY_GLSL = `
        {
          mat4 swm = modelMatrix;
          #ifdef USE_INSTANCING
            swm = modelMatrix * instanceMatrix;
          #endif
          // a crown moves mostly as a whole, its top a little more: by its own size S (m), so a big
          // tree's top travels further than a shrub's; the trunk under it stays (hidden in the crown)
          vec3 org = (swm * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
          vec4 wp = swm * vec4(transformed, 1.0);
          float S = length(swm[1].xyz), ws = min(15.0, length(swayWind));
          if (ws > 0.01) {
            float up = clamp((wp.y - org.y) / S + 0.5, 0.0, 1.5);
            float ph = dot(org.xz, vec2(0.37, 0.23));
            float gust = 0.65 + 0.35 * sin(swayT * 0.31 + ph * 0.11);
            float k = 0.006 * S * ws * gust * (0.45 + 0.55 * up);
            float osc = sin(swayT * 2.5 + ph) * 0.7 + sin(swayT * 4.1 + ph * 1.7) * 0.2;
            vec3 dir = swayWind / length(swayWind), side = vec3(-dir.z, 0.0, dir.x);
            wp.xyz += (dir * (1.0 + osc) + side * 0.25 * sin(swayT * 1.9 + ph * 2.3)) * k;
            mvPosition = viewMatrix * wp;
            gl_Position = projectionMatrix * mvPosition;
          }
        }`;
function sway(sh) {
  Object.assign(sh.uniforms, SWAY_U);
  if (!sh.vertexShader.includes('#include <project_vertex>')) throw new Error('sway: shader changed');
  sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nuniform float swayT;\nuniform vec3 swayWind;')
    .replace('#include <project_vertex>', '#include <project_vertex>' + SWAY_GLSL);
}

function snowyCrown(m, snowU, treeSnowU) {
  m.onBeforeCompile = (sh) => {
    cloudShadow(sh);      // the clouds' shadows drift over it
    sh.uniforms.snowLine = snowU;
    sh.uniforms.treeSnow = treeSnowU;
    sway(sh);
    sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying float vSnY;\nvarying float vSnUp;')
      .replace('#include <project_vertex>', `#include <project_vertex>
        {
          mat4 wm = modelMatrix;
          #ifdef USE_INSTANCING
            wm = modelMatrix * instanceMatrix;
          #endif
          vSnY = (wm * vec4(transformed, 1.0)).y;
          vSnUp = normalize(mat3(wm) * objectNormal).y;
        }`);
    sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying float vSnY;\nvarying float vSnUp;\nuniform float snowLine;\nuniform float treeSnow;')
      .replace('#include <color_fragment>', `#include <color_fragment>
        if (snowLine < 1e5 && treeSnow > 0.0) {
          float s = treeSnow * smoothstep(snowLine - 50.0, snowLine + 50.0, vSnY) * smoothstep(0.05, 0.65, vSnUp);
          diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.8, 0.83, 0.88), s * 0.72);
        }`);
  };
  m.customProgramCacheKey = () => 'snowy-crown';
  return m;
}

// Rain and snow falling around the camera (weather.js falling): streaks and flakes in a box that
// moves with the camera, placed and wrapped in the vertex shader (no work per frame on the CPU);
// density (0..1) shows that share of them.
function makePrecip() {
  const BOX = new THREE.Vector3(44, 26, 44);
  const u = { uT: { value: 0 }, uCam: { value: new THREE.Vector3() }, uBox: { value: BOX } };
  // the renderer's depth is logarithmic: the shaders write it as three.js's own do (else the drops
  // lose the depth test to everything but the sky)
  const VERT = (body) => `
    #include <common>
    #include <logdepthbuf_pars_vertex>
    attribute vec3 base;
    attribute float tip;
    uniform float uT, uSpeed, uLen, uDensity;
    uniform vec3 uCam, uBox;
    varying float vShow;
    varying float vFade;
    void main() {
      vec3 p = base * uBox;
      p.y -= uT * uSpeed;
      ${body}
      p = uCam + mod(p - uCam, uBox) - uBox * 0.5;
      vShow = step(fract(base.x * 7.31 + base.z * 3.17 + base.y * 1.7), uDensity);
      vec3 rel = p - uCam;
      vFade = 1.0 - smoothstep(0.35, 0.5, max(abs(rel.x) / uBox.x, abs(rel.z) / uBox.z));
      p.y -= tip * uLen;
      vec4 mv = viewMatrix * vec4(p, 1.0);
      gl_Position = projectionMatrix * mv;
      gl_PointSize = clamp(60.0 / -mv.z, 1.5, 7.0);
      #include <logdepthbuf_vertex>
    }`;
  const mk = (n, perDrop, speed, len, frag, Kind, body) => {
    const base = new Float32Array(n * perDrop * 3), tip = new Float32Array(n * perDrop);
    for (let i = 0; i < n; i++) {
      const b = [Math.random(), Math.random(), Math.random()];
      for (let k = 0; k < perDrop; k++) { base.set(b, (i * perDrop + k) * 3); tip[i * perDrop + k] = k; }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(n * perDrop * 3), 3));
    g.setAttribute('base', new THREE.BufferAttribute(base, 3));
    g.setAttribute('tip', new THREE.BufferAttribute(tip, 1));
    const m = new THREE.ShaderMaterial({ transparent: true, depthWrite: false,
      uniforms: { ...u, uSpeed: { value: speed }, uLen: { value: len }, uDensity: { value: 0 } },
      vertexShader: VERT(body), fragmentShader: frag });
    const o = new Kind(g, m);
    o.frustumCulled = false; o.visible = false; o.renderOrder = 2;
    return o;
  };
  // rain: 9 m/s, streaks as long as the drop falls in ~1/20 s, slanted a little by the wind
  const rain = mk(5000, 2, 9, 0.45, `
    #include <logdepthbuf_pars_fragment>
    varying float vShow; varying float vFade;
    void main() {
      #include <logdepthbuf_fragment>
      if (vShow < 0.5) discard; gl_FragColor = vec4(0.72, 0.75, 0.8, 0.32 * vFade); }`,
  THREE.LineSegments, 'p.x += uT * 1.2;');
  // snow: 1.1 m/s, flakes swaying as they fall
  const snow = mk(12000, 1, 1.1, 0, `
    #include <logdepthbuf_pars_fragment>
    varying float vShow; varying float vFade;
    void main() {
      #include <logdepthbuf_fragment>
      if (vShow < 0.5 || length(gl_PointCoord - 0.5) > 0.5) discard;
      gl_FragColor = vec4(0.95, 0.96, 0.98, 0.85 * vFade);
    }`, THREE.Points, 'p.x += uT * 0.6 + sin(uT * 0.9 + base.y * 40.0) * 0.6; p.z += cos(uT * 0.7 + base.x * 40.0) * 0.5;');
  const group = new THREE.Group();
  group.add(rain, snow);
  group.userData = {
    set(rainFall, snowFall) {
      rain.material.uniforms.uDensity.value = rainFall; rain.visible = rainFall > 0;
      snow.material.uniforms.uDensity.value = snowFall; snow.visible = snowFall > 0;
    },
    update(camera, dt) { u.uT.value = (u.uT.value + dt) % 3600; u.uCam.value.copy(camera.position); },
  };
  return group;
}

// Summer-dry grass: open ground the aerial picture shows green (greener than it is red or blue,
// and lighter than tree canopy) turns straw-gold, keeping its brightness, by the uniform dry
// (0..1, trees.js groundDryness). Linear colour: the imagery is decoded from sRGB.
const DRY_GLSL = `{ float lum = dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114));
  float green = diffuseColor.g - max(diffuseColor.r, diffuseColor.b);
  float w = dry * smoothstep(0.0, 0.035, green) * smoothstep(0.07, 0.15, lum);
  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(1.36, 0.94, 0.37) * lum, w * 0.85); }`;

// Shadow baked into the aerial picture: under dense canopy, or a slope facing away from the sun
// when it was taken, the picture is near-black (sRGB ~(10, 30, 25)), and the ground drawn from it
// was black beside the road. Nothing there is that dark lit by this sky: below a floor (linear
// luminance 0.035, sRGB ~52) it rises to it, part its own hue, part a forest floor's olive.
const SHADE_GLSL = `{ float l = dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114));
  const float F = 0.035;
  if (l < F) {
    vec3 own = diffuseColor.rgb * (F / max(l, 0.004));
    vec3 lifted = mix(vec3(0.040, 0.038, 0.024), min(own, vec3(0.08)), 0.45);
    diffuseColor.rgb = mix(lifted, diffuseColor.rgb, l / F);
  } }`;

// The ground within ~50 m: the aerial picture is ~0.5 m a pixel, a smear at the rider's feet.
// Grass (the picture greener than red or blue) gets tufts: dark clumps and light tips at 0.4 and
// 1.3 m, a little yellow in the tips; bare ground (not green) a fine grit. Fades by 50 m, where
// the picture's own detail takes over. Needs dd (distance to the eye), vWXZ2 and detailMap.
const CLOSE_GLSL = `{ float near = 1.0 - smoothstep(6.0, 50.0, dd);
  if (near > 0.0) {
    float c0 = texture2D(detailMap, vWXZ2 / 0.43 + 0.21).r, c1 = texture2D(detailMap, vWXZ2 / 1.31 + 0.57).r;
    float green = diffuseColor.g - max(diffuseColor.r, diffuseColor.b);
    float grass = smoothstep(0.0, 0.025, green);
    float tuft = c0 * 0.55 + c1 * 0.45;
    vec3 tip = diffuseColor.rgb * vec3(1.18, 1.12, 0.8);
    vec3 grassy = mix(diffuseColor.rgb * 0.68, tip, smoothstep(0.35, 0.7, tuft));
    vec3 grit = diffuseColor.rgb * (0.82 + 0.36 * c0);
    diffuseColor.rgb = mix(diffuseColor.rgb, mix(grit, grassy, grass), near * 0.8);
  } }`;

// Rock where the ground is steep (a road cutting, a crag): the aerial picture, taken from
// above, smears over a near-vertical face, so from ~38° to ~53° it gives way to rock, grey-brown with
// the imagery's tint, its grain on the face itself (from the side, not from above) and strata
// along it. Needs vW2 (world position), vWN2 (world normal) and detailMap.
const ROCK_GLSL = `{ vec3 nn = normalize(vWN2);
  float rock = 1.0 - smoothstep(0.6, 0.79, nn.y);
  if (rock > 0.0) {
    vec2 uv = abs(nn.x) > abs(nn.z) ? vW2.zy : vW2.xy;
    float g0 = texture2D(detailMap, uv / 1.3).r, g1 = texture2D(detailMap, uv / 5.0).r;
    float g2 = texture2D(detailMap, uv / 23.0 + 0.37).r;
    // ledges: bright tops, dark undercuts, wavering along the face
    float strata = fract(vW2.y / 1.6 + g2 * 2.5 + g1 * 0.6);
    float ledge = smoothstep(0.0, 0.15, strata) * (1.0 - 0.55 * smoothstep(0.75, 1.0, strata));
    float crack = smoothstep(0.38, 0.30, g1 * 0.7 + g0 * 0.3);   // dark fissures
    vec3 tint = diffuseColor.rgb / max(0.02, dot(diffuseColor.rgb, vec3(0.299, 0.587, 0.114)));
    vec3 stone = vec3(0.30, 0.27, 0.23) * mix(vec3(1.0), clamp(tint, 0.6, 1.4), 0.3);
    stone *= (0.35 + 0.55 * g0 + 0.5 * g1 + 0.3 * g2) * (0.55 + 0.45 * ledge) * (1.0 - 0.6 * crack);
    diffuseColor.rgb = mix(diffuseColor.rgb, stone, rock * 0.9);
  } }`;

// A cloud deck ~2.5 km above the route: procedural fbm clouds on a large plane that follows
// the camera (texture stays fixed to the ground and drifts with the wind), faded at the edges.
function makeClouds() {
  const N = 512, c = document.createElement('canvas');
  c.width = c.height = N;
  const g = c.getContext('2d'), img = g.createImageData(N, N);
  const lattice = (s) => { const L = new Float32Array(s * s); for (let i = 0; i < L.length; i++) L[i] = Math.random(); return L; };
  const octaves = [8, 16, 32, 64].map(s => ({ s, L: lattice(s) }));
  const sample = ({ s, L }, x, y) => {   // tileable smooth value noise
    const fx = x * s, fy = y * s, x0 = Math.floor(fx), y0 = Math.floor(fy), tx = fx - x0, ty = fy - y0;
    const at = (i, j) => L[((j % s + s) % s) * s + ((i % s + s) % s)];
    const sx = tx * tx * (3 - 2 * tx), sy = ty * ty * (3 - 2 * ty);
    return (at(x0, y0) * (1 - sx) + at(x0 + 1, y0) * sx) * (1 - sy) + (at(x0, y0 + 1) * (1 - sx) + at(x0 + 1, y0 + 1) * sx) * sy;
  };
  const vals = new Float32Array(N * N);
  for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
    let v = 0, a = 0.5;
    for (const o of octaves) { v += sample(o, x / N, y / N) * a; a *= 0.5; }
    vals[y * N + x] = v / 0.9375;
  }
  // cut: the noise over which there is cloud (0.57: scattered fair-weather clouds; weather.js);
  // shade: the deck's grey (1 sunlit white, less under a closed sky)
  const paint = (cut, grey) => {
    for (let i = 0; i < vals.length; i++) {
      const v = vals[i], d = Math.max(0, Math.min(1, (v - cut) / 0.2));
      const k = i * 4, shade = (215 + 40 * Math.min(1, Math.max(0, v - cut) / 0.25)) * grey;
      img.data[k] = img.data[k + 1] = shade; img.data[k + 2] = Math.min(255, shade + 8);
      img.data[k + 3] = Math.round(255 * d * d * (3 - 2 * d));
    }
    g.putImageData(img, 0, 0);
  };
  paint(0.57, 1);
  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.colorSpace = THREE.SRGBColorSpace;
  const SIZE = 90000, TILE = 9000;
  tex.repeat.set(SIZE / TILE, SIZE / TILE);
  // radial fade so the deck has no visible edge
  const f = document.createElement('canvas'); f.width = f.height = 128;
  const fg = f.getContext('2d'), grd = fg.createRadialGradient(64, 64, 10, 64, 64, 64);
  grd.addColorStop(0, '#fff'); grd.addColorStop(0.3, '#fff'); grd.addColorStop(0.8, '#000');
  fg.fillStyle = grd; fg.fillRect(0, 0, 128, 128);
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(SIZE, SIZE).rotateX(-Math.PI / 2),
    new THREE.MeshBasicMaterial({ map: tex, alphaMap: new THREE.CanvasTexture(f), transparent: true, depthWrite: false,
      fog: false, side: THREE.DoubleSide, opacity: 0.92 }));
  mesh.material.color.setScalar(1.7);   // sunlit white after tone mapping
  mesh.renderOrder = -1;
  const wind = new THREE.Vector2(3.5, 1.5);   // m/s
  let t = 0, painted = '0.570,1.000';
  mesh.userData.cover = (cut, grey) => {
    const key = cut.toFixed(3) + ',' + grey.toFixed(3);
    if (key === painted) return;
    painted = key; paint(cut, grey); tex.needsUpdate = true;
  };
  mesh.userData.tex = tex;
  mesh.userData.wind = wind;
  mesh.userData.drift = new THREE.Vector2();
  mesh.userData.update = (camera, dt, baseEle) => {
    t += dt;
    const dr = mesh.userData.drift.addScaledVector(wind, dt);    // (the wind may change: integrated)
    mesh.position.set(camera.position.x, Math.max(baseEle, camera.position.y) + 2600, camera.position.z);
    tex.offset.set((camera.position.x - dr.x) / TILE, -(camera.position.z - dr.y) / TILE);
  };
  return mesh;
}


// Cloud shadows: the cloud deck's picture (makeClouds) drifting over the ground. Each lit
// fragment looks along the sun to where its ray meets the deck and loses that much of the
// sun's direct light. Patched into three's chunks like the haze above; the values are these
// shared uniforms, given to the ground, road, tree and building materials (cloudShadow). A
// material without them reads a strength of 0 and is left as it was.
export const CLOUD_U = {
  cloudMap: { value: null },
  cloudU: { value: new THREE.Vector4(0, 0, 3000, 0) },   // drift x, z (m), the deck's height, strength
  cloudSun: { value: new THREE.Vector3(0, 1, 0) },        // toward the sun
};
export function cloudShadow(shader) {
  if (!CLOUD_U.cloudMap.value) return;
  Object.assign(shader.uniforms, CLOUD_U);
  shader.fragmentShader = '#define CLOUD_SHADOW\n' + shader.fragmentShader;   // (the sampler only where it is given)
}
{
  const C = THREE.ShaderChunk, swap = (k, a, b) => {
    if (!C[k].includes(a)) throw new Error('chunk ' + k + ' changed');
    C[k] = C[k].replace(a, b);
  };
  swap('fog_pars_vertex', 'varying float vFogDy;', 'varying float vFogDy;\n\tvarying vec3 vCloudW;');
  // the world position: the camera's plus the view-space offset turned back to the world
  swap('fog_vertex', 'vFogDepth = - mvPosition.z;', 'vFogDepth = - mvPosition.z;\n\tvCloudW = cameraPosition + mvPosition.xyz * mat3(viewMatrix);');
  swap('fog_pars_fragment', 'varying float vFogDy;', `varying float vFogDy;
\tvarying vec3 vCloudW;
\t#ifdef CLOUD_SHADOW
\tuniform sampler2D cloudMap;
\tuniform vec4 cloudU;
\tuniform vec3 cloudSun;
\t#endif`);
  // the materials' own sources (three copied the chunks into them when it loaded)
  for (const k of ['lambert', 'phong', 'standard', 'physical']) {
    const L = THREE.ShaderLib[k];
    if (!L || !L.fragmentShader.includes('#include <aomap_fragment>')) throw new Error('shader ' + k + ' changed');
    L.fragmentShader = L.fragmentShader.replace('#include <aomap_fragment>', `#if defined(USE_FOG) && defined(CLOUD_SHADOW)
\tif (cloudU.w > 0.0 && cloudSun.y > 0.05) {
\t\tvec3 onDeck = vCloudW + cloudSun * ((cloudU.z - vCloudW.y) / cloudSun.y);
\t\tfloat cover = texture2D(cloudMap, vec2((onDeck.x - cloudU.x) / 9000.0, (-onDeck.z + cloudU.y) / 9000.0)).a;
\t\tcover = smoothstep(0.08, 0.45, cover);      // the cloud's body, not its thin fringe
\t\treflectedLight.directDiffuse *= 1.0 - cloudU.w * cover;
\t\treflectedLight.directSpecular *= 1.0 - cloudU.w * cover;
\t}
#endif
#include <aomap_fragment>`);
  }
}
// --------------------------------------------------------------------------
// Route geometry in local metres

// The road's heights from the ridden profile `ride` and the elevation model's `ground` under the
// same points (null where unknown), d: their distances. The difference (ground - ride) is taken
// as it is, then smoothed (sigma 30 m); across a bridge or a tunnel ([[d0, d1], ...], padded
// 40 m: the model dips into the valley under a deck and bumps over a tunnel) and where the
// ground is unknown it is carried straight from one side to the other.
export function roadOnGround(ride, ground, d, skip = []) {
  const n = ride.length, off = new Float64Array(n), known = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    const g = ground[i];
    const out = skip.some((s) => Array.isArray(s) && d[i] >= s[0] - 40 && d[i] <= s[1] + 40);
    if (Number.isFinite(g) && !out) { off[i] = g - ride[i]; known[i] = 1; }
  }
  let prev = -1;
  for (let i = 0; i <= n; i++) {
    if (i < n && !known[i]) continue;
    // fill prev+1 .. i-1 between the known ends (one side only: held)
    const a = prev >= 0 ? off[prev] : (i < n ? off[i] : 0), b = i < n ? off[i] : a;
    for (let k = prev + 1; k < i; k++) off[k] = prev < 0 || i >= n ? (prev < 0 ? b : a) : a + (b - a) * (k - prev) / (i - prev);
    prev = i;
  }
  if (!known.some(Boolean)) return Float64Array.from(ride);
  // a gaussian of 30 m (3 points at 10 m) over the offset
  const S = 3, R = 3 * S, w = [];
  for (let k = -R; k <= R; k++) w.push(Math.exp(-(k * k) / (2 * S * S)));
  const out = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    let s = 0, c = 0;
    for (let k = -R; k <= R; k++) {
      const j = i + k;
      if (j < 0 || j >= n) continue;
      s += off[j] * w[k + R]; c += w[k + R];
    }
    out[i] = ride[i] + s / c;
  }
  return out;
}

class RouteGeo {
  constructor(route, origin) {
    const pts = route.points;
    this.n = pts.length;
    this.x = new Float64Array(this.n); this.y = new Float64Array(this.n);
    this.z = new Float64Array(this.n); this.d = new Float64Array(this.n);
    for (let i = 0; i < this.n; i++) {
      const [lat, lon, ele, dist] = pts[i];
      const [X, Z] = origin.toLocal(lon, lat);
      this.x[i] = X; this.z[i] = Z; this.y[i] = ele; this.d[i] = dist;
    }
    // a place passed twice (a loop's end on its start...) drawn at one height (revisits.js)
    this.y = Float64Array.from(levelRevisits(this.x, this.z, this.y, this.d, this.n));
    this.rideY = Float64Array.from(this.y);   // the ridden profile (toGround moves the road from it)
    this.length = this.d[this.n - 1];
    this.loop = !!route.loop;
    this.origin = origin;
    this.route = { x: this.x, y: this.y, z: this.z, d: this.d, n: this.n };   // without the road past its ends
    this.lead = 0;            // points of road drawn before the start (setEnds)
    this.dMin = 0; this.dMax = this.length;
    this.reset();
  }
  // road half-width and "on a bridge" at each point (OpenStreetMap scenery refines them), and
  // the spatial hash for "nearest road" queries
  reset() {
    this.half = new Float32Array(this.n).fill(ROAD_HALF);
    this.paint = new Float32Array(this.n).fill(1);   // its painted lines: 1, or 0 on a lane or a street (osm.plain_road)
    this.bridge = new Uint8Array(this.n);
    this.tunnel = new Uint8Array(this.n);
    this.cell = 40;
    this.grid = new Map();
    for (let i = 0; i < this.n - 1; i++) {
      const k = this.key(this.x[i], this.z[i]);
      if (!this.grid.has(k)) this.grid.set(k, []);
      this.grid.get(k).push(i);
    }
  }
  // The road drawn on past a point-to-point route's ends (never ridden): the scenery's
  // ends {before, after}, each [[lat, lon, ele], ...] from the route's end outward. Its
  // points get distances before 0 and past the route's length; the road meets the route's
  // height at the end and eases to the given heights over 60 m. Widths and bridges are reset
  // (applyScenery sets them again).
  setEnds(ends) {
    const r = this.route;
    const tail = (list, i0) => {
      if (this.loop || !Array.isArray(list) || list.length < 2) return [];
      const out = [];
      let px = r.x[i0], pz = r.z[i0], s = 0, dy = null;
      for (const p of list) {
        if (!Array.isArray(p) || ![p[0], p[1], p[2]].every(Number.isFinite)) return [];
        const [X, Z] = this.origin.toLocal(p[1], p[0]);
        if (dy === null) { dy = r.y[i0] - p[2]; continue; }   // the route's own end
        const L = Math.hypot(X - px, Z - pz);
        if (L < 0.5) continue;
        s += L; px = X; pz = Z;
        const t = Math.min(1, s / 60);
        out.push([X, p[2] + dy * (1 - t * t * (3 - 2 * t)), Z, s]);
        if (s > 400) break;
      }
      return out;
    };
    const before = tail(ends && ends.before, 0), after = tail(ends && ends.after, r.n - 1);
    const n = before.length + r.n + after.length;
    const x = new Float64Array(n), y = new Float64Array(n), z = new Float64Array(n), d = new Float64Array(n);
    let k = 0;
    for (let i = before.length - 1; i >= 0; i--, k++) [x[k], y[k], z[k], d[k]] = [before[i][0], before[i][1], before[i][2], -before[i][3]];
    x.set(r.x, k); y.set(r.y, k); z.set(r.z, k); d.set(r.d, k); k += r.n;
    for (const p of after) { [x[k], y[k], z[k], d[k]] = [p[0], p[1], p[2], this.length + p[3]]; k++; }
    Object.assign(this, { x, y, z, d, n, lead: before.length, dMin: d[0], dMax: d[n - 1] });
    this.reset();
  }
  key(x, z) { return Math.floor(x / this.cell) + ',' + Math.floor(z / this.cell); }
  // The road drawn on the ground: the ridden profile is smoothed over hundreds of metres (its
  // gradients), which lifts a climb's foot metres over its valley; the scenery's "ground" (the
  // elevation model under each route point, server.py) moves it onto the terrain. Only the
  // drawn road (and what stands by it): the ride's distance, gradient and climbs don't change.
  // Before setEnds (the road past the ends starts from these heights).
  toGround(ground, bridges, tunnels) {
    const r = this.route;
    if (!Array.isArray(ground) || ground.length !== r.n) return false;
    r.y.set(roadOnGround(this.rideY, ground, r.d, [...(bridges || []), ...(tunnels || [])]));
    r.y.set(levelRevisits(r.x, r.z, r.y, r.d, r.n));
    return true;                          // (setEnds, next, builds the drawn road from r)
  }
  applyScenery(sc) {
    const inRange = (list, d) => (list || []).find(r => d >= r[0] && d <= r[1]);
    for (let i = 0; i < this.n; i++) {
      const w = inRange(sc.width, Math.max(0, Math.min(this.length, this.d[i])));   // past the ends: the end's width
      // a little narrower than the mapped width: that includes the gutters and painted edges
      this.half[i] = w ? Math.max(1.6, Math.min(4.6, w[2] / 2 - 0.15)) : ROAD_HALF;
      this.bridge[i] = this.d[i] >= 0 && this.d[i] <= this.length && inRange(sc.bridges, this.d[i]) ? 1 : 0;
      this.tunnel[i] = this.d[i] >= 0 && this.d[i] <= this.length && inRange(sc.tunnels, this.d[i]) ? 1 : 0;
      this.paint[i] = inRange(sc.plain, Math.max(0, Math.min(this.length, this.d[i]))) ? 0 : 1;
    }
    // ease width changes over ~60 m so the road never steps
    const h = Float32Array.from(this.half);
    for (let i = 0; i < this.n; i++) {
      let s = 0, c = 0;
      for (let k = Math.max(0, i - 3); k <= Math.min(this.n - 1, i + 3); k++) { s += h[k]; c++; }
      this.half[i] = s / c;
    }
    // the lines end over ~20 m where a painted road becomes a lane
    const p = Float32Array.from(this.paint);
    for (let i = 0; i < this.n; i++) {
      let s = 0, c = 0;
      for (let k = Math.max(0, i - 1); k <= Math.min(this.n - 1, i + 1); k++) { s += p[k]; c++; }
      this.paint[i] = s / c;
    }
  }
  // out and back: past `turn` the same road, reversed; repeated, every 2 × turn starts again
  fold(dist) {
    const p = 2 * this.turn;
    if (dist > p) dist %= p;
    return dist > this.turn ? p - dist : dist;
  }
  halfAt(dist) {
    if (this.turn != null) dist = this.fold(dist);
    return this.half[Math.min(this.n - 1, this.index(Math.max(0, dist)))];
  }
  // the road at `dist` along the route without folding or wrapping, past its ends too
  // (the road drawn there, setEnds; beyond that, its last point)
  atRoad(dist, out = new THREE.Vector3()) {
    dist = Math.max(this.dMin, Math.min(this.dMax, dist));
    const i = Math.min(this.n - 2, this.index(dist));
    const seg = this.d[i + 1] - this.d[i], f = seg > 0 ? Math.max(0, Math.min(1, (dist - this.d[i]) / seg)) : 0;
    return out.set(this.x[i] + (this.x[i + 1] - this.x[i]) * f,
      this.y[i] + (this.y[i + 1] - this.y[i]) * f,
      this.z[i] + (this.z[i + 1] - this.z[i]) * f);
  }
  index(dist) {
    let lo = 0, hi = this.n - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (this.d[m] <= dist) lo = m; else hi = m; }
    return lo;
  }
  at(dist, out = new THREE.Vector3()) {
    if (this.loop) dist = ((dist % this.length) + this.length) % this.length;
    else if (this.turn != null) dist = this.fold(dist);   // out and back: same road, reversed
    dist = Math.max(0, Math.min(this.length, dist));
    const i = Math.min(this.n - 2, this.index(dist));
    const seg = this.d[i + 1] - this.d[i], f = seg > 0 ? (dist - this.d[i]) / seg : 0;
    return out.set(this.x[i] + (this.x[i + 1] - this.x[i]) * f,
      this.y[i] + (this.y[i + 1] - this.y[i]) * f,
      this.z[i] + (this.z[i + 1] - this.z[i]) * f);
  }
  // nearest point on the road: {dist (m from centreline), y (road height)} or null if > maxD
  nearest(x, z, maxD) {
    const r = Math.ceil(maxD / this.cell);
    const cx = Math.floor(x / this.cell), cz = Math.floor(z / this.cell);
    let best = null, bestD = maxD;
    for (let a = -r; a <= r; a++) for (let b = -r; b <= r; b++) {
      const list = this.grid.get((cx + a) + ',' + (cz + b));
      if (!list) continue;
      for (const i of list) {
        const ax = this.x[i], az = this.z[i], bx = this.x[i + 1], bz = this.z[i + 1];
        const dx = bx - ax, dz = bz - az, L = dx * dx + dz * dz;
        let t = L > 0 ? ((x - ax) * dx + (z - az) * dz) / L : 0;
        t = Math.max(0, Math.min(1, t));
        const px = ax + dx * t, pz = az + dz * t;
        const d = Math.hypot(x - px, z - pz);
        if (d < bestD) { const l = Math.sqrt(L) || 1; bestD = d; best = { dist: d, x: px, z: pz, y: this.y[i] + (this.y[i + 1] - this.y[i]) * t, half: this.half[i], bridge: this.bridge[i] && this.bridge[i + 1], tunnel: this.tunnel[i] || this.tunnel[i + 1], tx: dx / l, tz: dz / l, i }; }
      }
    }
    return best;
  }
}

class Origin {
  constructor(lon, lat) {
    [this.mx, this.my] = merc(lon, lat);
    this.k = Math.cos(lat * Math.PI / 180); // mercator metres -> ground metres
  }
  toLocal(lon, lat) { const [mx, my] = merc(lon, lat); return [(mx - this.mx) * this.k, -(my - this.my) * this.k]; }
  tileBounds(z, x, y) {
    const size = 2 * Math.PI * R / 2 ** z;
    const mx0 = -Math.PI * R + x * size, myTop = Math.PI * R - y * size;
    return { x0: (mx0 - this.mx) * this.k, x1: (mx0 + size - this.mx) * this.k,
      z0: -(myTop - this.my) * this.k, z1: -(myTop - size - this.my) * this.k };
  }
  tileAt(X, Z, z) {
    const size = 2 * Math.PI * R / 2 ** z;
    const mx = X / this.k + this.mx, my = -Z / this.k + this.my;
    return [Math.floor((mx + Math.PI * R) / size), Math.floor((Math.PI * R - my) / size)];
  }
}

// --------------------------------------------------------------------------

// The terrain mesh is linear between vertices (15 m apart near the rider, 200 m to 1 km in the
// distance), so carving the vertices near the road isn't enough: a triangle reaching from a
// carved vertex to one up the hillside still rises over the road between them, and a coarse
// tile has no vertex near the road at all. Walk the road (centre and both edges, a few samples
// per triangle) and wherever the surface is above it, lower that triangle's high corners just
// enough. Only the triangles the road actually crosses change.
// final: after fillRoad, only the road itself (centre and edges) is cleared, to just under its
// surface, so the embankments the fill built under the shoulders stay.
function clearRoad(pos, b, segs, road, coarse, final = false) {
  const n = segs + 1, w = b.x1 - b.x0, h = b.z1 - b.z0;
  const step = Math.min(w, h) / segs / 3, pad = 8;
  const lower = (x, z, y) => {
    const gu = (x - b.x0) / w * segs, gv = (z - b.z0) / h * segs;
    if (!(gu >= 0 && gv >= 0 && gu <= segs && gv <= segs)) return;
    const i = Math.min(segs - 1, Math.floor(gu)), j = Math.min(segs - 1, Math.floor(gv));
    const fu = gu - i, fv = gv - j, a = j * n + i;
    // same split as the index buffer: (a, c, b) and (b, c, d)
    const tri = fu + fv <= 1 ? [a, 1 - fu - fv, a + 1, fu, a + n, fv]
      : [a + n + 1, fu + fv - 1, a + n, 1 - fu, a + 1, 1 - fv];
    let Y = 0, S = 0;
    for (let k = 0; k < 6; k += 2) {
      const yk = pos[tri[k] * 3 + 1];
      Y += yk * tri[k + 1];
      if (yk > y && tri[k + 1] > 1e-6) S += tri[k + 1] * (yk - y);
    }
    if (Y <= y || S <= 0) return;
    const f = (Y - y) / S;
    for (let k = 0; k < 6; k += 2) {
      const yk = pos[tri[k] * 3 + 1];
      if (yk > y && tri[k + 1] > 1e-6) pos[tri[k] * 3 + 1] = yk - (yk - y) * f;
    }
  };
  for (let i = 0; i < road.n - 1; i++) {
    const ax = road.x[i], az = road.z[i], bx = road.x[i + 1], bz = road.z[i + 1];
    if (Math.max(ax, bx) < b.x0 - pad || Math.min(ax, bx) > b.x1 + pad ||
        Math.max(az, bz) < b.z0 - pad || Math.min(az, bz) > b.z1 + pad) continue;
    const dx = bx - ax, dz = bz - az, L = Math.hypot(dx, dz);
    if (!L) continue;
    if (road.tunnel && road.tunnel[i] && road.tunnel[i + 1]) continue;     // a tunnel: under the hill
    const nx = -dz / L, nz = dx / L;
    // under a bridge deck keep the clearance the near carving gives; coarse rings also stay
    // clear of the widest road OpenStreetMap may give it later, so they never need rebuilding
    const drop = road.bridge[i] && road.bridge[i + 1] ? 2.5 : coarse ? 1 : final ? 0.02 : 0.4;
    for (let s = 0, k = Math.ceil(L / step); s <= k; s++) {
      const f = s / k, x = ax + dx * f, z = az + dz * f;
      const y = road.y[i] + (road.y[i + 1] - road.y[i]) * f - drop;
      const half = road.half[i] + (road.half[i + 1] - road.half[i]) * f;
      const e = final ? half : (coarse ? Math.max(half, 4.6) : half) + 1.2;   // the shoulder reaches half + 0.9
      lower(x, z, y); lower(x + nx * e, z + nz * e, y); lower(x - nx * e, z - nz * e, y);
    }
  }
}

// The other way round: where the ground beside the road (or a pavement's outer edge) is lower
// than the road, the ribbon stood on a wall of its own edge, the pavements on their outer face
// (Mt Hamilton's start, Rockridge): the triangles there are raised to just under the road bed,
// as a town's ground or a road's embankment would be. The road's shoulder (half + 1.2) and a
// pavement's outer edge come up; not more than FILL_MAX (a road high over a dip is on a bridge
// or an embankment the elevation model has: it stays), never under a bridge or in a tunnel.
const FILL_MAX = 2.5;
function fillRoad(pos, b, segs, road) {
  const n = segs + 1, w = b.x1 - b.x0, h = b.z1 - b.z0;
  const step = Math.min(w, h) / segs / 3, pad = 12;
  const raise = (x, z, y) => {
    const gu = (x - b.x0) / w * segs, gv = (z - b.z0) / h * segs;
    if (!(gu >= 0 && gv >= 0 && gu <= segs && gv <= segs)) return;
    const i = Math.min(segs - 1, Math.floor(gu)), j = Math.min(segs - 1, Math.floor(gv));
    const fu = gu - i, fv = gv - j, a = j * n + i;
    const tri = fu + fv <= 1 ? [a, 1 - fu - fv, a + 1, fu, a + n, fv]
      : [a + n + 1, fu + fv - 1, a + n, 1 - fu, a + 1, 1 - fv];
    let Y = 0, S = 0;
    for (let k = 0; k < 6; k += 2) {
      const yk = pos[tri[k] * 3 + 1];
      Y += yk * tri[k + 1];
      if (yk < y && tri[k + 1] > 1e-6) S += tri[k + 1] * (y - yk);
    }
    if (Y >= y || S <= 0 || y - Y > FILL_MAX) return;
    const f = (y - Y) / S;
    for (let k = 0; k < 6; k += 2) {
      const yk = pos[tri[k] * 3 + 1];
      if (yk < y && tri[k + 1] > 1e-6) pos[tri[k] * 3 + 1] = yk + (y - yk) * f;
    }
  };
  const pave = road.pave;
  for (let i = 0; i < road.n - 1; i++) {
    const ax = road.x[i], az = road.z[i], bx = road.x[i + 1], bz = road.z[i + 1];
    if (Math.max(ax, bx) < b.x0 - pad || Math.min(ax, bx) > b.x1 + pad ||
        Math.max(az, bz) < b.z0 - pad || Math.min(az, bz) > b.z1 + pad) continue;
    if ((road.tunnel && (road.tunnel[i] || road.tunnel[i + 1])) || road.bridge[i] || road.bridge[i + 1]) continue;
    const dx = bx - ax, dz = bz - az, L = Math.hypot(dx, dz);
    if (!L) continue;
    const nx = -dz / L, nz = dx / L;
    for (let s = 0, k = Math.ceil(L / step); s <= k; s++) {
      const f = s / k, x = ax + dx * f, z = az + dz * f;
      const y = road.y[i] + (road.y[i + 1] - road.y[i]) * f - 0.45;
      const half = road.half[i] + (road.half[i + 1] - road.half[i]) * f;
      for (const side of [1, -1]) {
        const ws = pave ? (side > 0 ? pave.left : pave.right) : null;
        const pw = ws && ws[i] > 0 && ws[i + 1] > 0 ? ws[i] + (ws[i + 1] - ws[i]) * f : 0;
        // the shoulder; with a pavement, its outer edge just under the paving's top
        raise(x + side * nx * (half + 1.2), z + side * nz * (half + 1.2), y);
        if (pw) {
          const e = half + pw + 0.3;
          raise(x + side * nx * e, z + side * nz * e, y + 0.45 + 0.05);
        }
      }
    }
  }
}

// Cliffs (OpenStreetMap lines, the top on their left): the elevation model smooths a cliff into
// a slope, so the ground just below the line is lowered to the height found a little way off
// on that side: the drop then falls within one grid cell (steep: ROCK_GLSL draws it as rock).
// The top is left as it is (the ground above may go on rising). In the tile's pixels (256 a
// side). Only where the two sides differ by 3 m or more.
const CLIFF_W = 1.6, CLIFF_REACH = 2.6;     // in grid cells: the ground set, where heights are read
function steepCliffs(pos, n, segs, dem, cliffs) {
  const cell = 256 / segs, W = CLIFF_W * cell, R = CLIFF_REACH * cell;
  // never below the sea (the elevation model reads the sea floor offshore: the sea is drawn at 0)
  const at = (px, py) => Math.max(0, sampleDem(dem, Math.min(1, Math.max(0, px / 256)), Math.min(1, Math.max(0, py / 256))));
  for (const l of cliffs) for (let k = 0; k + 3 < l.length; k += 2) {
    const ax = l[k], ay = l[k + 1], dx = l[k + 2] - ax, dy = l[k + 3] - ay, L = Math.hypot(dx, dy);
    if (L < 1e-6) continue;
    const tx = dx / L, ty = dy / L, nx = -ty, ny = tx;          // right of the line (y down): its foot
    const i0 = Math.max(0, Math.floor((Math.min(ax, ax + dx) - W) / cell)), i1 = Math.min(segs, Math.ceil((Math.max(ax, ax + dx) + W) / cell));
    const j0 = Math.max(0, Math.floor((Math.min(ay, ay + dy) - W) / cell)), j1 = Math.min(segs, Math.ceil((Math.max(ay, ay + dy) + W) / cell));
    for (let j = j0; j <= j1; j++) for (let i = i0; i <= i1; i++) {
      const px = i * cell - ax, py = j * cell - ay;
      const t = px * tx + py * ty, s = px * nx + py * ny;
      if (t < 0 || t > L || s <= 0 || s > W) continue;
      const cx = ax + tx * t, cy = ay + ty * t;
      const top = at(cx - nx * R, cy - ny * R), foot = at(cx + nx * R, cy + ny * R);
      if (top - foot < 3) continue;
      const q = (j * n + i) * 3 + 1;
      pos[q] = Math.min(pos[q], foot);
    }
  }
}

// carve: shape a road bed (near tiles); every level gets clearRoad.
function terrainGeometry(b, dem, segs, road, skirt, carve = true, surf = null, cliffs = null) {
  const n = segs + 1;
  const pos = new Float32Array((n * n + 4 * n) * 3);
  const uv = new Float32Array((n * n + 4 * n) * 2);
  const w = b.x1 - b.x0, h = b.z1 - b.z0;
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
    const u = i / segs, v = j / segs;
    let Y = sampleDem(dem, u, v);
    if (surf && Y < 8) {                  // the sea is flat at 0 m (the DEM reads 0-4 m over shallow water)
      const sea = seaAt(surf, u, v);
      if (sea > 0) Y *= 1 - sea;
    }
    pos[(j * n + i) * 3 + 1] = Y;
  }
  if (cliffs?.length) steepCliffs(pos, n, segs, dem, cliffs);
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
    const u = i / segs, v = j / segs;
    const X = b.x0 + u * w, Z = b.z0 + v * h;
    let Y = pos[(j * n + i) * 3 + 1];
    if (road && carve) {  // carve the road bed so the ribbon sits in a cutting, not on the hillside
      const r = road.nearest(X, Z, 32);
      if (r && r.tunnel) {
        // a tunnel: the hill stays over it (only its mouths are cut, by the road either side)
      } else if (r && r.bridge) {   // a bridge: only cut what would poke through the deck; the valley stays open
        if (r.dist < r.half + 3) Y = Math.min(Y, r.y - 2.5);
      } else if (r) {
        const bed = r.y - 0.4;
        if (r.dist < r.half + 4) Y = bed;
        else { let t = (r.dist - r.half - 4) / 24; t = t * t * (3 - 2 * t); Y = bed + (Y - bed) * t; }
      }
    }
    const k = j * n + i;
    pos[k * 3] = X; pos[k * 3 + 1] = Y; pos[k * 3 + 2] = Z;
    uv[k * 2] = u; uv[k * 2 + 1] = 1 - v;
  }
  if (road) clearRoad(pos, b, segs, road, !carve);
  if (road && carve) {
    fillRoad(pos, b, segs, road);
    // a raised triangle (~19 m across) can reach from the shoulder's or a pavement's outer edge
    // over the road itself: the road wins (it was under the ground by up to 14 m, 32 km of it
    // over the sample routes), the fill elsewhere stays
    clearRoad(pos, b, segs, road, false, true);
  }
  const idx = [];
  for (let j = 0; j < segs; j++) for (let i = 0; i < segs; i++) {
    const a = j * n + i, b2 = a + 1, c = a + n, d = c + 1;
    idx.push(a, c, b2, b2, c, d);
  }
  // skirts hide cracks between neighbouring tiles / LODs
  const edges = [[...Array(n).keys()].map(i => i), [...Array(n).keys()].map(i => (n - 1) * n + i),
    [...Array(n).keys()].map(j => j * n), [...Array(n).keys()].map(j => j * n + n - 1)];
  let next = n * n;
  const skirtSrc = [];   // skirt vertex -> the edge vertex it hangs from
  for (const e of edges) {
    const start = next;
    for (const k of e) {
      skirtSrc.push([next, k]);
      pos[next * 3] = pos[k * 3]; pos[next * 3 + 1] = pos[k * 3 + 1] - skirt; pos[next * 3 + 2] = pos[k * 3 + 2];
      uv[next * 2] = uv[k * 2]; uv[next * 2 + 1] = uv[k * 2 + 1];
      next++;
    }
    for (let m = 0; m < n - 1; m++) {
      const a = e[m], b2 = e[m + 1], c = start + m, d = start + m + 1;
      idx.push(a, b2, c, b2, d, c, a, c, b2, b2, c, d); // both windings: always visible
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
  g.setIndex(idx);
  g.computeVertexNormals();
  // Skirt faces are double-sided, so their normals cancel to zero and render black. Light the
  // skirt like the slope above it so it blends in wherever it shows.
  const nrm = g.attributes.normal.array;
  for (const [s, k] of skirtSrc) { nrm[s * 3] = nrm[k * 3]; nrm[s * 3 + 1] = nrm[k * 3 + 1]; nrm[s * 3 + 2] = nrm[k * 3 + 2]; }
  g.computeBoundingSphere();
  if (carve) {
    // room for the coarse triangles after the fine ones, in the same index buffer (tileDetail
    // switches with the draw range: a second index buffer would outlive the geometry on the GPU)
    const fine = g.index.array, both = new fine.constructor(fine.length * 2);
    both.set(fine);
    g.setIndex(new THREE.BufferAttribute(both, 1));
    g.setDrawRange(0, fine.length);
    g.userData.fineN = fine.length; g.userData.gridN = segs * segs * 6;
  }
  return g;
}

// Fine-grained ground noise blended in close to the camera, so the satellite
// image (2 m/pixel at best) doesn't look like a smeared photo at your feet.
function detailTexture() {
  const N = 256, c = document.createElement('canvas');
  c.width = c.height = N;
  const g = c.getContext('2d'), img = g.createImageData(N, N);
  const rnd = (x, y) => { const v = Math.sin(x * 127.1 + y * 311.7) * 43758.5453; return v - Math.floor(v); };
  for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
    let v = 0, amp = 0.5, f = 1;
    for (let o = 0; o < 4; o++) {  // value-noise octaves, tileable
      const p = N / (8 * f), fx = x / p, fy = y / p, ix = Math.floor(fx), iy = Math.floor(fy), tx = fx - ix, ty = fy - iy;
      const m = 8 * f, h = (a, b) => rnd(((a % m) + m) % m + o * 17, ((b % m) + m) % m);
      const sx = tx * tx * (3 - 2 * tx), sy = ty * ty * (3 - 2 * ty);
      v += amp * ((h(ix, iy) * (1 - sx) + h(ix + 1, iy) * sx) * (1 - sy) + (h(ix, iy + 1) * (1 - sx) + h(ix + 1, iy + 1) * sx) * sy);
      amp *= 0.5; f *= 2;
    }
    v = v * 0.75 + rnd(x, y) * 0.25;   // + grain
    const k = (y * N + x) * 4, b = Math.round(v * 255);
    img.data[k] = img.data[k + 1] = img.data[k + 2] = b; img.data[k + 3] = 255;
  }
  g.putImageData(img, 0, 0);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.anisotropy = 8;
  return t;
}

// Height of a terrain tile's surface at (X, Z): the same triangles the mesh draws (as
// clearRoad picks them), so things stood on the ground neither float nor sink.
function surfaceY(pos, b, segs, X, Z) {
  const n = segs + 1;
  const gu = Math.max(0, Math.min(segs, (X - b.x0) / (b.x1 - b.x0) * segs));
  const gv = Math.max(0, Math.min(segs, (Z - b.z0) / (b.z1 - b.z0) * segs));
  const i = Math.min(segs - 1, Math.floor(gu)), j = Math.min(segs - 1, Math.floor(gv));
  const fu = gu - i, fv = gv - j, a = j * n + i;
  const y = (k) => pos[k * 3 + 1];
  return fu + fv <= 1 ? y(a) * (1 - fu - fv) + y(a + 1) * fu + y(a + n) * fv
    : y(a + n + 1) * (fu + fv - 1) + y(a + n) * (1 - fu) + y(a + 1) * (1 - fv);
}

// Asphalt, 4 m × 4 m and seamless: weathered grey (roads in use are mid grey, not the black of
// fresh asphalt: ~90-170 of 255 in photos in the sun), fine aggregate at two sizes, darker binder-rich blotches,
// a few patches and hairline cracks. The paint is not in it: roadMaterial draws the lines in
// metres from the road's edge, so they are the same width on a lane and on a highway.
const ASPHALT_M = 4;
function roadTexture() {
  const N = 512, c = document.createElement('canvas');
  c.width = c.height = N;
  const g = c.getContext('2d');
  let seed = 9;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const wrapped = (x, y, r, draw) => {        // draw again across the edges: the tile repeats
    for (const ox of [-N, 0, N]) for (const oy of [-N, 0, N]) {
      if (x + ox + r < 0 || x + ox - r > N || y + oy + r < 0 || y + oy - r > N) continue;
      draw(x + ox, y + oy);
    }
  };
  g.fillStyle = '#76787b'; g.fillRect(0, 0, N, N);
  for (let i = 0; i < 60; i++) {               // broad tone: binder-rich and sun-bleached patches
    const x = rnd() * N, y = rnd() * N, r = 40 + rnd() * 110, v = rnd() < 0.5 ? 70 : 150;
    wrapped(x, y, r, (X, Y) => {
      const gr = g.createRadialGradient(X, Y, 0, X, Y, r);
      gr.addColorStop(0, `rgba(${v},${v},${v + 3},0.10)`); gr.addColorStop(1, `rgba(${v},${v},${v + 3},0)`);
      g.fillStyle = gr; g.fillRect(X - r, Y - r, 2 * r, 2 * r);
    });
  }
  for (let i = 0; i < 5; i++) {                // repairs: slightly darker, square-cut patches
    const x = rnd() * N, y = rnd() * N, w = 30 + rnd() * 70, h = 20 + rnd() * 90;
    wrapped(x, y, Math.max(w, h), (X, Y) => { g.fillStyle = 'rgba(40,41,44,0.18)'; g.fillRect(X, Y, w, h); });
  }
  for (let i = 0; i < 26000; i++) {            // aggregate: small light and dark stones
    const x = rnd() * N, y = rnd() * N, big = rnd() < 0.12, r = big ? 1.1 + rnd() * 1.2 : 0.5 + rnd() * 0.6;
    const v = rnd() < 0.55 ? 135 + rnd() * 60 : 50 + rnd() * 25;
    g.fillStyle = `rgba(${v},${v},${v + 2},${big ? 0.55 : 0.4})`;
    wrapped(x, y, r, (X, Y) => g.fillRect(X - r, Y - r, 2 * r, 2 * r));
  }
  g.strokeStyle = 'rgba(30,30,33,0.55)'; g.lineWidth = 1.1;
  for (let i = 0; i < 7; i++) {                 // hairline cracks (drawn again across the edges too)
    let x = rnd() * N, y = rnd() * N, a = rnd() * Math.PI * 2;
    const path = [[x, y]];
    for (let k = 0; k < 14; k++) { a += (rnd() - 0.5) * 0.9; x += Math.cos(a) * 6; y += Math.sin(a) * 6; path.push([x, y]); }
    for (const ox of [-N, 0, N]) for (const oy of [-N, 0, N]) {
      g.beginPath(); path.forEach(([px, py], k) => k ? g.lineTo(px + ox, py + oy) : g.moveTo(px + ox, py + oy)); g.stroke();
    }
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}

// The road (extra 0) or its shoulder (extra > 0) as a strip along the route. Besides the uv,
// each vertex carries `road`: metres across from the centre line (left +), the road's
// half-width there, metres along the route, and the strip's own half-width (roadMaterial and
// shoulderMaterial draw from these). extra may be a function of the distance along the route.
function ribbon(geo, extra, lift, vScale, uMetres = 0) {
  const n = geo.n;
  const pos = new Float32Array(n * 2 * 3), uv = new Float32Array(n * 2 * 2), road = new Float32Array(n * 2 * 4), idx = [];
  for (let i = 0; i < n; i++) {
    const a = Math.max(0, i - 1), b = Math.min(n - 1, i + 1);
    let dx = geo.x[b] - geo.x[a], dz = geo.z[b] - geo.z[a];
    const L = Math.hypot(dx, dz) || 1; dx /= L; dz /= L;
    const nx = -dz, nz = dx;  // left normal
    const ex = typeof extra === 'function' ? extra(geo.d[i]) : extra;
    const y = geo.y[i] + lift, half = geo.half[i] + ex;
    pos.set([geo.x[i] + nx * half, y, geo.z[i] + nz * half, geo.x[i] - nx * half, y, geo.z[i] - nz * half], i * 6);
    const v = geo.d[i] / vScale;
    if (uMetres) uv.set([half / uMetres, v, -half / uMetres, v], i * 4);
    else uv.set([0, v, 1, v], i * 4);
    // the 4th: the strip's half-width; on the road itself (extra 0), its paint (roadMaterial)
    const w = ex === 0 && geo.paint ? geo.paint[i] : half;
    road.set([half, geo.half[i], geo.d[i], w, -half, geo.half[i], geo.d[i], w], i * 8);
    if (i < n - 1) { const k = i * 2; idx.push(k, k + 2, k + 1, k + 1, k + 2, k + 3); }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
  g.setAttribute('road', new THREE.BufferAttribute(road, 4));
  g.setIndex(idx);
  g.computeVertexNormals();
  return g;
}
const roadGeometry = (geo) => ribbon(geo, 0, 0.12, ASPHALT_M, ASPHALT_M);
// the verge: 0.55–1.15 m beyond the asphalt, wider and narrower along the road
const shoulderGeometry = (geo) => ribbon(geo, (d) => 0.85 + 0.3 * (Math.sin(d / 37) * 0.6 + Math.sin(d / 13.7 + 1.3) * 0.4), 0.02, 12);

// GLSL shared by the road and its verge: smooth value noise over metres
const ROAD_NOISE = `
  // the lattice repeats every 4096 cells, so the hash never sees the huge numbers of a
  // 200 km route (sin() of them is unreliable on some GPUs) and the noise stays continuous
  float rHash(vec2 p) { p = mod(p, 4096.0); return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
  float rNoise(vec2 p) {
    vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(rHash(i), rHash(i + vec2(1, 0)), f.x), mix(rHash(i + vec2(0, 1)), rHash(i + vec2(1, 1)), f.x), f.y);
  }`;
function withRoadVarying(shader) {
  shader.vertexShader = shader.vertexShader
    .replace('#include <common>', '#include <common>\nattribute vec4 road;\nvarying vec4 vRoad;')
    .replace('#include <uv_vertex>', '#include <uv_vertex>\nvRoad = road;');
  shader.fragmentShader = shader.fragmentShader.replace('#include <common>', '#include <common>\nvarying vec4 vRoad;' + ROAD_NOISE);
}

// A bend's chevron sign face, pointing left or right: a black chevron on yellow (North America,
// Australia and elsewhere), or the wide white panel with red chevrons of Spain and its neighbours.
function chevronCanvas(wide, left) {
  const c = document.createElement('canvas');
  c.width = wide ? 512 : 128; c.height = wide ? 134 : 160;
  const g = c.getContext('2d'), W = c.width, H = c.height;
  g.fillStyle = wide ? '#f4f4f0' : '#f2c200'; g.fillRect(0, 0, W, H);
  g.fillStyle = wide ? '#d0202a' : '#151515';
  const one = (cx, cw) => {       // a chevron pointing left, its tip at cx, cw wide
    g.beginPath();
    g.moveTo(cx, H / 2); g.lineTo(cx + cw * 0.55, H * 0.04); g.lineTo(cx + cw, H * 0.04);
    g.lineTo(cx + cw * 0.45, H / 2); g.lineTo(cx + cw, H * 0.96); g.lineTo(cx + cw * 0.55, H * 0.96); g.closePath(); g.fill();
  };
  if (!left) { g.translate(W, 0); g.scale(-1, 1); }
  if (wide) for (let k = 0; k < 4; k++) one(8 + k * 125, 110);
  else one(W * 0.16, W * 0.62);
  if (!wide) { g.setTransform(1, 0, 0, 1, 0, 0); g.strokeStyle = '#151515'; g.lineWidth = 6; g.strokeRect(3, 3, W - 6, H - 6); }
  return c;
}

// Asphalt with its paint: edge lines 12 cm wide, 20 cm in from the edge; a dashed centre line
// (3 m of every 9) where the road is wide enough for two lanes (5.5 m and more). The paint is
// worn in places; the asphalt is a little lighter along the edges (dust, no traffic) and
// darker in the wheel tracks, with broad changes of tone every few tens of metres.
// side: a road beside the route (drawn under the ridden one where they meet); paint: its lines;
// color: a tint (gravel).
// The rain on every road (world.js setWeather): wet 0..1, sky: the colour a wet road shows of the
// sky (the horizon's haze), shared by all the roads' materials.
const ROAD_WET = { wet: { value: 0 }, sky: { value: new THREE.Color(0xb9cbe0) } };
// The centre line's style where the ride is (setRoute: regionOf): 0 a white dash (Europe,
// Australia...), 1 two solid yellow lines 10 cm wide and 10 cm apart (North America).
const ROAD_PAINT = { yellow: { value: 0 } };
function roadMaterial(map, { side = false, paint = true, color = 0xffffff, pale = null } = {}) {
  const m = new THREE.MeshStandardMaterial({ map, color, roughness: color === 0xffffff ? 0.88 : 0.97, polygonOffset: true,
    polygonOffsetFactor: side ? -1 : -2, polygonOffsetUnits: side ? -3 : -4 });
  m.onBeforeCompile = (shader) => {
    cloudShadow(shader);      // the clouds' shadows drift over it
    withRoadVarying(shader);
    shader.uniforms.roadWet = ROAD_WET.wet;
    shader.uniforms.roadSky = ROAD_WET.sky;
    shader.uniforms.roadYellow = ROAD_PAINT.yellow;
    shader.fragmentShader = shader.fragmentShader.replace('#include <common>', '#include <common>\nuniform float roadWet;\nuniform vec3 roadSky;\nuniform float roadYellow;\nfloat wetRefl = 0.0;')
      .replace('#include <emissivemap_fragment>', `#include <emissivemap_fragment>
      // wet: the sky in the water on the road, strongest looking along it (Fresnel), more in the puddles
      if (wetRefl > 0.0) {
        float fres = pow(1.0 - abs(dot(normalize(vViewPosition), normal)), 4.0);
        totalEmissiveRadiance += roadSky * (0.06 + 0.7 * fres) * wetRefl;
      }`)
      .replace('#include <map_fragment>', `#include <map_fragment>
      {
        float ax = abs(vRoad.x), hw = vRoad.y, along = vRoad.z;
        float fx = max(fwidth(vRoad.x), 1e-4), fz = max(fwidth(along), 1e-4);
        float tone = rNoise(vec2(vRoad.x * 0.4, along / 23.0)) * 0.6 + rNoise(vec2(vRoad.x * 0.1, along / 71.0)) * 0.4;
        diffuseColor.rgb *= 0.9 + 0.2 * tone;
        ${pale ? `diffuseColor.rgb = mix(diffuseColor.rgb, vec3(${pale.join(', ')}) * (0.85 + 0.3 * tone), 0.85);   // paving, not asphalt` : ''}
        ${pale ? '' : `
        // repairs: now and then a few metres of one lane relaid, a darker or a paler tone, its
        // seams a little darker still
        {
          float cell = floor(along / 40.0), h = rHash(vec2(cell, 17.0)), at = mod(along, 40.0);
          float p0 = fract(h * 7.3) * 30.0, p1 = p0 + 2.0 + fract(h * 13.1) * 9.0;
          float sd = fract(h * 29.0) < 0.5 ? -1.0 : 1.0, x = vRoad.x * sd;
          float inA = smoothstep(p0 - fz, p0 + fz, at) * (1.0 - smoothstep(p1 - fz, p1 + fz, at));
          float inX = smoothstep(-0.1 - fx, -0.1 + fx, x) * (1.0 - smoothstep(hw * 0.92 - fx, hw * 0.92 + fx, x));
          float rp = inA * inX * step(h, 0.35);
          float seam = rp * (1.0 - smoothstep(0.0, 0.06 + fz, min(min(at - p0, p1 - at), min(x + 0.1, hw * 0.92 - x))));
          diffuseColor.rgb *= mix(1.0, fract(h * 53.0) < 0.6 ? 0.78 : 1.12, rp) * (1.0 - 0.25 * seam);
        }
        // the edge crumbles and the verge's dirt comes over it, ragged along the road: wider on a
        // lane with no paint (up to 45 cm), short of the edge line where there is one
        {
          float rag = rNoise(vec2(along * 0.8, 3.1)) * 0.6 + rNoise(vec2(along * 4.5, 7.7)) * 0.4;
          float cw = mix(0.04, mix(0.45, 0.19, clamp(vRoad.w, 0.0, 1.0)), rag * rag);
          float grit = rNoise(vec2(vRoad.x * 11.0, along * 9.0));
          float crumb = smoothstep(hw - cw - 0.05, hw - cw + 0.03, ax + 0.06 * (grit - 0.5));
          diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.3, 0.26, 0.2) * (0.7 + 0.6 * grit), crumb * 0.9);
        }`}
        float lane = hw * 0.5, track = 1.0 - smoothstep(0.15, 0.55, abs(ax - lane));
        diffuseColor.rgb *= 1.0 - 0.07 * track;                        // polished wheel tracks
        diffuseColor.rgb *= 1.0 + 0.16 * smoothstep(hw - 0.55, hw, ax);  // dusty, untrodden edges
        float edge = 1.0 - smoothstep(0.06 - fx, 0.06 + fx, abs(ax - (hw - 0.26)));
        float toDash = abs(mod(along + 3.0, 9.0) - 4.5);                // from the dash's middle: 3 m of every 9
        float dash = 1.0 - smoothstep(1.5 - fz, 1.5 + fz, toDash);
        float centre = (1.0 - smoothstep(0.06 - fx, 0.06 + fx, ax)) * dash * step(2.75, hw);
        // North America: a double solid yellow line instead (each 10 cm, 10 cm apart)
        float yellowC = (1.0 - smoothstep(0.05 - fx, 0.05 + fx, abs(ax - 0.1))) * step(2.75, hw) * roadYellow;
        centre = mix(centre, 0.0, roadYellow);
        float wear = rNoise(vec2(vRoad.x * 9.0, along * 1.7)) * 0.5 + rNoise(vec2(vRoad.x * 2.0, along * 0.3)) * 0.5;
        float worn = (0.7 + 0.3 * smoothstep(0.1, 0.45, wear)) * clamp(vRoad.w, 0.0, 1.0);   // worn, never gone; none across a junction (side-roads.js), none on a lane (RouteGeo.paint)
        float paint = max(edge, centre) * worn;
        diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.80, 0.80, 0.76), paint * ${paint ? '0.9' : '0.0'});
        diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.78, 0.55, 0.08), yellowC * worn * ${paint ? '0.9' : '0.0'});
        if (roadWet > 0.0) {
          // puddles in the low spots off the wheel tracks; the asphalt darker, soaked
          float pn = rNoise(vec2(vRoad.x * 0.7, along / 2.3)) * 0.65 + rNoise(vec2(vRoad.x * 2.1, along / 0.9)) * 0.35;
          float puddle = smoothstep(0.6, 0.68, pn) * (1.0 - 0.8 * track) * smoothstep(0.3, 1.0, roadWet);
          diffuseColor.rgb *= 1.0 - roadWet * (0.35 + 0.3 * puddle);
          wetRefl = roadWet * (0.35 + 0.65 * puddle);
        }
      }`);
  };
  m.customProgramCacheKey = () => 'road2-' + (paint ? 1 : 0) + (side ? 's' : '') + (pale ? 'p' : '');   // the same onBeforeCompile source, another shader
  return m;
}

// The verge: gravel and dust by the asphalt, fading into the ground (the imagery) outwards,
// so the road sits in the landscape instead of on a uniform strip.
function shoulderMaterial(detail, snowU = { value: 1e6 }) {
  const m = new THREE.MeshStandardMaterial({ color: 0x8a8070, map: detail, roughness: 1, transparent: true, depthWrite: false,
    polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -2 });
  m.onBeforeCompile = (shader) => {
    cloudShadow(shader);      // the clouds' shadows drift over it
    withRoadVarying(shader);
    shader.uniforms.snowLine = snowU;
    shader.vertexShader = shader.vertexShader.replace('#include <common>', '#include <common>\nvarying float vSY;')
      .replace('#include <project_vertex>', '#include <project_vertex>\nvSY = (modelMatrix * vec4(transformed, 1.0)).y;');
    shader.fragmentShader = shader.fragmentShader.replace('#include <common>', '#include <common>\nvarying float vSY;\nuniform float snowLine;')
      .replace('#include <map_fragment>', `#include <map_fragment>
      {
        float ax = abs(vRoad.x), hw = vRoad.y, outer = vRoad.w;
        float n = rNoise(vec2(vRoad.x * 1.3, vRoad.z / 3.0));
        diffuseColor.rgb *= 0.85 + 0.3 * n;
        // above the snow line (SNOW_GLSL): the plough's bank, grey with grit, whiter outwards
        float sn = smoothstep(snowLine - 50.0, snowLine + 50.0, vSY);
        diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.62, 0.64, 0.68) * (0.85 + 0.3 * n) * mix(0.85, 1.25, smoothstep(hw, outer, ax)), sn * 0.9);
        diffuseColor.a *= 1.0 - smoothstep(hw + 0.1, outer + 0.15 * (n - 0.5), ax);
      }`);
  };
  return m;
}

// Roads beside the route (OpenStreetMap: osm.side_roads), drawn on the near tiles they cross,
// standing on that tile's drawn ground. Where one meets the ridden road it rises to it over the
// last 10 m and runs on under it, so the junction is filled.
function sideRoadMaterials(map) {
  return [roadMaterial(map, { side: true }), roadMaterial(map, { side: true, paint: false }),
    roadMaterial(map, { side: true, paint: false, color: 0xc9b493 }),
    // a cycle path or a pedestrian street: pale, not a road's dark asphalt
    roadMaterial(map, { side: true, paint: false, pale: [0.42, 0.38, 0.33] })];
}

// Where an arch goes: the first point from d0 (stepping `way`: 1 on, -1 back) within 150 m where
// the road runs straight for 8 m either side (no 2 m piece turning 12° or more), else the straightest.
// at(d) -> [x, z]. Returns {d, heading} (heading: the rotation about y that faces the way on).
export function archSpot(at, length, d0, way = 1) {
  const hd = (a, b) => { const [ax, az] = at(a), [bx, bz] = at(b); return Math.atan2(bx - ax, bz - az); };
  const clampD = (x) => Math.max(0, Math.min(length, x));
  let best = null;
  for (let k = 0; k <= 150; k += 2) {
    const d = clampD(d0 + way * k);
    if (d - 8 < 0 || d + 8 > length) { if (k > 0 && (d <= 0 || d >= length)) break; continue; }
    // the most any 2 m piece turns from the first (a chord across a hairpin would look straight)
    const h0 = hd(d - 8, d - 6);
    let turn = 0;
    for (let x = d - 6; x < d + 8 - 1e-6; x += 2) {
      let t = Math.abs(hd(x, x + 2) - h0);
      if (t > Math.PI) t = 2 * Math.PI - t;
      turn = Math.max(turn, t);
    }
    if (!best || turn < best.turn) best = { d, turn };
    if (turn < 0.21) break;
  }
  const d = best ? best.d : clampD(d0);
  const a = best ? d - 6 : Math.max(0, d - 5), b = best ? d + 6 : Math.min(length, Math.max(d + 5, 5));
  return { d, heading: hd(a, b) };
}

// span: from post to post (m), the road's width and a little more
function makeArch(text, color, span = 12) {
  const g = new THREE.Group();
  const m = new THREE.MeshStandardMaterial({ color, roughness: 0.6 });
  for (const s of [-1, 1]) {
    const post = new THREE.Mesh(new THREE.BoxGeometry(0.5, 6, 0.5), m);
    post.position.set(s * span / 2, 3, 0); g.add(post);
  }
  const c = document.createElement('canvas'); c.width = 1024; c.height = 128;
  const x = c.getContext('2d');
  x.fillStyle = '#' + color.toString(16).padStart(6, '0'); x.fillRect(0, 0, 1024, 128);
  x.fillStyle = '#fff'; x.font = 'bold 84px system-ui, sans-serif'; x.textAlign = 'center'; x.textBaseline = 'middle';
  x.fillText(text, 512, 68);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  const banner = new THREE.Mesh(new THREE.BoxGeometry(span + 0.5, 1.5, 0.3),
    [m, m, m, m, new THREE.MeshBasicMaterial({ map: t }), new THREE.MeshBasicMaterial({ map: t })]);
  banner.position.y = 6.2; g.add(banner);
  return g;
}

// --------------------------------------------------------------------------

// Where the sun is (sun.js) at the time of day chosen (setting time_of_day), on today's date at
// latitude `lat`, as a world-axes vector.
export function sunDirection(lat, date = new Date(), time = 'morning') {
  const v = sunVector(lat, date, time);
  return new THREE.Vector3(v.x, v.y, v.z);
}

// Group ride riders: a kit colour pair from the rider's id, and a name tag over their head.
function hashId(id) { let h = 7; for (const c of String(id)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; }
const GROUP_KITS = [['#2a9d8f', '#e9c46a'], ['#e63946', '#f1faee'], ['#457b9d', '#a8dadc'], ['#ffb703', '#023047'],
  ['#8338ec', '#ffbe0b'], ['#06d6a0', '#073b4c'], ['#f72585', '#4cc9f0'], ['#588157', '#dad7cd'], ['#264653', '#f4a261']];
export function groupKit(id) { return GROUP_KITS[hashId(id) % GROUP_KITS.length]; }
export function nameTag(name, colour) {
  const c = document.createElement('canvas'); c.width = 256; c.height = 64;
  const g = c.getContext('2d');
  g.font = 'bold 34px system-ui, sans-serif';
  const w = Math.min(248, g.measureText(name).width + 28);
  g.fillStyle = 'rgba(15,18,24,.72)'; g.beginPath(); g.roundRect((256 - w) / 2, 8, w, 48, 14); g.fill();
  g.fillStyle = colour; g.fillRect((256 - w) / 2 + 10, 24, 6, 16);
  g.fillStyle = '#fff'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(name, 128 + 6, 33, 220);
  const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace;
  const tag = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
  // anchored at its bottom edge, just over the rider's head: wherever the camera is, the label
  // sits on the head instead of drifting to the horizon (the camera is about as high as a label)
  tag.center.set(0.5, 0);
  tag.scale.set(LABEL.worldH * LABEL.aspect, LABEL.worldH, 1); tag.position.set(0, LABEL.headM, 0); tag.renderOrder = 5;
  return tag;
}

// Size, fade and hide name tags (labels.js): entries [{ id, tag (a nameTag sprite), pos (its
// world position: the label's bottom edge), prio (0: the rider followed) }]. A tag keeps the screen size clamped, fades
// out near the camera and is hidden where it would cover a more important one.
const _lv = new THREE.Vector3(), _ld = new THREE.Vector3();
export function placeLabels(camera, renderer, entries) {
  const el = renderer && renderer.domElement;
  if (!el || !entries.length) return;
  const W = el.clientWidth || el.width, H = el.clientHeight || el.height;
  camera.getWorldDirection(_ld);
  const items = entries.map(e => {
    const front = _ld.dot(_lv.copy(e.pos).sub(camera.position)) > 0;     // not behind the camera
    _lv.copy(e.pos).project(camera);
    return { id: e.id, x: (_lv.x + 1) / 2 * W, y: (1 - _lv.y) / 2 * H, dist: camera.position.distanceTo(e.pos), front, prio: e.prio || 0 };
  });
  const lay = layoutLabels(items, { width: W, height: H, fov: camera.fov });
  for (const e of entries) {
    const r = lay.get(e.id), t = e.tag;
    t.visible = !!r && r.show;
    if (!t.visible) continue;
    t.scale.set(LABEL.worldH * LABEL.aspect * r.scale, LABEL.worldH * r.scale, 1);
    t.material.opacity = r.opacity;
  }
}

const _one3 = new THREE.Vector3();
const _trafP = new THREE.Vector3(), _trafQ = new THREE.Vector3(), _trafV = new THREE.Vector3(), _trafOne = new THREE.Vector3(1, 1, 1), _carS = new THREE.Vector3();
const _pplL = new THREE.Matrix4(), _pplM = new THREE.Matrix4(), _trafE2 = new THREE.Euler(), _pplS = new THREE.Vector3();

// A mesh-build.js shape (cars.js, people.js) as a geometry: position, colour, paint.
function paintGeometry({ pos, col, paint }) {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setAttribute('color', new THREE.BufferAttribute(col, 3));
  g.setAttribute('paint', new THREE.BufferAttribute(paint, 1));
  g.computeVertexNormals();
  return g;
}

// Its material: the vertex colour times the instance's colour where paint is 1 (a car's paint, a
// shirt), times the instance's tone where it is -1 (tone: an instanced attribute, a person's
// skin or hair), alone where it is 0 (glass, tyres, shoes).
function paintMaterial(tone = false) {
  const mat = new THREE.MeshLambertMaterial({ vertexColors: true });
  mat.onBeforeCompile = (sh) => {
    sh.vertexShader = sh.vertexShader.replace('#include <common>', `#include <common>\nattribute float paint;${tone ? '\nattribute vec3 tone;' : ''}`)
      .replace('#include <color_vertex>', `#include <color_vertex>\n#ifdef USE_INSTANCING_COLOR\n  vColor.xyz = color.xyz * (paint > 0.5 ? instanceColor.xyz : paint < -0.5 ? ${tone ? 'tone' : 'vec3(1.0)'} : vec3(1.0));\n#endif`);
  };
  mat.customProgramCacheKey = () => (tone ? 'paint-tone' : 'paint');     // (the same source text: keep them apart)
  return mat;
}

// Cars of four body types in one mesh (cars.js carMesh): each vertex has the saloon's position
// and normal and the other types' (pos1-3, nor1-3); a car's type rides in its matrix, the x
// scale 1 + 0.002 * type (carMatrixScale), and picks which. On the material and on the
// shadow's depth material, after their own patches.
const CAR_TYPE_GLSL = `
attribute vec3 pos1; attribute vec3 pos2; attribute vec3 pos3;
attribute vec3 nor1; attribute vec3 nor2; attribute vec3 nor3;
float carType() { return floor((length(instanceMatrix[0].xyz) - 1.0) * 500.0 + 0.5); }`;
function carTypes(mat) {
  const before = mat.onBeforeCompile;
  mat.onBeforeCompile = (sh, r) => {
    if (before) before(sh, r);
    sh.vertexShader = sh.vertexShader.replace('#include <common>', `#include <common>\n#ifdef USE_INSTANCING${CAR_TYPE_GLSL}\n#endif`)
      .replace('#include <beginnormal_vertex>', `#include <beginnormal_vertex>
#ifdef USE_INSTANCING
  { float ct = carType(); if (ct > 0.5) objectNormal = ct < 1.5 ? nor1 : ct < 2.5 ? nor2 : nor3; }
#endif`)
      .replace('#include <begin_vertex>', `#include <begin_vertex>
#ifdef USE_INSTANCING
  { float ct = carType(); if (ct > 0.5) transformed = ct < 1.5 ? pos1 : ct < 2.5 ? pos2 : pos3; }
#endif`);
  };
  const key = mat.customProgramCacheKey?.bind(mat);
  mat.customProgramCacheKey = () => `${key ? key() : ''}+cartypes`;
}
const carScale = (type, v) => v.set(1 + 0.002 * type, 1, 1);
const _trafM = new THREE.Matrix4(), _trafQt = new THREE.Quaternion(), _trafE = new THREE.Euler(0, 0, 0, 'YXZ'), _trafC = new THREE.Color();

export class World {
  // maxFps: optional frame-rate cap (0 = display rate); saves power and leaves CPU for slow machines
  constructor(canvas, quality = 'medium', maxFps = 0) {
    this.canvas = canvas;
    this.q = QUALITY[quality] || QUALITY.medium;
    if (!maxFps && this.q.maxFps) maxFps = this.q.maxFps;
    // No WebGL (disabled, blocklisted GPU, policy): no 3D view, but the rest of the app (menus,
    // devices, activities, riding with the HUD) must still work. The world then keeps its scene
    // in memory only: nothing is drawn and no terrain is downloaded.
    try {
      this.renderer = new THREE.WebGLRenderer({ canvas, antialias: this.q.antialias !== false, logarithmicDepthBuffer: true });
    } catch (e) {
      this.renderer = null;
      this.noGL = String(e && e.message || e);
    }
    const r = this.renderer;
    if (r) {
      r.setPixelRatio(Math.min(this.q.pixelRatio, window.devicePixelRatio));
      r.toneMapping = THREE.ACESFilmicToneMapping;
      r.toneMappingExposure = 0.6;
      r.shadowMap.enabled = this.q.shadows > 0;
      r.shadowMap.type = THREE.PCFSoftShadowMap;
    }
    this.maxAniso = r ? r.capabilities.getMaxAnisotropy() : 1;

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(60, 1, 0.3, 140000);   // horizon tiles reach ~100 km
    this.sky = new Sky();
    this.sky.scale.setScalar(70000);
    const u = this.sky.material.uniforms;
    u.turbidity.value = 1.8; u.rayleigh.value = 2.0; u.mieCoefficient.value = 0.003; u.mieDirectionalG.value = 0.8;
    // A clear sky deepens to blue overhead: the model's sky, tone-mapped with the scenery, came out
    // near white (~(205, 216, 220) sRGB) where a photo's is ~(90, 140, 210) overhead and pale only
    // by the horizon. Above the horizon's haze it is darkened and blued, by skyDeep (1 = as it
    // was: an overcast sky stays grey; sunLighting).
    u.skyDeep = { value: new THREE.Vector3(1, 1, 1) };
    this.sky.material.fragmentShader = this.sky.material.fragmentShader
      .replace('void main() {', 'uniform vec3 skyDeep;\nvoid main() {')
      .replace('gl_FragColor = vec4( retColor, 1.0 );', 'gl_FragColor = vec4( retColor * mix( vec3( 1.0 ), skyDeep, smoothstep( 0.02, 0.38, direction.y ) ), 1.0 );');
    this.sun = new THREE.Vector3().setFromSphericalCoords(1, THREE.MathUtils.degToRad(90 - 38), THREE.MathUtils.degToRad(150));
    u.sunPosition.value.copy(this.sun);
    this.scene.add(this.sky);
    // aerial perspective: distant ridges fade into the horizon haze instead of ending at a wall
    this.scene.fog = new THREE.FogExp2(0xb9cbe0, 1 / 26000);     // (colour: sunLighting)
    this.clouds = this.q.clouds ? makeClouds() : null;
    if (this.clouds) this.scene.add(this.clouds);
    CLOUD_U.cloudMap.value = this.clouds ? this.clouds.userData.tex : null;   // (before any material compiles)
    this.precip = makePrecip();
    this.scene.add(this.precip);

    // sun with a shadow box that follows the rider
    const sunL = this.sunLight = new THREE.DirectionalLight(0xfff1dc, 2.8);
    sunL.castShadow = this.q.shadows > 0;
    sunL.shadow.mapSize.set(this.q.shadows || 512, this.q.shadows || 512);
    // the shadows that matter are the riders' and the roadside's: a box ~70 m across, a few
    // centimetres a texel (it was 220 m, ~20 cm: a bike's tubes didn't show), moved in whole
    // texels so the edges don't crawl as the rider moves
    this.shadowSpan = this.q.shadows >= 2048 ? 80 : 64;
    const sc = sunL.shadow.camera;
    sc.left = sc.bottom = -this.shadowSpan / 2; sc.right = sc.top = this.shadowSpan / 2; sc.near = 1; sc.far = 600;
    sunL.shadow.bias = -0.0001; sunL.shadow.normalBias = 0.05;     // (bias: ~6 cm of the 600 m depth)
    this.hemi = new THREE.HemisphereLight(0xcfe3ff, 0x4a4030, 1.2);
    this.buildingU = { bSkyTop: { value: new THREE.Color(0x6e9fdc) }, bSkyHorizon: { value: new THREE.Color(0xbccde0) },
      bSunDir: { value: this.sun.clone() }, bSunColor: { value: new THREE.Color(0xfff1dc) } };   // (sunLighting)
    this.scene.add(sunL, sunL.target, this.hemi);
    this.detail = detailTexture();
    this.dryU = { value: 0 };   // summer-dry grass on the ground (DRY_GLSL), set per route
    this.snowU = { value: 1e6 };   // the snow line, m above the sea (SNOW_GLSL; 1e6: no snow)
    this.treeSnowU = { value: 0 };  // fresh snow on the evergreens (weather.js treeSnow)
    this.leafU = { value: 0 };      // deciduous trees out of leaf (trees.js leafOff), set per route
    this.waterT = { value: 0 };   // seconds, for the water's moving ripples (wrapped: precision)

    // rider detail per preset (rider.js); our own rider may use ~/.simbici/models/rider.glb
    this.riderDetail = this.q.rider || 'high';
    this.rider = makeRider({ detail: this.riderDetail, model: true });
    // the other riders: detail, shadows and animation rate by distance from the camera (lod.js)
    this.lod = lodBands(QUALITY[quality] ? quality : 'medium');
    this.lodFrustum = new THREE.Frustum();
    this.lodNow = { ...this.lod }; this.lodDists = [];      // this frame's bands; last frame's distances
    this.scene.add(this.rider);

    this.near = new Map(); this.far = new Map(); this.horizon = new Map();
    this.tileFails = new Map(); this.retryAt = Infinity;   // failed downloads: "level:x,y" -> {n tries, at: next try}
    this.loading = 0;
    this.holeU = { value: new THREE.Vector4(0, 0, 0, 0) };      // where near tiles cover the far ones
    this.holeFarU = { value: new THREE.Vector4(0, 0, 0, 0) };   // where far tiles cover the horizon ring
    this.cameraMode = 0;
    this.dist = 0; this.speed = 0; this.cadence = 0;
    this.camPos = null; this.camLook = new THREE.Vector3();
    this.preview = true;
    this.extras = new Set();   // more things on the road (pacer.js): each gets frame(dt)
    this.clock = new THREE.Clock();
    this.onProgress = () => {};
    this.resize();
    window.addEventListener('resize', () => this.resize());
    const minMs = maxFps > 0 ? 1000 / maxFps : 0;
    let last = -Infinity;
    if (r) r.setAnimationLoop((t) => {
      if (t - last < minMs - 1) return;
      last = t;
      this.frame();
    });
  }

  resize() {
    const w = this.canvas.clientWidth || window.innerWidth, h = this.canvas.clientHeight || window.innerHeight;
    if (this.renderer) this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  clear() {
    for (const m of [this.near, this.far, this.horizon]) { for (const t of m.values()) this.disposeTile(t); m.clear(); }
    purgeQueue();
    this.tileFails.clear(); this.retryAt = Infinity;
    for (const o of [this.road, this.shoulder, this.startArch, this.finishArch, ...(this.furniture || [])]) if (o) this.dropObject(o);
    this.furniture = [];
    this.dropClimbSigns(); this.signSpec = null;
    this.setSprints([]);
    this.road = this.shoulder = this.startArch = this.finishArch = null;
    for (const m of this.sideMats || []) m.dispose();   // their texture went with the road's
    this.sideMats = null; this.sideRoads = null; this.rsTiles = null; this.roadsideCrossings = null; this.town = null;
  }

  // Take a route's object out of the scene and free its GPU memory: geometries, materials and
  // their textures, InstancedMesh instance buffers. Shared things (the ground detail texture)
  // are kept.
  dropObject(o) {
    this.scene.remove(o);
    const mats = new Set(), geos = new Set();
    o.traverse((x) => {
      if (x.geometry) geos.add(x.geometry);
      for (const m of [].concat(x.material || [])) mats.add(m);
      if (x.isInstancedMesh) x.dispose();
    });
    for (const g of geos) g.dispose();
    for (const m of mats) {
      for (const k of ['map', 'alphaMap', 'normalMap', 'emissiveMap']) if (m[k] && m[k] !== this.detail) m[k].dispose();
      m.dispose();
    }
  }

  // Ghost rider: a translucent second cyclist replaying an earlier ride, half a lane over.
  setGhost(on) {
    if (on && !this.ghost) {
      // translucent at every detail level (rider.js fade), no shadow
      this.ghost = makeRider({ detail: 'low', fade: 0.45, look: kitLook('#8fd8ff', '#2b6f99') });
      this.ghostLod = {};
      this.ghost.renderOrder = 2;
      this.scene.add(this.ghost);
    }
    if (this.ghost) this.ghost.visible = !!on;
    this.ghostOn = !!on;
    this.ghostDist = 0; this.ghostTarget = 0; this.ghostSpeed = 0; this.ghostSeen = null; this.ghostDir = null;
  }

  // OpenStreetMap scenery for the current route arrived: rebuild the road at its real width,
  // add guardrails, bridges and buildings, and re-carve the terrain near the road.
  // Without OpenStreetMap scenery (turned off, or not downloaded) the server still sends the
  // road past the route's ends.
  // The skyline (skyline.py): the tall buildings within 25 km, as plain towers in the haze,
  // past the route's own buildings and the far ring (or 260 m at low quality, which has none).
  setSkyline(towers) {
    if (this.skyline) { this.scene.remove(this.skyline); this.skyline.geometry.dispose(); this.skyline = null; }
    if (!Array.isArray(towers) || !towers.length || !this.geo || !this.origin) return;
    const near = (this.q.farBlocks || 0) > 0 ? 1450 : 260;
    const KINDS = [[0.55, 0.62, 0.7], [0.72, 0.74, 0.76], [0.82, 0.79, 0.72], [0.42, 0.5, 0.58], [0.88, 0.88, 0.86]];
    const pos = [], col = [];
    let n = 0;
    for (const t of towers) {
      if (!Array.isArray(t) || !(t[0] > 0) || !Array.isArray(t[2]) || t[2].length < 3) continue;
      const ring = t[2].filter((p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1])).map(([la, lo]) => this.origin.toLocal(lo, la));
      if (ring.length < 3) continue;
      let cx = 0, cz = 0, a = 0;
      for (const [x, z] of ring) { cx += x / ring.length; cz += z / ring.length; }
      if (!t[4] && this.geo.nearest(cx, cz, near)) continue;   // drawn already, nearer (a bridge's tower, in its colour, isn't)
      for (let i = 0; i < ring.length; i++) { const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % ring.length]; a += x0 * z1 - x1 * z0; }
      if (a > 0) ring.reverse();
      const g = Number.isFinite(t[1]) ? t[1] : this.geo.y[0];
      const y0 = g + (t[3] > 0 ? t[3] : -2), y1 = g + t[0];
      const h = hash2(cx * 0.13, cz * 0.17), k = rgb(t[4], KINDS[Math.floor(h * KINDS.length) % KINDS.length]);
      for (let i = 0; i < ring.length; i++) {
        const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % ring.length];
        const lo = k.map((c) => c * 0.8), hi = k;              // a little darker at the foot
        pos.push(x0, y0, z0, x1, y0, z1, x1, y1, z1, x0, y0, z0, x1, y1, z1, x0, y1, z0);
        col.push(...lo, ...lo, ...hi, ...lo, ...hi, ...hi);
      }
      const tri = THREE.ShapeUtils.triangulateShape(ring.map(([x, z]) => new THREE.Vector2(x, z)), []);
      const roof = k.map((c) => c * 0.7);
      for (const [i0, i1, i2] of tri) for (const i of [i0, i2, i1]) { pos.push(ring[i][0], y1, ring[i][1]); col.push(...roof); }
      n++;
    }
    if (!n) return;
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    geom.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    geom.computeVertexNormals();
    this.skyline = new THREE.Mesh(geom, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide }));
    this.skyline.frustumCulled = false;
    this.scene.add(this.skyline);
    this.skylineCount = n;
  }

  // The long bridges within 25 km (skyline.py, farbridges.js): their decks on piers and a
  // suspension bridge's cables, in the haze like the skyline.
  setFarBridges(bridges, cables) {
    for (const m of this.farBridges || []) { this.scene.remove(m); m.geometry.dispose(); m.material.dispose(); }
    this.farBridges = [];
    if (!this.geo || !this.origin) return;
    const a = farBridgeArrays(bridges, cables, (la, lo) => this.origin.toLocal(lo, la), (x, z) => !!this.geo.nearest(x, z, 14));
    if (!a) return;
    if (a.pos.length) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(a.pos, 3));
      g.setAttribute('color', new THREE.BufferAttribute(a.col, 3));
      g.computeVertexNormals();
      this.farBridges.push(new THREE.Mesh(g, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide })));
    }
    if (a.lines.length) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(a.lines, 3));
      g.setAttribute('color', new THREE.BufferAttribute(a.lineCol, 3));
      this.farBridges.push(new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true })));
    }
    for (const m of this.farBridges) { m.frustumCulled = false; this.scene.add(m); }
    this.farBridgeStats = { decks: a.decks, triangles: a.pos.length / 9, lines: a.lines.length / 6 };
  }

  setScenery(sc) {
    if (!this.geo || !sc) return;
    if (!sc.version) { if (sc.ends) this.setRoadEnds(sc.ends); return; }
    this.scenery = sc;
    if (Array.isArray(sc.ground)) this.groundRoad = this.geo.toGround(sc.ground, sc.bridges, sc.tunnels);
    this.geo.setEnds(sc.ends);
    for (const a of [this.startArch, this.finishArch, ...(this.sprintArches || [])]) if (a && Number.isFinite(a.userData.d)) a.position.y = this.geo.at(a.userData.d).y;
    this.uturns = null;
    this.geo.applyScenery(sc);
    this.sideRoads = Array.isArray(sc.roads) && sc.roads.length ? new SideRoads(sc.roads, this.origin) : null;
    // the railway tracks' points (10 m apart) in 20 m cells: no tree grows on a track
    this.railCells = null;
    for (const r of Array.isArray(sc.railways) ? sc.railways : []) for (const p of r?.p || []) {
      if (!Array.isArray(p)) continue;
      const [x, z] = this.origin.toLocal(p[1], p[0]), k = Math.floor(x / 20) + ',' + Math.floor(z / 20);
      (this.railCells ??= new Map()).has(k) || this.railCells.set(k, []);
      this.railCells.get(k).push(x, z);
    }
    this.setRoadside(sc);
    this.town = townCells(sc, this.origin);
    // cars parked along the town's side streets (cars.js), drawn with the near tile under them
    this.cars = this.q.maxTrees ? parkedCars(this.sideRoads, this.town, (x, z) => {
      const r = this.geo.nearest(x, z, 20);
      return r ? r.dist - r.half : Infinity;
    }).concat(parkedOnRoute(this.geo, this.sideRoads, this.town, Math.random, 20000, this.roadsideCrossings || [])) : [];
    this.traffic = this.q.maxTrees ? new Traffic(Math.random, CAR_COLOURS.length) : null;
    this.passing = this.traffic ? new Passing(Math.random, CAR_COLOURS.length) : null;
    this.trafficLook = null;
    this.makeTunnels(sc.tunnels);
    this.buildingRings = (sc.buildings || []).filter((b) => Array.isArray(b?.p) && b.p.length >= 3 && !b.pt)
      .map((b) => b.p.map(([la, lo]) => this.origin.toLocal(lo, la)));
    this.makePavements();
    this.retown();
    for (const o of [this.road, this.shoulder]) if (o) this.scene.remove(o);
    for (const o of this.furniture || []) this.dropObject(o);
    this.road.geometry.dispose(); this.shoulder.geometry.dispose();
    this.road.geometry = roadGeometry(this.geo);
    this.shoulder.geometry = shoulderGeometry(this.geo);
    this.scene.add(this.shoulder, this.road);
    this.furniture = this.makeFurniture();
    for (const f of this.furniture) this.scene.add(f);
    if (this.signSpec) this.setClimbSigns(this.signSpec);     // the road's real width moves them
    this.recarveNear();
  }

  // Tunnels (OpenStreetMap): a concrete arch over the road through the hill, lamps along its
  // crown, so riding through shows the tunnel, not the sky through the hill's underside.
  makeTunnels(list) {
    if (this.tunnelMesh) { for (const o of this.tunnelMesh) { this.scene.remove(o); o.geometry.dispose(); } this.tunnelMesh = null; }
    if (!Array.isArray(list) || !list.length || !this.geo) return;
    // the section: walls from below the road (the ground beside it may fall away) up to an arch
    const prof = [[1, -6]];
    for (let j = 0; j <= 10; j++) { const th = Math.PI * j / 10; prof.push([Math.cos(th), Math.sin(th) * 1.35]); }
    prof.push([-1, -6]);
    const geo = this.geo, SEG = prof.length - 1, pos = [], col = [], idx = [], lamps = [];
    const v = new THREE.Vector3(), a = new THREE.Vector3(), c = new THREE.Vector3();
    for (const [d0, d1] of list) {
      if (!(d1 > d0)) continue;
      const k0 = pos.length / 3, steps = Math.max(2, Math.ceil((d1 - d0) / 3));
      for (let s = 0; s <= steps; s++) {
        const d = d0 + (d1 - d0) * s / steps;
        geo.atRoad(d, v); geo.atRoad(d + 1, a); geo.atRoad(d - 1, c);
        let tx = a.x - c.x, tz = a.z - c.z; const L = Math.hypot(tx, tz) || 1; tx /= L; tz /= L;
        // a railway tunnel's size at least (5.4 m high), so the chase camera stays inside
        const nx = -tz, nz = tx, r = Math.max(4, geo.halfAt(d) + 1.8);
        for (const [px, py] of prof) {
          const ox = px * r, oy = py < 0 ? py : py * r;
          pos.push(v.x + nx * ox, v.y + 0.1 + oy, v.z + nz * ox);
          const k = 0.45 + 0.4 * Math.max(0, py);          // lighter up by the lamps
          col.push(0.55 * k, 0.53 * k, 0.5 * k);
        }
        if (s % 5 === 0) lamps.push([v.x, v.y + 0.1 + r * 1.35 - 0.05, v.z, Math.atan2(tx, tz)]);
      }
      for (let s = 0; s < steps; s++) for (let j = 0; j < SEG; j++) {
        const p = k0 + s * (SEG + 1) + j, q = p + SEG + 1;
        idx.push(p, q, p + 1, p + 1, q, q + 1);
      }
    }
    if (!pos.length) return;
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    g.setIndex(idx);
    // lit by its lamps, not by the sun nor darkened by the hill's shadow
    const tube = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.DoubleSide }));
    const out = [tube];
    if (lamps.length) {
      const lg = new THREE.BoxGeometry(0.25, 0.08, 1.4);
      const im = new THREE.InstancedMesh(lg, new THREE.MeshBasicMaterial({ color: 0xffd9a0 }), lamps.length);
      const m = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), one = new THREE.Vector3(1, 1, 1), p = new THREE.Vector3();
      lamps.forEach(([x, y, z, yaw], i) => { q.setFromAxisAngle(up, yaw); m.compose(p.set(x, y, z), q, one); im.setMatrixAt(i, m); });
      im.computeBoundingSphere();
      out.push(im);
    }
    for (const o of out) this.scene.add(o);
    this.tunnelMesh = out;
  }

  // Pavements and kerbs along the route where it runs between buildings (pavementWidths).
  makePavements() {
    if (this.pavement) { this.scene.remove(this.pavement); this.pavement.geometry.dispose(); this.pavement = null; }
    if (!this.buildingRings?.length || !this.geo) return;
    const widths = pavementWidths(this.geo, this.buildingRings);
    this.geo.pave = widths;                  // the terrain comes up to their outer edge (fillRoad)
    const g = pavementGeometry(this.geo, widths);
    if (!g) return;
    this.pavementMat ??= pavementMaterial();
    this.pavement = new THREE.Mesh(g, this.pavementMat);
    this.pavement.receiveShadow = true;
    this.scene.add(this.pavement);
    // the people on them (people.js), in the town's stretches
    const geo = this.geo;
    this.people = this.q.maxTrees ? pavementPeople(geo, widths, (i) => !!this.town?.has(geo.x[i], geo.z[i])) : [];
  }

  // A near tile's mask with the town's density in A (townDensity), from the buildings on it.
  // Parks, gardens and pitches (lu's R) are never paved; squares (lu's G) always are.
  withTown(px, b, lu = null) {
    const m = 120, rings = (this.buildingRings || []).filter((r) => r.some(([x, z]) => x > b.x0 - m && x < b.x1 + m && z > b.z0 - m && z < b.z1 + m));
    const d = townDensity(rings, b);
    if (!d && !lu) return px;
    const out = px ? new Uint8ClampedArray(px) : new Uint8ClampedArray(256 * 256 * 4);
    for (let i = 0; i < 256 * 256; i++) {
      const dense = d ? d[i] : 0;
      out[i * 4 + 3] = lu ? Math.max(dense * (1 - lu[i * 4] / 255), lu[i * 4 + 1]) : dense;
    }
    return out;
  }

  // Piers and breakwaters (coast.js) of the base map's tile under a near tile: made once for
  // every near tile on it, gone with the last of them.
  joinCoast(t) {
    const sh = t.z - SURFACE_Z[0], key = `${SURFACE_Z[0]}/${t.x >> sh}/${t.y >> sh}`;
    t.coastKey = key;
    this.coasts ??= new Map();
    let c = this.coasts.get(key);
    if (c) { c.users.add(t); return; }
    c = { users: new Set([t]), meshes: [] };
    this.coasts.set(key, c);
    loadSurface(SURFACE_Z[0], t.x >> sh, t.y >> sh).then((a) => {
      if (this.coasts.get(key) !== c || !a?.f) return;
      const b = this.origin.tileBounds(SURFACE_Z[0], t.x >> sh, t.y >> sh), e = a.extent || 4096;
      const P = (r) => { const o = []; for (let i = 0; i < r.length; i += 2) o.push([b.x0 + r[i] / e * (b.x1 - b.x0), b.z0 + r[i + 1] / e * (b.z1 - b.z0)]); return o; };
      const parts = { pier: [[], []], breakwater: [[], []] };
      for (const f of a.f) {
        const p = parts[f[0]];
        if (!p) continue;
        if (f[2]) for (const l of f[1]) p[1].push(P(l)); else p[0].push(P(f[1][0]));
      }
      if (!parts.pier[0].length && !parts.pier[1].length && !parts.breakwater[0].length && !parts.breakwater[1].length) return;
      this.coastMats ??= {
        deck: new THREE.MeshStandardMaterial({ color: 0x9a8a74, roughness: 0.9 }),
        post: new THREE.MeshStandardMaterial({ color: 0x5b4a3a, roughness: 0.9 }),
        rock: new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 1, flatShading: true }),
        core: new THREE.MeshStandardMaterial({ color: 0x77726b, roughness: 1 }),
      };
      const add = (g, m) => { if (!g) return; const o = new THREE.Mesh(g, m); o.castShadow = o.receiveShadow = true; this.scene.add(o); c.meshes.push(o); };
      const pier = pierGeometry(parts.pier[0], parts.pier[1]);
      add(pier.deck, this.coastMats.deck); add(pier.posts, this.coastMats.post);
      const bw = breakwaterParts(parts.breakwater[0], parts.breakwater[1]);
      add(bw.core, this.coastMats.core);
      if (bw.rocks.length) {
        this.rockG ??= new THREE.IcosahedronGeometry(1, 0);
        const im = new THREE.InstancedMesh(this.rockG, this.coastMats.rock, bw.rocks.length);
        const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(), p = new THREE.Vector3(), col = new THREE.Color();
        const eu = new THREE.Euler();
        bw.rocks.forEach(([x, y, z, size, yaw, shade], i) => {
          q.setFromEuler(eu.set(shade * 0.6, yaw, shade * 0.4));
          m.compose(p.set(x, y, z), q, s.set(size, size * 0.7, size * 0.9));
          im.setMatrixAt(i, m);
          im.setColorAt(i, col.setRGB(0.42 + shade * 0.12, 0.4 + shade * 0.11, 0.37 + shade * 0.1));
        });
        im.castShadow = im.receiveShadow = true;
        im.computeBoundingSphere();
        this.scene.add(im); c.meshes.push(im);
      }
    });
  }
  // Rocks along a rocky shore: where the sea's edge has no beach and no town (the mask's B
  // partly covering a pixel, G and A low), a few boulders per pixel, half sunk at the waterline.
  shoreRocks(t) {
    const px = t.shoreMask, b = t.bounds;
    if (!px || !t.dem || !this.q.maxTrees) return;
    const rocks = [], W = (b.x1 - b.x0) / 256, H = (b.z1 - b.z0) / 256;
    const most = this.q.maxShoreRocks ?? 2500;     // per tile (a long rocky shore fills it)
    for (let j = 1; j < 255 && rocks.length < most; j++) for (let i = 1; i < 255; i++) {
      const q = (j * 256 + i) * 4, sea = px[q + 2];
      if (sea < 24 || sea > 232 || px[q + 1] > 30) continue;
      let sand = false;
      for (const d of [-4, 4, -1024, 1024]) if (px[q + d + 1] > 60) sand = true;
      if (sand || (t.sea && t.sea[q + 3] > TOWN_MIN - 30)) continue;
      for (let r = 0; r < 3; r++) {
        const h1 = hash2(i * 3 + r, j), h2 = hash2(j * 7 + r, i * 5), h3 = hash2(i + 99 * r, j + 17);
        if (h1 < 0.3) continue;
        const u = (i + h2) / 256, v = (j + h3) / 256, s = seaAt(px, u, v);
        const size = 0.4 + 1.3 * h1 * h1;
        const y = Math.max(0, sampleDem(t.dem, u, v) * (1 - s)) - size * 0.35;
        rocks.push([b.x0 + u * (b.x1 - b.x0), y, b.z0 + v * (b.z1 - b.z0), size, h2 * 6.283, h3]);
      }
    }
    if (!rocks.length) return;
    this.rockG ??= new THREE.IcosahedronGeometry(1, 0);
    this.shoreMat ??= new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 1, flatShading: true });
    const im = new THREE.InstancedMesh(this.rockG, this.shoreMat, rocks.length);
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), sc = new THREE.Vector3(), p = new THREE.Vector3(), col = new THREE.Color(), eu = new THREE.Euler();
    rocks.forEach(([x, y, z, size, yaw, shade], i) => {
      q.setFromEuler(eu.set(shade * 0.7, yaw, shade * 0.5));
      m.compose(p.set(x, y, z), q, sc.set(size * (0.9 + shade * 0.4), size * 0.65, size));
      im.setMatrixAt(i, m);
      im.setColorAt(i, col.setRGB(0.3 + shade * 0.12, 0.28 + shade * 0.11, 0.25 + shade * 0.1));
    });
    im.castShadow = im.receiveShadow = true;
    im.computeBoundingSphere();
    this.scene.add(im);
    t.shoreRocks = im;
  }

  // The towns beyond the route's own buildings, 260 m to 1.5 km from the road: every building
  // of the tile as a plain block (the footprint, its height or floors, else a guess from its
  // size), its roof the aerial picture's colour there, its walls the region's. One mesh a tile.
  farBuildings(t) {
    const cap = this.q.farBlocks || 0;
    if (!cap || !this.geo) return;
    const geo = this.geo;
    loadFarBuildings(t.x, t.y).then((a) => {
      if (!a || t.dead || !t.mesh || this.geo !== geo) return;
      a.b ??= [];
      const b = t.bounds, e = a.extent || 4096, sx = (b.x1 - b.x0) / e, sz = (b.z1 - b.z0) / e;
      const ground = t.mesh.geometry.attributes.position.array;
      const W = t.img.width, pic = t.img.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, W, W).data;
      const walls = FAR_WALLS[regionOf(this.originLat, this.originLon)] || FAR_WALLS.other;
      // distance to the road on a 50 m grid over the tile (from the route's points every ~20 m
      // within reach), so each block needn't search 1.5 km of road
      const C = 50, NX = Math.ceil((b.x1 - b.x0) / C), NZ = Math.ceil((b.z1 - b.z0) / C), R = 1550;
      const samp = [];
      for (let i = 0, last = -1e9; i < geo.n; i++) {
        if (geo.d[i] - last < 20 && i !== geo.n - 1) continue;
        last = geo.d[i];
        const x = geo.x[i], z = geo.z[i];
        if (x > b.x0 - R && x < b.x1 + R && z > b.z0 - R && z < b.z1 + R) samp.push(x, z);
      }
      if (!samp.length) return;
      const dist = new Float32Array(NX * NZ);
      for (let j = 0; j < NZ; j++) for (let i = 0; i < NX; i++) {
        const x = b.x0 + (i + 0.5) * C, z = b.z0 + (j + 0.5) * C;
        let m = Infinity;
        for (let s = 0; s < samp.length; s += 2) { const dx = samp[s] - x, dz = samp[s + 1] - z, d = dx * dx + dz * dz; if (d < m) m = d; }
        dist[j * NX + i] = Math.sqrt(m);
      }
      const pos = [], col = [];
      let n = 0;
      for (const [hdm, fl, flat] of a.b) {
        if (n >= cap) break;
        const ring = [];
        let cx = 0, cz = 0;
        for (let i = 0; i < flat.length; i += 2) { const p = [b.x0 + flat[i] * sx, b.z0 + flat[i + 1] * sz]; ring.push(p); cx += p[0]; cz += p[1]; }
        cx /= ring.length; cz /= ring.length;
        if (cx < b.x0 || cx >= b.x1 || cz < b.z0 || cz >= b.z1) continue;
        const dc = dist[Math.min(NZ - 1, Math.floor((cz - b.z0) / C)) * NX + Math.min(NX - 1, Math.floor((cx - b.x0) / C))];
        if (dc > 1500 + 40) continue;                    // too far to matter
        if (dc < 330) {                                  // near the route's own buildings: exactly
          const near = geo.nearest(cx, cz, 262);
          if (near && near.dist < 260) continue;
        }
        let area = 0;
        for (let i = 0; i < ring.length; i++) { const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % ring.length]; area += x0 * z1 - x1 * z0; }
        if (area > 0) ring.reverse();                    // one winding for every block
        area = Math.abs(area) / 2;
        const r = hash2(cx * 0.37, cz * 0.53);
        const h = hdm ? hdm / 10 : fl ? fl * 3 + 0.6 : (area < 120 ? 4.8 : area < 400 ? 6.5 : 9) * (0.85 + 0.3 * r);
        const y0 = surfaceY(ground, b, t.segs, cx, cz) - 1.5, y1 = y0 + 1.5 + h;
        const wc = walls[Math.floor(r * walls.length) % walls.length], k = 0.92 + 0.16 * hash2(cz, cx);
        const u = Math.min(W - 1, Math.max(0, Math.floor((cx - b.x0) / (b.x1 - b.x0) * W)));
        const v = Math.min(W - 1, Math.max(0, Math.floor((cz - b.z0) / (b.z1 - b.z0) * W)));
        const q = (v * W + u) * 4, srgb = (c) => Math.pow(c / 255, 2.2) * 1.15;
        const roof = [srgb(pic[q]), srgb(pic[q + 1]), srgb(pic[q + 2])];
        for (let i = 0; i < ring.length; i++) {
          const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % ring.length];
          pos.push(x0, y0, z0, x1, y0, z1, x1, y1, z1, x0, y0, z0, x1, y1, z1, x0, y1, z0);
          for (let j = 0; j < 6; j++) col.push(wc[0] * k, wc[1] * k, wc[2] * k);
        }
        const tri = THREE.ShapeUtils.triangulateShape(ring.map(([x, z]) => new THREE.Vector2(x, z)), []);
        for (const [i0, i1, i2] of tri) {
          for (const i of [i0, i2, i1]) { pos.push(ring[i][0], y1, ring[i][1]); col.push(...roof); }
        }
        n++;
      }
      this.farRoads(t, a, dist, NX, NZ, C);
      if (!n) return;
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
      g.computeVertexNormals();
      this.farBldMat ??= new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide });
      const m = new THREE.Mesh(g, this.farBldMat);
      m.receiveShadow = true;
      this.scene.add(m);
      t.farBld = m;
      this.farBlockCount = (this.farBlockCount || 0) + n;
    });
  }

  // The streets beyond the side roads (osm.py: 150 m), on to 1.5 km: Overture's roads of the
  // tile, drawn as the side roads are, leaving out the bits near the ridden road or on a side
  // road already drawn.
  farRoads(t, a, dist, NX, NZ, C) {
    if (!Array.isArray(a.r) || !a.r.length || !this.road) return;
    this.sideMats ??= sideRoadMaterials(this.road.material.map);
    const b = t.bounds, e = a.extent || 4096, sx = (b.x1 - b.x0) / e, sz = (b.z1 - b.z0) / e;
    const roads = [];
    const keep = (x, z) => {
      const dc = dist[Math.max(0, Math.min(NZ - 1, Math.floor((z - b.z0) / C))) * NX + Math.max(0, Math.min(NX - 1, Math.floor((x - b.x0) / C)))];
      if (dc > 1540) return false;
      if (dc < 230) {
        const near = this.geo.nearest(x, z, 122);
        if (near && near.dist < 120) return false;
      }
      return !this.sideRoads || this.sideRoads.edgeDist(x, z, 3) === Infinity;
    };
    for (const [kind, width, flat] of a.r) {
      const look = SIDE_LOOKS.indexOf(kind);
      if (look < 0 || !Array.isArray(flat)) continue;
      let px = [], pz = [];
      const flush = () => {
        if (px.length >= 2) {
          const x = Float64Array.from(px), z = Float64Array.from(pz);
          roads.push({ look, half: Math.max(1.1, Math.min(7, width / 2)), n: x.length, x, z,
            box: [Math.min(...px), Math.min(...pz), Math.max(...px), Math.max(...pz)] });
        }
        px = []; pz = [];
      };
      for (let i = 0; i + 3 < flat.length; i += 2) {
        const ax = b.x0 + flat[i] * sx, az = b.z0 + flat[i + 1] * sz, bx = b.x0 + flat[i + 2] * sx, bz = b.z0 + flat[i + 3] * sz;
        const m = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / 10));
        for (let q = 0; q < m; q++) {
          const f0 = q / m, f1 = (q + 1) / m;
          if (!keep(ax + (bx - ax) * (f0 + f1) / 2, az + (bz - az) * (f0 + f1) / 2)) { flush(); continue; }
          if (!px.length) { px.push(ax + (bx - ax) * f0); pz.push(az + (bz - az) * f0); }
          px.push(ax + (bx - ax) * f1); pz.push(az + (bz - az) * f1);
        }
      }
      flush();
    }
    if (!roads.length) return;
    const ground = t.mesh.geometry.attributes.position.array;
    const grid = { x0: b.x0, z0: b.z0, cw: (b.x1 - b.x0) / t.segs, ch: (b.z1 - b.z0) / t.segs };
    t.farRoads = [];
    for (let look = 0; look < SIDE_LOOKS.length; look++) {
      const arr = sideRoadArrays({ roads }, look, b, (x, z) => this.groundAt(x, z, t), this.geo, 8, grid);
      if (!arr) continue;
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(arr.pos, 3));
      g.setAttribute('uv', new THREE.BufferAttribute(arr.uv, 2));
      g.setAttribute('road', new THREE.BufferAttribute(arr.road, 4));
      g.setIndex(arr.idx);
      g.computeVertexNormals();
      const m = new THREE.Mesh(g, this.sideMats[look]);
      m.receiveShadow = true;
      this.scene.add(m); t.farRoads.push(m);
    }
    this.farRoadCount = (this.farRoadCount || 0) + roads.length;
  }

  leaveCoast(t) {
    const c = this.coasts?.get(t.coastKey);
    t.coastKey = null;
    if (!c) return;
    c.users.delete(t);
    if (c.users.size) return;
    for (const o of c.meshes) { this.scene.remove(o); if (o.isInstancedMesh) o.dispose(); else o.geometry.dispose(); }
    this.coasts.delete([...this.coasts.entries()].find(([, v]) => v === c)?.[0]);
  }

  // The buildings came: the near tiles already drawn get their town (paving, no guessed trees).
  retown() {
    for (const t of this.near.values()) {
      if (t.dead || !t.mesh || !t.bounds) continue;
      const base = t.sea ? Uint8ClampedArray.from(t.sea) : null;
      if (base) for (let i = 3; i < base.length; i += 4) base[i] = 0;
      t.sea = this.withTown(base, t.bounds, t.landUse);
      const old = t.seaTex;
      t.seaTex = t.sea ? surfaceTexture(t.sea) : null;
      const u = t.mesh.material.userData.seaU;
      if (u) u.value = t.seaTex || surfaceTexture(null);
      if (old) old.dispose();
      if (t.trees) { this.dropTrees(t); this.maybeTrees(t); }
    }
  }

  // The road drawn on past the route's ends (RouteGeo.setEnds), without other scenery.
  setRoadEnds(ends) {
    this.geo.setEnds(ends);
    this.uturns = null;
    for (const o of [this.road, this.shoulder]) {
      o.geometry.dispose();
      o.geometry = o === this.road ? roadGeometry(this.geo) : shoulderGeometry(this.geo);
    }
    this.recarveNear();
  }

  // Re-carve the loaded near tiles for the new road widths in place, a tile at a time. Throwing
  // them away instead would uncover the coarse rings until they had all downloaded again.
  async recarveNear() {
    const geo = this.geo, todo = [...this.near.values()];
    for (const t of todo) {
      await new Promise(r => setTimeout(r, 0));
      if (this.geo !== geo || t.dead || !t.mesh) continue;
      const old = t.mesh.geometry;
      t.mesh.geometry = terrainGeometry(t.bounds, t.dem, t.segs, geo, 40, true, t.sea, t.cliffs);
      old.dispose();
      this.tileDetail(t, !!t.coarse);
      this.makeTileRoads(t);
      this.makeTileRoadside(t);
      if (t.trees && this.townTrees() && !t.treesInTown) { this.dropTrees(t); this.maybeTrees(t); }   // the town is known now
      this.restandTrees(t);
      this.clearSideRoadTrees(t);
    }
  }

  // Group ride: the other riders on this road, as the server last saw them.
  setGroup(list) {
    if (!this.others) this.others = new Map();
    const now = performance.now() / 1000, seen = new Set();
    for (const r of list || []) {
      let o = this.others.get(r.id);
      // too far away to see: drawn from 2 km, dropped past 2.2 km (no rebuild at every message
      // from a rider riding at the edge)
      if (Math.abs(r.gap_m) > (o ? GROUP_DROP_M : GROUP_ADD_M)) continue;
      seen.add(r.id);
      if (!o) {
        if (this.others.size >= 24) continue;
        const [k1, k2] = groupKit(r.id);
        const obj = makeRider({ detail: 'low', look: kitLook(k1, k2) });   // detail: driveRider
        obj.add(nameTag(r.name, k1));
        this.scene.add(obj);
        o = { obj, dist: r.distance, target: r.distance, speed: 0, name: r.name, lod: {},
              lane: (0.45 + 0.55 * (hashId(r.id) % 3)), dirKey: 'odir_' + r.id };
        this.others.set(r.id, o);
      }
      // their own look, as they set it up (validated by the server)
      const lk = r.look ? JSON.stringify(r.look) : '';
      if (lk && lk !== o.look) { o.look = lk; o.obj.userData.setLook(r.look); }
      o.speed = r.state === 'riding' ? r.speed_kmh / 3.6 : 0;
      // other riders' cadence isn't shared: pedal unless they are putting out no power
      o.cadence = o.speed > 0.5 && r.power > 15 ? 86 : 0;
      o.wkg = r.wkg || 0;
      if (Math.abs(r.distance - o.dist) > 80) o.dist = r.distance;
      o.target = r.distance;
      o.heard = now;
    }
    for (const [id, o] of this.others) {
      if (seen.has(id)) continue;
      this.dropRider(o.obj);
      delete this[o.dirKey];
      this.others.delete(id);
    }
  }

  // Competition (docs/racing.md RaceView): every competitor on the road near the camera's
  // subject. The nearest lod.full get a rider model (a pool, re-kitted when reused; its detail
  // by distance, driveRider),
  // the rest up to RACE_MAX share one instanced low-poly figure (one draw call); name tags with
  // the category colour on the nearest RACE_TAGS, the followed rider and me. `follow` is who
  // the camera follows (null or me: my own rider). Called with each view (2-4 times a second).
  setRace(view, { follow = null, me = null } = {}) {
    if (!view) {
      if (!this.racers) return;
      for (const o of this.racers.values()) this.dropRacer(o);
      this.racers.clear();
      this.raceInst.count = 0;
      if (this.meTag) { this.rider.remove(this.meTag); this.meTag.material.map.dispose(); this.meTag.material.dispose(); this.meTag = null; }
      this.raceOn = false; this.follow = null; this.spectating = false; this.viewDist = null;
      this.rider.visible = true;
      return;
    }
    if (!this.racers) {
      this.racers = new Map(); this.racePool = [];
      this.raceInst = new THREE.InstancedMesh(figureGeometry(), new THREE.MeshLambertMaterial({ vertexColors: true }), RACE_MAX);
      this.raceInst.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      this.raceInst.frustumCulled = false;     // instances are spread along kilometres of road
      this.raceInst.count = 0;
      this.scene.add(this.raceInst);
      this.raceDummy = new THREE.Object3D();
    }
    this.raceOn = true;
    this.spectating = view.role === 'spectator';
    this.rider.visible = !this.spectating;
    if (this.spectating) me = null;
    this.follow = follow && follow !== me ? follow : null;
    const rows = view.riders || [];
    const fr = this.follow ? rows.find(r => r.id === this.follow) : null;
    // the camera's subject: the followed rider, else me (riding) or the server's subject
    const subj = fr ? fr.distance : this.spectating ? view.subject_distance || 0 : this.targetDist ?? this.dist;
    if (this.spectating) {     // no session of our own: the (hidden) own rider rides with the subject
      if (Math.abs(subj - this.dist) > 60) this.dist = subj;
      this.targetDist = subj;
      this.speed = fr && fr.state === 'racing' ? fr.speed_kmh / 3.6 : 0;
      this.preview = false;
    }
    const seen = new Set();
    const lap = this.geo && this.geo.loop ? this.geo.length : 0;    // loop races: lapped riders are beside you
    let waiting = 0;
    const nWaiting = rows.filter(r => r.state === 'waiting' && r.id !== me).length;
    for (const r of rows) {
      if (r.id === me || !(r.state === 'racing' || r.state === 'finished' || r.state === 'waiting')) continue;
      let d = r.distance || 0, lane;
      if (r.state === 'waiting') {          // lined up six abreast: behind the line on a loop, else from it
        const k = waiting++, row = Math.floor(k / 6);
        d = this.geo && this.geo.loop ? -row * 2.2 : (Math.floor((nWaiting - 1) / 6) - row) * 2.2; lane = -2.5 + (k % 6);
      } else lane = this.lane - Math.sign(this.lane) * (0.3 + 0.5 * (hashId(r.id) % 6));
      if (Math.abs(roadGap(d, subj, lap)) > RACE_VIEW_M && r.id !== this.follow) continue;
      seen.add(r.id);
      let o = this.racers.get(r.id);
      if (!o) {
        o = { id: r.id, dist: d, target: d, model: null, tag: null, inst: false, placed: false, pos: new THREE.Vector3(), lod: {} };
        this.racers.set(r.id, o);
      }
      const kit = Array.isArray(r.kit) && r.kit.length === 2 ? r.kit.map(c => safeColor(c, null)) : [];
      o.kit = kit[0] && kit[1] ? kit : groupKit(r.id);
      // a whole look if the race server sends one (rider.js validates it), else the kit
      o.look = r.look && typeof r.look === 'object' ? r.look : null;
      o.lookKey = o.look ? JSON.stringify(o.look) : o.kit.join();
      o.name = r.name || ''; o.color = safeColor(r.color, o.kit[0]); o.lane = lane;
      o.speed = r.state === 'racing' ? (r.speed_kmh || 0) / 3.6 : 0;
      o.cadence = o.speed > 0.5 && r.power > 15 ? 86 : 0;
      o.wkg = r.wkg || 0;
      if (Math.abs(d - o.dist) > 80) o.dist = d;
      o.target = d;
    }
    for (const [id, o] of this.racers) if (!seen.has(id)) { this.dropRacer(o); this.racers.delete(id); }

    // detail goes to riders near the chase camera (~6 m behind the subject); riders behind
    // the camera count three times as far (mostly out of view)
    const score = (o) => { const g = roadGap(o.target, subj - 6, lap); return g < 0 ? -3 * g : g; };
    const plan = lodPlan([...this.racers.values()].map(o => ({ id: o.id, gap: score(o) })), {
      follow: this.follow, full: this.lod.full, max: RACE_MAX, tags: RACE_TAGS,
      hasModel: [...this.racers.values()].filter(o => o.model).map(o => o.id) });
    const inst = new Set(plan.instanced);
    for (const o of this.racers.values()) {
      if (o.model && !plan.full.has(o.id)) { o.model.visible = false; this.racePool.push(o.model); o.model = null; }
      if (o.tag && !plan.tags.has(o.id)) this.dropTag(o);
    }
    for (const o of this.racers.values()) {
      if (plan.full.has(o.id) && !o.model) {
        o.model = this.racePool.pop() || makeRider({ detail: 'low' });
        if (!o.model.parent) this.scene.add(o.model);
        o.model.visible = true; o.dir = null;
      }
      // a pooled model may have been someone else's: their whole look goes, not only the kit
      if (o.model && o.model.userData.lookKey !== o.lookKey) {
        o.model.userData.setLook(o.look || kitLook(o.kit[0], o.kit[1]));
        o.model.userData.lookKey = o.lookKey;
      }
      o.inst = inst.has(o.id);
      o.col = (o.col || new THREE.Color()).set(o.kit[0]);
      if (plan.tags.has(o.id) && !o.tag) { o.tag = nameTag(o.name, o.color); this.scene.add(o.tag); }
    }
    // my own name tag, shown while the camera follows someone else
    const mine = me && rows.find(r => r.id === me);
    if (mine && !this.meTag) { this.meTag = nameTag(mine.name || 'You', safeColor(mine.color, '#ff6a13')); this.rider.add(this.meTag); }
    if (this.meTag) this.meTag.visible = !!this.follow;
  }
  // a group rider or pacer gone for good: off the scene with its materials, textures and tags
  dropRider(obj) {
    this.scene.remove(obj);
    obj.traverse(c => { if (c.isSprite) { c.material.map?.dispose(); c.material.dispose(); } });
    obj.userData.dispose();
  }
  dropTag(o) { this.scene.remove(o.tag); o.tag.material.map.dispose(); o.tag.material.dispose(); o.tag = null; }
  dropRacer(o) {
    if (o.model) { o.model.visible = false; this.racePool.push(o.model); o.model = null; }
    if (o.tag) this.dropTag(o);
  }

  // Light that goes with the sun's height (sunDirection: 14–65° up): a low sun is warmer and
  // weaker, its sky light bluer, and the haze takes the colour of the horizon under it.
  sunLighting() {
    const el = THREE.MathUtils.radToDeg(Math.asin(Math.max(-1, Math.min(1, this.sun.y))));
    const t = THREE.MathUtils.smoothstep(el, 10, 32);
    this.sunLight.color.set(0xffdcb0).lerp(new THREE.Color(0xfff1dc), t);
    this.sunLight.intensity = 2.45 + 0.35 * t;
    this.hemi.color.set(0xb8d2f5).lerp(new THREE.Color(0xcfe3ff), t);
    this.hemi.intensity = 1.05 + 0.15 * t;
    this.scene.fog.color.set(0xc9cbcf).lerp(new THREE.Color(0xbccde0), t);
    // evening (sun.js golden): an orange sun, a dimmer bluish sky light, a warm haze
    const g = golden(el);
    this.sunLight.color.lerp(new THREE.Color(0xff9e5e), 0.75 * g);
    this.sunLight.intensity *= 1 - 0.1 * g;
    this.hemi.color.lerp(new THREE.Color(0xb4bfe0), 0.5 * g);
    this.hemi.intensity *= 1 - 0.15 * g;
    this.scene.fog.color.lerp(new THREE.Color(0xe2bc96), 0.55 * g);
    // the weather there now (setWeather): a weaker sun under cloud, more light from a greyer
    // sky, the haze as far as one sees
    const w = weatherLook(this.weather);
    const grey = new THREE.Color(0xb9bdc2);
    this.sunLight.intensity *= w.sun;
    this.hemi.intensity *= w.sky;
    this.hemi.color.lerp(new THREE.Color(0xd4d8dc), w.grey);
    this.scene.fog.color.lerp(grey, w.grey);
    // HAZE_H: as dense as the weather says at the start's height
    this.scene.fog.density = w.fog * Math.exp((this.geo ? this.geo.y[0] : 0) / (2 * HAZE_H));
    this.snowU.value = w.snowLine === Infinity ? 1e6 : w.snowLine === -Infinity ? -1e4 : w.snowLine;
    this.treeSnowU.value = w.treeSnow;
    ROAD_WET.wet.value = w.wet;
    // the clouds' shadows: sharp in sunshine, none under a closed grey sky (no sun to block)
    this.cloudShadowK = 0.7 * (1 - w.overcast);
    this.precip?.userData.set(w.rainFall, w.snowFall);
    ROAD_WET.sky.value.copy(this.scene.fog.color);
    const su = this.sky.material.uniforms;
    su.turbidity.value = w.turbidity; su.mieCoefficient.value = 0.003 + 0.02 * w.overcast;
    su.skyDeep.value.set(0.3, 0.44, 0.76).lerp(_one3.set(1, 1, 1), w.overcast);
    if (this.clouds) {
      this.clouds.userData.cover(w.cut, w.cloudShade);
      this.clouds.material.opacity = 0.92 + 0.08 * w.overcast;
    }
    // what the windows reflect (buildingMaterial): the haze at the horizon, bluer overhead
    const u = this.buildingU;
    u.bSkyHorizon.value.copy(this.scene.fog.color);
    u.bSkyTop.value.set(0x9cbde6).lerp(new THREE.Color(0x6e9fdc), t);
    u.bSunDir.value.copy(this.sun);
    u.bSunColor.value.copy(this.sunLight.color);
  }

  // The shadow box: centred a little ahead of the rider (what the camera looks at), its
  // centre snapped to whole shadow-map texels in the light's frame so shadows hold still.
  placeSunLight(rp, dir) {
    const span = this.shadowSpan, L = this.sunLight;
    const c = this._shadowAt || (this._shadowAt = new THREE.Vector3());
    c.copy(rp);
    if (dir) c.addScaledVector(dir, span * 0.2);
    if (L.castShadow) {
      const texel = span / L.shadow.mapSize.x;
      const m = this._shadowBasis || (this._shadowBasis = new THREE.Matrix4());
      m.lookAt(this.sun, ORIGIN, UP);              // columns: the light's right, up, towards the sun
      const e = m.elements;
      const x = c.x * e[0] + c.y * e[1] + c.z * e[2], y = c.x * e[4] + c.y * e[5] + c.z * e[6], z = c.x * e[8] + c.y * e[9] + c.z * e[10];
      const sx = Math.round(x / texel) * texel, sy = Math.round(y / texel) * texel;
      c.set(sx * e[0] + sy * e[4] + z * e[8], sx * e[1] + sy * e[5] + z * e[9], sx * e[2] + sy * e[6] + z * e[10]);
    }
    L.target.position.copy(c);
    L.position.copy(c).addScaledVector(this.sun, 500);
  }

  // Out and back: past `turn` metres the rider comes back down the same road.
  // finishAtTop: hill repeats that end at the top (the FINISH arch stays there)
  // finishAt: the ride's length (no U-turn drawn there; null: until the rider stops)
  // manual: turned around where the rider was (the handlebar's ↓ twice): the whole U-turn after it
  setTurnaround(turn, finishAtTop = false, finishAt = turn != null ? 2 * turn : null, manual = false) {
    if (this.geo) this.geo.turn = turn ?? null;
    this.turnFinish = finishAt ?? Infinity;
    this.turnManual = !!manual;
    this.uturns = null;
    // the ride now ends back at the start: no FINISH arch at the top
    if (this.finishArch) this.finishArch.visible = turn == null || finishAtTop;
    this.lastDir = null; this.ghostDir = null;
  }

  // The weather at the route's place now (weather.py), or null: the fair-weather sky.
  setWeather(w) {
    this.weather = w && Number.isFinite(w.cloud) ? w : null;
    // the trees lean and the clouds drift with the place's wind (from where it blows: toward +180°)
    const ws = this.weather && Number.isFinite(w.wind) ? w.wind : 0.6;
    const to = THREE.MathUtils.degToRad(((this.weather && Number.isFinite(w.wind_from) ? w.wind_from : 270) + 180) % 360);
    SWAY_U.swayWind.value.set(Math.sin(to), 0, -Math.cos(to)).multiplyScalar(Math.max(0.6, ws));
    if (this.clouds) this.clouds.userData.wind.set(Math.sin(to), -Math.cos(to)).multiplyScalar(Math.max(2, ws * 1.8));
    this.sunLighting();
  }

  setRoute(route) {
    this.clear();
    this.weather = null;
    this.setGroup([]);
    this.setRace(null);
    this.routeId = route.id;
    const [lat0, lon0] = route.points[0];
    this.origin = new Origin(lon0, lat0);
    this.originLat = lat0; this.originLon = lon0;
    ROAD_PAINT.yellow.value = regionOf(lat0, lon0) === 'na' ? 1 : 0;     // the centre line's style there
    this.placeSun();
    this.scenery = null; this.sideRoads = null; this.cars = null; this.traffic = null; this.passing = null; this.trafficLook = null; this.people = null;
    this.cyclistFlow = this.q.maxTrees ? new Traffic(Math.random, GROUP_KITS.length) : null;
    this.hideCyclists();
    if (this.trafficMesh) this.trafficMesh.visible = false;
    this.rsTiles = null; this.roadsideCrossings = null; this.town = null;
    this.buildingRings = null;
    this.makeTunnels(null);
    this.setSkyline(null);
    if (this.pavement) { this.scene.remove(this.pavement); this.pavement.geometry.dispose(); this.pavement = null; }
    // the road follows the elevation used for riding; terrain is carved to match
    this.geo = new RouteGeo(route, this.origin);
    this.lastDir = null; this.flocks = null;
    this.road = new THREE.Mesh(roadGeometry(this.geo), roadMaterial(roadTexture()));
    this.shoulder = new THREE.Mesh(shoulderGeometry(this.geo), shoulderMaterial(this.detail, this.snowU));
    this.road.receiveShadow = this.shoulder.receiveShadow = true;
    this.scene.add(this.shoulder, this.road);
    this.furniture = this.makeFurniture();
    for (const f of this.furniture) this.scene.add(f);
    this.startArch = this.placeArch('START', 0x1f8f4e, 15);
    if (!this.geo.loop) this.finishArch = this.placeArch('FINISH', 0xd7263d, this.geo.length);
    this.dist = 0; this.camPos = null;
    this.lane = keepsLeft(lat0, lon0) ? 1.3 : -1.3;
    this.steer = 0; this.steerNow = 0;   // steering: metres toward the middle of the road (steerBy)
    // vegetation style: eucalypts in Australia, conifers elsewhere (mountain forests)
    this.treeKind = (lat0 > -45 && lat0 < -10 && lon0 > 112 && lon0 < 155) ? 'eucalypt' : 'conifer';
    this.treeRegion = treeRegion(lat0, lon0);   // the forest's kinds of tree, mixed by altitude (trees.js)
    // how summer-dry the grass is today (a fixed day for screenshots: localStorage simbici.date)
    let day = new Date();
    try {
      const s = globalThis.localStorage?.getItem('simbici.date');
      const d = s && new Date(/^\d{4}-\d{2}-\d{2}$/.test(s) ? s + 'T12:00' : s);   // a bare date: local noon
      if (d && !isNaN(d)) day = d;
    } catch { /* storage blocked */ }
    this.dryU.value = groundDryness(this.treeRegion, lat0, day, lon0);
    this.leafU.value = leafOff(lat0, day);
    this.updateTiles(true);
  }

  // White guide posts with red/white reflectors every ~45 m, and above
  // the snow line the tall black-and-yellow snow poles of the Alpine roads.
  makeFurniture() {
    const geo = this.geo, posts = [], poles = [];
    const tmp = new THREE.Vector3(), q = new THREE.Vector3();
    const sc = this.scenery || {};
    const railed = (d, sgn) => (sc.rails || []).some(r => r[2] === sgn && d >= r[0] - 5 && d <= r[1] + 5);
    const town = this.town ?? townCells(sc, this.origin);     // no countryside marker posts in a town
    for (let d = 20; d < geo.length - 5; d += 45) {
      const p = geo.at(d), a = geo.at(d + 3, q).clone(); geo.at(d - 3, tmp);
      const dir = a.sub(tmp).setY(0).normalize();
      const side = new THREE.Vector3(dir.z, 0, -dir.x);      // left of the direction of travel
      const half = geo.halfAt(d), i = geo.index(d);
      if (geo.bridge[i]) continue;
      if (town.size && town.has(p.x, p.z)) continue;
      for (const sgn of [-1, 1]) if (!railed(d, sgn)) posts.push([p.clone().addScaledVector(side, sgn * (half + 1.9)), Math.atan2(dir.x, dir.z)]);
      if (p.y > 1250) poles.push([p.clone().addScaledVector(side, (Math.floor(d / 45) % 2 ? 1 : -1) * (half + 2.6)), 0]);
    }
    // chevrons round the outside of the sharp bends (bends.js), facing the rider coming up to them
    const region = regionOf(this.originLat, this.originLon), wide = region === 'med';
    const chev = { true: [], false: [] };
    {
      const dirAt = (d) => {
        const a = geo.at(Math.min(geo.length, d + 2), q).clone(), b = geo.at(Math.max(0, d - 2), tmp);
        const dx = a.x - b.x, dz = a.z - b.z, L = Math.hypot(dx, dz) || 1;
        return [dx / L, dz / L];
      };
      for (const c of bendSigns(dirAt, geo.length, wide ? { gap: 30 } : {})) {
        const p = geo.at(c.d).clone(), i = geo.index(c.d);
        if (geo.bridge[i] || (town.size && town.has(p.x, p.z))) continue;
        const [dx, dz] = dirAt(c.d), off = geo.halfAt(c.d) + (railed(c.d, c.side) ? 2.3 : 1.8);
        p.x += dz * c.side * off; p.z += -dx * c.side * off;
        chev[c.left].push([p, Math.atan2(dx, dz)]);
      }
    }
    const out = [];
    const mk = (list, geom, mats) => {
      if (!list.length) return;
      const im = new THREE.InstancedMesh(geom, mats, list.length);
      const m = new THREE.Matrix4(), qq = new THREE.Quaternion(), one = new THREE.Vector3(1, 1, 1);
      list.forEach(([pos, yaw], i) => { qq.setFromAxisAngle(new THREE.Vector3(0, 1, 0), yaw); m.compose(pos, qq, one); im.setMatrixAt(i, m); });
      im.castShadow = true;
      out.push(im);
    };
    const postG = new THREE.BoxGeometry(0.12, 1.1, 0.12); postG.translate(0, 0.45, 0);
    mk(posts, postG, new THREE.MeshLambertMaterial({ color: 0xf2f2f2 }));
    const refl = new THREE.BoxGeometry(0.13, 0.16, 0.13); refl.translate(0, 0.85, 0);
    mk(posts, refl, new THREE.MeshBasicMaterial({ color: 0xd0202a }));
    const poleG = new THREE.CylinderGeometry(0.05, 0.06, 3.6, 6); poleG.translate(0, 1.8, 0);
    mk(poles, poleG, new THREE.MeshLambertMaterial({ color: 0x1a1a1a }));
    const tipG = new THREE.CylinderGeometry(0.055, 0.055, 0.5, 6); tipG.translate(0, 3.35, 0);
    mk(poles, tipG, new THREE.MeshLambertMaterial({ color: 0xf5c400 }));
    if (chev.true.length || chev.false.length) {
      const [w, h] = wide ? [1.6, 0.42] : [0.6, 0.75], y0 = wide ? 1.0 : 0.95;
      const plate = new THREE.BoxGeometry(w, h, 0.03); plate.translate(0, y0 + h / 2, 0);
      const grey = new THREE.MeshLambertMaterial({ color: 0x8a8e93 });
      for (const left of [true, false]) {
        const tex = new THREE.CanvasTexture(chevronCanvas(wide, left));
        tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = Math.min(4, this.maxAniso || 1);
        // (BoxGeometry's faces: +x, -x, +y, -y, +z, -z; the rider sees -z, local +z being the way they go)
        mk(chev[left], plate, [grey, grey, grey, grey, grey, new THREE.MeshLambertMaterial({ map: tex })]);
      }
      const postG = new THREE.CylinderGeometry(0.035, 0.035, y0 + h, 6); postG.translate(0, (y0 + h) / 2, 0.03);
      mk([...chev.true, ...chev.false], postG, new THREE.MeshLambertMaterial({ color: 0x9a9ea2 }));
    }
    this.buildingMesh = null; this.roofJobs = null;     // (makeBuildings sets them again)
    if (this.roadsideCrossings?.length) out.push(this.makeCrossings(this.roadsideCrossings));
    if (this.scenery) out.push(...this.makeRails(), ...this.makeBridges(), ...this.makeBuildings(), ...this.makeRides(), ...this.makePower(), ...this.makeRailways());
    return out;
  }

    // A point `off` metres left (negative: right) of the road centre at distance d, and the direction of travel.
  roadside(d, off, out = new THREE.Vector3()) {
    const a = this.geo.at(d + 2), b = this.geo.at(d - 2), p = this.geo.at(d, out);
    const dx = a.x - b.x, dz = a.z - b.z, L = Math.hypot(dx, dz) || 1;
    p.x += dz / L * off; p.z += -dx / L * off;
    return p;
  }

  // ------------------------------------------------------------ climb signs --
  // The roadside plates of a climb (climb-signs.js signPlan: [{kind, d, ...}] in ride distance).
  // All plates share one canvas atlas and one material; posts, fronts and backs of a couple of
  // neighbouring signs are one mesh (one draw call), hidden past the quality's signRange. They
  // face riders going up: on the way down (out and back) you see their grey backs. The top gets
  // a chequered line and "KOM" painted across the road.
  setClimbSigns(signs) {
    this.dropClimbSigns();
    this.signSpec = signs && signs.length ? signs : null;
    // the spectators at the tops (people.js; drawn with the pavement people)
    this.fans = this.geo && this.signSpec && this.q.maxTrees ? summitFans(this.signSpec.filter(s => s.kind === 'top'), this.geo.length) : [];
    if (!this.geo || !this.signSpec) return;
    const res = this.q.signRes || 1, cw = Math.round(SIGN_CELL.w * res), ch = Math.round(SIGN_CELL.h * res);
    const cols = 8;
    let cell = 2;                                     // 0: white (posts), 1: grey (backs)
    const at = signs.map(s => {
      const n = s.kind === 'top' ? 2 : 1;
      if ((cell % cols) + n > cols) cell += cols - (cell % cols);
      const c = cell; cell += n; return c;
    });
    const rows = Math.ceil(cell / cols);
    const canvas = document.createElement('canvas'); canvas.width = cols * cw; canvas.height = rows * ch;
    const g = canvas.getContext('2d');
    g.fillStyle = '#ecece6'; g.fillRect(0, 0, cw, ch);
    g.fillStyle = '#8a8e93'; g.fillRect(cw, 0, cw, ch);
    signs.forEach((s, i) => drawSign(g, s, (at[i] % cols) * cw, Math.floor(at[i] / cols) * ch, (s.kind === 'top' ? 2 : 1) * cw, ch));
    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = Math.min(4, this.maxAniso);
    const mat = new THREE.MeshLambertMaterial({ map: tex });
    const uvOf = (c, n = 1) => {                      // [u0, v0, u1, v1] of a cell, half a pixel in
      const x = c % cols, y = Math.floor(c / cols), px = 0.5 / canvas.width, py = 0.5 / canvas.height;
      return [x / cols + px, 1 - (y + 1) / rows + py, (x + n) / cols - px, 1 - y / rows - py];
    };
    const side = this.lane > 0 ? 1 : -1;              // the riders' side of the road
    this.signChunks = [];
    for (let k = 0; k < signs.length; k += SIGNS_PER_CHUNK) {
      const pos = [], nor = [], uv = [];
      const quad = (a, b, c, d, n, [u0, v0, u1, v1]) => {   // a b c d counter-clockwise from the front
        for (const [p, u, v] of [[a, u0, v0], [b, u1, v0], [c, u1, v1], [a, u0, v0], [c, u1, v1], [d, u0, v1]]) {
          pos.push(p.x, p.y, p.z); nor.push(n.x, n.y, n.z); uv.push(u, v);
        }
      };
      const white = uvOf(0), grey = uvOf(1), up = new THREE.Vector3(0, 1, 0);
      const post = (base, h, r = 0.045) => {
        for (const [nx, nz] of [[1, 0], [0, 1], [-1, 0], [0, -1]]) {
          const n = new THREE.Vector3(nx, 0, nz), t = new THREE.Vector3(nz, 0, -nx);   // t: to the face's right
          const a = base.clone().addScaledVector(n, r).addScaledVector(t, -r), b = base.clone().addScaledVector(n, r).addScaledVector(t, r);
          quad(a, b, b.clone().setY(b.y + h), a.clone().setY(a.y + h), n, white);
        }
      };
      for (let i = k; i < Math.min(signs.length, k + SIGNS_PER_CHUNK); i++) {
        const s = signs[i], top = s.kind === 'top';
        const { p, dir } = this.signFrame(s.d);
        const left = new THREE.Vector3(dir.z, 0, -dir.x), right = left.clone().negate();
        const base = p.clone().addScaledVector(left, side * (this.geo.halfAt(s.d) + (top ? 2.0 : 1.3)));
        const w = top ? 1.6 : 0.6, h = top ? 1.0 : 0.75, y0 = top ? 1.3 : 1.15;
        if (top) for (const o of [-0.65, 0.65]) post(base.clone().addScaledVector(right, o), y0 + h);
        else post(base, y0 + h);
        // the front faces riders coming up (normal against the direction of travel), the back is grey
        const c0 = base.clone().addScaledVector(dir, -0.06).setY(base.y + y0);
        const a = c0.clone().addScaledVector(right, -w / 2), b = c0.clone().addScaledVector(right, w / 2);
        quad(a, b, b.clone().setY(b.y + h), a.clone().setY(a.y + h), dir.clone().negate(), uvOf(at[i], top ? 2 : 1));
        const a2 = a.clone().addScaledVector(dir, 0.03), b2 = b.clone().addScaledVector(dir, 0.03);
        quad(b2, a2, a2.clone().setY(a2.y + h), b2.clone().setY(b2.y + h), dir, grey);
      }
      const geom = new THREE.BufferGeometry();
      geom.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      geom.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3));
      geom.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
      geom.computeBoundingSphere();
      const mesh = new THREE.Mesh(geom, mat);
      mesh.castShadow = this.q.shadows > 0;
      mesh.userData.climbSigns = signs.slice(k, k + SIGNS_PER_CHUNK);
      this.scene.add(mesh); this.signChunks.push(mesh);
    }
    // the top: a chequered line and "KOM" painted across the road (one shared texture)
    const tops = signs.filter(s => s.kind === 'top');
    if (tops.length) {
      const pc = document.createElement('canvas'); pc.width = 256; pc.height = 512;
      drawPaint(pc.getContext('2d'), pc.width, pc.height);
      const ptex = new THREE.CanvasTexture(pc); ptex.colorSpace = THREE.SRGBColorSpace; ptex.anisotropy = Math.min(8, this.maxAniso);
      const pmat = new THREE.MeshLambertMaterial({ map: ptex, transparent: true, depthWrite: false, side: THREE.DoubleSide,
        polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8 });
      for (const s of tops) {
        const pos = [], uv = [], idx = [], LEN = 7, ROWS = 6;
        for (let r = 0; r <= ROWS; r++) {               // canvas top (the line) at the summit, the word before it
          const d = s.d - LEN + LEN * r / ROWS, { p, dir } = this.signFrame(d), half = this.geo.halfAt(d) - 0.2;
          const left = new THREE.Vector3(dir.z, 0, -dir.x);
          for (const sg of [1, -1]) { const q = p.clone().addScaledVector(left, sg * half); pos.push(q.x, q.y + 0.13, q.z); }
          uv.push(0, r / ROWS, 1, r / ROWS);
          if (r < ROWS) { const i = r * 2; idx.push(i, i + 1, i + 2, i + 1, i + 3, i + 2); }
        }
        const geom = new THREE.BufferGeometry();
        geom.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
        geom.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
        geom.setIndex(idx); geom.computeVertexNormals(); geom.computeBoundingSphere();
        const mesh = new THREE.Mesh(geom, pmat);
        mesh.receiveShadow = true; mesh.renderOrder = 1;
        mesh.userData.climbSigns = [s];
        this.scene.add(mesh); this.signChunks.push(mesh);
      }
    }
    this.signClock = Infinity;                          // visibility on the next frame
  }

  // Where a sign at ride distance d stands and the direction of travel there (at an out and
  // back's top the road ahead folds back: then the direction it was ridden in).
  signFrame(d) {
    const p = this.geo.at(d), a = this.geo.at(d + 2), b = this.geo.at(d - 2);
    let dx = a.x - b.x, dz = a.z - b.z;
    if (Math.hypot(dx, dz) < 1.5) { const c = this.geo.at(d - 4); dx = p.x - c.x; dz = p.z - c.z; }
    const L = Math.hypot(dx, dz) || 1;
    return { p, dir: new THREE.Vector3(dx / L, 0, dz / L) };
  }

  dropClimbSigns() {
    for (const m of this.signChunks || []) this.dropObject(m);
    this.signChunks = [];
  }

  // Hide the signs far from the camera (a few times a second).
  updateClimbSigns(dt) {
    if (!this.signChunks || !this.signChunks.length) return;
    this.signClock = (this.signClock || 0) + dt;
    if (this.signClock < 0.3) return;
    this.signClock = 0;
    const range = this.q.signRange || 900, cam = this.camera.position;
    for (const m of this.signChunks) {
      const bs = m.geometry.boundingSphere;
      m.visible = !!bs && cam.distanceTo(bs.center) - bs.radius < range;
    }
  }

  // Steel W-beam guardrails on posts, where OpenStreetMap maps them or a mountainside drops away.
  makeRails() {
    const pos = [], posts = [];
    for (const [d0, d1, side] of this.scenery.rails || []) {
      const a = Math.max(0, d0), b = Math.min(this.geo.length, d1);
      let prev = null;
      for (let d = a; d <= b + 0.01; d += 2) {
        const off = side * (this.geo.halfAt(d) + 0.75);
        const p = this.roadside(Math.min(d, b), off);
        if (prev) {     // a vertical band 0.55-0.85 m above the road, both faces
          const q = [prev.x, prev.y + 0.55, prev.z, p.x, p.y + 0.55, p.z, p.x, p.y + 0.85, p.z, prev.x, prev.y + 0.85, prev.z];
          pos.push(...q.slice(0, 9), ...q.slice(0, 3), ...q.slice(6, 12));
          pos.push(...q.slice(0, 3), ...q.slice(6, 9), ...q.slice(3, 6), ...q.slice(0, 3), ...q.slice(9, 12), ...q.slice(6, 9));
        }
        if (Math.round(d) % 4 === 0) posts.push(p.clone());
        prev = p;
      }
    }
    if (!pos.length) return [];
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    g.computeVertexNormals();
    const steel = new THREE.MeshStandardMaterial({ color: 0xb9bec4, metalness: 0.6, roughness: 0.45, side: THREE.DoubleSide });
    const band = new THREE.Mesh(g, steel);
    band.castShadow = true;
    const pg = new THREE.BoxGeometry(0.1, 0.8, 0.1); pg.translate(0, 0.3, 0);
    const im = new THREE.InstancedMesh(pg, new THREE.MeshLambertMaterial({ color: 0x8a9097 }), posts.length);
    const m = new THREE.Matrix4();
    posts.forEach((p, i) => im.setMatrixAt(i, m.makeTranslation(p.x, p.y, p.z)));
    return [band, im];
  }

  // Bridges: concrete parapets, a deck under the road, and piers down into the valley.
  makeBridges() {
    const out = [], concrete = new THREE.MeshLambertMaterial({ color: 0xb4b0a6 });
    for (const [d0, d1] of this.scenery.bridges || []) {
      const wall = [], deck = [], piers = [];
      for (let d = d0; d < d1; d += 2) {
        const e = Math.min(d + 2, d1);
        for (const side of [-1, 1]) {
          const h0 = this.geo.halfAt(d) + 0.45, h1 = this.geo.halfAt(e) + 0.45;
          const a = this.roadside(d, side * h0), b = this.roadside(e, side * h1);
          // parapet: a 0.3 m thick, 0.9 m high wall (top and both faces)
          for (const t of [-0.15, 0.15]) {
            const a2 = this.roadside(d, side * (h0 + t)), b2 = this.roadside(e, side * (h1 + t));
            wall.push(a2.x, a2.y, a2.z, b2.x, b2.y, b2.z, b2.x, b2.y + 0.9, b2.z, a2.x, a2.y, a2.z, b2.x, b2.y + 0.9, b2.z, a2.x, a2.y + 0.9, a2.z);
          }
          const ai = this.roadside(d, side * (h0 - 0.15)), ao = this.roadside(d, side * (h0 + 0.15));
          const bi = this.roadside(e, side * (h1 - 0.15)), bo = this.roadside(e, side * (h1 + 0.15));
          wall.push(ai.x, ai.y + 0.9, ai.z, bi.x, bi.y + 0.9, bi.z, bo.x, bo.y + 0.9, bo.z, ai.x, ai.y + 0.9, ai.z, bo.x, bo.y + 0.9, bo.z, ao.x, ao.y + 0.9, ao.z);
          // deck edge, 1.4 m deep
          deck.push(ao.x, ao.y - 1.4, ao.z, bo.x, bo.y - 1.4, bo.z, bo.x, bo.y, bo.z, ao.x, ao.y - 1.4, ao.z, bo.x, bo.y, bo.z, ao.x, ao.y, ao.z);
        }
        // deck underside
        const l0 = this.roadside(d, this.geo.halfAt(d) + 0.6), r0 = this.roadside(d, -this.geo.halfAt(d) - 0.6);
        const l1 = this.roadside(e, this.geo.halfAt(e) + 0.6), r1 = this.roadside(e, -this.geo.halfAt(e) - 0.6);
        deck.push(l0.x, l0.y - 1.4, l0.z, r0.x, r0.y - 1.4, r0.z, r1.x, r1.y - 1.4, r1.z, l0.x, l0.y - 1.4, l0.z, r1.x, r1.y - 1.4, r1.z, l1.x, l1.y - 1.4, l1.z);
      }
      // piers every ~30 m (not at the abutments); they run deep and the ground hides the rest
      const span = d1 - d0, nPier = Math.floor(span / 30);
      for (let k = 1; k <= nPier; k++) piers.push(this.geo.at(d0 + span * k / (nPier + 1)));
      for (const list of [wall, deck]) {
        const g = new THREE.BufferGeometry();
        g.setAttribute('position', new THREE.Float32BufferAttribute(list, 3));
        g.computeVertexNormals();
        const m = new THREE.Mesh(g, concrete.clone()); m.material.side = THREE.DoubleSide; m.castShadow = true;
        out.push(m);
      }
      if (piers.length) {
        const pg = new THREE.BoxGeometry(2.2, 60, 1.6); pg.translate(0, -31.4, 0);
        const im = new THREE.InstancedMesh(pg, concrete, piers.length);
        const m = new THREE.Matrix4(), q = new THREE.Quaternion(), one = new THREE.Vector3(1, 1, 1);
        piers.forEach((p, i) => {
          const d = d0 + span * (i + 1) / (nPier + 1), a = this.geo.at(d + 2), b = this.geo.at(d - 2);
          q.setFromAxisAngle(new THREE.Vector3(0, 1, 0), Math.atan2(a.x - b.x, a.z - b.z) + Math.PI / 2);
          im.setMatrixAt(i, m.compose(p, q, one));
        });
        out.push(im);
      }
    }
    return out;
  }

  // Buildings from OpenStreetMap footprints (buildings.js): walls to the mapped (or typical)
  // height, the mapped roof shapes (or a guess), materials and colours, building parts. All
  // merged into one mesh: one draw call however many. Every preset textures the facades and
  // roofs from one atlas (windows on every storey, a door facing the road), darkens the foot of
  // the walls and under the eaves, and has the windows reflect the sky; medium and high also
  // round domes more finely.
  // The fairground rides (rides.js): one mesh, lit from both sides.
  makeRides() {
    const list = this.scenery.rides;
    if (!Array.isArray(list) || !list.length) return [];
    const a = rideArrays(list, (la, lo) => this.origin.toLocal(lo, la), (x, z) => {
      const r = this.geo.nearest(x, z, 600);
      return r ? r.y - 0.3 : NaN;
    });
    if (!a) return [];
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(a.pos, 3));
    g.setAttribute('color', new THREE.BufferAttribute(a.col, 3));
    g.computeVertexNormals();
    const m = new THREE.Mesh(g, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide }));
    m.castShadow = true; m.receiveShadow = true;
    this.rideStats = { rides: list.length, triangles: a.pos.length / 9 };
    return [m];
  }

  // Is a railway track's point within r m (r <= 20)?
  nearRail(x, z, r) {
    const cx = Math.floor(x / 20), cz = Math.floor(z / 20);
    for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++) {
      const l = this.railCells.get((cx + i) + ',' + (cz + j));
      if (!l) continue;
      for (let k = 0; k < l.length; k += 2) if (Math.abs(l[k] - x) < r && Math.abs(l[k + 1] - z) < r && Math.hypot(l[k] - x, l[k + 1] - z) < r) return true;
    }
    return false;
  }

  // Railway tracks near the route (railways.js): one mesh, sleepers by the quality.
  makeRailways() {
    const list = this.scenery.railways;
    if (!Array.isArray(list) || !list.length) return [];
    const a = railwayArrays(list, (la, lo) => this.origin.toLocal(lo, la), (x, z) => {
      const r = this.geo.nearest(x, z, 700);
      return r ? r.y : NaN;
    }, (x, z) => this.geo.nearest(x, z, 12), this.q.sleepers ?? 1.6);
    if (!a) return [];
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(a.pos, 3));
    g.setAttribute('color', new THREE.BufferAttribute(a.col, 3));
    g.computeVertexNormals();
    const m = new THREE.Mesh(g, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide }));
    m.castShadow = true; m.receiveShadow = true;
    this.railStats = { tracks: a.tracks, triangles: a.pos.length / 9 };
    return [m];
  }

  // Overhead power lines: the pylons and poles as one mesh, the wires as thin dark lines.
  makePower() {
    const list = this.scenery.power;
    if (!Array.isArray(list) || !list.length) return [];
    const a = powerArrays(list, (la, lo) => this.origin.toLocal(lo, la), (x, z) => {
      const r = this.geo.nearest(x, z, 700);
      return r ? r.y : NaN;
    });
    if (!a) return [];
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(a.pos, 3));
    g.setAttribute('color', new THREE.BufferAttribute(a.col, 3));
    g.computeVertexNormals();
    const m = new THREE.Mesh(g, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide }));
    m.castShadow = true; m.receiveShadow = true;
    const out = [m];
    if (a.wires.length) {
      const wg = new THREE.BufferGeometry();
      wg.setAttribute('position', new THREE.BufferAttribute(a.wires, 3));
      out.push(new THREE.LineSegments(wg, new THREE.LineBasicMaterial({ color: 0x2b2d30, transparent: true, opacity: 0.85 })));
    }
    this.powerStats = { lines: list.length, supports: a.supports, triangles: a.pos.length / 9, wires: a.wires.length / 6 };
    return out;
  }

  makeBuildings() {
    const list = this.scenery.buildings || [];
    if (!list.length) return [];
    const t0 = performance.now();
    const cap = this.q.maxBuildings || 12000;
    const region = regionOf(this.originLat, this.originLon);
    const textured = !!this.renderer;
    const m = new Mesher(textured, 1 << 16);
    const roofs = new Map();   // near tile "x,y" -> its roofs to colour from the aerial picture (roofColours)
    let n = 0;
    for (const b of list) {
      if (n >= cap) break;
      if (!b || !Array.isArray(b.p) || b.p.length < 3 || !(b.h > 0)) continue;
      const ring = b.p.map(([la, lo]) => this.origin.toLocal(lo, la));
      // the ground: the terrain height (server), lowered where the road bed was cut; skip ones on
      // the road. The floor is the ground along the side facing the road (where the door and a
      // shop's front are: not sunk below the street where the ground falls away behind), the
      // walls reaching down to the lowest corner. A building's parts (b.pt) all stand on their
      // lowest corner, as their building's other parts do (the scenery doesn't say which).
      let low = b.g ?? null, onRoad = false, street = null, sd = Infinity, gap = Infinity;
      const ys = [];
      for (const [x, z] of ring) {
        const r = this.geo.nearest(x, z, 32);
        if (!r) continue;
        if (r.dist < r.half + 1.2) { onRoad = true; break; }
        if (r.dist < sd) { sd = r.dist; street = [r.x, r.z]; }
        gap = Math.min(gap, r.dist - r.half);
        if (!r.bridge) {
          const bed = r.y - 0.4;
          let y = bed;
          if (r.dist >= r.half + 4) { let t = (r.dist - r.half - 4) / 24; t = t * t * (3 - 2 * t); y = bed + ((b.g ?? bed) - bed) * t; }
          low = low == null ? y : Math.min(low, y);
          ys.push([r.dist, y]);
        }
      }
      if (onRoad || low == null) continue;
      if (!street && b.sh === 'theatre') {             // a theatre set back from the road still faces it
        let cx = 0, cz = 0;
        for (const [x, z] of ring) { cx += x / ring.length; cz += z / ring.length; }
        const r = this.geo.nearest(cx, cz, 200);
        if (r) street = [r.x, r.z];
      }
      let base = Infinity, near = Infinity;          // (corners by a bridge have no ground: not the front)
      for (const [d] of ys) near = Math.min(near, d);
      for (const [d, y] of ys) if (!b.pt && d <= near + FRONT_DEPTH) base = Math.min(base, y);
      if (!Number.isFinite(base)) base = low;
      const res = addBuilding(m, b, ring, base, { region, street, gap, low, detail: this.q.shadows > 0 ? 'high' : 'low', hash: hashStr(b.p[0][0] + ',' + b.p[0][1]) });
      if (!res) continue;
      n++;
      if (!res.roofMapped && res.roof !== 'glass' && res.roofV[1] > res.roofV[0]) {
        let cx = 0, cz = 0;
        for (const [x, z] of ring) { cx += x; cz += z; }
        const key = this.origin.tileAt(cx / ring.length, cz / ring.length, NEAR_Z).join(',');
        if (!roofs.has(key)) roofs.set(key, []);
        roofs.get(key).push({ ring, from: res.roofV[0], to: res.roofV[1], iz: -1 });
      }
    }
    if (!m.n) return [];
    const a = m.arrays();
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(a.position, 3));
    g.setAttribute('normal', new THREE.BufferAttribute(a.normal, 3));
    g.setAttribute('color', new THREE.BufferAttribute(a.color, 3));
    if (textured) {
      g.setAttribute('uv', new THREE.BufferAttribute(a.uv, 2));
      g.setAttribute('atile', new THREE.BufferAttribute(a.tile, 1));
      g.setAttribute('occl', new THREE.BufferAttribute(a.occl, 2));
    }
    g.computeBoundingSphere();
    const mesh = new THREE.Mesh(g, this.buildingMaterial(textured, region));
    mesh.castShadow = mesh.receiveShadow = true;
    this.buildingStats = { buildings: n, triangles: m.n / 3, ms: Math.round(performance.now() - t0), textured, roofs: 0 };
    this.buildingMesh = mesh; this.roofJobs = roofs;
    for (const t of this.near.values()) this.roofColours(t);
    return [mesh];
  }

  // Roofs take their colour from the near tile's aerial picture under them (sampleRoof), as
  // the tiles come; a roof mapped with a colour keeps it, and one the picture can't tell
  // (trees over it, shadow, imagery missing) keeps the guess and tries again with the next
  // picture. A sharper picture (the tile again at the core's zoom) or one that came in full
  // (refreshImagery: `again`) samples the roofs again. Reads back only the roofs' corner of
  // the picture.
  roofColours(t, again = false) {
    const jobs = this.roofJobs?.get(`${t.x},${t.y}`), mesh = this.buildingMesh;
    if (!jobs || !mesh || !t.img || !t.bounds) return;
    const todo = jobs.filter((j) => j.iz < 0 || t.iz > j.iz || again);
    if (!todo.length) return;
    const b = t.bounds, W = t.img.width, sx = W / (b.x1 - b.x0), sz = W / (b.z1 - b.z0);
    const pts = todo.map((j) => j.ring.map(([x, z]) => [(x - b.x0) * sx, (z - b.z0) * sz]));
    let x0 = W, y0 = W, x1 = 0, y1 = 0;
    for (const p of pts) for (const [x, y] of p) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
    x0 = Math.max(0, Math.floor(x0)); y0 = Math.max(0, Math.floor(y0)); x1 = Math.min(W, Math.ceil(x1) + 1); y1 = Math.min(W, Math.ceil(y1) + 1);
    if (x1 <= x0 || y1 <= y0) return;
    const pw = x1 - x0, ph = y1 - y0;
    const px = t.img.getContext('2d', { willReadFrequently: true }).getImageData(x0, y0, pw, ph).data;
    const col = mesh.geometry.attributes.color;
    let lo = Infinity, hi = -1, k = 0;
    todo.forEach((j, n) => {
      const c = sampleRoof(px, pw, ph, pts[n].map(([x, y]) => [x - x0, y - y0]));
      if (!c) return;
      for (let i = j.from; i < j.to; i++) col.array.set(c, i * 3);
      if (j.iz < 0) k++;
      j.iz = t.iz; lo = Math.min(lo, j.from); hi = Math.max(hi, j.to);
    });
    if (hi > lo) { col.addUpdateRange(lo * 3, (hi - lo) * 3); col.needsUpdate = true; this.buildingStats.roofs += k; }
  }

  // One material for every building; the facade atlas is drawn once and kept (its alpha marks
  // the glass: atlasPixels). Tablets leave out the windows' reflections and anisotropy.
  buildingMaterial(textured, region = 'other') {
    if (!textured) return new THREE.MeshLambertMaterial({ vertexColors: true });
    const glass = this.q.buildingGlass !== false;
    // drawn for the region's windows and doors: a route elsewhere draws it again
    if (this.buildingAtlas && this.buildingAtlasRegion !== region) { this.buildingAtlas.dispose(); this.buildingAtlas = null; }
    if (!this.buildingAtlas) {
      this.buildingAtlasRegion = region;
      const c = document.createElement('canvas');
      const w = c.width = ATLAS.cols * ATLAS.cell, h = c.height = ATLAS.rows * ATLAS.cell;
      const g = c.getContext('2d', { willReadFrequently: true });
      drawAtlas(g, region);
      const t = new THREE.DataTexture(atlasPixels(g.getImageData(0, 0, w, h).data, w, h), w, h, THREE.RGBAFormat, THREE.UnsignedByteType);
      t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = glass ? Math.min(4, this.maxAniso) : 1;
      t.wrapS = t.wrapT = THREE.ClampToEdgeWrapping;
      t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearMipmapLinearFilter; t.generateMipmaps = true;
      t.needsUpdate = true;
      this.buildingAtlas = t;
    }
    const mat = new THREE.MeshLambertMaterial({ vertexColors: true, map: this.buildingAtlas });
    if (glass) mat.defines = { BUILDING_GLASS: '' };
    mat.onBeforeCompile = (sh) => {
      cloudShadow(sh);      // the clouds' shadows drift over it
      sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\n' + ATLAS_GLSL.vertexHead)
        .replace('#include <uv_vertex>', '#include <uv_vertex>\n' + ATLAS_GLSL.vertexBody);
      sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\n' + ATLAS_GLSL.fragmentHead)
        .replace('#include <map_fragment>', ATLAS_GLSL.fragment)
        .replace('#include <opaque_fragment>', ATLAS_GLSL.light + '#include <opaque_fragment>');
      Object.assign(sh.uniforms, this.buildingU);
    };
    mat.customProgramCacheKey = () => 'simbici-buildings' + (glass ? '-glass' : '');
    return mat;
  }

  // The arch goes square across the road on the first straight stretch from d (back from the end
  // for the finish): a route can begin with a turn or a short spur (Mt Donna Buang's turns back
  // after 15 m), where an arch would stand askew across the junction.
  // Sprints (segments.find_sprints): a purple SPRINT arch where each starts and where it ends.
  setSprints(sprints) {
    for (const a of this.sprintArches || []) this.dropObject(a);
    this.sprintArches = [];
    if (!this.geo) return;
    for (const s of sprints || []) {
      if (!(s.end_m < this.geo.length)) continue;
      this.sprintArches.push(this.placeArch('SPRINT', 0x6b3fc4, s.start_m), this.placeArch('SPRINT', 0x6b3fc4, s.end_m));
    }
  }

  placeArch(text, color, d) {
    const g = this.geo, back = d >= g.length;
    const spot = archSpot((x) => { const p = g.at(x); return [p.x, p.z]; }, g.length, back ? g.length - 15 : d, back ? -1 : 1);
    const p = g.at(spot.d), r = g.nearest(p.x, p.z, 20);
    const a = makeArch(text, color, Math.max(8, Math.min(24, 2 * ((r ? r.half : 4) + 1.4))));
    a.position.copy(p);
    a.userData.d = spot.d;                 // (setScenery puts it back on the road's new height)
    a.rotation.y = spot.heading;
    this.scene.add(a);
    return a;
  }

  disposeTile(t) {
    if (t.mesh) { this.scene.remove(t.mesh); t.mesh.geometry.dispose(); t.mesh.material.map?.dispose(); t.mesh.material.dispose(); }
    if (t.seaTex) { t.seaTex.dispose(); t.seaTex = null; }
    if (t.fieldTex) { t.fieldTex.dispose(); t.fieldTex = null; }
    if (t.coastKey) this.leaveCoast(t);
    if (t.farBld) { this.scene.remove(t.farBld); t.farBld.geometry.dispose(); t.farBld = null; }
    for (const m of t.farRoads || []) { this.scene.remove(m); m.geometry.dispose(); }
    t.farRoads = null;
    if (t.shoreRocks) { this.scene.remove(t.shoreRocks); t.shoreRocks.dispose(); t.shoreRocks = null; }
    this.dropTrees(t);
    this.dropTileRoads(t);
    this.dropTileRoadside(t);
    t.dead = true;
  }

  // The side roads crossing a near tile, on its ground (one mesh per look).
  makeTileRoads(t) {
    this.dropTileRoads(t);
    if (!this.sideRoads || !t.mesh || !this.road) return;
    this.sideMats ??= sideRoadMaterials(this.road.material.map);
    const ground = t.mesh.geometry.attributes.position.array;
    t.roads = [];
    for (let look = 0; look < SIDE_LOOKS.length; look++) {
      const b = t.bounds, grid = { x0: b.x0, z0: b.z0, cw: (b.x1 - b.x0) / t.segs, ch: (b.z1 - b.z0) / t.segs };
      const a = sideRoadArrays(this.sideRoads, look, b, (x, z) => this.groundAt(x, z, t), this.geo, undefined, grid);
      if (!a) continue;
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(a.pos, 3));
      g.setAttribute('uv', new THREE.BufferAttribute(a.uv, 2));
      g.setAttribute('road', new THREE.BufferAttribute(a.road, 4));
      g.setIndex(a.idx);
      g.computeVertexNormals();
      const m = new THREE.Mesh(g, this.sideMats[look]);
      m.receiveShadow = true;
      this.scene.add(m); t.roads.push(m);
    }
    this.makeTileCars(t);
    // a bank from the ridden road's shoulder down to the ground where it falls away, in the
    // tile's own material (its picture; steep: rock)
    const e = embankmentArrays(this.geo, (x, z) => this.groundAt(x, z, t), t.bounds, 0.02, (x, z) => this.geo.nearest(x, z, 12));
    if (e) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(e.pos, 3));
      g.setAttribute('uv', new THREE.BufferAttribute(e.uv, 2));
      g.setIndex(e.idx);
      g.computeVertexNormals();
      const m = new THREE.Mesh(g, t.mesh.material);
      m.receiveShadow = true;
      m.userData.bank = true;
      this.scene.add(m); t.roads.push(m);
    }
  }

  // Roadside things (roadside.js) sorted by the near tile they stand on: drawn with the tile.
  setRoadside(sc) {
    this.rsTiles = new Map();
    const rs = placeRoadside(sc, this.origin, this.geo, this.lane > 0);
    this.roadsideCrossings = rs.crossings;
    const at = (x, z) => {
      const k = this.origin.tileAt(x, z, NEAR_Z).join(',');
      if (!this.rsTiles.has(k)) this.rsTiles.set(k, { objects: {}, segs: [], trees: [] });
      return this.rsTiles.get(k);
    };
    for (const tr of rs.trees) at(tr[0], tr[1]).trees.push(tr);
    for (const [kind, list] of Object.entries(rs.objects)) for (const o of list) (at(o[0], o[1]).objects[kind] ??= []).push(o);
    rs.barriers.forEach((run, ri) => {
      for (const sg of barrierSegments(run, run.kind === 'fence' ? 2.5 : 4)) at((sg[0] + sg[2]) / 2, (sg[1] + sg[3]) / 2).segs.push([run.kind, ri, ...sg]);
    });
  }

  // Zebra crossings on the road ridden (osm.roadside: their distances): white bars across it.
  makeCrossings(list) {
    const geo = this.geo, pos = [], a = new THREE.Vector3(), b = new THREE.Vector3();
    // the road's own distances (out and back: the way out; the way back is the same road)
    const end = geo.turn != null ? geo.turn : geo.length;
    for (const d of list) {
      if (!(d > 2 && d < end - 2)) continue;
      if (geo.bridge[geo.index(d - 1.5)] || geo.bridge[geo.index(d)] || geo.bridge[geo.index(d + 1.5)]) continue;
      geo.at(d + 1.5, a); geo.at(d - 1.5, b);
      const dir = a.clone().sub(b).setY(0).normalize(), side = new THREE.Vector3(dir.z, 0, -dir.x);
      const ya = a.y + 0.125, yb = b.y + 0.125;
      for (const [u0, u1] of zebraBars(geo.halfAt(d))) {
        const P = (p, y, u) => [p.x + side.x * u, y, p.z + side.z * u];
        const q = [P(b, yb, u0), P(b, yb, u1), P(a, ya, u1), P(a, ya, u0)];
        for (const v of [q[0], q[2], q[1], q[0], q[3], q[2]]) pos.push(...v);
      }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    g.computeVertexNormals();
    const m = new THREE.Mesh(g, new THREE.MeshLambertMaterial({ color: 0xe8e8e4, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }));
    m.receiveShadow = true;
    return m;
  }

  // One geometry per kind of thing (its parts in their colours), made once and shared by
  // every tile's instances. +z faces the road (lamps' arms reach over it) or the rider coming.
  roadsideKit() {
    const na = regionOf(this.originLat, this.originLon) === 'na';   // North American signs
    if (this.rsKit && this.rsKitNa === na) return this.rsKit;
    if (this.rsKit) for (const g of Object.values(this.rsKit)) g.dispose();   // another region's
    this.rsKitNa = na;
    const part = (g, hex, ...moves) => {
      for (const m of moves) m(g);
      g = g.index ? g.toNonIndexed() : g;
      g.deleteAttribute('uv');
      const c = new THREE.Color(hex), n = g.attributes.position.count, a = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) a.set([c.r, c.g, c.b], i * 3);
      g.setAttribute('color', new THREE.BufferAttribute(a, 3));
      return g;
    };
    const T = (x, y, z) => (g) => g.translate(x, y, z), RX = (a) => (g) => g.rotateX(a), RZ = (a) => (g) => g.rotateZ(a);
    const box = (w, h, d, hex, x, y, z, rz = 0) => part(new THREE.BoxGeometry(w, h, d), hex, RZ(rz), T(x, y, z));
    const cyl = (r0, r1, h, seg, hex, ...moves) => part(new THREE.CylinderGeometry(r0, r1, h, seg), hex, ...moves);
    const post = cyl(0.035, 0.035, 2.3, 6, 0x9aa0a6, T(0, 1.15, 0));
    const oneWay = (s) => (na ? [post, box(0.9, 0.3, 0.03, 0x111111, 0, 2.2, 0.04), box(0.5, 0.07, 0.03, 0xf4f4f0, -0.08 * s, 2.2, 0.06),
      cyl(0.11, 0.11, 0.03, 3, 0xf4f4f0, RX(Math.PI / 2), RZ(s * Math.PI / 2), T(0.24 * s, 2.2, 0.06))]
      : [post, box(0.6, 0.6, 0.03, 0x1f5fb0, 0, 2.2, 0.04), box(0.07, 0.32, 0.03, 0xf4f4f0, 0, 2.14, 0.06),
        cyl(0.12, 0.12, 0.03, 3, 0xf4f4f0, RX(Math.PI / 2), RZ(Math.PI), T(0, 2.33, 0.06))]);
    const kit = {
      lamp: [cyl(0.06, 0.09, 6, 6, 0x6a6f73, T(0, 3, 0)), box(0.07, 0.07, 1.5, 0x5a5f63, 0, 5.95, 0.72), box(0.28, 0.14, 0.6, 0xe8e4d8, 0, 5.88, 1.4)],
      signals: [cyl(0.07, 0.07, 3.4, 6, 0x34373a, T(0, 1.7, 0)), box(0.34, 0.95, 0.26, 0x161616, 0, 3.05, 0.05),
        ...[[3.35, 0xff3020], [3.05, 0xffb020], [2.75, 0x30d060]].flatMap(([y, c]) => [1, -1].map((s) => cyl(0.09, 0.09, 0.04, 10, c, RX(Math.PI / 2), T(0, y, s > 0 ? 0.2 : -0.1))))],
      stop: [cyl(0.035, 0.035, 2.3, 6, 0x9aa0a6, T(0, 1.15, 0)), cyl(0.38, 0.38, 0.03, 8, 0xc4161c, RX(Math.PI / 2), RZ(Math.PI / 8), T(0, 2.25, 0.04))],
      give_way: [cyl(0.035, 0.035, 2.3, 6, 0x9aa0a6, T(0, 1.15, 0)), cyl(0.52, 0.52, 0.03, 3, 0xc4161c, RX(Math.PI / 2), T(0, 2.2, 0.04)),
        cyl(0.3, 0.3, 0.03, 3, 0xf4f4f0, RX(Math.PI / 2), T(0, 2.22, 0.07))],
      bench: [box(1.6, 0.05, 0.42, 0x7a5a3a, 0, 0.45, 0), box(1.6, 0.35, 0.05, 0x7a5a3a, 0, 0.75, -0.2),
        box(0.06, 0.45, 0.42, 0x2e2e2e, -0.7, 0.225, 0), box(0.06, 0.45, 0.42, 0x2e2e2e, 0.7, 0.225, 0)],
      bus_stop: [cyl(0.04, 0.04, 2.6, 6, 0x8a9096, T(0, 1.3, 0)), box(0.45, 0.45, 0.03, 0x1f5fb0, 0, 2.45, 0.04), box(0.3, 0.16, 0.01, 0xf4f4f0, 0, 2.5, 0.06)],
      shelter: [box(3, 0.08, 1.5, 0x8c9399, 0, 2.4, 0), box(3, 1.9, 0.04, 0x9fb4c0, 0, 1.2, -0.7),
        box(0.04, 1.9, 1.4, 0x9fb4c0, -1.48, 1.2, 0), box(0.04, 1.9, 1.4, 0x9fb4c0, 1.48, 1.2, 0),
        box(0.06, 2.4, 0.06, 0x4a4f55, -1.48, 1.2, 0.72), box(0.06, 2.4, 0.06, 0x4a4f55, 1.48, 1.2, 0.72), box(2, 0.05, 0.35, 0x7a5a3a, 0, 0.45, -0.45)],
      // a road sign: in North America a white plate with a black rim (a speed limit, no parking...);
      // elsewhere a round one, red-rimmed (a prohibition or a speed limit). A warning: a red
      // triangle, point up (a yellow diamond in North America)
      sign: na ? [post, box(0.62, 0.78, 0.03, 0x1a1a1a, 0, 2.15, 0.04), box(0.56, 0.72, 0.03, 0xf4f4f0, 0, 2.15, 0.06)]
        : [post, cyl(0.33, 0.33, 0.03, 16, 0xc4161c, RX(Math.PI / 2), T(0, 2.2, 0.04)),
          cyl(0.26, 0.26, 0.03, 16, 0xf4f4f0, RX(Math.PI / 2), T(0, 2.2, 0.06))],
      // no entry: a red disc with a white bar (everywhere)
      no_entry: [post, cyl(0.33, 0.33, 0.03, 16, 0xc4161c, RX(Math.PI / 2), T(0, 2.2, 0.04)), box(0.42, 0.1, 0.03, 0xf4f4f0, 0, 2.2, 0.06)],
      // one way: a white arrow on a black plate (North America, long: pointing the way, right or
      // left as seen by the rider coming) or up on a blue square (elsewhere). A triangle turned to
      // face the rider points down: RZ turns it
      one_way: oneWay(1),
      one_way_left: oneWay(-1),
      warning: na ? [post, box(0.6, 0.6, 0.03, 0x111111, 0, 2.2, 0.04, Math.PI / 4), box(0.54, 0.54, 0.03, 0xf2c200, 0, 2.2, 0.06, Math.PI / 4)]
        : [post, cyl(0.5, 0.5, 0.03, 3, 0xc4161c, RX(Math.PI / 2), RZ(Math.PI), T(0, 2.3, 0.04)),
          cyl(0.3, 0.3, 0.03, 3, 0xf4f4f0, RX(Math.PI / 2), RZ(Math.PI), T(0, 2.28, 0.07))],
      // a wooden utility pole with its cross-arm and insulators
      pole: [cyl(0.12, 0.16, 9.5, 7, 0x6e5a44, T(0, 4.75, 0)), box(1.8, 0.1, 0.1, 0x5e4c3a, 0, 8.9, 0),
        ...[-0.8, 0, 0.8].map((x) => cyl(0.04, 0.05, 0.22, 6, 0x8fa3a8, T(x, 9.06, 0)))],
      hydrant: [cyl(0.13, 0.15, 0.62, 8, 0xc8281e, T(0, 0.31, 0)), cyl(0.08, 0.13, 0.12, 8, 0xc8281e, T(0, 0.68, 0)),
        cyl(0.05, 0.05, 0.36, 6, 0xc8281e, RZ(Math.PI / 2), T(0, 0.45, 0))],
      bin: [cyl(0.26, 0.23, 0.95, 10, 0x2f4a3a, T(0, 0.475, 0)), cyl(0.28, 0.28, 0.05, 10, 0x22362a, T(0, 0.97, 0))],
      cabinet: [box(0.75, 1.2, 0.4, 0x9a9e9a, 0, 0.6, 0), box(0.8, 0.05, 0.45, 0x7f837f, 0, 1.22, 0)],
    };
    this.rsKit = Object.fromEntries(Object.entries(kit).map(([k, parts]) => [k, mergeGeometries(parts)]));
    this.rsMat ??= new THREE.MeshLambertMaterial({ vertexColors: true });
    return this.rsKit;
  }

  makeTileRoadside(t) {
    this.dropTileRoadside(t);
    const here = this.rsTiles?.get(`${t.x},${t.y}`);
    if (!here || !t.mesh || !t.bounds) return;
    const kit = this.roadsideKit(), out = [];
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), p = new THREE.Vector3(), one = new THREE.Vector3(1, 1, 1), up = new THREE.Vector3(0, 1, 0);
    for (const kind of OBJECT_KINDS) {
      const list = here.objects[kind];
      if (!list?.length) continue;
      const im = new THREE.InstancedMesh(kit[kind], this.rsMat, list.length);
      list.forEach(([x, z, yaw], i) => { q.setFromAxisAngle(up, yaw); m.compose(p.set(x, this.groundAt(x, z, t), z), q, one); im.setMatrixAt(i, m); });
      im.castShadow = true;
      im.computeBoundingSphere();
      out.push(im);
    }
    if (here.segs.length) out.push(this.barrierMesh(here.segs, t));
    const dry = here.trees.filter(([x, z]) => !this.wetAt(x, z, t));      // none in the sea or on a beach
    if (dry.length) out.push(...this.mappedTrees(dry, t));
    for (const o of out) this.scene.add(o);
    t.roadside = out;
  }

  // Trees mapped one by one (street and park trees, rows of them): broadleaf unless mapped
  // needle-leaved, their mapped height or a street tree's. A trunk and the full crown each.
  mappedTrees(list, t) {
    this.treeKit();
    const out = [];
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(), p = new THREE.Vector3(), col = new THREE.Color(), up = new THREE.Vector3(0, 1, 0);
    for (const needle of [0, 1]) {
      const these = list.filter((tr) => tr[3] === needle);
      if (!these.length) continue;
      const n = these.length;
      // a broadleaf street or park tree loses its leaves where the region's own broadleaf trees do
      // (planes and limes in the Jura; not Mallorca's or Victoria's evergreens)
      const bare = !needle && (treeMix(this.treeRegion, 500).broadleaf || 0) >= 0.4;
      const d = { n, x: new Float32Array(n), y: new Float32Array(n), z: new Float32Array(n),
        trunk: new Float32Array(16 * n), crown: new Float32Array(16 * n), col: new Float32Array(3 * n) };
      these.forEach(([x, z, h0], i) => {
        const r = (((Math.floor(x * 7.3) * 73856093) ^ (Math.floor(z * 5.1) * 19349663)) >>> 0) / 4294967296;
        const h = h0 > 0 ? h0 : needle ? 12 + 6 * r : 7 + 5 * r;
        const y = this.groundAt(x, z, t);
        q.setFromAxisAngle(up, r * 6.28);
        d.x[i] = x; d.y[i] = y; d.z[i] = z;
        // a street tree's crown starts 2.5-3.5 m up and spreads about 0.7 times its height (planes,
        // limes, nettle trees): not a small ball on a tall pole
        const rad = needle ? h * 0.18 : Math.max(2.2, h * 0.36), ry = rad * (0.85 + 0.3 * r);
        m.compose(p.set(x, y - 0.5, z), q, s.set(0.8, needle ? h * 0.62 : (h - ry) * 0.75 + 0.5, 0.8)).toArray(d.trunk, 16 * i);
        if (needle) m.compose(p.set(x, y + h * 0.18, z), q, s.set(rad * 2, h * 0.85, rad * 2));
        else m.compose(p.set(x, y + h - ry, z), q, s.set(rad, ry, rad));
        m.toArray(d.crown, 16 * i);
        if (needle) col.setHSL(0.3 + r * 0.06, 0.28, 0.13 + r * 0.04); else col.setHSL(0.22 + r * 0.07, 0.38, 0.2 + r * 0.07);
        col.toArray(d.col, 3 * i);
      });
      // drawn by distance like the forest's (updateTreeLod): a street tree 500 m off is 40 triangles, not 400.
      // Leaf crowns like the forest's: firs; planes and limes where they lose their leaves, the
      // evergreen oak's dome where they don't
      this.treeLodMeshes(d, !!needle, bare, needle ? 'conifer' : bare ? 'broadleaf' : 'oak');
      (t.mappedLod ??= []).push(d);
      out.push(...d.meshes);
    }
    return out;
  }

  // Fences (posts and two rails), walls and hedges standing on the tile's ground: one mesh.
  barrierMesh(segs, t) {
    const pos = [], nor = [], col = [];
    const quad = (a, b, c, d, n, rgb) => {
      for (const v of [a, b, c, a, c, d]) { pos.push(v[0], v[1], v[2]); nor.push(n[0], n[1], n[2]); col.push(rgb[0], rgb[1], rgb[2]); }
    };
    // a box along the ground from (ax, az) to (bx, bz): w wide, from h0 to h1 above the ground
    const slab = (ax, az, bx, bz, w, h0, h1, rgb) => {
      const L = Math.hypot(bx - ax, bz - az) || 1, ux = (bx - ax) / L, uz = (bz - az) / L, nx = -uz * w / 2, nz = ux * w / 2;
      const ya = this.groundAt(ax, az, t), yb = this.groundAt(bx, bz, t);
      const P = (x, z, y, s, h) => [x + nx * s, y + h, z + nz * s];
      const a0 = P(ax, az, ya, 1, h0), a1 = P(ax, az, ya, 1, h1), b0 = P(bx, bz, yb, 1, h0), b1 = P(bx, bz, yb, 1, h1);
      const c0 = P(ax, az, ya, -1, h0), c1 = P(ax, az, ya, -1, h1), d0 = P(bx, bz, yb, -1, h0), d1 = P(bx, bz, yb, -1, h1);
      quad(a0, b0, b1, a1, [-uz, 0, ux], rgb);          // the one side
      quad(d0, c0, c1, d1, [uz, 0, -ux], rgb);          // the other
      quad(a1, b1, d1, c1, [0, 1, 0], rgb);             // the top
      quad(c0, a0, a1, c1, [-ux, 0, -uz], rgb);         // the ends
      quad(b0, d0, d1, b1, [ux, 0, uz], rgb);
    };
    const lin = (hex) => { const c = new THREE.Color(hex); return [c.r, c.g, c.b]; };
    const woods = [0x8a6a48, 0x6e5238, 0x9a9890], stones = [0xb8ad98, 0x9c9384, 0xc9bfa8], greens = [0x3f5a2a, 0x4a6630, 0x36502a];
    for (const [kind, ri, ax, az, bx, bz] of segs) {
      const h = (ri * 2654435761) >>> 0;
      if (kind === 'fence') {
        const c = lin(woods[h % woods.length]);
        slab(ax, az, ax + (bx - ax) * 0.03, az + (bz - az) * 0.03, 0.08, -0.2, 1.1, c);
        slab(ax, az, bx, bz, 0.04, 0.42, 0.5, c);
        slab(ax, az, bx, bz, 0.04, 0.9, 0.98, c);
      } else if (kind === 'wall') {
        slab(ax, az, bx, bz, 0.3, -0.3, 1.5, lin(stones[h % stones.length]));
      } else {
        const g = lin(greens[((h + Math.floor(ax * 7 + az * 13)) >>> 0) % greens.length]);
        slab(ax, az, bx, bz, 0.9, -0.2, 1.4, g);
      }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    g.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3));
    g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    g.computeBoundingSphere();
    this.roadsideKit();
    const mesh = new THREE.Mesh(g, this.rsMat);
    mesh.castShadow = mesh.receiveShadow = true;
    mesh.userData.own = true;
    return mesh;
  }

  dropTileRoadside(t) {
    for (const o of t.roadside || []) {
      this.scene.remove(o);
      if (o.isInstancedMesh) o.dispose(); else o.geometry.dispose();
    }
    t.roadside = null;
  }

  // The drawn ground at (x, z): on the near tile there (an edge of a road can reach over into
  // the next tile), else on tile t's nearest edge.
  // Whether scene point x, z is on water or sand (or by it), from the near tile's mask.
  wetAt(x, z, t) {
    if (!t.bounds || x < t.bounds.x0 || x >= t.bounds.x1 || z < t.bounds.z0 || z >= t.bounds.z1) {
      const [tx, ty] = this.origin.tileAt(x, z, NEAR_Z), o = this.near.get(`${tx},${ty}`);
      if (!o || !o.bounds) return false;
      t = o;
    }
    const b = t.bounds;
    return wetOrSand(t.sea, (x - b.x0) / (b.x1 - b.x0), (z - b.z0) / (b.z1 - b.z0));
  }

  groundAt(x, z, t) {
    if (x < t.bounds.x0 || x >= t.bounds.x1 || z < t.bounds.z0 || z >= t.bounds.z1) {
      const [tx, ty] = this.origin.tileAt(x, z, NEAR_Z), o = this.near.get(`${tx},${ty}`);
      if (o && o.mesh && o.bounds) t = o;
    }
    return surfaceY(t.mesh.geometry.attributes.position.array, t.bounds, t.segs, x, z);
  }

  dropTileRoads(t) {
    for (const m of t.roads || []) { this.scene.remove(m); m.geometry.dispose(); }
    t.roads = null;
    if (t.cars) { this.scene.remove(t.cars); t.cars.dispose(); t.cars = null; }
    if (t.carsLo) { this.scene.remove(t.carsLo); t.carsLo.dispose(); t.carsLo = null; t.carData = null; }
  }

  // Cars on or off (the setting "cars"): the parked ones and the traffic.
  setCars(on) {
    this.carsOn = !!on;
    for (const t of this.near.values()) if (t.cars) t.cars.visible = t.carsLo.visible = this.carsOn;
    if (this.trafficMesh && !this.carsOn) this.trafficMesh.visible = false;
  }

  // People on or off (the setting "people").
  // The time of day (setting time_of_day, sun.js TIMES): the sun moves at once.
  setTimeOfDay(time) {
    if (time === this.timeOfDay) return;
    this.timeOfDay = time;
    if (this.originLat !== undefined) this.placeSun();
  }

  placeSun() {
    this.sun.copy(sunDirection(this.originLat, new Date(), this.timeOfDay || 'morning'));
    this.sky.material.uniforms.sunPosition.value.copy(this.sun);
    this.sunLighting();
  }

  setPeople(on) {
    this.peopleOn = !!on;
    if (!this.peopleOn && this.peopleMesh) for (const m of Object.values(this.peopleMesh)) m.visible = false;
  }

  // The people on the pavements near the rider (people.js), each frame: walkers move along their
  // stretch with their legs swinging; the rest stand facing the road.
  // Birds (birds.js): FLOCKS flocks wheeling over the land ahead, each set down again ahead once
  // the rider has left it behind; two instanced meshes, the left and right wings, beating about
  // the body's axis. None in rain or snow, in previews or at the lowest quality.
  updateBirds(dt) {
    const g = this.geo, w = weatherLook(this.weather);
    const off = !g || this.preview || !this.q.maxTrees || w.rainFall > 0 || w.snowFall > 0;
    if (off) { if (this.birdMesh) this.birdMesh.forEach((m) => { m.visible = false; }); return; }
    this.birdT = ((this.birdT || 0) + dt) % 86400;
    if (!this.birdMesh) {
      const wing = (s) => new THREE.BufferGeometry().setAttribute('position', new THREE.Float32BufferAttribute(
        [0, 0, -0.25, 0, 0, 0.2, s * SPAN / 2, 0, 0.08], 3));
      const mat = new THREE.MeshBasicMaterial({ color: 0x1d2024, side: THREE.DoubleSide });
      this.birdMesh = [-1, 1].map((s) => {
        const im = new THREE.InstancedMesh(wing(s), mat, 12 * FLOCKS);
        im.frustumCulled = false; this.scene.add(im);
        return im;
      });
    }
    const rp = this.rider.position, yaw = this.lastDir ? this.lastDir.yaw : 0;     // (placeRider's heading)
    const fx = -Math.sin(yaw), fz = -Math.cos(yaw);
    this.flocks ??= [];
    for (let k = 0; k < FLOCKS; k++) {
      let f = this.flocks[k];
      const ahead = f ? (f.cx - rp.x) * fx + (f.cz - rp.z) * fz : 0;
      if (!f || ahead < -250 || Math.hypot(f.cx - rp.x, f.cz - rp.z) > 1200) {
        f = makeFlock((Math.random() * 4294967296) >>> 0);
        const along = 200 + k * 170 + Math.random() * 150, aside = (k % 2 ? -1 : 1) * (50 + Math.random() * 120);
        f.cx = rp.x + fx * along - fz * aside; f.cz = rp.z + fz * along + fx * aside;
        f.ground = null; f.t0 = this.birdT;
        this.flocks[k] = f;
      }
      if (f.ground == null) {          // the ground under it, from the near tile there once it is in
        const [tx, ty] = this.origin.tileAt(f.cx, f.cz, NEAR_Z), o = this.near.get(`${tx},${ty}`);
        if (o && o.mesh && o.bounds) f.ground = surfaceY(o.mesh.geometry.attributes.position.array, o.bounds, o.segs, f.cx, f.cz);
        f.y = f.ground ?? Math.max(f.y ?? -Infinity, rp.y);
      }
    }
    let n = 0;
    for (const f of this.flocks) {
      for (const b of flockAt(f, this.birdT - f.t0)) {
        const roll = 0.25 + 0.6 * b.flap;
        _trafV.set(f.cx + b.x, f.y + f.h + b.y, f.cz + b.z);
        for (const [m, s] of [[this.birdMesh[0], 1], [this.birdMesh[1], -1]]) {
          _trafE.set(0, b.yaw, s * -roll);
          _trafM.compose(_trafV, _trafQt.setFromEuler(_trafE), _trafOne);
          m.setMatrixAt(n, _trafM);
        }
        n++;
      }
    }
    for (const m of this.birdMesh) { m.count = n; m.visible = n > 0; m.instanceMatrix.needsUpdate = true; }
  }

  // Grass tufts beside the road near the rider (grass.js): on the spots of a grid along the road
  // where the near tile's picture shows grass, in its colour; a few times a second as the rider
  // moves. Medium and high quality (with shadows), not in towns, not in previews.
  updateGrass(dt) {
    const g = this.geo;
    const off = !g || this.preview || !(this.q.shadows > 0) || this.grassOn === false;
    if (off) { if (this.grassMesh) this.grassMesh.visible = false; return; }
    this.grassT = (this.grassT || 0) + dt;
    if (this.grassT < 0.4 && this.grassMesh?.visible) return;
    this.grassT = 0;
    if (!this.grassMesh) {
      const c = document.createElement('canvas'); c.width = 128; c.height = 128;
      const x = c.getContext('2d');
      let seed = 5; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
      for (let i = 0; i < 70; i++) {            // blades: tapering, leaning, darker at the base; wide (thin
        // ones would fall under the alpha test once the texture is small on the screen)
        const bx = 12 + rnd() * 104, top = 6 + rnd() * 70, lean = (rnd() - 0.5) * 44, w = 4 + rnd() * 5;
        const gr = x.createLinearGradient(0, 128, 0, top);
        const v = 150 + rnd() * 105;
        gr.addColorStop(0, `rgb(${v * 0.3},${v * 0.3},${v * 0.3})`); gr.addColorStop(1, `rgb(${v},${v},${v * 0.92})`);
        x.fillStyle = gr; x.beginPath();
        x.moveTo(bx - w, 128); x.quadraticCurveTo(bx + lean * 0.4, (128 + top) / 2, bx + lean, top); x.lineTo(bx + w, 128); x.fill();
      }
      const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace;
      tex.generateMipmaps = false; tex.minFilter = THREE.LinearFilter;     // (mipmaps would thin the blades away)
      const pos = [], uv = [], nor = [];
      for (let k = 0; k < 3; k++) {             // three upright quads crossed at 60°, 1 m wide and tall
        const a = k * Math.PI / 3, dx = Math.cos(a) * 0.5, dz = Math.sin(a) * 0.5;
        // each face twice, wound both ways, all lit from above: DoubleSide would turn the back's
        // normal down (unlit, black)
        pos.push(-dx, 0, -dz, dx, 0, dz, dx, 1, dz, -dx, 0, -dz, dx, 1, dz, -dx, 1, -dz);
        pos.push(-dx, 0, -dz, dx, 1, dz, dx, 0, dz, -dx, 0, -dz, -dx, 1, -dz, dx, 1, dz);
        uv.push(0, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0, 1, 0, 0, 1, 1, 1, 0, 0, 0, 0, 1, 1, 1);
        // each side's normal half up, half out of its face: one side of a tuft catches the sun,
        // the other is in its own shade, as blades are (straight up, they were lit as the ground
        // is, the ground's colour, and could not be told from it)
        const nx = Math.sin(a) * 0.8, nz = -Math.cos(a) * 0.8, ny = 0.6;
        for (let v = 0; v < 6; v++) nor.push(nx, ny, nz);
        for (let v = 0; v < 6; v++) nor.push(-nx, ny, -nz);
      }
      const geom = new THREE.BufferGeometry();
      geom.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      geom.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
      geom.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3));
      const mat = new THREE.MeshLambertMaterial({ map: tex, alphaTest: 0.5 });
      // its own shader (the clouds' shadows drift over it, as over the ground): left to the
      // default key, it could share a program another patched Lambert material had compiled, and
      // was not drawn
      mat.onBeforeCompile = (sh) => cloudShadow(sh);
      mat.customProgramCacheKey = () => 'grass-tufts';
      const im = new THREE.InstancedMesh(geom, mat, GRASS.max);
      im.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(GRASS.max * 3), 3);
      im.frustumCulled = false; im.count = 0;
      this.scene.add(im); this.grassMesh = im;
    }
    const im = this.grassMesh, town = this.town, dry = this.dryU ? this.dryU.value : 0;
    const P = _trafP, Q = _trafQ;
    let n = 0;
    for (const c of cellsNear(Math.max(0, this.dist - GRASS.behind), Math.min(g.length, this.dist + GRASS.ahead))) {
      if (n >= GRASS.max) break;
      if (c.along < 0 || c.along > g.length - 1) continue;
      const i = g.index(c.along);
      if (g.bridge[i]) continue;
      const a = g.at(c.along, P), q = g.at(c.along + 1, Q);
      let dx = q.x - a.x, dz = q.z - a.z; const L = Math.hypot(dx, dz) || 1; dx /= L; dz /= L;
      const off = g.half[i] + c.out, X = a.x + dz * c.side * off, Z = a.z - dx * c.side * off;
      if (town?.size && town.has(X, Z)) continue;
      const [tx, ty] = this.origin.tileAt(X, Z, NEAR_Z), t = this.near.get(`${tx},${ty}`);
      if (!t || !t.img || !t.bounds || !t.mesh) continue;
      const b = t.bounds, W = t.img.width;
      // (the picture's pixels, read again when a sharper picture replaces it: read at the new size
      // from the old one's, every spot fell outside it and the grass went)
      if (t.grassImg !== t.img) { t.grassPx = t.img.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, W, W).data; t.grassImg = t.img; }
      const px = Math.min(W - 1, Math.max(0, Math.floor((X - b.x0) * W / (b.x1 - b.x0))));
      const py = Math.min(W - 1, Math.max(0, Math.floor((Z - b.z0) * W / (b.z1 - b.z0))));
      const o = 4 * (py * W + px), R = t.grassPx[o], G = t.grassPx[o + 1], B = t.grassPx[o + 2];
      const gr = grassiness(R, G, B);
      if (gr < 0.3 + 0.5 * c.h) continue;
      const Y = surfaceY(t.mesh.geometry.attributes.position.array, t.bounds, t.segs, X, Z);
      if (!Number.isFinite(Y) || Y < a.y - 3) continue;      // (down a drop: out of sight anyway)
      const size = (0.45 + 0.5 * c.h * (c.out < 6 ? 1 : 0.8)) * (1 - 0.35 * Math.max(0, c.out - 10) / (GRASS.to - 10));    // (smaller toward the band's edge: it fades into the ground)
      _trafE.set(0, c.h * 6.28, 0);
      _trafM.compose(_trafV.set(X, Y - 0.03, Z), _trafQt.setFromEuler(_trafE), _pplS.set(size * 1.3, size, size * 1.3));
      im.setMatrixAt(n, _trafM);
      const [cr, cg, cb] = tuftColour(R, G, B, dry);
      // the tips bleached lighter than the ground they stand on (from above, the picture averages
      // the blades with the shade between them), some tufts paler, some greener
      const lift = (1.6 + 0.5 * c.h) * 2.2, v = hash3(c.i, c.k, 17 * c.side);     // (× 2.2: this sky lights a plain Lambert dimly, as leafShader's × 2.6 makes up for the leaves)
      im.instanceColor.setXYZ(n, cr * lift * (0.95 + 0.1 * v), cg * lift, cb * lift * (0.75 + 0.2 * v));
      n++;
    }
    im.count = n; im.visible = n > 0;
    im.instanceMatrix.needsUpdate = true; im.instanceColor.needsUpdate = true;
  }

  updatePeople(dt) {
    const g = this.geo, list = this.people || [], fans = this.fans || [];
    if (!(list.length || fans.length) || this.peopleOn === false || this.preview) { if (this.peopleMesh) for (const m of Object.values(this.peopleMesh)) m.visible = false; return; }
    this.peopleT = ((this.peopleT || 0) + dt) % 86400;
    // (people.js personMesh: the head and the arms take a tone too, the hair and the hands)
    const MAX = 400, KIT = this.peopleKit ??= (() => {
      const m = personMesh(), plain = paintMaterial(), toned = paintMaterial(true);
      const kit = {};
      for (const [k, n] of [['body', 0], ['head', MAX], ['leg', 0], ['arm', 2 * MAX]]) {
        const g = paintGeometry(m[k]);
        if (n) g.setAttribute('tone', new THREE.InstancedBufferAttribute(new Float32Array(3 * n).fill(1), 3));
        kit[k] = { g, mat: n ? toned : plain };
      }
      return kit;
    })();
    if (!this.peopleMesh) {
      this.peopleMesh = {};
      for (const [k, n] of [['body', MAX], ['head', MAX], ['leg', 2 * MAX], ['arm', 2 * MAX]]) {
        const im = new THREE.InstancedMesh(KIT[k].g, KIT[k].mat, n);
        for (let i = 0; i < n; i++) im.setColorAt(i, _trafC.set(0xffffff));
        im.castShadow = true; im.frustumCulled = false;
        this.scene.add(im); this.peopleMesh[k] = im;
      }
    }
    const { body, head, leg, arm } = this.peopleMesh, t = this.peopleT, hairT = head.geometry.attributes.tone, handT = arm.geometry.attributes.tone, lo = this.dist - 120, hi = this.dist + 450;
    let n = 0;
    const nl = list.length;
    for (let j = 0; j < nl + fans.length; j++) {
      const p = j < nl ? list[j] : fans[j - nl];
      if (n >= MAX) break;
      if (p.fan ? (p.d < lo || p.d > hi) : (p.b < lo || p.a > hi)) continue;
      const { d, dir } = p.fan ? { d: p.d, dir: 0 } : personAt(p, t);
      if (d < lo || d > hi) continue;
      const i = g.index(Math.max(0, Math.min(g.length, d)));
      const w = p.fan ? 0 : (p.side > 0 ? g.pave.left : g.pave.right)[i];
      if (!p.fan && !(w > 0)) continue;
      const a = g.at(d, _trafP), q = g.at(d + 1, _trafQ);
      let dx = q.x - a.x, dz = q.z - a.z; const L = Math.hypot(dx, dz) || 1; dx /= L; dz /= L;
      const nx = -dz * p.side, nz = dx * p.side, off = g.half[i] + (p.fan ? p.off : p.f * w);
      // heading: along the pavement as they walk; standing, toward the road (and a little aside)
      const yaw = dir ? Math.atan2(dx * dir, dz * dir) : Math.atan2(-nx, -nz) + p.turn;
      _trafE.set(0, yaw, 0);
      const [wide, tall] = buildOf(p);
      let y = a.y + 0.12 + KERB;
      if (p.fan) {          // at the road's height, up a bank beside it (once its tile is in), never down a drop
        if (p.gy == null && this.near) {   // (the road's verges and embankments stand over the raw ground)
          const x = a.x + nx * off, z = a.z + nz * off, [tx, ty] = this.origin.tileAt(x, z, NEAR_Z), o = this.near.get(`${tx},${ty}`);
          if (o && o.mesh && o.bounds) p.gy = surfaceY(o.mesh.geometry.attributes.position.array, o.bounds, o.segs, x, z);
        }
        y = a.y + (p.gy != null && Number.isFinite(p.gy) ? Math.max(0, Math.min(1.5, p.gy - a.y)) : 0) + 0.05;
      }
      _trafM.compose(_trafV.set(a.x + nx * off, y, a.z + nz * off), _trafQt.setFromEuler(_trafE), _pplS.set(wide, tall, wide));
      body.setMatrixAt(n, _trafM); head.setMatrixAt(n, _trafM);
      body.setColorAt(n, _trafC.setHex(SHIRTS[p.shirt])); head.setColorAt(n, _trafC.setHex(SKIN[p.skin]));
      _trafC.setHex(HAIRS[hairOf(p)]); hairT.setXYZ(n, _trafC.r, _trafC.g, _trafC.b);
      const swing = dir ? Math.sin(t * p.speed * 2.6 + p.phase) * 0.42 : 0;
      for (const s of [-1, 1]) {
        const k = 2 * n + (s > 0 ? 1 : 0);
        _pplL.makeRotationX(swing * s).setPosition(s * PERSON.legApart, PERSON.hip, 0);
        leg.setMatrixAt(k, _pplM.multiplyMatrices(_trafM, _pplL));
        leg.setColorAt(k, _trafC.setHex(TROUSERS[p.trousers]));
        // the arms swing against the legs, a little out from the sides; a spectator with the
        // rider near waves them over the head (two in three of them)
        const near = p.fan && p.cheer < 4.2 && d - this.dist > -15 && d - this.dist < 70;   // (two in three; the rest watch)
        const wave = near ? Math.sin(t * 7 + p.cheer + s) : 0;
        _pplL.makeRotationFromEuler(near ? _trafE2.set(-2.75 + 0.25 * wave, 0, s * (0.35 + 0.15 * wave)) : _trafE2.set(-swing * s * 0.75, 0, s * 0.06)).setPosition(s * PERSON.armApart, PERSON.shoulder, 0);
        arm.setMatrixAt(k, _pplM.multiplyMatrices(_trafM, _pplL));
        arm.setColorAt(k, _trafC.setHex(SHIRTS[p.shirt]));
        _trafC.setHex(SKIN[p.skin]); handT.setXYZ(k, _trafC.r, _trafC.g, _trafC.b);
      }
      n++;
    }
    for (const [im, k] of [[body, 1], [head, 1], [leg, 2], [arm, 2]]) {
      im.count = n * k; im.visible = n > 0;
      im.instanceMatrix.needsUpdate = true; im.instanceColor.needsUpdate = true;
    }
    hairT.needsUpdate = handT.needsUpdate = true;
  }

  // The cars' one geometry (cars.js carMesh: the saloon, and the other types' vertices beside
  // it) and material, made once (carTypes: each car its type, from its matrix); lo: a plainer body and the
  // glasshouse (34 triangles instead of ~224), for cars further than CAR_FULL_M. The paint
  // takes each car's colour; glass, tyres and lights keep their own (paintMaterial).
  carKitGet() {
    if (!this.carKit) {
      const m = carMesh(), kit = { mat: paintMaterial(), depth: new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking }) };
      for (const k of ['hi', 'lo']) {
        const g = paintGeometry(m[k]);
        m[k].posTypes.forEach((pos, t) => {         // the other body types: their positions and normals
          const o = paintGeometry({ ...m[k], pos });
          g.setAttribute(`pos${t + 1}`, o.attributes.position); g.setAttribute(`nor${t + 1}`, o.attributes.normal);
        });
        kit[k === 'hi' ? 'geo' : 'lo'] = g;
      }
      for (const mat of [kit.mat, kit.depth]) carTypes(mat);
      this.carKit = kit;
    }
    return this.carKit;
  }

  // Oncoming cars (traffic.js) on the road ridden, in the other lane: only when riding alone,
  // since the riders of a group or race spread across the road.
  updateTraffic(dt) {
    const alone = !(this.others && this.others.size) && !(this.racers && this.racers.size);
    if (!this.traffic || !alone || this.preview || this.carsOn === false) { if (this.trafficMesh) this.trafficMesh.visible = false; return; }
    const g = this.geo;
    this.trafficLook ??= new Map();
    const look = (d) => {
      const k = Math.floor(d / 50);
      let v = this.trafficLook.get(k);
      if (!v) {
        const p = g.at(k * 50 + 25, _trafP);
        v = trafficAt(!!this.town?.has(p.x, p.z), g.half[g.index(Math.max(0, Math.min(g.length, k * 50 + 25)))]);
        this.trafficLook.set(k, v);
      }
      return v;
    };
    const road = { gapAt: (d) => look(d).gap, speedAt: (d) => look(d).speed, length: g.length, loop: g.loop };
    const cars = this.traffic.update(dt, this.dist, road);
    const passing = this.passing ? this.passing.update(dt, this.dist, road, this.speed) : [];
    if (!this.trafficMesh) {
      const kit = this.carKitGet();
      this.trafficMesh = new THREE.InstancedMesh(kit.geo, kit.mat, 24);
      this.trafficMesh.castShadow = true; this.trafficMesh.frustumCulled = false; this.trafficMesh.customDepthMaterial = kit.depth;
      for (let i = 0; i < 24; i++) this.trafficMesh.setColorAt(i, _trafC.set(0xffffff));   // (the shader needs them from the start)
      this.scene.add(this.trafficMesh);
    }
    const im = this.trafficMesh, side = -Math.sign(this.lane || 1), mine = Math.abs(this.lane - Math.sign(this.lane) * (this.steerNow || 0));
    let n = 0;
    for (const c of [...cars, ...passing.map((x) => (x.ours = true, x))]) {
      if (n >= 24) break;
      const p = g.at(c.d, _trafP), q = g.at(c.d + 2, _trafQ);
      const dx = q.x - p.x, dz = q.z - p.z, L = Math.hypot(dx, dz) || 1, ux = dx / L, uz = dz / L;
      const half = g.half[g.index(Math.max(0, Math.min(g.length, c.d)))], normal = Math.max(1.3, Math.min(2.6, half / 2));
      // oncoming in the other lane; passing in yours, swung out round the rider (traffic.js)
      const off = c.ours ? -side * passOffset(c.d - this.dist, mine, normal) : normal * side;
      _trafE.set(Math.atan((q.y - p.y) / L) * (c.ours ? -1 : 1), c.ours ? Math.atan2(ux, uz) : Math.atan2(-ux, -uz), 0);
      c.type ??= carTypeOf(Math.random());
      _trafM.compose(_trafV.set(p.x + uz * off, p.y + 0.12, p.z - ux * off), _trafQt.setFromEuler(_trafE), carScale(c.type, _carS));
      im.setMatrixAt(n, _trafM);
      im.setColorAt(n, _trafC.setHex(CAR_COLOURS[c.col % CAR_COLOURS.length]));
      n++;
    }
    im.count = n; im.visible = n > 0;
    im.instanceMatrix.needsUpdate = true;
    if (im.instanceColor) im.instanceColor.needsUpdate = true;
  }

  // Cyclists coming the other way (traffic.js oncoming): the Traffic flow's nearest few, each a
  // low-detail rider from a small pool (its kit kept while it's on the road), facing back down the
  // route in the far lane. Only when riding alone, like the cars; setting `cyclists`.
  setCyclists(on) { this.cyclistsOn = !!on; if (!on) this.hideCyclists(); }

  hideCyclists() {
    for (const o of this.cyclistPool || []) { o.obj.visible = false; o.c = null; }
    if (this.cyclistFlow) this.cyclistFlow.clear();
  }

  updateCyclists(dt) {
    const alone = !(this.others && this.others.size) && !(this.racers && this.racers.size);
    if (!this.cyclistFlow || !this.geo || !alone || this.preview || this.cyclistsOn === false) {
      for (const o of this.cyclistPool || []) o.obj.visible = false;
      return;
    }
    const g = this.geo;
    const theirGrade = (d) => (g.at(d - 10, _trafP).y - g.at(d + 10, _trafQ).y) / 20;
    const flow = this.cyclistFlow.update(dt, this.dist, { gapAt: () => CYCLIST_GAP, speedAt: (d) => oncoming(theirGrade(d)).speed,
      length: g.length, loop: g.loop });
    const near = flow.filter((c) => c.d < this.dist + CYCLISTS_NEAR).slice(0, CYCLISTS_SHOWN);
    this.cyclistPool ??= [];
    for (const o of this.cyclistPool) if (o.c && !near.includes(o.c)) { o.c = null; o.obj.visible = false; }
    for (const c of near) {
      let o = this.cyclistPool.find((x) => x.c === c);
      if (!o) {
        o = this.cyclistPool.find((x) => !x.c);
        if (!o) {
          const obj = makeRider({ detail: 'low' });
          this.scene.add(obj);
          o = { obj, lod: {}, kit: -1, c: null };
          this.cyclistPool.push(o);
        }
        o.c = c; o.dir = null;
        if (o.kit !== c.col) { o.kit = c.col; const [k1, k2] = GROUP_KITS[c.col % GROUP_KITS.length]; o.obj.userData.setLook(kitLook(k1, k2)); }
      }
      const ahead = g.at(c.d - 6), back = g.at(c.d + 6), p = g.at(c.d);
      const fx = back.x - ahead.x, fz = back.z - ahead.z, L = Math.hypot(fx, fz) || 1;   // the route's way, here
      const half = g.half[g.index(Math.max(0, Math.min(g.length, c.d)))];
      const off = -Math.sign(this.lane || 1) * Math.max(1.4, Math.min(half - 0.9, 3.2));
      const at = p.clone(); at.x += (fz / L) * off; at.z -= (fx / L) * off;    // (placeRider's lane, on the far side)
      const yaw = Math.atan2(fx / L, fz / L);                      // facing back down the route
      const gr = theirGrade(c.d), mv = oncoming(gr);
      o.obj.visible = true;
      this.poseRider(o.obj, at, ahead, back, 6, yaw, o, 'dir', dt, mv.speed);
      this.driveRider(o.obj, o.lod, dt, mv.speed, mv.cadence, gr, 3);
    }
  }

  // The parked cars on a near tile (this.cars): one instanced mesh, each car in its colour,
  // standing on the tile's ground and pitched with it.
  makeTileCars(t) {
    const b = t.bounds, mine = (this.cars || []).filter(([x, z]) => x >= b.x0 && x < b.x1 && z >= b.z0 && z < b.z1);
    if (!mine.length) return;
    const kit = this.carKitGet(), n = mine.length;
    const im = new THREE.InstancedMesh(kit.geo, kit.mat, n), lo = new THREE.InstancedMesh(kit.lo, kit.mat, n);
    const d = { n, x: new Float32Array(n), z: new Float32Array(n), m: new Float32Array(16 * n), col: new Float32Array(3 * n), hi: im, lo };
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), e = new THREE.Euler(0, 0, 0, 'YXZ'), p = new THREE.Vector3(), one = new THREE.Vector3(1, 1, 1), c = new THREE.Color();
    mine.forEach(([x, z, yaw, col, ry, slope], i) => {
      let y, pitch;
      if (ry !== undefined) {         // on the ridden road: its surface now (fitted to the ground since)
        const r = this.geo.nearest(x, z, 8);
        y = (r ? r.y : ry) + 0.12; pitch = Math.atan(slope);
      }
      else {
        const fx = Math.sin(yaw) * CAR_LEN / 2, fz = Math.cos(yaw) * CAR_LEN / 2;
        const yf = this.groundAt(x + fx, z + fz, t), yb = this.groundAt(x - fx, z - fz, t);
        y = (yf + yb) / 2 + 0.02; pitch = Math.atan2(yf - yb, CAR_LEN);
      }
      e.set(-pitch, yaw, 0);
      m.compose(p.set(x, y, z), q.setFromEuler(e), carScale(carTypeOf(x * 0.731 + z * 0.217), one));
      im.setMatrixAt(i, m); m.toArray(d.m, 16 * i);
      im.setColorAt(i, c.setHex(CAR_COLOURS[col])); c.toArray(d.col, 3 * i);
      d.x[i] = x; d.z[i] = z;
    });
    lo.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(3 * n), 3);
    // one bounding sphere for both (the counts change with the camera, the sphere needn't)
    im.computeBoundingSphere(); lo.boundingSphere = im.boundingSphere.clone();
    for (const k of [im, lo]) k.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    im.castShadow = true; im.receiveShadow = true; im.customDepthMaterial = lo.customDepthMaterial = kit.depth;
    lo.castShadow = false; lo.receiveShadow = true;      // (far: outside the shadow box anyway)
    lo.count = 0;
    im.visible = lo.visible = this.carsOn !== false;
    this.scene.add(im, lo); t.cars = im; t.carsLo = lo; t.carData = d;
    this.carLodAt = null;      // sorted at the next frame
  }

  nearMaterial(map, sea, fields = fieldTexture(null)) {
    const m = new THREE.MeshLambertMaterial({ map, color: new THREE.Color(1.12, 1.12, 1.1) });
    const detail = this.detail, dry = this.dryU, seaU = { value: sea }, waterT = this.waterT, snowU = this.snowU;
    m.userData.seaU = seaU;     // the mask is swapped when the town's buildings come (retown)
    m.onBeforeCompile = (sh) => {
      cloudShadow(sh);      // the clouds' shadows drift over it
      sh.uniforms.detailMap = { value: detail };
      sh.uniforms.dry = dry;
      sh.uniforms.seaMap = seaU;
      sh.uniforms.fieldMap = { value: fields };
      sh.uniforms.waterT = waterT;
      sh.uniforms.snowLine = snowU;
      sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vW2;\nvarying vec3 vWN2;')
        .replace('#include <project_vertex>', `#include <project_vertex>
          vW2 = (modelMatrix * vec4(transformed, 1.0)).xyz;
          vWN2 = normalize(mat3(modelMatrix) * objectNormal);`);
      sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying vec3 vW2;\nvarying vec3 vWN2;\nuniform sampler2D detailMap;\nuniform float dry;\nuniform sampler2D seaMap;\nuniform sampler2D fieldMap;\nuniform float waterT;\nuniform float snowLine;')
        .replace('#include <map_fragment>', `#include <map_fragment>
          vec2 vWXZ2 = vW2.xz;
          ${SHADE_GLSL}
          ${DRY_GLSL}
          ${ROCK_GLSL}
          float dd = length(vViewPosition);
          float fade = 1.0 - smoothstep(30.0, 260.0, dd);
          float d1 = texture2D(detailMap, vWXZ2 / 7.0).r;
          float d2 = texture2D(detailMap, vWXZ2 / 41.0).r;
          diffuseColor.rgb *= mix(1.0, (d1 * 0.6 + d2 * 0.4) * 1.55 + 0.22, fade * 0.85);
          ${CLOSE_GLSL}
          ${GRADE_GLSL}
          ${FIELD_GLSL}
          ${SNOW_GLSL('vW2.y', 'vWN2.y', 'texture2D(detailMap, vWXZ2 / 113.0).r - 0.47')}
          ${WATER_GLSL(RIPPLE_GLSL, true)}`);
    };
    m.customProgramCacheKey = () => 'near-terrain';
    return m;
  }

  // Distant terrain (far and horizon rings). Discards itself where the next finer ring is
  // loaded, and drops away with the Earth's curvature around the camera.
  farMaterial(map, hole = this.holeU, sea = surfaceTexture(null)) {
    const m = new THREE.MeshLambertMaterial({ map }), dry = this.dryU, snowU = this.snowU;
    m.onBeforeCompile = (sh) => {
      cloudShadow(sh);      // the clouds' shadows drift over it
      sh.uniforms.hole = hole;
      sh.uniforms.dry = dry;
      sh.uniforms.snowLine = snowU;
      sh.uniforms.seaMap = { value: sea };
      sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying vec2 vWXZ;\nvarying float vH;\nvarying float vNY;')
        .replace('#include <begin_vertex>', `#include <begin_vertex>
          vH = (modelMatrix * vec4(transformed, 1.0)).y; vNY = normalize(mat3(modelMatrix) * objectNormal).y;
          { vec2 dc = (modelMatrix * vec4(transformed, 1.0)).xz - cameraPosition.xz;
            transformed.y -= dot(dc, dc) / ${TWO_R.toFixed(1)}; }`)
        .replace('#include <project_vertex>', '#include <project_vertex>\nvWXZ = (modelMatrix * vec4(transformed, 1.0)).xz;');
      sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying vec2 vWXZ;\nvarying float vH;\nvarying float vNY;\nuniform vec4 hole;\nuniform float dry;\nuniform sampler2D seaMap;\nuniform float snowLine;')
        .replace('void main() {', 'void main() {\nif (vWXZ.x > hole.x && vWXZ.x < hole.z && vWXZ.y > hole.y && vWXZ.y < hole.w) discard;')
        .replace('#include <map_fragment>', `#include <map_fragment>\n${DRY_GLSL}\n${GRADE_GLSL}\n${SNOW_GLSL('vH', 'vNY', '0.5 * sin(vWXZ.x / 173.0) * sin(vWXZ.y / 131.0)')}\n${WATER_GLSL('')}`);
    };
    m.customProgramCacheKey = () => 'far-terrain';
    return m;
  }

  // level: 0 near (detailed, road carved, trees), 1 far, 2 horizon
  // finalIz: the imagery zoom the tile should end up with; it is drawn first with `iz` (coarser:
  // a few pictures instead of dozens) and sharpened later (sharpenImagery), nearest tiles first
  async loadTile(store, z, x, y, segs, iz, level, prio = 5, finalIz = iz) {
    const isNear = level === 0;
    const key = `${x},${y}`;
    const t = { z, x, y, dead: false, wantIz: finalIz };
    store.set(key, t);
    this.loading++; this.onProgress(this.loading);
    try {
      const alive = () => !t.dead;
      const surf = loadSurfaceMask(z, x, y, level).catch(() => null);
      const [dem, im] = await Promise.all([loadDem(z, x, y, prio, alive), loadImagery(z, x, y, iz, prio, alive)]);
      // the water and sand, if they come soon after (cached on the server after the first time):
      // the ground doesn't wait for them; a late answer is there when the tile is next loaded
      const ov = await Promise.race([surf, new Promise((r) => setTimeout(() => r(null), 2500))]);
      if (ov && ov !== 'none' && this.onOverture) this.onOverture();
      if (t.dead) return;
      const fk = `${level}:${key}`;
      if (!dem) {   // the elevation didn't come (offline, server or upstream error): try again later
        const f = this.tileFails.get(fk) || { n: 0 };
        f.n++; f.at = performance.now() + retryDelay(f.n) * 1000;
        this.tileFails.set(fk, f);
        if (store.get(key) === t) store.delete(key);
        t.dead = true;
        this.retryAt = Math.min(this.retryAt, f.at);
        return;
      }
      this.tileFails.delete(fk);
      const img = im.canvas;
      const b = this.origin.tileBounds(z, x, y);
      // every level keeps clear of the road: coarse tiles show wherever near ones aren't loaded yet
      t.sea = surfaceMask(dem, ov);
      const geom = terrainGeometry(b, dem, segs, this.geo, [40, 60, 400][level], isNear, t.sea, isNear ? ov?.cliffs : null);
      const tex = new THREE.CanvasTexture(img);
      tex.colorSpace = THREE.SRGBColorSpace;
      tex.anisotropy = this.maxAniso;
      if (isNear) { t.landUse = ov?.landUse || null; t.cover = ov?.cover || null; t.planted = ov?.planted || null; t.cliffs = ov?.cliffs || null; t.shoreMask = t.sea; t.sea = this.withTown(t.sea, b, t.landUse); }
      t.seaTex = t.sea ? surfaceTexture(t.sea) : null;
      const sea = t.seaTex || surfaceTexture(null);
      if (isNear && ov?.fields) t.fieldTex = fieldTexture(ov.fields);
      const mat = isNear ? this.nearMaterial(tex, sea, t.fieldTex || fieldTexture(null)) : this.farMaterial(tex, level === 1 ? this.holeU : this.holeFarU, sea);
      t.mesh = new THREE.Mesh(geom, mat);
      t.tex = tex; t.iz = iz;
      if (t.wantIz > iz) this.retryAt = Math.min(this.retryAt, performance.now());   // to be sharpened: look again now
      if (im.missing) { t.imgMissing = im.missing; t.imgTries = 1; t.imgRetryAt = performance.now() + retryDelay(1) * 1000; this.retryAt = Math.min(this.retryAt, t.imgRetryAt); }
      t.mesh.receiveShadow = isNear;
      if (!isNear) t.mesh.position.y = level === 1 ? -4 : -30;  // coarser rings sit just under the finer ones
      this.scene.add(t.mesh);
      if (isNear) { t.img = img; t.dem = dem; t.bounds = b; t.segs = segs; this.makeTileRoads(t); this.makeTileRoadside(t); this.maybeTrees(t); this.roofColours(t); this.joinCoast(t); this.shoreRocks(t); this.farBuildings(t); }
      if (isNear && this.riderTile) this.tileDetail(t, Math.max(Math.abs(x - this.riderTile[0]), Math.abs(y - this.riderTile[1])) >= 2);
      this.updateHole();
    } finally {
      this.loading--; this.onProgress(this.loading);
    }
  }

  // near tiles still drawn with coarser imagery than they will have (screenshots wait for them)
  get sharpening() {
    let n = 0;
    for (const t of this.near.values()) if (t.mesh && t.wantIz > t.iz) n++;
    return n;
  }

  // The tile's imagery at its final zoom (loadTile drew it coarser first): a new texture of the
  // sharper picture; trees and roof colours are read again from it.
  async sharpenImagery(t, prio) {
    t.sharpening = true;
    const iz = t.wantIz;
    const im = await loadImagery(t.z, t.x, t.y, iz, prio, () => !t.dead);
    t.sharpening = false;
    if (t.dead || !t.mesh) return;
    const n = 2 ** Math.max(0, Math.min(iz, imageryMaxZoom) - t.z), all = Math.max(1, n * n);
    if (im.missing >= all) {   // none came: keep the coarse picture and try again later
      t.sharpenTries = (t.sharpenTries || 0) + 1;
      t.sharpenAt = performance.now() + retryDelay(t.sharpenTries) * 1000;
      this.retryAt = Math.min(this.retryAt, t.sharpenAt);
      return;
    }
    if (im.missing) {          // some did: the rest are fetched again like any missing imagery
      t.imgMissing = im.missing; t.imgTries = 1;
      t.imgRetryAt = performance.now() + retryDelay(1) * 1000;
      this.retryAt = Math.min(this.retryAt, t.imgRetryAt);
    }
    const tex = new THREE.CanvasTexture(im.canvas);   // (a new one: its size changes)
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = this.maxAniso;
    const old = t.tex;
    t.mesh.material.map = tex;
    t.tex = tex; t.iz = iz;
    old?.dispose();
    if (t.img) {               // near tile: trees and roofs are read from the picture
      t.img = im.canvas;
      if (t.trees) { this.dropTrees(t); this.maybeTrees(t); }
      this.roofColours(t, true);
    }
  }

  // Imagery that didn't all come: download it again and swap the texture's picture.
  async refreshImagery(t) {
    t.imgRetryAt = Infinity;   // in flight
    const im = await loadImagery(t.z, t.x, t.y, t.iz, 6, () => !t.dead);
    if (t.dead) return;
    if (im.missing < t.imgMissing) {
      t.tex.image = im.canvas; t.tex.needsUpdate = true;
      if (t.img) {             // near tile: trees are read from the picture
        t.img = im.canvas;
        if (t.trees && !t.trees.length) { t.trees = null; this.maybeTrees(t); }
        this.roofColours(t, true);
      }
      t.imgMissing = im.missing;
    }
    if (t.imgMissing) {
      t.imgRetryAt = performance.now() + retryDelay(++t.imgTries) * 1000;
      this.retryAt = Math.min(this.retryAt, t.imgRetryAt);
    }
  }

  maybeTrees(t) {
    if (t.trees || !t.img || !this.riderTile) return;
    const [cx, cy] = this.riderTile;
    if (Math.abs(t.x - cx) > this.q.treeRadius || Math.abs(t.y - cy) > this.q.treeRadius) return;
    t.trees = this.makeTrees(t);
    for (const m of t.trees) this.scene.add(m);
    this.treeLodAt = null;   // sort the new trees into near and far at the next frame
  }

  // Tree meshes and their instance buffers go; the shared geometries and materials stay.
  dropTrees(t) {
    if (t.trees) for (const m of t.trees) { this.scene.remove(m); m.dispose(); }
    t.trees = null; t.treeData = null; t.bushData = null;
  }

  // Geometries and materials every tile's trees share (made once, never disposed with a tile).
  treeKit() {
    if (!this.treeMats) {
      // a leaf crown's: thinner at the top, where its own limbs (thin) carry on, flared at the foot
      const leafTrunkG = new THREE.CylinderGeometry(0.08, 0.3, 1, 7, 4, true).translate(0, 0.5, 0);
      { const P = leafTrunkG.attributes.position; for (let i = 0; i < P.count; i++) if (P.getY(i) < 0.01) { P.setX(i, P.getX(i) * 1.35); P.setZ(i, P.getZ(i) * 1.35); } }
      leafTrunkG.setAttribute('color', new THREE.BufferAttribute(stockingColours(leafTrunkG.attributes.position), 3));
      this.treeMats = { leafTrunkG };
    }
    return this.treeMats;
  }

  // Pines and firs in the hills, but a town's trees are broadleaf: where the region's trees
  // are conifers, the ones within a town (townCells: near the map's buildings and lamps).
  townTrees() { return this.treeKind === 'conifer' && this.town?.size > 0; }

  makeTrees(t) {
    const { img, bounds: b } = t;
    const inTown = this.townTrees() ? this.town : null;
    let townSpots = [];
    t.treesInTown = !!inTown;
    const W = img.width;
    const px = img.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, W, W).data;
    const w = b.x1 - b.x0, h = b.z1 - b.z0;
    const step = 11, max = this.q.maxTrees;
    const ground = t.mesh.geometry.attributes.position.array;
    // every forest spot first, then at most max of them (pickTrees: the nearest the road first);
    // how far the road is is asked once per 20 m cell (from its centre), not for every spot
    let spots = [];
    // (a 40 m cell with no road in sight skips its four 20 m cells' questions)
    const roadCell = new Map(), farCell = new Map(), CELL = 20;
    const roadDist = (X, Z) => {
      const fx = Math.floor(X / (2 * CELL)), fz = Math.floor(Z / (2 * CELL)), fk = fx * 100003 + fz;
      let any = farCell.get(fk);
      if (any === undefined) {
        any = !!this.geo.nearest((fx + 0.5) * 2 * CELL, (fz + 0.5) * 2 * CELL, TREES_NEAR_M + 2 * CELL * 0.71);
        farCell.set(fk, any);
      }
      if (!any) return Infinity;
      const cx = Math.floor(X / CELL), cz = Math.floor(Z / CELL), key = cx * 100003 + cz;
      let v = roadCell.get(key);
      if (v === undefined) {
        const r = this.geo.nearest((cx + 0.5) * CELL, (cz + 0.5) * CELL, TREES_NEAR_M + CELL * 0.71);
        v = r ? r.dist : Infinity;
        roadCell.set(key, v);
      }
      return v;
    };
    const bushes = this.q.maxBushes ? this.bushSpots(t, px, roadDist) : [];
    for (let zz = b.z0; zz < b.z1; zz += step) {
      for (let xx = b.x0; xx < b.x1; xx += step) {
        const X = xx + (Math.random() - 0.5) * step, Z = zz + (Math.random() - 0.5) * step;
        const u = (X - b.x0) / w, v = (Z - b.z0) / h;
        if (u < 0 || u >= 1 || v < 0 || v >= 1) continue;
        const k = (Math.floor(v * W) * W + Math.floor(u * W)) * 4;
        const r = px[k], g = px[k + 1], bl = px[k + 2];
        const lum = 0.3 * r + 0.59 * g + 0.11 * bl;
        // forest canopy in imagery: darkish, green-dominant (and not the sea, which can look so);
        // the map's woods: any but bare, bright ground; its fields, lawns and plantations: none
        const cv = coverAt(t.cover, u, v);
        const canopy = lum < 95 && g >= r * 0.98 && g >= bl * 0.95 && g - bl > 4;
        if (!(canopy || (cv[0] > 200 && lum < 130 && Math.random() < 0.7))) continue;
        if (cv[0] < 200 && (cv[1] > 200 || cv[2] > 200)) continue;
        if (wetOrSand(t.sea, u, v) || townAt(t.sea, u, v) > TOWN_MIN) continue;   // (in a town: mostly shadows)
        const road = roadDist(X, Z);   // a cell far from the road needn't ask exactly how far it is
        const rd = road < 12 + CELL ? this.geo.nearest(X, Z, 12) : null;   // keep off the road (at its real width)
        if (rd && rd.dist < rd.half + 7) continue;
        if (this.sideRoads && this.sideRoads.edgeDist(X, Z, 8) < 3) continue;   // nor on the other roads
        if (this.railCells && this.nearRail(X, Z, 7)) continue;                 // nor on a railway
        const s = [X, 0, Z, lum]; s.road = road;
        if (cv[0] > 60 && cv[0] < 170) s.scrub = true;      // the map's scrub: shrubs, not trees
        s.sea = seaDistance(t.sea, u, v, w / 256);
        const sc = seaCover(s.sea, cv[0] > 200, Math.random());     // open coasts: scrub, not woods
        if (!sc) continue;
        if (sc === 'shrub') s.scrub = true;
        (inTown && inTown.has(X, Z) ? townSpots : spots).push(s);
      }
    }
    // the town's trees: broadleaf, always with a trunk and the full crown (so few: a quarter of the
    // budget, the ones by the road first); the town's other trees stand with the forest's
    if (townSpots.length) {
      const keep = new Set(pickTrees(townSpots.slice(), Math.floor(max / 4)));
      for (const s of townSpots) if (!keep.has(s)) spots.push(s);
      townSpots = [...keep];
    }
    spots = pickTrees(spots, max);
    // stand on the drawn ground: carved toward the road bed near the road, not the raw DEM
    for (const s of spots) s[1] = surfaceY(ground, b, t.segs, s[0], s[2]);
    const town = townSpots.length ? this.mappedTrees(townSpots.map(([X, , Z]) => [X, Z, 0, 0]), t) : [];
    if (bushes.length) town.push(this.bushMesh(t, bushes, ground));
    town.push(...this.plantations(t, roadDist, ground));
    if (!spots.length) return town;
    this.treeKit();
    // each tree's kind from the region's mix at its altitude; one group of meshes per crown shape
    // (the cone or the lumpy crown), so a tile has at most two whatever the mix
    // by the sea (trees.js seaKind): scrub in the wind and spray; shorter trees to 200 m
    const kinds = spots.map((s) => {
      if (s.scrub) return 'shrub';
      const k = pickKind(treeMix(this.treeRegion, s[1]), Math.random());
      return seaKind(k, s.sea, Math.random());
    });
    for (const s of spots) if (s.sea < 200) s.windK = 0.55 + 0.45 * Math.max(0, s.sea - 60) / 140;
    t.treeData = [];
    const meshes = [];
    // the cones; the evergreen crowns; the deciduous ones (bare in winter: their own material)
    // (and a group of its own for each kind with a leaf crown: tree-models.js)
    const groups = new Map();
    kinds.forEach((k, i) => {
      const key = LEAFY.has(k) ? k : CONE.has(k) ? 'conifer' : 'eucalypt';     // (a kind without a model of its own: the nearest)
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(i);
    });
    for (const [key, idx] of groups) {
      const k0 = kinds[idx[0]];
      const g = this.treeGroup(idx.map((i) => spots[i]), idx.map((i) => kinds[i]), CONE.has(k0), DECIDUOUS.has(k0), key);
      t.treeData.push(g); meshes.push(...g.meshes);
    }
    return [...meshes, ...town];      // updateTreeLod sorts each group's meshes
  }

  // Orchards (orange, olive, almond trees) and vineyards near the road, in rows along the
  // field's longest side: trees 4.5 m apart in rows 6 m apart, vines 1.5 m apart in rows 2.6 m
  // apart. Kept off the roads.
  plantations(t, roadDist, ground) {
    if (!t.planted?.length || !this.q.maxTrees) return [];
    const b = t.bounds, sx = (b.x1 - b.x0) / 256, sz = (b.z1 - b.z0) / 256;
    const trees = [], vines = [];
    for (const [kind, rings] of t.planted) {
      const orchard = kind === 'orchard', near = orchard ? 140 : 70;
      const R = rings.map((r) => { const o = []; for (let i = 0; i < r.length; i += 2) o.push([b.x0 + r[i] * sx, b.z0 + r[i + 1] * sz]); return o; });
      let ang = 0, best = 0;            // the rows run along the outline's longest side
      const o = R[0];
      for (let i = 0; i < o.length; i++) {
        const [x0, z0] = o[i], [x1, z1] = o[(i + 1) % o.length], L = Math.hypot(x1 - x0, z1 - z0);
        if (L > best) { best = L; ang = Math.atan2(z1 - z0, x1 - x0); }
      }
      const ca = Math.cos(ang), sa = Math.sin(ang);
      let u0 = Infinity, u1 = -Infinity, v0 = Infinity, v1 = -Infinity;
      for (const [x, z] of o) { const u = x * ca + z * sa, v = -x * sa + z * ca; u0 = Math.min(u0, u); u1 = Math.max(u1, u); v0 = Math.min(v0, v); v1 = Math.max(v1, v); }
      const du = orchard ? 4.5 : 1.5, dv = orchard ? 6 : 2.6, list = orchard ? trees : vines;
      if ((u1 - u0) * (v1 - v0) / (du * dv) > 60000) continue;      // (a huge one: not row by row)
      for (let v = v0 + dv / 2; v < v1; v += dv) {
        for (let u = u0 + du / 2; u < u1; u += du) {
          const X = u * ca - v * sa, Z = u * sa + v * ca;
          if (X < b.x0 || X >= b.x1 || Z < b.z0 || Z >= b.z1) continue;
          if (roadDist(X, Z) > near + 20 || !inRings(R, X, Z)) continue;
          const rd = this.geo.nearest(X, Z, near);
          if (!rd || rd.dist < rd.half + 4) continue;
          if (this.sideRoads && this.sideRoads.edgeDist(X, Z, 6) < 2) continue;
          if (this.railCells && this.nearRail(X, Z, 6)) continue;
          list.push([X, Z, rd.dist]);
        }
      }
    }
    const out = [];
    const cap = (list, n) => (list.length > n ? list.sort((p, q) => p[2] - q[2]).slice(0, n) : list);
    const tr = cap(trees, Math.min(2500, this.q.maxTrees));
    if (tr.length) out.push(...this.mappedTrees(tr.map(([X, Z]) => [X, Z, 3 + Math.random() * 1.2, 0]), t));
    const vn = cap(vines, 3000);
    if (vn.length) {
      this.treeKit();
      const n = vn.length, m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(), p = new THREE.Vector3();
      const col = new THREE.Color(), up = new THREE.Vector3(0, 1, 0);
      const sk = this.leafKit('shrub');     // (leafy mounds, as the bushes)
      const mesh = new THREE.InstancedMesh(sk.lo, sk.mat, n);
      mesh.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(3 * n), 3);
      vn.forEach(([X, Z], i) => {
        const Y = surfaceY(ground, b, t.segs, X, Z);
        q.setFromAxisAngle(up, Math.random() * 6.28);
        m.compose(p.set(X, Y + 0.5, Z), q, s.set(0.65, 0.75, 0.65));
        mesh.setMatrixAt(i, m);
        mesh.setColorAt(i, col.setHSL(0.2 + Math.random() * 0.04, 0.45, 0.26 + Math.random() * 0.06));
      });
      mesh.computeBoundingSphere();
      mesh.receiveShadow = true;
      out.push(mesh);
    }
    return out;
  }

  // Bushes by the road: where the imagery is green but lighter than canopy (scrub, a forest's
  // edge, a hedge), 3–50 m off the road's edge, on a 5 m grid, the nearest the road first.
  bushSpots(t, px, roadDist) {
    const { bounds: b } = t, W = t.img.width, w = b.x1 - b.x0, h = b.z1 - b.z0;
    const step = 5, out = [], [inner, outer] = BUSH_BAND;
    for (let zz = b.z0; zz < b.z1; zz += step) {
      for (let xx = b.x0; xx < b.x1; xx += step) {
        const X = xx + (Math.random() - 0.5) * step, Z = zz + (Math.random() - 0.5) * step;
        const road = roadDist(X, Z);           // from the 20 m cell's centre
        if (road > outer + 25) continue;
        const u = (X - b.x0) / w, v = (Z - b.z0) / h;
        if (u < 0 || u >= 1 || v < 0 || v >= 1) continue;
        const k = (Math.floor(v * W) * W + Math.floor(u * W)) * 4;
        const r = px[k], g = px[k + 1], bl = px[k + 2], lum = 0.3 * r + 0.59 * g + 0.11 * bl;
        if (!(lum >= 45 && lum < 140 && g >= r * 0.95 && g > bl + 6)) continue;   // greenish, not bare
        if (wetOrSand(t.sea, u, v) || townAt(t.sea, u, v) > TOWN_MIN) continue;
        const cv = coverAt(t.cover, u, v);
        if (cv[1] > 200 || cv[2] > 200) continue;      // a field, a lawn, a plantation: not scrub
        // the cell's distance is within ~14 m of the spot's: only near the band's edges ask exactly
        let edge = road - 4;
        if (road < inner + 22 || road > outer - 10) {
          const rd = this.geo.nearest(X, Z, outer + 10);
          if (!rd) continue;
          edge = rd.dist - rd.half;
        }
        if (edge < inner || edge > outer) continue;
        if (this.sideRoads && this.sideRoads.edgeDist(X, Z, 6) < 2.5) continue;
        if (this.railCells && this.nearRail(X, Z, 6)) continue;
        if (this.town?.has(X, Z)) continue;    // a town's lawns and yards: not wild scrub (and the houses)
        const s = [X, 0, Z, lum / 255]; s.road = edge;
        out.push(s);
      }
    }
    return pickTrees(out, this.q.maxBushes, Math.random, 10);
  }

  // One instanced mesh of a tile's bushes: the low-poly lumpy crown, squat, set into the ground.
  bushMesh(t, spots, ground) {
    this.treeKit();
    const n = spots.length, m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(), p = new THREE.Vector3();
    const col = new THREE.Color(), up = new THREE.Vector3(0, 1, 0);
    // the scrub's far leaf crown: a leafy mound of 24 triangles (the solid crown's were 40)
    const sk = this.leafKit('shrub');
    const mesh = new THREE.InstancedMesh(sk.lo, sk.mat, n);
    mesh.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(3 * n), 3);
    const data = { x: new Float32Array(n), z: new Float32Array(n), mesh };
    spots.forEach(([X, , Z, lum], i) => {
      const sh = bushShape(this.treeRegion), Y = surfaceY(ground, t.bounds, t.segs, X, Z);
      q.setFromAxisAngle(up, Math.random() * 6.28);
      m.compose(p.set(X, Y + sh.ry * 0.55, Z), q, s.set(sh.rx, sh.ry, sh.rx));
      mesh.setMatrixAt(i, m);
      mesh.setColorAt(i, col.setHSL(sh.hsl[0], sh.hsl[1], sh.hsl[2] + (lum - 0.3) * 0.15));
      data.x[i] = X; data.z[i] = Z;
    });
    mesh.computeBoundingSphere();
    mesh.receiveShadow = true;
    t.bushData = data;
    return mesh;
  }

  // A tile's trees of one crown shape: every tree's place, trunk and crown matrices and colour
  // (updateTreeLod copies them into the meshes: near ones get a trunk and the full crown, far
  // ones the low-poly crown).
  treeGroup(spots, kinds, cone, bare, model) {
    const n = spots.length, kit = this.treeMats;
    const d = { n, x: new Float32Array(n), y: new Float32Array(n), z: new Float32Array(n),
      trunk: new Float32Array(16 * n), crown: new Float32Array(16 * n), col: new Float32Array(3 * n) };
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), s = new THREE.Vector3(), p = new THREE.Vector3(), col = new THREE.Color(), up = new THREE.Vector3(0, 1, 0);
    const qt = new THREE.Quaternion(), ax = new THREE.Vector3();
    spots.forEach(([X, Y, Z, lum], i) => {
      d.x[i] = X; d.y[i] = Y; d.z[i] = Z;
      const sh = treeShape(kinds[i]);
      const wk = spots[i].windK;
      if (wk && kinds[i] !== 'pine' && !CONE.has(kinds[i])) { sh.hgt *= wk; sh.rx *= 0.5 + wk * 0.5; sh.ry *= wk; }
      q.setFromAxisAngle(up, Math.random() * 6.28);
      // a leaf crown's trunk: its kind's girth, and a lean the crown follows
      const tp = trunkPose(kinds[i], sh.hgt);
      const lx = Math.cos(tp.dir), lz = Math.sin(tp.dir), th = sh.hgt * sh.trunk;
      qt.setFromAxisAngle(ax.set(lz, 0, -lx), tp.lean).multiply(q);
      m.compose(p.set(X, Y - 0.5, Z), qt, s.set(tp.girth, th, tp.girth)).toArray(d.trunk, 16 * i);
      const off = Math.sin(tp.lean) * th;
      if (cone) m.compose(p.set(X + lx * off, Y + sh.hgt * sh.base, Z + lz * off), q, s.set(sh.rx, sh.ry, sh.rx));
      else m.compose(p.set(X + lx * off, Y + sh.hgt * sh.at, Z + lz * off), q, s.set(sh.rx, sh.ry, sh.rx));
      m.toArray(d.crown, 16 * i);
      // the kind's colour, lighter where the imagery under the tree is
      col.setHSL(sh.hsl[0], sh.hsl[1], sh.hsl[2] + lum * sh.lumK).toArray(d.col, 3 * i);
    });
    return this.treeLodMeshes(d, cone, bare, model);
  }

  // A kind with a leaf crown: its three details, the leaf material (the solid crowns' snow, sway
  // and cloud shadows, then leafShader), a depth material with the leaves' gaps for the shadows,
  // and its bark. Made once a kind.
  leafKit(model) {
    this.leafKits ??= {};
    if (this.leafKits[model]) return this.leafKits[model];
    const map = leafAtlas();
    // two materials: evergreen leaves, and leaves that fall in winter (this.leafU)
    const leafMat = (falls) => {
      const m = snowyCrown(new THREE.MeshLambertMaterial({ map, alphaTest: 0.5, side: THREE.DoubleSide, vertexColors: true }), this.snowU, this.treeSnowU);
      const before = m.onBeforeCompile;
      m.onBeforeCompile = (sh) => { before(sh); leafShader(sh, falls ? this.leafU : null); };
      m.customProgramCacheKey = () => (falls ? 'leaf-crown-falls' : 'leaf-crown');
      return m;
    };
    this.leafMats ??= { ever: leafMat(false), falls: leafMat(true) };
    const depth = (falls) => {
      const m = new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking, map, alphaTest: 0.5, side: THREE.DoubleSide });
      if (falls) { m.onBeforeCompile = (sh) => leafFall(sh, this.leafU, true); m.customProgramCacheKey = () => 'leaf-depth-falls'; }
      return m;
    };
    this.leafDepths ??= { ever: depth(false), falls: depth(true) };
    const f = LEAFY_MODELS[model];
    this.leafKits[model] = { hi: f('hi'), mid: f('mid'), lo: f('lo'), mat: this.leafMats[DECIDUOUS.has(model) ? 'falls' : 'ever'], depth: this.leafDepths[DECIDUOUS.has(model) ? 'falls' : 'ever'],
      // (the bark's colour is the picture's; a eucalypt's lower trunk in its rough "stocking")
      trunk: new THREE.MeshLambertMaterial({ map: barkTexture(model), vertexColors: model === 'eucalypt' }) };
    return this.leafKits[model];
  }

  // A group's meshes, filled by updateTreeLod by distance from the camera: the trunks and the
  // full crowns near, the coarser crowns (with trunks) further, the low-poly crowns beyond.
  // d: { n, x, y, z, trunk (matrices), crown (matrices), col }.
  // model: a kind with a leaf crown (tree-models.js), or null for the solid crowns.
  treeLodMeshes(d, cone, bare, model) {
    const kit = this.treeKit(), n = d.n, lk = this.leafKit(model);
    // (a leaf crown has its limbs: they are what is left in winter)
    const trunks = new THREE.InstancedMesh(kit.leafTrunkG, lk.trunk, n);
    const hi = new THREE.InstancedMesh(lk.hi, lk.mat, n), lo = new THREE.InstancedMesh(lk.lo, lk.mat, n);
    const mid = new THREE.InstancedMesh(lk.mid, lk.mat, n);
    for (const c of [hi, mid]) c.customDepthMaterial = lk.depth;     // shadows with the leaves' gaps
    for (const c of [hi, mid, lo]) c.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(3 * n), 3);
    // one bounding sphere for the group (the counts change, the sphere needn't)
    lo.instanceMatrix.array.set(d.crown); lo.computeBoundingSphere();
    const sph = lo.boundingSphere.clone(); sph.radius += 40;
    for (const c of [trunks, hi, mid, lo]) { c.boundingSphere = sph.clone(); c.count = 0; c.instanceMatrix.setUsage(THREE.DynamicDrawUsage); }
    trunks.castShadow = true;
    hi.castShadow = mid.castShadow = !bare || this.leafU.value < 0.5;   // (bare twigs: only the trunk's shadow; far crowns are outside the shadow box anyway)
    // near crowns shade themselves: the outer leaves the inner, as in photos (unshaded, a crown
    // was lit alike through and through, flat)
    hi.receiveShadow = mid.receiveShadow = true;
    lo.castShadow = false;
    d.meshes = [trunks, hi, lo, mid];
    this.treeLodAt = null;     // sorted at the next frame
    return d;
  }

  // The OSM road widths re-carved a tile: stand its trees on the new ground.
  restandTrees(t) {
    const ground = t.mesh.geometry.attributes.position.array;
    if (t.bushData) this.restandBushes(t, ground);
    if (!t.treeData) return;
    for (const d of t.treeData) for (let i = 0; i < d.n; i++) {
      const dy = surfaceY(ground, t.bounds, t.segs, d.x[i], d.z[i]) - d.y[i];
      d.y[i] += dy; d.trunk[16 * i + 13] += dy; d.crown[16 * i + 13] += dy;
    }
    this.treeLodAt = null;
  }

  // Bushes follow the ground too (their height and squat kept), and none stand on a side road.
  restandBushes(t, ground) {
    const { x, z, mesh } = t.bushData, m = new THREE.Matrix4(), side = this.sideRoads;
    for (let i = 0; i < mesh.count; i++) {
      mesh.getMatrixAt(i, m);
      if (side && side.edgeDist(x[i], z[i], 6) < 2.5) m.makeScale(0, 0, 0);
      else m.elements[13] += surfaceY(ground, t.bounds, t.segs, x[i], z[i]) - (m.elements[13] - m.elements[5] * 0.55);
      mesh.setMatrixAt(i, m);
    }
    mesh.instanceMatrix.needsUpdate = true;
    mesh.computeBoundingSphere();   // moved: cull by where they stand now
  }

  // Trees made before the side roads came: the ones standing on a side road go (the others stay put).
  clearSideRoadTrees(t) {
    const side = this.sideRoads;
    if (t.bushData && side) this.restandBushes(t, t.mesh.geometry.attributes.position.array);
    if (!t.treeData || !side) return;
    for (const d of t.treeData) {
      let k = 0;
      for (let i = 0; i < d.n; i++) {
        if (side.edgeDist(d.x[i], d.z[i], 8) < 3) continue;
        if (k !== i) {
          d.x[k] = d.x[i]; d.y[k] = d.y[i]; d.z[k] = d.z[i];
          d.trunk.copyWithin(16 * k, 16 * i, 16 * i + 16); d.crown.copyWithin(16 * k, 16 * i, 16 * i + 16);
          d.col.copyWithin(3 * k, 3 * i, 3 * i + 3);
        }
        k++;
    }
    if (k !== d.n) { d.n = k; this.treeLodAt = null; }
    }
  }

  // Trees by distance from the camera: a trunk and the full crown near (at most treeHiMax of
  // them), the low-poly crown further, every other tree past treeThinM. Re-sorted when the
  // camera has moved 20 m.
  updateTreeLod() {
    const c = this.camera.position;
    if (this.treeLodAt && (c.x - this.treeLodAt.x) ** 2 + (c.z - this.treeLodAt.z) ** 2 < 400) return;
    (this.treeLodAt ??= new THREE.Vector3()).copy(c);
    const L = { ...TREE_LOD, ...this.q };
    this.treeHiR ??= L.treeHiM;
    const hiR2 = this.treeHiR ** 2, thinR2 = L.treeThinM ** 2, fullR2 = Math.min(L.treeFullM, this.treeHiR) ** 2;
    let hiTotal = 0;
    for (const t of this.near.values()) {
      // the forest's groups, and the mapped trees' (street and park trees: roadside or town);
      // a mapped group is forgotten once its meshes have left the scene
      if (t.mappedLod) t.mappedLod = t.mappedLod.filter((d) => d.meshes[0].parent || !d.shown);
      const groups = [...(t.trees && t.treeData || []), ...(t.mappedLod || [])];
      for (const d of groups) {
        const [trunks, hi, lo, mid] = d.meshes;
        if (!trunks.visible || !trunks.parent) continue;
        d.shown = true;
        const tm = trunks.instanceMatrix.array, hm = hi.instanceMatrix.array, lm = lo.instanceMatrix.array, mm = mid.instanceMatrix.array;
        const hc = hi.instanceColor.array, lc = lo.instanceColor.array, mc = mid.instanceColor.array;
        let nt = 0, nh = 0, nm = 0, nl = 0;
        for (let i = 0; i < d.n; i++) {
          const dx = d.x[i] - c.x, dz = d.z[i] - c.z, r2 = dx * dx + dz * dz;
          if (r2 < hiR2) {
            tm.set(d.trunk.subarray(16 * i, 16 * i + 16), 16 * nt); nt++;
            if (r2 < fullR2) {
              hm.set(d.crown.subarray(16 * i, 16 * i + 16), 16 * nh);
              hc.set(d.col.subarray(3 * i, 3 * i + 3), 3 * nh); nh++;
            } else {
              mm.set(d.crown.subarray(16 * i, 16 * i + 16), 16 * nm);
              mc.set(d.col.subarray(3 * i, 3 * i + 3), 3 * nm); nm++;
            }
          } else if (r2 < thinR2 || !(i & 1)) {
            lm.set(d.crown.subarray(16 * i, 16 * i + 16), 16 * nl);
            lc.set(d.col.subarray(3 * i, 3 * i + 3), 3 * nl); nl++;
          }
        }
        trunks.count = nt; hi.count = nh; mid.count = nm; lo.count = nl;
        for (const [a, k, len] of [[trunks.instanceMatrix, nt, 16], [hi.instanceMatrix, nh, 16], [hi.instanceColor, nh, 3],
                                   [mid.instanceMatrix, nm, 16], [mid.instanceColor, nm, 3], [lo.instanceMatrix, nl, 16], [lo.instanceColor, nl, 3]]) {
          a.clearUpdateRanges(); a.addUpdateRange(0, Math.max(1, k) * len); a.needsUpdate = true;
        }
        hiTotal += nt;
      }
    }
    // keep the full crowns within budget: pull the distance in when over, let it grow back
    this.treeHiR = hiTotal > L.treeHiMax ? Math.max(60, this.treeHiR * 0.8) : Math.min(L.treeHiM, this.treeHiR * 1.1);
  }

  // Parked cars by distance from the camera: whole within CAR_FULL_M, the body and cabin beyond.
  // Re-sorted when the camera has moved 20 m.
  updateCarLod() {
    const c = this.camera.position;
    if (this.carLodAt && (c.x - this.carLodAt.x) ** 2 + (c.z - this.carLodAt.z) ** 2 < 400) return;
    (this.carLodAt ??= new THREE.Vector3()).copy(c);
    const full2 = CAR_FULL_M ** 2;
    for (const t of this.near.values()) {
      const d = t.carData;
      if (!d) continue;
      const hm = d.hi.instanceMatrix.array, lm = d.lo.instanceMatrix.array, hc = d.hi.instanceColor.array, lc = d.lo.instanceColor.array;
      let nh = 0, nl = 0;
      for (let i = 0; i < d.n; i++) {
        const dx = d.x[i] - c.x, dz = d.z[i] - c.z, src = d.m.subarray(16 * i, 16 * i + 16), col = d.col.subarray(3 * i, 3 * i + 3);
        if (dx * dx + dz * dz < full2) { hm.set(src, 16 * nh); hc.set(col, 3 * nh); nh++; }
        else { lm.set(src, 16 * nl); lc.set(col, 3 * nl); nl++; }
      }
      d.hi.count = nh; d.lo.count = nl;
      for (const [a, k, len] of [[d.hi.instanceMatrix, nh, 16], [d.hi.instanceColor, nh, 3], [d.lo.instanceMatrix, nl, 16], [d.lo.instanceColor, nl, 3]]) {
        a.clearUpdateRanges(); a.addUpdateRange(0, Math.max(1, k) * len); a.needsUpdate = true;
      }
    }
  }

  // A near tile two rings or more from the rider (1.8-2.4 km on) is drawn with the coarser
  // triangles of terrain-lod.js where they keep to the ground; back to the fine ones when the
  // rider comes near. Only the draw range changes.
  tileDetail(t, coarse) {
    t.coarse = coarse;
    const g = t.mesh?.geometry, u = g?.userData;
    if (!u?.fineN) return;
    if (!coarse) { g.setDrawRange(0, u.fineN); return; }
    const pos = g.attributes.position;
    if (u.coarseV !== pos.version) {
      const a = g.index.array, c = coarseTerrainIndex(pos.array, t.segs, this.roadBlocks(t));
      a.set(c, u.fineN);
      a.copyWithin(u.fineN + c.length, u.gridN, u.fineN);     // and the skirts
      u.coarseN = c.length + u.fineN - u.gridN; u.coarseV = pos.version;
      g.index.needsUpdate = true;
    }
    g.setDrawRange(u.fineN, u.coarseN);
  }

  // Which 2×2 blocks of a tile's grid a road crosses or passes near (the ridden road within 40 m
  // of a block's centre, a side road within 25 m): there coarser ground must keep strictly under
  // the road (terrain-lod.js).
  roadBlocks(t) {
    const B = t.segs / 2, b = t.bounds, out = new Uint8Array(B * B), side = this.sideRoads;
    for (let by = 0; by < B; by++) for (let bx = 0; bx < B; bx++) {
      const X = b.x0 + (2 * bx + 1) / t.segs * (b.x1 - b.x0), Z = b.z0 + (2 * by + 1) / t.segs * (b.z1 - b.z0);
      if (this.geo.nearest(X, Z, 40) || (side && side.edgeDist(X, Z, 25) < 25)) out[by * B + bx] = 1;
    }
    return out;
  }

  // Cut a hole in a coarse ring where the finer ring around the rider is fully loaded.
  updateHole() {
    if (this.riderTile) this.cutHole(this.near, NEAR_Z, this.q.nearRadius, this.riderTile, this.holeU, 1);
    if (this.farTile) this.cutHole(this.far, FAR_Z, this.q.farRadius, this.farTile, this.holeFarU, 40);
  }

  cutHole(store, z, radius, [cx, cy], u, inset) {
    for (let r = radius; r >= 0; r--) {
      let ok = true;
      for (let j = -r; j <= r && ok; j++) for (let i = -r; i <= r && ok; i++) {
        const t = store.get(`${cx + i},${cy + j}`);
        if (!t || !t.mesh) ok = false;
      }
      if (ok) {
        const a = this.origin.tileBounds(z, cx - r, cy - r), b = this.origin.tileBounds(z, cx + r, cy + r);
        u.value.set(a.x0 + inset, a.z0 + inset, b.x1 - inset, b.z1 - inset);
        return;
      }
    }
    u.value.set(0, 0, 0, 0);
  }

  updateTiles(force = false) {
    if (!this.geo || !this.renderer) return;   // no 3D view: no terrain to download
    const p = this.geo.at(this.viewDist ?? this.dist);   // around whoever the camera follows
    const [cx, cy] = this.origin.tileAt(p.x, p.z, NEAR_Z);
    const now = performance.now();
    // same tile as before: nothing to do, unless a failed download is due for another try
    if (!force && this.riderTile && this.riderTile[0] === cx && this.riderTile[1] === cy && now < this.retryAt) return;
    this.riderTile = [cx, cy];
    let next = Infinity;   // the next retry that is due
    const want = (store, z, radius, segs, iz, level, tx, ty) => {
      const isNear = level === 0;
      const keep = new Set();
      const order = [];
      for (let j = -radius; j <= radius; j++) for (let i = -radius; i <= radius; i++) order.push([i, j]);
      order.sort((a, b) => Math.hypot(...a) - Math.hypot(...b));
      for (const [i, j] of order) {
        const k = `${tx + i},${ty + j}`;
        keep.add(k);
        const izz = isNear && Math.abs(i) <= this.q.coreRadius && Math.abs(j) <= this.q.coreRadius ? CORE_IMG_Z : iz;
        // near tiles come first with coarse imagery (4 pictures, not 16-64), sharpened after
        const first = isNear ? Math.min(izz, NEAR_Z + 1) : izz;
        // near tiles around the rider first, then the far ring, then the outer near ring
        const prio = [0, 1.5, 2.5][level] + Math.hypot(i, j);
        const t = store.get(k);
        if (!t) {
          const f = this.tileFails.get(`${level}:${k}`);
          if (f && f.at > now) next = Math.min(next, f.at);
          else this.loadTile(store, z, tx + i, ty + j, segs, first, level, prio, izz);
        } else if (t.imgMissing && t.mesh) {
          if (t.imgRetryAt <= now) this.refreshImagery(t);
          else next = Math.min(next, t.imgRetryAt);
        } else if (t.mesh) {
          if (izz > (t.wantIz || 0)) t.wantIz = izz;    // the rider came near: the core's sharper pictures
          if (t.wantIz > t.iz && !t.sharpening) {
            if ((t.sharpenAt || 0) <= now) this.sharpenImagery(t, 10 + prio);   // after every first load
            else next = Math.min(next, t.sharpenAt);
          }
        }
      }
      for (const [k, t] of store) {
        const [x, y] = k.split(',').map(Number);
        if (Math.abs(x - tx) > radius + 1 || Math.abs(y - ty) > radius + 1) { this.disposeTile(t); store.delete(k); }
      }
    };
    const [fx, fy] = this.origin.tileAt(p.x, p.z, FAR_Z);
    this.farTile = [fx, fy];
    if (this.q.horizonRadius > 0) {
      const [hx, hy] = this.origin.tileAt(p.x, p.z, HORIZON_Z);
      want(this.horizon, HORIZON_Z, this.q.horizonRadius, HORIZON_SEGS, HORIZON_IMG_Z, 2, hx, hy);
    }
    want(this.far, FAR_Z, this.q.farRadius, FAR_SEGS, FAR_IMG_Z, 1, fx, fy);
    want(this.near, NEAR_Z, this.q.nearRadius, this.q.nearSegs || NEAR_SEGS, this.q.nearImgZ || NEAR_IMG_Z, 0, cx, cy);
    this.retryAt = next;
    purgeQueue();
    // trees on the tiles within treeRadius; one ring further they are kept but hidden (riding
    // along a tile edge doesn't rebuild them), and dropped beyond
    for (const t of this.near.values()) {
      const off = Math.max(Math.abs(t.x - cx), Math.abs(t.y - cy));
      this.tileDetail(t, off >= 2);
      if (t.trees && off > this.q.treeRadius + 1) this.dropTrees(t);
      else if (t.trees) for (const m of t.trees) m.visible = off <= this.q.treeRadius;
      else this.maybeTrees(t);
    }
    this.treeLodAt = null;
    this.updateHole();
  }

  // Called with each server state message.
  setState(s) {
    if (!this.geo) return;
    const target = s.distance;
    if (Math.abs(target - this.dist) > 60) this.dist = target;   // big jump: snap
    this.targetDist = target;
    this.speed = s.state === 'riding' ? s.speed_kmh / 3.6 : 0;
    this.cadence = s.state === 'riding' ? s.cadence : 0;
    this.wkg = s.state === 'riding' ? s.wkg || 0 : 0;
    this.braking = s.state === 'riding' && !!s.braking;
    this.preview = false;
    if (this.ghostOn && s.ghost) {
      const now = performance.now() / 1000, d = s.ghost.distance;
      if (this.ghostSeen && now > this.ghostSeen.t + 0.05)
        this.ghostSpeed = s.state === 'riding' ? Math.max(0, (d - this.ghostSeen.d) / (now - this.ghostSeen.t)) : 0;
      this.ghostSeen = { t: now, d };
      if (Math.abs(d - this.ghostDist) > 60) this.ghostDist = d;
      this.ghostTarget = d;
    }
  }

  // Another scene drawn instead of the route's (track-view.js: the velodrome): its frame(dt)
  // draws with this renderer and camera. null gives the view back to the route.
  setOverride(o) { this.override = o || null; this.camPos = null; }

  // Is the ground under the road's first `ahead` m loaded (its near tiles: picture, relief, the
  // road carved)? A ride started at once after picking its route waits for it (app.js startRide),
  // so it doesn't begin on blank ground. True with no route or no WebGL (nothing to wait for).
  groundReady(ahead = 300) {
    const g = this.geo;
    if (!g || !this.renderer || !this.near) return true;
    for (let d = 0; d <= Math.min(ahead, g.length); d += 50) {
      const p = g.at(d), [tx, ty] = this.origin.tileAt(p.x, p.z, NEAR_Z), o = this.near.get(`${tx},${ty}`);
      if (!o || !o.mesh) return false;
    }
    return true;
  }

  // (a flyover in progress ends: the rider shows again and its onEnd tells the page; a ride
  // starts on the usual line, not where the last one was steered to)
  setPreview(on) {
    const f = this.fly;
    this.preview = on; this.fly = null; this.rider.visible = true;
    if (on) { this.dist = 0; this.targetDist = 0; this.speed = 0; this.braking = false; }
    else { this.steer = 0; this.steerNow = 0; }
    if (f && f.onEnd) f.onEnd();
  }

  // Fly over the route before riding it (the menu's "Fly over"): the camera high behind a point
  // that runs from the start to the finish, a 10 km climb in about a minute (40-300 m/s; ×½ to ×4
  // with flySpeed), at a third of that while ground is still loading so the land is there when
  // it passes. `onEnd` runs at the finish.
  flyOver(on, onEnd = null) {
    if (!this.geo) return;
    this.fly = on ? { v: Math.max(40, Math.min(300, this.geo.length / 60)), mult: 1, onEnd } : null;
    this.dist = 0; this.camPos = null;
    this.rider.visible = !on;
  }
  // the flyover's speed: `way` +1 doubles it, -1 halves it (×½ to ×4); answers the factor
  flySpeed(way) {
    if (!this.fly) return 1;
    this.fly.mult = Math.max(0.5, Math.min(4, this.fly.mult * (way > 0 ? 2 : 0.5)));
    return this.fly.mult;
  }
  cycleCamera() { this.cameraMode = (this.cameraMode + 1) % 4; }

  frame() {
    const dt = Math.min(0.1, this.clock.getDelta());
    this.waterT.value = (this.waterT.value + dt) % 3600;
    if (this.override) { this.override.frame(dt); return; }
    if (this.geo) {
      // last frame's view, for the other riders' level of detail (the camera moves little in a frame)
      this.lodFrustum.setFromProjectionMatrix(_lodM.multiplyMatrices(this.camera.projectionMatrix, this.camera.matrixWorldInverse));
      budgetBands(this.lod, this.lodDists, this.lodNow);
      this.lodDists.length = 0;
      if (this.targetDist !== undefined && !this.preview) {
        // extrapolate with speed, gently pulled toward the server's distance
        this.dist += this.speed * dt + (this.targetDist - this.dist) * Math.min(1, dt * 1.5);
        this.targetDist += this.speed * dt;
      }
      if (this.preview && this.fly) {     // (flyOver)
        const f = this.fly, L = this.geo.length;
        this.dist = Math.min(L, this.dist + f.v * f.mult * dt * (this.loading > 0 ? 0.35 : 1));
        if (this.dist >= L) { this.flyOver(false); if (f.onEnd) f.onEnd(); }
      }
      this.updateTiles();
      this.steerNow += (this.steer - this.steerNow) * Math.min(1, dt * 2.5);    // a gentle drift across, not a jump
      const myLane = this.lane - Math.sign(this.lane) * this.steerNow;
      const { dir, grade } = this.placeRider(this.rider, this.dist, myLane, 'lastDir', dt, this, this.speed);
      this.animateRider(dt, grade);
      this.updateTraffic(dt);
      this.updateCyclists(dt);
      this.updatePeople(dt);
      this.updateGrass(dt);
      this.updateBirds(dt);
      if (this.ghostOn && this.ghost) {
        this.ghostDist += this.ghostSpeed * dt + (this.ghostTarget - this.ghostDist) * Math.min(1, dt * 1.5);
        this.ghostTarget += this.ghostSpeed * dt;
        const g = this.placeRider(this.ghost, this.ghostDist, this.lane - Math.sign(this.lane) * 0.9, 'ghostDir', dt, this, this.ghostSpeed).grade;
        // the ghost freewheels where we would (fast and downhill)
        const coast = this.ghostSpeed > 12 && g < -0.03;
        this.driveRider(this.ghost, this.ghostLod, dt, this.ghostSpeed, this.ghostSpeed > 0.5 && !coast ? 88 : 0, g, 3);
      }
      if (this.others) for (const o of this.others.values()) {
        o.dist += o.speed * dt + (o.target - o.dist) * Math.min(1, dt * 1.5);
        o.target += o.speed * dt;
        // the other riders keep toward the middle of the road from us, in their own line
        const g = this.placeRider(o.obj, o.dist, this.lane - Math.sign(this.lane) * o.lane, o.dirKey, dt, this, o.speed).grade;
        this.driveRider(o.obj, o.lod, dt, o.speed, o.cadence, g, o.wkg);
      }
      for (const x of this.extras) x.frame(dt);
      let subj = null;
      if (this.raceOn) subj = this.frameRace(dt);
      const rp = subj ? subj.pos : this.rider.position, sid = subj ? subj.id : null;
      // a new subject far away: jump there instead of flying through the hills
      if (sid !== this.lastSubj && this.camPos && this.camPos.distanceTo(rp) > 150) this.camPos = null;
      this.lastSubj = sid;
      this.viewDist = subj ? subj.dist : null;
      this.updateCamera(dt, rp, subj ? subj.dir : dir, subj ? subj.dist : this.dist, subj ? subj.lean : (this.lastDir ? this.lastDir.lean : 0));
      // the race's name tags, sized and sorted for this frame's camera: with the last frame's,
      // a camera that jumps (a new camera mode, another rider followed) showed them a frame
      // at the wrong size, a near one filling the screen
      if (this.raceTags) { placeLabels(this.camera, this.renderer, this.raceTags); this.raceTags = null; }
      this.updateTreeLod();
      this.updateCarLod();
      this.updateClimbSigns(dt);
      this.placeSunLight(rp, subj ? subj.dir : dir);
    }
    if (this.clouds) {
      this.clouds.userData.update(this.camera, dt, this.geo ? this.geo.y[0] : 0);
      SWAY_U.swayT.value += dt;
      const dr = this.clouds.userData.drift;
      CLOUD_U.cloudU.value.set(dr.x, dr.y, this.clouds.position.y, this.cloudShadowK ?? 0.45);
      CLOUD_U.cloudSun.value.copy(this.sun).normalize();
    }
    if (this.precip && (this.precip.children[0].visible || this.precip.children[1].visible)) this.precip.userData.update(this.camera, dt);
    this.renderer.render(this.scene, this.camera);
  }

  // Another rider on the road (race, group ride, pacer, ghost; not our own): pick its detail and
  // shadow by distance from the camera and animate it, less often far away and out of view.
  // `st` keeps its state between frames ({} to start). Returns the distance from the camera.
  driveRider(obj, st, dt, speed, cadence, grade = 0, wkg = 3) {
    const U = obj.userData, B = this.lodNow, dist = this.camera.position.distanceTo(obj.position);
    // in view, with a few metres to spare: a rider coming past from behind the camera is at
    // its detail before it shows (out of view riders count three times as far: low, no shadow)
    _lodS.set(_lodC.copy(obj.position).setY(obj.position.y + 0.9), 4);
    const inView = this.lodFrustum.intersectsSphere(_lodS), eff = inView ? dist : dist * 3;
    this.lodDists.push(eff);
    U.setDetail(pickDetail(U.detail, eff, B, this.riderDetail));
    st.shadow = U.detail === 'high' && pickShadow(st.shadow, eff, B);
    U.setShadow(st.shadow);
    const step = animStep(st, dt, eff, inView, B);
    if (step >= 0) U.update(speed, cadence, step, grade, wkg);
    return dist;
  }

  // Move every competitor; returns the followed one (the camera's subject) if it is on screen.
  frameRace(dt) {
    const dm = this.raceDummy, im = this.raceInst;
    let n = 0;
    for (const o of this.racers.values()) {
      o.dist += o.speed * dt + (o.target - o.dist) * Math.min(1, dt * 1.5);
      o.target += o.speed * dt;
      const obj = o.model || (o.inst ? dm : null);
      o.placed = !!obj;
      if (!obj) continue;                      // beyond RACE_MAX: not drawn
      const pl = this.placeRider(obj, o.dist, o.lane, 'dir', dt, o, o.speed);
      o.pos.copy(obj.position); o.dirV = pl.dir;
      if (o.model) this.driveRider(o.model, o.lod, dt, o.speed, o.cadence, pl.grade, o.wkg);
      else if (n < RACE_MAX) { dm.updateMatrix(); im.setMatrixAt(n, dm.matrix); im.setColorAt(n, o.col); n++; }
      if (o.tag) { o.tag.position.copy(o.pos); o.tag.position.y += LABEL.headM; }
    }
    // name tags: clamped in size on screen, faded near the camera, never piled up (labels.js)
    const tags = [];
    for (const o of this.racers.values()) {
      if (o.tag) { if (o.placed) tags.push({ id: o.id, tag: o.tag, pos: o.tag.position, prio: o.id === this.follow ? 0 : 1 }); else o.tag.visible = false; }
    }
    if (this.meTag) {
      if (this.follow) tags.push({ id: '\u0000me', tag: this.meTag, pos: this.meTag.getWorldPosition(new THREE.Vector3()), prio: 1 });
      else this.meTag.visible = false;
    }
    this.raceTags = tags;      // laid out once the camera has moved for this frame (frame())
    im.count = n;
    im.instanceMatrix.needsUpdate = true;
    if (im.instanceColor) im.instanceColor.needsUpdate = true;
    const f = this.follow && this.racers.get(this.follow);
    return f && f.placed ? { id: f.id, pos: f.pos, dir: f.dirV, dist: f.dist, lean: f.dir ? f.dir.lean : 0 } : null;
  }

  // Put a cyclist on the road at `dist`, `lane` metres left of the centre line, facing along
  // the route and pitched with the gradient.
  // The heading eases toward the road's direction, so the U-turn at the top of an out-and-back
  // is ridden as a sweep across the road (and the chase camera swings round) instead of a flip.
  // `holder` keeps the eased heading (under dirKey): the world, or a competitor's record.
  // speed (m/s): the rider leans into bends by atan(v²/(g R)) = atan(v ω / g), ω the turn rate.
  // Steer across the road: `way` -1 left, +1 right, as the rider sees it; 0.6 m a press, from the
  // edge (0.6 m outside the usual line) to just over the middle (the others' lanes stay put).
  // Answers the new offset toward the middle, in metres.
  steerBy(way) {
    const inward = way * (this.lane > 0 ? 1 : -1);    // keeping left: right is toward the middle
    this.steer = Math.max(-0.6, Math.min(2.4, Math.round((this.steer + 0.6 * inward) * 10) / 10));
    return this.steer;
  }

  placeRider(obj, dist, lane, dirKey, dt = 0, holder = this, speed = 0) {
    const ut = this.uturnPlace(dist, lane);
    if (ut) return this.poseRider(obj, ut.p, ut.ahead, ut.back, 1.0, Math.atan2(ut.b.x - ut.a.x, ut.b.z - ut.a.z), holder, dirKey, dt, speed);
    const p = this.geo.at(dist), ahead = this.geo.at(dist + 6), back = this.geo.at(dist - 6);
    const raw = new THREE.Vector3().subVectors(ahead, back); raw.y = 0;
    const prev = holder[dirKey];
    let yaw;
    if (raw.lengthSq() < 1 || !isFinite(raw.x)) yaw = prev ? prev.yaw : 0;   // turnaround point itself
    else {
      const target = Math.atan2(-raw.x, -raw.z);
      if (!prev || !dt) yaw = target;
      else {
        let d = target - prev.yaw;
        d = Math.atan2(Math.sin(d), Math.cos(d));
        // ordinary bends track closely; a reversal takes about a second and a half
        const rate = Math.abs(d) > 1.2 ? 2.2 : 10;
        yaw = prev.yaw + Math.sign(d) * Math.min(Math.abs(d), Math.max(Math.abs(d) * Math.min(1, dt * rate), dt * 1.2));
      }
    }
    const dir = new THREE.Vector3(-Math.sin(yaw), 0, -Math.cos(yaw));
    const at = p.clone().add(new THREE.Vector3(dir.z, 0, -dir.x).multiplyScalar(lane));
    return this.poseRider(obj, at, ahead, back, 6, yaw, holder, dirKey, dt, speed);
  }

  // Stand a rider at `at` (on the road), facing `yaw`, pitched by the rise from `back` to
  // `ahead` (each `half` m away), leaning into the turn; the heading and lean kept in holder[dirKey].
  poseRider(obj, at, ahead, back, half, yaw, holder, dirKey, dt, speed) {
    const prev = holder[dirKey];
    const dir = new THREE.Vector3(-Math.sin(yaw), 0, -Math.cos(yaw));
    let lean = prev && prev.lean ? prev.lean : 0;
    if (prev && dt > 0) {
      const w = Math.atan2(Math.sin(yaw - prev.yaw), Math.cos(yaw - prev.yaw)) / dt;   // rad/s, left +
      const want = Math.max(-MAX_LEAN, Math.min(MAX_LEAN, Math.atan(speed * w / 9.81)));
      lean += (want - lean) * Math.min(1, dt * 5);
    }
    holder[dirKey] = { yaw, lean };
    obj.position.copy(at);
    obj.position.y += 0.12;
    obj.rotation.set(0, yaw, 0);
    const rise = ahead.y - back.y;
    obj.rotateX(Math.atan2(rise, 2 * half));
    obj.rotateZ(lean);
    return { p: at, dir, grade: isFinite(rise) ? rise / (2 * half) : 0 };
  }

  // On the U-turn of an out-and-back (uturn.js): {p (the rider's place), ahead, back (1 m
  // along the path either way), a, b (0.3 m)}, or null away from the turns.
  uturnPlace(dist, lane) {
    const g = this.geo;
    if (!g || g.turn == null || g.loop) return null;
    // turned around by hand: the turn begins where the rider is (no turn back at the start)
    const manual = !!this.turnManual, W = manual ? Math.min(150, g.turn) : Math.min(UTURN_W, g.turn / 2);
    const near = uturnNear(dist, g.turn, W, manual);
    if (!near) return null;
    const centre = 2 * g.turn * near.k + (near.top ? g.turn : 0);
    if (centre >= this.turnFinish - 1) return null;          // the ride ends there: no turn
    const d0 = near.top ? g.turn : 0, sg = near.top ? 1 : -1;
    const key = `${near.top ? 't' : 'b'}${lane.toFixed(2)}`;
    const cache = this.uturns || (this.uturns = new Map());
    let path = cache.get(key);
    if (!path) {
      // room past the turn: the road drawn past the route's end, or the rest of the route
      // (turned around part way up), a little short of where it stops
      const room = near.top ? g.dMax - d0 : d0 - g.dMin;
      const half = g.halfAt(d0);
      const R = uturnRadius(half, lane);
      path = manual ? uturnPathHere(lane, half, W, room - 0.5) : uturnPath(lane, R, Math.max(0, Math.min(R, room - 1.5, 3)), W);
      cache.set(key, path);
    }
    const place = (off, ahead) => {
      const [u, v] = uturnAt(path, off, ahead);
      const d = d0 + sg * u;
      const a = g.atRoad(d + 1), b = g.atRoad(d - 1), p = g.atRoad(d);
      let fx = (a.x - b.x) * sg, fz = (a.z - b.z) * sg;
      const L = Math.hypot(fx, fz) || 1; fx /= L; fz /= L;
      p.x += fz * v; p.z += -fx * v;           // v along (forward.z, -forward.x), as a lane
      return p;
    };
    // the heading over ±0.3 m (no step where the path leaves the lane), the slope over ±1 m
    return { p: place(near.off, 0), ahead: place(near.off, 1), back: place(near.off, -1),
      a: place(near.off, 0.3), b: place(near.off, -0.3) };
  }

  animateRider(dt, grade = 0) {
    const U = this.rider.userData;
    if (U.setBraking) U.setBraking(!!this.braking);       // hands to the drops, on the brakes
    U.update(this.speed, this.cadence, dt, grade, this.wkg);
  }

  // rp, dir, dist: where the camera's subject is (my rider, or the followed competitor)
  // lean: the subject's lean into a bend (rad); the chase view banks a little with it
  updateCamera(dt, rp, dir, dist = this.dist, lean = 0) {
    const up = new THREE.Vector3(0, 1, 0);
    let want, look;
    const side = new THREE.Vector3(dir.z, 0, -dir.x);
    if (this.preview && this.fly) {               // flying over the route: high behind, looking well ahead
      want = rp.clone().addScaledVector(dir, -170).addScaledVector(up, 95);
      look = this.geo.at(Math.min(this.geo.length, dist + 320)).addScaledVector(up, 10);
    } else if (this.preview) {
      const t = performance.now() / 1000 * 0.06;
      want = rp.clone().add(new THREE.Vector3(Math.cos(t) * 60, 22, Math.sin(t) * 60));
      look = rp.clone().addScaledVector(up, 2);
    } else if (this.cameraMode === 0) {          // chase
      want = rp.clone().addScaledVector(dir, -6.5).addScaledVector(up, 2.6);
      look = rp.clone().addScaledVector(dir, 12).addScaledVector(up, 1.0);
    } else if (this.cameraMode === 1) {          // first person
      want = rp.clone().addScaledVector(dir, -0.2).addScaledVector(up, 1.75);
      // look 40 m up the road; just before an out-and-back's top that point would fold back
      // down the hill, so look level along the heading instead
      // (repeated: the U-turn back at the start too)
      const t = this.geo.turn, dm = t != null && t > 0 ? dist % (2 * t) : 0;
      look = t != null && ((dm < t && dm + 40 > t) || (dist >= t && dm + 40 > 2 * t))
        ? rp.clone().addScaledVector(dir, 40).addScaledVector(up, 1.6)
        : this.geo.at(dist + 40).addScaledVector(up, 1.2);
    } else if (this.cameraMode === 2) {          // side
      want = rp.clone().addScaledVector(side, -4.2).addScaledVector(up, 1.3).addScaledVector(dir, 0.6);
      look = rp.clone().addScaledVector(up, 1);
    } else {                                     // high drone
      want = rp.clone().addScaledVector(dir, -70).addScaledVector(up, 45);
      look = rp.clone().addScaledVector(dir, 40);
    }
    // while the menu is open, push the scene to the right so the rider isn't hidden behind it
    const w = this.renderer.domElement.width, h = this.renderer.domElement.height;
    if (this.preview && !this.fly) this.camera.setViewOffset(w, h, -w * 0.22, 0, w, h);
    else if (this.camera.view && this.camera.view.enabled) this.camera.clearViewOffset();
    if (!this.camPos) { this.camPos = want.clone(); this.camLook.copy(look); }
    const k = 1 - Math.exp(-dt * (this.cameraMode === 1 ? 12 : 3));
    this.camPos.lerp(want, k); this.camLook.lerp(look, k);
    this.camera.position.copy(this.camPos);
    this.camera.lookAt(this.camLook);
    const bank = !this.preview && this.cameraMode === 0 ? lean * CAMERA_BANK : 0;
    this.camBank = (this.camBank || 0) + (bank - (this.camBank || 0)) * (1 - Math.exp(-dt * 3));
    if (Math.abs(this.camBank) > 1e-4) this.camera.rotateZ(this.camBank);
  }
}
