"""End-to-end tests through the real HTTP + WebSocket API, the same way the browser uses it.

The terrain (DEM) lookup is replaced with a synthetic hill so the tests run offline;
everything else (multipart upload, parsing, storage, the ride loop with simulated
devices, recording, TCX) is the production code path.
"""
import asyncio
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from simbici import names
import simbici.server as server
from simbici.session import RideSession

ROOT = Path(__file__).parent.parent
SAMPLES = sorted((ROOT / "simbici" / "samples").glob("*.gpx"))
CLIMB = ROOT / "simbici" / "samples" / "carson-pass.gpx"   # a point-to-point climb (not a loop) for the server tests
WORKOUTS = sorted((ROOT / "simbici" / "workouts").glob("*.zwo"))


class FakeDem:
    """Offline stand-in for the terrain lookup: a steady climb along the route."""

    def __init__(self, *_a, **_k):
        pass

    def __call__(self, lats, lons):
        return [1000.0 + i * 0.5 for i in range(len(lats))]   # +5% at 10 m spacing


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", FakeDem)
    return tmp_path


def run(coro):
    return asyncio.run(coro)


async def client(sim=True):
    c = TestClient(TestServer(server.make_app(sim=sim)))
    await c.start_server()
    return c


async def upload(c, url, path, field="file"):
    form = aiohttp.FormData()
    form.add_field(field, path.read_bytes() if isinstance(path, Path) else path,
                   filename=path.name if isinstance(path, Path) else "bad.gpx",
                   content_type="application/octet-stream")
    return await c.post(url, data=form)


# --------------------------------------------------------------- static ---

def test_static_assets_served(env):
    async def go():
        c = await client()
        try:
            for url in ["/", "/static/app.js", "/static/world.js", "/static/rider.js", "/static/street.js", "/static/sound.js",
                        "/static/style.css", "/static/vendor/three.module.min.js", "/static/vendor/Sky.js",
                        "/favicon.ico", "/api/tiles", "/api/settings"]:
                r = await c.get(url)
                assert r.status == 200, url
                if url == "/" or url.startswith("/static/"):
                    assert r.headers.get("Cache-Control") == "no-cache", url
        finally:
            await c.close()
    run(go())


# --------------------------------------------------------------- routes ---

@pytest.mark.parametrize("gpx", SAMPLES, ids=[p.name for p in SAMPLES])
def test_upload_every_sample_route_like_the_browser(env, gpx):
    async def go():
        c = await client()
        try:
            r = await upload(c, "/api/routes", gpx)
            body = await r.json()
            assert r.status == 200, body
            assert body["distance_m"] > 4000 and body["ascent_m"] > 100   # (the shortest: Pacific Grade East, 4.8 km)
            routes = await (await c.get("/api/routes")).json()
            assert [x["id"] for x in routes] == [body["id"]]
            full = await (await c.get(f"/api/routes/{body['id']}")).json()
            assert len(full["points"]) > 100 and full["ele_dem"] is not None
            assert (await c.delete(f"/api/routes/{body['id']}")).status == 200
            assert await (await c.get("/api/routes")).json() == []
        finally:
            await c.close()
    run(go())


@pytest.mark.parametrize("payload", [b"", b"not xml at all", b"<gpx></gpx>", b"\x00\xff\xfe binary",
                                     b"<gpx><trk><trkseg><trkpt lat='x' lon='y'/></trkseg></trk></gpx>"])
def test_bad_route_uploads_return_400_not_500(env, payload):
    async def go():
        c = await client()
        try:
            r = await upload(c, "/api/routes", payload)
            assert r.status == 400
            assert (await r.json())["error"]
        finally:
            await c.close()
    run(go())


def test_unknown_ids_are_404(env):
    async def go():
        c = await client()
        try:
            for url in ["/api/routes/deadbeef00", "/api/routes/../../etc", "/api/activities/20200101-000000",
                        "/api/activities/../x"]:
                assert (await c.get(url)).status == 404, url
        finally:
            await c.close()
    run(go())


# ------------------------------------------------------------- workouts ---

@pytest.mark.parametrize("zwo", WORKOUTS, ids=[p.name for p in WORKOUTS])
def test_upload_workouts_like_the_browser(env, zwo):
    async def go():
        c = await client()
        try:
            r = await upload(c, "/api/workouts", zwo)
            body = await r.json()
            assert r.status == 200, body
            ws = await (await c.get("/api/workouts")).json()
            assert any(w["id"] == body["added"][0]["id"] for w in ws)
            bad = await upload(c, "/api/workouts", b"<workout_file></workout_file>")
            assert bad.status == 400
        finally:
            await c.close()
    run(go())


