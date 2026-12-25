"""What lies along a route, from OpenStreetMap: buildings, the road itself (width, bridges,
surface) and guardrails.

Fetched once per route from an Overpass API server and cached; everything is expressed
relative to the route (distance along it, side of the road) so the 3D view and the ride
physics can use it directly. Where the terrain drops away steeply beside the road, a
guardrail is added even when OpenStreetMap has none mapped (mountain roads have them).
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .config import write_private

log = logging.getLogger("simbici.osm")

OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
USER_AGENT = "simbici/0.1 (source-available indoor cycling; route scenery)"
VERSION = 17                # bump when the cached format changes (3: side roads, 4: shop fronts, 5: roadside, 6: trees, 7: names, 8: roads beside a path, 9: rides, 10: theatres, 11: power lines, 12: crossings 12 m apart, 13: railways, 14: motorways within 400 m, 15: streets on past the route's ends, 16: plain (unpainted) stretches, 17: paths)
BUILDING_RADIUS = 250       # m either side of the route
# one marked crossing per this many metres of road: a crossing mapped twice, or seen in several
# street photos a few metres apart (mapillary.py), is one (a junction's two are 15 m and more apart)
CROSSING_GAP = 12.0
SIDE_ROAD_RADIUS = 150      # m: the other roads drawn beside the route
BIG_ROAD_RADIUS = 400       # m: motorways and trunk roads, seen from further (as far as the railways)
BIG_ROADS = ("motorway", "trunk")
MAX_SIDE_ROAD_POINTS = 60000
MAX_BUILDINGS = 12000
# Shops, cafés and the like mapped as points (or on the building itself): their building gets a
# shop front on the ground floor facing the street (web/buildings.js). "food": an awning.
FOOD = {"cafe", "restaurant", "bar", "pub", "fast_food", "ice_cream", "biergarten",
        "bakery", "pastry", "butcher", "deli", "confectionery"}
SHOP_AMENITIES = FOOD | {"bank", "pharmacy", "post_office"}
# Theatres and cinemas: a grand front (a marquee over the doors, a blade sign, pilasters; towers
# on a big one), whatever else is in them.
THEATRES = {"theatre", "cinema"}
SHOP_NEAR_M = 6.0           # a point mapped just outside its building (on the pavement) still counts
# Things by the road (web/roadside.js draws them): points within ROADSIDE_RADIUS of the route,
# fences, walls and hedges within it, and the marked crossings on the road ridden.
ROADSIDE_RADIUS = 60
MAX_ROADSIDE_OBJECTS = 20000
MAX_BARRIER_M = 40000.0     # m of fences, walls and hedges in all
BARRIERS = {"fence": "fence", "wall": "wall", "retaining_wall": "wall", "city_wall": "wall",
            "hedge": "hedge", "guard_rail": None}
# Trees mapped one by one (street trees, park trees) and rows of them, within TREE_RADIUS
TREE_RADIUS = 40
MAX_TREES = 15000
TREE_ROW_STEP = 8.0         # m between the trees of a mapped tree row
MARKED_CROSSINGS = {"zebra", "marked", "uncontrolled", "traffic_signals", "pelican", "toucan", "puffin"}
RETRY_FAILED_S = 180        # after a failed download, try again this much later (the 3D view asks again then)

# metres per degree of latitude
M_LAT = 111_320.0


# ----------------------------------------------------------- local frame --
class Frame:
    """Flat metres around the route's start: plenty accurate over a ride."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.kx = M_LAT * math.cos(math.radians(lat0))

    def xy(self, lat: float, lon: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * M_LAT


class RouteIndex:
    """Nearest point on the route polyline: (distance along, signed lateral offset, segment)."""

    CELL = 50.0

    def __init__(self, points: list, frame: Frame):
        self.f = frame
        self.p = [frame.xy(p[0], p[1]) for p in points]
        self.d = [p[3] for p in points]
        self.grid: dict[tuple[int, int], list[int]] = {}
        for i in range(len(self.p) - 1):
            (ax, ay), (bx, by) = self.p[i], self.p[i + 1]
            for cx in range(int(math.floor(min(ax, bx) / self.CELL)), int(math.floor(max(ax, bx) / self.CELL)) + 1):
                for cy in range(int(math.floor(min(ay, by) / self.CELL)), int(math.floor(max(ay, by) / self.CELL)) + 1):
                    self.grid.setdefault((cx, cy), []).append(i)

    def nearest(self, x: float, y: float, max_d: float) -> Optional[tuple[float, float, int]]:
        r = int(math.ceil(max_d / self.CELL))
        cx, cy = int(math.floor(x / self.CELL)), int(math.floor(y / self.CELL))
        best, best_d = None, max_d
        seen = set()
        for a in range(-r, r + 1):
            for b in range(-r, r + 1):
                for i in self.grid.get((cx + a, cy + b), ()):
                    if i in seen:
                        continue
                    seen.add(i)
                    (ax, ay), (bx, by) = self.p[i], self.p[i + 1]
                    dx, dy = bx - ax, by - ay
                    L = dx * dx + dy * dy
                    t = 0.0 if L == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L))
                    px, py = ax + dx * t, ay + dy * t
                    dist = math.hypot(x - px, y - py)
                    if dist < best_d:
                        side = dx * (y - ay) - dy * (x - ax)          # > 0: left of the direction of travel
                        best_d = dist
                        best = (self.d[i] + (self.d[i + 1] - self.d[i]) * t, math.copysign(dist, side), i)
        return best

    def beyond_end(self, x: float, y: float, i: int, margin: float = 2.0) -> bool:
        """(x, y), nearest to segment i, lies more than `margin` m on past the route's first
        point (i the first segment) or its last (i the last): the road going on there (the
        street a route starts or ends in) isn't the road ridden."""
        n = len(self.p)
        if n < 2:
            return False
        if i == 0:
            (ax, ay), (bx, by) = self.p[0], self.p[1]
            L = math.hypot(bx - ax, by - ay) or 1.0
            if ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / L < -margin:
                return True
        if i == n - 2:
            (ax, ay), (bx, by) = self.p[n - 2], self.p[n - 1]
            L = math.hypot(bx - ax, by - ay) or 1.0
            if ((x - bx) * (bx - ax) + (y - by) * (by - ay)) / L > margin:
                return True
        return False

    def heading(self, i: int) -> tuple[float, float]:
        (ax, ay), (bx, by) = self.p[i], self.p[min(i + 1, len(self.p) - 1)]
        L = math.hypot(bx - ax, by - ay) or 1.0
        return (bx - ax) / L, (by - ay) / L


# -------------------------------------------------------------- download --
def _corridor(points: list, step: float = 120.0) -> list[tuple[float, float]]:
    out, last = [], -1e9
    for p in points:
        if p[3] - last >= step:
            out.append((p[0], p[1]))
            last = p[3]
    out.append((points[-1][0], points[-1][1]))
    return out


# Fairground rides (attraction=*), drawn by web/rides.js: a roller coaster's track on its
# supports, spinning rides, swing and drop towers, big wheels and carousels.
RIDE_ATTRACTIONS = {"roller_coaster", "amusement_ride", "big_wheel", "carousel", "drop_tower",
                    "swing_carousel", "bumper_car", "pirate_ship"}
MAX_RIDES = 300
_WOOD_COASTER = re.compile(r"scenic railway|wooden|\bwood|historic", re.I)


