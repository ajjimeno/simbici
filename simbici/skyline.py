"""The skyline: tall buildings (OpenStreetMap: 60 m and up, or 20 storeys) within SKYLINE_KM of
a route, so a city's towers stand on the horizon (Melbourne's from Beach Road, Benidorm's from
the coast road): footprints simplified to a few corners, with their height and the ground under
them. One Overpass query per route, cached; the route's scenery doesn't wait for it.

The long bridges in the same 25 km (a motorway, trunk or primary road named as a bridge, such
as the Golden Gate, the Bay Bridge, San Mateo or West Gate) come too: their decks at a height
worked out from the ground at their ends and their towers (OpenStreetMap has no deck heights),
their towers among the skyline's in their own colour, and a suspension bridge's main cables.

    {"version": 2,
     "towers": [[height m, ground m or null, [[lat, lon], ...], min height m, "#rrggbb"], ...],
     "bridges": [[width m, "#rrggbb" or null, [[lat, lon, deck m, ground m or null], ...]], ...],
     "cables": [["#rrggbb" or null, [[lat, lon, height m, deck m or null], ...]], ...]}

A tower's last two are left out when they're 0 and null; a deck point's ground is null where
the bridge hangs free (no pier under it); a cable point's deck is where its hanger ends (null: none there).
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

VERSION = 2
SKYLINE_KM = 25
MIN_HEIGHT = 60.0
MIN_LEVELS = 20
MAX_TOWERS = 3000
MAX_CORNERS = 10
RETRY_FAILED_S = 1800
# bridges: drawn when one (all its carriageways) is at least this long
MIN_BRIDGE_M = 400.0
BRIDGE_ROADS = ("motorway", "trunk", "primary")
_BRIDGE_NAME = r"[Bb]ridge|[Pp]uente|[Pp]ont|[Bb]r[üu]cke|[Bb]rug|[Pp]onte|[Vv]iaduct"
# the decks: how fast they rise from their ends (a 5% grade) to a clearance over the ground
# below: CLEAR_M for a plain one, a third of its towers' height for one hung from towers
GRADE = 0.05
CLEAR_M = 12.0
SPANS = ("suspension", "self-anchored_suspension", "cable-stayed", "cantilever", "arch", "truss")
HUNG = ("suspension", "self-anchored_suspension")
DECK_STEP = 40.0            # m between deck points
CABLE_STEP = 20.0           # m between a cable's points (a hanger at every other one)
SIDE_SPAN = 340.0         # m: a suspension bridge's side span, at most
LONE_SPAN = 180.0         # m: either side of a self-anchored bridge's one tower
COLOURS = {"orange": "#c0482c", "red": "#a83a2c", "white": "#e8e6e0", "grey": "#8a8d90",
           "gray": "#8a8d90", "silver": "#b6babd", "green": "#4f6e55", "blue": "#3e5a7a",
           "black": "#2b2b2b", "brown": "#6b5040", "yellow": "#d8b84a"}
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
            f"way[\"bridge:support\"][height]{b};"
            f"way[man_made=bridge][height]{b};"
            f"way[man_made=bridge][\"bridge:structure\"~\"^({'|'.join(SPANS)})$\"]{b};"
            f"way[highway~\"^({'|'.join(BRIDGE_ROADS)})$\"][bridge][\"bridge:name\"]{b};"
            f"way[highway~\"^({'|'.join(BRIDGE_ROADS)})$\"][bridge][name~\"{_BRIDGE_NAME}\"]{b};"
            f");out tags geom;")


def colour(t: dict) -> Optional[str]:
    """building:colour or colour as #rrggbb: a hex value, or one of a few names."""
    for k in ("building:colour", "colour"):
        v = (t.get(k) or "").strip().lower()
        if v.startswith("#") and len(v) == 7:
            try:
                int(v[1:], 16)
                return v
            except ValueError:
                pass
        elif v in COLOURS:
            return COLOURS[v]
    return None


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
        if t.get("highway") or t.get("man_made") == "bridge":
            continue                                    # a bridge's deck or outline (build_bridges)
        pier = "bridge:support" in t
        if h is None or not ((10 if pier else MIN_HEIGHT) <= h <= 900):
            continue
        mh = osm._num(t.get("min_height")) or 0
        ring = [[round(g["lat"], 6), round(g["lon"], 6)] for g in e["geometry"] if g]
        ring = _corners(ring)
        if len(ring) < 3:
            continue
        towers.append([round(h, 1), round(mh, 1), ring, colour(t) if pier else None, pier])
    # the tallest first; parts and their building over the same ground: both kept (a podium
    # and its tower), only one of exact duplicates
    seen, out = set(), []
    for tw in sorted(towers, key=lambda x: -x[0]):
        key = (tw[0], tw[1], tuple(tw[2][0]))
        if key in seen:
            continue
        seen.add(key)
        out.append(tw)
        if len(out) >= MAX_TOWERS:
            break
    grounds = _ground(dem, [tw[2][0] for tw in out])
    towers = []
    for (h, mh, ring, c, _), g in zip(out, grounds):
        towers.append([h, g, ring] + ([mh, c] if c else [mh] if mh else []))
    bridges, cables = build_bridges(raw, dem, [(tw, g) for tw, g in zip(out, grounds) if tw[4]])
    return {"version": VERSION, "towers": towers, "bridges": bridges, "cables": cables}


