"""Pacers (simbici/pacer.py): physics, the finish-time solver, ghost replay, wait-for-me,
validation, the ride session and the websocket commands."""
import asyncio
import json
import math
from pathlib import Path

import pytest

from simbici import pacer as P
from simbici.config import Settings
from simbici.ghost import Ghost
from simbici.physics import BikeModel
from simbici.race.profiles import RiderProfile
from simbici.route import Route, build_route
from simbici.session import RideSession

ROOT = Path(__file__).parent.parent
DT = 0.25


def straight(grade_pct: float, length_m: float = 20000.0) -> Route:
    """A straight road north at a constant grade, points every 10 m."""
    pts, n = [], int(length_m / 10) + 1
    for i in range(n):
        d = i * 10.0
        pts.append([-37.0 + d / 111195.0, 145.0, 100.0 + d * grade_pct / 100.0, d])
    return Route({"id": "test", "name": "test", "points": pts, "distance_m": pts[-1][3]})


def buffalo() -> Route:
    """simbici/samples/mt-buffalo.gpx, with a synthetic climb for elevation (the file has none and
    the tests are offline): ~1100 m up over 28 km, with rises and dips along the way."""
    def dem(lats, lons):
        n = len(lats)
        return [300 + 1100 * i / n + 40 * math.sin(i / n * 40) for i in range(n)]
    return Route(build_route((ROOT / "simbici" / "samples" / "mt-buffalo.gpx").read_bytes(), dem_sampler=dem))


def rider_bike(s: Settings) -> BikeModel:
    return BikeModel(mass_kg=s.system_mass, cda=s.cda_m2, crr=s.crr, efficiency=s.drivetrain_efficiency)


def ride(group, secs, rider_speed=0.0, rider_d=0.0, el0=0.0):
    """Tick the pacers for `secs` seconds with the rider at a steady speed."""
    el, d = el0, rider_d
    for _ in range(int(secs / DT)):
        el += DT
        d += rider_speed * DT
        group.tick(DT, d, rider_speed, el)
    return el, d


@pytest.mark.parametrize("grade", [0.0, 5.0])
def test_200w_pacer_rides_at_the_riders_bike_model_speed(grade):
    s = Settings()
    group = P.build([P.clean_spec({"kind": "watts", "value": 200})], route=straight(grade), settings=s, end_d=20000.0)
    ride(group, 240)
    p = group.pacers[0]
    want = rider_bike(s).steady_speed(200, grade, 100.0 + p.distance * grade / 100)
    assert p.power == pytest.approx(200)
    assert p.speed == pytest.approx(want, rel=0.01)
    st = group.state(240.0, 0.0)[0]
    assert st["target"] == "200 W" and st["gap_m"] > 0


def test_targets_in_ftp_wkg_and_speed():
    s = Settings(ftp_w=250, rider_weight_kg=70.0)
    specs = P.clean_specs([{"kind": "ftp", "value": 80}, {"kind": "wkg", "value": 3.0},
                           {"kind": "speed", "value": 30}])
    group = P.build(specs, route=straight(2.0), settings=s, end_d=20000.0)
    ride(group, 120)
    ftp, wkg, spd = group.pacers
    assert ftp.power == pytest.approx(200) and wkg.power == pytest.approx(210)
    assert spd.speed * 3.6 == pytest.approx(30, rel=0.005)
    # the power a steady 30 km/h needs on 2%
    v = spd.speed
    assert spd.power == pytest.approx(rider_bike(s).resist_force(v, 2.0, 100 + spd.distance * 0.02) * v / s.drivetrain_efficiency, rel=0.01)
    # ±5% on the fly
    group.adjust(ftp.spec.id, 0.05)
    ride(group, 1)
    assert ftp.power == pytest.approx(210) and ftp.target_text() == "80% FTP +5%"


@pytest.mark.parametrize("power", ["constant", "variable"])
@pytest.mark.parametrize("feedback", [0.0, P.FEEDBACK])
def test_finish_time_solver_lands_within_1_percent(monkeypatch, power, feedback):
    monkeypatch.setattr(P, "FEEDBACK", feedback)    # 0: the solved plan on its own
    r = buffalo()
    assert r.data["ascent_m"] > 1000
    for target in (5400.0, 8000.0):
        group = P.build([P.clean_spec({"kind": "finish", "value": target, "power": power})],
                        route=r, settings=Settings(), end_d=r.length)
        p = group.pacers[0]
        el = 0.0
        while p.finished_el is None and el < 3 * target:
            el += DT
            group.tick(DT, 0.0, 0.0, el)
        assert p.finished_el == pytest.approx(target, rel=0.01)
        assert group.state(el, 0.0)[0]["finish_s"] == pytest.approx(target, rel=0.01)