# ------------------------------------------------------------- settings ---

def test_settings_roundtrip(env):
    async def go():
        c = await client()
        try:
            r = await c.put("/api/settings", json={"ftp_w": "250", "rider_weight_kg": "70.5",
                                                   "street_provider": "mapillary", "bogus": 1})
            s = await r.json()
            assert s["ftp_w"] == 250 and s["rider_weight_kg"] == 70.5 and s["street_provider"] == "mapillary"
            assert json.loads((env / "settings.json").read_text(encoding="utf-8"))["ftp_w"] == 250
        finally:
            await c.close()
    run(go())


# ----------------------------------------------------------- full ride ---

def test_end_without_a_session_still_answers(env):
    # e.g. simbici restarted mid-ride: the page's End ride must get an answer to leave its HUD
    async def go():
        c = await client(sim=True)
        try:
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "end"})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "finished":
                    break
            assert msg["activity_id"] is None and msg["summary"] == {}
        finally:
            await c.close()
    run(go())


def test_full_ride_over_websocket_with_workout(env, monkeypatch):
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)   # run the 4 Hz loop faster

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-buffalo.gpx")).json()
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"], "workout_id": "builtin-vo2max-5x3"})
            seen = {}
            deadline = asyncio.get_running_loop().time() + 20
            started = False
            while asyncio.get_running_loop().time() < deadline:
                msg = json.loads((await ws.receive(timeout=5)).data)
                seen[msg["type"]] = msg
                if msg["type"] == "devices":
                    assert {d["role"] for d in msg["devices"]} == {"trainer", "hr"}
                if msg["type"] == "state" and not started:
                    await ws.send_json({"cmd": "resume"})
                    started = True
                # moving, not just riding: in ERG the simulated rider starts from a standstill
                # under a light target and may need more than 3 s to roll (how long depends on
                # the random noise in its power, so on which tests ran before)
                if msg["type"] == "state" and msg["state"] == "riding" and msg["elapsed"] > 3 and msg["hr"] > 0 \
                        and msg["distance"] > 0:
                    break
            st = seen["state"]
            assert st["state"] == "riding" and st["power"] > 0 and st["distance"] > 0
            assert st["workout"]["name"] == "VO2 Max 5x3" and st["workout"]["target_w"] > 0
            for cmd in ({"cmd": "shift", "delta": 1}, {"cmd": "intensity", "delta": 0.05}, {"cmd": "skip"},
                        {"cmd": "mode", "mode": "sim"}, {"cmd": "pause"}, {"cmd": "resume"}):
                await ws.send_json(cmd)
            await asyncio.sleep(0.5)
            await ws.send_json({"cmd": "end"})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "finished":
                    break
            assert msg["activity_id"] and msg["summary"]["workout"] == "VO2 Max 5x3"
            assert msg["intervals"] and msg["intervals"][0]["label"] == "Warm up"
            aid = msg["activity_id"]
            acts = await (await c.get("/api/activities")).json()
            assert acts[0]["id"] == aid
            doc = await (await c.get(f"/api/activities/{aid}")).json()
            assert len(doc["samples"]) >= 3 and doc["samples"][0]["target"] is not None
            tcx = await (await c.get(f"/api/activities/{aid}.tcx")).text()
            root = ET.fromstring(tcx)
            assert [e for e in root.iter() if e.tag.endswith("Lap")]
            assert (await c.delete(f"/api/activities/{aid}")).status == 200
            assert await (await c.get("/api/activities")).json() == []
            await ws.close()
        finally:
            await c.close()
    run(go())


def test_out_and_back_ride_over_websocket(env, monkeypatch):
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "ebbetts-pass-west.gpx")).json()
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"], "out_and_back": True})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "session":
                    assert msg["out_and_back"] is True
                if msg["type"] == "state":
                    break
            assert abs(msg["route_length"] - 2 * body["distance_m"]) < 1
            assert msg["route_name"].endswith("(out and back)")
            await ws.send_json({"cmd": "end"})
            await ws.close()
        finally:
            await c.close()
    run(go())


