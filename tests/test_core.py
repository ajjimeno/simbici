import asyncio
import json
import math
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from simbici.ble import protocol as P
from simbici.ble.devices import DeviceManager
from simbici.config import Settings
from simbici.physics import BikeModel
from simbici.route import Route, RouteError, ascent, build_route, gaussian, median_filter, parse_track
from simbici.session import RideSession, normalized_power, to_tcx
from simbici.workout import Workout, WorkoutError, WorkoutStore, parse_zwo

SAMPLES = Path(__file__).parent.parent / "simbici" / "samples"


# ------------------------------------------------------------------ BLE ---

def test_indoor_bike_data_speed_cadence_power_hr():
    flags = 0x0004 | 0x0040 | 0x0200          # cadence, power, HR (speed present: bit0 = 0)
    data = struct.pack("<HHHhB", flags, 3250, 180, 245, 142)
    b = P.parse_indoor_bike_data(data)
    assert b.speed_kmh == 32.5 and b.cadence_rpm == 90 and b.power_w == 245 and b.heart_rate == 142


def test_indoor_bike_data_more_data_and_distance():
    flags = 0x0001 | 0x0010 | 0x0040          # no speed, distance (uint24), power
    data = struct.pack("<H", flags) + (123456).to_bytes(3, "little") + struct.pack("<h", 300)
    b = P.parse_indoor_bike_data(data)
    assert b.speed_kmh is None and b.distance_m == 123456 and b.power_w == 300


def test_indoor_bike_data_truncated_is_safe():
    b = P.parse_indoor_bike_data(struct.pack("<HH", 0x0044, 1000))
    assert b.speed_kmh == 10.0 and b.power_w is None


def test_control_point_encoding():
    assert P.cp_target_power(250) == bytes([0x05, 250, 0])
    sim = P.cp_simulation(5.5, 0.0, 0.004, 0.51)
    op, wind, grade, crr, cw = struct.unpack("<BhhBB", sim)
    assert (op, wind, grade, crr, cw) == (0x11, 0, 550, 40, 51)
    assert struct.unpack("<BhhBB", P.cp_simulation(-12.34))[2] == -1234
    assert P.parse_cp_response(bytes([0x80, 0x11, 0x01])) == (0x11, 1)


def test_heart_rate_8_and_16_bit():
    assert P.parse_heart_rate(bytes([0x00, 150])) == 150
    assert P.parse_heart_rate(bytes([0x01]) + struct.pack("<H", 301)) == 301


def test_cycling_power_and_cadence():
    flags = 0x0020
    a = struct.pack("<HhHH", flags, 200, 10, 1024)
    b = struct.pack("<HhHH", flags, 210, 11, 1024 + 683)     # one rev in 0.667 s -> 90 rpm
    cad = P.CrankCadence()
    cad.update(P.parse_cycling_power(a).crank_revs, 1024)
    pd = P.parse_cycling_power(b)
    assert pd.power_w == 210
    assert abs(cad.update(pd.crank_revs, pd.crank_time) - 90) < 0.5


# -------------------------------------------------------------- physics ---

def test_physics_steady_speeds_are_realistic():
    bike = BikeModel(mass_kg=84)
    flat = bike.steady_speed(200, 0) * 3.6
    climb = bike.steady_speed(250, 7) * 3.6
    assert 30 < flat < 37
    assert 10 < climb < 14


def test_physics_coasts_downhill_and_stops_uphill():
    bike = BikeModel(mass_kg=84)
    v = 0.0
    for _ in range(600):
        v = bike.step(v, 0, -6, 0.25)
    assert v * 3.6 > 45
    for _ in range(400):
        v = bike.step(v, 0, 8, 0.25)
    assert v == 0.0



def test_physics_climbs_a_very_steep_road_at_modest_watts():
    """150 W up 20-25 % is a slow crawl, not a standstill: the speed the integrator settles
    at is the steady speed, from rolling and from a standing start."""
    bike = BikeModel(mass_kg=84)
    for grade, watts in ((20, 150), (25, 150), (25, 200), (30, 200)):
        want = bike.steady_speed(watts, grade)
        for v in (0.0, 10 / 3.6):
            for _ in range(600):
                v = bike.step(v, watts, grade, 0.25)
            assert 1.5 < v * 3.6 and abs(v - want) < 0.01, (grade, watts, v * 3.6)


