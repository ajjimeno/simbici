"""Overhead power lines: osm.power_lines (OpenStreetMap's power=line and minor_line) and
web/power.js under node."""
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici import osm
from test_osm import north, route, way, LAT0, LON0

ROOT = Path(__file__).resolve().parent.parent


def test_lines_near_the_route_keep_their_supports_and_one_more_each_end():
    # the route runs 1 km north along east = 0; this line runs east-west across it at 500 m north,
    # a pylon every 300 m from 2.1 km west to 2.1 km east: those within 600 m of the road
    # (-300, 0, 300) and one more either side (-600 is 600 m off: in; -900 and 900 next)
    line = [north(500, e) for e in range(-2100, 2101, 300)]
    els = [
        way(line, power="line", voltage="132000;66000"),
        way([north(200, 20), north(250, 20), north(300, 20)], power="minor_line"),
        way([north(400, 10), north(450, 10)], power="cable", location="underground"),     # a cable: no
        way([north(600, 15), north(610, 15)], power="line", line="busbar"),               # a substation's
        way([north(700, 15), north(800, 15)], power="line", location="underground"),
        way([north(500, 3000), north(500, 3300)], power="line"),                         # far away: none
    ]
    power = osm.build(route(), {"elements": els}, lambda la, lo: [12.0] * len(la))["power"]
    assert [p["k"] for p in power] == ["line", "minor"]
    hv = power[0]
    easts = [round((lo - LON0) * osm_kx()) for _, lo in hv["p"]]
    assert easts == [-900, -600, -300, 0, 300, 600, 900]
    assert hv["v"] == 132 and hv["g"] == [12.0] * 7
    assert len(power[1]["p"]) == 3 and "v" not in power[1]


def osm_kx():
    from test_osm import KX
    return KX


def test_a_line_leaving_and_coming_back_makes_two_stretches():
    # along the road 300 m east of it, then out to 2 km east, then back: two stretches
    pts = [north(0, 300), north(300, 300), north(300, 2000), north(600, 2000), north(600, 300), north(900, 300)]
    power = osm.build(route(), {"elements": [way(pts, power="line")]}, None)["power"]
    assert [len(p["p"]) for p in power] == [3, 3]
    assert "g" not in power[0]


def test_the_query_asks_for_power_lines():
    assert 'way[power~"^(line|minor_line)$"]' in osm.query_text([[LAT0, LON0, 0, 0], [LAT0 + 0.01, LON0, 0, 1000]])


def test_kv_reads_the_highest_voltage():
    assert osm._kv("132000;66000") == 132 and osm._kv("400000") == 400
    assert osm._kv("") is None and osm._kv("high") is None


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_power_geometry_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/power.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "power ok" in r.stdout
