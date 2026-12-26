"""Planned workouts from the rider's intervals.icu calendar, into the workout library.

intervals.icu's API (Basic auth: user "API_KEY", the rider's key from intervals.icu → Settings →
Developer; athlete id 0 = the key's owner):
* ``GET /api/v1/athlete/0/events?oldest=YYYY-MM-DD&newest=YYYY-MM-DD&category=WORKOUT``: the
  calendar's planned workouts (local dates);
* ``GET /api/v1/athlete/0/events/{id}/download.zwo``: one of them as a Zwift workout.

Only rides are listed (types Ride and VirtualRide). An imported workout's source is
``intervals:<event id>``, so importing it again replaces it (the coach may have changed it).
The key is sent to intervals.icu only.
"""
from __future__ import annotations

import base64
from datetime import date, timedelta
from typing import Optional

import aiohttp

from . import upload as up
from .i18n import CodedError

DAYS_AHEAD = 14
RIDE_TYPES = {"Ride", "VirtualRide"}
SOURCE = "intervals:"


class PlannedError(CodedError):
    pass


def _auth(api_key: str) -> dict:
    if not api_key:
        raise PlannedError("Add your intervals.icu API key under Rider", "upload_intervals_key")
    return {"Authorization": "Basic " + base64.b64encode(f"API_KEY:{api_key}".encode()).decode()}


def planned(events: list, imported: set[str]) -> list[dict]:
    """The ride workouts among intervals.icu calendar events, soonest first, each with whether
    it is in the library already."""
    out = []
    for e in events if isinstance(events, list) else []:
        if not isinstance(e, dict) or e.get("category") != "WORKOUT" or e.get("type") not in RIDE_TYPES:
            continue
        try:
            eid = int(e["id"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append({"id": eid, "name": str(e.get("name") or "Workout")[:120],
                    "date": str(e.get("start_date_local") or "")[:10],
                    "duration_s": e.get("moving_time") if isinstance(e.get("moving_time"), (int, float)) else None,
                    "load": e.get("icu_training_load") if isinstance(e.get("icu_training_load"), (int, float)) else None,
                    "description": str(e.get("description") or "")[:500],
                    "imported": f"{SOURCE}{eid}" in imported})
    out.sort(key=lambda x: (x["date"], x["id"]))
    return out


async def list_planned(api_key: str, today: date, imported: set[str], days: int = DAYS_AHEAD) -> list[dict]:
    params = {"oldest": today.isoformat(), "newest": (today + timedelta(days=days)).isoformat(), "category": "WORKOUT"}
    async with aiohttp.ClientSession(timeout=up.TIMEOUT, headers={"User-Agent": up.USER_AGENT}) as http:
        async with http.get(up.INTERVALS_API + "/api/v1/athlete/0/events", params=params, headers=_auth(api_key)) as r:
            if r.status in (401, 403):
                raise PlannedError("intervals.icu rejected the API key", "upload_intervals_rejected")
            if r.status != 200:
                raise PlannedError(f"intervals.icu didn't send the calendar ({r.status})", "intervals_calendar_failed", status=r.status)
            try:
                events = await r.json(content_type=None)
            except (ValueError, aiohttp.ContentTypeError, UnicodeDecodeError):
                events = []
    return planned(events, imported)


async def download_zwo(api_key: str, event_id: int) -> bytes:
    url = f"{up.INTERVALS_API}/api/v1/athlete/0/events/{int(event_id)}/download.zwo"
    async with aiohttp.ClientSession(timeout=up.TIMEOUT, headers={"User-Agent": up.USER_AGENT}) as http:
        async with http.get(url, headers=_auth(api_key)) as r:
            if r.status in (401, 403):
                raise PlannedError("intervals.icu rejected the API key", "upload_intervals_rejected")
            if r.status == 404:
                raise PlannedError("That workout isn't on your intervals.icu calendar any more", "intervals_workout_gone")
            if r.status != 200:
                raise PlannedError(f"intervals.icu didn't send the workout ({r.status})", "intervals_workout_failed", status=r.status)
            data = await r.content.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise PlannedError("The workout from intervals.icu is too big", "intervals_workout_failed", status=413)
    return data


def existing(workouts: list[dict], event_id: int) -> Optional[str]:
    """The library workout imported from this event before, if any."""
    src = f"{SOURCE}{int(event_id)}"
    return next((w["id"] for w in workouts if w.get("source") == src and not str(w.get("id", "")).startswith("builtin-")), None)
