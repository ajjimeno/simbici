"""Route builder, import from a link and the famous-climb library (builder.py, routing.py,
linkimport.py, climbs.py, web/builder.js).

No test contacts a routing service, Strava, Komoot or RideWithGPS: the routing client gets a
fake service, link imports a fake fetcher or a local aiohttp server (with the address check
told that 127.0.0.1 is "public" only where a test needs it), and terrain is a synthetic hill.
"""
import asyncio
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import simbici.builder as builder
import simbici.server as server
from simbici import climbs, linkimport, routing
from simbici.geo import haversine
from simbici.linkimport import Fetcher, LinkError, check_url, classify, fetch_track, is_public
from simbici.route import build_route, parse_track, route_fingerprint
from simbici.routing import Router, RoutingError, track_gpx

ROOT = Path(__file__).parent.parent
WEB = ROOT / "simbici" / "web"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node not installed")


class FakeDem:
    def __init__(self, *_a, **_k):
        pass

    def __call__(self, lats, lons):
        return [500.0 + i * 0.6 for i in range(len(lats))]   # +6 % at 10 m spacing


def run(coro):
    return asyncio.run(coro)


def brouter_answer(pts):
    return json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {},
                       "geometry": {"type": "LineString", "coordinates": [[p[1], p[0], 100.0] for p in pts]}}]}).encode()


