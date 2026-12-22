"""The race server as a whole, driven by random sequences of what riders and organisers do.

Hypothesis's stateful testing picks a race (road or time trial, with or without bots) and
then a random story: riders sign up, withdraw, connect, connect again from another simbici,
drop, ride (honestly or not), get banned; the organiser moves the start or cancels; the
server restarts; time passes in small and big steps. After every step the rules below are
checked against the real hub and the real race engine (nothing is faked but the clock).
A broken rule is shrunk to the shortest story that breaks it.

The rules:
  - an event only moves forward: upcoming, live, then finished or cancelled, and stays there;
  - results are saved once, and only for a race that finished;
  - in the results every rider who stayed signed up appears once, with a final state;
    positions run 1..n overall and 1..k in each category; finishers come first in their
    category, fastest first; gaps are never negative;
  - a rider who finished, abandoned or never started never races again;
  - a rider has at most one live connection; one that was replaced, dropped or removed
    hears nothing more; nobody hears ticks after the results or the cancellation, or gets
    the results twice, and the results sent are the results saved.
"""
import asyncio
import os
import shutil
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, event, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from simbici.race import hub as hubmod
from simbici.race.auth import AuthUnavailable
from simbici.race.hub import RaceError, RaceHub
from simbici.race.profiles import JsonProfileStore

NOW = 1_800_000_000.0
RIDERS = [("u-1", 320, 70.0), ("u-2", 250, 70.0), ("u-3", 240, 70.0), ("u-4", 200, 75.0)]     # A, B, B, C
RANK = {"upcoming": 0, "live": 1, "finished": 2, "cancelled": 2}
FINAL = ("finished", "dnf", "dns")
STEPS = [0.05, 0.3, 1.0, 4.0, 20.0, 90.0, 400.0, 1300.0]


def flat_route(rid="abcdef12", km=1.0):
    pts = [[-37.0 + i * 0.00009, 145.0, 100.0, i * 10.0] for i in range(int(km * 100) + 1)]
    return {"id": rid, "name": "Flat road", "distance_m": km * 1000, "ascent_m": 0, "loop": False, "points": pts}


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


class Listener:
    """One connection: what it was sent, and whether it should still hear anything."""

    def __init__(self, rider=None):
        self.rider, self.got, self.closed_at = rider, [], None

    def send(self, m):
        self.got.append(m)

    def close(self):
        if self.closed_at is None:
            self.closed_at = len(self.got)


