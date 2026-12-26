import assert from 'node:assert/strict';
import { oncoming, Traffic, CYCLIST_GAP } from '../../simbici/web/traffic.js';

assert.equal(oncoming(0).speed, 8);
assert.ok(oncoming(0.06).speed < 5 && oncoming(0.2).speed === 3.5);      // up: slower, never stopped
assert.ok(oncoming(-0.05).speed > 12 && oncoming(-0.3).speed === 15);    // down: faster, capped
assert.equal(oncoming(-0.06).cadence, 0);                                 // coasting down
assert.equal(oncoming(0.05).cadence, 86);
// the flow: about one every CYCLIST_GAP m, coming toward the rider
let k = 0;
const t = new Traffic(() => ((k = (k * 9301 + 49297) % 233280) / 233280), 9);
const road = { gapAt: () => CYCLIST_GAP, speedAt: () => 8, length: 50000, loop: false };
const a = t.update(0.1, 1000, road);
assert.ok(a.length >= 1 && a.length <= 3, String(a.length));
const d0 = a[0].d;
t.update(1, 1000, road);
assert.ok(Math.abs(t.cars[0].d - (d0 - 8)) < 1e-9);
console.log('oncoming ok');
