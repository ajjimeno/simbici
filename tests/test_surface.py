"""Water and beaches from Overture's base map (surface.py) and the /api/surface tiles."""
import pytest

from simbici import overture, surface

from test_buildings import _field, _pmtiles, _varint, _zz


def _layer(name, features, extent=4096):
    """A vector-tile layer: features = [(props, [ring, ...])], rings of (x, y) in tile units."""
    keys, vals, feats = [], [], b""
    for props, rings in features:
        tags = []
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            if v not in vals:
                vals.append(v)
            tags += [keys.index(k), vals.index(v)]
        geom, cx, cy = [], 0, 0
        for ring in rings:
            geom += [1 | 1 << 3, _zz(ring[0][0] - cx), _zz(ring[0][1] - cy)]
            cx, cy = ring[0]
            geom.append(2 | (len(ring) - 1) << 3)
            for qx, qy in ring[1:]:
                geom += [_zz(qx - cx), _zz(qy - cy)]
                cx, cy = qx, qy
            geom.append(7 | 1 << 3)
        f = _field(2, 2, b"".join(_varint(t) for t in tags)) + _field(3, 0, 3) + \
            _field(4, 2, b"".join(_varint(g) for g in geom))
        feats += _field(2, 2, f)
    layer = _field(15, 0, 2) + _field(1, 2, name.encode()) + feats + \
        b"".join(_field(3, 2, k.encode()) for k in keys) + \
        b"".join(_field(4, 2, _field(1, 2, v.encode())) for v in vals) + _field(5, 0, extent)
    return _field(3, 2, layer)


SQUARE = [(0, 0), (4096, 0), (4096, 2000), (0, 2000)]
ISLAND = [(100, 100), (100, 300), (300, 300), (300, 100)]


def base_tile():
    return (_layer("water", [({"subtype": "ocean", "class": "ocean"}, [SQUARE, ISLAND]),
                             ({"subtype": "lake", "class": "lake"}, [[(10, 3000), (50, 3000), (50, 3050)]]),
                             ({"subtype": "human_made", "class": "swimming_pool"}, [[(0, 4000), (9, 4000), (9, 4009)]])])
            + _layer("land", [({"subtype": "sand", "class": "beach"}, [[(0, 2000), (4096, 2000), (4096, 2100), (0, 2100)]]),
                              ({"subtype": "forest", "class": "wood"}, [[(0, 3000), (90, 3000), (90, 3090)]])])
            + _layer("land_use", [({"subtype": "pedestrian", "class": "plaza"}, [[(500, 3000), (600, 3000), (600, 3100)]]),
                                  ({"subtype": "residential", "class": "residential"}, [[(0, 2500), (4096, 2500), (4096, 4096)]])])
            + _layer("building", [({"subtype": "residential"}, [[(5, 5), (9, 5), (9, 9)]])]))


@pytest.fixture
def base(monkeypatch):
    z, x, y = 13, 4097, 3099
    blob = _pmtiles({(z, x, y): base_tile()})
    asked = []

    def fake_range(url, o, n):
        asked.append(o)
        return blob[o:o + n]
    monkeypatch.setattr(overture, "_range", fake_range)
    monkeypatch.setattr(surface, "base_url", lambda: "https://tiles.example/2026-12-16.0/base.pmtiles")
    monkeypatch.setattr(surface, "_archive", None)
    monkeypatch.setattr(surface, "_failed_until", 0.0)
    return z, x, y, asked


