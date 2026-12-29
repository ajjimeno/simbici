from simbici.durability import durability


def _ride(parts):
    """[(seconds, watts)] as 1 s samples"""
    out, t = [], 0
    for s, w in parts:
        for _ in range(s):
            out.append({"el": t, "power": w})
            t += 1
    return out


def test_short_ride_has_none():
    assert durability(_ride([(3600, 200)]), 240) is None        # 720 kJ


def test_steady_ride_holds_its_power():
    d = durability(_ride([(4 * 3600, 200)]), 240)               # 2880 kJ
    assert [x["kj"] for x in d] == [1000, 2000]                  # no 20 min left past 2880 kJ
    assert all(x["w"] == 200 and x["pct_ftp"] == 83 and x["pct_best"] == 100 for x in d)


def test_fading_rider():
    # fresh 20 min at 260 W, then steady 200 W, then only 170 W in the last hours
    d = durability(_ride([(1200, 260), (2 * 3600, 200), (3 * 3600, 170)]), 240)
    by = {x["kj"]: x for x in d}
    assert by[1000]["w"] == 200 and by[3000]["w"] == 170
    assert by[3000]["pct_best"] == round(100 * 170 / 260)


def test_pauses_add_no_work():
    s = _ride([(3000, 300)])                                     # 900 kJ
    for x in s[1500:]:
        x["el"] += 7200                                          # a 2 h stop half way
    assert durability(s, 240) is None
