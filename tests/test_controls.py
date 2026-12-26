"""Zwift Ride / Play / Click controllers: message decoding, the BLE handshake (with a
fake BLE client), button -> action mapping, and the WebSocket path to the UI."""
import asyncio
import json
import shutil
import subprocess
import time

import pytest

import simbici.server as server
from simbici.ble import protocol as P
from simbici.ble.devices import BleZwiftController, DeviceManager, Metrics
from simbici.config import Settings
from simbici.controls import DEFAULT_MAP, ButtonMapper
from simbici.route import Route, build_route
from simbici.session import RideSession
from simbici.workout import Workout, parse_zwo

from test_server import ROOT, client, env, upload  # noqa: F401  (pytest fixture)


# ---------------------------------------------------- protobuf encoding ---
# Messages are built here from first principles, independently of the parser.

def varint(v: int) -> bytes:
    out = b""
    while True:
        b, v = v & 0x7F, v >> 7
        if v:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def field_varint(n: int, v: int) -> bytes:
    return varint(n << 3) + varint(v)


def field_bytes(n: int, b: bytes) -> bytes:
    return varint(n << 3 | 2) + varint(len(b)) + b


def sint(v: int) -> int:   # zigzag
    return (v << 1) ^ (v >> 31)


ALL_UP = 0xFFFFFFFF


def ride(held_bits: int = 0, paddles=()) -> bytes:
    msg = field_varint(1, ALL_UP & ~held_bits)
    for loc, value in paddles:
        msg += field_bytes(3, field_varint(1, loc) + field_varint(2, sint(value)))
    return bytes([P.MSG_RIDE]) + msg


def play(right: bool, pressed=(), lr: int = 0) -> bytes:
    # Released = 1; pressed fields are 0, which encoders leave out.
    msg = b"" if right else field_varint(1, 1)
    for n in range(2, 8):
        if n not in pressed:
            msg += field_varint(n, 1)
    if lr:
        msg += field_varint(8, sint(lr))
    return bytes([P.MSG_PLAY]) + msg


# ------------------------------------------------------------- parsing ---

def test_ride_bitmap_bits_are_inverted():
    assert P.parse_zwift_message(ride()).buttons == frozenset()
    assert P.parse_zwift_message(ride(0x10)).buttons == {"a"}
    m = P.parse_zwift_message(ride(0x1000 | 0x0200 | 0x0002))
    assert m.kind == "buttons" and m.buttons == {"shift_up_right", "shift_down_left", "up"}


def test_every_ride_button_has_a_name_and_a_default_action():
    for bit, name in P.RIDE_BUTTON_BITS.items():
        assert P.parse_zwift_message(ride(bit)).buttons == {name}
    for name in ("shift_up_left", "shift_down_left", "shift_up_right", "shift_down_right", "a", "b", "y", "z",
                 "up", "down", "left", "right", "paddle_left", "paddle_right", "plus", "minus"):
        assert name in DEFAULT_MAP


def test_ride_analog_paddles_need_a_real_pull():
    assert P.parse_zwift_message(ride(paddles=[(0, -100)])).buttons == {"paddle_left"}
    assert P.parse_zwift_message(ride(paddles=[(1, 60)])).buttons == {"paddle_right"}
    assert P.parse_zwift_message(ride(paddles=[(1, 10), (0, -24)])).buttons == frozenset()   # drift
    assert P.parse_zwift_message(ride(paddles=[(2, 100)])).buttons == frozenset()           # unused location


def test_ride_message_without_bitmap_is_not_all_pressed():
    m = P.parse_zwift_message(bytes([P.MSG_RIDE]) + field_bytes(3, field_varint(1, 0)))
    assert m.kind == "other"


def test_play_left_and_right_pads():
    assert P.parse_zwift_message(play(right=True)).buttons == frozenset()
    assert P.parse_zwift_message(play(right=True, pressed=[4])).buttons == {"a"}
    assert P.parse_zwift_message(play(right=True, pressed=[6])).buttons == {"side_right"}
    assert P.parse_zwift_message(play(right=False, pressed=[2, 7])).buttons == {"up", "onoff_left"}
    assert P.parse_zwift_message(play(right=False, lr=-100)).buttons == {"paddle_left"}
    assert P.parse_zwift_message(play(right=True, lr=40)).buttons == frozenset()


