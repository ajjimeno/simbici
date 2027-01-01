"""Browser smoke test: runs the real app in headless Chrome and fails on any JS error.

  python scripts/smoke_browser.py [--chrome PATH] [--shots DIR] [--quality low|medium|high]

CI runners have 2 CPUs and software GL, so CI uses --quality low --max-fps 5 --window 800,450
(see .github/workflows/browser.yml, run by hand from the Actions tab).

It starts `simbici serve --sim` with a throw-away data folder, uploads every
sample GPX and workout through the HTTP API, then in Chrome:
  * loads the page and checks the menu, routes and workouts render
  * selects every route (3D world + preview) and checks the route geometry loads
  * climb signs: a route with a categorised climb has a sign every km and a summit sign,
    batched (with --shots: a sign, and the rider braking and leaning through the sharpest bend)
  * starts a ride with a workout, checks the HUD updates (W′bal and TSS too) and the rider moves
  * ends the ride and opens the saved activity
  * makes a workout in the workout editor, saves it, reopens it and rides it
  * races a ghost of that ride
  * training & progress: turns it on, opens the Progress tab, starts a plan, finds today's
    workout on the Workouts tab, quits the plan and turns it off again
  * goals & achievements: the first ride's summary shows what it earned; the Rider tab shows
    the achievements, a weekly goal drawn as rings, "Your look" greys out locked items
    ("Unlock: ..."); turned off, all of it disappears
  * rides a route with a 200 W pacer: it is drawn in 3D with its name tag, the HUD shows the
    gap and it changes, +5% on the fly, and the summary has the time against it; on that ride
    ERG at 450 W stalls the simulated legs and the HUD shows ERG easing off
  * a test ride ('Not saved' on the HUD) and an ordinary ride discarded at the end: no activity saved
  * ride assist: stops pedalling on the simulator and sees the ride auto-pause (the clock
    stops) and resume, drops the simulated HR strap and sees the HUD name it and clear it,
    finds the dropout and the auto-pause in the summary; checks the workout audio cues
  * handlebar: picks a route, rides, uses the ride screen's controls, ends and saves the ride and
    answers a question with controller buttons only
  * competitions: creates a road race with ~30 bots on a sample route (in-process race
    server), joins a private ride with its invite code, signs up from the Events tab, rides
    it from the waiting room through the gun, checks the leaderboard and the competitors in
    3D, sends a preset message, follows a bot, abandons, then watches the race as a
    spectator and leaves
  * track mode: the velodrome behind the Track tab, the rider on the track bike (sprint drops
    and a rear disc for a flying 200), then the derny pacing a workout with the rider behind it,
    then a 2-lap scratch race against 4 bots: the bots in 3D with their name labels, the race
    panel's standings and the result in the summary
  * route builder: draws a route with three points (straight lines: no routing service is
    contacted), undo / redo, saves it, rides it; then browses the famous-climb library
  * languages: switches to Español in the Rider tab (no reload), opens every tab, the workout
    editor and a short ride, checks the text is Spanish and no translation key shows, then
    switches back to English
  * units: switches to imperial in the Rider tab (no reload), sees miles / mph / lb in the HUD
    labels, the ride history and the weight fields, saves the untouched form and finds the
    weights still exactly the same kg, then switches back to metric
  * ride screen text size: Extra large in the Rider tab (no reload); on a ride at 1366×768 and
    1280×720 the top bar stays inside the window and the panels start under it; back to Normal
  * phone companion: turns it on in the Rider tab (listening on 127.0.0.1 only here, so no
    firewall prompt), pairs a second, phone-sized page through the QR code's URL, shifts a gear
    and pauses / resumes from the phone and sees it on the desktop HUD, ends the ride from the phone
  * backup & restore: downloads a backup from the Rider tab, starts a second simbici on a fresh
    data folder, restores the file there through its Rider tab and finds the routes and rides
Any uncaught exception or console.error (other than missing map tiles) fails the run.
Needs Google Chrome / Chromium. Map tiles need internet, but missing tiles don't fail it.
"""
from __future__ import annotations

import argparse
import asyncio
import atexit
import base64
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import aiohttp


# Every Chrome and server this script starts, so that none outlives it: a run stopped by a
# timeout or Ctrl-C would otherwise leave a headless Chrome rendering in software, using several
# CPU cores, until someone notices.
_CHILDREN: list[subprocess.Popen] = []


def _spawn(cmd, **kw) -> subprocess.Popen:
    proc = subprocess.Popen(cmd, start_new_session=True, **kw)   # its own group: helpers go with it
    _CHILDREN.append(proc)
    return proc


def _reap() -> None:
    for proc in _CHILDREN:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                proc.kill()


def _on_signal(signum, _frame):
    _reap()
    raise SystemExit(128 + signum)

ROOT = Path(__file__).resolve().parent.parent


def find_chrome(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "msedge"):
        p = shutil.which(name)
        if p:
            return p
    for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if os.path.exists(p):
            return p
    return None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, timeout: float = 30) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"{url} did not come up")


def upload(base: str, kind: str, path: Path) -> dict:
    boundary = "----simbicismoke"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{base}/api/{kind}", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def busy_factor() -> float:
    """How many times longer to wait on this computer: 1 while the load is under half the CPUs
    it has, then twice the load per CPU (a load of 50 on 20 CPUs: 5), at most 8. Twice: the
    page renders in software (SwiftShader) and competes for every CPU with the load."""
    try:
        per_cpu = os.getloadavg()[0] / (os.cpu_count() or 1)
    except (AttributeError, OSError):       # Windows has no load average
        return 1.0
    return round(min(8.0, max(1.0, 2 * per_cpu)), 1)


class Browser:
    """A headless Chrome driven over the DevTools protocol (also used by readme_shots.py).
    ``gl``: "swiftshader" renders WebGL in software (the same everywhere, CI included); "gpu"
    uses this computer's graphics card (much faster, for screenshots)."""

    def __init__(self, chrome: str, workdir: Path, size: str = "1600,900", gl: str = "swiftshader"):
        self.slow = 1.0          # every wait (until) is this many times longer: --slow, for a busy computer
        self.port = free_port()
        # (software compositing too: on WSL the compositor otherwise goes through the shared GPU, and a
        # busy GPU, e.g. a training job, stalls the page for seconds)
        angle = (["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-gpu-compositing"] if gl == "swiftshader"
                 else ["--enable-gpu"])
        self.proc = _spawn([chrome, "--headless=new", f"--remote-debugging-port={self.port}", "--no-sandbox",
                                      *angle, "--ignore-gpu-blocklist",
                                      # don't wait for a desktop keyring over D-Bus: with a session bus but no
                                      # keyring answering, Chrome's network service hangs and no page ever loads
                                      "--password-store=basic", "--use-mock-keychain",
                                      f"--window-size={size}", f"--user-data-dir={workdir / 'chrome'}", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.errors: list[str] = []
        self.n = 0
        self.pending: dict[int, asyncio.Future] = {}

    async def start(self):
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=2))
                break
            except Exception:
                await asyncio.sleep(0.2)
        page = [t for t in tabs if t["type"] == "page"][0]
        self.session = aiohttp.ClientSession()
        self.ws = await self.session.ws_connect(page["webSocketDebuggerUrl"], max_msg_size=0)
        self.reader = asyncio.create_task(self._read())
        for m in ("Runtime.enable", "Log.enable", "Page.enable"):
            await self.cmd(m)
        await self.cmd("Emulation.setDeviceMetricsOverride", width=1600, height=900, deviceScaleFactor=1, mobile=False)

    async def _read(self):
        async for m in self.ws:
            d = json.loads(m.data)
            if "id" in d and d["id"] in self.pending:
                fut = self.pending.pop(d["id"])
                if not fut.done():   # a late reply to a command that already timed out
                    fut.set_result(d)
            elif d.get("method") == "Runtime.exceptionThrown":
                ex = d["params"]["exceptionDetails"]
                self.errors.append("exception: " + ex.get("exception", {}).get("description", ex.get("text", "?"))[:500])
            elif d.get("method") == "Runtime.consoleAPICalled" and d["params"]["type"] == "error":
                self.errors.append("console.error: " + " ".join(str(a.get("value", a.get("description", ""))) for a in d["params"]["args"])[:500])
            elif d.get("method") == "Log.entryAdded":
                e = d["params"]["entry"]
                url = e.get("url", "")
                if e["level"] == "error" and "/tiles/" not in url and "favicon" not in url:
                    self.errors.append(f"log: {e['text'][:300]} {url}")

    async def cmd(self, method, timeout: float = 90, **params):
        self.n += 1
        f = asyncio.get_running_loop().create_future()
        self.pending[self.n] = f
        await self.ws.send_str(json.dumps({"id": self.n, "method": method, "params": params}))
        r = await asyncio.wait_for(f, timeout)
        if "error" in r:
            raise RuntimeError(f"{method}: {r['error']}")
        return r.get("result", {})

    async def js(self, expr: str):
        r = await self.cmd("Runtime.evaluate", expression=f"(async () => {{ {expr} }})()", awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise AssertionError("JS failed: " + r["exceptionDetails"].get("exception", {}).get("description", "?"))
        return r["result"].get("value")

    async def until(self, expr: str, timeout: float = 30, what: str = "", diag: str = ""):
        """Wait for ``expr``; on a timeout the message carries ``diag`` (a JS expression)
        evaluated then, so a failure says which part was missing."""
        t0, timeout = time.time(), timeout * self.slow
        while time.time() - t0 < timeout:
            try:
                if await self.js(f"return !!({expr});"):
                    return
            except RuntimeError as e:     # asked while the page reloads: ask again once it is back
                if "navigated or closed" not in str(e) and "context" not in str(e).lower():
                    raise
            await asyncio.sleep(0.25)
        state = ""
        if diag:
            try:
                state = f" ({await self.js(f'return JSON.stringify({diag});')})"
            except Exception as e:
                state = f" (state unavailable: {e})"
        raise AssertionError(f"timed out waiting for {what or expr}{state}")

    async def shot(self, path: Path):
        """Best effort: screenshots are a debugging aid, and with software GL on a 2-CPU CI
        runner a frame of the ride can take longer to composite than we want to wait."""
        try:
            r = await self.cmd("Page.captureScreenshot", timeout=30, format="png")
            path.write_bytes(base64.b64decode(r["data"]))
        except (asyncio.TimeoutError, TimeoutError):
            print(f"  (screenshot {path.name} skipped: renderer too slow)")

    async def close(self):
        try:
            self.reader.cancel()
            await self.ws.close()
            await self.session.close()
        finally:
            self.proc.terminate()


class Tab(Browser):
    """Another page in the same Chrome (the phone companion), driven the same way."""

    def __init__(self, parent: Browser):
        self.port, self.proc, self.errors, self.n, self.pending = parent.port, None, parent.errors, 0, {}
        req = urllib.request.Request(f"http://127.0.0.1:{parent.port}/json/new?about:blank", method="PUT")
        self.target = json.load(urllib.request.urlopen(req, timeout=10))

    async def start(self, width: int = 390, height: int = 844):
        self.session = aiohttp.ClientSession()
        self.ws = await self.session.ws_connect(self.target["webSocketDebuggerUrl"], max_msg_size=0)
        self.reader = asyncio.create_task(self._read())
        for m in ("Runtime.enable", "Log.enable", "Page.enable"):
            await self.cmd(m)
        await self.viewport(width, height)
        await self.cmd("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)

    async def viewport(self, width: int, height: int):
        await self.cmd("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2, mobile=True,
                       screenOrientation={"type": "portraitPrimary" if height > width else "landscapePrimary",
                                          "angle": 0 if height > width else 90})

    async def close(self):
        try:
            self.reader.cancel()
            await self.ws.close()
            await self.session.close()
        finally:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/close/{self.target['id']}", timeout=5)
            except Exception:
                pass


async def ws_command(base: str, cmd: dict) -> None:
    """Send one command to the ride over the server's WebSocket (not through the page)."""
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(base.replace("http", "ws", 1) + "/ws") as w:
            await w.send_json(cmd)
            await asyncio.sleep(0.3)


async def smoke(chrome: str, workdir: Path, shots: Path | None, quality: str = "medium", max_fps: int = 0,
                window: str = "1600,900", slow: float = 1.0) -> list[str]:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    # SIMBICI_KEEP_AWAKE=off: the smoke never keeps this computer awake (no caffeinate)
    env = dict(os.environ, SIMBICI_HOME=str(workdir / "home"), SIMBICI_COMPANION_BIND="127.0.0.1", SIMBICI_KEEP_AWAKE="off", SIMBICI_SAMPLES="0")
    (workdir / "home").mkdir(parents=True, exist_ok=True)       # the phone companion on a free port
    (workdir / "home" / "companion.json").write_text(json.dumps({"enabled": False, "port": free_port()}), encoding="utf-8")
    # Log to a file, not a pipe: an unread pipe fills after ~64 KB of access-log lines and then
    # blocks the server's next log write, freezing the whole server mid-test.
    logf = open(workdir / "server.log", "w+", encoding="utf-8")
    srv = _spawn([sys.executable, "-m", "simbici", "-v", "serve", "--sim", "--no-browser", "--port", str(port)],
                           env=env, cwd=ROOT, stdout=logf, stderr=subprocess.STDOUT, text=True)
    b = None
    failed = False
    try:
        wait_http(base + "/")
        # no OpenStreetMap downloads from CI: they are slow and the public servers are shared
        urllib.request.urlopen(urllib.request.Request(base + "/api/settings", data=json.dumps({"scenery_from_osm": False, "water_from_overture": False, "language": "en", "units": "metric"}).encode(),
                                                      method="PUT", headers={"Content-Type": "application/json"}))
        samples = sorted((ROOT / "simbici" / "samples").glob("*.gpx"))
        for g in samples:
            r = upload(base, "routes", g)
            print(f"  uploaded {r['name']}: {r['distance_m'] / 1000:.1f} km, {r['ascent_m']:.0f} m")
        b = Browser(chrome, workdir, window)
        b.slow = slow
        await b.start()
        # the app reads its render quality from localStorage at startup
        await b.cmd("Page.addScriptToEvaluateOnNewDocument",
                    source=f"localStorage.setItem('simbici.quality', {json.dumps(quality)});"
                           f"window.__smokeSlow = {slow};"
                           f"localStorage.setItem('simbici.maxfps', '{max_fps}');"
                           # a stand-in Screen Wake Lock that counts what the app holds
                           "window.__wake = { requests: 0, held: 0 };"
                           "Object.defineProperty(navigator, 'wakeLock', { configurable: true, value: { async request(type) {"
                           " window.__wake.requests++; window.__wake.held++;"
                           " return { type, released: false, addEventListener() {}, async release() {"
                           " if (!this.released) { this.released = true; window.__wake.held--; } } }; } } });"
                           # record main-thread blocks (>50 ms) to explain slowness on CI
                           "window.__long = [];"
                           "try { new PerformanceObserver(l => { for (const e of l.getEntries())"
                           " window.__long.push([Math.round(e.startTime), Math.round(e.duration)]); })"
                           ".observe({ type: 'longtask', buffered: true }); } catch (e) {}")
        await b.cmd("Page.navigate", url=base + "/")
        await b.until("window.simbici && window.simbici.app.routes.length", 60, "app boot")
        # the first time: the tour (tour.js) opens by itself; walk it to the end
        await b.until("document.querySelector('#tour .tour-note h3')", 200, "the first-ride tour",
                      diag="JSON.stringify({tour: window.simbici.app.tourState, modals: [...document.querySelectorAll('.modal:not(.hidden)')].map(m => m.id),"
                           " riding: window.simbici.app.riding, seen: localStorage.getItem('simbici.tour')})")
        steps = []
        for _ in range(20):
            if not await b.js("return !!document.querySelector('#tour');"):
                break
            steps.append(await b.js("return document.querySelector('#tour .tour-note h3').textContent + (document.querySelector('#tour').classList.contains('no-spot') ? '' : '*');"))
            await b.js("document.querySelector('#tour [data-go=\"1\"]').click();")
            await asyncio.sleep(0.2)
        assert not await b.js("return !!document.querySelector('#tour');"), "the tour didn't close"
        assert len(steps) == 10 and sum(s.endswith('*') for s in steps) >= 6, f"tour steps: {steps}"
        assert await b.js("return localStorage.getItem('simbici.tour');") == "1"
        await b.js("document.querySelector('[data-tab=routes]').click();")
        print(f"  first-ride tour: {len(steps)} steps ({', '.join(steps[:4])} …)")
        n = await b.js("return document.querySelectorAll('#route-list .card').length;")
        assert n == len(samples), f"{n} route cards for {len(samples)} routes"
        nw = await b.js("return document.querySelectorAll('#workout-list .card').length;")
        assert nw >= 8, f"only {nw} workout cards"
        ids = await b.js("return window.simbici.app.routes.map(r => r.id);")
        for rid in ids:
            await b.js(f"document.querySelector('#route-list .card[data-id=\"{rid}\"]').click();")
            await b.until(f"window.simbici.world.routeId === '{rid}' && window.simbici.world.geo", 30, f"route {rid} in 3D")
            name = await b.js("return window.simbici.app.route.name;")
            print(f"  3D world built for {name}")
        # ride a route with a climb (the climb panel is checked): not a flat one by the sea
        hill = await b.js("return (window.simbici.app.routes.find(r => /Mt Hamilton/.test(r.name)) || {}).id || null;")
        assert hill, "no Mt Hamilton sample route"
        await b.js(f"document.querySelector('#route-list .card[data-id=\"{hill}\"]').click();")
        await b.until(f"window.simbici.world.routeId === '{hill}' && window.simbici.world.geo", 30, "the climbing route in 3D")
        await asyncio.sleep(3)
        if shots:
            await b.shot(shots / "smoke-menu.png")
        await climb_signs_step(b, shots)
        # the Ride bar shows only on the tabs where a ride is set up
        bar = "return !document.querySelector('#menu > footer').classList.contains('hidden');"
        for tab, want in (("devices", False), ("activities", False), ("routes", True)):
            await b.js(f"document.querySelector('[data-tab={tab}]').click();")
            assert await b.js(bar) is want, f"Ride bar on the {tab} tab: expected {want}"
        print("  Ride bar only on the ride setup tabs")
        # Repeat: the choices fit the route (laps on a loop, out and back on a point-to-point
        # one), "End at the top" only with two or more, and the selection shows the total
        rep = await b.js("""
          const sel = document.querySelector('#repeat'), r = window.simbici.app.route, was = sel.value;
          const opts = [...sel.options].map(o => o.value);
          const pick = r.loop ? 'lap3' : 'oab2';
          sel.value = pick; sel.dispatchEvent(new Event('change'));
          const top = !document.querySelector('#end-at-top-box').classList.contains('hidden');
          const text = document.querySelector('#selection').textContent;
          sel.value = was; sel.dispatchEvent(new Event('change'));
          return {loop: !!r.loop, opts, top, text, back: sel.value === was};""")
        want = ["lap1", "lap2", "lap3", "lap4", "lap5", "lap0"] if rep["loop"] else ["once", "oab1", "oab2", "oab3", "oab4", "oab5", "oab0"]
        assert rep["opts"] == want and rep["back"], f"Repeat choices: {rep}"
        assert rep["top"] is (not rep["loop"]), f"End at the top shown: {rep}"
        assert ("3 laps" if rep["loop"] else "2 times") in rep["text"], f"selection: {rep['text']}"
        print(f"  Repeat: {rep['text'][:80]}")
        # Ride a part (ride-part.js): From the foot of a later climb, the selection names the part
        # and the server lists ghosts for it; then back to the whole route
        part = await b.js("""
          const box = document.querySelector('#part-box'), f = document.querySelector('#part-from'), to = document.querySelector('#part-to');
          if (box.classList.contains('hidden')) return {shown: false};
          const froms = [...f.options].map(o => o.textContent);
          f.value = f.options[f.options.length - 1].value; f.dispatchEvent(new Event('change'));
          const text = document.querySelector('#selection').textContent;
          const c = window.simbici.app.repeatChoice(window.simbici.app.route);
          const g = await fetch('/api/ghosts?' + window.simbici.app.ghostQuery(window.simbici.app.routeId, c));
          f.value = '0'; f.dispatchEvent(new Event('change'));
          return {shown: true, froms, text, part: c.part, ghosts: g.status, whole: !window.simbici.app.repeatChoice(window.simbici.app.route).part};""")
        assert part["shown"] and len(part["froms"]) >= 2 and part["part"] and part["ghosts"] == 200 and part["whole"], f"Ride a part: {part}"
        assert "(km " in part["text"], f"part selection: {part['text']}"
        print(f"  Ride a part: {part['text'][:90]}")
        # Time & food (estimate.py): the riding time, the climbs, the fuel
        await b.js("document.querySelector('#btn-estimate').click();")
        await b.until("document.querySelector('#est-dialog .est-stats b')", 30, "the Time & food estimate")
        est = await b.js("return document.querySelector('#est-dialog .est-stats').textContent.replace(/\\s+/g, ' ').trim();")
        assert " h " in est and "kJ" in est, f"estimate: {est}"
        await b.js("document.querySelector('#est-close').click();")
        print(f"  Time & food: {est[:90]}")
        # Fly over: the menu steps aside, the point runs along the route, Esc brings the menu back
        await b.js("document.querySelector('#btn-fly').click();")
        await b.until("document.body.classList.contains('flying') && window.simbici.world.dist > 50"
                      " && /of|de/.test(document.querySelector('#fly-at').textContent)", 60, "the flyover to move")
        fly = await b.js("return document.querySelector('#fly-at').textContent;")
        await b.js("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));")
        await b.until("!document.body.classList.contains('flying') && window.simbici.world.dist === 0"
                      " && window.simbici.world.rider.visible && document.querySelector('#fly-box').classList.contains('hidden')", 10, "the flyover to stop")
        print(f"  flew over the route: {fly}, stopped with Esc")
        # ride with a workout
        await b.js("""
          document.querySelector('[data-tab=workouts]').click();
          [...document.querySelectorAll('#workout-list .card')].find(c => c.textContent.includes('Sweet Spot')).click();
          document.querySelector('#btn-ride').click();""")
        # auto-start waits for terrain; press Start like a rider who doesn't want to wait
        await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "ride to open")
        await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
        await b.until("window.simbici.app.last.state === 'riding'", 30, "ride to start")
        await b.until("window.__wake.held === 1", 10, "a screen wake lock during the ride")
        await b.until("window.simbici.app.last.distance > 5 && window.simbici.world.dist > 1", 40, "rider to move")
        # ride sounds: the audio graph exists and follows the speed (browsers may keep it suspended without a real click)
        snd = await b.js("const s = window.simbici.sound; return [!!s.ctx, s.ctx ? s.ctx.state : null, s.ctx ? s.windGain.gain.value : 0];")
        assert snd[0], f"no audio graph: {snd}"
        print(f"  ride sound: {snd[1]}")
        hud = await b.js("return [document.querySelector('#m-power').textContent, document.querySelector('#wk-target').textContent];")
        assert hud[0] != "0" and "W" in hud[1], f"HUD not updating: {hud}"
        await b.until("!document.querySelector('#climb-panel').classList.contains('hidden') && /to the top|starts in/.test(document.querySelector('#climb-panel').textContent)",
                      20, "climb panel on the HUD")
        # climb milestones: ticks on a categorised climb's bar; a milestone badge on the panel
        # (injected: the smoke ride is too short to pass 10 % of a real climb)
        ticks = await b.js("""const c = window.simbici.app.last.climb;
          return c && c.phase === 'on' && c.category !== 'Uncategorised' ? document.querySelectorAll('#climb-panel .cm-tick').length : null;""")
        assert ticks in (None, 9), f"{ticks} milestone ticks on the climb bar"
        await b.js("window.simbici.showClimbMilestone({ kind: 'mark', pct: 30, to_go_m: 2100, time_s: 200, pb_s: 400, vs_pb_s: -15 });")
        await b.until("/30% · 2.1 km to go/.test(document.querySelector('#climb-panel .cm-badge.show').textContent)"
                      " && !document.querySelector('#climb-panel').classList.contains('hidden')", 10, "climb milestone badge")
        print(f"  climb milestone badge shown{'' if ticks is None else ', 9 ticks on the climb bar'}")
        # a handlebar controller button, injected the way the server receives presses: from here,
        # not from inside the headless browser, whose new connections can fail under load
        # (3 tries of 15 s, never a hang)
        press = "not sent"
        for k in range(3):
            try:
                await asyncio.wait_for(ws_command(base, {"cmd": "button", "button": "shift_up_right"}), 15)
                press = f"sent (try {k + 1})"
                break
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
                press = f"no connection (try {k + 1}: {type(e).__name__})"
                await asyncio.sleep(1)
        await b.js(f"window.__press = {json.dumps(press)};")
        await b.until("document.querySelector('#gear').textContent.includes('13')", 90, "controller shift on the HUD",
                      diag="JSON.stringify({press: window.__press, gear: document.querySelector('#gear').textContent})")
        await b.until("/Z\\d/.test(document.querySelector('#m-wkg').textContent) && document.querySelector('#m-wkg .zpill')", 10, "power zone on the HUD")
        await b.until("!document.querySelector('#m-wbal-box').classList.contains('hidden') && /^\\d+$/.test(document.querySelector('#m-wbal').textContent)"
                      " && !document.querySelector('#m-load-box').classList.contains('hidden') && /NP/.test(document.querySelector('#m-load-sub').textContent)",
                      10, "W′bal and TSS on the HUD")
        # the page hears of the press on its socket, which can be reconnecting under load (the gear
        # still comes with the next state): pressed again (one gear more) if it missed it
        seen = "(window.simbici.app.lastButton || '').startsWith('shift_up_right')"
        for k in range(3):
            try:
                await b.until(seen, 10, "controller press in the UI")
                break
            except AssertionError:
                if k == 2:
                    raise
                print(f"  the page missed the controller press: pressed again (try {k + 2})")
                try:
                    await asyncio.wait_for(ws_command(base, {"cmd": "button", "button": "shift_up_right"}), 15)
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                    pass
        await asyncio.sleep(4)
        if shots:
            await b.shot(shots / "smoke-ride.png")
        await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
        await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#sum-detail')", 60, "summary")
        # the workout's execution score (execution.py) heads its intervals
        await b.until("/^\\d+$/.test((document.querySelector('#summary .exec-score') || {}).textContent || '')", 10, "the workout's execution score")
        print("  execution score:", await b.js("return document.querySelector('#summary .exec').textContent.replace(/\\s+/g, ' ').trim();"))
        if shots:
            await b.js("document.querySelector('#summary .exec').scrollIntoView({block: 'center'});")
            await b.shot(shots / "workout-score.png")
        await b.until("window.__wake.held === 0 && window.__wake.requests >= 1", 10, "the wake lock released after the ride")
        print("  screen wake lock held during the ride, released after it")
        # goals & achievements (on by default): the first ride earns "First pedal strokes"
        await b.until("/First pedal strokes/.test((document.querySelector('#mot-sum') || {}).textContent || '')", 20, "achievement in the summary")
        if shots:
            await b.shot(shots / "motivation-summary.png")
        print("  summary:", await b.js("return document.querySelector('#mot-sum h3').textContent;"))
        await b.js("document.querySelector('#sum-detail').click();")
        await b.until("document.querySelector('#act-chart') && document.querySelectorAll('table.iv tr').length > 1", 20, "activity view")
        await b.until("document.querySelectorAll('#summary .zones-sum .zrow').length >= 7", 10, "time in zone in the activity view")
        await b.until("/W′bal/.test(document.querySelector('#summary .stats').textContent)"
                      " && document.querySelectorAll('#summary details.explain dt').length >= 4", 10, "W′bal and its explanation in the activity view")
        await b.until("document.querySelector('#activity-list .zstrip i')", 10, "time in zone in the Activities list")
        await b.until("document.querySelector('#summary [data-upload=strava]') && document.querySelector('#summary [data-upload=intervals]')", 10, "upload buttons")
        await b.until("/not connected|add your API/.test(document.querySelector('#strava-state').textContent)", 10, "Strava status in settings")
        print("  ride recorded and activity view rendered")
        # race that ride as a ghost on the same route
        await b.js("document.querySelector('#act-close').click();")
        await b.until("!document.querySelector('.ghost-pick').classList.contains('hidden') && document.querySelector('#ghost').value", 20, "ghost offered")
        await b.js("document.querySelector('#btn-ride').click();")
        await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "ghost ride to open")
        await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
        await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.ghost", 30, "ghost in the ride state")
        await b.until("!document.querySelector('#m-ghost-box').classList.contains('hidden') && /[0-9]:[0-9]{2}|done/.test(document.querySelector('#m-ghost').textContent)"
                      " && window.simbici.world.ghost && window.simbici.world.ghost.visible", 30, "ghost on the HUD and in 3D")
        await asyncio.sleep(3)
        if shots:
            await b.shot(shots / "smoke-ghost.png")
        await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
        await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#sum-close')", 60, "ghost ride summary")
        await b.js("document.querySelector('#sum-close').click();")
        await b.until("window.simbici.world.ghost.visible === false && !document.querySelector('#menu').classList.contains('hidden')", 10, "back to the menu")
        print("  raced the recorded ride as a ghost")
        if shots:
            await b.shot(shots / "smoke-activity.png")
        await workout_editor_step(b, shots)
        await training_step(b, shots)
        await motivation_step(b, shots)
        await pacer_step(b, shots)
        await test_ride_step(b)
        await handlebar_step(b, shots)
        await ride_assist_step(b, shots)
        await track_step(b, shots)
        await race_step(b, ids, shots)
        await builder_step(b, shots)
        await companion_step(b, shots)
        await i18n_step(b, shots)
        await units_step(b, shots)
        await hud_text_step(b, shots)
        await backup_step(b, workdir, shots, len(samples))
        return b.errors
    except Exception:
        if b:
            try:
                print("main-thread long tasks:", await b.cmd("Runtime.evaluate", timeout=60, returnByValue=True,
                      expression="(() => { const l = window.__long || []; const tot = l.reduce((a, e) => a + e[1], 0);"
                                 " return JSON.stringify({ n: l.length, total_ms: tot, now: Math.round(performance.now()),"
                                 " worst: [...l].sort((a, b) => b[1] - a[1]).slice(0, 8) }); })()"))
            except Exception as e:
                print("could not read long tasks:", e)
        if b:   # leave enough behind to debug a CI failure
            try:
                state = await b.js("""return JSON.stringify({ last: window.simbici && window.simbici.app.last && {
                  state: window.simbici.app.last.state, distance: window.simbici.app.last.distance },
                  riding: window.simbici && window.simbici.app.riding, endSent: window.simbici && window.simbici.app.endSent,
                  summaryHidden: document.querySelector('#summary').classList.contains('hidden'),
                  summary: document.querySelector('#summary').innerText.slice(0, 400),
                  loading: window.simbici && window.simbici.world.loading });""")
                print("page state:", state)
                if shots:
                    await b.shot(shots / "smoke-failure.png")
            except Exception as e:
                print("could not read page state:", e)
            print("JS errors so far:\n  " + "\n  ".join(b.errors or ["(none)"]))
        failed = True
        raise
    finally:
        if b:
            await b.close()
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
            srv.wait()
        logf.seek(0)
        out = logf.read()
        logf.close()
        if failed:
            print("server log (tail):\n" + "\n".join((out or "").splitlines()[-40:]))
        elif "Traceback" in (out or ""):
            print(out)
            raise AssertionError("server raised an exception (see log above)")


