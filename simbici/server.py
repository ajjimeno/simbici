"""Local web server: serves the 3D UI, a JSON API, a tile proxy and a live WebSocket."""
from __future__ import annotations

import asyncio
import base64
import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import re
import secrets
import socket
import time
import webbrowser
from pathlib import Path
from typing import Optional

import aiohttp
from aiohttp import WSMsgType, web

from . import account as accounts, ride_uploads, progress_sync
from .accounts import activities
from . import backup_api
from . import builder
from . import estimate
from . import intervals_plan
from .physics import BikeModel
from . import companion as companions
from . import config, names, places, profile_sync
from .i18n import api_error, error_response
from .ble.devices import EFFORT_MAX, EFFORT_MIN, ROLES, DeviceManager
from . import ghost as ghosts
from . import group as groups
from . import keep_awake
from . import netguard
from . import farbuildings, mapillary, osm, road_ends, skyline, summits, surface, wallphotos, weather
from . import riders, sample_routes
from . import training_api
from . import motivation_api
from . import pacer as pacers
from .race.client import RaceController, RaceError, make_client, needed_route_hashes, result_block
from .race.events import EVENT_ID, STATUSES
from .race.hub import RaceHub
from .race.profiles import PROFILE_ID, RiderProfile, load_store, profile_from_settings
from .controls import GEAR_ACTIONS, PAGE_BUTTONS, UI_ACTIONS, ButtonMapper
from .route import (ground_along, through_tunnels, ROUTE_HASH, Route, RouteError, RouteStore, build_route, out_and_back, part_of, ride_plan, route_fingerprint, shareable,
                    remove_copies, same_road, save_copy)
from . import upload as uploads
from .segments import find_climbs, find_sprints
from .session import RideSession, update_race_summary
from .track import api as track_api
from .tiles import BING_SOURCE, CesiumBing, DemSampler, TileCache
from .workout import Workout, WorkoutError, WorkoutStore, import_zwift_folder
from . import workout_editor, workout_formats
from . import commands, zones

log = logging.getLogger("simbici.server")
CORE = web.AppKey("core", object)
TICKER = web.AppKey("ticker", asyncio.Task)
PROBE = web.AppKey("probe", asyncio.Task)
WEB = Path(__file__).parent / "web"
MAX_UPLOAD = 25 * 1024 * 1024
# websocket commands that start or end a ride: run one at a time (App.lifecycle)
LIFECYCLE_OPS = frozenset({"start_route", "start_track", "end", "resume"})
RIDER_HEADER = "X-Simbici-Rider"      # which local rider a page was opened as
WS_OTHER_RIDER = 4009                 # ... and its websocket's end when that is no longer who rides
UPLOADS_WAIT_S = 45.0                 # how long a change of rider waits for a ride's upload
STOP_WAIT_S = 2.0                     # how long stopping waits for requests being answered
SEND_TIMEOUT_S = 3.0      # a page that takes longer to take an update is disconnected


def save_failed(s) -> dict:
    """The answer when a ride couldn't be written: it is kept, paused, and ending it retries."""
    return {"type": "error", "message": f"Couldn't save the ride ({s.save_error}). "
                                        "It is paused: end it again to retry."}


