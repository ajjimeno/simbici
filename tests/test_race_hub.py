"""The race server: calendar, sign-ups, the scheduler (waiting room, gun, ticks, results),
the live feed and the HTTP / websocket API. The engine and bots are faked (the ENGINE
builder's own tests cover them): FakeEngine follows the engine.RaceEngine contract."""
import asyncio
import functools
import hashlib
import json

import pytest
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from simbici import cli
from simbici.race import hub as hubmod
from simbici.race import protocol as P
from simbici.race.events import Entrant
from simbici.race.hub import RaceError, RaceHub
from simbici.race.profiles import JsonProfileStore, RiderProfile

CRED = "c" * 24                      # a rider credential (sign-ups over HTTP)
NOW = 1_800_000_000.0


def flat_route(rid="abcdef12", km=2.0):
    pts = [[-37.0 + i * 0.00009, 145.0, 100.0, i * 10.0] for i in range(int(km * 100) + 1)]
    return {"id": rid, "name": "Flat road", "distance_m": km * 1000, "ascent_m": 0, "loop": False, "points": pts}


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


class FakeEngine:
    """Bots ride 10 m/s; real riders go where they say; done when nobody is left."""
    made = []

    def __init__(self, event, route, entrants, seed=0):
        self.event, self.route, self.seed = event, route, seed
        self.t, self.phase = 0.0, "racing"
        self.r = {e.id: {"e": e, "state": "waiting", "distance": 0.0, "time": None,
                         "offset": float(event.category(e.category).start_offset_s)} for e in entrants}
        self.updates, self.withdrawn = [], []
        FakeEngine.made.append(self)

    @property
    def done(self):
        return self.phase == "finished"

    def start_offset(self, rid):
        return self.r[rid]["offset"] if rid in self.r else None

    def add_entrant(self, e):
        self.r[e.id] = {"e": e, "state": "waiting", "distance": 0.0, "time": None, "offset": 0.0}
        return 0.0

    def update_real(self, rid, st):
        self.updates.append((rid, st))
        r = self.r.get(rid)
        if r is None or r["e"].is_bot or r["state"] in ("finished", "dnf"):
            return False
        r["state"], r["distance"] = "racing", min(st["distance"], self.event.distance_m)
        if r["distance"] >= self.event.distance_m:
            r["state"], r["time"] = "finished", self.t
        return True

    def withdraw(self, rid):
        self.withdrawn.append(rid)
        if rid in self.r:
            self.r[rid]["state"] = "dnf"

    def tick(self, dt):
        self.t += dt
        for r in self.r.values():
            if r["e"].is_bot and r["state"] in ("waiting", "racing"):
                r["state"] = "racing"
                r["distance"] = min(self.event.distance_m, r["distance"] + 10 * dt)
                if r["distance"] >= self.event.distance_m:
                    r["state"], r["time"] = "finished", self.t
        if all(r["state"] in ("finished", "dnf", "dns") for r in self.r.values()):
            self.phase = "finished"

    def field(self):
        return [{"id": i, "name": r["e"].name, "category": r["e"].category, "is_bot": r["e"].is_bot,
                 "country": None, "kit": None, "wkg": round(r["e"].wkg, 1), "start_offset_s": r["offset"]}
                for i, r in self.r.items()]

    def rows(self):
        order = sorted(self.r.items(), key=lambda kv: -kv[1]["distance"])
        return [{"id": i, "state": r["state"], "distance": r["distance"], "speed_kmh": 36.0, "power": 200,
                 "wkg": 3.0, "lap": 1, "pos": n + 1, "cat_pos": n + 1, "time_s": r["time"], "gap_s": None,
                 "points": 0, "kom": 0, "draft": 0} for n, (i, r) in enumerate(order)]

    def leaderboard(self, category=None):
        return self.rows()

    def draft_for(self, rid):
        return 0.0

    def results(self):
        return {"event_id": self.event.id, "name": self.event.name, "format": self.event.format,
                "finished_at": None, "provisional": True,
                "overall": [{"id": row["id"], "pos": row["pos"], "state": row["state"]} for row in self.rows()]}


