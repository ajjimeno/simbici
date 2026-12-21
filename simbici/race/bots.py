"""Computer-controlled riders: who they are and how hard they pedal.

Owned by the ENGINE builder (docs/racing.md, "Bots"). Pure: no I/O, no clock, no global
random state; every random choice comes from the ``random.Random`` passed in, so a race
with the same seed replays exactly.

Reading of the contract where it left room:
- ``BotContext`` has three extra fields with defaults (``altitude``, ``course``,
  ``lap_m``): the air density at the bot's height, the race's grade histogram (time trial
  pacing) and the lap length. Code building a BotContext without them still works.
- ``BotBrain.aggression`` (0.5-2, from the bot's W/kg rank in its category and the
  difficulty), ``sprinter`` and ``climber`` are set by the engine once it knows the whole
  field; a lone brain defaults to an average bot that sprints for nothing but the finish.
- Road race, besides the contract's rules: a bot at the front of a group pulls for 15-40 s
  then eases off so the others come through (a rotating pack), and a bot sitting on a wheel
  much slower than its own tempo comes through and pulls.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Optional, Sequence

from ..physics import G, BikeModel, horizontal_speed
from .events import Category, Entrant, Event
from .profiles import RiderProfile, category_for

BOT_PREFIX = "bot-"          # generated bots' ids start with this
DEFAULT_WEIGHTS = (55.0, 90.0)
CDA = 0.32                   # the same as a rider's default (config.cda_m2)
CRR = 0.004
BRIDGE = 1.15                # x ftp, closing a gap to a group up to 60 m ahead (for 30 s)
ROLLOUT_S = 60.0             # road race: the first minute is ridden steadily, together

# Made-up riders: common first names and surnames, mixed at random.
_FIRST = ("Ana", "Ben", "Carla", "Dario", "Elena", "Femi", "Greta", "Hugo", "Ines", "Jonas", "Kaia",
          "Liam", "Marta", "Nico", "Olga", "Pablo", "Quinn", "Rosa", "Sami", "Tess", "Umar", "Vera",
          "Wen", "Ximena", "Yusuf", "Zoe", "Aiko", "Bruno", "Chloe", "Dmitri", "Eva", "Felix", "Hana",
          "Ivan", "Jade", "Kofi", "Lena", "Mateo", "Nora", "Omar", "Pia", "Rafa", "Sofia", "Theo")
_LAST = ("Alvarez", "Brandt", "Costa", "Dubois", "Eriksen", "Fischer", "Garcia", "Hayes", "Ito",
         "Jansen", "Kowalski", "Lindqvist", "Moreau", "Novak", "Okafor", "Petrov", "Quiroga", "Rossi",
         "Silva", "Tanaka", "Ueda", "Varga", "Walsh", "Xu", "Yilmaz", "Zimmer", "Bauer", "Carvalho",
         "Dunne", "Engel", "Ferreira", "Gallo", "Horvat", "Iglesias", "Keller", "Lopez", "Meyer",
         "Nilsen", "Ortega", "Pereira", "Romero", "Sato", "Torres", "Vidal", "Weber")
_COUNTRIES = ("AU", "NZ", "ES", "FR", "IT", "BE", "NL", "DE", "GB", "IE", "US", "CA", "CO", "DK",
              "NO", "SE", "PL", "SI", "PT", "JP", "ZA", "AR", "CH", "AT")
_KITS = (("#e63946", "#ffffff"), ("#1d3557", "#f1faee"), ("#2a9d8f", "#264653"), ("#f4a261", "#222222"),
         ("#ffb703", "#023047"), ("#8338ec", "#ffffff"), ("#3a86ff", "#ffbe0b"), ("#06d6a0", "#073b4c"),
         ("#ef476f", "#222222"), ("#118ab2", "#ffffff"), ("#ff006e", "#fb5607"), ("#222222", "#ff6a13"),
         ("#6a994e", "#f2e8cf"), ("#bc4749", "#f2e8cf"), ("#ffffff", "#e63946"), ("#577590", "#f9c74f"))


def _wkg_range(category: Category) -> tuple[float, float]:
    hi = category.max_wkg if category.max_wkg is not None else category.min_wkg + 1.0
    lo = category.min_wkg if category.min_wkg > 0 else max(1.5, hi - 1.0)
    if hi <= lo:                       # min 0 and no max, or a very narrow range
        lo, hi = (2.0, 4.0) if category.max_wkg is None and category.min_wkg <= 0 else (lo, lo + 0.1)
    return lo, hi


def generate_bots(category: Category, n: int, seed: int, *, taken: Sequence[str] = ()) -> list[RiderProfile]:
    """``n`` bot profiles that belong in ``category``.

    - W/kg spread evenly over the category's range (max_wkg None: up to min_wkg + 1.0;
      min_wkg 0: from max(1.5, max_wkg - 1.0)), shuffled; weight uniform in DEFAULT_WEIGHTS;
      ftp_w = round(wkg x weight); bike_weight_kg 8.
    - id ``f"bot-{cid}-{i}-{seed % 65536:04x}"`` (cid: category.id lower case, "+" -> "p", so
      the id is a valid PROFILE_ID), unique against ``taken``.
    - a name (first name + surname from built-in lists, never a real pro's), a country,
      kit colours; is_bot True; category = category.id.
    Deterministic for a given (category, n, seed)."""
    rng = random.Random(f"bots:{category.id}:{n}:{seed}")
    lo, hi = _wkg_range(category)
    wkgs = [lo + (hi - lo) * (i + 0.5) / max(1, n) for i in range(n)]   # strictly inside [lo, hi)
    rng.shuffle(wkgs)
    used = set(taken)
    names = set()
    cid = category.id.lower().replace("+", "p")      # PROFILE_ID has no "+"
    out = []
    for i, wkg in enumerate(wkgs):
        pid = f"{BOT_PREFIX}{cid}-{i}-{seed % 65536:04x}"
        k = 2
        while pid in used:
            pid = f"{BOT_PREFIX}{cid}-{i}-{seed % 65536:04x}-{k}"
            k += 1
        used.add(pid)
        weight = round(rng.uniform(*DEFAULT_WEIGHTS), 1)
        ftp = min(600, max(50, round(wkg * weight)))
        for _ in range(20):            # avoid two bots with the same name in one category
            name = f"{rng.choice(_FIRST)} {rng.choice(_LAST)}"
            if name not in names:
                break
        names.add(name)
        kit = rng.choice(_KITS)
        out.append(RiderProfile(id=pid, name=name[:24], weight_kg=weight, ftp_w=int(ftp), bike_weight_kg=8.0,
                                category=category.id, country=rng.choice(_COUNTRIES),
                                kit_primary=kit[0], kit_secondary=kit[1], is_bot=True))
    return out


def make_field(event: Event, roster: Sequence[RiderProfile], seed: int) -> list[Entrant]:
    """The bots for an event: for each category, ``category.bots`` Entrants (is_bot True).

    Bots come first from ``roster`` (profiles with is_bot from the ProfileStore whose
    category_for(...) is that category, in roster order, each used once), then are
    generated (generate_bots) for the rest. Real entrants are not included. joined_at 0,
    token_hash "". Deterministic for a given (event, roster, seed)."""
    taken = {e.id for e in event.entrants}
    pool = [p for p in roster if p.is_bot and p.id not in taken]
    used: set = set()
    out: list[Entrant] = []
    for cat in event.categories:
        mine = []
        for p in pool:
            if len(mine) >= cat.bots:
                break
            if p.id not in used and category_for(p, event.categories) == cat.id:
                mine.append(p)
                used.add(p.id)
        taken |= {p.id for p in mine}
        extra = generate_bots(cat, cat.bots - len(mine), seed, taken=sorted(taken)) if cat.bots > len(mine) else []
        taken |= {p.id for p in extra}
        out += [Entrant.from_profile(p, cat.id, 0.0, "") for p in mine + extra]
    return out


@dataclass
class BotContext:
    """What a bot sees when it picks its power for the next tick (the engine fills it)."""
    t: float                    # race clock (s since the gun)
    elapsed: float              # s since this bot's own start
    distance: float             # race distance (m)
    to_finish_m: float          # race distance left
    speed: float                # m/s
    grade: float                # % at the bot's position
    draft: float                # 0..0.45, fraction of air drag saved now
    gap_ahead_m: Optional[float]     # to the nearest rider ahead (None: nobody within 200 m)
    gap_behind_m: Optional[float]    # to the nearest rider behind (None: nobody within 200 m)
    speed_ahead: Optional[float]     # that rider's speed (m/s)
    group_size: int             # riders within 10 m gaps of each other, this bot included
    climb_left_m: Optional[float]    # metres to the top of the climb it is on (None: not climbing)
    to_sprint_m: Optional[float]     # metres to the next sprint/kom line, if within 1 km
    sprint_kind: Optional[str]       # "sprint" | "kom" for that line
    fmt: str                    # "tt" | "road"
    altitude: float = 0.0       # m (air density)
    course: Optional[Sequence] = None   # [(grade %, metres)] of the whole race (TT pacing)
    lap_m: float = 0.0


class BotBrain:
    """Picks a bot's power every tick. One per bot; holds its pacing state.

    ``difficulty`` multiplies the profile's FTP (Event.bot_difficulty). ``rng`` is the
    bot's own Random (the engine seeds it from the race seed and the bot's index).
    Behaviour (docs/racing.md, "Bot behaviour"): time trial: even pacing at the power it
    can hold for the expected duration, a little harder uphill, easing on descents; road
    race: ride in the pack at the speed of the wheel ahead, follow moves, attack on climbs
    with a probability from its strength, sprint for points lines and the finish, limited
    by an anaerobic reserve (W') that drains above FTP and refills below it."""

    MAX_RAMP_W_S = 150.0     # power changes at most this fast, except attacks and sprints

    def __init__(self, profile: RiderProfile, difficulty: float, rng: random.Random):
        self.profile = profile
        self.difficulty = difficulty
        self.rng = rng
        self._ftp = profile.ftp_w * difficulty
        self.mass = profile.weight_kg + profile.bike_weight_kg
        self.model = BikeModel(mass_kg=self.mass, cda=CDA, crr=CRR)
        self.w_max = rng.uniform(15000.0, 25000.0)     # W' (J)
        self.w = self.w_max
        self.engine = rng.uniform(0.75, 0.85)          # solo tempo, x ftp
        self.sprint_x = rng.uniform(1.6, 2.2)          # sprint power, x ftp
        self.pull_s = rng.uniform(15.0, 40.0)          # a turn at the front
        self.aggression = 1.0                          # the engine sets these from the field
        self.sprinter = False
        self.climber = False
        self.mode = "ride"       # ride | pull | swing | bridge | chase | attack | sprint
        self.mode_end = 0.0
        self._burst = 0.0        # attack / sprint power
        self._cool = {"bridge": 0.0, "chase": 0.0, "pull": 0.0}
        self._p = 0.0
        self._noise, self._noise_next = 0.0, 0.0
        self._last_gap: Optional[float] = None
        self._line_left: Optional[float] = None   # to_sprint_m last tick (a line passed when it grows)
        self._line_done = False
        self._tt_target: Optional[float] = None

    @property
    def ftp(self) -> float:
        """Effective FTP: profile.ftp_w x difficulty."""
        return self._ftp

    # ---- physics helpers -------------------------------------------------------
    def power_for(self, v: float, ctx: BotContext, accel_to: Optional[float] = None) -> float:
        """Watts to ride at ``v`` m/s here (and to get there from ctx.speed in ~4 s)."""
        m = self.model          # CDA / CRR on the road; a track bot's brain has a track bike's
        th = math.atan(ctx.grade / 100.0)
        f = (self.mass * G * (math.sin(th) + math.cos(th) * m.crr)
             + 0.5 * m.air_density(ctx.altitude) * m.cda * (1.0 - ctx.draft) * v * abs(v))
        if accel_to is not None:
            f += (self.mass + m.wheel_inertia_kg) * (accel_to - ctx.speed) / 4.0
        return max(0.0, f * max(v, 0.3) / m.efficiency)

    def _expected_s(self, ctx: BotContext) -> float:
        """How long the race takes at FTP (s), from the course's grade histogram."""
        course = ctx.course or [(0.0, ctx.distance + ctx.to_finish_m)]
        m = self.model
        return sum(metres / max(0.3, horizontal_speed(m.steady_speed(self._ftp, g, ctx.altitude), g))
                   for g, metres in course)

    # ---- moves decided outside (track races, simbici/track/bunch.py) -------------
    def attack_now(self, elapsed: float, seconds: float, x_ftp: float) -> None:
        """Go hard now: ``x_ftp`` x ftp for ``seconds`` (or until W' runs low), as an attack."""
        self.mode, self.mode_end = "attack", elapsed + seconds
        self._burst = self._ftp * x_ftp

    def ease_off(self) -> None:
        """End an attack or a chase: back to riding in the group."""
        if self.mode in ("attack", "chase", "bridge"):
            self.mode = "ride"

    def suppress(self, until: float) -> None:
        """Don't chase or bridge to a gap until ``until`` (the group lets a move go)."""
        self._cool["chase"] = max(self._cool["chase"], until)
        self._cool["bridge"] = max(self._cool["bridge"], until)
        if self.mode in ("chase", "bridge"):
            self.mode = "ride"

    # ---- the decision ----------------------------------------------------------
    def power(self, ctx: BotContext, dt: float) -> float:
        """Watts for the next ``dt`` seconds (>= 0, <= 2.5 x ftp). Updates W' and pacing."""
        ftp, rng = self._ftp, self.rng
        target = self._tt(ctx) if ctx.fmt == "tt" else self._road(ctx, dt)
        burst = self.mode in ("attack", "sprint")
        if ctx.elapsed >= self._noise_next:            # a slowly changing ±3%
            self._noise = rng.uniform(-0.03, 0.03)
            self._noise_next = ctx.elapsed + rng.uniform(2.0, 5.0)
        target *= 1.0 + self._noise
        if self.w < 0.1 * self.w_max:                  # nearly empty: can't go over threshold
            target = min(target, 0.95 * ftp)
        if not burst:
            step = self.MAX_RAMP_W_S * dt
            target = min(self._p + step, max(self._p - step, target))
        p = min(2.5 * ftp, max(0.0, target))
        if p > ftp:
            self.w = max(0.0, self.w - (p - ftp) * dt)
        else:
            self.w = min(self.w_max, self.w + (ftp - p) * 0.5 * dt)
        self._p = p
        return p

    def _tt(self, ctx: BotContext) -> float:
        ftp = self._ftp
        if self._tt_target is None:
            hours = max(0.05, self._expected_s(ctx) / 3600.0)
            self._tt_target = ftp * min(1.15, hours ** -0.07)
        p = self._tt_target
        if ctx.grade < -6:
            return 0.0
        if ctx.grade > 3:
            p *= 1.06
        elif ctx.grade < -2:
            p *= 0.9
        if ctx.to_finish_m < 1000:                     # empty the tank before the line
            left_s = ctx.to_finish_m / max(horizontal_speed(ctx.speed, ctx.grade), 3.0)
            p = min(1.5 * ftp, p + self.w / max(left_s, 5.0))
        return p

    def _road(self, ctx: BotContext, dt: float) -> float:
        ftp, rng, el = self._ftp, self.rng, ctx.elapsed
        gap, w_frac = ctx.gap_ahead_m, self.w / self.w_max
        opening = None if gap is None or self._last_gap is None else (gap - self._last_gap) / dt
        self._last_gap = gap
        # a line passed (or none within 1 km): ready for the next one
        line = ctx.to_sprint_m
        if line is None or (self._line_left is not None and line > self._line_left + 1.0):
            self._line_done = False
            if self.mode == "sprint" and ctx.to_finish_m >= 300:
                self.mode = "ride"
        self._line_left = line

        # sprints: the finish (everyone with W' left), lines (the bots that go for them)
        if self.mode != "sprint" and w_frac > 0.05:
            go = ctx.to_finish_m < 300
            if not go and line is not None and line < 250 and not self._line_done:
                go = self.sprinter if ctx.sprint_kind == "sprint" else self.climber
            if go:
                self.mode, self._line_done = "sprint", True
                self._burst = self.sprint_x * ftp
        if self.mode == "sprint":
            if w_frac > 0.01:
                return self._burst
            self.mode = "ride"

        if self.mode == "attack":
            if el < self.mode_end and w_frac > 0.15:
                return self._burst
            self.mode, self._cool["chase"] = "ride", el + 20.0

        climbing = ctx.climb_left_m is not None and ctx.climb_left_m > 500
        if (climbing and ctx.distance > 2000 and w_frac > 0.5
                and rng.random() < 0.002 * self.aggression * dt):
            self.mode, self.mode_end = "attack", el + rng.uniform(20.0, 60.0)
            self._burst = ftp * rng.uniform(1.25, 1.5)
            return self._burst

        if self.mode == "chase":
            if el < self.mode_end and w_frac > 0.1 and gap is not None and gap > 2.0 and ctx.speed_ahead is not None:
                return min(1.2 * ftp, self.power_for(ctx.speed_ahead + 1.0, ctx, ctx.speed_ahead + 1.5))
            self.mode, self._cool["chase"] = "ride", el + 30.0
        if (gap is not None and gap < 30 and opening is not None and opening > 1.0 and w_frac > 0.3
                and el >= self._cool["chase"]):
            self.mode, self.mode_end = "chase", el + 30.0
            return 1.2 * ftp

        if self.mode == "bridge":
            if el < self.mode_end and gap is not None and gap >= 8.0:
                return BRIDGE * ftp
            self.mode, self._cool["bridge"] = "ride", el + 30.0

        tempo = (self.engine + (0.1 if ctx.grade > 3 else 0.0)) * ftp
        if el < 2 * ROLLOUT_S:                 # a neutral start, then build up: the bunch forms first
            tempo = min(tempo, (0.6 + 0.3 * max(0.0, el / ROLLOUT_S - 1.0)) * ftp)
        elif ctx.group_size >= 4:              # a bunch rides a little below solo tempo
            tempo -= 0.05 * ftp
        if ctx.grade < -5:
            tempo = 0.0
        elif ctx.grade < -2:
            tempo = min(tempo, 0.5 * ftp)

        if gap is not None and gap < 10 and ctx.speed_ahead is not None:     # on a wheel
            self.mode = "ride"
            want = ctx.speed_ahead + max(-1.0, min(1.0, 0.25 * (gap - 1.0)))
            p = self.power_for(want, ctx, want)
            if ctx.grade < -2:
                return min(p, 0.5 * ftp) if ctx.grade >= -5 else 0.0
            if p < 0.65 * tempo and el >= self._cool["pull"]:              # the wheel is dawdling
                self.mode, self.mode_end = "pull", el + self.pull_s
                return tempo
            # hang on: dig into W' rather than lose the wheel
            cap = 1.2 * ftp if gap > 2.5 and w_frac > 0.3 else 1.05 * ftp
            return min(cap, max(0.5 * ftp, p))

        if gap is not None and gap < 60 and el >= self._cool["bridge"] and w_frac > 0.3 and ctx.grade >= -2:
            self.mode, self.mode_end = "bridge", el + 30.0
            return BRIDGE * ftp

        # alone, or at the front of a group: take a turn, then swing off
        if ctx.gap_behind_m is not None and ctx.gap_behind_m < 10:
            if self.mode != "pull" and self.mode != "swing":
                self.mode, self.mode_end = "pull", el + self.pull_s
            if self.mode == "pull" and el >= self.mode_end:
                self.mode, self.mode_end = "swing", el + 10.0
                self._cool["pull"] = el + 20.0
            if self.mode == "swing":
                if el < self.mode_end:
                    return min(tempo, 0.4 * ftp)
                self.mode, self.mode_end = "pull", el + self.pull_s
            return tempo
        self.mode = "ride"
        return tempo
