// Rider tab → Backup & restore: download everything as one .zip, restore one (preview first),
// and the automatic weekly backups. The work is done by simbici/backup.py.
import { t, fmt, errorText, onLanguageChange } from './i18n.js';
import { ask } from './ask.js';

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function describe(c) {
  const out = [];
  for (const k of ['activities', 'routes', 'workouts']) if (c[k]) out.push(t(`backup.count.${k}`, { count: c[k] }));
  for (const k of ['models', 'settings', 'plan', 'goals', 'ftp_history', 'profiles', 'tokens']) if (c[k]) out.push(t(`backup.part.${k}`));
  return out.join(', ') || t('backup.nothing');
}

export function initBackupSettings({ toast }) {
  const box = document.querySelector('#backup-panel');
  const state = { status: null, preview: null, busy: false };
  if (!box) return state;

  async function api(method, path, body, raw = false) {
    const r = await fetch(path, { method, body: raw ? body : body ? JSON.stringify(body) : undefined,
      headers: raw ? { 'Content-Type': 'application/zip' } : body ? { 'Content-Type': 'application/json' } : {} });
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(errorText(out, `${r.status}`));
    return out;
  }

  // The panel is built once: #bk-head, the file row and #bk-rest are filled in by render(), and
  // the file input itself is never replaced or moved (re-rendering on a status refresh or a
  // language change must not drop a file being picked, nor a reference held to the element,
  // like the DevTools node the browser smoke test sets the file on).
  box.innerHTML = `<div id="bk-head"></div><h4 id="bk-restore-title"></h4>
    <div class="bk-row"><input type="file" id="bk-file" accept=".zip,application/zip"><span id="bk-riding"></span></div>
    <div id="bk-rest"></div>`;
  box.querySelector('#bk-file').onchange = (e) => { const f = e.target.files[0]; e.target.value = ''; if (f) act(() => upload(f)); };   // (the same file can be picked again)

  function render() {
    const s = state.status || { auto: {} };
    const p = state.preview;
    const last = s.auto.last ? fmt.dateTime(s.auto.last * 1000) : t('backup.auto.none_yet');
    const $ = (sel) => box.querySelector(sel);
    const secrets = $('#bk-secrets')?.checked || false;
    $('#bk-head').innerHTML = `<h3>${t('backup.title')}</h3>
      <p class="hint">${t('backup.intro')}</p>
      <div class="bk-row">
        <button id="bk-download" class="primary">${t('backup.download')}</button>
        <label class="bk-choice"><input type="checkbox" id="bk-secrets" ${secrets ? 'checked' : ''}> ${t('backup.include_secrets')}</label>
      </div>
      <p class="bk-warn ${secrets ? '' : 'hidden'}" id="bk-secrets-warn">${t('backup.secrets_warning')}</p>`;
    $('#bk-restore-title').textContent = t('backup.restore.title');
    $('#bk-riding').innerHTML = s.riding ? ` <span class="bk-warn">${t('backup.restore.finish_ride')}</span>` : '';
    $('#bk-rest').innerHTML = `${p ? `<div class="bk-preview" id="bk-preview">
          <p>${t('backup.restore.of', { date: esc(p.created ? fmt.dateTime(p.created) : '?') })} <b>${esc(describe(p.counts))}</b></p>
          <p class="hint">${t('backup.restore.here_now', { what: esc(describe(p.current)) })}</p>
          <label class="bk-choice"><input type="radio" name="bk-mode" value="merge" checked>
            <span>${t('backup.restore.merge', { new: p.new, conflicts: p.conflicts })}</span></label>
          <label class="bk-choice"><input type="radio" name="bk-mode" value="replace">
            <span>${t('backup.restore.replace')}</span></label>
          ${p.conflicts ? `<div class="bk-row"><select id="bk-conflicts">
              <option value="newer">${t('backup.restore.keep_newer')}</option>
              <option value="both">${t('backup.restore.keep_both')}</option></select></div>` : ''}
          <div class="bk-row"><button id="bk-restore" class="primary" ${s.riding ? 'disabled' : ''}>${t('backup.restore.button')}</button>
            <button id="bk-cancel">${t('backup.restore.cancel')}</button></div>
        </div>` : ''}
      <h4>${t('backup.auto.title')}</h4>
      <p class="hint">${t('backup.auto.intro')}</p>
      <div class="bk-row">
        <input type="text" id="bk-dir" placeholder="${esc(t('backup.auto.dir_placeholder'))}" value="${esc(s.auto.dir || '')}">
        <label class="bk-choice">${t('backup.auto.keep')} <input type="number" id="bk-keep" min="1" max="52" value="${esc(s.auto.keep || 4)}"></label>
        <button id="bk-auto-save">${t('common.save')}</button>
      </div>
      ${s.auto.dir ? `<p class="hint">${t('backup.auto.last', { when: esc(last) })}</p>` : ''}
      ${s.auto.error ? `<p class="bk-warn">${esc(s.auto.error)}</p>` : ''}`;
    $('#bk-secrets').onchange = (e) => $('#bk-secrets-warn').classList.toggle('hidden', !e.target.checked);
    $('#bk-download').onclick = () => act(download);
    $('#bk-auto-save').onclick = () => act(async () => {
      await api('PUT', '/api/settings', { auto_backup_dir: $('#bk-dir').value.trim(),
        auto_backup_keep: Math.max(1, Math.min(52, parseInt($('#bk-keep').value, 10) || 4)) });
      toast(t('common.saved')); await refresh();
    });
    if (p) {
      $('#bk-cancel').onclick = () => act(async () => { await api('POST', '/api/restore/cancel'); state.preview = null; render(); });
      $('#bk-restore').onclick = () => act(restore);
    }
  }

  async function download() {
    const secrets = box.querySelector('#bk-secrets').checked;
    const r = await fetch(`/api/backup${secrets ? '?secrets=1' : ''}`);
    if (!r.ok) throw new Error(errorText(await r.json().catch(() => ({})), `${r.status}`));
    const name = (/filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '') || [])[1] || 'simbici-backup.zip';
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement('a');
    a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    state.downloaded = name;
  }

  async function upload(file) {
    state.preview = null;
    state.preview = await api('POST', '/api/restore/preview', file, true);
    render();
  }

  async function restore() {
    const mode = box.querySelector('input[name=bk-mode]:checked').value;
    const conflicts = box.querySelector('#bk-conflicts')?.value || 'newer';
    if (mode === 'replace' && !await ask(t('backup.restore.confirm_replace'))) return;
    state.result = await api('POST', '/api/restore', { token: state.preview.token, mode, conflicts });
    state.preview = null;
    toast(t('backup.restore.done'));
    setTimeout(() => location.reload(), 1200);
  }

  async function act(fn) {
    if (state.busy) return;
    state.busy = true;
    try { await fn(); } catch (e) { toast(t('backup.failed', { error: e.message }), 6000); render(); } finally { state.busy = false; }
  }

  async function refresh() {
    try { state.status = await api('GET', '/api/backup/status'); } catch (e) { return; }
    if (!state.preview) render();
  }

  document.querySelector('nav button[data-tab=settings]')?.addEventListener('click', refresh);
  render();
  refresh();
  onLanguageChange(() => render());
  state.refresh = refresh;
  return state;
}
