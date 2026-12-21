"""Who may talk to simbici's local server (server.py), beyond the PIN of ``serve --lan``.

The server trusts this computer (loopback peers) without a sign-in, so it must make sure a
request really comes from simbici's own page and not from some other web site the rider
has open in the same browser:

* **Host** (DNS rebinding): a page on ``attacker.example`` that re-resolves its name to
  127.0.0.1 would be same-origin with simbici. Browsers always send the name they used,
  so only IP addresses, ``localhost`` and this computer's own names are accepted
  (421 otherwise). Under ``--lan`` any IP address of this computer is fine; extra names
  (a DNS name you gave the computer) go in ``SIMBICI_ALLOWED_HOSTS``, comma separated.
* **Origin** (cross-site requests, WebSockets): a state-changing request (POST, PUT,
  DELETE, ...) and every WebSocket upgrade must come from simbici's own origin when the
  browser says where it comes from (``Origin`` / ``Sec-Fetch-Site``); other programs
  (another rider's simbici joining a group ride, scripts) send neither and are let through.
* **Content-Type** (CSRF with "simple" requests): bodies must be JSON
  (``application/json``) or a file upload (``multipart/form-data``, also checked by Origin);
  only the PIN form at /login posts a classic form, and only a backup restore sends a raw .zip.
* **Login attempts** (``serve --lan``): wrong PINs and group codes are limited per address
  and overall, and an attempt is counted *before* the request body is read, so many requests
  sent at once can't all pass the check.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import time
from typing import Optional
from urllib.parse import urlsplit

from .names import env

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
BODY_TYPES = frozenset({"application/json", "multipart/form-data"})
FORM_PATHS = frozenset({"/login"})          # the PIN page's own <form>
# endpoints that take a raw file as the body (types a browser must preflight cross-site)
RAW_BODY = {"/api/restore/preview": frozenset({"application/zip", "application/x-zip-compressed",
                                               "application/octet-stream"})}

# serve --lan sign-in: wrong PINs / group codes per address, and from everyone
IP_FAILS = 5
GLOBAL_FAILS = 30
WINDOW_S = 300.0


def host_name(host: str) -> Optional[str]:
    """The name part of a Host header or URL netloc ("[::1]:8765" -> "::1"), lower case."""
    try:
        name = urlsplit("//" + (host or "")).hostname
    except ValueError:
        return None
    return name.rstrip(".") if name else None


def host_port(host: str, default: int = 80) -> Optional[int]:
    try:
        return urlsplit("//" + (host or "")).port or default
    except ValueError:
        return None


def own_names() -> set[str]:
    """This computer's own names (Linux maps the hostname to 127.0.1.1) and the extra names
    in SIMBICI_ALLOWED_HOSTS."""
    names = {"localhost"}
    try:
        h = socket.gethostname().lower().rstrip(".")
        if h:
            names |= {h, h.split(".")[0], h.split(".")[0] + ".local"}
    except OSError:
        pass
    names |= {n.strip().lower().rstrip(".") for n in env("ALLOWED_HOSTS", "").split(",") if n.strip()}
    return names


def host_allowed(name: Optional[str], lan: bool) -> bool:
    """A Host name simbici answers to: loopback addresses and localhost always, any IP
    address of this computer under --lan, this computer's own names."""
    if not name:
        return False
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return name in own_names()
    return ip.is_loopback or lan


def origin_allowed(request, lan: bool) -> bool:
    """The request comes from simbici's own page (or from no page at all)."""
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None and site not in ("same-origin", "none"):
        return False
    origin = request.headers.get("Origin")
    if origin is None:
        return True          # not a browser page: another simbici, a script
    u = urlsplit(origin)
    if u.scheme not in ("http", "https") or not u.netloc:
        return False         # "null" (sandboxed frames, file://) and the like
    if u.netloc.lower() == request.host.lower():
        return True
    # simbici's other own origins: http://127.0.0.1:P and http://localhost:P are the same app
    try:
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        return False
    return port == host_port(request.host) and host_allowed(host_name(u.netloc), lan)


def check(request, lan: bool) -> Optional[tuple[int, str]]:
    """Why ``request`` must be refused, as (status, text), or None when it may go on."""
    if not host_allowed(host_name(request.host), lan):
        return 421, "simbici only answers to 127.0.0.1, localhost or this computer's own address"
    upgrade = request.headers.get("Upgrade", "").lower() == "websocket"
    if request.method not in SAFE_METHODS or upgrade:
        if not origin_allowed(request, lan):
            return 403, "cross-site requests are not allowed"
    if request.method not in SAFE_METHODS and request.body_exists:
        ctype = request.content_type
        if (ctype not in BODY_TYPES and ctype not in RAW_BODY.get(request.path, ())
                and not (request.path in FORM_PATHS and ctype == "application/x-www-form-urlencoded")):
            return 415, "send JSON (Content-Type: application/json)"
    return None


def client_address(request, behind_proxy: bool) -> str:
    """The network address a request comes from, on the public services (accounts, race server,
    relay). Behind exactly one trusted proxy it is the last ``X-Forwarded-For`` entry, the one
    that proxy added; earlier ones come from the client and can be anything. Some proxies
    (HAProxy) add theirs as a header line of its own after the client's, so every line counts."""
    ip = ""
    if behind_proxy:
        ip = ",".join(request.headers.getall("X-Forwarded-For", ())).rpartition(",")[2].strip()
    ip = ip or request.remote or "?"
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    return str(getattr(a, "ipv4_mapped", None) or a)      # ::ffff:203.0.113.9 is 203.0.113.9


def limit_key(ip: str) -> str:
    """What the per-address limits count: an IPv4 address, or the /64 network of an IPv6 one.
    One home or rented server gets a whole /64, so a limit on single IPv6 addresses would
    give it 2^64 sets of tries."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    return ip if a.version == 4 else str(ipaddress.IPv6Network((int(a) >> 64 << 64, 64)))


class Attempts:
    """Sign-in attempts under ``serve --lan``. ``take`` counts an attempt at once, before
    anything is awaited, and ``ok`` gives it back when it succeeded: so N requests sent
    together are N attempts, however slowly their bodies arrive."""

    def __init__(self, per_ip: int = IP_FAILS, overall: int = GLOBAL_FAILS, window: float = WINDOW_S):
        self.per_ip, self.overall, self.window = per_ip, overall, window
        self.by_ip: dict[str, list[float]] = {}
        self.all: list[float] = []

    def _prune(self, ip: str) -> list[float]:
        t = time.monotonic()
        self.all = [a for a in self.all if t - a < self.window]
        recent = [a for a in self.by_ip.get(ip, []) if t - a < self.window]
        if recent:
            self.by_ip[ip] = recent
        else:
            self.by_ip.pop(ip, None)
        return recent

    def blocked(self, ip: str) -> bool:
        return len(self._prune(ip)) >= self.per_ip or len(self.all) >= self.overall

    def take(self, ip: str) -> Optional[float]:
        """Count one attempt from ``ip`` (None, and nothing counted, when it is locked out)."""
        if self.blocked(ip):
            return None
        stamp = time.monotonic()
        self.by_ip.setdefault(ip, []).append(stamp)
        self.all.append(stamp)
        return stamp

    def ok(self, ip: str, stamp: float) -> None:
        """The attempt was right: forget it, and this address's earlier misses."""
        self.by_ip.pop(ip, None)
        try:
            self.all.remove(stamp)
        except ValueError:
            pass

    def clear(self) -> None:
        self.by_ip.clear()
        self.all.clear()
