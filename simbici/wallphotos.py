"""Wall colours from street-level photos (Mapillary), for the buildings OpenStreetMap gives none.

OpenStreetMap rarely tags a building's colour, so the 3D view picks a plausible one by region;
a salmon house comes out white. Mapillary's photos along the route see the real walls, and
Mapillary segments every photo (which pixels are building, car, tree, sky, road...). For each
photo picked along the route (one every ~40 m where buildings stand by the road):

  * the building pixels, less whatever stands in front (cars, poles, trees), are cut into
    vertical strips; each strip's colour is the median of its lower wall (below the roofline,
    no deep shadow or glare);
  * a strip in shade is lit by the blue sky only: much darker and bluer than the wall is. With
    the sunlit road in the same photo as the reference, a shaded strip is corrected for the
    skylight's tint and brightness (what our eyes do without noticing);
  * the strip's direction (the camera's compass angle, its model: perspective, fisheye or
    360°) is cast as a ray from where the photo was taken: the first footprint it meets within
    60 m is that wall's building.

A building's colour is the median of what was seen of it (sunlit sightings first). The colours
are cached per route; the first time, they come in the background while the ride starts, and
the 3D view asks again for them. Photos © Mapillary, CC BY-SA 4.0.
"""
from __future__ import annotations

import base64
import colorsys
import io
import json
import logging
import math
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from .config import write_private
from . import mapillary

log = logging.getLogger("simbici.wallphotos")

VERSION = 1
GRAPH = "https://graph.mapillary.com"
STEP_M = 40                 # one photo per this much road with buildings by it
NEAR_M = 40                 # buildings this close to the route are looked for
MAX_PHOTOS = 150            # a route's photos at most
RAY_M = 60                  # a wall further than this from the camera isn't matched
STRIPS = 24
# skylight in shade, relative to sunlight: bluer and about half as bright
SHADE_TINT = (0.85, 1.0, 1.3)
SHADE_GAIN = 1.9
OCCLUDERS = ("object--vehicle", "object--support", "object--wire", "nature--", "human--", "object--traffic",
             "object--street-light", "object--sign", "object--banner", "object--fire-hydrant", "object--bench")
_jobs: dict[str, threading.Thread] = {}
_failed: dict[str, float] = {}
RETRY_FAILED_S = 600
MAX_PIXELS = 2048 * 2048    # a 1024 px thumbnail is far less


