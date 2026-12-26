"""Climb and sprint segments: find them on a route, time them on every ride, keep personal bests.

Climbs are found from the route's elevation profile, so any GPX gets them without setup.
A climb is a stretch that keeps gaining height, allowing short dips and flat bits, that is
long and steep enough to matter (categorised like the usual 4 / 3 / 2 / 1 / HC scale from
length x gradient). Segment ids come from the climb's start and end distances, so the same
climb on the same route always has the same id, including on the way up an out-and-back.

Sprints (find_sprints) are the flattest, straightest 500 m of road away from the climbs: a
few per route, far apart, with ids "s<start>-<end>" and category "Sprint". They are timed,
compared and kept like the climbs.
"""
from __future__ import annotations

import bisect
import json
import math
from pathlib import Path
from typing import Optional

MIN_GAIN_M = 25.0        # smaller rises are rollers, not climbs
MIN_LENGTH_M = 400.0
MIN_GRADE = 2.5          # average %, over the whole climb
# ...or a long, gentle one: this much height at this average (a pass with a flat middle, like
# the Pacific Grade from Lake Alpine: 226 m over 9.8 km)
LONG_GAIN_M, LONG_MIN_GRADE = 150.0, 2.0

# (score = length_m x average grade %) -> category, the usual scale
CATEGORIES = [(80000, "HC"), (64000, "Cat 1"), (32000, "Cat 2"), (16000, "Cat 3"), (8000, "Cat 4")]


def _category(length_m: float, grade: float) -> str:
    score = length_m * grade
    for threshold, name in CATEGORIES:
        if score >= threshold:
            return name
    return "Uncategorised"


def find_climbs(points: list) -> list[dict]:
    """Climbs on a profile of [lat, lon, ele, dist] points, in route order."""
    if len(points) < 2:
        return []
    ele = [p[2] for p in points]
    dist = [p[3] for p in points]
    climbs = []
    start = top = 0
    for i in range(1, len(points)):
        if ele[i] > ele[top]:
            top = i
            continue
        gain = ele[top] - ele[start]
        # a dip big enough to end the climb: over 15 m (more on a big climb: a third of the
        # height gained, but never more than 40 m)
        if ele[top] - ele[i] > max(15.0, min(40.0, gain / 3)):
            _maybe_add(climbs, points, start, top)
            start = top = i
        elif ele[i] < ele[start]:
            start = top = i          # still going down: the climb hasn't started yet
    _maybe_add(climbs, points, start, top)
    for n, c in enumerate(climbs, 1):
        c["name"] = f"Climb {n}" if len(climbs) > 1 else "The climb"
    return climbs


def _maybe_add(climbs: list, points: list, s: int, t: int) -> None:
    if t <= s:
        return
    # trim the flat run-in: start where the road really begins to rise
    while s < t - 1 and points[s + 1][2] - points[s][2] <= 0.01 * (points[s + 1][3] - points[s][3]):   # < 1%
        s += 1
    d0, d1 = points[s][3], points[t][3]
    length, gain = d1 - d0, points[t][2] - points[s][2]
    if length < MIN_LENGTH_M or gain < MIN_GAIN_M:
        return
    grade = gain / length * 100
    if grade < MIN_GRADE and not (gain >= LONG_GAIN_M and grade >= LONG_MIN_GRADE):
        return
    # steepest 200 m, for the description
    steep = 0.0
    j = s
    for i in range(s, t + 1):
        while points[i][3] - points[j][3] > 200:
            j += 1
        if points[i][3] - points[j][3] >= 100:
            steep = max(steep, (points[i][2] - points[j][2]) / (points[i][3] - points[j][3]) * 100)
    climbs.append({
        "id": f"{round(d0)}-{round(d1)}", "start_m": round(d0, 1), "end_m": round(d1, 1),
        "length_m": round(length), "gain_m": round(gain), "avg_grade": round(grade, 1),
        "max_grade": round(max(steep, grade), 1), "category": _category(length, grade),
        "top_ele": round(points[t][2]),
    })


# ----------------------------------------------------------------- sprints --
SPRINT_M = 500.0
SPRINT_MAX_GRADE = 1.5     # average |%| over the sprint
SPRINT_MAX_RISE = 8.0      # highest minus lowest point on it (m): no hump
SPRINT_MAX_BEND = 12.0     # how far the road strays from a straight line (m)
SPRINT_GAP_M = 4000.0      # between two sprints' starts
SPRINT_MAX = 3
SPRINT_CLEAR_M = 200.0     # away from a climb's ends
SPRINT_FROM_M = 500.0      # not in the first metres (the start's arch, warming up)


