import assert from 'node:assert/strict';
import { partOf, partStops, fitPart } from '../../simbici/web/ride-part.js';

const pts = [];
for (let i = 0; i <= 200; i++) {
  const d = i * 50;
  const e = 100 + 0.06 * Math.max(0, Math.min(d, 5000) - 3000) - 0.06 * Math.max(0, Math.min(d, 7000) - 5000) + 0.07 * Math.max(0, Math.min(d, 8500) - 7000);
  pts.push([38 + i * 1e-4, -119, e, d]);
}
const r = { id: 'r1', name: 'Hills', points: pts, distance_m: 10000,
  climbs: [{ id: '3000-5000', start_m: 3000, end_m: 5000, top_ele: 220 }, { id: '7000-8500', start_m: 7000, end_m: 8500, top_ele: 205 }] };

// the same cut as the server's route.part_of (tests/test_ride_part.py)
const p = partOf(r, 2500, 9000);
assert.equal(p.id, 'r1:part:2500-9000');
assert.equal(p.base_id, 'r1');
assert.deepEqual(p.part, [2500, 9000]);
assert.equal(p.points[0][3], 0);
assert.ok(Math.abs(p.points[p.points.length - 1][3] - 6500) < 0.2);
assert.deepEqual(p.climbs.map((c) => [c.id, c.start_m]), [['3000-5000', 500], ['7000-8500', 4500]]);
assert.equal(p.name, 'Hills (km 2.5-9.0)');
assert.equal(partOf(r, 0, 10000), r);
assert.equal(partOf({ ...r, loop: true }, 1000, 5000).loop, false);   // a part of a loop: from A to B

// stops: start and the feet of the climbs; their tops and the finish
const s = partStops(r);
assert.deepEqual(s.from.map((x) => [x.kind, x.m]), [['start', 0], ['foot', 3000], ['foot', 7000]]);
assert.deepEqual(s.to.map((x) => [x.kind, x.m]), [['top', 5000], ['top', 8500], ['finish', 10000]]);
assert.equal(partStops({ ...r, climbs: [] }), null);
// each climb stop carries the climb's id (its name, when the pass at the top has one)
assert.deepEqual(s.to.slice(0, 2).map((x) => x.id), ['3000-5000', '7000-8500']);

// a saved choice snaps to the stops; a whole-route or backwards one is no part
assert.deepEqual(fitPart(r, [7010, 8490]), [7000, 8500]);
assert.equal(fitPart(r, [0, 10000]), null);
assert.equal(fitPart(r, [7000, 5000]), null);
console.log('ride-part ok');
