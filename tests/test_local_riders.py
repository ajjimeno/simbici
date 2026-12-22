import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from simbici import config, riders, server


def test_household(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    config.Settings(trainer_address="trainer", hr_address="personal").save()
    routes = config.routes_dir()
    with riders.selected("Alex"):
        first = config.home()
        assert config.routes_dir() == routes
        assert config.Settings.load().trainer_address == "trainer"
        assert not config.Settings.load().hr_address
        (first / "progress-owner").write_text("alex", encoding="utf-8")
        (config.activities_dir() / "ride.json").write_text("{}", encoding="utf-8")
    with riders.selected("Kim"):
        assert not (config.home() / "progress-owner").exists()
        assert not list(config.activities_dir().iterdir())
    with riders.selected("alex"):
        assert (config.home() / "progress-owner").read_text(encoding="utf-8") == "alex"
    assert config.home() == tmp_path
    with pytest.raises(argparse.ArgumentTypeError):
        with riders.selected("../other"):
            pytest.fail()


def test_guest(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))

    async def check():
        async with TestClient(TestServer(server.make_app(sim=True))) as client:
            for path in ("connect", "callback"):
                response = await client.get("/api/account/" + path, allow_redirects=False)
                assert response.status == 403

    with riders.selected("guest"):
        folder = config.home()
        assert config.routes_dir().parent == folder
        asyncio.run(check())
    assert not folder.exists()
    assert not config.guest


def test_connection_and_pending_uploads_survive_switch(tmp_path, monkeypatch):
    from simbici import account
    from simbici.ride_uploads import RideUploads

    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    settings = config.Settings(accounts_url="https://example.org")
    with riders.selected("Alex"):
        account.save(dict(url=settings.accounts_url, id="acct-1", token="a" * 32,
                          activity_token="b" * 32))
        uploads = RideUploads(settings)
        assert uploads.connection()["id"] == "acct-1"
        uploads.state["jobs"]["ride"] = {}
        uploads.persist()
    for other in ("default", "guest", "Kim"):
        with riders.selected(other):
            assert account.load() is None
            assert RideUploads(settings).state == {}
    with riders.selected("Alex"):
        restored = RideUploads(settings)
        assert restored.connection()["id"] == "acct-1"
        assert "ride" in restored.state["jobs"]


def test_guest_ignores_restored_connections(tmp_path, monkeypatch):
    from simbici import account, upload

    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))

    async def check():
        async with TestClient(TestServer(server.make_app(sim=True))) as client:
            for path in ("connect", "callback"):
                response = await client.get("/api/strava/" + path, allow_redirects=False)
                assert response.status == 403
            assert (await client.post("/api/restore/preview", data=b"zip")).status == 403
            assert (await client.post("/api/restore", json={"mode": "replace", "conflicts": "newer"})).status == 403

    with riders.selected("guest"):
        # as a backup restore would leave them
        config.write_private(config.home() / "account.json", '{"token": "%s", "id": "acct-1"}' % ("a" * 32))
        config.write_private(config.home() / "strava_token.json", '{"access_token": "x"}')
        assert account.load() is None
        assert upload.strava_token() is None
        with pytest.raises(account.AccountError):
            account.save({"id": "acct-1", "token": "a" * 32})
        asyncio.run(check())