async def climb_signs_step(b: Browser, shots: Path | None) -> None:
    """Climb signs on a route with a categorised climb: a sign every km with the grade, the
    summit sign, batched into a few meshes. With --shots, a sign and the rider leaning and
    braking through the sharpest bend (the 3D canvas only)."""
    was = await b.js("return window.simbici.app.routeId;")
    picked = None
    for rid in await b.js("return window.simbici.app.routes.slice().sort((a, b) => /hamilton/i.test(b.name) - /hamilton/i.test(a.name)).map(r => r.id);"):
        await b.js(f"document.querySelector('#route-list .card[data-id=\"{rid}\"]').click();")
        await b.until(f"window.simbici.world.routeId === '{rid}' && window.simbici.app.route && window.simbici.app.route.id === '{rid}'", 30, f"route {rid}")
        info = await b.js("""const w = window.simbici.world, r = window.simbici.app.route;
          return { name: r.name, cat: (r.climbs || []).filter(c => c.category !== 'Uncategorised').length,
                   chunks: (w.signChunks || []).length, signs: (w.signSpec || []).map(s => [s.kind, s.label]) };""")
        if info["cat"]:
            picked = (rid, info)
            break
        assert info["chunks"] == 0, f"signs on a route without a categorised climb: {info}"
    assert picked, "no sample route with a categorised climb"
    rid, info = picked
    km = [s for s in info["signs"] if s[0] == "km"]
    tops = [s for s in info["signs"] if s[0] == "top"]
    assert km and len(tops) == info["cat"], f"climb signs: {info}"
    assert all(" km · " in s[1] and s[1].endswith(" %") for s in km), km[:3]
    assert info["chunks"] <= len(info["signs"]) // 2 + 1 + len(tops), f"not batched: {info['chunks']} meshes"
    print(f"  climb signs on {info['name']}: {len(km)} km signs, {len(tops)} summit(s) "
          f"({km[0][1]} … {tops[0][1]}) in {info['chunks']} meshes")
    if shots:
        grab = """const w = window.simbici.world; w.renderer.render(w.scene, w.camera);
          return w.renderer.domElement.toDataURL('image/png').split(',')[1];"""
        # out of the menu's preview: the rider stands 22 m before the third km sign
        await b.js("""const w = window.simbici.world, s = w.signSpec.filter(x => x.kind === 'km')[2] || w.signSpec[0];
          w.setPreview(false); w.cameraMode = 0; w.camPos = null; w.speed = 0; w.braking = false;
          w.dist = s.d - 22; w.targetDist = w.dist;""")
        await asyncio.sleep(6)       # terrain around the new place
        (shots / "climb-sign.png").write_bytes(base64.b64decode(await b.js(grab)))
        # the sharpest bend: ride into it at 33 km/h, braking (hands on the drops), leaning
        apex = await b.js("""const w = window.simbici.world, g = w.geo; let best = 0, at = 0;
          for (let d = 40; d < g.length - 40; d += 5) {
            const a = g.at(d - 20), p = g.at(d), c = g.at(d + 20);
            const h1 = Math.atan2(p.x - a.x, p.z - a.z), h2 = Math.atan2(c.x - p.x, c.z - p.z);
            const turn = Math.abs(Math.atan2(Math.sin(h2 - h1), Math.cos(h2 - h1)));
            if (turn > best) { best = turn; at = d; }
          }
          w.dist = at - 30; w.targetDist = w.dist; w.lastDir = null; w.camPos = null; w.speed = 0;
          return at;""")
        await asyncio.sleep(5)
        await b.js("const w = window.simbici.world; w.speed = 9.2; w.braking = true; w.cadence = 0;")
        await b.until(f"window.simbici.world.dist >= {apex} - 6", 60, "rider into the bend")
        (shots / "hairpin.png").write_bytes(base64.b64decode(await b.js(grab)))
        lean = await b.js("return window.simbici.world.lastDir.lean;")
        print(f"  screenshots: a climb sign, and the sharpest bend at {apex:.0f} m (lean {abs(lean) * 57.3:.0f}°)")
        await b.js("const w = window.simbici.world; w.speed = 0; w.braking = false; w.setPreview(true);")
    await b.js(f"document.querySelector('#route-list .card[data-id=\"{was}\"]').click();")
    await b.until(f"window.simbici.world.routeId === '{was}'", 30, "back to the route")


async def workout_editor_step(b: Browser, shots: Path | None) -> None:
    """Make a workout in the editor, save it, find it in the list, ride it."""
    await b.js("document.querySelector('[data-tab=workouts]').click(); document.querySelector('#btn-new-workout').click();")
    await b.until("!document.querySelector('#workout-editor').classList.contains('hidden') && document.querySelector('#we-blocks .we-block')",
                  10, "the workout editor")
    await b.js("""const dlg = document.querySelector('#workout-editor');
      const set = (el, v) => { el.value = v; el.dispatchEvent(new Event('input', { bubbles: true }));
                               el.dispatchEvent(new Event('change', { bubbles: true })); };
      set(dlg.querySelector('#we-name'), 'Smoke intervals');
      set(dlg.querySelector('#we-cat'), 'VO2 max');
      dlg.querySelector('.we-block[data-i="1"]').click();  /* select the steady block */
      dlg.querySelector('[data-add=intervals]').click();  /* goes after the selected block */
      const row = dlg.querySelector('.we-block[data-i="2"]');
      set(row.querySelector('[data-f=repeat]'), '3');
      set(row.querySelector('[data-f=on_duration]'), '1:30');
      set(row.querySelector('[data-f=on_power]'), '115');
      set(row.querySelector('[data-f=cadence]'), '100');
      dlg.querySelector('.we-block[data-i="0"] [data-act=dup]').click();
      dlg.querySelector('.we-block[data-i="1"] [data-act=del]').click();  /* and remove the copy again */
      dlg.querySelector('.we-block[data-i="2"] [data-act=up]').click();  /* intervals before the steady block */""")
    m = await b.js("return window.simbici.workoutEditor.model;")
    assert [x["type"] for x in m["blocks"]] == ["warmup", "intervals", "steady", "cooldown"], m["blocks"]
    assert m["blocks"][1]["on_duration"] == 90 and m["blocks"][1]["on_power"] == 1.15, m["blocks"][1]
    summ = await b.js("return document.querySelector('#we-sum').textContent;")
    assert "TSS" in summ and "IF" in summ, summ
    # a bad value is caught before saving, with a message
    await b.js("""const i = document.querySelector('.we-block[data-i="1"] [data-f=on_power]');
      i.value = '450'; i.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('#workout-editor [data-act=save]').click();""")
    await b.until("/300% FTP/.test(document.querySelector('#we-errs').textContent)", 10, "validation message")
    if shots:
        await b.shot(shots / "workout-editor-error.png")
    await b.js("""const i = document.querySelector('.we-block[data-i="1"] [data-f=on_power]');
      i.value = '115'; i.dispatchEvent(new Event('input', { bubbles: true }));""")
    if shots:
        await b.shot(shots / "workout-editor.png")
    await b.js("document.querySelector('#workout-editor [data-act=save]').click();")
    await b.until("document.querySelector('#workout-editor').classList.contains('hidden')"
                  " && [...document.querySelectorAll('#workout-list .card')].some(c => c.textContent.includes('Smoke intervals'))",
                  15, "the saved workout in the list")
    wid = await b.js("return window.simbici.app.workouts.find(w => w.name === 'Smoke intervals').id;")
    assert await b.js("return window.simbici.app.workoutId;") == wid, "the new workout is not selected"
    # open it again: the editor shows what was saved
    await b.js(f"document.querySelector('#workout-list .card[data-id=\"{wid}\"] [data-wact=edit]').click();")
    await b.until("!document.querySelector('#workout-editor').classList.contains('hidden') && document.querySelectorAll('#we-blocks .we-block').length === 4"
                  " && document.querySelector('#we-name').value === 'Smoke intervals'", 10, "the workout back in the editor")
    await b.js("document.querySelector('#workout-editor [data-act=cancel]').click();")
    await b.until("document.querySelector('#workout-editor').classList.contains('hidden')", 5, "editor closed")
    print("  made a workout in the editor, saved it, reopened it")
    # and ride it
    await b.js("document.querySelector('#btn-ride').click();")
    await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "editor workout ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until(f"window.simbici.app.last.state === 'riding' && window.simbici.app.last.workout && window.simbici.app.last.workout.id === '{wid}'"
                  " && window.simbici.app.last.workout.target_w > 0 && /W/.test(document.querySelector('#wk-target').textContent)",
                  30, "the editor workout driving the ride")
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#sum-close')", 60, "editor workout summary")
    await b.js("document.querySelector('#sum-close').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden')", 10, "back to the menu")
    print("  rode the workout made in the editor")


