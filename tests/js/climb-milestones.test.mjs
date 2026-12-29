// Climb milestones (simbici/web/climb-milestones.js) under node, run by tests/test_climb_milestones.py:
// the marks, no second firing on jitter or riding back, a new attempt per climb, uncategorised
// climbs ignored, the top, and the badge and spoken texts in en / es and in both unit systems.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const web = new URL('../../simbici/web/', import.meta.url);
const M = await import(new URL('climb-milestones.js', web));
const i18n = await import(new URL('i18n.js', web));
const { ClimbMilestones, categorised, marks, badge } = M;
const { t, fmt, _install, _installUnits } = i18n;

// A climb 2000 m long starting at route distance 1000 m; `d` is the ride distance.
const LEN = 2000, START = 1000;
const climb = (d, extra = {}) => (d < START ? { phase: 'next', id: 'c1', index: 1, count: 2, category: 'Cat 3', length_m: LEN, in_m: START - d }
  : d >= START + LEN ? null
  : { phase: 'on', id: 'c1', index: 1, count: 2, category: 'Cat 3', length_m: LEN, to_top_m: Math.round(START + LEN - d),
      time_s: (d - START) / 5, pb_s: 420, vs_pb_s: -3, ...extra });
const ride = (m, ds, extra) => ds.flatMap(d => m.update({ climb: climb(d, extra), distance: d, elapsed: 100 + d / 5 }));
const pcts = (evs) => evs.map(e => (e.kind === 'top' ? 'top' : e.pct));

// --- the marks
assert.deepEqual(marks(10), [10, 20, 30, 40, 50, 60, 70, 80, 90]);
assert.deepEqual(marks(25), [25, 50, 75]);
assert.ok(categorised({ category: 'HC' }) && categorised({ category: 'Cat 4' }));
assert.ok(!categorised({ category: 'Uncategorised' }) && !categorised(null));

// --- every 10 %, each once, and the top
{
  const m = new ClimbMilestones();
  const ds = []; for (let d = 900; d <= 3100; d += 20) ds.push(d);
  const evs = ride(m, ds);
  assert.deepEqual(pcts(evs), [10, 20, 30, 40, 50, 60, 70, 80, 90, 'top']);
  const e30 = evs[2];
  assert.equal(e30.to_go_m, 1400);
  assert.equal(e30.vs_pb_s, -3);
  const top = evs.at(-1);
  assert.ok(Math.abs(top.time_s - 400) <= 5, `time at the top ${top.time_s}`);
  assert.equal(top.pb_s, 420);
  assert.ok(top.vs_pb_s < -15 && top.vs_pb_s > -25, `vs best ${top.vs_pb_s}`);
  // and then nothing more, riding on
  assert.deepEqual(ride(m, [3200, 3300, 4000]), []);
}

// --- threshold exactly, and jitter around it (GPS-like back and forth): once
{
  const m = new ClimbMilestones();
  assert.deepEqual(pcts(ride(m, [START, START + 199])), []);
  assert.deepEqual(pcts(ride(m, [START + 200])), [10]);             // 10 % exactly
  assert.deepEqual(pcts(ride(m, [START + 198, START + 201, START + 197, START + 202, START + 199, START + 203])), []);
}

// --- riding back down (a route that loops back) and up again: nothing fires twice
{
  const m = new ClimbMilestones();
  assert.deepEqual(pcts(ride(m, [START, 1500, 1700])), [20, 30]);
  assert.deepEqual(pcts(ride(m, [1600, 1300, 1100, 900, 950])), []);   // back down, off its foot
  assert.deepEqual(pcts(ride(m, [1100, 1400, 1650, 1700, 1820])), [40]);   // only what is new
  assert.ok(m.passed(30) && m.passed(40) && !m.passed(50));
}

// --- jitter over the top: one summit
{
  const m = new ClimbMilestones(25);
  const evs = ride(m, [START, 1600, 2200, 2700, 2990, 3005, 2995, 3010, 2998, 3030]);
  assert.deepEqual(pcts(evs), [25, 50, 75, 'top']);
}

// --- several marks between two states: the highest only (no burst)
{
  const m = new ClimbMilestones();
  assert.deepEqual(pcts(ride(m, [START, 1750])), [30]);
  assert.ok(m.passed(10) && m.passed(20) && m.passed(30));
}

// --- joined part-way (a rejoin): marks behind are not announced
{
  const m = new ClimbMilestones();
  assert.deepEqual(pcts(ride(m, [2100, 2150, 2210])), [60]);
}

// --- a new climb, and the same climb a lap later, start afresh; reset() too
{
  const m = new ClimbMilestones();
  ride(m, [START, 1300, 3050]);
  const c2 = (d) => ({ phase: 'on', id: 'c2', index: 2, count: 2, category: 'HC', length_m: 1000, to_top_m: 6000 - d, time_s: 1 });
  const evs = [5000, 5100, 5300].flatMap(d => m.update({ climb: c2(d), distance: d, elapsed: d }));
  assert.deepEqual(pcts(evs), [10, 30]);
  // the first climb again on lap 2 (a loop of 10 km): a new attempt
  const lap = (d) => ({ ...climb(d - 10000), id: 'c1' });
  const again = [11000, 11300, 11500].flatMap(d => m.update({ climb: lap(d), distance: d, elapsed: d }));
  assert.deepEqual(pcts(again), [10, 20]);
  m.reset();
  assert.deepEqual(pcts(ride(m, [START, 1250])), [10]);
}