def test_variable_pacing_pushes_on_the_climbs():
    r = buffalo()
    plan = P.solve_finish(r, rider_bike(Settings()), 0.0, r.length, 6000.0, variable=True)
    assert plan.power(8.0) > plan.base_w > plan.power(-3.0)
    flat = P.solve_finish(r, rider_bike(Settings()), 0.0, r.length, 6000.0, variable=False)
    assert flat.power(8.0) == flat.power(-3.0) == flat.base_w
    assert plan.t[-1] == pytest.approx(6000.0, rel=1e-4) and flat.t[-1] == pytest.approx(6000.0, rel=1e-4)


def test_finish_pacer_added_mid_ride_plans_the_rest():
    r = straight(3.0, 10000)
    group = P.PacerGroup(r, r.length)
    group.add(P.make_pacer(P.clean_spec({"kind": "finish", "value": "40:00"}), route=r, settings=Settings(),
                           end_d=r.length, start_d=3000.0, start_el=900.0))
    p = group.pacers[0]
    el = 900.0
    while p.finished_el is None and el < 5000:
        el += DT
        group.tick(DT, 3000.0, 0.0, el)
    assert p.finished_el == pytest.approx(2400.0, rel=0.01)


def test_ghost_replay_matches_the_recorded_activity(tmp_path):
    # a recorded ride: slow up a climb, a stop, faster after
    samples, d = [], 0.0
    for t in range(0, 1201):
        v = 4.0 if t < 400 else (0.0 if t < 460 else 9.0)
        samples.append({"el": float(t), "dist": round(d, 1)})
        d += v
    doc = {"summary": {"id": "20261201-080000", "elapsed_s": 1200, "distance_m": d}, "samples": samples}
    ghost = Ghost.from_activity(doc)
    r = straight(0.0, 12000)
    res = P.Resolver(activity=lambda ref: ghost if ref in ("best", "20261201-080000") else None)
    group = P.build([P.clean_spec({"kind": "activity", "ref": "best"})], route=r, settings=Settings(),
                    end_d=r.length, resolver=res)
    p = group.pacers[0]
    el = 0.0
    for _ in range(int(1000 / DT)):
        el += DT
        group.tick(DT, 0.0, 0.0, el)
        assert p.distance == pytest.approx(ghost.distance_at(el), abs=0.5)
    st = group.state(el, 0.0)[0]
    assert st["kind"] == "activity" and st["target"].startswith("Ghost")
    # the same ride at 110%: it gets there sooner
    fast = P.build([P.clean_spec({"kind": "activity", "value": 110})], route=r, settings=Settings(),
                   end_d=r.length, resolver=res)
    ride(fast, 500)
    assert fast.pacers[0].distance == pytest.approx(ghost.distance_at(550), abs=1)
    with pytest.raises(P.PacerError):
        P.build([P.clean_spec({"kind": "activity", "ref": "20991231-000000"})], route=r, settings=Settings(),
                end_d=r.length, resolver=res)


def test_wait_for_me_caps_the_gap_and_strict_does_not():
    r = straight(0.0, 30000)
    spec = {"kind": "watts", "value": 300, "wait_s": 20}
    wait = P.build([P.clean_spec({**spec, "mode": "wait"})], route=r, settings=Settings(), end_d=r.length)
    strict = P.build([P.clean_spec({**spec, "mode": "strict"})], route=r, settings=Settings(), end_d=r.length)
    el, d = 0.0, 0.0
    worst = 0.0
    for _ in range(int(900 / DT)):                 # you ride at 6 m/s, the pacer could do ~11
        el += DT
        d += 6.0 * DT
        wait.tick(DT, d, 6.0, el)
        strict.tick(DT, d, 6.0, el)
        g = wait.state(el, d)[0]["gap_s"]
        if g is not None:
            worst = max(worst, g)
    assert worst <= 20.0 * 1.05
    assert wait.state(el, d)[0]["waiting"] is True
    assert strict.state(el, d)[0]["gap_s"] > 300
    # you stop: it stops where it is (at most 20 s at your last speed ahead), and goes on with you
    p = wait.pacers[0]
    for _ in range(int(120 / DT)):
        el += DT
        wait.tick(DT, d, 0.0, el)
    assert p.speed == 0.0 and 0 < p.distance - d <= 20.0 * 6.0
    ride(wait, 60, rider_speed=8.0, rider_d=d, el0=el)
    assert p.speed > 7.0


