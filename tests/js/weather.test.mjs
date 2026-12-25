// The weather's look (simbici/web/weather.js) under node, run by tests/test_weather.py.
import assert from 'node:assert/strict';

const { weatherLook, FAIR } = await import(new URL('../../simbici/web/weather.js', import.meta.url));

// no weather: today's fair-weather sky exactly (clouds cut at 0.57, haze 1/26000, full sun)
const f = weatherLook(null);
assert.ok(Math.abs(f.cut - 0.57) < 1e-9);
assert.equal(f.fog, 1 / 26000);
assert.equal(f.sun, 1); assert.equal(f.overcast, 0); assert.equal(f.turbidity, 1.8);
assert.deepEqual(weatherLook(FAIR), f);

// a clear day: fewer clouds, the same light
const c = weatherLook({ cloud: 0, visibility: 50000, rain: 0 });
assert.ok(c.cut > f.cut && c.sun === 1 && c.fog === 1 / 25000);

// overcast: a covered sky, a weak sun, more light from the sky, greyer, hazier
const o = weatherLook({ cloud: 1, visibility: 20000, rain: 0 });
assert.ok(o.cut < 0.15 && o.overcast === 1);     // closed: no blue between the clouds
assert.ok(o.sun < 0.35 && o.sky > 1.4 && o.grey > 0.8 && o.fog >= 1 / 14000);

// rain under broken cloud still greys the light
assert.ok(weatherLook({ cloud: 0.5, visibility: null, rain: 1 }).overcast >= 0.8);

// fog: the visibility sets the haze
assert.equal(weatherLook({ cloud: 1, visibility: 500, rain: 0 }).fog, 2 / 500);
// snow: none anywhere, down to the start, or a line between the start and the top
const { snowLine } = await import(new URL('../../simbici/web/weather.js', import.meta.url));
assert.equal(snowLine(null), Infinity);
assert.equal(snowLine({ snow: [[640, 0], [2150, 0.01]] }), Infinity);
assert.equal(snowLine({ snow: [[640, 0.2], [2150, 0.8]] }), -Infinity);
assert.equal(snowLine({ snow: [[2150, 0.35], [640, 0]] }), 1395);
assert.equal(weatherLook(null).snowLine, Infinity);
// the trees: fresh snow only
const { treeSnow } = await import(new URL('../../simbici/web/weather.js', import.meta.url));
assert.equal(treeSnow(null), 0);
assert.equal(treeSnow({ snow: [[640, 0.3, 0], [2150, 0.9, 0.4]] }), 0);     // old snow: bare branches
assert.equal(treeSnow({ snow: [[640, 0, 0], [2150, 0.9, 8.5]] }), 1);
assert.ok(treeSnow({ snow: [[2150, 0.5, 3]] }) > 0.3 && treeSnow({ snow: [[2150, 0.5, 3]] }) < 0.7);
assert.equal(treeSnow({ snow: [[640, 0.2]] }), 0);                          // (no fresh value)
// wet roads: dry with no rain, wet when it rains, more in heavy rain; a rain code alone wets them
const { wetness } = await import(new URL('../../simbici/web/weather.js', import.meta.url));
assert.equal(wetness(null), 0);
assert.equal(wetness({ cloud: 1, rain: 0, code: 3 }), 0);
assert.ok(wetness({ cloud: 1, rain: 0.3, code: 61 }) >= 0.5 && wetness({ cloud: 1, rain: 3, code: 63 }) === 1);
assert.equal(wetness({ cloud: 1, rain: 0, code: 80 }), 0.5);
assert.equal(weatherLook(null).wet, 0);
// what falls: nothing dry; rain; heavier with the amount; snow by its code
const { falling } = await import(new URL('../../simbici/web/weather.js', import.meta.url));
assert.deepEqual(falling(null), { rainFall: 0, snowFall: 0 });
assert.deepEqual(falling({ cloud: 1, rain: 0, code: 3 }), { rainFall: 0, snowFall: 0 });
assert.ok(falling({ cloud: 1, rain: 0.2, code: 61 }).rainFall > 0.3 && falling({ cloud: 1, rain: 6, code: 65 }).rainFall === 1);
assert.ok(falling({ cloud: 1, rain: 0, code: 73 }).snowFall === 0.3 && falling({ cloud: 1, rain: 0, code: 73 }).rainFall === 0);
assert.equal(weatherLook(null).rainFall, 0);
console.log('weather look ok');