def fake_field(event, roster, seed):
    out = [Entrant.from_profile(p, p.category or "A", 0.0) for p in roster[:1]]
    for c in event.categories:
        out += [Entrant(id=f"bot-{c.id.lower()}-{i}", name=f"Bot {c.id}{i}", category=c.id, weight_kg=70,
                        ftp_w=250, is_bot=True) for i in range(min(c.bots, 1))]
    return out


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(RaceHub, "engine_factory", staticmethod(FakeEngine))
    monkeypatch.setattr(RaceHub, "field_factory", staticmethod(fake_field))
    FakeEngine.made = []
    clock = Clock()
    h = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "profiles.json"), clock=clock)
    h.routes.save(flat_route())
    # these tests create events as the server's own simbici (the access rules have their
    # own tests in test_race_access.py)
    h.create_event = functools.partial(h.create_event, trusted=True)
    return h


def body(**kw):
    return {"name": "Club race", "route_id": "abcdef12", "start_at": NOW + 3600, "bots_per_category": 1, **kw}


def prof(pid="u-1", ftp=250, weight=70.0, **kw):
    return {"id": pid, "name": pid.upper(), "weight_kg": weight, "ftp_w": ftp, **kw}


def collect():
    got = []
    return got, got.append


def run(hub, coro_fn):
    return asyncio.run(coro_fn())


# ------------------------------------------------------------------ calendar --
def test_create_list_update_cancel(hub, tmp_path):
    out = hub.create_event(body())
    ev, token = out["event"], out["admin_token"]
    assert ev["status"] == "upcoming" and ev["route_distance_m"] == 2000.0 and ev["route_name"] == "Flat road"
    assert hub.get_event(ev["id"])["phase"] is None
    assert [e["id"] for e in hub.list_events("upcoming")["events"]] == [ev["id"]]
    assert "entrants" not in hub.list_events()["events"][0] and hub.list_events("live")["events"] == []
    assert hub.info()["events"] == {"upcoming": 1, "live": 0, "finished": 0}
    with pytest.raises(RaceError) as e:
        hub.list_events("soon")
    assert e.value.status == 400
    with pytest.raises(RaceError) as e:
        hub.update_event(ev["id"], {"name": "x"}, "wrong-token-123")
    assert e.value.status == 403
    assert hub.update_event(ev["id"], {"name": "Renamed"}, token)["event"]["name"] == "Renamed"
    assert hub.store.get(ev["id"]).name == "Renamed"                       # persisted
    hub.cancel_event(ev["id"], token)
    assert hub.get_event(ev["id"])["event"]["status"] == "cancelled"
    hub.cancel_event(ev["id"], token)                                     # second time: deleted
    with pytest.raises(RaceError) as e:
        hub.get_event(ev["id"])
    assert e.value.status == 404


@pytest.mark.parametrize("bad,status", [
    ({"route_id": "fedcba98"}, 400),            # unknown route, none sent
    ({"name": ""}, 400), ({"start_at": NOW - 7200}, 400), ({"route_id": "../x"}, 400),
])
def test_create_rejects(hub, bad, status):
    with pytest.raises(RaceError) as e:
        hub.create_event(body(**bad))
    assert e.value.status == status


def test_create_stores_a_sent_route_and_needs_the_key(hub, tmp_path):
    r = flat_route("0123abcd", km=3)
    with pytest.raises(RaceError):
        hub.create_event(body(route_id="0123abcd"), {**r, "points": [[999, 0, 0, 0]] * 3})   # not valid
    with pytest.raises(RaceError):
        hub.create_event(body(route_id="0123abcd"), flat_route("99999999"))                 # another id
    ev = hub.create_event(body(route_id="0123abcd"), r)["event"]
    assert ev["route_distance_m"] == 3000.0 and hub.get_route("0123abcd")["id"] == "0123abcd"
    with pytest.raises(RaceError) as e:
        hub.get_route("ffffffff")
    assert e.value.status == 404
    keyed = RaceHub(tmp_path / "k", JsonProfileStore(tmp_path / "p.json"), clock=Clock(), create_key="s3cret")
    keyed.routes.save(flat_route())
    with pytest.raises(RaceError) as e:
        keyed.create_event(body(), key="nope")
    assert e.value.status == 403
    assert keyed.create_event(body(), key="s3cret")["admin_token"]


def test_too_many_upcoming(hub, monkeypatch):
    monkeypatch.setattr(RaceHub, "MAX_UPCOMING", 2)
    hub.create_event(body())
    hub.create_event(body())
    with pytest.raises(RaceError) as e:
        hub.create_event(body())
    assert e.value.status == 409


# ------------------------------------------------------------------- sign-up --
def test_signup_store_wins_and_withdraw(hub, tmp_path):
    hub.profiles.save(RiderProfile.from_dict(prof("u-1", ftp=320, weight=64, name="Stored Ann")))
    hub.profiles.save(RiderProfile.from_dict(prof("botty", is_bot=True)))
    eid = hub.create_event(body())["event"]["id"]
    s = hub.signup(eid, prof("u-1", ftp=150, name="Claimed"), trusted=True)           # the database is authoritative
    assert s["entry"]["name"] == "Stored Ann" and s["entry"]["category"] == "A" and s["start_offset_s"] is None
    assert s["allowed_categories"] == ["A"] and len(s["entry_token"]) >= 16
    assert "ftp_w" not in s["entry"]
    for bad, status in [({"id": "x"}, 400), (prof("bot-a-1"), 400), (prof("botty"), 400), (prof("u-1"), 409),
                        (prof("u-3", ftp=320, weight=64), 400)]:
        with pytest.raises(RaceError) as e:
            hub.signup(eid, bad, "D" if bad.get("id") == "u-3" else None, trusted=True)    # 5 W/kg can't ride D
        assert e.value.status == status, bad
    s2 = hub.signup(eid, prof("u-2", ftp=150, is_bot=True), None, trusted=True)
    assert s2["entry"]["category"] == "D" and s2["entry"]["is_bot"] is False   # riders are never bots
    with pytest.raises(RaceError) as e:
        hub.withdraw(eid, "u-1", s2["entry_token"])
    assert e.value.status == 403
    with pytest.raises(RaceError) as e:
        hub.withdraw(eid, "u-9", s2["entry_token"])
    assert e.value.status == 404
    hub.withdraw(eid, "u-1", s["entry_token"])
    assert [e["id"] for e in hub.get_event(eid)["event"]["entrants"]] == ["u-2"]
    assert [e.id for e in hub.store.get(eid).entrants] == ["u-2"]


