"""Track mode (simbici/track/): the velodrome, the fixed gear, drafting, the derny, the
event clocks, personal bests and the API."""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import pytest

from simbici.config import Settings
from simbici.session import TRAINER_CRR
from simbici.track import api as track_api
from simbici.track import derny as D
from simbici.track import draft
from simbici.track import events as E
from simbici.track import records
from simbici.track.field import BIKE_M, Rider
from simbici.track.gearing import Gear
from simbici.track.session import TrackSession, clean_settings
from simbici.track.velodrome import LINES, Velodrome, standard

DT = 0.25


class Devices:
    """Readings from a rider on a fixed gear: the cadence follows the virtual speed."""
    trainer = None

    def __init__(self, power=400.0):
        self.power = power
        self.cadence = 0.0

    def readings(self):
        return {"power": self.power, "cadence": self.cadence, "hr": 0, "speed": 0}


def ride(event: str, power, tmp_path: Path, gear=Gear(60, 14), options=None, plan=None, pb=None,
         max_s=8000.0, settings=None, each=None):
    dev = Devices(power if not callable(power) else 0.0)
    s = TrackSession(settings or Settings(), dev, tmp_path, E.make(event, options), gear, derny_plan=plan, pb=pb)
    s.state = "riding"
    s.started_at = 1_765_000_000.0
    while s.state == "riding" and s.elapsed < max_s:
        if callable(power):
            dev.power = power(s)
        s.tick(DT)
        dev.cadence = gear.cadence(s.speed)
        if each:
            each(s, dev)
    return s


# ------------------------------------------------------------ velodrome --
def test_black_line_is_250_m_and_the_lap_closes():
    v = standard()
    assert v.closure < 1e-6
    assert v.black_line_length() == pytest.approx(250.0, abs=0.01)
    # two straights, two bends of transition + arc + transition
    assert 2 * v.straight + 2 * v.transition + 2 * math.pi * v.radius == pytest.approx(250.0)
    assert 30 < v.straight < 45 and v.radius == 22.0
    # the plan: a lap's heading turns once, anticlockwise
    assert v.at(0).heading == pytest.approx(0.0) and v.at(125).heading == pytest.approx(math.pi)


def test_banking_is_continuous_between_straights_and_bends():
    v = standard()
    banks = [v.bank(i * 0.05) for i in range(5001)]
    assert min(banks) == pytest.approx(12.0) and max(banks) == pytest.approx(42.0)
    assert max(abs(a - b) for a, b in zip(banks, banks[1:])) < 0.2     # no step anywhere
    # flat-ish on the straights, steep in the middle of the bends
    assert v.section(v.marks["pursuit_home"]) == "straight" and v.bank(v.marks["pursuit_home"]) == 12.0
    apex = v.s_of(v.straight + v.transition + (math.pi * v.radius - v.transition) / 2)
    assert v.section(apex) == "arc" and v.bank(apex) == 42.0
    # the curvature grows smoothly through the transitions (clothoids), up to 1/R
    ks = [v.curvature(i * 0.05) for i in range(5001)]
    assert max(ks) == pytest.approx(1 / 22.0) and max(abs(a - b) for a, b in zip(ks, ks[1:])) < 0.001


def test_lines_and_marks():
    v = standard()
    assert LINES == {"measurement": 0.2, "sprinter": 0.85, "stayer": 2.5}
    assert v.marks["finish"] == 0.0 and v.marks["200m"] == 50.0          # 200 m before the finish
    # pursuit lines half a lap apart, in the middle of the straights
    assert (v.marks["pursuit_home"] - v.marks["pursuit_back"]) % 250 == pytest.approx(125.0)
    assert v.section(v.marks["pursuit_back"]) == "straight"
    # the surface: the black line 20 cm up from the inner edge, the outer edge high in the bends
    x, y, z = v.surface(100.0, 7.0)
    assert z == pytest.approx(7.0 * math.sin(math.radians(v.bank(100.0))))
    assert v.surface(0.0, 0.2)[:2] == pytest.approx((v.at(0).x, v.at(0).y))
    g = v.sample()
    assert len(g["points"]) == 500 and g["marks"]["200m"] == 50.0 and g["width"] == 7.0


def test_lanes_are_longer_and_riders_lean_into_the_bends():
    v = standard()
    assert v.lane_length(0) == 250.0
    assert v.lane_length(1.0) == pytest.approx(250 + 2 * math.pi * math.cos(math.radians(42)))
    assert v.lane_ratio(2.5) < v.lane_ratio(1.0) < 1.0
    apex = v.s_of(v.straight + v.transition + 20)
    assert v.lean(apex, 16.7) > v.lean(apex, 10.0) >= 30.0      # 60 km/h: about the banking
    assert v.lean(v.marks["pursuit_home"], 16.7) == 0.0         # straight: upright


def test_lap_counting_and_line_crossings():
    v = standard()
    assert [v.laps_done(p) for p in (0, 249.9, 250.0, 749, 1000)] == [0, 0, 1, 2, 4]
    # from s=175 (2.5 laps of wind-up before the 200 m line) the line comes at 125 m, then each lap
    assert v.crossings(175.0, 0.0, 900.0, 50.0) == [125.0, 375.0, 625.0, 875.0]
    assert v.crossings(0.0, 0.0, 600.0, 0.0) == [250.0, 500.0]