async def training_step(b: Browser, shots: Path | None) -> None:
    """Training & progress: off by default; turned on in the Rider tab, the Progress tab with
    the rides so far, a plan started, today's workout on the Workouts tab, then off again."""
    assert await b.js("return document.querySelector('nav [data-tab=progress]').classList.contains('hidden');"), \
        "Progress tab shown while training is off"
    toggle = """document.querySelector('[data-tab=settings]').click();
      const f = document.querySelector('#settings-form'); f.elements.training_enabled.checked = %s;
      f.querySelector('button[type=submit]').click();"""
    # zones in the Rider tab: a boundary lower than the one before is refused with a message
    await b.js("""document.querySelector('[data-tab=settings]').click();
      document.querySelector('[data-zone=power]').value = '200';
      document.querySelector('#settings-form button[type=submit]').click();""")
    await b.until("/higher than the one before/.test(document.querySelector('#zones-err').textContent)", 10, "zone validation")
    await b.js("document.querySelector('[data-zact=power-reset]').click(); document.querySelector('[data-zact=hr-del]').click();"
               "document.querySelector('.zones-ed [name=max_hr]').value = '190';")
    await b.js(toggle % "true")
    await b.until("!document.querySelector('nav [data-tab=progress]').classList.contains('hidden')", 10, "Progress tab after turning it on")
    zs = await b.js("return [window.simbici.app.settings.power_zones.length, window.simbici.app.settings.hr_zones.length, window.simbici.app.settings.max_hr];")
    assert zs == [6, 3, 190], f"zone settings not saved: {zs}"
    await b.js("document.querySelector('nav [data-tab=progress]').click();")
    await b.until("document.querySelector('#tr-curve') && document.querySelector('#tr-pmc') && document.querySelector('.tr-tiles')"
                  " && document.querySelector('#tr-plan [data-tpl]')", 20, "the Progress tab")
    # progression levels (progression.py): the six zones, or how to earn them
    await b.until("[...document.querySelectorAll('#progress-body h3')].some(h => /Progression levels/.test(h.textContent))", 10, "progression levels")
    await b.until("document.querySelector('.tr-zones .zstrip i')", 10, "weekly time in zone on the Progress tab")
    rides = await b.js("return document.querySelector('#progress-body > p.hint:last-child').textContent;")
    await b.js("document.querySelector('[data-unit=wkg]').click(); document.querySelector('[data-days=\"42\"]').click();")
    await b.until("document.querySelector('[data-unit=wkg]').classList.contains('on')", 5, "W/kg toggle")
    await b.js("document.querySelector('#tr-plan [data-tpl=ftp6]').click(); document.querySelector('#tr-days').value = '3';"
               "document.querySelector('#tr-start').click();")
    await b.until("document.querySelectorAll('#tr-plan table.tr-cal tr').length === 6 && document.querySelector('#tr-plan td.today.st-planned')",
                  10, "the plan calendar")
    if shots:
        await b.shot(shots / "training-progress.png")
    await b.js("document.querySelector('nav [data-tab=workouts]').click();")
    await b.until("!document.querySelector('#today-workout').classList.contains('hidden') && document.querySelector('#tw-go')"
                  " && !document.querySelector('#tw-go').disabled", 10, "today's workout on the Workouts tab")
    print("  training & progress:", rides.strip(), "· plan started, today's workout:",
          await b.js("return document.querySelector('#today-workout h3').textContent;"))
    await b.js("document.querySelector('nav [data-tab=progress]').click();")
    await b.until("document.querySelector('#tr-plan [data-plan=quit]')", 10, "plan controls")
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#tr-plan [data-plan=quit]').click();")
    await b.until("document.querySelector('#tr-plan [data-tpl]')", 10, "plan quit")
    await b.js(toggle % "false")
    await b.until("document.querySelector('nav [data-tab=progress]').classList.contains('hidden')"
                  " && document.querySelector('#today-workout').classList.contains('hidden')", 10, "training off again")
    await b.js("document.querySelector('[data-tab=routes]').click();")


async def test_ride_step(b: Browser) -> None:
    """A test ride (not saved, "Not saved" on the HUD), and an ordinary ride discarded at the end."""
    count = "return fetch('/api/activities').then(r => r.json()).then(a => a.length);"
    before = await b.js(count)

    async def ride(test: bool):
        await b.js("document.querySelector('[data-tab=routes]').click(); window.simbici.app.workoutId = null;"
                   f"document.querySelector('#ghost').value = ''; document.querySelector('#test-ride').checked = {'true' if test else 'false'};"
                   "document.querySelector('#btn-ride').click();")
        await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "ride to open")
        await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
        await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.elapsed > 3", 30, "riding")
        hidden = await b.js("return document.querySelector('#no-rec').classList.contains('hidden');")
        assert hidden != test, f"'Not saved' badge {'missing' if test else 'shown'} on a {'test' if test else 'normal'} ride"
        await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click();")
        await b.until("!document.querySelector('#end-dialog').classList.contains('hidden')", 10, "end dialog")
        has_discard = await b.js("return !!document.querySelector('#end-discard');")
        assert has_discard != test, "Discard is offered on normal rides only"
        await b.js(f"document.querySelector('{'#end-save' if test else '#end-discard'}').click();")
        await b.until("!document.querySelector('#summary').classList.contains('hidden') && !document.querySelector('#sum-detail')"
                      " && /Not saved/.test(document.querySelector('#summary').textContent)", 30, "'not saved' in the summary")
        await b.js("document.querySelector('#sum-close').click();")
        await b.until("!document.querySelector('#menu').classList.contains('hidden')", 10, "back to the menu")

    await ride(True)
    await ride(False)
    await b.js("document.querySelector('#test-ride').checked = false;")
    after = await b.js(count)
    assert after == before, f"activities {before} -> {after}: a test or discarded ride was saved"
    print("  test ride and a discarded ride: nothing saved")


async def pacer_step(b: Browser, shots: Path | None) -> None:
    """A route with a 200 W pacer (and a stronger one that waits) from the Pacers dialog."""
    await b.js("document.querySelector('[data-tab=routes]').click(); document.querySelector('#btn-pacers').click();")
    await b.until("!document.querySelector('#pacer-dialog').classList.contains('hidden') && document.querySelector('#pacer-dialog [data-act=new]')",
                  10, "pacers dialog")
    await b.js("document.querySelector('#pacer-dialog [data-act=new]').click();")
    await b.until("document.querySelectorAll('#pacer-dialog .pc-row').length === 1", 10, "a pacer row")
    await b.js("""const row = document.querySelector('#pacer-dialog .pc-row');
      row.querySelector('[data-f=name]').value = 'Steady';
      row.querySelector('[data-f=value]').value = '200';
      document.querySelector('#pacer-dialog [data-act=done]').click();
      window.simbici.pacers.configure([...JSON.parse(localStorage.getItem('simbici.pacers')).list,
        { kind: 'ftp', value: 120, name: 'Tempo', mode: 'wait', wait_s: 15, kit: ['#4cc9f0', '#222222'] }]);""")
    await b.until("document.querySelector('#pacer-count').textContent === '2'", 10, "pacers set up")
    await b.js("window.simbici.app.workoutId = null; document.querySelector('#ghost').value = '';"
               "document.querySelector('#btn-ride').click();")
    await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "pacer ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding' && (window.simbici.app.last.pacers || []).length === 2", 30, "pacers in the ride state")
    await b.until("document.querySelectorAll('#pacer-panel .pc').length === 2 && !document.querySelector('#pacer-panel').classList.contains('hidden')",
                  10, "pacers on the HUD")
    first = await b.js("return document.querySelector('#pacer-panel .pc .g').textContent;")
    await b.until(f"window.simbici.app.last.pacers[0].gap_m > 3 && document.querySelector('#pacer-panel .pc .g').textContent !== {json.dumps(first)}",
                  40, "the gap to the pacer to change")
    drawn = await b.js("""const w = window.simbici.world; const os = [];
      w.scene.traverse(o => { if (o.userData && o.userData.draw) os.push(o); });
      return [os.length, os.filter(t => t.parent && t.parent.visible).length];""")
    assert drawn[0] == 2 and drawn[1] >= 1, f"pacers not drawn: {drawn}"
    # ... and as dots on the elevation profile (redrawn about once a second)
    await b.js("""const P = window.simbici.pacers, f = P.drawOnProfile;
      P.drawOnProfile = (...a) => (window.__pacerProfileDots = f(...a));""")
    await b.until("window.__pacerProfileDots === 2", 10, "pacer dots on the elevation profile")
    # +5% on the fly, with the key
    await b.js("document.querySelector('#pacer-panel .pc').click();"
               "window.dispatchEvent(new KeyboardEvent('keydown', { key: '.' }));")
    await b.until("window.simbici.app.last.pacers[0].target === '200 W +5%' && /\\+5%/.test(document.querySelector('#pacer-panel').textContent)",
                  10, "pacer +5%")
    print("  rode with pacers:", await b.js("return window.simbici.app.last.pacers.map(p => `${p.name} ${p.target} ${p.power} W gap ${p.gap_m} m`).join(' | ');"))
    # ERG far above what the simulated legs can push: the cadence sinks, ERG eases (HUD hint)
    base = "http://" + await b.js("return location.host;")
    await ws_command(base, {"cmd": "mode", "mode": "erg", "watts": 450})
    await b.until("!document.querySelector('#erg-hint').classList.contains('hidden')"
              " && /Cadence low|Spin up/.test(document.querySelector('#erg-hint').textContent)", 30, "ERG easing hint")
    print("  ERG eased at low cadence:", await b.js("return document.querySelector('#erg-hint').textContent;"))
    await ws_command(base, {"cmd": "mode", "mode": "sim"})
    await b.until("document.querySelector('#erg-hint').classList.contains('hidden')", 10, "ERG hint gone in sim mode")
    await b.js("window.simbici.world.cameraMode = 0;")
    await asyncio.sleep(3)
    if shots:
        await b.shot(shots / "pacer-ride.png")
        await b.js("window.simbici.world.cameraMode = 2;")
        await asyncio.sleep(2)
        await b.shot(shots / "pacer-side.png")
        await b.js("window.simbici.world.cameraMode = 0;")
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#summary .pacer-res')",
                  60, "pacers in the ride summary")
    if shots:
        await b.shot(shots / "pacer-summary.png")
    await b.js("document.querySelector('#sum-close').click(); window.simbici.pacers.configure([]);")
    await b.until("!document.querySelector('#menu').classList.contains('hidden') && document.querySelector('#pacer-count').textContent === ''",
                  10, "back to the menu, pacers off")
    print("  pacer drawn, gap updating, +5% and the result in the summary")


async def track_step(b: Browser, shots: Path | None) -> None:
    """Track mode: the velodrome behind the Track tab, a few seconds of a flying 200 (the
    rider on the banking, the lap panel, the result in the summary), then the derny following
    a zone 2 workout (the derny in 3D, its panel, the workout panel without ERG), then a 2-lap
    scratch race against 4 bots (the bots and their labels, the race panel, the result)."""
    grab = """const v = window.simbici.track.view, w = window.simbici.world; v.frame(0.016);
      return w.renderer.domElement.toDataURL('image/png').split(',')[1];"""
    await b.js("document.querySelector('[data-tab=track]').click();")
    await b.until("document.querySelector('#track-body [data-ev=f200]') && window.simbici.world.override", 30, "the Track tab and the velodrome")
    await b.js("document.querySelector('#track-body [data-ev=f200]').click(); document.querySelector('#tk-go').click();")
    await b.until("window.simbici.app.last && window.simbici.app.last.track && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "track ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.distance > 15"
                  " && /^[0-9]+\\/[0-9]+$/.test(document.querySelector('#tk-lap').textContent)", 60, "riding the flying 200's wind-up")
    tr = await b.js("return window.simbici.app.last.track;")
    assert tr["event"] == "f200" and tr["phase"] == "windup" and tr["laps"] == 4, tr      # 2.5 + 0.8 laps
    assert await b.js("return getComputedStyle(document.querySelector('#gear')).display === 'none' && !document.querySelector('#track-panel').classList.contains('hidden');")
    # on the velodrome: the track bike, sprint drops and a rear disc for the flying 200
    kit = await b.js("return window.simbici.track.view.rider.userData.trackKit();")
    assert kit and kit["event"] == "f200" and kit["bars"] == "drops" and kit["rear"] == "disc" and kit["chainring"] == tr["gear"]["chainring"], kit
    assert await b.js("return !window.simbici.world.rider.userData.trackKit();"), "the road rider on a track bike"
    if shots:
        # the chase camera with the rider leaning on the banking of the next bend
        await b.js("const w = window.simbici.world; w.cameraMode = 0; window.simbici.track.view.camPos = null;")
        await b.until("(s => (s > 60 && s < 110) || (s > 185 && s < 235))(window.simbici.app.last.track.s)", 90, "the rider in a bend")
        await asyncio.sleep(1.5)
        (shots / "track-banking.png").write_bytes(base64.b64decode(await b.js(grab)))
        await b.shot(shots / "track-hud.png")
    print("  track: flying 200 wind-up,", await b.js("return document.querySelector('#tk-phase').textContent;"))
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#summary .tk-result')", 60, "track summary")
    await b.js("document.querySelector('#sum-close').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden') && window.simbici.world.override", 15, "back to the Track tab")
    # the derny, following a zone 2 workout
    await b.js("""document.querySelector('#track-body [data-ev=derny]').click();
      const sel = document.querySelector('#tk-d-target'); sel.value = 'workout'; sel.onchange();""")
    await b.until("document.querySelector('#tk-d-wk')", 10, "the derny's workout picker")
    await b.js("""const wk = document.querySelector('#tk-d-wk'); wk.value = 'builtin-zone2-2h';
      document.querySelector('#tk-go').click();""")
    await b.until("window.simbici.app.last && window.simbici.app.last.track && window.simbici.app.last.track.event === 'derny'", 30, "derny ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.track.derny.power"
                  " && window.simbici.app.last.track.derny.power.target_w > 0 && window.simbici.track.view.dernyObj.visible"
                  " && !document.querySelector('#tk-derny').classList.contains('hidden')"
                  " && !document.querySelector('#workout-panel').classList.contains('hidden')"
                  " && getComputedStyle(document.querySelector('#wk-ergb')).display === 'none'", 60, "the derny pacing a workout")
    d = await b.js("return window.simbici.app.last.track.derny;")
    assert d["target"] == "workout" and window_ok(d), d
    kit = await b.js("return window.simbici.track.view.rider.userData.trackKit();")
    assert kit["group"] == "bunch" and kit["bars"] == "drops" and await b.js("return window.simbici.track.view.dernyObj.userData.derny === true;"), kit
    if shots:     # the infield camera: the derny and you on its wheel, side on
        await b.js("const w = window.simbici.world; w.cameraMode = 2; window.simbici.track.view.camPos = null;")
        await asyncio.sleep(4)
        (shots / "track-derny.png").write_bytes(base64.b64decode(await b.js(grab)))
        await b.shot(shots / "track-derny-hud.png")
    print(f"  derny: {d['mode']}, pace {d['target_kmh']} km/h for {d['power']['target_w']} W, gap {d['gap_m']} m")
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#summary .tk-result')", 60, "derny summary")
    await b.js("document.querySelector('#sum-close').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden') && window.simbici.world.override", 15, "back to the Track tab")
    # a 2-lap scratch race against 4 bots (2 laps: shorter than the form offers)
    await b.js("document.querySelector('#track-body [data-ev=scratch]').click();")
    await b.until("document.querySelector('#tk-r-bots') && document.querySelector('#tk-r-laps')", 10, "the race options")
    await b.js("""const q = (id, v) => { const e = document.querySelector(id);
        if (![...e.options].some(o => o.value === String(v))) e.add(new Option(String(v), String(v)));
        e.value = String(v); e.onchange(); };
      q('#tk-r-bots', 4); q('#tk-r-laps', 2); q('#tk-r-strength', 60);
      document.querySelector('#tk-go').click();""")
    await b.until("window.simbici.app.last && window.simbici.app.last.track && window.simbici.app.last.track.race", 30, "the race to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.track.race.clock > 2"
                  " && window.simbici.track.view.bots.size === 4"
                  " && !document.querySelector('#tk-race').classList.contains('hidden')"
                  " && document.querySelectorAll('#tk-race table.tk-standings tr').length === 6", 60, "racing the bunch")
    race = await b.js("return window.simbici.app.last.track.race;")
    assert race["kind"] == "scratch" and race["laps"] == 2 and len(race["riders"]) == 4 and len(race["standings"]) == 5, race
    tags = await b.js("return [...window.simbici.track.view.bots.values()].filter(x => x.tag && x.tag.parent).length;")
    assert tags == 4, tags
    labels = [r["name"] for r in race["riders"]]
    if shots:
        await b.js("const w = window.simbici.world; w.cameraMode = 0; window.simbici.track.view.camPos = null;")
        await asyncio.sleep(3)
        await b.shot(shots / "track-race.png")
    print(f"  track race: scratch, {len(race['standings'])} riders, lap {race['lap']}/{race['laps']}, bots {', '.join(labels)}")
    await b.until("window.simbici.app.last.state === 'finished' || !document.querySelector('#summary').classList.contains('hidden')", 240, "the finish")
    await b.js("if (document.querySelector('#summary').classList.contains('hidden')) { window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click(); }")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#summary .tk-result table.iv')", 60, "the race's result")
    rows = await b.js("return document.querySelector('#summary .tk-result table.iv').querySelectorAll('tr').length;")
    assert rows == 6, rows
    await b.js("document.querySelector('#sum-close').click(); document.querySelector('[data-tab=routes]').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden') && !window.simbici.world.override", 15, "back to the routes")


