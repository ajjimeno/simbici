"""Route import (GPX / TCX), resampling, elevation smoothing and grade lookup.

A route is stored as JSON with points resampled every ``STEP_M`` metres:
``{"id", "name", "distance_m", "ascent_m", "loop", "points": [[lat, lon, ele, dist], ...],
   "ele_gpx": [...]|None, "ele_dem": [...]|None, "place": {"country", "region"}}``
(``place`` is added by :mod:`simbici.places`).
``ele`` is the elevation actually used for riding (picked from GPX/DEM by
the ``elevation_source`` setting); ``ele_dem`` is the elevation model's, smoothed the same way.
The 3D road is drawn on the model's ground itself, only a little smoothed (``ground_along``,
sent with the scenery), so it sits on the terrain mesh.

Two simbicis ride the same road when their routes have the same ``route_fingerprint``
(races and group rides check it; docs/racing.md, "Same road for everyone").
"""
from __future__ import annotations

import bisect
import calendar
import hashlib
import json
import math
import os
import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import names
from .geo import haversine
from .i18n import CodedError

STEP_M = 10.0
GRADE_WINDOW_M = 60.0   # grade is measured over this distance (smooths DEM/GPS noise)
MAX_GRADE = 30.0
# How a ride is derived from stored points at load time (Route: grades over GRADE_WINDOW_M,
# clamped to MAX_GRADE, linear interpolation in ``at``). Bump it whenever that changes in a
# way that makes the same stored points ride differently: route fingerprints then change,
# so simbicis that would ride a route differently never count as "the same road".
ROUTE_FORMAT = 1
ROUTE_HASH = re.compile(r"^sha256:[0-9a-f]{64}$")


class RouteError(CodedError, ValueError):
    pass


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_track(data: bytes | str) -> tuple[str, list[tuple[float, float, Optional[float]]]]:
    """Parse GPX (trk/rte/wpt), TCX or a FIT activity into (name, [(lat, lon, ele|None), ...])."""
    name, pts, _ = parse_timed_track(data)
    return name, pts


def parse_timed_track(data: bytes | str) -> tuple[str, list[tuple[float, float, Optional[float]]], list[Optional[float]]]:
    """parse_track, plus when each point was recorded (seconds since 1970, None where the
    file has no time): a recorded ride's file can be raced as a ghost (ghost.from_import)."""
    if isinstance(data, (bytes, bytearray, memoryview)):  # aiohttp uploads are bytearray
        data = bytes(data)
        if len(data) >= 12 and data[8:12] == b".FIT":
            return _parse_fit(data)
        data = data.decode("utf-8", errors="replace")
    data = data.lstrip("﻿").strip()
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise RouteError(f"Not a valid GPX/TCX file: {e}", "route_file_invalid", detail=str(e)) from None

    name = ""
    pts: list[tuple[float, float, Optional[float]]] = []
    times: list[Optional[float]] = []
    kind = _local(root.tag).lower()

    if kind == "gpx":
        # Prefer track points, then route points, then waypoints.
        for wanted in ("trkpt", "rtept", "wpt"):
            for el in root.iter():
                if _local(el.tag) == wanted:
                    lat, lon = _num(el.get("lat")), _num(el.get("lon"))
                    if lat is None or lon is None:
                        continue
                    ele = when = None
                    for ch in el:
                        if _local(ch.tag) == "ele":
                            ele = _num(ch.text)
                        elif _local(ch.tag) == "time":
                            when = parse_time(ch.text)
                    pts.append((lat, lon, ele))
                    times.append(when)
            if len(pts) >= 2:
                break
            pts, times = [], []
        for el in root.iter():
            if _local(el.tag) == "name" and el.text and el.text.strip():
                name = el.text.strip()
                break
    elif kind == "trainingcenterdatabase":
        for el in root.iter():
            if _local(el.tag) != "Trackpoint":
                continue
            lat = lon = ele = when = None
            for ch in el.iter():
                t = _local(ch.tag)
                if t == "Time":
                    when = parse_time(ch.text)
                elif t == "LatitudeDegrees":
                    lat = _num(ch.text)
                elif t == "LongitudeDegrees":
                    lon = _num(ch.text)
                elif t == "AltitudeMeters":
                    ele = _num(ch.text)      # empty or junk: no elevation for this point
            if lat is not None and lon is not None:
                pts.append((lat, lon, ele))
                times.append(when)
        for el in root.iter():
            if _local(el.tag) in ("Name", "Id") and el.text and el.text.strip():
                name = el.text.strip()
                break
    else:
        raise RouteError(f"Unsupported file type <{kind}>; use GPX or TCX", "route_file_type", kind=kind)

    if len(pts) < 2:
        raise RouteError("The file has fewer than two track points", "route_few_points")
    return name, pts, times


