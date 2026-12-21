"""The competitions UI (simbici/web/race.js and its hooks in app.js / world.js).

The browser code has no build step, so these tests check what can be checked without a
browser: every web module parses (node --check), race.js's pure helpers behave (run in node),
the mock race it shows in the browser has exactly the server's shapes (the protocol
validators accept it unchanged), the create form's body passes Event.create, and every
element race.js looks up exists in index.html. Tests that need node skip without it.
"""
import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici.race import events, protocol

ROOT = Path(__file__).parent.parent
WEB = ROOT / "simbici" / "web"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node not installed")


def run_node(tmp_path, script: str):
    """Runs an ES module script with race.js importable as ./race.mjs, in English; returns its
    JSON output."""
    shutil.copy(WEB / "race.js", tmp_path / "race.mjs")
    shutil.copy(WEB / "ask.js", tmp_path / "ask.js")
    shutil.copy(WEB / "i18n.js", tmp_path / "i18n.js")
    shutil.copy(WEB / "storage-rename.js", tmp_path / "storage-rename.js")   # i18n.js imports it
    en = (WEB / "locales" / "en.json").read_text(encoding="utf-8")
    (tmp_path / "t.mjs").write_text(f"import {{ _install }} from './i18n.js';\n_install({{ en: {en} }}, 'en');\n"
                                    "const R = await import('./race.mjs');\n" + script, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "t.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@needs_node
@pytest.mark.parametrize("name", ["app.js", "world.js", "rider.js", "race.js", "street.js", "sound.js"])
def test_web_module_parses(tmp_path, name):
    shutil.copy(WEB / name, tmp_path / (name[:-3] + ".mjs"))
    r = subprocess.run([NODE, "--check", str(tmp_path / (name[:-3] + ".mjs"))], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr


@needs_node
def test_mock_race_matches_the_protocol(tmp_path):
    out = run_node(tmp_path, """
      const views = [-30, 0, 400, 2500, 99999].map(t => R.mockView({ t, n: 100, lapM: 15000, laps: 2 }));
      const tt = R.mockView({ t: 300, n: 40, format: 'tt', role: 'rider', me: 'local-0123456789ab' });
      console.log(JSON.stringify({ views, tt }));""")
    for v in out["views"] + [out["tt"]]:
        rows = v["riders"]
        assert [r["pos"] for r in rows] == list(range(1, len(rows) + 1))     # sorted by pos, unique
        for cat in {r["category"] for r in rows}:
            cps = sorted(r["cat_pos"] for r in rows if r["category"] == cat)
            assert cps == list(range(1, len(cps) + 1))
        subj = next(r for r in rows if r["id"] == v["follow"])
        assert v["subject_distance"] == subj["distance"]
        for r in rows:
            # a RaceRider is FieldEntry + TickRow + {color, me, gap_m}: both validators keep it as is
            tick = protocol.clean_tick_row(r)
            assert tick == {k: r[k] for k in tick}, r
            field = protocol.clean_field_entry(r)
            assert field and field["id"] == r["id"] and field["category"] == r["category"]
            assert re.match(r"^#[0-9a-f]{6}$", r["color"])
            assert abs(r["gap_m"] - (r["distance"] - v["subject_distance"])) < 0.2
        assert protocol.clean_tick({"type": "tick", "phase": v["phase"], "t": v["t"], "server_now": v["server_now"],
                                    "riders": rows})["riders"]
        ev = v["event"]
        assert ev["distance_m"] == ev["laps"] * ev["route_distance_m"]
        assert [c["id"] for c in ev["categories"]] == [c.id for c in events.default_categories()]
    phases = [v["phase"] for v in out["views"]]
    assert phases[0] == "waiting" and phases[2] == "racing" and phases[-1] == "finished"
    assert all(r["state"] == "waiting" for r in out["views"][0]["riders"])
    assert all(r["state"] == "finished" and r["time_s"] for r in out["views"][-1]["riders"])
    tt = out["tt"]
    assert tt["me"] == "local-0123456789ab" and sum(r["me"] for r in tt["riders"]) == 1
    assert all(r["points"] == 0 and r["kom"] == 0 for r in tt["riders"])   # no points in a time trial
    assert len({r["start_offset_s"] for r in tt["riders"]}) > 5           # staggered starts


@needs_node
def test_default_categories_match_the_server(tmp_path):
    cats = run_node(tmp_path, "console.log(JSON.stringify(R.DEFAULT_CATEGORIES));")
    assert cats == [c.__dict__ for c in events.default_categories()]


@needs_node
def test_create_form_body_passes_event_create(tmp_path):
    now = 1765500000.0
    out = run_node(tmp_path, f"""
      const base = {{ name: '  Tuesday <hill> race ', route_id: 'a1b2c3d4', route_name: 'Mt Hotham', start: {now + 3600},
        laps: '1', difficulty: 'hard', drafting: true, tt_interval_s: '45', enforce_categories: true, created_by: 'Ann' }};
      const road = R.createBody({{ ...base, format: 'road', timing_points: 'auto' }});
      const tt = R.createBody({{ ...base, format: 'tt', categories: [
          {{ id: 'X', name: 'Open', min_wkg: '0', max_wkg: '', bots: '12', start_offset_s: '60', color: '#123456' }}],
        timing_points: [{{ kind: 'split', name: 'Bridge', km: '3.5' }}, {{ kind: 'kom', name: '', km: '7', kom_category: 'Cat 2' }}] }});
      const edit = R.createBody({{ ...base, format: 'road', difficulty: '1.3', timing_points: [
          {{ kind: 'sprint', name: 'Town', km: '2' }}, {{ kind: 'sprint', name: 'Bridge', km: '4' }}] }});
      console.log(JSON.stringify({{ road, tt, edit }}));""")
    ev, token = events.Event.create(out["road"], now)
    assert token and ev.name == "Tuesday <hill> race" and ev.format == "road" and ev.drafting
    assert ev.bot_difficulty == 1.15 and ev.start_at == now + 3600 and ev.created_by == "Ann"
    assert [c.id for c in ev.categories] == ["A", "B", "C", "D"]
    ev, _ = events.Event.create(out["tt"], now)
    assert ev.format == "tt" and not ev.drafting and ev.tt_interval_s == 45
    assert [(c.id, c.max_wkg, c.bots, c.start_offset_s, c.color) for c in ev.categories] == [("X", None, 12, 60, "#123456")]
    assert [(t.id, t.kind, t.distance_m, t.kom_category) for t in ev.timing_points] == [
        ("split-1", "split", 3500.0, None), ("kom-1", "kom", 7000.0, "Cat 2")]
    ev, _ = events.Event.create(out["edit"], now)
    assert ev.bot_difficulty == 1.3 and [t.id for t in ev.timing_points] == ["sprint-1", "sprint-2"]
    ev.update(out["edit"], now)                                 # the edit form sends the same body


@needs_node
def test_pure_helpers(tmp_path):
    out = run_node(tmp_path, """
      const riders = Array.from({ length: 200 }, (_, i) => ({ id: 'r' + i, gap: (i % 2 ? -1 : 1) * i * 3 }));
      const plan = R.lodPlan(riders, { me: 'r150', follow: 'r140', full: 24, max: 150, tags: 12 });
      // hysteresis: a rider holding a model keeps it a little past the nearest 24
      const keep = R.lodPlan(riders, { full: 24, max: 150, tags: 12, hasModel: ['r27', 'r100'] });
      const cells = [
        { state: 'racing', gap_s: 0, time_s: 3725.4, distance: 1 },
        { state: 'racing', gap_s: 75.2, time_s: 3800, distance: 1 },
        { state: 'racing', gap_s: null, time_s: 10, distance: 12345 },
        { state: 'finished', gap_s: 0.2, time_s: 61 },
        { state: 'waiting', start_offset_s: 90 }, { state: 'dnf' }, { state: 'dns' },
      ].map(R.gapCell);
      const b = R.bucketEvents([
        { id: 'a', status: 'upcoming', start_at: 30 }, { id: 'b', status: 'upcoming', start_at: 10 },
        { id: 'c', status: 'live', start_at: 5 }, { id: 'd', status: 'finished', start_at: 1 },
        { id: 'e', status: 'cancelled', start_at: 2 }]);
      const v = R.mockView({ t: 500, n: 40 });
      const lb = R.leaderboardRows(v, 'B');
      console.log(JSON.stringify({
        full: [...plan.full], inst: plan.instanced.length, tags: [...plan.tags],
        keep: [...keep.full], cells, b: Object.fromEntries(Object.entries(b).map(([k, l]) => [k, l.map(e => e.id)])),
        lb: lb.map(r => [r.category, r.cat_pos]), all: R.leaderboardRows(v).map(r => r.pos).slice(0, 5),
        esc: R.esc('<img src=x onerror="a">&'), colors: [R.safeColor('#A1b2C3'), R.safeColor('red;x:y'), R.safeColor(null, '#000000')],
        clock: [R.fmtClock(5), R.fmtClock(65), R.fmtClock(3725), R.fmtClock(null)],
      }));""")
    assert len(out["full"]) == 24 and "r140" in out["full"]                  # the followed rider always in detail
    assert out["inst"] == 150 - 24
    assert len(out["tags"]) == 13 and "r140" in out["tags"]                 # nearest 12 + followed (me is too far: > 150)
    assert "r27" in out["keep"] and "r100" not in out["keep"]
    assert out["cells"] == ["1:02:05", "+1:15", "12.3 km", "1:01", "start +1:30", "DNF", "DNS"]
    assert out["b"] == {"upcoming": ["b", "a"], "live": ["c"], "finished": ["e", "d"]}
    assert out["lb"] == [["B", i + 1] for i in range(10)]
    assert out["all"] == [1, 2, 3, 4, 5]
    assert "<" not in out["esc"] and '"' not in out["esc"]
    assert out["colors"] == ["#A1b2C3", "#888888", "#000000"]
    assert out["clock"] == ["0:05", "1:05", "1:02:05", "--"]


def test_race_elements_exist_in_the_page():
    """Every element race.js (and app.js's race hooks) look up is in index.html or made by race.js."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    page_ids = set(re.findall(r'id="([\w-]+)"', html))
    js = (WEB / "race.js").read_text(encoding="utf-8")
    made = set(re.findall(r'id="([\w-]+)"', js))
    used = set(re.findall(r"\$\('#([\w-]+)", js))
    missing = used - page_ids - made
    assert not missing, missing
    for needed in ("tab-events", "race-events", "race-create", "race-new", "race-panel", "race-wait", "race-pick",
                   "race-leave", "race-spec", "race-count", "race-server"):
        assert needed in page_ids, needed
    assert 'data-tab="events"' in html
    assert "import { initRace } from './race.js'" in (WEB / "app.js").read_text(encoding="utf-8")


def test_race_js_served(tmp_path, monkeypatch):
    import simbici.server as server
    from aiohttp.test_utils import TestClient, TestServer
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            r = await c.get("/static/race.js")
            assert r.status == 200 and "javascript" in r.headers.get("Content-Type", "")
            assert "export function initRace" in await r.text()
        finally:
            await c.close()
    asyncio.run(go())
