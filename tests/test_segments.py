"""Climb segments: detection, timing, personal bests and the live comparison."""
import json

import pytest

from simbici import segments
from simbici.segments import SegmentTracker, find_climbs, time_segments


def profile(parts, step=20.0):
    """[lat, lon, ele, dist] points from (length_m, grade %) pieces."""
    pts, d, e = [[0, 0, 100.0, 0.0]], 0.0, 100.0
    for length, grade in parts:
        for _ in range(int(length / step)):
            d += step; e += step * grade / 100
            pts.append([0, 0, round(e, 2), round(d, 1)])
    return pts


def test_finds_climbs_and_ignores_rollers():
    pts = profile([(1000, 0), (3000, 6), (500, -1), (2000, 7), (1500, -5), (600, 2), (300, -2), (2000, 4.5)])
    cs = find_climbs(pts)
    # small dips (5 m, 6 m) don't end a climb; the 75 m descent does
    assert len(cs) == 2
    a, b = cs
    assert a["start_m"] == pytest.approx(1000, abs=25) and a["end_m"] == pytest.approx(6500, abs=25)
    assert a["gain_m"] == pytest.approx(180 + 140 - 5, abs=3)
    assert a["category"] == "Cat 3" and a["max_grade"] >= 6.9
    assert b["length_m"] == pytest.approx(2900, abs=50)                      # 600 m @ 2%, a dip, 2 km @ 4.5%
    assert b["avg_grade"] == pytest.approx((12 - 6 + 90) / 2900 * 100, abs=0.2)
    assert [c["name"] for c in cs] == ["Climb 1", "Climb 2"]
    assert find_climbs(profile([(5000, 1)])) == []          # too gentle
    assert find_climbs(profile([(5000, 2.2)])) == []        # gentle, and only 110 m: a drag, not a climb
    long = find_climbs(profile([(9000, 2.2)]))               # gentle, but 198 m: a pass (Pacific Grade West)
    assert len(long) == 1 and long[0]["gain_m"] == pytest.approx(198, abs=2)
    assert find_climbs(profile([(12000, 1.8)])) == []       # 216 m, but too gentle all the same
    assert find_climbs(profile([(300, 8)])) == []           # too short
    assert find_climbs(profile([(20000, 7)]))[0]["category"] == "HC"
    assert find_climbs(profile([(20000, 7)]))[0]["name"] == "The climb"


def ride(speed_flat=10.0, speed_up=4.0, pts=None):
    """Samples riding a profile: slower on the climbs."""
    out, t, prev = [], 0.0, pts[0]
    for p in pts[1:]:
        g = (p[2] - prev[2]) / (p[3] - prev[3]) * 100
        t += (p[3] - prev[3]) / (speed_up if g > 1 else speed_flat)
        out.append({"el": round(t, 1), "dist": p[3], "power": 250 if g > 1 else 150, "hr": 150})
        prev = p
    return out


def test_time_segments_and_bests(tmp_path):
    pts = profile([(1000, 0), (2000, 6), (1000, 0)])
    cs = find_climbs(pts)
    slow, fast = ride(speed_up=4.0, pts=pts), ride(speed_up=5.0, pts=pts)
    r = time_segments(slow, cs)[0]
    assert r["time_s"] == pytest.approx(500, abs=6) and r["avg_power"] == pytest.approx(250, abs=5)
    assert r["vam"] == pytest.approx(120 / 500 * 3600, rel=0.03)
    assert time_segments(slow[:40], cs) == []              # didn't reach the top
    for aid, samples in (("20261201-080000", slow), ("20261202-080000", fast)):
        (tmp_path / f"{aid}.json").write_text(json.dumps(
            {"summary": {"id": aid, "route_id": "r"}, "samples": samples}), encoding="utf-8")     # old file: no "segments"
    (tmp_path / "20261203-080000.json").write_text(json.dumps(
        {"summary": {"id": "20261203-080000", "route_id": "other"}, "samples": fast}), encoding="utf-8")
    best = segments.best_times(tmp_path, "r", cs)
    assert best[cs[0]["id"]]["activity_id"] == "20261202-080000"
    assert best[cs[0]["id"]]["time_s"] == pytest.approx(400, abs=6)
    assert segments.best_times(tmp_path, "r", cs, exclude="20261202-080000")[cs[0]["id"]]["activity_id"] == "20261201-080000"


def test_live_tracker_compares_with_best_metre_by_metre():
    pts = profile([(1000, 0), (2000, 6), (1000, 0)])
    cs = find_climbs(pts)
    best_track = ([0.0, 100.0, 500.0], [0.0, 1000.0, 3000.0])       # best: 400 s for the climb
    tr = SegmentTracker(cs, {cs[0]["id"]: {"time_s": 400.0, "activity_id": "x"}}, lambda aid: best_track)
    s = tr.state(50, 500)
    assert s["phase"] == "next" and s["in_m"] == pytest.approx(500, abs=25) and s["pb_s"] == 400
    tr.state(120, 1001)                                               # entered the climb at 120 s
    s = tr.state(340, 2000)                                           # 220 s in; best took 200 s to here
    assert s["phase"] == "on" and s["to_top_m"] == pytest.approx(1000, abs=25)
    assert s["vs_pb_s"] == pytest.approx(20, abs=3)
    assert tr.state(800, 3500) is None                                # no more climbs
    assert SegmentTracker([], {}, lambda a: None).state(0, 0) is None
