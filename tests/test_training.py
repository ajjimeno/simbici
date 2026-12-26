"""Training & progress: power curve, FTP estimates, CTL/ATL/TSB, the ride index, plans and
their adaptation, and the off switch."""
import asyncio
import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

import simbici.server as server
from simbici import plans, training
from simbici.config import Settings
from simbici.training import CURVE_DURATIONS, best_efforts, cp_fit, estimate_ftp, per_second, pmc, power_curve
from simbici.workout import WorkoutStore

ROOT = Path(__file__).parent.parent
IX = {d: i for i, d in enumerate(CURVE_DURATIONS)}
TODAY = date(2026, 12, 12)   # a Saturday


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    return tmp_path


def save_ride(home: Path, day: date, powers, ftp=250, weight=70.0, workout_id=None, hour=8, extra=None):
    """A saved activity the way session.py writes it (1 Hz samples, a summary)."""
    aid = f"{day:%Y%m%d}-{hour:02d}0000"
    start = datetime(day.year, day.month, day.day, hour).timestamp()
    avg = sum(powers) / len(powers)
    samples = [{"t": start + i, "el": float(i), "power": p, "hr": 140, "cadence": 90, "speed": 9.0, "dist": i * 9.0,
                "ele": 100.0, "grade": 0.0, "gear": 12, "lat": 0, "lon": 0, "target": None, "seg": -1}
               for i, p in enumerate(powers)]
    summary = {"id": aid, "route_name": "Test road", "start": start, "distance_m": len(powers) * 9.0,
               "elapsed_s": len(powers), "moving_s": len(powers), "avg_power": round(avg), "np": round(avg),
               "tss": round(len(powers) * avg * (avg / ftp) / (ftp * 3600) * 100), "ftp": ftp, "weight_kg": weight,
               "climbed_m": 50, "workout_id": workout_id, "workout": None, **(extra or {})}
    d = home / "activities"
    d.mkdir(exist_ok=True)
    (d / f"{aid}.json").write_text(json.dumps({"summary": summary, "samples": samples}), encoding="utf-8")
    return aid


# ------------------------------------------------------------ power curve --

def test_best_efforts_on_known_arrays():
    p = [100] * 10 + [300] * 5 + [100] * 10
    b = best_efforts(p, [1, 5, 10, 25, 26])
    assert b == [300, 300, 200, 140, None]
    # a ramp: the best d seconds are the last d
    ramp = list(range(1, 101))
    for d, v in zip([1, 2, 10, 100], best_efforts(ramp, [1, 2, 10, 100])):
        assert v == pytest.approx(sum(ramp[-d:]) / d)
    assert best_efforts([], [1]) == [None]


def test_per_second_resamples_uneven_samples():
    # samples every 1.25 s of riding time: 5 samples span 0..5 s -> 6 values at 1 Hz
    s = [{"el": i * 1.25, "power": 100 + i} for i in range(5)]
    assert per_second(s) == [100, 100, 101, 102, 103, 104]
    assert per_second([{"power": 5}, {"power": 6}]) == [5, 6]     # old rides without el


def test_power_curve_all_time_recent_and_wkg():
    rides = [
        {"id": "a", "date": "2026-01-01", "weight_kg": 80, "curve": [500] + [300] * (len(CURVE_DURATIONS) - 1)},
        {"id": "b", "date": "2026-12-01", "weight_kg": 60, "curve": [400] + [280] * (len(CURVE_DURATIONS) - 1)},
    ]
    allc = power_curve(rides)
    assert allc[0]["w"] == 500 and allc[0]["id"] == "a"
    assert allc[0]["wkg"] == pytest.approx(400 / 60, abs=0.01) and allc[0]["wkg_id"] == "b"   # 6.67 > 6.25
    recent = power_curve(rides, since=date(2026, 11, 1))
    assert recent[0]["w"] == 400 and recent[0]["id"] == "b"


# --------------------------------------------------------------------- FTP --

def curve_for(cp, wp, ftp_like=None):
    """A best-efforts row from the critical power model P = CP + W'/t."""
    return [round(cp + wp / d, 1) for d in CURVE_DURATIONS]


def test_cp_fit_recovers_the_model():
    pts = [(d, 250 + 20000 / d) for d in training.CP_DURATIONS]
    cp, wp, r2 = cp_fit(pts)
    assert cp == pytest.approx(250, abs=0.01) and wp == pytest.approx(20000, abs=1) and r2 == pytest.approx(1)
    assert cp_fit(pts[:2]) is None


def test_ftp_estimate_from_hard_efforts():
    rides = [{"id": "r1", "date": "2026-12-01", "name": "Hill", "curve": curve_for(270, 18000)}]
    est = estimate_ftp(rides, 250, TODAY)
    by = {m["method"]: m for m in est["methods"]}
    b20 = 270 + 18000 / 1200
    assert by["20min"]["ftp"] == round(b20 * 0.95) and by["20min"]["rides"][0]["id"] == "r1"
    assert by["cp"]["ftp"] == 270 and by["cp"]["w_prime_kj"] == 18.0
    assert est["suggested"]["method"] == "20min" and est["suggested"]["ftp"] == round(b20 * 0.95)


def test_ftp_estimate_ignores_easy_rides_and_never_lowers_from_ordinary_rides():
    # an endurance ride: nothing near FTP
    easy = [{"id": "e", "date": "2026-12-01", "curve": [200] * len(CURVE_DURATIONS)}]
    est = estimate_ftp(easy, 250, TODAY)
    assert est["methods"] == [] and est["suggested"] is None
    # an ERG sweet-spot workout: 20 min at 90 % FTP; 95 % of it would be lower: not suggested
    ss = [{"id": "s", "date": "2026-12-01", "curve": [240] * IX[1200] + [225] * (len(CURVE_DURATIONS) - IX[1200])}]
    est = estimate_ftp(ss, 250, TODAY)
    assert est["methods"][0]["method"] == "20min" and est["methods"][0]["ftp"] < 250 and est["suggested"] is None
    # outside the 6-week window: ignored
    old = [{"id": "o", "date": "2026-09-01", "curve": curve_for(300, 20000)}]
    assert estimate_ftp(old, 250, TODAY)["methods"] == []
    # a 1 % change isn't worth asking about
    near = [{"id": "n", "date": "2026-12-01", "curve": [270] * len(CURVE_DURATIONS)}]
    near[0]["curve"][IX[1200]] = round(252 / 0.95, 1)
    assert estimate_ftp(near, 250, TODAY)["suggested"] is None


def test_a_test_workout_may_lower_ftp():
    curve = [300] * len(CURVE_DURATIONS)
    curve[IX[60]] = 300           # ramp test: 75 % of the best minute = 225
    rides = [{"id": "t", "date": "2026-12-10", "workout_id": "builtin-ramp-test", "curve": curve}]
    est = estimate_ftp(rides, 250, TODAY)
    assert est["suggested"]["method"] == "test" and est["suggested"]["ftp"] == 225


# ------------------------------------------------------------- CTL/ATL/TSB --

def test_pmc_matches_the_reference_recurrence():
    start = date(2026, 1, 1)
    rides = [{"date": "2026-01-01", "tss": 100}]
    rows = pmc(rides, start + timedelta(days=30))
    assert rows[0]["ctl"] == pytest.approx(100 / 42, abs=0.05) and rows[0]["atl"] == pytest.approx(100 / 7, abs=0.05)
    assert rows[0]["tsb"] == 0                      # form going into the first day
    for n in (1, 10, 30):                            # closed form of the decay after one ride
        assert rows[n]["ctl"] == pytest.approx(100 / 42 * (41 / 42) ** n, abs=0.05)
        assert rows[n]["atl"] == pytest.approx(100 / 7 * (6 / 7) ** n, abs=0.05)
    assert rows[1]["tsb"] == pytest.approx(100 / 42 - 100 / 7, abs=0.05)
    # constant load: CTL approaches it with time constant 42 days; ATL much faster
    daily = [{"date": (start + timedelta(days=i)).isoformat(), "tss": 60} for i in range(200)]
    rows = pmc(daily, start + timedelta(days=199))
    assert rows[-1]["ctl"] == pytest.approx(60 * (1 - (41 / 42) ** 200), abs=0.05)
    assert rows[-1]["atl"] == pytest.approx(60, abs=0.05)
    # two rides on one day add up
    assert pmc([{"date": "2026-01-01", "tss": 50}, {"date": "2026-01-01", "tss": 50}], start)[0]["tss"] == 100


