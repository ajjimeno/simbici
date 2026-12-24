"""The 3D road sits on the elevation model (route.ground_along, world.js roadOnGround): the
ridden profile is smoothed over hundreds of metres, which lifted Mt Hamilton's start 7 m over
its valley."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici.route import ground_along

WEB = Path(__file__).resolve().parents[1] / "simbici" / "web"


def route(n=10):
    return {"id": "r", "points": [[37.0 + i * 1e-4, -122.0, 100.0, i * 10.0] for i in range(n)]}


def test_ground_along_samples_each_point_with_a_short_median():
    hs = [100, 100, 130, 100, 101, 102, 103, 104, 105, 106]       # one spike: the median takes it out
    g = ground_along(route(), lambda la, lo: list(hs))
    assert len(g) == 10 and g[2] == 100 and g[8] == 105


def test_ground_along_gives_up_when_the_model_is_missing():
    assert ground_along(route(), lambda la, lo: None) is None
    assert ground_along(route(), lambda la, lo: [None] * 10) is None
    def boom(la, lo):
        raise OSError("offline")
    assert ground_along(route(), boom) is None
    g = ground_along(route(20), lambda la, lo: [100.0] * 19 + [None])   # a point unknown: None
    assert g[-1] is None and g[0] == 100


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_road_on_ground_follows_the_model_but_not_under_bridges(tmp_path):
    src = (WEB / "world.js").read_text(encoding="utf-8")
    m = re.search(r"\nexport function roadOnGround\(.*?\n\}\n", src, re.S)
    assert m, "roadOnGround not found"
    (tmp_path / "t.mjs").write_text(m.group(0) + """
import assert from 'node:assert/strict';
const n = 101, d = Float64Array.from({ length: n }, (_, i) => i * 10);
// the ride's profile 7 m over a flat valley floor at 123 m
const ride = new Float64Array(n).fill(130), ground = new Array(n).fill(123);
let y = roadOnGround(ride, ground, d);
assert.ok(y.every((v) => Math.abs(v - 123) < 1e-6), 'on the ground');
// noise in the model is smoothed (no 1 m steps point to point)
const noisy = ground.map((g, i) => g + (i % 2 ? 1 : -1));
y = roadOnGround(ride, noisy, d);
for (let i = 1; i < n; i++) assert.ok(Math.abs(y[i] - y[i - 1]) < 0.3, `smooth at ${i}`);
// a bridge 400-500 m over a valley 30 m deep: the road stays at its height across it
const valley = ground.map((g, i) => (d[i] >= 380 && d[i] <= 520 ? g - 30 : g));
y = roadOnGround(ride, valley, d, [[400, 500]]);
for (let i = 0; i < n; i++) if (d[i] >= 400 && d[i] <= 500) assert.ok(Math.abs(y[i] - 123) < 0.01, `deck at ${d[i]}: ${y[i]}`);
// unknown ground: carried across; none at all: the ride's own
const holes = ground.map((g, i) => (i > 40 && i < 60 ? null : g));
y = roadOnGround(ride, holes, d);
assert.ok(Math.abs(y[50] - 123) < 1e-6);
y = roadOnGround(ride, new Array(n).fill(null), d);
assert.ok(y.every((v) => v === 130));
// the gradient the rider feels isn't changed by a constant offset
const climb = Float64Array.from(d, (x) => 100 + x * 0.05), under = Array.from(d, (x) => 95 + x * 0.05);
y = roadOnGround(climb, under, d);
assert.ok(Math.abs((y[80] - y[20]) - (climb[80] - climb[20])) < 1e-6);
console.log('ok');
""", encoding="utf-8")
    r = subprocess.run([shutil.which("node"), str(tmp_path / "t.mjs")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr
