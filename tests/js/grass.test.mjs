import assert from 'node:assert/strict';
import { grassiness, tuftColour, cellsNear, hash3, GRASS } from '../../simbici/web/grass.js';

// grass: green, straw; not: asphalt grey, a dark shadow, a bright roof, a red tile roof? (straw-like, kept: towns have no tufts)
assert.ok(grassiness(90, 120, 60) > 0.5);                 // green grass
assert.ok(grassiness(175, 150, 100) > 0.5);               // dry straw
assert.equal(grassiness(110, 112, 115), 0);               // grey road
assert.equal(grassiness(20, 25, 18), 0);                  // deep shadow
assert.equal(grassiness(240, 235, 225), 0);               // bright roof
assert.equal(grassiness(120, 118, 116), 0);               // concrete
// the colour: dry turns green gold; not dry keeps it
const wet = tuftColour(90, 120, 60, 0), dry = tuftColour(90, 120, 60, 1);
assert.ok(wet[1] > wet[0] && dry[0] > dry[1] && dry[1] > dry[2]);
// the grid: the same spots every time, on both sides, within the band, thinner further out
const a = cellsNear(100, 200), b = cellsNear(100, 200);
assert.deepEqual(a, b);
assert.ok(a.some((c) => c.side === 1) && a.some((c) => c.side === -1));
assert.ok(a.every((c) => c.out >= GRASS.from && c.out <= GRASS.to + GRASS.cell && c.along >= 100 - GRASS.cell && c.along <= 200 + GRASS.cell));
const near = a.filter((c) => c.out < 6).length, far = a.filter((c) => c.out > GRASS.to - 4.4).length;
assert.ok(near > far * 1.05, `${near} near, ${far} far`);     // (a few fewer out at the edge)
// a window that moves keeps the spots it shares with the last one
const c = cellsNear(150, 250), key = (x) => `${x.i},${x.k},${x.side}`;
const shared = new Set(a.map(key));
assert.ok(c.filter((x) => shared.has(key(x))).every((x) => a.find((y) => key(y) === key(x)).along === x.along));
// how many a window of the road makes (world.js caps them at GRASS.max)
const n = cellsNear(0, GRASS.behind + GRASS.ahead).length;
assert.ok(n > 1000 && n < GRASS.max, String(n));
assert.ok(hash3(1, 2, 3) >= 0 && hash3(1, 2, 3) < 1 && hash3(1, 2, 3) !== hash3(1, 2, 4));
console.log('grass ok');
