"""Map / elevation tile fetching with an on-disk cache.

The browser never talks to the tile providers directly: it asks the local
server (``/tiles/<kind>/<z>/<x>/<y>``), which fetches once and caches on disk.
That avoids CORS issues, keeps us polite to the providers, and means a route
ridden once works offline afterwards.
"""
from __future__ import annotations

import io
import json
import logging
import math
import os
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

from PIL import Image

from .geo import decode_terrarium, lonlat_to_tile_frac

USER_AGENT = "simbici/0.1 (+https://github.com/; source-available indoor cycling)"
DEM_ZOOM = 14
log = logging.getLogger(__name__)

CESIUM_ION_API = "https://api.cesium.com"
# Bing Maps Aerial through Cesium ion (asset 2). Bing's terms don't allow keeping tiles
# for good, so cached ones are fetched again after a month.
BING_SOURCE = {
    "ext": "jpg",
    "max_zoom": 19,
    "max_age_days": 30,
    "attribution": "Imagery: © Microsoft Bing, via Cesium ion (non-commercial use)",
}


def quadkey(z: int, x: int, y: int) -> str:
    """Bing's tile address: one base-4 digit per zoom level."""
    return "".join(str(((x >> i) & 1) | (((y >> i) & 1) << 1)) for i in range(z - 1, -1, -1))


class CesiumBing:
    """Tile URLs for Bing Maps Aerial, through a Cesium ion access token.

    Cesium ion hands out a Bing session key for asset 2; Bing's metadata call then gives
    the tile URL template. Both are kept for a few hours and fetched again after that,
    or when the token changes.
    """

    TTL = 6 * 3600
    RETRY = 60

    def __init__(self, token_fn):
        self.token_fn = token_fn
        self._tpl: Optional[str] = None
        self._subs: list[str] = []
        self._token = None
        self._at = 0.0
        self._failed_at = -1e9
        self._lock = threading.Lock()

    def _get_json(self, url: str, headers: Optional[dict] = None) -> dict:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def _template(self) -> Optional[str]:
        token = (self.token_fn() or "").strip()
        if not token:
            return None
        with self._lock:
            now = time.time()
            if self._tpl and token == self._token and now - self._at < self.TTL:
                return self._tpl
            if token == self._token and now - self._failed_at < self.RETRY:
                return self._tpl
            try:
                ep = self._get_json(f"{CESIUM_ION_API}/v1/assets/2/endpoint",
                                    {"Authorization": f"Bearer {token}"})
                o = ep["options"]
                meta = self._get_json(f"{o['url']}/REST/v1/Imagery/Metadata/{o.get('mapStyle', 'Aerial')}"
                                      f"?key={o['key']}&uriScheme=https")
                res = meta["resourceSets"][0]["resources"][0]
                self._tpl, self._subs = res["imageUrl"], res.get("imageUrlSubdomains") or ["t0"]
                self._at = now
            except Exception as e:   # bad token, offline...: keep any old template, retry later
                log.warning("Cesium ion / Bing imagery unavailable: %s", type(e).__name__)
                self._failed_at = now
                if token != self._token:
                    self._tpl = None
            self._token = token
            return self._tpl

    def url(self, z: int, x: int, y: int) -> Optional[str]:
        tpl = self._template()
        if not tpl:
            return None
        sub = self._subs[(x + y) % len(self._subs)]
        # n=z: an empty answer instead of Bing's "no imagery" picture where there is none
        return tpl.replace("{subdomain}", sub).replace("{quadkey}", quadkey(z, x, y)) + ("&" if "?" in tpl else "?") + "n=z"


