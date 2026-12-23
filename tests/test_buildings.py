"""Buildings in 3D: OpenStreetMap's Simple 3D Buildings tags normalised on the server (osm.py),
heights filled from Overture Maps (overture.py, read here from a PMTiles archive built in the
test), and the roof / facade geometry in simbici/web/buildings.js under node."""
import gzip
import json
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from simbici import osm, overture

ROOT = Path(__file__).resolve().parent.parent
LAT0, LON0 = 40.0, -0.05
M_LAT = 111_320.0
KX = osm.Frame(LAT0, LON0).kx


def at(north, east=0.0):
    return LAT0 + north / M_LAT, LON0 + east / KX


def route():
    pts = [[*at(i * 10), 30.0, i * 10.0] for i in range(51)]      # 500 m north
    return {"id": "bld001", "name": "Town", "points": pts}


def square(n, e, size=10):
    return [at(n, e), at(n, e + size), at(n + size, e + size), at(n + size, e), at(n, e)]


def way(wid, nodes, **tags):
    return {"type": "way", "id": wid, "tags": tags, "geometry": [{"lat": a, "lon": b} for a, b in nodes]}


# ----------------------------------------------------------- tag parsing --
def test_colours_and_materials():
    assert osm.colour("#ABC") == "#aabbcc" and osm.colour("aabbcc") == "#aabbcc" and osm.colour("#A0B1C2") == "#a0b1c2"
    assert osm.colour("White") == "#f2f2ee" and osm.colour("light grey") == "#c8c8c8" and osm.colour("dark_gray") == "#5a5a5a"
    assert osm.colour("chartreuse-ish") is None and osm.colour("#12") is None and osm.colour(None) is None
    assert osm.wall_material("brick") == "brick" and osm.wall_material("sandstone") == "stone"
    assert osm.wall_material("timber_framing") == "wood" and osm.wall_material("render") == "plaster"
    assert osm.wall_material("glass") == "glass" and osm.wall_material("steel") == "metal"
    assert osm.wall_material("reinforced_concrete") == "concrete" and osm.wall_material("brick;stone") == "brick"
    assert osm.wall_material("cheese") is None
    assert osm.roof_material("roof_tiles") == "tiles" and osm.roof_material("slate") == "slate"
    assert osm.roof_material("metal") == "metal" and osm.roof_material("copper") == "copper"
    assert osm.roof_material("concrete") == "flat" and osm.roof_material("asphalt_shingle") == "shingle"
    assert osm.roof_material("thatch") == "thatch" and osm.roof_material("glass") == "glass"


def test_roof_shapes():
    for s in ("flat", "gabled", "hipped", "half-hipped", "pyramidal", "skillion", "dome", "onion",
              "gambrel", "round", "mansard"):
        assert osm.roof_shape({"roof:shape": s}) == s
    assert osm.roof_shape({"roof:shape": "Gabled"}) == "gabled"
    assert osm.roof_shape({"roof:shape": "pyramid"}) == "pyramidal"
    assert osm.roof_shape({"roof:shape": "lean_to"}) == "skillion"
    assert osm.roof_shape({"roof:shape": "saltbox"}) == "gabled"
    assert osm.roof_shape({"roof:shape": "side_hipped"}) == "half-hipped"
    assert osm.roof_shape({"roof:shape": "cone"}) == "pyramidal"
    assert osm.roof_shape({"roof:shape": "barrel"}) == "round"
    assert osm.roof_shape({"roof:shape": "spaceship"}) is None and osm.roof_shape({}) is None


def test_heights_from_levels_heights_and_min_height():
    d = osm.building_dims({"building": "apartments", "building:levels": "5"})
    assert d == {"h": 15.6, "mh": 0.0, "hq": True, "lv": 5}
    # a height includes the roof: the walls stop below it
    d = osm.building_dims({"building": "house", "height": "9", "roof:shape": "gabled", "roof:height": "3"})
    assert d["h"] == 6.0 and d["rh"] == 3.0
    d = osm.building_dims({"building": "house", "height": "10 m", "roof:shape": "hipped"})
    assert d["h"] == 7.0 and d["rh"] == 3.0
    assert osm.building_dims({"building": "house", "height": "30 ft"})["h"] == 9.1
    assert osm.building_dims({"building": "house", "height": "12,5"})["h"] == 12.5
    # roof:levels make the roof's height
    d = osm.building_dims({"building": "house", "building:levels": "2", "roof:levels": "1", "roof:shape": "gabled"})
    assert d["h"] == 6.6 and d["rh"] == 3.0 and d["lv"] == 2
    # flat roofs have no height
    assert osm.building_dims({"building": "yes", "roof:shape": "flat", "roof:height": "2"})["rh"] == 0.0
    # parts that start above the ground: min_height, or building:min_level storeys up
    d = osm.building_dims({"building:part": "yes", "height": "40", "min_height": "25"})
    assert d["h"] == 40.0 and d["mh"] == 25.0
    d = osm.building_dims({"building:part": "yes", "building:levels": "6", "building:min_level": "4"})
    assert d["h"] == 18.0 and d["mh"] == 12.0
    # commercial storeys are taller; unmapped: typical for the kind; nonsense ignored
    assert osm.building_dims({"building": "office", "building:levels": "4"})["h"] == 14.6
    assert osm.building_dims({"building": "church"})["h"] == 12.0
    assert osm.building_dims({"building": "bell_tower"})["h"] == 20.0
    d = osm.building_dims({"building": "house", "height": "-3", "building:levels": "lots"})
    assert d["h"] == 5.5 and not d["hq"]
    assert osm.building_dims({"building": "house", "min_height": "50", "height": "20"})["mh"] == 19.0


