"""The race engine: bots on the road, real riders, timing, ranking, points and results.

Races run on a sample route's real geometry (simbici/samples/, read offline) with a made-up
elevation profile, or on short synthetic roads."""
import copy
import functools
import time
from pathlib import Path

import pytest

from simbici.race import protocol
from simbici.race.bots import make_field
from simbici.race.engine import FINISH_POINTS, KOM_POINTS, SPRINT_POINTS, RaceEngine
from simbici.race.events import Entrant, Event
from simbici.race.profiles import RiderProfile
from simbici.route import Route, build_route, out_and_back

NOW = 1_800_000_000.0
SAMPLES = Path(__file__).resolve().parent.parent / "simbici" / "samples"


@functools.lru_cache(maxsize=None)
def _buffalo() -> dict:
    """Mt Buffalo's road (28 km), with a profile: 3 km flat, an 8 km climb at 5%, then flat."""
    data = build_route((SAMPLES / "mt-buffalo.gpx").read_bytes())
    for p in data["points"]:
        p[2] = round(300 + max(0.0, min(p[3] - 3000, 8000)) * 0.05, 2)
    data["id"] = "b0ffa10e"
    return data


def buffalo(length_m=None) -> dict:
    """The sample route, cut to ``length_m``."""
    data = copy.deepcopy(_buffalo())
    if length_m:
        data["points"] = [p for p in data["points"] if p[3] <= length_m]
    data["distance_m"] = data["points"][-1][3]
    return data


def road(length_m, ele=lambda d: 100.0, loop=False) -> dict:
    pts = [[-37.0 + i * 0.00009, 145.0, ele(i * 10.0), i * 10.0] for i in range(int(length_m / 10) + 1)]
    if loop:
        pts[-1][:3] = pts[0][:3]
    return {"id": "abcdef12", "name": "Test road", "distance_m": length_m, "loop": loop, "points": pts}


def make_event(data, **kw):
    body = {"name": "Test race", "route_id": data["id"], "start_at": NOW + 3600, "timing_points": [], **kw}
    ev, _ = Event.create(body, NOW, data)
    ev.id = "00000000abcd"
    return ev


def engine(data, real=(), seed=11, roster=(), **kw):
    ev = make_event(data, **kw)
    for p, cat in real:
        ev.add_entrant(p, cat, NOW)
    route = Route(out_and_back(data) if ev.out_and_back else data)
    return RaceEngine(ev, route, list(ev.entrants) + make_field(ev, list(roster), seed), seed)


def run(eng, dt=0.25, limit=30000):
    for _ in range(limit):
        if eng.done:
            break
        eng.tick(dt)
    assert eng.done
    return eng.results()


def rider(pid="me", ftp=250, weight=70.0, **kw):
    return RiderProfile(id=pid, name=pid.title(), weight_kg=weight, ftp_w=ftp, **kw)


def wkg(eng):
    return {r.e.id: r.e.wkg for r in eng.racers}


# ---------------------------------------------------------------------- starts --
def test_time_trial_start_order():
    data = road(3000)
    cats = [{"id": "A", "min_wkg": 4, "bots": 3, "start_offset_s": 0},
            {"id": "B", "min_wkg": 0, "max_wkg": 4, "bots": 3, "start_offset_s": 600}]
    eng = engine(data, real=[(rider("u1", 300, 70), "A"), (rider("u2", 200, 70), "B")],
                 format="tt", categories=cats, tt_interval_s=20)
    off = {f["id"]: f["start_offset_s"] for f in eng.field()}
    a = [r for r in eng.racers if r.e.category == "A"]
    assert off["u1"] == 0 and sorted(off[r.e.id] for r in a) == [0, 20, 40, 60]
    bots_a = sorted((r for r in a if r.bot), key=lambda r: off[r.e.id])
    assert [r.e.wkg for r in bots_a] == sorted(r.e.wkg for r in bots_a)          # weakest bot first
    assert off["u2"] == 600 and sorted(off[r.e.id] for r in eng.racers if r.e.category == "B") == [600, 620, 640, 660]
    assert eng.start_offset("u2") == 600 and eng.start_offset("nobody") is None
    # categories without their own offset follow each other down the ramp
    cats[1]["start_offset_s"] = 0
    eng = engine(data, format="tt", categories=cats, tt_interval_s=20)
    assert sorted(f["start_offset_s"] for f in eng.field()) == [0, 20, 40, 60, 80, 100]


