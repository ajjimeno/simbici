"""The race simulation: every competitor on one road, timing, leaderboard and results.

Owned by the ENGINE builder (docs/racing.md, "Engine"). Pure: no I/O, no wall clock, no
asyncio. The hub (central or in-process) creates one RaceEngine per event at the gun,
calls ``tick(dt)`` every TICK_S, feeds real riders' states in with ``update_real`` and
publishes ``field()`` / ``rows()``; when ``done`` it stores ``results()``.

Bots ride on the same physics as the rider (physics.BikeModel, route grade at their
position) and draft each other and real riders (group.draft_saving) when the event allows.
Real riders are moved by their own simbici: the engine only checks their claims are
plausible and extrapolates between updates (group.extrapolate style).

Readings of the contract where it left room:
- Time trial start order: categories in event order; a category's first rider starts at
  its ``start_offset_s`` or, if later, one interval after the previous category's last
  starter (so categories follow each other down the ramp).
- ``gap_s`` of a racing rider: their elapsed now minus the reference's time at their
  distance, interpolated in the reference's 50 m track; where the reference has no track
  past that distance yet (a rider level with the leader), the two tracks are compared at
  their last common 50 m mark. Gaps are never negative.
- A real rider finishes on a report at (or within 1 m of) the race distance, or a
  "finished" report within 10 m of it (rounding in their simbici). Their timing-line
  crossings and 50 m track come from their reports; between reports the leaderboard shows
  them extrapolated (never past the line).
- Closing is per category: in a road race a category closes CLOSE_AFTER_S after *its*
  first finisher (otherwise a slow category on a long course would be all DNF when the
  fastest one finishes). In a time trial a category closes at its last starter's start +
  its winning time + CLOSE_AFTER_S (late starters are never cut short, and a rider waiting
  for their slot is never DNS by it).
  The race closes when nobody is left racing or waiting, or at MAX_RACE_S.
- Places and points at lines and the finish follow the crossing times, not the order the
  crossings reach the engine (a real rider's report can arrive after a bot that crossed
  later): each new crossing re-scores its line / the finish for its category.
- Real riders' claims: the distance may grow by at most what a rider could ride since the
  last report (no fresh allowance per report: a token bucket with BURST_S of slack at
  MAX_SPEED_KMH), and never faster than a physics ceiling: BikeModel at CEIL_POWER_X x their
  FTP, very aero (CEIL_CDA, full draft when the event drafts), low rolling resistance,
  0.7-1.4 x their weight, on the steepest descent ahead. Reported power is capped at
  MAX_POWER_X x FTP. A late entrant in a road race has LATE_GRACE_S from sign-up to start.
  On top of that the power check (PC_*): riding further over a minute than ``speed_power_ratio``
  x what their reported power gives flags them (``implausible()``; the hub puts their result
  under review) and, with ``speed_power_clamp``, holds their distance to that.
- Timing point results: in a time trial every point is reported as kind "split".
  Crossings are listed by time since the rider's own start.
"""
from __future__ import annotations

import bisect
import collections
import math
import random
from typing import Optional, Sequence

from ..group import draft_saving
from ..physics import BikeModel, horizontal_speed
from ..route import Route
from ..segments import find_climbs
from .bots import CDA, CRR, BotBrain, BotContext
from .events import Entrant, Event
from .protocol import CLOSE_AFTER_S, LATE_JOIN_S, MAX_RACE_S, MAX_SPEED_KMH, STALE_S

# Points (index 0 = first). Per category; a rider scores at a line only once per crossing.
FINISH_POINTS = [25, 20, 16, 13, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]   # road race points jersey
SPRINT_POINTS = [10, 8, 6, 5, 4, 3, 2, 1]
KOM_POINTS = {"HC": [20, 15, 12, 10, 8, 6, 4, 2], "Cat 1": [10, 8, 6, 4, 2, 1],
              "Cat 2": [5, 3, 2, 1], "Cat 3": [2, 1], "Cat 4": [1]}
TRACK_STEP_M = 50.0          # every racer's time is recorded each this many metres (for gap_s)
DRAFT_RANGE_M = 15.0
SEE_M = 200.0                # a bot sees riders this far ahead / behind
GROUP_GAP_M = 10.0
MIN_GAP_M = 0.8             # a rider level with another drafts as if this far behind
BURST_S = 2.0               # real riders: report jitter allowed, as seconds at MAX_SPEED_KMH
FIRST_REPORT_S = 5.0        # a rider's first report may cover at most this long since their start
CEIL_POWER_X = 3.0          # the speed ceiling assumes this x FTP for as long as they like ...
CEIL_CDA, CEIL_CRR = 0.18, 0.001   # ... on a time-trial position and perfect tyres
MAX_POWER_X = 6.0           # reported power above this x FTP is not believed
LATE_GRACE_S = 120.0        # road race: a late entrant may start up to this long after signing up
# The power check: the distance a real rider claims over PC_WINDOW_S against what BikeModel
# gives at the power they report, on the route's grade (momentum carried, so descents are
# covered), generously aero (PC_CDA, the full draft when the event drafts), on fast tyres.
PC_CDA = 0.20
PC_CRR = 0.002
PC_WINDOW_S = 60.0
PC_MIN_S = 30.0             # judged once this much of the window is covered
PC_SLACK_M = 50.0           # plus this much (jitter, rounding)
_CLASS = {"finished": 0, "racing": 1, "waiting": 2, "dnf": 3, "dns": 4}


class _Racer:
    """One competitor's race state."""
    __slots__ = ("idx", "e", "bot", "start", "state", "dist", "v", "power", "draft", "time_s", "seq",
                 "track", "points", "kom", "next_x", "energy", "ride_s", "heard_t", "rep_d", "rep_e",
                 "rep_v", "brain", "model", "allow", "vcap", "fin_pts", "join_by")

    def __init__(self, idx: int, e: Entrant):
        self.idx, self.e, self.bot = idx, e, e.is_bot
        self.start = 0.0
        self.state = "waiting"
        self.dist = self.v = self.power = self.draft = 0.0
        self.time_s: Optional[float] = None    # final time (finished) or time at abandoning (dnf)
        self.seq = 0                           # finishing order (ties)
        self.track: list = []                  # elapsed at 0, 50, 100 ... m
        self.points = self.kom = 0
        self.next_x = 0                        # next timing crossing (index into RaceEngine._lines)
        self.energy = self.ride_s = 0.0        # for avg_power
        self.heard_t: Optional[float] = None   # real riders: race clock of the last report
        self.rep_d = self.rep_e = self.rep_v = 0.0
        self.brain: Optional[BotBrain] = None
        self.model: Optional[BikeModel] = None
        self.allow = self.vcap = 0.0           # real riders: distance allowance (m), speed ceiling
        self.fin_pts = 0                       # finish points (re-scored as crossings arrive)
        self.join_by: Optional[float] = None   # real riders: DNS if not heard by (None: start + LATE_JOIN_S)


class _PowerCheck:
    """A real rider's power model: speed, and per report (t, metres claimed, metres modelled)."""
    __slots__ = ("v", "win", "budget", "flag")

    def __init__(self):
        self.v = 0.0
        self.win: collections.deque = collections.deque()
        self.budget = PC_SLACK_M
        self.flag: Optional[dict] = None

    def add(self, t: float, gain: float, model: float) -> None:
        self.win.append((t, gain, model))
        while self.win and self.win[0][0] < t - PC_WINDOW_S:
            self.win.popleft()

    def model_sum(self) -> float:
        return sum(m for _, _, m in self.win)

    def window(self, t: float) -> tuple:
        """(seconds covered, metres claimed, metres modelled) over the window."""
        if len(self.win) < 2:
            return 0.0, 0.0, 0.0
        first = self.win[0][0]
        return (t - first, sum(g for ti, g, _ in self.win if ti > first),
                sum(m for ti, _, m in self.win if ti > first))