def test_building_record():
    ring = [[40.0, 0.0], [40.0, 0.0001], [40.0001, 0.0001]]
    b = osm.building_record({"building": "house", "roof:shape": "hipped", "roof:colour": "red", "building:colour": "#fff",
                             "building:material": "brick", "roof:material": "roof_tiles", "roof:orientation": "across",
                             "roof:direction": "NNE", "building:levels": "2"}, ring)
    assert b["r"] == "hipped" and b["rc"] == "#b03a2e" and b["wc"] == "#ffffff" and b["wm"] == "brick"
    assert b["rm"] == "tiles" and b["ro"] == "across" and b["lv"] == 2 and b["hq"] == 1 and "rd" not in b
    assert osm.building_record({"building": "yes", "roof:direction": "-90"}, ring)["rd"] == 270
    church = osm.building_record({"building": "church", "tower:type": "bell_tower"}, ring)
    assert church["tw"] == "bell" and church["k"] == "church" and "hq" not in church
    assert osm.building_record({"building": "cathedral", "steeple": "spire"}, ring)["tw"] == "spire"
    part = osm.building_record({"building:part": "tower", "height": "30", "min_height": "10"}, ring, part=True)
    assert part["pt"] == 1 and part["k"] == "tower" and part["mh"] == 10.0 and part["h"] == 30.0


def test_parts_replace_their_outline_and_towers():
    raw = {"elements": [
        way(1, [at(-5), at(505)], highway="residential"),
        way(10, square(100, 20, 20), building="church"),                       # drawn in parts
        way(11, square(102, 22, 8), **{"building:part": "yes", "height": "12", "roof:shape": "gabled"}),
        way(12, square(112, 22, 6), **{"building:part": "tower", "height": "30", "roof:shape": "pyramidal"}),
        way(20, square(300, 20, 20), building="church"),                        # its tower beside it
        way(21, square(300, 42, 5), building="bell_tower"),
        way(30, square(400, 20, 20), building="church"),                        # on its own
    ]}
    s = osm.build(route(), raw, lambda la, lo: [30.0 + i * 0.01 for i in range(len(la))])
    ids = {b["id"]: b for b in s["buildings"] if "id" in b}
    assert 10 not in ids and ids[11]["pt"] == 1 and ids[12]["k"] == "tower" and ids[12]["r"] == "pyramidal"
    assert ids[11]["g"] == ids[12]["g"]                       # parts stand on their building's ground
    assert ids[20]["tw"] == "no" and "tw" not in ids[30]
    assert all(not k.startswith("_") for b in s["buildings"] for k in b)
    assert "building:part" in osm.query_text(route()["points"])


# -------------------------------------------------------------- Overture --
def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _field(f, wt, payload):
    if wt == 0:
        return _varint(f << 3) + _varint(payload)
    return _varint(f << 3 | 2) + _varint(len(payload)) + payload


def _zz(n):
    return (n << 1) ^ (n >> 31)