def rides(elements: list, frame: "Frame", idx: "RouteIndex", dem: Optional[Callable] = None) -> list:
    """The fairground rides near the route: {"k": kind, "p": [lat, lon] or [[lat, lon], ...],
    "g": ground m, "h": height m?, "w": 1 (a wooden coaster)?}. Kinds: "coaster" (its track, a
    line), "ride" (a ring or a point), "wheel", "carousel", "drop", "swing", "ship". Ones that are
    buildings are drawn as buildings."""
    out = []
    for e in elements:
        t = e.get("tags", {})
        a = t.get("attraction")
        if a not in RIDE_ATTRACTIONS or "building" in t or len(out) >= MAX_RIDES:
            continue
        name = str(t.get("name", ""))
        if e.get("type") == "node":
            if "lat" not in e:
                continue
            p = [round(e["lat"], 7), round(e["lon"], 7)]
            pts = [p]
        else:
            pts = [[round(g["lat"], 7), round(g["lon"], 7)] for g in e.get("geometry") or [] if g]
            if len(pts) < 2:
                continue
            p = pts
        closed = len(pts) >= 4 and pts[0] == pts[-1]
        if a == "roller_coaster":
            # a point, or its area (a closed way is a track loop unless it says it's an area)
            if len(pts) < 2 or (closed and (t.get("area") == "yes" or t.get("roller_coaster") == "area")):
                continue
            k = "coaster"
        elif a == "big_wheel" or re.search(r"\bwheel\b|observation", name, re.I):
            k = "wheel"
        elif a == "drop_tower" or re.search(r"\bdrop\b|\btower\b", name, re.I):
            k = "drop"
        elif a == "swing_carousel" or re.search(r"\bswing|chair ?o|wave swinger|sky ?rider", name, re.I):
            k = "swing"
        elif a == "carousel" or re.search(r"carousel|merry|carrousel", name, re.I):
            k = "carousel"
        elif a == "pirate_ship" or re.search(r"pirate|ship|galleon", name, re.I):
            k = "ship"
        else:
            k = "ride"
        if k != "coaster" and len(pts) >= 2 and not closed:
            continue                            # a line that isn't a track: no outline to stand on
        xy = [frame.xy(la, lo) for la, lo in pts]
        cx, cy = _centre(xy)
        r = idx.nearest(cx, cy, BUILDING_RADIUS + 60)
        if k != "coaster" and r is None:
            continue
        rec = {"k": k, "p": p}
        h = _num(t.get("height"))
        if h and 2 <= h <= 150:
            rec["h"] = h
        if k == "coaster" and (t.get("material") == "wood" or t.get("roller_coaster:material") == "wood"
                               or _WOOD_COASTER.search(name)):
            rec["w"] = 1
        if k == "coaster" and t.get("covered") == "yes":
            rec["c"] = 1
        out.append(rec)
    if dem is not None and out:
        lats, lons, own = [], [], []
        for i, rec in enumerate(out):
            ps = [rec["p"]] if not isinstance(rec["p"][0], list) else rec["p"]
            for la, lo in ps[::max(1, len(ps) // 12)]:
                lats.append(la); lons.append(lo); own.append(i)
        try:
            hs = dem(lats, lons)
        except Exception:
            hs = None
        if hs:
            for i, rec in enumerate(out):
                g = [h for h, o in zip(hs, own) if o == i and h is not None]
                if g:
                    rec["g"] = round(min(g), 1)
    return out


# ------------------------------------------------------------ power lines --
POWER_RADIUS = 600          # m: the supports drawn stand this close to the route
MAX_POWER_SUPPORTS = 3000


def _kv(v) -> Optional[float]:
    """The highest voltage of a line's "voltage" tag, in kV ("132000;66000" -> 132)."""
    best = None
    for part in str(v or "").split(";"):
        n = _num(part.strip())
        if n and n > 0:
            best = max(best or 0.0, n / 1000)
    return best


def power_lines(elements: list, frame: "Frame", idx: "RouteIndex", dem: Optional[Callable] = None) -> list:
    """The overhead power lines near the route: {"k": "line" (steel pylons) or "minor" (wooden
    poles), "p": [[lat, lon], ...] its supports (a line's nodes in OpenStreetMap stand at its
    towers and poles), "g": [ground m, ...]?, "v": kV?}. Only the stretches whose supports stand
    within POWER_RADIUS of the route, each with one support more at either end so the wires
    run on out of sight; cables underground and a substation's busbars are left out."""
    out, n = [], 0
    for e in elements:
        t = e.get("tags", {})
        kind = {"line": "line", "minor_line": "minor"}.get(t.get("power"))
        if kind is None or e.get("type") != "way" or t.get("line") in ("busbar", "bay") \
                or t.get("location") in ("underground", "underwater") or t.get("tunnel"):
            continue
        pts = [[round(g["lat"], 7), round(g["lon"], 7)] for g in e.get("geometry") or [] if g]
        if len(pts) < 2:
            continue
        near = [idx.nearest(*frame.xy(la, lo), POWER_RADIUS) is not None for la, lo in pts]
        i = 0
        while i < len(pts) and n < MAX_POWER_SUPPORTS:
            if not near[i]:
                i += 1
                continue
            j = i
            while j + 1 < len(pts) and near[j + 1]:
                j += 1
            a, b = max(0, i - 1), min(len(pts) - 1, j + 1)
            run = pts[a:b + 1][:MAX_POWER_SUPPORTS - n]
            if len(run) >= 2:
                rec = {"k": kind, "p": run}
                kv = _kv(t.get("voltage"))
                if kv:
                    rec["v"] = round(kv, 1)
                out.append(rec)
                n += len(run)
            i = j + 1
    if dem is not None and out:
        lats = [la for r in out for la, _ in r["p"]]
        lons = [lo for r in out for _, lo in r["p"]]
        try:
            hs = dem(lats, lons)
        except Exception:
            hs = None
        if hs and len(hs) == len(lats):
            k = 0
            for r in out:
                g = hs[k:k + len(r["p"])]
                k += len(r["p"])
                if all(h is not None for h in g):
                    r["g"] = [round(h, 1) for h in g]
    return out


# --------------------------------------------------------------- railways --
RAIL_RADIUS = 400           # m: the tracks drawn come this close to the route
RAIL_KINDS = {"rail", "light_rail", "subway", "narrow_gauge"}
RAIL_STEP = 10.0            # m: a track's points, each with the ground under it
MAX_RAIL_POINTS = 30000


def _densify(pts: list, frame: "Frame", step: float) -> list:
    out = [pts[0]]
    for (a, b), (c, d) in zip(pts, pts[1:]):
        (x0, y0), (x1, y1) = frame.xy(a, b), frame.xy(c, d)
        k = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / step))
        for j in range(1, k + 1):
            out.append([round(a + (c - a) * j / k, 7), round(b + (d - b) * j / k, 7)])
    return out


def railways(elements: list, frame: "Frame", idx: "RouteIndex", dem: Optional[Callable] = None) -> list:
    """The railway tracks near the route: {"k": "rail" | "light_rail" | "subway" | "narrow_gauge",
    "p": [[lat, lon], ...] (a point every RAIL_STEP m), "g": [ground m, ...]?, "b": 1 (a bridge
    or viaduct: its deck runs straight from end to end)?, "e": 1 (overhead wires)?}. Tunnels,
    yards and sidings are left out; a track's stretch near the route only, 100 m past it."""
    out, n = [], 0
    for e in elements:
        t = e.get("tags", {})
        kind = t.get("railway")
        if kind not in RAIL_KINDS or e.get("type") != "way" or t.get("tunnel") not in (None, "no") \
                or t.get("service") in ("yard", "siding", "spur") or t.get("location") == "underground":
            continue
        pts = [[round(g["lat"], 7), round(g["lon"], 7)] for g in e.get("geometry") or [] if g]
        if len(pts) < 2:
            continue
        pts = _densify(pts, frame, RAIL_STEP)
        near = [idx.nearest(*frame.xy(la, lo), RAIL_RADIUS) is not None for la, lo in pts]
        if not any(near):
            continue
        first = near.index(True)
        last = len(near) - 1 - near[::-1].index(True)
        pad = int(100 / RAIL_STEP)
        bridge = t.get("bridge") not in (None, "no")
        a, b = max(0, first - pad), min(len(pts) - 1, last + pad)
        if bridge:
            a, b = 0, len(pts) - 1            # a deck is drawn whole, end to end
        run = pts[a:b + 1]
        if n + len(run) > MAX_RAIL_POINTS:
            break
        rec = {"k": kind, "p": run}
        if bridge:
            rec["b"] = 1
        if t.get("electrified") == "contact_line":
            rec["e"] = 1
        out.append(rec)
        n += len(run)
    if dem is not None and out:
        lats = [la for r in out for la, _ in r["p"]]
        lons = [lo for r in out for _, lo in r["p"]]
        try:
            hs = dem(lats, lons)
        except Exception:
            hs = None
        if hs and len(hs) == len(lats):
            k = 0
            for r in out:
                g = hs[k:k + len(r["p"])]
                k += len(r["p"])
                if all(h is not None for h in g):
                    r["g"] = [round(h, 1) for h in g]
    return out