def test_click_v1_plus_minus():
    assert P.parse_zwift_message(bytes([P.MSG_CLICK]) + field_varint(1, 1) + field_varint(2, 1)).buttons == frozenset()
    assert P.parse_zwift_message(bytes([P.MSG_CLICK]) + field_varint(2, 1)).buttons == {"plus"}
    assert P.parse_zwift_message(bytes([P.MSG_CLICK]) + field_varint(1, 1)).buttons == {"minus"}


def test_battery_idle_and_garbage():
    assert P.parse_zwift_message(bytes([P.MSG_BATTERY]) + field_varint(1, 0) + field_varint(2, 87)).battery == 87  # Ride
    assert P.parse_zwift_message(bytes([P.MSG_BATTERY, 0x08, 64])).battery == 64                                 # Click/Play
    assert P.parse_zwift_message(bytes([P.MSG_EMPTY])).kind == "idle"
    for junk in (b"", b"\x23\xff", b"\x07\x0a\x05ab", b"\x99hello", b"RideOn\x01\x03"):
        assert P.parse_zwift_message(junk).kind in ("other", "idle")   # never raises


def test_controller_type_from_scan_data():
    assert P.zwift_controller_type({0x094A: bytes([0x07, 1, 2])}) == ("ride", "right")
    assert P.zwift_controller_type({0x094A: bytes([0x09])}) == ("click", "")
    assert P.zwift_controller_type({0x094A: bytes([0x42])}) is None       # other Zwift hardware
    assert P.zwift_controller_type({0x004C: bytes([0x07])}) is None       # not Zwift
    assert P.zwift_controller_type({}) is None
    assert P.zwift_controller_name("ride", "left") == "Zwift Ride (left)"


# ---------------------------------------------------------- the device ---

class FakeService:
    def get_characteristic(self, uuid):
        return uuid


class FakeServices:
    def __init__(self, uuids):
        self.uuids = set(uuids)

    def get_service(self, uuid):
        return FakeService() if uuid in self.uuids else None


class FakeClient:
    def __init__(self, services):
        self.services = FakeServices(services)
        self.notify = {}
        self.writes = []

    async def read_gatt_char(self, uuid):
        assert uuid == P.DEVICE_INFO_FIRMWARE
        return b"1.2.0\x00"

    async def start_notify(self, char, cb):
        self.notify[char] = cb

    async def write_gatt_char(self, char, data, response=True):
        self.writes.append((char, bytes(data), response))


def test_handshake_subscribes_then_sends_ride_on():
    async def go():
        dev = BleZwiftController(Metrics(), "AA:BB", "Zwift Ride")
        presses = []
        dev.on_button = presses.append
        fc = FakeClient([P.ZWIFT_RIDE_SERVICE])
        await dev._setup(fc)
        assert set(fc.notify) == {P.ZWIFT_ASYNC, P.ZWIFT_SYNC_TX}
        assert fc.writes == [(P.ZWIFT_SYNC_RX, b"RideOn", False)]
        assert dev.firmware == "1.2.0"
        fc.notify[P.ZWIFT_ASYNC](None, bytearray(ride(0x10)))
        return presses
    assert asyncio.run(go()) == ["a"]


def test_old_firmware_service_uuid_also_works():
    fc = FakeClient([P.ZWIFT_SERVICE])
    asyncio.run(BleZwiftController(Metrics(), "AA")._setup(fc))
    assert fc.writes


def test_locked_controller_explains_and_stops_retrying():
    dev = BleZwiftController(Metrics(), "AA")
    dev._want = True
    with pytest.raises(RuntimeError, match="locks the Zwift Ride V2"):
        asyncio.run(dev._setup(FakeClient([P.FTMS_SERVICE])))
    assert dev._want is False


