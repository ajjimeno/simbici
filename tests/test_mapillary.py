"""Street furniture from Mapillary's detections: kinds, one per thing, merged with what
OpenStreetMap maps, cached, without the network (and the token never in a URL)."""
import json

import pytest

from simbici import mapillary as M, osm

LAT0, LON0 = -37.0, 146.0
M_LAT = 111_320.0
KX = M_LAT * 0.7986355100472928      # cos(37°)


def north(m, east=0.0):
    return LAT0 + m / M_LAT, LON0 + east / KX


def route():
    pts = [[*north(i * 10), 500.0, i * 10.0] for i in range(101)]   # 1 km straight north
    return {"id": "r1", "name": "Test", "points": pts}


def feat(value, m, east):
    lat, lon = north(m, east)
    return {"object_value": value, "geometry": {"type": "Point", "coordinates": [lon, lat]}}


def test_kinds():
    assert M.kind_of("object--street-light") == "lamp"
    assert M.kind_of("object--traffic-light--general-upright-side") == "signals"
    assert M.kind_of("regulatory--stop--g1") == "stop"
    assert M.kind_of("regulatory--yield--g1") == "give_way"
    assert M.kind_of("regulatory--maximum-speed-limit-30--g3") == "sign"
    assert M.kind_of("warning--curve-left--g1") == "warning"
    assert M.kind_of("regulatory--no-entry--g1") == "no_entry"
    assert M.kind_of("regulatory--one-way-right--g3") == "one_way"
    assert M.kind_of("regulatory--one-way-left--g3") == "one_way_left"
    assert M.kind_of("object--support--utility-pole") == "pole"
    assert M.kind_of("object--fire-hydrant") == "hydrant"
    assert M.kind_of("object--trash-can") == "bin"
    assert M.kind_of("object--junction-box") == "cabinet"
    assert M.kind_of("marking--discrete--crosswalk-zebra") == "crossing"
    for v in ("object--sign--store", "object--traffic-sign--back", "object--traffic-sign--front",
              "regulatory--texts-four-lines--g1", "regulatory--parking-restrictions--g2", "object--manhole", "", None):
        assert M.kind_of(v) is None


def test_one_per_thing():
    raw = [feat("object--traffic-light--general-upright-front", 100, 5),
           feat("object--traffic-light--general-upright-side", 106, 7),     # the same light from the side
           feat("object--traffic-light--general-upright", 150, 5),          # the next one
           feat("object--support--utility-pole", 200, 6),
           feat("object--support--utility-pole", 201, 6),                    # seen twice
           feat("object--support--utility-pole", 212, 9),                    # placed 12 m off: the same
           feat("object--support--utility-pole", 240, 6),
           feat("object--fire-hydrant", 200, 6),                             # another kind: kept
           feat("object--sign--store", 300, 6),
           {"object_value": "object--street-light", "geometry": {"type": "Point", "coordinates": ["x", 1]}},
           {"object_value": "object--street-light"}]
    got = M.detections(raw)
    assert sorted(o[0] for o in got) == ["hydrant", "pole", "pole", "signals", "signals"]


def test_duplicates_across_cells_and_bad_points():
    # 27.8 m apart, either side of a cell border: one hydrant (Codex's case)
    raw = [{"object_value": "object--fire-hydrant", "geometry": {"type": "Point", "coordinates": [120, 45.00003]}},
           {"object_value": "object--fire-hydrant", "geometry": {"type": "Point", "coordinates": [120, 45.00028]}},
           {"object_value": "object--fire-hydrant", "geometry": {"type": "Point", "coordinates": [float("nan"), 45]}}]
    assert len(M.detections(raw)) == 1


def test_same_radius_fits_the_grid():
    # a duplicate further than the grid's cell would be missed
    assert max(M.SAME.values()) <= M._CELL and M.SAME_DEFAULT <= M._CELL


