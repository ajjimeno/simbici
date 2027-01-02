// Which trees grow where (simbici/web/trees.js) under node, run by tests/test_trees.py.
import assert from 'node:assert/strict';

const T = await import(new URL('../../simbici/web/trees.js', import.meta.url));

// the regions of the sample climbs and towns
const at = (lat, lon) => T.treeRegion(lat, lon);
assert.equal(at(40.05, 0.0), 'mediterranean');          // Desierto de las Palmas, Castelló
assert.equal(at(40.12, -0.06), 'mediterranean');        // Vilafamés
assert.equal(at(37.39, -122.25), 'california-coast');   // Old La Honda: redwoods
assert.equal(at(37.46, -122.33), 'california-coast');   // Kings Mountain
assert.equal(at(37.9, -122.6), 'california-coast');     // Mt Tamalpais
assert.equal(at(37.32, -122.12), 'california');         // Montebello: oak foothills
assert.equal(at(37.34, -121.64), 'california');         // Mt Hamilton
assert.equal(at(37.84, -121.92), 'california');         // Mt Diablo
assert.equal(at(37.85, -122.25), 'california');         // Rockridge
assert.equal(at(46.36, 6.03), 'temperate-europe');      // Col de la Faucille
assert.equal(at(45.0, 6.4), 'temperate-europe');        // the Alps (Galibier)
assert.equal(at(-36.81, 147.22), 'australia');          // Falls Creek
assert.equal(at(47.6, -122.3), 'pacific-nw');           // Seattle
assert.equal(at(44.3, -71.3), 'eastern-na');            // Mt Washington
assert.equal(at(61.2, 10.0), 'boreal');
assert.equal(at(39.6, -105.9), 'other');                // Colorado
console.log('ok: regions');

// every mix adds up to 1 and names known kinds, at every altitude
for (const r of ['australia', 'mediterranean', 'california', 'california-coast', 'pacific-nw', 'temperate-europe', 'eastern-na', 'boreal', 'other']) {
  for (const e of [0, 500, 900, 1200, 1700, 2500, NaN]) {
    const mix = T.treeMix(r, e), sum = Object.values(mix).reduce((a, b) => a + b, 0);
    assert.ok(Math.abs(sum - 1) < 1e-9, `${r} at ${e}: ${sum}`);
    for (const k of Object.keys(mix)) assert.ok(T.TREE_KINDS.includes(k), k);
  }
}
// altitude: Mediterranean pines low, firs high; the Alps' beech woods give way to spruce
assert.ok(!T.treeMix('mediterranean', 300).conifer && T.treeMix('mediterranean', 300).pine > 0.5);
assert.ok(T.treeMix('mediterranean', 2000).conifer > 0.5);
assert.ok(T.treeMix('temperate-europe', 400).broadleaf > T.treeMix('temperate-europe', 400).conifer);
assert.ok(T.treeMix('temperate-europe', 1800).conifer > 0.8);
assert.ok(T.treeMix('california', 300).oak > 0.5);
const coast = T.treeMix('california-coast', 300);
assert.ok(coast.redwood + coast.conifer > 0.5 && coast.oak < 0.2);
{ const r = T.treeShape('redwood', () => 0.5), c = T.treeShape('conifer', () => 0.5);
  assert.ok(r.hgt > 40 && r.hgt > c.hgt * 1.5 && r.rx / r.hgt < c.rx / c.hgt && T.CONE.has('redwood')); }
assert.deepEqual(T.treeMix('australia', 1700), { eucalypt: 1 });
console.log('ok: mixes');

// pickKind follows the shares
let seed = 11; const rand = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
const counts = {};
for (let i = 0; i < 20000; i++) { const k = T.pickKind({ pine: 0.7, oak: 0.3 }, rand()); counts[k] = (counts[k] || 0) + 1; }
assert.ok(Math.abs(counts.pine / 20000 - 0.7) < 0.02 && Math.abs(counts.oak / 20000 - 0.3) < 0.02, JSON.stringify(counts));
assert.equal(T.pickKind({ pine: 0.7, oak: 0.3 }, 0.9999999), 'oak');
console.log('ok: picks');

