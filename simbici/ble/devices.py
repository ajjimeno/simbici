"""Bluetooth LE devices (via bleak: Windows, macOS and Linux) plus simulators.

Roles:
  trainer - smart trainer. FTMS gives power/cadence and lets us set grade/ERG.
            A trainer without FTMS but with the Cycling Power Service is
            used read-only.
  hr      - heart-rate strap / watch broadcasting the Heart Rate Service.
  power   - optional separate power meter (Cycling Power Service). When
            connected, its power overrides the trainer's.
  cadence - optional speed / cadence sensor (ANT+); its cadence comes first.
  controls, controls2 - Zwift Ride / Play / Click handlebar buttons (two slots,
            because the Zwift Play's left and right pads are separate devices).

ANT+ devices (simbici.ant, through a USB stick) fill the same roles; their addresses
look like ant:fec:12345.
"""
from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from typing import Callable, Optional

from . import protocol as P

log = logging.getLogger("simbici.ble")

STALE_S = 3.0
GAP_DEVICE_NAME = "00002a00-0000-1000-8000-00805f9b34fb"   # Generic Access: Device Name


class Metrics:
    """Latest readings from all devices, with staleness handling."""

    def __init__(self):
        self._v: dict[str, tuple[float, float]] = {}

    def set(self, key: str, value: Optional[float]) -> None:
        if value is not None:
            self._v[key] = (float(value), time.monotonic())

    def get(self, key: str, default: float = 0.0) -> float:
        item = self._v.get(key)
        if not item or time.monotonic() - item[1] > STALE_S:
            return default
        return item[0]

    def has(self, key: str) -> bool:
        item = self._v.get(key)
        return bool(item) and time.monotonic() - item[1] <= STALE_S


class Device:
    role = ""
    kind = "ble"

    def __init__(self, metrics: Metrics, address: str = "", name: str = ""):
        self.metrics = metrics
        self.silent_until = 0.0       # simulators: send nothing until then (a dropout, for testing)
        self.address = address
        self.name = name or address
        self.state = "disconnected"   # disconnected | connecting | connected | error
        self.error = ""
        self.controllable = False
        self.on_change: Callable[[], None] = lambda: None
        # bumped on every (re)connection: a trainer that reconnected has lost its last command
        self.epoch = 0

    def _set_state(self, state: str, error: str = "") -> None:
        if state == "connected" and self.state != "connected":
            self.epoch += 1
        self.state, self.error = state, error
        self.on_change()

    def info(self) -> dict:
        return {"role": self.role, "address": self.address, "name": self.name, "kind": self.kind,
                "state": self.state, "error": self.error, "controllable": self.controllable}

    async def start(self) -> None: ...
    async def stop(self) -> None: ...

    # The ride the session is on: road grade %, virtual gear ratio, road speed m/s. Only the
    # simulated rider uses it (to pedal that road in that gear); real devices ignore it.
    def observe_ride(self, grade: float, gear_ratio: float, speed: float) -> None: ...

    # Trainer control (no-ops for non-trainers). False: the trainer did not take it.
    async def set_grade(self, grade: float, crr: float, cw: float) -> Optional[bool]: ...
    async def set_target_power(self, watts: float) -> Optional[bool]: ...


# --------------------------------------------------------------- real BLE --

