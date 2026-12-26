"""ANT+ support, tested against a fake ANT node (no USB stick needed).

Page layouts are built by hand from the ANT+ profiles (FE-C, Bicycle Power, Heart Rate,
Bike Speed & Cadence), not with our own encoders, so a mistake can't cancel itself out.
"""
import asyncio
import errno
import json
import math
import sys

import pytest

import simbici.ble.devices as bdev
from simbici.ant import devices as adev
from simbici.ant import node as anode
from simbici.ant import profiles as A
from simbici.ant.fake import FakeAntNode
from simbici.ble.devices import DeviceManager


def run(coro):
    return asyncio.run(coro)


async def until(cond, timeout=10.0, what="condition"):     # returns as soon as cond() holds
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.01)


async def receive_until(ws, pred, what, timeout=15.0, tick=None):
    """The first websocket message pred() accepts, within ``timeout`` in all: the server sends
    other messages meanwhile, so a timeout on each receive alone could wait forever. ``tick``
    runs between messages (a sensor broadcasting again, as a real one does)."""
    end = asyncio.get_running_loop().time() + timeout
    while True:
        left = end - asyncio.get_running_loop().time()
        if left <= 0:
            raise AssertionError(f"timed out waiting for {what}")
        if tick:
            tick()
        try:
            msg = await ws.receive(timeout=min(0.5, left))
        except asyncio.TimeoutError:
            continue
        m = json.loads(msg.data)
        if pred(m):
            return m


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    monkeypatch.setattr(adev.AntStick, "RETRY_S", 0.05)


def manager(fake):
    dm = DeviceManager()
    dm.ant_node_factory = lambda: fake
    return dm


def page(*b):
    assert len(b) == 8
    return bytes(b)


# ------------------------------------------------------------ addresses --

def test_addresses():
    assert A.address("fec", 12345) == "ant:fec:12345"
    assert A.parse_address("ant:fec:12345") == ("fec", 12345)
    assert A.parse_address("ant:spdcad:7") == ("spdcad", 7)
    for bad in ("ant:xyz:1", "ant:fec:", "ant:fec:70000", "AA:BB:CC:DD:EE:FF", "ant:hr:-1"):
        assert A.parse_address(bad) is None


# ------------------------------------------------------------------ FE-C --

def test_fec_page16_general():
    # equipment type 25 (trainer), elapsed, distance, speed 8.333 m/s, HR 142, state 3 (in use)
    g = A.decode_fec_general(page(0x10, 0x19, 40, 12, 0x8D, 0x20, 142, 0x30 | 0x04))
    assert g.equipment_type == A.FE_TRAINER
    assert g.speed_kmh == pytest.approx(8.333 * 3.6)
    assert g.hr == 142 and g.fe_state == 3
    g = A.decode_fec_general(page(0x10, 0x19, 0, 0, 0xFF, 0xFF, 0xFF, 0x20))
    assert g.speed_kmh is None and g.hr is None


def test_fec_page25_trainer():
    # 300 W = 0x12C: LSB in byte 5, MSN in byte 6 bits 0-3; user config required (bit 6 -> 0x40)
    t = A.decode_fec_trainer(page(0x19, 7, 92, 0x10, 0x27, 0x2C, 0x41, 0x30))
    assert t.power_w == 300 and t.cadence_rpm == 92 and t.event_count == 7
    assert t.accumulated_power == 10000
    assert t.user_config_needed and not t.calibration_needed
    assert t.fe_state == 3 and t.target_status == 0
    t = A.decode_fec_trainer(page(0x19, 0, 0xFF, 0, 0, 0xFF, 0x0F, 0x01))
    assert t.power_w is None and t.cadence_rpm is None and t.target_status == 1


