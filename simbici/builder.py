"""The route builder, link import and the famous-climb library: HTTP endpoints.

Everything ends in the same import as an uploaded GPX file (``App.import_route``): a drawn
route, a climb from the library and a fetched link are written as GPX and go through the
same resampling, terrain elevation, smoothing and place lookup, so they ride the same in
3D and get a route fingerprint like any other route.

  POST /api/builder/leg       {"from": [lat, lon], "to": [lat, lon], "mode": "road"|"straight"}
  POST /api/builder/preview   {"track": [[lat, lon], ...]}  distance, climbing, elevation profile
  POST /api/builder/save      {"name", "track", "waypoints"}
  POST /api/routes/link       {"url", "name"}
  GET  /api/builder/info      map layers (through the tile cache) and attributions
  GET  /api/climbs            the library, with the route id of climbs already added
  POST /api/climbs/{id}       add a climb (routed on demand, cached)
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import aiohttp
from aiohttp import web

from . import climbs as library
from . import config
from . import upload as uploads
from .geo import haversine
from .i18n import api_error, error_response
from .linkimport import Fetcher, LinkError, fetch_track
from .route import RouteError, build_route
from .routing import BadPoint, Router, RoutingError, check_point, track_gpx
from .tiles import BING_SOURCE, DemSampler

log = logging.getLogger("simbici.builder")

MAX_TRACK_POINTS = 200_000
MAX_TRACK_KM = 1000
MAX_WAYPOINTS = 500
PREVIEW_POINTS = 1500       # the elevation profile the builder draws (the route itself keeps 10 m)
# A road map for drawing routes (the 3D view's aerial imagery is the other layer). Esri's
# World Topographic Map has the same terms as its World Imagery: free with attribution.
TOPO_SOURCE = {
    "url_fn": lambda z, x, y: f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
    "ext": "jpg",
    "max_zoom": 18,
    "attribution": "Map: Esri, HERE, Garmin, FAO, NOAA, USGS, © OpenStreetMap contributors, and the GIS User Community",
}
CLIMB_ID = re.compile(r'"climb_id":"([a-z0-9-]+)"')


def clean_track(raw) -> list[tuple[float, float]]:
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_TRACK_POINTS:
        raise RoutingError("a route needs at least two points", "route_two_points")
    pts = [check_point(p) for p in raw]
    km = sum(haversine(*a, *b) for a, b in zip(pts, pts[1:])) / 1000
    if km > MAX_TRACK_KM:
        raise RoutingError(f"routes longer than {MAX_TRACK_KM} km aren't supported", "route_too_long", km=MAX_TRACK_KM)
    if km < 0.05:
        raise RoutingError("the route is too short", "route_too_short")
    return pts


def clean_waypoints(raw) -> list[list]:
    out = []
    for w in (raw if isinstance(raw, list) else [])[:MAX_WAYPOINTS]:
        try:
            lat, lon = check_point(w)
        except RoutingError:
            continue
        mode = w[2] if len(w) > 2 and w[2] in ("road", "straight") else "road"
        out.append([round(lat, 6), round(lon, 6), mode])
    return out


def preview(track, sampler, elevation_source: str = "auto") -> dict:
    """The numbers the saved route will have: the same processing as an import, then thinned."""
    r = build_route(track_gpx(track), "preview", elevation_source, sampler)
    pts = r["points"]
    step = max(1, math.ceil(len(pts) / PREVIEW_POINTS))
    thin = pts[::step]
    if thin[-1] is not pts[-1]:
        thin.append(pts[-1])
    return {"distance_m": r["distance_m"], "ascent_m": r["ascent_m"], "has_elevation": r["ele_dem"] is not None,
            "points": thin}


class Builder:
    def __init__(self, core):
        self.core = core
        s = core.settings
        self.router = Router(config.own_cache_dir(), lambda: (s.routing_url, s.routing_profile))
        self.fetcher = Fetcher()
        self._climb_locks: dict[str, asyncio.Lock] = {}

    # ---------------------------------------------------------------- helpers --
    @staticmethod
    async def _json(request) -> dict:
        try:
            d = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="expected JSON")
        if not isinstance(d, dict):
            raise web.HTTPBadRequest(text="expected a JSON object")
        return d

    @staticmethod
    def _meta(r: dict) -> dict:
        return {k: r[k] for k in ("id", "name", "distance_m", "ascent_m")}

    def _import(self, gpx: bytes, name: str, fallback: str, extra: dict) -> dict:
        """App.import_route (the GPX upload's import), plus where the route came from."""
        route = self.core.import_route(gpx, name, fallback)
        if extra:
            route.update(extra)
            self.core.routes.save(route, keep_time=True)
        return route

    # ------------------------------------------------------------------ builder --
    async def info(self, request):
        """The builder map's layers: the road map, then the aerial imagery the 3D view uses."""
        kind = self.core.imagery_kind()
        img = BING_SOURCE if kind == "bing" else self.core.tiles.source("imagery") or {}
        layers = [{"kind": "topo", "name": "Map", "max_zoom": TOPO_SOURCE["max_zoom"], "attribution": TOPO_SOURCE["attribution"]},
                  {"kind": kind, "name": "Satellite", "max_zoom": int(img.get("max_zoom", 18)),
                   "attribution": img.get("attribution", "")}]
        # whose map view the browser keeps (the riders of one computer share its storage)
        return web.json_response({"layers": layers, "rider": config.rider_name})

    async def leg(self, request):
        d = await self._json(request)
        mode = "straight" if d.get("mode") == "straight" else "road"
        try:
            return web.json_response(await asyncio.to_thread(self.router.leg, d.get("from"), d.get("to"), mode))
        except RoutingError as e:
            return error_response(e, 400 if isinstance(e, BadPoint) else 502)

    async def preview(self, request):
        d = await self._json(request)
        try:
            track = clean_track(d.get("track"))
            out = await asyncio.to_thread(preview, track, DemSampler(self.core.tiles), self.core.settings.elevation_source)
        except (RoutingError, RouteError) as e:
            return error_response(e, 400)
        return web.json_response(out)

    async def save(self, request):
        d = await self._json(request)
        name = str(d.get("name") or "").strip()[:120]
        try:
            track = clean_track(d.get("track"))
            extra = {"built": {"waypoints": clean_waypoints(d.get("waypoints"))}}
            route = await asyncio.to_thread(self._import, track_gpx(track, name).encode(), name, "Built route", extra)
        except (RoutingError, RouteError) as e:
            return error_response(e, 400)
        return web.json_response(self._meta(route))

    # --------------------------------------------------------------------- link --
    async def _strava_token(self) -> str:
        async with aiohttp.ClientSession(timeout=uploads.TIMEOUT, headers={"User-Agent": uploads.USER_AGENT}) as http:
            try:
                return await uploads._strava_access(http, self.core.settings)
            except uploads.UploadError as e:
                raise LinkError(str(e)) from None

    async def import_link(self, request):
        d = await self._json(request)
        url = str(d.get("url") or "").strip()
        name = str(d.get("name") or "").strip()[:120]
        if not url:
            return api_error("link_missing", "paste a link first", 400)
        token = self._strava_token if uploads.strava_token() else None
        try:
            data, fallback = await fetch_track(url, self.fetcher, token)
            kind = url.split("//", 1)[-1].split("/", 1)[0].lower()
            route = await asyncio.to_thread(self._import, data, name, fallback, {"source": {"kind": "link", "site": kind[:80]}})
        except LinkError as e:
            return error_response(e, 400)
        except RouteError as e:
            return api_error("link_file_bad", f"the link's file: {e}", 400, detail=str(e))
        return web.json_response(self._meta(route))

    # ------------------------------------------------------------------- climbs --
    def _added_climbs(self) -> dict[str, str]:
        """climb id -> route id, for the climbs already in the rider's routes."""
        out = {}
        for p in self.core.routes.dir.glob("*.json"):
            try:
                m = CLIMB_ID.search(p.read_text(encoding="utf-8"))
            except OSError:
                continue
            if m:
                out[m.group(1)] = p.stem
        return out

    async def list_climbs(self, request):
        added = await asyncio.to_thread(self._added_climbs)
        return web.json_response([library.public(c) | {"route_id": added.get(c["id"])} for c in library.load()])

    async def add_climb(self, request):
        cid = request.match_info["id"]
        try:
            c = library.get(cid)
        except KeyError:
            raise web.HTTPNotFound()
        lock = self._climb_locks.setdefault(cid, asyncio.Lock())
        async with lock:            # two clicks: one route
            rid = (await asyncio.to_thread(self._added_climbs)).get(cid)
            if rid:
                try:
                    return web.json_response(self._meta(self.core.routes.get(rid)))
                except KeyError:
                    pass
            try:
                track = await asyncio.to_thread(self.router.path, library.waypoints(c), "road")
                name = f"{c['name']} ({c['from']})"
                route = await asyncio.to_thread(self._import, track_gpx(track, name).encode(), name, "",
                                                {"climb_id": cid})
            except RoutingError as e:
                return api_error("climb_needs_routing", f"{e} (adding climbs needs the routing service, so a connection)",
                                 502, detail=str(e))
        return web.json_response(self._meta(route))


def register(router: web.UrlDispatcher, core) -> Builder:
    b = Builder(core)
    core.tiles.extra.setdefault("topo", TOPO_SOURCE)
    router.add_get("/api/builder/info", b.info)
    router.add_post("/api/builder/leg", b.leg)
    router.add_post("/api/builder/preview", b.preview)
    router.add_post("/api/builder/save", b.save)
    router.add_post("/api/routes/link", b.import_link)
    router.add_get("/api/climbs", b.list_climbs)
    router.add_post("/api/climbs/{id:[a-z0-9-]+}", b.add_climb)
    return b