class TileCache:
    def __init__(self, cache_root: Path, sources: dict, extra: Optional[dict] = None):
        """sources: the {z}/{x}/{y} URL sources from settings. extra: sources built in code,
        with a "url_fn"(z, x, y) instead of a "url"."""
        self.root = cache_root / "tiles"
        self.sources = sources
        self.extra = extra or {}
        self._locks: dict[str, threading.Lock] = {}
        self._glock = threading.Lock()

    def _lock(self, key: str) -> threading.Lock:
        with self._glock:
            return self._locks.setdefault(key, threading.Lock())

    def source(self, kind: str) -> Optional[dict]:
        return self.extra.get(kind) or self.sources.get(kind)

    def path(self, kind: str, z: int, x: int, y: int) -> Path:
        ext = self.source(kind).get("ext", "png")
        return self.root / kind / str(z) / str(x) / f"{y}.{ext}"

    def get(self, kind: str, z: int, x: int, y: int) -> Optional[bytes]:
        """Blocking fetch (call from a worker thread). Returns None if unavailable."""
        src = self.source(kind)
        if src is None:
            raise KeyError(kind)
        if z < 0 or z > int(src.get("max_zoom", 18)):
            return None
        n = 2 ** z
        if not (0 <= x < n and 0 <= y < n):
            return None
        p = self.path(kind, z, x, y)
        max_age = float(src.get("max_age_days", 0)) * 86400

        def cached() -> Optional[bytes]:
            if p.exists() and not (max_age and time.time() - p.stat().st_mtime > max_age):
                return p.read_bytes()
            return None

        data = cached()
        if data is not None:
            return data
        with self._lock(str(p)):
            data = cached()
            if data is not None:
                return data
            url = src["url_fn"](z, x, y) if "url_fn" in src else src["url"].format(z=z, x=x, y=y)
            stale = p.read_bytes() if p.exists() else None   # better than nothing when offline
            if not url:
                return stale
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    data = r.read()
                    if r.headers.get("X-VE-Tile-Info") == "no-tile":
                        data = b""
            except Exception:
                return stale
            if not data:
                return None
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".{os.getpid()}.part")      # (another simbici may fetch the same tile)
            tmp.write_bytes(data)
            try:
                tmp.replace(p)
            except OSError:              # Windows: the other one has it open, so it is there
                tmp.unlink(missing_ok=True)
            return data


def _bilinear(t: list[float], gx: float, gy: float) -> float:
    gx, gy = min(255.0, max(0.0, gx)), min(255.0, max(0.0, gy))
    x0, y0 = int(gx), int(gy)
    x1, y1 = min(255, x0 + 1), min(255, y0 + 1)
    tx, ty = gx - x0, gy - y0
    return ((t[y0 * 256 + x0] * (1 - tx) + t[y0 * 256 + x1] * tx) * (1 - ty)
            + (t[y1 * 256 + x0] * (1 - tx) + t[y1 * 256 + x1] * tx) * ty)


class DemSampler:
    """Bilinear elevation lookups from Terrarium tiles."""

    def __init__(self, cache: TileCache, zoom: int = DEM_ZOOM):
        self.cache = cache
        self.zoom = zoom
        self._tiles: dict[tuple[int, int], Optional[list[float]]] = {}

    def _tile(self, x: int, y: int) -> Optional[list[float]]:
        key = (x, y)
        if key not in self._tiles:
            self._tiles[key] = self._load(self.zoom, x, y)
        return self._tiles[key]

    def _load(self, z: int, x: int, y: int, depth: int = 0) -> Optional[list[float]]:
        data = self.cache.get("elevation", z, x, y)
        if data is None:
            return None
        img = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = img.size
        px = img.tobytes()
        vals = [decode_terrarium(px[i], px[i + 1], px[i + 2]) for i in range(0, w * h * 3, 3)]
        # Some tiles are published empty (all "no data", e.g. z14 along the prime meridian):
        # rebuild them from the matching quarter of the coarser tile.
        if w == h == 256 and sum(1 for v in vals[::97] if v < -30000) > len(vals[::97]) // 2 and z > 1 and depth < 4:
            parent = self._load(z - 1, x // 2, y // 2, depth + 1)
            if parent is None:
                return None
            ox, oy = (x % 2) * 128, (y % 2) * 128
            vals = [_bilinear(parent, ox + (i + 0.5) / 2 - 0.5, oy + (j + 0.5) / 2 - 0.5)
                    for j in range(256) for i in range(256)]
        return vals

    def height(self, lat: float, lon: float) -> float:
        fx, fy = lonlat_to_tile_frac(lon, lat, self.zoom)
        # pixel centres: sample at (f*256 - 0.5)
        gx, gy = fx * 256 - 0.5, fy * 256 - 0.5
        x0, y0 = math.floor(gx), math.floor(gy)
        tx, ty = gx - x0, gy - y0

        def px(ix: int, iy: int) -> float:
            tile_x, tile_y = ix // 256, iy // 256
            t = self._tile(tile_x, tile_y)
            if t is None:
                raise IOError("elevation tile unavailable")
            return t[(iy % 256) * 256 + (ix % 256)]

        h00, h10 = px(x0, y0), px(x0 + 1, y0)
        h01, h11 = px(x0, y0 + 1), px(x0 + 1, y0 + 1)
        return (h00 * (1 - tx) + h10 * tx) * (1 - ty) + (h01 * (1 - tx) + h11 * tx) * ty

    def __call__(self, lats: list[float], lons: list[float]) -> Optional[list[float]]:
        try:
            return [self.height(a, b) for a, b in zip(lats, lons)]
        except IOError:
            return None
