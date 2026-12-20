"""Ride assist: sensor dropout warnings, auto-pause and moving time (simbici/ride_assist.py)."""
import asyncio
import json

import pytest

from simbici.ble.devices import DeviceManager, SimTrainer
from simbici.config import Settings
from simbici.ride_assist import AutoPause, SensorWatch
from simbici.route import Route
from simbici.session import RideSession
from simbici.workout import Workout, parse_zwo

DT = 0.25


def straight(length_m: float = 20000.0) -> Route:
    pts = [[-37.0 + i * 10.0 / 111195.0, 145.0, 100.0, i * 10.0] for i in range(int(length_m / 10) + 1)]
    return Route({"id": "flat", "name": "flat", "points": pts, "distance_m": pts[-1][3]})


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Dev:
    controllable = False

    def __init__(self, state="connected"):
        self.state = state

    def observe_ride(self, *a):
        pass


class Rig:
    """A DeviceManager whose metric timestamps follow a fake clock."""

    def __init__(self, roles=("trainer", "hr")):
        self.clock = Clock()
        self.dm = DeviceManager()
        self.dm.devices = {r: Dev() for r in roles}

    def send(self, **kv):
        for k, v in kv.items():
            self.dm.metrics._v[k] = (float(v), self.clock.t)

    def step(self, watch, s=1.0, el=0.0, **kv):
        self.clock.t += s
        if kv:
            self.send(**kv)
        return watch.update(el)


# ------------------------------------------------------------- dropouts --
def test_dropout_is_detected_named_and_cleared():
    rig = Rig()
    w = SensorWatch(rig.dm, after_s=5.0, clock=rig.clock)
    el = 0.0
    for _ in range(5):
        el += 1
        assert rig.step(w, el=el, trainer_power=200, trainer_cadence=90, hr=140) == []
    for _ in range(4):        # the strap goes quiet: no warning for the first few seconds
        el += 1
        assert rig.step(w, el=el, trainer_power=200, trainer_cadence=90) == []
    el += 2
    lost = rig.step(w, s=2.0, el=el, trainer_power=200, trainer_cadence=90)
    assert [d["sensor"] for d in lost] == ["hr"] and lost[0]["why"] == "no data"
    assert w.missing() == ["hr"]
    el += 1
    assert rig.step(w, el=el, trainer_power=200, trainer_cadence=90, hr=141) == []   # back
    assert w.events == [{"sensor": "hr", "why": "no data", "el": 11.0, "s": 1.0}]
    assert w.missing() == []


def test_a_disconnect_is_a_dropout_at_once_and_the_trainer_is_named_once():
    rig = Rig()
    w = SensorWatch(rig.dm, after_s=5.0, clock=rig.clock)
    rig.step(w, el=1, trainer_power=200, trainer_cadence=90, hr=140)
    rig.dm.devices["trainer"].state = "connecting"          # dropped, reconnecting
    lost = rig.step(w, el=2, hr=140)
    assert [(d["sensor"], d["why"]) for d in lost] == [("trainer", "disconnected")]   # not power + cadence too
    assert w.missing() == ["cadence", "power"]
    rig.dm.devices["trainer"].state = "connected"
    assert rig.step(w, el=3, trainer_power=180, trainer_cadence=85, hr=140) == []
    assert [(e["sensor"], e["why"]) for e in w.events] == [("trainer", "disconnected")]


def test_a_device_removed_on_purpose_is_not_warned_about():
    rig = Rig()
    w = SensorWatch(rig.dm, after_s=3.0, clock=rig.clock)
    rig.step(w, el=1, trainer_power=200, hr=140)
    del rig.dm.devices["hr"]
    for i in range(10):
        assert rig.step(w, el=2 + i, trainer_power=200) == []
    assert w.events == []