# --------------------------------------------------------------- shapes --
def _rings(geom: list[int]) -> list[list[tuple[int, int]]]:
    """A vector-tile geometry's rings, in tile units."""
    out, i, x, y, cur = [], 0, 0, 0, None
    while i < len(geom):
        cmd, n = geom[i] & 7, geom[i] >> 3
        i += 1
        if cmd == 7:
            if cur:
                out.append(cur)
            cur = None
            continue
        for _ in range(n):
            if i + 1 >= len(geom):
                break
            dx, dy = geom[i], geom[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if cmd == 1:
                if cur:
                    out.append(cur)
                cur = [(x, y)]
            elif cur is not None:
                cur.append((x, y))
    if cur:
        out.append(cur)
    return out


def polygons(b64: str) -> list[list[tuple[float, float]]]:
    """A Mapillary detection's shape (a base64 vector tile) as rings in 0..1 image coordinates."""
    from .overture import _fields, _packed
    out, ext = [], 4096
    for f, v in _fields(base64.b64decode(b64)):
        if f != 3:
            continue
        layer = list(_fields(v))
        for lf, lv in layer:
            if lf == 5:
                ext = lv or 4096
        for lf, lv in layer:
            if lf == 2:
                for ff, fv in _fields(lv):
                    if ff == 4:
                        out += _rings(_packed(fv))
    return [[(x / ext, y / ext) for x, y in r] for r in out if len(r) >= 3]


# ---------------------------------------------------------------- colour --
def _median(px: list, k: int) -> int:
    s = sorted(p[k] for p in px)
    return s[len(s) // 2]


def strips(img, walls: list, occluders: list, ground: list, n: int = STRIPS) -> tuple[list, float]:
    """[(x centre 0..1, (r, g, b), pixels), ...] for the strips with enough wall in them, and the
    sunlit road's brightness (0: none seen). img: an RGB PIL image; walls, occluders, ground:
    rings in 0..1 image coordinates."""
    from PIL import Image, ImageDraw
    W, H = img.size
    mask = Image.new("L", (W, H))
    d = ImageDraw.Draw(mask)
    for r in walls:
        d.polygon([(x * W, y * H) for x, y in r], fill=255)
    for r in occluders:
        d.polygon([(x * W, y * H) for x, y in r], fill=0)
    road = Image.new("L", (W, H))
    for r in ground:
        ImageDraw.Draw(road).polygon([(x * W, y * H) for x, y in r], fill=255)
    px, m, rd = img.load(), mask.load(), road.load()
    lums = sorted(sum(px[x, y]) / 3 for y in range(0, H, 4) for x in range(0, W, 4) if rd[x, y])
    ref = lums[int(len(lums) * 0.85)] if len(lums) > 50 else 0.0
    out = []
    for s in range(n):
        x0, x1 = s * W // n, (s + 1) * W // n
        col = [(y, px[x, y]) for x in range(x0, x1, 2) for y in range(0, H, 2) if m[x, y]]
        if len(col) < 60:
            continue
        ys = sorted(y for y, _ in col)
        top, bot = ys[0], ys[-1]
        if bot - top < 0.08 * H:
            continue                # a far building, small and hazy: not its colour
        lower = [p for y, p in col if y > top + 0.35 * (bot - top) and 40 < sum(p) / 3 < 245]
        if len(lower) < 30:
            continue
        out.append(((x0 + x1) / 2 / W, tuple(_median(lower, k) for k in range(3)), len(lower)))
    return out, ref


def albedo(rgb: tuple, ref: float) -> tuple[tuple[int, int, int], bool]:
    """The wall's own colour from what the photo shows, and whether it was in sunlight: a strip
    much darker than the sunlit road is in shade (lit by the blue sky): its tint and brightness
    are corrected. Kept within what walls are (not too dark, nor too vivid)."""
    r, g, b = rgb
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    # how much in shade: none at 80% of the sunlit road's brightness, wholly at 55%
    k = 0.0 if ref <= 0 else min(1.0, max(0.0, (0.8 - lum / ref) / 0.25))
    sunlit = k < 0.5
    if k > 0:
        r, g, b = ((c / t ** k) * SHADE_GAIN ** k for c, t in zip((r, g, b), SHADE_TINT))
    h, li, s = colorsys.rgb_to_hls(min(255, r) / 255, min(255, g) / 255, min(255, b) / 255)
    li = min(0.88, max(0.35, li))
    s = min(0.5, s)
    if 0.5 < h < 0.72:
        s = min(s, 0.08)            # blue: windows mirroring the sky, or haze; few walls are painted so
    out = colorsys.hls_to_rgb(h, li, s)
    return tuple(int(round(v * 255)) for v in out), sunlit


def bearing(x: float, compass: float, camera: str, params: Optional[list]) -> float:
    """The compass direction (degrees) of the image column x (0..1)."""
    if camera in ("spherical", "equirectangular"):
        return (compass + (x - 0.5) * 360) % 360
    f = params[0] if params and isinstance(params[0], (int, float)) and params[0] > 0.05 else 0.6
    # a fisheye's angle grows with the distance from the centre; a perspective camera's, its tangent
    a = (x - 0.5) / f if camera == "fisheye" else math.atan((x - 0.5) / f)
    return (compass + math.degrees(a)) % 360


# -------------------------------------------------------------- matching --
class Footprints:
    """The buildings' outlines in local metres, found by a ray from a camera."""
    CELL = 30.0

    def __init__(self, buildings: list, frame):
        self.rings, self.grid = [], {}
        for i, b in enumerate(buildings):
            ring = [frame.xy(p[0], p[1]) for p in b.get("p") or () if isinstance(p, (list, tuple)) and len(p) >= 2]
            self.rings.append(ring)
            if len(ring) < 3:
                continue
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            for cx in range(int(math.floor(min(xs) / self.CELL)), int(math.floor(max(xs) / self.CELL)) + 1):
                for cy in range(int(math.floor(min(ys) / self.CELL)), int(math.floor(max(ys) / self.CELL)) + 1):
                    self.grid.setdefault((cx, cy), []).append(i)

    def hit(self, x: float, y: float, deg: float, reach: float = RAY_M) -> Optional[int]:
        """The building the ray from (x, y) toward the compass direction deg meets first."""
        dx, dy = math.sin(math.radians(deg)), math.cos(math.radians(deg))
        cand = set()
        r = int(math.ceil(reach / self.CELL))
        cx, cy = int(math.floor(x / self.CELL)), int(math.floor(y / self.CELL))
        for a in range(-r, r + 1):
            for b in range(-r, r + 1):
                cand.update(self.grid.get((cx + a, cy + b), ()))
        best, best_t = None, reach
        for i in cand:
            ring = self.rings[i]
            for k in range(len(ring)):
                (ax, ay), (bx, by) = ring[k], ring[(k + 1) % len(ring)]
                ex, ey = bx - ax, by - ay
                den = dx * ey - dy * ex
                if abs(den) < 1e-9:
                    continue
                t = ((ax - x) * ey - (ay - y) * ex) / den
                u = ((ax - x) * dy - (ay - y) * dx) / den
                if 1.0 < t < best_t and 0 <= u <= 1:
                    best, best_t = i, t
        return best


def colour_of(sightings: list) -> Optional[str]:
    """A building's colour from its sightings [((r, g, b), sunlit, weight), ...]: the sunlit
    ones if any, else all; the median of each channel."""
    use = [s for s in sightings if s[1]] or sightings
    if not use:
        return None
    return "#%02x%02x%02x" % tuple(_median([s[0] for s in use], k) for k in range(3))


# ------------------------------------------------------------- download --
def _get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"OAuth {token}", "User-Agent": mapillary.USER_AGENT})
    with mapillary._open(req) as r:
        return json.loads(r.read())


