// Climb milestones: on a categorised climb, an event each time the rider passes another 10 %
// (or 25 %) of its length, and one at the top. Pure (no DOM, no 3D): fed the ride state's
// `climb` (segments.py SegmentTracker.state), the ride distance and the elapsed time, it says
// what was just passed. The HUD (app.js), the voice (ride-assist.js) and the phone companion
// show what it returns.
//
// Each milestone fires once per attempt at a climb: the progress kept is the furthest reached
// (riding back down, or the distance jittering around a mark, fires nothing again), and an
// attempt is the climb plus where it starts on the ride, so a loop route's next lap is a new
// one. reset() when a ride starts or is rejoined.

export const MODES = ['off', 'visual', 'voice'];
export const STEPS = [10, 25];

/** Climbs with a category get milestones; "Uncategorised" ones (and none) do not. */
export const categorised = (c) => !!c && !!c.category && c.category !== 'Uncategorised';

/** The marks of a step, in %: 10 -> [10, 20, ... 90]; 25 -> [25, 50, 75]. */
export const marks = (step) => { const out = []; for (let p = step; p < 100; p += step) out.push(p); return out; };

const SUMMIT_SLACK_M = 25;     // the top counts once you are this close past the last "on" sample
const JUMP_M = 300;            // a bigger jump than this (a rejoin, a teleport) is not riding over the top

export class ClimbMilestones {
  constructor(step = 10) { this.setStep(step); this.reset(); }

  setStep(step) { this.step = STEPS.includes(Number(step)) ? Number(step) : 10; }

  /** Forget everything: a new ride, a restart or a rejoin. */
  reset() { this.cur = null; }

  /** The attempt in progress, for drawing the bar: { key, best (0..1), passed: Set of % } or null. */
  get attempt() { return this.cur; }

  /** Has mark `pct` been passed on the climb being ridden? */
  passed(pct) { return !!this.cur && this.cur.passed.has(pct); }

  /**
   * One ride state. { climb, distance, elapsed } (climb as in the ride state, may be null).
   * Returns a list of events, usually empty:
   *   { kind: 'mark', pct, to_go_m, time_s, vs_pb_s, pb_s, climb }
   *   { kind: 'top', time_s, pb_s, vs_pb_s, climb }
   */
  update({ climb: c, distance, elapsed }) {
    const out = [];
    const on = c && c.phase === 'on' && categorised(c) && c.length_m > 0;
    const a = this.cur;
    if (on) {
      const doneM = Math.max(0, c.length_m - c.to_top_m);
      const start = distance - doneM;
      const key = `${c.id ?? c.name}|${c.index}`;
      // the same attempt unless it is another climb, or this one again a lap later
      if (!a || a.key !== key || Math.abs(a.start - start) > Math.max(50, c.length_m * 0.2)) {
        if (a) out.push(...this._leave(a, distance, elapsed));   // straight from one climb onto the next
        this.cur = this._begin(c, key, start, doneM);
        return out;
      }
      if (a.topped) return out;          // jitter back onto the last metres after the top
      const frac = Math.min(1, doneM / c.length_m);
      if (frac > a.best) {
        a.best = frac;
        const crossed = marks(this.step).filter(p => !a.passed.has(p) && frac * 100 >= p - 1e-9);
        crossed.forEach(p => a.passed.add(p));
        if (crossed.length) {            // several at once (a long gap between states): the highest only
          out.push({ kind: 'mark', pct: crossed[crossed.length - 1], to_go_m: Math.max(0, c.to_top_m),
                     time_s: c.time_s, vs_pb_s: c.vs_pb_s ?? null, pb_s: c.pb_s ?? null, climb: c });
        }
      }
      a.last = { distance, elapsed, time_s: c.time_s, to_top_m: c.to_top_m };
      a.climb = c;
      if (c.to_top_m <= 0) out.push(this._top(a, distance, elapsed));
      return out;
    }
    // off the climb (or on another, uncategorised one): over the top, or back off its foot?
    if (a) out.push(...this._leave(a, distance, elapsed));
    return out;
  }

  _leave(a, distance, elapsed) {
    if (a.topped || distance == null) return [];
    const moved = distance - a.last.distance;
    return distance >= a.start + a.length - SUMMIT_SLACK_M && moved >= 0 && moved < JUMP_M ? [this._top(a, distance, elapsed)] : [];
  }

  _begin(c, key, start, doneM) {
    // joined part-way (a rejoin, the first state of the ride): marks already behind count as
    // passed, quietly; only the ones ahead fire
    const frac = Math.min(1, doneM / c.length_m);
    const passed = new Set(marks(this.step).filter(p => frac * 100 >= p));
    return { key, start, length: c.length_m, best: frac, passed, topped: false, climb: c,
             last: { distance: start + doneM, elapsed: null, time_s: c.time_s, to_top_m: c.to_top_m } };
  }

  _top(a, distance, elapsed) {
    a.topped = true; a.best = 1;
    marks(this.step).forEach(p => a.passed.add(p));
    // the time at the top: the last time on the climb plus the bit to the top at the pace since
    let time = a.last.time_s;
    if (time != null && a.last.elapsed != null && elapsed != null && distance > a.last.distance) {
      const f = Math.min(1, Math.max(0, a.last.to_top_m) / (distance - a.last.distance));
      time += (elapsed - a.last.elapsed) * f;
    }
    time = time == null ? null : Math.round(time * 10) / 10;
    const pb = a.climb.pb_s ?? null;
    return { kind: 'top', time_s: time, pb_s: pb, vs_pb_s: pb != null && time != null ? Math.round((time - pb) * 10) / 10 : null,
             climb: a.climb };
  }
}

/** What the HUD and the phone show for an event: { text, gap (vs best, or null), cls }.
 *  `t`, `fmt`, `dur` (seconds -> "12:34") and `gap` (seconds -> "−0:15") are the caller's
 *  (i18n.js and its time formats), so this stays free of the DOM. */
export function badge(ev, { t, fmt, dur, gap }) {
  if (ev.kind === 'top') {
    const time = ev.time_s != null ? dur(ev.time_s) : '';
    return { text: t('hud.climb.summit', { time }).trim(), cls: 'top',
             gap: ev.vs_pb_s != null ? t('hud.climb.summit_pb', { gap: gap(ev.vs_pb_s) }) : null,
             ahead: ev.vs_pb_s != null && ev.vs_pb_s <= 0.5 };
  }
  return { text: t('hud.climb.mark', { pct: fmt.pct(ev.pct / 100), dist: fmt.distanceAuto(ev.to_go_m) }), cls: 'mark',
           gap: ev.vs_pb_s != null ? t('hud.climb.vs_best', { gap: gap(ev.vs_pb_s) }) : null,
           ahead: ev.vs_pb_s != null && ev.vs_pb_s <= 0.5 };
}

// How far behind (+ s) or ahead (−) of a climb's plan a rider is: the plan's time (planS) taken
// pro rata by the share of the climb done; null near its foot (under 3 %), where a few seconds
// either way would read as a big gap, or without a time.
export function planGap(timeS, planS, done) {
  if (!(done > 0.03) || !(timeS >= 0) || !(planS > 0)) return null;
  return timeS - planS * Math.min(1, done);
}