# ----------------------------------------------------------------- scheduler --
def test_race_lifecycle(hub):
    async def go():
        clock = hub.clock
        hub.profiles.save(RiderProfile.from_dict(prof("roster-1", name="Club Bot", is_bot=True, category="B")))
        eid = hub.create_event(body(start_at=NOW + 900))["event"]["id"]
        s = hub.signup(eid, prof("u-1"), trusted=True)
        got, send = collect()
        spect, ssend = collect()
        with pytest.raises(RaceError) as e:
            hub.subscribe(eid, send, "u-1", "wrong-token-xyz")
        assert e.value.status == 403
        unsub = hub.subscribe(eid, send, "u-1", s["entry_token"])
        hub.subscribe(eid, ssend)
        assert [m["type"] for m in got] == ["welcome"] and got[0]["phase"] is None
        assert got[0]["role"] == "rider" and spect[0]["role"] == "spectator"

        await hub.run_once()                                     # 15 min out: nothing yet
        assert hub.live(eid)["phase"] is None and len(got) == 1
        assert [f["id"] for f in hub.live(eid)["field"]] == ["u-1"]

        clock.t = NOW + 600                                      # waiting room opens
        await hub.run_once()
        assert [m["type"] for m in got[1:]] == ["field", "tick"]
        ids = [f["id"] for f in got[1]["riders"]]
        assert "u-1" in ids and "roster-1" in ids and "bot-a-0" in ids          # roster bots, then generated
        assert got[2]["phase"] == "waiting" and got[2]["t"] == -300.0
        assert hub.get_event(eid)["phase"] == "waiting"
        late = hub.signup(eid, prof("u-2", ftp=180), trusted=True)             # field rebuilt and re-sent
        assert got[-1]["type"] == "field" and "u-2" in [f["id"] for f in got[-1]["riders"]]
        clock.t += 0.25
        await hub.run_once()                                     # within BROADCAST_S: no tick
        clock.t += 0.3
        await hub.run_once()
        assert got[-1]["type"] == "tick"
        # a late joiner gets the whole picture at once
        g2, s2 = collect()
        hub.subscribe(eid, s2, "u-2", late["entry_token"])
        assert [m["type"] for m in g2] == ["welcome", "field", "tick"] and g2[0]["start_offset_s"] == 0.0

        clock.t = NOW + 900.2                                    # the gun
        n = len(got)
        await hub.run_once()
        eng = FakeEngine.made[-1]
        assert eng.seed == int(eid, 16) and abs(eng.t - 0.2) < 1e-6
        assert hub.store.get(eid).started_at == NOW + 900.2
        assert [m["type"] for m in got[n:]] == ["field", "tick"] and got[-1]["phase"] == "racing"
        hub.rider_state(eid, "u-1", {"state": "riding", "distance": 5, "speed_kmh": 999})
        assert eng.updates[-1][1]["speed_kmh"] == P.MAX_SPEED_KMH            # cleaned
        hub.rider_state(eid, "u-1", "garbage")
        assert len(eng.updates) == 1
        hub.withdraw(eid, "u-2", late["entry_token"])            # during the race: DNF, entry kept
        assert eng.withdrawn == ["u-2"] and hub.store.get(eid).entrant("u-2")

        clock.t += 3.0                                           # several ticks of <= 1 s
        await hub.run_once()
        assert abs(eng.t - 3.2) < 1e-6
        with pytest.raises(RaceError):
            hub.results(eid)
        live = hub.live(eid)
        assert live["phase"] == "racing" and live["riders"][0]["distance"] > 0
        hub.rider_state(eid, "u-1", {"state": "riding", "distance": 2000})
        unsub()
        clock.t += 300                                           # bots home: done
        await hub.run_once()
        assert eng.done and hub.get_event(eid)["phase"] == "finished"
        assert spect[-1]["type"] == "results" and spect[-1]["results"]["provisional"] is False
        assert got[-1]["type"] != "results"                      # unsubscribed
        res = hub.results(eid)
        assert res["finished_at"] == clock.t and hub.store.get(eid).finished_at == clock.t
        assert hub.get_event(eid)["event"]["status"] == "finished"
        g3, s3 = collect()
        hub.subscribe(eid, s3)
        assert g3[0]["phase"] == "finished" and g3[-1]["type"] == "results"
        clock.t += hubmod.KEEP_FINISHED_S + 1                    # the engine goes later
        await hub.run_once()
        assert eid not in hub._live and hub.results(eid)["event_id"] == eid
    asyncio.run(go())


def test_missed_and_interrupted_events_are_cancelled(hub, tmp_path):
    async def go():
        a = hub.create_event(body(start_at=NOW + 60))["event"]["id"]
        b = hub.create_event(body(start_at=NOW + 120))["event"]["id"]
        hub.signup(a, prof("u-1"), trusted=True)                               # silent: the fake race goes on
        hub.clock.t = NOW + 70
        await hub.run_once()                                     # a starts
        assert hub.get_event(a)["phase"] == "racing"
        hub.clock.t = NOW + 120 + P.LATE_START_S + 1             # the hub slept through b's start
        got, send = collect()
        hub.subscribe(b, send)
        await hub.run_once()
        ev = hub.get_event(b)["event"]
        assert ev["status"] == "cancelled" and ev["cancel_reason"] == "missed"
        assert got[-1] == {"type": "cancelled", "reason": "missed"}
        await hub.close()
        again = RaceHub(hub.dir, hub.profiles, clock=hub.clock)    # a restart can't resume a race
        assert again.get_event(a)["event"]["cancel_reason"] == "interrupted"
    asyncio.run(go())


