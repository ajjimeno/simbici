"""Who may do what on a race server, its limits, and abuse protection (docs/racing.md,
"Access, limits and abuse"): identities (rider keys, simbici accounts), public calendar vs
private rides, caps, text rules, preset messages, plausibility, no-shows, profile changes,
moderation, slowdown, and that nothing private leaks from a public endpoint."""
import asyncio
import json
import re

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from simbici import names
from simbici import cli
from simbici.race import hub as hubmod
from simbici.race import protocol as P
from simbici.race.auth import AccountsAuth, Identity, RiderKeyAuth, bearer
from simbici.race.hub import RaceError, RaceHub
from simbici.race.policy import (PRESETS, Moderation, NoShows, Plausibility, Policy, ProfileChanges,
                                  TextRules)
from simbici.race.profiles import JsonProfileStore, RiderProfile

from test_race_hub import NOW, Clock, FakeEngine, body, fake_field, flat_route


def prof(pid="u-1", ftp=250, weight=70.0, **kw):
    return {"id": pid, "name": f"Rider {pid}", "weight_kg": weight, "ftp_w": ftp, **kw}

ANN, BOB, ORG = Identity("rk-aaaaaaaaaaaa", ""), Identity("rk-bbbbbbbbbbbb", ""), Identity("acct-9", "Org")


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(RaceHub, "engine_factory", staticmethod(FakeEngine))
    monkeypatch.setattr(RaceHub, "field_factory", staticmethod(fake_field))
    FakeEngine.made = []
    h = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "profiles.json"), clock=Clock(),
                create_key="ck-secret-key", policy=Policy(organisers=["acct-9"]))
    h.routes.save(flat_route())
    return h


async def client_for(hub):
    c = TestClient(TestServer(hub.app()))
    await c.start_server()
    return c


def err(fn, *a, **k):
    with pytest.raises(RaceError) as e:
        fn(*a, **k)
    return e.value.status, e.value.message


# ------------------------------------------------------------- public / private --
def test_public_calendar_only_from_organisers(hub):
    assert err(hub.create_event, body())[0] == 401                       # nobody: no private ride either
    assert err(hub.create_event, body(visibility="public"), identity=ANN)[0] == 403
    assert err(hub.create_event, body(), key="wrong-key-here")[0] == 403
    pub1 = hub.create_event(body(), identity=ORG)                         # an organiser: public by default
    pub2 = hub.create_event(body(name="Keyed race"), key="ck-secret-key")  # the create key
    priv = hub.create_event(body(name="Ann's ride"), identity=ANN)        # anyone else: private
    assert pub1["event"]["visibility"] == "public" and "invite_code" not in pub1
    assert priv["event"]["visibility"] == "private" and len(priv["invite_code"]) == 8
    listed = [e["id"] for e in hub.list_events()["events"]]
    assert sorted(listed) == sorted([pub1["event"]["id"], pub2["event"]["id"]]) and hub.info()["events"]["upcoming"] == 2
    assert hub.find_invite(priv["invite_code"].lower())["event"]["id"] == priv["event"]["id"]
    assert err(hub.find_invite, "ZZZZZZZZ")[0] == 404
    assert hub.me(ORG)["organiser"] and not hub.me(ANN)["organiser"]
    eid = priv["event"]["id"]
    assert err(hub.signup, eid, prof("x"), identity=BOB)[0] == 403        # no invite code
    assert err(hub.signup, eid, prof("x"), identity=BOB, invite="ABCDEFGH")[0] == 403
    assert hub.signup(eid, prof("x"), identity=BOB, invite=priv["invite_code"])["rider_id"] == BOB.id
    assert hub.signup(eid, prof("y"), identity=ANN)["rider_id"] == ANN.id  # the owner needs none
    assert err(hub.update_event, eid, {"visibility": "public"}, priv["admin_token"])[0] == 400