def test_physics_standing_start_is_exact_not_a_kick():
    """From a standstill the pedals add energy at P: a 45 kg rider at 1500 W is at
    sqrt(2*P*eff*t/m) = 1.77 m/s after 50 ms (a force P/v with a low floor gave 5 m/s)."""
    bike = BikeModel(mass_kg=45)
    v = bike.step(0.0, 1500, 0, 0.05)
    assert v == pytest.approx(1.773, abs=0.01)
    # and it settles at the steady speed whatever the tick length
    for dt in (0.1, 1.0):
        v = 5.0
        for _ in range(int(300 / dt)):
            v = bike.step(v, 300, 8, dt)
        assert v == pytest.approx(bike.steady_speed(300, 8), rel=1e-3)


def test_road_speed_runs_along_the_slope_and_the_route_along_the_map():
    """Routes measure distance on the map, so a 25 % climb ridden at v gains map distance at
    v*cos(atan(0.25)): 1 km of map is 1031 m of road."""
    from simbici.physics import horizontal_speed
    assert horizontal_speed(5.0, 0) == 5.0
    assert horizontal_speed(5.0, 25) == pytest.approx(5.0 * 0.970143, abs=1e-5)
    assert horizontal_speed(5.0, -25) == horizontal_speed(5.0, 25)

# ---------------------------------------------------------------- route ---

GPX = """<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><name>Test hill</name><trkseg>
<trkpt lat="-36.80" lon="147.00"><ele>100</ele></trkpt>
<trkpt lat="-36.79" lon="147.00"><ele>150</ele></trkpt>
<trkpt lat="-36.78" lon="147.00"><ele>200</ele></trkpt></trkseg></trk></gpx>"""


def test_parse_gpx_and_build_route():
    name, pts = parse_track(GPX)
    assert name == "Test hill" and len(pts) == 3
    r = build_route(GPX)
    assert r["name"] == "Test hill"
    assert 2200 < r["distance_m"] < 2240
    assert abs(r["ascent_m"] - 100) < 10
    route = Route(r)
    mid = route.at(r["distance_m"] / 2)
    assert abs(mid.grade - 4.5) < 0.6 and mid.heading < 1 or mid.heading > 359


def test_route_gpx_without_elevation_uses_dem_sampler():
    gpx = GPX.replace("<ele>100</ele>", "").replace("<ele>150</ele>", "").replace("<ele>200</ele>", "")
    r = build_route(gpx, dem_sampler=lambda lats, lons: [1000 + (la + 36.8) * 10000 for la in lats])
    assert r["ele_dem"] is not None and r["points"][-1][2] > r["points"][0][2] + 150


def test_route_rtept_and_tcx_and_errors():
    rte = '<gpx><rte><rtept lat="1" lon="1"/><rtept lat="1.01" lon="1"/></rte></gpx>'
    assert len(parse_track(rte)[1]) == 2
    tcx = ('<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"><Courses><Course><Name>C</Name>'
           '<Track><Trackpoint><Position><LatitudeDegrees>1</LatitudeDegrees><LongitudeDegrees>1</LongitudeDegrees></Position><AltitudeMeters>5</AltitudeMeters></Trackpoint>'
           '<Trackpoint><Position><LatitudeDegrees>1.01</LatitudeDegrees><LongitudeDegrees>1</LongitudeDegrees></Position><AltitudeMeters>9</AltitudeMeters></Trackpoint>'
           '</Track></Course></Courses></TrainingCenterDatabase>')
    assert parse_track(tcx)[1][1][2] == 9
    with pytest.raises(RouteError):
        parse_track("<gpx></gpx>")
    with pytest.raises(RouteError):
        parse_track("not xml")


