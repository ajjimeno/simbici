"""The START and FINISH arches go square across a straight stretch of road (world.js archSpot),
not across a turn: Mt Donna Buang's route begins with a 15 m spur and turns back."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "simbici" / "web"


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_arch_spot_skips_a_spur_and_a_bend(tmp_path):
    src = (WEB / "world.js").read_text(encoding="utf-8")
    m = re.search(r"\nexport function archSpot\(.*?\n\}\n", src, re.S)
    assert m, "archSpot not found"
    (tmp_path / "t.mjs").write_text(m.group(0) + """
import assert from 'node:assert/strict';
// a polyline's point at distance d
const along = (pts) => { const seg = []; let L = 0;
  for (let i = 1; i < pts.length; i++) { const l = Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]); seg.push([L, l, pts[i - 1], pts[i]]); L += l; }
  return { L, at: (d) => { for (const [s, l, a, b] of seg) if (d <= s + l || seg[seg.length - 1][0] === s) { const t = Math.min(1, Math.max(0, (d - s) / l));
    return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]; } } }; };
// x east, z: west 14.5 m, then back east 400 m (Mt Donna Buang's start)
const spur = along([[0, 0], [-14.5, 0], [400, 0]]);
const s = archSpot(spur.at, spur.L, 15, 1);
assert.ok(s.d >= 14.5 + 8, `past the turn: ${s.d}`);
assert.ok(Math.abs(s.heading - Math.PI / 2) < 0.01, `square across the road east: ${s.heading}`);
// a straight road: the arch stays at 15 m
const straight = along([[0, 0], [0, 500]]);
assert.equal(archSpot(straight.at, straight.L, 15, 1).d, 15);
assert.ok(Math.abs(archSpot(straight.at, straight.L, 15, 1).heading) < 1e-9);
// the finish, back from the end, past a last-minute bend: on the straight before it
const bend = along([[0, 0], [0, 300], [12, 300]]);    // 15 m from the end: 3 m before a bend
const f = archSpot(bend.at, bend.L, bend.L - 15, -1);
assert.ok(f.d <= 300 - 8 && Math.abs(f.heading) < 0.01, JSON.stringify(f));
// all bends (a hairpin road shorter than the search): the straightest point, still a number
const zig = along([[0, 0], [10, 10], [0, 20], [10, 30], [0, 40]]);
const z = archSpot(zig.at, zig.L, 15, 1);
assert.ok(Number.isFinite(z.d) && Number.isFinite(z.heading));
// a route shorter than 16 m
const tiny = along([[0, 0], [0, 10]]);
assert.ok(Number.isFinite(archSpot(tiny.at, tiny.L, 10, -1).heading));
console.log('ok');
""", encoding="utf-8")
    r = subprocess.run([shutil.which("node"), str(tmp_path / "t.mjs")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr
