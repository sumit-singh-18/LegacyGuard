# The project's own vitest and jest tests (M5 Tier 1): results (2026-12-23)

> **Correction (2026-12-30): in a session it is 84 of 88, not 88 of 88** (ufo 12 of 15, tinycolor 72 of 73; still none extra). The tool that made the
> numbers below chose the test files itself, without the names of the changed functions and also for files in which no function had changed. The edit hook
> does neither: when an edit only removes an exported function or a method, it finds no changed function and runs no test. The four missed tests are
> of that kind (ufo 3c4b43d, tinycolor 5961a65). The hook does say that the function is gone and that nothing is known about that part of the edit. Measured again with the
> hook's own selection, and separately through the real hooks on all 19 commits. What follows is the report as first written.

**On 19 real commits of two TypeScript projects, the guard reported the 88 tests that a plain vitest run says break, and
no others. An edit that only adds a comment gave no report on any of them.**

Method (`tools/ts_tests_replay.py`): take the newest commits that change both source and tests, keep the commit as the
baseline, and put its source files back to the parent (the bug returns). Truth is a plain run of the whole suite on both
trees, outside the guard.

| Project | commits run | with broken tests | broken tests (plain run) | reported | extra | false alarms on a comment edit | longest check |
|---|---|---|---|---|---|---|---|
| ufo (vitest 4.1.12) | 10 | 7 | 15 | 15 | 0 | 0 | 3.2 s |
| tinycolor (vitest 5.0.5) | 9 | 8 | 73 | 73 | 0 | 0 | 3.2 s |

One tinycolor commit was not run: it used jest, which that clone does not have.

## What this does and does not show

- It shows that running the tests inside the guard (a private copy, no network, a read-only project) gives the tool's own answer.
- It is **not** a detection rate: the tests used here are the ones written with the fix. In a session the tests are the old ones.
- Both projects were used for earlier M5 work, so this is not held-out evidence. The code was not tuned on these runs, except that
  selection found no test at all on ufo before re-exports were followed.
- **jest was run on a small fixture only** (30.5.2), not on a real project. No monorepo was run; the workspace rule has a fixture test.

## Bugs found on the way, all older than this work

- Test selection did not follow `export * from`, `require()` or bare imports, so projects whose tests import an index file got no
  test run, `node:test` projects included.
- The same break made again after a fix stayed "resolved": no message and no Stop block (behaviour differences, slowdowns and tests).
- A failing test stayed open after the edit was undone when no changed function was left.
- An edit elsewhere in the file repeated a test failure already reported.
- Only the first two failing tests were shown, without saying there were more.
- `os_sandbox: off` as the README writes it was ignored (YAML reads `off` as False); the same for `cwd_mode` and `harness.request`.
