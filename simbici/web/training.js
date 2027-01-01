// Training & progress (optional, the training_enabled setting): the Progress tab (power curve,
// FTP estimates, fitness / fatigue / form, weekly totals, the training plan), today's plan
// workout on the Workouts tab and "how hard was it" after a plan ride. Off: nothing here shows
// and the server's /api/training endpoints answer 404.
import { t, tOr, fmt, errorText, onLanguageChange } from './i18n.js';
import { ask } from './ask.js';

import { zoneStrip } from './zones.js';

const COL = { all: '#e8600f', recent: '#3a8ee6', ctl: '#3a8ee6', atl: '#e0527f', tsb: '#b88a20' };
const INK = 'rgba(255,255,255,.62)', GRID = 'rgba(255,255,255,.08)';
const FEEL = ['easy', 'right', 'hard'];
const slug = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '_');

const durLabel = (s) => s < 60 ? `${s}s` : s < 3600 ? `${s / 60}m`.replace('.5m', 'm30') : `${s / 3600}h`;
const day = (iso) => new Date(iso + 'T12:00:00');
const fmtDay = (iso) => fmt.date(day(iso), { weekday: 'short', day: 'numeric', month: 'short' });
const hours = (s) => `${Math.floor(s / 3600)}:${String(Math.round(s % 3600 / 60)).padStart(2, '0')}`;

function canvasCtx(canvas) {
  const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth || 600, H = canvas.clientHeight || 220;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d'); g.scale(dpr, dpr);
  g.font = '12px system-ui'; g.lineJoin = 'round'; g.lineCap = 'round';
  return { g, W, H };
}

// a readout that follows the pointer (mouse or touch) over a chart
function hover(canvas, draw) {
  const at = (e) => { const r = canvas.getBoundingClientRect(); draw(e.clientX - r.left); };
  canvas.onpointermove = at; canvas.onpointerdown = at;
  canvas.onpointerleave = () => draw(null);
}

