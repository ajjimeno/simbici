"""simbici talking to a race server (docs/racing.md, "Client"): the in-process and remote
clients, the controller (tokens, joining, the RaceView, drafting, results), the local
server's /api/race/* endpoints and a race ride.

The race server here is FakeHub: the RaceHub method surface from the contract over
events.Event / EventStore-like state, with a tiny aiohttp app for the remote tests. Its
"race" is driven by the test (broadcast field / tick / results by hand)."""
from __future__ import annotations

import asyncio
import json
import math
import sys
import time

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from simbici import names
import simbici.server as server
from simbici.race import client as rc
from simbici.race.client import (LocalRaceClient, RaceController, RaceError, RemoteRaceClient, clean_event,
                                  make_client, race_url)
from simbici.race.events import Event, EventError, check_token
from simbici.race.profiles import RiderProfile, clean_profile
from simbici.race.protocol import (ADMIN_HEADER, CREATE_HEADER, ENTRY_HEADER, PROTO, WS_BAD_TOKEN, clean_hello,
                                    clean_rider_state)
from simbici.session import RideSession, update_race_summary


def run(coro):
    return asyncio.run(coro)


def make_route(rid="abcdef1234", n=401, step=10.0, loop=False, climb=0.0):
    """A straight road north (n points, step m apart), climbing ``climb`` m per point."""
    pts = [[-37.0 + i * step / 111_320, 146.0, 500.0 + i * climb, i * step] for i in range(n)]
    if loop:
        pts[-1][:2] = pts[0][:2]
    return {"id": rid, "name": "Test road", "distance_m": pts[-1][3], "ascent_m": climb * n, "loop": loop,
            "has_gpx_elevation": True, "points": pts}