def test_a_power_meter_dropout_names_power_and_is_closed_at_the_end():
    rig = Rig(("trainer", "power"))
    w = SensorWatch(rig.dm, after_s=3.0, clock=rig.clock)
    rig.step(w, el=1, trainer_power=200, pm_power=210, pm_cadence=90)
    for i in range(5):
        lost = rig.step(w, el=2 + i, trainer_power=200)
    assert sorted(d["sensor"] for d in lost) == ["cadence", "power"]
    w.finish(10.0)
    assert {e["sensor"] for e in w.events} == {"power", "cadence"} and not w.active


def test_watch_tolerates_devices_without_metrics():
    class Bare:
        def readings(self):
            return {"power": 0, "cadence": 0, "hr": 0}
    w = SensorWatch(Bare())
    assert w.update(1.0) == [] and w.missing() == []


# ----------------------------------------------------------- auto-pause --
def test_auto_pause_after_the_delay_and_resume_when_pedalling():
    a = AutoPause(True, 3.0)
    el = 0.0
    for _ in range(12):                      # 3 s stopped: not yet
        el += DT
        assert not a.update(DT, 0.0, 0.0, 0.0, el)
    el += DT
    assert a.update(DT, 0.0, 0.0, 0.0, el)    # past 3 s: paused
    for _ in range(8):
        el += DT
        assert a.update(DT, 0.0, 2.0, 0.0, el)    # a few watts of noise do not resume it
    assert a.paused_s == pytest.approx(2.0)
    assert not a.update(DT, 0.0, 80.0, 30.0, el + DT)   # pedalling again
    assert len(a.events) == 1 and a.events[0]["s"] == pytest.approx(2.0)


def test_auto_pause_off_or_blocked_never_pauses():
    for a, why in ((AutoPause(False, 3.0), None), (AutoPause(True, 3.0), "race")):
        for i in range(100):
            assert not a.update(DT, 0.0, 0.0, 0.0, i * DT, why)
        assert a.still_s > 3.0 and a.paused_s == 0


class Legs:
    """Readings the test sets: the rider pedals or stops."""
    trainer = None

    def __init__(self):
        self.power, self.cadence = 200.0, 90.0

    def readings(self):
        return {"power": self.power, "cadence": self.cadence, "hr": 0}


def ride(sess, seconds):
    for _ in range(int(round(seconds / DT))):
        sess.tick(DT)


def stop_until_still(sess, legs):
    legs.power, legs.cadence = 0.0, 0.0
    while sess.speed >= 0.5 or not sess.autopause.paused:   # coast to a stop, then 3 s
        sess.tick(DT)


def test_moving_time_avg_power_and_samples_with_an_auto_pause(tmp_path):
    legs = Legs()
    sess = RideSession(straight(), Settings(), legs, tmp_path)
    sess.state, sess.started_at = "riding", 1_765_000_000.0
    ride(sess, 60)
    stop_until_still(sess, legs)
    stopped_at = sess.elapsed
    moving_at_pause, n_samples = sess.moving, len(sess.samples)
    ride(sess, 30)                                   # 30 s at a standstill
    assert sess.autopause.paused and sess.moving == moving_at_pause
    assert len(sess.samples) == n_samples            # nothing recorded while auto-paused
    assert sess.snapshot()["clock"] == pytest.approx(sess.elapsed - sess.autopause.paused_s, abs=0.1)
    legs.power, legs.cadence = 200.0, 90.0
    sess.tick(DT)
    assert not sess.autopause.paused
    ride(sess, 60)
    s = sess.summary()
    assert s["elapsed_s"] == pytest.approx(stopped_at + 30 + 60 + DT, abs=0.3)
    assert s["paused_s"] == pytest.approx(30, abs=0.3) and s["auto_pauses"] == 1
    assert s["moving_s"] < s["elapsed_s"] - 29
    # the average is over moving time: coasting down counts, the 30 s stop does not
    assert s["avg_power"] == round(sess.energy_j / sess.power_s)
    assert sess.power_s == pytest.approx(s["moving_s"], abs=0.3)
    assert s["avg_power"] > round(sess.energy_j / s["elapsed_s"]) + 5
    assert all(x["power"] == 0 or x["power"] == 200 for x in sess.samples)
    assert sum(1 for x in sess.samples if x["power"] == 0) < (stopped_at - 60) + 2   # coasting only