def find_sprints(points: list, climbs: Optional[list] = None) -> list[dict]:
    """Sprints on a profile of [lat, lon, ele, dist] points, in route order."""
    if len(points) < 2 or points[-1][3] < SPRINT_FROM_M + SPRINT_M + SPRINT_CLEAR_M:
        return []
    lat0 = math.radians(points[0][0])
    xy = [(p[1] * 111320.0 * math.cos(lat0), p[0] * 110540.0) for p in points]
    busy = [(c["start_m"] - SPRINT_CLEAR_M, c["end_m"] + SPRINT_CLEAR_M) for c in climbs or []]
    end_max = points[-1][3] - SPRINT_CLEAR_M
    cands = []
    j = 0
    for i in range(len(points)):
        d0 = points[i][3]
        if d0 < SPRINT_FROM_M:
            continue
        j = max(j, i + 1)
        while j < len(points) and points[j][3] - d0 < SPRINT_M:
            j += 1
        if j >= len(points) or points[j][3] > end_max:
            break
        d1 = points[j][3]
        if any(a < d1 and d0 < b for a, b in busy):
            continue
        eles = [p[2] for p in points[i:j + 1]]
        grade = (eles[-1] - eles[0]) / (d1 - d0) * 100
        if abs(grade) > SPRINT_MAX_GRADE or max(eles) - min(eles) > SPRINT_MAX_RISE:
            continue
        (ax, ay), (bx, by) = xy[i], xy[j]
        chord = math.hypot(bx - ax, by - ay)
        if chord < 0.8 * (d1 - d0):
            continue
        bend = max(abs((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / chord for x, y in xy[i:j + 1])
        if bend > SPRINT_MAX_BEND:
            continue
        cands.append((abs(grade) + bend / 10, i, j, grade))
    picked = []
    for _, i, j, grade in sorted(cands):
        if len(picked) == SPRINT_MAX:
            break
        if all(abs(points[i][3] - points[k][3]) >= SPRINT_GAP_M for k, _, _ in picked):
            picked.append((i, j, grade))
    out = []
    for n, (i, j, grade) in enumerate(sorted(picked), 1):
        d0, d1 = points[i][3], points[j][3]
        out.append({
            "id": f"s{round(d0)}-{round(d1)}", "name": f"Sprint {n}" if len(picked) > 1 else "The sprint",
            "start_m": round(d0, 1), "end_m": round(d1, 1), "length_m": round(d1 - d0),
            "gain_m": round(max(0.0, points[j][2] - points[i][2])), "avg_grade": round(grade, 1),
            "max_grade": round(grade, 1), "category": "Sprint", "top_ele": round(points[j][2]),
        })
    return out


# ------------------------------------------------------------------ timing --
def _time_at(t: list[float], d: list[float], x: float) -> Optional[float]:
    """When a ride's (t, d) track first reached distance x."""
    if not d or x > d[-1]:
        return None
    i = bisect.bisect_left(d, x)
    if i == 0:
        return t[0]
    if d[i] == d[i - 1]:
        return t[i]
    return t[i - 1] + (t[i] - t[i - 1]) * (x - d[i - 1]) / (d[i] - d[i - 1])


def _track(samples: list[dict]) -> tuple[list[float], list[float]]:
    t, d, best = [0.0], [0.0], 0.0
    for x in samples:
        if "el" not in x or "dist" not in x or x["el"] <= t[-1]:
            continue
        best = max(best, x["dist"])
        t.append(x["el"]); d.append(best)
    return t, d


def _best_crossing(t: list[float], d: list[float], c: dict, lap_m: Optional[float]):
    """(t0, t1, efforts) of the fastest time up climb `c`: on a loop route (lap_m) every
    lap's crossing counts (efforts: how many laps rode it), otherwise the first one."""
    best, n = None, 0
    laps = int(d[-1] // lap_m) + 1 if lap_m and lap_m > 0 and d else 1
    for k in range(laps):
        off = k * lap_m if lap_m else 0.0
        t0, t1 = _time_at(t, d, c["start_m"] + off), _time_at(t, d, c["end_m"] + off)
        if t0 is None or t1 is None or t1 <= t0:
            continue
        n += 1
        if best is None or t1 - t0 < best[1] - best[0]:
            best = (t0, t1)
    return None if best is None else (*best, n)


def time_segments(samples: list[dict], climbs: list[dict], lap_m: Optional[float] = None) -> list[dict]:
    """Times for each climb this ride completed, with average power / HR on it. On a loop
    route (lap_m = its length) each climb is timed on every lap and the best lap is kept
    (``efforts``: how many times it was ridden, when more than once)."""
    t, d = _track(samples)
    out = []
    for c in climbs:
        crossing = _best_crossing(t, d, c, lap_m)
        if crossing is None:
            continue
        t0, t1, efforts = crossing
        on = [x for x in samples if t0 <= x.get("el", -1) <= t1]
        pw = [x["power"] for x in on if "power" in x]
        hr = [x["hr"] for x in on if x.get("hr")]
        out.append({"id": c["id"], "name": c["name"], "category": c["category"],
                    "length_m": c["length_m"], "avg_grade": c["avg_grade"],
                    "time_s": round(t1 - t0, 1),
                    "avg_power": round(sum(pw) / len(pw)) if pw else 0,
                    "avg_hr": round(sum(hr) / len(hr)) if hr else 0,
                    "vam": round(c["gain_m"] / (t1 - t0) * 3600) if t1 > t0 else 0,
                    **({"speed_kmh": round(c["length_m"] / (t1 - t0) * 3.6, 1)} if c.get("category") == "Sprint" else {}),
                    **({"efforts": efforts} if efforts > 1 else {})})
    return out


def best_times(activities_dir: Path, route_id: str, climbs: list[dict], exclude: str = "",
               part_from: float = 0.0) -> dict[str, dict]:
    """Personal best per climb on this route: {climb id: {time_s, activity_id, shift}}.

    Rides of the whole route and of any part of it (route.part_of: "<id>:part:...", their
    summary's "part" [from, to]) count alike: a climb keeps its id. ``route_id`` is the whole
    route's and ``part_from`` where the ride being set up starts on it; ``shift`` turns this
    ride's distances into the best ride's (its distance = ours + shift)."""
    best: dict[str, dict] = {}
    ids = {c["id"] for c in climbs}
    for p in activities_dir.glob("*.json"):
        if p.stem == exclude:
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            s = doc["summary"]
        except (ValueError, KeyError, OSError):
            continue
        rid = s.get("route_id")
        if rid != route_id and not (isinstance(rid, str) and rid.startswith(f"{route_id}:part:")):
            continue
        part = s.get("part") if isinstance(s.get("part"), list) else None
        pb_from = float(part[0]) if part else 0.0
        results = s.get("segments")
        if results is None:                       # rides saved before segments existed (whole routes)
            if rid != route_id:
                continue
            results = time_segments(doc.get("samples", []), [dict(c, start_m=c["start_m"] + part_from,
                                                                  end_m=c["end_m"] + part_from) for c in climbs])
        for r in results:
            if r["id"] in ids and (r["id"] not in best or r["time_s"] < best[r["id"]]["time_s"]):
                best[r["id"]] = {"time_s": r["time_s"], "activity_id": s.get("id", p.stem),
                                 "shift": round(part_from - pb_from, 1)}
    return best


class SegmentTracker:
    """Live climb info during a ride: which climb you're on or heading to, and how your
    time on it compares with your best, metre by metre."""

    def __init__(self, climbs: list[dict], bests: dict[str, dict], load_track,
                 lap_m: Optional[float] = None):
        self.climbs = climbs
        self.lap_m = lap_m if lap_m and lap_m > 0 else None    # loop routes: climbs come round again
        self.end_m: Optional[float] = None   # where the ride ends: no "next climb" past it
        self.bests = bests
        self._load_track = load_track     # activity id -> (t, d) track, or None
        self._tracks: dict[str, Optional[tuple]] = {}
        self._entered: dict[tuple, float] = {}   # (climb id, lap) -> your elapsed time at its start

    def _pb_track(self, aid: str):
        if aid not in self._tracks:
            self._tracks[aid] = self._load_track(aid)
        return self._tracks[aid]

    def state(self, elapsed: float, distance: float) -> Optional[dict]:
        if not self.climbs:
            return None
        lap = 0
        if self.lap_m:
            lap, distance = divmod(distance, self.lap_m)
        cur = next((c for c in self.climbs if c["start_m"] <= distance < c["end_m"]), None)
        if cur is None:
            nxt = next((c for c in self.climbs if c["start_m"] > distance), None)
            ahead = None if nxt is None else nxt["start_m"] - distance
            if nxt is None and self.lap_m:           # the first climb of the next lap
                nxt = self.climbs[0]
                ahead = nxt["start_m"] + self.lap_m - distance
            if nxt is None:
                return None
            if self.end_m is not None and lap * (self.lap_m or 0) + distance + ahead > self.end_m:
                return None                              # the ride ends before it
            return {"phase": "next", "id": nxt["id"], "name": nxt["name"], "category": nxt["category"],
                    "length_m": nxt["length_m"], "avg_grade": nxt["avg_grade"],
                    "in_m": round(ahead), "index": self.climbs.index(nxt) + 1,
                    "count": len(self.climbs),
                    "pb_s": self.bests.get(nxt["id"], {}).get("time_s")}
        t_in = elapsed - self._entered.setdefault((cur["id"], lap), elapsed)
        out = {"phase": "on", "id": cur["id"], "name": cur["name"], "category": cur["category"],
               "length_m": cur["length_m"], "avg_grade": cur["avg_grade"],
               "to_top_m": round(cur["end_m"] - distance), "time_s": round(t_in, 1),
               "index": self.climbs.index(cur) + 1, "count": len(self.climbs), "pb_s": None, "vs_pb_s": None}
        pb = self.bests.get(cur["id"])
        if pb:
            out["pb_s"] = pb["time_s"]
            tr = self._pb_track(pb["activity_id"])
            if tr:
                k = pb.get("shift", 0.0)          # the best ride rode another part of the route
                a, b = _time_at(*tr, cur["start_m"] + k), _time_at(*tr, distance + k)
                if a is not None and b is not None:
                    out["vs_pb_s"] = round(t_in - (b - a), 1)
        return out


def load_track(activities_dir: Path, activity_id: str):
    try:
        return _track(json.loads((activities_dir / f"{activity_id}.json").read_text(encoding="utf-8")).get("samples", []))
    except (ValueError, OSError):
        return None
