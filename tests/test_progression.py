from datetime import date

from simbici import progression as P


def _ride(blocks, ftp=250):
    """blocks: [(seconds, target fraction of FTP or None, power fraction)]: 1 s samples."""
    out = []
    for i, (n, frac, pw) in enumerate(blocks):
        out += [{"power": pw * ftp, "target": frac * ftp if frac else None, "seg": i}] * n
    return out


def test_levels_follow_the_work():
    ss = lambda reps, mins: P.ride_levels(_ride([(mins * 60, 0.9, 0.9), (300, 0.5, 0.5)] * reps), 250)["sweet_spot"]
    assert 3.5 < ss(3, 10) < 4.5
    assert 5 < ss(2, 20) < 6
    assert 8 < ss(2, 40) < 9.5
    assert ss(3, 10) < ss(2, 20) < ss(3, 20) < ss(2, 40)


def test_recoveries_and_free_ride_count_for_nothing_and_misses_dont_count():
    lv = P.ride_levels(_ride([(600, None, 0.7), (300, 0.5, 0.5)]), 250)
    assert lv == {}       # recovery at 50 % is under endurance; free ride has no target
    missed = P.ride_levels(_ride([(1200, 1.0, 0.8)]), 250)        # 20 % under the target
    assert missed == {}
    assert P.ride_levels(_ride([(1200, 1.0, 1.0)]), 250)["threshold"] > 5
    assert P.ride_levels(_ride([(1200, 1.0, 1.0)]), None) == {}


def test_vo2_and_zone_edges():
    lv = P.ride_levels(_ride([(180, 1.15, 1.15), (180, 0.5, 0.5)] * 5), 250)
    assert set(lv) == {"vo2max"} and 4.5 < lv["vo2max"] < 6
    assert P.zone_of(0.95)[0] == "threshold" and P.zone_of(0.949)[0] == "sweet_spot" and P.zone_of(0.3) is None


def test_levels_keep_the_best_recent_and_fade():
    today = date(2027, 1, 30)
    rides = [{"id": "a", "date": "2027-01-28", "levels": {"threshold": 5.0}},
             {"id": "b", "date": "2026-12-26", "levels": {"threshold": 6.0, "vo2max": 4.0}},   # 5 weeks: fades 0.45
             {"id": "c", "date": "2026-09-01", "levels": {"tempo": 9.0}}]                     # too old
    lv = P.levels(rides, today)
    assert lv["threshold"]["id"] == "b" and lv["threshold"]["level"] == 5.5
    assert lv["vo2max"]["level"] == 3.5 and lv["tempo"] is None and lv["endurance"] is None
