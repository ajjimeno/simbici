"""Handlebar controller buttons (Zwift Ride / Play / Click) -> ride actions.

Button names come from simbici.ble.protocol (e.g. "shift_up_right", "a",
"paddle_left", "plus"). Remap any of them in settings.json:

    "controller_buttons": {"y": "skip", "z": "erg"}

Use "none" to turn a button off. Outside a ride, and while a dialog or the ride screen's
controls are open, the buttons work the page instead (simbici/web/handlebar.js).
"""
from __future__ import annotations

import time
from typing import Optional

# Session actions are applied by the server; "camera" and "street" only change
# what the browser shows, so they are forwarded to it.
ACTIONS = {
    "gear_up": "Harder gear",
    "gear_down": "Easier gear",
    "pause": "Start / pause / resume",
    "erg": "ERG mode on/off",
    "harder": "Workout intensity +5% (ERG: +10 W)",
    "easier": "Workout intensity -5% (ERG: -10 W)",
    "skip": "Skip workout segment (press twice)",
    "turn_around": "Turn around and ride back to the start (press twice)",
    "easier_or_turn": "Workout / ERG: easier; riding a route: turn around (press twice)",
    "camera": "Change camera",
    "street": "Street-level photos on/off",
    "steer_left": "Move across the road to the left",
    "steer_right": "Move across the road to the right",
    "menu": "The ride screen's controls: the d-pad moves, A presses, B or Z closes",
    "none": "Nothing",
}
UI_ACTIONS = {"camera", "street", "menu", "steer_left", "steer_right"}
GEAR_ACTIONS = {"gear_up", "gear_down"}
# These work the page while it has a menu or a dialog open, whatever they are mapped to; the
# shifters of a ride still shift then.
PAGE_BUTTONS = {"up", "down", "left", "right", "a", "b", "y", "z"}

# Right hand = harder, left hand = easier, like Zwift's own default.
DEFAULT_MAP = {
    "shift_up_right": "gear_up", "shift_down_right": "gear_up", "paddle_right": "gear_up",
    "side_right": "gear_up", "plus": "gear_up",
    "shift_up_left": "gear_down", "shift_down_left": "gear_down", "paddle_left": "gear_down",
    "side_left": "gear_down", "minus": "gear_down",
    "a": "pause", "b": "erg", "y": "street", "z": "menu",
    "up": "harder", "down": "easier_or_turn", "left": "skip", "right": "camera",
}

SKIP_CONFIRM_S = 2.0


class ButtonMapper:
    def __init__(self, overrides: Optional[dict] = None):
        self.overrides = overrides or {}
        self._skip_armed_at = -1e9
        self._turn_armed_at = -1e9

    def action_for(self, button: str) -> Optional[str]:
        a = self.overrides.get(button, DEFAULT_MAP.get(button))
        return a if a in ACTIONS and a != "none" else None

    async def apply(self, session, action: str) -> str:
        """Carry out a session action. Returns a short message for the rider."""
        s = session
        if s is None or s.state == "finished":
            return ""
        if action == "gear_up" or action == "gear_down":
            s.shift(1 if action == "gear_up" else -1)
            return f"Gear {s.gear}"
        if action == "pause":
            if s.state == "riding":
                s.pause()
                return "Paused"
            await s.start()
            return "Riding"
        if action == "erg":
            on = s.workout_erg if s.workout is not None else s.mode == "erg"
            s.set_mode("sim" if on else "erg")
            return "ERG off" if on else "ERG on"
        if action == "easier_or_turn":
            action = "easier" if s.workout is not None or s.mode == "erg" else "turn_around"
        if action == "turn_around":
            why = s.can_turn_around()
            if why:
                return why
            now = time.monotonic()
            if now - self._turn_armed_at > SKIP_CONFIRM_S:
                self._turn_armed_at = now
                return "Press again to turn around"
            self._turn_armed_at = -1e9
            s.turn_around()
            return "Turned around: riding back to the start"
        if action in ("harder", "easier"):
            sign = 1 if action == "harder" else -1
            if s.workout is not None:
                s.adjust_intensity(0.05 * sign)
                return f"Intensity {round(s.workout_scale * 100)}%"
            if s.mode == "erg":
                s.set_mode("erg", s.erg_watts + 10 * sign)
                return f"ERG {round(s.erg_watts)} W"
            return ""
        if action == "skip":
            if s.workout is None:
                return ""
            now = time.monotonic()
            if now - self._skip_armed_at > SKIP_CONFIRM_S:
                self._skip_armed_at = now
                return "Press again to skip this segment"
            self._skip_armed_at = -1e9
            s.skip_segment()
            return "Segment skipped"
        return ""


