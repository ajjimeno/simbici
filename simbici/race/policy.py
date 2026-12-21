"""What a race server allows, and how it keeps abuse down.

The rules (docs/racing.md, "Access, limits and abuse") are decided here and applied by the
hub (hub.RaceHub):

- ``Policy``: the numbers (who organises, how many bots, private-ride limits, ...), with
  defaults, loaded from an optional JSON file (``simbici race-server --config``).
- ``TextRules``: names and event titles: length, characters, no links, a banned-word list
  matched on whole words (case, accents and look-alike digits ignored: "Scunthorpe" passes).
- ``PRESETS``: the only messages riders can send during a race (no free text).
- ``Plausibility``: per rider in a live race: power over 5 s / 20 min, speed and distance
  jumps. Implausible power is capped; anything implausible flags the result "under review".
- ``NoShows``: riders who sign up and don't start 3 times in 30 days sit out 7 days.
- ``ProfileChanges``: weight and FTP may change by a lot only once a day.
- ``Moderation``: the server owner's ban list (rider ids and addresses, each with a reason
  and an optional expiry), hidden events and added organisers in ``<data>/moderation.json``,
  and the append-only ``<data>/moderation.log.jsonl``.
- ``Reviews``: flagged results and their evidence until an admin decides (``reviews.json``).

Everything is pure Python with explicit clocks so the tests can drive it.
"""
from __future__ import annotations

import collections
import ipaddress
import json
import math
import os
import re
import threading
import time
import unicodedata
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Iterable, Optional

DAY = 86400.0
DEFAULT_WORDS = Path(__file__).with_name("banned_words.txt")


# ---------------------------------------------------------------------- policy --
@dataclass
class Policy:
    organisers: list = field(default_factory=list)   # rider ids that may add public calendar events
    max_bots_per_event: int = 100
    max_total_bots: int = 2000          # bots racing at once on the whole server
    max_live_races: int = 50            # races at once on the whole server
    max_ahead_days: int = 90            # how far ahead an event may start
    private_max_riders: int = 20        # real riders in a private ride
    private_max_bots: int = 50
    private_upcoming_per_rider: int = 3
    private_per_day_per_address: int = 10
    enforce_categories: bool = True     # own category or a harder one, whatever the creator says
    banned_words_file: str = ""         # "" = the list shipped with simbici
    say_every_s: float = 5.0            # preset messages: one per rider this often
    noshow_limit: int = 3               # sign-ups not started ...
    noshow_window_days: int = 30        # ... in this many days ...
    noshow_cooldown_days: int = 7       # ... and no sign-ups for this long
    max_wkg_5s: float = 25.0            # power over 5 s above this is capped and flagged
    max_wkg_20min: float = 7.0          # power held over 20 min above this is flagged
    speed_power_ratio: float = 1.2      # riding further in a minute than this x the reported power gives
                                        # (engine power check, generous aero and draft) is flagged; 0: off
    speed_power_action: str = "flag"    # "flag": under review; "clamp": also held to that distance
    weight_change_kg: float = 2.0       # a bigger weight change ...
    ftp_change_pct: float = 10.0        # ... or FTP change ...
    profile_change_every_days: float = 1.0   # ... only this often
    route_keep_days: float = 30.0       # stored routes no event uses are deleted after this long (0: never)

    @classmethod
    def load(cls, path: Optional[Path] = None, **over) -> "Policy":
        """Defaults, then the JSON file's keys (unknown keys are an error: a typo should not
        silently leave a limit at its default), then ``over``."""
        p = cls()
        data: dict = {}
        if path:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"{path}: a JSON object")
        names = {f.name: f for f in fields(cls)}
        for k, v in {**data, **{k: v for k, v in over.items() if v is not None}}.items():
            if k not in names:
                raise ValueError(f"unknown race server setting {k!r} (one of {', '.join(names)})")
            cur = getattr(p, k)
            if isinstance(cur, bool):
                v = bool(v)
            elif isinstance(cur, int):
                v = int(v)
            elif isinstance(cur, float):
                v = float(v)
            elif isinstance(cur, list):
                if not isinstance(v, list):
                    raise ValueError(f"{k}: a list")
                v = [str(x) for x in v]
            else:
                v = str(v)
            setattr(p, k, v)
        if p.speed_power_action not in ("flag", "clamp"):
            raise ValueError("speed_power_action: flag or clamp")
        return p

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------------ text --
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g",
                       "@": "a", "$": "s", "!": "i", "|": "i", "+": "t"})