def test_buttons_fire_once_per_press_and_battery_updates():
    dev = BleZwiftController(Metrics(), "AA")
    presses, changes = [], []
    dev.on_button = presses.append
    dev.on_change = lambda: changes.append(1)
    for msg in (ride(0x1000), ride(0x1000), ride(0x1000), ride(), ride(0x1000), ride(0x1000 | 0x10), ride()):
        dev.handle(msg)       # the controller repeats its state while a button is held
    assert presses == ["shift_up_right", "shift_up_right", "a"]
    dev.handle(bytes([P.MSG_BATTERY, 0x08, 50]))
    dev.handle(bytes([P.MSG_BATTERY, 0x08, 50]))
    assert dev.battery == 50 and len(changes) == 1
    assert dev.info()["battery"] == 50


def test_manager_routes_presses_and_picks_controller_slots():
    async def go():
        dm = DeviceManager()
        got = []
        dm.on_button = got.append
        dev = BleZwiftController(dm.metrics, "AA")
        dev.start = dev.stop = _noop    # no Bluetooth here
        await dm.attach(dev)
        dev.handle(ride(0x20))
        assert dm.controller_slot("AA") == "controls"
        assert dm.controller_slot("BB") == "controls2"
        with pytest.raises(ValueError):
            await dm.connect("controls", "sim")
        return got
    assert asyncio.run(go()) == ["b"]


async def _noop(*_a, **_k):
    pass


# ------------------------------------------------------------- actions ---

GPX = (ROOT / "simbici" / "samples" / "mt-buffalo.gpx").read_bytes()
ZWO = (ROOT / "simbici" / "workouts" / "sweet-spot-3x10.zwo").read_bytes()


def make_session(tmp_path, workout=False):
    return RideSession(Route(build_route(GPX, elevation_source="gpx")), Settings(), DeviceManager(), tmp_path,
                       workout=Workout(parse_zwo(ZWO)) if workout else None)


def test_actions_on_a_ride(tmp_path):
    async def go():
        s = make_session(tmp_path)
        m = ButtonMapper()
        assert await m.apply(s, "pause") == "Riding" and s.state == "riding"
        assert s.gear == 12                                   # default real gear 36x15 = virtual gear 12
        assert await m.apply(s, "gear_up") == "Gear 13"
        await m.apply(s, "gear_up")
        assert await m.apply(s, "gear_down") == "Gear 13"
        assert await m.apply(s, "erg") == "ERG on" and s.mode == "erg"
        before = s.erg_watts
        assert (await m.apply(s, "harder")).startswith("ERG") and s.erg_watts == before + 10
        assert await m.apply(s, "erg") == "ERG off" and s.mode == "sim"
        assert await m.apply(s, "harder") == ""          # free ride: nothing to make harder
        assert await m.apply(s, "skip") == ""            # no workout
        assert await m.apply(s, "pause") == "Paused" and s.state == "paused"
        await s.stop()
        assert await m.apply(s, "gear_up") == ""         # finished rides ignore buttons
        assert await m.apply(None, "gear_up") == ""
    asyncio.run(go())


def test_workout_skip_needs_two_presses(tmp_path):
    async def go():
        s = make_session(tmp_path, workout=True)
        m = ButtonMapper()
        await m.apply(s, "pause")
        assert (await m.apply(s, "harder")) == "Intensity 105%"
        t0 = s.workout_t
        assert "again" in await m.apply(s, "skip") and s.workout_t == t0
        assert await m.apply(s, "skip") == "Segment skipped" and s.workout_t > t0
        assert await m.apply(s, "erg") == "ERG off" and s.workout_erg is False
        await s.stop()
    asyncio.run(go())


def test_remapping_and_disabling_buttons():
    m = ButtonMapper({"y": "skip", "a": "none", "b": "made-up"})
    assert m.action_for("y") == "skip"
    assert m.action_for("a") is None and m.action_for("b") is None
    assert m.action_for("shift_up_right") == "gear_up" and m.action_for("unknown") is None


