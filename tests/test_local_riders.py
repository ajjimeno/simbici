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
