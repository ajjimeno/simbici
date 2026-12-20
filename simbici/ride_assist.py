"""Ride assist: sensor dropout warnings and auto-pause, for RideSession.

SensorWatch notices when a sensor stops reporting during a ride (no data for a few seconds,
or its Bluetooth device dropped and is reconnecting) and keeps a record of each dropout, so
the HUD can name the sensor and the saved ride says which stretches had no data.

AutoPause stops the ride clock (moving time, the workout timer, the recording) while the rider
is stopped and not pedalling, and starts it again as soon as they pedal. Races and group rides
never auto-pause: everyone else keeps riding.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

# sensor -> the metric keys it reports (see ble/devices.py), first the separate device's
SENSOR_KEYS = {
    "trainer": ("trainer_power", "trainer_cadence", "trainer_speed"),
    "power": ("pm_power", "trainer_power"),
    "cadence": ("cad_cadence", "pm_cadence", "trainer_cadence"),
    "hr": ("hr", "trainer_hr"),
}
FRESH_S = 2.0          # data this recent counts as "reporting" (seen, or back after a dropout)
STOP_SPEED = 0.5       # m/s (1.8 km/h): below this and not pedalling counts as stopped
PEDAL_W = 10.0         # watts that count as pedalling (noise on an idle power meter stays below)

LIVE_S = 3.0           # a reading older than this is not shown as the device's number now
# device role -> the metric keys its data arrives in, the main number (devices panel) first
READING_KEYS = {
    "trainer": ("trainer_power", "trainer_cadence", "trainer_speed", "trainer_hr"),
    "power": ("pm_power", "pm_cadence"),
    "cadence": ("cad_cadence", "cad_speed"),
    "hr": ("hr",),
}


def _source(key: str) -> str:
    """Which device a metric key comes from: the trainer's keys share one source."""
    return "trainer" if key.startswith("trainer_") else key