def test_cancel_live_race(hub):
    async def go():
        out = hub.create_event(body(start_at=NOW + 10))
        eid = out["event"]["id"]
        hub.clock.t = NOW + 11
        await hub.run_once()
        got, send = collect()
        hub.subscribe(eid, send)
        with pytest.raises(RaceError):
            hub.update_event(eid, {"name": "late"}, out["admin_token"])          # 409 after the start
        hub.cancel_event(eid, out["admin_token"])
        assert got[-1]["type"] == "cancelled" and eid not in hub._live
        hub.clock.t += 5000
        await hub.run_once()
        with pytest.raises(RaceError) as e:
            hub.results(eid)
        assert e.value.status == 404
    asyncio.run(go())


def test_async_and_failing_subscribers(hub):
    async def go():
        eid = hub.create_event(body(start_at=NOW + 10))["event"]["id"]
        got = []

        async def asend(m):
            got.append(m["type"])

        def bad(m):
            raise RuntimeError("gone")

        hub.subscribe(eid, asend)
        hub.subscribe(eid, bad)
        await asyncio.sleep(0)
        assert got == ["welcome"] and len(hub._subs[eid]) == 1          # the raising one is dropped
    asyncio.run(go())


# ---------------------------------------------------------------------- HTTP --
async def client_for(hub):
    c = TestClient(TestServer(hub.app()))
    await c.start_server()
    return c


def test_http_api(hub):
    async def go():
        c = await client_for(hub)
        try:
            assert "simbici race server" in await (await c.get("/")).text()
            assert (await (await c.get("/api/race/info")).json())["proto"] == P.PROTO
            r = await c.post("/api/events", json={**body(route_id="0123abcd"), "route": flat_route("0123abcd")})
            assert r.status == 201
            out = await r.json()
            eid, tok = out["event"]["id"], out["admin_token"]
            r = await c.post("/api/events", data="not json")
            assert r.status == 400 and "error" in await r.json()
            assert (await c.post("/api/events", json=body(route_id="eeeeeeee"))).status == 400
            assert (await c.get("/api/events?status=nope")).status == 400
            assert [e["id"] for e in (await (await c.get("/api/events?status=upcoming")).json())["events"]] == [eid]
            assert (await c.get(f"/api/events/{eid}")).status == 200
            assert (await c.get("/api/events/000000000000")).status == 404
            assert (await c.get("/api/events/nothex")).status == 404
            r = await c.patch(f"/api/events/{eid}", json={"name": "New"})
            assert r.status == 403
            r = await c.patch(f"/api/events/{eid}", json={"name": "New"}, headers={P.ADMIN_HEADER: tok})
            assert (await r.json())["event"]["name"] == "New"
            r = await c.post(f"/api/events/{eid}/entries", json={"profile": prof("u-1"), "category": None})
            assert r.status == 201
            entry = await r.json()          # a new rider: the server's id and key, not the body's id
            rid, key = entry["rider_id"], entry["rider_key"]
            assert rid.startswith("rk-") and entry["entry"]["id"] == rid
            auth = {"Authorization": f"Bearer {key}"}
            assert (await c.post(f"/api/events/{eid}/entries", json={"profile": prof("u-1")}, headers=auth)).status == 409
            assert (await c.post(f"/api/events/{eid}/entries", json={"profile": prof("u-1")},
                                 headers={"Authorization": "Bearer " + "x" * 40})).status == 401
            assert (await (await c.get("/api/race/me", headers=auth)).json())["id"] == rid
            assert (await c.post(f"/api/events/{eid}/entries", json=[1])).status == 400
            assert (await c.get(f"/api/events/{eid}/live")).status == 200
            assert (await c.get(f"/api/events/{eid}/results")).status == 404
            assert (await c.get("/api/routes/0123abcd")).status == 200
            assert (await c.delete(f"/api/events/{eid}/entries/{rid}", headers={P.ENTRY_HEADER: "x" * 20})).status == 403
            r = await c.delete(f"/api/events/{eid}/entries/{rid}", headers={P.ENTRY_HEADER: entry["entry_token"]})
            assert r.status == 204
            assert (await c.delete(f"/api/events/{eid}")).status == 403
            assert (await c.delete(f"/api/events/{eid}", headers={P.ADMIN_HEADER: tok})).status == 204
        finally:
            await c.close()
    asyncio.run(go())


