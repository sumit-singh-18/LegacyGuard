# Harmless TypeScript alarms (2026-12-28, not a clean measurement)

> **Remark (2026-12-30) on how this was measured.** `tools/ts_replay.py` then worked on copies of the project without git. The guard listed their files in another order than in a session, so
> among equally near test files live replay sometimes ran other ones. Measured on 62 used commits with one later version of the guard, the corrected tool changes the status of 4 of 350 functions
> (one more difference, two more verified, one verified now untested) and the number of recorded calls of 72. The numbers here were not measured again; read them with that in mind.

All four projects here were read before the change, so nothing below says how the check does on a new project.

## What the alarms were

Alarms on commits whose own tests show no change, read one by one (express-validator 58 such commits, class-validator 35):

| Kind | Commits | Now |
|---|---|---|
| A new optional parameter is only handed on, so a list inside an object holds `undefined` | 496a849, b6675d5, 5080390, d94f7dd | overlooked and named |
| A class has another name | 72f80f6 | overlooked and named |
| A class has a new field that nobody filled | d6b664a | overlooked and named |
| A private field is kept in another container (array, now a Map) | f0541a6 | not checked where the call changes it; overlooked and named where it does not |
| A private field has another name | 28542fe (tinycolor, 10 methods) | overlooked and named |
| A private field became a public one | d1eea99 (tinycolor) | still reported: users of the class see it |
| A true change that no test covers (`undefined` became `false`, an error became a result) | c99f492, bcf590b, 607ef61, 3a2bfec, 6d42226 | still reported, on purpose |

## The rules (`legacyguard/runner/js_shape.py`)

They are read from the edit, not from the results: a class counts as renamed only when one class left the file and one with the same members
came; a parameter counts as handed on only when the function is otherwise word for word the same and the callee is not one that stores its
arguments (`push`, `add`, ...). Any other difference in the same call stands. What was overlooked is named in the pass note, the ledger and
the CI comment, so a pass never hides it.

## Result

Every commit that had a difference was run again (a rule can only act where there was one).

| | Before | After |
|---|---|---|
| express-validator, no-change commits with an alarm | 6 of 58 | 1 (c99f492, a true change) |
| ... edited functions in them | 6 of 34 | 1 of 34 |
| class-validator, no-change commits with an alarm | 6 of 35 | 4 (all true changes) |
| express-validator, behaviour-changing commits found | 33 of 57 | 33 of 57 |
| class-validator, behaviour-changing commits found | 14 of 26 | 13 of 26 |
| tinycolor, ufo | | no commit changed its result |

One find was lost, 042fb57 in class-validator, now "not checked". It was never a real one: the only difference was the new empty field on an
object the call was given, and no input ran the 18 changed lines. In 612e2d9 two functions differed only by a renamed private field and no
longer do; the commit's real change still shows in others. In 28542fe the renamed fields had hidden a real change (`null` is now kept as `null`), which is now what is shown.

## Limits

- `JSON.stringify` or `Object.keys` of an object shows a renamed private field or a new empty one. A function that returns such text still
  reads as different; one that returns the object does not.
- A callee that stores its rest arguments one by one under another name than the usual ones would get one more `undefined`: overlooked, but named.
- Classes are read in the target's file, the edited function's file and the files these import, not further.
- Calls the tests make on an object whose private fields were renamed still do not pair between old and new, so live replay says nothing there.
