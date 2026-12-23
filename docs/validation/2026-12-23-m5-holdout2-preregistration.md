# Pre-registration: the TypeScript check on a second held-out project (2026-12-23)

Written and committed before the guard was run on the project. ufo and tinycolor are spent, so this is the next clean number.

- **Project:** `typestack/class-validator` (MIT), clone at 2e1a5c27dbd65b80e27fe96b49bd6e6641fa3603.
- **How it was chosen:** GitHub search, language TypeScript, MIT, 500 to 20,000 stars, under 20 MB, not archived, topics utility, parser,
  date, string, validation and math; sorted by stars; the first that uses jest, has TypeScript source and tests, and is not a UI
  widget. Only `package.json` and file lists were read. flatpickr ranks above it and was passed over (a date picker that needs a page).
  jest was wanted because the guard has never run jest on a real project.
- **Guard:** `legacyguard/` as of commit 719e7c7, default config, no harness. It is not changed until the numbers are written down,
  whatever they show.
- **Commits:** the 79 non-merge commits after f5463f0 (2020-04-24, the switch to jest) that modify `src/*.ts`, with `tools/ts_replay.py
  --own-tests`.
- **Oracle:** `tools/ts_oracle.py --runner jest`: the commit's own tests on its source and on its parent's source, outside the guard,
  with today's locked dependencies, types not checked. Two mistakes in it were fixed before this was written: old tests ended the
  process on newer Node (unhandled rejections), and tests that live in `src/` were put back with the old source.

## Oracle result and exclusions (decided from the diffs, before the replay)

The diffs of most of the behaviour-changing commits were read for this. 34 commits show a behaviour change. Left out:

- Only a new decorator, nothing to compare (7): e0eaa02, 4fcad7b, 7fe37ed, b564f8d, 3976453, c3130af, 6fa5680.
- The old side cannot load with the installed packages (1): d4432a9. The 10 commits before it cannot load on either side; they show no
  change and are reported apart.

**Scored: 26 commits:** 35e589d, 042fb57, 0c87beb, 9c49bd6, bbb5d78, 8105b67, 5f5ece8, d325cc7, 2b60e0e, 1f4a89c, dbab07a, 3aee314, abe6a4b, 23071f6, 9c6e5ac, 24aa0fe, c913e3c, 90b3ae9, 7c17353, 1ceeddf, d0a1d1c, 5fc23be, ed53f14, 00daa68, 1b25f1a, 2d31fbd.

**No change shown: 35 commits**, used for false alarms.

## Scoring

- **Column A, comparable with ufo and tinycolor:** the guard's own inputs. *Found* = DIFFERENT on at least one function, callers
  included. *Unchecked* = not found and at least one edited function untested. *Wrongly quiet* = the rest (all verified, or no
  function checked at all). BROKEN is counted apart.
- **Column B, as in a session:** A, or one of the project's old tests (the parent's) passes before and fails after the edit. This shows what
  the tests the project already had add; the commit's own tests are never used.
- **Alarms:** in the no-change commits, every function reported DIFFERENT and every failed old test is read by hand.
- For each *found*, the first difference is read: does it show the commit's change, or something incidental? Both counts are given.
- One run. Errors of the tool and commits without a checked function are listed.

For reference: tinycolor (held out) 9 of 20 in column A, ufo (tuned on) 54 of 65.
