// Where the sun is (pure: tested in tests/js/sun.test.mjs). World axes: x east, y up, z south.
//
// The time of day is a setting (time_of_day): mid-morning (the default), midday, or evening:
// the hour of the afternoon when the sun stands EVENING_EL above the horizon on today's date
// there, for long shadows and warm light. The sun is kept between a lowest and a highest
// elevation whatever the season (some light and some shadow).
export const TIMES = ['morning', 'noon', 'evening'];
const EVENING_EL = 7;                       // degrees above the horizon
const LIMITS = { morning: [14, 65], noon: [18, 72], evening: [4, 20] };
const rad = Math.PI / 180;

function declination(date) {
  const day = Math.floor((date - new Date(date.getFullYear(), 0, 0)) / 86400000);
  return 23.44 * rad * Math.sin(2 * Math.PI * (284 + day) / 365);
}

// The local solar hour for `time` at latitude `lat` on `date`.
export function solarHour(lat, date = new Date(), time = 'morning') {
  if (time === 'noon') return 12;
  if (time !== 'evening') return 10.5;
  const phi = lat * rad, decl = declination(date);
  const c = (Math.sin(EVENING_EL * rad) - Math.sin(phi) * Math.sin(decl)) / (Math.cos(phi) * Math.cos(decl));
  if (c <= -1) return 19;                    // midnight sun: it never gets that low; early evening
  if (c >= 1) return 13;                     // polar winter: it never gets that high; as low as it goes
  return 12 + Math.acos(c) / rad / 15;
}

// The direction towards the sun, {x, y, z} unit vector.
export function sunVector(lat, date = new Date(), time = 'morning') {
  const H = (solarHour(lat, date, time) - 12) * 15 * rad;
  const phi = lat * rad, decl = declination(date);
  const el = Math.asin(Math.sin(phi) * Math.sin(decl) + Math.cos(phi) * Math.cos(decl) * Math.cos(H));
  let az = Math.atan2(-Math.sin(H), Math.tan(decl) * Math.cos(phi) - Math.sin(phi) * Math.cos(H));   // from north, clockwise
  if (time === 'noon' && Math.abs(H) < 1e-9) az = lat >= decl / rad ? Math.PI : 0;                  // due south (north in the south)
  const [lo, hi] = LIMITS[TIMES.includes(time) ? time : 'morning'];
  const e = Math.max(lo * rad, Math.min(hi * rad, el));
  return { x: Math.sin(az) * Math.cos(e), y: Math.sin(e), z: -Math.cos(az) * Math.cos(e) };
}

// How much of the evening's gold to add to the light, 0..1, from the sun's elevation (degrees).
export function golden(elDeg) {
  const t = Math.min(1, Math.max(0, (14 - elDeg) / 10));
  return t * t * (3 - 2 * t);
}
