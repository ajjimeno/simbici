"""Training & progress (optional, the ``training_enabled`` setting): fitness over time.

* the power curve: best average power for 1 s ... 60 min, all-time and recent, in W and W/kg
* FTP estimates from hard efforts (95 % of the best 20 min, a critical-power fit of the 3-20 min
  bests, or a test workout), which the rider may accept; FTP is never changed silently
* fitness / fatigue / form: CTL (42-day) and ATL (7-day) exponentially weighted averages of
  the daily TSS, and TSB = CTL - ATL
* weekly totals: time, distance, TSS and climbing

Reading every saved ride on each request would be slow with hundreds of rides, so each
ride's numbers (date, TSS, its best efforts...) are kept in a small index,
``~/.simbici/training/index.json``. It is updated incrementally (new or changed files are
read, deleted ones dropped) and rebuilt from the activities if it is missing or unreadable.
Nothing here runs unless the feature is on: it is only called from the /api/training endpoints.
"""
from __future__ import annotations

import json
import math
import operator
import os
import threading
import time
from datetime import date, datetime, timedelta
from itertools import accumulate
from pathlib import Path
from typing import Iterable, Optional

from . import config, durability, pacing, progression, rider_type

# the durations of the power curve, in seconds
CURVE_DURATIONS = [1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300, 420, 600,
                   900, 1200, 1800, 2400, 3600]
INDEX_VERSION = 8          # 6: persistent recording identity; 7: progression levels; 8: endurance, climbs
                           # 5: route finish and average power
                           # 2: route, race, pacer and workout-completion fields (motivation.py)
                           # 3: time in zone; 4: base_workout_id (the library workout a plan
                           # session is), ramp tests done
CTL_DAYS, ATL_DAYS = 42, 7
RECENT_DAYS = 42           # "last 6 weeks" on the power curve, and the FTP estimate's window
CP_DURATIONS = [180, 240, 300, 420, 600, 900, 1200]   # the 3-20 min bests the CP fit uses
# FTP workouts recognised as tests (their result may lower FTP, unlike an ordinary hard ride)
TEST_WORKOUTS = {"builtin-ramp-test": ("ramp", 60, 0.75), "builtin-ftp-test-20": ("20min", 1200, 0.95)}
RAMP_DONE_FRACTION = 1.0   # a ramp test is ridden to failure: done once a step at >= 100 % FTP was ridden


def ftp_test_id(r: dict) -> Optional[str]:
    """The TEST_WORKOUTS id a ride (index record) is a test of, also when it was ridden as a
    training-plan session (workout id plan-..., the library workout in base_workout_id)."""
    for k in ("workout_id", "base_workout_id"):
        if r.get(k) in TEST_WORKOUTS:
            return r[k]
    return None


def training_dir() -> Path:
    p = config.home() / "training"
    p.mkdir(exist_ok=True)
    return p


# ------------------------------------------------------------ one ride --

def per_second(samples: list[dict]) -> list[float]:
    """Power at 1 Hz. Samples are taken about every second of riding time ("el"); this
    resamples on el (holding the last value) so slightly uneven spacing doesn't bias the
    curve. Older recordings without el count one sample per second."""
    if not samples:
        return []
    if any("el" not in s for s in samples):
        return [float(s.get("power") or 0) for s in samples]
    out: list[float] = []
    j, n = 0, len(samples)
    end = int(math.floor(samples[-1]["el"]))
    start = int(math.floor(samples[0]["el"]))
    for t in range(start, end + 1):
        while j + 1 < n and samples[j + 1]["el"] <= t:
            j += 1
        out.append(float(samples[j].get("power") or 0))
    return out


def best_efforts(powers: list[float], durations: Iterable[int] = CURVE_DURATIONS) -> list[Optional[float]]:
    """Best average power over each duration (None when the ride is shorter than it)."""
    pre = [0.0, *accumulate(powers)]
    n = len(powers)
    out: list[Optional[float]] = []
    for d in durations:
        if d > n:
            out.append(None)
            continue
        best = max(map(operator.sub, pre[d:], pre[:-d]))   # C speed: fine for 4 h rides
        out.append(round(best / d, 1))
    return out