def window_ok(d: dict) -> bool:
    """The derny's state has its pace and power target."""
    return d["target_kmh"] > 15 and d["power"]["target_w"] > 0


async def sim_cmd(b: Browser, cmd: dict) -> None:
    """A command over a second websocket, the way the server receives them."""
    await b.js(f"""const w = new WebSocket(`ws://${{location.host}}/ws`);
      await new Promise(r => w.onopen = r);
      w.send(JSON.stringify({json.dumps(cmd)}));
      await new Promise(r => setTimeout(r, 300)); w.close();""")


async def handlebar_step(b: Browser, shots: Path | None) -> None:
    """Everything from the handlebar buttons: pick a route, ride, use the ride's controls, end
    and save the ride, and answer a question, without a mouse or a key."""
    async def press(*buttons: str) -> None:
        for x in buttons:
            await sim_cmd(b, {"cmd": "button", "button": x})
            await asyncio.sleep(0.25)

    async def at() -> dict:
        return await b.js("return window.simbici.handlebar.state();")

    async def to(sig: str, button: str, most: int = 20) -> None:
        for _ in range(most):
            if (await at())["at"] == sig:
                return
            await press(button)
        raise AssertionError(f"{button} never reached {sig}: {await at()}")

    await b.js("window.simbici.askOptions.yes = false; document.querySelector('[data-tab=routes]').click();")
    if b.slow > 1:          # on a busy computer the presses (and the page's frames) come too far apart
        await b.js("window.simbici.handlebar.setIdle(600000);")     # for the ride's controls' 20 s
    await press("shift_up_right")
    await b.until("document.querySelector('[data-tab=workouts]').classList.contains('active')", 5, "the next tab by the shifter")
    await press("shift_up_left")
    await b.until("document.querySelector('[data-tab=routes]').classList.contains('active')", 5, "the tab before")
    await press("down", "right")
    assert (await at())["on"], await at()
    picked = str(await b.js("return document.querySelector('.card.selected')?.dataset.id;"))
    way = "down"
    for _ in range(20):                      # to a route card that is not the one selected
        sig = str((await at())["at"])
        if sig.startswith("DIV|id=") and picked not in sig:
            break
        if sig.startswith("#"):              # below the last card: back up
            way = "up"
        await press("left" if sig.startswith("BUTTON||") else way)      # off a card's delete button
    else:
        raise AssertionError(f"the d-pad never reached another route: {await at()}")
    if shots:
        await b.shot(shots / "handlebar-menu.png")
    await press("a")
    want = (await at())["at"].split("id=")[1].split("|")[0]
    await b.until(f"window.simbici.app.route?.id === '{want}' && !document.querySelector('#btn-ride').disabled", 60, "the route picked with A")
    await press("y")
    assert (await at())["at"] == "#btn-ride", await at()
    await press("a")
    await b.until("!document.querySelector('#hud').classList.contains('hidden') && window.simbici.app.last?.state === 'ready'", 90, "the ride screen, by A on Ride")
    await press("a")
    await b.until("window.simbici.app.last?.state === 'riding'", 20, "riding, by A")

    await press("z")
    assert (await at())["menu"] and (await at())["at"] == "#btn-go", await at()
    gear = await b.js("return window.simbici.app.last.gear;")
    await press("shift_up_right")
    await b.until(f"window.simbici.app.last.gear === {gear + 1}", 10, "a shift with the controls open")
    await to("#btn-sound", "right")
    if shots:
        await b.shot(shots / "handlebar-ride.png")
    off = await b.js("return document.querySelector('#btn-sound').classList.contains('off');")
    await press("a")
    await b.until(f"document.querySelector('#btn-sound').classList.contains('off') === {str(not off).lower()}", 5, "sound toggled from the handlebar")
    await press("a", "b")
    assert not (await at())["menu"], await at()
    await press("a")
    await b.until("window.simbici.app.last?.state === 'paused'", 10, "A pauses again once the controls are closed")
    await press("z")
    await to("#btn-end", "right")
    await press("a")
    await b.until("!document.querySelector('#end-dialog').classList.contains('hidden')", 5, "the end dialog")
    await press("a")                         # shows or presses the dialog's own choice: Save
    if not await b.js("return document.querySelector('#end-dialog').classList.contains('hidden');"):
        await to("#end-save", "right")
        await press("a")
    await b.until("!document.querySelector('#summary').classList.contains('hidden')", 40, "the summary")
    await press("down")                      # the highlight shows itself on the way out, "Back to menu"
    await press("up")
    await to("#sum-del", "right")
    await press("a")
    await b.until("!!document.querySelector('#ask-dialog')", 5, "the delete question")
    if shots:
        await b.shot(shots / "handlebar-ask.png")
    await press("up")
    assert "cancel" in (await at())["at"], await at()          # Cancel first, never Delete
    await press("a")
    await b.until("!document.querySelector('#ask-dialog')", 5, "the question answered")
    await press("b")
    await b.until("document.querySelector('#summary').classList.contains('hidden') && !document.querySelector('#menu').classList.contains('hidden')", 10, "B closes the summary")

    # a list: A opens it, down changes it, B puts it back
    # (back in the menu the route is picked again: Y finds Ride once it is enabled)
    await b.until("!document.querySelector('#btn-ride').disabled", 60, "Ride ready again in the menu")
    await press("y", "up")                   # the footer has two rows
    await to("#repeat", "left")
    was = await b.js("return document.querySelector('#repeat').value;")
    await press("a", "down")
    assert (await at())["edit"] and await b.js("return document.querySelector('#repeat').value;") != was
    await press("b")
    assert await b.js("return document.querySelector('#repeat').value;") == was
    # A twice in a hurry on "remove" removes one row: the next one moved under the ring
    await b.js("document.querySelector('#btn-pacers').click();")
    await b.until("!document.querySelector('#pacer-dialog').classList.contains('hidden')", 10, "the pacer dialog")
    for n in (1, 2):
        await b.until("document.querySelector('#pacer-dialog [data-act=new]') && (document.querySelectorAll('#pacer-dialog [data-act=del]').length >= "
                      f"{n} || (document.querySelector('#pacer-dialog [data-act=new]').click(), false))", 20, f"{n} pacers in the dialog")
    rows = await b.js("return document.querySelectorAll('#pacer-dialog [data-act=del]').length;")
    assert rows >= 2, rows
    await press("down", "up")                # from Done, at the bottom, to the rows
    for _ in range(12):
        if "act=del" in str((await at())["at"]):
            break
        await press("right")
    assert "act=del" in str((await at())["at"]), await at()
    await b.js("""const w = new WebSocket(`ws://${location.host}/ws`); await new Promise(r => w.onopen = r);
      for (const _ of [1, 2]) w.send(JSON.stringify({ cmd: 'button', button: 'a' }));
      await new Promise(r => setTimeout(r, 600)); w.close();""")
    # one row goes (in its own time on a busy computer), and the second A doesn't take another
    gone = f"document.querySelectorAll('#pacer-dialog [data-act=del]').length <= {rows - 1}"
    await b.until(gone, 10, "a pacer removed by A")
    await asyncio.sleep(1)
    left = await b.js("return document.querySelectorAll('#pacer-dialog [data-act=del]').length;")
    assert left == rows - 1, f"A twice on remove: {rows} pacers, now {left}"
    await press("b")
    for tab in ("workouts", "devices", "settings", "activities", "group", "events", "track", "routes"):
        await b.js(f"document.querySelector('[data-tab={tab}]').click();")
        await asyncio.sleep(0.5)
        lost = await b.js("return window.simbici.handlebar.unreachable();")
        assert not lost, f"the d-pad can't reach these on {tab}: {lost}"
    print("  handlebar only: picked a route, rode, shifted, toggled the sound, paused, saved and closed the summary")


async def ride_assist_step(b: Browser, shots: Path | None) -> None:
    """Auto-pause and resume, a sensor dropout warning, both in the summary; workout cues."""
    await sim_cmd(b, {"cmd": "sim", "pedal": False})           # the virtual rider stops pedalling
    await b.js("document.querySelector('[data-tab=routes]').click(); window.simbici.app.workoutId = null;"
               "document.querySelector('#ghost').value = ''; document.querySelector('#btn-ride').click();")
    await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding'", 30, "ride to start")
    await b.until("window.simbici.app.last.auto_pause.paused && /Auto-paused/.test(document.querySelector('#ra-pause').textContent)"
                  " && !document.querySelector('#ra-pause').classList.contains('hidden')", 40, "auto-pause on the HUD")
    t0 = await b.js("return document.querySelector('#m-time').textContent;")
    await sim_cmd(b, {"cmd": "sim", "role": "hr", "dropout_s": 12})   # the HR strap goes quiet
    await b.until("/Heart rate/.test(document.querySelector('#ra-warn').textContent)"
                  " && !document.querySelector('#ra-warn').classList.contains('hidden')", 30, "HR dropout warning on the HUD")
    if shots:
        await b.shot(shots / "ride-assist-dropout.png")
    t1 = await b.js("return document.querySelector('#m-time').textContent;")
    assert t0 == t1, f"the ride clock ran while auto-paused: {t0} -> {t1}"
    print(f"  auto-paused (clock held at {t1}) and warned:", await b.js("return document.querySelector('#ra-warn').textContent;"))
    await b.until("document.querySelector('#ra-warn').classList.contains('hidden') && !window.simbici.app.last.dropouts.length",
                  30, "the HR warning to clear")
    await sim_cmd(b, {"cmd": "sim", "pedal": True})
    await b.until("!window.simbici.app.last.auto_pause.paused && window.simbici.app.last.distance > 2"
                  " && document.querySelector('#ra-pause').classList.contains('hidden')", 40, "auto-resume when pedalling")
    print("  warning cleared, resumed when pedalling")
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#summary .ra-sum')"
                  " && /Heart rate/.test(document.querySelector('#summary .ra-drops').textContent)"
                  " && /auto-paused 1/.test(document.querySelector('#summary .ra-sum').textContent)", 60, "dropout and auto-pause in the summary")
    print("  summary:", await b.js("return document.querySelector('#summary .ra-sum').innerText.replace(/\\s+/g, ' ');"))
    await b.js("document.querySelector('#sum-close').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden')", 10, "back to the menu")
    # workout cues (no audio needed: what would be said is recorded)
    said = await b.js("""const c = window.simbici.rideAssist.cues, keep = { ...c.cfg }, snd = window.simbici.sound.enabled;
      c.cfg.on = true; c.cfg.speech = false; window.simbici.sound.enabled = true; c.spoke = [];
      const st = (index, remaining, t, extra = {}) => ({ state: 'riding', workout: { index, remaining, t, duration: 100,
        next: { duration: 180, target_w: 250 }, ...extra } });
      const run = (racing) => { c.reset(); for (const x of [st(0, 12, 38), st(0, 9.5, 40.5), st(0, 2.5, 47.5), st(0, 0.5, 50.5),
        st(2, 30, 70), st(2, 0, 100, { done: true })]) c.onState(x, 3, racing); };
      run(true); const inRace = c.spoke.length;
      run(false); const out = [inRace, ...c.spoke];
      window.simbici.sound.enabled = false; c.spoke = []; run(false); out.push(c.spoke.length);
      Object.assign(c.cfg, keep); window.simbici.sound.enabled = snd;
      return out;""")
    assert said[0] == 0 and said[-1] == 0, f"cues in a race or with sound off: {said}"
    assert said[1:-1] == ["Next: 3 minutes at 250 watts in 10 seconds", "Halfway", "Last interval", "Workout complete"], said
    print("  workout cues:", " | ".join(said[1:-1]))


