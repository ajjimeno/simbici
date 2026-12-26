// The first-ride tour: a few steps over the menu, each one lighting up a part of it with a note.
// Shown once, the first time simbici opens (unless a ride was already saved), and again from the
// "?" button in the menu's header. Pure DOM: nothing here talks to the server.
import { t } from './i18n.js';

const DONE = 'simbici.tour';

// tab: the menu tab to open first; sel: what to light up (the step is text only when it isn't there)
export const STEPS = [
  { key: 'welcome' },
  { tab: 'routes', sel: '#route-list', key: 'routes' },
  { tab: 'routes', sel: '#menu .upload', key: 'import' },
  { tab: 'devices', sel: '[data-tab=devices]', key: 'devices' },
  { tab: 'settings', sel: '[data-tab=settings]', key: 'rider' },
  { tab: 'workouts', sel: '[data-tab=workouts]', key: 'workouts' },
  { tab: 'routes', sel: '#btn-ride', key: 'ride' },
  { key: 'keys' },
  { tab: 'activities', sel: '[data-tab=activities]', key: 'after' },
  { key: 'done' },
];

export function seen() {
  try { return localStorage.getItem(DONE) === '1'; } catch { return true; }
}

function remember() {
  try { localStorage.setItem(DONE, '1'); } catch { /* private mode: shown again next time */ }
}

let open = null;   // the running tour's close()

export function startTour(doc = document) {
  if (open) open();
  const shade = doc.createElement('div');
  shade.id = 'tour';
  shade.innerHTML = '<div class="tour-spot"></div><div class="tour-note" role="dialog" aria-modal="true"></div>';
  doc.body.appendChild(shade);
  const spot = shade.querySelector('.tour-spot'), note = shade.querySelector('.tour-note');
  let i = 0;
  const close = () => {
    remember(); shade.remove(); open = null;
    doc.removeEventListener('keydown', onKey, true); window.removeEventListener('resize', place);
  };
  function place() {
    const s = STEPS[i];
    const el = s.sel && doc.querySelector(s.sel);
    const r = el && el.offsetParent !== null ? el.getBoundingClientRect() : null;
    shade.classList.toggle('no-spot', !r);
    if (r) {
      const pad = 6;
      Object.assign(spot.style, { left: `${r.left - pad}px`, top: `${r.top - pad}px`, width: `${r.width + pad * 2}px`, height: `${r.height + pad * 2}px` });
      // the note beside what it explains: right of it when there's room, else below or above
      const w = Math.min(380, window.innerWidth - 24);
      let x = r.right + 16, y = r.top;
      if (x + w > window.innerWidth - 12) { x = Math.max(12, Math.min(r.left, window.innerWidth - w - 12)); y = r.bottom + 14; }
      Object.assign(note.style, { left: `${x}px`, top: `${Math.max(12, Math.min(y, window.innerHeight - note.offsetHeight - 12))}px`, width: `${w}px`, transform: '' });
    } else {
      Object.assign(note.style, { left: '50%', top: '50%', width: `${Math.min(460, window.innerWidth - 24)}px`, transform: 'translate(-50%, -50%)' });
    }
  }
  function show() {
    const s = STEPS[i];
    if (s.tab) { const b = doc.querySelector(`[data-tab=${s.tab}]`); if (b && !b.classList.contains('hidden')) b.click(); }
    note.innerHTML = `<div class="tour-count">${i + 1} / ${STEPS.length}</div><h3>${t(`tour.${s.key}.title`)}</h3>
      <p>${t(`tour.${s.key}.text`)}</p>
      <div class="row">${i > 0 ? `<button data-go="-1">${t('tour.back')}</button>` : `<button data-go="skip">${t('tour.skip')}</button>`}
        <span style="flex:1"></span><button class="primary" data-go="1">${i === STEPS.length - 1 ? t('tour.finish') : t('tour.next')}</button></div>`;
    note.querySelector('[data-go="1"]').focus();
    place();
    requestAnimationFrame(place);   // (after the tab's content has laid out)
  }
  function go(d) {
    if (d === 'skip' || (d === 1 && i === STEPS.length - 1)) { close(); return; }
    i = Math.max(0, Math.min(STEPS.length - 1, i + d)); show();
  }
  function onKey(e) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); go(1); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); go(-1); }
  }
  note.addEventListener('click', (e) => {
    const g = e.target.closest('[data-go]');
    if (g) go(g.dataset.go === 'skip' ? 'skip' : Number(g.dataset.go));
  });
  doc.addEventListener('keydown', onKey, true);
  window.addEventListener('resize', place);
  open = close;
  show();
  return close;
}