def _ride_date(summary: dict, aid: str) -> date:
    st = summary.get("start")
    if st:
        return datetime.fromtimestamp(float(st)).date()
    return datetime.strptime(aid[:8], "%Y%m%d").date()


def ride_tss(summary: dict, seconds: int) -> float:
    if summary.get("tss") is not None:
        return float(summary["tss"])
    np_, ftp = summary.get("np") or summary.get("avg_power") or 0, summary.get("ftp") or 0
    if not (np_ and ftp):
        return 0.0
    return seconds * np_ * (np_ / ftp) / (ftp * 3600) * 100


def _base_workout_id(doc: dict) -> Optional[str]:
    """The library workout behind the ride's workout (a plan session keeps it in base_id)."""
    w = doc.get("workout") if isinstance(doc.get("workout"), dict) else {}
    b = (doc.get("summary") or {}).get("base_workout_id") or w.get("base_id")
    return b if isinstance(b, str) else None


def ride_record(aid: str, doc: dict) -> dict:
    """What the index keeps of one saved ride."""
    s = doc.get("summary") or {}
    powers = per_second(doc.get("samples") or [])
    secs = len(powers)
    return {
        "id": aid, "date": _ride_date(s, aid).isoformat(), "start": s.get("start"),
        "name": s.get("route_name") or "", "workout": s.get("workout"), "workout_id": s.get("workout_id"),
        "base_workout_id": _base_workout_id(doc),
        "seconds": int(s.get("moving_s") or s.get("elapsed_s") or secs),
        "distance_m": float(s.get("distance_m") or 0), "climbed_m": float(s.get("climbed_m") or 0),
        "tss": round(ride_tss(s, secs), 1), "np": s.get("np"), "ftp": s.get("ftp"),
        "weight_kg": float(s.get("weight_kg") or 0) or None,
        "curve": best_efforts(powers),
        "recording_id": s.get("recording_id"),
        "legacy_course": "finish_m" not in s and not s.get("repeat") and not s.get("race"),
        "out_and_back": bool(s.get("out_and_back")), "turned_at_m": s.get("turned_at_m"),
        "finish_m": s.get("finish_m"), "elapsed_s": s.get("elapsed_s"), "avg_power": s.get("avg_power"),
        # what goals & achievements (motivation.py) need besides the numbers above
        "route_id": s.get("route_id"), "workout_done": _workout_done(doc),
        "race": _race_brief(s.get("race")), "pacers": _pacer_brief(s.get("pacers")),
        "zones": _zone_seconds(s.get("zones")),
        "levels": progression.ride_levels(doc.get("samples") or [], s.get("ftp")),
        "endurance": _endurance(doc),
        "climbs": [{"id": c.get("id"), "name": c.get("name") or "", "category": c.get("category"),
                    "time_s": c.get("time_s"), "avg_power": c.get("avg_power")}
                   for c in (s.get("segments") or []) if c.get("category") != "Sprint" and c.get("time_s")],
    }


def _endurance(doc: dict) -> Optional[dict]:
    """A long ride's staying power (the Progress tab's endurance trend): the best 20 min after
    1000 / 2000 / 3000 kJ as % of FTP (durability.py), the pacing fade (pacing.py) and the
    Pw:HR decoupling; None for a ride under an hour."""
    s, samples = doc.get("summary") or {}, doc.get("samples") or []
    pc = s.get("pacing") or pacing.pacing(samples, s.get("segments"))
    if not pc:
        return None
    dur = s.get("durability") or durability.durability(samples, float(s.get("ftp") or 0)) or []
    return {"fade_pct": pc["fade_pct"], "verdict": pc["verdict"],
            "after_kj": {str(x["kj"]): x["pct_ftp"] for x in dur if x.get("pct_ftp") is not None},
            "decoupling_pct": s.get("decoupling_pct")}


