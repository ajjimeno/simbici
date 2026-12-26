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

URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&elevation={ele}"
       "&current=cloud_cover,visibility,precipitation,weather_code,snow_depth,wind_speed_10m,wind_direction_10m"
       "&wind_speed_unit=ms"
       "&daily=snowfall_sum&past_days=2&forecast_days=1&timezone=GMT")
KEEP_S = 1800
_cache: dict[tuple, tuple[float, Optional[dict]]] = {}


def parse(data) -> Optional[dict]:
    """Open-Meteo's answer -> {"cloud": 0..1, "visibility": m, "rain": mm/h, "code": WMO code,
    "wind": m/s at 10 m, "wind_from": degrees from north the wind blows from,
    "snow": [[elevation m, snow depth m, fresh snow cm (two days and today)], ...]}. A list of answers (the start, then the route's
    top): the weather is the start's, the snow each one's at its own height."""
    places = data if isinstance(data, list) else [data]
    snow = []
    for p in places:
        c = (p or {}).get("current") or {}
        if isinstance(c.get("snow_depth"), (int, float)) and isinstance((p or {}).get("elevation"), (int, float)):
            # the snow that fell over the last two days and today (cm): what the trees still carry
            daily = ((p or {}).get("daily") or {}).get("snowfall_sum") or []
            fresh = sum(float(x) for x in daily if isinstance(x, (int, float)))
            snow.append([float(p["elevation"]), max(0.0, float(c["snow_depth"])), round(fresh, 1)])
    data = places[0] if places else {}
    cur = (data or {}).get("current") or {}
    cloud = cur.get("cloud_cover")
    if not isinstance(cloud, (int, float)):
        return None
    vis = cur.get("visibility")
    rain = cur.get("precipitation")
    code = cur.get("weather_code")
    ws, wd = cur.get("wind_speed_10m"), cur.get("wind_direction_10m")
    num = lambda x: isinstance(x, (int, float))
    return {"cloud": max(0.0, min(1.0, cloud / 100.0)),
            "visibility": float(vis) if isinstance(vis, (int, float)) and vis > 0 else None,
            "rain": float(rain) if isinstance(rain, (int, float)) and rain > 0 else 0.0,
            "code": int(code) if isinstance(code, (int, float)) else None,
            "wind": max(0.0, float(ws)) if num(ws) else 0.0,
            "wind_from": float(wd) % 360.0 if num(wd) else 0.0,
            "snow": snow}


def place(lat: float, lon: float) -> tuple[float, float]:
    """The rounded position that goes out (and keys the cache)."""
    return round(lat, 1), round(lon, 1)


def fetch(lat: float, lon: float, ele: Optional[float] = None, top: Optional[tuple] = None,
          opener=urllib.request.urlopen, now=time.monotonic) -> Optional[dict]:
    """The weather at (lat, lon), and the snow there at ``ele`` and at ``top`` (lat, lon, ele: the
    route's highest point) when given."""
    pts = [(*place(lat, lon), round(ele) if isinstance(ele, (int, float)) else "nan")]
    if top and isinstance(top[2], (int, float)):
        pts.append((*place(top[0], top[1]), round(top[2])))
    key = tuple(pts)
    hit = _cache.get(key)
    if hit and now() - hit[0] < KEEP_S:
        return hit[1]
    try:
        url = URL.format(lat=",".join(f"{p[0]:.1f}" for p in pts), lon=",".join(f"{p[1]:.1f}" for p in pts),
                         ele=",".join(str(p[2]) for p in pts))
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with opener(req, timeout=8) as r:
            out = parse(json.loads(r.read().decode("utf-8")))
    except Exception as e:      # offline, slow, a changed answer: no weather, the fair-weather sky
        log.info("weather: %s", e)
        out = None
    _cache[key] = (now(), out)
    return out