def test_filters():
    spiky = [0.0] * 20 + [50.0] + [0.0] * 20
    assert max(median_filter(spiky, 5)) == 0.0
    g = gaussian([float(i) for i in range(100)], 5)
    assert abs(g[50] - 50) < 1e-9
    assert ascent([0, 1, 0, 1, 0, 10], threshold=2) == 10


@pytest.mark.parametrize("fname,km", [
    ("falls-creek.gpx", 30.3), ("mt-hotham.gpx", 29.3), ("mt-buffalo.gpx", 28.1),
    ("monitor-pass-west.gpx", 13.1), ("monitor-pass-east.gpx", 15.2),
    ("ebbetts-pass-east.gpx", 21.1), ("ebbetts-pass-west.gpx", 8.1),
    ("carson-pass.gpx", 23.9), ("pacific-grade-east.gpx", 4.8), ("pacific-grade-west.gpx", 10.5),
    ("death-ride.gpx", 169.9), ("desierto-de-las-palmas-loop.gpx", 32.0),
    ("mt-diablo-south.gpx", 18.2), ("mt-diablo-north.gpx", 19.8), ("mt-hamilton.gpx", 29.8),
    ("mt-tamalpais.gpx", 15.6), ("old-la-honda.gpx", 5.3), ("kings-mountain.gpx", 7.0),
    ("tunitas-creek.gpx", 9.2), ("montebello.gpx", 8.4), ("mt-umunhum.gpx", 18.7),
    ("mt-baw-baw.gpx", 6.6), ("mt-buller.gpx", 15.9), ("lake-mountain.gpx", 20.7),
    ("castellon-vilafames-loop.gpx", 49.4), ("berkeley-hills-loop.gpx", 23.1),
    ("col-de-la-faucille-gex.gpx", 11.0), ("col-de-la-faucille-mijoux.gpx", 8.3),
])
def test_sample_climbs_parse(fname, km):
    r = build_route((SAMPLES / fname).read_bytes())   # offline: no DEM, flat but valid
    assert abs(r["distance_m"] / 1000 - km) < 0.2


def test_uploads_arrive_as_bytearray():
    # aiohttp's multipart reader returns bytearray: both parsers must accept it
    assert parse_track(bytearray(GPX.encode()))[0] == "Test hill"
    assert parse_zwo(bytearray(ZWO.encode()))["name"] == "T"


# -------------------------------------------------------------- workout ---

ZWO = """<workout_file><name>T</name><sportType>bike</sportType><workout>
<Warmup Duration="300" PowerLow="0.4" PowerHigh="0.7"/>
<IntervalsT Repeat="2" OnDuration="60" OffDuration="30" OnPower="1.2" OffPower="0.5" Cadence="100"/>
<FreeRide Duration="120"/>
<textevent timeoffset="10" message="hi"/>
<Cooldown Duration="100" PowerLow="0.6" PowerHigh="0.4"/>
</workout></workout_file>"""


def test_parse_zwo():
    w = Workout(parse_zwo(ZWO))
    assert len(w.segments) == 1 + 4 + 1 + 1
    assert w.duration == 300 + 180 + 120 + 100
    i, seg, into = w.at(150)
    assert i == 0 and abs(seg.target(into) - 0.55) < 1e-9
    i, seg, _ = w.at(310)
    assert seg.label == "Interval 1/2" and seg.start == 1.2 and seg.cadence == 100
    assert w.at(500)[1].kind == "free" and w.at(500)[1].target(0) is None
    assert w.at(10_000)[0] == -1


def test_zwo_rejects_run_workouts():
    with pytest.raises(WorkoutError):
        parse_zwo(ZWO.replace("bike", "run"))


def test_builtin_workouts_load(tmp_path):
    ws = WorkoutStore(tmp_path).list()
    assert len(ws) >= 6 and all(w["duration_s"] > 0 for w in ws)


# -------------------------------------------------------------- session ---

def test_normalized_power():
    assert abs(normalized_power([200] * 600) - 200) < 1e-6
    assert normalized_power([100, 300] * 300) > 200 - 1