class App:
    def __init__(self, sim: bool = False):
        self.settings = config.Settings.load()
        self.ride_uploads = ride_uploads.RideUploads(self.settings)
        self.routes = RouteStore(config.routes_dir())
        self.seeding: asyncio.Task | None = None     # the starter sample routes, on a fresh install
        self._samples_lock = asyncio.Lock()
        self.workouts = WorkoutStore(config.workouts_dir())
        self.training = None    # training_api.TrainingApi, set by make_app
        self.motivation = None  # motivation_api.MotivationApi (goals & achievements), set by make_app
        self.bing = CesiumBing(lambda: self.settings.cesium_ion_token)
        self.tiles = TileCache(config.cache_dir(), self.settings.tile_sources,
                               extra={"bing": {**BING_SOURCE, "url_fn": self.bing.url}})
        self.devices = DeviceManager()
        self.devices.on_change = self._devices_changed
        self.devices.on_button = self.on_button
        self._configure_devices()
        self.buttons = ButtonMapper(self.settings.controller_buttons)
        self.session: Optional[RideSession] = None
        self.sockets: set[web.WebSocketResponse] = set()
        self.nav_pages: dict[web.WebSocketResponse, dict] = {}   # what each page shows, the one used last at the end
        # one ride start / end / race join or leave at a time (two tabs could otherwise race
        # each other and leave a ride running with nothing pointing at it)
        self.lifecycle = asyncio.Lock()
        self.sim = sim
        self._dev_dirty = True
        # group rides: this rider's id on the network, the riders we host, the host we joined
        self.rider_id = secrets.token_hex(6)
        self.hub = groups.GroupHub(self.rider_id)
        self.cheer: Optional[dict] = None     # the last thumbs-up we gave: {"to": id, "n": count}
        self.link: Optional[groups.GroupLink] = None
        self.lan = False                  # started with `serve --lan`: others can join us
        self.addresses: list[str] = []
        self.port = 8765
        self._ticks = 0
        self._scenery_locks: dict[str, asyncio.Lock] = {}
        self._grounds: dict[tuple, Optional[list]] = {}     # (route id, its points' ends): ground_along
        self._places_lock = asyncio.Lock()
        # races (docs/racing.md): the race server we talk to (an in-process hub when
        # race_server_url is empty) and the event we are riding or watching
        self.race_hub: Optional[RaceHub] = None
        self.race_ctl: Optional[RaceController] = None
        self._race_key: Optional[tuple] = None
        self._profile_store: Optional[tuple] = None      # (spec, store)
        self.race_error = ""
        self._race_rides: dict[str, tuple] = {}           # event id -> (activity id, race block, rider id)
        self._race_waits: set[asyncio.Task] = set()       # fetching results of races we left
        self.awake = keep_awake.KeepAwake()               # the computer doesn't sleep mid-ride
        # local riders (riders.py): whether somebody said who is riding, and who comes next
        self.rider_picked = False
        self.can_switch = False           # started by riders.run, which starts it again
        self.switch_to: Optional[str] = None
        self._switching: Optional[asyncio.Task] = None
        self._auto_uploads: set[asyncio.Task] = set()

    # ------------------------------------------------------------ helpers --
    def _configure_devices(self) -> None:
        s = self.settings
        self.devices.configure(s.power_source, s.rider_weight_kg, s.bike_weight_kg)

    def _devices_changed(self) -> None:
        self._dev_dirty = True

    # ---------------------------------------------------------- controller --
    def on_button(self, button: str) -> None:
        asyncio.get_running_loop().create_task(self.press(button))

    def waits_for_the_gun(self) -> bool:
        """In a race, before our own start: nothing starts the ride early."""
        s = self.session
        if s is None or not s.race_event_id or s.state != "ready":
            return False
        start = self.race_ctl.my_start_local() if self.race_ctl else None
        return start is None or time.time() < start

    def _riding_page(self) -> tuple[Optional[web.WebSocketResponse], bool]:
        """The page showing the ride (the one used last, if several; a visible one first), and
        whether it is out of sight."""
        riding = [(ws, p) for ws, p in reversed(list(self.nav_pages.items())) if p["riding"]]
        ws = next((w for w, p in riding if p["page"]), None)
        return ws, ws is None and bool(riding)

    def nav_page(self) -> Optional[web.WebSocketResponse]:
        """The page the handlebar buttons work now, or None when they are the ride's. In a ride
        that is the ride's page while it has a dialog or its controls open (a second screen
        left on the menu gets nothing); with no ride, or no page showing it (reloaded
        mid-ride), the page used last."""
        s = self.session
        if s is not None and s.state != "finished":
            ws, hidden = self._riding_page()
            if ws is not None or hidden:
                return ws if ws is not None and self.nav_pages[ws]["open"] else None
        return next((ws for ws, p in reversed(list(self.nav_pages.items())) if p["page"] and p["open"]), None)

    async def press(self, button: str) -> dict:
        """A handlebar button was pressed: run its action and tell the UI."""
        self.buttons.overrides = self.settings.controller_buttons
        action = self.buttons.action_for(button)
        page = self.nav_page()
        s = self.session
        shifts = action in GEAR_ACTIONS and button not in PAGE_BUTTONS and s is not None and s.state != "finished"
        if page is not None and not shifts:
            out = {"type": "nav", "button": button, "action": action}
            log.info("button %s -> the page", button)
            await self._send(page, json.dumps(out))
            return out
        msg = ""
        route_before = self.session.route if self.session is not None else None
        if action and action not in UI_ACTIONS and not (action == "pause" and self.waits_for_the_gun()):
            try:
                msg = await self.buttons.apply(self.session, action)
            except Exception:
                log.exception("controller action %s failed", action)
        log.info("button %s -> %s %s", button, action, msg)
        out = {"type": "control", "button": button, "action": action, "message": msg}
        if action == "menu" and (here := self._riding_page()[0]) is not None:
            await self._send(here, json.dumps(out))       # one screen opens its controls, not all
            return out
        s = self.session
        if s is not None and s.route is not route_before:     # turned around: the new road
            out["turned"] = {"turnaround_m": s.route.data["turnaround_m"], "climbs": s.climbs, "sprints": s.sprints}
        await self.broadcast(out)
        return out

    async def broadcast(self, msg: dict) -> None:
        """To every open page at once: one that stops reading (a tablet gone to sleep, a bad
        network) is dropped after SEND_TIMEOUT_S instead of holding up the others; its page
        reconnects when it wakes."""
        data = json.dumps(msg)
        socks = list(self.sockets)
        if len(socks) == 1:
            await self._send(socks[0], data)
        elif socks:
            await asyncio.gather(*(self._send(ws, data) for ws in socks))

    async def _send(self, ws, data: str) -> None:
        try:
            await asyncio.wait_for(ws.send_str(data), SEND_TIMEOUT_S)
        except Exception as e:
            self.sockets.discard(ws)
            if isinstance(e, asyncio.TimeoutError):
                log.info("a page stopped reading its updates: disconnected")
                asyncio.get_running_loop().create_task(self._drop(ws))

    @staticmethod
    async def _drop(ws) -> None:
        try:
            await asyncio.wait_for(ws.close(), SEND_TIMEOUT_S)
        except Exception:
            pass

    # --------------------------------------------------------- group ride --
    def me(self) -> dict:
        """This rider, as the other riders in a group ride see it."""
        s = self.session
        name = self.settings.rider_name.strip() or "Rider"
        if s is None:
            return {"id": self.rider_id, "name": name, "state": "menu", "look": self.settings.look or None,
                    "cheer": self.cheer}
        snap = s.snapshot()
        return {"id": self.rider_id, "name": name, "route_id": s.route.id, "route_name": s.route.name,
                "route_hash": self._session_route_hash(s),
                "out_and_back": bool(s.route.data.get("out_and_back")), "state": snap["state"],
                "distance": snap["distance"], "speed_kmh": snap["speed_kmh"], "power": snap["power"],
                "wkg": snap["wkg"], "elapsed": snap["elapsed"], "look": self.settings.look or None,
                "cheer": self.cheer}

    def _session_route_hash(self, s: RideSession) -> Optional[str]:
        """The fingerprint of the stored route a ride is on (worked out once per ride)."""
        h = getattr(s, "route_hash", False)
        if h is False:
            try:
                h = route_fingerprint(self.routes.get(s.route.id))
            except (KeyError, OSError, ValueError, TypeError, IndexError):
                h = None
            s.route_hash = h
        return h

    def group_riders(self) -> list[dict]:
        """Everyone in the group ride (us included), from the host we joined or the one we are."""
        if self.link is not None:
            others = [r for r in self.link.current() if r["id"] != self.rider_id]
            return [groups.clean(self.me())] + others
        return [r if r["id"] == self.rider_id else groups.extrapolate(r) for r in self.hub.riders()] if self.lan else []

    def group_info(self) -> dict:
        link = self.link
        return {
            "rider_id": self.rider_id, "name": self.settings.rider_name,
            "hosting": self.lan and link is None,
            "addresses": [f"{a}:{self.port}" for a in self.addresses] if self.lan else [],
            "code": self.settings.group_code if self.lan else "",   # only trusted pages get here
            "joined": {"host": link.base, "status": link.status, "error": link.error,
                       "online_code": link.code if link.online else ""} if link else None,
            "relay": self.settings.relay_url,
            "join_host": self.settings.join_host, "riders": self.group_riders(),
        }

    def riding_with(self, snap: dict) -> list[dict]:
        """The other riders on this ride's road, for the 3D view and the HUD."""
        oab = bool(self.session.route.data.get("out_and_back")) if self.session else False
        mine = {"route_id": snap["route_id"],
                "route_hash": self._session_route_hash(self.session) if self.session else None}
        return [{**r, "gap_m": round(r["distance"] - snap["distance"], 1)} for r in self.group_riders()
                if r["id"] != self.rider_id and groups.same_route(r, mine)
                and r["out_and_back"] == oab and r["state"] in ("ready", "riding", "paused")]

    def ride_active(self) -> bool:
        """A ride is on: riding, paused, about to start, or in a race (its waiting room, or
        watching one)."""
        s = self.session
        if s is not None and s.state != "finished":
            return True
        ctl = self.race_ctl
        return ctl is not None and bool(ctl.joined)

    def update_keep_awake(self) -> None:
        """Ask the OS to stay awake while a ride is on (and the setting allows), else let it sleep."""
        self.awake.set(bool(self.settings.keep_awake) and self.ride_active())

    async def ticker(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            self._ticks += 1
            try:
                self.update_keep_awake()
                if self._dev_dirty:
                    self._dev_dirty = False
                    # a name a device gave once connected is kept for the next start
                    learnt = {d.address: d.name for d in self.devices.devices.values() if getattr(d, "kind", "") != "sim"}
                    if self.remember_names(learnt):
                        self.settings.save()
                    await self.broadcast({"type": "devices", "devices": self.devices.info(), "ant": self.devices.ant_status(), "names": self.settings.device_names})
                if self.lan:
                    self.hub.update(self.me())
                ctl = self.race_ctl
                if self.session is not None:
                    snap = self.session.snapshot()
                    if self.session.race_event_id:
                        self.race_tick(snap)
                    else:
                        snap["group"] = self.riding_with(snap)
                        # riding with others: no auto-pause (they would ride away from you)
                        self.session.group_ride = bool(snap["group"]) or self.link is not None
                        gaps = [r["gap_m"] for r in snap["group"] if r["state"] == "riding"]
                        if self.session.pacers is not None:      # pacers with drafting on shelter you too
                            gaps += self.session.pacers.draft_gaps(self.session.distance)
                        self.session.draft_target = groups.draft_saving(gaps)
                    await self.broadcast({"type": "state", **snap})
                else:
                    await self.broadcast({"type": "live", **self.devices.readings()})
                    if ctl is not None and ctl.joined and ctl.joined["role"] == "spectator" and self._ticks % 2 == 0:
                        view = ctl.view()
                        if view:
                            await self.broadcast({"type": "race", **view})
                if self._ticks % 4 == 0 and (self.lan or self.link is not None):
                    await self.broadcast({"type": "group", **self.group_info()})
            except Exception:
                log.exception("broadcast failed")

    def device_name(self, address: str) -> str:
        names = self.settings.device_names
        return str(names.get(address) or "") if isinstance(names, dict) else ""

    def remember_names(self, names: dict) -> bool:
        """Keep these devices' names (address -> name; an address is not a name), and only those
        of the devices in the settings. True when that changed something."""
        keep = {getattr(self.settings, r + "_address", "") for r in ROLES} - {""}
        old = self.settings.device_names if isinstance(self.settings.device_names, dict) else {}
        new = {a: str(n)[:64] for a, n in old.items() if a in keep and isinstance(n, str) and n}
        for a, n in names.items():
            n = str(n or "").strip()[:64]
            if a in keep and n and n != a:
                new[a] = n
        if new == old:
            return False
        self.settings.device_names = new
        return True

    async def autoconnect(self) -> None:
        s = self.settings
        if self.sim:
            await self.devices.connect("trainer", "sim", ftp=s.ftp_w)
            await self.devices.connect("hr", "sim", ftp=s.ftp_w)
            return
        for role in ROLES:
            addr = getattr(s, role + "_address", "")
            if addr:
                try:
                    await self.devices.connect(role, addr, self.device_name(addr), ftp=s.ftp_w)
                except ValueError as e:     # a hand-edited settings.json
                    log.warning("%s %s: %s", role, addr, e)

    async def add_samples(self, only: tuple[str, ...] | None = None) -> list[dict]:
        """Import the sample routes (sample_routes.py) not already here, by name. The files have
        no heights: one whose terrain elevation can't be had (offline) isn't saved, flat, but
        left for next time. One at a time (the starter set and the Routes tab's button)."""
        async with self._samples_lock:
            have = {r["name"] for r in self.routes.list()}
            added = []
            for p in sample_routes.wanted(have, only):
                try:
                    r = await asyncio.to_thread(self._sample_route, p)
                except (OSError, RouteError) as e:
                    log.warning("sample route %s: %s", p.name, e)
                    continue
                if r is None:
                    log.warning("sample route %s: no terrain elevation (offline?); not added", p.name)
                    continue
                added.append({k: r[k] for k in ("id", "name", "distance_m", "ascent_m")})
            return added

    def _sample_route(self, p) -> Optional[dict]:
        route = build_route(p.read_bytes(), "", self.settings.elevation_source, DemSampler(self.tiles),
                            p.stem.replace("-", " "))
        if not route.get("ele_dem"):
            return None
        places.tag(route)
        self.routes.save(route)
        return route

    async def seed_samples(self) -> None:
        """A fresh install's starter routes; the marker says done once they're all in."""
        await self.add_samples(sample_routes.STARTER)
        have = {r["name"] for r in self.routes.list()}
        if not sample_routes.wanted(have, sample_routes.STARTER):
            sample_routes.done(config.home())

    async def api_add_samples(self, request):
        """Routes tab → Add the sample routes: every one not already in the list."""
        added = await self.add_samples()
        missing = len(sample_routes.wanted({r["name"] for r in self.routes.list()}))   # offline: not added
        return web.json_response({"added": added, "missing": missing, "total": len(sample_routes.files())})

    def import_route(self, data: bytes, name: str = "", fallback_name: str = "") -> dict:
        sampler = DemSampler(self.tiles)
        route = build_route(data, name, self.settings.elevation_source, sampler, fallback_name)
        places.tag(route)         # country and region, for the grouped route list
        self.routes.save(route)
        return route

    # ------------------------------------------------------------- routes --
    async def index(self, request):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        page = page.replace("<head>", f'<head>\n<meta name="simbici-rider" content="{current_rider()}">', 1)
        return web.Response(text=page, content_type="text/html", headers={
            "Content-Security-Policy": page_csp(page, request.host, bool(self.settings.google_maps_key)),
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin"})

    async def favicon(self, request):
        return web.FileResponse(WEB / "favicon.svg")

    # -------------------------------------------------------- local riders --
    async def list_riders(self, request):
        """Who can ride on this computer, who does now, and whether to ask."""
        found = await asyncio.to_thread(riders.listing)
        current = current_rider()
        return web.json_response({"riders": found, "current": current, "can_switch": self.can_switch,
                                  "switching": self.switch_to is not None,
                                  "ask": self.can_switch and not self.rider_picked and len(found) > 1})

    async def pick_rider(self, request):
        """{"id"} of a rider (or "guest"), or {"name"} of a new one: ride as them. Another rider
        than the current one restarts the server; the page waits for it and loads again."""
        d = await request.json()
        d = d if isinstance(d, dict) else {}
        current = current_rider()
        rid = str(d.get("id") or "")
        if rid and rid == current:
            self.rider_picked = True
            return web.json_response({"id": rid, "switching": False})
        if not self.can_switch:
            return api_error("rider_switch_unavailable", "this simbici can't change rider: restart it with simbici serve", 409)
        async with self.lifecycle:           # not while a ride starts or ends
            if self.switch_to is not None:
                return web.json_response({"id": self.switch_to, "switching": True})
            if busy := await self._busy():
                return busy
            if rid:
                if rid != "guest" and rid not in ("default", *await asyncio.to_thread(riders.names)):
                    return api_error("rider_unknown", "that rider is not on this computer", 404)
            else:
                try:
                    rid = await asyncio.to_thread(riders.create, d.get("name"))
                except ValueError as e:
                    return api_error(str(e), "choose another name", 400)
                if busy := await self._busy():
                    return busy
            self.switch_to = rid
        log.info("changing rider: %s -> %s", current, rid)
        self._switching = asyncio.create_task(self._stop_when_uploaded())
        return web.json_response({"id": rid, "switching": True})

    async def _busy(self):
        """Why the rider can't change now (an answer to send), or None. A ride that has just
        reached its finish is saved first."""
        s = self.session
        if s is not None and s.state == "finished":
            await s.stop()                   # (waits for the save; again if it failed)
        if s is not None and s.state != "finished":
            return api_error("rider_switch_riding", "finish your ride before changing rider", 409)
        if getattr(self, "backup", None) is not None and self.backup.restoring:
            return api_error("rider_switch_restoring", "a restore is running: try again in a moment", 409)
        return None

    async def _stop_when_uploaded(self) -> None:
        await asyncio.sleep(0.3)             # the answer goes out first
        if self._auto_uploads:               # the last ride is on its way to Strava...
            await asyncio.wait(list(self._auto_uploads), timeout=UPLOADS_WAIT_S)
        asyncio.get_running_loop().call_soon(self._stop_server)

    def _upload_later(self, aid: str) -> None:
        task = asyncio.get_running_loop().create_task(self.auto_upload(aid))
        self._auto_uploads.add(task)
        task.add_done_callback(self._auto_uploads.discard)

    @staticmethod
    def _stop_server() -> None:
        raise web.GracefulExit()

    # ------------------------------------------------- optional rider model --
    async def list_models(self, request):
        """Which rider model the user put in ~/.simbici/models (the app loads it if there is one)."""
        rider = next((n for n in ("rider.glb", "rider.gltf") if model_file(n)), None)
        return web.json_response({"rider": rider})

    async def model(self, request):
        p = model_file(request.match_info["name"])
        if p is None:
            raise web.HTTPNotFound()
        return web.FileResponse(p, headers={"Cache-Control": "no-cache"})

    async def list_routes(self, request):
        adding = False
        if self.seeding is not None and not self.seeding.done():
            # a fresh install's starter routes are being added: a little while for them to come
            # in, then what is there (the app asks again while the header says so)
            await asyncio.wait([self.seeding], timeout=15)
            adding = not self.seeding.done()
        routes = self.routes.list()
        if not all(r["located"] for r in routes):
            # routes from before areas existed, imported offline, or copied from a group ride
            async with self._places_lock:
                if await asyncio.to_thread(places.tag_all, self.routes):
                    routes = self.routes.list()
        return web.json_response(routes, headers={"X-Simbici-Samples": "adding"} if adding else None)

    async def get_route(self, request):
        try:
            data = self.routes.get(request.match_info["id"])
        except KeyError:
            raise web.HTTPNotFound()
        climbs = find_climbs(data["points"])
        return web.json_response({**shareable(data), "climbs": climbs, "sprints": find_sprints(data["points"], climbs),
                                  "has_ghost": bool(data.get("ghosts"))})

    async def route_summits(self, request):
        """The names of the route's climbs from the passes and peaks at their tops (summits.py):
        {"names": {climb id: name}}, {"off": true} with OpenStreetMap's scenery turned off,
        {"retry": true} when it can't be read now."""
        rid = request.match_info["id"]
        try:
            route = self.routes.get(rid)
        except KeyError:
            raise web.HTTPNotFound()
        if not self.settings.scenery_from_osm:
            return web.json_response({"off": True})
        lock = self._scenery_locks.setdefault("summits:" + rid, asyncio.Lock())
        async with lock:
            climbs = await asyncio.to_thread(find_climbs, route["points"])
            data = await asyncio.to_thread(summits.fetch, route, climbs, config.cache_dir())
        return web.json_response(data if data else {"retry": True})

    async def route_skyline(self, request):
        """The tall buildings within 25 km of a route (skyline.py): {"towers": [...]}, or
        {"off": true} with OpenStreetMap's scenery turned off, {"retry": true} when it can't be
        read now."""
        rid = request.match_info["id"]
        try:
            route = self.routes.get(rid)
        except KeyError:
            raise web.HTTPNotFound()
        if not self.settings.scenery_from_osm:
            return web.json_response({"off": True})
        lock = self._scenery_locks.setdefault("skyline:" + rid, asyncio.Lock())
        async with lock:
            data = await asyncio.to_thread(skyline.fetch, route, config.cache_dir(), DemSampler(self.tiles))
        return web.json_response(data if data else {"retry": True})

    async def route_estimate(self, request):
        """How long the route (or the part ``part_from``-``part_to``) takes at ``pct`` of FTP
        (estimate.py): riding time, each climb's time, energy and carbohydrate."""
        rid = request.match_info["id"]
        try:
            data = self.routes.get(rid)
        except KeyError:
            raise web.HTTPNotFound()
        try:
            pct = float(request.query.get("pct", 0.65))
        except ValueError:
            pct = 0.65
        pct = max(0.3, min(1.2, pct if math.isfinite(pct) else 0.65))
        whole = find_climbs(data["points"])
        data = self._part(data, request.query.get("part_from"), request.query.get("part_to"))
        climbs = data.get("part_climbs", whole)
        s = self.settings
        bike = BikeModel(mass_kg=s.system_mass, cda=s.cda_m2, crr=s.crr, efficiency=s.drivetrain_efficiency)
        # power lost up high: "low" (you live low, there for days), "acclimatised" (weeks there), or not counted
        alt = request.query.get("altitude")
        alt = alt if alt in estimate.ALTITUDE else None
        out = await asyncio.to_thread(estimate.estimate, data["points"], bike, s.ftp_w, pct, climbs, alt)
        # a target riding time (hours): the climbing power it takes, and that as a share of FTP
        try:
            hours = float(request.query.get("target_h", "nan"))
        except ValueError:
            hours = float("nan")
        if math.isfinite(hours) and 0.2 <= hours <= 48:
            need = await asyncio.to_thread(estimate.power_for, data["points"], bike, hours, None, alt)
            out["target"] = {"hours": hours, "power_w": need["power_w"], "pct": round(need["power_w"] / max(1, s.ftp_w), 2)} \
                if need else {"hours": hours, "power_w": None}
        return web.json_response(out)

    async def route_weather(self, request):
        """The weather at a route's start now (weather.py): {"cloud", "visibility", "rain", "code"},
        {"off": true} with it turned off, or {"none": true} when it can't be read."""
        rid = request.match_info["id"]
        try:
            route = self.routes.get(rid)
        except KeyError:
            raise web.HTTPNotFound()
        if not self.settings.weather_from_place:
            return web.json_response({"off": True})
        pts = route.get("points") or []
        if not pts:
            return web.json_response({"none": True})
        hi = max(pts, key=lambda p: p[2] if len(p) > 2 and isinstance(p[2], (int, float)) else float("-inf"))
        start_ele = pts[0][2] if len(pts[0]) > 2 else None
        top = (hi[0], hi[1], hi[2]) if len(hi) > 2 and isinstance(hi[2], (int, float)) and start_ele is not None \
            and hi[2] - start_ele > 150 else None      # a climb: the snow at its top too
        data = await asyncio.to_thread(weather.fetch, pts[0][0], pts[0][1], start_ele, top)
        s = self.session
        if data and s is not None and s.route.id == rid:     # the ride feels it (live_wind)
            s.set_wind(data.get("wind", 0.0), data.get("wind_from", 0.0))
        return web.json_response(data if data else {"none": True})

    async def _ground(self, route: dict) -> Optional[list]:
        """ground_along for a route, worked out once (the elevation tiles are read from disk)."""
        pts = route.get("points") or []
        if not pts:
            return None
        key = (route.get("id"), len(pts), tuple(pts[0][:2]), tuple(pts[-1][:2]))
        if key not in self._grounds:
            if len(self._grounds) > 50:
                self._grounds.clear()
            self._grounds[key] = await asyncio.to_thread(ground_along, route, DemSampler(self.tiles))
        return self._grounds[key]

    async def route_scenery(self, request):
        """Buildings, guardrails, bridges and road widths along a route (OpenStreetMap), with
        building heights from Overture Maps where OpenStreetMap has none (a setting)."""
        rid = request.match_info["id"]
        try:
            route = self.routes.get(rid)
        except KeyError:
            raise web.HTTPNotFound()
        if not self.settings.scenery_from_osm:      # only the road past the route's ends
            out = await asyncio.to_thread(road_ends.with_ends, route, None, DemSampler(self.tiles))
            ground = await self._ground(route)
            if ground:
                out["ground"] = ground
            return web.json_response(out)
        lock = self._scenery_locks.setdefault(rid, asyncio.Lock())
        async with lock:      # one download per route, however many pages ask
            data = await asyncio.to_thread(osm.fetch, route, config.cache_dir(), DemSampler(self.tiles))
            if data and self.settings.building_heights_overture:
                data = await asyncio.to_thread(osm.with_heights, route, data, config.cache_dir(), DemSampler(self.tiles))
            if data and self.settings.furniture_from_mapillary and self.settings.mapillary_token:
                data = await asyncio.to_thread(mapillary.with_furniture, route, data,
                                               self.settings.mapillary_token, config.cache_dir())
            if data and self.settings.walls_from_mapillary and self.settings.mapillary_token:
                # the cached colours; the first time they come in the background ("walls_pending")
                data = await asyncio.to_thread(wallphotos.with_walls, route, data,
                                               self.settings.mapillary_token, config.cache_dir())
        # through the tunnels, not over the hills above them (heights from the elevation model)
        # Not a copy of another simbici's route (it must stay the road the host rides, by its
        # fingerprint), nor the route being ridden now (it changes for the next ride).
        riding = self.session is not None and str(getattr(self.session.route, "id", "")).split(":")[0] == rid
        changed = bool(data and data.get("tunnels")) and not route.get("copy_of") and not riding \
            and through_tunnels(route, data["tunnels"])
        if changed:
            self.routes.save(route, keep_time=True)
        # the road drawn on past the route's ends (from a side road it takes out of the list)
        out = await asyncio.to_thread(road_ends.with_ends, route, data, DemSampler(self.tiles))
        ground = await self._ground(route)
        if ground:
            out["ground"] = ground          # the 3D road sits on it (world.js RouteGeo.toGround)
        if changed:
            out["route_changed"] = True     # the page loads the route again (its profile and road)
        if not data and (wait := osm.retry_in(rid)) is not None:
            out["retry_s"] = round(wait)      # OpenStreetMap couldn't be read: the view asks again then
        return web.json_response(out)

    async def delete_route(self, request):
        try:
            self.routes.delete(request.match_info["id"])
        except KeyError:
            raise web.HTTPNotFound()
        return web.json_response({"ok": True})

    async def remove_route_copies(self, request):
        """Delete the race and group copies of other simbicis' routes ("Remove copies"),
        never the rider's own routes, nor a copy a race still to ride needs or the one being
        ridden (route.remove_copies)."""
        keep_ids = {str(self.session.route.id).split(":")[0]} if self.session is not None else set()
        if self.race_ctl is not None and self.race_ctl.joined:
            keep_ids.add(str(self.race_ctl.joined.get("route_id") or ""))
        keep = set()     # the races of every rider sharing this route library
        for home in config.route_homes():
            try:
                keep |= needed_route_hashes(home / "race_tokens.json", strict=True)
            except (OSError, ValueError) as e:     # its races unknown: their copies could go
                log.warning("remove copies: can't read %s: %s", home / "race_tokens.json", e)
                return web.json_response({"error": "A rider's race list can't be read: nothing removed",
                                          "code": "race_tokens_unreadable"}, status=409)
        gone = await asyncio.to_thread(remove_copies, self.routes, keep, keep_ids)
        log.info("removed %d route copies", len(gone))
        return web.json_response({"removed": gone})

    async def upload_route(self, request):
        reader = await request.multipart()
        data, name, fallback = None, "", ""
        async for part in reader:
            if part.name == "file":
                data = await part.read(decode=False)
                if part.filename:
                    fallback = re.sub(r"\.(gpx|tcx|fit)$", "", part.filename, flags=re.I).replace("_", " ")
            elif part.name == "name":
                name = (await part.text()).strip()
        if not data:
            return api_error("no_file", "no file uploaded", 400)
        try:
            route = await asyncio.to_thread(self.import_route, data, name, fallback)
        except RouteError as e:
            return error_response(e, 400)
        return web.json_response({k: route[k] for k in ("id", "name", "distance_m", "ascent_m")})

    async def list_workouts(self, request):
        return web.json_response(self.workouts.list())

    async def upload_workout(self, request):
        if request.content_type == "application/json":   # made in the workout editor
            return await workout_editor.save(self.workouts, request)
        reader = await request.multipart()
        added, errors = [], []
        async for part in reader:
            if part.name != "file":
                continue
            data = bytearray()
            while len(data) <= workout_formats.FILE_MAX:
                chunk = await part.read_chunk(65536)
                if not chunk:
                    break
                data += chunk
            try:
                zwo = workout_formats.to_zwo_bytes(part.filename or "", bytes(data), self.settings.ftp_w)
                w = self.workouts.add(zwo, source=f"upload:{part.filename or ''}")
                added.append({"id": w["id"], "name": w["name"]})
            except WorkoutError as e:
                errors.append(f"{part.filename}: {e}")
        status = 200 if added else 400
        return web.json_response({"added": added, "errors": errors, "error": "; ".join(errors)}, status=status)

    async def import_zwift_workouts(self, request):
        res = await asyncio.to_thread(import_zwift_folder, self.workouts)
        return web.json_response({"results": res, "imported": sum(1 for _, r in res if r.startswith("imported"))})

    async def intervals_planned(self, request):
        """The next two weeks' ride workouts on the rider's intervals.icu calendar."""
        try:
            got = await intervals_plan.list_planned(self.settings.intervals_api_key, datetime.date.today(), self.workouts.sources())
        except intervals_plan.PlannedError as e:
            return error_response(e, 400)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return error_response(intervals_plan.PlannedError("intervals.icu can't be reached", "intervals_unreachable"), 502)
        return web.json_response({"workouts": got})

    async def intervals_import(self, request):
        """One planned workout into the library (again: it replaces the earlier copy)."""
        try:
            eid = int(request.match_info["event"])
        except ValueError:
            raise web.HTTPNotFound()
        try:
            data = await intervals_plan.download_zwo(self.settings.intervals_api_key, eid)
            zwo = workout_formats.to_zwo_bytes("intervals.zwo", data, self.settings.ftp_w)
            was = intervals_plan.existing(self.workouts.list(), eid)
            w = self.workouts.save(zwo, wid=was, source=f"{intervals_plan.SOURCE}{eid}")
        except intervals_plan.PlannedError as e:
            return error_response(e, 400)
        except WorkoutError as e:
            return error_response(intervals_plan.PlannedError(f"intervals.icu sent a workout simbici can't read: {e}",
                                                              "intervals_workout_unreadable"), 400)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return error_response(intervals_plan.PlannedError("intervals.icu can't be reached", "intervals_unreachable"), 502)
        return web.json_response({"id": w["id"], "name": w["name"], "replaced": bool(was)})

    async def delete_workout(self, request):
        try:
            self.workouts.delete(request.match_info["id"])
        except KeyError:
            raise web.HTTPNotFound()
        return web.json_response({"ok": True})

    def get_workout(self, wid: str) -> dict:
        """A library workout, or a training plan's session (``plan-...``, training_api.py)."""
        w = self.training.plan_workout(wid) if wid.startswith("plan-") and self.training else None
        return w if w is not None else self.workouts.get(wid)

    # never through the API: the --lan sign-in secret, and what loads code or opens files
    # (profile_store is a python import or a file path): edit settings.json for those
    SETTINGS_FILE_ONLY = ("tile_sources", "profile_store", "network_pin", "network_secret",
                          "device_names")     # kept by the device commands (remember_names)

    def settings_view(self) -> dict:
        d = self.settings.to_dict()
        d.pop("network_secret", None)     # with the PIN it makes the --lan sign-in cookie
        return d

    async def get_settings(self, request):
        return web.json_response(self.settings_view())

    async def put_settings(self, request):
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return web.json_response({"error": "settings must be a JSON object"}, status=400)
        for k in self.SETTINGS_FILE_ONLY:     # edit settings.json by hand for those
            data.pop(k, None)
        for k in ("max_hr", "lthr"):
            if data.get(k) in ("", None) and k in data:
                data[k] = 0
        bad = zones.check_settings(data)
        if bad:
            return web.json_response({"error": bad}, status=400)
        if isinstance(data.get("look"), dict) and self.motivation is not None:   # no locked unlockables
            data["look"] = self.motivation.enforce_look(data["look"], self.settings.look)
        try:
            self.settings.update(data, strict=True)     # all or nothing
        except config.SettingsError as e:
            return web.json_response({"error": f"Not saved: {e}", "fields": e.errors}, status=400)
        self.settings.save()
        self._configure_devices()
        return web.json_response(self.settings_view())

    async def list_activities(self, request):
        return web.json_response(await asyncio.to_thread(self._activity_summaries))

    def _activity_summaries(self) -> list[dict]:
        out = []
        for p in sorted(config.activities_dir().glob("*.json"), reverse=True):
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
                if zones.backfill(doc, self.settings):   # rides saved before zones: once, then kept
                    tmp = p.with_suffix(".json.part")
                    tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
                    tmp.replace(p)
                out.append(doc["summary"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return out

    # ------------------------------------------------------------ uploads --
    async def strava_status(self, request):
        tok = uploads.strava_token()
        return web.json_response({"configured": bool(self.settings.strava_client_id and self.settings.strava_client_secret),
                                  "connected": bool(tok), "athlete": (tok or {}).get("athlete", "")})

    async def strava_connect(self, request):
        if config.guest:
            raise web.HTTPForbidden(text="Guest riders cannot connect Strava.")
        if not (self.settings.strava_client_id and self.settings.strava_client_secret):
            raise web.HTTPBadRequest(text="Add your Strava client ID and secret under Rider first")
        # come back to the address the browser used (127.0.0.1 or localhost are always allowed)
        redirect = f"http://{request.host}/api/strava/callback"
        raise web.HTTPFound(uploads.strava_authorize_url(self.settings.strava_client_id, redirect))

    async def strava_callback(self, request):
        if config.guest:
            raise web.HTTPForbidden(text="Guest riders cannot connect Strava.")
        q = request.query
        if q.get("error") or not q.get("code"):
            raise web.HTTPFound("/?strava=denied")
        if not uploads.check_state(q.get("state", "")):
            raise web.HTTPBadRequest(text="This Strava sign-in link has expired; press Connect Strava again")
        if "activity:write" not in q.get("scope", "activity:write"):
            raise web.HTTPFound("/?strava=noscope")
        try:
            await uploads.strava_exchange(self.settings, q["code"])
        except (uploads.UploadError, aiohttp.ClientError) as e:
            log.warning("strava: %s", e)
            raise web.HTTPFound("/?strava=failed")
        raise web.HTTPFound("/?strava=connected")

    async def strava_disconnect(self, request):
        uploads.strava_disconnect()
        return web.json_response({"connected": False})

    # ------------------------------------------------------------ account --
    async def account_status(self, request):
        """The accounts sign-in as the browser may see it (never the token)."""
        return web.json_response(accounts.public(self.settings.accounts_url))

    async def account_connect(self, request):
        """Sign in: to the accounts service's approval page, coming back to this simbici."""
        if config.guest:
            raise web.HTTPForbidden(text="Guest riders cannot connect an account.")
        try:
            url = accounts.authorize_url(self.settings.accounts_url, request.host)
        except accounts.AccountError as e:
            raise web.HTTPBadRequest(text=str(e))
        raise web.HTTPFound(url)

    async def account_callback(self, request):
        if config.guest:
            raise web.HTTPForbidden(text="Guest riders cannot connect an account.")
        q = request.query
        sent = accounts.take_state(q.get("state", ""))
        if sent is None:
            raise web.HTTPBadRequest(text="This sign-in link has expired; press Sign in again")
        redirect, url = sent
        if q.get("error") or not q.get("code"):
            raise web.HTTPFound("/?account=denied")
        try:
            await accounts.exchange(url, q["code"], redirect)
        except (accounts.AccountError, aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            log.warning("accounts sign-in: %s", e)
            raise web.HTTPFound("/?account=failed")
        if self.race_ctl is not None and not self.race_ctl.joined:
            self._race_key = None            # a fresh controller asks the race server again
        raise web.HTTPFound("/?account=connected")

    async def ride_upload(self, request):
        if not _is_local(request):
            raise web.HTTPForbidden()
        queue = self.ride_uploads
        connection = queue.connection()
        if not connection:
            raise web.HTTPForbidden()
        if request.method == "POST":
            try:
                data = await request.json()
                if not isinstance(data, dict):
                    raise ValueError
                aid = data.get("id", "")
                if queue.connection() != connection:
                    raise web.HTTPConflict()
                if data.get("action") == "check":
                    try:
                        if not await queue.reconcile(connection):
                            raise web.HTTPConflict()
                    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, RecursionError):
                        raise web.HTTPBadGateway()
                elif data.get("action") == "resolveGoals":
                    self.progress_sync.resolve(data.get("choice"), data.get("conflict"))
                elif data.get("action") == "progress":
                    self.progress_sync.configure(data.get("enabled"))
                elif data.get("action") == "settings":
                    if type(data.get("auto")) is not bool or type(data.get("gps")) is not bool:
                        raise ValueError
                    queue.preferences(data["auto"], data["gps"])
                elif not isinstance(aid, str) or not ride_uploads.ID.fullmatch(aid):
                    raise ValueError
                elif data.get("action") == "retry":
                    queue.retry(aid)
                elif data.get("action") == "cancel":
                    queue.cancel(aid)
                elif data.get("action") == "upload":
                    if self.session and self.session.activity_id == aid and self.session.state != "finished":
                        raise web.HTTPConflict()
                    path = config.activities_dir() / (aid + ".json")
                    if path.stat().st_size > activities.MAX_UPLOAD:
                        raise web.HTTPRequestEntityTooLarge(max_size=activities.MAX_UPLOAD, actual_size=path.stat().st_size)
                    doc = await asyncio.to_thread(lambda: json.loads(path.read_bytes()))
                    if queue.connection() != connection:
                        raise web.HTTPConflict()
                    queue.enqueue(aid, doc["summary"]["start"])
                else:
                    raise ValueError
            except (ValueError, TypeError, KeyError, OSError):
                raise web.HTTPBadRequest()
        status = queue.status()
        status.update(progress_last=queue.state.get("progress_last"),
                      progress_retry=queue.state.get("progress_retry"),
                      owner_mismatch=not self.progress_sync.owns_home(),
                      goal_conflict=queue.state.get("goal_conflict"),
                      progress_allowed=bool(connection.get("progress_allowed")), motivation=self.motivation.on,
                      progress=self.progress_sync.enabled(), progress_status=queue.state.get("progress_status"))
        return web.json_response(status, headers={"Cache-Control": "no-store"})

    async def account_sign_out(self, request):
        self.ride_uploads.clear()
        await accounts.sign_out()
        return web.json_response(accounts.public(self.settings.accounts_url))

    async def account_profile(self, request):
        """Compare saved values first. Reject stale previews on either side."""
        if not _is_local(request):
            raise web.HTTPForbidden()
        acc = accounts.current(self.settings.accounts_url)
        if not acc or not acc.get("sync_token"):
            raise web.HTTPForbidden()
        try:
            data = await request.json()
            if not isinstance(data, dict) or data.get("action") not in ("preview", "pull", "push"):
                raise web.HTTPBadRequest()
            remote = await profile_sync.exchange(acc)
            if accounts.current(self.settings.accounts_url) != acc:
                raise profile_sync.ProfileChanged
            local = profile_sync.local_values(self.settings)
            online = profile_sync.remote_values(remote["profile"])
            preview = profile_sync.preview_id(acc, local, remote)
            upload = profile_sync.checked(local)
            download = profile_sync.checked(online)
            keys = [k for k in local if k in online and local[k] != online[k]]
            if data["action"] == "preview":
                rows = [{"key": k, "local": local[k], "online": online[k],
                         "push": k in upload, "pull": k in download} for k in keys]
                return web.json_response({"preview": preview, "rows": rows}, headers={"Cache-Control": "no-store"})
            if data.get("preview") != preview:
                raise profile_sync.ProfileChanged
            selected = data.get("fields")
            push = data["action"] == "push"
            source = upload if push else download
            if not isinstance(selected, list) or not selected or not all(k in keys and k in source for k in selected):
                raise web.HTTPBadRequest()
            changes = {k: source[k] for k in selected}
            saved = await profile_sync.exchange(acc, {"revision": remote["revision"], "changes": changes if push else {}})
            if accounts.current(self.settings.accounts_url) != acc or profile_sync.local_values(self.settings) != local:
                raise profile_sync.ProfileChanged
            if not push:
                profile_sync.apply_local(self.settings, changes)
            acc["synced_at"] = int(time.time())
            acc["name"] = saved["profile"]["display_name"]
            accounts.save(acc)
            return web.json_response({"ok": True})
        except profile_sync.ProfileChanged:
            raise web.HTTPConflict()
        except accounts.AccountError:
            raise web.HTTPForbidden()
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, KeyError):
            raise web.HTTPBadGateway()

    def race_account(self) -> Optional[dict]:
        """The accounts sign-in race servers may get (with the accounts address in settings)."""
        acc = accounts.current(self.settings.accounts_url)
        return {k: acc[k] for k in ("id", "url", "name", "token", "expires_at") if k in acc} if acc else None

    async def upload_activity(self, request):
        aid = request.match_info["id"]
        try:
            service = (await request.json()).get("service", "")
        except ValueError:
            service = ""
        try:
            res = await uploads.upload_activity(self.settings, aid, service)
        except uploads.UploadError as e:
            return error_response(e, 400)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            return api_error("service_unreachable", f"Couldn't reach {service}: {e or 'timeout'}", 502,
                             service=service, detail=str(e or "timeout"))
        except Exception as e:      # anything unexpected from the service: a message, not a bare 500
            log.exception("upload to %s failed", service)
            return api_error("upload_failed", f"Upload to {service} failed: {e or type(e).__name__}", 502,
                             service=service, detail=str(e or type(e).__name__))
        return web.json_response(res)

    async def auto_upload(self, aid: str) -> None:
        """After a ride: send it wherever the rider asked for, and tell the UI how it went."""
        for service, on, label in (("strava", self.settings.auto_upload_strava, "Strava"),
                                   ("intervals", self.settings.auto_upload_intervals, "intervals.icu")):
            if not on:
                continue
            try:
                res = await uploads.upload_activity(self.settings, aid, service)
                await self.broadcast({"type": "uploaded", "service": service, "activity_id": aid, **res,
                                      "message": f"Uploaded to {label}" + (" (already there)" if res.get("duplicate") else "")})
            except Exception as e:     # one service failing (however) must not skip the next one
                if isinstance(e, (uploads.UploadError, aiohttp.ClientError, asyncio.TimeoutError)):
                    log.warning("auto upload to %s failed: %s", service, e)
                else:
                    log.exception("auto upload to %s failed", service)
                await self.broadcast({"type": "uploaded", "service": service, "activity_id": aid, "error": True,
                                      "message": f"{label} upload failed: {e or 'timeout'}"})

    async def group_status(self, request):
        return web.json_response(self.group_info())

    async def group_join(self, request):
        d = await request.json()
        host, code = str(d.get("host") or "").strip(), str(d.get("code") or "").strip()
        if not host or not code:
            return api_error("group_join_missing", "enter the host's address and group code", 400)
        if d.get("name") is not None:
            self.settings.rider_name = str(d["name"]).strip()[:24]
        self.settings.join_host, self.settings.join_code = host, code
        self.settings.save()
        await self._link(host, code)
        return web.json_response(self.group_info())

    async def group_online(self, request):
        """Start a group ride on a relay: a new room code for the others to join with."""
        d = await request.json()
        relay = str(d.get("relay") or self.settings.relay_url or "").strip()
        if not relay:
            return api_error("group_relay_missing", "enter the relay's address", 400)
        if d.get("name") is not None:
            self.settings.rider_name = str(d["name"]).strip()[:24]
        self.settings.relay_url = relay
        self.settings.save()
        await self._link(relay, groups.new_room_code(), online=True)
        return web.json_response(self.group_info())

    def _shared_route(self, rid: str) -> Optional[dict]:
        try:
            return shareable(self.routes.get(rid))
        except KeyError:
            return None

    async def _link(self, host: str, code: str, online: bool = False) -> None:
        if self.link:
            await self.link.close()
        self.link = groups.GroupLink(host, code, self.me, route=self._shared_route, online=online)
        self.link.start()

    async def group_leave(self, request):
        if self.link:
            await self.link.close()
            self.link = None
        return web.json_response(self.group_info())

    async def group_name(self, request):
        d = await request.json()
        self.settings.rider_name = str(d.get("name") or "").strip()[:24]
        self.settings.save()
        return web.json_response(self.group_info())

    async def group_cheer(self, request):
        """A thumbs-up to another rider in the group ride (they see it with our next state)."""
        try:
            d = await request.json()
        except ValueError:
            d = None
        to = str(d.get("to") or "") if isinstance(d, dict) else ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", to) or to == self.rider_id:
            return web.json_response({"error": "no such rider"}, status=400)
        self.cheer = {"to": to, "n": min(1_000_000, (self.cheer or {}).get("n", 0) + 1)}
        return web.json_response({"ok": True})

    async def group_route(self, request):
        """Make sure we have the route another rider is on (copied from the host if needed).
        Answers the local route to ride: ours, or a group copy (its id may differ)."""
        d = await request.json()
        rid, fp = str(d.get("route_id") or ""), str(d.get("route_hash") or "")
        try:
            return web.json_response(await self.copy_group_route(rid, fp if ROUTE_HASH.match(fp) else None))
        except KeyError:
            raise web.HTTPNotFound()
        except ValueError:
            return api_error("group_route_mismatch", "the route the host sent is not the one that rider is on", 502)
        except Exception:
            return api_error("group_route_copy_failed", "could not copy the route from the host", 502)

    async def copy_group_route(self, rid: str, route_hash: Optional[str]) -> dict:
        """The local route for another rider's ``rid`` / ``route_hash``: our own when it is the
        same road, else a copy from the host, checked against ``route_hash`` (ValueError) and
        kept as "<name> (group copy)". Without a hash (an older simbici): ours by id, else
        the host's copy as is. KeyError: nobody to copy from."""
        if route_hash:
            mine = same_road(self.routes, rid, route_hash)
            if mine is not None:
                return self._route_meta(mine)
        else:
            try:
                return self._route_meta(self.routes.get(rid))
            except KeyError:
                pass
        if self.link is None:
            raise KeyError(rid)
        data = await self.link.fetch_route(rid, route_hash)
        if not route_hash:
            self.routes.save(data)
            return self._route_meta(data)
        if route_fingerprint(data) != route_hash:
            log.warning("group ride: the host's route %s is not %s: refused", rid, route_hash)
            raise ValueError("fingerprint mismatch")
        return self._route_meta(save_copy(self.routes, data, route_hash, "group copy"))

    @staticmethod
    def _route_meta(r: dict) -> dict:
        return {k: r.get(k) for k in ("id", "name", "distance_m", "ascent_m")}

    async def group_ws(self, request):
        """A joined simbici (another rider's computer) on the host."""
        if not self.lan:
            raise web.HTTPForbidden(text="this simbici is not hosting a group ride")
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        await self.hub.serve(ws)
        return ws

    # -------------------------------------------------------------- races --
    def profile_store(self):
        """The ProfileStore settings name (None when it can't be loaded: race_error says why)."""
        spec = self.settings.profile_store or "json"
        if self._profile_store is None or self._profile_store[0] != spec:
            try:
                self._profile_store = (spec, load_store(spec, config.home()))
            except Exception as e:
                log.warning("profile store %s: %s", spec, e)
                self.race_error = f"profile_store {spec!r}: {e}"
                self._profile_store = (spec, None)
        return self._profile_store[1]

    def race_profile(self) -> RiderProfile:
        """This rider: the profile store's entry for profile_id, else from the settings."""
        s = self.settings
        if not PROFILE_ID.match(s.profile_id or ""):
            s.profile_id = "local-" + secrets.token_hex(6)
            s.save()
        store = self.profile_store()
        try:
            p = store.get(s.profile_id) if store is not None else None
        except Exception:
            log.exception("profile store get failed")
            p = None
        return p or profile_from_settings(s, s.profile_id)

    async def start_race_hub(self) -> RaceHub:
        """The in-process race server (made and started once)."""
        if self.race_hub is None:
            hub = RaceHub(config.home() / "race", self.profile_store() or load_store("json", config.home()))
            await hub.start()
            self.race_hub = hub
        return self.race_hub

    async def race(self) -> RaceController:
        """The race controller for the race server in the settings (remade when they change,
        unless we are in an event). RaceError(503) when the in-process hub can't start."""
        s = self.settings
        key = (s.race_server_url.strip(), s.race_create_key)
        if self.race_hub is not None:      # the in-process hub reads the profile store in the settings
            store = self.profile_store()
            if store is not None:
                self.race_hub.profiles = store
        ctl = self.race_ctl
        if ctl is not None and (self._race_key == key or ctl.joined):
            return ctl
        if ctl is not None:
            await ctl.close()
            self.race_ctl = None
        if not key[0]:
            try:
                await self.start_race_hub()
            except Exception as e:
                log.exception("the in-process race server failed to start")
                self.race_error = f"the race server could not start: {e or type(e).__name__}"
                raise RaceError(503, self.race_error)
        self.race_ctl = RaceController(make_client(s, lambda: self.race_hub), config.home() / "race_tokens.json",
                                       self.race_profile, routes=self.routes, account=self.race_account)
        self.race_ctl.on_results = self._race_results
        self._race_key, self.race_error = key, ""
        return self.race_ctl

    def _race_results(self, eid: str, results: dict) -> None:
        """The final results came: put them in the saved ride."""
        ride = self._race_rides.get(eid)
        if ride and isinstance(results, dict):
            aid, block, rider = ride
            if update_race_summary(config.activities_dir(), aid, result_block(dict(block), results, rider)):
                self._race_rides.pop(eid, None)

    def _race_ride_done(self, s: RideSession) -> None:
        """A race ride finished (crossed the line or ended): keep it for the results."""
        self.ride_uploads.finished(s)
        ctl = self.race_ctl
        if not (s.race_event_id and s.activity_id and ctl is not None):
            return
        block = s.race or ctl.summary_block()
        if block is None:
            return
        self._race_rides[s.race_event_id] = (s.activity_id, block, ctl.me or self.race_profile().id)
        if ctl.feed is not None and ctl.feed.results is not None:
            self._race_results(s.race_event_id, ctl.feed.results)

    async def _await_race_results(self, eid: str) -> None:
        """We left a race we had finished before its results: fetch them when they're ready."""
        deadline = time.monotonic() + 3 * 3600
        while eid in self._race_rides and time.monotonic() < deadline:
            await asyncio.sleep(30)
            try:
                res = await (await self.race()).results(eid)
            except RaceError as e:
                if e.status != 404:
                    log.info("race results for %s: %s", eid, e.message)
                continue
            self._race_results(eid, res)
            return

    async def leave_race(self) -> Optional[dict]:
        """Leave the event we are in (withdrawing if still racing); a race ride is stopped
        and saved. Returns the "finished" message for that ride, if there was one."""
        ctl, s, out = self.race_ctl, self.session, None
        if s is not None and s.race_event_id:
            aid = await s.stop()
            if s.save_error:     # not written: out of the event all the same, but the ride stays
                out = save_failed(s)
            else:
                self.session = None
                out = {"type": "finished", "activity_id": aid, "summary": s.summary(), "intervals": s.intervals()}
                if aid and (self.settings.auto_upload_strava or self.settings.auto_upload_intervals):
                    self._upload_later(aid)
        if ctl is not None and ctl.joined:
            eid = ctl.joined["event_id"]
            await ctl.leave()
            if eid in self._race_rides:
                task = asyncio.get_running_loop().create_task(self._await_race_results(eid))
                self._race_waits.add(task)
                task.add_done_callback(self._race_waits.discard)
        return out

    async def end_current_ride(self) -> Optional[dict]:
        """Before another ride or a race: end the one on (out of its race too), or stop
        watching a race. Returns an error message, and keeps the ride (paused), when it
        couldn't be saved: a new ride must never replace a recording that isn't on disk."""
        s = self.session
        if s and s.race_event_id:
            await self.leave_race()
        elif s and s.state != "finished":
            await s.stop()
        elif self.race_ctl is not None and self.race_ctl.joined:
            await self.race_ctl.leave()    # stop watching
        if self.session is not None and self.session.save_error:
            return save_failed(self.session)
        return None

    @staticmethod
    async def _body(request) -> dict:
        try:
            d = await request.json()
        except ValueError:
            return {}
        return d if isinstance(d, dict) else {}

    @staticmethod
    def _eid(request) -> str:
        eid = request.match_info["id"]
        if not EVENT_ID.match(eid):
            raise RaceError(404, "no such event", "race_no_event")
        return eid

    async def race_status(self, request):
        s = self.settings
        url = s.race_server_url.strip()
        out = {"server": url, "local": not url, "status": "ok", "error": "", "profile": self.race_profile().to_dict(),
               "joined": None, "auth": "local", "accounts_url": "", "account": accounts.public(s.accounts_url),
               "me": None}
        try:
            ctl = await self.race()
            out["server"] = ctl.client.url
            out["joined"] = ctl.joined
            info = await ctl.server() if url else await ctl.info()
            if url:
                out.update(auth=info.get("auth", "rider-key"), accounts_url=info.get("accounts_url", ""))
            out["me"] = await ctl.whoami()
        except RaceError as e:
            out.update(status="unreachable" if e.status == 503 else "error", error=e.message)
        if self.race_error and out["status"] == "ok":
            out["error"] = self.race_error
        return web.json_response(out)

    async def race_events(self, request):
        status = request.query.get("status") or None
        if status is not None and status not in STATUSES:
            raise RaceError(400, f"status: one of {', '.join(STATUSES)}")
        return web.json_response(await (await self.race()).list_events(status))

    async def race_create(self, request):
        body = await self._body(request)
        body.pop("route", None)            # the route comes from our own store, not the page
        try:
            route = shareable(self.routes.get(str(body.get("route_id") or "")))
        except KeyError:
            raise RaceError(400, "unknown route: import it first", "race_unknown_route")
        body.setdefault("route_name", route.get("name", ""))
        if not body.get("created_by"):
            body["created_by"] = self.race_profile().name
        return web.json_response(await (await self.race()).create_event(body, route), status=201)

    async def race_event(self, request):
        return web.json_response(await (await self.race()).get_event(self._eid(request)))

    async def race_update(self, request):
        body = await self._body(request)
        body.pop("route", None)            # the route comes from our own store, not the page
        route = None
        if body.get("route_id"):
            try:
                route = shareable(self.routes.get(str(body["route_id"])))
            except KeyError:
                pass                       # not ours: the race server may know it (else 400 there)
        return web.json_response(await (await self.race()).update_event(self._eid(request), body, route))

    async def race_cancel(self, request):
        await (await self.race()).cancel_event(self._eid(request))
        return web.json_response({})

    async def race_signup(self, request):
        eid, body = self._eid(request), await self._body(request)
        ctl = await self.race()
        cat = str(body.get("category") or "") or None
        invite = str(body.get("invite") or "").strip()[:16] or None
        pref = self.settings.race_category
        if cat is None and pref and pref in (await ctl.get_event(eid))["me"]["allowed_categories"]:
            cat = pref       # the preferred category, when this event has it and we may enter it
        return web.json_response(await ctl.signup(eid, cat, invite))

    async def race_invite(self, request):
        return web.json_response(await (await self.race()).find_invite(request.match_info["code"]))

    async def race_ban(self, request):
        body = await self._body(request)
        return web.json_response(await (await self.race()).ban(self._eid(request), str(body.get("rider_id") or ""),
                                                               str(body.get("reason") or "")[:200],
                                                               ban=body.get("ban", True) is not False))

    async def race_withdraw(self, request):
        eid = self._eid(request)
        ctl = await self.race()
        async with self.lifecycle:
            if ctl.joined and ctl.joined["event_id"] == eid:
                msg = await self.leave_race()
                if msg:
                    await self.broadcast(msg)
        await ctl.withdraw(eid)
        return web.json_response({})

    async def race_join(self, request):
        async with self.lifecycle:
            if self.switch_to is not None:
                raise RaceError(503, "changing rider: one moment", "rider_switching")
            return await self._race_join(request)

    async def _race_join(self, request):
        eid = self._eid(request)
        ctl = await self.race()
        if self.session and self.session.state != "finished":
            if self.session.race_event_id:
                msg = await self.leave_race()
                if msg:
                    await self.broadcast(msg)
            else:
                await self.session.stop()
            if self.session is not None and self.session.save_error:
                raise RaceError(409, save_failed(self.session)["message"], "ride_not_saved")
        res = await ctl.join(eid)
        try:
            data = self.routes.get(res["route_id"])
        except KeyError:
            await ctl.leave(withdraw=False)
            raise RaceError(502, "the event's route could not be copied", "race_route_copy_failed")
        route = Route(out_and_back(data) if res["out_and_back"] else data)
        sess = RideSession(route, self.settings, self.devices, config.activities_dir())
        sess.race_event_id = eid
        sess.finish_at = res["event"]["distance_m"] or None
        self.ride_uploads.bind(sess)
        sess.on_finish = self._race_ride_done
        self.session = sess
        await self.broadcast({"type": "session", "route_id": route.id, "out_and_back": res["out_and_back"],
                              "ghost": None, "race": True})
        return web.json_response(res)

    async def race_spectate(self, request):
        async with self.lifecycle:
            eid = self._eid(request)
            ctl = await self.race()
            s = self.session
            if s and s.race_event_id:
                msg = await self.leave_race()
            elif s:            # watching, not riding: the ride we were on ends (and is saved)
                aid = await s.stop()
                msg = None
                if not s.save_error:
                    self.session = None
                    msg = {"type": "finished", "activity_id": aid, "summary": s.summary(), "intervals": s.intervals()}
            else:
                msg = None
            if msg:
                await self.broadcast(msg)
            if self.session is not None and self.session.save_error:
                raise RaceError(409, save_failed(self.session)["message"], "ride_not_saved")
            return web.json_response(await ctl.spectate(eid))

    async def race_leave(self, request):
        async with self.lifecycle:
            msg = await self.leave_race()
        if msg:
            await self.broadcast(msg)
        return web.json_response({})

    async def race_live(self, request):
        return web.json_response(await (await self.race()).live(self._eid(request)))

    async def race_results(self, request):
        return web.json_response(await (await self.race()).results(self._eid(request)))

    def race_tick(self, snap: dict) -> None:
        """One ticker step of a race ride: start at our start time, send our state, draft
        on the field, and put the race in the snapshot."""
        s, ctl = self.session, self.race_ctl
        snap["group"] = []        # the race's field is drawn instead
        if ctl is None or not ctl.joined or ctl.joined["role"] != "rider" or ctl.joined["event_id"] != s.race_event_id:
            return
        start = ctl.my_start_local()
        if s.state == "ready" and start is not None and time.time() >= start:
            asyncio.get_running_loop().create_task(s.start())
        ctl.feed_session(snap)
        s.draft_target = groups.draft_saving(ctl.draft_gaps(s.distance))
        snap["race"] = ctl.view(s.distance)
        if s.state != "finished":
            s.race = ctl.summary_block()

    # ------------------------------------------------------------- pacers --
    def pacer_resolver(self, s: RideSession) -> pacers.Resolver:
        """What pacers refer to: rider profiles, your earlier rides on this route, workouts."""
        acts = config.activities_dir()

        def profile(pid):
            store = self.profile_store()
            try:
                return store.get(pid) if store is not None and PROFILE_ID.match(pid) else None
            except Exception:
                log.exception("profile store get failed")
                return None

        def activity(ref):
            oab = bool(s.route.data.get("out_and_back"))
            return ghosts.find(acts, s.route.data, ref, oab, s.ride_length() or s.route.length)

        def workout(wid):
            try:
                return Workout(self.workouts.get(wid))
            except (KeyError, ValueError, OSError, WorkoutError):
                return None
        return pacers.Resolver(profile=profile, activity=activity, workout=workout, session_workout=s.workout)

    def add_pacers(self, s: RideSession, specs: list) -> list:
        """Put pacers on the road beside you; returns the reasons any could not ride."""
        errors = []
        if not specs:
            return errors
        if s.pacers is None:
            s.pacers = pacers.PacerGroup(s.route, s.finish_at or (None if s.route.loop else s.route.length))
        res = self.pacer_resolver(s)
        for i, spec in enumerate(specs):
            try:
                s.pacers.add(pacers.make_pacer(spec, route=s.route, settings=self.settings, end_d=s.pacers.end_d,
                                               start_d=s.distance, start_el=s.elapsed, crr_at=s.crr_factor,
                                               resolver=res, seed=len(s.pacers.pacers) + i))
            except pacers.PacerError as e:
                errors.append(str(e))
        return errors

    def pacer_command(self, s: RideSession, c: dict) -> Optional[dict]:
        """During a ride: add one, remove one, or change one's target by ±5%."""
        act, pid = c.get("op"), str(c.get("id") or "")
        try:
            if act == "add":
                n = len(s.pacers.pacers) if s.pacers else 0
                spec = pacers.clean_spec(c.get("spec"), n)
                spec.id = f"p{secrets.token_hex(3)}"
                errors = self.add_pacers(s, [spec])
                if errors:
                    raise pacers.PacerError(errors[0])
            elif act == "remove" and s.pacers:
                s.pacers.remove(pid)
            elif act == "adjust" and s.pacers:
                d = float(c.get("delta", 0))
                s.pacers.adjust(pid, max(-0.25, min(0.25, d)))
        except (pacers.PacerError, TypeError, ValueError) as e:
            return {"type": "error", "message": str(e)}
        return None

    async def pacer_options(self, request):
        """Rider profiles a pacer can be (from the ProfileStore)."""
        store = self.profile_store()
        try:
            ps = store.list(limit=200) if store is not None else []
        except Exception:
            log.exception("profile store list failed")
            ps = []
        return web.json_response({"max": pacers.MAX_PACERS, "profiles": [
            {"id": p.id, "name": p.name, "wkg": p.wkg, "ftp_w": p.ftp_w, "kit": p.kit, "is_bot": p.is_bot} for p in ps]})

    @staticmethod
    def _part(data: dict, d0, d1) -> dict:
        """The part of a route from d0 to d1 metres (route.part_of), or the route itself when
        none is asked for (or it is a loop, or the numbers are no good)."""
        if d0 in (None, "") and d1 in (None, ""):
            return data
        try:
            L = data["points"][-1][3]
            a = float(d0) if d0 not in (None, "") else 0.0
            b = float(d1) if d1 not in (None, "") else L
        except (TypeError, ValueError, KeyError, IndexError):
            return data
        if not (math.isfinite(a) and math.isfinite(b)) or b <= a:
            return data
        climbs = find_climbs(data["points"])
        return part_of(data, a, b, climbs, find_sprints(data["points"], climbs))

    async def list_ghosts(self, request):
        """Earlier rides on a route that can be raced as a ghost, best first."""
        rid = request.query.get("route_id", "")
        back = request.query.get("out_and_back") in ("1", "true")
        try:
            data = self.routes.get(rid)
        except KeyError:
            raise web.HTTPNotFound()
        # the ride being set up (Repeat): rides that got as far as it goes count as finished
        data = self._part(data, request.query.get("part_from"), request.query.get("part_to"))
        plan = ride_plan(data, back, request.query.get("repeat", 1), request.query.get("end_at_top") in ("1", "true"))
        back = bool(plan.data.get("out_and_back"))
        length = plan.finish_at or plan.lap_m or plan.data["points"][-1][3]
        out = ghosts.candidates(config.activities_dir(), data["id"], back, length)   # (a part: its own rides)
        if not back and not plan.lap_m and "part" not in data:   # the imported ride: this route once, its way
            out += ghosts.imported_candidates(data)
        return web.json_response(out)

    async def get_activity(self, request):
        aid, ext = request.match_info["id"], request.match_info["ext"]
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}", aid) or ext not in ("tcx", "json"):
            raise web.HTTPNotFound()
        p = config.activities_dir() / f"{aid}.{ext}"
        if not p.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(p, headers={"Content-Disposition": f'attachment; filename="simbici-{aid}.{ext}"'})

    async def view_activity(self, request):
        aid = request.match_info["id"]
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}", aid):
            raise web.HTTPNotFound()
        p = config.activities_dir() / f"{aid}.json"
        if not p.exists():
            raise web.HTTPNotFound()
        return web.Response(text=p.read_text(encoding="utf-8"), content_type="application/json")

    async def delete_activity(self, request):
        aid = request.match_info["id"]
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}", aid):
            raise web.HTTPNotFound()
        self.ride_uploads.cancel(aid)
        for ext in ("json", "tcx"):
            p = config.activities_dir() / f"{aid}.{ext}"
            if p.exists():
                p.unlink()
        return web.json_response({"ok": True})

    async def tile(self, request):
        kind = request.match_info["kind"]
        if self.tiles.source(kind) is None:
            raise web.HTTPNotFound()
        z, x, y = (int(request.match_info[k]) for k in ("z", "x", "y"))
        data = await asyncio.to_thread(self.tiles.get, kind, z, x, y)
        if data is None:
            raise web.HTTPNotFound()
        ext = self.tiles.source(kind).get("ext", "png")
        ctype = "image/png" if ext == "png" else "image/jpeg"
        return web.Response(body=data, content_type=ctype, headers={"Cache-Control": "max-age=604800"})

    async def surface_tile(self, request):
        """The water and sand of an Overture base tile (surface.py), for the 3D view's terrain.
        {"off": true} when it's turned off, {"retry": true} when it can't be read now: the view
        falls back to the elevation model (answers, not errors: no noise in the page's console)."""
        z, x, y = (int(request.match_info[k]) for k in ("z", "x", "y"))
        if not (0 <= z <= surface.MAX_ZOOM and 0 <= x < (1 << z) and 0 <= y < (1 << z)):
            raise web.HTTPNotFound()
        if not self.settings.water_from_overture:
            return web.json_response({"off": True})
        data = await asyncio.to_thread(surface.tile, z, x, y, config.cache_dir())
        if data is None:
            return web.json_response({"retry": True})
        return web.json_response(data, headers={"Cache-Control": "max-age=86400"})

    async def far_buildings_tile(self, request):
        """Every building of an Overture buildings tile (zoom 14) as plain blocks, for the view
        to draw the towns beyond the route's own buildings (farbuildings.py). {"off": true} when
        Overture's buildings are turned off, {"retry": true} when they can't be read now."""
        x, y = (int(request.match_info[k]) for k in ("x", "y"))
        if not (0 <= x < (1 << farbuildings.ZOOM) and 0 <= y < (1 << farbuildings.ZOOM)):
            raise web.HTTPNotFound()
        if not (self.settings.building_heights_overture and self.settings.scenery_from_osm):
            return web.json_response({"off": True})
        data = await asyncio.to_thread(farbuildings.tile, x, y, config.cache_dir())
        if data is None:
            return web.json_response({"retry": True})
        return web.json_response(data, headers={"Cache-Control": "max-age=86400"})

    def imagery_kind(self) -> str:
        """Which tile set the 3D view drapes over the terrain: "bing" (through Cesium ion) or "imagery"."""
        s = self.settings
        return "bing" if s.imagery_provider == "bing" and s.cesium_ion_token.strip() else "imagery"

    async def tile_info(self, request):
        out = {k: {"max_zoom": v.get("max_zoom"), "attribution": v.get("attribution", ""), "kind": k}
               for k, v in self.settings.tile_sources.items()}
        if self.imagery_kind() == "bing":
            out["imagery"] = {"max_zoom": BING_SOURCE["max_zoom"], "attribution": BING_SOURCE["attribution"], "kind": "bing"}
        return web.json_response(out)

    # ---------------------------------------------------------- websocket --
    async def ws(self, request):
        ws = web.WebSocketResponse(heartbeat=45)  # tolerate a busy browser on slow PCs
        await ws.prepare(request)
        if request.query.get("rider", current_rider()) != current_rider():
            await ws.close(code=WS_OTHER_RIDER, message=b"another rider")   # before it sends what it kept
            return ws
        self.sockets.add(ws)
        self._dev_dirty = True
        log.debug("websocket connected (%d open)", len(self.sockets))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    cmd = json.loads(msg.data)
                    if isinstance(cmd, dict) and cmd.get("cmd") == "nav":
                        self._page_shows(ws, commands.clean(cmd))
                        continue
                    reply = await self.command(cmd)
                    self.update_keep_awake()     # at once, not on the next tick
                except Exception as e:
                    log.exception("command failed")
                    reply = {"type": "error", "message": str(e)}
                if reply:
                    await ws.send_str(json.dumps(reply))
        finally:
            self.sockets.discard(ws)
            self.nav_pages.pop(ws, None)
        return ws

    def _page_shows(self, ws, c: dict) -> None:
        """What a page shows. Pages are kept in the order they were used; one that connects
        without being used (again, after a lost connection) goes behind the others."""
        shows = {"page": c["page"], "riding": c["riding"], "open": c["open"]}
        if c["used"]:
            self.nav_pages.pop(ws, None)
            self.nav_pages[ws] = shows
        elif ws in self.nav_pages:
            self.nav_pages[ws] = shows
        else:
            self.nav_pages = {ws: shows, **self.nav_pages}

    async def command(self, raw) -> Optional[dict]:
        """One websocket command: checked first (commands.py), so a bad one changes nothing."""
        try:
            c = commands.clean(raw)
        except commands.CommandError as e:
            log.info("refused a websocket command: %s", e)
            return {"type": "error", "message": str(e)}
        if c["cmd"] in LIFECYCLE_OPS:
            async with self.lifecycle:
                return await self._command(c)
        return await self._command(c)

    async def _command(self, c: dict) -> Optional[dict]:
        op = c.get("cmd")
        s = self.session
        log.debug("ws command %s (session %s)", op, s.state if s else None)
        if op in ("start_track", "start_route") and self.switch_to is not None:
            return {"type": "error", "message": "Changing rider: one moment"}
        if op == "start_track":         # a ride on the velodrome (simbici/track/)
            return await track_api.start(self, c)
        if op == "track" and s:
            return track_api.command(s, c)
        if op == "start_route":
            if getattr(self, "backup", None) is not None and self.backup.restoring:
                return {"type": "error", "message": "A restore is running: try again in a moment"}
            # everything about the new ride is checked before the one on ends: a bad choice
            # is an error, and the ride you are on goes on
            data = self.routes.get(c["route_id"])
            # the ride setup's From / To: only that part of the route
            data = self._part(data, c.get("part_from"), c.get("part_to"))
            # the ride setup's Repeat choice: once, out and back (x N), N laps or until I stop
            plan = ride_plan(data, bool(c.get("out_and_back")), c.get("repeat", 1), bool(c.get("end_at_top")))
            route = Route(plan.data)
            workout = Workout(self.get_workout(c["workout_id"])) if c.get("workout_id") else None
            ghost = None
            gid = str(c.get("ghost_id") or "")
            if gid and gid != "best":
                ghost = ghosts.find(config.activities_dir(), plan.data, gid, bool(plan.data.get("out_and_back")))
            if ghost is not None:
                try:
                    ghost = ghost.paced(float(c.get("ghost_pace") or 100))   # a handicap: 80 = 80% of its speed
                except (TypeError, ValueError):
                    pass
            specs = pacers.clean_specs(c.get("pacers"))       # bad settings: an error, no ride
            err = await self.end_current_ride()   # a free ride instead: out of any race (DNF if racing)
            if err:
                return err
            self.session = RideSession(route, self.settings, self.devices, config.activities_dir(),
                                       mode="sim" if workout else c.get("mode", "sim"), workout=workout,
                                       ghost=ghost)
            self.session.record = c.get("record", True) is not False   # a test ride: never saved
            self.ride_uploads.bind(self.session)
            self.session.set_plan(plan)          # before the pacers: they finish where the ride does
            errors = self.add_pacers(self.session, specs)
            return {"type": "session", "route_id": route.id, "out_and_back": bool(route.data.get("out_and_back")),
                    "ghost": ghost.label if ghost else None, "pacer_errors": errors,
                    "laps": plan.laps, "lap_m": plan.lap_m, "finish_at": plan.finish_at,
                    "end_at_top": plan.end_at_top, "climbs": self.session.climbs, "sprints": self.session.sprints}
        if op == "resume" and s:
            if not self.waits_for_the_gun():
                await s.start()        # (a race ride starts itself at our start time)
        elif op == "pause" and s:
            s.pause()
        elif op == "end" and s and s.race_event_id:
            return await self.leave_race()     # out of the race too: DNF unless finished
        elif op == "end" and s:
            aid = await s.stop(discard=c.get("discard") is True)
            if s.save_error:      # not written: keep the ride (paused) so ending it again retries
                return save_failed(s)
            self.session = None
            if aid and (self.settings.auto_upload_strava or self.settings.auto_upload_intervals):
                self._upload_later(aid)
            return {"type": "finished", "activity_id": aid, "summary": s.summary(), "intervals": s.intervals(),
                    "not_saved": not s.record}
        elif op == "end":
            # no ride here (simbici restarted mid-ride, or it already ended): say so, so the
            # page can leave its HUD instead of waiting for an answer that never comes
            return {"type": "finished", "activity_id": None, "summary": {}, "intervals": []}
        elif op == "shift" and s:
            s.shift(int(c.get("delta", 0)))
        elif op == "mode" and s:
            s.set_mode(c.get("mode", s.mode), c.get("watts"))
        elif op == "intensity" and s:
            s.adjust_intensity(float(c.get("delta", 0)))
        elif op == "skip" and s:
            s.skip_segment()
        elif op == "scan":
            return {"type": "scan", **await self.devices.scan(float(c.get("timeout", 8)))}
        elif op == "connect":
            role, addr = c["role"], c["address"]
            if role not in ROLES:
                return None
            if role in ("controls", "controls2") and addr != "sim":
                role = self.devices.controller_slot(addr)
            try:
                await self.devices.connect(role, addr, c.get("name", ""), ftp=self.settings.ftp_w)
            except ValueError as e:
                return {"type": "error", "message": str(e)}
            if addr != "sim":
                setattr(self.settings, role + "_address", addr)
                self.remember_names({addr: str(c.get("name") or "")})
                self.settings.save()
        elif op == "disconnect":
            await self.devices.disconnect(c["role"])
        elif op == "forget":
            if c["role"] not in ROLES:
                return None
            await self.devices.disconnect(c["role"])
            setattr(self.settings, c["role"] + "_address", "")
            self.remember_names({})
            self.settings.save()
        elif op == "button":   # same as pressing a controller button (testing, on-screen remote)
            await self.press(str(c.get("button", "")))   # broadcast to every page, this one included
        elif op == "pacer" and s and not s.race_event_id:
            return self.pacer_command(s, c)
        elif op == "race_follow":
            if self.race_ctl is not None:
                rid = c.get("id")
                self.race_ctl.set_follow(None if rid in (None, "") else str(rid))
        elif op == "race_say":         # a preset message (no free text) to the race we ride
            if self.race_ctl is None:
                return {"type": "race_said", "ok": False, "message": "not in a race"}
            try:
                await self.race_ctl.say(str(c.get("preset") or ""))
            except RaceError as e:
                return {"type": "race_said", "ok": False, "message": e.message}
            return {"type": "race_said", "ok": True}
        elif op == "sim":     # simulator only: stop / start pedalling, or a sensor dropout (testing)
            dev = self.devices.devices.get(str(c.get("role") or "trainer"))
            if dev is None or getattr(dev, "kind", "") != "sim":
                return {"type": "error", "message": "no simulated device for that"}
            if "pedal" in c and hasattr(dev, "pedalling"):
                dev.pedalling = bool(c["pedal"])
            if c.get("dropout_s"):
                dev.silent_until = time.monotonic() + max(0.0, min(120.0, float(c["dropout_s"])))
        elif op == "effort":  # simulator only: make the virtual rider push harder/easier
            tr = self.devices.trainer
            if tr is not None and hasattr(tr, "effort"):
                tr.effort = round(max(EFFORT_MIN, min(EFFORT_MAX, tr.effort + float(c.get("delta", 0)))), 2)
                self._dev_dirty = True   # the device list carries the level shown beside the buttons
        return None


# ------------------------------------------------------------ network mode --
# On `serve --lan` other devices (a tablet as the screen) can reach simbici. This computer
# is always trusted; any other device must enter the PIN once, and then carries a cookie.
AUTH_COOKIE = "simbici_auth"
_failed = netguard.Attempts()      # wrong PINs / group codes, per address and overall


def _attempts() -> netguard.Attempts:
    """The sign-in attempt counter (a test may reset it by setting ``_failed`` to {})."""
    global _failed
    if not isinstance(_failed, netguard.Attempts):
        _failed = netguard.Attempts()
    return _failed

LOGIN_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>simbici</title><style>body{font-family:system-ui,sans-serif;background:#12161d;color:#e8edf4;display:flex;
align-items:center;justify-content:center;height:100vh;margin:0}form{background:#1c222c;padding:28px 32px;border-radius:16px;
text-align:center}h1{margin:0 0 12px}h1 span{color:#ff6a13}input{font-size:1.6rem;width:8em;text-align:center;padding:10px;
border-radius:10px;border:1px solid #3a4352;background:#12161d;color:#fff;letter-spacing:.2em}button{font-size:1.1rem;
margin-top:14px;padding:12px 34px;border-radius:10px;border:0;background:#ff6a13;color:#fff;font-weight:600}
p{color:#9aa6b5}</style></head><body><form method="post" action="/login"><h1>sim<span>bici</span></h1>
<p>Enter the PIN shown where simbici is running</p><input name="pin" inputmode="numeric" autocomplete="off" autofocus>
<br><button>Open</button><p>%s</p></form></body></html>"""


def _is_local(request) -> bool:
    try:
        return ipaddress.ip_address(request.remote or "").is_loopback
    except ValueError:
        return False


def _auth_token(settings: config.Settings) -> str:
    return hashlib.sha256(f"{settings.network_secret}:{settings.network_pin}".encode()).hexdigest()


def ensure_pin(settings: config.Settings) -> str:
    """The PIN of ``serve --lan``, made the first time. It belongs to the computer: it is kept
    with the default rider and every local rider uses it, so a tablet stays signed in."""
    if config.rider_home is not None:
        default = config.Settings.load(config.default_home())
        if not (default.network_pin and default.network_secret):
            default.network_pin = default.network_pin or settings.network_pin or f"{secrets.randbelow(10 ** 6):06d}"
            default.network_secret = default.network_secret or settings.network_secret or secrets.token_hex(16)
            default.save(config.default_home())
        settings.network_pin, settings.network_secret = default.network_pin, default.network_secret
    if not settings.network_pin:
        settings.network_pin = f"{secrets.randbelow(10 ** 6):06d}"
    if not settings.network_secret:
        settings.network_secret = secrets.token_hex(16)
    if not settings.group_code:
        settings.group_code = f"{secrets.randbelow(10 ** 4):04d}"
    settings.save()
    return settings.network_pin


@web.middleware
async def local_guard(request, handler):
    """Only simbici's own page may use the server (netguard.py): the Host it was opened
    as, the Origin of state-changing requests and WebSockets, JSON bodies."""
    refused = netguard.check(request, request.app[CORE].lan)
    if refused is not None:
        status, text = refused
        log.warning("refused %s %s (Host %r, Origin %r): %s", request.method, request.path,
                    request.host, request.headers.get("Origin"), text)
        raise _refusal(status, text)
    return await handler(request)


def _refusal(status: int, text: str) -> web.HTTPException:
    return {421: web.HTTPMisdirectedRequest, 403: web.HTTPForbidden,
            415: web.HTTPUnsupportedMediaType}[status](text=text)


@web.middleware
async def network_auth(request, handler):
    if _is_local(request):
        return await handler(request)
    s = request.app[CORE].settings
    if not s.network_pin:
        raise web.HTTPForbidden(text="simbici only accepts other devices when started with `simbici serve --lan`")
    code = names.first(request.headers, groups.CODE_HEADER)
    if code is not None:
        # another rider's simbici: the group code opens the group socket and route copies, nothing else
        ip = request.remote or "?"
        stamp = _attempts().take(ip)      # counted now, before anything is awaited
        if stamp is None:
            raise web.HTTPTooManyRequests(text="too many wrong codes: wait five minutes")
        if not (s.group_code and hmac.compare_digest(code.strip().encode(), s.group_code.encode())):
            await asyncio.sleep(1)
            raise web.HTTPUnauthorized(text="wrong group code")
        _attempts().ok(ip, stamp)
        if request.path == "/api/group/ws" or (request.method == "GET" and re.fullmatch(r"/api/routes/[a-f0-9]{6,32}", request.path)):
            return await handler(request)
        raise web.HTTPForbidden(text="the group code only opens group rides")
    if request.path == "/login":
        msg = ""
        if request.method == "POST":
            ip = request.remote or "?"
            # count the attempt before reading the body: requests sent together can't all
            # pass the check while their bodies are still on the way
            stamp = _attempts().take(ip)
            if stamp is None:
                msg = "Too many wrong PINs: wait five minutes"
            else:
                pin = (await request.post()).get("pin", "")
                if hmac.compare_digest(str(pin).strip().encode(), s.network_pin.encode()):
                    _attempts().ok(ip, stamp)
                    resp = web.HTTPFound("/")
                    resp.set_cookie(AUTH_COOKIE, _auth_token(s), max_age=365 * 86400, httponly=True, samesite="Strict")
                    raise resp
                await asyncio.sleep(1)
                msg = "Wrong PIN"
        return web.Response(text=LOGIN_PAGE % msg, content_type="text/html")
    if hmac.compare_digest(names.first(request.cookies, AUTH_COOKIE, "").encode(), _auth_token(s).encode()):
        return await handler(request)
    if request.path == "/" and request.method == "GET":
        raise web.HTTPFound("/login")
    raise web.HTTPUnauthorized(text="sign in at /login")


MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}\.(glb|gltf|bin|png|jpe?g|webp|ktx2)$")


def model_file(name: str) -> Optional[Path]:
    """A file in ~/.simbici/models, by plain name only (no folders, no dot-dot, no links out)."""
    if not isinstance(name, str) or not MODEL_NAME.match(name) or ".." in name:
        return None
    folder = (config.home() / "models").resolve()
    try:
        p = (folder / name).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return p if p.parent == folder and p.is_file() else None


def lan_addresses() -> list[str]:
    """This computer's address(es) on the local network, for the tablet to open."""
    out = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))     # no packet is sent; picks the outgoing interface
            out.append(s.getsockname()[0])
    except OSError:
        pass
    return [a for a in out if not a.startswith("127.")]


def current_rider() -> str:
    return config.rider_name or "default"


@web.middleware
async def right_rider(request, handler):
    """Changes come from a page of the rider who is riding (riders.py): a screen left open by
    another one is told to load again. Nothing changes while the rider does."""
    if request.method not in netguard.SAFE_METHODS and request.path != "/api/riders":
        if request.headers.get(RIDER_HEADER, current_rider()) != current_rider():
            return api_error("rider_changed", "another rider is riding now: load the page again", 409)
        if request.app[CORE].switch_to is not None:
            return api_error("rider_switching", "changing rider: one moment", 503)
    return await handler(request)


@web.middleware
async def race_errors(request, handler):
    """A race server's answer (or our own race checks) as {"error"} with its status."""
    try:
        return await handler(request)
    except RaceError as e:
        if e.code:
            return api_error(e.code, e.message, e.status, **e.params)
        return web.json_response({"error": e.message}, status=e.status)


@web.middleware
async def no_stale_assets(request, handler):
    """The UI changes with every update: make browsers revalidate it instead of
    running a cached old world.js against a newer server. (Tiles keep their long cache.)"""
    resp = await handler(request)
    if request.path == "/" or request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S)
_PLAIN_HOST = re.compile(r"[A-Za-z0-9.-]+(:[0-9]+)?")


def page_csp(page: str, host: str, google: bool) -> str:
    """The main page's Content-Security-Policy: only simbici's own script files run, so text
    from outside (a rider's or a route's name) that ever got into the page as HTML could not
    run anything. Inline scripts are allowed by hash (the import map); inline styles freely.
    Photos come from Mapillary's servers (any https image). Google's hosts, and the eval its
    Maps script may use, are let in only for riders who set their own Street View key."""
    hashes = " ".join("'sha256-%s'" % base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()
                      for s in _INLINE_SCRIPT.findall(page))
    # Safari before 15.4 does not take 'self' to cover the page's own WebSocket
    ws = f" ws://{host} wss://{host}" if _PLAIN_HOST.fullmatch(host or "") else ""
    g = " https://*.googleapis.com https://*.gstatic.com https://*.google.com" if google else ""
    csp = {
        "default-src": "'self'",
        "script-src": f"'self' {hashes}" + (f" 'unsafe-eval' blob:{g}" if google else ""),
        "style-src": "'self' 'unsafe-inline'" + (" https://fonts.googleapis.com" if google else ""),
        "font-src": "'self' data:" + (" https://fonts.gstatic.com" if google else ""),
        "img-src": "'self' data: blob: https:",
        "connect-src": f"'self'{ws} data: blob: https://graph.mapillary.com{g}",
        "worker-src": "'self' blob:",
        "frame-src": "https://*.google.com" if google else "'none'",
        "object-src": "'none'",
        "base-uri": "'none'",
        "form-action": "'self'",
        "frame-ancestors": "'self'",
    }
    return "; ".join(f"{k} {v}" for k, v in csp.items())


