"""The names of a route's climbs, from the mountain passes and peaks at their tops.

A climb found on the profile (segments.find_climbs) is called "Climb 3" until a named pass
(``mountain_pass=yes``, ``natural=saddle``) or peak (``natural=peak|volcano``) in OpenStreetMap
stands within ``NEAR_M`` of its top; then it takes that name ("Ebbetts Pass"). Passes win over
peaks a little further off (the road crosses a pass; a peak beside the road is only near it).
Downloaded once per route from Overpass (one small query around the tops) and cached.
"""
from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path
from typing import Optional

from . import osm
from .config import write_private

log = logging.getLogger("simbici.summits")

VERSION = 1
NEAR_M = 600.0               # how far from a climb's top a pass or peak may stand
PEAK_PENALTY_M = 250.0       # a peak counts as this much further away than a pass
RETRY_FAILED_S = 600.0
_failed: dict[str, float] = {}


def tops(points: list, climbs: list) -> list[tuple[str, float, float]]:
    """(climb id, lat, lon) of each climb's top: the route point nearest its end."""
    out = []
    for c in climbs:
        p = min(points, key=lambda q: abs(q[3] - c["end_m"]))
        out.append((c["id"], p[0], p[1]))
    return out


def query_text(top_points: list) -> str:
    near = "".join(f"node[mountain_pass=yes][name](around:{NEAR_M:.0f},{la:.6f},{lo:.6f});"
                   f"node[natural~\"^(saddle|peak|volcano)$\"][name](around:{NEAR_M:.0f},{la:.6f},{lo:.6f});"
                   for _, la, lo in top_points)
    return f"[out:json][timeout:60];({near});out body;"


def _metres(la1, lo1, la2, lo2) -> float:
    k = math.cos(math.radians((la1 + la2) / 2))
    return math.hypot((la2 - la1) * 111320.0, (lo2 - lo1) * 111320.0 * k)


def build(elements: list, top_points: list) -> dict:
    """{"names": {climb id: name}} for the climbs with a named pass or peak by their top."""
    names = {}
    for cid, la, lo in top_points:
        best, best_score = None, NEAR_M + PEAK_PENALTY_M
        for e in elements:
            t = e.get("tags") or {}
            name = (t.get("name") or "").strip()
            if e.get("type") != "node" or not name or "lat" not in e:
                continue
            is_pass = t.get("mountain_pass") == "yes" or t.get("natural") == "saddle"
            if not is_pass and t.get("natural") not in ("peak", "volcano"):
                continue
            d = _metres(la, lo, e["lat"], e["lon"])
            if d > NEAR_M:
                continue
            score = d + (0.0 if is_pass else PEAK_PENALTY_M)
            if score < best_score:
                best, best_score = (name[:1].upper() + name[1:])[:60], score    # "coll de …" -> "Coll de …"
        if best:
            names[cid] = best
    return {"names": names}


def cache_path(cache_dir: Path, rid: str) -> Path:
    return cache_dir / "summits" / f"v{VERSION}" / f"{rid}.json"


def fetch(route: dict, climbs: list, cache_dir: Path, urls: list[str] = osm.OVERPASS) -> Optional[dict]:
    """The route's climb names, downloaded the first time (blocking: run in a thread);
    {"names": {}} with no climbs; None when Overpass can't be read now."""
    rid = route["id"]
    p = cache_path(cache_dir, rid)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if not climbs or not route.get("points"):
        return {"names": {}}
    if time.time() - _failed.get(rid, 0) < RETRY_FAILED_S:
        return None
    top_points = tops(route["points"], climbs)
    try:
        data = build(osm.overpass(query_text(top_points), urls).get("elements", []), top_points)
    except Exception as e:
        log.info("no climb names for %s: %s", route.get("name", rid), e)
        _failed[rid] = time.time()
        return None
    p.parent.mkdir(parents=True, exist_ok=True)
    write_private(p, json.dumps(data, separators=(",", ":")))
    log.info("climb names for %s: %s", route.get("name", rid), ", ".join(data["names"].values()) or "none")
    return data
