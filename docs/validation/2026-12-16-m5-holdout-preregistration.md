# Pre-registration: M5 on a held-out TypeScript project (2026-12-16)

Written and committed before the guard or the project's tests were run on the project.

- **Project:** `scttcper/tinycolor` (MIT), clone at 4e07401e9c649920e55077204e8141c3d3fcb7b9. Chosen by Claude for being
  unlike the tuning project (other author; numbers, objects and a class instead of URLs), small, TypeScript, and
  tested with vitest. Before this was written only the file list, `package.json`, line counts and the commit count were read.
- **Guard:** the code of commit e5044d7 in `legacyguard/`, default config. It is not changed until the numbers are written down, whatever
  they show. This project is never tuned on first and quoted as held-out after.
- **Commits:** every non-merge commit that modifies `src/*.ts` (82), through `tools/ts_replay.py`.
- **Oracle:** `tools/ts_oracle.py`: the commit's own tests on its source and on the parent's source.
- **Denominator:** commits with a test that passes on the new and not on the old source, minus those that only add new
  functions or exports. The exclusions are decided from the diffs, listed one by one, before the replay is run. The
  figure without exclusions is reported too.
- **Per commit:** *found* = DIFFERENT on at least one function, callers included; *wrongly quiet* = not found, and nothing
  says it was not checked (every edited function verified, or no function checked at all); *unchecked* = the rest, where
  the guard says untested. BROKEN is counted apart.
- **False alarms:** in commits where the tests ran and show no change, the first difference of every function reported DIFFERENT is read by hand.
- Commits whose tests do not run at all are reported apart and not scored.

## Oracle result and exclusions (decided from the diffs, before the replay)

`vite` had to be installed next to vitest first (a peer dependency skipped by `--legacy-peer-deps`). The tests ran on 64
of 82 commits (the other 18, ee70e00 to 94bd1c0~1, import from `@jest/globals` and are not scored). 25 show a behaviour change.

Excluded, only new functions or exports: 5961a65 (`toRgbRatio`), 49ed578 (`getAlpha`), 0a1630c (`tinycolor`), 77e86de
(`tint`, `shade`), 2bb0462 (the first implementation; the file held nothing to compare). That leaves **20**. Kept although the old function is moved, removed or
renamed rather than changed: a8c7db8, 533723d, 3fbcc40, 4deb83d; f643159 (adds `random`, and edits one line elsewhere).
