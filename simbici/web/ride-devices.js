// The devices panel on the ride screen: the Devices button (D, or a click on a dropout warning)
// shows every device, its state, its latest number and how long ago it last sent data, with
// Reconnect, while the ride goes on. The button's dots give the state at a glance. Pairing a
// new device stays in the menu's Devices tab. The server sends `devices` (each device's state)
// and, with each ride state, `sensors` (ride_assist.SensorWatch.readings).

import { t } from './i18n.js';

const $ = (s) => document.querySelector(s);
export const STALE_S = 3;            // connected but no data for longer than this: amber
const UNITS = { trainer: 'W', power: 'W', hr: 'bpm', cadence: 'rpm' };
// the roles a device can be remembered for (settings `<role>_address`), in panel order
const ROLES = ['trainer', 'power', 'cadence', 'hr', 'controls', 'controls2'];

/** ok / warn / bad for a device (`info` from the server, `reading` from the ride state). */
export function health(info, reading) {
  if (!info) return 'bad';
  if (info.state === 'connected') return reading && reading.age != null && reading.age > STALE_S ? 'warn' : 'ok';
  return info.state === 'connecting' ? 'warn' : 'bad';
}

/** The panel's rows: the connected devices, then the remembered ones that are not. */
export function rows(devices, settings) {
  const by = Object.fromEntries((devices || []).map(d => [d.role, d]));
  return ROLES.filter(r => by[r] || (settings && settings[`${r}_address`])).map(role => by[role]
    // a simulator is connected again as "sim" (its address is only a label)
    ? { role, info: by[role], address: by[role].kind === 'sim' ? 'sim' : by[role].address, name: by[role].name }
    : { role, info: null, address: settings[`${role}_address`], name: (settings.device_names || {})[settings[`${role}_address`]] || '' });
}

/** "202 W · live", "last data 8 s ago" (no number: it would be an old one), "no data yet",
 *  the battery of a controller. */
export function liveText(role, info, reading) {
  if (!info || info.state !== 'connected') return '';
  if (!reading) return info.battery != null ? t('devices.battery', { pct: info.battery }) : '';
  if (reading.age == null) return t('ride_devices.no_data_yet');
  if (reading.age > STALE_S) return t('ride_devices.ago', { s: Math.round(reading.age) });
  const v = reading.value != null && UNITS[role] ? `${reading.value} ${UNITS[role]} · ` : '';
  return v + t('ride_devices.live');
}

export function initRideDevices({ app, send, esc, devState, devLabel, roleTitle }) {
  const btn = $('#btn-devs'), dots = $('#devs-dots'), panel = $('#ride-devs'), list = $('#rd-list');
  let sensors = {}, shape = '';

  function render() {
    const rs = rows(app.devices, app.settings);
    const hs = rs.map(r => health(r.info, sensors[r.role]));
    dots.innerHTML = (hs.length ? hs : ['bad']).map(h => `<i class="rd-dot ${h}"></i>`).join('');
    btn.classList.toggle('alert', hs.includes('bad') || !rs.some(r => r.role === 'trainer' && r.info));
    if (panel.classList.contains('hidden')) return;
    // rebuilt only when a device or its state changes: a button pressed while the numbers tick
    // must still be there when the click lands
    const now = JSON.stringify(rs.map(r => [r.role, r.address, r.name, r.info && r.info.state, r.info && r.info.error]));
    if (now !== shape) {
      shape = now;
      list.innerHTML = rs.length ? rs.map(r => `<div class="rd-row" data-role="${esc(r.role)}">
          <i class="rd-dot"></i>
          <div class="rd-main"><b>${esc(roleTitle(r.role))}</b> <span class="rd-name">${devLabel(r.info || { name: r.name || r.address, address: r.address })}</span>
            <div class="rd-sub"><span class="rd-state">${r.info ? devState(r.info.state) + (r.info.error ? ': ' + esc(r.info.error) : '') : esc(t('ride_devices.not_connected'))}</span><span class="rd-live"></span></div></div>
          <button data-act="connect">${esc(r.info ? t('ride_devices.reconnect') : t('ride_devices.connect'))}</button>
        </div>`).join('') : `<p class="hint">${esc(t('ride_devices.none'))}</p>`;
      list.querySelectorAll('button[data-act=connect]').forEach((b, i) => b.onclick = () => {
        const r = rs[i];
        b.disabled = true; b.textContent = t('ride_devices.reconnecting');
        send({ cmd: 'connect', role: r.role, address: r.address, name: r.name });
        // the button comes back even if nothing visible changed (refused, or back at once)
        setTimeout(() => { shape = ''; render(); }, 6000);
      });
    }
    list.querySelectorAll('.rd-row').forEach((row, i) => {
      const r = rs[i], h = hs[i];
      if (!r) return;
      row.querySelector('.rd-dot').className = `rd-dot ${h}`;
      const live = liveText(r.role, r.info, sensors[r.role]);
      row.querySelector('.rd-live').textContent = live ? ` · ${live}` : '';
    });
  }

  function toggle(open = panel.classList.contains('hidden')) {
    panel.classList.toggle('hidden', !open);
    document.body.classList.toggle('rd-open', open);   // the map credits make room
    shape = '';
    render();
  }
  btn.onclick = () => toggle();
  $('#rd-close').onclick = () => toggle(false);
  // a dropout warning leads here
  document.addEventListener('click', (e) => { if (e.target.closest && e.target.closest('#ra-warn')) toggle(true); });

  return {
    render,
    toggle,
    onState(s) { sensors = s.sensors || {}; render(); },
    leave() { toggle(false); },
  };
}
