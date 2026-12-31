"""Pacing: how the power held up over a long ride. The ride's moving time cut in three, the
average power in each third, and how much the last third gave against the first; with two
climbs or more, the first climb's power against the last's. A long day is won by riding the
first hours a little easier than they feel: a big fade says the start was too hard.
"""
from __future__ import annotations

from typing import Optional

MIN_S = 3600              # shorter rides: no pacing to speak of
MAX_STEP_S = 5.0          # a longer gap between samples (a pause) counts no time
EVEN_PCT = 5              # within this of the first third: even
CLIMB_MIN_M = 1000        # climbs at least this long count for the climbs' fade


def verdict(fade_pct: float) -> str:
    """"even", "faded" (the last third this much weaker), "faded_hard" (twice that) or
    "stronger" (a negative split)."""
    if fade_pct <= -2 * EVEN_PCT:
        return "faded_hard"
    if fade_pct <= -EVEN_PCT:
        return "faded"
    if fade_pct >= EVEN_PCT:
        return "stronger"
    return "even"


def pacing(samples: list[dict], segments: Optional[list[dict]] = None) -> Optional[dict]:
    """{thirds_w, fade_pct, verdict, climbs?: {first, last, first_w, last_w, fade_pct}};
    None for a ride under an hour or with no power."""
    if len(samples) < 2:
        return None
    # each sample holds its power to the next one: weigh it by that time (pauses left out)
    steps = []
    for a, b in zip(samples, samples[1:]):
        dt = min(MAX_STEP_S, max(0.0, float(b.get("el", 0)) - float(a.get("el", 0))))
        if dt > 0:
            steps.append((dt, float(a.get("power") or 0)))
    total = sum(dt for dt, _ in steps)
    if total < MIN_S:
        return None
    thirds, t, k = [[0.0, 0.0] for _ in range(3)], 0.0, 0
    for dt, w in steps:
        while dt > 0:
            edge = total * (k + 1) / 3
            part = min(dt, edge - t) if k < 2 else dt
            thirds[k][0] += part
            thirds[k][1] += part * w
            t += part
            dt -= part
            if k < 2 and t >= edge - 1e-9:
                k += 1
    watts = [round(e / s) if s else 0 for s, e in thirds]
    if not watts[0]:
        return None
    fade = round(100 * (watts[2] - watts[0]) / watts[0])      # whole percent: the verdict is read from what is shown
    out = {"thirds_w": watts, "fade_pct": fade, "verdict": verdict(fade)}
    climbs = [c for c in (segments or []) if c.get("category") != "Sprint"
              and c.get("length_m", 0) >= CLIMB_MIN_M and c.get("avg_power")]
    if len(climbs) >= 2:
        a, b = climbs[0], climbs[-1]
        out["climbs"] = {"first": a["name"], "last": b["name"], "first_id": a["id"], "last_id": b["id"],
                         "first_w": a["avg_power"], "last_w": b["avg_power"],
                         "fade_pct": round(100 * (b["avg_power"] - a["avg_power"]) / a["avg_power"])}
    return out