def test_fec_page51_track_resistance_resolution():
    # grade 0.01 % with -200 % offset: 5.25 % -> 20525 = 0x502D; crr 0.004 / 5e-5 = 80
    assert A.fec_track_resistance(5.25, 0.004) == page(0x33, 0xFF, 0xFF, 0xFF, 0xFF, 0x2D, 0x50, 80)
    assert A.fec_track_resistance(-3.5, 0.004)[5:7] == (19650).to_bytes(2, "little")
    for g in (-40.0, -0.01, 0.0, 0.01, 1.23, 12.34, 40.0):
        assert A.decode_fec_control(A.fec_track_resistance(g))["grade_pct"] == pytest.approx(g, abs=1e-9)
    assert A.decode_fec_control(A.fec_track_resistance(1.234))["grade_pct"] == pytest.approx(1.23)
    assert A.decode_fec_control(A.fec_track_resistance(500))["grade_pct"] == pytest.approx(200)
    assert A.decode_fec_control(A.fec_track_resistance(-500))["grade_pct"] == pytest.approx(-200)
    assert A.decode_fec_control(A.fec_track_resistance(0, 0.0063))["crr"] == pytest.approx(0.0063)


def test_fec_page49_target_power_resolution():
    # 0.25 W steps: 212.25 W -> 849 = 0x0351
    assert A.fec_target_power(212.25) == page(0x31, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x51, 0x03)
    for w in (0, 0.25, 100.5, 250.75, 4000):
        assert A.decode_fec_control(A.fec_target_power(w))["watts"] == w
    assert A.decode_fec_control(A.fec_target_power(9999))["watts"] == 4000


def test_fec_pages_48_50_55():
    assert A.fec_basic_resistance(37.5) == page(0x30, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 75)
    assert A.decode_fec_control(A.fec_basic_resistance(37.5))["resistance_pct"] == 37.5
    assert A.fec_wind_resistance(0.51, 0, 1.0) == page(0x32, 0xFF, 0xFF, 0xFF, 0xFF, 51, 127, 100)
    w = A.decode_fec_control(A.fec_wind_resistance(0.4, -10, 0.7))
    assert w == {"page": 50, "wrc": pytest.approx(0.4), "wind_kmh": -10, "drafting": pytest.approx(0.7)}
    # user 75.5 kg -> 7550 = 0x1D7E; bike 9.05 kg / 0.05 = 181 = 0xB5 (LSN in byte 4 bits 4-7,
    # MSB in byte 5); wheel 668 mm -> 66 cm in byte 6 + 8 mm offset in byte 4 bits 0-3
    p = A.fec_user_config(75.5, 9.05, 0.668)
    assert p == page(0x37, 0x7E, 0x1D, 0xFF, 0x58, 0x0B, 66, 0x00)
    d = A.decode_fec_control(p)
    assert d["user_kg"] == pytest.approx(75.5) and d["bike_kg"] == pytest.approx(9.05)
    assert d["wheel_diameter_m"] == pytest.approx(0.668)


def test_fec_request_and_capabilities():
    assert A.fec_request_page(54) == page(0x46, 0xFF, 0xFF, 0xFF, 0xFF, 0x01, 54, 0x01)
    c = A.decode_fec_capabilities(page(0x36, 0xFF, 0xFF, 0xFF, 0xFF, 0xE8, 0x03, 0x07))
    assert c.max_resistance_n == 1000 and c.basic and c.target_power and c.simulation
    c = A.decode_fec_capabilities(page(0x36, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x02))
    assert c.max_resistance_n is None and c.target_power and not c.simulation


# --------------------------------------------------------- bicycle power --

def p16(evt, acc, inst, cad=0xFF):
    return page(0x10, evt & 0xFF, 0xFF, cad, acc & 0xFF, (acc >> 8) & 0xFF, inst & 0xFF, inst >> 8)


def test_power_page16_average_power_and_rollover():
    t = A.PowerTracker()
    t.update(p16(10, 65400, 240, 88))
    assert t.power == 240 and t.cadence == 88          # first message: instantaneous
    t.update(p16(11, 65400 + 250, 260, 90))            # accumulated power rolls over 65536
    assert t.power == 250 and t.cadence == 90
    t.update(p16(13, 65400 + 250 + 2 * 300, 300))      # two events: average of both
    assert t.power == 300
    t.update(p16(255, 1000, 200))
    t.update(p16(0, 1200, 200))                        # event count rolls over 255
    assert t.power == 200
    for _ in range(A.PowerTracker.STALE):              # same event again and again: stopped
        t.update(p16(0, 1200, 200))
    assert t.power == 0


