"""A ride on the velodrome: a RideSession (simbici/session.py) with a fixed gear, track bike
physics, an event clock and whatever else is on the track (the derny).

The trainer:
  * The track is flat to the trainer: the banking is never sent as a grade.
  * The fixed gear works like a virtual gear that never shifts: the trainer resists as if the
    chain were on chainring x sprocket (equivalent grade, session.py), so the same cadence
    means the same speed as on the real bike, for the whole ride.
  * Drafting (behind the derny) lowers the air drag in the force the trainer resists with.
    It travels in the grade sent, like every other part of the virtual road (the air drag
    coefficient sent stays the rider's own, so trainers that ignore it feel the same): on the
    derny's wheel at 50 km/h the trainer goes slightly downhill.
  * Inertia: on the road a trainer's flywheel stands in for the mass of rider and bike. In a
    standing start that mass is most of the effort, so part of it (``inertia``, 0..1) is added
    to the resistance while you accelerate, and taken off while you slow.

Fixed gear, no coasting: the cadence shown is the gear's (speed / development) and the 3D
rider never freewheels. If your legs stop while the bike is still going (the trainer reports
the cadence), the virtual bike slows as if you were resisting the pedals.

ERG (a workout on a free ride, ERG on): the trainer holds the power whatever your legs do, so
the fixed gear cannot tie your cadence to the speed any more. The speed still comes from the
power (the physics); the cadence shown is your real one, from the sensor, and the legs never
brake the bike. The gear-derived cadence would be a number your legs are not doing.

Workouts: on a free ride, exactly as on the road (RideSession's workout, ERG or by feel). On
the derny, the workout sets the derny's speed (power_pace.py) and ERG is off: your power comes
from holding the wheel, which is the point of riding behind a derny.

Bunch races (races.py, bunch.py): you start in the bunch on your drawn place; the bots ride
after your tick and the officials score what happened. In a bunch the shelter changes every
time you move in or out of a wheel, so what the trainer resists with follows the drag more
slowly than the physics does (TRAINER_DRAFT_S): the resistance eases in and out instead of
jerking. Once you are over the line, out (elimination) or stop, the bots race the rest out
without you so the result has everyone's place.
"""
from __future__ import annotations

import logging
import math
import re
from pathlib import Path
from typing import Optional

from ..ble.protocol import SIM_GRADE_MAX, SIM_GRADE_MIN
from ..physics import G, BikeModel
from ..route import Route
from ..session import TRAINER_CRR, RideSession
from . import derny as dernies
from . import events as track_events
from .bunch import Bunch
from .field import BIKE_M, Field, Rider
from .races import RaceSpec
from .gearing import Gear
from . import power_pace
from .records import better
from .velodrome import Velodrome, standard

log = logging.getLogger("simbici.track")

# track bike defaults: a track position on a track bike, wooden boards, still indoor air
DEFAULTS = {"cda": 0.22, "crr": 0.0025, "inertia": 0.5, "bike_kg": 7.5}
RANGES = {"cda": (0.12, 0.45), "crr": (0.0015, 0.006), "inertia": (0.0, 1.0), "bike_kg": (5.0, 12.0)}
MAX_LANE = 6.5            # up to the rail
LANE_RATE = 1.0           # m/s across the track
PUSH_BW = 2.2             # standing on the pedals: about this many times body weight
CRANK_M = 0.170
BRAKE_SLACK = 1.15        # legs this much slower than the wheel (and 1 m/s) before it brakes
BRAKE_RATE = 1.2          # 1/s: how quickly the legs bring the bike down to their speed
TRAINER_DRAFT_S = 2.5     # bunch races: the trainer's air drag follows the shelter this slowly


def clean_settings(d) -> dict:
    """Track settings (settings.json "track"), with defaults for anything missing or wrong."""
    d = d if isinstance(d, dict) else {}
    out = {}
    for k, v in DEFAULTS.items():
        lo, hi = RANGES[k]
        try:
            x = float(d.get(k, v))
        except (TypeError, ValueError):
            x = v
        out[k] = max(lo, min(hi, x)) if math.isfinite(x) else v
    return out