def test_private_ride_limits(hub, monkeypatch):
    assert err(hub.create_event, body(bots_per_category=13), identity=ANN)[0] == 400     # 52 bots > 50
    out = hub.create_event(body(max_riders=100, bots_per_category=0), identity=ANN)
    eid, code = out["event"]["id"], out["invite_code"]
    for i in range(20):
        hub.signup(eid, prof("x"), identity=Identity(f"rk-{i:012x}", ""), invite=code)
    assert err(hub.signup, eid, prof("x"), identity=Identity("rk-ffffffffffff", ""), invite=code)[0] == 409
    hub.create_event(body(), identity=ANN)
    hub.create_event(body(), identity=ANN)
    status, msg = err(hub.create_event, body(), identity=ANN)             # 3 upcoming already
    assert status == 409 and "at most 3" in msg
    for i in range(7):                                                    # per address and day
        hub.create_event(body(), identity=Identity(f"rk-{i + 100:012x}", ""), ip="9.9.9.9")
    hub.policy.private_per_day_per_address = 7
    assert err(hub.create_event, body(), identity=BOB, ip="9.9.9.9")[0] == 429
    assert hub.create_event(body(), identity=BOB, ip="9.9.9.8")["event"]["visibility"] == "private"


def test_caps_bots_ahead_and_capacity(hub):
    assert err(hub.create_event, body(bots_per_category=26), trusted=True)[0] == 400       # 104 > 100 bots
    assert "90 days" in err(hub.create_event, body(start_at=NOW + 91 * 86400), trusted=True)[1]
    hub.policy.max_live_races = 2
    hub.create_event(body(), trusted=True)
    hub.create_event(body(start_at=NOW + 3700), trusted=True)
    status, msg = err(hub.create_event, body(start_at=NOW + 3800), trusted=True)
    assert status == 409 and "another start time" in msg
    hub.create_event(body(start_at=NOW + 86400), trusted=True)            # the next day is free
    hub.policy.max_live_races, hub.policy.max_total_bots = 50, 10
    assert "bots" in err(hub.create_event, body(start_at=NOW + 2 * 86400, bots_per_category=3), trusted=True)[1]


def test_categories_enforced_on_the_server(hub):
    eid = hub.create_event(body(enforce_categories=False), identity=ORG)["event"]["id"]
    assert hub.get_event(eid)["event"]["enforce_categories"] is True
    status, msg = err(hub.signup, eid, prof("x", ftp=350, weight=70), "D", identity=BOB)     # 5 W/kg in D
    assert status == 400 and "A" in msg
    assert hub.signup(eid, prof("x", ftp=150, weight=70), "A", identity=ANN)["entry"]["category"] == "A"  # harder: fine


# ------------------------------------------------------------------- text rules --
@pytest.mark.parametrize("text,ok", [
    ("Scunthorpe Wheelers", True), ("Dick Smith", False), ("Ann", True), ("Penistone CC", True),
    ("fuuuck", False), ("F u c k off", False), ("sh1t happens", False), ("$hit", False), ("Shitake", True),
    ("Cocktail club", True), ("Bastards", False), ("Nazi", False), ("Grape Ride", True),
])
def test_banned_words(text, ok):
    assert TextRules.from_file().banned(text) is (not ok)


@pytest.mark.parametrize("text,kind,ok", [
    ("Tuesday hill race", "title", True), ("x", "title", False), ("Visit www.spam.com", "title", False),
    ("join bit.ly/xyz", "title", False), ("spam . com", "title", False), ("follow @cheapbikes", "name", False),
    ("Ann Smith", "name", True), ("A", "name", False), ("Ann <b>", "name", False), ("José María", "name", True),
    ("https://x.y", "text", False), ("A nice ride. Bring lights", "text", True),
])
def test_text_rules(text, kind, ok):
    assert (TextRules.from_file().problem(text, kind) == "") is ok


def test_text_rules_at_creation_and_signup(hub, tmp_path):
    assert "name" in err(hub.create_event, body(name="Fuck this race"), identity=ORG)[1]
    assert "description" in err(hub.create_event, body(description="see www.spam.com"), identity=ORG)[1]
    eid = hub.create_event(body(name="Scunthorpe crit"), identity=ORG)["event"]["id"]
    assert err(hub.signup, eid, prof("x", name="Sh1t Rider"), identity=ANN)[0] == 400
    # accounts: the account's own name is used, whatever the body says
    assert hub.signup(eid, prof("x", name="Someone Else"), identity=Identity("acct-3", "Real Name"))["entry"]["name"] \
        == "Real Name"
    (tmp_path / "words.txt").write_text("velo\n", encoding="utf-8")
    own = RaceHub(tmp_path / "own", hub.profiles, clock=hub.clock, policy=Policy(banned_words_file=str(tmp_path / "words.txt")))
    assert own.text.banned("Velo club") and not own.text.banned("fuck")


