"""The race server: the one place a competition lives.

Owned by the HUB builder (docs/racing.md, "Hub"). A RaceHub owns the clock, the event
calendar (EventStore), sign-ups, the authoritative race (one engine.RaceEngine per live
event) and the results. It runs either

- centrally: ``simbici race-server`` (run_race_server) serves ``RaceHub.app()`` over HTTP
  and websockets to every rider's simbici and to spectators, like ``simbici relay``; or
- in-process: the local simbici creates a RaceHub and calls its methods directly
  (client.LocalRaceClient), so one rider can race bots with no network.

Both use the same methods below; the HTTP handlers only translate them (RaceError ->
``{"error": message}`` with its status). Everything from the network is validated
(events.Event.create/update, profiles.clean_profile, protocol.clean_*).

Choices where the contract left room:

- Events not yet finished or cancelled are kept in memory (``_pending``) for the scheduler;
  every change is written through to the EventStore at once, so the files are the truth.
- In the waiting room the hub builds a *preview* engine (not ticked) over the entrants and
  bots: its ``field()`` gives the start offsets (time-trial slots) before the gun, and its
  ``rows()`` the waiting rows of the "tick" messages. ``welcome.start_offset_s`` comes
  from it too (provisional until the gun's "field").
- A race that was live when the hub stopped cannot be resumed (engines live in memory):
  on start-up such events are cancelled with cancel_reason "interrupted". Events never
  started and more than LATE_START_S past their start are cancelled "missed" by the
  scheduler (at start-up and whenever the hub was asleep that long).
- The hub's ``phase`` is "finished" for any finished event, also after its engine is gone.
- A subscriber's ``send`` that raises (or, for the websocket, falls 200 messages behind) is
  dropped. Async sends are run as tasks in order (they need a running event loop).
- One live connection per rider and event: a new rider subscription replaces the older one
  (its websocket is closed with WS_REPLACED), and a rider's states are rate-limited per
  rider (MIN_STATE_GAP_S), not per socket.
- Who is who (``signup``, ``create_event``): the in-process hub trusts its own simbici.
  Over HTTP the rider id never comes from the body: the hub's Authenticator (auth.py)
  turns the request's bearer credential into an Identity (a server-issued rider key, or
  a simbici accounts app token). A sign-up with no credential on a rider-key server
  registers a new rider and answers with their key. An id the ProfileStore has (a
  database profile) can still be used with the store's optional ``verify(profile_id,
  credential)``, and ids bound to a credential by older servers keep working with it.
- Access, limits and abuse (policy.py, docs/racing.md "Access, limits and abuse"): public
  calendar events only from organisers (``Policy.organisers`` or the create key); private
  rides from any identified rider, joined with an invite code; caps on bots, live races
  and how far ahead; text rules on names and titles; preset messages only; plausibility
  checks that flag results "under review"; a no-show cooldown; event and server bans;
  hidden events; per-address slowdown after failed requests.
- Same road for everyone (docs/racing.md, "Same road for everyone"): routes are stored by
  their route.route_fingerprint (RouteBlobs, ``<data>/routes/sha256``), never by id, so two
  creators' different routes with one id can't be mixed up: an uploaded route is always
  the one an event uses, even when another event has a route with that id. The event keeps
  ``route_hash``; a rider's hello must carry the same hash (else WS_ROUTE_MISMATCH). A hello
  with none (simbici before fingerprints) is let in and logged with the hello's simbici
  version, unless the server runs with ``require_route_hash`` (``--require-route-hash``).
  Events from before fingerprints (no ``route_hash``) still use ``<data>/routes/<id>.json``,
  unchecked. Stored routes no event refers to (a deleted event, a road replaced before the
  start) are swept every ROUTE_SWEEP_EVERY_S once their file is older than
  ``Policy.route_keep_days`` (``sweep_routes``); the by-id files are never swept.
"""
from __future__ import annotations

import asyncio
import collections
import hmac
import inspect
import json
import logging
import math
import re
import secrets
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Union

from ..group import clean_route
from ..i18n import language_middleware
from ..route import ROUTE_HASH, Route, RouteBlobs, RouteStore, out_and_back, route_fingerprint
from .. import names, netguard
from . import protocol as P
from .auth import AuthUnavailable, Identity, RiderKeyAuth, bearer
from .events import ROUTE_ID, STATUSES, Entrant, Event, EventError, EventStore, check_token
from .policy import PRESETS, Moderation, NoShows, Plausibility, Policy, ProfileChanges, Reviews, TextRules
from .profiles import PROFILE_ID, ProfileStore, clean_profile

log = logging.getLogger(__name__)

Send = Callable[[dict], Union[None, Awaitable[None]]]   # a subscriber: called with each message dict

KEEP_FINISHED_S = 600.0      # a finished race's engine (live() / late subscribers) is kept this long
HELLO_TIMEOUT_S = 10.0
WS_MAX_MSG = 64 * 1024
WS_QUEUE = 200               # messages a slow websocket may fall behind before it is dropped
MIN_STATE_GAP_S = 0.09       # state messages faster than ~10/s from one socket are dropped
BOT_PREFIX = "bot-"          # = bots.BOT_PREFIX; riders may not use it (kept here: bots is ENGINE's)
RATE_BOOK_MAX = 10_000       # addresses remembered per rate limit before old ones are swept
INVITE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"    # no 0/O, 1/I/L: read out loud and typed
INVITE_LEN = 8
STRIKE_WINDOW_S = 600.0      # failed requests from an address are remembered this long ...
SLOW_AFTER = 10              # ... more than this many slow its requests down ...
BLOCK_AFTER = 60             # ... and this many refuses them (429) until they age out
ROUTE_SWEEP_EVERY_S = 3600.0 # unused stored routes are looked for this often
SIGN_IN_CHECKS_PER_MIN = 30  # accounts servers: rider hellos' sign-ins checked per address a minute
SIGN_IN_SHAPE = re.compile(r"^[A-Za-z0-9_.~+/=-]{16,256}$")    # what a bearer credential looks like


class RaceError(Exception):
    """An API error: HTTP ``status`` and a message fit to show the user (in English). ``code``
    and ``params``, when given, let the browser show it in the rider's language
    (``errors.<code>`` in simbici/web/locales, see simbici/i18n.py)."""

    def __init__(self, status: int, message: str, code: str = "", **params):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.params = params


def _engine_factory(event, route, entrants, seed):
    from .engine import RaceEngine
    return RaceEngine(event, route, entrants, seed)


def _field_factory(event, roster, seed):
    from .bots import make_field
    return make_field(event, roster, seed)


def _apply_review(res: dict, rid: str, decision: str) -> None:
    """Change stored results after a review: the rider's rows lose ``under_review`` and the
    results' ``review`` entry; disqualified, their rows say ``disqualified`` (state "dnf"
    for older simbicis), go to the end, and the positions and points lists close up."""
    review = res.get("review")
    if isinstance(review, dict):
        review.pop(rid, None)
    tables = [res.get("overall")] + list((res.get("by_category") or {}).values())
    for rows in tables:
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict) and row.get("id") == rid:
                row["under_review"] = False
                if decision == "disqualify":
                    row.update(disqualified=True, state="dnf", time_s=None, gap_s=None, points=0, kom=0)
        if decision == "disqualify":
            rows.sort(key=lambda r: bool(isinstance(r, dict) and r.get("disqualified")))
            key = "pos" if rows is res.get("overall") else "cat_pos"
            for i, row in enumerate(rows):
                if isinstance(row, dict):
                    row[key] = i + 1
    if decision == "disqualify":
        # gaps: each category's finishers to its (new) winner
        cat_rows: dict = {}
        for rows in (res.get("by_category") or {}).values():
            rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
            times = [r["time_s"] for r in rows if r.get("state") == "finished" and not r.get("disqualified")
                     and isinstance(r.get("time_s"), (int, float))]
            win = min(times) if times else None
            for row in rows:
                if (win is not None and row.get("state") == "finished" and not row.get("disqualified")
                        and isinstance(row.get("time_s"), (int, float))):
                    row["gap_s"] = round(row["time_s"] - win, 1)
                cat_rows[row.get("id")] = row
        if isinstance(res.get("overall"), list):          # the category tables share pos with overall ...
            pos = {r.get("id"): r.get("pos") for r in res["overall"] if isinstance(r, dict)}
            for rows in (res.get("by_category") or {}).values():
                for row in rows if isinstance(rows, list) else []:
                    if isinstance(row, dict) and row.get("id") in pos:
                        row["pos"] = pos[row["id"]]
            for row in res["overall"]:                   # ... and overall their cat_pos and gap_s
                c = cat_rows.get(row.get("id")) if isinstance(row, dict) else None
                if c is not None:
                    row["cat_pos"], row["gap_s"] = c.get("cat_pos"), c.get("gap_s")
        for table in ("points", "kom"):
            for cat, rows in (res.get(table) or {}).items():
                if isinstance(rows, list):
                    kept = [r for r in rows if not (isinstance(r, dict) and r.get("id") == rid)]
                    for i, r in enumerate(kept):
                        if isinstance(r, dict):
                            r["pos"] = i + 1
                    res[table][cat] = kept
        for tp in res.get("timing_points") or []:
            if isinstance(tp, dict) and isinstance(tp.get("crossings"), list):
                tp["crossings"] = [c for c in tp["crossings"] if not (isinstance(c, dict) and c.get("id") == rid)]


class _Sub:
    __slots__ = ("send", "rider_id", "on_replaced", "route_hash", "on_route_changed", "credential", "on_refused")

    def __init__(self, send: Send, rider_id: Optional[str], on_replaced: Optional[Callable[[], None]] = None,
                 route_hash: Optional[str] = None, on_route_changed: Optional[Callable[[], None]] = None,
                 credential: str = "", on_refused: Optional[Callable[[], None]] = None):
        self.send, self.rider_id, self.on_replaced = send, rider_id, on_replaced
        self.route_hash, self.on_route_changed = route_hash, on_route_changed
        self.credential, self.on_refused = credential, on_refused   # the hello's sign-in (accounts), re-checked at the gun

    def notify(self, hook: str) -> None:
        """Call on_replaced / on_route_changed / on_refused (it closes the rider's socket), if
        there is one. A failure is logged and goes no further: the others still get theirs."""
        call = getattr(self, hook)
        if call is None:
            return
        who = self.rider_id or "(spectator)"

        def closed(task) -> None:
            if not task.cancelled() and task.exception() is not None:
                log.error("%s failed for rider %s", hook, who, exc_info=task.exception())
        try:
            r = call()
            if isinstance(r, asyncio.Future):       # the socket closes in a task of its own
                r.add_done_callback(closed)
        except Exception:
            log.exception("%s failed for rider %s", hook, who)


ROUTE_MISMATCH = "Your copy of the route differs from the race's; re-join to download it"


class _Live:
    """An event the scheduler is running: its waiting room, then its race."""

    def __init__(self, event: Event):
        self.event = event
        self.bots: list = []                 # bot Entrants (bots.make_field)
        self.preview = None                  # an engine before the gun (offsets, waiting rows)
        self.engine = None                   # the race, from the gun
        self.last: float = 0.0               # clock of the last engine tick
        self.next_broadcast: float = 0.0
        self.finished_at: Optional[float] = None
        self.recheck: Optional[asyncio.Task] = None   # the sign-ins checked again at the gun


class RaceHub:
    MAX_UPCOMING = 500          # upcoming events on one server
    CREATES_PER_HOUR = 20       # per address (HTTP only)
    SIGNUPS_PER_HOUR = 120      # per address (HTTP only) ...
    SIGNUPS_PER_EVENT = 20      # ... and per address and event
    SOCKETS_PER_ADDRESS = 32
    MAX_SPECTATORS = 2000       # per event; an entrant always gets in (one socket each)

    # what builds the race and the bots (tests swap these for fakes)
    engine_factory = staticmethod(_engine_factory)
    field_factory = staticmethod(_field_factory)

    def __init__(self, data_dir: Path, profiles: ProfileStore, *, clock: Callable[[], float] = time.time,
                 create_key: str = "", trust_proxy: bool = False, name: str = "simbici race server",
                 auth: Any = None, policy: Optional[Policy] = None, accounts_url: str = "",
                 require_route_hash: bool = False):
        """``data_dir``/events (EventStore) and ``data_dir``/routes (route.RouteStore) are
        created. ``profiles`` supplies stored profiles (authoritative over what a rider sends)
        and bot rosters. ``clock`` is wall time (tests pass a fake). ``create_key``: when set,
        it lets its holder add public calendar events (CREATE_HEADER / create_event(key=...)).
        ``auth``: an auth.RiderKeyAuth (default) or auth.AccountsAuth (``accounts_url`` is
        then advertised in info()). ``policy``: the limits (policy.Policy defaults).
        ``require_route_hash``: refuse a rider's hello without a route fingerprint (older
        simbicis) on an event that has one."""
        self.dir = Path(data_dir)
        (self.dir / "routes").mkdir(parents=True, exist_ok=True)
        self.store = EventStore(self.dir / "events")
        self.routes = RouteStore(self.dir / "routes")              # old events' routes, by id
        self.route_blobs = RouteBlobs(self.dir / "routes" / "sha256")   # routes by fingerprint
        self.profiles = profiles
        self.clock = clock
        self.create_key = create_key or ""
        self.trust_proxy = trust_proxy
        self.name = name
        self.auth = auth if auth is not None else RiderKeyAuth(self.dir, clock)
        self.accounts_url = accounts_url.rstrip("/")
        self.require_route_hash = require_route_hash
        self.policy = policy or Policy()
        self.text = TextRules.from_file(self.policy.banned_words_file or None)
        self.moderation = Moderation(self.dir, clock)
        self.noshows = NoShows(self.dir / "noshows.json", self.policy)
        self.changes = ProfileChanges(self.dir / "profile_changes.json", self.policy)
        self.reviews = Reviews(self.dir / "reviews.json")
        self.admin = None                    # admin.RaceAdmin, when the server has admin pages
        self._pending: dict = {}             # id -> Event, not finished / cancelled
        self._live: dict = {}                # id -> _Live
        self._subs: dict = {}                # id -> [_Sub]
        self._task: Optional[asyncio.Task] = None
        self._sockets: set = set()
        self._per_ip: dict = {}
        self._creates: dict = {}             # address -> deque of create times
        self._private: dict = {}             # address -> deque of private rides created (a day)
        self._signups: dict = {}             # address (and address|event) -> deque of sign-up times
        self._riders_made: dict = {}         # address -> deque of rider keys issued (a day)
        self._invites: dict = {}             # address -> deque of invite look-ups
        self._strikes: dict = {}             # address -> deque of failed requests
        self._sign_in_checks: dict = {}      # address -> deque of rider hellos' sign-in checks
        self._state_at: dict = {}            # (event, rider) -> clock of the last state taken
        self._said: dict = {}                # (event, rider) -> clock of their last preset message
        self._plaus: dict = {}               # event -> {rider: policy.Plausibility}
        self._next_sweep = 0.0               # clock of the next sweep_routes
        now = self.clock()
        for ev in self.store.list(now=now):
            if ev.cancelled or ev.finished_at is not None:
                continue
            try:
                ev = self.store.get(ev.id)          # our own copy: list() gives shared, read-only ones
            except KeyError:
                continue
            if ev.started_at is not None:     # was racing when the hub stopped: can't resume
                if ev.status(now) == "live":
                    self._cancel(ev, "interrupted")
                continue
            if ev.status(now) in ("upcoming", "live"):
                self._pending[ev.id] = ev

    # ---- lifecycle ----------------------------------------------------------------------
    async def start(self) -> None:
        """Start the scheduler task: every TICK_S, for each event: open its waiting room
        (make_field bots, broadcast "field"), start its RaceEngine at start_at (set
        event.started_at, persist), tick live engines, broadcast "tick" every BROADCAST_S,
        and when an engine is done save results, set finished_at, broadcast "results".
        On start-up, events whose start passed by more than LATE_START_S without a race are
        cancelled (cancel_reason "missed")."""
        if self._task is None:
            await self.run_once()
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(P.TICK_S)
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("race scheduler")

    async def run_once(self) -> None:
        """One scheduler step at ``self.clock()`` (the background task calls it every
        TICK_S; tests call it directly with a fake clock). Engines are ticked by the clock
        time since the previous step, at most 1 s per tick (several ticks if more passed)."""
        now = self.clock()
        for ev in list(self._pending.values()):
            try:
                self._step(ev, now)
            except Exception:
                log.exception("race %s", ev.id)
        for eid, L in list(self._live.items()):
            if L.finished_at is not None and now - L.finished_at > KEEP_FINISHED_S:
                del self._live[eid]
        if now >= self._next_sweep:
            self._next_sweep = now + ROUTE_SWEEP_EVERY_S
            try:
                self.sweep_routes(now)
            except Exception:
                log.exception("route sweep")

    def sweep_routes(self, now: Optional[float] = None) -> list:
        """Delete stored routes (``<data>/routes/sha256``) that no event refers to (any status:
        results stay with their event) and whose file is older than Policy.route_keep_days.
        The age keeps a route just uploaded for an event being created. Returns the
        fingerprints deleted."""
        days = self.policy.route_keep_days
        if not days or days <= 0 or not self.route_blobs.dir.is_dir():
            return []
        now = self.clock() if now is None else now
        used = {ev.route_hash for ev in self.store.list(now=now) if ev.route_hash}
        used |= {ev.route_hash for ev in self._pending.values() if ev.route_hash}
        gone = []
        for p in self.route_blobs.dir.glob("*.json"):
            fp = "sha256:" + p.stem
            try:
                if fp in used or now - p.stat().st_mtime < days * 86400.0:
                    continue
                p.unlink()
            except OSError:
                continue
            gone.append(fp)
        if gone:
            log.info("deleted %d stored route(s) no event uses (older than %g days)", len(gone), days)
        return gone

    def _step(self, ev: Event, now: float) -> None:
        L = self._live.get(ev.id)
        if L is not None and L.engine is not None:
            self._tick(L, now)
            return
        if ev.started_at is None and now >= ev.start_at:
            if now - ev.start_at > P.LATE_START_S:
                self._cancel(ev, "missed")
                return
            self._gun(ev, now)
            return
        if ev.waiting_open(now):
            if L is None:
                L = self._live[ev.id] = _Live(ev)
                self._refresh_field(L)
                L.next_broadcast = now
            if now >= L.next_broadcast:
                L.next_broadcast = now + P.BROADCAST_S
                self._broadcast(ev.id, self._tick_msg(L, now))
        elif L is not None:                   # the start moved later: close the waiting room
            del self._live[ev.id]

    def _gun(self, ev: Event, now: float) -> None:
        """start_at reached: build the race and tick it up to now."""
        try:
            route = self._route(ev)
        except KeyError:
            self._cancel(ev, "route missing")
            return
        L = self._live.get(ev.id) or _Live(ev)
        self._live[ev.id] = L
        L.bots = self._bots(ev)
        real = [e for e in ev.entrants if not e.is_bot]
        L.engine = self.engine_factory(ev, route, real + L.bots, int(ev.id, 16))
        if hasattr(L.engine, "speed_power_ratio"):          # the power check, per this server's policy
            L.engine.speed_power_ratio = max(0.0, float(self.policy.speed_power_ratio))
            L.engine.speed_power_clamp = self.policy.speed_power_action == "clamp"
        L.preview = None
        L.last = ev.start_at
        ev.started_at = round(now, 3)
        self.store.update(ev)
        log.info("race %s (%s) started: %d riders, %d bots", ev.id, ev.name, len(real), len(L.bots))
        self._broadcast(ev.id, {"type": "field", "riders": L.engine.field()})
        L.next_broadcast = now
        self._tick(L, now)
        if self.auth.kind == "accounts" and any(s.credential for s in self._subs.get(ev.id, ())):
            try:
                L.recheck = asyncio.get_running_loop().create_task(self._recheck_riders(ev.id))
            except RuntimeError:          # no event loop (a test stepping the hub by hand)
                pass

    async def _recheck_riders(self, eid: str) -> list:
        """At the gun, on an accounts server: ask the accounts service again (not its cache)
        about every connected rider's sign-in. A disabled (or signed out) account, or one
        that is banned now, is withdrawn (DNF) and dropped. A rider who connected again while
        the service answered races on (the new hello was checked afresh); one who left is
        still withdrawn. The check stops if the race ends (cancelled, finished, server
        closed) meanwhile.
        Returns the riders refused; when the service can't be asked they race on (logged)."""
        refused = []
        for s in [x for x in self._subs.get(eid, ()) if x.rider_id and x.credential]:
            try:
                ident = await self.identify({"auth": s.credential}, fresh=True)
                ok = ident is not None and ident.id == s.rider_id
            except RaceError as e:
                ok = None if e.status == 503 else False
            L = self._live.get(eid)
            if L is None or L.engine is None or L.finished_at is not None:
                break               # cancelled, finished or the server closed meanwhile: nothing to refuse
            if ok is None:
                log.warning("race %s: rider %s not checked again at the start (accounts service unavailable)",
                            eid, s.rider_id)
                continue
            if ok:
                continue
            subs = self._subs.get(eid, ())
            if any(x is not s and x.rider_id == s.rider_id for x in subs):
                continue            # connected again meanwhile: that hello was checked afresh
            refused.append(s.rider_id)
            log.info("race %s: rider %s withdrawn at the start: the account is no longer active", eid, s.rider_id)
            try:
                self._withdraw(self._event(eid, hidden_ok=True), s.rider_id)
            except RaceError:
                pass
            if s in subs:           # still connected (not dropped or removed meanwhile): tell them
                self._deliver(eid, s, {"type": "error", "message": "your account can't race on this server"})
                self._drop(eid, s)
                s.notify("on_refused")
        return refused

    def _tick(self, L: _Live, now: float) -> None:
        eng, ev = L.engine, L.event
        left = now - L.last
        while left > 1e-9 and not eng.done:
            dt = min(1.0, left)
            eng.tick(dt)
            left -= dt
        L.last = now
        if eng.done:
            self._finish(L, now)
        elif now >= L.next_broadcast:
            L.next_broadcast = now + P.BROADCAST_S
            self._broadcast(ev.id, self._tick_msg(L, now))

    def _finish(self, L: _Live, now: float) -> None:
        ev = L.event
        res = L.engine.results()
        res["finished_at"], res["provisional"] = round(now, 3), False
        res["route_hash"] = ev.route_hash          # the road these times were ridden on ("" = unchecked)
        implausible = getattr(L.engine, "implausible", None)
        if callable(implausible):                   # the engine's power check joins the other flags
            book = self._plaus.setdefault(ev.id, {})
            for rid, evidence in implausible().items():
                e = ev.entrant(rid)
                if e is None or e.is_bot:
                    continue
                p = book.get(rid) or book.setdefault(rid, Plausibility(e.weight_kg, self.policy, P.MAX_SPEED_KMH))
                p.reasons.add("speed_power")
                p.speed_power = evidence
        self._review(ev, res)
        real = {e.id for e in ev.entrants if not e.is_bot}
        for row in res.get("overall") or []:          # signed up, never started: a no-show
            if isinstance(row, dict) and row.get("id") in real and row.get("state") == "dns":
                self.noshows.record(row["id"], now)
        self.store.save_results(ev.id, res)
        ev.finished_at = round(now, 3)
        self.store.update(ev)
        self._pending.pop(ev.id, None)
        L.finished_at = now
        self._forget_states(ev.id)
        log.info("race %s (%s) finished", ev.id, ev.name)
        self._broadcast(ev.id, self._tick_msg(L, now))
        self._broadcast(ev.id, {"type": "results", "results": res})

    async def close(self) -> None:
        """Stop the scheduler, close every socket. Live races are abandoned (not saved)."""
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None
        for ws in list(self._sockets):
            try:
                await ws.close(code=1001, message=b"server shutting down")
            except Exception:
                pass
        self._sockets.clear()
        self._subs.clear()
        self._live = {k: L for k, L in self._live.items() if L.finished_at is not None}

    # ---- helpers ------------------------------------------------------------------------
    def _review(self, ev: Event, res: dict) -> None:
        """Mark results of riders whose reports looked implausible "under review" (kept, not
        deleted: a person looks at them). Every row gets ``under_review``; the results get
        ``review``: {rider id: [reasons]} (policy.Plausibility)."""
        plaus = {rid: p for rid, p in self._plaus.pop(ev.id, {}).items() if p.reasons}
        flagged = {rid: sorted(p.reasons) for rid, p in plaus.items()}
        res["review"] = flagged
        rows = list(res.get("overall") or [])
        for cat_rows in (res.get("by_category") or {}).values():
            rows += list(cat_rows or [])
        for row in rows:
            if isinstance(row, dict):
                row["under_review"] = row.get("id") in flagged
        if flagged:
            log.warning("race %s: results under review for %s", ev.id, flagged)
            self.moderation.log("review", event_id=ev.id, riders=flagged)
            now = self.clock()
            for rid, p in plaus.items():          # for the admin pages: what the flag rests on
                e = ev.entrant(rid)
                self.reviews.add(ev.id, rid, name=e.name if e else rid, event_name=ev.name, reasons=flagged[rid],
                                 evidence=p.evidence(), at=round(now, 1))

    def _event(self, eid: str, hidden_ok: bool = False) -> Event:
        """An event by id (404 unknown, and hidden ones unless ``hidden_ok``)."""
        if not P.EVENT_ID.match(str(eid or "")):
            raise RaceError(404, "no such event", "race_no_event")
        ev = self._pending.get(eid)
        if ev is None:
            try:
                ev = self.store.get(eid)
            except KeyError:
                raise RaceError(404, "no such event", "race_no_event") from None
        if not hidden_ok and self.moderation.hidden(ev.id):
            raise RaceError(404, "no such event", "race_no_event")
        return ev

    def _route_data(self, rid: str) -> dict:
        if not ROUTE_ID.match(str(rid or "")):
            raise KeyError(rid)
        try:
            return self.routes.get(rid)
        except (OSError, ValueError) as e:
            raise KeyError(rid) from e

    def _event_route(self, ev: Event) -> dict:
        """The stored route an event is ridden on: the copy with its route_hash (checked
        again on reading), or for an event from before fingerprints the route by id. KeyError."""
        if ev.route_hash:
            try:
                return self.route_blobs.get(ev.route_hash)
            except KeyError:
                log.warning("event %s: no stored route with %s (missing or damaged)", ev.id, ev.route_hash)
                raise
        log.info("event %s has no route_hash: route %s by id, not checked", ev.id, ev.route_id)
        return self._route_data(ev.route_id)

    def _route(self, ev: Event) -> Route:
        data = self._event_route(ev)
        return Route(out_and_back(data) if ev.out_and_back else data)

    def _known_route(self, rid: str) -> dict:
        """A route named only by id (no upload): the newest coming event's copy of route
        ``rid``, else an old by-id file. KeyError."""
        for ev in sorted(self._pending.values(), key=lambda e: e.created_at, reverse=True):
            if ev.route_id == rid and ev.route_hash:
                try:
                    return self.route_blobs.get(ev.route_hash)
                except KeyError:
                    continue
        return self._route_data(rid)

    @staticmethod
    def _check_route(route: Any, rid: str) -> dict:
        data = clean_route(route)
        if data is None or data["id"] != rid:
            raise RaceError(400, "the route is not valid (or not the one route_id names)", "race_route_invalid")
        try:
            route_fingerprint(data)
        except (KeyError, ValueError, TypeError, IndexError):
            raise RaceError(400, "the route is not valid", "race_route_invalid") from None
        return data

    def _route_changed(self, ev: Event) -> None:
        """The event's route_hash changed (before the start): riders connected with the old
        road are told and dropped (WS_ROUTE_MISMATCH); they re-join to download the new one."""
        for s in [x for x in self._subs.get(ev.id, ()) if x.rider_id and x.route_hash and x.route_hash != ev.route_hash]:
            self._deliver(ev.id, s, {"type": "error", "message": ROUTE_MISMATCH})
            self._drop(ev.id, s)
            s.notify("on_route_changed")

    @staticmethod
    def _allow(book: dict, key: str, limit: int, window: float = 3600.0, record: bool = True) -> bool:
        """A sliding-window rate limit: False when ``key`` had ``limit`` hits in ``window``
        seconds, else (with record) count this one. Empty keys are forgotten and the book is
        swept when it grows, so it stays small whoever calls."""
        now = time.monotonic()
        recent = book.get(key)
        if recent is not None:
            while recent and now - recent[0] > window:
                recent.popleft()
            if not recent:
                del book[key]
                recent = None
        if recent is not None and len(recent) >= limit:
            return False
        if record:
            if recent is None:
                if len(book) >= RATE_BOOK_MAX:
                    for k in [k for k, q in book.items() if not q or now - q[-1] > window]:
                        del book[k]
                    if len(book) >= RATE_BOOK_MAX:      # still full: forget the oldest
                        for k in sorted(book, key=lambda k: book[k][-1])[:len(book) // 2]:
                            del book[k]
                recent = book[key] = collections.deque()
            recent.append(now)
        return True

    # ---- who is who ----------------------------------------------------------------------
    async def identify(self, request_or_hello: Any, fresh: bool = False) -> Optional[Identity]:
        """The Identity the request's bearer credential proves, None when it carries none.
        RaceError 401 for a credential that is not valid here, 503 when the accounts service
        can't be asked, 403 for a banned rider. ``fresh``: not from the accounts cache."""
        if not bearer(request_or_hello):
            return None
        try:
            ident = await (self.auth.authenticate(request_or_hello, fresh=True) if fresh   # not every
                           else self.auth.authenticate(request_or_hello))               # authenticator caches
        except AuthUnavailable as e:
            raise RaceError(503, f"this race server can't check sign-ins right now ({e})") from None
        if ident is None:
            if self.auth.kind == "accounts":
                raise RaceError(401, "your sign-in is not valid on this race server: sign in again", "race_sign_in_again")
            raise RaceError(401, "this race server does not know your rider key", "race_unknown_key")
        if self.moderation.rider_banned(ident.id):
            raise RaceError(403, "you are banned from this race server", "race_banned")
        return ident

    def register_rider(self) -> dict:
        """A new rider on a rider-key server: {"rider_id", "rider_key"} (the key is shown
        once). 404 on a server that uses simbici accounts."""
        if not isinstance(self.auth, RiderKeyAuth):
            raise RaceError(404, "this race server uses simbici accounts: sign in instead", "race_use_accounts")
        try:
            ident, key = self.auth.register()
        except OverflowError:
            raise RaceError(503, "this race server has too many riders: ask its operator", "race_full") from None
        return {"rider_id": ident.id, "rider_key": key}

    def me(self, identity: Optional[Identity]) -> dict:
        """{"id", "name", "organiser"} for the caller (401 without an identity)."""
        if identity is None:
            raise RaceError(401, "sign in (or sign up for a race) first", "race_sign_in_first")
        return {"id": identity.id, "name": identity.name, "organiser": self._organiser(identity)}

    def _organiser(self, identity: Optional[Identity]) -> bool:
        return identity is not None and (identity.id in self.policy.organisers
                                         or identity.id in self.moderation.organisers())

    def _key_ok(self, key: str) -> bool:
        return bool(self.create_key) and hmac.compare_digest(str(key or "").encode(), self.create_key.encode())

    def _text(self, value: Any, kind: str, what: str) -> None:
        problem = self.text.problem(str(value or ""), kind)
        if problem:
            raise RaceError(400, f"{what}: {problem}")

    def _verified(self, rid: str, credential: Any) -> bool:
        """The ProfileStore's optional verify hook accepts this credential for its profile."""
        verify = getattr(self.profiles, "verify", None)
        if not callable(verify) or not credential:
            return False
        try:
            return verify(rid, str(credential)) is True
        except Exception:
            log.exception("profile store verify")
            return False

    def _bots(self, ev: Event) -> list:
        taken = {e.id for e in ev.entrants}
        roster = [p for p in self.profiles.list(is_bot=True) if p.id not in taken]
        return [b for b in self.field_factory(ev, roster, int(ev.id, 16)) if b.id not in taken]

    def _refresh_field(self, L: _Live) -> None:
        """Rebuild the waiting room's bots and preview, and send everyone the field."""
        ev = L.event
        if L.engine is None:
            L.bots = self._bots(ev)
            try:
                real = [e for e in ev.entrants if not e.is_bot]
                L.preview = self.engine_factory(ev, self._route(ev), real + L.bots, int(ev.id, 16))
            except Exception as e:     # no route / engine trouble: field without offsets
                log.warning("race %s: no preview (%s)", ev.id, e)
                L.preview = None
        self._broadcast(ev.id, {"type": "field", "riders": self._field(L)})

    def _field(self, L: Optional[_Live], ev: Optional[Event] = None) -> list:
        eng = L and (L.engine or L.preview)
        if eng is not None:
            return eng.field()
        ev = L.event if L else ev
        out = []
        for e in [e for e in ev.entrants if not e.is_bot] + (L.bots if L else []):
            cat = ev.category(e.category)
            out.append({"id": e.id, "name": e.name, "category": e.category, "is_bot": e.is_bot,
                        "country": e.country, "kit": e.kit, "wkg": round(e.wkg, 1),
                        "start_offset_s": float(cat.start_offset_s) if cat else 0.0})
        return out

    def _rows(self, L: _Live) -> list:
        eng = L.engine or L.preview
        if eng is not None:
            return eng.rows()
        rows, n = [], collections.Counter()
        for i, f in enumerate(sorted(self._field(L), key=lambda f: f["start_offset_s"])):
            n[f["category"]] += 1
            rows.append({"id": f["id"], "state": "waiting", "distance": 0.0, "speed_kmh": 0.0, "power": 0,
                         "wkg": 0.0, "lap": 1, "pos": i + 1, "cat_pos": n[f["category"]], "time_s": None,
                         "gap_s": None, "points": 0, "kom": 0, "draft": 0})
        return rows

    def _phase(self, ev: Event) -> Optional[str]:
        if ev.finished_at is not None:
            return "finished"
        L = self._live.get(ev.id)
        if L is None or ev.cancelled:
            return None
        if L.engine is not None:
            return "finished" if L.finished_at is not None else "racing"
        return "waiting"

    def _race_t(self, L: _Live, now: float) -> float:
        return round(L.engine.t if L.engine is not None else now - L.event.start_at, 2)

    def _tick_msg(self, L: _Live, now: float) -> dict:
        return {"type": "tick", "phase": self._phase(L.event) or "waiting", "t": self._race_t(L, now),
                "server_now": round(now, 3), "riders": self._rows(L)}

    def _summary(self, ev: Event, now: float) -> dict:
        d = ev.to_dict(now, entrants=False)
        d["phase"] = self._phase(ev)
        return d

    def _cancel(self, ev: Event, reason: str) -> None:
        ev.cancelled, ev.cancel_reason = True, reason
        self.store.update(ev)
        self._pending.pop(ev.id, None)
        self._live.pop(ev.id, None)
        self._plaus.pop(ev.id, None)
        self._forget_states(ev.id)
        log.info("race %s (%s) cancelled: %s", ev.id, ev.name, reason)
        self._broadcast(ev.id, {"type": "cancelled", "reason": reason})

    def _forget_states(self, eid: str) -> None:
        self._state_at = {k: v for k, v in self._state_at.items() if k[0] != eid}
        self._said = {k: v for k, v in self._said.items() if k[0] != eid}

    def _broadcast(self, eid: str, msg: dict) -> None:
        for s in list(self._subs.get(eid, ())):
            self._deliver(eid, s, msg)

    def _deliver(self, eid: str, s: _Sub, msg: dict) -> None:
        try:
            r = s.send(msg)
            if inspect.isawaitable(r):
                task = asyncio.ensure_future(r)
                task.add_done_callback(lambda t: (not t.cancelled() and t.exception() is not None
                                                  and self._drop(eid, s)))
        except Exception:
            self._drop(eid, s)

    def _drop(self, eid: str, s: _Sub) -> None:
        subs = self._subs.get(eid)
        if subs and s in subs:
            subs.remove(s)
            if not subs:
                del self._subs[eid]

    def _entrant(self, ev: Event, rid: str, token: Optional[str]) -> Entrant:
        e = ev.entrant(str(rid or ""))
        if e is None:
            raise RaceError(404, "not signed up", "race_not_signed_up")
        if not check_token(token, e.token_hash):
            raise RaceError(403, "wrong entry token")
        return e

    # ---- calendar (each maps to one HTTP endpoint) ----------------------------------------
    def info(self) -> dict:
        """{"name", "proto", "server_now", "events": {"upcoming": n, "live": n, "finished": n},
        "auth": "rider-key" | "accounts", "accounts_url" (accounts), "presets": {id: text},
        "limits": {...}}"""
        now = self.clock()
        counts = {"upcoming": 0, "live": 0, "finished": 0}
        for ev in self.store.list(now=now):
            st = ev.status(now)
            if st in counts and ev.visibility == "public" and not self.moderation.hidden(ev.id):
                counts[st] += 1
        pol = self.policy
        out = {"name": self.name, "proto": P.PROTO, "server_now": round(now, 3), "events": counts,
               "auth": self.auth.kind, "presets": dict(PRESETS),
               "limits": {"max_bots_per_event": pol.max_bots_per_event, "max_ahead_days": pol.max_ahead_days,
                          "private_max_riders": pol.private_max_riders, "private_max_bots": pol.private_max_bots,
                          "private_upcoming_per_rider": pol.private_upcoming_per_rider,
                          "say_every_s": pol.say_every_s}}
        if self.auth.kind == "accounts":
            out["accounts_url"] = self.accounts_url
        return out

    def _listed(self, ev: Event) -> bool:
        return ev.visibility == "public" and not self.moderation.hidden(ev.id)

    def list_events(self, status: Optional[str] = None, limit: int = 200) -> dict:
        """{"events": [EventSummary], "server_now"}; status one of events.STATUSES or None
        (all). EventSummary = Event.to_dict(entrants=False) + "phase". Only the public
        calendar: private rides and hidden events are not listed."""
        if status not in (None, "") and status not in STATUSES:
            raise RaceError(400, f"status: one of {', '.join(STATUSES)}")
        now = self.clock()
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError, OverflowError):
            raise RaceError(400, "limit: a number") from None
        evs = [e for e in self.store.list(status or None, now) if self._listed(e)][:limit]
        return {"events": [self._summary(self._pending.get(e.id, e), now) for e in evs],
                "server_now": round(now, 3)}

    def get_event(self, eid: str) -> dict:
        """{"event": EventPublic (with entrants), "phase": hub phase or None, "server_now"}.
        404 unknown (or hidden). A private ride is found by its (unguessable) id too; joining
        it takes the invite code."""
        ev, now = self._event(eid), self.clock()
        return {"event": ev.to_dict(now), "phase": self._phase(ev), "server_now": round(now, 3)}

    def find_invite(self, code: Any) -> dict:
        """{"event": EventSummary, "server_now"} for a private ride's invite code; 404."""
        code = str(code or "").strip().upper().replace("-", "").replace(" ", "")
        now = self.clock()
        if len(code) == INVITE_LEN and all(c in INVITE_ALPHABET for c in code):
            for ev in self._pending.values():
                if ev.invite_code and hmac.compare_digest(ev.invite_code, code) and not self.moderation.hidden(ev.id):
                    return {"event": self._summary(ev, now), "server_now": round(now, 3)}
        raise RaceError(404, "no ride with that invite code (it may have finished)", "race_invite_unknown")

    def _new_invite(self) -> str:
        taken = {e.invite_code for e in self._pending.values()}
        while True:
            code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_LEN))
            if code not in taken:
                return code

    @staticmethod
    def _expected_s(ev: Event) -> float:
        """How long a race should take, for the server-wide caps (generous: ~25 km/h, plus
        the category starts and a time trial's start slots)."""
        n = len([e for e in ev.entrants if not e.is_bot]) + sum(c.bots for c in ev.categories)
        slots = n * ev.tt_interval_s if ev.format == "tt" else 0
        offsets = max([c.start_offset_s for c in ev.categories] or [0])
        return min(P.MAX_RACE_S, ev.distance_m / 7.0 + offsets + slots + 600)

    def _check_capacity(self, ev: Event, now: float) -> None:
        """409 when the server would race more than max_live_races races or max_total_bots
        bots at once while this event runs."""
        lo, hi = ev.start_at, ev.start_at + self._expected_s(ev)
        races, bots = 1, sum(c.bots for c in ev.categories)
        for other in self._pending.values():
            if other.id == ev.id or other.cancelled:
                continue
            o_lo = other.started_at or other.start_at
            if o_lo < hi and lo < o_lo + self._expected_s(other):
                races += 1
                bots += sum(c.bots for c in other.categories)
        pol = self.policy
        if races > pol.max_live_races:
            raise RaceError(409, f"this race server already has {pol.max_live_races} races at that time: "
                                 "choose another start time", "race_too_many_races", n=pol.max_live_races)
        if bots > pol.max_total_bots:
            raise RaceError(409, f"this race server would have more than {pol.max_total_bots} bots racing at that "
                                 "time: choose another start time or fewer bots", "race_too_many_bots_total",
                            n=pol.max_total_bots)

    def _check_event(self, ev: Event, now: float, trusted: bool) -> None:
        """The policy's limits on a created or changed event (RaceError)."""
        pol = self.policy
        bots = sum(c.bots for c in ev.categories)
        if bots > pol.max_bots_per_event:
            raise RaceError(400, f"at most {pol.max_bots_per_event} bots in an event", "race_max_bots", n=pol.max_bots_per_event)
        if ev.visibility == "private" and not trusted and bots > pol.private_max_bots:
            raise RaceError(400, f"at most {pol.private_max_bots} bots in a private ride", "race_max_bots_private",
                            n=pol.private_max_bots)
        if ev.start_at > now + pol.max_ahead_days * 86400:
            raise RaceError(400, f"start_at: at most {pol.max_ahead_days} days ahead", "race_too_far_ahead",
                            days=pol.max_ahead_days)
        if not trusted:
            self._text(ev.name, "title", "name")
            self._text(ev.description, "text", "description")
            if ev.created_by:
                self._text(ev.created_by, "name", "created_by")
            if pol.enforce_categories:
                ev.enforce_categories = True       # own category or a harder one, on this server
        self._check_capacity(ev, now)

    def create_event(self, body: Any, route: Optional[dict] = None, key: str = "",
                     identity: Optional[Identity] = None, trusted: bool = False, ip: str = "") -> dict:
        """{"event": EventPublic, "admin_token"} (+ "invite_code" for a private ride).
        ``route`` (group.clean_route-validated) is stored when the server does not have
        body["route_id"] yet; without it and unknown route_id: 400 "unknown route".

        ``visibility`` "public" (the calendar) needs an organiser: ``trusted`` (the
        in-process hub's own simbici), the create ``key``, or an ``identity`` listed in
        Policy.organisers (else 403). "private" (an invite-only ride) needs an identity;
        it is the default for riders who may not publish. 409 too many upcoming / the
        server full at that time / too many private rides; 429 too many private rides from
        this address today (``ip``)."""
        if key and self.create_key and not self._key_ok(key):
            raise RaceError(403, "wrong create key", "race_wrong_create_key")
        if not isinstance(body, dict):
            raise RaceError(400, "an event is a JSON object")
        now = self.clock()
        publisher = trusted or self._key_ok(key) or self._organiser(identity)
        body = dict(body)
        if body.get("visibility") in (None, ""):
            body["visibility"] = "public" if publisher else "private"
        if body["visibility"] == "public" and not publisher:
            raise RaceError(403, "only this race server's organisers can add events to the public calendar: "
                                 "create a private ride (invite only) instead", "race_only_organisers")
        private = body["visibility"] == "private"
        if private and not trusted and identity is None:
            raise RaceError(401, "sign in (or sign up for a race) to create a private ride", "race_sign_in_private")
        if sum(1 for e in self._pending.values() if e.status(now) == "upcoming") >= self.MAX_UPCOMING:
            raise RaceError(409, "the calendar is full: try again later", "race_calendar_full")
        if private and not trusted:
            mine = sum(1 for e in self._pending.values() if e.visibility == "private"
                       and e.owner_id == identity.id and e.status(now) == "upcoming")
            if mine >= self.policy.private_upcoming_per_rider:
                raise RaceError(409, f"you already have {mine} private rides coming up: "
                                     f"at most {self.policy.private_upcoming_per_rider}", "race_too_many_mine",
                                count=mine, max=self.policy.private_upcoming_per_rider)
            if ip and not self._allow(self._private, ip, self.policy.private_per_day_per_address, 86400.0, record=False):
                raise RaceError(429, "too many private rides created from this address today", "race_too_many_private")
        rid = str(body.get("route_id") or "")
        if not ROUTE_ID.match(rid):
            raise RaceError(400, "route_id: the id of an imported route")
        if route is not None:        # what the creator sent is what is raced (stored by fingerprint)
            data, new_route = self._check_route(route, rid), True
        else:
            try:
                data, new_route = self._known_route(rid), False
            except KeyError:
                raise RaceError(400, "unknown route", "race_unknown_route") from None
        try:      # the event is checked before the route is written: a bad one stores nothing
            ev, token = Event.create(body, now, data)
            ev.route_hash = route_fingerprint(data)
            if identity is not None:
                ev.owner_id = identity.id
            if private:
                ev.invite_code = self._new_invite()
                if not trusted:
                    ev.max_real = self.policy.private_max_riders
            self._check_event(ev, now, trusted)
            self.route_blobs.put(data)          # also an old by-id route: from now on by fingerprint
            self.store.create(ev)
        except EventError as e:
            raise RaceError(e.status, str(e)) from None
        if private and ip and not trusted:
            self._allow(self._private, ip, self.policy.private_per_day_per_address, 86400.0)
        self._pending[ev.id] = ev
        log.info("event %s (%s, %s) created for %s, route %s %s%s", ev.id, ev.name, ev.visibility,
                 time.strftime("%Y-%m-%d %H:%M", time.gmtime(ev.start_at)), ev.route_id, ev.route_hash,
                 "" if new_route else " (known)")
        out = {"event": ev.to_dict(now), "admin_token": token}
        if private:
            out["invite_code"] = ev.invite_code
        return out

    def update_event(self, eid: str, body: Any, admin_token: str, trusted: bool = False,
                     route: Optional[dict] = None) -> dict:
        """{"event": EventPublic}. 403 bad token, 409 started; the same limits as creating.
        Visibility can't change (400). ``route`` (the route data, as for create) replaces
        the event's road: its route_hash changes and riders connected with the old one are
        dropped (WS_ROUTE_MISMATCH)."""
        ev, now = self._event(eid, hidden_ok=True), self.clock()
        if not ev.check_admin(admin_token):
            raise RaceError(403, "wrong admin token")
        if not isinstance(body, dict):
            raise RaceError(400, "an event is a JSON object")
        if body.get("visibility") not in (None, "", ev.visibility):
            raise RaceError(400, "an event can't change between public and private: create a new one")
        rid = str(body.get("route_id") or ev.route_id)
        if route is not None:
            data = self._check_route(route, rid)
        else:
            try:
                data = self._event_route(ev) if rid == ev.route_id else self._known_route(rid)
            except KeyError:
                if rid != ev.route_id:
                    raise RaceError(400, "unknown route", "race_unknown_route") from None
                data = None
        before = Event.from_dict(ev.to_dict(private=True))
        try:
            ev.update(body, now, data)
            if data is not None and (route is not None or rid != before.route_id or before.route_hash):
                ev.route_hash = route_fingerprint(data)     # an old event keeps its unchecked route
            self._check_event(ev, now, trusted)
        except (EventError, RaceError) as e:
            ev.__dict__.update(before.__dict__)          # the limits refused it: as it was
            if isinstance(e, RaceError):
                raise
            raise RaceError(e.status, str(e)) from None
        if ev.route_hash and data is not None:
            self.route_blobs.put(data)
        self.store.update(ev)
        if ev.route_hash != before.route_hash:
            log.info("event %s: route %s %s (was %s %s)", ev.id, ev.route_id, ev.route_hash,
                     before.route_id, before.route_hash or "unchecked")
            self._route_changed(ev)
        L = self._live.get(ev.id)
        if L is not None and L.engine is None:
            self._refresh_field(L)
        return {"event": ev.to_dict(now)}

    def cancel_event(self, eid: str, admin_token: str, *, by: str = "", reason: str = "") -> None:
        """Cancel (before the start) or delete (finished/cancelled). 403 bad token; a live
        race is stopped and nobody gets results. ``by`` (the admin pages, who): no token
        needed, only cancels (409 if over), logged with ``reason``."""
        ev, now = self._event(eid, hidden_ok=True), self.clock()
        if by:
            if ev.status(now) in ("finished", "cancelled"):
                raise RaceError(409, "that event is over already", "race_event_over")
            self._cancel(ev, "cancelled by the race server")
            self.moderation.log("event_cancel", by=by, event_id=ev.id, reason=str(reason or "")[:200])
            return
        if not ev.check_admin(admin_token):
            raise RaceError(403, "wrong admin token")
        if ev.status(now) in ("finished", "cancelled"):
            self.store.delete(ev.id)
            self._pending.pop(ev.id, None)
            self._live.pop(ev.id, None)
            return
        self._cancel(ev, "cancelled by the organiser")

    def hide_event(self, eid: str, hidden: bool, key: str = "", trusted: bool = False, reason: str = "",
                   by: str = "") -> dict:
        """The server owner (create key) hides an event from everyone (or shows it again).
        Also ``simbici race-server hide|unhide`` and the admin pages (``trusted``, ``by``).
        {"hidden": bool}."""
        if not trusted and not self._key_ok(key):
            raise RaceError(403, "only the race server's owner can hide events")
        ev = self._event(eid, hidden_ok=True)
        self.moderation.change("hidden_events", ev.id, bool(hidden), by or ("create key" if not trusted else ""), reason)
        return {"hidden": self.moderation.hidden(ev.id)}

    def ban_rider(self, eid: str, rider_id: Any, admin_token: str, reason: str = "", *, ban: bool = True,
                  by: str = "") -> dict:
        """The organiser removes a rider from their event and bans them from it: the entry
        goes (before the start) or the rider is withdrawn (DNF), their connection is closed,
        and they can't sign up again. With ``ban`` False the rider is only removed (they may
        sign up again). Logged. 403 bad token, 404 bad id. ``by`` (the admin pages, who):
        no token needed."""
        ev = self._event(eid, hidden_ok=True)
        if not by and not ev.check_admin(admin_token):
            raise RaceError(403, "wrong admin token")
        rid = str(rider_id or "")
        if not PROFILE_ID.match(rid) or rid.startswith(BOT_PREFIX):
            raise RaceError(404, "no such rider", "race_no_rider")
        if not ban and ev.entrant(rid) is None:
            raise RaceError(404, "that rider is not in this event", "race_rider_not_in_event")
        if ban and rid not in ev.banned:
            ev.banned.append(rid)
        if ev.entrant(rid) is not None:
            try:
                self._withdraw(ev, rid)
            except RaceError:
                pass                       # the race is over: the ban still stands
        self.store.update(ev)
        for sub in [x for x in self._subs.get(ev.id, ()) if x.rider_id == rid]:
            self._deliver(ev.id, sub, {"type": "error", "message": "the organiser removed you from this event"})
            self._drop(ev.id, sub)
            sub.notify("on_replaced")
        self.moderation.log("event_ban" if ban else "event_remove", by=by or "organiser", event_id=ev.id, rider_id=rid,
                            reason=str(reason or "")[:200])
        return {"banned": list(ev.banned)}

    def kick(self, rider_id: str, message: str) -> None:
        """Close every live connection of a rider (a server ban takes effect at once)."""
        for eid, subs in list(self._subs.items()):
            for sub in [x for x in subs if x.rider_id == rider_id]:
                self._deliver(eid, sub, {"type": "error", "message": message})
                self._drop(eid, sub)
                sub.notify("on_replaced")

    def unban_rider(self, eid: str, rider_id: str, admin_token: str, *, by: str = "") -> dict:
        ev = self._event(eid, hidden_ok=True)
        if not by and not ev.check_admin(admin_token):
            raise RaceError(403, "wrong admin token")
        if rider_id in ev.banned:
            ev.banned.remove(rider_id)
            self.store.update(ev)
            self.moderation.log("event_unban", by=by or "organiser", event_id=ev.id, rider_id=rider_id)
        return {"banned": list(ev.banned)}

    # ---- the admin pages (admin.py) ---------------------------------------------------------
    def admin_stats(self) -> dict:
        """What the dashboard shows: races, waiting rooms, connections, bots vs the caps."""
        now = self.clock()
        racing = [L for L in self._live.values() if L.engine is not None and L.finished_at is None]
        riders = sum(1 for subs in self._subs.values() for x in subs if x.rider_id)
        watchers = sum(1 for subs in self._subs.values() for x in subs if not x.rider_id)
        upcoming = [e for e in self._pending.values() if e.status(now) == "upcoming"]
        return {"live_races": len(racing), "max_live_races": self.policy.max_live_races,
                "waiting_rooms": sum(1 for L in self._live.values() if L.engine is None),
                "bots": sum(len(L.bots) for L in racing), "max_total_bots": self.policy.max_total_bots,
                "riders_connected": riders, "spectators": watchers, "sockets": len(self._sockets),
                "upcoming": len(upcoming), "upcoming_private": sum(1 for e in upcoming if e.visibility == "private"),
                "hidden": len(self.moderation.data()["hidden_events"]),
                "reviews_pending": len(self.reviews.items("pending")),
                "banned_riders": len(self.moderation.data()["riders"]),
                "banned_addresses": len(self.moderation.data()["addresses"]),
                "server_now": round(now, 3)}

    def admin_events(self, q: str = "", status: Optional[str] = None, limit: int = 300) -> list:
        """Every event (private and hidden ones too), newest start first, matching ``q``
        (id prefix, or words in the name, organiser name or owner id)."""
        now, q = self.clock(), " ".join(str(q or "").split()).casefold()[:80]
        out = []
        for ev in self.store.list(status or None, now):
            ev = self._pending.get(ev.id, ev)
            if q and not (ev.id.startswith(q) or q in ev.name.casefold() or q in ev.created_by.casefold()
                          or q == ev.owner_id.casefold()):
                continue
            out.append(ev)
        out.sort(key=lambda e: -e.start_at)
        return out[:limit]

    def admin_event(self, eid: str) -> Event:
        return self._event(eid, hidden_ok=True)

    def decide_review(self, eid: str, rider_id: str, decision: str, by: str, note: str = "") -> dict:
        """A person looked at a flagged result: ``"clear"`` (accepted: the flag goes) or
        ``"disqualify"`` (the rider is marked disqualified, ranked last, scores dropped).
        The stored results change; logged. 404 unknown, 409 decided already."""
        if decision not in ("clear", "disqualify"):
            raise RaceError(400, "decision: clear or disqualify")
        rec = self.reviews.get(str(eid), str(rider_id))
        if rec is None:
            raise RaceError(404, "no such result under review")
        if rec.get("status") != "pending":
            raise RaceError(409, f"already {rec.get('status')}")
        res = self.store.results(eid)
        if res is not None:
            _apply_review(res, rider_id, decision)
            self.store.save_results(eid, res)
        status = "cleared" if decision == "clear" else "disqualified"
        out = self.reviews.decide(eid, rider_id, status, by, note, self.clock())
        self.moderation.log("review_clear" if decision == "clear" else "review_disqualify", by=by, event_id=eid,
                            rider_id=rider_id, reason=str(note or "")[:200])
        return out

    def signup(self, eid: str, profile: Any, category: Optional[str] = None, credential: Any = None,
               trusted: bool = False, identity: Optional[Identity] = None, invite: Any = None) -> dict:
        """{"entry": EntrantPublic, "entry_token", "allowed_categories", "start_offset_s"
        (known after the gun, else None), "rider_id"} (+ "rider_key" when this sign-up made
        the rider). ``profile`` is a RiderProfile dict from the rider; its id is not trusted:

        - ``trusted`` (the in-process hub's own simbici): the profile as sent.
        - ``identity`` (auth.py, from the request's bearer credential): that rider id; with
          simbici accounts the account's display name too.
        - else a database profile id with ``credential`` its store's ``verify`` accepts, or
          an id an older server bound to ``credential``;
        - else (rider-key servers) a new rider: the answer carries their ``rider_key``.
          (Accounts servers: 401.)

        If the ProfileStore has the rider id, the stored profile is used (the database is
        authoritative); otherwise names are checked (policy.TextRules) and big weight / FTP
        changes are limited to one a day. 400 bad profile/category, 403 banned / private
        ride without its ``invite`` / no-show cooldown, 409 closed/full/already."""
        ev, now = self._event(eid), self.clock()
        p = clean_profile(profile)
        if p is None:
            raise RaceError(400, "the rider profile is not valid")
        if category not in (None, "") and not isinstance(category, str):
            raise RaceError(400, "category: a category id")
        made: Optional[dict] = None
        if trusted:
            rid = p.id
        elif identity is not None:
            rid = identity.id
        elif self._stored_real(p.id) and self._verified(p.id, credential):
            rid = p.id
        elif self._legacy(p.id, credential):
            rid = p.id
        elif self._stored_real(p.id) and credential:
            raise RaceError(403, "that rider id belongs to a profile on this race server: sign in to race as it", "race_id_taken")
        else:          # a new rider: made below, once the rest of the sign-up checks out
            if not isinstance(self.auth, RiderKeyAuth):
                raise RaceError(401, "sign in with your simbici account (Settings) to race on this server", "race_need_account")
            rid = "rk-000000000000"
        if rid.startswith(BOT_PREFIX):
            raise RaceError(400, "rider ids may not start with bot-")
        if self.moderation.rider_banned(rid):
            raise RaceError(403, "you are banned from this race server", "race_banned")
        if ev.visibility == "private" and not trusted and not (identity and identity.id == ev.owner_id):
            if not (isinstance(invite, str) and ev.invite_code
                    and hmac.compare_digest(invite.strip().upper().replace("-", ""), ev.invite_code)):
                raise RaceError(403, "this is a private ride: you need its invite code", "race_private_need_invite")
        new_rider = not trusted and identity is None and rid == "rk-000000000000"
        stored = None if new_rider else self.profiles.get(rid)
        if stored is not None:
            if stored.is_bot:
                raise RaceError(400, "that id belongs to a bot")
            p = stored
        else:
            p = replace(p, id=rid)
            if not trusted:
                p = replace(p, category=None)      # a fixed category only from the ProfileStore
            if identity is not None and identity.name:
                p = replace(p, name=identity.name)        # the account's name: no impersonating
            if not trusted:
                self._text(p.name, "name", "name")
                problem = self.changes.problem(rid, p.weight_kg, p.ftp_w, now)
                if problem:
                    raise RaceError(429, problem)
        if not trusted:
            until = self.noshows.blocked_until(rid, now)
            if until is not None:
                again = time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(until))
                raise RaceError(403, f"you signed up and didn't start {self.policy.noshow_limit} times recently: "
                                     f"you can sign up again from {again}", "race_no_shows",
                                count=self.policy.noshow_limit, until=again)
        if new_rider:
            made = self.register_rider()
            rid = made["rider_id"]
        p = replace(p, id=rid, is_bot=False)          # a rider is never a bot, whatever they send
        L = self._live.get(ev.id)
        try:
            entrant, token = ev.add_entrant(p, category or None, now)
        except EventError as e:
            raise RaceError(e.status, str(e)) from None
        if stored is None and not trusted:
            self.changes.record(rid, p.weight_kg, p.ftp_w, now)
        offset = None
        if L is not None and L.engine is not None:
            offset = L.engine.add_entrant(entrant)
        self.store.update(ev)
        if L is not None:
            if L.engine is None:
                self._refresh_field(L)
            else:
                self._broadcast(ev.id, {"type": "field", "riders": L.engine.field()})
        out = {"entry": entrant.to_dict(), "entry_token": token, "rider_id": rid,
               "allowed_categories": ev.allowed_categories(p), "start_offset_s": offset}
        if made is not None:
            out["rider_key"] = made["rider_key"]
        return out

    def _stored_real(self, rid: str) -> bool:
        try:
            st = self.profiles.get(rid)
        except Exception:
            log.exception("profile store get")
            return False
        return st is not None and not st.is_bot

    def _legacy(self, rid: str, credential: Any) -> bool:
        legacy = getattr(self.auth, "legacy", None)
        return bool(credential) and callable(legacy) and legacy(rid, credential) is not None

    def withdraw(self, eid: str, rider_id: str, entry_token: str) -> None:
        """Before the start: remove the entry. During the race: engine.withdraw (DNF).
        403 bad token, 404 not entered."""
        ev = self._event(eid)
        self._entrant(ev, rider_id, entry_token)
        self._withdraw(ev, rider_id)

    def _withdraw(self, ev: Event, rid: str) -> None:
        L = self._live.get(ev.id)
        if L is not None and L.engine is not None:
            if L.finished_at is None:
                L.engine.withdraw(rid)
            return
        if ev.started_at is not None or ev.status(self.clock()) in ("finished", "cancelled"):
            raise RaceError(409, "the race is over", "race_over")
        ev.remove_entrant(rid)
        self.store.update(ev)
        if L is not None:
            self._refresh_field(L)

    def live(self, eid: str) -> dict:
        """{"phase", "t", "server_now", "field": [FieldEntry], "riders": [TickRow]}, for
        polling. Before the waiting room: field from entrants only, riders []. 404."""
        ev, now = self._event(eid), self.clock()
        L = self._live.get(ev.id)
        if L is None:
            return {"phase": self._phase(ev), "t": round(now - ev.start_at, 2), "server_now": round(now, 3),
                    "field": self._field(None, ev), "riders": []}
        return {"phase": self._phase(ev), "t": self._race_t(L, now), "server_now": round(now, 3),
                "field": self._field(L), "riders": self._rows(L)}

    def results(self, eid: str) -> dict:
        """Results JSON. 404 until the race has finished."""
        ev = self._event(eid)
        res = self.store.results(ev.id) if ev.finished_at is not None else None
        if res is None:
            raise RaceError(404, "no results yet", "race_no_results")
        return res

    def get_route(self, rid: str, route_hash: Optional[str] = None) -> dict:
        """A stored route's data (same shape as simbici's /api/routes/{id}). With
        ``route_hash`` (an event's): exactly that road, whose id must be ``rid``; without
        it (older simbicis): the newest coming event's route with that id. 404."""
        try:
            if route_hash:
                if not ROUTE_HASH.match(str(route_hash)):
                    raise KeyError(route_hash)
                data = self.route_blobs.get(route_hash)
                if data.get("id") != rid:
                    raise KeyError(rid)
                return data
            return self._known_route(rid)
        except KeyError:
            raise RaceError(404, "no such route", "race_no_route") from None

    # ---- live feed (websocket handler and LocalRaceClient both use these) ------------------
    def subscribe(self, eid: str, send: Send, rider_id: Optional[str] = None,
                  token: Optional[str] = None, on_replaced: Optional[Callable[[], None]] = None, *,
                  route_hash: Optional[str] = None,
                  on_route_changed: Optional[Callable[[], None]] = None,
                  credential: str = "", on_refused: Optional[Callable[[], None]] = None,
                  client: str = "") -> Callable[[], None]:
        """Follow an event's live messages: immediately "welcome", then "field" (if the
        waiting room is open), then every "field" / "tick" / "results" / "cancelled" (see
        docs/racing.md, "Websocket"). With rider_id+token the subscriber also speaks for
        that rider (rider_state); bad token: RaceError 403. 404 unknown event. Returns the
        unsubscribe function. ``send`` may be sync or async; one that raises is dropped.
        A rider subscribing again replaces their older subscription: it gets an "error",
        is dropped and its ``on_replaced`` is called (the websocket closes).

        A rider's ``route_hash`` (the fingerprint of the road their simbici rides) must be
        the event's: else RaceError 412 (websocket WS_ROUTE_MISMATCH). None (a simbici
        from before fingerprints) or an event without route_hash: not checked, logged with
        ``client`` (the hello's simbici version), or with ``require_route_hash`` a missing
        one is refused (412).
        Spectators are not checked. If the event's road changes later, the rider gets an
        "error", is dropped and ``on_route_changed`` is called. ``credential`` (an accounts
        server, from the hello) is checked again at the gun: an account no longer active is
        withdrawn (DNF), gets an "error", is dropped and ``on_refused`` is called."""
        ev, now = self._event(eid), self.clock()
        if rider_id is not None:
            self._entrant(ev, rider_id, token)
            if self.moderation.rider_banned(rider_id) or rider_id in ev.banned:
                raise RaceError(403, "you can't race in this event", "race_cant_race")
            if ev.route_hash and route_hash and route_hash != ev.route_hash:
                log.info("event %s: rider %s refused, route %s is not the event's %s", ev.id, rider_id,
                         route_hash, ev.route_hash)
                raise RaceError(412, ROUTE_MISMATCH, "race_route_mismatch")
            if ev.route_hash and not route_hash and self.require_route_hash:
                log.info("event %s: rider %s refused: no route fingerprint (simbici %s)", ev.id, rider_id,
                         client or "unknown: sent no version")
                raise RaceError(412, "This race server needs a newer simbici (one that checks the "
                                     "race's route): update simbici and join again", "race_update_simbici")
            if not (ev.route_hash and route_hash):
                log.info("event %s: rider %s joined without a route check (%s, simbici %s)", ev.id, rider_id,
                         "old event" if not ev.route_hash else "no route_hash in the hello",
                         client or "unknown: sent no version")
            for old in [x for x in self._subs.get(ev.id, ()) if x.rider_id == rider_id]:
                self._deliver(ev.id, old, {"type": "error", "message": "connected again from another simbici"})
                self._drop(ev.id, old)
                old.notify("on_replaced")
        subs = self._subs.setdefault(ev.id, [])
        if rider_id is None and sum(1 for x in subs if x.rider_id is None) >= self.MAX_SPECTATORS:
            if not subs:
                del self._subs[ev.id]
            raise RaceError(429, "too many spectators on this event", "race_too_many_spectators")
        s = _Sub(send, rider_id, on_replaced, route_hash if rider_id else None, on_route_changed,
                 credential if rider_id else "", on_refused)
        subs.append(s)
        L = self._live.get(ev.id)
        eng = L and (L.engine or L.preview)
        offset = eng.start_offset(rider_id) if (eng is not None and rider_id) else None
        self._deliver(ev.id, s, {"type": "welcome", "proto": P.PROTO, "event": self._summary(ev, now),
                                 "phase": self._phase(ev), "server_now": round(now, 3),
                                 "role": "rider" if rider_id else "spectator", "rider_id": rider_id,
                                 "start_offset_s": offset})
        if ev.cancelled:
            self._deliver(ev.id, s, {"type": "cancelled", "reason": ev.cancel_reason})
        elif L is not None:
            self._deliver(ev.id, s, {"type": "field", "riders": self._field(L)})
            self._deliver(ev.id, s, self._tick_msg(L, now))
        if ev.finished_at is not None:
            res = self.store.results(ev.id)
            if res is not None:
                self._deliver(ev.id, s, {"type": "results", "results": res})
        return lambda: self._drop(ev.id, s)

    def rider_state(self, eid: str, rider_id: str, state: Any) -> None:
        """A real rider's state (raw; cleaned with protocol.clean_rider_state here) for the
        live engine. Only call for a subscriber authenticated as rider_id. Ignored when no
        race is live."""
        L = self._live.get(str(eid))
        if L is None or L.engine is None or L.finished_at is not None or not isinstance(state, dict):
            return
        key, now = (str(eid), str(rider_id)), self.clock()
        if now - self._state_at.get(key, -1e18) < MIN_STATE_GAP_S:
            return                  # per rider, however many connections they open
        self._state_at[key] = now
        # plausibility on what they claimed (before clamping): power capped, oddities flagged
        book = self._plaus.setdefault(key[0], {})
        plaus = book.get(key[1])
        if plaus is None:
            e = L.event.entrant(key[1])
            if e is None or e.is_bot:
                return
            plaus = book[key[1]] = Plausibility(e.weight_kg, self.policy, P.MAX_SPEED_KMH)
        power = plaus.check(now, state)
        st = P.clean_rider_state({**state, "power": power})
        if st is None:
            return
        L.engine.update_real(str(rider_id), st)

    def say(self, eid: str, rider_id: str, preset: Any) -> bool:
        """A rider's preset message (policy.PRESETS: no free text) to everyone on the event,
        as {"type": "say", "rider_id", "preset", "server_now"}. One per rider every
        Policy.say_every_s; RaceError 400 unknown preset, 429 too soon. Only call for a
        subscriber authenticated as rider_id."""
        if not isinstance(preset, str) or preset not in PRESETS:
            raise RaceError(400, "say: one of the preset messages", "race_say_preset")
        ev = self._event(eid)
        if ev.entrant(str(rider_id)) is None or self.moderation.rider_banned(rider_id) or rider_id in ev.banned:
            raise RaceError(403, "only riders in the event can send messages", "race_only_riders_say")
        key, now = (ev.id, str(rider_id)), self.clock()
        if now - self._said.get(key, -1e18) < self.policy.say_every_s:
            raise RaceError(429, f"one message every {self.policy.say_every_s:g} s", "race_say_too_often",
                            s=f"{self.policy.say_every_s:g}")
        self._said[key] = now
        self._broadcast(ev.id, {"type": "say", "rider_id": str(rider_id), "preset": preset,
                                "server_now": round(now, 3)})
        return True

    # ---- HTTP --------------------------------------------------------------------------
    def _ip(self, request) -> str:
        return netguard.client_address(request, self.trust_proxy)

    def _net(self, request) -> str:
        """The same for the limits: an IPv6 rider counts as their /64 network."""
        return netguard.limit_key(self._ip(request))

    def _strike(self, ip: str) -> None:
        """A failed or refused request from this address (see _slowdown)."""
        self._allow(self._strikes, ip, 10 ** 9, STRIKE_WINDOW_S)

    def _strikes_of(self, ip: str) -> int:
        q = self._strikes.get(ip)
        if not q:
            return 0
        now = time.monotonic()
        while q and now - q[0] > STRIKE_WINDOW_S:
            q.popleft()
        return len(q)

    def app(self):
        """aiohttp web.Application with the routes in docs/racing.md, "Race server HTTP API",
        and the websocket at /api/race/ws. Starts/stops the scheduler with the app.

        Every request: a banned address gets 403; an address with many failed requests
        lately (4xx answers to changes, 401/403 to anything) is slowed down, then refused."""
        from aiohttp import web

        def err(status: int, message: str, code: str = "", params: Optional[dict] = None):
            body = {"error": message}
            if code:
                body.update(code=code, params=params or {})
            return web.json_response(body, status=status)

        @web.middleware
        async def guard(request, handler):
            ip = self._net(request)
            if self.moderation.address_banned(self._ip(request)):
                return err(403, "this address is banned from this race server")
            n = self._strikes_of(ip)
            if n >= BLOCK_AFTER:
                return err(429, "too many failed requests from this address: wait a few minutes")
            if n >= SLOW_AFTER:
                await asyncio.sleep(min(5.0, 0.25 * (n - SLOW_AFTER + 1)))
            resp = await handler(request)
            st = getattr(resp, "status", 200)
            if st in (401, 403) or (400 <= st < 500 and request.method not in ("GET", "HEAD")):
                self._strike(ip)
            return resp

        def api(fn):
            async def handler(request):
                try:
                    return await fn(request)
                except RaceError as e:
                    return err(e.status, e.message, e.code, e.params)
                except web.HTTPRequestEntityTooLarge:
                    return err(413, "too large")
            return handler

        async def body(request) -> Any:
            try:
                return await request.json()
            except web.HTTPRequestEntityTooLarge:
                raise
            except Exception:
                raise RaceError(400, "the body must be JSON") from None

        async def fresh_events():
            # the event index is re-read off the event loop (only changed files are parsed)
            if self.store.stale():
                await asyncio.to_thread(self.store.refresh)

        async def index(request):
            await fresh_events()
            c = self.info()["events"]
            riders = sum(len(s) for s in self._subs.values())
            return web.Response(text=f"{self.name}: {c['upcoming']} upcoming, {c['live']} live, "
                                     f"{c['finished']} finished events; {riders} riders and spectators connected\n")

        async def info(request):
            await fresh_events()
            return web.json_response(self.info())

        async def me(request):
            return web.json_response(self.me(await self.identify(request)))

        async def riders(request):
            ip = self._net(request)
            if not self._allow(self._riders_made, ip, 20, 86400.0):
                raise RaceError(429, "too many riders made from this address today", "race_too_many_riders_ip")
            return web.json_response(self.register_rider(), status=201)

        async def list_events(request):
            await fresh_events()
            return web.json_response(self.list_events(request.query.get("status") or None,
                                                      request.query.get("limit", 200)))

        async def invite(request):
            ip = self._net(request)
            if not self._allow(self._invites, ip, 30):
                raise RaceError(429, "too many invite codes tried from this address: try again later", "race_too_many_invites")
            try:
                return web.json_response(self.find_invite(request.match_info["code"]))
            except RaceError:
                self._strike(ip)            # guessing codes
                raise

        async def create(request):
            ip = self._net(request)
            if not self._allow(self._creates, ip, self.CREATES_PER_HOUR, record=False):
                raise RaceError(429, "too many events created from this address: try again later", "race_too_many_events")
            ident = await self.identify(request)
            b = await body(request)
            if not isinstance(b, dict):
                raise RaceError(400, "an event is a JSON object")
            route = b.pop("route", None)
            if route is not None:        # uploading a route costs a create, whatever happens
                self._allow(self._creates, ip, self.CREATES_PER_HOUR)
            out = self.create_event(b, route, names.first(request.headers, P.CREATE_HEADER, ""), identity=ident, ip=ip)
            if route is None:
                self._allow(self._creates, ip, self.CREATES_PER_HOUR)
            return web.json_response(out, status=201)

        async def get_event(request):
            return web.json_response(self.get_event(request.match_info["eid"]))

        async def patch_event(request):
            eid = request.match_info["eid"]
            b = await body(request)
            route = b.pop("route", None) if isinstance(b, dict) else None
            return web.json_response(self.update_event(eid, b, names.first(request.headers, P.ADMIN_HEADER, ""), route=route))

        async def delete_event(request):
            self.cancel_event(request.match_info["eid"], names.first(request.headers, P.ADMIN_HEADER, ""))
            return web.Response(status=204)

        async def hide(request):
            b = await body(request)
            hidden = bool(b.get("hidden", True)) if isinstance(b, dict) else True
            reason = str(b.get("reason") or "")[:200] if isinstance(b, dict) else ""
            return web.json_response(self.hide_event(request.match_info["eid"], hidden,
                                                     names.first(request.headers, P.CREATE_HEADER, ""), reason=reason))

        async def ban(request):
            b = await body(request)
            if not isinstance(b, dict):
                raise RaceError(400, "send {rider_id, reason}")
            return web.json_response(self.ban_rider(request.match_info["eid"], b.get("rider_id"),
                                                    names.first(request.headers, P.ADMIN_HEADER, ""), str(b.get("reason") or ""),
                                                    ban=b.get("ban", True) is not False))

        async def unban(request):
            return web.json_response(self.unban_rider(request.match_info["eid"], request.match_info["rid"],
                                                      names.first(request.headers, P.ADMIN_HEADER, "")))

        async def signup(request):
            ip, eid = self._net(request), request.match_info["eid"]
            if not (self._allow(self._signups, ip, self.SIGNUPS_PER_HOUR, record=False)
                    and self._allow(self._signups, f"{ip}|{eid}", self.SIGNUPS_PER_EVENT, record=False)):
                raise RaceError(429, "too many sign-ups from this address: try again later", "race_too_many_signups")
            self._allow(self._signups, ip, self.SIGNUPS_PER_HOUR)
            self._allow(self._signups, f"{ip}|{eid}", self.SIGNUPS_PER_EVENT)
            ident = await self.identify(request)
            b = await body(request)
            if not isinstance(b, dict):
                raise RaceError(400, "send {profile, category, invite}")
            if ident is None and not b.get("credential") and not self._allow(self._riders_made, ip, 20, 86400.0,
                                                                              record=False):
                raise RaceError(429, "too many riders made from this address today", "race_too_many_riders_ip")
            out = self.signup(eid, b.get("profile"), b.get("category"), b.get("credential"),
                              identity=ident, invite=b.get("invite"))
            if "rider_key" in out:
                self._allow(self._riders_made, ip, 20, 86400.0)
            return web.json_response(out, status=201)

        async def withdraw(request):
            rid = request.match_info["rid"]
            if not PROFILE_ID.match(rid):
                raise RaceError(404, "not signed up", "race_not_signed_up")
            self.withdraw(request.match_info["eid"], rid, names.first(request.headers, P.ENTRY_HEADER, ""))
            return web.Response(status=204)

        async def live(request):
            return web.json_response(self.live(request.match_info["eid"]))

        async def results(request):
            return web.json_response(self.results(request.match_info["eid"]))

        async def route(request):
            return web.json_response(self.get_route(request.match_info["rid"], request.query.get("hash") or None))

        async def on_startup(app):
            await self.start()

        async def on_cleanup(app):
            await self.close()
            close = getattr(self.auth, "close", None)
            if close is not None:
                await close()

        app = web.Application(client_max_size=16 * 1024 ** 2, middlewares=[language_middleware(), guard])
        eid = r"{eid:[a-f0-9]{12}}"
        app.router.add_get("/", index)
        app.router.add_get("/api/race/info", api(info))
        app.router.add_get("/api/race/me", api(me))
        app.router.add_post("/api/riders", api(riders))
        app.router.add_get("/api/race/ws", self._ws)
        app.router.add_get("/api/events", api(list_events))
        app.router.add_post("/api/events", api(create))
        app.router.add_get(r"/api/invites/{code:[A-Za-z0-9-]{1,16}}", api(invite))
        app.router.add_get(f"/api/events/{eid}", api(get_event))
        app.router.add_patch(f"/api/events/{eid}", api(patch_event))
        app.router.add_delete(f"/api/events/{eid}", api(delete_event))
        app.router.add_post(f"/api/events/{eid}/hide", api(hide))
        app.router.add_post(f"/api/events/{eid}/bans", api(ban))
        app.router.add_delete(f"/api/events/{eid}/bans/{{rid:[A-Za-z0-9_.:-]{{1,64}}}}", api(unban))
        app.router.add_post(f"/api/events/{eid}/entries", api(signup))
        app.router.add_delete(f"/api/events/{eid}/entries/{{rid}}", api(withdraw))
        app.router.add_get(f"/api/events/{eid}/live", api(live))
        app.router.add_get(f"/api/events/{eid}/results", api(results))
        app.router.add_get(r"/api/routes/{rid:[a-f0-9]{6,32}}", api(route))
        if self.admin is not None:
            self.admin.add_routes(app)
        app.on_startup.append(on_startup)
        app.on_cleanup.append(on_cleanup)
        return app

    async def _ws(self, request):
        """One rider or spectator: hello, then the event's messages out and states in."""
        from aiohttp import WSMsgType, web
        ip = self._net(request)
        if self._per_ip.get(ip, 0) >= self.SOCKETS_PER_ADDRESS:
            raise web.HTTPTooManyRequests(text="too many connections from this address")
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=WS_MAX_MSG)
        await ws.prepare(request)
        self._per_ip[ip] = self._per_ip.get(ip, 0) + 1
        self._sockets.add(ws)
        queue: asyncio.Queue = asyncio.Queue()
        unsubscribe: Optional[Callable[[], None]] = None
        writer: Optional[asyncio.Task] = None

        async def refuse(code: int, message: str):
            try:
                await ws.send_json({"type": "error", "message": message})
                await ws.close(code=code, message=message.encode()[:120])
            except Exception:
                pass

        try:
            try:
                msg = await ws.receive(timeout=HELLO_TIMEOUT_S)
                hello = P.clean_hello(json.loads(msg.data)) if msg.type == WSMsgType.TEXT else None
            except (asyncio.TimeoutError, ValueError, TypeError):
                hello = None
            if hello is None:
                await refuse(P.WS_BAD_HELLO, "send a hello first")
                return ws
            if hello["proto"] != P.PROTO:
                await refuse(P.WS_BAD_HELLO, f"protocol {hello['proto']}: this server speaks {P.PROTO}; update simbici")
                return ws

            def send(m: dict) -> None:
                if queue.qsize() >= WS_QUEUE:
                    asyncio.ensure_future(ws.close(code=1013, message=b"too slow"))
                    raise RuntimeError("websocket too slow")
                queue.put_nowait(m)

            async def write():
                while True:
                    m = await queue.get()
                    await ws.send_str(json.dumps(m, separators=(",", ":")))

            eid, rid = hello["event_id"], hello["rider_id"]
            credential = ""
            if rid is not None and self.auth.kind == "accounts":
                # a rider's sign-in is asked again on every hello (not from the cache): a
                # disabled account can't come back to a race. A hello without one is refused
                # (else leaving it out would skip this and the check at the gun). The cheap,
                # local checks (its shape, the entry and its token) come first, and each
                # address has only so many sign-in checks a minute: the accounts service is
                # not asked on behalf of anyone who sends a hello.
                credential = bearer(hello)
                if not credential or not SIGN_IN_SHAPE.match(credential):
                    self._strike(ip)
                    await refuse(P.WS_BAD_TOKEN, "sign in with your simbici account to race on this server "
                                                 "(update simbici if it doesn't ask you to)")
                    return ws
                try:
                    self._entrant(self._event(eid), rid, hello["token"])
                except RaceError as e:
                    self._strike(ip)
                    await refuse(P.WS_NO_EVENT if e.status == 404 and "signed" not in e.message else P.WS_BAD_TOKEN,
                                 e.message)
                    return ws
                if not self._allow(self._sign_in_checks, ip, SIGN_IN_CHECKS_PER_MIN, 60.0):
                    await refuse(1013, "too many sign-in checks from this address: try again in a minute")
                    return ws
                try:
                    ident = await self.identify(hello, fresh=True)
                except RaceError as e:
                    if e.status != 503:
                        self._strike(ip)
                        await refuse(P.WS_BAD_TOKEN, e.message)
                        return ws
                    log.warning("event %s: rider %s's sign-in not checked (%s)", eid, rid, e.message)
                else:
                    if ident is None or ident.id != rid:
                        self._strike(ip)
                        await refuse(P.WS_BAD_TOKEN, "that sign-in is not this rider's")
                        return ws
            try:
                unsubscribe = self.subscribe(
                    eid, send, rid, hello["token"],
                    on_replaced=lambda: asyncio.ensure_future(
                        ws.close(code=P.WS_REPLACED, message=b"connected again from another simbici")),
                    route_hash=hello.get("route_hash"),
                    on_route_changed=lambda: asyncio.ensure_future(
                        ws.close(code=P.WS_ROUTE_MISMATCH, message=b"the race's route changed")),
                    credential=credential, client=hello["client"],
                    on_refused=lambda: asyncio.ensure_future(
                        ws.close(code=P.WS_BAD_TOKEN, message=b"your account can't race on this server")))
            except RaceError as e:
                code = {404: P.WS_NO_EVENT, 403: P.WS_BAD_TOKEN, 412: P.WS_ROUTE_MISMATCH}.get(e.status, 1013)
                if e.status == 404 and rid is not None and "signed" in e.message:
                    code = P.WS_BAD_TOKEN       # an unknown rider is a bad credential
                await refuse(code, e.message)
                return ws
            writer = asyncio.get_running_loop().create_task(write())
            last_state = 0.0
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    d = json.loads(msg.data)
                except ValueError:
                    continue
                kind = d.get("type") if isinstance(d, dict) else None
                if kind == "state" and rid is not None:
                    now = time.monotonic()
                    if now - last_state < MIN_STATE_GAP_S:
                        continue
                    last_state = now
                    self.rider_state(eid, rid, d.get("rider"))
                elif kind == "ping":
                    try:
                        c = float(d.get("c"))
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if math.isfinite(c):
                        send({"type": "pong", "c": c, "s": round(self.clock(), 4)})
                elif kind == "say" and rid is not None:
                    try:
                        self.say(eid, rid, d.get("preset"))
                    except RaceError as e:
                        send({"type": "error", "message": e.message})
                elif kind == "withdraw" and rid is not None:
                    try:
                        self._withdraw(self._event(eid), rid)
                    except RaceError as e:
                        send({"type": "error", "message": e.message})
        finally:
            if unsubscribe:
                unsubscribe()
            if writer:
                # let what is queued go out (e.g. a final error), then stop
                for _ in range(20):
                    if queue.empty() or ws.closed:
                        break
                    await asyncio.sleep(0.01)
                writer.cancel()
            self._sockets.discard(ws)
            self._per_ip[ip] -= 1
            if not self._per_ip[ip]:
                del self._per_ip[ip]
        return ws