def query_text(points: list) -> str:
    poly = ",".join(f"{lat:.6f},{lon:.6f}" for lat, lon in _corridor(points))
    return (f"[out:json][timeout:120];("
            f"way[building](around:{BUILDING_RADIUS},{poly});"
            f"way[\"building:part\"](around:{BUILDING_RADIUS},{poly});"
            f"way[railway~\"^({'|'.join(sorted(RAIL_KINDS))})$\"](around:{RAIL_RADIUS},{poly});"
            f"way[power~\"^(line|minor_line)$\"](around:{POWER_RADIUS},{poly});"
            f"nwr[attraction~\"^({'|'.join(sorted(RIDE_ATTRACTIONS))})$\"](around:{BUILDING_RADIUS},{poly});"
            f"node[shop](around:{BUILDING_RADIUS},{poly});"
            f"node[amenity~\"^({'|'.join(sorted(SHOP_AMENITIES | THEATRES))})$\"](around:{BUILDING_RADIUS},{poly});"
            f"way[barrier=guard_rail](around:30,{poly});"
            f"node[highway~\"^(street_lamp|traffic_signals|stop|give_way|crossing|bus_stop)$\"](around:{ROADSIDE_RADIUS},{poly});"
            f"node[amenity~\"^(bench|shelter)$\"](around:{ROADSIDE_RADIUS},{poly});"
            f"way[barrier~\"^(fence|wall|retaining_wall|city_wall|hedge)$\"](around:{ROADSIDE_RADIUS},{poly});"
            f"node[natural=tree](around:{TREE_RADIUS},{poly});"
            f"way[natural=tree_row](around:{TREE_RADIUS},{poly});"
            f"way[highway](around:20,{poly});"
            f"way[highway~\"^({'|'.join(sorted(SIDE_ROAD_KINDS))})$\"](around:{SIDE_ROAD_RADIUS},{poly});"
            f"way[highway~\"^({'|'.join(BIG_ROADS)})$\"](around:{BIG_ROAD_RADIUS},{poly});"
            f");out tags geom;")


def checked(answer) -> dict:
    """An Overpass answer, or an error if it isn't a complete one. A server can answer 200 with
    ``{"error": ...}`` (e.g. a client it refuses) or with a ``remark`` saying the query ran out
    of time or memory, and then the elements are missing or cut short: caching that would leave
    the route without buildings or guardrails."""
    if not isinstance(answer, dict) or not isinstance(answer.get("elements"), list):
        err = answer.get("error") if isinstance(answer, dict) else None
        raise RuntimeError(f"not an Overpass answer: {str(err or answer)[:160]}")
    remark = str(answer.get("remark") or "")
    if "error" in remark.lower():
        raise RuntimeError(f"incomplete Overpass answer: {remark[:160]}")
    return answer


def overpass(q: str, urls: list[str] = OVERPASS) -> dict:
    data = urllib.parse.urlencode({"data": q}).encode()
    err: Exception = RuntimeError("no Overpass server")
    for url in urls:
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=150) as r:
                body = r.read()
            return checked(json.loads(body))
        except Exception as e:     # busy, down, refused, an error page or a cut-short answer: next mirror
            log.info("overpass %s failed: %s", url, e)
            err = e
    raise err


# ------------------------------------------------------------- buildings --
# Heights and roofs follow OpenStreetMap's Simple 3D Buildings tags where they are mapped
# (height, min_height, building:levels, building:min_level, roof:shape, roof:height,
# roof:levels, roof:orientation, roof:direction, colours and materials); otherwise typical
# values for the kind of building. The 3D view (web/buildings.js) builds the roofs and facades.
_SMALL = {"garage", "garages", "shed", "hut", "cabin", "roof", "carport", "kiosk", "toilets", "shelter"}
_DEFAULT_H = {"apartments": 12.0, "church": 12.0, "cathedral": 18.0, "chapel": 6.0, "commercial": 8.0,
              "retail": 7.0, "industrial": 8.0, "warehouse": 8.0, "school": 9.0, "hotel": 12.0, "hospital": 14.0,
              "barn": 6.0, "farm_auxiliary": 4.5, "bungalow": 4.0, "office": 12.0, "civic": 9.0,
              "public": 9.0, "train_station": 8.0, "stable": 4.5, "greenhouse": 3.0, "service": 3.5,
              "bell_tower": 20.0, "tower": 15.0, "campanile": 20.0, "university": 12.0, "college": 10.0,
              "dormitory": 12.0, "supermarket": 6.0, "sports_hall": 9.0, "parking": 7.0}
# metres per storey
_LEVEL_H = {"commercial": 3.5, "retail": 4.0, "office": 3.5, "hotel": 3.2, "school": 3.6, "hospital": 3.8,
            "industrial": 5.0, "warehouse": 5.0, "supermarket": 5.0, "church": 5.0, "cathedral": 6.0,
            "chapel": 4.5, "civic": 3.6, "public": 3.6, "university": 3.6, "train_station": 4.5}
TOWER_KINDS = {"bell_tower", "tower", "campanile"}
CHURCHES = {"church", "cathedral", "chapel"}

ROOF_SHAPES = {"flat", "gabled", "hipped", "half-hipped", "pyramidal", "skillion", "dome", "onion",
               "gambrel", "round", "mansard"}
_ROOF_ALIAS = {"pitched": "gabled", "saltbox": "gabled", "gabled_height_moved": "gabled",
               "side_hipped": "half-hipped", "side_half-hipped": "half-hipped", "half_hipped": "half-hipped",
               "crosspitched": "hipped", "cross_pitched": "hipped", "hip": "hipped", "pyramid": "pyramidal",
               "cone": "pyramidal", "conical": "pyramidal", "spherical": "dome", "lean_to": "skillion",
               "shed": "skillion", "monopitch": "skillion", "single_pitch": "skillion", "barrel": "round",
               "arched": "round", "cylindrical": "round", "zinc": None, "many": None, "spire": "pyramidal"}
_WALL_MAT = {"brick": "brick", "bricks": "brick", "stone": "stone", "sandstone": "stone", "limestone": "stone",
             "granite": "stone", "marble": "stone", "rock": "stone", "wood": "wood", "timber": "wood",
             "timber_framing": "wood", "log": "wood", "plaster": "plaster", "render": "plaster",
             "stucco": "plaster", "plastered": "plaster", "mud": "plaster", "adobe": "plaster", "glass": "glass",
             "mirror": "glass", "concrete": "concrete", "reinforced_concrete": "concrete",
             "cement_block": "concrete", "concrete_block": "concrete", "metal": "metal", "steel": "metal",
             "metal_plates": "metal", "aluminium": "metal", "aluminum": "metal", "tin": "metal",
             "panel": "concrete", "vinyl": "wood", "plastic": "plaster"}
_ROOF_MAT = {"roof_tiles": "tiles", "tiles": "tiles", "tile": "tiles", "clay": "tiles", "clay_tiles": "tiles",
             "concrete_tiles": "tiles", "slate": "slate", "stone": "slate", "metal": "metal", "tin": "metal",
             "steel": "metal", "zinc": "metal", "metal_sheet": "metal", "aluminium": "metal",
             "copper": "copper", "concrete": "flat", "asphalt": "flat", "tar_paper": "flat", "bitumen": "flat",
             "gravel": "flat", "eternit": "flat", "membrane": "flat", "plastic": "flat", "grass": "flat",
             "roof_shingles": "shingle", "shingle": "shingle", "shingles": "shingle", "asphalt_shingle": "shingle",
             "wood": "shingle", "thatch": "thatch", "glass": "glass", "solar_panels": "glass"}
_NAMED = {"white": "#f2f2ee", "black": "#262626", "grey": "#8c8c8c", "gray": "#8c8c8c", "lightgrey": "#c8c8c8",
          "lightgray": "#c8c8c8", "darkgrey": "#5a5a5a", "darkgray": "#5a5a5a", "dimgray": "#696969",
          "dimgrey": "#696969", "silver": "#c0c0c0", "gainsboro": "#dcdcdc", "whitesmoke": "#f5f5f5",
          "red": "#b03a2e", "darkred": "#7a1f1a", "maroon": "#6e2a22", "firebrick": "#9e2f25",
          "indianred": "#b8544a", "brown": "#7b4a32", "saddlebrown": "#7a4520", "sienna": "#8f4f2d",
          "chocolate": "#a65a28", "peru": "#b57d47", "tan": "#cdb08a", "burlywood": "#d6b98a",
          "sandybrown": "#e0a268", "terracotta": "#b5603e", "beige": "#e6dcc3", "wheat": "#ead9b3",
          "cream": "#f1e8cf", "ivory": "#f4f1e4", "linen": "#f3ece2", "yellow": "#e6cf62",
          "lightyellow": "#f3ecc0", "khaki": "#d6c88a", "gold": "#d4ae3c", "orange": "#d9883a",
          "salmon": "#e0907a", "coral": "#e07a5f", "pink": "#e8b4b8", "lightpink": "#efc4c6",
          "rosybrown": "#b58f8c", "green": "#4f7a4a", "darkgreen": "#2f4f2c", "olive": "#77783e",
          "lightgreen": "#a9c99a", "blue": "#4a6a9a", "lightblue": "#a9c3d6", "navy": "#26365c",
          "steelblue": "#4f7aa0", "teal": "#2f7a78", "cyan": "#7cc6c6", "purple": "#6e4a7a",
          "violet": "#a08ab8", "slategray": "#6b7886", "slategrey": "#6b7886",
          "darkslategray": "#34474a", "darkslategrey": "#34474a"}