def test_the_workout_timer_stops_while_auto_paused_also_in_erg(tmp_path):
    zwo = """<workout_file><name>W</name><workout><SteadyState Duration="600" Power="0.8"/>
      <SteadyState Duration="300" Power="0.5"/></workout></workout_file>"""
    legs = Legs()
    sess = RideSession(straight(), Settings(), legs, tmp_path, workout=Workout(parse_zwo(zwo)))
    assert sess.workout_erg
    sess.state = "riding"
    ride(sess, 20)
    stop_until_still(sess, legs)
    t0 = sess.workout_t
    ride(sess, 40)
    assert sess.workout_t == t0 and sess.snapshot()["workout"]["t"] == pytest.approx(t0, abs=0.1)
    legs.power, legs.cadence = 160.0, 90.0
    ride(sess, 10)
    assert sess.workout_t == pytest.approx(t0 + 10, abs=0.01)


def test_plain_erg_mode_auto_pauses_too(tmp_path):
    legs = Legs()
    sess = RideSession(straight(), Settings(), legs, tmp_path, mode="erg", erg_watts=150)
    sess.state = "riding"
    ride(sess, 10)
    stop_until_still(sess, legs)
    assert sess.snapshot()["auto_pause"]["paused"]


def test_never_auto_pauses_in_a_race_or_a_group_ride(tmp_path):
    for setup, why in ((lambda s: setattr(s, "race_event_id", "0123456789ab"), "race"),
                       (lambda s: setattr(s, "group_ride", True), "group")):
        legs = Legs()
        legs.power = legs.cadence = 0.0
        sess = RideSession(straight(), Settings(), legs, tmp_path)
        setup(sess)
        sess.state = "riding"
        ride(sess, 20)
        snap = sess.snapshot()
        assert not snap["auto_pause"]["paused"] and snap["auto_pause"]["off_because"] == why
        assert snap["auto_pause"]["still_s"] > 3       # the HUD says why it did not pause
        assert sess.summary()["auto_pauses"] == 0


def test_auto_pause_setting_off(tmp_path):
    legs = Legs()
    legs.power = legs.cadence = 0.0
    s = Settings()
    s.update({"auto_pause": False})
    sess = RideSession(straight(), s, legs, tmp_path)
    sess.state = "riding"
    ride(sess, 20)
    assert not sess.autopause.paused and sess.workout_t == pytest.approx(20)


def test_manual_pause_still_works_and_resets_auto_pause(tmp_path):
    legs = Legs()
    sess = RideSession(straight(), Settings(), legs, tmp_path)
    sess.state = "riding"
    stop_until_still(sess, legs)
    sess.pause()
    assert sess.state == "paused" and not sess.autopause.paused
    el = sess.elapsed
    ride(sess, 5)
    assert sess.elapsed == el                       # a manual pause stops everything

    async def go():
        await sess.start()
        assert sess.state == "riding" and sess.autopause.still_s == 0
        await sess.stop()
    asyncio.run(go())


