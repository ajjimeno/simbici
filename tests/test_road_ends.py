"""The road drawn past a route's ends (road_ends.py) and the U-turn path (web/uturn.js)."""
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici import osm, road_ends

LAT0, LON0 = -37.0, 146.0
M_LAT = 111_320.0
KX = M_LAT * math.cos(math.radians(LAT0))


def north(m, east=0.0):
    return [LAT0 + m / M_LAT, LON0 + east / KX]


def xy(p):
    return (p[1] - LON0) * KX, (p[0] - LAT0) * M_LAT


def route(loop=False):
    pts = [[*north(i * 10), 500 + i, i * 10.0] for i in range(101)]    # 1 km straight north, climbing
    return {"id": "r1", "name": "Test", "points": pts, **({"loop": True} if loop else {})}


def length(tail):
    return sum(math.dist(xy(a), xy(b)) for a, b in zip(tail, tail[1:]))


def test_the_road_goes_on_straight_where_none_is_mapped():
    out = road_ends.with_ends(route(), None, None)
    after, before = out["ends"]["after"], out["ends"]["before"]
    assert after[0][:2] == pytest.approx(north(1000), abs=1e-6) and before[0][:2] == pytest.approx(north(0), abs=1e-6)
    assert length(after) == pytest.approx(road_ends.TAIL_M, abs=1.0)
    x, y = xy(after[-1])
    assert abs(x) < 1 and y == pytest.approx(1000 + road_ends.TAIL_M, abs=1)      # on north
    x, y = xy(before[-1])
    assert abs(x) < 1 and y == pytest.approx(-road_ends.TAIL_M, abs=1)            # back south
    # no terrain: level with the route's ends
    assert {p[2] for p in after} == {600.0} and {p[2] for p in before} == {500.0}
    assert "roads" not in out


def test_a_mapped_road_going_on_is_followed_and_taken_out_of_the_side_roads():
    # the road goes on north from 14 m past the end, then bends east; another road elsewhere
    on = ["plain", 6, [north(1014), north(1100), north(1200, 60), north(1500, 200)]]
    other = ["plain", 5, [north(300, 20), north(300, 140)]]
    out = road_ends.with_ends(route(), {"version": osm.VERSION, "roads": [on, other]}, None)
    after = out["ends"]["after"]
    assert length(after) == pytest.approx(road_ends.TAIL_M, abs=1.0)
    x, y = xy(after[-1])
    assert x > 30 and 1150 < y < 1260                    # it took the bend east
    roads = out["roads"]
    assert other in roads
    rest = [r for r in roads if r is not other]
    assert len(rest) == 1                                # the rest of that road, from the tail's end on
    assert math.dist(xy(rest[0][2][0]), xy(after[-1])) < 1.0
    assert math.dist(xy(rest[0][2][-1]), xy(north(1500, 200))) < 1.0


def test_a_road_ending_at_a_junction_gets_nothing():
    # a road across the end, east to west: the end is a T junction
    across = ["plain", 6, [north(1005, -300), north(1005, 300)]]
    out = road_ends.with_ends(route(), {"version": osm.VERSION, "roads": [across]}, None)
    assert "after" not in out.get("ends", {})
    assert "before" in out["ends"]                       # the other end is open
    assert out["roads"] == [across]


def test_a_road_off_to_the_side_behind_the_end_is_not_taken():
    # a road leaving 20 m before the end, north-east: it is not in front of the end
    side = ["plain", 6, [north(980, 25), north(1100, 120)]]
    out = road_ends.with_ends(route(), {"version": osm.VERSION, "roads": [side]}, None)
    after = out["ends"]["after"]
    assert abs(xy(after[-1])[0]) < 1                     # straight on north instead


def test_a_road_beside_the_end_is_not_taken():
    # a road running on north 25 m east of the end, not joining it
    beside = ["plain", 6, [north(990, 25), north(1300, 25)]]
    out = road_ends.with_ends(route(), {"version": osm.VERSION, "roads": [beside]}, None)
    assert abs(xy(out["ends"]["after"][-1])[0]) < 1
    assert out["roads"] == [beside]


def test_a_road_both_ends_join_is_cut_for_both():
    # a horseshoe: the route goes north 1 km, ends 14 m short of a mapped road that runs on north,
    # round and back south to 14 m before the start
    r = route()
    loop_road = ["plain", 6, [north(1014), north(1400), north(1400, -100), north(-400, -100), north(-400), north(-14)]]
    out = road_ends.with_ends(r, {"version": osm.VERSION, "roads": [loop_road]}, None)
    assert set(out["ends"]) == {"before", "after"}
    # what is drawn as side road no longer covers either tail
    for key in ("before", "after"):
        tail = out["ends"][key]
        mid = xy(tail[len(tail) // 2])
        for rd in out["roads"]:
            pts = [xy(p) for p in rd[2]]
            for a, b in zip(pts, pts[1:]):
                L2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
                t = max(0, min(1, ((mid[0] - a[0]) * (b[0] - a[0]) + (mid[1] - a[1]) * (b[1] - a[1])) / L2))
                assert math.dist(mid, (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)) > 3


def test_the_tail_keeps_the_mapped_road_s_corners():
    pts = road_ends._resample([(0.0, 0.0), (8.0, 0.0), (8.0, 8.0)], 8.0)
    assert (8.0, 0.0) in pts and pts[-1] == (8.0, 8.0)
    pts = road_ends._resample([(0.0, 0.0), (8.0, 0.0), (8.3, 0.0)], 8.0)
    assert pts[-1] == (8.3, 0.0)                          # a last sliver still reaches the end
    pts = road_ends._resample([(0.0, 0.0), (20.0, 0.0)], 8.0)
    assert len(pts) == 4 and pts[-1] == (20.0, 0.0)


def test_heights_meet_the_route_then_follow_the_terrain_gently():
    def dem(lats, lons):        # the terrain drops 30 % north of the summit; 20 m under the route there
        return [580.0 - max(0.0, xy([a, b])[1] - 1000) * 0.3 for a, b in zip(lats, lons)]
    after = road_ends.with_ends(route(), None, dem)["ends"]["after"]
    assert after[0][2] == 600.0
    for a, b in zip(after, after[1:]):
        assert abs(b[2] - a[2]) <= road_ends.MAX_GRADE * math.dist(xy(a), xy(b)) + 0.11
    assert after[-1][2] < 600 - 25                       # down the other side


def test_loops_and_tiny_routes_get_no_ends():
    assert "ends" not in road_ends.with_ends(route(loop=True), {"version": 7}, None)
    tiny = {"points": [[*north(0), 0, 0.0], [*north(10), 0, 10.0]]}
    assert "ends" not in road_ends.with_ends(tiny, None, None)


def test_bad_side_roads_are_skipped():
    bad = [None, ["plain"], ["plain", 6, "x"], ["plain", 6, [[None, 1], north(1100)]]]
    out = road_ends.with_ends(route(), {"version": 7, "roads": bad}, None)
    assert "after" in out["ends"]


def test_uturn_path_under_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run([node, str(root / "tests/js/uturn.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "uturn ok" in r.stdout