def test_a_ride_counts_its_laps(tmp_path):
    s = ride("ip3000", 400.0, tmp_path)
    assert s.state == "finished"
    assert len(s.lap_times) == 12 and s.pos == pytest.approx(3000.0, abs=0.01)
    # the first lap from a standing start is the slowest, then steady
    assert s.lap_times[0] > s.lap_times[-1] and abs(s.lap_times[-1] - s.lap_times[-2]) < 0.05
    assert sum(s.lap_times) == pytest.approx(s.timer.result()["time_s"] + 5.0, abs=0.3)   # + countdown


# ------------------------------------------------------------- the gear --
def test_fixed_gear_cadence_and_speed():
    g = Gear(50, 14)
    assert g.development == pytest.approx(50 / 14 * 2.1)
    assert g.speed(g.cadence(15.0)) == pytest.approx(15.0)
    assert g.cadence(g.development) == pytest.approx(60.0)        # a development per second = 60 rpm
    assert Gear(64, 14).inches == pytest.approx(64 / 14 * 2.1 / math.pi / 0.0254)
    assert 115 < Gear(64, 14).inches < 125 and Gear(64, 14).development == pytest.approx(9.6)
    # 120 rpm on 60x14 is about 65 km/h
    assert Gear(60, 14).speed(120) * 3.6 == pytest.approx(64.8, abs=0.1)
    assert Gear.clean(70, 14) == Gear() and Gear.clean("62", "15") == Gear(62, 15)
    assert Gear.clean(None, "x", default=Gear(54, 14)) == Gear(54, 14)


def test_the_track_is_flat_to_the_trainer_and_the_gear_never_shifts(tmp_path):
    s = TrackSession(Settings(), Devices(), tmp_path, E.make("kilo"), Gear(56, 14))
    s.shift(+3)
    assert s.gear_ratio == 4.0 and s.gear_factor == pytest.approx(4.0 / 2.4)
    s.speed = 15.0
    # the same everywhere on the lap: the banking is not sent as a grade
    grades = set()
    for p in (0.0, 60.0, 125.0):
        s.pos = p
        grades.add(round(s.trainer_params(0.0, v_t=9.0)[0], 6))
    assert len(grades) == 1
    # with a "scaled" virtual shifting setting it is still the equivalent grade
    s.settings.virtual_shifting = "scaled"
    g, crr, cw = s.trainer_params(0.0, v_t=9.0)
    assert crr == TRAINER_CRR and cw == s.trainer_cw() and g == pytest.approx(grades.pop(), abs=1e-5)
    # it is the road's equivalent grade in that gear with no climb: what a road ride on a flat
    # road in the same virtual gear would send, with the track bike's drag
    assert s.equivalent_grade(0.0, 9.0) == pytest.approx(
        100 * ((s.gear_factor * s.road_force(0.0, s.gear_factor * 9.0) - s.trainer_cw() * 81) / (s.bike.mass_kg * 9.80665) - TRAINER_CRR))


def test_drafting_and_inertia_go_into_the_grade(tmp_path):
    s = TrackSession(Settings(), Devices(), tmp_path, E.make("derny"), Gear(54, 14))
    s.speed = 14.0
    alone = s.trainer_params(0.0, v_t=9.0)[0]
    s.bike.cda = s.base_cda * (1 - 0.5)          # half the air drag behind the derny
    sheltered = s.trainer_params(0.0, v_t=9.0)[0]
    assert sheltered < alone - 1.0
    s.bike.cda = s.base_cda
    s.accel = 1.0                                # accelerating: part of the mass is felt
    assert s.trainer_params(0.0, v_t=9.0)[0] > alone + 3.0
    s.accel = -0.5
    assert s.trainer_params(0.0, v_t=9.0)[0] < alone


def test_track_bike_settings_are_cleaned():
    assert clean_settings(None) == {"cda": 0.22, "crr": 0.0025, "inertia": 0.5, "bike_kg": 7.5}
    c = clean_settings({"cda": 5, "crr": "x", "inertia": -1, "bike_kg": float("nan")})
    assert c == {"cda": 0.45, "crr": 0.0025, "inertia": 0.0, "bike_kg": 7.5}


def test_no_coasting_on_a_fixed_gear(tmp_path):
    """Legs that stop while the bike goes on hold it back; the cadence shown is the gear's."""
    stop = {"at": None}

    def each(s, dev):
        if s.elapsed > 40 and stop["at"] is None:
            stop["at"] = (s.elapsed, s.speed)
        if stop["at"]:
            dev.power, dev.cadence = 0.0, 0.0
    s = ride("hour", 400.0, tmp_path, options={"minutes": 10}, max_s=46.0, each=each)
    t0, v0 = stop["at"]
    assert s.speed < v0 * 0.3          # 6 s without pedalling: well down (coasting would keep ~90%)
    s2 = ride("hour", 400.0, tmp_path, options={"minutes": 10}, max_s=30.0)
    assert s2.snapshot()["cadence"] == round(Gear(60, 14).cadence(s2.speed))