def test_rings_keep_holes_and_kinds_follow_overture():
    rings = surface._rings([1 | 1 << 3, _zz(0), _zz(0), 2 | 2 << 3, _zz(10), _zz(0), _zz(0), _zz(10), 7 | 1 << 3,
                            1 | 1 << 3, _zz(-8), _zz(-8), 2 | 2 << 3, _zz(2), _zz(0), _zz(0), _zz(2), 7 | 1 << 3])
    assert rings == [[0, 0, 10, 0, 10, 10], [2, 2, 4, 2, 4, 4]]
    assert surface.kind_of("water", {"subtype": "ocean", "class": "ocean"}) == "sea"
    assert surface.kind_of("water", {"subtype": "river", "class": "river"}) == "water"
    assert surface.kind_of("water", {"subtype": "reservoir", "class": "reservoir"}) == "water"
    assert surface.kind_of("water", {"subtype": "human_made", "class": "swimming_pool"}) is None
    assert surface.kind_of("water", {"subtype": "physical", "class": "bay"}) is None        # a label
    assert surface.kind_of("land", {"subtype": "sand", "class": "beach"}) == "sand"
    assert surface.kind_of("land", {"subtype": "forest", "class": "wood"}) == "forest"
    assert surface.kind_of("land", {"subtype": "crop", "class": "crop"}) == "crop"
    assert surface.kind_of("land", {"subtype": "shrub", "class": "scrub"}) == "green"
    assert surface.kind_of("land_use", {"subtype": "horticulture", "class": "orchard"}) == "orchard"
    assert surface.kind_of("land_use", {"subtype": "horticulture", "class": "vineyard"}) == "vineyard"
    assert surface.kind_of("land_use", {"subtype": "agriculture", "class": "farmland"}) == "crop"
    assert surface.kind_of("land_use", {"subtype": "horticulture", "class": "garden"}) == "green"
    assert surface.kind_of("land", {"subtype": "land", "class": "land"}) is None
    assert surface.kind_of("land_use", {"subtype": "park", "class": "park"}) == "green"
    assert surface.kind_of("land_use", {"subtype": "recreation", "class": "pitch"}) == "open"
    assert surface.kind_of("land_use", {"subtype": "pedestrian", "class": "plaza"}) == "paved"
    assert surface.kind_of("land_use", {"subtype": "residential", "class": "residential"}) is None
    assert surface.kind_of("land_cover", {"subtype": "urban"}) is None


def test_a_base_tile_gives_its_sea_lakes_and_beaches_and_is_cached(base, tmp_path):
    z, x, y, asked = base
    t = surface.tile(z, x, y, tmp_path)
    assert t["extent"] == 4096 and (t["z"], t["x"], t["y"]) == (z, x, y)
    kinds = [k for k, _ in t["f"]]
    assert kinds == ["sea", "water", "sand", "forest", "paved"]   # no pool, no buildings
    sea = t["f"][0][1]
    assert len(sea) == 2 and sea[1][:2] == [100, 100]             # the island's hole is kept
    n = len(asked)
    assert surface.tile(z, x, y, tmp_path) == t and len(asked) == n          # from the cache
    assert surface.tile(z, x + 1, y, tmp_path) == {"z": z, "x": x + 1, "y": y, "extent": 4096, "f": []}
    with pytest.raises(ValueError):
        surface.tile(14, 0, 0, tmp_path)


def test_offline_nothing_is_cached_and_it_asks_again_later(tmp_path, monkeypatch, offline_overture):
    monkeypatch.setattr(surface, "_archive", None)
    monkeypatch.setattr(surface, "_failed_until", 0.0)
    monkeypatch.setattr(surface, "base_url", lambda: "https://tiles.example/2026-12-16.0/base.pmtiles")
    assert surface.tile(13, 1, 1, tmp_path) is None
    assert not (tmp_path / "surface").exists()
    assert surface._failed_until > 0


def test_the_view_gets_the_tiles_and_a_404_when_turned_off(base, tmp_path, monkeypatch):
    import asyncio
    from aiohttp.test_utils import TestClient, TestServer
    from simbici import config, server
    z, x, y, _ = base
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config, "cache_dir", lambda: tmp_path / "cache")

    async def go():
        app = server.make_app(sim=True)
        core = app[server.CORE]
        c = TestClient(TestServer(app))
        await c.start_server()
        try:
            r = await c.get(f"/api/surface/{z}/{x}/{y}")
            assert r.status == 200 and [k for k, _ in (await r.json())["f"]] == ["sea", "water", "sand", "forest", "paved"]
            assert (await c.get("/api/surface/14/0/0")).status == 404
            core.settings.water_from_overture = False
            assert await (await c.get(f"/api/surface/{z}/{x}/{y}")).json() == {"off": True}
        finally:
            await c.close()
    asyncio.run(go())


def test_layers_with_another_extent_are_scaled_to_the_same_units():
    tile = (_layer("water", [({"subtype": "ocean"}, [SQUARE])])
            + _layer("land", [({"subtype": "sand", "class": "beach"}, [[(0, 4000), (8192, 4000), (8192, 4200)]])], extent=8192))
    extent, f = surface.features(tile)
    assert extent == 4096
    assert f[0][1][0][:4] == [0, 0, 4096, 0]                 # the sea as it was
    assert f[1][1][0] == [0, 2000, 4096, 2000, 4096, 2100]   # the beach halved into the same units


