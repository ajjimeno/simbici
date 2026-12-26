"""User settings and data directories.

Everything lives under ``~/.simbici`` (override with the SIMBICI_HOME
environment variable, or the older OPENRIDE_HOME): settings.json, imported routes, recorded
activities and the map/elevation tile cache.

The folder was ``~/.openride`` before the project was renamed: ``home()`` moves it to the new
place once (``migrate_home``), and keeps using the old one if it can't.
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import names
from .effort import W_PRIME_RANGE
from .look import clean_look
from .units import clean_choice as clean_units
from .zones import HR_DEFAULT, HR_RANGE, POWER_DEFAULT, POWER_RANGE, clean_edges


log = logging.getLogger(names.NAME + ".config")

_resolved: dict = {}      # user home -> the data folder migrate_home chose (once per process)


def migrate_home(user_home: Path) -> Path:
    """The data folder under ``user_home``: ``.simbici``, moved there from the old ``.openride``
    when only the old one exists. Never loses data:

    - only ``.simbici``: used as is;
    - neither: ``.simbici`` (home() creates it);
    - only ``.openride``: renamed to ``.simbici`` (one atomic rename, same file system), and a
      symlink left at the old path for anything still pointing there (or nothing, with a log
      line, where links can't be made). If the rename fails, ``.openride`` stays in use;
    - both (and the old one isn't the link we left): ``.simbici`` is used, nothing is moved or
      deleted, and a warning says the old folder is still there.
    """
    new, old = user_home / ("." + names.NAME), user_home / ("." + names.LEGACY_NAME)
    old_is_ours = old.is_symlink() and _same(old, new)
    if new.exists():
        if (old.exists() or old.is_symlink()) and not old_is_ours:
            log.warning("both %s and %s exist: using %s; the old folder is left as it is "
                        "(move anything you still need from it, then delete it)", new, old, new)
        return new
    if old.is_symlink() and not old.exists():
        return new          # a dangling link (ours, from a move since undone): start fresh
    if not old.exists():
        return new
    try:
        os.rename(old, new)
    except OSError as e:
        if new.exists():     # another process moved it at the same moment
            return new
        log.warning("could not move the data folder %s to %s (%s): still using %s", old, new, e, old)
        return old
    try:
        os.symlink(new, old, target_is_directory=True)
        how = f"a link at {old} points to the new place"
    except (OSError, NotImplementedError):
        how = f"nothing is left at {old}"
    log.warning("moved the data folder %s to %s (%s was renamed %s); %s", old, new,
                names.LEGACY_NAME, names.NAME, how)
    return new


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


# Set once before starting the local server and cleared after shutdown.
rider_home: Path | None = None
rider_name = ""     # "" for the default rider
shared_routes: Path | None = None
shared_cache: Path | None = None     # the default rider's map data, when this rider uses the same sources
guest = False


def home() -> Path:
    return rider_home if rider_home is not None else default_home()


def default_home() -> Path:
    """The data folder of the default rider; the other local riders' are inside it."""
    override = names.env("HOME")
    if override:
        p = Path(override)
    else:
        user = Path.home()
        p = _resolved.get(user)
        if p is None:
            p = _resolved[user] = migrate_home(user)
    p.mkdir(parents=True, exist_ok=True, mode=0o700)    # settings and tokens: this user only
    return p


def _chmod(path: Path, mode: int) -> None:
    try:
        if path.exists() and (os.stat(path).st_mode & 0o777) != mode:
            os.chmod(path, mode)
    except OSError:      # not ours, or a file system without modes
        pass


def write_private(path: Path, text: str) -> None:
    """Write ``path`` readable by this user only (0600), atomically: the secrets in it are
    never in a world-readable file, not even half written."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")   # made 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def route_homes() -> list[Path]:
    """The homes of every local rider sharing routes_dir(): the default one and its named
    riders (simbici.riders), or a guest's own."""
    if guest:
        return [home()]
    base = shared_routes.parent if shared_routes is not None else home()
    riders = base / "riders"
    named = sorted(p for p in riders.glob("rider-*") if p.is_dir()) if riders.is_dir() else []
    return [base, *named]


def routes_dir() -> Path:
    p = shared_routes or home() / "routes"
    p.mkdir(exist_ok=True)
    return p


def activities_dir() -> Path:
    p = home() / "activities"
    p.mkdir(exist_ok=True)
    return p


def workouts_dir() -> Path:
    p = home() / "workouts"
    p.mkdir(exist_ok=True)
    return p


def cache_dir() -> Path:
    """Downloaded public map data (terrain, imagery, buildings of the shared routes): local
    riders share it (riders.selected). A guest's goes with the guest."""
    p = shared_cache or home() / "cache"
    p.mkdir(exist_ok=True)
    return p


def own_cache_dir() -> Path:
    """Like cache_dir, for what says where this rider has been looking (road routing answers
    hold the points clicked in the route builder): never shared."""
    p = home() / "cache"
    p.mkdir(exist_ok=True)
    return p


# Tile sources. Elevation must be in Terrarium encoding.
# Imagery URLs use {z}/{x}/{y}; swap them in settings.json for another provider.
DEFAULT_TILE_SOURCES = {
    "elevation": {
        "url": "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png",
        "ext": "png",
        "max_zoom": 15,
        "attribution": "Elevation: Mapzen Terrain Tiles (AWS Open Data), SRTM, USGS, others",
    },
    "imagery": {
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "ext": "jpg",
        "max_zoom": 18,
        "attribution": "Imagery: Esri, Maxar, Earthstar Geographics, and the GIS User Community",
    },
}


class SettingsError(ValueError):
    """Some settings were not valid; ``errors`` maps each field to what is wrong with it."""

    def __init__(self, errors: dict):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


# Numbers that must be above zero (they divide: W/kg, IF/TSS, gear ratios...) and those
# that must not be negative
_POSITIVE = {"rider_weight_kg", "ftp_w", "cda_m2", "drivetrain_efficiency",
             "physical_chainring", "physical_cog"}
_NON_NEGATIVE = {"bike_weight_kg", "crr", "trainer_difficulty", "cp_w"}
# the ride screen's text sizes (100%, 125%, 150%: web/app.js HUD_TEXT_SIZES)
HUD_TEXT_SIZES = ("normal", "large", "xlarge")
# Settings that are one of a few choices: anything else is refused (keeps the current value)
_CHOICES = {"climb_milestones": ("off", "visual", "voice"), "climb_milestones_every": (10, 25),
            "time_of_day": ("morning", "noon", "evening"), "fuel_reminders": ("off", "visual", "voice"),
            "fuel_carbs_h": (45, 60, 75, 90)}


def _choice(k: str, v, cur):
    """`v` as one of _CHOICES[k] (case and type forgiven: "Voice", "25"); ValueError otherwise."""
    opts = _CHOICES[k]
    if isinstance(v, bool):
        raise ValueError("one of " + ", ".join(map(str, opts)))
    if isinstance(cur, int):
        try:
            x = float(v)
        except (TypeError, ValueError):
            x = None
        if x is not None and x.is_integer() and int(x) in opts:
            return int(x)
    elif isinstance(v, str) and v.strip().lower() in opts:
        return v.strip().lower()
    raise ValueError("one of " + ", ".join(map(str, opts)))


@dataclass
class Settings:
    # Rider & bike (used by the physics model)
    rider_weight_kg: float = 75.0
    bike_weight_kg: float = 9.0
    ftp_w: int = 200
    cda_m2: float = 0.32
    crr: float = 0.004
    drivetrain_efficiency: float = 0.97

    # Training zones (simbici/zones.py): upper edges of each power zone but the last as
    # fractions of FTP (default Coggan's 7), and of the heart-rate zones as fractions of max
    # HR or threshold HR (hr_zone_basis "max" | "lthr"); max_hr / lthr 0 = not set
    power_zones: list = field(default_factory=lambda: list(POWER_DEFAULT))
    hr_zone_basis: str = "max"
    hr_zones: list = field(default_factory=lambda: list(HR_DEFAULT["max"]))
    max_hr: int = 0
    lthr: int = 0
    # W′ balance on the ride screen (effort.py): critical power in W (0 = use FTP) and W′, the
    # work you can do above it, in kJ (the Progress tab's critical-power fit estimates both)
    cp_w: int = 0
    w_prime_kj: float = 20.0
    # the ride screen's training numbers: W′bal, and TSS / IF / NP so far
    hud_training: bool = True

    # Trainer behaviour
    trainer_difficulty: float = 0.5   # like Zwift's slider: fraction of the route grade felt
    # Virtual gears on a smart trainer: "equivalent_grade" sends the whole force of the
    # virtual gear (route grade, rolling and air drag at the road speed the gear gives) as one
    # grade, which every FTMS trainer honours; "scaled" (the old model) scales grade, crr and
    # cw by the gear, which trainers that ignore crr/cw (the Zwift Hub...) barely feel.
    virtual_shifting: str = "equivalent_grade"
    # Safety clamp in % on what is sent (after the gear): 20 % at 85 rpm in 36x15 already
    # takes ~1300 W, so it only bites in absurd cases; -10 % lets the trainer spin freely
    max_trainer_grade: float = 20.0
    min_trainer_grade: float = -10.0
    # The real gear your chain sits in while you use virtual gears (big ring / cog teeth).
    # Virtual gear ratios are felt relative to it; 36x15 = 2.40 makes gear 12 neutral.
    physical_chainring: int = 36
    physical_cog: int = 15
    # ERG at low cadence (simbici/erg.py): ease the target when cadence drops below the
    # threshold so the rider doesn't stall against the trainer, then ramp back over
    # erg_ramp_s; workout step-ups are spread over erg_step_ramp_s (0 = at once)
    erg_ease: bool = True
    erg_low_cadence_rpm: float = 55.0
    erg_ramp_s: float = 5.0
    erg_step_ramp_s: float = 3.0

    # Ride assist (ride_assist.py): auto-pause stops the ride clock (moving time, the workout
    # timer, the recording) when you are stopped and not pedalling for auto_pause_s seconds,
    # never in races or group rides; a sensor that sends nothing for dropout_warn_s seconds
    # is named on the HUD and the gap is kept with the ride
    auto_pause: bool = True
    auto_pause_s: float = 3.0
    dropout_warn_s: float = 5.0
    # Climb milestones on categorised climbs (web/climb-milestones.js): a mark on the climb
    # panel each climb_milestones_every % of the climb and at the top; "off", "visual" or
    # "voice" (also spoken, while Sound is on and never in races)
    climb_milestones: str = "visual"
    climb_milestones_every: int = 10
    # eat & drink reminders on the ride clock (web/fuel.js): "off", "visual" or "voice"; a few
    # sips every 15 minutes, and every 30 minutes half of fuel_carbs_h grams of carbohydrate
    fuel_reminders: str = "off"
    fuel_carbs_h: int = 60
    # Brake for bends (cornering.py): on descents the simulated rider slows before a bend to a
    # speed it can corner at (about 0.45 g sideways), instead of flying through hairpins at
    # whatever speed gravity gives. Off: free speed, as before. Never in races.
    corner_braking: bool = True
    # The place's real wind (Open-Meteo, with the weather) in the ride: a headwind slows you,
    # a tailwind pushes, by the road's heading. Never in races or group rides (everyone must
    # ride the same air). Off by default: it changes how hard a route is.
    live_wind: bool = False

    # Route elevation: "auto" = GPX elevation if present else DEM, "gpx", "dem"
    elevation_source: str = "auto"

    # Route builder and climb library: road routing between the points you click. A BRouter
    # server (brouter.de, or your own) or an OSRM API URL (with /route/v1/ in it); "" =
    # straight lines only. routing_profile is BRouter's: fastbike, trekking, ...
    routing_url: str = "https://brouter.de/brouter"
    routing_profile: str = "fastbike"

    # Remembered devices (BLE addresses / ids; ANT+ devices as ant:<profile>:<device number>)
    trainer_address: str = ""
    hr_address: str = ""
    power_address: str = ""   # optional separate power meter (Cycling Power Service / ANT+ power)
    cadence_address: str = ""   # optional ANT+ speed / cadence sensor
    # recorded power: "auto" (the power meter while it reports, else the trainer), "power", "trainer"
    power_source: str = "auto"
    controls_address: str = ""    # Zwift Ride / Play / Click controller(s)
    controls2_address: str = ""
    # the names of those devices by address (the scan's, or what the device says): a device that
    # reconnects after a restart is known by its address only
    device_names: dict = field(default_factory=dict)
    # remap controller buttons, e.g. {"y": "skip"}; see simbici/controls.py
    controller_buttons: dict = field(default_factory=dict)

    # Uploads: your own Strava API application (strava.com/settings/api) and/or an
    # intervals.icu API key (intervals.icu → Settings → Developer)
    strava_client_id: str = ""
    strava_client_secret: str = ""
    intervals_api_key: str = ""
    auto_upload_strava: bool = False
    auto_upload_intervals: bool = False

    # Network mode (`simbici serve --lan`): devices other than this computer need this PIN
    network_pin: str = ""
    network_secret: str = ""
    scenery_from_osm: bool = True     # buildings, guardrails, bridges, road widths from OpenStreetMap
    building_heights_overture: bool = True    # heights OpenStreetMap lacks, from Overture Maps (overture.py)
    water_from_overture: bool = True          # the sea, lakes, rivers and beaches, from Overture Maps (surface.py)
    weather_from_place: bool = True           # clouds, light and haze as the weather is there now (Open-Meteo: weather.py)
    cars: bool = True                         # parked and oncoming cars in the 3D view (cars.js, traffic.js)
    cyclists: bool = True                     # cyclists coming the other way in the 3D view (world.updateCyclists)
    people: bool = True                       # people on the town's pavements in the 3D view (people.js)
    time_of_day: str = "morning"              # where the sun is: morning, noon or evening (web/sun.js)
    furniture_from_mapillary: bool = True     # lamps, poles, signs... OpenStreetMap lacks, from Mapillary (needs mapillary_token)
    walls_from_mapillary: bool = True         # wall colours OpenStreetMap lacks, from Mapillary's photos (wallphotos.py)
    # group rides: your name on the road, the code others need to join you, the last host you joined
    rider_name: str = ""
    rider_avatar: str = "bike"
    rider_country: str = ""
    rider_region: str = ""
    group_code: str = ""
    join_host: str = ""
    join_code: str = ""
    relay_url: str = ""         # the relay for group rides over the internet (`simbici relay`)

    # Races (docs/racing.md): the central race server (`simbici race-server`); "" = races
    # run inside this simbici (you against bots, no network)
    race_server_url: str = ""
    race_create_key: str = ""   # the race server's create key, if it has one
    # where rider profiles come from: json | json:PATH | python:package.module:factory
    # (docs/profiles-store.md: a database-backed store plugs in here)
    profile_store: str = "json"
    profile_id: str = ""        # this rider's profile id; made ("local-" + 12 hex) on first use
    race_category: str = ""     # preferred category when signing up ("" = from W/kg)
    # the simbici accounts service to sign in to (`simbici accounts`); "" = off. The
    # sign-in itself (an app token) is kept in account.json, not here (see account.py)
    accounts_url: str = ""

    # Street-level photos beside the 3D view: "off", "mapillary" or "google"
    street_provider: str = "off"
    mapillary_token: str = ""
    google_maps_key: str = ""

    # Aerial imagery on the terrain: "esri" (the tile_sources imagery URL) or "bing"
    # (Bing Maps Aerial through a free Cesium ion token, non-commercial use)
    imagery_provider: str = "esri"
    cesium_ion_token: str = ""

    tile_sources: dict = field(default_factory=lambda: json.loads(json.dumps(DEFAULT_TILE_SOURCES)))

    # Training & progress (optional): the Progress tab (power curve, FTP estimates, fitness
    # and form) and training plans. Off: nothing of it shows and nothing extra is computed.
    training_enabled: bool = False
    # Goals & achievements (motivation.py): weekly / monthly goals, achievements and the looks
    # they unlock. Off: none of it shows and nothing of it is computed.
    motivation_enabled: bool = True

    # Language of the app: "auto" (the browser's), or a code with a file in web/locales ("en", "es").
    language: str = "auto"
    # Units shown and typed: "auto" (imperial for US English, metric otherwise), "metric" or
    # "imperial" (miles, feet, mph, lb, °F). Everything stored, sent and exported stays metric.
    units: str = "auto"
    # Text size on the ride screen (top bar, controls, panels, elevation profile), for reading
    # it from the bike: "normal", "large" (125%) or "xlarge" (150%). Only the browser uses it.
    hud_text_size: str = "normal"
    # Keep the screen and the computer awake while riding: a Screen Wake Lock in the browser,
    # and caffeinate / SetThreadExecutionState / systemd-inhibit here (keep_awake.py).
    keep_awake: bool = True
    # Automatic weekly backups (backup.py): a full path to a folder ("" = off) and how many
    # to keep there. They never include API keys or tokens.
    auto_backup_dir: str = ""
    auto_backup_keep: int = 4

    # Track mode (simbici/track/): the track bike (CdA, Crr, inertia, weight) and the last
    # gear and options per event; cleaned by simbici/track/api.py when read
    track: dict = field(default_factory=dict)

    # how your rider looks (jersey, kit, helmet, body, bike): see simbici/look.py. Empty until
    # set (the app then fills it from the jersey colours it used to keep in the browser).
    look: dict = field(default_factory=dict)

    @property
    def system_mass(self) -> float:
        return self.rider_weight_kg + self.bike_weight_kg

    # ---- persistence -------------------------------------------------------
    @classmethod
    def load(cls, folder: Path | None = None) -> "Settings":
        path = (folder or home()) / "settings.json"
        # API keys and the --lan secret are in there: make a file and folder written by an
        # older simbici (0644 / 0755) private too
        _chmod(path.parent, 0o700)
        _chmod(path, 0o600)
        s = cls()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                data = None
            if isinstance(data, dict):
                s.update(data)      # a bad or null value keeps its default; the rest still load
        return s

    def save(self, folder: Path | None = None) -> None:
        write_private((folder or home()) / "settings.json", json.dumps(asdict(self), indent=2))

    def _convert(self, k: str, v):
        """`v` as the type of field `k`; ValueError/TypeError when it can't be."""
        cur = getattr(self, k)
        if k in _CHOICES:
            return _choice(k, v, cur)
        if k == "power_zones":
            return clean_edges(v, POWER_DEFAULT, *POWER_RANGE)
        if k == "hr_zones":
            return clean_edges(v, HR_DEFAULT["max"], *HR_RANGE)
        if isinstance(cur, bool):
            if isinstance(v, str):
                return v.strip().lower() in ("1", "true", "on", "yes")
            return bool(v)
        if isinstance(cur, (int, float)):
            if isinstance(v, bool) or v is None or (isinstance(v, str) and not v.strip()):
                raise ValueError("a number is needed")
            x = float(v)
            if not math.isfinite(x):
                raise ValueError("a number is needed")
            if k in _POSITIVE and x <= 0:
                raise ValueError("must be more than 0")
            if k in _NON_NEGATIVE and x < 0:
                raise ValueError("can't be negative")
            if k == "w_prime_kj" and not W_PRIME_RANGE[0] <= x <= W_PRIME_RANGE[1]:
                raise ValueError(f"must be between {W_PRIME_RANGE[0]:g} and {W_PRIME_RANGE[1]:g} kJ")
            if k == "cp_w" and x and not 30 <= x <= 2000:
                raise ValueError("must be between 30 and 2000 W (or 0 to use FTP)")
            return int(x) if isinstance(cur, int) else x
        if k == "units":
            return clean_units(v)
        if k == "hud_text_size":
            t = str(v or "normal").strip().lower()
            if t not in HUD_TEXT_SIZES:
                raise ValueError("must be normal, large or xlarge")
            return t
        if isinstance(cur, str):
            if v is None:
                return ""
            if isinstance(v, (dict, list)):
                raise TypeError("text is needed")
            return str(v)
        if k == "look":
            return clean_look(v) if isinstance(v, dict) and v else {}
        if isinstance(cur, dict):
            if v is not None and not isinstance(v, dict):
                raise TypeError("an object is needed")
            merged = dict(cur)
            merged.update(v or {})
            return merged
        return v

    def update(self, data: dict, strict: bool = False) -> dict:
        """Apply the known fields of `data`. A value that isn't valid keeps the current one
        and is reported in the returned {field: reason}. strict: if any is invalid, raise
        SettingsError and change nothing (no half-applied form)."""
        names = {f.name for f in fields(self)}
        new, errors = {}, {}
        for k, v in data.items():
            if k not in names:
                continue
            try:
                new[k] = self._convert(k, v)
            except (TypeError, ValueError) as e:
                errors[k] = str(e) or "not valid"
        if strict and errors:
            raise SettingsError(errors)
        for k, v in new.items():
            setattr(self, k, v)
        return errors

    def to_dict(self) -> dict:
        return asdict(self)
