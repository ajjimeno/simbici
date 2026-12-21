// Rider tab → Phone companion: turn it on, pair a phone with a QR code, list and remove phones.
// The phone page itself is simbici/web/companion/ (served by its own LAN listener).
import qrcode from './vendor/qrcode.js';
import { t, fmt, errorText, onLanguageChange } from './i18n.js';
import { ask } from './ask.js';

const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const ago = (ts) => {
  if (!ts) return t('companion.settings.never');
  const s = Date.now() / 1000 - ts;
  return s < 90 ? t('companion.settings.just_now') : s < 5400 ? t('companion.settings.min_ago', { count: Math.round(s / 60) })
    : s < 129600 ? t('companion.settings.hours_ago', { count: Math.round(s / 3600) }) : t('companion.settings.days_ago', { count: Math.round(s / 86400) });
};

export function initCompanionSettings({ toast }) {
  const box = document.querySelector('#companion-panel');
  const state = { status: null, timer: null, busy: false };
  if (!box) return state;

  async function api(method, path = '', body) {
    const r = await fetch('/api/companion' + path, { method, headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined });
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(errorText(out, `${r.status}`));
    return out;
  }

  function qrSvg(text) {
    const q = qrcode(0, 'M'); q.addData(text); q.make();
    return q.createSvgTag({ cellSize: 5, margin: 15, scalable: true });
  }

  function render() {
    const s = state.status; if (!s) return;
    const p = s.pairing;
    const url = s.urls[0];
    box.innerHTML = `<h3>${t('companion.settings.title')}</h3>
      <p class="hint">${t('companion.settings.intro')}</p>
      <div class="cp-row">
        <button id="cp-toggle" class="${s.enabled ? '' : 'primary'}">${t(s.enabled ? 'companion.settings.turn_off' : 'companion.settings.turn_on')}</button>
        <span class="hint">${s.enabled ? (s.listening ? t('companion.settings.on_listening', { url: `<code>${esc(url || t('companion.settings.port', { port: s.port }))}</code>` })
    : t('companion.settings.on_not_listening')) : t('companion.settings.off')}</span>
        ${s.listening ? `<button id="cp-pair" class="primary">${t(p ? 'companion.settings.new_code' : 'companion.settings.pair')}</button>` : ''}
      </div>
      ${s.error ? `<p class="cp-error">${esc(s.error)}</p>` : ''}
      ${s.listening && !s.urls.length ? `<p class="cp-error">${t('companion.settings.no_network')}</p>` : ''}
      ${p && p.urls.length ? `<div class="cp-pairing">
          <div class="cp-qr">${qrSvg(p.urls[0])}</div>
          <div><p>${t('companion.settings.scan', { url: `<code>${esc(url)}</code>` })}</p>
            <div class="cp-code" id="cp-code">${esc(p.code)}</div>
            <p class="hint">${t('companion.settings.expires', { seconds: `<span id="cp-left">${p.expires_in}</span>` })}
              <button id="cp-cancel">${t('companion.cancel')}</button></p></div>
        </div>` : ''}
      ${s.devices.length ? `<table class="cp-devices"><tr><th>${t('companion.settings.phones')}</th><th>${t('companion.settings.paired')}</th><th>${t('companion.settings.last_seen')}</th><th></th></tr>
        ${s.devices.map(d => `<tr><td><i class="cp-dot ${d.connected ? 'on' : ''}"></i>${esc(d.name)}</td>
          <td>${d.created ? fmt.date(d.created * 1000) : ''}</td><td>${d.connected ? t('companion.settings.connected') : ago(d.last_seen)}</td>
          <td><button data-revoke="${esc(d.id)}">${t('companion.settings.remove')}</button></td></tr>`).join('')}</table>` : ''}
      <p class="hint">${t('companion.settings.help')}</p>`;
    const on = (sel, fn) => { const el = box.querySelector(sel); if (el) el.onclick = fn; };
    on('#cp-toggle', () => act(() => api('PUT', '', { enabled: !s.enabled })));
    on('#cp-pair', () => act(() => api('POST', '/pairing')));
    on('#cp-cancel', () => act(() => api('DELETE', '/pairing')));
    box.querySelectorAll('[data-revoke]').forEach(b => b.onclick = async () => {
      const d = s.devices.find(x => x.id === b.dataset.revoke);
      const ok = await ask(t('companion.settings.remove_confirm', { name: d ? d.name : t('companion.settings.this_phone') }));
      if (ok) act(() => api('DELETE', `/devices/${b.dataset.revoke}`));
    });
  }

  async function act(fn) {
    if (state.busy) return;
    state.busy = true;
    try { const before = state.status; state.status = await fn(); announce(before, state.status); render(); }
    catch (e) { toast(t('companion.settings.error', { message: e.message }), 5000); }
    finally { state.busy = false; schedule(); }
  }

  function announce(before, now) {
    if (!before || !now) return;
    const old = new Set(before.devices.map(d => d.id));
    for (const d of now.devices) if (!old.has(d.id)) toast(t('companion.settings.paired_toast', { name: d.name }));
  }

  async function refresh() {
    try { const before = state.status; state.status = await api('GET'); announce(before, state.status); render(); }
    catch (e) { /* the server restarted: try again on the next tick */ }
  }

  // Poll while the Rider tab is open (pairing in progress, phones connecting), never otherwise.
  function schedule() {
    clearTimeout(state.timer);
    const visible = !document.querySelector('#tab-settings')?.classList.contains('hidden');
    if (!visible || !state.status || !state.status.enabled) return;
    state.timer = setTimeout(async () => { await refresh(); schedule(); }, state.status.pairing ? 1000 : 4000);
  }

  document.querySelector('nav button[data-tab=settings]')?.addEventListener('click', () => refresh().then(schedule));
  refresh();
  onLanguageChange(render);
  state.refresh = refresh;
  return state;
}
