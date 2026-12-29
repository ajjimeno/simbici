"""How long a route will take you, and what to eat on it: a steady-state pacing estimate.

The rider holds a share of FTP (``pct``) on climbs (grade 2 % or more), a little less (90 % of it)
on the flat, and soft-pedals descents (20 % of it) at no more than DESCENT_CAP (bends, brakes).
Each stretch of about STEP_M is ridden at the steady speed for its grade and height (thinner air
up high: physics.BikeModel), so the times come out a little short of a real ride's (starts,
corners, stops): it is riding time; rest stops come on top.

Energy: the work done (kJ) is about what the body burns in kcal (it turns ~24 % of food energy
into work and 1 kcal is 4.18 kJ: the two roughly cancel). Fuel: 60-90 g of carbohydrate per hour
is what long rides call for (sports nutrition guidance); CARBS_G_H is the middle of it.
"""
from __future__ import annotations

from typing import Optional, Sequence

from .physics import BikeModel, horizontal_speed

STEP_M = 50.0
CLIMB_GRADE = 2.0
DESCENT_GRADE = -2.0
FLAT_SHARE = 0.9
DESCENT_SHARE = 0.2
DESCENT_CAP = 55 / 3.6        # m/s
CARBS_G_H = (60, 90)

# Aerobic power at altitude, as a share of sea level's, x = height in km (Bassett et al. 1999,
# "Comparing cycling world hour records, 1967-1996", Med Sci Sports Exerc 31(11)): someone
# living low and up there for 1-7 days, or acclimatised by weeks there. At 2.5 km: 84 % / 88 %.
ALTITUDE = {
    "low": lambda x: 0.178 * x ** 3 - 1.43 * x ** 2 - 4.07 * x + 100.0,
    "acclimatised": lambda x: -1.12 * x ** 2 - 1.90 * x + 99.9,
}


def altitude_share(ele_m: float, mode: Optional[str]) -> float:
    """The share of sea-level power a rider holds at ``ele_m`` (1.0 for mode None / "off" and below 500 m)."""
    f = ALTITUDE.get(mode or "")
    if f is None or ele_m < 500:
        return 1.0
    x = min(5.0, ele_m / 1000.0)
    return max(0.5, min(1.0, f(x) / f(0.0)))


def _speed(bike: BikeModel, power: float, grade: float, ele: float, cache: dict) -> float:
    key = (round(power), round(grade, 1), round(ele, -1))
    v = cache.get(key)
    if v is None:
        v = cache[key] = bike.steady_speed(power, grade, ele)
    return v


def estimate(points: Sequence[Sequence[float]], bike: BikeModel, ftp: float, pct: float,
             climbs: Optional[list] = None, altitude: Optional[str] = None) -> dict:
    """{"time_s", "kj", "kcal", "carbs_g": [lo, hi], "climbs": [{id, time_s, power_w}],
    "power_w", "pct", "altitude_loss"} for [lat, lon, ele, dist] points ridden at ``pct``
    (0..1.5) of ``ftp`` (at sea level: ``altitude`` "low" / "acclimatised" holds less up high)."""
    p_climb = max(1.0, ftp * pct)
    t = kj = 0.0
    cache: dict = {}
    at = []                                  # (distance, time, kJ) at each step: the climbs' times and power
    i = 0
    d_end = points[-1][3] if points else 0.0
    d = 0.0
    while d < d_end - 1e-6 and len(points) > 1:
        d1 = min(d_end, d + STEP_M)
        while i + 1 < len(points) - 1 and points[i + 1][3] <= d:
            i += 1
        j = i
        while j + 1 < len(points) - 1 and points[j + 1][3] < d1:
            j += 1
        a, b = points[i], points[min(j + 1, len(points) - 1)]
        run = max(1e-6, b[3] - a[3])
        grade = max(-25.0, min(25.0, (b[2] - a[2]) / run * 100.0))
        ele = (a[2] + b[2]) / 2
        if grade >= CLIMB_GRADE:
            power = p_climb
        elif grade <= DESCENT_GRADE:
            power = p_climb * DESCENT_SHARE
        else:
            power = p_climb * FLAT_SHARE
        power *= altitude_share(ele, altitude)
        v = _speed(bike, power, grade, ele, cache)
        if grade <= DESCENT_GRADE:
            v = min(v, DESCENT_CAP)
        dt = (d1 - d) / max(0.5, horizontal_speed(v, grade))
        at.append((d, t, kj))
        t += dt
        kj += power * dt / 1000.0
        d = d1
    at.append((d_end, t, kj))

    def time_at(x: float, k: int = 1) -> float:
        lo, hi = 0, len(at) - 1
        while lo < hi:                        # the first step at or past x
            mid = (lo + hi) // 2
            if at[mid][0] < x:
                lo = mid + 1
            else:
                hi = mid
        if lo == 0:
            return at[0][k]
        a0, a1 = at[lo - 1], at[lo]
        d0, d1_ = a0[0], a1[0]
        return a0[k] + (a1[k] - a0[k]) * ((x - d0) / (d1_ - d0) if d1_ > d0 else 0.0)

    out_climbs = []
    for c in climbs or []:
        ct = time_at(c["end_m"]) - time_at(c["start_m"])
        ckj = time_at(c["end_m"], 2) - time_at(c["start_m"], 2)
        out_climbs.append({"id": c["id"], "name": c.get("name"), "start_m": c["start_m"], "end_m": c["end_m"],
                           "gain_m": c.get("gain_m"), "time_s": round(ct),
                           "power_w": round(ckj * 1000.0 / ct) if ct > 0 else None})
    h = t / 3600.0
    top = max((p[2] for p in points), default=0.0)
    return {"altitude_loss": round(1.0 - altitude_share(top, altitude), 3), "top_m": round(top),"pct": round(pct, 2), "power_w": round(p_climb), "time_s": round(t), "kj": round(kj),
            "kcal": round(kj), "carbs_g": [round(CARBS_G_H[0] * h), round(CARBS_G_H[1] * h)],
            "climbs": out_climbs}


def power_for(points: Sequence[Sequence[float]], bike: BikeModel, hours: float,
              climbs: Optional[list] = None, altitude: Optional[str] = None) -> Optional[dict]:
    """The climbing power (W) that rides ``points`` in ``hours`` of riding (the same pacing as
    estimate: flats at 90 % of it, descents easy), with that estimate; None when it is out of
    reach of 40-600 W."""
    target = hours * 3600.0
    lo, hi = 40.0, 600.0
    if estimate(points, bike, 1.0, hi, None, altitude)["time_s"] > target or estimate(points, bike, 1.0, lo, None, altitude)["time_s"] < target:
        return None
    for _ in range(24):
        mid = (lo + hi) / 2
        if estimate(points, bike, 1.0, mid, None, altitude)["time_s"] > target:
            lo = mid
        else:
            hi = mid
    out = estimate(points, bike, 1.0, hi, climbs, altitude)
    out["power_w"] = round(hi)
    return out
