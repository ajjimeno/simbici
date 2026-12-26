"""The ride page's websocket commands, checked before anything is done with them.

``clean(raw)`` returns the command with only the fields it uses, each of the right type
(numbers finite and within bounds, strings bounded, booleans real booleans), or raises
``CommandError`` with a message fit to show the rider. Nothing has changed when it raises:
a bad command never ends the ride you are on or half-applies a setting.

Fields whose content another module checks in depth (a pacer's spec, a track ride's
choices) are passed on as they are, with only their shape checked here.
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable, Optional

from .ble.devices import ROLES

_ID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")     # route, workout, ghost, pacer, rider ids


class CommandError(ValueError):
    """A command that is not valid: nothing was done."""


def _num(c: dict, k: str, lo: float, hi: float, default: Optional[float] = None,
         integer: bool = False) -> Optional[float]:
    """A finite number (a bool is not one), clamped to [lo, hi]; ``default`` when absent."""
    v = c.get(k)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise CommandError(f"{k}: a number is needed")
    try:
        f = float(v)
    except OverflowError:
        raise CommandError(f"{k}: out of range") from None
    if not math.isfinite(f):
        raise CommandError(f"{k}: out of range")
    f = min(hi, max(lo, f))
    return int(round(f)) if integer else f


def _bool(c: dict, k: str, default: bool = False) -> bool:
    v = c.get(k)
    if v is None:
        return default
    if not isinstance(v, bool):
        raise CommandError(f"{k}: true or false")
    return v


def _str(c: dict, k: str, max_len: int = 80, default: str = "") -> str:
    v = c.get(k)
    if v is None:
        return default
    if not isinstance(v, str) or len(v) > max_len:
        raise CommandError(f"{k}: a short text is needed")
    return v


def _id(c: dict, k: str, required: bool = False) -> Optional[str]:
    v = _str(c, k)
    if not v:
        if required:
            raise CommandError(f"{k}: missing")
        return None
    if not _ID.match(v):
        raise CommandError(f"{k}: not a valid id")
    return v


def _choice(c: dict, k: str, choices, default: Optional[str] = None) -> Optional[str]:
    v = c.get(k)
    if v is None:
        return default
    if not isinstance(v, str) or v not in choices:
        raise CommandError(f"{k}: one of {', '.join(choices)}")
    return v


def _role(c: dict) -> str:
    role = _choice(c, "role", ROLES)
    if role is None:
        raise CommandError("role: missing")
    return role


def _ghost(c: dict) -> Optional[str]:
    """A ghost that isn't a valid id is no ghost (ignored, as it always was: not an error)."""
    v = _str(c, "ghost_id", 200)
    return v if v and _ID.match(v) else None


def _start_route(c: dict) -> dict:
    pace = _num(c, "ghost_pace", 30, 200, 100)
    specs = c.get("pacers")
    if specs is not None and not isinstance(specs, list):
        raise CommandError("pacers: a list is needed")
    return {"route_id": _id(c, "route_id", required=True), "workout_id": _id(c, "workout_id"),
            "out_and_back": _bool(c, "out_and_back"), "repeat": _num(c, "repeat", 0, 1000, 1, integer=True),
            "end_at_top": _bool(c, "end_at_top"), "ghost_id": _ghost(c), "ghost_pace": pace,
            "pacers": specs, "mode": _choice(c, "mode", ("sim", "erg"), "sim"),
            "record": _bool(c, "record", True),
            # the ride setup's From / To (metres along the route; route.part_of): None = all of it
            "part_from": _num(c, "part_from", 0, 5e6), "part_to": _num(c, "part_to", 0, 5e6)}


def _passthrough(c: dict) -> dict:
    """Checked in depth where it is used (track/api.py): only numbers made safe here."""
    for k, v in c.items():
        if isinstance(v, float) and not math.isfinite(v):
            raise CommandError(f"{k}: out of range")
    return {k: v for k, v in c.items() if k != "cmd"}


def _track(c: dict) -> dict:
    out = {"op": _choice(c, "op", ("lane", "attack"))}
    for k in ("lane", "delta"):
        if k in c:
            out[k] = _num(c, k, -100, 100)
    return out


def _pacer(c: dict) -> dict:
    spec = c.get("spec")
    if spec is not None and not isinstance(spec, dict):
        raise CommandError("spec: an object is needed")
    out = {"op": _str(c, "op", 20), "id": _str(c, "id", 80), "spec": spec}
    if "delta" in c:
        out["delta"] = _num(c, "delta", -10000, 10000)
    return out


def _mode(c: dict) -> dict:
    return {"mode": _choice(c, "mode", ("sim", "erg")), "watts": _num(c, "watts", 0, 1500)}


def _sim(c: dict) -> dict:
    out: dict[str, Any] = {"role": _str(c, "role", 20, "trainer")}
    if "pedal" in c:
        out["pedal"] = _bool(c, "pedal")
    out["dropout_s"] = _num(c, "dropout_s", 0, 120, 0)
    return out


CLEANERS: dict[str, Callable[[dict], dict]] = {
    "start_route": _start_route,
    "start_track": _passthrough,
    "track": _track,
    "resume": lambda c: {},
    "pause": lambda c: {},
    "end": lambda c: {"discard": _bool(c, "discard")},
    "shift": lambda c: {"delta": _num(c, "delta", -10, 10, 0, integer=True)},
    "mode": _mode,
    "intensity": lambda c: {"delta": _num(c, "delta", -1, 1, 0)},
    "skip": lambda c: {},
    "scan": lambda c: {"timeout": _num(c, "timeout", 1, 60, 8)},
    "connect": lambda c: {"role": _role(c), "address": _str(c, "address", 200), "name": _str(c, "name", 120)},
    "disconnect": lambda c: {"role": _role(c)},
    "forget": lambda c: {"role": _role(c)},
    "button": lambda c: {"button": _str(c, "button", 40)},
    # what a page shows, so handlebar buttons go to the right place (App.press)
    "nav": lambda c: {"page": _bool(c, "page"), "riding": _bool(c, "riding"), "open": _bool(c, "open"),
                      "used": _bool(c, "used")},
    "pacer": _pacer,
    "race_follow": lambda c: {"id": _str(c, "id", 80) or None},
    "race_say": lambda c: {"preset": _str(c, "preset", 40)},
    "sim": _sim,
    "effort": lambda c: {"delta": _num(c, "delta", -1, 1, 0)},
}


def clean(raw: Any) -> dict:
    """The command, checked (see the module's doc), or CommandError."""
    if not isinstance(raw, dict):
        raise CommandError("a command is a JSON object")
    op = raw.get("cmd")
    cleaner = CLEANERS.get(op) if isinstance(op, str) else None
    if cleaner is None:
        raise CommandError("unknown command")
    return {"cmd": op, **cleaner(raw)}