class RaceStory(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.dir = Path(tempfile.mkdtemp(prefix="simbici-race-model-"))
        self.loop = asyncio.new_event_loop()
        self.clock = Clock()
        self.profiles = JsonProfileStore(self.dir / "profiles.json")
        self.saves = 0
        self.hub = self._new_hub()
        self.eid = self.admin = None
        self.tokens = {}              # rider -> entry token, while signed up
        self.conns = {}               # rider -> their current Listener
        self.listeners = []           # every Listener ever made
        self.claimed = {}             # rider -> distance they last said they rode
        self.status = "upcoming"
        self.out = {}                 # rider -> a final state seen live (finished / dnf / dns)

    def _new_hub(self):
        hub = RaceHub(self.dir / "race", self.profiles, clock=self.clock)
        hub.routes.save(flat_route())
        # the race is seeded from the event's random id: fixed here, so a story replays the same
        hub.engine_factory = lambda ev, route, entrants, seed: hubmod._engine_factory(ev, route, entrants, 7)
        hub.field_factory = lambda ev, roster, seed: hubmod._field_factory(ev, roster, 7)
        save = hub.store.save_results

        def counted(eid, res):
            self.saves += 1
            return save(eid, res)
        hub.store.save_results = counted
        return hub

    def teardown(self):
        try:
            self.loop.run_until_complete(self.hub.close())
        finally:
            self.loop.close()
            shutil.rmtree(self.dir, ignore_errors=True)

    def _ev(self):
        return self.hub.store.get(self.eid)

    # ---- the race ----------------------------------------------------------------------
    @initialize(fmt=st.sampled_from(["road", "tt"]), bots=st.integers(0, 1),
                start_in=st.sampled_from([30.0, 400.0, 900.0]), who=st.sets(st.integers(0, len(RIDERS) - 1)))
    def create(self, fmt, bots, start_in, who):
        out = self.hub.create_event({"name": "Club race", "route_id": "abcdef12", "format": fmt,
                                     "start_at": NOW + start_in, "bots_per_category": bots}, trusted=True)
        self.eid, self.admin = out["event"]["id"], out["admin_token"]
        for i in sorted(who):            # the riders who signed up early, and connected
            self.sign_up(i, False)
            self.connect(i)

    # ---- riders ------------------------------------------------------------------------
    @rule(i=st.integers(0, len(RIDERS) - 1), harder=st.booleans())
    def sign_up(self, i, harder):
        rid, ftp, kg = RIDERS[i]
        cat = "A" if harder else None
        try:
            out = self.hub.signup(self.eid, {"id": rid, "name": rid.upper(), "weight_kg": kg, "ftp_w": ftp},
                                  category=cat, trusted=True)
        except RaceError as e:
            assert e.status in (400, 403, 409), e
            return
        assert rid not in self.tokens, "signed up twice"
        assert rid not in self._ev().banned
        self.tokens[rid] = out["entry_token"]

    @rule(i=st.integers(0, len(RIDERS) - 1))
    def withdraw(self, i):
        rid = RIDERS[i][0]
        if rid not in self.tokens:
            return
        started = self._ev().started_at is not None
        try:
            self.hub.withdraw(self.eid, rid, self.tokens[rid])
        except RaceError as e:
            assert e.status == 409, e
            return
        if not started:
            assert self._ev().entrant(rid) is None
            del self.tokens[rid]

    @rule(i=st.integers(0, len(RIDERS) - 1))
    def connect(self, i):
        rid = RIDERS[i][0]
        if rid not in self.tokens:
            return
        conn = Listener(rid)
        try:
            unsub = self.hub.subscribe(self.eid, conn.send, rid, self.tokens[rid], conn.close)
        except RaceError as e:
            assert e.status in (403, 404), e
            return
        conn.unsub = unsub
        self.listeners.append(conn)
        old = self.conns.get(rid)
        if old is not None:
            assert old.closed_at is not None, "the older connection was not closed"
        self.conns[rid] = conn

    @rule(i=st.integers(0, len(RIDERS) - 1))
    def disconnect(self, i):
        conn = self.conns.pop(RIDERS[i][0], None)
        if conn is not None:
            conn.unsub()
            conn.close()

    @rule()
    def spectate(self):
        conn = Listener()
        try:
            conn.unsub = self.hub.subscribe(self.eid, conn.send)
        except RaceError as e:
            assert e.status == 404, e
            return
        self.listeners.append(conn)

    @rule(i=st.integers(0, len(RIDERS) - 1), metres=st.sampled_from([-50.0, 0.0, 5.0, 30.0, 300.0, 5000.0]),
          kmh=st.sampled_from([0.0, 35.0, 200.0]), watts=st.sampled_from([0.0, 250.0, 2000.0]))
    def ride(self, i, metres, kmh, watts):
        rid = RIDERS[i][0]
        if rid not in self.conns:        # the server only hears riders over their connection
            return
        d = max(0.0, self.claimed.get(rid, 0.0) + metres)
        self.claimed[rid] = d
        self.hub.rider_state(self.eid, rid, {"state": "riding", "distance": d, "speed_kmh": kmh, "power": watts})

    @rule(who=st.sets(st.integers(0, len(RIDERS) - 1), min_size=1), seconds=st.sampled_from([10, 40, 120]),
          kmh=st.sampled_from([25.0, 36.0, 45.0]))
    def ride_along(self, who, seconds, kmh):
        """Riders ride steadily together (one report a second each) while the server runs."""
        ids = [RIDERS[i][0] for i in sorted(who)]
        for _ in range(seconds):
            self.clock.t += 1.0
            for rid in [r for r in ids if r in self.conns]:
                self.claimed[rid] = self.claimed.get(rid, 0.0) + kmh / 3.6
                self.hub.rider_state(self.eid, rid, {"state": "riding", "distance": self.claimed[rid],
                                                     "speed_kmh": kmh, "power": 250.0})
            self.loop.run_until_complete(self.hub.run_once())

    @rule(i=st.integers(0, len(RIDERS) - 1))
    def ban(self, i):
        rid = RIDERS[i][0]
        try:
            self.hub.ban_rider(self.eid, rid, self.admin, "story")
        except RaceError as e:
            assert e.status == 404, e
            return
        conn = self.conns.pop(rid, None)
        if conn is not None:
            assert conn.closed_at is not None, "a banned rider's connection stayed open"
        if self._ev().entrant(rid) is None:
            self.tokens.pop(rid, None)

    # ---- the organiser and the server --------------------------------------------------
    @rule(by=st.sampled_from([-600.0, -60.0, 60.0, 900.0]))
    def move_start(self, by):
        ev = self._ev()
        try:
            self.hub.update_event(self.eid, {"start_at": ev.start_at + by}, self.admin, trusted=True)
        except RaceError as e:
            assert e.status in (400, 409), e

    @rule(roll=st.integers(0, 39))
    def cancel(self, roll):
        if roll or self._ev().status(self.clock()) not in ("upcoming", "live"):
            return               # rare: most stories should get to race
        self.hub.cancel_event(self.eid, self.admin)
        assert self._ev().cancelled

    @rule(roll=st.integers(0, 7))
    def restart(self, roll):
        if roll:
            return
        self.loop.run_until_complete(self.hub.close())
        for conn in self.conns.values():
            conn.close()
        self.conns.clear()
        self.hub = self._new_hub()

    @rule(step=st.sampled_from(STEPS))
    def wait(self, step):
        """Time passes on a running server: it steps every few seconds (every TICK_S really)."""
        end = self.clock.t + step
        while self.clock.t < end:
            self.clock.t = min(end, self.clock.t + 5.0)
            self.loop.run_until_complete(self.hub.run_once())

    @rule(step=st.sampled_from([400.0, 1300.0]), roll=st.integers(0, 7))
    def server_asleep(self, step, roll):
        """Rarely, the server doesn't step at all for a long while (a suspended machine)."""
        if roll:
            return
        self.clock.t += step
        self.loop.run_until_complete(self.hub.run_once())

    # ---- the rules ---------------------------------------------------------------------
    @invariant()
    def only_forward(self):
        if self.eid is None:
            return
        now = self._ev().status(self.clock())
        assert RANK[now] >= RANK[self.status], f"{self.status} -> {now}"
        if RANK[self.status] == 2:
            assert now == self.status, f"{self.status} -> {now}"
        self.status = now
        event(f"reached {now}")
        if now == "finished":
            res = self.hub.results(self.eid)
            event("finishers: %d" % sum(r['state'] == 'finished' and not r['is_bot'] for r in res['overall']))

    @invariant()
    def results_once_and_sound(self):
        if self.eid is None:
            return
        ev = self._ev()
        assert self.saves <= 1, "results saved twice"
        if ev.finished_at is None:
            assert self.saves == 0, "results saved for a race that did not finish"
            return
        assert not ev.cancelled and self.saves == 1
        res = self.hub.results(self.eid)
        rows = res["overall"]
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids)), f"a rider twice: {ids}"
        entered = set(self.tokens)       # who this story signed up and didn't withdraw before the gun
        assert entered <= set(ids), f"missing from the results: {entered - set(ids)}"
        in_cats = [r["id"] for rs in res["by_category"].values() for r in rs]
        assert sorted(in_cats) == sorted(ids), "the categories don't hold exactly the riders"
        assert [r["pos"] for r in rows] == list(range(1, len(rows) + 1))
        for r in rows:
            assert r["state"] in FINAL, r
            assert r["gap_s"] is None or r["gap_s"] >= 0, r
        for cid, rs in res["by_category"].items():
            assert [r["cat_pos"] for r in rs] == list(range(1, len(rs) + 1)), cid
            fin = [r for r in rs if r["state"] == "finished"]
            assert rs[:len(fin)] == fin, f"{cid}: a finisher ranked behind a non-finisher"
            times = [r["time_s"] for r in fin]
            assert times == sorted(times), f"{cid}: finishers out of order {times}"
            if fin:
                assert fin[0]["gap_s"] == 0
        for rid, state in self.out.items():
            row = next((r for r in rows if r["id"] == rid), None)
            assert row is None or row["state"] == state, f"{rid} was {state} live, {row['state']} in the results"

    @invariant()
    def out_stays_out(self):
        if self.eid is None:
            return
        L = self.hub._live.get(self.eid)
        if L is None or L.engine is None:
            return
        live = self.hub.live(self.eid)
        rows = live["riders"]
        assert [r["pos"] for r in rows] == list(range(1, len(rows) + 1))
        for r in rows:
            if r["id"] in self.out:
                assert r["state"] == self.out[r["id"]], f"{r['id']}: {self.out[r['id']]} -> {r['state']}"
            elif r["state"] in FINAL:
                self.out[r["id"]] = r["state"]
            assert r["gap_s"] is None or r["gap_s"] >= 0, r

    @invariant()
    def connections(self):
        if self.eid is None:
            return
        subs = self.hub._subs.get(self.eid, [])
        riders = [s.rider_id for s in subs if s.rider_id]
        assert len(riders) == len(set(riders)), f"two connections for one rider: {riders}"
        for conn in self.listeners:
            if conn.closed_at is not None:
                late = [m["type"] for m in conn.got[conn.closed_at:]]
                assert not late, f"{conn.rider or 'spectator'} heard {late} after being closed"
            types = [m["type"] for m in conn.got]
            assert types.count("results") <= 1, f"results twice: {types}"
            for end in ("results", "cancelled"):
                if end in types:
                    after = types[types.index(end) + 1:]
                    assert "tick" not in after and "field" not in after, f"{after} after {end}"
            for m in conn.got:
                if m["type"] == "results":
                    assert m["results"] == self.hub.results(self.eid)


