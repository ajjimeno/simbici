"""Group rides, on the local network or over the internet.

On a local network one simbici is the host (started with ``simbici serve --lan``): it keeps
the list of riders. Every other rider runs simbici on their own computer, with their own
trainer, and joins the host with its address and group code.

Over the internet a relay (``simbici relay``, on any server with a public address) plays the
host for any number of separate rides, each found by a long random room code: one rider starts
an online ride, which makes the code, and the others join with the relay's address and that
code. The route each rider is on is passed through the relay so the others can copy it. Each simbici sends where its rider is a few times a second and
gets everyone back; riders on the same route then see each other on the road. Only positions
and the numbers on the rider list are shared: no rides, settings or devices.

Same road: each rider's state carries ``route_hash``, the route.route_fingerprint of the
route they ride. Riders count as on the same road when their fingerprints match (by route
id only when one of them has none, as older simbicis). "Ride with" copies the other
rider's route when ours differs, checks its fingerprint and keeps it as a separate local
route "<name> (group copy)" (route.save_copy). A relay keeps routes by fingerprint and
``GET /api/routes/{id}?hash=`` picks the one asked for.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from typing import Callable, Optional

import aiohttp

from . import names, netguard
from .look import clean_look
from .route import ROUTE_HASH, route_fingerprint

log = logging.getLogger("simbici.group")

SEND_EVERY = 0.5     # seconds between position updates
STALE_S = 10.0       # a rider not heard from for this long has left
CODE_HEADER = "X-Simbici-Group"   # the group code: opens only the group socket and routes
# (read with names.first, sent as names.wire: older relays and hosts still get the name they know)

_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_ROUTE_ID = re.compile(r"^[a-f0-9]{6,32}$")
MAX_POINTS = 200_000       # a 1,000 km route at the 5 m resampling step
_STATES = {"menu", "ready", "riding", "paused", "finished"}


def clean(r: dict) -> Optional[dict]:
    """Validate one rider's state as received from the network (never trust it as is)."""
    if not isinstance(r, dict) or not _ID.match(str(r.get("id", ""))):
        return None

    def num(k, lo, hi, nd=1):
        try:
            v = float(r.get(k) or 0)
        except (TypeError, ValueError, OverflowError):
            return 0
        if v != v:   # NaN
            return 0
        return round(min(hi, max(lo, v)), nd)

    route = str(r.get("route_id") or "")
    return {
        "id": str(r["id"]),
        "name": (str(r.get("name") or "").strip() or "Rider")[:24],
        "route_id": route if re.fullmatch(r"[a-f0-9]{6,32}", route) else None,
        "route_name": str(r.get("route_name") or "")[:80],
        "route_hash": str(r["route_hash"]) if ROUTE_HASH.match(str(r.get("route_hash") or "")) else None,
        "out_and_back": bool(r.get("out_and_back")),
        "state": r["state"] if isinstance(r.get("state"), str) and r["state"] in _STATES else "menu",
        "distance": num("distance", 0, 1e6),
        "speed_kmh": num("speed_kmh", 0, 150),
        "power": int(num("power", 0, 3000, 0)),
        "wkg": num("wkg", 0, 40, 2),
        "elapsed": num("elapsed", 0, 1e6, 0),
        "age": num("age", 0, 30, 2),    # seconds since the host heard from this rider
        # how they look on the road (validated key by key; None: the app picks a kit)
        "look": clean_look(r["look"]) if isinstance(r.get("look"), dict) and r["look"] else None,
        "cheer": clean_cheer(r.get("cheer")),
    }


def clean_cheer(c) -> Optional[dict]:
    """The last thumbs-up a rider gave: to whom, and a count that goes up by one with each
    (the one cheered sees it once, when the count moves on)."""
    if not isinstance(c, dict) or not _ID.match(str(c.get("to", ""))):
        return None
    n = c.get("n")
    if isinstance(n, bool) or not isinstance(n, int) or not 0 < n <= 1_000_000:
        return None
    return {"to": str(c["to"]), "n": n}


def same_route(a: dict, b: dict) -> bool:
    """Two riders (``clean`` dicts or alike) on the same road: equal fingerprints, or equal
    route ids when either has no fingerprint (an older simbici)."""
    ha, hb = a.get("route_hash"), b.get("route_hash")
    if ha and hb:
        return ha == hb
    return bool(a.get("route_id")) and a.get("route_id") == b.get("route_id")


