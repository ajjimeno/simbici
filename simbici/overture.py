"""Building heights from Overture Maps, for the buildings OpenStreetMap maps without one.

Overture publishes its buildings as one PMTiles archive per release (vector tiles, about
180 GB), served over HTTP with range requests. Reading only the zoom-14 tiles under a route
costs a few requests (the archive's directory, then one tile per 2 km square, ~1 MB each in
a town) and needs nothing beyond the standard library: the PMTiles directory and the Mapbox
vector tiles are decoded here. No DuckDB, no GeoParquet.

Overture keeps OpenStreetMap's id on the buildings it took from OpenStreetMap, and adds
heights from other sources (Microsoft's and Esri's building heights, national cadastres'
floor counts): those match an OpenStreetMap building directly. Buildings with another
footprint are kept as polygons and matched by the OpenStreetMap building's centre.

Data © Overture Maps Foundation (CDLA Permissive 2.0 / ODbL), © OpenStreetMap contributors.
The heights are cached per route next to the OpenStreetMap scenery; a failed download (offline,
server down) is tried again later and the scenery is served without them meanwhile.
"""
from __future__ import annotations

import gzip
import json
import logging
import math
import re
import struct
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from .config import write_private

log = logging.getLogger("simbici.overture")

STAC = "https://stac.overturemaps.org/catalog.json"
# used when the release catalogue can't be read
FALLBACK_URL = "https://tiles.overturemaps.org/2026-11-18.0/buildings.pmtiles"
USER_AGENT = "simbici/0.1 (source-available indoor cycling; building heights)"
VERSION = 2                 # of the cached file (2: footprints without a height kept too)
ZOOM = 14                   # the archive's most detailed tiles (~2.4 km at the equator)
MAX_TILES = 80              # a very long route: the rest go without
RETRY_FAILED_S = 600
TIMEOUT_S = 30


