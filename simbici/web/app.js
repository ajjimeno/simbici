import './storage-rename.js';     // first: old settings keys copied before anything reads them
import { pageRider, reload as reloadPage } from './page-rider.js';   // before anything uses fetch
import { World, groupKit, setImageryKind } from './world.js';
import { StreetView } from './street.js';
import { startTour, seen as tourSeen } from './tour.js';   // the first-ride tour
import { RideSound } from './sound.js';
import { initRace } from './race.js';
import { ask, askOptions, dismissAsk } from './ask.js';
import { initHandlebar } from './handlebar.js';
import { initRiders } from './riders.js';
import { initPacers } from './pacer.js';
import { initTrack } from './track.js';
import { initTraining } from './training.js';
import { mountLookEditor, kitLook, normalizeLook } from './look.js';
import { mountRiderPreview } from './rider.js';
import { initBuilder } from './builder.js';
import { initWorkoutEditor } from './workout-editor.js';
import { initCompanionSettings } from './companion-settings.js';
import { initBackupSettings } from './backup-settings.js';
import { initMotivation } from './motivation.js';
import { t, has, fmt, errorText, LANGUAGES, languagePref, setLanguage, onLanguageChange, setUnits, unitsPreference, toUnit, unitInput, readUnitInput } from './i18n.js';
import { initRideAssist } from './ride-assist.js';
import { initRideDevices } from './ride-devices.js';
import { ScreenWakeLock } from './wake-lock.js';
import { ClimbMilestones, categorised, marks, badge, planGap } from './climb-milestones.js';
import { signPlan, baseName } from './climb-signs.js';
import { partOf, partStops, fitPart } from './ride-part.js';
import { FuelReminders } from './fuel.js';
import { drawLocalMap } from './minimap.js';
import { ZONE_COLORS, zoneOf, zoneColor, configureZones, powerZone, powerZoneColor, powerZoneCount, zoneColorAt, targetZone, zonesBlock, zoneStrip, zonesEditorHtml, bindZonesEditor, readZonesEditor } from './zones.js';

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const fmtTime = (s) => { s = Math.max(0, Math.round(s)); return `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`; };
const fmtDur = (s) => s >= 3600 ? fmtTime(s) : fmtMin(s);
const fmtMin = (s) => { s = Math.max(0, Math.round(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// touch-only devices (tablets) start on the light "tablet" preset; Silk is the Fire tablets' browser
const touchOnly = matchMedia('(pointer: coarse)').matches && !matchMedia('(pointer: fine)').matches;
const quality = localStorage.getItem('simbici.quality') || (touchOnly || /Silk\//.test(navigator.userAgent) ? 'tablet' : 'medium');
// localStorage['simbici.maxfps'] caps the frame rate (e.g. 30 on a laptop on battery)
const world = new World($('#view'), quality, Number(localStorage.getItem('simbici.maxfps')) || 0);
// the control bar wraps onto more rows on tablets: the HUD's profile sits above whatever it takes
// Riding on a wide screen, the credits run along the bottom edge (style.css): the bar is lifted
// by their height (--foot), and --controls-h counts it, so all above the bar moves up with it.
function fitControls() {
  const h = $('.controls').offsetHeight, a = $('#attrib'), root = document.documentElement.style;
  const riding = !$('#hud').classList.contains('hidden') && a.textContent;
  const r = a.getBoundingClientRect(), foot = riding && r.height && r.bottom > innerHeight - 6 ? Math.ceil(r.height) + 2 : 0;
  root.setProperty('--foot', `${foot}px`);
  if (h) root.setProperty('--controls-h', `${h + foot}px`);
}
new ResizeObserver(fitControls).observe($('.controls'));
new ResizeObserver(fitControls).observe($('#attrib'));
new MutationObserver(fitControls).observe($('#hud'), { attributes: true, attributeFilter: ['class'] });
new MutationObserver(fitControls).observe($('#attrib'), { childList: true, characterData: true, subtree: true });
addEventListener('resize', fitControls);
// ... and the top bar wraps onto two rows at the larger text sizes: the panels under it follow it
new ResizeObserver(() => {
  const bar = $('.topbar');
  fitTopbar();
  if (bar.offsetHeight) document.documentElement.style.setProperty('--topbar-h', `${bar.offsetTop + bar.offsetHeight}px`);
}).observe($('.topbar'));
addEventListener('resize', () => fitTopbar());
// When the metrics don't fit on one line they go in two even rows (4 + 3), not 6 and one alone;
// if even that is too wide they wrap freely.
function fitTopbar() {
  const bar = $('.topbar');
  bar.classList.remove('rows2');
  const ms = [...bar.children].filter(m => m.offsetParent);
  if (new Set(ms.map(m => m.offsetTop)).size < 2) return;
  bar.style.setProperty('--tb-cols', Math.ceil(ms.length / 2));
  bar.classList.add('rows2');
  if (bar.scrollWidth > bar.clientWidth + 1) bar.classList.remove('rows2');
}
// "Ride screen text size" (Rider tab): every text on the ride HUD, its canvases included, is
// multiplied by --hud-scale (style.css). The rider reads it from the bike, 1-2 m from the screen.
const HUD_TEXT_SIZES = { normal: 1, large: 1.25, xlarge: 1.5 };
const hudScale = () => HUD_TEXT_SIZES[app.settings.hud_text_size] || 1;
// Set on the page's root (the map credits outside the HUD follow the profile's height too); the
// HUD canvases read hudScale() each time they draw, so a change shows without a reload.
const applyHudTextSize = () => document.documentElement.style.setProperty('--hud-scale', String(hudScale()));
if (world.noGL) { $('#no3d').classList.remove('hidden'); console.warn('simbici: no WebGL, 3D view off:', world.noGL); }
// Your look (Rider tab) lives in settings.json. Until the settings load, and to migrate them
// there once, use the two jersey colours this browser used to keep.
const oldKit = () => [localStorage.getItem('simbici.kit1'), localStorage.getItem('simbici.kit2')];
const applyLook = (look) => world.rider.userData.setLook(look);
applyLook(kitLook(...oldKit()));
let lookEditor = null;
const street = new StreetView($('#street'));
const sound = new RideSound();
const rideAssist = initRideAssist({ sound, esc });   // dropout warnings, auto-pause, workout cues
const milestones = new ClimbMilestones();            // every 10 % of a categorised climb, and its top
const app = {
  routes: [], workouts: [], settings: {}, devices: [],
  routeId: null, workoutId: null, route: null, riding: false, last: null, ftp: 200,
};

function toast(msg, ms = 3500) {
  const el = $('#toast'); el.textContent = msg; el.classList.add('show');
  clearTimeout(toast._t); toast._t = setTimeout(() => el.classList.remove('show'), ms);
}

// ------------------------------------------------------------ websocket --
let localRiders = null;
let ws, handlebar = null;   // handlebar: the page worked from the controller's buttons (handlebar.js)
const outbox = [];   // commands sent while (re)connecting are delivered once the socket is open
function connectWs() {
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?rider=${encodeURIComponent(pageRider)}`);
  ws.onopen = () => {
    const again = connectWs.opened; connectWs.opened = true;
    connectWs.lost = false;
    // ended the ride on a socket that had already died (the server drops a page too busy to read
    // for SEND_TIMEOUT_S): the end never arrived, so it goes again (once ended, the server
    // answers a second end with an empty "finished")
    if (again && app.riding && app.endSent && sendEnd.cmd && !outbox.includes(sendEnd.cmd)) outbox.push(sendEnd.cmd);
    while (outbox.length && ws.readyState === 1) ws.send(outbox.shift());
    handlebar?.connected(again);
  };
  ws.onmessage = (e) => onMessage(JSON.parse(e.data));
  ws.onclose = (e) => {
    if (e.code === 4009) { reloadPage(); return; }     // another rider took over (server.py WS_OTHER_RIDER)
    if (app.riding && !app.changingRider && !connectWs.lost) toast(t('misc.reconnecting'), 6000);
    connectWs.lost = true;
    setTimeout(connectWs, 1500);
  };
}
function send(cmd) {
  const msg = JSON.stringify(cmd);
  if (ws && ws.readyState === 1) ws.send(msg);
  else outbox.push(msg);
}

function onMessage(m) {
  switch (m.type) {
    case 'state':
      app.last = m; app.stateAt = performance.now();
      if (app.riding) {
        world.setState(m);
        if (m.race && race.active) race.onView(m.race, m); else world.setGroup(m.group);
        pacers.onState(m);
        motivation.onState(m);
        updateHud(m);
        track.onState(m);     // a ride on the velodrome (track.js): its panel and 3D view
      }
      break;
    case 'race': if (app.spectating) race.onView(m); break;   // watching a race: no session
    case 'session':
      if (m.pacer_errors && m.pacer_errors.length) toast(m.pacer_errors.join(' · '), 6000);
      // the climbs of the road as ridden (an out and back's way down can have its own)
      if (Array.isArray(m.climbs) && app.rideRoute && !m.race && String(app.rideRoute.id).startsWith(m.route_id)) {
        app.rideRoute = { ...app.rideRoute, climbs: m.climbs, sprints: m.sprints || [] }; drawHudProfile();
        showClimbSigns(app.rideRoute);
      }
      break;
    case 'group': app.group = m; renderGroup(); break;
    case 'live': renderLive(m); if (app.riding) noSession(); break;
    case 'devices': app.devices = m.devices; app.ant = m.ant;
      if (m.names && app.settings) app.settings.device_names = m.names;   // names learnt since the settings were read
      renderDevices(); break;
    case 'scan': renderScan(m); break;
    case 'control': onControl(m); break;
    case 'nav': onNav(m); break;
    case 'finished': showSummary(m); break;
    case 'uploaded': toast(m.message, m.error ? 7000 : 3000); break;
    case 'error': toast(m.message); break;
    case 'race_said': app.raceSaid = m; if (!m.ok) toast(m.message || t('hud.message_not_sent')); break;   // (the smoke test reads raceSaid)
  }
}

// ----------------------------------------------------------------- tabs --
$$('nav button').forEach(b => b.onclick = () => {
  $$('nav button').forEach(x => x.classList.toggle('active', x === b));
  $$('.tab').forEach(tab => tab.classList.toggle('hidden', tab.id !== 'tab-' + b.dataset.tab));
  // the Ride bar (route, workout, Ride) belongs to the tabs where a ride is set up
  $('#menu > footer').classList.toggle('hidden', !RIDE_TABS.has(b.dataset.tab));
  if (b.dataset.tab === 'activities') loadActivities();
  if (b.dataset.tab === 'events') race.loadEvents();
  if (b.dataset.tab === 'progress') training.open();
  if (b.dataset.tab === 'settings') { motivation.open(); onlineUploads(); }
  if (b.dataset.tab === 'workouts') training.refreshToday();
});
const RIDE_TABS = new Set(['routes', 'workouts', 'group']);

// --------------------------------------------------------------- routes --
async function loadRoutes() {
  const res = await fetch('/api/routes');
  app.routes = await res.json();
  renderRoutes();
  // a fresh install's sample routes still coming in: show the rest when they're there
  if (res.headers.get('X-Simbici-Samples') === 'adding') setTimeout(loadRoutes, 3000);
}

function drawProfile(canvas, pts, opts = {}) {
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth || 200, H = canvas.clientHeight || 54;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d'); g.scale(dpr, dpr);
  if (!pts || pts.length < 2) return;
  const eles = pts.map(p => p[2]);
  // at least 100 m of height: a flat route (Castellón's 2-21 m) draws flat, not as hills
  const lo = Math.min(...eles), hi = Math.max(...eles), span = Math.max(100, hi - lo);
  const pad = opts.pad ?? 2, top = opts.top ?? 4;
  const x = (i) => pad + (W - 2 * pad) * i / (pts.length - 1);
  const y = (e) => H - pad - (H - top - pad) * (e - lo) / span;
  // grade-coloured fill
  const D = opts.dist, n = pts.length;
  const k = D ? Math.max(1, Math.round(50 / Math.max(1, D[n - 1] / n))) : 1;  // grade over ~100 m
  for (let i = 1; i < n; i++) {
    const a = Math.max(0, i - k), b = Math.min(n - 1, i + k);
    const gr = D && D[b] > D[a] ? (eles[b] - eles[a]) / (D[b] - D[a]) * 100 : 0;
    g.fillStyle = !opts.dist ? 'rgba(255,106,19,.55)' : gr > 8 ? '#d7263d' : gr > 5 ? '#f46036' : gr > 2 ? '#f6ae2d' : gr > -2 ? '#7bc96f' : '#4ea8de';
    g.beginPath(); g.moveTo(x(i - 1), H); g.lineTo(x(i - 1), y(eles[i - 1])); g.lineTo(x(i), y(eles[i])); g.lineTo(x(i), H); g.fill();
  }
  g.strokeStyle = 'rgba(255,255,255,.8)'; g.lineWidth = 1.2; g.beginPath();
  pts.forEach((p, i) => i ? g.lineTo(x(i), y(p[2])) : g.moveTo(x(i), y(p[2]))); g.stroke();
  return { x, y, lo, hi, W, H };
}

function renderRoutes() {
  const el = $('#route-list');
  if (!app.routes.length) { el.innerHTML = `<p class="hint">${t('routes.empty')}</p>`; return; }
  // grouped by country (from the route's start), countries A to Z, unknown ones last
  // race and group copies of other simbicis' roads (r.copy) go in their own group, last
  const COPIES = '\u0000copies', OTHER = '\u0000other';   // group keys, shown translated
  const groups = new Map();
  for (const r of app.routes) {
    const k = r.copy ? COPIES : r.country || OTHER;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(r);
  }
  const names = [...groups.keys()].sort((a, b) => (a === COPIES) - (b === COPIES) || (a === OTHER) - (b === OTHER) || a.localeCompare(b));
  const card = (r) => `
    <div class="card ${r.id === app.routeId ? 'selected' : ''}" data-id="${r.id}">
      <button class="del" title="${t('common.delete')}">✕</button>
      <h3>${esc(r.name)}${r.copy ? ` <span class="copy-tag" title="${t('routes.copy_tag_title')}">${esc(r.copy)}</span>` : ''}</h3>
      <div class="meta">${r.region ? esc(r.region) + ' · ' : ''}${fmt.distance(r.distance_m)} · ${fmt.elevation(r.ascent_m)} ↑${r.loop ? ` · ${t('routes.loop')}` : ''}</div>
      <canvas></canvas>
    </div>`;
  el.innerHTML = names.map(k => `
    <section class="area">
      <h2>${k === COPIES ? t('routes.copies') : k === OTHER ? t('routes.other_country') : esc(k)} <span class="count">${groups.get(k).length}</span>${k === COPIES
        ? ` <button id="btn-remove-copies" title="${t('routes.remove_copies_title')}">${t('routes.remove_copies')}</button>` : ''}</h2>
      <div class="cards">${groups.get(k).map(card).join('')}</div>
    </section>`).join('');
  const rm = $('#btn-remove-copies');
  if (rm) rm.onclick = async () => {
    if (!await ask(t('routes.remove_copies_confirm'))) return;
    const r = await fetch('/api/routes/remove-copies', { method: 'POST' });
    const res = await r.json().catch(() => ({}));
    if (!r.ok) return toast(errorText(res));
    const n = (res.removed || []).length;
    if ((res.removed || []).includes(app.routeId)) app.routeId = null;
    toast(t('routes.copies_removed', { count: n }));
    loadRoutes(); updateSelection();
  };
  $$('#route-list .card').forEach((c) => {
    const r = app.routes.find(x => x.id === c.dataset.id);
    drawProfile(c.querySelector('canvas'), r.preview);
    c.onclick = () => selectRoute(c.dataset.id);
    c.querySelector('.del').onclick = async (e) => {
      e.stopPropagation();
      if (!await ask(t('routes.delete_confirm', { name: r.name }))) return;
      await fetch(`/api/routes/${c.dataset.id}`, { method: 'DELETE' });
      if (app.routeId === c.dataset.id) app.routeId = null;
      loadRoutes(); updateSelection();
    };
  });
}

async function selectRoute(id) {
  app.routeId = id;
  renderRoutes(); updateSelection();
  const res = await fetch(`/api/routes/${id}`).catch(() => null);
  if (app.routeId !== id) return;   // another route was picked meanwhile
  if (!res || !res.ok) {            // deleted from another tab or device, or the server is away
    if (res && res.status === 404) { toast(t('routes.gone')); app.routeId = null; app.route = null; loadRoutes(); }
    else toast(t('routes.load_failed'));
    updateSelection();
    return;
  }
  const r = await res.json();
  if (app.routeId !== id) return;
  app.route = r;
  updateSelection();   // now with the route's climbs
  world.setRoute(r);
  showClimbSigns(r);
  loadClimbNames(id);
  world.setPreview(true);
  // buildings, guardrails, bridges, road widths: cached after the first download (which can take a while)
  loadScenery(id, 10);      // (the walls' colours: up to 5 minutes the first time)
  loadWeather(id, sceneryAsk);
}

// tries: how many more times to ask while the walls' colours from street photos are still
// coming (the server's "walls_pending", the first time a route is opened)
let sceneryAsk = 0;       // which opening of a route a retry belongs to (an older one's retries stop)
function loadScenery(id, tries, ask = ++sceneryAsk) {
  fetch(`/api/routes/${id}/scenery`).then(x => x.ok ? x.json() : null).then(sc => {
    if (sc && !sc.version && sc.ends && world.routeId === id) world.setScenery(sc);   // only the road past the ends
    // OpenStreetMap couldn't be read (its servers are busy at times): ask again while the route is open
    if (sc && !sc.version && sc.retry_s > 0)
      setTimeout(() => { if (world.routeId === id && ask === sceneryAsk) loadScenery(id, tries, ask); }, Math.min(600, sc.retry_s + 2) * 1000);
    // the route's heights changed (through its tunnels, not over the hills): load it again
    if (sc && sc.route_changed && world.routeId === id && !app.riding) { loadRoutes(); selectRoute(id); return; }
    if (sc && sc.version && world.routeId === id) {
      world.setScenery(sc);
      if (tries === 10) loadSkyline(id, ask);
      app.streetNames = { id, names: Array.isArray(sc.names) ? sc.names : [] };
      attribution.osm = true;
      if (sc.overture) attribution.overture = true;
      if (sc.mapillary) attribution.mapillary = true;
      showAttribution();
      if (sc.walls_pending && tries > 0) setTimeout(() => { if (world.routeId === id && ask === sceneryAsk) loadScenery(id, tries - 1, ask); }, 30000);
    }
  }).catch(() => {});
}

// The weather there now (weather.py): the sky, the light and the haze; asked again every 30 minutes
// while the same route is on.
function loadWeather(id, ask) {
  fetch(`/api/routes/${id}/weather`).then(x => x.ok ? x.json() : null).then(w => {
    if (world.routeId !== id || ask !== sceneryAsk) return;
    world.setWeather(w && Number.isFinite(w.cloud) ? w : null);
    if (w && Number.isFinite(w.cloud) && !attribution.weather) { attribution.weather = true; showAttribution(); }
    if (!(w && w.off)) setTimeout(() => { if (world.routeId === id && ask === sceneryAsk) loadWeather(id, ask); }, 1800000);
  }).catch(() => {});
}

// The skyline: a city's towers on the horizon (a query of its own, which can take a minute the
// first time: the scenery doesn't wait for it). Asked again while it can't be read.
function loadSkyline(id, ask) {
  fetch(`/api/routes/${id}/skyline`).then(x => x.ok ? x.json() : null).then(s => {
    if (world.routeId !== id || ask !== sceneryAsk || !s) return;
    if (Array.isArray(s.towers)) { world.setSkyline(s.towers); world.setFarBridges(s.bridges, s.cables); }
    else if (s.retry) setTimeout(() => { if (world.routeId === id && ask === sceneryAsk) loadSkyline(id, ask); }, 300000);
  }).catch(() => {});
}

// The climbs' names from the passes and peaks at their tops (summits.py): "Ebbetts Pass" for
// "Climb 3". Kept for one route (its base id: a part keeps the whole route's climb ids); the
// signs are drawn again with them.
function loadClimbNames(id, tries = 3) {
  fetch(`/api/routes/${id}/summits`).then(x => x.ok ? x.json() : null).then(s => {
    if (app.routeId !== id || !s) return;
    if (s.names) {
      app.climbNames = { route: id, names: s.names };
      if (Object.keys(s.names).length) { showClimbSigns(app.rideRoute || app.route); updateSelection(); }
    } else if (s.retry && tries > 0) setTimeout(() => loadClimbNames(id, tries - 1), 300000);
  }).catch(() => {});
}
// a climb's own name on route `rid` (default: the route selected), or null
function passName(id, rid = app.routeId) {
  const c = app.climbNames;
  return c && id != null && rid != null && c.route === String(rid).split(':')[0] ? c.names[id] || null : null;
}

// The street you're on: OpenStreetMap's name (or number) for the road under the route at d
// metres, from the scenery's [[d0, d1, name], ...]; '' where the road has none.
function streetAt(names, d) {
  let lo = 0, hi = names.length - 1;
  while (lo <= hi) {
    const m = (lo + hi) >> 1, [a, b, n] = names[m];
    if (d < a) hi = m - 1; else if (d > b) lo = m + 1; else return n;
  }
  return '';
}
function showStreet(s) {
  const el = $('#street-name'), r = app.rideRoute || app.route, sn = app.streetNames;
  let d = r && r.loop && r.distance_m > 0 ? s.distance % r.distance_m : s.distance;
  // out and back: the scenery is the road out; coming back, the same street further down
  if (r && r.out_and_back && r.turnaround_m > 0 && d > r.turnaround_m) d = 2 * r.turnaround_m - d;
  const name = sn && r && String(r.id).split(':')[0] === sn.id && !app.racing ? streetAt(sn.names, d) : '';
  if (el.textContent !== name) el.textContent = name;
  el.classList.toggle('hidden', !name);
}

// The credits under the 3D view: the map tiles' (from /api/tiles), then OpenStreetMap's and
// Overture's and Mapillary's once a route's scenery is drawn; whichever comes first, none is written over.
const attribution = { tiles: '', osm: false, overture: false, mapillary: false, weather: false };
function showAttribution() {
  $('#attrib').textContent = [attribution.tiles, attribution.osm && t('routes.osm_attribution'),
    attribution.overture && t('routes.overture_attribution'),
    attribution.mapillary && t('routes.mapillary_attribution'),
    attribution.weather && t('routes.weather_attribution')].filter(Boolean).join(' · ');
}

// Climb signs in the 3D world (climb-signs.js): every km to the top and the summit of each
// categorised climb of the road as ridden (an out and back's way back has its own climbs).
function showClimbSigns(r) {
  if (!r || world.routeId !== String(r.id).split(':')[0]) return;
  world.setClimbSigns(signPlan(r.climbs || [], r.points || [], { name: baseName(r.name), category: climbCat, names: (c) => passName(c.id, r.id) }));
  world.setSprints(r.sprints || []);       // (segments.find_sprints) a SPRINT arch at each end
}

// Out and back: the route, then the same road reversed (same as route.out_and_back on the server).
function outAndBack(r) {
  const pts = r.points, L = pts[pts.length - 1][3];
  const back = pts.slice(0, -1).reverse().map(p => [p[0], p[1], p[2], Math.round((2 * L - p[3]) * 10) / 10]);
  return { ...r, id: r.id + ':oab', points: pts.concat(back), distance_m: 2 * L, turnaround_m: L, out_and_back: true };
}
// Turned around at d (the server's route.turned_at): the road up to d, then back to the start.
function turnedAt(r, d) {
  const pts = r.points, top = r.turnaround_m || pts[pts.length - 1][3];
  const up = pts.filter(p => p[3] <= top + 1e-6);
  const keep = up.filter(p => p[3] < d), nxt = up.find(p => p[3] >= d);   // keep's last .. nxt bracket d
  const a = keep[keep.length - 1];
  if (a && d - a[3] < 0.05) { /* a point at the turn already */ }
  else if (nxt && (!a || nxt[3] - d < 0.05)) keep.push(nxt);
  else if (nxt) {
    const f = (d - a[3]) / (nxt[3] - a[3]);
    keep.push([0, 1, 2].map(i => a[i] + (nxt[i] - a[i]) * f).concat(Math.round(d * 10) / 10));
  }
  const base = { ...r, id: String(r.id).split(':')[0], points: keep, loop: false, end_at_top: false };
  return { ...outAndBack(base), turned: true };
}
// Repeat: how many times a solo ride goes over its route (the server's route.ride_plan).
// A point-to-point route: once, out and back (up, then back down to the start) once or N
// times, or until I stop; "end at the top" leaves out the last way down (hill repeats).
// A loop route: N laps or until I stop. The two choices are remembered apart; a loop rides
// one lap unless told otherwise (a workout on a loop keeps going until you stop, as the
// workout sets the length).
const repeatSel = $('#repeat'), endTopBox = $('#end-at-top');
const REPEAT_N = [2, 3, 4, 5];
const repeatPrefs = (() => {
  let p = {};
  try { p = JSON.parse(localStorage.getItem('simbici.repeat') || '{}') || {}; } catch { p = {}; }
  if (!p.p2p && localStorage.getItem('simbici.outAndBack') === '1') p.p2p = 'oab1';   // the old tickbox
  localStorage.removeItem('simbici.outAndBack');
  return p;
})();
const saveRepeatPrefs = () => localStorage.setItem('simbici.repeat', JSON.stringify(repeatPrefs));
// what the selected route would be ridden as: {value, out_and_back, repeat (0: until I stop), end_at_top}
function repeatChoice(r = app.routes.find(x => x.id === app.routeId)) {
  // From / To (ride-part.js): only part of the route, remembered per route; needs the loaded
  // route (its points and climbs). A part of a loop is ridden like a road from A to B.
  const full = r && app.route && app.route.id === r.id ? app.route : null;
  const part = full ? fitPart(full, partPrefs[r.id]) : null;
  const loop = !!(r && r.loop) && !part;
  const opts = loop ? ['lap1', ...REPEAT_N.map(n => 'lap' + n), 'lap0'] : ['once', 'oab1', ...REPEAT_N.map(n => 'oab' + n), 'oab0'];
  const saved = loop ? repeatPrefs.loop : repeatPrefs.p2p;
  const value = opts.includes(saved) ? saved : loop ? (app.workoutId ? 'lap0' : 'lap1') : 'once';
  const n = value === 'once' ? 1 : Number(value.slice(3));
  return { value, opts, loop, out_and_back: !loop && value !== 'once', repeat: n,
           end_at_top: !loop && n > 1 && !!repeatPrefs.top, part, partOf: part ? r.id : null };
}
const partPrefs = (() => { try { return JSON.parse(localStorage.getItem('simbici.part') || '{}') || {}; } catch { return {}; } })();
const partFrom = $('#part-from'), partTo = $('#part-to');
// the From / To choices: the start or a climb's foot, a climb's top or the finish
function renderPart(r, c) {
  const full = r && app.route && app.route.id === r.id ? app.route : null;
  const s = full ? partStops(full) : null;
  $('#part-box').classList.toggle('hidden', !s);
  if (!s) return;
  const here = (x) => `${fmt.distance(x.m, 1)}`;
  const label = (x) => {
    if (x.kind === 'start') return t('ride.part.start');
    if (x.kind === 'finish') return t('ride.part.finish');
    const name = passName(x.id, r.id);       // "foot of Ebbetts Pass" when the climb has a name
    const key = x.kind === 'foot' ? (name ? 'ride.part.foot_named' : 'ride.part.foot') : (name ? 'ride.part.top_named' : 'ride.part.top');
    return t(key, { n: x.climb, name, ele: fmt.elevation(x.top_ele || 0), at: here(x) });
  };
  const [a, b] = c.part || [0, full.points[full.points.length - 1][3]];
  const opts = (list, sel, ok) => list.map((x) => `<option value="${x.m}"${x.m === sel ? ' selected' : ''}${ok(x) ? '' : ' disabled'}>${esc(label(x))}</option>`).join('');
  partFrom.innerHTML = opts(s.from, a, (x) => x.m < b);
  partTo.innerHTML = opts(s.to, b, (x) => x.m > a);
}
const savePart = () => {
  const r = app.routes.find(x => x.id === app.routeId);
  if (!r) return;
  partPrefs[r.id] = [Number(partFrom.value), Number(partTo.value)];
  localStorage.setItem('simbici.part', JSON.stringify(partPrefs));
  updateSelection();
};
partFrom.onchange = savePart; partTo.onchange = savePart;
function renderRepeat(r) {
  const c = repeatChoice(r);
  const label = (v) => v === 'once' ? t('ride.repeat.once') : v === 'oab1' ? t('ride.repeat.out_and_back')
    : v.endsWith('0') && v.length === 4 ? t('ride.repeat.until_stop')
    : v.startsWith('oab') ? t('ride.repeat.out_and_back_n', { n: v.slice(3) }) : t('ride.repeat.laps', { count: Number(v.slice(3)) });
  const html = c.opts.map(v => `<option value="${v}">${esc(label(v))}</option>`).join('');
  if (repeatSel.innerHTML !== html) repeatSel.innerHTML = html;
  repeatSel.value = c.value;
  repeatSel.closest('label').classList.toggle('off', !r);
  endTopBox.checked = !!repeatPrefs.top;
  $('#end-at-top-box').classList.toggle('hidden', !r || c.loop || !(c.repeat > 1));
  return c;
}
app.repeatChoice = repeatChoice;    // pacer.js: the ghosts offered match the ride
repeatSel.onchange = () => {
  const r = app.routes.find(x => x.id === app.routeId);
  repeatPrefs[r && r.loop ? 'loop' : 'p2p'] = repeatSel.value;
  saveRepeatPrefs(); updateSelection();
};
endTopBox.onchange = () => { repeatPrefs.top = endTopBox.checked; saveRepeatPrefs(); updateSelection(); };
// The route as ridden (what the HUD's profile, map and 3D view follow): a repeated out and
// back is one out and back ridden lap after lap, like a loop.
function rideRouteFor(route, c) {
  if (c.part && c.partOf === route.id) route = partOf(route, c.part[0], c.part[1]);
  if (!c.out_and_back) return route;
  const oab = outAndBack(route);
  return c.repeat === 1 ? oab : { ...oab, loop: true, end_at_top: c.end_at_top };
}
// the whole ride's length (null: until I stop)
function rideLength(r, c) {
  const L = c.part && r.id === c.partOf ? c.part[1] - c.part[0] : r.distance_m;
  if (c.repeat === 0) return null;
  if (r.loop) return L * c.repeat;
  if (!c.out_and_back) return L;
  return 2 * L * c.repeat - (c.end_at_top ? L : 0);
}

// Time & food (estimate.py): how long the route (or the part chosen) takes at a share of FTP,
// each climb's time, energy, carbohydrate and drink; the effort and start time are remembered.
const estDlg = $('#est-dialog');
const estPrefs = (() => { try { return { pct: 0.65, start: '07:00', altitude: 'low', ...JSON.parse(localStorage.getItem('simbici.estimate') || '{}') }; } catch { return { pct: 0.65, start: '07:00', altitude: 'low' }; } })();
const hm = (s) => {
  const m = Math.round(s / 60), h = Math.floor(m / 60);
  return h ? `${h} h ${String(m % 60).padStart(2, '0')} min` : `${m} min`;
};
async function openEstimate() {
  const r = app.routes.find(x => x.id === app.routeId);
  if (!r) return;
  const c = repeatChoice(app.route && app.route.id === r.id ? app.route : r);
  const q = `pct=${estPrefs.pct}` + (c.part ? `&part_from=${c.part[0]}&part_to=${c.part[1]}` : '')
    + (estPrefs.target > 0 ? `&target_h=${estPrefs.target}` : '') + (estPrefs.altitude ? `&altitude=${estPrefs.altitude}` : '');
  let e;
  try { e = await (await fetch(`/api/routes/${encodeURIComponent(r.id)}/estimate?${q}`)).json(); } catch { toast(t('estimate.failed')); return; }
  if (!e || e.time_s == null) { toast(t('estimate.failed')); return; }
  const [sh, sm] = (estPrefs.start || '07:00').split(':').map(Number);
  const end = new Date(2000, 0, 1, sh || 0, sm || 0, 0); end.setSeconds(end.getSeconds() + e.time_s);
  const hours = e.time_s / 3600;
  const pcts = [0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85];
  const name = c.part && app.route ? partOf(app.route, c.part[0], c.part[1]).name : r.name;
  estDlg.innerHTML = `<div class="box wide"><h2>${t('estimate.heading')}</h2><div>${esc(name)}</div>
    <div class="row est-opts"><label>${t('estimate.effort')} <select id="est-pct">${pcts.map(p => `<option value="${p}"${Math.abs(p - estPrefs.pct) < 1e-6 ? ' selected' : ''}>${Math.round(p * 100)} % · ${Math.round(p * (app.settings.ftp_w || 0))} W</option>`).join('')}</select></label>
      <label>${t('estimate.start')} <input type="time" id="est-start" value="${esc(estPrefs.start)}"></label>
      <label title="${t('estimate.altitude_title')}">${t('estimate.altitude')} <select id="est-alt">${['low', 'acclimatised', ''].map(k => `<option value="${k}"${(estPrefs.altitude || '') === k ? ' selected' : ''}>${t(`estimate.alt_${k || 'off'}`)}</option>`).join('')}</select></label>
      <label title="${t('estimate.target_title')}">${t('estimate.target')} <input type="number" id="est-target" min="0" max="48" step="0.25" value="${estPrefs.target > 0 ? estPrefs.target : ''}" style="width:5em"> h</label></div>
    ${e.target ? `<p class="est-need">${e.target.power_w ? t('estimate.need', { h: fmt.dec(e.target.hours, 2), w: e.target.power_w, pct: Math.round(e.target.pct * 100) })
      + (e.target.pct > 0.75 ? ` <span class="bad">${t('estimate.need_hard')}</span>` : e.target.pct <= 0.65 ? ` <span class="good">${t('estimate.need_ok')}</span>` : '') : t('estimate.need_none', { h: fmt.dec(e.target.hours, 2) })}</p>` : ''}
    <div class="stats est-stats">
      <div><span>${t('estimate.riding_time')}</span><b>${hm(e.time_s)}</b></div>
      <div><span>${t('estimate.finish')}</span><b>${fmt.time(end)}</b></div>
      <div><span>${t('estimate.energy')}</span><b>${fmt.int(e.kj)} kJ</b><em>≈ ${fmt.int(e.kcal)} kcal</em></div>
      <div><span>${t('estimate.carbs')}</span><b>${fmt.int(e.carbs_g[0])}–${fmt.int(e.carbs_g[1])} g</b><em>${t('estimate.carbs_h')}</em></div>
      <div><span>${t('estimate.drink')}</span><b>${fmt.dec(hours * 0.5, 1)}–${fmt.dec(hours * 0.75, 1)} L</b><em>${t('estimate.drink_h')}</em></div>
    </div>
    ${e.climbs.length ? `<h3>${t('estimate.climbs')}</h3><div class="ivwrap"><table class="iv"><tr><th>#</th><th>${t('estimate.from_km')}</th><th>${t('estimate.gain')}</th><th>${t('estimate.time')}</th></tr>
      ${e.climbs.map((x, i) => `<tr><td>${esc(passName(x.id, r.id) || (x.name ? climbName(x.name) : String(i + 1)))}</td><td>${fmt.distance(x.start_m, 1)}</td><td>${fmt.elevation(x.gain_m || 0)}</td><td>${hm(x.time_s)}</td></tr>`).join('')}</table></div>` : ''}
    ${e.altitude_loss > 0.005 ? `<p class="hint">${t('estimate.alt_loss', { pct: Math.round(e.altitude_loss * 100), top: fmt.elevation(e.top_m) })}</p>` : ''}
    <p class="hint">${t('estimate.hint')}</p>
    <div class="row"><button id="est-close">${t('common.close')}</button></div></div>`;
  estDlg.classList.remove('hidden');
  $('#est-close').onclick = () => { estDlg.classList.add('hidden'); estDlg.innerHTML = ''; };
  const save = () => { estPrefs.pct = Number($('#est-pct').value); estPrefs.start = $('#est-start').value || '07:00';
    estPrefs.target = Math.max(0, Number($('#est-target').value) || 0); estPrefs.altitude = $('#est-alt').value; localStorage.setItem('simbici.estimate', JSON.stringify(estPrefs)); openEstimate(); };
  $('#est-pct').onchange = save; $('#est-start').onchange = save; $('#est-target').onchange = save; $('#est-alt').onchange = save;
}
$('#btn-estimate').onclick = openEstimate;

// Fly over the selected route (world.flyOver): the menu steps aside, a strip at the bottom
// says where the flight is (km, height, gradient); Stop, Esc or the finish bring the menu back.
function routeAt(r, d) {
  const p = r.points; let lo = 0, hi = p.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (p[m][3] <= d) lo = m; else hi = m; }
  const a = p[Math.max(0, lo - 3)], b = p[Math.min(p.length - 1, hi + 3)];
  return { ele: p[lo][2], grade: b[3] > a[3] ? (b[2] - a[2]) / (b[3] - a[3]) * 100 : 0 };
}
function startFly() {
  const r = app.route; if (!r || !r.points || app.riding || app.flying || !world.geo) return;
  app.flying = true;
  document.body.classList.add('flying');
  $('#fly-box').classList.remove('hidden');
  $('#fly-name').textContent = r.name;
  const total = r.points[r.points.length - 1][3];
  world.flyOver(true, stopFly);
  app.flyTimer = setInterval(() => {
    const d = world.dist, at = routeAt(r, d);
    $('#fly-at').textContent = t('fly.at', { dist: fmt.distanceAuto(d), total: fmt.distanceAuto(total),
      ele: fmt.elevation(at.ele), grade: fmt.num(at.grade, 1) });
  }, 200);
}
function stopFly() {
  if (!app.flying) return;
  app.flying = false;
  clearInterval(app.flyTimer);
  world.flyOver(false);
  document.body.classList.remove('flying');
  $('#fly-box').classList.add('hidden');
}
$('#btn-fly').onclick = startFly;
$('#fly-stop').onclick = stopFly;
window.addEventListener('keydown', (e) => {
  if (!app.flying) return;
  if (e.key === 'Escape') { e.preventDefault(); stopFly(); }
  else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); toast(t('fly.speed', { x: fmt.dec(world.flySpeed(e.key === 'ArrowUp' ? 1 : -1), 1) }), 1200); }
});

// Ghost: race an earlier ride on the same route (and direction). The choice "best" or "none"
// is remembered; a specific ride is picked for this ride only.
const ghostSel = $('#ghost'), ghostPace = $('#ghost-pace');
ghostSel.onchange = () => { localStorage.setItem('simbici.ghost', ghostSel.value ? 'best' : 'none'); ghostPace.classList.toggle('hidden', !ghostSel.value); };
// a handicap: the ghost rides at this share of its speed (remembered)
function renderGhostPace() {
  ghostPace.innerHTML = [100, 95, 90, 85, 80, 75, 70, 65, 60, 50].map(p =>
    `<option value="${p}">${p === 100 ? t('ride.ghost.pace_full') : t('ride.ghost.pace', { pct: p })}</option>`).join('');
  ghostPace.value = localStorage.getItem('simbici.ghost_pace') || '100';
  if (!ghostPace.value) ghostPace.value = '100';
}
ghostPace.onchange = () => localStorage.setItem('simbici.ghost_pace', ghostPace.value);
// the label of a ghost choice (also the pacers dialog's): your rides, or the imported one
app.ghostLabel = (c, best = false) => c.imported
  ? t(c.stops ? 'ride.ghost.imported_stops' : 'ride.ghost.imported', { name: esc(c.name || t('ride.ghost.imported_name')), time: esc(c.label) })
  : (best && c.finished ? t('ride.ghost.best', { label: esc(c.label) }) : esc(c.label)) + (c.finished ? '' : ` (${fmt.distance(c.distance_m)})`);
let ghostReq = 0;
const ghostQuery = app.ghostQuery = (routeId, c) => `route_id=${encodeURIComponent(routeId)}&out_and_back=${c.out_and_back ? 1 : 0}&repeat=${c.repeat}&end_at_top=${c.end_at_top ? 1 : 0}`
  + (c.part && c.partOf === routeId ? `&part_from=${c.part[0]}&part_to=${c.part[1]}` : '');
async function refreshGhosts(routeId, c) {
  const n = ++ghostReq;
  let list = [];
  if (routeId) {
    try { list = await (await fetch(`/api/ghosts?${ghostQuery(routeId, c)}`)).json(); }
    catch { list = []; }
  }
  if (n !== ghostReq) return;   // a newer selection won
  const want = localStorage.getItem('simbici.ghost') !== 'none';
  // your rides (fastest first), then the ride recorded in the imported file, if any
  ghostSel.innerHTML = `<option value="">${t('ride.ghost.none')}</option>` + list.map((c, i) =>
    `<option value="${esc(c.id)}">${app.ghostLabel(c, i === 0)}</option>`).join('');
  ghostSel.value = want && list.length ? list[0].id : '';
  $('.ghost-pick').classList.toggle('hidden', !list.length);
  renderGhostPace();
  ghostPace.classList.toggle('hidden', !ghostSel.value);
}

function updateSelection() {
  const r = app.routes.find(x => x.id === app.routeId), w = app.workouts.find(x => x.id === app.workoutId);
  const c = renderRepeat(r);
  renderPart(r, c);
  const ridden = c.part && app.route ? partOf(app.route, c.part[0], c.part[1]) : app.route;
  const climbs = app.route && r && app.route.id === r.id ? ridden.climbs || [] : [];
  const climbText = climbs.length === 1 ? ' · ' + t('ride.selection.one_climb', { category: esc(climbCat(climbs[0].category)), dist: fmt.distance(climbs[0].length_m), grade: fmt.dec(climbs[0].avg_grade, 1) })
    : climbs.length ? ' · ' + t('ride.selection.climbs', { count: climbs.length }) : '';
  $('#selection').innerHTML = r
    ? `<b>${esc(c.part ? ridden.name : r.name)}</b> · ${repeatText(r, c)}${climbText} · ${w ? t('ride.selection.workout', { name: esc(w.name) }) : t('ride.selection.free_ride')}`
    : w ? t('ride.selection.pick_route_for', { name: esc(w.name) }) : t('ride.selection.pick_route');
  $('#btn-ride').disabled = !r;
  $('#btn-estimate').disabled = !r;
  $('#btn-fly').disabled = !r;
  refreshGhosts(r && r.id, c);
}

// "62.4 km (up and back down 3 times)", "30 km · 3 laps", "10.2 km per lap, until you stop"
function repeatText(r, c) {
  const total = rideLength(r, c);
  if (total == null) return `${fmt.distance(c.out_and_back ? 2 * r.distance_m : r.distance_m)} ${t('ride.selection.until_stop')}`;
  if (r.loop) return fmt.distance(total) + (c.repeat > 1 ? ' · ' + t('ride.repeat.laps', { count: c.repeat }) : '');
  if (!c.out_and_back) return fmt.distance(total);
  return `${fmt.distance(total)} ${c.end_at_top ? t('ride.selection.repeats_top', { count: c.repeat })
    : c.repeat === 1 ? t('ride.selection.up_and_back') : t('ride.selection.repeats', { count: c.repeat })}`;
}

// `asRoute`: from the route import button, where a .fit file is a recorded ride (a route,
// with a ghost to race); dropped anywhere, a .fit file is tried as a workout first.
async function uploadFiles(files, asRoute = false) {
  for (const f of files) {
    const fit = /\.fit$/i.test(f.name);
    let isZwo = /\.(zwo|erg|mrc)$/i.test(f.name) || (fit && !asRoute);   // workouts; anything else is a route
    const fd = new FormData(); fd.append('file', f, f.name);
    toast(isZwo ? t('routes.import.importing', { name: f.name }) : t('routes.import.importing_route', { name: f.name }), 20000);
    // one file failing (too large, not a route, server error) must not stop the others
    const post = async (url) => {
      try {
        const r = await fetch(url, { method: 'POST', body: fd });
        return [r, await r.json().catch(() => ({ error: r.status === 413 ? t('routes.import.too_large') : `${r.status} ${r.statusText}` }))];
      } catch { return [{ ok: false }, { error: t('routes.import.no_answer') }]; }
    };
    let [r, j] = await post(isZwo ? '/api/workouts' : '/api/routes');
    if (!r.ok && fit && isZwo) {           // not a workout: a recorded ride, then?
      const [r2, j2] = await post('/api/routes');
      if (r2.ok) { r = r2; j = j2; isZwo = false; }
    }
    if (!r.ok) { toast(`${f.name}: ${errorText(j, t('routes.import.failed'))}`, 6000); await new Promise(ok => setTimeout(ok, 1500)); continue; }
    if (isZwo) { toast(t('workouts.imported', { names: j.added.map(a => a.name).join(', ') })); await loadWorkouts(); }
    else { toast(t('routes.import.done', { name: j.name, dist: fmt.distance(j.distance_m), ascent: fmt.elevation(j.ascent_m) })); await loadRoutes(); selectRoute(j.id); }
  }
}
$('#route-file').onchange = (e) => { uploadFiles([...e.target.files], true); e.target.value = ''; };
// the sample routes simbici ships with (a fresh install has a few already): the others
$('#btn-samples').onclick = async () => {
  const btn = $('#btn-samples'); btn.disabled = true;
  toast(t('routes.samples.adding'), 120000);
  try {
    const r = await fetch('/api/routes/samples', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) toast(errorText(j, t('routes.import.failed')), 6000);
    else {
      toast(j.missing ? t('routes.samples.offline', { n: j.missing }) : j.added.length ? t('routes.samples.added', { n: j.added.length }) : t('routes.samples.none'), j.missing ? 8000 : 5000);
      await loadRoutes();
    }
  } catch { toast(t('routes.import.no_answer'), 6000); }
  btn.disabled = false;
};
$('#workout-file').onchange = (e) => { uploadFiles([...e.target.files]); e.target.value = ''; };
let dragDepth = 0;
window.addEventListener('dragenter', (e) => { e.preventDefault(); dragDepth++; $('#drop').classList.remove('hidden'); });
window.addEventListener('dragleave', () => { if (--dragDepth <= 0) $('#drop').classList.add('hidden'); });
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => {
  e.preventDefault(); dragDepth = 0; $('#drop').classList.add('hidden');
  if (!app.riding) uploadFiles([...e.dataTransfer.files]);
});

// ------------------------------------------------------------- workouts --
async function loadWorkouts() {
  app.workouts = await (await fetch('/api/workouts')).json();
  renderWorkouts();
}

function drawWorkout(canvas, segments, progress = null) {
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth || 200, H = canvas.clientHeight || 54;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d'); g.scale(dpr, dpr);
  const total = segments.reduce((a, s) => a + s.duration, 0);
  const maxP = Math.max(1.3, ...segments.map(s => Math.max(s.start, s.end)));
  let at = 0;
  for (const s of segments) {
    const x0 = at / total * W, x1 = (at + s.duration) / total * W;
    if (s.kind === 'free') {
      g.fillStyle = 'rgba(136,146,166,.5)'; g.fillRect(x0, H * 0.55, x1 - x0, H * 0.45);
    } else {
      const steps = s.kind === 'ramp' ? 12 : 1;
      for (let k = 0; k < steps; k++) {
        const f = s.start + (s.end - s.start) * (k + 0.5) / steps;
        const a = x0 + (x1 - x0) * k / steps, b = x0 + (x1 - x0) * (k + 1) / steps;
        g.fillStyle = zoneColor(f);
        const h = H * f / maxP;
        g.fillRect(a, H - h, b - a + 0.5, h);
      }
    }
    at += s.duration;
  }
  if (progress != null) {
    g.fillStyle = 'rgba(0,0,0,.45)'; g.fillRect(0, 0, progress / total * W, H);
    g.fillStyle = '#fff'; g.fillRect(progress / total * W - 1, 0, 2, H);
  }
}

const WORKOUT_CATEGORIES = ['Recovery', 'Endurance', 'Tempo', 'Sweet spot', 'Threshold', 'VO2 max', 'Anaerobic',
  'Sprint', 'Climbing', 'Technique', 'Test'];
// The server names workout segments and climb categories in English; show them translated.
const SEG_KEYS = { 'Warm up': 'warmup', 'Cool down': 'cooldown', Ramp: 'ramp', Recover: 'recover', 'Free ride': 'free',
  'Max effort': 'max', Steady: 'steady' };
function segLabel(label) {
  const m = /^(Interval|Surge) (\d+)\/(\d+)$/.exec(label || '');
  if (m) return t(`workouts.segment.${m[1].toLowerCase()}_n`, { i: m[2], n: m[3] });
  return SEG_KEYS[label] ? t(`workouts.segment.${SEG_KEYS[label]}`) : label;
}
function climbCat(c) {
  const m = /^Cat (\d)$/.exec(c || '');
  return m ? t('activity.climbs.cat', { n: m[1] }) : c === 'Uncategorised' ? t('activity.climbs.uncategorised')
    : c === 'Sprint' ? t('activity.climbs.sprint') : c;
}
// a known category's name in the user's language (the filter keeps the raw value)
const catLabel = (c) => {
  const slug = String(c).toLowerCase().replace(/[^a-z0-9]+/g, '_');
  return has(`workouts.category.${slug}`) ? t(`workouts.category.${slug}`) : esc(c);
};
const catRank = (w) => { const i = WORKOUT_CATEGORIES.indexOf(w.category); return i < 0 ? WORKOUT_CATEGORIES.length : i; };

function renderWorkoutFilter() {
  const present = new Set(app.workouts.map(w => w.builtin ? w.category : 'Mine'));
  const cats = ['All', ...WORKOUT_CATEGORIES.filter(c => present.has(c)), ...(present.has('Mine') ? ['Mine'] : [])];
  if (!cats.includes(app.workoutCat)) app.workoutCat = 'All';   // e.g. your last own workout was deleted
  $('#workout-filter').innerHTML = cats.map(c => `<button class="chip ${c === app.workoutCat ? 'on' : ''}" data-cat="${esc(c)}">${c === 'Mine' ? t('workouts.filter.mine') : c === 'All' ? t('workouts.filter.all') : catLabel(c)}</button>`).join('');
  $$('#workout-filter .chip').forEach(b => b.onclick = () => { app.workoutCat = b.dataset.cat; renderWorkouts(); });
}

function renderWorkouts() {
  renderWorkoutFilter();
  const el = $('#workout-list');
  const cat = app.workoutCat;
  const shown = app.workouts
    .filter(w => cat === 'All' || (cat === 'Mine' ? !w.builtin : w.builtin && w.category === cat))
    .sort((a, b) => (!!a.builtin - !!b.builtin) || catRank(a) - catRank(b) || a.duration_s - b.duration_s);
  el.innerHTML = `<div class="card ${!app.workoutId ? 'selected' : ''}" data-id=""><h3>${t('workouts.free_ride')}</h3><div class="meta">${t('workouts.free_ride_meta')}</div></div>` +
    shown.map(w => `
    <div class="card ${w.id === app.workoutId ? 'selected' : ''}" data-id="${w.id}">
      ${w.builtin ? '' : `<button class="del" title="${t('common.delete')}">✕</button>`}
      <h3>${esc(w.name)}</h3>
      <div class="meta">${Math.round(w.duration_s / 60)} min${w.tss != null ? ` · TSS ${w.tss}` : ''}${w.category ? ` · ${catLabel(w.category)}` : ''}${w.builtin ? '' : ' · ' + (w.source === 'editor' ? t('workouts.mine') : t('workouts.imported_tag'))}</div>
      <canvas></canvas>
      <div class="desc">${esc(w.description)}</div>
      <div class="wk-acts">${w.builtin ? '' : `<button data-wact="edit">${t('common.edit')}</button>`}<button data-wact="dup">${t('common.duplicate')}</button></div>
    </div>`).join('');
  $$('#workout-list .card').forEach(c => {
    const w = app.workouts.find(x => x.id === c.dataset.id);
    if (w) drawWorkout(c.querySelector('canvas'), w.segments);
    c.onclick = () => { app.workoutId = c.dataset.id || null; renderWorkouts(); updateSelection(); };
    c.querySelectorAll('[data-wact]').forEach(b => b.onclick = (e) => {
      e.stopPropagation();
      workoutEditor.open(w.id, { duplicate: b.dataset.wact === 'dup' });
    });
    const del = c.querySelector('.del');
    if (del) del.onclick = async (e) => {
      e.stopPropagation();
      if (!await ask(t('workouts.delete_confirm', { name: w.name }))) return;
      await fetch(`/api/workouts/${w.id}`, { method: 'DELETE' });
      if (app.workoutId === w.id) app.workoutId = null;
      loadWorkouts(); updateSelection();
    };
  });
}

const workoutEditor = initWorkoutEditor({ app, toast, drawWorkout, zoneColor, esc, categories: WORKOUT_CATEGORIES, loadWorkouts,
  updateSelection: () => updateSelection() });
$('#btn-new-workout').onclick = () => workoutEditor.open();

// intervals.icu: the next two weeks' planned rides (intervals_plan.py), each imported into the
// library with one click (again: replaced, the coach may have changed it)
const icuDlg = $('#icu-dialog');
async function openIntervals() {
  let j;
  try {
    const r = await fetch('/api/workouts/intervals');
    j = await r.json();
    if (!r.ok) { toast(errorText(j, t('workouts.intervals.failed')), 7000); return; }
  } catch { toast(t('workouts.intervals.failed')); return; }
  const list = j.workouts || [];
  icuDlg.innerHTML = `<div class="box wide"><h2>${t('workouts.intervals.heading')}</h2>
    ${list.length ? `<table class="iv"><tr><th>${t('workouts.intervals.col_date')}</th><th>${t('workouts.intervals.col_name')}</th><th>${t('workouts.intervals.col_time')}</th><th>${t('workouts.intervals.col_load')}</th><th></th></tr>
      ${list.map(w => `<tr><td>${esc(w.date ? fmt.date(new Date(w.date + 'T12:00:00'), { weekday: 'short', day: 'numeric', month: 'short' }) : '')}</td>
        <td>${esc(w.name)}${w.description ? `<br><small class="hint">${esc(w.description.slice(0, 140))}</small>` : ''}</td>
        <td>${w.duration_s ? fmtTime(w.duration_s) : '--'}</td><td>${w.load ?? '--'}</td>
        <td><button data-icu="${w.id}">${w.imported ? t('workouts.intervals.again') : t('workouts.intervals.import')}</button></td></tr>`).join('')}</table>`
      : `<p class="hint">${t('workouts.intervals.none')}</p>`}
    <div class="row"><button id="icu-close">${t('common.close')}</button></div></div>`;
  icuDlg.classList.remove('hidden');
  $('#icu-close').onclick = () => { icuDlg.classList.add('hidden'); icuDlg.innerHTML = ''; };
}
icuDlg.addEventListener('click', async (e) => {
  const b = e.target.closest('[data-icu]'); if (!b) return;
  b.disabled = true;
  const r = await fetch(`/api/workouts/intervals/${encodeURIComponent(b.dataset.icu)}`, { method: 'POST' }).catch(() => null);
  const j = r ? await r.json().catch(() => ({})) : {};
  b.disabled = false;
  if (!r || !r.ok) { toast(errorText(j, t('workouts.intervals.failed')), 7000); return; }
  b.textContent = t('workouts.intervals.done');
  toast(t(j.replaced ? 'workouts.intervals.replaced' : 'workouts.intervals.imported', { name: j.name }));
  await loadWorkouts();
});
$('#btn-intervals').onclick = openIntervals;

$('#btn-import-zwift').onclick = async () => {
  const j = await (await fetch('/api/workouts/import-zwift', { method: 'POST' })).json();
  if (!j.results.length) toast(t('workouts.zwift_none'), 6000);
  else toast(t('workouts.zwift_imported', { count: j.imported }));
  loadWorkouts();
};

// -------------------------------------------------------------- devices --
// [role, title, hint], read at render time so they follow the language
const ROLES = () => [['trainer', t('devices.role.trainer.title'), t('devices.role.trainer.hint')],
  ['hr', t('devices.role.hr.title'), t('devices.role.hr.hint')],
  ['power', t('devices.role.power.title'), t('devices.role.power.hint')],
  ['cadence', t('devices.role.cadence.title'), ''],
  ['controls', t('devices.role.controls.title'), t('devices.role.controls.hint')],
  ['controls2', t('devices.role.controls2.title'), '']];
const devState = (st) => (has(`devices.state.${st}`) ? t(`devices.state.${st}`) : esc(st));
// a device's name, then its address (Bluetooth MAC / macOS id, ant:<profile>:<number>) small:
// the address alone when no name is known; a simulator's address is only a label
const devLabel = (d) => d.kind === 'sim' || !d.address || d.name === d.address ? esc(d.name || d.address)
  : `${esc(d.name)} <span class="dev-addr">${esc(d.address)}</span>`;
// the ride screen's devices button and panel (D)
const rideDevices = initRideDevices({ app, send, esc, devState, devLabel,
  roleTitle: (role) => (ROLES().find(r => r[0] === role) || [role, role])[1] });

// simbici/ant/node.py INSTALL_HINT, shown in the rider's language; other stick messages are
// exception texts and stay as they are
const antText = (msg) => (/^ANT\+ needs the optional extra/.test(msg || '') ? t('devices.ant.install_hint') : msg || '');

function renderDevices() {
  const by = Object.fromEntries(app.devices.map(d => [d.role, d]));
  $('#dev-slots').innerHTML = ROLES().filter(([role]) => (role !== 'controls2' && role !== 'cadence') || by[role]).map(([role, title, hint]) => {
    const d = by[role];
    const ctrl = role.startsWith('controls');
    const extra = d && ctrl ? [d.battery != null ? t('devices.battery', { pct: d.battery }) : '', d.firmware ? `fw ${esc(d.firmware)}` : ''].filter(Boolean).join(' · ') : '';
    return `<div class="slot"><h4>${title}</h4>
      <div class="st ${d ? d.state : ''}">${d ? `${devLabel(d)} — ${devState(d.state)}${d.error ? ': ' + esc(d.error) : ''}${role === 'trainer' && d.state === 'connected' ? ' ' + (d.controllable ? t('devices.controllable') : t('devices.read_only')) : ''}${extra ? ' · ' + extra : ''}` : esc(hint)}</div>
      ${ctrl && d ? `<div class="hint last-button" data-role="${role}">${app.lastButton ? esc(app.lastButton) : t('devices.press_button')}</div>` : ''}
      ${d ? `<button data-act="disconnect" data-role="${role}">${t('devices.disconnect')}</button> <button data-act="forget" data-role="${role}">${t('devices.forget')}</button>`
    : role === 'trainer' || role === 'hr' ? `<button data-act="sim" data-role="${role}">${t('devices.use_sim')}</button>` : ''}
    </div>`;
  }).join('');
  $$('#dev-slots button').forEach(b => b.onclick = () => {
    const role = b.dataset.role;
    if (b.dataset.act === 'sim') send({ cmd: 'connect', role, address: 'sim' });
    else send({ cmd: b.dataset.act, role });
  });
  const tr = by.trainer;
  $('#dev-dot').classList.toggle('ok', !!tr && tr.state === 'connected');
  $('#sim-box').classList.toggle('hidden', !(tr && tr.kind === 'sim'));
  if (tr && tr.kind === 'sim' && tr.effort != null) {   // the simulated rider's effort level
    $('#eff-val').textContent = `${Math.round(tr.effort * 100)}%`;
    $('#eff-val').title = t('hud.sim_effort_title', { watts: Math.round((tr.ftp || 200) * 0.72 * tr.effort) });
  }
  renderDevstat();
  rideDevices.render();
  const ant = app.ant || {};   // the ANT+ USB stick (its messages are English from simbici/ant)
  $('#ant-status').textContent = ant.state === 'ready' ? t('devices.ant.in_use', { used: ant.channels_used, total: ant.channels })
    : antText(ant.message);
}
// the HUD's device line: each device's state (the live numbers are the HUD's big ones)
function renderDevstat() {
  const tr = app.devices.find(d => d.role === 'trainer');
  $('#devstat').textContent = [tr ? '' : t('devices.trainer_not_connected'), ...app.devices.map(d => `${d.role}: ${devState(d.state)}`)].filter(Boolean).join(' · ');
}

$('#btn-scan').onclick = () => {
  $('#btn-scan').disabled = true; $('#scan-hint').textContent = t('devices.scanning');
  send({ cmd: 'scan', timeout: 8 });
};

function renderScan(m) {
  $('#btn-scan').disabled = false;
  app.lastScan = m;
  $('#scan-hint').textContent = [m.error, antText(m.ant)].filter(Boolean).join(' · ')
    || (m.devices.length ? t('devices.scan_pick') : t('devices.scan_none'));
  $('#scan-list').innerHTML = m.devices.map(d => `
    <div class="card"><h3>${esc(d.name)}</h3><div class="meta">${esc(d.kinds.join(', '))} · ${d.ant ? 'ANT+' : `${d.rssi} dBm`}${d.name !== d.address ? ` · <span class="dev-addr">${esc(d.address)}</span>` : ''}</div>
      <div class="row">${(d.kinds.includes('trainer') || d.kinds.includes('zwift') || d.kinds.includes('power') ? ['trainer'] : [])
    .concat(d.kinds.includes('power') ? ['power'] : []).concat(d.kinds.includes('hr') ? ['hr'] : [])
    .concat(d.kinds.includes('cadence') ? ['cadence'] : []).concat(d.kinds.includes('controls') ? ['controls'] : [])
    .map(role => `<button data-role="${role}" data-addr="${esc(d.address)}" data-name="${esc(d.name)}">${t(`devices.use_as.${role}`)}</button>`).join('')}</div></div>`).join('');
  $$('#scan-list button').forEach(b => b.onclick = () => {
    send({ cmd: 'connect', role: b.dataset.role, address: b.dataset.addr, name: b.dataset.name });
    toast(t('devices.connecting', { name: b.dataset.name }));
  });
}

// A handlebar button was pressed. The server already applied gears, pause, ERG
// and intensity; camera and street view are ours.
function onControl(m) {
  app.lastButton = `${m.button} → ${m.action || t('devices.not_mapped')}${m.message ? ' (' + m.message + ')' : ''}`;
  $$('.last-button').forEach(el => el.textContent = app.lastButton);
  if (m.turned && app.rideRoute) {    // turned around (the handlebar's ↓ twice): back to the start
    app.rideRoute = { ...turnedAt(app.rideRoute, m.turned.turnaround_m), climbs: m.turned.climbs || [], sprints: m.turned.sprints || [] };
    world.setTurnaround(m.turned.turnaround_m, false, 2 * m.turned.turnaround_m, true);
    world.setGhost(false); $('#m-ghost-box').classList.add('hidden');   // the server drops the ghost
    drawHudProfile(); showClimbSigns(app.rideRoute);
  }
  if (!app.riding) return;
  if (m.action === 'camera') world.cycleCamera();
  else if (m.action === 'street') toggleStreet();
  else if (m.action === 'menu') handlebar.openMenu();
  else if (m.action === 'steer_left' || m.action === 'steer_right') steer(m.action === 'steer_left' ? -1 : 1);
  if (m.message && !m.action?.startsWith('gear')) toast(m.message, 1500);   // gear is on the HUD already
}

// ... or, in a menu or a dialog, a button for the page itself
function onNav(m) {
  app.lastButton = m.button;
  $$('.last-button').forEach(el => el.textContent = app.lastButton);
  handlebar.onButton(m.button, m.action);
}

function renderLive(m) {
  // Shown on the devices tab so pairing can be verified before riding.
  const tr = app.devices.find(d => d.role === 'trainer');
  if (!$('#tab-devices').classList.contains('hidden') && app.devices.length) {
    $('#scan-hint').dataset.live = `${Math.round(m.power)} W · ${Math.round(m.cadence)} rpm · ${m.hr ? Math.round(m.hr) + ' bpm' : '-- bpm'}`;
    const slots = $$('#dev-slots .slot .st.connected');
    if (slots.length && tr) slots[0].title = $('#scan-hint').dataset.live;
  }
}

// ------------------------------------------------------------- settings --
// [setting, type, step or options, [lowest, highest] accepted for numbers]; labels are
// settings.field.<setting>, select options settings.option.<setting>.<value> (the value is what is saved).
// 'weight' fields are typed in the chosen units (kg or lb) and saved in kg; the range is in kg.
const FIELDS = [
  ['rider_weight_kg', 'weight', 0.1, [20, 250]], ['bike_weight_kg', 'weight', 0.1, [1, 40]],
  ['ftp_w', 'number', 1, [30, 2000]], ['cp_w', 'number', 1, [0, 2000]], ['w_prime_kj', 'number', 0.1, [3, 50]],
  ['hud_training', 'check'], ['trainer_difficulty', 'number', 0.05, [0, 1]],
  ['max_trainer_grade', 'number', 0.5, [-40, 40]], ['min_trainer_grade', 'number', 0.5, [-40, 40]],
  ['cda_m2', 'number', 0.01, [0.05, 2]], ['crr', 'number', 0.0005, [0, 0.1]],
  ['erg_ease', 'check'],
  ['erg_low_cadence_rpm', 'number', 1, [0, 150]],
  ['erg_ramp_s', 'number', 0.5, [0, 120]],
  ['erg_step_ramp_s', 'number', 0.5, [0, 120]],
  ['physical_chainring', 'number', 1, [10, 80]],
  ['physical_cog', 'number', 1, [8, 60]],
  ['virtual_shifting', 'select', ['equivalent_grade', 'scaled']],
  ['power_source', 'select', ['auto', 'power', 'trainer']],
  ['elevation_source', 'select', ['auto', 'gpx', 'dem']],
  ['imagery_provider', 'select', ['esri', 'bing']],
  ['cesium_ion_token', 'text'],
  ['street_provider', 'select', ['off', 'mapillary', 'google']],
  ['mapillary_token', 'text'],
  ['google_maps_key', 'text'],
  ['strava_client_id', 'text'], ['strava_client_secret', 'text'],
  ['intervals_api_key', 'text'],
  ['auto_upload_strava', 'check'],
  ['auto_upload_intervals', 'check'],
  ['scenery_from_osm', 'check'],
  ['building_heights_overture', 'check'],
  ['water_from_overture', 'check'],
  ['weather_from_place', 'check'],
  ['cars', 'check'],
  ['cyclists', 'check'],
  ['people', 'check'],
  ['time_of_day', 'select', ['morning', 'noon', 'evening']],
  ['furniture_from_mapillary', 'check'],
  ['walls_from_mapillary', 'check'],
  ['accounts_url', 'url'],
  ['auto_pause', 'check'],
  ['auto_pause_s', 'number', 0.5],
  ['dropout_warn_s', 'number', 1],
  ['climb_milestones', 'select', ['off', 'visual', 'voice']],
  ['climb_milestones_every', 'select', ['10', '25']],
  ['fuel_reminders', 'select', ['off', 'visual', 'voice']],
  ['fuel_carbs_h', 'select', ['45', '60', '75', '90']],
  ['corner_braking', 'check'],
  ['live_wind', 'check'],
  ['training_enabled', 'check'],
  ['motivation_enabled', 'check'],
];

async function loadSettings() {
  app.settings = await (await fetch('/api/settings')).json();
  if (!app.settings.look || !Object.keys(app.settings.look).length) {
    app.settings = await (await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ look: kitLook(...oldKit()) }) })).json();
    localStorage.removeItem('simbici.kit1'); localStorage.removeItem('simbici.kit2');
  }
  app.look = normalizeLook(app.settings.look);
  applyLook(app.look);
  app.ftp = app.settings.ftp_w;
  configureZones(app.settings);
  street.configure(app.settings);
  configureMilestones();
  world.setCars(app.settings.cars !== false);
  world.setCyclists(app.settings.cyclists !== false);
  world.setPeople(app.settings.people !== false);
  world.setTimeOfDay(app.settings.time_of_day || 'morning');
  if ((app.settings.language || 'auto') !== languagePref()) await setLanguage(app.settings.language || 'auto');
  if ((app.settings.units || 'auto') !== unitsPreference()) setUnits(app.settings.units || 'auto');
  applyHudTextSize();
  syncWakeLock();
  $('#settings-form').innerHTML = `<label>${t('settings.language.label')}<select name="language">${['auto', ...Object.keys(LANGUAGES)]
    .map(code => `<option value="${code}" ${(app.settings.language || 'auto') === code ? 'selected' : ''}>${code === 'auto' ? t('settings.language.auto') : LANGUAGES[code]}</option>`).join('')}</select></label>` +
    `<label>${t('settings.units.label')}<select name="units">${['auto', 'metric', 'imperial']
    .map(u => `<option value="${u}" ${(app.settings.units || 'auto') === u ? 'selected' : ''}>${t(`settings.units.${u}`)}</option>`).join('')}</select></label>` +
    `<label>${t('settings.hud_text_size.label')}<select name="hud_text_size">${Object.keys(HUD_TEXT_SIZES)
    .map(k => `<option value="${k}" ${(app.settings.hud_text_size || 'normal') === k ? 'selected' : ''}>${t(`settings.hud_text_size.${k}`)}</option>`).join('')}</select></label>` +
    `<label class="check"><input name="keep_awake" type="checkbox" ${app.settings.keep_awake !== false ? 'checked' : ''}> ${t('settings.keep_awake.label')}</label>` +
    (window.isSecureContext ? '' : `<p class="hint full">${t('settings.keep_awake.insecure')}</p>`) +
    FIELDS.map(([k, type, step]) => {
      const label = t(`settings.field.${k}`, { unit: fmt.unit('weight') });
      return type === 'weight'
    ? `<label>${label}<input name="${k}" type="number" step="${step}" value="${unitInput('weight', app.settings[k], 1)}"></label>`
    : type === 'check'
    ? `<label class="check"><input name="${k}" type="checkbox" ${app.settings[k] ? 'checked' : ''}> ${label}</label>`
    : type === 'select'
    ? `<label>${label}<select name="${k}">${step.map(o => `<option value="${o}" ${String(app.settings[k]) === o ? 'selected' : ''}>${t(`settings.option.${k}.${o}`)}</option>`).join('')}</select></label>`
    : type === 'text' ? `<label>${label}<input name="${k}" type="password" autocomplete="off" value="${esc(app.settings[k])}"></label>`
    : type === 'url' ? `<label>${label}<input name="${k}" type="url" autocomplete="off" placeholder="https://accounts.example.org" value="${esc(app.settings[k] || '')}"></label>`
    : `<label>${label}<input name="${k}" type="number" step="${step}" value="${app.settings[k]}"></label>`;
    }).join('') +
    `<label>${t('settings.sync.display_name')}<input name="rider_name" maxlength="24" value="${esc(app.settings.rider_name)}"></label>
     <label>${t('settings.sync.country')}<input name="rider_country" maxlength="80" value="${esc(app.settings.rider_country)}"></label>
     <label>${t('settings.sync.region')}<input name="rider_region" maxlength="80" value="${esc(app.settings.rider_region)}"></label>
     <label>${t('settings.sync.avatar')}<select name="rider_avatar">${Object.entries({bike:'🚲', mountain:'⛰', bolt:'⚡', flag:'🏁'})
       .map(([id, icon]) => `<option value="${id}" ${app.settings.rider_avatar === id ? 'selected' : ''}>${icon}</option>`).join('')}</select></label>` +
    zonesEditorHtml(app.settings) +
    `<p class="hint full">${t('settings.hint.trainer')}</p>
    <p class="hint full">${t('settings.hint.erg')}</p>
    <p class="hint full">${t('settings.hint.imagery')}</p>
    <p class="hint full">${t('settings.hint.street')}</p>
     <div id="ra-settings" class="full"></div>
     <div id="look-editor" class="full"></div>
     <label>${t('settings.quality.label')}<select id="quality">${['tablet', 'low', 'medium', 'high'].map(q => `<option value="${q}" ${q === quality ? 'selected' : ''}>${t(`settings.quality.${q}`)}</option>`).join('')}</select></label>
     <p class="hint full">${t('settings.hint.graphics')}</p>
     <div class="full uploads"><b>Strava</b> <span id="strava-state" class="hint">…</span> <span id="strava-btns"></span></div>
     <p class="hint full">${t('settings.hint.uploads')}</p>
     <div class="full uploads"><b>${t('settings.account.title')}</b> <span id="acct-state" class="hint">…</span> <span id="acct-btns"></span></div>
     <div class="full" id="profile-sync"></div>
     <div class="full" id="online-uploads"></div>
     <p class="hint full">${t('settings.hint.account')}</p>
     <div class="full"><button class="primary" type="submit">${t('common.save')}</button></div>`;
  bindZonesEditor($('#settings-form'));
  if (lookEditor) lookEditor.dispose();
  lookEditor = mountLookEditor($('#look-editor'), app.look, (l) => { app.look = l; applyLook(l); }, touchOnly ? null : mountRiderPreview);
  rideAssist.mountSettings($('#ra-settings'));
  refreshStrava();
  refreshAccount();
  training.configure(app.settings);
  motivation.attachEditor(lookEditor); motivation.configure(app.settings);
}
$('#settings-form').onsubmit = async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target).entries());
  for (const [k, type] of FIELDS) if (type === 'check') data[k] = e.target.elements[k].checked;
  data.keep_awake = e.target.elements.keep_awake.checked;
  // weights typed in lb are saved in kg; an untouched field keeps its exact value (no drift)
  for (const [k, type] of FIELDS) if (type === 'weight') data[k] = readUnitInput('weight', data[k], app.settings[k], 1);
  for (const [k, type, , range] of FIELDS) {   // an empty or impossible number is refused here, with a reason
    if ((type !== 'number' && type !== 'weight') || !range) continue;
    const v = Number(data[k]);
    if (String(data[k]).trim() === '' || !isFinite(v) || v < range[0] || v > range[1]) {
      const lim = (x) => (type === 'weight' ? fmt.dec(toUnit('weight', x), 1) : fmt.dec(x, 4));
      toast(t('settings.range', { label: t(`settings.field.${k}`, { unit: fmt.unit('weight') }), min: lim(range[0]), max: lim(range[1]) }), 6000);
      e.target.elements[k].focus();
      return;
    }
  }
  const q = $('#quality').value;
  if (q !== quality) { localStorage.setItem('simbici.quality', q); }
  const before = [app.settings.imagery_provider, app.settings.cesium_ion_token, app.settings.google_maps_key];
  data.look = app.look;
  const z = readZonesEditor();
  $('#zones-err').textContent = z.error || '';
  if (z.error) { toast(z.error, 6000); return; }
  Object.assign(data, z);
  let r;
  try { r = await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }); }
  catch { toast(t('settings.not_saved', { why: t('routes.import.no_answer') }), 6000); return; }
  const saved = await r.json().catch(() => ({}));
  if (!r.ok) {    // the server refused something: say what, and keep the form as typed
    const why = saved.error || saved.message || `${r.status} ${r.statusText}`;
    $('#zones-err').textContent = saved.error || '';
    toast(t('settings.not_saved', { why }), 8000);
    return;
  }
  app.settings = saved;
  app.ftp = app.settings.ftp_w;
  configureZones(app.settings);
  street.configure(app.settings);
  configureMilestones();
  world.setCars(app.settings.cars !== false);
  world.setCyclists(app.settings.cyclists !== false);
  world.setPeople(app.settings.people !== false);
  world.setTimeOfDay(app.settings.time_of_day || 'morning');
  toast(t('common.saved'));
  localRiders.refresh();      // a new name or jersey on the button
  if ((app.settings.language || 'auto') !== languagePref()) await setLanguage(app.settings.language || 'auto');
  if ((app.settings.units || 'auto') !== unitsPreference()) setUnits(app.settings.units || 'auto');
  applyHudTextSize();
  syncWakeLock();
  training.configure(app.settings);
  if (app.settings.look) { app.look = normalizeLook(app.settings.look); applyLook(app.look); }   // locked choices are not taken on
  motivation.configure(app.settings);
  await refreshAccount();
  const imageryChanged = before[0] !== app.settings.imagery_provider || before[1] !== app.settings.cesium_ion_token;
  // Google's scripts are let into the page only when it is served with a key set (server.py page_csp)
  const googleChanged = !before[2] !== !app.settings.google_maps_key;
  if (q !== quality || imageryChanged || googleChanged) setTimeout(() => location.reload(), 400);
};

// ----------------------------------------------------------- activities --
async function deleteActivities(ids) {
  if (!ids.length || !await ask(t('activities.delete_confirm', { count: ids.length }))) return false;
  let failed = 0;
  for (const id of ids) {
    try { if (!(await fetch(`/api/activities/${id}`, { method: 'DELETE' })).ok) failed++; } catch { failed++; }
  }
  if (failed) toast(t('activities.delete_failed', { count: failed }));
  loadActivities();
  updateSelection();   // a deleted ride is no longer offered as a ghost
  return failed < ids.length;
}

async function loadActivities() {
  const list = await (await fetch('/api/activities')).json();
  $('#activity-list').innerHTML = list.length ? `<div class="row"><button id="act-del-sel" class="danger" disabled>${t('activities.delete_selected')}</button></div>
    <table class="acts"><tr><th><input type="checkbox" id="act-all" title="${t('activities.select_all')}"></th><th>${t('activities.col.date')}</th><th>${t('activities.col.route')}</th><th>${t('activities.col.distance')}</th><th>${t('activities.col.time')}</th><th>${t('activities.col.avg_w')}</th><th>NP</th><th>TSS</th><th>${t('activities.col.avg_hr')}</th><th>${t('activities.col.zones')}</th><th></th></tr>${list.map(a => `
    <tr data-id="${a.id}"><td class="pick"><input type="checkbox" data-id="${a.id}"></td><td>${fmt.dateTime(a.start * 1000)}</td><td>${esc(a.route_name)}${a.workout ? `<br><small class="hint">${esc(a.workout)}</small>` : ''}</td>
    <td>${fmt.distance(a.distance_m)}</td><td>${fmtTime(a.elapsed_s)}</td><td>${a.avg_power}</td><td>${a.np ?? '--'}</td><td>${a.tss ?? '--'}</td><td>${a.avg_hr || '--'}</td><td>${zoneStrip(a.zones?.power?.s)}</td>
    <td><a href="/api/activities/${a.id}.tcx">TCX</a> <button class="del-row" data-id="${a.id}" title="${t('activities.delete_ride')}">✕</button></td></tr>`).join('')}</table>
    <p class="hint">${t('activities.hint')}</p>` : `<p class="hint">${t('activities.empty')}</p>`;
  $$('#activity-list tr[data-id]').forEach(tr => tr.onclick = () => showActivity(tr.dataset.id));
  const boxes = $$('#activity-list td.pick input');
  const picked = () => boxes.filter(b => b.checked).map(b => b.dataset.id);
  const sync = () => { const n = picked().length; $('#act-del-sel').disabled = !n; $('#act-del-sel').textContent = n ? t('activities.delete_selected_n', { count: n }) : t('activities.delete_selected'); };
  boxes.forEach(b => { b.onclick = (e) => e.stopPropagation(); b.onchange = sync; });
  $$('#activity-list td.pick').forEach(td => td.onclick = (e) => e.stopPropagation());
  if ($('#act-all')) $('#act-all').onchange = (e) => { boxes.forEach(b => b.checked = e.target.checked); sync(); };
  if ($('#act-del-sel')) $('#act-del-sel').onclick = () => deleteActivities(picked());
  $$('#activity-list td a').forEach(a => a.onclick = (e) => e.stopPropagation());   // the download, not the ride
  $$('#activity-list .del-row').forEach(b => b.onclick = (e) => { e.stopPropagation(); deleteActivities([b.dataset.id]); });
}

// a workout's execution score (execution.py): 90+ excellent, 75+ good, 55+ fair
const scoreClass = (v) => (v == null ? '' : v >= 90 ? 'good' : v >= 75 ? 'good' : v >= 55 ? 'meh' : 'bad');
const scoreWord = (v) => (v >= 90 ? t('activity.execution.excellent') : v >= 75 ? t('activity.execution.good') : v >= 55 ? t('activity.execution.fair') : t('activity.execution.hard'));

function intervalTable(iv, ex) {
  if (!iv || !iv.length) return '';
  const head = ex && ex.score != null
    ? `<div class="exec"><span class="exec-score ${scoreClass(ex.score)}">${ex.score}</span><div><b>${t('activity.execution.title')} · ${scoreWord(ex.score)}</b>
      <div class="hint">${t('activity.execution.detail', { pct: ex.in_range })}</div></div></div>` : '';
  const scored = iv.some((x) => x.score != null);
  return `<h3>${t('activity.intervals.title')}</h3>${head}<div class="ivwrap"><table class="iv"><tr><th>#</th><th>${t('activity.intervals.segment')}</th><th>${t('activities.col.time')}</th><th>${t('activity.intervals.target')}</th><th>${t('activities.col.avg_w')}</th><th>%</th>${scored ? `<th title="${t('activity.execution.col_title')}">${t('activity.execution.col')}</th>` : ''}<th>${t('activity.intervals.max_w')}</th><th>${t('activities.col.avg_hr')}</th><th>${t('activity.intervals.cad')}</th></tr>
    ${iv.map(x => `<tr><td>${x.index + 1}</td><td>${esc(segLabel(x.label))}</td><td>${fmtMin(x.duration_s)}${x.duration_s < x.planned_s - 2 ? ` <small class="hint">/ ${fmtMin(x.planned_s)}</small>` : ''}</td>
    <td>${x.target_w != null ? x.target_w + ' W' : t('activity.intervals.free')}</td><td>${x.avg_power}</td>
    <td class="${x.compliance == null ? '' : Math.abs(x.compliance - 100) <= 5 ? 'good' : Math.abs(x.compliance - 100) <= 12 ? 'meh' : 'bad'}">${x.compliance != null ? x.compliance + '%' : ''}</td>
    ${scored ? `<td class="${scoreClass(x.score)}">${x.score != null ? x.score : ''}</td>` : ''}
    <td>${x.max_power}</td><td>${x.avg_hr || '--'}</td><td>${x.avg_cadence || '--'}</td></tr>`).join('')}</table></div>`;
}

// ------------------------------------------------------------- uploads --
async function refreshStrava() {
  // (a failed or cut-short request, e.g. the page reloading after a restore: keep what is shown)
  const st = await fetch('/api/strava').then(r => r.json()).catch(() => null);
  if (!st) return;
  const s = $('#strava-state'), b = $('#strava-btns'); if (!s) return;
  s.textContent = st.connected ? (st.athlete ? t('settings.strava.connected_as', { name: st.athlete }) : t('settings.strava.connected'))
    : st.configured ? t('settings.strava.not_connected') : t('settings.strava.not_configured');
  b.innerHTML = st.connected ? `<button type="button" id="strava-off">${t('devices.disconnect')}</button>`
    : st.configured ? `<a class="upload primary" href="/api/strava/connect">${t('settings.strava.connect')}</a>` : '';
  if (st.connected) $('#strava-off').onclick = async () => { await fetch('/api/strava', { method: 'DELETE' }); refreshStrava(); };
}

// the simbici accounts sign-in (the token itself never reaches the page)
async function refreshAccount() {
  // (a failed or cut-short request, e.g. the page reloading after a restore: keep what is shown)
  const st = await fetch('/api/account').then(r => r.json()).catch(() => null);
  if (!st) return;
  const s = $('#acct-state'), b = $('#acct-btns'); if (!s) return;
  s.textContent = st.signed_in ? t('settings.account.signed_in_as', { name: st.name || st.id }) : st.configured ? t('settings.account.not_signed_in') : t('settings.account.not_configured');
  b.innerHTML = st.signed_in ? `<button type="button" id="acct-off">${t('settings.account.sign_out')}</button>`
    : st.configured ? `<a class="upload primary" href="/api/account/connect">${t('settings.account.sign_in')}</a>` : '';
  if (st.signed_in) $('#acct-off').onclick = async () => { await fetch('/api/account', { method: 'DELETE' }); refreshAccount(); };
  rideAccess = st;
  onlineUploads();
  const panel = $('#profile-sync');
  panel.replaceChildren();
  if (!st.signed_in) return;
  if (!st.can_sync) { panel.textContent = t('settings.sync.grant'); return; }
  panel.innerHTML = `<button type="button" id="compare-profiles">${t('settings.sync.compare')}</button>
    <span class="hint">${st.synced_at ? t('settings.sync.last', { when: fmt.dateTime(st.synced_at * 1000) }) : ''}</span>
    <div id="sync-values" aria-live="polite"></div>`;
  $('#compare-profiles').onclick = () => syncProfile('preview');
}

async function syncProfile(action, preview, fields) {
  const panel = $('#sync-values');
  panel.textContent = '…';
  try {
    const r = await fetch('/api/account/profile', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action, preview, fields }) });
    if (!r.ok) {
      panel.textContent = t(r.status === 409 ? 'settings.sync.conflict' : r.status === 403 ? 'settings.sync.grant' : 'settings.sync.failed');
      return;
    }
    if (action !== 'preview') {
      if (action === 'pull') await loadSettings();
      else await refreshAccount();
      toast(t('common.saved'));
      return;
    }
    const result = await r.json();
    if (!result.rows.length) { panel.textContent = t('settings.sync.same'); return; }
    // Each row says which way it can go (an empty or unsupported value can't overwrite the other
    // side); the two buttons count the ticked rows they would copy and are off when that is none.
    const dirOf = (row) => row.push && row.pull ? 'both' : row.push ? 'up' : row.pull ? 'down' : 'none';
    const cell = (value, allowed) => `<td class="${allowed ? '' : 'hint'}">${esc(value || '—')}</td>`;
    panel.innerHTML = `<p class="hint">${t('settings.sync.hint')}</p>
      <table><thead><tr><th>${t('settings.sync.field')}</th><th>${t('settings.sync.local')}</th><th class="sync-dir" aria-hidden="true"></th><th>${t('settings.sync.online')}</th></tr></thead>
      <tbody>${result.rows.map(row => {
        const dir = dirOf(row);
        return `<tr><td><label class="check"><input type="checkbox" value="${esc(row.key)}"${dir === 'none' ? ' disabled' : ''}>
        ${t(`settings.sync.${row.key}`)}</label></td>${cell(row.local, row.push)}
        <td class="sync-dir" title="${esc(t(`settings.sync.dir.${dir}`))}">${{ both: '⇄', up: '→', down: '←', none: '' }[dir]}</td>${cell(row.online, row.pull)}</tr>`;
      }).join('')}</tbody></table>
      <div class="sync-actions"><button type="button" data-mode="pull" disabled></button>
      <button type="button" data-mode="push" disabled></button></div>
      <p class="hint sync-note"></p>`;
    const buttons = [...panel.querySelectorAll('.sync-actions button')];
    const picked = (mode) => Array.from(panel.querySelectorAll('input:checked'), input => input.value)
      .filter(key => result.rows.find(row => row.key === key)?.[mode]);
    const refresh = () => {
      const ticked = panel.querySelectorAll('input:checked').length;
      for (const button of buttons) {
        const n = picked(button.dataset.mode).length;
        button.textContent = t(`settings.sync.${button.dataset.mode}_n`, { count: n });
        button.disabled = n === 0;
      }
      // say which ticked rows a button would leave alone, instead of refusing the whole choice
      const skipped = (mode) => ticked - picked(mode).length;
      const notes = buttons.filter(b => !b.disabled && skipped(b.dataset.mode))
        .map(b => t(`settings.sync.skip_${b.dataset.mode}`, { count: skipped(b.dataset.mode) }));
      panel.querySelector('.sync-note').textContent = ticked ? notes.join(' ') : t('settings.sync.tick');
    };
    panel.querySelector('tbody').addEventListener('change', refresh);
    refresh();
    for (const button of buttons) button.onclick = async () => {
      const mode = button.dataset.mode, selected = picked(mode);
      if (!selected.length) return;
      if (await ask(t(mode === 'pull' ? 'settings.sync.confirm' : 'settings.sync.upload'))) {
        syncProfile(mode, result.preview, selected);
      }
    };
  } catch { panel.textContent = t('settings.sync.failed'); }
}

// A connection must explicitly allow rides. These preferences are independent of profile sync.
let rideAccess = null, uploadTimer, uploadRequest = 0, lastUploadState;
function uploadTime(label, seconds) {
  return seconds ? `<span class="hint">${t(label)} ${esc(new Date(seconds * 1000).toLocaleString())}</span>` : '';
}
async function onlineUploads(action, values = {}, poll = false) {
  const request = ++uploadRequest;
  clearTimeout(uploadTimer);
  const panel = $('#online-uploads');
  if (!panel) return;
  const access = rideAccess;
  if (!access?.can_upload_activities) {
    panel.replaceChildren();
    if (access?.signed_in) panel.textContent = t('online.grant');
    $$('[data-online-ride]').forEach(el => el.replaceChildren());
    return;
  }
  try {
    const r = await fetch('/api/account/uploads', action ? {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action, ...values})} : {cache:'no-store'});
    if (!r.ok) throw new Error();
    const state = await r.json();
    if (access !== rideAccess || request !== uploadRequest) return;
    const jobs = Object.entries(state.jobs);
    const pending = jobs.filter(([,status]) => status !== 'uploaded');
    const active = (state.progress && ['queued','sending','retry'].includes(state.progress_status))
      || pending.some(([,s]) => ['queued','sending','retry'].includes(s));
    if (active || state.progress) uploadTimer = setTimeout(() => {
      if (active || !$('#tab-settings').classList.contains('hidden')) onlineUploads(null, {}, true);
    }, active ? 4000 : 30000);
    const snapshot = JSON.stringify(state);
    if (poll && snapshot === lastUploadState && $('#check-rides')) return;
    lastUploadState = snapshot;
    panel.innerHTML = `<label class="check"><input type="checkbox" id="online-auto" ${state.auto ? 'checked' : ''}> ${t('online.auto')}</label>
      ${access.gps_allowed ? `<label class="check"><input type="checkbox" id="online-gps" ${state.gps ? 'checked' : ''}> ${t('online.gps')}</label>` : ''}
      <p class="hint">${t('online.note')}</p>
      <button type="button" id="check-rides">${t('online.check')}</button>
      ${uploadTime('online.checked', state.checked)}
      ${state.owner_mismatch ? `<p class="hint">${t('online.ownerMismatch')}</p>` : state.progress_allowed && state.motivation ? `<label class="check"><input type="checkbox" id="online-progress" ${state.progress ? 'checked' : ''}> ${t('online.progress')}</label>
        ${state.progress ? `<p class="hint" role="status">${t(`online.${state.progress_status}`)}
          ${state.progress_status === 'goalConflict' ? Object.entries(state.goal_conflict).map(([period, metrics]) =>
            Object.entries(metrics).map(([metric, pair]) =>
              `<br>${esc(period)} · ${esc(metric)} · ${esc(String(pair.here ?? '—'))} / ${esc(String(pair.online ?? '—'))}`).join('')).join('') +
              `<br><button type="button" data-goals="here">${t('online.keepHere')}</button>
               <button type="button" data-goals="online">${t('online.keepOnline')}</button>` : ''}
          ${uploadTime('online.last', state.progress_last)}
          ${uploadTime('online.next', state.progress_retry)}
          <button id="progress-now" type="button">${t('online.now')}</button></p>` : ''}`
        : `<p class="hint">${t('online.progressGrant')}</p>`}
      ${pending.map(([id,status]) => `<div>${esc(id)} · ${t(`online.${status}`)}
        ${uploadTime('online.next', state.retry_at?.[id])}
        ${status === 'retry' ? `<button type="button" data-retry="${esc(id)}">${t('online.retryNow')}</button>` : ''}
        <button type="button" data-cancel-job="${esc(id)}">${t('online.cancel')}</button></div>`).join('')}`;
    $('#check-rides').onclick = () => onlineUploads('check');
    panel.querySelectorAll('[data-retry]').forEach(btn => btn.onclick = () => onlineUploads('retry', {id:btn.dataset.retry}));
    const sync = $('#online-progress');
    if (sync) sync.onchange = async () => {
      if (sync.checked && !await ask(t('online.shareProgress'))) { sync.checked = false; return; }
      onlineUploads('progress', {enabled:sync.checked});
    };
    panel.querySelectorAll('[data-goals]').forEach(btn => btn.onclick = () =>
      onlineUploads('resolveGoals', {choice:btn.dataset.goals, conflict:state.goal_conflict}));
    const now = $('#progress-now');
    if (now) now.onclick = () => onlineUploads('progress', {enabled:true});
    panel.querySelectorAll('input:not(#online-progress)').forEach(input => input.onchange = async () => {
      const auto = $('#online-auto').checked, gps = !!$('#online-gps')?.checked;
      if (input.checked && !await ask(t(input.id === 'online-auto' ? 'online.confirmAuto' : 'online.confirmGps'))) {
        input.checked = false; return;
      }
      onlineUploads('settings', {auto, gps});
    });
    panel.querySelectorAll('[data-cancel-job]').forEach(btn => btn.onclick = () => onlineUploads('cancel', {id:btn.dataset.cancelJob}));
    $$('[data-online-ride]').forEach(el => {
      const id = el.dataset.onlineRide, status = state.jobs[id];
      const busy = ['queued','sending','retry'].includes(status);
      el.innerHTML = `${status ? esc(t(`online.${status}`)) : ''} ${busy || status === 'uploaded' ? '' :
        `<button type="button">${status === 'missing' ? t('online.again') : t('activity.upload.to',{service:'simbici'})}</button>`}`;
      const button = el.querySelector('button');
      if (button) button.onclick = async () => {
        if (await ask(t(state.gps ? 'online.confirmWithGps' : 'online.confirm'))) {
          button.disabled = true;
          onlineUploads('upload', {id});
        }
      };
    });
  } catch {
    if (access !== rideAccess || request !== uploadRequest) return;
    panel.textContent = t('online.error');
    uploadTimer = setTimeout(() => onlineUploads(), 8000);
    $$('[data-online-ride]').forEach(el => { el.textContent = t('online.error'); });
  }
}

const SERVICES = { strava: 'Strava', intervals: 'intervals.icu' };
function uploadButtons(id, s) {
  const up = s.uploads || {};
  return `<span data-online-ride="${esc(id)}"></span> ` + Object.entries(SERVICES).map(([k, label]) => up[k]
    ? `<a class="upload" href="${esc(up[k].url)}" target="_blank" rel="noopener">${label} ↗</a>`
    : `<button type="button" data-upload="${k}" data-id="${esc(id)}">${t('activity.upload.to', { service: label })}</button>`).join(' ');
}
document.addEventListener('click', async (e) => {
  const b = e.target.closest('[data-upload]'); if (!b) return;
  const service = b.dataset.upload, label = SERVICES[service];
  b.disabled = true; b.textContent = t('activity.upload.uploading', { service: label });
  const r = await fetch(`/api/activities/${b.dataset.id}/upload`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ service }) });
  const res = await r.json().catch(() => ({ error: t('activity.upload.no_answer') }));
  if (!r.ok) { toast(errorText(res, t('activity.upload.failed')), 6000); b.disabled = false; b.textContent = t('activity.upload.to', { service: label }); return; }
  toast(res.duplicate ? t('activity.upload.already', { service: label }) : t('activity.upload.done', { service: label }));
  b.outerHTML = `<a class="upload" href="${esc(res.url)}" target="_blank" rel="noopener">${label} ↗</a>`;
});

// " · 3 laps" on a ride that repeated its route (summary.repeat, session.py)
function lapsDone(s) {
  const r = s && s.repeat;
  return r && r.laps_done > 0 ? ' · ' + t('ride.repeat.laps', { count: r.laps_done }) : '';
}

function segmentTable(segs, rid = null) {
  if (!segs || !segs.length) return '';
  return `<h3>${t(segs.some(x => x.category === 'Sprint') ? 'activity.climbs.title_sprints' : 'activity.climbs.title')}</h3><div class="ivwrap"><table class="iv"><tr><th>${t('activity.climbs.climb')}</th><th></th><th>${t('activity.climbs.length')}</th><th>${t('activities.col.time')}</th><th>${t('activity.climbs.best_before')}</th><th>${t('activities.col.avg_w')}</th><th>VAM</th><th>${t('activities.col.avg_hr')}</th></tr>
    ${segs.map(x => `<tr data-seg="${esc(x.id || '')}"><td>${esc((rid && passName(x.id, rid)) || climbName(x.name))}${x.efforts > 1 ? ` <small class="hint" title="${esc(t('activity.climbs.efforts', { count: x.efforts }))}">×${x.efforts}</small>` : ''}</td><td><small class="hint">${esc(climbCat(x.category))}</small></td>
    <td>${fmt.distance(x.length_m)} @ ${fmt.dec(x.avg_grade, 1)}%</td>
    <td class="${x.pr ? 'pr' : ''}">${fmtDur(x.time_s)}${x.pr ? (x.pb_s != null ? ' 🏆 ' + t('activity.climbs.pr') : ' · ' + t('activity.climbs.first_time')) : ''}</td>
    <td>${x.pb_s != null ? `${fmtDur(x.pb_s)} <small class="hint">(${x.time_s <= x.pb_s ? '−' : '+'}${fmtDur(Math.abs(x.time_s - x.pb_s))})</small>` : '--'}</td>
    <td>${x.avg_power}</td><td>${x.speed_kmh != null ? fmt.speed(x.speed_kmh) : fmt.climbRate(x.vam)}</td><td>${x.avg_hr || '--'}</td></tr>`).join('')}</table></div>`;
}

// Each climb's time against the plan: the Time & food estimate at the effort chosen there
// (estPrefs), for the same route or part. A column added once the estimate answers; none when
// no climb of the ride is in it (sprints have no plan).
async function planColumn(box, s) {
  const segs = (s && s.segments) || [], table = box && box.querySelector('table.iv');
  if (!table || !s || !s.route_id || !segs.some(x => x.category !== 'Sprint')) return;
  const q = `pct=${estPrefs.pct}` + (s.part ? `&part_from=${s.part[0]}&part_to=${s.part[1]}` : '') + (estPrefs.altitude ? `&altitude=${estPrefs.altitude}` : '');
  let e;
  const base = String(s.route_id).split(':part:')[0];     // a part's ride: <id>:part:<from>-<to>
  try { e = await (await fetch(`/api/routes/${encodeURIComponent(base)}/estimate?${q}`)).json(); } catch { return; }
  const plan = new Map(((e && e.climbs) || []).map(c => [c.id, c.time_s]));
  const rows = [...table.querySelectorAll('tr[data-seg]')];
  if (!rows.some(r => plan.has(r.dataset.seg)) || table.querySelector('.plan')) return;
  const head = table.querySelector('tr');
  head.children[3].insertAdjacentHTML('afterend', `<th class="plan" title="${esc(t('activity.climbs.plan_title'))}">${t('activity.climbs.plan', { pct: Math.round(estPrefs.pct * 100) })}</th>`);
  const byId = new Map(segs.map(x => [x.id, x]));
  for (const r of rows) {
    const p = plan.get(r.dataset.seg), x = byId.get(r.dataset.seg);
    const d = p != null && x ? x.time_s - p : null;
    r.children[3].insertAdjacentHTML('afterend', p == null ? '<td class="plan">--</td>'
      : `<td class="plan">${fmtDur(p)} <small class="${d <= 0 ? 'ahead' : 'behind'}">(${d <= 0 ? '−' : '+'}${fmtDur(Math.abs(d))})</small></td>`);
  }
}

function fmtGap(s) {
  const a = Math.abs(Math.round(s));
  return `${s > 0.5 ? '+' : s < -0.5 ? '−' : '±'}${Math.floor(a / 60)}:${String(a % 60).padStart(2, '0')}`;
}

// Climb panel on the HUD: the climb you're on (distance to the top, time, vs your best)
// or the next one coming up.
// segments.py names climbs "The climb" / "Climb N" in English: shown in the rider's language
const climbName = (name) => name === 'The climb' ? t('hud.climb.name_one')
  : name === 'The sprint' ? t('hud.sprint.name_one') : /^Sprint \d+$/.test(name) ? t('hud.sprint.name_n', { n: name.slice(7) })
  : /^Climb \d+$/.test(name) ? t('hud.climb.name_n', { n: name.slice(6) }) : name;

// Climb milestones (climb-milestones.js; the climb_milestones setting: off, visual, voice):
// ticks on the climb's bar, a short badge on the panel as each one is passed and at the top,
// spoken by ride-assist.js when asked for.
const milestoneMode = () => (app.settings && app.settings.climb_milestones) || 'visual';
function configureMilestones() {
  milestones.setStep(app.settings.climb_milestones_every);
  rideAssist.setClimbVoice(milestoneMode() === 'voice');
  const carbs = Number(app.settings.fuel_carbs_h) || 60;
  if (!app.fuel) app.fuel = new FuelReminders(carbs);
  else app.fuel.carbsH = carbs;     // (mid-ride: the schedule goes on, the grams change)
  rideAssist.setFuelVoice(app.settings.fuel_reminders === 'voice');
}
// eat & drink reminders (fuel.js) on the ride clock, while riding: a toast, and said if set so
function fuelTick(s) {
  const mode = app.settings && app.settings.fuel_reminders;
  if (!app.riding || !app.fuel || !mode || mode === 'off' || app.spectating) return;
  for (const ev of app.fuel.update(s.elapsed)) {
    const line = ev.kind === 'eat' ? t('hud.fuel.eat', { grams: ev.grams }) : t('hud.fuel.drink');
    toast(line, 8000);
    rideAssist.fuelReminder(line);
  }
}
const climbBadge = { until: 0, timer: null };
function showClimbMilestone(ev) {
  const b = badge(ev, { t, fmt, dur: fmtDur, gap: fmtGap });
  const el = $('#climb-panel .cm-badge');
  if (!el) return;
  el.className = `cm-badge ${b.cls}`;
  el.innerHTML = `${esc(b.text)}${b.gap ? ` <b class="${b.ahead ? 'ahead' : 'behind'}">${esc(b.gap)}</b>` : ''}`;
  void el.offsetWidth; el.classList.add('show');      // restart the pop-in
  const ms = ev.kind === 'top' ? 4000 : 2600;
  climbBadge.until = performance.now() + ms;
  clearTimeout(climbBadge.timer);
  climbBadge.timer = setTimeout(() => { el.classList.remove('show'); updateClimbPanel(app.last && app.last.climb); }, ms);
  $('#climb-panel').classList.remove('hidden');
}
function climbMilestonesTick(s) {
  if (!app.riding || milestoneMode() === 'off') return;
  for (const ev of milestones.update({ climb: s.climb, distance: s.distance, elapsed: s.elapsed })) {
    showClimbMilestone(ev);
    rideAssist.climbMilestone(ev);
  }
}
// the climb's bar, with a tick at each milestone (passed ones lit) on categorised climbs
function climbBar(c, done) {
  const ticks = milestoneMode() !== 'off' && categorised(c) && c.category !== 'Sprint'
    ? marks(milestones.step).map(p => `<s class="cm-tick${milestones.passed(p) ? ' on' : ''}" style="left:${p}%"></s>`).join('') : '';
  return `<div class="bar cm-bar"><i style="width:${(done * 100).toFixed(1)}%"></i>${ticks}</div>`;
}

// The panel shows a sprint while you're on it, or when it's the next segment within a km.
function panelSegment(climb, sprint) {
  if (!sprint || (climb && climb.phase === 'on')) return climb;
  if (sprint.phase === 'on') return sprint;
  return sprint.in_m <= 1000 && !(climb && climb.in_m < sprint.in_m) ? sprint : climb;
}

// The Time & food plan for each climb of the ride (estPrefs: the effort chosen there): its power
// and time, shown in the climb panel as you come to it and ride it (climbPlanLine).
async function loadClimbPlan(routeId, part) {
  app.climbPlan = null;
  const q = `pct=${estPrefs.pct}` + (part ? `&part_from=${part[0]}&part_to=${part[1]}` : '') + (estPrefs.altitude ? `&altitude=${estPrefs.altitude}` : '');
  try {
    const e = await (await fetch(`/api/routes/${encodeURIComponent(routeId)}/estimate?${q}`)).json();
    if (app.routeId !== routeId || !e || !Array.isArray(e.climbs)) return;
    app.climbPlan = { pct: Math.round(estPrefs.pct * 100), byId: new Map(e.climbs.filter(x => x.time_s > 0).map(x => [x.id, x])) };
  } catch { /* no plan: the panel shows the climb alone */ }
}

// The plan's line in the climb panel: before the climb, its power and time; on it, its power and
// how far ahead (−) or behind (+) the plan you are, the plan's time taken pro rata by distance.
function climbPlanLine(c, plan, done) {
  const x = plan && c && plan.byId.get(c.id);
  if (!x) return '';
  const power = `<b>${fmt.int(x.power_w)} W</b>`;
  if (c.phase === 'next') return t('hud.climb.plan', { pct: plan.pct, power, time: fmtDur(x.time_s) });
  const gap = planGap(c.time_s, x.time_s, done);
  if (gap == null) return t('hud.climb.plan', { pct: plan.pct, power, time: fmtDur(x.time_s) });
  return t('hud.climb.pace', { power, gap: `<b class="${gap > 0.5 ? 'behind' : 'ahead'}">${fmtGap(gap)}</b>` });
}

function updateClimbPanel(c) {
  const panel = $('#climb-panel');
  if (!panel.querySelector('.cp-body')) panel.innerHTML = '<div class="cp-body"></div><div class="cm-badge" role="status"></div>';
  const el = panel.querySelector('.cp-body');
  const badgeOn = performance.now() < climbBadge.until;
  panel.classList.toggle('hidden', !c && !badgeOn);
  el.classList.toggle('hidden', !c);
  if (!c) return;
  const head = `<div class="cname"><span>${esc(passName(c.id, (app.rideRoute || app.route || {}).id) || climbName(c.name))}${c.count > 1 ? ` <small class="hint">${c.index}/${c.count}</small>` : ''}</span>${c.category === 'Uncategorised' ? '' : `<span class="cat${c.category === 'Sprint' ? ' sprint' : ''}">${esc(climbCat(c.category))}</span>`}</div>
    <div>${fmt.distance(c.length_m)} @ ${fmt.dec(c.avg_grade, 1)}%</div>`;
  if (c.phase === 'next') {
    const planNext = climbPlanLine(c, app.climbPlan, 0);
    el.innerHTML = `${head}<div>${t('hud.climb.starts_in', { dist: `<b>${fmt.distanceAuto(c.in_m)}</b>` })}${c.pb_s != null ? ' · ' + t('hud.climb.best', { time: fmtDur(c.pb_s) }) : ''}</div>`
      + (planNext ? `<div class="cplan" title="${esc(t('hud.climb.plan_title'))}">${planNext}</div>` : '');
    return;
  }
  const done = Math.max(0, Math.min(1, 1 - c.to_top_m / c.length_m));
  el.innerHTML = `${head}${climbBar(c, done)}
    <div>${t(c.category === 'Sprint' ? 'hud.sprint.to_line' : 'hud.climb.to_top', { dist: `<span class="big">${fmt.distanceAuto(c.to_top_m)}</span>` })}</div>
    <div>${fmtDur(c.time_s)}${c.pb_s != null ? ' · ' + t('hud.climb.best', { time: fmtDur(c.pb_s) }) : ''}
    ${c.vs_pb_s != null ? ` · <b class="${c.vs_pb_s > 0.5 ? 'behind' : 'ahead'}">${fmtGap(c.vs_pb_s)}</b>` : ''}</div>`;
  const plan = c.category === 'Sprint' ? '' : climbPlanLine(c, app.climbPlan, done);
  if (plan) el.insertAdjacentHTML('beforeend', `<div class="cplan" title="${esc(t('hud.climb.plan_title'))}">${plan}</div>`);
}

function statsGrid(s) {
  return `<div class="stats">
      <div>${t('activity.stats.distance')}<b>${fmt.distance(s.distance_m || 0, 2)}</b></div><div>${t('activity.stats.time')}<b>${fmtTime(s.elapsed_s || 0)}</b></div>
      <div>${t('activity.stats.avg_power')}<b>${s.avg_power || 0} W</b></div><div>${t('activity.stats.np')}<b>${s.np ?? '--'} W</b></div>
      <div>${t('activity.stats.max_power')}<b>${s.max_power || 0} W</b></div><div>TSS / IF<b>${s.tss ?? '--'} / ${s.if != null ? fmt.dec(s.if, 2) : '--'}</b></div>
      <div>${t('activity.stats.hr')}<b>${s.avg_hr || '--'} / ${s.max_hr || '--'} bpm</b></div><div>${t('activity.stats.cadence')}<b>${s.avg_cadence || '--'} rpm</b></div>
      <div>${t('activity.stats.climbed')}<b>${fmt.elevation(s.climbed_m || 0)}</b></div><div>${t('activity.stats.energy')}<b>${fmt.int(s.kj || 0)} kJ</b></div>
      ${effortStats(s)}
    </div>${explainStats(s)}`;
}

// ⓘ What these numbers mean: a tap-friendly explanation (hover titles don't work on a tablet),
// one entry per number this ride has
function explainStats(s) {
  const keys = ['np', 'tss'];
  if (s.wbal && s.wbal.w_prime_j) keys.push('wbal', 'matches');
  if (s.vi != null) keys.push('vi');
  if (s.ef != null) keys.push('ef');
  if (s.decoupling_pct != null) keys.push('decoupling');
  if (s.durability) keys.push('durability');
  if (s.pacing) keys.push('pacing');
  return `<details class="explain"><summary>ⓘ ${t('activity.explain.title')}</summary><dl>${keys.map(k =>
    `<dt>${t(`activity.explain.${k}.name`)}</dt><dd>${t(`activity.explain.${k}.what`)} <span class="hint">${t(`activity.explain.${k}.read`)}</span></dd>`).join('')}</dl>
    <p class="hint">${t('activity.explain.more')}</p></details>`;
}

// W′ balance and the efficiency numbers (simbici/effort.py); rides saved before them have none
function effortStats(s) {
  const out = [];
  const w = s.wbal;
  if (w && w.w_prime_j) {
    out.push(`<div title="${esc(t('activity.stats.wbal_title', { cp: w.cp, wkj: fmt.num(w.w_prime_j / 1000, 1) }))}">${t('activity.stats.wbal_low')}<b>${fmt.int(Math.max(0, w.min_pct))}% · ${fmt.num(Math.max(0, w.min_j) / 1000, 1)} kJ</b></div>`);
    out.push(`<div title="${esc(t('activity.stats.matches_title'))}">${t('activity.stats.matches')}<b>${fmt.int(w.matches)}${w.red_s ? ` · ${t('activity.stats.red', { time: fmtClock(w.red_s) })}` : ''}</b></div>`);
  }
  if (s.vi != null) out.push(`<div title="${esc(t('activity.stats.vi_title'))}">${t('activity.stats.vi')}<b>${fmt.num(s.vi, 2)}</b></div>`);
  if (s.ef != null) out.push(`<div title="${esc(t('activity.stats.ef_title'))}">${t('activity.stats.ef')}<b>${fmt.num(s.ef, 2)}</b></div>`);
  if (s.decoupling_pct != null) {
    const d = s.decoupling_pct;
    out.push(`<div title="${esc(t('activity.stats.decoupling_title'))}">${t('activity.stats.decoupling')}<b>${d > 0 ? '+' : ''}${fmt.num(d, 1)}% · ${t(d < 5 ? 'activity.stats.decoupling_ok' : 'activity.stats.decoupling_drift')}</b></div>`);
  }
  // durability (simbici/durability.py): the best 20 min once that much work was done
  for (const x of s.durability || []) {
    out.push(`<div title="${esc(t('activity.stats.durability_title'))}">${t('activity.stats.durability', { kj: fmt.int(x.kj) })}<b>${fmt.int(x.w)} W${x.pct_ftp != null ? ` · ${x.pct_ftp}% FTP` : ''}</b></div>`);
  }
  // pacing (simbici/pacing.py): power by thirds of the ride, and the first climb against the last
  const p = s.pacing;
  if (p) {
    const pct = (v) => `${v > 0 ? '+' : v < 0 ? '−' : '±'}${fmt.num(Math.abs(v), 0)}%`;
    out.push(`<div title="${esc(t('activity.stats.pacing_title'))}">${t('activity.stats.pacing')}<b>${p.thirds_w.map(fmt.int).join('/')} W · ${t(`activity.stats.pacing_${p.verdict}`)} (${pct(p.fade_pct)})</b></div>`);
    const c = p.climbs;
    if (c) {
      const name = (id, n) => (s.route_id && passName(id, s.route_id)) || climbName(n);
      out.push(`<div title="${esc(t('activity.stats.pacing_climbs_title'))}">${t('activity.stats.pacing_climbs', { first: esc(name(c.first_id, c.first)), last: esc(name(c.last_id, c.last)) })}<b>${fmt.int(c.first_w)} → ${fmt.int(c.last_w)} W (${pct(c.fade_pct)})</b></div>`);
    }
  }
  return out.join('');
}

function drawActivityChart(canvas, samples, edges = null) {
  const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d'); g.scale(dpr, dpr);
  if (samples.length < 2) return;
  const n = samples.length, x = (i) => 40 + (W - 80) * i / (n - 1);
  const eles = samples.map(s => s.ele), lo = Math.min(...eles), hi = Math.max(...eles);
  g.fillStyle = 'rgba(255,255,255,.08)'; g.beginPath(); g.moveTo(x(0), H);
  samples.forEach((s, i) => g.lineTo(x(i), H - 10 - (H - 30) * (s.ele - lo) / Math.max(20, hi - lo)));
  g.lineTo(x(n - 1), H); g.fill();
  const maxP = Math.max(100, ...samples.map(s => Math.max(s.power, s.target || 0))) * 1.1;
  const yp = (p) => H - 10 - (H - 30) * p / maxP;
  // byZone: the power line takes the colour of the zone it is in (edges in W from the ride)
  const line = (key, color, smoothN = 1, byZone = null) => {
    g.strokeStyle = color; g.lineWidth = 1.4; g.beginPath();
    let started = false, prev = null;
    for (let i = 0; i < n; i++) {
      let v = 0, c = 0;
      for (let k = Math.max(0, i - smoothN + 1); k <= i; k++) { const sv = samples[k][key]; if (sv != null) { v += sv; c++; } }
      if (!c) { started = false; prev = null; continue; }
      const Y = key === 'hr' ? H - 10 - (H - 30) * (v / c - 40) / 170
        : key === 'wbal' ? H - 10 - (H - 30) * Math.max(0, v / c) / wTop
        : key === 'gear' ? H - 10 - (H - 30) * (v / c - 1) / 23 : yp(v / c);
      if (byZone) {
        if (prev) { g.beginPath(); g.strokeStyle = byZone(v / c); g.moveTo(prev[0], prev[1]); g.lineTo(x(i), Y); g.stroke(); }
        prev = [x(i), Y]; continue;
      }
      if (!started) { g.moveTo(x(i), Y); started = true; } else g.lineTo(x(i), Y);
    }
    if (!byZone) g.stroke();
  };
  if (samples.some(s => s.target != null)) { g.setLineDash([4, 3]); line('target', '#ffd166'); g.setLineDash([]); }
  const gears = samples.some(s => s.gear != null);   // rides recorded before gears were kept have none
  if (gears) line('gear', '#7fb3ff', 1);
  // W′ balance (simbici/effort.py), full at the top of the chart: rides from before it have none
  const wbal = samples.some(s => s.wbal != null), wTop = Math.max(1, ...samples.map(s => s.wbal || 0));
  if (wbal) line('wbal', '#5ad17a', 1);
  line('power', '#ff6a13', 3, edges ? (p) => ZONE_COLORS[Math.min(zoneOf(p, edges), ZONE_COLORS.length - 1)] : powerZoneColor);
  line('hr', '#e74c3c', 1);
  g.fillStyle = 'rgba(255,255,255,.6)'; g.font = '11px system-ui';
  g.fillText(`${Math.round(maxP / 1.1)} W`, 2, yp(maxP / 1.1) + 4); g.fillText('0', 2, H - 8);
  g.fillText(`0:00`, 40, H - 1); g.fillText(fmtTime(samples[n - 1].el ?? n), W - 80, H - 1);
  // legend, right-aligned: each entry as wide as its (translated) text
  const legend = [[t('activity.chart.power_zones'), 'rgba(255,255,255,.6)'], [t('activity.chart.target'), '#ffd166'], [t('activity.chart.hr'), '#e74c3c'],
    [t('activity.chart.elevation'), 'rgba(255,255,255,.4)']];
  if (gears) legend.unshift([t('activity.chart.gear'), '#7fb3ff']);
  if (wbal) legend.unshift([t('activity.chart.wbal'), '#5ad17a']);
  let lx = W - 4;
  for (const [label, color] of legend.reverse()) {
    const txt = '■ ' + label; lx -= g.measureText(txt).width + 10;
    g.fillStyle = color; g.fillText(txt, lx, 14);
  }
}

async function showActivity(id) {
  const a = await (await fetch(`/api/activities/${id}`)).json();
  const s = a.summary;
  const m = $('#summary');
  m.classList.remove('hidden');
  m.innerHTML = `<div class="box wide"><h2>${esc(s.route_name)}${lapsDone(s)}</h2>
    <div class="hint">${fmt.dateTime(s.start * 1000)}${s.workout ? ' · ' + t('ride.selection.workout', { name: esc(s.workout) }) + (s.workout_scale && s.workout_scale !== 1 ? ' ' + t('activity.at_scale', { pct: Math.round(s.workout_scale * 100) }) : '') : ''} · FTP ${s.ftp ?? '--'} W</div>
    ${track.summaryBlock(s)}
    ${statsGrid(s)}
    ${rideAssist.summaryBlock(s)}
    <canvas id="act-chart" style="width:100%;height:180px"></canvas>
    ${zonesBlock(s)}
    ${segmentTable(s.segments, s.route_id)}
    ${intervalTable(a.intervals, s.execution)}
    <div class="row"><a class="upload primary" href="/api/activities/${id}.tcx">${t('activity.download_tcx')}</a><a class="upload" href="/api/activities/${id}.json">${t('activity.download_json')}</a> ${uploadButtons(id, s)}
    <span class="sep" style="flex:1"></span><button id="act-del" class="danger">${t('common.delete')}</button><button id="act-close">${t('common.close')}</button></div></div>`;
  onlineUploads();
  planColumn(m, s);
  drawActivityChart($('#act-chart'), a.samples, s.zones?.power?.edges);
  $('#act-close').onclick = () => m.classList.add('hidden');
  $('#act-del').onclick = async () => { if (await deleteActivities([id])) m.classList.add('hidden'); };
}

// ------------------------------------------------------------------ ride --
$('#btn-ride').onclick = () => startRide();

// Ride pressed straight after picking a route: wait (15 s at most) for the ground under the first
// stretch of road, so the ride doesn't start on blank ground. False if the route changed meanwhile.
const GROUND_WAIT_MS = 15000;
async function groundUnderStart() {
  if (world.groundReady()) return true;
  const btn = $('#btn-ride'), id = app.routeId, until = performance.now() + GROUND_WAIT_MS;
  btn.disabled = true; btn.textContent = t('ride.loading_ground');
  try {
    while (!world.groundReady() && performance.now() < until) {
      await new Promise((r) => setTimeout(r, 200));
      if (app.routeId !== id) return false;
    }
  } finally {
    btn.textContent = t('ride.ride'); btn.disabled = !app.routeId;
  }
  return true;
}

async function startRide() {
  stopFly();
  if (!app.routeId) return;
  if (!app.route || app.route.id !== app.routeId) await selectRoute(app.routeId);
  if (!app.route || app.route.id !== app.routeId) return;   // it could not be loaded (selectRoute said why)
  if (!(await groundUnderStart())) return;     // another route was picked meanwhile
  const c = app.rideChoice = repeatChoice(app.route);
  const ghostId = $('.ghost-pick').classList.contains('hidden') ? '' : ghostSel.value;
  const tr = app.devices.find(d => d.role === 'trainer');
  if (!tr || tr.state !== 'connected') toast(t('ride.no_trainer'), 8000);
  send({ cmd: 'start_route', route_id: app.routeId, workout_id: app.workoutId, out_and_back: c.out_and_back,
         repeat: c.repeat, end_at_top: c.end_at_top, ghost_id: ghostId || null,
         ...(c.part ? { part_from: c.part[0], part_to: c.part[1] } : {}),
         ghost_pace: ghostId ? Number(ghostPace.value) || 100 : 100, pacers: pacers.forStart(),
         record: !$('#test-ride').checked });
  world.setGhost(!!ghostId);
  $('#m-ghost-box').classList.toggle('hidden', !ghostId);
  loadClimbPlan(app.routeId, c.part);
  enterHud(rideRouteFor(app.route, c), { workout: app.workouts.find(w => w.id === app.workoutId)
    || (app.extraWorkout && app.extraWorkout.id === app.workoutId ? app.extraWorkout : null) });
}

// The screen stays on while a ride is on: riding, paused, a race's waiting room, or watching
// a race (wake-lock.js; the server keeps the computer awake too). Off in the menu and summary.
const wakeLock = new ScreenWakeLock();
function syncWakeLock() {
  wakeLock.set((app.riding || app.spectating) && !!app.settings && app.settings.keep_awake !== false);
}

// The HUD over the 3D view: riding (a session on the server), or watching a race (spectator:
// no session, no trainer controls). racing: a competition (race.js drives the race panels).
function enterHud(rideRoute, { workout = null, spectator = false, racing = false } = {}) {
  app.rideRoute = rideRoute;
  // a repeated out and back (ridden as a loop) ends where the rider's choice says (Infinity: until I stop)
  const turn = rideRoute.out_and_back ? rideRoute.turnaround_m : null, c = app.rideChoice;
  const finish = turn == null ? null : rideRoute.loop && c ? rideLength({ distance_m: turn }, c) ?? Infinity : 2 * turn;
  world.setTurnaround(turn, !!rideRoute.end_at_top, finish);
  sound.start(); sound.lastGear = null;   // the Ride click is the gesture browsers want before audio
  $('#btn-sound').classList.toggle('off', !sound.enabled);
  app.riding = !spectator; app.spectating = spectator; app.racing = racing;
  app.endSent = false; app.rideOpenedAt = performance.now();
  app.last = null;   // the previous ride's final state must not drive this one
  app.wk = workout;
  renderDevstat();
  $('#menu').classList.add('hidden'); $('#hud').classList.remove('hidden');
  $('#hud').classList.toggle('spectating', spectator);
  $('#workout-panel').classList.toggle('hidden', !app.wk);
  $('#street').classList.toggle('hidden', !street.enabled || spectator);
  if (racing) { world.setGhost(false); $('#m-ghost-box').classList.add('hidden'); }
  pacers.enter(racing || spectator);
  rideAssist.enter({ racing, workout });
  milestones.reset(); climbBadge.until = 0; clearTimeout(climbBadge.timer); $('#climb-panel').innerHTML = '';
  world.setPreview(false);
  world.dist = 0; world.targetDist = 0;
  setTimeout(drawHudProfile, 50);
  syncWakeLock();
}

// Back from the HUD (or the ride summary) to the menu.
function leaveHud() {
  $('#summary').classList.add('hidden'); $('#hud').classList.add('hidden'); $('#menu').classList.remove('hidden');
  rideDevices.leave();
  $('#hud').classList.remove('spectating');
  if (race.active) race.leave();
  app.riding = app.spectating = app.racing = false; app.autoStarted = false;
  syncWakeLock();
  sound.update(0, 0, false);
  loadActivities();
  app.rideRoute = null; app.rideChoice = null; world.setTurnaround(null); world.setGhost(false); world.setGroup([]); world.setRace(null);
  showClimbSigns(app.route);    // the ride's way back had its own: back to the route's
  pacers.leave();
  track.leave();
  $('#group-panel').classList.add('hidden');
  world.setPreview(true);
  // today's plan workout ("Ride it") is for that one ride: the next Ride is what the menu shows
  if (app.extraWorkout && app.workoutId === app.extraWorkout.id) { app.workoutId = null; renderWorkouts(); }
  app.extraWorkout = null;
  updateSelection();   // this ride is now a ghost you can race
}

// text cut with an ellipsis to fit max px (binary search; remembered for the same text, font and width)
const fitCache = new Map();
function fitText(g, text, max) {
  if (max < 20) return '';
  const key = `${g.font}|${Math.round(max)}|${text}`;
  if (fitCache.has(key)) return fitCache.get(key);
  let out = text;
  if (g.measureText(text).width > max) {
    let lo = 0, hi = text.length;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (g.measureText(text.slice(0, m).trimEnd() + '…').width <= max) lo = m; else hi = m - 1; }
    out = lo ? text.slice(0, lo).trimEnd() + '…' : '';
  }
  if (fitCache.size > 50) fitCache.clear();
  fitCache.set(key, out);
  return out;
}

// Returns at(d) -> [x, y] on the canvas, for marks on top (the race draws its riders).
function drawHudProfile(pos) {
  const r = app.rideRoute || app.route; if (!r) return null;
  const c = $('#profile');
  const step = Math.max(1, Math.floor(r.points.length / 900));
  const pts = r.points.filter((_, i) => i % step === 0);
  // text sizes in CSS px (drawProfile draws at devicePixelRatio): 13 px and up, times the HUD text size
  const sc = hudScale(), fs = Math.round(13 * sc), font = (px, bold = '') => `${bold}${px}px system-ui, sans-serif`;
  const info = drawProfile(c, pts, { dist: pts.map(p => p[3]), pad: 8, top: fs + 8 });
  let here = null;             // the current height's label: drawn last, clear of the top line
  if (pos != null && info) {
    const g = c.getContext('2d');
    const i = Math.min(pts.length - 1, Math.round(pos / r.distance_m * (pts.length - 1)));
    const X = info.x(i), Y = info.y(pts[i][2]);
    g.fillStyle = 'rgba(0,0,0,.35)'; g.fillRect(X, 0, info.W - X, info.H);
    g.fillStyle = '#fff'; g.beginPath(); g.arc(X, Y, 5 * sc, 0, 7); g.fill();
    here = { X, Y, text: fmt.elevation(pts[i][2]) };
  }
  // labels: the route's name (cut to fit), then its heights
  const g = c.getContext('2d'); g.fillStyle = 'rgba(255,255,255,.85)';
  const range = `${fmt.value('height', Math.min(...r.points.map(p => p[2])))}–${fmt.elevation(Math.max(...r.points.map(p => p[2])))}`;
  let x = 10;
  g.font = font(fs);
  const rangeW = g.measureText(range).width, sepW = g.measureText(' · ').width;
  const W = info ? info.W : c.clientWidth;
  let topEnd = x + rangeW;
  if (r.name) {
    g.font = font(fs, 'bold ');
    const name = fitText(g, String(r.name), Math.min(W * 0.6, W - 30 - rangeW - sepW));
    if (name) {
      g.fillText(name, x, fs);
      x += g.measureText(name).width;
      g.font = font(fs);
      g.fillText(' · ', x, fs); x += sepW;
    }
  }
  g.font = font(fs);
  g.fillText(range, x, fs);
  topEnd = x + rangeW;
  if (here && info) {
    g.fillStyle = '#fff'; g.font = font(Math.round(14 * sc), 'bold ');
    const hw = g.measureText(here.text).width, hx = Math.min(info.W - hw - 6, here.X + 8 * sc);
    let hy = Math.max(fs + 2, here.Y - 8 * sc);
    if (hy < 2 * fs + 4 && hx < topEnd + 6) hy = here.Y + fs + 10 * sc;    // under the point, not over the name
    g.fillText(here.text, hx, Math.min(info.H - 2, hy));
  }
  // climbs: a bracket along the top with the category
  if (info && r.climbs) {
    const xd = (d) => info.x(Math.min(pts.length - 1, Math.max(0, Math.round(d / r.distance_m * (pts.length - 1)))));
    for (const cl of r.climbs) {
      const a = xd(cl.start_m), b = xd(cl.end_m);
      g.fillStyle = 'rgba(215,38,61,.85)'; g.fillRect(a, fs + 3, Math.max(2, b - a), 3);
      g.fillStyle = 'rgba(255,255,255,.9)';
      const label = `${climbCat(cl.category)} · ${fmt.distance(cl.length_m)} @ ${fmt.dec(cl.avg_grade, 1)}%`;
      if (b - a > g.measureText(label).width + 8) g.fillText(label, a + 4, 2 * fs + 7);
    }
  }
  if (!info) return null;
  return (d) => {
    const i = Math.min(pts.length - 1, Math.max(0, Math.round(d / r.distance_m * (pts.length - 1))));
    return [info.x(i), info.y(pts[i][2])];
  };
}

// The map position at `d` metres along the ride route (minimap coordinates).
function mapPoint(r, C, d) {
  const P = r.points;
  if (r.loop) d = ((d % r.distance_m) + r.distance_m) % r.distance_m;
  let lo = 0, hi = P.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (P[m][3] <= d) lo = m; else hi = m; }
  const seg = P[hi][3] - P[lo][3], f = seg > 0 ? Math.max(0, Math.min(1, (d - P[lo][3]) / seg)) : 0;
  return [C.pts[lo][0] + (C.pts[hi][0] - C.pts[lo][0]) * f, C.pts[lo][1] + (C.pts[hi][1] - C.pts[lo][1]) * f];
}

// The minimap: close up by default, the streets around and the route heading up (minimap.js);
// a tap switches to the whole route and back (kept). The velodrome and a route the 3D world
// doesn't have (the menu's preview) show the whole route.
let miniWhole = localStorage.getItem('simbici.minimap') === 'whole';
$('#minimap').addEventListener('click', () => {
  miniWhole = !miniWhole;
  localStorage.setItem('simbici.minimap', miniWhole ? 'whole' : 'local');
  if (drawMinimap.last) drawMinimap(...drawMinimap.last);
});
function localMapView(s, dots) {
  const g = world.geo, r = app.rideRoute || app.route;
  if (!g || !r || $('#hud').classList.contains('track') || g.length < 50) return null;
  const d = Math.max(0, Math.min(g.length, s.distance));
  const p = g.at(d), q = g.at(Math.min(g.length, d + 12)), o = g.at(Math.max(0, d - 12));
  let fx = q.x - o.x, fz = q.z - o.z; const L = Math.hypot(fx, fz);
  if (!(L > 0.5)) return null;
  fx /= L; fz /= L;
  let lo = 0, hi = g.n - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (g.d[m] <= d) lo = m; else hi = m; }
  return { cx: p.x, cz: p.z, fx, fz, roads: world.sideRoads, route: g, at: lo,
    dots: (dots || []).map((t) => { const a = g.at(Math.max(0, Math.min(g.length, t.d))); return { x: a.x, z: a.z, color: t.color, big: t.big }; }) };
}

// s: {distance, lat?, lon?}; dots (a race): [{d, color, big}]
function drawMinimap(s, dots = null) {
  const r = app.rideRoute || app.route; if (!r) return;
  drawMinimap.last = [s, dots];
  const c = $('#minimap'), dpr = window.devicePixelRatio || 1;
  c.width = 220 * dpr; c.height = 220 * dpr;
  const g = c.getContext('2d'); g.scale(dpr, dpr);
  const view = !miniWhole && localMapView(s, dots);
  c.title = t(view ? 'hud.minimap.local' : 'hud.minimap.whole');
  if (view) { drawLocalMap(g, 220, view); return; }
  if (!drawMinimap.cache || drawMinimap.cache.id !== r.id) {
    const lat0 = r.points[0][0], k = Math.cos(lat0 * Math.PI / 180);
    const xy = r.points.map(p => [p[1] * k, -p[0]]);
    const xs = xy.map(p => p[0]), ys = xy.map(p => p[1]);
    const minx = Math.min(...xs), maxx = Math.max(...xs), miny = Math.min(...ys), maxy = Math.max(...ys);
    const sc = 190 / Math.max(maxx - minx, maxy - miny);
    const ox = 110 - (minx + maxx) / 2 * sc, oy = 110 - (miny + maxy) / 2 * sc;
    drawMinimap.cache = { id: r.id, pts: xy.map(([x, y]) => [x * sc + ox, y * sc + oy]), k, sc, ox, oy };
  }
  const C = drawMinimap.cache;
  g.lineWidth = 3; g.strokeStyle = 'rgba(255,255,255,.35)'; g.beginPath();
  C.pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.stroke();
  const done = Math.floor(s.distance / r.distance_m * (C.pts.length - 1));
  g.strokeStyle = '#ff6a13'; g.beginPath();
  C.pts.slice(0, done + 1).forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.stroke();
  for (const dt of dots || []) {
    const [x, y] = mapPoint(r, C, dt.d);
    g.fillStyle = dt.color; g.beginPath(); g.arc(x, y, dt.big ? 4.5 : 2.5, 0, 7); g.fill();
  }
  const [px, py] = s.lat != null ? [s.lon * C.k * C.sc + C.ox, -s.lat * C.sc + C.oy] : mapPoint(r, C, s.distance);
  g.fillStyle = '#fff'; g.beginPath(); g.arc(px, py, 5, 0, 7); g.fill();
  g.strokeStyle = '#ff6a13'; g.lineWidth = 2; g.stroke();
}

// the HUD hint while ERG is eased (s.erg_eased.why: low | stopped | ramp | step)
const ERG_HINTS = new Set(['low', 'stopped', 'ramp']);
function updateErgHint(e) {
  const el = $('#erg-hint'), text = e && ERG_HINTS.has(e.why) && t(`hud.erg_hint.${e.why}`);
  el.className = `rider-only ${text ? e.why : 'hidden'}`;
  if (!text) return;
  el.textContent = e.why === 'ramp' ? `${text} ${fmt.int(e.target_w)} W` : `${text} · ${fmt.int(e.cmd_w)} / ${fmt.int(e.target_w)} W`;
}

// metres to the finish; lap after lap until the rider stops (ride_length null): to the end of this lap
function toGo(s) {
  if (s.ride_length != null) return Math.max(0, s.ride_length - s.distance);
  if (s.ride_length === null && s.route_length > 0) return s.route_length - (s.distance % s.route_length);
  return Math.max(0, s.route_length - s.distance);
}

// W′ balance and TSS / IF / NP so far (simbici/effort.py); "Training numbers on the ride screen" hides them
function updateTraining(s) {
  const on = app.settings.hud_training !== false, wb = s.wbal, ef = s.effort;
  $('#m-wbal-box').classList.toggle('hidden', !(on && wb));
  $('#m-load-box').classList.toggle('hidden', !(on && ef));
  if (!on) return;
  if (wb) {
    const pct = Math.max(0, Math.min(100, wb.pct));
    $('#m-wbal').textContent = Math.round(wb.pct);
    $('#m-wbal-bar').style.width = `${pct}%`;
    $('#m-wbal-box').classList.toggle('mid', pct < 50 && pct >= 25);
    $('#m-wbal-box').classList.toggle('low', pct < 25);
    $('#m-wbal-sub').textContent = wb.empty_in_s != null ? t('hud.wbal.empty_in', { time: fmtClock(wb.empty_in_s) })
      : wb.matches ? t('hud.wbal.matches', { count: wb.matches, kj: fmt.num(wb.j / 1000, 1) })
      : t('hud.wbal.kj', { kj: fmt.num(wb.j / 1000, 1) });
  }
  if (ef) {
    $('#m-tss').textContent = Math.round(ef.tss);
    $('#m-load-sub').textContent = t('hud.load.sub', { if: fmt.num(ef.if, 2), np: fmt.int(ef.np) });
    $('#m-load-box').title = [t('hud.load.title'), ef.vi != null ? t('hud.load.vi', { vi: fmt.num(ef.vi, 2) }) : '',
      ef.decoupling_pct != null ? t('hud.load.decoupling', { pct: fmt.dec(ef.decoupling_pct, 1) }) : ''].filter(Boolean).join(' · ');
  }
}
const fmtClock = (sec) => { sec = Math.max(0, Math.round(sec)); return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`; };

// "Z3", with the zone's name when the zones are the usual seven ("Z3 Tempo"), on its colour
function zoneBadge(z, named) {
  const key = `hud.zone.z${z + 1}`;
  const name = named && powerZoneCount() === 7 && has(key) ? ` ${t(key)}` : '';
  return `<b class="zpill" style="background:${zoneColorAt(z)}">Z${z + 1}${name}</b>`;
}

let lastProfileDraw = 0, lastMapDraw = 0;
function updateHud(s) {
  $('#m-power').textContent = s.power;
  // the power zone: a badge in its colour ("Z3 Tempo") beside the W/kg, and under the number
  // every zone's colour with this one lit (the same colours as the charts)
  const z = powerZone(s.power);
  $('#m-wkg').innerHTML = `${zoneBadge(z, true)} ${fmt.num(s.wkg, 1)} W/kg`;
  const gauge = $('#m-zgauge'), nz = powerZoneCount();
  if (gauge.childElementCount !== nz) gauge.innerHTML = Array.from({ length: nz }, (_, i) => `<b style="background:${zoneColorAt(i)}"></b>`).join('');
  [...gauge.children].forEach((b, i) => b.classList.toggle('on', i === z));
  $('#m-hr').textContent = s.hr || '--';
  $('#m-cad').textContent = s.cadence;
  $('#m-speed').textContent = fmt.value('speed', s.speed_kmh, 1);
  {   // the wind the rider feels (live_wind): under the speed, in place of its label
    const em = $('#m-speed').parentElement.querySelector('em'), w = s.wind || 0;
    const txt = Math.abs(w) >= 0.5 ? t(w > 0 ? 'hud.headwind' : 'hud.tailwind', { v: fmt.value('speed', Math.abs(w) * 3.6, 0), u: fmt.unit('speed') }) : t('hud.metric.speed');
    if (em.textContent !== txt) { em.textContent = txt; em.classList.toggle('wind', Math.abs(w) >= 0.5); }
  }
  $('#m-dist').textContent = fmt.value('distance', s.distance, 2);
  $('#m-remain').textContent = t('hud.to_go', { dist: fmt.distance(toGo(s)) })
    + (s.climb_left >= 1 ? ' · ' + t('hud.climb_left', { climb: fmt.elevation(s.climb_left) }) : '')
    + (s.lap && s.lap.of !== 1 ? ' · ' + (s.lap.of ? t('hud.lap', { n: s.lap.n, of: s.lap.of }) : t('hud.lap_open', { n: s.lap.n })) : '');
  $('#m-time').textContent = fmtTime(s.clock ?? s.elapsed);   // stops while auto-paused
  $('#m-avg').textContent = t('hud.avg', { watts: s.avg_power, climbed: fmt.elevation(s.climbed) });
  const ge = $('#m-grade'); ge.textContent = fmt.num(s.grade, 1);
  ge.className = s.grade > 1 ? 'up' : s.grade < -1 ? 'down' : '';
  $('#m-tgrade').textContent = s.mode === 'erg' || (s.workout && s.workout.erg && !s.workout.done && s.workout.kind !== 'free')
    ? (s.erg_eased ? `ERG ${fmt.int(s.erg_eased.cmd_w)} W` : 'ERG') : t('hud.trainer_grade', { grade: fmt.num(s.trainer_grade, 1) });
  updateErgHint(s.erg_eased);
  $('#gear').textContent = t('hud.gear', { gear: s.gear });
  // the ratio, then what it does to your legs: at the same cadence, speed × gear_factor and
  // watts × gear_effort (air drag makes that grow faster than the ratio)
  $('#gear').title = t('hud.gear_title', { gear: s.gear, gears: s.gears, ratio: fmt.num(s.gear_ratio, 2), factor: fmt.num(s.gear_factor, 2) })
    + (s.gear_effort != null ? ' · ' + (s.gear_effort >= 1 ? t('hud.gear_effort_harder', { effort: fmt.num(s.gear_effort, 1) }) : t('hud.gear_effort_easier', { effort: fmt.num(s.gear_effort, 1) })) : '');
  climbMilestonesTick(s);
  fuelTick(s);
  updateClimbPanel(panelSegment(s.climb, s.sprint));
  updateGroupPanel(s);
  sound.update(s.speed_kmh / 3.6, s.cadence, s.state === 'riding', !!s.braking);
  sound.shift(s.gear);
  if (s.ghost) {
    const g = s.ghost, el = $('#m-ghost');
    if (g.gap_s == null) { el.textContent = t('hud.ghost.done'); el.className = 'ahead'; $('#m-ghost-sub').textContent = t('hud.ghost.beaten'); }
    else {
      const a = Math.abs(Math.round(g.gap_s));
      el.textContent = `${g.gap_s > 0.5 ? '+' : g.gap_s < -0.5 ? '−' : '±'}${Math.floor(a / 60)}:${String(a % 60).padStart(2, '0')}`;
      el.className = g.gap_s > 0.5 ? 'behind' : 'ahead';
      const m = Math.round(g.distance - s.distance);
      const dist = fmt.distanceAuto(Math.abs(m));
      $('#m-ghost-sub').textContent = (m >= 0 ? t('hud.ghost.ahead', { dist }) : t('hud.ghost.behind', { dist }));
    }
  }
  updateTraining(s);
  $('#no-rec').classList.toggle('hidden', s.recording !== false);
  $('#ride-state').textContent = s.auto_pause && s.auto_pause.paused && s.state === 'riding' ? t('hud.state.auto_paused')
    : has(`hud.state.${s.state}`) ? t(`hud.state.${s.state}`) : s.state;
  rideAssist.onState(s);
  rideDevices.onState(s);
  $('#btn-go').innerHTML = `${s.state === 'riding' ? t('controls.pause') : s.state === 'ready' ? t('controls.start') : t('controls.resume')} <kbd>${t('controls.space_key')}</kbd>`;
  $('#erg-box').classList.toggle('hidden', s.mode !== 'erg' || !!s.workout);
  $('#erg-w').textContent = `${Math.round(s.erg_watts)} W`;
  $('#btn-erg').classList.toggle('primary', s.mode === 'erg');
  if (s.state === 'finished' && !app.endSent) sendEnd();
  // auto-start when the rider starts pedalling
  // auto-start when the rider starts pedalling, once the terrain around them has loaded
  // (or after 30 s on a slow connection); Start / Space always starts immediately
  // (never in a race: that starts on the race clock)
  if (s.state === 'ready' && s.power > 30 && !app.autoStarted && !app.racing &&
      (world.loading === 0 || performance.now() - app.rideOpenedAt > 30000)) { app.autoStarted = true; send({ cmd: 'resume' }); }
  street.update(s.lat, s.lon, s.heading);
  const now = performance.now();
  showStreet(s);
  if (app.racing) race.afterHud(s);    // the race draws the profile and map, with every rider
  else {
    const r = app.rideRoute || app.route;
    // a loop is ridden lap after lap: the profile and map show where you are on this lap
    const lapD = r && r.loop && r.distance_m > 0 ? s.distance % r.distance_m : s.distance;
    if (now - lastProfileDraw > 1000) {
      lastProfileDraw = lastMapDraw = now;
      pacers.drawOnProfile($('#profile'), drawHudProfile(lapD), r && r.loop ? r.distance_m : 0);
      drawMinimap({ ...s, distance: lapD }, pacers.dots());
    } else if (!miniWhole && now - lastMapDraw > 250) {     // the close-up turns with the road: more often
      lastMapDraw = now;
      drawMinimap({ ...s, distance: lapD }, pacers.dots());
    }
  }
  const w = s.workout;
  if (w && app.wk) {
    $('#wk-label').textContent = w.done ? t('hud.workout.complete') : (w.label ? segLabel(w.label) : (w.kind === 'free' ? t('workouts.segment.free') : t('workouts.segment.steady')));
    // the target's zone too: the badge and the panel's edge in its colour
    const tz = !w.done && w.target_w != null && app.settings.ftp_w > 0 ? targetZone(w.target_w / app.settings.ftp_w) : null;
    $('#wk-target').innerHTML = w.done ? '' : w.target_w != null ? `${w.target_w} W${tz != null ? ' ' + zoneBadge(tz, false) : ''}` : esc(t('hud.workout.by_feel'));
    $('#workout-panel').style.borderLeftColor = tz != null ? zoneColorAt(tz) : '';
    $('#wk-left').textContent = w.done ? '' : fmtMin(w.remaining);
    $('#wk-next').textContent = w.next ? t('hud.workout.next', { label: w.next.label ? segLabel(w.next.label) : w.next.kind,
      target: w.next.target_w != null ? w.next.target_w + ' W' : '', time: fmtMin(w.next.duration) })
      + (w.cadence ? ' · ' + t('hud.workout.cadence', { rpm: w.cadence }) : '') : '';
    $('#wk-scale').textContent = `${Math.round(w.scale * 100)}%`;
    $('#wk-erg').textContent = w.erg ? t('hud.on') : t('hud.off');
    drawWorkout($('#wk-chart'), app.wk.segments.map(sg => ({ ...sg, start: sg.start * w.scale, end: sg.end * w.scale })), w.t);
  }
}

// Riding, but the server has had no ride for a while (it restarted, or the ride ended there):
// leave the HUD instead of showing frozen numbers. (A race's rider has a session from joining.)
// Until the ride's first state the server may still be opening it (a long route, a slow
// computer: well over 6 s), so it gets a minute then.
function noSession() {
  const since = Math.max(app.stateAt || 0, app.rideOpenedAt || 0);
  const opening = !(app.stateAt > app.rideOpenedAt);
  if (app.racing || performance.now() - since < (opening ? 60000 : 6000)) return;
  toast(t('ride.gone'), 8000);
  leaveHud();
}

// End ride: the HUD closes on the server's 'finished'. If that never comes (the server failed
// to end the ride), offer the way out instead of leaving the rider stuck.
function sendEnd(discard = false) {
  app.endSent = true;
  const cmd = { cmd: 'end', ...(discard ? { discard: true } : {}) };
  sendEnd.cmd = JSON.stringify(cmd);
  send(cmd);
  clearTimeout(sendEnd.t);
  const ride = app.rideOpenedAt;
  sendEnd.t = setTimeout(async () => {
    if (!app.riding || app.rideOpenedAt !== ride) return;
    const out = await ask(t('ride.end_failed_confirm'));
    if (!app.riding || app.rideOpenedAt !== ride) return;    // it ended while the question was up
    if (out) leaveHud(); else app.endSent = false;
  }, 15000 * (window.__smokeSlow || 1));   // saving a long ride takes a few seconds on a slow computer (the browser smoke test on a busy one: longer)
}

function togglePause() {
  sound.start();
  const st = app.last?.state;
  if (app.racing && st === 'ready') return;   // the race clock starts the ride
  if (st === 'riding') send({ cmd: 'pause' }); else { app.autoStarted = true; send({ cmd: 'resume' }); }
}
$('#btn-go').onclick = togglePause;
$('#btn-end').onclick = async () => {
  if (app.racing) { if (await ask(app.last?.state !== 'finished' ? t('controls.abandon_confirm') : t('controls.end_confirm')) && app.riding) sendEnd(); return; }
  endDialog();
};

// End ride: save it, discard it (a test: nothing is kept, uploaded or counted), or keep riding.
// A test ride (not recording) only asks whether to end.
function endDialog() {
  const el = $('#end-dialog'), test = app.last?.recording === false;
  el.innerHTML = `<div class="box" role="dialog" aria-modal="true"><h3>${t(test ? 'controls.end_dialog.test_title' : 'controls.end_dialog.title')}</h3>
    <p class="hint">${t(test ? 'controls.end_dialog.test_hint' : 'controls.end_dialog.hint')}</p>
    <div class="row"><button id="end-keep">${t('controls.end_dialog.keep')}</button>
    ${test ? '' : `<button id="end-discard" class="danger">${t('controls.end_dialog.discard')}</button>`}
    <button id="end-save" class="primary">${t(test ? 'controls.end_dialog.end' : 'controls.end_dialog.save')}</button></div></div>`;
  el.classList.remove('hidden');
  // Esc and Tab: the shared modal keys below (#end-keep is one of CLOSERS)
  const close = () => { el.classList.add('hidden'); el.innerHTML = ''; };
  el.onclick = (e) => { if (e.target === el) close(); };
  $('#end-keep').onclick = close;
  $('#end-save').onclick = () => { close(); sendEnd(); };
  if (!test) $('#end-discard').onclick = async () => { if (await ask(t('controls.end_dialog.discard_confirm')) && app.riding) { close(); sendEnd(true); } };
  $('#end-save').focus();
}
$('#btn-up').onclick = () => send({ cmd: 'shift', delta: 1 });
$('#btn-down').onclick = () => send({ cmd: 'shift', delta: -1 });
$('#btn-cam').onclick = () => world.cycleCamera();
$('#btn-erg').onclick = () => toggleErg();
$('#erg-plus').onclick = () => send({ cmd: 'mode', watts: (app.last?.erg_watts || 150) + 10 });
$('#erg-minus').onclick = () => send({ cmd: 'mode', watts: (app.last?.erg_watts || 150) - 10 });
$('#eff-plus').onclick = () => send({ cmd: 'effort', delta: 0.1 });
$('#eff-minus').onclick = () => send({ cmd: 'effort', delta: -0.1 });
function toggleStreet() {
  if (!street.enabled) { toast(t('hud.street_off')); return; }
  $('#street').classList.toggle('hidden');
}
$('#btn-street').onclick = toggleStreet;
function toggleSound() {
  const on = sound.toggle();
  $('#btn-sound').classList.toggle('off', !on);
  toast(on ? t('hud.sound_on') : t('hud.sound_off'), 1200);
}
$('#btn-sound').onclick = toggleSound;
// steer across the road (the ← → keys, or controller buttons mapped to steer_left / steer_right)
function steer(way) {
  if ($('#hud').classList.contains('track')) return;     // the velodrome has its own lanes
  world.steerBy(way);
}
function swapSide() {
  if ($('#hud').classList.contains('track')) return;     // the velodrome has its own lanes
  world.lane = -world.lane;
  toast(t(world.lane > 0 ? 'hud.side_left' : 'hud.side_right'), 1200);
}
$('#btn-side').onclick = swapSide;
function toggleErg() {
  const s = app.last; if (!s) return;
  const ergOn = s.workout ? s.workout.erg : s.mode === 'erg';
  send({ cmd: 'mode', mode: ergOn ? 'sim' : 'erg' });
}

// on-screen versions of the keyboard shortcuts, for touch screens
$('#wk-minus').onclick = () => send({ cmd: 'intensity', delta: -0.05 });
$('#wk-plus').onclick = () => send({ cmd: 'intensity', delta: 0.05 });
$('#wk-skip').onclick = () => send({ cmd: 'skip' });
$('#wk-ergb').onclick = () => toggleErg();
$('#street').addEventListener('click', (e) => {
  if (!$('#street').classList.contains('google')) $('#street').classList.toggle('big');   // Street View handles its own taps
});

// Dialogs (.modal): Escape closes the topmost one (with its own close button, so whatever
// closing does still happens), Tab stays inside it, and focus moves into it when it opens.
const openModal = () => $$('.modal:not(.hidden)').pop() || null;
const CLOSERS = '#end-keep, #sum-close, #act-close, #res-close, #er-close, #su-no, #cl-close, [data-act=cancel], [data-act=done]';
const typing = (el) => ['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName) || el.isContentEditable;
window.addEventListener('keydown', (e) => {
  const m = openModal(); if (!m) return;
  if (e.key === 'Escape') {
    if (m.id === 'workout-editor') return;    // the editor asks before throwing changes away
    e.preventDefault(); e.stopImmediatePropagation();
    const c = m.querySelector(CLOSERS);
    if (c) c.click(); else m.classList.add('hidden');
  } else if (e.key === 'Tab') {
    const f = [...m.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
      .filter(x => !x.disabled && x.offsetParent !== null);
    if (!f.length) return;
    const i = f.indexOf(document.activeElement);
    if (i < 0 || (e.shiftKey && i === 0) || (!e.shiftKey && i === f.length - 1)) {
      e.preventDefault(); f[e.shiftKey ? f.length - 1 : 0].focus();
    }
  }
}, true);   // capture: before the ride and race keys
new MutationObserver((recs) => {
  for (const r of recs) {
    const m = r.target;
    if (m.classList.contains('modal') && !m.classList.contains('hidden') && !m.contains(document.activeElement)) {
      // a field to fill in, else the way out (never Delete by accident)
      const f = m.querySelector('input:not([type=hidden]):not([type=checkbox]), select, textarea') || m.querySelector(CLOSERS) || m.querySelector('button');
      if (f) f.focus({ preventScroll: true });
    }
  }
}).observe(document.body, { subtree: true, attributes: true, attributeFilter: ['class'], childList: false });

window.addEventListener('keydown', (e) => {
  // keys typed into a form field, or used in a dialog, don't ride the bike
  if (!app.riding || typing(e.target) || openModal()) return;
  const k = e.key.toLowerCase();
  if (k === ' ') { e.preventDefault(); togglePause(); }
  else if (k === 'arrowup' || k === '+' || k === '=') send({ cmd: 'shift', delta: 1 });
  else if (k === 'arrowdown' || k === '-') send({ cmd: 'shift', delta: -1 });
  else if (k === 'c') world.cycleCamera();
  else if (k === 'e') toggleErg();
  else if (k === '[') send({ cmd: 'intensity', delta: -0.05 });
  else if (k === ']') send({ cmd: 'intensity', delta: 0.05 });
  else if (k === 's') send({ cmd: 'skip' });
  else if (k === 'l') swapSide();
  else if (k === 'arrowleft' || k === 'arrowright') { e.preventDefault(); steer(k === 'arrowleft' ? -1 : 1); }
  else if (k === 'v') toggleStreet();
  else if (k === 'f') $('#street').classList.toggle('big');
  else if (k === 'm') toggleSound();
  else if (k === 'd') rideDevices.toggle();
  sound.start(); rideAssist.cues.prime();   // any key counts as the user gesture audio needs
});

function showSummary(m) {
  const s = m.summary || {};
  if (app.spectating) return;   // not ours
  if (!app.riding && $('#hud').classList.contains('hidden')) return;   // no ride on this page
  clearTimeout(sendEnd.t);
  app.riding = false; app.autoStarted = false;
  syncWakeLock();
  sound.update(0, 0, false);
  $('#hud').classList.add('hidden');
  for (const id of ['#end-dialog', '#pacer-dialog']) $(id).classList.add('hidden');   // the ride ended while one was open
  dismissAsk();
  $('#summary').classList.remove('hidden');
  $('#summary').innerHTML = `<div class="box wide"><h2>${s.race ? t('summary.race_complete') : t('summary.ride_complete')}</h2><div>${esc(s.route_name)}${lapsDone(s)}${s.workout ? ` · ${esc(s.workout)}` : ''}</div>
    ${race.summaryBlock(s)}
    ${track.summaryBlock(s)}
    ${pacers.summaryBlock(s)}
    ${training.summaryBlock(s, m.activity_id)}
    ${motivation.summaryBlock(s, m.activity_id)}
    ${statsGrid(s)}
    ${rideAssist.summaryBlock(s)}
    ${zonesBlock(s)}
    ${segmentTable(s.segments, s.route_id)}
    ${intervalTable(m.intervals, s.execution)}
    <div class="row">${m.activity_id ? `<span class="hint">${t('summary.saved')}</span><a class="primary upload" href="/api/activities/${m.activity_id}.tcx">${t('activity.download_tcx')}</a> <button id="sum-detail">${t('summary.charts')}</button> ${uploadButtons(m.activity_id, s)}
      <button id="sum-del" class="danger">${t('common.delete')}</button>`
      : `<p class="hint">${t(m.not_saved ? 'summary.not_saved' : 'summary.nothing')}</p>`}
    <button id="sum-close">${t('summary.back')}</button></div></div>`;
  onlineUploads();
  planColumn($('#summary'), s);
  const backToMenu = leaveHud;
  // the charts open over the menu, so closing them doesn't leave an empty screen
  if (m.activity_id) $('#sum-detail').onclick = () => { backToMenu(); showActivity(m.activity_id); };
  if (m.activity_id) $('#sum-del').onclick = async () => { if (await deleteActivities([m.activity_id])) backToMenu(); };
  $('#sum-close').onclick = backToMenu;
}

// ----------------------------------------------------------- group ride --
// Riders on other computers who joined the same host; the server sends who is where.
const fmtGapM = (m) => `${m > 0 ? '+' : m < 0 ? '−' : ''}${fmt.distanceAuto(Math.abs(Math.round(m)))}`;
const myKit = () => (app.look ? app.look.jersey.colors[0] : '#ff6a13');
const kitDot = (id, look) => `<i style="background:${app.group && id === app.group.rider_id ? myKit() : look ? normalizeLook(look).jersey.colors[0] : groupKit(id)[0]}"></i>`;

function updateGroupPanel(s) {
  const el = $('#group-panel'), g = s.group || [];
  el.classList.toggle('hidden', !g.length);
  if (!g.length) return;
  const rows = g.map(r => ({ ...r, me: false }));
  rows.push({ id: 'me', name: (app.group && app.group.name) || t('group.you'), gap_m: 0, wkg: s.wkg, me: true });
  rows.sort((a, b) => b.gap_m - a.gap_m);
  // the riders nearest you, at most seven rows
  const i = rows.findIndex(r => r.me), from = Math.max(0, Math.min(i - 3, rows.length - 7));
  const draft = s.draft >= 3 ? `<div class="draft" title="${t('group.draft_title')}">${t('group.draft', { pct: s.draft })}</div>` : '';
  el.innerHTML = draft + rows.slice(from, from + 7).map(r => `<div class="gr${r.me ? ' me' : ''}">
    ${r.me ? `<i style="background:${myKit()}"></i>` : kitDot(r.id, r.look)}
    <span class="n">${esc(r.name)}${motivation.badge(r.me ? app.look : r.look)}</span>
    <span class="g ${r.gap_m > 0 ? 'ahead' : r.gap_m < 0 ? 'behind' : ''}">${r.me ? '' : fmtGapM(r.gap_m)}</span>
    <span class="w">${fmt.num(r.wkg || 0, 1)} W/kg</span>${r.me ? '<span class="cheer-gap"></span>'
      : `<button class="cheer" data-cheer="${esc(r.id)}" title="${esc(t('group.cheer_title', { name: r.name }))}">${THUMB}</button>`}</div>`).join('');
  cheersFor(g);
}

// a thumbs-up, drawn (not every system has an emoji font)
const THUMB = '<svg viewBox="0 0 24 24" width="1em" height="1em" fill="currentColor" aria-hidden="true"><path d="M2 10h4v11H2zM8 21h9.2a2 2 0 0 0 2-1.6l1.6-7A2 2 0 0 0 18.8 10H14l.9-4.3A2 2 0 0 0 13 3.4L8 10z"/></svg>';

// Thumbs-up from the others: a rider's count moving on, aimed at us, shows once (what they
// had given before we saw them is not news).
function cheersFor(riders) {
  const me = app.group && app.group.rider_id, seen = app.cheersSeen ??= {};
  if (!me) return;
  for (const r of riders) {
    const c = r.cheer, n = c && c.to === me ? c.n : 0, was = seen[r.id];
    seen[r.id] = Math.max(was || 0, n);
    if (was !== undefined && n > was) toast(t('group.cheered_you', { name: r.name }));
  }
}

// the thumbs-up beside another rider (pointerdown: the panel is redrawn several times a second)
$('#group-panel').addEventListener('pointerdown', async (e) => {
  const b = e.target.closest('button.cheer'); if (!b) return;
  const id = b.dataset.cheer, now = Date.now(), last = app.cheerAt ??= {};
  if (now - (last[id] || 0) < 3000) return;
  last[id] = now;
  const r = (app.last && (app.last.group || []).find(x => x.id === id)) || {};
  try {
    const res = await fetch('/api/group/cheer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ to: id }) });
    if (res.ok) toast(t('group.cheered', { name: r.name || t('group.rider') }), 1800);
  } catch { /* offline: nothing to say */ }
});

async function refreshGroup() {
  try { app.group = await (await fetch('/api/group')).json(); } catch { return; }
  $('#g-name').value = app.group.name || '';
  if (!$('#g-addr').value) $('#g-addr').value = app.group.join_host || '';
  if (!$('#g-relay').value) $('#g-relay').value = app.group.relay || '';
  renderGroup();
}

function renderGroup() {
  const g = app.group; if (!g) return;
  const others = g.riders.filter(r => r.id !== g.rider_id);
  $('#group-count').textContent = others.length ? String(others.length) : '';
  const online = g.joined && g.joined.online_code;
  $('#g-host').innerHTML = online
    ? `<h3>${t('group.online.title')}</h3><p>${t('group.online.join_with', { relay: `<b>${esc(g.joined.host.replace(/^https?:\/\//, ''))}</b>`,
       code: `<span class="big-code">${esc(online)}</span>` })}</p>`
    : g.hosting
    ? `<h3>${t('group.host.title')}</h3><p>${t('group.host.join_with', { addresses: `<b>${g.addresses.map(esc).join(`</b> ${t('group.host.or')} <b>`) || t('group.host.this_computer')}</b>`,
       code: `<span class="big-code">${esc(g.code)}</span>` })}</p>`
    : g.joined ? '' : `<p class="hint">${t('group.host.how')}</p>`;
  $('#g-online').classList.toggle('hidden', !!g.joined);
  $('#g-host').classList.toggle('hidden', !$('#g-host').innerHTML);
  const j = g.joined;
  $('#g-leave').classList.toggle('hidden', !j);
  $('#g-status').textContent = !j ? '' : j.status === 'connected' ? t('group.status.joined', { host: j.host }) :
    j.status === 'connecting' ? t('group.status.connecting', { host: j.host }) : `${j.host}: ${j.error || j.status}`;
  const el = $('#g-riders');
  if (!g.riders.length) { el.innerHTML = `<p class="hint">${t('group.nobody')}</p>`; return; }
  el.innerHTML = g.riders.map(r => {
    const me = r.id === g.rider_id;
    const where = r.route_id && r.state !== 'menu'
      ? `${esc(r.route_name)} · ${fmt.distance(r.distance)} · ${r.power} W${r.state === 'paused' ? ' · ' + t('group.paused') : ''}`
      : t('group.in_menu');
    const join = !me && r.route_id && r.state !== 'menu' && r.state !== 'finished'
      ? `<button data-ride-with="${esc(r.id)}">${t('group.ride_with', { name: esc(r.name) })}</button>` : '';
    return `<div class="gr">${kitDot(r.id, r.look)}<span class="n">${esc(r.name)}${motivation.badge(me ? app.look : r.look)}${me ? ' ' + t('group.you_tag') : ''}</span><span class="s">${where}</span>${join}</div>`;
  }).join('');
}

$('#g-riders').addEventListener('click', async (e) => {
  const b = e.target.closest('[data-ride-with]'); if (!b) return;
  const r = app.group.riders.find(x => x.id === b.dataset.rideWith); if (!r) return;
  b.disabled = true;
  const res = await fetch('/api/group/route', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ route_id: r.route_id, route_hash: r.route_hash || null }) });
  b.disabled = false;
  const meta = await res.json().catch(() => ({}));
  if (!res.ok) { toast(errorText(meta, t('group.route_failed'))); return; }
  await loadRoutes();
  repeatPrefs.p2p = r.out_and_back ? 'oab1' : 'once'; saveRepeatPrefs();   // their road, their way
  await selectRoute(meta.id || r.route_id);   // ours, or a group copy of their road
  toast(t('group.route_selected', { route: r.route_name, name: r.name }), 5000);
});
$('#g-name').onchange = async () => {
  await fetch('/api/group/name', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: $('#g-name').value }) });
  refreshGroup();
};
$('#g-join').onclick = async () => {
  const res = await fetch('/api/group/join', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ host: $('#g-addr').value, code: $('#g-code').value, name: $('#g-name').value }) });
  const j = await res.json();
  if (!res.ok) { toast(errorText(j, t('group.join_failed'))); return; }
  app.group = j; renderGroup();
};
$('#g-start-online').onclick = async () => {
  const res = await fetch('/api/group/online', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ relay: $('#g-relay').value, name: $('#g-name').value }) });
  const j = await res.json();
  if (!res.ok) { toast(errorText(j, t('group.start_failed'))); return; }
  app.group = j; renderGroup();
};
$('#g-leave').onclick = async () => { app.group = await (await fetch('/api/group', { method: 'DELETE' })).json(); renderGroup(); };

// ------------------------------------------------------------------ boot --
{ // back from Strava's sign-in page
  const st = new URLSearchParams(location.search).get('strava');
  if (st) {
    toast(['connected', 'denied', 'noscope', 'failed'].includes(st) ? t(`settings.strava.return.${st}`) : st, 6000);
    history.replaceState(null, '', '/');
  }
  const ac = new URLSearchParams(location.search).get('account');      // back from the accounts site
  if (ac) {
    toast(['connected', 'denied', 'failed'].includes(ac) ? t(`settings.account.return.${ac}`) : ac, 6000);
    history.replaceState(null, '', '/');
  }
}
world.onProgress = (n) => $('#loading').classList.toggle('hidden', n === 0);
// water and beaches drawn from Overture's base map: credit it
world.onOverture = () => { if (!attribution.overture) { attribution.overture = true; showAttribution(); } };
const tileInfo = fetch('/api/tiles').then(r => r.json()).then(tiles => {
  setImageryKind(tiles.imagery?.kind, Number(tiles.imagery?.max_zoom));
  attribution.tiles = Object.values(tiles).map(s => s.attribution).join(' · ');
  showAttribution();
}).catch(() => {});
const pacers = initPacers({ world, send, toast, app });
const training = initTraining({ app, toast, esc, fmtTime, startRide, showActivity, drawWorkout });
const motivation = initMotivation({ app, toast, esc });   // goals & achievements
const race = initRace({ world, send, toast, app, enterHud, leaveHud, drawHudProfile, drawMinimap, hudScale, loadRoutes, selectRoute,
  outAndBack, fmtTime });
const track = initTrack({ world, send, toast, app, enterHud, esc, hudScale });   // Track tab, velodrome rides
const builder = initBuilder({ toast, loadRoutes, selectRoute, app });   // Build a route, Import from link, Famous climbs
const companion = initCompanionSettings({ toast });   // Rider tab → Phone companion (pairing, phones)
const backups = initBackupSettings({ toast });        // Rider tab → Backup & restore
// handy for debugging from the console; simbici.mockRace() watches a fake race on the selected route
localRiders = initRiders({ app, toast, esc });   // who is riding on this computer
handlebar = initHandlebar({ app, send, online: () => ws?.readyState === 1, t, openModal, closers: CLOSERS });
handlebar.connected();
window.simbici = { world, app, askOptions, handlebar, sound, track, wakeLock, rideAssist, milestones, showClimbMilestone, race, pacers, builder, workoutEditor, motivation, companion, backups, mockRace: (o) => race.mockRace(o) };
// A new language: everything drawn from JS draws again (static HTML is done by i18n.js).
// The HUD catches up on its next update.
onLanguageChange(() => {
  renderRoutes(); renderWorkouts(); renderDevices(); updateSelection(); renderGroup();
  showClimbSigns(app.rideRoute || app.route);    // the signs' words and units
  if (app.lastScan && !$('#btn-scan').disabled) renderScan(app.lastScan);
  loadSettings(); loadActivities();
});
connectWs();
localRiders.start();
// A request can fail while the page is still loading everything (a busy computer, a slow
// tablet): each load tries again a few times, or the rest of the page never starts.
const boot = (load, n = 5) => load().catch((e) => {
  if (n <= 1) throw e;
  return new Promise((ok) => setTimeout(ok, 2000)).then(() => boot(load, n - 1));
});
await Promise.all([boot(loadRoutes), boot(loadWorkouts), boot(loadSettings), boot(refreshGroup), tileInfo]);
updateSelection();
if (app.routes.length) selectRoute(app.routes[0].id);
race.resume();   // reloaded during a race
$('#btn-tour').onclick = () => startTour();
// the first time simbici opens: the tour (not for someone who has ridden already, nor mid-ride)
// (app.tourState says where that got to: the smoke test prints it when the tour doesn't come)
app.tourState = 'off';
if (!tourSeen() && !app.riding && !app.spectating) {
  app.tourState = 'asking';
  // (a fetch can fail while the page is still loading everything else: try again a few times)
  const activities = (n = 5) => fetch('/api/activities').then(r => r.json())
    .catch(e => { if (n <= 1) throw e; app.tourState = `asking again: ${e && e.message}`; return new Promise(ok => setTimeout(ok, 2000)).then(() => activities(n - 1)); });
  activities().then(list => {
    if (Array.isArray(list) && list.length) { app.tourState = 'has rides'; return; }
    // a dialog open as the page starts (Who's riding?, a restore): the tour waits for it, 3 minutes at most
    let tries = 90;
    const go = () => {
      if (app.riding || app.spectating || tourSeen()) { app.tourState = 'not now'; return; }
      const m = openModal();
      if (m && --tries > 0) { app.tourState = `waiting for #${m.id || '?'}`; setTimeout(go, 2000); return; }
      if (m) { app.tourState = `gave up: #${m.id || '?'} stayed open`; return; }
      try { startTour(); app.tourState = 'started'; } catch (e) { app.tourState = `failed: ${e && e.message}`; }
    };
    go();
  }).catch((e) => { app.tourState = `failed: ${e && e.message}`; });
}
