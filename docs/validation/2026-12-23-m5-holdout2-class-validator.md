# The TypeScript check on a second held-out project: typestack/class-validator (2026-12-23)

**4 of 26 behaviour-changing commits found, 1 passed as verified, 1 wrongly reported as broken, 20 not checked (and the guard said so).**

Rules, commit list and exclusions were committed before the run ([pre-registration](2026-12-23-m5-holdout2-preregistration.md), commit
74a3e53). One run, guard code as of 719e7c7, nothing changed in between.

| | Commits | Found | Verified, wrongly quiet | Broken | Unchecked (said so) |
|---|---|---|---|---|---|
| Column A: the guard's own inputs | 26 | **4** | 1 | 1 | 20 |
| Column B: plus the project's old tests | 26 | **4** | 1 | 1 | 20 |

For comparison: tinycolor (held out) 9 of 20, ufo (tuned on) 54 of 65. **Quote 4 of 26 for a project with decorators and packages.**

## The four found

9c49bd6, 5f5ece8 and 1ceeddf show the commit's change. 042fb57 is incidental: a new field on an object, not the new option's effect.

## The one quiet, the one broken

- bbb5d78: `isPhoneNumber` verified on 56 inputs; none was a valid foreign number with another country's region.
- **2d31fbd: a false alarm of the worst kind.** The guard said the edited file no longer loads. It does: the guard's loader does not find
  `validator/lib/isISO8601` (no file ending), which every CommonJS project may write.

## Why 20 were not checked

| Cause | Commits |
|---|---|
| No inputs built for the signature (`unknown`, function types, objects with methods) | 11: 8105b67, d325cc7, 2b60e0e, abe6a4b, 24aa0fe, c913e3c, 90b3ae9, 7c17353, 5fc23be, ed53f14, 00daa68 |
| The loader refused a package path without a file ending | 6: 35e589d, 0c87beb, 23071f6, 9c6e5ac, d0a1d1c, 1b25f1a |
| The changed line is in a function the edited one returns, or needs more arguments | 3: 1f4a89c, dbab07a, 3aee314 |

(90b3ae9 and 5fc23be have a second function whose lines were not reached.)

## Column B says little here

The old tests ran on only a few of the commits, and none failed there. On the others ts-jest stops on type errors: old code against
today's `validator` types. Plain jest stops the same way, so this comes from replaying old commits on new packages, not from the guard.

## Alarms on the 35 commits whose tests show no change

3 got DIFFERENT. 607ef61 is a real change (an option is on by default). Two are real differences in internal data that no test sees:
f0541a6 (metadata kept in maps instead of arrays) and d6b664a (a new `name` field). No BROKEN and no failed old test among them.

Of the 11 commits left out because the old side cannot load, d797c05 read BROKEN on 134 functions; the reason was not looked into.

**Checked again (same day):** the replay tool ran commits in threads that share the input builder's state. Repeated with the same guard
and rules in separate processes, every function on all 79 commits got the same status
([details](2026-12-23-ts-live-replay.md)). d797c05's BROKEN came from a package's bundler-only files; fixed since.

The project is spent: any number on it after a change is not clean.
