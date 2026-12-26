import io
import json

from simbici import weather


def _opener(payload, seen):
    def op(req, timeout=None):
        seen.append(req.full_url)
        return io.BytesIO(json.dumps(payload).encode())
    return op


def test_parse_reads_cloud_visibility_and_rain():
    w = weather.parse({"current": {"cloud_cover": 85, "visibility": 4200.0, "precipitation": 0.6, "weather_code": 61}})
    assert w == {"cloud": 0.85, "visibility": 4200.0, "rain": 0.6, "code": 61, "wind": 0.0, "wind_from": 0.0, "snow": []}
    assert weather.parse({"current": {}}) is None
    assert weather.parse({}) is None


def test_only_the_rounded_place_goes_out_and_it_is_kept_for_half_an_hour():
    weather._cache.clear()
    seen, t = [], [1000.0]
    op = _opener({"current": {"cloud_cover": 20, "visibility": 30000, "precipitation": 0, "weather_code": 1}}, seen)
    a = weather.fetch(39.98765, -0.03421, opener=op, now=lambda: t[0])
    assert a["cloud"] == 0.2 and a["rain"] == 0.0
    assert "latitude=40.0" in seen[0] and "longitude=-0.0" in seen[0] and "39.98" not in seen[0]
    t[0] += 600
    weather.fetch(39.99, -0.04, opener=op, now=lambda: t[0])       # the same place, 10 min on: kept
    assert len(seen) == 1
    t[0] += 1800
    weather.fetch(39.99, -0.04, opener=op, now=lambda: t[0])
    assert len(seen) == 2


def test_no_weather_when_it_cannot_be_read():
    weather._cache.clear()

    def down(req, timeout=None):
        raise OSError("offline")
    assert weather.fetch(10, 10, opener=down) is None


def test_the_route_gets_its_weather_and_none_when_turned_off(tmp_path, monkeypatch):
    import asyncio
    from aiohttp.test_utils import TestClient, TestServer
    from simbici import config, server
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config, "cache_dir", lambda: tmp_path / "cache")
    asked = []
    monkeypatch.setattr(weather, "fetch", lambda lat, lon, ele=None, top=None: asked.append((lat, lon, ele, top)) or {"cloud": 0.9, "visibility": 3000.0, "rain": 1.2, "code": 63})

    async def go():
        app = server.make_app(sim=True)
        core = app[server.CORE]
        rid = "abc123"
        core.routes.dir.mkdir(parents=True, exist_ok=True)
        core.routes.save({"id": rid, "name": "w", "distance_m": 10, "ascent_m": 0, "loop": False,
                                "points": [[39.98, -0.03, 10, 0], [39.99, -0.03, 10, 10]]})
        c = TestClient(TestServer(app))
        await c.start_server()
        try:
            assert (await (await c.get(f"/api/routes/{rid}/weather")).json())["cloud"] == 0.9
            assert asked == [(39.98, -0.03, 10, None)]
            assert (await c.get("/api/routes/nope/weather")).status == 404
            core.settings.weather_from_place = False
            assert await (await c.get(f"/api/routes/{rid}/weather")).json() == {"off": True}
        finally:
            await c.close()
    asyncio.run(go())


def test_the_weather_look_js_under_node():
    import shutil
    import subprocess
    from pathlib import Path
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run([node, str(root / "tests/js/weather.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "weather look ok" in r.stdout


def test_the_snow_at_the_start_and_at_the_top_of_the_climb_in_one_request():
    weather._cache.clear()
    seen = []
    answer = [{"elevation": 640.0, "current": {"cloud_cover": 40, "visibility": 24000, "precipitation": 0,
                                               "weather_code": 2, "snow_depth": 0.0}},
              {"elevation": 2150.0, "current": {"cloud_cover": 90, "visibility": 3000, "precipitation": 0.4,
                                                "weather_code": 71, "snow_depth": 0.35},
               "daily": {"snowfall_sum": [0.0, 2.5, 4.25]}}]
    w = weather.fetch(46.512, 8.03, 640.4, (46.53, 8.11, 2150.2), opener=_opener(answer, seen))
    assert "latitude=46.5,46.5" in seen[0] and "longitude=8.0,8.1" in seen[0] and "elevation=640,2150" in seen[0]
    assert w["cloud"] == 0.4 and w["visibility"] == 24000      # the weather: the start's
    assert w["snow"] == [[640.0, 0.0, 0.0], [2150.0, 0.35, 6.8]]     # (fresh: 6.75 cm, to 0.1)
    assert "daily=snowfall_sum&past_days=2" in seen[0]
    # no height known: Open-Meteo's own terrain height ("nan")
    weather.fetch(10, 10, opener=_opener({"current": {"cloud_cover": 0}}, seen))
    assert "elevation=nan" in seen[-1]


def test_parse_reads_the_wind():
    w = weather.parse({"current": {"cloud_cover": 10, "wind_speed_10m": 6.5, "wind_direction_10m": 370}})
    assert w["wind"] == 6.5 and w["wind_from"] == 10.0
