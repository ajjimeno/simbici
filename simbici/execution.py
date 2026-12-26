"""How well a workout was ridden: an execution score of 0-100 for each interval and for the whole
workout (like Rouvy's Workout Execution Score or TrainerRoad's ratings).

An interval's score mixes two things:
- time in range (60 %): the share of its seconds whose power, smoothed over 3 s so a pedal
  stroke's noise doesn't count, is within 10 % of the target (or 15 W, for easy targets). The
  first seconds after a change of target are let off (legs and trainers take a moment);
- accuracy (40 %): how close the interval's average came to its average target; 25 % off or
  more scores 0.
The workout's score is the intervals' mean, weighted by their duration and target watts: the
hard minutes count more than the recoveries. Free-ride segments (no target) are left out.
"""
from __future__ import annotations

from typing import Optional, Sequence

SMOOTH_S = 3
GRACE_S = 5
TOL = 0.10
TOL_MIN_W = 15.0
ACC_ZERO = 0.25


def _smooth(powers: Sequence[float], k: int = SMOOTH_S) -> list[float]:
    out, acc = [], 0.0
    for i, p in enumerate(powers):
        acc += p
        if i >= k:
            acc -= powers[i - k]
        out.append(acc / min(i + 1, k))
    return out


def interval_score(powers: Sequence[float], targets: Sequence[Optional[float]]) -> Optional[dict]:
    """{"score": 0..100, "in_range": 0..100 (% of seconds)} for one interval's 1 s samples, or
    None when it has no target."""
    pairs = [(p, t) for p, t in zip(_smooth(list(powers)), targets)]
    timed = [(p, t) for p, t in pairs if t]
    if not timed:
        return None
    grace = min(GRACE_S + SMOOTH_S - 1, len(timed) // 4)   # (the smoothing lags too)
    judged = timed[grace:] or timed
    ok = sum(1 for p, t in judged if abs(p - t) <= max(TOL * t, TOL_MIN_W))
    in_range = ok / len(judged)
    raw = [p for p, t in zip(powers, targets) if t]
    avg_p = sum(raw) / len(raw)
    avg_t = sum(t for _, t in timed) / len(timed)
    acc = max(0.0, 1.0 - abs(avg_p / avg_t - 1.0) / ACC_ZERO)
    return {"score": round(100 * (0.6 * in_range + 0.4 * acc)), "in_range": round(100 * in_range)}


def workout_score(intervals: Sequence[dict]) -> Optional[dict]:
    """{"score", "in_range"} over a workout's intervals (each with "score", "in_range",
    "duration_s", "target_w"), weighted by duration x target; None when none had a target."""
    rated = [x for x in intervals if x.get("score") is not None and x.get("target_w")]
    if not rated:
        return None
    w = [max(1, x.get("duration_s") or 0) * x["target_w"] for x in rated]
    tot = sum(w)
    return {"score": round(sum(x["score"] * k for x, k in zip(rated, w)) / tot),
            "in_range": round(sum(x["in_range"] * k for x, k in zip(rated, w)) / tot)}


def grade(score: Optional[float]) -> Optional[str]:
    """A word for a score: "excellent" (90+), "good" (75+), "fair" (55+), else "hard"."""
    if score is None:
        return None
    return "excellent" if score >= 90 else "good" if score >= 75 else "fair" if score >= 55 else "hard"