class FakeHub:
    """The RaceHub contract, faked: real Event validation, a race driven by the test."""

    def __init__(self, data_dir=None, profiles=None, *, clock=time.time, create_key="", trust_proxy=False, name="fake"):
        self.clock, self.create_key, self.profiles = clock, create_key, profiles
        self.events: dict = {}
        self.routes: dict = {}
        self.phase: dict = {}
        self.res: dict = {}
        self.subs: dict = {}
        self.states: list = []
        self.withdrawn: list = []
        self.started = self.closed = False

    async def start(self):
        self.started = True

    async def close(self):
        self.closed = True

    def _ev(self, eid) -> Event:
        if eid not in self.events:
            raise RaceError(404, "no such event")
        return self.events[eid]

    def _call(self, fn, *a):
        try:
            return fn(*a)
        except EventError as e:
            raise RaceError(e.status, str(e))

    def info(self):
        return {"name": "fake", "proto": PROTO, "server_now": self.clock(), "events": {"upcoming": len(self.events), "live": 0, "finished": 0}}

    def list_events(self, status=None, limit=200):
        now = self.clock()
        return {"events": [{**e.to_dict(now, entrants=False), "phase": self.phase.get(e.id)} for e in self.events.values()
                           if status in (None, e.status(now))], "server_now": now}

    def get_event(self, eid):
        return {"event": self._ev(eid).to_dict(self.clock()), "phase": self.phase.get(eid), "server_now": self.clock()}

    def create_event(self, body, route=None, key="", trusted=False, **_):
        if self.create_key and key != self.create_key:
            raise RaceError(403, "this server needs its create key")
        if route:
            self.routes[route["id"]] = route
        if not isinstance(body, dict) or body.get("route_id") not in self.routes:
            raise RaceError(400, "unknown route")
        ev, tok = self._call(Event.create, body, self.clock(), self.routes[body["route_id"]])
        self.events[ev.id] = ev
        return {"event": ev.to_dict(self.clock()), "admin_token": tok}

    def update_event(self, eid, body, admin_token, trusted=False, route=None):
        ev = self._ev(eid)
        if not ev.check_admin(admin_token):
            raise RaceError(403, "not your event")
        self._call(ev.update, body, self.clock())
        return {"event": ev.to_dict(self.clock())}

    def cancel_event(self, eid, admin_token):
        ev = self._ev(eid)
        if not ev.check_admin(admin_token):
            raise RaceError(403, "not your event")
        ev.cancelled = True
        self.send(eid, {"type": "cancelled", "reason": "by its creator"})

    def signup(self, eid, profile, category=None, credential=None, trusted=False):
        ev, p = self._ev(eid), clean_profile(profile)
        if p is None:
            raise RaceError(400, "bad profile")
        e, tok = self._call(ev.add_entrant, p, category, self.clock())
        return {"entry": e.to_dict(), "entry_token": tok, "allowed_categories": ev.allowed_categories(p),
                "start_offset_s": None}

    def withdraw(self, eid, rider_id, entry_token):
        e = self._ev(eid).entrant(rider_id)
        if e is None:
            raise RaceError(404, "not entered")
        if not check_token(entry_token, e.token_hash):
            raise RaceError(403, "bad entry token")
        self.withdrawn.append(rider_id)
        if self.phase.get(eid) != "racing":
            self._ev(eid).remove_entrant(rider_id)

    def live(self, eid):
        self._ev(eid)
        return {"phase": self.phase.get(eid), "t": 0.0, "server_now": self.clock(), "field": [], "riders": []}

    def results(self, eid):
        self._ev(eid)
        if eid not in self.res:
            raise RaceError(404, "no results yet")
        return self.res[eid]

    def get_route(self, rid, route_hash=None):
        if rid not in self.routes:
            raise RaceError(404, "no such route")
        return self.routes[rid]

    def subscribe(self, eid, send, rider_id=None, token=None, on_replaced=None, *, route_hash=None,
                  on_route_changed=None):
        ev = self._ev(eid)
        if rider_id is not None:
            e = ev.entrant(rider_id)
            if e is None or not check_token(token, e.token_hash):
                raise RaceError(403, "bad entry token")
        self.subs.setdefault(eid, []).append(send)
        self._deliver(send, {"type": "welcome", "proto": PROTO, "event": {**ev.to_dict(self.clock(), entrants=False), "phase": None},
              "phase": self.phase.get(eid), "server_now": self.clock(), "role": "rider" if rider_id else "spectator",
              "rider_id": rider_id, "start_offset_s": None})
        return lambda: self.subs[eid].remove(send) if send in self.subs.get(eid, []) else None

    def rider_state(self, eid, rider_id, state):
        self.states.append((eid, rider_id, clean_rider_state(state)))

    def send(self, eid, msg):
        for s in list(self.subs.get(eid, [])):
            self._deliver(s, msg)

    @staticmethod
    def _deliver(send, msg):
        r = send(msg)        # a websocket's send_json is a coroutine
        if asyncio.iscoroutine(r):
            asyncio.get_running_loop().create_task(r)

    # the race server's HTTP API and websocket, as far as the tests need
    def app(self):
        def wrap(fn):
            async def h(request):
                try:
                    return await fn(request)
                except RaceError as e:
                    return web.json_response({"error": e.message}, status=e.status)
            return h

        async def events(request):
            return web.json_response(self.list_events(request.query.get("status")))

        async def create(request):
            body = await request.json()
            route = body.pop("route", None)
            return web.json_response(self.create_event(body, route, names.first(request.headers, CREATE_HEADER, "")), status=201)

        async def get(request):
            return web.json_response(self.get_event(request.match_info["id"]))

        async def patch(request):
            return web.json_response(self.update_event(request.match_info["id"], await request.json(),
                                                       names.first(request.headers, ADMIN_HEADER, "")))

        async def delete(request):
            self.cancel_event(request.match_info["id"], names.first(request.headers, ADMIN_HEADER, ""))
            return web.Response(status=204)

        async def entries(request):
            body = await request.json()
            return web.json_response(self.signup(request.match_info["id"], body.get("profile"), body.get("category")), status=201)

        async def unenter(request):
            self.withdraw(request.match_info["id"], request.match_info["rid"], names.first(request.headers, ENTRY_HEADER, ""))
            return web.Response(status=204)

        async def info(request):
            return web.json_response(self.info())

        async def results(request):
            return web.json_response(self.results(request.match_info["id"]))

        async def route(request):
            return web.json_response(self.get_route(request.match_info["rid"]))

        async def ws(request):
            sock = web.WebSocketResponse()
            await sock.prepare(request)
            hello = clean_hello(json.loads((await sock.receive(timeout=10)).data))
            try:
                unsub = self.subscribe(hello["event_id"], sock.send_json, hello["rider_id"], hello["token"])
            except RaceError:
                await sock.close(code=WS_BAD_TOKEN)
                return sock
            async for msg in sock:
                if msg.type != WSMsgType.TEXT:
                    continue
                d = json.loads(msg.data)
                if d.get("type") == "ping":
                    await sock.send_json({"type": "pong", "c": d["c"], "s": time.time() + 100.0})  # server 100 s ahead
                elif d.get("type") == "state" and hello["rider_id"]:
                    self.rider_state(hello["event_id"], hello["rider_id"], d.get("rider"))
            unsub()
            return sock

        app = web.Application()
        r = app.router
        r.add_get("/api/race/info", wrap(info))
        r.add_get("/api/events", wrap(events))
        r.add_post("/api/events", wrap(create))
        r.add_get("/api/events/{id}", wrap(get))
        r.add_patch("/api/events/{id}", wrap(patch))
        r.add_delete("/api/events/{id}", wrap(delete))
        r.add_post("/api/events/{id}/entries", wrap(entries))
        r.add_delete("/api/events/{id}/entries/{rid}", wrap(unenter))
        r.add_get("/api/events/{id}/results", wrap(results))
        r.add_get("/api/routes/{rid}", wrap(route))
        r.add_get("/api/race/ws", ws)
        return app


