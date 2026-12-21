"""Braking for bends on descents (cornering.py): the curvature speed limit, braking before the
bend, the setting, pacers, races, and the browser side (climb signs) under node."""
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici import cornering
from simbici.ble.devices import DeviceManager
from simbici.config import Settings
from simbici.cornering import CornerLimit, curvature, speed_limits
from simbici.physics import G, BikeModel, horizontal_speed
from simbici.route import Route, ride_plan
from simbici.session import RideSession

ROOT = Path(__file__).resolve().parent.parent
LAT0, M_PER_DEG = 45.0, 111_195.0


def _pts(xy, grade=-0.08, top=1000.0):
    """[lat, lon, ele, dist] from local metres (x east, y north), descending at `grade`."""
    out, d = [], 0.0
    for i, (x, y) in enumerate(xy):
        if i:
            d += math.hypot(x - xy[i - 1][0], y - xy[i - 1][1])
        out.append([LAT0 + y / M_PER_DEG, 7.0 + x / (M_PER_DEG * math.cos(math.radians(LAT0))),
                    top + grade * d, round(d, 3)])
    return out


def hairpin_road(radius=20.0, straight=1000.0, grade=-0.08):
    """North for `straight` m, a 180° hairpin of `radius` m to the right, south again."""
    xy = [(0.0, i * 10.0) for i in range(int(straight // 10) + 1)]
    n = max(6, int(math.pi * radius / 10))
    for k in range(1, n + 1):
        a = k * math.pi / n
        xy.append((radius - radius * math.cos(a), straight + radius * math.sin(a)))
    xy += [(2 * radius, straight - i * 10.0) for i in range(1, int(straight // 10) + 1)]
    return {"id": "abc123", "name": "Hairpin", "distance_m": 0, "ascent_m": 0, "loop": False, "points": _pts(xy, grade)}


def straight_road(length=2000.0, grade=-0.08):
    return {"id": "abc124", "name": "Straight", "distance_m": length, "ascent_m": 0, "loop": False,
            "points": _pts([(0.0, i * 10.0) for i in range(int(length // 10) + 1)], grade)}


def session(tmp_path, data, power=0.0, **settings):
    s = RideSession(Route(data), Settings(**settings), DeviceManager(), tmp_path)
    s.devices.readings = lambda: {"power": power, "cadence": 0 if not power else 90, "hr": 0}
    s.state = "riding"
    return s


def ride(s, until_m, dt=0.25):
    """Tick until the rider passes until_m: [(distance, speed m/s, braking)]."""
    out = []
    for _ in range(20000):
        if s.distance >= until_m or s.state != "riding":
            break
        s.tick(dt)
        out.append((s.distance, s.speed, s.braking))
    return out


# ----------------------------------------------------- curvature -> limit --

def test_curvature_of_a_circle_is_one_over_r():
    r = Route(hairpin_road(radius=30.0))
    k = curvature(r.lat, r.lon, r.dist)
    mid = r.dist.index(min(r.dist, key=lambda d: abs(d - (1000 + math.pi * 30 / 2))))
    assert k[mid] == pytest.approx(-1 / 30.0, rel=0.08)      # turning right: negative
    assert abs(k[10]) < 1e-6 and abs(k[-10]) < 1e-6           # the straights


def test_a_20_m_hairpin_caps_around_30_kmh_and_a_straight_does_not():
    c = CornerLimit(Route(hairpin_road(radius=20.0)))
    apex = min(c.limits) * 3.6
    assert 28.0 <= apex <= 36.0, apex                          # sqrt(0.45 g x 20 m) = 33.8 km/h
    assert min(c.radius(d) for d in range(1010, 1060)) == pytest.approx(20.0, rel=0.1)
    s = CornerLimit(Route(straight_road()))
    assert min(s.limits) == cornering.FREE_MS and s.radius(500) == math.inf
    assert speed_limits([0.0, 1 / 20.0, -1 / 20.0, 1.0]) == pytest.approx(
        [cornering.FREE_MS, math.sqrt(0.45 * G * 20), math.sqrt(0.45 * G * 20), math.sqrt(0.45 * G * cornering.MIN_RADIUS_M)])


def test_the_envelope_brakes_at_a_comfortable_rate():
    c = CornerLimit(Route(hairpin_road()))
    for i in range(len(c.env) - 1):
        dd = c.dist[i + 1] - c.dist[i]
        # never more than BRAKE_G between two points: v² changes by at most 2 a d
        assert c.env[i] ** 2 - c.env[i + 1] ** 2 <= 2 * cornering.BRAKE_G * G * dd + 1e-6


# ---------------------------------------------------------- on the ride --

def test_coasting_down_brakes_before_the_hairpin_not_in_it(tmp_path):
    s = session(tmp_path, hairpin_road(radius=20.0))
    s.speed = 15.0
    trace = ride(s, 1500)
    first = next(d for d, v, b in trace if b)
    assert 900 < first < 985, first                    # braking begins before the bend (curve from 1000 m)
    v_bend = max(v for d, v, b in trace if 1010 <= d <= 1050)
    assert v_bend * 3.6 <= 36.0, v_bend * 3.6          # through the apex at about 33 km/h
    v_in = max(v for d, v, b in trace if d < first)
    assert v_in * 3.6 > 60                             # it was flying before
    # deceleration never harsher than the hard limit (0.5 g)
    for (d0, v0, _), (d1, v1, _) in zip(trace, trace[1:]):
        assert v0 - v1 <= cornering.MAX_BRAKE_G * G * 0.25 + 1e-6
    # out of the bend gravity takes over again
    assert trace[-1][1] * 3.6 > 50
    assert s.samples and max(x["speed"] for x in s.samples if 1010 <= x["dist"] <= 1050) * 3.6 <= 36.5
    snap = s.snapshot()
    assert "braking" in snap


def test_setting_off_is_the_old_physics(tmp_path):
    on, off = session(tmp_path, hairpin_road()), session(tmp_path, hairpin_road(), corner_braking=False)
    on.speed = off.speed = 15.0
    t_off = ride(off, 1500)
    assert not any(b for _, _, b in t_off)
    # the same numbers as the bare physics step
    b, r = BikeModel(mass_kg=off.bike.mass_kg, cda=off.bike.cda, crr=off.bike.crr), Route(hairpin_road())
    v, d = 15.0, 0.0
    for dist, speed, _ in t_off[:400]:
        p = r.at(d)
        v = b.step(v, 0.0, p.grade, 0.25, p.ele)
        d += horizontal_speed(v, p.grade) * 0.25
        assert speed == pytest.approx(v) and dist == pytest.approx(d)
    assert max(v for d, v, _ in t_off if 1010 <= d <= 1050) * 3.6 > 60
    t_on = ride(on, 1500)
    assert max(v for d, v, _ in t_on if 1010 <= d <= 1050) < max(v for d, v, _ in t_off if 1010 <= d <= 1050) - 5


def test_a_straight_descent_is_never_braked(tmp_path):
    s = session(tmp_path, straight_road())
    s.speed = 15.0
    assert not any(b for _, _, b in ride(s, 1900))


def test_slow_riding_and_climbing_are_untouched(tmp_path):
    up = hairpin_road(grade=0.07)
    s = session(tmp_path, up, power=220.0)
    s.speed = 5.0
    trace = ride(s, 1500)
    assert not any(b for _, _, b in trace)            # 220 W up a 7 % hairpin: well under the limit


def test_power_is_not_changed_by_braking(tmp_path):
    s = session(tmp_path, hairpin_road(), power=400.0)
    s.speed = 18.0
    ride(s, 1030)
    assert s.braking and s.samples and s.samples[-1]["power"] == 400


def test_races_ride_free_speed(tmp_path):
    s = session(tmp_path, hairpin_road())
    s.race_event_id = "ev1"
    assert not s.corner_braking()
    s.speed = 15.0
    assert not any(b for _, _, b in ride(s, 1500))


def test_out_and_back_repeat_brakes_on_the_way_down(tmp_path):
    """Up a climb with a hairpin, turn at the top, back down: the way down brakes for the same
    bend (the out and back's points carry it reversed), lap after lap."""
    data = hairpin_road(grade=0.06)
    plan = ride_plan(data, True, 2)
    s = RideSession(Route(plan.data), Settings(), DeviceManager(), tmp_path)
    s.set_plan(plan)
    s.devices.readings = lambda: {"power": 0, "cadence": 0, "hr": 0}
    s.state = "riding"
    L = plan.data["turnaround_m"]
    bend_back = 2 * L - 1000 - math.pi * 20 / 2       # the hairpin's middle on the way down
    for lap in (0, 1):
        s.distance, s.speed = lap * 2 * L + L + 50, 6.0
        trace = ride(s, lap * 2 * L + bend_back + 40)
        near = [v for d, v, _ in trace if abs(d - lap * 2 * L - bend_back) < 15]
        assert near and max(near) * 3.6 <= 36.0, (lap, near)
        assert any(b for _, _, b in trace)


def test_pacers_brake_for_the_same_bends(tmp_path):
    from simbici.pacer import Pacer, PacerGroup, PacerSpec
    data = hairpin_road()
    s = session(tmp_path, data)
    g = PacerGroup(s.route, None)
    p = Pacer(PacerSpec(id="p", kind="watts", value=0), BikeModel(), ftp_w=200, weight_kg=75)
    p.distance, p.speed = 0.0, 15.0
    g.add(p)
    seen = []
    for _ in range(400):
        g.tick(0.25, 0.0, 0.0, 0.0, speed_cap=s.corner_cap)
        seen.append((p.distance, p.speed))
        if p.distance > 1100:
            break
    assert max(v for d, v in seen if 1010 <= d <= 1050) * 3.6 <= 36.0


# ------------------------------------------------- settings and the page --

def test_setting_defaults_on_and_saves(tmp_path):
    s = Settings()
    assert s.corner_braking is True
    s.update({"corner_braking": False})
    assert s.corner_braking is False


def test_settings_tab_offers_it_in_english_and_spanish():
    import json
    app = (ROOT / "simbici/web/app.js").read_text(encoding="utf-8")
    assert "['corner_braking', 'check']" in app
    for lang in ("en", "es"):
        loc = json.loads((ROOT / f"simbici/web/locales/{lang}.json").read_text(encoding="utf-8"))
        assert loc["settings"]["field"]["corner_braking"]
        assert loc["climb_signs"]["summit"]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_climb_signs_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/climb-signs.test.mjs")], capture_output=True, text=True,
                       timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "climb signs: ok" in r.stdout