EXAMPLES = int(os.environ.get("SIMBICI_RACE_STORIES", "150"))      # more for a long local hunt
RaceStory.TestCase.settings = settings(max_examples=EXAMPLES, stateful_step_count=60, deadline=None,
                                       database=None, print_blob=True,      # no .hypothesis folder; a failure prints how to replay it
                                       suppress_health_check=[HealthCheck.too_slow])
test_race_stories = RaceStory.TestCase


# ---- the account check at the gun, while the race goes on ---------------------------------
class SlowAccounts:
    """An accounts service that answers only when the test lets it: the race goes on meanwhile."""
    kind = "accounts"

    def __init__(self, signed_in):
        self.signed_in = signed_in              # credential -> account id; the rest are signed out
        self.asked, self.gate, self.down = [], None, False

    async def authenticate(self, hello, fresh=False):
        from simbici.race.auth import Identity, bearer
        tok = bearer(hello)
        self.asked.append((tok, fresh))
        await self.gate.wait()
        if self.down:
            raise AuthUnavailable("the accounts service is down")
        who = self.signed_in.get(tok)
        return Identity(who, who.upper(), True) if who else None


OLD, NEW = "old-sign-in-0123456789", "new-sign-in-0123456789"


def gun_story(tmp_path, during):
    """Ann connects with a sign-in, the gun fires, and while the race server is still asking
    the accounts service about her, ``during(hub, eid, ann)`` happens. Returns the hub, the
    event id, the authenticator and Ann's connections."""
    async def go():
        auth = SlowAccounts({NEW: "acct-42"})
        auth.gate = asyncio.Event()
        clock = Clock()
        hub = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "p.json"), clock=clock, auth=auth,
                      accounts_url="https://accounts.example")
        hub.routes.save(flat_route())
        eid = hub.create_event({"name": "Club race", "route_id": "abcdef12", "start_at": NOW + 60,
                                "bots_per_category": 1}, trusted=True)["event"]["id"]
        ann = hub.signup(eid, {"id": "acct-42", "name": "Ann", "weight_kg": 70, "ftp_w": 250}, trusted=True)
        first = Listener("acct-42")
        hub.subscribe(eid, first.send, "acct-42", ann["entry_token"], first.close, credential=OLD,
                      on_refused=first.close)
        clock.t = NOW + 61
        await hub.run_once()                                  # the gun: the check starts
        await asyncio.sleep(0)
        assert auth.asked == [(OLD, True)]               # asked afresh, not from a cache
        check = hub._live[eid].recheck
        conns = await during(hub, eid, ann, first)
        auth.gate.set()                                        # the accounts service answers
        refused = await check                                  # it ends, whatever happened
        L = hub._live.get(eid)
        state = {r["id"]: r["state"] for r in hub.live(eid)["riders"]}.get("acct-42") if L else None
        await hub.close()
        return hub, eid, refused, state, first, conns
    return asyncio.run(go())