ME = RiderProfile(id="local-abc123", name="Ann", weight_kg=70, ftp_w=245)    # 3.5 W/kg: B


def field_row(rid, cat="B", **k):
    return {"id": rid, "name": rid.title(), "category": cat, "is_bot": rid.startswith("bot"), "country": None,
            "kit": None, "wkg": 3.5, "start_offset_s": 0.0, **k}


def tick_row(rid, pos, distance, state="racing", **k):
    return {"id": rid, "state": state, "distance": distance, "speed_kmh": 36.0, "power": 250, "wkg": 3.5, "lap": 1,
            "pos": pos, "cat_pos": pos, "time_s": 100.0, "gap_s": 0.0, "points": 0, "kom": 0, "draft": 0, **k}


# ------------------------------------------------------------------ validation --
def test_clean_event_keeps_known_fields_and_rejects_junk():
    ev, _ = Event.create({"name": "  Tuesday   race ", "route_id": "abcdef1234", "start_in_s": 600, "format": "tt",
                          "timing_points": "auto"}, 1000.0, make_route())
    d = clean_event({**ev.to_dict(1000.0), "evil": "<script>", "status": "hacked",
                     "entrants": [{"id": "bad id!", "category": "A"}, {"id": "u-1", "name": "X" * 99, "category": "B"}]})
    assert "evil" not in d and d["status"] == "upcoming" and d["name"] == "Tuesday race"
    assert d["format"] == "tt" and d["drafting"] is False and len(d["categories"]) == 4
    assert [e["id"] for e in d["entrants"]] == ["u-1"] and len(d["entrants"][0]["name"]) == 24
    assert [t["kind"] for t in d["timing_points"]] == ["split", "split"]
    good = ev.to_dict(1000.0)
    for bad in ({**good, "id": "../etc"}, {**good, "route_id": "x"}, {**good, "start_at": float("nan")},
                {**good, "categories": [{"id": "no spaces"}]}, "event", None):
        assert clean_event(bad) is None
    d = clean_event({**good, "laps": 1e9, "distance_m": -5, "drafting": True,
                     "categories": [{"id": "A", "color": "red", "start_offset_s": 1e9}]})
    assert d["laps"] == 50 and d["distance_m"] == 0 and d["drafting"] is False   # tt: never drafting
    assert d["categories"][0]["color"] == "#888888" and d["categories"][0]["start_offset_s"] == 3600


def test_race_url_defaults_to_the_race_server_port():
    assert race_url("192.168.1.20") == "http://192.168.1.20:8768"
    assert race_url("192.168.1.20:9000") == "http://192.168.1.20:9000"
    assert race_url("race.example.org") == "https://race.example.org"
    assert race_url("http://localhost:1234/") == "http://localhost:1234"


def test_make_client_local_or_remote():
    class S:
        race_server_url, race_create_key = "", ""
    hub = FakeHub()
    c = make_client(S(), lambda: hub)
    assert isinstance(c, LocalRaceClient) and c.hub is hub and c.url == ""
    S.race_server_url, S.race_create_key = "race.example.org", "k"
    c = make_client(S(), lambda: pytest.fail("no hub for a remote server"))
    assert isinstance(c, RemoteRaceClient) and c.url == "https://race.example.org" and c.create_key == "k"


# ------------------------------------------------------------------ controller --
def controller(tmp_path, hub, profile=ME):
    return RaceController(LocalRaceClient(hub), tmp_path / "race_tokens.json", lambda: profile)


