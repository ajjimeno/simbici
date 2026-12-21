// "Are you sure?" in the page. The browser's own confirm() stops the page until a mouse or a
// keyboard answers it: a rider holding only the handlebar would be stuck (handlebar.js).
import { t } from './i18n.js';

export const askOptions = { yes: false };    // the browser smoke test answers yes to everything

let open = null;    // the question on screen: { text, promise, done }

// Resolves true (go on) or false (Cancel, Esc, a click outside). One question at a time: the
// same one asked again shares its answer, another one waits for its turn.
export function ask(text) {
  if (askOptions.yes) return Promise.resolve(true);
  if (open) return open.text === text ? open.promise : open.promise.then(() => ask(text));
  const el = document.createElement('div');
  el.id = 'ask-dialog';
  el.className = 'modal hidden';
  el.innerHTML = `<div class="box" role="alertdialog" aria-modal="true" aria-describedby="ask-text"><p id="ask-text"></p>
    <div class="row"><button type="button" data-act="cancel">${t('common.cancel')}</button>
    <button type="button" class="primary" id="ask-yes">${t('common.go_on')}</button></div></div>`;
  el.querySelector('#ask-text').textContent = text;
  let done;
  const promise = new Promise((resolve) => { done = (yes) => { open = null; el.remove(); resolve(yes); }; });
  open = { text, promise, done };
  el.querySelector('[data-act=cancel]').onclick = () => done(false);
  el.querySelector('#ask-yes').onclick = () => done(true);
  el.onclick = (e) => { if (e.target === el) done(false); };
  document.body.append(el);          // last: on top of the dialog that asked
  el.classList.remove('hidden');     // (the shared dialog code moves the focus in: to Cancel)
  return promise;
}

// The question no longer makes sense (the ride it was about ended): it is answered no.
export const dismissAsk = () => open?.done(false);