def test_road_race_starts_by_category():
    cats = [{"id": "A", "min_wkg": 4, "bots": 2}, {"id": "B", "max_wkg": 4, "bots": 2, "start_offset_s": 120}]
    eng = engine(road(3000), categories=cats)
    assert {f["category"]: f["start_offset_s"] for f in eng.field()} == {"A": 0, "B": 120}
    eng.tick(0.5)
    states = {r.e.category: r.state for r in eng.racers}
    assert states == {"A": "racing", "B": "waiting"}
    assert all(r.dist == 0 for r in eng.racers if r.e.category == "B")


# ------------------------------------------------------------------ end to end --
def test_time_trial_on_a_sample_route():
    data = buffalo(14000)
    cats = [{"id": "O", "name": "Open", "min_wkg": 2.0, "max_wkg": 5.0, "bots": 12}]
    eng = engine(data, format="tt", categories=cats, timing_points="auto", tt_interval_s=30, seed=5)
    res = run(eng)
    rows = res["overall"]
    assert [r["state"] for r in rows] == ["finished"] * 12
    assert [r["pos"] for r in rows] == list(range(1, 13)) and rows[0]["gap_s"] == 0.0
    times = [r["time_s"] for r in rows]
    assert times == sorted(times) and all(r["gap_s"] == pytest.approx(r["time_s"] - times[0], abs=0.1) for r in rows)
    # stronger riders (W/kg) are faster on a hilly course: rank correlation, noise allowed
    w = wkg(eng)
    order = [w[r["id"]] for r in rows]
    pairs = [(i, j) for i in range(12) for j in range(i + 1, 12) if abs(order[i] - order[j]) > 0.4]
    assert sum(order[i] > order[j] for i, j in pairs) >= 0.9 * len(pairs)
    # no points in a time trial; timing points are splits with everyone's time
    assert res["points"] == {} and res["kom"] == {} and all(r["points"] == r["kom"] == 0 for r in rows)
    assert [tp["kind"] for tp in res["timing_points"]] == ["split", "split"]
    assert all(len(tp["crossings"]) == 12 for tp in res["timing_points"])
    assert all(r["avg_power"] > 100 and 1.5 < r["avg_wkg"] < 6 for r in rows)


def test_road_race_bunch_finishes_together_on_the_flat():
    cats = [{"id": "B", "min_wkg": 3.2, "max_wkg": 4.0, "bots": 12}]
    eng = engine(road(20000), categories=cats, seed=7)
    res = run(eng)
    times = sorted(r["time_s"] for r in res["overall"])
    together = [t for t in times if t - times[0] < 5.0]
    assert len(together) >= 8                                  # a bunch sprint
    assert 1400 < times[0] < 2200                              # 20 km at 33-50 km/h
    pts = {r["id"]: r["points"] for r in res["overall"]}
    first = res["by_category"]["B"]
    assert [pts[r["id"]] for r in first] == FINISH_POINTS[:12]
    assert res["points"]["B"][0] == {"pos": 1, "id": first[0]["id"], "name": first[0]["name"], "points": 25}
    assert any(r["draft"] == 0 for r in eng.rows())            # finished riders don't draft


def test_road_race_climb_splits_the_field_and_scores_kom():
    data = buffalo(14000)
    cats = [{"id": "O", "name": "Open", "min_wkg": 2.0, "max_wkg": 5.0, "bots": 12}]
    eng = engine(data, categories=cats, timing_points="auto", seed=3)
    tps = eng.event.timing_points
    assert [t.kind for t in tps] == ["sprint", "kom"] and tps[1].kom_category
    res = run(eng)
    times = [r["time_s"] for r in res["overall"]]
    assert times[-1] - times[0] > 120                          # the climb splits the field
    w = wkg(eng)
    top = [w[r["id"]] for r in res["overall"][:4]]
    assert sum(top) / 4 > sum(w.values()) / 12                 # climbers win
    kom = next(tp for tp in res["timing_points"] if tp["kind"] == "kom")
    table = KOM_POINTS[tps[1].kom_category]
    assert [c["points"] for c in kom["crossings"]][:len(table)] == table
    assert res["kom"]["O"][0]["kom"] == table[0]
    sprint = next(tp for tp in res["timing_points"] if tp["kind"] == "sprint")
    assert [c["points"] for c in sprint["crossings"]][:8] == SPRINT_POINTS
    finished = [r for r in res["overall"] if r["state"] == "finished"]
    assert len(finished) >= 8 and all(r["points"] == 0 for r in res["overall"] if r["state"] == "dnf" and
                                      r["id"] not in [c["id"] for c in sprint["crossings"][:8]])
    assert sum(r["points"] for r in res["overall"]) == sum(SPRINT_POINTS) + sum(FINISH_POINTS[:len(finished)])
    ranked = res["points"]["O"]
    assert [x["points"] for x in ranked] == sorted((x["points"] for x in ranked), reverse=True)