def test_a_rider_who_signed_in_again_during_the_check_races_on(tmp_path):
    """Ann's first connection carried a sign-in she has since left; she connected again with a
    new one while the check of the old one was under way. The old answer is not hers any more."""
    async def reconnect(hub, eid, ann, first):
        second = Listener("acct-42")
        hub.subscribe(eid, second.send, "acct-42", ann["entry_token"], second.close, credential=NEW,
                      on_refused=second.close)
        assert first.closed_at is not None
        return second

    hub, eid, refused, state, first, second = gun_story(tmp_path, reconnect)
    assert refused == [] and state in ("waiting", "racing"), (refused, state)
    assert second.closed_at is None, "her new connection was closed"
    assert not any(m["type"] == "error" for m in second.got), second.got


def test_a_rider_still_on_the_refused_sign_in_is_withdrawn(tmp_path):
    async def nothing(hub, eid, ann, first):
        return None

    hub, eid, refused, state, first, _ = gun_story(tmp_path, nothing)
    assert refused == ["acct-42"] and state in ("dns", "dnf"), (refused, state)
    assert first.closed_at is not None
    assert {"type": "error", "message": "your account can't race on this server"} in first.got


def test_a_rider_removed_during_the_check_is_told_once(tmp_path):
    async def remove(hub, eid, ann, first):
        ev = hub.store.get(eid)
        hub.ban_rider(eid, "acct-42", "", by="admin page")
        assert first.closed_at is not None and ev.entrant("acct-42") is not None

    hub, eid, refused, state, first, _ = gun_story(tmp_path, remove)
    assert state in ("dns", "dnf"), state
    errors = [m for m in first.got if m["type"] == "error"]
    assert errors == [{"type": "error", "message": "the organiser removed you from this event"}], errors


