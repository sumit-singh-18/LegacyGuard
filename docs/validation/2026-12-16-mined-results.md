# Mined Python set: results (2026-12-16)

27 real bugs from July 2026 or later, each put back into its project. Rules and runs were fixed first:
[2026-12-16-mined-preregistration.md](2026-12-16-mined-preregistration.md). Guard commit dbc394e, one run each, fix's own tests removed.

## Result

| | scripted harnesses (main) | no harness |
|---|---|---|
| found, by the pre-registered rule | **7 of 27** | 4 of 27 |
| missed (compared, called unchanged) | **6** | 5 |
| unchecked | **14** | 18 |
| median / longest time per bug | 4.5 s / 13.1 s | 1.8 s / 6.1 s |

**Reading the 7 found, only 4 show the bug.** The rule counts any difference, so the number overstates what a user would learn:

| Row | Shown to the user | Shows the bug? |
|---|---|---|
| 2 marshmallow | the URL pattern loses `#` | yes |
| 10 packaging | `_is_threaded_cpython(['abi3t'])`: True, then False | yes |
| 13 tomlkit | `b'\xf8'` accepted instead of `UnicodeDecodeError` | yes |
| 28 apispec | `{'enum': []}`, then `{'enum': [None]}` | yes |
| 9 sqlparse | two different `AttributeError`s on an object with no tokens | no: a real difference, on a useless input |
| 22 humanize | two different errors for `delta=None` | no: a real difference, on a useless input |
| 27 isort | nothing but the guard's own temp folder name in `config.directory` | **no: a false alarm** |

Without harnesses the 4 found are rows 9, 10, 13 and 27, so 2 show the bug.

Row 16 (icalendar) also got the right counterexample (a zero-length period accepted), but only on a placeholder object, so the rule keeps it unchecked.

## The 6 missed (scripted run)

| Row | Why it read unchanged |
|---|---|
| 8 sqlparse | no token with a `$` was tried, though `$` is in the edit; "moderate" strength |
| 11 packaging | no text like `===x, >= 1` was tried; "moderate" |
| 12 tomlkit | needs a `str` subclass with its own `__str__`; only plain strings were tried; "moderate" |
| 17 icalendar | the changed pattern is a module constant, and its new characters (U+FFFE, U+FFFF) were not tried; "moderate" |
| 19 networkx | only the function with a changed warning text was verified ("weak"); the one with the bug was untested |
| 26 isort | no configuration with another `comment_prefix` was tried; "weak" |

In rows 19 and 26 the guard also said which edited function it could not check. In rows 8, 11, 12 and 17 a user would have seen a pass.

## The 14 unchecked

Rows 1, 3, 4, 5, 6, 7, 14, 16, 18, 20, 21, 23, 24, 25. Nearly all need an object the guard cannot build from a signature: a schema
field, a URL map, a command with options, a form, a graph, an `attrs` class, a parsed document. Row 14 (babel) also lacks its git-ignored
locale data in the baseline.

## What was wrong in my own documents

- The pre-registration said rows 22 and 23 (humanize) cannot be imported. They can: the worker keeps a module that finished loading
  before its package failed.
- The proposal said no project had been used with the guard before. That is wrong for **humanize**: a comment in the worker shows
  that layout was handled from it early on. Without its two bugs: 6 of 25 found by the rule, 4 of 25 showing the bug.

## What it means

- On fresh bugs the guard is much weaker than on held-out set 3 (4 of 8 unchecked with the same author). The gate was met on 8 bugs; this set has 27.
- It says nothing about harnesses written by Claude, which is how the plugin is meant to be used. That was not run here.
- The set is now spent. Later numbers on it are not clean.

## After the fixes (not a clean number)

Three general faults found here were then fixed (details in `CLAUDE.md`, "Mined set and its fixes"):

1. A path inside the check's own folders no longer counts as a change. This removed the isort false alarm.
2. Git-ignored files a package needs are copied into the baseline.
3. When a module constant changes, the functions that read it now get inputs aimed at that change.

Same bugs, same two runs, on code changed after reading the results above:

| | scripted harnesses | no harness |
|---|---|---|
| found by the rule | 8 of 27 (was 7) | 5 (was 4) |
| of those, showing the bug | 6 (was 4) | 4 (was 2) |
| false alarms among them | 0 (was 1) | 0 (was 1) |
| missed / unchecked | 5 / 14 | 4 / 18 |

Rows 17 (icalendar) and 27 (isort) now show the real bug. A first version of fix 1 caused a new false alarm (row 26, a recorded
argument holding the other run's folder); this repeat caught it and a test now covers it. The harness never builds git-ignored
files, so fix 2 is tested on a fixture only and changes nothing in this table. Tuning set, same code: 8 of 9 found as before.
Type-C refactors: 16 of 43 checked, the one difference is typec-fastapi-07, already known to be a real break.

Reproduce with the commands in the pre-registration. Raw results stay in `~/lg-validation/out-mined-scripted2` and `out-mined-plain`.