def crank(evt, period, torque, cad=0xFF):
    period &= 0xFFFF
    torque &= 0xFFFF
    return page(0x12, evt & 0xFF, evt & 0xFF, cad, period & 0xFF, period >> 8, torque & 0xFF, torque >> 8)


def test_power_page18_crank_torque_gives_power_and_cadence():
    t = A.PowerTracker()
    t.update(crank(5, 65000, 65300))
    assert t.power is None                              # needs two messages
    dp, dt = 1365, 679                                  # 1/2048 s, 1/32 Nm
    t.update(crank(6, 65000 + dp, 65300 + dt))          # both roll over 65536
    assert t.cadence == pytest.approx(60 * 2048 / dp)   # ~90 rpm
    assert t.power == pytest.approx(128 * math.pi * dt / dp)   # ~200 W
    assert t.power == pytest.approx(200, abs=0.5)
    for _ in range(A.PowerTracker.STALE):
        t.update(crank(6, 65000 + dp, 65300 + dt))
    assert t.power == 0 and t.cadence == 0


def test_power_page17_wheel_torque():
    t = A.PowerTracker()
    t.update(page(0x11, 1, 1, 85, 0, 0, 0, 0))
    t.update(page(0x11, 2, 2, 85, 0x00, 0x04, 0x64, 0x00))   # 1024 / 2048 s, 100 / 32 Nm
    assert t.power == pytest.approx(128 * math.pi * 100 / 1024)
    assert t.cadence == 85


def test_power_page16_wins_over_torque_pages():
    t = A.PowerTracker()
    t.update(p16(1, 0, 180))
    t.update(crank(1, 0, 0))
    t.update(crank(2, 1365, 2000))     # torque says ~589 W, page 16 says 180: page 16 is used
    assert t.power == 180 and t.cadence == pytest.approx(90, abs=0.1)


# ---------------------------------------------------- HR / speed & cadence --

def test_heart_rate_pages():
    assert A.decode_heart_rate(page(0x04, 0x01, 0x02, 0x03, 0x00, 0x04, 0x10, 150)) == 150
    assert A.decode_heart_rate(page(0x84, 0, 0, 0, 0, 0, 0, 72)) == 72      # toggle bit set
    assert A.decode_heart_rate(page(0x00, 0, 0, 0, 0, 0, 0, 0)) is None


def spdcad(ct, cr, st, sr):
    return bytes([ct & 0xFF, (ct >> 8) & 0xFF, cr & 0xFF, (cr >> 8) & 0xFF,
                  st & 0xFF, (st >> 8) & 0xFF, sr & 0xFF, (sr >> 8) & 0xFF])


def test_speed_and_cadence_sensor():
    s = A.SpeedCadence("spdcad", wheel_m=2.1)
    s.update(spdcad(65000, 65535, 65000, 100))
    s.update(spdcad(65000 + 1365, 65535 + 2, 65000 + 1024, 101))   # times and crank revs roll over
    assert s.cadence == pytest.approx(2 * 60 * 1024 / 1365)          # 90 rpm
    assert s.speed_kmh == pytest.approx(2.1 * 3.6)                    # one 2.1 m turn per second
    for _ in range(A.RevCounter.STALE):
        s.update(spdcad(65000 + 1365, 65535 + 2, 65000 + 1024, 101))
    assert s.cadence == 0 and s.speed_kmh == 0


def test_cadence_only_and_speed_only_sensors():
    c = A.SpeedCadence("cad")
    c.update(page(0x80, 0, 0, 0, 0x00, 0x00, 10, 0))
    c.update(page(0x00, 0, 0, 0, 0x00, 0x04, 11, 0))      # one rev in 1024/1024 s
    assert c.cadence == pytest.approx(60) and c.speed_kmh is None
    s = A.SpeedCadence("spd", wheel_m=2.0)
    s.update(page(0x01, 0, 0, 0, 0x00, 0x00, 0, 0))
    s.update(page(0x01, 0, 0, 0, 0x00, 0x02, 1, 0))       # one rev in 0.5 s
    assert s.speed_kmh == pytest.approx(2.0 * 2 * 3.6) and s.cadence is None


