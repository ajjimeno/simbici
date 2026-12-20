// The ride screen's devices panel (simbici/web/ride-devices.js) under node, run by
// tests/test_ride_assist.py: each device's colour, which rows it lists and their live text.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const web = new URL('../../simbici/web/', import.meta.url);
const { health, rows, liveText, STALE_S } = await import(new URL('ride-devices.js', web));
const { _install, t } = await import(new URL('i18n.js', web));
const load = (code) => JSON.parse(readFileSync(new URL(`locales/${code}.json`, web), 'utf8'));
_install({ en: load('en'), es: load('es') }, 'en');

const trainer = { role: 'trainer', address: 'AA', name: 'KICKR', state: 'connected' };
// green while data flows, amber when it stops or while connecting, red when the device is gone
assert.equal(health(trainer, { age: 0.2, value: 200 }), 'ok');
assert.equal(health(trainer, undefined), 'ok');
assert.equal(health(trainer, { age: STALE_S + 1, value: 200 }), 'warn');
assert.equal(health({ ...trainer, state: 'connecting' }, null), 'warn');
assert.equal(health({ ...trainer, state: 'disconnected' }, null), 'bad');
assert.equal(health({ ...trainer, state: 'error' }, null), 'bad');
assert.equal(health(null, null), 'bad');

// connected devices, then the remembered ones that are not, in a fixed order
const hr = { role: 'hr', address: 'BB', name: 'Strap', state: 'connected' };
const rs = rows([hr, trainer], { trainer_address: 'AA', power_address: 'CC', hr_address: 'BB', cadence_address: '', device_names: { CC: 'Assioma' } });
assert.deepEqual(rs.map(r => [r.role, r.address, r.name, !!r.info]),
  [['trainer', 'AA', 'KICKR', true], ['power', 'CC', 'Assioma', false], ['hr', 'BB', 'Strap', true]]);
assert.deepEqual(rows([], {}), []);
// a simulator reconnects as "sim", whatever its address says
assert.equal(rows([{ role: 'trainer', address: 'sim-trainer', kind: 'sim', state: 'connected' }], {})[0].address, 'sim');

// the live text
assert.equal(liveText('trainer', trainer, { age: 0.4, value: 202 }), `202 W · ${t('ride_devices.live')}`);
assert.equal(liveText('hr', hr, { age: 2.5, value: 141 }), `141 bpm · ${t('ride_devices.live')}`);
assert.equal(liveText('hr', hr, { age: 8.2, value: 141 }), t('ride_devices.ago', { s: 8 }));   // no stale number
assert.match(liveText('hr', hr, { age: 8.2, value: 141 }), /8 s ago/);
assert.equal(liveText('hr', hr, { age: null, value: null }), t('ride_devices.no_data_yet'));
assert.equal(liveText('controls', { role: 'controls', state: 'connected', battery: 80 }, undefined), t('devices.battery', { pct: 80 }));
assert.equal(liveText('hr', { ...hr, state: 'connecting' }, { age: 9, value: 140 }), '');
_install({ en: load('en'), es: load('es') }, 'es');
assert.match(liveText('hr', hr, { age: 8.2, value: 141 }), /hace 8 s/);
console.log('ride devices ok');