def test_local_race_calendar_signup_join_view_and_results(tmp_path):
    async def go():
        hub = FakeHub()
        ctl = controller(tmp_path, hub)
        route = make_route()
        made = await ctl.create_event({"name": "Club race", "route_id": route["id"], "start_in_s": 120,
                                       "bots_per_category": 2}, route)
        eid = made["event"]["id"]
        assert made["admin"] is True and ctl.tokens(eid)["admin"]
        if sys.platform != "win32":  # POSIX file modes: Windows has none
            assert (tmp_path / "race_tokens.json").stat().st_mode & 0o077 == 0     # tokens are private
        lst = await ctl.list_events()
        assert lst["events"][0]["me"] == {"signed_up": False, "category": None, "admin": True}
        d = await ctl.get_event(eid)
        assert d["me"]["allowed_categories"] == ["A", "B"]          # own (B) or harder
        with pytest.raises(RaceError) as e:
            await ctl.join(eid)
        assert e.value.status == 409                                 # sign up first
        with pytest.raises(RaceError) as e:
            await ctl.signup(eid, "D")
        assert e.value.status == 400
        su = await ctl.signup(eid)
        assert su["entry"]["category"] == "B" and ctl.tokens(eid)["entry"]
        assert (await ctl.get_event(eid))["me"]["signed_up"] is True
        upd = await ctl.update_event(eid, {"name": "Club race (B only)"})
        assert upd["event"]["name"] == "Club race (B only)"

        j = await ctl.join(eid)
        start_at = j["event"]["start_at"]
        assert j["route_id"] == route["id"] and ctl.joined == {"event_id": eid, "role": "rider", "category": "B",
                                                     "route_id": route["id"]}
        assert ctl.feed.status == "connected" and abs(ctl.my_start_local() - start_at) < 1e-6
        v = ctl.view(0.0)                     # before the field: the entrants, waiting
        assert [r["id"] for r in v["riders"]] == [ME.id] and v["riders"][0]["state"] == "waiting"
        assert v["me"] == ME.id and v["follow"] == ME.id and 110 < v["countdown_s"] <= 120
        assert v["riders"][0]["color"] == "#2a9d8f" and "entrants" not in v["event"]

        hub.phase[eid] = "racing"
        hub.send(eid, {"type": "field", "riders": [field_row(ME.id), field_row("bot-b-1"), field_row("bot-a-1", "A"),
                                                   {"id": "bad id", "category": "B"}]})
        hub.send(eid, {"type": "tick", "phase": "racing", "t": 50.0, "server_now": time.time(),
                       "riders": [tick_row("bot-a-1", 1, 520.0), tick_row("bot-b-1", 2, 505.0),
                                  tick_row(ME.id, 3, 498.0, speed_kmh=float("nan"))]})
        v = ctl.view(500.0)
        assert [r["id"] for r in v["riders"]] == ["bot-a-1", "bot-b-1", ME.id] and v["phase"] == "racing"
        mine = v["riders"][2]
        assert mine["me"] and mine["distance"] == 500.0 and mine["gap_m"] == 0.0 and mine["speed_kmh"] == 0
        assert v["riders"][0]["color"] == "#e63946" and 19 < v["riders"][0]["gap_m"] < 25
        gaps = ctl.draft_gaps(500.0)
        assert len(gaps) == 1 and 4.5 < gaps[0] < 10           # bot-b-1, not the one 20 m up the road
        ctl.set_follow("bot-a-1")
        v = ctl.view(500.0)
        assert v["follow"] == "bot-a-1" and v["subject_distance"] == v["riders"][0]["distance"]
        assert v["riders"][0]["gap_m"] == 0.0 and v["riders"][2]["gap_m"] < -19
        ctl.set_follow("no such rider")
        assert ctl.follow is None
        ctl.set_follow(None)
        assert ctl.view(500.0)["follow"] == ME.id

        ctl.feed_session({"state": "riding", "distance": 500.0, "speed_kmh": 36.0, "power": 250, "cadence": 90,
                          "hr": 140, "elapsed": 50.0, "lat": 1})
        ctl.feed_session({"state": "riding", "distance": 501.0})     # too soon: latest wins at 2 Hz
        assert len(hub.states) == 1 and hub.states[0][2]["distance"] == 500.0 and "lat" not in hub.states[0][2]
        block = ctl.summary_block()
        assert block["pos"] == 3 and block["of"] == 3 and block["server"] == "local" and block["category"] == "B"

        got = []
        ctl.on_results = lambda e, r: got.append((e, r))
        results = {"event_id": eid, "overall": [{"pos": 2, "cat_pos": 1, "id": ME.id, "category": "B", "time_s": 900.5,
                                                 "points": 25, "kom": 0}, {"pos": 1, "id": "bot-a-1"}]}
        hub.send(eid, {"type": "results", "results": results})
        assert got and got[0][0] == eid and ctl.view(500.0)["phase"] == "finished"
        block = ctl.summary_block()
        assert (block["pos"], block["cat_pos"], block["of"], block["time_s"], block["points"]) == (2, 1, 2, 900.5, 25)

        await ctl.leave()                       # results are in: no withdrawing
        assert hub.withdrawn == [] and ctl.joined is None and ctl.view() is None and hub.subs[eid] == []
    run(go())


def test_leaving_a_live_race_withdraws_and_spectators_follow_the_leader(tmp_path):
    async def go():
        hub = FakeHub()
        ctl = controller(tmp_path, hub)
        route = make_route()
        eid = (await ctl.create_event({"name": "TT", "route_id": route["id"], "start_in_s": 60, "format": "tt"}, route))["event"]["id"]
        await ctl.signup(eid)
        await ctl.join(eid)
        assert ctl.my_start_local() is None          # a time trial start is known at the gun
        hub.phase[eid] = "racing"
        hub.send(eid, {"type": "field", "riders": [field_row(ME.id, start_offset_s=30.0), field_row("bot-b-1")]})
        hub.send(eid, {"type": "tick", "phase": "racing", "t": 1.0, "server_now": time.time(),
                       "riders": [tick_row("bot-b-1", 1, 10.0), tick_row(ME.id, 2, 0.0, state="waiting")]})
        start_at = ctl.event["start_at"]
        assert abs(ctl.my_start_local() - (start_at + 30)) < 1e-6
        assert ctl.draft_gaps(5.0) == []             # no drafting in a time trial
        await ctl.leave()
        assert hub.withdrawn == [ME.id]

        await ctl.spectate(eid)
        assert ctl.view()["follow"] == ME.id         # nothing heard yet: the entrants
        hub.send(eid, {"type": "tick", "phase": "racing", "t": 2.0, "server_now": time.time(),
                       "riders": [tick_row("bot-b-1", 1, 20.0), tick_row(ME.id, 2, 0.0, state="dnf")]})
        v = ctl.view()
        assert v["role"] == "spectator" and v["me"] is None and v["follow"] == "bot-b-1"
        assert not any(r["me"] for r in v["riders"]) and ctl.my_start_local() is None
        ctl.feed_session({"state": "riding", "distance": 1.0})
        assert hub.states == []                      # spectators send nothing
        hub.send(eid, {"type": "cancelled", "reason": "storm"})
        v = ctl.view()
        assert v["status"] == "closed" and "storm" in v["error"]
        await ctl.leave()

        with pytest.raises(RaceError) as e:
            await ctl.cancel_event("0123456789ab")
        assert e.value.status == 403                 # no admin token kept for it
    run(go())