def test_profile_pacer_rides_like_a_tt_bot():
    prof = RiderProfile(id="club-ann", name="Ann", weight_kg=60.0, ftp_w=240, bike_weight_kg=7.0,
                        kit_primary="#123456", kit_secondary="#abcdef")
    r = straight(4.0, 15000)
    res = P.Resolver(profile=lambda pid: prof if pid == "club-ann" else None)
    group = P.build([P.clean_spec({"kind": "profile", "ref": "club-ann"})], route=r, settings=Settings(),
                    end_d=r.length, resolver=res)
    ride(group, 300)
    p = group.pacers[0]
    assert 0.9 * 240 < p.power < 1.25 * 240                     # a TT effort around FTP, a little more uphill
    assert p.bike.mass_kg == pytest.approx(67.0)
    assert "Ann" in p.name
    with pytest.raises(P.PacerError):
        P.build([P.clean_spec({"kind": "profile", "ref": "nobody"})], route=r, settings=Settings(),
                end_d=r.length, resolver=res)


def test_profile_pacer_wears_the_riders_kit_unless_you_chose_one():
    prof = RiderProfile(id="club-ann", name="Ann", weight_kg=60.0, ftp_w=240, kit_primary="#123456", kit_secondary="#abcdef")
    plain = RiderProfile(id="club-bob", name="Bob", weight_kg=70.0, ftp_w=250)
    res = P.Resolver(profile={"club-ann": prof, "club-bob": plain}.get)
    r = straight(0.0, 5000)
    group = P.build([P.clean_spec({"kind": "profile", "ref": "club-ann"}, 0),
                     P.clean_spec({"kind": "profile", "ref": "club-ann", "kit": ["#ff0000", "#00ff00"]}, 1),
                     P.clean_spec({"kind": "profile", "ref": "club-bob"}, 2)],
                    route=r, settings=Settings(), end_d=r.length, resolver=res)
    kits = [s["kit"] for s in group.state(0.0, 0.0)]
    assert kits == [["#123456", "#abcdef"], ["#ff0000", "#00ff00"], list(P.KITS[2])]


def test_a_waiting_pacer_drafts_behind_you():
    r = straight(0.0)
    mk = lambda **kw: P.build([P.clean_spec({"kind": "watts", "value": 200, **kw})], route=r,
                              settings=Settings(), end_d=r.length)
    wait_draft, wait, strict_draft = mk(mode="wait", draft=True), mk(mode="wait"), mk(draft=True)
    for g in (wait_draft, wait, strict_draft):
        g.pacers[0].distance = 100.0
        g.pacers[0].speed = 8.0
        g.tick(DT, 102.0, 8.0, DT)                 # you are 2 m ahead of it
    p = wait_draft.pacers[0]
    assert 0.2 < p.draft < 0.35 and p.bike.cda == pytest.approx(p.base_cda * (1 - p.draft))
    assert wait.pacers[0].draft == 0.0 and strict_draft.pacers[0].draft == 0.0
    assert p.speed > wait.pacers[0].speed           # same watts, less drag
    wait_draft.tick(DT, 300.0, 8.0, 2 * DT)         # you rode away: no shelter
    assert p.draft == 0.0 and p.bike.cda == p.base_cda


def test_pacer_dots_on_the_elevation_profile():
    js = (WEB / "pacer.js").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "drawOnProfile(canvas, at, lap)" in js
    assert "pacers.drawOnProfile($('#profile'), drawHudProfile(lapD)" in app      # on a loop: where on this lap
    assert "s.distance % r.distance_m" in app


def test_workout_pacer_follows_the_session_targets():
    r = straight(0.0)
    group = P.build([P.clean_spec({"kind": "workout"})], route=r, settings=Settings(ftp_w=250), end_d=r.length)
    group.tick(DT, 0, 0, DT, workout_w=300.0)
    assert group.pacers[0].power == pytest.approx(300)
    group.tick(DT, 0, 0, 2 * DT, workout_w=None)                 # a free-ride segment: easy
    assert group.pacers[0].power == pytest.approx(0.65 * 250)