def test_weekly_totals():
    rides = [{"date": "2026-12-07", "seconds": 3600, "distance_m": 30000, "tss": 60, "climbed_m": 300},   # Monday
             {"date": "2026-12-12", "seconds": 1800, "distance_m": 15000, "tss": 40, "climbed_m": 100},
             {"date": "2026-12-06", "seconds": 600, "distance_m": 1000, "tss": 5, "climbed_m": 0}]       # the week before
    w = training.weekly_totals(rides, TODAY, weeks=2)
    assert [x["week"] for x in w] == ["2026-11-30", "2026-12-07"]
    assert w[1] == {"week": "2026-12-07", "rides": 2, "seconds": 5400, "distance_m": 45000, "tss": 100, "climbed_m": 400,
                    "power_zones": [], "hr_zones": []}
    assert w[0]["rides"] == 1


# --------------------------------------------------------------- the index --

def test_index_is_incremental_and_rebuilt_when_missing(home):
    a = save_ride(home, date(2026, 12, 1), [200] * 1300)
    idx = training.TrainingIndex()
    rides = idx.update()
    assert [r["id"] for r in rides] == [a] and idx.stats == {"read": 1, "dropped": 0, "rebuilt": True}
    assert rides[0]["curve"][IX[1200]] == 200 and rides[0]["curve"][IX[1800]] is None
    path = home / "training" / "index.json"
    assert path.exists()
    # nothing new: nothing read
    idx = training.TrainingIndex()
    idx.update()
    assert idx.stats == {"read": 0, "dropped": 0, "rebuilt": False}
    # a new ride is read, a deleted one dropped
    b = save_ride(home, date(2026, 12, 2), [300] * 100)
    (home / "activities" / f"{a}.json").unlink()
    idx = training.TrainingIndex()
    assert [r["id"] for r in idx.update()] == [b] and idx.stats["read"] == 1 and idx.stats["dropped"] == 1
    # corrupt or missing: rebuilt from the activities
    path.write_text("{nonsense", encoding="utf-8")
    idx = training.TrainingIndex()
    assert [r["id"] for r in idx.update()] == [b] and idx.stats["rebuilt"]
    path.unlink()
    idx = training.TrainingIndex()
    assert [r["id"] for r in idx.update()] == [b] and idx.stats["rebuilt"] and path.exists()
    # a ride rewritten (e.g. race results added later) is read again
    p = home / "activities" / f"{b}.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["summary"]["tss"] = 99
    p.write_text(json.dumps(doc), encoding="utf-8")
    idx = training.TrainingIndex()
    assert idx.update()[0]["tss"] == 99 and idx.stats["read"] == 1


def test_index_is_fast_on_hundreds_of_rides(home):
    import random
    rnd = random.Random(1)
    for i in range(300):
        day = date(2026, 1, 1) + timedelta(days=i)
        save_ride(home, day, [rnd.randint(100, 350) for _ in range(3600)])
    t0 = time.perf_counter()
    training.TrainingIndex().update()
    first = time.perf_counter() - t0
    t0 = time.perf_counter()
    out = training.progress(Settings(ftp_w=250), TODAY)
    again = time.perf_counter() - t0
    assert out["rides"] == 300 and out["index"]["read"] == 0
    assert again < 1.0, f"cached progress took {again:.2f}s"
    assert first < 60


# ------------------------------------------------------------------ plans --

@pytest.fixture
def store(tmp_path):
    d = tmp_path / "workouts"
    d.mkdir()
    return plans.Memo(WorkoutStore(d))