async def debug_controller(address: Optional[str], seconds: float = 0) -> int:
    """`simbici controller`: connect to a Zwift controller and print everything it sends."""
    import asyncio

    from bleak import BleakClient, BleakScanner

    from .ble import protocol as P

    if not address:
        print("Scanning for Zwift controllers (press a button to wake them)...")
        found = await BleakScanner.discover(timeout=8.0, return_adv=True)
        ctrls = [(a, adv, P.zwift_controller_type(adv.manufacturer_data)) for a, (_d, adv) in found.items()]
        ctrls = [c for c in ctrls if c[2]]
        if not ctrls:
            print("No Zwift controller found. Wake it (press a button) and close Zwift / the Companion app.")
            return 1
        for a, adv, (model, side) in ctrls:
            print(f"  {a}  {P.zwift_controller_name(model, side)}  {adv.rssi} dBm")
        address = ctrls[0][0]
    mapper = ButtonMapper()
    held: frozenset = frozenset()

    def on_msg(_c, data: bytearray) -> None:
        nonlocal held
        data = bytes(data)
        m = P.parse_zwift_message(data)
        line = f"{time.strftime('%H:%M:%S')}  {data.hex(' ')}"
        if m.kind == "buttons":
            new = sorted(m.buttons - held)
            held = m.buttons
            if new:
                line += "   pressed: " + ", ".join(f"{b} -> {mapper.action_for(b) or '(unmapped)'}" for b in new)
        elif m.kind == "battery":
            line += f"   battery {m.battery}%"
        elif m.kind == "idle":
            return
        print(line, flush=True)

    print(f"Connecting to {address}...")
    async with BleakClient(address, timeout=20.0) as client:
        try:
            fw = (await client.read_gatt_char(P.DEVICE_INFO_FIRMWARE)).decode(errors="replace").strip("\x00 \r\n")
        except Exception:
            fw = "?"
        print(f"Firmware {fw}. Services:")
        for svc in client.services:
            print(f"  {svc.uuid}  " + " ".join(f"{c.uuid[4:8]}({','.join(c.properties)})" for c in svc.characteristics))
        svc = client.services.get_service(P.ZWIFT_RIDE_SERVICE) or client.services.get_service(P.ZWIFT_SERVICE)
        if svc is None:
            print(LOCKED_HELP.format(fw=fw))
            return 1
        await client.start_notify(svc.get_characteristic(P.ZWIFT_ASYNC), on_msg)
        await client.start_notify(svc.get_characteristic(P.ZWIFT_SYNC_TX), on_msg)
        await client.write_gatt_char(svc.get_characteristic(P.ZWIFT_SYNC_RX), P.ZWIFT_RIDE_ON, response=False)
        print("Handshake sent. Press buttons (Ctrl+C to stop).")
        if seconds:
            await asyncio.sleep(seconds)
        else:
            while True:
                await asyncio.sleep(3600)
    return 0


LOCKED_HELP = (
    "The controller hides its Zwift service (firmware {fw}). Zwift locks the Zwift Ride V2 "
    "(firmware 1.3+) and the Zwift Click v2 to its own app until they are unlocked from Zwift; "
    "simbici can't unlock them. Older controllers: update the firmware in Zwift Companion.")