def endurance_trend(rides: list[dict], today: date, days: int = 365) -> list[dict]:
    """The long rides of the last `days`, oldest first: date, name, time and their endurance."""
    since = (today - timedelta(days=days)).isoformat()
    return [{"id": r["id"], "date": r["date"], "name": r.get("name") or "", "seconds": r.get("seconds"),
             "kj": round((r.get("avg_power") or 0) * (r.get("seconds") or 0) / 1000) or None, **r["endurance"]}
            for r in rides if r.get("endurance") and r["date"] >= since]


def wkg_history(rides: list[dict], ftp: float, weight_kg: float, today: date) -> list[dict]:
    """FTP per kilo on each day it changed (each ride keeps the FTP and weight it was ridden
    with), oldest first, ending with today's settings: [{date, ftp, weight_kg, wkg}]."""
    out: list[dict] = []
    def add(day: str, f, w) -> None:
        if not f or not w:
            return
        p = {"date": day, "ftp": round(f), "weight_kg": round(float(w), 1), "wkg": round(f / w, 2)}
        if out and (out[-1]["ftp"], out[-1]["weight_kg"]) == (p["ftp"], p["weight_kg"]):
            return
        if out and out[-1]["date"] == day:
            out[-1] = p
        else:
            out.append(p)
    for r in sorted(rides, key=lambda r: (r["date"], r.get("start") or 0)):
        add(r["date"], r.get("ftp"), r.get("weight_kg"))
    add(today.isoformat(), ftp, weight_kg)
    return out


def climb_history(rides: list[dict], most: int = 20) -> list[dict]:
    """Each climb ridden on two rides or more (the same route, or a part of it): every effort's
    date, time and power, oldest first. The climbs ridden most recently come first."""
    groups: dict[tuple, dict] = {}
    for r in sorted(rides, key=lambda r: (r["date"], r.get("start") or 0)):
        base = str(r.get("route_id") or "").split(":part:")[0]
        for c in r.get("climbs") or []:
            if not base or c.get("id") is None:
                continue
            g = groups.setdefault((base, c["id"]), {"route_id": base, "climb_id": c["id"], "name": c["name"],
                                                     "category": c.get("category"), "route_name": "", "efforts": []})
            g["route_name"] = (r.get("name") or "").split(" (part")[0] or g["route_name"]
            g["efforts"].append({"id": r["id"], "date": r["date"], "time_s": c["time_s"], "avg_power": c.get("avg_power")})
    out = [g for g in groups.values() if len(g["efforts"]) >= 2]
    for g in out:
        g["best_s"] = min(e["time_s"] for e in g["efforts"])
    out.sort(key=lambda g: g["efforts"][-1]["date"], reverse=True)
    return out[:most]


def _zone_seconds(z) -> Optional[dict]:
    """Seconds in each power / HR zone from a ride summary's "zones" block (zones.py)."""
    if not isinstance(z, dict):
        return None
    out = {}
    for k in ("power", "hr"):
        v = z.get(k)
        secs = v.get("s") if isinstance(v, dict) else None
        ok = isinstance(secs, list) and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in secs)
        out[k] = [int(x) for x in secs] if ok else None
    return out


def _workout_done(doc: dict) -> bool:
    """A workout ridden to its end (at least 90 % of its planned time). A ramp test is ridden
    until the rider can't hold the step, so it is done once a step at or above FTP was ridden."""
    w = doc.get("workout") if isinstance(doc.get("workout"), dict) else None
    if not w:
        return False
    try:
        segs = w.get("segments") or []
        ivs = doc.get("intervals") or []
        if "builtin-ramp-test" in (w.get("id"), _base_workout_id(doc)):
            return any(0 <= int(iv.get("index", -1)) < len(segs)
                       and float(segs[int(iv["index"])].get("start") or 0) >= RAMP_DONE_FRACTION
                       and float(iv.get("duration_s") or 0) >= 30 for iv in ivs)
        planned = sum(float(seg.get("duration") or 0) for seg in segs)
        done = sum(float(iv.get("duration_s") or 0) for iv in ivs)
    except (TypeError, ValueError, AttributeError, KeyError):
        return False
    return planned > 0 and done >= 0.9 * planned