def make_app(sim: bool = False, starter: bool = False) -> web.Application:
    core = App(sim=sim)
    app = web.Application(client_max_size=MAX_UPLOAD, middlewares=[local_guard, network_auth, right_rider, no_stale_assets, race_errors])
    app[CORE] = core
    r = app.router
    r.add_get("/", core.index)
    r.add_get("/static/index.html", core.index)      # not the bare file: the page comes with its policy
    r.add_get("/favicon.ico", core.favicon)
    r.add_get("/api/riders", core.list_riders)
    r.add_post("/api/riders", core.pick_rider)
    r.add_get("/api/models", core.list_models)
    r.add_get("/models/{name}", core.model)
    r.add_get("/api/routes", core.list_routes)
    r.add_post("/api/routes", core.upload_route)
    r.add_get("/api/routes/{id}", core.get_route)
    r.add_delete("/api/routes/{id}", core.delete_route)
    r.add_post("/api/routes/remove-copies", core.remove_route_copies)
    r.add_post("/api/routes/samples", core.api_add_samples)
    r.add_get("/api/routes/{id}/scenery", core.route_scenery)
    r.add_get("/api/routes/{id}/skyline", core.route_skyline)
    r.add_get("/api/routes/{id}/summits", core.route_summits)
    r.add_get("/api/routes/{id}/weather", core.route_weather)
    r.add_get("/api/routes/{id}/estimate", core.route_estimate)
    r.add_get("/api/workouts", core.list_workouts)
    r.add_post("/api/workouts", core.upload_workout)
    r.add_post("/api/workouts/import-zwift", core.import_zwift_workouts)
    r.add_get("/api/workouts/intervals", core.intervals_planned)
    r.add_post("/api/workouts/intervals/{event}", core.intervals_import)
    r.add_delete("/api/workouts/{id}", core.delete_workout)
    workout_editor.add_routes(r, core.workouts, lambda: core.settings.ftp_w)
    r.add_get("/api/settings", core.get_settings)
    r.add_put("/api/settings", core.put_settings)
    r.add_get("/api/activities", core.list_activities)
    r.add_get("/api/ghosts", core.list_ghosts)
    r.add_get("/api/pacers", core.pacer_options)
    r.add_post("/api/activities/{id}/upload", core.upload_activity)
    r.add_get("/api/strava", core.strava_status)
    r.add_get("/api/strava/connect", core.strava_connect)
    r.add_get("/api/strava/callback", core.strava_callback)
    r.add_delete("/api/strava", core.strava_disconnect)
    r.add_get("/api/activities/{id}.{ext}", core.get_activity)
    r.add_get("/api/activities/{id}", core.view_activity)
    r.add_delete("/api/activities/{id}", core.delete_activity)
    r.add_get("/api/tiles", core.tile_info)
    r.add_get("/tiles/{kind}/{z:\\d+}/{x:\\d+}/{y:\\d+}", core.tile)
    r.add_get("/api/surface/{z:\\d+}/{x:\\d+}/{y:\\d+}", core.surface_tile)
    r.add_get("/api/farbuildings/{x:\\d+}/{y:\\d+}", core.far_buildings_tile)
    r.add_get("/ws", core.ws)
    r.add_get("/api/group", core.group_status)
    r.add_post("/api/group/join", core.group_join)
    r.add_post("/api/group/online", core.group_online)
    r.add_post("/api/group/name", core.group_name)
    r.add_post("/api/group/route", core.group_route)
    r.add_post("/api/group/cheer", core.group_cheer)
    r.add_delete("/api/group", core.group_leave)
    r.add_get("/api/group/ws", core.group_ws)
    r.add_get("/api/race", core.race_status)
    r.add_get("/api/race/events", core.race_events)
    r.add_post("/api/race/events", core.race_create)
    r.add_get("/api/race/events/{id}", core.race_event)
    r.add_patch("/api/race/events/{id}", core.race_update)
    r.add_delete("/api/race/events/{id}", core.race_cancel)
    r.add_post("/api/race/events/{id}/signup", core.race_signup)
    r.add_delete("/api/race/events/{id}/signup", core.race_withdraw)
    r.add_post("/api/race/events/{id}/join", core.race_join)
    r.add_post("/api/race/events/{id}/spectate", core.race_spectate)
    r.add_post("/api/race/leave", core.race_leave)
    r.add_get("/api/race/events/{id}/live", core.race_live)
    r.add_get("/api/race/events/{id}/results", core.race_results)
    r.add_get("/api/race/invite/{code}", core.race_invite)
    r.add_post("/api/race/events/{id}/ban", core.race_ban)
    core.training = training_api.add_routes(r, core)     # optional training & progress
    core.motivation = motivation_api.add_routes(r, core)  # goals & achievements (motivation.py)
    core.progress_sync = progress_sync.ProgressSync(core)
    track_api.add_routes(r, core)                         # track mode (simbici/track/)
    r.add_get("/api/account", core.account_status)
    r.add_get("/api/account/uploads", core.ride_upload)
    r.add_post("/api/account/uploads", core.ride_upload)
    r.add_post("/api/account/profile", core.account_profile)
    r.add_get("/api/account/connect", core.account_connect)
    r.add_get("/api/account/callback", core.account_callback)
    r.add_delete("/api/account", core.account_sign_out)
    builder.register(r, core)      # route builder, link import, climb library (builder.py)
    core.companion = companions.register(app, core)    # phone companion (companion.py): its own LAN listener
    core.backup = backup_api.register(app, core)       # Settings → Backup & restore, weekly backups
    r.add_static("/static", WEB)

    async def lag_probe():   # debug aid: report event-loop stalls with the blocking stack
        import sys, threading, time, traceback
        loop = asyncio.get_running_loop()
        main_id, beat = threading.get_ident(), [time.monotonic()]

        def watch():
            dumped = False
            while True:
                time.sleep(0.5)
                late = time.monotonic() - beat[0]
                if late > 3 and not dumped:
                    dumped = True
                    stack = "".join(traceback.format_stack(sys._current_frames()[main_id]))
                    log.warning("event loop blocked %.1fs in:\n%s", late, stack)
                elif late < 1:
                    dumped = False
        threading.Thread(target=watch, daemon=True).start()
        while True:
            beat[0] = time.monotonic()
            await asyncio.sleep(0.5)

    async def on_start(app):
        core.progress_worker = asyncio.create_task(core.progress_sync.run())
        core.upload_worker = asyncio.create_task(core.ride_uploads.run())
        app[TICKER] = asyncio.create_task(core.ticker())
        if log.isEnabledFor(logging.DEBUG):
            app[PROBE] = asyncio.create_task(lag_probe())
        await core.autoconnect()
        # a fresh install starts with a few sample routes (simbici serve; SIMBICI_SAMPLES=0 skips it)
        if starter and sample_routes.first_run(config.home(), bool(core.routes.list())):
            core.seeding = asyncio.create_task(core.seed_samples())
        if not core.settings.race_server_url.strip():
            try:      # the in-process race server runs with the app (events start on time)
                await core.start_race_hub()
            except Exception as e:
                log.warning("the in-process race server did not start: %s", e or type(e).__name__)

    async def on_stop(app):
        core.progress_worker.cancel()
        core.upload_worker.cancel()
        await asyncio.gather(core.progress_worker, core.upload_worker, return_exceptions=True)
        app[TICKER].cancel()
        core.awake.stop()        # first: whatever fails below, the computer may sleep again
        # open pages would hold the server up for a minute (aiohttp waits for them to finish)
        await asyncio.gather(*(core._drop(ws) for ws in list(core.sockets)))
        if PROBE in app:
            app[PROBE].cancel()
        if core.link:
            await core.link.close()
        if core.session:
            await core.session.stop()        # (one that just reached its finish: waits for its save)
        for task in list(core._race_waits):
            task.cancel()
        if core.race_ctl is not None:
            await core.race_ctl.close()
        if core.race_hub is not None:
            await core.race_hub.close()
        await core.devices.close()

    app.on_startup.append(on_start)
    app.on_shutdown.append(on_stop)
    return app


