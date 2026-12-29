import assert from 'node:assert/strict';
import { pavementPeople, personAt, personMesh, hairOf, buildOf, PERSON, HAIRS, SHIRTS, SKIN, TROUSERS } from '../../simbici/web/people.js';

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
// the figure: 1.75 m tall; the leg reaches the ground from the hip, the arm hangs to the thigh;
// the hair and the hands take the person's tone, the rest the instance's colour or their own
const fig = personMesh(), ys = (m) => Array.from({ length: m.pos.length / 3 }, (_, i) => m.pos[3 * i + 1]);
assert.ok(Math.abs(Math.max(...ys(fig.head)) - 1.75) < 0.005);
assert.ok(Math.abs(PERSON.hip + Math.min(...ys(fig.leg))) < 0.005);
assert.ok(Math.abs(Math.min(...ys(fig.body)) - PERSON.hip) < 0.05);
const hand = PERSON.shoulder + Math.min(...ys(fig.arm));
assert.ok(hand > 0.7 && hand < 0.8, String(hand));
for (const k of ['head', 'arm']) assert.ok([...fig[k].paint].includes(-1) && [...fig[k].paint].includes(1), k);
assert.ok(![...fig.body.paint].includes(-1) && [...fig.leg.paint].includes(0));
// the budget: a person drawn (two legs, two arms) in under 300 triangles
const ntri = (m) => m.pos.length / 9;
assert.ok(ntri(fig.body) + ntri(fig.head) + 2 * ntri(fig.leg) + 2 * ntri(fig.arm) < 300);
// sizes: 1.58-1.89 m, varied, the same each time
const sizes = ppl.map((p) => buildOf(p));
assert.ok(sizes.every(([w, t]) => t >= 0.9 && t <= 1.08 && w >= 0.8 && w <= 1.3));
assert.ok(Math.max(...sizes.map((x) => x[1])) - Math.min(...sizes.map((x) => x[1])) > 0.08);
assert.deepEqual(buildOf(ppl[0]), buildOf(ppl[0]));
// hair: a colour each, dark for darker skins
assert.ok(ppl.every((p) => hairOf(p) >= 0 && hairOf(p) < HAIRS.length));
assert.ok(ppl.filter((p) => p.skin >= 3).every((p) => hairOf(p) <= 1));
// a stretch from the start: clipped to 20 m in, not dropped
const l2 = new Float32Array(N); for (let i = 0; i <= 30; i++) l2[i] = 2;
const st = pavementPeople(geo, { left: l2, right: new Float32Array(N) }, () => true, rand);
assert.ok(st.length > 10 && st.every((p) => p.a === 20 && p.b === 300));
console.log('people ok');
