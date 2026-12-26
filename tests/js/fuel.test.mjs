import assert from 'node:assert/strict';
import { FuelReminders, DRINK_EVERY_S, EAT_EVERY_S } from '../../simbici/web/fuel.js';

const f = new FuelReminders(60);
assert.deepEqual(f.update(0), []);
assert.deepEqual(f.update(DRINK_EVERY_S - 1), []);
assert.deepEqual(f.update(DRINK_EVERY_S), [{ kind: 'drink' }]);
assert.deepEqual(f.update(DRINK_EVERY_S + 5), []);                       // once each
assert.deepEqual(f.update(EAT_EVERY_S), [{ kind: 'eat', grams: 30 }]);   // eat (and drink) at 30 min
assert.deepEqual(f.update(EAT_EVERY_S + DRINK_EVERY_S), [{ kind: 'drink' }]);
// a jump ahead (a long pause in the page) gives each reminder once, then on schedule
assert.deepEqual(f.update(4 * 3600 + 10), [{ kind: 'eat', grams: 30 }]);
assert.deepEqual(f.update(4 * 3600 + DRINK_EVERY_S), [{ kind: 'drink' }]);
// a clock that went back: a new ride
assert.deepEqual(f.update(10), []);
assert.deepEqual(f.update(DRINK_EVERY_S), [{ kind: 'drink' }]);
// 90 g an hour: 45 g each half hour; bad clocks are ignored
assert.deepEqual(new FuelReminders(90).update(EAT_EVERY_S), [{ kind: 'eat', grams: 45 }]);
assert.deepEqual(new FuelReminders(75).update(EAT_EVERY_S), [{ kind: 'eat', grams: 40 }]);
assert.deepEqual(f.update(NaN), []);
console.log('fuel ok');
