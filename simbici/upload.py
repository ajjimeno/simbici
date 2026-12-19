"""Send rides to Strava and intervals.icu.

intervals.icu: an API key from intervals.icu → Settings → Developer, sent as HTTP Basic auth
(user "API_KEY"); the TCX goes to POST /api/v1/athlete/0/activities (0 = the key's owner).

Strava: OAuth with the rider's own API application (strava.com/settings/api; any
"Authorization Callback Domain" works because localhost / 127.0.0.1 are always allowed).
Tokens live in strava_token.json next to settings.json, are refreshed when they expire, and
the newest refresh token is always kept (Strava rotates them). Uploads are processed
asynchronously by Strava, so we poll until the activity exists. Connecting also asks to
read your routes and activities (all optional on Strava's page): Routes → Import from link
uses that to fetch a Strava route or ride (linkimport.py), with the token sent to Strava only.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

import aiohttp

from . import __version__, config, names
from .i18n import CodedError

STRAVA_AUTH = "https://www.strava.com/oauth/authorize"
STRAVA_API = "https://www.strava.com"
INTERVALS_API = "https://intervals.icu"
# intervals.icu sits behind Cloudflare, which challenges bare script user agents
USER_AGENT = f"Mozilla/5.0 (compatible; simbici/{__version__})"
TIMEOUT = aiohttp.ClientTimeout(total=60)


class UploadError(CodedError):
    pass


def _token_path() -> Path:
    return config.home() / "strava_token.json"


def strava_token() -> Optional[dict]:
    if config.guest:     # a guest never uses a Strava connection, not even one restored from a backup
        return None
    try:
        return json.loads(_token_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save_token(tok: dict) -> None:
    p = _token_path()
    p.write_text(json.dumps(tok), encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass


def strava_disconnect() -> None:
    try:
        _token_path().unlink()
    except FileNotFoundError:
        pass


async def _body(r: aiohttp.ClientResponse) -> dict:
    """The response's JSON object, or {} when it is not one (an HTML error page from a
    proxy, an empty body, a list...): callers then go by the status alone."""
    try:
        body = await r.json(content_type=None)
    except (ValueError, aiohttp.ContentTypeError, UnicodeDecodeError):
        return {}
    return body if isinstance(body, dict) else {}


# ------------------------------------------------------------------ strava --
_pending_states: dict[str, float] = {}


def strava_authorize_url(client_id: str, redirect_uri: str) -> str:
    state = secrets.token_urlsafe(16)
    _pending_states[state] = time.time()
    return STRAVA_AUTH + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "approval_prompt": "auto", "scope": "activity:write,read,read_all,activity:read_all", "state": state})


def check_state(state: str) -> bool:
    t = _pending_states.pop(state, None)
    return t is not None and time.time() - t < 900


async def strava_exchange(settings: config.Settings, code: str) -> dict:
    async with aiohttp.ClientSession(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as http:
        async with http.post(STRAVA_API + "/oauth/token", data={
                "client_id": settings.strava_client_id, "client_secret": settings.strava_client_secret,
                "code": code, "grant_type": "authorization_code"}) as r:
            body = await _body(r)
            if r.status != 200 or "access_token" not in body:
                raise UploadError(f"Strava refused the authorisation: {body.get('message') or r.status}")
    ath = body.get("athlete") or {}
    tok = {"access_token": body["access_token"], "refresh_token": body["refresh_token"],
           "expires_at": body["expires_at"], "scope": body.get("scope", ""),
           "athlete": " ".join(x for x in (ath.get("firstname"), ath.get("lastname")) if x)}
    _save_token(tok)
    return tok


async def _strava_access(http: aiohttp.ClientSession, settings: config.Settings) -> str:
    tok = strava_token()
    if not tok:
        raise UploadError("Strava isn't connected: Rider → Connect Strava", "upload_strava_not_connected")
    if tok["expires_at"] - 120 < time.time():
        async with http.post(STRAVA_API + "/oauth/token", data={
                "client_id": settings.strava_client_id, "client_secret": settings.strava_client_secret,
                "grant_type": "refresh_token", "refresh_token": tok["refresh_token"]}) as r:
            body = await _body(r)
            if r.status != 200 or "access_token" not in body:
                raise UploadError("Strava sign-in expired: connect Strava again", "upload_strava_expired")
        tok.update(access_token=body["access_token"], refresh_token=body["refresh_token"],
                   expires_at=body["expires_at"])
        _save_token(tok)
    return tok["access_token"]


async def upload_strava(settings: config.Settings, tcx: bytes, name: str, description: str,
                        external_id: str, poll_s: float = 2.0, max_wait_s: float = 90.0) -> dict:
    async with aiohttp.ClientSession(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as http:
        access = await _strava_access(http, settings)
        auth = {"Authorization": f"Bearer {access}"}
        form = aiohttp.FormData()
        form.add_field("file", tcx, filename=f"{external_id}.tcx", content_type="application/vnd.garmin.tcx+xml")
        for k, v in (("data_type", "tcx"), ("name", name), ("description", description), ("trainer", "1"),
                     ("sport_type", "VirtualRide"), ("external_id", external_id)):
            form.add_field(k, v)
        async with http.post(STRAVA_API + "/api/v3/uploads", data=form, headers=auth) as r:
            body = await _body(r)
            if r.status not in (200, 201):
                msg = body.get("message")
                raise UploadError(f"Strava upload failed ({r.status})" + (f": {msg}" if msg else ""))
        upload_id = body.get("id") or body.get("id_str")
        deadline = time.monotonic() + max_wait_s
        while True:
            dup = re.search(r"duplicate of .*?(\d{5,})", body.get("error") or "")
            if dup:
                return _strava_result(dup.group(1), duplicate=True)
            if body.get("error"):
                raise UploadError(f"Strava couldn't process the ride: {body['error']}")
            if body.get("activity_id"):
                return _strava_result(body["activity_id"])
            if time.monotonic() > deadline:
                raise UploadError("Strava is still processing the ride; check strava.com in a minute", "upload_strava_processing")
            if not upload_id:
                raise UploadError("Strava didn't say where the upload went; check strava.com in a minute", "upload_strava_no_id")
            await asyncio.sleep(poll_s)
            async with http.get(f"{STRAVA_API}/api/v3/uploads/{upload_id}", headers=auth) as r:
                if r.status == 429 or r.status >= 500:
                    body = {}          # busy or rate limited: ask again until the deadline
                elif r.status != 200:
                    raise UploadError(f"Strava couldn't report on the upload ({r.status})")
                else:
                    body = await _body(r)


def _strava_result(activity_id, duplicate: bool = False) -> dict:
    return {"id": str(activity_id), "url": f"https://www.strava.com/activities/{activity_id}",
            "duplicate": duplicate}


# --------------------------------------------------------------- intervals --
async def upload_intervals(api_key: str, tcx: bytes, name: str, description: str, external_id: str) -> dict:
    if not api_key:
        raise UploadError("Add your intervals.icu API key under Rider", "upload_intervals_key")
    form = aiohttp.FormData()
    form.add_field("file", tcx, filename=f"{external_id}.tcx", content_type="application/vnd.garmin.tcx+xml")
    params = {"name": name, "description": description, "external_id": external_id}
    async with aiohttp.ClientSession(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as http:
        basic = base64.b64encode(f"API_KEY:{api_key}".encode()).decode()
        async with http.post(INTERVALS_API + "/api/v1/athlete/0/activities", params=params, data=form,
                             headers={"Authorization": f"Basic {basic}"}) as r:
            if r.status in (401, 403):
                raise UploadError("intervals.icu rejected the API key", "upload_intervals_rejected")
            if r.status != 200:
                raise UploadError(f"intervals.icu upload failed ({r.status})", "upload_intervals_failed", status=r.status)
            body = await _body(r)
    acts = body.get("activities") or []
    aid = (acts[0].get("id") if isinstance(acts, list) and acts and isinstance(acts[0], dict) else None) or body.get("id")
    return {"id": str(aid), "url": f"https://intervals.icu/activities/{aid}" if aid else "https://intervals.icu"}


# -------------------------------------------------------------- activities --
def describe(summary: dict) -> tuple[str, str]:
    """Name and description for an uploaded ride."""
    name = summary.get("route_name") or "simbici ride"
    if summary.get("workout"):
        name = f"{summary['workout']} on {name}"
    lines = []
    for c in summary.get("segments") or []:
        m, s = divmod(round(c["time_s"]), 60)
        h, m = divmod(m, 60)
        t = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
        pr = " 🏆 PR" if c.get("pr") and c.get("pb_s") is not None else ""
        lines.append(f"{c['name']} ({c['category']}, {c['length_m'] / 1000:.1f} km @ {c['avg_grade']}%): {t}, {c['avg_power']} W{pr}")
    lines.append("Ridden indoors with simbici")
    return name, "\n".join(lines)


async def upload_activity(settings: config.Settings, activity_id: str, service: str) -> dict:
    """Upload a saved ride and remember where it went (in the activity's summary)."""
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}", activity_id):
        raise UploadError("unknown ride", "upload_unknown_ride")
    base = config.activities_dir() / activity_id
    try:
        doc = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
        tcx = base.with_suffix(".tcx").read_bytes()
    except (OSError, ValueError):
        raise UploadError("unknown ride", "upload_unknown_ride")
    s = doc["summary"]
    name, desc = describe(s)
    ext = f"{names.LEGACY_NAME}-{activity_id}"    # the services' duplicate check: same id as before the rename
    if service == "strava":
        res = await upload_strava(settings, tcx, name, desc, ext)
    elif service == "intervals":
        res = await upload_intervals(settings.intervals_api_key, tcx, name, desc, ext)
    else:
        raise UploadError(f"unknown service {service!r}")
    # re-read: the file may have changed while we waited for Strava
    doc = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
    doc["summary"].setdefault("uploads", {})[service] = {**res, "at": round(time.time())}
    tmp = base.with_suffix(".json.part")
    tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    tmp.replace(base.with_suffix(".json"))
    return res