def test_same_seed_same_race():
    data = buffalo(9000)
    a = run(engine(data, seed=21, bots_per_category=3, timing_points="auto"))
    b = run(engine(data, seed=21, bots_per_category=3, timing_points="auto"))
    assert a == b
    c = run(engine(data, seed=22, bots_per_category=3, timing_points="auto"))
    assert [r["time_s"] for r in c["overall"]] != [r["time_s"] for r in a["overall"]]


def test_laps_and_out_and_back():
    loop = road(4000, ele=lambda d: 100 + 20 * (1 - abs(d - 2000) / 2000), loop=True)
    eng = engine(loop, laps=3, bots_per_category=1,
                 timing_points=[{"id": "line", "kind": "sprint", "distance_m": 1000, "laps": [2, 3]}])
    assert eng.distance == pytest.approx(12000, abs=1)
    seen = set()
    while not eng.done:
        eng.tick(0.5)
        seen |= {r["lap"] for r in eng.rows() if r["state"] == "racing"}
    assert seen == {1, 2, 3}
    res = eng.results()
    assert [(tp["lap"], tp["distance_m"]) for tp in res["timing_points"]] == [(2, 5000.0), (3, 9000.0)]
    assert all(r["state"] == "finished" and r["distance_m"] == pytest.approx(12000, abs=1) for r in res["overall"])
    oab = engine(road(3000), out_and_back=True, bots_per_category=1)
    assert oab.distance == pytest.approx(6000, abs=1)
    assert all(r["state"] == "finished" for r in run(oab)["overall"])


def test_hundred_riders_at_ten_hertz_is_cheap():
    data = buffalo()
    eng = engine(data, bots_per_category=25, timing_points="auto", out_and_back=True)
    assert len(eng.racers) == 100
    t = time.perf_counter()
    for _ in range(600):                     # one minute of racing at 10 Hz, with a leaderboard each 0.5 s
        eng.tick(0.1)
        if _ % 5 == 0:
            eng.rows()
    spent = time.perf_counter() - t
    assert spent < 20.0                      # a third of real time: under 1 s on a laptop, 9 s on a busy Intel Mac in CI
    assert sum(r["state"] == "racing" for r in eng.rows()) == 100


# ---------------------------------------------------------------- real riders --
def test_real_rider_races_and_finishes_with_an_interpolated_time():
    eng = engine(road(2000), real=[(rider(), None)], bots_per_category=0)
    me = eng._by_id["me"]
    eng.tick(0.25)
    row = eng.rows()[0]
    assert row["state"] == "waiting" and row["time_s"] is None
    assert eng.update_real("me", {"state": "riding", "distance": 5, "speed_kmh": 36, "power": 250})
    assert me.state == "racing"
    for i in range(1, 500):
        eng.tick(0.5)
        d = min(2010.0, 10.0 * eng.t)
        eng.update_real("me", {"state": "riding", "distance": d, "speed_kmh": 36, "power": 250})
        if me.state == "finished":
            break
    assert me.state == "finished" and me.time_s == pytest.approx(200.0, abs=0.6)
    eng.tick(0.25)
    assert eng.done and eng.results()["overall"][0]["avg_power"] == pytest.approx(250, abs=5)