# ---------------------------------------------------------------- draft --
def test_draft_behind_a_derny_falls_with_the_gap():
    gaps = [0.3, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0, 19.0]
    d = [draft.derny_draft(g) for g in gaps]
    assert d == sorted(d, reverse=True)
    assert d[0] == pytest.approx(0.60) and 0.40 <= draft.derny_draft(1.0) <= 0.60
    assert draft.derny_draft(5.0) < 0.15 and draft.derny_draft(25.0) == 0.0
    assert draft.derny_draft(-2.0) == 0.0                 # beside it or past it
    # more than a rider's wheel at the same gap
    assert draft.derny_draft(1.0) > draft.wheel_draft(1.0) > 0.2
    # only straight behind it
    assert draft.side_factor(0.2) == 1.0 and draft.side_factor(1.5) == 0.0 and 0 < draft.side_factor(0.7) < 1


# ---------------------------------------------------------------- derny --
def test_derny_speed_steps_and_sprint_schedule():
    p = D.DernyPlan(start_kmh=40, step_kmh=2, step_laps=5, max_kmh=50, sprint_laps=10)
    assert [p.target_kmh(n) for n in (0, 4, 5, 9, 10, 24, 25, 100)] == [40, 40, 42, 42, 44, 48, 50, 50]
    assert [lap for lap in range(1, 41) if p.is_sprint_lap(lap)] == [10, 20, 30, 40]
    assert p.next_sprint(1) == 9 and p.next_sprint(10) == 0 and p.next_sprint(11) == 9
    assert p.next_step(0) == 5 and p.next_step(7) == 3 and p.next_step(25) is None   # at the top
    assert D.DernyPlan(sprint_laps=0).next_sprint(5) is None
    c = D.DernyPlan.clean({"start_kmh": 200, "step_laps": -3, "sprint_laps": "x", "gain": "huge", "laps": 20,
                           "minutes": 30})
    assert c.start_kmh == 80 and c.step_laps == 0 and c.sprint_laps == 10 and c.gain == "off"
    assert c.laps == 20 and c.minutes == 0          # laps win over minutes
    assert D.DernyPlan.clean(None) == D.DernyPlan()


def hold_the_wheel(s):
    """Power to sit about 0.8 m off the derny (a rider who holds the wheel)."""
    st = s.derny.state(s.me())
    if st["mode"] in ("pull_up", "sprint"):
        return 800.0
    vw = st["speed_kmh"] / 3.6 + 0.4 * (st["gap_m"] - 0.8)
    if st["gap_m"] < -0.3:
        return 0.0
    return max(0.0, min(1000.0, (0.5 * 1.225 * s.bike.cda * vw ** 3 + 2.0 * vw) / 0.97 + 400 * (vw - s.speed)))


def test_derny_paces_you_with_a_big_draft_and_a_sprint_every_n_laps(tmp_path):
    plan = D.DernyPlan.clean({"start_kmh": 40, "step_kmh": 2, "step_laps": 5, "sprint_laps": 10, "laps": 21})
    seen = []
    s = ride("derny", hold_the_wheel, tmp_path, gear=Gear(54, 14), plan=plan,
             each=lambda s, dev: seen.append((s.elapsed, s.draft, s.derny.mode, s.derny.speed)))
    assert s.state == "finished" and s.pos == pytest.approx(21 * 250.0, abs=0.01)
    on = [d for t, d, m, v in seen if m == "pace" and t > 60]
    assert on and sum(on) / len(on) > 0.4              # on the wheel: over 40% less air drag
    sp = s.derny.sprints
    assert [x["lap"] for x in sp] == [10, 20]
    assert all(10 < x["time_s"] < 25 for x in sp)
    # it steps up: 40 km/h at first, 46 km/h from lap 16
    paces = [v * 3.6 for t, d, m, v in seen if m == "pace"]
    assert paces[0] == pytest.approx(40.0, abs=0.8) and max(paces) == pytest.approx(46.0, abs=0.1)
    summ = s.summary()
    assert summ["activity_type"] == "track" and summ["track"]["derny"]["sprints"] == sp
    cues = [c["kind"] for c in s.cues]
    assert "sprint" in cues and "sprint_done" in cues


def test_dropped_riders_lose_the_draft_and_the_derny_does_not_wait(tmp_path):
    plan = D.DernyPlan.clean({"start_kmh": 45, "step_laps": 0, "sprint_laps": 0, "laps": 8})

    def weak(s):
        return hold_the_wheel(s) if s.elapsed < 60 else 120.0
    gaps = []
    ride("derny", weak, tmp_path, gear=Gear(54, 14), plan=plan, max_s=120,
         each=lambda s, dev: gaps.append((s.elapsed, s.derny.gap(s.me()), s.draft)))
    late = [g for t, g, d in gaps if t > 100]
    assert min(late) > 20 and max(d for t, g, d in gaps if t > 110) < 0.05


