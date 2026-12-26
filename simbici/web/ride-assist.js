// Ride assist on the HUD: sensor dropout warnings, the auto-pause banner, the dropouts and
// moving time in the ride summary, and optional spoken workout cues (Web Speech API, with
// Web Audio beeps as the fallback or by choice). Cues are off until the rider turns them on,
// stay quiet while Sound is off (M) and never play in races.

import { t, fmt, lang as uiLang, unitSystem, M_PER_FT, M_PER_MI } from './i18n.js';

// Every string this module shows or says, in one place: read at the time of use, so they follow
// the language (keys under assist.* in web/locales/*.json).
const STR = {
  get sensors() { return { power: t('assist.sensor.power'), cadence: t('assist.sensor.cadence'), hr: t('assist.sensor.hr'), trainer: t('assist.sensor.trainer') }; },
  noData: (n) => t('assist.no_data', { name: n }),
  disconnected: (n) => t('assist.disconnected', { name: n }),
  get autoPaused() { return t('assist.auto_paused'); },
  get noAutoPause() { return { race: t('assist.no_auto_pause.race'), group: t('assist.no_auto_pause.group') }; },
  get moving() { return t('assist.moving'); },
  autoPauses: (n, time) => t('assist.auto_pauses', { count: n, time }),
  get dropoutsTitle() { return t('assist.dropouts_title'); },
  dropout: (n, why, at, s) => t(why === 'disconnected' ? 'assist.dropout.disconnected' : 'assist.dropout.no_data', { name: n, at, duration: s }),
  cues: {
    get title() { return t('assist.cues.title'); },
    get on() { return t('assist.cues.on'); },
    get style() { return t('assist.cues.style'); },
    get voiceBeeps() { return t('assist.cues.voice_beeps'); },
    get beepsOnly() { return t('assist.cues.beeps_only'); },
    get voice() { return t('assist.cues.voice'); },
    voiceDefault: (l) => t('assist.cues.voice_default', { lang: l }),
    get volume() { return t('assist.cues.volume'); },
    get test() { return t('assist.cues.test'); },
    get hint() { return t('assist.cues.hint'); },
    next: (d, w) => (w == null ? t('assist.cues.next_free', { duration: d }) : t('assist.cues.next', { duration: d, watts: w })),
    get halfway() { return t('assist.cues.halfway'); },
    get last() { return t('assist.cues.last'); },
    get done() { return t('assist.cues.done'); },
    get testLine() { return t('assist.cues.test_line'); },
    min: (m) => t('assist.cues.minutes', { count: m }),
    sec: (s) => t('assist.cues.seconds', { count: s }),
  },
  climb: {   // climb milestones, spoken (the HUD shows them with hud.climb.*)
    mark: (pct, dist) => t('assist.climb.mark', { pct, dist }),
    summit: (time) => t('assist.climb.summit', { time }),
    faster: (d) => t('assist.climb.faster', { duration: d }),
    slower: (d) => t('assist.climb.slower', { duration: d }),
    get same() { return t('assist.climb.same'); },
    // a distance to say: n is the number as the language writes it, count picks the plural
    unit: (key, v, digits) => { const n = Number(v.toFixed(digits)); return t(`assist.climb.${key}`, { count: n, n: fmt.dec(n, digits) }); },
  },
};

const $ = (s) => document.querySelector(s);
const clock = (s) => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return `${h ? `${h}:${String(m).padStart(2, '0')}` : m}:${String(s % 60).padStart(2, '0')}`; };
const spoken = (s) => { s = Math.round(s); const m = Math.floor(s / 60), r = s % 60;
  return m && r ? `${STR.cues.min(m)} ${STR.cues.sec(r)}` : m ? STR.cues.min(m) : STR.cues.sec(r); };
const sensorName = (k) => STR.sensors[k] || k;

// A distance in words, in the rider's units: "2.1 kilometres", "750 metres", "1.3 miles", "900 feet".
export function spokenDistance(m) {
  const U = STR.climb.unit;
  if (unitSystem() === 'imperial') {
    const ft = m / M_PER_FT;
    return ft < 1000 ? U('feet', Math.max(50, Math.round(ft / 50) * 50), 0) : U('miles', m / M_PER_MI, 1);
  }
  return m < 1000 ? U('metres', Math.max(10, Math.round(m / 10) * 10), 0) : U('kilometres', m / 1000, 1);
}

/** What is said at a climb milestone (an event of climb-milestones.js). */
export function climbLine(ev) {
  if (ev.kind !== 'top') return STR.climb.mark(ev.pct, spokenDistance(ev.to_go_m));
  let line = STR.climb.summit(ev.time_s != null ? spoken(ev.time_s) : '');
  if (ev.vs_pb_s != null) {
    const d = Math.abs(ev.vs_pb_s);
    line += ' ' + (d < 1 ? STR.climb.same : ev.vs_pb_s < 0 ? STR.climb.faster(spoken(d)) : STR.climb.slower(spoken(d)));
  }
  return line.replace(/\s+/g, ' ').trim();
}