class RaceEngine:
    def __init__(self, event: Event, route: Route, entrants: Sequence[Entrant], seed: int = 0):
        """``route`` is the ridden route (already out-and-back when event.out_and_back);
        one lap = route.length; race distance = event.laps x route.length.
        ``entrants``: real riders (is_bot False) and bots (from bots.make_field).

        Start offsets (seconds after the gun, fixed here): road race: the category's
        start_offset_s. Time trial: categories in event order, each from its
        start_offset_s; within a category real riders first (in sign-up order), then bots by
        ascending W/kg, one every event.tt_interval_s.
        Everyone starts at distance 0 in state "waiting"; t = 0."""
        self.event, self.route, self.seed = event, route, seed
        self.tt = event.format == "tt"
        self.drafting = bool(event.drafting) and not self.tt
        self.lap = float(route.length) or 1.0
        self.laps = max(1, int(event.laps))
        self.distance = float(event.distance_m) if event.route_distance_m > 0 else round(self.lap * self.laps, 1)
        self.t = 0.0
        self.phase = "racing"
        self._first_finish: dict = {}          # category -> race clock of its first finisher
        self._seq = 0
        self._version = 0
        self._rows_cache: Optional[tuple] = None
        self._cat_order = {c.id: i for i, c in enumerate(event.categories)}
        # timing lines over the whole race, in race order: (race distance, tp, lap)
        self._lines = sorted(((d, tp, lap) for tp in event.timing_points
                              for lap, d in tp.crossings(self.lap, self.laps) if 0 < d < self.distance),
                             key=lambda x: x[0])
        self._crossings: list = [[] for _ in self._lines]
        self._line_order: list = [[] for _ in self._lines]   # [(race clock, tie, idx, racer, crossing)]
        self._finishers: dict = {}             # category -> [(race clock, tie, seq, racer)]
        self._win: dict = {}                   # TT: category -> winning time
        self._best: dict = {}                  # TT: category -> fastest time to each 50 m mark
        self._grade_fn()
        self._climbs()
        self._course = self._course_bins()
        self.racers: list = []
        self._by_id: dict = {}
        self.speed_power_ratio = 1.2       # 0: no power check (the hub sets these from its Policy)
        self.speed_power_clamp = False
        self._pc: dict = {}                # real rider id -> _PowerCheck
        for e in entrants:
            if e.id not in self._by_id:
                self._add(e)
        self._assign_starts()
        self._bot_traits()

    # ---- set-up --------------------------------------------------------------------
    def _add(self, e: Entrant) -> _Racer:
        r = _Racer(len(self.racers), e)
        if e.is_bot:
            r.brain = BotBrain(e.to_profile(), self.event.bot_difficulty,
                               random.Random(self.seed * 1_000_003 + r.idx))
            r.model = BikeModel(mass_kg=e.weight_kg + e.bike_weight_kg, cda=CDA, crr=CRR)
        self.racers.append(r)
        self._by_id[e.id] = r
        return r

    def _cat_start(self, cid: str) -> float:
        c = self.event.category(cid)
        return float(c.start_offset_s) if c else 0.0

    def _assign_starts(self) -> None:
        if not self.tt:
            for r in self.racers:
                r.start = self._cat_start(r.e.category)
            return
        step = float(self.event.tt_interval_s)
        nxt = 0.0
        cats = sorted({r.e.category for r in self.racers}, key=lambda c: (self._cat_order.get(c, 99), c))
        for cid in cats:
            mine = [r for r in self.racers if r.e.category == cid]
            real = sorted((r for r in mine if not r.bot), key=lambda r: (r.e.joined_at, r.idx))
            bots = sorted((r for r in mine if r.bot), key=lambda r: (r.e.wkg, r.idx))
            at = max(self._cat_start(cid), nxt)
            for r in real + bots:
                r.start = at
                at += step
            nxt = at

    def _bot_traits(self) -> None:
        """Aggression from each bot's W/kg rank in its category; who goes for lines."""
        diff = self.event.bot_difficulty
        cats: dict = {}
        for r in self.racers:
            cats.setdefault(r.e.category, []).append(r)
        for rs in cats.values():
            bots = sorted((r for r in rs if r.bot), key=lambda r: (r.e.wkg, r.idx))
            if not bots:
                continue
            wkgs = sorted(r.e.wkg for r in bots)
            med_wkg = wkgs[len(wkgs) // 2]
            for i, r in enumerate(bots):
                frac = i / (len(bots) - 1) if len(bots) > 1 else 0.5
                r.brain.aggression = (0.5 + 1.5 * frac) * max(0.2, 1.0 + (diff - 1.0) * 4.0)
            aggs = sorted(r.brain.aggression for r in bots)
            med_agg = aggs[len(aggs) // 2]
            for r in bots:
                r.brain.sprinter = r.brain.aggression > med_agg or len(bots) == 1
                r.brain.climber = r.e.wkg > med_wkg or len(bots) == 1

    def _grade_fn(self) -> None:
        rt = self.route
        self._dist, self._grade, self._ele = rt.dist, rt.grade, rt.ele

    def _at(self, d: float) -> tuple:
        """(grade %, elevation) at race distance d."""
        x = d - self.lap * min(self.laps - 1, int(d // self.lap))
        dist = self._dist
        i = max(0, min(len(dist) - 2, bisect.bisect_right(dist, x) - 1))
        seg = dist[i + 1] - dist[i]
        f = 0.0 if seg <= 0 else min(1.0, max(0.0, (x - dist[i]) / seg))
        return (self._grade[i] + (self._grade[i + 1] - self._grade[i]) * f,
                self._ele[i] + (self._ele[i + 1] - self._ele[i]) * f)

    def _climbs(self) -> None:
        """Top of the climb for each 50 m of a lap (None: not on a climb)."""
        n = int(self.lap // TRACK_STEP_M) + 2
        self._climb_end: list = [None] * n
        pts = self.route.data.get("points") or []
        for c in find_climbs(pts):
            for k in range(int(c["start_m"] // TRACK_STEP_M), min(n, int(c["end_m"] // TRACK_STEP_M) + 1)):
                self._climb_end[k] = c["end_m"]

    def _climb_left(self, d: float) -> Optional[float]:
        x = d - self.lap * min(self.laps - 1, int(d // self.lap))
        k = int(x // TRACK_STEP_M)
        end = self._climb_end[k] if 0 <= k < len(self._climb_end) else None
        return end - x if end is not None and end > x else None

    def _course_bins(self) -> list:
        """[(grade %, metres)] of the whole race at 1% resolution (time trial pacing)."""
        bins: dict = {}
        x = 0.0
        while x < self.lap:
            g = round(self._at(x)[0])
            step = min(TRACK_STEP_M, self.lap - x)
            bins[g] = bins.get(g, 0.0) + step * self.laps
            x += TRACK_STEP_M
        return sorted(bins.items())

    # ---- API -----------------------------------------------------------------------
    @property
    def done(self) -> bool:
        """The race is over (phase "finished"): everyone finished / dnf / dns, or closed."""
        return self.phase == "finished"

    def start_offset(self, rider_id: str) -> Optional[float]:
        r = self._by_id.get(rider_id)
        return None if r is None else r.start

    def add_entrant(self, entrant: Entrant) -> float:
        """A real rider signing up after the gun (within LATE_JOIN_S). Returns their start
        offset: road race the category's offset (they start behind); time trial the next
        free slot at least 30 s from now."""
        r = self._by_id.get(entrant.id)
        if r is not None:
            return r.start
        r = self._add(entrant)
        base = self._cat_start(entrant.category)
        if self.tt:
            step = float(self.event.tt_interval_s)
            last = max((x.start for x in self.racers if x is not r), default=base - step)
            k = max(0, math.ceil((max(last + step, self.t + 30.0) - base) / step))
            r.start = base + k * step
        else:
            r.start = base
            r.join_by = max(base + LATE_JOIN_S, self.t + LATE_GRACE_S)
        self._version += 1
        return r.start

    def update_real(self, rider_id: str, state: dict) -> bool:
        """A real rider's state (protocol.clean_rider_state) at race time ``self.t``.

        Ignored (False) before their start, for bots, unknown ids, finished/dnf riders.
        ``state["distance"]`` is from their own start line: race distance. Plausibility (see
        the module docstring): the distance grows at most by the allowance earned since the
        last report and never goes back; a bigger claim is clamped. Crossing the race distance finishes them
        (time interpolated within the update). state "riding" -> racing; first update after
        their start also marks them racing."""
        r = self._by_id.get(rider_id)
        if (r is None or r.bot or self.done or r.state not in ("waiting", "racing")
                or self.t < r.start or not isinstance(state, dict)):
            return False
        if r.state == "waiting":
            if self.t > self._join_by(r):
                return False
            # the allowance runs from when they were first heard (a few seconds' grace for a
            # slow first report), not from their start: a late joiner starts at the line
            r.state, r.track, r.heard_t = "racing", [0.0], max(r.start, self.t - FIRST_REPORT_S)
            r.rep_d = r.rep_e = r.vcap = 0.0
            r.allow = MAX_SPEED_KMH / 3.6 * BURST_S
        try:
            claim = float(state.get("distance") or 0.0)
            speed = float(state.get("speed_kmh") or 0.0) / 3.6
            power = float(state.get("power") or 0.0)
        except (TypeError, ValueError, OverflowError):
            return False
        if not (math.isfinite(claim) and math.isfinite(speed) and math.isfinite(power)):
            return False
        since = max(0.0, self.t - r.heard_t)
        vmax = MAX_SPEED_KMH / 3.6
        v_lim = self._speed_ceiling(r, since)
        # a token bucket: what they could ride since the last report, plus a little carried
        # over for jitter; reports in quick succession share it instead of each adding some
        r.allow = min(r.allow + v_lim * since, v_lim * since + vmax * BURST_S)
        d1 = min(max(claim, r.rep_d), r.rep_d + r.allow)
        if self.speed_power_ratio > 0:
            d1 = self._power_check(r, since, min(3000.0, MAX_POWER_X * r.e.ftp_w, max(0.0, power)), d1)
        r.allow = max(0.0, r.allow - (d1 - r.rep_d))
        e0, e1 = r.rep_e, self.t - r.start
        r.energy += r.power * since
        r.ride_s += since
        r.power = min(3000.0, MAX_POWER_X * r.e.ftp_w, max(0.0, power))
        r.v = min(v_lim, max(0.0, speed))
        finishing = d1 >= self.distance - 1.0 or (state.get("state") == "finished" and d1 >= self.distance - 10.0)
        events: list = []
        self._advance(r, r.rep_d, max(d1, self.distance) if finishing else d1, e0, e1, events)
        if finishing:     # when they crossed the line, between the last report and this one
            if d1 > max(r.rep_d, self.distance):
                fin = e0 + (e1 - e0) * (self.distance - r.rep_d) / (d1 - r.rep_d)
            else:         # their simbici stops at the line: from the speed they were doing
                v = (r.rep_v + r.v) / 2 if r.rep_v > 0 and r.v > 0 else max(r.rep_v, r.v)
                v = horizontal_speed(v, self._at(r.rep_d)[0])      # map metres a second, like the course
                fin = e1 if v <= 0.5 else min(e1, max(e0, e0 + (self.distance - r.rep_d) / v))
            events.append((fin, -(d1 - self.distance), r.idx, "finish", r, None))
        r.rep_d, r.rep_e, r.rep_v, r.heard_t = min(d1, self.distance), e1, r.v, self.t
        r.dist = r.rep_d
        self._apply(events)
        self._version += 1
        return True

    def _power_check(self, r: _Racer, since: float, power: float, d1: float) -> float:
        """Advance the rider's power model by ``since`` and judge the last PC_WINDOW_S;
        returns d1, held to the model when speed_power_clamp."""
        pc = self._pc.get(r.e.id)
        if pc is None:
            pc = self._pc[r.e.id] = _PowerCheck()
        grade, ele = self._at(r.rep_d)
        cda = PC_CDA * (1.0 - (0.45 if self.drafting else 0.0))
        bike = BikeModel(mass_kg=r.e.weight_kg + r.e.bike_weight_kg, cda=cda, crr=PC_CRR, efficiency=1.0)
        v0 = pc.v
        pc.v = min(MAX_SPEED_KMH / 3.6, bike.step(v0, max(power, r.power), grade, since, ele)) if since > 0 else v0
        model = horizontal_speed((v0 + pc.v) / 2, grade) * since   # map metres, as reported
        ratio = self.speed_power_ratio
        if self.speed_power_clamp:
            pc.budget = min(pc.budget + model * ratio, pc.model_sum() * ratio + PC_SLACK_M + model * ratio)
            d1 = min(d1, r.rep_d + max(0.0, pc.budget))
            pc.budget -= d1 - r.rep_d
        pc.add(self.t, d1 - r.rep_d, model)
        span, gain, want = pc.window(self.t)
        if span >= PC_MIN_S and gain > want * ratio + PC_SLACK_M:
            if pc.flag is None or gain - want > pc.flag["claimed_m"] - pc.flag["power_model_m"]:
                pc.flag = {"claimed_m": round(gain), "power_model_m": round(want), "window_s": round(span),
                           "at_m": round(r.rep_d)}
        return d1

    def implausible(self) -> dict:
        """{rider id: evidence} of real riders who rode further than their reported power
        allows (the power check): the worst minute's claimed and modelled metres."""
        return {rid: dict(pc.flag) for rid, pc in self._pc.items() if pc.flag is not None}

    def _join_by(self, r: _Racer) -> float:
        return r.start + LATE_JOIN_S if r.join_by is None else r.join_by

    def _speed_ceiling(self, r: _Racer, since: float) -> float:
        """The fastest (m/s) a real rider can plausibly have gone over the last ``since``
        seconds; r.vcap follows their best case (BikeModel from vcap at CEIL_POWER_X x FTP)
        so speed carried from a descent is allowed for as long as it would last."""
        vmax = MAX_SPEED_KMH / 3.6
        if since <= 0:
            return max(r.vcap, 0.1)
        # the steepest descent within reach
        grade, ele = self._at(r.rep_d)
        reach = min(vmax * (since + BURST_S), self.distance - r.rep_d)
        n = min(200, int(reach // 25.0))
        for k in range(1, n + 1):
            g, e = self._at(r.rep_d + k * 25.0)
            if g < grade:
                grade, ele = g, e
        cda = CEIL_CDA * (1.0 - (0.45 if self.drafting else 0.0))
        p = CEIL_POWER_X * r.e.ftp_w
        mass = r.e.weight_kg + r.e.bike_weight_kg
        v0 = r.vcap
        r.vcap = min(vmax, max(BikeModel(mass_kg=m, cda=cda, crr=CEIL_CRR, efficiency=1.0).step(v0, p, grade, since, ele)
                               for m in (0.7 * mass, 1.4 * mass)))
        return max(v0, r.vcap, 0.1)

    def withdraw(self, rider_id: str) -> None:
        """The rider abandons: DNF (DNS before their start)."""
        r = self._by_id.get(rider_id)
        if r is None or r.state not in ("waiting", "racing"):
            return
        if r.state == "waiting":
            r.state = "dns"
        else:
            r.state, r.time_s = "dnf", round(self.t - r.start, 2)
            r.v = r.power = r.draft = 0.0
        self._version += 1

    # ---- the simulation ---------------------------------------------------------------
    def tick(self, dt: float) -> None:
        """Advance the race by ``dt`` seconds (the hub passes TICK_S; must work for any
        0 < dt <= 1). In order: start riders whose offset has come; bots: draft from
        the gaps ahead (event.drafting and road only), BotBrain power, BikeModel.step on the
        route grade at their lap distance (route.at), move; real riders: extrapolate from
        their last update (at most STALE_S; then DNF); record timing point crossings and the
        TRACK_STEP_M time track; finish riders reaching event.distance_m (interpolated
        time); real riders not heard by start + LATE_JOIN_S -> DNS; close the race (phase
        finished, everyone still racing DNF) when nobody is left racing or waiting, at
        first finish + CLOSE_AFTER_S (per category, see the module docstring), or at
        MAX_RACE_S."""
        if self.done or not dt > 0:
            return
        while dt > 1e-9:            # longer steps in pieces the physics handles
            h = min(1.0, dt)
            self._tick(h)
            dt -= h
            if self.done:
                break
        self._version += 1

    def _tick(self, dt: float) -> None:
        t0 = self.t
        t1 = self.t = round(t0 + dt, 6)
        for r in self.racers:                               # 1. starts
            if r.state == "waiting" and r.bot and r.start <= t1:
                r.state, r.track, r.v = "racing", [0.0], 0.0
        racing = [r for r in self.racers if r.state == "racing"]
        racing.sort(key=lambda r: (-r.dist, r.idx))         # 2. who is near whom
        n = len(racing)
        pos = [r.dist for r in racing]                      # where everyone was at t0
        vel = [r.v for r in racing]
        groups = [1] * n
        i = 0
        while i < n:                                        # chains of riders < 10 m apart
            j = i
            while j + 1 < n and racing[j].dist - racing[j + 1].dist < GROUP_GAP_M:
                j += 1
            for k in range(i, j + 1):
                groups[k] = j - i + 1
            i = j + 1
        for k, r in enumerate(racing):
            if self.drafting:
                gaps = []
                a = k - 1
                while a >= 0 and racing[a].dist - r.dist < DRAFT_RANGE_M:
                    # riders level with each other are side by side in the bunch: some shelter
                    gaps.append(max(MIN_GAP_M, racing[a].dist - r.dist))
                    a -= 1
                r.draft = draft_saving(gaps) if gaps else 0.0
            else:
                r.draft = 0.0
        events: list = []
        for k, r in enumerate(racing):                      # 3. bots ride
            if not r.bot:
                continue
            ahead = k - 1 if k > 0 and pos[k - 1] - pos[k] < SEE_M else None
            behind = k + 1 if k + 1 < n and pos[k] - pos[k + 1] < SEE_M else None
            h = t1 - max(t0, r.start)
            if h <= 0:
                continue
            grade, ele = self._at(r.dist)
            ctx = self._context(r, t0, grade, ele, groups[k],
                                None if ahead is None else pos[ahead] - pos[k],
                                None if behind is None else pos[k] - pos[behind],
                                None if ahead is None else vel[ahead])
            p = r.brain.power(ctx, h)
            m = r.model
            m.cda = CDA * (1.0 - r.draft)
            v1 = m.step(r.v, p, grade, h, ele)
            d1 = r.dist + horizontal_speed((r.v + v1) / 2.0, grade) * h
            e0, e1 = max(0.0, t0 - r.start), t1 - r.start
            r.power, r.v = p, v1
            r.energy += p * h
            r.ride_s += h
            self._advance(r, r.dist, d1, e0, e1, events)
            r.dist = min(d1, self.distance)
        self._apply(events)
        for r in self.racers:                               # 4. real riders
            if r.bot:
                continue
            if r.state == "racing":
                since = t1 - r.heard_t
                if since >= STALE_S:
                    r.state, r.time_s = "dnf", round(r.heard_t - r.start, 2)
                    r.v = r.power = r.draft = 0.0
                else:
                    r.dist = min(self.distance - 0.1, r.rep_d + horizontal_speed(r.rep_v, self._at(r.rep_d)[0]) * since)
            elif r.state == "waiting" and t1 > self._join_by(r):
                r.state = "dns"
        self._maybe_close()

    def _context(self, r: _Racer, t0: float, grade: float, ele: float, group: int, gap_ahead: Optional[float],
                 gap_behind: Optional[float], speed_ahead: Optional[float]) -> BotContext:
        to_line, kind = None, None
        for x in range(r.next_x, len(self._lines)):
            d, tp, _ = self._lines[x]
            if d - r.dist > 1000:
                break
            if tp.kind in ("sprint", "kom") and not self.tt:
                to_line, kind = d - r.dist, tp.kind
                break
        return BotContext(
            t=t0, elapsed=max(0.0, t0 - r.start), distance=r.dist, to_finish_m=self.distance - r.dist,
            speed=r.v, grade=grade, draft=r.draft,
            gap_ahead_m=gap_ahead, gap_behind_m=gap_behind, speed_ahead=speed_ahead, group_size=group,
            climb_left_m=self._climb_left(r.dist), to_sprint_m=to_line, sprint_kind=kind,
            fmt="tt" if self.tt else "road", altitude=ele, course=self._course, lap_m=self.lap)

    def _advance(self, r: _Racer, d0: float, d1: float, e0: float, e1: float, events: list) -> None:
        """Record what a rider passed going from d0 (at elapsed e0) to d1 (e1): 50 m marks,
        timing lines, the finish (as events, applied in time order)."""
        if d1 <= d0:
            return

        def when(x):
            return e0 + (e1 - e0) * (x - d0) / (d1 - d0)

        k = len(r.track)
        while k * TRACK_STEP_M <= min(d1, self.distance):
            v = round(when(k * TRACK_STEP_M), 3)
            r.track.append(v)
            if self.tt:
                best = self._best.setdefault(r.e.category, [])
                if k < len(best):
                    best[k] = min(best[k], v)
                else:
                    best.append(v)
            k += 1
        while r.next_x < len(self._lines) and self._lines[r.next_x][0] <= d1:
            events.append((when(self._lines[r.next_x][0]), -(d1 - self._lines[r.next_x][0]), r.idx,
                           "line", r, r.next_x))
            r.next_x += 1
        if r.bot and d1 >= self.distance and r.state == "racing":
            events.append((when(self.distance), -(d1 - self.distance), r.idx, "finish", r, None))

    def _apply(self, events: list) -> None:
        """Record crossings of lines and the finish; places go by crossing time (re-scored)."""
        events.sort(key=lambda ev: (round(ev[4].start + ev[0], 2), ev[1], ev[2]))
        for el, tie, _, what, r, x in events:
            cat = r.e.category
            at = (round(r.start + el, 3), tie, r.idx)
            if what == "line":
                c = {"id": r.e.id, "category": cat, "time_s": round(el, 2), "points": 0}
                self._crossings[x].append(c)
                bisect.insort(self._line_order[x], (*at, id(c), r, c))
                self._score_line(x, cat)
            elif r.state == "racing":
                self._seq += 1
                r.state, r.seq, r.time_s = "finished", self._seq, round(el, 2)
                r.dist, r.v, r.power, r.draft = self.distance, 0.0, 0.0, 0.0
                fin = self._finishers.setdefault(cat, [])
                bisect.insort(fin, (*at, r.seq, r))
                if self.tt:
                    self._win[cat] = min(self._win.get(cat, r.time_s), r.time_s)
                else:
                    for place, f in enumerate(fin):
                        rr = f[-1]
                        pts = FINISH_POINTS[place] if place < len(FINISH_POINTS) else 0
                        rr.points += pts - rr.fin_pts
                        rr.fin_pts = pts
                self._first_finish[cat] = min(self._first_finish.get(cat, r.start + el), r.start + el)

    def _score_line(self, x: int, cat: str) -> None:
        """(Re)award a timing line's places in one category, in crossing order."""
        tp = self._lines[x][1]
        if self.tt or tp.kind not in ("sprint", "kom"):
            return
        table = SPRINT_POINTS if tp.kind == "sprint" else KOM_POINTS.get(tp.kom_category or "Cat 4", [])
        place = 0
        for *_, r, c in self._line_order[x]:
            if r.e.category != cat:
                continue
            pts = table[place] if place < len(table) else 0
            place += 1
            if pts != c["points"]:
                if tp.kind == "sprint":
                    r.points += pts - c["points"]
                else:
                    r.kom += pts - c["points"]
                c["points"] = pts

    def _maybe_close(self) -> None:
        """Road race: a category closes CLOSE_AFTER_S after its first finisher (everyone
        still out is DNF). Time trial: at its last starter's start + the winning time +
        CLOSE_AFTER_S, and only for riders on the road. The race closes when nobody is
        left, or at MAX_RACE_S."""
        everyone = self.t >= MAX_RACE_S
        live = False
        last: dict = {}
        if self.tt and self._win:
            for r in self.racers:
                last[r.e.category] = max(last.get(r.e.category, 0.0), r.start)
        for r in self.racers:
            if r.state not in ("waiting", "racing"):
                continue
            if self.tt:
                win = self._win.get(r.e.category)
                out = r.state == "racing" and win is not None and self.t >= last[r.e.category] + win + CLOSE_AFTER_S
            else:
                first = self._first_finish.get(r.e.category)
                out = first is not None and self.t >= first + CLOSE_AFTER_S
            if everyone or out:
                if r.state == "racing":
                    r.state, r.time_s = "dnf", round(self.t - r.start, 2)
                    r.v = r.power = r.draft = 0.0
                else:
                    r.state = "dns"
            else:
                live = True
        if not live:
            self.phase = "finished"

    # ---- ranking ------------------------------------------------------------------------
    def _gap(self, r: _Racer, ref: Optional[list]) -> Optional[float]:
        if not ref or not r.track:
            return None
        k = int(r.dist // TRACK_STEP_M)
        if k + 1 < len(ref):
            a, b = ref[k], ref[k + 1]
            at = a + (b - a) * (r.dist - k * TRACK_STEP_M) / TRACK_STEP_M
            return round(max(0.0, (self.t - r.start) - at), 1)
        j = min(len(r.track), len(ref)) - 1
        return round(max(0.0, r.track[j] - ref[j]), 1) if j >= 0 else None

    def _key(self, r: _Racer, gap: Optional[float]) -> tuple:
        c = _CLASS[r.state]
        if r.state == "finished":
            return (c, round(r.time_s, 2), r.seq, 0.0, r.idx)
        if r.state == "racing":
            if self.tt:
                return (c, gap is None, gap if gap is not None else 0.0, -r.dist, r.idx)
            return (c, 0, -r.dist, 0.0, r.idx)
        if r.state == "waiting":
            return (c, r.start, 0, 0.0, r.idx)
        if r.state == "dnf":
            return (c, 0, -r.dist, 0.0, r.idx)
        return (c, r.e.name.lower(), 0, 0.0, r.idx)

    def _ranked(self) -> tuple:
        """(racers by pos, {id: (pos, cat_pos, gap_s)}), cached until something changes."""
        if self._rows_cache is not None and self._rows_cache[0] == self._version:
            return self._rows_cache[1]
        cats: dict = {}
        for r in self.racers:
            cats.setdefault(r.e.category, []).append(r)
        gaps: dict = {}
        cat_pos: dict = {}
        for cid, rs in cats.items():
            fin = [r.time_s for r in rs if r.state == "finished"]
            win = min(fin) if fin else None
            if self.tt:
                ref = self._best.get(cid)
                for r in rs:
                    if r.state == "racing":
                        gaps[r.idx] = self._gap(r, ref)
            for r in rs:
                if r.state == "finished":
                    gaps[r.idx] = round(r.time_s - win, 1)
            rs.sort(key=lambda r: self._key(r, gaps.get(r.idx)))
            if not self.tt:
                lead = rs[0] if rs and rs[0].state in ("finished", "racing") else None
                for r in rs:
                    if r.state == "racing":
                        gaps[r.idx] = 0.0 if r is lead else self._gap(r, lead.track if lead else None)
            for n, r in enumerate(rs, 1):
                cat_pos[r.idx] = n
        order = sorted(self.racers, key=lambda r: self._key(r, gaps.get(r.idx)))
        out = (order, {r.e.id: (n, cat_pos[r.idx], gaps.get(r.idx)) for n, r in enumerate(order, 1)})
        self._rows_cache = (self._version, out)
        return out

    def field(self) -> list[dict]:
        """FieldEntry for every competitor (docs/racing.md): id, name, category, is_bot,
        country, kit, wkg (FTP/weight, 1 dp), start_offset_s."""
        return [{"id": r.e.id, "name": r.e.name, "category": r.e.category, "is_bot": r.bot,
                 "country": r.e.country, "kit": r.e.kit, "wkg": round(r.e.wkg, 1),
                 "start_offset_s": round(r.start, 1)} for r in self.racers]

    def _row(self, r: _Racer, pos: int, cpos: int, gap: Optional[float]) -> dict:
        if r.state == "racing":
            time_s = round(self.t - r.start, 2)
        elif r.state in ("finished", "dnf"):
            time_s = r.time_s
        else:
            time_s = None
        w = r.e.weight_kg or 75.0
        return {"id": r.e.id, "state": r.state, "distance": round(r.dist, 1), "speed_kmh": round(r.v * 3.6, 1),
                "power": int(round(r.power)), "wkg": round(r.power / w, 2),
                "lap": min(self.laps, int(r.dist // self.lap) + 1), "pos": pos, "cat_pos": cpos,
                "time_s": time_s, "gap_s": gap, "points": r.points, "kom": r.kom,
                "draft": int(round(r.draft * 100))}

    def rows(self) -> list[dict]:
        """TickRow for every competitor, sorted by overall ``pos`` (docs/racing.md, "Live
        ranking"): id, state, distance, speed_kmh, power, wkg, lap, pos, cat_pos, time_s,
        gap_s, points, kom, draft."""
        order, ranks = self._ranked()
        return [self._row(r, *ranks[r.e.id]) for r in order]

    def leaderboard(self, category: Optional[str] = None) -> list[dict]:
        """rows() of one category (sorted by cat_pos), or all (by pos)."""
        rows = self.rows()
        if category is None:
            return rows
        cats = {r.e.id: r.e.category for r in self.racers}
        return sorted((x for x in rows if cats[x["id"]] == category), key=lambda x: x["cat_pos"])

    def draft_for(self, rider_id: str) -> float:
        """The draft (0..0.45) a rider gets from the riders ahead right now (0 when the event
        has no drafting)."""
        r = self._by_id.get(rider_id)
        if r is None or not self.drafting or r.state != "racing":
            return 0.0
        gaps = [o.dist - r.dist for o in self.racers
                if o is not r and o.state == "racing" and 0 < o.dist - r.dist < DRAFT_RANGE_M]
        return draft_saving(gaps)

    def results(self) -> dict:
        """Results JSON (docs/racing.md, "Results"). Valid while racing too (provisional)."""
        ev = self.event
        order, ranks = self._ranked()
        rows = []
        for r in order:
            pos, cpos, gap = ranks[r.e.id]
            row = self._row(r, pos, cpos, gap)
            avg = r.energy / r.ride_s if r.ride_s > 0 else 0.0
            rows.append({"pos": pos, "cat_pos": cpos, "id": r.e.id, "name": r.e.name, "category": r.e.category,
                         "is_bot": r.bot, "country": r.e.country, "state": r.state, "time_s": row["time_s"],
                         "gap_s": gap, "distance_m": round(r.dist, 1), "avg_power": int(round(avg)),
                         "avg_wkg": round(avg / (r.e.weight_kg or 75.0), 2), "points": r.points, "kom": r.kom})
        cat_ids = [c.id for c in ev.categories] + sorted({r.e.category for r in self.racers}
                                                         - {c.id for c in ev.categories})
        by_cat = {cid: sorted((x for x in rows if x["category"] == cid), key=lambda x: x["cat_pos"])
                  for cid in cat_ids}
        points: dict = {}
        kom: dict = {}
        if not self.tt:
            for cid, rs in by_cat.items():
                for key, out in (("points", points), ("kom", kom)):
                    scored = sorted((x for x in rs if x[key] > 0), key=lambda x: (-x[key], x["cat_pos"]))
                    out[cid] = [{"pos": n, "id": x["id"], "name": x["name"], key: x[key]}
                                for n, x in enumerate(scored, 1)]
        tps = []
        for x, (d, tp, lap) in enumerate(self._lines):
            tps.append({"id": tp.id, "name": tp.name, "kind": "split" if self.tt else tp.kind, "lap": lap,
                        "distance_m": round(d, 1),
                        "crossings": sorted(self._crossings[x], key=lambda c: c["time_s"])})
        return {"event_id": ev.id, "name": ev.name, "format": ev.format, "route_id": ev.route_id,
                "route_name": ev.route_name, "distance_m": self.distance, "laps": self.laps,
                "start_at": ev.start_at, "finished_at": None, "provisional": True,
                "categories": [{"id": c.id, "name": c.name, "color": c.color} for c in ev.categories],
                "overall": rows, "by_category": by_cat, "points": points, "kom": kom, "timing_points": tps}
