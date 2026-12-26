"""Planned workouts from intervals.icu (intervals_plan.py), against a fake intervals.icu."""
import asyncio
import base64

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import simbici.server as server
from simbici import intervals_plan as ip
from simbici import upload as up

ZWO = b"""<workout_file><name>Sweet spot 2x20</name><description>From the coach</description><sportType>bike</sportType>
<workout><Warmup Duration="600" PowerLow="0.45" PowerHigh="0.75"/><SteadyState Duration="1200" Power="0.9"/>
<SteadyState Duration="300" Power="0.55"/><SteadyState Duration="1200" Power="0.9"/><Cooldown Duration="600" PowerLow="0.6" PowerHigh="0.4"/></workout></workout_file>"""


def test_only_ride_workouts_soonest_first():
    got = ip.planned([
        {"id": 3, "category": "WORKOUT", "type": "Ride", "name": "Long ride", "start_date_local": "2027-01-03T00:00:00", "moving_time": 10800},
        {"id": 1, "category": "WORKOUT", "type": "VirtualRide", "name": "Sweet spot", "start_date_local": "2027-01-01T00:00:00", "icu_training_load": 80},
        {"id": 2, "category": "WORKOUT", "type": "Run", "name": "Easy run", "start_date_local": "2027-01-02T00:00:00"},
        {"id": 4, "category": "NOTE", "type": "Ride", "name": "Rest", "start_date_local": "2027-01-02T00:00:00"},
        {"id": "x", "category": "WORKOUT", "type": "Ride"}, "junk"], {"intervals:3"})
    assert [(w["id"], w["date"], w["imported"]) for w in got] == [(1, "2027-01-01", False), (3, "2027-01-03", True)]
    assert got[0]["load"] == 80 and got[1]["duration_s"] == 10800
    assert ip.planned({"not": "a list"}, set()) == []


class FakeIcu:
    def __init__(self):
        self.calls = []
        self.app = web.Application()
        self.app.router.add_get("/api/v1/athlete/{id}/events", self.events)
        self.app.router.add_get("/api/v1/athlete/{id}/events/{eid}/download.zwo", self.zwo)

    def ok(self, request):
        auth = base64.b64decode(request.headers.get("Authorization", "Basic ").split(" ")[1]).decode()
        return auth == "API_KEY:icu-key" and request.match_info["id"] == "0"

    async def events(self, request):
        self.calls.append(("events", dict(request.query)))
        if not self.ok(request):
            return web.json_response({"status": 401}, status=401)
        return web.json_response([{"id": 7, "category": "WORKOUT", "type": "Ride", "name": "Sweet spot 2x20",
                                   "start_date_local": request.query["oldest"] + "T00:00:00", "moving_time": 3900}])

    async def zwo(self, request):
        self.calls.append(("zwo", request.match_info["eid"]))
        if not self.ok(request):
            return web.json_response({"status": 401}, status=401)
        if request.match_info["eid"] != "7":
            return web.json_response({"status": 404}, status=404)
        return web.Response(body=ZWO, content_type="application/xml")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    return tmp_path


def test_list_and_import_over_http(home, monkeypatch):
    async def go():
        icu = FakeIcu()
        fake = TestClient(TestServer(icu.app))
        await fake.start_server()
        monkeypatch.setattr(up, "INTERVALS_API", str(fake.make_url("")).rstrip("/"))
        app = server.make_app(sim=True)
        c = TestClient(TestServer(app))
        await c.start_server()
        try:
            core = app[server.CORE]
            r = await c.get("/api/workouts/intervals")             # no key yet
            assert r.status == 400 and (await r.json())["code"] == "upload_intervals_key"
            core.settings.intervals_api_key = "wrong"
            assert (await (await c.get("/api/workouts/intervals")).json())["code"] == "upload_intervals_rejected"
            core.settings.intervals_api_key = "icu-key"
            got = (await (await c.get("/api/workouts/intervals")).json())["workouts"]
            assert [(w["id"], w["name"], w["imported"]) for w in got] == [(7, "Sweet spot 2x20", False)]
            q = icu.calls[-1][1]
            assert q["category"] == "WORKOUT" and q["oldest"] < q["newest"]
            a = await (await c.post("/api/workouts/intervals/7")).json()
            assert a["name"] == "Sweet spot 2x20" and a["replaced"] is False
            w = core.workouts.get(a["id"])
            assert w["source"] == "intervals:7" and abs(w["duration_s"] - 3900) < 1
            again = await (await c.post("/api/workouts/intervals/7")).json()     # the coach changed it: replaced
            assert again["id"] == a["id"] and again["replaced"] is True
            assert sum(1 for x in core.workouts.list() if x.get("source") == "intervals:7") == 1
            assert (await (await c.get("/api/workouts/intervals")).json())["workouts"][0]["imported"] is True
            gone = await c.post("/api/workouts/intervals/8")
            assert gone.status == 400 and (await gone.json())["code"] == "intervals_workout_gone"
            assert (await c.post("/api/workouts/intervals/nope")).status == 404
        finally:
            await c.close()
            await fake.close()
    asyncio.run(go())