_ISO_TIME = re.compile(r"^\s*(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d(?:\.\d+)?)\s*(Z|[+-]\d\d:?\d\d)?\s*$", re.I)


def parse_time(text) -> Optional[float]:
    """An ISO 8601 time as GPX and TCX write it ("2024-07-14T10:02:03Z", with fractions or
    an offset) in seconds since 1970; None if it isn't one. No offset: taken as UTC."""
    m = _ISO_TIME.match(str(text or ""))
    if not m:
        return None
    y, mo, d, h, mi = (int(m.group(i)) for i in range(1, 6))
    try:
        t = calendar.timegm((y, mo, d, h, mi, 0, 0, 0, 0)) + float(m.group(6))
    except (ValueError, OverflowError):
        return None
    z = (m.group(7) or "Z").upper()
    if z != "Z":
        sign = -1 if z[0] == "-" else 1
        hh, mm = int(z[1:3]), int(z[-2:])
        t -= sign * (hh * 3600 + mm * 60)
    return t


FIT_EPOCH = 631065600            # 1989-12-31T00:00:00Z, where FIT timestamps count from
FIT_RECORDS_MAX = 300_000        # a whole day at one record a second, with room to spare
_SEMICIRCLE = 180.0 / 2 ** 31


def _parse_fit(data: bytes) -> tuple[str, list, list]:
    """The recorded track of a FIT activity (or course): its ``record`` messages."""
    from .workout import WorkoutError
    from .workout_formats import fit_messages
    pts, times = [], []
    last_ts = None
    try:
        for gnum, m in fit_messages(data, max_messages=FIT_RECORDS_MAX):
            ts = m.get(253)
            if ts is None and "time_offset" in m and last_ts is not None:
                off = m["time_offset"]          # compressed timestamp: the low 5 bits
                ts = (last_ts & ~0x1F) + off + (32 if off < (last_ts & 0x1F) else 0)
            if ts is not None:
                last_ts = ts
            if gnum != 20:                      # record
                continue
            la, lo = m.get(0), m.get(1)
            if la is None or lo is None:
                continue
            lat, lon = la * _SEMICIRCLE, lo * _SEMICIRCLE
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue
            alt = m.get(78) if m.get(78) is not None else m.get(2)
            pts.append((lat, lon, None if alt is None else alt / 5.0 - 500.0))
            times.append(None if ts is None else float(ts + FIT_EPOCH))
    except WorkoutError as e:
        raise RouteError(f"Not a valid FIT file: {e}", "route_file_invalid", detail=str(e)) from None
    if len(pts) < 2:
        raise RouteError("The file has fewer than two track points", "route_few_points")
    return "", pts, times


def _num(text) -> Optional[float]:
    """A finite number from an element's text or attribute, else None."""
    try:
        x = float(text)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _fill_elevations(ele: list, cum: list[float]) -> Optional[list[float]]:
    """Missing elevations interpolated from the neighbours by distance (the ends take the
    nearest one). None when most points have none: then the file has no real profile."""
    known = [i for i, e in enumerate(ele) if e is not None]
    if not known or len(known) * 2 < len(ele):
        return None
    out = list(ele)
    for i in range(known[0]):
        out[i] = ele[known[0]]
    for i in range(known[-1] + 1, len(ele)):
        out[i] = ele[known[-1]]
    for a, b in zip(known, known[1:]):
        span = cum[b] - cum[a]
        for i in range(a + 1, b):
            f = 0.0 if span <= 0 else (cum[i] - cum[a]) / span
            out[i] = ele[a] + (ele[b] - ele[a]) * f
    return out


def _cumulative(pts) -> list[float]:
    d = [0.0]
    for (a, b) in zip(pts, pts[1:]):
        d.append(d[-1] + haversine(a[0], a[1], b[0], b[1]))
    return d


def raw_distances(pts) -> list[float]:
    """How far along the route (as ``resample`` measures it) each of the file's points is:
    points ``resample`` drops as duplicates get the distance of the point before."""
    out, d, last = [0.0], 0.0, pts[0]
    for p in pts[1:]:
        step = haversine(last[0], last[1], p[0], p[1])
        if step > 0.5:
            d += step
            last = p
        out.append(d)
    return out