class BleDevice(Device):
    """Connects, subscribes, and keeps reconnecting until stopped."""

    def __init__(self, metrics: Metrics, address: str, name: str = ""):
        super().__init__(metrics, address, name)
        self._client = None
        self._task: Optional[asyncio.Task] = None
        self._want = False
        self._lost: Optional[asyncio.Event] = None   # made in the event loop (Python 3.9 binds it)

    async def start(self) -> None:
        self._want = True
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._supervise())

    async def stop(self) -> None:
        self._want = False
        if self._lost is not None:
            self._lost.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        await self._disconnect()
        self._set_state("disconnected")

    async def _disconnect(self) -> None:
        c, self._client = self._client, None
        if c is not None:
            try:
                await c.disconnect()
            except Exception:
                pass

    async def _learn_name(self, client) -> None:
        """Known by its address only (reconnected from settings): the name the device gives
        (GATT Device Name; some systems hide it, then it stays the address)."""
        if self.name != self.address:
            return
        try:
            raw = await asyncio.wait_for(client.read_gatt_char(GAP_DEVICE_NAME), 5.0)   # never holds up the setup
        except Exception:
            return
        name = bytes(raw).decode("utf-8", errors="replace").strip("\x00 \r\n")[:64]
        if name:
            self.name = name

    async def _supervise(self) -> None:
        from bleak import BleakClient

        delay = 2.0
        while self._want:
            self._set_state("connecting")
            self._lost = lost = asyncio.Event()   # per attempt: an old client's late callback can't end the new one
            try:
                client = BleakClient(self.address, disconnected_callback=lambda _c: lost.set(), timeout=20.0)
                await client.connect()
                self._client = client
                await self._learn_name(client)
                await self._setup(client)
                self._set_state("connected")
                delay = 2.0
                await self._lost.wait()
                log.info("%s %s disconnected", self.role, self.name)
                self._set_state("connecting")    # not "connected" through the backoff
            except asyncio.CancelledError:
                raise
            except Exception as e:  # device off, out of range, OS refused...
                log.warning("%s %s: %s", self.role, self.address, e)
                self._set_state("error", str(e) or e.__class__.__name__)
            await self._disconnect()
            if self._want:
                await asyncio.sleep(delay)
                delay = min(delay * 1.5, 15.0)

    async def _setup(self, client) -> None:
        raise NotImplementedError


class BleHeartRate(BleDevice):
    role = "hr"

    async def _setup(self, client) -> None:
        await client.start_notify(P.HR_MEASUREMENT, lambda _s, d: self.metrics.set("hr", P.parse_heart_rate(bytes(d))))


class BlePowerMeter(BleDevice):
    role = "power"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._cad = P.CrankCadence()
        self.prefix = "pm_"

    def _on_cp(self, _s, d) -> None:
        pd = P.parse_cycling_power(bytes(d))
        if pd is None:
            return
        self.metrics.set(self.prefix + "power", pd.power_w)
        if pd.crank_revs is not None:
            self.metrics.set(self.prefix + "cadence", self._cad.update(pd.crank_revs, pd.crank_time))

    async def _setup(self, client) -> None:
        await client.start_notify(P.CP_MEASUREMENT, self._on_cp)


