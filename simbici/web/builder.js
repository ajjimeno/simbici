// Route builder (draw a route on a map), import from a link, and the famous-climb library.
// All three end in the server's normal route import (simbici/builder.py), so what they make
// rides like an imported GPX. Leaflet (vendor/leaflet, BSD-2-Clause) is loaded the first time
// the builder opens; map tiles come through the local server's tile cache like the 3D view's.
import { t, fmt, errorText, translateDom, onLanguageChange, unitSystem } from './i18n.js';
import { ask } from './ask.js';

const $ = (s, el = document) => el.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const R = 6371008.8;
const rad = (d) => d * Math.PI / 180;
export function haversine(a, b) {
  const p1 = rad(a[0]), p2 = rad(b[0]), dp = p2 - p1, dl = rad(b[1] - a[1]);
  const h = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}
// a straight leg with a point every 25 m (as routing.straight on the server), so the profile
// and the 3D road follow the terrain between two clicks
export function straightLeg(a, b, step = 25) {
  const n = Math.max(1, Math.ceil(haversine(a, b) / step)), out = [];
  for (let i = 0; i <= n; i++) out.push([a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n]);
  return out;
}
export const gradeColour = (g) => g > 8 ? '#d7263d' : g > 5 ? '#f46036' : g > 2 ? '#f6ae2d' : g > -2 ? '#7bc96f' : '#4ea8de';

// ---- waypoint edits: pure functions over [{lat, lon, mode}] (mode = how the leg INTO the point is drawn)
export const edits = {
  add: (w, p, mode) => [...w, { lat: p[0], lon: p[1], mode }],
  insert: (w, i, p) => [...w.slice(0, i), { lat: p[0], lon: p[1], mode: w[i] ? w[i].mode : 'road' }, ...w.slice(i)],
  move: (w, i, p) => w.map((x, j) => j === i ? { ...x, lat: p[0], lon: p[1] } : x),
  remove: (w, i) => w.filter((_, j) => j !== i),
  // the leg from new[k] to new[k+1] is the old leg the other way round: it keeps that leg's mode
  reverse: (w) => w.map((x, k, a) => ({ ...a[a.length - 1 - k], mode: k ? a[a.length - k].mode : 'road' })),
  // back the same way: each new leg repeats an outward leg backwards, in that leg's mode
  outAndBack: (w) => w.length < 2 ? w : [...w, ...w.slice(0, -1).reverse().map((x, k) => ({ ...x, mode: w[w.length - 1 - k].mode }))],
  closeLoop: (w, mode) => w.length < 2 ? w : [...w, { ...w[0], mode }],
};