def test_derny_picks_up_a_rider_who_holds_a_steady_power(tmp_path):
    """Pickup rolls you up to speed on its wheel, also when you just hold your power (the
    simulator's rider, or riding steadily below the target): it does not wind up until you are
    on the wheel, so the gap does not settle at 4-5 m with little shelter. (It used to see you
    a tick's travel closer than you were.)"""
    s0 = Settings()
    s0.ftp_w = 250
    plan = D.DernyPlan.clean({"target": "power", "sprint_laps": 0, "laps": 0, "minutes": 5})
    seen = []
    ride("derny", lambda s: 150.0, tmp_path, gear=Gear(54, 14), plan=plan, settings=s0, max_s=240,
         each=lambda s, dev: seen.append((s.elapsed, s.derny.gap(s.me()), s.draft, s.speed)))
    late = [(g, d, v) for t, g, d, v in seen if t > 90]
    gaps = sorted(g for g, d, v in late)
    assert gaps[len(gaps) // 2] < 2.0                       # on the wheel, most of the time
    assert sum(d for g, d, v in late) / len(late) > 0.3    # with the shelter that goes with it
    # and faster for it than the same watts alone (about 34 km/h)
    assert sum(v for g, d, v in late) / len(late) * 3.6 > 38


def test_gain_a_lap_drill(tmp_path):
    for gain, target in (("full", 250.0), ("half", 125.0)):
        plan = D.DernyPlan.clean({"start_kmh": 40, "step_laps": 0, "sprint_laps": 0, "laps": 40, "gain": gain})
        state = {"attacked": False}

        def power(s):
            if not state["attacked"] and s.elapsed > 60:
                state["attacked"] = s.attack()
                assert state["attacked"]
            if s.derny.mode == "attack":
                return 700.0
            return hold_the_wheel(s)
        at_gain = []

        def each(s, dev):
            if s.derny.gains and not at_gain:
                at_gain.append((s.derny.pos - s.pos, s.derny.gap(s.me())))
        s = ride("derny", power, tmp_path, gear=Gear(56, 14), plan=plan, max_s=400, each=each)
        g = s.derny.gains
        assert g and g[0]["ok"] and g[0]["target_m"] == target and 20 < g[0]["time_s"] < 200
        assert "gained" in [c["kind"] for c in s.cues]
        if gain == "full":   # back on the derny's wheel, a lap up on it, as the lap is gained
            ahead, gap = at_gain[0]
            assert ahead > 0 and 0 <= gap < 5
    # no drill: attacking does nothing
    s = TrackSession(Settings(), Devices(), tmp_path, E.make("derny"), Gear(54, 14), derny_plan=D.DernyPlan())
    s.state = "riding"
    assert s.attack() is False


# --------------------------------------------------------------- events --
def test_flying_200_times_from_the_200_m_line(tmp_path):
    spec = E.make("f200", {"windup_laps": 2.5})
    v = standard()
    assert spec.windup_m == 625.0 and spec.total_m == 825.0 and not spec.standing
    # the ride starts 2.5 laps before the 200 m line
    assert (spec.start_s(v) + 625.0) % 250 == pytest.approx(v.marks["200m"])
    assert E.make("f200", {"windup_laps": 7}).options["windup_laps"] == 3.5
    s = ride("f200", 500.0, tmp_path)
    t = s.timer
    assert s.state == "finished" and t.start_pos == 625.0
    # timing started on the 200 m line: the ride clock then, interpolated between ticks
    trace_ride = [x for x in t.trace]
    assert trace_ride[0] == [0.0, 0.0] and t.result()["distance_m"] == 200.0
    # at a steady speed through the 200, the time is 200 m / that speed
    r = t.result()
    assert r["time_s"] == pytest.approx(200.0 / (r["avg_kmh"] / 3.6), rel=1e-3)
    assert 10 < r["time_s"] < 16 and [x["m"] for x in r["splits"]] == [100.0, 200.0]
    assert (s.start_s + 625.0) % 250 == pytest.approx(50.0) and (s.start_s + s.pos) % 250 == pytest.approx(0.0, abs=0.01)


def test_crossing_times_are_interpolated():
    timer = E.EventTimer(E.make("f200"))
    assert timer.update(10.0, 600.0, 10.25, 610.0) == []
    ev = timer.update(10.25, 620.0, 10.5, 630.0)          # the line at 625: half way through the tick
    assert ev == [{"kind": "start"}] and timer.t_start == pytest.approx(10.375)
    ev = timer.update(10.5, 630.0, 10.75, 830.0)          # (an absurd tick) crosses 100 m and the finish
    kinds = [e["kind"] for e in ev]
    assert kinds == ["split", "finish"] and timer.result()["time_s"] == pytest.approx(0.125 + 0.25 * 195 / 200, abs=1e-3)


def test_pursuits_and_standing_starts(tmp_path):
    v = standard()
    for ev, metres in (("ip3000", 3000.0), ("ip4000", 4000.0)):
        spec = E.make(ev)
        assert spec.timed_m == metres and spec.standing and spec.start_s(v) == v.marks["pursuit_home"]
    s = ride("ip4000", 450.0, tmp_path)
    r = s.result()
    assert s.state == "finished" and r["distance_m"] == 4000.0 and len(r["splits"]) == 16
    assert all(x["m"] == 250.0 * (i + 1) for i, x in enumerate(r["splits"]))
    # it ends where it started: on the pursuit line, 16 laps later
    assert (s.start_s + s.pos) % 250 == pytest.approx(v.marks["pursuit_home"], abs=0.01)
    # the countdown holds the bike at the line, and the clock starts at the gate
    s = TrackSession(Settings(), Devices(800.0), tmp_path, E.make("kilo"), Gear(60, 14))
    s.state = "riding"
    for _ in range(16):
        s.tick(DT)
    assert s.speed == 0.0 and s.pos == 0.0 and s.track_state()["phase"] == "countdown"
    assert s.track_state()["countdown"] == pytest.approx(1.0)
    for _ in range(8):
        s.tick(DT)
    assert s.speed > 0 and s.timer.t_start == E.COUNTDOWN_S and s.track_state()["phase"] == "timed"
    # a big gear starts slowly: the push through the pedals is limited
    small = TrackSession(Settings(), Devices(), tmp_path, E.make("kilo"), Gear(48, 16))
    assert small.bike.max_drive_n > s.bike.max_drive_n * 1.4


def test_kilo_500_and_hour(tmp_path):
    k = ride("kilo", 800.0, tmp_path).result()
    h = ride("500", 800.0, tmp_path).result()
    assert k["distance_m"] == 1000.0 and h["distance_m"] == 500.0
    assert 55 < k["time_s"] < 80 and h["time_s"] < k["time_s"] / 1.7
    assert k["max_power"] == 800 and k["avg_power"] == 800
    hour = ride("hour", 300.0, tmp_path, options={"minutes": 10}).result()
    assert hour["time_s"] == 600.0 and 6500 < hour["distance_m"] < 8000
    assert E.make("hour", {"minutes": 45}).key in ("hour-30", "hour-60")
    with pytest.raises(ValueError):
        E.make("madison")       # not (yet) an event


# ---------------------------------------------------------- saved & PBs --
def test_results_are_saved_as_track_rides_with_personal_bests(tmp_path):
    first = ride("kilo", 700.0, tmp_path)
    aid1 = first.save()
    doc = json.loads((tmp_path / f"{aid1}.json").read_text(encoding="utf-8"))
    s = doc["summary"]
    assert s["activity_type"] == "track" and s["route_name"] == "Velodrome · Kilo"
    t = s["track"]
    assert t["key"] == "kilo" and t["gear"]["chainring"] == 60 and t["pb"] is True and t["pb_before"] is None
    assert t["result"]["time_s"] == first.result()["time_s"] and len(t["result"]["splits"]) == 4
    tcx = (tmp_path / f"{aid1}.tcx").read_text(encoding="utf-8")
    assert "<Position>" not in tcx and "<DistanceMeters>" in tcx        # indoor: no positions
    pbs = records.personal_bests(tmp_path)
    assert pbs["kilo"]["time_s"] == first.result()["time_s"] and pbs["kilo"]["activity_id"] == aid1
    # a faster one beats it, and rides against it: the live comparison and the ghost
    best = records.best_for(tmp_path, "kilo")
    assert best["trace"]
    second = TrackSession(Settings(), Devices(900.0), tmp_path, E.make("kilo"), Gear(60, 14), pb=best)
    second.state, second.started_at = "riding", 1_765_000_100.0
    vs = []
    while second.state == "riding":
        second.tick(DT)
        second.devices.cadence = Gear(60, 14).cadence(second.speed)
        st = second.track_state()
        if st["vs_pb"] is not None:
            vs.append(st["vs_pb"])
            assert st["ghost_pos"] is not None and st["ghost_pos"] <= second.pos + 0.01
    assert vs and vs[-1] < -1.0                     # well ahead of the old best by the end
    assert second.result()["splits"][-1]["vs_pb"] < 0
    aid2 = second.save()
    s2 = json.loads((tmp_path / f"{aid2}.json").read_text(encoding="utf-8"))["summary"]["track"]
    assert s2["pb"] is True and s2["pb_before"]["activity_id"] == aid1
    assert records.personal_bests(tmp_path)["kilo"]["activity_id"] == aid2
    # a slower one does not
    third = ride("kilo", 500.0, tmp_path, pb=records.best_for(tmp_path, "kilo"))
    assert third.summary()["track"]["pb"] is False
    # the hour by distance
    assert records.better("hour-60", {"distance_m": 40000}, {"distance_m": 39000})
    assert not records.better("kilo", {"time_s": 70}, {"time_s": 65})


def test_unfinished_rides_have_no_result(tmp_path):
    s = ride("ip4000", 400.0, tmp_path, max_s=30)
    assert s.state == "riding" and s.result() is None
    s.state = "paused"
    assert s.summary()["track"]["result"] is None and "pb" not in s.summary()["track"]
    s.save()
    assert records.personal_bests(tmp_path) == {}


# ------------------------------------------------------------------ api --
def test_api_and_a_track_ride_over_the_websocket(tmp_path, monkeypatch):
    import simbici.server as server
    from aiohttp.test_utils import TestClient, TestServer
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            info = await (await c.get("/api/track")).json()
            assert info["events"] == list(E.EVENT_IDS) and len(info["geometry"]["points"]) == 500
            assert info["settings"]["bike"]["crr"] == 0.0025 and info["settings"]["gears"]["kilo"]["chainring"] == 62
            r = await c.put("/api/track/settings", json={"cda": 0.2, "crr": 0.003})
            assert r.status == 200 and (await r.json())["bike"]["cda"] == 0.2
            assert (await c.put("/api/track/settings", data="nope",
                                 headers={"Content-Type": "application/json"})).status == 400
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_track", "event": "nope"})
            msg = await ws.receive_json(timeout=5)
            while msg["type"] != "error":
                msg = await ws.receive_json(timeout=5)
            await ws.send_json({"cmd": "start_track", "event": "f200", "options": {"windup_laps": 1.5},
                                "gear": [58, 15]})
            while True:
                msg = await ws.receive_json(timeout=5)
                if msg["type"] == "session":
                    break
            assert msg["track"]["event"] == "f200" and msg["route"]["loop"]
            await ws.send_json({"cmd": "resume"})
            await ws.send_json({"cmd": "track", "op": "lane", "delta": 1.0})
            await ws.send_json({"cmd": "shift", "delta": 1})
            st = None
            for _ in range(200):
                msg = await ws.receive_json(timeout=5)
                if msg["type"] == "state" and msg["state"] == "riding" and msg["distance"] > 5:
                    st = msg
                    break
            assert st and st["track"]["gear"]["chainring"] == 58 and st["track"]["lane"] > 0
            assert st["cadence"] == st["track"]["cadence_gear"] and st["gear"] is None
            await ws.send_json({"cmd": "end"})
            while msg["type"] != "finished":
                msg = await ws.receive_json(timeout=5)
            assert msg["summary"]["activity_type"] == "track" and msg["summary"]["track"]["result"] is None
            await ws.close()
            # the choice is remembered for next time
            info = await (await c.get("/api/track")).json()
            assert info["settings"]["event"] == "f200" and info["settings"]["gears"]["f200"]["sprocket"] == 15
            assert info["settings"]["options"]["f200"]["windup_laps"] == 1.5
            assert info["zone2_pct"] == 65.0 and info["session_minutes"] == list(E.SESSION_MINUTES)
            # a free ride with a built-in workout, and one with a workout that is not there
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_track", "event": "free", "workout_id": "nope"})
            msg = await ws.receive_json(timeout=5)
            while msg["type"] != "error":
                msg = await ws.receive_json(timeout=5)
            await ws.send_json({"cmd": "start_track", "event": "free", "options": {"minutes": 45},
                                "workout_id": "builtin-zone2-2h", "erg": False})
            while msg["type"] != "session":
                msg = await ws.receive_json(timeout=5)
            for _ in range(50):
                msg = await ws.receive_json(timeout=5)
                if msg["type"] == "state":
                    break
            assert msg["workout"]["id"] == "builtin-zone2-2h" and msg["workout"]["erg"] is False
            assert msg["track"]["time_left_s"] == 45 * 60
            await ws.send_json({"cmd": "end"})
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())