def test_real_rider_claims_are_checked():
    eng = engine(road(50000), real=[(rider(), None)], bots_per_category=0)
    eng.tick(1.0)
    assert eng.update_real("me", {"state": "riding", "distance": 20, "speed_kmh": 30})
    eng.tick(1.0)
    eng.update_real("me", {"state": "riding", "distance": 49999, "speed_kmh": 300})      # teleport
    me = eng._by_id["me"]
    assert me.state == "racing" and me.rep_d <= 20 + 120 / 3.6 * 3.0 + 0.1
    assert me.v <= 120 / 3.6
    before = me.rep_d
    eng.tick(1.0)
    eng.update_real("me", {"state": "riding", "distance": 5})                            # backwards
    assert me.rep_d == before
    assert not eng.update_real("ghost", {"distance": 10})
    assert not eng.update_real("me", "nonsense")


def test_rider_not_heard_is_dnf_and_never_started_is_dns():
    eng = engine(road(50000), real=[(rider("a"), None), (rider("b"), None)], bots_per_category=0)
    eng.tick(1.0)
    eng.update_real("a", {"state": "riding", "distance": 10, "speed_kmh": 30})
    for _ in range(int(protocol.STALE_S) + 2):
        eng.tick(1.0)
    rows = {r["id"]: r for r in eng.rows()}
    assert rows["a"]["state"] == "dnf" and rows["a"]["distance"] > 10       # extrapolated meanwhile
    assert rows["b"]["state"] == "waiting"
    for _ in range(int(protocol.LATE_JOIN_S)):
        eng.tick(1.0)
    assert {r["id"]: r["state"] for r in eng.rows()}["b"] == "dns"
    assert eng.done and not eng.update_real("a", {"distance": 100})


def test_withdraw_and_late_entry():
    eng = engine(road(5000), real=[(rider("a"), None), (rider("b"), None)], format="tt",
                 bots_per_category=1, tt_interval_s=30)
    eng.withdraw("b")                                                       # before the start: DNS
    assert {r["id"]: r["state"] for r in eng.rows()}["b"] == "dns"
    for _ in range(100):
        eng.tick(1.0)
    eng.update_real("a", {"state": "riding", "distance": 100, "speed_kmh": 30})
    eng.withdraw("a")
    assert {r["id"]: r["state"] for r in eng.rows()}["a"] == "dnf"
    late = Entrant.from_profile(rider("c"), "C", NOW)
    off = eng.add_entrant(late)
    assert off >= eng.t + 30 and off > max(r.start for r in eng.racers if r.e.id != "c")
    assert eng.add_entrant(late) == off and eng.start_offset("c") == off
    road_eng = engine(road(5000), categories=[{"id": "X", "bots": 1, "start_offset_s": 60}])
    road_eng.tick(1.0)
    assert road_eng.add_entrant(Entrant.from_profile(rider("d"), "X", NOW)) == 60


def test_category_closes_after_its_first_finisher(monkeypatch):
    from simbici.race import engine as engine_mod
    monkeypatch.setattr(engine_mod, "CLOSE_AFTER_S", 30.0)
    eng = engine(road(3000), real=[(rider("slow", ftp=120), "D")], categories="default", bots_per_category=1)
    eng.tick(1.0)
    while not eng.done:
        eng.tick(1.0)
        if eng._by_id["slow"].state in ("waiting", "racing"):
            eng.update_real("slow", {"state": "riding", "distance": eng.t * 2, "speed_kmh": 7})
    st = {r.e.id: r.state for r in eng.racers}
    assert st["slow"] == "dnf" and list(st.values()).count("finished") == 4
    assert eng.results()["overall"][-1]["id"] == "slow"


def test_empty_race_closes_at_once():
    eng = engine(road(2000), bots_per_category=0)
    eng.tick(0.25)
    assert eng.done and eng.phase == "finished" and eng.rows() == []
    assert eng.results()["overall"] == []


# --------------------------------------------------------- drafting & ranking --
def test_drafting_behind_bots_only_in_road_races():
    for fmt, expect in (("road", True), ("tt", False)):
        eng = engine(road(20000), real=[(rider(), "B")], format=fmt, tt_interval_s=5,
                     categories=[{"id": "B", "bots": 1}])
        bot = next(r for r in eng.racers if r.bot)
        for _ in range(240):       # riding on the bot's wheel (a first report can't jump ahead)
            eng.tick(0.25)
            eng.update_real("me", {"state": "riding", "distance": max(0.0, bot.dist - 1.5), "speed_kmh": bot.v * 3.6})
        assert (eng.draft_for("me") > 0.2) is expect
        assert eng.draft_for("nobody") == 0.0