def _thumb(url: str):
    from PIL import Image
    # the thumbnail's own signed URL (Mapillary's CDN): no token sent with it
    req = urllib.request.Request(url, headers={"User-Agent": mapillary.USER_AGENT})
    with mapillary._open(req) as r:
        data = r.read(4_000_000)
    img = Image.open(io.BytesIO(data))
    if img.size[0] * img.size[1] > MAX_PIXELS:      # not a thumbnail: never decode it
        raise ValueError("image too large")
    img.draft("RGB", (1024, 1024))
    return img.convert("RGB")


def pick_photos(route: dict, scenery: dict, token: str, frame, idx) -> list[dict]:
    """One photo every STEP_M of road with buildings within NEAR_M of it: the most recent taken
    within 15 m of the road there."""
    want = set()
    for b in scenery.get("buildings") or ():
        p = b.get("p") or ()
        if b.get("id") is None or not p:
            continue
        lat = sum(q[0] for q in p) / len(p)
        lon = sum(q[1] for q in p) / len(p)
        near = idx.nearest(*frame.xy(lat, lon), NEAR_M)
        if near is not None:
            want.add(int(near[0] // STEP_M))
    if not want:
        return []
    best: dict[int, dict] = {}
    cells = mapillary._boxes(route["points"], 20)[:mapillary.MAX_BOXES]
    fields = "id,computed_geometry,computed_compass_angle,camera_type,camera_parameters,captured_at,thumb_1024_url"

    def listing(cell):
        x, y = cell
        bbox = f"{x * mapillary.BOX_DEG:.6f},{y * mapillary.BOX_DEG:.6f},{(x + 1) * mapillary.BOX_DEG:.6f},{(y + 1) * mapillary.BOX_DEG:.6f}"
        q = urllib.parse.urlencode({"fields": fields, "bbox": bbox, "limit": 2000})
        return _get(f"{GRAPH}/images?{q}", token).get("data") or []
    with ThreadPoolExecutor(4) as pool:
        for part in pool.map(listing, cells):
            for im in part:
                g = (im.get("computed_geometry") or {}).get("coordinates")
                if not g or im.get("computed_compass_angle") is None or not im.get("thumb_1024_url"):
                    continue
                near = idx.nearest(*frame.xy(g[1], g[0]), 15)
                if near is None:
                    continue
                k = int(near[0] // STEP_M)
                if k in want and (k not in best or (im.get("captured_at") or 0) > (best[k].get("captured_at") or 0)):
                    best[k] = im
    return [best[k] for k in sorted(best)][:MAX_PHOTOS]


def sightings(photo: dict, token: str, frame, foot: Footprints) -> list[tuple[int, tuple, bool, int]]:
    """[(building index, colour, sunlit, pixels), ...] from one photo."""
    det = _get(f"{GRAPH}/{photo['id']}/detections?fields=value,geometry", token).get("data") or []
    walls, occl, ground = [], [], []
    for d in det:
        v = d.get("value") or ""
        try:
            shapes = polygons(d.get("geometry") or "")
        except Exception:
            continue
        if v == "construction--structure--building":
            walls += shapes
        elif v.startswith(OCCLUDERS):
            occl += shapes
        elif v == "construction--flat--road":
            ground += shapes
    if not walls:
        return []
    img = _thumb(photo["thumb_1024_url"])
    cols, ref = strips(img, walls, occl, ground)
    lon, lat = photo["computed_geometry"]["coordinates"][:2]
    x, y = frame.xy(lat, lon)
    out = []
    for xs, rgb, n in cols:
        deg = bearing(xs, photo["computed_compass_angle"], photo.get("camera_type") or "perspective", photo.get("camera_parameters"))
        i = foot.hit(x, y, deg)
        if i is not None:
            c, sunlit = albedo(rgb, ref)
            out.append((i, c, sunlit, n))
    return out


# ---------------------------------------------------------------- route --
def cache_path(cache_dir: Path, rid: str) -> Path:
    return cache_dir / "mapillary" / f"{rid}-walls.json"


def load(cache_dir: Path, rid: str) -> Optional[dict]:
    try:
        got = json.loads(cache_path(cache_dir, rid).read_text(encoding="utf-8"))
        return got["colours"] if got.get("version") == VERSION else None
    except (OSError, ValueError, KeyError):
        return None


def compute(route: dict, scenery: dict, token: str, cache_dir: Path) -> dict:
    """{building id: "#rrggbb"} for the route (blocking: a thread), and cached."""
    from .osm import Frame, RouteIndex
    pts = route["points"]
    frame = Frame(pts[0][0], pts[0][1])
    idx = RouteIndex(pts, frame)
    blds = scenery.get("buildings") or []
    foot = Footprints(blds, frame)
    photos = pick_photos(route, scenery, token, frame, idx)
    seen: dict[int, list] = {}
    lost = []

    def one(photo):
        try:
            return sightings(photo, token, frame, foot)
        except Exception as e:      # one photo lost: the others still count
            log.debug("photo skipped: %s", type(e).__name__)
            lost.append(photo)
            return []
    with ThreadPoolExecutor(4) as pool:
        for part in pool.map(one, photos):
            for i, c, sunlit, n in part:
                seen.setdefault(i, []).append((c, sunlit, n))
    if photos and len(lost) == len(photos):
        raise OSError("no photo could be read")      # offline, most likely: try again later, cache nothing
    colours = {}
    for i, s in seen.items():
        c = colour_of(s)
        if c and blds[i].get("id") is not None:
            colours[str(blds[i]["id"])] = c
    p = cache_path(cache_dir, route["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    write_private(p, json.dumps({"version": VERSION, "colours": colours}, separators=(",", ":")))      # whole or not at all: riders share it
    log.info("wall colours for %s: %d buildings from %d photos", route.get("name", route["id"]), len(colours), len(photos))
    return colours


def apply(scenery: dict, colours: dict) -> int:
    """Give the buildings OpenStreetMap leaves uncoloured their photo colour. Returns how many."""
    n = 0
    for b in scenery.get("buildings") or ():
        c = colours.get(str(b.get("id")))
        if c and not b.get("wc"):
            b["wc"] = c
            n += 1
    return n


def with_walls(route: dict, scenery: Optional[dict], token: str, cache_dir: Path) -> Optional[dict]:
    """The scenery with the cached wall colours applied; when there are none yet, their download
    starts in the background and scenery["walls_pending"] says to ask again later."""
    if not scenery or not token or not scenery.get("buildings"):
        return scenery
    rid = route["id"]
    try:
        colours = load(cache_dir, rid)
        if colours is not None:
            n = apply(scenery, colours)
            if n:
                scenery["mapillary"] = scenery.get("mapillary", 0) + n
            return scenery
        job = _jobs.get(rid)
        if (job is None or not job.is_alive()) and time.time() - _failed.get(rid, 0) >= RETRY_FAILED_S:
            snapshot = {"buildings": [{"p": b.get("p"), "id": b.get("id")} for b in scenery["buildings"]]}

            def run():
                try:
                    compute(route, snapshot, token, cache_dir)
                except Exception as e:
                    log.warning("no wall colours for %s: %s", route.get("name", rid), type(e).__name__)
                    _failed[rid] = time.time()
            job = threading.Thread(target=run, name=f"walls-{rid}", daemon=True)
            _jobs[rid] = job
            job.start()
        if job is not None and job.is_alive():
            scenery["walls_pending"] = True
        else:                                   # it may have finished since the cache was read
            colours = load(cache_dir, rid)
            n = apply(scenery, colours) if colours else 0
            if n:
                scenery["mapillary"] = scenery.get("mapillary", 0) + n
    except Exception as e:
        log.warning("wall colours not applied: %s", type(e).__name__)
    return scenery