def resample(pts, step: float = STEP_M):
    """Drop duplicate points and resample to a uniform spacing.

    Returns (lat[], lon[], ele[] (None entries allowed), dist[])."""
    clean = [pts[0]]
    for p in pts[1:]:
        if haversine(clean[-1][0], clean[-1][1], p[0], p[1]) > 0.5:
            clean.append(p)
    if len(clean) < 2:
        raise RouteError("Route is too short", "route_too_short")
    cum = _cumulative(clean)
    total = cum[-1]
    n = max(2, int(total // step) + 1)
    targets = [min(total, i * step) for i in range(n)]
    if total - targets[-1] > 1.0:
        targets.append(total)

    filled = _fill_elevations([p[2] for p in clean], cum)
    has_ele = filled is not None
    if has_ele:
        clean = [(p[0], p[1], e) for p, e in zip(clean, filled)]
    lat, lon, ele = [], [], []
    j = 0
    for t in targets:
        while j < len(cum) - 2 and cum[j + 1] < t:
            j += 1
        seg = cum[j + 1] - cum[j]
        f = 0.0 if seg <= 0 else (t - cum[j]) / seg
        a, b = clean[j], clean[j + 1]
        lat.append(a[0] + (b[0] - a[0]) * f)
        lon.append(a[1] + (b[1] - a[1]) * f)
        ele.append(a[2] + (b[2] - a[2]) * f if has_ele else None)
    return lat, lon, (ele if has_ele else None), targets


def smooth(values: Sequence[float], window: int) -> list[float]:
    """Centered moving average (window in samples)."""
    n = len(values)
    if n == 0 or window <= 1:
        return list(values)
    half = window // 2
    pref = [0.0]
    for v in values:
        pref.append(pref[-1] + v)
    out = []
    for i in range(n):
        a, b = max(0, i - half), min(n, i + half + 1)
        out.append((pref[b] - pref[a]) / (b - a))
    return out


def gaussian(values: Sequence[float], sigma: float) -> list[float]:
    """Gaussian smoothing (sigma in samples), normalised at the ends."""
    n = len(values)
    if n == 0 or sigma <= 0:
        return list(values)
    r = int(3 * sigma)
    w = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-r, r + 1)]
    out = []
    for i in range(n):
        a = max(0, i - r)
        b = min(n, i + r + 1)
        acc = wsum = 0.0
        for j in range(a, b):
            wj = w[j - i + r]
            acc += wj * values[j]
            wsum += wj
        out.append(acc / wsum)
    return out


def median_filter(values: Sequence[float], window: int) -> list[float]:
    """Removes spikes, e.g. where the DEM sees the gully under a bridge or the
    slope above a road cut. Window in samples."""
    import statistics
    half = window // 2
    n = len(values)
    return [statistics.median(values[max(0, i - half):min(n, i + half + 1)]) for i in range(n)]


def ascent(ele: Sequence[float], threshold: float = 2.0) -> float:
    """Total climbing with a small hysteresis to ignore noise."""
    if not ele:
        return 0.0
    total, ref = 0.0, ele[0]
    for e in ele[1:]:
        if e > ref + threshold:
            total += e - ref
            ref = e
        elif e < ref:
            ref = e
    return total


def cumulative_ascent(ele: Sequence[float], threshold: float = 2.0) -> list[float]:
    """ascent()'s running total at every point: the last one is ascent(ele)."""
    out = []
    total, ref = 0.0, ele[0] if ele else 0.0
    for k, e in enumerate(ele):
        if k:
            if e > ref + threshold:
                total += e - ref
                ref = e
            elif e < ref:
                ref = e
        out.append(total)
    return out


ElevationSampler = Callable[[list[float], list[float]], Optional[list[float]]]


def build_route(data: bytes | str, name: str = "", elevation_source: str = "auto",
                dem_sampler: Optional[ElevationSampler] = None, fallback_name: str = "") -> dict:
    """Parse a GPX/TCX file into a stored route. ``name`` overrides the file's own
    name; ``fallback_name`` (e.g. the file name) is used when the file has none."""
    parsed_name, pts, times = parse_timed_track(data)
    lat, lon, ele_gpx, dist = resample(pts)

    ele_dem = None
    if dem_sampler is not None:
        try:
            ele_dem = dem_sampler(lat, lon)
        except Exception:  # offline, tile server down... fall back to GPX
            ele_dem = None

    if ele_gpx is not None:
        ele_gpx = smooth(median_filter(ele_gpx, 5), 5)
    if ele_dem is not None:
        # A ~30 m DEM sampled along a mountain road is noisy (road cuts, bridges,
        # hairpins). A 300 m median then a sigma=200 m Gaussian gives realistic
        # gradients: checked against Falls Creek, Mt Hotham and Mt Buffalo.
        ele_dem = gaussian(median_filter(ele_dem, 31), 20)

    if elevation_source == "dem" and ele_dem is not None:
        ele = ele_dem
    elif elevation_source == "gpx" and ele_gpx is not None:
        ele = ele_gpx
    else:
        ele = ele_gpx if ele_gpx is not None else ele_dem
    if ele is None:
        ele = [0.0] * len(lat)

    loop = haversine(lat[0], lon[0], lat[-1], lon[-1]) < 60.0
    route = {
        "id": uuid.uuid4().hex[:10],
        "name": (name or parsed_name or fallback_name or "Untitled route").strip()[:120],
        "distance_m": round(dist[-1], 1),
        "ascent_m": round(ascent(ele), 1),
        "loop": loop,
        "has_gpx_elevation": ele_gpx is not None,
        "points": [[round(a, 7), round(b, 7), round(e, 2), round(d, 1)]
                   for a, b, e, d in zip(lat, lon, ele, dist)],
        "ele_dem": [round(e, 2) for e in ele_dem] if ele_dem is not None else None,
    }
    from .ghost import from_import
    g = from_import(times, raw_distances(pts), dist, route["name"])
    if g:
        route["ghosts"] = [g]         # the recorded ride itself, to race (ghost.py)
    return route


