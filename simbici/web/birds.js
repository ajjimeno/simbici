// Birds: a couple of small flocks wheeling over the land ahead of the rider (world.updateBirds).
// Pure (tests/js/birds.test.mjs): where each bird of a flock is at time t, and its wings.
//
// A flock circles a centre at its own height, each bird a little off the circle and later on it
// than the one before, rising and falling gently. Wings beat a few times a second, then the bird
// glides a while with them held out.
export const FLOCKS = 2;
export const SPAN = 1.4;           // m, wing tip to wing tip (a gull, a crow at a stretch)

function rng(seed) {
  let s = seed >>> 0;
  return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };
}

// A flock from a seed: { n, r (m), h (m over the ground), w (rad/s, the sign is the way round), birds: [...] }
export function makeFlock(seed) {
  const r = rng(seed);
  const n = 5 + Math.floor(r() * 8);
  const f = { n, r: 45 + r() * 90, h: 15 + r() * 25, w: (0.09 + r() * 0.08) * (r() < 0.5 ? -1 : 1), birds: [] };
  for (let i = 0; i < n; i++) {
    f.birds.push({ lag: i * (0.035 + r() * 0.03), dr: (r() - 0.5) * 9, dh: (r() - 0.5) * 5, ph: r() * 6.283, glide: r() * 6.283 });
  }
  return f;
}

// Each bird at time t (s): { x, y, z } from the flock's centre (y: over its height), yaw (rad,
// the way it flies, world.js convention: facing (-sin, -cos)) and flap (-1..1, the wings' beat).
export function flockAt(f, t) {
  return f.birds.map((b) => {
    const a = f.w * t - Math.sign(f.w) * b.lag, rr = f.r + b.dr;
    const x = Math.cos(a) * rr, z = Math.sin(a) * rr;
    // the tangent of the circle, the way round it goes
    const vx = -Math.sin(a) * Math.sign(f.w), vz = Math.cos(a) * Math.sign(f.w);
    const gliding = Math.sin(t * 0.45 + b.glide) > 0.35;
    const flap = gliding ? 0.15 * Math.sin(t * 1.3 + b.ph) : Math.sin(t * 7.5 + b.ph);
    return { x, y: b.dh + 2.5 * Math.sin(t * 0.3 + b.ph), z, yaw: Math.atan2(-vx, -vz), flap };
  });
}