class TrackBike(BikeModel):
    """The physics of BikeModel with two track things: at a standstill the push is limited by
    what the legs can put through the gear (a big gear starts slowly), and the legs on a
    fixed gear can hold the bike back (``legs_speed``)."""

    def __init__(self, *a, max_drive_n: float = 1e9, **kw):
        super().__init__(*a, **kw)
        self.max_drive_n = max_drive_n
        self.legs_speed: Optional[float] = None     # what the cadence says, when known
        self.held = False                           # in the start gate

    def step(self, v: float, power_w: float, grade_pct: float, dt: float, altitude_m: float = 0.0,
             wind: float = 0.0) -> float:   # indoors: no wind
        if self.held:
            return 0.0
        m_eff = self.mass_kg + self.wheel_inertia_kg
        n = max(1, int(math.ceil(dt / 0.05)))
        h = dt / n
        for _ in range(n):
            drive = 0.0 if power_w <= 0 else min(self.max_drive_n, power_w * self.efficiency / max(v, 0.5))
            f = drive - self.resist_force(v, grade_pct, altitude_m)
            legs = self.legs_speed
            if legs is not None and v > legs * BRAKE_SLACK + 1.0:     # resisting the pedals
                f -= m_eff * (v - legs) * BRAKE_RATE
            v = max(0.0, v + f / m_eff * h)
        return v


class TrackSession(RideSession):
    def __init__(self, settings, devices, activities_dir: Path, event: track_events.EventSpec,
                 gear: Gear, track_settings: Optional[dict] = None,
                 derny_plan: Optional[dernies.DernyPlan] = None, pb: Optional[dict] = None,
                 velodrome: Optional[Velodrome] = None, workout=None, erg: bool = True):
        self.velo = velodrome or standard()
        self.event = event
        self.fixed_gear = gear
        self.track_cfg = clean_settings(track_settings)
        self.start_s = event.start_s(self.velo)
        name = f"Velodrome · {track_events.NAMES.get(event.id, event.id)}"
        route = Route(self.velo.route_data(self.start_s, name=name, rid=f"track-{event.key}"))
        super().__init__(route, settings, devices, activities_dir, mode="sim", workout=workout)
        cfg = self.track_cfg
        mass = settings.rider_weight_kg + cfg["bike_kg"]
        wheel_r = 2.1 / (2 * math.pi)
        max_push = PUSH_BW * settings.rider_weight_kg * G * CRANK_M / (gear.ratio * wheel_r)
        self.bike = TrackBike(mass_kg=mass, cda=cfg["cda"], crr=cfg["crr"],
                              efficiency=settings.drivetrain_efficiency, max_drive_n=max_push)
        self.base_cda, self.base_crr = self.bike.cda, self.bike.crr
        self.gear = None             # no virtual gears (and no gear line in the ride's chart)
        self.pb = pb
        self.timer = track_events.EventTimer(event, (pb or {}).get("trace"))
        self.pos = 0.0               # metres along the black line since the start
        self.lane = self.lane_target = 0.0
        self.accel = 0.0             # smoothed virtual acceleration (m/s^2), for the inertia
        self._shelter = 0.0
        self.cues: list[dict] = []   # what just happened, for the HUD (start, split, sprint...)
        self._cue_n = 0
        self.max_speed = 0.0
        self.saw_cadence = False
        self.lap_times: list[float] = []     # every lap since the start, seconds
        self._lap_start = 0.0
        self.derny: Optional[dernies.Derny] = None
        self.field = Field()
        self.pace: Optional[power_pace.PowerPace] = None
        self.minutes = float(event.options.get("minutes") or 0) if event.id == "free" else 0.0
        if event.id == "derny":
            self.derny = dernies.Derny(derny_plan or dernies.DernyPlan(), self.velo.length)
            if self.derny.plan.laps:
                self.derny.ends_at = self.derny.plan.laps * self.velo.length
            self.minutes = self.derny.plan.minutes
            self.field.others.append(self.derny)
            if self.derny.plan.target != "speed":
                self._power_pace()
        if self.workout is not None:
            # on the derny the wheel sets your power; on a free ride, ERG as you chose
            self.workout_erg = bool(erg) and self.derny is None
        self.bunch: Optional[Bunch] = None
        self.trainer_cda = self.base_cda      # the drag the trainer feels (eased in races)
        if event.race:
            spec = RaceSpec.clean(event.id, event.options)
            self.bunch = Bunch(spec, self.velo, float(settings.ftp_w), self.timer.go_at or 0.0,
                               me_name=(getattr(settings, "rider_name", "") or "You")[:24])
            front, lane = self.bunch.me_start
            self.pos = front - BIKE_M / 2       # your drawn place on the start line
            self.lane = self.lane_target = lane
            self.field = self.bunch.field

    # ------------------------------------------------- the derny by power ---
    def _power_pace(self) -> None:
        """The derny's pace from a power target: zone 2 / % FTP, or the workout's steps."""
        plan, b, eff = self.derny.plan, self.bike, self.settings.drivetrain_efficiency
        rho = b.air_density(0)
        shelter = power_pace.ON_WHEEL_SHELTER

        def solve(w: float) -> float:
            return power_pace.speed_for_power(w, b.mass_kg, self.base_cda, self.base_crr, shelter, eff, rho)

        def model(kmh: float) -> float:
            return power_pace.power_needed(kmh / 3.6, b.mass_kg, self.base_cda, self.base_crr, shelter, eff, rho)

        ftp = float(self.settings.ftp_w)
        upcoming = None
        if plan.target == "workout" and self.workout is not None:
            target, upcoming = self._workout_power, self._workout_next
            self.derny.accel_up, self.derny.accel_down = power_pace.WORKOUT_ACCEL_UP, power_pace.WORKOUT_ACCEL_DOWN
        else:
            frac = plan.ftp_pct / 100.0 if plan.ftp_pct else power_pace.zone2_fraction(self.settings)
            self.target_w = round(frac * ftp)
            target = lambda t: self.target_w      # noqa: E731
        self.pace = power_pace.PowerPace(solve, target, upcoming, cruise=plan.cruise,
                                         lap_m=self.velo.length, model_power=model)
        self.derny.pace_kmh = self.pace.update(0.0, 0.0, 0.0, 0.0, False)

    def _workout_power(self, t: float) -> Optional[float]:
        """The workout's target (W) at ride time t (its own clock runs with the ride's)."""
        w = self.workout
        wt = self.workout_t + (t - self.elapsed)
        i, seg, into = w.at(max(0.0, wt))
        if seg is None:
            return None
        frac = seg.target(into)
        return None if frac is None else frac * self.settings.ftp_w * self.workout_scale

    def _workout_next(self, t: float) -> Optional[tuple]:
        """(seconds to the next step, its watts, its label, a key) for the warning cue."""
        w = self.workout
        i, seg, into = w.at(max(0.0, self.workout_t + (t - self.elapsed)))
        if seg is None or i + 1 >= len(w.segments):
            return None
        nxt = w.segments[i + 1]
        watts = None if nxt.kind == "free" else nxt.start * self.settings.ftp_w * self.workout_scale
        return seg.duration - into, watts, nxt.label or "", i + 1

    def erg_active(self) -> bool:
        """The trainer holds a power (a workout in ERG, or ERG mode on a free ride)."""
        if self.workout is not None:
            return self.workout_erg and not self.workout_target()[1].get("done")
        return self.mode == "erg"

    # ------------------------------------------------------ the trainer ---
    # The ride loop and the server set draft_target from group riders and pacers; on the
    # track the shelter comes from the field (the derny), so those settings are ignored.
    @property
    def draft_target(self) -> float:
        return getattr(self, "_shelter", 0.0)

    @draft_target.setter
    def draft_target(self, value: float) -> None:
        pass

    @property
    def gear_ratio(self) -> float:
        return self.fixed_gear.ratio

    def shift(self, delta: int) -> None:
        """A fixed gear: no shifting."""

    def set_mode(self, mode: str, watts: Optional[float] = None) -> None:
        """ERG only on a free ride; in the events and behind the derny the trainer always
        simulates the track."""
        if self.event.id == "free":
            super().set_mode(mode, watts)

    def no_autopause_reason(self) -> Optional[str]:
        return "track"

    def corner_braking(self) -> bool:
        """The bends are banked for full speed: no braking for them."""
        return False

    def road_force(self, grade: float, v: float) -> float:
        """Force (N) at road speed v on the track: rolling on the boards, part of the force
        that accelerates rider and bike (``inertia``), and air drag with the shelter. The
        grade is always 0: the banking is not a slope along the track. In a bunch race the
        shelter comes in eased (trainer_cda)."""
        b = self.bike
        inertia = self.track_cfg["inertia"] * b.mass_kg * self.accel
        cda = self.trainer_cda if self.bunch is not None else b.cda
        return b.mass_kg * G * b.crr + inertia + 0.5 * b.air_density(0) * cda * v * v

    def trainer_params(self, grade: float, v_t: Optional[float] = None) -> tuple[float, float, float]:
        """Always the equivalent grade (session.py), whatever the virtual_shifting setting:
        the fixed gear, the drafting and the inertia all travel in the grade, which every
        FTMS trainer honours."""
        s = self.settings
        g = self.equivalent_grade(0.0, self.trainer_speed() if v_t is None else v_t)
        g = max(SIM_GRADE_MIN, min(SIM_GRADE_MAX, g))
        g = max(s.min_trainer_grade, min(s.max_trainer_grade, g))
        return g, TRAINER_CRR, self.trainer_cw()

    # ----------------------------------------------------------- riding ---
    def me(self) -> Rider:
        return Rider(self.pos, self.lane, self.speed, self.velo.length)

    def set_lane(self, delta: float = 0.0, lane: Optional[float] = None) -> None:
        """Ride higher (+) or lower (-) on the track; 0 is the black line."""
        want = float(self.lane_target + delta if lane is None else lane)
        if math.isfinite(want):
            self.lane_target = max(0.0, min(MAX_LANE, want))

    def attack(self) -> bool:
        """Start the gain-a-lap drill (derny sessions with it switched on)."""
        if self.derny is None or self.state != "riding":
            return False
        return self.derny.start_attack(self.me(), self.elapsed)

    def gear_cadence(self) -> float:
        return self.fixed_gear.cadence(self.speed)

    def tick(self, dt: float) -> None:
        if self.state != "riding":
            return
        t0, p0, d0, v0 = self.elapsed, self.pos, self.distance, self.speed
        holding = self.timer.holding(t0 + dt / 2)     # the gate opens on the nearest tick
        self.bike.held = holding
        cad = self.devices.readings().get("cadence") or 0.0
        if cad > 0:
            self.saw_cadence = True
        # legs on a fixed gear: only with a cadence reading (a power meter alone can't tell),
        # and not in ERG (the trainer holds the power whatever the legs do)
        self.bike.legs_speed = (self.fixed_gear.speed(cad) if self.saw_cadence and not holding
                                and not self.erg_active() else None)
        self._shelter = 0.0 if holding else self.field.shelter(self.me())
        # move up or down the track
        dl = self.lane_target - self.lane
        self.lane += max(-LANE_RATE * dt, min(LANE_RATE * dt, dl))
        ratio = self.velo.lane_ratio(self.lane)
        # the ride ends at the event's end: the session's finish, in metres ridden at this lane
        rem = self.timer.remaining_m(self.pos)
        if self.derny is not None and self.derny.ends_at is not None:
            rem = max(0.0, self.derny.ends_at - self.pos)
        if self.bunch is not None:       # over the line with your front wheel
            rem = max(0.0, self.bunch.finish_front() - BIKE_M / 2 - self.pos)
        self.finish_at = self.distance + rem / ratio if rem is not None else None
        super().tick(dt)
        if self.state not in ("riding", "finished"):
            return
        t1 = self.elapsed
        self.pos = p0 + (self.distance - d0) * ratio
        raw = p0 + self.speed * (t1 - t0) * ratio          # unclamped, to time the finish line
        power = self.devices.readings().get("power") or 0.0
        if t1 > t0:
            a = (self.speed - v0) / (t1 - t0)
            self.accel += (max(-3.0, min(4.0, a)) - self.accel) * min(1.0, (t1 - t0) * 2.0)
        self.max_speed = max(self.max_speed, self.speed)
        end = max(self.pos, raw) if self.state == "finished" else self.pos
        L = self.velo.length
        for k in range(self.velo.laps_done(p0, L) + 1, self.velo.laps_done(end, L) + 1):
            tc = track_events.cross_time(t0, p0, t1, end, k * L)
            self.lap_times.append(round(tc - self._lap_start, 3))
            self._lap_start = tc
        for ev in self.timer.update(t0, p0, t1, end, power):
            self._cue(ev)
        if self.derny is not None:
            if self.pace is not None:
                me = self.me()
                # the gap now: you have moved for this tick, the derny moves in field.tick below
                gap = self.derny.gap(me) + self.derny.speed * (t1 - t0)
                on = self.derny.mode in ("pace", "pickup") and 0.0 <= gap <= dernies.ON_WHEEL_M
                self.derny.pace_kmh = self.pace.update(t1 - t0, t1, power, self.derny.speed * 3.6, on)
                for c in self.pace.take_cues():
                    self._cue(c)
            self.field.tick(t1 - t0, self.me(), t1)
            for c in self.derny.take_cues():
                self._cue({"kind": c})
        if self.bunch is not None:
            half = BIKE_M / 2
            for c in self.bunch.step(t0, t1, p0 + half, end + half, self.lane, self.speed):
                self._race_cue(c)
            me = self.bunch.score.entries["me"]
            if self.state == "riding" and (self.bunch.score.over or not me.active):
                self.state = "finished"
            self.trainer_cda += (self.bike.cda - self.trainer_cda) * min(1.0, (t1 - t0) / TRAINER_DRAFT_S)
        # by time: the hour, or a free ride or derny session in minutes
        mins = self.minutes
        if self.state == "riding" and (self.timer.finished or (mins and self.ride_clock >= mins * 60)):
            self.state = "finished"

    def _race_cue(self, c: dict) -> None:
        """The race's cues the HUD shows: yours, and everyone's eliminations and lap gains."""
        if c["kind"] in ("points", "finished", "relegated", "chase", "let_go") and not c.get("me"):
            return
        self._cue(c)

    def _cue(self, ev: dict) -> None:
        self._cue_n += 1
        self.cues.append({"n": self._cue_n, **ev})
        del self.cues[:-8]

    # --------------------------------------------------------- reporting ---
    def track_state(self) -> dict:
        L = self.velo.length
        t = self.elapsed
        laps_done = self.velo.laps_done(self.pos, L)
        total = self.timer.spec.total_m
        if self.derny is not None and self.derny.ends_at is not None:
            total = self.derny.ends_at
        laps = math.ceil(total / L - 1e-9) if total else None
        me = self.me()
        out = {
            "event": self.event.id, "key": self.event.key, "options": self.event.options,
            "phase": self.timer.phase(t), "start_s": round(self.start_s, 3),
            "pos": round(self.pos, 2), "s": round((self.start_s + self.pos) % L, 2),
            "lane": round(self.lane, 2), "lap": laps_done + 1, "laps": laps,
            "laps_to_go": None if laps is None else max(0, laps - laps_done),
            "lap_time": round(t - self._lap_start, 2), "last_lap": self.lap_times[-1] if self.lap_times else None,
            "countdown": round(self.timer.go_at - t, 1) if self.timer.holding(t) else None,
            "clock": None if (c := self.timer.clock(t)) is None else round(c, 3),
            "to_go_m": None if (r := self.timer.remaining_m(self.pos)) is None else round(r, 1),
            "timed_to_go_m": self._timed_to_go(),
            "time_left_s": self._time_left(t),
            "splits": self.timer.splits[-6:], "vs_pb": None if (v := self.timer.vs_pb(t, self.pos)) is None else round(v, 2),
            "pb_ahead_m": None if (m := self.timer.pb_metres_ahead(t, self.pos)) is None else round(m, 1),
            "ghost_pos": None if (g := self.timer.ghost_pos(t)) is None else round(g, 2),
            "pb": {k: self.pb.get(k) for k in ("time_s", "distance_m")} if self.pb else None,
            "gear": self.fixed_gear.info(), "cadence_gear": round(self.gear_cadence()),
            "sensor_cadence": round(self.devices.readings().get("cadence") or 0.0),
            "shelter": round(self.draft * 100), "cues": self.cues,
            "lean": round(self.velo.lean((self.start_s + self.pos) % L, self.speed, self.lane), 1),
        }
        if self.derny is not None:
            out["derny"] = self.derny.state(me)
            out["derny"]["target"] = self.derny.plan.target
            if self.pace is not None:
                out["derny"]["power"] = self.pace.state(t)
        if self.minutes:
            out["time_left_s"] = round(max(0.0, self.minutes * 60 - self.ride_clock), 1)
        if self.bunch is not None:
            race = out["race"] = self.bunch.state()
            if out["phase"] == "open":
                out["phase"] = "done" if race["over"] or self.state == "finished" else "race"
            out["lap"], out["laps"], out["laps_to_go"] = race["lap"], race["laps"], race["laps_to_go"]
            out["to_go_m"] = round(max(0.0, self.bunch.finish_front() - BIKE_M / 2 - self.pos), 1)
            if self.bunch.derny is not None and not self.bunch.derny.gone:
                race["derny"]["gap_m"] = round(self.bunch.derny.pos - self.bunch.derny.length - (self.pos + BIKE_M / 2), 1)
        out["erg"] = self.erg_active()
        return out

    def _timed_to_go(self) -> Optional[float]:
        sp = self.timer.spec
        if sp.timed_m is None:
            return None
        if self.timer.finished:
            return 0.0
        return round(min(sp.timed_m, sp.timed_m - (self.pos - self.timer.start_pos)), 1)

    def _time_left(self, t: float) -> Optional[float]:
        d = self.timer.spec.duration_s
        c = self.timer.clock(t)
        if d is None:
            return None
        return round(d - (c or 0.0), 1)

    def snapshot(self) -> dict:
        snap = super().snapshot()
        # a fixed gear: the legs turn with the wheel (the HUD, the sounds and the 3D rider);
        # in ERG the legs are free of the speed, so it is the sensor's cadence
        cad = self.devices.readings().get("cadence") or 0.0
        snap["cadence"] = round(cad) if self.erg_active() and cad > 0 else round(self.gear_cadence())
        snap["track"] = self.track_state()
        return snap

    def result(self) -> Optional[dict]:
        return self.timer.result()

    def race_result(self) -> Optional[dict]:
        """The bunch race's result: once the ride is over the bots race the rest out without
        you first (before that, as it stands: a summary during the ride, for the HUD)."""
        if self.bunch is None:
            return None
        if self.state == "finished" and not self.bunch.score.over and not self.bunch.closed:
            self.bunch.finish()
        return self.bunch.result()

    def summary(self) -> dict:
        s = super().summary()
        s["activity_type"] = "track"
        if not (self.workout_erg if self.workout is not None else self.mode == "erg"):   # in ERG: the sensor's
            s["avg_cadence"] = round(self.fixed_gear.cadence(s["distance_m"] / s["moving_s"])) if s.get("moving_s") else 0
        s["track"] = {
            "event": self.event.id, "key": self.event.key, "options": self.event.options,
            "gear": self.fixed_gear.info(), "start_s": round(self.start_s, 3),
            "bike": dict(self.track_cfg), "max_kmh": round(self.max_speed * 3.6, 1), "laps": self.lap_times,
            "result": self.timer.result(),
            "pb_before": {k: self.pb.get(k) for k in ("time_s", "distance_m", "activity_id")} if self.pb else None,
            **({"derny": self.derny.summary()} if self.derny is not None else {}),
            **({"race": self.race_result()} if self.bunch is not None else {}),
            **({"target_w": self.target_w} if getattr(self, "target_w", None) else {}),
        }
        res = s["track"]["result"]
        if res is not None:
            s["track"]["pb"] = better(self.event.key, res, self.pb)
        return s

    def tcx_text(self, samples: list[dict], intervals: list[dict]) -> str:
        """Like any ride's, but with no positions (an indoor ride, not at Null Island)."""
        return re.sub(r"<Position>.*?</Position>", "", super().tcx_text(samples, intervals))


__all__ = ["TrackSession", "TrackBike", "clean_settings", "DEFAULTS", "BIKE_M"]
