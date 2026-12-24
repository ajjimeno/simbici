"""The skyline: tall buildings within 25 km of a route (skyline.py, /api/routes/{id}/skyline)."""
import json

from simbici import skyline


def way(ring, **tags):
    return {"type": "way", "tags": tags, "geometry": [{"lat": a, "lon": b} for a, b in ring]}


def sq(lat, lon, n=4):
    d = 0.0002
    pts = [(lat, lon), (lat, lon + d), (lat + d, lon + d), (lat + d, lon)]
    return pts + [pts[0]]


def test_the_query_covers_25_km_around_the_route_and_asks_for_tall_ones():
    s, w, n, e = skyline.bbox([(-37.9, 145.0), (-38.0, 145.1)])
    assert abs((-37.9 - n) + 25 / 111.32) < 1e-6 and s < -38.2 and w < 144.8 and e > 145.3
    q = skyline.query_text([(-37.9, 145.0)])
    assert 'height~"^([6-9][0-9]|' in q and "building:levels" in q and "building:part" in q
    import re
    tall = re.compile(skyline._TALL)
    assert all(tall.match(v) for v in ("60", "317", "88.5", "120 m", "75m"))
    assert not any(tall.match(v) for v in ("59", "6", "1200", "abc"))


def test_towers_tallest_first_with_their_ground():
    raw = {"elements": [
        way(sq(-37.81, 144.96), building="yes", height="120"),
        way(sq(-37.82, 144.96), building="yes", **{"building:levels": "30"}),   # 98 m
        way(sq(-37.83, 144.96), building="yes", height="40"),                    # too low
        way(sq(-37.81, 144.96), building="yes", height="120"),                   # a duplicate
        way(sq(-37.84, 144.96), **{"building:part": "yes", "height": "300", "min_height": "40"}),
        {"type": "node", "lat": 0, "lon": 0, "tags": {"height": "100"}},
        way([(1, 1), (1, 1.0001)], building="yes", height="90"),                # not an outline
    ]}
    d = skyline.build(raw, lambda la, lo: [5.0] * len(la))
    t = d["towers"]
    assert [x[0] for x in t] == [300, 120, 98]
    assert t[0][3] == 40 and len(t[1]) == 3
    assert all(x[1] == 5.0 for x in t)
    assert all(3 <= len(x[2]) <= skyline.MAX_CORNERS for x in t)
    json.dumps(d)


def test_fetch_caches_and_backs_off(tmp_path, monkeypatch):
    calls = []

    def answer(q, urls=None):
        calls.append(q)
        return {"elements": [way(sq(-37.81, 144.96), building="yes", height="200")]}
    monkeypatch.setattr(skyline.osm, "overpass", answer)
    route = {"id": "r1", "points": [[-37.9, 145.0, 0, 0], [-37.91, 145.0, 0, 1000]]}
    a = skyline.fetch(route, tmp_path)
    assert a["towers"][0][0] == 200 and skyline.fetch(route, tmp_path) == a and len(calls) == 1

    def down(q, urls=None):
        raise RuntimeError("busy")
    monkeypatch.setattr(skyline.osm, "overpass", down)
    r2 = {"id": "r2", "points": route["points"]}
    assert skyline.fetch(r2, tmp_path) is None
    monkeypatch.setattr(skyline.osm, "overpass", answer)
    assert skyline.fetch(r2, tmp_path) is None          # not again so soon


def test_the_endpoint_answers_off_404_or_retry(tmp_path, monkeypatch):
    import asyncio
    from aiohttp.test_utils import TestClient, TestServer
    from simbici import config, server
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(skyline, "fetch", lambda route, cache, dem=None: None)

    async def go():
        app = server.make_app(sim=True)
        core = app[server.CORE]
        c = TestClient(TestServer(app))
        await c.start_server()
        try:
            assert (await c.get("/api/routes/nope/skyline")).status == 404
            core.routes.save({"id": "abcdef1234", "name": "x", "points": [[-37.9, 145.0, 0, 0], [-37.91, 145.0, 0, 1000]],
                              "distance_m": 1000, "ascent_m": 0})
            rid = "abcdef1234"
            if rid:
                assert await (await c.get(f"/api/routes/{rid}/skyline")).json() == {"retry": True}
                core.settings.scenery_from_osm = False
                assert await (await c.get(f"/api/routes/{rid}/skyline")).json() == {"off": True}
        finally:
            await c.close()
    asyncio.run(go())


# --- the long bridges (build_bridges) ----------------------------------------------------------

M = 1 / 111320.0                       # a metre in degrees of latitude


def north(m):                          # a point m metres north of (0, 0)
    return (m * M, 0.0)


def deck(m0, m1, step=100, **tags):
    pts = [north(m) for m in range(m0, m1 + 1, step)]
    return {"type": "way", "tags": {"highway": "motorway", "bridge": "yes", **tags},
            "geometry": [{"lat": a, "lon": b} for a, b in pts]}


def box(m0, m1, half=30):              # an outline round the deck from m0 to m1 north
    pts = [(m0 * M, -half * M), (m0 * M, half * M), (m1 * M, half * M), (m1 * M, -half * M)]
    return pts + [pts[0]]