// ------------------------------------------------------------------ cues --
export class WorkoutCues {
  constructor(sound) {
    this.sound = sound;
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem('simbici.cues') || '{}') || {}; } catch (e) { saved = {}; }
    this.cfg = { on: false, speech: true, voice: '', volume: 0.8, ...saved };
    this.climbVoice = false;   // climb milestones spoken (the climb_milestones setting, saved on the server)
    this.ctx = null;
    this.spoke = [];      // what was said (for the smoke test and debugging)
    this.reset();
  }

  save() { localStorage.setItem('simbici.cues', JSON.stringify(this.cfg)); }
  reset() { this.prev = null; }
  get synth() { return window.speechSynthesis || null; }
  get lang() { const nav = navigator.language || 'en'; return nav.toLowerCase().startsWith(uiLang()) ? nav : uiLang(); }

  voices() { try { return this.synth ? this.synth.getVoices() : []; } catch (e) { return []; } }
  voice() {
    const vs = this.voices(), lang = this.lang.toLowerCase();
    return vs.find(v => v.voiceURI === this.cfg.voice) || vs.find(v => v.lang.toLowerCase() === lang)
      || vs.find(v => v.lang.toLowerCase().startsWith(lang.slice(0, 2))) || null;
  }

  // From a click or key press (browsers want one before audio): the beep context.
  prime() {
    if (!(this.cfg.on || this.climbVoice || this.fuelVoice) || this.ctx) { if (this.ctx && this.ctx.state === 'suspended') this.ctx.resume(); return; }
    const AC = window.AudioContext || window.webkitAudioContext;
    if (AC) this.ctx = new AC();
  }

  audible(racing) { return this.cfg.on && this.sound.enabled && !racing; }

  // A climb milestone, when they are to be spoken: its own setting (not the workout cues'),
  // still only with Sound on and never in races.
  climb(ev, racing) {
    if (!this.climbVoice || !this.sound.enabled || racing) return;
    this.say(climbLine(ev), ev.kind === 'top' ? 3 : 1);
  }

  beep(freq = 880, dur = 0.12, delay = 0) {
    const ctx = this.ctx;
    if (!ctx || ctx.state === 'closed') return;
    if (ctx.state === 'suspended') ctx.resume();
    const t = ctx.currentTime + delay, o = ctx.createOscillator(), g = ctx.createGain();
    o.type = 'sine'; o.frequency.value = freq;
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(0.5 * this.cfg.volume, t + 0.01);
    g.gain.exponentialRampToValueAtTime(0.001, t + dur);
    o.connect(g).connect(ctx.destination); o.start(t); o.stop(t + dur + 0.02);
  }

  // A spoken line, or `beeps` short beeps when speech is off or missing.
  say(text, beeps = 2) {
    this.spoke.push(text);
    if (this.spoke.length > 20) this.spoke.shift();
    const synth = this.synth;
    if (this.cfg.speech && synth && window.SpeechSynthesisUtterance) {
      const u = new SpeechSynthesisUtterance(text), v = this.voice();
      u.lang = v ? v.lang : this.lang; if (v) u.voice = v;
      u.volume = this.cfg.volume;
      synth.speak(u);
    } else {
      for (let i = 0; i < beeps; i++) this.beep(660, 0.15, i * 0.22);
    }
  }

  // Each ride state: speak what was crossed since the last one.
  onState(s, nSegments, racing) {
    const w = s.workout;
    if (!w || s.state !== 'riding' || (s.auto_pause && s.auto_pause.paused)) return;   // the workout clock stands still
    const p = this.prev;
    this.prev = { index: w.index, remaining: w.remaining, t: w.t, done: !!w.done };
    if (!p || !this.audible(racing)) return;
    if (w.done) { if (!p.done) this.say(STR.cues.done, 3); return; }
    if (w.index !== p.index) {
      this.beep(1200, 0.4);
      if (nSegments > 1 && w.index === nSegments - 1) this.say(STR.cues.last, 1);
      return;
    }
    const half = w.duration / 2;
    if (p.t < half && w.t >= half) this.say(STR.cues.halfway, 1);
    if (w.next && p.remaining > 10 && w.remaining <= 10) this.say(STR.cues.next(spoken(w.next.duration), w.next.target_w), 2);
    for (const k of [3, 2, 1]) if (p.remaining > k && w.remaining <= k) this.beep(880, 0.12);
  }
}

