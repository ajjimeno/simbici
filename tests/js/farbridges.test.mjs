// web/farbridges.js under node (run by tests/test_skyline.py): a deck at its heights with piers
// where it stands on the ground and none where it hangs free, left out by the route, colours,
// cables with hangers.
import assert from 'node:assert/strict';

const { farBridgeArrays, rgb } = await import(new URL('../../simbici/web/farbridges.js', import.meta.url));
const toLocal = (la, lo) => [lo, la];               // lat/lon straight through as metres
const ys = (a) => { const o = []; for (let i = 1; i < a.pos.length; i += 3) o.push(a.pos[i]); return o; };

assert.equal(farBridgeArrays([], [], toLocal), null);
assert.equal(farBridgeArrays([[10, null, [[0, 0, 20, 0]]]], [], toLocal), null, 'one point is no deck');
assert.deepEqual(rgb('#ff8000'), [1, 128 / 255, 0]);
assert.deepEqual(rgb('orange', [1, 2, 3]), [1, 2, 3]);

// a deck 600 m long at 30 m on the ground (0): its top at 30, the girder 3 m under, piers to the ground
const line = (g) => { const p = []; for (let z = 0; z <= 600; z += 40) p.push([z, 0, 30, g]); return p; };
const onPiers = farBridgeArrays([[12, '#c0482c', line(0)]], [], toLocal);
assert.equal(onPiers.decks, 1);
const y1 = ys(onPiers);
assert.equal(Math.max(...y1), 30);
assert.ok(Math.min(...y1) <= -1 + 1e-6, 'piers down into the ground');
const top = [onPiers.col[0], onPiers.col[1], onPiers.col[2]];
assert.ok(Math.abs(top[0] - 0xc0 / 255) < 1e-6 && Math.abs(top[2] - 0x2c / 255) < 1e-6, 'its colour');

// hanging free (no ground): no piers, nothing under the girder
const hung = farBridgeArrays([[12, null, line(null)]], [], toLocal);
assert.ok(Math.min(...ys(hung)) >= 27 - 1e-6 && hung.pos.length < onPiers.pos.length);

// by the route its deck is left out (the route draws its own)
const cut = farBridgeArrays([[12, null, line(null)]], [], toLocal, (x, z) => z > 300);
assert.ok(cut.pos.length < hung.pos.length * 0.6 && cut.pos.length > 0);
assert.equal(farBridgeArrays([[12, null, line(null)]], [], toLocal, () => true), null);

// a cable: segments between its points, a hanger down to the deck where it says
const cable = [['#c0482c', [[0, 0, 200, null], [20, 0, 150, 60], [40, 0, 110, 60], [60, 0, 90, null]]]];
const c = farBridgeArrays([], cable, toLocal);
assert.equal(c.lines.length / 6, 3 + 2, 'three spans and two hangers');
assert.ok(c.lines.includes(60) && c.lines.includes(200));
assert.ok(Math.abs(c.lineCol[0] - 0xc0 / 255) < 1e-6);
console.log('farbridges ok');
