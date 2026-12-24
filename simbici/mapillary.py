"""Street furniture seen in Mapillary's street-level photos, for what OpenStreetMap doesn't map.

Mapillary detects objects in its photos (street lights, traffic lights, signs, utility poles,
hydrants, bins, benches, zebra crossings...) and places each one on the map by triangulating
it from the photos that see it ("map features", the graph API's /map_features). Many towns
have them where OpenStreetMap has no lamp or pole mapped. They come in boxes of about 400 m
along the route, need the rider's own Mapillary client token (the street-view setting's) and
are cached per route next to the OpenStreetMap scenery; a failed download is tried again later
and the scenery is served without them meanwhile.

Their positions are a few metres off (a triangulation from a moving camera), so near an object
of the same kind OpenStreetMap maps, Mapillary's is left out; the same traffic light seen from
the front and the side comes once. Data © Mapillary, CC BY-SA 4.0.
"""
from __future__ import annotations

import json
import logging
import math
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from .config import write_private

log = logging.getLogger("simbici.mapillary")

API = "https://graph.mapillary.com/map_features"
USER_AGENT = "simbici/0.1 (source-available indoor cycling; street furniture)"
VERSION = 3                 # of the cached file (2: one per thing, by how far apart such things stand;
                            # 3: no-entry and one-way signs)