def test_drafting_behind_a_pacer():
    r = straight(0.0)
    on = P.build([P.clean_spec({"kind": "watts", "value": 200, "draft": True})], route=r, settings=Settings(), end_d=r.length)
    off = P.build([P.clean_spec({"kind": "watts", "value": 200})], route=r, settings=Settings(), end_d=r.length)
    for g in (on, off):
        g.pacers[0].distance = 101.0
    assert on.draft_gaps(100.0) == [pytest.approx(1.0)] and off.draft_gaps(100.0) == []
    assert on.draft_gaps(50.0) == [] and on.draft_gaps(102.0) == []   # too far back / ahead of it


@pytest.mark.parametrize("bad", [
    {"kind": "rocket"}, {"kind": "watts", "value": 5}, {"kind": "watts", "value": "lots"},
    {"kind": "finish", "value": "1:xx"}, {"kind": "watts", "kit": ["red", "#000000"]},
    {"kind": "watts", "mode": "sometimes"}, {"kind": "profile"}, {"kind": "activity", "ref": "../x"},
    "watts", {"kind": "speed", "value": float("nan")},
])
def test_bad_settings_are_refused(bad):
    with pytest.raises(P.PacerError):
        P.clean_spec(bad)


def test_settings_are_cleaned():
    s = P.clean_spec({"kind": "finish", "value": "1:05:00", "name": "  <b>Pace</b>  ", "wait_s": 9999, "mode": "wait"})
    assert s.value == 3900 and s.name == "bPace/b" and s.wait_s == 120 and s.kit == P.KITS[0]
    specs = P.clean_specs([{"kind": "watts", "id": "a"}] * 5)
    assert len(specs) == P.MAX_PACERS and len({x.id for x in specs}) == P.MAX_PACERS
    assert P.clean_specs(None) == []


# ------------------------------------------------------------- the session --
class FakeDevices:
    trainer = None

    def __init__(self, power=200.0):
        self.power = power

    def readings(self):
        return {"power": self.power, "cadence": 90, "hr": 0, "speed": 0}


def test_session_moves_pacers_and_saves_the_result(tmp_path):
    s = Settings()
    r = straight(0.0, 3000)
    sess = RideSession(r, s, FakeDevices(200.0), tmp_path)
    sess.pacers = P.build(P.clean_specs([{"kind": "watts", "value": 200, "name": "Even"},
                                         {"kind": "watts", "value": 260, "name": "Hard"}]),
                          route=r, settings=s, end_d=r.length)
    sess.state = "riding"
    sess.started_at = 1_765_000_000.0
    while sess.state == "riding" and sess.elapsed < 2000:
        sess.tick(DT)
    assert sess.state == "finished"
    snap = sess.snapshot()
    even, hard = snap["pacers"]
    assert abs(even["gap_m"]) < 5 and abs(even["gap_s"]) < 2           # same watts, same bike: side by side
    assert hard["finish_s"] < sess.elapsed and hard["gap_m"] == pytest.approx(0, abs=0.5)
    sess.save()
    doc = json.loads((tmp_path / f"{sess.activity_id}.json").read_text(encoding="utf-8"))
    res = {x["name"]: x for x in doc["summary"]["pacers"]}
    assert res["Hard"]["vs_s"] == pytest.approx(sess.elapsed - res["Hard"]["finish_s"], abs=0.3)
    assert res["Hard"]["vs_s"] > 10 and abs(res["Even"]["vs_s"]) < 2


def test_session_without_pacers_is_unchanged(tmp_path):
    sess = RideSession(straight(0.0, 1000), Settings(), FakeDevices(), tmp_path)
    assert sess.snapshot()["pacers"] is None
    sess.state = "riding"
    sess.tick(1.0)
    assert "pacers" not in sess.summary()