class FakeService:
    """A routing service: a road from a to b with a bend in the middle (so it's longer than a
    straight line), snapped a few metres off the clicks."""

    def __init__(self, fail: str = ""):
        self.urls = []
        self.fail = fail

    def __call__(self, url):
        self.urls.append(url)
        if self.fail:
            raise RoutingError(self.fail)
        m = re.search(r"lonlats=([-0-9.]+),([-0-9.]+)\|([-0-9.]+),([-0-9.]+)", url)
        lon1, lat1, lon2, lat2 = map(float, m.groups())
        mid = ((lat1 + lat2) / 2 + 0.002, (lon1 + lon2) / 2)
        return brouter_answer([(lat1 + 0.00003, lon1), mid, (lat2, lon2 + 0.00003)])


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(routing, "MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(routing, "BUSY_RETRY_S", 0.0)


# ------------------------------------------------------------------ routing --
def test_router_routes_by_road_and_caches_every_leg(tmp_path, fast):
    svc = FakeService()
    r = Router(tmp_path, lambda: ("https://brouter.example/brouter", "fastbike"), fetch=svc)
    a, b = (45.06, 6.03), (45.09, 6.07)
    leg = r.leg(a, b)
    assert leg["mode"] == "road" and len(svc.urls) == 1
    assert "profile=fastbike" in svc.urls[0] and "lonlats=6.030000,45.060000|6.070000,45.090000" in svc.urls[0]
    # the snapped road is joined to the clicks exactly
    assert leg["points"][0] == [45.06, 6.03] and leg["points"][-1] == [45.09, 6.07]
    assert leg["distance_m"] > haversine(*a, *b)
    assert r.leg(a, b) == leg and len(svc.urls) == 1                     # from the cache
    assert Router(tmp_path, lambda: ("https://brouter.example/brouter", "fastbike"), fetch=svc).leg(a, b) == leg
    assert len(svc.urls) == 1                                             # the cache is on disk
    r.leg(b, a)                                                           # the other way is another leg
    Router(tmp_path, lambda: ("https://brouter.example/brouter", "trekking"), fetch=svc).leg(a, b)
    assert len(svc.urls) == 3                                             # so is another profile


def test_straight_lines_need_no_service(tmp_path, fast):
    svc = FakeService()
    for cfg, mode in ((("https://brouter.example/brouter", "fastbike"), "straight"), (("", ""), "road")):
        leg = Router(tmp_path, lambda: cfg, fetch=svc).leg((45.0, 6.0), (45.0, 6.01), mode)
        assert leg["mode"] == "straight"
        assert len(leg["points"]) >= 30                                   # a point every 25 m
        assert abs(leg["distance_m"] - haversine(45.0, 6.0, 45.0, 6.01)) < 1
    assert svc.urls == []


def test_router_errors_and_retries(tmp_path, fast):
    r = Router(tmp_path, lambda: ("https://brouter.example/brouter", "fastbike"), fetch=FakeService("no road here"))
    with pytest.raises(RoutingError, match="no road"):
        r.leg((45.0, 6.0), (45.1, 6.1))
    for bad in ([95, 0], ["x", 1], None, [1], [math.nan, 2]):
        with pytest.raises(RoutingError):
            r.leg(bad, (45.0, 6.0))
    with pytest.raises(RoutingError, match="longer than"):
        r.leg((45.0, 6.0), (40.0, 6.0))
    with pytest.raises(RoutingError, match="http"):
        Router(tmp_path, lambda: ("ftp://x", ""), fetch=FakeService()).leg((45.0, 6.0), (45.1, 6.1))
    # a busy brouter.de is asked once more
    calls = []

    def busy_once(url):
        calls.append(url)
        if len(calls) == 1:
            raise RoutingError("the routing service could not route this leg: operation killed by thread-priority-watchdog")
        return FakeService()(url)
    assert Router(tmp_path, lambda: ("https://b.example/brouter", "fastbike"), fetch=busy_once).leg((45.0, 6.0), (45.1, 6.1))
    assert len(calls) == 2
    with pytest.raises(RoutingError):        # not understood
        Router(tmp_path, lambda: ("https://c.example/brouter", "x"), fetch=lambda u: b"<html>").leg((45.0, 6.0), (45.1, 6.1))


def test_osrm_answers(tmp_path, fast):
    urls = []

    def osrm(url):
        urls.append(url)
        return json.dumps({"code": "Ok", "routes": [{"geometry": {"coordinates": [[6.0, 45.0], [6.05, 45.02], [6.1, 45.1]]}}]}).encode()
    leg = Router(tmp_path, lambda: ("https://osrm.example/route/v1/bike", ""), fetch=osrm).leg((45.0, 6.0), (45.1, 6.1))
    assert urls[0].startswith("https://osrm.example/route/v1/bike/6.000000,45.000000;6.100000,45.100000?")
    assert leg["points"][1] == [45.02, 6.05]
    with pytest.raises(RoutingError, match="NoRoute"):
        routing.parse_answer({"code": "NoRoute"}, True)


def test_path_joins_legs(tmp_path, fast):
    r = Router(tmp_path, lambda: ("https://brouter.example/brouter", "fastbike"), fetch=FakeService())
    pts = r.path([(45.0, 6.0), (45.01, 6.01), (45.02, 6.0)])
    assert pts[0] == (45.0, 6.0) and pts[-1] == (45.02, 6.0) and (45.01, 6.01) in pts
    assert len(pts) == len(set(pts))           # the shared point isn't repeated


# ----------------------------------------------- built route == imported route --
def test_a_built_route_is_processed_like_an_imported_gpx():
    track = [(round(45.0 + i * 0.0004, 7), round(6.0 + math.sin(i / 7) * 0.0006, 7)) for i in range(120)]
    built = build_route(track_gpx(track, "Mine"), "", "auto", FakeDem())
    # the same road as a GPX file someone exported elsewhere: a route (rtept), other formatting
    gpx = ('<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1"><rte><name>Elsewhere</name>'
           + "".join(f'\n  <rtept lon="{p[1]}" lat="{p[0]}"></rtept>' for p in track) + "</rte></gpx>")
    imported = build_route(gpx, "", "auto", FakeDem())
    assert built["name"] == "Mine" and imported["name"] == "Elsewhere"
    assert built["points"] == imported["points"] and built["ascent_m"] == imported["ascent_m"]
    assert route_fingerprint(built) == route_fingerprint(imported)
    name, pts = parse_track(track_gpx(track, "A & B <x>"))
    assert name == "A & B <x>" and len(pts) == 120 and all(p[2] is None for p in pts)


@pytest.fixture
def env(tmp_path, monkeypatch, fast):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", FakeDem)
    monkeypatch.setattr(builder, "DemSampler", FakeDem)
    svc = FakeService()
    monkeypatch.setattr(builder, "Router", lambda d, settings_fn: Router(d, settings_fn, fetch=svc))
    return svc


async def client():
    c = TestClient(TestServer(server.make_app(sim=True)))
    await c.start_server()
    return c


def test_builder_endpoints_save_a_normal_route(env):
    track = [[45.0 + i * 0.0005, 6.0 + i * 0.0002] for i in range(60)]

    async def go():
        c = await client()
        try:
            info = await (await c.get("/api/builder/info")).json()
            assert [l["kind"] for l in info["layers"]] == ["topo", "imagery"] and all(l["attribution"] for l in info["layers"])
            r = await c.post("/api/builder/leg", json={"from": [45.0, 6.0], "to": [45.01, 6.01]})
            leg = await r.json()
            assert r.status == 200 and leg["mode"] == "road" and len(env.urls) == 1
            r = await c.post("/api/builder/leg", json={"from": [45.0, 6.0], "to": [45.01, 6.01], "mode": "straight"})
            assert (await r.json())["mode"] == "straight" and len(env.urls) == 1
            assert (await c.post("/api/builder/leg", json={"from": [99, 6.0], "to": [45.01, 6.01]})).status == 400

            pv = await (await c.post("/api/builder/preview", json={"track": track})).json()
            assert pv["has_elevation"] and pv["points"][0][:2] == [45.0, 6.0]
            r = await c.post("/api/builder/save", json={"name": "Lunch loop", "track": track,
                                                         "waypoints": [[45.0, 6.0, "road"], [45.0295, 6.0118, "straight"], ["x"]]})
            meta = await r.json()
            assert r.status == 200 and meta["name"] == "Lunch loop"
            # the live numbers are the saved route's
            assert meta["distance_m"] == pv["distance_m"] and meta["ascent_m"] == pv["ascent_m"]
            full = await (await c.get(f"/api/routes/{meta['id']}")).json()
            assert full["built"]["waypoints"] == [[45.0, 6.0, "road"], [45.0295, 6.0118, "straight"]]
            assert full["ele_dem"] and len(full["points"]) > 100
            # the same track uploaded as a GPX file: the same road, the same fingerprint
            form = aiohttp.FormData()
            form.add_field("file", track_gpx(track).encode(), filename="same.gpx")
            up = await (await c.post("/api/routes", data=form)).json()
            other = await (await c.get(f"/api/routes/{up['id']}")).json()
            assert route_fingerprint(other) == route_fingerprint(full) and other["points"] == full["points"]
            listed = await (await c.get("/api/routes")).json()
            assert {x["id"] for x in listed} == {meta["id"], up["id"]}

            for bad in ({"track": [[45, 6]]}, {"track": "x"}, {"track": [[45, 6], [45, 6.0000001]]},
                        {"track": [[45, 6], [91, 6]]}, {"track": [[45, 6], [-45, 170]]}):
                r = await c.post("/api/builder/save", json=bad)
                assert r.status == 400 and (await r.json())["error"], bad
            assert (await c.post("/api/builder/save", data=b"nope", headers={"Content-Type": "application/json"})).status == 400
            assert (await c.post("/api/builder/save", data=b"nope")).status == 415     # JSON only
        finally:
            await c.close()
    run(go())


# --------------------------------------------------------- waypoint edits (JS) --
def run_node(tmp_path, script: str):
    shutil.copy(WEB / "builder.js", tmp_path / "builder.mjs")
    shutil.copy(WEB / "ask.js", tmp_path / "ask.js")
    shutil.copy(WEB / "i18n.js", tmp_path / "i18n.js")      # builder.js imports it
    shutil.copy(WEB / "storage-rename.js", tmp_path / "storage-rename.js")   # i18n.js imports it
    (tmp_path / "t.mjs").write_text("import * as B from './builder.mjs';\n" + script, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "t.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@needs_node
def test_builder_js_parses(tmp_path):
    shutil.copy(WEB / "builder.js", tmp_path / "builder.mjs")
    shutil.copy(WEB / "ask.js", tmp_path / "ask.js")
    shutil.copy(WEB / "i18n.js", tmp_path / "i18n.js")
    shutil.copy(WEB / "storage-rename.js", tmp_path / "storage-rename.js")   # i18n.js imports it
    r = subprocess.run([NODE, "--check", str(tmp_path / "builder.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr


@needs_node
def test_waypoint_edits(tmp_path):
    out = run_node(tmp_path, """
      const E = B.edits, p = (w) => w.map(x => [x.lat, x.lon, x.mode]);
      let w = E.add([], [1, 1], 'road'); w = E.add(w, [2, 2], 'road'); w = E.add(w, [3, 3], 'straight');
      const added = p(w);
      const inserted = p(E.insert(w, 2, [2.5, 2.5]));
      const moved = p(E.move(w, 1, [5, 5]));
      const removed = p(E.remove(w, 1));
      const reversed = p(E.reverse(w));
      const twice = p(E.reverse(E.reverse(w)));
      const oab = p(E.outAndBack(w));
      const loop = p(E.closeLoop(w, 'road'));
      console.log(JSON.stringify({ added, inserted, moved, removed, reversed, twice, oab, loop, same: p(w),
        straight: B.straightLeg([45, 6], [45, 6.01]), colour: [B.gradeColour(10), B.gradeColour(0), B.gradeColour(-5)] }));""")
    assert out["added"] == [[1, 1, "road"], [2, 2, "road"], [3, 3, "straight"]]
    assert out["same"] == out["added"]                               # edits never change the list they get
    assert out["inserted"] == [[1, 1, "road"], [2, 2, "road"], [2.5, 2.5, "straight"], [3, 3, "straight"]]
    assert out["moved"][1] == [5, 5, "road"]
    assert out["removed"] == [[1, 1, "road"], [3, 3, "straight"]]
    # reversed: the straight leg (2 -> 3) is still the straight one (3 -> 2)
    assert out["reversed"] == [[3, 3, "road"], [2, 2, "straight"], [1, 1, "road"]]
    assert out["twice"] == out["added"]
    assert out["oab"] == out["added"] + [[2, 2, "straight"], [1, 1, "road"]]
    assert out["loop"] == out["added"] + [[1, 1, "road"]]
    assert len(out["straight"]) == math.ceil(haversine(45, 6, 45, 6.01) / 25) + 1
    assert out["colour"] == ["#d7263d", "#7bc96f", "#4ea8de"]


@needs_node
def test_waypoint_edits_to_route_data(env, tmp_path):
    """Waypoints edited in the builder, drawn as straight legs, saved: the route goes through
    every waypoint and is as long as its legs."""
    out = run_node(tmp_path, """
      const E = B.edits;
      let w = E.add([], [45.0, 6.0], 'straight'); w = E.add(w, [45.01, 6.0], 'straight'); w = E.add(w, [45.01, 6.01], 'straight');
      w = E.outAndBack(w);
      const track = [];
      for (let i = 1; i < w.length; i++) for (const q of B.straightLeg([w[i - 1].lat, w[i - 1].lon], [w[i].lat, w[i].lon]).slice(track.length ? 1 : 0)) track.push(q);
      console.log(JSON.stringify({ w: w.map(x => [x.lat, x.lon, x.mode]), track }));""")
    legs = sum(haversine(*a[:2], *b[:2]) for a, b in zip(out["w"], out["w"][1:]))

    async def go():
        c = await client()
        try:
            r = await c.post("/api/builder/save", json={"name": "There and back", "track": out["track"], "waypoints": out["w"]})
            meta = await r.json()
            assert r.status == 200
            full = await (await c.get(f"/api/routes/{meta['id']}")).json()
            assert abs(full["distance_m"] - legs) < 5
            assert full["loop"] is True                                   # back where it started
            for wp in out["w"]:
                assert min(haversine(wp[0], wp[1], p[0], p[1]) for p in full["points"]) < 6
        finally:
            await c.close()
    run(go())


# --------------------------------------------------------------- link import --
@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com/a.gpx", "gopher://x", "javascript:alert(1)", "http://", "not a url",
    "http://localhost:8765/api/settings", "http://127.0.0.1/", "http://[::1]/", "http://10.0.0.5/r.gpx",
    "http://192.168.1.1/", "http://172.16.0.1/", "http://169.254.169.254/latest/meta-data/", "http://100.64.0.1/",
    "http://0.0.0.0/", "http://[::ffff:127.0.0.1]/", "http://2130706433/", "http://0x7f.1/", "http://router.local/",
    "http://user:pass@example.com/a.gpx", "http://example.com:99999/"])
def test_link_check_refuses(url):
    with pytest.raises(LinkError):
        check_url(url)


def test_public_addresses():
    assert is_public("8.8.8.8") and is_public("2606:4700::1111")
    for ip in ("127.0.0.1", "10.1.2.3", "192.168.0.1", "169.254.169.254", "::1", "fe80::1", "fc00::1", "0.0.0.0",
               "100.100.100.100", "224.0.0.1", "::ffff:10.0.0.1", "nonsense"):
        assert not is_public(ip), ip
    assert check_url(" https://www.example.com/r.gpx ") == "https://www.example.com/r.gpx"


def test_names_resolving_to_private_addresses_are_refused():
    async def rebinding(host, port):
        return {"evil.example": ["93.184.216.34", "127.0.0.1"], "inside.example": ["10.0.0.7"]}[host]

    async def go():
        f = Fetcher(resolve=rebinding, timeout_s=5)
        for host in ("evil.example", "inside.example"):
            with pytest.raises(LinkError, match="local network"):
                await f.get(f"http://{host}/route.gpx")
    run(go())


GPX = (b'<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>Fetched</name><trkseg>'
       + b"".join(b'<trkpt lat="%.5f" lon="6.0"><ele>%d</ele></trkpt>' % (45 + i * 0.001, 100 + i) for i in range(50))
       + b"</trkseg></trk></gpx>")


@pytest.fixture
def local_site(monkeypatch):
    """A web site on 127.0.0.1 that the address check accepts (as files.example too) for this test."""
    monkeypatch.setattr(linkimport, "is_public", lambda ip: ip == "127.0.0.1")
    seen = []

    async def handler(request):
        seen.append((request.host.split(":")[0], request.path, request.headers.get("Authorization")))
        p = request.path
        port = request.url.port
        if p == "/route.gpx":
            return web.Response(body=GPX, content_type="application/gpx+xml")
        if p == "/big.gpx":
            return web.Response(body=b"<gpx>" + b" " * 6000)
        if p == "/stream.gpx":          # no Content-Length: counted as it arrives
            resp = web.StreamResponse()
            await resp.prepare(request)
            for _ in range(10):
                await resp.write(b"<" * 500)
            return resp
        if p == "/slow.gpx":
            await asyncio.sleep(3)
            return web.Response(body=GPX)
        if p == "/to-private":
            raise web.HTTPFound("http://10.0.0.1/route.gpx")
        if p == "/to-file":
            raise web.HTTPFound("file:///etc/passwd")
        if p == "/to-other-site":
            raise web.HTTPFound(f"http://files.example:{port}/route.gpx")
        if p == "/loop":
            raise web.HTTPFound("/loop")
        if p == "/page.html":
            return web.Response(text="<html><body>a page</body></html>", content_type="text/html")
        raise web.HTTPNotFound()

    async def resolve(host, port):
        return {"files.example": ["127.0.0.1"]}.get(host, ["127.0.0.1"])
    app = web.Application()
    app.router.add_route("GET", "/{tail:.*}", handler)
    return app, resolve, seen


def test_fetch_limits(local_site):
    app, resolve, seen = local_site

    async def go():
        srv = TestServer(app, host="127.0.0.1")
        await srv.start_server()
        base = f"http://127.0.0.1:{srv.port}"
        try:
            f = Fetcher(resolve=resolve, max_bytes=10000, timeout_s=1.5)
            status, final, body = await f.get(base + "/route.gpx")
            assert status == 200 and body.startswith(b"<?xml")
            for path, msg in (("/big.gpx", "larger than"), ("/stream.gpx", "larger than"), ("/slow.gpx", "too long"),
                              ("/to-private", "local network"), ("/to-file", "http"), ("/loop", "redirects")):
                with pytest.raises(LinkError, match=msg):
                    await Fetcher(resolve=resolve, max_bytes=4000, timeout_s=1.5).get(base + path)
            # a header meant for the first site (a token) never follows a redirect to another
            seen.clear()
            status, final, body = await Fetcher(resolve=resolve).get(base + "/to-other-site", {"Authorization": "Bearer secret"})
            assert status == 200 and final.startswith("http://files.example:")
            assert seen == [("127.0.0.1", "/to-other-site", "Bearer secret"), ("files.example", "/route.gpx", None)]
            # the whole import: a direct link to a GPX file
            data, name = await fetch_track(base + "/route.gpx", Fetcher(resolve=resolve))
            assert parse_track(data)[0] == "Fetched" and name == "route"
            with pytest.raises(LinkError, match="isn't a GPX"):
                await fetch_track(base + "/page.html", Fetcher(resolve=resolve))
            with pytest.raises(LinkError, match="404"):
                await fetch_track(base + "/missing.gpx", Fetcher(resolve=resolve))
        finally:
            await srv.close()
    run(go())


class FakeFetcher:
    """Canned answers by URL prefix; records what was asked and with which headers."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    async def get(self, url, headers=None):
        self.calls.append((url, headers))
        for prefix, ans in self.answers.items():
            if url.startswith(prefix):
                return ans[0], url, ans[1]
        return 404, url, b""


def test_classify_links():
    assert classify("https://ridewithgps.com/routes/123456?privacy_code=abc") == ("ridewithgps", {"kind": "routes", "id": "123456", "privacy_code": "abc"})
    assert classify("https://ridewithgps.com/trips/42")[0] == "ridewithgps"
    assert classify("https://www.strava.com/routes/3141592653589793")[1] == {"kind": "routes", "id": "3141592653589793"}
    assert classify("https://strava.com/activities/99/overview")[1] == {"kind": "activities", "id": "99"}
    assert classify("https://www.komoot.com/de-de/tour/1234567?share_token=abcDEF&ref=wtd")[1] == {"id": "1234567", "share_token": "abcDEF"}
    assert classify("https://www.komoot.de/tour/7")[0] == "komoot"
    assert classify("https://example.com/routes/1")[0] == "file"
    assert classify("https://evil-strava.com/routes/1")[0] == "file"
    with pytest.raises(LinkError, match="share link"):
        classify("https://strava.app.link/abc")


def test_provider_imports():
    async def go():
        f = FakeFetcher({"https://ridewithgps.com/routes/77.gpx?sub_format=track&privacy_code=Xy1": (200, GPX)})
        data, name = await fetch_track("https://ridewithgps.com/routes/77?privacy_code=Xy1", f)
        assert parse_track(data)[0] == "Fetched" and f.calls[0][1] is None
        with pytest.raises(LinkError, match="publicly"):
            await fetch_track("https://ridewithgps.com/routes/78", f)

        # Strava: the token goes to the Strava API only
        async def token():
            return "tok123"
        f = FakeFetcher({"https://www.strava.com/api/v3/routes/5/export_gpx": (200, GPX)})
        data, _ = await fetch_track("https://www.strava.com/routes/5", f, token)
        assert f.calls == [("https://www.strava.com/api/v3/routes/5/export_gpx", {"Authorization": "Bearer tok123"})]
        with pytest.raises(LinkError, match="Connect Strava"):
            await fetch_track("https://www.strava.com/routes/5", f, None)
        streams = {"latlng": {"data": [[45 + i * 0.001, 6.0] for i in range(40)]},
                   "altitude": {"data": [200 + i for i in range(40)]}}
        f = FakeFetcher({"https://www.strava.com/api/v3/activities/9/streams": (200, json.dumps(streams).encode()),
                         "https://www.strava.com/api/v3/activities/9": (200, b'{"name": "Morning ride"}')})
        data, name = await fetch_track("https://www.strava.com/activities/9", f, token)
        n, pts = parse_track(data)
        assert name == n == "Morning ride" and len(pts) == 40 and pts[0] == (45.0, 6.0, 200.0)
        assert all(u.startswith("https://www.strava.com/api/v3/") for u, _ in f.calls)
        f = FakeFetcher({"https://www.strava.com/api/v3/activities/8": (401, b"{}")})
        with pytest.raises(LinkError, match="Connect Strava again"):
            await fetch_track("https://www.strava.com/activities/8", f, token)
        f = FakeFetcher({"https://www.strava.com/api/v3/activities/7/streams": (200, b"{}"),
                         "https://www.strava.com/api/v3/activities/7": (200, b"{}")})
        with pytest.raises(LinkError, match="no GPS track"):
            await fetch_track("https://www.strava.com/activities/7", f, token)

        # Komoot: a public tour's coordinates; a private one says to export the GPX
        tour = {"name": "Sunday tour", "_embedded": {"coordinates": {"items": [
            {"lat": 47 + i * 0.001, "lng": 11.0, "alt": 600 + i, "t": i * 1000} for i in range(30)]}}}
        f = FakeFetcher({"https://www.komoot.com/api/v007/tours/123?_embedded=coordinates&share_token=abc": (200, json.dumps(tour).encode())})
        data, name = await fetch_track("https://www.komoot.com/en-gb/tour/123?share_token=abc", f)
        n, pts = parse_track(data)
        assert n == name == "Sunday tour" and len(pts) == 30 and pts[-1][2] == 629.0
        with pytest.raises(LinkError, match="Download"):
            await fetch_track("https://www.komoot.com/tour/124", FakeFetcher({}))
    run(go())


def test_link_import_endpoint(env, monkeypatch):
    async def fake_fetch(url, fetcher, strava_token=None):
        if "bad" in url:
            raise LinkError("that link isn't a GPX or TCX file")
        assert strava_token is None          # Strava isn't connected in this test
        return GPX, "fallback"
    monkeypatch.setattr(builder, "fetch_track", fake_fetch)

    async def go():
        c = await client()
        try:
            r = await c.post("/api/routes/link", json={"url": "https://example.com/route.gpx?token=secret", "name": ""})
            meta = await r.json()
            assert r.status == 200 and meta["name"] == "Fetched"
            full = await (await c.get(f"/api/routes/{meta['id']}")).json()
            assert full["source"] == {"kind": "link", "site": "example.com"}       # no query string kept
            assert full["points"] and route_fingerprint(full).startswith("sha256:")
            r = await c.post("/api/routes/link", json={"url": "https://example.com/bad"})
            assert r.status == 400 and "GPX" in (await r.json())["error"]
            r = await c.post("/api/routes/link", json={"url": ""})
            assert r.status == 400
        finally:
            await c.close()
    run(go())


# -------------------------------------------------------------------- climbs --
def test_climb_library_integrity():
    lib = climbs.load()
    assert 30 <= len(lib) <= 60
    ids = [c["id"] for c in lib]
    assert len(set(ids)) == len(ids)
    for c in lib:
        assert climbs.ID.match(c["id"]), c
        for f in climbs.FIELDS:
            assert c.get(f) not in (None, ""), (c["id"], f)
        for p in climbs.waypoints(c):
            assert len(p) == 2 and -90 <= p[0] <= 90 and -180 <= p[1] <= 180, c["id"]
        assert 0.3 <= c["length_km"] <= 80 and 20 <= c["gain_m"] <= 3500, c["id"]
        assert 2 <= climbs.avg_grade(c) <= 15, c["id"]
        crow = haversine(*c["start"], *c["end"]) / 1000
        assert 0.1 * c["length_km"] < crow <= c["length_km"], c["id"]     # the road is never shorter than the crow flies
    names = {c["name"] for c in lib}
    for famous in ("Alpe d'Huez", "Mont Ventoux", "Passo dello Stelvio", "Col du Tourmalet", "Alto de l'Angliru",
                   "Passo del Mortirolo", "Col du Galibier", "Monte Zoncolan", "Col de la Madeleine", "Sa Calobra",
                   "Haleakalā", "Mt Washington Auto Road", "Hardknott Pass", "Côte de la Redoute", "Koppenberg", "Mt Hotham"):
        assert famous in names, famous
    assert sum(c["name"] == "Mont Ventoux" for c in lib) == 3
    assert climbs.public(lib[0])["avg_grade"] == climbs.avg_grade(lib[0])


def test_add_a_climb(env, monkeypatch):
    async def go():
        c = await client()
        try:
            lib = await (await c.get("/api/climbs")).json()
            assert len(lib) == len(climbs.load()) and all(x["route_id"] is None for x in lib)
            r = await c.post("/api/climbs/sa-calobra")
            meta = await r.json()
            assert r.status == 200 and meta["name"] == "Sa Calobra (Port de sa Calobra)"
            assert len(env.urls) == 1
            full = await (await c.get(f"/api/routes/{meta['id']}")).json()
            sc = climbs.get("sa-calobra")
            assert full["climb_id"] == "sa-calobra"
            assert haversine(*full["points"][0][:2], *sc["start"]) < 1 and haversine(*full["points"][-1][:2], *sc["end"]) < 1
            # added once: a second press selects the same route
            again = await (await c.post("/api/climbs/sa-calobra")).json()
            assert again["id"] == meta["id"] and len(await (await c.get("/api/routes")).json()) == 1
            lib = await (await c.get("/api/climbs")).json()
            assert next(x for x in lib if x["id"] == "sa-calobra")["route_id"] == meta["id"]
            assert (await c.post("/api/climbs/no-such-climb")).status == 404
            env.fail = "unreachable"
            r = await c.post("/api/climbs/koppenberg")
            assert r.status == 502 and "connection" in (await r.json())["error"]
        finally:
            await c.close()
    run(go())
