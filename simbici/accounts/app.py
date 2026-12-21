"""The accounts web service: sign-up, email confirmation, logging in and passwords.

Run it with ``simbici accounts``. On a server it sits behind an HTTPS proxy, like the
relay. Settings come from the environment (see ``Config.from_env``), so no secret has to
be written into a file in the repository.

What it takes care of:

- A sign-up never reveals whether an address already has an account: the page shown is
  the same, and the difference only reaches the address's own inbox.
- The emailed link is confirmed with a button, so a mail scanner that opens links can't
  use it up, and it works once, for an hour.
- The limits on wrong passwords, sign-ups and emails are counted in the database, so a
  restart doesn't reset them.
- Forms carry a token that must match a cookie, or the login once there is one
  (cross-site posts are refused), sign-ups are limited per address and per network
  address, and passwords are hashed off the event loop, a few at a time.
- A wrong password and an unknown address get the same answer in the same time, and
  repeated failures are slowed down per account and per network address. What only an
  existing account causes (the failed-login log line; a reset link, its log line and its
  mail) is written in the background, so login and /forgot do the same work on the
  request path whether or not the address has an account.
- A login is a random token in an HttpOnly cookie, kept here only as a hash. Logging in
  always makes a new one; changing or resetting the password ends all the others.
- Two-step login (an authenticator app, with recovery codes) applies however the rider
  logs in, including after a password reset and through Google or Microsoft.
- A password that later turns up in a breach has to be changed at the next visit.
- Every security-relevant thing that happens to an account is written to its log, which
  its owner can read, and a login from a browser the account hasn't seen is reported by email.
- Signing in through Google or Microsoft never attaches itself to an existing account by
  matching email addresses: only the account's owner, logged in, connects a provider.
- simbici on the rider's own computer can act for them (``/connect/simbici``): the rider
  approves it on a page here, the browser carries a one-time code back to simbici on a
  loopback address only, and simbici exchanges it for an app token (a bearer secret kept
  here as a hash, for at most 180 days). ``/api/me`` tells the app who it acts for (never
  the email address) and ``/api/introspect`` lets a race server holding the shared
  introspection key check a token without it counting as a use. Logging out everywhere
  leaves apps connected; changing or resetting the password disconnects them.
- A race server's admins sign in there through the same approval, to a callback listed in
  ``SIMBICI_ACCOUNTS_SERVER_CALLBACKS``; such a code is exchanged for the account's id only
  (no app token), and only an account with two-step login and a recent login gets one.
- Administrators need two-step login. The owners are named in ``SIMBICI_ACCOUNTS_ADMINS``
  (account ids or emails) and can't be demoted from the pages; they give other accounts the
  administrator role there (kept in the database) and take it back. At ``/admin`` an
  administrator lists accounts (filters: unconfirmed, disabled, administrators, two-step on
  or off; newest, oldest or last login first; 50 a page) and searches them, and, with a login
  fresher than 15 minutes, disables or enables them, ends their logins, revokes their apps,
  resets their two-step login, sends a new confirmation link, marks the address confirmed,
  moves the account to a new address (it moves when the new inbox confirms), deletes it (as
  its owner would: everything about it goes), invites someone by email (they choose their
  password from the link) and gives or takes the administrator role. Only an owner changes an
  owner's account; nobody demotes, deletes or disables themselves. Every change is written to
  the account's log (the rider sees "An administrator ...") and to the admin's; the emails
  these changes send are limited per administrator and per address.
- The mail server can be set at ``/admin/mail`` without a restart, by an owner. Field by
  field, what was saved there wins over the environment (``SIMBICI_SMTP_*``,
  ``SIMBICI_MAIL_FROM``), which wins over the local-test default (127.0.0.1:1025, which
  ``/admin`` warns about). The SMTP password is sealed with the same key as authenticator
  secrets and never shown again. A test email goes to the administrator's own address.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from email.utils import parseaddr
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from aiohttp import web

from .. import config as core_config, names
from ..i18n import language_middleware, tr
from .. import netguard, progress_sync
from . import activities, history, progress, pages, profile, passwords, providers as provider_mod, totp
from .providers import ProviderError
from .db import APP_TOKEN_TTL_S, SESSION_TTL_S, Store
from .mail import MailError, SmtpMailer

log = logging.getLogger("simbici.accounts")

STATIC = Path(__file__).parent / "static"
CSRF_COOKIE = "simbici_csrf"                # "__Host-simbici_csrf" over https
SESSION_COOKIE = "simbici_session"      # "__Host-simbici_session" over https
MFA_COOKIE = "simbici_step2"            # between the password and the second step
DEVICE_COOKIE = "simbici_device"        # tells a browser the account has seen from a new one
OAUTH_COOKIE = "simbici_signin"         # ties the trip to Google or Microsoft to this browser
DEVICE_TTL_S = 365 * 86400
TERMS_VERSION = "2026-12-16"
SIGNUPS_PER_IP = (10, 3600.0)        # attempts from one network address an hour
MAILS_PER_ADDRESS = (3, 3600.0)      # emails to one address an hour
RESETS_PER_IP = (10, 3600.0)         # password-reset requests from one network address an hour
LOGIN_FAILS_PER_ACCOUNT = (5, 900.0)     # wrong passwords for one account in 15 minutes
LOGIN_FAILS_PER_IP = (20, 900.0)         # wrong passwords from one network address in 15 minutes
CODE_FAILS_PER_ACCOUNT = (5, 900.0)      # wrong login codes for one account in 15 minutes
PROVIDER_TRIPS_PER_IP = (30, 3600.0)     # sign-ins through Google or Microsoft from one network address an hour
APP_TOKENS_PER_IP = (20, 900.0)          # code-for-token exchanges from one network address in 15 minutes
API_PER_IP = (120, 60.0)                 # /api/me calls from one network address a minute (in memory)
API_FAILS_PER_IP = (20, 900.0)           # unknown app tokens from one network address in 15 minutes
INTROSPECT_PER_IP = (600, 60.0)          # token checks from one race server a minute (in memory)
INTROSPECT_KEY_FAILS = (10, 900.0)       # wrong introspection keys from one network address in 15 minutes
INTROSPECT_HEADER = "X-Simbici-Introspect-Key"
NEXT_COOKIE = "simbici_next"            # where to go back to after logging in (only /connect/simbici)
APP_CALLBACK_PATH = "/api/account/callback"   # the path simbici listens on for the way back
_LOOPBACK = ("127.0.0.1", "localhost", "[::1]")
_STATE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_BEARER = re.compile(r"^Bearer ([A-Za-z0-9_-]{20,128})$")
ADMIN_FRESH_S = 900                      # admin changes and race server sign-ins need a login this recent
_ADMIN_NEXT = re.compile(r"^/admin(/accounts/[0-9]{1,18}|/mail)?$")
ADMIN_PAGE_SIZE = 50                     # accounts per page of /admin
ADMIN_MAILS = (30, 3600.0)               # emails one administrator's changes send an hour
MAIL_TESTS = (10, 3600.0)                # test emails one administrator sends an hour
REAUTH_FRESH_S = 300                     # how long a fresh sign-in at the provider counts as proof it is the owner
PURGE_EVERY_S = 600.0
_EMAIL = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")
_CSRF = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
ACCOUNTS = web.AppKey("accounts", object)
try:                                     # who is logged in, kept on the request by the middleware
    USER, SESSION = web.RequestKey("user", object), web.RequestKey("session", object)
except AttributeError:                   # aiohttp before request keys existed
    USER, SESSION = "user", "session"


class ConfigError(RuntimeError):
    pass


@dataclass
class Config:
    base_url: str = "http://127.0.0.1:8767"     # how riders reach the service: goes into emailed links
    db_path: str = ""
    totp_key: str = field(default="", repr=False)
    behind_proxy: bool = False
    breach_check: bool = True
    smtp_host: str = "127.0.0.1"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_tls: str = "auto"
    mail_from: str = "simbici <no-reply@simbici.test>"
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    microsoft_client_id: str = ""
    microsoft_client_secret: str = field(default="", repr=False)
    introspect_key: str = field(default="", repr=False)    # shared with race servers; "" = /api/introspect is off
    admins: list = field(default_factory=list)              # account ids (acct-12) or emails of administrators
    server_callbacks: list = field(default_factory=list)    # race servers' admin sign-in callbacks (exact URLs)
    mail_env: set = field(default_factory=set)              # the smtp_* / mail_from settings the environment set

    operator: str = ""
    privacy_email: str = ""
    operator_country: str = ""

    # the mail server's settings: (name on the admin page, Config field, environment variable)
    MAIL_FIELDS = (("host", "smtp_host", "SIMBICI_SMTP_HOST"), ("port", "smtp_port", "SIMBICI_SMTP_PORT"),
                   ("tls", "smtp_tls", "SIMBICI_SMTP_TLS"), ("user", "smtp_user", "SIMBICI_SMTP_USER"),
                   ("password", "smtp_password", "SIMBICI_SMTP_PASSWORD"), ("sender", "mail_from", "SIMBICI_MAIL_FROM"))

    @classmethod
    def from_env(cls, env=os.environ, **over) -> "Config":
        """``SIMBICI_ACCOUNTS_URL``, ``SIMBICI_ACCOUNTS_DB``, ``SIMBICI_ACCOUNTS_BREACH_CHECK`` (0 turns
        it off), ``SIMBICI_SMTP_HOST`` / ``_PORT`` / ``_USER`` / ``_PASSWORD`` / ``_TLS`` and
        ``SIMBICI_MAIL_FROM`` (the mail settings an administrator saves at ``/admin/mail`` win
        over these, field by field: see ``Accounts.mail_settings``); and, to offer signing in with Google or Microsoft,
        ``SIMBICI_GOOGLE_CLIENT_ID`` / ``_SECRET`` and ``SIMBICI_MICROSOFT_CLIENT_ID`` / ``_SECRET``.
        The defaults suit a test on one computer with a local inbox."""
        c = cls(**over)
        c.base_url = names.env("ACCOUNTS_URL", c.base_url, env)
        c.operator = names.env("ACCOUNTS_OPERATOR", c.operator, env).strip()
        c.privacy_email = names.env("ACCOUNTS_PRIVACY_EMAIL", c.privacy_email, env).strip()
        c.operator_country = names.env("ACCOUNTS_COUNTRY", c.operator_country, env).strip()
        c.totp_key = names.env("TOTP_KEY", c.totp_key, env)
        c.db_path = names.env("ACCOUNTS_DB", c.db_path, env)
        c.breach_check = names.env("ACCOUNTS_BREACH_CHECK", "1", env).strip().lower() not in ("0", "no", "off", "false")
        c.smtp_host = names.env("SMTP_HOST", c.smtp_host, env)
        try:
            c.smtp_port = int(names.env("SMTP_PORT", c.smtp_port, env))
        except ValueError:
            raise ConfigError("SIMBICI_SMTP_PORT must be a number") from None
        c.smtp_user = names.env("SMTP_USER", c.smtp_user, env)
        c.smtp_password = names.env("SMTP_PASSWORD", c.smtp_password, env)
        c.smtp_tls = names.env("SMTP_TLS", c.smtp_tls, env)
        c.mail_from = names.env("MAIL_FROM", c.mail_from, env)
        c.mail_env = {f for _, f, var in cls.MAIL_FIELDS if names.env_set(var[len(names.ENV_PREFIX):], env)}
        c.google_client_id = names.env("GOOGLE_CLIENT_ID", c.google_client_id, env).strip()
        c.google_client_secret = names.env("GOOGLE_CLIENT_SECRET", c.google_client_secret, env).strip()
        c.microsoft_client_id = names.env("MICROSOFT_CLIENT_ID", c.microsoft_client_id, env).strip()
        c.microsoft_client_secret = names.env("MICROSOFT_CLIENT_SECRET", c.microsoft_client_secret, env).strip()
        c.introspect_key = names.env("ACCOUNTS_INTROSPECT_KEY", c.introspect_key, env).strip()
        if names.env_set("ACCOUNTS_ADMINS", env):
            c.admins = [x for x in re.split(r"[\s,]+", names.env("ACCOUNTS_ADMINS", "", env)) if x]
        if names.env_set("ACCOUNTS_SERVER_CALLBACKS", env):
            c.server_callbacks = [x for x in re.split(r"[\s,]+", names.env("ACCOUNTS_SERVER_CALLBACKS", "", env)) if x]
        return c

    def check(self, public: bool = False) -> None:
        """Refuse settings that would break sign-up or weaken it. ``public`` is True when
        the service is reachable from other machines."""
        self.base_url = self.base_url.rstrip("/")
        u = urlsplit(self.base_url)
        if u.scheme not in ("http", "https") or not u.netloc or u.path or u.query:
            raise ConfigError("SIMBICI_ACCOUNTS_URL must look like https://accounts.example.org")
        if (public or self.behind_proxy) and u.scheme != "https":
            raise ConfigError("set SIMBICI_ACCOUNTS_URL to the service's public https:// address: "
                              "it goes into the links sent by email, and passwords must not travel over plain http")
        admins = []
        for a in self.admins:
            a = str(a).strip()
            if re.fullmatch(r"acct-[0-9]{1,18}", a):
                admins.append(a)
            elif clean_email(a):
                admins.append(clean_email(a))
            else:
                raise ConfigError(f"SIMBICI_ACCOUNTS_ADMINS: an account id (acct-12) or an email address, not {a!r}")
        self.admins = admins
        if (public or self.behind_proxy) and not (self.operator and self.privacy_email):
            log.warning("the Terms and Privacy pages name no %s: set %s before opening sign-up to the public",
                        " or ".join(x for x, v in (("operator", self.operator), ("privacy contact", self.privacy_email)) if not v),
                        " and ".join(x for x, v in (("SIMBICI_ACCOUNTS_OPERATOR", self.operator),
                                                     ("SIMBICI_ACCOUNTS_PRIVACY_EMAIL", self.privacy_email)) if not v))
        for cb in self.server_callbacks:
            try:
                v = urlsplit(cb)
                local = v.hostname in ("127.0.0.1", "localhost", "::1")
            except ValueError:
                v, local = None, False
            if (v is None or v.scheme not in ("https",) + (("http",) if local else ()) or not v.netloc
                    or "@" in v.netloc or v.query or v.fragment or not v.path.startswith("/")):
                raise ConfigError(f"SIMBICI_ACCOUNTS_SERVER_CALLBACKS: an https:// address like "
                                  f"https://race.example.org/admin/callback, not {cb!r}")

    @property
    def secure(self) -> bool:
        return self.base_url.startswith("https://")


class Limiter:
    """The limits that slow down guessing and flooding, counted in the database: restarting
    the service gives nobody a fresh set of tries."""

    def __init__(self, store: Store):
        self.store = store

    def allow(self, key: str, limit: int, window: float) -> bool:
        """Count one more, unless the limit is reached."""
        return self.store.add_attempt(key, limit, window)

    def blocked(self, key: str, limit: int, window: float) -> bool:
        return self.store.attempts(key, window) >= limit

    def hit(self, key: str) -> None:
        self.store.add_attempt(key)

    def release(self, key: str) -> None:
        """Take back one attempt counted by ``allow`` (it turned out not to be a failure)."""
        self.store.drop_attempt(key)

    def clear(self, key: str) -> None:
        self.store.clear_attempts(key)


class RateLimiter:
    """The same limits kept in memory only (tests, or a service that must not write them down)."""

    def __init__(self, now: Callable[[], float] = time.monotonic):
        self.now = now
        self.hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()       # called from worker threads: check and count in one step

    def allow(self, key: str, limit: int, window: float) -> bool:
        """Count one more, unless the limit is reached."""
        with self._lock:
            ok = not self.blocked(key, limit, window)
            if ok:
                self.hit(key)
            return ok

    def blocked(self, key: str, limit: int, window: float) -> bool:
        t = self.now()
        recent = [x for x in self.hits.get(key, ()) if t - x < window]
        if recent:
            self.hits[key] = recent
        else:
            self.hits.pop(key, None)
        return len(recent) >= limit

    def hit(self, key: str) -> None:
        t = self.now()
        self.hits.setdefault(key, []).append(t)
        if len(self.hits) > 50_000:       # forget the keys that have been quiet longest
            for k in sorted(self.hits, key=lambda k: self.hits[k][-1])[:10_000]:
                del self.hits[k]

    def release(self, key: str) -> None:
        with self._lock:
            got = self.hits.get(key)
            if got:
                got.pop()
                if not got:
                    del self.hits[key]

    def clear(self, key: str) -> None:
        self.hits.pop(key, None)


def _same(a: str, b: str) -> bool:
    """Compare secrets in constant time. As bytes: ``hmac.compare_digest`` refuses str that
    isn't ASCII, and a form or cookie can hold anything."""
    return hmac.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


def clean_email(raw: str) -> Optional[str]:
    """The address in the one form it is stored and compared in, or None if it isn't one."""
    e = unicodedata.normalize("NFKC", raw or "").strip().lower()
    return e if len(e) <= 254 and _EMAIL.match(e) else None


def app_redirect(raw: str) -> Optional[str]:
    """The address simbici asked to come back to, if it is one we send codes to: plain http
    on this computer's loopback (127.0.0.1, localhost or [::1]), any port, exactly
    APP_CALLBACK_PATH, nothing else. Anything else could carry the code off the machine."""
    if not isinstance(raw, str) or len(raw) > 200 or not raw.isascii():
        return None
    try:
        u = urlsplit(raw)
        port = u.port
    except ValueError:
        return None
    if u.scheme != "http" or u.query or u.fragment or "@" in u.netloc or u.path != APP_CALLBACK_PATH:
        return None
    host = u.netloc.rsplit(":", 1)[0] if port is not None else None
    if host not in _LOOPBACK or not port or not 1 <= port <= 65535 or u.netloc != f"{host}:{port}":
        return None
    return raw


_HOST = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
                   r"|[0-9.]{7,15}|\[?[0-9A-Fa-f:.]{2,45}\]?)$")


def parse_mail_form(form) -> tuple[dict, dict]:
    """The mail server's settings from the admin form (all but the password), and what is wrong
    with them. SmtpMailer checks the combination (encryption off a local machine) after."""
    raw = {k: str(form.get(k, "")) for k in ("host", "port", "tls", "user", "sender")}
    values = {k: v.strip() for k, v in raw.items()}
    errors = {}
    for k, v in raw.items():
        # These end up in mail headers and SMTP commands: a CR or LF there could add headers
        # (Bcc:) or commands. Checked here on every Python version, not left to the email package.
        if _has_control(v):
            errors[k] = tr(f"accounts.mail_form.bad_{k}")
    values["host"] = values["host"].strip("[]")
    if not values["host"] or len(values["host"]) > 253 or not _HOST.match(values["host"]):
        errors["host"] = tr("accounts.mail_form.bad_host")
    port = values["port"]
    if port.isascii() and port.isdigit() and len(port) <= 5 and 1 <= int(port) <= 65535:
        values["port"] = int(port)
    else:
        errors["port"] = tr("accounts.mail_form.bad_port")
    if values["tls"] not in ("auto", "starttls", "ssl", "none"):
        errors["tls"] = tr("accounts.mail_form.bad_tls")
    if len(values["user"]) > 254:
        errors["user"] = tr("accounts.mail_form.bad_user")
    if not sender_ok(values["sender"]):
        errors["sender"] = tr("accounts.mail_form.bad_sender")
    return values, errors


def _has_control(s: str) -> bool:
    """Any control or format character (CR, LF, NUL, tab, the Unicode line separators...)."""
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in s)


# "address" or "Display Name <address>", nothing before or after
_SENDER = re.compile(r'^(?:[^<>"]*|"[^"\\]*")[ ]*<([^<>\s]+)>$|^([^<>\s]+)$')


def sender_ok(sender: str) -> bool:
    """A From value that is exactly one address, optionally with a display name, and nothing
    else: no second address, no header smuggled after it, no control characters."""
    if not isinstance(sender, str) or not sender or len(sender) > 254 or _has_control(sender):
        return False
    m = _SENDER.match(sender)
    if not m:
        return False
    addr = m.group(1) or m.group(2)
    if not clean_email(addr):
        return False
    name, parsed = parseaddr(sender)
    return parsed.lower() == addr.lower()


def app_id(user) -> str:
    """The account's id as apps and race servers know it."""
    return f"acct-{user['id']}"


def clean_name(raw: str) -> str:
    s = "".join(ch for ch in unicodedata.normalize("NFKC", raw or "") if unicodedata.category(ch)[0] != "C")
    return " ".join(s.split())


class Accounts:
    def __init__(self, cfg: Config, store: Optional[Store] = None, mailer=None, hasher=None,
                 breached: Optional[Callable[[str], bool]] = None, limiter=None):
        self.cfg = cfg
        self.store = store or Store(cfg.db_path or core_config.home() / "accounts" / "accounts.db")
        try:
            from cryptography.exceptions import InvalidTag
            from .vault import Vault
        except ImportError:
            raise ConfigError("install the accounts dependencies with pip install '.[server]'") from None
        try:
            self.vault = Vault(self.store.path, cfg.totp_key)
            self.store.protect_totp(self.vault)
        except (OSError, ValueError, InvalidTag):
            self.store.close()
            raise ConfigError("Cannot open authenticator secrets. Check SIMBICI_TOTP_KEY or the database key file.") from None
        self.mail_fixed = mailer is not None     # a mailer handed in (tests, the simulated host) is kept
        self.mailer = mailer
        if not self.mail_fixed:
            self.reload_mail(startup=True)
        self.hasher = hasher or passwords.Hasher()
        self.breached = breached or (passwords.breached if cfg.breach_check else (lambda _p: False))
        self.limiter = limiter or Limiter(self.store)
        self.providers = provider_mod.configured(cfg.google_client_id, cfg.google_client_secret,
                                                 cfg.microsoft_client_id, cfg.microsoft_client_secret)
        self._hashing: Optional[asyncio.Semaphore] = None      # made on the server's own event loop
        self._dummy = ""                  # a hash no password matches: see _password_ok
        self._tasks: set[asyncio.Task] = set()
        self.api_limiter = RateLimiter()  # the busy API limits: in memory, not a database write per call
        self._proxy_warned = False

    # ---------------------------------------------------------------- mail --
    # Precedence, field by field: what an administrator saved at /admin/mail, else the
    # environment (SIMBICI_SMTP_*, SIMBICI_MAIL_FROM), else the local-test default.
    def mail_settings(self) -> dict[str, tuple]:
        """Each mail setting as ``(value, source)``; source is "saved", "env" or "default".
        The password comes out of the vault here and must never reach a page."""
        saved = self.store.settings("mail.")
        out = {}
        for name, attr, _var in Config.MAIL_FIELDS:
            key = "mail." + name
            if key in saved:
                value = saved[key]
                if name == "password":
                    value = self.vault.open("settings:" + key, value) if value else ""
                elif name == "port":
                    value = int(value)
                out[name] = (value, "saved")
            else:
                out[name] = (getattr(self.cfg, attr), "env" if attr in self.cfg.mail_env else "default")
        return out

    @staticmethod
    def _smtp(values: dict) -> SmtpMailer:
        """A mailer for these settings; MailError when SmtpMailer refuses them."""
        return SmtpMailer(values["host"], int(values["port"]), values["sender"], values["user"],
                          values["password"], values["tls"])

    def reload_mail(self, startup: bool = False) -> None:
        """Use the mail settings as they are now (after an administrator saved them)."""
        if self.mail_fixed:
            return
        try:
            self.mailer = self._smtp({k: v for k, (v, _src) in self.mail_settings().items()})
        except (MailError, ValueError) as e:
            if not startup:
                raise
            # saved settings that the environment no longer agrees with: start on the environment's
            # own, so an administrator can still log in and fix them
            log.error("the saved mail settings don't work (%s): using the environment's", e)
            try:
                c = self.cfg
                self.mailer = SmtpMailer(c.smtp_host, c.smtp_port, c.mail_from, c.smtp_user, c.smtp_password, c.smtp_tls)
            except MailError as e2:
                self.store.close()
                raise ConfigError(str(e2)) from None

    def mail_is_local_test(self) -> bool:
        """Mail still goes to the local test inbox (127.0.0.1:1025): nothing really goes out."""
        m = self.mail_settings()
        return m["host"][0] in ("127.0.0.1", "localhost", "::1") and int(m["port"][0]) == 1025

    # ------------------------------------------------------------- helpers --
    def _ip(self, request) -> str:
        """The rider's network address. Behind exactly one trusted proxy (--behind-proxy) it
        is the last X-Forwarded-For entry, the one that proxy added (earlier ones come from
        the client and can be anything)."""
        return netguard.client_address(request, self.cfg.behind_proxy)

    def _net(self, request) -> str:
        """The same for the limits: an IPv6 rider counts as their /64 network."""
        return netguard.limit_key(self._ip(request))

    def _check_proxy(self, request) -> None:
        """Warn (once) when a proxy on this machine forwards requests but --behind-proxy is
        off: every rider then has the proxy's address, and the per-address limits lump
        them all together."""
        if self.cfg.behind_proxy or self._proxy_warned or "X-Forwarded-For" not in request.headers:
            return
        if is_loopback(request.remote or ""):
            self._proxy_warned = True
            log.warning("requests come through a proxy on this machine (X-Forwarded-For from %s) but "
                        "--behind-proxy is off: every rider has the proxy's address, so the per-address "
                        "limits count them together. Start with --behind-proxy (exactly one trusted proxy).",
                        request.remote)

    @property
    def origin(self) -> str:
        """The service's public address (scheme://host[:port]): where emailed links open."""
        u = urlsplit(self.cfg.base_url)
        return f"{u.scheme}://{u.netloc}"

    def _address_hint(self, request) -> str:
        """A note when this page was opened at another address than the service's own (a
        sign-up at localhost whose link opens at 127.0.0.1 can't be confirmed: the browser
        keeps their cookies apart). Not behind a proxy, where the Host may be internal."""
        if self.cfg.behind_proxy:
            return ""
        here, own = (request.host or "").lower(), urlsplit(self.cfg.base_url).netloc.lower()
        if not here or here == own:
            return ""
        return tr("accounts.msg.other_address", here=f"{request.scheme}://{request.host}", origin=self.origin)

    def _page(self, request, html: str, status: int = 200, new_csrf: str = "") -> web.Response:
        resp = web.Response(text=html, content_type="text/html", status=status)
        if new_csrf:
            resp.set_cookie(self._csrf_cookie, new_csrf, httponly=True, samesite="Strict", secure=self.cfg.secure, path="/")
        return resp

    # the limiter reads and writes the database: off the event loop, like the rest of the store
    async def _allow(self, key: str, limit: int, window: float) -> bool:
        return await asyncio.to_thread(self.limiter.allow, key, limit, window)

    async def _release(self, key: str) -> None:
        await asyncio.to_thread(self.limiter.release, key)

    async def _clear(self, key: str) -> None:
        await asyncio.to_thread(self.limiter.clear, key)

    @staticmethod
    def _session_csrf(session: str) -> str:
        return hashlib.sha256((names.LEGACY_NAME + "-form:" + session).encode()).hexdigest()   # salt kept from before the rename

    def _csrf(self, request) -> tuple[str, str]:
        """The form token for this browser, and the same value again if a cookie has to be set.
        Logged in, the token is derived from the login, which no other site can read; before
        that it is a random value that must come back both in the form and in a cookie."""
        if request.get(SESSION):
            return self._session_csrf(request[SESSION]), ""
        have = names.first(request.cookies, self._csrf_cookie, "")
        if _CSRF.match(have):
            return have, ""
        new = secrets.token_urlsafe(24)
        return new, new

    def _csrf_ok(self, request, form) -> bool:
        sent = str(form.get("csrf", ""))
        if request.get(SESSION):
            return _same(self._session_csrf(request[SESSION]), sent)
        cookie = names.first(request.cookies, self._csrf_cookie, "")
        return bool(_CSRF.match(cookie)) and _same(cookie, sent)

    @property
    def _session_cookie(self) -> str:
        # the __Host- prefix makes browsers refuse the cookie unless it is Secure and bound to this host
        return "__Host-" + SESSION_COOKIE if self.cfg.secure else SESSION_COOKIE

    @property
    def _csrf_cookie(self) -> str:
        # the same for the form token before logging in: a sibling subdomain can't plant one
        return "__Host-" + CSRF_COOKIE if self.cfg.secure else CSRF_COOKIE

    def _log_in(self, resp, token: str) -> None:
        resp.set_cookie(self._session_cookie, token, max_age=SESSION_TTL_S, httponly=True, samesite="Lax",
                        secure=self.cfg.secure, path="/")

    def _log_out(self, resp) -> None:
        for name in names.both(self._session_cookie):     # and the one set before the rename
            resp.set_cookie(name, "", max_age=0, httponly=True, samesite="Lax", secure=self.cfg.secure, path="/")

    def _cookie(self, resp, name: str, value: str, max_age: int) -> None:
        """A cookie only this service's pages get back (never scripts): Lax, so it also comes
        along when the rider returns from Google or Microsoft."""
        resp.set_cookie(name, value, max_age=max_age, httponly=True, samesite="Lax", secure=self.cfg.secure, path="/")

    def _where(self, request) -> tuple[str, str]:
        return self._ip(request), request.headers.get("User-Agent", "")[:200]

    async def _event(self, request, user_id: int, kind: str, detail: str = "") -> None:
        """Write to the account's security log."""
        ip, agent = self._where(request)
        await asyncio.to_thread(self.store.log_event, user_id, kind, ip, agent, detail)

    def _event_later(self, request, user_id: int, kind: str, detail: str = "") -> None:
        """_event off the request path (where waiting for it would tell an existing account
        from an unknown address by the time the answer takes)."""
        ip, agent = self._where(request)
        self._later(asyncio.to_thread(self.store.log_event, user_id, kind, ip, agent, detail))

    def _member(self, request, forced_ok: bool = False):
        """The logged-in user, or a redirect to the login page. While the password is known
        to be breached, every account page leads to choosing a new one."""
        user = request[USER]
        if not user:
            raise web.HTTPSeeOther("/login")
        if user["must_change_password"] and not forced_ok:
            raise web.HTTPSeeOther("/account/password")
        return user

    async def _confirm_password(self, request, user, form) -> Optional[str]:
        """Changes to how an account is protected need its password again, not just a
        logged-in browser. Returns what to tell the rider, or None when it is right.
        An account with no password (provider sign-in only) instead needs a fresh sign-in
        at a provider connected to it, made from this login in the last few minutes; that
        proof is used up by the change it allows."""
        if not user["password_hash"]:
            if await asyncio.to_thread(self.store.take_reauth, user["session_id"], self.store.now() - REAUTH_FRESH_S):
                return None
            return tr("accounts.msg.confirm_first")
        key = f"password:{user['id']}"
        # the try is counted before the slow check, so a burst sent at once can't all slip under the limit
        if not await self._allow(key, *LOGIN_FAILS_PER_ACCOUNT):
            return tr("accounts.msg.too_many_attempts")
        if not await self._password_ok(user["password_hash"], str(form.get("current", ""))):
            return tr("accounts.msg.not_your_password")
        await self._clear(key)
        return None

    async def _second_step_ok(self, request, user, code: str) -> tuple[bool, str]:
        """Check a login code: six digits from the app, or a recovery code. Returns whether it
        was right and which kind it was. Wrong ones are counted and slowed down."""
        key = f"code:{user['id']}"
        if not await self._allow(key, *CODE_FAILS_PER_ACCOUNT):        # counted first: see _confirm_password
            return False, "blocked"
        code = code.strip()
        kind = "app"
        secret = self.vault.open(user["id"], user["totp_secret"]) if user["totp_secret"] else None
        step = totp.verify(secret, code, self.store.now(), user["totp_last_step"]) if secret else None
        ok = step is not None and await asyncio.to_thread(self.store.use_totp_step, user["id"], step)
        if not ok and user["totp_enabled_at"] and len(totp.clean_recovery(code)) == 12:
            kind = "recovery"
            ok = await asyncio.to_thread(self.store.use_recovery_code, user["id"], totp.recovery_hash(user["id"], code))
        if not ok:
            await self._event(request, user["id"], "2fa_failed")
            return False, kind
        await self._clear(key)
        return True, kind

    async def _check_breach(self, user, password: str) -> None:
        """After a login: has this password turned up in a breach since it was chosen?"""
        try:
            if await asyncio.to_thread(self.breached, password) and await asyncio.to_thread(self.store.flag_breached, user["id"]):
                await asyncio.to_thread(self.store.log_event, user["id"], "breached_password")
                await self._send(user["email"], *pages.breached_password(user["display_name"], self.cfg.base_url))
        except Exception:
            log.exception("breach re-check failed")

    def _refuse_disabled(self, request, user) -> None:
        """A disabled account goes no further (only whoever passed the first step learns it)."""
        if user["disabled_at"]:
            raise web.HTTPForbidden(text=pages.message(tr("accounts.msg.disabled_title"), tr("accounts.msg.disabled_text")),
                                    content_type="text/html")

    async def _continue_login(self, request, user, how: str) -> None:
        """The first step (password or provider) is done. Ask for the second, if the account has one."""
        self._refuse_disabled(request, user)
        if user["totp_enabled_at"]:
            token = await asyncio.to_thread(self.store.start_mfa, user["id"])
            resp = web.HTTPSeeOther("/login/code")
            self._cookie(resp, MFA_COOKIE, token, 300)
            resp.set_cookie(MFA_COOKIE + "_how", how, max_age=300, httponly=True, samesite="Lax", secure=self.cfg.secure, path="/")
            raise resp
        await self._complete_login(request, user, how)

    async def _complete_login(self, request, user, how: str) -> None:
        self._refuse_disabled(request, user)
        ip, agent = self._where(request)
        device = names.first(request.cookies, DEVICE_COOKIE, "")
        if not _CSRF.match(device):
            device = secrets.token_urlsafe(24)
        new, first = await asyncio.to_thread(self.store.seen_device, user["id"], device)
        # always a new session: a cookie planted before logging in is never adopted
        session = await asyncio.to_thread(self.store.create_session, user["id"], agent, ip)
        if request[SESSION]:          # this browser was logged in already: that login ends, not left behind
            await asyncio.to_thread(self.store.delete_session, request[SESSION])
        await asyncio.to_thread(self.store.log_event, user["id"], "login", ip, agent, how)
        if new and not first:
            await asyncio.to_thread(self.store.log_event, user["id"], "new_device", ip, agent)
            self._later(self._send(user["email"], *pages.new_login(
                user["display_name"], pages.browser(agent), pages.when(self.store.now()), ip, self.cfg.base_url)))
        log.info("login: user %s (%s)", user["id"], how)
        resp = web.HTTPSeeOther(self._next(request) or "/account")
        resp.del_cookie(NEXT_COOKIE, path="/")
        self._log_in(resp, session)
        self._cookie(resp, DEVICE_COOKIE, device, DEVICE_TTL_S)
        for name in (MFA_COOKIE, MFA_COOKIE + "_how", OAUTH_COOKIE):
            resp.del_cookie(name, path="/")
        resp.set_cookie(self._csrf_cookie, "", max_age=0, httponly=True, samesite="Strict", secure=self.cfg.secure, path="/")
        raise resp

    def _server_callback(self, redirect_uri) -> bool:
        """A race server's admin sign-in callback from the settings (exactly)."""
        return isinstance(redirect_uri, str) and redirect_uri in self.cfg.server_callbacks

    def _connect_params(self, redirect_uri: str, state: str) -> Optional[tuple[str, str]]:
        r = app_redirect(redirect_uri) or (redirect_uri if self._server_callback(redirect_uri) else None)
        return (r, state) if r and _STATE.match(state or "") else None

    def _fresh(self, user) -> bool:
        """This login was made in the last ADMIN_FRESH_S."""
        created = user["session_created"] if "session_created" in user.keys() else None
        return created is not None and self.store.now() - created < ADMIN_FRESH_S

    def _next(self, request) -> Optional[str]:
        """The page to go back to after logging in: only ever a valid /connect/simbici, or an
        admin page."""
        return self._clean_next(names.first(request.cookies, NEXT_COOKIE, ""))

    def _clean_next(self, raw: str) -> Optional[str]:
        if not raw or len(raw) > 600:
            return None
        u = urlsplit(raw)
        if u.scheme or u.netloc or u.fragment:
            return None
        if _ADMIN_NEXT.match(u.path) and not u.query:
            return u.path
        if u.path not in names.both("/connect/simbici"):
            return None
        q = dict(parse_qsl(u.query))
        ok = self._connect_params(q.get("redirect_uri", ""), q.get("state", ""))
        return "/connect/simbici?" + urlencode({"redirect_uri": ok[0], "state": ok[1]}) if ok else None

    def _expired_form(self, request, text: str = "") -> web.Response:
        return self._page(request, pages.message(tr("accounts.msg.expired_title"), text or tr("accounts.msg.expired_text")), 403)

    async def _hash(self, password: str) -> str:
        if self._hashing is None:
            self._hashing = asyncio.Semaphore(4)      # Argon2 is heavy on purpose: a few at a time
        async with self._hashing:
            return await asyncio.to_thread(self.hasher.hash, password)

    async def _password_ok(self, stored: Optional[str], password: str) -> bool:
        """Check a password. With no account (``stored`` is None) the same work is done
        against a hash nothing matches, so the answer takes as long either way."""
        if not self._dummy:
            self._dummy = await self._hash(secrets.token_urlsafe(24))
        if self._hashing is None:
            self._hashing = asyncio.Semaphore(4)
        async with self._hashing:
            ok = await asyncio.to_thread(self.hasher.verify, stored or self._dummy, password[:passwords.MAX_LENGTH + 1])
        return ok and stored is not None

    async def _new_password_errors(self, password: str, password2: str, email: str, name: str) -> dict[str, str]:
        problem = passwords.problem(password, email, name)
        if problem:
            return {"password": problem}
        if password != password2:
            return {"password2": tr("accounts.msg.passwords_differ")}
        if await asyncio.to_thread(self.breached, password):
            return {"password": tr("accounts.msg.password_breached")}
        return {}

    def _later(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def idle(self) -> None:
        """Wait for the mail being sent in the background (tests, shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
            await asyncio.sleep(0)       # let finished tasks take themselves off the list

    async def _send(self, to: str, subject: str, text: str) -> None:
        try:
            await asyncio.to_thread(self.mailer.send, to, subject, text)
        except Exception as e:           # the rider sees the same page either way; the operator sees this
            log.error("mail not sent: %s", type(e).__name__)

    # ------------------------------------------------------------ handlers --
    async def home(self, request):
        raise web.HTTPSeeOther("/account" if request[USER] else "/login")

    async def health(self, request):
        return web.json_response({"ok": True, "schema": self.store.version()})

    async def signup_form(self, request):
        token, new = self._csrf(request)
        return self._page(request, pages.signup(token, providers=self.providers.values(),
                                                hint=self._address_hint(request)), new_csrf=new)

    async def signup(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not await self._allow("ip:" + self._net(request), *SIGNUPS_PER_IP):
            return self._page(request, pages.message(tr("accounts.msg.too_many_signups"), tr("accounts.msg.wait_hour")), 429)
        if str(form.get("website", "")).strip():       # a field people can't see: only a bot fills it in
            raise web.HTTPSeeOther("/signup/sent")

        name, email = clean_name(str(form.get("name", ""))), clean_email(str(form.get("email", "")))
        password, password2 = str(form.get("password", "")), str(form.get("password2", ""))
        errors: dict[str, str] = {}
        if not 2 <= len(name) <= 40:
            errors["name"] = tr("accounts.msg.name_length")
        if not email:
            errors["email"] = tr("accounts.msg.email_invalid")
        if form.get("terms") != "yes":
            errors["terms"] = tr("accounts.msg.terms")
        problem = passwords.problem(password, email or "", name)       # the breach check only once the rest is right
        if problem:
            errors["password"] = problem
        elif password != password2:
            errors["password2"] = tr("accounts.msg.passwords_differ")
        elif not errors:
            errors.update(await self._new_password_errors(password, password2, email or "", name))
        if errors:
            values = {"name": name, "email": str(form.get("email", ""))[:254].strip()}
            return self._page(request, pages.signup(str(form.get("csrf", "")), values, errors, self.providers.values()), 400)

        token = None
        if await self._allow("mail:" + email, *MAILS_PER_ADDRESS):
            # hashed whether or not the address is new, so the answer takes as long either way
            hashed = await self._hash(password)
            outcome, token = await asyncio.to_thread(self.store.sign_up, email, name, hashed, TERMS_VERSION)
            if token:
                created = await asyncio.to_thread(self.store.user_by_email, email)
                await self._event(request, created["id"], "signup")
                subject, text = pages.verify_email(name, f"{self.cfg.base_url}/verify?token={quote(token[:22])}")
            else:
                subject, text = pages.already_registered(self.cfg.base_url)
            self._later(self._send(email, subject, text))
            log.info("sign-up: %s", outcome)           # never the address
        raise self._signup_sent(token)

    def _verification_cookie(self, part):
        return ("__Host-" if self.cfg.secure else "") + "simbici_verify_" + hashlib.sha256(part.encode()).hexdigest()[:32]

    def _signup_sent(self, token=None):
        # Split the random token between email and browser. Send an indistinguishable
        # cookie even for existing addresses and suppressed mail.
        token = token or secrets.token_urlsafe(32)
        response = web.HTTPSeeOther("/signup/sent")
        self._cookie(response, self._verification_cookie(token[:22]), token[22:], 3600)
        return response

    def _verification_token(self, request, part):
        if not re.fullmatch(r"[A-Za-z0-9_-]{22}", part):
            return ""
        rest = names.first(request.cookies, self._verification_cookie(part), "")
        return part + rest if re.fullmatch(r"[A-Za-z0-9_-]{21}", rest) else ""

    async def signup_sent(self, request):
        return self._page(request, pages.sent(self.origin, self._address_hint(request)))

    async def verify_form(self, request):
        token = request.query.get("token", "")
        full = self._verification_token(request, token)
        if not full or not await asyncio.to_thread(self.store.token_is_live, full):
            return self._page(request, pages.bad_link("confirm", self.origin, self._address_hint(request)), 400)
        csrf, new = self._csrf(request)
        return self._page(request, pages.confirm(csrf, token), new_csrf=new)

    async def verify(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request, tr("accounts.msg.open_link_again"))
        token = str(form.get("token", ""))
        full = self._verification_token(request, token)
        user = await asyncio.to_thread(self.store.verify_email, full) if full else None
        if not user:
            return self._page(request, pages.bad_link("confirm", self.origin, self._address_hint(request)), 400)
        await self._event(request, user["id"], "email_confirmed")
        log.info("email confirmed for user %s", user["id"])
        return self._page(request, pages.verified(user["display_name"]))

    # ------------------------------------------------- logging in and out --
    async def login_form(self, request):
        if request[USER]:
            raise web.HTTPSeeOther("/account")
        token, new = self._csrf(request)
        return self._page(request, pages.login(token, providers=self.providers.values()), new_csrf=new)

    def _login_key(self, request, email):
        return f"login:{self._net(request)}:{email or '?'}"

    async def login(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        shown, password = str(form.get("email", ""))[:254].strip(), str(form.get("password", ""))
        email = clean_email(shown)
        by_ip = "login-ip:" + self._net(request)
        by_account = self._login_key(request, email)

        def again(text: str, status: int) -> web.Response:
            return self._page(request, pages.login(str(form.get("csrf", "")), shown, {"form": text},
                                                    self.providers.values()), status)

        # The limits don't depend on whether the account exists, so they give nothing away. Each
        # try is counted before the password is checked (and taken back if it was right), so a
        # burst of guesses sent at once can't all get past the limit while the first are hashed.
        if not await self._allow(by_ip, *LOGIN_FAILS_PER_IP):
            return again(tr("accounts.msg.too_many_attempts"), 429)
        if not await self._allow(by_account, *LOGIN_FAILS_PER_ACCOUNT):
            await self._release(by_ip)
            return again(tr("accounts.msg.too_many_attempts"), 429)
        user = await asyncio.to_thread(self.store.user_by_email, email) if email else None
        if not await self._password_ok(user["password_hash"] if user else None, password):
            if user and user["email_verified_at"]:        # its owner can see the attempts; nobody else learns a thing
                self._event_later(request, user["id"], "login_failed")      # not waited for: no timing difference
            return again(tr("accounts.msg.wrong_login"), 401)
        await self._release(by_ip)                        # the right password is not a failure
        if not user["email_verified_at"]:
            # only whoever chose the password gets this far, so it tells nobody else anything
            await self._release(by_account)
            return again(tr("accounts.msg.confirm_email_first"), 403)
        await self._clear(by_account)
        if self.hasher.needs_rehash(user["password_hash"]):      # the hashing settings were raised since
            await asyncio.to_thread(self.store.upgrade_hash, user["id"], await self._hash(password))
        self._later(self._check_breach(user, password))
        await self._continue_login(request, user, "password")

    async def code_form(self, request):
        token = names.first(request.cookies, MFA_COOKIE, "")
        if not token or not await asyncio.to_thread(self.store.token_user, token, "mfa"):
            raise web.HTTPSeeOther("/login")
        csrf, new = self._csrf(request)
        return self._page(request, pages.login_code(csrf), new_csrf=new)

    async def code(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        token = names.first(request.cookies, MFA_COOKIE, "")
        user = await asyncio.to_thread(self.store.token_user, token, "mfa") if token else None
        if not user or not user["totp_enabled_at"]:
            raise web.HTTPSeeOther("/login")             # the five minutes are up: the password again
        ok, kind = await self._second_step_ok(request, user, str(form.get("code", "")))
        if not ok:
            text, status = ((tr("accounts.msg.too_many_attempts"), 429) if kind == "blocked"
                            else (tr("accounts.msg.code_wrong_login"), 401))
            return self._page(request, pages.login_code(str(form.get("csrf", "")), {"form": text}), status)
        await asyncio.to_thread(self.store.end_token, token)
        if kind == "recovery":
            left = await asyncio.to_thread(self.store.recovery_codes_left, user["id"])
            await self._event(request, user["id"], "recovery_used", f"{left} left")
            self._later(self._send(user["email"], *pages.recovery_code_used(user["display_name"], left, self.cfg.base_url)))
        how = names.first(request.cookies, MFA_COOKIE + "_how", "password")
        await self._complete_login(request, user, (how if how in ("password", *self.providers) else "password") + " + code")

    async def logout(self, request):
        form = await request.post()
        if not request[USER]:
            raise web.HTTPSeeOther("/login")
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if request.path == "/logout/everywhere":
            await asyncio.to_thread(self.store.delete_sessions, request[USER]["id"])
            await self._event(request, request[USER]["id"], "logout_all")
        else:
            await asyncio.to_thread(self.store.delete_session, request[SESSION])
            await self._event(request, request[USER]["id"], "logout")
        resp = web.HTTPSeeOther("/login")
        self._log_out(resp)
        raise resp

    async def account(self, request):
        user = self._member(request)
        note = tr("accounts.notes.password_changed") if "changed" in request.query else ""
        if "saved" in request.query:
            note = tr("accounts.notes.profile_saved")
        if "email_updated" in request.query:
            note = tr("accounts.notes.email_updated")
        apps = await asyncio.to_thread(self.store.app_tokens, user["id"])
        rows = await asyncio.to_thread(self.store.ride_history, user["id"])
        overview = history.overview(rows, user["units"] == "imperial")
        overview += progress.overview(await asyncio.to_thread(self.store.progress, user["id"]))
        return self._page(request, pages.account(self._csrf(request)[0], user, note, apps, overview))

    async def rider_profile(self, request):
        user = self._member(request)
        csrf = self._csrf(request)[0]
        if request.method != "POST":
            return self._page(request, pages.edit_profile(csrf, user, {}))
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if str(form.get("revision", user["profile_revision"])) != str(user["profile_revision"]):
            return self._page(request, pages.edit_profile(csrf, user, {"form": tr("accounts.dash.conflict")}), 409)
        values, errors = profile.parse(form, clean_name)
        values["profile_revision"] = user["profile_revision"]
        if errors:
            return self._page(request, pages.edit_profile(csrf, values, errors), 400)
        if not await asyncio.to_thread(self.store.save_profile, request[SESSION], values, user["profile_revision"]):
            raise web.HTTPConflict(text=tr("accounts.dash.conflict"))
        raise web.HTTPSeeOther("/account?saved")

    async def account_action(self, request):
        user = self._member(request)
        action = request.match_info["action"]
        csrf = self._csrf(request)[0]

        def page(error=""):
            return self._page(request, pages.account_action(csrf, user, action, error), 400 if error else 200)

        if request.method != "POST":
            return page()
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if action in ("delete", "erase") and form.get("confirm") != "DELETE":
            return page(tr("accounts.msg.type_delete"))
        if action == "email":
            email = clean_email(str(form.get("email", "")))
            if not email or email == user["email"]:
                return page(tr("accounts.msg.email_different"))
        wrong = await self._confirm_password(request, user, form)
        if wrong:
            return page(wrong)
        session = request[SESSION]
        if action == "erase":
            if not await asyncio.to_thread(self.store.erase_progress, session):
                raise web.HTTPSeeOther("/login")
            raise web.HTTPSeeOther("/account/achievements")
        if action == "export":
            data = await asyncio.to_thread(self.store.export_account, session)
            if data is None:
                raise web.HTTPSeeOther("/login")
            await self._event(request, user["id"], "export")
            return await asyncio.to_thread(web.json_response, data, headers={"Content-Disposition": 'attachment; filename="simbici-account.json"'})
        if action == "delete":
            if not await asyncio.to_thread(self.store.delete_account, session):
                raise web.HTTPSeeOther("/login")
            self._later(self._send(user["email"], *pages.account_deleted()))
            response = self._page(request, pages.message(tr("accounts.msg.deleted_title"), tr("accounts.msg.deleted_text")))
            self._log_out(response)
            return response
        if (await self._allow(f"change-email:{user['id']}", *MAILS_PER_ADDRESS)
                and await self._allow("mail:" + email, *MAILS_PER_ADDRESS)):
            token = await asyncio.to_thread(self.store.request_email, session, email)
            if token:
                link = f"{self.cfg.base_url}/account/email/confirm?token={quote(token)}"
                self._later(self._send(email, *pages.email_change(link)))
        return self._page(request, pages.message(tr("accounts.msg.new_inbox_title"), tr("accounts.msg.new_inbox_text")))

    async def confirm_email(self, request):
        user = self._member(request)
        confirm = request.method == "POST"
        fields = await request.post() if confirm else request.query
        if confirm and not self._csrf_ok(request, fields):
            return self._expired_form(request)
        token = str(fields.get("token", ""))
        email = await asyncio.to_thread(self.store.change_email, request[SESSION], token, confirm=confirm)
        if not email:
            return self._page(request, pages.message(tr("accounts.msg.link_unavailable"), tr("accounts.msg.link_unavailable_text")), 400)
        if not confirm:
            return self._page(request, pages.confirm_email_change(self._csrf(request)[0], token, email))
        await self._event(request, user["id"], "email_changed")
        self._later(self._send(user["email"], *pages.email_changed()))
        raise web.HTTPSeeOther("/account?email_updated")

    # ------------------------------------------------------------ security --
    NOTES = ("codes", "off", "ended", "connected", "disconnected", "confirmed", "app_off")   # accounts.notes.<key>

    async def _security_page(self, request, user, errors: Optional[dict] = None, status: int = 200) -> web.Response:
        s = self.store
        sessions, events, identities, left, apps = await asyncio.gather(
            asyncio.to_thread(s.sessions, user["id"]), asyncio.to_thread(s.events, user["id"]),
            asyncio.to_thread(s.identities, user["id"]), asyncio.to_thread(s.recovery_codes_left, user["id"]),
            asyncio.to_thread(s.app_tokens, user["id"]))
        note = next((tr(f"accounts.notes.{key}") for key in self.NOTES if key in request.query), "")
        return self._page(request, pages.security(self._csrf(request)[0], user, sessions, user["session_id"], events, identities,
                                                  list(self.providers.values()), left, note, errors, apps), status)

    async def security(self, request):
        return await self._security_page(request, self._member(request))

    async def session_end(self, request):
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        raw = str(form.get("id", ""))
        ended = (raw.isascii() and raw.isdigit() and len(raw) <= 15
                 and await asyncio.to_thread(self.store.delete_session_id, user["id"], int(raw)))
        if ended:
            await self._event(request, user["id"], "session_ended")
        raise web.HTTPSeeOther("/account/security?ended" if ended else "/account/security")

    @staticmethod
    def _setup_proof(request, secret, issued):
        # Only the form returned after reauthentication carries this proof.
        data = f"totp-setup:{issued}:{secret}".encode()
        return str(issued) + "." + hmac.digest(request[SESSION].encode(), data, "sha256").hex()

    async def totp_start(self, request):
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if user["totp_enabled_at"]:
            raise web.HTTPSeeOther("/account/security")
        wrong = await self._confirm_password(request, user, form)
        if wrong:
            return await self._security_page(request, user, {"form": wrong}, 400)
        secret = totp.new_secret()
        sealed = self.vault.seal(user["id"], secret)
        await asyncio.to_thread(self.store.start_totp, user["id"], sealed)
        return self._page(request, pages.totp_setup(str(form.get("csrf", "")), totp.grouped(secret), totp.uri(secret, user["email"]),
                                                   self._setup_proof(request, sealed, int(self.store.now()))))

    async def totp_confirm(self, request):
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        proof = str(form.get("setup", ""))
        stamp = proof.partition(".")[0]
        if (user["totp_enabled_at"] or not user["totp_secret"]
                or not re.fullmatch("[0-9]{1,12}", stamp)
                or not 0 <= self.store.now() - int(stamp) < 300
                or not _same(proof, self._setup_proof(request, user["totp_secret"], stamp))):
            raise web.HTTPSeeOther("/account/security")
        ok, kind = await self._second_step_ok(request, user, str(form.get("code", "")))
        if not ok:
            text = (tr("accounts.msg.too_many_attempts") if kind == "blocked"
                    else tr("accounts.msg.code_wrong_setup"))
            secret = self.vault.open(user["id"], user["totp_secret"])
            return self._page(request, pages.totp_setup(str(form.get("csrf", "")), totp.grouped(secret),
                                                        totp.uri(secret, user["email"]), proof, {"code": text}), 400)
        codes = totp.new_recovery_codes()
        hashes = [totp.recovery_hash(user["id"], c) for c in codes]
        if not await asyncio.to_thread(self.store.enable_totp, user["id"], user["totp_secret"], hashes):
            raise web.HTTPSeeOther("/account/security")
        await self._event(request, user["id"], "2fa_on")
        self._later(self._send(user["email"], *pages.two_step_changed(user["display_name"], True, self.cfg.base_url)))
        return self._page(request, pages.recovery_codes(codes, first=True))

    async def totp_codes(self, request):
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not user["totp_enabled_at"]:
            raise web.HTTPSeeOther("/account/security")
        ok, kind = await self._second_step_ok(request, user, str(form.get("code", "")))
        if not ok:
            text = tr("accounts.msg.too_many_attempts") if kind == "blocked" else tr("accounts.msg.code_wrong")
            return await self._security_page(request, user, {"form": text}, 429 if kind == "blocked" else 400)
        codes = totp.new_recovery_codes()
        await asyncio.to_thread(self.store.replace_recovery_codes, user["id"], [totp.recovery_hash(user["id"], c) for c in codes])
        await self._event(request, user["id"], "recovery_new")
        return self._page(request, pages.recovery_codes(codes, first=False))

    async def totp_disable(self, request):
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not user["totp_enabled_at"]:
            raise web.HTTPSeeOther("/account/security")
        # more than the password: whoever stole that is exactly who the second step keeps out
        wrong = await self._confirm_password(request, user, form)
        if wrong:
            return await self._security_page(request, user, {"form": wrong}, 400)
        ok, kind = await self._second_step_ok(request, user, str(form.get("code", "")))
        if not ok:
            text = tr("accounts.msg.too_many_attempts") if kind == "blocked" else tr("accounts.msg.code_wrong")
            return await self._security_page(request, user, {"form": text}, 429 if kind == "blocked" else 400)
        await asyncio.to_thread(self.store.disable_totp, user["id"])
        await self._event(request, user["id"], "2fa_off")
        self._later(self._send(user["email"], *pages.two_step_changed(user["display_name"], False, self.cfg.base_url)))
        raise web.HTTPSeeOther("/account/security?off")

    # ------------------------------------------- Google and Microsoft sign-in --
    def _provider(self, request):
        p = self.providers.get(request.match_info["provider"])
        if not p:
            raise web.HTTPNotFound()
        return p

    def _callback_url(self, p) -> str:
        return f"{self.cfg.base_url}/login/{p.key}/callback"      # from our settings, never from the request

    async def _provider_trip(self, p, user_id: Optional[int] = None, purpose: str = "") -> tuple[str, str]:
        """Remember a trip to the provider. Returns the address to send the rider to, and the
        value for the cookie that ties the way back to this browser. A ``reauth`` trip asks
        the provider for a fresh login, not one it remembers."""
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier, challenge = provider_mod.pkce()
        await asyncio.to_thread(self.store.save_oauth_state, state, p.key, nonce, verifier, user_id, purpose)
        return p.authorize(self._callback_url(p), state, nonce, challenge, fresh=purpose == "reauth"), state

    async def provider_start(self, request):
        p = self._provider(request)
        if request[USER]:
            raise web.HTTPSeeOther("/account")
        if not await self._allow("provider-ip:" + self._net(request), *PROVIDER_TRIPS_PER_IP):
            return self._page(request, pages.message(tr("accounts.msg.too_many_attempts_title"), tr("accounts.msg.wait_hour")), 429)
        url, state = await self._provider_trip(p)
        resp = web.HTTPSeeOther(url)
        self._cookie(resp, OAUTH_COOKIE, state, 600)
        raise resp

    async def provider_connect(self, request):
        """Logged in: connect a provider to this account. Started by a form, so no other site
        can set it off, and it asks for the password first."""
        p = self._provider(request)
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        wrong = await self._confirm_password(request, user, form)
        if wrong:
            return await self._security_page(request, user, {"form": wrong}, 400)
        url, state = await self._provider_trip(p, user["id"])
        resp = self._page(request, pages.provider_go(p.name, url))
        self._cookie(resp, OAUTH_COOKIE, state, 600)
        return resp

    async def provider_reauth(self, request):
        """Logged in, with no password: prove it is still the account's owner by signing in
        again, from scratch, at a provider already connected to it. Without this, anyone at
        a borrowed logged-in browser could turn on two-step login or swap the providers."""
        p = self._provider(request)
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not any(i["provider"] == p.key for i in await asyncio.to_thread(self.store.identities, user["id"])):
            return await self._security_page(request, user, {"form": f"{p.name} is not connected to your account."}, 400)
        url, state = await self._provider_trip(p, user["id"], "reauth")
        resp = self._page(request, pages.provider_go(p.name, url, again=True))
        self._cookie(resp, OAUTH_COOKIE, state, 600)
        return resp

    async def _reauth_back(self, request, p, trip, who, failed) -> web.Response:
        """The way back from a reauth trip: the same person, freshly signed in, in the same login."""
        user = request[USER]
        if not user or user["id"] != trip["user_id"]:
            return failed(tr("accounts.msg.log_in_to_confirm"))
        owner = await asyncio.to_thread(self.store.identity_user, p.key, who.subject)
        if not owner or owner["id"] != user["id"]:
            return failed(tr("accounts.msg.provider_other_account", provider=p.name))
        now = self.store.now()
        # the provider must say when the person last typed their credentials there: a remembered
        # login from days ago proves nothing about who is at this browser now
        if who.auth_time is None or not (now - REAUTH_FRESH_S <= who.auth_time <= now + 60):
            return failed(tr("accounts.msg.provider_not_fresh", provider=p.name))
        await asyncio.to_thread(self.store.mark_reauth, user["session_id"])
        await self._event(request, user["id"], "reauth", p.name)
        resp = web.HTTPSeeOther("/account/security?confirmed")
        resp.del_cookie(OAUTH_COOKIE, path="/")
        raise resp

    async def provider_disconnect(self, request):
        p = self._provider(request)
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        others = [i for i in await asyncio.to_thread(self.store.identities, user["id"]) if i["provider"] != p.key]
        if not user["password_hash"] and not others:
            return await self._security_page(request, user, {
                "form": tr("accounts.msg.provider_only_way", provider=p.name)}, 400)
        wrong = await self._confirm_password(request, user, form)
        if wrong:
            return await self._security_page(request, user, {"form": wrong}, 400)
        if await asyncio.to_thread(self.store.unlink_identity, user["id"], p.key):
            await self._event(request, user["id"], "provider_unlinked", p.name)
            self._later(self._send(user["email"], *pages.provider_changed(user["display_name"], p.name, False, self.cfg.base_url)))
        raise web.HTTPSeeOther("/account/security?disconnected")

    async def provider_callback(self, request):
        p = self._provider(request)

        def failed(text: str, status: int = 400) -> web.Response:
            resp = self._page(request, pages.message(tr("accounts.msg.provider_failed", provider=p.name), text), status)
            resp.del_cookie(OAUTH_COOKIE, path="/")
            return resp

        state, cookie = request.query.get("state", ""), names.first(request.cookies, OAUTH_COOKIE, "")
        # the trip must have started in this browser, be the one we remember, and be used once
        trip = None
        if state and 20 <= len(state) <= 128 and _same(state, cookie):
            trip = await asyncio.to_thread(self.store.take_oauth_state, state)
        if not trip or trip["provider"] != p.key:
            return failed(tr("accounts.msg.provider_trip"))
        if "error" in request.query or not request.query.get("code"):
            return failed(tr("accounts.msg.provider_incomplete", provider=p.name))
        try:
            who = await p.identify(request.query["code"], trip["verifier"], self._callback_url(p), trip["nonce"], self.store.now())
        except ProviderError as e:
            log.info("%s sign-in failed: %s", p.key, e)
            return failed(str(e).capitalize() + ".")
        email, name = clean_email(who.email), clean_name(who.name)[:40]
        if not email:
            return failed(tr("accounts.msg.provider_no_email", provider=p.name))
        if len(name) < 2:
            name = email.split("@")[0][:40].ljust(2, "_")

        if trip["purpose"] == "reauth":             # proving it is still the owner (no password to ask for)
            return await self._reauth_back(request, p, trip, who, failed)
        if trip["user_id"]:                          # connecting to the account that asked for it
            user = request[USER]
            if not user or user["id"] != trip["user_id"]:
                return failed(tr("accounts.msg.log_in_to_connect"))
            if not await asyncio.to_thread(self.store.link_identity, user["id"], p.key, who.subject, email):
                return failed(tr("accounts.msg.provider_taken", provider=p.name))
            await self._event(request, user["id"], "provider_linked", p.name)
            self._later(self._send(user["email"], *pages.provider_changed(user["display_name"], p.name, True, self.cfg.base_url)))
            resp = web.HTTPSeeOther("/account/security?connected")
            resp.del_cookie(OAUTH_COOKIE, path="/")
            raise resp

        user = await asyncio.to_thread(self.store.identity_user, p.key, who.subject)
        if user and not user["email_verified_at"]:   # still waiting for our own confirmation link
            token = None
            if await self._allow("mail:" + user["email"], *MAILS_PER_ADDRESS):
                token = await asyncio.to_thread(self.store.resend_verification, user["id"])
                self._later(self._send(user["email"], *pages.verify_email(
                    user["display_name"], f"{self.cfg.base_url}/verify?token={quote(token[:22])}")))
            raise self._signup_sent(token)
        if not user:
            outcome, user, token = await asyncio.to_thread(
                self.store.provider_sign_up, email, name, p.key, who.subject, who.email_verified, TERMS_VERSION)
            if outcome == "exists":
                # Never joined to an existing account by matching addresses: its owner connects it, logged in.
                if who.email_verified:
                    return failed(tr("accounts.msg.provider_exists", provider=p.name), 409)
                if await self._allow("mail:" + email, *MAILS_PER_ADDRESS):      # unproven address: say nothing here
                    self._later(self._send(email, *pages.already_registered(self.cfg.base_url)))
                raise self._signup_sent(token)
            await self._event(request, user["id"], "signup", p.name)
            if outcome == "confirm":
                if await self._allow("mail:" + email, *MAILS_PER_ADDRESS):
                    self._later(self._send(email, *pages.verify_email(name, f"{self.cfg.base_url}/verify?token={quote(token[:22])}")))
                raise self._signup_sent(token)
        await self._continue_login(request, user, p.key)

    # ----------------------------------------------------------- passwords --
    async def password_form(self, request):
        user = self._member(request, forced_ok=True)
        if not user["password_hash"]:
            names = tr("accounts.msg.and").join(self.providers[i["provider"]].name if i["provider"] in self.providers else i["provider"].title()
                                                for i in await asyncio.to_thread(self.store.identities, user["id"])) or tr("accounts.msg.a_connected_account")
            return self._page(request, pages.no_password(names))
        return self._page(request, pages.change_password(self._csrf(request)[0], forced=bool(user["must_change_password"])))

    async def password_change(self, request):
        form = await request.post()
        user = self._member(request, forced_ok=True)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not user["password_hash"]:
            raise web.HTTPSeeOther("/account/password")
        csrf, key, forced = str(form.get("csrf", "")), f"password:{user['id']}", bool(user["must_change_password"])
        current, new, new2 = (str(form.get(k, "")) for k in ("current", "password", "password2"))
        if not await self._allow(key, *LOGIN_FAILS_PER_ACCOUNT):           # counted first: see _confirm_password
            return self._page(request, pages.change_password(csrf, {"form": tr("accounts.msg.too_many_attempts")}, forced), 429)
        if not await self._password_ok(user["password_hash"], current):     # a borrowed, logged-in browser isn't enough
            return self._page(request, pages.change_password(csrf, {"current": tr("accounts.msg.not_current_password")}, forced), 400)
        errors = await self._new_password_errors(new, new2, user["email"], user["display_name"])
        if not errors and new == current:
            errors["password"] = tr("accounts.msg.password_same")
        if errors:
            await self._release(key)                  # the password was right: only the new one was refused
            return self._page(request, pages.change_password(csrf, errors, forced), 400)
        ip, agent = self._where(request)
        session = await asyncio.to_thread(self.store.change_password, user["id"], await self._hash(new), agent, ip)
        await self._clear(key)
        await self._event(request, user["id"], "password_changed")
        self._later(self._send(user["email"], *pages.password_changed(user["display_name"], self.cfg.base_url)))
        log.info("password changed: user %s", user["id"])
        resp = web.HTTPSeeOther("/account?changed")
        self._log_in(resp, session)
        raise resp

    async def forgot_form(self, request):
        token, new = self._csrf(request)
        return self._page(request, pages.forgot(token), new_csrf=new)

    async def forgot(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not await self._allow("reset-ip:" + self._net(request), *RESETS_PER_IP):
            return self._page(request, pages.message(tr("accounts.msg.too_many_requests"), tr("accounts.msg.wait_hour")), 429)
        shown = str(form.get("email", ""))[:254].strip()
        email = clean_email(shown)
        if not email:
            return self._page(request, pages.forgot(str(form.get("csrf", "")), shown, {"email": tr("accounts.msg.email_invalid")}), 400)
        if await self._allow("mail:" + email, *MAILS_PER_ADDRESS):
            user = await asyncio.to_thread(self.store.user_by_email, email)
            if user and user["email_verified_at"]:       # anyone else gets no mail, and the same page
                # the link, its log line and its mail in the background: an unknown address
                # gets the same answer after the same work (the look-up above)
                ip, agent = self._where(request)
                self._later(self._send_reset(user, email, ip, agent))
        raise web.HTTPSeeOther("/forgot/sent")

    async def _send_reset(self, user, email: str, ip: str, agent: str) -> None:
        token = await asyncio.to_thread(self.store.start_reset, user["id"], email)
        if not token:
            return
        await asyncio.to_thread(self.store.log_event, user["id"], "reset_requested", ip, agent, "")
        log.info("reset link sent: user %s", user["id"])
        link = f"{self.cfg.base_url}/reset?token={quote(token)}"
        await self._send(email, *pages.password_reset(user["display_name"], link))

    async def forgot_sent(self, request):
        return self._page(request, pages.forgot_sent())

    async def reset_form(self, request):
        token = request.query.get("token", "")
        if not (0 < len(token) <= 128) or not await asyncio.to_thread(self.store.token_user, token, "reset"):
            return self._page(request, pages.bad_link("reset"), 400)
        csrf, new = self._csrf(request)
        return self._page(request, pages.reset(csrf, token), new_csrf=new)

    async def reset(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request, tr("accounts.msg.open_link_again"))
        token = str(form.get("token", ""))
        user = await asyncio.to_thread(self.store.token_user, token, "reset") if 0 < len(token) <= 128 else None
        if not user:
            return self._page(request, pages.bad_link("reset"), 400)
        errors = await self._new_password_errors(str(form.get("password", "")), str(form.get("password2", "")),
                                                 user["email"], user["display_name"])
        if errors:                                    # the link is not used up by a refused password
            return self._page(request, pages.reset(str(form.get("csrf", "")), token, errors), 400)
        user = await asyncio.to_thread(self.store.reset_password, token, await self._hash(str(form.get("password", ""))))
        if not user:
            return self._page(request, pages.bad_link("reset"), 400)
        await self._clear(self._login_key(request, user["email"]))
        await self._event(request, user["id"], "password_reset")
        self._later(self._send(user["email"], *pages.password_changed(user["display_name"], self.cfg.base_url)))
        log.info("password reset: user %s", user["id"])
        resp = self._page(request, pages.reset_done())
        self._log_out(resp)                           # this browser's login ended with all the others
        return resp

    # ------------------------------------------------------ apps (simbici) --
    def _connect_csp(self, resp: web.Response, server: str = "") -> web.Response:
        # the approval form's answer redirects to simbici on this computer (or to the race
        # server named): browsers check that redirect against form-action, so this page alone
        # also allows it
        target = server or "http://127.0.0.1:* http://localhost:* http://[::1]:*"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; "
            f"form-action 'self' {target}; frame-ancestors 'none'; base-uri 'none'")
        return resp

    def _server_ready(self, request, user, next_path: str) -> Optional[web.Response]:
        """A race server sign-in needs two-step login and a recent login: the page that says
        so, or None when the account is ready."""
        if not user["totp_enabled_at"]:
            return self._page(request, pages.admin_denied(
                tr("accounts.msg.two_step_needed"), tr("accounts.msg.server_needs_two_step")), 403)
        if not self._fresh(user):
            return self._page(request, pages.log_in_again(
                self._csrf(request)[0], next_path, tr("accounts.msg.server_needs_fresh")), 403)
        return None

    async def connect_form(self, request):
        """simbici on the rider's computer asks to act for them: show what it gets, and ask."""
        ok = self._connect_params(request.query.get("redirect_uri", ""), request.query.get("state", ""))
        if not ok:
            return self._page(request, pages.message(tr("accounts.msg.link_wrong"), tr("accounts.msg.start_again")), 400)
        if not request[USER]:
            resp = web.HTTPSeeOther("/login")
            self._cookie(resp, NEXT_COOKIE, "/connect/simbici?" + urlencode({"redirect_uri": ok[0], "state": ok[1]}), 600)
            raise resp
        user = self._member(request)
        if self._server_callback(ok[0]):
            again = "/connect/simbici?" + urlencode({"redirect_uri": ok[0], "state": ok[1]})
            refused = self._server_ready(request, user, again)
            if refused is not None:
                return refused
            u = urlsplit(ok[0])
            return self._connect_csp(self._page(request, pages.connect_server(
                self._csrf(request)[0], user, ok[0], ok[1], u.netloc)), f"{u.scheme}://{u.netloc}")
        port = urlsplit(ok[0]).port
        return self._connect_csp(self._page(request, pages.connect_app(self._csrf(request)[0], user, ok[0], ok[1], port)))

    async def connect(self, request):
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request, tr("accounts.msg.start_again"))
        ok = self._connect_params(str(form.get("redirect_uri", "")), str(form.get("state", "")))
        if not ok:
            return self._page(request, pages.message(tr("accounts.msg.link_wrong"), tr("accounts.msg.start_again")), 400)
        redirect, state = ok
        if form.get("decision") != "allow":
            raise web.HTTPSeeOther(redirect + "?" + urlencode({"error": "access_denied", "state": state}))
        server = self._server_callback(redirect)
        if server:
            refused = self._server_ready(request, user, "/connect/simbici?" + urlencode({"redirect_uri": redirect,
                                                                                          "state": state}))
            if refused is not None:
                return refused
            label = urlsplit(redirect).netloc
        else:
            label = f"simbici ({pages.browser(request.headers.get('User-Agent', ''))})"
        code = await asyncio.to_thread(self.store.create_app_code, user["id"], redirect, label,
                                       not server and form.get("profile_sync") == "yes",
                                       not server and form.get("activities") == "yes", form.get("gps") == "yes",
                                       form.get("progress") == "yes")
        await self._event(request, user["id"], "server_signin" if server else "app_connected", label)
        log.info("app connected: user %s", user["id"])
        raise web.HTTPSeeOther(redirect + "?" + urlencode({"code": code, "state": state}))

    @staticmethod
    def _json_error(status: int, text: str) -> web.Response:
        return web.json_response({"error": text}, status=status)

    async def _json_body(self, request) -> dict:
        try:
            d = await request.json()
        except Exception:
            return {}
        return d if isinstance(d, dict) else {}

    async def api_token(self, request):
        """simbici trades the one-time code for its app token (no cookies: server to server)."""
        if not await self._allow("app-token-ip:" + self._net(request), *APP_TOKENS_PER_IP):
            return self._json_error(429, "too many attempts: wait and try again")
        d = await self._json_body(request)
        code, redirect = str(d.get("code") or ""), str(d.get("redirect_uri") or "")
        row = None
        if 20 <= len(code) <= 128 and (app_redirect(redirect) or self._server_callback(redirect)):
            row = await asyncio.to_thread(self.store.take_app_code_row, code, redirect)
        user = await asyncio.to_thread(self.store.user, row["user_id"]) if row else None
        if not user or not user["email_verified_at"] or user["disabled_at"]:
            return self._json_error(400, "that code is unknown, used or expired: sign in again")
        if self._server_callback(redirect):
            # a race server's admin sign-in: who it is, and nothing that lasts (no app token)
            return web.json_response({"id": app_id(user), "name": user["display_name"], "server": True,
                                      "two_step": bool(user["totp_enabled_at"])})
        sync_token = secrets.token_urlsafe(32) if row["sync_allowed"] else None
        activity_token = secrets.token_urlsafe(32) if row["activities_allowed"] else None
        token = await asyncio.to_thread(self.store.create_app_token, user["id"], "simbici", row["label"],
                                        sync_token, activity_token, row["gps_allowed"], row["progress_allowed"],
                                        row["code_hash"])
        if token is None:
            return self._json_error(400, "access changed during sign-in, reconnect")
        data = {"token": token, "id": app_id(user), "name": user["display_name"],
                "expires_at": int(self.store.now()) + APP_TOKEN_TTL_S}
        if sync_token:
            data["sync_token"] = sync_token
        if activity_token:
            if row["progress_allowed"]:
                data["progress_allowed"] = True
            data.update(activity_token=activity_token, gps_allowed=bool(row["gps_allowed"]))
        return web.json_response(data)

    async def _bearer_user(self, request, touch: bool, sync=False, activity=False):
        """The user behind the request's app token, or an error response. Unknown tokens are
        counted per address and slowed down."""
        ip = self._net(request)
        if not self.api_limiter.allow("api:" + ip, *API_PER_IP):
            return None, self._json_error(429, "too many requests: slow down")
        if await asyncio.to_thread(self.limiter.blocked, "api-fail:" + ip, *API_FAILS_PER_IP):
            return None, self._json_error(429, "too many bad tokens from this address: wait 15 minutes")
        m = _BEARER.match(request.headers.get("Authorization", ""))
        user = await asyncio.to_thread(self.store.app_token_user, m.group(1), touch, sync, activity) if m else None
        if not user:
            await asyncio.to_thread(self.limiter.hit, "api-fail:" + ip)
            return None, self._json_error(401, "sign in again: this app token is not valid")
        return user, None

    async def progress_page(self, request):
        user = self._member(request)
        data = await asyncio.to_thread(self.store.progress, user["id"])
        return self._page(request, await asyncio.to_thread(
            progress.page, data, self.store.now(), user["units"] == "imperial"))

    async def api_progress(self, request):
        user, bad = await self._bearer_user(request, touch=True, activity=True)
        if bad:
            return bad
        if user["must_change_password"] or not user["progress_allowed"]:
            return self._json_error(403, "progress access required")
        if request.content_type != "application/json" or request.headers.get("Content-Encoding", "identity") != "identity":
            return self._json_error(415, "send uncompressed JSON")
        if not await self._allow(f"progress:{user['id']}", 60, 3600):
            return self._json_error(429, "too many updates")
        raw = bytearray()
        async for chunk in request.content.iter_chunked(65536):
            raw.extend(chunk)
            if len(raw) > progress_sync.LIMIT:
                return self._json_error(413, "archive too large")
        try:
            result = await asyncio.to_thread(self.store.sync_progress, user["id"], user["app_id"], raw,
                                             request.headers.get(progress_sync.REVISION, ""))
        except BlockingIOError:
            return self._json_error(503, "progress changed, retry")
        except progress_sync.GoalConflict as conflict:
            return web.json_response({"goals": conflict.args[0]}, status=409)
        except OverflowError:
            return self._json_error(413, "archive too large")
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return self._json_error(400, "invalid progress")
        except LookupError:
            return self._json_error(412, "refresh the baseline")
        if result is None:
            return self._json_error(403, "access revoked")
        body, revision, matched = result
        headers = {progress_sync.REVISION: revision}
        if matched:
            headers[progress_sync.DELTA] = "1"
        return web.Response(body=body, content_type="application/json", headers=headers)

    async def api_activities(self, request):
        user, bad = await self._bearer_user(request, touch=True, activity=True)
        if bad:
            return bad
        if user["must_change_password"]:
            return self._json_error(403, "change your password first")
        uid = user["id"]
        gps = bool(user["gps_allowed"])
        if request.method == "POST":
            if request.content_type != "application/json" or request.headers.get("Content-Encoding", "identity") != "identity":
                return self._json_error(415, "send uncompressed JSON")
            if not await self._allow(f"activity-upload:{uid}", 60, 3600):
                return self._json_error(429, "too many ride uploads")
            # Stream only this route. Keep the smaller limit on every account form.
            raw = bytearray()
            async for chunk in request.content.iter_chunked(65536):
                if len(raw) + len(chunk) > activities.MAX_UPLOAD:
                    return self._json_error(413, "ride too large")
                raw.extend(chunk)
            try:
                recording = await asyncio.to_thread(activities.parse, raw, self.store.now(), gps)
            except (ValueError, RecursionError, OverflowError):
                return self._json_error(400, "invalid recording or ride outside the last 30 days")
            token = _BEARER.match(request.headers["Authorization"]).group(1)
            status, aid = await asyncio.to_thread(self.store.add_activity, uid, token, recording)
            if not aid:
                return self._json_error(status, {403: "access expired", 409: "ride ID already used",
                                                 413: "activity storage limit reached"}[status])
            return web.json_response({"id": aid}, status=status)
        aid = request.match_info.get("aid")
        if aid:
            ride = await asyncio.to_thread(self.store.activity, uid, aid, gps)
            if not ride:
                return self._json_error(404, "activity unavailable")
            return await asyncio.to_thread(web.json_response, ride)
        if request.query.get("inventory") == "1":
            return web.json_response({"inventory": await asyncio.to_thread(self.store.activity_inventory, uid)})
        offset = request.query.get("offset", "0")
        if not re.fullmatch("[0-9]{1,4}", offset):
            return self._json_error(400, "invalid offset")
        return web.json_response(await asyncio.to_thread(self.store.activity_list, uid, int(offset)))

    async def ride_history(self, request):
        user = self._member(request)
        rows = await asyncio.to_thread(self.store.ride_history, user["id"])
        return self._page(request, history.listing(rows, user["units"] == "imperial", self.store.now(), request.query))

    async def ride_detail(self, request):
        user = self._member(request)
        doc = await asyncio.to_thread(self.store.activity, user["id"], request.match_info["aid"], True)
        if not doc:
            raise web.HTTPNotFound()
        if request.path.endswith(".tcx"):
            from ..session import to_tcx
            r = doc["summary"]
            try:
                text = await asyncio.to_thread(to_tcx, doc["samples"], r.get("route_name", ""),
                                               doc["intervals"], r.get("workout", ""))
            except (ValueError, OSError, OverflowError):
                raise web.HTTPUnprocessableEntity()
            return web.Response(text=text, content_type="application/vnd.garmin.tcx+xml",
                                headers={"Content-Disposition": f'attachment; filename="simbici-{doc["id"]}.tcx"'})
        page = await asyncio.to_thread(history.detail, doc, user["units"] == "imperial", self._csrf(request)[0])
        return self._page(request, page)

    async def delete_activity(self, request):
        self._member(request)
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not await asyncio.to_thread(self.store.delete_activity, request[SESSION], request.match_info["aid"]):
            return self._json_error(404, "activity unavailable")
        if form.get("return") == "history":
            raise web.HTTPSeeOther("/account/activities")
        return web.Response(status=204)

    async def api_profile(self, request):
        user, bad = await self._bearer_user(request, touch=True, sync=True)
        if bad:
            return bad
        if user["must_change_password"]:
            return self._json_error(403, "change your password first")
        if request.method == "POST":
            body = await self._json_body(request)
            revision, changes = body.get("revision"), body.get("changes")
            if type(revision) is not int or not isinstance(changes, dict) or not changes.keys() <= profile.shared(user).keys():
                return self._json_error(400, "invalid profile fields")
            if revision != user["profile_revision"]:
                return self._json_error(409, "review the latest profile")
            raw = {k: "" if user[k] is None else user[k] for k in profile.FIELDS}
            raw.update({k: "" if v is None else v for k, v in changes.items()})
            values, errors = profile.parse(raw, clean_name)
            if (errors.keys() & changes.keys()
                    or any(not isinstance(v, str) for k, v in changes.items() if k not in profile.NUMBERS)
                    or any(isinstance(v, (list, dict, bool)) for v in changes.values())):
                return self._json_error(400, "invalid profile values")
            token = _BEARER.match(request.headers["Authorization"]).group(1)
            user = await asyncio.to_thread(self.store.sync_profile, token, user["id"], revision,
                                           {k: values[k] for k in changes})
            if not user:
                return self._json_error(409, "review the latest profile")
        return web.json_response({"id": app_id(user), "revision": user["profile_revision"], "profile": profile.shared(user)})

    async def api_me(self, request):
        """Who the app acts for. Never the email address."""
        user, bad = await self._bearer_user(request, touch=True)
        if bad:
            return bad
        return web.json_response({"id": app_id(user), "name": user["display_name"],
                                  "email_verified": bool(user["email_verified_at"]), "created": user["created_at"]})

    async def api_revoke(self, request):
        """The app signs out: its token ends. Unknown tokens get the same answer."""
        m = _BEARER.match(request.headers.get("Authorization", ""))
        if not self.api_limiter.allow("api:" + self._net(request), *API_PER_IP):
            return self._json_error(429, "too many requests: slow down")
        if m:
            user = await asyncio.to_thread(self.store.app_token_user, m.group(1), False)
            if user and await asyncio.to_thread(self.store.revoke_app_token, m.group(1)):
                await self._event(request, user["id"], "app_revoked", "signed out in the app")
        return web.Response(status=204)

    async def api_introspect(self, request):
        """A race server asks whether a rider's app token is good. Needs the shared key; a
        check is not a use (nothing the rider sees changes)."""
        key = self.cfg.introspect_key
        if not key:
            return self._json_error(404, "not found")
        ip = self._net(request)
        if await asyncio.to_thread(self.limiter.blocked, "introspect-fail:" + ip, *INTROSPECT_KEY_FAILS):
            return self._json_error(429, "too many wrong keys: wait 15 minutes")
        if not _same(names.first(request.headers, INTROSPECT_HEADER, ""), key):
            await asyncio.to_thread(self.limiter.hit, "introspect-fail:" + ip)
            return self._json_error(403, "wrong introspection key")
        if not self.api_limiter.allow("introspect:" + ip, *INTROSPECT_PER_IP):
            return self._json_error(429, "too many requests: slow down")
        token = str((await self._json_body(request)).get("token") or "")
        user = await asyncio.to_thread(self.store.app_token_user, token, False) if 20 <= len(token) <= 128 else None
        if not user:
            return web.json_response({"active": False})
        return web.json_response({"active": True, "id": app_id(user), "name": user["display_name"],
                                  "verified": bool(user["email_verified_at"])})

    async def apps_revoke(self, request):
        form = await request.post()
        user = self._member(request)
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        raw = str(form.get("id", ""))
        ended = (raw.isascii() and raw.isdigit() and len(raw) <= 15
                 and await asyncio.to_thread(self.store.revoke_app_token_id, user["id"], int(raw)))
        if ended:
            await self._event(request, user["id"], "app_revoked")
        raise web.HTTPSeeOther("/account/security?app_off" if ended else "/account/security")

    # --------------------------------------------------------------- admin --
    def _is_owner(self, user) -> bool:
        """Named in SIMBICI_ACCOUNTS_ADMINS: an administrator the admin pages can't demote."""
        return bool(user) and (app_id(user) in self.cfg.admins or user["email"] in self.cfg.admins)

    def _is_admin(self, user) -> bool:
        """An owner, or given the administrator role on the admin pages."""
        return self._is_owner(user) or bool(user and user["admin_granted_at"])

    def _role(self, user) -> str:
        return "owner" if self._is_owner(user) else ("admin" if user["admin_granted_at"] else "")

    def _admin(self, request, change: bool = False):
        """The administrator making this request: logged in, an owner (SIMBICI_ACCOUNTS_ADMINS)
        or given the role, with two-step login on, and (for a change) a login from the last 15
        minutes. Anyone else gets a redirect or a 403 page."""
        user = request[USER]
        if not user:
            resp = web.HTTPSeeOther("/login")
            path = self._clean_next(request.path) if request.method == "GET" else None
            if path:
                self._cookie(resp, NEXT_COOKIE, path, 600)
            raise resp
        if not self._is_admin(user):
            raise web.HTTPForbidden(text=pages.admin_denied(tr("accounts.msg.not_admin"), tr("accounts.msg.not_admin_text")),
                                    content_type="text/html")
        if not user["totp_enabled_at"]:
            raise web.HTTPForbidden(text=pages.admin_denied(tr("accounts.msg.two_step_needed"), tr("accounts.msg.admin_needs_two_step")), content_type="text/html")
        if change and not self._fresh(user):
            raise web.HTTPSeeOther("/admin/again?" + urlencode({"next": request.path.rsplit("/", 1)[0]}))
        return user

    async def _admin_form(self, request):
        """A posted admin change: the form, and the administrator, after the form token and the
        fresh-login check. Returns (form, admin) or a response to send instead."""
        form = await request.post()
        self._admin(request)
        if not self._csrf_ok(request, form):
            return None, self._expired_form(request)
        return form, self._admin(request, change=True)

    async def _admin_logged(self, request, admin, uid: Optional[int], target: str, kind: str, detail: str = "") -> None:
        """Write an admin change down: the rider's log says what happened (not who or from where);
        the admin's own log says to whom. ``uid`` None: nothing about the rider is kept (deleted)."""
        ip, agent = self._where(request)
        me = app_id(admin)
        if uid is not None:
            await asyncio.to_thread(self.store.log_event, uid, kind, "", "", detail, me)
        await asyncio.to_thread(self.store.log_event, admin["id"], "admin_action", ip, agent,
                                f"{kind.removeprefix('admin_')} {target}" + (f": {detail}" if detail else ""))
        log.info("admin %s: %s on %s", me, kind, target)

    async def _admin_mail_ok(self, admin, to: str) -> bool:
        """An email an administrator's change sends: limited per administrator, and per address
        like every other email."""
        key = f"admin-mail:{admin['id']}"
        if not await self._allow(key, *ADMIN_MAILS):
            return False
        if not await self._allow("mail:" + to, *MAILS_PER_ADDRESS):
            await self._release(key)
            return False
        return True


    async def _admin_list_page(self, request, admin, errors: Optional[dict] = None, values: Optional[dict] = None,
                               status: int = 200) -> web.Response:
        q = request.query.get("q", "")[:254]
        only = request.query.get("only", "")
        only = only if only == "admins" or only in Store.LIST_FILTERS else ""
        sort = request.query.get("sort", "created")
        sort = sort if sort in Store.LIST_SORTS else "created"
        raw = request.query.get("page", "1")
        page = int(raw) if raw.isascii() and raw.isdigit() and 0 < len(raw) <= 6 and int(raw) > 0 else 1
        (rows, total), local = await asyncio.gather(
            asyncio.to_thread(self.store.list_users, q, only, sort, page, ADMIN_PAGE_SIZE, tuple(self.cfg.admins)),
            asyncio.to_thread(self.mail_is_local_test))
        if q.strip() and total == 1 and re.fullmatch(r"(?:acct-)?[0-9]{1,18}", q.strip(), re.I):
            raise web.HTTPSeeOther(f"/admin/accounts/{int(rows[0]['id'])}")
        roles = {r["id"]: self._role(r) for r in rows}
        note = tr("accounts.admin_notes.deleted") if request.query.get("ok") == "deleted" else ""
        return self._page(request, pages.admin_list(
            self._csrf(request)[0], admin, q, only, sort, page, total, ADMIN_PAGE_SIZE, rows, roles,
            mail_warning=local, note=note, errors=errors, values=values), status)

    async def admin_home(self, request):
        return await self._admin_list_page(request, self._admin(request))

    # accounts.admin_notes.<key>
    ADMIN_NOTES = ("disabled", "enabled", "logged_out", "apps", "two_step", "invited", "resent", "confirmed",
                   "email_sent", "granted", "revoked", "nothing")

    async def _admin_account_page(self, request, admin, uid: int, errors: Optional[dict] = None, status: int = 200):
        s = self.store
        user = await asyncio.to_thread(s.user, uid)
        if not user:
            raise web.HTTPNotFound()
        sessions, apps, events, identities, left = await asyncio.gather(
            asyncio.to_thread(s.sessions, uid), asyncio.to_thread(s.app_tokens, uid), asyncio.to_thread(s.events, uid, 50),
            asyncio.to_thread(s.identities, uid), asyncio.to_thread(s.recovery_codes_left, uid))
        ok = request.query.get("ok", "")
        note = tr(f"accounts.admin_notes.{ok}") if ok in self.ADMIN_NOTES else ""
        return self._page(request, pages.admin_account(self._csrf(request)[0], admin, user, sessions, apps, events,
                                                       identities, left, note, errors, role=self._role(user),
                                                       admin_is_owner=self._is_owner(admin)), status)

    async def admin_account(self, request):
        admin = self._admin(request)
        return await self._admin_account_page(request, admin, int(request.match_info["uid"]))

    async def admin_invite(self, request):
        form, admin = await self._admin_form(request)
        if form is None:
            return admin
        shown = str(form.get("email", ""))[:254].strip()
        email, name = clean_email(shown), clean_name(str(form.get("name", "")))
        values = {"email": shown, "name": name}
        if not email:
            return await self._admin_list_page(request, admin, {"invite_email": tr("accounts.msg.email_invalid")}, values, 400)
        if name and not 2 <= len(name) <= 40:
            return await self._admin_list_page(request, admin, {"invite_name": tr("accounts.msg.name_length")}, values, 400)
        existing = await asyncio.to_thread(self.store.user_by_email, email)
        if existing and existing["email_verified_at"]:
            return await self._admin_list_page(request, admin, {
                "invite_email": tr("accounts.msg.admin_address_taken_by", id=int(existing["id"]))}, values, 400)
        if not await self._admin_mail_ok(admin, email):
            return await self._admin_list_page(request, admin, {"invite_email": tr("accounts.msg.too_many_mails")}, values, 429)
        local = email.partition("@")[0]
        name = name or (clean_name(local)[:40] if len(local) >= 2 else tr("accounts.admin.default_name"))
        _outcome, uid, token = await asyncio.to_thread(self.store.invite, email, name)
        self._later(self._send(email, *pages.invitation(name, f"{self.cfg.base_url}/welcome?token={quote(token)}")))
        await self._admin_logged(request, admin, uid, f"acct-{uid}", "admin_invited")
        raise web.HTTPSeeOther(f"/admin/accounts/{uid}?ok=invited")

    async def admin_change(self, request):
        form, admin = await self._admin_form(request)
        if form is None:
            return admin
        uid, action = int(request.match_info["uid"]), request.match_info["action"]
        user = await asyncio.to_thread(self.store.user, uid)
        if not user:
            raise web.HTTPNotFound()

        async def refuse(errors: dict, status: int = 400):
            return await self._admin_account_page(request, admin, uid, errors, status)

        if uid == admin["id"] and action in ("disable", "two-step", "delete", "email", "grant-admin", "revoke-admin"):
            return await refuse({"form": tr("accounts.msg.admin_not_own")})
        if self._is_owner(user) and not self._is_owner(admin) and uid != admin["id"]:
            return await refuse({"form": tr("accounts.msg.admin_owner_only")}, 403)
        target = app_id(user)

        async def logged(kind: str, detail: str = "") -> None:
            await self._admin_logged(request, admin, uid, target, kind, detail)

        ok = "nothing"
        if action == "disable":
            reason = " ".join(str(form.get("reason", "")).split())[:200]
            if await asyncio.to_thread(self.store.set_disabled, uid, True, reason):
                await logged("admin_disabled", reason)
                self._later(self._send(user["email"], *pages.account_disabled()))
                ok = "disabled"
        elif action == "enable":
            if await asyncio.to_thread(self.store.set_disabled, uid, False):
                await logged("admin_enabled")
                ok = "enabled"
        elif action == "logout":
            n = await asyncio.to_thread(self.store.delete_sessions, uid)
            if n:
                await logged("admin_logout_all", f"{n} device{'s' if n != 1 else ''}")
                ok = "logged_out"
        elif action == "apps":
            raw = str(form.get("id", ""))
            if raw == "all":
                n = await asyncio.to_thread(self.store.revoke_app_tokens, uid)
            else:
                n = int(raw.isascii() and raw.isdigit() and len(raw) <= 15
                        and await asyncio.to_thread(self.store.revoke_app_token_id, uid, int(raw)))
            if n:
                await logged("admin_app_revoked", f"{n} app{'s' if n != 1 else ''}")
                ok = "apps"
        elif action == "two-step":
            if not user["totp_enabled_at"]:
                ok = "nothing"
            elif clean_email(str(form.get("confirm_email", ""))) != user["email"]:
                return await refuse({"confirm_email": tr("accounts.msg.admin_confirm_email")})
            else:
                await asyncio.to_thread(self.store.disable_totp, uid)
                await logged("admin_2fa_reset")
                self._later(self._send(user["email"], *pages.two_step_changed(user["display_name"], False, self.cfg.base_url)))
                ok = "two_step"
        elif action == "resend":
            # a sign-up whose mail never arrived: a new link, which also asks for a new password
            # (whoever signed up with this address may not be whoever reads its inbox)
            if user["email_verified_at"]:
                ok = "nothing"
            elif not await self._admin_mail_ok(admin, user["email"]):
                return await refuse({"form": tr("accounts.msg.too_many_mails")}, 429)
            else:
                _outcome, _uid, token = await asyncio.to_thread(self.store.invite, user["email"], user["display_name"])
                if token:
                    self._later(self._send(user["email"], *pages.invitation(
                        user["display_name"], f"{self.cfg.base_url}/welcome?token={quote(token)}")))
                    await logged("admin_confirm_sent")
                    ok = "resent"
        elif action == "confirm-email":
            if await asyncio.to_thread(self.store.mark_confirmed, uid):
                await logged("admin_email_confirmed")
                ok = "confirmed"
        elif action == "email":
            email = clean_email(str(form.get("email", "")))
            if not email or email == user["email"]:
                return await refuse({"email": tr("accounts.msg.email_different")})
            if not await self._admin_mail_ok(admin, email):
                return await refuse({"email": tr("accounts.msg.too_many_mails")}, 429)
            token = await asyncio.to_thread(self.store.admin_request_email, uid, email)
            if not token:
                return await refuse({"email": tr("accounts.msg.admin_address_taken")})
            self._later(self._send(email, *pages.admin_email_change(user["display_name"],
                                                                    f"{self.cfg.base_url}/email/new?token={quote(token)}")))
            await logged("admin_email_change")
            ok = "email_sent"
        elif action == "delete":
            if clean_email(str(form.get("confirm_email", ""))) != user["email"]:
                return await refuse({"delete_email": tr("accounts.msg.admin_confirm_email")})
            if await asyncio.to_thread(self.store.delete_user, uid):
                # as when riders delete their own account: everything about it goes, its log
                # included; the admin's own log keeps only the id
                await self._admin_logged(request, admin, None, target, "admin_deleted")
                if user["email_verified_at"]:
                    self._later(self._send(user["email"], *pages.admin_deleted_account()))
            raise web.HTTPSeeOther("/admin?ok=deleted")
        elif action == "grant-admin":
            if self._is_owner(user):
                ok = "nothing"
            elif user["disabled_at"] or not user["email_verified_at"]:
                return await refuse({"form": tr("accounts.msg.admin_grant_needs")})
            elif await asyncio.to_thread(self.store.set_admin, uid, True, app_id(admin)):
                await logged("admin_granted")
                self._later(self._send(user["email"], *pages.admin_role_changed(user["display_name"], True, self.cfg.base_url)))
                ok = "granted"
        elif action == "revoke-admin":
            if await asyncio.to_thread(self.store.set_admin, uid, False):
                await logged("admin_revoked")
                self._later(self._send(user["email"], *pages.admin_role_changed(user["display_name"], False, self.cfg.base_url)))
                ok = "revoked"
        raise web.HTTPSeeOther(f"/admin/accounts/{uid}?ok={ok}")

    # ------------------------------------------------------ the mail server --
    MAIL_NOTES = ("saved", "reset")          # accounts.mail_notes.<key>

    async def _mail_page(self, request, admin, values: Optional[dict] = None, errors: Optional[dict] = None,
                         note: str = "", status: int = 200) -> web.Response:
        current = await asyncio.to_thread(self.mail_settings)
        ok = request.query.get("ok", "")
        note = note or (tr(f"accounts.mail_notes.{ok}") if ok in self.MAIL_NOTES else "")
        return self._page(request, pages.admin_mail(
            self._csrf(request)[0], admin, current, {name: var for name, _attr, var in Config.MAIL_FIELDS},
            can_change=self._is_owner(admin), fixed=self.mail_fixed, local_test=self.mail_is_local_test(),
            values=values, errors=errors, note=note), status)

    async def admin_mail(self, request):
        return await self._mail_page(request, self._admin(request))

    def _owner_only(self, admin) -> None:
        if not self._is_owner(admin):
            raise web.HTTPForbidden(text=pages.admin_denied(tr("accounts.msg.owners_only"), tr("accounts.msg.owners_only_mail")),
                                    content_type="text/html")

    async def admin_mail_change(self, request):
        form, admin = await self._admin_form(request)
        if form is None:
            return admin
        action = request.match_info["action"]
        if action == "test":
            return await self._mail_test(request, admin)
        self._owner_only(admin)
        current = await asyncio.to_thread(self.mail_settings)
        if action == "reset":
            if await asyncio.to_thread(self.store.forget_settings, "mail."):
                self.reload_mail()
                await self._admin_logged(request, admin, None, "the mail server", "admin_mail_settings", "back to the environment's")
            raise web.HTTPSeeOther("/admin/mail?ok=reset")
        values, errors = parse_mail_form(form)
        password, clear = str(form.get("password", "")), form.get("clear_password") == "yes"
        if len(password) > 512 or any(ch in password for ch in "\r\n\0"):
            errors["password"] = tr("accounts.mail_form.bad_password")
        new_password = "" if clear else (password or current["password"][0])
        if not errors:
            try:
                self._smtp({**values, "password": new_password})       # SmtpMailer's own checks (no plain text off this machine)
            except MailError as e:
                errors["form"] = str(e)
        if errors:
            return await self._mail_page(request, admin, values, errors, status=400)
        # a field is saved when it was saved before or is changed now: one left as the
        # environment set it keeps following the environment
        saved, changed = {}, []
        for name in ("host", "port", "tls", "user", "sender"):
            old, source = current[name]
            if source == "saved" or str(values[name]) != str(old):
                saved["mail." + name] = str(values[name])
            if str(values[name]) != str(old):
                changed.append(name)
        if clear or password:
            saved["mail.password"] = self.vault.seal("settings:mail.password", new_password) if new_password else ""
            if new_password != current["password"][0]:
                changed.append("password cleared" if clear else "password")
        if saved:
            await asyncio.to_thread(self.store.save_settings, saved, app_id(admin))
            self.reload_mail()
        if changed:
            await self._admin_logged(request, admin, None, "the mail server", "admin_mail_settings", ", ".join(changed))
        raise web.HTTPSeeOther("/admin/mail?ok=saved")

    async def _mail_test(self, request, admin) -> web.Response:
        """Send a test email to the administrator's own address, now, and say how it went."""
        if not await self._allow(f"mail-test:{admin['id']}", *MAIL_TESTS):
            return await self._mail_page(request, admin, errors={"test": tr("accounts.msg.too_many_mails")}, status=429)
        try:
            await asyncio.to_thread(self.mailer.send, admin["email"], *pages.test_email(self.cfg.base_url))
        except MailError as e:
            await self._admin_logged(request, admin, None, "the mail server", "admin_mail_test", "failed")
            return await self._mail_page(request, admin, errors={"test": tr("accounts.mail_test.failed", error=str(e))}, status=502)
        except Exception as e:           # whatever the mailer raised: its type, never its text (it may echo the login)
            await self._admin_logged(request, admin, None, "the mail server", "admin_mail_test", "failed")
            return await self._mail_page(request, admin, errors={"test": tr("accounts.mail_test.failed_type", error=type(e).__name__)}, status=502)
        await self._admin_logged(request, admin, None, "the mail server", "admin_mail_test", "sent")
        return await self._mail_page(request, admin, note=tr("accounts.mail_test.sent", email=admin["email"]))

    # ------------------------------------------------- links an admin sends --
    async def welcome_form(self, request):
        token = request.query.get("token", "")
        user = await asyncio.to_thread(self.store.token_user, token, "invite") if 0 < len(token) <= 128 else None
        if not user or user["email_verified_at"]:
            return self._page(request, pages.bad_link("invite"), 400)
        csrf, new = self._csrf(request)
        return self._page(request, pages.welcome(csrf, token, user["email"], {"name": user["display_name"]}), new_csrf=new)

    async def welcome(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request, tr("accounts.msg.open_link_again"))
        token = str(form.get("token", ""))
        user = await asyncio.to_thread(self.store.token_user, token, "invite") if 0 < len(token) <= 128 else None
        if not user or user["email_verified_at"]:
            return self._page(request, pages.bad_link("invite"), 400)
        name = clean_name(str(form.get("name", "")))
        password, password2 = str(form.get("password", "")), str(form.get("password2", ""))
        errors: dict[str, str] = {}
        if not 2 <= len(name) <= 40:
            errors["name"] = tr("accounts.msg.name_length")
        if form.get("terms") != "yes":
            errors["terms"] = tr("accounts.msg.terms")
        if not errors:
            errors = await self._new_password_errors(password, password2, user["email"], name)
        if errors:
            return self._page(request, pages.welcome(str(form.get("csrf", "")), token, user["email"], {"name": name}, errors), 400)
        done = await asyncio.to_thread(self.store.accept_invite, token, name, await self._hash(password), TERMS_VERSION)
        if not done:
            return self._page(request, pages.bad_link("invite"), 400)
        await self._event(request, done["id"], "invite_accepted")
        log.info("invitation accepted: user %s", done["id"])
        return self._page(request, pages.verified(done["display_name"]))

    async def new_email(self, request):
        """An administrator's link to move an account to this address: a button to confirm (a
        mail scanner opening the link changes nothing)."""
        confirm = request.method == "POST"
        fields = await request.post() if confirm else request.query
        if confirm and not self._csrf_ok(request, fields):
            return self._expired_form(request, tr("accounts.msg.open_link_again"))
        token = str(fields.get("token", ""))[:128]
        if not confirm:
            email = await asyncio.to_thread(self.store.admin_email_pending, token) if token else None
            if not email:
                return self._page(request, pages.bad_link("email"), 400)
            csrf, new = self._csrf(request)
            return self._page(request, pages.confirm_new_email(csrf, token, email), new_csrf=new)
        done = await asyncio.to_thread(self.store.admin_change_email, token) if token else None
        if not done:
            return self._page(request, pages.bad_link("email"), 400)
        user, old = done
        await self._event(request, user["id"], "email_changed")
        self._later(self._send(old, *pages.admin_email_changed()))
        return self._page(request, pages.message(tr("accounts.msg.new_email_title"), tr("accounts.msg.new_email_text")))

    async def admin_again(self, request):
        """A change needed a fresher login: say so, with the button that logs in again."""
        self._admin(request)
        nxt = self._clean_next(request.query.get("next", "")) or "/admin"
        return self._page(request, pages.log_in_again(self._csrf(request)[0], nxt,
                                                      tr("accounts.msg.admin_needs_fresh")))

    async def login_again(self, request):
        """End this login and log in again, then go back to ``next`` (an admin page or a
        race server sign-in)."""
        form = await request.post()
        if not request[USER]:
            raise web.HTTPSeeOther("/login")
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        await asyncio.to_thread(self.store.delete_session, request[SESSION])
        await self._event(request, request[USER]["id"], "logout")
        resp = web.HTTPSeeOther("/login")
        self._log_out(resp)
        nxt = self._clean_next(str(form.get("next", "")))
        if nxt:
            self._cookie(resp, NEXT_COOKIE, nxt, 600)
        raise resp

    async def terms(self, request):
        return self._page(request, pages.legal("terms", self.cfg.operator, self.cfg.operator_country, self.cfg.privacy_email, TERMS_VERSION))

    async def privacy(self, request):
        return self._page(request, pages.legal("privacy", self.cfg.operator, self.cfg.operator_country, self.cfg.privacy_email, TERMS_VERSION))

    async def stylesheet(self, request):
        return web.FileResponse(STATIC / "accounts.css")

    async def script(self, request):
        return web.FileResponse(STATIC / "accounts.js")

    # ----------------------------------------------------------------- app --
    @web.middleware
    async def _harden(self, request, handler):
        request[USER] = request[SESSION] = None
        self._check_proxy(request)
        session = names.first(request.cookies, self._session_cookie, "")
        if 20 <= len(session) <= 128 and not request.path.startswith("/static/"):
            request[USER] = await asyncio.to_thread(self.store.session_user, session)
            request[SESSION] = session if request[USER] else None
        try:
            resp = await handler(request)
        except web.HTTPException as e:
            if e.status == 404:
                resp = self._page(request, pages.message(tr("accounts.msg.not_found"), tr("accounts.msg.not_found_text")), 404)
            elif e.status == 413:
                resp = self._page(request, pages.message(tr("accounts.msg.too_large"), tr("accounts.msg.too_large_text")), 413)
            else:
                resp = e
        h = resp.headers
        if "Content-Security-Policy" not in h:      # a page may widen it (only the simbici approval does)
            h["Content-Security-Policy"] = ("default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; form-action 'self'; "
                                            "frame-ancestors 'none'; base-uri 'none'")
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"          # the confirm page's address holds the link's token
        if not request.path.startswith("/static/"):
            h["Cache-Control"] = "no-store"
        if self.cfg.secure:
            h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if isinstance(resp, web.HTTPException):
            raise resp
        return resp

    async def _purge_loop(self) -> None:
        while True:
            try:
                n = await asyncio.to_thread(self.store.purge)
                if n:
                    log.info("forgot %d sign-ups that were never confirmed", n)
            except Exception:
                log.exception("purge failed")
            await asyncio.sleep(PURGE_EVERY_S)

    def app(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024, middlewares=[language_middleware(), self._harden])
        app[ACCOUNTS] = self
        r = app.router
        r.add_get("/", self.home)
        r.add_get("/healthz", self.health)
        r.add_get("/signup", self.signup_form)
        r.add_post("/signup", self.signup)
        r.add_get("/signup/sent", self.signup_sent)
        r.add_get("/verify", self.verify_form)
        r.add_post("/verify", self.verify)
        r.add_get("/login", self.login_form)
        r.add_post("/login", self.login)
        r.add_get("/login/code", self.code_form)
        r.add_post("/login/code", self.code)
        r.add_get("/login/{provider:[a-z]+}", self.provider_start)
        r.add_get("/login/{provider:[a-z]+}/callback", self.provider_callback)
        r.add_get("/account/security", self.security)
        r.add_post("/account/sessions/end", self.session_end)
        r.add_post("/account/2fa/start", self.totp_start)
        r.add_post("/account/2fa/confirm", self.totp_confirm)
        r.add_post("/account/2fa/codes", self.totp_codes)
        r.add_post("/account/2fa/disable", self.totp_disable)
        r.add_post("/account/connect/{provider:[a-z]+}", self.provider_connect)
        r.add_post("/account/disconnect/{provider:[a-z]+}", self.provider_disconnect)
        r.add_post("/account/confirm/{provider:[a-z]+}", self.provider_reauth)
        r.add_post("/logout", self.logout)
        r.add_post("/logout/everywhere", self.logout)
        r.add_get("/account", self.account)
        for path, handler in (("/account/profile", self.rider_profile),
                              ("/account/{action:email|export|delete|erase}", self.account_action),
                              ("/account/email/confirm", self.confirm_email)):
            r.add_get(path, handler)
            r.add_post(path, handler)
        r.add_get("/account/password", self.password_form)
        r.add_post("/account/password", self.password_change)
        r.add_get("/forgot", self.forgot_form)
        r.add_post("/forgot", self.forgot)
        r.add_get("/forgot/sent", self.forgot_sent)
        r.add_get("/reset", self.reset_form)
        r.add_post("/reset", self.reset)
        for path in names.both("/connect/simbici"):     # apps from before the rename ask at the old path
            r.add_get(path, self.connect_form)
            r.add_post(path, self.connect)
        r.add_post("/account/apps/revoke", self.apps_revoke)
        r.add_post("/api/connect/token", self.api_token)
        r.add_get("/api/me", self.api_me)
        r.add_post("/api/progress", self.api_progress)
        r.add_get("/account/achievements", self.progress_page)
        r.add_get("/api/activities", self.api_activities)
        r.add_post("/api/activities", self.api_activities)
        r.add_get("/api/activities/{aid}", self.api_activities)
        r.add_get("/account/activities", self.ride_history)
        r.add_get("/account/activities/{aid}.tcx", self.ride_detail)
        r.add_get("/account/activities/{aid}", self.ride_detail)
        r.add_post("/account/activities/{aid}/delete", self.delete_activity)
        r.add_get("/api/profile", self.api_profile)
        r.add_post("/api/profile", self.api_profile)
        r.add_post("/api/token/revoke", self.api_revoke)
        r.add_post("/api/introspect", self.api_introspect)
        r.add_get("/admin", self.admin_home)
        r.add_get("/admin/again", self.admin_again)
        r.add_get("/admin/accounts/{uid:[0-9]{1,18}}", self.admin_account)
        r.add_post("/admin/accounts/{uid:[0-9]{1,18}}/{action:disable|enable|logout|apps|two-step|resend|confirm-email"
                   "|email|delete|grant-admin|revoke-admin}", self.admin_change)
        r.add_post("/admin/invite", self.admin_invite)
        r.add_get("/admin/mail", self.admin_mail)
        r.add_post("/admin/mail/{action:save|test|reset}", self.admin_mail_change)
        r.add_get("/welcome", self.welcome_form)
        r.add_post("/welcome", self.welcome)
        r.add_get("/email/new", self.new_email)
        r.add_post("/email/new", self.new_email)
        r.add_post("/login/again", self.login_again)
        r.add_get("/terms", self.terms)
        r.add_get("/privacy", self.privacy)
        r.add_get("/static/accounts.css", self.stylesheet)
        r.add_get("/static/accounts.js", self.script)

        async def background(app):
            task = asyncio.ensure_future(self._purge_loop())
            yield
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await self.idle()
            self.store.close()
        app.cleanup_ctx.append(background)
        return app


def is_loopback(host: str) -> bool:
    import ipaddress
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def run(host: str = "127.0.0.1", port: int = 8767, behind_proxy: bool = False) -> None:
    cfg = Config.from_env(base_url=f"http://127.0.0.1:{port}", behind_proxy=behind_proxy)
    local = is_loopback(host)
    cfg.check(public=not local)
    accounts = Accounts(cfg)
    print(f"simbici accounts on {host}:{port}  (riders reach it at {cfg.base_url})")
    if local and not behind_proxy and not is_loopback(urlsplit(cfg.base_url).hostname or ""):
        print("  only this machine can reach it: if an HTTPS proxy here forwards riders to it, start it with "
              "--behind-proxy, or every rider shares the proxy's address for the limits")
    m = accounts.mail_settings()
    print(f"  mail goes through {m['host'][0]}:{m['port'][0]} ({m['host'][1]}); the database is schema {accounts.store.version()}")
    if accounts.mail_is_local_test():
        print("  " + tr("accounts.startup.local_mail", lang="en"))
    web.run_app(accounts.app(), host=host, port=port, print=None)