def ground_along(route: dict, dem: Callable) -> Optional[list]:
    """The elevation model's ground under each of a route's points, only a little smoothed
    (a 3-point median: 30 m), for the 3D road to sit on (world.js RouteGeo.toGround): the
    ridden profile is smoothed over hundreds of metres for its gradients, which lifts a
    climb's foot several metres over its valley (Mt Hamilton's start stood 7 m up). None
    where the model can't be read; a point without a height is None."""
    pts = route.get("points") or []
    if not pts:
        return None
    try:
        hs = dem([p[0] for p in pts], [p[1] for p in pts])
    except Exception:
        return None
    if not hs or len(hs) != len(pts):
        return None
    ok = [h for h in hs if h is not None and math.isfinite(h) and h > -500]
    if len(ok) < len(hs) * 0.9:
        return None                      # too much of it missing: the profile as it is
    filled, last = [], ok[0]
    for h in hs:
        last = h if h is not None and math.isfinite(h) and h > -500 else last
        filled.append(last)
    sm = median_filter(filled, 3)
    return [round(v, 1) if h is not None else None for v, h in zip(sm, hs)]


TUNNEL_PAD_M = 200.0     # the smoothed elevation model's bump over a tunnel spreads this far past it


def through_tunnels(route: dict, tunnels: list) -> bool:
    """A route whose heights came from the elevation model goes over the hill above each
    tunnel (a false climb, Orpesa's 13 % to 77 m): there the road runs straight from one
    side to the other instead. ``tunnels``: [[d0, d1], ...] from OpenStreetMap (osm.build).
    Changes the route in place; True if it changed (done once: route["tunnels"])."""
    tunnels = [[float(a), float(b)] for a, b in tunnels or [] if b > a]
    pts = route.get("points") or []
    dem = route.get("ele_dem")
    if not tunnels or route.get("tunnels") == tunnels or len(pts) < 2:
        return False
    # only heights from the elevation model (a GPS track's own heights go through the tunnel)
    if not dem or len(dem) != len(pts) or max(abs(p[2] - e) for p, e in zip(pts, dem)) > 0.05:
        route["tunnels"] = tunnels
        return False
    d = [p[3] for p in pts]
    ele = [p[2] for p in pts]
    for a, b in tunnels:
        lo, hi = max(d[0], a - TUNNEL_PAD_M), min(d[-1], b + TUNNEL_PAD_M)
        i0 = max(0, bisect.bisect_left(d, lo) - 1)
        i1 = min(len(d) - 1, bisect.bisect_right(d, hi))
        if i1 - i0 < 2:
            continue
        e0, e1, span = ele[i0], ele[i1], d[i1] - d[i0]
        # a route that starts (or ends) in or by the tunnel: its end there is on the hill, so
        # the road takes the height of the other side
        if lo <= d[0] and hi >= d[-1]:
            continue
        if lo <= d[0]:
            e0 = e1
            i0 -= 1                      # the first point is levelled too
        elif hi >= d[-1]:
            e1 = e0
            i1 += 1
        for i in range(max(0, i0 + 1), min(len(d), i1)):
            ele[i] = e0 + (e1 - e0) * (d[i] - d[i0]) / span
    for p, e in zip(pts, ele):
        p[2] = round(e, 2)
    route["ele_dem"] = [p[2] for p in pts]
    route["ascent_m"] = round(ascent(ele), 1)
    route["tunnels"] = tunnels
    return True


def shareable(data: dict) -> dict:
    """The route as other simbicis get it (group rides, race servers): without the ride
    recorded in the imported file (someone's times are theirs to share, not the route's)."""
    return {k: v for k, v in data.items() if k != "ghosts"}