def test_every_template_resolves_for_every_week_size(store):
    for tid in plans.TEMPLATES:
        for n in range(2, 7):
            weeks = len(plans.TEMPLATES[tid]["weeks"])
            event = TODAY + timedelta(weeks=weeks, days=-1) if plans.TEMPLATES[tid].get("event") else None
            p = plans.create(tid, n, TODAY, 250, event)
            on_event = 1 if event and n == 6 else 0        # (6 a week uses the week's last day: the event's)
            assert len(p["entries"]) == weeks * n - on_event
            for e in p["entries"]:
                w = plans.resolve(p, e, store)
                assert w["segments"] and w["duration_s"] > 0 and w["id"] == f"plan-{p['id']}-{e['id']}"
                if "ref" in e["spec"]:   # every library workout a plan names exists
                    assert w["name"] == store.get(e["spec"]["ref"])["name"]


def test_plan_schedule(store):
    p = plans.create("ftp6", 3, TODAY, 250)
    wk1 = [e for e in p["entries"] if e["week"] == 1]
    assert [e["date"] for e in wk1] == ["2026-12-12", "2026-12-14", "2026-12-16"]
    assert [e["hard"] for e in wk1] == [True, False, True]       # hard days apart
    assert p["entries"][-1]["date"] == (TODAY + timedelta(weeks=5, days=4)).isoformat()
    assert plans.view(p, TODAY, store)["today_workout"]["name"] == "Sweet spot 3x10"
    with pytest.raises(ValueError):
        plans.create("ftp6", 7, TODAY, 250)
    with pytest.raises(ValueError):
        plans.create("nope", 3, TODAY, 250)


def test_event_plan_ends_on_the_day(store):
    death_ride = date(2027, 7, 10)
    p = plans.create("mountain12", 4, TODAY, 240, death_ride, "Death Ride")
    assert p["event"] == {"date": "2027-07-10", "name": "Death Ride"}
    assert p["start"] == "2027-04-18" and len(p["weeks"]) == 12             # 12 weeks before, ending on the day
    assert max(e["date"] for e in p["entries"]) < "2027-07-10"             # nothing on the day itself
    assert plans.view(p, TODAY, store)["today_workout"] is None             # it hasn't started yet
    first = plans.resolve(p, p["entries"][0], store)
    assert first["name"] == "Long ride 2 h: 2x30 min climbs" and abs(first["duration_s"] - 7200) < 61
    longest = max(plans.resolve(p, e, store)["duration_s"] for e in p["entries"])
    assert abs(longest - 5 * 3600) < 61
    # five weeks to go: the last five weeks of the plan, from (about) today
    late = plans.create("mountain12", 4, date(2027, 6, 3), 240, death_ride)
    assert [w["kind"] for w in late["weeks"]] == ["Recovery", "Peak", "Peak", "Taper", "Event"]
    assert date(2027, 6, 3) <= date.fromisoformat(late["start"]) <= date(2027, 6, 9)
    assert late["log"][-1]["code"] == "event_late"
    with pytest.raises(ValueError):
        plans.create("mountain12", 4, TODAY, 240)                           # needs the date
    with pytest.raises(ValueError):
        plans.create("mountain12", 4, death_ride - timedelta(days=3), 240, death_ride)   # under a week


def test_event_plan_does_not_repeat_missed_weeks(store):
    p = plans.create("mountain12", 3, TODAY, 240, TODAY + timedelta(weeks=12, days=-1))
    plans.refresh(p, [], TODAY + timedelta(days=15), store)                 # two weeks, nothing ridden
    assert p["repeats"] == 0 and len(p["weeks"]) == 12
    assert p["entries"][-1]["date"] < p["event"]["date"]


def ride(day, wid=None, tss=60.0, aid=None):
    return {"id": aid or f"{day.replace('-', '')}-080000", "date": day, "workout_id": wid, "tss": tss}