def _mvt(features, z, x, y, name="building", lines=False):
    """A vector tile with a "building" layer (or `name`): features = [(props, [(lat, lon), ...])],
    polygons (or lines)."""
    keys, vals, feats = [], [], b""
    n, extent = 1 << z, 4096
    import math
    for props, ring in features:
        tags = []
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            if v not in vals:
                vals.append(v)
            tags += [keys.index(k), vals.index(v)]
        px = []
        for lat, lon in ring:
            fx = (lon + 180) / 360 * n
            fy = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
            px.append((round((fx - x) * extent), round((fy - y) * extent)))
        geom, cx, cy = [1 | 1 << 3], 0, 0
        geom += [_zz(px[0][0]), _zz(px[0][1])]
        cx, cy = px[0]
        geom.append(2 | (len(px) - 1) << 3)
        for qx, qy in px[1:]:
            geom += [_zz(qx - cx), _zz(qy - cy)]
            cx, cy = qx, qy
        if not lines:
            geom.append(7 | 1 << 3)
        f = _field(2, 2, b"".join(_varint(t) for t in tags)) + _field(3, 0, 2 if lines else 3) + \
            _field(4, 2, b"".join(_varint(g) for g in geom))
        feats += _field(2, 2, f)

    def value(v):
        if isinstance(v, str):
            return _field(1, 2, v.encode())
        if isinstance(v, bool):
            return _field(7, 0, int(v))
        if isinstance(v, int):
            return _field(5, 0, v)
        return _varint(3 << 3 | 1) + struct.pack("<d", v)
    layer = _field(15, 0, 2) + _field(1, 2, name.encode()) + feats + \
        b"".join(_field(3, 2, k.encode()) for k in keys) + b"".join(_field(4, 2, value(v)) for v in vals) + _field(5, 0, extent)
    return _field(3, 2, layer)


def _pmtiles(tiles: dict) -> bytes:
    """A PMTiles v3 archive (gzip) with the given {(z, x, y): bytes}, root directory only."""
    ents = sorted((overture.tile_id(*k), gzip.compress(v)) for k, v in tiles.items())
    data, offs, off = b"", [], 0
    for _, blob in ents:
        offs.append(off)
        data += blob
        off += len(blob)
    d = _varint(len(ents))
    last = 0
    for tid, _ in ents:
        d += _varint(tid - last)
        last = tid
    d += b"".join(_varint(1) for _ in ents) + b"".join(_varint(len(b)) for _, b in ents)
    d += b"".join(_varint(o + 1) for o in offs)
    root = gzip.compress(d)
    root_off, data_off = 127, 127 + len(root)
    head = b"PMTiles" + bytes([3]) + struct.pack("<QQQQQQQQQQQ", root_off, len(root), 0, 0, 0, 0, data_off, len(data),
                                                    len(ents), len(ents), len(ents))
    head += bytes([1, 2, 2, 1, 0, 14]) + b"\0" * (127 - len(head) - 6)
    return head + root + data


def test_pmtiles_ids_and_reading():
    assert [overture.tile_id(0, 0, 0), overture.tile_id(1, 0, 0), overture.tile_id(1, 0, 1),
            overture.tile_id(1, 1, 1), overture.tile_id(1, 1, 0)] == [0, 1, 2, 3, 4]
    assert overture.tile_id(2, 0, 0) == 5
    x, y = overture.tile_xy(*at(0))
    mvt = _mvt([({"height": 21.5, "@geometry_source": "OpenStreetMap",
                  "sources": '[{"record_id":"w77@3","dataset":"OpenStreetMap"}]'}, [at(0, 0), at(0, 5), at(5, 5), at(0, 0)]),
                ({"num_floors": 4, "@geometry_source": "Instituto Geográfico Nacional (España)"},
                 [at(50, 20), at(50, 40), at(70, 40), at(70, 20), at(50, 20)]),
                ({"@geometry_source": "OpenStreetMap", "sources": "[]"}, [at(0, 0), at(0, 5), at(5, 5), at(0, 0)]),
                ({"@geometry_source": "Microsoft ML Buildings"}, [at(80, 0), at(80, 9), at(88, 9), at(88, 0), at(80, 0)])],
               overture.ZOOM, x, y)
    blob = _pmtiles({(overture.ZOOM, x, y): mvt})
    arc = overture.Archive("mem://a", lambda url, o, n: blob[o:o + n])
    got = overture.buildings_in_tile(arc.tile(overture.ZOOM, x, y), overture.ZOOM, x, y)
    assert len(got) == 3                     # OpenStreetMap's own without a height is left out
    assert got[0]["osm"] == 77 and got[0]["h"] == 21.5 and "ring" not in got[0]
    assert got[1]["osm"] is None and got[1]["f"] == 4 and abs(got[1]["ring"][0][0] - at(50)[0]) < 1e-5
    assert got[2]["h"] is None and got[2]["f"] is None and len(got[2]["ring"]) >= 4   # a traced footprint
    assert arc.tile(overture.ZOOM, x + 5, y) is None