def test_session_records_workout_and_writes_tcx(tmp_path):
    async def run():
        dm = DeviceManager()
        dm.metrics.set("trainer_power", 250)
        dm.metrics.set("trainer_cadence", 90)
        dm.metrics.set("hr", 150)
        route = Route(build_route(GPX))
        w = Workout(parse_zwo(ZWO))
        sess = RideSession(route, Settings(), dm, tmp_path, workout=w)
        sess.state = "riding"
        sess.started_at = 1_700_000_000
        for _ in range(int(400 / 0.25)):
            dm.metrics.set("trainer_power", 250)
            dm.metrics.set("hr", 150)
            sess.tick(0.25)
        assert sess.distance > 1000
        aid = sess.save()
        doc = json.loads((tmp_path / f"{aid}.json").read_text(encoding="utf-8"))
        iv = doc["intervals"]
        assert iv[0]["label"] == "Warm up" and iv[0]["avg_power"] == 250
        assert iv[1]["target_w"] == 240 and iv[1]["compliance"] == 104
        assert doc["summary"]["np"] == 250 and doc["summary"]["tss"] > 0
        assert doc["samples"][10]["target"] is not None
        root = ET.fromstring((tmp_path / f"{aid}.tcx").read_text(encoding="utf-8"))
        laps = [e for e in root.iter() if e.tag.endswith("Lap")]
        assert len(laps) >= 3
    asyncio.run(run())


def test_trainer_grade_difficulty_and_gears_scaled(tmp_path):
    """The old "scaled" virtual shifting, still there as a setting."""
    from simbici.session import VIRTUAL_GEARS
    s = Settings()
    s.trainer_difficulty = 0.5
    s.virtual_shifting = "scaled"
    sess = RideSession(Route(build_route(GPX)), s, DeviceManager(), tmp_path)
    assert len(VIRTUAL_GEARS) == 24 and sess.gear == 12 and sess.gear_factor == pytest.approx(1.0)
    g, crr, cw = sess.trainer_params(10)
    assert g == 5 and crr == pytest.approx(s.crr) and cw == pytest.approx(0.5 * 1.225 * s.cda_m2, rel=0.02)
    sess.shift(+2)                      # 2.82 vs 2.40: everything the trainer resists with grows
    q = 2.82 / 2.40
    g, crr, cw = sess.trainer_params(10)
    assert g == pytest.approx(5 * q) and crr == pytest.approx(s.crr * q) and cw == pytest.approx(0.5 * 1.225 * s.cda_m2 * q ** 3, rel=0.02)
    assert sess.trainer_params(0)[0] == 0                   # on the flat, a gear changes crr and drag, not grade
    sess.shift(-50)
    assert sess.gear == 1 and sess.trainer_grade(10) == pytest.approx(5 * 0.75 / 2.40)
    sess.shift(+50)
    assert sess.gear == 24 and sess.trainer_grade(60) == s.max_trainer_grade
    s.physical_chainring, s.physical_cog = 50, 11            # real gear 4.55: starts in virtual gear 21
    assert RideSession(Route(build_route(GPX)), s, DeviceManager(), tmp_path).gear == 21


# ------------------------------------------------ equivalent-grade shifting ---

def _shifting_session(tmp_path, **kw):
    s = Settings()
    for k, v in kw.items():
        setattr(s, k, v)
    sess = RideSession(Route(build_route(GPX)), s, DeviceManager(), tmp_path)
    sess._last_ele = 0.0      # sea-level air, so the formulas below are exact
    return sess


def _gear(sess, q_wanted):
    """Shift to the virtual gear whose factor is closest to q_wanted; returns that factor."""
    from simbici.session import VIRTUAL_GEARS
    sess.gear = 1 + min(range(len(VIRTUAL_GEARS)), key=lambda i: abs(VIRTUAL_GEARS[i] / sess.physical_ratio - q_wanted))
    return sess.gear_factor


