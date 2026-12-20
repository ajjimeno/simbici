"""The road past the ends of a point-to-point route, drawn but never ridden.

A route that ends at the top of a climb used to stop in a squared-off strip of asphalt in the
middle of the hillside. The 3D view now draws the road on past each end (``ends``, added to
the route's scenery by the server): the real road where OpenStreetMap maps it going on
(one of the scenery's side roads, then taken out of them), else straight on. Either way the
heights come from the terrain, eased from the route's own height at the end, so the road
sits on the ground and the terrain is carved for it as for the rest of the road.

Where the route ends at a junction with roads going off to the sides only, nothing is added:
the side roads already meet the road there.
"""
from __future__ import annotations

import math
from typing import Callable, Optional

from .osm import M_LAT

TAIL_M = 250.0          # m of road drawn past each end
STEP_M = 8.0            # m between its points
HEADING_M = 25.0        # the direction at an end: over the route's last this many metres
FIND_M = 30.0           # a side road this close to an end can continue it (this far on)...
BESIDE_M = 6.0          # ...joining it at most this far to the side of the way on...
ALIGN = 0.5             # ...when it goes on within 60° of the route's direction there
JUNCTION_M = 15.0       # another side road this close: the end is a junction, nothing added
EASE_M = 120.0          # the route's height at the end eases to the terrain's over this
MAX_GRADE = 0.15        # the road past the end is never steeper than this