def test_heights_filled_from_overture(tmp_path, monkeypatch):
    x, y = overture.tile_xy(*at(0))
    tiles = {}
    for tx, ty in overture.tiles_for([at(0), at(500)], 300):
        tiles[(overture.ZOOM, tx, ty)] = b""
    tiles[(overture.ZOOM, x, y)] = _mvt([
        ({"height": 18.0, "@geometry_source": "OpenStreetMap", "sources": '[{"record_id":"w101@1"}]'},
         [at(100, 20), at(100, 30), at(110, 30), at(100, 20)]),
        ({"num_floors": 6, "@geometry_source": "Instituto Geográfico Nacional (España)"},
         [at(198, 18), at(198, 34), at(214, 34), at(214, 18), at(198, 18)]),
        ({"height": 50.0, "@geometry_source": "OpenStreetMap", "sources": '[{"record_id":"w103@1"}]'},
         [at(300, 20), at(300, 30), at(310, 30), at(300, 20)]),
        # not in OpenStreetMap: a house traced from imagery (added), one with its floors (added),
        # one too far from the road, one overlapping a mapped building, one around a mapped one
        ({"@geometry_source": "Microsoft ML Buildings"}, [at(150, 30), at(150, 42), at(160, 42), at(160, 30), at(150, 30)]),
        ({"num_floors": 3, "@geometry_source": "Instituto Geográfico Nacional (España)"},
         [at(250, -40), at(250, -25), at(262, -25), at(262, -40), at(250, -40)]),
        ({"@geometry_source": "Microsoft ML Buildings"}, [at(150, 400), at(150, 410), at(160, 410), at(160, 400), at(150, 400)]),
        ({"@geometry_source": "Microsoft ML Buildings"}, [at(405, 25), at(405, 40), at(415, 40), at(415, 25), at(405, 25)]),
        ({"@geometry_source": "Microsoft ML Buildings"}, [at(395, 15), at(395, 35), at(415, 35), at(415, 15), at(395, 15)]),
    ], overture.ZOOM, x, y)
    blob = _pmtiles(tiles)
    calls = []

    def fake_range(url, o, n):
        calls.append(o)
        return blob[o:o + n]
    monkeypatch.setattr(overture, "_range", fake_range)
    monkeypatch.setattr(overture, "latest_url", lambda: "https://example.invalid/b.pmtiles")
    monkeypatch.setattr(overture, "_failed", {})
    raw = {"elements": [way(101, square(100, 20), building="house"),
                        way(102, square(200, 20), building="apartments"),
                        way(103, square(300, 20), building="house", height="7"),   # mapped: kept
                        way(104, square(400, 20), building="house")]}              # nothing known
    s = osm.build(route(), raw, None)
    s = osm.with_heights(route(), s, tmp_path)
    ids = {b["id"]: b for b in s["buildings"] if "id" in b}
    assert ids[101]["h"] == 18.0 and ids[101]["ho"] == 1
    assert ids[102]["h"] == 18.6 and ids[102]["lv"] == 6 and ids[102]["ho"] == 1
    assert ids[103]["h"] == 7.0 and "ho" not in ids[103]
    assert ids[104]["h"] == 5.5 and "ho" not in ids[104]
    assert s["overture"] == 2
    added = [b for b in s["buildings"] if b.get("ov")]
    assert s["overture_added"] == 2 and len(added) == 2 and all("id" not in b for b in added)
    by_lat = sorted(added, key=lambda b: b["p"][0][0])
    assert by_lat[0]["h"] == 5.5 and by_lat[0]["k"] == "yes"            # the usual guess
    assert by_lat[1]["lv"] == 3 and by_lat[1]["h"] > 8                   # its floors
    cached = json.loads(overture.cache_path(tmp_path, "bld001").read_text(encoding="utf-8"))
    assert cached["osm"]["101"] == [18.0, None] and len(cached["polys"]) == 5
    n = len(calls)
    osm.with_heights(route(), osm.build(route(), raw, None), tmp_path)
    assert len(calls) == n                                # from the cache

    # offline: the scenery comes back unchanged, and the download isn't retried right away
    def down(url, o, n):
        calls.append(o)
        raise OSError("offline")
    monkeypatch.setattr(overture, "_range", down)
    r2 = {**route(), "id": "bld002"}
    s2 = osm.with_heights(r2, osm.build(r2, raw, None), tmp_path)
    assert {b["id"]: b["h"] for b in s2["buildings"] if "id" in b}[101] == 5.5 and "overture" not in s2
    assert not any(b.get("ov") for b in s2["buildings"])
    n = len(calls)
    osm.with_heights(r2, osm.build(r2, raw, None), tmp_path)
    assert len(calls) == n


def test_range_requests_refuse_a_whole_file(monkeypatch):
    class Full:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=None):
            raise AssertionError("must not read a whole archive")
    monkeypatch.setattr(overture.urllib.request, "urlopen", lambda req, timeout=None: Full())
    with pytest.raises(OSError):
        overture._range("https://example.invalid/x", 0, 10)


# ------------------------------------------------------------------- JS --
@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_building_geometry_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/buildings.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "window rows match storeys" in r.stdout
