import assert from 'node:assert/strict';
import { localProjection, drawLocalMap, LOCAL_SPAN } from '../../simbici/web/minimap.js';

// heading up: ahead is up the map, right of the heading is right, the rider low of centre
const N = localProjection(100, 200, 0, -1, 220);        // heading north (-z)
const [rx, ry] = N(100, 200);
assert.ok(Math.abs(rx - 110) < 1e-9 && ry > 110 && ry < 160);
const [ax, ay] = N(100, 100);                            // 100 m ahead
assert.ok(Math.abs(ax - rx) < 1e-9 && ay < ry && Math.abs(ry - ay - 100 * 220 / LOCAL_SPAN) < 1e-9);
const [ex] = N(150, 200);                                // east = right when heading north
assert.ok(ex > rx);
const E = localProjection(0, 0, 1, 0, 220);              // heading east: north is left
assert.ok(E(0, -50)[0] < E(0, 0)[0] && E(50, 0)[1] < E(0, 0)[1]);
// drawing: the streets near the rider only; the rider's arrow last
const calls = [];
const g = new Proxy({}, { get: (o, k) => (k in o ? o[k] : (...a) => calls.push([k, ...a])), set: (o, k, v) => { o[k] = v; return true; } });
const road = (x0, z0, x1, z1) => ({ look: 1, half: 4, n: 2, x: [x0, x1], z: [z0, z1], box: [Math.min(x0, x1), Math.min(z0, z1), Math.max(x0, x1), Math.max(z0, z1)] });
const roads = { roads: [road(-300, 0, 300, 0), road(5000, 5000, 5100, 5000)] };
const route = { n: 3, x: [0, 0, 0], z: [300, 0, -300] };
drawLocalMap(g, 220, { cx: 0, cz: 0, fx: 0, fz: -1, roads, route, at: 1, dots: [{ x: 0, z: -100, color: '#f00' }] });
const strokes = calls.filter((c) => c[0] === 'stroke').length;
assert.equal(strokes, 1 + 2 + 1);        // the near street, the route ahead and done, the arrow's outline
assert.ok(calls.some((c) => c[0] === 'arc'));
console.log('minimap ok');