# ------------------------------------------------------------------ HTTP --
def _range(url: str, offset: int, length: int) -> bytes:
    req = urllib.request.Request(url, headers={"Range": f"bytes={offset}-{offset + length - 1}",
                                               "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        if r.status != 206:         # never read a whole 180 GB archive by accident
            raise OSError(f"range request answered {r.status}")
        return r.read(length)


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.loads(r.read())


def latest_url() -> str:
    """The buildings archive of the latest release, from Overture's release catalogue."""
    try:
        cat = _get_json(STAC)
        rel = cat.get("latest")
        if rel and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+", rel):
            sub = _get_json(f"https://stac.overturemaps.org/{rel}/buildings/catalog.json")
            for link in sub.get("links", []):
                if link.get("rel") == "pmtiles" and str(link.get("href", "")).startswith("https://"):
                    return link["href"]
    except Exception as e:
        log.info("Overture release catalogue unavailable: %s", e)
    return FALLBACK_URL


# --------------------------------------------------------------- PMTiles --
def _varint(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return r, i


def tile_id(z: int, x: int, y: int) -> int:
    """PMTiles v3 tile id: tiles of all lower zooms, then the Hilbert index at zoom z."""
    acc = (4 ** z - 1) // 3
    n = 1 << z
    d, s = 0, n >> 1
    while s > 0:
        rx = 1 if x & s else 0
        ry = 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        s >>= 1
    return acc + d


def _directory(raw: bytes, compressed: bool) -> list[tuple[int, int, int, int]]:
    b = gzip.decompress(raw) if compressed else raw
    n, i = _varint(b, 0)
    ids, runs, lens, offs = [], [], [], []
    last = 0
    for _ in range(n):
        v, i = _varint(b, i)
        last += v
        ids.append(last)
    for _ in range(n):
        v, i = _varint(b, i)
        runs.append(v)
    for _ in range(n):
        v, i = _varint(b, i)
        lens.append(v)
    for k in range(n):
        v, i = _varint(b, i)
        offs.append(offs[k - 1] + lens[k - 1] if v == 0 and k > 0 else v - 1)
    return list(zip(ids, runs, lens, offs))


def _find(entries, tid):
    lo, hi = 0, len(entries) - 1
    while lo <= hi:
        m = (lo + hi) // 2
        if entries[m][0] < tid:
            lo = m + 1
        elif entries[m][0] > tid:
            hi = m - 1
        else:
            return entries[m]
    if hi >= 0:
        e = entries[hi]
        if e[1] == 0 or tid - e[0] < e[1]:
            return e
    return None


class Archive:
    """A remote PMTiles v3 archive read with HTTP range requests."""

    def __init__(self, url: str, fetch: Callable[[str, int, int], bytes] = None):
        self.url = url
        self._fetch = fetch or _range
        head = self._fetch(url, 0, 16384)
        if head[:7] != b"PMTiles" or head[7] != 3:
            raise OSError("not a PMTiles v3 archive")
        (self.root_off, self.root_len, _mo, _ml, self.leaf_off, _ll, self.data_off, _dl,
         _a, _e, _c) = struct.unpack("<QQQQQQQQQQQ", head[8:96])
        self.internal_gz = head[97] == 2
        self.tile_gz = head[98] == 2
        self.root = _directory(head[self.root_off:self.root_off + self.root_len], self.internal_gz)
        self._leaves: dict[tuple[int, int], list] = {}

    def tile(self, z: int, x: int, y: int) -> Optional[bytes]:
        tid = tile_id(z, x, y)
        entries = self.root
        for _ in range(4):
            e = _find(entries, tid)
            if e is None:
                return None
            if e[1] > 0:
                raw = self._fetch(self.url, self.data_off + e[3], e[2])
                return gzip.decompress(raw) if self.tile_gz else raw
            key = (e[3], e[2])
            if key not in self._leaves:
                self._leaves[key] = _directory(self._fetch(self.url, self.leaf_off + e[3], e[2]), self.internal_gz)
            entries = self._leaves[key]
        return None


# ----------------------------------------------------------- vector tile --
def _fields(b: bytes):
    i = 0
    while i < len(b):
        key, i = _varint(b, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 2:
            n, i = _varint(b, i)
            v = b[i:i + n]
            i += n
        elif wt == 1:
            v = b[i:i + 8]
            i += 8
        elif wt == 5:
            v = b[i:i + 4]
            i += 4
        else:
            raise ValueError("bad protobuf wire type")
        yield f, v


def _value(b: bytes):
    for f, v in _fields(b):
        if f == 1:
            return v.decode("utf-8", "replace")
        if f == 2:
            return struct.unpack("<f", v)[0]
        if f == 3:
            return struct.unpack("<d", v)[0]
        if f in (4, 5):
            return v
        if f == 6:
            return (v >> 1) ^ -(v & 1)
        if f == 7:
            return bool(v)
    return None


def _packed(b: bytes) -> list[int]:
    out, i = [], 0
    while i < len(b):
        v, i = _varint(b, i)
        out.append(v)
    return out


def _outer_ring(geom: list[int]) -> list[tuple[int, int]]:
    """The first ring of a vector-tile polygon, in tile units."""
    x = y = 0
    ring: list[tuple[int, int]] = []
    i = 0
    while i < len(geom):
        cmd, count = geom[i] & 7, geom[i] >> 3
        i += 1
        if cmd == 7:            # ClosePath: the first ring is complete
            return ring
        for _ in range(count):
            dx, dy = geom[i], geom[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if cmd == 1 and ring:      # a second MoveTo before ClosePath: malformed
                return ring
            ring.append((x, y))
    return ring


_OSM_WAY = re.compile(r'"record_id"\s*:\s*"w([0-9]+)@')


def buildings_in_tile(data: bytes, z: int, x: int, y: int) -> list[dict]:
    """Buildings from other sources than OpenStreetMap (national cadastres, footprints traced
    from imagery by Microsoft and Google), with their height or floor count when known, and
    OpenStreetMap's with one: {"osm": way id or None, "h", "f", "ring"}. The ring ([lat, lon]
    pairs) is given only for buildings not from OpenStreetMap."""
    out = []
    for f, layer in _fields(data):
        if f != 3:
            continue
        name, keys, vals, feats, extent = None, [], [], [], 4096
        for f2, v2 in _fields(layer):
            if f2 == 1:
                name = v2.decode()
            elif f2 == 2:
                feats.append(v2)
            elif f2 == 3:
                keys.append(v2.decode())
            elif f2 == 4:
                vals.append(_value(v2))
            elif f2 == 5:
                extent = v2
        if name != "building":
            continue
        n = 1 << z
        for fb in feats:
            tags, geom, gtype = {}, [], 0
            for f3, v3 in _fields(fb):
                if f3 == 2:
                    arr = _packed(v3)
                    for k in range(0, len(arr) - 1, 2):
                        if arr[k] < len(keys) and arr[k + 1] < len(vals):
                            tags[keys[arr[k]]] = vals[arr[k + 1]]
                elif f3 == 3:
                    gtype = v3
                elif f3 == 4:
                    geom = _packed(v3)
            h, fl = tags.get("height"), tags.get("num_floors")
            h = float(h) if isinstance(h, (int, float)) and 1.5 <= h <= 600 else None
            fl = int(fl) if isinstance(fl, (int, float)) and 1 <= fl <= 200 else None
            if tags.get("is_underground") is True or gtype != 3:
                continue
            b = {"h": round(h, 1) if h else None, "f": fl, "osm": None}
            from_osm = tags.get("@geometry_source") == "OpenStreetMap"
            if from_osm and h is None and fl is None:
                continue                  # OpenStreetMap's own, nothing to add
            m = _OSM_WAY.search(str(tags.get("sources", ""))) if from_osm else None
            if m:
                b["osm"] = int(m.group(1))
            else:
                ring = []
                for tx, ty in _outer_ring(geom):
                    fx, fy = (x + tx / extent) / n, (y + ty / extent) / n
                    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * fy))))
                    ring.append([round(lat, 7), round(fx * 360 - 180, 7)])
                if len(ring) < 3:
                    continue
                b["ring"] = ring
                if from_osm:
                    b["o"] = 1            # OpenStreetMap's (way not said): its height only, never a new building
            out.append(b)
    return out


def tile_xy(lat: float, lon: float, z: int = ZOOM) -> tuple[int, int]:
    n = 1 << z
    lat = max(-85.0, min(85.0, lat))
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return min(n - 1, max(0, x)), min(n - 1, max(0, y))


def tiles_for(points: list[tuple[float, float]], radius_m: float) -> list[tuple[int, int]]:
    """The zoom-14 tiles within radius_m of any of the points."""
    out = set()
    for lat, lon in points:
        dlat = radius_m / 111_320.0
        dlon = radius_m / (111_320.0 * max(0.05, math.cos(math.radians(lat))))
        x0, y0 = tile_xy(lat + dlat, lon - dlon)
        x1, y1 = tile_xy(lat - dlat, lon + dlon)
        for tx in range(x0, x1 + 1):
            for ty in range(y0, y1 + 1):
                out.add((tx, ty))
    return sorted(out)


# ------------------------------------------------------------- download --
def download(points: list[tuple[float, float]], radius_m: float, keep: Callable[[float, float], bool],
             url: Optional[str] = None, fetch: Optional[Callable] = None) -> dict:
    """Heights for the buildings near the points: {"osm": {way id: [h, floors]}, "polys": [[h,
    floors, ring, from OpenStreetMap]]} (h and floors None when not known).
    keep(lat, lon) says whether a non-OpenStreetMap building is near enough to matter."""
    arc = Archive(url or latest_url(), fetch)
    tiles = tiles_for(points, radius_m)[:MAX_TILES]

    def one(t):
        data = arc.tile(ZOOM, *t)
        return buildings_in_tile(data, ZOOM, *t) if data else []

    with ThreadPoolExecutor(4) as ex:
        found = list(ex.map(one, tiles))
    osm_ids: dict[str, list] = {}
    polys = []
    for lst in found:
        for b in lst:
            if b["osm"] is not None:
                osm_ids[str(b["osm"])] = [b["h"], b["f"]]
            else:
                ring = b["ring"]
                la = sum(p[0] for p in ring) / len(ring)
                lo = sum(p[1] for p in ring) / len(ring)
                if keep(la, lo):
                    polys.append([b["h"], b["f"], ring, 1 if b.get("o") else 0])
    return {"version": VERSION, "source": arc.url, "tiles": len(tiles), "osm": osm_ids, "polys": polys}


_failed: dict[str, float] = {}


def cache_path(cache_dir: Path, rid: str) -> Path:
    return cache_dir / "overture" / f"{rid}.json"


def heights(rid: str, points, radius_m: float, keep, cache_dir: Path) -> Optional[dict]:
    """Cached heights for a route; None when they can't be had now (tried again later)."""
    p = cache_path(cache_dir, rid)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("version") == VERSION:
            return data
    except (OSError, ValueError):
        pass
    if time.time() - _failed.get(rid, 0) < RETRY_FAILED_S:
        return None
    t0 = time.time()
    try:
        data = download(points, radius_m, keep)
    except Exception as e:
        log.warning("no Overture building heights for route %s: %s", rid, e)
        _failed[rid] = time.time()
        return None
    p.parent.mkdir(parents=True, exist_ok=True)
    write_private(p, json.dumps(data, separators=(",", ":")))      # whole or not at all: riders share it
    log.info("Overture heights for route %s: %d tiles, %d OpenStreetMap buildings, %d others, %.1f s",
             rid, data["tiles"], len(data["osm"]), len(data["polys"]), time.time() - t0)
    return data
