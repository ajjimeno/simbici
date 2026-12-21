"""Pacers: computer riders on your own ride that hold a target for you to follow.

Local only (no race server), optional, off unless the ride is started with pacers. Up to
MAX_PACERS ride at once. Each one is simulated here, in the ride session's 4 Hz loop, on
the same physics as you (``physics.BikeModel`` with your weight, bike weight, CdA, Crr and
the road's surface), so a 200 W pacer goes exactly as fast as you would at 200 W.

Targets (``PacerSpec.kind``, with ``value``):

- ``watts``    fixed power (W)
- ``ftp``      percent of your FTP
- ``wkg``      W/kg (of your weight)
- ``speed``    constant speed (km/h); the power is whatever the road needs
- ``finish``   a finish time for the route (s). The power profile is solved before the
               start so the pacer arrives on time (``solve_finish``): ``power`` "constant"
               (the same watts everywhere) or "variable" (harder on climbs, easier on
               descents); a gentle feedback keeps it on the plan.
- ``workout``  rides the current workout's targets (value = percent of them)
- ``profile``  a rider from the ProfileStore (``ref`` = its id): their weight and FTP, paced
               like a time-trialling race bot (``race.bots.BotBrain``); value = percent of
               their FTP (100 = as strong as they are)
- ``activity`` a ghost replay of one of your rides (``ref`` = activity id, or "best": your
               fastest finished ride on this route); value = percent of its speed

Modes: ``strict`` holds the target whatever you do; ``wait`` (wait for me) eases off as it
gets more than half of ``wait_s`` seconds ahead (the time you need to reach it at your
speed) and never gets more than ``wait_s`` ahead. With ``draft`` on, riding within a few
metres behind the pacer saves the same air drag as in races (``group.draft_saving``), and a
pacer that waits for you drafts behind you the same way once you are ahead of it.

Gaps: ``gap_s`` is how long ago the pacer was where you are now (positive: you are behind,
as for a ghost), or, once you are ahead, minus how long ago you were where it is now.
``gap_m`` is its distance ahead of you.
"""
from __future__ import annotations

import bisect
import math
import random
import re
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from .group import draft_saving
from .physics import BikeModel, horizontal_speed
from .race.bots import CDA as BOT_CDA, CRR as BOT_CRR, BotBrain, BotContext

MAX_PACERS = 3
PLAN_STEP_M = 50.0        # the finish-time solver's road segments
FEEDBACK = 0.03           # finish pacer: +3% power per second behind plan (at most ±15%)
DRAFT_RANGE_M = 15.0
COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")
REF = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

# kind -> (min, max, default value, label unit)
KINDS = {
    "watts": (30.0, 1500.0, 200.0),
    "ftp": (30.0, 200.0, 75.0),
    "wkg": (0.5, 8.0, 2.5),
    "speed": (5.0, 80.0, 30.0),
    "finish": (60.0, 86400.0, 3600.0),
    "workout": (50.0, 150.0, 100.0),
    "profile": (50.0, 130.0, 100.0),
    "activity": (50.0, 150.0, 100.0),
}
KITS = (("#ffd60a", "#1d3557"), ("#4cc9f0", "#222222"), ("#c77dff", "#ffffff"))


class PacerError(ValueError):
    """A pacer setting that fails validation (the message says which)."""


@dataclass
class PacerSpec:
    kind: str
    value: float
    name: str = ""
    kit: tuple = KITS[0]
    mode: str = "strict"          # strict | wait
    wait_s: float = 20.0
    draft: bool = False
    power: str = "constant"       # finish: constant | variable
    ref: str = ""                 # profile id | activity id | "best" | workout id
    id: str = "p1"
    kit_auto: bool = False        # no kit chosen: a profile pacer wears that rider's kit

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "value": self.value, "name": self.name,
                "kit": list(self.kit), "mode": self.mode, "wait_s": self.wait_s, "draft": self.draft,
                "power": self.power, "ref": self.ref}