async def race_step(b: Browser, route_ids: list, shots: Path | None) -> None:
    """A road race against ~30 bots on the in-process race server, seen from the browser."""
    # the shortest sample route: the bots must still be racing when we watch
    rid = await b.js("return [...window.simbici.app.routes].sort((a, b) => a.distance_m - b.distance_m)[0].id;")
    ev = await b.js(f"""const r = await fetch('/api/race/events', {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ name: 'Smoke race', route_id: '{rid}', start_in_s: {round(60 * b.slow)}, bots_per_category: 8, format: 'road' }}) }});
      return [r.status, await r.json()];""")
    assert ev[0] == 201, f"event not created: {ev}"
    eid = ev[1]["event"]["id"]
    await b.js("document.querySelector('[data-tab=events]').click();")
    # a private ride: not on the calendar, joined with its invite code
    priv = await b.js(f"""const r = await fetch('/api/race/events', {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ name: 'Smoke private ride', route_id: '{rid}', start_in_s: 3600, bots_per_category: 1,
        visibility: 'private' }}) }});
      return [r.status, await r.json()];""")
    assert priv[0] == 201 and priv[1].get("invite_code"), f"private ride not created: {priv}"
    code, pid = priv[1]["invite_code"], priv[1]["event"]["id"]
    await b.js(f"document.querySelector('#race-invite').value = '{code.lower()}'; document.querySelector('#race-invite-go').click();")
    await b.until("document.querySelector('#su-ok') && document.querySelector('#su-cat').options.length"
                  " && /Smoke private ride/.test(document.querySelector('#summary h2').textContent)", 20, "invite sign-up dialog")
    await b.js("document.querySelector('#su-ok').click();")
    pcard = f"#race-events .ev-card[data-id=\"{pid}\"]"
    await b.until(f"document.querySelector('{pcard} .signed') && /Private/.test(document.querySelector('{pcard}').textContent)"
                  f" && document.querySelector('{pcard} .invite').textContent === '{code}'", 20, "the private ride in the calendar")
    print("  joined a private ride with its invite code", code)
    card = f"#race-events .ev-card[data-id=\"{eid}\"]"
    await b.until(f"document.querySelector('{card} button[data-act=signup]')", 20, "event card in the calendar")
    await b.js(f"document.querySelector('{card} button[data-act=signup]').click();")
    await b.until("document.querySelector('#su-ok') && document.querySelector('#su-cat').options.length"
                  " && /Smoke race/.test(document.querySelector('#summary h2').textContent)"
                  " && !document.querySelector('#summary').classList.contains('hidden')", 20, "sign-up dialog")
    await b.js("document.querySelector('#su-ok').click();")
    await b.until(f"document.querySelector('{card} button[data-act=ride]')", 20, "Ride button after signing up")
    # the organiser's Riders list (we made this event): our own row, without Remove / Ban
    await b.until(f"document.querySelector('{card} button[data-act=riders]')", 20, "the organiser's Riders button")
    await b.js(f"document.querySelector('{card} button[data-act=riders]').click();")
    await b.until("document.querySelector('#summary .ev-riders tr[data-rid]') && document.querySelector('#er-close')"
                  " && !document.querySelector('#summary .ev-riders [data-er]')", 20, "the organiser's Riders list")
    await b.js("document.querySelector('#er-close').click();")
    if shots:
        await b.shot(shots / "race-calendar.png")
    await b.js(f"document.querySelector('{card} button[data-act=ride]').click();")
    await b.until("window.simbici.app.racing && window.simbici.app.last && window.simbici.app.last.state === 'ready'"
                  " && !document.querySelector('#race-wait').classList.contains('hidden')", 40, "waiting room")
    await b.until("document.querySelectorAll('#race-panel tr[data-id]').length >= 30", 20, "the field in the leaderboard")
    print("  signed up and in the waiting room with",
          await b.js("return document.querySelectorAll('#race-panel tr[data-id]').length;"), "riders")
    if shots:
        await b.shot(shots / "race-waiting.png")
    # the gun: the race clock starts our ride
    await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.race"
                  " && window.simbici.app.last.race.phase === 'racing'", 120, "the ride to start on the gun")
    await b.until("window.simbici.app.last.race.riders.filter(r => r.state === 'racing' && r.distance > 20).length >= 20",
                  60, "bots racing")
    drawn = await b.js("""const w = window.simbici.world, rs = [...w.racers.values()];
      return [rs.length, rs.filter(o => o.model).length, w.raceInst.count, rs.filter(o => o.tag).length];""")
    assert drawn[0] >= 25 and drawn[1] >= 1 and drawn[1] + drawn[2] >= 25, f"competitors not drawn: {drawn}"
    print(f"  racing: {drawn[0]} competitors drawn ({drawn[1]} full models, {drawn[2]} instanced, {drawn[3]} name tags)")
    # a preset message: back from the race server as a toast in the panel and a bubble on our row
    await b.until("document.querySelector('#race-panel [data-say=nice_pull]')", 10, "preset message buttons")
    # (it shows for 8 s: on a busy computer two polls can straddle it, so a watcher notes it as it comes)
    await b.js("""window.__said = { toast: false, bubble: false, inState: 0, states: 0 };
      setInterval(() => { const r = window.simbici.app.last && window.simbici.app.last.race; window.__said.states++;
        if (r && (r.messages || []).length) window.__said.inState++; }, 200);
      const look = () => { const p = document.querySelector('#race-panel'); if (!p) return;
        if ([...p.querySelectorAll('.rp-msg')].some(m => /Nice pull!/.test(m.textContent))) window.__said.toast = true;
        if (p.querySelector('tr.me .say')) window.__said.bubble = true;
        for (const el of document.querySelectorAll('.toast')) { const x = el.textContent.trim();
          if (x && !(window.__said.toasts ||= []).includes(x)) window.__said.toasts.push(x.slice(0, 80)); } };
      new MutationObserver(look).observe(document.body, { subtree: true, childList: true, characterData: true });
      document.querySelector('#race-panel [data-say=nice_pull]').click();""")
    # a very busy computer runs the page's code a few times a minute: the message's 8 s can pass
    # between two of its frames. There the race server's "sent" is enough.
    # a very busy computer runs the page's code a few times a minute and is minutes behind the
    # server: there the message may never be seen, and that is noted, not failed
    seen = "(window.__said.toast && window.__said.bubble)"
    if b.slow <= 2:
        await b.until(seen, 10, "the preset message shown", diag="window.__said")
        print("  sent a preset message: Nice pull!")
    else:
        try:
            await b.until(f"{seen} || window.simbici.app.raceSaid?.ok", 50, "the preset message", diag="window.__said")
            print("  sent a preset message: Nice pull!" + ("" if await b.js(f"return {seen};") else " (the server took it; not seen on screen)"))
        except AssertionError as e:
            print(f"  WARNING: preset message not seen on this busy computer (x{b.slow:g}): {e}")
    # follow a bot from the leaderboard
    bot = await b.js("""const tr = [...document.querySelectorAll('#race-panel tr[data-id]')].find(t => !t.classList.contains('me'));
      tr.click(); return tr.dataset.id;""")
    await b.until(f"window.simbici.world.follow === '{bot}' && window.simbici.app.last.race.follow === '{bot}'"
                  " && document.querySelector('#race-panel .rp-me')", 20, "camera following a bot")
    await asyncio.sleep(3)
    if shots:
        await b.shot(shots / "race-follow.png")
    await b.js("document.querySelector('#race-panel .rp-me').click();")
    await b.until("window.simbici.world.follow === null", 10, "back to me")
    print("  followed", bot, "and came back")
    # abandon: DNF, the ride is saved with its race block
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && /Race complete/.test(document.querySelector('#summary').textContent)",
                  60, "race summary")
    if shots:
        await b.shot(shots / "race-summary.png")
    await b.js("document.querySelector('#sum-close').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden')", 10, "back to the menu")
    # "Loading terrain" is for the 3D view: never drawn over the menu (the preview loads behind it)
    hidden = await b.js("const l = document.querySelector('#loading'); l.classList.remove('hidden');"
                        " const d = getComputedStyle(l).display; l.classList.add('hidden'); return d;")
    assert hidden == "none", f"the loading box shows over the menu ({hidden})"
    # watch the rest as a spectator
    await b.js("document.querySelector('[data-tab=events]').click();")
    await b.until(f"document.querySelector('{card} button[data-act=watch]')", 30, "Watch button")
    await b.js(f"document.querySelector('{card} button[data-act=watch]').click();")
    # One step at a time, each with what it saw on a timeout. The 3D check doesn't ask for a
    # fixed number of riders near the leader: how far the field has spread by now depends on
    # how long the steps before took (a busy machine), so it checks that every rider the race
    # view has near the camera's subject is drawn.
    spec = """({ spectating: window.simbici.app.spectating, spec: !document.querySelector('#race-spec').classList.contains('hidden'),
      rows: document.querySelectorAll('#race-panel tr[data-id]').length, view: !!window.simbici.race.view,
      phase: window.simbici.race.view && window.simbici.race.view.phase,
      racing: window.simbici.race.view && window.simbici.race.view.riders.filter(r => r.state === 'racing').length,
      drawn: window.simbici.world.racers ? window.simbici.world.racers.size : null })"""
    await b.until("window.simbici.app.spectating && !document.querySelector('#race-spec').classList.contains('hidden')",
                  60, "spectator view", spec)
    await b.until("window.simbici.race.view && window.simbici.race.view.role === 'spectator'"
                  " && document.querySelectorAll('#race-panel tr[data-id]').length >= 30", 30, "the field in the spectator leaderboard", spec)
    near = """(() => { const v = window.simbici.race.view, w = window.simbici.world;
      return v.riders.filter(r => (r.state === 'racing' || r.state === 'finished')
        && Math.abs(r.distance - v.subject_distance) < 1500).map(r => [r.id, w.racers && w.racers.has(r.id)]); })()"""
    await b.until(f"(() => {{ const n = {near}; return n.length > 0 && n.every(x => x[1]); }})()", 30,
                  "the riders near the leader drawn in 3D", f"{{ ...{spec}, near: {near} }}")
    await b.until("/Watching/.test(document.querySelector('#ride-state').textContent)", 20, "spectator HUD", spec)
    print("  spectating:", await b.js(f"return JSON.stringify({spec});"))
    await asyncio.sleep(3)
    if shots:
        await b.shot(shots / "race-spectate.png")
    await b.js("document.querySelector('#race-leave').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden') && !window.simbici.race.active", 20, "left the race")
    print("  watched the race as a spectator")


async def builder_step(b: Browser, shots: Path | None) -> None:
    """Build a route on the map in straight-line mode, save it, ride it; browse the climbs."""
    await b.js("document.querySelector('[data-tab=routes]').click(); document.querySelector('#btn-build').click();")
    await b.until("window.L && window.simbici.builder.map && !document.querySelector('#builder').classList.contains('hidden')",
                  30, "the builder map")
    # three clicks beside a sample route (its terrain tiles are cached), drawn as straight lines
    await b.js("""const B = window.simbici.builder, r = window.simbici.app.route.points;
      B.setMode('straight'); B.map.setView([r[0][0], r[0][1]], 14);
      for (const i of [0, 60, 120]) B.map.fire('click', { latlng: L.latLng(r[i][0] + 0.0005, r[i][1]) });""")
    await b.until("window.simbici.builder.state.wps.length === 3 && window.simbici.builder.idle()", 40, "the builder's preview")
    await b.js("window.simbici.builder.undo();")
    await b.until("window.simbici.builder.state.wps.length === 2", 10, "undo")
    await b.js("window.simbici.builder.redo();")
    await b.until("window.simbici.builder.state.wps.length === 3 && window.simbici.builder.idle()", 30, "redo")
    stats = await b.js("return [document.querySelector('#bd-dist').textContent, document.querySelector('#bd-gain').textContent,"
                       " document.querySelectorAll('#bd-map .bd-pt').length, document.querySelectorAll('#bd-map path').length];")
    assert float(stats[0]) > 0.5 and stats[2] == 3 and stats[3] >= 2, f"builder not drawn: {stats}"
    print(f"  built a route: {stats[0]} km, {stats[1]} m climbing, {stats[2]} points")
    await asyncio.sleep(2)
    if shots:
        await b.shot(shots / "builder.png")
    await b.js("document.querySelector('#bd-name').value = 'Smoke built route'; document.querySelector('#bd-save').click();")
    await b.until("document.querySelector('#builder').classList.contains('hidden') && window.simbici.app.route"
                  " && window.simbici.app.route.name === 'Smoke built route' && window.simbici.world.routeId === window.simbici.app.route.id"
                  " && window.simbici.world.geo", 60, "the built route saved and selected")
    built = await b.js("return window.simbici.app.route.built.waypoints.length;")
    assert built == 3, f"waypoints not kept: {built}"
    await b.js("window.simbici.app.workoutId = null; document.querySelector('#ghost').value = ''; document.querySelector('#btn-ride').click();")
    await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "built route ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.distance > 5", 40, "riding the built route")
    await asyncio.sleep(2)
    if shots:
        await b.shot(shots / "builder-ride.png")
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#sum-close')", 60, "built route summary")
    await b.js("document.querySelector('#sum-close').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden')", 10, "back to the menu")
    print("  rode the built route")
    # the famous-climb library: browse and search (adding one needs the routing service)
    await b.js("document.querySelector('#btn-climbs').click();")
    await b.until("document.querySelectorAll('#climbs-dialog tbody tr[data-id]').length >= 30", 20, "the climb list")
    await b.js("const q = document.querySelector('#cl-q'); q.value = 'ventoux'; q.dispatchEvent(new Event('input'));")
    await b.until("document.querySelectorAll('#climbs-dialog tbody tr[data-id]').length === 3", 10, "climb search")
    await b.js("const q = document.querySelector('#cl-q'); q.value = ''; q.dispatchEvent(new Event('input'));"
               "const c = document.querySelector('#cl-country'); c.value = 'Belgium'; c.dispatchEvent(new Event('change'));")
    await b.until("document.querySelectorAll('#climbs-dialog tbody tr[data-id]').length >= 3", 10, "climb country filter")
    if shots:
        await b.js("const c = document.querySelector('#cl-country'); c.value = ''; c.dispatchEvent(new Event('change'));")
        await b.shot(shots / "climbs.png")
    await b.js("document.querySelector('#cl-close').click(); document.querySelector('#btn-link').click();")
    await b.until("!document.querySelector('#link-row').classList.contains('hidden')", 10, "the link import row")
    if shots:
        await b.shot(shots / "link-import.png")
    print("  browsed the famous climbs and opened the link import")