def run_race_server(host: str = "0.0.0.0", port: int = 8768, data_dir: Optional[Path] = None,
                    profile_store: str = "json", create_key: str = "", trust_proxy: bool = False,
                    auth: str = "rider-key", accounts_url: str = "", introspect_key: str = "",
                    config_path: Optional[Path] = None, organisers: Optional[list] = None,
                    admin_key: str = "", admins: Optional[list] = None, public_url: str = "",
                    require_route_hash: bool = False) -> None:
    """``simbici race-server``: data_dir defaults to config.home()/"race-server";
    profile_store as profiles.load_store (with home = data_dir). ``auth``: "rider-key" or
    "accounts" (with ``accounts_url`` and ``introspect_key``). ``config_path``: a JSON file
    of policy.Policy settings; ``organisers`` are added to its list. The admin pages
    (admin.py): ``admin_key`` (rider-key servers) or ``admins`` (account ids, accounts
    servers, with ``public_url``). ``require_route_hash``: refuse riders whose simbici sends
    no route fingerprint (RaceHub)."""
    from aiohttp import web
    from .. import config
    from .auth import make_authenticator
    from .profiles import load_store
    data_dir = Path(data_dir) if data_dir else config.home() / "race-server"
    data_dir.mkdir(parents=True, exist_ok=True)
    policy = Policy.load(config_path)
    policy.organisers = list(dict.fromkeys(policy.organisers + list(organisers or [])))
    authn = make_authenticator(auth, data_dir, accounts_url, introspect_key)
    hub = RaceHub(data_dir, load_store(profile_store, home=data_dir), create_key=create_key,
                  trust_proxy=trust_proxy, auth=authn, policy=policy, accounts_url=accounts_url,
                  require_route_hash=require_route_hash)
    from .admin import RaceAdmin
    admin = RaceAdmin(hub, key=admin_key if auth != "accounts" else "", admins=admins or [], public_url=public_url)
    print(f"simbici race server on {host}:{port}, data in {data_dir}  (put it behind HTTPS: see docs/race-server.md)")
    print(f"  riders identify with {'simbici accounts at ' + accounts_url if auth == 'accounts' else 'rider keys'}")
    if require_route_hash:
        print("  riders' simbicis must send the route fingerprint (--require-route-hash)")
    if not create_key and not policy.organisers:
        print("  nobody can add public calendar events: pass --create-key or --organiser (riders can still "
              "make private rides)")
    if admin.enabled:
        print(f"  admin pages at /admin ({'admin key' if admin.mode == 'key' else 'accounts ' + ', '.join(admin.admins)})")
    elif auth == "accounts" and admin_key:
        print("  the admin key is not used with --auth accounts: list admins with --admin ACCOUNT_ID")
    web.run_app(hub.app(), host=host, port=port, print=None)
