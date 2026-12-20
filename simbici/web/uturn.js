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
const EASE = 7;                     // m to swing from the lane out to the edge, and back
const STEP = 0.25;                  // m between the path's points

const smooth = (t) => { t = Math.max(0, Math.min(1, t)); return t * t * (3 - 2 * t); };

// The turn's radius on a road of half-width `half` (m) for a rider in `lane`: as wide as the
// road allows, keeping 0.5 m from its edges, at most 4 m, never inside the lane (nor 1.2 m).
export function uturnRadius(half, lane) {
  return Math.min(4, Math.max(1.2, Math.abs(lane), half - 0.5));
}

// The path for a rider in `lane` (m to the side, + the same side as v), radius R, its far
// point `apex` m past the turn: {u, v, s, P}, s the length along it up to each point.
export function uturnPath(lane, R, apex = 0, W = UTURN_W) {
  const sg = lane > 0 ? 1 : -1;      // the side ridden up on (no lane: as a rider keeping right)
  const c = apex - R, out = sg * R;
  const u = [], v = [];
  const push = (a, b) => { u.push(a); v.push(b); };
  // up: in the lane, then out to the edge over the last EASE metres before the half circle
  for (let x = -W; x < c; x += STEP) push(x, lane + (out - lane) * smooth((x - (c - EASE)) / EASE));
  // the half circle, through (apex, 0)
  const n = Math.max(8, Math.ceil(Math.PI * R / STEP));
  for (let k = 0; k <= n; k++) { const th = Math.PI * k / n; push(c + R * Math.sin(th), out * Math.cos(th)); }
  // down: from the other edge back into the lane of the way down (-lane)
  for (let x = c - STEP; x >= -W - 1e-9; x -= STEP) push(x, -out + (-lane + out) * (1 - smooth((x - (c - EASE)) / EASE)));
  const s = new Float64Array(u.length);
  for (let i = 1; i < u.length; i++) s[i] = s[i - 1] + Math.hypot(u[i] - u[i - 1], v[i] - v[i - 1]);
  return { u: Float64Array.from(u), v: Float64Array.from(v), s, P: s[s.length - 1], W };
}

// [u, v] on the path at ride offset `off` (-W .. W metres from the turn); `ahead` m further
// along the path (negative: back), for the direction.
export function uturnAt(path, off, ahead = 0) {
  const { u, v, s, P, W } = path;
  const t = Math.max(0, Math.min(P, (off + W) / (2 * W) * P + ahead));
  let lo = 0, hi = s.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (s[m] <= t) lo = m; else hi = m; }
  const f = s[hi] > s[lo] ? (t - s[lo]) / (s[hi] - s[lo]) : 0;
  return [u[lo] + (u[hi] - u[lo]) * f, v[lo] + (v[hi] - v[lo]) * f];
}

// Where an out-and-back turning at `turn` m (repeated every 2 × turn) puts ride distance
// `dist` relative to a turn: {top: true at the top, false back at the start; off: m from
// it, -W .. W}, or null away from them. The very start is no turn.
export function uturnNear(dist, turn, W = UTURN_W) {
  if (!(turn > 2 * W) || !(dist >= 0)) return null;
  const p = 2 * turn, m = dist % p;
  if (Math.abs(m - turn) <= W) return { top: true, off: m - turn, k: Math.floor(dist / p) };
  if (dist > W && m <= W) return { top: false, off: m, k: Math.floor(dist / p) };
  if (m >= p - W) return { top: false, off: m - p, k: Math.floor(dist / p) + 1 };
  return null;
}
