"""A ride started straight after picking its route waits for the ground under its first stretch
(world.js groundReady, app.js groundUnderStart), so it doesn't begin on blank ground."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "simbici" / "web"


def test_ride_waits_for_the_ground_then_starts():
    app = (WEB / "app.js").read_text(encoding="utf-8")
    start = app[app.index("async function startRide() {"):]
    start = start[:start.index("\n}\n")]
    # it waits before the server is told to start, and gives up if another route was picked
    assert start.index("await groundUnderStart()") < start.index("cmd: 'start_route'")
    assert "GROUND_WAIT_MS = 15000" in app
    for lang in ("en", "es"):
        s = json.loads((WEB / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        assert s["ride"]["loading_ground"]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_ground_ready_needs_every_near_tile_under_the_first_300_m(tmp_path):
    src = (WEB / "world.js").read_text(encoding="utf-8")
    m = re.search(r"\n  groundReady\(ahead = 300\) \{\n(.*?)\n  \}\n", src, re.S)
    assert m, "groundReady not found"
    (tmp_path / "t.mjs").write_text("""
import assert from 'node:assert/strict';
const NEAR_Z = 14;
const groundReady = function (ahead = 300) {\n""" + m.group(1) + """\n};
// a straight road east from x = 0, 1 km long; tiles 200 m wide
const geo = { length: 1000, at: (d) => ({ x: d, z: 0 }) };
const origin = { tileAt: (x, z) => [Math.floor(x / 200), 0] };
const w = (keys) => ({ geo, origin, renderer: {}, near: new Map(keys.map((k) => [k, { mesh: {} }])) });
assert.equal(groundReady.call(w(['0,0', '1,0'])), true);              // 0..300 m: tiles 0 and 1
assert.equal(groundReady.call(w(['0,0'])), false);                    // 200..300 m still blank
assert.equal(groundReady.call({ ...w(['0,0', '1,0']), near: new Map([['0,0', { mesh: {} }], ['1,0', {}]]) }), false);  // asked, not in yet
assert.equal(groundReady.call({ ...w([]), renderer: null }), true);    // no WebGL: nothing to wait for
assert.equal(groundReady.call({ ...w([]), geo: null }), true);         // no route
assert.equal(groundReady.call({ ...w(['0,0']), geo: { length: 120, at: geo.at } }), true);   // a short route
console.log('ok');
""", encoding="utf-8")
    r = subprocess.run([shutil.which("node"), str(tmp_path / "t.mjs")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr
