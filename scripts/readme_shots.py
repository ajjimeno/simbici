"""The README's screenshots, taken the same way every time.

  python scripts/readme_shots.py [--out docs/readme] [--only climb,track,...] [--gl gpu|swiftshader]

It starts `simbici serve --sim` on a throw-away data folder (never ~/.simbici), with a
fixed rider, look and settings, uploads the sample routes, and drives the app in headless
Chrome at 1600×900 on the *high* graphics preset. Before each shot it waits until the
terrain, imagery and OpenStreetMap scenery have finished loading and no "Loading…" box shows,
and it hides the simulator's controls. Shots are JPEG (quality 80; the two heroes at the
top of the README, hero-road and hero-track, 85).

The routes need terrain and imagery tiles and OpenStreetMap scenery from the network; the map
attributions stay on screen as the app shows them. Tiles and scenery are kept between runs
(--cache) and the scenery is fetched here from each Overpass server in turn. The saved ride (activity.jpg) is ridden by
the simulator faster than real time in this script, so it has a full climb and a workout.

Look at every picture before committing it: nothing half-loaded, no overlays.
"""
from __future__ import annotations

import argparse
import asyncio
import atexit
import base64
import hashlib
import json
import os
import random
import signal
import subprocess
import sys
import shutil
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smoke_browser import ROOT, Browser, _on_signal, _reap, _spawn, find_chrome, free_port, upload, wait_http  # noqa: E402

SHOTS = ("routes", "look", "activity", "climb", "town", "track", "derny", "race", "hero-road", "hero-track",
         "guide-tour", "guide-devices", "guide-part", "guide-estimate", "guide-plan")
# the guides' pictures (docs/guides/img; --lang es adds "-es" to their names):
#   python scripts/readme_shots.py --out docs/guides/img --only guide-tour,guide-devices,guide-part,guide-estimate,guide-plan [--lang es]
GUIDE_ROUTE = "Death Ride"
SUFFIX = ""
QUALITY = 80
RIDER = {"rider_weight_kg": 70, "ftp_w": 260, "max_hr": 188, "language": "en", "units": "metric",
         "scenery_from_osm": True, "auto_pause": False, "hud_text_size": "normal"}
LOOK = {
    "jersey": {"pattern": "sash", "colors": ["#0b4f8a", "#f2c230", "#ffffff"], "number": 27, "name": "SIMBICI"},
    "shorts": "bib", "helmet": {"color": "#f2c230", "shape": "road"}, "glasses": "mirror",
    "socks": {"color": "#ffffff", "height": "high"}, "shoes": "#ffffff", "skin": "medium", "ponytail": False,
    "body": {"height": 1.78, "build": "regular"},
    "bike": {"frame": "#0b4f8a", "wheels": "deep", "tape": "#f2c230"},
    "track": {"suit": "long", "helmet_color": "#0b4f8a", "visor": True, "overshoes": "matching",
              "timed": {"helmet": "aero", "wheels": "disc"}, "bunch": {"helmet": "road", "wheels": "spoked"}},
}

# Everything the 3D view is still waiting for: tiles in flight or without all their imagery,
# failed downloads to retry, the "Loading terrain…" box, and the route's scenery.
PENDING = """(() => {
  const w = window.simbici.world, out = [];
  if (w.loading) out.push(`${w.loading} tiles loading`);
  if (w.sharpening) out.push(`${w.sharpening} tiles sharpening`);
  if (!document.querySelector('#loading').classList.contains('hidden')) out.push('Loading box');
  if (!w.override) {
    const tiles = [...w.near.values(), ...w.far.values(), ...w.horizon.values()];
    if (!tiles.length) out.push('no tiles');
    const noImg = tiles.filter(t => t.imgMissing).length;
    if (noImg) out.push(`${noImg} tiles without all their imagery`);
    if (w.tileFails.size) out.push(`${w.tileFails.size} failed tiles`);
    if (window.__needScenery && !w.scenery) out.push('scenery');
  }
  return out.join(', ');
})()"""


# a km sign 20 to 40 m up the road, inside the middle of the picture
SIGN_IN_VIEW = """(() => { const w = window.simbici.world;
  const s = (w.signSpec || []).find(k => k.kind === 'km' && k.d > w.dist + 20 && k.d < w.dist + 40);
  if (!s) return false;
  const v = w.signFrame(s.d).p.clone(); v.y += 1.5; v.project(w.camera);
  return v.z < 1 && v.x > -0.55 && v.x < 0.55 && v.y > -0.3 && v.y < 0.5; })()"""
# the rider in a banked bend
IN_BEND = "window.simbici.track.view.T.at(window.simbici.app.last.track.s).bank > 25"
# road race: no other rider between the camera and mine (nearer the camera and in front of
# mine in the picture)
ME_IN_VIEW = """(() => { const w = window.simbici.world, cam = w.camera, c = cam.position;
  const at = (p) => { const v = p.clone(); v.y += 1.0; return v.project(cam); };
  const me = at(w.rider.position), d = c.distanceTo(w.rider.position);
  return ![...(w.racers || new Map()).values()].some(o => { if (!o.model || !o.model.visible) return false;
    const q = at(o.model.position);
    return o.model.position.distanceTo(c) < d + 0.3 && q.z < 1 && Math.abs(q.x - me.x) < 0.3; }); })()"""
