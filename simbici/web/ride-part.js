// Ride a part of a route (the ride setup's From / To): the client's copy of the server's
// route.part_of, and the places a part can start and end: the start, the foot of each climb,
// the top of each climb, the finish.

// The point at distance d along pts (interpolated).
function cut(pts, d) {
  for (let i = 0; i + 1 < pts.length; i++) {
    const a = pts[i], b = pts[i + 1];
    if (a[3] <= d && d <= b[3]) {
      const f = b[3] <= a[3] ? 0 : (d - a[3]) / (b[3] - a[3]);
      return [0, 1, 2].map((k) => a[k] + (b[k] - a[k]) * f).concat(d);
    }
  }
  return d >= pts[pts.length - 1][3] ? pts[pts.length - 1].slice() : pts[0].slice();
}

const round1 = (x) => Math.round(x * 10) / 10;

// The part of point-to-point route r from d0 to d1 metres: distances from the part's start, the
// server's id ("<id>:part:<d0>-<d1>"), base_id, part [d0, d1], and the climbs wholly inside it
// moved to the part's distances (keeping their ids). The route itself when the part is all of
// it or under 100 m. A part of a loop is ridden from one place to another (no laps).
export function partOf(r, d0, d1) {
  const pts = r.points || [];
  if (pts.length < 2) return r;
  const L = pts[pts.length - 1][3];
  d0 = Math.max(0, d0); d1 = Math.min(L, d1);
  if (!(d1 - d0 >= 100) || (d0 <= 1 && d1 >= L - 1)) return r;
  const keep = [cut(pts, d0), ...pts.filter((p) => p[3] > d0 && p[3] < d1), cut(pts, d1)]
    .map((p) => [p[0], p[1], p[2], round1(p[3] - d0)]);
  const climbs = (r.climbs || []).filter((c) => c.start_m >= d0 - 1 && c.end_m <= d1 + 1)
    .map((c) => ({ ...c, start_m: round1(c.start_m - d0), end_m: round1(c.end_m - d0) }));
  const km = (m) => (m / 1000).toFixed(1);
  return { ...r, id: `${r.id}:part:${Math.round(d0)}-${Math.round(d1)}`, base_id: r.id, part: [round1(d0), round1(d1)],
    points: keep, distance_m: round1(d1 - d0), climbs, name: `${r.name} (km ${km(d0)}-${km(d1)})`,
    turnaround_m: undefined, out_and_back: false, loop: false };
}

// Where a part can start and end: {from: [{m, kind: 'start' | 'foot', climb}], to: [{m, kind:
// 'top' | 'finish', climb}]}, climb its 1-based number; null for a route with no climbs.
export function partStops(r) {
  const pts = r.points || [], climbs = r.climbs || [];
  if (pts.length < 2 || !climbs.length) return null;
  const L = pts[pts.length - 1][3];
  const from = [{ m: 0, kind: 'start' }], to = [];
  climbs.forEach((c, i) => {
    if (c.start_m > 50) from.push({ m: c.start_m, kind: 'foot', climb: i + 1, id: c.id, top_ele: c.top_ele });
    if (c.end_m < L - 50) to.push({ m: c.end_m, kind: 'top', climb: i + 1, id: c.id, top_ele: c.top_ele });
  });
  to.push({ m: L, kind: 'finish' });
  return { from, to };
}

// A saved choice [d0, d1] that still fits route r (stops move when a route is re-imported):
// snapped to the nearest stops, or null for the whole route.
export function fitPart(r, part) {
  const s = partStops(r);
  if (!s || !Array.isArray(part)) return null;
  const near = (list, m) => list.reduce((b, x) => (Math.abs(x.m - m) < Math.abs(b.m - m) ? x : b));
  const a = near(s.from, part[0]).m, b = near(s.to, part[1]).m;
  const L = r.points[r.points.length - 1][3];
  if (b <= a || (a === 0 && b === L)) return null;
  return [a, b];
}
