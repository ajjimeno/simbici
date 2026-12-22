# Contributing to simbici

Thanks for helping! Bug reports, ideas and pull requests are welcome.

simbici is released under the [PolyForm Noncommercial License 1.0.0](LICENSE), and commercial
licenses are offered separately (see [COMMERCIAL.md](COMMERCIAL.md)). To keep that possible, every
contributor agrees to the Contributor License Agreement below before their first pull request is
merged.

## How to agree

When you open your first pull request, a bot comments on it with a link to the agreement.
Agree by replying to the pull request with exactly this sentence:

> I have read and agree to the simbici Contributor License Agreement, version 1.0.

You only do this once: the bot remembers it for your later pull requests. Reply `recheck` if
the check doesn't update.

If you contribute on behalf of an employer, make sure you are allowed to, or ask your employer to
contact the maintainers first.

## Before you send a pull request

- Run the tests: `python -m pytest -q` and `python scripts/smoke_browser.py`. GitHub Actions
  runs the tests on every pull request; the browser smoke test runs only locally.
- Changed the race server (`simbici/race/`)? `tests/test_race_model.py` plays random stories
  (sign-ups, reconnections, bans, restarts, time passing) against it and checks its rules after
  every step. For a longer hunt before you send it: `SIMBICI_RACE_STORIES=3000 python -m pytest
  -q tests/test_race_model.py` (a few minutes).
- Run `python scripts/i18n_check.py` after touching anything a person reads (pytest runs it too,
  in `tests/test_i18n.py`): every new text needs a key in every language. See
  [Translations](#translations).
- Keep changes focused, and describe what you changed and why.
- Add a changelog entry: `changes/<branch>.md` (see [changes/README.md](changes/README.md)).
  The tests fail on a branch that changes the app without one.
- Don't commit secrets: no API keys or tokens.

## Translations

simbici's text lives in locale files, one per language, and English (`en.json`) is the source
of truth:

- `simbici/web/locales/<lang>.json`: the browser app (main window, phone companion, workout
  editor, route builder, races...). Used through `simbici/web/i18n.js`.
- `simbici/locales/<lang>.json`: what the servers render: the accounts site and its emails, the
  race server's pages. Used through `simbici/i18n.py`.

Keys are nested and namespaced by area (`routes.build.save`, `hud.metric.cadence`,
`accounts.login.title`). Placeholders are named, `{name}`; plurals are objects with the forms
of [Intl.PluralRules](https://developer.mozilla.org/docs/Web/JavaScript/Reference/Global_Objects/Intl/PluralRules)
(`"one"`, `"other"`, ...) chosen by `{count}`:

```json
"laps": { "one": "{count} lap", "other": "{count} laps" }
```

### Adding or changing a text

1. Add the key to `en.json`, then to every other language (`es.json`...). Use the cycling words
   already in that file (Spanish: potencia, cadencia, desnivel, rodillo, pulsómetro, marcha
   virtual, salida; FTP, TSS, ERG and W/kg stay as they are).
2. Use it from the code:
   - JavaScript: `import { t, fmt } from './i18n.js'` then `t('routes.import.done', { name })`;
     numbers and dates with `fmt.num(v, 1)`, `fmt.date(d)` so they follow the language.
     Distances, speeds, heights, weights and temperatures go through `fmt.distance(m)`,
     `fmt.speed(kmh)`, `fmt.elevation(m)`, `fmt.weight(kg)`, `fmt.temp(c)`, `fmt.climbRate(mh)`:
     they take metric values and show them in the rider's units (metric or imperial). A
     placeholder then holds the number with its unit (`{dist}`, not `{km} km`). Form fields for
     such values use `unitInput()` / `readUnitInput()`, which keep what is saved metric.
     Values from users go through `esc()` before going into HTML, as before.
   - Static HTML: `data-i18n="key"` (text), `data-i18n-html` (text with markup),
     `data-i18n-title`, `data-i18n-placeholder`, `data-i18n-aria-label`.
     `data-i18n-skip` marks something that is never translated (the logo).
   - A view rendered from JS draws again on `onLanguageChange(() => ...)`, which also runs when
     the units change. A unit label in static HTML is `<small data-unit="speed">km/h</small>`.
   - Python pages and emails: `from simbici.i18n import tr` then `tr("accounts.login.title")`
     (the request's language is picked by `language_middleware`).
   - API errors the browser shows: `api_error("no_file", "No file uploaded")` on the server,
     `errors.no_file` in `simbici/web/locales/*.json`, and `errorText(body)` in the browser.
   - Logs, CLI output and data (route, workout, rider names) are not translated.
3. Run `python scripts/i18n_check.py`. It fails on keys missing from a language, placeholders
   or markup that differ from English, plural forms in one language only, and English text
   added to UI code without a key. It also lists keys nothing uses (a warning: delete them).
   When it flags something that really must stay as it is (a brand, a unit), add a line to
   `scripts/i18n_allowlist.txt`: `<file glob> :: <exact text>` (or `<text start>*`).

A key missing from a translation falls back to English at run time (and is logged once on the
console when simbici runs on localhost), but the check, and so `pytest`, fails, so a pull
request can't leave a language behind.

### Adding a language

1. Copy `simbici/web/locales/en.json` and `simbici/locales/en.json` to `<code>.json` (an
   ISO 639-1 code such as `fr`) and translate every value; keep keys and `{placeholders}`.
2. Add it to `LANGUAGES` in `simbici/web/i18n.js` and `simbici/i18n.py` (its own name, like
   `"fr": "Français"`), and plural rules to `_plural` in `simbici/i18n.py` if they differ from
   English.
3. Run `python scripts/i18n_check.py` and `python -m pytest tests/test_i18n.py`, then look at
   the app in that language: longer words can overflow buttons.

---

## simbici Contributor License Agreement, version 1.0

This agreement is between you ("You") and Antonio Jimeno Yepes and Maika Vicente Navarro
(together, "the Maintainers"), the copyright holders of simbici. It covers anything You submit to
the project, such as code, documentation, assets or data. Each such submission is a "Contribution".

1. **Copyright license.** You grant the Maintainers, jointly and each of them, and anyone the
   Maintainers license simbici to, a perpetual, worldwide, non-exclusive, royalty-free,
   irrevocable license to:
   - use, copy, modify, publicly display and distribute Your Contributions;
   - sublicense them, including under the PolyForm Noncommercial License, under commercial
     licenses, or under any other license.

   **Relicensing.** The Maintainers may relicense Your Contributions in the future. You keep your
   own copyright in your Contributions and may use them however you like.

2. **Patent license.** You grant the same parties a perpetual, worldwide, non-exclusive,
   royalty-free, irrevocable license to any patent claims You can license that are necessarily
   infringed by Your Contribution, alone or combined with simbici. This license covers making,
   using, selling, offering for sale, importing and otherwise transferring the Contribution.

3. **Your promises.** You confirm that:
   - each Contribution is your original work, or you have the right to submit it under these
     terms;
   - if your employer has rights to your work, it has allowed you to make the Contribution;
   - to your knowledge, the Contribution does not infringe anyone else's rights.

   **Third-party material.** If any part of a Contribution is not your own work, say so, together
   with its license, when You submit it.

4. **No obligation.** The Maintainers do not have to use any Contribution.

5. **No warranty.** Contributions are provided "as is", without warranty of any kind, except for
   the promises in section 3.

6. **Successors.** The Maintainers may transfer the rights under this agreement to a successor,
   for example a company or foundation that takes over simbici.