// shapes: every kind sized and coloured; a pine's crown a wide umbrella on a long trunk, a gum's
// trunk forking at about half its height, an
// oak is lower and wider than it is tall, the cone only for conifers
for (const k of T.TREE_KINDS) {
  for (let i = 0; i < 50; i++) {
    const s = T.treeShape(k, rand);
    for (const v of [s.hgt, s.trunk, s.rx, s.ry, ...s.hsl, s.lumK]) assert.ok(Number.isFinite(v) && v > 0, `${k}: ${JSON.stringify(s)}`);
    assert.equal(T.CONE.has(k), 'base' in s, k);
    if (k === 'pine') assert.ok(s.trunk >= 0.4 && s.trunk <= 0.6 && s.ry < s.rx * 0.7 && s.rx * 2 >= s.hgt * 0.9, JSON.stringify(s));     // an umbrella
    if (k === 'eucalypt') assert.ok(s.trunk >= 0.35 && s.trunk <= 0.75 && s.at * s.hgt + s.ry * 0.5 <= s.hgt * 1.05, JSON.stringify(s));
    if (k === 'oak') assert.ok(s.hgt < 15 && s.rx * 2 >= s.hgt * 0.9);
  }
}
// scrub: shrubs a few metres tall, wider than tall, on a short stem (not trees)
for (let i = 0; i < 100; i++) {
  const s = T.treeShape('shrub', rand);
  assert.ok(s.hgt >= 2 && s.hgt <= 5 && s.trunk <= 0.25 && s.ry < s.rx * 1.1 && !T.CONE.has('shrub'), JSON.stringify(s));
  const tree = T.treeShape('default', rand);
  assert.ok(tree.hgt > s.hgt);
}
console.log('ok: shapes');

// dry summers: California and the Mediterranean brown in summer, not in winter; the south's
// seasons are the other way round; elsewhere the ground stays as the picture shows it
{
  const d = (y, m, day = 15) => new Date(y, m - 1, day);
  assert.ok(T.groundDryness('california', 37.8, d(2026, 8)) > 0.9);
  assert.equal(T.groundDryness('california', 37.8, d(2026, 1)), 0);
  assert.ok(T.groundDryness('mediterranean', 40.1, d(2026, 7)) > 0.4);
  assert.ok(T.groundDryness('mediterranean', 40.1, d(2026, 5, 1)) < T.groundDryness('mediterranean', 40.1, d(2026, 6, 1)));
  assert.equal(T.groundDryness('temperate-europe', 46.4, d(2026, 8)), 0);
  assert.equal(T.groundDryness('pacific-nw', 47.6, d(2026, 8)), 0);
  assert.ok(T.groundDryness('australia', -36.8, d(2026, 1), 147.2) > 0.4);   // Victoria in January
  assert.equal(T.groundDryness('australia', -36.8, d(2026, 7), 147.2), 0);
  assert.equal(T.groundDryness('australia', -16.9, d(2026, 1), 145.8), 0);   // the tropics: wet summers
  assert.equal(T.groundDryness('australia', -33.9, d(2026, 1), 151.2), 0);   // Sydney: humid summers
  assert.equal(T.groundDryness('other', -34.6, d(2026, 1), -58.4), 0);       // Buenos Aires: humid summers
  assert.ok(T.groundDryness('other', -33.9, d(2026, 1), 18.4) > 0.5);        // Cape Town
  assert.ok(T.groundDryness('other', -33.4, d(2026, 1), -70.6) > 0.5);       // central Chile in January
  for (let m = 1; m <= 12; m++) for (const [r, lat, lon] of [['california', 37, -122], ['mediterranean', 40, 0], ['australia', -37, 145], ['other', -33, -70.6]]) {
    const v = T.groundDryness(r, lat, d(2026, m, 28), lon); assert.ok(v >= 0 && v <= 1, `${r} ${m}: ${v}`);
  }
}
console.log('ok: dryness');

