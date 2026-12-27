# Development and testing

How simbici is put together, and how to test a change. Contributing (the CLA, changelog
fragments, translations) is in [CONTRIBUTING.md](../CONTRIBUTING.md).

- [How it works](#how-it-works)
- [Development and testing](#development-and-testing-1)
- [README screenshots](#readme-screenshots)

## How it works

```
┌──────────── browser (Three.js) ────────────┐      ┌────────── Python core ───────────┐
│ terrain tiles + imagery, road, trees, HUD   │◄────►│ aiohttp server: API, WebSocket,  │
│ workout & elevation charts, street photos   │  ws  │ tile proxy + disk cache          │
└─────────────────────────────────────────────┘      │ RideSession: physics, workout,   │
                                                     │   recording, trainer control     │
                                                     │ bleak: FTMS / HRS / CPS devices  │
                                                     └──────────────────────────────────┘
```

(HUD: the ride screen, the figures and panels drawn over the 3D view.)

- `simbici/ble/protocol.py`: FTMS / Heart Rate / Cycling Power byte parsing and control point
  commands.
- `simbici/ble/devices.py`: BLE connections with auto-reconnect, plus simulators.
- `simbici/physics.py`: power → speed (gravity, rolling resistance, aerodynamic drag with
  altitude, inertia).
- `simbici/accounts/`: the online accounts service (database and migrations, password rules,
  two-step login, Google/Microsoft sign-in, mail, pages, web app).
- `simbici/places.py`: the country and region of a route's start, for the grouped route list.
- `simbici/route.py`: GPX/TCX parsing, 10 m resampling, DEM fill, median + Gaussian elevation
  smoothing, grade lookup.
- `simbici/session.py`: the ride loop (4 Hz), trainer updates, workouts, recording, TCX.
- `simbici/race/`: competitions: `events.py` (events, categories, timing points),
  `engine.py` + `bots.py` (the race simulation, timing and scoring), `hub.py` (the race server,
  central or in-process), `client.py` (simbici talking to it), `profiles.py` (ProfileStore).
- `simbici/web/`: the 3D app (`world.js` renderer, `rider.js` cyclist with three levels of
  detail, `look.js` the rider's look and its editor, `app.js` UI, `street.js` photos,
  `race.js` events and races).
- `simbici/look.py`: validation of the look in settings and group rides.

Virtual speed comes from your power and the route's gradient, not from the trainer's flywheel,
so it's consistent across trainers.

## Development and testing

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                                  # unit + HTTP/WebSocket integration tests
.venv/bin/python scripts/smoke_browser.py         # headless Chrome: every sample route, a ride, no JS errors
.venv/bin/simbici serve --sim
```

- `tests/test_erg.py`: ERG at low cadence: easing after 2 s or a fast fall, full stops,
  rate-limited ramps back, workout step-ups, easing off = plain ERG, the simulated trainer
  stalling without easing and recovering with it, and what the ride records.
- `tests/test_controls.py`: Zwift controller messages, the handshake (fake BLE client),
  button actions, and presses reaching the ride over the WebSocket.
- `tests/test_accounts.py`: the accounts service: migrations, password rules, sign-up with
  email confirmation, logging in and out, sessions, changing and resetting passwords, two-step
  login, the security log, and Google/Microsoft sign-in (with a stand-in for the provider),
  over real HTTP (in-memory outbox, no network).
- `tests/test_accounts_manage.py`: managing the accounts service from `/admin`: the mail server
  settings (sealed password, precedence over the environment, a test email through the outbox
  and a stand-in SMTP server), the account list, invitations, confirmation links, moving and
  deleting accounts, the administrator role, and the form token and fresh-login checks.
- `tests/test_builder.py`: the route builder: the routing client (fake service), waypoint
  edits (node), link import limits (no private addresses, size, time, redirects), Strava /
  Komoot / RideWithGPS parsing, the climb library's integrity, and a built route getting the same
  points and fingerprint as the same road imported from a file.
- `tests/test_i18n.py`: translations: `scripts/i18n_check.py` on the repository (every key
  used exists in every language with the same placeholders, no hard-coded English in the UI),
  the checker on fixtures, `simbici/web/i18n.js` under node (placeholders, plurals, fallback,
  number formats) and the servers' Python helper.
- `tests/test_core.py`: protocol parsing, physics, routes, workouts, recording and TCX.
- `tests/test_workout_editor.py`: the workout editor: every built-in workout round-trips
  (`.zwo` → blocks → `.zwo` parses the same), validation messages, and the API (create, edit,
  update, export, read-only built-ins, path traversal, oversized and invalid input).
- `tests/test_workout_formats.py`: `.erg` / `.mrc` / FIT workouts: round trips against the
  editor model (every built-in, random workouts, several FTPs), FIT repeats, zones and watts,
  malformed and fuzzed files (a clear error, never a crash), size limits and the HTTP API.
- `tests/test_zones.py`: power / HR zones: defaults, edge cases, settings validation, time in
  zone, the lazy backfill of old rides, weekly totals, and zones.js agreeing with the server.
- `tests/test_server.py`: the browser's code paths over real HTTP and WebSocket: uploads every
  sample GPX and workout as multipart, rejects bad files with 400, rides a workout with
  simulated devices, then checks the saved activity and TCX.
- `tests/test_training.py`: training & progress: the power curve on known arrays, the FTP
  estimates, CTL/ATL/TSB against the reference recurrence, the ride index (incremental,
  rebuilt when missing, fast on 300 rides), plan scheduling and every adaptation rule, the off
  switch, and a plan workout ridden over the WebSocket.
- `tests/test_race_*.py`: competitions: events, profiles, the engine and bots, the race server
  (HTTP and websocket), the client, the UI's pure helpers, and `test_race_e2e.py` with the
  real parts together (in-process and over the network).
- `scripts/smoke_browser.py`: loads the real page in headless Chrome, builds the 3D world for
  every route, rides, ends the ride, races a ghost, makes a workout in the workout editor and
  rides it, turns training & progress on (Progress tab, a plan, today's workout) and off
  again, then rides a race against ~30 bots
  (waiting room, gun, leaderboard, follow a rider, abandon, watch), builds a route on the map
  (straight lines), saves and rides it, browses the famous climbs, and fails on any
  JavaScript error. Run it from pytest with
  `SIMBICI_BROWSER_TEST=1`.
- Run both locally before merging: `.venv/bin/python -m pytest -q`, then
  `.venv/bin/python scripts/smoke_browser.py`. The GitHub Actions workflows (the tests on
  Windows, macOS and Linux with Python 3.10 and 3.12, and the browser smoke test) no longer run
  on every push; start them by hand from the Actions tab (*Run workflow*) when needed.

Real Bluetooth hardware can't be tested in CI. After changing `simbici/ble/`, check with a
real trainer: `simbici scan`, then a short ride.

### Secret scanning

The **secret scan** workflow (`.github/workflows/secrets.yml`) runs
[gitleaks](https://github.com/gitleaks/gitleaks) over the whole git history on every pull
request and push to main, and fails if it finds an API key, token, private key or password.
Run the same check locally before pushing with `gitleaks git --config .gitleaks.toml .`
(install gitleaks from its releases page). Test fixtures that look like secrets are
allowlisted by their exact value in `.gitleaks.toml`. If it finds a real secret, **revoke or
rotate it at the provider first**: deleting it from git doesn't help once it has been pushed.

### The name, and the old one

The project was called openride. `simbici/names.py` holds both names and the helpers that keep
old installs and older peers working; nothing else should spell the old name
(`tests/test_rename.py` fails on a new mention outside its allowlist):

- `names.env("HOME")` reads a setting from the environment: `SIMBICI_HOME`, else the old
  `OPENRIDE_HOME`, else the default. Read every `SIMBICI_*` variable through it, never
  `os.environ` directly, so the old names keep working.
- `names.first(mapping, "simbici_x")` reads a cookie, header or key under the new name, else
  the old one; `names.wire(...)` is the old spelling, for what is sent to peers that may be
  older (header names, the accounts approval path).
- The data folder move is `config.migrate_home`; the browser's localStorage keys are copied by
  `web/storage-rename.js`.

## README screenshots

The pictures in the README are made by `scripts/readme_shots.py`: it starts `simbici serve
--sim` on a throw-away data folder (never `~/.simbici`), drives the app in headless Chrome at
1600×900 on the *high* graphics preset with a fixed look and settings, waits for the terrain,
imagery and scenery to finish loading before each shot, and saves them as JPEG in
`docs/readme/`. The routes need terrain and imagery tiles and OpenStreetMap scenery from the
network. Tiles and scenery are kept between runs in a cache folder (`--cache`, by default
`simbici-readme-shots-cache` in the system's temporary folder), and the scenery is downloaded
from each Overpass server in turn, so a busy server doesn't stop a run.

```bash
.venv/bin/python scripts/readme_shots.py                 # all of them
.venv/bin/python scripts/readme_shots.py --only track    # one or a few: see --help
```

The two pictures at the top of the README are `hero-road` (a road race up the last 2.4 km of
Mt Hotham, on a copy of the sample cut there, which reuses the sample's cached scenery) and
`hero-track` (a points race on the velodrome): `--only hero-road,hero-track`. The bots differ
from run to run in the road race, so look at the picture and run it again if it isn't right.

Look at every picture before committing it: nothing half-loaded, no overlays left open.

## How heavy the 3D view is

`scripts/bench.py` rides three sample routes (a town, a mountain pass, a coast) at each
graphics preset and prints, per run, the load time, draw calls, triangles, the JavaScript time
per frame (update and draw, mean and 95th percentile), geometries, textures and memory:

```bash
.venv/bin/python scripts/bench.py                                   # all routes and presets
.venv/bin/python scripts/bench.py --routes ebbetts-pass-east --quality tablet,medium --json out.json
```

Draw calls, triangles, geometries and textures are the same on any computer, so compare those
across runs anywhere; the times are this computer's. The first run of a route downloads its
scenery (`--cache` keeps it). When a load never finishes, it prints the requests still open and
how long image decoding takes. `--breakdown` lists the parts of the scene with the most triangles
(by the property of the world that holds their material). Put the numbers before and after in any PR about speed.