def test_every_rider_sharing_routes_keeps_its_races(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    with riders.selected("Alex"):
        pass
    with riders.selected("Kim"):
        homes = config.route_homes()
    assert homes == [tmp_path, tmp_path / "riders" / "rider-alex", tmp_path / "riders" / "rider-kim"]
    assert config.route_homes() == homes
    with riders.selected("guest"):
        assert config.route_homes() == [config.home()]


def test_remove_copies_stops_when_a_riders_races_are_unreadable(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    with riders.selected("Alex"):
        tokens = config.home() / "race_tokens.json"

    async def check():
        async with TestClient(TestServer(server.make_app(sim=True))) as client:
            response = await client.post("/api/routes/remove-copies")
            assert response.status == 409
            assert (await response.json())["code"] == "race_tokens_unreadable"

    for damaged in ("{not json", "[]", "null"):
        tokens.write_text(damaged, encoding="utf-8")
        with riders.selected("Kim"):
            asyncio.run(check())


def test_builder_knows_the_rider(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))

    async def rider():
        async with TestClient(TestServer(server.make_app(sim=True))) as client:
            return (await (await client.get("/api/builder/info")).json())["rider"]

    assert asyncio.run(rider()) == ""
    for name in ("Alex", "guest"):
        with riders.selected(name):
            assert asyncio.run(rider()) == name.lower()
    assert config.rider_name == ""


# ------------------------------------------------- "Who's riding?" on the page --

def test_a_new_rider_from_the_page(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    config.Settings(trainer_address="trainer", hr_address="personal", rider_name="Ana").save()
    assert riders.create("  José   María ") == "jose-maria"
    assert config.home() == tmp_path and config.rider_name == ""       # nobody was switched
    d = config.Settings.load(tmp_path / "riders" / "rider-jose-maria")
    assert (d.rider_name, d.trainer_address, d.hr_address) == ("José María", "trainer", "")
    assert [(r["id"], r["name"]) for r in riders.listing()] == [("default", "Ana"), ("jose-maria", "José María")]
    assert d.look["jersey"]["colors"][0] == riders.JERSEYS[0][0]
    for name, why in (("José maría", "rider_exists"), ("ana", "rider_exists"), ("", "rider_name_invalid"),
                      ("///", "rider_name_invalid"), ("guest", "rider_name_invalid"), (None, "rider_name_invalid")):
        with pytest.raises(ValueError, match=why):
            riders.create(name)
    (tmp_path / "riders" / "rider-jose-maria" / "settings.json").write_text("[broken", encoding="utf-8")
    assert riders.listing()[1]["name"] == "Jose-maria"
    with riders.selected("kim"):
        assert [r["id"] for r in riders.listing()] == ["default", "jose-maria", "kim"]      # the same list for everyone
        assert riders.create("Lee") == "lee"
    assert (tmp_path / "riders" / "rider-lee").is_dir()


def test_the_lan_pin_is_the_computers(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    config.Settings(network_pin="123456", network_secret="s" * 32).save()
    for name in ("alex", "guest"):
        with riders.selected(name):
            s = config.Settings.load()
            assert (s.network_pin, s.network_secret) == ("123456", "s" * 32)


def test_riders_api(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    stopped = []
    monkeypatch.setattr(server.App, "_stop_server", staticmethod(lambda: stopped.append(1)))

    async def go():
        app = server.make_app(sim=True)
        core = app[server.CORE]
        async with TestClient(TestServer(app)) as c:
            async def post(**d):
                r = await c.post("/api/riders", json=d)
                return r.status, await r.json()

            assert (await post(id="guest"))[0] == 409                 # nobody would start it again
            core.can_switch = True
            d = await (await c.get("/api/riders")).json()
            assert d["current"] == "default" and not d["ask"]         # one rider: no question
            riders.create("Alex")
            assert (await (await c.get("/api/riders")).json())["ask"]
            assert await post(id="default") == (200, {"id": "default", "switching": False})
            assert not (await (await c.get("/api/riders")).json())["ask"]     # answered
            assert (await post(id="nobody"))[0] == 404 and (await post(id="../alex"))[0] == 404
            assert (await post(name="Alex"))[1]["code"] == "rider_exists"

            class Riding:
                state = "riding"
            core.session = Riding()
            assert (await post(id="alex"))[1]["code"] == "rider_switch_riding" and core.switch_to is None
            core.session = None
            assert await post(id="alex") == (200, {"id": "alex", "switching": True})
            assert await post(id="guest") == (200, {"id": "alex", "switching": True})     # the first one counts
            reply = await core.command({"cmd": "start_route", "route_id": "abcdef12"})
            assert reply["type"] == "error"
            r = await c.put("/api/settings", json={"ftp_w": 300})
            assert (r.status, (await r.json())["code"]) == (503, "rider_switching")
            await asyncio.sleep(0.5)
            assert stopped == [1]
    asyncio.run(go())


def test_a_page_of_another_rider_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))

    async def go():
        async with TestClient(TestServer(server.make_app(sim=True))) as c:
            assert '<meta name="simbici-rider" content="alex">' in await (await c.get("/")).text()
            ftp = (await (await c.get("/api/settings")).json())["ftp_w"]
            r = await c.put("/api/settings", json={"ftp_w": 321}, headers={server.RIDER_HEADER: "default"})
            assert (r.status, (await r.json())["code"]) == (409, "rider_changed")
            assert (await (await c.get("/api/settings")).json())["ftp_w"] == ftp
            ws = await c.ws_connect("/ws?rider=default")
            await ws.receive(timeout=5)
            assert ws.close_code == server.WS_OTHER_RIDER
            ws = await c.ws_connect("/ws?rider=alex")
            assert (await ws.receive_json(timeout=5))["type"]
            r = await c.put("/api/settings", json={"ftp_w": 321}, headers={server.RIDER_HEADER: "alex"})
            assert r.status == 200
    with riders.selected("alex"):
        asyncio.run(go())


def test_switching_waits_for_a_ride_to_be_saved_and_uploaded(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    riders.create("Alex")
    order = []
    monkeypatch.setattr(server.App, "_stop_server", staticmethod(lambda: order.append("stop")))

    class Finishing:
        state = "finished"

        async def stop(self):
            await asyncio.sleep(0.1)
            order.append("saved")

    async def go():
        app = server.make_app(sim=True)
        core = app[server.CORE]
        async with TestClient(TestServer(app)) as c:
            async def upload(aid):
                await asyncio.sleep(0.8)
                order.append("uploaded " + aid)
            core.can_switch, core.session, core.auto_upload = True, Finishing(), upload
            core._upload_later("ride")
            assert (await c.post("/api/riders", json={"id": "alex"})).status == 200
            await asyncio.sleep(1.5)
            assert order == ["saved", "uploaded ride", "stop"]
            core.session = None
    asyncio.run(go())


def test_rider_folders_that_are_links_or_odd_are_left_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    (tmp_path / "riders" / "rider-old copy").mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    (other / "settings.json").write_text("{}", encoding="utf-8")
    try:
        (tmp_path / "riders" / "rider-alex").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("no symbolic links here")
    assert riders.names() == []
    with pytest.raises(ValueError, match="rider_exists"):
        riders.create("Alex")
    assert (other / "settings.json").read_text(encoding="utf-8") == "{}"


def test_a_named_rider_first_with_lan_makes_the_computers_pin(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    pins = []
    for name in ("alex", "kim", "guest", "default"):
        with riders.selected(name):
            s = config.Settings.load()
            pins.append((server.ensure_pin(s), s.network_secret))
    assert len(set(pins)) == 1 and len(pins[0][0]) == 6


def open_page(port):
    """The page's websocket, left open and never answering (a tablet gone to sleep)."""
    s = socket.create_connection(("127.0.0.1", port), 10)
    s.sendall(f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
              "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
    assert b"101" in s.recv(64)
    return s


def test_switching_restarts_simbici_as_the_other_rider(tmp_path):
    """The real thing: `simbici serve` in a process of its own, twice over."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "SIMBICI_HOME": str(tmp_path), "SIMBICI_SAMPLES": "0"}
    log = open(tmp_path / "log.txt", "w", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-m", "simbici", "serve", "--sim", "--no-browser", "--port", str(port)],
                         env=env, stdout=log, stderr=subprocess.STDOUT, cwd=Path(__file__).parent.parent)
    url = f"http://127.0.0.1:{port}/api/riders"

    def call(body=None):
        req = urllib.request.Request(url, json.dumps(body).encode() if body else None, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())

    def current(want):
        end = time.time() + 60
        while time.time() < end:
            try:
                d = call()
                if d["current"] == want and not d["switching"]:
                    return d
            except OSError:
                pass
            assert p.poll() is None, (tmp_path / "log.txt").read_text(encoding="utf-8", errors="replace")
            time.sleep(0.2)
        raise AssertionError(f"never became {want}: " + (tmp_path / "log.txt").read_text(encoding="utf-8", errors="replace"))

    try:
        current("default")
        page = open_page(port)                      # an open page doesn't hold the switch up
        t = time.time()
        assert call({"name": "Alex"}) == {"id": "alex", "switching": True}
        assert not current("alex")["ask"]
        assert time.time() - t < 40
        page.close()
        assert call({"id": "guest"})["switching"]
        current("guest")
        assert call({"id": "default"})["switching"]
        current("default")
        assert not list((tmp_path / "riders").glob("*guest*"))
    finally:
        if os.name == "nt":      # the waiting process and the one it started
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            p.terminate()
        p.wait(20)
        log.close()


def test_somebody_who_used_simbici_before_there_were_riders_notices_nothing(tmp_path, monkeypatch):
    """Their data folder is the default rider's, where it is: not moved, not rewritten, not asked."""
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    (tmp_path / "activities").mkdir()
    (tmp_path / "activities" / "20260101-080000.json").write_text('{"summary": {}}', encoding="utf-8")
    (tmp_path / "settings.json").write_text('{"ftp_w": 287, "rider_weight_kg": 71.5}', encoding="utf-8")
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    async def go():
        app = server.make_app(sim=True)
        app[server.CORE].can_switch = True
        async with TestClient(TestServer(app)) as c:
            d = await (await c.get("/api/riders")).json()
            assert not d["ask"] and d["current"] == "default" and [(r["id"], r["name"]) for r in d["riders"]] == [("default", "")]
            assert (await (await c.get("/api/settings")).json())["ftp_w"] == 287
    with riders.selected("default"):
        asyncio.run(go())
    riders.create("Alex")            # and their files stay the same when somebody else joins
    after = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert before.items() <= after.items() and not (tmp_path / "riders" / "rider-alex" / "activities").exists()


def test_riders_share_the_map_data_but_a_guest_leaves_none(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    shared = config.cache_dir()
    assert shared == tmp_path / "cache"
    for name in ("alex", "kim"):
        with riders.selected(name):
            assert config.cache_dir() == shared
            assert config.workouts_dir().parent == config.home() != tmp_path
            assert config.own_cache_dir().parent == config.home()         # road routing: where they clicked
            s = config.Settings.load()
            s.tile_sources["imagery"]["url"] = "https://tiles.example.org/{z}/{x}/{y}"
            s.save()
        with riders.selected(name):                                       # other pictures: not mixed
            assert config.cache_dir().parent == config.home()
    with riders.selected("guest"):
        assert config.cache_dir().parent == config.home() != tmp_path