def parse_duration(v) -> float:
    """Seconds from a number or "h:mm:ss" / "mm:ss"."""
    if isinstance(v, bool):
        raise PacerError("finish time: a duration like 1:05:00")
    if isinstance(v, (int, float)):
        return float(v)
    parts = str(v).strip().split(":")
    if not 1 <= len(parts) <= 3 or not all(p.strip().isdigit() for p in parts):
        raise PacerError("finish time: a duration like 1:05:00")
    s = 0.0
    for p in parts:
        s = s * 60 + int(p)
    return s


def clean_spec(d, index: int = 0) -> PacerSpec:
    """A pacer from the browser (untrusted). Raises PacerError."""
    if not isinstance(d, dict):
        raise PacerError("pacer: not an object")
    kind = d.get("kind")
    if kind not in KINDS:
        raise PacerError(f"pacer: unknown kind {kind!r}")
    lo, hi, default = KINDS[kind]
    raw = d.get("value", default)
    try:
        value = parse_duration(raw) if kind == "finish" else float(raw)
    except (TypeError, ValueError):
        raise PacerError(f"pacer {kind}: value must be a number") from None
    if not math.isfinite(value) or not lo <= value <= hi:
        raise PacerError(f"pacer {kind}: value must be between {lo:g} and {hi:g}")
    kit_auto = not d.get("kit")
    kit = d.get("kit") or KITS[index % len(KITS)]
    if not (isinstance(kit, (list, tuple)) and len(kit) == 2 and all(isinstance(c, str) and COLOUR.match(c) for c in kit)):
        raise PacerError("pacer: kit is two #rrggbb colours")
    mode = d.get("mode", "strict")
    if mode not in ("strict", "wait"):
        raise PacerError("pacer: mode is strict or wait")
    try:
        wait_s = float(d.get("wait_s", 20))
    except (TypeError, ValueError):
        wait_s = 20.0
    power = d.get("power", "constant")
    if power not in ("constant", "variable"):
        raise PacerError("pacer: power is constant or variable")
    ref = str(d.get("ref") or "")
    if ref and not REF.match(ref):
        raise PacerError("pacer: bad reference")
    if kind == "profile" and not ref:
        raise PacerError("pacer profile: choose a rider")
    if kind == "activity" and not ref:
        ref = "best"
    name = re.sub(r"[\x00-\x1f<>]", "", str(d.get("name") or "")).strip()[:24]
    pid = str(d.get("id") or f"p{index + 1}")
    if not REF.match(pid):
        pid = f"p{index + 1}"
    return PacerSpec(kind=kind, value=value, name=name, kit=(kit[0], kit[1]), mode=mode,
                     wait_s=max(5.0, min(120.0, wait_s if math.isfinite(wait_s) else 20.0)),
                     draft=bool(d.get("draft")), power=power, ref=ref, id=pid,
                     kit_auto=kit_auto)


def clean_specs(items) -> list:
    if not items:
        return []
    if not isinstance(items, list):
        raise PacerError("pacers: a list")
    out = [clean_spec(d, i) for i, d in enumerate(items[:MAX_PACERS])]
    seen = set()
    for i, s in enumerate(out):        # ids must be unique: they address the ±5% buttons
        if s.id in seen:
            s.id = f"p{i + 1}-{len(seen)}"
        seen.add(s.id)
    return out


# ------------------------------------------------------------------ tracks --
class Track:
    """(time, distance) samples with non-decreasing distance, for "when was it here"."""

    def __init__(self):
        self.t: list = []
        self.d: list = []

    def add(self, t: float, d: float, last: bool = False) -> None:
        """Keeps a point every metre or more (and the last one, at a finish line)."""
        if not self.d or d >= self.d[-1] + 1.0 or (last and d > self.d[-1]):
            self.t.append(t)
            self.d.append(d)

    def time_at(self, d: float) -> Optional[float]:
        if not self.d or d < self.d[0] or d > self.d[-1]:
            return None
        i = bisect.bisect_left(self.d, d)
        if i == 0 or self.d[i] == d:
            return self.t[i]
        f = (d - self.d[i - 1]) / (self.d[i] - self.d[i - 1])
        return self.t[i - 1] + (self.t[i] - self.t[i - 1]) * f


# ------------------------------------------------------------ finish plan --
def _variable_weight(grade: float) -> float:
    """Variable pacing: more power on climbs, less on descents (x the base power)."""
    return max(0.5, min(1.3, 1.0 + 0.04 * grade))


@dataclass
class FinishPlan:
    base_w: float
    variable: bool
    start_d: float
    seconds: float
    d: list = field(default_factory=list)      # plan checkpoints (m) ...
    t: list = field(default_factory=list)      # ... and when to be there (s after the start)

    def power(self, grade: float) -> float:
        return self.base_w * (_variable_weight(grade) if self.variable else 1.0)

    def time_at(self, dist: float) -> float:
        d, t = self.d, self.t
        if dist <= d[0]:
            return t[0]
        if dist >= d[-1]:
            return t[-1]
        i = bisect.bisect_right(d, dist)
        f = (dist - d[i - 1]) / (d[i] - d[i - 1])
        return t[i - 1] + (t[i] - t[i - 1]) * f


def _steady(bike: BikeModel, power: float, grade: float, ele: float) -> float:
    """BikeModel.steady_speed to 1e-6 m/s (fewer steps: the solver calls it a lot)."""
    lo, hi = 0.0, 40.0
    for _ in range(26):
        mid = (lo + hi) / 2
        if bike.resist_force(mid, grade, ele) * mid / bike.efficiency > power:
            hi = mid
        else:
            lo = mid
    return lo


def _segments(at: Callable, start_d: float, end_d: float, crr_at: Optional[Callable]) -> list:
    out, d = [], start_d
    while d < end_d - 0.01:
        n = min(PLAN_STEP_M, end_d - d)
        p = at(d + n / 2)
        out.append((d, n, p.grade, p.ele, crr_at(d + n / 2) if crr_at else 1.0))
        d += n
    return out


def solve_finish(route, bike: BikeModel, start_d: float, end_d: float, seconds: float,
                 variable: bool = False, crr_at: Optional[Callable] = None) -> FinishPlan:
    """The power profile that rides ``start_d``..``end_d`` in ``seconds`` on ``bike``.

    The road is cut into PLAN_STEP_M pieces; on each the pacer rides at the steady speed
    for its power and grade (BikeModel.steady_speed, with the piece's surface). The base
    power is found by bisection; an impossible target is capped at 2000 W."""
    segs = _segments(route.at, start_d, end_d, crr_at)
    base_crr = bike.crr
    weight = _variable_weight if variable else (lambda g: 1.0)

    def ride(p0: float) -> list:
        out = []
        for _, n, g, ele, k in segs:
            bike.crr = base_crr * k
            out.append(n / max(0.5, horizontal_speed(_steady(bike, p0 * weight(g), g, ele), g)))
        bike.crr = base_crr
        return out

    # the time falls as the power rises: regula falsi (Illinois) on [1, 2000] W
    a, b = 1.0, 2000.0
    fa, fb = sum(ride(a)) - seconds, sum(ride(b)) - seconds
    base, side = (b if fb > 0 else a), 0
    if fa > 0 > fb:
        for _ in range(60):
            base = (a * fb - b * fa) / (fb - fa)
            f = sum(ride(base)) - seconds
            if abs(f) < 1e-3 * max(1.0, seconds) * 1e-3 or b - a < 1e-6:
                break
            if f > 0:
                a, fa = base, f
                if side == 1:
                    fb /= 2
                side = 1
            else:
                b, fb = base, f
                if side == -1:
                    fa /= 2
                side = -1
    times = ride(base)
    plan = FinishPlan(base_w=base, variable=variable, start_d=start_d, seconds=seconds,
                      d=[start_d], t=[0.0])
    acc = 0.0
    for (d0, n, *_), dt in zip(segs, times):
        acc += dt
        plan.d.append(d0 + n)
        plan.t.append(acc)
    return plan