def test_rows_and_field_are_valid_on_the_wire():
    eng = engine(buffalo(6000), real=[(rider(), None)], bots_per_category=3, timing_points="auto")
    for _ in range(400):
        eng.tick(0.25)
        eng.update_real("me", {"state": "riding", "distance": eng.t * 8, "speed_kmh": 29, "power": 220})
    rows, field = eng.rows(), eng.field()
    assert [protocol.clean_tick_row(r) for r in rows] == rows
    assert [protocol.clean_field_entry(f) for f in field] == field
    assert [r["pos"] for r in rows] == list(range(1, 14))
    for cat in "ABCD":
        lb = eng.leaderboard(cat)
        assert [r["cat_pos"] for r in lb] == list(range(1, len(lb) + 1))
        racing = [r for r in lb if r["state"] == "racing"]
        assert [r["distance"] for r in racing] == sorted((r["distance"] for r in racing), reverse=True)
        if racing:
            assert racing[0]["gap_s"] == 0.0 and all(r["gap_s"] is not None and r["gap_s"] >= 0 for r in racing)
    assert eng.leaderboard() == rows
    res = eng.results()
    assert res["provisional"] is True and res["finished_at"] is None
    assert set(res["by_category"]) == {"A", "B", "C", "D"} and len(res["overall"]) == 13
    assert set(res["overall"][0]) == {"pos", "cat_pos", "id", "name", "category", "is_bot", "country", "state",
                                      "time_s", "gap_s", "distance_m", "avg_power", "avg_wkg", "points", "kom"}


def test_time_trial_gaps_compare_riders_at_the_same_distance():
    eng = engine(road(10000), format="tt", tt_interval_s=60, categories=[{"id": "X", "bots": 4}])
    for _ in range(int(400 / 0.25)):
        eng.tick(0.25)
    rows = [r for r in eng.rows() if r["state"] == "racing"]
    assert len(rows) == 4
    gaps = [r["gap_s"] for r in rows]
    assert gaps == sorted(gaps) and gaps[0] == 0.0


# --------------------------------------------------------------- review fixes --
def test_time_trial_closing_never_cuts_late_starters():
    # 60 riders 30 s apart: the last start ~30 min after the gun, long after the first finisher
    cats = [{"id": "O", "name": "Open", "min_wkg": 2.0, "max_wkg": 5.0, "bots": 60}]
    eng = engine(road(10000), format="tt", categories=cats, tt_interval_s=30, seed=4)
    res = run(eng, dt=1.0)
    assert [r["state"] for r in res["overall"]].count("finished") == 60


def test_time_trial_close_still_cuts_a_rider_who_stops(monkeypatch):
    from simbici.race import engine as engine_mod
    monkeypatch.setattr(engine_mod, "CLOSE_AFTER_S", 30.0)
    eng = engine(road(2000), real=[(rider("slow"), "O")], format="tt", tt_interval_s=10,
                 categories=[{"id": "O", "name": "Open", "bots": 2}])
    while not eng.done:
        eng.tick(1.0)
        if eng.t >= eng.start_offset("slow") and eng._by_id["slow"].state in ("waiting", "racing"):
            eng.update_real("slow", {"state": "riding", "distance": (eng.t - eng.start_offset("slow")) * 1.0,
                                     "speed_kmh": 3.6})
    win = min(r.time_s for r in eng.racers if r.state == "finished")
    assert eng._by_id["slow"].state == "dnf"
    assert eng.t <= max(r.start for r in eng.racers) + win + 30.0 + 1.0


def test_flooding_reports_does_not_buy_distance():
    eng = engine(road(40000), real=[(rider(ftp=250, weight=70.0), None)], bots_per_category=0)
    me = eng._by_id["me"]
    eng.tick(0.25)
    for _ in range(480):                     # 240 s, three lying reports in every 0.5 s
        eng.tick(0.5)
        for _ in range(3):
            eng.update_real("me", {"state": "riding", "distance": 1e6, "speed_kmh": 40, "power": 150})
    assert me.state == "racing"
    # 3 x FTP on a time-trial bike with full draft is ~85 km/h: nowhere near the 40 km
    assert me.rep_d < 240 * 24.0 + 70.0
    assert me.v <= 24.0 and me.power == 150