def test_commands_are_checked():
    class NotTrack:
        pass
    assert track_api.command(NotTrack(), {"op": "lane", "delta": 1}) is None
    s = TrackSession(Settings(), Devices(), Path("."), E.make("kilo"), Gear())
    track_api.command(s, {"op": "lane", "delta": "x"})
    track_api.command(s, {"op": "lane", "lane": float("nan")})
    assert s.lane_target == 0.0
    track_api.command(s, {"op": "lane", "lane": 99})
    assert s.lane_target == 6.5
    assert track_api.command(s, {"op": "attack"}) == {"type": "track", "op": "attack", "ok": False}


def test_other_layouts_are_checked():
    with pytest.raises(ValueError):
        Velodrome(length=100.0)
    v = Velodrome(length=333.33, radius=30.0)
    assert v.black_line_length() == pytest.approx(333.33, abs=0.02)


def test_field_gap_wraps_round_the_lap():
    from simbici.track.field import gap_to
    der = D.Derny(D.DernyPlan(), 250.0)
    me = Rider(pos=0.0)
    assert gap_to(der, me) == pytest.approx(1.0)
    me = Rider(pos=250.0 * 3)                 # three laps later, same place: still 1 m
    der.pos += 250.0 * 3
    assert gap_to(der, me) == pytest.approx(1.0)
    assert BIKE_M > 1.5