# what the app does when a route is picked: get its scenery (the server downloads it once)
REFETCH_SCENERY = """const w = window.simbici.world, id = w.routeId;
  const r = await fetch(`/api/routes/${id}/scenery`); const sc = r.ok ? await r.json() : null;
  if (sc && sc.version && w.routeId === id) w.setScenery(sc);"""


def fetch_scenery(base: str, cache: Path, rid: str) -> None:
    """A route's OpenStreetMap scenery where the server looks for it (cache/osm/<id>.json),
    from the copy kept by route name, else downloaded here: each Overpass mirror in turn, a
    few rounds (the server itself waits 10 minutes after a failed download)."""
    from simbici import config, osm
    from simbici.tiles import DemSampler, TileCache
    route = api(base, "GET", f"/api/routes/{rid}")
    road = json.dumps([route["name"], route["points"][0], route["points"][-1], len(route["points"])])
    keep = cache / "readme-osm" / (hashlib.sha1(road.encode()).hexdigest()[:12] + ".json")   # the same road
    target = osm.cache_path(cache, rid)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:          # a copy in an older format (osm.VERSION) is downloaded again
        fresh = keep.exists() and json.loads(keep.read_text(encoding="utf-8")).get("version") == osm.VERSION
    except ValueError:
        fresh = False
    if fresh:
        shutil.copyfile(keep, target)
        return
    dem = DemSampler(TileCache(cache, config.Settings.load().tile_sources))
    for _ in range(4):
        for url in osm.OVERPASS:
            try:
                raw = osm.overpass(osm.query_text(route["points"]), [url])
                if not raw.get("elements"):
                    continue
                data = osm.build(route, raw, dem)
            except Exception:
                continue
            text = json.dumps(data, separators=(",", ":"))
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_text(text, encoding="utf-8")
            target.write_text(text, encoding="utf-8")
            print(f"  scenery for {route['name'][:40]}: {len(data['buildings'])} buildings")
            return
        time.sleep(30)
    print(f"  (no OpenStreetMap scenery for {route['name'][:40]}: every Overpass server failed)")