def _ground(dem: Optional[Callable], pts: list) -> list:
    if dem is None or not pts:
        return [None] * len(pts)
    try:
        hs = dem([p[0] for p in pts], [p[1] for p in pts])
    except Exception as e:
        log.info("skyline ground heights: %s", e)
        hs = None
    if not hs:
        return [None] * len(pts)
    return [round(h, 1) if h is not None else None for h in hs]


class _Flat:
    """Metres east/north of a point, near enough over a bridge's few kilometres."""
    def __init__(self, lat: float, lon: float):
        self.lat0, self.lon0 = lat, lon
        self.kx = 111320.0 * math.cos(math.radians(lat))

    def xy(self, p) -> tuple[float, float]:
        return (p[1] - self.lon0) * self.kx, (p[0] - self.lat0) * 111320.0

    def ll(self, x: float, y: float) -> list:
        return [round(self.lat0 + y / 111320.0, 6), round(self.lon0 + x / self.kx, 6)]


def _resample(xy: list, step: float) -> list:
    out = [xy[0]]
    for a, b in zip(xy, xy[1:]):
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(math.ceil(d / step)))
        out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(1, n + 1)]
    return out


def _inside(p, ring) -> bool:
    x, y, c = p[0], p[1], False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            c = not c
    return c


def build_bridges(raw: dict, dem: Optional[Callable], towers: list) -> tuple[list, list]:
    """The long bridges' decks and a suspension bridge's cables (see the module's doc).
    `towers`: [(tower, ground)], the bridge supports among the skyline's towers.

    A deck rises from the bridge's ends at GRADE to a clearance over the water or ground:
    a bridge outline's (man_made=bridge) height where it has one; between towers, a third of
    their height (sloping down again at GRADE beyond them); CLEAR_M otherwise."""
    groups: dict[str, list] = {}
    outlines = []                                   # (ring, height or None, structure or None)
    for e in raw.get("elements", []):
        t = e.get("tags", {})
        if e.get("type") != "way" or not e.get("geometry"):
            continue
        pts = [(g["lat"], g["lon"]) for g in e["geometry"] if g]
        if t.get("man_made") == "bridge" and len(pts) >= 4:
            outlines.append((pts, osm._num(t.get("height")), t.get("bridge:structure")))
            continue
        if t.get("highway") not in BRIDGE_ROADS or t.get("bridge", "no") == "no":
            continue
        name = t.get("bridge:name") or t.get("name")
        if name and len(pts) >= 2:
            groups.setdefault(name, []).append((t, pts))
    bridges, cables = [], []
    for name, ways in sorted(groups.items()):
        f = _Flat(*ways[0][1][0])
        xys = [[f.xy(p) for p in pts] for _, pts in ways]
        length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for xy in xys for a, b in zip(xy, xy[1:]))
        if length < MIN_BRIDGE_M:
            continue
        # its ends: way ends no other of its ways starts or stops at
        tips = [xy[0] for xy in xys] + [xy[-1] for xy in xys]
        ends = [p for i, p in enumerate(tips)
                if not any(j != i and math.hypot(p[0] - q[0], p[1] - q[1]) < 8 for j, q in enumerate(tips))] or tips
        structure = next((t.get("bridge:structure") for t, _ in ways if t.get("bridge:structure")), None)
        col = next((c for c in (colour(t) for t, _ in ways) if c), None)
        decks = [_resample(xy, DECK_STEP) for xy in xys]
        flat = [p for d in decks for p in d]
        lo = (min(p[0] for p in flat), min(p[1] for p in flat), max(p[0] for p in flat), max(p[1] for p in flat))
        rings = []
        for ring, h, st in outlines:
            r = [f.xy(p) for p in ring]
            if max(x for x, _ in r) > lo[0] - 50 and min(x for x, _ in r) < lo[2] + 50 \
                    and max(y for _, y in r) > lo[1] - 50 and min(y for _, y in r) < lo[3] + 50:
                rings.append((r, h, st))
        hung_here = [r for r, h, st in rings if st in HUNG]
        # its towers: bridge supports within 40 m of a deck, in clusters 60 m across
        line = [q for xy in xys for q in _resample(xy, 30)]
        clusters: list = []
        for tw, g in towers:
            ring = tw[2]
            c = f.xy((sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)))
            if not any(math.hypot(c[0] - q[0], c[1] - q[1]) < 40 for q in line):
                continue
            top = tw[0] + (g or 0.0)
            for cl in clusters:
                if math.hypot(c[0] - cl[0][0], c[1] - cl[0][1]) < 60:
                    cl[1] = max(cl[1], top)
                    break
            else:
                clusters.append([c, top])
        hung = bool(clusters) and (structure in HUNG or bool(hung_here))
        # the bridge's axis: from one end to the furthest; its towers in order along it
        a0, a1 = max(((p, q) for p in ends for q in ends), key=lambda pq: math.hypot(pq[0][0] - pq[1][0], pq[0][1] - pq[1][1]))
        L = math.hypot(a1[0] - a0[0], a1[1] - a0[1]) or 1.0
        axis = (a0, ((a1[0] - a0[0]) / L, (a1[1] - a0[1]) / L), L)

        def along(p):
            return (p[0] - a0[0]) * axis[1][0] + (p[1] - a0[1]) * axis[1][1]
        clusters.sort(key=lambda cl: along(cl[0]))
        stops = [(along(cl[0]), cl[1]) for cl in clusters]
        al = [along(p) for p in flat]

        def frame(sv):
            """The deck's middle sv along, its direction's normal and half its width (all the
            carriageways): the deck needn't be straight (the Bay Bridge bends at its island)."""
            def mid(v):
                w = [p for p, a in zip(flat, al) if abs(a - v) < 30] \
                    or [min(zip(flat, al), key=lambda pa: abs(pa[1] - v))[0]]
                return sum(p[0] for p in w) / len(w), sum(p[1] for p in w) / len(w), w
            cx, cy, w = mid(sv)
            (x0, y0, _), (x1, y1, _) = mid(sv - 40), mid(sv + 40)
            d = math.hypot(x1 - x0, y1 - y0)
            ux, uy = ((x1 - x0) / d, (y1 - y0) / d) if d > 1 else axis[1]
            nx, ny = -uy, ux
            across = [(p[0] - cx) * nx + (p[1] - cy) * ny for p in w]
            off = (max(across) + min(across)) / 2
            return cx + nx * off, cy + ny * off, nx, ny, max(6.0, (max(across) - min(across)) / 2 + 1.0)

        def rings_at(p):                             # the suspension outlines a tower stands in or by
            return {i for i, r in enumerate(hung_here)
                    if _inside(p, r) or min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in r) < 40}
        in_ring = [rings_at(cl[0]) for cl in clusters]

        def joined(i, j):                            # two towers of one suspension span
            return bool(in_ring[i] & in_ring[j]) if hung_here else structure in HUNG
        mains = [(sa, ta, sb, tb) for i, ((sa, ta), (sb, tb)) in enumerate(zip(stops, stops[1:]))
                 if 30 < sb - sa <= 1500 and joined(i, i + 1)]
        g_all = _ground(dem, [f.ll(*p) for p in flat] + [f.ll(*p) for p in ends])
        g_end = [g or 0.0 for g in g_all[len(flat):]]
        g_pts = g_all[:len(flat)]
        base_clear = 25.0 if structure in SPANS else CLEAR_M

        def deck_y(p, g_here=None):
            ds = sorted((math.hypot(p[0] - q[0], p[1] - q[1]), i) for i, q in enumerate(ends))
            d1, i1 = ds[0]
            far = next(((d, i) for d, i in ds[1:] if math.hypot(ends[i][0] - ends[i1][0], ends[i][1] - ends[i1][1]) > 150), None)
            base = g_end[i1] if far is None else (g_end[i1] * far[0] + g_end[far[1]] * d1) / (d1 + far[0])
            clear = base_clear
            for r, h, st in rings:
                if (h or st in SPANS) and _inside(p, r):
                    clear = max(clear, h if h else 25.0)
            s = along(p)
            for sa, ta, sb, tb in mains:
                if sa <= s <= sb:
                    u = (s - sa) / (sb - sa)
                    clear = max(clear, 0.3 * (ta + (tb - ta) * u) - base)
            for sa, ta in stops:
                clear = max(clear, 0.3 * ta - base - GRADE * abs(s - sa))
            return max((g_here or 0.0) + 4.0, base + min(GRADE * d1, clear))

        def free(p):                                # hangs from its cables: no pier under it
            s = along(p)
            return hung and any(sa < s < sb for sa, _, sb, _ in mains)
        k = 0
        for (t, _), d in zip(ways, decks):
            w = 3.5 * (osm._num(t.get("lanes")) or 2) + 2.0
            pts = []
            for p in d:
                g = g_pts[k]
                k += 1
                pts.append(f.ll(*p) + [round(deck_y(p, g), 1), None if free(p) else (g if g is not None else 0.0)])
            bridges.append([round(w, 1), col, pts])
        if hung:
            # the cables' spans: the main ones, then down to the deck beyond each run of them,
            # and both ways from a lone tower (a self-anchored bridge's)
            spans = list(mains)
            runs, cur = [], []
            for m in mains:
                if cur and abs(cur[-1][2] - m[0]) > 1:
                    runs.append(cur)
                    cur = []
                cur.append(m)
            if cur:
                runs.append(cur)
            for r in runs:
                side = min(SIDE_SPAN, 0.45 * (r[0][2] - r[0][0]))
                spans.append((max(0.0, r[0][0] - side), None, r[0][0], r[0][1]))
                side = min(SIDE_SPAN, 0.45 * (r[-1][2] - r[-1][0]))
                spans.append((r[-1][2], r[-1][3], min(L, r[-1][2] + side), None))
            used = {m[0] for m in mains} | {m[2] for m in mains}
            for i, (sa, ta) in enumerate(stops):
                if sa not in used and (in_ring[i] if hung_here else structure in HUNG):
                    spans.append((max(0.0, sa - LONE_SPAN), None, sa, ta))
                    spans.append((sa, ta, min(L, sa + LONE_SPAN), None))
            cables += [[col, c] for c in _cables(f, spans, frame, deck_y)]
    return bridges, cables


