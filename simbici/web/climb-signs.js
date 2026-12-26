// Climb signs: the roadside plates of the French and Spanish mountain passes on every
// categorised climb (Cat 4 to HC). Every kilometre (every mile in imperial units) a plate
// says how far it is to the top and how steep the next kilometre is, with a coloured band
// riders know: green under 4 %, blue to 7 %, red to 10 %, black from 10 %. At the top a
// summit sign with the climb's name and altitude, and a chequered line painted across the road.
//
// Pure: signPlan() works the signs out from the climbs (segments.py find_climbs, in ride
// distance: an out and back's way back has its own climbs) and the route as ridden; drawSign()
// paints one plate on a 2D canvas context. world.js places, batches and hides them.
import { t, fmt, unitSystem, unitLabel, toUnit, M_PER_MI } from './i18n.js';

export const BANDS = [[4, 'green', '#1f8a3b'], [7, 'blue', '#1f5fae'], [10, 'red', '#c8202c'], [Infinity, 'black', '#151515']];

/** The band a grade (%) gets: 'green' | 'blue' | 'red' | 'black'. */
export const band = (grade) => BANDS.find(([max]) => grade < max)[1];
export const bandColour = (name) => (BANDS.find(b => b[1] === name) || BANDS[0])[2];

/** Climbs that get signs: categorised ones (not "Uncategorised"). */
export const signed = (c) => !!c && !!c.category && c.category !== 'Uncategorised';

/** Elevation (m) at ride distance d over [lat, lon, ele, dist] points (clamped to the ends). */
export function eleAt(points, d) {
  const n = points.length;
  if (!n) return 0;
  if (d <= points[0][3]) return points[0][2];
  if (d >= points[n - 1][3]) return points[n - 1][2];
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (points[m][3] <= d) lo = m; else hi = m; }
  const a = points[lo], b = points[hi], f = b[3] > a[3] ? (d - a[3]) / (b[3] - a[3]) : 0;
  return a[2] + (b[2] - a[2]) * f;
}

/**
 * The signs of these climbs: [{ kind: 'km', d, n, unit, grade, band, label, climb } |
 * { kind: 'top', d, name, altitude, category, label, climb }], in ride order. `d` is the ride
 * distance (m) where it stands; a km sign stands n units before the top and gives the average
 * grade from there to the next sign (the last one: to the top). `name`: what to call the climb
 * (the route's name when it has a single one); names(c): a climb's own name (summits.py) or null. system: 'metric' | 'imperial' (default: in use);
 * category: how to show a category ("Cat 1" -> "Cat. 1" in Spanish).
 */
export function signPlan(climbs, points, { name = '', system = unitSystem(), category = (c) => c, names = () => null } = {}) {
  const list = (climbs || []).filter(signed);
  const step = system === 'imperial' ? M_PER_MI : 1000;
  const unit = unitLabel('distance', system);
  const out = [];
  list.forEach((c, i) => {
    const start = c.start_m, top = c.end_m;
    for (let n = Math.floor((top - start) / step + 1e-6); n >= 1; n--) {
      const d = top - n * step, next = Math.min(top, d + step);
      const grade = Math.round((eleAt(points, next) - eleAt(points, d)) / (next - d) * 1000) / 10;
      out.push({ kind: 'km', d, n, unit, grade, band: band(grade), climb: c.id,
                 label: t('climb_signs.km', { n, unit, grade: fmt.dec(grade, 1) }) });
    }
    // its own name (a pass or peak at the top: summits.py), else the route's when it is the only one
    const title = names(c) || (list.length === 1 && name ? name : t('climb_signs.climb_n', { n: i + 1 }));
    const altitude = `${fmt.dec(Math.round(toUnit('height', c.top_ele, system)), 0)} ${unitLabel('height', system)}`;
    out.push({ kind: 'top', d: top, name: title, altitude, category: category(c.category), climb: c.id,
               label: `${title} · ${altitude}` });
  });
  return out.sort((a, b) => a.d - b.d);
}