# ----------------------------------------------------------- over the wire --
def test_pacers_over_websocket(tmp_path, monkeypatch):
    import simbici.server as server
    from test_server import FakeDem, client, upload

    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", FakeDem)
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-buffalo.gpx")).json()
            opts = await (await c.get("/api/pacers")).json()
            assert opts["max"] == 3 and opts["profiles"] == []
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"], "pacers": [
                {"kind": "watts", "value": 200, "name": "Steady", "draft": True},
                {"kind": "activity", "ref": "best"}]})              # no earlier ride: skipped, reported
            await ws.send_json({"cmd": "resume"})
            session, st, n = None, None, 0
            while n < 30:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "session":
                    session = msg
                if msg["type"] == "state" and msg["state"] == "riding":
                    n += 1
                    st = msg
                    if n == 5:
                        pid = st["pacers"][0]["id"]
                        await ws.send_json({"cmd": "pacer", "op": "adjust", "id": pid, "delta": 0.05})
                        await ws.send_json({"cmd": "pacer", "op": "add", "spec": {"kind": "ftp", "value": 60}})
            assert session["pacer_errors"] and "earlier ride" in session["pacer_errors"][0]
            ps = {p["name"]: p for p in st["pacers"]}
            assert set(ps) == {"Steady", "60% FTP"}
            assert ps["Steady"]["target"] == "200 W +5%" and ps["Steady"]["distance"] > 0
            await ws.send_json({"cmd": "pacer", "op": "add", "spec": {"kind": "watts", "value": 1}})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "error":
                    break
            await ws.send_json({"cmd": "pacer", "op": "remove", "id": ps["60% FTP"]["id"]})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "state" and len(msg["pacers"]) == 1:
                    break
            await ws.send_json({"cmd": "end"})
            while True:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "finished":
                    break
            assert msg["summary"]["pacers"][0]["name"] == "Steady"
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())


# ------------------------------------------------------------------ the UI --
WEB = ROOT / "simbici" / "web"


def test_pacer_ui_elements_exist():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    js = (WEB / "pacer.js").read_text(encoding="utf-8")
    import re
    for el in set(re.findall(r"\$\('#([\w-]+)'\)", js)):
        assert f'id="{el}"' in html, el
    assert "/static/pacer.css" in html and "world.extras" in js
    assert "this.extras" in (WEB / "world.js").read_text(encoding="utf-8")


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="node not installed")
def test_pacer_js_parses_and_formats_gaps(tmp_path):
    import shutil
    import subprocess
    node = shutil.which("node")
    src = (WEB / "pacer.js").read_text(encoding="utf-8")
    # no three.js / rider.js in node: stub the imports, keep the pure helper
    src = src.replace("import * as THREE from 'three';", "const THREE = {};").replace(
        "import { makeRider } from './rider.js';", "const makeRider = null;")
    (tmp_path / "p.mjs").write_text(src, encoding="utf-8")
    shutil.copy(WEB / "i18n.js", tmp_path / "i18n.js")
    shutil.copy(WEB / "storage-rename.js", tmp_path / "storage-rename.js")   # i18n.js imports it
    (tmp_path / "t.mjs").write_text(
        "import { gapText } from './p.mjs';\n"
        "console.log(JSON.stringify([gapText({gap_m: 85, gap_s: 12.4}), gapText({gap_m: -40.2, gap_s: -6}),"
        " gapText({gap_m: 400, gap_s: 75}), gapText({gap_m: 3, gap_s: null}), gapText({gap_m: -1500, gap_s: -200})]));\n", encoding="utf-8")
    r = subprocess.run([node, str(tmp_path / "t.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ["+12 s", "−40 m", "+1:15", "+3 m", "−1.5 km"]


def test_wait_for_me_measures_the_lead_in_time_on_a_steep_climb():
    """20 s ahead is 20 s of your riding: up 25 % you cover 0.97 m of map per metre of road."""
    r, v = straight(25.0, 8000), 1.2
    g = P.build([P.clean_spec({"kind": "watts", "value": 400, "mode": "wait", "wait_s": 20})], route=r,
                settings=Settings(), end_d=r.length)
    p, el, d = g.pacers[0], 0.0, 0.0
    along = v / (1 + 0.25 ** 2) ** 0.5
    for _ in range(int(900 / DT)):
        el += DT
        d += along * DT
        g.tick(DT, d, v, el)
    assert p.waiting
    # the pacer sits where its eased watts match your speed: between half the lead and all of it
    lead = p.distance - along * DT - d        # as it was when it chose its watts
    ease = 2 * (1 - lead / along / 20.0)
    assert p.power == pytest.approx(400 * ease, rel=0.001)