def course_histogram(route, start_d: float, end_d: float) -> list:
    """[(grade %, metres)] of the road, in 1% bins (BotContext.course, for TT pacing)."""
    bins: dict = {}
    for _, n, g, _, _ in _segments(route.at, start_d, end_d, None):
        k = round(g)
        bins[k] = bins.get(k, 0.0) + n
    return sorted((float(k), m) for k, m in bins.items())


# ------------------------------------------------------------------ pacers --
def fmt_clock(s: float) -> str:
    s = max(0, round(s))
    h, m, x = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{x:02d}" if h else f"{m}:{x:02d}"


class Pacer:
    """One pacer on the road. ``step`` moves it by dt seconds given where you are."""

    def __init__(self, spec: PacerSpec, bike: BikeModel, *, ftp_w: float, weight_kg: float,
                 start_d: float = 0.0, start_el: float = 0.0, plan: Optional[FinishPlan] = None,
                 ghost=None, brain: Optional[BotBrain] = None, course: Optional[list] = None,
                 workout=None, label: str = ""):
        self.spec = spec
        self.bike = bike
        self.base_crr = bike.crr
        self.base_cda = bike.cda
        self.draft = 0.0                  # air drag it saves behind you (a waiting pacer)
        self.ftp_w = ftp_w
        self.weight_kg = weight_kg
        self.plan, self.ghost, self.brain, self.course, self.workout = plan, ghost, brain, course, workout
        self.base_scale = 1.0             # a ghost's own speed setting (value %)
        self.scale = 1.0                  # x the target; the ±5% buttons change it
        self.own_end: Optional[float] = None   # a finish-time pacer on a loop stops after its lap
        self.distance = start_d
        self.start_d = start_d
        self.start_el = start_el
        self.speed = 0.0
        self.power = 0.0
        self.clock = 0.0                  # its own ride time (a ghost waiting for you stops it)
        self.finished_el: Optional[float] = None   # session elapsed when it crossed the line
        self.waiting = False
        self.track = Track()
        self.track.add(start_el, start_d)
        self.label = label or self._label()
        self.name = spec.name or self.label

    # ---- what it aims for -----------------------------------------------------
    def _label(self) -> str:
        s, v = self.spec, self.spec.value
        if s.kind == "watts":
            return f"{v:.0f} W"
        if s.kind == "ftp":
            return f"{v:.0f}% FTP"
        if s.kind == "wkg":
            return f"{v:.1f} W/kg"
        if s.kind == "speed":
            return f"{v:.1f} km/h"
        if s.kind == "finish":
            return f"Finish {fmt_clock(v)}"
        if s.kind == "workout":
            return "Workout" if v == 100 else f"Workout {v:.0f}%"
        return s.kind

    def target_text(self) -> str:
        """The label, with the ±5% adjustment if any."""
        d = self.scale / self.base_scale - 1.0
        return self.label if abs(d) < 1e-6 else f"{self.label} {d:+.0%}"

    def target_power(self, grade: float, ctx: dict) -> float:
        s, v = self.spec, self.spec.value
        if s.kind == "watts":
            p = v
        elif s.kind == "ftp":
            p = v / 100.0 * self.ftp_w
        elif s.kind == "wkg":
            p = v * self.weight_kg
        elif s.kind == "workout":
            w = None
            if self.workout is not None:
                _, seg, into = self.workout.at(self.clock)
                frac = seg.target(into) if seg is not None else None
                w = None if frac is None else frac * self.ftp_w
            else:
                w = ctx.get("workout_w")
            p = (0.65 * self.ftp_w if w is None else w) * v / 100.0
        elif s.kind == "finish" and self.plan is not None:
            behind = self.clock - self.plan.time_at(self.distance)
            p = self.plan.power(grade) * (1.0 + max(-0.15, min(0.15, FEEDBACK * behind)))
        elif s.kind == "profile" and self.brain is not None:
            pos = ctx["pos"]
            bc = BotContext(t=self.clock, elapsed=self.clock, distance=self.distance - self.start_d,
                            to_finish_m=max(0.0, ctx["end_d"] - self.distance), speed=self.speed,
                            grade=grade, draft=0.0, gap_ahead_m=None, gap_behind_m=None, speed_ahead=None,
                            group_size=1, climb_left_m=None, to_sprint_m=None, sprint_kind=None, fmt="tt",
                            altitude=pos.ele, course=self.course, lap_m=ctx["end_d"] - self.start_d)
            p = self.brain.power(bc, ctx["dt"])
        else:
            p = 0.0
        return max(0.0, p * self.scale)

    # ---- moving -----------------------------------------------------------------
    def step(self, dt: float, route, ctx: dict) -> None:
        """ctx: rider_d, rider_speed, elapsed (session clock after this tick), end_d (None:
        a loop, no end), crr_at (surface factor at a distance), workout_w."""
        if self.finished_el is not None:
            self.speed = self.power = 0.0
            return
        rider_d, rider_v = ctx["rider_d"], ctx["rider_speed"]
        end_d = ctx.get("end_d") if ctx.get("end_d") is not None else self.own_end
        pos = route.at(self.distance)
        # wait for me: ease off from half the allowed lead, stop pushing at the full lead
        ease = 1.0
        lead_m = self.distance - rider_d
        lead_s = lead_m / max(horizontal_speed(rider_v, route.at(rider_d).grade), 1.0)   # map metres / map speed
        if self.spec.mode == "wait" and lead_m > 0:
            half = self.spec.wait_s / 2
            ease = max(0.0, min(1.0, (self.spec.wait_s - lead_s) / half))
        self.waiting = ease < 0.999
        crr_at = ctx.get("crr_at")
        self.bike.crr = self.base_crr * (crr_at(self.distance) if crr_at else 1.0)
        # a pacer that waits for you rides on your wheel when you are just ahead (drafting on)
        behind_m = rider_d - self.distance
        self.draft = (draft_saving([behind_m]) if self.spec.mode == "wait" and self.spec.draft
                      and 0.0 < behind_m < DRAFT_RANGE_M else 0.0)
        self.bike.cda = self.base_cda * (1.0 - self.draft)
        k = self.spec.kind
        if k == "speed":
            v = self.spec.value / 3.6 * self.scale * (ease if ease < 1 else 1.0)
            self.speed = self.speed + max(-2.0 * dt, min(1.5 * dt, v - self.speed))   # no instant jumps
            self.power = self.bike.resist_force(self.speed, pos.grade, pos.ele) * self.speed / self.bike.efficiency
            self.power = max(0.0, self.power)
            self.clock += dt
        elif k == "activity" and self.ghost is not None:
            self.clock += dt * self.scale * ease
            d = self.start_d + self.ghost.distance_at(self.clock)
            self.speed = max(0.0, (d - self.distance) / dt) if dt > 0 else 0.0   # moved below
            self.power = 0.0
        else:
            ctx = {**ctx, "pos": pos, "end_d": end_d if end_d is not None else self.distance + 10000.0, "dt": dt}
            self.power = self.target_power(pos.grade, ctx) * ease
            v = self.bike.step(self.speed, self.power, pos.grade, dt, pos.ele)
            cap = ctx.get("speed_cap")
            self.speed = cap(self.speed, v, self.distance, dt) if cap else v   # braking for bends
            self.clock += dt
        # never more than wait_s ahead: hold your speed there
        if self.spec.mode == "wait" and lead_m > 0 and lead_s >= self.spec.wait_s:
            self.speed = min(self.speed, rider_v)
        before = self.distance
        # road speed runs along the slope, the route along the map; a replayed activity's
        # speed already comes from map distances
        self.distance += (self.speed if k == "activity" else horizontal_speed(self.speed, pos.grade)) * dt
        el = ctx["elapsed"]
        if end_d is not None and self.distance >= end_d:
            f = (end_d - before) / max(1e-9, self.distance - before)
            self.finished_el = el - dt + dt * max(0.0, min(1.0, f))
            self.distance = end_d
            self.track.add(self.finished_el, end_d, last=True)
            return
        self.track.add(el, self.distance)

    def gap_s(self, elapsed: float, rider_d: float, rider_track: Track) -> Optional[float]:
        if self.distance >= rider_d:
            t = self.track.time_at(rider_d)
            return None if t is None else elapsed - t
        t = rider_track.time_at(self.distance)
        return None if t is None else t - elapsed

    def state(self, elapsed: float, rider_d: float, rider_track: Track) -> dict:
        gap = self.gap_s(elapsed, rider_d, rider_track)
        return {"id": self.spec.id, "name": self.name, "kind": self.spec.kind, "target": self.target_text(),
                "kit": list(self.spec.kit), "mode": self.spec.mode, "draft": self.spec.draft,
                "scale": round(self.scale, 2), "distance": round(self.distance, 1),
                "speed_kmh": round(self.speed * 3.6, 1), "power": round(self.power),
                "wkg": round(self.power / self.weight_kg, 2) if self.weight_kg else 0.0,
                "gap_m": round(self.distance - rider_d, 1), "gap_s": None if gap is None else round(gap, 1),
                "waiting": self.waiting,
                "finish_s": None if self.finished_el is None else round(self.finished_el - self.start_el, 1)}