def clean_route(d) -> Optional[dict]:
    """Validate a route received from another simbici or a relay: only the fields a ride
    needs, every number finite and every coordinate on the globe."""
    if not isinstance(d, dict) or not _ROUTE_ID.match(str(d.get("id", ""))):
        return None
    pts, dem = d.get("points"), d.get("ele_dem")
    if not isinstance(pts, list) or not 2 <= len(pts) <= MAX_POINTS:
        return None
    try:
        points = []
        for p in pts:
            lat, lon, ele, dist = (float(v) for v in p[:4])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180 and -500 <= ele <= 9000 and 0 <= dist <= 5e6):
                return None
            points.append([lat, lon, ele, dist])
        if dem is not None:
            dem = [float(v) for v in dem]
            if len(dem) != len(points) or not all(-500 <= v <= 9000 for v in dem):
                return None
        dist_m, ascent = float(d.get("distance_m") or points[-1][3]), float(d.get("ascent_m") or 0)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if not (0 <= dist_m <= 5e6 and 0 <= ascent <= 1e6):
        return None
    return {"id": d["id"], "name": (str(d.get("name") or "").strip() or "Shared route")[:120],
            "distance_m": round(dist_m, 1), "ascent_m": round(ascent, 1), "loop": bool(d.get("loop")),
            "has_gpx_elevation": bool(d.get("has_gpx_elevation")), "points": points, "ele_dem": dem}


def draft_saving(gaps: list[float]) -> float:
    """Fraction of air drag saved by riding behind others, from the gaps (m) to the riders
    ahead. About 30% on a wheel, a fifth at 3 m, nearly nothing past 15 m (wind-tunnel and
    track measurements); a second rider ahead adds a little more, as in a paceline."""
    s = sorted(0.31 * math.exp(-(g - 0.5) / 4.5) for g in gaps if 0.2 < g < 15.0)
    if not s:
        return 0.0
    return min(0.45, s[-1] + (0.15 * s[-2] if len(s) > 1 else 0.0))


def extrapolate(r: dict, extra: float = 0.0) -> dict:
    """Where a rider is now, from where they were `age + extra` seconds ago."""
    if r.get("state") != "riding":
        return r
    return {**r, "distance": round(r["distance"] + r["speed_kmh"] / 3.6 * (r.get("age", 0) + extra), 1)}


class GroupHub:
    """The host's list of riders (the host's own rider included)."""

    def __init__(self, own_id: str = ""):
        self.own_id = own_id
        self._riders: dict[str, tuple[float, dict]] = {}
        self._owner: dict[str, object] = {}    # rider id -> the connection speaking for it

    def update(self, rider: dict) -> None:
        r = clean(rider)
        if r:
            self._riders[r["id"]] = (time.monotonic(), r)

    def remove(self, rid: str) -> None:
        self._riders.pop(rid, None)
        self._owner.pop(rid, None)

    def riders(self) -> list[dict]:
        now = time.monotonic()
        for rid in [k for k, (t, _) in self._riders.items() if now - t > STALE_S]:
            del self._riders[rid]
        return [{**r, "age": round(now - t, 2)} for t, r in self._riders.values()]

    async def serve(self, ws, on_route: Optional[Callable[[dict], None]] = None) -> None:
        """One joined simbici, on the host's /api/group/ws socket (or a relay room's).
        `on_route` takes the routes riders share (a relay keeps them for the others)."""
        ids: set[str] = set()

        async def pump():
            while not ws.closed:
                await ws.send_str(json.dumps({"type": "riders", "riders": self.riders()}))
                await asyncio.sleep(SEND_EVERY)

        task = asyncio.get_running_loop().create_task(pump())
        try:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    d = json.loads(msg.data)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("type") == "route" and on_route and ids:
                    route = clean_route(d.get("route"))
                    if route:
                        on_route(route)
                elif isinstance(d, dict) and d.get("type") == "state":
                    r = clean(d.get("rider"))
                    # one connection speaks for one rider, never for the host's own
                    if r and (not ids or r["id"] in ids) and r["id"] != self.own_id:
                        ids.add(r["id"])
                        self._owner[r["id"]] = ws    # a reconnect takes over from its old socket
                        self.update(r)
        finally:
            task.cancel()
            for rid in ids:
                if self._owner.get(rid) is ws:
                    self.remove(rid)


