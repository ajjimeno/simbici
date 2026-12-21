// Competitions in the browser: the event calendar (Events tab), creating and editing events,
// signing up, the waiting room, the live leaderboard, following a rider with the camera,
// spectating, the race profile with every rider on it, and results.
//
// The server shapes are in docs/racing.md (EventSummary, RaceView, Results). The top half of
// this file is pure (no DOM, no three.js) so it can be tested in node; initRace() wires the
// page. From the console, window.simbici.mockRace() runs a fake race on the selected route.

import { t, fmt, lang, errorText, onLanguageChange, unitInput, readUnitInput } from './i18n.js';
import { ask } from './ask.js';

// ------------------------------------------------------------- pure helpers --
export const DEFAULT_CATEGORIES = [
  { id: 'A', name: 'A (4.0+ W/kg)', min_wkg: 4.0, max_wkg: null, start_offset_s: 0, bots: 5, color: '#e63946' },
  { id: 'B', name: 'B (3.2-4.0 W/kg)', min_wkg: 3.2, max_wkg: 4.0, start_offset_s: 0, bots: 5, color: '#2a9d8f' },
  { id: 'C', name: 'C (2.5-3.2 W/kg)', min_wkg: 2.5, max_wkg: 3.2, start_offset_s: 0, bots: 5, color: '#457b9d' },
  { id: 'D', name: 'D (under 2.5 W/kg)', min_wkg: 0.0, max_wkg: 2.5, start_offset_s: 0, bots: 5, color: '#ffb703' },
];
export const SPRINT_POINTS = [10, 8, 6, 5, 4, 3, 2, 1];
const DIFFICULTY = { easy: 0.85, normal: 1.0, hard: 1.15 };

export const esc = (t) => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// colours from the network go into style attributes and canvases: only #rrggbb gets through
export const safeColor = (c, fallback = '#888888') => typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c) ? c : fallback;
const ID = /^[A-Za-z0-9_.:-]{1,64}$/;
const okId = (id) => typeof id === 'string' && ID.test(id);

// 0:42, 12:05, 1:02:33
export function fmtClock(s) {
  if (s == null || !isFinite(s)) return '--';
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), sec = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}
export const fmtGap = (s) => `+${fmtClock(s)}`;
export const fmtKm = (m) => fmt.distance(m || 0, m >= 100000 ? 0 : 1);   // km or miles
// a whole number for HTML (results come from a race server: never interpolate them raw)
const int = (x) => { const n = Math.round(Number(x)); return Number.isFinite(n) ? n : 0; };
// 1st, 2nd... / 1.º, 2.º...: the language's ordinal rules pick the form
const ORD_FORM = { one: 'st', two: 'nd', few: 'rd', other: 'th', zero: 'th', many: 'th' };
const ordinal = (n) => { n = int(n); return t(`race.ordinal.${ORD_FORM[new Intl.PluralRules(lang(), { type: 'ordinal' }).select(n)]}`, { n }); };

// The leaderboard's time column: race time for a category leader, +m:ss behind it, the
// distance when there is no time gap yet, the start offset while waiting, DNF / DNS.
export function gapCell(r) {
  if (r.state === 'dnf') return 'DNF';
  if (r.state === 'dns') return 'DNS';
  if (r.state === 'waiting') return r.start_offset_s ? t('race.gap.start_offset', { offset: fmtClock(r.start_offset_s) }) : t('race.gap.waiting');
  if (r.gap_s != null && r.gap_s >= 0.5) return fmtGap(r.gap_s);
  if (r.gap_s != null || r.state === 'finished') return fmtClock(r.time_s);
  return fmtKm(r.distance);
}

// Calendar groups: upcoming (soonest first), live, finished and cancelled (latest first).
export function bucketEvents(events) {
  const out = { upcoming: [], live: [], finished: [] };
  for (const e of events || []) {
    if (e.status === 'live') out.live.push(e);
    else if (e.status === 'upcoming') out.upcoming.push(e);
    else out.finished.push(e);
  }
  out.upcoming.sort((a, b) => a.start_at - b.start_at);
  out.live.sort((a, b) => a.start_at - b.start_at);
  out.finished.sort((a, b) => b.start_at - a.start_at);
  return out;
}

// Leaderboard rows for a tab: "overall" (by pos) or a category id (by cat_pos).
export function leaderboardRows(view, tab = 'overall') {
  const rows = (view && view.riders) || [];
  if (tab === 'overall') return [...rows].sort((a, b) => (a.pos || 1e9) - (b.pos || 1e9));
  return rows.filter(r => r.category === tab).sort((a, b) => (a.cat_pos || 1e9) - (b.cat_pos || 1e9));
}

// Level of detail for the 3D field. `riders`: [{id, gap}] (metres from the camera's subject).
// The nearest `full` get the detailed rider model (one already holding a model keeps it while it
// is within the nearest full + 6, so models aren't swapped back and forth), the rest up to `max`
// are instanced low-poly figures; name tags go on the nearest `tags` plus me and the followed rider.
export function lodPlan(riders, { me = null, follow = null, full = 24, max = 150, tags = 12, hasModel = null } = {}) {
  const near = [...riders].sort((a, b) => Math.abs(a.gap) - Math.abs(b.gap)).slice(0, max);
  const rank = new Map(near.map((r, i) => [r.id, i]));
  const fullSet = new Set();
  if (follow != null && rank.has(follow)) fullSet.add(follow);
  if (hasModel) for (const id of hasModel) if (rank.has(id) && rank.get(id) < full + 6 && fullSet.size < full) fullSet.add(id);
  for (const r of near) { if (fullSet.size >= full) break; fullSet.add(r.id); }
  const tagSet = new Set(near.slice(0, tags).map(r => r.id));
  for (const id of [me, follow]) if (id != null && rank.has(id)) tagSet.add(id);
  return { full: fullSet, instanced: near.map(r => r.id).filter(id => !fullSet.has(id)), tags: tagSet };
}

// Why a result is under review (the race server's reasons), in words.
const REVIEW_REASONS = new Set(['power_5s', 'power_20min', 'speed', 'distance', 'speed_power']);
export function reviewText(reasons) {
  const what = (reasons || []).filter(r => REVIEW_REASONS.has(r)).map(r => t(`race.review.${r}`));
  return t('race.review.implausible', { what: what.length ? fmt.list(what) : t('race.review.numbers') });
}

// The create / edit form's values -> the event body the server validates (Event.create).
// v: {name, description, route_id, route_name, out_and_back, format, start (epoch s or a
// datetime-local string), laps, categories [{id, name, min_wkg, max_wkg, bots, start_offset_s,
// color}], difficulty, drafting, tt_interval_s, enforce_categories, timing_points "auto" or
// [{kind, name, km, kom_category}], created_by}
export function createBody(v) {
  const num = (x, d) => { const n = Number(x); return x === '' || x == null || !isFinite(n) ? d : n; };
  const start = typeof v.start === 'number' ? v.start : new Date(v.start).getTime() / 1000;
  const format = v.format === 'tt' ? 'tt' : 'road';
  const body = {
    name: String(v.name || '').trim().slice(0, 80), description: String(v.description || '').slice(0, 500),
    route_id: v.route_id, route_name: v.route_name || '', out_and_back: !!v.out_and_back, format,
    start_at: Math.round(start), laps: Math.max(1, Math.round(num(v.laps, 1))),
    categories: (v.categories || DEFAULT_CATEGORIES).map(c => ({
      id: String(c.id).trim(), name: String(c.name || c.id).trim().slice(0, 40),
      min_wkg: num(c.min_wkg, 0), max_wkg: num(c.max_wkg, null),
      start_offset_s: Math.round(num(c.start_offset_s, 0)), bots: Math.round(num(c.bots, 0)),
      color: safeColor(c.color),
    })),
    bot_difficulty: v.difficulty in DIFFICULTY ? v.difficulty : num(v.difficulty, 1.0),
    drafting: format === 'road' && v.drafting !== false,
    tt_interval_s: Math.round(num(v.tt_interval_s, 30)),
    enforce_categories: v.enforce_categories !== false,
  };
  if (v.created_by) body.created_by = String(v.created_by).slice(0, 40);
  if (v.timing_points === 'auto' || v.timing_points == null) body.timing_points = 'auto';
  else {
    const seen = {};
    body.timing_points = v.timing_points.map(t => {
      const kind = ['sprint', 'kom', 'split'].includes(t.kind) ? t.kind : 'split';
      seen[kind] = (seen[kind] || 0) + 1;
      const tp = { id: `${kind}-${seen[kind]}`, name: String(t.name || '').trim().slice(0, 40) || `${kind} ${seen[kind]}`,
        kind, distance_m: Math.round(num(t.km, 0) * 1000), laps: [] };
      if (kind === 'kom') tp.kom_category = t.kom_category || 'Cat 4';
      return tp;
    });
  }
  return body;
}