_HEX = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _num(v) -> Optional[float]:
    m = re.match(r"^\s*(-?[0-9]+(?:\.[0-9]+)?)", str(v or "").replace(",", "."))
    return float(m.group(1)) if m else None


def _metres(v) -> Optional[float]:
    """A length tag in metres: "12", "12 m", "12.5m", "40'", "40 ft"."""
    s = str(v or "").strip().lower()
    n = _num(s)
    if n is None:
        return None
    if s.endswith("'") or "ft" in s or "feet" in s:
        n *= 0.3048
    return n


def level_height(kind: str) -> float:
    return _LEVEL_H.get(kind, 3.0)


def roof_shape(tags: dict) -> Optional[str]:
    s = str(tags.get("roof:shape", "")).strip().lower().replace(" ", "_")
    if s in ROOF_SHAPES:
        return s
    return _ROOF_ALIAS.get(s)


def colour(v) -> Optional[str]:
    """A tagged colour as #rrggbb: hex (with or without #) or a common colour name."""
    c = str(v or "").strip().lower().replace(" ", "").replace("_", "")
    if c in _NAMED:
        return _NAMED[c]
    m = _HEX.match(c)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return "#" + h


def wall_material(v) -> Optional[str]:
    return _WALL_MAT.get(str(v or "").strip().lower().split(";")[0])


def roof_material(v) -> Optional[str]:
    return _ROOF_MAT.get(str(v or "").strip().lower().split(";")[0])


def building_dims(tags: dict, kind: Optional[str] = None) -> dict:
    """Heights of a building or building part from its tags, in metres above the ground:
    h (top of the walls), rh (roof height, when known), mh (bottom: parts that start above the
    ground), lv (storeys to the top of the walls, when known) and hq (the height is mapped, not
    guessed)."""
    kind = kind or tags.get("building") or tags.get("building:part") or "yes"
    lh = level_height(kind)
    shape = roof_shape(tags)
    H = _metres(tags.get("height"))
    if H is not None and not (0.5 <= H <= 900):
        H = None
    lv = _num(tags.get("building:levels"))
    lv = lv if lv is not None and 0 <= lv <= 200 else None
    rl = _num(tags.get("roof:levels"))
    rh = _metres(tags.get("roof:height"))
    if rh is None and rl is not None and 0 < rl <= 20:
        rh = rl * lh
    if rh is not None and not (0 <= rh <= 200):
        rh = None
    if shape == "flat":
        rh = 0.0
    mh = _metres(tags.get("min_height"))
    if mh is None:
        ml = _num(tags.get("building:min_level"))
        mh = ml * lh if ml is not None and 0 < ml <= 200 else 0.0
    mh = max(0.0, mh)
    hq = H is not None or lv is not None
    if H is not None:
        if rh is None and shape not in (None, "flat"):
            rh = min(H * 0.3, 6.0) if shape not in ("dome", "onion") else min(H * 0.45, 25.0)
        h = H - (rh or 0.0)
    elif lv is not None:
        h = lv * lh + (0.6 if lv > 0 and mh == 0 else 0.0)
    elif kind in _SMALL:
        h = 2.8
    else:
        h = _DEFAULT_H.get(kind, 5.5)
    h = round(min(600.0, max(h, 2.0)), 1)
    out = {"h": h, "mh": round(max(0.0, min(mh, h - 1.0)), 1), "hq": hq}
    if rh is not None:
        out["rh"] = round(min(rh, 200.0), 1)
    if lv is not None:
        out["lv"] = int(round(lv))
    return out


def building_height(tags: dict) -> tuple[float, str]:
    """(wall height in m, 'flat' | 'pitched'): kept for callers of the old format."""
    d = building_dims(tags)
    s = roof_shape(tags)
    return d["h"], "flat" if s in (None, "flat") else "pitched"


def shop_kind(tags: dict) -> Optional[str]:
    """"theatre", "food" (an awning), "shop", or None: what a shop or amenity tag makes of a
    ground floor."""
    shop, amenity = tags.get("shop"), tags.get("amenity")
    if amenity in THEATRES or tags.get("building") in THEATRES:
        return "theatre"
    if amenity in FOOD or shop in FOOD:
        return "food"
    if amenity in SHOP_AMENITIES or (shop and shop not in ("no", "vacant", "yes;no")):
        return "shop"
    return None


def _on_ground(tags: dict) -> bool:
    """Whether a shop is on the ground floor: not when its level (level, addr:floor) is
    mapped and every value given is above it."""
    for key in ("level", "addr:floor"):
        v = tags.get(key)
        if v is None:
            continue
        vals = [_num(x) for x in str(v).replace(",", ";").split(";")]
        if vals and all(x is not None and x > 0.5 for x in vals):
            return False
    return True


def building_record(tags: dict, ring: list, part: bool = False) -> dict:
    """The compact form sent to the 3D view."""
    kind = (tags.get("building:part") if part else tags.get("building")) or "yes"
    d = building_dims(tags, kind)
    b = {"p": ring, "h": d["h"], "k": kind}
    if d["mh"] > 0:
        b["mh"] = d["mh"]
    for key in ("rh", "lv"):
        if key in d:
            b[key] = d[key]
    if d["hq"]:
        b["hq"] = 1
    s = roof_shape(tags)
    if s:
        b["r"] = s
    o = str(tags.get("roof:orientation", "")).lower()
    if o in ("along", "across"):
        b["ro"] = o
    rd = _num(tags.get("roof:direction"))
    if rd is not None:
        b["rd"] = round(rd % 360)
    for key, out in (("building:colour", "wc"), ("roof:colour", "rc")):
        c = colour(tags.get(key))
        if c:
            b[out] = c
    wm = wall_material(tags.get("building:material") or tags.get("building:facade:material"))
    if wm:
        b["wm"] = wm
    rm = roof_material(tags.get("roof:material"))
    if rm:
        b["rm"] = rm
    if part:
        b["pt"] = 1
    sh = shop_kind(tags)
    if sh:
        b["sh"] = sh
    if kind in CHURCHES:
        tt = " ".join(str(tags.get(k, "")) for k in ("tower:type", "tower:shape", "steeple", "spire")).lower()
        if "spire" in tt or "steeple" in tt:
            b["tw"] = "spire"
        elif tt.strip() and tt.strip() not in ("no", "none"):
            b["tw"] = "bell"
    return b


def _point_in(x: float, y: float, poly: list) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        (ax, ay), (bx, by) = poly[i], poly[(i + 1) % n]
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def _centre(xy: list) -> tuple[float, float]:
    return sum(p[0] for p in xy) / len(xy), sum(p[1] for p in xy) / len(xy)