async function postJSON(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  let j = {};
  try { j = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw new Error(errorText(j, `${r.status} ${r.statusText}`));
  return j;
}

let leafletP = null;
function loadLeaflet() {
  if (window.L) return Promise.resolve(window.L);
  return leafletP ||= new Promise((ok, fail) => {
    const css = document.createElement('link');
    css.rel = 'stylesheet'; css.href = '/static/vendor/leaflet/leaflet.css';
    document.head.append(css);
    const s = document.createElement('script');
    s.src = '/static/vendor/leaflet/leaflet.js';
    s.onload = () => ok(window.L);
    s.onerror = () => { leafletP = null; fail(new Error(t('builder.leaflet_failed'))); };
    document.head.append(s);
  });
}

export function initBuilder({ toast, loadRoutes, selectRoute, app }) {
  // ------------------------------------------------------------- Routes tab --
  const row = $('#tab-routes .row');
  row.insertAdjacentHTML('beforeend', `
    <button id="btn-build" data-i18n="builder.build" data-i18n-title="builder.build_title"></button>
    <button id="btn-link" data-i18n="builder.link.button" data-i18n-title="builder.link.button_title"></button>
    <button id="btn-climbs" data-i18n="builder.climbs.button" data-i18n-title="builder.climbs.button_title"></button>`);
  row.insertAdjacentHTML('afterend', `
    <form id="link-row" class="row hidden" autocomplete="off">
      <input id="link-url" type="url" data-i18n-placeholder="builder.link.url_placeholder" required>
      <input id="link-name" data-i18n-placeholder="builder.link.name_placeholder" maxlength="120">
      <button class="primary" id="link-go" data-i18n="builder.link.import"></button>
      <span class="hint" data-i18n="builder.link.hint"></span>
    </form>`);
  document.body.insertAdjacentHTML('beforeend', `
    <div id="builder" class="hidden">
      <div id="bd-map"></div>
      <aside class="bd-side">
        <h2 data-i18n="builder.title"></h2>
        <input id="bd-name" data-i18n-placeholder="builder.name_placeholder" maxlength="120">
        <div class="bd-stats"><div><b id="bd-dist">0.0</b> <span data-unit="distance">km</span></div><div><b id="bd-gain">0</b> <span data-unit="height">m</span> ↑</div><div><b id="bd-max">–</b> <span data-i18n="builder.max"></span></div></div>
        <canvas id="bd-profile"></canvas>
        <div id="bd-hover" class="hint">&nbsp;</div>
        <label class="bd-mode"><input type="checkbox" id="bd-roads" checked> <span data-i18n="builder.follow_roads"></span> <span class="hint" data-i18n="builder.follow_roads_off"></span></label>
        <div class="bd-tools">
          <button id="bd-undo" data-i18n="builder.undo" data-i18n-title="builder.undo_title"></button><button id="bd-redo" data-i18n="builder.redo" data-i18n-title="builder.redo_title"></button>
          <button id="bd-reverse" data-i18n="builder.reverse"></button><button id="bd-oab" data-i18n="builder.out_back" data-i18n-title="builder.out_back_title"></button>
          <button id="bd-loop" data-i18n="builder.loop" data-i18n-title="builder.loop_title"></button><button id="bd-fit" data-i18n="builder.fit"></button>
          <button id="bd-clear" data-i18n="builder.clear"></button>
        </div>
        <p class="hint" data-i18n="builder.help"></p>
        <div id="bd-status" class="hint"></div>
        <details id="bd-cfg"><summary class="hint" data-i18n="builder.cfg.title"></summary>
          <label class="hint"><span data-i18n="builder.cfg.url"></span> <input id="bd-url" data-i18n-placeholder="builder.cfg.url_placeholder"></label>
          <label class="hint"><span data-i18n="builder.cfg.profile"></span> <input id="bd-profile-name" placeholder="fastbike"></label>
          <button id="bd-cfg-save" data-i18n="builder.cfg.save"></button>
          <p class="hint" data-i18n-html="builder.cfg.hint"></p>
        </details>
        <div class="bd-actions"><button id="bd-close" data-i18n="builder.close"></button><button id="bd-save" class="primary" disabled data-i18n="builder.save"></button></div>
      </aside>
    </div>
    <div id="climbs-dialog" class="modal hidden"><div class="box wide">
      <h2 data-i18n="builder.climbs.title"></h2>
      <div class="row">
        <input id="cl-q" data-i18n-placeholder="builder.climbs.search" autocomplete="off">
        <select id="cl-country"><option value="" data-i18n="builder.climbs.all_countries"></option></select>
        <select id="cl-sort"><option value="country" data-i18n="builder.climbs.sort.country"></option><option value="name" data-i18n="builder.climbs.sort.name"></option>
          <option value="length" data-i18n="builder.climbs.sort.length"></option><option value="gain" data-i18n="builder.climbs.sort.gain"></option><option value="grade" data-i18n="builder.climbs.sort.grade"></option></select>
        <span class="sep"></span><button id="cl-close" data-i18n="builder.close"></button>
      </div>
      <div class="cl-wrap"><table class="climbs"><thead><tr><th data-i18n="builder.climbs.col.climb"></th><th data-i18n="builder.climbs.col.from"></th><th data-i18n="builder.climbs.col.country"></th><th data-i18n="builder.climbs.col.length"></th><th data-i18n="builder.climbs.col.gain"></th><th data-i18n="builder.climbs.col.avg"></th><th></th></tr></thead><tbody></tbody></table></div>
      <p class="hint" data-i18n="builder.climbs.hint"></p>
    </div></div>`);
  translateDom(row); translateDom($('#link-row')); translateDom($('#builder')); translateDom($('#climbs-dialog'));

  // ---------------------------------------------------------- import a link --
  $('#btn-link').onclick = () => { $('#link-row').classList.toggle('hidden'); $('#link-url').focus(); };
  $('#link-row').onsubmit = async (e) => {
    e.preventDefault();
    const url = $('#link-url').value.trim();
    if (!url) return;
    $('#link-go').disabled = true;
    toast(t('builder.link.importing'), 30000);
    try {
      const j = await postJSON('/api/routes/link', { url, name: $('#link-name').value.trim() });
      toast(t('builder.link.imported', { name: j.name, dist: fmt.distance(j.distance_m), gain: fmt.elevation(j.ascent_m) }));
      $('#link-url').value = ''; $('#link-name').value = '';
      $('#link-row').classList.add('hidden');
      await loadRoutes(); selectRoute(j.id);
    } catch (err) { toast(err.message, 9000); }
    finally { $('#link-go').disabled = false; }
  };

  // ----------------------------------------------------------- climb library --
  let climbs = [];
  const dlg = $('#climbs-dialog');
  async function loadClimbs() {
    climbs = await (await fetch('/api/climbs')).json();
    const countries = [...new Set(climbs.map(c => c.country))].sort();
    const sel = $('#cl-country'), cur = sel.value;
    sel.innerHTML = `<option value="" data-i18n="builder.climbs.all_countries">${t('builder.climbs.all_countries')}</option>` + countries.map(c => `<option>${esc(c)}</option>`).join('');
    sel.value = cur;
    renderClimbs();
  }
  function renderClimbs() {
    const q = $('#cl-q').value.trim().toLowerCase(), country = $('#cl-country').value, sort = $('#cl-sort').value;
    const by = { name: (a, b) => a.name.localeCompare(b.name), length: (a, b) => b.length_km - a.length_km,
      gain: (a, b) => b.gain_m - a.gain_m, grade: (a, b) => b.avg_grade - a.avg_grade,
      country: (a, b) => a.country.localeCompare(b.country) || a.name.localeCompare(b.name) }[sort];
    const list = climbs.filter(c => (!country || c.country === country)
      && (!q || `${c.name} ${c.from} ${c.country} ${c.region}`.toLowerCase().includes(q))).sort(by);
    $('#climbs-dialog tbody').innerHTML = list.map(c => `
      <tr data-id="${esc(c.id)}"><td><b>${esc(c.name)}</b></td><td>${esc(c.from)}</td><td>${esc(c.country)}<br><small class="hint">${esc(c.region)}</small></td>
        <td>${fmt.distance(c.length_km * 1000)}</td><td>${fmt.elevation(c.gain_m)}</td><td>${fmt.num(c.avg_grade, 1)}%</td>
        <td>${c.route_id ? `<button data-act="pick">${t('builder.climbs.select')}</button>` : `<button class="primary" data-act="add">${t('builder.climbs.add')}</button>`}</td></tr>`).join('')
      || `<tr><td colspan="7" class="hint">${t('builder.climbs.none')}</td></tr>`;
  }
  $('#btn-climbs').onclick = async () => { dlg.classList.remove('hidden'); try { await loadClimbs(); } catch { toast(t('builder.climbs.load_failed')); } };
  $('#cl-close').onclick = () => dlg.classList.add('hidden');
  dlg.onclick = (e) => { if (e.target === dlg) dlg.classList.add('hidden'); };
  $('#cl-q').oninput = renderClimbs; $('#cl-country').onchange = renderClimbs; $('#cl-sort').onchange = renderClimbs;
  $('#climbs-dialog tbody').onclick = async (e) => {
    const b = e.target.closest('button'); if (!b) return;
    const c = climbs.find(x => x.id === b.closest('tr').dataset.id); if (!c) return;
    if (b.dataset.act === 'pick') { dlg.classList.add('hidden'); selectRoute(c.route_id); return; }
    b.disabled = true; b.textContent = t('builder.climbs.adding');
    toast(t('builder.climbs.building', { name: c.name, from: c.from }), 30000);
    try {
      const j = await postJSON(`/api/climbs/${encodeURIComponent(c.id)}`, {});
      toast(t('builder.climbs.added', { name: j.name, dist: fmt.distance(j.distance_m), gain: fmt.elevation(j.ascent_m) }));
      await loadRoutes(); selectRoute(j.id); loadClimbs();
    } catch (err) { toast(err.message, 9000); b.disabled = false; b.textContent = t('builder.climbs.add'); }
  };

  // ------------------------------------------------------------------ builder --
  const st = { wps: [], undo: [], redo: [], mode: 'road', track: [], preview: null, saved: true };
  const legCache = new Map();   // "mode|a|b" -> Promise<{points, mode, error}>
  let L, map, markers, legLayer, gradLayer, hoverMark, version = 0, previewTimer = 0, previewN = 0, info = null;

  const key = (p) => `${p.lat.toFixed(6)},${p.lon.toFixed(6)}`;
  function leg(a, b, mode) {
    if (mode === 'straight') return Promise.resolve({ points: straightLeg([a.lat, a.lon], [b.lat, b.lon]), mode });
    const k = `${mode}|${key(a)}|${key(b)}`;
    if (!legCache.has(k)) {
      legCache.set(k, postJSON('/api/builder/leg', { from: [a.lat, a.lon], to: [b.lat, b.lon], mode })
        .then(j => ({ points: j.points, mode: j.mode, error: null }))
        .catch(err => ({ points: straightLeg([a.lat, a.lon], [b.lat, b.lon]), mode: 'straight', error: err.message })));
    }
    return legCache.get(k);
  }

  function commit(next) {
    st.undo.push(st.wps); if (st.undo.length > 200) st.undo.shift();
    st.redo = []; st.wps = next; st.saved = false;
    refresh();
  }
  function undo() { if (!st.undo.length) return; st.redo.push(st.wps); st.wps = st.undo.pop(); st.saved = false; refresh(); }
  function redo() { if (!st.redo.length) return; st.undo.push(st.wps); st.wps = st.redo.pop(); st.saved = false; refresh(); }

  function icon(i, n) {
    const cls = i === 0 ? 'start' : i === n - 1 ? 'end' : '';
    return L.divIcon({ className: `bd-pt ${cls}`, html: `<span>${i === 0 ? 'S' : i === n - 1 ? 'F' : i}</span>`, iconSize: [22, 22], iconAnchor: [11, 11] });
  }
  function drawMarkers() {
    markers.clearLayers();
    const n = st.wps.length;
    st.wps.forEach((w, i) => {
      const m = L.marker([w.lat, w.lon], { icon: icon(i, n), draggable: true, keyboard: false, zIndexOffset: i === 0 ? 1000 : 0 });
      m.on('dragend', () => { const p = m.getLatLng(); commit(edits.move(st.wps, i, [p.lat, p.lng])); });
      m.on('contextmenu', (e) => { L.DomEvent.preventDefault(e.originalEvent || e); commit(edits.remove(st.wps, i)); });
      m.on('click', (e) => L.DomEvent.stopPropagation(e));
      markers.addLayer(m);
    });
  }

  async function refresh() {
    const v = ++version;
    drawMarkers();
    $('#bd-undo').disabled = !st.undo.length; $('#bd-redo').disabled = !st.redo.length;
    const w = st.wps, n = w.length;
    legLayer.clearLayers();
    for (let i = 0; i < n - 1; i++) {   // dashed until the road comes back
      legLayer.addLayer(L.polyline([[w[i].lat, w[i].lon], [w[i + 1].lat, w[i + 1].lon]], { color: '#fff', weight: 3, opacity: .7, dashArray: '6 8', interactive: false }));
    }
    const legs = await Promise.all(w.slice(1).map((b, i) => leg(w[i], b, b.mode)));
    if (v !== version) return;
    legLayer.clearLayers();
    legs.forEach((g, i) => {
      const line = L.polyline(g.points, { color: g.mode === 'straight' ? '#9ad0ff' : '#ffffff', weight: 9, opacity: .45, className: 'bd-leg', bubblingMouseEvents: false });
      line.on('click', (e) => { L.DomEvent.stopPropagation(e); commit(edits.insert(st.wps, i + 1, [e.latlng.lat, e.latlng.lng])); });
      legLayer.addLayer(line);
    });
    st.track = [];
    legs.forEach((g) => { for (const p of (st.track.length ? g.points.slice(1) : g.points)) st.track.push(p); });
    const errs = [...new Set(legs.map(g => g.error).filter(Boolean))];
    $('#bd-status').textContent = errs.length ? t('builder.routing_failed', { count: legs.filter(g => g.error).length, error: errs[0] }) : '';
    let d = 0;
    for (let i = 1; i < st.track.length; i++) d += haversine(st.track[i - 1], st.track[i]);
    $('#bd-dist').textContent = fmt.value('distance', d, 1);
    $('#bd-save').disabled = st.track.length < 2 || d < 50;
    clearTimeout(previewTimer);
    gradLayer.clearLayers();
    if (st.track.length < 2) { st.preview = null; $('#bd-gain').textContent = '0'; $('#bd-max').textContent = '–'; drawProfile(); return; }
    $('#bd-gain').textContent = '…';
    previewTimer = setTimeout(loadPreview, 350);
  }

  async function loadPreview() {
    const n = ++previewN, track = st.track;
    try {
      const p = await postJSON('/api/builder/preview', { track });
      if (n !== previewN || track !== st.track) return;
      st.preview = p;
      p.grades = grades(p.points);
      $('#bd-dist').textContent = fmt.value('distance', p.distance_m, 1);
      $('#bd-gain').textContent = p.has_elevation ? fmt.value('height', p.ascent_m) : '?';
      $('#bd-max').textContent = p.has_elevation ? `${Math.max(0, ...p.grades).toFixed(0)}%` : '–';
      if (!p.has_elevation) $('#bd-status').textContent = t('builder.no_elevation');
      drawGradient(p); drawProfile();
    } catch (err) { if (n === previewN) $('#bd-status').textContent = err.message; }
  }
  // grade at each point over ~100 m, like the route cards' profiles
  function grades(pts) {
    const n = pts.length, D = pts.map(p => p[3]), out = [];
    const k = Math.max(1, Math.round(50 / Math.max(1, D[n - 1] / n)));
    for (let i = 0; i < n; i++) {
      const a = Math.max(0, i - k), b = Math.min(n - 1, i + k);
      out.push(D[b] > D[a] ? (pts[b][2] - pts[a][2]) / (D[b] - D[a]) * 100 : 0);
    }
    return out;
  }
  function drawGradient(p) {
    gradLayer.clearLayers();
    if (!p.has_elevation) return;
    let run = [p.points[0]], col = gradeColour(p.grades[0]);
    const flush = () => { if (run.length > 1) gradLayer.addLayer(L.polyline(run.map(q => [q[0], q[1]]), { color: col, weight: 4, opacity: .95, interactive: false })); };
    for (let i = 1; i < p.points.length; i++) {
      const c = gradeColour(p.grades[i]);
      run.push(p.points[i]);
      if (c !== col) { flush(); run = [p.points[i]]; col = c; }
    }
    flush();
  }
  function drawProfile(hover = -1) {
    const cv = $('#bd-profile'), dpr = window.devicePixelRatio || 1;
    const W = cv.clientWidth || 300, H = cv.clientHeight || 120;
    cv.width = W * dpr; cv.height = H * dpr;
    const g = cv.getContext('2d'); g.scale(dpr, dpr);
    const p = st.preview;
    if (!p || p.points.length < 2) return;
    const pts = p.points, eles = pts.map(q => q[2]), L_ = pts[pts.length - 1][3] || 1;
    const lo = Math.min(...eles), hi = Math.max(...eles), span = Math.max(30, hi - lo);
    const x = (d) => 4 + (W - 8) * d / L_, y = (e) => H - 14 - (H - 22) * (e - lo) / span;
    for (let i = 1; i < pts.length; i++) {
      g.fillStyle = gradeColour(p.grades[i]);
      g.beginPath(); g.moveTo(x(pts[i - 1][3]), H - 14); g.lineTo(x(pts[i - 1][3]), y(eles[i - 1])); g.lineTo(x(pts[i][3]), y(eles[i])); g.lineTo(x(pts[i][3]), H - 14); g.fill();
    }
    g.fillStyle = 'rgba(255,255,255,.7)'; g.font = '10px system-ui';
    g.fillText(fmt.elevation(hi), 6, 10); g.fillText(fmt.elevation(lo), 6, H - 3);
    g.textAlign = 'right'; g.fillText(fmt.distance(L_), W - 4, H - 3);
    if (hover >= 0) {
      g.strokeStyle = '#fff'; g.beginPath(); g.moveTo(x(pts[hover][3]), 0); g.lineTo(x(pts[hover][3]), H - 14); g.stroke();
    }
  }
  function onProfileHover(e) {
    const p = st.preview; if (!p || p.points.length < 2) return;
    const cv = $('#bd-profile'), r = cv.getBoundingClientRect();
    const d = Math.max(0, Math.min(1, (e.clientX - r.left - 4) / (r.width - 8))) * p.points[p.points.length - 1][3];
    let i = p.points.findIndex(q => q[3] >= d); if (i < 0) i = p.points.length - 1;
    const q = p.points[i];
    drawProfile(i);
    hoverMark.setLatLng([q[0], q[1]]).addTo(map);
    $('#bd-hover').textContent = `${fmt.distance(q[3], 2)} · ${fmt.elevation(q[2])} · ${fmt.num(p.grades[i], 1)}%`;
  }

  // the map's scale bar in the chosen units
  let scaleCtl = null;
  function setScale() {
    if (!map) return;
    if (scaleCtl) scaleCtl.remove();
    const imperial = unitSystem() === 'imperial';
    scaleCtl = L.control.scale({ position: 'bottomleft', metric: !imperial, imperial }).addTo(map);
  }

  async function ensureMap() {
    if (map) return;
    L = await loadLeaflet();
    info = await (await fetch('/api/builder/info')).json();
    map = L.map('bd-map', { zoomControl: true, doubleClickZoom: false, attributionControl: true, maxZoom: 18 });
    map.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
    const layers = {};
    for (const l of info.layers) {
      layers[l.name] = L.tileLayer(`/tiles/${l.kind}/{z}/{x}/{y}`, { maxNativeZoom: l.max_zoom, maxZoom: 18, attribution: esc(l.attribution) });
    }
    const pick = localStorage.getItem('simbici.builder.layer');
    (layers[pick] || Object.values(layers)[0]).addTo(map);
    L.control.layers(layers, null, { position: 'topright' }).addTo(map);
    map.on('baselayerchange', (e) => localStorage.setItem('simbici.builder.layer', e.name));
    setScale();
    legLayer = L.layerGroup().addTo(map);
    gradLayer = L.layerGroup().addTo(map);
    markers = L.layerGroup().addTo(map);
    hoverMark = L.circleMarker([0, 0], { radius: 7, color: '#fff', weight: 2, fillColor: '#ff6a13', fillOpacity: 1, interactive: false });
    map.on('click', (e) => commit(edits.add(st.wps, [e.latlng.lat, e.latlng.lng], st.mode)));
    map.on('moveend', () => {
      const c = map.getCenter();
      if (viewKey()) localStorage.setItem(viewKey(), JSON.stringify([c.lat, c.lng, map.getZoom()]));
    });
    $('#bd-profile').addEventListener('mousemove', onProfileHover);
    $('#bd-profile').addEventListener('mouseleave', () => { hoverMark.remove(); drawProfile(); $('#bd-hover').innerHTML = '&nbsp;'; });
  }

  // the last map view, kept per local rider (python -m simbici.riders); never a guest's
  function viewKey() {
    const r = info && info.rider;
    return r === 'guest' ? null : r ? `simbici.builder.view.${r}` : 'simbici.builder.view';
  }

  function startView() {
    const r = app && app.route;
    if (r && r.points && r.points.length) {
      return map.fitBounds(L.latLngBounds(r.points.map(p => [p[0], p[1]])).pad(0.2));
    }
    try {
      const v = viewKey() && JSON.parse(localStorage.getItem(viewKey()));
      if (Array.isArray(v) && v.length === 3) return map.setView([v[0], v[1]], v[2]);
    } catch { /* first time */ }
    map.setView([45.5, 6.5], 7);   // the Alps
  }

  async function open() {
    $('#builder').classList.remove('hidden');
    try { await ensureMap(); } catch (err) { toast(err.message); close(true); return; }
    map.invalidateSize();
    if (!st.wps.length) startView();
    const s = await (await fetch('/api/settings')).json();
    $('#bd-url').value = s.routing_url || ''; $('#bd-profile-name').value = s.routing_profile || '';
    if (!(s.routing_url || '').trim()) { $('#bd-roads').checked = false; st.mode = 'straight'; }
    refresh();
  }
  async function close(force = false) {
    if (!force && !st.saved && st.wps.length > 1 && !await ask(t('builder.close_confirm'))) return;
    $('#builder').classList.add('hidden');
  }
  function clear() { if (st.wps.length) commit([]); $('#bd-name').value = ''; st.saved = true; }

  $('#btn-build').onclick = open;
  $('#bd-close').onclick = () => close();
  $('#bd-undo').onclick = undo; $('#bd-redo').onclick = redo;
  $('#bd-reverse').onclick = () => st.wps.length > 1 && commit(edits.reverse(st.wps));
  $('#bd-oab').onclick = () => st.wps.length > 1 && commit(edits.outAndBack(st.wps));
  $('#bd-loop').onclick = () => st.wps.length > 1 && commit(edits.closeLoop(st.wps, st.mode));
  $('#bd-clear').onclick = async () => { if (st.wps.length && await ask(t('builder.clear_confirm'))) commit([]); };
  $('#bd-fit').onclick = () => { if (st.track.length > 1) map.fitBounds(L.latLngBounds(st.track).pad(0.1)); };
  $('#bd-roads').onchange = (e) => { st.mode = e.target.checked ? 'road' : 'straight'; };
  $('#bd-cfg-save').onclick = async () => {
    const r = await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ routing_url: $('#bd-url').value.trim(), routing_profile: $('#bd-profile-name').value.trim() || 'fastbike' }) });
    if (!r.ok) { toast(t('builder.cfg.save_failed')); return; }
    legCache.clear(); toast(t('builder.cfg.saved')); refresh();
  };
  $('#bd-save').onclick = async () => {
    if (st.track.length < 2) return;
    const name = $('#bd-name').value.trim();
    $('#bd-save').disabled = true;
    toast(t('builder.saving'), 30000);
    try {
      const j = await postJSON('/api/builder/save', { name, track: st.track, waypoints: st.wps.map(w => [w.lat, w.lon, w.mode]) });
      st.saved = true;
      toast(t('builder.saved', { name: j.name, dist: fmt.distance(j.distance_m), gain: fmt.elevation(j.ascent_m) }));
      close(true);
      st.wps = []; st.undo = []; st.redo = []; $('#bd-name').value = ''; refresh();
      await loadRoutes(); selectRoute(j.id);
    } catch (err) { toast(err.message, 8000); }
    finally { $('#bd-save').disabled = st.track.length < 2; }
  };
  window.addEventListener('keydown', (e) => {
    if ($('#builder').classList.contains('hidden') || e.target.tagName === 'INPUT') return;
    const k = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && k === 'z') { e.preventDefault(); e.shiftKey ? redo() : undo(); }
    else if ((e.ctrlKey || e.metaKey) && k === 'y') { e.preventDefault(); redo(); }
    else if (k === 'escape') close();
  });

  // a new language or units: the climb list and the builder's numbers draw again
  onLanguageChange(() => {
    if (!dlg.classList.contains('hidden')) renderClimbs();
    setScale();
    if (map && !$('#builder').classList.contains('hidden')) refresh();   // the stats and the profile come back in the new units
  });

  // for the browser smoke test and the console
  return {
    open, close, clear, undo, redo, state: st, edits,
    get map() { return map; },
    add: (lat, lon) => commit(edits.add(st.wps, [lat, lon], st.mode)),
    setMode: (m) => { st.mode = m; $('#bd-roads').checked = m === 'road'; },
    idle: () => !!st.preview && st.track.length > 1 && $('#bd-gain').textContent !== '…',
  };
}