class PacerGroup:
    """The pacers of one ride. The session calls ``tick`` after moving the rider."""

    def __init__(self, route, end_d: Optional[float]):
        self.route = route
        self.end_d = end_d                 # None: a loop, no finish
        self.pacers: list = []
        self.rider = Track()

    def add(self, p: Pacer) -> None:
        if len(self.pacers) >= MAX_PACERS:
            raise PacerError(f"at most {MAX_PACERS} pacers")
        if any(x.spec.id == p.spec.id for x in self.pacers):
            p.spec.id = f"{p.spec.id}-{len(self.pacers) + 1}"
        self.pacers.append(p)

    def remove(self, pid: str) -> bool:
        n = len(self.pacers)
        self.pacers = [p for p in self.pacers if p.spec.id != pid]
        return len(self.pacers) != n

    def adjust(self, pid: str, delta: float) -> None:
        for p in self.pacers:
            if p.spec.id == pid:
                p.scale = max(0.5, min(1.5, round(p.scale + delta, 2)))

    def tick(self, dt: float, rider_d: float, rider_speed: float, elapsed: float,
             crr_at: Optional[Callable] = None, workout_w: Optional[float] = None,
             speed_cap: Optional[Callable] = None) -> None:
        """speed_cap(v before, v from the physics, distance, dt): the rider's braking for
        bends (session.corner_cap), so pacers slow for the same hairpins."""
        self.rider.add(elapsed, rider_d)
        ctx = {"rider_d": rider_d, "rider_speed": rider_speed, "elapsed": elapsed, "end_d": self.end_d,
               "crr_at": crr_at, "workout_w": workout_w, "speed_cap": speed_cap}
        for p in self.pacers:
            p.step(dt, self.route, ctx)

    def draft_gaps(self, rider_d: float) -> list:
        """Gaps (m) to the pacers you may draft behind."""
        return [p.distance - rider_d for p in self.pacers if p.spec.draft and 0.0 < p.distance - rider_d < DRAFT_RANGE_M]

    def state(self, elapsed: float, rider_d: float) -> list:
        return [p.state(elapsed, rider_d, self.rider) for p in self.pacers]

    def summary(self, elapsed: float, rider_d: float, rider_finished: bool) -> list:
        """Per pacer: its time to the finish (if it got there) and yours against it
        (vs_s > 0: you were slower), for the activity summary."""
        out = []
        for p in self.pacers:
            st = p.state(elapsed, rider_d, self.rider)
            vs = st["gap_s"]
            if rider_finished and p.finished_el is not None:
                vs = elapsed - p.finished_el
            out.append({"id": st["id"], "name": st["name"], "target": st["target"], "kind": st["kind"],
                        "finish_s": st["finish_s"], "vs_s": None if vs is None else round(vs, 1),
                        "gap_m": st["gap_m"]})
        return out