def test_honest_descent_speed_is_believed():
    # 2 km at -8%: a 75 kg rider coasts at ~70 km/h; their reports must not be clamped
    eng = engine(road(4000, ele=lambda d: 500 - 0.08 * min(d, 2000)), real=[(rider(ftp=200), None)],
                 bots_per_category=0)
    me = eng._by_id["me"]
    from simbici.physics import BikeModel
    bike, v, d, top = BikeModel(mass_kg=83.0), 0.0, 0.0, 0.0
    eng.tick(0.25)
    for _ in range(1000):
        eng.tick(0.5)
        for _ in range(10):
            v = bike.step(v, 200.0, -8.0 if d < 2000 else 0.0, 0.05)
            d += v * 0.05
        eng.update_real("me", {"state": "riding", "distance": d, "speed_kmh": v * 3.6, "power": 200})
        if me.state != "racing":
            break
        assert me.rep_d == pytest.approx(d, abs=0.2) and me.v == pytest.approx(v, abs=0.1)
        top = max(top, v)
    assert me.state == "finished" and top > 18


def test_points_follow_crossing_time_not_report_order():
    # the real rider is 3 m ahead of the bot on the line but their report arrives later
    eng = engine(road(1500), real=[(rider(ftp=300, weight=70.0), "B")], categories=[{"id": "B", "bots": 1}])
    bot = next(r for r in eng.racers if r.bot)
    me = eng._by_id["me"]
    while bot.state != "finished":
        eng.tick(0.25)
        if bot.state == "racing" and bot.dist < eng.distance - 20:
            eng.update_real("me", {"state": "riding", "distance": bot.dist + 3.0, "speed_kmh": bot.v * 3.6})
    assert bot.points == FINISH_POINTS[0]
    eng.tick(0.25)
    eng.update_real("me", {"state": "finished", "distance": eng.distance, "speed_kmh": bot.v * 3.6 if bot.v else 40})
    assert me.state == "finished" and me.start + me.time_s < bot.start + bot.time_s
    assert me.points == FINISH_POINTS[0] and bot.points == FINISH_POINTS[1]
    assert eng.results()["overall"][0]["id"] == "me"


def test_road_race_late_entrant_gets_time_to_start():
    eng = engine(road(50000), categories=[{"id": "X", "bots": 1}])
    while eng.t < protocol.LATE_JOIN_S - 5:
        eng.tick(1.0)
    assert eng.add_entrant(Entrant.from_profile(rider("late"), "X", NOW)) == 0
    for _ in range(30):                      # joining takes a while (route, feed, session)
        eng.tick(1.0)
    assert eng._by_id["late"].state == "waiting"
    assert eng.update_real("late", {"state": "riding", "distance": 5, "speed_kmh": 20})
    assert eng._by_id["late"].state == "racing"
    other = engine(road(50000), categories=[{"id": "X", "bots": 1}])
    other.tick(1.0)
    other.add_entrant(Entrant.from_profile(rider("late"), "X", NOW))
    while other.t < protocol.LATE_JOIN_S + 1:
        other.tick(1.0)
    assert other._by_id["late"].state == "dns"


def test_an_uphill_finish_is_timed_in_map_metres():
    """Their simbici stops at the line, so the crossing is worked out from their speed. That is
    road speed, along the slope: the last 10 m of map up 25 % are 10.3 m of road."""
    eng = engine(road(2000, ele=lambda d: 100 + 0.25 * d), real=[(rider(ftp=400), None)], bots_per_category=0)
    me, v = eng._by_id["me"], 2.0
    eng.tick(0.25)
    d = 0.0
    while me.state != "finished":
        eng.tick(10.0)
        before, d = d, min(2000.0, d + v / (1 + 0.25 ** 2) ** 0.5 * 10.0)
        last = me.rep_e
        eng.update_real("me", {"state": "riding", "distance": d, "speed_kmh": v * 3.6, "power": 400})
        assert eng.t < 3000
    assert me.rep_d == 2000 and 0 < 2000 - before < 20
    assert me.time_s == pytest.approx(last + (2000 - before) * (1 + 0.25 ** 2) ** 0.5 / v, abs=0.02)
