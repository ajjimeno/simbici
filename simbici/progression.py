"""Progression levels: how far your training has come in each kind of effort, 1-10 per zone
(like TrainerRoad's progression levels).

Each workout interval with a target counts in the zone its target falls in (as a share of the
ride's FTP), when it was ridden well: an execution score (execution.py) of 70 or more. A ride's
level in a zone grows with the time it spent there and with its longest interval there (two 20 min
sweet-spot intervals ~5.4, two of 40 min ~8.8, five 3 min VO2max ones ~5.3). Your level in a zone is
the best ride level of the last LOOKBACK_DAYS, fading FADE_PER_WEEK each week once it is over
FADE_AFTER_WEEKS old: what you can do now, not what you once did.

Old rides count too: the levels come from each ride's samples (their targets and workout segments).
"""
from __future__ import annotations

from datetime import date
from typing import Optional, Sequence

from . import execution

# name, %FTP from (inclusive), to (exclusive), minutes in zone for 10, longest interval for 10
ZONES = [
    ("endurance", 0.56, 0.76, 300, 180),
    ("tempo", 0.76, 0.88, 120, 60),
    ("sweet_spot", 0.88, 0.95, 100, 45),
    ("threshold", 0.95, 1.06, 70, 30),
    ("vo2max", 1.06, 1.21, 35, 8),
    ("anaerobic", 1.21, 9.99, 12, 2),
]
NAMES = [z[0] for z in ZONES]
GOOD = 70
MIN_INTERVAL_S = 20
LOOKBACK_DAYS = 90
FADE_AFTER_WEEKS = 2
FADE_PER_WEEK = 0.15


def zone_of(frac: float) -> Optional[tuple]:
    for z in ZONES:
        if z[1] <= frac < z[2]:
            return z
    return None


def level(total_s: float, longest_s: float, zone: tuple) -> float:
    """A ride's level (1-10, one decimal) for `total_s` seconds of good work in `zone`, the longest
    interval `longest_s`; 0 for none."""
    if total_s <= 0:
        return 0.0
    _, _, _, tmax, lmax = zone
    v = 10 * (0.6 * min(1.0, total_s / 60 / tmax) ** 0.7 + 0.4 * min(1.0, longest_s / 60 / lmax) ** 0.7)
    return round(max(1.0, min(10.0, v)), 1)


def ride_levels(samples: Sequence[dict], ftp: Optional[float]) -> dict:
    """{zone: level} for one ride's 1 s samples (each with "power", "target", "seg"); {} when it
    had no workout targets or no FTP."""
    if not ftp or ftp <= 0:
        return {}
    segs: dict[int, list] = {}
    for x in samples:
        s = x.get("seg", -1)
        if isinstance(s, int) and s >= 0:
            segs.setdefault(s, []).append(x)
    work: dict[str, list] = {}
    for ss in segs.values():
        tg = [x.get("target") for x in ss]
        timed = [t for t in tg if t]
        if len(timed) < MIN_INTERVAL_S:
            continue
        z = zone_of(sum(timed) / len(timed) / ftp)
        ex = execution.interval_score([x.get("power") or 0 for x in ss], tg)
        if z is None or not ex or ex["score"] < GOOD:
            continue
        w = work.setdefault(z[0], [0, 0])
        w[0] += len(timed)
        w[1] = max(w[1], len(timed))
    return {z[0]: level(*work[z[0]], z) for z in ZONES if z[0] in work}


def levels(rides: Sequence[dict], today: date) -> dict:
    """{zone: {"level": now, "best": the ride's own, "date": that ride's, "id"}} over the rides'
    "levels" (ride_record), or None for a zone with no good work in the last LOOKBACK_DAYS."""
    out: dict = {name: None for name in NAMES}
    for r in rides:
        lv = r.get("levels") or {}
        try:
            age = (today - date.fromisoformat(r["date"])).days
        except (KeyError, TypeError, ValueError):
            continue
        if age < 0 or age > LOOKBACK_DAYS:
            continue
        fade = max(0.0, age / 7 - FADE_AFTER_WEEKS) * FADE_PER_WEEK
        for name, v in lv.items():
            if name not in out or not isinstance(v, (int, float)) or v <= 0:
                continue
            now = round(max(1.0, v - fade), 1)
            if out[name] is None or now > out[name]["level"]:
                out[name] = {"level": now, "best": v, "date": r["date"], "id": r.get("id")}
    return out
