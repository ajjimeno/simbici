# Changelog fragments

Every pull request that changes something riders or operators would notice adds one file here,
named after its branch: `changes/<branch>.md`. Separate files mean parallel pull requests never
conflict over CHANGELOG.md.

```markdown
---
type: added
---
- ERG eases the target when your cadence drops, then ramps back once you spin up.
- Settings → Trainer: choose the cadence threshold and ramp time.
```

**`type`:** use one of the following.
- `security`
- `added`
- `changed`
- `fixed`
- `deprecated`
- `removed`

If a change spans several types, add one file per type: `<branch>-fixed.md`, `<branch>-added.md`.

**The bullets:** write them for riders and operators.
- Say what changed for them, not how it was coded.
- Write full sentences.
- Don't mention file names.

**Changes nobody would notice:** for tests only, refactors and tooling, add
`changes/<branch>.skip` instead. It holds one line saying why.

**CHANGELOG.md:** after adding or changing a fragment, run `python scripts/changelog.py unreleased`
to bring the changelog's "Unreleased" section up to date, and commit it with the fragment. The
tests fail when that section doesn't match the fragments. If two pull requests both change it,
merge and run the command again.

**Checking:** `python -m pytest` runs the checker (tests/test_changelog.py). On a branch that
changes `simbici/`, `pyproject.toml`, the launch scripts or `LICENSE` without a fragment, the
checker fails. Run it by hand with `python scripts/changelog.py check`.

**Releasing:** `python scripts/changelog.py release 0.3.0` moves every fragment into
CHANGELOG.md under the new version, deletes the fragments and bumps the version. Commit that,
then tag `v0.3.0`.
