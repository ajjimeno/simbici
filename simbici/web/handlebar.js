// The whole app from the handlebar buttons (Zwift Ride / Play): outside a ride, in dialogs, and
// on the ride screen's controls once Z ("menu") puts the highlight there. The server
// (App.press in server.py) sends a button here instead of to the ride while `wants()` is true;
// the shifters keep changing gear during a ride whatever is open.
//
//   d-pad     moves the highlight          shifters  previous / next tab; scroll a dialog
//   A         presses what is highlighted  Y         jumps to the main button (Ride, Save...)
//   B         back                         Z         closes the ride screen's controls
//
// The highlight is a ring drawn over the page, not the browser's focus: panels that redraw
// several times a second (the race's, the pacers') would lose that, and Space would press the
// focused button as well as pause the ride.

const SEEN_MS = 700;        // A does nothing this soon after the ring moved by itself
let IDLE_MS = 20000;        // the ride's controls let go of the buttons after this long untouched

// The control to go to from `cur` in a direction. `rects`: [{ x, y, w, h, group }]; the ones in
// cur's own group (a list, the tab bar, the footer) come first, so a long list is walked to its
// end before the highlight leaves it. Returns the index, or -1.
export function pick(cur, rects, dir) {
  const across = dir === 'left' || dir === 'right', back = dir === 'left' || dir === 'up';
  const main = (r) => (across ? [r.x, r.x + r.w] : [r.y, r.y + r.h]);
  const side = (r) => (across ? [r.y, r.y + r.h] : [r.x, r.x + r.w]);
  const mid = ([a, b]) => (a + b) / 2;
  let best = -1, bestScore = Infinity;
  rects.forEach((r, i) => {
    const [a, b] = main(cur), [c, d] = main(r);
    const step = back ? mid([a, b]) - mid([c, d]) : mid([c, d]) - mid([a, b]);
    if (step < 2) return;                                         // not that way (or cur itself)
    const [e, f] = side(cur), [g, h] = side(r);
    // up and down pass a card's own buttons (its delete!): those are to its right
    if (!across && c >= a && d <= b && g >= e && h <= f) return;
    const off = Math.max(0, g - f, e - h);                        // how far out of line
    if (across && off > 0) return;                                // left / right stay on the row
    const gap = Math.max(0, back ? a - d : c - b);
    const score = gap + 2 * off + 0.05 * step + 0.05 * Math.abs(mid([e, f]) - mid([g, h]))
      + (r.group === cur.group ? 0 : 1e6);
    if (score < bestScore) { bestScore = score; best = i; }
  });
  return best;
}

// How a control is found again after its panel was redrawn: by id, else by its data and text.
export function signature(el) {
  if (el.id) return `#${el.id}`;
  const d = Object.entries(el.dataset).filter(([k]) => k !== 'i').map(([k, v]) => `${k}=${v}`).join(',');
  const row = el.parentElement?.closest('[data-id], [data-rid], [id]');
  const at = row ? row.id || row.dataset.id || row.dataset.rid : '';
  return `${el.tagName}|${d}|${d ? '' : (el.textContent || '').trim().slice(0, 40)}|${at}`;
}

// Whether the signature names this very control. Rows told apart only by their place do not:
// after "remove" the next row stands there, looking the same.
export const unique = (el) => !!(el.id || el.dataset.id || el.dataset.rid || el.dataset.addr
  || el.parentElement?.closest('[data-id], [data-rid]'));

const CONTROLS = 'button, a[href], select, summary, input[type=checkbox], input[type=radio], input[type=number], '
  + 'input[type=range], .card, tr[data-id], [data-tpl], #street';
const GROUPS = 'header, footer, .controls, #left-col, .tab, .box, #ride-devs';

