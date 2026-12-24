"""Water and beaches under the 3D terrain, from Overture Maps' base map.

The terrain is the elevation model draped with aerial pictures: on its own it can't tell the
sea from land (the elevation tiles read 0 to 4 m over shallow water, and a picture of the sea
can be dark green, or white with the sun's glare). Overture's base map has the sea (from
OpenStreetMap's coastline), lakes, rivers and reservoirs, and beaches and sand, as polygons in
PMTiles vector tiles (zoom 0 to 13). The 3D view asks for one base tile at a time
(/api/surface/z/x/y), draws its polygons into a mask for each terrain tile, colours the water
and the sand, lays the sea flat and keeps trees off both.

A tile's answer: {"z", "x", "y", "extent", "f": [[kind, [ring, ...]], ...]}, kind "sea" (the
ocean, laid flat at 0 m), "water" (lakes, rivers, reservoirs: coloured where they are), "sand",
"forest", "open" (fields, meadows, lawns, pitches), "orchard", "vineyard", "scrub" (heath,
maquis: shrubs, not trees), "green" (parks, gardens): a town's ground isn't paved on any of these; "paved" (squares and pedestrian
streets: paved however few buildings stand round them); a ring is a flat [x0, y0, x1, y1, ...] list in tile units (0..extent, y down), holes
included (filled even-odd). Answers are cached on disk per release and tile; a tile that
couldn't be read (offline, server down) is not cached, and the 3D view falls back to the
elevation model's exact 0 m for the sea.

Data © Overture Maps Foundation (ODbL), © OpenStreetMap contributors.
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

log = logging.getLogger("simbici.surface")

MAX_ZOOM = 13                # the base archive's deepest tiles
FALLBACK_URL = "https://tiles.overturemaps.org/2026-12-16.0/base.pmtiles"
VERSION = 6                  # of the cached answers
RETRY_S = 600                # after a failed read, ask again this much later
SEA = {"ocean"}
# water subtypes drawn as water (swimming pools and fountains are left to the buildings' level)
WATER = {"lake", "pond", "reservoir", "river", "stream", "canal", "water", "lagoon", "wastewater", "physical"}
WATER_CLASSES_NOT = {"swimming_pool", "fountain", "cape", "bay", "strait", "sea", "ocean"}   # points/labels
SAND_CLASSES = {"beach", "sand", "dune", "shingle"}
# The land: woods ("forest": trees grow there whatever the picture's colour), open ground
# ("open": fields, meadows, lawns, pitches: no trees guessed from the picture), orchards and
# vineyards (planted in rows), scrub ("scrub": shrubs, not trees), other green ("green": parks, gardens). None of them is
# paved in a town; squares and pedestrian streets ("paved") always are.
FOREST_LAND = {"forest", "tree"}
OPEN_LAND = {"grass", "wetland"}
SCRUB_LAND = {"shrub"}          # scrub, heath, maquis: shrubs a few metres tall, not trees
OPEN_USE_CLASSES = {"farmland", "meadow", "grass", "pitch", "golf_course", "farmyard", "greenhouse_horticulture"}
GREEN_USE = {"park", "recreation", "horticulture", "agriculture", "managed", "protected", "golf"}
PAVED_USE = {"pedestrian"}
# bare rock, scree (drawn as rock); cliffs, as lines with the top on their left (OpenStreetMap)
ROCK_CLASSES = {"bare_rock", "rock", "scree", "stone"}

_lock = threading.Lock()
_archive: Optional[overture.Archive] = None
_release = ""
_failed_until = 0.0


def base_url() -> str:
    """The base archive of the latest release, from Overture's release catalogue."""
    try:
        cat = overture._get_json(overture.STAC)
        rel = cat.get("latest")
        if rel and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+", rel):
            sub = overture._get_json(f"https://stac.overturemaps.org/{rel}/base/catalog.json")
            for link in sub.get("links", []):
                if link.get("rel") == "pmtiles" and str(link.get("href", "")).startswith("https://"):
                    return link["href"]
    except Exception as e:
        log.info("Overture release catalogue unavailable: %s", e)
    return FALLBACK_URL


def _open() -> Optional[overture.Archive]:
    global _archive, _release, _failed_until
    with _lock:
        if _archive is not None:
            return _archive
        if time.time() < _failed_until:
            return None
        try:
            url = base_url()
            _archive = overture.Archive(url)
            m = re.search(r"/([0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+)/", url)
            _release = m.group(1) if m else "unknown"
            return _archive
        except Exception as e:
            log.info("Overture base map unavailable: %s", e)
            _failed_until = time.time() + RETRY_S
            return None


