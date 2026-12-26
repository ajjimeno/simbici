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
