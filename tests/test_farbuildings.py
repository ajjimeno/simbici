"""Far buildings: every building of an Overture tile as a compact block (farbuildings.py)."""
import math

from simbici import farbuildings, overture

from test_buildings import _mvt, _pmtiles, at


def test_blocks_keep_every_source_with_heights_or_floors(tmp_path, monkeypatch):
    x, y = overture.tile_xy(*at(0))
    many = [at(300 + 15 * math.sin(k / 30 * 6.283), 40 + 15 * math.cos(k / 30 * 6.283)) for k in range(30)]   # a round one
    mvt = _mvt([
        ({"height": 21.5, "@geometry_source": "OpenStreetMap"}, [at(0, 0), at(0, 10), at(10, 10), at(10, 0), at(0, 0)]),
        ({"num_floors": 4, "@geometry_source": "Instituto Geográfico Nacional (España)"},
         [at(50, 20), at(50, 40), at(70, 40), at(70, 20), at(50, 20)]),
        ({"@geometry_source": "Microsoft ML Buildings"}, [at(100, 0), at(100, 9), at(108, 9), at(108, 0), at(100, 0)]),
        ({"@geometry_source": "Microsoft ML Buildings"}, [at(200, 0), at(200, 0.5), at(200.5, 0.5), at(200, 0)]),   # a sliver
        ({"is_underground": True, "@geometry_source": "OpenStreetMap"}, [at(250, 0), at(250, 9), at(258, 9), at(250, 0)]),
        ({"@geometry_source": "OpenStreetMap"}, many + [many[0]]),
    ], overture.ZOOM, x, y)
    blob = _pmtiles({(overture.ZOOM, x, y): mvt})
    monkeypatch.setattr(overture, "_range", lambda url, o, n: blob[o:o + n])
    monkeypatch.setattr(overture, "latest_url", lambda: "https://example.invalid/2026-12-16.0/b.pmtiles")
    monkeypatch.setattr(farbuildings, "_archive", None)
    monkeypatch.setattr(farbuildings, "_failed_until", 0.0)
    t = farbuildings.tile(x, y, tmp_path)
    b = t["b"]
    assert len(b) == 4                                   # the sliver and the underground one left out
    assert b[0][0] == 215 and b[1][1] == 4 and b[2][:2] == [0, 0]
    assert all(len(r[2]) % 2 == 0 and 6 <= len(r[2]) <= 2 * farbuildings.MAX_POINTS for r in b)
    assert len(b[3][2]) == 2 * farbuildings.MAX_POINTS   # simplified
    # cached: read again without the archive
    monkeypatch.setattr(overture, "_range", lambda *a: (_ for _ in ()).throw(OSError("offline")))
    assert farbuildings.tile(x, y, tmp_path) == t


def test_simplify_keeps_the_corners_that_matter():
    sq = [[0, 0], [5, 0], [10, 0], [10, 5], [10, 10], [5, 10], [0, 10], [0, 5], [0, 0]]
    assert sorted(map(tuple, farbuildings.simplify(sq, 4))) == [(0, 0), (0, 10), (10, 0), (10, 10)]
    assert len(farbuildings.simplify(sq, 12)) == 8


def test_the_view_gets_the_blocks_unless_overture_or_osm_buildings_are_off(tmp_path, monkeypatch):
    import asyncio
    from aiohttp.test_utils import TestClient, TestServer
    from simbici import config, server
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config, "cache_dir", lambda: tmp_path / "cache")
    answers = {(5, 6): {"x": 5, "y": 6, "extent": 4096, "b": [[0, 2, [0, 0, 9, 0, 9, 9]]]}}
    monkeypatch.setattr(farbuildings, "tile", lambda x, y, cache: answers.get((x, y)))

    async def go():
        app = server.make_app(sim=True)
        core = app[server.CORE]
        c = TestClient(TestServer(app))
        await c.start_server()
        try:
            assert (await (await c.get("/api/farbuildings/5/6")).json())["b"][0][1] == 2
            assert await (await c.get("/api/farbuildings/5/7")).json() == {"retry": True}
            assert (await c.get(f"/api/farbuildings/{1 << 14}/0")).status == 404
            core.settings.building_heights_overture = False
            assert await (await c.get("/api/farbuildings/5/6")).json() == {"off": True}
            core.settings.building_heights_overture = True
            core.settings.scenery_from_osm = False
            assert await (await c.get("/api/farbuildings/5/6")).json() == {"off": True}
        finally:
            await c.close()
    asyncio.run(go())


def test_roads_by_look_without_paths_driveways_or_bridges():
    x, y = overture.tile_xy(*at(0))
    line = [at(0, 0), at(0, 300), at(40, 500)]
    mvt = _mvt([
        ({"subtype": "road", "class": "primary"}, line),
        ({"subtype": "road", "class": "residential", "road_surface": '[{"value":"gravel"}]'}, line),
        ({"subtype": "road", "class": "footway"}, line),
        ({"subtype": "road", "class": "service", "subclass": "driveway"}, line),
        ({"subtype": "road", "class": "secondary", "road_flags": '[{"values":["is_bridge"]}]'}, line),
        ({"subtype": "road", "class": "tertiary", "level_rules": '[{"value":1}]'}, line),
        ({"subtype": "rail", "class": "standard_gauge"}, line),
        ({"subtype": "road", "class": "track"}, line),
    ], overture.ZOOM, x, y, name="segment", lines=True)
    r = farbuildings.roads(mvt)
    assert [(k, w) for k, w, _ in r] == [("painted", 9), ("gravel", 6), ("gravel", 3)]
    assert all(len(ln) == 6 for _, _, ln in r)
