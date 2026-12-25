"""OpenStreetMap scenery: matched to the route by distance and side, without the network."""
import pytest
import json

from simbici import osm

LAT0, LON0 = -37.0, 146.0
M_LAT = 111_320.0
KX = M_LAT * 0.7986355100472928      # cos(37°)


def north(m, east=0.0):
    return LAT0 + m / M_LAT, LON0 + east / KX


def route():
    pts = []
    for i in range(101):                      # 1 km straight north, a point every 10 m
        lat, lon = north(i * 10)
        pts.append([lat, lon, 500 + i, i * 10.0])
    return {"id": "abc123", "name": "Test", "points": pts}


def way(nodes, **tags):
    return {"type": "way", "tags": tags, "geometry": [{"lat": a, "lon": b} for a, b in nodes]}


def raw():
    road = lambda a, b, **t: way([north(a), north(b)], highway="secondary", **t)
    house = [north(500, 30), north(500, 40), north(508, 40), north(508, 30), north(500, 30)]
    return {"elements": [
        road(-5, 400, width="5"),
        road(400, 460, width="5", bridge="yes"),
        road(460, 700, width="5"),
        road(700, 1005, surface="gravel", lanes="1"),
        way(house, building="house"),
        way([north(300, 30), north(305, 40), north(300, 30), north(305, 30)], building="no"),
        way([north(100, -4.5), north(250, -4.5)], barrier="guard_rail"),   # west = left going north
        way([north(0, 3), north(1000, 3)], highway="footway"),
    ]}


def flat_dem(lats, lons):
    return [500.0 for _ in lats]


def test_road_widths_bridges_and_surface():
    s = osm.build(route(), raw(), None)
    assert s["version"] == osm.VERSION
    assert s["bridges"] and abs(s["bridges"][0][0] - 400) <= 10 and abs(s["bridges"][0][1] - 460) <= 10
    widths = {w for _, _, w in s["width"]}
    assert 5.0 in widths and 3.5 in widths                     # mapped width; one lane -> narrow
    assert s["surface"] and s["surface"][0][2] == "gravel" and abs(s["surface"][0][0] - 700) <= 10
    assert osm.surface_at(s, 900) == "gravel" and osm.surface_at(s, 100) == "paved"


def test_country_lanes_and_streets_are_plain():
    # no painted lines on a lane or a street, unless lane_markings says there are; and the
    # other way round on a bigger road
    assert osm.plain_road({"highway": "unclassified"}) and osm.plain_road({"highway": "residential"})
    assert not osm.plain_road({"highway": "secondary"})
    assert not osm.plain_road({"highway": "residential", "lane_markings": "yes"})
    assert osm.plain_road({"highway": "tertiary", "lane_markings": "no"})
    assert not osm.plain_road({"highway": "residential", "lanes": "2"})   # a collector street, lines marked
    lane = lambda a, b, **t: way([north(a), north(b)], **t)
    s = osm.build(route(), {"elements": [lane(-5, 300, highway="secondary"), lane(300, 700, highway="unclassified"),
                                         lane(700, 1005, highway="tertiary", lane_markings="no")]}, None)
    [(a, b)] = s["plain"]                                        # the lane and the unpainted tertiary: one stretch
    assert abs(a - 300) <= 10 and b >= 990
    assert osm.build(route(), raw(), None)["plain"] == []          # secondary roads all along


def test_buildings_and_rails():
    s = osm.build(route(), raw(), flat_dem)
    assert len(s["buildings"]) == 1
    b = s["buildings"][0]
    assert b["k"] == "house" and "r" not in b and b["g"] == 500.0 and len(b["p"]) == 4   # roof guessed in 3D
    left = [r for r in s["rails"] if r[2] == 1]
    assert left and abs(left[0][0] - 100) <= 10 and abs(left[0][1] - 250) <= 10


def test_steep_side_gets_a_rail():
    # the ground falls away 8 m within 10 m on the east (right) side of the road
    def dem(lats, lons):
        return [500.0 - (8 if lon > LON0 + 5 / KX else 0) + (lat - LAT0) * M_LAT / 10 for lat, lon in zip(lats, lons)]
    s = osm.build(route(), {"elements": []}, dem)
    right = [r for r in s["rails"] if r[2] == -1]
    assert right and right[0][1] - right[0][0] > 500


