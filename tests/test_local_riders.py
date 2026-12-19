import argparse
import asyncio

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