# --------------------------------------------------------------------------
# Fingerprint


def route_fingerprint(data: dict) -> str:
    """``"sha256:<hex>"`` over exactly what riding a route uses: every point in order
    (lat / lon to 1e-6 degree, elevation and distance to 1 cm), the loop flag, and
    ROUTE_FORMAT with the load-time grade parameters. Name, description, place, DEM
    elevations (drawing only), timestamps and the id are left out, so a renamed copy keeps
    its fingerprint and any change to the road changes it.

    The encoding is integers in ASCII (rounded with Python's round(), which is exact on
    IEEE doubles), so it is the same on every platform. Raises ValueError / TypeError /
    KeyError on data that is not a route."""
    def q(v, scale: int) -> int:
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            raise ValueError("not a finite number")
        return int(round(f * scale))

    pts = data["points"]
    # the tag is the project's name before the rename: part of the hash, so every fingerprint
    # stays the same for older peers and for routes stored with one
    head = (f"{names.LEGACY_NAME}-route/{ROUTE_FORMAT};grade_window={GRADE_WINDOW_M:g};max_grade={MAX_GRADE:g};"
            f"loop={1 if data.get('loop') else 0};n={len(pts)}\n")
    h = hashlib.sha256(head.encode("ascii"))
    for p in pts:
        h.update(f"{q(p[0], 10**6)},{q(p[1], 10**6)},{q(p[2], 100)},{q(p[3], 100)}\n".encode("ascii"))
    return "sha256:" + h.hexdigest()


def copy_ids(fingerprint: str) -> tuple[str, str]:
    """The local ids a copy of another simbici's route (race or group ride) may have:
    taken from its fingerprint, so a second copy of the same road finds the first. The
    second is used only when a route of the rider's own already has the first."""
    if not ROUTE_HASH.match(fingerprint or ""):
        raise ValueError("not a route fingerprint")
    return fingerprint[7:39], fingerprint[39:71]


# --------------------------------------------------------------------------
# Runtime lookup


@dataclass
class Position:
    lat: float
    lon: float
    ele: float
    grade: float       # percent
    heading: float     # degrees from north


def out_and_back(data: dict) -> dict:
    """The route followed by the same road back to the start: ride the climb, then the
    descent. Distances keep counting up after the turnaround."""
    pts = data["points"]
    if data.get("loop") or len(pts) < 2:
        return data
    length = pts[-1][3]
    back = [[p[0], p[1], p[2], round(2 * length - p[3], 1)] for p in reversed(pts[:-1])]
    out = dict(data)
    out.update(points=[list(p) for p in pts] + back, distance_m=2 * length, turnaround_m=length,
               name=f"{data['name']} (out and back)", out_and_back=True)
    return out


def _cut(pts: list, d: float) -> list:
    """The point at distance d along pts (interpolated)."""
    for a, b in zip(pts, pts[1:]):
        if a[3] <= d <= b[3]:
            f = 0.0 if b[3] <= a[3] else (d - a[3]) / (b[3] - a[3])
            return [a[i] + (b[i] - a[i]) * f for i in range(3)] + [d]
    return list(pts[-1]) if d >= pts[-1][3] else list(pts[0])


def part_of(data: dict, d0: float, d1: float, climbs: Optional[list] = None,
            sprints: Optional[list] = None) -> dict:
    """Ride only the part of a point-to-point route from ``d0`` to ``d1`` metres (the ride
    setup's From / To): its points with distances counted from the part's start, the id
    ``<id>:part:<d0>-<d1>`` (ghosts race rides of the same part) and ``base_id``, the whole
    route's, under which its climb records are kept. ``climbs`` (the whole route's,
    segments.find_climbs) become ``part_climbs``: those wholly inside, moved to the part's
    distances and keeping their ids, so a climb's best counts on the whole route and on any part.
    A part of a loop is ridden from one place to another, like any part (no laps). The whole
    route comes back as it is when the part is all of it or empty."""
    pts = data["points"]
    if len(pts) < 2:
        return data
    L = pts[-1][3]
    d0, d1 = max(0.0, float(d0)), min(L, float(d1))
    if d1 - d0 < 100 or (d0 <= 1 and d1 >= L - 1):
        return data
    inner = [list(p) for p in pts if d0 < p[3] < d1]
    keep = [_cut(pts, d0)] + inner + [_cut(pts, d1)]
    keep = [[p[0], p[1], p[2], round(p[3] - d0, 1)] for p in keep]
    out = dict(data, points=keep, distance_m=round(d1 - d0, 1), loop=False)
    for k in ("turnaround_m", "out_and_back", "end_at_top", "ele_gpx", "ele_dem"):
        out.pop(k, None)
    out["id"] = f"{data['id']}:part:{round(d0)}-{round(d1)}"
    out["base_id"] = data["id"]
    out["part"] = [round(d0, 1), round(d1, 1)]
    out["name"] = f"{data['name']} (km {d0 / 1000:.1f}-{d1 / 1000:.1f})"
    ele = [p[2] for p in keep]
    out["ascent_m"] = round(ascent(ele))
    if climbs is not None:
        out["part_climbs"] = [dict(c, start_m=round(c["start_m"] - d0, 1), end_m=round(c["end_m"] - d0, 1))
                              for c in climbs if c["start_m"] >= d0 - 1 and c["end_m"] <= d1 + 1]
    if sprints is not None:                  # (the same for the whole route's sprints)
        out["part_sprints"] = [dict(c, start_m=round(c["start_m"] - d0, 1), end_m=round(c["end_m"] - d0, 1))
                               for c in sprints if c["start_m"] >= d0 - 1 and c["end_m"] <= d1 + 1]
    return out


