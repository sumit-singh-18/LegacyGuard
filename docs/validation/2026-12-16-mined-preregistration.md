# Mined Python set: pre-registration (2026-12-16)

**Committed before any LegacyGuard run on these bugs.** List and selection rules:
[2026-12-16-mined-set-proposal.md](2026-12-16-mined-set-proposal.md). The user left the go-ahead and the choices to Claude on 2026-12-16;
all 28 rows were cloned and checked, Babel's data included.

## The set: 27 bugs

`tools/mined_confirm.py` ran each fix's own test files on the fix, and on the fix with the bug's files put back (Python 3.12.16).
A bug counts when at least one test passes on the fix and fails with the bug. 27 of 28 do.

- **Dropped: row 15 (babel 19e8571f8).** Its new test passes with and without the fix here.
- Row 13 (tomlkit): `test_toml_tests.py` was left out, it needs a git submodule. Another test confirms the bug.
- Rows 26 and 27 (isort): 2 tests fail on both versions and are not counted.

The manifest is `tools/validation/mined.yaml`, set `mined` in `tools/validate.py`.

## Known before the run

- **Rows 22 and 23 (humanize) cannot be imported.** The package imports `_version.py`, which its build writes and git ignores. The
  baseline has no git-ignored files, so a real session on this project would hit the same wall. They stay in the set and count.
- **Row 14 (babel)** needs locale data that is git-ignored too. The module imports; calls that need the data will fail. It stays and counts.
- Nothing in the guard is changed for this before the run.

## The runs (one each, fixed now)

Both without the fix's own tests, on the guard as it is at the commit that adds this file:

1. **Main number:** `--fix-tests without --author scripted2`, the same setting as the M4b gate (harnesses written by a script, no model).
2. **No harness:** `--fix-tests without`, the guard alone.

```
tools/validate.py tools/validation/mined.yaml --fix-tests without --author scripted2 --workdir ~/lg-validation --out ~/lg-validation/out-mined-scripted2
tools/validate.py tools/validation/mined.yaml --fix-tests without --workdir ~/lg-validation --out ~/lg-validation/out-mined-plain
```

## Scoring

- **found:** `tools/validate.py` says "detected": a difference in one of the bug's files on a real receiver.
- **missed:** compared and called unchanged ("quiet"). Every miss is read and explained.
- **unchecked:** nothing compared, or only on a placeholder `self`.
- A harness or set-up error in the driver is reported as an error and counts as not found. If the cause is the driver and not
  the guard, the case may be re-run once, and the write-up says so.
- Denominator 27. No threshold: this set is never a gate, and it is reported apart from the held-out sets.
- Any guard change made after reading the results makes later numbers on this set not clean, and they will be labelled so.

## Hashes (sha256, first 16 hex)

| File | Hash |
|---|---|
| `tools/validation/mined.yaml` | 1f1081c9d21f9b46 |
| `tools/validate.py` | 722e0e71f6ee99ff |
| `tools/harness_author_v2.py` | fcdd9f452f6ca8e7 |
| `tools/mined_confirm.py` | fb8da76fefb43501 |
