# Pre-registration: the TypeScript check on a fourth held-out project (2026-12-28)

Written and committed before the guard was run on the project. ufo, tinycolor, class-validator and express-validator are spent. The
question this time: do the rules that overlook harmless differences (c4d8887) hold on code they were not written on?

- **Project:** `fb55/htmlparser2` (MIT), clone at 6a83b60. A streaming parser: classes that keep state and call back, which no earlier
  project was.
- **How it was chosen:** the search used for class-validator (TypeScript, MIT, 500 to 20,000 stars, under 20 MB, not archived, topics
  utility, parser, date, string, validation and math), sorted by stars; the first unspent one that uses jest or vitest, has TypeScript
  source and tests at its top level, and is not a UI widget. Read: `package.json`, file lists and numbers of commits. Passed over
  above it: flatpickr (a date picker), monorepos whose source is in packages (valibot, ms, remeda, tsdoc, formkit), superstruct (4
  source commits since it uses vitest) and io-ts. **io-ts is a judgement call**: its test files carry neither `.test` nor `.spec` in
  their names, and the reference tool goes by those names. The choice was made before any guard result.
- **Guard:** `legacyguard/` as of c4d8887, default config, no harness. It is not changed until the numbers are written down, whatever
  they show. `tools/` changed for this project: files in `__tests__`, `__fixtures__` and `__snapshots__` count as tests, jest settings
  in `package.json` are read, and the replay notes what was overlooked.
- **Commits:** all 124 non-merge commits since the project uses jest (759b122, 2019) that modify a `src/*.ts` file that is not a test.
- **Packages:** the project changed major versions of its own libraries several times, so each commit runs with the locked packages of
  its period (8 sets, `npm ci --ignore-scripts`). `src/index.ts` was loaded with plain Node on both sides of every commit, outside the
  guard; for 31 commits the first set did not load, and an older one was taken.
- **Oracle:** `tools/ts_oracle.py`: the commit's own tests on its source and on its parent's source, types not checked. Tests ran on
  all 124.
- **Known before the run:** commit titles, the diffs of the borderline commits, and the results of the oracle.

## Sets (decided before the run)

63 commits show a behaviour change. Left out:

- The old side cannot load with any of the packages (4), the edit being the package upgrade: 4e48013, 7f666ae, 05291ee, 6d1d73d.
- Only adds a function (1): c0b1372.

Kept although hard or impossible to find: a4c60b8, 25b3559, 5742cc4 and cbf4b19 change mostly or only a table outside any function;
4653f23 changes an existing function, but the test that shows a change is about the new one.

**Scored: 58 commits:** 6a83b60, 1eb2e40, 1be13d6, c0ac0ac, c1ef1e7, 207308c, 25b3559, f6e6104, 4881147, 094dca8, 2698a20, 133f4c6, 4428592, 1d2f3f1, 1765516, 97e19fd, 5742cc4, 357ea4c, 526057d, 8cfe1b8, a4c60b8, 649a241, 25d49e3, cbf4b19, e32389a, 21dedfa, f2daa22, 38d818a, 73f4b52, 685ccb6, 11b6af2, f6dc2d3, fab8c4c, daa0281, 3287ef2, 903fb43, 78ef1b7, f917004, 28c162b, 4e25252, 08b2040, fac221d, 04c411c, 5ab080e, 0b94ab5, 214ab08, 4653f23, 3295a8b, c708f55, 3c86256, eaf2872, 8ac01e0, 6e296d2, 4ec596f, bc010de, 0189e56, 87ca172, ecdb071.

**No change shown: 58 commits**, used for false alarms: 231fd59, 6cb91ea, 5488156, facefb8, 729780c, 3954c55, eb85803, e081474, 80788f4, a0f4f4b, 59b3538, 4b01a36, cd2336c, 83daf26, 5d5987f, d09a239, dae4252, 3fbc771, f7a655b, 72e844f, 5136d14, 99be0df, 40ac4c4, 18133d7, 7ccc841, 0338f5d, 6a1b54d, 3adc0e7, f10dc03, e852205, 9c30fe6, 78af88d, a2eae51, 3a672ff, 39a8109, 9a47a55, f5aed75, 12994fd, 00ce57a, f59473a, ab0b3fc, b6b4382, 1c71e60, 1ce1d3b, 1ace384, 72a2eb2, 878f61a, 8f8ff1a, f30f13c, 21ee545, 6d8a2ff, 270c6bb, b8ac21d, 155529a, 85f9a22, 8a785b8, 7b8a2f3, 3778341.

Apart from both: 1d3c55f, a85e4e0, 5aa9b84. Their own tests pass on the old source and fail on the new one with the packages used, so they
are neither.

## Run

`tools/ts_replay.py --own-tests --no-type-checks`, four commits at a time, on the tree a session would have: the parent with the commit's
source, so the guard only sees the tests from before the commit. **One run** over all 124.

## Scoring

- **Alarms, the first number to quote:** in the 58 no-change commits every function reported DIFFERENT or BROKEN is read by hand and
  sorted into real behaviour differences the tests do not show and harmless ones. Harmless ones are counted against the
  **edited functions checked** in those commits (target below 5%; express-validator had 5 of 34 before the rules) and against commits.
  Each difference the rules overlooked is read too: was it right to overlook it? In the scored commits as well.
- **Column A:** *found* = DIFFERENT on at least one function, callers included. *Broken* = not found and at least one BROKEN.
  *Unchecked* = neither, and at least one edited function untested. *Wrongly quiet* = the rest (all verified, or nothing checked; listed
  apart). Over the 58 scored commits.
- **Column B, as in a session:** A, or one of the project's old tests passes before and fails after the edit.
- For each *found* the first differences are read: do they show the commit's change, or something incidental?
- Errors of the tool, commits without a checked function and time per file are listed.

Clean numbers so far in column A: tinycolor 9 of 20 and class-validator 4 of 26 (without live replay), express-validator 33 of 57.
