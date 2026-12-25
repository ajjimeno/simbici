"""Every custom uniform a world.js shader declares is also given a value in the same
onBeforeCompile (an undeclared value reads as 0: the near ground was snowed in on every route
when the snow line's value went missing)."""
import re
from pathlib import Path

WORLD = Path(__file__).resolve().parent.parent / "simbici" / "web" / "world.js"
# uniforms three.js itself provides
BUILTIN = {"map", "diffuse", "opacity", "emissive", "roughness", "metalness"}


def _hooks(src: str):
    """The bodies of the onBeforeCompile hooks: from one `onBeforeCompile` to the next `};` at its indent."""
    for m in re.finditer(r"\n(\s*)\S*onBeforeCompile = \((\w+)\) => \{", src):
        indent, name = m.group(1), m.group(2)
        end = src.find("\n" + indent + "};", m.end())
        yield name, src[m.end():end]


def test_every_declared_uniform_is_given_a_value():
    src = WORLD.read_text(encoding="utf-8")
    hooks = list(_hooks(src))
    assert len(hooks) >= 8
    missing = []
    for name, body in hooks:
        for u in set(re.findall(r"uniform (?:float|vec[234]|sampler2D|mat[34]) (\w+);", body)) - BUILTIN:
            if not re.search(rf"\b{name}\.uniforms\.{u}\s*=", body):
                missing.append((u, body[:80].strip()))
    assert not missing, missing
