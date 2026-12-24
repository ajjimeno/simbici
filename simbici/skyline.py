"""The skyline: tall buildings (OpenStreetMap: 60 m and up, or 20 storeys) within SKYLINE_KM of
a route, so a city's towers stand on the horizon (Melbourne's from Beach Road, Benidorm's from
the coast road): footprints simplified to a few corners, with their height and the ground under
them. One Overpass query per route, cached; the route's scenery doesn't wait for it.

    {"version": 1, "towers": [[height m, ground m or null, [[lat, lon], ...]], ...]}
"""
from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path
from typing import Callable, Optional

from . import osm
from .config import write_private

log = logging.getLogger("simbici.skyline")

VERSION = 1
SKYLINE_KM = 25
MIN_HEIGHT = 60.0
MIN_LEVELS = 20
MAX_TOWERS = 3000
MAX_CORNERS = 10
RETRY_FAILED_S = 1800
_failed: dict[str, float] = {}

# 60-999 m (and decimals, a unit), or 20-199 storeys: regexes Overpass can filter on
_TALL = r'^([6-9][0-9]|[1-9][0-9][0-9])(\.[0-9]+)?( ?m)?$'
_STOREYS = r'^([2-9][0-9]|1[0-9][0-9])$'


def bbox(points: list, km: float = SKYLINE_KM) -> tuple[float, float, float, float]:
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    dlat = km / 111.32
    dlon = km / (111.32 * max(0.1, math.cos(math.radians(sum(lats) / len(lats)))))
    return min(lats) - dlat, min(lons) - dlon, max(lats) + dlat, max(lons) + dlon


def query_text(points: list) -> str:
    s, w, n, e = bbox(points)
    b = f"({s:.5f},{w:.5f},{n:.5f},{e:.5f})"
    return (f"[out:json][timeout:120];("
            f"way[building][height~\"{_TALL}\"]{b};"
            f"way[\"building:part\"][height~\"{_TALL}\"]{b};"
            f"way[building][\"building:levels\"~\"{_STOREYS}\"]{b};"
            f");out tags geom;")


def _corners(ring: list, n: int = MAX_CORNERS) -> list:
    """At most n corners: the ones that change the outline most go last."""
    r = [p for i, p in enumerate(ring) if i == 0 or p != ring[i - 1]]
    if len(r) > 1 and r[0] == r[-1]:
        r = r[:-1]
    while len(r) > max(3, n):
        best, bi = None, 0
        for i in range(len(r)):
            a, b, c = r[i - 1], r[i], r[(i + 1) % len(r)]
            t = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
            if best is None or t < best:
                best, bi = t, i
        r.pop(bi)
    return r


def build(raw: dict, dem: Optional[Callable] = None) -> dict:
    towers = []
    for e in raw.get("elements", []):
        if e.get("type") != "way" or not e.get("geometry"):
            continue
        t = e.get("tags", {})
        h = osm._num(t.get("height"))
        if h is None:
            lv = osm._num(t.get("building:levels"))
            h = lv * 3.2 + 2 if lv else None
        if h is None or not (MIN_HEIGHT <= h <= 900):
            continue
        mh = osm._num(t.get("min_height")) or 0
        ring = [[round(g["lat"], 6), round(g["lon"], 6)] for g in e["geometry"] if g]
        ring = _corners(ring)
        if len(ring) < 3:
            continue
        towers.append([round(h, 1), round(mh, 1), ring])
    # the tallest first; parts and their building over the same ground: both kept (a podium
    # and its tower), only one of exact duplicates
    seen, out = set(), []
    for tw in sorted(towers, key=lambda x: -x[0]):
        key = (tw[0], tuple(tw[2][0]))
        if key in seen:
            continue
        seen.add(key)
        out.append(tw)
        if len(out) >= MAX_TOWERS:
            break
    grounds = [None] * len(out)
    if dem is not None and out:
        try:
            hs = dem([tw[2][0][0] for tw in out], [tw[2][0][1] for tw in out])
            grounds = [round(h, 1) if h is not None else None for h in hs]
        except Exception as e:
            log.info("skyline ground heights: %s", e)
    return {"version": VERSION, "towers": [[h, g, ring] + ([mh] if mh else []) for (h, mh, ring), g in zip(out, grounds)]}


def cache_path(cache_dir: Path, rid: str) -> Path:
    return cache_dir / "skyline" / f"v{VERSION}" / f"{rid}.json"


def fetch(route: dict, cache_dir: Path, dem: Optional[Callable] = None, urls: list[str] = osm.OVERPASS) -> Optional[dict]:
    """The route's skyline, downloaded the first time (blocking: run in a thread); None when
    Overpass can't be read now."""
    rid = route["id"]
    p = cache_path(cache_dir, rid)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if time.time() - _failed.get(rid, 0) < RETRY_FAILED_S or not route.get("points"):
        return None
    try:
        data = build(osm.overpass(query_text(route["points"]), urls), dem)
    except Exception as e:
        log.info("no skyline for %s: %s", route.get("name", rid), e)
        _failed[rid] = time.time()
        return None
    p.parent.mkdir(parents=True, exist_ok=True)
    write_private(p, json.dumps(data, separators=(",", ":")))
    log.info("skyline for %s: %d towers", route.get("name", rid), len(data["towers"]))
    return data