def _rings(geom: list[int]) -> list[list[int]]:
    """Every ring of a vector-tile polygon, each a flat [x, y, ...] list in tile units."""
    out: list[list[int]] = []
    x = y = 0
    ring: list[int] = []
    i = 0
    while i < len(geom):
        cmd, count = geom[i] & 7, geom[i] >> 3
        i += 1
        if cmd == 7:
            if len(ring) >= 6:
                out.append(ring)
            ring = []
            continue
        for _ in range(count):
            if i + 1 >= len(geom):
                return out
            dx, dy = geom[i], geom[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if cmd == 1 and ring:
                if len(ring) >= 6:
                    out.append(ring)
                ring = []
            ring += [x, y]
    if len(ring) >= 6:
        out.append(ring)
    return out


def _lines(geom: list[int]) -> list[list[int]]:
    """Every line of a vector-tile linestring, each a flat [x, y, ...] list in tile units."""
    out: list[list[int]] = []
    x = y = 0
    line: list[int] = []
    i = 0
    while i < len(geom):
        cmd, count = geom[i] & 7, geom[i] >> 3
        i += 1
        for _ in range(count):
            if i + 1 >= len(geom):
                break
            dx, dy = geom[i], geom[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if cmd == 1 and line:
                if len(line) >= 4:
                    out.append(line)
                line = []
            line += [x, y]
    if len(line) >= 4:
        out.append(line)
    return out


LINE_KINDS = {"cliff"}                   # only as lines (piers and breakwaters: either)


def kind_of(layer: str, tags: dict) -> Optional[str]:
    sub, cls = tags.get("subtype"), tags.get("class")
    if layer == "water":
        if sub in SEA or cls == "ocean":
            return "sea"
        if sub == "human_made" or cls in WATER_CLASSES_NOT:
            return None
        return "water" if sub in WATER or cls in WATER else None
    if layer == "land" and (sub == "sand" or cls in SAND_CLASSES):
        return "sand"
    if layer == "land" and cls == "cliff":
        return "cliff"
    if layer == "land" and (sub == "rock" or cls in ROCK_CLASSES):
        return "rock"
    if layer == "land":
        if sub in FOREST_LAND:
            return "forest"
        if sub == "crop":
            return "crop"
        if sub in OPEN_LAND:
            return "open"
        if sub in SCRUB_LAND:
            return "scrub"
    if layer == "land_use":
        if sub in PAVED_USE:
            return "paved"
        if cls in ("orchard", "vineyard"):
            return cls
        if cls == "farmland":
            return "crop"
        if cls in OPEN_USE_CLASSES or sub in ("agriculture", "managed"):
            return "open"
        if sub in GREEN_USE:
            return "green"
    if layer == "infrastructure":
        if sub == "pier" or cls == "pier":
            return "pier"
        if cls in ("breakwater", "groyne"):
            return "breakwater"
    return None


def features(data: bytes) -> tuple[int, list]:
    """(extent, [[kind, rings], ...]) of a base tile's water, sand and land polygons; cliffs, and
    piers and breakwaters mapped as lines, come as [kind, lines, 1] (each line a flat [x, y, ...]
    list)."""
    out, extent = [], 4096      # every ring in 0..4096, whatever its layer's extent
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
        if name not in ("water", "land", "land_use", "infrastructure"):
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
            if gtype not in (2, 3):
                continue
            kind = kind_of(name, tags)
            if kind is None or ((gtype == 2) != (kind in LINE_KINDS) and kind not in ("pier", "breakwater")):
                continue
            rings = _rings(geom) if gtype == 3 else _lines(geom)
            if scale != 1.0:
                rings = [[round(c * scale) for c in r] for r in rings]
            if rings:
                out.append([kind, rings] if gtype == 3 else [kind, rings, 1])
    return extent, out


def _cache_file(cache_dir: Path, z: int, x: int, y: int) -> Path:
    return cache_dir / "surface" / f"v{VERSION}-{_release}" / str(z) / str(x) / f"{y}.json"


def tile(z: int, x: int, y: int, cache_dir: Path) -> Optional[dict]:
    """The water and sand of base tile z/x/y (z <= MAX_ZOOM), or None if it can't be read now."""
    if not (0 <= z <= MAX_ZOOM and 0 <= x < (1 << z) and 0 <= y < (1 << z)):
        raise ValueError("no such tile")
    arc = _open()
    if arc is None:
        return None
    p = _cache_file(cache_dir, z, x, y)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    try:
        data = arc.tile(z, x, y)
    except Exception as e:
        log.info("Overture base tile %d/%d/%d: %s", z, x, y, e)
        return None
    extent, feats = features(data) if data else (4096, [])
    out = {"z": z, "x": x, "y": y, "extent": extent, "f": feats}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        write_private(p, json.dumps(out, separators=(",", ":")))
    except OSError as e:
        log.info("surface cache: %s", e)
    return out