# ---------------------------------------------------- channels and roles --

FEC_25 = page(0x19, 1, 90, 0, 0, 250, 0x00, 0x30)
FEC_16 = page(0x10, 0x19, 0, 0, 0x8D, 0x20, 0xFF, 0x30)


def test_devices_share_one_stick_with_a_channel_each():
    fake = FakeAntNode()

    async def go():
        dm = manager(fake)
        dm.configure("auto", 70.0, 8.0)
        await dm.connect("trainer", "ant:fec:1234")
        await dm.connect("hr", "ant:hr:77")
        await dm.connect("power", "ant:pwr:55")
        await dm.connect("cadence", "ant:spdcad:9")
        await until(lambda: len(fake.channels) == 4, what="4 channels")
        assert fake.started == 1                       # one stick for everything
        got = {(c["type"], c["number"], c["period"]) for c in fake.channels.values()}
        assert got == {(17, 1234, 8192), (120, 77, 8070), (11, 55, 8182), (121, 9, 8086)}
        assert all(c["rf"] == 57 for c in fake.channels.values())
        assert all(d.state == "connecting" for d in dm.devices.values())    # searching

        fake.broadcast(17, 1234, FEC_25)
        fake.broadcast(17, 1234, FEC_16)
        fake.broadcast(120, 77, page(0x04, 0, 0, 0, 0, 0, 0, 141))
        fake.broadcast(11, 55, p16(1, 0, 240, 87))
        fake.broadcast(17, 999, FEC_25)                # another trainer nearby: not ours
        assert all(d.state == "connected" for r, d in dm.devices.items() if r != "cadence")
        assert dm.devices["cadence"].state == "connecting"
        r = dm.readings()
        assert r["power"] == 240 and r["hr"] == 141     # power meter wins in auto
        assert r["cadence"] == 87
        assert r["trainer_speed"] == pytest.approx(30.0, abs=0.01)
        dm.configure("trainer", 70.0, 8.0)
        r = dm.readings()
        assert r["power"] == 250 and r["cadence"] == 90
        fake.broadcast(121, 9, spdcad(0, 0, 0, 0))
        fake.broadcast(121, 9, spdcad(1024, 1, 1024, 1))
        assert dm.readings()["cadence"] == pytest.approx(60)      # a cadence sensor comes first
        info = {d["role"]: d for d in dm.info()}
        assert info["trainer"]["kind"] == "ant" and info["trainer"]["device_number"] == 1234
        assert info["trainer"]["controllable"]
        st = dm.ant_status()
        assert st["state"] == "ready" and st["channels_used"] == 4 and st["channels"] == 8

        await dm.disconnect("hr")
        assert len(fake.channels) == 3
        await dm.close()
        assert not fake.running                        # nothing paired: stick released
    run(go())


def test_channels_run_out_and_free_up():
    fake = FakeAntNode(max_channels=2)

    async def go():
        dm = manager(fake)
        await dm.connect("trainer", "ant:fec:1")
        await dm.connect("hr", "ant:hr:2")
        await dm.connect("power", "ant:pwr:3")
        pm = dm.devices["power"]
        await until(lambda: pm.state == "error", what="no free channel")
        assert "channels are in use" in pm.error
        await dm.disconnect("hr")
        await until(lambda: pm.channel is not None, what="channel freed")
        assert pm.state == "connecting" and len(fake.channels) == 2
        await dm.close()
    run(go())


