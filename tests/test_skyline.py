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