export function initHandlebar({ app, send, online, t, openModal, closers }) {
  const $ = (s) => document.querySelector(s);
  const ring = document.createElement('div');
  ring.id = 'hb-ring'; ring.className = 'hidden'; ring.setAttribute('aria-hidden', 'true');
  const hint = document.createElement('div');
  hint.id = 'hb-hint'; hint.className = 'hidden';
  document.body.append(ring, hint);

  const S = { el: null, sig: '', rect: null, root: null, menu: false, edit: null, on: false, at: 0, movedAt: -1e9 };

  const riding = () => app.riding && !app.spectating;
  // the ride's own buttons (pause, ERG, camera...) are the server's unless something is open
  const wants = () => !riding() || S.menu || !!openModal();

  // Tells the server what this page shows. `used`: somebody touched this screen, so the buttons
  // are its from now on (a page that only reconnects or redraws does not take them).
  let told = '', soon = 0, usedAt = -1e9;
  function report(used = false) {
    if (S.menu && !riding()) S.menu = false;       // the ride ended
    const msg = { cmd: 'nav', page: !document.hidden, riding: riding(), open: !document.hidden && wants() }, key = JSON.stringify(msg);
    if (!online()) return;                         // connected() tells it all, and nothing stale
    if (used || key !== told) { told = key; send(used ? { ...msg, used } : msg); }
  }
  const reportSoon = () => { soon ||= setTimeout(() => { soon = 0; report(); }, 100); };

  function root() {
    const m = openModal(); if (m) return m;
    if (!$('#hud').classList.contains('hidden')) return $('#hud');
    const b = $('#builder'); if (b && !b.classList.contains('hidden')) return b;
    return $('#menu');
  }
  const visible = (el) => {
    if (el.disabled || el.closest('[inert]')) return false;
    const box = shown(el), r = box.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(box).visibility !== 'hidden';
  };
  // a checkbox is small: the ring goes round its label
  const shown = (el) => (/^(checkbox|radio)$/.test(el.type) && el.closest('label')) || el;
  const usable = (el) => (el.matches('.card, tr, [data-tpl]') && !el.matches('button') ? typeof el.onclick === 'function' : true);
  const items = (r) => [...r.querySelectorAll(CONTROLS)].filter(el => usable(el) && visible(el));
  const rectOf = (el) => {
    const r = shown(el).getBoundingClientRect();
    return { x: r.left, y: r.top, w: r.width, h: r.height, group: el.closest(GROUPS) };
  };

  // The rects the d-pad goes by. The menu's footer (the ride bar: Repeat, Test ride, Ride) stays
  // at the bottom of the screen while a long list scrolls under it: it counts as below the
  // list's end, so down from the last cards reaches it and up from it goes back into the list.
  const layout = (list) => {
    const rects = list.map(rectOf), bar = list.map((el) => !!el.closest('#menu > footer'));
    if (!bar.some(Boolean)) return rects;
    let end = 0, top = Infinity;
    rects.forEach((r, i) => { if (bar[i]) top = Math.min(top, r.y); else end = Math.max(end, r.y + r.h); });
    const shift = Math.max(0, end + 8 - top);
    return rects.map((r, i) => (bar[i] ? { ...r, y: r.y + shift } : r));
  };

  // the control highlighted now: the same element, or what replaced it in a redrawn panel
  function current(list) {
    if (S.el && S.el.isConnected && list.includes(S.el)) return S.el;
    if (!S.sig) return null;
    const same = list.filter(el => signature(el) === S.sig);
    if (same.length) {
      const el = nearest(same);
      if (!unique(el)) S.movedAt = performance.now();      // maybe another row's: seen first, then pressed
      return (S.el = el);
    }
    S.movedAt = performance.now();        // it is gone: the ring moves on by itself
    return (S.el = S.rect && list.length ? nearest(list) : null);
  }
  function nearest(list) {
    if (!S.rect || list.length === 1) return list[0];
    const d = (el) => { const r = rectOf(el); return Math.hypot(r.x + r.w / 2 - S.rect.x - S.rect.w / 2, r.y + r.h / 2 - S.rect.y - S.rect.h / 2); };
    return list.reduce((a, b) => (d(b) < d(a) ? b : a));
  }
  const mainButton = (r, list) => (r.id === 'menu' ? list.find(el => el.id === 'btn-ride') : r.id === 'hud' ? list.find(el => el.id === 'btn-go')
    : null) || list.filter(el => el.matches('.primary')).pop() || null;
  function first(r, list) {
    if (r.id === 'hud') return mainButton(r, list) || list[0];
    if (r.id === 'menu') {
      const tab = r.querySelector('.tab:not(.hidden)');
      return list.find(el => el.matches('.card.selected') && tab?.contains(el)) || list.find(el => el.matches('.card') && tab?.contains(el))
        || list.find(el => tab?.contains(el)) || list[0];
    }
    // a dialog: where it put the focus, else its way out (never Delete by accident)
    return list.find(el => el === document.activeElement) || list.find(el => el.matches('.card.selected')) || list.find(el => el.matches(closers)) || list[0];
  }

  function highlight(el, scroll = true) {
    if (!el) return;
    if (scroll) shown(el).scrollIntoView({ block: 'nearest', inline: 'nearest' });
    S.el = el; S.sig = signature(el); S.root = root();
    draw();
  }
  function draw() {
    const el = S.on ? S.el : null;
    ring.classList.toggle('hidden', !el);
    if (!el) return;
    const r = S.rect = rectOf(el);
    ring.style.cssText = `left:${r.x - 4}px;top:${r.y - 4}px;width:${r.w + 8}px;height:${r.h + 8}px`;
    ring.classList.toggle('edit', !!S.edit);
  }
  function show(on) {
    S.on = on;
    if (!on) { if (S.edit) endEdit(false); ring.classList.add('hidden'); hint.classList.add('hidden'); return; }
    S.at = performance.now();
    follow();
    hint.textContent = S.edit ? t('handlebar.hint_edit') : root().id === 'hud' ? t('handlebar.hint_ride') : t('handlebar.hint');
    hint.className = root().id === 'hud' ? 'ride' : '';
  }
  function setMenu(on) {
    S.menu = on; S.el = null; S.sig = ''; show(on);
    if (on) { const r = root(); highlight(first(r, items(r)), false); }      // at once: A may come right after
    report();
  }

  // keeps the ring on its control while pages scroll, panels redraw and dialogs come and go
  function follow() {
    if (!S.on) return;
    if (S.menu && performance.now() - S.at > IDLE_MS && !openModal()) { setMenu(false); return; }
    requestAnimationFrame(follow_);
  }
  let queued = false;
  function follow_() {
    if (queued) return;
    queued = true;
    setTimeout(() => {
      queued = false;
      if (!S.on) return;
      if (riding() && !S.menu && !openModal()) { show(false); return; }    // the ride began: its buttons are back
      const r = root();
      if (r !== S.root) { if (S.edit) endEdit(false); S.el = null; S.sig = ''; S.root = r; }
      const list = items(r), el = current(list);
      if (el) { S.sig = signature(el); draw(); } else highlight(first(r, list), false);
      follow();
    }, 60);
  }

  // ---- a list or a number: A opens it, the d-pad changes it, A keeps it, B puts it back
  function change(el, sign) {
    if (el.tagName === 'SELECT') {
      let i = el.selectedIndex + sign;
      while (el.options[i]?.disabled) i += sign;
      if (el.options[i]) el.selectedIndex = i;
    } else {
      const was = el.value;
      try { if (sign > 0) el.stepUp(); else el.stepDown(); } catch { return; }
      if (el.value !== was) el.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }
  function endEdit(keep) {
    const { el, was } = S.edit; S.edit = null;
    if (!el.isConnected) return;
    const changed = el.value !== was;
    if (!keep) { el.value = was; if (changed && el.tagName !== 'SELECT') el.dispatchEvent(new Event('input', { bubbles: true })); }
    else if (changed) el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function press(el) {
    if (el.tagName === 'SELECT' || /^(number|range)$/.test(el.type)) { S.edit = { el, was: el.value }; return; }
    el.click();
  }

  function back(r) {
    if (r.id === 'hud') { if (app.spectating) highlight(items(r).find(el => el.id === 'race-leave')); else setMenu(false); return; }
    if (r.id === 'menu') { highlight(r.querySelector('nav button.active')); return; }
    if (r.id === 'builder') { $('#bd-close').click(); return; }
    // as Esc does. An open editor asks before it throws changes away
    const c = r.querySelector(closers);
    if (c) c.click(); else r.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  }

  function tab(sign) {
    const tabs = [...document.querySelectorAll('#menu nav button')].filter(visible);
    const i = tabs.findIndex(b => b.classList.contains('active'));
    tabs[(i + sign + tabs.length) % tabs.length].click();
    S.el = null; S.sig = ''; S.rect = null;
  }
  const scroller = (el) => {
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      if (e.scrollHeight > e.clientHeight + 4 && /auto|scroll/.test(getComputedStyle(e).overflowY)) return e;
    }
    return null;
  };
  function scroll(r, sign) {
    const s = scroller(S.el) || [...r.querySelectorAll('.box')].map(scroller).find(Boolean);
    if (s) s.scrollBy({ top: sign * s.clientHeight * 0.6 });
  }

  const WORKS_PAGE = new Set(['up', 'down', 'left', 'right', 'a', 'b', 'y', 'z']);   // whatever they are mapped to
  const SHIFT = { shift_up_right: 1, shift_down_right: 1, paddle_right: 1, side_right: 1, plus: 1,
    shift_up_left: -1, shift_down_left: -1, paddle_left: -1, side_left: -1, minus: -1 };

  // A button the server passed on (App.press). The first one after the mouse or the keyboard
  // was used only shows where the highlight is, unless it says where to go by itself.
  function onButton(button, action) {
    const r = root(), hidden = !S.on;
    if (r !== S.root) { if (S.edit) endEdit(false); S.el = null; S.sig = ''; S.root = r; }
    S.on = true;
    const list = items(r);
    if (!current(list)) { S.rect = null; S.el = null; S.sig = ''; }
    const at = S.el || first(r, list);
    if (at) { S.el = at; S.sig = signature(at); S.rect = rectOf(at); }

    if (S.edit) {
      if (button === 'up' || button === 'right') change(S.edit.el, S.edit.el.tagName === 'SELECT' && button === 'up' ? -1 : 1);
      else if (button === 'down' || button === 'left') change(S.edit.el, S.edit.el.tagName === 'SELECT' && button === 'down' ? 1 : -1);
      else if (button === 'a' || button === 'b') endEdit(button === 'a');
    } else if (button === 'z' || (action === 'menu' && !WORKS_PAGE.has(button))) {
      if (riding() && !openModal()) { setMenu(false); return; }
    } else if (SHIFT[button]) {
      if (r.id === 'menu') tab(SHIFT[button]); else scroll(r, SHIFT[button]);
    } else if (button === 'b') back(r);
    else if (button === 'y') highlight(mainButton(r, list) || at);
    else if (!at || hidden) highlight(at);
    else if (button === 'a') {
      if (performance.now() - S.movedAt < SEEN_MS) highlight(at); else press(at);
    }
    else if (['up', 'down', 'left', 'right'].includes(button)) {
      const rects = layout(list), k = list.indexOf(at);
      const i = pick(k >= 0 ? rects[k] : rectOf(at), rects, button);
      if (i >= 0) highlight(list[i]); else if (button === 'up' || button === 'down') scroll(r, button === 'down' ? 1 : -1);
    }
    if (S.on) show(true);
    report();
  }

  // the mouse, a finger or the keyboard: the ring gets out of the way
  for (const ev of ['pointerdown', 'keydown']) {
    window.addEventListener(ev, (e) => {
      if (!e.isTrusted) return;
      if (S.on) { if (S.menu) setMenu(false); else show(false); }
      if (performance.now() - usedAt > 2000) { usedAt = performance.now(); report(true); }
    }, true);
  }
  document.addEventListener('visibilitychange', () => { if (document.hidden && S.menu) setMenu(false); report(!document.hidden); });
  window.addEventListener('focus', () => report(true));
  new MutationObserver((recs) => {      // a dialog at once, the rest when it suits
    if (recs.some(r => r.type === 'attributes' && r.target.classList.contains('modal'))) report(); else reportSoon();
  }).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['class'] });

  return {
    onButton,
    openMenu: () => { if (riding() && !openModal() && !document.hidden) setMenu(true); },
    // controls the d-pad can't get to from the first one (the browser smoke test: none, on any screen)
    unreachable: () => {
      const r = root(), list = items(r), rects = layout(list), seen = new Set(), todo = [list.indexOf(first(r, list))];
      while (todo.length) {
        const i = todo.pop();
        if (i < 0 || seen.has(i)) continue;
        seen.add(i);
        for (const d of ['up', 'down', 'left', 'right']) todo.push(pick(rects[i], rects, d));
      }
      return list.filter((_, i) => !seen.has(i)).map(signature);
    },
    connected: (again) => { told = ''; report(!again); },
    // the browser smoke test on a busy computer: its presses can be further apart than that
    setIdle: (ms) => { IDLE_MS = ms; },
    state: () => ({ on: S.on, menu: S.menu, edit: !!S.edit, at: S.el && S.sig, root: root().id }),
  };
}
