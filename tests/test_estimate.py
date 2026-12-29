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
    assert climb["climbs"][0]["power_w"] == 200              # each climb's own average power


def test_a_climbs_power_is_its_own_average():
    # a high climb ridden by someone from low down: less power up there than the ride's figure
    b = BikeModel(mass_kg=75)
    high = _line(8000, 7.0, ele0=2000)
    e = estimate(high, b, 240, 0.7, [{"id": "c", "start_m": 0, "end_m": 8000, "gain_m": 560}], altitude="low")
    assert e["climbs"][0]["power_w"] < e["power_w"]
    # half flat, half climbing: the climb's power is the climbing power, not the mix
    mixed = _line(5000, 0.0) + [[0, 0, 7.0 / 100 * i * 25.0, 5000 + i * 25.0] for i in range(1, 201)]
    e2 = estimate(mixed, b, 240, 0.7, [{"id": "c", "start_m": 5000, "end_m": 10000, "gain_m": 350}])
    assert abs(e2["climbs"][0]["power_w"] - round(240 * 0.7)) <= 2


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


def test_altitude_takes_power_away_up_high():
    from simbici.estimate import altitude_share
    assert altitude_share(300, "low") == 1.0 and altitude_share(3000, None) == 1.0
    assert 0.82 < altitude_share(2500, "low") < 0.85 < altitude_share(2500, "acclimatised") < 0.90   # Bassett 1999
    b = BikeModel(mass_kg=80)
    high = _line(8000, 6.0, ele0=2000)
    plain = estimate(high, b, 250, 0.7)
    low = estimate(high, b, 250, 0.7, None, "low")
    used = estimate(high, b, 250, 0.7, None, "acclimatised")
    assert plain["time_s"] < used["time_s"] < low["time_s"] and plain["altitude_loss"] == 0
    assert 0.15 < low["altitude_loss"] < 0.2 and low["top_m"] == 2480
    need = power_for(high, b, plain["time_s"] / 3600, None, "low")       # the same time up high: more (sea-level) power
    assert need["power_w"] > 250 * 0.7 * 1.1
