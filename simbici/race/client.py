"""This simbici talking to a race server: the central one, or one running in this process.

Owned by the CLIENT builder (docs/racing.md, "Client"). The local server (server.py)
holds one RaceController. It reaches the race server through a RaceClient: a
RemoteRaceClient (HTTP + websocket to ``settings.race_server_url``) or a LocalRaceClient
(calls an in-process hub.RaceHub directly, when race_server_url is empty). Both behave
the same: same methods, same message dicts, same RaceError(status, message).

Everything received from a remote server is validated (protocol.clean_tick / clean_field,
``clean_event`` here for event dicts, ``clean_results`` for results; events.Event.from_dict is NOT
used for remote data: event dicts are only displayed and read for a few numbers).

Choices where the contract left room (docs/racing.md):
- A bare race server address on the local network ("192.168.1.20") means port 8768, the
  race server's default (group.host_url alone would pick simbici's 8765).
- The rider's start offset is, in order: our entry in the latest "field" (it follows
  sign-ups and withdrawals that move time-trial slots), the welcome's ``start_offset_s``,
  the one sign-up answered (late entries), the category's offset in a road race. A time
  trial rider with none of these has no known start yet (my_start_local None).
- Who we are on a remote race server (``GET /api/race/info`` says how it identifies
  riders): a **rider-key** server gives us a rider id and key the first time (from the
  sign-up's answer, or ``POST /api/riders`` before creating a private ride), kept per
  server in ``race_tokens.json`` and sent as ``Authorization: Bearer``. An **accounts**
  server takes our simbici accounts app token (Settings -> Sign in), only when its
  accounts address is the one in our settings; our rider id is then the account id. A
  per-server credential from older versions is still sent, so ids bound to it keep working.
- Preset messages (no free text): RaceFeed keeps the last few "say" messages; RaceView
  shows those of the last SAY_SHOW_S seconds (muting is the browser's).
- ``leave`` withdraws only when the race is on and we have not finished: leaving the
  waiting room keeps the entry.
- The activity's ``race`` block: ``of`` is the number of competitors overall (``pos`` is
  overall too).
- Same road (docs/racing.md, "Same road for everyone"): joining rides our own route when
  its route.route_fingerprint is the event's ``route_hash``; otherwise the server's copy,
  fetched by hash, checked (a mismatch is refused: 502) and kept as a separate local route
  "<name> (race copy)" (route.save_copy), reused by later joins. Our hello carries the
  fingerprint of what we ride. Events without ``route_hash`` (older servers) copy the
  route by id only when we have none, as before.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable, Optional

import aiohttp

from .. import group as groups
from .. import __version__, names
from ..route import ROUTE_HASH, route_fingerprint, same_road, save_copy
from .events import FORMATS, KOM_CATEGORIES, MAX_CATEGORIES, MAX_TIMING_POINTS, ROUTE_ID, STATUSES, TP_KINDS
from .hub import RaceError, RaceHub   # noqa: F401  (RaceError is part of this module's API)
from .policy import PRESETS, REVIEW_TEXT

REVIEW_REASONS = tuple(REVIEW_TEXT)
from .profiles import CATEGORY_ID, COLOUR, PROFILE_ID, RiderProfile, category_for
from .protocol import (ADMIN_HEADER, CREATE_HEADER, ENTRY_HEADER, EVENT_ID, MAX_RACE_S, PHASES, PROTO, RIDER_STATES, SEND_EVERY,
                       WS_BAD_HELLO, WS_BAD_TOKEN, WS_NO_EVENT, WS_REPLACED, WS_ROUTE_MISMATCH, clean_field, clean_field_entry, clean_tick,
                       clean_tick_row)

log = logging.getLogger("simbici.race")

OnMessage = Callable[[dict], None]
RACE_PORT = 8768             # `simbici race-server`'s default port
RECONNECT_S = 3.0
PING_EVERY_S = 10.0
MAX_WS_MSG = 8 * 1024 * 1024  # a tick of 1,000 riders is ~200 KB
EXTRAPOLATE_MAX_S = 5.0       # move riders on from the last tick at most this long
DRAFT_RANGE_M = 15.0
MAX_RESULT_ROWS = 5000
SAY_SHOW_S = 8.0              # a preset message stays on screen this long
INVITE = re.compile(r"^[A-Za-z0-9-]{4,16}$")
ROUTE_MISMATCH = "Your copy of the route differs from the race's; re-join to download it"   # = hub.ROUTE_MISMATCH


# ------------------------------------------------------------------ validation --
def _n(v: Any, lo: float, hi: float, nd: int = 1, default: Optional[float] = 0.0) -> Optional[float]:
    if isinstance(v, bool):
        return default
    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):
        return default
    return round(min(hi, max(lo, v)), nd) if math.isfinite(v) else default


def _txt(v: Any, n: int) -> str:
    return " ".join(str(v if v is not None else "").split())[:n]


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []


def _int(v: Any, hi: float = 1e6) -> int:
    return int(_n(v, 0, hi, 0))


def _clean_result_row(d: Any) -> Optional[dict]:
    if not isinstance(d, dict) or not PROFILE_ID.match(str(d.get("id") or "")):
        return None
    cat, country = str(d.get("category") or ""), str(d.get("country") or "")
    return {"pos": _int(d.get("pos")), "cat_pos": _int(d.get("cat_pos")), "id": d["id"],
            "name": _txt(d.get("name"), 24) or "Rider", "category": cat if CATEGORY_ID.match(cat) else "?",
            "is_bot": bool(d.get("is_bot")), "country": country if re.match(r"^[A-Z]{2}$", country) else None,
            "state": d.get("state") if d.get("state") in RIDER_STATES else "dnf",
            "time_s": _n(d.get("time_s"), 0, 1e6, 2, None), "gap_s": _n(d.get("gap_s"), 0, 1e6, 1, None),
            "distance_m": _n(d.get("distance_m"), 0, 5e6), "avg_power": _int(d.get("avg_power"), 3000),
            "avg_wkg": _n(d.get("avg_wkg"), 0, 40, 2), "points": _int(d.get("points"), 10000),
            "kom": _int(d.get("kom"), 10000), "under_review": bool(d.get("under_review")),
            "disqualified": bool(d.get("disqualified"))}


def _clean_ranking(v: Any, key: str) -> dict:
    out = {}
    for cid, rows in list(v.items())[:MAX_CATEGORIES] if isinstance(v, dict) else []:
        if CATEGORY_ID.match(str(cid)):
            out[cid] = [{"pos": _int(r.get("pos")), "id": r["id"], "name": _txt(r.get("name"), 24) or "Rider",
                         key: _int(r.get(key), 10000)}
                        for r in _list(rows)[:MAX_RESULT_ROWS]
                        if isinstance(r, dict) and PROFILE_ID.match(str(r.get("id") or ""))]
    return out


def clean_results(d: Any) -> Optional[dict]:
    """Results JSON (docs/racing.md, "Results") from a race server, every field checked and
    typed: numbers are numbers, ids and categories match their patterns, text is bounded.
    None when it is not results at all."""
    if not isinstance(d, dict):
        return None
    rows = lambda v: [r for r in map(_clean_result_row, _list(v)[:MAX_RESULT_ROWS]) if r]   # noqa: E731
    cats = []
    for c in _list(d.get("categories"))[:MAX_CATEGORIES]:
        if isinstance(c, dict) and CATEGORY_ID.match(str(c.get("id") or "")):
            colour = str(c.get("color") or "")
            cats.append({"id": c["id"], "name": _txt(c.get("name"), 40) or c["id"],
                         "color": colour if COLOUR.match(colour) else "#888888"})
    tps = []
    for tp in _list(d.get("timing_points"))[:1000]:
        if not isinstance(tp, dict):
            continue
        cr = [{"id": c["id"], "category": str(c.get("category")) if CATEGORY_ID.match(str(c.get("category") or "")) else "?",
               "time_s": _n(c.get("time_s"), 0, 1e6, 2, None), "points": _int(c.get("points"), 10000)}
              for c in _list(tp.get("crossings"))[:MAX_RESULT_ROWS]
              if isinstance(c, dict) and PROFILE_ID.match(str(c.get("id") or ""))]
        tps.append({"id": _txt(tp.get("id"), 24), "name": _txt(tp.get("name"), 40),
                    "kind": tp.get("kind") if tp.get("kind") in TP_KINDS else "split",
                    "lap": _int(tp.get("lap"), 1000), "distance_m": _n(tp.get("distance_m"), 0, 5e6),
                    "crossings": cr})
    eid, rid, rh = str(d.get("event_id") or ""), str(d.get("route_id") or ""), str(d.get("route_hash") or "")
    by_cat = d.get("by_category") if isinstance(d.get("by_category"), dict) else {}
    return {"event_id": eid if EVENT_ID.match(eid) else "", "name": _txt(d.get("name"), 80),
            "format": d.get("format") if d.get("format") in FORMATS else "road",
            "route_id": rid if ROUTE_ID.match(rid) else "", "route_name": _txt(d.get("route_name"), 80),
            "route_hash": rh if ROUTE_HASH.match(rh) else "",
            "distance_m": _n(d.get("distance_m"), 0, 5e6), "laps": int(_n(d.get("laps"), 1, 1000, 0, 1)),
            "start_at": _n(d.get("start_at"), 0, 1e11, 3), "finished_at": _n(d.get("finished_at"), 0, 1e11, 3, None),
            "provisional": bool(d.get("provisional")), "categories": cats, "overall": rows(d.get("overall")),
            "by_category": {cid: rows(v) for cid, v in list(by_cat.items())[:MAX_CATEGORIES] if CATEGORY_ID.match(str(cid))},
            "points": _clean_ranking(d.get("points"), "points"), "kom": _clean_ranking(d.get("kom"), "kom"),
            "timing_points": tps,
            "review": {k: [r for r in _list(v)[:8] if r in REVIEW_REASONS]
                       for k, v in list((d.get("review") if isinstance(d.get("review"), dict) else {}).items())[:MAX_RESULT_ROWS]
                       if PROFILE_ID.match(str(k))}}


def _clean_category(d: Any) -> Optional[dict]:
    if not isinstance(d, dict) or not CATEGORY_ID.match(str(d.get("id") or "")):
        return None
    colour = str(d.get("color") or "")
    return {"id": d["id"], "name": _txt(d.get("name"), 40) or d["id"],
            "min_wkg": _n(d.get("min_wkg"), 0, 15, 2), "max_wkg": _n(d.get("max_wkg"), 0, 15, 2, None),
            "start_offset_s": int(_n(d.get("start_offset_s"), 0, 3600, 0)),
            "bots": int(_n(d.get("bots"), 0, 100, 0)),
            "color": colour if COLOUR.match(colour) else "#888888"}


def _clean_tp(d: Any) -> Optional[dict]:
    if not isinstance(d, dict) or d.get("kind") not in TP_KINDS:
        return None
    laps = [int(x) for x in _list(d.get("laps"))[:1000] if isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= 1000]
    return {"id": _txt(d.get("id"), 24), "name": _txt(d.get("name"), 40), "kind": d["kind"],
            "distance_m": _n(d.get("distance_m"), 0, 5e6), "laps": laps,
            "kom_category": d.get("kom_category") if d.get("kom_category") in KOM_CATEGORIES else None}


def _clean_entrant(d: Any) -> Optional[dict]:
    e = clean_field_entry(d)
    if e is None:
        return None
    e.pop("start_offset_s", None)
    e["joined_at"] = _n(d.get("joined_at"), 0, 1e11, 3)
    return e


def clean_event(d: Any) -> Optional[dict]:
    """An event dict (EventPublic / EventSummary) from a race server, keeping only known
    fields with checked types, or None when it is unusable."""
    if not isinstance(d, dict) or not EVENT_ID.match(str(d.get("id") or "")):
        return None
    if not ROUTE_ID.match(str(d.get("route_id") or "")):
        return None
    start = _n(d.get("start_at"), 0, 1e11, 3, None)
    cats = [c for c in map(_clean_category, _list(d.get("categories"))[:MAX_CATEGORIES]) if c]
    if start is None or not cats:
        return None
    fmt = d.get("format") if d.get("format") in FORMATS else "road"
    counts = d.get("counts") if isinstance(d.get("counts"), dict) else {}
    out = {
        "id": d["id"], "name": _txt(d.get("name"), 80) or "Race", "description": str(d.get("description") or "")[:500],
        "format": fmt, "route_id": d["route_id"], "route_name": _txt(d.get("route_name"), 120),
        "out_and_back": bool(d.get("out_and_back")), "route_distance_m": _n(d.get("route_distance_m"), 0, 5e6),
        "route_loop": bool(d.get("route_loop")), "laps": int(_n(d.get("laps"), 1, 50, 0, 1)),
        "route_hash": str(d["route_hash"]) if ROUTE_HASH.match(str(d.get("route_hash") or "")) else "",
        "distance_m": _n(d.get("distance_m"), 0, 5e7), "start_at": start, "categories": cats,
        "timing_points": [t for t in map(_clean_tp, _list(d.get("timing_points"))[:MAX_TIMING_POINTS]) if t],
        "drafting": bool(d.get("drafting")) and fmt == "road", "bot_difficulty": _n(d.get("bot_difficulty"), 0.5, 1.5, 2, 1.0),
        "tt_interval_s": int(_n(d.get("tt_interval_s"), 5, 300, 0, 30)),
        "max_riders": int(_n(d.get("max_riders"), 1, 500, 0, 200)),
        "enforce_categories": bool(d.get("enforce_categories")),
        "created_at": _n(d.get("created_at"), 0, 1e11, 3), "created_by": _txt(d.get("created_by"), 24),
        "started_at": _n(d.get("started_at"), 0, 1e11, 3, None), "finished_at": _n(d.get("finished_at"), 0, 1e11, 3, None),
        "cancelled": bool(d.get("cancelled")), "cancel_reason": _txt(d.get("cancel_reason"), 120),
        "entrant_count": int(_n(d.get("entrant_count"), 0, 1e5, 0)),
        "counts": {c["id"]: int(_n(counts.get(c["id"]), 0, 1e5, 0)) for c in cats},
        "status": d.get("status") if d.get("status") in STATUSES else "upcoming",
        "waiting_open": bool(d.get("waiting_open")), "signup_open": bool(d.get("signup_open")),
        "visibility": "private" if d.get("visibility") == "private" else "public",
    }
    if "phase" in d:
        out["phase"] = d["phase"] if d.get("phase") in PHASES else None
    if "entrants" in d:
        out["entrants"] = [e for e in map(_clean_entrant, _list(d.get("entrants"))[:1000]) if e]
    return out


def allowed_categories(event: dict, profile: RiderProfile) -> list:
    """events.Event.allowed_categories for an event dict: own category or a harder one."""
    cats = event.get("categories") or []
    own = category_for(profile, cats)
    if not event.get("enforce_categories") or own is None:
        return [c["id"] for c in cats]
    floor = next(c["min_wkg"] for c in cats if c["id"] == own)
    return [c["id"] for c in cats if c["id"] == own or c["min_wkg"] > floor]


def race_url(address: str) -> str:
    """Where to reach a race server (group.host_url, but port 8768 on the local network)."""
    a = address.strip()
    url = groups.host_url(a)
    if not re.match(r"^(https?|wss?)://", a) and not a.partition(":")[2] and url.endswith(":8765"):
        url = url[:-4] + str(RACE_PORT)
    return url


# ------------------------------------------------------------------------ feeds --
class RaceFeed:
    """One live connection to an event (rider or spectator)."""

    status: str          # "connecting" | "connected" | "unreachable" | "closed"
    error: str
    offset: float        # server clock - local clock (s), from welcome/pong (min-RTT filter)
    field: dict          # rider id -> FieldEntry
    tick: Optional[dict]     # last clean "tick"
    results: Optional[dict]  # set when "results" arrives

    def __init__(self, eid: str, on_message: OnMessage, rider_id: Optional[str] = None):
        self.event_id = eid
        self.rider_id = rider_id
        self.role = "rider" if rider_id else "spectator"
        self.status, self.error = "connecting", ""
        self.offset = 0.0
        self.field = {}
        self.tick = None
        self.tick_at = 0.0               # local time.time() the last tick arrived
        self.results = None
        self.event: Optional[dict] = None    # EventSummary from welcome
        self.phase: Optional[str] = None
        self.start_offset_s: Optional[float] = None
        self.cancelled: Optional[str] = None  # the reason, once cancelled
        self._on = on_message
        self._state: Optional[dict] = None
        self._sent_at = 0.0
        self.said: list = []             # [(local time, rider id, preset)], the latest last

    def _handle(self, d: Any) -> None:
        """Every message from the hub (raw: cleaned here), then on to ``on_message``."""
        if not isinstance(d, dict):
            return
        kind, msg = d.get("type"), None
        if kind == "welcome":
            ev = clean_event(d.get("event"))
            if ev is not None:
                self.event = ev
            self.phase = d.get("phase") if d.get("phase") in PHASES else None
            so = d.get("start_offset_s")
            self.start_offset_s = None if so is None else _n(so, 0, MAX_RACE_S, 1, None)
            self.status, self.error = "connected", ""
            msg = {"type": "welcome", "proto": int(_n(d.get("proto"), 0, 1000, 0, PROTO)), "event": self.event,
                   "phase": self.phase, "server_now": _n(d.get("server_now"), 0, 1e11, 3),
                   "role": self.role, "rider_id": self.rider_id, "start_offset_s": self.start_offset_s}
            self._welcome_clock(msg["server_now"])
        elif kind == "field":
            msg = clean_field(d)
            self.field = {r["id"]: r for r in msg["riders"]}
        elif kind == "tick":
            msg = clean_tick(d)
            if msg is None:
                return
            self.tick, self.tick_at, self.phase = msg, time.time(), msg["phase"]
        elif kind == "results" and isinstance(d.get("results"), dict):
            self.results = clean_results(d["results"])
            self.phase = "finished"
            msg = {"type": "results", "results": self.results}
        elif kind == "cancelled":
            self.cancelled = _txt(d.get("reason"), 120)
            self.status, self.error = "closed", "The event was cancelled" + (f": {self.cancelled}" if self.cancelled else "")
            msg = {"type": "cancelled", "reason": self.cancelled}
        elif kind == "say":
            rid, preset = str(d.get("rider_id") or ""), d.get("preset")
            if not PROFILE_ID.match(rid) or preset not in PRESETS:
                return
            self.said = (self.said + [(time.time(), rid, preset)])[-20:]
            msg = {"type": "say", "rider_id": rid, "preset": preset}
        elif kind == "error":
            self.error = _txt(d.get("message"), 200)
            msg = {"type": "error", "message": self.error}
        if msg is not None:
            try:
                self._on(msg)
            except Exception:
                log.exception("race message handler failed")

    def _welcome_clock(self, server_now: Optional[float]) -> None:
        pass

    def send_state(self, state: dict) -> None:
        """Our rider's latest state (protocol.clean_rider_state shape); sent every SEND_EVERY,
        latest wins. No-op for spectators."""
        if self.rider_id is not None:
            self._state = state

    def server_now(self) -> float:
        """time.time() + offset."""
        return time.time() + self.offset

    async def say(self, preset: str) -> None:
        """Send a preset message (policy.PRESETS) as our rider. RaceError 400 unknown,
        403 spectators; the hub answers 429 / an "error" message when too soon."""
        if preset not in PRESETS:
            raise RaceError(400, "say: one of the preset messages", "race_say_preset")
        if self.rider_id is None:
            raise RaceError(403, "spectators can't send messages", "race_spectator_say")
        await self._say(preset)

    async def _say(self, preset: str) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        self.status = "closed"


class LocalFeed(RaceFeed):
    """In-process: the hub calls ``_handle`` with each message; states go straight in."""

    def __init__(self, hub: RaceHub, eid: str, on_message: OnMessage, rider_id: Optional[str] = None):
        super().__init__(eid, on_message, rider_id)
        self.hub = hub
        self._unsubscribe: Optional[Callable[[], None]] = None

    def send_state(self, state: dict) -> None:
        if self.rider_id is None or self.status == "closed":
            return
        now = time.monotonic()
        if now - self._sent_at >= SEND_EVERY - 0.01:
            self._sent_at = now
            try:
                self.hub.rider_state(self.event_id, self.rider_id, state)
            except Exception:
                log.exception("race: rider state not taken")

    async def _say(self, preset: str) -> None:
        self.hub.say(self.event_id, self.rider_id, preset)

    async def close(self) -> None:
        self.status = "closed"
        if self._unsubscribe is not None:
            unsub, self._unsubscribe = self._unsubscribe, None
            try:
                unsub()
            except Exception:
                pass


class RemoteFeed(RaceFeed):
    """Websocket to a central race server, reconnecting every 3 s until closed."""

    def __init__(self, base: str, eid: str, on_message: OnMessage, rider_id: Optional[str] = None,
                 token: Optional[str] = None, route_hash: Optional[str] = None,
                 auth: Optional[Callable[[], Any]] = None):
        """``auth``: gives our sign-in credential (sync or async), sent in a rider's hello;
        an accounts race server checks it on every connection."""
        super().__init__(eid, on_message, rider_id)
        self.url = base + "/api/race/ws"
        self.token = token
        self.route_hash = route_hash
        self.auth = auth
        self._samples: list[tuple[float, float]] = []    # (rtt, offset)
        self._task: Optional[asyncio.Task] = None
        self._ws = None

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())

    def _welcome_clock(self, server_now: Optional[float]) -> None:
        if not self._samples and server_now:       # a first guess until the pongs come
            self.offset = server_now - time.time()

    def _pong(self, d: dict) -> None:
        c, s = _n(d.get("c"), 0, 1e11, 6, None), _n(d.get("s"), 0, 1e11, 6, None)
        if c is None or s is None:
            return
        rtt = time.time() - c
        if not 0 <= rtt < 30:
            return
        self._samples = (self._samples + [(rtt, s - (c + rtt / 2))])[-8:]
        self.offset = min(self._samples)[1]

    async def _run(self) -> None:
        hello = {"type": "hello", "event_id": self.event_id, "role": self.role, "rider_id": self.rider_id,
                 "token": self.token, "proto": PROTO, "client": __version__}
        if self.rider_id and self.route_hash:
            hello["route_hash"] = self.route_hash
        while self.status != "closed":
            if self.rider_id and self.auth is not None:
                try:
                    cred = self.auth()
                    if inspect.isawaitable(cred):
                        cred = await cred
                except Exception:
                    cred = ""
                if cred:
                    hello["auth"] = cred
            try:
                async with aiohttp.ClientSession() as http:
                    async with http.ws_connect(self.url, heartbeat=30, max_msg_size=MAX_WS_MSG,
                                               timeout=aiohttp.ClientWSTimeout(ws_close=5)) as ws:
                        await ws.send_str(json.dumps(hello))
                        self._ws = ws
                        tasks = [asyncio.get_running_loop().create_task(f(ws)) for f in (self._sender, self._pinger)]
                        try:
                            async for msg in ws:
                                if msg.type != aiohttp.WSMsgType.TEXT:
                                    continue
                                try:
                                    d = json.loads(msg.data)
                                except ValueError:
                                    continue
                                if isinstance(d, dict) and d.get("type") == "pong":
                                    self._pong(d)
                                else:
                                    self._handle(d)
                        finally:
                            self._ws = None
                            for t in tasks:
                                t.cancel()
                        code = ws.close_code
                        if code in (WS_BAD_HELLO, WS_BAD_TOKEN, WS_NO_EVENT, WS_REPLACED, WS_ROUTE_MISMATCH):
                            self.status = "closed"
                            self.error = self.error or {WS_ROUTE_MISMATCH: ROUTE_MISMATCH,
                                                        WS_BAD_TOKEN: "The race server did not accept our entry",
                                                        WS_NO_EVENT: "The race server has no such event",
                                                        WS_REPLACED: "This rider joined the race from another simbici"
                                                        }.get(code, "The race server refused us")
                            return
            except asyncio.CancelledError:
                raise
            except aiohttp.WSServerHandshakeError as e:
                self.status, self.error = "unreachable", f"race server answered {e.status}"
            except Exception as e:
                self.status, self.error = "unreachable", str(e) or type(e).__name__
            if self.cancelled is not None or self.results is not None:
                self.status = "closed"          # nothing more will come
                return
            if self.status == "connected":
                self.status = "unreachable"
            await asyncio.sleep(RECONNECT_S)
            if self.status != "closed":
                self.status = "connecting"

    async def _say(self, preset: str) -> None:
        ws = self._ws
        if ws is None or ws.closed:
            raise RaceError(503, "not connected to the race server", "race_not_connected")
        await ws.send_str(json.dumps({"type": "say", "preset": preset}))

    async def _sender(self, ws) -> None:
        if self.rider_id is None:
            return
        last = None
        while not ws.closed:
            st = self._state
            if st is not None and st is not last:
                last = st
                await ws.send_str(json.dumps({"type": "state", "rider": st}))
            await asyncio.sleep(SEND_EVERY)

    async def _pinger(self, ws) -> None:
        n = 0
        while not ws.closed:
            await ws.send_str(json.dumps({"type": "ping", "c": time.time()}))
            n += 1
            await asyncio.sleep(0.3 if n < 3 else PING_EVERY_S)

    async def close(self) -> None:
        self.status = "closed"
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None


# ---------------------------------------------------------------------- clients --
class RaceClient:
    """The race server's API, as coroutines. Errors raise RaceError(status, message)
    (a remote server that can't be reached: RaceError(503, ...))."""

    url: str = ""        # "" for the in-process hub

    async def info(self) -> dict: raise NotImplementedError
    async def list_events(self, status: Optional[str] = None) -> dict: raise NotImplementedError
    async def get_event(self, eid: str) -> dict: raise NotImplementedError
    async def create_event(self, body: dict, route: Optional[dict] = None) -> dict: raise NotImplementedError
    async def update_event(self, eid: str, body: dict, admin_token: str, route: Optional[dict] = None) -> dict:
        raise NotImplementedError
    async def cancel_event(self, eid: str, admin_token: str) -> None: raise NotImplementedError
    async def signup(self, eid: str, profile: RiderProfile, category: Optional[str] = None,
                     credential: Optional[str] = None, invite: Optional[str] = None) -> dict:
        raise NotImplementedError
    async def withdraw(self, eid: str, rider_id: str, entry_token: str) -> None: raise NotImplementedError
    async def find_invite(self, code: str) -> dict: raise NotImplementedError
    async def ban(self, eid: str, rider_id: str, admin_token: str, reason: str = "", ban: bool = True) -> dict:
        """Remove a rider from the event, and (``ban``) ban them from it."""
        raise NotImplementedError
    async def register(self) -> dict:
        """A rider id and key from a rider-key server: {"rider_id", "rider_key"}."""
        raise NotImplementedError
    async def whoami(self) -> Optional[dict]:
        """{"id", "name", "organiser"} for our credential (None without one)."""
        raise NotImplementedError
    async def live(self, eid: str) -> dict: raise NotImplementedError
    async def results(self, eid: str) -> dict: raise NotImplementedError
    async def fetch_route(self, rid: str, route_hash: Optional[str] = None) -> dict:
        """The event's route (group.clean_route-validated for remote servers); with
        ``route_hash`` the server's copy with that fingerprint (the caller still checks it)."""
        raise NotImplementedError

    async def connect(self, eid: str, on_message: OnMessage, rider_id: Optional[str] = None,
                      token: Optional[str] = None, route_hash: Optional[str] = None) -> RaceFeed:
        """Open the live feed (spectator when rider_id is None). ``on_message`` gets every
        clean message dict. Remote: reconnects every 3 s until closed. ``route_hash``: the
        fingerprint of the road our rider rides (the hub refuses another road)."""
        raise NotImplementedError

    async def close(self) -> None: raise NotImplementedError


def _hub_call(fn: Callable, *a, **k) -> Any:
    """A hub method, with its bad-input errors as RaceError like over HTTP."""
    from .events import EventError
    from .profiles import ProfileError
    try:
        return fn(*a, **k)
    except EventError as e:
        raise RaceError(e.status, str(e)) from None
    except (ProfileError, KeyError) as e:
        raise RaceError(400 if isinstance(e, ProfileError) else 404, str(e)) from None


class LocalRaceClient(RaceClient):
    """The in-process hub: direct calls, the same dicts as over the network."""

    def __init__(self, hub: RaceHub):
        self.hub = hub
        self.url = ""

    async def info(self) -> dict:
        return _hub_call(self.hub.info)

    async def list_events(self, status: Optional[str] = None) -> dict:
        return _hub_call(self.hub.list_events, status)

    async def get_event(self, eid: str) -> dict:
        return _hub_call(self.hub.get_event, eid)

    async def create_event(self, body: dict, route: Optional[dict] = None) -> dict:
        # in-process: this computer's own rider organises (public events, private rides)
        return _hub_call(self.hub.create_event, body, route, "", trusted=True)

    async def update_event(self, eid: str, body: dict, admin_token: str, route: Optional[dict] = None) -> dict:
        return _hub_call(self.hub.update_event, eid, body, admin_token, trusted=True, route=route)

    async def cancel_event(self, eid: str, admin_token: str) -> None:
        _hub_call(self.hub.cancel_event, eid, admin_token)

    async def signup(self, eid: str, profile: RiderProfile, category: Optional[str] = None,
                     credential: Optional[str] = None, invite: Optional[str] = None) -> dict:
        # in-process: this computer's own rider, trusted like the profile store itself
        return _hub_call(self.hub.signup, eid, profile.to_dict(), category, trusted=True)

    async def find_invite(self, code: str) -> dict:
        return _hub_call(self.hub.find_invite, code)

    async def ban(self, eid: str, rider_id: str, admin_token: str, reason: str = "", ban: bool = True) -> dict:
        return _hub_call(self.hub.ban_rider, eid, rider_id, admin_token, reason, ban=ban)

    async def register(self) -> dict:
        raise RaceError(404, "the in-process race server knows this rider already")

    async def whoami(self) -> Optional[dict]:
        return None

    async def withdraw(self, eid: str, rider_id: str, entry_token: str) -> None:
        _hub_call(self.hub.withdraw, eid, rider_id, entry_token)

    async def live(self, eid: str) -> dict:
        return _hub_call(self.hub.live, eid)

    async def results(self, eid: str) -> dict:
        return _hub_call(self.hub.results, eid)

    async def fetch_route(self, rid: str, route_hash: Optional[str] = None) -> dict:
        return _hub_call(self.hub.get_route, rid, route_hash)

    async def connect(self, eid: str, on_message: OnMessage, rider_id: Optional[str] = None,
                      token: Optional[str] = None, route_hash: Optional[str] = None) -> RaceFeed:
        feed = LocalFeed(self.hub, eid, on_message, rider_id)

        def route_changed() -> None:
            feed.status, feed.error, feed._unsubscribe = "closed", ROUTE_MISMATCH, None
        feed._unsubscribe = _hub_call(self.hub.subscribe, eid, feed._handle, rider_id, token,
                                      route_hash=route_hash if rider_id else None, on_route_changed=route_changed)
        feed.status = "connected"
        return feed

    async def close(self) -> None:
        pass     # the hub belongs to the server (it closes it)


class RemoteRaceClient(RaceClient):
    def __init__(self, url: str, create_key: str = ""):
        """``url`` as typed in settings (group.host_url normalises it). ``bearer`` (set by
        the RaceController) gives the credential for requests that say who we are."""
        self.url = race_url(url)
        self.create_key = create_key
        self.bearer: Callable[[], Any] = lambda: ""
        self._http: Optional[aiohttp.ClientSession] = None

    async def _auth(self, headers: Optional[dict] = None) -> dict:
        tok = self.bearer()
        if inspect.isawaitable(tok):
            tok = await tok
        h = dict(headers or {})
        if tok:
            h["Authorization"] = f"Bearer {tok}"
        return h

    async def _req(self, method: str, path: str, body: Any = None, headers: Optional[dict] = None,
                   timeout: float = 30) -> Any:
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
        try:
            async with self._http.request(method, self.url + path, json=body, headers=headers,
                                          timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                if r.status == 204:
                    return {}
                text = await r.text()
                try:
                    data = json.loads(text) if text else None
                except ValueError:
                    data = None
                if r.status >= 400:
                    msg = data.get("error") if isinstance(data, dict) else text
                    code = data.get("code") if isinstance(data, dict) else ""
                    params = data.get("params") if isinstance(data, dict) else None
                    if not (isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,40}", code)):
                        code = ""
                    params = {k: _txt(v, 120) if isinstance(v, str) else v for k, v in params.items()
                              if isinstance(k, str) and re.fullmatch(r"[a-z_][a-z0-9_]{0,39}", k)
                              and k not in ("status", "message", "code") and isinstance(v, (str, int, float))
                              } if code and isinstance(params, dict) else {}
                    raise RaceError(r.status, _txt(msg, 300) or f"race server answered {r.status}", code, **params)
                if not isinstance(data, dict):
                    raise RaceError(502, "the race server sent something unexpected", "race_server_unexpected")
                return data
        except RaceError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, UnicodeDecodeError) as e:
            raise RaceError(503, f"Couldn't reach the race server: {e or 'timeout'}", "race_unreachable",
                            detail=str(e or "timeout")) from None

    @staticmethod
    def _eid(eid: str) -> str:
        if not EVENT_ID.match(str(eid)):
            raise RaceError(404, "no such event", "race_no_event")
        return eid

    @staticmethod
    def _event(d: Any) -> dict:
        ev = clean_event(d)
        if ev is None:
            raise RaceError(502, "the race server sent a broken event", "race_server_broken")
        return ev

    async def info(self) -> dict:
        d = await self._req("GET", "/api/race/info", timeout=10)
        ev = d.get("events") if isinstance(d.get("events"), dict) else {}
        acc = str(d.get("accounts_url") or "")
        return {"name": _txt(d.get("name"), 80), "proto": int(_n(d.get("proto"), 0, 1000, 0)),
                "server_now": _n(d.get("server_now"), 0, 1e11, 3),
                "events": {k: int(_n(ev.get(k), 0, 1e6, 0)) for k in ("upcoming", "live", "finished")},
                "auth": "accounts" if d.get("auth") == "accounts" else "rider-key",
                "accounts_url": acc.rstrip("/") if re.match(r"^https?://[^\s/]+$", acc.rstrip("/")) else ""}

    async def list_events(self, status: Optional[str] = None) -> dict:
        d = await self._req("GET", "/api/events" + (f"?status={status}" if status in STATUSES else ""))
        return {"events": [e for e in map(clean_event, _list(d.get("events"))[:1000]) if e],
                "server_now": _n(d.get("server_now"), 0, 1e11, 3)}

    async def get_event(self, eid: str) -> dict:
        d = await self._req("GET", f"/api/events/{self._eid(eid)}")
        return {"event": self._event(d.get("event")), "phase": d.get("phase") if d.get("phase") in PHASES else None,
                "server_now": _n(d.get("server_now"), 0, 1e11, 3)}

    async def create_event(self, body: dict, route: Optional[dict] = None) -> dict:
        headers = await self._auth({names.wire(CREATE_HEADER): self.create_key} if self.create_key else None)
        d = await self._req("POST", "/api/events", {**body, "route": route} if route else body, headers, timeout=120)
        tok = str(d.get("admin_token") or "")[:128]
        out = {"event": self._event(d.get("event")), "admin_token": tok}
        code = str(d.get("invite_code") or "")
        if INVITE.match(code):
            out["invite_code"] = code
        return out

    async def update_event(self, eid: str, body: dict, admin_token: str, route: Optional[dict] = None) -> dict:
        d = await self._req("PATCH", f"/api/events/{self._eid(eid)}", {**body, "route": route} if route else body,
                            {names.wire(ADMIN_HEADER): admin_token}, timeout=120)
        return {"event": self._event(d.get("event"))}

    async def cancel_event(self, eid: str, admin_token: str) -> None:
        await self._req("DELETE", f"/api/events/{self._eid(eid)}", None, {names.wire(ADMIN_HEADER): admin_token})

    async def signup(self, eid: str, profile: RiderProfile, category: Optional[str] = None,
                     credential: Optional[str] = None, invite: Optional[str] = None) -> dict:
        body = {"profile": profile.to_dict(), "category": category}
        if credential:
            body["credential"] = credential
        if invite:
            body["invite"] = invite
        d = await self._req("POST", f"/api/events/{self._eid(eid)}/entries", body, await self._auth())
        entry = _clean_entrant(d.get("entry"))
        tok = str(d.get("entry_token") or "")
        if entry is None or not 8 <= len(tok) <= 128:
            raise RaceError(502, "the race server sent a broken entry", "race_server_broken")
        so = d.get("start_offset_s")
        out = {"entry": entry, "entry_token": tok, "rider_id": entry["id"],
               "allowed_categories": [c for c in _list(d.get("allowed_categories"))[:MAX_CATEGORIES]
                                      if isinstance(c, str) and CATEGORY_ID.match(c)],
               "start_offset_s": None if so is None else _n(so, 0, MAX_RACE_S, 1, None)}
        key = str(d.get("rider_key") or "")
        if PROFILE_ID.match(str(d.get("rider_id") or "")) and d.get("rider_id") == entry["id"] and 16 <= len(key) <= 256:
            out["rider_key"] = key
        return out

    async def find_invite(self, code: str) -> dict:
        code = str(code or "").strip()
        if not INVITE.match(code):
            raise RaceError(404, "an invite code is 8 letters and digits", "race_invite_format")
        d = await self._req("GET", f"/api/invites/{code}")
        return {"event": self._event(d.get("event")), "server_now": _n(d.get("server_now"), 0, 1e11, 3)}

    async def ban(self, eid: str, rider_id: str, admin_token: str, reason: str = "", ban: bool = True) -> dict:
        if not PROFILE_ID.match(str(rider_id)):
            raise RaceError(404, "no such rider", "race_no_rider")
        d = await self._req("POST", f"/api/events/{self._eid(eid)}/bans",
                            {"rider_id": rider_id, "reason": reason, "ban": bool(ban)}, {names.wire(ADMIN_HEADER): admin_token})
        return {"banned": [x for x in _list(d.get("banned"))[:1000] if isinstance(x, str) and PROFILE_ID.match(x)]}

    async def register(self) -> dict:
        d = await self._req("POST", "/api/riders", {})
        rid, key = str(d.get("rider_id") or ""), str(d.get("rider_key") or "")
        if not PROFILE_ID.match(rid) or not 16 <= len(key) <= 256:
            raise RaceError(502, "the race server sent a broken rider", "race_server_broken")
        return {"rider_id": rid, "rider_key": key}

    async def whoami(self) -> Optional[dict]:
        h = await self._auth()
        if not h:
            return None
        d = await self._req("GET", "/api/race/me", None, h, timeout=10)
        rid = str(d.get("id") or "")
        return {"id": rid, "name": _txt(d.get("name"), 40), "organiser": bool(d.get("organiser"))} \
            if PROFILE_ID.match(rid) else None

    async def withdraw(self, eid: str, rider_id: str, entry_token: str) -> None:
        if not PROFILE_ID.match(str(rider_id)):
            raise RaceError(404, "not entered", "race_not_signed_up")
        await self._req("DELETE", f"/api/events/{self._eid(eid)}/entries/{rider_id}", None, {names.wire(ENTRY_HEADER): entry_token})

    async def live(self, eid: str) -> dict:
        d = await self._req("GET", f"/api/events/{self._eid(eid)}/live")
        return {"phase": d.get("phase") if d.get("phase") in PHASES else None, "t": _n(d.get("t"), -1e7, 1e6, 2),
                "server_now": _n(d.get("server_now"), 0, 1e11, 3),
                "field": [r for r in map(clean_field_entry, _list(d.get("field"))[:1000]) if r],
                "riders": [r for r in map(clean_tick_row, _list(d.get("riders"))[:1000]) if r]}

    async def results(self, eid: str) -> dict:
        res = clean_results(await self._req("GET", f"/api/events/{self._eid(eid)}/results"))
        if res is None:
            raise RaceError(502, "the race server sent broken results", "race_server_broken")
        return res

    async def fetch_route(self, rid: str, route_hash: Optional[str] = None) -> dict:
        if not ROUTE_ID.match(str(rid)):
            raise RaceError(404, "no such route", "race_no_route")
        q = f"?hash={route_hash}" if route_hash and ROUTE_HASH.match(route_hash) else ""
        data = groups.clean_route(await self._req("GET", f"/api/routes/{rid}{q}", timeout=120))
        if data is None or data["id"] != rid:
            raise RaceError(502, "the race server sent a broken route", "race_server_broken")
        return data

    async def connect(self, eid: str, on_message: OnMessage, rider_id: Optional[str] = None,
                      token: Optional[str] = None, route_hash: Optional[str] = None) -> RaceFeed:
        feed = RemoteFeed(self.url, self._eid(eid), on_message, rider_id, token, route_hash, self.bearer)
        feed.start()
        return feed

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()
            self._http = None


# ------------------------------------------------------------------- controller --
RACE_COPY_KEEP_S = 12 * 3600.0     # a joined race's road is kept this long after its start


def needed_route_hashes(tokens_path: Path, now: Optional[float] = None, strict: bool = False) -> set:
    """Fingerprints of the roads of races we are signed up for and joined once (their
    entry in race_tokens.json, any race server), not started more than RACE_COPY_KEEP_S ago:
    "Remove copies" keeps their race copies. ``strict``: a file that is there but can't be
    read raises OSError/ValueError instead of counting as no races."""
    now = time.time() if now is None else now
    try:
        all_ = json.loads(Path(tokens_path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except (OSError, ValueError):
        if strict:
            raise
        return set()
    if strict and not isinstance(all_, dict):
        raise ValueError("not a JSON object")
    out = set()
    for t in all_.values() if isinstance(all_, dict) else ():
        if not isinstance(t, dict) or not t.get("entry") or not ROUTE_HASH.match(str(t.get("route_hash") or "")):
            continue
        try:
            start = float(t.get("start_at"))
        except (TypeError, ValueError, OverflowError):
            start = now                     # no start known: keep it
        if start > now - RACE_COPY_KEEP_S:
            out.add(t["route_hash"])
    return out


class RaceController:
    """What the local server needs: the browser's /api/race/* endpoints call these, the
    ticker calls ``view`` / ``draft_gaps`` / ``feed_session`` 4x a second.

    Tokens (admin and entry) are kept in ``tokens_path`` (``<home>/race_tokens.json``),
    keyed by f"{client.url or 'local'}|{event_id}". ``routes`` (a route.RouteStore) is where
    an event's route is copied to when joining."""

    def __init__(self, client: RaceClient, tokens_path: Path, profile: Callable[[], RiderProfile],
                 routes: Any = None, account: Callable[[], Optional[dict]] = lambda: None):
        """``account``: this simbici's accounts sign-in ({"url", "token", "id", "name"}) or
        None; its token goes only to race servers that use that same accounts service."""
        self.client = client
        self.tokens_path = Path(tokens_path)
        self.profile = profile
        self.routes = routes
        self.account = account
        self._server: Optional[dict] = None    # the race server's info (how it identifies riders)
        if isinstance(client, RemoteRaceClient):
            client.bearer = self._bearer
        self.joined: Optional[dict] = None     # {"event_id", "role": "rider"|"spectator", "category"} or None
        self.follow: Optional[str] = None      # rider id the camera follows (None: us, or the leader when spectating)
        self.feed: Optional[RaceFeed] = None
        self.event: Optional[dict] = None      # the joined event (clean, with entrants)
        self.me: Optional[str] = None          # our rider id while riding
        self.on_results: Callable[[str, dict], None] = lambda eid, results: None

    # ---- tokens ---------------------------------------------------------------------
    def _key(self, eid: str) -> str:
        return f"{self.client.url or 'local'}|{eid}"

    def _tokens(self) -> dict:
        try:
            d = json.loads(self.tokens_path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def tokens(self, eid: str) -> dict:
        t = self._tokens().get(self._key(eid))
        return t if isinstance(t, dict) else {}

    def _keep(self, eid: str, **kv) -> None:
        all_ = self._tokens()
        cur = {**(all_.get(self._key(eid)) or {}), **kv}
        all_[self._key(eid)] = {k: v for k, v in cur.items() if v is not None}
        if not all_[self._key(eid)]:
            del all_[self._key(eid)]
        self._write(all_)

    def _write(self, all_: dict) -> None:
        tmp = self.tokens_path.with_suffix(".json.part")
        tmp.write_text(json.dumps(all_, indent=1), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)       # tokens let anyone withdraw us / edit our events
        except OSError:
            pass
        os.replace(tmp, self.tokens_path)

    def _me_info(self, ev: dict) -> dict:
        t = self.tokens(ev["id"])
        out = {"signed_up": bool(t.get("entry")), "category": t.get("category"), "admin": bool(t.get("admin"))}
        if t.get("admin") and t.get("invite"):
            out["invite"] = t["invite"]          # ours to share: we created the ride
        return out

    # ---- who we are on this race server ----------------------------------------------
    async def server(self) -> dict:
        """The race server's info (cached): "auth" and "accounts_url" say how it knows riders."""
        if self._server is None:
            self._server = await self.client.info()
        return self._server

    def _identity(self) -> dict:
        cur = self._tokens().get(f"{self.client.url}|@identity")
        return cur if isinstance(cur, dict) and PROFILE_ID.match(str(cur.get("rider_id") or "")) \
            and isinstance(cur.get("key"), str) else {}

    def _keep_identity(self, rider_id: str, key: str) -> None:
        all_ = self._tokens()
        all_[f"{self.client.url}|@identity"] = {"rider_id": rider_id, "key": key}
        self._write(all_)

    def _account_for(self, info: dict) -> Optional[dict]:
        """Our accounts sign-in, if it is with the accounts service this server uses."""
        acc = self.account()
        if not acc or not info.get("accounts_url"):
            return None
        return acc if str(acc.get("url") or "").rstrip("/") == info["accounts_url"] else None

    async def _bearer(self) -> str:
        if not self.client.url:
            return ""
        info = await self.server()
        if info.get("auth") == "accounts":
            acc = self._account_for(info)
            return acc["token"] if acc else ""
        return self._identity().get("key", "")

    async def _need_account(self) -> None:
        info = await self.server()
        if info.get("auth") != "accounts" or self._account_for(info):
            return
        where = info.get("accounts_url") or "its accounts service"
        if self.account():
            raise RaceError(401, f"This race server signs riders in with {where}: set that accounts address "
                                 "in Settings and sign in again", "race_other_accounts", where=where)
        raise RaceError(401, f"This race server uses simbici accounts ({where}): sign in under Settings first",
                        "race_need_sign_in", where=where)

    async def ensure_identity(self) -> None:
        """Before an action that needs to say who we are (creating a private ride): a
        rider-key server makes us a rider once; an accounts server needs us signed in."""
        if not self.client.url:
            return
        info = await self.server()
        if info.get("auth") == "accounts":
            await self._need_account()
        elif not self._identity():
            d = await self.client.register()
            self._keep_identity(d["rider_id"], d["rider_key"])

    def rider_id(self) -> str:
        """Our rider id on this race server (the profile's id in-process; the server's
        rider id or account id remotely; "" when it has not given us one yet)."""
        if not self.client.url:
            return self.profile().id
        info = self._server or {}
        if info.get("auth") == "accounts":
            acc = self._account_for(info)
            return str(acc.get("id") or "") if acc else ""
        return self._identity().get("rider_id", "")

    async def whoami(self) -> Optional[dict]:
        """{"id", "name", "organiser"} on a remote server when we have a credential there."""
        if not self.client.url:
            return {"id": self.profile().id, "name": self.profile().name, "organiser": True}
        try:
            await self.server()
            return await self.client.whoami()
        except RaceError:
            return None

    # ---- calendar --------------------------------------------------------------------
    async def info(self) -> dict:
        return await self.client.info()

    async def list_events(self, status: Optional[str] = None) -> dict:
        """The public calendar, plus the private rides we created or entered (they are not
        listed by the server: we know them from our tokens)."""
        d = await self.client.list_events(status)
        events = list(d.get("events", []))
        known, prefix = {e["id"] for e in events}, f"{self.client.url or 'local'}|"
        mine = [k[len(prefix):] for k, v in self._tokens().items() if k.startswith(prefix) and isinstance(v, dict)
                and (v.get("entry") or v.get("admin")) and EVENT_ID.match(k[len(prefix):])]
        for eid in [e for e in mine if e not in known][:20]:
            try:
                ev = (await self.client.get_event(eid))["event"]
            except RaceError as e:
                if e.status == 404:      # gone (deleted, or hidden): forget it
                    self._keep(eid, entry=None, admin=None, invite=None, rider_id=None, category=None, start_offset_s=None)
                    continue
                raise
            if status in (None, "") or ev["status"] == status:
                events.append({k: v for k, v in ev.items() if k != "entrants"})
        return {"events": [{**e, "me": self._me_info(e)} for e in events], "server_now": d.get("server_now")}

    async def get_event(self, eid: str) -> dict:
        d = await self.client.get_event(eid)
        ev = d["event"]
        me, profile = self._me_info(ev), self.profile()
        if self.client.url:
            await self.server()
        rid = self.rider_id() or profile.id
        mine = next((e for e in ev.get("entrants") or [] if e["id"] == rid), None)
        if mine:
            me.update(signed_up=True, category=mine["category"])
        me["allowed_categories"] = allowed_categories(ev, profile)
        return {**d, "me": me}

    async def create_event(self, body: dict, route: Optional[dict] = None) -> dict:
        if self.client.url:      # who we are: organisers by id, and any private ride, need it
            info = await self.server()
            if body.get("visibility") == "private":
                await self.ensure_identity()
            elif info.get("auth") != "accounts":
                try:                 # an organiser is known by their rider id
                    await self.ensure_identity()
                except RaceError as e:
                    if e.status >= 500 or e.status == 429:
                        raise
        d = await self.client.create_event(body, route)
        self._keep(d["event"]["id"], admin=d["admin_token"], invite=d.get("invite_code"))
        out = {"event": d["event"], "admin": True}
        if d.get("invite_code"):
            out["invite_code"] = d["invite_code"]
        return out

    async def find_invite(self, code: str) -> dict:
        d = await self.client.find_invite(code)
        return {"event": d["event"], "me": self._me_info(d["event"]), "invite": str(code).strip().upper()}

    async def ban(self, eid: str, rider_id: str, reason: str = "", ban: bool = True) -> dict:
        """Remove a rider from our event and (``ban``) ban them from it (organisers only)."""
        return await self.client.ban(eid, rider_id, self._admin(eid), reason, ban)

    async def say(self, preset: str) -> None:
        """A preset message to the event we are riding (RaceError when not in one)."""
        if self.feed is None or self.joined is None:
            raise RaceError(409, "not in a race", "race_not_in_race")
        await self.feed.say(preset)

    def _admin(self, eid: str) -> str:
        tok = self.tokens(eid).get("admin")
        if not tok:
            raise RaceError(403, "only the event's creator can change it", "race_only_creator")
        return tok

    async def update_event(self, eid: str, body: dict, route: Optional[dict] = None) -> dict:
        """``route``: our route's data when the body names a route (the server then races
        exactly that road: a route edited since the event was made is sent again)."""
        return await self.client.update_event(eid, body, self._admin(eid), route)

    async def cancel_event(self, eid: str) -> None:
        await self.client.cancel_event(eid, self._admin(eid))

    def _old_credential(self) -> Optional[str]:
        """The per-server credential older versions sent (never made anew): a server that
        bound our id to it still knows us by it."""
        cur = self._tokens().get(f"{self.client.url or 'local'}|@credential")
        return cur["secret"] if isinstance(cur, dict) and isinstance(cur.get("secret"), str) else None

    async def signup(self, eid: str, category: Optional[str] = None, invite: Optional[str] = None) -> dict:
        p = self.profile()
        cred = None
        if self.client.url:
            info = await self.server()
            if info.get("auth") == "accounts":
                await self._need_account()
            elif not self._identity():
                cred = self._old_credential()
        d = await self.client.signup(eid, p, category or None, cred, invite or None)
        rid = d.get("rider_id") or d["entry"]["id"]
        if d.get("rider_key"):               # a new rider on this server: keep our id and key
            self._keep_identity(rid, d["rider_key"])
        self._keep(eid, entry=d["entry_token"], rider_id=rid, category=d["entry"]["category"],
                   start_offset_s=d.get("start_offset_s"), invite=invite or None)
        return {"entry": d["entry"], "allowed_categories": d.get("allowed_categories", [])}

    async def withdraw(self, eid: str) -> None:
        t = self.tokens(eid)
        if not t.get("entry"):
            raise RaceError(404, "not signed up", "race_not_signed_up")
        if self.joined and self.joined["event_id"] == eid:
            await self.leave(withdraw=False)
        await self.client.withdraw(eid, t.get("rider_id") or self.rider_id() or self.profile().id, t["entry"])
        self._keep(eid, entry=None, rider_id=None, category=None, start_offset_s=None)

    async def live(self, eid: str) -> dict:
        return await self.client.live(eid)

    async def results(self, eid: str) -> dict:
        return await self.client.results(eid)

    # ---- joining -------------------------------------------------------------------
    async def _open(self, eid: str, role: str) -> dict:
        d = await self.client.get_event(eid)
        ev = d["event"]
        if ev["status"] in ("finished", "cancelled"):
            raise RaceError(409, f"the event is {ev['status']}", f"race_event_{ev['status']}")
        t = self.tokens(eid)
        if role == "rider" and not t.get("entry"):
            raise RaceError(409, "sign up for the event first", "race_sign_up_first")
        local_id, route_hash = await self._race_route(ev)
        if role == "rider" and route_hash:      # "Remove copies" keeps this race's road (needed_route_hashes)
            self._keep(eid, route_hash=route_hash, start_at=ev["start_at"])
        if self.joined:
            await self.leave()
        rider = (t.get("rider_id") or self.rider_id() or self.profile().id) if role == "rider" else None
        self.feed = await self.client.connect(eid, self._on_message, rider, t.get("entry") if rider else None,
                                              route_hash if rider else None)
        self.event, self.me, self.follow = ev, rider, None
        self.joined = {"event_id": eid, "role": role, "category": t.get("category") if rider else None,
                       "route_id": local_id}
        start = self.my_start_local() if rider else None
        if start is None:
            start = ev["start_at"] - self.feed.offset
        return {"event": ev, "route_id": local_id, "out_and_back": ev["out_and_back"],
                "start_at_local": round(start, 3)}

    async def _race_route(self, ev: dict) -> tuple[str, Optional[str]]:
        """(the id of the local route to ride the event on, its fingerprint). Our own route
        when it is the event's road, else a verified race copy (see the module docstring).
        RaceError 502 when the server's copy is not the event's road."""
        rid, want = ev["route_id"], ev.get("route_hash") or ""
        if self.routes is None:
            return rid, want or None
        if want:
            mine = same_road(self.routes, rid, want)
            if mine is not None:
                return mine["id"], want
            data = await self.client.fetch_route(rid, want)
            try:
                got = route_fingerprint(data)
            except (KeyError, ValueError, TypeError, IndexError):
                got = ""
            if got != want:
                log.warning("race %s: the server's route %s has fingerprint %s, the event says %s: refused",
                            ev["id"], rid, got or "(broken)", want)
                raise RaceError(502, "The race server's copy of the route is not the race's route "
                                     "(its fingerprint does not match): not riding it", "race_server_route_mismatch")
            copy = save_copy(self.routes, data, want, "race copy")
            log.info("race %s: riding a race copy of route %s (%s) as %s", ev["id"], rid, want, copy["id"])
            return copy["id"], want
        # an event from before fingerprints: copy by id when we have none (unchecked)
        log.info("race %s has no route fingerprint: route %s by id, unchecked", ev["id"], rid)
        try:
            data = self.routes.get(rid)
        except KeyError:
            data = await self.client.fetch_route(rid)
            self.routes.save(data)
        try:
            return rid, route_fingerprint(data)
        except (KeyError, ValueError, TypeError, IndexError):
            return rid, None

    async def join(self, eid: str) -> dict:
        """Ride the event (must be signed up): open the rider feed, copy the route locally.
        Returns {"event", "route_id", "out_and_back", "start_at_local"} for the browser to
        open the waiting room; server.py then creates the RideSession (state "ready")."""
        return await self._open(eid, "rider")

    async def spectate(self, eid: str) -> dict:
        """Watch without riding: spectator feed, route copied. Same return as join."""
        return await self._open(eid, "spectator")

    def my_row(self) -> Optional[dict]:
        if self.me is None or self.feed is None or self.feed.tick is None:
            return None
        return next((r for r in self.feed.tick["riders"] if r["id"] == self.me), None)

    async def leave(self, withdraw: bool = True) -> None:
        """Close the feed; a rider still racing withdraws (DNF)."""
        feed, joined = self.feed, self.joined
        self.feed, self.joined, self.follow, self.me = None, None, None, None
        if feed is None or joined is None:
            return
        if withdraw and joined["role"] == "rider" and feed.phase == "racing" and feed.results is None:
            row = next((r for r in (feed.tick or {}).get("riders", []) if r["id"] == feed.rider_id), None)
            t = self.tokens(joined["event_id"])
            if (row is None or row["state"] in ("waiting", "racing")) and t.get("entry"):
                try:
                    await self.client.withdraw(joined["event_id"], feed.rider_id, t["entry"])
                except RaceError as e:
                    log.warning("race: withdrawing failed: %s", e.message)
        await feed.close()

    async def close(self) -> None:
        await self.leave()
        await self.client.close()

    def _on_message(self, msg: dict) -> None:
        if msg.get("type") == "welcome" and msg.get("event") and self.event:
            self.event = {**self.event, **{k: v for k, v in msg["event"].items() if k != "entrants"}}
        elif msg.get("type") == "results" and self.joined:
            self.on_results(self.joined["event_id"], msg["results"])

    # ---- riding --------------------------------------------------------------------
    def _my_offset(self) -> Optional[float]:
        feed, ev = self.feed, self.event
        if feed is None or ev is None or self.me is None:
            return None
        if self.me in feed.field:        # the latest field: slots move as riders come and go
            return feed.field[self.me]["start_offset_s"]
        if feed.start_offset_s is not None:
            return feed.start_offset_s
        so = self.tokens(ev["id"]).get("start_offset_s")
        if isinstance(so, (int, float)):
            return float(so)
        if ev["format"] == "road":
            cat = (self.joined or {}).get("category")
            c = next((c for c in ev["categories"] if c["id"] == cat), None)
            return float(c["start_offset_s"]) if c else 0.0
        return None

    def my_start_local(self) -> Optional[float]:
        """When our start comes, in local time.time() (start_at + our start_offset_s -
        offset); None when not riding an event."""
        off = self._my_offset()
        if off is None:
            return None
        return self.event["start_at"] + off - self.feed.offset

    def feed_session(self, snap: Optional[dict]) -> None:
        """Send our rider's state from the session snapshot (distance, speed_kmh, power,
        cadence, hr, elapsed, state)."""
        if snap is None or self.feed is None or self.me is None:
            return
        self.feed.send_state({k: snap.get(k) for k in ("state", "distance", "speed_kmh", "power", "cadence", "hr", "elapsed")})

    def _now_rows(self) -> list:
        """The last tick's rows, racing riders moved on by their speed since it came."""
        feed = self.feed
        if feed is None or feed.tick is None:
            return []
        age = min(EXTRAPOLATE_MAX_S, max(0.0, time.time() - feed.tick_at))
        return [{**r, "distance": round(r["distance"] + r["speed_kmh"] / 3.6 * age, 1)} if r["state"] == "racing" else r
                for r in feed.tick["riders"]]

    def draft_gaps(self, my_distance: float) -> list:
        """Gaps (m) to every racing competitor ahead, for group.draft_saving ([] when the
        event has no drafting)."""
        if self.event is None or not self.event.get("drafting") or self.event["format"] != "road":
            return []
        gaps = []
        for r in self._now_rows():
            if r["state"] == "racing" and r["id"] != self.me:
                g = r["distance"] - my_distance
                if 0 < g < DRAFT_RANGE_M:
                    gaps.append(round(g, 2))
        return gaps

    def _riders(self, my_distance: Optional[float]) -> list:
        feed, ev = self.feed, self.event
        colours = {c["id"]: c["color"] for c in ev["categories"]}
        base: dict = {}
        if feed.field:
            for rid, f in feed.field.items():
                base[rid] = dict(f)
        else:     # before the field exists: the entrants, waiting
            for e in ev.get("entrants") or []:
                base[e["id"]] = {k: e.get(k) for k in ("id", "name", "category", "is_bot", "country", "kit", "wkg")}
                base[e["id"]]["start_offset_s"] = 0.0
        empty = {"state": "waiting", "distance": 0.0, "speed_kmh": 0.0, "power": 0, "lap": 1, "pos": 0,
                 "cat_pos": 0, "time_s": None, "gap_s": None, "points": 0, "kom": 0, "draft": 0}
        rows = {r["id"]: r for r in self._now_rows()}
        out = []
        for rid in list(base) + [r for r in rows if r not in base]:
            f = base.get(rid) or {"id": rid, "name": "Rider", "category": "", "is_bot": False, "country": None,
                                  "kit": None, "wkg": 0.0, "start_offset_s": 0.0}
            r = {**empty, "wkg": f.get("wkg") or 0.0, **f, **rows.get(rid, {})}
            if rid == self.me and my_distance is not None and r["state"] == "racing":
                r["distance"] = round(my_distance, 1)     # our own position is the freshest
            r["color"] = colours.get(r["category"], "#888888")
            r["me"] = rid == self.me
            out.append(r)
        out.sort(key=lambda r: (r["pos"] or 10 ** 9, r.get("start_offset_s") or 0.0, r["name"]))
        return out

    def view(self, my_distance: Optional[float] = None) -> Optional[dict]:
        """RaceView (docs/racing.md) for the browser, or None when not in an event."""
        feed, ev, joined = self.feed, self.event, self.joined
        if feed is None or ev is None or joined is None:
            return None
        now = time.time()
        riders = self._riders(my_distance)
        ids = {r["id"] for r in riders}
        follow = self.follow if self.follow in ids else self.me
        if follow is None and riders:
            follow = riders[0]["id"]
        sub = next((r for r in riders if r["id"] == follow), None)
        subject = sub["distance"] if sub else (my_distance or 0.0)
        for r in riders:
            r["gap_m"] = round(r["distance"] - subject, 1)
        start = self.my_start_local() if joined["role"] == "rider" else None
        if start is None:
            start = ev["start_at"] - feed.offset
        tick = feed.tick
        if tick is not None and feed.phase == "racing":
            t = tick["t"] + min(EXTRAPOLATE_MAX_S, now - feed.tick_at)
        else:
            t = now + feed.offset - ev["start_at"]
        names = {r["id"]: r["name"] for r in riders}
        messages = [{"rider_id": rid, "name": names.get(rid, "Rider"), "preset": pr, "text": PRESETS[pr],
                     "age_s": round(now - at, 1)} for at, rid, pr in feed.said if now - at < SAY_SHOW_S]
        return {"event": {k: v for k, v in ev.items() if k != "entrants"}, "role": joined["role"],
                "messages": messages, "presets": PRESETS,
                "phase": "finished" if feed.results is not None else feed.phase,
                "status": feed.status, "error": feed.error, "t": round(t, 1),
                "server_now": round(now + feed.offset, 3), "countdown_s": round(start - now, 1),
                "me": self.me, "follow": follow, "subject_distance": round(subject, 1),
                "riders": riders, "results": feed.results}

    def set_follow(self, rider_id: Optional[str]) -> None:
        self.follow = rider_id if rider_id is None or PROFILE_ID.match(str(rider_id)) else None

    def summary_block(self, results: Optional[dict] = None) -> Optional[dict]:
        """The activity summary's "race" block: from ``results`` (or the feed's) when the
        race is over, else from the last tick. None when not riding an event."""
        ev, me = self.event, self.me
        if ev is None or me is None:
            return None
        block = {"event_id": ev["id"], "event_name": ev["name"], "format": ev["format"],
                 "category": (self.joined or {}).get("category"), "pos": None, "cat_pos": None, "of": 0,
                 "time_s": None, "points": 0, "kom": 0, "server": self.client.url or "local"}
        results = results if results is not None else (self.feed.results if self.feed else None)
        return result_block(block, results, me) if results else tick_block(block, self.feed, me)


def tick_block(block: dict, feed: Optional[RaceFeed], me: str) -> dict:
    rows = feed.tick["riders"] if feed is not None and feed.tick else []
    row = next((r for r in rows if r["id"] == me), None)
    if row:
        block.update(pos=row["pos"], cat_pos=row["cat_pos"], of=len(rows), time_s=row["time_s"],
                     points=row["points"], kom=row["kom"])
    return block


def result_block(block: dict, results: dict, me: str) -> dict:
    overall = results.get("overall") if isinstance(results.get("overall"), list) else []
    row = next((r for r in overall if isinstance(r, dict) and r.get("id") == me), None)
    if row:     # typed again: this block is saved with the activity and shown later
        cat = str(row.get("category") or "")
        block.update({k: _int(row.get(k)) for k in ("pos", "cat_pos", "points", "kom")},
                     time_s=_n(row.get("time_s"), 0, 1e6, 2, None),
                     category=cat if CATEGORY_ID.match(cat) else block["category"], of=len(overall))
    return block


def make_client(settings: Any, hub_factory: Callable[[], RaceHub]) -> RaceClient:
    """RemoteRaceClient(settings.race_server_url, settings.race_create_key) when the URL is
    set, else LocalRaceClient(hub_factory()) (the factory makes / returns the in-process hub)."""
    url = (getattr(settings, "race_server_url", "") or "").strip()
    if url:
        return RemoteRaceClient(url, getattr(settings, "race_create_key", "") or "")
    return LocalRaceClient(hub_factory())
