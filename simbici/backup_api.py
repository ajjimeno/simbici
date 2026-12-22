"""HTTP endpoints of Settings → Backup & restore (/api/backup, /api/restore), and the
automatic weekly backups. The work itself is in backup.py.

Restoring is two steps: the .zip is uploaded and checked (``/api/restore/preview`` answers what
it holds and what would change), then ``/api/restore`` applies it. Neither runs while a ride is
on, and no ride starts while a restore runs.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import secrets
import shutil
import tempfile
import time
from datetime import date
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from aiohttp import web

from . import backup, config

log = logging.getLogger("simbici.backup")
AUTO_CHECK_S = 3600          # how often the weekly backup looks whether one is due
AUTO_FIRST_S = 120           # ... and the first time, after startup


def _local(request) -> bool:
    try:
        return ipaddress.ip_address(request.remote or "").is_loopback
    except ValueError:
        return False


def _same_origin(request) -> bool:
    """Writes come from simbici's own page, not from another web site in the browser."""
    if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
        return False
    origin = request.headers.get("Origin")
    return not origin or urlsplit(origin).netloc == request.host


def _err(msg: str, status: int = 400) -> web.Response:
    return web.json_response({"error": msg}, status=status)


class BackupApi:
    def __init__(self, core):
        self.core = core
        self.lock = asyncio.Lock()
        self.restoring = False
        self.pending: Optional[dict] = None      # {"token", "dir", "path", "man", "at"}
        self.auto_error = ""
        self._auto: Optional[asyncio.Task] = None

    def riding(self) -> bool:
        s = self.core.session
        return s is not None and s.state != "finished"

    def changing_rider(self) -> bool:
        return getattr(self.core, "switch_to", None) is not None

    # ------------------------------------------------------------ backup --
    async def status(self, request):
        st = self.core.settings
        return web.json_response({"riding": self.riding(), "restoring": self.restoring,
                                  "auto": {"dir": st.auto_backup_dir, "keep": st.auto_backup_keep,
                                           "last": backup.last_auto(st.auto_backup_dir) if st.auto_backup_dir else None,
                                           "error": self.auto_error}})

    async def download(self, request):
        secrets_on = request.query.get("secrets") in ("1", "true")
        if secrets_on and not _local(request):
            return _err("API keys and tokens can only be backed up on this computer itself", 403)
        td = Path(tempfile.mkdtemp(prefix="simbici-backup-"))
        name = backup.default_name()
        try:
            await asyncio.to_thread(backup.create, td / name, secrets_on)
            path = td / name
            resp = web.StreamResponse(headers={"Content-Type": "application/zip",
                                               "Content-Disposition": f'attachment; filename="{name}"',
                                               "Content-Length": str(path.stat().st_size),
                                               "Cache-Control": "no-store"})
            await resp.prepare(request)
            with open(path, "rb") as f:
                while chunk := await asyncio.to_thread(f.read, 1 << 20):
                    await resp.write(chunk)
            await resp.write_eof()
            return resp
        finally:
            shutil.rmtree(td, ignore_errors=True)

    # ----------------------------------------------------------- restore --
    def _drop_pending(self) -> None:
        if self.pending:
            shutil.rmtree(self.pending["dir"], ignore_errors=True)
            self.pending = None

    async def preview(self, request):
        """The .zip as the request body: stored in a temp folder, checked, compared."""
        if not _same_origin(request):
            return _err("refused", 403)
        if config.guest:     # a backup holds its rider's keys and sign-ins (Intervals.icu, races...)
            return _err("Guest riders cannot restore a backup", 403)
        if self.riding():
            return _err("Finish your ride first", 409)
        if request.content_length and request.content_length > backup.MAX_ZIP_BYTES:
            return _err("the file is too big", 413)
        async with self.lock:
            self._drop_pending()
            td = Path(tempfile.mkdtemp(prefix="simbici-restore-"))
            path = td / "upload.zip"
            n = 0
            try:
                with open(path, "wb") as f:
                    async for chunk in request.content.iter_chunked(1 << 20):
                        n += len(chunk)
                        if n > backup.MAX_ZIP_BYTES:
                            raise backup.BackupError("the file is too big")
                        await asyncio.to_thread(f.write, chunk)
                if not n:
                    raise backup.BackupError("no file")
                man = await asyncio.to_thread(backup.check, path)
                pv = await asyncio.to_thread(backup.preview_of, man, None)
            except backup.BackupError as e:
                shutil.rmtree(td, ignore_errors=True)
                return _err(f"Not a backup simbici can restore: {e}")
            except BaseException:
                shutil.rmtree(td, ignore_errors=True)
                raise
            token = secrets.token_hex(8)
            self.pending = {"token": token, "dir": td, "path": path, "man": man, "at": time.time()}
            return web.json_response({**pv, "token": token})

    async def cancel(self, request):
        if not _same_origin(request):
            return _err("refused", 403)
        async with self.lock:
            self._drop_pending()
        return web.json_response({"ok": True})

    async def restore(self, request):
        if not _same_origin(request):
            return _err("refused", 403)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return _err("JSON object expected")
        mode, conflicts = body.get("mode", "merge"), body.get("conflicts", "newer")
        if mode not in ("merge", "replace") or conflicts not in ("newer", "both"):
            return _err("mode is merge or replace, conflicts newer or both")
        if config.guest:
            return _err("Guest riders cannot restore a backup", 403)
        async with self.lock:
            p = self.pending
            if not p or not secrets.compare_digest(str(body.get("token") or ""), p["token"]):
                return _err("Upload the backup again", 404)
            if self.riding():
                return _err("Finish your ride first", 409)
            if self.changing_rider():
                return _err("Changing rider: one moment", 503)
            self.restoring = True
            try:
                rep = await asyncio.to_thread(backup.restore, p["path"], mode, conflicts, None, p["man"])
            except backup.BackupError as e:
                return _err(f"Restore failed: {e}")
            except OSError as e:
                log.exception("restore failed")
                return _err(f"Restore failed: {e}", 500)
            finally:
                self.restoring = False
                self._drop_pending()
            await self.after_restore()
        return web.json_response(rep)

    async def after_restore(self) -> None:
        """Take the restored data on: settings, phones, achievements (the training index
        rebuilds itself from the rides when next used)."""
        core = self.core
        fresh = config.Settings.load()
        for k, v in fresh.to_dict().items():       # in place: other parts hold this object
            setattr(core.settings, k, v)
        comp = getattr(core, "companion", None)
        if comp is not None:
            try:
                comp.data = comp._load()
                if comp.data["enabled"] and comp.bound is None:
                    await comp.start()
                elif not comp.data["enabled"] and comp.bound is not None:
                    await comp.stop()
            except Exception as e:
                log.warning("phone companion after restore: %s", e)
        if core.settings.motivation_enabled:
            def update():
                from . import motivation
                motivation.Motivation().update(date.today())
            try:
                await asyncio.to_thread(update)
            except Exception as e:
                log.warning("goals & achievements after restore: %s", e)

    # --------------------------------------------------------- automatic --
    async def auto_once(self) -> Optional[Path]:
        st = self.core.settings
        folder = st.auto_backup_dir.strip()
        if not folder or self.riding() or self.restoring:
            return None
        try:
            made = await asyncio.to_thread(backup.auto_backup, Path(folder), st.auto_backup_keep)
            self.auto_error = ""
            if made:
                log.info("automatic backup: %s", made)
            return made
        except (backup.BackupError, OSError) as e:
            self.auto_error = str(e)
            log.warning("automatic backup failed: %s", e)
            return None

    async def auto_loop(self) -> None:
        await asyncio.sleep(AUTO_FIRST_S)
        while True:
            await self.auto_once()
            await asyncio.sleep(AUTO_CHECK_S)


def register(app: web.Application, core) -> BackupApi:
    api = BackupApi(core)
    r = app.router
    r.add_get("/api/backup", api.download)
    r.add_get("/api/backup/status", api.status)
    r.add_post("/api/restore/preview", api.preview)
    r.add_post("/api/restore/cancel", api.cancel)
    r.add_post("/api/restore", api.restore)

    async def on_start(app):
        api._auto = asyncio.create_task(api.auto_loop())

    async def on_stop(app):
        if api._auto:
            api._auto.cancel()
        api._drop_pending()

    app.on_startup.append(on_start)
    app.on_shutdown.append(on_stop)
    return api