# ------------------------------------------------------- zone 2 and workouts --
from simbici.track import power_pace as PP     # noqa: E402
from simbici.workout import Workout          # noqa: E402


def workout(*steps, wid="w-test"):
    """A workout from (seconds, fraction of FTP[, label]) steps."""
    return Workout({"id": wid, "name": "Test", "segments": [
        {"kind": "steady", "duration": d, "start": f, "end": f, "label": (rest[0] if rest else "")}
        for d, f, *rest in steps]})


def test_derny_speed_from_a_target_power_with_the_draft():
    m, cda, crr = 82.5, 0.22, 0.0025
    on = PP.ON_WHEEL_SHELTER
    assert 0.40 <= on <= 0.60
    for w in (120, 165, 250, 400):
        v = PP.speed_for_power(w, m, cda, crr, on)
        assert PP.power_needed(v / 3.6, m, cda, crr, on) == pytest.approx(w, rel=1e-3)
    # the shelter is what makes a derny fast: the same watts go a lot faster on its wheel
    alone, behind = PP.speed_for_power(165, m, cda, crr, 0.0), PP.speed_for_power(165, m, cda, crr, on)
    assert 32 < alone < 38 and behind > alone * 1.15
    assert PP.speed_for_power(0, m, cda, crr, on) == PP.MIN_KMH
    # zone 2: the middle of the rider's zone 2 (55-75 % by default), or their own zones
    s = Settings()
    assert PP.zone2_fraction(s) == pytest.approx(0.65)
    s.power_zones = [0.6, 0.8, 0.9, 1.05, 1.2, 1.5]
    assert PP.zone2_fraction(s) == pytest.approx(0.70)


