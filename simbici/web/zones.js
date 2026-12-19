// Power and heart-rate zones (simbici/zones.py): the rider's zone edges, one colour per zone
// used everywhere (HUD, workout charts, activity charts, time in zone), the time-in-zone bars
// and the zone editor on the Rider tab.
//
// The palette is ordinal (Z1 easy … Z7 all out) and was checked with the dataviz palette
// validator against the dark surface (#0b0d10): adjacent zones stay apart under protan /
// deutan / tritan simulation (worst ΔE 9.2, OKLab ×100) and in normal vision (worst 16.9),
// every colour clears 3:1 contrast. Z1 is a neutral grey on purpose (recovery = "no colour").
// Bars always carry their zone label too, so colour is never the only cue.

import { t, fmt } from './i18n.js';

export const ZONE_COLORS = ['#9a9a9a', '#338ced', '#00a888', '#d28e05', '#e0443e', '#b84ab4', '#7f86f5'];
const FREE = '#8892a6';
export const POWER_DEFAULT = [0.55, 0.75, 0.90, 1.05, 1.20, 1.50];
export const HR_DEFAULT = { max: [0.60, 0.70, 0.80, 0.90], lthr: [0.81, 0.90, 0.94, 1.00] };
const LIMITS = { power: [20, 300], hr: [30, 120] };   // % of FTP / of max or threshold HR

let cfg = { power: POWER_DEFAULT, hr: HR_DEFAULT.max, basis: 'max', maxHr: 0, lthr: 0, ftp: 200 };

export function configureZones(s) {
  cfg = {
    power: Array.isArray(s.power_zones) && s.power_zones.length ? s.power_zones : POWER_DEFAULT,
    basis: s.hr_zone_basis === 'lthr' ? 'lthr' : 'max',
    hr: Array.isArray(s.hr_zones) && s.hr_zones.length ? s.hr_zones : HR_DEFAULT.max,
    maxHr: Number(s.max_hr) || 0, lthr: Number(s.lthr) || 0, ftp: Number(s.ftp_w) || 200,
  };
}

// 0-based zone of a value against upper edges (a value on an edge is in the lower zone)
export const zoneOf = (v, edges) => { let i = 0; while (i < edges.length && v > edges[i]) i++; return i; };
const colourOf = (i) => ZONE_COLORS[Math.min(i, ZONE_COLORS.length - 1)];

// colour of a power target as a fraction of FTP (workout charts); null = free ride
export const zoneColor = (f) => f == null ? FREE : colourOf(zoneOf(Math.round(f * 1e4) / 1e4, cfg.power));
export const powerZone = (watts) => zoneOf(watts / cfg.ftp, cfg.power);
export const powerZoneColor = (watts) => colourOf(powerZone(watts));
/** How many power zones (edges + 1) and the colour of zone `i` (0-based). */
export const powerZoneCount = () => cfg.power.length + 1;
export const zoneColorAt = (i) => colourOf(i);
/** The zone (0-based) of a power target as a fraction of FTP. */
export const targetZone = (f) => zoneOf(Math.round(f * 1e4) / 1e4, cfg.power);
export function hrEdges() {
  const ref = cfg.basis === 'lthr' ? cfg.lthr : cfg.maxHr;
  return ref ? cfg.hr.map(f => f * ref) : null;
}