def test_refresh_marks_done_by_workout_id_substitute_and_missed(store):
    p = plans.create("ftp6", 3, TODAY, 250)
    e1, e2, e3 = [e for e in p["entries"] if e["week"] == 1]
    rides = [ride(e1["date"], plans.workout_id(p, e1)),
             ride(e2["date"], tss=200)]                           # a different ride, big enough
    plans.refresh(p, rides, date(2026, 12, 17), store)
    assert (e1["status"], e1["done_with"]) == ("done", "plan")
    assert (e2["status"], e2["done_with"]) == ("done", "other ride")
    assert e3["status"] == "missed"
    # a small ride doesn't count for a session
    p = plans.create("ftp6", 3, TODAY, 250)
    plans.refresh(p, [ride("2026-12-12", tss=5)], date(2026, 12, 13), store)
    assert p["entries"][0]["status"] == "missed"


def test_a_mostly_missed_week_is_repeated(store):
    p = plans.create("ftp6", 4, TODAY, 250)
    wk1 = [e for e in p["entries"] if e["week"] == 1]
    old_week2 = [e["date"] for e in p["entries"] if e["week"] == 2]
    rides = [ride(wk1[0]["date"], plans.workout_id(p, wk1[0]))]  # 1 of 4 done
    day8 = TODAY + timedelta(days=7)
    plans.refresh(p, rides, day8, store)
    assert p["repeats"] == 1 and len(p["weeks"]) == 7
    rep = [e for e in p["entries"] if e["week"] == 2]
    assert [e["spec"] for e in rep] == [e["spec"] for e in wk1]
    assert all(e["status"] == "planned" for e in rep)
    assert rep[0]["date"] == day8.isoformat()
    # the old week 2 is now week 3, a week later
    assert [e["date"] for e in p["entries"] if e["week"] == 3] == [
        (date.fromisoformat(d) + timedelta(days=7)).isoformat() for d in old_week2]
    assert "repeating" in p["log"][-1]["text"]
    # a week done well is not repeated
    p = plans.create("ftp6", 2, TODAY, 250)
    wk1 = [e for e in p["entries"] if e["week"] == 1]
    plans.refresh(p, [ride(e["date"], plans.workout_id(p, e), aid=e["id"]) for e in wk1], day8, store)
    assert p["repeats"] == 0 and len(p["weeks"]) == 6


def test_repeat_when_the_app_was_closed_for_days(store):
    p = plans.create("base8", 2, TODAY, 250)
    later = TODAY + timedelta(days=10)          # nobody opened the plan for 10 days
    plans.refresh(p, [], later, store)
    rep = [e for e in p["entries"] if e["week"] == 2]
    assert rep[0]["date"] == later.isoformat() and all(e["status"] == "planned" for e in rep)


def test_feedback_adjusts_intensity_and_swaps_after_two_hard(store):
    p = plans.create("ftp6", 3, TODAY, 250)
    e = p["entries"]
    rides = [ride(e[0]["date"], plans.workout_id(p, e[0]), aid="a0"), ride(e[1]["date"], plans.workout_id(p, e[1]), aid="a1")]
    plans.refresh(p, rides, date.fromisoformat(e[1]["date"]), store)
    before = plans.resolve(p, e[2], store)
    plans.feedback(p, "a0", "easy", TODAY)
    assert p["scale"] == 1.03
    after = plans.resolve(p, e[2], store)
    hi = lambda w: max(s["start"] for s in w["segments"])     # noqa: E731
    assert hi(after) == pytest.approx(hi(before) * 1.03, abs=0.002)
    lo = lambda w: min(s["start"] for s in w["segments"])     # noqa: E731
    assert lo(after) == lo(before)                            # warm-ups stay easy
    plans.feedback(p, "a0", "hard", TODAY)
    plans.feedback(p, "a1", "hard", TODAY)
    assert p["scale"] == pytest.approx(0.97)
    swapped = [x for x in p["entries"] if x["swapped"]]
    assert len(swapped) == 1 and swapped[0]["hard"] and swapped[0]["status"] == "planned"
    assert "easier swap" in plans.resolve(p, swapped[0], store)["name"]
    # bounded
    for _ in range(20):
        plans.feedback(p, "a1", "hard", TODAY)
    assert p["scale"] == plans.SCALE_MIN
    with pytest.raises(ValueError):
        plans.feedback(p, "a1", "meh", TODAY)
    assert plans.feedback(p, "not-a-plan-ride", "easy", TODAY) is None


def test_ftp_change_folds_in_intensity(store):
    p = plans.create("ftp6", 3, TODAY, 250)
    p["scale"] = 1.06
    plans.ftp_changed(p, 250, 265, TODAY)
    assert p["scale"] == 1.0 and p["ftp"] == 265
    p["scale"] = 1.06
    plans.ftp_changed(p, 250, 255, TODAY)
    assert p["scale"] == pytest.approx(1.04)
    p["scale"] = 0.94
    plans.ftp_changed(p, 250, 260, TODAY)
    assert p["scale"] == 0.94


def test_pause_resume_and_skip(store):
    p = plans.create("ftp6", 3, TODAY, 250)
    first_future = p["entries"][1]["date"]
    plans.pause(p, TODAY + timedelta(days=1))
    assert plans.refresh(p, [], TODAY + timedelta(days=9), store) is False   # paused: nothing missed
    assert all(e["status"] == "planned" for e in p["entries"][1:])
    plans.resume(p, TODAY + timedelta(days=9))
    assert p["status"] == "active"
    assert p["entries"][1]["date"] == (date.fromisoformat(first_future) + timedelta(days=8)).isoformat()
    assert p["entries"][0]["date"] == TODAY.isoformat()       # before the pause: stays
    assert plans.skip(p, p["entries"][1]["id"], TODAY) and p["entries"][1]["status"] == "skipped"
    assert not plans.skip(p, "e999", TODAY)


# ------------------------------------------------------- server, off switch --

async def _client():
    c = TestClient(TestServer(server.make_app(sim=True)))
    await c.start_server()
    return c


def test_off_switch(home):
    save_ride(home, date.today(), [250] * 1300)

    async def go():
        c = await _client()
        try:
            assert (await c.get("/api/settings")).status == 200
            assert (await (await c.get("/api/settings")).json())["training_enabled"] is False
            for method, url, body in (("get", "/api/training", None), ("get", "/api/training/plan", None),
                                      ("post", "/api/training/plan", {"template": "ftp6"}),
                                      ("post", "/api/training/ftp", {"ftp": 300}),
                                      ("post", "/api/training/feedback", {"activity_id": "x", "feel": "easy"}),
                                      ("get", "/api/training/workouts/plan-abcdef-e1", None)):
                r = await getattr(c, method)(url, **({"json": body} if body else {}))
                assert r.status == 404, url
            # the ride list works as before; nothing of the feature was written
            assert len(await (await c.get("/api/activities")).json()) == 1
        finally:
            await c.close()
    asyncio.run(go())
    assert not (home / "training").exists() and not (home / "plan.json").exists()
    assert json.loads((home / "settings.json").read_text(encoding="utf-8") if (home / "settings.json").exists() else "{}").get("ftp_w", 200) == 200


