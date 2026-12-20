"""Track mode's pure browser helpers (simbici/web/track-logic.js), run in node against the
server's velodrome (simbici/track/velodrome.py)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici.track.gearing import Gear
from simbici.track.velodrome import standard

WEB = Path(__file__).resolve().parent.parent / "simbici" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node not installed")


def run_node(tmp_path, script: str):
    shutil.copy(WEB / "track-logic.js", tmp_path / "track-logic.mjs")
    (tmp_path / "geo.json").write_text(json.dumps(standard().sample()), encoding="utf-8")
    (tmp_path / "t.mjs").write_text(
        "import * as T from './track-logic.mjs';\nimport { readFileSync } from 'node:fs';\n"
        "const geo = JSON.parse(readFileSync(new URL('./geo.json', import.meta.url)));\n" + script, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "t.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_browser_track_matches_the_server(tmp_path):
    v = standard()
    probes = [(0.0, 0.2), (30.0, 1.0), (60.0, 0.2), (75.0, 3.5), (120.0, -0.5), (200.0, 7.0), (249.9, 0.85)]
    out = run_node(tmp_path, f"""
      const tr = T.makeTrack(geo);
      let len = 0, prev = tr.at(0);
      for (let i = 1; i <= 5000; i++) {{ const p = tr.at(i * tr.L / 5000); len += Math.hypot(p.x - prev.x, p.y - prev.y); prev = p; }}
      const probes = {json.dumps(probes)};
      console.log(JSON.stringify({{ len, L: tr.L, surf: probes.map(([s, y]) => tr.surface(s, y)),
        bank: [0, 30, 60, 125].map(s => tr.at(s).bank),
        lean: [tr.lean(10, 0), tr.lean(75, 16.7), tr.lean(75, 0)],
        wrap: [T.trackS(240, 20), T.trackS(10, -30), T.trackS(0, 500)],
        three: T.toThree(1, 2, 3), cad: T.gearCadence(60 / 3.6, 60, 14),
        gi: (() => {{ const g = T.gearInfo(64, 14); return [g.development, g.inches, g.kmhAt(120)]; }})() }}));""")
    assert out["L"] == 250 and out["len"] == pytest.approx(250.0, abs=0.05)
    for (s, y), got in zip(probes, out["surf"]):
        assert got == pytest.approx(list(v.surface(s, y)), abs=0.05)
    assert out["bank"] == pytest.approx([v.bank(s) for s in (0, 30, 60, 125)], abs=0.2)
    # standing still on the straight: upright-ish (within the banking's band); fast in the
    # bend: leaning in about as much as the banking
    lean_still, lean_fast, lean_slow = out["lean"]
    assert lean_fast == pytest.approx(v.lean(75, 16.7, 0.0), abs=1.0) and lean_fast > lean_slow
    assert out["wrap"] == pytest.approx([10, 230, 0])
    assert out["three"] == [1, 3, -2]
    assert out["cad"] == pytest.approx(Gear(60, 14).cadence(60 / 3.6))
    g = Gear(64, 14).info()
    assert out["gi"][0] == pytest.approx(g["development_m"], abs=0.01)
    assert out["gi"][1] == pytest.approx(g["inches"], abs=0.1)
    assert out["gi"][2] == pytest.approx(Gear(64, 14).speed(120) * 3.6)


def test_race_times_cues_and_following(tmp_path):
    out = run_node(tmp_path, """
      const st = {};
      const seq = [];
      // the server says 100 m, then 104 m a quarter second later; 60 fps in between at 16 m/s
      T.follow(st, 100, 16, 0.016);
      for (let i = 0; i < 15; i++) seq.push(T.follow(st, 100, 16, 1 / 60));
      for (let i = 0; i < 15; i++) seq.push(T.follow(st, 104, 16, 1 / 60));
      const jump = T.follow(st, 400, 16, 1 / 60);
      const tr = T.makeTrack(geo), M = T.mapPoints(tr, 220, 120, 10);
      const inside = M.pts.every(([x, y]) => x >= 9.9 && x <= 210.1 && y >= 9.9 && y <= 110.1);
      console.log(JSON.stringify({
        times: [T.fmtRaceTime(9.8764), T.fmtRaceTime(62.3451), T.fmtRaceTime(3723.44), T.fmtRaceTime(-1.5, 2), T.fmtRaceTime(null), T.fmtRaceTime(59.9996)],
        deltas: [T.fmtDelta(0.321), T.fmtDelta(-0.1), T.fmtDelta(0.001), T.fmtDelta(null)],
        laps: [T.lapText({ lap: 3, laps: 16 }), T.lapText({ lap: 18, laps: 16 }), T.lapText({ lap: 7, laps: null })],
        cues: [T.cueOf({ kind: 'sprint' }), T.cueOf({ kind: 'derny_up', label: 'Hard', target_w: 300 }), T.cueOf({ kind: 'derny_down' }), T.cueOf({ kind: 'split' })],
        fresh: T.newCues([{ n: 1 }, { n: 2 }, { n: 3 }], 2).map(c => c.n),
        seq, jump, inside, ease: T.ease(0, 10, 2, 0.25) }));""")
    assert out["times"] == ["9.876", "1:02.345", "1:02:03.4", "−1.50", "--", "1:00.000"]
    assert out["deltas"] == ["+0.32", "−0.10", "±0.00", ""]
    assert out["laps"] == ["3/16", "16/16", "7"]
    assert out["cues"][0] == {"key": "track.cue.sprint", "big": True}
    assert out["cues"][1]["key"] == "track.cue.derny_up_step" and out["cues"][1]["params"] == {"label": "Hard", "watts": 300}
    assert out["cues"][2]["key"] == "track.cue.derny_down" and out["cues"][3] is None
    assert out["fresh"] == [3]
    seq = out["seq"]
    assert all(b > a for a, b in zip(seq, seq[1:]))         # always moving forward, smoothly
    assert seq[-1] == pytest.approx(104 + 16 * 0.25, abs=1.5)
    assert out["jump"] == 400 and out["inside"] and out["ease"] == 5


# ------------------------------------------------------------ name labels --
def run_labels(tmp_path, script: str):
    shutil.copy(WEB / "labels.js", tmp_path / "labels.mjs")
    (tmp_path / "l.mjs").write_text("import * as Lb from './labels.mjs';\n" + script, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "l.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_name_labels_are_clamped_faded_and_never_piled_up(tmp_path):
    """The road race's huge labels (riders right in front of the camera) and the bunch's
    overlapping ones: world.js placeLabels lays them out with labels.js."""
    out = run_labels(tmp_path, """
      const view = { width: 1280, height: 720, fov: 60 };
      const one = (dist, extra = {}) => Lb.layoutLabels([{ id: 'a', x: 640, y: 300, dist, front: true, ...extra }], view).get('a');
      const res = {
        near: one(2), close: one(6), mid: one(15), far: one(120), behind: one(20, { front: false }),
        offscreen: one(20, { x: -500 }),
        px: [3, 6, 10, 20, 40, 80, 200].map(d => one(d).px),
        natural: Lb.pxPerMetre(720, 60, 10) * Lb.LABEL.worldH,
        big: Lb.layoutLabels([{ id: 'a', x: 640, y: 300, dist: 8, front: true }], { ...view, scale: 1.5 }).get('a').px,
      };
      // a bunch: three riders' labels nearly on top of each other, one followed further back
      const pile = Lb.layoutLabels([
        { id: 'near', x: 600, y: 300, dist: 12, front: true },
        { id: 'next', x: 610, y: 304, dist: 14, front: true },
        { id: 'follow', x: 620, y: 302, dist: 30, front: true, prio: 0 },
        { id: 'apart', x: 900, y: 300, dist: 25, front: true, prio: 1 },
      ].map(x => ({ prio: 1, ...x })), view);
      res.pile = Object.fromEntries([...pile].map(([k, v]) => [k, v.show]));
      console.log(JSON.stringify(res));""")
    L = {"minPx": 12, "maxPx": 22, "near": 4, "fade": 9}
    # within a few metres of the camera: hidden; fading in up to 9 m; fully shown beyond
    assert not out["near"]["show"] and out["near"]["opacity"] == 0
    assert out["close"]["show"] and 0 < out["close"]["opacity"] < 1
    assert out["mid"]["opacity"] == 1 and out["far"]["show"]
    # the size on screen is clamped: near riders' labels shrink, far ones stay readable
    assert all(L["minPx"] - 1e-6 <= p <= L["maxPx"] + 1e-6 for p in out["px"])
    assert out["px"][0] == pytest.approx(L["maxPx"]) and out["px"][-1] == pytest.approx(L["minPx"])
    assert out["near"]["scale"] < 0.2                     # a 3 m label is drawn at a fraction of its size
    assert out["natural"] > L["minPx"]
    assert out["big"] == pytest.approx(L["maxPx"] * 1.5)     # the HUD's text size scales them
    # behind the camera or off screen: not drawn
    assert not out["behind"]["show"] and not out["offscreen"]["show"]
    # overlapping: the followed rider first, then the nearest; the others hidden
    assert out["pile"] == {"follow": True, "near": False, "next": False, "apart": True}


def test_race_panel_helpers(tmp_path):
    out = run_node(tmp_path, """
      const race = (o) => ({ kind: 'points', laps: 40, laps_to_go: 12, me: { slot: 3 }, next_line: null, ...o });
      const b = (o) => T.raceBanner(race(o));
      const rows = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(n => ({ place: n, id: 'b' + n, me: n === 10 }));
      console.log(JSON.stringify({
        sprintIn: b({ sprint_in: 4 }), sprintLap: b({ sprint_in: 1 }), finalSprint: b({ sprint_in: 1, final_sprint: true }),
        bellPts: b({ bell: true }), bellScratch: b({ kind: 'scratch', bell: true }),
        tempo: b({ kind: 'tempo', next_line: 'sprint' }), elim: b({ kind: 'elimination', next_line: 'elim' }),
        final: b({ kind: 'elimination', next_line: 'finish' }), laps: b({ kind: 'scratch' }),
        derny: b({ kind: 'keirin', derny: { mode: 'lead', pull_in_m: 312.4 } }),
        out: b({ kind: 'elimination', me: { out: true } }), done: b({ over: true }),
        rows: T.standingsRows(rows, 5).map(r => [r.place, !!r.gap]), all: T.standingsRows(rows.slice(0, 4), 5).length,
        lapsTxt: [T.lapsText(1), T.lapsText(-2), T.lapsText(0)],
        cues: ['points', 'out', 'lap_gained', 'relegated', 'derny_off', 'final'].map(k => T.cueOf({ kind: k, me: k !== 'out', name: 'Ana', points: 20, place: 1 })),
        races: T.RACES }));""")
    assert out["sprintIn"] == {"key": "track.race.banner.sprint_in", "params": {"n": 4, "count": 4}}
    assert out["sprintLap"]["key"] == "track.race.banner.sprint_lap" and out["sprintLap"]["sprint"]
    assert out["finalSprint"]["key"] == "track.race.banner.final_sprint"
    assert out["bellPts"]["key"] == "track.race.banner.bell_double" and out["bellPts"]["bell"]
    assert out["bellScratch"]["key"] == "track.race.banner.bell"
    assert out["tempo"]["key"] == "track.race.banner.tempo_point" and out["elim"]["key"] == "track.race.banner.elim"
    assert out["final"]["key"] == "track.race.banner.final"
    assert out["laps"] == {"key": "track.race.banner.laps", "params": {"n": 12, "count": 12}}
    assert out["derny"] == {"key": "track.race.banner.derny", "params": {"m": 312}}
    assert out["out"]["key"] == "track.race.banner.out" and out["done"]["key"] == "track.race.banner.done"
    assert out["rows"] == [[1, False], [2, False], [3, False], [4, False], [5, False], [10, True]]
    assert out["all"] == 4
    assert out["lapsTxt"] == ["+1", "−2", ""]
    assert [c["key"] for c in out["cues"]] == ["track.cue.points", "track.cue.out", "track.cue.lap_gained",
                                               "track.cue.relegated", "track.cue.derny_off", "track.cue.final"]
    assert out["cues"][1]["params"] == {"name": "Ana"} and out["cues"][2]["params"] == {"n": 20}
    assert out["races"] == ["scratch", "elimination", "tempo", "points", "keirin"]


def test_race_name_tags_are_laid_out_for_this_frames_camera():
    """world.js: the road race's name tags are sized and sorted after the camera has moved for
    the frame (with the last frame's camera, a camera that jumps showed them a frame at the
    wrong size, a near one filling the screen)."""
    src = (WEB / "world.js").read_text(encoding="utf-8")
    race = src[src.index("  frameRace(dt) {"):]
    race = race[:race.index("\n  }\n")]
    assert "placeLabels(" not in race and "this.raceTags = tags" in race
    frame = src[src.index("  frame() {"):]
    frame = frame[:frame.index("\n  }\n")]
    cam, lay = frame.index("this.updateCamera("), frame.index("placeLabels(this.camera, this.renderer, this.raceTags)")
    assert frame.index("this.frameRace(dt)") < cam < lay < frame.index("this.renderer.render(")