/** A route's name without what the Repeat choice adds: "Col (out and back ×3)" -> "Col". */
export const baseName = (name) => String(name || '').replace(/\s*\(out and back[^)]*\)\s*$/, '');

// ------------------------------------------------------------- drawing --
// Plates are drawn into cells of a texture atlas (world.js). Sizes in canvas pixels.
export const CELL = { w: 128, h: 160 };      // a km plate; the summit plate is two cells wide

function fit(g, text, max, size, weight = 'bold') {
  let s = size;
  do { g.font = `${weight} ${s}px system-ui, -apple-system, "Segoe UI", sans-serif`; s -= 2; } while (s > 8 && g.measureText(text).width > max);
}

/** Paint a sign on g, in the cell at (x, y) of size (w, h) (scale: canvas px per CELL px). */
export function drawSign(g, s, x, y, w, h) {
  const k = h / CELL.h;
  g.save();
  g.translate(x, y);
  g.fillStyle = '#f4f4f0'; g.fillRect(0, 0, w, h);
  g.textAlign = 'center'; g.textBaseline = 'middle';
  if (s.kind === 'km') {
    const bandH = Math.round(46 * k);
    g.fillStyle = bandColour(s.band); g.fillRect(0, 0, w, bandH);
    g.fillStyle = '#fff'; fit(g, `${fmt.dec(s.grade, 1)} %`, w - 10 * k, Math.round(30 * k));
    g.fillText(`${fmt.dec(s.grade, 1)} %`, w / 2, bandH / 2 + k);
    g.fillStyle = '#151515'; fit(g, String(s.n), w - 14 * k, Math.round(58 * k));
    g.fillText(String(s.n), w / 2, bandH + 40 * k);
    fit(g, s.unit, w - 14 * k, Math.round(22 * k));
    g.fillText(s.unit, w / 2, bandH + 80 * k);
    g.fillStyle = '#444'; fit(g, t('climb_signs.to_top'), w - 12 * k, Math.round(16 * k), '600');
    g.fillText(t('climb_signs.to_top'), w / 2, bandH + 101 * k);
  } else {
    const bandH = Math.round(54 * k);
    g.fillStyle = '#151515'; g.fillRect(0, 0, w, bandH);
    g.fillStyle = '#fff'; fit(g, s.name, w - 16 * k, Math.round(32 * k));
    g.fillText(s.name, w / 2, bandH / 2 + k);
    g.fillStyle = '#151515'; fit(g, s.altitude, w - 16 * k, Math.round(44 * k));
    g.fillText(s.altitude, w / 2, bandH + 36 * k);
    g.fillStyle = '#444'; fit(g, `${t('climb_signs.summit')} · ${s.category}`, w - 16 * k, Math.round(20 * k), '600');
    g.fillText(`${t('climb_signs.summit')} · ${s.category}`, w / 2, bandH + 78 * k);
  }
  g.strokeStyle = '#151515'; g.lineWidth = Math.max(2, 4 * k); g.strokeRect(1, 1, w - 2, h - 2);
  g.restore();
}

/** The road paint at the top, on a canvas (w x h): a chequered band at the top edge (the line
 *  across the road at the summit) and the painted word ("KOM" / "GPM") below it, the way a rider
 *  coming up reads it. */
export function drawPaint(g, w, h) {
  g.clearRect(0, 0, w, h);
  const sq = w / 8, rows = 2;
  for (let r = 0; r < rows; r++) for (let c = 0; c < 8; c++) {
    g.fillStyle = (r + c) % 2 ? 'rgba(20,20,20,.92)' : 'rgba(245,245,240,.92)';
    g.fillRect(c * sq, r * sq, sq, sq);
  }
  g.save();
  g.fillStyle = 'rgba(245,245,240,.9)'; g.textAlign = 'center'; g.textBaseline = 'middle';
  // tall letters, stretched along the road as painted words are, so they read in perspective
  const word = t('climb_signs.road_paint');
  g.translate(w / 2, rows * sq + (h - rows * sq) * 0.5);
  g.scale(1, 2.2);
  fit(g, word, w * 0.86, Math.round(w * 0.36), '900');
  g.fillText(word, 0, 0);
  g.restore();
}