def test_progress_ftp_accept_and_plan_over_http(home, monkeypatch):
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)
    today = date.today()
    hard = [150] * 600 + [300] * 1200 + [150] * 600
    save_ride(home, today - timedelta(days=3), hard)

    async def go():
        c = await _client()
        try:
            await c.put("/api/settings", json={"training_enabled": True, "ftp_w": 250})
            prog = await (await c.get("/api/training")).json()
            assert prog["rides"] == 1 and prog["curve"]["all"][IX[1200]]["w"] == 300
            sug = prog["estimate"]["suggested"]
            assert sug["method"] == "20min" and sug["ftp"] == 285
            assert prog["now"]["ctl"] > 0 and prog["weekly"][-1]["week"] <= today.isoformat()
            # ignore it: not suggested again
            await c.post("/api/training/ftp", json={"dismiss": 285})
            assert (await (await c.get("/api/training")).json())["estimate"]["suggested"] is None
            # accept: settings change, history kept
            r = await (await c.post("/api/training/ftp", json={"ftp": 285, "method": "20min", "rides": sug["rides"]})).json()
            assert r["settings"]["ftp_w"] == 285
            prog = await (await c.get("/api/training")).json()
            assert prog["ftp_history"][-1]["from"] == 250 and prog["ftp_history"][-1]["to"] == 285
            assert prog["estimate"]["suggested"] is None
            # a plan: today's workout, ridden over the websocket, then feedback
            assert (await c.post("/api/training/plan", json={"template": "nope"})).status == 400
            # an event plan: needs a date, within two years; ends on it
            assert (await c.post("/api/training/plan", json={"template": "mountain12"})).status == 400
            far = (date.today() + timedelta(days=800)).isoformat()
            assert (await c.post("/api/training/plan", json={"template": "mountain12", "event": far})).status == 400
            ev = (date.today() + timedelta(days=100)).isoformat()
            v = await (await c.post("/api/training/plan", json={"template": "mountain12", "event": ev, "event_name": "Death Ride"})).json()
            assert v["plan"]["event"] == {"date": ev, "name": "Death Ride"} and v["plan"]["entries"][-1]["date"] < ev
            await c.post("/api/training/plan/action", json={"action": "quit"})
            v = await (await c.post("/api/training/plan", json={"template": "ftp6", "days_per_week": 3})).json()
            tw = v["plan"]["today_workout"]
            assert tw and tw["id"].startswith("plan-") and tw["segments"]
            assert (await c.get(f"/api/training/workouts/{tw['id']}")).status == 200
            gpx = ROOT / "simbici" / "samples" / "mt-buffalo.gpx"
            import aiohttp
            form = aiohttp.FormData()
            form.add_field("file", gpx.read_bytes(), filename=gpx.name, content_type="application/octet-stream")
            monkeypatch.setattr(server, "DemSampler", lambda *a, **k: (lambda lats, lons: [100.0] * len(lats)))
            route = await (await c.post("/api/routes", data=form)).json()
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": route["id"], "workout_id": tw["id"]})
            started = False
            while True:
                m = json.loads((await ws.receive(timeout=5)).data)
                if m["type"] == "state" and not started:
                    await ws.send_json({"cmd": "resume"})
                    started = True
                if m["type"] == "state" and m["state"] == "riding" and m["elapsed"] > 2:
                    assert m["workout"]["name"] == tw["name"]
                    break
            await ws.send_json({"cmd": "end"})
            while (m := json.loads((await ws.receive(timeout=5)).data))["type"] != "finished":
                pass
            aid = m["activity_id"]
            assert m["summary"]["workout_id"] == tw["id"]
            # two seconds of the session don't complete it...
            r = await c.post("/api/training/feedback", json={"activity_id": aid, "feel": "easy"})
            assert r.status == 404
            # ...the session's load does (stand-in for riding it to the end)
            f = home / "activities" / f"{aid}.json"
            doc = json.loads(f.read_text(encoding="utf-8"))
            doc["summary"]["tss"] = 999
            f.write_text(json.dumps(doc), encoding="utf-8")
            r = await (await c.post("/api/training/feedback", json={"activity_id": aid, "feel": "easy"})).json()
            assert r["scale"] == 1.03
            v = await (await c.get("/api/training/plan")).json()
            done = [e for e in v["plan"]["entries"] if e["status"] == "done"]
            assert done[0]["activity_id"] == aid and done[0]["feel"] == "easy"
            # accepting a higher FTP folds the +3 % in
            await c.post("/api/training/ftp", json={"ftp": 300})
            assert (await (await c.get("/api/training/plan")).json())["plan"]["scale"] == 1.0
            for act in ("pause", "resume", "quit"):
                v = await (await c.post("/api/training/plan/action", json={"action": act})).json()
            assert v["plan"] is None and v["templates"]
            await ws.close()
            # switched off again: a plan workout id no longer resolves
            await c.put("/api/settings", json={"training_enabled": False})
            assert (await c.get("/api/training")).status == 404
        finally:
            await c.close()
    asyncio.run(go())
    assert (home / "plan.json").exists() and (home / "training" / "index.json").exists()
