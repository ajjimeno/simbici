// Low-poly shapes as plain triangle lists for one merged mesh each (cars.js carMesh, people.js
// personMesh). Each vertex has a colour and a paint weight: paint 1 takes the instance's colour
// (the car's paint, a shirt) times the colour, paint 0 keeps the colour (glass, tyres, hair).
// No three.js here: plain arrays, tested in node.

// flips: the facing of each triangle as another build of the same shape decided it (so that
// variants of one shape keep the same vertex order, e.g. cars.js's body types); out().flips
// gives this build's.
export function meshBuilder(flips = null) {
  const pos = [], col = [], paint = [], mine = [];
  // a triangle facing away from ref (a point inside the part it belongs to)
  const tri = (a, b, c, rgb, p, ref, rgbB = rgb, rgbC = rgb) => {
    const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
    const n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
    const o = [(a[0] + b[0] + c[0]) / 3 - ref[0], (a[1] + b[1] + c[1]) / 3 - ref[1], (a[2] + b[2] + c[2]) / 3 - ref[2]];
    const flip = flips ? flips[mine.length] : n[0] * o[0] + n[1] * o[1] + n[2] * o[2] < 0;
    mine.push(flip);
    if (flip) { [b, c] = [c, b]; [rgbB, rgbC] = [rgbC, rgbB]; }
    pos.push(...a, ...b, ...c); col.push(...rgb, ...rgbB, ...rgbC); paint.push(p, p, p);
  };
  // rings: sections of [x, y, z] points, the same count each; joined edge i..i+1 (closed: the
  // last to the first too). look(seg, edge) -> [rgb, paint]; refOf(centre of the quad) -> a
  // point inside (on the part's axis).
  const loft = (rings, look, refOf, closed = false) => {
    for (let s = 0; s + 1 < rings.length; s++) {
      const A = rings[s], B = rings[s + 1], m = A.length;
      for (let e = 0; e < (closed ? m : m - 1); e++) {
        const [rgb, p] = look(s, e), a = A[e], b = B[e], c = B[(e + 1) % m], d = A[(e + 1) % m];
        const ref = refOf([0, 1, 2].map((k) => (a[k] + b[k] + c[k] + d[k]) / 4));
        tri(a, d, c, rgb, p, ref); tri(a, c, b, rgb, p, ref);
      }
    }
  };
  // a flat convex polygon as a fan, facing away from ref
  const cap = (ring, rgb, p, ref) => { for (let i = 1; i + 1 < ring.length; i++) tri(ring[0], ring[i], ring[i + 1], rgb, p, ref); };
  return { tri, loft, cap, out: () => ({ pos: new Float32Array(pos), col: new Float32Array(col), paint: new Float32Array(paint), flips: mine }) };
}

// A ring of n points round the y axis through (cx, cz) at height y: an ellipse wx across, wz
// front to back (the first point at the front, +z).
export function yRing(n, y, wx, wz, cx = 0, cz = 0) {
  return Array.from({ length: n }, (_, i) => {
    const a = (i / n) * 2 * Math.PI;
    return [cx + wx * Math.sin(a), y, cz + wz * Math.cos(a)];
  });
}