def test_cli_deletes_activities(env, capsys):
    from simbici.cli import main
    d = env / "activities"
    d.mkdir(exist_ok=True)
    (d / "20261201-101010.json").write_text(json.dumps({"summary": {
        "id": "20261201-101010", "distance_m": 1000, "elapsed_s": 60, "avg_power": 100, "avg_hr": 0, "route_name": "x"}}), encoding="utf-8")
    (d / "20261201-101010.tcx").write_text("<x/>", encoding="utf-8")
    main(["activities", "rm", "20261201-101010", "../../etc/passwd"])
    out = capsys.readouterr().out
    assert "deleted 20261201-101010" in out and "no ride" in out
    assert not list(d.iterdir())


def test_race_a_ghost_over_websocket(env, monkeypatch):
    """Ride once, then race that ride: /api/ghosts offers it and state messages carry the gap."""
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def ride(ws, route_id, ghost_id=None, ticks=40):
        await ws.send_json({"cmd": "start_route", "route_id": route_id, "ghost_id": ghost_id})
        await ws.send_json({"cmd": "resume"})
        n, last, session = 0, None, None
        while n < ticks:
            msg = json.loads((await ws.receive(timeout=5)).data)
            if msg["type"] == "session":
                session = msg
            if msg["type"] == "state" and msg["state"] == "riding":
                n += 1; last = msg
        await ws.send_json({"cmd": "end"})
        while True:
            msg = json.loads((await ws.receive(timeout=5)).data)
            if msg["type"] == "finished":
                return session, last, msg

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", CLIMB)).json()
            assert await (await c.get(f"/api/ghosts?route_id={body['id']}")).json() == []
            ws = await c.ws_connect("/ws")
            _, first, done = await ride(ws, body["id"])
            assert first["ghost"] is None
            offered = await (await c.get(f"/api/ghosts?route_id={body['id']}")).json()
            assert [g["id"] for g in offered] == [done["activity_id"]]
            assert await (await c.get(f"/api/ghosts?route_id={body['id']}&out_and_back=1")).json() == []
            assert (await c.get("/api/ghosts?route_id=nope")).status == 404

            session, st, _ = await ride(ws, body["id"], ghost_id=done["activity_id"], ticks=20)
            assert session["ghost"]
            g = st["ghost"]
            assert g["activity_id"] == done["activity_id"] and g["distance"] > 0
            assert g["gap_s"] is not None and abs(g["gap_s"]) < 30
            # a bogus id is ignored, not an error
            session, st, _ = await ride(ws, body["id"], ghost_id="../../etc/passwd", ticks=2)
            assert session["ghost"] is None and st["ghost"] is None
            await ws.close()
        finally:
            await c.close()
    run(go())


def test_routes_carry_climbs_and_rides_report_them(env, monkeypatch):
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", CLIMB)).json()
            route = await (await c.get(f"/api/routes/{body['id']}")).json()
            assert route["climbs"], "the synthetic terrain climbs steadily"
            cl = route["climbs"][0]
            assert {"id", "start_m", "end_m", "category", "avg_grade"} <= set(cl)
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"]})
            await ws.send_json({"cmd": "resume"})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "state" and msg["state"] == "riding" and msg["distance"] > 0:
                    break
            assert msg["climb"]["id"] == cl["id"] and msg["climb"]["phase"] in ("on", "next")
            await ws.send_json({"cmd": "end"})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "finished":
                    break
            assert msg["summary"]["segments"] == []     # a few metres: no climb completed
            await ws.close()
        finally:
            await c.close()
    run(go())


def test_network_mode_needs_the_pin(env, monkeypatch):
    """Other devices (a tablet) must enter the PIN; this computer never has to."""
    async def go():
        c = await client(sim=True)
        try:
            assert (await c.get("/api/settings")).status == 200          # local: trusted
            monkeypatch.setattr(server, "_is_local", lambda r: False)    # now pretend to be the tablet
            monkeypatch.setattr(server, "_failed", {})
            r = await c.get("/api/settings")
            assert r.status == 403                                       # not started with --lan
            core = c.server.app[server.CORE]
            pin = server.ensure_pin(core.settings)
            assert len(pin) == 6 and pin.isdigit()
            r = await c.get("/", allow_redirects=False)
            assert r.status == 302 and r.headers["Location"] == "/login"
            assert (await c.get("/api/settings")).status == 401
            assert (await c.get("/ws")).status == 401
            r = await c.post("/login", data={"pin": "000000" if pin != "000000" else "111111"}, allow_redirects=False)
            assert "Wrong PIN" in await r.text() and server.AUTH_COOKIE not in r.cookies
            r = await c.post("/login", data={"pin": pin}, allow_redirects=False)
            assert r.status == 302 and server.AUTH_COOKIE in r.cookies
            assert (await c.get("/api/settings")).status == 200            # the cookie jar sends it from now on
            ws = await c.ws_connect("/ws")
            await ws.close()
            # a changed PIN invalidates old cookies
            core.settings.network_pin = "424242"
            assert (await c.get("/api/settings")).status == 401
            # lockout after five wrong guesses
            real_sleep = asyncio.sleep
            monkeypatch.setattr(server.asyncio, "sleep", lambda s: real_sleep(0))
            for _ in range(5):
                await c.post("/login", data={"pin": "000001"})
            r = await c.post("/login", data={"pin": "424242"}, allow_redirects=False)
            assert "Too many" in await r.text()
        finally:
            await c.close()
    run(go())