def test_dropouts_are_saved_flagged_in_samples_and_left_out_of_np(tmp_path, monkeypatch):
    import types
    from simbici.ble import devices as devmod
    rig = Rig(("trainer",))
    monkeypatch.setattr(devmod, "time", types.SimpleNamespace(monotonic=rig.clock))   # readings age by it too
    sess = RideSession(straight(), Settings(), rig.dm, tmp_path)
    sess.sensors.clock = rig.clock
    sess.state, sess.started_at = "riding", 1_765_000_000.0

    def go(seconds, power):
        for _ in range(int(seconds / DT)):
            rig.clock.t += DT
            rig.send(trainer_power=power, trainer_cadence=90)
            sess.tick(DT)
    go(60, 250.0)
    rig.dm.devices["trainer"].state = "connecting"   # the trainer drops for 20 s
    for _ in range(int(20 / DT)):
        rig.clock.t += DT
        sess.tick(DT)
    snap = sess.snapshot()
    assert [d["sensor"] for d in snap["dropouts"]] == ["trainer"]
    rig.dm.devices["trainer"].state = "connected"
    go(60, 250.0)
    assert sess.snapshot()["dropouts"] == []
    s = sess.summary()
    assert s["dropouts"] == [{"sensor": "trainer", "why": "disconnected", "el": pytest.approx(60.25, abs=0.3),
                              "s": pytest.approx(20, abs=0.6)}]
    assert any("power" in x.get("gap", ()) for x in sess.samples)
    assert s["np"] == 250                     # the dropout's zeros don't drag NP down
    sess.save()
    doc = json.loads((tmp_path / f"{sess.activity_id}.json").read_text(encoding="utf-8"))
    assert doc["summary"]["dropouts"][0]["sensor"] == "trainer"


# -------------------------------------------------------- the simulator --
def test_sim_trainer_stops_pedalling_and_goes_silent():
    from simbici.ble.devices import Metrics
    t = SimTrainer(Metrics())
    t.pedalling = False
    for _ in range(20):
        p, c = t.step(0.5)
    assert p == 0 and c == 0
    t.pedalling = True
    for _ in range(20):
        p, c = t.step(0.5)
    assert p > 50 and c > 50


# ------------------------------------------------------- server commands --
def test_sim_command_drives_the_simulators_and_refuses_real_devices(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    import simbici.server as server

    async def go():
        core = server.App(sim=True)
        await core.autoconnect()
        try:
            assert await core.command({"cmd": "sim", "pedal": False}) is None
            assert core.devices.trainer.pedalling is False
            await core.command({"cmd": "sim", "role": "hr", "dropout_s": 5})
            assert core.devices.devices["hr"].silent_until > 0
            reply = await core.command({"cmd": "sim", "role": "power", "pedal": True})
            assert reply["type"] == "error"
        finally:
            await core.devices.close()
    asyncio.run(go())


# ----------------------------------------------- with ERG easing and epochs --
def test_auto_pause_releases_erg_and_resumes_eased_from_a_standstill(tmp_path):
    from simbici.route import build_route
    sess = RideSession(straight(), Settings(), DeviceManager(), tmp_path, mode="erg", erg_watts=250)
    sent = []

    class Tr:
        controllable, state, epoch = True, "connected", 1

        async def set_target_power(self, w):
            sent.append(w)

        async def set_grade(self, *a):
            sent.append(("grade",) + a)

        def observe_ride(self, *a):
            pass
    sess.devices.devices["trainer"] = Tr()
    sess.state = "riding"
    clock = {"t": 0.0}
    sess.clock = lambda: clock["t"]

    async def drive(seconds, power, cadence):
        sess.devices.readings = lambda: {"power": power, "cadence": cadence, "hr": 0}
        for _ in range(round(seconds / DT)):
            clock["t"] += DT
            sess.tick(DT)
            await sess._drive_trainer()
            await asyncio.sleep(0)

    async def go():
        await drive(2, 250, 90)
        assert sent and sent[-1] == 250
        sess.speed = 0.0
        await drive(4, 0, 0)                       # stopped: auto-paused
        assert sess.autopause.paused
        await sess._release_task
        assert sent[-1][0] == "grade" and sent[-1][1] == 0.0     # resistance off, ERG off
        n = len(sent)
        await drive(5, 0, 0)
        assert len(sent) == n                      # nothing sent while auto-paused
        await drive(DT, 60, 30)                    # pedalling again: resumes, ERG eased from the floor
        assert not sess.autopause.paused
        assert isinstance(sent[-1], (int, float)) and sent[-1] < 250
        await drive(20, 250, 90)
        assert sent[-1] == 250                     # and back to the full target
    asyncio.run(go())


def test_a_reconnect_between_two_looks_is_still_recorded_once():
    rig = Rig()
    rig.dm.devices["trainer"].epoch = 1
    w = SensorWatch(rig.dm, after_s=5.0, clock=rig.clock)
    rig.step(w, el=1, trainer_power=200, trainer_cadence=90, hr=140)
    rig.dm.devices["trainer"].epoch = 2          # dropped and came back within a tick
    assert rig.step(w, el=2, trainer_power=200, trainer_cadence=90, hr=140) == []
    rig.step(w, el=3, trainer_power=200, trainer_cadence=90, hr=140)
    assert w.events == [{"sensor": "trainer", "why": "disconnected", "el": 2.0, "s": 0.0}]


def test_a_cadence_sensor_is_watched_on_its_own():
    rig = Rig(("trainer", "cadence"))
    w = SensorWatch(rig.dm, after_s=3.0, clock=rig.clock)
    rig.step(w, el=1, trainer_power=200, trainer_cadence=88, cad_cadence=90)
    rig.dm.devices["cadence"].state = "connecting"
    lost = rig.step(w, el=2, trainer_power=200, trainer_cadence=88)
    assert [(d["sensor"], d["why"]) for d in lost] == [("cadence", "disconnected")]


def test_a_ride_held_by_a_failed_save_is_not_auto_paused(tmp_path):
    legs = Legs()
    sess = RideSession(straight(), Settings(), legs, tmp_path)
    sess.state = "riding"
    ride(sess, 5)
    stop_until_still(sess, legs)
    assert sess.autopause.paused

    def broken():
        raise OSError("disk full")
    sess.save = broken
    assert asyncio.run(sess.stop()) is None
    snap = sess.snapshot()
    assert snap["state"] == "paused" and snap["save_error"] and not snap["auto_pause"]["paused"]
    assert "paused_s" in sess.summary() and sess.summary()["auto_pauses"] == 1


# ------------------------------------------------------------- devices panel --
def test_readings_say_each_devices_latest_number_and_its_age():
    rig = Rig(roles=("trainer", "hr", "power", "controls"))
    w = SensorWatch(rig.dm, after_s=5.0, clock=rig.clock)
    assert w.readings() == {"trainer": {"age": None, "value": None}, "hr": {"age": None, "value": None},
                            "power": {"age": None, "value": None}}   # a controller sends no readings
    rig.send(trainer_power=201.6, trainer_cadence=88, hr=141, pm_cadence=90)
    assert w.readings()["trainer"] == {"age": 0.0, "value": 202}
    rig.clock.t += 3.25
    rig.send(trainer_cadence=89)
    assert w.readings() == {"trainer": {"age": 0.0, "value": None}, "hr": {"age": 3.2, "value": None},
                            "power": {"age": 3.2, "value": None}}   # power and HR stopped 3.25 s ago: no number
    rig.send(trainer_power=180, hr=150)
    assert w.readings()["trainer"] == {"age": 0.0, "value": 180} and w.readings()["hr"] == {"age": 0.0, "value": 150}


def test_a_speed_only_sensor_has_readings():
    rig = Rig(roles=("trainer", "cadence"))
    w = SensorWatch(rig.dm, after_s=5.0, clock=rig.clock)
    rig.send(cad_speed=8.3)
    assert w.readings()["cadence"] == {"age": 0.0, "value": None}


def test_devices_panel_js():
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("node"):
        pytest.skip("node not installed")
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run(["node", str(root / "tests/js/ride-devices.test.mjs")], capture_output=True, text=True,
                       timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