def test_heights_from_tags():
    assert osm.building_height({"building": "apartments", "building:levels": "5"}) == (15.6, "flat")
    assert osm.building_height({"building": "shed"})[0] == 2.8
    assert osm.building_height({"building": "house", "height": "10 m", "roof:shape": "gabled"}) == (7.0, "pitched")
    assert osm.road_width({"highway": "tertiary", "width": "4.5"}) == 4.5
    assert round(osm.road_width({"highway": "primary", "lanes": "2"}), 2) == 6.6


def test_fetch_caches_and_backs_off(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(osm, "overpass", lambda q, urls=None: calls.append(q) or raw())
    monkeypatch.setattr(osm, "_failed", {})
    r = route()
    a = osm.fetch(r, tmp_path, flat_dem)
    b = osm.fetch(r, tmp_path, flat_dem)
    assert a == b and len(calls) == 1 and "around:" in calls[0]
    assert json.loads(osm.cache_path(tmp_path, "abc123").read_text(encoding="utf-8"))["version"] == osm.VERSION

    def down(q, urls=None):
        calls.append(q)
        raise OSError("busy")
    monkeypatch.setattr(osm, "overpass", down)
    r2 = {**r, "id": "def456"}
    assert osm.fetch(r2, tmp_path) is None and osm.fetch(r2, tmp_path) is None
    assert len(calls) == 2                       # the failure is not retried right away


def test_overpass_skips_refusals_and_cut_short_answers(monkeypatch):
    """A server answering 200 with {"error": ...} (a refused client) or with a timeout remark
    must not count as an answer: try the next mirror instead of caching an empty scenery."""
    answers = {
        "https://a/": b'{"error": "Your queries are permanently banned from this server."}',
        "https://b/": b'{"elements": [{"type": "way"}], "remark": "runtime error: Query timed out"}',
        "https://c/": b'{"elements": [{"type": "way", "id": 1}]}',
    }
    tried = []

    class Resp:
        def __init__(self, body): self.body = body
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return self.body

    def fake_urlopen(req, timeout=None):
        tried.append(req.full_url)
        return Resp(answers[req.full_url])
    monkeypatch.setattr(osm.urllib.request, "urlopen", fake_urlopen)
    assert osm.overpass("q", list(answers)) == {"elements": [{"type": "way", "id": 1}]}
    assert tried == list(answers)
    with pytest.raises(RuntimeError, match="banned"):
        osm.overpass("q", ["https://a/"])
    assert osm.checked({"elements": [], "remark": "note: fine"}) == {"elements": [], "remark": "note: fine"}


def test_cycle_paths_and_pedestrian_streets_beside_the_route_are_paths():
    # drawn pale (a greenway beside the road was a black band of asphalt, Castello-Benicassim)
    els = [way([north(-5), north(1005)], highway="secondary", width="6"),
           way([north(100, 20), north(900, 20)], highway="cycleway"),
           way([north(400, -30), north(400, -90)], highway="pedestrian")]
    looks = sorted(r[0] for r in osm.build(route(), {"elements": els}, None)["roads"])
    assert looks == ["path", "path"]


def test_side_roads_leave_out_the_road_ridden():
    """Roads beside the route are kept as polylines with their look and width; the way the
    route rides along is left out, a road meeting it keeps its piece to the centreline."""
    els = [
        way([north(-5), north(1005)], highway="secondary", width="6"),            # the road ridden
        way([north(500), north(500, 120)], highway="residential"),               # a junction, east
        way([north(200, -80), north(800, -80)], highway="primary"),               # a parallel road
        way([north(300, 10), north(300, 60)], highway="track"),                   # gravel
        way([north(600, -5), north(600, -40)], highway="service", service="driveway"),
        way([north(700, -5), north(700, -60)], highway="tertiary", bridge="yes"),
        way([north(0, 3), north(1000, 3)], highway="footway"),
    ]
    roads = osm.build(route(), {"elements": els}, None)["roads"]
    looks = sorted((r[0], r[1]) for r in roads)
    assert looks == [("gravel", 3.0), ("painted", 7.0), ("plain", 5.5)]
    junction = next(r for r in roads if r[0] == "plain")
    assert junction[2][0] == [round(c, 6) for c in north(500)]          # reaches the centreline
    assert len(junction[2]) == 2
    assert all(len(r[2]) >= 2 for r in roads)


def test_side_roads_cut_where_a_way_leaves_the_route():
    # a way that follows the route for 300 m, then turns off west
    w = way([north(100), north(400), north(400, -120)], highway="unclassified")
    roads = osm.build(route(), {"elements": [w]}, None)["roads"]
    assert len(roads) == 1
    pts = roads[0][2]
    assert pts[-1] == [round(c, 6) for c in north(400, -120)]
    assert pts[0][0] == pytest.approx(north(400)[0], abs=1e-6)        # the bit along the route is gone
    assert (LON0 - pts[0][1]) * KX < 15                                 # starts within 14 m of the route


def test_side_road_geometry_js_under_node():
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run([node, str(root / "tests/js/side-roads.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "side roads ok" in r.stdout


def test_embankment_geometry_js_under_node():
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run([node, str(root / "tests/js/embankment.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "level, cliff, bridge, tile ok" in r.stdout


def test_side_roads_keep_a_branch_at_30_degrees_and_stop_past_the_corridor():
    import math
    s30 = math.tan(math.radians(30))
    branch = way([north(300), north(400, 100 * s30)], highway="residential")
    across = way([north(500, -2000), north(500, 2000)], highway="tertiary")     # 4 km long, crosses the route
    roads = osm.build(route(), {"elements": [branch, across]}, None)["roads"]
    b = next(r for r in roads if r[0] == "plain")
    assert b[2][0] == [round(c, 6) for c in north(300)]                   # reaches the route: no gap
    a = next(r for r in roads if r[0] == "painted")
    east = [(lon - LON0) * KX for _, lon in a[2]]
    assert max(east) < 260 and min(east) > -260                         # only the corridor's part
    assert max(east) > 140 and min(east) < -140


def node(lat_lon, **tags):
    return {"type": "node", "lat": lat_lon[0], "lon": lat_lon[1], "tags": tags}


def test_shop_fronts_from_points_and_tags():
    sq = lambda n, e: [north(n, e), north(n, e + 10), north(n + 8, e + 10), north(n + 8, e), north(n, e)]
    data = {"elements": [
        way([north(-5), north(1005)], highway="secondary"),
        way(sq(100, 20), building="retail"),                    # a café inside
        way(sq(200, 20), building="yes"),                       # a shop on the pavement, 3 m out
        way(sq(300, 20), building="yes", shop="books"),         # tagged on the building itself
        way(sq(400, 20), building="house"),                     # a shop too far away: nothing
        way(sq(500, 20), building="yes"),                       # a bakery and a bank: food wins
        node(north(104, 25), amenity="cafe", name="x"),
        node(north(204, 17), shop="clothes"),
        node(north(404, 45), shop="bakery"),
        node(north(504, 22), amenity="bank"),
        node(north(504, 28), shop="bakery"),
        node(north(600, 25), shop="vacant"),
    ]}
    s = osm.build(route(), data, None)
    by_n = {round((b["p"][0][0] - LAT0) * M_LAT): b for b in s["buildings"]}
    assert by_n[100].get("sh") == "food"
    assert by_n[200].get("sh") == "shop"
    assert by_n[300].get("sh") == "shop"
    assert "sh" not in by_n[400]
    assert by_n[500].get("sh") == "food"
    assert osm.shop_kind({"shop": "vacant"}) is None and osm.shop_kind({"amenity": "parking"}) is None
    q = osm.query_text(route()["points"])
    assert "node[shop]" in q and "cafe" in q


def test_shop_fronts_go_to_the_part_on_the_ground_and_skip_upper_floors():
    sq = lambda n, e, w=10: [north(n, e), north(n, e + w), north(n + 8, e + w), north(n + 8, e), north(n, e)]
    data = {"elements": [
        way([north(-5), north(1005)], highway="secondary"),
        way(sq(100, 20, 20), building="yes", shop="supermarket"),   # drawn as two parts
        way(sq(100, 20), **{"building:part": "yes"}),
        way(sq(100, 30), **{"building:part": "yes"}),
        way(sq(200, 20, 20), building="yes"),                       # a café in one of two parts
        way(sq(200, 20), **{"building:part": "yes"}),
        way(sq(200, 30), **{"building:part": "yes"}),
        node(north(204, 35), amenity="cafe"),
        way(sq(300, 20), building="yes"),                           # a shop upstairs: nothing
        node(north(304, 25), shop="hairdresser", level="1"),
        way(sq(400, 20), building="yes"),                           # level 0;1: on the ground
        node(north(404, 25), shop="books", level="0;1"),
    ]}
    s = osm.build(route(), data, None)
    at = lambda n, e: next(b for b in s["buildings"] if abs((b["p"][0][0] - LAT0) * M_LAT - n) < 0.5 and abs((b["p"][0][1] - LON0) * KX - e) < 0.5)
    assert at(100, 20).get("sh") == "shop" and at(100, 30).get("sh") == "shop"     # the outline's tag, to its parts
    assert "sh" not in at(200, 20) and at(200, 30).get("sh") == "food"           # only the part the café is in
    assert "sh" not in at(300, 20)
    assert at(400, 20).get("sh") == "shop"


def test_roadside_objects_barriers_and_crossings():
    data = {"elements": [
        way([north(-5), north(1005)], highway="secondary"),
        node(north(100, 6), highway="street_lamp"),            # east: right of the route going north
        node(north(120, -6), amenity="bench"),
        node(north(150, 0), highway="traffic_signals"),
        node(north(200, 4), highway="bus_stop", shelter="yes"),
        node(north(210, -4), highway="bus_stop"),
        node(north(300, 0.5), highway="crossing", crossing="zebra"),
        node(north(303, 0.5), highway="crossing", crossing="marked"),   # the same crossing mapped twice
        node(north(400, 0), highway="crossing", crossing="unmarked"),
        node(north(500, 200), highway="street_lamp"),          # too far away
        way([north(600, 8), north(700, 8), north(700, 300)], barrier="hedge"),   # runs off away from the road
        way([north(800, -10), north(850, -10)], barrier="wall"),
        way([north(900, 5), north(950, 5)], barrier="guard_rail"),
    ]}
    s = osm.build(route(), data, None)
    kinds = sorted(o[0] for o in s["objects"])
    assert kinds == ["bench", "bus_stop", "lamp", "shelter", "signals"]
    lamp = next(o for o in s["objects"] if o[0] == "lamp")
    bench = next(o for o in s["objects"] if o[0] == "bench")
    assert lamp[3] == -1 and bench[3] == 1                     # right and left of the direction of travel
    assert len(s["crossings"]) == 1 and abs(s["crossings"][0] - 300) < 5
    assert sorted(b[0] for b in s["barriers"]) == ["hedge", "wall"]
    hedge = next(b for b in s["barriers"] if b[0] == "hedge")
    assert len(hedge[1]) == 2                                 # the far end left out
    q = osm.query_text(route()["points"])
    assert "street_lamp" in q and "hedge" in q


def test_roadside_places_js_under_node():
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run([node, str(root / "tests/js/roadside.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok: roadside places" in r.stdout


def test_revisits_levelled_js_under_node():
    # a place the route passes twice is drawn at one height (simbici/web/revisits.js)
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run([node, str(root / "tests/js/revisits.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok: revisits levelled" in r.stdout


def test_mapped_trees_single_and_rows():
    data = {"elements": [
        way([north(-5), north(1005)], highway="secondary"),
        node(north(100, 8), natural="tree"),
        node(north(120, -8), natural="tree", leaf_type="needleleaved", height="15 m"),
        node(north(140, 300), natural="tree"),                      # too far away
        way([north(200, 10), north(240, 10)], natural="tree_row"),  # 40 m: a tree every 8 m
        node(north(200, 10), natural="tree"),                       # the row's first, mapped too
    ]}
    s = osm.build(route(), data, None)
    trees = s["trees"]
    assert 3 + 4 <= len(trees) <= 3 + 5                       # 40 m: 5 or 6 trees (the far end on the line)
    assert [t[2] for t in trees[:2]] == [0, 1] and trees[1][3] == 15.0 and trees[0][3] == 0
    row = trees[3:]
    gaps = [abs(b[0] - a[0]) * M_LAT for a, b in zip(row, row[1:])]
    assert all(abs(g - 8) < 0.1 for g in gaps)


def test_street_names_along_the_route():
    data = {"elements": [
        way([north(-5), north(400)], highway="secondary", name="College Avenue"),
        way([north(400), north(430)], highway="secondary"),                       # a short unnamed seam
        way([north(430), north(600)], highway="secondary", name="College Avenue"),
        way([north(600), north(1005)], highway="primary", name="Carretera de Vilafamés", ref="CV-160"),
        way([north(300, -30), north(300, 30)], highway="residential", name="Cross Street"),   # across: not ours
    ]}
    names = osm.build(route(), data, None)["names"]
    assert [n[2] for n in names] == ["College Avenue", "Carretera de Vilafamés · CV-160"]
    assert names[0][0] == 0 and 590 <= names[0][1] <= 610 and names[1][1] == 1000
    assert names[0][1] == names[1][0], "the streets meet: no unnamed stretch between them"


def test_road_name():
    assert osm.road_name({"ref": "CA 13"}) == "CA 13"
    assert osm.road_name({"name": "Tunnel Road", "ref": "CA 13"}) == "Tunnel Road · CA 13"
    assert osm.road_name({"name": "Route CA 13", "ref": "CA 13"}) == "Route CA 13"
    assert osm.road_name({"ref": "N-340;E-15"}) == "N-340 / E-15"
    assert osm.road_name({"name": "Route 123", "ref": "12"}) == "Route 123 · 12"
    assert osm.road_name({}) is None


def test_theatres_and_cinemas_get_their_front_over_a_cafe_in_them():
    sq = lambda n, e: [north(n, e), north(n, e + 30), north(n + 40, e + 30), north(n + 40, e), north(n, e)]
    data = {"elements": [
        way([north(-5), north(1005)], highway="secondary"),
        way(sq(100, 20), building="hall", height="20"),          # the theatre mapped as a point in it
        way(sq(200, 20), building="yes", amenity="cinema"),      # on the building
        way(sq(300, 20), building="theatre"),
        node(north(110, 30), amenity="cafe"),
        node(north(120, 30), amenity="theatre", name="Palais"),
        node(north(130, 30), amenity="bar"),
    ]}
    s = osm.build(route(), data, None)
    by_n = {round((b["p"][0][0] - LAT0) * M_LAT): b for b in s["buildings"]}
    assert [by_n[n].get("sh") for n in (100, 200, 300)] == ["theatre"] * 3
    assert "theatre" in osm.query_text(route()["points"])


def test_side_roads_keep_the_main_road_beside_the_cycle_path_ridden():
    """Riding a cycle path, the road running beside it 10 m away is drawn; a way the route
    doesn't take but that would lie on the ridden road (3 m away) is not."""
    els = [
        way([north(-5), north(1005)], highway="cycleway", width="2.5"),          # ridden
        way([north(-5, 10), north(1005, 10)], highway="primary", width="7"),     # beside it
        way([north(200, -3), north(600, -3)], highway="service"),                # on it
    ]
    roads = osm.build(route(), {"elements": els}, None)["roads"]
    assert [(r[0], r[1]) for r in roads] == [("painted", 7.0)]
    assert len(roads[0][2]) >= 2


def test_side_roads_keep_the_other_carriageway():
    """A dual carriageway: riding one, the other (12 m away, the other way) is drawn."""
    els = [
        way([north(-5), north(1005)], highway="primary", oneway="yes", lanes="2"),
        way([north(1005, 12), north(-5, 12)], highway="primary", oneway="yes", lanes="2"),
    ]
    roads = osm.build(route(), {"elements": els}, None)["roads"]
    assert len(roads) == 1 and roads[0][0] == "painted"


def test_a_motorway_is_drawn_from_further_away_than_a_street():
    # parallel to the route, 300 m east: a motorway is kept, a residential street isn't
    mw = way([north(0, 300), north(800, 300)], highway="motorway")
    st = way([north(0, 300), north(800, 300)], highway="residential")
    roads = osm.build(route(), {"elements": [mw, st]}, None)["roads"]
    assert [r[0] for r in roads] == ["painted"] and len(roads) == 1
    # and one way returned twice (by both queries) is drawn once
    mw2 = dict(mw, id=7)
    assert len(osm.build(route(), {"elements": [mw2, dict(mw2)]}, None)["roads"]) == 1
    assert f"](around:{osm.BIG_ROAD_RADIUS}," in osm.query_text([[LAT0, LON0, 0, 0], [LAT0 + 0.01, LON0, 0, 1000]])


def test_the_street_a_route_starts_in_runs_right_up_to_the_start():
    """The route starts and ends in the middle of a street: the street going on behind the start
    and past the finish isn't the road ridden, so it's drawn right up to them (it used to lose
    its 14 m nearest them, a gap of bare ground at the start)."""
    els = [
        way([north(-200), north(0)], highway="residential", name="Behind"),      # going on behind the start
        way([north(1000), north(1200)], highway="residential", name="Ahead"),    # and past the finish
        way([north(0), north(1000)], highway="residential", name="Ridden"),      # the road ridden
    ]
    sc = osm.build(route(), {"elements": els}, None)
    lats = sorted(round((p[0] - LAT0) * M_LAT) for r in sc["roads"] for p in r[2])
    assert lats and min(lats) <= -150 and max(lats) >= 1150, lats
    near_start = [v for v in lats if v <= 0]
    near_end = [v for v in lats if v >= 1000]
    assert max(near_start) >= -3 and min(near_end) <= 1003, (near_start[-3:], near_end[:3])
    assert not any(0 < v < 1000 for v in lats), "the ridden road isn't drawn twice"