def test_piers_and_breakwaters_as_areas_and_lines_and_crops():
    assert surface.kind_of("infrastructure", {"subtype": "pier", "class": "pier"}) == "pier"
    assert surface.kind_of("infrastructure", {"subtype": "water", "class": "breakwater"}) == "breakwater"
    assert surface.kind_of("infrastructure", {"subtype": "water", "class": "groyne"}) == "breakwater"
    assert surface.kind_of("infrastructure", {"subtype": "barrier", "class": "fence"}) is None
    assert surface.kind_of("land", {"subtype": "crop", "class": "crop"}) == "crop"
    assert surface.kind_of("land_use", {"subtype": "agriculture", "class": "farmland"}) == "crop"
    assert surface.kind_of("land_use", {"subtype": "agriculture", "class": "meadow"}) == "open"
    # two lines in one feature: MoveTo, LineTo x2, MoveTo, LineTo
    geom = [1 | 1 << 3, _zz(10), _zz(10), 2 | 2 << 3, _zz(5), _zz(0), _zz(0), _zz(5), 1 | 1 << 3, _zz(5), _zz(5), 2 | 1 << 3, _zz(3), _zz(0)]
    assert surface._lines(geom) == [[10, 10, 15, 10, 15, 15], [20, 20, 23, 20]]


def test_line_piers_come_with_a_flag(monkeypatch):
    layer = bytearray()
    # a pier mapped as a line (geometry type 2) and a fence line (left out)
    def feat(props, line):
        keys, vals = list(props), list(props.values())
        tags = b"".join(_varint(i) + _varint(i) for i in range(len(keys)))
        geom = [1 | 1 << 3, _zz(line[0][0]), _zz(line[0][1]), 2 | (len(line) - 1) << 3]
        cx, cy = line[0]
        for x, y in line[1:]:
            geom += [_zz(x - cx), _zz(y - cy)]; cx, cy = x, y
        f = _field(2, 2, tags) + _field(3, 0, 2) + _field(4, 2, b"".join(_varint(g) for g in geom))
        return _field(2, 2, f), keys, vals
    f1, k1, v1 = feat({"subtype": "pier", "class": "pier"}, [(100, 100), (100, 400)])
    lay = _field(15, 0, 2) + _field(1, 2, b"infrastructure") + f1 + \
        b"".join(_field(3, 2, k.encode()) for k in k1) + b"".join(_field(4, 2, _field(1, 2, v.encode())) for v in v1) + _field(5, 0, 4096)
    extent, f = surface.features(_field(3, 2, lay))
    assert f == [["pier", [[100, 100, 100, 400]], 1]]


def test_cliffs_as_lines_and_rock_as_areas(monkeypatch):
    def feat(props, line, gtype):
        keys, vals = list(props), list(props.values())
        tags = b"".join(_varint(i) + _varint(i) for i in range(len(keys)))
        geom = [1 | 1 << 3, _zz(line[0][0]), _zz(line[0][1]), 2 | (len(line) - 1) << 3]
        cx, cy = line[0]
        for x, y in line[1:]:
            geom += [_zz(x - cx), _zz(y - cy)]; cx, cy = x, y
        if gtype == 3:
            geom.append(7 | 1 << 3)
        f = _field(2, 2, tags) + _field(3, 0, gtype) + _field(4, 2, b"".join(_varint(g) for g in geom))
        return _field(2, 2, f), keys, vals

    def layer(props, line, gtype):
        f1, k1, v1 = feat(props, line, gtype)
        lay = _field(15, 0, 2) + _field(1, 2, b"land") + f1 + \
            b"".join(_field(3, 2, k.encode()) for k in k1) + b"".join(_field(4, 2, _field(1, 2, v.encode())) for v in v1) + _field(5, 0, 4096)
        return surface.features(_field(3, 2, lay))[1]
    sq = [(100, 100), (400, 100), (400, 400), (100, 400)]
    assert layer({"subtype": "physical", "class": "cliff"}, [(100, 100), (100, 400)], 2) == [["cliff", [[100, 100, 100, 400]], 1]]
    assert layer({"subtype": "physical", "class": "cliff"}, sq, 3) == []          # only as a line
    assert layer({"subtype": "rock", "class": "bare_rock"}, sq, 3)[0][0] == "rock"
    assert layer({"subtype": "rock", "class": "scree"}, sq, 2) == []              # only as an area
    assert surface.kind_of("land", {"subtype": "sand", "class": "shingle"}) == "sand"