async def motivation_step(b: Browser, shots: Path | None) -> None:
    """Goals & achievements on the Rider tab: earned achievements, a weekly goal drawn as rings,
    locked looks greyed out in "Your look"; then off (all gone) and on again."""
    await b.js("document.querySelector('[data-tab=settings]').click();")
    await b.until("document.querySelector('#mot-box .mot-ach.earned') && !document.querySelector('#mot-box').classList.contains('hidden')",
                  20, "achievements on the Rider tab")
    await b.js("document.querySelector('#mot-box [data-mot=edit]').click();")
    await b.until("document.querySelector('.mot-goals-form')", 5, "goals form")
    await b.js("""const f = document.querySelector('.mot-goals-form');
      f.elements['week.distance_km'].value = '50'; f.elements['week.rides'].value = '3';
      f.querySelector('button[type=submit]').click();""")
    await b.until("document.querySelectorAll('#mot-box .mot-ring').length === 2", 10, "goal rings")
    await b.until("[...document.querySelectorAll('#look-editor option')].some(o => o.disabled && /Unlock:/.test(o.textContent))",
                  10, "locked looks in the editor")
    unlocked = await b.js("return [...document.querySelectorAll('#look-editor select[data-k=badge] option')]"
                          ".filter(o => !o.disabled && !o.hidden).map(o => o.value);")
    assert "first" in unlocked, f"the First ride badge should be unlocked: {unlocked}"
    n = await b.js("return [document.querySelector('#mot-box .mot-head .hint').textContent,"
                   " document.querySelectorAll('#look-editor option[disabled]').length];")
    print(f"  goals & achievements: {n[0]}, goal rings drawn, {n[1]} looks locked in the editor")
    if shots:
        await b.js("document.querySelector('#mot-box details').open = true;")
        await b.shot(shots / "motivation-rider-tab.png")
        await b.js("document.querySelector('#look-editor').scrollIntoView();")
        await asyncio.sleep(0.5)
        await b.shot(shots / "motivation-look-editor.png")
        await b.js("document.querySelector('#mot-box details').open = false;")
    toggle = """const f = document.querySelector('#settings-form'); f.elements.motivation_enabled.checked = %s;
      f.querySelector('button[type=submit]').click();"""
    await b.js(toggle % "false")
    await b.until("document.querySelector('#mot-box').classList.contains('hidden')"
                  " && ![...document.querySelectorAll('#look-editor option')].some(o => o.disabled)", 10, "motivation off")
    await b.js(toggle % "true")
    await b.until("!document.querySelector('#mot-box').classList.contains('hidden')", 10, "motivation on again")
    await b.js("document.querySelector('[data-tab=routes]').click();")


async def companion_step(b: Browser, shots: Path | None) -> None:
    """Pair a phone-sized page with the QR code's URL and ride with it as a remote."""
    await b.js("document.querySelector('[data-tab=settings]').click();")
    await b.until("document.querySelector('#cp-toggle')", 20, "the phone companion panel")
    await b.js("document.querySelector('#cp-toggle').click();")
    await b.until("window.simbici.companion.status.listening && document.querySelector('#cp-pair')", 20, "the companion listening",
                  diag="window.simbici.companion.status")
    await b.js("document.querySelector('#cp-pair').click();")
    await b.until("document.querySelector('#companion-panel .cp-qr svg') && document.querySelector('#cp-code')", 20, "the pairing QR code")
    url = await b.js("return window.simbici.companion.status.pairing.urls[0];")
    code = await b.js("return document.querySelector('#cp-code').textContent;")
    assert url.endswith("#pair=" + code), f"QR code URL {url} does not carry the code {code}"
    if shots:
        await b.js("document.querySelector('#companion-panel').scrollIntoView();")
        await b.shot(shots / "companion-desktop-pairing.png")
    # a ride with a workout, started on the computer
    await b.js("""document.querySelector('[data-tab=workouts]').click();
      const cards = [...document.querySelectorAll('#workout-list .card')];
      (cards.find(c => /sweet spot/i.test(c.textContent)) || cards.find(c => c.dataset.id)).click();
      document.querySelector('#ghost').value = ''; document.querySelector('#btn-ride').click();""")
    await b.until("window.simbici.app.wk", 10, "a workout picked", diag="document.querySelectorAll('#workout-list .card').length")
    await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.distance > 2", 40, "riding")
    phone = Tab(b)
    try:
        await phone.start(390, 844)
        await phone.cmd("Page.navigate", url=url)       # what scanning the QR code opens
        await phone.until("window.companion && window.companion.connected && window.companion.last && window.companion.last.type === 'state'"
                          " && !document.querySelector('#main').classList.contains('hidden')", 30, "the phone paired and connected",
                          diag="{ pair: document.querySelector('#pair-msg') && document.querySelector('#pair-msg').textContent, c: window.companion && window.companion.connected }")
        assert "#pair=" not in await phone.js("return location.href;"), "the pairing code stays in the address bar"
        await b.until("(window.simbici.companion.refresh(), window.simbici.companion.status.devices.some(d => d.connected))", 15, "the phone listed as connected on the computer")
        await phone.until("document.querySelector('#wk-target').textContent.includes('W') && document.querySelector('#m-power').textContent !== '--'",
                          15, "the workout and power on the phone")
        # shift from the phone: the desktop HUD shows the new gear
        g = await b.js("return window.simbici.app.last.gear;")
        await phone.js("document.querySelector('#b-up').click();")
        await b.until(f"document.querySelector('#gear').textContent === 'Gear {g + 1}'", 15, "the phone's shift on the desktop HUD")
        await phone.until(f"document.querySelector('#m-gear').textContent === '{g + 1}'", 10, "the gear on the phone")
        # pause and resume from the phone
        await phone.js("document.querySelector('#b-pause').click();")
        await b.until("window.simbici.app.last.state === 'paused' && document.querySelector('#ride-state').textContent === 'Paused'",
                      15, "paused from the phone")
        await phone.until("document.querySelector('#b-pause').textContent === 'Resume'", 10, "Resume on the phone")
        await phone.js("document.querySelector('#b-pause').click();")
        await b.until("window.simbici.app.last.state === 'riding'", 15, "resumed from the phone")
        await phone.js("document.querySelector('#b-lap').click();")
        await phone.until("window.companion.last.markers === 1", 10, "a lap marker")
        print(f"  phone companion: paired, gear {g} -> {g + 1} and pause / resume from the phone on the desktop HUD")
        await asyncio.sleep(2)
        if shots:
            await phone.shot(shots / "companion-phone-ride.png")
            await phone.js("document.querySelector('nav button[data-tab=screen]').click();")
            await phone.until("window.companion.route && window.companion.route.points.length > 1", 10, "the route on the phone")
            await asyncio.sleep(1.5)
            await phone.shot(shots / "companion-phone-screen.png")
            await phone.js("document.querySelector('nav button[data-tab=ride]').click();")
            await phone.viewport(844, 390)
            await asyncio.sleep(1.5)
            await phone.shot(shots / "companion-phone-landscape.png")
            await phone.viewport(390, 844)
        # end the ride from the phone, after its confirm
        await phone.js("document.querySelector('#b-end').click();")
        await phone.until("!document.querySelector('#confirm').classList.contains('hidden')", 5, "the end-ride confirm")
        if shots:
            await phone.shot(shots / "companion-phone-confirm.png")
        await phone.js("document.querySelector('#confirm-yes').click();")
        await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#sum-close')", 30,
                      "the ride summary on the computer after ending from the phone")
        await phone.until("window.companion.last.type === 'idle' && !document.querySelector('#idle').classList.contains('hidden')", 10,
                          "the phone back to waiting")
        await b.js("document.querySelector('#sum-close').click();")
        # remove the phone: it is signed out at once
        await b.js("document.querySelector('[data-tab=settings]').click(); window.simbici.askOptions.yes = true;")
        await b.until("document.querySelector('[data-revoke]')", 10, "the paired phone in the list")
        await b.js("document.querySelector('[data-revoke]').click();")
        await phone.until("!document.querySelector('#pair').classList.contains('hidden')", 15, "the removed phone back on the pairing screen")
        if shots:
            await phone.shot(shots / "companion-phone-pair.png")
        await b.js("document.querySelector('#cp-toggle').click();")
        await b.until("!window.simbici.companion.status.enabled", 10, "the companion off")
        print("  phone companion: ended the ride from the phone, removed it, turned the companion off")
    finally:
        await phone.close()


def _locale(code: str) -> dict:
    import importlib.util
    spec = importlib.util.spec_from_file_location("i18n_check", ROOT / "scripts" / "i18n_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.flatten(json.loads((ROOT / "simbici" / "web" / "locales" / f"{code}.json").read_text(encoding="utf-8")))


async def i18n_step(b: Browser, shots: Path | None) -> None:
    """Español from the Rider tab: the page switches without reloading, every tab, the workout
    editor and the ride HUD show Spanish, no raw translation key is visible; then back to English."""
    en, es = _locale("en"), _locale("es")
    keys = json.dumps(sorted(k for k, v in en.items() if isinstance(v, str)))
    set_lang = """document.querySelector('[data-tab=settings]').click();
      const f = document.querySelector('#settings-form'); f.elements.language.value = %s;
      f.querySelector('button[type=submit]').click();"""
    no_keys = f"""const keys = {keys}; const text = document.body.innerText;
      return keys.filter(k => text.includes(k)).slice(0, 5);"""
    await b.js("window.__boot = performance.timeOrigin;")
    await b.js(set_lang % "'es'")
    await b.until("document.documentElement.lang === 'es'", 15, "the page in Spanish")
    assert await b.js("return window.__boot === performance.timeOrigin;"), "switching language reloaded the page"
    nav = [(tab, es[key]) for tab, key in (("routes", "menu.routes"), ("workouts", "menu.workouts"),
                                           ("devices", "menu.devices"), ("settings", "menu.rider"),
                                           ("activities", "menu.activities"), ("group", "menu.group"),
                                           ("events", "menu.events"))]
    await b.until(" && ".join(f"document.querySelector('nav [data-tab={tab}]').textContent.includes({json.dumps(txt)})"
                              for tab, txt in nav), 10, "Spanish tab names",
                  diag="[...document.querySelectorAll('nav button')].map(x => x.textContent)")
    await b.until(f"document.querySelector('#settings-form').textContent.includes({json.dumps(es['settings.language.label'])})",
                  10, "the Rider tab in Spanish")
    for tab, _ in nav:
        await b.js(f"document.querySelector('nav [data-tab={tab}]').click();")
        await asyncio.sleep(0.6)
        shown = await b.js(no_keys)
        assert not shown, f"translation keys shown on the {tab} tab: {shown}"
        if shots:
            await b.shot(shots / f"i18n-es-{tab}.png")
    # the workout editor
    await b.js("document.querySelector('nav [data-tab=workouts]').click(); document.querySelector('#btn-new-workout').click();")
    await b.until("!document.querySelector('#workout-editor').classList.contains('hidden')", 10, "the workout editor in Spanish")
    await asyncio.sleep(0.5)
    assert not await b.js(no_keys), "translation keys shown in the workout editor"
    if shots:
        await b.shot(shots / "i18n-es-workout-editor.png")
    await b.js("document.querySelector('#workout-editor [data-act=cancel]').click();")
    # a short free ride: the HUD in Spanish
    await b.js("""document.querySelector('nav [data-tab=routes]').click();
      window.simbici.app.workoutId = null; document.querySelector('#btn-ride').click();""")
    await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "Spanish ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.distance > 2", 40, "Spanish ride to move")
    await asyncio.sleep(2)
    hud = await b.js("return document.querySelector('#hud').innerText;")
    assert es["hud.metric.cadence"] in hud, f"HUD not in Spanish: {hud[:300]}"
    assert not await b.js(no_keys), "translation keys shown on the HUD"
    if shots:
        await b.shot(shots / "i18n-es-hud.png")
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#sum-close')", 60, "Spanish summary")
    await asyncio.sleep(0.5)
    assert not await b.js(no_keys), "translation keys shown in the summary"
    if shots:
        await b.shot(shots / "i18n-es-summary.png")
    await b.js("document.querySelector('#sum-close').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden')", 10, "back to the menu")
    # and back to English
    await b.js(set_lang % "'en'")
    await b.until("document.documentElement.lang === 'en' && document.querySelector('nav [data-tab=routes]').textContent.includes("
                  f"{json.dumps(en['menu.routes'])})", 15, "the page back in English")
    print(f"  languages: switched to Español without reloading ({len(nav)} tabs, workout editor, HUD, summary), and back")
