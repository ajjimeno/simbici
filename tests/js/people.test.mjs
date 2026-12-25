import assert from 'node:assert/strict';
import { pavementPeople, personAt, PERSON, SHIRTS, SKIN, TROUSERS } from '../../simbici/web/people.js';

let seed = 3; const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
// a 1 km road, a point every 10 m; pavement on the left from 100 to 600 m, on the right 300-310 m
const N = 101, d = Float64Array.from({ length: N }, (_, i) => i * 10);
const left = new Float32Array(N), right = new Float32Array(N);
for (let i = 10; i <= 60; i++) left[i] = 2;
right[30] = 2; right[31] = 2;
const geo = { n: N, d, length: 1000 };
const ppl = pavementPeople(geo, { left, right }, () => true, rand);
// about 500 / 12 on the left; none on the 10 m stub on the right
assert.ok(ppl.length >= 30 && ppl.length <= 55, String(ppl.length));
assert.ok(ppl.every((p) => p.side === 1 && p.a === 100 && p.b === 600));
assert.ok(ppl.some((p) => p.speed) && ppl.some((p) => p.speed === undefined));
assert.ok(ppl.every((p) => p.f >= 0.25 && p.f <= 0.75 && p.shirt < SHIRTS.length && p.skin < SKIN.length && p.trousers < TROUSERS.length));
// out of town: none
assert.equal(pavementPeople(geo, { left, right }, () => false, rand).length, 0);
// walkers stay on their stretch, go there and back, at their speed
const w = ppl.find((p) => p.speed);
for (let t = 0; t < 2000; t += 7.3) { const q = personAt(w, t); assert.ok(q.d >= 100 - 1e-9 && q.d <= 600 + 1e-9 && Math.abs(q.dir) === 1); }
const q0 = personAt(w, 10), q1 = personAt(w, 10.5);
assert.ok(Math.abs(Math.abs(q1.d - q0.d) - w.speed * 0.5) < 1e-6 || q0.dir !== q1.dir);
// standers stand
const s = ppl.find((p) => p.speed === undefined);
assert.deepEqual(personAt(s, 0), personAt(s, 99));
assert.equal(personAt(s, 0).dir, 0);
// the figure: about 1.72 m tall, the legs reach the ground from the hip
const top = Math.max(...[...PERSON.body, ...PERSON.head].map((b) => b.at[1] + b.size[1] / 2));
assert.ok(Math.abs(top - 1.715) < 0.01, String(top));
assert.ok(Math.abs(PERSON.hip + PERSON.leg[0].at[1] - PERSON.leg[0].size[1] / 2 - 0.02) < 0.03);
// a stretch from the start: clipped to 20 m in, not dropped
const l2 = new Float32Array(N); for (let i = 0; i <= 30; i++) l2[i] = 2;
const st = pavementPeople(geo, { left: l2, right: new Float32Array(N) }, () => true, rand);
assert.ok(st.length > 10 && st.every((p) => p.a === 20 && p.b === 300));
console.log('people ok');