class BleTrainer(BlePowerMeter):
    """FTMS smart trainer (Zwift Hub, KICKR, Tacx Neo/Flux, Elite, Saris...)."""

    role = "trainer"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.prefix = "trainer_"
        self._cp_lock = asyncio.Lock()
        self._cp_reply: Optional[asyncio.Future] = None
        self._has_ftms = False
        self._ftms_cadence = False     # the trainer's FTMS data carries cadence

    def _on_cp(self, _s, d) -> None:
        """CPS on a trainer: power only, plus crank cadence when FTMS gives none (both
        writing trainer_cadence would make it flicker between the two)."""
        pd = P.parse_cycling_power(bytes(d))
        if pd is None:
            return
        self.metrics.set(self.prefix + "power", pd.power_w)
        if pd.crank_revs is not None and not self._ftms_cadence:
            self.metrics.set(self.prefix + "cadence", self._cad.update(pd.crank_revs, pd.crank_time))

    def _on_bike(self, _s, d) -> None:
        b = P.parse_indoor_bike_data(bytes(d))
        self.metrics.set("trainer_power", b.power_w)
        if b.cadence_rpm is not None:     # FTMS cadence wins over the CPS crank cadence
            self._ftms_cadence = True
            self.metrics.set("trainer_cadence", b.cadence_rpm)
        self.metrics.set("trainer_speed", b.speed_kmh)
        if b.heart_rate:
            self.metrics.set("trainer_hr", b.heart_rate)

    def _on_cp_indication(self, _s, d) -> None:
        r = P.parse_cp_response(bytes(d))
        if r and self._cp_reply and not self._cp_reply.done():
            self._cp_reply.set_result(r)

    async def _write_cp(self, payload: bytes) -> bool:
        if not self._client or not self._has_ftms:
            return False
        async with self._cp_lock:
            self._cp_reply = asyncio.get_running_loop().create_future()
            try:
                await self._client.write_gatt_char(P.FTMS_CONTROL_POINT, payload, response=True)
                op, result = await asyncio.wait_for(self._cp_reply, 3.0)
            except asyncio.TimeoutError:
                log.debug("FTMS CP %02x: no response", payload[0])
                return True  # some trainers don't indicate; assume it worked
            except Exception as e:
                log.warning("FTMS CP write failed: %s", e)
                return False
            if result != 1:
                log.warning("FTMS CP op %02x -> %s", op, P.RESULTS.get(result, result))
                if result == 5 and payload[0] != P.OP_REQUEST_CONTROL:
                    # lost control (another app took it?) - ask again once
                    await self._client.write_gatt_char(P.FTMS_CONTROL_POINT, P.cp_request_control(), response=True)
            return result == 1

    async def _setup(self, client) -> None:
        services = client.services
        self._has_ftms = services.get_service(P.FTMS_SERVICE) is not None
        has_cps = services.get_service(P.CP_SERVICE) is not None
        if self._has_ftms:
            await client.start_notify(P.FTMS_INDOOR_BIKE_DATA, self._on_bike)
            await client.start_notify(P.FTMS_CONTROL_POINT, self._on_cp_indication)
            await self._write_cp(P.cp_request_control())
            await self._write_cp(P.cp_reset())
            await asyncio.sleep(0.3)
            await self._write_cp(P.cp_request_control())
            await self._write_cp(P.cp_start())
            self.controllable = True
            if has_cps:  # CPS gives crank cadence on trainers whose FTMS cadence is missing
                try:
                    await client.start_notify(P.CP_MEASUREMENT, self._on_cp)
                except Exception:
                    pass
        elif has_cps:
            await client.start_notify(P.CP_MEASUREMENT, self._on_cp)
            self.controllable = False
        else:
            raise RuntimeError("device has neither FTMS nor Cycling Power service")

    async def set_grade(self, grade: float, crr: float, cw: float) -> bool:
        return await self._write_cp(P.cp_simulation(grade, 0.0, crr, cw))

    async def set_target_power(self, watts: float) -> bool:
        return await self._write_cp(P.cp_target_power(watts))


class BleZwiftController(BleDevice):
    """Zwift Ride / Play / Click buttons. Reports each button once, when it goes down."""

    role = "controls"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.on_button: Callable[[str], None] = lambda _b: None
        self.held: frozenset = frozenset()
        self.battery: Optional[int] = None
        self.firmware = ""

    def info(self) -> dict:
        return {**super().info(), "battery": self.battery, "firmware": self.firmware}

    def handle(self, data: bytes) -> list[str]:
        """Process one notification; returns the buttons that were just pressed."""
        log.debug("controller %s <- %s", self.name, data.hex(" "))
        m = P.parse_zwift_message(data)
        if m.kind == "battery" and m.battery is not None and m.battery != self.battery:
            self.battery = m.battery
            self.on_change()
        if m.kind != "buttons":
            return []
        new = sorted(m.buttons - self.held)
        self.held = m.buttons
        for b in new:
            self.on_button(b)
        return new

    async def _setup(self, client) -> None:
        self.held = frozenset()
        try:
            self.firmware = (await client.read_gatt_char(P.DEVICE_INFO_FIRMWARE)).decode(errors="replace").strip("\x00 \r\n")
        except Exception:
            self.firmware = ""
        svc = client.services.get_service(P.ZWIFT_RIDE_SERVICE) or client.services.get_service(P.ZWIFT_SERVICE)
        if svc is None:
            from ..controls import LOCKED_HELP
            self._want = False   # retrying won't help
            raise RuntimeError(LOCKED_HELP.format(fw=self.firmware or "?"))
        cb = lambda _c, d: self.handle(bytes(d))  # noqa: E731
        await client.start_notify(svc.get_characteristic(P.ZWIFT_ASYNC), cb)
        await client.start_notify(svc.get_characteristic(P.ZWIFT_SYNC_TX), cb)
        await client.write_gatt_char(svc.get_characteristic(P.ZWIFT_SYNC_RX), P.ZWIFT_RIDE_ON, response=False)
        log.info("controller %s ready (firmware %s)", self.name, self.firmware or "?")


