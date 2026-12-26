"""Training plans (part of the optional training & progress feature): a few multi-week plans
built from the workout library and generated workouts, scheduled on a calendar, adapting to
the rider. The state is one file, ``~/.simbici/plan.json``.

How a plan adapts (all deterministic, see tests/test_training.py):
* every plan workout is ridden as workout id ``plan-<plan id>-<entry id>``, so the ride that
  completes it is known exactly (ridden to the end, or at least 60 % of the planned TSS: a
  session stopped after a minute doesn't count); once the day is over, another ride that day
  with at least 60 % of the planned TSS also counts (the plan ride, if it comes later, still
  replaces it). A planned day that passes without either is *missed*.
* after a plan workout the rider says how it felt: *easy* raises the plan's intensity 3 %,
  *hard* lowers it 3 % (between 85 % and 110 %); two *hard* in a row also swap the next hard
  session for an endurance ride of the same length.
* a finished week in which at least half the sessions were missed is repeated (at most twice
  in a plan): the copy starts the day after the week (or today if that has passed) and the
  later weeks move back. Not when a later session was already ridden (the plan was opened
  late): rides that happened stay on their days.
* workouts are in fractions of FTP, so an accepted FTP change rescales every target; an
  intensity above 100 % (rides kept feeling easy, i.e. FTP was low) is folded into the new FTP.
* pause keeps the plan where it is; resume moves the remaining sessions by the days paused.
"""
from __future__ import annotations

import copy
import json
import re
import secrets
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from . import config
from .workout import estimate_tss, Segment

SCALE_MIN, SCALE_MAX, SCALE_STEP = 0.85, 1.10, 0.03
MAX_REPEATS = 2
SUBSTITUTE_TSS = 0.6
# which days of a plan week (0 = the plan's first day) carry a session, by sessions per week
DAY_PATTERNS = {2: [0, 3], 3: [0, 2, 4], 4: [0, 2, 4, 5], 5: [0, 1, 3, 4, 5], 6: [0, 1, 2, 4, 5, 6]}
FEELS = ("easy", "right", "hard")
WORKOUT_ID = re.compile(r"^plan-([0-9a-f]{6})-(e\d{1,4})$")


# ------------------------------------------------------ generated workouts --

def _seg(kind, dur, a, b=None, cad=None, label=""):
    return {"kind": kind, "duration": float(dur), "start": a, "end": a if b is None else b, "cadence": cad, "label": label}


def generate(spec: dict) -> dict:
    """A workout (the WorkoutStore's shape) from a plan's generated-session spec."""
    k = spec["gen"]
    segs: list[dict] = []
    if k == "endurance":
        mins, pct = spec.get("min", 60), spec.get("pct", 0.65)
        segs = [_seg("ramp", 300, 0.45, pct, label="Warm up"), _seg("steady", (mins - 10) * 60, pct),
                _seg("ramp", 300, pct, 0.45, label="Cool down")]
        name, cat = spec.get("name") or f"Endurance {mins}", "Endurance"
        desc = f"{mins} minutes steady at {round(pct * 100)}% FTP: aerobic base."
    elif k == "recovery":
        mins = spec.get("min", 30)
        segs = [_seg("steady", mins * 60, 0.5, label="Easy spin")]
        name, cat, desc = spec.get("name") or f"Recovery {mins}", "Recovery", "Very easy spinning to recover."
    elif k == "intervals":
        reps, on, off, pct = spec["reps"], spec["on"], spec["off"], spec["pct"]
        rest = spec.get("rest", 0.55)
        cad = spec.get("cad")
        segs = [_seg("ramp", 600, 0.45, 0.75, label="Warm up")]
        for i in range(reps):
            segs.append(_seg("steady", on, pct, cad=cad, label=f"Interval {i + 1}/{reps}"))
            if i < reps - 1 or spec.get("last_rest"):
                segs.append(_seg("steady", off, rest, label="Recover"))
        if spec.get("then_min"):
            segs.append(_seg("steady", spec["then_min"] * 60, 0.65, label="Endurance"))
        segs.append(_seg("ramp", 600, 0.6, 0.4, label="Cool down"))
        on_txt = f"{on // 60} min" if on >= 60 else f"{on} s"
        name = spec.get("name") or f"{reps}x{on_txt} at {round(pct * 100)}%"
        cat = spec.get("cat", "")
        desc = spec.get("desc") or (f"{reps} × {on_txt} at {round(pct * 100)}% FTP"
                                    + (f", {cad} rpm" if cad else "") + f" with {off // 60 or off} {'min' if off >= 60 else 's'} easy between.")
    else:
        raise ValueError(f"unknown generated workout {k!r}")
    return {"name": name, "category": cat, "description": desc, "segments": segs,
            "duration_s": sum(s["duration"] for s in segs), "tss": estimate_tss([Segment(**s) for s in segs])}


# --------------------------------------------------------------- templates --
# Each week lists its sessions in priority order: with n sessions a week the first n are
# used. "hard" marks the sessions kept apart on the calendar (and swapped when it's too much).

def _ref(wid, hard=False):
    return {"ref": "builtin-" + wid, "hard": hard}


def _gen(hard=False, **spec):
    return {"gen": spec.pop("kind"), **spec, "hard": hard}


END = lambda m, pct=0.65: _gen(kind="endurance", min=m, pct=pct)          # noqa: E731
REC = lambda m=30: _gen(kind="recovery", min=m)                           # noqa: E731
INT = lambda reps, on, off, pct, cat, **kw: _gen(True, kind="intervals", reps=reps, on=on, off=off, pct=pct, cat=cat, **kw)  # noqa: E731
OPENERS = INT(3, 60, 180, 1.05, "Openers", name="Openers 3x1 min", then_min=15)


def LONG(hours: float, reps: int, on_min: int, pct: float = 0.72) -> dict:
    """A long ride with long climbs in it: ``reps`` x ``on_min`` at ``pct`` (a long mountain
    event's climbing pace, a little above it), easy riding between, ``hours`` in all."""
    total = round(hours * 60)
    off = max(10, (total - 20 - reps * on_min) // max(1, reps - 1))
    return INT(reps, on_min * 60, off * 60, pct, "Endurance", rest=0.62,
               name=f"Long ride {hours:g} h: {reps}x{on_min} min climbs",
               desc=f"{hours:g} hours with {reps} climbs of {on_min} minutes at {round(pct * 100)}% FTP, "
                    f"easy riding between: the long day of a mountain event. Eat and drink as you will on the day.")

TEMPLATES: dict[str, dict] = {
    "ftp6": {
        "name": "FTP builder, 6 weeks",
        "description": "Sweet spot and threshold blocks with a VO2 max session each week, an easy fourth week "
                       "and an FTP test at the end.",
        "weeks": [
            ("Build", [INT(3, 600, 300, 0.90, "Sweet spot", name="Sweet spot 3x10"), _ref("vo2max-5x3", True), END(60),
                       _ref("tempo-3x15"), _ref("endurance-90"), REC()]),
            ("Build", [_ref("sweet-spot-2x20", True), _ref("vo2max-6x2", True), END(60), _ref("over-unders"),
                       _ref("endurance-90"), REC()]),
            ("Build", [_ref("threshold-3x12", True), INT(4, 240, 240, 1.12, "VO2 max", name="VO2 max 4x4"), END(75),
                       INT(3, 900, 300, 0.91, "Sweet spot", name="Sweet spot 3x15"), _ref("endurance-90"), REC()]),
            ("Recovery", [END(60, 0.62), OPENERS, REC(), END(45), REC(), REC(40)]),
            ("Build", [_ref("threshold-2x20", True), _ref("vo2max-40-20", True), END(60),
                       INT(3, 900, 300, 0.92, "Sweet spot", name="Sweet spot 3x15+"), _ref("zone2-2h"), REC()]),
            ("Test", [_ref("ftp-test-20", True), OPENERS, END(60), REC(), END(45), REC()]),
        ],
    },
    "base8": {
        "name": "Base, 8 weeks",
        "description": "Mostly endurance with growing long rides, tempo and a little sweet spot; "
                       "easier weeks 4 and 8.",
        "weeks": [
            ("Base", [END(60), _ref("tempo-3x15", True), END(90), REC(), END(45), _ref("cadence-pyramid")]),
            ("Base", [END(75), _ref("sweet-spot-3x10", True), _ref("endurance-90"), REC(), END(45), _ref("big-gear-tempo")]),
            ("Base", [END(75), _ref("sweet-spot-lunch-45", True), _ref("endurance-tempo-2h"), REC(), END(60), _ref("tempo-3x15")]),
            ("Recovery", [END(60, 0.62), REC(), END(75, 0.62), REC(), END(45), REC()]),
            ("Base", [END(90), INT(3, 900, 300, 0.88, "Sweet spot", name="Sweet spot 3x15"), _ref("zone2-2h"), REC(),
                      END(60), _ref("cadence-pyramid")]),
            ("Base", [END(90), _ref("sweet-spot-2x20", True), _ref("endurance-tempo-2h"), REC(), END(60), _ref("big-gear-tempo")]),
            ("Base", [END(90), _ref("sweet-spot-surges", True), END(150), REC(), END(60), _ref("tempo-3x15")]),
            ("Recovery", [END(60, 0.62), OPENERS, END(75, 0.62), REC(), END(45), REC()]),
        ],
    },
    "climb6": {
        "name": "Climbing, 6 weeks",
        "description": "Long efforts at low cadence, climbing repeats and over-unders for going uphill; "
                       "an easy fourth week.",
        "weeks": [
            ("Build", [_ref("climbing-repeats", True), INT(4, 480, 240, 0.88, "Climbing", cad=65, name="Low cadence 4x8"),
                       END(75), _ref("big-gear-tempo"), REC(), END(60)]),
            ("Build", [_ref("ride-the-climb", True), _ref("over-unders", True), END(90), _ref("big-gear-tempo"), REC(), END(60)]),
            ("Build", [INT(5, 480, 240, 0.95, "Climbing", cad=65, name="Low cadence 5x8"), _ref("threshold-3x12", True),
                       END(90), _ref("tempo-3x15"), REC(), END(60)]),
            ("Recovery", [END(60, 0.62), OPENERS, REC(), END(45), REC(), REC(40)]),
            ("Build", [_ref("climbing-repeats", True), INT(3, 720, 300, 0.97, "Climbing", cad=70, name="Climb 3x12"),
                       _ref("endurance-90"), _ref("big-gear-tempo"), REC(), END(60)]),
            ("Build", [_ref("ride-the-climb", True), _ref("vo2max-5x3", True), END(60), REC(), END(45), REC()]),
        ],
    },
    # ends on an event's day (create's ``event``): the long ride grows to 5 h, then two easier weeks
    "mountain12": {
        "name": "Mountain event, 12 weeks",
        "description": "For a long day in the mountains (a gran fondo, the Death Ride, the Marmotte): a long ride each "
                       "week with long climbs in it, growing to 5 hours; climbing intervals, tempo and easier weeks; "
                       "a taper before the day. Ends on your event's date.",
        "event": True,
        "weeks": [
            ("Base", [LONG(2, 2, 30), _ref("climbing-repeats", True), END(60), _ref("tempo-3x15"), REC(), END(45)]),
            ("Base", [LONG(2.5, 2, 40), _ref("sweet-spot-3x10", True), END(75), _ref("big-gear-tempo"), REC(), END(45)]),
            ("Base", [LONG(3, 3, 35), _ref("over-unders", True), END(75), _ref("tempo-3x15"), REC(), END(60)]),
            ("Recovery", [END(90, 0.62), OPENERS, REC(), END(45), REC(), REC(40)]),
            ("Build", [LONG(3.5, 3, 45), INT(4, 480, 240, 0.88, "Climbing", cad=65, name="Low cadence 4x8"), END(90),
                       _ref("big-gear-tempo"), REC(), END(60)]),
            ("Build", [LONG(4, 3, 50), _ref("threshold-3x12", True), END(90), _ref("tempo-3x15"), REC(), END(60)]),
            ("Build", [LONG(4.5, 4, 45), _ref("climbing-repeats", True), END(90), _ref("big-gear-tempo"), REC(), END(60)]),
            ("Recovery", [END(90, 0.62), OPENERS, REC(), END(60), REC(), REC(40)]),
            ("Peak", [LONG(5, 4, 50), _ref("sweet-spot-2x20", True), END(120), _ref("tempo-3x15"), REC(), END(60)]),
            ("Peak", [LONG(5, 5, 40, 0.75), _ref("ride-the-climb", True), END(120), _ref("big-gear-tempo"), REC(), END(60)]),
            ("Taper", [LONG(3, 2, 40), OPENERS, END(60), REC(), END(45), REC()]),
            ("Event", [OPENERS, END(45), REC(), REC(20), END(30, 0.6), REC(20)]),
        ],
    },
}


def templates() -> list[dict]:
    return [{"id": k, "name": t["name"], "description": t["description"], "weeks": len(t["weeks"]),
             "event": bool(t.get("event"))} for k, t in TEMPLATES.items()]


# -------------------------------------------------------------- the plan --

def plan_path() -> Path:
    return config.home() / "plan.json"


def load() -> Optional[dict]:
    try:
        p = json.loads(plan_path().read_text(encoding="utf-8"))
        return p if isinstance(p, dict) and p.get("entries") is not None else None
    except (OSError, ValueError):
        return None


def save(plan: dict) -> None:
    tmp = plan_path().with_suffix(".part")
    tmp.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    tmp.replace(plan_path())


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _week_entries(sessions: list[dict], per_week: int, week_start: date, week_no: int, first_id: int) -> list[dict]:
    """The week's first per_week sessions on its days, hard and easy ones alternating."""
    chosen = sessions[:per_week]
    hard = [s for s in chosen if s.get("hard")]
    easy = [s for s in chosen if not s.get("hard")]
    order = []
    while hard or easy:
        if hard:
            order.append(hard.pop(0))
        if easy:
            order.append(easy.pop(0))
    days = DAY_PATTERNS[per_week]
    return [{"id": f"e{first_id + i}", "week": week_no, "date": (week_start + timedelta(days=days[i])).isoformat(),
             "spec": copy.deepcopy(s), "hard": bool(s.get("hard")), "status": "planned",
             "activity_id": None, "feel": None, "swapped": False}
            for i, s in enumerate(order)]


def event_start(n_weeks: int, event: date, today: date) -> tuple[date, int]:
    """(start, first week index) of a plan ending on ``event`` (its last week's last day): it
    starts n_weeks before, or, with less time left, today or within a week of it, skipping the
    first weeks."""
    left = ((event - today).days + 1) // 7
    if left < 1:
        raise ValueError("the event must be at least a week away")
    use = min(n_weeks, left)
    return event - timedelta(days=7 * use - 1), n_weeks - use


def create(template: str, per_week: int, start: date, ftp: int, event: Optional[date] = None,
           event_name: str = "") -> dict:
    """A plan from ``start``; or, for an event plan given the event's date, one that ends on it
    (event_start: ``start`` is then today)."""
    if template not in TEMPLATES:
        raise ValueError(f"unknown plan {template!r}")
    per_week = int(per_week)
    if per_week not in DAY_PATTERNS:
        raise ValueError("sessions per week must be 2 to 6")
    t = TEMPLATES[template]
    skip_weeks = 0
    if t.get("event"):
        if event is None:
            raise ValueError("this plan needs the event's date")
        start, skip_weeks = event_start(len(t["weeks"]), event, start)
    entries: list[dict] = []
    weeks = []
    for i, (kind, sessions) in enumerate(t["weeks"][skip_weeks:]):
        ws = start + timedelta(weeks=i)
        weeks.append({"n": i + 1, "kind": kind, "start": ws.isoformat(), "of": i + 1, "checked": False})
        entries += _week_entries(sessions, per_week, ws, i + 1, len(entries) + 1)
    plan = {"version": 1, "id": secrets.token_hex(3), "template": template, "name": t["name"],
            "start": start.isoformat(), "days_per_week": per_week, "status": "active", "paused_on": None,
            "scale": 1.0, "ftp": ftp, "repeats": 0, "next_id": len(entries) + 1,
            "weeks": weeks, "entries": entries,
            "log": [{"date": start.isoformat(), "text": f"Started {t['name']}, {per_week} sessions a week",
                     "code": "started", "params": {"template": template, "count": per_week}}]}
    if t.get("event"):
        # the plan ends on the day: a mostly missed week is not repeated (it would push the rest past it)
        plan["event"] = {"date": event.isoformat(), "name": str(event_name or "").strip()[:80]}
        # the day itself is the event, not a session
        plan["entries"] = [e for e in entries if e["date"] != event.isoformat()]
        if skip_weeks:
            _log(plan, start, f"Started in week {skip_weeks + 1}: {skip_weeks} week(s) less before the event",
                 "event_late", count=skip_weeks)
    return plan


def workout_id(plan: dict, entry: dict) -> str:
    return f"plan-{plan['id']}-{entry['id']}"


def _log(plan: dict, today: date, text: str, code: str = "", **params) -> None:
    """A line of the plan's history: English text, and a code + params the browser translates."""
    plan["log"].append({"date": today.isoformat(), "text": text, "code": code, "params": params})
    plan["log"] = plan["log"][-50:]


def base_workout(entry: dict, store) -> dict:
    """The entry's workout at 100 % (from the library, generated, or the easier swap)."""
    spec = entry["spec"]
    if entry.get("swapped"):
        mins = max(30, min(90, round(_planned_seconds(entry, store) / 60 / 5) * 5))
        w = generate({"gen": "endurance", "min": mins, "pct": 0.62, "name": f"Endurance {mins} (easier swap)"})
        return w
    if "ref" in spec:
        try:
            return copy.deepcopy(store.get(spec["ref"]))
        except KeyError:   # a library workout that is gone: ride endurance instead
            return generate({"gen": "endurance", "min": 60})
    return generate(spec)


def _planned_seconds(entry: dict, store) -> float:
    spec = entry["spec"]
    if "ref" in spec:
        try:
            return store.get(spec["ref"])["duration_s"]
        except KeyError:
            return 3600
    return generate(spec)["duration_s"]


def scale_segments(segments: list[dict], scale: float) -> list[dict]:
    """Work above endurance pace (>= 60 % FTP) scaled; warm-ups and recoveries stay easy."""
    out = []
    for s in segments:
        s = dict(s)
        if s["kind"] != "free":
            for k in ("start", "end"):
                if s[k] >= 0.6:
                    s[k] = round(s[k] * scale, 3)
        out.append(s)
    return out


def resolve(plan: dict, entry: dict, store) -> dict:
    """The workout to ride for an entry, at the plan's current intensity."""
    w = base_workout(entry, store)
    scale = entry["scale"] if entry.get("status") == "done" and entry.get("scale") else plan.get("scale", 1.0)
    segs = scale_segments(w["segments"], scale)
    # base_id: the library workout this session is (an FTP test is recognised by it)
    return {**w, "id": workout_id(plan, entry), "base_id": w.get("id"), "segments": segs, "duration_s": sum(s["duration"] for s in segs),
            "tss": estimate_tss([Segment(**s) for s in segs]), "plan": True, "plan_scale": scale,
            "plan_entry": entry["id"], "plan_week": entry["week"], "builtin": True,
            "category": w.get("category") or "Plan"}


class Memo:
    """A WorkoutStore that parses each workout once (the built-ins are re-read on every get)."""

    def __init__(self, store):
        self.store, self.cache = store, {}

    def get(self, wid: str) -> dict:
        if wid not in self.cache:
            try:
                self.cache[wid] = self.store.get(wid)
            except KeyError:
                self.cache[wid] = None
        if self.cache[wid] is None:
            raise KeyError(wid)
        return self.cache[wid]


def find_entry(plan: dict, wid: str) -> Optional[dict]:
    m = WORKOUT_ID.match(wid or "")
    if not m or m.group(1) != plan.get("id"):
        return None
    return next((e for e in plan["entries"] if e["id"] == m.group(2)), None)


# ---------------------------------------------------------------- adapting --

class _Lazy:
    """A value computed on first use (an entry's planned TSS resolves its workout)."""

    def __init__(self, fn):
        self.fn, self.done, self.v = fn, False, None

    def __call__(self):
        if not self.done:
            self.v, self.done = self.fn(), True
        return self.v


def _shift(entries: list[dict], days: int) -> None:
    for e in entries:
        e["date"] = (_d(e["date"]) + timedelta(days=days)).isoformat()


def refresh(plan: dict, rides: list[dict], today: date, store) -> bool:
    """Match rides to sessions, mark missed days, repeat weeks that were mostly missed.
    Returns True when the plan changed (to be saved)."""
    if plan.get("status") != "active":
        return False
    changed = False
    used = {e["activity_id"] for e in plan["entries"] if e.get("activity_id")}
    by_wid: dict[str, list[dict]] = {}
    for r in rides:
        if r.get("workout_id"):
            by_wid.setdefault(r["workout_id"], []).append(r)
    for e in plan["entries"]:
        if e["status"] == "skipped":
            continue
        planned = _Lazy(lambda e=e: resolve(plan, e, store)["tss"])
        # the plan workout itself, ridden to the end (or most of its load): a minute of it isn't the session
        r = next((x for x in by_wid.get(workout_id(plan, e), []) if x["id"] not in used
                  and (x.get("workout_done") or float(x.get("tss") or 0) >= SUBSTITUTE_TSS * planned())), None)
        if e["status"] == "done":
            if r is not None and e.get("done_with") == "other ride":     # the real session beats a stand-in
                used.discard(e.get("activity_id"))
                e.update(activity_id=r["id"], done_with="plan", tss=r.get("tss"))
                used.add(r["id"])
                changed = True
            continue
        how = "plan"
        if r is None and _d(e["date"]) < today:      # another ride stands in only once the day is over
            r = next((x for x in rides if x["date"] == e["date"] and x["id"] not in used
                      and not str(x.get("workout_id") or "").startswith("plan-")
                      and float(x.get("tss") or 0) >= SUBSTITUTE_TSS * planned()), None)
            how = "other ride"
        if r is not None and r["id"] not in used:
            e.update(status="done", activity_id=r["id"], done_with=how, scale=plan.get("scale", 1.0),
                     tss=r.get("tss"))
            used.add(r["id"])
            changed = True
        elif e["status"] == "planned" and _d(e["date"]) < today:
            e["status"] = "missed"
            changed = True
        elif e["status"] == "missed" and _d(e["date"]) >= today:
            e["status"] = "planned"      # moved back into the future (a repeat or a resume)
            changed = True

    # weeks that are over: repeat one that was mostly missed
    for w in list(plan["weeks"]):
        ents = [e for e in plan["entries"] if e["week"] == w["n"]]
        if w.get("checked") or not ents:
            continue
        end = max(_d(e["date"]) for e in ents)
        week_end = _d(w["start"]) + timedelta(days=6)
        if max(end, week_end) >= today:
            continue
        w["checked"] = True
        changed = True
        missed = sum(1 for e in ents if e["status"] == "missed")
        later = [x for x in plan["weeks"] if x["n"] > w["n"]]
        if missed * 2 >= len(ents) and plan.get("repeats", 0) < MAX_REPEATS and later and not plan.get("event"):
            # checked late, with later sessions already ridden: the rider has moved on, and a
            # repeat would push rides that happened into the future (unridden ones may move)
            if any(e["status"] == "done" for e in plan["entries"] if e["week"] > w["n"]):
                _log(plan, today, f"Week {w['n']} was mostly missed, but later sessions are ridden: not repeating it")
            else:
                _repeat_week(plan, w, ents, today)
    if all(e["status"] in ("done", "missed", "skipped") for e in plan["entries"]):
        plan["status"] = "done"
        _log(plan, today, "Plan finished", "finished")
        changed = True
    return changed


def _repeat_week(plan: dict, w: dict, ents: list[dict], today: date) -> None:
    next_start = _d(w["start"]) + timedelta(days=7)
    new_start = max(next_start, today)
    delta = (new_start - next_start).days + 7
    for x in plan["weeks"]:
        if x["n"] > w["n"]:
            x["n"] += 1
            x["start"] = (_d(x["start"]) + timedelta(days=delta)).isoformat()
    later = [e for e in plan["entries"] if e["week"] > w["n"]]
    for e in later:
        e["week"] += 1
    _shift(later, delta)
    copy_week = {"n": w["n"] + 1, "kind": w["kind"], "start": new_start.isoformat(), "of": w["of"],
                 "checked": False, "repeat": True}
    plan["weeks"].insert(plan["weeks"].index(w) + 1, copy_week)
    ws = _d(w["start"])
    for e in ents:
        n = plan["next_id"]
        plan["next_id"] += 1
        plan["entries"].append({**copy.deepcopy(e), "id": f"e{n}", "week": w["n"] + 1, "status": "planned",
                                "activity_id": None, "feel": None, "done_with": None, "scale": None, "tss": None,
                                "date": (new_start + (_d(e["date"]) - ws)).isoformat()})
    plan["entries"].sort(key=lambda e: (e["date"], int(e["id"][1:])))
    plan["repeats"] = plan.get("repeats", 0) + 1
    _log(plan, today, f"Week {w['n']} was mostly missed: repeating it before going on", "repeat_week", week=w["n"])


def feedback(plan: dict, activity_id: str, feel: str, today: date) -> Optional[dict]:
    """The rider's "how hard was it" after a plan ride. Returns the entry, or None."""
    if feel not in FEELS:
        raise ValueError("feel must be easy, right or hard")
    e = next((x for x in plan["entries"] if x.get("activity_id") == activity_id), None)
    if e is None:
        return None
    e["feel"] = feel
    old = plan.get("scale", 1.0)
    if feel == "easy":
        plan["scale"] = round(min(SCALE_MAX, old + SCALE_STEP), 2)
    elif feel == "hard":
        plan["scale"] = round(max(SCALE_MIN, old - SCALE_STEP), 2)
    if plan["scale"] != old:
        _log(plan, today, f"Felt {feel}: the next workouts at {round(plan['scale'] * 100)}% intensity", "felt",
             feel=feel, pct=round(plan["scale"] * 100))
    felt = [x["feel"] for x in sorted(plan["entries"], key=lambda x: x["date"]) if x.get("feel")]
    if feel == "hard" and felt[-2:] == ["hard", "hard"]:
        nxt = next((x for x in plan["entries"] if x["status"] == "planned" and x["hard"] and not x["swapped"]
                    and _d(x["date"]) >= today and x is not e), None)
        if nxt is not None:
            nxt["swapped"] = True
            _log(plan, today, f"Two hard sessions in a row: {nxt['date']} becomes an endurance ride", "swapped", date=nxt["date"])
    return e


def ftp_changed(plan: dict, old: int, new: int, today: date) -> None:
    """Targets are FTP fractions, so they follow the new FTP by themselves; an intensity above
    100 % meant FTP was too low and is folded into the new FTP rather than counted twice."""
    sc = plan.get("scale", 1.0)
    if sc > 1.0 and new > old:
        plan["scale"] = round(max(1.0, sc * old / new), 2)
    plan["ftp"] = new
    _log(plan, today, f"FTP {old} → {new} W: workout targets follow it"
         + (f", intensity {round(sc * 100)}% → {round(plan['scale'] * 100)}%" if plan["scale"] != sc else ""),
         "ftp_scaled" if plan["scale"] != sc else "ftp", old=old, new=new, **({"from_pct": round(sc * 100), "to_pct": round(plan["scale"] * 100)}
                                                                            if plan["scale"] != sc else {}))


def pause(plan: dict, today: date) -> None:
    if plan["status"] == "active":
        plan["status"], plan["paused_on"] = "paused", today.isoformat()
        _log(plan, today, "Paused", "paused")


def resume(plan: dict, today: date) -> None:
    if plan["status"] != "paused":
        return
    since = _d(plan["paused_on"])
    days = (today - since).days
    if days > 0:
        _shift([e for e in plan["entries"] if e["status"] in ("planned", "missed") and _d(e["date"]) >= since], days)
        for w in plan["weeks"]:
            if _d(w["start"]) + timedelta(days=6) >= since:
                w["start"] = (_d(w["start"]) + timedelta(days=days)).isoformat()
    plan["status"], plan["paused_on"] = "active", None
    _log(plan, today, f"Resumed after {days} day{'s' if days != 1 else ''}: the rest of the plan moved on as much", "resumed",
         count=days)


def skip(plan: dict, entry_id: str, today: date) -> bool:
    e = next((x for x in plan["entries"] if x["id"] == entry_id), None)
    if e is None or e["status"] != "planned":
        return False
    e["status"] = "skipped"
    _log(plan, today, f"Skipped the session of {e['date']}", "skipped", date=e["date"])
    return True


def view(plan: dict, today: date, store) -> dict:
    """The plan for the UI: the calendar with each session's workout summary, today's workout."""
    ents = []
    for e in plan["entries"]:
        w = resolve(plan, e, store)
        ents.append({k: e.get(k) for k in ("id", "week", "date", "status", "feel", "swapped", "hard", "activity_id",
                                           "done_with", "tss")}
                    | {"workout_id": w["id"], "name": w["name"], "category": w.get("category", ""),
                       "duration_s": w["duration_s"], "planned_tss": w["tss"]})
    today_s = today.isoformat()
    t = next((e for e in ents if e["date"] == today_s and e["status"] in ("planned", "done")), None)
    upcoming = next((e for e in ents if e["date"] > today_s and e["status"] == "planned"), None)
    return {**{k: plan[k] for k in ("id", "name", "template", "start", "days_per_week", "status", "paused_on",
                                    "scale", "weeks", "log")}, "event": plan.get("event"),
            "entries": ents, "today": t, "next": upcoming,
            "today_workout": resolve(plan, find_entry(plan, t["workout_id"]), store) if t and t["status"] == "planned"
            and plan["status"] == "active" else None}