// A small deterministic generator.
function rng(seed) {
  let a = seed >>> 0;
  return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
const FIRST = ['Ann', 'Marta', 'Luis', 'Kai', 'Noor', 'Tom', 'Ines', 'Ravi', 'Zoe', 'Ben', 'Ada', 'Joe', 'Mia', 'Leo', 'Eva', 'Sam'];
const LAST = ['Ruiz', 'Smith', 'Chen', 'Okafor', 'Rossi', 'Novak', 'Silva', 'Berg', 'Kim', 'Ward', 'Haas', 'Lopez'];

// A fake RaceView `t` seconds after the gun, shaped like the server's (docs/racing.md), for
// trying the UI without a race server: `n` riders in A-D, road (packs per category) or tt
// (30 s intervals).
export function mockView({ t = 120, n = 100, lapM = 20000, laps = 1, format = 'road', role = 'spectator', me = null,
  follow = null, seed = 7 } = {}) {
  const R = rng(seed), total = lapM * laps, cats = DEFAULT_CATEGORIES;
  const riders = [];
  for (let i = 0; i < n; i++) {
    const c = cats[i % cats.length], lo = c.min_wkg || 1.8, hi = c.max_wkg || 5.2;
    const wkg = +(lo + (hi - lo) * R()).toFixed(2);
    const bot = !(me && i === 0);
    const id = bot ? `bot-${c.id.toLowerCase()}-${i}-${(seed * 7919 + i).toString(16).slice(-4)}` : me;
    // road: everyone near their category's pace (packs), tt: everyone their own pace
    const pace = format === 'road' ? 9 + 1.2 * (c.min_wkg || 2) + (wkg - lo) * 0.25 + R() * 0.25 : 8 + wkg * 1.5;
    riders.push({ id, name: bot ? `${FIRST[i % FIRST.length]} ${LAST[(i * 7) % LAST.length]}` : 'You',
      category: c.id, is_bot: bot, country: null, kit: [c.color, '#ffffff'], wkg, pace, c,
      start_offset_s: format === 'tt' ? Math.floor(i / cats.length) * 30 + (i % cats.length) * 7.5 : 0 });
  }
  for (const r of riders) {
    const el = t - r.start_offset_s;
    // a slow wave so positions change
    const d = el <= 0 ? 0 : Math.max(0, el * r.pace + 30 * Math.sin(el / 40 + r.pace * 3));
    r.state = el < 0 ? 'waiting' : d >= total ? 'finished' : 'racing';
    r.distance = +Math.min(total, d).toFixed(1);
    r.time_s = el < 0 ? null : +(r.state === 'finished' ? total / r.pace : el).toFixed(2);
    r.speed_kmh = r.state === 'racing' ? +(r.pace * 3.6).toFixed(1) : 0;
    r.power = r.state === 'racing' ? Math.round(r.wkg * 70 * (0.9 + 0.2 * Math.sin(el / 9 + r.pace))) : 0;
    r.wkg = +(r.power / 70).toFixed(2);      // live W/kg in a tick (the field entry has the FTP's)
    r.lap = Math.min(laps, 1 + Math.floor(r.distance / lapM));
    r.draft = format === 'road' && r.state === 'racing' ? Math.round(10 + 20 * Math.abs(Math.sin(el / 13 + r.pace))) : 0;
  }
  const cls = { finished: 0, racing: 1, waiting: 2, dnf: 3, dns: 4 };
  const order = (a, b) => cls[a.state] - cls[b.state] ||
    (a.state === 'finished' ? a.time_s - b.time_s : a.state === 'racing' ? b.distance - a.distance : a.start_offset_s - b.start_offset_s) ||
    (a.id < b.id ? -1 : 1);
  riders.sort(order).forEach((r, i) => { r.pos = i + 1; });
  const sprintAt = lapM / 2;
  for (const c of cats) {
    const rs = riders.filter(r => r.category === c.id);
    rs.forEach((r, i) => { r.cat_pos = i + 1; });
    const lead = rs[0];
    for (const r of rs) {
      r.gap_s = r.state === 'finished' && lead.state === 'finished' ? +(r.time_s - lead.time_s).toFixed(1)
        : r.state === 'racing' ? +Math.max(0, (lead.distance - r.distance) / r.pace).toFixed(1) : null;
      if (r.gap_s != null && r === lead) r.gap_s = 0;
      r.points = 0; r.kom = 0;
    }
    if (format === 'road') rs.filter(r => r.distance >= sprintAt).slice(0, 8).forEach((r, i) => { r.points = SPRINT_POINTS[i]; });
  }
  const tps = format === 'road'
    ? [{ id: 'sprint-1', name: 'Sprint', kind: 'sprint', distance_m: sprintAt, laps: [], kom_category: null },
      { id: 'kom-1', name: 'KOM', kind: 'kom', distance_m: Math.round(lapM * 0.75), laps: [], kom_category: 'Cat 3' }]
    : [{ id: 'split-1', name: 'Split 1', kind: 'split', distance_m: Math.round(lapM / 3), laps: [], kom_category: null },
      { id: 'split-2', name: 'Split 2', kind: 'split', distance_m: Math.round(lapM * 2 / 3), laps: [], kom_category: null }];
  const leader = riders[0];
  const followId = follow || (role === 'rider' && me) || leader.id;
  const subj = riders.find(r => r.id === followId) || leader;
  const phase = t < 0 ? 'waiting' : riders.every(r => r.state === 'finished') ? 'finished' : 'racing';
  const now = 1765562400 + t;
  const myOffset = role === 'rider' && me ? (riders.find(r => r.id === me) || {}).start_offset_s || 0 : 0;
  const event = {
    id: '00000000beef', name: format === 'tt' ? 'Mock time trial' : 'Mock road race', description: '', format,
    route_id: 'mock', route_name: 'Mock route', out_and_back: false, route_distance_m: lapM, route_loop: laps > 1,
    laps, distance_m: total, start_at: 1765562400, categories: cats.map(c => ({ ...c, bots: n / 4 })),
    timing_points: tps, drafting: format === 'road', bot_difficulty: 1.0, tt_interval_s: 30, max_riders: 200,
    enforce_categories: true, created_by: 'mock', started_at: t >= 0 ? 1765562400 : null, finished_at: null,
    cancelled: false, cancel_reason: '', entrant_count: n - riders.filter(r => r.is_bot).length,
    counts: Object.fromEntries(cats.map(c => [c.id, 0])), status: t < 0 ? 'upcoming' : 'live',
    waiting_open: t < 0 && t > -600, signup_open: t < 300, phase,
  };
  return {
    event, role, phase, status: 'connected', error: '', t, server_now: now, countdown_s: myOffset - t,
    me: role === 'rider' ? me : null, follow: subj.id, subject_distance: subj.distance,
    riders: riders.map(({ pace, c, ...r }) => ({ ...r, color: c.color, me: role === 'rider' && r.id === me,
      gap_m: +(r.distance - subj.distance).toFixed(1) })),
    results: null,
  };
}

// ------------------------------------------------------------------ the page --
// ctx: {world, send, toast, app, enterHud, leaveHud, drawHudProfile, drawMinimap, hudScale, loadRoutes,
//       selectRoute, outAndBack, fmtTime}
export function initRace(ctx) {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => [...document.querySelectorAll(s)];
  const { world, send, toast, app } = ctx;
  const S = {
    info: null, events: [], offset: 0,       // offset: server clock - local clock (s)
    active: null,                            // {eventId, role, event, mock}
    view: null, tab: 'overall', follow: undefined, followAt: 0,
    profileAt: 0, fieldKey: '', pickKey: '', resultsShown: false, editing: null,
  };

  async function api(method, url, body) {
    const r = await fetch(url, { method, headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined });
    let j = {};
    try { j = await r.json(); } catch { j = {}; }
    if (!r.ok) throw new Error(errorText(j, `${r.status} ${r.statusText}`));
    return j;
  }
  const fail = (e) => toast(e.message || String(e), 6000);
  // the server's words for phases, rider states and timing point kinds, in the user's language
  const PHASES = new Set(['waiting', 'racing', 'finished']);
  const phaseText = (p) => PHASES.has(p) ? t(`race.phase.${p}`) : p;
  const STATES = new Set(['waiting', 'racing', 'finished', 'dnf', 'dns']);
  const stateText = (st) => STATES.has(st) ? t(`race.state.${st}`) : st;
  const tpKind = (k) => ['sprint', 'kom', 'split'].includes(k) ? t(`race.tp.${k}`) : k;
  const localTime = (at) => (at - S.offset) * 1000;

  // ----------------------------------------------------------- calendar --
  async function loadEvents() {
    try {
      const [info, list] = await Promise.all([api('GET', '/api/race'), api('GET', '/api/race/events')]);
      S.info = info; S.events = Array.isArray(list.events) ? list.events : [];
      S.offset = (list.server_now || Date.now() / 1000) - Date.now() / 1000;
    } catch (e) {
      S.info = { error: e.message }; S.events = [];
    }
    renderEvents();
  }

  function catChips(ev) {
    return (ev.categories || []).map(c => `<span class="cat-chip" style="--c:${safeColor(c.color)}" title="${esc(c.name)}">${esc(c.id)}
      <b>${(ev.counts || {})[c.id] || 0}</b>${c.bots ? `<small>${t('race.card.bots', { count: c.bots })}</small>` : ''}</span>`).join('');
  }

  function eventCard(ev) {
    const me = ev.me || {}, start = localTime(ev.start_at);
    const st = ev.status, canRide = me.signed_up && (ev.waiting_open || st === 'live');
    const btn = (act, label, cls = '') => `<button data-act="${act}" data-id="${esc(ev.id)}" class="${cls}">${label}</button>`;
    const acts = [
      canRide ? btn('ride', t('race.card.ride'), 'primary') : '',
      !me.signed_up && ev.signup_open ? btn('signup', t('race.card.signup'), canRide ? '' : 'primary') : '',
      me.signed_up && st === 'upcoming' ? btn('withdraw', t('race.card.withdraw')) : '',
      st === 'live' || ev.waiting_open ? btn('watch', t('race.card.watch')) : '',
      st === 'finished' ? btn('results', t('race.card.results'), 'primary') : '',
      me.admin && (st === 'upcoming' || st === 'live') && ev.entrant_count ? btn('riders', t('race.card.riders')) : '',
      me.admin && st === 'upcoming' ? btn('edit', t('race.card.edit')) + btn('cancel', t('race.card.cancel'), 'danger') : '',
      me.admin && (st === 'finished' || st === 'cancelled') ? btn('delete', t('race.card.delete')) : '',
    ].join('');
    return `<div class="card ev-card ${esc(st)}" data-id="${esc(ev.id)}">
      <h3>${esc(ev.name)} <span class="fmt ${ev.format === 'tt' ? 'tt' : ''}">${ev.format === 'tt' ? t('race.format.tt') : t('race.format.road')}</span>${ev.visibility === 'private' ? ` <span class="fmt priv" title="${esc(t('race.card.private_title'))}">${t('race.card.private')}</span>` : ''}</h3>
      ${me.invite ? `<div class="meta">${t('race.card.invite', { code: `<b class="invite">${esc(me.invite)}</b>` })} <small class="hint">${t('race.card.invite_hint')}</small></div>` : ''}
      <div class="meta">${esc(ev.route_name)} · ${fmtKm(ev.distance_m)}${ev.laps > 1 ? ` · ${t('race.card.laps', { count: ev.laps })}` : ''}${ev.out_and_back ? ` · ${t('race.card.up_and_back')}` : ''}${ev.drafting ? '' : ` · ${t('race.card.no_drafting')}`}</div>
      <div class="meta">${fmt.dateTime(start, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}
        · <b class="countdown" data-start="${start}" data-cancelled="${st === 'cancelled' ? 1 : ''}">${st === 'cancelled' ? t('race.card.cancelled') : ''}</b>
        ${ev.phase ? ` · ${esc(phaseText(ev.phase))}` : ''}${me.signed_up ? ` · <b class="signed">${me.category ? t('race.card.youre_in_cat', { cat: esc(me.category) }) : t('race.card.youre_in')}</b>` : ''}</div>
      ${st === 'cancelled' && ev.cancel_reason ? `<div class="meta">${esc(ev.cancel_reason)}</div>` : ''}
      <div class="cats">${catChips(ev)}</div>
      ${ev.description ? `<div class="desc">${esc(ev.description)}</div>` : ''}
      <div class="row ev-acts">${acts}</div>
    </div>`;
  }

  function renderEvents() {
    const el = $('#race-events'); if (!el) return;
    const i = S.info || {};
    const p = i.profile;
    const acct = i.auth === 'accounts'
      ? ` · ${t('race.server.signin')}${i.account && i.account.signed_in && i.account.url === i.accounts_url
        ? ` (<b>${esc(i.account.name)}</b>)` : ` · <span class="bad">${t('race.server.signin_needed')}</span>`}` : '';
    const org = i.me && i.me.organiser && !i.local ? ` · <b>${t('race.server.organiser')}</b>` : '';
    const wkg = p ? `${p.weight_kg ? fmt.num(p.ftp_w / p.weight_kg, 2) : '--'} W/kg` : '';
    $('#race-server').innerHTML = i.error && !i.status ? `<span class="bad">${esc(i.error)}</span>`
      : `${t('race.server.label', { server: `<b>${i.local || !i.server ? t('race.server.local') : esc(i.server)}</b>` })}${i.status && i.status !== 'ok' ? ` · ${esc(i.status)}` : ''}${i.error ? ` · <span class="bad">${esc(i.error)}</span>` : ''}
        ${p ? ` · ${p.category ? t('race.server.racing_as_cat', { name: `<b>${esc(p.name)}</b>`, wkg, cat: esc(p.category) }) : t('race.server.racing_as', { name: `<b>${esc(p.name)}</b>`, wkg })}` : ''}${acct}${org}`;
    const b = bucketEvents(S.events);
    const group = (title, list, empty) => `<section class="area"><h2>${title} <span class="count">${list.length}</span></h2>
      ${list.length ? `<div class="cards ev-cards">${list.map(eventCard).join('')}</div>` : `<p class="hint">${empty}</p>`}</section>`;
    el.innerHTML = group(t('race.list.live'), b.live, t('race.list.live_empty')) +
      group(t('race.list.upcoming'), b.upcoming, t('race.list.upcoming_empty')) +
      group(t('race.list.finished'), b.finished.slice(0, 30), t('race.list.finished_empty'));
    const live = b.live.length;
    $('#race-count').textContent = live ? String(live) : '';
    tickCountdowns();
  }

  function tickCountdowns() {
    const now = Date.now();
    $$('#race-events .countdown').forEach(el => {
      if (el.dataset.cancelled) return;
      const s = (Number(el.dataset.start) - now) / 1000;
      el.textContent = s > 0 ? t('race.card.starts_in', { when: s > 86400 ? t('race.card.days_hours', { d: Math.floor(s / 86400), h: Math.floor(s % 86400 / 3600) }) : fmtClock(s) })
        : t('race.card.started');
    });
  }
  setInterval(() => {
    if (!$('#tab-events') || $('#tab-events').classList.contains('hidden') || $('#menu').classList.contains('hidden')) return;
    tickCountdowns();
    if (++S.polls % 10 === 0) loadEvents();      // and the list itself every 10 s
  }, 1000);
  S.polls = 0;

  $('#race-events').addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-act]'); if (!b) return;
    const id = b.dataset.id, ev = S.events.find(x => x.id === id);
    try {
      if (b.dataset.act === 'signup') await signup(id);
      else if (b.dataset.act === 'withdraw') { await api('DELETE', `/api/race/events/${id}/signup`); toast(t('race.toast.withdrawn')); }
      else if (b.dataset.act === 'ride') { b.disabled = true; await join(id, 'rider'); return; }
      else if (b.dataset.act === 'watch') { b.disabled = true; await join(id, 'spectator'); return; }
      else if (b.dataset.act === 'results') { await showResults(id); return; }
      else if (b.dataset.act === 'edit') { await openForm(id); return; }
      else if (b.dataset.act === 'riders') { await entrants(id); return; }
      else if (b.dataset.act === 'cancel') {
        if (!await ask(t('race.confirm.cancel', { name: ev ? ev.name : id }))) return;
        await api('DELETE', `/api/race/events/${id}`); toast(t('race.toast.cancelled'));
      } else if (b.dataset.act === 'delete') {
        if (!await ask(t('race.confirm.delete'))) return;
        await api('DELETE', `/api/race/events/${id}`);
      }
    } catch (err) { fail(err); b.disabled = false; }
    loadEvents();
  });

  // Sign up: the category choice is limited to the ones the server allows for this rider.
  async function signup(id, invite = null) {
    const d = await api('GET', `/api/race/events/${id}`);
    const ev = d.event, allowed = (d.me && d.me.allowed_categories) || ev.categories.map(c => c.id);
    const cats = ev.categories.filter(c => allowed.includes(c.id));
    if (!cats.length) throw new Error(t('race.signup.no_category'));
    // the preferred category, else the easiest allowed one (your own: you may also race harder ones)
    let pref = (app.settings && app.settings.race_category) || '';
    if (!cats.some(c => c.id === pref)) pref = cats[cats.length - 1].id;
    const m = $('#summary');
    m.classList.remove('hidden');
    m.innerHTML = `<div class="box"><h2>${t('race.signup.title', { name: esc(ev.name) })}</h2>
      <p class="hint">${ev.enforce_categories ? t('race.signup.own_or_harder') : t('race.signup.any')}</p>
      <div class="form"><label>${t('race.signup.category')}<select id="su-cat">${cats.map(c => `<option value="${esc(c.id)}" ${c.id === pref ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></label></div>
      <div class="row"><button id="su-ok" class="primary">${t('race.card.signup')}</button><button id="su-no">${t('race.cancel')}</button></div></div>`;
    await new Promise((resolve) => {
      $('#su-no').onclick = () => { m.classList.add('hidden'); resolve(); };
      $('#su-ok').onclick = async () => {
        try {
          await api('POST', `/api/race/events/${id}/signup`, invite ? { category: $('#su-cat').value, invite } : { category: $('#su-cat').value });
          toast(t('race.toast.signed_up', { name: ev.name }));
          m.classList.add('hidden');
        } catch (e) { fail(e); }
        resolve();
      };
    });
  }

  // The organiser's list of riders in their event: take one out (they may sign up again) or
  // ban them from it (taken out, and refused from then on). The race server logs both.
  async function entrants(id) {
    const d = await api('GET', `/api/race/events/${id}`);
    const ev = d.event, myId = (S.info && S.info.me && S.info.me.id) || (S.info && S.info.profile && S.info.profile.id);
    const riders = (ev.entrants || []).filter(e => !e.is_bot);
    const m = $('#summary');
    m.classList.remove('hidden');
    const render = (list) => {
      m.innerHTML = `<div class="box"><h2>${t('race.entrants.title', { name: esc(ev.name) })}</h2>
        <p class="hint">${t('race.entrants.hint')}</p>
        ${list.length ? `<table class="iv ev-riders"><tr><th>${t('race.col.rider')}</th><th>${t('race.col.cat')}</th><th>W/kg</th><th></th></tr>
        ${list.map(e => `<tr data-rid="${esc(e.id)}"><td>${esc(e.name)}${e.id === myId ? ` <small class="hint">${t('race.you')}</small>` : ''}</td><td>${esc(e.category)}</td>
          <td>${fmt.num(Number(e.wkg) || 0, 1)}</td><td>${e.id === myId ? '' : `<button data-er="remove" data-rid="${esc(e.id)}">${t('race.entrants.remove')}</button>
          <button data-er="ban" data-rid="${esc(e.id)}" class="danger">${t('race.entrants.ban')}</button>`}</td></tr>`).join('')}</table>`
          : `<p class="hint">${t('race.entrants.none')}</p>`}
        <div class="row"><button id="er-close">${t('race.close')}</button></div></div>`;
      $('#er-close').onclick = () => m.classList.add('hidden');
      $$('#summary [data-er]').forEach(b => b.onclick = async () => {
        const rid = b.dataset.rid, who = (list.find(e => e.id === rid) || {}).name || rid, ban = b.dataset.er === 'ban';
        if (!await ask(ban ? t('race.entrants.confirm_ban', { who }) : t('race.entrants.confirm_remove', { who }))) return;
        try {
          await api('POST', `/api/race/events/${id}/ban`, { rider_id: rid, reason: ban ? 'banned by the organiser' : 'removed by the organiser', ban });
          toast(ban ? t('race.entrants.banned', { who }) : t('race.entrants.removed', { who }));
          render(list.filter(e => e.id !== rid));
          loadEvents();
        } catch (e) { fail(e); }
      });
    };
    render(riders);
  }

  // A private ride: found by its invite code, then signed up for with it.
  $('#race-invite-go').onclick = async () => {
    const code = $('#race-invite').value.trim().replace(/[\s-]/g, '').toUpperCase();
    if (!/^[A-Z0-9]{4,16}$/.test(code)) { toast(t('race.invite.bad_code')); return; }
    try {
      const d = await api('GET', `/api/race/invite/${encodeURIComponent(code)}`);
      if (!d.me || !d.me.signed_up) await signup(d.event.id, code);
      else toast(t('race.invite.already_in', { name: d.event.name }));
      $('#race-invite').value = '';
    } catch (e) { fail(e); }
    loadEvents();
  };

  // ----------------------------------------------------------- create / edit --
  const pad2 = (n) => String(n).padStart(2, '0');
  const toLocalInput = (ms) => { const d = new Date(ms); return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };

  async function openForm(editId = null) {
    if (!app.routes.length) await ctx.loadRoutes();
    let ev = null;
    if (editId) ev = (await api('GET', `/api/race/events/${editId}`)).event;
    S.editing = editId;
    const f = $('#race-create');
    f.classList.remove('hidden');
    const cats = ev ? ev.categories : DEFAULT_CATEGORIES;
    const tps = ev && ev.timing_points && ev.timing_points.length ? ev.timing_points : null;
    const start = ev ? localTime(ev.start_at) : Math.ceil((Date.now() + 15 * 60000) / 300000) * 300000;
    const diff = ev ? (Object.entries(DIFFICULTY).find(([, v]) => v === ev.bot_difficulty) || [String(ev.bot_difficulty)])[0] : 'normal';
    // an event on a road this computer doesn't have keeps it (unless the organiser picks another)
    const foreign = ev && !app.routes.some(r => r.id === ev.route_id) ? ev.route_id : null;
    S.editRoute = ev ? ev.route_id : null;
    const routeOpts = (foreign ? `<option value="${esc(foreign)}" selected>${t('race.form.foreign_route', { name: esc(ev.route_name || t('race.form.its_route')) })}</option>` : '') + app.routes.map(r => `<option value="${esc(r.id)}" ${(ev ? ev.route_id : app.routeId) === r.id ? 'selected' : ''}>${esc(r.name)} · ${fmtKm(r.distance_m)}${r.loop ? ` · ${t('race.form.loop')}` : ''}</option>`).join('');
    f.innerHTML = `<h3>${ev ? t('race.form.edit_title') : t('race.form.create_title')}</h3>
      <form id="rc-form" class="form">
        <label class="full">${t('race.form.name')}<input name="name" maxlength="80" required value="${esc(ev ? ev.name : '')}" placeholder="${esc(t('race.form.name_placeholder'))}"></label>
        <label>${t('race.form.route')}<select name="route_id">${routeOpts}</select></label>
        <label class="check"><input type="checkbox" name="out_and_back" ${ev && ev.out_and_back ? 'checked' : ''}> ${t('race.form.out_and_back')}</label>
        <label>${t('race.form.format')}<select name="format"><option value="road">${t('race.form.format_road')}</option><option value="tt" ${ev && ev.format === 'tt' ? 'selected' : ''}>${t('race.format.tt')}</option></select></label>
        <label>${t('race.form.start')}<input type="datetime-local" name="start" required value="${toLocalInput(start)}"></label>
        <label>${t('race.form.laps')}<input type="number" name="laps" min="1" max="50" value="${ev ? ev.laps : 1}"></label>
        <label>${t('race.form.difficulty')}<select name="difficulty">${['easy', 'normal', 'hard'].map(d => `<option value="${d}" ${d === diff ? 'selected' : ''}>${t(`race.form.diff_${d}`)}</option>`).join('')}${diff in DIFFICULTY ? '' : `<option value="${esc(diff)}" selected>${esc(diff)}</option>`}</select></label>
        <label class="check road-only"><input type="checkbox" name="drafting" ${!ev || ev.drafting ? 'checked' : ''}> ${t('race.form.drafting')}</label>
        <label class="tt-only">${t('race.form.tt_interval')}<input type="number" name="tt_interval_s" min="5" max="300" value="${ev ? ev.tt_interval_s : 30}"></label>
        <label class="check"><input type="checkbox" name="enforce_categories" ${!ev || ev.enforce_categories ? 'checked' : ''}> ${t('race.form.enforce')}</label>
        <label class="check" title="${esc(t('race.form.private_title'))}"><input type="checkbox" name="private" ${ev ? (ev.visibility === 'private' ? 'checked' : '') : (mayPublish() ? '' : 'checked')} ${ev || !mayPublish() ? 'disabled' : ''}> ${t('race.form.private')}</label>
        <label class="full">${t('race.form.description')}<input name="description" maxlength="500" value="${esc(ev ? ev.description : '')}"></label>
        <div class="full"><b>${t('race.form.categories')}</b>
          <table class="rc-cats"><tr><th>${t('race.form.cat_id')}</th><th>${t('race.form.name')}</th><th>${t('race.form.wkg_from')}</th><th>${t('race.form.wkg_to')}</th><th>${t('race.form.bots')}</th><th>${t('race.form.start_offset')}</th><th>${t('race.form.colour')}</th><th></th></tr>
          ${cats.map(catRow).join('')}</table>
          <button type="button" id="rc-addcat">${t('race.form.add_category')}</button></div>
        <div class="full"><b>${t('race.form.timing_points')}</b>
          <label class="check"><input type="checkbox" name="tp_auto" ${tps ? '' : 'checked'}> ${t('race.form.tp_auto')}</label>
          <table class="rc-tps ${tps ? '' : 'hidden'}"><tr><th>${t('race.form.tp_kind')}</th><th>${t('race.form.name')}</th><th>${fmt.unit('distance')}</th><th>${t('race.form.kom_category')}</th><th></th></tr>
          ${(tps || []).map(tpRow).join('')}</table>
          <button type="button" id="rc-addtp" class="${tps ? '' : 'hidden'}">${t('race.form.add_tp')}</button></div>
        <div class="full row"><button class="primary" type="submit">${ev ? t('race.form.save') : t('race.form.create')}</button><button type="button" id="rc-close">${t('race.close')}</button>
          <span class="hint">${t('race.form.bots_hint')}</span></div>
      </form>`;
    const form = $('#rc-form');
    const sync = () => {
      const r = app.routes.find(x => x.id === form.route_id.value);
      const tt = form.format.value === 'tt';
      if (form.route_id.value !== foreign) {   // (a road not here: we can't tell if it's a loop, so leave laps as they are)
        form.laps.disabled = !(r && r.loop); if (form.laps.disabled) form.laps.value = 1;
        form.out_and_back.disabled = !r || r.loop; if (form.out_and_back.disabled) form.out_and_back.checked = false;
      }
      $$('#rc-form .road-only').forEach(x => x.classList.toggle('hidden', tt));
      $$('#rc-form .tt-only').forEach(x => x.classList.toggle('hidden', !tt));
      $('#rc-form .rc-tps').classList.toggle('hidden', form.tp_auto.checked);
      $('#rc-addtp').classList.toggle('hidden', form.tp_auto.checked);
    };
    form.onchange = sync; sync();
    $('#rc-addcat').onclick = () => { const n = $$('#rc-form .rc-cats tr').length; $('#rc-form .rc-cats').insertAdjacentHTML('beforeend', catRow({ id: String.fromCharCode(64 + n), name: '', min_wkg: 0, max_wkg: null, bots: 5, start_offset_s: 0, color: '#888888' })); };
    $('#rc-addtp').onclick = () => $('#rc-form .rc-tps').insertAdjacentHTML('beforeend', tpRow({ kind: 'sprint', name: '', distance_m: 1000 }));
    form.addEventListener('click', (e) => { if (e.target.matches('.rm')) e.target.closest('tr').remove(); });
    $('#rc-close').onclick = () => { f.classList.add('hidden'); f.innerHTML = ''; };
    form.onsubmit = (e) => { e.preventDefault(); submitForm(form); };
    f.scrollIntoView({ behavior: 'smooth' });
  }
  // only a race server's organisers (or the create key's holders) add to the public calendar
  const mayPublish = () => { const i = S.info || {}; return !!(i.local || !i.server || (i.me && i.me.organiser) || (app.settings && app.settings.race_create_key)); };
  const catRow = (c) => `<tr class="cat"><td><input name="c_id" size="3" maxlength="8" value="${esc(c.id)}"></td>
    <td><input name="c_name" maxlength="40" value="${esc(c.name)}"></td>
    <td><input name="c_min" type="number" step="0.1" min="0" max="15" value="${c.min_wkg ?? 0}"></td>
    <td><input name="c_max" type="number" step="0.1" min="0" max="15" value="${c.max_wkg ?? ''}" placeholder="${esc(t('race.form.no_max'))}"></td>
    <td><input name="c_bots" type="number" min="0" max="100" value="${c.bots ?? 0}"></td>
    <td><input name="c_off" type="number" min="0" max="3600" step="30" value="${c.start_offset_s || 0}"></td>
    <td><input name="c_color" type="color" value="${safeColor(c.color)}"></td><td><button type="button" class="rm" title="${esc(t('race.remove'))}">✕</button></td></tr>`;
  const tpRow = (tp) => `<tr class="tp"><td><select name="t_kind">${['sprint', 'kom', 'split'].map(k => `<option value="${k}" ${k === tp.kind ? 'selected' : ''}>${t(`race.tp.${k}`)}</option>`).join('')}</select></td>
    <td><input name="t_name" maxlength="40" value="${esc(tp.name)}"></td>
    <td><input name="t_km" type="number" step="0.1" min="0.1" value="${unitInput('distance', tp.distance_m || 0, 1)}" data-m="${Number(tp.distance_m) || ''}"></td>
    <td><select name="t_kc">${['Cat 4', 'Cat 3', 'Cat 2', 'Cat 1', 'HC'].map(k => `<option ${k === tp.kom_category ? 'selected' : ''}>${k}</option>`).join('')}</select></td>
    <td><button type="button" class="rm" title="${esc(t('race.remove'))}">✕</button></td></tr>`;

  // a timing point's distance typed in km or miles, in km (an untouched field keeps its metres)
  const tpKm = (inp) => readUnitInput('distance', inp.value, inp.dataset.m === '' ? null : Number(inp.dataset.m), 1) / 1000;

  async function submitForm(form) {
    const val = (tr, n) => tr.querySelector(`[name=${n}]`).value;
    const r = app.routes.find(x => x.id === form.route_id.value);
    const body = createBody({
      name: form.name.value, description: form.description.value, route_id: form.route_id.value,
      route_name: r ? r.name : '', out_and_back: form.out_and_back.checked, format: form.format.value,
      start: form.start.value, laps: form.laps.value, difficulty: form.difficulty.value,
      drafting: form.drafting.checked, tt_interval_s: form.tt_interval_s.value,
      enforce_categories: form.enforce_categories.checked,
      categories: $$('#rc-form tr.cat').map(tr => ({ id: val(tr, 'c_id'), name: val(tr, 'c_name'), min_wkg: val(tr, 'c_min'),
        max_wkg: val(tr, 'c_max'), bots: val(tr, 'c_bots'), start_offset_s: val(tr, 'c_off'), color: val(tr, 'c_color') })),
      timing_points: form.tp_auto.checked ? 'auto' : $$('#rc-form tr.tp').map(tr => ({ kind: val(tr, 't_kind'), name: val(tr, 't_name'),
        km: tpKm(tr.querySelector('[name=t_km]')), kom_category: val(tr, 't_kc') })),
      created_by: app.group && app.group.name,
    });
    if (!S.editing) body.visibility = form.private.checked ? 'private' : 'public';
    else if (form.route_id.value === S.editRoute) { delete body.route_id; delete body.route_name; }   // the road didn't change
    try {
      if (S.editing) { await api('PATCH', `/api/race/events/${S.editing}`, body); toast(t('race.toast.saved')); }
      else {
        const made = await api('POST', '/api/race/events', body);
        toast(made.invite_code ? t('race.toast.private_created', { code: made.invite_code }) : t('race.toast.created', { name: body.name }), made.invite_code ? 12000 : 3000);
      }
      $('#race-create').classList.add('hidden'); $('#race-create').innerHTML = '';
      loadEvents();
    } catch (e) { fail(e); }
  }
  // where events come from: the in-process race server (empty) or a central one
  $('#race-cfg-btn').onclick = () => {
    const f = $('#race-cfg'), st = app.settings || {};
    f.classList.toggle('hidden');
    for (const k of ['race_server_url', 'race_create_key', 'race_category']) f.elements[k].value = st[k] || '';
  };
  $('#race-cfg').onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target, data = {};
    for (const k of ['race_server_url', 'race_create_key', 'race_category']) data[k] = f.elements[k].value.trim();
    try {
      const r = await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
      app.settings = await r.json();
      f.classList.add('hidden'); toast(t('race.toast.settings_saved'));
    } catch (err) { fail(err); }
    loadEvents();
  };
  $('#race-new').onclick = () => openForm().catch(fail);
  $('#race-refresh').onclick = () => loadEvents();

  // ----------------------------------------------------------- join / watch --
  async function join(id, role) {
    const j = await api('POST', `/api/race/events/${id}/${role === 'rider' ? 'join' : 'spectate'}`);
    try {
      await enterRace(j, role);
    } catch (e) {
      api('POST', '/api/race/leave').catch(() => {});
      throw e;
    }
  }

  async function enterRace(j, role, mock = null) {
    if (!mock) {
      const r = await fetch(`/api/routes/${encodeURIComponent(j.route_id)}`);
      if (!r.ok) throw new Error(t('race.join.no_route'));
      await ctx.loadRoutes();
      await ctx.selectRoute(j.route_id);
    }
    const route = app.route;
    if (!route || route.id !== j.route_id && !mock) throw new Error(t('race.join.no_route'));
    S.active = { eventId: j.event.id, role, event: j.event, mock };
    S.view = null; S.follow = undefined; S.tab = 'overall'; S.fieldKey = ''; S.pickKey = ''; S.resultsShown = false;
    ctx.enterHud(j.out_and_back ? ctx.outAndBack(route) : route, { spectator: role === 'spectator', racing: true });
    $('#race-panel').classList.remove('hidden');
    $('#race-panel').innerHTML = `<div class="hint">${t('race.join.connecting', { name: esc(j.event.name) })}</div>`;
    $('#race-spec').classList.toggle('hidden', role !== 'spectator');
  }

  async function leave() {
    const a = S.active; if (!a) return;
    S.active = null; S.view = null;
    if (a.mock) clearInterval(a.mock.timer);
    else api('POST', '/api/race/leave').catch(() => {});
    world.setRace(null);
    $('#btn-go').disabled = false;
    for (const id of ['#race-panel', '#race-wait', '#race-spec']) $(id).classList.add('hidden');
  }
  $('#race-leave').onclick = async () => { await leave(); ctx.leaveHud(); loadEvents(); };

  // ----------------------------------------------------------- follow --
  // The camera follows: a rider picked here, else me (riding), else the leader (spectating).
  // A pick shows at once; the server's view confirms it.
  function setFollow(id) {
    S.follow = id; S.followAt = performance.now();
    if (S.active && S.active.mock) S.active.mock.follow = id;
    else send({ cmd: 'race_follow', id });
    if (S.view) onView(S.view, null, true);
  }
  function followOf(v) {
    const fallback = (v.role === 'rider' ? v.me : v.riders[0] && v.riders[0].id) || null;
    if (S.follow !== undefined) {
      if (performance.now() - S.followAt < 3000) return S.follow ?? fallback;
      S.follow = undefined;        // by now the server's view has it
    }
    return v.follow || fallback;
  }

  // ----------------------------------------------------------- live view --
  // A RaceView: from the ride snapshot (riding; `state` is the snapshot) or a "race" message.
  function onView(v, state = null, redraw = false) {
    if (!S.active || !v || !Array.isArray(v.riders)) return;
    v.riders = v.riders.filter(r => r && okId(r.id));
    S.view = v;
    const follow = followOf(v);
    world.setRace(v, { follow, me: v.role === 'rider' ? v.me : null });
    renderPanel(v, follow);
    renderWait(v);
    if (v.role === 'spectator') spectatorHud(v, follow);
    const now = performance.now();
    if (redraw || now - S.profileAt > 500) { S.profileAt = now; drawRaceProfile(v, follow, state); }
    if (v.results && !S.resultsShown) {
      S.resultsShown = true;
      if (v.role === 'spectator') toast(t('race.toast.results_in'), 5000);
    }
  }

  function renderPanel(v, follow) {
    const ev = v.event || S.active.event, road = ev.format !== 'tt';
    const cats = ev.categories || [];
    if (S.tab !== 'overall' && !cats.some(c => c.id === S.tab)) S.tab = 'overall';
    const rows = leaderboardRows(v, S.tab);
    const meId = v.role === 'rider' ? v.me : null;
    const clock = v.phase === 'waiting' || v.t < 0 ? t('race.card.starts_in', { when: fmtClock(-v.t) }) : v.phase === 'finished' ? t('race.panel.finished') : fmtClock(v.t);
    const conn = v.status && v.status !== 'connected' ? `<div class="bad">${esc(v.status)}${v.error ? ': ' + esc(v.error) : ''}</div>` : '';
    const back = meId && follow && follow !== meId ? `<button class="rp-me">${t('race.panel.back_to_me')} <kbd>Esc</kbd></button>` : '';
    const res = v.results ? `<button class="rp-res">${t('race.card.results')}</button>` : '';
    // preset messages (no free text): the latest per rider, muted riders left out
    const said = {};
    for (const m of (v.messages || [])) if (okId(m.rider_id) && !muted.has(m.rider_id)) said[m.rider_id] = m;
    const msgs = Object.values(said).slice(-3).map(m => `<div class="rp-msg"><b>${esc(m.name)}</b> ${esc(m.text)}
      <button class="rp-mute" data-mute="${esc(m.rider_id)}" title="${esc(t('race.panel.mute_title', { name: m.name }))}">${t('race.panel.mute')}</button></div>`).join('');
    const canSay = meId && v.phase !== 'finished' && v.presets;
    const presets = canSay ? `<div class="rp-say">${Object.entries(v.presets).map(([k, text]) =>
      `<button data-say="${esc(k)}" ${Date.now() < S.sayAt ? 'disabled' : ''}>${esc(text)}</button>`).join('')}</div>` : '';
    const msgBox = msgs ? `<div class="rp-msgs">${msgs}</div>` : '';
    $('#race-panel').innerHTML = `<div class="rp-head"><b>${esc(ev.name)}</b><span class="rp-clock">${clock}</span></div>${conn}${msgBox}${presets}
      <div class="rp-tabs"><button data-tab="overall" class="${S.tab === 'overall' ? 'on' : ''}">${t('race.overall')}</button>${cats.map(c =>
        `<button data-tab="${esc(c.id)}" class="${S.tab === c.id ? 'on' : ''}" style="--c:${safeColor(c.color)}">${esc(c.id)}</button>`).join('')}${back}${res}</div>
      <div class="rp-list"><table><tr><th>#</th><th></th><th>${t('race.col.rider')}</th><th class="t">${t('race.col.time')}</th>${road ? `<th class="t" title="${esc(t('race.points'))}">${t('race.col.pts')}</th><th class="t" title="${esc(t('race.mountains'))}">KOM</th>` : ''}</tr>
      ${rows.map(r => `<tr data-id="${esc(r.id)}" class="${r.id === meId ? 'me' : ''}${r.id === follow ? ' fol' : ''} ${esc(r.state)}">
        <td>${S.tab === 'overall' ? r.pos || '' : r.cat_pos || ''}</td><td><i style="background:${safeColor(r.color)}"></i></td>
        <td class="n">${esc(r.name)}${r.is_bot ? '' : ` <small class="real" title="${esc(t('race.panel.real_rider'))}">●</small>`}${said[r.id] ? ` <span class="say">${esc(said[r.id].text)}</span>` : ''}</td>
        <td class="t">${gapCell(r)}</td>${road ? `<td class="t">${r.points || ''}</td><td class="t">${r.kom || ''}</td>` : ''}</tr>`).join('')}</table></div>`;
    // keep the followed rider in view in a long list
    const fol = $('#race-panel tr.fol');
    if (fol && S.scrolledTo !== follow) { S.scrolledTo = follow; fol.scrollIntoView({ block: 'nearest' }); }
  }
  // muting is ours alone: kept in this browser
  const muted = new Set((() => { try { return JSON.parse(localStorage.getItem('simbici.muted') || '[]'); } catch { return []; } })());
  S.sayAt = 0;
  $('#race-panel').addEventListener('click', (e) => {
    const say = e.target.closest('[data-say]');
    if (say) {
      if (Date.now() < S.sayAt) return;
      S.sayAt = Date.now() + 5000;               // the race server takes one message every 5 s
      send({ cmd: 'race_say', preset: say.dataset.say });
      if (S.view) renderPanel(S.view, followOf(S.view));
      setTimeout(() => { if (S.view) renderPanel(S.view, followOf(S.view)); }, 5100);
      return;
    }
    const mute = e.target.closest('[data-mute]');
    if (mute) {
      muted.add(mute.dataset.mute);
      localStorage.setItem('simbici.muted', JSON.stringify([...muted].slice(-500)));
      if (S.view) renderPanel(S.view, followOf(S.view));
      return;
    }
    const tab = e.target.closest('[data-tab]');
    if (tab) { S.tab = tab.dataset.tab; if (S.view) renderPanel(S.view, followOf(S.view)); return; }
    if (e.target.closest('.rp-me')) { setFollow(null); return; }
    if (e.target.closest('.rp-res')) { showResults(S.active.eventId, S.view && S.view.results).catch(fail); return; }
    const tr = e.target.closest('tr[data-id]');
    if (tr && S.view) setFollow(tr.dataset.id === (S.view.role === 'rider' ? S.view.me : null) ? null : tr.dataset.id);
  });

  // The waiting room: a big countdown and the field by category, until my start (or the gun).
  function renderWait(v) {
    const el = $('#race-wait');
    const show = v.countdown_s > 0 && v.phase !== 'finished';
    el.classList.toggle('hidden', !show);
    if (!show) return;
    const ev = v.event || S.active.event;
    const mine = v.riders.find(r => r.id === v.me);
    const key = v.riders.map(r => r.id).join();
    if (key !== S.fieldKey || !el.querySelector('.rw-count')) {
      S.fieldKey = key;
      const byCat = (ev.categories || []).map(c => {
        const rs = v.riders.filter(r => r.category === c.id);
        return `<div class="rw-cat"><h4 style="--c:${safeColor(c.color)}">${esc(c.name)} <span class="count">${rs.length}</span>${c.start_offset_s ? ` <small>${t('race.gap.start_offset', { offset: fmtClock(c.start_offset_s) })}</small>` : ''}</h4>
          ${rs.slice(0, 40).map(r => `<span class="${r.id === v.me ? 'me' : ''}">${esc(r.name)}${r.is_bot ? '' : ' ●'}</span>`).join('')}${rs.length > 40 ? `<span>${t('race.wait.more', { count: rs.length - 40 })}</span>` : ''}</div>`;
      }).join('');
      el.innerHTML = `<div class="rw-name">${esc(ev.name)} · ${ev.format === 'tt' ? t('race.format.tt') : t('race.format.road')} · ${fmtKm(ev.distance_m)}</div>
        <div class="rw-count"></div><div class="rw-sub"></div><div class="rw-field">${byCat}</div>`;
    }
    el.querySelector('.rw-count').textContent = fmtClock(v.countdown_s);
    el.querySelector('.rw-sub').textContent = v.role === 'spectator' ? t('race.wait.until_start')
      : [t('race.wait.until_your_start') + (mine && mine.start_offset_s ? ` ${t('race.wait.gun_offset', { offset: fmtClock(mine.start_offset_s) })}` : ''),
        mine ? t('race.wait.category', { cat: mine.category }) : '', t('race.wait.warm_up')].filter(Boolean).join(' · ');
  }

  // Spectating: no session of our own, so the HUD shows the followed rider.
  function spectatorHud(v, follow) {
    const r = v.riders.find(x => x.id === follow);
    const ev = v.event || S.active.event;
    $('#m-power').textContent = r ? r.power || 0 : '--';
    $('#m-wkg').textContent = r ? `${fmt.num(r.wkg || 0, 1)} W/kg` : '';
    $('#m-speed').textContent = fmt.value('speed', r ? r.speed_kmh || 0 : 0, 1);
    $('#m-dist').textContent = fmt.value('distance', r ? r.distance : 0, 2);
    $('#m-remain').textContent = r ? t('race.hud.to_go', { dist: fmt.distance(Math.max(0, ev.distance_m - r.distance)) }) : '';
    $('#m-time').textContent = r && r.time_s != null ? ctx.fmtTime(r.time_s) : '0:00:00';
    $('#m-avg').textContent = r ? `${stateText(r.state)}${r.draft ? ` · ${t('race.hud.draft', { pct: r.draft })}` : ''}` : '';
    $('#ride-state').textContent = r ? t('race.hud.watching_rider', { name: r.name, pos: ordinal(r.pos || 0) }) : t('race.hud.watching');
    // the rider picker
    const key = v.riders.map(x => x.id).join();
    const sel = $('#race-pick');
    if (key !== S.pickKey) {
      S.pickKey = key;
      sel.innerHTML = v.riders.filter(x => x.state !== 'dns').map(x => `<option value="${esc(x.id)}">${esc(x.category)} · ${esc(x.name)}</option>`).join('');
    }
    if (document.activeElement !== sel) sel.value = follow || '';
  }
  $('#race-pick').onchange = (e) => setFollow(e.target.value || null);

  // a new language: the calendar and the live panels draw again
  onLanguageChange(() => {
    renderEvents();
    S.fieldKey = '';
    if (S.active && S.view) onView(S.view, null, true);
  });

  // While riding: what the race changes on the normal HUD (called after updateHud).
  function afterHud(s) {
    const v = S.view; if (!S.active || S.active.role !== 'rider') return;
    const ev = (v && v.event) || S.active.event;
    $('#m-remain').textContent = t('race.hud.to_go', { dist: fmt.distance(Math.max(0, ev.distance_m - s.distance)) });
    const mine = v && v.riders.find(r => r.id === v.me);
    if (s.state === 'ready') $('#ride-state').textContent = v && v.countdown_s > 0 ? t('race.hud.start_in', { clock: fmtClock(v.countdown_s) }) : t('race.hud.starting');
    else if (mine && mine.pos) $('#ride-state').textContent = `${ordinal(mine.pos)} · ${t('race.hud.pos_in_cat', { pos: ordinal(mine.cat_pos || 0), cat: mine.category })}`;
    $('#btn-go').disabled = s.state === 'ready';
  }

  // The HUD elevation profile with a dot per rider (category colour; me larger) and the
  // timing points; the minimap gets the same dots.
  function drawRaceProfile(v, follow, state) {
    const ev = v.event || S.active.event;
    const lap = ev.route_distance_m || (app.rideRoute && app.rideRoute.distance_m) || 1;
    const mod = (d) => ((d % lap) + lap) % lap;
    const meId = v.role === 'rider' ? v.me : null;
    const subj = state ? state.distance : (v.riders.find(r => r.id === follow) || {}).distance ?? v.subject_distance ?? 0;
    const at = ctx.drawHudProfile(mod(subj)); if (!at) return;
    const g = $('#profile').getContext('2d');
    for (const tp of ev.timing_points || []) {
      const [x] = at(tp.distance_m);
      g.fillStyle = tp.kind === 'kom' ? '#d7263d' : tp.kind === 'sprint' ? '#2ecc71' : 'rgba(255,255,255,.8)';
      g.globalAlpha = 0.7; g.fillRect(x - 1, 0, 2, 200); g.globalAlpha = 1;
      const fs = Math.round(13 * (ctx.hudScale ? ctx.hudScale() : 1));   // under the climb labels
      g.font = `bold ${fs}px system-ui, sans-serif`;
      g.fillText(tp.kind === 'kom' ? 'KOM' : tp.kind === 'sprint' ? 'S' : '|', x + 3, 3 * fs + 7);
    }
    const dots = [];
    for (const r of v.riders) {
      if (r.state !== 'racing' && r.id !== meId) continue;
      dots.push({ d: mod(r.id === meId && state ? state.distance : r.distance), color: safeColor(r.color), big: r.id === meId || r.id === follow });
    }
    if (meId && state && !v.riders.some(r => r.id === meId)) dots.push({ d: mod(state.distance), color: '#ffffff', big: true });
    dots.sort((a, b) => a.big - b.big);
    for (const dt of dots) {
      const [x, y] = at(dt.d);
      g.fillStyle = dt.color; g.strokeStyle = dt.big ? '#fff' : 'rgba(0,0,0,.6)'; g.lineWidth = dt.big ? 2 : 1;
      g.beginPath(); g.arc(x, y, dt.big ? 6 : 3.5, 0, 7); g.fill(); g.stroke();
    }
    ctx.drawMinimap({ distance: mod(subj) }, dots);
  }

  // ----------------------------------------------------------- results --
  async function showResults(id, res = null) {
    if (!res) res = await api('GET', `/api/race/events/${id}/results`);
    S.resTab = 'overall';
    const m = $('#summary');
    m.classList.remove('hidden');
    const names = Object.fromEntries((res.overall || []).map(r => [r.id, r.name]));
    const cats = res.categories || [];
    const road = res.format !== 'tt';
    const tabs = [['overall', t('race.overall')], ...cats.map(c => [`cat:${c.id}`, c.name]),
      ...(road ? [['points', t('race.points')], ['kom', t('race.mountains')]] : []), ...((res.timing_points || []).length ? [['tp', t('race.form.timing_points')]] : [])];
    const colour = (cid) => safeColor((cats.find(c => c.id === cid) || {}).color);
    const myId = (S.info && S.info.me && S.info.me.id) || (S.info && S.info.profile && S.info.profile.id);
    const review = res.review || {};
    const table = (rows, catPos) => `<table class="iv res"><tr><th>#</th><th>${t('race.col.rider')}</th><th>${t('race.col.cat')}</th><th>${t('race.col.time')}</th><th>${t('race.col.gap')}</th><th>${t('race.col.avg_w')}</th><th>W/kg</th>${road ? `<th>${t('race.col.pts')}</th><th>KOM</th>` : ''}</tr>
      ${rows.map(r => `<tr class="${r.id === myId ? 'me' : ''}${r.under_review ? ' review' : ''}"><td>${r.disqualified ? 'DQ' : r.state === 'finished' ? int(catPos ? r.cat_pos : r.pos) : esc(String(r.state).toUpperCase())}</td>
      <td>${esc(r.name)}${r.is_bot ? ` <small class="hint">${t('race.results.bot')}</small>` : ''}${r.under_review ? ` <small class="review" title="${esc(reviewText(review[r.id]))}">${t('race.results.under_review')}</small>` : ''}</td><td><i class="dot" style="background:${colour(r.category)}"></i>${esc(r.category)}</td>
      <td>${r.state === 'finished' ? fmtClock(r.time_s) : fmtKm(r.distance_m)}</td><td>${r.gap_s ? fmtGap(r.gap_s) : ''}</td>
      <td>${r.avg_power != null ? int(r.avg_power) : ''}</td><td>${r.avg_wkg != null ? fmt.num(Number(r.avg_wkg) || 0, 1) : ''}</td>${road ? `<td>${int(r.points) || ''}</td><td>${int(r.kom) || ''}</td>` : ''}</tr>`).join('')}</table>`;
    const ranking = (key) => cats.map(c => {
      const rows = (res[key] || {})[c.id] || [];
      return rows.length ? `<h3><i class="dot" style="background:${colour(c.id)}"></i>${esc(c.name)}</h3><table class="iv"><tr><th>#</th><th>${t('race.col.rider')}</th><th>${key === 'kom' ? 'KOM' : t('race.points')}</th></tr>
        ${rows.map(r => `<tr><td>${int(r.pos)}</td><td>${esc(r.name)}</td><td>${int(r[key])}</td></tr>`).join('')}</table>` : '';
    }).join('') || `<p class="hint">${t('race.results.nobody_scored')}</p>`;
    const tpHtml = () => (res.timing_points || []).map(tp => `<h3>${esc(tp.name)} <small class="hint">${esc(tpKind(tp.kind))} · ${t('race.results.lap', { n: int(tp.lap) })} · ${fmtKm(tp.distance_m)}</small></h3>
      <table class="iv"><tr><th>#</th><th>${t('race.col.rider')}</th><th>${t('race.col.cat')}</th><th>${t('race.col.time')}</th>${tp.kind !== 'split' ? `<th>${t('race.points')}</th>` : ''}</tr>
      ${(tp.crossings || []).slice(0, 30).map((c, i) => `<tr><td>${i + 1}</td><td>${esc(names[c.id] || c.id)}</td><td><i class="dot" style="background:${colour(c.category)}"></i>${esc(c.category)}</td>
        <td>${fmtClock(c.time_s)}</td>${tp.kind !== 'split' ? `<td>${int(c.points) || ''}</td>` : ''}</tr>`).join('')}</table>`).join('');
    const body = (tab) => tab === 'overall' ? table(res.overall || [], false)
      : tab.startsWith('cat:') ? table((res.by_category || {})[tab.slice(4)] || [], true)
      : tab === 'points' ? ranking('points') : tab === 'kom' ? ranking('kom') : tpHtml();
    const render = () => {
      m.innerHTML = `<div class="box wide"><h2>${esc(res.name)}</h2>
        <div class="hint">${res.format === 'tt' ? t('race.format.tt') : t('race.format.road')} · ${esc(res.route_name)} · ${fmtKm(res.distance_m)}${int(res.laps) > 1 ? ` · ${t('race.card.laps', { count: int(res.laps) })}` : ''}
          · ${fmt.dateTime(localTime(res.start_at))}${res.provisional ? ` · <b>${t('race.results.provisional')}</b>` : ''}
          ${Object.keys(review).length ? ` · <span class="review">${t('race.results.review_note')}</span>` : ''}</div>
        <div class="chips">${tabs.map(([k, l]) => `<button class="chip ${k === S.resTab ? 'on' : ''}" data-rt="${esc(k)}">${esc(l)}</button>`).join('')}</div>
        <div class="ivwrap res-wrap">${body(S.resTab)}</div>
        <div class="row"><button id="res-close">${t('race.close')}</button></div></div>`;
      $$('#summary [data-rt]').forEach(b => b.onclick = () => { S.resTab = b.dataset.rt; render(); });
      $('#res-close').onclick = () => m.classList.add('hidden');
    };
    render();
  }

  // The ride summary's race block (activity summary "race").
  function summaryBlock(s) {
    const r = s && s.race; if (!r) return '';
    return `<div class="race-sum"><b>${int(r.pos) ? ordinal(r.pos) : '--'}</b>${int(r.of) ? ` ${t('race.summary.of', { n: int(r.of) })}` : ''}${int(r.cat_pos) ? ` · ${t('race.hud.pos_in_cat', { pos: ordinal(r.cat_pos), cat: esc(r.category) })}` : ''}
      · ${esc(r.event_name)} · ${fmtClock(r.time_s)}${int(r.points) ? ` · ${t('race.summary.pts', { count: int(r.points) })}` : ''}${int(r.kom) ? ` · ${int(r.kom)} KOM` : ''}
      <button type="button" data-race-results="${esc(r.event_id)}">${t('race.card.results')}</button></div>`;
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest('[data-race-results]'); if (!b) return;
    showResults(b.dataset.raceResults).catch(() => toast(t('race.toast.results_not_in')));
  });

  // ----------------------------------------------------------- keys --
  window.addEventListener('keydown', (e) => {
    if (!S.active || !S.view || ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
    if (document.querySelector('.modal:not(.hidden)')) return;   // keys belong to the dialog (Esc closes it)
    const v = S.view;
    if (e.key === 'Escape') setFollow(null);
    else if (v.role === 'spectator' && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
      // next / previous rider on the road
      const list = v.riders.filter(r => r.state === 'racing' || r.state === 'finished');
      const i = list.findIndex(r => r.id === followOf(v));
      const n = list[Math.max(0, Math.min(list.length - 1, i + (e.key === 'ArrowRight' ? 1 : -1)))];
      if (n) setFollow(n.id);
    } else if (v.role === 'spectator' && e.key.toLowerCase() === 'c') world.cycleCamera();
  });

  // ----------------------------------------------------------- mock --
  // window.simbici.mockRace({n: 100, format: 'road' | 'tt', speedup: 1}) watches a fake race on
  // the selected route; mockRace(false) stops it.
  async function mockRace(opts = {}) {
    if (opts === false) { await leave(); ctx.leaveHud(); return; }
    if (S.active) await leave();
    const route = app.route;
    if (!route) { toast(t('race.toast.pick_route')); return; }
    const laps = route.loop ? 2 : 1, n = opts.n || 100, format = opts.format || 'road', speedup = opts.speedup || 1;
    const base = { lapM: route.distance_m, laps, n, format, role: 'spectator' };
    let at = opts.t ?? -20;
    const ev = mockView({ ...base, t: at }).event;
    await enterRace({ event: ev, route_id: route.id, out_and_back: false }, 'spectator', { timer: 0 });
    const tick = () => {
      at += 0.5 * speedup;
      onView(mockView({ ...base, t: at, follow: S.active.mock.follow || null }));
    };
    if (!S.active) return;
    S.active.mock.timer = setInterval(tick, 500);
    tick();
  }

  return {
    loadEvents, onView, afterHud, summaryBlock, leave, mockRace, showResults,
    get active() { return S.active; },
    get view() { return S.view; },           // the last RaceView shown (scripts/smoke_browser.py)
    async resume() {   // the page was reloaded during a race: back into it
      try {
        const i = await api('GET', '/api/race');
        if (i.joined && i.joined.event_id) {
          const role = i.joined.role === 'spectator' ? 'spectator' : 'rider';
          const d = await api('GET', `/api/race/events/${i.joined.event_id}`);
          // the local route we ride it on: our own, or a race copy (docs/racing.md, "Same road for everyone")
          await enterRace({ event: d.event, route_id: i.joined.route_id || d.event.route_id, out_and_back: d.event.out_and_back }, role);
        }
      } catch { /* no race server, nothing joined */ }
    },
  };
}
