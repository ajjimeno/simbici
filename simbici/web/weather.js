// How the weather at the place (weather.py: Open-Meteo, now) looks: the cloud deck's cover, the
// sun's and the sky's light, the haze. No three.js: tests/js/weather.test.mjs.
// w: {cloud: 0..1, visibility: m | null, rain: mm/h, code} or null (the fair-weather sky).

export const FAIR = { cloud: 0.35, visibility: null, rain: 0 };
const HAZE_MIN = 1 / 26000;         // the clearest air: distant ridges still fade (aerial perspective)

const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const smooth = (x, a, b) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };

// The snow line (m above the sea) from the snow on the ground at the start and at the top of the
// climb (w.snow: [[elevation, depth m], ...]): none where nowhere has snow (Infinity), all the
// way down where the lowest has it, else halfway between the highest without and the lowest with.
export const SNOW_MIN = 0.03;      // m of snow that whitens the ground
export function snowLine(w) {
  const s = (w && Array.isArray(w.snow) ? w.snow : []).filter((p) => Number.isFinite(p[0]) && Number.isFinite(p[1]))
    .sort((a, b) => a[0] - b[0]);
  const withSnow = s.filter((p) => p[1] >= SNOW_MIN);
  if (!withSnow.length) return Infinity;
  const lo = withSnow[0][0], below = s.filter((p) => p[1] < SNOW_MIN && p[0] < lo);
  if (!below.length) return -Infinity;
  return (below[below.length - 1][0] + lo) / 2;
}

// How much snow the trees carry (0..1): branches shed it within a day or two of falling, so it
// follows the fresh snow (w.snow's third value: cm over the last two days and today), not what
// lies on the ground; 1 cm starts it, 5 cm is a full load.
export function treeSnow(w) {
  const fresh = Math.max(0, ...(w && Array.isArray(w.snow) ? w.snow : []).map((p) => (Number.isFinite(p[2]) ? p[2] : 0)));
  return smooth(fresh, 1, 5);
}

// How wet the roads are (0 dry .. 1 running with water): the rain falling now (mm/h), or a WMO
// code of drizzle, rain or showers (51-67, 80-82) when the hour's amount is still 0.
const RAIN_CODES = (c) => (c >= 51 && c <= 67) || (c >= 80 && c <= 82);
export function wetness(w) {
  if (!w) return 0;
  const r = w.rain > 0 ? 0.45 + 0.55 * smooth(w.rain, 0, 1.5) : 0;
  return Math.max(r, Number.isFinite(w.code) && RAIN_CODES(w.code) ? 0.5 : 0);
}

// What falls from the sky now (0 none .. 1 a downpour or a blizzard), by the WMO code: snow
// (71-77, 85-86), else rain (drizzle 51-57, rain 61-67, showers 80-82, thunderstorms 95-99), more
// with the hour's amount (mm/h, water).
const SNOW_CODES = (c) => (c >= 71 && c <= 77) || c === 85 || c === 86;
const WET_CODES = (c) => (c >= 51 && c <= 67) || (c >= 80 && c <= 82) || c >= 95;
export function falling(w) {
  const c = w && Number.isFinite(w.code) ? w.code : -1, mm = w && w.rain > 0 ? w.rain : 0;
  const k = mm > 0 || SNOW_CODES(c) || WET_CODES(c) ? 0.3 + 0.7 * smooth(mm, 0, 4) : 0;
  if (SNOW_CODES(c)) return { rainFall: 0, snowFall: k };
  return { rainFall: k, snowFall: 0 };
}

export function weatherLook(w) {
  const cloud = w && Number.isFinite(w.cloud) ? clamp(w.cloud, 0, 1) : FAIR.cloud;
  const rain = w && w.rain > 0 ? w.rain : 0;
  // overcast: 0 under broken cloud, 1 under a closed grey sky (or rain)
  const overcast = Math.max(smooth(cloud, 0.55, 0.95), rain > 0 ? 0.8 + 0.2 * smooth(rain, 0, 2) : 0);
  // the cloud texture's cut: its noise is about 0.5 ± 0.15, so 0.71 leaves almost none and
  // 0.31 covers the sky; 0.57 at the fair-weather 35%
  const cut = 0.71 - 0.4 * cloud - 0.18 * smooth(cloud, 0.7, 1);
  // haze: FogExp2 fades to 2% where density x distance is 2, i.e. at the visibility
  const vis = w && w.visibility > 0 ? w.visibility : null;
  const fog = Math.max(HAZE_MIN, vis ? 2 / vis : 0, overcast * 1 / 14000);
  return {
    cloud, overcast, cut,
    cloudShade: 1 - 0.45 * overcast,         // the deck's grey under a closed sky
    sun: 1 - 0.7 * overcast,                 // direct light (and with it the shadows)
    sky: 1 + 0.45 * overcast,                // light from the whole sky
    grey: 0.85 * overcast,                   // how far colours (sky light, haze) go to grey
    fog,
    turbidity: 1.8 + 8 * overcast,           // the sky shader: a white-grey, sunless sky
    wet: wetness(w),
    ...falling(w),
    snowLine: snowLine(w),
    treeSnow: treeSnow(w),
  };
}