class SensorWatch:
    """Which sensors stopped reporting, and every dropout of this ride.

    A sensor is watched once it has reported during the ride. It is down when none of its
    keys has reported for `after_s` seconds, or its device is not connected (dropped and
    reconnecting). Power, cadence and HR that come from the trainer are not reported again
    while the trainer itself is down: one warning, naming the trainer. A device you remove
    yourself (Devices tab) is forgotten, not warned about."""

    def __init__(self, devices, after_s: float = 5.0, clock: Callable[[], float] = time.monotonic):
        self.devices = devices
        self.after_s = max(1.0, float(after_s))
        self.clock = clock
        self.seen: dict[str, str] = {}            # sensor -> the key it reports through
        self.active: dict[str, dict] = {}         # sensor -> the open dropout
        self.events: list[dict] = []              # closed dropouts: sensor, why, el, s
        self.epochs: dict[int, int] = {}          # id(device) -> its connection count last seen

    # -- what the devices say --------------------------------------------------
    def _age(self, key: str, now: float) -> Optional[float]:
        m = getattr(self.devices, "metrics", None)
        item = getattr(m, "_v", {}).get(key) if m is not None else None
        return None if item is None else max(0.0, now - item[1])

    def _device(self, sensor: str, key: str):
        devs = getattr(self.devices, "devices", None) or {}
        if sensor == "trainer" or key.startswith("trainer_"):
            return devs.get("trainer"), "trainer" in devs
        role = "hr" if sensor == "hr" else "cadence" if key.startswith("cad_") else "power"
        return devs.get(role), role in devs

    def _reconnected(self, dev) -> bool:
        """Whether the device connected again since the last look (its epoch moved on)."""
        epoch = getattr(dev, "epoch", None)
        if not isinstance(epoch, int):
            return False
        last = self.epochs.get(id(dev))
        self.epochs[id(dev)] = epoch
        return last is not None and epoch > last

    def _from_trainer(self, sensor: str) -> bool:
        return sensor != "trainer" and self.seen.get(sensor, "").startswith("trainer_")

    # -- each tick ---------------------------------------------------------------
    def update(self, el: float) -> list[dict]:
        """Look again (el: the ride's elapsed time). Returns the open dropouts."""
        if getattr(self.devices, "metrics", None) is None:
            return []
        now = self.clock()
        down: dict[str, str] = {}
        for sensor, keys in SENSOR_KEYS.items():
            ages = {k: a for k in keys if (a := self._age(k, now)) is not None}
            fresh = [k for k in keys if k in ages and ages[k] <= FRESH_S]
            # keys are in order of preference: a power meter, once it reports, is what is watched
            if fresh and (sensor not in self.seen or keys.index(fresh[0]) < keys.index(self.seen[sensor])):
                self.seen[sensor] = fresh[0]
            if sensor not in self.seen:
                continue
            key = self.seen[sensor]
            src = _source(key)
            age = min((a for k, a in ages.items() if _source(k) == src), default=None)
            dev, present = self._device(sensor, key)
            if not present and (age is None or age > FRESH_S):
                self.seen.pop(sensor)              # removed on purpose: nothing to warn about
                self._close(sensor, el)
                continue
            if dev is not None and getattr(dev, "state", "connected") != "connected":
                down[sensor] = "disconnected"
            elif dev is not None and self._reconnected(dev) and sensor not in self.active:
                # dropped and back between two looks: a dropout all the same (no length known)
                self.events.append({"sensor": sensor, "why": "disconnected", "el": round(el, 1), "s": 0.0})
            elif age is None or age > (self.after_s if sensor not in self.active else FRESH_S):
                down[sensor] = "no data"
        if "trainer" in down:
            for s in [s for s in down if self._from_trainer(s)]:
                down.pop(s)
        for sensor, why in down.items():
            cur = self.active.get(sensor)
            if cur is None:
                self.active[sensor] = {"sensor": sensor, "why": why, "el": round(el, 1), "at": now}
            elif why == "disconnected":
                cur["why"] = why
        for sensor in [s for s in self.active if s not in down]:
            self._close(sensor, el)
        return self.state()

    def _close(self, sensor: str, el: float) -> None:
        cur = self.active.pop(sensor, None)
        if cur is not None:
            self.events.append({"sensor": sensor, "why": cur["why"], "el": cur["el"],
                                "s": round(max(0.0, el - cur["el"]), 1)})

    def finish(self, el: float) -> None:
        for sensor in list(self.active):
            self._close(sensor, el)

    def state(self) -> list[dict]:
        """The open dropouts, for the HUD."""
        now = self.clock()
        return [{"sensor": d["sensor"], "why": d["why"], "s": round(now - d["at"])} for d in self.active.values()]

    def readings(self) -> dict:
        """Each connected sensor device's latest data, for the HUD's devices panel:
        role -> {"age": seconds since it last sent anything (None: nothing yet), "value": its
        main number now (W, bpm, rpm; None: none)}. Controllers send no readings."""
        devs = getattr(self.devices, "devices", None) or {}
        vals = getattr(getattr(self.devices, "metrics", None), "_v", {})
        now = self.clock()
        out = {}
        for role, keys in READING_KEYS.items():
            if role not in devs:
                continue
            items = [vals[k] for k in keys if k in vals]
            main = vals.get(keys[0])      # its own age: speed can flow on while power stopped
            out[role] = {"age": round(max(0.0, now - max(ts for _, ts in items)), 1) if items else None,
                         "value": round(main[0]) if main and now - main[1] <= LIVE_S else None}
        return out

    def missing(self) -> list[str]:
        """The readings that are not real right now (recorded with each sample as "gap")."""
        out = set()
        for sensor in self.active:
            if sensor == "trainer":
                out |= {s for s in ("power", "cadence", "hr") if self._from_trainer(s)}
            else:
                out.add(sensor)
        return sorted(out)

    def record(self, el: float) -> list[dict]:
        """Every dropout of the ride so far, the open ones up to now included."""
        return self.events + [{"sensor": d["sensor"], "why": d["why"], "el": d["el"],
                               "s": round(max(0.0, el - d["el"]), 1)} for d in self.active.values()]


class AutoPause:
    """Stops the ride clock while you are stopped and not pedalling, for longer than delay_s;
    starts it again the moment you pedal (or roll: the road can take you downhill)."""

    def __init__(self, enabled: bool = True, delay_s: float = 3.0):
        self.enabled = enabled
        self.delay_s = max(0.5, float(delay_s))
        self.paused = False
        self.still_s = 0.0        # how long you have been stopped
        self.paused_s = 0.0       # total time auto-paused
        self.events: list[dict] = []   # el, s

    @staticmethod
    def stopped(speed: float, power: float, cadence: float) -> bool:
        return speed < STOP_SPEED and power < PEDAL_W and cadence < 1.0

    def update(self, dt: float, speed: float, power: float, cadence: float, el: float,
               blocked: Optional[str] = None) -> bool:
        """One tick of a riding session; returns whether the ride clock is stopped now.
        blocked: why auto-pause may not pause now (a race, a group ride), or None."""
        still = self.stopped(speed, power, cadence)
        if self.paused:
            if not still or not self.enabled or blocked:
                self.reset()
            else:
                self.paused_s += dt
                self.events[-1]["s"] = round(self.events[-1]["s"] + dt, 2)
                return True
        self.still_s = self.still_s + dt if still else 0.0
        if self.enabled and not blocked and self.still_s > self.delay_s:
            self.paused = True
            self.events.append({"el": round(el, 1), "s": 0.0})
            return True
        return False

    def reset(self) -> None:
        """A manual pause or resume: start counting from zero again."""
        self.paused = False
        self.still_s = 0.0