export function initTraining({ app, toast, esc, fmtTime, startRide, showActivity, drawWorkout }) {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => [...document.querySelectorAll(s)];
  let on = false, data = null, planView = null, unit = 'w', pmcDays = 120;
  const post = async (url, body) => {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(errorText(j, r.statusText));
    return j;
  };

  function configure(settings) {
    on = !!settings.training_enabled;
    const nav = $('nav [data-tab=progress]');
    nav.classList.toggle('hidden', !on);
    if (!on) {
      $('#today-workout').classList.add('hidden');
      if (nav.classList.contains('active')) $('nav [data-tab=routes]').click();
      return;
    }
    refreshToday();
  }

  // ------------------------------------------------------------ Progress tab --
  async function open() {
    if (!on) return;
    const el = $('#progress-body');
    if (!data) el.innerHTML = `<p class="hint">${t('progress.reading')}</p>`;
    const [p, pl] = await Promise.all([fetch('/api/training'), fetch('/api/training/plan')]);
    if (!p.ok) { el.innerHTML = `<p class="hint">${t('progress.off')}</p>`; return; }
    data = await p.json(); planView = await pl.json();
    render();
  }

  function render() {
    const d = data, now = d.now, est = d.estimate;
    const wkg = d.weight_kg ? fmt.num(d.ftp / d.weight_kg, 2) : '--';
    const tsbHint = t(`progress.form.${now.tsb > 5 ? 'fresh' : now.tsb < -20 ? 'tired' : now.tsb < -10 ? 'hard' : 'balanced'}`);
    $('#progress-body').innerHTML = `
      <div class="tr-tiles">
        <div><span>${t('progress.tiles.ctl')}</span><b>${Math.round(now.ctl)}</b><em>${t('progress.tiles.ctl_sub')}</em></div>
        <div><span>${t('progress.tiles.atl')}</span><b>${Math.round(now.atl)}</b><em>${t('progress.tiles.atl_sub')}</em></div>
        <div><span>${t('progress.tiles.tsb')}</span><b>${now.tsb > 0 ? '+' : ''}${Math.round(now.tsb)}</b><em>${tsbHint}</em></div>
        <div><span>FTP</span><b>${d.ftp} W</b><em>${wkg} W/kg</em></div>
      </div>
      ${ftpBox(est)}${wPrimeBox(est)}
      ${riderTypeBox(d.rider_type)}${levelsBox(d.levels)}
      <section class="tr-sec" id="tr-plan">${planHtml()}</section>
      <section class="tr-sec"><div class="tr-head"><h3>${t('progress.curve.title')}</h3>
        <div class="chips">${['w', 'wkg'].map(u => `<button class="chip ${unit === u ? 'on' : ''}" data-unit="${u}">${u === 'w' ? t('progress.curve.watts') : 'W/kg'}</button>`).join('')}</div></div>
        <canvas id="tr-curve" class="tr-chart"></canvas>
        <div class="tr-legend"><span><i style="background:${COL.all}"></i>${t('progress.curve.all_time')}</span><span><i style="background:${COL.recent}"></i>${t('progress.curve.last_weeks', { count: Math.round(d.curve.recent_days / 7) })}</span></div>
        ${curveTable()}</section>
      <section class="tr-sec"><div class="tr-head"><h3>${t('progress.pmc.title')}</h3>
        <div class="chips">${[[42, 'weeks6'], [120, 'months4'], [365, 'year1']].map(([n, l]) => `<button class="chip ${pmcDays === n ? 'on' : ''}" data-days="${n}">${t(`progress.pmc.range.${l}`)}</button>`).join('')}</div></div>
        <canvas id="tr-pmc" class="tr-chart"></canvas>
        <div class="tr-legend"><span><i style="background:${COL.ctl}"></i>${t('progress.tiles.ctl')}</span><span><i style="background:${COL.atl}"></i>${t('progress.tiles.atl')}</span>
          <span><i style="background:${COL.tsb}"></i>${t('progress.tiles.tsb')}</span><span><i style="background:rgba(255,255,255,.25)"></i>${t('progress.pmc.daily_tss')}</span></div>
        <p class="hint">${t('progress.pmc.hint')}</p></section>
      <section class="tr-sec"><h3>${t('progress.weeks.title')}</h3><canvas id="tr-weeks" class="tr-chart short"></canvas>${weeksTable()}</section>
      ${weekZones()}
      ${wkgBox()}${enduranceBox()}${climbsBox()}
      ${d.ftp_history.length ? `<section class="tr-sec"><h3>${t('progress.ftp_history.title')}</h3><table class="iv tr-table"><tr><th>${t('progress.ftp_history.date')}</th><th>FTP</th><th>${t('progress.ftp_history.from')}</th></tr>
        ${d.ftp_history.slice().reverse().map(h => `<tr><td>${fmtDay(h.date)}</td><td>${h.from} → <b>${h.to} W</b></td><td>${esc(methodName(h.method))}</td></tr>`).join('')}</table></section>` : ''}
      <p class="hint">${t('progress.footer', { count: d.rides, ms: fmt.int(d.index.ms) })}${d.index.read ? ` ${t('progress.footer_read', { n: d.index.read })}` : ''}</p>`;
    drawCurve(); drawPmc(); drawWeeks(); drawWkg(); drawEndurance(); namePasses();
    $$('#progress-body [data-unit]').forEach(b => b.onclick = () => { unit = b.dataset.unit; render(); });
    $$('#progress-body [data-days]').forEach(b => b.onclick = () => { pmcDays = Number(b.dataset.days); render(); });
    $$('#progress-body [data-ride]').forEach(a => a.onclick = (e) => { e.preventDefault(); showActivity(a.dataset.ride); });
    bindFtp(); bindPlan();
  }

  const methodName = (m) => (m ? tOr(`progress.method.${m === '20min' ? 'min20' : m}`, m) : '');
  // the rider type (rider_type.py): the four bests against Coggan's scale, and the type
  function riderTypeBox(rt) {
    if (!rt) return '';
    const types = { sprinter: t('progress.rider_type.sprinter'), puncheur: t('progress.rider_type.puncheur'), pursuiter: t('progress.rider_type.pursuiter'),
      time_trialist: t('progress.rider_type.time_trialist'), all_rounder: t('progress.rider_type.all_rounder') };
    const about = { sprinter: t('progress.rider_type.sprinter_about'), puncheur: t('progress.rider_type.puncheur_about'), pursuiter: t('progress.rider_type.pursuiter_about'),
      time_trialist: t('progress.rider_type.time_trialist_about'), all_rounder: t('progress.rider_type.all_rounder_about') };
    const names = { sprint: t('progress.rider_type.sprint'), anaerobic: t('progress.rider_type.anaerobic'), vo2max: t('progress.rider_type.vo2max'), ftp: 'FTP' };
    return `<section class="tr-sec"><h3>${t('progress.rider_type.title')}: <span class="rt-type">${types[rt.type]}</span></h3>
      <p class="hint">${about[rt.type]}</p>
      <div class="tr-levels">${Object.keys(names).map((k) => { const p = rt.parts[k]; return `<div class="lv">
        <span>${names[k]}</span><b>${fmt.num(p.wkg, 1)} <small>W/kg</small></b><i><s style="width:${Math.round(p.score * 100)}%"></s></i></div>`; }).join('')}</div>
      <p class="hint">${t('progress.rider_type.hint')}</p></section>`;
  }

  // progression levels (progression.py): 1-10 per zone, from workout intervals ridden well
  function levelsBox(lv) {
    if (!lv) return '';
    const names = { endurance: t('progress.levels.endurance'), tempo: t('progress.levels.tempo'), sweet_spot: t('progress.levels.sweet_spot'),
      threshold: t('progress.levels.threshold'), vo2max: t('progress.levels.vo2max'), anaerobic: t('progress.levels.anaerobic') };
    const any = Object.values(lv).some(Boolean);
    return `<section class="tr-sec"><h3 title="${t('progress.levels.title_hint')}">${t('progress.levels.title')}</h3>
      ${any ? `<div class="tr-levels">${Object.keys(names).map((k) => {
        const v = lv[k];
        return `<div class="lv${v ? '' : ' none'}" title="${v ? t('progress.levels.from', { date: fmtDay(v.date), best: fmt.num(v.best, 1) }) : t('progress.levels.none')}">
          <span>${names[k]}</span><b>${v ? fmt.num(v.level, 1) : '–'}</b><i><s style="width:${v ? v.level * 10 : 0}%"></s></i></div>`;
      }).join('')}</div>` : ''}
      <p class="hint">${t(any ? 'progress.levels.hint' : 'progress.levels.empty')}</p></section>`;
  }

  // an FTP estimate's description, from its method and numbers (the server's English as a fallback)
  const estLabel = (m) => {
    const p = m.params;
    if (!p) return m.label;
    if (m.method === 'test') return t(`progress.estimate.${p.test === 'ramp' ? 'ramp' : 'ftp_test'}`, { w: p.w });
    if (m.method === '20min') return t('progress.estimate.min20', { w: p.w });
    if (m.method === 'cp') return t('progress.estimate.cp', { cp: p.cp, wkj: fmt.num(p.wkj, 1) });
    return m.label;
  };
  const planName = (id, name) => tOr(`plans.templates.${id}.name`, name);
  // a line of the plan's history in the user's language (older plans have only English text)
  const logText = (l) => {
    if (!l.code) return l.text;
    const p = { ...(l.params || {}) };
    if (p.template) p.name = planName(p.template, l.text);
    if (p.date) p.date = fmtDay(p.date);
    if (p.feel) p.feel = t(`plans.feel.${p.feel}`);
    return tOr(`plans.log.${l.code}`, l.text, p);
  };
  const rideLinks = (rides) => rides.map(r => `<a href="#" data-ride="${esc(r.id)}">${fmtDay(r.date)}${r.workout ? ` ${esc(r.workout)}` : r.name ? ` ${esc(r.name)}` : ''}</a>`).join(', ');

  function ftpBox(est) {
    const s = est.suggested;
    const others = est.methods.filter(m => !s || m.method !== s.method);
    const list = others.length ? `<div class="hint">${s ? t('progress.ftp.other') : t('progress.ftp.estimates')}: ${others.map(m =>
      `${esc(estLabel(m))} → <b>${m.ftp} W</b> (${rideLinks(m.rides)})`).join('; ')}</div>` : '';
    if (!s) {
      return `<div class="group-box tr-ftp"><b>FTP</b> <span class="hint">${est.methods.length ? t('progress.ftp.no_change') :
        t('progress.ftp.no_efforts')}</span>${list}</div>`;
    }
    const up = s.ftp > est.current;
    return `<div class="group-box tr-ftp suggest"><div class="row"><span>${t('progress.ftp.suggest', { w: s.ftp })}
      <span class="hint">${t('progress.ftp.now', { w: est.current, diff: `${up ? '+' : ''}${s.ftp - est.current}` })}</span></span>
      <span class="sep" style="flex:1"></span><button class="primary" id="tr-ftp-ok">${t('progress.ftp.use', { w: s.ftp })}</button><button id="tr-ftp-no">${t('progress.ftp.ignore')}</button></div>
      <div class="hint">${t('progress.ftp.from', { label: esc(estLabel(s)), rides: rideLinks(s.rides) })}</div>${list}</div>`;
  }

  // the critical-power fit also gives W′: offered for the ride screen's W′ balance (effort.py)
  const cpFit = (est) => est.methods.find(m => m.method === 'cp' && m.params);
  function wPrimeBox(est) {
    const m = cpFit(est), st = app.settings || {};
    if (!m) return '';
    const same = Math.round(st.cp_w || 0) === m.params.cp && Math.abs((st.w_prime_kj || 0) - m.params.wkj) < 0.05;
    return `<div class="group-box tr-wprime"><div class="row"><span>${t('progress.wprime.fit', { cp: m.params.cp, wkj: fmt.num(m.params.wkj, 1) })}
      <span class="hint">${t('progress.wprime.now', { cp: st.cp_w || app.ftp, wkj: fmt.num(st.w_prime_kj || 20, 1) })}</span></span>
      <span class="sep" style="flex:1"></span>${same ? `<span class="hint">${t('progress.wprime.in_use')}</span>`
      : `<button id="tr-wp-ok">${t('progress.wprime.use')}</button>`}</div></div>`;
  }

  function bindWPrime() {
    const b = $('#tr-wp-ok'), m = data && cpFit(data.estimate);
    if (!b || !m) return;
    b.onclick = async () => {
      try {
        const r = await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ cp_w: m.params.cp, w_prime_kj: m.params.wkj }) });
        if (!r.ok) throw new Error(errorText(await r.json().catch(() => ({})), r.statusText));
        app.settings = await r.json();
        for (const k of ['cp_w', 'w_prime_kj']) { const f = document.querySelector(`#settings-form [name=${k}]`); if (f) f.value = app.settings[k]; }
        toast(t('progress.wprime.set', { cp: app.settings.cp_w, wkj: fmt.num(app.settings.w_prime_kj, 1) }));
        open();
      } catch (e) { toast(e.message); }
    };
  }

  function bindFtp() {
    bindWPrime();
    const s = data.estimate.suggested;
    if (!s) return;
    $('#tr-ftp-ok').onclick = async () => {
      try {
        const r = await post('/api/training/ftp', { ftp: s.ftp, method: s.method, rides: s.rides.map(x => x.id) });
        app.settings = r.settings; app.ftp = r.settings.ftp_w;
        const f = document.querySelector('#settings-form [name=ftp_w]'); if (f) f.value = app.ftp;
        toast(t('progress.ftp.set', { w: app.ftp }));
        open(); refreshToday();
      } catch (e) { toast(e.message); }
    };
    $('#tr-ftp-no').onclick = async () => { await post('/api/training/ftp', { dismiss: s.ftp }); toast(t('progress.ftp.ignored')); open(); };
  }

  // ---- power curve
  const curveVal = (c) => unit === 'w' ? c.w : c.wkg;
  function curveTable() {
    const keys = [5, 60, 300, 1200, 3600], d = data.curve;
    const pick = (set, s) => set.find(c => c.s === s);
    const cell = (c) => { const v = c && curveVal(c); return v == null ? '--' : `${unit === 'w' ? v + ' W' : fmt.num(v, 2)}`; };
    return `<table class="iv tr-table"><tr><th></th>${keys.map(k => `<th>${durLabel(k)}</th>`).join('')}</tr>
      <tr><td>${t('progress.curve.all_time')}</td>${keys.map(k => { const c = pick(d.all, k); const id = c && (unit === 'w' ? c.id : c.wkg_id);
        return `<td>${id ? `<a href="#" data-ride="${esc(id)}">${cell(c)}</a>` : cell(c)}</td>`; }).join('')}</tr>
      <tr><td>${t('progress.curve.last_6_weeks')}</td>${keys.map(k => `<td>${cell(pick(d.recent, k))}</td>`).join('')}</tr></table>`;
  }

  function drawCurve() {
    const cv = $('#tr-curve');
    const { all, recent } = data.curve;
    const paint = (mx) => {
      const { g, W, H } = canvasCtx(cv);
      const L = 46, R = 12, T = 12, B = 24;
      const vals = all.map(curveVal).filter(v => v != null);
      if (!vals.length) { g.fillStyle = INK; g.fillText(t('progress.curve.empty'), L, H / 2); return; }
      const top = Math.max(...vals) * 1.08;
      const x = (s) => L + (W - L - R) * Math.log(s) / Math.log(3600), y = (v) => H - B - (H - T - B) * v / top;
      g.strokeStyle = GRID; g.fillStyle = INK; g.lineWidth = 1;
      const step = unit === 'w' ? (top > 800 ? 200 : 100) : (top > 8 ? 2 : 1);
      for (let v = 0; v < top; v += step) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); if (y(v) > T + 14) g.fillText(`${v}`, 6, y(v) + 4); }
      g.fillText(unit === 'w' ? 'W' : 'W/kg', 6, T + 4);
      for (const s of [1, 5, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600]) {
        g.beginPath(); g.moveTo(x(s), T); g.lineTo(x(s), H - B); g.stroke();
        const lb = durLabel(s); g.fillText(lb, Math.min(W - R - g.measureText(lb).width, x(s) - g.measureText(lb).width / 2), H - 6);
      }
      const line = (set, col, width = 2) => {
        g.strokeStyle = col; g.lineWidth = width; g.beginPath(); let started = false;
        for (const c of set) { const v = curveVal(c); if (v == null) continue; started ? g.lineTo(x(c.s), y(v)) : g.moveTo(x(c.s), y(v)); started = true; }
        g.stroke();
      };
      line(recent, COL.recent, 5); line(all, COL.all);   // the recent curve under, wider: seen where they coincide
      if (mx == null) return;
      let best = all[0];
      for (const c of all) if (Math.abs(x(c.s) - mx) < Math.abs(x(best.s) - mx)) best = c;
      const r = recent.find(c => c.s === best.s);
      g.strokeStyle = 'rgba(255,255,255,.35)'; g.beginPath(); g.moveTo(x(best.s), T); g.lineTo(x(best.s), H - B); g.stroke();
      for (const [c, col] of [[best, COL.all], [r, COL.recent]]) {
        const v = c && curveVal(c); if (v == null) continue;
        g.fillStyle = col; g.strokeStyle = '#161b22'; g.lineWidth = 2; g.beginPath(); g.arc(x(c.s), y(v), 5, 0, 7); g.fill(); g.stroke();
      }
      const val = (c) => { const v = c && curveVal(c); return v == null ? '--' : unit === 'w' ? `${v} W` : `${fmt.num(v, 2)} W/kg`; };
      const lines = [durLabel(best.s), t('progress.curve.tip_all', { v: val(best) }), t('progress.curve.tip_recent', { v: val(r) })];
      tip(g, x(best.s), T + 4, lines, W);
    };
    paint(null); hover(cv, paint);
  }

  function tip(g, px, py, lines, W) {
    g.font = '12px system-ui';
    const w = Math.max(...lines.map(l => g.measureText(l).width)) + 14, h = lines.length * 16 + 8;
    const tx = px + 12 + w > W ? px - 12 - w : px + 12;
    g.fillStyle = 'rgba(14,17,22,.92)'; g.fillRect(tx, py, w, h);
    g.fillStyle = '#eef2f6'; lines.forEach((l, i) => { g.font = i ? '12px system-ui' : 'bold 12px system-ui'; g.fillText(l, tx + 7, py + 17 + i * 16); });
  }

  // ---- fitness / fatigue / form
  function drawPmc() {
    const cv = $('#tr-pmc'), rows = data.pmc.slice(-pmcDays);
    const paint = (mx) => {
      const { g, W, H } = canvasCtx(cv);
      const L = 40, R = 12, T = 12, B = 24;
      if (!rows.length) { g.fillStyle = INK; g.fillText(t('progress.pmc.empty'), L, H / 2); return; }
      const hi = Math.max(30, ...rows.map(r => Math.max(r.ctl, r.atl, r.tsb))) * 1.1;
      const lo = Math.min(0, ...rows.map(r => r.tsb)) * 1.1;
      const n = rows.length, x = (i) => L + (W - L - R) * (n === 1 ? 0.5 : i / (n - 1));
      const y = (v) => T + (H - T - B) * (hi - v) / (hi - lo);
      g.lineWidth = 1; g.strokeStyle = GRID; g.fillStyle = INK;
      const step = hi - lo > 150 ? 50 : hi - lo > 60 ? 20 : 10;
      for (let v = Math.ceil(lo / step) * step; v < hi; v += step) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); g.fillText(`${v}`, 6, y(v) + 4); }
      g.strokeStyle = 'rgba(255,255,255,.3)'; g.beginPath(); g.moveTo(L, y(0)); g.lineTo(W - R, y(0)); g.stroke();
      // daily TSS: faint bars on the same TSS scale (clipped at the top)
      const bw = Math.max(1, (W - L - R) / n - 1);
      g.fillStyle = 'rgba(255,255,255,.18)';
      rows.forEach((r, i) => { if (r.tss > 0) { const top = Math.max(T, y(r.tss)); g.fillRect(x(i) - bw / 2, top, bw, y(0) - top); } });
      let lastMonth = -1;
      g.fillStyle = INK;
      rows.forEach((r, i) => {
        const dt = day(r.date);
        if (dt.getMonth() !== lastMonth && dt.getDate() <= (n > 200 ? 31 : 7)) {
          if (lastMonth !== -1 || i === 0) g.fillText(fmt.date(dt, n > 60 ? { month: 'short' } : { day: 'numeric', month: 'short' }), x(i) + 2, H - 6);
          lastMonth = dt.getMonth();
        }
      });
      for (const [k, col] of [['tsb', COL.tsb], ['atl', COL.atl], ['ctl', COL.ctl]]) {
        g.strokeStyle = col; g.lineWidth = 2; g.beginPath();
        rows.forEach((r, i) => i ? g.lineTo(x(i), y(r[k])) : g.moveTo(x(i), y(r[k]))); g.stroke();
      }
      if (mx == null) return;
      const i = Math.max(0, Math.min(n - 1, Math.round((mx - L) / (W - L - R) * (n - 1))));
      const r = rows[i];
      g.strokeStyle = 'rgba(255,255,255,.35)'; g.lineWidth = 1; g.beginPath(); g.moveTo(x(i), T); g.lineTo(x(i), H - B); g.stroke();
      for (const [k, col] of [['ctl', COL.ctl], ['atl', COL.atl], ['tsb', COL.tsb]]) {
        g.fillStyle = col; g.strokeStyle = '#161b22'; g.lineWidth = 2; g.beginPath(); g.arc(x(i), y(r[k]), 5, 0, 7); g.fill(); g.stroke();
      }
      tip(g, x(i), T + 4, [fmtDay(r.date), t('progress.pmc.tip_ctl', { v: Math.round(r.ctl) }), t('progress.pmc.tip_atl', { v: Math.round(r.atl) }),
        t('progress.pmc.tip_tsb', { v: `${r.tsb > 0 ? '+' : ''}${Math.round(r.tsb)}` }), `TSS ${Math.round(r.tss)}`], W);
    };
    paint(null); hover(cv, paint);
  }

  // ---- weekly totals
  function drawWeeks() {
    const cv = $('#tr-weeks'), wk = data.weekly;
    const paint = (mx) => {
      const { g, W, H } = canvasCtx(cv);
      const L = 40, R = 12, T = 12, B = 22;
      const top = Math.max(50, ...wk.map(w => w.tss)) * 1.15;
      const slot = (W - L - R) / wk.length, bw = Math.max(4, slot - 6);
      const y = (v) => H - B - (H - T - B) * v / top;
      g.fillStyle = INK; g.strokeStyle = GRID; g.lineWidth = 1;
      const step = top > 1000 ? 250 : top > 400 ? 100 : 50;
      for (let v = 0; v < top; v += step) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); if (y(v) > T + 14) g.fillText(`${v}`, 6, y(v) + 4); }
      g.fillText('TSS', 6, T + 4);
      wk.forEach((w, i) => {
        const x0 = L + i * slot + (slot - bw) / 2, h = y(0) - y(w.tss);
        g.fillStyle = i === wk.length - 1 ? COL.recent : COL.all;
        if (h > 0) { g.beginPath(); g.roundRect ? g.roundRect(x0, y(w.tss), bw, h, [4, 4, 0, 0]) : g.rect(x0, y(w.tss), bw, h); g.fill(); }
        if (i % (wk.length > 8 ? 2 : 1) === 0 || i === wk.length - 1) {
          g.fillStyle = INK; const lb = fmt.date(day(w.week), { day: 'numeric', month: 'short' });
          g.fillText(lb, x0 + bw / 2 - g.measureText(lb).width / 2, H - 5);
        }
      });
      if (mx == null) return;
      const i = Math.max(0, Math.min(wk.length - 1, Math.floor((mx - L) / slot))), w = wk[i];
      tip(g, L + i * slot + slot / 2, T, [t('progress.weeks.week_of', { date: fmtDay(w.week) }), t('progress.weeks.tip_rides', { count: w.rides, time: hours(w.seconds) }),
        t('progress.weeks.tip_dist', { dist: fmt.distance(w.distance_m, 0), climb: fmt.elevation(w.climbed_m) }), `TSS ${w.tss}`], W);
    };
    paint(null); hover(cv, paint);
  }

  // ---- W/kg over time (training.py wkg_history): FTP over weight each time either changed
  function wkgBox() {
    const h = data.wkg || [];
    if (h.length < 2) return '';
    const a = h[0], b = h[h.length - 1], d = b.wkg - a.wkg;
    return `<section class="tr-sec"><div class="tr-head"><h3>${t('progress.wkg.title')}</h3>
      <span class="hint">${t('progress.wkg.since', { date: fmtDay(a.date), from: fmt.num(a.wkg, 2), to: fmt.num(b.wkg, 2), change: `${d >= 0 ? '+' : '−'}${fmt.num(Math.abs(d), 2)}` })}</span></div>
      <canvas id="tr-wkg" class="tr-chart short"></canvas><p class="hint">${t('progress.wkg.hint')}</p></section>`;
  }
  function drawWkg() {
    const cv = $('#tr-wkg');
    if (!cv) return;
    const h = data.wkg, t0 = day(h[0].date).getTime(), t1 = Math.max(t0 + 864e5, day(h[h.length - 1].date).getTime());
    const paint = (mx) => {
      const { g, W, H } = canvasCtx(cv);
      const L = 44, R = 12, T = 12, B = 22;
      const vals = h.map(p => p.wkg), lo = Math.floor((Math.min(...vals) - 0.1) * 10) / 10, top = Math.ceil((Math.max(...vals) + 0.1) * 10) / 10;
      const y = (v) => H - B - (H - T - B) * (v - lo) / (top - lo);
      const x = (p) => L + (W - L - R) * (day(p.date).getTime() - t0) / (t1 - t0);
      g.fillStyle = INK; g.strokeStyle = GRID; g.lineWidth = 1;
      const step = top - lo > 1 ? 0.5 : top - lo > 0.4 ? 0.2 : 0.1;
      for (let v = Math.ceil(lo / step) * step; v <= top + 1e-9; v += step) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); g.fillText(fmt.num(v, 1), 6, y(v) + 4); }
      g.strokeStyle = COL.all; g.lineWidth = 2; g.beginPath();        // steps: it holds until the next change
      h.forEach((p, i) => { if (!i) g.moveTo(x(p), y(p.wkg)); else { g.lineTo(x(p), y(h[i - 1].wkg)); g.lineTo(x(p), y(p.wkg)); } }); g.stroke();
      g.fillStyle = COL.all; h.forEach(p => { g.beginPath(); g.arc(x(p), y(p.wkg), 3.5, 0, 7); g.fill(); });
      g.fillStyle = INK;
      for (const p of [h[0], h[h.length - 1]]) { const lb = fmt.date(day(p.date), { day: 'numeric', month: 'short' }); g.fillText(lb, Math.max(L, Math.min(W - R - g.measureText(lb).width, x(p) - g.measureText(lb).width / 2)), H - 5); }
      if (mx == null) return;
      let i = 0; h.forEach((p, k) => { if (Math.abs(x(p) - mx) < Math.abs(x(h[i]) - mx)) i = k; });
      const p = h[i];
      tip(g, x(p), T, [fmtDay(p.date), `${fmt.num(p.wkg, 2)} W/kg`, `${p.ftp} W · ${fmt.weight(p.weight_kg)}`], W);
    };
    paint(null); hover(cv, paint);
  }

  // ---- endurance over time (training.py endurance_trend): each long ride's power left after
  // 1000 / 2000 kJ (% FTP), its pacing fade and its Pw:HR drift
  const pctTxt = (v) => v == null ? '--' : `${v > 0 ? '+' : v < 0 ? '−' : '±'}${fmt.num(Math.abs(v), v % 1 ? 1 : 0)}%`;
  function enduranceBox() {
    const rows = data.endurance || [];
    if (!rows.length) return '';
    const hasHr = rows.some(r => r.decoupling_pct != null), has2k = rows.some(r => r.after_kj['2000'] != null);
    return `<section class="tr-sec"><h3>${t('progress.endurance.title')}</h3>
      ${rows.some(r => r.after_kj['1000'] != null) ? `<canvas id="tr-endur" class="tr-chart short"></canvas>` : ''}
      <table class="iv tr-table"><tr><th>${t('progress.ftp_history.date')}</th><th>${t('progress.endurance.ride')}</th><th>${t('progress.weeks.col_time')}</th>
        <th title="${esc(t('activity.stats.durability_title'))}">${t('progress.endurance.after', { kj: '1000' })}</th>${has2k ? `<th>${t('progress.endurance.after', { kj: '2000' })}</th>` : ''}
        <th title="${esc(t('activity.stats.pacing_title'))}">${t('progress.endurance.pacing')}</th>${hasHr ? `<th title="${esc(t('activity.stats.decoupling_title'))}">${t('activity.stats.decoupling')}</th>` : ''}</tr>
      ${rows.slice(-8).reverse().map(r => `<tr><td><a href="#" data-ride="${esc(r.id)}">${fmtDay(r.date)}</a></td><td>${esc(r.name)}</td><td>${hours(r.seconds || 0)}</td>
        <td>${r.after_kj['1000'] != null ? `${r.after_kj['1000']}%` : '--'}</td>${has2k ? `<td>${r.after_kj['2000'] != null ? `${r.after_kj['2000']}%` : '--'}</td>` : ''}
        <td>${t(`activity.stats.pacing_${r.verdict}`)} <small class="hint">(${pctTxt(r.fade_pct)})</small></td>${hasHr ? `<td>${pctTxt(r.decoupling_pct)}</td>` : ''}</tr>`).join('')}</table>
      <p class="hint">${t('progress.endurance.hint')}</p></section>`;
  }
  function drawEndurance() {
    const cv = $('#tr-endur');
    if (!cv) return;
    const pts = data.endurance.filter(r => r.after_kj['1000'] != null);
    const paint = (mx) => {
      const { g, W, H } = canvasCtx(cv);
      const L = 40, R = 12, T = 12, B = 22;
      const vals = pts.map(r => r.after_kj['1000']), lo = Math.min(60, ...vals) - 5, top = Math.max(100, ...vals) + 5;
      const y = (v) => H - B - (H - T - B) * (v - lo) / (top - lo);
      const x = (i) => pts.length === 1 ? (L + W - R) / 2 : L + (W - L - R) * i / (pts.length - 1);
      g.fillStyle = INK; g.strokeStyle = GRID; g.lineWidth = 1;
      for (let v = Math.ceil(lo / 10) * 10; v < top; v += 10) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); g.fillText(`${v}%`, 4, y(v) + 4); }
      g.strokeStyle = COL.all; g.lineWidth = 2; g.beginPath();
      pts.forEach((r, i) => (i ? g.lineTo(x(i), y(vals[i])) : g.moveTo(x(i), y(vals[i])))); g.stroke();
      g.fillStyle = COL.all; pts.forEach((r, i) => { g.beginPath(); g.arc(x(i), y(vals[i]), 3.5, 0, 7); g.fill(); });
      g.fillStyle = INK;
      for (const i of new Set([0, pts.length - 1])) { const lb = fmt.date(day(pts[i].date), { day: 'numeric', month: 'short' }); g.fillText(lb, Math.max(L, Math.min(W - R - g.measureText(lb).width, x(i) - g.measureText(lb).width / 2)), H - 5); }
      if (mx == null) return;
      let i = 0; pts.forEach((_, k) => { if (Math.abs(x(k) - mx) < Math.abs(x(i) - mx)) i = k; });
      const r = pts[i];
      tip(g, x(i), T, [`${fmtDay(r.date)} · ${r.name}`, `${t('progress.endurance.after', { kj: '1000' })}: ${vals[i]}%`, `${t('progress.endurance.pacing')}: ${t(`activity.stats.pacing_${r.verdict}`)} (${pctTxt(r.fade_pct)})`], W);
    };
    paint(null); hover(cv, paint);
  }

  // ---- each climb ridden more than once (training.py climb_history): every effort, against the best
  const passNames = {};
  // m:ss, or h:mm:ss from an hour
  const clock = (sec) => { const v = Math.round(sec), h = Math.floor(v / 3600), m = Math.floor(v % 3600 / 60), x = String(v % 60).padStart(2, '0');
    return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`; };          // route id -> {climb id: "Ebbetts Pass"} (summits.py), fetched once
  function climbsBox() {
    const cs = data.climbs || [];
    if (!cs.length) return '';
    return `<section class="tr-sec"><h3>${t('progress.climbs.title')}</h3>
      ${cs.slice(0, 8).map(c => {
        const last = c.efforts.slice(-6).reverse();
        return `<h4 class="tr-climb"><span data-pass="${esc(c.route_id)}|${esc(c.climb_id)}">${esc(climbLabel(c))}</span> <small class="hint">${esc(c.route_name)}</small></h4>
        <table class="iv tr-table"><tr><th>${t('progress.ftp_history.date')}</th><th>${t('activities.col.time')}</th><th>${t('progress.climbs.vs_best')}</th><th>${t('activities.col.avg_w')}</th></tr>
        ${last.map(e => `<tr><td><a href="#" data-ride="${esc(e.id)}">${fmtDay(e.date)}</a></td><td>${clock(e.time_s)}${e.time_s === c.best_s ? ' 🏆' : ''}</td>
          <td>${e.time_s === c.best_s ? '--' : `+${clock(e.time_s - c.best_s)}`}</td><td>${e.avg_power || '--'}</td></tr>`).join('')}</table>`;
      }).join('')}
      <p class="hint">${t('progress.climbs.hint')}</p></section>`;
  }
  const climbLabel = (c) => passNames[c.route_id]?.[c.climb_id]
    || (c.name === 'The climb' ? t('hud.climb.name_one') : /^Climb \d+$/.test(c.name) ? t('hud.climb.name_n', { n: c.name.slice(6) }) : c.name);
  function namePasses() {
    for (const rid of new Set((data.climbs || []).slice(0, 8).map(c => c.route_id))) {
      if (passNames[rid]) continue;
      passNames[rid] = {};
      fetch(`/api/routes/${encodeURIComponent(rid)}/summits`).then(r => (r.ok ? r.json() : null)).then(s => {
        if (!s || !s.names) return;
        passNames[rid] = s.names;
        for (const c of data.climbs) {
          const el = document.querySelector(`[data-pass="${CSS.escape(`${c.route_id}|${c.climb_id}`)}"]`);
          if (el && c.route_id === rid) el.textContent = climbLabel(c);
        }
      }).catch(() => {});
    }
  }

  // time in power / HR zone per week (rides saved with zones; zones.js colours)
  function weekZones() {
    const wk = data.weekly.slice(-6).reverse().filter(w => (w.power_zones || []).some(x => x) || (w.hr_zones || []).some(x => x));
    if (!wk.length) return '';
    const hasHr = wk.some(w => (w.hr_zones || []).some(x => x));
    return `<section class="tr-sec"><h3>${t('progress.zones.title')}</h3><table class="iv tr-table tr-zones"><tr><th>${t('progress.zones.week_of')}</th><th>${t('zones.power')}</th>${hasHr ? `<th>${t('zones.hr')}</th>` : ''}</tr>
      ${wk.map(w => `<tr><td>${fmtDay(w.week)}</td><td>${zoneStrip(w.power_zones)}</td>${hasHr ? `<td>${zoneStrip(w.hr_zones, 'hr')}</td>` : ''}</tr>`).join('')}</table>
      <p class="hint">${t('progress.zones.hint')}</p></section>`;
  }

  function weeksTable() {
    const wk = data.weekly.slice(-6).reverse();
    return `<table class="iv tr-table"><tr><th>${t('progress.weeks.col_week')}</th><th>${t('progress.weeks.col_rides')}</th><th>${t('progress.weeks.col_time')}</th><th>${t('progress.weeks.col_distance')}</th><th>TSS</th><th>${t('progress.weeks.col_climbing')}</th></tr>
      ${wk.map(w => `<tr><td>${fmtDay(w.week)}</td><td>${w.rides}</td><td>${hours(w.seconds)}</td><td>${fmt.distance(w.distance_m, 1)}</td><td>${w.tss}</td><td>${fmt.elevation(w.climbed_m)}</td></tr>`).join('')}</table>`;
  }

  // ------------------------------------------------------------------ plan --
  function planHtml() {
    const v = planView;
    if (!v) return '';
    if (!v.plan) {
      return `<h3>${t('plans.title')}</h3><p class="hint">${t('plans.intro')}</p>
        <div class="cards tr-plans">${v.templates.map((tp, i) => `<div class="card ${i === 0 ? 'selected' : ''}" data-tpl="${tp.id}"><h3>${esc(planName(tp.id, tp.name))}</h3>
          <div class="meta">${t('plans.weeks', { count: tp.weeks })}</div><div class="desc">${esc(tOr(`plans.templates.${tp.id}.description`, tp.description))}</div></div>`).join('')}</div>
        <div class="row tr-event hidden"><label>${t('plans.event.date')} <input type="date" id="tr-event-date"></label>
          <label>${t('plans.event.name')} <input type="text" id="tr-event-name" maxlength="80" placeholder="${t('plans.event.name_hint')}"></label></div>
        <div class="row"><label>${t('plans.per_week')} <select id="tr-days">${[2, 3, 4, 5, 6].map(n => `<option ${n === 4 ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
          <button class="primary" id="tr-start">${t('plans.start')}</button></div>`;
    }
    const p = v.plan, today = data ? data.today : new Date().toISOString().slice(0, 10);
    const status = p.status === 'paused' ? t('plans.status.paused', { date: fmtDay(p.paused_on) }) : p.status === 'done' ? t('plans.status.done') : t('plans.status.active');
    const weeks = p.weeks.map(w => {
      const cells = [];
      for (let k = 0; k < 7; k++) {
        const dt = day(w.start); dt.setDate(dt.getDate() + k);
        const iso = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
        const e = p.entries.find(x => x.date === iso && x.week === w.n);
        cells.push(`<td class="${iso === today ? 'today' : ''} ${e ? 'st-' + e.status : 'rest'}"><small>${fmt.date(dt, { weekday: 'short' })} ${dt.getDate()}</small>
          ${e ? `<b>${esc(e.name)}</b><span>${Math.round(e.duration_s / 60)} min · ${e.planned_tss}${e.swapped ? ` · ${t('plans.cal.swapped')}` : ''}${e.feel ? ` · ${t(`plans.feel.${e.feel}`)}` : ''}</span>` : ''}</td>`);
      }
      return `<tr><th>${t('plans.cal.week_short', { n: w.n })}<small>${esc(tOr(`plans.week_kinds.${slug(w.kind)}`, w.kind))}${w.repeat ? ` ${t('plans.cal.again')}` : ''}</small></th>${cells.join('')}</tr>`;
    }).join('');
    const ev = p.event, toGo = ev ? Math.round((day(ev.date) - day(today)) / 86400000) : null;
    const evLine = ev ? `<div class="tr-event-line">${toGo > 0 ? t('plans.event.to_go', { count: toGo, name: ev.name || t('plans.event.the_event') })
      : toGo === 0 ? t('plans.event.today', { name: ev.name || t('plans.event.the_event') }) : t('plans.event.past', { name: ev.name || t('plans.event.the_event') })}
      · ${fmtDay(ev.date)}${p.start > today ? ` · ${t('plans.event.starts', { date: fmtDay(p.start) })}` : ''}</div>` : '';
    return `${evLine}<div class="tr-head"><h3>${esc(planName(p.template, p.name))}</h3><span class="hint">${status} · ${t('plans.rides_a_week', { count: p.days_per_week })} · ${t('plans.intensity', { pct: Math.round(p.scale * 100) })}</span>
        <span class="sep" style="flex:1"></span>
        ${p.status === 'active' ? `<button data-plan="pause">${t('plans.pause')}</button>` : p.status === 'paused' ? `<button class="primary" data-plan="resume">${t('plans.resume')}</button>` : ''}
        <button class="danger" data-plan="quit">${p.status === 'done' ? t('plans.close') : t('plans.quit')}</button></div>
      <div class="tr-cal-wrap"><table class="tr-cal">${weeks}</table></div>
      <div class="tr-legend">${['done', 'missed', 'skipped', 'planned'].map(k => `<span><i class="st-${k}"></i>${t(`plans.cal.${k}`)}</span>`).join('')}</div>
      <ul class="tr-log">${p.log.slice(-4).reverse().map(l => `<li><small>${fmtDay(l.date)}</small> ${esc(logText(l))}</li>`).join('')}</ul>`;
  }

  function bindPlan() {
    // an event plan asks for the event's date (and a name): it ends on that day
    const eventBox = () => {
      const sel = $('#tr-plan [data-tpl].selected'), tp = sel && planView.templates.find(x => x.id === sel.dataset.tpl);
      const box = $('#tr-plan .tr-event');
      if (box) box.classList.toggle('hidden', !(tp && tp.event));
    };
    $$('#tr-plan [data-tpl]').forEach(c => c.onclick = () => { $$('#tr-plan [data-tpl]').forEach(x => x.classList.toggle('selected', x === c)); eventBox(); });
    eventBox();
    const start = $('#tr-start');
    if (start) start.onclick = async () => {
      const tpl = $('#tr-plan [data-tpl].selected').dataset.tpl;
      const tp = planView.templates.find(x => x.id === tpl), body = { template: tpl, days_per_week: Number($('#tr-days').value) };
      if (tp && tp.event) {
        if (!$('#tr-event-date').value) { toast(t('plans.event.need_date')); return; }
        body.event = $('#tr-event-date').value; body.event_name = $('#tr-event-name').value.trim();
      }
      try { planView = await post('/api/training/plan', body); }
      catch (e) { toast(e.message); return; }
      toast(planView.plan && planView.plan.start > (data ? data.today : new Date().toISOString().slice(0, 10))
        ? t('plans.event.started_later', { date: fmtDay(planView.plan.start) }) : t('plans.started'));
      $('#tr-plan').innerHTML = planHtml(); bindPlan(); renderToday();
    };
    $$('#tr-plan [data-plan]').forEach(b => b.onclick = async () => {
      const act = b.dataset.plan;
      if (act === 'quit' && planView.plan.status !== 'done' && !await ask(t('plans.quit_confirm'))) return;
      try { planView = await post('/api/training/plan/action', { action: act }); } catch (e) { toast(e.message); return; }
      $('#tr-plan').innerHTML = planHtml(); bindPlan(); renderToday();
    });
  }

  // ------------------------------------------------ Workouts tab: today --
  async function refreshToday() {
    if (!on) return;
    const r = await fetch('/api/training/plan');
    if (!r.ok) return;
    planView = await r.json();
    renderToday();
  }

  function renderToday() {
    const box = $('#today-workout');
    const p = planView && planView.plan;
    if (!on || !p || p.status === 'quit') {
      box.classList.toggle('hidden', !on);
      box.innerHTML = on ? `<span class="hint">${t('plans.today.none')}</span>` : '';
      bindGoto(box);
      return;
    }
    box.classList.remove('hidden');
    const tw = p.today_workout, td = p.today, nx = p.next, name = esc(planName(p.template, p.name));
    let body;
    if (p.status === 'paused') body = `<span class="hint">${t('plans.today.paused', { name })}</span> <a href="#" data-goto="progress">${t('plans.today.resume')}</a>`;
    else if (p.status === 'done') body = `<span class="hint">${t('plans.today.finished', { name })}</span>`;
    else if (tw) {
      const route = app.routes.find(r => r.id === app.routeId);
      body = `<div class="tw-main"><div><small>${t('plans.today.label', { week: tw.plan_week, name })}</small>
          <h3>${esc(tw.name)}</h3><div class="meta">${Math.round(tw.duration_s / 60)} min · TSS ${tw.tss}${tw.plan_scale !== 1 ? ` · ${t('plans.today.at', { pct: Math.round(tw.plan_scale * 100) })}` : ''}</div></div>
          <button class="primary big" id="tw-go" ${route ? '' : 'disabled'}>${route ? t('plans.today.ride_on', { route: esc(route.name) }) : t('plans.today.ride')}</button></div>
        <canvas></canvas><div class="hint">${esc(tw.description || '')}${route ? '' : ` ${t('plans.today.import_route')}`}</div>`;
    } else if (td && td.status === 'done') body = `<span>${t('plans.today.done', { name: esc(td.name) })}</span>${nx ? ` <span class="hint">${t('plans.today.next', { date: fmtDay(nx.date), name: esc(nx.name) })}</span>` : ''}`;
    else body = `<span>${t('plans.today.rest')}</span>${nx ? ` <span class="hint">${t('plans.today.next_long', { date: fmtDay(nx.date), name: esc(nx.name), min: Math.round(nx.duration_s / 60) })}</span>` : ''}`;
    box.innerHTML = body;
    if (tw) {
      drawWorkout(box.querySelector('canvas'), tw.segments);
      $('#tw-go').onclick = () => {
        app.extraWorkout = tw; app.workoutId = tw.id;
        startRide();
      };
    }
    bindGoto(box);
  }

  function bindGoto(box) {
    box.querySelectorAll('[data-goto]').forEach(a => a.onclick = (e) => { e.preventDefault(); $(`nav [data-tab=${a.dataset.goto}]`).click(); });
  }

  // ------------------------------------------- after a ride: how hard was it --
  function summaryBlock(s, aid) {
    if (!on || !aid || !String(s.workout_id || '').startsWith('plan-')) return '';
    return `<div class="group-box tr-feel" data-aid="${esc(aid)}"><b>${t('plans.feel.question')}</b> <span class="hint">${t('plans.feel.hint')}</span>
      <div class="row">${FEEL.map(k => `<button data-feel="${k}">${t(`plans.feel.${k}_button`)}</button>`).join('')}</div></div>`;
  }
  document.addEventListener('click', async (e) => {
    const b = e.target.closest('.tr-feel [data-feel]');
    if (!b) return;
    const box = b.closest('.tr-feel');
    box.querySelectorAll('button').forEach(x => { x.disabled = true; x.classList.toggle('primary', x === b); });
    try {
      const r = await post('/api/training/feedback', { activity_id: box.dataset.aid, feel: b.dataset.feel });
      box.querySelector('.hint').textContent = t('plans.feel.thanks', { pct: Math.round(r.scale * 100) });
      refreshToday();
    } catch (err) { toast(err.message); box.querySelectorAll('button').forEach(x => x.disabled = false); }
  });

  // a new language: draw the Progress tab and today's workout again
  onLanguageChange(() => {
    if (!on) return;
    if (data && !$('#tab-progress').classList.contains('hidden')) render();
    renderToday();
  });

  return { configure, open, refreshToday, summaryBlock, get on() { return on; } };
}
