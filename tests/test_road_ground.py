"""The ground beside the road comes up to it (world.js fillRoad): roads and pavements stood on
walls of their own edges where the elevation model was lower (Mt Hamilton's start, Rockridge)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from simbici import osm

WEB = Path(__file__).resolve().parents[1] / "simbici" / "web"


def test_osm_crossings_within_the_gap_are_one():
    assert osm.CROSSING_GAP >= 12


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_fill_road_raises_low_ground_by_the_road_only(tmp_path):
    src = (WEB / "world.js").read_text(encoding="utf-8")
    m = re.search(r"\nconst FILL_MAX = .*?\nfunction fillRoad\(.*?\n\}\n", src, re.S)
    assert m, "fillRoad not found"
    (tmp_path / "t.mjs").write_text(m.group(0) + """
import assert from 'node:assert/strict';
// a 100 m tile, 20 segments (5 m cells); ground at 0; a road along x = 50 at y = 2 (half 3 m)
const segs = 20, n = segs + 1, b = { x0: 0, x1: 100, z0: 0, z1: 100 };
const flat = (y0) => { const p = new Float32Array(n * n * 3); for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) { const k = (j * n + i) * 3; p[k] = i * 5; p[k + 1] = y0; p[k + 2] = j * 5; } return p; };
const at = (p, x, z) => p[(Math.round(z / 5) * n + Math.round(x / 5)) * 3 + 1];
const road = (y, extra = {}) => ({ n: 2, x: [50, 50], z: [-20, 120], y: [y, y], half: [3, 3], bridge: [0, 0], tunnel: [0, 0], ...extra });
let p = flat(0);
fillRoad(p, b, segs, road(2));
assert.ok(at(p, 50, 50) > 1.2 && at(p, 45, 50) > 1.2, `beside the road: ${at(p, 45, 50)}`);   // up to the bed (2 - 0.45)
assert.ok(at(p, 50, 50) <= 2 - 0.45 + 1e-3, 'never over the road bed');
assert.equal(at(p, 20, 50), 0, 'away from the road: as it was');
// a road high over the ground (an embankment or viaduct in the elevation model): left alone
p = flat(0); fillRoad(p, b, segs, road(6));
assert.equal(at(p, 45, 50), 0);
// a bridge: the valley stays open
p = flat(0); fillRoad(p, b, segs, road(2, { bridge: [1, 1] }));
assert.equal(at(p, 45, 50), 0);
// ground already above the road: not lowered here (clearRoad does that)
p = flat(5); fillRoad(p, b, segs, road(2));
assert.equal(at(p, 45, 50), 5);
// a pavement 4 m wide on the left: the ground up to its outer edge comes to the paving
p = flat(0); fillRoad(p, b, segs, road(2, { pave: { left: [4, 4], right: [0, 0] } }));
const nxLeft = -1;  // the road runs +z: its left (pavementGeometry's, -dz) is -x
assert.ok(at(p, 50 + nxLeft * 10, 50) > 1.5 && at(p, 60, 50) === 0, `out to the pavement's edge: ${at(p, 40, 50)}`);
console.log('ok');
""", encoding="utf-8")
    r = subprocess.run([shutil.which("node"), str(tmp_path / "t.mjs")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr
