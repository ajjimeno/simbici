// The U-turn at the top of an out-and-back (and back at the start of a repeated one), as a
// path across the road instead of a spin on the spot. In the road's own frame at the turn
// (u metres on along the road, v metres to the side of the way up, the same side as a
// positive lane), the rider rides up in their lane, swings out to the edge, turns through a
// half circle as wide as the road allows (its far point `apex` metres past the turn: onto the
// road drawn past the end where there is one) and comes back down in the lane of the way down.
// The ride distance within UTURN_W metres either side of the turn is spread evenly over
// the path, a little longer than the 2 × UTURN_W metres it replaces.
// No three.js here: plain numbers (tests/js/uturn.test.mjs runs it under node).

export const UTURN_W = 35;          // m of ride before and after the turn drawn on the path
export const EASE = 7;                    // m to swing from the lane out to the edge, and back
const STEP = 0.25;                  // m between the path's points

const smooth = (t) => { t = Math.max(0, Math.min(1, t)); return t * t * (3 - 2 * t); };

// The turn's radius on a road of half-width `half` (m) for a rider in `lane`: as wide as the
// road allows, keeping 0.5 m from its edges, at most 4 m, never inside the lane (nor 1.2 m).
export function uturnRadius(half, lane) {
  return Math.min(4, Math.max(1.2, Math.abs(lane), half - 0.5));
}

// The path for a rider in `lane` (m to the side, + the same side as v), radius R, its far
// point `apex` m past the turn, from `before` m before the turn (0: a rider who turned around
// where they were, the whole turn ahead of them) to W m back down: {u, v, s, P, W, before},
// s the length along it up to each point.
export function uturnPath(lane, R, apex = 0, W = UTURN_W, before = W) {
  const sg = lane > 0 ? 1 : -1;      // the side ridden up on (no lane: as a rider keeping right)
  const c = apex - R, out = sg * R;
  const u = [], v = [];
  const push = (a, b) => { u.push(a); v.push(b); };
  // up: in the lane, then out to the edge over the last EASE metres before the half circle
  const e1 = Math.max(1e-6, Math.min(EASE, c + before));
  for (let x = -before; x < c; x += STEP) push(x, lane + (out - lane) * smooth((x - (c - e1)) / e1));
  // the half circle, through (apex, 0)
  const n = Math.max(8, Math.ceil(Math.PI * R / STEP));
  for (let k = 0; k <= n; k++) { const th = Math.PI * k / n; push(c + R * Math.sin(th), out * Math.cos(th)); }
  // down: from the other edge back into the lane of the way down (-lane), ending W m back
  const e2 = Math.max(1e-6, Math.min(EASE, c + W));
  const down = (x) => -out + (-lane + out) * (1 - smooth((x - (c - e2)) / e2));
  for (let x = c - STEP; x > -W + 1e-6; x -= STEP) push(x, down(x));
  push(-W, -lane);
  const s = new Float64Array(u.length);
  for (let i = 1; i < u.length; i++) s[i] = s[i - 1] + Math.hypot(u[i] - u[i - 1], v[i] - v[i - 1]);
  return { u: Float64Array.from(u), v: Float64Array.from(v), s, P: s[s.length - 1], W, before };
}

// [u, v] on the path at ride offset `off` (-before .. W metres from the turn); `ahead` m
// further along the path (negative: back), for the direction.
export function uturnAt(path, off, ahead = 0) {
  const { u, v, s, P, W, before } = path;
  const t = (off + before) / (before + W) * P + ahead;
  const n = s.length - 1;
  // past either end: on along its first or last piece, so a direction taken there is the path's
  if (t < 0 || t > P) {
    const [i, j, k] = t < 0 ? [0, 1, t] : [n, n - 1, P - t];      // k < 0: metres beyond point i, away from j
    const L = Math.abs(s[j] - s[i]) || 1;
    return [u[i] + (u[j] - u[i]) / L * k, v[i] + (v[j] - v[i]) / L * k];
  }
  let lo = 0, hi = n;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (s[m] <= t) lo = m; else hi = m; }
  const f = s[hi] > s[lo] ? (t - s[lo]) / (s[hi] - s[lo]) : 0;
  return [u[lo] + (u[hi] - u[lo]) * f, v[lo] + (v[hi] - v[lo]) * f];
}

// The turn of a rider who turned around where they were (the handlebar's ↓ twice): a half
// circle begun at once from their lane (radius at most 2.5 m), ending towards the far side
// of the road (`half` m from the middle: lane + 2 R), then eased into the lane of the way
// down (-lane) and on to W m back. Nothing is ridden on past the turn, so the path is only
// the half circle's few metres longer than the W metres of ride it stands for.
export function uturnPathHere(lane, half, W = 150, maxR = 2.5) {
  const sg = lane > 0 ? -1 : 1;      // the way it turns: across the road, towards the other lane
  const far = Math.max(Math.abs(lane), half - 0.5);
  const R = Math.max(0.5, Math.min(2.5, maxR, Math.max(Math.abs(lane), (far + Math.abs(lane)) / 2)));
  const cv = lane + sg * R, end = cv + sg * R;     // the circle's centre and where it ends
  const u = [], v = [];
  const n = Math.max(8, Math.ceil(Math.PI * R / STEP));
  for (let k = 0; k <= n; k++) { const th = Math.PI * k / n; u.push(R * Math.sin(th)); v.push(cv - sg * R * Math.cos(th)); }
  const e = Math.min(12, W);       // back into the lane gently: across up to 3 m
  for (let x = -STEP; x > -W + 1e-6; x -= STEP) { u.push(x); v.push(end + (-lane - end) * smooth(-x / e)); }
  u.push(-W); v.push(-lane);
  const s = new Float64Array(u.length);
  for (let i = 1; i < u.length; i++) s[i] = s[i - 1] + Math.hypot(u[i] - u[i - 1], v[i] - v[i - 1]);
  return { u: Float64Array.from(u), v: Float64Array.from(v), s, P: s[s.length - 1], W, before: 0 };
}

// Where an out-and-back turning at `turn` m (repeated every 2 × turn) puts ride distance
// `dist` relative to a turn: {top: true at the top, false back at the start; off: m from
// it, -W .. W; k: the lap}, or null away from them. The very start is no turn. manual: the
// rider turned around at `turn` (it is behind them already): only after it, and no repeats.
export function uturnNear(dist, turn, W = UTURN_W, manual = false) {
  if (!(turn > 0) || !(W > 0) || !(dist >= 0)) return null;
  if (manual) return dist >= turn && dist <= turn + W ? { top: true, off: dist - turn, k: 0 } : null;
  const p = 2 * turn, m = dist % p;
  if (Math.abs(m - turn) <= W) return { top: true, off: m - turn, k: Math.floor(dist / p) };
  if (dist > W && m <= W) return { top: false, off: m, k: Math.floor(dist / p) };
  if (m >= p - W) return { top: false, off: m - p, k: Math.floor(dist / p) + 1 };
  return null;
}