def test_equivalent_grade_flat_harder_gear_takes_far_more_watts(tmp_path):
    from simbici.physics import G
    from simbici.session import TRAINER_CRR, WHEEL_M
    sess = _shifting_session(tmp_path)
    assert sess.settings.virtual_shifting == "equivalent_grade"
    m, crr, cda = sess.bike.mass_kg, sess.bike.crr, sess.bike.cda
    v_t = 85 / 60 * sess.physical_ratio * WHEEL_M                # 85 rpm in 36x15: 25.7 km/h
    assert sess.gear_factor == pytest.approx(1.0)
    g1, crr_sent, cw_sent = sess.trainer_params(0, v_t)
    assert crr_sent == TRAINER_CRR and cw_sent == pytest.approx(0.5 * 1.225 * cda, abs=0.006)
    assert abs(g1) < 0.05                                        # real gear on the flat: ~0 %
    p1 = sess.trainer_force(g1, v_t) * v_t
    q = _gear(sess, 1.5)                                         # gear 17: 3.49 / 2.40 = 1.45
    g2 = sess.trainer_params(0, v_t)[0]
    p2 = sess.trainer_force(g2, v_t) * v_t
    # the road at q*v_t, felt through the gear: q * (m g crr + 0.5 rho CdA (q v_t)^2) * v_t
    road = q * (m * G * crr + 0.5 * 1.225 * cda * (q * v_t) ** 2) * v_t
    assert p2 == pytest.approx(road, rel=1e-6)
    assert p2 / p1 >= 1.8 and q ** 2 <= p2 / p1 <= q ** 3 * 1.05   # between rolling- and drag-dominated
    assert g2 > g1 + 2.5                                         # the trainer actually feels it


def test_equivalent_grade_climbs_difficulty_downhill_and_clamps(tmp_path):
    from simbici.session import WHEEL_M
    sess = _shifting_session(tmp_path, trainer_difficulty=0.5)
    v_t = 70 / 60 * sess.physical_ratio * WHEEL_M
    watts = lambda grade: sess.trainer_force(sess.trainer_params(grade, v_t)[0], v_t) * v_t   # noqa: E731
    # on a 5 % climb every harder gear takes more power at the same cadence
    ps = []
    for gear in range(8, 20):
        sess.gear = gear
        ps.append(watts(5))
    assert all(b > a for a, b in zip(ps, ps[1:]))
    # difficulty halves only the route's grade: in the real gear, 5 % -> 2.5 %; the gear's
    # extra (rolling + drag at the faster road speed) is the same at any difficulty
    sess.gear = 12
    assert sess.trainer_params(5, v_t)[0] == pytest.approx(sess.trainer_params(0, v_t)[0] + 2.5, abs=1e-6)
    _gear(sess, 1.5)
    half = sess.trainer_params(5, v_t)[0] - sess.trainer_params(0, v_t)[0]
    sess.settings.trainer_difficulty = 1.0
    full = sess.trainer_params(5, v_t)[0] - sess.trainer_params(0, v_t)[0]
    assert full == pytest.approx(2 * half) and half == pytest.approx(5 * 0.5 * sess.gear_factor)
    sess.settings.trainer_difficulty = 0.5
    # downhill: a negative grade, yet a harder gear still resists more
    sess.gear = 12
    down_real = sess.trainer_params(-6, v_t)[0]
    _gear(sess, 1.5)
    down_hard = sess.trainer_params(-6, v_t)[0]
    assert down_real < 0 and down_hard > down_real
    # clamps: the safety clamp from settings, and never past what FTMS trainers accept
    sess.gear = 24
    assert sess.trainer_params(15, v_t)[0] == sess.settings.max_trainer_grade
    sess.settings.max_trainer_grade = 100
    assert sess.trainer_params(30, 15.0)[0] == 40.0
    sess.gear = 12
    assert sess.trainer_params(-30, v_t)[0] == sess.settings.min_trainer_grade
    sess.settings.min_trainer_grade = -100
    assert sess.trainer_params(-100, v_t)[0] == -40.0