def test_a_rider_who_left_during_the_check_is_still_withdrawn(tmp_path):
    async def leave(hub, eid, ann, first):
        hub.kick("acct-42", "gone")         # as when their socket closes
        n = len(first.got)
        first.close()
        return n

    hub, eid, refused, state, first, n = gun_story(tmp_path, leave)
    assert refused == ["acct-42"] and state in ("dns", "dnf"), (refused, state)
    assert first.closed_at <= n


def test_the_check_ends_when_the_race_ends_even_if_the_service_is_down(tmp_path):
    async def cancel_and_fail(hub, eid, ann, first):
        hub.auth.down = True
        hub.cancel_event(eid, "", by="admin page")

    hub, eid, refused, state, first, _ = gun_story(tmp_path, cancel_and_fail)
    assert refused == [] and hub.store.get(eid).cancelled


def test_a_race_cancelled_during_the_check(tmp_path):
    async def cancel(hub, eid, ann, first):
        hub.cancel_event(eid, "", by="admin page")

    hub, eid, refused, state, first, _ = gun_story(tmp_path, cancel)
    ev = hub.store.get(eid)
    assert ev.cancelled and ev.finished_at is None and hub.store.results(eid) is None
    assert refused == [] and state is None
    assert [m["type"] for m in first.got][-1] == "cancelled", first.got


def test_a_server_closed_during_the_check(tmp_path):
    async def close(hub, eid, ann, first):
        await hub.close()

    hub, eid, refused, state, first, _ = gun_story(tmp_path, close)
    assert refused == [] and not any(m["type"] == "error" for m in first.got), first.got