# ----------------------------------------------------------- group ride ---

def test_group_cheer_is_validated():
    from simbici import group as groups
    base = {"id": "abc", "name": "A"}
    assert groups.clean({**base, "cheer": {"to": "xyz", "n": 3}})["cheer"] == {"to": "xyz", "n": 3}
    for bad in (None, "x", {"to": "x y", "n": 1}, {"to": "xyz", "n": 0}, {"to": "xyz", "n": True},
                {"to": "xyz", "n": 2.5}, {"to": "xyz", "n": 10**7}, {"n": 1}):
        assert groups.clean({**base, "cheer": bad})["cheer"] is None


def test_group_ride_between_two_simbicis(env, monkeypatch, tmp_path):
    """A host (serve --lan) and a rider who joins it: the joiner copies the host's route,
    and on that route each sees the other on the road."""
    from simbici import group as groups

    # calls carrying the group code come from "another computer"; the test's own calls are local
    monkeypatch.setattr(server, "_is_local", lambda r: names.first(r.headers, groups.CODE_HEADER) is None)
    monkeypatch.setattr(server, "_failed", {})
    real_sleep = asyncio.sleep
    monkeypatch.setattr(server.asyncio, "sleep", lambda s: real_sleep(min(s, 0.05)) if s >= 1 else real_sleep(s))

    async def go():
        monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "host"))
        host = await client(sim=True)
        monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "joiner"))
        joiner = await client(sim=True)
        try:
            hc, jc = host.server.app[server.CORE], joiner.server.app[server.CORE]
            monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "host"))
            server.ensure_pin(hc.settings)
            hc.lan, hc.port = True, host.port
            hc.settings.rider_name = "Host"
            rid = (await (await upload(host, "/api/routes", CLIMB)).json())["id"]
            assert (await joiner.get(f"/api/routes/{rid}")).status == 404

            # a wrong code is refused, and the group code opens nothing but the group ride
            monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "joiner"))
            base = f"127.0.0.1:{host.port}"
            async with aiohttp.ClientSession(headers={groups.CODE_HEADER: hc.settings.group_code}) as http:
                assert (await http.get(f"http://{base}/api/settings")).status == 403
                assert (await http.get(f"http://{base}/api/routes/{rid}")).status == 200
            monkeypatch.setattr(server, "_failed", {})
            r = await joiner.post("/api/group/join", json={"host": base, "code": "nope", "name": "Joe"})
            for _ in range(100):
                if jc.link.status == "bad_code":
                    break
                await real_sleep(0.05)
            assert jc.link.status == "bad_code"
            monkeypatch.setattr(server, "_failed", {})

            r = await joiner.post("/api/group/join", json={"host": base, "code": hc.settings.group_code, "name": "Joe"})
            assert r.status == 200
            for _ in range(100):
                if len(hc.hub.riders()) == 2 and len(jc.group_riders()) == 2:
                    break
                await real_sleep(0.05)
            names = sorted(r["name"] for r in hc.hub.riders())
            assert names == ["Host", "Joe"]
            assert sorted(r["name"] for r in jc.group_riders()) == ["Host", "Joe"]

            # the joiner copies the route the host is on, then both ride it
            r = await joiner.post("/api/group/route", json={"route_id": rid})
            assert r.status == 200 and (await r.json())["id"] == rid
            assert (await joiner.get(f"/api/routes/{rid}")).status == 200
            hws, jws = await host.ws_connect("/ws"), await joiner.ws_connect("/ws")
            for ws in (hws, jws):
                await ws.send_json({"cmd": "start_route", "route_id": rid})
            for _ in range(200):
                hs, js = hc.session, jc.session
                if hs and js and hs.state == "riding" and js.state == "riding" and hs.distance > 1 and js.distance > 1:
                    break
                await real_sleep(0.05)

            async def seen_by(ws, name):
                for _ in range(200):
                    m = await ws.receive_json(timeout=5)
                    if m.get("type") == "state" and m.get("group"):
                        g = m["group"]
                        assert [x["name"] for x in g] == [name]
                        assert "gap_m" in g[0] and g[0]["route_id"] == rid
                        return g[0]
                raise AssertionError(f"{name} never appeared")

            await seen_by(hws, "Joe")
            await seen_by(jws, "Host")

            # a thumbs-up (not to ourselves): the joiner's next state carries it to the host
            assert (await joiner.post("/api/group/cheer", json={"to": jc.rider_id})).status == 400
            assert (await joiner.post("/api/group/cheer", json={"to": "../x"})).status == 400
            assert (await joiner.post("/api/group/cheer", json={"to": hc.rider_id})).status == 200
            joe = {}
            for _ in range(200):
                joe = next((r for r in hc.hub.riders() if r["name"] == "Joe"), {})
                if joe.get("cheer"):
                    break
                await real_sleep(0.05)
            assert joe["cheer"] == {"to": hc.rider_id, "n": 1}
            for ws in (hws, jws):
                await ws.send_json({"cmd": "end"})
                await ws.close()

            # leaving: the host drops the rider
            assert (await joiner.delete("/api/group")).status == 200
            for _ in range(100):
                if [r["name"] for r in hc.hub.riders()] == ["Host"]:
                    break
                await real_sleep(0.05)
            assert [r["name"] for r in hc.hub.riders()] == ["Host"]
        finally:
            await joiner.close()
            await host.close()
    run(go())


