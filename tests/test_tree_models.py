"""The leaf crowns of the trees (simbici/web/tree-models.js), under node."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_leaf_crowns_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/tree-models.test.mjs")], capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "leaf crowns build" in r.stdout
