"""HTTP endpoints of the optional training & progress feature (/api/training/...).

All of them answer 404 while the ``training_enabled`` setting is off, so with the feature off
nothing is read, computed or written. Rides need no hook at their end: the index and the plan
catch up with new activities the next time the Progress tab or the plan is opened.
"""
from __future__ import annotations

import asyncio
from datetime import date
from typing import Optional

from aiohttp import web

from . import plans, training

OFF = {"error": "Training & progress is off (turn it on in Rider settings)"}


def _today() -> date:
    return date.today()


class TrainingApi:
    def __init__(self, core):
        self.core = core          # the server's App: settings, workouts
        self.lock = asyncio.Lock()

    @property
    def on(self) -> bool:
        return bool(self.core.settings.training_enabled)

    def _off(self) -> Optional[web.Response]:
        return None if self.on else web.json_response(OFF, status=404)

    async def _body(self, request) -> dict:
        try:
            d = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text='{"error": "JSON body expected"}', content_type="application/json")
        if not isinstance(d, dict):
            raise web.HTTPBadRequest(text='{"error": "JSON object expected"}', content_type="application/json")
        return d

    # ---- progress ----
    async def progress(self, request):
        if (r := self._off()):
            return r
        async with self.lock:
            out = await asyncio.to_thread(training.progress, self.core.settings, _today())
        return web.json_response(out)

    async def ftp(self, request):
        """{"ftp": W, "method": ..., "rides": [...]} accepts an estimate; {"dismiss": W} ignores it."""
        if (r := self._off()):
            return r
        d = await self._body(request)
        async with self.lock:
            hist = training.FtpHistory()
            if "dismiss" in d:
                hist.dismiss(int(d["dismiss"]))
                return web.json_response({"ok": True})
            try:
                new = int(round(float(d["ftp"])))
            except (KeyError, TypeError, ValueError):
                return web.json_response({"error": "ftp expected"}, status=400)
            if not 50 <= new <= 700:
                return web.json_response({"error": "FTP must be 50-700 W"}, status=400)
            s = self.core.settings
            old = s.ftp_w
            s.ftp_w = new
            s.save()
            ch = hist.accept(old, new, str(d.get("method") or "manual")[:20], d.get("rides") or [], _today())
            p = plans.load()
            if p and p["status"] in ("active", "paused") and old != new:
                plans.ftp_changed(p, old, new, _today())
                plans.save(p)
        return web.json_response({"ok": True, "change": ch, "settings": s.to_dict()})

    # ---- plans ----
    def _plan_view(self, refresh: bool = True) -> dict:
        p = plans.load()
        store = plans.Memo(self.core.workouts)
        if p is None or p.get("status") == "quit":
            return {"plan": None, "templates": plans.templates()}
        today = _today()
        if refresh and p["status"] == "active":
            rides = training.TrainingIndex().update()
            if plans.refresh(p, rides, today, store):
                plans.save(p)
        return {"plan": plans.view(p, today, store), "templates": plans.templates()}

    async def plan(self, request):
        if (r := self._off()):
            return r
        async with self.lock:
            return web.json_response(await asyncio.to_thread(self._plan_view))

    async def plan_create(self, request):
        if (r := self._off()):
            return r
        d = await self._body(request)
        try:
            start = date.fromisoformat(d["start"]) if d.get("start") else _today()
            # an event plan ends on the event's date (plans.event_start), at most two years ahead
            event = date.fromisoformat(str(d["event"])) if d.get("event") else None
            if event and (event - _today()).days > 730:
                raise ValueError("the event must be within two years")
            p = plans.create(str(d.get("template", "")), int(d.get("days_per_week", 4)), start, self.core.settings.ftp_w,
                             event, str(d.get("event_name") or ""))
        except (ValueError, TypeError) as e:
            return web.json_response({"error": str(e)}, status=400)
        async with self.lock:
            plans.save(p)       # (a new plan has nothing to catch up with yet)
            return web.json_response(await asyncio.to_thread(self._plan_view, False))

    async def plan_action(self, request):
        """{"action": "pause" | "resume" | "quit" | "skip", "entry": id}"""
        if (r := self._off()):
            return r
        d = await self._body(request)
        act, today = d.get("action"), _today()
        async with self.lock:
            p = plans.load()
            if p is None:
                return web.json_response({"error": "no plan"}, status=404)
            if act == "pause":
                plans.pause(p, today)
            elif act == "resume":
                plans.resume(p, today)
            elif act == "quit":
                p["status"] = "quit"
                plans._log(p, today, "Quit")
            elif act == "skip":
                if not plans.skip(p, str(d.get("entry", "")), today):
                    return web.json_response({"error": "no such planned session"}, status=400)
            else:
                return web.json_response({"error": "unknown action"}, status=400)
            plans.save(p)
            return web.json_response(await asyncio.to_thread(self._plan_view))

    async def feedback(self, request):
        """{"activity_id": ..., "feel": "easy" | "right" | "hard"} after a plan ride."""
        if (r := self._off()):
            return r
        d = await self._body(request)
        async with self.lock:
            p = plans.load()
            if p is None or p["status"] not in ("active", "paused", "done"):
                return web.json_response({"error": "no plan"}, status=404)
            store = plans.Memo(self.core.workouts)
            rides = await asyncio.to_thread(training.TrainingIndex().update)
            plans.refresh(p, rides, _today(), store)     # the ride just saved: mark it done first
            try:
                e = plans.feedback(p, str(d.get("activity_id", "")), str(d.get("feel", "")), _today())
            except ValueError as ex:
                return web.json_response({"error": str(ex)}, status=400)
            if e is None:
                return web.json_response({"error": "that ride is not a session of the plan"}, status=404)
            plans.save(p)
            return web.json_response({"ok": True, "scale": p["scale"], "log": p["log"][-3:]})

    async def workout(self, request):
        if (r := self._off()):
            return r
        w = self.plan_workout(request.match_info["id"])
        if w is None:
            raise web.HTTPNotFound()
        return web.json_response(w)

    def plan_workout(self, wid: str) -> Optional[dict]:
        """The plan session behind a ``plan-...`` workout id, at the plan's intensity (None if none)."""
        if not self.on:
            return None
        p = plans.load()
        e = plans.find_entry(p, wid) if p else None
        return plans.resolve(p, e, plans.Memo(self.core.workouts)) if e else None


def add_routes(router, core) -> TrainingApi:
    t = TrainingApi(core)
    router.add_get("/api/training", t.progress)
    router.add_post("/api/training/ftp", t.ftp)
    router.add_get("/api/training/plan", t.plan)
    router.add_post("/api/training/plan", t.plan_create)
    router.add_post("/api/training/plan/action", t.plan_action)
    router.add_post("/api/training/feedback", t.feedback)
    router.add_get("/api/training/workouts/{id}", t.workout)
    return t