def test_group_rider_state_is_sanitised():
    from simbici.group import clean, host_url
    assert clean({"id": "../x"}) is None
    r = clean({"id": "abc", "name": "x" * 99, "distance": "nan", "speed_kmh": 1e9, "state": "hacked",
               "route_id": "<script>"})
    assert len(r["name"]) == 24 and r["distance"] == 0 and r["speed_kmh"] == 150
    assert r["state"] == "menu" and r["route_id"] is None
    assert host_url("192.168.1.5") == "http://192.168.1.5:8765"
    assert host_url("http://pi.local:9000/") == "http://pi.local:9000"
    assert host_url("mypc.local") == "http://mypc.local:8765"
    assert host_url("relay.example.org") == "https://relay.example.org"
    assert host_url("relay.example.org:8766") == "http://relay.example.org:8766"
    assert host_url("wss://relay.example.org/") == "https://relay.example.org"


def test_shared_routes_are_validated():
    from simbici.group import clean_route, new_room_code, room_key
    good = {"id": "abc123", "name": "Climb", "distance_m": 10, "ascent_m": 1, "loop": False,
            "points": [[1, 2, 3, 0], [1.0001, 2, 4, 10]], "ele_dem": None, "climbs": [1], "evil": "x"}
    r = clean_route(good)
    assert r["points"][1] == [1.0001, 2.0, 4.0, 10.0] and "evil" not in r and "climbs" not in r
    assert clean_route({**good, "id": "../../etc"}) is None
    assert clean_route({**good, "points": [[1, 2, 3, 0], [91, 2, 3, 5]]}) is None
    assert clean_route({**good, "points": [[1, 2, "nan", 0], [1, 2, 3, 5]]}) is None
    assert clean_route({**good, "points": [[1, 2, 3, 0]]}) is None
    assert clean_route({**good, "ele_dem": [1]}) is None
    code = new_room_code()
    assert room_key(code.lower().replace("-", " ")) == code.replace("-", "")
    assert room_key("1234") is None


