from simbici.pacing import pacing, verdict


def ride(watts_by_third, seconds=3600, step=1.0):
    """Samples every `step` s for `seconds`, the power changing at each third."""
    out, n = [], int(seconds / step)
    for i in range(n + 1):
        out.append({"el": i * step, "power": watts_by_third[min(2, i * 3 // n)]})
    return out


def test_short_ride_has_no_pacing():
    assert pacing(ride([200, 200, 200], seconds=1800)) is None
    assert pacing([]) is None


def test_even_ride():
    p = pacing(ride([200, 200, 200]))
    assert p["thirds_w"] == [200, 200, 200] and p["fade_pct"] == 0 and p["verdict"] == "even"
    assert "climbs" not in p


def test_fade_and_negative_split():
    p = pacing(ride([220, 200, 180], seconds=3 * 3600))
    assert p["thirds_w"] == [220, 200, 180]
    assert p["fade_pct"] == -18 and p["verdict"] == "faded_hard"
    assert pacing(ride([180, 190, 200]))["verdict"] == "stronger"
    assert verdict(-6) == "faded" and verdict(-4) == "even"
    # 196 W, then 187 W in the last third: -4.6 % shows as -5 %, and reads as faded, not even
    assert pacing(ride([196, 180, 187]))["fade_pct"] == -5 and pacing(ride([196, 180, 187]))["verdict"] == "faded"


def test_pauses_count_no_time():
    # an hour at 200 W, a 2-hour stop (one gap), then 30 min more at 200 W
    s = ride([200, 200, 200]) + [{"el": 3600 + 7200 + i, "power": 200} for i in range(1800)]
    p = pacing(s)
    assert p["thirds_w"] == [200, 200, 200] and p["verdict"] == "even"


def test_climbs_first_against_last():
    segs = [{"id": "a", "name": "Monitor Pass", "category": "HC", "length_m": 13000, "avg_power": 200},
            {"id": "s", "name": "Sprint 1", "category": "Sprint", "length_m": 500, "avg_power": 400},
            {"id": "b", "name": "Short", "category": "4", "length_m": 600, "avg_power": 300},
            {"id": "c", "name": "Ebbetts Pass", "category": "1", "length_m": 9000, "avg_power": 170}]
    c = pacing(ride([200, 190, 180]), segs)["climbs"]
    assert (c["first"], c["last"], c["first_w"], c["last_w"], c["fade_pct"]) == ("Monitor Pass", "Ebbetts Pass", 200, 170, -15)
    # one climb long enough: no comparison
    assert "climbs" not in pacing(ride([200, 200, 200]), segs[:3])