def turned_at(data: dict, d: float) -> dict:
    """Turn around at ``d`` on a point-to-point route (or the way up of its out and back): the
    road up to ``d``, then the same road back down to the start. Distances keep counting up."""
    pts = data["points"]
    turn = data.get("turnaround_m")
    up = [p for p in pts if p[3] <= (turn if turn else pts[-1][3]) + 1e-6]
    keep = [list(p) for p in up if p[3] < d]
    nxt = next((p for p in up if p[3] >= d), None)     # keep[-1] .. nxt brackets d
    if keep and d - keep[-1][3] < 0.05:
        pass                                            # a point at the turn already
    elif nxt is not None and (not keep or nxt[3] - d < 0.05):
        keep.append(list(nxt))
    elif nxt is not None:
        a, b = keep[-1], nxt
        f = (d - a[3]) / (b[3] - a[3])
        keep.append([a[i] + (b[i] - a[i]) * f for i in range(3)] + [round(d, 1)])
    base = dict(data, points=keep)
    for k in ("turnaround_m", "out_and_back", "loop", "end_at_top", "ele_gpx", "ele_dem"):
        base.pop(k, None)
    base["name"] = data["name"].removesuffix(" (out and back)")
    out = out_and_back(base)
    out["name"] = f"{base['name']} (turned at {d / 1000:.1f} km)"
    out["turned"] = True
    return out


MAX_REPEAT = 20     # most laps / out-and-backs a solo ride can be set to