# ------------------------------------------------- over the WebSocket ---

def test_button_presses_reach_the_ride_and_the_ui(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-buffalo.gpx")).json()
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"]})
            await ws.send_json({"cmd": "button", "button": "a"})                 # start riding
            await ws.send_json({"cmd": "button", "button": "shift_up_right"})
            await ws.send_json({"cmd": "button", "button": "shift_up_right"})
            await ws.send_json({"cmd": "button", "button": "right"})             # camera: for the UI
            controls, state = [], None
            deadline = asyncio.get_running_loop().time() + 10
            while asyncio.get_running_loop().time() < deadline and (len(controls) < 4 or not state):
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "control":
                    controls.append(msg)
                if msg["type"] == "state" and msg["gear"] == 14 and msg["state"] == "riding":
                    state = msg
            assert [m["action"] for m in controls] == ["pause", "gear_up", "gear_up", "camera"]
            assert controls[2]["message"] == "Gear 14" and state
            await ws.send_json({"cmd": "end"})
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())


def test_buttons_work_the_page_while_a_menu_or_dialog_is_open(env, monkeypatch):  # noqa: F811
    """Outside a ride every button goes to the page used last; in a ride only while that page
    has something open, and the shifters shift all the same."""
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = await client(sim=True)
        core = c.app[server.CORE]
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-buffalo.gpx")).json()
            old, ws = await c.ws_connect("/ws"), await c.ws_connect("/ws")

            async def shows(sock, **kw):
                await sock.send_json({"cmd": "nav", "page": True, **kw})
                await asyncio.sleep(0.05)

            async def next_of(sock, *kinds):
                while True:
                    m = json.loads((await sock.receive(timeout=5)).data)
                    if m["type"] in kinds:
                        return m

            assert (await core.press("a"))["type"] == "control"        # no page said anything: as before
            await shows(old, open=True, used=True)
            await shows(ws, open=True, used=True)
            await shows(old, open=True)                                # it redrew: nobody touched it
            assert await core.press("a") == {"type": "nav", "button": "a", "action": "pause"}
            assert (await next_of(ws, "nav"))["button"] == "a"
            assert (await core.press("shift_up_right"))["type"] == "nav"       # no ride: tabs

            await ws.send_json({"cmd": "start_route", "route_id": body["id"]})
            await next_of(ws, "session")
            await shows(ws, riding=True, open=False)
            await shows(old, open=True)                                # a second screen left on the menu
            assert (await core.press("a"))["message"] == "Riding"
            gear = core.session.gear
            assert (await core.press("z"))["action"] == "menu"
            await shows(ws, riding=True, open=True)                    # its controls are open
            assert (await core.press("a"))["type"] == "nav" and core.session.state == "riding"
            assert (await core.press("shift_up_right"))["message"] == f"Gear {gear + 1}"
            core.settings.controller_buttons = {"a": "gear_up", "b": "menu"}
            assert (await core.press("a"))["type"] == (await core.press("b"))["type"] == "nav"     # A still answers a dialog
            core.settings.controller_buttons = {}
            await ws.send_json({"cmd": "nav", "page": False, "riding": True})   # out of sight: the ride's again
            await asyncio.sleep(0.05)
            assert (await core.press("a"))["message"] == "Paused"
            await shows(ws, riding=False, open=True)                   # reloaded mid-ride: it shows the menu
            assert (await core.press("a"))["type"] == "nav"
            assert (await core.press("shift_up_right"))["type"] == "control"
            again = await c.ws_connect("/ws")
            await shows(again, open=True)                              # back after a lost connection: not used
            assert core.nav_page() is not None and list(core.nav_pages)[0] is not core.nav_page()
            for sock in (old, again):
                await sock.close()
            await asyncio.sleep(0.05)
            assert len(core.nav_pages) == 1
            await ws.send_json({"cmd": "end"})
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())


