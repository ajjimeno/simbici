"""Local riders: several people on one computer, each with their own settings and rides.

The rider is chosen before any app worker starts and stays the same for the life of the
process. Switching (the page's "Who's riding?") ends this process's server and starts it
again as the other rider (``relaunch``), so nothing still running for one rider can write
into another's folder.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from . import config
from .look import clean_look

# the jerseys new riders start in, to tell them apart (the default rider's is orange)
JERSEYS = (("#2a6fdb", "#ffffff"), ("#1f9d55", "#f4d35e"), ("#c2255c", "#ffffff"), ("#7048e8", "#ffd43b"),
           ("#0b7285", "#ffa94d"), ("#e8b400", "#212529"))
DEVICES = ("trainer_address", "power_address", "cadence_address",
           "controls_address", "controls2_address")


_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


def rider_id(name):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}", name):
        raise argparse.ArgumentTypeError("Use 1–32 letters or digits, with optional - or _.")
    return name.lower()


def id_for(display_name):
    """The folder name for a rider called ``display_name`` ("José María" -> "jose-maria"), or
    "" when nothing in it can be used."""
    plain = unicodedata.normalize("NFKD", display_name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:32].strip("-")


def base():
    """The default rider's folder, whoever is riding."""
    return config.default_home()


def names():
    folder = base() / "riders"
    if not folder.is_dir():
        return []
    return sorted(p.name[6:] for p in folder.glob("rider-*")       # (only what `selected` would open)
                  if _ID.fullmatch(p.name[6:]) and p.is_dir() and not p.is_symlink())


def listing():
    """The riders to choose from: ``[{"id", "name", "look"}]``, the default one first."""
    out = []
    for rid in ["default", *names()]:
        folder = base() if rid == "default" else base() / "riders" / ("rider-" + rid)
        try:
            d = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        name = d.get("rider_name")
        name = name.strip()[:24] if isinstance(name, str) else ""
        out.append({"id": rid, "name": name or ("" if rid == "default" else rid.capitalize()),
                    "look": clean_look(d["look"]) if isinstance(d.get("look"), dict) and d["look"] else None})
    return out


def _first_settings(default):
    """A new rider's settings: the default rider's trainer, sensors and controllers."""
    settings = config.Settings()
    for key in DEVICES:
        setattr(settings, key, getattr(default, key))
    return settings


def create(display_name):
    """Make a new rider and return its id. ValueError with a code when it can't be."""
    name = " ".join("".join(ch for ch in str(display_name or "") if unicodedata.category(ch)[0] != "C").split())[:24]
    rid = id_for(name)
    if not rid or rid in ("default", "guest"):
        raise ValueError("rider_name_invalid")
    if rid in names() or name.casefold() in {r["name"].casefold() for r in listing()}:
        raise ValueError("rider_exists")
    # its files are written by their path: the rider of this process stays who they are
    folder = base() / "riders" / ("rider-" + rid)
    if folder.parent.is_symlink():
        raise ValueError("rider_name_invalid")
    folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:         # a link or a file by that name, too
        raise ValueError("rider_exists") from None
    settings = _first_settings(config.Settings.load(base()))
    settings.rider_name = name
    main, band = JERSEYS[(len(names()) - 1) % len(JERSEYS)]
    settings.look = clean_look({"jersey": {"colors": [main, band, "#ffffff"]}})
    settings.save(folder)
    return rid


def choose():
    folder = config.home() / "riders"
    choices = ["default", "guest"]
    if folder.is_dir():
        choices.extend(sorted(p.name[6:] for p in folder.glob("rider-*") if p.is_dir()))
    print("Local riders:", ", ".join(choices))
    return rider_id(input("Choose a rider or enter a new name: ").strip())


@contextmanager
def selected(name):
    name = rider_id(name)
    if name == "default":
        yield
        return
    base = config.home()
    default = config.Settings.load()
    workspace = TemporaryDirectory(prefix="simbici-") if name == "guest" else nullcontext()
    with workspace as temp:
        folder = Path(temp) if name == "guest" else base / "riders" / ("rider-" + name)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if name != "guest" and (folder.is_symlink() or folder.parent.is_symlink()):
            raise ValueError("Rider folders cannot be symbolic links")
        config.rider_home = folder
        config.shared_routes = base / "routes" if name != "guest" else None
        config.guest = name == "guest"
        # tiles are kept by kind, not by where they came from: only the same sources can share
        mine = config.Settings.load() if (folder / "settings.json").exists() else config.Settings()
        config.shared_cache = (base / "cache" if name != "guest" and mine.tile_sources == default.tile_sources else None)
        config.rider_name = name
        try:
            if not (folder / "settings.json").exists():
                _first_settings(default).save()
            # the PIN of `serve --lan` is the computer's: a tablet stays signed in when riders change
            if default.network_pin and default.network_secret:
                settings = config.Settings.load()
                if (settings.network_pin, settings.network_secret) != (default.network_pin, default.network_secret):
                    settings.network_pin, settings.network_secret = default.network_pin, default.network_secret
                    settings.save()
            yield
        finally:
            config.rider_home = config.shared_routes = config.shared_cache = None
            config.guest = False
            config.rider_name = ""


SWITCH_EXIT = 75                    # a Windows child ends with this to be started as another rider
_CHILD = "SIMBICI_RIDER_CHILD"      # its environment: the file where it leaves the rider's id


def run(rider=None, host="127.0.0.1", port=8765, sim=False, open_browser=True):
    """Serve as ``rider`` (None: the default one, and the page asks who is riding when there are
    several) until stopped; start over as another rider when the page switches."""
    from .server import serve
    with selected(rider or "default"):
        switch = serve(host, port, sim=sim, open_browser=open_browser, picked=rider is not None)
    if switch:
        relaunch(switch, host, port, sim)


def _command(rider, host, port, sim):
    return [sys.executable, "-m", "simbici", "serve", "--rider", rider, "--host", host, "--port", str(port),
            "--no-browser", *(["--sim"] if sim else [])]


def relaunch(rider, host, port, sim):
    """Start again as ``rider`` in a fresh process. Never returns."""
    sys.stdout.flush()
    sys.stderr.flush()
    if os.name != "nt":
        os.execv(sys.executable, _command(rider, host, port, sim))
    # Windows can't replace a process: this one waits for the new one, and starts the next.
    child = os.environ.get(_CHILD)
    if child:
        Path(child).write_text(rider, encoding="ascii")
        sys.exit(SWITCH_EXIT)
    with TemporaryDirectory(prefix="simbici-switch-") as temp:
        note = Path(temp) / "rider"
        while True:
            p = subprocess.Popen(_command(rider, host, port, sim), env={**os.environ, _CHILD: str(note)})
            while True:
                try:
                    code = p.wait()
                    break
                except KeyboardInterrupt:       # Ctrl+C reaches the child too: it stops by itself
                    continue
            if code != SWITCH_EXIT:
                sys.exit(code)
            rider = rider_id(note.read_text(encoding="ascii"))


def main():
    parser = argparse.ArgumentParser(description="Choose a local rider and start simbici as them.")
    parser.add_argument("name", nargs="?", type=rider_id)
    parser.add_argument("--sim", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    try:
        name = args.name or choose()
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    print("Starting rider", name)
    run(name, port=args.port, sim=args.sim, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