def test_trainer_speed_from_ftms_else_cadence(tmp_path):
    from simbici.session import WHEEL_M
    sess = _shifting_session(tmp_path)
    sess.devices.readings = lambda: {"power": 200, "cadence": 90, "hr": 0, "trainer_speed": 0}
    assert sess.trainer_speed() == pytest.approx(90 / 60 * 2.4 * WHEEL_M)
    sess.devices.readings = lambda: {"power": 200, "cadence": 90, "hr": 0, "trainer_speed": 30.6}
    assert sess.trainer_speed() == pytest.approx(8.5)
    # the HUD's "N x the watts": about 1 in the real gear, well above the ratio in a harder one
    sess.devices.readings = lambda: {"power": 200, "cadence": 85, "hr": 0}
    assert sess.gear_effort(0) == pytest.approx(1.0)
    q = _gear(sess, 1.5)
    assert sess.gear_effort(0) > q ** 2 and sess.snapshot()["gear_effort"] > 2
    assert sess.gear_effort(-12) is None                         # coasting downhill: no measure


def test_trainer_updates_on_shift_and_grade_changes(tmp_path):
    sess = _shifting_session(tmp_path)
    sent = []

    class Tr:
        controllable, state = True, "connected"
        async def set_grade(self, g, crr, cw):
            sent.append(g)
        def observe_ride(self, *a):
            pass
    tr = Tr()
    sess.devices.devices["trainer"] = tr
    sess.state = "riding"
    cad = {"v": 85}
    sess.devices.readings = lambda: {"power": 200, "cadence": cad["v"], "hr": 0}

    async def go():
        await sess._drive_trainer()
        assert len(sent) == 1
        await sess._drive_trainer()
        assert len(sent) == 1                       # nothing changed: nothing sent
        sess.shift(+1)
        await sess._drive_trainer()
        assert len(sent) == 2 and sent[1] > sent[0]  # a shift goes out at once, harder
        cad["v"] = 100                              # faster legs, more air drag: >= 0.1 % more
        sess._sent_at -= 0.6
        await sess._drive_trainer()
        assert len(sent) == 3 and sent[2] >= sent[1] + 0.1
    asyncio.run(go())



def test_a_slow_trainer_never_holds_up_the_ride(tmp_path):
    """A trainer that takes seconds to confirm a write must not stall the ride loop (the
    physics step caps dt at 1 s, so a stall would lose distance); the next command waits for
    the one in flight and then carries whatever is wanted by then."""
    import time
    sess = _shifting_session(tmp_path)
    sent, release = [], None

    class SlowTr:
        controllable, state = True, "connected"
        async def set_grade(self, g, crr, cw):
            sent.append(g)
            await release.wait()
        def observe_ride(self, *a):
            pass
    sess.devices.devices["trainer"] = SlowTr()
    sess.state = "riding"
    sess.devices.readings = lambda: {"power": 200, "cadence": 85, "hr": 0}

    async def go():
        nonlocal release
        release = asyncio.Event()
        t0 = time.monotonic()
        await sess._drive_trainer()
        assert time.monotonic() - t0 < 0.5 and len(sent) == 1      # returned while it is in flight
        sess.shift(+1)
        await sess._drive_trainer()
        assert len(sent) == 1                                     # busy: the shift waits its turn
        release.set()
        await asyncio.sleep(0)
        await sess._drive_trainer()
        assert len(sent) == 2 and sent[1] > sent[0]              # then goes out, harder
        await sess.stop()
    asyncio.run(go())

def test_samples_record_the_gear(tmp_path):
    sess = _shifting_session(tmp_path)
    sess.state = "riding"
    sess.devices.readings = lambda: {"power": 200, "cadence": 85, "hr": 0}
    for _ in range(8):
        sess.tick(0.25)
    sess.shift(+3)
    for _ in range(8):
        sess.tick(0.25)
    assert sess.samples[0]["gear"] == 12 and sess.samples[-1]["gear"] == 15


def test_tcx_minimal():
    x = to_tcx([{"t": 1.0, "lat": 1, "lon": 2, "ele": 3, "dist": 0, "speed": 1, "power": 100, "cadence": 80, "hr": 0}], "a<b")
    assert "a&lt;b" in x and ET.fromstring(x) is not None


# ----------------------------------------------------------- out and back ---

