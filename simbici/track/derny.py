"""Derny pacing ("tras moto"): you ride behind a small motorbike that holds a set speed.

On its wheel you save up to 60% of your air drag (draft.py); fall back and the shelter fades,
and getting back on takes a real effort, because the derny does not wait for you. Over the
session it winds up (a few km/h every few laps), and every few laps it pulls up the track for
a sprint: you go past it and sprint a lap on your own, then it comes back round, drops in
front of you and paces you back up to speed.

The gain-a-lap drill (``gain``): you attack off the derny while it carries on at the pace, as
the head of a bunch would. A marker on the track shows where the bunch is; gain half a lap on
it, or a whole lap and come up behind the derny again. There are no bunch riders drawn: the
bunch is only the marker and the gap on the HUD (real bunches are phase 2, with bots).

Positions are metres along the black line in the rider's frame (field.py).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Optional

from .field import BIKE_M, DERNY_M, Rider

STAYER_LANE = 2.3          # the derny pulls up to about the stayer's line (above the black line)
LANE_RATE = 0.8            # m/s sideways
WHEEL_GAP = 1.0            # where the derny drops in, and the bunch marker: 1 m off its back
ON_WHEEL_M = 3.0           # closer than this you are with it (pace, the drill)
PICKUP_WHEEL_M = 1.8       # pickup: it winds up only while you are this close, on its wheel
REJOIN_PLUS = 2.0          # m/s faster than you while it comes back round
GAIN_FAIL_M = 15.0         # the drill fails once you are this far behind the derny again
# m/s^2: winding up, easing off (gently, as a rider behind can only stop pedalling), and
# coming round or dropping back to you
ACCEL_UP, ACCEL_DOWN, ACCEL_REJOIN = 0.35, 0.3, 1.5
GAINS = ("off", "half", "full")
# what sets the pace: a speed (with its steps), a power (zone 2 or % FTP), or a workout
TARGETS = ("speed", "power", "workout")


def _num(v, lo, hi, default, cast=float):
    try:
        x = cast(v)
    except (TypeError, ValueError):
        return default
    if isinstance(x, float) and not math.isfinite(x):
        return default
    return max(lo, min(hi, x))


@dataclass
class DernyPlan:
    start_kmh: float = 40.0
    step_kmh: float = 2.0          # the speed rises this much...
    step_laps: int = 5             # ...every this many laps (0: a steady speed)
    max_kmh: float = 70.0
    sprint_laps: int = 10          # a sprint lap every this many laps (0: none)
    laps: int = 40                 # the session's length in laps (0: minutes, or until you stop)
    minutes: float = 0.0
    gain: str = "off"              # the gain-a-lap drill: off, half (a lap) or full
    target: str = "speed"          # speed | power | workout (power_pace.py)
    ftp_pct: float = 0.0           # power: % of FTP (0: the middle of your zone 2)
    cruise: bool = False           # power / workout: the driver corrects for your real power
    workout_id: str = ""           # workout: which one

    @classmethod
    def clean(cls, d) -> "DernyPlan":
        d = d if isinstance(d, dict) else {}
        p = cls()
        p.start_kmh = _num(d.get("start_kmh", p.start_kmh), 20, 80, p.start_kmh)
        p.step_kmh = _num(d.get("step_kmh", p.step_kmh), 0, 10, p.step_kmh)
        p.step_laps = _num(d.get("step_laps", p.step_laps), 0, 50, p.step_laps, int)
        p.max_kmh = max(p.start_kmh, _num(d.get("max_kmh", p.max_kmh), 20, 90, p.max_kmh))
        p.sprint_laps = _num(d.get("sprint_laps", p.sprint_laps), 0, 100, p.sprint_laps, int)
        p.laps = _num(d.get("laps", p.laps), 0, 1000, p.laps, int)
        p.minutes = _num(d.get("minutes", p.minutes), 0, 300, p.minutes)
        if p.laps:
            p.minutes = 0.0
        g = str(d.get("gain", p.gain)).lower()
        p.gain = g if g in GAINS else "off"
        tg = str(d.get("target", p.target)).lower()
        p.target = tg if tg in TARGETS else "speed"
        p.ftp_pct = _num(d.get("ftp_pct", 0.0), 0.0, 150.0, 0.0)
        if 0 < p.ftp_pct < 30:
            p.ftp_pct = 30.0
        p.cruise = d.get("cruise") is True
        wid = d.get("workout_id")
        p.workout_id = wid if isinstance(wid, str) and len(wid) <= 200 else ""
        if p.target == "workout" and not p.workout_id:
            p.target = "power"
        return p

    def target_kmh(self, laps_done: int) -> float:
        """The pace after `laps_done` whole laps."""
        steps = laps_done // self.step_laps if self.step_laps else 0
        return min(self.max_kmh, self.start_kmh + steps * self.step_kmh)

    def is_sprint_lap(self, lap: int) -> bool:
        """Lap `lap` (1 = the first) is a sprint: laps N, 2N, 3N..."""
        return bool(self.sprint_laps) and lap >= 1 and lap % self.sprint_laps == 0

    def next_step(self, laps_done: int) -> Optional[int]:
        """Laps until the pace next rises (None: steady, or already at the top)."""
        if not self.step_laps or not self.step_kmh or self.target_kmh(laps_done) >= self.max_kmh:
            return None
        return self.step_laps - laps_done % self.step_laps

    def next_sprint(self, lap: int) -> Optional[int]:
        """Laps from lap `lap` (being ridden) to the next sprint lap (0: this one)."""
        if not self.sprint_laps:
            return None
        return (-lap) % self.sprint_laps


class Derny:
    """The derny and its driver. Modes: pickup (rolls you up to speed: winds up only while you
    are on its wheel, within PICKUP_WHEEL_M), pace (holds the speed, does not wait), pull_up
    (up the track, easing, so you go past for the sprint), sprint (waits up there while you sprint the lap), rejoin
    (comes back round, faster than you, and drops in front), attack (the gain-a-lap drill:
    carries on at the pace while you ride away)."""

    kind = "derny"
    length = DERNY_M

    def __init__(self, plan: DernyPlan, lap_length: float = 250.0, rider_pos: float = 0.0):
        self.plan = plan
        self.L = lap_length
        self.pos = rider_pos + BIKE_M / 2 + WHEEL_GAP + DERNY_M     # just in front of you
        self.speed = 0.0
        self.lane = self.lane_target = 0.0
        self.mode = "pickup"
        self.sprint: Optional[dict] = None
        self.attack: Optional[dict] = None
        self.sprints: list[dict] = []
        self.gains: list[dict] = []
        self.cues: list[str] = []        # for the HUD: "sprint", "sprint_done", "gained", "gain_failed"
        self._last_sprint_lap = 0
        self.ends_at: Optional[float] = None     # the session's end (rider pos): no sprint past it
        self.pace_kmh: Optional[float] = None     # set by a power target (power_pace.py): the pace
        self.accel_up, self.accel_down = ACCEL_UP, ACCEL_DOWN

    # -------------------------------------------------------------- gaps ---
    def gap(self, me: Rider) -> float:
        """Metres from your front wheel to its back wheel, counted along the laps (negative:
        you are beside it or past it)."""
        return self.pos - self.length - (me.pos + BIKE_M / 2)

    def gained(self, me: Rider) -> float:
        """The gain-a-lap drill: how far you are ahead of the bunch marker."""
        return WHEEL_GAP - self.gap(me)

    def target(self, me: Rider) -> float:
        """The pace (m/s): a power target's, else the plan's after the laps you have done."""
        if self.pace_kmh is not None:
            return self.pace_kmh / 3.6
        return self.plan.target_kmh(int(math.floor(max(0.0, me.pos) / self.L))) / 3.6

    # ----------------------------------------------------------- control ---
    def start_attack(self, me: Rider, elapsed: float) -> bool:
        """The rider attacks for the gain-a-lap drill (only on the derny's wheel)."""
        if self.plan.gain == "off" or self.mode not in ("pace", "pickup") or self.gap(me) > ON_WHEEL_M:
            return False
        self.mode = "attack"
        self.attack = {"t0": elapsed, "target_m": self.L if self.plan.gain == "full" else self.L / 2}
        return True

    # -------------------------------------------------------------- tick ---
    def tick(self, dt: float, me: Rider, elapsed: float) -> None:
        if dt <= 0:
            return
        lap = int(math.floor(max(0.0, me.pos) / self.L)) + 1          # the lap being ridden
        target = self.target(me)
        # the gap now: you have moved for this tick already (the session moves you, then its
        # field), the derny not yet; without its step it saw you a tick's travel closer than
        # you are (2.5 m at 36 km/h), wound up with you still 4 m back and never let you on
        step = self.speed * dt
        gap = self.gap(me) + step
        # a sprint lap starts as you cross the line into it (not in the drill, nor past the end)
        if (self.plan.is_sprint_lap(lap) and lap != self._last_sprint_lap and self.mode in ("pace", "pickup")
                and (self.ends_at is None or me.pos < self.ends_at - 1.0)):
            self._last_sprint_lap = lap
            self.sprint = {"lap": lap, "from": (lap - 1) * self.L, "to": lap * self.L, "t0": elapsed, "max": 0.0}
            self.mode = "pull_up"
            self.cues.append("sprint")
        want, up, down = target, self.accel_up, self.accel_down
        if self.mode in ("pace", "pickup") and gap < -(self.length + BIKE_M):
            self.mode = "rejoin"          # you went clear past it: it comes round and drops in front
        if self.mode == "pickup":
            if gap > ON_WHEEL_M:          # wait for you: a little slower than you until you are on
                want, down = min(target, max(0.0, me.speed - 0.7)), ACCEL_REJOIN
            elif gap > PICKUP_WHEEL_M:    # nearly on: let you close onto its wheel, where the shelter is,
                want, down = min(target, max(0.0, me.speed - 0.3)), ACCEL_REJOIN   # before winding up
            elif self.speed >= target - 0.3:
                self.mode = "pace"
            elif gap < 0.6:               # you are pushing it: keep in front
                up = ACCEL_REJOIN
        elif self.mode in ("pull_up", "sprint"):
            self.lane_target = STAYER_LANE
            want = 0.85 * (me.speed if self.mode == "pull_up" else target)
            down = ACCEL_REJOIN
            if self.mode == "pull_up" and gap < -(self.length + BIKE_M):
                self.mode = "sprint"
            s = self.sprint
            if s is not None:
                s["max"] = max(s["max"], me.speed)
                if me.pos >= s["to"]:
                    back = (me.pos - s["to"]) / me.speed if me.speed > 0.5 else 0.0
                    t = elapsed - back - s["t0"]
                    self.sprints.append({"lap": s["lap"], "time_s": round(t, 3),
                                         "kmh": round(self.L / t * 3.6, 2) if t > 0 else 0.0,
                                         "max_kmh": round(s["max"] * 3.6, 1)})
                    self.sprint = None
                    self.mode = "rejoin"
                    self.cues.append("sprint_done")
        elif self.mode == "attack":
            a = self.attack
            got = WHEEL_GAP - gap         # self.gained(me), with the gap now
            if got >= a["target_m"] - (WHEEL_GAP if a["target_m"] >= self.L else 0.0):
                self.gains.append({"target_m": a["target_m"], "time_s": round(elapsed - a["t0"], 1), "ok": True})
                self.attack = None
                self.cues.append("gained")
                if a["target_m"] >= self.L:
                    self.pos += self.L     # you lapped it: it is on your wheel's lap again
                    self.mode = "pace"
                else:
                    self.mode = "rejoin"
            elif got < -GAIN_FAIL_M:
                self.gains.append({"target_m": a["target_m"], "time_s": round(elapsed - a["t0"], 1), "ok": False})
                self.attack = None
                self.cues.append("gain_failed")
                self.mode = "pickup"
        if self.mode == "rejoin":
            self.lane_target = STAYER_LANE
            want, up = max(target * 0.9, me.speed + REJOIN_PLUS), ACCEL_REJOIN
            if self.gap(me) + step >= WHEEL_GAP:   # past you: drop in front and pace you back on
                self.lane_target = 0.0
                self.mode = "pickup"
        elif self.mode in ("pace", "pickup", "attack"):
            self.lane_target = 0.0
        # move
        dv = want - self.speed
        acc = up if dv > 0 else down
        self.speed = max(0.0, self.speed + max(-acc * dt, min(acc * dt, dv)))
        self.pos += self.speed * dt
        dl = self.lane_target - self.lane
        self.lane += max(-LANE_RATE * dt, min(LANE_RATE * dt, dl))

    def take_cues(self) -> list[str]:
        out, self.cues = self.cues, []
        return out

    # ------------------------------------------------------------ report ---
    def state(self, me: Rider) -> dict:
        lap = int(math.floor(max(0.0, me.pos) / self.L)) + 1
        out = {"kind": "derny", "pos": round(self.pos, 2), "lane": round(self.lane, 2),
               "speed_kmh": round(self.speed * 3.6, 1), "mode": self.mode,
               "gap_m": round(self.gap(me), 1), "target_kmh": round(self.target(me) * 3.6, 1),
               "next_step": None if self.pace_kmh is not None else self.plan.next_step(lap - 1), "next_sprint": self.plan.next_sprint(lap),
               "sprints": len(self.sprints), "gain": self.plan.gain}
        if self.sprint is not None:
            out["sprint"] = {"lap": self.sprint["lap"], "to_go_m": round(max(0.0, self.sprint["to"] - me.pos), 1)}
        if self.attack is not None:
            out["attack"] = {"gained_m": round(self.gained(me), 1), "target_m": self.attack["target_m"]}
        if self.mode == "attack":
            out["bunch_pos"] = round(self.pos - self.length - WHEEL_GAP, 2)     # the marker
        return out

    def summary(self) -> dict:
        return {"plan": asdict(self.plan), "sprints": self.sprints, "gains": self.gains}