# ----------------------------------------------------------------- preset messages --
def test_preset_messages(hub):
    eid = hub.create_event(body(), identity=ORG)["event"]["id"]
    s = hub.signup(eid, prof("x"), identity=ANN)
    got = []
    hub.subscribe(eid, got.append)
    assert hub.say(eid, ANN.id, "nice_pull")
    assert got[-1] == {"type": "say", "rider_id": ANN.id, "preset": "nice_pull", "server_now": NOW}
    assert err(hub.say, eid, ANN.id, "nice_pull")[0] == 429                # one every 5 s
    hub.clock.t += 5
    assert err(hub.say, eid, ANN.id, "you suck")[0] == 400                 # presets only
    assert err(hub.say, eid, BOB.id, "ride_on")[0] == 403                  # not in the event
    assert hub.say(eid, ANN.id, "ride_on") and set(hub.info()["presets"]) == set(PRESETS)

    async def ws():
        c = await client_for(hub)
        try:
            w = await c.ws_connect("/api/race/ws")
            await w.send_json({"type": "hello", "event_id": eid, "role": "rider", "rider_id": ANN.id,
                               "token": s["entry_token"], "proto": P.PROTO})
            assert (await w.receive_json(timeout=5))["type"] == "welcome"
            hub.clock.t += 5
            await w.send_json({"type": "say", "preset": "hello"})
            await w.send_json({"type": "say", "preset": "hello"})
            seen = []
            while len(seen) < 2:
                m = await w.receive_json(timeout=5)
                if m["type"] in ("say", "error"):
                    seen.append(m)
            assert seen[0]["type"] == "say" and seen[1]["type"] == "error" and "5 s" in seen[1]["message"]
            await w.close()
        finally:
            await c.close()
    asyncio.run(ws())


# ------------------------------------------------------------------- plausibility --
def test_plausibility_power_speed_distance():
    pol = Policy()
    p = Plausibility(70, pol)
    t = 0.0
    for _ in range(20):                                    # 400 W at 70 kg: fine
        assert p.check(t, {"power": 400, "speed_kmh": 40, "distance": t * 11}) == 400
        t += 0.5
    assert not p.reasons
    assert p.check(t, {"power": 1900, "distance": t * 11}) == 1750        # capped at 25 W/kg
    assert not p.reasons                                    # one spike is not 5 s of it
    for _ in range(12):
        t += 0.5
        p.check(t, {"power": 1900, "distance": t * 11})
    assert p.reasons == {"power_5s"}
    p2 = Plausibility(70, pol)
    p2.check(0, {"power": 5000})                            # absurd at once
    p2.check(1, {"speed_kmh": 150, "distance": 0})
    p2.check(2, {"distance": 5000})                         # 5 km in a second
    assert p2.reasons == {"power_5s", "speed", "distance"}


@pytest.mark.parametrize("wkg,flagged", [(6.5, False), (7.5, True)])
def test_plausibility_twenty_minutes(wkg, flagged):
    p = Plausibility(60, Policy())
    for i in range(1300 * 2):
        p.check(i * 0.5, {"power": wkg * 60, "distance": i * 5.0})
    assert ("power_20min" in p.reasons) is flagged and "power_5s" not in p.reasons


