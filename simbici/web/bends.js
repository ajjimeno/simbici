// Chevron signs on the sharp bends of a route: where the road turns tighter than MAX_R metres
// for at least MIN_TURN radians, a sign every GAP metres round the outside of the bend, each
// pointing the way the road goes (black on yellow in North America and Australia, a wide red
// and white panel around the Mediterranean: world.js makeFurniture draws them).
//
// dirAt(d): the unit direction of travel [dx, dz] at ride distance d (world x, z). "Left" of
// a direction (dx, dz) is (dz, -dx), as in world.js.
export const BEND = { step: 5, win: 30, maxR: 70, minTurn: 0.6, gap: 14, clear: 20 };

// The signed angle (rad) from direction a to direction b: positive turning left.
function turnFrom(a, b) {
  return Math.atan2(b[0] * a[1] - b[1] * a[0], b[0] * a[0] + b[1] * a[1]);
}

// [{ start, end, turn }] the sharp bends (turn: radians, + left), then [{ d, side, left }]:
// side +1 (the left of the road) or -1 (the right), the outside of the bend; left: the road
// turns left there (the chevrons point left).
export function sharpBends(dirAt, length, o = {}) {
  const { step, win, maxR, minTurn } = { ...BEND, ...o };
  const bends = [];
  let cur = null;
  const close = () => {
    if (cur && Math.abs(cur.turn) >= minTurn) bends.push(cur);
    cur = null;
  };
  for (let d = win / 2; d <= length - win / 2; d += step) {
    const rate = turnFrom(dirAt(d - win / 2), dirAt(d + win / 2)) / win;     // rad a metre
    const sharp = Math.abs(rate) > 1 / maxR;
    if (sharp && cur && Math.sign(rate) === Math.sign(cur.turn)) {
      cur.end = d; cur.turn += rate * step;
    } else {
      close();
      if (sharp) cur = { start: d, end: d, turn: rate * step };
    }
  }
  close();
  return bends;
}

export function bendSigns(dirAt, length, o = {}) {
  const { gap, clear } = { ...BEND, ...o };
  const out = [];
  for (const b of sharpBends(dirAt, length, o)) {
    const left = b.turn > 0, side = left ? -1 : 1;
    // from a little before the bend to its end, evenly spaced (at least two)
    const a = Math.max(clear, b.start - 5), z = Math.min(length - clear, b.end + 5);
    if (z <= a) continue;
    const n = Math.max(2, Math.round((z - a) / gap) + 1);
    for (let k = 0; k < n; k++) out.push({ d: a + (z - a) * k / (n - 1), side, left });
  }
  return out;
}