def test_the_handlebar_does_not_start_a_race_before_the_gun(env):  # noqa: F811
    class Race:
        def __init__(self, at):
            self.at = at

        def my_start_local(self):
            return self.at

    class Session:
        race_event_id, state, route, started = "ev", "ready", None, 0

        async def start(self):
            self.started += 1
            self.state = "riding"

    async def go():
        c = await client(sim=True)
        core = c.app[server.CORE]
        try:
            core.session, core.race_ctl = Session(), Race(time.time() + 60)
            await core.press("a")
            assert core.session.started == 0
            core.race_ctl = Race(time.time() - 1)
            await core.press("a")
            assert core.session.started == 1
        finally:
            core.session = core.race_ctl = None
            await c.close()
    asyncio.run(go())


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_handlebar_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/handlebar.test.mjs")], capture_output=True, text=True,
                       timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr


def test_controller_remembered_in_settings(env, monkeypatch):  # noqa: F811
    connected = []

    async def fake_connect(self, role, address, name="", ftp=200):
        connected.append((role, address))

    monkeypatch.setattr(DeviceManager, "connect", fake_connect)

    async def go():
        c = await client(sim=False)
        try:
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "connect", "role": "controls", "address": "AA:BB", "name": "Zwift Ride (right)"})
            await asyncio.sleep(0.2)
            st = await (await c.get("/api/settings")).json()
            assert st["controls_address"] == "AA:BB"
            await ws.send_json({"cmd": "forget", "role": "controls"})
            await asyncio.sleep(0.2)
            assert (await (await c.get("/api/settings")).json())["controls_address"] == ""
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())
    assert connected == [("controls", "AA:BB")]


# ------------------------------------------------------- turning around ---

def test_down_twice_turns_a_free_ride_around(tmp_path):
    """On a one-way ride ↓ turns around (pressed twice): the ride becomes the road so far,
    then back down to the start, and ends there. With a workout or ERG it stays "easier"."""
    async def go():
        s = make_session(tmp_path)
        m = ButtonMapper()
        assert m.action_for("down") == "easier_or_turn"
        await m.apply(s, "pause")
        assert "start" in (await m.apply(s, "turn_around")).lower()     # still at the start
        s.distance = 1234.0
        pts0, rid = s.route.data["points"], s.route.id
        assert "again" in await m.apply(s, "easier_or_turn")
        assert s.route.data is not None and not s.route.data.get("turned")
        assert (await m.apply(s, "easier_or_turn")).startswith("Turned around")
        r = s.route.data
        assert r["turned"] and r["turnaround_m"] == pytest.approx(1234.0, abs=0.1)
        assert s.route.length == pytest.approx(2468.0, abs=0.2) and s.route.id == rid
        assert r["points"][0][:3] == pts0[0][:3] and r["points"][-1][:3] == pts0[0][:3]   # back at the start
        assert s.route.at(1300).ele == pytest.approx(s.route.at(1168).ele, abs=0.5)   # the same road back
        assert s.route.at(1300).grade == pytest.approx(-s.route.at(1168).grade, abs=0.5)
        assert s.finish_at is None and s.ghost is None
        assert all(c["end_m"] <= 1234.5 for c in s.climbs)
        assert await m.apply(s, "turn_around") == "Too close to the start or the turn"   # only once
        s.distance = 2468.0
        assert s._at_finish()
        await s.stop()
    asyncio.run(go())


def test_down_is_easier_in_a_workout_and_turning_is_refused_on_loops(tmp_path):
    async def go():
        s = make_session(tmp_path, workout=True)
        m = ButtonMapper()
        await m.apply(s, "pause")
        s.distance = 1000.0
        assert await m.apply(s, "easier_or_turn") == "Intensity 95%"
        await s.stop()
        loop = make_session(tmp_path)
        loop.route.loop = True
        loop.distance = 1000.0
        assert loop.can_turn_around() == "Only on one-way rides"
        loop.route.loop = False
        loop.race_event_id = "e1"
        assert loop.can_turn_around() == "Not in a race or group ride"
    asyncio.run(go())


