"""Buildings and roads further from the route (to ~1.5 km), so the towns seen from a hill or
across a bay look built up and their streets go on: every building in one Overture Maps
buildings tile (zoom 14, the 3D view's near terrain tiles), OpenStreetMap's and the others
(national cadastres, footprints traced from imagery), as compact footprints with their height
or floor count; and the roads of the same transportation tile, by look and width.

    {"extent": 4096, "b": [[height dm or 0, floors or 0, [x0, y0, x1, y1, ...]], ...],
     "r": [["painted" | "plain" | "gravel", width m, [x0, y0, x1, y1, ...]], ...]}

Rings are in the tile's own units (0..extent, y down), simplified to at most MAX_POINTS corners.
Cached per tile like the surface tiles; None when the archive can't be read now.
Data © Overture Maps Foundation (CDLA Permissive 2.0 / ODbL), © OpenStreetMap contributors.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Optional

from . import overture
from .config import write_private

log = logging.getLogger("simbici.farbuildings")

ZOOM = overture.ZOOM
VERSION = 2
ROADS_URL = "https://tiles.overturemaps.org/{release}/transportation.pmtiles"
# Overture's road classes: the side roads' looks (web/side-roads.js) and widths in metres
ROAD_LOOKS = {
    "motorway": ("painted", 14), "trunk": ("painted", 10), "primary": ("painted", 9),
    "secondary": ("painted", 8), "tertiary": ("painted", 7), "residential": ("plain", 6),
    "living_street": ("plain", 5), "unclassified": ("plain", 5.5), "service": ("plain", 4),
    "pedestrian": ("plain", 4), "cycleway": ("plain", 2.5), "track": ("gravel", 3),
}
NOT_DRAWN = {"driveway", "parking_aisle", "drive_through", "emergency_access"}
UNPAVED = ("unpaved", "gravel", "dirt", "ground", "compacted", "fine_gravel", "grass", "sand")
MAX_ROADS = 6000
RETRY_S = 600
MAX_PER_TILE = 25000        # a city centre's tile: the rest go without
MAX_POINTS = 12             # corners kept of a footprint (blocks seen from afar)
MIN_AREA = 12.0             # in the tile's units squared, ~2 m²: sheds and slivers left out

_lock = threading.Lock()
_roads: Optional[overture.Archive] = None
_archive: Optional[overture.Archive] = None
_release = ""
_failed_until = 0.0


def _open() -> Optional[overture.Archive]:
    global _archive, _release, _failed_until
    with _lock:
        if _archive is not None:
            return _archive
        if time.time() < _failed_until:
            return None
        try:
            url = overture.latest_url()
            _archive = overture.Archive(url)
            m = re.search(r"/([0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+)/", url)
            _release = m.group(1) if m else "unknown"
            return _archive
        except Exception as e:
            log.info("Overture buildings unavailable: %s", e)
            _failed_until = time.time() + RETRY_S
            return None


def _roads_archive() -> Optional[overture.Archive]:
    """The transportation archive of the same release as the buildings' (None: no roads)."""
    global _roads
    with _lock:
        if _roads is None and _release and _release != "unknown":
            try:
                _roads = overture.Archive(ROADS_URL.format(release=_release))
            except Exception as e:
                log.info("Overture roads unavailable: %s", e)
                return None
        return _roads


def roads(data: bytes) -> list:
    """[[look, width, flat line], ...] of a transportation tile's roads in a 4096 extent:
    not footways, paths and steps, driveways and parking aisles, bridges and tunnels."""
    out = []
    for f, layer in overture._fields(data):
        if f != 3:
            continue
        name, keys, vals, feats, ext = None, [], [], [], 4096
        for f2, v2 in overture._fields(layer):
            if f2 == 1:
                name = v2.decode()
            elif f2 == 2:
                feats.append(v2)
            elif f2 == 3:
                keys.append(v2.decode())
            elif f2 == 4:
                vals.append(overture._value(v2))
            elif f2 == 5:
                ext = v2
        if name != "segment":
            continue
        scale = 4096 / ext if ext else 1.0
        for fb in feats:
            tags, geom, gtype = {}, [], 0
            for f3, v3 in overture._fields(fb):
                if f3 == 2:
                    arr = overture._packed(v3)
                    for k in range(0, len(arr) - 1, 2):
                        if arr[k] < len(keys) and arr[k + 1] < len(vals):
                            tags[keys[arr[k]]] = vals[arr[k + 1]]
                elif f3 == 3:
                    gtype = v3
                elif f3 == 4:
                    geom = overture._packed(v3)
            look = ROAD_LOOKS.get(tags.get("class"))
            if gtype != 2 or tags.get("subtype") != "road" or look is None or tags.get("subclass") in NOT_DRAWN:
                continue
            flags, level = str(tags.get("road_flags") or ""), str(tags.get("level_rules") or "")
            if any(w in flags for w in ("is_bridge", "is_tunnel", "is_covered")) or re.search(r'"value":\s*-?[1-9]', level):
                continue
            kind, width = look
            if any(f'"{s}"' in str(tags.get("road_surface") or "") for s in UNPAVED):
                kind = "gravel"
            for line in _lines(geom):
                if scale != 1.0:
                    line = [round(c * scale) for c in line]
                if len(line) >= 4:
                    out.append([kind, width, line])
                    if len(out) >= MAX_ROADS:
                        return out
    return out


def _lines(geom: list) -> list:
    """The lines of a vector tile line geometry, each flat [x0, y0, x1, y1, ...]."""
    out, cur, x, y, i = [], None, 0, 0, 0
    while i < len(geom):
        cmd, n = geom[i] & 7, geom[i] >> 3
        i += 1
        if cmd == 1 or cmd == 2:
            for _ in range(n):
                x += (geom[i] >> 1) ^ -(geom[i] & 1)
                y += (geom[i + 1] >> 1) ^ -(geom[i + 1] & 1)
                i += 2
                if cmd == 1:
                    if cur and len(cur) >= 4:
                        out.append(cur)
                    cur = [x, y]
                else:
                    cur.extend((x, y))
        else:
            if cur and len(cur) >= 4:
                out.append(cur)
            cur = None
    if cur and len(cur) >= 4:
        out.append(cur)
    return out


def _area(r: list) -> float:
    a = 0.0
    for i in range(len(r)):
        (x0, y0), (x1, y1) = r[i], r[(i + 1) % len(r)]
        a += x0 * y1 - x1 * y0
    return abs(a) / 2


def simplify(r: list, n: int = MAX_POINTS) -> list:
    """At most n corners: the ones that change the outline most (smallest triangles go first)."""
    r = [p for i, p in enumerate(r) if i == 0 or p != r[i - 1]]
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


def blocks(data: bytes) -> tuple[int, list]:
    """(extent, [[height dm, floors, flat ring], ...]) of a buildings tile's footprints."""
    out, extent = [], 4096
    for f, layer in overture._fields(data):
        if f != 3:
            continue
        name, keys, vals, feats, ext = None, [], [], [], 4096
        for f2, v2 in overture._fields(layer):
            if f2 == 1:
                name = v2.decode()
            elif f2 == 2:
                feats.append(v2)
            elif f2 == 3:
                keys.append(v2.decode())
            elif f2 == 4:
                vals.append(overture._value(v2))
            elif f2 == 5:
                ext = v2
        if name != "building":
            continue
        scale = extent / ext if ext else 1.0
        for fb in feats:
            tags, geom, gtype = {}, [], 0
            for f3, v3 in overture._fields(fb):
                if f3 == 2:
                    arr = overture._packed(v3)
                    for k in range(0, len(arr) - 1, 2):
                        if arr[k] < len(keys) and arr[k + 1] < len(vals):
                            tags[keys[arr[k]]] = vals[arr[k + 1]]
                elif f3 == 3:
                    gtype = v3
                elif f3 == 4:
                    geom = overture._packed(v3)
            if gtype != 3 or tags.get("is_underground") is True:
                continue
            ring = overture._outer_ring(geom)
            if scale != 1.0:
                ring = [(round(x * scale), round(y * scale)) for x, y in ring]
            if len(ring) < 3 or _area(ring) < MIN_AREA:
                continue
            h, fl = tags.get("height"), tags.get("num_floors")
            h = round(float(h) * 10) if isinstance(h, (int, float)) and 1.5 <= h <= 600 else 0
            fl = int(fl) if isinstance(fl, (int, float)) and 1 <= fl <= 200 else 0
            flat = [c for p in simplify([list(p) for p in ring]) for c in p]
            out.append([h, fl, flat])
            if len(out) >= MAX_PER_TILE:
                return extent, out
    return extent, out


def _cache_file(cache_dir: Path, x: int, y: int) -> Path:
    return cache_dir / "farbuildings" / f"v{VERSION}-{_release}" / str(x) / f"{y}.json"


def tile(x: int, y: int, cache_dir: Path) -> Optional[dict]:
    """The blocks of buildings tile 14/x/y, or None if it can't be read now."""
    if not (0 <= x < (1 << ZOOM) and 0 <= y < (1 << ZOOM)):
        raise ValueError("no such tile")
    arc = _open()
    if arc is None:
        return None
    p = _cache_file(cache_dir, x, y)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    try:
        data = arc.tile(ZOOM, x, y)
    except Exception as e:
        log.info("Overture buildings tile %d/%d: %s", x, y, e)
        return None
    extent, b = blocks(data) if data else (4096, [])
    r = []
    rarc = _roads_archive()
    if rarc is not None:
        try:
            rd = rarc.tile(ZOOM, x, y)
            r = roads(rd) if rd else []
            if extent != 4096:
                r = [[k, w, [round(c * extent / 4096) for c in ln]] for k, w, ln in r]
        except Exception as e:
            log.info("Overture roads tile %d/%d: %s", x, y, e)
            return None
    out = {"x": x, "y": y, "extent": extent, "b": b, "r": r}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        write_private(p, json.dumps(out, separators=(",", ":")))
    except OSError as e:
        log.info("far buildings tile %d/%d not cached: %s", x, y, e)
    return out