def test_implausible_rider_is_capped_and_flagged_in_results(hub):
    async def go():
        eid = hub.create_event(body(start_at=NOW + 5, bots_per_category=0), identity=ORG)["event"]["id"]
        hub.signup(eid, prof("x", weight=60), identity=ANN)
        hub.signup(eid, prof("y", weight=70), identity=BOB)
        hub.clock.t = NOW + 6
        await hub.run_once()
        eng = FakeEngine.made[-1]
        for i in range(14):
            hub.clock.t += 0.5
            hub.rider_state(eid, ANN.id, {"state": "riding", "distance": 1900 + i * 5, "power": 2500})
            hub.rider_state(eid, BOB.id, {"state": "riding", "distance": 1900 + i * 5, "power": 300})
        assert max(u[1]["power"] for u in eng.updates if u[0] == ANN.id) == 1500     # 25 W/kg x 60 kg
        hub.clock.t += 0.5
        hub.rider_state(eid, ANN.id, {"state": "riding", "distance": 2000})
        hub.rider_state(eid, BOB.id, {"state": "riding", "distance": 2000})
        hub.clock.t += 1
        await hub.run_once()
        res = hub.results(eid)
        rows = {r["id"]: r for r in res["overall"]}
        assert rows[ANN.id]["under_review"] and not rows[BOB.id]["under_review"]
        assert res["review"] == {ANN.id: ["power_5s"]}
        log = (hub.dir / "moderation.log.jsonl").read_text(encoding="utf-8")
        assert '"review"' in log and ANN.id in log
    asyncio.run(go())


# -------------------------------------------------------- no-shows, profile changes --
def test_no_show_cooldown(tmp_path):
    ns = NoShows(tmp_path / "n.json", Policy())
    for d in (0, 5, 10):
        assert ns.blocked_until("r", d * 86400.0) is None
        ns.record("r", d * 86400.0)
    assert ns.blocked_until("r", 11 * 86400.0) == 17 * 86400.0
    assert ns.blocked_until("r", 17.1 * 86400.0) is None
    assert NoShows(tmp_path / "n.json", Policy()).blocked_until("r", 12 * 86400.0)       # kept on disk
    ns2 = NoShows(tmp_path / "m.json", Policy())
    for d in (0, 20, 40):                                     # spread over more than 30 days: fine
        ns2.record("r", d * 86400.0)
    assert ns2.blocked_until("r", 41 * 86400.0) is None


def test_no_shows_counted_at_the_finish_and_block_sign_ups(hub):
    async def go():
        for n in range(3):
            eid = hub.create_event(body(start_at=hub.clock.t + 5, bots_per_category=0), identity=ORG)["event"]["id"]
            hub.signup(eid, prof("x"), identity=ANN)
            hub.signup(eid, prof("y"), identity=BOB)
            hub.clock.t += 6
            await hub.run_once()
            eng = FakeEngine.made[-1]
            eng.r[ANN.id]["state"] = "dns"                     # never started
            hub.rider_state(eid, BOB.id, {"state": "riding", "distance": 2000})
            hub.clock.t += 1
            await hub.run_once()
            assert hub.results(eid)
            hub.clock.t += 86400
        eid = hub.create_event(body(start_at=hub.clock.t + 3600), identity=ORG)["event"]["id"]
        status, msg = err(hub.signup, eid, prof("x"), identity=ANN)
        assert status == 403 and "didn't start" in msg
        assert hub.signup(eid, prof("y"), identity=BOB)
        hub.clock.t += 8 * 86400
        eid = hub.create_event(body(start_at=hub.clock.t + 3600), identity=ORG)["event"]["id"]
        assert hub.signup(eid, prof("x"), identity=ANN)
    asyncio.run(go())


def test_weight_and_ftp_changes_are_limited(hub):
    evs = [hub.create_event(body(start_at=NOW + 10 * 86400), identity=ORG)["event"]["id"] for _ in range(4)]
    hub.signup(evs[0], prof("x", weight=70, ftp=250), identity=ANN)
    hub.signup(evs[1], prof("x", weight=71.5, ftp=260), identity=ANN)     # small changes: fine
    hub.clock.t += 3 * 86400
    hub.signup(evs[2], prof("x", weight=65, ftp=300), identity=ANN)       # one big change a day
    status, msg = err(hub.signup, evs[3], prof("x", weight=60, ftp=300), identity=ANN)
    assert status == 429 and "weight" in msg
    status, msg = err(hub.signup, evs[3], prof("x", weight=65, ftp=340), identity=ANN)
    assert status == 429 and "FTP" in msg
    hub.clock.t += 86400.5
    assert hub.signup(evs[3], prof("x", weight=60, ftp=340), identity=ANN)
    pc = ProfileChanges(hub.dir / "profile_changes.json", Policy())
    assert pc.data()[ANN.id]["w"] == 60.0