def test_group_ride_over_a_relay(env, monkeypatch, tmp_path):
    """One rider starts an online ride on a relay; another joins with the relay's address and
    the room code, copies the route through the relay, and they see each other on the road.
    A wrong code finds an empty room, never somebody else's ride."""
    from simbici import group as groups
    real_sleep = asyncio.sleep
    monkeypatch.setattr(server.asyncio, "sleep", lambda s: real_sleep(min(s, 0.05)) if s >= 1 else real_sleep(s))

    async def wait(cond, what):
        for _ in range(200):
            if cond():
                return
            await real_sleep(0.05)
        raise AssertionError(what)

    async def go():
        relay = groups.Relay()
        rs = TestServer(relay.app())
        await rs.start_server()
        relay_addr = f"http://127.0.0.1:{rs.port}"
        monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "a"))
        a = await client(sim=True)
        monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "b"))
        b = await client(sim=True)
        try:
            ac, bc = a.server.app[server.CORE], b.server.app[server.CORE]
            monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "a"))
            rid = (await (await upload(a, "/api/routes", CLIMB)).json())["id"]
            info = await (await a.post("/api/group/online", json={"relay": relay_addr, "name": "Ann"})).json()
            code = info["joined"]["online_code"]
            assert len(code) == 11 and info["relay"] == relay_addr and ac.settings.relay_url == relay_addr
            await wait(lambda: ac.link.status == "connected", "never connected")
            aws = await a.ws_connect("/ws")
            await aws.send_json({"cmd": "start_route", "route_id": rid})
            await wait(lambda: ac.session is not None, "A never started")

            monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "b"))
            # a wrong code: an empty room of its own
            r = await b.post("/api/group/join", json={"host": relay_addr, "code": "ZZZZZ-ZZZZZ", "name": "Ben"})
            await wait(lambda: bc.link.status == "connected", "wrong room never connected")
            await real_sleep(0.3)
            assert [x["name"] for x in bc.group_riders()] == ["Ben"]
            # the right one, typed in lower case with a space
            r = await b.post("/api/group/join", json={"host": relay_addr, "code": code.lower().replace("-", " "), "name": "Ben"})
            assert r.status == 200
            await wait(lambda: sorted(x["name"] for x in bc.group_riders()) == ["Ann", "Ben"], "B never saw A")
            await wait(lambda: sorted(x["name"] for x in ac.group_riders()) == ["Ann", "Ben"], "A never saw B")

            # B copies A's route through the relay and rides it with A
            await wait(lambda: any(room.find_route(rid) for room in relay.rooms.values()), "route never shared")
            r = await b.post("/api/group/route", json={"route_id": rid})
            assert r.status == 200 and (await r.json())["id"] == rid
            bws = await b.ws_connect("/ws")
            await bws.send_json({"cmd": "start_route", "route_id": rid})
            await wait(lambda: bc.session is not None, "B never started")
            for _ in range(200):
                m = await bws.receive_json(timeout=5)
                if m.get("type") == "state" and m.get("group"):
                    assert [x["name"] for x in m["group"]] == ["Ann"]
                    break
            else:
                raise AssertionError("Ann not on the road")
            # the route is not given out without the room code
            async with aiohttp.ClientSession() as http:
                assert (await http.get(f"{relay_addr}/api/routes/{rid}")).status == 404
            for ws in (aws, bws):
                await ws.send_json({"cmd": "end"})
                await ws.close()
        finally:
            await a.close()
            await b.close()
            await rs.close()
    run(go())


def test_route_scenery_endpoint_and_gravel(env, monkeypatch):
    """Scenery is downloaded once, cached, and gravel on the route slows the ride down."""
    from simbici import osm
    calls = []

    def fake_overpass(q, urls=None):
        calls.append(q)
        return {"elements": []}
    monkeypatch.setattr(osm, "overpass", fake_overpass)
    monkeypatch.setattr(osm, "_failed", {})

    async def go():
        c = await client()
        try:
            rid = (await (await upload(c, "/api/routes", CLIMB)).json())["id"]
            a = await (await c.get(f"/api/routes/{rid}/scenery")).json()
            b = await (await c.get(f"/api/routes/{rid}/scenery")).json()
            assert a["version"] == osm.VERSION and a == b and len(calls) == 1
            assert (await c.get("/api/routes/ffffff/scenery")).status == 404

            # mark the whole route as gravel in the cache: a new ride rolls slower
            from simbici import config
            p = osm.cache_path(config.cache_dir(), rid)
            data = json.loads(p.read_text(encoding="utf-8"))
            data["surface"] = [[0, 1e6, "gravel"]]
            p.write_text(json.dumps(data), encoding="utf-8")
            core = c.server.app[server.CORE]
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": rid})
            for _ in range(100):
                if core.session:
                    break
                await asyncio.sleep(0.02)
            s = core.session
            assert s.surface() == "gravel" and s.snapshot()["surface"] == "gravel"
            s.state = "riding"
            s.tick(0.1)
            assert s.bike.crr > s.base_crr * 2
            await ws.close()
        finally:
            await c.close()
    run(go())


