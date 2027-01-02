import assert from 'node:assert/strict';
import { sharpBends, bendSigns } from '../../simbici/web/bends.js';

// a road: 300 m straight north (+z), a left hairpin of radius 25 m (180°), then 300 m straight back
const R = 25, arc = Math.PI * R, L = 600 + arc;
// heading angle h (rad) from +z, turning left: direction (dx, dz) with left = (dz, -dx)
const dirAt = (d) => {
  const h = d < 300 ? 0 : d < 300 + arc ? (d - 300) / R : Math.PI;   // left of +z is +x (world.js): h increases
  return [Math.sin(h), Math.cos(h)];
};
const bends = sharpBends(dirAt, L);
assert.equal(bends.length, 1, JSON.stringify(bends));
assert.ok(bends[0].turn > 2.5 && bends[0].turn < 3.6, String(bends[0].turn));     // ~π, to the left
assert.ok(bends[0].start > 270 && bends[0].end < 300 + arc + 30);
const signs = bendSigns(dirAt, L);
assert.ok(signs.length >= 5 && signs.length <= 12, String(signs.length));
assert.ok(signs.every((s) => s.left && s.side === -1));       // a left bend: signs on the right, pointing left
assert.ok(signs.every((s, i) => !i || s.d > signs[i - 1].d));
// the same hairpin to the right: mirrored
const rightAt = (d) => { const [x, z] = dirAt(d); return [-x, z]; };
const rs = bendSigns(rightAt, L);
assert.ok(rs.length === signs.length && rs.every((s) => !s.left && s.side === 1));
// a gentle curve (radius 300 m) and a straight road: no signs
const gentle = (d) => [Math.sin(-d / 300), Math.cos(-d / 300)];
assert.equal(bendSigns(gentle, 800).length, 0);
assert.equal(bendSigns(() => [0, 1], 800).length, 0);
// a kink of 20° (sharp but short): not a bend worth signing
const kink = (d) => { const h = d < 400 ? 0 : d < 410 ? -0.035 * (d - 400) : -0.35; return [Math.sin(h), Math.cos(h)]; };
assert.equal(bendSigns(kink, 800).length, 0);
// none within 20 m of the ends
const early = (d) => { const h = d < 10 ? 0 : d < 10 + arc ? (d - 10) / R : Math.PI; return [Math.sin(h), Math.cos(h)]; };
assert.ok(bendSigns(early, 10 + arc + 300).every((s) => s.d >= 20));
console.log('bends ok');