// ------------------------------------------------------------------ HUD --
export function initRideAssist({ sound, esc }) {
  const cues = new WorkoutCues(sound);
  let warn = null, banner = null, racing = false, nSegments = 0;

  function ensureHud() {
    if (warn) return;
    const hud = $('#hud');
    warn = document.createElement('div'); warn.id = 'ra-warn'; warn.className = 'hidden'; warn.setAttribute('role', 'status');
    banner = document.createElement('div'); banner.id = 'ra-pause'; banner.className = 'hidden';
    hud.append(warn, banner);
  }

  function enter({ racing: r = false, workout = null } = {}) {
    ensureHud();
    racing = r; nSegments = workout && workout.segments ? workout.segments.length : 0;
    cues.reset(); cues.prime();
    warn.classList.add('hidden'); banner.classList.add('hidden');
  }

  function onState(s) {
    ensureHud();
    const lost = s.dropouts || [];
    warn.classList.toggle('hidden', !lost.length);
    const html = lost.map(d => `<div>${esc(d.why === 'disconnected' ? STR.disconnected(sensorName(d.sensor)) : STR.noData(sensorName(d.sensor)))}</div>`).join('');
    if (warn.innerHTML !== html) warn.innerHTML = html;
    const ap = s.auto_pause || {};
    const text = s.state !== 'riding' ? ''
      : ap.paused ? STR.autoPaused
      : ap.off_because && ap.still_s > 3 ? (STR.noAutoPause[ap.off_because] || '') : '';
    banner.textContent = text;
    banner.classList.toggle('hidden', !text);
    banner.classList.toggle('soft', !ap.paused);
    cues.onState(s, nSegments, racing);
  }

  function summaryBlock(s) {
    const parts = [];
    if (s.moving_s != null && s.elapsed_s && s.moving_s < s.elapsed_s - 1) {
      parts.push(`<p class="hint">${STR.moving} <b>${clock(s.moving_s)}</b>${s.auto_pauses ? ` · ${STR.autoPauses(s.auto_pauses, clock(s.paused_s || 0))}` : ''}</p>`);
    }
    if (s.dropouts && s.dropouts.length) {
      parts.push(`<h3>${STR.dropoutsTitle}</h3><ul class="ra-drops">${s.dropouts.map(d =>
        `<li>${esc(STR.dropout(sensorName(d.sensor), d.why, clock(d.el), clock(d.s)))}</li>`).join('')}</ul>`);
    }
    return parts.length ? `<div class="ra-sum">${parts.join('')}</div>` : '';
  }

  // Settings: the cue controls (kept in this browser, saved as they change).
  function mountSettings(el) {
    if (!el) return;
    const c = cues.cfg, C = STR.cues;
    el.innerHTML = `<fieldset class="ra-cues"><legend>${C.title}</legend>
      <label class="check"><input type="checkbox" data-cue="on" ${c.on ? 'checked' : ''}> ${C.on}</label>
      <label>${C.style}<select data-cue="speech"><option value="1" ${c.speech ? 'selected' : ''}>${C.voiceBeeps}</option>
        <option value="0" ${c.speech ? '' : 'selected'}>${C.beepsOnly}</option></select></label>
      <label>${C.voice}<select data-cue="voice"></select></label>
      <label>${C.volume}<input type="range" min="0" max="1" step="0.05" data-cue="volume" value="${c.volume}"></label>
      <button type="button" data-cue="test">${C.test}</button>
      <p class="hint">${C.hint}</p></fieldset>`;
    const voiceSel = el.querySelector('[data-cue=voice]');
    const fillVoices = () => {
      const lang = cues.lang.slice(0, 2).toLowerCase();
      const vs = cues.voices().filter(v => v.lang.toLowerCase().startsWith(lang)).concat(cues.voices().filter(v => !v.lang.toLowerCase().startsWith(lang)));
      voiceSel.innerHTML = `<option value="">${esc(C.voiceDefault(cues.lang))}</option>` + vs.map(v =>
        `<option value="${esc(v.voiceURI)}" ${v.voiceURI === c.voice ? 'selected' : ''}>${esc(v.name)} (${esc(v.lang)})</option>`).join('');
      voiceSel.disabled = !cues.synth;
    };
    fillVoices();
    if (cues.synth && cues.synth.addEventListener) cues.synth.addEventListener('voiceschanged', fillVoices);
    el.querySelector('[data-cue=on]').onchange = (e) => { c.on = e.target.checked; cues.save(); if (c.on) cues.prime(); };
    el.querySelector('[data-cue=speech]').onchange = (e) => { c.speech = e.target.value === '1'; cues.save(); };
    voiceSel.onchange = () => { c.voice = voiceSel.value; cues.save(); };
    el.querySelector('[data-cue=volume]').oninput = (e) => { c.volume = Number(e.target.value); cues.save(); };
    el.querySelector('[data-cue=test]').onclick = () => {
      const was = c.on; c.on = true; cues.prime(); c.on = was;
      for (const k of [0, 1, 2]) cues.beep(880, 0.12, k * 0.5);
      cues.beep(1200, 0.4, 1.5);
      setTimeout(() => cues.say(C.testLine), 2100);
    };
  }

  // climb milestones (climb-milestones.js): spoken when the setting says so
  function setClimbVoice(on) { cues.climbVoice = !!on; if (on) cues.prime(); }
  const climbMilestone = (ev) => cues.climb(ev, racing);
  // eat & drink reminders (fuel.js): spoken when that setting says so, with Sound on, not in races
  function setFuelVoice(on) { cues.fuelVoice = !!on; if (on) cues.prime(); }
  const fuelReminder = (text) => { if (cues.fuelVoice && cues.sound.enabled && !racing) cues.say(text, 2); };

  return { enter, onState, summaryBlock, mountSettings, cues, strings: STR, setClimbVoice, climbMilestone, setFuelVoice, fuelReminder };
}