def test_withdraw_before_the_start_removes_the_entry(tmp_path):
    async def go():
        hub = FakeHub()
        ctl = controller(tmp_path, hub)
        route = make_route()
        eid = (await ctl.create_event({"name": "R", "route_id": route["id"], "start_in_s": 60}, route))["event"]["id"]
        await ctl.signup(eid)
        await ctl.join(eid)
        await ctl.withdraw(eid)
        assert hub.withdrawn == [ME.id] and ctl.joined is None and set(ctl.tokens(eid)) == {"admin"}
        assert hub.events[eid].entrants == []
        with pytest.raises(RaceError):
            await ctl.withdraw(eid)
        await ctl.cancel_event(eid)
        assert hub.events[eid].cancelled
    run(go())


# ---------------------------------------------------------------------- remote --
def test_remote_client_over_http_and_websocket(tmp_path):
    async def go():
        hub = FakeHub(create_key="sesame")
        srv = TestServer(hub.app())
        await srv.start_server()
        url = str(srv.make_url("")).rstrip("/")
        cl = RemoteRaceClient(url)
        ctl = RaceController(cl, tmp_path / "race_tokens.json", lambda: ME, routes=None)
        try:
            route = make_route()
            with pytest.raises(RaceError) as e:
                await cl.create_event({"name": "R", "route_id": route["id"], "start_in_s": 60}, route)
            assert e.value.status == 403 and "create key" in e.value.message
            cl.create_key = "sesame"
            made = await ctl.create_event({"name": "R", "route_id": route["id"], "start_in_s": 60}, route)
            eid = made["event"]["id"]
            info = await cl.info()
            assert info["name"] == "fake" and info["events"]["upcoming"] == 1
            assert (await ctl.list_events("upcoming"))["events"][0]["me"]["admin"] is True
            with pytest.raises(RaceError) as e:
                await cl.get_event("0123456789ab")
            assert e.value.status == 404 and e.value.message == "no such event"
            with pytest.raises(RaceError) as e:
                await cl.get_event("../../etc")
            assert e.value.status == 404
            with pytest.raises(RaceError) as e:
                await cl.update_event(eid, {"name": "x"}, "wrong-token")
            assert e.value.status == 403
            assert (await ctl.update_event(eid, {"name": "Renamed"}))["event"]["name"] == "Renamed"
            assert (await cl.fetch_route(route["id"]))["points"][5] == route["points"][5]
            with pytest.raises(RaceError) as e:
                await cl.results(eid)
            assert e.value.status == 404

            await ctl.signup(eid, "A")
            await ctl.join(eid)
            feed = ctl.feed
            for _ in range(300):        # (up to 15 s: a busy Windows runner has taken more than 5)
                if feed.status == "connected" and len(feed._samples) >= 2:
                    break
                await asyncio.sleep(0.05)
            assert feed.status == "connected" and feed.event["name"] == "Renamed"
            assert 99 < feed.offset < 101                    # from the pongs: the server is 100 s ahead
            assert abs(ctl.my_start_local() - (ctl.event["start_at"] - feed.offset)) < 1e-6
            ctl.feed_session({"state": "ready", "distance": 0, "speed_kmh": 0, "power": 120, "cadence": 80, "hr": 0, "elapsed": 0})
            # a hostile server: junk rows and numbers are cleaned, unknown messages ignored
            hub.send(eid, {"type": "field", "riders": [field_row(ME.id, "A"), {"id": "<img>", "category": "A"}, 7]})
            hub.send(eid, {"type": "tick", "phase": "racing", "t": 3, "server_now": 1,
                           "riders": [tick_row(ME.id, 1, 1e12, power=float("inf"))] + ["x"] * 3})
            hub.send(eid, {"type": "tick", "phase": "nonsense", "riders": []})
            hub.send(eid, {"type": "boom"})
            for _ in range(100):
                if feed.tick is not None and hub.states:
                    break
                await asyncio.sleep(0.05)
            assert list(feed.field) == [ME.id]
            assert feed.tick["riders"][0]["distance"] == 1e6 and feed.tick["riders"][0]["power"] == 0
            assert hub.states[0][1] == ME.id and hub.states[0][2]["power"] == 120
            await ctl.leave()
            assert ME.id in hub.withdrawn                    # it was racing: DNF

            bad = await cl.connect(eid, lambda m: None, ME.id, "not-the-token")
            for _ in range(100):
                if bad.status == "closed":
                    break
                await asyncio.sleep(0.05)
            assert bad.status == "closed" and bad.error
            await bad.close()
        finally:
            await ctl.close()
            await srv.close()

        down = RemoteRaceClient("http://127.0.0.1:9")    # nothing listens there
        with pytest.raises(RaceError) as e:
            await down.list_events()
        assert e.value.status == 503
        await down.close()
    run(go())


