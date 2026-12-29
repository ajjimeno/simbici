// The minimap close up: the streets around the rider (side-roads.js SideRoads) and the route,
// heading up, so a junction or a turn ahead reads at a glance; the whole route is the other view
// (app.js drawMinimap; a tap on the map switches). No three.js here (tests/js/minimap.test.mjs).

export const LOCAL_SPAN = 1200;     // m across the map
const AHEAD = 0.62;                 // the rider sits this far down the map: more road ahead than behind

// A projection for a map `size` px square: the rider at (cx, cz), heading (fx, fz) (a unit
// vector in the world's x-east, z-south ground plane) up. Returns (x, z) -> [px, py].
export function localProjection(cx, cz, fx, fz, size, span = LOCAL_SPAN) {
  const s = size / span, ox = size / 2, oy = size * AHEAD;
  return (x, z) => {
    const dx = x - cx, dz = z - cz;
    const along = dx * fx + dz * fz, side = -dx * fz + dz * fx;     // right of the heading: +
    return [ox + side * s, oy - along * s];
  };
}

// Draw it. g: a 2D context, size: px; view: { cx, cz, fx, fz, roads (a SideRoads or null),
// route: { x, z, n } (the route's points), at (the index the rider has reached), dots:
// [{ x, z, color, big }] }.
export function drawLocalMap(g, size, view) {
  const P = localProjection(view.cx, view.cz, view.fx, view.fz, size), s = size / LOCAL_SPAN;
  const reach = LOCAL_SPAN * 0.75;      // the map's corners from the rider (with room to spare)
  const near = (box) => box[2] > view.cx - reach && box[0] < view.cx + reach && box[3] > view.cz - reach && box[1] < view.cz + reach;
  g.lineCap = g.lineJoin = 'round';
  // the streets: grey, by their width (paths thinner and fainter)
  for (const r of view.roads?.roads || []) {
    if (!near(r.box)) continue;
    g.strokeStyle = r.look === 3 ? 'rgba(255,255,255,.16)' : 'rgba(255,255,255,.3)';
    g.lineWidth = Math.max(1, Math.min(5, r.half * 2 * s));
    g.beginPath();
    for (let i = 0; i < r.n; i++) { const [x, y] = P(r.x[i], r.z[i]); if (i) g.lineTo(x, y); else g.moveTo(x, y); }
    g.stroke();
  }
  // the route: done in the accent colour, ahead in white
  const R = view.route, line = (a, b, style) => {
    if (b <= a) return;
    g.strokeStyle = style; g.lineWidth = 4; g.beginPath();
    let on = false;
    for (let i = a; i <= b; i++) {
      if (Math.abs(R.x[i] - view.cx) > reach || Math.abs(R.z[i] - view.cz) > reach) { on = false; continue; }
      const [x, y] = P(R.x[i], R.z[i]);
      if (on) g.lineTo(x, y); else g.moveTo(x, y);
      on = true;
    }
    g.stroke();
  };
  const at = Math.max(0, Math.min(R.n - 1, view.at));
  line(at, R.n - 1, 'rgba(255,255,255,.85)');
  line(0, Math.min(R.n - 1, at + 1), '#ff6a13');
  for (const d of view.dots || []) {
    const [x, y] = P(d.x, d.z);
    g.fillStyle = d.color; g.beginPath(); g.arc(x, y, d.big ? 4.5 : 3, 0, 7); g.fill();
  }
  // the rider: an arrow pointing up (the way they ride)
  const ox = size / 2, oy = size * AHEAD;
  g.fillStyle = '#fff'; g.strokeStyle = '#ff6a13'; g.lineWidth = 2;
  g.beginPath(); g.moveTo(ox, oy - 9); g.lineTo(ox + 6.5, oy + 6); g.lineTo(ox, oy + 2.5); g.lineTo(ox - 6.5, oy + 6); g.closePath();
  g.fill(); g.stroke();
}
