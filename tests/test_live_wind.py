from types import SimpleNamespace

from simbici.physics import BikeModel
from simbici.session import RideSession


def _session(on=True, race=None, group=False):
    s = RideSession.__new__(RideSession)
    s.settings = SimpleNamespace(live_wind=on)
    s.race_event_id, s.group_ride = race, group
    s.set_wind(10.0, 0.0)          # 10 m/s from the north
    return s


def test_headwind_follows_the_heading():
    s = _session()
    k = RideSession.WIND_AT_RIDER * 10.0
    assert abs(s.headwind(0.0) - k) < 1e-9          # riding north, into it
    assert abs(s.headwind(180.0) + k) < 1e-9        # riding south: pushed along
    assert abs(s.headwind(90.0)) < 1e-9             # across it


def test_no_wind_when_off_racing_or_in_a_group():
    assert _session(on=False).headwind(0.0) == 0.0
    assert _session(race="r1").headwind(0.0) == 0.0
    assert _session(group=True).headwind(0.0) == 0.0


def test_a_headwind_slows_and_a_tailwind_speeds_up():
    b = BikeModel()
    v0 = b.steady_speed(200, 0.0)
    def ride(wind):
        v = v0
        for _ in range(600):
            v = b.step(v, 200, 0.0, 0.5, 0.0, wind)
        return v
    assert ride(4.0) < v0 - 1.0 and ride(-4.0) > v0 + 1.0
