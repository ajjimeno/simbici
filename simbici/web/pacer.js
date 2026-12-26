// Pacers (simbici/pacer.py): computer riders on your own ride holding a target for you to
// follow. The server simulates them (so a tablet screen shows the same); this module is the
// UI: the set-up dialog (menu and during a ride), the HUD panel with the live gaps and the
// ±5% buttons, the riders on the road with a name tag (target and gap), the dots on the
// minimap and the elevation profile, and the result in the ride summary.
//
// Keys while riding: P add a pacer, , and . the selected pacer 5% easier / harder, ; the
// next pacer. The set-up for the next ride is kept in localStorage['simbici.pacers'].
import * as THREE from 'three';
import { makeRider } from './rider.js';
import { t, fmt, onLanguageChange, unitInput, readUnitInput, unitSystem } from './i18n.js';

const MAX = 3;
const STORE = 'simbici.pacers';
const KITS = [['#ffd60a', '#1d3557'], ['#4cc9f0', '#222222'], ['#c77dff', '#ffffff']];
// label: t(`pacer.kind.${kind}`); unit: shown as is, t(`pacer.unit.${unitKey}`) or, for a quantity,
// fmt.unit(quantity) (the speed is typed in km/h or mph and kept in km/h)
const KINDS = {
  watts: { unit: 'W', def: 200, step: 5 },
  ftp: { unit: '%', def: 75, step: 1 },
  wkg: { unit: 'W/kg', def: 2.5, step: 0.1 },
  speed: { quantity: 'speed', def: 30, step: 0.5 },
  finish: { unitKey: 'hms', def: '1:00:00' },
  workout: { unit: '%', def: 100, step: 5 },
  profile: { unit: '% FTP', def: 100, step: 5 },
  activity: { unitKey: 'pct_speed', def: 100, step: 5 },
};
const unitOf = (kd) => kd.unitKey ? t(`pacer.unit.${kd.unitKey}`) : kd.quantity ? fmt.unit(kd.quantity) : kd.unit;
// the server labels a speed pacer in km/h ("30.0 km/h +5%"): shown in the chosen units
export const localSpeed = (s) => String(s ?? '').replace(/(\d+(?:\.\d+)?) km\/h/g, (_, v) => fmt.speed(Number(v), 1));
const COLOUR = /^#[0-9a-f]{6}$/i;
const esc = (t) => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const kit = (p, i = 0) => Array.isArray(p.kit) && p.kit.length === 2 && p.kit.every(c => COLOUR.test(c)) ? p.kit : KITS[i % KITS.length];

// "+12 s" while it is ahead of you, "−40 m" once you are ahead of it
export function gapText(p) {
  if (p.gap_m >= 0) {
    if (p.gap_s == null) return `+${fmt.distanceAuto(Math.round(p.gap_m))}`;
    const a = Math.max(0, Math.round(p.gap_s));
    return a >= 60 ? `+${Math.floor(a / 60)}:${String(a % 60).padStart(2, '0')}` : `+${a} s`;
  }
  const m = -p.gap_m;
  return `−${fmt.distanceAuto(Math.round(m))}`;
}

function loadSaved() {
  try {
    const v = JSON.parse(localStorage.getItem(STORE) || '{}');
    return { list: Array.isArray(v.list) ? v.list.slice(0, MAX) : [], draft: !!v.draft };
  } catch { return { list: [], draft: false }; }
}

// A name tag that is redrawn when its text changes (a few times a second at most).
function liveTag() {
  const c = document.createElement('canvas'); c.width = 320; c.height = 112;
  const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace;
  const tag = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
  tag.scale.set(3.0, 1.05, 1); tag.position.set(0, 2.75, 0); tag.renderOrder = 5;
  let key = '';
  tag.userData.draw = (name, target, gap, colour, ahead) => {
    const k = [name, target, gap, colour, ahead].join('|');
    if (k === key) return;
    key = k;
    const g = c.getContext('2d');
    g.clearRect(0, 0, c.width, c.height);
    g.fillStyle = 'rgba(15,18,24,.78)'; g.beginPath(); g.roundRect(8, 6, 304, 100, 16); g.fill();
    g.fillStyle = colour; g.fillRect(20, 20, 8, 72);
    g.textBaseline = 'middle'; g.textAlign = 'left';
    g.fillStyle = '#fff'; g.font = 'bold 30px system-ui, sans-serif'; g.fillText(name, 40, 34, 262);
    g.fillStyle = '#c9d3df'; g.font = '24px system-ui, sans-serif'; g.fillText(target, 40, 76, 150);
    g.textAlign = 'right'; g.font = 'bold 34px system-ui, sans-serif';
    g.fillStyle = ahead ? '#ff9b8f' : '#7be495'; g.fillText(gap, 300, 76, 120);
    tex.needsUpdate = true;
  };
  return tag;
}