def test_derny_plan_targets_are_cleaned():
    p = D.DernyPlan.clean({"target": "power", "ftp_pct": 68, "cruise": True})
    assert (p.target, p.ftp_pct, p.cruise) == ("power", 68, True)
    assert D.DernyPlan.clean({"target": "rocket"}).target == "speed"
    assert D.DernyPlan.clean({"target": "workout"}).target == "power"        # no workout chosen
    assert D.DernyPlan.clean({"target": "power", "ftp_pct": 5}).ftp_pct == 30
    assert D.DernyPlan.clean({"cruise": "yes"}).cruise is False


def test_derny_at_zone_2_paces_you_at_your_zone_2_power(tmp_path):
    s0 = Settings()
    s0.ftp_w = 250
    plan = D.DernyPlan.clean({"target": "power", "sprint_laps": 0, "laps": 0, "minutes": 12})
    watts = []

    def each(s, dev):
        if s.elapsed > 120 and s.derny.mode == "pace" and 0 <= s.derny.gap(s.me()) < 2.0:
            watts.append(dev.power)
    s = ride("derny", hold_the_wheel, tmp_path, gear=Gear(54, 14), plan=plan, settings=s0, each=each)
    assert s.target_w == round(0.65 * 250)
    pace = s.derny.pace_kmh
    assert 36 < pace < 48
    assert s.derny.speed * 3.6 == pytest.approx(pace, abs=0.5)
    assert len(watts) > 1000
    # a rider holding the wheel puts out about the target (the test rider's model is close to
    # the session's, not the same)
    assert sum(watts) / len(watts) == pytest.approx(s.target_w, rel=0.12)
    st = s.track_state()
    assert st["derny"]["target"] == "power" and st["derny"]["power"]["target_w"] == s.target_w
    assert st["derny"]["next_step"] is None and s.state == "finished"
    # % of FTP instead of zone 2
    s2 = TrackSession(s0, Devices(), tmp_path, E.make("derny"), Gear(54, 14),
                      derny_plan=D.DernyPlan.clean({"target": "power", "ftp_pct": 80}))
    assert s2.target_w == 200 and s2.derny.pace_kmh > pace


def test_cruise_control_corrects_the_derny_slowly_to_your_real_power():
    m, cda, crr, on = 82.5, 0.22, 0.0025, PP.ON_WHEEL_SHELTER
    solve = lambda w: PP.speed_for_power(w, m, cda, crr, on)                    # noqa: E731
    model = lambda kmh: PP.power_needed(kmh / 3.6, m, cda, crr, on)              # noqa: E731
    pace = PP.PowerPace(solve, lambda t: 160.0, cruise=True, model_power=model)
    kmh = pace.update(0.25, 0.0, 0.0, 0.0, False)
    assert kmh == pytest.approx(solve(160))
    # this rider needs 25% more than the model says (a worse position, a bigger gap)
    t, laps_s, history = 0.0, [], []
    for _ in range(int(3600 / 0.25)):
        t += 0.25
        p = model(kmh) * 1.25
        kmh = pace.update(0.25, t, p, kmh, True)
        history.append((t, kmh))
    # it settles where this rider's 160 W is
    assert model(kmh) * 1.25 == pytest.approx(160, rel=0.03)
    assert kmh < solve(160) - 1.0
    # never faster than 0.5 km/h a lap (a lap at this speed: 250 m / v)
    for (t0, k0), (t1, k1) in zip(history, history[40:]):
        lap_s = 250 / (k0 / 3.6)
        assert abs(k1 - k0) <= 0.5 * (t1 - t0) / lap_s + 1e-6
    # off the wheel: no correction
    trim = pace.trim_kmh
    for _ in range(400):
        t += 0.25
        pace.update(0.25, t, 600.0, kmh, False)
    assert pace.trim_kmh == trim