# ------------------------------------------------------------- simulators --

EFFORT_MIN, EFFORT_MAX = 0.5, 1.5     # the simulated rider's effort level (easier/harder: 10 % steps)
SIM_WHEEL_M = 2.1
ERG_TORQUE_FTP = 1.6    # the simulated legs' torque limit in ERG: 1.6 x FTP's torque at 90 rpm
ERG_MIN_RPM = 25.0      # a trainer's brake at a crawl: below this the torque stops rising
ERG_SINK_RPM_S = 25.0   # how fast the cadence sinks when the trainer asks for too much


def sim_power_share(grade: float) -> float:
    """Share of FTP the simulated rider holds at effort 100 % on a road of `grade` %:
    72 % on the flat rising to 95 % on climbs of 8 % and more, easing off downhill."""
    if grade >= 0:
        return 0.72 + 0.23 * min(1.0, grade / 8.0)
    return max(0.45, 0.72 + 0.06 * grade)


def cadence_factor(rpm: float) -> float:
    """How much of the intended power a rider gets out at this cadence: grinding below
    ~60 rpm costs power (70 % at 40 rpm, 35 % when stalled); spinning past ~110 rpm caps
    it, and by 150 rpm the legs can't keep up at all (spun out: freewheeling)."""
    if rpm < 60:
        return 0.35 + 0.65 * (max(0.0, rpm) / 60.0) ** 1.5
    if rpm > 110:
        return max(0.0, 1.0 - (rpm - 110) / 40.0)
    return 1.0


