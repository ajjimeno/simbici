// web/railways.js under node (run by tests/test_railways.py): the bed on the ground, rails flush
// at a level crossing, a viaduct's deck straight from end to end on piers, sleepers by quality.
import assert from 'node:assert/strict';

const { railwayArrays } = await import(new URL('../../simbici/web/railways.js', import.meta.url));
const toLocal = (la, lo) => [lo, la];               // lat/lon straight through as metres
const line = (x0, x1, step = 10) => { const p = []; for (let x = x0; x <= x1; x += step) p.push([0, x]); return p; };
const ys = (a) => { const o = []; for (let i = 1; i < a.pos.length; i += 3) o.push(a.pos[i]); return o; };

assert.equal(railwayArrays([], toLocal, () => 0), null);
assert.equal(railwayArrays([{ k: 'tram', p: line(0, 100) }], toLocal, () => 0), null);

// a track on flat ground at 20 m: everything between a little under the ground and the rails' top
const flat = railwayArrays([{ k: 'rail', p: line(0, 200), g: new Array(21).fill(20) }], toLocal, () => NaN, () => null, 1.6);
assert.equal(flat.tracks, 1);
assert.ok(Math.min(...ys(flat)) >= 20 + 0.35 - 0.8 - 1e-3 && Math.max(...ys(flat)) <= 20 + 0.35 + 0.2 + 0.1, `${Math.min(...ys(flat))} ${Math.max(...ys(flat))}`);
// sleepers by quality: none on low
const bare = railwayArrays([{ k: 'rail', p: line(0, 200), g: new Array(21).fill(20) }], toLocal, () => NaN, () => null, 0);
assert.ok(bare.pos.length < flat.pos.length / 3, 'no sleepers: far fewer triangles');

// a level crossing: a road at x = 100 (12 m), at 21 m: the rails there are flush with it
const road = (x) => (Math.abs(x - 100) < 6 ? { y: 21, dist: Math.abs(x - 100), half: 4 } : null);
const lc = railwayArrays([{ k: 'rail', p: line(0, 200), g: new Array(21).fill(20) }], toLocal, () => NaN, (x) => road(x), 1.6);
const near = []; for (let i = 0; i < lc.pos.length; i += 3) if (Math.abs(lc.pos[i] - 100) < 1) near.push(lc.pos[i + 1]);
assert.ok(near.length && near.every((y) => y >= 21 && y < 21.3), `flush with the road: ${near}`);

// a viaduct from 30 m to 40 m ground at its ends over a valley at 0: a straight deck, piers
const g = line(0, 300).map(([, x]) => (x === 0 ? 30 : x === 300 ? 40 : 0));
const via = railwayArrays([{ k: 'subway', b: 1, p: line(0, 300), g }], toLocal, () => NaN, () => null, 0);
const top = []; for (let i = 0; i < via.pos.length; i += 3) top.push([via.pos[i], via.pos[i + 1]]);
assert.ok(top.some(([, y]) => y < 1), 'piers reach the valley floor');
const deckAt150 = Math.max(...top.filter(([x]) => Math.abs(x - 150) < 0.5).map(([, y]) => y));
assert.ok(Math.abs(deckAt150 - (35.35 + 0.5 + 0.125)) < 0.5, `the deck runs straight: ${deckAt150}`);
console.log('railways ok');
