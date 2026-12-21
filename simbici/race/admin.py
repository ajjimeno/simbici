"""The race server's admin pages (``/admin``): the server's operators look after it from a
browser instead of editing ``moderation.json`` (docs/racing.md, "Admin pages").

Pages (server-rendered HTML, no script; every value through ``esc``): a dashboard (live
races, riders connected, bots vs the caps, upcoming events), every event (private and
hidden ones too) with hide / cancel / remove or ban a rider, results under review (clear or
disqualify), server bans by rider id or address with a reason and an optional expiry,
organisers, the effective limits (read-only), and the moderation log.

Who is an admin:

- ``--auth accounts``: the simbici accounts listed with ``--admin acct-<n>``. Signing in
  is a round trip to the accounts service through its connect flow: the browser goes to
  ``{accounts}/connect/simbici?redirect_uri={--public-url}/admin/callback&state=S``, the
  rider approves there (the accounts service only allows a callback listed in its
  ``SIMBICI_ACCOUNTS_SERVER_CALLBACKS``, and only for an account with two-step login and a
  login fresher than 15 minutes), and this server trades the one-time code at
  ``/api/connect/token`` for the account's id. A server callback's code makes no app token:
  nothing long-lived is created, and nothing is left to leak.
- ``--auth rider-key``: whoever knows the admin key (``--admin-key`` or
  ``SIMBICI_RACE_ADMIN_KEY``, at least 24 characters), compared in constant time.

Either way the browser then holds a random admin session cookie (HttpOnly, SameSite=Strict,
``__Host-`` over https, 30 minutes). The server keeps only its sha256, with the admin, the
CSRF token and the expiry, in ``<data>/admin_sessions.json`` (mode 600), so a restart
does not sign admins out. On loading, expired sessions are dropped, and so are all of them
when the admin key changed (the file keeps a hash of it) or the sign-in kind changed, and
an account's when it is no longer in ``--admin``. Every form carries the session's CSRF token. Logins are rate limited per address;
every sign-in and every action goes to the moderation log with the admin's id.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from html import escape
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

from .. import names, netguard
from .events import STATUSES
from .policy import REVIEW_TEXT, is_address
from .profiles import PROFILE_ID

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
ADMIN_COOKIE = "simbici_race_admin"          # "__Host-simbici_race_admin" over https
CSRF_COOKIE = "simbici_race_admin_csrf"      # the login form's token, before there is a session
STATE_COOKIE = "simbici_race_admin_state"    # ties the trip to the accounts service to this browser
SESSION_TTL_S = 1800.0
SESSIONS_FILE = "admin_sessions.json"
MAX_SESSIONS = 200
LOGIN_FAILS_PER_IP = (10, 900.0)              # wrong admin keys / refused sign-ins per address
LOGIN_TRIPS_PER_IP = (30, 900.0)              # sign-in attempts of any kind per address
MIN_KEY_LEN = 24
CALLBACK_PATH = "/admin/callback"
OK_NOTES = {"hidden": "The event is hidden.", "shown": "The event is shown again.", "cancelled": "The event is cancelled.",
            "removed": "The rider was removed from the event.", "banned": "The rider was removed and banned from the event.",
            "unbanned": "The rider may sign up again.", "cleared": "The result was accepted.",
            "disqualified": "The rider was disqualified.", "ban_added": "Ban saved.", "ban_removed": "Ban lifted.",
            "org_added": "Organiser added.", "org_removed": "Organiser removed.", "nothing": "Nothing to change."}
LOG_ACTIONS = ("ban", "unban", "hide", "unhide", "event_ban", "event_unban", "event_remove", "event_cancel", "review",
               "review_clear", "review_disqualify", "organiser_add", "organiser_remove", "admin_login",
               "admin_login_failed", "admin_logout")


def esc(v: Any) -> str:
    return escape(str(v), quote=True)


def when(ts: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(float(ts)))
    except (TypeError, ValueError, OverflowError):
        return ""


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", "surrogatepass")).hexdigest()


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


class _Session:
    __slots__ = ("id", "name", "csrf", "expires")

    def __init__(self, aid: str, name: str, expires: float, csrf: str = ""):
        self.id, self.name, self.expires = aid, name, expires
        self.csrf = csrf or secrets.token_urlsafe(24)


class RaceAdmin:
    """The /admin pages of one RaceHub (see the module docstring). ``hub.admin`` is set, and
    ``hub.app()`` adds the routes."""

    def __init__(self, hub, *, key: str = "", admins: Any = (), public_url: str = "", clock=time.time):
        self.hub = hub
        self.key = key or ""
        self.admins = [a for a in (admins or []) if a]
        self.public_url = (public_url or "").rstrip("/")
        self.clock = clock
        self.mode = "accounts" if getattr(hub.auth, "kind", "") == "accounts" else "key"
        if self.mode == "key" and self.key and len(self.key) < MIN_KEY_LEN:
            raise ValueError(f"the admin key must be at least {MIN_KEY_LEN} characters")
        if self.mode == "accounts" and self.admins:
            bad = [a for a in self.admins if not a.startswith("acct-") or not PROFILE_ID.match(a)]
            if bad:
                raise ValueError(f"--admin takes account ids like acct-12, not {', '.join(bad)}")
            u = urlsplit(self.public_url)
            if u.scheme not in ("http", "https") or not u.netloc or u.path:
                raise ValueError("admins signing in with simbici accounts need --public-url "
                                 "(this server's address, like https://race.example.org)")
        self._sessions: dict = {}        # sha256(cookie) -> _Session (also in SESSIONS_FILE)
        self._fails: dict = {}           # address -> deque (hub._allow books)
        self._trips: dict = {}
        self._http = None
        self._load_sessions()
        hub.admin = self

    @property
    def enabled(self) -> bool:
        return bool(self.key) if self.mode == "key" else bool(self.admins)

    @property
    def accounts_url(self) -> str:
        return self.hub.accounts_url

    def callback_url(self) -> str:
        return self.public_url + CALLBACK_PATH

    # ---- sessions ------------------------------------------------------------------------
    @property
    def _sessions_path(self) -> Path:
        return Path(self.hub.dir) / SESSIONS_FILE

    def _who_signs_in(self) -> str:
        """What a stored session was made under: the sign-in kind and, for the admin key, a
        hash of it. A different one at start-up signs everyone out."""
        return "accounts" if self.mode == "accounts" else "key:" + _sha(names.LEGACY_NAME + " race admin key|" + self.key)   # salt kept from before the rename: sessions survive it

    def _load_sessions(self) -> None:
        try:
            doc = json.loads(self._sessions_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            log.warning("%s is damaged: admins sign in again", self._sessions_path)
            return
        if not isinstance(doc, dict) or not self.enabled or not _same(str(doc.get("who") or ""), self._who_signs_in()):
            self._save_sessions()                  # a new key or kind: nobody stays signed in
            return
        now = self.clock()
        for h, d in (doc.get("sessions") or {}).items():
            try:
                s = _Session(str(d["id"]), str(d["name"]), float(d["expires"]), str(d["csrf"]))
            except (KeyError, TypeError, ValueError):
                continue
            if len(h) != 64 or s.expires <= now or not s.csrf:
                continue
            if self.mode == "accounts" and s.id not in self.admins:
                continue                           # no longer an admin
            self._sessions[h] = s

    def _save_sessions(self) -> None:
        doc = {"who": self._who_signs_in(), "sessions": {
            h: {"id": s.id, "name": s.name, "csrf": s.csrf, "expires": s.expires} for h, s in self._sessions.items()}}
        p = self._sessions_path
        tmp = p.with_name(p.name + ".part")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(doc, f, separators=(",", ":"))
            os.replace(tmp, p)
        except OSError:
            log.exception("could not save the admin sessions (a restart signs admins out)")

    def _secure(self, request) -> bool:
        return (self.public_url.startswith("https://") or request.scheme == "https"
                or (self.hub.trust_proxy and request.headers.get("X-Forwarded-Proto", "").lower() == "https"))

    def _cookie_name(self, request) -> str:
        return ("__Host-" if self._secure(request) else "") + ADMIN_COOKIE

    def _session(self, request) -> Optional[_Session]:
        tok = names.first(request.cookies, self._cookie_name(request), "")
        if not 20 <= len(tok) <= 128:
            return None
        s = self._sessions.get(_sha(tok))
        if s is None:
            return None
        if s.expires <= self.clock():
            self._sessions.pop(_sha(tok), None)
            return None
        return s

    def _new_session(self, request, resp, aid: str, name: str) -> None:
        now = self.clock()
        for k in [k for k, s in self._sessions.items() if s.expires <= now]:
            del self._sessions[k]
        if len(self._sessions) >= MAX_SESSIONS:          # forget the oldest
            for k in sorted(self._sessions, key=lambda k: self._sessions[k].expires)[:MAX_SESSIONS // 4]:
                del self._sessions[k]
        tok = secrets.token_urlsafe(32)
        self._sessions[_sha(tok)] = _Session(aid, name, now + SESSION_TTL_S)
        self._save_sessions()
        resp.set_cookie(self._cookie_name(request), tok, max_age=int(SESSION_TTL_S), httponly=True,
                        samesite="Strict", secure=self._secure(request), path="/")
        resp.del_cookie(CSRF_COOKIE, path="/admin")

    def _end_session(self, request, resp) -> None:
        tok = names.first(request.cookies, self._cookie_name(request), "")
        if tok and self._sessions.pop(_sha(tok), None) is not None:
            self._save_sessions()
        for name in names.both(self._cookie_name(request)):     # and the one set before the rename
            resp.set_cookie(name, "", max_age=0, httponly=True, samesite="Strict", secure=self._secure(request), path="/")

    def _ip(self, request) -> str:
        return self.hub._ip(request)

    def _log(self, action: str, by: str, **kw) -> None:
        self.hub.moderation.log(action, by=by, **kw)

    @staticmethod
    def by(s: _Session) -> str:
        return f"admin {s.id}"

    # ---- responses -----------------------------------------------------------------------
    def _headers(self, resp):
        h = resp.headers
        extra = ""
        if self.mode == "accounts" and self.accounts_url:
            u = urlsplit(self.accounts_url)
            extra = f" {u.scheme}://{u.netloc}"        # the sign-in form's answer redirects there
        h["Content-Security-Policy"] = ("default-src 'none'; style-src 'self'; img-src 'self'; "
                                        f"form-action 'self'{extra}; frame-ancestors 'none'; base-uri 'none'")
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"
        h["Cache-Control"] = "no-store"
        return resp

    def _html(self, title: str, body: str, session: Optional[_Session] = None, status: int = 200):
        from aiohttp import web
        nav = ""
        if session is not None:
            links = "".join(f'<a href="{href}">{esc(label)}</a>' for href, label in (
                ("/admin", "Dashboard"), ("/admin/events", "Events"), ("/admin/reviews", "Reviews"),
                ("/admin/bans", "Bans"), ("/admin/organisers", "Organisers"), ("/admin/limits", "Limits"),
                ("/admin/log", "Log")))
            nav = (f'<nav>{links}<span class="who">{esc(session.name)} ({esc(session.id)})</span>'
                   f'<form method="post" action="/admin/logout">{self._csrf_field(session)}'
                   '<button class="quiet">Sign out</button></form></nav>')
        html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · {esc(self.hub.name)} admin</title><link rel="stylesheet" href="/admin/static/admin.css"></head>
<body><header><p class="brand">sim<span>bici</span> <small>{esc(self.hub.name)} · admin</small></p>{nav}</header>
<main><h1>{esc(title)}</h1>
{body}
</main></body></html>"""
        return self._headers(web.Response(text=html, content_type="text/html", status=status))

    @staticmethod
    def _csrf_field(s: _Session) -> str:
        return f'<input type="hidden" name="csrf" value="{esc(s.csrf)}">'

    def _post(self, s: _Session, action: str, label: str, fields: str = "", cls: str = "quiet") -> str:
        return (f'<form method="post" action="{esc(action)}" class="inline">{self._csrf_field(s)}{fields}'
                f'<button class="{esc(cls)}">{esc(label)}</button></form>')

    @staticmethod
    def _hidden(**kw) -> str:
        return "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">' for k, v in kw.items())

    @staticmethod
    def _note(request) -> str:
        text = OK_NOTES.get(request.query.get("ok", ""))
        return f'<p class="ok" role="status">{esc(text)}</p>' if text else ""

    def _message(self, title: str, text: str, status: int, session: Optional[_Session] = None):
        return self._html(title, f"<p>{esc(text)}</p>", session, status)

    # ---- the guard every admin page goes through -------------------------------------------
    def _page(self, fn):
        async def handler(request):
            from aiohttp import web
            from .hub import RaceError
            if not self.enabled:
                return self._message("Admin pages are off",
                                     "Start the race server with --admin-key (rider keys) or --admin ACCOUNT_ID "
                                     "(simbici accounts) to use them.", 404)
            s = self._session(request)
            if s is None:
                if request.method == "POST":
                    return self._message("Sign in again", "Your admin session has ended: sign in again.", 403)
                return self._redirect(("/admin/login"))
            form = None
            if request.method == "POST":
                form = await request.post()
                if not _same(str(form.get("csrf", "")), s.csrf):
                    return self._message("That form has expired", "Go back, reload the page and try again.", 403, s)
            try:
                return await fn(request, s, form)
            except RaceError as e:
                return self._message("That didn't work", e.message, e.status, s)
        return handler

    def _redirect(self, location: str):
        from aiohttp import web
        return self._headers(web.Response(status=303, headers={"Location": location}))

    def _done(self, where: str, ok: str):
        from aiohttp import web
        return self._redirect((f"{where}{'&' if '?' in where else '?'}ok={ok}"))

    # ---- signing in ------------------------------------------------------------------------
    def _login_csrf(self, request) -> tuple[str, str]:
        have = names.first(request.cookies, CSRF_COOKIE, "")
        if 20 <= len(have) <= 64:
            return have, ""
        new = secrets.token_urlsafe(24)
        return new, new

    def _login_page(self, request, error: str = "", status: int = 200):
        csrf, new = self._login_csrf(request)
        err = f'<p class="notice" role="alert">{esc(error)}</p>' if error else ""
        if self.mode == "key":
            body = f"""{err}<form method="post" action="/admin/login" class="narrow">
<input type="hidden" name="csrf" value="{esc(csrf)}">
<label for="key">Admin key</label><input id="key" name="key" type="password" autocomplete="current-password" maxlength="256" required>
<button>Sign in</button></form>
<p class="dim">The key the race server was started with (--admin-key or SIMBICI_RACE_ADMIN_KEY).</p>"""
        else:
            body = f"""{err}<p>Sign in with your simbici account at <b>{esc(self.accounts_url)}</b>. Your account
needs two-step login, and a login from the last 15 minutes.</p>
<form method="post" action="/admin/login/start" class="narrow"><input type="hidden" name="csrf" value="{esc(csrf)}">
<button>Sign in with simbici accounts</button></form>"""
        resp = self._html("Sign in", body, None, status)
        if new:
            resp.set_cookie(CSRF_COOKIE, new, httponly=True, samesite="Strict", secure=self._secure(request), path="/admin")
        return resp

    def _login_csrf_ok(self, request, form) -> bool:
        have = names.first(request.cookies, CSRF_COOKIE, "")
        return 20 <= len(have) <= 64 and _same(have, str(form.get("csrf", "")))

    async def login_form(self, request):
        from aiohttp import web
        if not self.enabled:
            return await self._page(None)(request)
        if self._session(request) is not None:
            return self._redirect(("/admin"))
        return self._login_page(request)

    def _limited(self, ip: str) -> bool:
        """Too many sign-ins (or failed ones) from this address lately."""
        allow = self.hub._allow
        ip = netguard.limit_key(ip)
        return (not allow(self._fails, ip, LOGIN_FAILS_PER_IP[0], LOGIN_FAILS_PER_IP[1], record=False)
                or not allow(self._trips, ip, *LOGIN_TRIPS_PER_IP))

    def _failed(self, ip: str, **kw) -> None:
        self.hub._allow(self._fails, netguard.limit_key(ip), 10 ** 9, LOGIN_FAILS_PER_IP[1])
        self._log("admin_login_failed", by="?", address=ip, **kw)

    async def login(self, request):
        """The admin key, posted from the sign-in form (rider-key servers)."""
        from aiohttp import web
        if not self.enabled or self.mode != "key":
            return self._message("Not here", "This race server's admins sign in with simbici accounts.", 404)
        form = await request.post()
        if not self._login_csrf_ok(request, form):
            return self._login_page(request, "That form has expired: try again.", 403)
        ip = self._ip(request)
        if self._limited(ip):
            return self._login_page(request, "Too many attempts from this address: wait 15 minutes.", 429)
        if not _same(_sha(str(form.get("key", ""))), _sha(self.key)):
            self._failed(ip)
            return self._login_page(request, "That is not the admin key.", 403)
        resp = self._redirect(("/admin"))
        self._new_session(request, resp, "admin-key", "admin")
        self._log("admin_login", by="admin admin-key", address=ip)
        return resp

    async def login_start(self, request):
        """Off to the accounts service to sign in (``--auth accounts``)."""
        from aiohttp import web
        if not self.enabled or self.mode != "accounts":
            return self._message("Not here", "This race server's admins sign in with the admin key.", 404)
        form = await request.post()
        if not self._login_csrf_ok(request, form):
            return self._login_page(request, "That form has expired: try again.", 403)
        if self._limited(self._ip(request)):
            return self._login_page(request, "Too many attempts from this address: wait 15 minutes.", 429)
        state = secrets.token_urlsafe(24)
        url = self.accounts_url + names.wire("/connect/simbici") + "?" + urlencode(   # an older service has only the old path
            {"redirect_uri": self.callback_url(), "state": state})
        resp = self._redirect((url))
        resp.set_cookie(STATE_COOKIE, state, max_age=600, httponly=True, samesite="Lax",
                        secure=self._secure(request), path="/admin")
        return resp

    async def _exchange(self, code: str) -> dict:
        """The accounts service's answer for a one-time code ({} when it refused it)."""
        import aiohttp
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
        try:
            async with self._http.post(self.accounts_url + "/api/connect/token",
                                       json={"code": code, "redirect_uri": self.callback_url()},
                                       timeout=aiohttp.ClientTimeout(total=10)) as r:
                d = await r.json(content_type=None) if r.status == 200 else {}
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            raise ConnectionError("the accounts service could not be reached") from None
        if not isinstance(d, dict):
            return {}
        if d.get("token"):          # an accounts service that made an app token anyway: end it at once
            try:
                async with self._http.post(self.accounts_url + "/api/token/revoke",
                                           headers={"Authorization": f"Bearer {d['token']}"},
                                           timeout=aiohttp.ClientTimeout(total=10)):
                    pass
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                pass
            return {}
        return d

    async def callback(self, request):
        """Back from the accounts service with a one-time code."""
        from aiohttp import web
        if not self.enabled or self.mode != "accounts":
            return self._message("Not here", "This race server's admins sign in with the admin key.", 404)
        ip = self._ip(request)
        state, have = request.query.get("state", ""), names.first(request.cookies, STATE_COOKIE, "")
        if not have or not _same(state, have):
            return self._login_page(request, "That sign-in has expired or did not start here: try again.", 403)
        if request.query.get("error"):
            return self._login_page(request, "Sign-in cancelled.", 403)
        code = request.query.get("code", "")
        if not 20 <= len(code) <= 128 or self._limited(ip):
            return self._login_page(request, "That sign-in did not work: try again.", 403)
        try:
            d = await self._exchange(code)
        except ConnectionError as e:
            return self._login_page(request, f"{e}: try again later.", 503)
        aid = str(d.get("id") or "")
        if not (d.get("server") is True and PROFILE_ID.match(aid)):
            self._failed(ip)
            return self._login_page(request, "The accounts service did not confirm the sign-in: try again.", 403)
        if aid not in self.admins or d.get("two_step") is not True:
            self._failed(ip, rider_id=aid)
            return self._login_page(request, "That account is not an admin of this race server.", 403)
        name = " ".join(str(d.get("name") or "").split())[:40] or aid
        # SameSite=Strict cookies don't come along on a redirect that started on another site:
        # this page (same site) moves on to /admin itself
        resp = self._html("Signed in", '<p>Signed in. <a href="/admin">Continue to the admin pages</a>.</p>')
        resp.headers["Refresh"] = "0; url=/admin"
        self._new_session(request, resp, aid, name)
        resp.del_cookie(STATE_COOKIE, path="/admin")
        self._log("admin_login", by=f"admin {aid}", address=ip)
        return resp

    async def logout(self, request, s, form):
        from aiohttp import web
        resp = self._redirect(("/admin/login"))
        self._end_session(request, resp)
        self._log("admin_logout", by=self.by(s))
        return resp

    async def stylesheet(self, request):
        from aiohttp import web
        return self._headers(web.FileResponse(STATIC / "admin.css"))

    # ---- pages ---------------------------------------------------------------------------
    async def dashboard(self, request, s, form):
        st = self.hub.admin_stats()

        def tile(label, value, cap=None, href=""):
            v = f"{int(value)}" + (f" <small>of {int(cap)}</small>" if cap is not None else "")
            inner = f'<b>{v}</b><span>{esc(label)}</span>'
            return f'<a class="tile" href="{esc(href)}">{inner}</a>' if href else f'<div class="tile">{inner}</div>'
        tiles = "".join([
            tile("live races", st["live_races"], st["max_live_races"], "/admin/events?status=live"),
            tile("bots racing", st["bots"], st["max_total_bots"]),
            tile("riders connected", st["riders_connected"]),
            tile("spectators", st["spectators"]),
            tile("waiting rooms open", st["waiting_rooms"]),
            tile("upcoming events", st["upcoming"], None, "/admin/events?status=upcoming"),
            tile("results under review", st["reviews_pending"], None, "/admin/reviews"),
            tile("hidden events", st["hidden"]),
            tile("banned riders", st["banned_riders"], None, "/admin/bans"),
            tile("banned addresses", st["banned_addresses"], None, "/admin/bans"),
        ])
        recent = self.hub.moderation.read_log(10)
        body = (f'<div class="tiles">{tiles}</div>'
                f'<p class="dim">{st["upcoming_private"]} of the upcoming events are private rides. '
                f'Server time {esc(when(st["server_now"]))}. Riders identify with '
                f'{esc("simbici accounts" if self.mode == "accounts" else "rider keys")}.</p>'
                f'<h2>Latest moderation</h2>{self._log_table(recent)}<p><a href="/admin/log">The whole log</a></p>')
        return self._html("Dashboard", body, s)

    async def events(self, request, s, form):
        q = request.query.get("q", "")[:80]
        status = request.query.get("status", "")
        if status not in STATUSES:
            status = ""
        evs = self.hub.admin_events(q, status or None)
        now = self.hub.clock()
        mod = self.hub.moderation
        opts = "".join(f'<option value="{esc(x)}"{" selected" if x == status else ""}>{esc(x or "any status")}</option>'
                       for x in ("",) + tuple(STATUSES))
        rows = "".join(
            f'<tr><td>{esc(when(e.start_at))}</td><td><a href="/admin/events/{esc(e.id)}">{esc(e.name)}</a>'
            f'<br><small class="dim">{esc(e.id)}</small></td><td>{esc(e.status(now))}</td>'
            f'<td>{esc(e.visibility)}{" · <b>hidden</b>" if mod.hidden(e.id) else ""}</td>'
            f'<td>{sum(1 for x in e.entrants if not x.is_bot)}</td>'
            f'<td>{esc(e.created_by)}{"<br><small class=dim>" + esc(e.owner_id) + "</small>" if e.owner_id else ""}</td></tr>'
            for e in evs)
        body = f"""<form method="get" action="/admin/events" class="search">
<label for="q">Search</label><input id="q" name="q" value="{esc(q)}" placeholder="name, id, organiser or owner id" maxlength="80">
<label for="status">Status</label><select id="status" name="status">{opts}</select><button class="quiet">Search</button></form>
<table><thead><tr><th>Start</th><th>Event</th><th>Status</th><th>Visibility</th><th>Riders</th><th>Organiser</th></tr></thead>
<tbody>{rows or '<tr><td colspan="6" class="dim">No events match.</td></tr>'}</tbody></table>"""
        return self._html(f"Events ({len(evs)})", body, s)

    async def event(self, request, s, form):
        ev = self.hub.admin_event(request.match_info["eid"])
        now, hidden = self.hub.clock(), self.hub.moderation.hidden(ev.id)
        st = ev.status(now)
        reason = '<input name="reason" maxlength="200" placeholder="reason (for the log)" aria-label="reason (for the log)">'
        url = f"/admin/events/{ev.id}"
        acts = self._post(s, url + "/hide", "Show again" if hidden else "Hide from everyone",
                          self._hidden(hidden="0" if hidden else "1") + reason)
        if st in ("upcoming", "live"):
            acts += self._post(s, url + "/cancel", "Cancel the event",
                               reason + '<label class="check"><input type="checkbox" name="confirm" value="yes" required> '
                                        'yes, cancel it for everyone</label>', "danger")
        entrants = "".join(
            f'<tr><td>{esc(e.name)}<br><small class="dim">{esc(e.id)}</small></td><td>{esc(e.category)}</td>'
            f'<td>{e.wkg:.1f}</td><td>{esc(when(e.joined_at))}</td><td>'
            + self._post(s, url + "/entrants", "Remove", self._hidden(rider_id=e.id, action="remove") + reason)
            + self._post(s, url + "/entrants", "Ban from event", self._hidden(rider_id=e.id, action="ban") + reason, "danger")
            + "</td></tr>" for e in ev.entrants if not e.is_bot)
        banned = "".join(f'<li>{esc(r)} ' + self._post(s, url + "/entrants", "Lift", self._hidden(rider_id=r, action="unban"))
                         + "</li>" for r in ev.banned)
        reviews = [r for r in self.hub.reviews.items() if r.get("event_id") == ev.id]
        rev = "".join(f'<li>{esc(r.get("name"))} ({esc(r.get("rider_id"))}): {esc(r.get("status"))}</li>' for r in reviews)
        body = f"""{self._note(request)}
<dl class="facts"><dt>Id</dt><dd>{esc(ev.id)}</dd><dt>Status</dt><dd>{esc(st)}{" · cancelled: " + esc(ev.cancel_reason) if ev.cancelled else ""}</dd>
<dt>Start</dt><dd>{esc(when(ev.start_at))}</dd><dt>Visibility</dt><dd>{esc(ev.visibility)}{" · <b>hidden</b>" if hidden else ""}</dd>
<dt>Organiser</dt><dd>{esc(ev.created_by) or "-"}{" · owner " + esc(ev.owner_id) if ev.owner_id else ""}</dd>
<dt>Route</dt><dd>{esc(ev.route_name)} · {ev.distance_m / 1000:.1f} km · {esc(ev.format)}</dd>
<dt>Bots</dt><dd>{sum(c.bots for c in ev.categories)}</dd></dl>
<div class="acts">{acts}</div>
<h2>Riders ({sum(1 for e in ev.entrants if not e.is_bot)})</h2>
<table><thead><tr><th>Rider</th><th>Cat</th><th>W/kg</th><th>Signed up</th><th></th></tr></thead>
<tbody>{entrants or '<tr><td colspan="5" class="dim">Nobody signed up.</td></tr>'}</tbody></table>
<h2>Banned from this event</h2><ul class="plain">{banned or '<li class="dim">Nobody.</li>'}</ul>
{f"<h2>Reviews</h2><ul class=plain>{rev}</ul>" if rev else ""}
<p><a href="/admin/log?event={esc(ev.id)}">This event in the moderation log</a> · <a href="/admin/events">All events</a></p>"""
        return self._html(ev.name, body, s)

    async def event_hide(self, request, s, form):
        eid = request.match_info["eid"]
        hidden = form.get("hidden") == "1"
        self.hub.hide_event(eid, hidden, trusted=True, reason=str(form.get("reason", ""))[:200], by=self.by(s))
        return self._done(f"/admin/events/{eid}", "hidden" if hidden else "shown")

    async def event_cancel(self, request, s, form):
        from .hub import RaceError
        eid = request.match_info["eid"]
        if form.get("confirm") != "yes":
            raise RaceError(400, "tick the box to confirm the cancellation")
        self.hub.cancel_event(eid, "", by=self.by(s), reason=str(form.get("reason", ""))[:200])
        return self._done(f"/admin/events/{eid}", "cancelled")

    async def event_entrant(self, request, s, form):
        from .hub import RaceError
        eid, rid = request.match_info["eid"], str(form.get("rider_id", ""))
        action, reason = form.get("action"), str(form.get("reason", ""))[:200]
        if action in ("remove", "ban"):
            self.hub.ban_rider(eid, rid, "", reason, ban=action == "ban", by=self.by(s))
            return self._done(f"/admin/events/{eid}", "banned" if action == "ban" else "removed")
        if action == "unban":
            self.hub.unban_rider(eid, rid, "", by=self.by(s))
            return self._done(f"/admin/events/{eid}", "unbanned")
        raise RaceError(400, "action: remove, ban or unban")

    async def reviews(self, request, s, form):
        pending = self.hub.reviews.items("pending")
        done = [r for r in self.hub.reviews.items() if r.get("status") != "pending"][:50]

        def evidence(r):
            e = r.get("evidence") if isinstance(r.get("evidence"), dict) else {}
            lim = e.get("limits") if isinstance(e.get("limits"), dict) else {}
            parts = [f"{e.get('reports', 0)} reports at {e.get('weight_kg', '?')} kg",
                     f"peak {e.get('peak_power_w', 0)} W ({e.get('peak_wkg', 0)} W/kg)",
                     f"best 5 s {e.get('peak_5s_wkg', 0)} W/kg (limit {lim.get('max_wkg_5s', '?')})",
                     f"best 20 min {e.get('peak_20min_wkg', 0)} W/kg (limit {lim.get('max_wkg_20min', '?')})",
                     f"top speed {e.get('top_speed_kmh', 0)} km/h (limit {lim.get('max_speed_kmh', '?')})"]
            if e.get("max_jump_m"):
                parts.append(f"distance jump {e.get('max_jump_m')} m beyond what the speed allows")
            return "; ".join(esc(p) for p in parts)

        def reasons(r):
            return esc(", ".join(REVIEW_TEXT.get(x, str(x)) for x in (r.get("reasons") or [])))
        note = '<input name="note" maxlength="300" placeholder="note (for the log)" aria-label="note (for the log)">'
        rows = "".join(
            f'<tr><td>{esc(r.get("name"))}<br><small class="dim">{esc(r.get("rider_id"))}</small></td>'
            f'<td><a href="/admin/events/{esc(r.get("event_id"))}">{esc(r.get("event_name") or r.get("event_id"))}</a>'
            f'<br><small class="dim">{esc(when(r.get("at")))}</small></td><td>{reasons(r)}</td><td class="small">{evidence(r)}</td><td>'
            + self._post(s, "/admin/reviews/decide", "Accept (clear)",
                         self._hidden(event_id=r.get("event_id"), rider_id=r.get("rider_id"), decision="clear") + note)
            + self._post(s, "/admin/reviews/decide", "Disqualify",
                         self._hidden(event_id=r.get("event_id"), rider_id=r.get("rider_id"), decision="disqualify") + note,
                         "danger")
            + "</td></tr>" for r in pending)
        hist = "".join(f'<li>{esc(when(r.get("decided_at")))}: {esc(r.get("name"))} in {esc(r.get("event_name"))} '
                       f'<b>{esc(r.get("status"))}</b> by {esc(r.get("by"))}{" (" + esc(r.get("note")) + ")" if r.get("note") else ""}</li>'
                       for r in done)
        body = f"""{self._note(request)}
<p class="dim">Results flagged by the plausibility checks. They stay in the results, marked "under review", until
someone decides. Accepting clears the mark; disqualifying ranks the rider last and drops their points.</p>
<table><thead><tr><th>Rider</th><th>Event</th><th>Why</th><th>Evidence</th><th></th></tr></thead>
<tbody>{rows or '<tr><td colspan="5" class="dim">Nothing to review.</td></tr>'}</tbody></table>
<h2>Decided</h2><ul class="plain">{hist or '<li class="dim">Nothing yet.</li>'}</ul>"""
        return self._html(f"Results under review ({len(pending)})", body, s)

    async def review_decide(self, request, s, form):
        self.hub.decide_review(str(form.get("event_id", "")), str(form.get("rider_id", "")),
                               str(form.get("decision", "")), self.by(s), str(form.get("note", ""))[:300])
        return self._done("/admin/reviews", "cleared" if form.get("decision") == "clear" else "disqualified")

    async def bans(self, request, s, form):
        mod = self.hub.moderation
        d = mod.data()

        def rows(key):
            out = ""
            for v in d[key]:
                det = mod.detail(key, v)
                until = det.get("until")
                exp = ("<b>expired</b> " if mod.expired(key, v) else "") + (esc(when(until)) if until else "never")
                out += (f'<tr><td>{esc(v)}</td><td>{esc(det.get("reason", ""))}</td><td>{esc(det.get("by", ""))}'
                        f'<br><small class="dim">{esc(when(det.get("at"))) if det.get("at") else ""}</small></td><td>{exp}</td><td>'
                        + self._post(s, "/admin/bans", "Lift", self._hidden(target=v, action="remove")) + "</td></tr>")
            return out or '<tr><td colspan="5" class="dim">None.</td></tr>'
        head = "<thead><tr><th>Who</th><th>Reason</th><th>By</th><th>Expires</th><th></th></tr></thead>"
        body = f"""{self._note(request)}
<form method="post" action="/admin/bans" class="search">{self._csrf_field(s)}{self._hidden(action="add")}
<label for="target">Rider id or address</label><input id="target" name="target" required maxlength="64" placeholder="rk-0123456789ab, acct-12, 203.0.113.7 or 203.0.113.0/24">
<label for="reason">Reason</label><input id="reason" name="reason" maxlength="200">
<label for="days">Days</label><input id="days" name="days" type="number" min="0" max="3650" step="any" placeholder="forever">
<button class="danger">Ban from the server</button></form>
<h2>Riders</h2><table>{head}<tbody>{rows("riders")}</tbody></table>
<h2>Addresses and networks</h2><table>{head}<tbody>{rows("addresses")}</tbody></table>
<p class="dim">Banned riders can't sign up, connect or send messages; banned addresses get 403 for everything.
The command line (simbici race-server ban|unban) and moderation.json edit the same list.</p>"""
        return self._html("Server bans", body, s)

    async def bans_change(self, request, s, form):
        from .hub import RaceError
        target = str(form.get("target", "")).strip()
        add = form.get("action") == "add"
        if is_address(target):
            key = "addresses"
        elif PROFILE_ID.match(target):
            key = "riders"
        else:
            raise RaceError(400, "a rider id, or an address (1.2.3.4, 2001:db8::1 or a network like 203.0.113.0/24)")
        until = None
        days = str(form.get("days", "")).strip()
        if add and days:
            try:
                n = float(days)
            except ValueError:
                raise RaceError(400, "days: a number") from None
            if not 0 < n <= 3650:
                raise RaceError(400, "days: more than 0, at most 3650 (or empty for no end)")
            until = self.hub.clock() + n * 86400
        changed = self.hub.moderation.change(key, target, add, self.by(s), str(form.get("reason", ""))[:200], until)
        if add and key == "riders" and changed:
            self.hub.kick(target, "you are banned from this race server")
        return self._done("/admin/bans", ("ban_added" if add else "ban_removed") if changed else "nothing")

    async def organisers(self, request, s, form):
        fixed = self.hub.policy.organisers
        added = self.hub.moderation.organisers()
        rows = "".join(f'<tr><td>{esc(r)}</td><td class="dim">--organiser / policy.json</td><td></td></tr>' for r in fixed)
        rows += "".join(f'<tr><td>{esc(r)}</td><td>{esc(self.hub.moderation.detail("organisers", r).get("by", ""))}</td><td>'
                        + self._post(s, "/admin/organisers", "Remove", self._hidden(rider_id=r, action="remove"))
                        + "</td></tr>" for r in added if r not in fixed)
        body = f"""{self._note(request)}
<p class="dim">Organisers may add events to the public calendar; anyone else can only make private rides.
Holders of the create key may too{" (this server has one)" if self.hub.create_key else " (this server has none)"}.</p>
<form method="post" action="/admin/organisers" class="search">{self._csrf_field(s)}{self._hidden(action="add")}
<label for="rider_id">Rider id</label><input id="rider_id" name="rider_id" required maxlength="64" placeholder="acct-12 or rk-0123456789ab">
<button>Add organiser</button></form>
<table><thead><tr><th>Rider</th><th>Added by</th><th></th></tr></thead><tbody>{rows or '<tr><td colspan="3" class="dim">None.</td></tr>'}</tbody></table>"""
        return self._html("Organisers", body, s)

    async def organisers_change(self, request, s, form):
        from .hub import RaceError
        rid = str(form.get("rider_id", "")).strip()
        if not PROFILE_ID.match(rid) or rid.startswith("bot-"):
            raise RaceError(400, "a rider id, like acct-12 or rk-0123456789ab")
        add = form.get("action") == "add"
        if not add and rid in self.hub.policy.organisers:
            raise RaceError(409, "that organiser comes from the server's settings (--organiser or policy.json)")
        changed = self.hub.moderation.change("organisers", rid, add, self.by(s))
        return self._done("/admin/organisers", ("org_added" if add else "org_removed") if changed else "nothing")

    async def limits(self, request, s, form):
        hub = self.hub
        rows = "".join(f'<tr><th>{esc(k)}</th><td>{esc(", ".join(v) if isinstance(v, list) else v)}</td></tr>'
                       for k, v in hub.policy.to_dict().items())
        fixed = {"upcoming events on the server": hub.MAX_UPCOMING, "events created per address an hour": hub.CREATES_PER_HOUR,
                 "sign-ups per address an hour": hub.SIGNUPS_PER_HOUR, "sign-ups per address and event": hub.SIGNUPS_PER_EVENT,
                 "connections per address": hub.SOCKETS_PER_ADDRESS, "spectators per event": hub.MAX_SPECTATORS}
        rows2 = "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in fixed.items())
        body = f"""<p class="dim">The policy in effect: the defaults, then --config policy.json, then --organiser.
Change them in that file and restart the server; nothing here changes them.</p>
<table class="kv">{rows}</table><h2>Built in</h2><table class="kv">{rows2}</table>
<p class="dim">Riders identify with {esc("simbici accounts at " + hub.accounts_url if self.mode == "accounts" else "rider keys")}.
Create key: {"set" if hub.create_key else "not set"}. Addresses from X-Forwarded-For: {"yes" if hub.trust_proxy else "no"}.</p>"""
        return self._html("Limits", body, s)

    def _log_table(self, entries: list) -> str:
        known = ("at", "action", "by", "rider_id", "event_id", "address", "reason")
        rows = ""
        for e in entries:
            who = " ".join(x for x in (e.get("rider_id"), e.get("address")) if isinstance(x, str))
            ev = e.get("event_id")
            rest = {k: v for k, v in e.items() if k not in known}
            extra = "; ".join(f"{k}: {when(v) if k == 'until' else v}" for k, v in rest.items())
            link = f'<a href="/admin/events/{esc(ev)}">{esc(ev)}</a>' if isinstance(ev, str) and ev else ""
            rows += (f'<tr><td>{esc(when(e.get("at")))}</td><td>{esc(e.get("action", ""))}</td><td>{esc(e.get("by", ""))}</td>'
                     f'<td>{esc(who)}</td><td>{link}</td>'
                     f'<td>{esc(e.get("reason", ""))}{"<br><small class=dim>" + esc(extra) + "</small>" if extra else ""}</td></tr>')
        return ("<table><thead><tr><th>When</th><th>What</th><th>By</th><th>Rider / address</th><th>Event</th><th>Details</th></tr>"
                f"</thead><tbody>{rows or '<tr><td colspan=6 class=dim>Nothing logged.</td></tr>'}</tbody></table>")

    async def log_page(self, request, s, form):
        kind = request.query.get("kind", "")
        kind = kind if kind in LOG_ACTIONS else ""
        rider = request.query.get("rider", "").strip()[:64]
        event = request.query.get("event", "").strip()[:12]
        entries = self.hub.moderation.read_log(300, kind, rider, event)
        opts = "".join(f'<option value="{esc(x)}"{" selected" if x == kind else ""}>{esc(x or "everything")}</option>'
                       for x in ("",) + LOG_ACTIONS)
        body = f"""<form method="get" action="/admin/log" class="search">
<label for="kind">Kind</label><select id="kind" name="kind">{opts}</select>
<label for="rider">Rider id</label><input id="rider" name="rider" value="{esc(rider)}" maxlength="64">
<label for="event">Event id</label><input id="event" name="event" value="{esc(event)}" maxlength="12">
<button class="quiet">Filter</button></form>
{self._log_table(entries)}
<p class="dim">Newest first, at most 300. The log is {esc(self.hub.moderation.log_path.name)} in the server's data folder;
nothing in it is ever rewritten.</p>"""
        return self._html("Moderation log", body, s)

    # ---- wiring ----------------------------------------------------------------------------
    def add_routes(self, app) -> None:
        r = app.router
        p = self._page
        r.add_get("/admin/static/admin.css", self.stylesheet)
        r.add_get("/admin/login", self.login_form)
        r.add_post("/admin/login", self.login)
        r.add_post("/admin/login/start", self.login_start)
        r.add_get(CALLBACK_PATH, self.callback)
        r.add_post("/admin/logout", p(self.logout))
        r.add_get("/admin", p(self.dashboard))
        r.add_get("/admin/", p(self.dashboard))
        r.add_get("/admin/events", p(self.events))
        eid = r"{eid:[a-f0-9]{12}}"
        r.add_get(f"/admin/events/{eid}", p(self.event))
        r.add_post(f"/admin/events/{eid}/hide", p(self.event_hide))
        r.add_post(f"/admin/events/{eid}/cancel", p(self.event_cancel))
        r.add_post(f"/admin/events/{eid}/entrants", p(self.event_entrant))
        r.add_get("/admin/reviews", p(self.reviews))
        r.add_post("/admin/reviews/decide", p(self.review_decide))
        r.add_get("/admin/bans", p(self.bans))
        r.add_post("/admin/bans", p(self.bans_change))
        r.add_get("/admin/organisers", p(self.organisers))
        r.add_post("/admin/organisers", p(self.organisers_change))
        r.add_get("/admin/limits", p(self.limits))
        r.add_get("/admin/log", p(self.log_page))

        async def close(app):
            if self._http is not None:
                await self._http.close()
                self._http = None
        app.on_cleanup.append(close)