class SimTrainer(Device):
    """A virtual rider on a virtual trainer, for trying things without hardware.

    Riding (the session tells it the road, the virtual gear and the road speed through
    observe_ride), it pedals at the cadence that gear and speed give and puts out an effort
    level x a share of FTP that grows with the climb, minus what grinding or spinning out
    costs; shift to keep the cadence sensible. With no ride, it spins at ~88 rpm.
    ``effort`` (50-150 %) is the easier/harder buttons.

    In ERG on a ride the gear does not matter: the rider spins at ``erg_cadence`` and the trainer
    brakes with torque = target / cadence. The legs give at most effort x ERG_TORQUE_FTP x
    (FTP at 90 rpm); asked for more, the cadence sinks, which raises the torque further:
    the low-cadence stall real trainers have (power falls short of the target on the way
    down, and from a standstill the pedals only turn again under a light target)."""

    role = "trainer"
    kind = "sim"

    def __init__(self, metrics: Metrics, ftp: float = 200):
        super().__init__(metrics, "sim-trainer", "Simulated trainer")
        self.ftp = ftp
        self.grade = 0.0              # what the session sent as the trainer grade
        self.target: Optional[float] = None
        self.effort = 1.0
        self.pedalling = True         # False: the virtual rider stops pedalling (testing auto-pause)
        self.erg_cadence = 88.0       # the cadence the rider turns in ERG when the legs allow it
        self.ride: Optional[tuple[float, float, float]] = None   # (road grade, gear ratio, speed)
        self._ride_at = -1e9
        self.power = 0.0
        self.cadence = 0.0
        self._p = 0.0
        self._t = 0.0
        self._task = None
        self.controllable = True

    def info(self) -> dict:
        # effort 1.0 = about 72% of FTP on the flat; shown beside the easier/harder buttons
        return {**super().info(), "effort": round(self.effort, 2), "ftp": self.ftp}

    async def start(self) -> None:
        self._set_state("connected")
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        self._set_state("disconnected")

    def observe_ride(self, grade: float, gear_ratio: float, speed: float) -> None:
        self.ride, self._ride_at = (grade, gear_ratio, speed), time.monotonic()

    def riding(self) -> bool:
        """A session ticks several times a second; quiet for 2 s = paused or no ride."""
        return self.ride is not None and time.monotonic() - self._ride_at < 2.0

    def step(self, dt: float) -> tuple[float, float]:
        """Advance the virtual rider by dt seconds; returns (power W, cadence rpm)."""
        self._t += dt
        k = 1.0 - math.exp(-dt / 1.5)                 # legs respond within a couple of seconds
        if self.riding():
            grade, ratio, speed = self.ride
            if self.target is not None:
                want = self._erg_step(dt, k)
            else:
                rpm = speed / (max(0.3, ratio) * SIM_WHEEL_M) * 60.0
                self.cadence += (rpm - self.cadence) * k
                want = self.ftp * sim_power_share(grade) * self.effort * cadence_factor(self.cadence)
        else:
            self.cadence += (88.0 - self.cadence) * k
            want = self.target if self.target is not None else \
                self.ftp * sim_power_share(max(-4.0, min(8.0, self.grade))) * self.effort
        if not self.pedalling:
            want, self.cadence = 0.0, 0.0
        self._p += (max(0.0, want) - self._p) * k
        power = max(0.0, self._p + 6 * math.sin(self._t * 1.3) + random.gauss(0, 4))
        if self._p < 5:
            power, cad = 0.0, 0.0                     # spun out or stopped: not pedalling
        else:
            cad = max(0.0, self.cadence + random.gauss(0, 1.5))
        self.power = power
        return power, cad

    def max_torque(self) -> float:
        """The most torque (N m) the legs hold in ERG."""
        return self.effort * ERG_TORQUE_FTP * self.ftp / (90.0 * math.pi / 30.0)

    def _erg_step(self, dt: float, k: float) -> float:
        """ERG: move the cadence (sinking when the trainer asks for more torque than the
        legs have) and return the watts produced."""
        w = max(0.0, self.cadence) * math.pi / 30.0
        t_max = self.max_torque()
        t_req = self.target / max(w, ERG_MIN_RPM * math.pi / 30.0)
        if t_req > t_max:
            self.cadence = max(0.0, self.cadence - ERG_SINK_RPM_S * dt * min(1.0, 2.0 * (t_req / t_max - 1.0)))
        else:
            self.cadence += (self.erg_cadence - self.cadence) * k
        return min(self.target, t_max * max(0.0, self.cadence) * math.pi / 30.0)

    async def _run(self) -> None:
        last = time.monotonic()
        while True:
            now = time.monotonic()
            power, cad = self.step(max(0.05, min(2.0, now - last)))
            last = now
            if now >= self.silent_until:
                self.metrics.set("trainer_power", round(power))
                self.metrics.set("trainer_cadence", round(cad))
            await asyncio.sleep(0.5)

    async def set_grade(self, grade: float, crr: float, cw: float) -> bool:
        self.grade, self.target = grade, None
        return True

    async def set_target_power(self, watts: float) -> bool:
        self.target = watts
        return True


