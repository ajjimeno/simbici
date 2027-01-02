// The leaf crowns (simbici/web/tree-models.js) under node, run by tests/test_tree_models.py:
// every kind builds at every detail, lighter with distance and within its triangle budget; the
// leaves sample their own cell of the atlas, the limbs the bark; the crown is unit-sized.
import assert from 'node:assert/strict';
import { register } from 'node:module';

// 'three' is an import map entry in the page: here, the vendored file
const three = new URL('../../simbici/web/vendor/three.module.min.js', import.meta.url).href;
register('data:text/javascript,' + encodeURIComponent(
  `export async function resolve(s, c, next) { return s === 'three' ? { url: ${JSON.stringify(three)}, shortCircuit: true } : next(s, c); }`));
const { LEAFY, LEAFY_MODELS, BARK } = await import('../../simbici/web/tree-models.js');
const { TREE_KINDS } = await import('../../simbici/web/trees.js');

for (const k of LEAFY) {
  assert.ok(TREE_KINDS.includes(k) || k === 'shrub', k);      // (scrub: the coast's, seaKind)
  assert.ok(LEAFY_MODELS[k] && BARK[k], k);
  const tris = {};
  for (const det of ['hi', 'mid', 'lo']) {
    const g = LEAFY_MODELS[k](det);
    for (const a of ['position', 'normal', 'uv', 'color', 'leaf']) assert.ok(g.attributes[a], `${k} ${det} ${a}`);
    tris[det] = g.index.count / 3;
    g.computeBoundingSphere();
    // (about unit-sized: the crown 1 each way; pines and gums' limbs reach down to the fork, 2.2)
    assert.ok(g.boundingSphere.radius < 2.4, `${k} ${det} radius ${g.boundingSphere.radius}`);
    const uv = g.attributes.uv, leaf = g.attributes.leaf;
    let leaves = 0, limbs = 0;
    for (let i = 0; i < uv.count; i++) {
      const u = uv.getX(i), v = uv.getY(i);
      assert.ok(u >= 0 && u <= 1 && v >= 0 && v <= 1, `${k} uv`);
      if (leaf.getX(i) === 1) { leaves++; assert.ok(!(u > 0.5 && v < 0.5), `${k}: a leaf on the bark`); }
      else { limbs++; assert.ok(u >= 0.5 && v <= 0.5, `${k}: a limb off the bark`); }
    }
    assert.ok(leaves > 0, `${k} ${det} leaves`);
    // limbs near (scrub has none; the cones only their leader)
    if (det === 'hi' && k !== 'shrub') assert.ok(limbs > 0, `${k} ${det} limbs`);
  }
  // lighter with distance, and about what the solid crowns they replace cost: 400, 100, 40 for
  // the round ones; the cones' far crowns no more than the solid cones' 10 (most trees are far)
  const cone = k === 'conifer' || k === 'redwood';
  assert.ok(tris.hi <= 400 && tris.mid <= 100 && tris.lo <= (cone ? 10 : 40) && tris.lo < tris.mid && tris.mid < tris.hi, `${k}: ${JSON.stringify(tris)}`);
}
console.log('leaf crowns build, within budget');
