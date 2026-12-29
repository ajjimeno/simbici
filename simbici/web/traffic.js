// Cars coming the other way on the road ridden: spawned ahead of the rider, driving toward and
// past them in the other lane, dropped once behind. Distances are along the route (d); the
// cars drive toward smaller d. No three.js here (tests/js/traffic.test.mjs).

export const AHEAD = 700;        // m ahead where cars appear (beyond the near tiles' detail)
export const BEHIND = 120;       // m behind where they go
const FIRST = 40;                // m ahead of the rider, the nearest car on a fresh road

export class Traffic {
  // rand: () => 0..1; colours: how many colours to pick from
  constructor(rand = Math.random, colours = 12) {
    this.cars = []; this.rand = rand; this.colours = colours; this.gap = null;
  }
  // dt: s; at: the rider's d; road: { gapAt(d): mean m between cars there, speedAt(d): m/s,
  // length, loop }. Returns this.cars ([{ d, col }], nearest the rider first).
  update(dt, at, road) {
    const { gapAt, speedAt, length, loop } = road;
    for (const c of this.cars) c.d -= speedAt(c.d) * dt;
    // gone behind, off the road's start, or far ahead after a jump back
    this.cars = this.cars.filter((c) => c.d > at - BEHIND && (loop || c.d > 0) && c.d < at + AHEAD + 300);
    if (!this.cars.length) { this.gap = null; }
    let last = this.cars.length ? this.cars[this.cars.length - 1].d : at + FIRST - this.draw(gapAt(at + FIRST));
    for (;;) {
      this.gap ??= this.draw(gapAt(last));
      const d = last + this.gap;
      if (d > at + AHEAD || (!loop && d > length)) break;
      this.cars.push({ d, col: Math.floor(this.rand() * this.colours) });
      this.gap = null; last = d;
    }
    return this.cars;
  }
  // a gap: the mean's 0.35..1.65 (an exponential would bunch them into convoys)
  draw(mean) { return mean * (0.35 + 1.3 * this.rand()); }
  clear() { this.cars = []; this.gap = null; }
}

// Cars going your way that catch you up and pass: they appear PASS_FROM m behind (out of the
// chase camera's view), drive toward larger d at the road's speed and are dropped well ahead.
// Only where they are faster than the rider (by PASS_MIN m/s): a rider on a fast descent is
// not caught. As many as the oncoming flow (`gapAt` m apart at `speedAt`), one at a time on
// the way in. Distances along the route; no three.js.
export const PASS_FROM = 220;
const PASS_MIN = 2.5, PASS_GONE = 450;
export class Passing {
  constructor(rand = Math.random, colours = 12) { this.cars = []; this.rand = rand; this.colours = colours; this.wait = null; }
  // as Traffic.update, with the rider's speed (m/s); returns this.cars ([{ d, col }])
  update(dt, at, road, riderSpeed) {
    const { gapAt, speedAt, length, loop } = road;
    for (const c of this.cars) c.d += speedAt(c.d) * dt;
    this.cars = this.cars.filter((c) => c.d > at - PASS_FROM - 60 && c.d < at + PASS_GONE && (loop || c.d < length));
    const from = at - PASS_FROM, v = speedAt(Math.max(0, from));
    if (v < riderSpeed + PASS_MIN || (!loop && from < 0)) { this.wait = null; return this.cars; }
    // the time to the next: a gap's worth of road at their speed (its 0.35..1.65 as Traffic.draw)
    this.wait ??= gapAt(from) * (0.35 + 1.3 * this.rand()) / v;
    this.wait -= dt;
    if (this.wait <= 0) {
      this.cars.push({ d: from, col: Math.floor(this.rand() * this.colours) });
      this.wait = null;
    }
    return this.cars;
  }
  clear() { this.cars = []; this.wait = null; }
}

// Where a passing car is across the road (m from the centre line, + toward the rider's side):
// in its lane (`normal`), and swung out to leave the rider (at `lane`, + on that side) 1.5 m as it
// goes by, over the centre line if need be. `rel`: its d less the rider's. Out from 35 m behind,
// back in by 30 m ahead.
export function passOffset(rel, lane, normal) {
  const clear = lane - 2.4;           // half a car (0.9) and 1.5 m
  if (normal <= clear) return normal;
  const ease = (x) => x * x * (3 - 2 * x);
  const k = rel < 0 ? ease(Math.max(0, Math.min(1, (rel + 35) / 25))) : ease(Math.max(0, Math.min(1, (30 - rel) / 22)));
  return normal + (clear - normal) * k;
}

// How the traffic runs at a place: in a town (inTown), a car every 160 m at 40 km/h; out of
// town every 600 m at 70 km/h; on a narrow road (half-width under 2.6 m) every 1.5 km at 45.
export function trafficAt(inTown, half) {
  if (inTown) return { gap: 160, speed: 11 };
  if (half < 2.6) return { gap: 1500, speed: 12.5 };
  return { gap: 600, speed: 19.5 };
}

// Cyclists coming the other way (world.updateCyclists, the same Traffic flow): one every
// CYCLIST_GAP m on average, at a speed set by their own slope (`grade`: theirs, uphill +):
// 8 m/s on the flat, slower up (3.5 m/s at least), faster down (15 m/s at most), and they
// coast (cadence 0) on a real descent. Only the nearest CYCLISTS_SHOWN are drawn.
export const CYCLIST_GAP = 900;
export const CYCLISTS_SHOWN = 4;
export const CYCLISTS_NEAR = 400;    // m ahead: drawn from there
export function oncoming(grade) {
  const speed = grade > 0 ? Math.max(3.5, 8 - 70 * grade) : Math.min(15, 8 - 90 * grade);
  return { speed, cadence: grade < -0.035 ? 0 : 86 };
}
