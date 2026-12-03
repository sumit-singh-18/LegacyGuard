# Sprint 7.7 real-project check: `/legacyguard:characterize` on arrow 1.4.0 (first day)

Plan: `docs/research/2026-12-sprint7-7-realcheck-plan.md` (plan review PASS round 3; user decisions D1 (b), D2 (a), D3 (a),
D4 (a), D5-D8 (a)). Guard at 5aeb83f. Run on 2026-12-02 on this Mac (macOS arm64, America/Chicago).
This is a check, not a build: no LegacyGuard code or test was changed and nothing was committed. Findings are reported, not
fixed. Raw data: `docs/validation/2026-12-sprint7-7-arrow-results.json`; stdout, snapshots and drivers in
`/private/tmp/claude-501/lg-validation/realcheck-7-7/`.

**Status of the plan:** preconditions, runs 1 to 25, pass modes 1 to 5, S0 to S4, B1 to B8 and the D1 (b) harvest arm are
done. **D3 (the real `!` invocation) is done** (2026-12-02 15:30, see "D3: result" below) and matched T19/R1/R2b.
**The final integrity checks (§6 items 6 and 7) passed after D3.** **D4 (another day) is done** (2026-12-03 12:11, see "D4: result" below): no case failed.

## Headline

- 26 invocations (runs 1 to 25; run 24 is two), one at a time in the frozen order, through the skill's own command line.
  **No overrun, no kill, no crash, no leftover candidate or process, no write outside `tests/legacyguard/`.** The
  longest run took 4.66 s (the overrun bound is 95.1 s; `overhead_s` 0.095 s). The §4.2 contingency was never needed.
