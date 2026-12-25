"""The weather at a route's place now, from Open-Meteo (free, no key; open-meteo.com): how much
of the sky is cloud, how far one sees, whether it rains. The 3D world takes its clouds, its
light and its haze from it (world.js setWeather).

Only the start's position goes out, rounded to 0.1° (about 10 km), so the request says the
region and not where a rider's route begins. One request per place every 30 minutes; nothing
when it can't be read (the world keeps its fair-weather sky)."""
from __future__ import annotations

import json
import logging
import time
import urllib.request
from typing import Optional

from .osm import USER_AGENT

log = logging.getLogger(__name__)

URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat:.1f}&longitude={lon:.1f}"
       "&current=cloud_cover,visibility,precipitation,weather_code&timezone=GMT")
KEEP_S = 1800
_cache: dict[tuple, tuple[float, Optional[dict]]] = {}


def parse(data: dict) -> Optional[dict]:
    """Open-Meteo's answer -> {"cloud": 0..1, "visibility": m, "rain": mm/h, "code": WMO code}."""
    cur = (data or {}).get("current") or {}
    cloud = cur.get("cloud_cover")
    if not isinstance(cloud, (int, float)):
        return None
    vis = cur.get("visibility")
    rain = cur.get("precipitation")
    code = cur.get("weather_code")
    return {"cloud": max(0.0, min(1.0, cloud / 100.0)),
            "visibility": float(vis) if isinstance(vis, (int, float)) and vis > 0 else None,
            "rain": float(rain) if isinstance(rain, (int, float)) and rain > 0 else 0.0,
            "code": int(code) if isinstance(code, (int, float)) else None}


def place(lat: float, lon: float) -> tuple[float, float]:
    """The rounded position that goes out (and keys the cache)."""
    return round(lat, 1), round(lon, 1)


def fetch(lat: float, lon: float, opener=urllib.request.urlopen, now=time.monotonic) -> Optional[dict]:
    key = place(lat, lon)
    hit = _cache.get(key)
    if hit and now() - hit[0] < KEEP_S:
        return hit[1]
    try:
        req = urllib.request.Request(URL.format(lat=key[0], lon=key[1]), headers={"User-Agent": USER_AGENT})
        with opener(req, timeout=8) as r:
            out = parse(json.loads(r.read().decode("utf-8")))
    except Exception as e:      # offline, slow, a changed answer: no weather, the fair-weather sky
        log.info("weather: %s", e)
        out = None
    _cache[key] = (now(), out)
    return out