def test_the_query_asks_for_bridges_their_outlines_and_towers():
    q = skyline.query_text([(-37.9, 145.0)])
    assert '"bridge:support"][height]' in q and "way[man_made=bridge][height]" in q
    assert '[bridge]["bridge:name"]' in q and "[Bb]ridge" in q and "suspension" in q


def test_a_plain_long_bridge_rises_to_its_clearance_and_stands_on_piers():
    raw = {"elements": [
        deck(0, 3000, name="Long Bridge", lanes="3"),
        deck(0, 300, name="Short Bridge"),                       # under MIN_BRIDGE_M
        deck(0, 3000, highway="residential", name="Lane Bridge"),
        deck(0, 3000),                                           # no name
    ]}
    d = skyline.build(raw, lambda la, lo: [0.0] * len(la))
    assert len(d["bridges"]) == 1 and d["cables"] == []
    w, col, pts = d["bridges"][0]
    assert w == 12.5 and col is None
    ys = [p[2] for p in pts]
    assert ys[0] == 4.0 and max(ys) == skyline.CLEAR_M        # 4 m over the ground at its ends
    assert all(p[3] == 0.0 for p in pts)                       # on piers all the way
    # an outline with a height (West Gate's 60 m) raises the deck inside it
    raw["elements"].append({"type": "way", "tags": {"man_made": "bridge", "height": "60 m"},
                            "geometry": [{"lat": a, "lon": b} for a, b in box(1000, 2000)]})
    d = skyline.build(raw, lambda la, lo: [0.0] * len(la))
    ys = {round(p[0] / M): p[2] for p in d["bridges"][0][2]}
    assert ys[1500] == 60.0 and ys[500] == skyline.CLEAR_M and ys[0] == 4.0
    assert len(d["towers"]) == 0                               # an outline isn't a tower


def test_a_suspension_bridge_hangs_between_its_towers_from_cables_in_its_colour():
    tower = lambda m: {"type": "way", "geometry": [{"lat": a, "lon": b} for a, b in box(m - 5, m + 5, 8)],
                       "tags": {"man_made": "tower", "bridge:support": "pier", "height": "200",
                                "building:colour": "#bf4e3b"}}
    raw = {"elements": [deck(0, 2400, step=50, name="Gate Bridge", **{"bridge:structure": "suspension", "colour": "orange"}),
                        tower(600), tower(1800)]}
    d = skyline.build(raw, lambda la, lo: [0.0] * len(la))
    assert [t[4] for t in d["towers"]] == ["#bf4e3b", "#bf4e3b"] and d["towers"][0][0] == 200
    w, col, pts = d["bridges"][0]
    assert col == skyline.COLOURS["orange"]
    at = {round(p[0] / M): p for p in pts}
    assert at[1200][2] == 60.0 and at[1200][3] is None         # a third of the towers, hanging free
    assert at[300][3] == 0.0 and at[0][2] == 4.0               # on piers beyond the towers
    # two cables each side: the side spans down to the deck, the main span tower to tower
    assert len(d["cables"]) == 6 and all(c[0] == col for c in d["cables"])
    main = max((c[1] for c in d["cables"]), key=len)
    hs = [p[2] for p in main]
    assert hs[0] == 200.0 and hs[-1] == 200.0 and 60 < min(hs) < 66
    assert [p[3] is not None for p in main[1:-1]] == [i % 2 == 0 for i in range(1, len(main) - 1)]   # hangers every 40 m
    json.dumps(d)


def test_towers_of_different_suspension_outlines_are_not_one_span():
    # a self-anchored span's lone tower and a suspension span's two: the gap between isn't hung
    tower = lambda m: {"type": "way", "geometry": [{"lat": a, "lon": b} for a, b in box(m - 5, m + 5, 8)],
                       "tags": {"man_made": "tower", "bridge:support": "pylon", "height": "160"}}
    out = lambda m0, m1, st: {"type": "way", "tags": {"man_made": "bridge", "bridge:structure": st},
                              "geometry": [{"lat": a, "lon": b} for a, b in box(m0, m1)]}
    raw = {"elements": [deck(0, 4000, step=50, name="Bay Bridge"), tower(500), tower(1700), tower(2700),
                        out(0, 900, "self-anchored_suspension"), out(1400, 3200, "suspension")]}
    captured = []
    orig = skyline._cables
    skyline._cables = lambda f, spans, frame, deck_y: captured.extend(spans) or orig(f, spans, frame, deck_y)
    try:
        skyline.build(raw, lambda la, lo: [0.0] * len(la))
    finally:
        skyline._cables = orig
    mains = sorted((round(a), round(b)) for a, ta, b, tb in captured if ta and tb)
    assert mains == [(1700, 2700)]
    lone = sorted((round(a), round(b)) for a, ta, b, tb in captured if (ta is None) != (tb is None) and 0 <= a < 1000)
    assert lone == [(320, 500), (500, 680)]


def test_far_bridges_under_node():
    import shutil
    import subprocess
    from pathlib import Path
    import pytest
    if not shutil.which("node"):
        pytest.skip("no node")
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run(["node", str(root / "tests/js/farbridges.test.mjs")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr + r.stdout