def test_out_and_back_rides_the_same_road_down():
    from simbici.route import out_and_back
    dem = lambda lats, lons: [300 + i * 0.4 for i in range(len(lats))]   # noqa: E731  steady 4% climb
    d = build_route((SAMPLES / "mt-buffalo.gpx").read_bytes(), elevation_source="dem", dem_sampler=dem)
    d["id"] = "x"
    L = d["points"][-1][3]
    ob = out_and_back(d)
    r = Route(ob)
    assert ob["turnaround_m"] == L and abs(r.length - 2 * L) < 1e-6
    assert ob["points"][-1][:3] == d["points"][0][:3]                     # back where we started
    assert all(b[3] > a[3] for a, b in zip(ob["points"], ob["points"][1:]))   # distance keeps increasing
    for x in (1000, L / 3, L - 500):
        up, down = r.at(x), r.at(2 * L - x)
        assert abs(up.ele - down.ele) < 0.5 and abs(up.lat - down.lat) < 1e-9
        assert up.grade > 3 and abs(up.grade + down.grade) < 0.2              # same slope, downhill
        assert abs(((up.heading - down.heading) % 360) - 180) < 1             # facing the other way
    assert "(out and back)" in r.name
    loop = dict(d, loop=True)
    assert out_and_back(loop) is loop                                         # loops already come back


# ------------------------------------------------------- workout library ---

def test_builtin_library_has_categories_and_tss(tmp_path):
    ws = WorkoutStore(tmp_path).list()
    assert len(ws) >= 25
    assert all(w["category"] and 5 <= w["tss"] <= 160 for w in ws), [(w["name"], w["category"], w["tss"]) for w in ws]
    z2 = next(w for w in ws if w["id"] == "builtin-zone2-2h")
    segs = z2["segments"]
    assert [s["duration"] for s in segs] == [300, 7200]
    assert segs[0]["kind"] == "ramp" and segs[1]["start"] == segs[1]["end"] and 0.56 <= segs[1]["start"] <= 0.75
    names = [w["name"] for w in ws]
    assert len(names) == len(set(names))


def test_tss_estimate():
    from simbici.workout import Segment, estimate_tss
    assert estimate_tss([Segment("steady", 3600, 1.0, 1.0)]) == 100
    assert estimate_tss([Segment("steady", 3600, 0.5, 0.5)]) == 25
    assert estimate_tss([Segment("ramp", 3600, 0.0, 1.0)]) == 33


def test_older_saved_workouts_get_derived_fields(tmp_path):
    store = WorkoutStore(tmp_path)
    w = store.add(ZWO)
    p = tmp_path / f"{w['id']}.json"
    old = json.loads(p.read_text(encoding="utf-8"))
    del old["tss"], old["category"]
    p.write_text(json.dumps(old), encoding="utf-8")
    mine = [x for x in store.list() if x["id"] == w["id"]][0]
    assert mine["tss"] > 0 and mine["category"] == ""


def test_drafting_saves_air_and_lightens_the_trainer(tmp_path):
    from simbici.group import draft_saving, extrapolate
    assert draft_saving([]) == 0 and draft_saving([20]) == 0 and draft_saving([-3]) == 0
    on_wheel, three, ten = draft_saving([1]), draft_saving([3]), draft_saving([10])
    assert 0.25 < on_wheel < 0.33 and 0.15 < three < 0.25 and ten < 0.05
    assert draft_saving([1, 2.5]) > on_wheel                  # a paceline shelters a little more
    assert draft_saving([0.5] * 6) <= 0.45

    s = Settings()
    def ride(draft):
        sess = RideSession(Route(build_route(GPX)), s, DeviceManager(), tmp_path)
        sess.state, sess.speed = "riding", 10.0
        sess.draft_target = draft
        sess.devices.readings = lambda: {"power": 250, "cadence": 90, "hr": 0}
        for _ in range(300):
            sess.tick(0.1)
        return sess
    alone, sheltered = ride(0.0), ride(0.3)
    assert sheltered.distance > alone.distance * 1.03           # same watts, faster in the draft
    # equivalent-grade shifting: the trainer's cw stays put, the shelter lowers the grade
    assert sheltered.trainer_params(0)[2] == alone.trainer_params(0)[2]
    assert sheltered.trainer_params(0)[0] < alone.trainer_params(0)[0] - 0.3
    s.virtual_shifting = "scaled"                               # the old model: a smaller cw
    assert sheltered.trainer_params(0)[2] < alone.trainer_params(0)[2] * 0.75
    s.virtual_shifting = "equivalent_grade"
    assert sheltered.snapshot()["draft"] == 30

    r = {"state": "riding", "distance": 100.0, "speed_kmh": 36.0, "age": 0.5}
    assert extrapolate(r, 0.5)["distance"] == pytest.approx(110)
    assert extrapolate({**r, "state": "paused"}, 5)["distance"] == 100