const fmtMin = (s) => { s = Math.round(s); return s >= 3600 ? `${Math.floor(s / 3600)}h${String(Math.round(s % 3600 / 60)).padStart(2, '0')}` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const range = (edges, i, unit) => i === 0 ? `≤ ${Math.round(edges[0])} ${unit}` : i === edges.length ? `> ${Math.round(edges[i - 1])} ${unit}`
  : `${Math.round(edges[i - 1]) + 1}–${Math.round(edges[i])} ${unit}`;

// Time in zone as horizontal bars, one row per zone, labelled (the summary's zones block)
export function zoneBars(z, title, unit) {
  if (!z || !Array.isArray(z.s) || !z.s.some(x => x > 0)) return '';
  const top = Math.max(...z.s), total = z.s.reduce((a, b) => a + b, 0);
  return `<div class="zbars"><h4>${title}</h4>${z.s.map((s, i) => `<div class="zrow" title="Z${i + 1}: ${range(z.edges, i, unit)}">
    <span class="zl">Z${i + 1}</span><span class="zt">${s > 0 ? `<i style="width:${(s / top * 100).toFixed(1)}%;background:${colourOf(i)}"></i>` : ''}</span>
    <span class="zv">${fmtMin(s)}</span><span class="zp">${fmt.pct(s / total)}</span></div>`).join('')}</div>`;
}

export function zonesBlock(s) {
  const z = s && s.zones;
  if (!z) return '';
  const html = zoneBars(z.power, t('zones.time_power'), 'W') + zoneBars(z.hr, t('zones.time_hr'), 'bpm');
  return html ? `<div class="zones-sum">${html}</div>` : '';
}

// one thin stacked bar (Activities list, weekly totals): zone shares, 2px gaps, labelled on hover
export function zoneStrip(secs, what = 'power') {
  if (!Array.isArray(secs)) return '';
  const total = secs.reduce((a, b) => a + b, 0);
  if (!total) return '';
  const tip = secs.map((s, i) => `Z${i + 1} ${fmtMin(s)}`).join(' · ');
  return `<span class="zstrip" title="${what === 'hr' ? t('zones.hr') : t('zones.power')}: ${tip}">${secs.map((s, i) => s > 0
    ? `<i style="flex:${s};background:${colourOf(i)}"></i>` : '').join('')}</span>`;
}

// --------------------------------------------------------------- the editor (Rider tab) --
const pct = (f) => Math.round(f * 1000) / 10;

function edgeInputs(kind, edges) {
  return edges.map((f, i) => `<label class="zedge"><span><i style="background:${colourOf(i)}"></i>${t('zones.up_to', { n: i + 1 })}</span>
    <input type="number" step="1" data-zone="${kind}" value="${pct(f)}"> %</label>`).join('');
}

export function zonesEditorHtml(s) {
  configureZones(s);
  return `<div class="zones-ed full"><h3>${t('zones.title')}</h3>
    <div class="zcols"><div><b>${t('zones.power_zones')}</b> <small class="hint">${t('zones.pct_ftp')}</small>
      <div class="zgrid" id="zones-power">${edgeInputs('power', cfg.power)}</div>
      <div class="row"><button type="button" data-zact="power-add">${t('zones.add')}</button><button type="button" data-zact="power-del">${t('zones.remove')}</button>
      <button type="button" data-zact="power-reset">${t('zones.coggan')}</button></div></div>
    <div><b>${t('zones.hr_zones')}</b>
      <label>${t('zones.based_on')}<select name="hr_zone_basis"><option value="max" ${cfg.basis === 'max' ? 'selected' : ''}>${t('zones.basis_max')}</option>
        <option value="lthr" ${cfg.basis === 'lthr' ? 'selected' : ''}>${t('zones.basis_lthr')}</option></select></label>
      <label>${t('zones.max_hr')}<input type="number" name="max_hr" step="1" value="${cfg.maxHr || ''}"></label>
      <label>${t('zones.lthr')}<input type="number" name="lthr" step="1" value="${cfg.lthr || ''}"></label>
      <div class="zgrid" id="zones-hr">${edgeInputs('hr', cfg.hr)}</div>
      <div class="row"><button type="button" data-zact="hr-add">${t('zones.add')}</button><button type="button" data-zact="hr-del">${t('zones.remove')}</button>
      <button type="button" data-zact="hr-reset">${t('zones.default_hr')}</button></div></div></div>
    <p class="hint">${t('zones.hint')}</p>
    <p class="zerr" id="zones-err" aria-live="polite"></p></div>`;
}

const read = (kind) => [...document.querySelectorAll(`[data-zone=${kind}]`)].map(i => Number(i.value) / 100);

export function bindZonesEditor(root) {
  const redraw = (kind, edges) => { root.querySelector(`#zones-${kind}`).innerHTML = edgeInputs(kind, edges); };
  root.querySelectorAll('[data-zact]').forEach(b => b.onclick = () => {
    const [kind, act] = b.dataset.zact.split('-'), e = read(kind);
    const basis = root.querySelector('[name=hr_zone_basis]').value;
    if (act === 'reset') redraw(kind, kind === 'power' ? POWER_DEFAULT : HR_DEFAULT[basis]);
    else if (act === 'add' && e.length < ZONE_COLORS.length - 1) redraw(kind, [...e, Math.round(((e.at(-1) || 1) + 0.1) * 100) / 100]);
    else if (act === 'del' && e.length > 1) redraw(kind, e.slice(0, -1));
  });
  // switching what HR zones are based on starts from that basis's usual zones
  root.querySelector('[name=hr_zone_basis]').onchange = (ev) => redraw('hr', HR_DEFAULT[ev.target.value]);
}

// The zone settings from the editor, or { error } (the server checks the same)
export function readZonesEditor() {
  const num = (n) => Number(document.querySelector(`.zones-ed [name=${n}]`)?.value) || 0;
  const out = { power_zones: read('power'), hr_zones: read('hr'), max_hr: num('max_hr'), lthr: num('lthr') };
  for (const [kind, label] of [['power_zones', t('zones.power_zones')], ['hr_zones', t('zones.hr_zones')]]) {
    const e = out[kind], [lo, hi] = LIMITS[kind === 'power_zones' ? 'power' : 'hr'];
    if (e.some(f => !Number.isFinite(f) || f * 100 < lo || f * 100 > hi)) return { error: t('zones.err_range', { label, lo, hi }) };
    if (e.some((f, i) => i && f - e[i - 1] < 0.01)) return { error: t('zones.err_order', { label }) };
  }
  return out;
}