def _cables(f: _Flat, spans: list, frame, deck_y) -> list:
    """Two main cables, one each side of the deck, along each of `spans` [(from, top, to, top)]
    (metres along the bridge; a top of None is the deck): tower top to tower top sagging to
    just over the deck mid-span, or from a tower down to the deck. `frame`(s): the deck's
    middle there, its normal and half its width."""
    out = []
    for sgn in (-1, 1):
        for sa, ta, sb, tb in spans:
            if sb - sa < 30:
                continue
            n = max(2, int(math.ceil((sb - sa) / CABLE_STEP)))
            if ta is not None and tb is not None:
                low = deck_y(frame((sa + sb) / 2)[:2]) + 3.0
            line = []
            for i in range(n + 1):
                u = i / n
                cx, cy, nx, ny, half = frame(sa + (sb - sa) * u)
                dk = deck_y((cx, cy))
                if ta is not None and tb is not None:          # a main span
                    mid = (ta + tb) / 2
                    h = ta + (tb - ta) * u - 4 * max(0.0, mid - low) * u * (1 - u)
                else:                                          # down to the deck
                    top, v = (ta, u) if ta is not None else (tb, 1 - u)
                    h = top + (dk + 1.0 - top) * v ** 1.3
                h = max(h, dk + 1.5)
                line.append(f.ll(cx + nx * sgn * half, cy + ny * sgn * half) + [round(h, 1), round(dk, 1) if 0 < i < n and i % 2 == 0 else None])
            out.append(line)
    return out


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
