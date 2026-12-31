# The TypeScript check on a fourth held-out project: htmlparser2 (2026-12-28)

> **Remark (2026-12-30) on how this was measured.** `tools/ts_replay.py` then worked on copies of the project without git. The guard listed their files in another order than in a session, so
> among equally near test files live replay sometimes ran other ones. Measured on 62 used commits with one later version of the guard, the corrected tool changes the status of 4 of 350 functions
> (one more difference, two more verified, one verified now untested) and the number of recorded calls of 72. The numbers here were not measured again; read them with that in mind.

Rules, commits and scoring were written and pushed before the run ([pre-registration](2026-12-28-m5-holdout4-preregistration.md), cd90942).
Guard: `legacyguard/` as of c4d8887, one run over all 124 commits, no errors of the tool. The project is spent now.

## Result

| | htmlparser2, clean | express-validator, clean (guard a414d86) |
|---|---|---|
| Harmless alarms, edited functions in no-change commits | **25 of 222 (11%)**, target below 5%: **missed** | 5 of 34 (15%) |
| ... of the functions that were compared at all | 25 of 87 (29%) | 5 of 17 (29%) |
| No-change commits with a harmless alarm | 10 of 58 (17%) | 5 of 58 (9%) |
| Behaviour-changing commits found (column A) | **31 of 58** | 33 of 57 |
| ... whose difference shows the commit's own change | 21 | 25 |
| Wrongly quiet | 10 | 13 |
| Unchecked | 17 | 11 |
| Broken, wrongly | 0 | 0 |
| Found, the project's old tests included (column B) | 32 | see its report |
| Seconds per file, median / 95% / longest | 5.7 / 14.1 / 22.2 (four commits at a time) | 4.8 / 8.4 |

**The rules built on 2026-12-28 did not carry over.** They took the used projects to no harmless alarm; here the rate is as high as it
was before them. They were written from the forms seen there (a renamed class, a field nobody has filled, an optional parameter handed on),
and this project keeps its state in private fields and changes them in other ways.

## The alarms

12 of the 58 no-change commits had a function reported as different, 27 edited functions in all (and 7 callers of them).

**Real, not shown by the tests (2):** a2eae51 (the constructor throws for `null`, which its old signature allowed), 8a785b8 (a public method
no longer replaces invalid code points; its caller does).

**Harmless (25 functions, 10 commits).** All of them are about private state that no caller can see:

| What differs | Functions | Commits |
|---|---|---|
| A new private field that holds a value | 12 | 5d5987f (9), 4b01a36 (2), 9a47a55 (1) |
| A private field holds the same thing in another form or order | 8 | 80788f4 (3), 40ac4c4 (3), eb85803, 85f9a22 |
| A private method moves on by more characters per call; the result is the same | 2 | 5488156, facefb8 |
| A field renamed and made private | 3 | 1c71e60 |

1c71e60 is a judgement call: the old field was called `_cbs` but not declared private, so outside code could reach it. The commit itself
calls such fields private.

**Overlooked by the rules:** 11 functions in two commits (1c71e60, 6e296d2), all renamed fields. Overlooking them was right by the project's own
view, but the note says "private field" although the old ones were only marked by an underscore.

**A message that shows nothing:** for 40ac4c4 (an array became a `Uint8Array`) the text before and after is the same, `[45, 45, 62]`.

## The finds

21 of the 31 show the commit's own change. The other 10 rest on something incidental, mostly a new private field: 1eb2e40, 4881147,
357ea4c, 25d49e3, e32389a, fab8c4c, 11b6af2, f917004, 207308c, 6e296d2. In a session the edited function would have been named, with a
difference that does not explain the change. **They are the same kind of difference as the harmless alarms**, so a rule that
silences those will cost some of these finds.

First difference from: calls of the project's own tests 19, values taken from the code 8, generated values 4.

## The misses

**Wrongly quiet (10):**
- Only a table outside the function changed, and no input named one of its new entries: 25b3559, 5742cc4, a4c60b8, cbf4b19.
- The change needs a state the old tests never bring about (input that ends early, a callback that resets the parser): 094dca8, 133f4c6,
  4428592, 1765516, 97e19fd. Up to 711 calls were replayed and agreed, and every changed line ran.
- Only memory use changed: f6e6104. Nothing to see by design.

**Unchecked (17):** daa0281, 903fb43, 0b94ab5, 214ab08, 3295a8b, c708f55, 3c86256, 4ec596f and 87ca172 are listed under the fault below; c0ac0ac, c1ef1e7, 2698a20,
526057d and 8cfe1b8 ran only part of the changed lines; 1d2f3f1 and 649a241 had no inputs; 4653f23 could not be loaded by the worker.

## Runs that do not count

Old side cannot load: 4e48013 and 7f666ae were reported as different, 05291ee and 6d1d73d had nothing to check. Only a new function: c0b1372, nothing to
check. Own tests fail on the new side: 1d3c55f different, a85e4e0 unchecked, 5aa9b84 nothing to check.

## A fault this run found: projects that compile to ES5

82 of the 124 commits compile to ES5 (`"target": "es5"`). There TypeScript turns `[...set]` into code that gives an empty list for a `Set`,
without a word. The recording code of live replay is put into the project's file and compiled with it, so its list of changed lines
that ran came out empty: "inputs reached 0 of 2 changed lines" for calls that were replayed 66 times and pass that line every time (7ccc841).
95 of the 138 functions with replayed calls in those periods show it. No earlier project compiled to ES5.

Checked after the run by setting only the target to ES2020 in the copied trees, on 7ccc841 and nine of the unchecked commits: the lines count
then. **It does not find more.** Of the nine, six (903fb43, 0b94ab5, 214ab08, 3295a8b, 4ec596f, 87ca172) turn from unchecked into wrongly quiet; the
other three stay unchecked for other reasons. So without this fault the table would read 16 quiet and 11 unchecked: the fault made the
result look more careful than the check is. Whether the comparison of a `Map` or `Set` in recorded values suffers from the same cause
was not examined; it has to be before live replay can be trusted on such a project.

## What follows

1. The recording code must not be compiled with the project's settings.
2. Private state needs one general rule in place of a list of forms: a difference that only private fields show is not the same as a different
   result. Reporting it as "stored differently, nothing seen from outside" would have settled most of the 25 alarms and would also take the
   main evidence from some of the 31 finds; how many has to be measured on the used projects first.
3. New entries of a table outside the function belong into the inputs (4 of the 10 wrong passes).

## Limits

One project, read by one person, and io-ts, which ranks above it, was passed over (see the pre-registration). Commits without a visible
change are those whose own tests show none; that is not proof that nothing changed. The times were taken with four commits at once on a
ten-core computer.