// --- straight from one climb onto the next: the first one's top still counts
{
  const m = new ClimbMilestones(25);
  ride(m, [START, 2900]);
  const next = { phase: 'on', id: 'c2', index: 2, count: 2, category: 'Cat 4', length_m: 500, to_top_m: 495, time_s: 0 };
  assert.deepEqual(pcts(m.update({ climb: next, distance: 3005, elapsed: 800 })), ['top']);
}

// --- a teleport past the top (a rejoin further on) is not a summit
{
  const m = new ClimbMilestones();
  ride(m, [START, 1300]);
  assert.deepEqual(ride(m, [8000]), []);
}

// --- uncategorised climbs: nothing at all
{
  const m = new ClimbMilestones();
  const ds = []; for (let d = START; d <= 3100; d += 50) ds.push(d);
  assert.deepEqual(ride(m, ds, { category: 'Uncategorised' }), []);
  assert.equal(m.attempt, null);
}

// --- the badge: en / es, metric / imperial
const load = (l) => JSON.parse(readFileSync(new URL(`locales/${l}.json`, web)));
_install({ en: load('en'), es: load('es') }, 'en');
_installUnits('metric');
const dur = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;
const gap = (s) => `${s < 0 ? '−' : '+'}${dur(Math.abs(s))}`;
const ctx = { t, fmt, dur, gap };
const mark = { kind: 'mark', pct: 30, to_go_m: 2100, time_s: 200, vs_pb_s: -15 };
let b = badge(mark, ctx);
assert.equal(b.text, '30% · 2.1 km to go');
assert.equal(b.gap, '−0:15 vs best');
assert.ok(b.ahead);
assert.equal(badge({ ...mark, to_go_m: 450, vs_pb_s: null }, ctx).text, '30% · 450 m to go');
assert.equal(badge({ ...mark, vs_pb_s: null }, ctx).gap, null);
b = badge({ kind: 'top', time_s: 754, pb_s: 769, vs_pb_s: -15 }, ctx);
assert.equal(b.text, 'Summit! 12:34');
assert.equal(b.gap, '(PB −0:15)');
assert.equal(b.cls, 'top');
assert.equal(badge({ kind: 'top', time_s: 754, pb_s: null, vs_pb_s: null }, ctx).gap, null);
_installUnits('imperial');
assert.equal(badge(mark, ctx).text, '30% · 1.3 mi to go');
_installUnits('metric');
_install({}, 'es');
assert.equal(badge(mark, ctx).text.replace(/\s/g, ' '), '30 % · faltan 2,1 km');   // a no-break space before %
assert.equal(badge({ kind: 'top', time_s: 754, vs_pb_s: 4 }, ctx).text, '¡Cima! 12:34');
_install({}, 'en');

// --- what is said (ride-assist.js), in the rider's units and language
const { climbLine } = await import(new URL('ride-assist.js', web));
assert.equal(climbLine(mark), '30 percent. 2.1 kilometres to go.');
assert.equal(climbLine({ ...mark, to_go_m: 1000 }), '30 percent. 1 kilometre to go.');
assert.equal(climbLine({ ...mark, to_go_m: 444 }), '30 percent. 440 metres to go.');
assert.equal(climbLine({ kind: 'top', time_s: 754, vs_pb_s: -15 }), 'Summit! 12 minutes 34 seconds. 15 seconds faster than your best.');
assert.equal(climbLine({ kind: 'top', time_s: 754, vs_pb_s: 61 }), 'Summit! 12 minutes 34 seconds. 1 minute 1 second slower than your best.');
assert.equal(climbLine({ kind: 'top', time_s: 60, vs_pb_s: null }), 'Summit! 1 minute.');
_installUnits('imperial');
assert.equal(climbLine(mark), '30 percent. 1.3 miles to go.');
assert.equal(climbLine({ ...mark, to_go_m: 200 }), '30 percent. 650 feet to go.');
_installUnits('metric');
_install({}, 'es');
assert.equal(climbLine(mark), '30 por ciento. Quedan 2,1 kilómetros.');
assert.equal(climbLine({ kind: 'top', time_s: 754, vs_pb_s: 0.4 }), '¡Cima! 12 minutos 34 segundos. Igual que tu mejor marca.');
_install({}, 'en');

// the plan's gap: pro rata by distance; none near the foot or without a plan
assert.equal(M.planGap(10, 600, 0.01), null);
assert.equal(M.planGap(320, 600, 0.5), 20);           // 5 min planned for half: 20 s behind
assert.equal(M.planGap(280, 600, 0.5), -20);
assert.equal(M.planGap(700, 600, 1.2), 100);          // past the top: the whole plan
assert.equal(M.planGap(100, 0, 0.5), null);

console.log('climb milestones: ok');
