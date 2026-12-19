"""This simbici signed in to a simbici accounts service (``simbici accounts``).

Like connecting Strava: Settings -> Sign in opens the accounts service's
``/connect/simbici`` page in the browser, with a loopback ``redirect_uri`` back to this
simbici (``/api/account/callback``) and a one-time ``state``. The rider approves there;
the service sends the browser back with a one-time ``code``, which this simbici trades
(server to server, ``POST /api/connect/token``) for an app token.

The token is kept in ``<home>/account.json`` (readable by this user only), never in
settings.json and never sent to the browser. It goes to race servers that identify riders
with the same accounts service (race/client.py). Signing out revokes it at the service
(``POST /api/token/revoke``) and forgets it here.
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from typing import Optional
from urllib.parse import urlencode, urlsplit

import aiohttp

from . import config, names

CALLBACK_PATH = "/api/account/callback"     # the accounts service only sends riders back here
STATE_TTL_S = 900
TIMEOUT = aiohttp.ClientTimeout(total=20)
ACCOUNT_ID = re.compile(r"^acct-[0-9]{1,18}$")
TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
LOOPBACK_HOST = re.compile(r"^(127\.0\.0\.1|localhost|\[::1\]):[0-9]{1,5}$")

_pending: dict[str, tuple[float, str, str]] = {}      # state -> (made at, redirect_uri, accounts url)


class AccountError(Exception):
    pass


def clean_url(url: str) -> str:
    """The accounts service address as settings hold it ("" when it isn't one)."""
    u = (url or "").strip().rstrip("/")
    p = urlsplit(u)
    if p.scheme not in ("http", "https") or not p.netloc or p.path or p.query or p.fragment:
        return ""
    return u


def _path():
    return config.home() / "account.json"


def load() -> Optional[dict]:
    """{"url", "token", "id", "name", "expires_at"} or None (always None for a guest rider,
    even with an account.json restored from a backup)."""
    if config.guest:
        return None
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not TOKEN.match(str(d.get("token") or "")) or not ACCOUNT_ID.match(str(d.get("id") or "")):
        return None
    if float(d.get("expires_at") or 0) and float(d["expires_at"]) < time.time():
        return None
    return d


def current(accounts_url: str) -> Optional[dict]:
    """The sign-in, if it is with the accounts service in the settings."""
    acc = load()
    url = clean_url(accounts_url)
    return acc if acc and url and acc.get("url") == url else None


def save(d: dict) -> None:
    if config.guest:
        raise AccountError("Guest riders cannot connect an account.")
    config.write_private(_path(), json.dumps(d))


def clear() -> None:
    try:
        _path().unlink()
    except FileNotFoundError:
        pass


def public(accounts_url: str) -> dict:
    """What the browser may see: no token."""
    acc = current(accounts_url)
    status = {"configured": bool(clean_url(accounts_url)), "url": clean_url(accounts_url), "signed_in": bool(acc),
              "name": acc.get("name", "") if acc else "", "id": acc.get("id", "") if acc else ""}

    if acc and acc.get("sync_token"):
        status.update(can_sync=True, synced_at=acc.get("synced_at"))
    if acc and acc.get("activity_token"):
        status.update(can_upload_activities=True, gps_allowed=acc.get("gps_allowed") is True)
    return status


def authorize_url(accounts_url: str, host: str) -> str:
    """Where to send the browser to approve this simbici. ``host`` is the Host the browser
    used to reach us: it must be this computer (127.0.0.1, localhost or [::1] with a port)."""
    url = clean_url(accounts_url)
    if not url:
        raise AccountError("Set the accounts address (Settings) first")
    if not LOOPBACK_HOST.match(host or ""):
        raise AccountError("Sign in from the browser on this computer (http://127.0.0.1:PORT)")
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v[0] > STATE_TTL_S]:
        del _pending[k]
    state = secrets.token_urlsafe(24)
    redirect = f"http://{host}{CALLBACK_PATH}"
    _pending[state] = (now, redirect, url)
    # the old path: an accounts service from before the rename only has that one (new ones have both)
    return url + names.wire("/connect/simbici") + "?" + urlencode({"redirect_uri": redirect, "state": state})


def take_state(state: str) -> Optional[tuple[str, str]]:
    """(redirect_uri, accounts url) for a state we sent, once."""
    got = _pending.pop(str(state or ""), None)
    if got is None or time.time() - got[0] > STATE_TTL_S:
        return None
    return got[1], got[2]


async def exchange(accounts_url: str, code: str, redirect_uri: str) -> dict:
    """Trade the one-time code for an app token; saves and returns the sign-in."""
    async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
        async with http.post(accounts_url + "/api/connect/token", json={"code": code, "redirect_uri": redirect_uri}) as r:
            try:
                d = await r.json(content_type=None)
            except ValueError:
                d = None
            if r.status != 200 or not isinstance(d, dict):
                raise AccountError((d or {}).get("error") if isinstance(d, dict) else f"the accounts service answered {r.status}")
    tok, aid = str(d.get("token") or ""), str(d.get("id") or "")
    if not TOKEN.match(tok) or not ACCOUNT_ID.match(aid):
        raise AccountError("the accounts service sent something unexpected")
    acc = {"url": accounts_url, "token": tok, "id": aid, "name": " ".join(str(d.get("name") or "").split())[:40],
           "expires_at": float(d.get("expires_at") or 0)}
    if (isinstance(d.get("sync_token"), str) and TOKEN.fullmatch(d["sync_token"])
            and d["sync_token"] != tok):
        acc["sync_token"] = d["sync_token"]
    activity = d.get("activity_token")
    if isinstance(activity, str) and TOKEN.fullmatch(activity) and activity not in (tok, acc.get("sync_token")):
        if d.get("progress_allowed") is True:
            acc["progress_allowed"] = True
        acc.update(activity_token=activity, gps_allowed=d.get("gps_allowed") is True)
    save(acc)
    return acc


async def sign_out() -> None:
    """Revoke the app token at the service (best effort) and forget it here."""
    acc = load()
    clear()
    if not acc:
        return
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            async with http.post(acc["url"] + "/api/token/revoke", headers={"Authorization": f"Bearer {acc['token']}"}):
                pass
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
        pass
