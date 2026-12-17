# Deeper variations on fresh bugs: pre-registration (2026-12-17)

**46 bugs from 25 projects.** Denominator 46.

**Committed with the guard code before any LegacyGuard run on these bugs.** The changes measured here (errors the old code raises on
purpose, blind passes made untested, deeper variation of properties, nested values and attributes, regex matches rewritten, own
conditions of changed statements, spare calls) were made after reading the misses of the second mined set, so numbers on that set are
not clean. This set is new: other projects, none used to validate the guard before, named without looking at their commits.

## How the bugs were chosen: by script only

Same rules as the second mined set ([its pre-registration](2026-12-17-live-replay-preregistration.md)): `tools/mine_fixes.py` on 40
named projects, commits from 2026-07-01 on, at most 6 candidates per project; `tools/mined_fresh.py ... mined3` keeps the first two per
project that are confirmed (tests pass on the fix, at least one fails with the bug's files put back, a function that exists before and
after changed). Nobody read a diff to keep or drop a row. What was tried and why a candidate fell out:
[the log](2026-12-17-deeper-variations-fresh-log.txt).

**Lost projects, no repair:** filelock, tablib, graphql-core and omegaconf (and one authlib and one fsspec candidate) fell out with
"0 pass on the fix": their tests could not run in the shared test environment. The environment was not repaired and the script was run
once; these projects are simply not in the set.

## The runs (one each, fixed now)

Without the fix's own tests, no harness, no model, `tools/validate.py --fix-tests without`:

1. **Main number:** the guard as committed with this file.
2. **Comparison:** the previous guard (164d22d) on the same manifest, with its `set` written as `mined2` (that guard's
   `validate.py` has no `mined3`; nothing else changes).
3. **False alarms:** `tools/live_noise.py` on the same projects, 6 random functions each (seed 1), each edited without changing what
   it does. Every "different" or "broken" on an edited function is a false alarm.

## Scoring

As for the second mined set: **found** = "detected" (a difference in one of the bug's files on a real receiver; every found row is read,
and rows whose shown example is not about the bug are counted apart); **missed** = compared and called unchanged, with its strength;
**unchecked** = nothing compared, or only on a placeholder `self`. A driver set-up error counts as not found; it may be re-run once if
the cause is the driver, and the write-up says so. The set is spent after this. No threshold.

## False alarms measured before freezing (on the second mined set's projects, not this set)

`tools/live_noise.py` on the final code: seed 1, 0 of 152 edited functions; seed 2, 1 of 149 (a function that returns its own source
line, a documented limit). Full test suite: 1231 passed, 11 skipped.

## Hashes (sha256, first 16 hex)

| File | Hash |
|---|---|
| `tools/validation/mined3.yaml` | 97edd53593efc117 |
| `tools/validate.py` | 64c801e4e1e15cea |
| `tools/live_noise.py` | 997fd522f4518256 |
| `tools/mined_fresh.py` | f4381f9f63201f30 |
| `legacyguard/runner/live.py` | 92fca8aea8c082b2 |
| `legacyguard/runner/lg_live.py` | bd2120ca5b54c2b1 |
| `legacyguard/runner/diff.py` | 40072b1a0f3786d4 |
