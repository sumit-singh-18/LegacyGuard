# Live replay for TypeScript, wider inputs and loading: results (2026-12-23)

> **Remark (2026-12-30) on how this was measured.** `tools/ts_replay.py` then worked on copies of the project without git. The guard listed their files in another order than in a session, so
> among equally near test files live replay sometimes ran other ones. Measured on 62 used commits with one later version of the guard, the corrected tool changes the status of 4 of 350 functions
> (one more difference, two more verified, one verified now untested) and the number of recorded calls of 72. The numbers here were not measured again; read them with that in mind.

**On class-validator the check now finds 14 of 26 behaviour-changing commits (4 before), 7 are not checked (20 before), none is
wrongly called broken (1 before). Wrongly quiet went up from 1 to 5.** These changes were made after reading that project's results,
so this is **not** a clean number. The clean ones stay 9 of 20 (tinycolor) and 4 of 26 (class-validator).

## What was built

- **Live replay** (`runner/js_live.py`, `runners/node/live-recorder.js`): the project's vitest, jest or node:test files run on the
  old code twice and on the new code, each in a private copy where the edited functions record every call. Calls are compared pair
  by pair. This reaches what built inputs cannot: objects with methods, callbacks, and functions that the edited one returns.
- **Inputs:** values for `unknown`, `any`, type parameters, function types and symbols.
- **Loading:** package files imported without their ending. What only a compiler or bundler can load is "not checked", not "broken".
- **Stricter:** a call that returns a function no longer counts as evidence; an option that was undefined in every test call is
  named and blocks a pass.

## Numbers

Tree as in a session: the parent commit plus the commit's source files, never the commit's tests. Type errors of old code against
today's packages were switched off for class-validator, in both trees (`--no-type-checks`), or its old tests would not start.

| Project | Commits with a change | Found | Wrongly quiet | Broken | Not checked |
|---|---|---|---|---|---|
| class-validator, before | 26 | 4 | 1 | 1 | 20 |
| class-validator, now | 26 | **14** | 5 | 0 | 7 |
| tinycolor, before | 20 | 9 | 6 | 0 | 5 |
| tinycolor, now | 20 | **10** | 8 | 0 | 2 |
| ufo, before | 61 | 51 | 7 | 0 | 3 |
| ufo, now | 61 | **52** | 6 | 0 | 3 |

One of the 14 (042fb57) is incidental, as before. Seven of the ten new ones come from live calls, two from the new inputs
(2b60e0e, abe6a4b), one (2d31fbd) from both: the file loads now, and the tests' calls show the change.

**The new wrongly quiet ones** passed on calls that ran every changed line, without the value that matters: an unusual
input or an option that only the commit's own new test has (35e589d, d325cc7, 24aa0fe, 7c17353, 1b25f1a; tinycolor
5a4d653, 847edc6). They used to be "not checked". Such a pass is labelled weak; it is still a pass that says too much.

**Alarms on commits whose tests show no change:** class-validator 6 of 35 (3 before), ufo and tinycolor none new. The three new ones
are real differences on unusual input: `isNumber(NaN, {})` gives false instead of undefined (3a2bfec), `constraintToString([undefined])`
gives "" instead of "undefined" (6d42226), `isRgbColor(x, null)` no longer throws (bcf590b).

**Time per edited file:** median 3 to 6 s, 90th percentile 6 to 16 s, longest 42 s, measured with other runs on the machine.

## A bug in the measuring tool, and what it did not change

`tools/ts_replay.py --jobs N` ran commits in threads, but the input builder keeps the current function in module variables, so
commits running side by side could lose inputs. Two ufo commits were lost that way before it was seen. The tool now uses processes.
The published class-validator run had used `--jobs 3`, so it was repeated with the same guard (719e7c7), the same rules and
processes: **every function on all 79 commits got the same status. 4 of 26 stands.** The guard itself runs one function at a time
and is not affected.

## Limits

- jest ran on one project and a fixture, vitest on two projects and a fixture. No monorepo, no JSX.
- An edit that also changes how an object is built leaves that object's method calls without a partner.
- Methods are not repeated with changed values, and live calls get no planted bugs.
- 4 of the 7 not checked wait for an option no old test uses; the guard names the option, but builds no call for it.