def test_turning_an_out_and_back_on_the_way_up(tmp_path):
    from simbici.route import out_and_back
    data = out_and_back(build_route(GPX, elevation_source="gpx"))
    s = RideSession(Route(data), Settings(), DeviceManager(), tmp_path)
    s.distance = 800.0
    assert s.turn_around()
    assert s.route.data["turnaround_m"] == pytest.approx(800.0, abs=0.1)
    assert s.route.length == pytest.approx(1600.0, abs=0.2)
    assert "out and back" not in s.route.name.replace("(turned", "")
    s.distance = data["turnaround_m"] + 10    # past a turn already: no
    assert s.can_turn_around()


def test_turning_around_tells_the_ui_the_new_road(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-buffalo.gpx")).json()
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"]})
            core = c.server.app[server.CORE]
            deadline = asyncio.get_running_loop().time() + 5
            while core.session is None and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.02)
            core.session.distance = 900.0
            await ws.send_json({"cmd": "button", "button": "down"})
            await ws.send_json({"cmd": "button", "button": "down"})
            controls = []
            while len(controls) < 2:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "control":
                    controls.append(msg)
            assert "again" in controls[0]["message"] and "turned" not in controls[0]
            t = controls[1]["turned"]
            assert controls[1]["action"] == "easier_or_turn"
            assert abs(t["turnaround_m"] - 900.0) < 30 and isinstance(t["climbs"], list)
            assert core.session.route.length == 2 * core.session.route.data["turnaround_m"]
        finally:
            await c.close()
    asyncio.run(go())


def test_turned_at_interpolates_between_the_points_around_the_turn():
    from simbici.route import turned_at
    data = {"id": "r", "name": "Hill", "loop": False,
            "points": [[0, 0, 0, 0.0], [0, 0.001, 10, 90.0], [0, 0.002, 20, 100.0], [0, 0.003, 5, 110.0]]}
    up = turned_at(data, 100.4)["points"][:4]
    assert up[2][3] == 100.0 and up[3][3] == 100.4
    assert up[3][2] == pytest.approx(20 - 15 * 0.04)          # between 100 m and 110 m, not past 100 m
    assert [p[3] for p in turned_at(data, 100.0)["points"]][:4] == [0.0, 90.0, 100.0, 110.0]   # back past 90 m
    r = turned_at(data, 95.0)
    assert r["distance_m"] == 190.0 and r["points"][-1][3] == 190.0


def test_a_turned_ride_is_not_a_ghost_nor_the_whole_climb(tmp_path):
    from simbici import ghost, motivation
    for i, extra in enumerate(({}, {"turned_at_m": 6000.0})):
        (tmp_path / f"a{i}.json").write_text(json.dumps({"summary": {
            "id": f"a{i}", "route_id": "r", "route_name": "Hill (out and back)", "out_and_back": True,
            "distance_m": 12000.0, "elapsed_s": 3000, "start": "2026-12-01T10:00:00", **extra}}), encoding="utf-8")
    assert [c["id"] for c in ghost.candidates(tmp_path, "r", True, 20000.0)] == ["a0"]
    assert motivation.reach_m({"distance_m": 12000.0, "turned_at_m": 6000.0}) == 6000.0
    assert motivation.reach_m({"distance_m": 12000.0}) == 12000.0


def test_a_turned_ride_says_so_even_in_a_fallback_summary(tmp_path):
    s = make_session(tmp_path)
    s.distance = 1500.0
    assert s.turn_around()
    full, minimal = s.summary(), s._minimal_summary("x")
    for doc in (full, minimal):
        assert doc["out_and_back"] is True and doc["turned_at_m"] == pytest.approx(1500.0, abs=0.1)


def test_steering_can_be_mapped_and_stays_in_the_page():
    from simbici.controls import ACTIONS, UI_ACTIONS, ButtonMapper
    m = ButtonMapper({"left": "steer_left", "right": "steer_right"})
    assert m.action_for("left") == "steer_left" and m.action_for("right") == "steer_right"
    # the browser moves the rider; the session is not touched
    assert {"steer_left", "steer_right"} <= UI_ACTIONS and {"steer_left", "steer_right"} <= set(ACTIONS)