# ---------------------------------------------------------------------- session --
class SteadyDevices:
    trainer = None

    def readings(self):
        return {"power": 400.0, "cadence": 90.0, "hr": 150.0}


def test_session_finishes_at_the_race_distance_and_rewrites_its_summary(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    from simbici.config import Settings
    from simbici.route import Route
    route = Route(make_route(n=101, loop=True))              # a 1 km loop
    s = RideSession(route, Settings(), SteadyDevices(), tmp_path)
    s.finish_at, s.race_event_id = 2500.0, "0123456789ab"   # 2.5 laps
    s.race = {"event_id": "0123456789ab", "pos": 3}
    s.state = "riding"
    for _ in range(4000):
        s.tick(0.25)
        if s.state == "finished":
            break
    assert s.state == "finished" and s.distance == 2500.0
    aid = s.save()
    assert s.summary()["race"]["pos"] == 3
    assert update_race_summary(tmp_path, aid, {"event_id": "0123456789ab", "pos": 1})
    doc = json.loads((tmp_path / f"{aid}.json").read_text(encoding="utf-8"))
    assert doc["summary"]["race"]["pos"] == 1 and doc["samples"]
    assert not update_race_summary(tmp_path, "20000101-000000", {})
    plain = RideSession(route, Settings(), SteadyDevices(), tmp_path)
    assert "race" not in plain.summary()


# --------------------------------------------------------------- local server --
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "RaceHub", FakeHub)
    return tmp_path


