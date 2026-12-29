"""Durability: how much power is left once tired. For a long ride, the best 20-minute power
from the moment the work done passed 1000, 2000 and 3000 kJ, as a share of FTP (and of the
ride's own best 20 minutes). A long event (a gran fondo, a mountain day) is ridden on the
power left after hours of work, not on a fresh FTP: this is the number that falls first.
"""
from __future__ import annotations

from typing import Optional

THRESHOLDS_KJ = (1000, 2000, 3000)
WINDOW_S = 1200
MAX_STEP_S = 5.0          # a longer gap between samples (a pause) adds no work


def _best_window(times: list[float], power: list[float], start: int, window: float) -> Optional[float]:
    """The best mean power over `window` seconds of riding (by sample time) from index `start`;
    None if there are not that many seconds left."""
    best, j, area = None, start, 0.0
    # area[i..j): the work between samples i and j, each sample holding its power to the next
    for i in range(start, len(times)):
        while j < len(times) - 1 and times[j] - times[i] < window:
            area += power[j] * min(MAX_STEP_S, times[j + 1] - times[j])
            j += 1
        if times[j] - times[i] < window:
            break
        mean = area / (times[j] - times[i])
        if best is None or mean > best:
            best = mean
        if j > i:
            area -= power[i] * min(MAX_STEP_S, times[i + 1] - times[i])
    return best


def durability(samples: list[dict], ftp: float) -> Optional[list[dict]]:
    """[{kj, w, pct_ftp, pct_best}] for each threshold the ride passed with 20 minutes still to
    ride after it; None for a ride too short for the first."""
    times = [float(s.get("el", i)) for i, s in enumerate(samples)]
    power = [float(s.get("power") or 0) for s in samples]
    if len(times) < 2:
        return None
    fresh = _best_window(times, power, 0, WINDOW_S)
    out, kj, k = [], 0.0, 0
    for i in range(1, len(times)):
        kj += power[i - 1] * min(MAX_STEP_S, times[i] - times[i - 1]) / 1000.0
        while k < len(THRESHOLDS_KJ) and kj >= THRESHOLDS_KJ[k]:
            w = _best_window(times, power, i, WINDOW_S)
            if w is None:
                k = len(THRESHOLDS_KJ)
                break
            out.append({"kj": THRESHOLDS_KJ[k], "w": round(w),
                        "pct_ftp": round(100 * w / ftp) if ftp else None,
                        "pct_best": round(100 * w / fresh) if fresh else None})
            k += 1
        if k >= len(THRESHOLDS_KJ):
            break
    return out or None