class _PolyGrid:
    """Which polygon contains a point, with a coarse grid over the polygons' boxes."""
    CELL = 60.0

    def __init__(self, polys: list):
        self.polys = polys
        self.grid: dict[tuple[int, int], list[int]] = {}
        for k, xy in enumerate(polys):
            xs, ys = [p[0] for p in xy], [p[1] for p in xy]
            for cx in range(int(min(xs) // self.CELL), int(max(xs) // self.CELL) + 1):
                for cy in range(int(min(ys) // self.CELL), int(max(ys) // self.CELL) + 1):
                    self.grid.setdefault((cx, cy), []).append(k)

    def find(self, x: float, y: float) -> Optional[int]:
        for k in self.grid.get((int(x // self.CELL), int(y // self.CELL)), ()):
            if _point_in(x, y, self.polys[k]):
                return k
        return None

    def near(self, x: float, y: float, max_d: float) -> Optional[int]:
        """The polygon containing the point, else the one whose outline is nearest within max_d."""
        k = self.find(x, y)
        if k is not None:
            return k
        best, bd = None, max_d
        cx, cy = int(x // self.CELL), int(y // self.CELL)
        seen = set()
        for a in (-1, 0, 1):
            for b in (-1, 0, 1):
                for k in self.grid.get((cx + a, cy + b), ()):
                    if k in seen:
                        continue
                    seen.add(k)
                    poly = self.polys[k]
                    for i in range(len(poly)):
                        (ax, ay), (bx, by) = poly[i], poly[(i + 1) % len(poly)]
                        dx, dy = bx - ax, by - ay
                        L2 = dx * dx + dy * dy
                        t = 0.0 if L2 < 1e-9 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2))
                        d = math.hypot(x - ax - dx * t, y - ay - dy * t)
                        if d < bd:
                            bd, best = d, k
        return best


def apply_heights(scenery: dict, ov: Optional[dict]) -> int:
    """Fill the heights OpenStreetMap doesn't have from Overture's (overture.py), in place:
    matched by OpenStreetMap way id, else by the footprint's centre. Returns how many."""
    if not ov or not scenery.get("buildings"):
        return 0
    blds = scenery["buildings"]
    todo = [b for b in blds if not b.get("hq")]
    if not todo:
        return 0
    lat0, lon0 = blds[0]["p"][0]
    f = Frame(lat0, lon0)
    polys = ov.get("polys") or []
    grid = _PolyGrid([[f.xy(a, o) for a, o in p[2]] for p in polys]) if polys else None
    ids = ov.get("osm") or {}
    n = 0
    for b in todo:
        got = ids.get(str(b.get("id"))) if b.get("id") is not None else None
        if got is None and grid is not None:
            k = grid.find(*_centre([f.xy(a, o) for a, o in b["p"]]))
            if k is not None:
                got = polys[k][:2]
        if not got or (got[0] is None and got[1] is None):
            continue
        h, fl = got
        tags = {"building": b.get("k", "yes")}
        if h is not None:
            tags["height"] = h
        else:
            tags["building:levels"] = fl
        if b.get("r"):
            tags["roof:shape"] = b["r"]
        if b.get("rh") is not None:
            tags["roof:height"] = b["rh"]
        if b.get("mh"):
            tags["min_height"] = b["mh"]
        d = building_dims(tags, b.get("k"))
        if d["h"] <= d["mh"] + 1.0:
            continue
        b["h"] = d["h"]
        if fl and "lv" not in b:
            b["lv"] = int(fl)
        if "rh" in d and "rh" not in b and b.get("r"):
            b["rh"] = d["rh"]
        b["ho"] = 1                   # height from Overture
        n += 1
    return n


# ----------------------------------------------------------------- roads --
_ROAD_W = {"motorway": 7.5, "trunk": 7.5, "primary": 7.0, "secondary": 6.6, "tertiary": 6.2,
           "unclassified": 5.4, "residential": 5.6, "living_street": 4.5, "service": 3.8, "track": 3.2,
           "cycleway": 2.8, "path": 2.2, "road": 6.0}
_GRAVEL = {"gravel", "fine_gravel", "compacted", "unpaved", "dirt", "ground", "earth", "pebblestone", "rock", "mud", "sand", "grass"}
_COBBLES = {"cobblestone", "sett", "unhewn_cobblestone", "paving_stones", "grass_paver"}


# Roads drawn beside the route, by how they look: painted (lines), plain (no paint), gravel, path
# (a cycle path or a pedestrian street: paler than a road).
SIDE_ROAD_KINDS = {
    "motorway": "painted", "trunk": "painted", "primary": "painted", "secondary": "painted",
    "tertiary": "painted", "motorway_link": "painted", "trunk_link": "painted",
    "primary_link": "painted", "secondary_link": "painted", "tertiary_link": "painted",
    "unclassified": "plain", "residential": "plain", "living_street": "plain", "road": "plain",
    "service": "plain", "pedestrian": "path", "cycleway": "path", "track": "gravel",
}
_NOT_DRAWN_SERVICE = {"parking_aisle", "driveway", "drive-through", "emergency_access"}


def road_width(tags: dict) -> float:
    w = _num(tags.get("width")) or _num(tags.get("est_width"))
    if w is None:
        lanes = _num(tags.get("lanes"))
        base = _ROAD_W.get(tags.get("highway", ""), 0)
        w = lanes * 3.1 + 0.4 if lanes else base or 6.0
        if tags.get("oneway") == "yes" and not lanes:
            w *= 0.65
    return max(2.4, min(10.0, w))


def surface_of(tags: dict) -> str:
    s = tags.get("surface", "")
    if s in _GRAVEL or (tags.get("highway") == "track" and s == ""):
        return "gravel"
    if s in _COBBLES:
        return "cobbles"
    return "paved"


# Roads with no painted lines as a rule: country lanes, streets, tracks (OSM lane_markings says
# otherwise where it's mapped).
_PLAIN_ROADS = {"unclassified", "residential", "living_street", "road", "service", "track", "cycleway", "path"}


def plain_road(tags: dict) -> bool:
    """No edge lines or centre dashes on this road: its lane_markings, else its class (a lane
    or street mapped with two lanes or more has them: OSM's lanes counts the marked ones)."""
    m = tags.get("lane_markings")
    if m in ("no", "yes"):
        return m == "no"
    return tags.get("highway", "") in _PLAIN_ROADS and not (_num(tags.get("lanes")) or 0) >= 2


def road_name(tags: dict) -> Optional[str]:
    """What a street sign would say: the road's name, its number (ref) with it or alone."""
    name = (tags.get("name") or "").strip()
    refs = [r.strip() for r in (tags.get("ref") or "").split(";") if r.strip()]
    # a number the name already says (as a whole word: "Route 123" doesn't say "12")
    refs = [r for r in refs if not re.search(r"(?<![\w-])" + re.escape(r) + r"(?![\w-])", name)]
    ref = " / ".join(refs)
    if name and ref:
        return f"{name} · {ref}"
    return name or ref or None


def _name_ranges(values: list, d: list) -> list:
    """Per-point names -> [[d0, d1, name], ...]: a street ends half-way to the next point
    with another name (or none), so the ranges meet and a one-point street has a length."""
    out = []
    n, i = len(values), 0
    while i < n:
        j = i
        while j + 1 < n and values[j + 1] == values[i]:
            j += 1
        if values[i] is not None:
            a = d[i] if i == 0 else (d[i - 1] + d[i]) / 2
            b = d[j] if j == n - 1 else (d[j] + d[j + 1]) / 2
            out.append([round(a, 1), round(b, 1), values[i]])
        i = j + 1
    return out


def _fill_gaps(values: list, d: list, max_gap: float) -> None:
    """Junctions and mapping seams leave a few points without a value: give them their
    neighbours' when the same value is on both sides and the gap is short."""
    i, n = 0, len(values)
    while i < n:
        if values[i] is None:
            j = i
            while j < n and values[j] is None:
                j += 1
            if 0 < i and j < n and values[i - 1] == values[j] and d[j] - d[i - 1] <= max_gap:
                for k in range(i, j):
                    values[k] = values[j]
            i = j
        else:
            i += 1


def _ranges(values: list, d: list, min_len: float = 0.0) -> list:
    """Per-point values -> [[d0, d1, value], ...] for runs of equal value."""
    out = []
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and values[j + 1] == values[i]:
            j += 1
        if values[i] is not None and d[j] - d[i] >= min_len:
            out.append([round(d[i], 1), round(d[j], 1), values[i]])
        i = j + 1
    return out


# ------------------------------------------------------------- assemble --
def build(route: dict, osm: dict, dem: Optional[Callable] = None) -> dict:
    """Turn raw Overpass data into route-relative scenery."""
    pts = route["points"]
    frame = Frame(pts[0][0], pts[0][1])
    idx = RouteIndex(pts, frame)
    d = [p[3] for p in pts]
    n = len(pts)
    ways = [e for e in osm.get("elements", []) if e.get("type") == "way" and e.get("geometry")]

    # --- the road under the route: nearest well-aligned highway segment at each point
    roads = []
    for w in ways:
        t = w.get("tags", {})
        if "highway" in t and t["highway"] not in ("footway", "steps", "pedestrian", "bridleway", "corridor", "proposed", "construction"):
            roads.append((t, [frame.xy(g["lat"], g["lon"]) for g in w["geometry"]], id(w)))
    grid: dict[tuple[int, int], list] = {}
    for ri, (_, xy, _id) in enumerate(roads):
        for k in range(len(xy) - 1):
            (ax, ay), (bx, by) = xy[k], xy[k + 1]
            steps = max(1, int(math.hypot(bx - ax, by - ay) // 20))   # every cell the segment crosses
            cells = {(int((ax + (bx - ax) * f / steps) // 40), int((ay + (by - ay) * f / steps) // 40)) for f in range(steps + 1)}
            for c in cells:
                grid.setdefault(c, []).append((ri, k))
    width, bridge, surface, names, tunnel = [None] * n, [None] * n, [None] * n, [None] * n, [None] * n
    plain = [None] * n
    ridden = set()          # the ways (objects) the route rides along: left out of the side roads
    for i in range(n):
        x, y = idx.p[i]
        hx, hy = idx.heading(min(i, n - 2))
        best, bd = None, 14.0
        cx, cy = int(x // 40), int(y // 40)
        for a in (-1, 0, 1):
            for b in (-1, 0, 1):
                for ri, k in grid.get((cx + a, cy + b), ()):
                    (ax, ay), (bx, by) = roads[ri][1][k], roads[ri][1][k + 1]
                    dx, dy = bx - ax, by - ay
                    L = math.hypot(dx, dy)
                    if L < 0.5 or abs((dx * hx + dy * hy) / L) < 0.8:    # must run along the route
                        continue
                    tt = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (L * L)))
                    dist = math.hypot(x - ax - dx * tt, y - ay - dy * tt)
                    if dist < bd:
                        bd, best = dist, ri
        if best is not None:
            t = roads[best][0]
            ridden.add(roads[best][2])
            width[i] = round(road_width(t) * 2) / 2          # half-metre steps keep the ranges few
            bridge[i] = True if t.get("bridge", "no") not in ("no", "") else None
            # through a hill (not under a building, nor a culvert): the terrain above isn't the road
            tunnel[i] = True if t.get("tunnel", "no") not in ("no", "", "building_passage", "culvert") else None
            surface[i] = surface_of(t)
            plain[i] = plain_road(t)
            names[i] = road_name(t)
    # fill short gaps (junctions, mapping seams) from the neighbours
    for arr in (width, surface, plain):
        last = None
        for i in range(n):
            if arr[i] is None:
                arr[i] = last
            else:
                last = arr[i]
    bridges = [[a, b] for a, b, _ in _ranges(bridge, d, min_len=8)]
    tunnels = [[a, b] for a, b, _ in _ranges(tunnel, d, min_len=20)]
    _fill_gaps(names, d, 60.0)

    # --- buildings: footprints in route-relative metres, ground height from the terrain.
    # Where a building is drawn in parts (Simple 3D Buildings: building:part ways inside the
    # outline), the parts are drawn instead of the outline.
    blds, outlines = [], []
    for w in ways:
        t = w.get("tags", {})
        part = "building" not in t and t.get("building:part") not in (None, "no")
        if not part and ("building" not in t or t.get("building") in ("no", "construction", "ruins", "demolished")):
            continue
        g = w["geometry"]
        if len(g) < 4:
            continue
        ring = [[round(gg["lat"], 7), round(gg["lon"], 7)] for gg in g[:-1]] if g[0] == g[-1] else \
            [[round(gg["lat"], 7), round(gg["lon"], 7)] for gg in g]
        xy = [frame.xy(a, b) for a, b in ring]
        near = None
        for x, y in xy:
            r = idx.nearest(x, y, BUILDING_RADIUS + 50)
            if r and (near is None or abs(r[1]) < abs(near[1])):
                near = r
        if near is None:
            continue
        b = building_record(t, ring, part)
        if w.get("id") is not None:
            b["id"] = w["id"]
        b["_n"], b["_xy"] = abs(near[1]), xy
        blds.append(b)
        if not part:
            outlines.append(b)
    parts = [b for b in blds if b.get("pt")]
    if parts and outlines:
        grid = _PolyGrid([o["_xy"] for o in outlines])
        for p in parts:
            k = grid.find(*_centre(p["_xy"]))
            if k is not None:
                p["_parent"] = outlines[k]
                outlines[k]["_drop"] = True
    # shops and cafés mapped as points: the ground-level building or part they stand in (or
    # just outside of, on the pavement) gets a shop front. An outline drawn as parts passes
    # its own shop tags to its parts on the ground.
    ground = [b for b in blds if not b.get("mh")]
    for o in outlines:
        if o.get("_drop") and o.get("sh"):
            for p in parts:
                if p.get("_parent") is o and not p.get("mh") and p.get("sh") not in ("food", "theatre"):
                    p["sh"] = o["sh"]
    if ground:
        # parts first: a point inside a part belongs to that part, not to its whole outline
        order = sorted(ground, key=lambda b: 0 if b.get("pt") else 1)
        gg = _PolyGrid([b["_xy"] for b in order])
        for e in osm.get("elements", []):
            if e.get("type") != "node" or "lat" not in e or "lon" not in e:
                continue
            t = e.get("tags", {})
            sh = shop_kind(t)
            if not sh or not _on_ground(t):
                continue
            k = gg.near(*frame.xy(e["lat"], e["lon"]), SHOP_NEAR_M)
            if k is None:
                continue
            b = order[k]
            if b.get("_drop"):         # an outline drawn as parts: its part on the ground nearest the point
                x, y = frame.xy(e["lat"], e["lon"])
                kids = [p for p in parts if p.get("_parent") is b and not p.get("mh")]
                if kids:
                    b = min(kids, key=lambda p: math.hypot(_centre(p["_xy"])[0] - x, _centre(p["_xy"])[1] - y))
            # a theatre in it wins (its front), then a café (the awning)
            if sh == "theatre" or b.get("sh") not in ("food", "theatre"):
                b["sh"] = sh
    # a church with its tower mapped beside it gets no tower of its own
    towers = [_centre(b["_xy"]) for b in blds if b["k"] in TOWER_KINDS]
    if towers:
        for b in blds:
            if b["k"] in CHURCHES and "tw" not in b:
                cx, cy = _centre(b["_xy"])
                if any(math.hypot(cx - x, cy - y) < 40 for x, y in towers):
                    b["tw"] = "no"
    blds.sort(key=lambda b: b["_n"])
    blds = blds[:MAX_BUILDINGS]
    if dem is not None and blds:
        lats = [b["p"][k % len(b["p"])][0] for b in blds for k in range(0, len(b["p"]), max(1, len(b["p"]) // 4))]
        lons = [b["p"][k % len(b["p"])][1] for b in blds for k in range(0, len(b["p"]), max(1, len(b["p"]) // 4))]
        try:
            hs = dem(lats, lons)
        except Exception:
            hs = None
        if hs:
            j = 0
            for b in blds:
                m = len(range(0, len(b["p"]), max(1, len(b["p"]) // 4)))
                b["g"] = round(min(hs[j:j + m]), 1)
                j += m
            for b in blds:          # a building's parts stand on the same ground
                par = b.get("_parent")
                if par is not None and "g" in par:
                    b["g"] = par["g"]
    blds = [b for b in blds if not b.get("_drop")]
    for b in blds:
        for k in ("_n", "_xy", "_parent", "_drop"):
            b.pop(k, None)

    # --- guardrails: mapped ones, plus the drop side of steep mountainsides
    rails = []
    for w in ways:
        t = w.get("tags", {})
        if t.get("barrier") != "guard_rail":
            continue
        proj = [idx.nearest(*frame.xy(g["lat"], g["lon"]), 30.0) for g in w["geometry"]]
        proj = [p for p in proj if p]
        if len(proj) >= 2:
            side = 1 if sum(p[1] for p in proj) > 0 else -1
            a, b = min(p[0] for p in proj), max(p[0] for p in proj)
            if b - a > 5:
                rails.append([round(a, 1), round(b, 1), side])
    if dem is not None:
        rails += steep_side_rails(pts, idx, dem, rails)
    rails.sort()

    return {
        "version": VERSION,
        "width": _ranges(width, d, min_len=0),
        "bridges": bridges,
        "tunnels": tunnels,
        "surface": [r for r in _ranges(surface, d) if r[2] != "paved"],
        "plain": [[a, b] for a, b, v in _ranges(plain, d, min_len=30) if v],
        "names": _name_ranges(names, d),
        "rails": rails,
        "buildings": blds,
        "roads": side_roads(ways, frame, idx, ridden, width),
        "rides": rides(osm.get("elements", []), frame, idx, dem),
        "power": power_lines(osm.get("elements", []), frame, idx, dem),
        "railways": railways(osm.get("elements", []), frame, idx, dem),
        **roadside(osm.get("elements", []), ways, frame, idx),
    }


def _object_kind(t: dict) -> Optional[str]:
    hw, am = t.get("highway"), t.get("amenity")
    if hw == "street_lamp":
        return "lamp"
    if hw == "traffic_signals":
        return "signals"
    if hw in ("stop", "give_way"):
        return hw
    if hw == "bus_stop" or t.get("public_transport") == "platform" and t.get("bus") == "yes":
        return "shelter" if t.get("shelter") == "yes" else "bus_stop"
    if am == "bench":
        return "bench"
    if am == "shelter" and t.get("shelter_type") in (None, "public_transport", "weather_shelter"):
        return "shelter"
    return None


def roadside(elements: list, ways: list, frame: "Frame", idx: "RouteIndex") -> dict:
    """What stands by the road: "objects" [[kind, lat, lon, side], ...] within ROADSIDE_RADIUS
    (kind: lamp, signals, stop, give_way, bench, bus_stop, shelter; side: +1 left of the route,
    -1 right), "barriers" [[kind, [[lat, lon], ...]], ...] (fence, wall, hedge: the pieces within
    ROADSIDE_RADIUS) and "crossings" [distance along the route, ...] (the marked ones on it)."""
    objects, crossings = [], []
    for e in elements:
        if e.get("type") != "node" or "lat" not in e or "lon" not in e:
            continue
        t = e.get("tags") or {}
        x, y = frame.xy(e["lat"], e["lon"])
        near = idx.nearest(x, y, ROADSIDE_RADIUS)
        if near is None:
            continue
        if t.get("highway") == "crossing":
            # on the road ridden (a crossing of the side road beside it is further off its centre)
            kind = t.get("crossing_ref") or t.get("crossing") or ""
            marks = t.get("crossing:markings")
            if marks != "no" and (kind in MARKED_CROSSINGS or marks not in (None, "no")) and abs(near[1]) < 2:
                crossings.append(round(near[0], 1))
            continue
        kind = _object_kind(t)
        if kind and len(objects) < MAX_ROADSIDE_OBJECTS:
            objects.append([kind, round(e["lat"], 7), round(e["lon"], 7), 1 if near[1] > 0 else -1])
    barriers, total = [], 0.0
    for w in ways:
        kind = BARRIERS.get((w.get("tags") or {}).get("barrier", ""))
        if not kind or total > MAX_BARRIER_M:
            continue
        run: list = []
        last = None

        def flush() -> None:
            nonlocal run
            if len(run) >= 2:
                barriers.append([kind, run])
            run = []
        for g in w["geometry"]:
            x, y = frame.xy(g["lat"], g["lon"])
            if idx.nearest(x, y, ROADSIDE_RADIUS) is not None:
                if run and last is not None:
                    total += math.hypot(x - last[0], y - last[1])      # what gets drawn: its length
                run.append([round(g["lat"], 7), round(g["lon"], 7)])
                last = (x, y)
                continue
            flush()
            last = None
        flush()
    crossings.sort()
    dedup = []
    for c in crossings:
        if not dedup or c - dedup[-1] > CROSSING_GAP:
            dedup.append(c)
    return {"objects": objects, "barriers": barriers, "crossings": dedup, "trees": mapped_trees(elements, ways, frame, idx)}


def _tree(t: dict, lat: float, lon: float) -> list:
    """[lat, lon, needle (1: needle-leaved), height (m, 0: not mapped)]"""
    needle = 1 if t.get("leaf_type") == "needleleaved" else 0
    h = _metres(t.get("height"))
    return [round(lat, 7), round(lon, 7), needle, round(h, 1) if h and 2 <= h <= 60 else 0]


def mapped_trees(elements: list, ways: list, frame: "Frame", idx: "RouteIndex") -> list:
    """The trees mapped within TREE_RADIUS of the route: single ones, and rows of them one
    every TREE_ROW_STEP metres."""
    out: list = []
    seen: set = set()          # 3 m cells with a tree in: a row's tree mapped on its own too isn't doubled

    def free(x: float, y: float) -> bool:
        cx, cy = int(x // 3), int(y // 3)
        if any((cx + a, cy + b) in seen for a in (-1, 0, 1) for b in (-1, 0, 1)):
            return False
        seen.add((cx, cy))
        return True

    for e in elements:
        if len(out) >= MAX_TREES:
            return out
        t = e.get("tags") or {}
        if e.get("type") == "node" and t.get("natural") == "tree" and "lat" in e and "lon" in e:
            x, y = frame.xy(e["lat"], e["lon"])
            if idx.nearest(x, y, TREE_RADIUS) is not None and free(x, y):
                out.append(_tree(t, e["lat"], e["lon"]))
    for w in ways:
        t = w.get("tags") or {}
        if t.get("natural") != "tree_row":
            continue
        g = w["geometry"]
        carry = 0.0
        for a, b in zip(g, g[1:]):
            (ax, ay), (bx, by) = frame.xy(a["lat"], a["lon"]), frame.xy(b["lat"], b["lon"])
            L = math.hypot(bx - ax, by - ay)
            k = carry
            while k <= L:
                f = k / L if L else 0.0
                lat, lon = a["lat"] + (b["lat"] - a["lat"]) * f, a["lon"] + (b["lon"] - a["lon"]) * f
                x, y = ax + (bx - ax) * f, ay + (by - ay) * f
                if idx.nearest(x, y, TREE_RADIUS) is not None and free(x, y):
                    if len(out) >= MAX_TREES:
                        return out
                    out.append(_tree(t, lat, lon))
                k += TREE_ROW_STEP
            carry = k - L
    return out


def side_roads(ways: list, frame: "Frame", idx: "RouteIndex", ridden: Optional[set] = None,
               widths: Optional[list] = None) -> list:
    """The other roads within SIDE_ROAD_RADIUS of the route (motorways and trunk roads within
    BIG_ROAD_RADIUS), as [look, width, [[lat, lon], ...]]
    polylines: what a rider sees at junctions and through towns. Pieces of a way that run along
    the route, within 14 m and 14° of it, are left out when they're the road being ridden (one
    of the `ridden` ways, by id(), or any without them) or would lie on it (`widths`: the road's at
    each route point); a road beside a cycle path the route takes stays. Pieces further than
    SIDE_ROAD_RADIUS (about) from the route are left out too; a road
    that meets or crosses the route keeps its piece to the centreline, under the ridden road,
    so the junction is filled. Bridges and tunnels are left out (they'd lie on the ground)."""
    out, total = [], 0
    # 50 m cells within SIDE_ROAD_RADIUS of the route (Overpass returns whole ways: a road
    # crossing the route can run on for kilometres)
    def cells(radius):
        reach = int(math.ceil(radius / idx.CELL))
        return {(cx + a, cy + b) for cx, cy in idx.grid for a in range(-reach, reach + 1) for b in range(-reach, reach + 1)}
    near_all, near_big = cells(SIDE_ROAD_RADIUS), None   # (motorways and trunks: BIG_ROAD_RADIUS)
    seen = set()                                        # a way in both queries comes twice
    for w in ways:
        t = w.get("tags", {})
        look = SIDE_ROAD_KINDS.get(t.get("highway", ""))
        if look is None or t.get("area") == "yes" or t.get("service") in _NOT_DRAWN_SERVICE:
            continue
        if w.get("id") is not None:
            if w["id"] in seen:
                continue
            seen.add(w["id"])
        if t.get("highway") in BIG_ROADS:
            near_big = near_big or cells(BIG_ROAD_RADIUS)
            near = near_big
        else:
            near = near_all
        if t.get("bridge", "no") not in ("no", "") or t.get("tunnel", "no") not in ("no", "") \
                or t.get("covered") == "yes" or (_num(t.get("layer")) or 0) != 0:
            continue
        if surface_of(t) == "gravel":
            look = "gravel"
        width = round(road_width(t) * 2) / 2
        geo = [(g["lat"], g["lon"]) for g in w["geometry"]]
        pieces, cur, end = [], [], None    # cur: the piece being kept; end: where its last bit ends

        def close():
            nonlocal cur
            if cur and end is not None and cur[-1] != end:
                cur.append(end)
            if len(cur) >= 2:
                pieces.append(cur)
            cur = []

        for k in range(len(geo) - 1):
            (la0, lo0), (la1, lo1) = geo[k], geo[k + 1]
            (ax, ay), (bx, by) = frame.xy(la0, lo0), frame.xy(la1, lo1)
            L = math.hypot(bx - ax, by - ay)
            m = max(1, int(math.ceil(L / 10)))           # 10 m bits: a way leaving the route is cut where it does

            def at(f):
                return [round(la0 + (la1 - la0) * f, 6), round(lo0 + (lo1 - lo0) * f, 6)]
            for q in range(m):
                f0, f1 = q / m, (q + 1) / m
                mx, my = ax + (bx - ax) * (f0 + f1) / 2, ay + (by - ay) * (f0 + f1) / 2
                drop = (int(math.floor(mx / idx.CELL)), int(math.floor(my / idx.CELL))) not in near
                r = None if drop else idx.nearest(mx, my, 14.0)
                if r is not None and idx.beyond_end(mx, my, r[2]):
                    r = None        # on past the route's first or last point: not the road ridden
                if r is not None and L > 0.1:
                    # running along the route, within 14°: the road ridden (a road branching off
                    # at a shallower angle than that loses its first few metres)
                    hx, hy = idx.heading(r[2])
                    drop = abs(((bx - ax) * hx + (by - ay) * hy) / L) > 0.97
                    if drop and ridden is not None and id(w) not in ridden:
                        rw = (widths[r[2]] if widths and r[2] < len(widths) else None) or 4.0
                        drop = abs(r[1]) < (width + rw) / 2 + 0.3     # beside the road ridden: kept
                if drop:
                    close()
                    continue
                if not cur:
                    cur = [at(f0)]
                end = at(f1)
            if cur and cur[-1] != end:
                cur.append(end)                          # the way's vertex (a straight segment needs no more)
        close()
        for pc in pieces:
            if total + len(pc) > MAX_SIDE_ROAD_POINTS:
                return out
            total += len(pc)
            out.append([look, width, pc])
    return out


def steep_side_rails(pts: list, idx: RouteIndex, dem: Callable, mapped: list) -> list:
    """Where the ground beside the road falls away steeply (a mountainside), put a rail
    on that side, as on real mountain roads."""
    step = 3                      # every 30 m
    sample = list(range(0, len(pts) - 1, step))
    lats, lons = [], []
    for i in sample:
        hx, hy = idx.heading(i)
        nx, ny = -hy, hx          # left
        for off in (10.0, -10.0):
            lats.append(pts[i][0] + ny * off / M_LAT)
            lons.append(pts[i][1] + nx * off / idx.f.kx)
    try:
        hs = dem(lats, lons)
    except Exception:
        return []
    if not hs:
        return []
    side_at = []
    for k, i in enumerate(sample):
        road = pts[i][2]
        left, right = hs[2 * k] - road, hs[2 * k + 1] - road
        # a drop of 4 m within 10 m of the centreline (40%), with the other side not lower
        s = None
        if left < -4 and left < right - 2:
            s = 1
        elif right < -4 and right < left - 2:
            s = -1
        side_at.append(s)
    out = []
    i = 0
    while i < len(sample):
        s = side_at[i]
        if s is None:
            i += 1
            continue
        j = i
        while j + 1 < len(sample) and side_at[j + 1] == s:
            j += 1
        a, b = pts[sample[i]][3] - 10, pts[min(len(pts) - 1, sample[j] + step)][3]
        if b - a >= 40 and not any(m[2] == s and m[0] < b and m[1] > a for m in mapped):
            out.append([round(max(0.0, a), 1), round(b, 1), s])
        i = j + 1
    return out


# ----------------------------------------------------------------- cache --
_failed: dict[str, float] = {}


def retry_in(rid: str) -> Optional[float]:
    """Seconds until a route whose download failed can be asked for again; None if it didn't fail."""
    t = _failed.get(rid)
    if t is None:
        return None
    return max(5.0, RETRY_FAILED_S - (time.time() - t))


def cache_path(cache_dir: Path, rid: str) -> Path:
    return cache_dir / "osm" / f"{rid}.json"


def load(cache_dir: Path, rid: str) -> Optional[dict]:
    p = cache_path(cache_dir, rid)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if data.get("version") == VERSION else None
    except (OSError, ValueError):
        return None


def fetch(route: dict, cache_dir: Path, dem: Optional[Callable] = None,
          urls: list[str] = OVERPASS) -> Optional[dict]:
    """Cached scenery for a route, downloading it the first time (blocking: run in a thread)."""
    rid = route["id"]
    got = load(cache_dir, rid)
    if got is not None:
        return got
    if time.time() - _failed.get(rid, 0) < RETRY_FAILED_S:
        return None
    try:
        raw = overpass(query_text(route["points"]), urls)
        data = build(route, raw, dem)
    except Exception as e:
        log.warning("no OpenStreetMap scenery for %s: %s", route.get("name", rid), e)
        _failed[rid] = time.time()
        return None
    p = cache_path(cache_dir, rid)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_private(p, json.dumps(data, separators=(",", ":")))      # whole or not at all: riders share it
    log.info("scenery for %s: %d buildings, %d rails, %d bridges", route.get("name", rid),
             len(data["buildings"]), len(data["rails"]), len(data["bridges"]))
    return data


OVERTURE_KIND = "yes"        # a footprint from elsewhere: a building of no particular kind


def add_buildings(scenery: dict, ov: Optional[dict], route: dict, dem: Optional[Callable] = None) -> int:
    """Add, in place, the buildings OpenStreetMap doesn't map that Overture has from other
    sources (national cadastres such as Spain's, footprints traced from imagery by Microsoft and
    Google): those within BUILDING_RADIUS of the route that touch no mapped building. Their
    height or floor count when Overture knows it, else the usual guess. Returns how many."""
    polys = [p for p in (ov or {}).get("polys") or [] if not (len(p) > 3 and p[3])]
    if not polys or not route.get("points"):
        return 0
    blds = scenery.setdefault("buildings", [])
    pts = route["points"]
    frame = Frame(pts[0][0], pts[0][1])
    idx = RouteIndex(pts, frame)
    mapped = [[frame.xy(a, o) for a, o in b["p"]] for b in blds if b.get("p")]
    mgrid = _PolyGrid(mapped) if mapped else None
    cand = []
    for h, fl, ring, *_ in polys:
        if len(ring) < 3:
            continue
        xy = [frame.xy(a, o) for a, o in ring]
        cx, cy = _centre(xy)
        near = idx.nearest(cx, cy, BUILDING_RADIUS)
        if near is None:
            continue
        if mgrid is not None and (mgrid.find(cx, cy) is not None or any(mgrid.find(x, y) is not None for x, y in xy)):
            continue                  # mapped already (or partly: OpenStreetMap's wins)
        cand.append((abs(near[1]), h, fl, ring, xy))
    if not cand:
        return 0
    if mapped:                        # a mapped building inside a footprint: that one too
        cgrid = _PolyGrid([c[4] for c in cand])
        inside = {cgrid.find(*_centre(m)) for m in mapped} - {None}
        cand = [c for k, c in enumerate(cand) if k not in inside]
    cand.sort(key=lambda c: c[0])
    cand = cand[:max(0, MAX_BUILDINGS - len(blds))]
    new = []
    for _, h, fl, ring, _xy in cand:
        tags = {"building": OVERTURE_KIND}
        if h is not None:
            tags["height"] = h
        elif fl is not None:
            tags["building:levels"] = fl
        b = building_record(tags, ring)
        b["ov"] = 1                   # the footprint from Overture
        new.append(b)
    if dem is not None and new:
        corners = [[b["p"][k] for k in range(0, len(b["p"]), max(1, len(b["p"]) // 4))] for b in new]
        try:
            hs = dem([c[0] for cs in corners for c in cs], [c[1] for cs in corners for c in cs])
        except Exception:
            hs = None
        if hs:
            j = 0
            for b, cs in zip(new, corners):
                b["g"] = round(min(hs[j:j + len(cs)]), 1)
                j += len(cs)
    blds.extend(new)
    # nearest the road first, whatever their source (the 3D view draws the first ones it can)
    def dist(b):
        r = idx.nearest(*_centre([frame.xy(a, o) for a, o in b["p"]]), BUILDING_RADIUS + 60)
        return abs(r[1]) if r else BUILDING_RADIUS + 60
    blds.sort(key=dist)
    return len(new)


def with_heights(route: dict, data: Optional[dict], cache_dir: Path, dem: Optional[Callable] = None) -> Optional[dict]:
    """The scenery with the building heights OpenStreetMap lacks filled from Overture Maps, and
    the buildings it doesn't map at all added from there (overture.py; cached per route).
    Offline, or when Overture can't be read, the scenery as it is."""
    if not data:
        return data
    from . import overture
    pts = route["points"]
    frame = Frame(pts[0][0], pts[0][1])
    idx = RouteIndex(pts, frame)

    def keep(lat, lon):
        return idx.nearest(*frame.xy(lat, lon), BUILDING_RADIUS + 50) is not None
    try:
        ov = overture.heights(route["id"], _corridor(pts), BUILDING_RADIUS + 50, keep, cache_dir)
        n = apply_heights(data, ov)
        if n:
            data["overture"] = n
        added = add_buildings(data, ov, route, dem)
        if added:
            data["overture_added"] = added
    except Exception as e:          # never lose the scenery over the heights
        log.warning("Overture heights not applied: %s", e)
    return data


def surface_at(scenery: Optional[dict], d: float) -> str:
    if not scenery:
        return "paved"
    for a, b, s in scenery.get("surface", ()):
        if a <= d <= b:
            return s
    return "paved"