def api(base: str, method: str, path: str, body=None):
    req = urllib.request.Request(base + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        data = r.read()
        return json.loads(data) if data else None


class Shooter:
    def __init__(self, b: Browser, base: str, out: Path, work: Path):
        self.b, self.base, self.out, self.work = b, base, out, work
        self.activity_id = None

    async def settled(self, what: str, quiet_s: float = 4.0, timeout: float = 420) -> None:
        """Wait until nothing is loading, and has stayed so for ``quiet_s``."""
        t0, calm = time.time(), None
        last = ""
        while time.time() - t0 < timeout:
            pend = await self.b.js(f"return {PENDING};")
            if pend == "scenery" and int(time.time() - t0) % 45 == 44:
                await self.b.js(REFETCH_SCENERY)      # the first download failed (a busy Overpass server)
            if pend:
                calm, last = None, pend
            elif calm is None:
                calm = time.time()
            elif time.time() - calm >= quiet_s:
                return
            await asyncio.sleep(0.5)
        raise AssertionError(f"{what}: still loading after {timeout:.0f} s ({last})")

    async def shot(self, name: str, quality: int = QUALITY) -> Path:
        # nothing of the simulator's controls, no toasts
        await self.b.js("""document.querySelector('#sim-box').style.display = 'none';
          document.querySelectorAll('.toast').forEach(e => e.remove());""")
        r = await self.b.cmd("Page.captureScreenshot", timeout=120, format="jpeg", quality=quality)
        p = self.out / f"{name}.jpg"
        p.write_bytes(base64.b64decode(r["data"]))
        print(f"  {p.relative_to(ROOT) if p.is_relative_to(ROOT) else p}: {p.stat().st_size // 1024} KB")
        return p

    async def select_route(self, name: str, scenery: bool = True) -> str:
        await self.b.js("document.querySelector('[data-tab=routes]').click();")
        rid = await self.b.js(f"return window.simbici.app.routes.find(r => r.name.startsWith({json.dumps(name)})).id;")
        await self.b.js(f"window.__needScenery = {json.dumps(scenery)};"
                        f"document.querySelector('#route-list .card[data-id=\"{rid}\"]').click();")
        await self.b.until(f"window.simbici.world.routeId === '{rid}' && window.simbici.app.route && window.simbici.app.route.id === '{rid}'",
                           60, f"route {name}")
        return rid

    async def send(self, msg: dict) -> None:
        """Send the server a command the way the app does, on a WebSocket of its own."""
        await self.b.js(f"""const w = new WebSocket(`ws://${{location.host}}/ws`);
          await new Promise(r => w.onopen = r);
          w.send(JSON.stringify({json.dumps(msg)}));
          await new Promise(r => setTimeout(r, 300)); w.close();""")

    async def shift(self, delta: int) -> None:
        """Change the virtual gear the way the server receives it (the simulated rider follows)."""
        await self.send({"cmd": "shift", "delta": delta})

    async def ride(self, workout: str | None = None, camera: int = 0, gear_delta: int = 0) -> None:
        await self.b.js(f"window.simbici.app.workoutId = {json.dumps(workout)}; document.querySelector('#ghost').value = '';"
                        "document.querySelector('#btn-ride').click();")
        await self.b.until("window.simbici.app.last && ['ready', 'riding'].includes(window.simbici.app.last.state)", 60, "ride to open")
        await self.b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
        await self.b.until("window.simbici.app.last.state === 'riding'", 60, "ride to start")
        if gear_delta:
            await self.shift(gear_delta)
        await self.b.js(f"window.simbici.world.cameraMode = {camera}; window.simbici.world.camPos = null;")

    def upload_cut(self, spec: dict, d0: float, name: str) -> tuple[str, float]:
        """Upload the route from ``d0`` metres on (``spec``: its points, length and name).
        Returns the new route's id and where along the original it starts."""
        pts = spec["points"]
        step = spec["length"] / max(1, len(pts) - 1)
        i = int(d0 / step)
        gpx = self.work / f"{name}.gpx"
        trk = "".join(f'<trkpt lat="{p[0]}" lon="{p[1]}"><ele>{p[2]}</ele></trkpt>' for p in pts[i:])
        gpx.write_text(f'<?xml version="1.0"?><gpx version="1.1" creator="simbici"><trk><name>{spec["name"]}</name>'
                       f"<trkseg>{trk}</trkseg></trk></gpx>", encoding="utf-8")
        return upload(self.base, "routes", gpx)["id"], i * step

    async def road_camera(self, back: float, height: float, side: float, ahead: float, look_up: float = 1.0) -> None:
        """A lower, closer chase camera than the app's: ``back`` metres behind the rider,
        ``side`` metres to the right and ``height`` up, looking at the road ``ahead`` metres on
        (``look_up`` above it). Undone by road_camera_off."""
        await self.b.js(f"""const w = window.simbici.world;
          w.updateCamera = function (dt, rp, dir, dist = this.dist) {{
            const right = rp.clone().set(-dir.z, 0, dir.x);
            const p = rp.clone().addScaledVector(dir, -{back}).addScaledVector(right, {side}); p.y += {height};
            const a = this.geo.at(dist + {ahead}); a.y += {look_up};
            if (this.camera.view && this.camera.view.enabled) this.camera.clearViewOffset();
            this.camera.position.copy(p); this.camera.lookAt(a);
          }};""")

    async def road_camera_off(self) -> None:
        await self.b.js("delete window.simbici.world.updateCamera; window.simbici.world.camPos = null;")

    async def join_race(self, rid: str, body: dict) -> None:
        """Create a race on the in-app race server, sign up, and wait in its waiting room."""
        ev = await self.b.js(f"""const r = await fetch('/api/race/events', {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({json.dumps({**body, "route_id": rid})}) }});
          return [r.status, await r.json()];""")
        assert ev[0] == 201, ev
        eid = ev[1]["event"]["id"]
        card = f"#race-events .ev-card[data-id=\"{eid}\"]"
        await self.b.js("window.__needScenery = true; document.querySelector('[data-tab=events]').click();")
        await self.b.until(f"document.querySelector('{card} button[data-act=signup]')", 30, "event card")
        await self.b.js(f"document.querySelector('{card} button[data-act=signup]').click();")
        await self.b.until("document.querySelector('#su-ok') && !document.querySelector('#summary').classList.contains('hidden')", 30, "sign-up")
        await self.b.js("document.querySelector('#su-ok').click();")
        await self.b.until(f"document.querySelector('{card} button[data-act=ride]')", 30, "Ride button")
        await self.b.js(f"document.querySelector('{card} button[data-act=ride]').click();")
        await self.b.until("window.simbici.app.racing && window.simbici.app.last && window.simbici.app.last.state === 'ready'", 60, "waiting room")

    async def end_race(self) -> None:
        await self.b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click();")
        await self.b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#sum-close')", 60, "race summary")
        await self.b.js("document.querySelector('#sum-close').click();")

    async def end_ride(self) -> None:
        # (End ride asks: save, discard or keep riding)
        await self.b.js("window.simbici.askOptions.yes = true; document.querySelector('#btn-end').click();"
                        " document.querySelector('#end-save')?.click();")
        await self.b.until("!document.querySelector('#summary').classList.contains('hidden') && document.querySelector('#sum-close')", 60, "summary")
        await self.b.js("document.querySelector('#sum-close').click();")
        await self.b.until("!document.querySelector('#menu').classList.contains('hidden')", 20, "back to the menu")

    # ------------------------------------------------------------------ the shots --
    # ---------------------------------------------------------------- guides --
    async def guide_tour(self) -> None:
        """The first-ride tour, on its "Set up the ride and go" step."""
        await self.select_route("Mt Buller")
        await self.settled("guide-tour")
        await self.b.js("document.querySelector('#btn-tour').click();")
        for _ in range(6):
            await self.b.js("document.querySelector('#tour [data-go=\"1\"]').click();")
            await asyncio.sleep(0.4)
        await asyncio.sleep(1)
        await self.shot("guide-tour" + SUFFIX)
        await self.b.js("document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));")

    async def guide_devices(self) -> None:
        await self.b.js("document.querySelector('[data-tab=devices]').click();")
        await asyncio.sleep(2)
        await self.shot("guide-devices" + SUFFIX)
        await self.b.js("document.querySelector('[data-tab=routes]').click();")

    async def guide_part(self) -> None:
        """From / to on the Death Ride: the foot of the first climb to its top."""
        await self.select_route(GUIDE_ROUTE)
        await self.b.until("!document.querySelector('#part-box').classList.contains('hidden')", 60, "From / to")
        await self.b.js("""const f = document.querySelector('#part-from'); f.value = f.options[1].value; f.dispatchEvent(new Event('change'));
          const t = document.querySelector('#part-to'); t.value = t.options[0].value; t.dispatchEvent(new Event('change'));""")
        await self.settled("guide-part")
        await self.shot("guide-part" + SUFFIX)
        await self.b.js("""const f = document.querySelector('#part-from'); f.value = f.options[0].value; f.dispatchEvent(new Event('change'));
          const t = document.querySelector('#part-to'); t.value = t.options[t.options.length - 1].value; t.dispatchEvent(new Event('change'));""")

    async def guide_estimate(self) -> None:
        """Time & food on the whole Death Ride: 65 % of FTP from 5:00, aiming for 10 h, living low."""
        await self.select_route(GUIDE_ROUTE)
        await self.settled("guide-estimate")
        await self.b.js("document.querySelector('#btn-estimate').click();")
        await self.b.until("document.querySelector('#est-dialog #est-target')", 60, "Time & food")
        # the panel's own fields (each change works the estimate out again)
        await self.b.js("""const set = (sel, v) => { const e = document.querySelector(sel); e.value = v; e.dispatchEvent(new Event('change')); };
          document.querySelector('#est-pct').value = '0.65'; document.querySelector('#est-start').value = '05:00';
          document.querySelector('#est-alt').value = 'low'; set('#est-target', '10');""")
        await self.b.until("document.querySelector('#est-dialog .est-need')", 60, "Time & food's target")
        await asyncio.sleep(1)
        await self.shot("guide-estimate" + SUFFIX)
        await self.b.js("document.querySelector('#est-close').click();")

    async def guide_plan(self) -> None:
        """The Mountain event plan, ending on the Death Ride's day (10 July 2027)."""
        await self.b.js("""await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ training_enabled: true }) });
          await fetch('/api/training/plan', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ template: 'mountain12', days_per_week: 5, event: '2027-07-10', event_name: 'Death Ride' }) });
          localStorage.setItem('simbici.tour', '1'); location.reload();""")
        await asyncio.sleep(2)
        await self.b.until("window.simbici && window.simbici.app.routes.length", 90, "app boot")
        await self.b.until("!document.querySelector('[data-tab=progress]').classList.contains('hidden')", 30, "Progress tab")
        await self.b.js("document.querySelector('[data-tab=progress]').click();")
        await self.b.until("document.querySelector('.tr-event-line')", 60, "the plan")
        await self.b.js("document.querySelector('.tr-event-line').scrollIntoView({ block: 'start' });")
        await asyncio.sleep(2)
        await self.shot("guide-plan" + SUFFIX)
        await self.b.js("""await fetch('/api/training/plan/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'quit' }) });
          await fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ training_enabled: false }) });
          document.querySelector('[data-tab=routes]').click();""")

    async def routes(self) -> None:
        """The route list, grouped by country, over the preview of a route."""
        await self.select_route("Mt Buller")
        await self.b.js("document.querySelector('#route-list').scrollTop = 0; window.scrollTo(0, 0);")
        await self.settled("routes")
        await self.shot("routes")

    async def climb(self) -> None:
        """A road climb in progress: the ride screen with the climb panel and a km sign ahead.
        The route starts 250 m before a km sign high on the climb (a copy cut from the sample)."""
        await self.select_route(CLIMB_ROUTE)
        spec = await self.b.js(f"""const w = window.simbici.world, r = window.simbici.app.route;
          const km = w.signSpec.filter(s => s.kind === 'km');
          return {{ km: km.map(s => [s.d, s.label]), points: r.points, length: w.geo.length, name: r.name }};""")
        km = [k for k in spec["km"] if k[1].startswith(CLIMB_SIGN + " ")]
        assert km, f"no km sign '{CLIMB_SIGN}' on {CLIMB_ROUTE}: {[k[1] for k in spec['km']]}"
        d0 = km[-1][0] - 250      # the last climb: the one to the summit
        rid, _ = self.upload_cut(spec, d0, "climb")
        await asyncio.to_thread(fetch_scenery, self.base, self.work / "home" / "cache", rid)
        await self.b.js("location.reload();")
        await self.b.until("window.simbici && window.simbici.app.routes.length", 60, "app reload")
        await self.b.js(f"window.__needScenery = true; document.querySelector('#route-list .card[data-id=\"{rid}\"]').click();")
        await self.b.until(f"window.simbici.world.routeId === '{rid}' && window.simbici.app.route", 60, "cut route")
        await self.ride(gear_delta=-9)      # a climbing gear: the simulated rider spins up the steep bits
        await self.b.until("!document.querySelector('#climb-panel').classList.contains('hidden')"
                           " && /to the top/.test(document.querySelector('#climb-panel').textContent)", 60, "climb panel")
        # the terrain loads while the rider climbs until a km sign of this (shorter) climb
        # stands well in view, 20 to 40 m up the road
        await self.settled("climb")
        await self.b.until(f"{SIGN_IN_VIEW} && !{PENDING}", 900, "a km sign in view")
        await self.shot("climb")
        await self.end_ride()
        api(self.base, "DELETE", f"/api/routes/{rid}")

    async def town(self) -> None:
        """Buildings from OpenStreetMap at the start of a route through a town."""
        await self.select_route(TOWN_ROUTE)
        await self.settled("town scenery", timeout=600)
        await self.b.until("(window.simbici.world.buildingStats || {}).buildings > 20", 60, "buildings")
        await self.ride(camera=0)
        await self.b.until(f"window.simbici.app.last.distance > {TOWN_AT}", 240, "into town")
        await self.settled("town")
        await self.shot("town")
        await self.end_ride()

    async def look(self) -> None:
        """Rider → Your look, with the turning preview."""
        await self.b.js("document.querySelector('[data-tab=settings]').click();")
        await self.b.until("document.querySelector('#look-editor canvas')", 30, "the look editor")
        await self.b.js("document.querySelector('#look-editor').scrollIntoView({ block: 'start' });")
        await asyncio.sleep(4)
        await self.shot("look")
        await self.b.js("document.querySelector('[data-tab=routes]').click();")

    async def activity(self) -> None:
        """The saved ride ridden by make_activity: charts, climbs and intervals."""
        await self.b.js("document.querySelector('[data-tab=activities]').click();")
        row = f"#activity-list tr[data-id=\"{self.activity_id}\"]"
        await self.b.until(f"document.querySelector('{row}')", 30, "the saved ride in the list")
        await self.b.js(f"document.querySelector('{row}').click();")
        await self.b.until("document.querySelector('#act-chart') && document.querySelectorAll('table.iv tr').length > 1", 30, "activity view")
        await asyncio.sleep(2)
        await self.shot("activity")
        await self.b.js("document.querySelector('#act-close').click(); document.querySelector('[data-tab=routes]').click();")

    async def track_ride(self, event: str, setup: str = "") -> None:
        await self.b.js("document.querySelector('[data-tab=track]').click();")
        await self.b.until("document.querySelector(`#track-body [data-ev=" + event + "]`) && window.simbici.world.override", 60, "the Track tab")
        await self.b.js(f"document.querySelector('#track-body [data-ev={event}]').click(); {setup} document.querySelector('#tk-go').click();")
        await self.b.until("window.simbici.app.last && window.simbici.app.last.track && ['ready', 'riding'].includes(window.simbici.app.last.state)", 60, "track ride")
        await self.b.js("if (window.simbici.app.last.state === 'ready') document.querySelector('#btn-go').click();")
        await self.b.until("window.simbici.app.last.state === 'riding'", 60, "track ride to start")

    async def close_camera(self, ahead: float, lateral: float, height: float, look: float) -> None:
        """A closer camera than the app's four: ``ahead`` metres along the track from the rider
        and ``lateral`` metres up the banking, looking at ``look`` metres ahead of the rider."""
        await self.b.js(f"""const v = window.simbici.track.view;
          v.updateCamera = function (dt, rp, s) {{
            const T = this.T, cam = this.world.camera, lane = 0.2 + this.lane;
            const q = T.surface(s + {ahead}, lane + {lateral}), a = T.surface(s + {look}, lane);
            cam.position.set(q[0], q[2] + {height}, -q[1]); cam.lookAt(a[0], a[2] + 0.8, -a[1]);
          }};""")

    async def track(self) -> None:
        """A 4 km pursuit: the rider on the aero bars, in the track kit, on the banking."""
        await self.track_ride("ip4000")
        await self.b.until("window.simbici.app.last.distance > 500", 240, "the pursuit up to speed")
        await self.close_camera(ahead=3.2, lateral=3.0, height=1.0, look=0.2)
        await self.b.until(IN_BEND, 120, "the rider in a bend")
        await self.shot("velodrome")
        await self.end_ride()

    async def derny(self) -> None:
        """Derny pacing at zone 2: the rider on the derny's wheel."""
        await self.track_ride("derny", "const sel = document.querySelector('#tk-d-target'); sel.value = 'power'; sel.onchange();")
        await self.b.until("window.simbici.track.view.dernyObj && window.simbici.track.view.dernyObj.visible"
                           " && window.simbici.app.last.distance > 800", 300, "the derny pacing")
        await self.close_camera(ahead=-2.0, lateral=3.4, height=1.4, look=2.5)
        try:
            await self.b.until("window.simbici.app.last.track.derny.mode === 'pace' && window.simbici.app.last.track.derny.gap_m < 2.5"
                               " && " + IN_BEND, 300, "on the derny's wheel")
        except AssertionError:
            print("  (the rider never got on the derny's wheel: shot anyway)")
        await self.shot("derny")
        await self.end_ride()

    async def race(self) -> None:
        """A road race against bots on the in-app race server: the field and the leaderboard."""
        rid = await self.b.js(f"return window.simbici.app.routes.find(r => r.name.startsWith({json.dumps(RACE_ROUTE)})).id;")
        await self.join_race(rid, {"name": "Sunday club race", "start_in_s": 40, "bots_per_category": 7, "format": "road"})
        await self.b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.race && window.simbici.app.last.race.phase === 'racing'", 120, "the gun")
        await self.b.js("window.simbici.world.cameraMode = 0; window.simbici.world.camPos = null;")
        await self.b.until(f"window.simbici.app.last.distance > {RACE_AT}", 240, "racing")
        await self.settled("race", quiet_s=2)
        await self.shot("race")
        await self.end_race()

    async def hero_road(self) -> None:
        """The README's first picture: a road race up a mountain, from inside the bunch.
        The race is on a copy of the sample cut HERO_ROAD_FROM metres up the climb, with the
        sample's OpenStreetMap scenery moved onto the copy (no download for the copy)."""
        full = max((r for r in api(self.base, "GET", "/api/routes") if r["name"].startswith(HERO_ROAD_ROUTE)),
                   key=lambda r: r["distance_m"])      # the sample, not a cut copy of it
        length, full = full["distance_m"], full["id"]
        cache = self.work / "home" / "cache"
        await asyncio.to_thread(fetch_scenery, self.base, cache, full)
        route = api(self.base, "GET", f"/api/routes/{full}")
        rid, d0 = self.upload_cut({"points": route["points"], "length": length, "name": route["name"]}, HERO_ROAD_FROM, "hero-road")
        assert cut_scenery(cache, full, rid, d0), "no scenery for the hero road"
        await self.b.js("location.reload();")
        await self.b.until("window.simbici && window.simbici.app.routes.length", 60, "app reload")
        await self.join_race(rid, HERO_ROAD_RACE)
        await self.settled("hero-road start", quiet_s=2)
        await self.b.until("window.simbici.app.last.state === 'riding' && window.simbici.app.last.race && window.simbici.app.last.race.phase === 'racing'", 240, "the gun")
        await self.shift(-9)        # a climbing gear: the simulated rider stays with the bunch
        await self.road_frame()
        await self.road_camera_off()
        await self.end_race()
        api(self.base, "DELETE", f"/api/routes/{rid}")

    async def road_frame(self) -> None:
        await self.road_camera(**HERO_ROAD_CAMERA)
        await self.b.until(f"window.simbici.app.last.distance > {HERO_ROAD_AT}", 300, "up the road")
        await self.settled("hero-road", quiet_s=2)
        try:
            await self.b.until(f"{ME_IN_VIEW} && !{PENDING}", 30, "a clear view of the rider")
        except AssertionError:
            print("  (a bot stayed between the camera and the rider: shot anyway)")
        await self.shot("hero-road", HERO_QUALITY)

    async def hero_track(self) -> None:
        """The README's second picture: a points race on the velodrome, the bunch on the banking."""
        # the same bots every time: the race's seed, which the Track tab leaves to the server
        await self.b.js(f"""if (!window.__seeded) {{ window.__seeded = true; const send = WebSocket.prototype.send;
          WebSocket.prototype.send = function (m) {{
            try {{ const o = JSON.parse(m); if (o.cmd === 'start_track' && o.options) {{ o.options.seed = {HERO_TRACK_SEED}; m = JSON.stringify(o); }} }} catch (e) {{}}
            return send.call(this, m); }}; }}""")
        await self.track_ride(HERO_TRACK_EVENT, f"const sel = document.querySelector('#tk-r-strength'); sel.value = '{HERO_TRACK_STRENGTH}'; sel.onchange();")
        await self.send({"cmd": "effort", "delta": HERO_TRACK_EFFORT})    # the simulated rider holds the bunch's wheels
        await self.track_frame()
        await self.end_ride()
        await self.send({"cmd": "effort", "delta": -HERO_TRACK_EFFORT})

    async def track_frame(self) -> None:
        await self.b.until(f"window.simbici.app.last.distance > {HERO_TRACK_AT}", 600, "into the race")
        await self.close_camera(**HERO_TRACK_CAMERA)
        await self.b.until(IN_BEND, 120, "the rider in a bend")
        await self.shot("hero-track", HERO_QUALITY)


CLIMB_ROUTE, CLIMB_SIGN = "Mt Hamilton", "2 km"
TOWN_ROUTE, TOWN_AT = "Vilafamés loop", 250
RACE_ROUTE, RACE_AT = "Vilafamés loop", 250
ACTIVITY_ROUTE, ACTIVITY_WORKOUT = "Mt Hamilton", "builtin-sweet-spot-3x10"
# the README's heroes
HERO_ROAD_ROUTE, HERO_ROAD_FROM, HERO_ROAD_AT = "Mt Hotham", 26900, 40    # above the tree line, 2.4 km from the top
HERO_ROAD_RACE = {"name": "Hotham hill climb", "start_in_s": 60, "bots_per_category": 6, "format": "road"}
HERO_ROAD_CAMERA = {"back": 6.0, "height": 1.3, "side": -2.0, "ahead": 30}   # low, on the bunch's left flank
HERO_TRACK_EVENT, HERO_TRACK_SEED, HERO_TRACK_AT = "points", 7, 800
HERO_TRACK_STRENGTH, HERO_TRACK_EFFORT = 90, 0.3   # the bots' FTP (% of the rider's); the sim rider's effort up
HERO_TRACK_CAMERA = {"ahead": -4.5, "lateral": 2.0, "height": 1.3, "look": 8.0}
HERO_QUALITY = 85


def cut_scenery(cache: Path, full: str, cut: str, d0: float) -> bool:
    """The OpenStreetMap scenery (and Overture heights) of route ``full`` for ``cut``, a copy
    of it from ``d0`` metres on: the same buildings, and the road's widths, bridges,
    surfaces and guardrails moved ``d0`` metres back. False when ``full`` has none cached."""
    from simbici import osm, overture
    src = osm.cache_path(cache, full)
    if not src.exists():
        return False
    data = json.loads(src.read_text(encoding="utf-8"))
    for k in ("width", "bridges", "surface", "rails"):
        data[k] = [[max(0.0, round(r[0] - d0, 1)), round(r[1] - d0, 1), *r[2:]] for r in data.get(k, []) if r[1] >= d0]
    osm.cache_path(cache, cut).write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    if overture.cache_path(cache, full).exists():
        shutil.copyfile(overture.cache_path(cache, full), overture.cache_path(cache, cut))
    return True


def make_activity(home: Path, route_id: str, workout_id: str) -> str:
    """Ride the route with the workout on a simulated rider, faster than real time, and save
    it as a ride of 8 December 2026 at 7:30 (the same file every time)."""
    from simbici import config, session as session_mod
    from simbici.ble.devices import DeviceManager
    from simbici.route import Route, RouteStore
    from simbici.workout import Workout, WorkoutStore

    clock = {"t": time.mktime((2026, 12, 8, 7, 30, 0, 0, 0, -1))}

    class FakeTime:      # the session's wall clock, stepped with the ride
        def __getattr__(self, k):
            return getattr(time, k)

        def time(self):
            return clock["t"]

    session_mod.time = FakeTime()
    settings = config.Settings.load()
    route = Route(RouteStore(config.routes_dir()).get(route_id))
    workout = Workout(WorkoutStore(config.workouts_dir()).get(workout_id))
    s = session_mod.RideSession(route, settings, DeviceManager(), config.activities_dir(), mode="sim", workout=workout)
    rnd = random.Random(7)
    st = {"hr": 92.0, "cad": 88.0}

    def readings():
        target, _ = s.workout_target() if s.workout_t < workout.duration else (None, None)
        p = (target or settings.ftp_w * 0.72) * rnd.uniform(0.97, 1.03)
        st["hr"] += ((95 + 80 * p / settings.ftp_w) - st["hr"]) * 0.25 / 25
        st["cad"] += (rnd.uniform(84, 94) - st["cad"]) * 0.2
        return {"power": p, "cadence": st["cad"], "hr": st["hr"] + rnd.uniform(-1, 1)}

    s.devices.readings = readings
    s.state, s.started_at = "riding", clock["t"]
    while s.state == "riding" and s.elapsed < 4 * 3600:
        clock["t"] += 0.25
        s.tick(0.25)
    s.state = "finished"
    s.sensors.finish(s.elapsed)
    aid = s.save()
    print(f"  saved ride: {s.distance / 1000:.1f} km in {s.elapsed / 60:.0f} min, {len(s.intervals())} intervals")
    return aid


async def run(chrome: str, work: Path, out: Path, only: list[str], gl: str, cache: Path) -> None:
    home = work / "home"
    home.mkdir(parents=True)
    cache.mkdir(parents=True, exist_ok=True)
    (home / "cache").symlink_to(cache, target_is_directory=True)   # tiles and OSM kept between runs
    os.environ["SIMBICI_HOME"] = str(home)      # for the simbici code this script runs itself
    sys.path.insert(0, str(ROOT))
    (home / "companion.json").write_text(json.dumps({"enabled": False, "port": free_port()}), encoding="utf-8")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, SIMBICI_HOME=str(home), SIMBICI_COMPANION_BIND="127.0.0.1", SIMBICI_KEEP_AWAKE="off", SIMBICI_SAMPLES="0")
    logf = open(work / "server.log", "w+", encoding="utf-8")

    def start_server():
        return _spawn([sys.executable, "-m", "simbici", "serve", "--sim", "--no-browser", "--port", str(port)],
                      env=env, cwd=ROOT, stdout=logf, stderr=subprocess.STDOUT, text=True)
    srv = start_server()
    b = None
    try:
        wait_http(base + "/")
        api(base, "PUT", "/api/settings", {**RIDER, "look": LOOK})
        names = {}
        for g in sorted((ROOT / "simbici" / "samples").glob("*.gpx")):
            r = upload(base, "routes", g)
            names[r["name"]] = r["id"]
        print(f"  {len(names)} sample routes")
        # the OpenStreetMap scenery of the routes in the shots, downloaded meanwhile and kept
        # between runs, so no shot waits for a busy Overpass server
        for n in (TOWN_ROUTE, RACE_ROUTE, CLIMB_ROUTE, "Mt Buller"):
            rid = next(v for k, v in names.items() if k.startswith(n))
            threading.Thread(target=fetch_scenery, args=(base, cache, rid), daemon=True).start()
        aid = None
        if "activity" in only:       # ridden here, then the server reads it from the data folder
            # in a thread, off this event loop: on it, each minute's checkpoint would be a task
            # that ran after the final save and wrote the first minute over the whole ride
            aid = await asyncio.to_thread(make_activity, home, next(v for k, v in names.items() if k.startswith(ACTIVITY_ROUTE)),
                                          ACTIVITY_WORKOUT)
        b = Browser(chrome, work, "1600,900", gl=gl)
        await b.start()
        await b.cmd("Page.addScriptToEvaluateOnNewDocument",
                    source="localStorage.setItem('simbici.quality', 'high'); localStorage.setItem('simbici.maxfps', '30');"
                           "localStorage.setItem('simbici.ghost', 'none'); localStorage.setItem('simbici.tour', '1');")
        await b.cmd("Page.navigate", url=base + "/")
        await b.until("window.simbici && window.simbici.app.routes.length", 90, "app boot")
        s = Shooter(b, base, out, work)
        s.activity_id = aid
        for name in SHOTS:
            if name in only:
                print(name)
                await getattr(s, name.replace("-", "_"))()
        if b.errors:
            print("JS errors (shots taken anyway):\n  " + "\n  ".join(b.errors))
    finally:
        if b:
            await b.close()
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
        logf.seek(0)
        log = logf.read()
        if "Traceback" in log:
            print(log[-4000:])
        logf.close()


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)
    atexit.register(_reap)
    for sig in (signal.SIGTERM, signal.SIGINT) + ((signal.SIGHUP,) if hasattr(signal, "SIGHUP") else ()):
        signal.signal(sig, _on_signal)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--chrome")
    ap.add_argument("--out", default=str(ROOT / "docs" / "readme"), help="folder for the JPEGs")
    ap.add_argument("--only", default=",".join(SHOTS), help="comma-separated: " + ", ".join(SHOTS))
    ap.add_argument("--cache", default=str(Path(tempfile.gettempdir()) / "simbici-readme-shots-cache"),
                    help="map tiles and OpenStreetMap downloads kept between runs (not your ~/.simbici)")
    ap.add_argument("--gl", default="gpu", choices=["gpu", "swiftshader"], help="WebGL on the graphics card or in software")
    ap.add_argument("--lang", default="en", help="the app's language (the guides' Spanish pictures: es, named *-es.jpg)")
    a = ap.parse_args()
    global SUFFIX
    if a.lang != "en":
        RIDER["language"], SUFFIX = a.lang, "-" + a.lang
    chrome = find_chrome(a.chrome)
    if not chrome:
        print("Chrome/Chromium/Edge not found; pass --chrome PATH")
        return 2
    only = [x.strip() for x in a.only.split(",") if x.strip()]
    bad = [x for x in only if x not in SHOTS]
    if bad:
        print(f"unknown shots: {bad}; choose from {', '.join(SHOTS)}")
        return 2
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="simbici-shots-") as td:
        asyncio.run(run(chrome, Path(td), out, only, a.gl, Path(a.cache)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
