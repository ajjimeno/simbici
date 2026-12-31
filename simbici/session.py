"""A ride: devices + physics + route, ticking in real time, recording an activity."""
from __future__ import annotations

import asyncio
import copy
import json
import math
import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional
from xml.sax.saxutils import escape

from . import config, durability, effort, execution, osm, pacing, segments, zones
from .cornering import CornerLimit
from .ride_assist import AutoPause, SensorWatch
from .ble.devices import DeviceManager
from .config import Settings
from .erg import ErgEase
from .ble.protocol import SIM_GRADE_MAX, SIM_GRADE_MIN
from .physics import G, BikeModel, horizontal_speed
from .route import RidePlan, Route, turned_at
from .workout import Workout

if TYPE_CHECKING:
    from .ghost import Ghost
    from .pacer import PacerGroup

log = logging.getLogger("simbici.session")

TICK_S = 0.25
WRITE_WAIT_S = 0.1   # longest a trainer write may hold up a tick (the rest runs in the background)
RELEASE_WAIT_S = 3.0  # longest pause / end waits to take the resistance off the trainer
# rolling resistance relative to smooth tarmac
SURFACE_CRR = {"paved": 1.0, "gravel": 2.6, "cobbles": 2.0}
# races: everyone on the same rolling resistance (the race bots' race.bots.CRR), whatever their
# settings or OpenStreetMap cache say about the road: a race is the same physics for all
RACE_CRR = 0.004
# Virtual gears: 24 ratios (chainring/cog), the same table as Zwift's virtual shifting
# (Mixed Terrain range). A gear scales the force the trainer resists with by its ratio
# relative to the real gear on the bike, like shifting a real drivetrain.
VIRTUAL_GEARS = [0.75, 0.87, 0.99, 1.11, 1.23, 1.38, 1.53, 1.68, 1.86, 2.04, 2.22, 2.40,
                 2.61, 2.82, 3.03, 3.24, 3.49, 3.74, 3.99, 4.24, 4.54, 4.84, 5.14, 5.49]
GEAR_MIN, GEAR_MAX = 1, len(VIRTUAL_GEARS)
WHEEL_M = 2.1            # wheel circumference (700x25c-ish), the trainer's own assumption too
# What we tell the trainer about its own rolling resistance in "equivalent_grade" shifting:
# a constant, so every bit of the gear's effect travels in the grade (see trainer_params).
TRAINER_CRR = 0.004