BOX_DEG = 0.004             # a request's box: ~400 m (a busy town's box holds ~900 objects)
MAX_BOXES = 250             # a very long route: the rest go without
LIMIT = 2000                # objects a box answers at most
RETRY_FAILED_S = 600
TIMEOUT_S = 30
_failed: dict[str, float] = {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect isn't followed: urllib would send the token's header on to wherever it points."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _open(req: urllib.request.Request):
    return _OPENER.open(req, timeout=TIMEOUT_S)

# how far apart two detections of one kind are still the same thing (m). Mapillary places one
# thing a few metres differently from different photos (its utility poles in Berkeley: a median
# 9 m from the next, where the poles stand 30-45 m apart), so the radius is set by how far apart
# such things really stand
SAME = {"signals": 12.0, "lamp": 15.0, "pole": 20.0, "bin": 20.0, "hydrant": 30.0,
        "cabinet": 10.0, "bench": 8.0, "sign": 8.0, "warning": 10.0,
        "no_entry": 8.0, "one_way": 8.0, "one_way_left": 8.0}
SAME_DEFAULT = 4.0
_CELL = 40.0                # the grid of detections()'s search: over the largest SAME, with room
                            # for a long route's latitudes (one longitude scale for all)
# near an object of the same kind OpenStreetMap maps, Mapillary's is that one (m)
MAPPED = {"signals": 15.0}
MAPPED_DEFAULT = 10.0


def kind_of(value: str) -> Optional[str]:
    """The roadside kind (roadside.js OBJECT_KINDS) of a Mapillary object value; "crossing" for
    a zebra crossing; None for what isn't drawn (shop signs, manholes, the back of a sign...)."""
    v = value or ""
    if v == "object--street-light":
        return "lamp"
    if v.startswith("object--traffic-light--general"):
        return "signals"
    if v.startswith("regulatory--stop--"):
        return "stop"
    if v.startswith("regulatory--yield--"):
        return "give_way"
    if v.startswith("warning--"):
        return "warning"
    if v.startswith("regulatory--no-entry--"):
        return "no_entry"
    if v.startswith(("regulatory--one-way-left", "information--one-way-left")):
        return "one_way_left"
    if v.startswith(("regulatory--one-way-", "information--one-way-")):
        return "one_way"            # right, or straight on
    # a prohibition or an order (its red rim drawn); a sign only seen as "a sign" (a parking
    # plate, a direction sign...) isn't drawn as one
    if v.startswith("regulatory--") and not v.startswith(("regulatory--texts", "regulatory--parking")):
        return "sign"
    return {
        "object--bench": "bench",
        "object--support--utility-pole": "pole",
        "object--fire-hydrant": "hydrant",
        "object--trash-can": "bin",
        "object--junction-box": "cabinet",
        "marking--discrete--crosswalk-zebra": "crossing",
    }.get(v)


def _boxes(points: list, radius_m: float) -> list[tuple[int, int]]:
    """The BOX_DEG grid cells within radius_m of the route, in the order the route passes them."""
    seen, out = set(), []
    for p in points:
        lat, lon = p[0], p[1]
        dlat = radius_m / 111_320
        dlon = radius_m / (111_320 * max(0.1, math.cos(math.radians(lat))))
        for la in (lat - dlat, lat, lat + dlat):
            for lo in (lon - dlon, lon, lon + dlon):
                c = (math.floor(lo / BOX_DEG), math.floor(la / BOX_DEG))
                if c not in seen:
                    seen.add(c)
                    out.append(c)
    return out


def _get(cell: tuple[int, int], token: str) -> list:
    x, y = cell
    bbox = f"{x * BOX_DEG:.6f},{y * BOX_DEG:.6f},{(x + 1) * BOX_DEG:.6f},{(y + 1) * BOX_DEG:.6f}"
    q = urllib.parse.urlencode({"fields": "object_value,geometry", "bbox": bbox, "limit": LIMIT})
    # the token goes in a header, never in the URL (which may be logged)
    req = urllib.request.Request(f"{API}?{q}", headers={"Authorization": f"OAuth {token}", "User-Agent": USER_AGENT})
    with _open(req) as r:
        return json.loads(r.read()).get("data") or []


def detections(raw: list) -> list[list]:
    """[[kind, lat, lon], ...] of the objects drawn, one per thing (detections of one kind
    within SAME of each other: the first)."""
    out: list[list] = []
    grid: dict[tuple, list] = {}
    k: Optional[float] = None
    for f in raw:
        kind = kind_of(f.get("object_value", ""))
        g = f.get("geometry") or {}
        c = g.get("coordinates") if g.get("type") == "Point" else None
        if not kind or not c or len(c) < 2 or not all(isinstance(v, (int, float)) for v in c[:2]):
            continue
        lon, lat = float(c[0]), float(c[1])
        if not (math.isfinite(lon) and math.isfinite(lat)):
            continue
        same = SAME.get(kind, SAME_DEFAULT)
        # one scale for the whole route (a point's own would put neighbours in cells further apart)
        if k is None:
            k = math.cos(math.radians(lat)) * 111_320
        cx, cy = math.floor(lon * k / _CELL), math.floor(lat * 111_320 / _CELL)
        dup = False
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for o in grid.get((kind, cx + i, cy + j), ()):
                    if math.hypot((o[2] - lon) * k, (o[1] - lat) * 111_320) < same:
                        dup = True
        if dup:
            continue
        o = [kind, round(lat, 7), round(lon, 7)]
        grid.setdefault((kind, cx, cy), []).append(o)
        out.append(o)
    return out


def cache_path(cache_dir: Path, rid: str) -> Path:
    return cache_dir / "mapillary" / f"{rid}.json"


def fetch(route: dict, token: str, cache_dir: Path, radius_m: float) -> Optional[list]:
    """The route's detections (cached; blocking: run in a thread). None when they can't be had."""
    rid = route["id"]
    p = cache_path(cache_dir, rid)
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
        if got.get("version") == VERSION:
            return got["objects"]
    except (OSError, ValueError, KeyError):
        pass
    if not token or time.time() - _failed.get(rid, 0) < RETRY_FAILED_S:
        return None
    cells = _boxes(route["points"], radius_m)[:MAX_BOXES]
    try:
        with ThreadPoolExecutor(4) as pool:
            raw = [f for part in pool.map(lambda c: _get(c, token), cells) for f in part]
    except Exception as e:
        # the error only: never the request (its header holds the token)
        log.warning("no Mapillary street furniture for %s: %s", route.get("name", rid), type(e).__name__)
        _failed[rid] = time.time()
        return None
    objs = detections(raw)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_private(p, json.dumps({"version": VERSION, "objects": objs}, separators=(",", ":")))      # whole or not at all: riders share it
    log.info("Mapillary street furniture for %s: %d objects from %d boxes", route.get("name", rid), len(objs), len(cells))
    return objs


def merge(scenery: dict, objs: list, route: dict) -> int:
    """Add the detections by the road to the scenery's "objects" (and zebra crossings on it to
    its "crossings"), leaving out the ones OpenStreetMap already has. Returns how many came."""
    from .osm import CROSSING_GAP, MAX_ROADSIDE_OBJECTS, ROADSIDE_RADIUS, Frame, RouteIndex
    pts = route["points"]
    frame = Frame(pts[0][0], pts[0][1])
    idx = RouteIndex(pts, frame)
    objects = scenery.setdefault("objects", [])
    mapped: dict[str, list] = {}
    for o in objects:
        if isinstance(o, list) and len(o) >= 3:
            mapped.setdefault(o[0], []).append(frame.xy(o[1], o[2]))
    crossings = list(scenery.get("crossings") or [])
    seen: list[float] = []      # zebra crossings on the road, by distance along it
    n = 0
    for kind, lat, lon in objs:
        x, y = frame.xy(lat, lon)
        near = idx.nearest(x, y, ROADSIDE_RADIUS)
        if near is None:
            continue
        if kind == "crossing":
            if abs(near[1]) < 6:
                seen.append(near[0])
            continue
        r = MAPPED.get(kind, MAPPED_DEFAULT)
        if any(math.hypot(x - mx, y - my) < r for mx, my in mapped.get(kind, ())):
            continue
        if len(objects) >= MAX_ROADSIDE_OBJECTS:
            continue                # (the crossings still come)
        objects.append([kind, lat, lon, 1 if near[1] > 0 else -1])
        n += 1
    # one crossing seen from photo to photo lands a few metres apart each time: a run of them
    # less than CROSSING_RUN apart is one, at its middle; none within CROSSING_GAP of one mapped
    mapped_c = list(crossings)
    for run in _runs(sorted(seen), CROSSING_RUN):
        c = (run[0] + run[-1]) / 2
        if all(abs(c - m) > CROSSING_GAP for m in mapped_c):
            crossings.append(round(c, 1))
            n += 1
    scenery["crossings"] = sorted(crossings)
    return n


CROSSING_RUN = 8.0


def _runs(ds: list, gap: float) -> list:
    """Sorted numbers in runs whose neighbours are under ``gap`` apart."""
    out: list = []
    for d in ds:
        if out and d - out[-1][-1] < gap:
            out[-1].append(d)
        else:
            out.append([d])
    return out


def with_furniture(route: dict, scenery: Optional[dict], token: str, cache_dir: Path) -> Optional[dict]:
    """The scenery with Mapillary's street furniture added (scenery["mapillary"]: how many, for
    the credit). Offline, without a token or when Mapillary can't be read, the scenery as it is."""
    if not scenery or not token:
        return scenery
    from .osm import ROADSIDE_RADIUS
    try:
        objs = fetch(route, token, cache_dir, ROADSIDE_RADIUS)
        n = merge(scenery, objs, route) if objs else 0
        if n:
            scenery["mapillary"] = n
    except Exception as e:          # never lose the scenery over the furniture
        log.warning("Mapillary street furniture not added: %s", type(e).__name__)
    return scenery