@dataclass
class RidePlan:
    """How a solo ride repeats its route (the ride setup's "Repeat" choice).

    ``data`` is the road ridden lap after lap; ``finish_at`` where the ride ends (None: at
    the end of ``data`` when it is not a loop, never when it is: "until I stop"); ``laps``
    the planned laps (0: until I stop); ``lap_m`` one lap (None: the ride does not repeat)."""
    data: dict
    finish_at: Optional[float]
    laps: int
    lap_m: Optional[float]
    end_at_top: bool = False

    def summary(self, distance: float) -> dict:
        """The ``repeat`` block of the ride summary: planned and ridden laps."""
        if not self.lap_m:
            return {}
        done = int(distance // self.lap_m + 1e-6)
        if self.end_at_top and self.finish_at and distance >= self.finish_at - 0.5:
            done = self.laps           # the last lap ends at the top, as planned
        if self.laps:
            done = min(done, self.laps)
        return {"repeat": {"laps": self.laps, "laps_done": done, "lap_m": round(self.lap_m, 1),
                           "end_at_top": self.end_at_top}}


def ride_plan(data: dict, out_and_back_: bool = False, repeat: int = 1, end_at_top: bool = False) -> RidePlan:
    """A solo ride over ``data``, repeated.

    * A loop route: ``repeat`` laps (0: lap after lap until the rider stops).
    * A point-to-point route ridden once (``repeat`` 1, not out and back): to its end.
    * Out and back (or any ``repeat`` other than 1, which implies it): ``repeat`` times up
      and back down, finishing at the start (0: until the rider stops). ``end_at_top`` drops
      the last way down, so hill repeats end at the top.

    A repeated out-and-back is ridden as a loop of one out-and-back (lap after lap, the
    same as a loop route: climbs, ghosts and pacers already handle laps) with a finish line.
    """
    try:
        n = int(repeat)
    except (TypeError, ValueError):
        n = 1
    n = max(0, min(MAX_REPEAT, n))
    pts = data["points"]
    if len(pts) < 2:
        return RidePlan(data, None, 1, None)
    length = pts[-1][3]
    if data.get("loop"):
        return RidePlan(data, n * length if n else None, n, length if n != 1 else None)
    if n == 1 and not out_and_back_:
        return RidePlan(data, None, 1, None)
    oab = out_and_back(data)
    if n == 1:
        return RidePlan(oab, None, 1, None)          # the plain out and back, as before
    lap = 2 * length
    top = bool(end_at_top) and n > 1
    rep = dict(oab, loop=True)
    if n:
        rep["name"] = f"{data['name']} (out and back ×{n})"
    return RidePlan(rep, (n * lap - (length if top else 0.0)) if n else None, n, lap, top)


class Route:
    """Fast distance-based lookup over a stored route."""

    def __init__(self, data: dict):
        self.data = data
        self.id = data["id"]
        self.name = data["name"]
        pts = data["points"]
        self.lat = [p[0] for p in pts]
        self.lon = [p[1] for p in pts]
        self.ele = [p[2] for p in pts]
        self.dist = [p[3] for p in pts]
        self.length = self.dist[-1]
        self.loop = bool(data.get("loop"))
        self.grade = self._grades()
        self.up = cumulative_ascent(self.ele)

    def climbed_to(self, d: float) -> float:
        """The climbing from the start to distance d (ascent()'s way: the last value is the
        route's ascent_m), lap after lap past the end."""
        L = self.length
        if L <= 0 or not self.up:
            return 0.0
        laps = 0
        if d > L:
            laps, d = int(d // L), d % L
        d = max(0.0, d)
        i = max(0, min(len(self.dist) - 2, bisect.bisect_right(self.dist, d) - 1))
        seg = self.dist[i + 1] - self.dist[i]
        f = 0.0 if seg <= 0 else min(1.0, (d - self.dist[i]) / seg)
        return laps * self.up[-1] + self.up[i] + (self.up[i + 1] - self.up[i]) * f

    def climb_left(self, d: float, end: float) -> float:
        """Metres still to climb from d to end."""
        return max(0.0, self.climbed_to(end) - self.climbed_to(d))

    def _grades(self) -> list[float]:
        n = len(self.dist)
        g = []
        for i in range(n):
            a = bisect.bisect_left(self.dist, self.dist[i] - GRADE_WINDOW_M / 2)
            b = min(n - 1, bisect.bisect_right(self.dist, self.dist[i] + GRADE_WINDOW_M / 2) - 1)
            a = min(a, i)
            b = max(b, i)
            run = self.dist[b] - self.dist[a]
            gr = 0.0 if run <= 0 else (self.ele[b] - self.ele[a]) / run * 100.0
            g.append(max(-MAX_GRADE, min(MAX_GRADE, gr)))
        return g

    def at(self, d: float) -> Position:
        if self.loop and self.length > 0:
            d = d % self.length
        d = max(0.0, min(self.length, d))
        i = max(0, min(len(self.dist) - 2, bisect.bisect_right(self.dist, d) - 1))
        seg = self.dist[i + 1] - self.dist[i]
        f = 0.0 if seg <= 0 else (d - self.dist[i]) / seg

        def lerp(arr):
            return arr[i] + (arr[i + 1] - arr[i]) * f

        lat, lon = lerp(self.lat), lerp(self.lon)
        dy = self.lat[i + 1] - self.lat[i]
        dx = (self.lon[i + 1] - self.lon[i]) * math.cos(math.radians(lat))
        heading = (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0
        return Position(lat, lon, lerp(self.ele), lerp(self.grade), heading)


# --------------------------------------------------------------------------
# Storage


_ID_RE = re.compile(r"^[a-f0-9]{6,32}$")


class RouteStore:
    def __init__(self, directory: Path):
        self.dir = directory

    def _path(self, rid: str) -> Path:
        if not _ID_RE.match(rid):
            raise KeyError(rid)
        return self.dir / f"{rid}.json"

    def save(self, route: dict, keep_time: bool = False) -> None:
        """``keep_time`` keeps the file's date, so a route updated in place stays where it
        was in the list (newest first)."""
        p = self._path(route["id"])
        st = p.stat() if keep_time and p.exists() else None
        p.write_text(json.dumps(route, separators=(",", ":")), encoding="utf-8")
        if st:
            os.utime(p, (st.st_atime, st.st_mtime))

    def get(self, rid: str) -> dict:
        p = self._path(rid)
        if not p.exists():
            raise KeyError(rid)
        return json.loads(p.read_text(encoding="utf-8"))

    def delete(self, rid: str) -> None:
        p = self._path(rid)
        if p.exists():
            p.unlink()

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                r = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            pts = r["points"]
            step = max(1, len(pts) // 150)  # small preview for list thumbnails
            place = r.get("place") if isinstance(r.get("place"), dict) else None
            out.append({
                "copy": copy_kind(r),
                "id": r["id"], "name": r["name"], "distance_m": r["distance_m"],
                "ascent_m": r["ascent_m"], "loop": r.get("loop", False),
                "start": pts[0][:2],
                "country": (place or {}).get("country", ""), "region": (place or {}).get("region", ""),
                "located": place is not None,
                "preview": [[p[0], p[1], p[2]] for p in pts[::step]],
            })
        return out


class RouteBlobs:
    """Routes stored by fingerprint (``<dir>/<hex>.json``), as a race server keeps them: two
    different routes can never share a stored copy, whatever their ids. ``get`` re-checks
    the fingerprint, so a damaged or edited file is never served as the route."""

    def __init__(self, directory: Path):
        self.dir = directory

    def _path(self, fingerprint: str) -> Path:
        if not ROUTE_HASH.match(str(fingerprint or "")):
            raise KeyError(fingerprint)
        return self.dir / f"{fingerprint[7:]}.json"

    def put(self, data: dict) -> str:
        """Store ``data`` (once) and return its fingerprint."""
        fp = route_fingerprint(data)
        p = self._path(fp)
        if not p.exists():
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, p)
        return fp

    def get(self, fingerprint: str) -> dict:
        p = self._path(fingerprint)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            ok = route_fingerprint(data) == fingerprint
        except (OSError, ValueError, TypeError, KeyError, IndexError) as e:
            raise KeyError(fingerprint) from e
        if not ok:
            raise KeyError(fingerprint)
        return data


def same_road(store: RouteStore, rid: str, fingerprint: str) -> Optional[dict]:
    """This simbici's route for another simbici's ``rid`` / ``fingerprint``: our route
    ``rid`` when it is the same road, else a copy we made earlier, else None."""
    for cand in (rid, *copy_ids(fingerprint)):
        try:
            data = store.get(cand)
            if route_fingerprint(data) == fingerprint:
                return data
        except (KeyError, OSError, ValueError, TypeError, IndexError):
            continue
    return None


def save_copy(store: RouteStore, data: dict, fingerprint: str, label: str) -> dict:
    """Keep ``data`` (another simbici's route, already checked to have ``fingerprint``) as
    a separate local route: id from the fingerprint, name "<name> (<label>)". The rider's
    own routes are never overwritten; a copy with the same road is reused."""
    if route_fingerprint(data) != fingerprint:
        raise ValueError("the route does not have that fingerprint")
    free = None
    for rid in copy_ids(fingerprint):
        try:
            old = store.get(rid)
        except (KeyError, OSError, ValueError):
            free = free or rid
            continue
        try:
            if route_fingerprint(old) == fingerprint:
                return old
        except (KeyError, ValueError, TypeError, IndexError):
            pass
        if isinstance(old, dict) and old.get("copy_of"):
            free = free or rid          # an outdated copy of ours: replaced
    if free is None:
        raise ValueError("no free id for a copy of this route")
    rid = free
    copy = dict(data)
    copy.update(id=rid, name=f"{data.get('name') or 'Route'} ({label})"[:120],
                copy_of={"id": str(data.get("id") or ""), "route_hash": fingerprint, "kind": label})
    store.save(copy)
    return copy


def copy_kind(data: dict) -> str:
    """"race copy" / "group copy" for a copy save_copy made of another simbici's route,
    "" for the rider's own routes (older copies say which in their name only)."""
    c = data.get("copy_of") if isinstance(data, dict) else None
    if not isinstance(c, dict):
        return ""
    kind = str(c.get("kind") or "")
    if kind in ("race copy", "group copy"):
        return kind
    m = re.search(r"\((race|group) copy\)$", str(data.get("name") or ""))
    return f"{m.group(1)} copy" if m else "copy"


def remove_copies(store: RouteStore, keep_hashes: set = frozenset(), keep_ids: set = frozenset()) -> list:
    """Delete the race and group copies (``copy_of``; never the rider's own routes), except
    those whose fingerprint is in ``keep_hashes`` (a race still to ride) or id in
    ``keep_ids`` (being ridden). Returns the ids deleted."""
    gone = []
    for p in list(store.dir.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not copy_kind(data) or data.get("id") != p.stem or p.stem in keep_ids:
            continue
        if str((data.get("copy_of") or {}).get("route_hash") or "") in keep_hashes:
            continue
        try:
            route_hash = route_fingerprint(data)
        except (KeyError, ValueError, TypeError, IndexError):
            route_hash = ""
        if route_hash and route_hash in keep_hashes:
            continue
        store.delete(p.stem)
        gone.append(p.stem)
    return gone
