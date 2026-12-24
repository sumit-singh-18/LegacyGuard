# Pre-registration: the TypeScript check on a third held-out project (2026-12-24)

Written and committed before the guard was run on the project. ufo, tinycolor and class-validator are spent, so this is the next clean
number, and the first one for live replay in TypeScript.

- **Project:** `express-validator/express-validator` (MIT), clone at 6a98d94, packages from its lock file (`npm ci --ignore-scripts`).
- **How it was chosen:** the rule used for class-validator (jest, by stars) named it as the next candidate before live replay was
  finished; it was written into the handoff on 2026-12-23.
- **Known before the run:** the commit titles, the source diffs of the behaviour-changing commits (read for the exclusions) and the
  project's jest settings. Nothing in the guard was changed after reading them.
- **Guard:** `legacyguard/` as of commit a414d86, default config, no harness. It is not changed until the numbers are written down,
  whatever they show.
- **Commits:** all 122 non-merge commits that modify a file matching `src/*.ts` (sub-folders included) that is not a test.
- **Oracle:** `tools/ts_oracle.py --runner jest`: the commit's own tests on its source and on its parent's source, outside the guard,
  types not checked. It ran on all 122. `src/index.ts` loads on both sides of every commit (checked outside the guard).

## Exclusions (decided from the diffs, before the run)

64 commits show a behaviour change. Left out: the 7 that only add functions and leave every existing one as it was, so there is nothing to
compare: ffd7994, 08fa7ae, b0574af, a2e453e, 3cee244, d072629, 665b463.

Kept although hard or impossible to find: a8a0a86 (only renames class fields); ff60e2f and db98d29 (they change existing functions, but
the tests that show a change are about the new ones).

**Scored: 57 commits:** 6a98d94, bf68f2d, b4181f7, 48d44de, ff60e2f, 1d7d41a, d8d87f9, 858b3a6, 8cf795e, cf7687f, 5d5da09, 3441ae2, a8a0a86, 7669e97, 077aca7, e90785e, 142b769, 32f5955, b7d54d2, db98d29, 63b7c39, 3bb40a5, 9c6814b, 9574e82, e010748, 662c150, 95141bc, ac65aed, ab2b6f8, 03c2d88, 6b2edda, f3cb5ba, 6cac357, 9108832, 2a4ad43, 8a70306, 40e404c, 7f15d2d, a377870, 1481356, 49cb143, 41bd5d9, aadeb7b, 612e2d9, efbfe3a, 3814c0a, 5e293cf, 303b5eb, a36fbe3, 388307e, 8efbe93, 378fee1, 8a284c5, 435f104, f474e17, 0d71a79, 3425295.

**No change shown: 58 commits**, used for false alarms.

## Runs

`tools/ts_replay.py --own-tests --no-type-checks --jobs 3`, on the tree a session would have: the parent with the commit's source, so the
guard only ever sees the tests from before the commit.

1. **Main run**, the guard as shipped. One run.
2. **The same with `--no-live`**, to see what live replay adds. Secondary.

Type checks of ts-jest are off this time, unlike for class-validator: there they stopped nearly every old test, because old code met
today's packages. A session has matching packages. This only concerns column B.

## Scoring

- **Column A, comparable with the earlier projects:** *found* = DIFFERENT on at least one function, callers included. *Broken* =
  not found and at least one BROKEN. *Unchecked* = neither, and at least one edited function untested. *Wrongly quiet* = the rest
  (all verified, or no function checked at all; the two are also listed apart).
- **Column B, as in a session:** A, or one of the project's old tests passes before and fails after the edit.
- For each *found* the first difference is read: does it show the commit's change, or something incidental? Both counts are given.
- **Alarms:** in the no-change commits every function reported DIFFERENT or BROKEN and every failed old test is read by hand, and
  sorted into real behaviour differences the tests do not show, and false alarms.
- Errors of the tool, commits without a checked function and time per file are listed.

**The number to quote is column A of the main run, over the 57 scored commits.** For reference, clean numbers so far, both without live
replay: tinycolor 9 of 20, class-validator 4 of 26.