def test_browser_api_and_a_race_ride(env, monkeypatch):
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        from simbici.route import RouteStore
        from simbici import config
        route = make_route()
        RouteStore(config.routes_dir()).save(route)
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            core = c.server.app[server.CORE]
            hub = core.race_hub
            assert isinstance(hub, FakeHub) and hub.started      # in-process, started with the app
            st = await (await c.get("/api/race")).json()
            assert st["local"] is True and st["status"] == "ok" and st["joined"] is None
            assert st["profile"]["id"].startswith("local-") and core.settings.profile_id == st["profile"]["id"]
            pid = st["profile"]["id"]

            r = await c.post("/api/race/events", json={"name": "Lunch race", "route_id": "ffffff0000", "start_in_s": 60})
            assert r.status == 400 and "route" in (await r.json())["error"]
            r = await c.post("/api/race/events", json={"name": "Lunch race", "route_id": route["id"], "start_in_s": 60,
                                                       "route": {"id": "evil"}})
            assert r.status == 201
            ev = (await r.json())["event"]
            eid = ev["id"]
            assert ev["route_name"] == "Test road" and ev["created_by"] == "Rider" and ev["distance_m"] == 4000.0
            r = await c.post("/api/race/events", json={"route_id": route["id"]})
            assert r.status == 400 and "name" in (await r.json())["error"]
            evs = await (await c.get("/api/race/events?status=upcoming")).json()
            assert evs["events"][0]["me"]["admin"] is True
            assert (await c.get("/api/race/events?status=bogus")).status == 400
            assert (await c.get("/api/race/events/0123456789ab")).status == 404
            assert (await c.get("/api/race/events/nope")).status == 404
            assert (await c.patch(f"/api/race/events/{eid}", json={"description": "flat"})).status == 200

            core.settings.race_category = "A"            # preferred, and a 2.7 W/kg rider may enter A
            r = await c.post(f"/api/race/events/{eid}/signup", json={})
            assert r.status == 200 and (await r.json())["entry"]["category"] == "A"
            got = await (await c.get(f"/api/race/events/{eid}")).json()
            assert got["me"]["signed_up"] and got["me"]["category"] == "A"

            ws = await c.ws_connect("/ws")
            r = await c.post(f"/api/race/events/{eid}/join")
            j = await r.json()
            assert r.status == 200 and j["route_id"] == route["id"] and j["start_at_local"] == ev["start_at"]
            s = core.session
            assert s.state == "ready" and s.race_event_id == eid and s.finish_at == 4000.0
            await ws.send_json({"cmd": "resume"})        # too early: a race starts on the gun
            seen = None
            for _ in range(40):
                m = json.loads((await ws.receive(timeout=5)).data)
                if m["type"] == "session":
                    assert m["race"] is True
                if m["type"] == "state" and m.get("race"):
                    seen = m
                    break
            assert core.session.state == "ready" and seen["group"] == []
            assert seen["race"]["role"] == "rider" and seen["race"]["me"] == pid and 50 < seen["race"]["countdown_s"] <= 60

            # the gun: the race server says we start now
            hub.phase[eid] = "racing"
            core.race_ctl.feed.start_offset_s = -60.0
            hub.send(eid, {"type": "tick", "phase": "racing", "t": 1.0, "server_now": time.time(),
                           "riders": [tick_row("bot-a-1", 1, 3.0), tick_row(pid, 2, 0.0)]})
            for _ in range(200):
                if core.session.state == "riding" and hub.states and hub.states[-1][2]["state"] == "riding":
                    break
                await asyncio.sleep(0.02)
            assert core.session.state == "riding" and hub.states[-1][1] == pid
            await ws.send_json({"cmd": "race_follow", "id": "bot-a-1"})
            for _ in range(40):
                m = json.loads((await ws.receive(timeout=5)).data)
                if m["type"] == "state" and m["race"]["follow"] == "bot-a-1":
                    break
            assert m["race"]["follow"] == "bot-a-1" and m["race"]["riders"][0]["id"] == "bot-a-1"
            await asyncio.sleep(1.2)                     # a second of riding: the ride has samples

            await ws.send_json({"cmd": "end"})           # out of a live race: DNF, the ride is saved
            for _ in range(40):
                m = json.loads((await ws.receive(timeout=5)).data)
                if m["type"] == "finished":
                    break
            assert m["type"] == "finished" and m["summary"]["race"]["event_id"] == eid
            assert hub.withdrawn == [pid] and core.session is None and core.race_ctl.joined is None

            # the results arrive later: the saved ride is updated
            core._race_results(eid, {"overall": [{"pos": 7, "cat_pos": 4, "id": pid, "time_s": None, "points": 0, "kom": 0}]})
            doc = await (await c.get(f"/api/activities/{m['activity_id']}")).json()
            assert doc["summary"]["race"]["pos"] == 7 and doc["summary"]["race"]["of"] == 1

            # spectating: race messages without a session
            r = await c.post(f"/api/race/events/{eid}/spectate")
            assert r.status == 200 and core.session is None
            hub.send(eid, {"type": "tick", "phase": "racing", "t": 9.0, "server_now": time.time(),
                           "riders": [tick_row("bot-a-1", 1, 90.0), tick_row(pid, 2, 0.0, state="dnf")]})
            for _ in range(40):
                m = json.loads((await ws.receive(timeout=5)).data)
                if m["type"] == "race":
                    break
            assert m["type"] == "race" and m["role"] == "spectator" and m["follow"] == "bot-a-1"
            assert (await c.post("/api/race/leave")).status == 200 and core.race_ctl.joined is None
            hub.res[eid] = {"event_id": eid, "overall": []}
            assert (await (await c.get(f"/api/race/events/{eid}/results")).json())["event_id"] == eid
            assert (await c.get(f"/api/race/events/{eid}/live")).status == 200
            r = await c.delete(f"/api/race/events/{eid}/signup")
            assert r.status == 200
            assert (await c.delete(f"/api/race/events/{eid}")).status == 200 and hub.events[eid].cancelled
            await ws.close()
        finally:
            await c.close()
        assert hub.closed
    run(go())


def test_remote_server_unreachable_is_503(env):
    async def go():
        from simbici import config
        s = config.Settings.load()
        s.race_server_url = "http://127.0.0.1:9"
        s.save()
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            assert c.server.app[server.CORE].race_hub is None          # remote: no in-process hub
            st = await (await c.get("/api/race")).json()
            assert st["local"] is False and st["status"] == "unreachable" and st["error"]
            r = await c.get("/api/race/events")
            assert r.status == 503 and "reach" in (await r.json())["error"]
        finally:
            await c.close()
    run(go())


def test_a_broken_in_process_hub_does_not_break_simbici(env, monkeypatch):
    class Stub:
        def __init__(self, *a, **k):
            raise NotImplementedError

    monkeypatch.setattr(server, "RaceHub", Stub)

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            st = await (await c.get("/api/race")).json()
            assert st["status"] == "unreachable" and "could not start" in st["error"]
            assert (await c.get("/api/race/events")).status == 503
            assert (await c.get("/api/settings")).status == 200
        finally:
            await c.close()
    run(go())


