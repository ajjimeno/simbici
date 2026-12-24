"""Fairground rides: osm.rides (from OpenStreetMap's attraction=*) and web/rides.js under node."""
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici import osm
from test_osm import LAT0, LON0, KX, north, route, way

ROOT = Path(__file__).resolve().parent.parent


def node(lat, lon, **tags):
    return {"type": "node", "lat": lat, "lon": lon, "tags": tags}


def test_rides_by_kind_from_their_tags_and_names():
    sq = [north(300, 40), north(300, 60), north(320, 60), north(320, 40), north(300, 40)]
    loop = [north(100, 30), north(100, 90), north(200, 90), north(200, 30), north(100, 30)]
    els = [
        way(loop, attraction="roller_coaster", roller_coaster="track", name="Scenic Railway"),
        way([north(400, 30), north(450, 30)], attraction="roller_coaster", covered="yes"),
        way(loop, attraction="roller_coaster", area="yes"),                   # its area: no track
        way(sq, attraction="amusement_ride", name="Enterprise"),
        way(sq, attraction="big_wheel", height="35"),
        way(sq, attraction="carousel", building="yes"),                       # a building: drawn as one
        way([north(500, 30), north(520, 30)], attraction="amusement_ride"),   # a line: nothing
        node(*north(600, 40), attraction="amusement_ride", name="Coney Island Drop"),
        node(*north(610, 40), attraction="amusement_ride", name="Sky Rider"),
        node(*north(620, 40), attraction="amusement_ride", name="Arabian Merry"),
        node(*north(630, 40), attraction="amusement_ride", name="Pirate Ship"),
        node(*north(640, 40), attraction="animal"),
    ]
    rides = osm.build(route(), {"elements": els}, lambda la, lo: [7.0] * len(la))["rides"]
    kinds = [r["k"] for r in rides]
    assert kinds == ["coaster", "coaster", "ride", "wheel", "drop", "swing", "carousel", "ship"]
    assert rides[0]["w"] == 1 and len(rides[0]["p"]) == 5 and "c" not in rides[0]
    assert rides[1]["c"] == 1 and "w" not in rides[1]
    assert rides[3]["h"] == 35
    assert rides[4]["p"] == [round(c, 7) for c in north(600, 40)]
    assert all(r["g"] == 7.0 for r in rides)


def test_the_query_asks_for_rides():
    assert "nwr[attraction~" in osm.query_text([[LAT0, LON0, 0, 0], [LAT0 + 0.01, LON0, 0, 1000]])


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_ride_geometry_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/rides.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rides ok" in r.stdout
