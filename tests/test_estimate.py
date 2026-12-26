from simbici.estimate import estimate, power_for
from simbici.physics import BikeModel


def _line(n_m, grade, ele0=0.0, step=25.0):
    return [[0, 0, ele0 + grade / 100 * i * step, i * step] for i in range(int(n_m / step) + 1)]


def test_flat_and_climb_times_follow_the_physics():
    b = BikeModel(mass_kg=80)
    flat = estimate(_line(10000, 0.0), b, 250, 0.8)
    v = b.steady_speed(250 * 0.8 * 0.9, 0.0, 0.0)          # flats at 90 % of the climbing power
    assert abs(flat["time_s"] - 10000 / v) < 5
    climb = estimate(_line(10000, 6.0), b, 250, 0.8, [{"id": "c", "start_m": 0, "end_m": 10000, "gain_m": 600}])
    assert climb["climbs"][0]["time_s"] == climb["time_s"] and climb["power_w"] == 200
    assert 2400 < climb["time_s"] < 3600                     # 600 m at 2.5 W/kg: about 45 minutes


def test_harder_is_faster_descents_are_capped_and_fuel_scales_with_time():
    b = BikeModel(mass_kg=80)
    up = _line(8000, 7.0)
    assert estimate(up, b, 250, 0.75)["time_s"] < estimate(up, b, 250, 0.6)["time_s"]
    down = _line(10000, -8.0, ele0=800)
    e = estimate(down, b, 250, 0.7)
    assert abs(e["time_s"] - 10000 / (55 / 3.6) * 1.003) < 10   # held at 55 km/h
    lo, hi = e["carbs_g"]
    assert lo == round(60 * e["time_s"] / 3600) and hi == round(90 * e["time_s"] / 3600)


def test_thin_air_helps_on_the_flat():
    b = BikeModel(mass_kg=80)
    assert estimate(_line(10000, 0.0, ele0=2500), b, 250, 0.7)["time_s"] < estimate(_line(10000, 0.0), b, 250, 0.7)["time_s"]


def test_power_for_a_target_time():
    b = BikeModel(mass_kg=80)
    route = _line(10000, 6.0)
    need = power_for(route, b, 0.75)
    assert need and abs(need["time_s"] - 2700) < 30
    assert abs(estimate(route, b, need["power_w"], 1.0)["time_s"] - 2700) < 40
    assert power_for(route, b, 0.05) is None          # 10 km up 6 % in 3 minutes: no