def test_http_create_rate_limit(hub, monkeypatch):
    monkeypatch.setattr(RaceHub, "CREATES_PER_HOUR", 2)

    async def go():
        c = await client_for(hub)
        try:
            codes = [(await c.post("/api/events", json=body())).status for _ in range(3)]
            assert codes == [201, 201, 429]
        finally:
            await c.close()
    asyncio.run(go())


def test_websocket(hub):
    async def go():
        eid = hub.create_event(body(start_at=NOW + 5))["event"]["id"]
        s = hub.signup(eid, prof("u-1"), trusted=True)
        c = await client_for(hub)
        try:
            async def closed_with(hello):
                ws = await c.ws_connect("/api/race/ws")
                await ws.send_str(json.dumps(hello))
                msgs = [m async for m in ws]
                return ws.close_code, [json.loads(m.data)["type"] for m in msgs if m.type == WSMsgType.TEXT]

            assert await closed_with({"type": "hullo"}) == (P.WS_BAD_HELLO, ["error"])
            other = "0" * 12
            assert (await closed_with({"type": "hello", "event_id": other, "role": "spectator"}))[0] == P.WS_NO_EVENT
            bad = {"type": "hello", "event_id": eid, "role": "rider", "rider_id": "u-1", "token": "x" * 20}
            assert (await closed_with(bad))[0] == P.WS_BAD_TOKEN
            assert (await closed_with({**bad, "rider_id": "u-9"}))[0] == P.WS_BAD_TOKEN

            ws = await c.ws_connect("/api/race/ws")
            await ws.send_json({"type": "hello", "event_id": eid, "role": "rider", "rider_id": "u-1",
                                "token": s["entry_token"], "proto": P.PROTO})
            welcome = await ws.receive_json(timeout=5)
            assert welcome["type"] == "welcome" and welcome["rider_id"] == "u-1"
            await ws.send_json({"type": "ping", "c": 123.5})
            pong = await ws.receive_json(timeout=5)
            while pong["type"] != "pong":                        # the waiting room is open: field, ticks
                assert pong["type"] in ("field", "tick")
                pong = await ws.receive_json(timeout=5)
            assert pong == {"type": "pong", "c": 123.5, "s": NOW}
            hub.clock.t = NOW + 6                                  # the gun (the app's scheduler runs it)
            types = []
            while "tick" not in types:
                types.append((await ws.receive_json(timeout=5))["type"])
            assert "field" in types
            eng = FakeEngine.made[-1]
            await ws.send_json({"type": "state", "rider": {"state": "riding", "distance": 12.5, "speed_kmh": 30}})
            await ws.send_json({"type": "state", "rider": {"state": "riding", "distance": 13, "speed_kmh": 30}})
            await ws.send_json({"type": "withdraw"})
            for _ in range(100):
                if eng.withdrawn:
                    break
                await asyncio.sleep(0.01)
            assert eng.withdrawn == ["u-1"]
            assert [u[1]["distance"] for u in eng.updates] == [12.5]       # the second came too soon
            await ws.close()

            spec = await c.ws_connect("/api/race/ws")
            await spec.send_json({"type": "hello", "event_id": eid, "role": "spectator"})
            assert (await spec.receive_json(timeout=5))["role"] == "spectator"
            await spec.send_json({"type": "state", "rider": {"distance": 99}})        # ignored
            await spec.close()
            assert all(u[0] == "u-1" for u in eng.updates) and len(eng.updates) == 1
        finally:
            await c.close()
    asyncio.run(go())


def test_websocket_hello_timeout(hub, monkeypatch):
    monkeypatch.setattr(hubmod, "HELLO_TIMEOUT_S", 0.1)

    async def go():
        c = await client_for(hub)
        try:
            ws = await c.ws_connect("/api/race/ws")
            msgs = [m async for m in ws]
            assert ws.close_code == P.WS_BAD_HELLO and json.loads(msgs[0].data)["type"] == "error"
        finally:
            await c.close()
    asyncio.run(go())