# ------------------------------------------------------- simulated trainer ---

def _sim_avg(tr, grade, ratio, speed, steps=120, dt=0.5):
    from statistics import mean
    out = []
    for _ in range(steps):
        tr.observe_ride(grade, ratio, speed)
        out.append(tr.step(dt))
    tail = out[steps // 2:]
    return mean(p for p, _ in tail), mean(c for _, c in tail)


def test_sim_trainer_pedals_the_gear_and_the_road():
    import random
    from simbici.ble.devices import Metrics, SimTrainer
    random.seed(1)
    tr = SimTrainer(Metrics(), ftp=250)
    v90 = 90 / 60 * 2.4 * 2.1                                  # 90 rpm in a 2.40 gear
    p, c = _sim_avg(tr, 0, 2.4, v90)
    assert c == pytest.approx(90, abs=2) and p == pytest.approx(0.72 * 250, rel=0.06)
    p, c = _sim_avg(tr, 10, 2.4, v90)                          # steep climb: near FTP
    assert p == pytest.approx(0.95 * 250, rel=0.06)
    p, c = _sim_avg(tr, 4, 2.4, v90)
    assert 0.78 * 250 < p < 0.88 * 250
    # the same road speed in a taller gear: lower cadence; grinding at 40 rpm costs power
    p_grind, c = _sim_avg(tr, 8, 5.4, 40 / 60 * 5.4 * 2.1)
    assert c == pytest.approx(40, abs=2) and p_grind < 0.8 * 0.95 * 250
    # spinning past 110 rpm caps it; spun out (150+) it stops pedalling
    p_spin, c = _sim_avg(tr, 0, 1.0, 130 / 60 * 1.0 * 2.1)
    assert c > 120 and p_spin < 0.6 * 0.72 * 250
    p, c = _sim_avg(tr, -8, 1.0, 170 / 60 * 2.1)
    assert p == 0 and c == 0
    # effort scales it; ERG holds the target whatever the gear
    tr.effort = 1.5
    p, _ = _sim_avg(tr, 0, 2.4, v90)
    assert p == pytest.approx(1.5 * 0.72 * 250, rel=0.06)
    tr.target = 300
    p, _ = _sim_avg(tr, 0, 1.0, 50 / 60 * 2.1)
    assert p == pytest.approx(300, rel=0.05)


def test_sim_trainer_without_a_ride_spins_as_before():
    import random
    from statistics import mean
    from simbici.ble.devices import Metrics, SimTrainer
    random.seed(2)
    tr = SimTrainer(Metrics(), ftp=200)
    out = [tr.step(0.5) for _ in range(60)][30:]
    assert mean(c for _, c in out) == pytest.approx(88, abs=2)
    assert mean(p for p, _ in out) == pytest.approx(144, rel=0.06)


def test_sim_heart_rate_follows_power_with_lag_and_a_ceiling():
    from simbici.ble.devices import Metrics, SimHeartRate
    h = SimHeartRate(Metrics(), ftp=200, max_hr=190)
    assert h.target(0) == 60 and h.target(200) == pytest.approx(172, abs=1) and h.target(600) == 190
    h.hr = 100.0
    for _ in range(30):                                        # 30 s at FTP: ~63 % of the way
        h.step(200, 1.0)
    assert 140 < h.hr < 150
    for _ in range(600):
        h.step(500, 1.0)
    assert h.hr <= 190 and h.hr > 188
    for _ in range(60):                                        # recovery is slower than the rise
        h.step(0, 1.0)
    assert 100 < h.hr < 120