_URL = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://|\bwww\.|\b[a-z0-9-]{2,}\s*(\.|\(dot\)|\[dot\])\s*"
                  r"(com|net|org|io|gg|tv|xyz|ru|cn|info|biz|me|co|uk|de|fr|es|it|nl|au|us|ly|link|app|site|"
                  r"online|club|shop|top|live|stream)\b|@[a-z0-9_]{3,}\b)")
_SUFFIXES = ("", "s", "es", "ed", "er", "ers", "ing", "in", "y", "z")
NAME_CHARS = re.compile(r"^[\w .,'&()+/#-]+$", re.UNICODE)
TITLE_CHARS = re.compile(r"^[\w .,'&()+/#:!?%-]+$", re.UNICODE)


def _fold(s: str) -> str:
    """Lower case, accents off, look-alike digits as letters."""
    s = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", s))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.lower().translate(_LEET)


def _squeeze(w: str) -> str:
    """Runs of one letter as one ("fuuuck" -> "fuck")."""
    return re.sub(r"(.)\1+", r"\1", w)


class TextRules:
    """Checks names and titles. ``problem(text, kind)`` returns what is wrong, or ""."""

    def __init__(self, words: Iterable[str] = ()):
        self.words = {_fold(w.strip()) for w in words if w.strip() and not w.strip().startswith("#")}
        self.squeezed = {_squeeze(w) for w in self.words}

    @classmethod
    def from_file(cls, path: Optional[Path] = None) -> "TextRules":
        p = Path(path) if path else DEFAULT_WORDS
        return cls(p.read_text(encoding="utf-8").splitlines())

    def _bad_word(self, word: str) -> bool:
        for w in (word, _squeeze(word)):
            for suffix in _SUFFIXES:
                if suffix and not w.endswith(suffix):
                    continue
                stem = w[:len(w) - len(suffix)] if suffix else w
                if stem in self.words or stem in self.squeezed:
                    return True
        return False

    def banned(self, text: str) -> bool:
        """A banned word, as a whole word (also spelled out with spaces or dots: "f u c k")."""
        tokens = re.findall(r"[a-z]+", _fold(text))
        if any(self._bad_word(t) for t in tokens):
            return True
        run: list = []
        for t in tokens + [""]:          # single letters in a row make a word too
            if len(t) == 1:
                run.append(t)
                continue
            if len(run) >= 3 and self._bad_word("".join(run)):
                return True
            run = []
        return False

    def problem(self, text: str, kind: str = "name") -> str:
        """kind "name" (riders: 2-24 characters), "title" (events: 3-80), "text" (a
        description: links and banned words only)."""
        s = " ".join(str(text or "").split())
        if any(unicodedata.category(ch)[0] == "C" for ch in s):
            return f"the {kind} has control characters"
        if kind == "name":
            if not 2 <= len(s) <= 24:
                return "a name of 2 to 24 characters"
            if not NAME_CHARS.match(s):
                return "names may use letters, digits, spaces and . , ' & ( ) + / # -"
        elif kind == "title":
            if not 3 <= len(s) <= 80:
                return "a title of 3 to 80 characters"
            if not TITLE_CHARS.match(s):
                return "titles may use letters, digits, spaces and . , ' & ( ) + / # : ! ? % -"
        if _URL.search(s):
            return f"no links or handles in the {kind}"
        if self.banned(s):
            return f"that {kind} is not allowed here: choose another"
        return ""


# --------------------------------------------------------------------- presets --
# The only things riders can say during a race: ids on the wire, text shown by simbici.
PRESETS = {
    "ride_on": "Ride on 👍",
    "nice_pull": "Nice pull!",
    "on_wheel": "On your wheel",
    "pull_through": "Pull through?",
    "attack": "Attack! 💥",
    "regroup": "Easy, let's regroup",
    "hello": "Hello 👋",
    "thanks": "Thanks!",
    "good_race": "Good race 🏁",
}


# ----------------------------------------------------------------- plausibility --
class Plausibility:
    """One real rider's reports in one race. ``check(t, state)`` takes the raw state (before
    protocol.clean_rider_state clamps it) at wall time ``t`` and returns the power the engine
    may use (capped at max_wkg_5s x weight), adding to ``reasons`` what looked implausible:

    - "power_5s": average power over the last 5 s above max_wkg_5s W/kg
    - "power_20min": average over the last 20 min above max_wkg_20min W/kg
    - "speed": a speed over protocol.MAX_SPEED_KMH
    - "distance": the distance jumped by more than the top speed allows since the last report
    - "speed_power": (added by the hub from the engine's power check) further than the
      reported power can take them; ``speed_power`` then holds the evidence
    """
    W5, W20 = 5.0, 1200.0
    BUCKET_S = 10.0

    def __init__(self, weight_kg: float, policy: Policy, max_speed_kmh: float = 120.0):
        self.weight = max(30.0, float(weight_kg or 75.0))
        self.policy = policy
        self.vmax = max_speed_kmh / 3.6
        self.reasons: set = set()
        self.short: collections.deque = collections.deque()     # (t, power) for the 5 s window
        self.buckets: collections.deque = collections.deque()   # [start, joules, seconds] per 10 s
        self.last_t: Optional[float] = None
        self.last_p = 0.0
        self.last_d: Optional[float] = None
        self.first_t: Optional[float] = None
        # the evidence a person reviewing a flag looks at (policy.Reviews, the admin pages)
        self.reports = 0
        self.peak_power = 0.0          # the highest single report, W
        self.peak_5s = 0.0             # the highest 5 s average, W
        self.peak_20min = 0.0          # the highest 20 min average, W
        self.top_speed = 0.0           # km/h, as reported
        self.max_jump = 0.0            # m: the biggest distance jump beyond what the top speed allows
        self.speed_power: Optional[dict] = None    # the engine's power check, when it flagged them

    @staticmethod
    def _f(v: Any) -> Optional[float]:
        try:
            v = float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        return v if math.isfinite(v) else None

    def _add_energy(self, t0: float, t1: float, p: float) -> None:
        while t0 < t1:
            start = math.floor(t0 / self.BUCKET_S) * self.BUCKET_S
            end = min(t1, start + self.BUCKET_S)
            if not self.buckets or self.buckets[-1][0] != start:
                self.buckets.append([start, 0.0, 0.0])
            self.buckets[-1][1] += p * (end - t0)
            self.buckets[-1][2] += end - t0
            t0 = end
        while self.buckets and self.buckets[0][0] < t1 - self.W20 - self.BUCKET_S:
            self.buckets.popleft()

    def avg_5s(self, t: float) -> Optional[float]:
        """Average power over [t-5, t], or None while that window isn't covered yet."""
        if self.first_t is None or t - self.first_t < self.W5:
            return None
        lo, e = t - self.W5, 0.0
        pts = list(self.short)
        for i, (ti, pi) in enumerate(pts):
            nxt = pts[i + 1][0] if i + 1 < len(pts) else t
            a, b = max(ti, lo), min(nxt, t)
            if b > a:
                e += pi * (b - a)
        return e / self.W5

    def avg_20min(self, t: float) -> Optional[float]:
        if self.first_t is None or t - self.first_t < self.W20:
            return None
        lo = t - self.W20
        e = sum(b[1] for b in self.buckets if b[0] >= lo)
        return e / self.W20

    def check(self, t: float, state: Any) -> Optional[float]:
        if not isinstance(state, dict):
            return None
        p = self._f(state.get("power"))
        p = max(0.0, p) if p is not None else 0.0
        v = self._f(state.get("speed_kmh"))
        d = self._f(state.get("distance"))
        self.reports += 1
        self.peak_power = max(self.peak_power, p)
        if v is not None:
            self.top_speed = max(self.top_speed, v)
        if v is not None and v > self.vmax * 3.6 + 0.05:
            self.reasons.add("speed")
        if d is not None and self.last_d is not None and self.last_t is not None:
            allowed = self.vmax * (max(0.0, t - self.last_t) + 2.0) + 25.0
            if d - self.last_d > allowed:
                self.reasons.add("distance")
                self.max_jump = max(self.max_jump, d - self.last_d - allowed)
        if self.last_t is not None:
            # the last power held until now (a long silence counts as 5 s at most)
            self._add_energy(max(self.last_t, t - self.W5), t, self.last_p)
        else:
            self.first_t = t
        cap = self.policy.max_wkg_5s * self.weight
        self.short.append((t, p))                  # what they claimed, for the 5 s average
        while len(self.short) > 1 and self.short[1][0] <= t - self.W5:
            self.short.popleft()
        a5 = self.avg_5s(t)
        if a5 is not None:
            self.peak_5s = max(self.peak_5s, a5)
        if (a5 is not None and a5 > cap) or p > 2 * cap:      # held for 5 s, or absurd at once
            self.reasons.add("power_5s")
        a20 = self.avg_20min(t)
        if a20 is not None:
            self.peak_20min = max(self.peak_20min, a20)
        if a20 is not None and a20 > self.policy.max_wkg_20min * self.weight:
            self.reasons.add("power_20min")
        self.last_t, self.last_p = t, min(p, cap)
        if d is not None:
            self.last_d = d if self.last_d is None else max(self.last_d, d)
        return min(p, cap)


    def evidence(self) -> dict:
        """What the flag rests on, for the person reviewing it (never public)."""
        w = self.weight
        return {"reports": self.reports, "weight_kg": round(w, 1),
                "peak_power_w": round(self.peak_power), "peak_wkg": round(self.peak_power / w, 1),
                "peak_5s_wkg": round(self.peak_5s / w, 1), "peak_20min_wkg": round(self.peak_20min / w, 1),
                "top_speed_kmh": round(self.top_speed, 1), "max_jump_m": round(self.max_jump),
                **({"speed_power": self.speed_power} if self.speed_power else {}),
                "limits": {"max_wkg_5s": self.policy.max_wkg_5s, "max_wkg_20min": self.policy.max_wkg_20min,
                           "max_speed_kmh": round(self.vmax * 3.6)}}


REVIEW_TEXT = {"power_5s": "power over 5 s", "power_20min": "power over 20 min",
               "speed": "speed", "distance": "distance jump", "speed_power": "speed for the power"}


# -------------------------------------------------------------- JSON book files --
class _Book:
    """A small JSON file kept in memory, written atomically on every change."""

    def __init__(self, path: Path, default: Any):
        self.path = Path(path)
        self._default = default
        self._data: Any = None
        self._mtime: Optional[tuple] = None
        self._lock = threading.Lock()

    def data(self) -> Any:
        """The file's contents (re-read when the file changed on disk: a CLI edits it)."""
        mtime = self._stamp()
        if self._data is None or mtime != self._mtime:
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                d = None
            self._data = d if isinstance(d, type(self._default)) else json.loads(json.dumps(self._default))
            self._mtime = mtime
        return self._data

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".part")
            tmp.write_text(json.dumps(self._data, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            self._mtime = self._stamp()

    def _stamp(self) -> Optional[tuple]:
        """What tells a changed file: not the time alone (two quick edits, from the CLI, can
        share a timestamp tick); every save replaces the file, so a new inode, and its size."""
        try:
            st = self.path.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_ino, st.st_size)


class NoShows(_Book):
    """``{rider id: [unix times of sign-ups not started]}`` (``<data>/noshows.json``)."""

    def __init__(self, path: Path, policy: Policy):
        super().__init__(path, {})
        self.policy = policy

    def record(self, rid: str, at: float) -> None:
        d = self.data()
        keep = at - self.policy.noshow_window_days * DAY
        d[rid] = [t for t in d.get(rid, []) if isinstance(t, (int, float)) and t > keep] + [round(at, 1)]
        for k in [k for k, v in d.items() if not v or max(v) < keep]:      # forget the old ones
            del d[k]
        self.save()

    def blocked_until(self, rid: str, now: float) -> Optional[float]:
        """When this rider may sign up again, or None if they may now."""
        times = sorted(t for t in self.data().get(rid, []) if isinstance(t, (int, float))
                       and t > now - self.policy.noshow_window_days * DAY)
        if len(times) < self.policy.noshow_limit:
            return None
        until = times[-1] + self.policy.noshow_cooldown_days * DAY
        return until if until > now else None


class ProfileChanges(_Book):
    """Each rider's last weight and FTP, and when they last changed by a lot
    (``<data>/profile_changes.json``)."""

    def __init__(self, path: Path, policy: Policy):
        super().__init__(path, {})
        self.policy = policy

    def problem(self, rid: str, weight_kg: float, ftp_w: int, now: float) -> str:
        """What is wrong with these numbers for this rider now ("" = fine). A big change is
        allowed once per profile_change_every_days."""
        cur = self.data().get(rid)
        if not isinstance(cur, dict):
            return ""
        every = self.policy.profile_change_every_days * DAY
        w, f = cur.get("w"), cur.get("f")
        if isinstance(w, (int, float)) and abs(weight_kg - w) > self.policy.weight_change_kg \
                and now - float(cur.get("w_at") or 0) < every:
            return (f"your weight changed by more than {self.policy.weight_change_kg:g} kg since your last "
                    "big change: a big change is allowed once a day")
        if isinstance(f, (int, float)) and f > 0 and abs(ftp_w - f) > f * self.policy.ftp_change_pct / 100 \
                and now - float(cur.get("f_at") or 0) < every:
            return (f"your FTP changed by more than {self.policy.ftp_change_pct:g}% since your last big "
                    "change: a big change is allowed once a day")
        return ""

    def record(self, rid: str, weight_kg: float, ftp_w: int, now: float) -> None:
        d = self.data()
        cur = d.get(rid) if isinstance(d.get(rid), dict) else {}
        new = dict(cur)
        w, f = cur.get("w"), cur.get("f")
        if not isinstance(w, (int, float)) or abs(weight_kg - w) > self.policy.weight_change_kg:
            new["w_at"] = round(now, 1) if isinstance(w, (int, float)) else 0
        if not isinstance(f, (int, float)) or abs(ftp_w - f) > (f or 0) * self.policy.ftp_change_pct / 100:
            new["f_at"] = round(now, 1) if isinstance(f, (int, float)) else 0
        new["w"], new["f"] = round(weight_kg, 1), int(ftp_w)
        if new != cur:
            d[rid] = new
            self.save()


class Moderation(_Book):
    """The server owner's list: ``{"riders": [...], "addresses": [...], "hidden_events": [...],
    "organisers": [...], "details": {"riders:ID": {"reason", "by", "at", "until"}}}``
    (``<data>/moderation.json``; addresses may be networks like ``203.0.113.0/24``; a ban
    with ``until`` stops counting at that unix time; ``organisers`` add to the policy's) and
    the append-only log ``<data>/moderation.log.jsonl`` (one JSON object a line)."""

    KEYS = ("riders", "addresses", "hidden_events", "organisers")
    ACTIONS = {"riders": ("ban", "unban"), "addresses": ("ban", "unban"), "hidden_events": ("hide", "unhide"),
               "organisers": ("organiser_add", "organiser_remove")}
    LOG_TAIL_BYTES = 4 * 1024 * 1024        # the log viewer reads this much of the end of the file

    def __init__(self, data_dir: Path, clock=time.time):
        super().__init__(Path(data_dir) / "moderation.json", {k: [] for k in self.KEYS})
        self.log_path = Path(data_dir) / "moderation.log.jsonl"
        self.clock = clock
        self._nets: tuple = (None, [])

    def data(self) -> dict:
        d = super().data()
        for k in self.KEYS:
            if not isinstance(d.get(k), list):
                d[k] = []
        if not isinstance(d.get("details"), dict):
            d["details"] = {}
        return d

    def detail(self, key: str, value: str) -> dict:
        got = self.data()["details"].get(f"{key}:{value}")
        return got if isinstance(got, dict) else {}

    def expired(self, key: str, value: str) -> bool:
        until = self.detail(key, value).get("until")
        return isinstance(until, (int, float)) and until <= self.clock()

    def _active(self, key: str) -> list:
        return [v for v in self.data()[key] if not self.expired(key, v)]

    def _networks(self) -> list:
        addrs = self._active("addresses")
        if self._nets[0] != addrs:
            nets = []
            for a in addrs:
                try:
                    n = ipaddress.ip_network(str(a), strict=False)
                    v4 = getattr(n.network_address, "ipv4_mapped", None)
                    if v4 and n.prefixlen >= 96:        # requests come as plain IPv4 (netguard.client_address)
                        n = ipaddress.ip_network((int(v4), n.prefixlen - 96))
                    nets.append(n)
                except ValueError:
                    pass
            self._nets = (list(addrs), nets)
        return self._nets[1]

    def rider_banned(self, rid: Optional[str]) -> bool:
        return bool(rid) and rid in self.data()["riders"] and not self.expired("riders", rid)

    def address_banned(self, ip: Optional[str]) -> bool:
        try:
            a = ipaddress.ip_address(str(ip or ""))
        except ValueError:
            return False
        return any(a in n for n in self._networks())

    def hidden(self, eid: str) -> bool:
        return eid in self.data()["hidden_events"]

    def organisers(self) -> list:
        return list(self.data()["organisers"])

    def log(self, action: str, **kw) -> None:
        """Append one line to the moderation log (never rewritten)."""
        rec = {"at": round(self.clock(), 3), "action": action,
               **{k: v for k, v in kw.items() if v not in (None, "")}}
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def read_log(self, limit: int = 300, action: str = "", rider: str = "", event: str = "") -> list:
        """The newest entries first (from the end of the file), filtered: ``action`` exactly,
        ``rider`` / ``event`` as the entry's rider_id (or one of its flagged riders) / event_id."""
        try:
            with open(self.log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - self.LOG_TAIL_BYTES))
                raw = f.read()
        except OSError:
            return []
        lines = raw.split(b"\n")
        if size > self.LOG_TAIL_BYTES:
            lines = lines[1:]                 # the first one is cut
        out = []
        for line in reversed(lines):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            if action and rec.get("action") != action:
                continue
            if event and rec.get("event_id") != event:
                continue
            if rider and rec.get("rider_id") != rider and not (isinstance(rec.get("riders"), dict) and rider in rec["riders"]):
                continue
            out.append(rec)
            if len(out) >= limit:
                break
        return out

    def change(self, key: str, value: str, add: bool, by: str = "", reason: str = "",
               until: Optional[float] = None) -> bool:
        """Add to or remove from a list; logged. Returns whether anything changed. Adding
        what is there already updates its reason and expiry (a ban made longer or shorter)."""
        d = self.data()
        have = value in d[key]
        dkey = f"{key}:{value}"
        if add:
            new = {"reason": str(reason or "")[:200], "by": by or "server owner", "at": round(self.clock(), 1)}
            if until is not None:
                new["until"] = round(float(until), 1)
            if have and {k: v for k, v in (d["details"].get(dkey) or {}).items() if k != "at"} == \
                    {k: v for k, v in new.items() if k != "at"}:
                return False
            if not have:
                d[key].append(value)
            d["details"][dkey] = new
        else:
            if not have:
                return False
            d[key].remove(value)
            d["details"].pop(dkey, None)
        self.save()
        action = self.ACTIONS[key][0 if add else 1]
        target = ({"event_id": value} if key == "hidden_events" else {"address": value} if key == "addresses"
                  else {"rider_id": value})
        self.log(action, by=by or "server owner", reason=str(reason or "")[:200], until=until, **target)
        return True


class Reviews(_Book):
    """Results flagged "under review" (Plausibility) and what a person decided
    (``<data>/reviews.json``): ``{"<event>|<rider>": {"event_id", "rider_id", "name",
    "event_name", "reasons", "evidence", "at", "status": "pending" | "cleared" |
    "disqualified", "by", "decided_at", "note"}}``. Never public."""

    def __init__(self, path: Path):
        super().__init__(path, {})

    def add(self, eid: str, rid: str, **kw) -> None:
        self.data()[f"{eid}|{rid}"] = {"event_id": eid, "rider_id": rid, "status": "pending", **kw}
        self.save()

    def get(self, eid: str, rid: str) -> Optional[dict]:
        got = self.data().get(f"{eid}|{rid}")
        return got if isinstance(got, dict) else None

    def items(self, status: Optional[str] = None) -> list:
        out = [v for v in self.data().values() if isinstance(v, dict) and (status is None or v.get("status") == status)]
        return sorted(out, key=lambda v: -float(v.get("at") or 0))

    def decide(self, eid: str, rid: str, status: str, by: str, note: str, at: float) -> dict:
        rec = self.data()[f"{eid}|{rid}"]
        rec.update(status=status, by=by, note=str(note or "")[:300], decided_at=round(at, 1))
        self.save()
        return rec


def is_address(s: str) -> bool:
    try:
        ipaddress.ip_network(str(s), strict=False)
        return True
    except ValueError:
        return False