# ----------------------------------------------------------------------- CLI --
def test_cli_race_server(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(hubmod, "run_race_server", lambda *a, **k: seen.setdefault("args", (a, k)))
    monkeypatch.setenv("SIMBICI_RACE_CREATE_KEY", "envkey")
    monkeypatch.setenv("SIMBICI_ACCOUNTS_INTROSPECT_KEY", "ik")
    monkeypatch.setenv("SIMBICI_RACE_ADMIN_KEY", "")
    monkeypatch.setenv("SIMBICI_RACE_PUBLIC_URL", "")
    cli.main(["race-server", "--port", "9000", "--data", str(tmp_path), "--behind-proxy", "--auth", "accounts",
              "--accounts-url", "https://acc.example", "--organiser", "acct-1", "--organiser", "acct-2",
              "--admin", "acct-1", "--public-url", "https://race.example"])
    a, k = seen["args"]
    assert a == ("0.0.0.0", 9000, tmp_path, "json", "envkey", True)
    assert k == {"auth": "accounts", "accounts_url": "https://acc.example", "introspect_key": "ik",
                 "config_path": None, "organisers": ["acct-1", "acct-2"], "admin_key": "", "admins": ["acct-1"],
                 "public_url": "https://race.example", "require_route_hash": False}
    seen.clear()
    cli.main(["race-server", "--data", str(tmp_path), "--require-route-hash"])
    assert seen["args"][1]["require_route_hash"] is True


# -------------------------------------------------------------- review fixes --
def test_signup_identity(hub):
    """Over the network the rider id never comes from the body: a new rider gets a
    server-made id and key; a stored (database) profile needs the store's verify hook; ids
    bound to a credential by older servers keep working with it."""
    hub.profiles.save(RiderProfile.from_dict(prof("db-7", ftp=320, weight=64, name="Stored Ann")))
    a = hub.create_event(body())["event"]["id"]
    b = hub.create_event(body())["event"]["id"]
    with pytest.raises(RaceError) as e:                    # impersonating a stored rider
        hub.signup(a, prof("db-7", name="x"), credential=CRED)
    assert e.value.status == 403 and not hub.get_event(a)["event"]["entrants"]
    hub.profiles.verify = lambda pid, cred: pid == "db-7" and cred == "ann-secret-from-the-db"
    with pytest.raises(RaceError):
        hub.signup(a, prof("db-7"), credential=CRED)
    assert hub.signup(a, prof("db-7"), credential="ann-secret-from-the-db")["entry"]["name"] == "Stored Ann"
    new = hub.signup(a, prof("local-1"))                  # no credential: a new rider, the server's id
    rid, key = new["rider_id"], new["rider_key"]
    assert rid != "local-1" and new["entry"]["id"] == rid and hub.get_event(a)["event"]["entrants"][-1]["id"] == rid
    ident = asyncio.run(hub.identify({"auth": key}))
    assert ident.id == rid
    assert hub.signup(b, prof("whatever"), identity=ident)["entry"]["id"] == rid
    with pytest.raises(RaceError) as e:                     # a made-up key
        asyncio.run(hub.identify({"auth": "rk_" + "x" * 40}))
    assert e.value.status == 401
    assert json.loads((hub.dir / "rider_keys.json").read_text(encoding="utf-8")) and key not in (hub.dir / "rider_keys.json").read_text(encoding="utf-8")
    # an id an older server bound to a credential
    (hub.dir / "rider_claims.json").write_text(json.dumps({"old-1": hashlib.sha256(CRED.encode()).hexdigest()}), encoding="utf-8")
    again = RaceHub(hub.dir, hub.profiles, clock=hub.clock)
    assert again.signup(b, prof("old-1"), credential=CRED)["entry"]["id"] == "old-1"
    assert again.signup(a, prof("old-1"), credential="d" * 24)["entry"]["id"] != "old-1"


def test_http_signups_and_creates_are_rate_limited(hub, monkeypatch):
    monkeypatch.setattr(RaceHub, "SIGNUPS_PER_EVENT", 3)
    monkeypatch.setattr(RaceHub, "CREATES_PER_HOUR", 2)

    async def go():
        c = await client_for(hub)
        try:
            eid = hub.create_event(body(max_riders=50))["event"]["id"]
            codes = [(await c.post(f"/api/events/{eid}/entries",
                                   json={"profile": prof(f"r{i}"), "credential": CRED + str(i)})).status
                     for i in range(5)]
            assert codes == [201, 201, 201, 429, 429]
            # failed creates that upload a route count, and store nothing
            junk = {**body(route_id="0badc0de"), "name": "", "route": flat_route("0badc0de")}
            codes = [(await c.post("/api/events", json=junk)).status for _ in range(3)]
            assert codes == [400, 400, 429]
            with pytest.raises(RaceError):
                hub.get_route("0badc0de")
        finally:
            await c.close()
    asyncio.run(go())


def test_failed_create_does_not_store_the_route(hub):
    with pytest.raises(RaceError):
        hub.create_event(body(route_id="0123abcd", name=""), flat_route("0123abcd"))
    with pytest.raises(RaceError) as e:
        hub.get_route("0123abcd")
    assert e.value.status == 404


def test_rate_books_forget_old_addresses(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(hubmod.time, "monotonic", lambda: t[0])
    book = {}
    assert RaceHub._allow(book, "1.2.3.4", 2) and RaceHub._allow(book, "1.2.3.4", 2)
    assert not RaceHub._allow(book, "1.2.3.4", 2)
    assert RaceHub._allow(book, "5.6.7.8", 2, record=False) and "5.6.7.8" not in book
    t[0] += 3601
    assert RaceHub._allow(book, "1.2.3.4", 2, record=False) and book == {}
    monkeypatch.setattr(hubmod, "RATE_BOOK_MAX", 10)
    for i in range(50):
        RaceHub._allow(book, f"10.0.0.{i}", 2)
    assert len(book) <= 10


def test_one_connection_per_rider_and_states_limited_per_rider(hub):
    async def go():
        eid = hub.create_event(body(start_at=NOW + 5))["event"]["id"]
        s = hub.signup(eid, prof("u-1"), trusted=True)
        c = await client_for(hub)
        try:
            hello = {"type": "hello", "event_id": eid, "role": "rider", "rider_id": "u-1",
                     "token": s["entry_token"], "proto": P.PROTO}
            first = await c.ws_connect("/api/race/ws")
            await first.send_json(hello)
            assert (await first.receive_json(timeout=5))["type"] == "welcome"
            second = await c.ws_connect("/api/race/ws")
            await second.send_json(hello)
            assert (await second.receive_json(timeout=5))["type"] == "welcome"
            async for _ in first:
                pass
            assert first.close_code == P.WS_REPLACED
            assert sum(1 for x in hub._subs[eid] if x.rider_id == "u-1") == 1
            hub.clock.t = NOW + 6
            await hub.run_once()
            eng = FakeEngine.made[-1]
            hub.rider_state(eid, "u-1", {"state": "riding", "distance": 10})
            hub.rider_state(eid, "u-1", {"state": "riding", "distance": 20})     # same instant: dropped
            assert [u[1]["distance"] for u in eng.updates] == [10]
            hub.clock.t += 0.5
            hub.rider_state(eid, "u-1", {"state": "riding", "distance": 20})
            assert [u[1]["distance"] for u in eng.updates] == [10, 20]
            await second.close()
        finally:
            await c.close()
    asyncio.run(go())


@pytest.mark.parametrize("later", [False, True])
def test_a_failing_close_callback_is_logged_and_stops_nobody(hub, caplog, later):
    def broken():
        raise RuntimeError("socket gone")

    async def broken_later():
        broken()

    async def go():
        eid = hub.create_event(body())["event"]["id"]
        closed = []
        first = (lambda: asyncio.ensure_future(broken_later())) if later else broken     # the websocket's is a task
        for i, hook in enumerate((first, lambda: closed.append("u-2")), 1):
            s = hub.signup(eid, prof(f"u-{i}"), trusted=True)
            hub.subscribe(eid, lambda m: None, f"u-{i}", s["entry_token"], hook)
        for i in (1, 2):
            hub.kick(f"u-{i}", "bye")
        assert closed == ["u-2"]
        await asyncio.sleep(0.01)
    asyncio.run(go())
    rec = [r for r in caplog.records if "on_replaced failed for rider u-1" in r.getMessage()]
    assert len(rec) == 1 and "socket gone" in str(rec[0].exc_info[1])