# ---------------------------------------------------------------------- moderation --
def test_event_ban_server_ban_and_hidden_events(hub, tmp_path):
    out = hub.create_event(body(), identity=ORG)
    eid, tok = out["event"]["id"], out["admin_token"]
    hub.signup(eid, prof("x"), identity=ANN)
    got = []
    assert err(hub.ban_rider, eid, ANN.id, "wrong-admin-token")[0] == 403
    assert hub.ban_rider(eid, ANN.id, tok, "rude")["banned"] == [ANN.id]
    assert ANN.id not in [e["id"] for e in hub.get_event(eid)["event"]["entrants"]]
    assert err(hub.signup, eid, prof("x"), identity=ANN)[0] == 403
    assert "banned" not in hub.get_event(eid)["event"]                     # private to the organiser
    hub.unban_rider(eid, ANN.id, tok)
    assert hub.signup(eid, prof("x"), identity=ANN)
    # the server owner's list, edited from the command line
    cli.main(["race-server", "ban", BOB.id, "--data", str(hub.dir), "--reason", "cheating"])
    cli.main(["race-server", "ban", "203.0.113.0/24", "--data", str(hub.dir)])
    cli.main(["race-server", "hide", eid, "--data", str(hub.dir)])
    assert err(hub.signup, eid, prof("y"), identity=Identity("rk-cccccccccccc", ""))[0] == 404     # hidden
    assert eid not in [e["id"] for e in hub.list_events()["events"]]
    cli.main(["race-server", "unhide", eid, "--data", str(hub.dir)])
    assert err(hub.signup, eid, prof("y"), identity=BOB)[0] == 403
    with pytest.raises(RaceError) as e:
        asyncio.run(hub.identify({"auth": "x" * 30}))
    assert e.value.status == 401
    assert hub.moderation.address_banned("203.0.113.7") and not hub.moderation.address_banned("203.0.114.7")
    log = [json.loads(line) for line in (hub.dir / "moderation.log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["action"] for x in log] == ["event_ban", "event_unban", "ban", "ban", "hide", "unhide"]
    assert log[2]["reason"] == "cheating" and log[3]["address"] == "203.0.113.0/24"
    assert hub.hide_event(eid, True, "ck-secret-key")["hidden"] and err(hub.get_event, eid)[0] == 404
    assert err(hub.hide_event, eid, False, "nope")[0] == 403

    async def http():
        hub.trust_proxy = True
        c = await client_for(hub)
        try:
            r = await c.get("/api/events", headers={"X-Forwarded-For": "203.0.113.9"})
            assert r.status == 403 and "banned" in (await r.json())["error"]
            assert (await c.get("/api/events", headers={"X-Forwarded-For": "198.51.100.1"})).status == 200
        finally:
            await c.close()
    asyncio.run(http())


def test_failed_requests_slow_an_address_down(hub, monkeypatch):
    monkeypatch.setattr(hubmod, "SLOW_AFTER", 3)
    monkeypatch.setattr(hubmod, "BLOCK_AFTER", 6)
    slept = []
    real_sleep = asyncio.sleep

    async def fake_sleep(s, *a):
        slept.append(s)
        await real_sleep(0)
    monkeypatch.setattr(hubmod.asyncio, "sleep", fake_sleep)

    async def go():
        c = await client_for(hub)
        try:
            codes = [(await c.post("/api/events", json=body(visibility="public"))).status for _ in range(8)]
            assert codes[:6] == [403] * 6 and codes[6:] == [429, 429]
            assert slept and max(slept) <= 5
            assert (await c.get("/api/race/info")).status == 429
        finally:
            await c.close()
    asyncio.run(go())


# --------------------------------------------------------------- simbici accounts --
def fake_accounts(calls):
    async def introspect(request):
        calls.append(names.first(request.headers, "X-Simbici-Introspect-Key"))
        if names.first(request.headers, "X-Simbici-Introspect-Key") != "ik-secret":
            return web.json_response({"error": "no"}, status=403)
        tok = (await request.json()).get("token")
        if tok == "good-token-0123456789":
            return web.json_response({"active": True, "id": "acct-42", "name": "Ann Account", "verified": True})
        return web.json_response({"active": False})
    app = web.Application()
    app.router.add_post("/api/introspect", introspect)
    return app


def test_accounts_auth_and_caching(tmp_path, monkeypatch):
    monkeypatch.setattr(RaceHub, "engine_factory", staticmethod(FakeEngine))
    monkeypatch.setattr(RaceHub, "field_factory", staticmethod(fake_field))

    async def go():
        calls = []
        acc = TestServer(fake_accounts(calls))
        await acc.start_server()
        t = [0.0]
        auth = AccountsAuth(str(acc.make_url("")), "ik-secret", clock=lambda: t[0])
        store = JsonProfileStore(tmp_path / "p.json")
        store.save(RiderProfile.from_dict({"id": "acct-42", "name": "Ann DB", "weight_kg": 60, "ftp_w": 240}))
        hub = RaceHub(tmp_path / "race", store, clock=Clock(), auth=auth, accounts_url="https://acc.example",
                      policy=Policy(organisers=["acct-42"]))
        hub.routes.save(flat_route())
        c = TestClient(TestServer(hub.app()))
        await c.start_server()
        try:
            info = await (await c.get("/api/race/info")).json()
            assert info["auth"] == "accounts" and info["accounts_url"] == "https://acc.example"
            good = {"Authorization": "Bearer good-token-0123456789"}
            bad = {"Authorization": "Bearer bad-token-0123456789"}
            me = await (await c.get("/api/race/me", headers=good)).json()
            assert me == {"id": "acct-42", "name": "Ann Account", "organiser": True}
            assert (await c.get("/api/race/me", headers=good)).status == 200
            assert len(calls) == 1                                        # cached
            assert (await c.get("/api/race/me", headers=bad)).status == 401
            assert (await c.get("/api/race/me", headers=bad)).status == 401
            assert len(calls) == 2
            t[0] = 11                                                     # the bad answer is kept 10 s
            await c.get("/api/race/me", headers=bad)
            assert len(calls) == 3
            await c.get("/api/race/me", headers=good)
            assert len(calls) == 3                                        # the good one 30 s
            t[0] = 61
            await c.get("/api/race/me", headers=good)
            assert len(calls) == 4
            r = await c.post("/api/events", json=body(), headers=good)
            assert r.status == 201 and (await r.json())["event"]["visibility"] == "public"
            eid = (await r.json())["event"]["id"]
            r = await c.post(f"/api/events/{eid}/entries", json={"profile": prof("whoever")})
            assert r.status == 401                                       # no account: no race
            r = await c.post(f"/api/events/{eid}/entries", json={"profile": prof("whoever", name="X")}, headers=good)
            entry = (await r.json())["entry"]
            assert r.status == 201 and entry["id"] == "acct-42" and entry["name"] == "Ann DB"   # the store, by account id
            assert (await c.post("/api/riders")).status == 404
            await auth.close()
            auth2 = AccountsAuth(str(acc.make_url("")), "wrong", clock=lambda: 0)
            hub.auth = auth2
            assert (await c.get("/api/race/me", headers=good)).status == 503
            await auth2.close()
        finally:
            await c.close()
            await acc.close()
    asyncio.run(go())


def test_bearer_and_rider_keys(tmp_path):
    class R:
        headers = {"Authorization": "Bearer abcdefghijklmnopqrstu"}
    assert bearer(R()) == "abcdefghijklmnopqrstu" and bearer({"auth": "short"}) == ""
    assert bearer({"auth": "x" * 20}) == "x" * 20
    rk = RiderKeyAuth(tmp_path)
    ident, key = rk.register()
    assert asyncio.run(rk.authenticate({"auth": key})) == ident
    assert asyncio.run(RiderKeyAuth(tmp_path).authenticate({"auth": key})).id == ident.id     # survives a restart
    assert key not in (tmp_path / "rider_keys.json").read_text(encoding="utf-8")


# ------------------------------------------------------------------------- privacy --
FORBIDDEN_KEYS = {"weight_kg", "ftp_w", "bike_weight_kg", "token_hash", "admin_token_hash", "admin_token",
                  "entry_token", "invite_code", "owner_id", "banned", "rider_key", "credential", "ip", "address",
                  "addresses", "key", "token", "email", "max_real"}


def walk(x, path=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield path + "." + k, k
            yield from walk(v, path + "." + k)
    elif isinstance(x, list):
        for v in x:
            yield from walk(v, path + "[]")


def test_nothing_private_in_public_responses(hub):
    """Weight, FTP, keys, tokens, invite codes and addresses never appear in what anyone can
    read: every public GET endpoint and every message on the live feed."""
    async def go():
        hub.trust_proxy = True
        c = await client_for(hub)
        hdr = {"X-Forwarded-For": "198.51.100.77"}
        try:
            out = hub.create_event(body(start_at=NOW + 5, bots_per_category=1), identity=ORG)
            eid = out["event"]["id"]
            priv = hub.create_event(body(start_at=NOW + 86400), identity=ANN)
            secrets_seen = {out["admin_token"], priv["admin_token"], priv["invite_code"], "198.51.100.77"}
            r = await c.post(f"/api/events/{eid}/entries", json={"profile": prof("x", weight=63.3, ftp=277)}, headers=hdr)
            s = await r.json()
            secrets_seen |= {s["entry_token"], s["rider_key"]}
            got = []
            w = await c.ws_connect("/api/race/ws")
            await w.send_json({"type": "hello", "event_id": eid, "role": "spectator", "proto": P.PROTO})

            async def read():
                async for m in w:
                    got.append(m.json())
            reader = asyncio.ensure_future(read())
            while not got:
                await asyncio.sleep(0.01)
            hub.clock.t = NOW + 6
            await hub.run_once()
            hub.rider_state(eid, s["rider_id"], {"state": "riding", "distance": 2000, "power": 300})
            hub.say(eid, s["rider_id"], "ride_on")
            for _ in range(5):              # the bot rides 2 km at 10 m/s
                hub.clock.t += 60
                await hub.run_once()
            pages = []
            for url in ["/", "/api/race/info", "/api/events", "/api/events?status=finished", f"/api/events/{eid}",
                        f"/api/events/{eid}/live", f"/api/events/{eid}/results", f"/api/invites/{priv['invite_code']}",
                        f"/api/events/{priv['event']['id']}", "/api/routes/abcdef12"]:
                r = await c.get(url, headers=hdr)
                assert r.status == 200, url
                pages.append((url, await r.text()))
            for _ in range(50):
                if any(m.get("type") == "results" for m in got):
                    break
                await asyncio.sleep(0.02)
            await w.close()
            await reader
            pages += [("ws " + m["type"], json.dumps(m)) for m in got]
            assert {m["type"] for m in got} >= {"welcome", "field", "tick", "say", "results"}
            for url, text in pages:
                for secret in secrets_seen:
                    assert secret not in text, (url, secret)
                # whole numbers only: a random id can hold the digits ("...0076277")
                assert not re.search(r"(?<![\w.])(63\.30*|277(\.0+)?)(?![\w.])", text), url
                if url.startswith("/api/") or url.startswith("ws "):
                    if url.startswith("/api/routes"):
                        continue
                    bad = [(p, k) for p, k in walk(json.loads(text)) if k in FORBIDDEN_KEYS]
                    assert not bad, (url, bad)
        finally:
            await c.close()
    asyncio.run(go())


def test_disabled_account_is_refused_on_hello_and_at_the_gun(tmp_path, monkeypatch):
    """The accounts service answers "inactive" for a disabled account: the race server asks
    again (not from its cache) on every rider hello and, for riders connected, at the gun."""
    monkeypatch.setattr(RaceHub, "engine_factory", staticmethod(FakeEngine))
    monkeypatch.setattr(RaceHub, "field_factory", staticmethod(fake_field))
    disabled = set()

    def accounts():
        async def introspect(request):
            tok = (await request.json()).get("token")
            who = {"ann-token-0123456789x": "acct-42", "bob-token-0123456789x": "acct-43"}.get(tok)
            if who is None or who in disabled:
                return web.json_response({"active": False})
            return web.json_response({"active": True, "id": who, "name": who, "verified": True})
        app = web.Application()
        app.router.add_post("/api/introspect", introspect)
        return app

    async def go():
        acc = TestServer(accounts())
        await acc.start_server()
        t = [0.0]
        auth = AccountsAuth(str(acc.make_url("")), "ik-secret", clock=lambda: t[0])
        hub = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "p.json"), clock=Clock(), auth=auth,
                      accounts_url="https://acc.example", policy=Policy(organisers=["acct-42"]))
        hub.routes.save(flat_route())
        c = TestClient(TestServer(hub.app()))
        await c.start_server()
        hdr = {n: {"Authorization": f"Bearer {n}-token-0123456789x"} for n in ("ann", "bob")}
        try:
            eid = (await (await c.post("/api/events", json=body(bots_per_category=0), headers=hdr["ann"])).json())["event"]["id"]
            entry = {}
            for n, aid in (("ann", "acct-42"), ("bob", "acct-43")):
                r = await c.post(f"/api/events/{eid}/entries", json={"profile": prof(aid)}, headers=hdr[n])
                assert r.status == 201
                entry[n] = (await r.json())["entry_token"]

            async def hello(n, aid, auth=None):
                w = await c.ws_connect("/api/race/ws")
                h = {"type": "hello", "event_id": eid, "role": "rider", "rider_id": aid, "token": entry[n], "proto": P.PROTO}
                if auth:
                    h["auth"] = auth
                await w.send_json(h)
                return w, await w.receive_json(timeout=5)

            # signed in and active: welcome (the good answer is now cached)
            ann, m = await hello("ann", "acct-42", "ann-token-0123456789x")
            assert m["type"] == "welcome"
            # someone else's sign-in with Ann's entry: refused
            w, m = await hello("ann", "acct-42", "bob-token-0123456789x")
            assert m["type"] == "error" and (await w.receive()).data == P.WS_BAD_TOKEN
            bob, m = await hello("bob", "acct-43", "bob-token-0123456789x")
            assert m["type"] == "welcome"
            # Bob's account is disabled: a new hello is refused at once, cache or not
            disabled.add("acct-43")
            w, m = await hello("bob", "acct-43", "bob-token-0123456789x")
            assert m["type"] == "error" and (await w.receive()).data == P.WS_BAD_TOKEN
            # leaving the sign-in out of the hello doesn't get round it
            w, m = await hello("bob", "acct-43")
            assert m["type"] == "error" and (await w.receive()).data == P.WS_BAD_TOKEN
            # the gun: connected riders are checked again (Bob, enabled again, connects; the
            # refusal was kept 10 s); then he is disabled while waiting for the start
            disabled.discard("acct-43")
            t[0] += 11
            bob2, m = await hello("bob", "acct-43", "bob-token-0123456789x")
            assert m["type"] == "welcome"
            disabled.add("acct-43")
            hub.clock.t = NOW + 3600
            await hub.run_once()
            L = hub._live[eid]
            assert L.recheck is not None and await L.recheck == ["acct-43"]
            assert L.engine.withdrawn == ["acct-43"]
            msgs = []
            while True:
                m = await bob2.receive(timeout=5)
                if m.type != WSMsgType.TEXT:
                    break
                msgs.append(json.loads(m.data))
            assert {"type": "error", "message": "your account can't race on this server"} in msgs
            assert bob2.close_code == P.WS_BAD_TOKEN
            for w in (ann, bob):
                await w.close()
        finally:
            await c.close()
            await acc.close()
            await auth.close()
    asyncio.run(go())


def test_a_ban_on_an_ipv4_mapped_address_covers_the_ipv4_one(hub, monkeypatch):
    m = hub.moderation
    monkeypatch.setattr(m, "_active", lambda kind: ["::ffff:203.0.113.9", "::ffff:198.51.100.0/120", "2001:db8::/32"])
    assert m.address_banned("203.0.113.9") and not m.address_banned("203.0.113.10")
    assert m.address_banned("198.51.100.77") and not m.address_banned("198.51.101.1")
    assert m.address_banned("2001:db8:1::5")
