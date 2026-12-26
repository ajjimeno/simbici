"""Goals, achievements and unlockable looks (the ``motivation_enabled`` setting, on by default).

* goals: weekly and monthly targets the rider sets (distance, time, climbing, rides, TSS), with
  their progress (Monday-based weeks, calendar months) and a streak of weeks in a row meeting the
  weekly goal. The streak forgives: one missed week per calendar month is covered by a rest-week
  token (used automatically, never more than one per month).
* achievements: a fixed, curated list (ACHIEVEMENTS) with clear rules and bronze / silver / gold
  tiers, worked out from the training ride index (training.TrainingIndex: each ride is read once
  and cached, so this is a pass over small records, not over the activity files). The first time
  it runs it is retroactive: what past rides earned is recorded with the date and ride that
  earned it, and reported once as a count, not one by one.
* unlockables (UNLOCKABLES): new jersey patterns, helmet designs, frame finishes, wheels and
  name badges for the look (look.py), each unlocked by one achievement. Everything that existed
  before stays free; enforce_look() only refuses newly choosing an item that is still locked.

State lives in ``~/.simbici/motivation.json`` (goals, earned achievements, the streak). Only the
goals can't be rebuilt from the rides: without the file everything else is recomputed. Nothing
here runs unless the feature is on (motivation_api answers 404 when it's off) and nothing runs
at the end of a ride: the summary asks for the ride's achievements when it opens.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Optional

from . import config, sample_routes
from .training import CURVE_DURATIONS, TrainingIndex, ftp_test_id

VERSION = 1
GOAL_METRICS = {   # metric: (label, unit, max)
    "distance_km": ("Distance", "km", 5000), "hours": ("Time", "h", 200), "climb_m": ("Climbing", "m", 100000),
    "rides": ("Rides", "", 100), "tss": ("TSS", "", 5000),
}
CLIMB_DONE = 0.95      # a famous climb counts when at least 95 % of its route was ridden


def reach_m(r: dict) -> float:
    """How far up the route a ride got: its distance, or where it turned around (the way back
    down is the same road again)."""
    d = float(r.get("distance_m") or 0)
    t = r.get("turned_at_m")
    return min(d, float(t)) if t else d


IX = {d: i for i, d in enumerate(CURVE_DURATIONS)}
VENTOUX = ("ventoux-bedoin", "ventoux-malaucene", "ventoux-sault")


# ------------------------------------------------------------ achievements --
# kind: total (summed over all rides) | single (one ride) | count (rides matching a test) |
#       climbs (distinct famous climbs, optionally from a set) | power (a power-curve best, W or
#       W/kg) | weeks (riding-week streak) | goal_week (weekly-goal streak) | goal_month |
#       routes (a collection of sample routes, each ridden to the end: ``among`` lists them,
#       a tuple in it being one place's alternatives, like either side of a pass)
@dataclass(frozen=True)
class Achievement:
    id: str
    name: str
    desc: str
    tier: str                  # bronze | silver | gold
    group: str
    kind: str
    target: float = 1
    metric: str = ""
    test: Optional[Callable[[dict], bool]] = field(default=None, compare=False)
    among: tuple = ()          # climbs: only these climb ids count
    unit: str = ""
    live: str = ""             # the ride-state field a mid-ride toast watches (distance, climbed, moving)


def _hour(r: dict) -> Optional[float]:
    st = r.get("start")
    if not st:
        return None
    t = datetime.fromtimestamp(float(st))
    return t.hour + t.minute / 60


def _race(r: dict) -> dict:
    return r.get("race") or {}


A = Achievement
ACHIEVEMENTS: list[Achievement] = [
    # firsts and volume
    A("first-ride", "First pedal strokes", "Finish your first ride", "bronze", "Rides", "total", 1, "rides"),
    A("rides-10", "Regular", "10 rides", "bronze", "Rides", "total", 10, "rides"),
    A("rides-50", "Committed", "50 rides", "silver", "Rides", "total", 50, "rides"),
    A("rides-250", "Lifer", "250 rides", "gold", "Rides", "total", 250, "rides"),
    # distance
    A("dist-100", "First 100 km", "Ride 100 km in total", "bronze", "Distance", "total", 100_000, "distance_m", unit="km", live="distance"),
    A("dist-1000", "1,000 km", "Ride 1,000 km in total", "silver", "Distance", "total", 1_000_000, "distance_m", unit="km", live="distance"),
    A("dist-5000", "5,000 km", "Ride 5,000 km in total", "silver", "Distance", "total", 5_000_000, "distance_m", unit="km", live="distance"),
    A("dist-10000", "10,000 km", "Ride 10,000 km in total", "gold", "Distance", "total", 10_000_000, "distance_m", unit="km", live="distance"),
    A("dist-40075", "Around the world", "Ride the length of the equator, 40,075 km, in total", "gold", "Distance", "total", 40_075_000, "distance_m", unit="km", live="distance"),
    A("ride-50k", "Half century", "50 km in one ride", "bronze", "Distance", "single", 50_000, "distance_m", unit="km", live="distance"),
    A("century", "Century", "100 km in one ride", "silver", "Distance", "single", 100_000, "distance_m", unit="km", live="distance"),
    A("ride-200k", "Double century", "200 km in one ride", "gold", "Distance", "single", 200_000, "distance_m", unit="km", live="distance"),
    # climbing
    A("climb-1k", "First 1,000 m", "Climb 1,000 m in total", "bronze", "Climbing", "total", 1000, "climbed_m", unit="m", live="climbed"),
    A("climb-10k", "Climber", "Climb 10,000 m in total", "silver", "Climbing", "total", 10_000, "climbed_m", unit="m", live="climbed"),
    A("climb-100k", "Mountain goat", "Climb 100,000 m in total", "gold", "Climbing", "total", 100_000, "climbed_m", unit="m", live="climbed"),
    A("ride-climb-1000", "Big climbing day", "1,000 m of climbing in one ride", "bronze", "Climbing", "single", 1000, "climbed_m", unit="m", live="climbed"),
    A("ride-climb-2500", "Alpine day", "2,500 m of climbing in one ride", "silver", "Climbing", "single", 2500, "climbed_m", unit="m", live="climbed"),
    A("everesting", "Everesting", "Climb 8,848 m, the height of Everest, in one ride", "gold", "Climbing", "single", 8848, "climbed_m", unit="m", live="climbed"),
    # time
    A("hours-10", "10 hours", "10 hours of riding", "bronze", "Time", "total", 10 * 3600, "seconds", unit="h", live="moving"),
    A("hours-100", "100 hours", "100 hours of riding", "silver", "Time", "total", 100 * 3600, "seconds", unit="h", live="moving"),
    A("ride-3h", "Long ride", "3 hours in one ride", "bronze", "Time", "single", 3 * 3600, "seconds", unit="h", live="moving"),
    A("epic-tss", "Epic day", "A ride of 250 TSS or more", "silver", "Time", "single", 250, "tss"),
    # famous climbs (the climb library, climbs.py)
    A("famous-climb", "Famous climb", "Ride a climb from the famous-climb library to the top", "bronze", "Famous climbs", "climbs", 1),
    A("famous-climbs-5", "Climb collector", "5 different famous climbs", "silver", "Famous climbs", "climbs", 5),
    A("famous-climbs-15", "Grand tour", "15 different famous climbs", "gold", "Famous climbs", "climbs", 15),
    A("alpe-dhuez", "21 hairpins", "Alpe d'Huez", "silver", "Famous climbs", "climbs", 1, among=("alpe-dhuez",)),
    A("ventoux", "Giant of Provence", "Mont Ventoux, any side", "silver", "Famous climbs", "climbs", 1, among=VENTOUX),
    A("ventoux-3", "Cinglé", "All three sides of Mont Ventoux", "gold", "Famous climbs", "climbs", 3, among=VENTOUX),
    A("stelvio", "Stelvio", "Passo dello Stelvio, either side", "silver", "Famous climbs", "climbs", 1, among=("stelvio-prato", "stelvio-bormio")),
    # collections of the sample routes (simbici/samples), each ridden to its end
    A("col-death-ride-passes", "California Alps", "The Death Ride's five climbs: Monitor Pass and Ebbetts Pass from both sides, and Carson Pass",
      "silver", "Collections", "routes", 5,
      among=("monitor-pass-east", "monitor-pass-west", "ebbetts-pass-east", "ebbetts-pass-west", "carson-pass")),
    A("col-death-ride", "Death Ride", "The whole Death Ride course in one ride", "gold", "Collections", "routes", 1, among=("death-ride",)),
    A("col-bay-area", "Bay Area classics", "Old La Honda, Kings Mountain, Tunitas Creek, Mt Hamilton, Mt Diablo (either gate) and Mt Tamalpais",
      "silver", "Collections", "routes", 6,
      among=("old-la-honda", "kings-mountain", "tunitas-creek", "mt-hamilton", ("mt-diablo-north", "mt-diablo-south"), "mt-tamalpais")),
    A("col-victorian-alps", "Victorian Alps", "Mt Hotham, Falls Creek (either side), Mt Buffalo, Mt Buller, Mt Baw Baw, Lake Mountain and Mt Donna Buang",
      "gold", "Collections", "routes", 7,
      among=(("mt-hotham", "mt-hotham-omeo"), ("falls-creek", "falls-creek-back-of-falls"), "mt-buffalo", "mt-buller",
             "mt-baw-baw", "lake-mountain", "mt-donna-buang")),
    A("col-mallorca", "Mallorca", "Sa Calobra and Cap de Formentor", "bronze", "Collections", "routes", 2,
      among=("sa-calobra", "cap-de-formentor")),
    A("col-castellon", "Castellón", "The Desierto de las Palmas (any way up), the Vilafamés loop and the Onda loop", "bronze",
      "Collections", "routes", 3,
      among=(("desierto-de-las-palmas-benicassim", "desierto-de-las-palmas-castellon", "desierto-de-las-palmas-loop"),
             "castellon-vilafames-loop", "castellon-onda-loop")),
    # power
    A("sprint-1000", "1,000 W sprint", "1,000 W for 5 seconds", "silver", "Power", "power", 1000, "w:5", unit="W"),
    A("wkg20-3", "3 W/kg for 20 min", "Hold 3 W/kg for 20 minutes", "bronze", "Power", "power", 3, "wkg:1200", unit="W/kg"),
    A("wkg20-4", "4 W/kg for 20 min", "Hold 4 W/kg for 20 minutes", "silver", "Power", "power", 4, "wkg:1200", unit="W/kg"),
    A("wkg20-5", "5 W/kg for 20 min", "Hold 5 W/kg for 20 minutes", "gold", "Power", "power", 5, "wkg:1200", unit="W/kg"),
    A("ftp-test", "Know your numbers", "Complete an FTP test workout", "bronze", "Power", "count", 1,
      test=lambda r: ftp_test_id(r) is not None and bool(r.get("workout_done"))),
    # consistency
    A("weeks-4", "Four weeks running", "Ride in 4 weeks in a row (one rest week a month allowed)", "bronze", "Consistency", "weeks", 4),
    A("weeks-12", "Season", "Ride in 12 weeks in a row (one rest week a month allowed)", "silver", "Consistency", "weeks", 12),
    A("weeks-52", "Year-round", "Ride in 52 weeks in a row (one rest week a month allowed)", "gold", "Consistency", "weeks", 52),
    A("goal-week", "Goal met", "Meet your weekly goal", "bronze", "Consistency", "goal_week", 1),
    A("goal-streak-4", "On a roll", "Meet your weekly goal 4 weeks in a row", "silver", "Consistency", "goal_week", 4),
    A("goal-streak-12", "Unstoppable", "Meet your weekly goal 12 weeks in a row", "gold", "Consistency", "goal_week", 12),
    A("goal-month", "Month done", "Meet your monthly goal", "bronze", "Consistency", "goal_month", 1),
    # workouts
    A("workout-1", "First workout", "Complete a workout", "bronze", "Workouts", "count", 1, test=lambda r: bool(r.get("workout_done"))),
    A("workouts-10", "Structured", "Complete 10 workouts", "silver", "Workouts", "count", 10, test=lambda r: bool(r.get("workout_done"))),
    A("workouts-50", "Disciplined", "Complete 50 workouts", "gold", "Workouts", "count", 50, test=lambda r: bool(r.get("workout_done"))),
    # races and pacers
    A("race-1", "Race finisher", "Finish a race", "bronze", "Racing", "count", 1, test=lambda r: bool(_race(r).get("finished"))),
    A("races-10", "Racer", "Finish 10 races", "silver", "Racing", "count", 10, test=lambda r: bool(_race(r).get("finished"))),
    A("race-podium", "Podium", "Finish in the top 3 of a race of 3 or more", "silver", "Racing", "count", 1,
      test=lambda r: bool(_race(r).get("finished")) and (_race(r).get("pos") or 99) <= 3 and _race(r).get("of", 0) >= 3),
    A("race-win", "Winner", "Win a race against at least one other rider", "gold", "Racing", "count", 1,
      test=lambda r: bool(_race(r).get("finished")) and _race(r).get("pos") == 1 and _race(r).get("of", 0) >= 2),
    A("pacer", "Group work", "Ride with a pacer", "bronze", "Racing", "count", 1, test=lambda r: bool(r.get("pacers"))),
    A("pacer-beat", "Dropped the pacer", "End a ride ahead of a pacer", "silver", "Racing", "count", 1,
      test=lambda r: bool((r.get("pacers") or {}).get("beat"))),
    # when you ride
    A("early-bird", "Early bird", "Start a ride before 7:00", "bronze", "Habits", "count", 1,
      test=lambda r: (h := _hour(r)) is not None and h < 7),
    A("night-owl", "Night owl", "Start a ride at 21:00 or later", "bronze", "Habits", "count", 1,
      test=lambda r: (h := _hour(r)) is not None and h >= 21),
]
BY_ID = {a.id: a for a in ACHIEVEMENTS}

# key in the look (look.py) -> value -> the achievement that unlocks it
UNLOCKABLES: dict[str, dict[str, str]] = {
    "jersey.pattern": {"polka": "climb-10k", "pinstripe": "dist-1000", "split": "workouts-10",
                       "stars": "goal-streak-4", "rainbow": "race-win"},
    "helmet.design": {"stripe": "famous-climb", "checker": "century", "dots": "rides-50", "gold": "wkg20-4"},
    "bike.finish": {"matte": "rides-10", "pearl": "hours-100", "chrome": "dist-5000", "gold": "everesting"},
    "bike.wheels": {"ultradeep": "sprint-1000"},
    "badge": {"first": "first-ride", "century": "century", "everest": "everesting", "climber": "famous-climbs-5",
              "podium": "race-podium", "winner": "race-win", "streak": "weeks-12", "power": "wkg20-4",
              "globe": "dist-40075"},
}
# the plain value of each key (what a locked choice falls back to when there was nothing else)
PLAIN = {"jersey.pattern": "panels", "helmet.design": "classic", "bike.finish": "gloss", "bike.wheels": "deep", "badge": ""}


# ------------------------------------------------------------------ dates --

def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def month_start(d: date) -> date:
    return d.replace(day=1)


def streak_walk(met: set, first: date, today: date) -> dict:
    """Weeks in a row in ``met`` (a set of Mondays), from the week of ``first`` to the week of
    ``today``. A missed week, while a streak is going, is covered by that calendar month's
    rest-week token if it is still unused (one a month); otherwise the streak ends. The
    current week only adds to the streak once met (an unfinished week doesn't break it).

    Returns {"current", "best", "tokens": [Mondays covered], "reached": {n: Monday}} where
    ``reached[n]`` is the week the streak first got to n weeks."""
    cur = best = 0
    tokens: list[str] = []
    used_months: set = set()
    reached: dict[int, str] = {}
    w, last = monday(first), monday(today)
    while w <= last:
        key = w.isoformat()
        if key in met:
            cur += 1
            best = max(best, cur)
            reached.setdefault(cur, key)
        elif w < last and cur > 0:
            m = (w.year, w.month)
            if m not in used_months:
                used_months.add(m)
                tokens.append(key)
            else:
                cur = 0
        w += timedelta(weeks=1)
    month_now = (last.year, last.month)
    return {"current": cur, "best": best, "tokens": tokens, "reached": reached,
            "token_left": month_now not in used_months}


# ------------------------------------------------------------------ goals --

def clean_goals(d) -> dict:
    """{"week": {metric: target}, "month": {...}}: known metrics, positive numbers, capped."""
    out = {"week": {}, "month": {}}
    if not isinstance(d, dict):
        return out
    for period in out:
        src = d.get(period) if isinstance(d.get(period), dict) else {}
        for k, (_, _, hi) in GOAL_METRICS.items():
            try:
                v = float(src.get(k) or 0)
            except (TypeError, ValueError):
                continue
            if v == v and v > 0:
                out[period][k] = round(min(v, hi), 1)
    return out


def _metric(r: dict, k: str) -> float:
    return {"distance_km": lambda: float(r.get("distance_m") or 0) / 1000, "hours": lambda: float(r.get("seconds") or 0) / 3600,
            "climb_m": lambda: float(r.get("climbed_m") or 0), "rides": lambda: 1.0,
            "tss": lambda: float(r.get("tss") or 0)}[k]()


def period_progress(rides: list[dict], targets: dict, start: date, end: date) -> dict:
    """Totals of the rides in [start, end) against the targets."""
    tot = {k: 0.0 for k in GOAL_METRICS}
    for r in rides:
        if start.isoformat() <= r["date"] < end.isoformat():
            for k in tot:
                tot[k] += _metric(r, k)
    items = [{"metric": k, "label": GOAL_METRICS[k][0], "unit": GOAL_METRICS[k][1], "target": t,
              "value": round(tot[k], 1), "pct": round(min(1.0, tot[k] / t) * 100)} for k, t in targets.items()]
    return {"start": start.isoformat(), "end": (end - timedelta(days=1)).isoformat(), "items": items,
            "met": bool(items) and all(i["value"] >= i["target"] for i in items)}


def _next_month(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


# --------------------------------------------------------- the evaluation --

SAMPLE = "sample:"      # climb_routes' id for a sample route (the "routes" collections)


def climb_routes(routes_dir: Optional[Path] = None) -> dict[str, tuple[str, float]]:
    """route id -> (climb id, route length m), for the routes added from the climb library,
    and (``sample:<file>``, length) for the sample routes (by their name: sample_routes.py)."""
    out = {}
    cid_re, len_re = re.compile(r'"climb_id":"([a-z0-9-]+)"'), re.compile(r'"distance_m":([0-9.]+)')
    name_re = re.compile(r'"name":\s*"((?:[^"\\]|\\.)*)"')
    samples = sample_routes.by_name()
    for p in (routes_dir or config.routes_dir()).glob("*.json"):
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        ln = len_re.search(text)
        length = float(ln.group(1)) if ln else 0.0
        m = cid_re.search(text)
        if m:
            out[p.stem] = (m.group(1), length)
            continue
        n = name_re.search(text[:2000])
        try:
            name = json.loads(f'"{n.group(1)}"') if n else ""
        except ValueError:
            name = ""
        if name in samples:
            out[p.stem] = (SAMPLE + samples[name], length)
    return out


def _famous(c: str) -> bool:
    return not c.startswith(SAMPLE)


def _collected(a: Achievement, done: list[str]) -> int:
    """How many of a "routes" collection's places were ridden."""
    got = {c[len(SAMPLE):] for c in done if c.startswith(SAMPLE)}
    return sum(1 for x in a.among if (set(x) if isinstance(x, tuple) else {x}) & got)


def evaluate(rides: list[dict], goals: dict, climbs: dict, today: date) -> dict:
    """Every achievement the rides earn, each with the date and ride that earned it, plus the
    progress towards the rest and the goal streak. ``rides``: training index records, oldest
    first. ``climbs``: climb_routes()."""
    earned: dict[str, dict] = {}
    totals = {"rides": 0.0, "distance_m": 0.0, "climbed_m": 0.0, "seconds": 0.0}
    counts = {a.id: 0 for a in ACHIEVEMENTS if a.kind == "count"}
    done_climbs: list[str] = []
    best_power: dict[str, float] = {}
    ride_weeks: dict[str, dict] = {}            # Monday -> the first ride that week
    goal_week_at: dict[str, dict] = {}          # Monday -> the ride that met the weekly goal
    goal_month_at: dict[str, dict] = {}
    wk_goal, mo_goal = goals.get("week") or {}, goals.get("month") or {}
    since = goals.get("since")
    # the goals count from the week (and month) they were set in
    wk_since = monday(date.fromisoformat(since)).isoformat() if since else "9999"
    mo_since = month_start(date.fromisoformat(since)).isoformat() if since else "9999"
    wk_sum: dict[str, dict] = {}
    mo_sum: dict[str, dict] = {}

    def earn(a: Achievement, r: dict) -> None:
        if a.id not in earned:
            earned[a.id] = {"date": r["date"], "ride": r["id"]}

    def add_up(sums: dict, key: str, r: dict) -> dict:
        s = sums.setdefault(key, {k: 0.0 for k in GOAL_METRICS})
        for k in s:
            s[k] += _metric(r, k)
        return s

    for r in rides:
        d = date.fromisoformat(r["date"])
        for k in totals:
            totals[k] += 1 if k == "rides" else float(r.get(k) or 0)
        cl = climbs.get(r.get("route_id") or "")
        if cl and cl[0] not in done_climbs and reach_m(r) >= CLIMB_DONE * cl[1]:
            done_climbs.append(cl[0])
        curve = r.get("curve") or []
        for a in ACHIEVEMENTS:
            if a.id in earned:
                continue
            if a.kind == "total" and totals[a.metric] >= a.target:
                earn(a, r)
            elif a.kind == "single" and float(r.get(a.metric) or 0) >= a.target:
                earn(a, r)
            elif a.kind == "count" and a.test(r):
                counts[a.id] += 1
                if counts[a.id] >= a.target:
                    earn(a, r)
            elif a.kind == "climbs" and len([c for c in done_climbs if (c in a.among if a.among else _famous(c))]) >= a.target:
                earn(a, r)
            elif a.kind == "routes" and _collected(a, done_climbs) >= a.target:
                earn(a, r)
            elif a.kind == "power":
                unit, dur = a.metric.split(":")
                v = curve[IX[int(dur)]] if IX[int(dur)] < len(curve) else None
                if v is not None and unit == "wkg":
                    v = v / r["weight_kg"] if r.get("weight_kg") else None
                if v is not None:
                    best_power[a.metric] = max(best_power.get(a.metric, 0.0), v)
                    if v >= a.target:
                        earn(a, r)
        wk = monday(d).isoformat()
        ride_weeks.setdefault(wk, r)
        if r["date"] >= wk_since:
            if wk_goal and wk not in goal_week_at:
                s = add_up(wk_sum, wk, r)
                if all(s[k] >= t for k, t in wk_goal.items()):
                    goal_week_at[wk] = r
        if r["date"] >= mo_since:
            mo = month_start(d).isoformat()
            if mo_goal and mo not in goal_month_at:
                s = add_up(mo_sum, mo, r)
                if all(s[k] >= t for k, t in mo_goal.items()):
                    goal_month_at[mo] = r

    # streaks (and the achievements they earn: at the ride that completed the n-th week)
    first = date.fromisoformat(rides[0]["date"]) if rides else today
    riding = streak_walk(set(ride_weeks), first, today)
    goal_first = date.fromisoformat(since) if since else today
    goal = streak_walk(set(goal_week_at), goal_first, today) if wk_goal else \
        {"current": 0, "best": 0, "tokens": [], "reached": {}, "token_left": True}
    for a in ACHIEVEMENTS:
        if a.id in earned:
            continue
        if a.kind == "weeks" and int(a.target) in riding["reached"]:
            earn(a, ride_weeks[riding["reached"][int(a.target)]])
        elif a.kind == "goal_week" and int(a.target) in goal["reached"]:
            earn(a, goal_week_at[goal["reached"][int(a.target)]])
        elif a.kind == "goal_month" and goal_month_at:
            earn(a, goal_month_at[min(goal_month_at)])

    def prog(a: Achievement) -> Optional[list]:
        if a.kind == "total":
            return [totals[a.metric], a.target]
        if a.kind == "count":
            return [counts[a.id], a.target]
        if a.kind == "climbs":
            return [len([c for c in done_climbs if (c in a.among if a.among else _famous(c))]), a.target]
        if a.kind == "routes":
            return [_collected(a, done_climbs), a.target]
        if a.kind == "power":
            return [round(best_power.get(a.metric, 0.0), 2), a.target]
        if a.kind == "weeks":
            return [riding["current"], a.target]
        if a.kind == "goal_week":
            return [goal["current"], a.target]
        return None
    return {"earned": earned, "progress": {a.id: prog(a) for a in ACHIEVEMENTS}, "totals": totals,
            "riding_streak": riding, "goal_streak": goal}


# ---------------------------------------------------------------- the state --

class Motivation:
    """~/.simbici/motivation.json and what it is computed from."""

    def __init__(self, path: Optional[Path] = None, index: Optional[TrainingIndex] = None,
                 routes_dir: Optional[Path] = None):
        self.path = path or config.home() / "motivation.json"
        self.index = index
        self.routes_dir = routes_dir
        self.data = self._load()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("version") == VERSION:
                d["goals"] = {**clean_goals(d.get("goals")), "since": d.get("goals", {}).get("since")}
                d.setdefault("earned", {})
                return d
        except (OSError, ValueError, AttributeError):
            pass
        return {"version": VERSION, "goals": {**clean_goals(None), "since": None}, "earned": {}, "new": True}

    def save(self) -> None:
        tmp = self.path.with_suffix(".part")
        tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    @property
    def earned_ids(self) -> set:
        return set(self.data.get("earned") or {})

    def set_goals(self, goals, today: date) -> None:
        g = clean_goals(goals)
        old = self.data["goals"]
        since = old.get("since")
        if (g["week"] or g["month"]) and (not since or (not old["week"] and not old["month"])):
            since = today.isoformat()          # the streak counts from when goals were first set
        self.data["goals"] = {**g, "since": since if (g["week"] or g["month"]) else None}

    def update(self, today: Optional[date] = None, current: Optional[str] = None) -> dict:
        """Bring the earned achievements up to date with the rides. Returns the evaluation
        with ``newly``: the ids earned by this update (rides already counted earn nothing
        again; an achievement once earned is kept, with its first date, even if the ride is
        later deleted). On the first run what earlier rides earned is retroactive (counted in
        ``intro``, not reported as new); ``current``, the ride just finished, still counts as new."""
        today = today or date.today()
        rides = (self.index or TrainingIndex()).update()
        ev = evaluate(rides, self.data["goals"], climb_routes(self.routes_dir), today)
        stored = self.data["earned"]
        first_run = self.data.pop("new", False)
        newly = [k for k in ev["earned"] if k not in stored]
        retro = [k for k in newly if first_run and ev["earned"][k]["ride"] != current]
        for k in newly:
            stored[k] = {**ev["earned"][k], **({"retro": True} if k in retro else {})}
        if first_run:
            self.data["intro"] = len(retro)          # "you already earned N": said once
        g = ev["goal_streak"]
        streak = {"current": g["current"], "best": max(g["best"], (self.data.get("streak") or {}).get("best", 0)),
                  "tokens": g["tokens"][-12:], "token_left": g["token_left"]}
        changed = bool(newly) or first_run or streak != self.data.get("streak")
        self.data["streak"] = streak
        if changed:
            self.save()
        ev["newly"] = [k for k in newly if k not in retro]
        ev["rides"] = rides
        return ev


# -------------------------------------------------------------- the views --

def achievement_view(a: Achievement, earned: Optional[dict], prog: Optional[list]) -> dict:
    out = {"id": a.id, "name": a.name, "desc": a.desc, "tier": a.tier, "group": a.group, "earned": earned}
    if prog is not None and not earned:
        v, t = prog
        if a.unit == "km":
            v, t = v / 1000, t / 1000
        elif a.unit == "h":
            v, t = v / 3600, t / 3600
        out["progress"] = {"value": round(v, 2 if a.unit == "W/kg" else 1), "target": t, "unit": a.unit,
                           "pct": round(min(1.0, v / t) * 100) if t else 0}
    return out


def unlock_view(earned: set) -> list[dict]:
    return [{"key": k, "value": v, "achievement": aid, "name": BY_ID[aid].name, "unlocked": aid in earned}
            for k, items in UNLOCKABLES.items() for v, aid in items.items()]


def live_thresholds(ev: dict, earned: set) -> list[dict]:
    """What a ride may cross while it goes on, relative to the ride's own distance / climbing
    / moving time: the in-ride toast watches these (single-ride thresholds as they are,
    totals minus what earlier rides already did)."""
    out = []
    for a in ACHIEVEMENTS:
        if a.id in earned or not a.live:
            continue
        at = a.target - (ev["totals"][a.metric] if a.kind == "total" else 0)
        if at > 0:
            out.append({"id": a.id, "name": a.name, "tier": a.tier, "field": a.live, "at": round(at, 1)})
    return out


def view(m: Motivation, ev: dict, today: date) -> dict:
    earned = m.data["earned"]
    rides = ev["rides"]
    g = m.data["goals"]
    wk, mo = monday(today), month_start(today)
    return {
        "today": today.isoformat(),
        "goals": {"week": g["week"], "month": g["month"], "since": g.get("since")},
        "progress": {"week": period_progress(rides, g["week"], wk, wk + timedelta(weeks=1)) if g["week"] else None,
                     "month": period_progress(rides, g["month"], mo, _next_month(mo)) if g["month"] else None},
        "streak": m.data.get("streak"),
        "riding_streak": {k: ev["riding_streak"][k] for k in ("current", "best")},
        "achievements": [achievement_view(a, earned.get(a.id), ev["progress"].get(a.id)) for a in ACHIEVEMENTS],
        "earned_count": len(earned), "total": len(ACHIEVEMENTS),
        "intro": m.data.get("intro"),
        "unlocks": unlock_view(set(earned)),
        "live": live_thresholds(ev, set(earned)),
        "metrics": {k: {"label": v[0], "unit": v[1]} for k, v in GOAL_METRICS.items()},
    }


def ride_view(m: Motivation, ev: dict, aid: str, today: date) -> dict:
    """For the post-ride summary: what this ride earned, and where the goals stand."""
    full = view(m, ev, today)
    mine = [a for a in full["achievements"] if (a["earned"] or {}).get("ride") == aid]
    ids = {a["id"] for a in mine}
    unlocked = [u for u in full["unlocks"] if u["achievement"] in ids]
    return {"earned": mine, "unlocked": unlocked, "progress": full["progress"], "streak": full["streak"],
            "goals": full["goals"], "earned_count": full["earned_count"], "total": len(ACHIEVEMENTS)}


# ------------------------------------------------------------- the look --

def _get(look: dict, key: str):
    o = look
    for p in key.split("."):
        if not isinstance(o, dict):
            return None
        o = o.get(p)
    return o


def _set(look: dict, key: str, value) -> None:
    *path, last = key.split(".")
    o = look
    for p in path:
        o = o.setdefault(p, {})
    if value == PLAIN.get(key) and key in ("helmet.design", "bike.finish", "badge"):
        o.pop(last, None)            # the optional extras are left out when plain
    else:
        o[last] = value


def enforce_look(new: dict, old: dict, earned: Iterable[str]) -> dict:
    """``new`` with any still-locked unlockable that differs from ``old`` put back to what
    ``old`` had (or the plain value). Never takes away what the rider already wears."""
    earned = set(earned)
    out = json.loads(json.dumps(new))
    for key, items in UNLOCKABLES.items():
        v = _get(out, key) if _get(out, key) is not None else PLAIN[key]
        before = _get(old or {}, key)
        if v in items and items[v] not in earned and v != before:
            _set(out, key, before if before is not None else PLAIN[key])
    return out
