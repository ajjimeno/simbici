"""Tunnels: found along the route in OpenStreetMap (osm.build), and a route whose heights came
from the elevation model goes through them, not over the hill above (route.through_tunnels)."""
from simbici import osm
from simbici.route import TUNNEL_PAD_M, ascent, through_tunnels

from test_buildings import at, way


def long_route():
    pts = [[*at(i * 10), 30.0, i * 10.0] for i in range(201)]      # 2 km north
    return {"id": "tun001", "name": "Hill", "points": pts}


def test_tunnels_are_found_along_the_route():
    raw = {"elements": [
        way(1, [at(-10), at(800)], highway="secondary"),
        way(2, [at(800), at(1200)], highway="secondary", tunnel="yes", layer="-1"),
        way(3, [at(1200), at(1500)], highway="secondary", tunnel="building_passage"),   # under a building
        way(4, [at(1500), at(2010)], highway="secondary"),
    ]}
    s = osm.build(long_route(), raw, None)
    assert len(s["tunnels"]) == 1
    a, b = s["tunnels"][0]
    assert 790 <= a <= 810 and 1190 <= b <= 1210


def hill_route():
    """Flat at 30 m but for a 60 m "hill" over a tunnel from 800 to 1200 m (the elevation model
    reads the hill's top, smoothed), heights from the elevation model."""
    pts = []
    for i in range(201):
        d = i * 10.0
        bump = max(0.0, 60.0 * (1 - abs(d - 1000) / 390))      # within the padding either side
        pts.append([*at(d), round(30.0 + bump, 2), d])
    return {"id": "tun002", "name": "Hill", "points": pts, "ele_dem": [p[2] for p in pts],
            "ascent_m": round(ascent([p[2] for p in pts]), 1)}


def test_a_dem_route_goes_through_the_tunnel_once():
    r = hill_route()
    assert r["ascent_m"] > 50
    assert through_tunnels(r, [[800, 1200]])
    ele = {p[3]: p[2] for p in r["points"]}
    assert all(abs(ele[d] - 30.0) < 0.5 for d in range(800, 1210, 10))       # level through it
    assert r["ascent_m"] < 2 and r["tunnels"] == [[800.0, 1200.0]]
    assert ele[0] == 30.0 and ele[2000] == 30.0
    assert not through_tunnels(r, [[800, 1200]])                             # done already


def test_the_road_either_side_keeps_its_grade():
    r = hill_route()
    for p in r["points"]:            # a steady 2 % climb under the bump
        p[2] = round(p[2] + 0.02 * p[3], 2)
    r["ele_dem"] = [p[2] for p in r["points"]]
    through_tunnels(r, [[800, 1200]])
    ele = {p[3]: p[2] for p in r["points"]}
    lo, hi = 800 - TUNNEL_PAD_M, 1200 + TUNNEL_PAD_M
    g = [(ele[d + 10] - ele[d]) / 10 for d in range(int(lo), int(hi), 10)]
    assert all(abs(x - 0.02) < 0.002 for x in g)                              # the climb's grade


def test_a_gps_track_s_own_heights_are_kept():
    r = hill_route()
    r["ele_dem"] = [e + 5 for e in r["ele_dem"]]      # the heights shown aren't the model's
    before = [p[2] for p in r["points"]]
    assert not through_tunnels(r, [[800, 1200]])
    assert [p[2] for p in r["points"]] == before and r["tunnels"] == [[800.0, 1200.0]]


def test_a_route_starting_in_a_tunnel_starts_level():
    r = hill_route()
    for p in r["points"]:
        p[3] -= 900.0                     # now starts 100 m before the tunnel ends
    r["points"] = [p for p in r["points"] if p[3] >= 0]
    r["ele_dem"] = [p[2] for p in r["points"]]
    assert r["points"][0][2] > 70
    assert through_tunnels(r, [[0, 300]])
    assert all(abs(p[2] - 30.0) < 0.5 for p in r["points"])
