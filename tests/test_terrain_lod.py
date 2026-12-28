"""The coarse terrain triangulation for distant near tiles (simbici/web/terrain-lod.js), under node."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_coarse_terrain_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/terrain-lod.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "coarse terrain closes" in r.stdout
