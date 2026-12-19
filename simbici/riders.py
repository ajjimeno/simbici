"""Select a local rider before any app workers start."""
import argparse
import re
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from . import config

DEVICES = ("trainer_address", "power_address", "cadence_address",
           "controls_address", "controls2_address")


def rider_id(name):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}", name):
        raise argparse.ArgumentTypeError("Use 1–32 letters or digits, with optional - or _.")
    return name.lower()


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
    devices = config.Settings.load()
    workspace = TemporaryDirectory(prefix="simbici-") if name == "guest" else nullcontext()
    with workspace as temp:
        folder = Path(temp) if name == "guest" else base / "riders" / ("rider-" + name)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if name != "guest" and (folder.is_symlink() or folder.parent.is_symlink()):
            raise ValueError("Rider folders cannot be symbolic links")
        config.rider_home = folder
        config.shared_routes = base / "routes" if name != "guest" else None
        config.guest = name == "guest"
        config.rider_name = name
        try:
            if not (folder / "settings.json").exists():
                settings = config.Settings()
                for key in DEVICES:
                    setattr(settings, key, getattr(devices, key))
                settings.save()
            yield
        finally:
            config.rider_home = config.shared_routes = None
            config.guest = False
            config.rider_name = ""


def main():
    from .server import serve
    parser = argparse.ArgumentParser(description=__doc__)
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
    with selected(name):
        serve(port=args.port, sim=args.sim, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
