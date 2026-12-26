from simbici.rider_type import profile


def curve(s5, s60, s300, kg=70):
    return [{"s": 5, "wkg": s5 / kg}, {"s": 60, "wkg": s60 / kg}, {"s": 300, "wkg": s300 / kg}]


def test_a_sprinter_a_time_trialist_and_an_all_rounder():
    assert profile(curve(1300, 560, 300), 240, 70)["type"] == "sprinter"
    assert profile(curve(800, 480, 380), 330, 70)["type"] == "time_trialist"
    assert profile(curve(1000, 500, 330), 280, 70)["type"] == "all_rounder"
    assert profile(curve(900, 650, 330), 270, 70)["type"] == "puncheur"


def test_parts_and_missing_data():
    p = profile(curve(1000, 500, 330), 280, 70)
    assert p["parts"]["ftp"]["wkg"] == 4.0 and 0 < p["parts"]["ftp"]["score"] < 1
    assert profile(curve(1000, 500, 330), 280, None) is None
    assert profile([{"s": 5, "w": 900}], 250, 70) is None
    assert profile([{"s": 5, "w": 900}, {"s": 60, "w": 500}, {"s": 300, "w": 330}], 280, 70)["parts"]["sprint"]["wkg"] == 12.86
