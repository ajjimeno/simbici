"""Changelog fragments: check them, and compile them into CHANGELOG.md at release time.

Every change that riders or operators would notice adds one small file to ``changes/``, named
after the branch (``changes/<branch>.md``), so parallel pull requests never conflict:

    ---
    type: added
    ---
    - ERG eases the target when your cadence drops, then ramps back once you spin up.

``type`` is one of: added, changed, fixed, security, removed, deprecated. The body is one or
more "- " bullet lines written for riders (what changed for them, not how).

Changes nobody would notice (tests only, refactors, CI) add ``changes/<branch>.skip`` instead,
containing one line saying why.

CHANGELOG.md's "Unreleased" section is the fragments compiled, kept up to date by every pull
request that adds one (the tests fail when it is behind):

    python scripts/changelog.py check            # validate fragments; on a branch, require one
    python scripts/changelog.py unreleased       # rewrite the Unreleased section from the fragments
    python scripts/changelog.py release 0.3.0    # move fragments into CHANGELOG.md, bump version
"""
from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGES = ROOT / "changes"
CHANGELOG = ROOT / "CHANGELOG.md"
TYPES = ["security", "added", "changed", "fixed", "deprecated", "removed"]
HEADINGS = {t: t.capitalize() for t in TYPES}
# Paths whose changes need a fragment (anything shipped to riders or operators).
NEEDS_FRAGMENT = ("simbici/", "pyproject.toml", "run-", "LICENSE")
FRONT = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)