def host_url(address: str) -> str:
    """Where to reach a host or relay.

    A computer on the local network ('192.168.1.20', 'mypc.local', '192.168.1.20:8765') is
    plain http on simbici's port; an internet name ('relay.example.org') is https; a full
    URL is kept as it is."""
    a = address.strip().rstrip("/")
    if re.match(r"^(https?|wss?)://", a):
        return re.sub(r"^ws", "http", a)
    host, _, port = a.partition(":")
    local = (re.fullmatch(r"[\d.]+|\[?[0-9a-fA-F:]+\]?", host) or "." not in host
             or host.endswith((".local", ".lan", ".home", ".internal")))
    if port or local:
        return f"http://{host}:{port or 8765}"
    return "https://" + host


class GroupLink:
    """This simbici joined to a host: send our rider, receive everyone."""

    def __init__(self, address: str, code: str, me: Callable[[], dict],
                 route: Optional[Callable[[str], Optional[dict]]] = None, online: bool = False):
        self.base = host_url(address)
        self.code = code
        self.me = me
        self.route = route       # our route by id, to share through a relay
        self.online = online     # we started this ride on a relay (and show its code)
        self.status = "connecting"     # connecting | connected | bad_code | unreachable
        self.error = ""
        self.riders: list[dict] = []
        self._heard = 0.0
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None

    def current(self) -> list[dict]:
        """The riders as the host last told us, moved on to where they should be by now."""
        since = time.monotonic() - self._heard
        return [extrapolate(r, since) for r in self.riders] if since < STALE_S else []

    async def _run(self) -> None:
        while True:
            try:
                async with aiohttp.ClientSession(headers={names.wire(CODE_HEADER): self.code}) as http:
                    async with http.ws_connect(self.base + "/api/group/ws", heartbeat=30,
                                               timeout=aiohttp.ClientWSTimeout(ws_close=5)) as ws:
                        self.status, self.error = "connected", ""
                        log.info("joined the group ride at %s", self.base)
                        sender = asyncio.get_running_loop().create_task(self._send(ws))
                        try:
                            async for msg in ws:
                                if msg.type != aiohttp.WSMsgType.TEXT:
                                    continue
                                d = json.loads(msg.data)
                                if d.get("type") == "riders":
                                    self.riders = [r for r in map(clean, d.get("riders") or []) if r]
                                    self._heard = time.monotonic()
                        finally:
                            sender.cancel()
            except asyncio.CancelledError:
                raise
            except aiohttp.WSServerHandshakeError as e:
                if e.status in (401, 403):
                    self.status = "bad_code"
                    self.error = ("Wrong group code" if e.status == 401 else
                                  "The host must be started with `simbici serve --lan`")
                    log.warning("group ride: %s", self.error)
                    return
                self.status, self.error = "unreachable", f"host answered {e.status}"
            except Exception as e:
                self.status, self.error = "unreachable", str(e) or type(e).__name__
            self.riders = []
            await asyncio.sleep(3)
            self.status = "connecting"

    async def _send(self, ws) -> None:
        shared: set[str] = set()     # routes already sent on this connection
        while not ws.closed:
            try:
                me = self.me()
                await ws.send_str(json.dumps({"type": "state", "rider": me}))
                rid = me.get("route_id")
                if self.route and rid and rid not in shared and me.get("state") != "menu":
                    shared.add(rid)
                    data = self.route(rid)
                    if data:
                        await ws.send_str(json.dumps({"type": "route", "route": data}, separators=(",", ":")))
            except Exception:
                return
            await asyncio.sleep(SEND_EVERY)

    async def fetch_route(self, rid: str, route_hash: Optional[str] = None) -> dict:
        """Copy one of the host's routes (so every rider rides the same road). The caller
        checks ``route_hash``; a relay uses it to pick the right one of routes with that id."""
        if not re.fullmatch(r"[a-f0-9]{6,32}", rid):
            raise KeyError(rid)
        q = {"hash": route_hash} if route_hash and ROUTE_HASH.match(route_hash) else None
        async with aiohttp.ClientSession(headers={names.wire(CODE_HEADER): self.code}) as http:
            async with http.get(f"{self.base}/api/routes/{rid}", params=q,
                                timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status != 200:
                    raise KeyError(rid)
                data = await r.json()
        data = clean_route(data)
        if data is None or data["id"] != rid:
            raise KeyError(rid)
        return data


# --------------------------------------------------------------------------- relay --
ROOM_RE = re.compile(r"^[A-Z0-9]{8,32}$")
ROOM_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"    # no 0/O or 1/I to misread


def new_room_code() -> str:
    """Ten characters (50 bits): too many to guess, short enough to read out."""
    import secrets
    c = "".join(secrets.choice(ROOM_ALPHABET) for _ in range(10))
    return f"{c[:5]}-{c[5:]}"


def room_key(code: str) -> Optional[str]:
    k = re.sub(r"[\s-]", "", code or "").upper()
    return k if ROOM_RE.match(k) else None


class Room:
    """One relay room: its riders (a GroupHub) and the routes they shared. Routes are kept
    as their compact JSON (a few MB for the longest; Python lists of the points would take
    several times that), at most ROUTES_PER_ROOM and ROUTE_BYTES_PER_ROOM of them."""

    def __init__(self, relay: Optional["Relay"] = None):
        self.hub = GroupHub()
        self.routes: dict[str, tuple[str, bytes]] = {}     # fingerprint -> (route id, JSON)
        self.route_bytes = 0
        self.relay = relay
        self.sockets = 0
        self.empty_since: Optional[float] = time.monotonic()
        self.used = time.monotonic()

    def keep_route(self, route: dict) -> None:
        """Kept by fingerprint: two riders' different routes with one id are both kept."""
        key = route_fingerprint(route)
        raw = json.dumps(route, separators=(",", ":")).encode()
        self._drop(key)
        if len(raw) > Relay.ROUTE_BYTES_PER_ROOM:
            return
        self.routes[key] = (route["id"], raw)
        self._grew(len(raw))
        self.used = time.monotonic()
        while len(self.routes) > Relay.ROUTES_PER_ROOM or self.route_bytes > Relay.ROUTE_BYTES_PER_ROOM:
            self._drop(next(iter(self.routes)))
        if self.relay is not None:
            self.relay._trim_routes()

    def _grew(self, n: int) -> None:
        self.route_bytes += n
        if self.relay is not None:
            self.relay.route_bytes += n

    def _drop(self, key: str) -> None:
        old = self.routes.pop(key, None)
        if old is not None:
            self._grew(-len(old[1]))

    def drop_oldest(self) -> bool:
        if not self.routes:
            return False
        self._drop(next(iter(self.routes)))
        return True

    def clear(self) -> None:
        while self.drop_oldest():
            pass

    def find_route(self, rid: str, route_hash: Optional[str] = None) -> Optional[bytes]:
        """The route (its JSON) with that fingerprint (and id), or without one the latest
        with the id."""
        if route_hash:
            r = self.routes.get(route_hash)
            return r[1] if r is not None and r[0] == rid else None
        return next((raw for i, raw in reversed(list(self.routes.values())) if i == rid), None)


class Relay:
    """Group rides over the internet: many separate rooms, each one a GroupHub.

    It speaks the same two requests as a simbici hosting on its network
    (``/api/group/ws`` and ``GET /api/routes/{id}``, with the room code in place of the group
    code), so joining either is the same. It stores nothing on disk: a room, its riders and
    its routes live in memory and go a while after the last rider leaves.

    Memory is bounded: routes per room (count and bytes) and in all (the least recently
    used room's oldest route goes first, empty rooms before rooms in use); new rooms per
    address per hour; and when the relay is full the longest-empty room makes way."""

    MAX_ROOMS = 2000
    RIDERS_PER_ROOM = 60
    ROUTES_PER_ROOM = 8
    ROUTE_BYTES_PER_ROOM = 12 * 1024 * 1024     # two of the longest routes (1,000 km)
    ROUTE_BYTES_TOTAL = 512 * 1024 * 1024
    PER_ADDRESS = 16          # open sockets from one address (a club behind one router)
    ROOMS_PER_ADDRESS = 30    # new rooms one address may open an hour
    EMPTY_ROOM_S = 900.0      # an empty room is kept this long for reconnects ...
    EMPTY_ROUTES_S = 300.0    # ... its routes this long

    def __init__(self, trust_proxy: bool = False):
        self.rooms: dict[str, Room] = {}
        self.per_ip: dict[str, int] = {}
        self.made: dict[str, list[float]] = {}      # address -> when it opened rooms (the last hour)
        self.route_bytes = 0
        self.trust_proxy = trust_proxy

    def _ip(self, request) -> str:
        """What this relay's limits count: the rider's address (an IPv6 one's /64 network)."""
        return netguard.limit_key(netguard.client_address(request, self.trust_proxy))

    def _sweep(self) -> None:
        now = time.monotonic()
        for k, r in list(self.rooms.items()):
            if r.sockets == 0 and r.empty_since:
                if now - r.empty_since > self.EMPTY_ROOM_S:
                    r.clear()
                    del self.rooms[k]
                elif now - r.empty_since > self.EMPTY_ROUTES_S:
                    r.clear()
        for ip in [ip for ip, ts in self.made.items() if not ts or now - ts[-1] > 3600]:
            del self.made[ip]

    def _trim_routes(self) -> None:
        """Over ROUTE_BYTES_TOTAL: drop routes, empty rooms' first, then the least recently used."""
        while self.route_bytes > self.ROUTE_BYTES_TOTAL:
            have = [r for r in self.rooms.values() if r.routes]
            if not have:
                break
            victim = min(have, key=lambda r: (r.sockets > 0, r.used))
            victim.drop_oldest()

    def _room_allowed(self, ip: str) -> bool:
        now = time.monotonic()
        ts = [t for t in self.made.get(ip, []) if now - t < 3600]
        if len(ts) >= self.ROOMS_PER_ADDRESS:
            self.made[ip] = ts
            return False
        ts.append(now)
        self.made[ip] = ts
        return True

    async def ws(self, request):
        from aiohttp import web
        key = room_key(names.first(request.headers, CODE_HEADER, ""))
        if key is None:
            raise web.HTTPUnauthorized(text="room codes are 10 letters and digits, e.g. ABCDE-FGH23")
        self._sweep()
        ip = self._ip(request)
        room = self.rooms.get(key)
        if room is None:
            empty = [(r.empty_since, k) for k, r in self.rooms.items() if r.sockets == 0 and r.empty_since]
            if len(self.rooms) >= self.MAX_ROOMS and not empty:
                raise web.HTTPServiceUnavailable(text="the relay is full")
            if not self._room_allowed(ip):
                raise web.HTTPTooManyRequests(text="too many new rides from this address: try again later")
            if len(self.rooms) >= self.MAX_ROOMS:
                self.rooms.pop(min(empty)[1]).clear()       # the longest empty makes way
            room = self.rooms[key] = Room(self)
        if room.sockets >= self.RIDERS_PER_ROOM or self.per_ip.get(ip, 0) >= self.PER_ADDRESS:
            raise web.HTTPTooManyRequests(text="too many riders")
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=8 * 1024 * 1024)
        await ws.prepare(request)
        room.sockets += 1
        room.empty_since = None
        room.used = time.monotonic()
        self.per_ip[ip] = self.per_ip.get(ip, 0) + 1
        try:
            await room.hub.serve(ws, on_route=room.keep_route)
        finally:
            room.sockets -= 1
            if room.sockets == 0:
                room.empty_since = time.monotonic()
            self.per_ip[ip] -= 1
            if not self.per_ip[ip]:
                del self.per_ip[ip]
        return ws

    async def route(self, request):
        from aiohttp import web
        key = room_key(names.first(request.headers, CODE_HEADER, ""))
        room = self.rooms.get(key) if key else None
        r = room.find_route(request.match_info["rid"], request.query.get("hash") or None) if room else None
        if r is None:
            raise web.HTTPNotFound()
        return web.Response(body=r, content_type="application/json")

    async def index(self, request):
        from aiohttp import web
        return web.Response(text=f"simbici relay: {len(self.rooms)} rooms, {sum(r.sockets for r in self.rooms.values())} riders\n")

    def app(self):
        from aiohttp import web
        app = web.Application(client_max_size=1024 ** 2)
        app.router.add_get("/", self.index)
        app.router.add_get("/api/group/ws", self.ws)
        app.router.add_get(r"/api/routes/{rid:[a-f0-9]{6,32}}", self.route)
        return app


def run_relay(host: str = "0.0.0.0", port: int = 8766, trust_proxy: bool = False) -> None:
    from aiohttp import web
    print(f"simbici relay on {host}:{port}  (put it behind HTTPS: see docs/race-server.md)")
    web.run_app(Relay(trust_proxy).app(), host=host, port=port, print=None)