class _Frame:
    """Flat metres around one end of the route."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.kx = M_LAT * math.cos(math.radians(lat0))

    def xy(self, lat: float, lon: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * M_LAT

    def latlon(self, x: float, y: float) -> tuple[float, float]:
        return self.lat0 + y / M_LAT, self.lon0 + x / self.kx


def _point_at(pts: list, d: float) -> tuple[float, float]:
    """(lat, lon) on the route at ``d`` metres."""
    lo, hi = 0, len(pts) - 1
    while hi - lo > 1:
        m = (lo + hi) // 2
        if pts[m][3] <= d:
            lo = m
        else:
            hi = m
    a, b = pts[lo], pts[hi]
    f = 0.0 if b[3] <= a[3] else max(0.0, min(1.0, (d - a[3]) / (b[3] - a[3])))
    return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f


def _walk(poly: list, start: tuple[float, float], length: float) -> list:
    """Points along ``poly`` (local metres) from ``start``, up to ``length`` metres."""
    out, left, prev = [], length, start
    for p in poly:
        L = math.hypot(p[0] - prev[0], p[1] - prev[1])
        if L < 1e-6:
            continue
        if L >= left:
            f = left / L
            out.append((prev[0] + (p[0] - prev[0]) * f, prev[1] + (p[1] - prev[1]) * f))
            return out
        out.append(p)
        left -= L
        prev = p
    return out


def _resample(poly: list, step: float) -> list:
    """The polyline with its own points kept and every piece cut into equal steps of at most
    ``step`` metres."""
    out = [poly[0]]
    for a, b in zip(poly, poly[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 0.5:             # a sliver: its end point stands for the last one (never the route's end)
            if len(out) > 1:
                out[-1] = b
            continue
        k = max(1, math.ceil(L / step - 1e-9))
        out.extend((a[0] + (b[0] - a[0]) * i / k, a[1] + (b[1] - a[1]) * i / k) for i in range(1, k + 1))
    return out


def _continuation(roads: list, fr: _Frame, hx: float, hy: float):
    """The side road going on from the end (at the frame's origin) in direction (hx, hy):
    (road index, its polyline in local metres from the point nearest the end on, the rest of
    it the other way from there), 'junction', or None."""
    best, best_score, junction = None, -1e9, False
    for ri, r in enumerate(roads):
        if not (isinstance(r, list) and len(r) >= 3 and isinstance(r[2], list) and len(r[2]) >= 2):
            continue
        try:
            xy = [fr.xy(float(p[0]), float(p[1])) for p in r[2]]
        except (TypeError, ValueError, IndexError):
            continue
        for k in range(len(xy) - 1):
            (ax, ay), (bx, by) = xy[k], xy[k + 1]
            dx, dy = bx - ax, by - ay
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / L2))
            qx, qy = ax + dx * t, ay + dy * t
            q = math.hypot(qx, qy)
            if q > FIND_M:
                continue
            for sgn in (1, -1):
                rest = xy[k + 1:] if sgn > 0 else xy[k::-1]
                ahead = _walk(rest, (qx, qy), 30.0)
                if not ahead:
                    continue
                ex, ey = ahead[-1][0] - qx, ahead[-1][1] - qy
                el = math.hypot(ex, ey)
                if el < 5:
                    continue
                align = (ex * hx + ey * hy) / el
                # in front of the end, not off to the side behind it, nor a road beside it
                front = (qx * hx + qy * hy) >= -3.0 and abs(qx * hy - qy * hx) <= BESIDE_M
                if align >= ALIGN and front:
                    score = align - q / 60.0
                    if score > best_score:
                        best_score = score
                        other = xy[k::-1] if sgn > 0 else xy[k + 1:]
                        best = (ri, [(qx, qy)] + rest, [(qx, qy)] + other)
            if q < JUNCTION_M:
                junction = True
    if best is not None:
        return best
    return "junction" if junction else None


def _heights(poly: list, ele0: float, dem: Optional[Callable], fr: _Frame) -> list[float]:
    """Heights along a tail starting at the route's end (height ``ele0``): the terrain's,
    shifted to meet the route and eased back to the terrain, gentle, never steeper than
    MAX_GRADE."""
    s = [0.0]
    for a, b in zip(poly, poly[1:]):
        s.append(s[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    ground = None
    if dem is not None:
        ll = [fr.latlon(x, y) for x, y in poly]
        try:
            ground = dem([p[0] for p in ll], [p[1] for p in ll])
        except Exception:
            ground = None
        if ground is not None and (len(ground) != len(poly) or not all(math.isfinite(g) for g in ground)):
            ground = None
    if ground is None:
        return [ele0] * len(poly)
    off = ele0 - ground[0]
    h = []
    for si, g in zip(s, ground):
        t = min(1.0, si / EASE_M)
        w = 1 - t * t * (3 - 2 * t)
        h.append(g + off * w)
    # smoothed (the terrain is coarse), then the grade held to MAX_GRADE outward
    sm = h[:]
    for i in range(1, len(h)):
        lo, hi = max(0, i - 2), min(len(h), i + 3)
        sm[i] = sum(h[lo:hi]) / (hi - lo)
    sm[0] = ele0
    for i in range(1, len(sm)):
        ds = s[i] - s[i - 1]
        sm[i] = max(sm[i - 1] - MAX_GRADE * ds, min(sm[i - 1] + MAX_GRADE * ds, sm[i]))
    return sm


def _end(pts: list, at_start: bool, roads: list, dem: Optional[Callable]):
    """The road past one end: [[lat, lon, ele], ...] from the end outward, or None, and when
    a side road was taken for it, (its index, the pieces of it left to draw)."""
    length = pts[-1][3]
    e = pts[0] if at_start else pts[-1]
    fr = _Frame(e[0], e[1])
    back = _point_at(pts, min(length, HEADING_M) if at_start else max(0.0, length - HEADING_M))
    bx, by = fr.xy(*back)
    L = math.hypot(bx, by)
    if L < 1.0:
        return None, None
    hx, hy = -bx / L, -by / L            # outward: away from the route
    found = _continuation(roads, fr, hx, hy)
    if found == "junction":
        return None, None
    used = None
    if found is None:
        poly = [(0.0, 0.0), (hx * TAIL_M, hy * TAIL_M)]
    else:
        ri, rest, other = found
        poly = [(0.0, 0.0)] + _walk(rest, (0.0, 0.0), TAIL_M)
        # what is left of that road: the other way from where the tail joins it, and past
        # the tail's end (from where the tail stops: they meet)
        drawn = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(poly, poly[1:]))
        past = rest[:]
        gone = math.hypot(rest[0][0], rest[0][1])         # the end to where the tail meets the road
        while len(past) >= 2:
            seg = math.hypot(past[1][0] - past[0][0], past[1][1] - past[0][1])
            if gone + seg > drawn:
                break
            gone += seg
            past.pop(0)
        past[0] = poly[-1]

        def ll(line):
            return [[round(v, 6) for v in fr.latlon(x, y)] for x, y in line]
        r = roads[ri]
        left = [[r[0], r[1], ll(line)] for line in (other[::-1], past) if len(line) >= 2
                and sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(line, line[1:])) > 2.0]
        used = (ri, left)
    poly = _resample(poly, STEP_M)
    hs = _heights(poly, float(e[2]), dem, fr)
    out = []
    for (x, y), h in zip(poly, hs):
        lat, lon = fr.latlon(x, y)
        out.append([round(lat, 7), round(lon, 7), round(h, 1)])
    return out, used


def with_ends(route: dict, data: Optional[dict], dem: Optional[Callable]) -> dict:
    """The scenery (or {} without any) with ``ends``: {"before": [[lat, lon, ele], ...],
    "after": [...]}, each from the route's end outward (missing: nothing drawn there). The
    side roads drawn as a tail are taken out of ``roads``. Loops get none."""
    out = dict(data or {})
    pts = route.get("points") or []
    if route.get("loop") or len(pts) < 2 or pts[-1][3] < 2 * HEADING_M:
        return out
    roads = list(out.get("roads") or [])
    ends, cut = {}, False
    for key, at_start in (("before", True), ("after", False)):
        try:
            tail, used = _end(pts, at_start, roads, dem)
        except (TypeError, ValueError, IndexError, ZeroDivisionError):
            continue
        if tail and len(tail) >= 2:
            ends[key] = tail
            if used:      # that road, less the part drawn as the tail (the other end sees it so)
                ri, left = used
                roads = roads[:ri] + left + roads[ri + 1:]
                cut = True
    if cut:
        out["roads"] = roads
    if ends:
        out["ends"] = ends
    return out