def serve(host: str = "127.0.0.1", port: int = 8765, sim: bool = False, open_browser: bool = True,
          picked: bool = False) -> Optional[str]:
    """Run until stopped. Returns the local rider to start again as, when the page switched
    (riders.run). ``picked``: the rider was chosen already, so the page doesn't ask."""
    app = make_app(sim, starter=True)
    app[CORE].rider_picked, app[CORE].can_switch = picked, True
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '127.0.0.1', 'localhost') else host}:{port}/"
    print(f"simbici running at {url}  (Ctrl+C to quit)")
    if host not in ("127.0.0.1", "localhost", "::1"):
        core = app[CORE]
        pin = ensure_pin(core.settings)
        addrs = lan_addresses() if host in ("0.0.0.0", "::") else [host]
        core.lan, core.addresses, core.port = True, addrs, port
        for a in addrs or ["<this computer's IP address>"]:
            print(f"  on a tablet or another device: http://{a}:{port}/")
        print(f"  PIN: {pin}   (devices on your network need it once; change it with network_pin in settings.json)")
        print(f"  group rides: other riders join {(addrs or ['this address'])[0]}:{port} with code {core.settings.group_code}")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    # rides and settings are saved by on_stop; what else is still being answered (a scenery
    # download can take minutes) is not waited for beyond this
    web.run_app(app, host=host, port=port, print=None, shutdown_timeout=STOP_WAIT_S)
    return app[CORE].switch_to