// bushes: low (taller than wide never), small, the region's own colours, deterministic by rand
{
  for (const r of ['mediterranean', 'california', 'australia', 'temperate-europe', 'other']) {
    for (let i = 0; i < 200; i++) {
      const b = T.bushShape(r);
      assert.ok(b.rx >= 0.5 && b.rx <= 1.8, `${r} rx ${b.rx}`);
      assert.ok(b.ry > 0.25 && b.ry <= b.rx, `${r} ry ${b.ry}`);
      assert.ok(b.hsl[2] > 0.1 && b.hsl[2] < 0.3);
    }
  }
  const fixed = () => 0.5;
  assert.deepEqual(T.bushShape('mediterranean', fixed), T.bushShape('mediterranean', fixed));
  assert.ok(T.bushShape('california', fixed).hsl[1] < T.bushShape('temperate-europe', fixed).hsl[1]);   // greyer chaparral
}
console.log('ok: bushes');

// by the sea: redwoods keep back from the spray (scrub or a lesser conifer within 300 m),
// broadleaf trees turn to scrub within 100 m, pines and firs stand tall on the shore
{
  // open coasts: few trees by the shore, all from 250 m; the map's woods stand
  const cover = (sea, wood, want) => { let n = 0; for (let i = 0; i < 1000; i++) if (T.seaCover(sea, wood, i / 1000) === want) n++; return n; };
  assert.equal(cover(10, false, 'tree') < 150, true);
  assert.equal(cover(10, false, 'shrub') > 450, true);
  assert.equal(cover(10, false, null) > 250, true);
  assert.equal(cover(10, true, 'tree'), 1000);
  assert.equal(cover(300, false, 'tree'), 1000);
  assert.equal(cover(Infinity, false, 'tree'), 1000);
  assert.ok(cover(200, false, 'tree') > 600);
  const count = (k, sea, want) => { let n = 0; for (let i = 0; i < 1000; i++) if (T.seaKind(k, sea, i / 1000) === want) n++; return n; };
  assert.equal(count('redwood', 20, 'redwood'), 0, 'no redwood on a bluff 20 m from the sea');
  assert.ok(count('redwood', 20, 'shrub') > 700);
  assert.ok(count('redwood', 250, 'redwood') === 0 && count('redwood', 250, 'conifer') > 300);
  assert.equal(count('redwood', 400, 'redwood'), 1000, 'inland, redwoods as they were');
  assert.equal(count('conifer', 10, 'conifer'), 1000);
  assert.equal(count('pine', 10, 'pine'), 1000);
  assert.ok(count('broadleaf', 10, 'shrub') > 700 && count('broadleaf', 150, 'broadleaf') === 1000);
}
console.log('trees by the sea ok');

// leaves: bare in the northern winter, in leaf in summer; the south six months on; none lost in the tropics
{
  const { leafOff, DECIDUOUS } = await import(new URL('../../simbici/web/trees.js', import.meta.url));
  assert.ok(leafOff(46.4, new Date(2026, 11, 25)) > 0.9);      // the Jura at Christmas
  assert.equal(leafOff(46.4, new Date(2026, 6, 10)), 0);       // July
  assert.equal(leafOff(-37, new Date(2026, 11, 25)), 0);       // Victoria at Christmas: summer
  assert.ok(leafOff(-37, new Date(2026, 6, 10)) > 0.9);
  assert.equal(leafOff(10, new Date(2026, 0, 10)), 0);
  const a = leafOff(46, new Date(2026, 3, 1)), b = leafOff(46, new Date(2026, 4, 1));
  assert.ok(a > b && b > 0 && a < 1, 'leaves come out through April');
  assert.ok(DECIDUOUS.has('broadleaf') && !DECIDUOUS.has('oak') && !DECIDUOUS.has('eucalypt'));
  console.log('leaf-off ok');
}
