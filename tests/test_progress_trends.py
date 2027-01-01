from datetime import date

from simbici.training import _endurance, climb_history, endurance_trend


def doc(watts_by_third, seconds=7200, ftp=250, segments=None, summary=None):
    n = seconds
    samples = [{"el": float(i), "power": watts_by_third[min(2, i * 3 // n)]} for i in range(n + 1)]
    return {"summary": {"ftp": ftp, "segments": segments or [], **(summary or {})}, "samples": samples}


def test_endurance_of_a_long_ride():
    e = _endurance(doc([220, 200, 180], summary={"decoupling_pct": 6.2}))
    assert e["fade_pct"] == -18 and e["verdict"] == "faded_hard" and e["decoupling_pct"] == 6.2
    # 2 h at ~200 W is ~1440 kJ: a 1000 kJ mark with 20 min after it, not a 2000 kJ one
    assert list(e["after_kj"]) == ["1000"] and 70 <= e["after_kj"]["1000"] <= 90


def test_endurance_uses_what_the_summary_saved():
    saved = {"pacing": {"thirds_w": [1, 1, 1], "fade_pct": 3, "verdict": "even"},
             "durability": [{"kj": 1000, "w": 190, "pct_ftp": 76, "pct_best": 90}]}
    e = _endurance(doc([200, 200, 200], summary=saved))
    assert e["fade_pct"] == 3 and e["after_kj"] == {"1000": 76}


def test_short_ride_has_no_endurance():
    assert _endurance(doc([200, 200, 200], seconds=1800)) is None


def ride(aid, day, route="r1", climbs=(), endurance=None, name="Mt Hamilton"):
    return {"id": aid, "date": day, "start": 0, "name": name, "route_id": route, "seconds": 7200, "avg_power": 200,
            "climbs": list(climbs), "endurance": endurance}


def test_endurance_trend_keeps_long_rides_of_the_year():
    e = {"fade_pct": -4, "verdict": "even", "after_kj": {"1000": 80}, "decoupling_pct": 3.0}
    rides = [ride("a", "2025-06-01", endurance=e), ride("b", "2026-11-01", endurance=e), ride("c", "2026-12-01")]
    tr = endurance_trend(rides, date(2026, 12, 31))
    assert [r["id"] for r in tr] == ["b"] and tr[0]["kj"] == 1440 and tr[0]["after_kj"] == {"1000": 80}


def test_climb_history_groups_the_same_climb_across_rides_and_parts():
    c1 = lambda t, w: {"id": "100-900", "name": "Climb 1", "category": "2", "time_s": t, "avg_power": w}   # noqa: E731
    c2 = {"id": "2000-3000", "name": "Climb 2", "category": "4", "time_s": 300, "avg_power": 210}
    rides = [ride("a", "2026-12-01", climbs=[c1(1500, 200), c2]),
             ride("b", "2026-12-10", route="r1:part:0-1000", climbs=[c1(1440, 208)], name="Mt Hamilton (part)"),
             ride("c", "2026-12-20", route="r2", climbs=[c1(900, 250)])]      # another route's climb 1
    h = climb_history(rides)
    assert len(h) == 1                                   # climb 2 and route r2 were ridden once
    g = h[0]
    assert (g["route_id"], g["climb_id"], g["name"], g["best_s"]) == ("r1", "100-900", "Climb 1", 1440)
    assert [(e["id"], e["time_s"], e["avg_power"]) for e in g["efforts"]] == [("a", 1500, 200), ("b", 1440, 208)]
    assert g["route_name"] == "Mt Hamilton"


def test_wkg_history_one_point_per_change():
    from simbici.training import wkg_history
    rides = [{"date": "2026-10-01", "ftp": 230, "weight_kg": 80}, {"date": "2026-10-08", "ftp": 230, "weight_kg": 80},
             {"date": "2026-11-01", "ftp": 240, "weight_kg": 78}, {"date": "2026-11-01", "ftp": 240, "weight_kg": 77.5},
             {"date": "2026-11-20", "ftp": None, "weight_kg": 77}]
    h = wkg_history(rides, 240, 76, date(2026, 12, 31))
    assert [(p["date"], p["ftp"], p["weight_kg"], p["wkg"]) for p in h] == [
        ("2026-10-01", 230, 80.0, 2.88), ("2026-11-01", 240, 77.5, 3.1), ("2026-12-31", 240, 76.0, 3.16)]
    assert len(wkg_history([], 240, 76, date(2026, 12, 31))) == 1
