// "Who's riding?": the local riders of this computer (simbici/riders.py). Asked when simbici
// opens and there are several; the button in the menu's header switches at any time. The server
// starts again as the other rider, and the page loads again once it answers.
import { t, errorText, onLanguageChange } from './i18n.js';
import { normalizeLook } from './look.js';

const WAIT_MS = 60000;      // for the server to come back

export function initRiders({ app, toast, esc }) {
  const $ = (s) => document.querySelector(s);
  const button = $('#btn-rider');
  const el = document.createElement('div');
  el.id = 'riders-dialog'; el.className = 'modal hidden';
  document.body.append(el);
  let info = null, switching = false;

  const nameOf = (r) => r.name || t('riders.me');
  const shirt = (r) => {
    const c = r.look ? normalizeLook(r.look).jersey.colors : ['#ff6a13', '#1d3557', '#ffffff'];
    return `<svg class="rd-shirt" viewBox="0 0 64 56" aria-hidden="true"><path fill="${esc(c[0])}" d="M20 4 L4 14 L10 27 L17 23 V52 H47 V23 L54 27 L60 14 L44 4 Q32 13 20 4Z"/>
      <path fill="${esc(c[1])}" d="M17 28 H47 V38 H17Z"/><path fill="none" stroke="${esc(c[2])}" stroke-width="2.5" d="M20 4 Q32 13 44 4"/></svg>`;
  };

  async function load() {
    const r = await fetch('/api/riders');
    if (!r.ok) throw new Error(r.statusText);
    info = await r.json();
    const me = info.current === 'guest' ? { id: 'guest', name: t('riders.guest') } : info.riders.find(x => x.id === info.current);
    button.classList.toggle('hidden', !info.can_switch);
    button.innerHTML = `${shirt(me || {})}<span>${esc(me ? nameOf(me) : info.current)}</span>`;
  }

  function render() {
    const card = (r, sub = '') => `<div class="card${r.id === info.current ? ' selected' : ''}" data-id="${esc(r.id)}">${shirt(r)}<h3>${esc(nameOf(r))}</h3><div class="meta">${sub}</div></div>`;
    el.innerHTML = `<div class="box wide" role="dialog" aria-modal="true" aria-labelledby="rd-who"><h2 id="rd-who">${t('riders.title')}</h2>
      <div class="cards rd-cards">${info.riders.map(r => card(r, r.id === info.current ? t('riders.current') : '')).join('')}
        ${card({ id: 'guest', name: t('riders.guest'), look: { jersey: { colors: ['#8b95a5', '#5b6472', '#ffffff'] } } }, t('riders.guest_hint'))}</div>
      <form class="row" id="rd-new"><label>${t('riders.new')} <input id="rd-name" maxlength="24" autocomplete="off" placeholder="${esc(t('riders.name_placeholder'))}"></label>
        <button type="submit">${t('riders.add')}</button></form>
      <p class="hint">${t('riders.hint')}</p>
      <div class="row"><button type="button" data-act="cancel">${t('common.close')}</button></div></div>`;
    el.querySelectorAll('.card').forEach(c => c.onclick = () => pick({ id: c.dataset.id }));
    el.querySelector('[data-act=cancel]').onclick = () => (info.ask ? pick({ id: info.current }) : close());
    el.querySelector('#rd-new').onsubmit = (e) => { e.preventDefault(); const name = $('#rd-name').value.trim(); if (name) pick({ name }); };
  }
  const close = () => { if (!switching) el.classList.add('hidden'); };
  async function open() {
    try { await load(); } catch { toast(t('misc.reconnecting')); return; }
    render();
    el.classList.remove('hidden');
  }

  async function pick(choice) {
    if (switching) return;
    switching = true;
    let r, j = {};
    try {
      r = await fetch('/api/riders', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(choice) });
      j = await r.json();
    } catch { r = null; }
    if (!r || !r.ok || !j.switching) {
      switching = false;
      if (r && r.ok) { info.ask = false; close(); } else toast(r ? errorText(j) : t('misc.reconnecting'), 6000);
      return;
    }
    app.changingRider = true;       // the lost connection is expected
    el.innerHTML = `<div class="box" role="status"><h2>${t('riders.switching')}</h2><p class="hint">${t('riders.switching_hint')}</p></div>`;
    const until = performance.now() + WAIT_MS;
    while (performance.now() < until) {
      await new Promise(ok => setTimeout(ok, 400));
      try {
        const now = await (await fetch('/api/riders', { cache: 'no-store' })).json();
        if (now.current === j.id && !now.switching) { location.replace('/'); return; }
      } catch { /* not back yet */ }
    }
    switching = false;
    el.innerHTML = `<div class="box"><p>${t('riders.switch_failed')}</p><div class="row"><button type="button" data-act="cancel">${t('common.close')}</button></div></div>`;
    el.querySelector('[data-act=cancel]').onclick = close;
  }

  button.onclick = open;
  onLanguageChange(() => { if (info) load().catch(() => {}); });
  return {
    refresh: () => load().catch(() => {}),
    // the server is back after a lost connection: another screen may have changed the rider,
    // and everything on this one is the old rider's
    recheck: async () => {
      const was = info?.current;
      if (switching || !was) return;
      try { await load(); } catch { return; }
      if (info.current !== was) { app.changingRider = true; location.replace('/'); }
    },
    start: async () => { try { await load(); } catch { return; } if (info.ask) { render(); el.classList.remove('hidden'); } },
  };
}