def test_role_mapping():
    stick = adev.AntStick(lambda: FakeAntNode())
    m = bdev.Metrics()
    assert isinstance(adev.make_device("trainer", "ant:fec:1", m, stick), adev.AntFecTrainer)
    pm = adev.make_device("trainer", "ant:pwr:1", m, stick)       # a power meter as read-only trainer
    assert isinstance(pm, adev.AntPowerMeter) and pm.role == "trainer" and not pm.controllable
    pm.handle(p16(1, 0, 222, 80))
    assert m.get("trainer_power") == 222 and m.get("trainer_cadence") == 80 and not m.has("pm_power")
    assert adev.make_device("power", "ant:pwr:1", m, stick).role == "power"
    assert adev.make_device("hr", "ant:hr:1", m, stick).role == "hr"
    for p in ("spdcad", "cad", "spd"):
        assert adev.make_device("cadence", f"ant:{p}:1", m, stick).role == "cadence"
    for role, addr in (("power", "ant:fec:1"), ("hr", "ant:pwr:1"), ("trainer", "ant:hr:1"), ("hr", "ant:bad:1")):
        with pytest.raises(ValueError):
            adev.make_device(role, addr, m, stick)


# --------------------------------------------------------------- control --

def test_fec_control_pages_sent():
    fake = FakeAntNode()

    async def go():
        dm = manager(fake)
        dm.configure("auto", 72.5, 8.0)
        await dm.connect("trainer", "ant:fec:1234")
        tr = dm.trainer
        await until(lambda: tr.channel is not None)
        ch = tr.channel
        fake.broadcast(17, 1234, FEC_25)
        await until(lambda: len(fake.sent) >= 2, what="setup pages")
        assert fake.sent[0] == (ch, A.fec_user_config(72.5, 8.0, 2.1 / math.pi))
        assert fake.sent[1] == (ch, A.fec_request_page(54))
        fake.broadcast(17, 1234, page(0x36, 0xFF, 0xFF, 0xFF, 0xFF, 0xE8, 0x03, 0x07))
        assert tr.info()["modes"] == ["resistance", "erg", "sim"]
        fake.sent.clear()

        await tr.set_grade(4.56, 0.004, 0.2)         # cw 0.2 (0.5 rho CdA) -> FE-C coefficient 0.40
        assert [p for _c, p in fake.sent] == [A.fec_wind_resistance(0.4), A.fec_track_resistance(4.56, 0.004)]
        assert A.decode_fec_control(fake.sent[1][1])["grade_pct"] == pytest.approx(4.56)
        fake.sent.clear()
        await tr.set_grade(-2.0, 0.004, 0.2)         # same air drag: only the grade
        assert [p for _c, p in fake.sent] == [A.fec_track_resistance(-2.0, 0.004)]
        fake.sent.clear()
        await tr.set_target_power(212.25)
        assert fake.sent == [(ch, page(0x31, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x51, 0x03))]

        fake.sent.clear()                             # weight changed in settings: sent again
        dm.configure("auto", 80.0, 8.0)
        await until(lambda: fake.sent, what="user config")
        assert A.decode_fec_control(fake.sent[0][1])["user_kg"] == pytest.approx(80.0)

        # (a request while the last one is still being sent is dropped: the trainer asks again)
        await until(lambda: tr._setup_task.done(), what="the send to finish")
        fake.sent.clear()                             # the trainer asks for user configuration
        tr._config_at = -1e9
        fake.broadcast(17, 1234, page(0x19, 2, 90, 0, 0, 250, 0x40, 0x30))
        await until(lambda: fake.sent, what="user config on request")
        assert fake.sent[0][1][0] == 0x37
        await dm.close()
    run(go())


def test_session_drives_an_fec_trainer():
    """The ride loop's set_grade / set_target_power reach the trainer as FE-C pages."""
    from pathlib import Path
    import tempfile

    from simbici.config import Settings
    from simbici.route import Route, build_route
    from simbici.session import RideSession

    fake = FakeAntNode()
    gpx = (Path(__file__).parent.parent / "simbici" / "samples" / "mt-buffalo.gpx").read_bytes()

    async def go():
        dm = manager(fake)
        await dm.connect("trainer", "ant:fec:5")
        await until(lambda: dm.trainer.channel is not None)
        fake.broadcast(17, 5, FEC_25)
        with tempfile.TemporaryDirectory() as d:
            sess = RideSession(Route(build_route(gpx, elevation_source="gpx")), Settings(), dm, Path(d))
            sess.state = "riding"
            fake.sent.clear()
            await sess._drive_trainer()
            await until(lambda: any(p[0] == 0x33 for _c, p in fake.sent), what="track resistance")
            sess.mode, sess.erg_watts = "erg", 180
            await until(lambda: sess._trainer_write.done())
            await sess._drive_trainer()
            await until(lambda: any(p[0] == 0x31 for _c, p in fake.sent), what="target power")
            assert A.decode_fec_control([p for _c, p in fake.sent if p[0] == 0x31][-1])["watts"] == 180
        await dm.close()
    run(go())


# ------------------------------------------------------------ robustness --

def test_signal_loss_and_reacquire_resend_the_last_command():
    fake = FakeAntNode()

    async def go():
        dm = manager(fake)
        await dm.connect("trainer", "ant:fec:1234")
        tr = dm.trainer
        await until(lambda: tr.channel is not None)
        fake.broadcast(17, 1234, FEC_25)
        await until(lambda: len(fake.sent) >= 2)
        await tr.set_target_power(150)
        fake.lose_signal(tr.channel)                  # out of range: back to searching
        assert tr.state == "connecting"
        fake.sent.clear()
        fake.broadcast(17, 1234, FEC_25)              # found again
        assert tr.state == "connected"
        await until(lambda: any(p == A.fec_target_power(150) for _c, p in fake.sent), what="ERG resent")

        tr.watchdog(tr.last_data + adev.SIGNAL_LOST_S + 1)   # silent without a radio event: watchdog
        assert tr.state == "connecting"

        old = tr.channel                              # the radio closed the channel: reopened
        fake.close_by_radio(old)
        await until(lambda: tr.channel is not None and tr.channel in fake.channels, what="reopened")
        await dm.close()
    run(go())


def test_stick_unplugged_and_replugged():
    fake = FakeAntNode()

    async def go():
        dm = manager(fake)
        await dm.connect("hr", "ant:hr:77")
        await dm.connect("power", "ant:pwr:55")
        await until(lambda: len(fake.channels) == 2)
        fake.broadcast(120, 77, page(0x04, 0, 0, 0, 0, 0, 0, 120))
        fake.unplug()
        hr = dm.devices["hr"]
        assert hr.state == "error" and "unplugged" in hr.error
        assert dm.ant_status()["state"] == "absent"
        await asyncio.sleep(0.2)                      # retries while it's away
        assert hr.state == "error"
        fake.plug()
        await until(lambda: len(fake.channels) == 2, what="channels reopened")
        assert fake.started == 2
        # (set just after the channels open: a slow machine could look in between)
        await until(lambda: all(d.state == "connecting" for d in dm.devices.values()), what="devices connecting")
        fake.broadcast(120, 77, page(0x04, 0, 0, 0, 0, 0, 0, 125))
        assert hr.state == "connected" and dm.readings()["hr"] == 125
        await dm.close()
    run(go())


def test_no_stick_and_permission_errors():
    async def go():
        dm = manager(FakeAntNode(present=False))
        await dm.connect("hr", "ant:hr:1")
        hr = dm.devices["hr"]
        await until(lambda: hr.state == "error")
        assert "no ANT+ USB stick" in hr.error
        found, msg = await dm.ant_stick().scan(0.05)
        assert found == [] and "no ANT+ USB stick" in msg
        await dm.close()

        dm = manager(FakeAntNode(error=anode._usb_error_message(OSError(errno.EACCES, "Access denied"))))
        await dm.connect("hr", "ant:hr:1")
        await until(lambda: dm.devices["hr"].state == "error")
        assert "udev" in dm.devices["hr"].error and dm.ant_status()["state"] == "error"
        await dm.close()
    run(go())
    assert "another program" in anode._usb_error_message(OSError(errno.EBUSY, "Resource busy"))


def test_missing_openant_is_a_clear_message(monkeypatch):
    anode.openant_status.cache_clear()
    monkeypatch.setitem(sys.modules, "openant", None)      # import openant -> ImportError
    try:
        ok, msg = anode.openant_status()
        assert not ok and "simbici[ant]" in msg
        with pytest.raises(anode.AntUnavailable):
            anode.OpenAntNode().start(lambda *a: None, lambda *a: None, lambda *a: None)

        async def go():
            dm = DeviceManager()                           # the real node factory
            assert dm.ant_status() == {"state": "unavailable", "message": msg, "channels": 0, "channels_used": 0}
            res = await dm.scan(0.05, ble=False)
            assert res["devices"] == [] and "simbici[ant]" in res["ant"]
            await dm.connect("trainer", "ant:fec:3")
            tr = dm.trainer
            await until(lambda: tr.state == "error")
            assert "simbici[ant]" in tr.error
            await dm.close()
        run(go())
    finally:
        anode.openant_status.cache_clear()


# ------------------------------------------------------------------ scan --

def test_scan_finds_one_device_per_profile_and_paired_ones():
    fake = FakeAntNode()
    for t, n in ((17, 1234), (120, 77), (11, 55), (122, 8)):
        fake.add_device(t, n)

    async def go():
        dm = manager(fake)
        await dm.connect("hr", "ant:hr:77")
        await until(lambda: len(fake.channels) == 1)
        fake.broadcast(120, 77, page(0x04, 0, 0, 0, 0, 0, 0, 120))
        task = asyncio.create_task(dm.ant_stick().scan(0.3))
        await until(lambda: len(fake.channels) == 7, what="wildcard channels")   # 1 paired + 6 profiles
        assert sorted(c["number"] for c in fake.channels.values()) == [0, 0, 0, 0, 0, 0, 77]
        for t, n in ((17, 1234), (11, 55), (122, 8)):
            fake.broadcast(t, n, page(0x10, 0, 0, 0, 0, 0, 0, 0))
        found, msg = await task
        assert msg == ""
        by = {d["address"]: d for d in found}
        assert set(by) == {"ant:fec:1234", "ant:pwr:55", "ant:cad:8", "ant:hr:77"}
        assert by["ant:fec:1234"]["kinds"] == ["trainer"] and by["ant:pwr:55"]["kinds"] == ["power"]
        assert by["ant:cad:8"]["kinds"] == ["cadence"] and by["ant:hr:77"]["ant"]
        assert len(fake.channels) == 1                 # wildcard channels closed again
        await dm.close()
    run(go())


def test_scan_and_pair_over_the_websocket(tmp_path, monkeypatch):
    import simbici.server as server
    from aiohttp.test_utils import TestClient, TestServer
    from simbici import config

    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))

    async def no_ble(timeout=8.0):
        return []
    monkeypatch.setattr(bdev, "scan", no_ble)
    fake = FakeAntNode()
    fake.add_device(17, 4321)

    async def go():
        app = server.make_app(sim=False)
        app[server.CORE].devices.ant_node_factory = lambda: fake
        c = TestClient(TestServer(app))
        await c.start_server()
        try:
            ws = await c.ws_connect("/ws")

            async def beacon():
                await until(lambda: any(ch["number"] == 0 and ch["type"] == 17 for ch in fake.channels.values()))
                fake.broadcast(17, 4321, FEC_25)
            b = asyncio.create_task(beacon())
            await ws.send_json({"cmd": "scan", "timeout": 0.3})
            m = await receive_until(ws, lambda m: m["type"] == "scan", "the scan's result")
            await b
            assert [d["address"] for d in m["devices"]] == ["ant:fec:4321"] and m["error"] == ""
            await ws.send_json({"cmd": "connect", "role": "trainer", "address": "ant:fec:4321", "name": "My trainer"})
            await until(lambda: any(ch["number"] == 4321 for ch in fake.channels.values()))
            m = await receive_until(ws, lambda m: m["type"] == "devices" and m["devices"] and m["devices"][0]["state"] == "connected",
                                    "the trainer connected", tick=lambda: fake.broadcast(17, 4321, FEC_25))
            assert m["devices"][0]["name"] == "My trainer" and m["ant"]["state"] == "ready"
            assert config.Settings.load().trainer_address == "ant:fec:4321"
            await ws.send_json({"cmd": "connect", "role": "hr", "address": "ant:fec:4321"})
            await receive_until(ws, lambda m: m["type"] == "error", "the wrong role's error")   # nothing saved
            assert config.Settings.load().hr_address == ""
            await ws.close()
        finally:
            await c.close()
    run(go())