- 20 wrote files, 4 wrote nothing (T05, T06, T22, R3), 2 were refused (T13 as a dunder, R2a as hand-edited).
- Every written file passes in modes 1, 2, 4 (importlib) and 5 (non-editable wheel venv), and in S0 to S4 (five hash
  seeds and time zones). Mode 3 (arrow's whole suite with the written files): 1927 passed (1863 + 64), coverage gate met.
- Hand bugs: characterize's tests caught **2 of 8** (B2, B4); arrow's own suite caught 6 of 8 (it also misses B1 and B3).
- Hand read of 73 cases: 39 behaviour, 24 weak, 10 noise, 0 wrong-target.
- **Findings:** 3 bugs in characterize (all medium: F1, F2, F7), 1 medium bug in `/legacyguard:index` (F5, harvest arm),
  4 new limits (F3, F4, F6 medium; F12 low), 4 confirmed limits (F8-F11, low); OK: F13-F15 (safety, pass modes, merges) and F16 (D3, the real `!` run matches).

## Preconditions (§2)

| Item | Result |
|---|---|
| 1. LegacyGuard suite | Run by the coordinator alone after day 1 (DV1), Python 3.12 at 5aeb83f: **976 passed, 11 skipped** in 433 s, matching CLAUDE.md. |
| 2. This repo | `git status --short`: `?? .claude/worktrees/`, `?? .legacyguard/`, `?? docs/research/2026-12-sprint7-7-realcheck-plan.md` (as expected). `.legacyguard/` manifest: 220 files, sha256 and stat lists in `pre/`. Interim check after the first day: identical. |
| 3. SessionStart | Run twice through `session_start.py` (second after adding `python:`). `config.yaml`: `scope: ./`, `language: python`, `mode: guarded`, `frozen: []`, plus the `python:` line; no `source_roots`, no `django_settings`. |
| 4. Interpreter | `target_python` resolves to `envs/arrow-076fd55e/bin/python`, 3.12.16, `arrow` imported from the clone. |
| 5. Arrow suite | 1863 passed, 1 warning in 14.04 s, coverage 99.93%. junit.xml restored, coverage files and `__pycache__` removed; status showed only `.legacyguard/`. `git hash-object` of the 11 tracked `arrow/` files recorded. |
| 6. Harvest | `.legacyguard/harvest.json` absent in the main clone. |
| 7. Overhead | `lg.py --skill status` x3: 0.095, 0.095, 0.150 s; `overhead_s` = 0.095 s. |

## Runs 1 to 25: prediction and result

Wall is the outer time (seconds). Mutants are characterize's own ("catch X of Y").

| Run | ID | Target | Wall | Result | Prediction | Class |
|---|---|---|---|---|---|---|
| 1 | T01 | `arrow/util.py` | 3.62 | 24 cases, 6 of 6 functions; normalize_timestamp 3/6, `Gt -> GtE` survived; dropped 4 disagreed (time readings), 2 NaN in a container | written, >= 4 of 6, boundary mutants survive, < 30 s | OK (F9 limit) |
| 2 | T02 | `util.py::normalize_timestamp` | 1.48 | 6 cases; other 5 blocks byte-identical | merge keeps others | OK |
| 3 | T03 | `DateTimeFormatter._format_token` | 1.65 | 4 cases (None, 'h', '', 'MMMM'), 9/16; no tz-name, `X` or `x` token kept | 10 cases, tz tokens pinned | differs: fewer inputs (F11, limit) |
| 4 | T04 | `DateTimeFormatter.format` | 1.61 | 2 cases on `DateTimeFormatter()`, 1/2; 2 dropped "raised before the function body ran" | method binding | OK |
| 5 | T05 | `api.py::utcnow` | 0.50 | nothing written; "disagreed between runs (time readings)" | nothing written | OK |
| 6 | T06 | `api.py::get` (5 overloads) | 1.58 | nothing written; "none: did not run (59)"; "Dropped inputs: 255 did not run; 6 disagreed" | unknown | **bug (F1)** |
| 7 | T07 | `Arrow.humanize` | 1.87 | 1 case (raise, `locale='klingon'`), 0/16; 7 disagreed "unclassified values", 7 no literal | few inputs, maybe a coarse clock pin | OK (F10 limit); no clock pin |
| 8 | T08 | `Arrow.fromtimestamp` | 1.64 | 2 cases; 7 low-entropy drops; note "no planted bugs (... recompiled on its own)" | written, B7 survives | OK; F7 bug (classmethod) |
| 9 | T09 | `Arrow.shift` | 1.58 | 1 case, `shift(False)` (a no-op) on `Arrow(2013, 2, 2)`, 2/16; no drops | UTC-only self, some "no writable self" drops | mostly as predicted (F11) |
| 10 | T10 | `Arrow.span` | 1.69 | 2 raises; 25 "no literal form: an object inside a value" | raises only | OK |
| 11 | T11 | `Arrow.range` | 1.65 | 1 raise; 2 no literal; 1 "could not be set up (ModuleNotFoundError: No module named 'backports')"; classmethod note | raises only or nothing | OK; F7 |
| 12 | T12 | `Arrow.int_timestamp` (property) | 1.58 | 1 case, 1359763200, 1/1 | written as attribute | OK |
| 13 | T13 | `Arrow.__init__` | 0.18 | "cannot be characterized: a dunder method (D6)" | refused, < 5 s | OK |
| 14 | T14 | `Arrow.dehumanize` | 1.87 | 4 cases (2 returns, 2 raises), 15/16 | returns and raises | OK |
| 15 | T15 | `Arrow.to` | 1.97 | 3 cases ('UTC', '' and '5'), 2/6 | passes, instant only, B8 survives | OK (F8 limit) |
| 16 | T16 | `DateTimeParser.parse_iso` | 2.58 | 5 cases incl. `'2013-02-03T04:05+01:00'`, 10/16 | 10 cases; B4 killed only with a `+hh:mm` input | OK (fewer cases) |
| 17 | T17 | `DateTimeParser._parse_token` (5 overloads) | 2.31 | 1 case reported; **the file gets 6 identical blocks with the same test name** | unknown | **bug (F1)** |
| 18 | T18 | `TzinfoParser.parse` | 1.52 | 2 raises; 33 "no literal form: an object of a library class"; classmethod note | raises only | OK; F7 |
| 19 | T22 | `DateTimeParser._build_datetime` | 0.26 | nothing written: "none: no inputs could be built for its signature" | written, or none (static binding unchecked) | OK; static binding unchecked |
| 20 | T20 | `arrow/locales.py` | 4.66 | 11 cases for 6 of 64 functions; month_abbreviation onwards "not run in this call (time)"; "Time budget hit in: runs" | first 8 functions with inputs; base-class noise | **bug (F2)**; F12 |
| 21 | T19 | `CzechLocale._format_timeframe` | 1.98 | 5 cases, 14/16; merge kept T20's blocks byte-identical | B3 survives | OK |
| 22 | T21 | `arrow/arrow.py` | 4.49 | 10 cases for 4 of 71 (now and utcnow had inputs, 0 cases); fromordinal onwards "(time)"; "Time budget hit in: runs"; T07-T15 blocks gone | first 8; earlier blocks vanish without a note | **bug (F2)**; F3 limit-new (as predicted) |
| 23 | R1 | rerun T19 | 1.98 | allowed; file byte-identical to T19's | allowed, diff recorded | OK (no churn) |
| 24 | R2a / R2b | hand edit, then T19 without / with force | 0.28 / 2.09 | "was edited by hand or not written by characterize here; add force to overwrite it." / rewritten, byte-identical to R1 | refusal, then rewrite | OK |
| 25 | R3 | rerun T05 | 0.50 | same as T05 | stable reason | OK |

Every record digest in `.legacyguard/characterize.json` matched the written file after every run (R2a excepted: the
hand-edited file, as expected).

## Findings

| ID | Class | Severity | Finding |
|---|---|---|---|
| F1 | bug | medium | `@overload` stubs. T17: a `::qualname` merge on `_parse_token` (5 stubs plus the implementation) wrote **6 identical blocks**, each `def test_DateTimeParser___parse_token_returns`; Python keeps only the last (pytest collected 8 cases from the parser file, not 13; flake8 would flag F811). The copies stay through later merges. T06: `api.get` wrote nothing; 255 inputs dropped "did not run", and the row's count (59) does not match the dropped total (255). Cause traced (reviewer): `characterize.py:847` keys every function as `f"{spec['module']}:{s.qualname}"`, so the six symbols' worker results collide; the row note uses one symbol's drops while `report.dropped` sums all six (59 vs 255); `source_order` (line 1060) holds `_parse_token` six times and `order` (line 1104) makes `_blocks_for` write six identical blocks. Evidence: `snap/T17/test_characterize_arrow__parser.py` lines 179-248, `out/T06.txt`; the live parser file under mode 2 gives "8 passed". |
| F2 | bug | medium | Whole-file runs run **at most 6 functions**, not 8, and print "Time budget hit in: runs" / "not run in this call (time)" after 4.5-4.7 s of a 90 s budget. `characterize.py:865-882` (confirmed by the reviewer): `runs_avail = min(SHARE_RUNS_S=30, ...)` and the loop `while (left - import_s) / n < 3 * CALL_LIMIT_S` force n <= floor(30 / 4.5) = 6 whatever the real time, so `MAX_FUNCTIONS` = 8 is unreachable. The same "(time)" note is used for the `MAX_FUNCTIONS` count cap (`characterize.py:815`). Clock readers (Arrow.now, utcnow) used 2 of T21's 6 slots for 0 cases. |
| F3 | limit-new | medium | T21 (whole-file) replaced the file built by T07-T15: humanize, shift, span, range, int_timestamp, dehumanize and to (11 of 15 cases) were removed; the report only says "not run in this call (time)". As predicted. |
| F4 | limit-new | medium | Harvest arm: every method had exactly **40 harvested inputs with a pickled `self`** (the harvest's `MAX_PER_FUNCTION`), all dropped. Methods ended with fewer cases and lower scores than without a harvest: parse_iso 5 -> 3 cases (10/16 -> 7/16), CzechLocale 5 -> 4 (14/16 -> 11/16), dehumanize 4 -> 3 (15/16 -> 12/16). Plain functions gained (T01: 24 -> 26 cases). Cause inferred: harvested items fill the 60-input cap first. |
| F5 | bug | medium | `/legacyguard:index` with arrow's addopts (`--cov=arrow ...`): "Test map: 0 test-function pairs; suite status: ok." (`coverage.db`: 20 file rows, 0 line_bits, 0 contexts). `coverage_map.run_suite` (lines 50-54) runs `coverage run ... -m pytest -q -p no:cacheprovider -p legacyguard_harvest` without `-p no:cov`, in the project root and not sandbox-wrapped (consistent with F6). Cause inferred, not traced: pytest-cov's own coverage likely replaces the outer tracer. Harvest itself worked (158 functions). |
| F6 | limit-new | medium | The same index run rewrote the tracked `junit.xml` and wrote `.coverage` and `coverage.xml` in the developer's tree (CLAUDE.md 7.4 notes that coverage_map runs in the tree; modifying a tracked file is new). Restored before the harvest runs (DV4). |
| F7 | bug | medium | Every classmethod target (fromtimestamp, range, TzinfoParser.parse, utcfromtimestamp, fromdate, strptime: T08, T11, T18, four in T21) got "no planted bugs (the function behaves differently when recompiled on its own)"; no other target did. Cause traced (reviewer): the function text starts at the def line (`mutants.py:670`), so `@classmethod` is lost; `_compile_variant` returns a plain function, the identity call with the classmethod's arguments differs, and `lg_worker.py:3308` returns that reason. Medium (plan §6): every classmethod loses its planted-bug score and greedy selection (cases by outcome class only), and the message points at recompilation, not the missing `cls` binding. Staticmethods need no binding; only classmethods were shown to fail. |
| F8 | limit-confirmed | low | Instant equality hides tz choice and tz identity: B7 and B8 survive (arrow's suite kills both). T08's `fromtimestamp(0)` file shows `-06:00` (this machine) but passes in every zone. |
| F9 | limit-confirmed | low | No boundary inputs without an edit: B1, B3 and characterize's own `Gt -> GtE` / `Lt -> LtE` mutants survive. |
| F10 | limit-confirmed | low | Clock-dependent humanize inputs are dropped as "unclassified values" (known vague label). |
| F11 | limit-confirmed | low | Few inputs: `_format_token` 4 cases, parse_iso 5, shift 1 no-op, humanize 1 raise; the cap of 10 was never reached. |
| F12 | limit-new | low | Methods of the abstract base `Locale` pin errors no real locale raises (AttributeError 'future', IndexError, `''`). As predicted. |
| F13-F15 | OK | - | No overrun, kill, crash, leftover or stray write; all pass modes and S0-S4 pass; merges keep other blocks byte-identical; R1-R3, T13 and T05 behave as specified. |
| F16 | OK | - | D3: the user's real `/legacyguard:characterize` run gives the same output as T19/R1/R2b (apart from hash seeds) and a byte-identical file; Claude's own Skill call is refused (`disable-model-invocation`). |

Not a finding: mode 1 exits 1 on a single file only because of arrow's 99% coverage gate; every case passed.

## Pass modes (§5.1)

Files: the 5 live files (util, formatter, arrow from T21, parser, locales from R2b) and the T15 snapshot of the arrow file,
placed as `tests/legacyguard/test_characterize_arrow__T15.py` and removed afterwards (DV2 explains why the other chain
snapshots were not run separately).

| Mode | util (24) | formatter (6) | arrow (10) | parser (8) | locales (16) | arrow T15 (15) |
|---|---|---|---|---|---|---|
| 1 arrow's config | pass (exit 1: gate) | pass (gate) | pass (gate) | pass (gate) | pass (gate) | pass (gate) |
| 2 no coverage plugin | pass | pass | pass | pass | pass | pass |
| 4 `--import-mode=importlib` | pass | pass | pass | pass | pass | pass |
| 5 wheel venv (non-editable) | pass | pass | pass | pass | pass | pass |

Mode 3 (whole suite, live files present): **1927 passed, 1 warning**, coverage 99.93%, gate met. Mode 5: no "installed
copy?" ImportError; pytest's rootdir insertion put the clone first, as predicted. `-p no:randomly`: not relevant (not
installed).

## Stability (§5.3)

S0 (random seed, TZ unset), S1 (0, UTC), S2 (1, America/Los_Angeles), S3 (4294967295, Asia/Kolkata), S4 (12345,
Australia/Lord_Howe): all 6 files pass in all 5 runs (395 case runs, 0 failures). No case is unstable. The T03 `X`/`x`
risk did not arise (no such case was kept). **D4 (at least one midnight later): done, 395 of 395 again** (see "D4: result").

## D4: result (another day, 2026-12-03)

Run 2026-12-03 12:11:43 to 12:11:50 CST, one local midnight after the day-1 stability runs (2026-12-02), with
`realcheck-7-7/d4.py` (the §5.3 loop of `passmodes.py`, junit files `junit/D4_*`, output `d4.json`).

- **Integrity first:** clone HEAD still `2c1f5185...`; `git status --porcelain` shows only `?? tests/legacyguard/`
  (plus the ignored `.legacyguard/`), as after day 1; all 5 live written files match
  `pre/live_files_after_day1.sha256` (the locales file against its post-D3 value, which is the same bytes); all 89
  snapshots match `pre/snapshots_day1.sha256`; the venv imports arrow 1.4.0 from the clone and pytest 9.2.0 on Python
  3.12.16. Nothing was purged and nothing rebuilt.
- **Runs:** S0 to S4 on the same 6 files (5 live plus the T15 snapshot placed as in §5.1), mode 2, one pytest at a
  time: **395 case runs, 395 passed, 0 failed** (day 1: 395 of 395). No case is unstable across the two days.
- **After:** the placed T15 file removed, `git status` unchanged, the 5 live files still match their hashes.
- **Still not reached** (§7): the year boundary (2027-01-01, "N years ago" texts) and the local DST change
  (2027-03-14). A one-day rerun cannot reach either.

## Hand-planted bugs (§4.4)

All 8 applied with exactly one match, `ast.parse` ok, reverted with `git diff --quiet arrow/` clean, bytecode disabled and
redirected, snapshot copies removed. Reference: arrow's suite with `--ignore=tests/legacyguard` (base 1863).

| Bug | Function | Test file | Characterize's cases | Predicted | Result | Characterize's own mutants | Arrow suite |
|---|---|---|---|---|---|---|---|
| B1 `>` to `>=` | normalize_timestamp | T02 | 6 | survives | survived | 3/6 (`Gt -> GtE` survived) | 1863 passed (misses it) |
| B2 `/= 1001` | normalize_timestamp | T02 | 6 | killed if ms input | **killed** (c0, 1591161115194) | 3/6 | 3 failed |
| B3 `<= 3` | CzechLocale._format_timeframe | T19 | 5 | survives | survived | 14/16 | 1863 passed (misses it) |
| B4 `"Z"` | parse_iso | T16 | 5 | killed only with `+hh:mm` | **killed** (c1, `+01:00`) | 10/16 | 10 failed |
| B5 `< 11` | humanize | T07 | 1 (raise only) | survives or no cases | survived | 0/16 | 1 failed |
| B6 `MM` unpadded | _format_token | T03 | 4 (no `MM` case) | killed if `MM` month < 10 | survived | 9/16 | 4 failed |
| B7 tz to UTC | fromtimestamp | T08 | 2 | survives | survived | none (F7) | 1 failed |
| B8 no astimezone | to | T15 | 3 | survives | survived | 2/6 | 5 failed |

Every result matches its prediction. Characterize: 2 of 8; arrow's suite: 6 of 8.

## Harvest arm (D1 (b))

Own clone (`repos/arrow-076fd55e-harvest`, same sha) and venv. `/legacyguard:index` took 30.95 s: "Indexed: 21 files ...
Test map: 0 test-function pairs; suite status: ok." (F5, F6); `harvest.json` 1.38 MB, 158 functions.

| Target | Main arm | Harvest arm |
|---|---|---|
| T01 util.py | 24 cases, 6/6 fns; dropped 4 disagreed, 2 NaN | 26 cases; validate_ordinal 5/5, iso_to_gregorian 15/16; dropped 4 pickled, 3 disagreed, 1 NaN |
| T07 humanize | 1 case, 0/16; 7 disagreed, 7 no literal | 1 case on `Arrow(2013, 2, 2)`, 0/16; 40 pickled self, 3 disagreed |
| T09 shift | 1 case, 2/16 | same; 40 pickled self |
| T14 dehumanize | 4 cases, 15/16 | 3 cases, 12/16; 40 pickled self |
| T16 parse_iso | 5 cases on `DateTimeParser('en-us')`, 10/16 | 3 cases on `DateTimeParser('fr')`, 7/16; 40 pickled self |
| T19 CzechLocale | 5 cases, 14/16 | 4 cases, 11/16; 40 pickled self |

All six ran in under 3.6 s, clean. The pickled-self drops show up as predicted, and they cost cases (F4). One extra
mode-2 run of each harvest file passed (DV5).

## Hand read (§5.4)

73 cases read (all of T03, T07, T08, T15, T18 and T20; others by the position rule), one mark each. Per-case marks are in
the results JSON (`hand_read.cases`, 73 entries). T21's two `fromtimestamp` cases are marked separately: `fromtimestamp(0)`
weak (instant equality only), `tzinfo='int'` behaviour (tz string parsed).

| File | Read | Behaviour | Weak | Noise | Wrong-target |
|---|---|---|---|---|---|
| util (T01/T02) | 20 | 14 | 6 | 0 | 0 |
| formatter (T03/T04) | 6 | 2 | 4 | 0 | 0 |
| arrow chain (T07-T15) | 15 | 6 | 8 | 1 | 0 |
| arrow file-level (T21) | 10 | 6 | 2 | 2 | 0 |
| parser (T16-T18) | 7 | 5 | 1 | 1 | 0 |
| locales (T20, T19) | 15 | 6 | 3 | 6 | 0 |
| **Total** | **73** | **39** | **24** | **10** | **0** |

Weak cases are mostly no-op returns (`validate_bounds` -> None, `shift(False)`), wrong-type raises, and instant equality
after tz conversion. Noise is base-class `Locale` errors (6) and standard-library messages (`ZoneInfo keys must be
normalized ...`, `time data ... does not match format`) that may change with the Python version (4).

## Deviations

- DV1: §2 item 1 (LegacyGuard's suite) was not run by the implementer, per the brief; the coordinator ran it alone after
  day 1 on Python 3.12 at 5aeb83f: 976 passed, 11 skipped in 433 s.
- DV2: pass modes and S0-S4 ran the T15 snapshot, not each T07-T14 snapshot (their blocks are byte-identical inside T15),
  and not the T19 and R1 snapshots (byte-identical to the live locales file).
- DV3: `.pytest_cache` (from modes 1 and 3) deleted from the clone; not in the plan's cleanup list.
- DV4: the index run's changes in the harvest clone were recorded, then restored, before the harvest characterize runs.
- DV5: additions: harvest overhead (0.094 s), one mode-2 run per harvest file, an interim day-1 integrity check.
- DV6: run 24 is recorded as R2a and R2b.
- DV7: bug runs placed snapshots as `<stem>__<Tnn>_<Bn>.py`.
- DV8: guard venv paths and mtimes recorded before D3 (`pre/guard_venvs_before_D3.txt`), so D3's venv can be identified.
- DV9: D3 took two attempts. In the first (14:34) the user typed `date ..., then /legacyguard:characterize ...` as one
  `!` shell line (the coordinator's step 5 was ambiguous), so `date` failed and characterize never ran; Claude in that
  session then tried the Skill tool and was refused ("cannot be used with Skill tool due to disable-model-invocation"),
  which confirms the developer-only design. The second attempt (15:30, the same session resumed with `--continue`) is the
  D3 result. The output was read from that session's local transcript, not copied by hand; the start/end `date` times
  were not taken in the second attempt (steps 5 and 6 of the D3 steps were not done in-session), so D3's wall time is
  unmeasured: at most about 5.7 s (the turn's `turn_duration` record, 5691 ms ending 21:31:00.032Z, which includes the
  `!` command and Claude's reply); characterize had finished by 21:30:57.0Z, when the expanded skill output is recorded.

No target, prediction or bug was changed after a result was seen.

## Unchecked

which guard venv the real `!` run used (D3: no new venv, mtimes unchanged; access times inconclusive); the static binding (T22 had
no inputs); Linux bubblewrap; pytest-django, `python_files = *.py`, xdist and randomly; characterize inside an
importlib-mode project; the R4-1 header during verification without an editable install; Pythons other than 3.12.16;
fresh clones and CI without `characterize.json`; lock contention; the 2027-01-01 year boundary and the 2027-03-14 DST
change; what stdout does not print (per-input drop causes, per-function drop counts beyond the top 3, survivors beyond 3,
phase timings); other machines; pass modes, stability and hand bugs on the harvest arm's files; the sample size of 8
hand bugs.

## Candidate follow-ups (for the user to choose)

1. F1: group `@overload` symbols under one function (use only the implementation) in `_functions`/`run`, so a merge
   writes one block and api.get gets inputs.
2. F2: make the run-phase cut time-driven (or say "function cap" instead of "time" when the real clock was not hit), and
   reconsider the 3 x 1.5 s reservation that caps whole-file runs at 6 functions.
3. F3: when a whole-file run drops blocks that were in the file, name them in the report.
4. F4: leave pickled-self harvest items out before the 60-input cap in characterize.
5. F5/F6: run the coverage map with `-p no:cov` (and a junit path outside the tree), or report "0 pairs" as a problem.
6. F7: keep the classmethod binding when recompiling for planted bugs (staticmethods need none).

## D3: result (2026-12-02)

Claude Code 2.1.334, `claude --plugin-dir /Users/sumit/Documents/LegacyGuard/repo/legacyguard`, cwd the main clone.
SessionStart re-baselined `.legacyguard/` (new session id `b73e787e-...`, start-up context "LegacyGuard is active. Scope:
./. Mode: guarded."). `!echo $CLAUDE_PLUGIN_DATA` printed an empty line (the shell's env). Guard venvs before and after:
no new folder under `~/.claude/plugins/data/`, no mtime changed (`~/.cache/legacyguard/venv` Nov 5 23:11; the three
plugin-data venvs Nov 5-6), so no venv was built. "Before" is `pre/guard_venvs_before_D3.txt` plus the user's in-session
`stat` at 20:33 and 20:34 (first attempt); "after" was taken by the coordinator outside the session at 15:33:38 local
(21:33:38Z), not in-session; which one the skill's `!` used is not shown by these times.

Output of `/legacyguard:characterize arrow/locales.py::CzechLocale._format_timeframe`, typed by the user:

```
Wrote tests/legacyguard/test_characterize_arrow__locales.py: 5 cases for 1 of 1 functions; they pass under pytest
(sandboxed: sandbox-exec, throwaway folder clone (clonefile) of 56 files, 1015 KB, in 0.02 s; hash seeds B=3544710773 C=512668664 pytest=1950924306).
  CzechLocale._format_timeframe  5 cases on CzechLocale(): 2 outcome classes; catch 14 of 16 planted bugs (survived: `Lt -> LtE`; `0 -> 1`)
These tests pin current behaviour, not correct behaviour. Review them before committing.
```

Comparison: the same line as T19, R1 and R2b (5 cases, 2 outcome classes, 14 of 16, the same two survivors); only the
hash seeds differ (and T19's clone read 1016 KB). The written file is byte-identical to the D3-pre snapshot (sha256
`325798c2...`), rewritten by `os.replace` (mtime 15:30:56); `characterize.json` unchanged (`9e4130f5...`). So the real
`!` path gives the same result as the driver's `lg.py --skill characterize` line. Classed OK (F16).

**Final integrity checks (§6 items 6-7), after D3:** the clone's `git hash-object` of every tracked `arrow/` file matches
`pre/arrow_hash_object.txt`; `git diff --quiet HEAD` (whole tree) is quiet and `git status` shows only
`tests/legacyguard/`; all five live written files match `pre/live_files_after_day1.sha256` (the locales file's post-D3
sha256 is the same bytes); every snapshot matches `pre/snapshots_day1.sha256`; this repo's `.legacyguard/` sha256
manifest is identical to `pre/lg_manifest_sha.txt`; no `_lgcandidate_*` file and no process naming the clone; this
repo's `git status` shows only the docs of this check and the plan. D4 compares every file against
`pre/live_files_after_day1.sha256`.

## D3: steps for the user (done; kept for the record)

The D3-pre snapshot is taken: `/private/tmp/claude-501/lg-validation/realcheck-7-7/snap/D3-pre/`
(`test_characterize_arrow__locales.py` sha256 `325798c2...e4e97`, the same bytes as R2b; `characterize.json`
`9e4130f5...3ab3a7`). Nothing else should run in the clone until D3 is done. The exact steps are in the coordinator's
report and repeated here:

1. In a terminal: `cd /private/tmp/claude-501/lg-validation/repos/arrow-076fd55e`
2. Start: `claude --plugin-dir /Users/sumit/Documents/LegacyGuard/repo/legacyguard`
3. Wait for SessionStart to finish: the "SessionStart hook" status line disappears and the prompt accepts input (a new
   guard venv may be built first; this can take minutes). Check: `!grep -o '"session_id": "[^"]*"' .legacyguard/session.json`
   must show a new id (not `realcheck-7-7`).
4. Type `!echo $CLAUDE_PLUGIN_DATA` and note the line it prints (an empty line is a result too). This shows the shell's
   env, which may differ from what the skill's `!` sees, so also type
   `!stat -f '%m %Sm %a %Sa %N' ~/.cache/legacyguard/venv ~/.claude/plugins/data/*/venv ~/.claude/plugins/data/*/venv/bin/python`
   and `!ls -d ~/.claude/plugins/data/*`. Before-D3 values: `pre/guard_venvs_before_D3.txt` (`~/.cache/legacyguard/venv`
   Nov 5 23:11; plugin data folders `legacyguard-inline`, `legacyguard-legacyguard`, `legacyguard-turnback-lab`). A new
   folder or a newer mtime shows a venv D3 built or rebuilt. Using an existing venv does not change its mtime; the
   access time of its `bin/python` (`%a`, if access times are kept on this volume) or a SessionStart install message is
   the sign of which one was used, and with neither, which venv was used stays unknown.
5. Type `!date +%H:%M:%S`, then `/legacyguard:characterize arrow/locales.py::CzechLocale._format_timeframe`, and after
   the output appears `!date +%H:%M:%S` again.
6. After the output, run the `stat` and `ls` lines of step 4 again.
7. Copy back: the whole characterize output, both times, the `CLAUDE_PLUGIN_DATA` line, both `stat`/`ls` outputs, the session-id line, any
   LegacyGuard message shown at start-up, and `claude --version`. Then `/exit`. Do not commit or edit anything there.