def _race_brief(r) -> Optional[dict]:
    """A race ride: finished (has a time), place and field size."""
    if not isinstance(r, dict):
        return None
    pos, of = r.get("pos"), r.get("of")
    return {"finished": r.get("time_s") is not None, "pos": pos if isinstance(pos, int) else None,
            "of": of if isinstance(of, int) else 0}


def _pacer_brief(p) -> Optional[dict]:
    """Rode with pacers: how many, and how many you were ahead of at the end (vs_s < 0)."""
    if not isinstance(p, list) or not p:
        return None
    beat = sum(1 for x in p if isinstance(x, dict) and isinstance(x.get("vs_s"), (int, float)) and x["vs_s"] < 0)
    return {"n": len(p), "beat": beat}


# -------------------------------------------------------------- the index --

# the training and motivation endpoints both update the index, each in a worker thread
_INDEX_LOCK = threading.Lock()


class TrainingIndex:
    """The per-ride cache under ~/.simbici/training/index.json."""

    def __init__(self, activities: Optional[Path] = None, path: Optional[Path] = None):
        self.activities = activities or config.activities_dir()
        self.path = path or training_dir() / "index.json"
        self.rides: dict[str, dict] = {}
        self.stats = {"read": 0, "dropped": 0, "rebuilt": False}

    def _load(self) -> bool:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if d.get("version") != INDEX_VERSION or d.get("durations") != CURVE_DURATIONS:
                return False
            self.rides = d["rides"]
            return isinstance(self.rides, dict)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False

    def _save(self) -> None:
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}-{threading.get_ident()}.part")
        tmp.write_text(json.dumps({"version": INDEX_VERSION, "durations": CURVE_DURATIONS, "rides": self.rides},
                                  separators=(",", ":")), encoding="utf-8")
        tmp.replace(self.path)

    def update(self) -> list[dict]:
        """Bring the index up to date with the activities folder; the rides, oldest first."""
        with _INDEX_LOCK:
            return self._update()

    def _update(self) -> list[dict]:
        if not self._load():
            self.rides = {}
            self.stats["rebuilt"] = True
        changed = False
        seen = set()
        for p in self.activities.glob("*.json"):
            aid = p.stem
            try:
                st = p.stat()
            except OSError:
                continue
            seen.add(aid)
            key = [st.st_mtime_ns, st.st_size]
            r = self.rides.get(aid)
            if r is not None and r.get("key") == key:
                continue
            try:
                rec = ride_record(aid, json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                rec = None          # unreadable (or mid-write): remembered so it isn't re-read each time
            self.rides[aid] = {"key": key, **(rec or {"id": aid, "bad": True})}
            self.stats["read"] += 1
            changed = True
        for aid in [a for a in self.rides if a not in seen]:
            del self.rides[aid]
            self.stats["dropped"] += 1
            changed = True
        if changed or self.stats["rebuilt"]:
            self._save()
        return sorted((r for r in self.rides.values() if not r.get("bad")), key=lambda r: (r["date"], r["id"]))


# ---------------------------------------------------------- power curve --

def power_curve(rides: list[dict], since: Optional[date] = None) -> list[dict]:
    """Per duration, the best power (and the best W/kg, each ride with its own weight) and
    the ride it came from."""
    out = []
    pool = [r for r in rides if since is None or r["date"] >= since.isoformat()]
    for i, d in enumerate(CURVE_DURATIONS):
        bw = bk = None
        for r in pool:
            v = r["curve"][i] if i < len(r.get("curve") or []) else None
            if v is None:
                continue
            if bw is None or v > bw[0]:
                bw = (v, r)
            if r.get("weight_kg"):
                k = v / r["weight_kg"]
                if bk is None or k > bk[0]:
                    bk = (k, r)
        out.append({"s": d, "w": round(bw[0]) if bw else None, "id": bw[1]["id"] if bw else None,
                    "date": bw[1]["date"] if bw else None,
                    "wkg": round(bk[0], 2) if bk else None, "wkg_id": bk[1]["id"] if bk else None})
    return out


# ------------------------------------------------------------------ FTP --

def cp_fit(points: list[tuple[int, float]]) -> Optional[tuple[float, float, float]]:
    """Critical power from (seconds, best watts): least squares on work = CP * t + W'.
    Returns (CP W, W' J, r^2) or None when the fit isn't usable."""
    if len(points) < 3:
        return None
    ts = [t for t, _ in points]
    ws = [t * p for t, p in points]
    n = len(points)
    mt, mw = sum(ts) / n, sum(ws) / n
    sxx = sum((t - mt) ** 2 for t in ts)
    if sxx <= 0:
        return None
    sxy = sum((t - mt) * (w - mw) for t, w in zip(ts, ws))
    cp = sxy / sxx
    wp = mw - cp * mt
    ss_tot = sum((w - mw) ** 2 for w in ws)
    ss_res = sum((w - (cp * t + wp)) ** 2 for t, w in zip(ts, ws))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return cp, wp, r2


def _src(r: dict) -> dict:
    return {"id": r["id"], "date": r["date"], "name": r.get("name", ""), "workout": r.get("workout")}


def estimate_ftp(rides: list[dict], ftp: float, today: date, window_days: int = RECENT_DAYS,
                 ftp_changed_at: Optional[float] = None) -> dict:
    """FTP estimates from the last window_days of rides, and the one to suggest (or None).

    * test: the latest FTP test workout in the window (ramp: 75 % of its best minute; 20 min
      test: 95 % of its best 20 min). A test may lower FTP as well as raise it.
    * 20min: 95 % of the best 20 min, counted only when it was a hard effort (at least 88 % of
      the current FTP: an endurance ride says nothing about threshold).
    * cp: a critical-power fit through the 3-20 min bests (FTP ~ CP), counted only when the
      3-5 min bests were hard (above FTP), the points fit a line well and W' is plausible.
    Ordinary rides only ever suggest raising FTP: an ERG sweet-spot session holds 90 % of FTP
    for 20 minutes by design, which must not read as a lower FTP.

    The test wins only while it is the latest word on FTP: not once FTP has changed since it
    (ftp_changed_at, the time of the last accepted change, or a different FTP ridden at the
    test), and not over a higher estimate from efforts ridden after it. Otherwise it counts like
    an ordinary ride (it may only raise FTP).
    """
    since = (today - timedelta(days=window_days)).isoformat()
    recent = [r for r in rides if r["date"] >= since and r["date"] <= today.isoformat()]
    methods = []
    ix = {d: i for i, d in enumerate(CURVE_DURATIONS)}

    tests = [r for r in recent if ftp_test_id(r)]
    test_ride = tests[-1] if tests else None
    if tests:
        r = tests[-1]
        kind, dur, k = TEST_WORKOUTS[ftp_test_id(r)]
        v = r["curve"][ix[dur]]
        if v:
            methods.append({"method": "test", "ftp": round(v * k),
                            "label": f"{'Ramp test: 75% of the best minute' if kind == 'ramp' else 'FTP test: 95% of the 20 min'} ({round(v)} W)",
                            "params": {"test": "ramp" if kind == "ramp" else "ftp", "w": round(v)},   # for translations
                            "rides": [_src(r)]})

    curve = power_curve(recent)
    b20 = curve[ix[1200]]
    if b20["w"] and b20["w"] >= 0.88 * ftp:
        src = next(r for r in recent if r["id"] == b20["id"])
        methods.append({"method": "20min", "ftp": round(b20["w"] * 0.95),
                        "label": f"95% of your best 20 min ({b20['w']} W)", "params": {"w": b20["w"]}, "rides": [_src(src)]})

    pts = [(c["s"], c["w"]) for c in curve if c["s"] in CP_DURATIONS and c["w"]]
    short = [w for s, w in pts if s <= 300]
    if len(pts) >= 4 and max(s for s, _ in pts) >= 720 and short and max(short) >= 1.05 * ftp:
        fit = cp_fit(pts)
        if fit and fit[2] >= 0.98 and 3000 <= fit[1] <= 50000 and fit[0] > 0:
            cp, wp, _ = fit
            ids = list(dict.fromkeys(c["id"] for c in curve if c["s"] in CP_DURATIONS and c["w"]))
            methods.append({"method": "cp", "ftp": round(cp), "cp": round(cp), "w_prime_kj": round(wp / 1000, 1),
                            "label": f"Critical power fit of your 3–20 min bests (CP {round(cp)} W, W′ {wp / 1000:.1f} kJ)",
                            "params": {"cp": round(cp), "wkj": round(wp / 1000, 1)},
                            "rides": [_src(r) for r in recent if r["id"] in ids]})

    suggested = None
    test = next((m for m in methods if m["method"] == "test"), None)
    if test and _test_is_stale(test_ride, ftp, ftp_changed_at):
        test = None            # FTP moved on since the test: it may still raise, never lower
    pool = methods
    if test:
        # a higher estimate from efforts ridden after the test beats it
        pool = [m for m in methods if m["method"] != "test" and m["ftp"] > test["ftp"]
                and any(x["date"] > test_ride["date"] for x in m["rides"])]
        if not pool:
            suggested = test
    if suggested is None:
        ups = [m for m in pool if m["ftp"] > ftp]
        if ups:   # the 20 min is the most direct; the fit when there is no 20 min effort
            suggested = next((m for m in ups if m["method"] == "20min"), ups[0])
    if suggested and abs(suggested["ftp"] - ftp) < max(3, 0.02 * ftp):
        suggested = None        # too small a change to bother the rider with
    return {"current": round(ftp), "window_days": window_days, "methods": methods,
            "suggested": dict(suggested) if suggested else None}


def _test_is_stale(r: dict, ftp: float, changed_at: Optional[float]) -> bool:
    """FTP has changed since this test ride: accepted later, or ridden at another FTP."""
    if changed_at is not None:
        start = r.get("start")
        if start is not None:
            try:
                if float(changed_at) >= float(start):
                    return True
            except (TypeError, ValueError):
                pass
        elif datetime.fromtimestamp(float(changed_at)).date().isoformat() >= r["date"]:
            return True
    at = r.get("ftp")
    return isinstance(at, (int, float)) and at > 0 and abs(at - ftp) >= max(3, 0.02 * ftp)


class FtpHistory:
    """~/.simbici/training/ftp.json: every accepted FTP change, and the estimate dismissed last."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path or training_dir() / "ftp.json"
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        self.changes: list[dict] = d.get("changes", []) if isinstance(d, dict) else []
        self.dismissed: Optional[int] = d.get("dismissed") if isinstance(d, dict) else None

    def save(self) -> None:
        self.path.write_text(json.dumps({"changes": self.changes, "dismissed": self.dismissed}, indent=1), encoding="utf-8")

    def accept(self, old: int, new: int, method: str = "", rides: Optional[list] = None, today: Optional[date] = None) -> dict:
        ch = {"date": (today or date.today()).isoformat(), "at": time.time(), "from": old, "to": new,
              "method": method, "rides": [r if isinstance(r, str) else r.get("id") for r in (rides or [])][:10]}
        self.changes.append(ch)
        self.dismissed = None
        self.save()
        return ch

    def dismiss(self, value: int) -> None:
        self.dismissed = int(value)
        self.save()


# ------------------------------------------------ fitness, fatigue, form --

def daily_tss(rides: list[dict]) -> dict[str, float]:
    out: dict[str, float] = {}
    for r in rides:
        out[r["date"]] = out.get(r["date"], 0.0) + float(r.get("tss") or 0)
    return out


def pmc(rides: list[dict], today: date, start: Optional[date] = None) -> list[dict]:
    """Performance management chart, one row per day from the first ride (or start) to today.

    CTL_d = CTL_{d-1} + (TSS_d - CTL_{d-1}) / 42 and ATL likewise over 7 days (the
    TrainingPeaks form of the exponentially weighted averages); TSB_d (form going into day d)
    = CTL_{d-1} - ATL_{d-1}, so a hard day today shows in tomorrow's form."""
    days = daily_tss(rides)
    if start is None:
        start = min((date.fromisoformat(d) for d in days), default=today)
    ctl = atl = 0.0
    out = []
    d = start
    while d <= today:
        tss = days.get(d.isoformat(), 0.0)
        tsb = ctl - atl
        ctl += (tss - ctl) / CTL_DAYS
        atl += (tss - atl) / ATL_DAYS
        out.append({"date": d.isoformat(), "tss": round(tss, 1), "ctl": round(ctl, 1), "atl": round(atl, 1),
                    "tsb": round(tsb, 1)})
        d += timedelta(days=1)
    return out


def weekly_totals(rides: list[dict], today: date, weeks: int = 12) -> list[dict]:
    """Monday-based weeks, oldest first, the current week last."""
    monday = today - timedelta(days=today.weekday())
    first = monday - timedelta(weeks=weeks - 1)
    out = [{"week": (first + timedelta(weeks=i)).isoformat(), "rides": 0, "seconds": 0, "distance_m": 0.0,
            "tss": 0.0, "climbed_m": 0.0, "power_zones": [], "hr_zones": []} for i in range(weeks)]
    for r in rides:
        d = date.fromisoformat(r["date"])
        if d < first or d > today:
            continue
        w = out[(d - first).days // 7]
        w["rides"] += 1
        w["seconds"] += int(r.get("seconds") or 0)
        w["distance_m"] += float(r.get("distance_m") or 0)
        w["tss"] += float(r.get("tss") or 0)
        w["climbed_m"] += float(r.get("climbed_m") or 0)
        for k in ("power", "hr"):   # summed zone by zone (Z1 with Z1... even if the zones changed)
            secs = (r.get("zones") or {}).get(k) or []
            tot = w[k + "_zones"]
            tot.extend([0] * (len(secs) - len(tot)))
            for i, x in enumerate(secs):
                tot[i] += x
    for w in out:
        w["distance_m"], w["tss"], w["climbed_m"] = round(w["distance_m"]), round(w["tss"]), round(w["climbed_m"])
    return out


def progress(settings, today: Optional[date] = None, index: Optional[TrainingIndex] = None) -> dict:
    """Everything the Progress tab shows, in one go."""
    today = today or date.today()
    t0 = time.perf_counter()
    idx = index or TrainingIndex()
    rides = idx.update()
    hist = FtpHistory()
    last = hist.changes[-1] if hist.changes and isinstance(hist.changes[-1], dict) else {}
    est = estimate_ftp(rides, settings.ftp_w, today, ftp_changed_at=last.get("at"))
    sug = est["suggested"]
    if sug and hist.dismissed == sug["ftp"]:
        est["suggested"] = None
        est["dismissed"] = sug["ftp"]
    chart = pmc(rides, today)
    # the rider type from the last 90 days' bests (all time if those lack a 5 s, 1 min or 5 min best)
    kind = rider_type.profile(power_curve(rides, today - timedelta(days=90)), settings.ftp_w, settings.rider_weight_kg) \
        or rider_type.profile(power_curve(rides), settings.ftp_w, settings.rider_weight_kg)
    return {
        "today": today.isoformat(), "rides": len(rides), "ftp": settings.ftp_w, "weight_kg": settings.rider_weight_kg,
        "curve": {"durations": CURVE_DURATIONS, "all": power_curve(rides),
                  "recent": power_curve(rides, today - timedelta(days=RECENT_DAYS)), "recent_days": RECENT_DAYS},
        "estimate": est, "ftp_history": hist.changes[-20:],
        "pmc": chart[-365:], "now": chart[-1] if chart else {"ctl": 0, "atl": 0, "tsb": 0},
        "weekly": weekly_totals(rides, today),
        "levels": progression.levels(rides, today),
        "rider_type": kind,
        "endurance": endurance_trend(rides, today),
        "climbs": climb_history(rides),
        "wkg": wkg_history(rides, settings.ftp_w, settings.rider_weight_kg, today),
        "index": {**idx.stats, "ms": round((time.perf_counter() - t0) * 1000)},
    }
