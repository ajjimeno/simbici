"""Command line interface.

  simbici                         start the 3D app in your browser (same as `serve`)
  simbici serve [--sim]           ... with simulated trainer + HR (no hardware needed)
  simbici scan                    list nearby trainers, power meters, HR straps
  simbici pair trainer ADDRESS    remember a device (roles: trainer, hr, power, cadence;
                                   ANT+ addresses look like ant:fec:12345)
  simbici route add FILE.gpx      import a GPX/TCX route (elevation from DEM if missing)
  simbici route list | rm ID
  simbici ride ROUTE_ID [--sim]   ride headless with a live terminal dashboard
  simbici workout list | add FILE.zwo | rm ID | import-zwift [DIR]
  simbici ride ROUTE_ID --workout WORKOUT_ID
  simbici activities              list recorded rides (TCX files for Strava etc.)
  simbici upload ID [--to strava|intervals]   send a ride (connect Strava in the app first)
  simbici relay [--port 8766]     host group rides over the internet (rooms)
  simbici race-server [--port 8768] [--create-key KEY] [--profile-store SPEC] [--config FILE]
                       [--organiser RIDER_ID] [--auth rider-key|accounts --accounts-url URL]
                       [--admin-key KEY | --admin ACCOUNT_ID --public-url URL]   admin pages at /admin
                                   host competitions centrally (events, races with bots, results)
  simbici race-server ban|unban RIDER_ID_OR_ADDRESS [--reason TEXT]
  simbici race-server hide|unhide EVENT_ID        moderate a race server (its --data folder)
  simbici backup [PATH] [--include-secrets]       everything in one .zip (backup.py)
  simbici restore PATH [--mode merge|replace] [--conflicts newer|both] [--yes]
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from . import __version__, config, names
from .controls import UI_ACTIONS, ButtonMapper
from .riders import rider_id


def _fmt_gap(gap: float) -> str:
    """+0:12 = 12 s behind the ghost, -0:05 = 5 s ahead."""
    g = abs(round(gap))
    return f"{'+' if gap > 0.5 else '-' if gap < -0.5 else '±'}{g // 60}:{g % 60:02d}"


def _fmt_time(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def cmd_serve(a) -> None:
    from .riders import run
    run(a.rider, "0.0.0.0" if a.lan else a.host, a.port, sim=a.sim, open_browser=not a.no_browser)
    _exit_now()


def _exit_now(code: int = 0) -> None:
    """Quit once the server has stopped (rides and settings saved by then), without Python
    waiting at exit for its worker threads: a scenery or skyline download still running there
    would hold Ctrl+C up for minutes."""
    import logging
    import os
    sys.stdout.flush()
    sys.stderr.flush()
    logging.shutdown()
    os._exit(code)


def cmd_relay(a) -> None:
    from .group import run_relay
    run_relay(a.host, a.port, a.behind_proxy)


def cmd_race_server(a) -> None:
    import os
    data = Path(a.data).expanduser() if a.data else None
    if a.action != "serve":
        _race_moderate(a, data or config.home() / "race-server")
        return
    from .race.hub import run_race_server
    try:
        run_race_server(a.host, a.port, data, a.profile_store,
                        a.create_key or names.env("RACE_CREATE_KEY", ""), a.behind_proxy,
                        auth=a.auth, accounts_url=a.accounts_url,
                        introspect_key=names.env("ACCOUNTS_INTROSPECT_KEY", ""),
                        config_path=Path(a.config).expanduser() if a.config else None, organisers=a.organiser,
                        admin_key=a.admin_key or names.env("RACE_ADMIN_KEY", ""), admins=a.admin,
                        public_url=a.public_url or names.env("RACE_PUBLIC_URL", ""),
                        require_route_hash=a.require_route_hash)
    except (ValueError, OSError) as e:
        sys.exit(f"simbici race-server: {e}")


def _race_moderate(a, data: Path) -> None:
    """ban / unban a rider id or an address, hide / unhide an event, in <data>/moderation.json."""
    from .race.events import EVENT_ID
    from .race.policy import Moderation, is_address
    from .race.profiles import PROFILE_ID
    target = (a.target or "").strip()
    if not target:
        sys.exit(f"simbici race-server {a.action}: what to {a.action}?")
    mod = Moderation(data)
    if a.action in ("hide", "unhide"):
        if not EVENT_ID.match(target):
            sys.exit("an event id is 12 hex digits")
        key = "hidden_events"
    elif is_address(target):
        key = "addresses"
    elif PROFILE_ID.match(target):
        key = "riders"
    else:
        sys.exit("ban a rider id or an address (1.2.3.4, 2001:db8::1 or a network like 203.0.113.0/24)")
    changed = mod.change(key, target, a.action in ("ban", "hide"), "command line", a.reason or "")
    what = {"riders": "rider", "addresses": "address", "hidden_events": "event"}[key]
    done = {"ban": "banned", "unban": "unbanned", "hide": "hidden", "unhide": "shown again"}[a.action]
    print(f"{what} {target}: {done}" if changed else f"{what} {target}: nothing to change")

def cmd_accounts(a) -> None:
    try:
        from .accounts.app import ConfigError, run
        from .accounts.db import SchemaError
        from .accounts.mail import MailError
        from .accounts.passwords import Unavailable
        run(a.host, a.port, a.behind_proxy)
    except (ConfigError, SchemaError, MailError, Unavailable) as e:
        sys.exit(f"simbici accounts: {e}")


def cmd_scan(a) -> None:
    from .ble.devices import DeviceManager
    print(f"Scanning for {a.timeout:.0f}s ...")

    async def run():
        dm = DeviceManager()
        try:
            return await dm.scan(a.timeout, ble=not a.ant, ant=not a.ble)
        finally:
            await dm.close()
    res = asyncio.run(run())
    found = res["devices"]
    if res["error"]:
        print(f"{res['error']}\n(On WSL2 run simbici from Windows instead, or attach the adapter with usbipd.)")
    if res["ant"]:
        print(res['ant'])
    if not found:
        print("No fitness devices found. Wake the trainer up (pedal) and make sure no other app is connected to it.")
    for d in found:
        rssi = f"rssi {d['rssi']}" if d.get("rssi") is not None else "ANT+"
        print(f"  {d['address']:<40} {d['name']:<28} {','.join(d['kinds']):<16} {rssi}")
    if not found and (res["error"] and res["ant"]):
        sys.exit(1)


def cmd_pair(a) -> None:
    from .ant.profiles import PROFILES, parse_address
    if a.address.startswith("ant:"):
        p = parse_address(a.address)
        if p is None:
            sys.exit(f"Not an ANT+ address: {a.address} (ant:<{'|'.join(PROFILES)}>:<device number>)")
        if a.role not in PROFILES[p[0]][3]:
            sys.exit(f"An {PROFILES[p[0]][2]} can't be the {a.role}")
    s = config.Settings.load()
    setattr(s, a.role + "_address", a.address)
    s.save()
    print(f"Saved {a.role} = {a.address}")


def cmd_controller(a) -> None:
    from .controls import debug_controller
    try:
        rc = asyncio.run(debug_controller(a.address, a.seconds))
    except KeyboardInterrupt:
        rc = 0
    except Exception as e:
        sys.exit(f"Bluetooth error: {e}")
    sys.exit(rc)


def cmd_route(a) -> None:
    from . import places
    from .route import RouteError, RouteStore, build_route
    from .tiles import DemSampler, TileCache

    store = RouteStore(config.routes_dir())
    if a.action == "list":
        places.tag_all(store)
        routes = store.list()
        if not routes:
            print("No routes yet. Import one with: simbici route add my-ride.gpx")
        for country, group in places.grouped(routes):
            print(f"{country}")
            for r in group:
                region = f"  ({r['region']})" if r["region"] else ""
                print(f"  {r['id']}  {r['distance_m'] / 1000:7.1f} km  {r['ascent_m']:6.0f} m up  {r['name']}{region}")
    elif a.action == "add":
        s = config.Settings.load()
        sampler = None if a.no_dem else DemSampler(TileCache(config.cache_dir(), s.tile_sources))
        for f in a.files:
            try:
                data = Path(f).read_bytes()
                r = build_route(data, a.name, s.elevation_source, sampler,
                                fallback_name=Path(f).stem.replace("_", " "))
            except (OSError, RouteError) as e:
                print(f"  {f}: {e}")
                continue
            places.tag(r)
            store.save(r)
            dem = "DEM ok" if r["ele_dem"] else "no DEM (offline?)"
            where = ", ".join(x for x in (r.get("place", {}).get("region"), r.get("place", {}).get("country")) if x)
            print(f"  {r['id']}  {r['distance_m'] / 1000:.1f} km  {r['ascent_m']:.0f} m up  {r['name']}"
                  f"{'  (' + where + ')' if where else ''}  [{dem}]")
    elif a.action == "rm":
        for rid in a.files:
            store.delete(rid)
            print(f"  removed {rid}")


def cmd_workout(a) -> None:
    from . import workout_formats
    from .workout import WorkoutError, WorkoutStore, import_zwift_folder, zwift_workout_dirs

    store = WorkoutStore(config.workouts_dir())
    if a.action == "list":
        for w in store.list():
            print(f"  {w['id']:<28} {w['duration_s'] / 60:5.0f} min  {w['name']}")
    elif a.action == "add":
        for f in a.args:
            try:
                zwo = workout_formats.to_zwo_bytes(f, Path(f).read_bytes(), config.Settings.load().ftp_w)
                w = store.add(zwo, source=str(Path(f).resolve()))
                print(f"  {w['id']}  {w['duration_s'] / 60:.0f} min  {w['name']}")
            except (OSError, WorkoutError) as e:
                print(f"  {f}: {e}")
    elif a.action == "rm":
        for wid in a.args:
            try:
                store.delete(wid)
                print(f"  removed {wid}")
            except KeyError:
                print(f"  {wid}: not found (built-in workouts can't be removed)")
    elif a.action == "import-zwift":
        extra = Path(a.args[0]) if a.args else None
        dirs = ([extra] if extra else []) + zwift_workout_dirs()
        if not dirs:
            sys.exit("No Zwift workouts folder found (Documents/Zwift/Workouts). Pass the folder: "
                     "simbici workout import-zwift PATH")
        print("Looking in:\n  " + "\n  ".join(map(str, dirs)))
        res = import_zwift_folder(store, extra)
        for f, r in res:
            print(f"  {Path(f).name}: {r}")
        if not res:
            print("  nothing new to import")


def cmd_upload(a) -> None:
    from . import upload as uploads
    s = config.Settings.load()
    targets = a.to or [t for t, on in (("strava", s.auto_upload_strava or uploads.strava_token()),
                                       ("intervals", s.intervals_api_key)) if on]
    if not targets:
        sys.exit("Nothing to upload to: connect Strava in the app (Rider tab) or add an intervals.icu API key.")
    failed = False
    for aid in a.ids:
        for t in targets:
            try:
                res = asyncio.run(uploads.upload_activity(s, aid, t))
                print(f"{aid} -> {t}: {res['url']}" + (" (already there)" if res.get("duplicate") else ""))
            except Exception as e:   # report and carry on with the rest
                failed = True
                print(f"{aid} -> {t}: failed: {e}")
    if failed:
        sys.exit(1)


def cmd_activities(a) -> None:
    import json
    import re
    d = config.activities_dir()
    if a.action == "rm":
        if not a.ids:
            sys.exit("usage: simbici activities rm ID [ID...]   (IDs from `simbici activities`)")
        for aid in a.ids:
            files = [d / f"{aid}.{ext}" for ext in ("json", "tcx")] if re.fullmatch(r"[0-9]{8}-[0-9]{6}", aid) else []
            files = [f for f in files if f.exists()]
            if not files:
                print(f"  no ride {aid!r}")
                continue
            for f in files:
                f.unlink()
            print(f"  deleted {aid}")
        return
    files = sorted(d.glob("*.json"), reverse=True)
    if not files:
        print("No activities yet.")
    for p in files:
        s = json.loads(p.read_text(encoding="utf-8"))["summary"]
        print(f"  {s['id']}  {s['distance_m'] / 1000:6.1f} km  {_fmt_time(s['elapsed_s'])}  "
              f"{s['avg_power']:4d} W avg  {s['avg_hr']:3d} bpm  {s['route_name']}")
    print(f"\nFiles (TCX for Strava/intervals.icu): {d}")


def cmd_ride(a) -> None:
    from .ble.devices import ROLES, DeviceManager

    from . import ghost as ghosts
    from .route import Route, RouteStore, out_and_back
    from .session import RideSession
    from .workout import Workout, WorkoutStore

    s = config.Settings.load()
    try:
        data = RouteStore(config.routes_dir()).get(a.route)
        route = Route(out_and_back(data) if a.back else data)
    except KeyError:
        sys.exit(f"Unknown route {a.route!r}; see `simbici route list`")
    ghost = None
    if a.ghost:
        oab = bool(route.data.get("out_and_back"))
        ghost = ghosts.find(config.activities_dir(), route.data, a.ghost, oab, route.length)
        if not ghost:
            if a.ghost == "best":
                sys.exit("No earlier rides on this route to race yet.")
            if a.ghost in (ghosts.IMPORTED, ghosts.IMPORTED_STOPS):
                sys.exit("This route has no recorded ride to race (import a GPX, TCX or FIT file with times)"
                         + (", and not out and back" if oab else ""))
            sys.exit(f"Unknown activity {a.ghost!r}; see `simbici activities`")
        if not 30 <= a.ghost_pace <= 200:
            sys.exit("--ghost-pace is a percentage of the ghost's speed, 30 to 200")
        ghost = ghost.paced(a.ghost_pace)
    workout = None
    if a.workout:
        try:
            workout = Workout(WorkoutStore(config.workouts_dir()).get(a.workout))
        except KeyError:
            sys.exit(f"Unknown workout {a.workout!r}; see `simbici workout list`")

    async def run():
        dm = DeviceManager()
        if a.sim:
            await dm.connect("trainer", "sim", ftp=s.ftp_w)
            await dm.connect("hr", "sim", ftp=s.ftp_w)
        else:
            dm.configure(s.power_source, s.rider_weight_kg, s.bike_weight_kg)
            for role in ROLES:
                addr = {"trainer": a.trainer, "hr": a.hr}.get(role) or getattr(s, role + "_address", "")
                if addr:
                    await dm.connect(role, addr, ftp=s.ftp_w)
        if not dm.devices:
            sys.exit("No devices configured: use --sim, --trainer ADDR, or `simbici pair`.")
        sess = RideSession(route, s, dm, config.activities_dir(), mode="erg" if a.erg else "sim",
                           erg_watts=a.erg or 0, workout=workout, ghost=ghost)
        sess.record = not a.no_save
        mapper = ButtonMapper(s.controller_buttons)

        async def press(button):
            action = mapper.action_for(button)
            if action and action not in UI_ACTIONS:
                msg = await mapper.apply(sess, action)
                if msg:
                    print(f"\n[{button}] {msg}")
        dm.on_button = lambda b: asyncio.get_running_loop().create_task(press(b))
        await sess.start()
        print(f"Riding {route.name} ({route.length / 1000:.1f} km). Ctrl+C to finish.")
        if ghost:
            print(f"Racing the ghost: {ghost.label}")
        print()
        try:
            while sess.state != "finished":
                await asyncio.sleep(1)
                v = sess.snapshot()
                devs = " ".join(f"{d['role']}:{d['state'][:4]}" for d in dm.info())
                line = (f"\r{_fmt_time(v['elapsed'])}  {v['distance'] / 1000:6.2f}/{route.length / 1000:.1f} km  "
                        f"{v['power']:4d} W  {v['cadence']:3d} rpm  {v['hr']:3d} bpm  {v['speed_kmh']:5.1f} km/h  "
                        f"grade {v['grade']:5.1f}% (trainer {v['trainer_grade']:4.1f}%)  ele {v['ele']:5.0f} m  [{devs}] ")
                wk = v.get("workout")
                if wk and not wk.get("done"):
                    tgt = f"{wk['target_w']} W" if wk.get("target_w") is not None else "free"
                    line += f"| {wk.get('label') or wk.get('kind')} -> {tgt} ({int(wk['remaining'])}s left) "
                cl = v.get("climb")
                if cl and cl["phase"] == "on":
                    line += f"| {cl['name']} {cl['to_top_m'] / 1000:.1f} km to top"
                    if cl.get("vs_pb_s") is not None:
                        line += f" ({_fmt_gap(cl['vs_pb_s'])} vs best)"
                    line += " "
                gh = v.get("ghost")
                if gh and gh["gap_s"] is not None:
                    line += f"| ghost {_fmt_gap(gh['gap_s'])} "
                sys.stdout.write(line)
                sys.stdout.flush()
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        finally:
            aid = await sess.stop()
            await dm.close()
            print(f"\n\nSaved activity {aid}" if aid else "\n\nTest ride: not saved." if a.no_save else "\n\nNothing recorded.")

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


def _riding_now(port: int = 8765) -> bool:
    """Is the app running here with a ride on? (a restore must wait for it)"""
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/backup/status", timeout=1) as r:
            return bool(json.loads(r.read()).get("riding"))
    except Exception:
        return False


def _fmt_counts(c: dict) -> str:
    parts = [f"{c[k]} {k}" for k in ("activities", "routes", "workouts") if c.get(k)]
    if c.get("models"):
        parts.append(f"{c['models']} rider model files")
    parts += [n for k, n in (("settings", "settings"), ("plan", "training plan"), ("goals", "goals & achievements"),
                              ("ftp_history", "FTP history"), ("profiles", "rider profiles")) if c.get(k)]
    if c.get("tokens"):
        parts.append(f"{c['tokens']} token files")
    return ", ".join(parts) or "nothing"


def cmd_backup(a) -> None:
    from . import backup
    dest = Path(a.path).expanduser() if a.path else Path.cwd() / backup.default_name()
    if dest.is_dir():
        dest = dest / backup.default_name()
    man = backup.create(dest, include_secrets=a.include_secrets)
    print(f"backup written to {dest}: {_fmt_counts(man['counts'])}")
    if a.include_secrets:
        print("it includes your API keys and tokens: keep the file private")


def cmd_restore(a) -> None:
    from . import backup
    if _riding_now():
        sys.exit("simbici restore: a ride is running; finish it first")
    path = Path(a.path).expanduser()
    try:
        man = backup.check(path)
    except backup.BackupError as e:
        sys.exit(f"simbici restore: {e}")
    pv = backup.preview_of(man)
    print(f"backup of {pv['created']} (simbici {pv['simbici_version']}): {_fmt_counts(pv['counts'])}")
    print(f"here now: {_fmt_counts(pv['current'])}")
    if a.mode == "replace":
        print(f"replace: the current data moves to {config.home()}/before-restore-<time>/ first (nothing is deleted)")
    else:
        print(f"merge: {pv['new']} new, {pv['same']} already here, {pv['conflicts']} different here "
              f"({'the newer one is kept' if a.conflicts == 'newer' else 'routes and workouts kept twice'})")
    if not a.yes:
        try:
            if input("Restore? [y/N] ").strip().lower() not in ("y", "yes"):
                sys.exit("nothing restored")
        except EOFError:
            sys.exit("nothing restored (use --yes to restore without asking)")
    try:
        rep = backup.restore(path, a.mode, a.conflicts, man=man)
    except backup.BackupError as e:
        sys.exit(f"simbici restore: {e}")
    print(f"restored: {rep['added']} added, {rep['replaced']} replaced, {rep['kept']} kept, "
          f"{rep['kept_both']} kept both, {rep['same']} unchanged" + ("; settings restored" if rep["settings"] else ""))
    if rep["moved_to"]:
        print(f"the previous data is in {rep['moved_to']}")
    print("restart simbici if it is running")


def main(argv=None) -> None:
    # A Windows console or pipe may use a code page (cp1252) that has no letter for a route or
    # workout name in another script: print a stand-in for it rather than fail the command.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    p = argparse.ArgumentParser(prog=names.NAME, description="Source-available indoor cycling on any GPX route (PolyForm Noncommercial).")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("serve", help="start the 3D app (default)")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--lan", action="store_true",
                    help="let a tablet or other device on your network open it (asks for a PIN)")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--sim", action="store_true", help="simulated trainer and HR strap")
    sp.add_argument("--no-browser", action="store_true")
    sp.add_argument("--rider", type=rider_id, metavar="NAME",
                    help="start as this local rider (made if new); default: ask on the page when there are several")
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("relay", help="run a relay for group rides over the internet (on a server)")
    sp.add_argument("--host", default="0.0.0.0")
    sp.add_argument("--port", type=int, default=8766)
    sp.add_argument("--behind-proxy", action="store_true",
                    help="trust X-Forwarded-For from the HTTPS proxy in front (for the per-address limit)")
    sp.set_defaults(func=cmd_relay)

    sp = sub.add_parser("race-server", help="host competitions (events, sign-ups, live races) for many simbicis (on a server)")
    sp.add_argument("action", nargs="?", default="serve", choices=["serve", "ban", "unban", "hide", "unhide"],
                    help="serve (default), or moderate: ban/unban a rider id or address, hide/unhide an event")
    sp.add_argument("target", nargs="?", help="the rider id, address or event id to moderate")
    sp.add_argument("--reason", default="", help="why (written to the moderation log)")
    sp.add_argument("--auth", default="rider-key", choices=["rider-key", "accounts"],
                    help="how riders identify: server-issued rider keys, or simbici accounts "
                         "(--accounts-url; the introspection key in SIMBICI_ACCOUNTS_INTROSPECT_KEY)")
    sp.add_argument("--accounts-url", default="", help="the simbici accounts service (with --auth accounts)")
    sp.add_argument("--config", help="a JSON file of race server limits (docs/racing.md, 'Access, limits and abuse')")
    sp.add_argument("--organiser", action="append", default=[], metavar="RIDER_ID",
                    help="a rider who may add public calendar events (repeat for more)")
    sp.add_argument("--admin-key", default="",
                    help="rider-key servers: the key that opens the admin pages at /admin (or set SIMBICI_RACE_ADMIN_KEY)")
    sp.add_argument("--admin", action="append", default=[], metavar="ACCOUNT_ID",
                    help="accounts servers: an account (acct-12) that may use the admin pages (repeat for more)")
    sp.add_argument("--public-url", default="",
                    help="this server's https address, for admins signing in with simbici accounts "
                         "(or set SIMBICI_RACE_PUBLIC_URL)")
    sp.add_argument("--require-route-hash", action="store_true",
                    help="refuse riders whose simbici sends no route fingerprint (older versions; "
                         "the log names their version), instead of letting them race unchecked")
    sp.add_argument("--host", default="0.0.0.0")
    sp.add_argument("--port", type=int, default=8768)
    sp.add_argument("--data", help="folder for events, results and routes (default: <simbici home>/race-server)")
    sp.add_argument("--profile-store", default="json",
                    help="where rider profiles come from: json, json:PATH or python:package.module:factory")
    sp.add_argument("--create-key", default="",
                    help="only who knows this key may create events (or set SIMBICI_RACE_CREATE_KEY)")
    sp.add_argument("--behind-proxy", action="store_true",
                    help="trust X-Forwarded-For from the HTTPS proxy in front (for the per-address limits)")
    sp.set_defaults(func=cmd_race_server)

    sp = sub.add_parser("accounts", help="run the online accounts service: sign-up and rider profiles (on a server)")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8767)
    sp.add_argument("--behind-proxy", action="store_true",
                    help="trust X-Forwarded-For from the HTTPS proxy in front (for the per-address limit)")
    sp.set_defaults(func=cmd_accounts)

    sp = sub.add_parser("scan", help="find Bluetooth and ANT+ trainers / power meters / HR straps")
    sp.add_argument("--timeout", type=float, default=8.0)
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--ble", action="store_true", help="Bluetooth only")
    g.add_argument("--ant", action="store_true", help="ANT+ only")
    sp.set_defaults(func=cmd_scan)

    sp = sub.add_parser("pair", help="remember a device for auto-connect")
    sp.add_argument("role", choices=["trainer", "hr", "power", "cadence", "controls", "controls2"])
    sp.add_argument("address", help="Bluetooth address, or ant:<fec|pwr|hr|spdcad|cad|spd>:<device number>")
    sp.set_defaults(func=cmd_pair)

    sp = sub.add_parser("controller", help="test a Zwift Ride / Play / Click: print every button message")
    sp.add_argument("address", nargs="?", default="", help="BLE address (default: first one found)")
    sp.add_argument("--seconds", type=float, default=0, help="stop after this long (default: until Ctrl+C)")
    sp.set_defaults(func=cmd_controller)

    sp = sub.add_parser("route", help="manage routes")
    sp.add_argument("action", choices=["add", "list", "rm"])
    sp.add_argument("files", nargs="*")
    sp.add_argument("--name", default="")
    sp.add_argument("--no-dem", action="store_true", help="don't download terrain elevation")
    sp.set_defaults(func=cmd_route)

    sp = sub.add_parser("ride", help="ride a route in the terminal")
    sp.add_argument("route")
    sp.add_argument("--sim", action="store_true")
    sp.add_argument("--trainer", default="")
    sp.add_argument("--hr", default="")
    sp.add_argument("--erg", type=float, default=0, help="ERG mode at this many watts instead of following the grade")
    sp.add_argument("--workout", default="", help="run a structured workout (ERG) while riding the route")
    sp.add_argument("--back", action="store_true", help="ride back down the same road after the end (out and back)")
    sp.add_argument("--ghost", default="", metavar="best|ACTIVITY_ID|imported|imported-stops",
                    help="race an earlier ride on this route: 'best', an activity id, or the ride recorded in "
                         "the imported file ('imported': moving time; 'imported-stops': with its stops)")
    sp.add_argument("--ghost-pace", type=float, default=100, metavar="PCT",
                    help="the ghost rides at this percentage of its speed (80: a handicap; default 100)")
    sp.add_argument("--no-save", action="store_true",
                    help="a test ride: don't save it (no activity, no upload, nothing counted in progress or goals)")
    sp.set_defaults(func=cmd_ride)

    sp = sub.add_parser("workout", help="manage structured workouts (.zwo)")
    sp.add_argument("action", choices=["list", "add", "rm", "import-zwift"])
    sp.add_argument("args", nargs="*")
    sp.set_defaults(func=cmd_workout)

    sp = sub.add_parser("activities", help="list recorded rides, or delete them: activities rm ID...")
    sp.add_argument("action", nargs="?", choices=["list", "rm"], default="list")
    sp.add_argument("ids", nargs="*")
    sp.set_defaults(func=cmd_activities)

    sp = sub.add_parser("upload", help="upload rides to Strava and/or intervals.icu")
    sp.add_argument("ids", nargs="+", metavar="ID")
    sp.add_argument("--to", action="append", choices=["strava", "intervals"],
                    help="where to (default: every service you've set up)")
    sp.set_defaults(func=cmd_upload)

    sp = sub.add_parser("backup", help="back up settings, rides, routes, workouts, plans and goals to one .zip")
    sp.add_argument("path", nargs="?", help="the .zip to write, or a folder (default: here, dated)")
    sp.add_argument("--include-secrets", action="store_true",
                    help="also API keys and tokens (Strava, intervals.icu, Mapillary, Cesium, sign-ins): keep the file private")
    sp.set_defaults(func=cmd_backup)

    sp = sub.add_parser("restore", help="restore a backup .zip")
    sp.add_argument("path")
    sp.add_argument("--mode", choices=["merge", "replace"], default="merge",
                    help="merge (default): keep what is here, add what is new; replace: move the current data aside first")
    sp.add_argument("--conflicts", choices=["newer", "both"], default="newer",
                    help="merge, same item on both sides: keep the newer (default), or keep both (routes, workouts)")
    sp.add_argument("--yes", "-y", action="store_true", help="don't ask")
    sp.set_defaults(func=cmd_restore)

    # argparse can't put positionals after an option (route add --no-dem x.gpx), so
    # collect leftovers ourselves for the commands that take file lists.
    a, extra = p.parse_known_args(argv)
    if extra:
        if a.cmd == "route" and not any(x.startswith("-") for x in extra):
            a.files += extra
        elif a.cmd == "activities" and not any(x.startswith("-") for x in extra):
            a.ids += extra
        elif a.cmd == "workout" and not any(x.startswith("-") for x in extra):
            a.args += extra
        else:
            p.error("unrecognized arguments: " + " ".join(extra))
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.WARNING,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not a.cmd:  # bare `simbici` (e.g. double-clicked) starts the app
        a.host, a.port, a.sim, a.no_browser, a.func = "127.0.0.1", 8765, False, False, cmd_serve
    a.func(a)


if __name__ == "__main__":
    main()