async def units_step(b: Browser, shots: Path | None) -> None:
    """Imperial from the Rider tab: the open views switch without reloading, weight fields show
    lb, and saving an untouched form keeps the kg exactly; then back to metric."""
    set_units = """document.querySelector('[data-tab=settings]').click();
      const f = document.querySelector('#settings-form'); f.elements.units.value = %s;
      f.querySelector('button[type=submit]').click();"""
    before = await b.js("return (await (await fetch('/api/settings')).json());")
    await b.js("window.__boot = performance.timeOrigin;")
    await b.js(set_units % "'imperial'")
    await b.until("document.querySelector('#hud [data-unit=speed]').textContent === 'mph'", 15, "mph on the HUD")
    assert await b.js("return window.__boot === performance.timeOrigin;"), "switching units reloaded the page"
    await b.until("document.querySelector('#settings-form [name=rider_weight_kg]') && document.querySelector('#settings-form').textContent.includes('(lb)')",
                  10, "the weight in lb")
    shown = await b.js("return document.querySelector('#settings-form [name=rider_weight_kg]').value;")
    assert abs(float(shown) - before["rider_weight_kg"] / 0.45359237) < 0.06, f"rider weight shown as {shown} lb"
    await b.js("document.querySelector('nav [data-tab=activities]').click();")
    await b.until("/\\d mi\\b/.test(document.querySelector('#activity-list').innerText)", 10, "ride history in miles",
                  diag="document.querySelector('#activity-list').innerText.slice(0, 300)")
    if shots:
        await b.shot(shots / "units-imperial-activities.png")
    # save the form untouched: the kg don't drift through lb
    await b.js("document.querySelector('[data-tab=settings]').click(); document.querySelector('#settings-form button[type=submit]').click();")
    await asyncio.sleep(1)
    after = await b.js("return (await (await fetch('/api/settings')).json());")
    assert after["units"] == "imperial", after["units"]
    assert (after["rider_weight_kg"], after["bike_weight_kg"]) == (before["rider_weight_kg"], before["bike_weight_kg"]), \
        f"weights drifted: {before['rider_weight_kg']}/{before['bike_weight_kg']} -> {after['rider_weight_kg']}/{after['bike_weight_kg']}"
    await b.js(set_units % "'metric'")
    await b.until("document.querySelector('#hud [data-unit=speed]').textContent === 'km/h'", 15, "km/h on the HUD again")
    print(f"  units: imperial without reloading (HUD, ride history, {float(shown):.1f} lb), weights kept exactly, and back to metric")


async def hud_text_step(b: Browser, shots: Path | None) -> None:
    """Rider tab → Ride screen text size → Extra large: applied without reloading; on a ride at
    1366×768 and 1280×720 the top bar stays inside the window (wrapping onto two rows if it has
    to) and the panels under it start below it; then back to Normal."""
    set_size = """document.querySelector('[data-tab=settings]').click();
      const f = document.querySelector('#settings-form'); f.elements.hud_text_size.value = %s;
      f.querySelector('button[type=submit]').click();"""
    await b.js("window.__boot = performance.timeOrigin;")
    await b.js(set_size % "'xlarge'")
    await b.until("getComputedStyle(document.documentElement).getPropertyValue('--hud-scale').trim() === '1.5'", 15, "the HUD scale at 150%")
    assert await b.js("return window.__boot === performance.timeOrigin;"), "the text size reloaded the page"
    await b.js("document.querySelector('[data-tab=routes]').click(); window.simbici.app.workoutId = null;"
               "document.querySelector('#ghost').value = ''; document.querySelector('#btn-ride').click();")
    await b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 30, "ride to open")
    await b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
    await b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.distance > 2", 40, "ride to start")
    check = """const bar = document.querySelector('.topbar').getBoundingClientRect();
      const ms = [...document.querySelectorAll('.topbar .metric')].filter(m => m.offsetParent);
      const lc = document.querySelector('#left-col').getBoundingClientRect();
      const ctl = [...document.querySelectorAll('.controls > *')].filter(e => e.offsetParent).map(e => e.getBoundingClientRect());
      return { w: innerWidth, left: bar.left, right: bar.right, bottom: bar.bottom, lcTop: lc.top,
        rows: new Set(ms.map(m => Math.round(m.getBoundingClientRect().top))).size,
        label: parseFloat(getComputedStyle(document.querySelector('.topbar .metric em[data-i18n]')).fontSize),
        ctlOut: ctl.some(r => r.left < 0 || r.right > innerWidth + 0.5 || r.bottom > innerHeight + 0.5) };"""
    seen = []
    try:
        for w, h in ((1366, 768), (1280, 720)):
            await b.cmd("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
            # the panels follow the top bar on its ResizeObserver: on a busy computer that can
            # run seconds after the resize (a wrong layout still fails below, with its numbers)
            try:
                await b.until(f"innerWidth === {w} && document.querySelector('#left-col').getBoundingClientRect().top"
                              " >= document.querySelector('.topbar').getBoundingClientRect().bottom", 20, "the panels under the top bar")
            except AssertionError:
                pass
            await asyncio.sleep(0.5)
            r = await b.js(check)
            assert r["w"] == w, r
            assert r["left"] >= 0 and r["right"] <= w + 0.5, f"the top bar leaves the {w}×{h} window at Extra large: {r}"
            assert r["lcTop"] >= r["bottom"], f"the panels start under the top bar at {w}×{h}: {r}"
            assert not r["ctlOut"], f"a control is outside the {w}×{h} window: {r}"
            # the map credits: on a wide screen, along the bottom edge under the control bar
            cr = await b.js("""const a = document.querySelector('#attrib').getBoundingClientRect(),
              c = [...document.querySelectorAll('.controls > *')].filter(e => e.offsetParent).map(e => e.getBoundingClientRect().bottom);
              return { top: a.top, bottom: a.bottom, h: a.height, ctl: Math.max(...c), txt: document.querySelector('#attrib').textContent.length };""")
            if cr["txt"]:
                assert cr["top"] >= cr["ctl"] - 0.5 and cr["bottom"] <= h + 0.5, f"the credits overlap the controls at {w}×{h}: {cr}"
            assert r["label"] >= 19, f"the top bar labels are not at 150%: {r}"
            seen.append(f"{w}×{h}: {r['rows']} row(s), {r['right'] - r['left']:.0f} px wide")
            if shots:
                await b.shot(shots / f"hud-xlarge-{w}x{h}.png")
        # a phone in screen mode, at Normal text: the road keeps most of the screen (landscape: the
        # numbers on one row, the controls on one row that scrolls sideways; portrait: the controls too)
        await b.js(set_size % "'normal'")
        await b.until("getComputedStyle(document.documentElement).getPropertyValue('--hud-scale').trim() === '1'", 15, "the HUD scale at 100%")
        phone = """const bar = document.querySelector('.topbar').getBoundingClientRect();
          // a row: controls whose middles are within 10 px (buttons and labels differ in height)
          const mids = [...document.querySelectorAll('.controls > *')].filter(e => e.offsetParent).map(e => { const q = e.getBoundingClientRect(); return (q.top + q.bottom) / 2; }).sort((x, y) => x - y);
          const rows = mids.filter((m, i) => i === 0 || m - mids[i - 1] > 10).length;
          const prof = document.querySelector('#profile').getBoundingClientRect();
          return { w: innerWidth, h: innerHeight, barH: bar.height, barOut: bar.left < 0 || bar.right > innerWidth + 0.5,
            ctlRows: rows, open: prof.top - bar.bottom };"""
        for w, h, landscape in ((844, 390, True), (390, 844, False)):
            await b.cmd("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=2, mobile=True)
            await b.until(f"innerWidth === {w} && innerHeight === {h}", 20, f"the {w}×{h} phone")
            await asyncio.sleep(1.5)       # (the bars' ResizeObservers)
            r = await b.js(phone)
            assert not r["barOut"], f"the top bar leaves the {w}×{h} phone: {r}"
            assert r["ctlRows"] == 1, f"the controls take {r['ctlRows']} rows on the {w}×{h} phone: {r}"
            if landscape:
                assert r["barH"] < 0.2 * h, f"the top bar takes {r['barH']:.0f} of {h} px on the {w}×{h} phone: {r}"
            assert r["open"] > 0.45 * h, f"only {r['open']:.0f} of {h} px of road between the bars on the {w}×{h} phone: {r}"
            seen.append(f"phone {w}×{h}: road {r['open'] / h:.0%} of the height")
            if shots:
                await b.shot(shots / f"hud-phone-{w}x{h}.png")
    finally:
        await b.cmd("Emulation.setDeviceMetricsOverride", width=1600, height=900, deviceScaleFactor=1, mobile=False)
    await b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click(); document.querySelector('#end-save')?.click();")
    await b.until("!document.querySelector('#summary').classList.contains('hidden')", 60, "the ride summary")
    await b.js("document.querySelector('#sum-close').click();")
    await b.until("!document.querySelector('#menu').classList.contains('hidden')", 10, "back to the menu")
    await b.js(set_size % "'normal'")
    await b.until("getComputedStyle(document.documentElement).getPropertyValue('--hud-scale').trim() === '1'", 15, "the HUD scale back at 100%")
    print("  ride screen text Extra large without reloading; top bar inside the window (" + "; ".join(seen) + "), and back to Normal")


async def backup_step(b: Browser, workdir: Path, shots: Path | None, n_samples: int) -> None:
    """Download a backup in the UI, restore it into a fresh simbici, see the rides and routes."""
    downloads = workdir / "downloads"
    downloads.mkdir(exist_ok=True)
    try:
        await b.cmd("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(downloads))
    except RuntimeError:
        await b.cmd("Page.setDownloadBehavior", behavior="allow", downloadPath=str(downloads))
    n_routes = await b.js("return (await (await fetch('/api/routes')).json()).length;")
    n_acts = await b.js("return (await (await fetch('/api/activities')).json()).length;")
    await b.js("document.querySelector('[data-tab=settings]').click();")
    await b.until("document.querySelector('#bk-download')", 10, "the backup panel")
    await b.js("document.querySelector('#bk-download').click();")
    t0 = time.time()
    while time.time() - t0 < 60:
        got = [p for p in downloads.glob("simbici-backup-*.zip")]
        if got and not list(downloads.glob("*.crdownload")):
            break
        await asyncio.sleep(0.25)
    else:
        raise AssertionError("no backup downloaded")
    zipf = got[0]
    print(f"  backup downloaded: {zipf.name}, {zipf.stat().st_size // 1024} KB")
    # a second simbici with an empty data folder
    home2 = workdir / "home2"
    home2.mkdir()
    (home2 / "companion.json").write_text(json.dumps({"enabled": False, "port": free_port()}), encoding="utf-8")
    port = free_port()
    logf = open(workdir / "server2.log", "w+", encoding="utf-8")
    srv = _spawn([sys.executable, "-m", "simbici", "serve", "--sim", "--no-browser", "--port", str(port)],
                           env=dict(os.environ, SIMBICI_HOME=str(home2), SIMBICI_COMPANION_BIND="127.0.0.1", SIMBICI_KEEP_AWAKE="off", SIMBICI_SAMPLES="0"),
                           cwd=ROOT, stdout=logf, stderr=subprocess.STDOUT, text=True)
    tab = None
    try:
        wait_http(f"http://127.0.0.1:{port}/")
        tab = Tab(b)
        await tab.start(1600, 900)
        await tab.cmd("Emulation.setDeviceMetricsOverride", width=1600, height=900, deviceScaleFactor=1, mobile=False)
        await tab.cmd("Page.navigate", url=f"http://127.0.0.1:{port}/")
        await tab.until("window.simbici && window.simbici.backups && document.querySelector('#bk-file')", 60, "the fresh app")
        assert await tab.js("return window.simbici.app.routes.length;") == 0
        await tab.js("document.querySelector('[data-tab=settings]').click();")
        doc = await tab.cmd("DOM.getDocument")
        node = await tab.cmd("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector="#bk-file")
        await tab.cmd("DOM.setFileInputFiles", files=[str(zipf)], nodeId=node["nodeId"])
        await tab.until("document.querySelector('#bk-preview')", 30, "the restore preview",
                        diag="document.querySelector('#backup-panel').innerText.slice(0, 300)")
        text = await tab.js("return document.querySelector('#bk-preview').innerText;")
        assert f"{n_acts} activities" in text and f"{n_routes} routes" in text, text
        if shots:
            await tab.js("document.querySelector('#backup-panel').scrollIntoView();")
            await tab.shot(shots / "backup-restore-preview.png")
        await tab.js("document.querySelector('#bk-restore').click();")
        # the page reloads with the restored data
        await tab.until(f"window.simbici && window.simbici.app.routes.length === {n_routes}", 60, "the restored routes")
        await tab.js("document.querySelector('[data-tab=activities]').click();")
        await tab.until(f"document.querySelectorAll('#activity-list tr[data-id]').length === {n_acts}", 30, "the restored rides")
        print(f"  restored into a fresh simbici: {n_routes} routes, {n_acts} rides, from the Rider tab")
    finally:
        if tab:
            await tab.close()
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
            srv.wait()
        logf.seek(0)
        out = logf.read()
        logf.close()
        if "Traceback" in out:
            print(out)
            raise AssertionError("the second server raised an exception (see log above)")


def main() -> int:
    atexit.register(_reap)
    for sig in (signal.SIGTERM, signal.SIGINT) + ((signal.SIGHUP,) if hasattr(signal, "SIGHUP") else ()):
        signal.signal(sig, _on_signal)
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome")
    ap.add_argument("--shots", help="folder to save screenshots in")
    ap.add_argument("--window", default="1600,900", help="browser window size W,H (smaller = less software-GL work)")
    ap.add_argument("--max-fps", type=int, default=0, help="cap the app's frame rate (CI: leaves CPU for the test)")
    ap.add_argument("--quality", default="medium", choices=["tablet", "low", "medium", "high"], help="3D render quality preset")
    ap.add_argument("--slow", type=float, default=None,
                    help="make every wait this many times longer (default: from this computer's load, 1 when it is idle)")
    a = ap.parse_args()
    slow = a.slow if a.slow is not None else busy_factor()
    if slow > 1:
        print(f"  waits x{slow:g} (a busy computer: --slow 1 for the usual waits)")
    chrome = find_chrome(a.chrome)
    if not chrome:
        print("Chrome/Chromium/Edge not found; pass --chrome PATH")
        return 2
    if a.shots:
        Path(a.shots).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        errors = asyncio.run(smoke(chrome, Path(td), Path(a.shots) if a.shots else None, a.quality, a.max_fps, a.window, slow))
    if errors:
        print("JS errors:\n  " + "\n  ".join(errors))
        return 1
    print("browser smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
