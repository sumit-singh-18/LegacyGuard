# The TypeScript check on a third held-out project: express-validator (2026-12-24)

> **Remark (2026-12-30) on how this was measured.** `tools/ts_replay.py` then worked on copies of the project without git. The guard listed their files in another order than in a session, so
> among equally near test files live replay sometimes ran other ones. Measured on 62 used commits with one later version of the guard, the corrected tool changes the status of 4 of 350 functions
> (one more difference, two more verified, one verified now untested) and the number of recorded calls of 72. The numbers here were not measured again; read them with that in mind.

**33 of 57 behaviour-changing commits found, 13 passed quietly (2 of them with nothing to check), 11 not checked (and the guard said so).**
The first clean number for TypeScript with live replay.

Rules, commit list and exclusions were committed before the run ([pre-registration](2026-12-24-m5-holdout3-preregistration.md), commit
06d7c9c). One main run, guard code as of a414d86, nothing changed in between.

| | Commits | Found | Wrongly quiet | Broken | Unchecked (said so) |
|---|---|---|---|---|---|
| Column A: the guard's own check | 57 | **33** | 13 | 0 | 11 |
| Column B: plus the project's old tests | 57 | **36** | | | |
| Second run, live replay off, column A | 57 | 13 | 7 | 1 | 36 |
| Second run, column B | 57 | 27 | | | |

The old tests alone notice 22. Earlier clean numbers, both without live replay: tinycolor 9 of 20, class-validator 4 of 26. Different projects,
so the difference is not all progress. The second run shows what live replay does on the same commits: 20 more found (17 were
unchecked, 2 quiet, 1 broken), none lost, and 8 unchecked commits became quiet passes. It also made a file take 4.8 s instead of 1.5 s (median).

## What the 33 show

- **25 show the commit's change** in the first difference of at least one function.
- **8 are incidental:** 48d44de (a number where the code expects text), 8cf795e and e90785e (a new field, not its effect), 142b769 (the
  result is returned instead of collected), f3cb5ba and 1481356 (an unset option is now passed on), 40e404c (the returned function got a
  name), 612e2d9 (renamed fields).

So by the stricter reading it is 25 of 57.

## The 13 quiet

| Cause | Commits |
|---|---|
| No input had the value that matters (an invalid date, an empty message, a falsy entry, a field named `*`, an async sanitizer, a minimum length, ...) | 8: 6a98d94, b4181f7, cf7687f, 077aca7, 03c2d88, 41bd5d9, a36fbe3, 435f104 |
| The change is in what is passed to a function the tests supply; the recorded call has no trace of it. An old test failed on both, so a session would hear of it | 2: 3bb40a5, 8efbe93 |
| A copy is returned instead of the same object: the guard compares values, not identity | 1: 1d7d41a |
| Nothing to compare: class fields renamed, a new class (known before the run) | 2: a8a0a86, db98d29 |

## The 11 unchecked

Nine reached only some of the changed lines (63b7c39, ab2b6f8, 6cac357, 8a70306, 7f15d2d, a377870, 49cb143, 378fee1, 3425295), one had no
inputs (6b2edda), and one needs a parameter that no old test sets (5d5da09).

## False alarms

In the 58 commits whose tests show no change (23 had a function to check), 6 got DIFFERENT and none BROKEN; no old test failed.

- 1 is a real change: c99f492 renames an option's value, and the old value stops working.
- 5 are true but harmless: an optional parameter is passed on, so an internal list holds `undefined` (496a849, b6675d5, 5080390,
  d94f7dd), and a class has a new name (72f80f6).

**Two functions in a scored commit were wrongly called BROKEN** (aadeb7b; the commit counts as found through a third function, so the table
does not show it). `import * as _ from 'lodash'` gives a nearly empty object in Node's own module system, while TypeScript's compiler copies
every function onto it. The same cause left other functions untested ("`_.defaults is not a function`").

A second fault: some errors in Node quote a function's source text, so any edit to that function reads as a different message (`check` and
`sanitize` in 8a284c5, f474e17 and 0d71a79). All three commits have other, real differences.

## Time

122 commits, no tool errors, 78 with a function to check. Per file: median 4.8 s, 90% within 8.1 s, longest 40.9 s, with three commits
running at once.

## Limits

One project, and one with good tests: live replay needs tests that call the edited function. The old tests ran with type checks off (written
down before the run). The sorting into "shows the change" and "incidental" is one reader's judgement.

The project is spent: any number on it after a change is not clean.

## After the run: two fixes (not clean numbers)

1. **Whole-package imports** (`runners/node/loader-hooks.mjs`): `import * as _ from 'pkg'` of a CommonJS package now gives every function, as
   compilers and bundlers do. Not in a project of modules (`"type": "module"`), not for packages with their own build for `import`.
2. **Quoted source text** (`node_diff.engine_text`): Node's own errors that quote a function's text or name a variable are compared without it.

The same 57 commits with the fixed guard: 33 found, 14 quiet, 0 broken, 10 unchecked. The totals hardly move; what changed is inside the
commits: no function is called BROKEN any more (2 before), 9 untested functions now show a difference, and 5 differences that were only quoted
text are gone. One commit got worse: 6cac357 was unchecked and now passes, on inputs without the value that matters. Alarms on the no-change
commits are the same 6. On class-validator, tinycolor and ufo every function has
the same status as before.
