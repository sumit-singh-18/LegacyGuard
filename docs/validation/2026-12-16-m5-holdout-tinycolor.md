# M5 on a held-out TypeScript project: scttcper/tinycolor (2026-12-16)

Rules, oracle and exclusions were committed before the guard was run ([pre-registration](2026-12-16-m5-holdout-preregistration.md), commits 2444899 and c345ac8).
One run, guard code as of e5044d7, nothing changed in between.

## Result

| | Commits | Found | Wrongly quiet | Unchecked (said so) |
|---|---|---|---|---|
| Behaviour-changing commits, new-function-only ones excluded (primary) | 20 | **9** | 6 | 5 |
| All behaviour-changing commits | 25 | 9 | 11 | 5 |

On the tuning project (ufo) the same code found 54 of 65. **Quote 9 of 20, not 54 of 65.** 20 commits is a small sample.

Functions over all 82 commits: edited 41 different, 100 verified, 37 untested; callers 5 different, 101 verified, 40
untested. No BROKEN, no tool error. Time per edited file: median 1.6 s, 90th percentile 3.4 s, longest 28.9 s.

## The nine found

4e07401, ed18c3a, e5c2c3d, 6801d6b, 94bd1c0, e9a866c, 3480dc5, b9a5f85, 690597e. "Found" means some function was
reported DIFFERENT. In e5c2c3d the first difference shown is only incidental (a new `oklch: undefined` field), not the
OKLCH parsing the commit's tests cover. b9a5f85 was found through a caller only.

## The six quiet

- **c1d30c7: a real change passed as verified.** `isOnePointZero("1.0%")` changed; no input combined "1.0" with "%".
- **a8c7db8, f643159, 533723d, 3fbcc40: a function or method was renamed, moved or removed, and the guard said nothing
  about it.** It only compares functions that exist on both sides.
- 52fd658: a new optional parameter. Calls with the old signature behave as before, so "verified" is right, though the
  pre-registered rule counts it here.

## The five unchecked

5a4d653, 847edc6, 1f5d7c5, 2927a9d, 4deb83d: at least one edited function was untested, with the reason shown. Usually
the inputs did not reach every changed line (a colour string such as `hsl(50%, ...)` is needed to enter a branch).

## Alarms on commits whose tests show no change

39 such commits; 7 got DIFFERENT. The first difference of each function was read. Every one is a real difference in
output, but not every one matters:

- **Harmless, 3 commits:** 28542fe (private fields renamed `_r` to `r`, reported on 10 methods), d1eea99 (field `ok`
  became `isValid`), a5fd23e (a caller's result changed in the 17th digit, 35.52999999999988 against 35.52999999999987).
- Changed results, 4 commits: 3ae41ea ("add comments", which also changed what `darken` and `lighten` return), 22b0277
  and 83c941c (edge inputs), ad714cc (`undefined` became `null`).

So about 3 of 39 no-change commits would have interrupted for nothing useful.

## Changed afterwards

The guard now names removed and renamed TypeScript functions in a note, with the files still importing the old name. The
table above is not re-scored: the note does not say whether behaviour changed, and this project is no longer held out.

## Limits

18 of the 82 commits were not scored: their tests import `@jest/globals`, which is not installed. One project, one run.
Commits are scored whole; whether the reported difference is the one the test shows was judged only as noted above.