def test_derny_follows_a_workout_step_by_step(tmp_path):
    s0 = Settings()
    s0.ftp_w = 250
    w = workout((60, 0.5, "Warm up"), (30, 1.2, "Hard"), (30, 0.5, "Easy"), (60, 0.65))
    plan = D.DernyPlan.clean({"target": "workout", "workout_id": "w-test", "sprint_laps": 0, "laps": 0})
    dev = Devices(0.0)
    s = TrackSession(s0, dev, tmp_path, E.make("derny"), Gear(54, 14), derny_plan=plan, workout=w)
    assert s.workout_erg is False and not s.erg_active()          # the wheel sets the power
    s.set_mode("erg")
    assert s.workout_erg is False and s.mode == "sim"
    s.state, s.started_at = "riding", 1_765_000_000.0
    seen, cues = {}, []
    while s.state == "riding" and s.elapsed < 200:
        dev.power = hold_the_wheel(s)
        s.tick(DT)
        dev.cadence = s.fixed_gear.cadence(s.speed)
        seen[round(s.elapsed, 2)] = (s.derny.pace_kmh, s.derny.speed * 3.6)
        cues += [c for c in s.cues if c not in cues]
    solve = s.pace.solve
    assert seen[30.0][0] == pytest.approx(solve(125))
    assert seen[75.0][0] == pytest.approx(solve(300))
    assert seen[105.0][0] == pytest.approx(solve(125))
    # the derny gets to the hard step's speed within a few seconds of it starting
    assert seen[66.0][1] == pytest.approx(solve(300), abs=1.0)
    # and the change starts a little before the step, after a warning
    assert seen[59.0][0] == pytest.approx(solve(300))
    ups = [c for c in cues if c["kind"] == "derny_up"]
    downs = [c for c in cues if c["kind"] == "derny_down"]
    assert len(ups) == 2 and ups[0]["label"] == "Hard" and ups[0]["target_w"] == 300
    assert len(downs) == 1 and downs[0]["label"] == "Easy"
    # the workout panel (target vs actual) works as on the road
    snap = s.snapshot()
    assert snap["workout"]["id"] == "w-test" and snap["workout"]["erg"] is False
    summ = s.summary()
    assert summ["workout_id"] == "w-test" and summ["activity_type"] == "track"
    # harder (the workout's +5%): faster
    s.adjust_intensity(0.1)
    assert s._workout_power(s.elapsed - 40) == pytest.approx(0.65 * 250 * 1.1)
    assert s._workout_power(s.elapsed) is None          # done: the derny holds its speed


def test_free_ride_with_a_workout_on_the_track(tmp_path):
    w = workout((120, 0.6), (120, 0.7))
    dev = Devices(160.0)
    s = TrackSession(Settings(), dev, tmp_path, E.make("free", {"minutes": 30}), Gear(48, 16), workout=w)
    assert s.event.options == {"minutes": 30} and s.timer.phase(0.0) == "open"
    assert s.workout_erg and s.erg_active()                       # ERG by default, as on the road
    s.state, s.started_at = "riding", 1_765_000_000.0
    while s.state == "riding" and s.elapsed < 4000:
        s.tick(DT)
        dev.cadence = 72.0          # in ERG the legs need not match the gear
    assert s.state == "finished" and s.ride_clock == pytest.approx(1800, abs=1)
    snap = s.snapshot()
    # the workout is over: ERG off, the fixed gear turns the legs again
    assert snap["track"]["erg"] is False and snap["cadence"] == snap["track"]["cadence_gear"]
    st = s.track_state()
    assert st["lap"] > 20 and len(s.lap_times) == st["lap"] - 1 and st["clock"] is None
    summ = s.summary()
    assert summ["track"]["result"] is None and "pb" not in summ["track"] and summ["workout_id"] == "w-test"
    # in ERG the legs never brake the bike, and the cadence shown is the sensor's
    s2 = TrackSession(Settings(), Devices(160.0), tmp_path, E.make("free"), Gear(48, 16), workout=w)
    s2.state = "riding"
    s2.devices.cadence = 40.0
    for _ in range(400):
        s2.tick(DT)
    assert s2.bike.legs_speed is None and s2.speed * 3.6 > 30
    assert s2.snapshot()["cadence"] == 40
    # by feel (ERG off): the fixed gear again
    s3 = TrackSession(Settings(), Devices(), tmp_path, E.make("free"), Gear(48, 16), workout=w, erg=False)
    assert not s3.erg_active()
    s3.set_mode("erg")
    assert s3.erg_active()
    # a free ride without a workout: ERG at a set power, if you like; the events have none
    s4 = TrackSession(Settings(), Devices(), tmp_path, E.make("free"), Gear(48, 16))
    s4.set_mode("erg", 180)
    assert s4.mode == "erg" and s4.erg_watts == 180 and s4.minutes == 0
    s5 = TrackSession(Settings(), Devices(), tmp_path, E.make("kilo"), Gear())
    s5.set_mode("erg", 180)
    assert s5.mode == "sim"
    assert E.make("free", {"minutes": 50}).options == {"minutes": 45}


def test_power_pacing_counts_you_on_the_wheel_at_the_gap_now(tmp_path):
    """The power target's cruise control counts the time you are on the derny's wheel with the
    gap now (you have moved for the tick, the derny not yet): a steady rider 1-2 m back is on."""
    s0 = Settings()
    s0.ftp_w = 250
    plan = D.DernyPlan.clean({"target": "power", "sprint_laps": 0, "laps": 0, "minutes": 5, "cruise": True})
    ons = []
    ride("derny", lambda s: 150.0, tmp_path, gear=Gear(54, 14), plan=plan, settings=s0, max_s=200,
         each=lambda s, dev: ons.append((s.elapsed, s.pace.on_wheel_s)) if s.pace is not None else None)
    assert max(v for t, v in ons if t > 100) > 30          # on the wheel for long stretches
