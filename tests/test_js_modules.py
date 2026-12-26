"""Node tests of the web client's pure modules that no other test file runs (tests/js/*.test.mjs):
every one not named in another test runs here, so a new one is never left out of CI."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "tests" / "js"
OTHERS = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests").glob("test_*.py") if p.name != Path(__file__).name)
UNWIRED = sorted(p.name for p in JS.glob("*.test.mjs") if not re.search(re.escape(p.name), OTHERS))


def test_the_known_ones_are_here():
    assert {"cars.test.mjs", "traffic.test.mjs", "people.test.mjs", "ride-part.test.mjs"} <= set(UNWIRED)


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("name", UNWIRED)
def test_js_module_under_node(name):
    r = subprocess.run(["node", str(JS / name)], capture_output=True, text=True, timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
