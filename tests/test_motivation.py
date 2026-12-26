"""Goals, achievements and unlockables (motivation.py): every rule on synthetic rides, the
retroactive first run, incremental updates, streaks with the rest-week token, goal progress,
the unlock map, the off switch and the look payload's backward compatibility."""
import asyncio
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

import simbici.server as server
from simbici import group, motivation
from simbici.look import DEFAULT_LOOK, clean_look
from simbici.motivation import (ACHIEVEMENTS, BY_ID, UNLOCKABLES, Motivation, clean_goals, enforce_look, evaluate,
                                 monday, period_progress, streak_walk)
from simbici.training import CURVE_DURATIONS, TrainingIndex

IX = {d: i for i, d in enumerate(CURVE_DURATIONS)}
TODAY = date(2026, 12, 12)   # a Saturday


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    return tmp_path


_n = [0]


def rec(day: date, hour: int = 10, **kw) -> dict:
    """A training-index record (what training.ride_record keeps of a ride)."""
    _n[0] += 1
    r = {"id": f"{day:%Y%m%d}-{hour:02d}{_n[0] % 60:02d}00", "date": day.isoformat(),
         "start": datetime(day.year, day.month, day.day, hour).timestamp(), "seconds": 3600, "distance_m": 30_000.0,
         "climbed_m": 300.0, "tss": 60.0, "weight_kg": 70.0, "curve": [None] * len(CURVE_DURATIONS),
         "route_id": "r1", "workout_id": None, "workout_done": False, "race": None, "pacers": None}
    r.update(kw)
    return r


def curve(**best) -> list:
    c = [None] * len(CURVE_DURATIONS)
    for k, v in best.items():
        c[IX[int(k[1:])]] = v
    return c


def earned(rides, goals=None, climbs=None, today=TODAY) -> dict:
    return evaluate(rides, goals or {"week": {}, "month": {}}, climbs or {}, today)["earned"]


# --------------------------------------------------------------- the rules --

def test_there_are_about_forty_achievements_with_unique_ids_and_tiers():
    assert 40 <= len(ACHIEVEMENTS) <= 60
    assert len(BY_ID) == len(ACHIEVEMENTS)
    assert {a.tier for a in ACHIEVEMENTS} == {"bronze", "silver", "gold"}
    assert all(a.name and a.desc for a in ACHIEVEMENTS)


def test_first_ride_and_ride_counts():
    d0 = TODAY - timedelta(days=60)
    rides = [rec(d0 + timedelta(days=i)) for i in range(10)]
    e = earned(rides)
    assert e["first-ride"] == {"date": rides[0]["date"], "ride": rides[0]["id"]}
    assert e["rides-10"]["ride"] == rides[9]["id"]
    assert "rides-50" not in e
    assert earned([]) == {}


def test_cumulative_distance_climbing_and_time_earned_by_the_ride_that_crosses():
    d0 = TODAY - timedelta(days=30)
    rides = [rec(d0 + timedelta(days=i), distance_m=40_000, climbed_m=400, seconds=4 * 3600) for i in range(3)]
    e = earned(rides)
    assert e["dist-100"]["ride"] == rides[2]["id"]          # 40 + 40 + 40 km: the third crosses 100
    assert e["climb-1k"]["ride"] == rides[2]["id"]
    assert e["hours-10"]["ride"] == rides[2]["id"]         # 12 h
    assert e["ride-3h"]["ride"] == rides[0]["id"]
    assert "dist-1000" not in e and "climb-10k" not in e and "ride-50k" not in e


def test_single_ride_milestones_and_everesting():
    e = earned([rec(TODAY, distance_m=205_000, climbed_m=8850, tss=400)])
    for k in ("ride-50k", "century", "ride-200k", "ride-climb-1000", "ride-climb-2500", "everesting", "epic-tss"):
        assert k in e, k
    assert "everesting" not in earned([rec(TODAY, climbed_m=8847)])


def test_famous_climbs_need_the_climb_ridden_to_the_top():
    climbs = {"ra": ("alpe-dhuez", 13_800.0), "v1": ("ventoux-bedoin", 21_000.0), "v2": ("ventoux-malaucene", 21_000.0),
              "v3": ("ventoux-sault", 26_000.0), "st": ("stelvio-bormio", 21_500.0)}
    d0 = TODAY - timedelta(days=10)
    half = rec(d0, route_id="ra", distance_m=7_000)
    assert "famous-climb" not in earned([half], climbs=climbs)
    rides = [rec(d0 + timedelta(days=i), route_id=rid, distance_m=climbs[rid][1]) for i, rid in enumerate(["ra", "v1", "v2", "v3", "st"])]
    e = earned(rides, climbs=climbs)
    assert e["famous-climb"]["ride"] == rides[0]["id"] and e["alpe-dhuez"]["ride"] == rides[0]["id"]
    assert e["ventoux"]["ride"] == rides[1]["id"] and e["ventoux-3"]["ride"] == rides[3]["id"]
    assert e["stelvio"]["ride"] == rides[4]["id"] and e["famous-climbs-5"]["ride"] == rides[4]["id"]
    # the same climb twice counts once
    assert "famous-climbs-5" not in earned([rec(d0, route_id="ra", distance_m=14_000) for _ in range(5)], climbs=climbs)


def test_power_milestones():
    e = earned([rec(TODAY, curve=curve(s5=1010, s1200=290), weight_kg=70)])   # 4.14 W/kg
    assert {"sprint-1000", "wkg20-3", "wkg20-4"} <= set(e) and "wkg20-5" not in e
    assert "wkg20-3" not in earned([rec(TODAY, curve=curve(s1200=290), weight_kg=None)])   # no weight: no W/kg
    assert "sprint-1000" not in earned([rec(TODAY, curve=curve(s5=999))])


def test_workouts_ftp_test_races_pacers_and_time_of_day():
    d = TODAY - timedelta(days=20)
    rides = [rec(d, workout_id="builtin-ramp-test", workout_done=True, hour=6),
             rec(d + timedelta(days=1), workout_id="x", workout_done=False, hour=22),
             rec(d + timedelta(days=2), race={"finished": True, "pos": 3, "of": 12}),
             rec(d + timedelta(days=3), race={"finished": False, "pos": 1, "of": 12}),       # DNF: no win
             rec(d + timedelta(days=4), race={"finished": True, "pos": 1, "of": 1}),         # alone: no win
             rec(d + timedelta(days=5), pacers={"n": 2, "beat": 0}),
             rec(d + timedelta(days=6), pacers={"n": 1, "beat": 1})]
    e = earned(rides)
    assert e["workout-1"]["ride"] == rides[0]["id"] and e["ftp-test"]["ride"] == rides[0]["id"]
    assert e["early-bird"]["ride"] == rides[0]["id"] and e["night-owl"]["ride"] == rides[1]["id"]
    assert e["race-1"]["ride"] == rides[2]["id"] and e["race-podium"]["ride"] == rides[2]["id"]
    assert "race-win" not in e
    assert e["pacer"]["ride"] == rides[5]["id"] and e["pacer-beat"]["ride"] == rides[6]["id"]
    assert "race-win" in earned([rec(d, race={"finished": True, "pos": 1, "of": 2})])
    assert "workouts-10" in earned([rec(d + timedelta(days=i), workout_done=True) for i in range(10)])


def test_every_achievement_is_earnable():
    """A synthetic rider who has done it all earns every achievement (so every unlockable is reachable)."""
    climbs = {f"c{i}": (cid, 10_000.0) for i, cid in enumerate(
        ["alpe-dhuez", "ventoux-bedoin", "ventoux-malaucene", "ventoux-sault", "stelvio-prato", "tourmalet-luz", "galibier-valloire",
         "telegraphe", "angliru", "mortirolo-mazzo", "zoncolan-ovaro", "giau-selva", "pordoi-arabba", "sa-calobra", "koppenberg"])}
    start = TODAY - timedelta(weeks=60)
    rides = []
    for i in range(260):     # 260 rides over 60 weeks
        d = start + timedelta(days=i * 420 // 260)
        rides.append(rec(d, hour=6 if i == 0 else 22 if i == 1 else 10, distance_m=160_000, climbed_m=400, seconds=6 * 3600,
                         route_id=f"c{i % 15}", workout_done=True, workout_id="builtin-ftp-test-20",
                         race={"finished": True, "pos": 1, "of": 5}, pacers={"n": 1, "beat": 1},
                         curve=curve(s5=1200, s1200=360), weight_kg=70))
    rides.append(rec(TODAY, distance_m=210_000, climbed_m=8900, seconds=10 * 3600, tss=500))
    # and every sample route of the collections
    stems = {y for a in ACHIEVEMENTS if a.kind == "routes" for x in a.among for y in (x if isinstance(x, tuple) else (x,))}
    for stem in sorted(stems):
        climbs[f"s-{stem}"] = (f"sample:{stem}", 10_000.0)
        rides.append(rec(TODAY, distance_m=10_000, route_id=f"s-{stem}"))
    goals = {"week": {"rides": 1}, "month": {"rides": 2}, "since": start.isoformat()}
    e = earned(sorted(rides, key=lambda r: r["date"]), goals, climbs)
    missing = [a.id for a in ACHIEVEMENTS if a.id not in e]
    assert missing == []


# --------------------------------------------------------------- streaks --

def test_streak_counts_weeks_and_forgives_one_rest_week_a_month():
    w = lambda d: monday(d).isoformat()
    first = date(2026, 9, 7)   # a Monday
    weeks = [first + timedelta(weeks=i) for i in range(12)]
    # weeks 0-3 met, week 4 (Oct 5) missed: September's... no, October's token covers it
    met = {w(d) for d in weeks} - {w(weeks[4])}
    s = streak_walk(met, first, weeks[-1] + timedelta(days=3))
    assert s["tokens"] == [w(weeks[4])] and s["current"] == 11 and s["best"] == 11
    # a second missed week in the same month (Oct 19) ends the streak
    met2 = met - {w(weeks[6])}
    s2 = streak_walk(met2, first, weeks[-1] + timedelta(days=3))
    assert s2["tokens"] == [w(weeks[4])] and s2["current"] == 5 and s2["best"] == 5
    # the current week, not met yet, doesn't break the streak; nothing to forgive before a first met week
    s3 = streak_walk({w(weeks[0]), w(weeks[1])}, first, weeks[2] + timedelta(days=2))
    assert s3["current"] == 2 and s3["tokens"] == []
    s4 = streak_walk({w(weeks[2])}, first, weeks[2])
    assert s4["current"] == 1 and s4["tokens"] == []
    assert s3["reached"][2] == w(weeks[1])


def test_riding_week_streak_achievement_uses_the_token():
    start = date(2026, 6, 1)    # a Monday
    rides = [rec(start + timedelta(weeks=i, days=2)) for i in range(13) if i != 5]   # one rest week (July)
    e = earned(rides, today=start + timedelta(weeks=13))
    assert "weeks-4" in e and "weeks-12" in e
    assert e["weeks-12"]["ride"] == rides[-1]["id"]          # 12 riding weeks + the rest week
    rides2 = [rec(start + timedelta(weeks=i, days=2)) for i in range(13) if i not in (5, 6)]   # two in July: broken
    assert "weeks-12" not in earned(rides2, today=start + timedelta(weeks=13))


# ------------------------------------------------------------------ goals --

def test_clean_goals():
    g = clean_goals({"week": {"distance_km": "150", "hours": -1, "evil": 5, "tss": 1e9}, "month": "x"})
    assert g == {"week": {"distance_km": 150.0, "tss": 5000.0}, "month": {}}
    assert clean_goals(None) == {"week": {}, "month": {}}


def test_goal_progress_week_is_monday_based_and_month_calendar():
    sun, mon = date(2026, 12, 6), date(2026, 12, 7)
    rides = [rec(sun, distance_m=50_000), rec(mon, distance_m=30_000, seconds=5400), rec(TODAY, distance_m=25_000),
             rec(date(2026, 11, 30), distance_m=10_000), rec(date(2026, 12, 1), distance_m=5_000)]
    wk = period_progress(rides, {"distance_km": 100, "hours": 2}, monday(TODAY), monday(TODAY) + timedelta(weeks=1))
    assert wk["start"] == "2026-12-07" and wk["end"] == "2026-12-13"
    items = {i["metric"]: i for i in wk["items"]}
    assert items["distance_km"]["value"] == 55.0 and items["distance_km"]["pct"] == 55
    assert items["hours"]["value"] == 2.5 and items["hours"]["pct"] == 100 and not wk["met"]
    mo = period_progress(rides, {"distance_km": 100}, date(2026, 12, 1), date(2027, 1, 1))
    assert mo["items"][0]["value"] == 110.0 and mo["met"]     # Dec 1..12; not Nov 30


def test_goal_achievements_and_streak_from_when_the_goal_was_set():
    start = date(2026, 10, 5)   # a Monday
    rides = [rec(start + timedelta(weeks=i, days=1), distance_m=60_000) for i in range(6)]
    goals = {"week": {"distance_km": 50}, "month": {"distance_km": 200}, "since": (start + timedelta(weeks=1, days=3)).isoformat()}
    ev = evaluate(rides, goals, {}, start + timedelta(weeks=6))
    e = ev["earned"]
    assert e["goal-week"]["ride"] == rides[1]["id"]          # the week the goal was set counts, earlier weeks don't
    assert e["goal-streak-4"]["ride"] == rides[4]["id"]
    assert e["goal-month"]["ride"] == rides[3]["id"]         # October counts whole: 4 x 60 km, the 4th crosses 200
    assert ev["goal_streak"]["current"] == 5
    assert "goal-week" not in earned(rides, {"week": {}, "month": {}})


# -------------------------------------------- the state: retroactive, incremental --

def save_ride(home: Path, day: date, hour=10, km=30.0, climbed=300, extra=None) -> str:
    aid = f"{day:%Y%m%d}-{hour:02d}0000"
    start = datetime(day.year, day.month, day.day, hour).timestamp()
    samples = [{"el": float(i), "power": 200} for i in range(120)]
    summary = {"id": aid, "route_id": "r1", "route_name": "Test road", "start": start, "distance_m": km * 1000,
               "elapsed_s": 3600, "moving_s": 3600, "avg_power": 200, "np": 200, "tss": 60, "ftp": 250, "weight_kg": 70,
               "climbed_m": climbed, **(extra or {})}
    d = home / "activities"
    d.mkdir(exist_ok=True)
    (d / f"{aid}.json").write_text(json.dumps({"summary": summary, "samples": samples}), encoding="utf-8")
    return aid


def test_retroactive_first_run_then_incremental(home):
    d0 = date.today() - timedelta(days=40)
    for i in range(4):
        save_ride(home, d0 + timedelta(days=i), km=40)
    m = Motivation()
    ev = m.update()
    assert {"first-ride", "dist-100"} <= set(m.data["earned"])
    assert ev["newly"] == []                                  # retroactive: no flood
    assert m.data["intro"] == len(m.data["earned"]) and all(v.get("retro") for v in m.data["earned"].values())
    first = dict(m.data["earned"]["first-ride"])
    # a new ride: only what it earns is new
    aid = save_ride(home, date.today(), km=60)
    m2 = Motivation()
    ev2 = m2.update()
    assert set(ev2["newly"]) == {"ride-50k"} and m2.data["earned"]["ride-50k"]["ride"] == aid
    assert m2.data["earned"]["first-ride"] == first and "retro" not in m2.data["earned"]["ride-50k"]
    assert Motivation().update()["newly"] == []               # nothing new the second time
    # deleting a ride keeps what was earned (with its date)
    (home / "activities" / f"{aid}.json").unlink()
    m3 = Motivation()
    m3.update()
    assert "ride-50k" in m3.data["earned"]
    # rebuilt from the rides when missing (the goals can't be)
    (home / "motivation.json").unlink()
    m4 = Motivation()
    m4.update()
    assert {"first-ride", "dist-100"} <= set(m4.data["earned"]) and "ride-50k" not in m4.data["earned"]


def test_first_run_from_a_ride_summary_reports_that_ride_as_new(home):
    save_ride(home, date.today() - timedelta(days=2), km=20)
    aid = save_ride(home, date.today(), km=55)
    m = Motivation()
    ev = m.update(current=aid)
    assert set(ev["newly"]) == {"ride-50k"} and m.data["intro"] == 1          # first-ride came from the earlier ride
    assert "retro" not in m.data["earned"]["ride-50k"] and m.data["earned"]["first-ride"]["retro"]


def test_index_records_carry_what_achievements_need(home):
    w = {"segments": [{"kind": "steady", "duration": 100, "start": 0.5, "end": 0.5}]}
    aid = save_ride(home, date.today(), extra={"race": {"pos": 2, "of": 9, "time_s": 1234.5, "event_id": "e"},
                                              "pacers": [{"id": "p", "vs_s": -3.0}, {"id": "q", "vs_s": 5}]})
    p = home / "activities" / f"{aid}.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["workout"], doc["intervals"] = w, [{"duration_s": 95}]
    p.write_text(json.dumps(doc), encoding="utf-8")
    (r,) = TrainingIndex().update()
    assert r["route_id"] == "r1" and r["workout_done"] is True
    assert r["race"] == {"finished": True, "pos": 2, "of": 9} and r["pacers"] == {"n": 2, "beat": 1}


def test_live_thresholds_for_the_in_ride_toast():
    rides = [rec(TODAY - timedelta(days=1), distance_m=70_000)]
    ev = evaluate(rides, {"week": {}, "month": {}}, {}, TODAY)
    live = {x["id"]: x for x in motivation.live_thresholds(ev, set(ev["earned"]))}
    assert live["dist-100"] == {"id": "dist-100", "name": "First 100 km", "tier": "bronze", "field": "distance", "at": 30_000}
    assert live["century"]["at"] == 100_000 and "ride-50k" not in live      # single-ride: from the ride's own start; earned: gone
    assert "first-ride" not in live


# ------------------------------------------------------------- unlockables --

ORIGINAL = {"jersey.pattern": {"plain", "sash", "hoops", "chevron", "panels", "gradient"},
            "bike.wheels": {"shallow", "deep", "disc"}}


def test_unlockables_map_to_real_achievements_and_never_lock_existing_looks():
    for key, items in UNLOCKABLES.items():
        for value, aid in items.items():
            assert aid in BY_ID, (key, value)
            assert value not in ORIGINAL.get(key, set()), f"{key}={value} existed before: it must stay free"
    assert "" not in UNLOCKABLES["badge"] and "classic" not in UNLOCKABLES["helmet.design"] and "gloss" not in UNLOCKABLES["bike.finish"]
    # every unlockable value is a valid look value
    for key, items in UNLOCKABLES.items():
        for value in items:
            look = json.loads(json.dumps(DEFAULT_LOOK))
            motivation._set(look, key, value)
            assert motivation._get(clean_look(look), key) == value, (key, value)


def test_enforce_look():
    old = clean_look({"jersey": {"pattern": "hoops"}})
    want = clean_look({"jersey": {"pattern": "polka"}, "helmet": {"design": "gold"}, "bike": {"finish": "chrome", "wheels": "ultradeep"},
                       "badge": "everest"})
    got = enforce_look(want, old, set())
    assert got["jersey"]["pattern"] == "hoops" and "design" not in got["helmet"] and "finish" not in got["bike"]
    assert got["bike"]["wheels"] == "deep" and "badge" not in got
    got = enforce_look(want, old, {"climb-10k", "everesting", "dist-5000"})
    assert got["jersey"]["pattern"] == "polka" and got["badge"] == "everest" and got["bike"]["finish"] == "chrome"
    assert "design" not in got["helmet"]
    # what the rider already wears stays, even if it would be locked now
    assert enforce_look(want, want, set()) == want
    # existing choices are never locked
    free = clean_look({"jersey": {"pattern": "chevron"}, "bike": {"wheels": "disc"}})
    assert enforce_look(free, DEFAULT_LOOK, set()) == free


def test_look_extras_are_optional_and_backward_compatible():
    plain = clean_look({})
    assert plain == DEFAULT_LOOK and "badge" not in plain and "design" not in plain["helmet"]
    fancy = clean_look({"badge": "everest", "helmet": {"design": "dots"}, "bike": {"finish": "pearl"}})
    # what an older simbici does with it: drop the keys it doesn't know (simulated) -> a valid plain look
    old_view = {k: v for k, v in fancy.items() if k in DEFAULT_LOOK}
    old_view["helmet"] = {k: v for k, v in fancy["helmet"].items() if k in DEFAULT_LOOK["helmet"]}
    old_view["bike"] = {k: v for k, v in fancy["bike"].items() if k in DEFAULT_LOOK["bike"]}
    assert old_view == DEFAULT_LOOK
    # bad extras are dropped, the payload grows by a few bytes only
    assert clean_look({"badge": "<script>", "helmet": {"design": "x"}}) == DEFAULT_LOOK
    assert len(json.dumps(fancy)) - len(json.dumps(plain)) < 70
    # through the group-ride validator the badge survives
    r = group.clean({"id": "abc", "name": "Ana", "look": fancy})
    assert r["look"]["badge"] == "everest"


# ------------------------------------------------------------------- HTTP --

async def _client():
    c = TestClient(TestServer(server.make_app(sim=True)))
    await c.start_server()
    return c


def test_http_goals_ride_view_and_look_locks(home):
    d0 = date.today() - timedelta(days=3)
    save_ride(home, d0, km=40)
    aid = save_ride(home, date.today(), km=105, hour=11)

    async def go():
        c = await _client()
        try:
            v = await (await c.get("/api/motivation")).json()
            assert v["intro"] == v["earned_count"] > 0 and v["intro"] == sum(1 for a in v["achievements"] if a["earned"]) and v["total"] == len(ACHIEVEMENTS)
            assert any(u["value"] == "polka" and not u["unlocked"] for u in v["unlocks"])
            assert any(u["value"] == "checker" and u["unlocked"] for u in v["unlocks"])      # century
            assert (await c.post("/api/motivation/seen")).status == 200
            v = await (await c.put("/api/motivation/goals", json={"week": {"distance_km": 100}})).json()
            assert v["intro"] is None and v["goals"]["week"] == {"distance_km": 100.0}
            assert v["progress"]["week"]["items"][0]["metric"] == "distance_km"
            r = await (await c.get(f"/api/motivation/ride/{aid}")).json()
            assert "century" in {a["id"] for a in r["earned"]} and any(u["value"] == "checker" for u in r["unlocked"])
            # the look: an unlocked item is taken on, a locked one isn't
            s = await (await c.put("/api/settings", json={"look": {"helmet": {"design": "checker"}, "jersey": {"pattern": "polka"}}})).json()
            assert s["look"]["helmet"]["design"] == "checker" and s["look"]["jersey"]["pattern"] == "panels"
        finally:
            await c.close()
    asyncio.run(go())
    assert (home / "motivation.json").exists()


def test_off_switch(home):
    save_ride(home, date.today(), km=120)
    (home / "settings.json").write_text(json.dumps({"motivation_enabled": False}), encoding="utf-8")

    async def go():
        c = await _client()
        try:
            assert (await (await c.get("/api/settings")).json())["motivation_enabled"] is False
            for method, url in (("get", "/api/motivation"), ("put", "/api/motivation/goals"), ("post", "/api/motivation/seen"),
                                ("get", "/api/motivation/ride/20261212-100000")):
                r = await getattr(c, method)(url, **({"json": {}} if method == "put" else {}))
                assert r.status == 404, url
        finally:
            await c.close()
    asyncio.run(go())
    assert not (home / "motivation.json").exists() and not (home / "training").exists()


def test_on_by_default(home):
    from simbici.config import Settings
    assert Settings().motivation_enabled is True


def test_collections_of_sample_routes():
    from simbici.motivation import evaluate
    climbs = {"m1": ("sample:mallorca-x", 1), "sc": ("sample:sa-calobra", 10_000.0), "cf": ("sample:cap-de-formentor", 20_000.0),
              "dn": ("sample:mt-diablo-south", 18_000.0)}
    half = [rec(TODAY, distance_m=12_000, route_id="cf"), rec(TODAY, distance_m=10_000, route_id="sc")]
    ev = evaluate(half, {}, climbs, TODAY)
    assert ev["progress"]["col-mallorca"] == [1, 2] and "col-mallorca" not in ev["earned"]   # Formentor not finished
    assert "famous-climb" not in ev["earned"]                    # samples aren't the famous-climb library
    ev = evaluate(half + [rec(TODAY, distance_m=19_500, route_id="cf"), rec(TODAY, distance_m=18_000, route_id="dn")], {}, climbs, TODAY)
    assert "col-mallorca" in ev["earned"]
    assert ev["progress"]["col-bay-area"] == [1, 6]              # either Diablo gate counts


def test_sample_routes_are_known_by_name(tmp_path):
    from simbici.motivation import climb_routes
    (tmp_path / "abc.json").write_text(json.dumps({"id": "abc", "name": "Sa Calobra from the port to Coll dels Reis",
                                                   "distance_m": 10200.5, "points": []}, separators=(",", ":")), encoding="utf-8")
    (tmp_path / "def.json").write_text(json.dumps({"id": "def", "name": "My commute", "distance_m": 5000, "points": []}, separators=(",", ":")), encoding="utf-8")
    assert climb_routes(tmp_path) == {"abc": ("sample:sa-calobra", 10200.5)}
