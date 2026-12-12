# M4b pre-registration (2026-12-12): fixed before any held-out set 3 run

Plan: `docs/research/2026-12-12-m4b-plan.md`. Everything below is committed before any LegacyGuard run on held-out
set 3. A fail is reported as a fail.

## Gate (D2 (a), applied to 8 bugs)

Go to M5 only if both hold:
1. **Held-out set 3**, without the fix's tests, **scripted (no-model) author v2** (`--author scripted2`): at most **4 of
   8** cases unchecked, taking the median over **3 runs** per case. A case counts as unchecked as in M4: nothing
   compared, or compared only on a placeholder `self`.
2. **No new false alarm on type-C held-out cases**: no case in `typec-holdout` reads DIFFERENT, apart from
   typec-fastapi-01. M4's Claude column found that DIFFERENT, and the user ruled it a real change by rope on
   2026-12-08. typec-fastapi-07 is a known real break (BROKEN), which the user deferred to Claude's check on
   2026-12-12. Every DIFFERENT on a type-C case is listed with its counterexample for the user's hand check.

Reported apart, and never part of the gate:
- Held-out set 2 (seen in M4's diagnosis).
- Both fix-test modes.
- The Claude-author column (secondary; contamination caveat as in M4).
- The mined set (D1 (b)).

## Runs (fixed now)

```
tools/validate.py tools/validation/holdout3.yaml tools/validation/typec.yaml --fix-tests both --author scripted2 \
    --only ansible-7 ansible-9 ansible-10 fastapi-5 fastapi-6 fastapi-7 scrapy-36 scrapy-37 \
           <the 24 typec-holdout cases> \
    --workdir ~/lg-validation --out ~/lg-validation/out-m4b-holdout3-r{1,2,3}
```

Held-out set 2 is then run once with the same author: `tools/validation/holdout2.yaml`, all 9 cases, out
`out-m4b-holdout2`.

## Frozen values

- Harness: `samples` 60, `max_submissions` 3, validation `MIN_VALID` 0.7 (unchanged since M2).
- `FEEDBACK_ROUNDS` 2 (D3 (a)).
- Assurance thresholds unchanged since M3. `max_inputs` 500.
- Author v2 probabilities as in the file hashed below. Tuned on the tuning split only: four runs on 2026-12-12, outputs
  `~/lg-validation/out-m4b-tuning-s2`, `-s2b`, `-s2c` and `-s2d`.

Tuning-split result of the frozen author (run `-s2d`), without fix tests:
- **21 of 28 checked**. For comparison: M4's scripted author 19, M4's Claude column 22.
- 8 of 9 bugs detected.
- 0 of 12 type-C false alarms.
- Still unchecked: typec-youtube-dl-01 and -08, typec-tqdm-02, -05, -06, -07 and -08.

Changes made between the tuning runs (all general, none named after a case):
1. Numeric use (arithmetic, ordered comparisons, numeric builtins) and string use (added to a string constant).
2. Builtin classes in `isinstance` drawn as that type.
3. A literal default's type used when there is no annotation.
4. The record is always returned in the explicit `{"kwargs", "self"}` form. A parameter named `args` had been read as
   the record's own key.

## Files and hashes (sha256, first 16 hex)

| What | File | Hash |
|---|---|---|
| Held-out set 3 (8 bugs, frozen 2026-12-12) | `tools/validation/holdout3.yaml` | cd62c80530aeaf35 |
| Held-out set 3 patches | `tools/validation/patches/{ansible-7,-9,-10,fastapi-5,-6,-7,scrapy-36,-37}.patch` (concatenated in that order) | 1500dfec3694552a |
| Held-out set 2 | `tools/validation/holdout2.yaml` | cf0fa8ea7bbd5886 |
| Tuning set | `tools/validation/manifest.yaml` | a6282bd9c58a7113 |
| Type-C rule | `tools/typec.py` | 65e5b451b73ef4da |
| Type-C cases | `tools/validation/typec.yaml` | 0aaa139c3e7f8f17 |
| Type-C cases and patches | `typec.yaml` + `typec-patches/*` (sorted, concatenated) | 2c3bd3717e13d1ed |
| Scripted author v2 (gate) | `tools/harness_author_v2.py` | fcdd9f452f6ca8e7 |
| Validation driver | `tools/validate.py` | 0cc642d7df02ce32 |
| Claude author prompt | `docs/research/2026-12-12-m4b-claude-author-prompt.md` | b4c0026e055c7be8 |

Guard commit for the runs: the commit that adds this file. Its parent is a42ca31.
