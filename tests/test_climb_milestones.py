"""Climb milestones: the setting (off / visual / voice, every 10 or 25 %) saved with the other
settings, and the milestone logic and texts in simbici/web/climb-milestones.js under node."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici.config import Settings, SettingsError

ROOT = Path(__file__).resolve().parent.parent


def test_setting_defaults_and_choices(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    s = Settings()
    assert s.climb_milestones == "visual" and s.climb_milestones_every == 10
    s.update({"climb_milestones": "Voice", "climb_milestones_every": "25"}, strict=True)
    assert s.climb_milestones == "voice" and s.climb_milestones_every == 25
    s.update({"climb_milestones": "off", "climb_milestones_every": 10.0}, strict=True)
    assert s.climb_milestones == "off" and s.climb_milestones_every == 10
    for bad in ({"climb_milestones": "loud"}, {"climb_milestones": True}, {"climb_milestones": None},
                {"climb_milestones_every": 33}, {"climb_milestones_every": "ten"}, {"climb_milestones_every": True}):
        with pytest.raises(SettingsError) as e:
            s.update(bad, strict=True)
        assert set(e.value.errors) == set(bad)
    assert s.climb_milestones == "off" and s.climb_milestones_every == 10       # nothing applied
    s.climb_milestones = "voice"
    s.save()
    assert Settings.load().climb_milestones == "voice"
    # a hand-edited bad value keeps the default; the rest loads
    (tmp_path / "settings.json").write_text(json.dumps({"climb_milestones": "shout", "climb_milestones_every": 7, "ftp_w": 260}), encoding="utf-8")
    s = Settings.load()
    assert s.climb_milestones == "visual" and s.climb_milestones_every == 10 and s.ftp_w == 260


def test_setting_through_the_api(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    from aiohttp.test_utils import TestClient, TestServer

    import simbici.server as server

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            st = await (await c.get("/api/settings")).json()
            assert st["climb_milestones"] == "visual" and st["climb_milestones_every"] == 10
            # the Rider tab's selects send strings
            r = await c.put("/api/settings", json={"climb_milestones": "voice", "climb_milestones_every": "25"})
            assert r.status == 200
            st = await r.json()
            assert st["climb_milestones"] == "voice" and st["climb_milestones_every"] == 25
            r = await c.put("/api/settings", json={"climb_milestones": "sometimes"})
            assert r.status == 400 and "climb_milestones" in (await r.json())["fields"]
            saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
            assert saved["climb_milestones"] == "voice" and saved["climb_milestones_every"] == 25
        finally:
            await c.close()
    asyncio.run(go())


def test_rider_tab_offers_the_setting():
    app = (ROOT / "simbici/web/app.js").read_text(encoding="utf-8")
    assert "['climb_milestones', 'select', ['off', 'visual', 'voice']]" in app
    assert "['climb_milestones_every', 'select', ['10', '25']]" in app
    assert 'href="/static/climb-milestones.css"' in (ROOT / "simbici/web/index.html").read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_climb_milestones_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/climb-milestones.test.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "climb milestones: ok" in r.stdout


def test_time_of_day_is_a_choice():
    from simbici.config import Settings
    s = Settings()
    assert s.time_of_day == "morning"
    s.update({"time_of_day": "Evening"}, strict=True)
    assert s.time_of_day == "evening"
    with pytest.raises(ValueError):
        s.update({"time_of_day": "midnight"}, strict=True)
    assert s.time_of_day == "evening"


def test_fuel_reminders_are_choices():
    from simbici.config import Settings
    s = Settings()
    assert s.fuel_reminders == "off" and s.fuel_carbs_h == 60
    s.update({"fuel_reminders": "Voice", "fuel_carbs_h": "90"}, strict=True)
    assert s.fuel_reminders == "voice" and s.fuel_carbs_h == 90
    for bad in ({"fuel_reminders": "loud"}, {"fuel_carbs_h": 200}, {"fuel_carbs_h": True}):
        with pytest.raises(ValueError):
            s.update(bad, strict=True)
    assert s.fuel_reminders == "voice" and s.fuel_carbs_h == 90