# ---------------------------------------------------------------- building --
@dataclass
class Resolver:
    """Where a pacer finds what it refers to (the server fills these in)."""
    profile: Callable = lambda pid: None          # id -> RiderProfile | None
    activity: Callable = lambda ref: None         # activity id | "best" -> Ghost | None
    workout: Callable = lambda wid: None          # workout id -> Workout | None
    session_workout: object = None                # the ride's own workout


def make_pacer(spec: PacerSpec, *, route, settings, end_d: Optional[float], start_d: float = 0.0,
               start_el: float = 0.0, crr_at: Optional[Callable] = None, resolver: Optional[Resolver] = None,
               seed: int = 0) -> Pacer:
    """A pacer from its settings, on your bike (settings) unless it is someone's profile."""
    res = resolver or Resolver()
    bike = BikeModel(mass_kg=settings.system_mass, cda=settings.cda_m2, crr=settings.crr,
                     efficiency=settings.drivetrain_efficiency)
    kw = dict(ftp_w=float(settings.ftp_w), weight_kg=float(settings.rider_weight_kg), start_d=start_d, start_el=start_el)
    finish = end_d if end_d is not None else start_d + route.length
    if spec.kind == "finish":
        left = spec.value - start_el
        if left < 30:
            raise PacerError("pacer: that finish time has already passed")
        plan = solve_finish(route, bike, start_d, finish, left, spec.power == "variable", crr_at)
        lab = f"Finish {fmt_clock(spec.value)}" + (" var." if spec.power == "variable" else "")
        p = Pacer(spec, bike, plan=plan, label=lab, **kw)
        p.own_end = finish
        return p
    if spec.kind == "profile":
        prof = res.profile(spec.ref)
        if prof is None:
            raise PacerError(f"pacer: no rider profile {spec.ref!r}")
        bike = BikeModel(mass_kg=prof.weight_kg + prof.bike_weight_kg, cda=BOT_CDA, crr=BOT_CRR)
        if spec.kit_auto and prof.kit:            # their own kit unless you chose colours
            spec.kit = (prof.kit[0], prof.kit[1])
        brain = BotBrain(prof, spec.value / 100.0, random.Random(f"pacer:{prof.id}:{seed}"))
        lab = f"{prof.name} {prof.wkg:.1f} W/kg" + ("" if spec.value == 100 else f" {spec.value:.0f}%")
        return Pacer(spec, bike, brain=brain, course=course_histogram(route, start_d, finish), label=lab,
                     ftp_w=float(prof.ftp_w), weight_kg=float(prof.weight_kg), start_d=start_d, start_el=start_el)
    if spec.kind == "activity":
        g = res.activity(spec.ref)
        if g is None:
            raise PacerError("pacer: no earlier ride to replay on this route")
        lab = "Ghost " + fmt_clock(g.finish_time) if g.length >= finish - start_d - 50 else "Ghost"
        if spec.value != 100:
            lab += f" {spec.value:.0f}%"
        p = Pacer(spec, bike, ghost=g, label=lab, **kw)
        p.scale = p.base_scale = spec.value / 100.0
        return p
    if spec.kind == "workout":
        w = res.workout(spec.ref) if spec.ref else None
        if w is None and res.session_workout is None and spec.ref:
            raise PacerError("pacer: no such workout")
        return Pacer(spec, bike, workout=w, **kw)
    return Pacer(spec, bike, **kw)


def build(specs: Sequence[PacerSpec], *, route, settings, end_d: Optional[float], start_d: float = 0.0,
          start_el: float = 0.0, crr_at: Optional[Callable] = None, resolver: Optional[Resolver] = None) -> PacerGroup:
    group = PacerGroup(route, end_d)
    for i, s in enumerate(specs[:MAX_PACERS]):
        group.add(make_pacer(s, route=route, settings=settings, end_d=end_d, start_d=start_d, start_el=start_el,
                             crr_at=crr_at, resolver=resolver, seed=i))
    return group