export function initPacers({ world, send, toast, app }) {
  const $ = (s) => document.querySelector(s);
  let saved = loadSaved();
  let live = [];            // the last state's pacers
  let sel = 0;              // the pacer the keys adjust
  let profiles = null;      // from /api/pacers
  const objs = new Map();   // id -> { obj, tag, dist, target, speed, ... }
  const panel = $('#pacer-panel');

  // ------------------------------------------------------------ 3D --
  const view = {
    frame(dt) {
      if (!world.geo || !app.riding) return;
      let i = 0;
      for (const o of objs.values()) {
        o.dist += o.speed * dt + (o.target - o.dist) * Math.min(1, dt * 1.5);
        o.target += o.speed * dt;
        // beside your line, toward the middle of the road, one lane each
        const lane = world.lane - Math.sign(world.lane) * (0.8 + 0.7 * (o.slot ?? i));
        const g = world.placeRider(o.obj, o.dist, lane, 'dir', dt, o).grade;
        world.driveRider(o.obj, o.lod, dt, o.speed, o.speed > 0.5 && o.power > 15 ? 88 : 0, g, o.wkg);   // detail by distance
        o.tag.visible = o.obj.position.distanceToSquared(world.camera.position) > 9;
        i++;
      }
    },
  };
  world.extras.add(view);

  function drop(id) {
    const o = objs.get(id); if (!o) return;
    world.dropRider(o.obj);      // its tag is a child: disposed with it
    objs.delete(id);
  }

  function draw3d(list) {
    const seen = new Set();
    list.forEach((p, i) => {
      seen.add(p.id);
      let o = objs.get(p.id);
      if (!o) {
        const obj = makeRider({ detail: 'low' });
        const tag = liveTag(); obj.add(tag);
        world.scene.add(obj);
        o = { obj, tag, dist: p.distance, target: p.distance, speed: 0, kit: '', lod: {} };
        objs.set(p.id, o);
      }
      const k = kit(p, i);
      if (o.kit !== k.join()) { o.obj.userData.setKit(k[0], k[1]); o.kit = k.join(); }
      o.slot = i;
      o.speed = app.last && app.last.state === 'riding' ? p.speed_kmh / 3.6 : 0;
      o.power = p.power; o.wkg = p.wkg || 0;
      if (Math.abs(p.distance - o.dist) > 60) o.dist = p.distance;
      o.target = p.distance;
      o.obj.visible = Math.abs(p.gap_m) < 2000;
      o.tag.userData.draw(localSpeed(p.name), localSpeed(p.target), gapText(p), k[0], p.gap_m >= 0);
    });
    for (const id of [...objs.keys()]) if (!seen.has(id)) drop(id);
  }

  // ------------------------------------------------------------ HUD --
  function renderPanel() {
    panel.classList.toggle('hidden', !live.length);
    if (!live.length) return;
    sel = Math.min(sel, live.length - 1);
    panel.innerHTML = live.map((p, i) => {
      const k = kit(p, i);
      return `<div class="pc${i === sel ? ' sel' : ''}" data-id="${esc(p.id)}" data-i="${i}">
        <i style="background:${k[0]}"></i>
        <span class="n" title="${esc(localSpeed(p.name))}">${esc(localSpeed(p.name))}<small>${esc(localSpeed(p.target))}${p.mode === 'wait' ? ` · ${t('pacer.panel.waits')}` : ''}${p.draft ? ` · ${t('pacer.panel.draft')}` : ''}</small></span>
        <span class="g ${p.gap_m >= 0 ? 'behind' : 'ahead'}">${p.finish_s != null && p.gap_m >= 0 ? t('pacer.panel.done') : esc(gapText(p))}</span>
        <span class="w">${p.power} W</span>
        <button data-act="minus" title="${esc(t('pacer.panel.easier'))}">−</button><button data-act="plus" title="${esc(t('pacer.panel.harder'))}">+</button>
        <button data-act="remove" title="${esc(t('pacer.panel.remove'))}">✕</button></div>`;
    }).join('') + (live.length < MAX ? `<button class="pc-add" data-act="add" title="${esc(t('pacer.panel.add_title'))}">${t('pacer.panel.add')}</button>` : '');
  }
  panel.addEventListener('click', (e) => {
    const b = e.target.closest('button'); const row = e.target.closest('.pc');
    if (row) sel = Number(row.dataset.i);
    if (!b) { renderPanel(); return; }
    const id = row && row.dataset.id;
    if (b.dataset.act === 'minus') send({ cmd: 'pacer', op: 'adjust', id, delta: -0.05 });
    else if (b.dataset.act === 'plus') send({ cmd: 'pacer', op: 'adjust', id, delta: 0.05 });
    else if (b.dataset.act === 'remove') send({ cmd: 'pacer', op: 'remove', id });
    else if (b.dataset.act === 'add') openDialog(true);
  });

  window.addEventListener('keydown', (e) => {
    if (!app.riding || app.racing || ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
    if (!$('#pacer-dialog').classList.contains('hidden')) return;
    const k = e.key.toLowerCase();
    if (k === 'p') openDialog(true);
    else if (!live.length) return;
    else if (k === ',' || k === '.') send({ cmd: 'pacer', op: 'adjust', id: live[Math.min(sel, live.length - 1)].id, delta: k === ',' ? -0.05 : 0.05 });
    else if (k === ';') { sel = (sel + 1) % live.length; renderPanel(); }
  });

  // --------------------------------------------------------- dialog --
  const dlg = $('#pacer-dialog');
  let duringRide = false;

  async function options() {
    if (!profiles) {
      try { profiles = (await (await fetch('/api/pacers')).json()).profiles || []; } catch { profiles = []; }
    }
    let rides = [];
    const r = app.rideRoute || app.route;
    const rid = r ? String(r.id).replace(/:oab$/, '').replace(/:part:.*$/, '') : app.routeId;   // (the part: in the query)
    // the ride's Repeat choice (app.js): during a ride the one it started with
    const c = (app.riding && app.rideChoice) || app.repeatChoice();
    if (rid) {
      try { rides = await (await fetch(`/api/ghosts?${app.ghostQuery(rid, c)}`)).json(); } catch { rides = []; }
    }
    return { profiles, rides: Array.isArray(rides) ? rides : [] };
  }

  function rowHtml(p, i, opt) {
    const kd = KINDS[p.kind] || KINDS.watts, k = kit(p, i);
    const kinds = Object.keys(KINDS).map(v => `<option value="${v}"${v === p.kind ? ' selected' : ''}>${t(`pacer.kind.${v}`)}</option>`).join('');
    let extra = '';
    if (p.kind === 'finish') extra = `<select data-f="power"><option value="constant">${t('pacer.dialog.constant')}</option>
      <option value="variable"${p.power === 'variable' ? ' selected' : ''}>${t('pacer.dialog.variable')}</option></select>`;
    if (p.kind === 'profile') extra = opt.profiles.length
      ? `<select data-f="ref">${opt.profiles.map(x => `<option value="${esc(x.id)}"${x.id === p.ref ? ' selected' : ''}>${esc(x.name)} · ${fmt.dec(x.wkg, 2)} W/kg${x.is_bot ? ` ${t('pacer.dialog.bot')}` : ''}</option>`).join('')}</select>`
      : `<span class="hint">${t('pacer.dialog.no_profiles')}</span>`;
    if (p.kind === 'activity') extra = `<select data-f="ref"><option value="best">${t('pacer.dialog.my_best')}</option>${opt.rides.map(x =>
      `<option value="${esc(x.id)}"${x.id === p.ref ? ' selected' : ''}>${app.ghostLabel(x)}</option>`).join('')}</select>`;
    return `<div class="pc-row" data-i="${i}">
      <input data-f="name" maxlength="24" placeholder="${esc(t('pacer.dialog.name_placeholder'))}" value="${esc(p.name || '')}">
      <select data-f="kind">${kinds}</select>
      <label class="v"><input data-f="value" ${p.kind === 'finish' ? 'type="text" inputmode="numeric"' : `type="number" step="${kd.step}"`} value="${esc(kd.quantity ? unitInput(kd.quantity, p.value ?? kd.def, 1) : p.value ?? kd.def)}" data-sys="${unitSystem()}"> <small>${unitOf(kd)}</small></label>
      ${extra}
      <select data-f="mode" title="${esc(t('pacer.dialog.mode_title'))}">
        <option value="strict">${t('pacer.dialog.strict')}</option><option value="wait"${p.mode === 'wait' ? ' selected' : ''}>${t('pacer.dialog.waits')}</option></select>
      <label class="v${p.mode === 'wait' ? '' : ' hidden'}">${t('pacer.dialog.up_to')} <input data-f="wait_s" type="number" min="5" max="120" value="${esc(p.wait_s || 20)}"> <small>s</small></label>
      <span class="kit" title="${esc(t('pacer.dialog.kit'))}"><input type="color" data-f="kit0" value="${k[0]}"><input type="color" data-f="kit1" value="${k[1]}"></span>
      <button data-act="del" title="${esc(t('pacer.dialog.remove'))}">✕</button></div>`;
  }

  let draft = [];   // the rows being edited
  let drawing = false;   // the rows on screen are not the draft's yet: a press would hit another one
  async function renderDialog() {
    drawing = true;
    const opt = await options().finally(() => { drawing = false; });
    const rows = draft.map((p, i) => rowHtml(p, i, opt)).join('');
    dlg.innerHTML = `<div class="box wide pacer-box"><h2>${duringRide ? t('pacer.dialog.title_add') : t('pacer.dialog.title')}</h2>
      <p class="hint">${t('pacer.dialog.intro')}
        ${duringRide ? '' : t('pacer.dialog.up_to_max', { max: MAX })}</p>
      <div id="pc-rows">${rows || `<p class="hint">${t('pacer.dialog.none')}</p>`}</div>
      <div class="row">${!duringRide && draft.length < MAX ? `<button data-act="new">${t('pacer.dialog.add_row')}</button>` : ''}
        <label class="pc-draft"><input type="checkbox" id="pc-draft"${saved.draft ? ' checked' : ''}> ${t('pacer.dialog.draft')}</label>
        <span class="sep"></span>
        ${duringRide ? `<button data-act="cancel">${t('pacer.dialog.cancel')}</button><button class="primary" data-act="go">${t('pacer.dialog.add')}</button>`
          : `<button class="primary" data-act="done">${t('pacer.dialog.done')}</button>`}</div></div>`;
  }
  function readRows() {
    dlg.querySelectorAll('.pc-row').forEach(row => {
      const p = draft[Number(row.dataset.i)]; if (!p) return;
      for (const el of row.querySelectorAll('[data-f]')) {
        const f = el.dataset.f;
        if (f === 'kit0' || f === 'kit1') { p.kit = p.kit && p.kit.length === 2 ? [...p.kit] : [...KITS[0]]; p.kit[f === 'kit0' ? 0 : 1] = el.value; }
        else if (f === 'value' && KINDS[p.kind] && KINDS[p.kind].quantity) p.value = readUnitInput(KINDS[p.kind].quantity, el.value, Number(p.value), 1, el.dataset.sys);   // mph -> km/h
        else p[f] = el.value;
      }
    });
    saved.draft = !!(dlg.querySelector('#pc-draft') || {}).checked;
  }
  function spec(p) {
    const out = { kind: p.kind, name: (p.name || '').trim(), mode: p.mode || 'strict', wait_s: Number(p.wait_s) || 20,
      kit: kit(p), power: p.power || 'constant', draft: saved.draft };
    if (p.kind === 'profile' && !p.kitSet) delete out.kit;   // the server dresses it in that rider's kit
    out.value = p.kind === 'finish' ? String(p.value || KINDS.finish.def) : Number(p.value);
    if (p.kind === 'profile' || p.kind === 'activity') out.ref = p.ref || (p.kind === 'activity' ? 'best' : '');
    return out;
  }
  const newRow = (i) => ({ kind: 'watts', value: 200, mode: 'strict', wait_s: 20, kit: [...KITS[i % KITS.length]] });

  async function openDialog(ride = false) {
    duringRide = ride;
    if (ride && live.length >= MAX) { toast(t('pacer.toast.at_most', { count: MAX })); return; }
    draft = ride ? [newRow(live.length)] : saved.list.map(p => ({ ...p }));
    await renderDialog();
    if (ride && !app.riding) return;       // the ride ended meanwhile
    dlg.classList.remove('hidden');
  }
  function closeDialog() { dlg.classList.add('hidden'); dlg.innerHTML = ''; }
  function store() {
    saved.list = draft.slice(0, MAX);
    localStorage.setItem(STORE, JSON.stringify(saved));
    updateButton();
  }
  dlg.addEventListener('change', async (e) => {
    const f = e.target.dataset.f;
    readRows();
    const p = f && draft[Number(e.target.closest('.pc-row').dataset.i)];
    if (f === 'kit0' || f === 'kit1') p.kitSet = true;   // chosen colours win over a profile's kit
    if (f === 'kind') {   // a new kind: its default value
      p.value = KINDS[p.kind].def; p.ref = '';
      if (p.kind === 'profile' && profiles && profiles.length) p.ref = profiles[0].id;
    }
    // a rider profile pacer wears that rider's kit unless you picked colours
    const prof = p && p.kind === 'profile' && !p.kitSet && (profiles || []).find(x => x.id === p.ref);
    if (prof && (f === 'kind' || f === 'ref') && Array.isArray(prof.kit) && prof.kit.every(c => COLOUR.test(c))) {
      p.kit = [...prof.kit];
      if (f === 'ref') await renderDialog();
    }
    if (f === 'kind' || f === 'mode') await renderDialog();
  });
  dlg.addEventListener('click', async (e) => {
    if (e.target === dlg) { if (!duringRide) { readRows(); store(); } closeDialog(); return; }
    const b = e.target.closest('button'); if (!b || drawing) return;
    readRows();
    const act = b.dataset.act;
    if (act === 'new' && draft.length < MAX) { draft.push(newRow(draft.length)); await renderDialog(); }
    else if (act === 'del') {
      draft.splice(Number(b.closest('.pc-row').dataset.i), 1);
      if (duringRide) closeDialog(); else await renderDialog();
    } else if (act === 'done') { store(); closeDialog(); }
    else if (act === 'cancel') closeDialog();
    else if (act === 'go') { if (draft[0]) send({ cmd: 'pacer', op: 'add', spec: spec(draft[0]) }); closeDialog(); }
  });

  function updateButton() {
    const n = saved.list.length;
    $('#pacer-count').textContent = n ? String(n) : '';
    $('#btn-pacers').classList.toggle('on', n > 0);
  }
  $('#btn-pacers').onclick = () => openDialog(false);
  $('#btn-pacer-hud').onclick = () => openDialog(true);
  updateButton();

  // a new language: the panel and an open dialog draw again
  onLanguageChange(() => {
    renderPanel();
    if (!dlg.classList.contains('hidden')) { readRows(); renderDialog(); }
  });

  return {
    view,
    // the pacers to start the next ride with
    forStart: () => saved.list.map(spec),
    configure(list, drafting = false) { saved = { list: list.slice(0, MAX), draft: drafting }; localStorage.setItem(STORE, JSON.stringify(saved)); updateButton(); },
    enter(racing) {
      live = []; sel = 0; renderPanel();
      $('#btn-pacer-hud').classList.toggle('hidden', !!racing);
    },
    onState(s) {
      live = Array.isArray(s.pacers) ? s.pacers : [];
      draw3d(live);
      renderPanel();
    },
    leave() { live = []; renderPanel(); for (const id of [...objs.keys()]) drop(id); closeDialog(); },
    // minimap dots
    dots: () => live.map((p, i) => ({ d: p.distance, color: kit(p, i)[0], big: true })),
    // the same dots on the elevation profile: at(d) -> [x, y] (drawHudProfile), lap for loops
    drawOnProfile(canvas, at, lap) {
      if (!at || !live.length) return 0;
      const g = canvas.getContext('2d');
      live.forEach((p, i) => {
        const d = lap > 0 ? ((p.distance % lap) + lap) % lap : p.distance;
        const [x, y] = at(d);
        g.fillStyle = kit(p, i)[0]; g.strokeStyle = 'rgba(0,0,0,.7)'; g.lineWidth = 1.5;
        g.beginPath(); g.arc(x, y, 4.5, 0, 7); g.fill(); g.stroke();
      });
      return live.length;
    },
    summaryBlock(s) {
      const ps = Array.isArray(s.pacers) ? s.pacers : [];
      if (!ps.length) return '';
      const clock = (x) => { x = Math.round(Math.abs(x)); return `${Math.floor(x / 3600) ? Math.floor(x / 3600) + ':' : ''}${String(Math.floor(x % 3600 / 60)).padStart(Math.floor(x / 3600) ? 2 : 1, '0')}:${String(x % 60).padStart(2, '0')}`; };
      return `<h3>${t('pacer.dialog.title')}</h3><table class="iv pacer-res"><tr><th>${t('pacer.summary.pacer')}</th><th>${t('pacer.summary.target')}</th><th>${t('pacer.summary.at_end')}</th><th>${t('pacer.summary.you')}</th></tr>${ps.map(p =>
        `<tr><td>${esc(localSpeed(p.name))}</td><td>${esc(localSpeed(p.target))}</td><td>${p.finish_s != null ? clock(p.finish_s) : t(p.gap_m >= 0 ? 'pacer.summary.km_ahead' : 'pacer.summary.km_behind', { dist: fmt.distance(Math.abs(p.gap_m), 2) })}</td>
        <td class="${p.vs_s == null ? '' : p.vs_s > 0 ? 'behind' : 'ahead'}">${p.vs_s == null ? '--' : t(p.vs_s > 0 ? 'pacer.summary.slower' : 'pacer.summary.faster', { time: clock(p.vs_s) })}</td></tr>`).join('')}</table>`;
    },
  };
}
