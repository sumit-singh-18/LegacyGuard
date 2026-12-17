# Live replay on fresh bugs: pre-registration (2026-12-17)

**49 bugs from 26 projects.** Denominator 49.

**Committed before any LegacyGuard run on these bugs.** Live replay (`runner/live.py`, `runner/lg_live.py`) was built after reading the
first mined set, so any number on that set is not clean. This set is new: other projects, none used to validate the guard before.

## How the bugs were chosen: by script only

1. Claude named the projects (pure Python, not used before) without looking at their recent commits.
2. `tools/mine_fixes.py`'s rules, commits from 2026-07-01 on, newest first, at most 6 candidates per project: the message says it fixes
   something, a test file gains lines, one or two source files change by at most 40 lines, one parent.
3. `tools/mined_fresh.py` takes the first **two** per project that are confirmed: tests pass on the fix, at least one of them fails with the
   bug's files put back, and the bug changes a function that exists before and after. Nobody read a diff to keep or drop a row.

So rows the guard can hardly handle are in (file system, network, async code), and rows are not checked for being good bugs. The manifest is
`tools/validation/mined2.yaml`; what was tried and why a candidate fell out is in [the log](2026-12-17-live-replay-fresh-log.txt).

## The runs (one each, fixed now)

Without the fix's own tests, no harness, no model. In `tools/validate.py`, `--fix-tests without`:

1. **Main number:** the guard as committed with this file.
2. **Ablation:** the same guard with live replay off (`LG_VALIDATE_LIVE=off`).
3. **False alarms:** `tools/live_noise.py` on the same projects, 6 random functions each (seed 1), each edited without changing what it
   does. Every "different" or "broken" on an edited function is a false alarm.

## Scoring

- **found:** "detected": a difference in one of the bug's files on a real receiver. Every found row is also read, and those whose shown
  example is not about the bug are counted apart.
- **missed:** compared and called unchanged. Reported with the strength the guard gave it.
- **unchecked:** nothing compared, or only on a placeholder `self`.
- A set-up error of the driver counts as not found; it may be re-run once if the cause is the driver, and the write-up says so.
- The set is spent after this. No threshold.
- **Set-up repair before any guard run:** the first pass of the script found 26 bugs only, because `pytest-asyncio` in the shared test
  environment stopped every project that turns warnings into errors. It was removed, missing common packages were added, and the whole
  script was run again from the start.

## Hashes (sha256, first 16 hex)

| File | Hash |
|---|---|
| `tools/validation/mined2.yaml` | 9d89291bb37b6bfb |
| `tools/validate.py` | 1de1aaee926c15c7 |
| `tools/live_noise.py` | 997fd522f4518256 |
| `tools/mined_fresh.py` | bdef62fd5cb8b585 |
| `legacyguard/runner/live.py` | 5b185cb4ff82d92c |
| `legacyguard/runner/lg_live.py` | ea747208739456ec |