class SimHeartRate(Device):
    """Heart rate following power: rest at 60, ~172 bpm at FTP (threshold, ~90 % of max),
    never above max_hr; it rises over ~30 s and recovers over ~60 s, like a real heart."""

    role = "hr"
    kind = "sim"
    REST, RISE_S, FALL_S = 60.0, 30.0, 60.0

    def __init__(self, metrics: Metrics, ftp: float = 200, max_hr: float = 190):
        super().__init__(metrics, "sim-hr", "Simulated HR strap")
        self.ftp = ftp
        self.max_hr = max_hr
        self.hr = 70.0
        self._task = None

    async def start(self) -> None:
        self._set_state("connected")
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        self._set_state("disconnected")

    def target(self, power: float) -> float:
        x = max(0.0, power) / max(1.0, self.ftp)
        return min(self.max_hr, self.REST + (0.905 * self.max_hr - self.REST) * x)

    def step(self, power: float, dt: float) -> float:
        want = self.target(power)
        tau = self.RISE_S if want > self.hr else self.FALL_S
        self.hr += (want - self.hr) * (1.0 - math.exp(-dt / tau))
        return self.hr

    async def _run(self) -> None:
        while True:
            hr = self.step(self.metrics.get("trainer_power"), 1.0)
            if time.monotonic() >= self.silent_until:
                self.metrics.set("hr", round(min(self.max_hr, hr + random.gauss(0, 0.6))))
            await asyncio.sleep(1.0)


# ------------------------------------------------------------------ scan ---

KNOWN = {
    P.FTMS_SERVICE: "trainer",
    P.CP_SERVICE: "power",
    P.HR_SERVICE: "hr",
    P.ZWIFT_SERVICE: "zwift",
}


async def scan(timeout: float = 8.0) -> list[dict]:
    """Discover nearby fitness devices. Returns dicts sorted by signal strength."""
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    out = []
    for address, (dev, adv) in found.items():
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        kinds = sorted({KNOWN[u] for u in uuids if u in KNOWN})
        name = adv.local_name or dev.name or ""
        ctrl = P.zwift_controller_type(adv.manufacturer_data)
        if ctrl:
            kinds = ["controls"]
            name = P.zwift_controller_name(*ctrl)
        elif not kinds and "zwift" in name.lower():
            kinds = ["zwift"]
        if not kinds:
            continue
        out.append({"address": address, "name": name or address, "rssi": adv.rssi, "kinds": kinds})
    out.sort(key=lambda d: -(d["rssi"] or -999))
    return out


ROLES = ("trainer", "hr", "power", "cadence", "controls", "controls2")
POWER_SOURCES = ("auto", "power", "trainer")