def test_profile_store_is_the_source_of_the_rider(env):
    from simbici import config
    from simbici.race.profiles import JsonProfileStore
    JsonProfileStore(env / "profiles.json").save(RiderProfile(id="club-7", name="Bea", weight_kg=60, ftp_w=270, country="AU"))
    s = config.Settings.load()
    s.profile_id = "club-7"
    s.save()
    core = server.App(sim=True)
    p = core.race_profile()
    assert (p.name, p.country, p.wkg) == ("Bea", "AU", 4.5)
    core.settings.profile_id = "someone-else"
    assert core.race_profile().name == "Rider"                # not in the store: from the settings
    core.settings.profile_store = "python:no.such.module:make"
    assert core.race_profile().id == "someone-else" and "no.such" in core.race_error
    assert not math.isnan(core.race_profile().wkg)


def test_results_from_a_race_server_are_typed():
    """Results are shown in the page and saved with the activity: a hostile server's
    strings where numbers belong must not get through (race.js interpolates them)."""
    xss = "<img src=x onerror=alert(1)>"
    raw = {"event_id": "0123456789ab", "name": xss, "format": "road", "route_id": "abcdef12", "laps": xss,
           "categories": [{"id": "A", "name": xss, "color": "red;x"}, {"id": xss}],
           "overall": [{"id": "u-1", "pos": xss, "cat_pos": "2", "name": xss, "category": xss, "state": xss,
                        "time_s": xss, "avg_power": xss, "points": [1], "kom": {"a": 1}, "country": xss},
                       {"id": xss, "pos": 1}, "junk"],
           "by_category": {"A": [{"id": "u-1", "pos": xss}], xss: []},
           "points": {"A": [{"id": "u-1", "pos": xss, "points": xss, "name": "Ann"}]},
           "kom": {"A": [{"id": "u-1", "pos": 1, "kom": "7"}]},
           "timing_points": [{"name": xss, "kind": xss, "lap": xss, "crossings": [{"id": "u-1", "points": xss,
                                                                                     "category": xss}]}]}
    res = rc.clean_results(raw)
    row = res["overall"][0]
    assert len(res["overall"]) == 1 and row["pos"] == 0 and row["cat_pos"] == 2 and row["avg_power"] == 0
    assert row["points"] == 0 and row["kom"] == 0 and row["state"] == "dnf" and row["time_s"] is None
    assert row["category"] == "?" and row["country"] is None and row["name"] == xss[:24]   # text: escaped by the page
    assert res["laps"] == 1 and res["categories"] == [{"id": "A", "name": xss, "color": "#888888"}]
    assert list(res["by_category"]) == ["A"] and res["by_category"]["A"][0]["pos"] == 0
    assert res["points"]["A"][0] == {"pos": 0, "id": "u-1", "name": "Ann", "points": 0}
    assert res["kom"]["A"][0]["kom"] == 7
    tp = res["timing_points"][0]
    assert tp["kind"] == "split" and tp["lap"] == 0 and tp["crossings"][0]["points"] == 0
    assert rc.clean_results("nope") is None
    # what is saved with the activity is typed too (also from an in-process hub)
    block = {"category": "B", "pos": None, "cat_pos": None, "of": 0, "time_s": None, "points": 0, "kom": 0}
    out = rc.result_block(dict(block), raw, "u-1")
    assert out["pos"] == 0 and out["cat_pos"] == 2 and out["points"] == 0 and out["time_s"] is None
    assert out["category"] == "B" and out["of"] == 3
    # numbers survive
    good = {"overall": [{"id": "u-1", "pos": 3, "cat_pos": 1, "category": "A", "state": "finished", "time_s": 61.25,
                         "points": 12, "kom": 2, "avg_power": 251}]}
    out = rc.result_block(dict(block), rc.clean_results(good), "u-1")
    assert (out["pos"], out["cat_pos"], out["time_s"], out["points"], out["kom"], out["category"]) == (3, 1, 61.25, 12, 2, "A")


def test_rider_hello_carries_our_sign_in():
    """The hello sends the credential the client's bearer gives (an accounts server checks it
    on every connection); spectators send none."""
    hellos = []

    async def ws(request):
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        hellos.append(json.loads((await sock.receive(timeout=10)).data))
        await sock.close()
        return sock

    async def go():
        app = web.Application()
        app.router.add_get("/api/race/ws", ws)
        srv = TestServer(app)
        await srv.start_server()
        cl = RemoteRaceClient(str(srv.make_url("")).rstrip("/"))

        async def bearer():
            return "acct-token-0123456789"
        cl.bearer = bearer
        for rider in ("acct-42", None):
            feed = await cl.connect("abcdef123456", lambda m: None, rider, "entry-token-1" if rider else None)
            while len(hellos) < (1 if rider else 2):
                await asyncio.sleep(0.01)
            await feed.close()
        await cl.close()
        await srv.close()
    asyncio.run(go())
    assert hellos[0]["auth"] == "acct-token-0123456789" and clean_hello(hellos[0])["auth"] == "acct-token-0123456789"
    from simbici import __version__
    assert hellos[0]["client"] == __version__ and clean_hello(hellos[1])["client"] == __version__
    assert "auth" not in hellos[1]
