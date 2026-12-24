"""Railway tracks: osm.railways (OpenStreetMap's railway=rail, light_rail, subway,
narrow_gauge) and web/railways.js under node."""
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici import osm
from test_osm import north, route, way, LAT0, LON0

ROOT = Path(__file__).resolve().parent.parent


def test_tracks_near_the_route_with_their_ground_every_10_m():
    els = [
        way([north(0, 50), north(1000, 50)], railway="subway", electrified="rail"),      # BART beside the road
        way([north(400, -200), north(400, 200)], railway="rail", bridge="viaduct", electrified="contact_line"),
        way([north(300, 30), north(320, 30)], railway="rail", tunnel="yes"),             # in a tunnel: no
        way([north(300, 30), north(320, 30)], railway="rail", service="yard"),           # a yard: no
        way([north(300, 30), north(320, 30)], railway="abandoned"),                      # gone: no
        way([north(0, 3000), north(500, 3000)], railway="rail"),                         # far: no
    ]
    rails = osm.build(route(), {"elements": els}, lambda la, lo: [50.0] * len(la))["railways"]
    assert [r["k"] for r in rails] == ["subway", "rail"]
    bart, viaduct = rails
    assert len(bart["p"]) == 101 and bart["g"] == [50.0] * 101 and "b" not in bart and "e" not in bart
    assert viaduct["b"] == 1 and viaduct["e"] == 1 and len(viaduct["p"]) == 41      # a deck: whole


def test_a_long_track_is_cut_to_its_stretch_near_the_route():
    rails = osm.build(route(), {"elements": [way([north(500, -5000), north(500, 5000)], railway="rail")]}, None)["railways"]
    xs = [(lo - LON0) for _, lo in rails[0]["p"]]
    from test_osm import KX
    assert min(xs) * KX > -520 and max(xs) * KX < 520 and "g" not in rails[0]


def test_the_query_asks_for_railways():
    assert 'way[railway~"^(light_rail|narrow_gauge|rail|subway)$"]' in osm.query_text([[LAT0, LON0, 0, 0], [LAT0 + 0.01, LON0, 0, 1000]])


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_railway_geometry_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/railways.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "railways ok" in r.stdout