class DeviceManager:
    """Owns the connected devices and merges their readings."""

    def __init__(self):
        self.metrics = Metrics()
        self.devices: dict[str, Device] = {}
        self.on_change: Callable[[], None] = lambda: None
        self.on_button: Callable[[str], None] = lambda _b: None   # controller button pressed
        # where recorded power comes from: "auto" (the power meter while it reports, else
        # the trainer), "power" (same) or "trainer" (the trainer's, even with a power meter)
        self.power_source = "auto"
        self.user = (75.0, 9.0, 2.1)       # rider kg, bike kg, wheel circumference m (ANT+ FE-C)
        self.ant = None                     # simbici.ant.devices.AntStick, made on first use
        self.ant_node_factory = None        # tests: a fake ANT node

    def configure(self, power_source: str = "auto", rider_kg: float = 75.0, bike_kg: float = 9.0,
                  wheel_m: float = 2.1) -> None:
        self.power_source = power_source if power_source in POWER_SOURCES else "auto"
        self.user = (float(rider_kg), float(bike_kg), float(wheel_m))
        tr = self.devices.get("trainer")
        if tr is not None and hasattr(tr, "set_user"):
            tr.set_user(*self.user)

    def ant_stick(self):
        if self.ant is None:
            from ..ant.devices import AntStick, default_node
            self.ant = AntStick(self.ant_node_factory or default_node)
            self.ant.on_change = lambda: self.on_change()
        return self.ant

    def ant_status(self) -> dict:
        """The ANT+ stick's state for the Devices tab."""
        if self.ant is not None and self.ant.state != "off":
            return self.ant.status()
        if self.ant_node_factory is None:
            from ..ant.node import openant_status
            ok, msg = openant_status()
            if not ok:
                return {"state": "unavailable", "message": msg, "channels": 0, "channels_used": 0}
        return {"state": "off", "message": "", "channels": 0, "channels_used": 0}

    async def scan(self, timeout: float = 8.0, ble: bool = True, ant: bool = True) -> dict:
        """Bluetooth and ANT+ at once: {"devices": [...], "error": Bluetooth problem,
        "ant": ANT+ problem or ""}."""
        async def ble_scan():
            try:
                return await scan(timeout), ""
            except Exception as e:
                return [], f"Bluetooth unavailable: {e}"

        async def ant_scan():
            try:
                return await self.ant_stick().scan(timeout)
            except Exception as e:
                log.exception("ANT+ scan failed")
                return [], f"ANT+ scan failed: {e}"
        jobs = ([ble_scan()] if ble else []) + ([ant_scan()] if ant else [])
        res = await asyncio.gather(*jobs)
        b = res[0] if ble else ([], "")
        a = res[-1] if ant else ([], "")
        return {"devices": b[0] + a[0], "error": b[1], "ant": a[1]}

    async def attach(self, dev: Device) -> None:
        old = self.devices.pop(dev.role, None)
        if old:
            await old.stop()
        dev.on_change = self.on_change
        if isinstance(dev, BleZwiftController):
            dev.on_button = lambda b: self.on_button(b)
        self.devices[dev.role] = dev
        await dev.start()
        self.on_change()

    async def connect(self, role: str, address: str, name: str = "", ftp: float = 200) -> None:
        if address == "sim" and role not in ("trainer", "hr"):
            raise ValueError(f"no simulator for {role}")
        if address == "sim":
            dev = SimTrainer(self.metrics, ftp) if role == "trainer" else SimHeartRate(self.metrics, ftp)
        elif address.startswith("ant:"):
            from ..ant.devices import make_device
            dev = make_device(role, address, self.metrics, self.ant_stick(), name, self.user)
        else:
            cls = {"trainer": BleTrainer, "hr": BleHeartRate, "power": BlePowerMeter,
                   "controls": BleZwiftController, "controls2": BleZwiftController}.get(role)
            if cls is None:
                raise ValueError(f"no Bluetooth device for {role}")
            dev = cls(self.metrics, address, name)
            dev.role = role
        await self.attach(dev)

    def controller_slot(self, address: str) -> str:
        """Which controller slot a controller goes in: its own if connected, else a free one."""
        for role in ("controls", "controls2"):
            d = self.devices.get(role)
            if d is not None and d.address == address:
                return role
        return "controls2" if "controls" in self.devices else "controls"

    async def disconnect(self, role: str) -> None:
        dev = self.devices.pop(role, None)
        if dev:
            await dev.stop()
        self.on_change()

    async def close(self) -> None:
        for role in list(self.devices):
            await self.disconnect(role)
        if self.ant is not None:
            await self.ant.close()

    @property
    def trainer(self) -> Optional[Device]:
        return self.devices.get("trainer")

    def readings(self) -> dict:
        m = self.metrics
        use_pm = m.has("pm_power") and not (self.power_source == "trainer" and m.has("trainer_power"))
        power = m.get("pm_power") if use_pm else m.get("trainer_power")
        # cadence: a dedicated sensor, else the power source's, else the other one's
        order = ("cad_cadence",) + (("pm_cadence", "trainer_cadence") if use_pm else ("trainer_cadence", "pm_cadence"))
        cadence = next((m.get(k) for k in order if m.has(k)), 0.0)
        hr = m.get("hr") if m.has("hr") else m.get("trainer_hr")
        # the trainer's wheel speed; a speed sensor (on a classic trainer's wheel) otherwise
        speed = m.get("trainer_speed") if m.has("trainer_speed") else m.get("cad_speed")
        return {"power": max(0.0, power), "cadence": max(0.0, cadence), "hr": hr,
                "trainer_speed": speed}

    def info(self) -> list[dict]:
        return [d.info() for d in self.devices.values()]