def test_scenery_says_when_to_ask_again_after_overpass_failed(env, monkeypatch):
    """OpenStreetMap busy: the answer has no buildings but says when to ask again, and then
    they come (the ride doesn't go without them for the rest of the session)."""
    from simbici import osm
    up = {"ok": False}

    def fake_overpass(q, urls=None):
        if not up["ok"]:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return {"elements": []}
    monkeypatch.setattr(osm, "overpass", fake_overpass)
    monkeypatch.setattr(osm, "_failed", {})

    async def go():
        c = await client()
        try:
            rid = (await (await upload(c, "/api/routes", CLIMB)).json())["id"]
            a = await (await c.get(f"/api/routes/{rid}/scenery")).json()
            assert "version" not in a and 5 <= a["retry_s"] <= osm.RETRY_FAILED_S
            up["ok"] = True
            osm._failed[rid] -= osm.RETRY_FAILED_S            # the wait is over
            b = await (await c.get(f"/api/routes/{rid}/scenery")).json()
            assert b["version"] == osm.VERSION and "retry_s" not in b
        finally:
            await c.close()
    run(go())


def test_a_route_goes_through_its_tunnels_once_unless_ridden_or_a_copy(env, monkeypatch):
    """Heights from the elevation model and a tunnel in OpenStreetMap: the stored route runs
    level through it, once, and the page is told to load the route again. Not a copy of
    another simbici's route (the host's road, by fingerprint), nor the route being ridden."""
    from simbici import osm
    from simbici.route import RouteStore, route_fingerprint
    from simbici import config
    monkeypatch.setattr(osm, "overpass", lambda q, urls=None: {"elements": []})
    monkeypatch.setattr(osm, "_failed", {})
    real = osm.fetch
    monkeypatch.setattr(osm, "fetch", lambda *a, **k: {**real(*a, **k), "tunnels": [[400.0, 900.0]]})

    def hill(store, rid, **extra):
        r = store.get(rid)
        for p in r["points"]:
            p[2] = round(100 + max(0.0, 80 * (1 - abs(p[3] - 650) / 400)), 2)
        r["ele_dem"] = [p[2] for p in r["points"]]
        r.update(extra)
        store.save(r)
        return route_fingerprint(r)

    async def go():
        c = await client()
        try:
            store = RouteStore(config.routes_dir())
            ids = [(await (await upload(c, "/api/routes", CLIMB)).json())["id"] for _ in range(3)]
            own, copy, ridden = ids
            fp = {own: hill(store, own), copy: hill(store, copy, copy_of={"id": "x", "route_hash": "h", "kind": "group copy"}),
                  ridden: hill(store, ridden)}
            core = c.server.app[server.CORE]
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": ridden})
            for _ in range(100):
                if core.session:
                    break
                await asyncio.sleep(0.02)
            a = await (await c.get(f"/api/routes/{own}/scenery")).json()
            assert a["route_changed"] and a["tunnels"] == [[400.0, 900.0]]
            r = store.get(own)
            assert route_fingerprint(r) != fp[own] and max(p[2] for p in r["points"]) < 101
            b = await (await c.get(f"/api/routes/{own}/scenery")).json()
            assert "route_changed" not in b                                   # once
            for rid in (copy, ridden):
                x = await (await c.get(f"/api/routes/{rid}/scenery")).json()
                assert "route_changed" not in x and route_fingerprint(store.get(rid)) == fp[rid]
            await ws.close()
        finally:
            await c.close()
    run(go())


def test_imagery_switches_to_bing_only_with_a_cesium_token(env):
    async def go():
        c = await client()
        try:
            t = await (await c.get("/api/tiles")).json()
            assert t["imagery"]["kind"] == "imagery" and "Esri" in t["imagery"]["attribution"]
            await c.put("/api/settings", json={"imagery_provider": "bing"})
            assert (await (await c.get("/api/tiles")).json())["imagery"]["kind"] == "imagery"   # no token yet
            await c.put("/api/settings", json={"cesium_ion_token": "tok"})
            t = await (await c.get("/api/tiles")).json()
            assert t["imagery"]["kind"] == "bing" and "Cesium ion" in t["imagery"]["attribution"]
            assert t["elevation"]["kind"] == "elevation"
            assert json.loads((env / "settings.json").read_text(encoding="utf-8"))["cesium_ion_token"] == "tok"
            assert (await c.get("/tiles/nope/1/0/0")).status == 404
        finally:
            await c.close()
    run(go())