def parse(path: Path) -> tuple[str, list[str]]:
    """Return (type, bullets) for a fragment, raising ValueError with a clear message."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n").strip() + "\n"
    m = FRONT.match(text)
    if not m:
        raise ValueError(f"{path.name}: must start with a '---' block holding 'type: ...'")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    kind = meta.get("type", "")
    if kind not in TYPES:
        raise ValueError(f"{path.name}: type must be one of {', '.join(TYPES)} (got {kind!r})")
    bullets, cur = [], None
    for line in m.group(2).splitlines():
        if line.startswith("- "):
            cur = line[2:].strip()
            bullets.append(cur)
        elif line.strip() and cur is not None and line.startswith("  "):
            bullets[-1] += " " + line.strip()
        elif line.strip():
            raise ValueError(f"{path.name}: every entry is a '- ' bullet (got {line.strip()[:40]!r})")
    if not bullets or any(len(b) < 10 for b in bullets):
        raise ValueError(f"{path.name}: needs at least one bullet of a full sentence")
    return kind, bullets


def fragments() -> list[Path]:
    return sorted(p for p in CHANGES.glob("*.md") if p.name != "README.md") if CHANGES.is_dir() else []


def skips() -> list[Path]:
    return sorted(CHANGES.glob("*.skip")) if CHANGES.is_dir() else []


def validate() -> list[str]:
    errors = []
    for p in fragments():
        try:
            parse(p)
        except ValueError as e:
            errors.append(str(e))
    for p in skips():
        if len(p.read_text(encoding="utf-8").strip()) < 5:
            errors.append(f"{p.name}: say in one line why this change needs no changelog entry")
    return errors


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True, encoding="utf-8").stdout
    except (OSError, subprocess.CalledProcessError):
        return None


def branch_needs_fragment(base: str = "origin/main") -> str | None:
    """On a branch that changes shipped files, return an error if it adds no fragment.

    Returns None when fine, or when this can't be judged (not a git checkout, on main,
    no merge base)."""
    branch = (_git("rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    if not branch or branch in ("main", "HEAD"):
        return None
    if _git("rev-parse", "--verify", "--quiet", base) is None:
        return None
    committed = _git("diff", "--name-only", f"{base}...HEAD") or ""
    working = _git("diff", "--name-only", "HEAD") or ""
    untracked = _git("ls-files", "--others", "--exclude-standard") or ""
    changed = {l for l in (committed + working + untracked).splitlines() if l}
    shipped = [f for f in changed if f.startswith(NEEDS_FRAGMENT)]
    added = [f for f in changed if f.startswith("changes/") and f.endswith((".md", ".skip"))
             and not f.endswith("README.md") and (ROOT / f).exists()]
    if shipped and not added:
        return (f"branch {branch!r} changes {len(shipped)} shipped file(s) (e.g. {shipped[0]}) "
                f"but adds no changelog fragment: add changes/{branch}.md "
                f"(or changes/{branch}.skip with a reason). See changes/README.md.")
    return None


def render(version: str, date: str, entries: dict[str, list[str]]) -> str:
    out = [f"## [{version}] - {date}", ""]
    for t in TYPES:
        if entries.get(t):
            out.append(f"### {HEADINGS[t]}")
            out.extend(f"- {b}" for b in entries[t])
            out.append("")
    return "\n".join(out)


UNRELEASED = "## [Unreleased]"


def entries_now() -> dict[str, list[str]]:
    entries: dict[str, list[str]] = {}
    for p in fragments():
        kind, bullets = parse(p)
        entries.setdefault(kind, []).extend(bullets)
    return entries


def with_unreleased(text: str, entries: dict[str, list[str]]) -> str:
    """CHANGELOG.md's text with its Unreleased section (just above the newest release) made
    from ``entries``; none when there are none."""
    i = text.find("\n" + UNRELEASED)
    if i >= 0:                                    # take the old one out
        j = text.find("\n## [", i + 1)
        text = text[: i + 1] + (text[j + 1:] if j >= 0 else "")
        text = text.rstrip("\n") + "\n" if j < 0 else text
    if not entries:
        return text
    section = render("Unreleased", "", entries).replace("## [Unreleased] - ", UNRELEASED, 1)
    i = text.find("\n## [")
    return (text.rstrip("\n") + "\n\n" + section) if i < 0 else text[: i + 1] + section + "\n" + text[i + 1:]


def unreleased() -> None:
    errors = validate()
    if errors:
        sys.exit("\n".join(errors))
    text = CHANGELOG.read_text(encoding="utf-8")
    new = with_unreleased(text, entries_now())
    if new != text:
        CHANGELOG.write_text(new, encoding="utf-8")
    print(f"CHANGELOG.md: Unreleased has {len(fragments())} fragment(s)")


def release(version: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit("version must look like 1.2.3")
    errors = validate()
    if errors:
        sys.exit("\n".join(errors))
    entries: dict[str, list[str]] = {}
    for p in fragments():
        kind, bullets = parse(p)
        entries.setdefault(kind, []).extend(bullets)
    if not entries:
        sys.exit("no changelog fragments to release")
    section = render(version, dt.date.today().isoformat(), entries)
    text = with_unreleased(CHANGELOG.read_text(encoding="utf-8"), {})   # the release takes its place
    marker = "\n## ["
    i = text.find(marker)
    text = (text + "\n" + section) if i < 0 else text[: i + 1] + section + "\n" + text[i + 1:]
    CHANGELOG.write_text(text, encoding="utf-8")
    for p in fragments() + skips():
        p.unlink()
    for f, pat in ((ROOT / "pyproject.toml", r'(?m)^version = "[^"]+"'),
                   (ROOT / "simbici" / "__init__.py", r'(?m)^__version__ = "[^"]+"')):
        s = f.read_text(encoding="utf-8")
        repl = f'version = "{version}"' if f.name == "pyproject.toml" else f'__version__ = "{version}"'
        f.write_text(re.sub(pat, repl, s, count=1), encoding="utf-8")
    print(f"CHANGELOG.md: added {version}; version bumped. Commit, then tag v{version}.")


def main(argv: list[str]) -> int:
    if len(argv) >= 1 and argv[0] == "check":
        problems = validate()
        need = branch_needs_fragment()
        if need:
            problems.append(need)
        for p in problems:
            print(p)
        if not problems:
            print(f"changelog: {len(fragments())} fragment(s), {len(skips())} skip(s), all fine")
        return 1 if problems else 0
    if argv == ["unreleased"]:
        unreleased()
        return 0
    if len(argv) == 2 and argv[0] == "release":
        release(argv[1])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