class RideSession:
    def __init__(self, route: Route, settings: Settings, devices: DeviceManager,
                 activities_dir: Path, mode: str = "sim", erg_watts: float = 0.0,
                 workout: Optional[Workout] = None, ghost: Optional["Ghost"] = None):
        self.route = route
        self.ghost = ghost
        # climb segments: personal bests from earlier rides on this route, live comparison
        # a part of a route (route.part_of): the whole route's climbs inside it, their records too
        self.climbs = route.data["part_climbs"] if "part_climbs" in route.data else segments.find_climbs(route.data["points"])
        self.sprints = (route.data.get("part_sprints", []) if "part_climbs" in route.data
                        else segments.find_sprints(route.data["points"], self.climbs))
        self.segment_bests = segments.best_times(
            activities_dir, route.data.get("base_id", route.id), self.climbs + self.sprints,
            part_from=(route.data.get("part") or [0])[0]) if self.climbs or self.sprints else {}
        self.segment_tracker = segments.SegmentTracker(
            self.climbs, self.segment_bests, lambda aid: segments.load_track(activities_dir, aid),
            lap_m=self._lap_m(route))
        self.sprint_tracker = segments.SegmentTracker(
            self.sprints, self.segment_bests, lambda aid: segments.load_track(activities_dir, aid),
            lap_m=self._lap_m(route))
        self.settings = settings
        self.devices = devices
        self.activities_dir = activities_dir
        self.bike = BikeModel(mass_kg=settings.system_mass, cda=settings.cda_m2,
                              crr=settings.crr, efficiency=settings.drivetrain_efficiency)
        self.mode = mode
        self.erg_watts = erg_watts or round(settings.ftp_w * 0.7)
        # start in the virtual gear closest to the real one: shifting then feels natural
        self.gear = 1 + min(range(len(VIRTUAL_GEARS)), key=lambda i: abs(VIRTUAL_GEARS[i] - self.physical_ratio))
        self.workout = workout
        self.workout_t = 0.0
        self.workout_scale = 1.0   # intensity bias, like Zwift's workout +/- buttons
        self.workout_erg = True    # rider can switch ERG off and ride the workout by feel
        self.state = "ready"   # ready | riding | paused | finished
        self.distance = 0.0
        self.speed = 0.0
        # braking for bends (cornering.py): the route's speed envelope, made on the first tick
        # that needs it; `braking` while it holds the speed down (the HUD, the rider's hands)
        self._corners: Optional[CornerLimit] = None
        self._corners_of: Optional[Route] = None
        self.braking = False
        # group ride drafting: fraction of air drag saved behind other riders (eased toward the target)
        self.base_cda = self.bike.cda
        self.base_crr = self.bike.crr
        # gravel and cobbles roll slower (surface from OpenStreetMap, when downloaded)
        self.scenery = osm.load(config.cache_dir(), route.id) if route.id else None
        self.draft = 0.0
        self.draft_target = 0.0
        self.elapsed = 0.0
        self.moving = 0.0
        self.energy_j = 0.0
        self.max_power = 0.0
        self.hr_sum = 0.0
        self.hr_n = 0
        self.climbed = 0.0
        self.samples: list[dict] = []
        self.markers: list[dict] = []     # lap / marker presses (phone companion), in the summary
        self.started_at: Optional[float] = None
        self.activity_id: Optional[str] = None
        self.recording_id = uuid.uuid4().hex
        # a test ride (record False) is never written: no file, no upload, no progress or goals
        self.record = True
        self.save_error: Optional[str] = None    # why the last attempt to save the ride failed
        self.on_finish: Callable[["RideSession"], None] = lambda s: None
        # races (docs/racing.md): the event this ride is in, where its finish line is (a loop
        # raced over laps ends there, not at the route's end), and the "race" summary block
        self.race_event_id: Optional[str] = None
        self.finish_at: Optional[float] = None
        self.race: Optional[dict] = None
        # a solo ride's "Repeat" choice (route.ride_plan): laps, where it ends; None: ridden once
        self.plan: Optional[RidePlan] = None
        # pacers (pacer.py): computer riders holding a target beside you, None when off
        self.pacers: Optional["PacerGroup"] = None
        # ride assist (ride_assist.py): sensor dropouts and auto-pause. group_ride is set by
        # the server while other riders ride the same road with you (no auto-pause then)
        self.sensors = SensorWatch(devices, settings.dropout_warn_s)
        self.autopause = AutoPause(settings.auto_pause, settings.auto_pause_s)
        self.group_ride = False
        self.power_s = 0.0          # moving time with real power readings (avg power is over it)
        # W′ balance and NP / IF / TSS so far (effort.py)
        self.wbal = effort.WBal(*effort.cp_and_w_prime(settings))
        self.effort = effort.Effort(settings.ftp_w)
        self._task: Optional[asyncio.Task] = None
        self._trainer_write: Optional[asyncio.Task] = None   # the trainer command in flight
        self._release_task: Optional[asyncio.Task] = None    # taking the resistance off (pause)
        self._checkpointing: Optional[asyncio.Task] = None   # a checkpoint being written (a thread)
        self._last_sample = 0.0
        self._last_ele = route.at(0).ele
        self._sent_grade: Optional[tuple[float, int, float]] = None   # (grade, gear, cw) last sent
        self._sent_at = 0.0
        self._sent_erg: Optional[float] = None
        self._trainer_key: Optional[tuple[int, int]] = None   # (which trainer, its connection)
        self.erg_ease = ErgEase()   # eases ERG when cadence drops (see erg.py)
        self.clock: Callable[[], float] = time.monotonic   # trainer timing (tests step it)

    # the wind the rider feels at bar height: the 10 m wind slowed near the ground (open
    # country, log profile ~0.6) and by hedges, trees and houses along a road (~0.8)
    WIND_AT_RIDER = 0.5

    def set_wind(self, speed: float, from_deg: float) -> None:
        """The place's wind now (m/s at 10 m, the direction it blows from)."""
        self.wind = (max(0.0, float(speed)), float(from_deg) % 360.0)

    def headwind(self, heading: float) -> float:
        """The wind straight against the rider (m/s; negative: a tailwind) riding toward
        `heading` (degrees from north), when live_wind is on and not racing or riding in a group."""
        speed, frm = getattr(self, "wind", (0.0, 0.0))
        if not speed or not getattr(self.settings, "live_wind", False) or self.race_event_id or self.group_ride:
            return 0.0
        return self.WIND_AT_RIDER * speed * math.cos(math.radians(frm - heading))

    def corner_braking(self) -> bool:
        """Brake for bends on this ride: the rider's setting, never in races (the race server's
        bots and power check ride free speed: the same physics for every racer)."""
        return bool(getattr(self.settings, "corner_braking", True)) and not self.race_event_id

    @property
    def corners(self) -> CornerLimit:
        if self._corners is None or self._corners_of is not self.route:
            self._corners, self._corners_of = CornerLimit(self.route), self.route
        return self._corners

    def corner_cap(self, v_before: float, v_physics: float, d: float, dt: float) -> float:
        """v_physics, braked for the bends ahead when corner_braking() (pacers ride it too)."""
        return self.corners.cap(v_before, v_physics, d, dt) if self.corner_braking() else v_physics

    def can_turn_around(self) -> Optional[str]:
        """Why this ride can't turn around now (a short reason), or None if it can: solo
        rides that go over a point-to-point road once, on the way up, without pacers."""
        if self.race_event_id or self.group_ride:
            return "Not in a race or group ride"
        if self.route.loop or (self.plan is not None and self.plan.lap_m):
            return "Only on one-way rides"
        if self.pacers is not None and self.pacers.pacers:
            return "Not with pacers"
        turn = self.route.data.get("turnaround_m") or self.route.length
        if self.distance < 20 or self.distance >= turn - 20:
            return "Too close to the start or the turn"
        return None

    def turn_around(self) -> bool:
        """Ride back down to the start from here: the route becomes the road so far, then the
        same road reversed; the ride ends at the start. The ghost (another ride's pace on the
        whole route) is dropped."""
        if self.can_turn_around():
            return False
        d = self.distance
        self.route = Route(turned_at(self.route.data, d))
        self.ghost = None
        self.climbs = segments.find_climbs(self.route.data["points"])
        self.sprints = segments.find_sprints(self.route.data["points"], self.climbs)
        bests = segments.best_times(self.activities_dir, self.route.id, self.climbs + self.sprints) \
            if self.climbs or self.sprints else {}
        self.segment_bests = bests
        self.segment_tracker = segments.SegmentTracker(
            self.climbs, bests, lambda aid: segments.load_track(self.activities_dir, aid), lap_m=None)
        self.sprint_tracker = segments.SegmentTracker(
            self.sprints, bests, lambda aid: segments.load_track(self.activities_dir, aid), lap_m=None)
        self.finish_at = None
        if self.plan is not None:
            self.plan = RidePlan(self.route.data, None, 1, None)
        if self.pacers is not None:
            self.pacers.route, self.pacers.end_d = self.route, self.route.length
        return True

    def set_plan(self, plan: RidePlan) -> None:
        """Ride the route as the rider's "Repeat" choice says (set before the ride starts,
        with the session made on ``Route(plan.data)``): the ride ends at its finish."""
        self.plan = plan
        self.finish_at = plan.finish_at
        self.segment_tracker.end_m = self.sprint_tracker.end_m = plan.finish_at

    # ------------------------------------------------------------ control --
    async def start(self) -> None:
        if self.state in ("ready", "paused"):
            if self.started_at is None:
                self.started_at = time.time()
            self.state = "riding"
            self.autopause.reset()
            self._sent_grade = self._sent_erg = None  # force a refresh to the trainer
        if self._task is None or self._task.done():   # (the loop ends when a ride finishes)
            self._task = asyncio.create_task(self._loop())

    def pause(self) -> None:
        if self.state == "riding":
            self.state = "paused"
            self.autopause.reset()
            self._release_soon()

    def _release_soon(self) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._release_task = asyncio.create_task(self.release_trainer())

    async def release_trainer(self) -> None:
        """Paused or done: take the resistance off (flat road, no ERG), so a rider who stops
        pedalling isn't left against the last ERG target or climb. Resuming sends it again."""
        tr = self.devices.trainer
        if self._trainer_write is not None and not self._trainer_write.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._trainer_write), RELEASE_WAIT_S)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                self._trainer_write.cancel()
        self._sent_grade = self._sent_erg = None
        self.erg_ease.reset()
        if tr is None or not tr.controllable or tr.state != "connected":
            return
        # as the command in flight, so a quick resume's command waits for it and goes out after
        self._trainer_write = task = asyncio.create_task(tr.set_grade(0.0, TRAINER_CRR, self.trainer_cw()))
        try:
            await asyncio.wait_for(asyncio.shield(task), RELEASE_WAIT_S)
        except Exception:
            log.warning("could not release the trainer", exc_info=True)

    async def stop(self, discard: bool = False) -> Optional[str]:
        """End the ride and save it; discard: don't keep it (what was saved so far is deleted).
        The trainer is let go first: a checkpoint still being written (a slow disk) is waited
        for only before the final save (a discarded one deletes what it wrote by itself)."""
        if discard:
            self.discard()
        if self._trainer_write is not None and not self._trainer_write.done():
            self._trainer_write.cancel()
        if self.state != "finished":
            await self.release_trainer()
        if self._task:
            if self.state == "finished" and not self._task.done():
                # the ride reached its finish and the loop is saving it: let it, don't cut it short
                try:
                    await asyncio.shield(self._task)
                except Exception:
                    log.exception("finishing the ride failed")
            else:
                self._task.cancel()
                try:
                    await self._task
                except (asyncio.CancelledError, Exception):
                    pass
            self._task = None
        if self.state != "finished":     # (also when the loop's own save failed: it is paused)
            self.sensors.finish(self.elapsed)
            prev, self.state = self.state, "finished"
            await self._checkpoint_written()     # (one may have started while the trainer was let go)
            if not self._final_save(prev):
                return None
            self.on_finish(self)
        return self.activity_id

    def _final_save(self, prev: str) -> bool:
        """Write the ride at its end. If that fails (disk full...) the ride is not finished:
        it goes back to paused so ending it again retries, and save_error says why."""
        try:
            self.save()
        except Exception as e:
            log.exception("saving the ride failed")
            self.save_error = str(e) or type(e).__name__
            self.state = "paused" if prev in ("riding", "paused", "finished") else prev
            self.autopause.reset()     # a ride held by a failed save is paused by hand, not auto
            return False
        self.save_error = None
        return True

    def shift(self, delta: int) -> None:
        self.gear = max(GEAR_MIN, min(GEAR_MAX, self.gear + delta))

    def mark(self) -> int:
        """A lap / marker at this point of the ride. Returns how many there are now."""
        if self.state in ("riding", "paused"):
            self.markers.append({"el": round(self.elapsed, 1), "distance_m": round(self.distance, 1)})
        return len(self.markers)

    def set_mode(self, mode: str, watts: Optional[float] = None) -> None:
        if mode in ("sim", "erg"):
            self.mode = mode
            if self.workout is not None:
                self.workout_erg = mode == "erg"
        if watts is not None:
            self.erg_watts = max(0.0, min(1500.0, float(watts)))
        self._sent_grade = self._sent_erg = None

    def no_autopause_reason(self) -> Optional[str]:
        """Why this ride never auto-pauses ("race", "group"), or None."""
        if self.race_event_id:
            return "race"
        if self.group_ride:
            return "group"
        return None

    @property
    def ride_clock(self) -> float:
        """The ride clock on the HUD: elapsed time less the time auto-paused."""
        return max(0.0, self.elapsed - self.autopause.paused_s)

    def avg_power(self) -> int:
        """Average power over the moving time that had power readings (stops and dropouts
        don't pull it down)."""
        return round(self.energy_j / self.power_s) if self.power_s > 0 else 0

    def adjust_intensity(self, delta: float) -> None:
        self.workout_scale = max(0.5, min(1.5, round(self.workout_scale + delta, 2)))

    def skip_segment(self) -> None:
        if self.workout is None:
            return
        i, seg, into = self.workout.at(self.workout_t)
        if seg is not None:
            self.workout_t += seg.duration - into

    def workout_target(self) -> tuple[Optional[float], dict]:
        """(target watts or None for free-ride, info for the UI)."""
        w = self.workout
        if w is None:
            return None, {}
        i, seg, into = w.at(self.workout_t)
        info = {"id": w.id, "name": w.name, "t": round(self.workout_t, 1), "duration": w.duration,
                "index": i, "scale": self.workout_scale, "erg": self.workout_erg}
        if seg is None:
            info["done"] = True
            return None, info
        frac = seg.target(into)
        target = None if frac is None else round(frac * self.settings.ftp_w * self.workout_scale)
        info.update({"label": seg.label, "kind": seg.kind, "remaining": round(seg.duration - into, 1),
                     "target_w": target, "cadence": seg.cadence})
        if i + 1 < len(w.segments):
            nxt = w.segments[i + 1]
            info["next"] = {"label": nxt.label, "kind": nxt.kind, "duration": nxt.duration,
                            "target_w": None if nxt.kind == "free" else round(nxt.start * self.settings.ftp_w * self.workout_scale)}
        return target, info

    # --------------------------------------------------------------- loop --
    async def _loop(self) -> None:
        last = time.monotonic()
        while True:
            await asyncio.sleep(TICK_S)
            now = time.monotonic()
            dt, last = min(1.0, now - last), now
            try:
                self.tick(dt)
                await self._drive_trainer()
            except Exception:
                log.exception("tick failed")
            if self.state == "finished":
                self.sensors.finish(self.elapsed)
                await self.release_trainer()
                await self._checkpoint_written()
                if self._final_save("paused"):
                    self.on_finish(self)
                return

    @property
    def physical_ratio(self) -> float:
        s = self.settings
        return max(0.5, s.physical_chainring / max(1, s.physical_cog))

    @property
    def gear_ratio(self) -> float:
        return VIRTUAL_GEARS[self.gear - 1]

    @property
    def gear_factor(self) -> float:
        """How much harder (>1) or easier (<1) the current gear is than the real one."""
        return self.gear_ratio / self.physical_ratio

    def trainer_speed(self) -> float:
        """The trainer's own wheel speed v_t (m/s): what it reports over FTMS, else from
        cadence through the real gear on the bike and a 2.1 m wheel."""
        r = self.devices.readings()
        kmh = r.get("trainer_speed") or 0.0
        if kmh > 0.5:
            return kmh / 3.6
        return r.get("cadence", 0.0) / 60.0 * self.physical_ratio * WHEEL_M

    def trainer_cw(self) -> float:
        """Air drag coefficient (kg/m) sent to the trainer in equivalent-grade shifting: the
        rider's own undrafted 0.5*rho*CdA at sea level, fixed for the ride. With it, gear
        factor 1 and no draft send exactly the (difficulty scaled) route grade, so a trainer
        that ignores cw and uses its own feels the same as one that honours it."""
        return round(0.5 * self.bike.air_density(0) * self.base_cda, 2)

    def road_force(self, grade: float, v: float) -> float:
        """Force (N) to ride at road speed v: rolling (surface included) + the route grade,
        scaled by trainer_difficulty + air drag (drafting included), at the rider's mass."""
        s, b = self.settings, self.bike
        rho = b.air_density(self._last_ele)
        va = v + getattr(self, "wind_now", 0.0)
        return b.mass_kg * G * (b.crr + grade * s.trainer_difficulty / 100.0) + 0.5 * rho * b.cda * va * abs(va)

    def trainer_force(self, trainer_grade: float, v_t: float, cw: Optional[float] = None) -> float:
        """The force a trainer simulating `trainer_grade` resists with at wheel speed v_t."""
        cw = self.trainer_cw() if cw is None else cw
        return self.bike.mass_kg * G * (TRAINER_CRR + trainer_grade / 100.0) + cw * v_t * v_t

    def equivalent_grade(self, grade: float, v_t: float) -> float:
        """The grade (unclamped, %) at which the trainer, with TRAINER_CRR and trainer_cw(),
        resists like the road does in the current virtual gear.

        In a gear q times the real one, wheel speed v_t means road speed v = q*v_t, and the
        rider's pedals feel q times the road force: F_t = q * F_road(q*v_t). Solve
        m*g*(crr_t + G/100) + cw_t*v_t^2 = F_t for G."""
        q = self.gear_factor
        f_t = q * self.road_force(grade, q * v_t)
        return 100.0 * ((f_t - self.trainer_cw() * v_t * v_t) / (self.bike.mass_kg * G) - TRAINER_CRR)

    def trainer_params(self, grade: float, v_t: Optional[float] = None) -> tuple[float, float, float]:
        """(grade %, crr, cw kg/m) for the trainer's simulation mode.

        "equivalent_grade" (default): the whole effect of the virtual gear goes into the grade
        (equivalent_grade), clamped first to what FTMS trainers accept and then to
        min/max_trainer_grade. Many trainers (the Zwift Hub among them) ignore crr and cw, so
        a gear that only scaled those did next to nothing on the flat.

        "scaled" (the old model): in a gear q times taller, grade and rolling resistance scale
        by q and air drag by q^3, after trainer_difficulty has scaled the grade.
        """
        s = self.settings
        if s.virtual_shifting == "scaled":
            q = self.gear_factor
            g = grade * s.trainer_difficulty * q
            cw = 0.5 * self.bike.air_density(0) * self.bike.cda * q ** 3
            return max(s.min_trainer_grade, min(s.max_trainer_grade, g)), self.bike.crr * q, min(2.55, cw)
        g = self.equivalent_grade(grade, self.trainer_speed() if v_t is None else v_t)
        g = max(SIM_GRADE_MIN, min(SIM_GRADE_MAX, g))
        g = max(s.min_trainer_grade, min(s.max_trainer_grade, g))
        return g, TRAINER_CRR, self.trainer_cw()

    def gear_effort(self, grade: float, cadence: Optional[float] = None) -> Optional[float]:
        """How many times the watts of the real gear the current virtual gear takes at the same
        cadence on this grade (what a shift does to your legs, for the HUD); None when the
        road pushes you along (steep enough downhill) and watts are no measure."""
        cad = cadence or self.devices.readings().get("cadence") or 85.0
        v_t = cad / 60.0 * self.physical_ratio * WHEEL_M
        base = self.road_force(grade, v_t)
        if base <= 1.0:
            return None
        q = self.gear_factor
        return max(0.0, q * self.road_force(grade, q * v_t) / base)

    @staticmethod
    def _lap_m(route: Route) -> Optional[float]:
        """A loop route's lap length (distance keeps growing past it), else None."""
        return route.length if route.loop and route.length > 0 else None

    def surface(self, d: Optional[float] = None) -> str:
        d = self.distance if d is None else d
        lap = self._lap_m(self.route)
        if lap:                        # loops: the same road every lap, like Route.at
            d %= lap
        turn = self.route.data.get("turnaround_m")
        if turn and d > turn:          # out and back: the same road, ridden in reverse
            d = 2 * turn - d
        return osm.surface_at(self.scenery, d)

    def crr_factor(self, d: float) -> float:
        """Rolling resistance at `d` relative to smooth tarmac (pacers ride the same road)."""
        return SURFACE_CRR.get(self.surface(d), 1.0) if self.scenery and not self.race_event_id else 1.0

    def trainer_grade(self, grade: float) -> float:
        return self.trainer_params(grade)[0]

    def tick(self, dt: float) -> None:
        if self.state != "riding":
            return
        # the shelter builds and fades over about a second, not in steps
        self.draft += (self.draft_target - self.draft) * min(1.0, dt * 1.5)
        self.bike.cda = self.base_cda * (1.0 - self.draft)
        self.bike.crr = RACE_CRR if self.race_event_id else self.base_crr * self.crr_factor(self.distance)
        pos = self.route.at(self.distance)
        tr = self.devices.trainer
        if tr is not None:   # the simulated rider rides this road in this gear (real trainers: no-op)
            tr.observe_ride(pos.grade, self.gear_ratio, self.speed)
        r = self.devices.readings()
        power = r["power"]
        self.wind_now = self.headwind(pos.heading)
        v = self.bike.step(self.speed, power, pos.grade, dt, pos.ele, self.wind_now)
        braked = self.corner_cap(self.speed, v, self.distance, dt)
        self.braking = braked < v - 0.05
        self.speed = braked
        self.distance += horizontal_speed(self.speed, pos.grade) * dt   # along the map
        self.elapsed += dt
        self.sensors.update(self.elapsed)
        # auto-paused: the ride clock stops (moving time, the workout, the recording); the
        # elapsed time, ghosts and pacers go on
        was_paused = self.autopause.paused
        paused = self.autopause.update(dt, self.speed, power, r.get("cadence") or 0.0, self.elapsed,
                                       self.no_autopause_reason())
        if paused and not was_paused:
            self._release_soon()     # like a manual pause: no ERG target against still legs
        if not paused:
            self.workout_t += dt
            if "power" not in self.sensors.missing():
                self.wbal.step(power, dt)
        if self.pacers is not None:
            self.pacers.tick(dt, self.distance, self.speed, self.elapsed, self.crr_factor,
                             self.workout_target()[0] if self.workout is not None else None,
                             speed_cap=self.corner_cap if self.corner_braking() else None)
        gap = self.sensors.missing()
        if not paused and (self.speed > 0.3 or power > 0):
            self.moving += dt
            if "power" not in gap:
                self.power_s += dt
        self.energy_j += power * dt
        self.max_power = max(self.max_power, power)
        if r["hr"]:
            self.hr_sum += r["hr"] * dt
            self.hr_n += dt
        new = self.route.at(self.distance)
        if new.ele > self._last_ele:
            self.climbed += new.ele - self._last_ele
        self._last_ele = new.ele

        if not self.route.loop and self.distance >= self.route.length:
            self.distance = self.route.length
            self.state = "finished"
        if self.finish_at and self.distance >= self.finish_at:
            self.distance = self.finish_at
            self.state = "finished"

        if paused and self.state != "finished":
            self._last_sample = self.elapsed     # nothing recorded while auto-paused
        elif self.elapsed - self._last_sample >= 1.0 or self.state == "finished":
            self._last_sample = self.elapsed
            target, seg = None, -1
            if self.workout is not None:
                target, info = self.workout_target()
                seg = info.get("index", -1)
            elif self.mode == "erg":
                target = round(self.erg_watts)
            sample = {
                "t": round(time.time(), 1), "el": round(self.elapsed, 1),
                "lat": round(new.lat, 7), "lon": round(new.lon, 7),
                "ele": round(new.ele, 1), "dist": round(self.distance, 1), "speed": round(self.speed, 2),
                "power": round(power), "cadence": round(r["cadence"]), "hr": round(r["hr"] or 0),
                "grade": round(new.grade, 1), "target": target, "seg": seg, "gear": self.gear,
                **({"gap": gap} if gap else {}),     # readings that were not real (a sensor dropout)
            }
            if "power" not in gap:
                sample["wbal"] = round(self.wbal.w)
                self.effort.add(power, r["hr"] or 0)
            eased = self.erg_eased()
            if eased:   # the trainer held less than "target": why, and what it was asked for
                sample["eased"], sample["erg_w"] = eased["why"], eased["cmd_w"]
            self.samples.append(sample)
            if len(self.samples) % 60 == 0:   # checkpoint every minute: survives a crash
                self._checkpoint()

    async def _drive_trainer(self) -> None:
        tr = self.devices.trainer
        if tr is None or not tr.controllable or tr.state != "connected" or self.state != "riding":
            return
        now = self.clock()
        key = (id(tr), getattr(tr, "epoch", 0))
        if key != self._trainer_key:    # another trainer, or this one reconnected: it knows nothing
            self._trainer_key, self._sent_grade, self._sent_erg = key, None, None
        erg = self.erg_watts if self.mode == "erg" else None
        if self.workout is not None:
            target, info = self.workout_target()
            if not info.get("done"):
                erg = target if self.workout_erg else None
        r = self.devices.readings()
        erg = self.erg_ease.update(erg, r.get("cadence", 0.0), r.get("power", 0.0), now, self.settings)
        if self.autopause.paused:
            # released when it paused (flat road, ERG off) and nothing sent until you pedal;
            # ERG easing still sees the standstill, so it restarts from the floor and ramps up
            return
        if erg is not None:
            # on a change, and every 5 s anyway (a trainer may have dropped ERG)
            if (self._sent_erg is None or abs(self._sent_erg - erg) >= 2 or now - self._sent_at > 5.0) \
                    and await self._write(lambda: tr.set_target_power(erg)):
                self._sent_erg, self._sent_grade, self._sent_at = erg, None, now
            return
        g, crr, cw = self.trainer_params(self.route.at(self.distance).grade)
        g = round(g, 2)                      # FTMS carries 0.01 %
        last = self._sent_grade
        since = now - self._sent_at
        # immediately on a shift; when the grade moves 0.1 % (air drag changes with speed,
        # so it does while you accelerate); any smaller drift once a second; else every 5 s
        if last is None or last[1] != self.gear \
                or ((abs(g - last[0]) >= 0.1 or abs(cw - last[2]) >= 0.02) and since >= 0.5) \
                or (g != last[0] and since >= 1.0) or since > 5.0:
            if await self._write(lambda: tr.set_grade(g, crr, cw)):
                self._sent_grade, self._sent_at, self._sent_erg = (g, self.gear, cw), now, None

    def erg_eased(self) -> Optional[dict]:
        """While ERG is eased below its target: why ("low" cadence, "stopped", "ramp" back,
        "step" spread out), the target and what the trainer is asked for; else None."""
        e = self.erg_ease
        why = e.eased
        if why is None or self.state != "riding":
            return None
        return {"why": why, "target_w": round(e.target), "cmd_w": round(e.cmd)}

    async def _write(self, command) -> bool:
        """Send one trainer command without holding up the ride. A trainer can take up to
        3 s to confirm a write; the ride loop waits at most WRITE_WAIT_S and the write carries on
        in the background. While one is in flight no other is started (False: try again on a
        later tick, with whatever is wanted by then). A command that fails (or returns False)
        forgets what was sent, so it is sent again."""
        if self._trainer_write is not None and not self._trainer_write.done():
            return False

        async def run():
            try:
                ok = await command()
            except Exception:
                log.exception("trainer write failed")
                ok = False
            if ok is False:     # not taken: whatever is wanted goes out again on the next tick
                self._sent_grade = self._sent_erg = None
            return ok is not False
        self._trainer_write = task = asyncio.create_task(run())
        await asyncio.wait({task}, timeout=WRITE_WAIT_S)
        return not task.done() or task.result()

    # --------------------------------------------------------- reporting --
    def snapshot(self) -> dict:
        r = self.devices.readings()
        pos = self.route.at(self.distance)
        return {
            "route_id": self.route.id, "route_name": self.route.name, "state": self.state,
            "mode": self.mode, "erg_watts": self.erg_watts, "gear": self.gear, "gears": GEAR_MAX,
            "gear_ratio": self.gear_ratio, "gear_factor": round(self.gear_factor, 2),
            "gear_effort": None if (ge := self.gear_effort(pos.grade)) is None else round(ge, 2),
            "virtual_shifting": self.settings.virtual_shifting,
            "distance": round(self.distance, 1), "route_length": self.route.length,
            "ride_length": self.ride_length(), "lap": self.lap_info(),
            "climb_left": round(self.climb_left()),
            "lat": pos.lat, "lon": pos.lon, "ele": round(pos.ele, 1), "grade": round(pos.grade, 1),
            "heading": round(pos.heading, 1), "trainer_grade": round(self.trainer_grade(pos.grade), 1),
            "speed_kmh": round(self.speed * 3.6, 1), "power": round(r["power"]),
            "braking": self.braking and self.state == "riding",
            "cadence": round(r["cadence"]), "hr": round(r["hr"] or 0),
            "elapsed": round(self.elapsed, 1), "moving": round(self.moving, 1), "clock": round(self.ride_clock, 1),
            "avg_power": self.avg_power(),
            "auto_pause": {"on": self.autopause.enabled, "paused": self.autopause.paused,
                           "off_because": self.no_autopause_reason() if self.autopause.enabled else None,
                           "still_s": round(self.autopause.still_s, 1)},
            "dropouts": self.sensors.state(),
            "sensors": self.sensors.readings(),
            "climbed": round(self.climbed), "kj": round(self.energy_j / 1000),
            "wkg": round(r["power"] / max(1.0, self.settings.rider_weight_kg), 2),
            "activity_id": self.activity_id,
            "workout": self.workout_target()[1] or None,
            "ghost": self.ghost.state(self.elapsed, self.distance) if self.ghost else None,
            "climb": self.segment_tracker.state(self.elapsed, self.distance),
            "sprint": self.sprint_tracker.state(self.elapsed, self.distance),
            "draft": round(self.draft * 100),
            "wind": round(getattr(self, "wind_now", 0.0), 1),
            "wbal": self.wbal.state(), "effort": self.effort.state(),
            "surface": self.surface(),
            "pacers": self.pacers.state(self.elapsed, self.distance) if self.pacers else None,
            "markers": len(self.markers),
            "recording": self.record,
            **({"save_error": self.save_error} if self.save_error else {}),
            "erg_eased": self.erg_eased(),
        }

    def summary(self) -> dict:
        snap = self.snapshot()
        # NP over the recorded (moving) samples with real power readings
        powers = [x["power"] for x in self.samples if "power" not in x.get("gap", ())]
        np_ = normalized_power(powers)
        ftp = max(1, self.settings.ftp_w)
        dur = len(powers)
        return {
            "id": self.activity_id, "route_id": self.route.id, "route_name": self.route.name,
            **self._variant(),
            **(self.plan.summary(self.distance) if self.plan else {}),
            "segments": (segs := self.segment_results()),
            **({"pacing": pc} if (pc := pacing.pacing(self.samples, segs)) else {}),
            **({"part": self.route.data["part"]} if self.route.data.get("part") else {}),
            "execution": execution.workout_score(self.intervals()) if self.workout is not None else None,
            "finish_m": self.ride_length() if self._at_finish() else None,
            "start": self.started_at, "distance_m": snap["distance"], "elapsed_s": snap["elapsed"],
            "moving_s": snap["moving"], "avg_power": snap["avg_power"], "max_power": round(self.max_power),
            "paused_s": round(self.autopause.paused_s, 1), "auto_pauses": len(self.autopause.events),
            "avg_hr": round(self.hr_sum / self.hr_n) if self.hr_n else 0,
            "max_hr": max((x["hr"] for x in self.samples), default=0),
            "avg_cadence": round(sum(x["cadence"] for x in self.samples if x["cadence"] > 0) /
                                 max(1, sum(1 for x in self.samples if x["cadence"] > 0))),
            "avg_speed_kmh": round(snap["distance"] / snap["moving"] * 3.6, 1) if snap["moving"] else 0,
            "climbed_m": snap["climbed"], "kj": snap["kj"],
            "np": round(np_), "if": round(np_ / ftp, 2), "tss": round(dur * np_ * (np_ / ftp) / (ftp * 3600) * 100),
            "ftp": ftp, "weight_kg": self.settings.rider_weight_kg,
            "vi": round(np_ / snap["avg_power"], 2) if snap["avg_power"] else None,
            **{k: v for k, v in self.effort.state().items() if k in ("ef", "decoupling_pct")},
            **({"durability": dur} if (dur := durability.durability(self.samples, ftp)) else {}),
            "wbal": self.wbal.summary(),
            "zones": zones.compute(self.samples, self.settings, ftp),
            "workout": self.workout.name if self.workout else None,
            "workout_id": self.workout.id if self.workout else None,
            "workout_scale": self.workout_scale if self.workout else None,
            "erg_eased_s": sum(1 for x in self.samples if x.get("eased") in ("low", "stopped", "ramp")),
            **({"race": self.race} if self.race else {}),
            **({"markers": self.markers} if self.markers else {}),
            **({"dropouts": drops} if (drops := self.sensors.record(self.elapsed)) else {}),
            **({"pacers": self.pacers.summary(self.elapsed, self.distance, self._at_finish())}
               if self.pacers and self.pacers.pacers else {}),
        }

    def climb_left(self) -> float:
        """Metres still to climb to the finish (lap after lap until the rider stops: to the end
        of this lap), the same way as the route's ascent_m."""
        end = self.ride_length()
        L = self.route.length
        if end is None:
            end = (int(self.distance // L) + 1) * L if L > 0 else self.distance
        return self.route.climb_left(self.distance, end)

    def ride_length(self) -> Optional[float]:
        """Where this ride ends (None: lap after lap until the rider stops)."""
        return self.finish_at or (None if self.route.loop else self.route.length)

    def _at_finish(self) -> bool:
        end = self.ride_length()
        return end is not None and self.distance >= end - 0.5

    def lap_info(self) -> Optional[dict]:
        """{"n": the lap being ridden, "of": planned laps (None: until I stop)} on a solo ride
        that repeats its route; None otherwise (races show their own laps)."""
        p = self.plan
        if p is None or not p.lap_m or self.race_event_id:
            return None
        n = int(self.distance // p.lap_m) + 1
        if p.laps:
            n = min(n, p.laps)
        return {"n": n, "of": p.laps or None}

    def intervals(self) -> list[dict]:
        """Per-segment results for a workout ride (target vs actual)."""
        if self.workout is None:
            return []
        out = []
        for i, seg in enumerate(self.workout.segments):
            ss = [x for x in self.samples if x.get("seg") == i]
            if not ss:
                continue
            n = len(ss)
            tg = [x["target"] for x in ss if x["target"] is not None]
            hrs = [x["hr"] for x in ss if x["hr"]]
            cads = [x["cadence"] for x in ss if x["cadence"]]
            avg_p = sum(x["power"] for x in ss) / n
            avg_t = sum(tg) / len(tg) if tg else None
            ex = execution.interval_score([x["power"] for x in ss], [x["target"] for x in ss]) or {}
            out.append({
                "index": i, "label": seg.label or {"free": "Free ride", "ramp": "Ramp"}.get(seg.kind, "Steady"),
                "kind": seg.kind, "planned_s": seg.duration, "duration_s": n,
                "start_el": ss[0].get("el", 0), "end_el": ss[-1].get("el", 0),
                "target_w": round(avg_t) if avg_t is not None else None,
                "avg_power": round(avg_p), "max_power": max(x["power"] for x in ss),
                "compliance": round(avg_p / avg_t * 100) if avg_t else None,
                "avg_hr": round(sum(hrs) / len(hrs)) if hrs else 0, "max_hr": max(hrs) if hrs else 0,
                "avg_cadence": round(sum(cads) / len(cads)) if cads else 0,
                "distance_m": round(ss[-1]["dist"] - ss[0]["dist"], 1),
                "eased_s": sum(1 for x in ss if x.get("eased") in ("low", "stopped", "ramp")),
                "score": ex.get("score"), "in_range": ex.get("in_range"),
            })
        return out

    def segment_results(self) -> list[dict]:
        """Climbs and sprints completed on this ride, with your previous best and whether this beat it."""
        out = segments.time_segments(self.samples, self.climbs + self.sprints, self._lap_m(self.route))
        for r in out:
            pb = self.segment_bests.get(r["id"])
            r["pb_s"] = pb["time_s"] if pb else None
            r["pr"] = pb is None or r["time_s"] < pb["time_s"]
        return out

    def _new_activity_id(self) -> str:
        """YYYYMMDD-HHMMSS of the start, local time. Never one that is already on disk: on the
        night the clocks go back the same local second comes twice, so bump it a second."""
        t = int(self.started_at or time.time())
        for k in range(3600):
            aid = datetime.fromtimestamp(t + k).strftime("%Y%m%d-%H%M%S")
            if not any((self.activities_dir / f"{aid}{ext}").exists()
                       for ext in (".json", ".tcx", ".json.part", ".tcx.part")):
                return aid
        return datetime.fromtimestamp(t).strftime("%Y%m%d-%H%M%S")

    def _minimal_summary(self, aid: str) -> dict:
        """What can be said about the ride without the full summary (when that fails)."""
        powers = [x.get("power", 0) for x in self.samples]
        return {
            "id": aid, "route_id": self.route.id, "route_name": self.route.name,
            "start": self.started_at, "distance_m": round(self.distance, 1),
            "elapsed_s": round(self.elapsed, 1), "moving_s": round(self.moving, 1),
            "avg_power": round(sum(powers) / len(powers)) if powers else 0,
            "max_power": max(powers, default=0), "climbed_m": round(self.climbed),
            "kj": round(self.energy_j / 1000), "ftp": self.settings.ftp_w,
            "weight_kg": self.settings.rider_weight_kg,
            "workout": self.workout.name if self.workout else None,
            "workout_id": self.workout.id if self.workout else None,
            **self._variant(),
            "partial_summary": True,
        }

    def _variant(self) -> dict:
        """Which way the route was ridden: out and back, and where it turned around if the rider
        did (so that ride is never a ghost for the whole route, nor counts its climb)."""
        d = self.route.data
        return {"out_and_back": bool(d.get("out_and_back")),
                **({"turned_at_m": d["turnaround_m"]} if d.get("turned") else {})}

    def discard(self) -> None:
        """Stop recording this ride and delete what its checkpoints wrote."""
        self.record = False
        if self.activity_id:
            self._delete_files(self.activity_id)
        self.activity_id = None

    def _delete_files(self, aid: str) -> None:
        for ext in (".json", ".tcx", ".json.part", ".tcx.part"):
            try:
                (self.activities_dir / f"{aid}{ext}").unlink(missing_ok=True)
            except OSError:
                log.warning("could not delete %s%s of a discarded ride", aid, ext)

    def save(self) -> Optional[str]:
        """Write <id>.json (summary, intervals, samples) and <id>.tcx. The samples are always
        written, even if the summary can't be made; activity_id is set only once the file is
        on disk. Raises OSError when it can't be written. A test ride (record False): nothing."""
        doc = self._document()
        if doc is None:
            return None
        aid = doc["summary"]["id"]
        self._write_files(aid, doc)
        self.activity_id = aid
        return aid

    def _document(self) -> Optional[dict]:
        """What save writes, made now (on the event loop: nothing in it changes after)."""
        if not self.samples or not self.record:
            return None
        aid = self.activity_id or self._new_activity_id()
        try:
            intervals = self.intervals()
            summary = self.summary()
        except Exception:
            log.exception("ride summary failed; saving the samples with a minimal summary")
            intervals, summary = [], self._minimal_summary(aid)
        summary["id"] = aid
        summary["recording_id"] = self.recording_id
        # copies: the ride goes on (samples, laps, race results) while a checkpoint is written;
        # a sample is never changed once recorded, so a copy of the list is enough for those
        return {"summary": copy.deepcopy(summary), "intervals": copy.deepcopy(intervals),
                "samples": list(self.samples),
                "workout": self.workout.data if self.workout else None}

    def _write_files(self, aid: str, doc: dict) -> None:
        """The slow part of a save, safe in a thread: it reads only ``doc`` (and the route's
        and workout's names). Each file is written whole or not at all (.part, then replaced)."""
        base = self.activities_dir / aid
        tmp = base.with_suffix(".json.part")
        tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        tmp.replace(base.with_suffix(".json"))
        tcx = base.with_suffix(".tcx.part")
        tcx.write_text(self.tcx_text(doc["samples"], doc["intervals"]), encoding="utf-8")
        tcx.replace(base.with_suffix(".tcx"))

    def tcx_text(self, samples: list[dict], intervals: list[dict]) -> str:
        return to_tcx(samples, self.route.name, intervals, self.workout.name if self.workout else "")

    def _checkpoint(self) -> None:
        """Every minute of riding: write the ride so far, so a crash loses at most a minute.
        The writing (a few MB for a long ride) is done in a thread, never holding up the
        ride; one at a time (a slow disk skips a minute rather than queueing them)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:          # (ticked by hand, without a loop: tests, the CLI replay)
            try:
                self.save()
            except OSError:
                log.exception("checkpoint failed")
            return
        if self._checkpointing is not None and not self._checkpointing.done():
            return
        doc = self._document()
        if doc is None:
            return
        aid = doc["summary"]["id"]
        self._checkpointing = loop.create_task(self._write_checkpoint(aid, doc))

    async def _write_checkpoint(self, aid: str, doc: dict) -> None:
        """The files in a thread, then (back on the loop, before this task counts as done, so
        nothing can see it done with its id not yet taken) the ride's id."""
        try:
            await asyncio.to_thread(self._write_files, aid, doc)
        except Exception:
            log.exception("checkpoint failed")
            return
        if not self.record:           # discarded while it was being written
            self._delete_files(aid)
        else:
            self.activity_id = aid

    async def _checkpoint_written(self) -> None:
        """Wait for a checkpoint being written (before the final save, or a discard, touches
        the same files)."""
        task = self._checkpointing
        if task is not None and not task.done():
            try:
                await asyncio.shield(task)
            except Exception:
                pass


def update_race_summary(activities_dir: Path, activity_id: str, race: dict) -> bool:
    """Rewrite a saved ride's "race" block (the final results arrive after the ride)."""
    p = activities_dir / f"{activity_id}.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        doc["summary"]["race"] = race
    except (OSError, ValueError, KeyError, TypeError):
        return False
    tmp = p.with_suffix(".json.part")
    tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    tmp.replace(p)
    return True


def normalized_power(powers: list[float]) -> float:
    """Coggan NP from 1 s samples: 4th-power mean of the 30 s rolling average."""
    if len(powers) < 30:
        return sum(powers) / len(powers) if powers else 0.0
    acc = sum(powers[:30])
    rolled = [acc / 30]
    for i in range(30, len(powers)):
        acc += powers[i] - powers[i - 30]
        rolled.append(acc / 30)
    return (sum(p ** 4 for p in rolled) / len(rolled)) ** 0.25


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _trackpoint(s: dict) -> str:
    hr = f"<HeartRateBpm><Value>{s['hr']}</Value></HeartRateBpm>" if s["hr"] else ""
    position = (f"<Position><LatitudeDegrees>{s['lat']}</LatitudeDegrees><LongitudeDegrees>{s['lon']}</LongitudeDegrees></Position>"
                if "lat" in s and "lon" in s else "")
    return (f"<Trackpoint><Time>{_iso(s['t'])}</Time>"
            f"{position}"
            f"<AltitudeMeters>{s['ele']}</AltitudeMeters><DistanceMeters>{s['dist']}</DistanceMeters>{hr}"
            f"<Cadence>{min(254, s['cadence'])}</Cadence>"
            f"<Extensions><TPX xmlns=\"http://www.garmin.com/xmlschemas/ActivityExtension/v2\">"
            f"<Speed>{s['speed']}</Speed><Watts>{s['power']}</Watts></TPX></Extensions></Trackpoint>")


def _lap(samples: list[dict]) -> str:
    s0, s1 = samples[0], samples[-1]
    total = max(1.0, s1["t"] - s0["t"] + 1)
    hrs = [x["hr"] for x in samples if x["hr"]]
    hr = (f"<AverageHeartRateBpm><Value>{round(sum(hrs) / len(hrs))}</Value></AverageHeartRateBpm>"
          f"<MaximumHeartRateBpm><Value>{max(hrs)}</Value></MaximumHeartRateBpm>") if hrs else ""
    avg_w = round(sum(x["power"] for x in samples) / len(samples))
    return (f'<Lap StartTime="{_iso(s0["t"])}"><TotalTimeSeconds>{total:.0f}</TotalTimeSeconds>'
            f'<DistanceMeters>{max(0.0, s1["dist"] - s0["dist"]):.1f}</DistanceMeters>'
            f'<MaximumSpeed>{max(x["speed"] for x in samples)}</MaximumSpeed><Calories>0</Calories>{hr}'
            f'<Intensity>Active</Intensity><TriggerMethod>Manual</TriggerMethod>'
            f'<Track>{"".join(_trackpoint(s) for s in samples)}</Track>'
            f'<Extensions><LX xmlns="http://www.garmin.com/xmlschemas/ActivityExtension/v2"><AvgWatts>{avg_w}</AvgWatts></LX></Extensions>'
            f'</Lap>')


def to_tcx(samples: list[dict], name: str, intervals: Optional[list[dict]] = None, workout: str = "") -> str:
    """Garmin TCX with power/cadence/HR - uploads to Strava, intervals.icu, TrainingPeaks...
    Workout segments become laps, so the intervals show up in those tools."""
    groups: list[list[dict]] = []
    if intervals:
        for x in samples:
            if groups and groups[-1][0].get("seg") == x.get("seg"):
                groups[-1].append(x)
            else:
                groups.append([x])
    else:
        groups = [samples]
    notes = f"{name} (virtual ride, simbici)" + (f" - workout: {workout}" if workout else "")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">'
        f'<Activities><Activity Sport="Biking"><Id>{_iso(samples[0]["t"])}</Id>'
        f'{"".join(_lap(g) for g in groups)}'
        f'<Notes>{escape(notes)}</Notes></Activity></Activities>'
        '</TrainingCenterDatabase>\n')