def test_sim_rider_effort_level_is_shown(env):
    """easier/harder change the simulated rider's effort; the device list carries the level."""
    async def go():
        c = await client(sim=True)
        try:
            ws = await c.ws_connect("/ws")

            async def trainer_effort(want):
                deadline = asyncio.get_running_loop().time() + 10
                while asyncio.get_running_loop().time() < deadline:
                    msg = json.loads((await ws.receive(timeout=5)).data)
                    if msg["type"] == "devices":
                        tr = next(d for d in msg["devices"] if d["role"] == "trainer")
                        if tr.get("effort") == want:
                            return tr
                raise AssertionError(f"effort {want} never shown")

            assert (await trainer_effort(1.0))["kind"] == "sim"
            for _ in range(3):
                await ws.send_json({"cmd": "effort", "delta": 0.1})
            await trainer_effort(1.3)          # rounded: no 1.3000000000000003
            for _ in range(30):
                await ws.send_json({"cmd": "effort", "delta": -0.1})
            await trainer_effort(0.5)          # never below the floor (50 %)
            await ws.close()
        finally:
            await c.close()
    run(go())


def test_ride_a_part_over_websocket_and_its_ghosts(env, monkeypatch):
    """The ride setup's From / To: start_route rides only that part, and /api/ghosts answers for it."""
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "ebbetts-pass-east.gpx")).json()
            q = f"/api/ghosts?route_id={body['id']}&part_from=2000&part_to=9000"
            r = await c.get(q)
            assert r.status == 200 and await r.json() == []
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"], "part_from": 2000, "part_to": 9000})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "state":
                    break
            assert abs(msg["route_length"] - 7000) < 1
            assert "(km 2.0-9.0)" in msg["route_name"] and msg["route_id"] == f"{body['id']}:part:2000-9000"
            await ws.send_json({"cmd": "end"})
            await ws.close()
        finally:
            await c.close()
    run(go())


def test_route_summits_endpoint(env, monkeypatch):
    from simbici import summits
    async def go():
        c = await client()
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "ebbetts-pass-east.gpx")).json()
            monkeypatch.setattr(summits.osm, "overpass", lambda q, urls=None: {"elements": []})
            j = await (await c.get(f"/api/routes/{body['id']}/summits")).json()
            assert j == {"names": {}}
            assert (await c.get("/api/routes/nope/summits")).status == 404
            c.server.app[server.CORE].settings.scenery_from_osm = False
            assert await (await c.get(f"/api/routes/{body['id']}/summits")).json() == {"off": True}
        finally:
            await c.close()
    run(go())


def test_route_estimate_and_for_a_part(env):
    async def go():
        c = await client()
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "ebbetts-pass-east.gpx")).json()
            e = await (await c.get(f"/api/routes/{body['id']}/estimate?pct=0.7")).json()
            assert e["time_s"] > 0 and e["kj"] > 0 and e["pct"] == 0.7 and len(e["carbs_g"]) == 2
            part = await (await c.get(f"/api/routes/{body['id']}/estimate?pct=0.7&part_from=0&part_to=5000")).json()
            assert 0 < part["time_s"] < e["time_s"]
            assert (await c.get("/api/routes/nope/estimate")).status == 404
            bad = await (await c.get(f"/api/routes/{body['id']}/estimate?pct=nan")).json()
            assert bad["pct"] == 0.65
            hi = await (await c.get(f"/api/routes/{body['id']}/estimate?pct=0.7&altitude=low")).json()
            assert hi["time_s"] > e["time_s"] and hi["altitude_loss"] > 0
            odd = await (await c.get(f"/api/routes/{body['id']}/estimate?pct=0.7&altitude=moon")).json()
            assert odd["time_s"] == e["time_s"]
            # the ride summary sets each climb's time beside the plan by id (app.js planColumn): the
            # estimate's climbs are the ones a ride of the route, or of the same part, is timed on
            from simbici.route import part_of
            from simbici.segments import find_climbs, find_sprints
            data = c.server.app[server.CORE].routes.get(body["id"])
            whole = find_climbs(data["points"])
            assert [x["id"] for x in e["climbs"]] == [x["id"] for x in whole] and whole
            L = data["points"][-1][3]
            pd = part_of(data, L * 0.3, L, whole, find_sprints(data["points"], whole))
            pe = await (await c.get(f"/api/routes/{body['id']}/estimate?pct=0.7&part_from={L * 0.3}&part_to={L}")).json()
            assert [x["id"] for x in pe["climbs"]] == [x["id"] for x in pd["part_climbs"]]
            assert pd["id"].split(":part:")[0] == body["id"]
        finally:
            await c.close()
    run(go())