def test_merge_leaves_out_what_osm_maps():
    sc = {"objects": [["lamp", *north(100, 6), -1]], "crossings": [300.0]}
    objs = M.detections([
        feat("object--street-light", 104, 5),        # OpenStreetMap's lamp, seen
        feat("object--street-light", 200, 5),        # one OpenStreetMap lacks: right of the road
        feat("object--support--utility-pole", 250, -7),   # left
        feat("object--bench", 500, 300),             # far off the road
        feat("marking--discrete--crosswalk-zebra", 302, 1),   # the crossing OpenStreetMap maps
        feat("marking--discrete--crosswalk-zebra", 600, 2),   # a new one
        feat("marking--discrete--crosswalk-zebra", 700, 20),  # on a side street
    ])
    n = M.merge(sc, objs, route())
    assert n == 3
    kinds = [(o[0], o[3]) for o in sc["objects"]]
    assert kinds == [("lamp", -1), ("lamp", -1), ("pole", 1)]
    assert len(sc["crossings"]) == 2 and abs(sc["crossings"][1] - 600) < 3


def test_boxes_follow_the_route():
    cells = M._boxes(route()["points"], 60)
    # 1 km north, ~0.009°: three or four rows of 0.004° boxes, one or two columns
    assert 3 <= len(cells) <= 12


def test_fetch_caches_and_keeps_the_token_out_of_the_url(tmp_path, monkeypatch):
    seen = []

    class Resp:
        def __init__(self, body): self.body = body
        def read(self): return self.body
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def urlopen(req):
        seen.append(req)
        return Resp(json.dumps({"data": [feat("object--street-light", 200, 5)]}).encode())
    monkeypatch.setattr(M, "_open", urlopen)
    objs = M.fetch(route(), "SECRET", tmp_path, 60)
    assert objs and objs[0][0] == "lamp"
    assert seen and all("SECRET" not in r.full_url for r in seen)
    assert all(r.get_header("Authorization") == "OAuth SECRET" for r in seen)
    n = len(seen)
    assert M.fetch(route(), "SECRET", tmp_path, 60) == objs and len(seen) == n     # from the cache
    assert "SECRET" not in M.cache_path(tmp_path, "r1").read_text(encoding="utf-8")


def test_failure_keeps_the_scenery(tmp_path, monkeypatch):
    def urlopen(req):
        raise OSError("offline")
    monkeypatch.setattr(M, "_open", urlopen)
    M._failed.clear()
    sc = {"objects": [], "crossings": []}
    assert M.with_furniture(route(), sc, "tok", tmp_path) is sc and "mapillary" not in sc
    assert M.with_furniture(route(), sc, "", tmp_path) is sc        # no token: nothing asked


def test_js_draws_every_kind():
    from pathlib import Path
    import re
    src = (Path(osm.__file__).parent / "web" / "roadside.js").read_text(encoding="utf-8")
    kinds = re.search(r"OBJECT_KINDS = \[([^\]]*)\]", src).group(1)
    js = set(re.findall(r"'(\w+)'", kinds))
    world = (Path(osm.__file__).parent / "web" / "world.js").read_text(encoding="utf-8")
    for k in js:
        assert re.search(rf"\n\s+{k}: (na \? \[|\[|oneWay\()", world), f"no model for {k}"
    for k in ("lamp", "signals", "stop", "give_way", "bench", "sign", "warning", "no_entry", "one_way",
              "pole", "hydrant", "bin", "cabinet"):
        assert k in js


def test_redirects_are_not_followed():
    """urllib would send the Authorization header on to a redirect's host: none is followed."""
    import urllib.request
    req = urllib.request.Request("https://graph.mapillary.com/x", headers={"Authorization": "OAuth t"})
    assert M._NoRedirect().redirect_request(req, None, 302, "Found", {}, "https://elsewhere.example/") is None


def test_crossings_still_come_past_the_object_cap(monkeypatch):
    monkeypatch.setattr(osm, "MAX_ROADSIDE_OBJECTS", 0)
    sc = {"objects": [], "crossings": []}
    objs = M.detections([feat("object--street-light", 200, 5), feat("marking--discrete--crosswalk-zebra", 600, 2)])
    assert M.merge(sc, objs, route()) == 1 and len(sc["crossings"]) == 1 and not sc["objects"]


def test_one_crossing_seen_in_several_photos_is_one():
    # Rockridge's start: one zebra crossing detected 6-7 m apart from photo to photo drew three
    sc = {"objects": [], "crossings": []}
    objs = M.detections([feat("marking--discrete--crosswalk-zebra", m, 1) for m in (40, 46.5, 53)]
                        + [feat("marking--discrete--crosswalk-zebra", 70, 1)])   # the junction's far side
    M.merge(sc, objs, route())
    assert len(sc["crossings"]) == 2 and abs(sc["crossings"][0] - 46.5) < 2 and abs(sc["crossings"][1] - 70) < 2
