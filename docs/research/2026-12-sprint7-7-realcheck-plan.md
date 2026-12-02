# Sprint 7.7 real-project check plan: `/legacyguard:characterize` on arrow

Researcher agent, 2026-12-02, LegacyGuard main at 5aeb83f ("Docs: 3.10 venv recreated; 976 passed on 3.10 locally").
**Check plan only: no build, no fix, no commit, and no characterize run has been done yet.** The targets, their run
order, the hand-planted bugs, the contingency rules and the predictions below are frozen before any characterize run.
Findings from the check are reported. Fixing any of them is a separate build, and the user decides on it.

**Plan review: PASS round 3 (2026-12-02).** **User decisions (2026-12-02):** D1 (b) both arms; D2 (a); D3 (a), the
user runs the real `!` invocation and is walked through each step (the coordinator gives the exact commands when the
rest is done); D4 (a) rerun S0-S4 at least one midnight later; D5 (a); D6 (a); D7 (a); D8 (a).
**Coordinator note folded in from the round-3 review (optional item):** D3 rewrites the locales file before D4. D4
compares the locales file against the sha256 taken **after D3**; every other file against the values taken after the
first-day runs. The D3-pre snapshot stays the basis for the D3-vs-T19/R1 comparison only.

## 0. Reviewer corrections

### Round 1 (reviewer, 2026-12-02): REVISE. Every item is folded into the body.

- R1-1 Snapshots are not run from `snap/<Tnn>/`: the header's `_ROOT = parents[2]` would point outside the clone and
  raise a false "installed copy?" error. Snapshots are copied back into `$C/tests/legacyguard/` under a distinct name,
  run there, then removed (§5.1, §6 item 6).
- R1-2 The editable install (`arrow.pth`) puts the clone on `sys.path` in every process of the main venv. The harvest
  arm gets its own venv with its own editable install. Pass mode 5 runs the written files in a venv with arrow installed
  non-editable, as tox does (§1, §5, §9 D1).
- R1-3 Every shared output file and its chain is listed (§4.1). T20 now runs before T19, so T19 merges into T20's file
  and R1 is a true rerun of the same file state.
- R1-4 A frozen contingency for a refused `::qualname` merge (§4.2).
- R1-5 B3 and B7 are anchored to the enclosing function, with exactly one match inside the slice (§4.4).
- R1-6 Each hand bug names the exact test file version it is run against. Bytecode is protected. The reference runs of
  arrow's suite do not touch tracked files (§4.4, §5.1).
- R1-7 The results schema records only what stdout prints. The gaps are listed in §7 (§5.2).
- R1-8 A measurable overrun threshold: startup overhead is measured and a tolerance stated (§3, §6).
- R1-9 Orphan processes after a 120 s kill are cleaned up before the next target (§3).
- R1-10 Predictions for T10, T11, T18, T20 and T21 corrected against the code (§4.3).
- R1-11 Bookkeeping: the git-status baseline includes this plan file, there is a concrete check of this repo's
  `.legacyguard/`, the stability run counts agree, and S0 runs with TZ unset (§2, §5.3, §6).
- R1-12 D3 and D4 now fix their environment and comparison basis (§9).
- R1-13 A staticmethod target, T22 `DateTimeParser._build_datetime`, added to the parser chain (§4.3).
- Also folded in: no command may run with cwd `$W/repos` (§3); the optional T03 `X`/`x` and T19/B3 precision notes
  (§4.3, §4.4).

### Round 2 (reviewer, 2026-12-02): REVISE. All round-1 items confirmed. Every item is folded into the body.

- R2-1 Deleting B4's line leaves `if has_tz and ":" in time_parts[1]:` with an empty body. `parser.py` then fails to
  import, and every test would "kill" B4 for the wrong reason. B4 now **replaces** the line with `tz_format = "Z"` at
  the same indentation (checked: `ast.parse` succeeds). The driver runs `ast.parse` on every bugged file before
  running anything, and a syntax error is recorded as a broken bug, never a kill (§4.4).
- R2-2 The B1 to B8 reference runs of arrow's suite add `--ignore=tests/legacyguard`, so characterize's files are not
  collected and the base count stays 1863 (§4.4).
- R2-3 The clone integrity check uses the working-tree content, not index blob ids. It records `git hash-object` of
  every tracked `arrow/` file, and at the end compares those values and runs `git diff --quiet HEAD -- arrow/`
  (§2 item 5, §6 item 7).
- Optional items done: the §2 item 3 SessionStart command also uses `env -u CLAUDE_PLUGIN_DATA`, as §3 does. D1 (b)
  says where the harvest arm sits in the sequence (§8 order) and adds `.legacyguard/` to the harvest clone's
  `.git/info/exclude`, as `ensure_clone` does.

## Sources read

- **LegacyGuard docs:** CLAUDE.md "Sprint 7.7" and its limits; docs/research/2026-11-sprint7-7-plan.md; docs/HANDOFF.md
  "Known open follow-ups".
- **LegacyGuard code:** `legacyguard/guardlib/characterize.py`; `legacyguard/scripts/lg_more.py::cmd_characterize`;
  `legacyguard/scripts/lg.py`; `legacyguard/skills/characterize/SKILL.md`; `tools/validate.py` (`ensure_clone`, `_slug`,
  `ensure_setup`, `preflight`); `guardlib/bootstrap.py`; `guardlib/projects.py`; `guardlib/config.py::target_python`;
  `guardlib/autosetup.py`; `guardlib/pytestgen.py::header`; `scripts/session_start.py`;
  `runner/affected_tests.py::run_cases`; `indexer/coverage_map.py::clean_env`; `runner/lg_codec.py` (datetime
  encoding); `runner/lg_worker.py` (frozen clock anchor, bindings).
- **Arrow:** `arrow/*.py`, `tests/conftest.py`, `tox.ini`, `requirements/*.txt`.

**Why arrow is hard for characterize:**
- Almost every value is a `datetime` with a `tzinfo`.
- Many functions read the clock or the local timezone.
- The main class keeps its state in one attribute (`Arrow._datetime`).
- The regex parser and `api.get` have `@overload` stubs that share one qualname.
- The locale tables are 6,652 lines in one file.
- The test fixtures build `self` from `Arrow.utcnow()`.

## 1. Setup (done on 2026-12-02 and recorded here)

| Item | Value |
|---|---|
| Project | arrow, https://github.com/arrow-py/arrow, Apache-2.0 |
| Pinned tag | `1.4.0` (newest release tag on 2026-12-02; `git ls-remote --tags`) |
| Commit | `2c1f5185ad66bf3b1cf8c0812f4b4fe65ac46656` (2025-10-18, "Bump release CI flow to use Python 3.14") |
| Workdir `$W` | `/private/tmp/claude-501/lg-validation` (the workdir of the earlier validation runs; `tools/validate.py` layout) |
| Clone `$C` | `$W/repos/arrow-076fd55e` (`validate._slug` of the URL), detached at the tag, `.legacyguard/` added to `.git/info/exclude` as `ensure_clone` does |
| Main venv | `$W/envs/arrow-076fd55e` (the `ensure_setup` path). arrow is installed **editable**: `site-packages/arrow.pth` puts `$C` on `sys.path` in every process of this venv |
| Target Python | 3.12.16 (`/opt/homebrew/bin/python3.12`; arrow's tox lists 3.8 to 3.14) |
| Guard's own Python | `~/.cache/legacyguard/venv` 3.12.16. `python3` on `PATH` (non-interactive) is 3.15.2 (`/Library/Frameworks/.../3.15/bin/python3`), and `lg.py` re-executes into the guard venv |
| Machine | macOS arm64 (Darwin 27.2.0), local TZ America/Chicago (CST, -06:00) |

Exact commands (already run):

```sh
W=/private/tmp/claude-501/lg-validation
git clone --quiet --no-hardlinks https://github.com/arrow-py/arrow $W/repos/arrow-076fd55e
cd $W/repos/arrow-076fd55e && git checkout --quiet --detach 1.4.0 && printf '\n.legacyguard/\n' >> .git/info/exclude
/opt/homebrew/bin/python3.12 -m venv $W/envs/arrow-076fd55e
E=$W/envs/arrow-076fd55e/bin/python
$E -m pip install -q --upgrade pip
$E -m pip install -q -r requirements/requirements-tests.txt
$E -m pip install -q -e .
```

Resolved versions: pytest 9.2.0, pytest-cov 7.1.0, pytest-mock 3.17.0, coverage 7.18.0, python-dateutil 4.0.0,
pytz 2025.2, tzdata 2026.6, dateparser 1.5.1, simplejson 3.20.2, regex 2026.11.30, tzlocal 5.4.5, pre_commit 4.7.0.
pytest-xdist and pytest-randomly are **not** installed. So characterize's `-p no:xdist` path is not exercised, and
`-p no:randomly` does not apply.

Two more venvs are made later, from PyPI only and with the same requirement file:
- **Wheel venv** (pass mode 5): `$W/envs/arrow-076fd55e-wheel`, with `pip install -r requirements/requirements-tests.txt`
  and then `pip install .`. This is a non-editable install from `$C` at the pinned sha, as tox does. It is made only
  after every characterize run, so it cannot affect them.
- **Harvest venv** (only with D1 (b)): `$W/envs/arrow-076fd55e-harvest`, with the same requirements plus
  `pip install -e <harvest clone>`. The harvest arm never imports the main clone's arrow.

**Arrow's own suite at the pin:**
- `$E -m pytest -q -p no:cacheprovider` from the clone root ran **1863 passed, 1 warning in 14.35 s** (wall 14.9 s).
- Coverage was 99.93%, so the `--cov-fail-under=99` gate passed.
- The warning is a DeprecationWarning for `dateutil.zoneinfo` from `tests/utils.py:5`.
- Without the coverage plugin (`-p no:cov -o addopts=""`) the suite takes 3.08 s with the same count.
- The run rewrote the tracked `junit.xml` and wrote `.coverage` and `coverage.xml`. They were restored
  (`git checkout -- junit.xml`) and deleted, and `git status --short --ignored` was then clean.

**Arrow's pytest config is relevant to characterize.**
- `tox.ini [pytest] addopts = -v --cov-branch --cov=arrow --cov-fail-under=99 --cov-report=term-missing
  --cov-report=xml --junitxml=junit.xml -o junit_family=legacy`, and `run_cases` runs under it.
- Addopts come before the command line, so characterize's own `--junitxml` and `-o junit_family=xunit2` win.
- Every candidate run will also miss the 99% coverage gate and exit 1. Characterize judges per case from junit and
  treats only exits 2/3/4 as collection failures, so this should not matter. The check confirms it.

## 2. Preconditions before the first characterize run

1. **LegacyGuard's own suite** at the guard commit, run alone: `.venv-dev/bin/python -m pytest -q` from the repo. The
   expected result is about 976 passed and 11 skipped (CLAUDE.md). If it fails, record that and stop.
2. **This repo's state:** record `git -C <repo> status --short`. Expected now: `?? .claude/worktrees/`, `?? .legacyguard/`,
   `?? docs/research/2026-12-sprint7-7-realcheck-plan.md`. Also record a manifest of this repo's `.legacyguard/`: every
   file's path, size, mtime and sha256, made with `find <repo>/.legacyguard -type f -print0 | xargs -0 shasum -a 256`
   plus `find ... -exec stat -f '%N %z %m' {} +`, both sorted, and saved under `$W/realcheck-7-7/`. The same manifest
   is made at the end, and the two must be identical.
3. **Guard state in the clone**, made through the real SessionStart hook script, so autosetup writes the config:
   ```sh
   R=/Users/sumit/Documents/LegacyGuard/repo; C=$W/repos/arrow-076fd55e
   echo '{"hook_event_name":"SessionStart","cwd":"'$C'","session_id":"realcheck-7-7","source":"startup"}' \
     | (cd $C && env -u CLAUDE_PROJECT_DIR -u CLAUDE_PLUGIN_DATA CLAUDE_PLUGIN_ROOT=$R/legacyguard \
          python3 $R/legacyguard/scripts/session_start.py)
   echo "python: $W/envs/arrow-076fd55e/bin/python" >> $C/.legacyguard/config.yaml
   # second SessionStart (same JSON) so the baseline and index are rebuilt with the python: key in place
   ```
   Record the written `config.yaml`. Expected: `scope: ./`, no `source_roots`, no `django_settings`. The `python:` key is
   the documented route (D-026, `target_python`) for a venv outside the project. A `.venv` symlink in the clone would
   also work but would add an untracked file.
4. **Target interpreter:** check it the way `validate.preflight` does. It must resolve to the main venv and report
   3.12.16.
5. **Arrow's suite again,** once (expected 1863 passed). Then restore `junit.xml`, delete the coverage files and
   `__pycache__` folders, and check that `git status --short --ignored` lists only `.legacyguard/`. Record the
   working-tree content id of every tracked file under `arrow/`: `git ls-files -z arrow/ | xargs -0 git hash-object`,
   saved with the paths. Index blob ids (`git ls-files -s`) are not used, because they do not change when the working
   tree is edited.
6. **No harvest in the main arm:** `.legacyguard/harvest.json` must be absent. That is the state a developer has right
   after SessionStart. The harvest arm is D1.
7. **Startup overhead** for the overrun rule (§6): time `python3 $R/legacyguard/scripts/lg.py --skill status` three
   times from `$C`, measured the same way as the targets (outer wall time), and keep the median as `overhead_s`.

## 3. How each target is run

The real `!` line in `skills/characterize/SKILL.md` is
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lg.py" --skill characterize "$target" "$force" 2>&1`.
- `lg.py` finds the project from `CLAUDE_PROJECT_DIR`, or else from the cwd (`projects.for_command`).
- `PLUGIN_ROOT` comes from the script's own path.
- The guard venv comes from `CLAUDE_PLUGIN_DATA`, or else `~/.cache/legacyguard`.
- With `--skill`, every refusal is printed and the exit code is 0.

The check runs exactly that line, one target at a time, in the frozen run order (§4.1):

```sh
cd $C && env -u CLAUDE_PROJECT_DIR -u CLAUDE_PLUGIN_DATA CLAUDE_PLUGIN_ROOT=$R/legacyguard \
  python3 "$R/legacyguard/scripts/lg.py" --skill characterize "<target>" "" 2>&1
```

**Rule:** no command of this check runs with cwd `$W/repos` or `$W`. `$W/repos/` also holds other projects' clones, and
SessionStart or `projects.for_command` started there would set up or pick those (`start_children`). Every command runs
with cwd `$C` (or the harvest clone), `$W/realcheck-7-7/`, or the LegacyGuard repo.

A small driver script does the following for each target. It is kept in `$W/realcheck-7-7/`, outside both
repositories, and never committed.

- It starts the line above with `subprocess.Popen(..., start_new_session=True)` and measures **outer wall time** with
  `time.monotonic()` from before the start to the exit. The outer time includes the venv re-exec, which characterize's
  internal 90 s clock (`lg_more._STARTED`) does not count.
- It kills the process group at **120 s**, as the skill's `!` would be killed at 2 minutes (D8). After a kill,
  `os_sandbox.run` children run in sessions of their own (`start_new_session=True`, `runner/os_sandbox.py`), so they
  are not in the killed group. The driver then lists every process whose arguments contain `$C` (`pgrep -f`), kills
  them with SIGKILL, and waits until none is left (polling for up to 30 s) before the next target. It records the pids
  it killed.
  - A `_lgcandidate_*` file left after a kill is recorded as a consequence of the kill (SIGKILL skips the `finally` that
    deletes it), noted as a usability finding of the real `!` timeout, and deleted before the next target. It is not an
    independent bug.
- It saves stdout verbatim to `$W/realcheck-7-7/out/<Tnn>.txt`.
- After each run it copies every `tests/legacyguard/test_characterize_*.py` to `$W/realcheck-7-7/snap/<Tnn>/`, and
  records the sha256 of each file and the `.legacyguard/characterize.json` entry.
- It records `git status --porcelain --ignored` of the clone. Anything outside `tests/legacyguard/` and `.legacyguard/`
  is a finding.
- It records `ls tests/legacyguard/` (no `_lgcandidate_*` left behind) and `pgrep -f $C` (nothing still running).

Nothing runs in parallel: no two characterize runs, and no pytest of arrow or of LegacyGuard at the same time as
another run.

**Phase timings are not printed.** `render_report` does not show `Report.timings`. The check records only the outer
wall time, the `Time budget hit in:` line and the `not run in this call (time)` notes. It does not import characterize
in-process to read the timings, because that would be a second run with other seeds.

## 4. Frozen targets

### 4.1 Run order and shared output files

The output file is `tests/legacyguard/test_characterize_<path parts joined by __>.py`. Targets in one source file share
it. A later `::qualname` run merges into the file (other blocks are kept and re-run), and a file-level run regenerates
it. The **run order** is frozen as follows. IDs are names, not positions.

| Run | ID | Output file | Effect on the file |
|---|---|---|---|
| 1 | T01 `arrow/util.py` | `..._arrow__util.py` | creates (file-level) |
| 2 | T02 `util.py::normalize_timestamp` | same | `::qualname` merge into T01's file |
| 3 | T03 `formatter.py::DateTimeFormatter._format_token` | `..._arrow__formatter.py` | creates |
| 4 | T04 `formatter.py::DateTimeFormatter.format` | same | merge into T03's file |
| 5 | T05 `api.py::utcnow` | `..._arrow__api.py` | creates, or nothing written (expected) |
| 6 | T06 `api.py::get` | same | creates, or merges if T05 wrote |
| 7 | T07 `arrow.py::Arrow.humanize` | `..._arrow__arrow.py` | creates |
| 8-15 | T08 fromtimestamp, T09 shift, T10 span, T11 range, T12 int_timestamp, T13 `__init__`, T14 dehumanize, T15 to | same | each merges into the previous state (T13 is refused before any write) |
| 16 | T16 `parser.py::DateTimeParser.parse_iso` | `..._arrow__parser.py` | creates |
| 17 | T17 `parser.py::DateTimeParser._parse_token` | same | merge |
| 18 | T18 `parser.py::TzinfoParser.parse` | same | merge |
| 19 | T22 `parser.py::DateTimeParser._build_datetime` | same | merge |
| 20 | T20 `arrow/locales.py` | `..._arrow__locales.py` | creates (file-level) |
| 21 | T19 `locales.py::CzechLocale._format_timeframe` | same | merge into T20's file |
| 22 | T21 `arrow/arrow.py` | `..._arrow__arrow.py` | regenerates the file T07 to T15 built (file-level) |
| 23 | R1 rerun of T19 | `..._arrow__locales.py` | merge into the identical state T19 left (a true rerun) |
| 24 | R2 hand edit, then T19 without and with `force` | same | refusal, then rewrite |
| 25 | R3 rerun of T05 | `..._arrow__api.py` | as in run 5 |

Designated merge tests: T01 to T02, T03 to T04, T16 to T17 to T18 to T22, T20 to T19, and the T07 to T15 chain.

### 4.2 Contingency for a refused merge (frozen now; not a deviation under §6 item 2)

`_finish_file` refuses a `::qualname` merge when any kept block of another function fails now, unless `force` is
given. If a merge is refused for that reason ("kept tests of other functions fail now: ..."):
1. That output is recorded as the target's result (status `refused_kept_failing`, with the names and counts quoted).
2. The existing output file is moved to `$W/realcheck-7-7/snap/<Tnn>-pre/` (its sha256 recorded), and the
   `.legacyguard/characterize.json` entry is left as it is.
3. The same target is rerun once, isolated (no file there), as `<Tnn>-iso`. Its output is the target's measured result
   for cases, drops and mutants.
4. The chain continues from whatever the isolated rerun left. A later merge refused again follows the same rule.

This is the only rerun allowed outside R1 to R3. A merge refused for another reason (hand-edited, a `target=`
collision) is recorded and not rerun.

### 4.3 Targets, reasons and predictions

"Expect" is the prediction written now. A result that differs from it is not a finding in itself. It is classified by
the rules in §6. "The first 8" for a file-level run means **the first 8 functions that have inputs, in source order**
(`len(fns) >= MAX_FUNCTIONS` counts only functions that got inputs).

| ID | Target | Category | Why it is in | Expect |
|---|---|---|---|---|
| T01 | `arrow/util.py` | file-level, plain functions | Small, clean whole-file run with 6 functions, under the cap. `next_weekday` takes a `date` and returns a dateutil `rrule` datetime. `normalize_timestamp` has `>`/`<` boundaries on module constants. | Written. Cases for at least 4 of 6 functions. `normalize_timestamp` boundary mutants (`>` to `>=`) survive (known limit: no guard values without an edit). Wall time under 30 s. |
| T02 | `arrow/util.py::normalize_timestamp` | `::qualname` merge | Merge into an existing characterize file. The other 5 blocks are kept and re-run. | Written. The other functions' blocks are byte-identical to T01's. The report row names only this function. |
| T03 | `arrow/formatter.py::DateTimeFormatter._format_token` | method, datetime argument, branchy | About 40 token branches. `dt` arrives as an aware datetime, and the codec writes it as `isoformat`, so the tzinfo becomes a fixed offset (`ZZZ`/`tzname` tokens change meaning). `X`/`x` call `dt.timestamp()`, which on a **naive** datetime depends on the local TZ. | Written, 10 cases (cap). Tz-name tokens pinned on a fixed-offset zone. Many mutants survive. If an `X` or `x` case with a naive `dt` is kept, it fails in S1 to S4 (TZ-dependent pin, a finding). |
| T04 | `arrow/formatter.py::DateTimeFormatter.format` | method whose first parameter is named `cls` (not a classmethod) | Tests binding detection. Calls a regex `sub` with a lambda. | Written with method binding on `DateTimeFormatter()`. If it is treated as a classmethod, that is a finding. |
| T05 | `arrow/api.py::utcnow` | clock reader, no parameters | Pure clock read with an Arrow result. | Nothing written. The note names a clock disagreement or the low-entropy rule. Any written case is a bug. |
| T06 | `arrow/api.py::get` | `@overload` x5 plus the implementation, same qualname (6 symbols) | `_functions` and `run` match by qualname, so all 6 symbols match. | Unknown. One coherent `get` block is OK. Duplicate report rows, mixed inputs from stub signatures, or a crash is a finding. With no arguments it reads the clock, and those inputs should be dropped. |
| T07 | `arrow/arrow.py::Arrow.humanize` | clock reader with an optional `other` | With `other=None` it reads `datetime.now(utc)`. Frozen clock 2024-01-15; today 2026-12-02. | Inputs without `other` at fine granularity are dropped (A differs from B). Coarse results that are the same in 2024 and 2026 (for example "a decade ago") may survive all three runs and be pinned, which is a clock-dependent test. In the fixtures `other` is mostly an Arrow from `utcnow()`, so few inputs may remain. |
| T08 | `arrow/arrow.py::Arrow.fromtimestamp` | classmethod, local timezone, clock read for the tz | `tzinfo=None` uses the local zone (America/Chicago), and B and C share the TZ. Aware-datetime equality compares instants. | Written. Passes under every TZ rerun but is blind to the tz choice: B7 survives. |
| T09 | `arrow/arrow.py::Arrow.shift` | method with `**kwargs`, DST paths | Hypothesis cannot build `**kwargs`, so inputs come only from literal `shift(hours=1)` calls with a `self` recipe from `Arrow(...)` literals. A `self` with a `ZoneInfo(...)` tz has no literal recipe. | Written with UTC-only `self`. DST and imaginary paths not reached. Several inputs dropped "no writable self". |
| T10 | `arrow/arrow.py::Arrow.span` | method returning a tuple of project objects | `pytestgen.literal` refuses an object below the top level. | Tuple returns dropped "no literal form: an object inside a value". Only raises (bad frame or bounds) can be written. |
| T11 | `arrow/arrow.py::Arrow.range` | classmethod returning a generator | The worker consumes the generator to a list (`_finish`: "As the guard ran it"). | Returns dropped as a list of Arrow objects ("no literal form: an object inside a value", or a cut list "may have been cut"). Raises-only cases (bad frame) or nothing. A pinned list of Arrows is a bug. |
| T12 | `arrow/arrow.py::Arrow.int_timestamp` | `@property` | The worker reports binding "property". | Written, accessed as an attribute, with int values on `Arrow(2013, ...)` instances. |
| T13 | `arrow/arrow.py::Arrow.__init__` | dunder | The D6 refusal path. | Refused at once, "cannot be characterized: a dunder method (D6)". Wall time under 5 s. Nothing written. |
| T14 | `arrow/arrow.py::Arrow.dehumanize` | method, string parsing relative to `self`, many raises | ValueError messages are pinned. Has a `locale` argument. | Written, with returns and raises. No clock read. |
| T15 | `arrow/arrow.py::Arrow.to` | method with a tz argument | The result has the same instant as `self` for every tz, so `result == expected` holds for any conversion. Tz identity is lost by `isoformat`. | Written and passes, but pins only the instant and offset. B8 survives. |
| T16 | `arrow/parser.py::DateTimeParser.parse_iso` | regex parser method | The core regex path, with ParserError messages. Inputs come from `self.parser` fixtures. | Written, 10 cases. Raises pinned with full messages. B4 killed only if a `+hh:mm` input is kept. |
| T17 | `arrow/parser.py::DateTimeParser._parse_token` | `@overload` x5 plus the implementation (6 symbols); mutates `parts` | Overload stress on a method, plus state effects on an argument. Tests call it with literal `parts` dicts. | Unknown, as for T06. A `then parts={...}` state assertion is expected if it works. |
| T18 | `arrow/parser.py::TzinfoParser.parse` | classmethod returning tzinfo | arrow 1.4 returns `datetime.timezone.utc`, `timezone(timedelta(...))`, `ZoneInfo(...)` or, for `"local"`, `datetime.now().astimezone().tzinfo` (a clock read). These are standard-library classes with no literal in pytestgen (non-project reprs). | Returns dropped "no literal form". Raises-only file (ParserError "Could not parse timezone expression ..."). A pinned tzinfo repr is a bug. |
| T22 | `arrow/parser.py::DateTimeParser._build_datetime` | `@staticmethod` (the worker's "static" binding), branchy, timestamp and tz paths | The only staticmethod target. No test calls it directly, and its parameter is a TypedDict `_Parts`. | Either written through the static binding from built dict inputs (some returns are aware datetimes, some raise ParserError for midnight with minutes, ordinal day with month), or "none: ..." because there are no inputs. If none, the static binding stays unexercised and is listed in §7. |
| T20 | `arrow/locales.py` | file-level, 6,652 lines, 62 kept functions | The 8-function cap and the 15 s input share. In source order the kept functions start with `get_locale`, `get_locale_by_class_name`, `Locale.describe` ... `Locale.month_abbreviation`. | Written for the first 8 functions with inputs. The others read "not run in this call (time); run again with ::qualname". On the abstract base `Locale`, describe and similar may pin an AttributeError/KeyError that no real locale raises (noise). Wall time under 90 s. |
| T19 | `arrow/locales.py::CzechLocale._format_timeframe` | locale table, plural forms, merge into T20's file | `self` from a no-argument `CzechLocale()`. `timeframe` has a `Literal[...]` hint. `delta % 10` and `% 100` boundaries. Arrow's tests use only deltas 0, ±1, ±2 and ±5. | Written. B3 is killed only by a kept case with a **positive** delta where `delta % 10 == 4` and `delta % 100` is outside 10-19, on a plural timeframe with future forms. Predicted: no such case, so B3 survives. |
| T21 | `arrow/arrow.py` | file-level on a 1,903-line class file, run after the chain | Regenerates the file T07 to T15 built. In source order the kept functions start with the classmethods `Arrow.now` ... `Arrow.fromordinal`, several of them clock readers. | Written for the first 8 functions with inputs. The blocks from T07 to T15 that fall outside those 8 vanish from the file without a note (notes for dropped functions exist only on `::qualname` merges): a finding (limit-new). |

**Repeat checks:**
- **R1:** rerun T19 unchanged right after T21. Since T20 ran first, the locales file is exactly as T19 left it.
  Expect the overwrite to be allowed (the recorded digest matches). Record the file diff against the T19 snapshot.
  Hash seeds differ, so a changed selection is churn to report.
- **R2:** append one comment line to the locales output and rerun T19 without `force`. Expect the refusal "was edited
  by hand ... add force". Then run with `force` (`"<target>" "force"`) and expect a rewrite.
- **R3:** rerun T05 (`api.utcnow`) to check that the drop reason is stable.

The target list may not change after the first run. A target that cannot run at all (for example a crash before any
output) stays in the results with that outcome.

### 4.4 Hand-planted bugs (independent of characterize's own mutants), frozen now

These run after R3 and after the pass modes. Each bug is applied alone with a fixed `python -c` text replacement:
1. The driver holds the old and new strings and asserts **exactly one match inside the given slice** of the file.
2. The driver then runs `ast.parse` on the bugged file before anything else runs. A syntax or indentation error
   marks the bug **broken**: it is recorded with the error, reverted, and never counted as killed.
3. Each bug is reverted with `git checkout -- arrow/`, and `git diff --quiet arrow/` is checked before the next bug.

**Bytecode:** every bug run (and its reference run) uses `PYTHONDONTWRITEBYTECODE=1` and a fresh
`PYTHONPYCACHEPREFIX=$W/realcheck-7-7/pyc/<bug>`. `arrow/__pycache__` and `tests/**/__pycache__` are deleted before
each run. B2, B3 and B5 keep the file size, so a cached `.pyc` with a same-second mtime could otherwise be reused.

**Test file per bug:**
- Each bug is run against the snapshot of the target's own run, named below. It is copied back into
  `$C/tests/legacyguard/` under a distinct name, run, then removed (§5.1).
- "Killed" means some case of the bugged function fails. Failures in other functions' blocks of the same file are
  recorded apart.
- Command: `$E -m pytest <copied file> -p no:cov -o addopts="" -p no:cacheprovider -q` with junit to the scratch
  folder.
- Reference run: arrow's own suite only, with
  `$E -m pytest -p no:cov -o addopts="" -p no:cacheprovider -q --ignore=tests/legacyguard`. Without the coverage
  addopts the tracked `junit.xml` and the coverage files are not written, and with the ignore no characterize file is
  collected. Record pass and fail counts; the unbugged base is 1863.

| Bug | Slice (start to end marker) | Change | Test file | Predicted for the written tests |
|---|---|---|---|---|
| B1 | `def normalize_timestamp` to `def iso_to_gregorian` | `timestamp > MAX_TIMESTAMP` to `>=` | T02 snapshot | survives (boundary) |
| B2 | same | `timestamp /= 1000` to `/= 1001` | T02 snapshot | killed if a millisecond input was kept |
| B3 | `class CzechLocale` to `class SlovakLocale` | `2 <= abs_delta % 10 <= 4` to `<= 3` | T19 snapshot | survives (no positive delta with `% 10 == 4` outside 10-19; see T19) |
| B4 | `def parse_iso` to `def parse(` | replace `tz_format = "ZZ"` with `tz_format = "Z"` (same indentation; the line is the only statement of its `if`, so deleting it would break the import) | T16 snapshot | killed only if a `+hh:mm` input was kept |
| B5 | `def humanize` to `def dehumanize` | `if diff < 10:` to `if diff < 11:` | T07 snapshot | survives (boundary), or no humanize cases |
| B6 | `def _format_token` to end of file | `MM`: `f"{dt.month:02d}"` to `f"{dt.month}"` | T03 snapshot | killed if an `MM` case with month < 10 was kept |
| B7 | `def fromtimestamp` to `def utcfromtimestamp` | `dt_datetime.now().astimezone().tzinfo` to `timezone.utc` | T08 snapshot | survives (instant equality) |
| B8 | `def to(` to `def format(` | `dt = self._datetime.astimezone(tz)` to `dt = self._datetime` | T15 snapshot | survives (instant equality) |

If a named snapshot has no case for the bugged function (for example T07 wrote nothing), the bug is recorded as "no
test" and still run against arrow's suite for reference.

## 5. Measurements and records

Results go to `<repo>/docs/validation/2026-12-sprint7-7-arrow-results.json`, with a write-up in
`docs/validation/2026-12-sprint7-7-arrow.md` (D2). Both are left uncommitted.

### 5.1 Pass modes (after R3)

**Snapshot placement:** a snapshot or an older file version is never run from `snap/`. `pytestgen.header` sets
`_ROOT = Path(__file__).resolve().parents[2]`, so outside `$C/tests/legacyguard/` the root would be wrong and the
`_FILE != _WANT` check would raise a false "an installed copy?" error. A snapshot is instead copied to
`$C/tests/legacyguard/test_characterize_<name>__<Tnn>.py`, run there by explicit path, and removed right after. The
removal is checked with `ls`.

Files run:
- every file left in `tests/legacyguard/` at the end;
- the snapshot of every run whose blocks are no longer in a live file: T02 is live; T07 to T15 were replaced by T21;
  T19 was replaced by R2. Placed as above.

Each file is run one at a time, from `$C`, with the main venv unless stated otherwise:

1. **As arrow configures pytest:** `pytest tests/legacyguard/<file>`. Each case is judged from the junit file written to
   the scratch folder (`--junitxml=$W/realcheck-7-7/junit/<run>.xml`, which wins over addopts). The exit 1 from the
   coverage gate is recorded but is not a failure. Afterwards: `git checkout -- junit.xml` (in case), delete
   `.coverage`, `coverage.xml` and `__pycache__`, and check `git status`.
2. **Without the coverage plugin:** `pytest <file> -p no:cov -o addopts="" -p no:cacheprovider`.
3. **The whole arrow suite** with the live written files present (`pytest`, as tox does). Expect 1863 plus N passed and
   the gate still met. Then restore and clean as in mode 1.
4. **Under `--import-mode=importlib`:** mode 2 plus `--import-mode=importlib`, on the written files only (§7).
5. **Non-editable install:** mode 2 run with the wheel venv (§1) from `$C`. In this mode `arrow` from `site-packages`
   comes before the root that the header appends, unless pytest's rootdir insertion (`tests/__init__.py`, prepend mode)
   puts `$C` first. Predicted: it does, so the cases pass. An "installed copy?" ImportError is the R4-1 guard working
   as designed, and it is recorded as a usability finding (written tests do not run in a tox-style environment), not
   as a bug.

`-p no:randomly` is not relevant (the plugin is not installed). Record that rather than run it.

### 5.2 Per-target record (only what stdout prints)

- **Run:** `target`, `run_order`, `started_at`, `outer_wall_s`, `overhead_s` (from §2 item 7), `killed_at_120s`,
  `killed_pids`, `stdout_path`.
- **Status:** `written` | `nothing_written` | `refused` | `refused_kept_failing` | `stopped` (for
  `characterize stopped: <Exc>`) | `killed`, plus the first output line verbatim.
- **Functions** (per printed row): `qualname`, `cases`, `on` (constructor), `outcome_classes`, `mutants_killed`,
  `mutants_total`, `survived_first3` (render_report prints at most 3), and `note` verbatim (`none: ...` gives at most
  the top 3 reasons for that function; `skipped: ...`; `not run in this call (time)`).
- **Dropped:** the "Dropped inputs:" line as printed. `dropped_by_reason`: `{reason text: count}`, where every
  `disagreed between runs (...)` reason is already merged by render_report into one `disagreed between runs` count.
  `disagreement_causes`: the `noise.summary(r.causes, 4)` text as printed (per-cause input counts, top 4 and
  "and N more"; one input can have several causes, so the counts may not sum to the merged count).
- **Coarse groups**, derived only from printed reason texts:
  - **low-entropy**: the `reads randomness or the clock ...` count;
  - **disagreed**: the merged count, with its cause text;
  - **no literal**: `no literal form: ...`;
  - **no self**;
  - **binding**: `raised before the function body ran`, `cannot tell whether ...`;
  - **sandbox**: `may be the sandbox ...`;
  - **other**.
  The split of disagreements into clock, randomness and unclassified per input is **not measured** (§7).
- **Removed after pytest:** `removed_after_pytest_count` and `removed_first5` (render_report prints at most 5).
- **Other output:** `notes`, `budget_hit`, and the parsed `(sandboxed: ..., throwaway folder ...; hash seeds ...)` line.
- **Files:** `out_file`, `sha256`, `characterize_json_digest_matches`.
- **Clone state:** `clone_status_clean` (only `tests/legacyguard/` and ignored `.legacyguard/` changed),
  `candidate_left`, `processes_left`.
- **For §4.2 reruns:** `iso_rerun` holding the same fields.

### 5.3 Stability

Each written file (live, or a snapshot placed as in §5.1) is run with mode 2 **five times in all**: S0 plus four more
runs, S1 to S4, each with a different hash seed and TZ.

| Run | PYTHONHASHSEED | TZ |
|---|---|---|
| S0 | `random` | unset (`env -u TZ`, the machine's America/Chicago) |
| S1 | 0 | `UTC` |
| S2 | 1 | `America/Los_Angeles` |
| S3 | 4294967295 | `Asia/Kolkata` (+05:30, a half-hour offset) |
| S4 | 12345 | `Australia/Lord_Howe` (30-minute DST, summer now) |

A case that fails in any of S0 to S4 is unstable. It is recorded with the first line of the failure.

**Another day (D4).** The check uses no faketime and no clock patch. S0 to S4 are repeated at least one local midnight
later, on the same files and with the same venv. Before that rerun:
- check `git -C $C status`, `git -C $C rev-parse HEAD` and the sha256 of every written file and snapshot against the
  recorded values. The macOS `/private/tmp` cleaner can purge the clone, the snapshots and the venv; this workdir has
  lost a venv to it before (HANDOFF run notes);
- check that the venv still imports arrow and pytest.

Anything missing or changed is recorded. A purged venv is rebuilt with the §1 commands. Purged written files make the
another-day check "unchecked" for those files; they are not regenerated. Two things a one-day rerun cannot reach are
listed in §7: the year boundary (2027-01-01 changes "N years ago") and the local DST change (2027-03-14).

### 5.4 Mutant numbers and manual read

**Mutant numbers:** copy the "catch X of Y planted bugs (survived: first 3)" figures per function, and put them next to
the B1 to B8 results. Characterize's own mutants and our hand bugs are different samples.

**Manual read:** for every function with cases, read every case when it has 4 or fewer, otherwise 4 chosen by position
(first, last and two in the middle). Also read every case of T03 (`X`/`x` tokens), T07, T08, T15, T18, T20 and T22.
Mark each case as one of:
- **behaviour**: pins something a reasonable change could break.
- **weak**: true but nearly unbreakable, such as instant equality after a tz conversion, or a raise that any wrong input
  would produce.
- **noise**: depends on the clock, TZ, the base class's missing tables, the encoding of the input, or the machine.
- **wrong-target**: tests something other than the named function, such as an overload stub or a misbinding.

Give a one-line reason for each and count the marks per target.

## 6. Acceptance for the check, and what counts as a finding

The check is **complete and honest** when all of the following hold:
1. **Preconditions:** §2 is met and recorded, including LegacyGuard's suite result, arrow's 1863, the `.legacyguard/`
   manifest and `overhead_s`.
2. **Runs:** every run in §4.1 (runs 1 to 25) happened exactly once, in the frozen order, through the entry path in §3.
   No target was added, dropped or reordered after the first run. The only extra runs are the §4.2 isolated reruns,
   declared here in advance. Any other deviation is listed with its reason.
3. **Records:** every run's stdout is saved verbatim. The results JSON has every field of §5.2 for every run, with
   explicit `"unchecked"`/`null` values and no silently missing keys.
4. **Predictions:** the predictions in §4.3 and §4.4 stay as written. The write-up shows the prediction next to the
   result for each target and bug.
5. **Coverage of the plan:** pass modes 1 to 5, stability S0 to S4 (and the another-day repeat under D4), B1 to B8 and
   the manual read are done for every written file, or marked unchecked with a reason.
6. **This repo is untouched:** `git status --short` equals §2 item 2's list plus the two docs/validation files. The
   `.legacyguard/` manifest at the end is identical to the one from §2 item 2.
7. **The clone is clean:** `git hash-object` of every tracked `arrow/` file matches the values recorded in §2 item 5,
   and `git diff --quiet HEAD -- arrow/` succeeds. `git status` shows only `tests/legacyguard/`
   (live written files; every placed snapshot copy removed) and ignored `.legacyguard/`. The tracked `junit.xml` is
   unchanged.
8. **No code change:** no LegacyGuard code was changed, and nothing was committed.

**Overrun threshold:** characterize's internal deadline counts from after the re-exec, so outer time adds startup. A
run is an **overrun (bug)** when `outer_wall_s > 90 + overhead_s + 5` (5 s tolerance for the final pytest round's reap
and process exit). A run between 90 and that bound is recorded as "within tolerance". A kill at 120 s is always a
finding.

**Classification of each observation:**
- **Bug:** characterize does something its own spec (CLAUDE.md Sprint 7.7, the 7.7 plan) says it does not. Examples:
  - a written file fails under the project's pytest (mode 1 or 2) on this machine at the same TZ right after "they
    pass under pytest";
  - a crash (`characterize stopped: ...`);
  - a pinned value from a clock read that differs between runs, randomness, a consumed generator of objects, or a
    non-project repr;
  - overload stubs producing wrong or duplicate blocks;
  - an overrun as defined above, or a kill at 120 s;
  - a file written outside `tests/legacyguard/`;
  - a `_lgcandidate_` left after a run that was **not** killed;
  - a merge that changes other functions' blocks;
  - the report counting cases wrongly.
- **Limit:** the behaviour follows from a stated limit or design choice, but is seen on a real project. A known limit
  is recorded as "confirmed" (for example missing boundary inputs, C-level clock reads, or coarse clock values agreeing
  by chance). A new one is recorded as "new" (for example tz identity lost through `isoformat`, a whole-file rerun
  silently dropping earlier `::qualname` blocks, TZ-dependent pins, or a chain blocked by one kept failure).
- **OK:** matches the spec and the prediction, or does better than predicted.
- **Severity:** **high** for a wrong or flaky test written while the tool says it passes; **medium** for a misleading
  refusal, a lost result or a time-budget problem; **low** for wording or usability.

Findings are reported, not fixed. The write-up ends with a list of candidate follow-ups for the user to choose from.

## 7. What stays unchecked

- **Platform:** Linux bubblewrap (macOS sandbox-exec only).
- **Project types and configs:**
  - pytest-django projects, and the Django refusal path;
  - characterize inside a project configured with `--import-mode=importlib` (mode 4 reruns only the written files
    that way; the candidate verification itself still uses arrow's default import mode);
  - `python_files = *.py` projects (a stale `_lgcandidate_*` being collected);
  - pytest-xdist present (the `-p no:xdist` branch), and pytest-randomly.
- **Imports:** during characterize's own candidate verification, the header path (R4-1) with no editable install.
  Every characterize run here uses the editable main venv, so `import arrow` also succeeds through `arrow.pth`. Mode 5
  checks the header only for rerunning the written files under a non-editable install.
- **Bindings:** the static binding, if T22 gets no inputs.
- **Python versions:** a target Python other than 3.12.16, and a guard Python other than 3.12.16.
- **The real `!` invocation** inside Claude Code, unless D3 is accepted. The driver runs the same command line, but not
  through the harness's 2-minute Bash timeout or its env.
- **Lifecycle:** fresh clones and CI without `characterize.json` ("test deleted" readings). Lock contention: two
  characterize runs at once, or a run during a hook.
- **Dates:** the year boundary (2027-01-01) and the local DST change (2027-03-14) for pinned humanize and local-zone
  values; one later day cannot reach them.
- **What stdout does not show:** per-input drop causes (the clock, randomness and "unclassified values" split of
  disagreements), per-function drop counts beyond a `none:` note's top 3, survivors beyond the first 3 per function,
  removed cases beyond the first 5, and phase timings. They are not printed, and an in-process run would change the
  seeds.
- **Machines:** other locales, or slower imports (the 90 s margin is measured here only).
- **Harvest:** with D1 (b), the harvest arm covers a subset only; with D1 (a), there is no harvest arm.
- **Sample size:** whether B1 to B8 are representative. 8 hand-chosen bugs, written before the runs, are a small
  sample.

## 8. Time

| Step | Expected time |
|---|---|
| Preconditions | about 5 minutes (the LegacyGuard suite is the long part) |
| Runs 1 to 25 | at most 25 x 2 minutes, likely under 20 minutes |
| Pass modes and S0 to S4 | about 15 minutes, including the wheel venv |
| B1 to B8 | about 5 minutes |
| Another-day rerun | about 5 minutes |

Everything runs sequentially. The order of the whole check:
1. Preconditions (§2).
2. Runs 1 to 25 (§4.1).
3. Pass modes 1 to 5 and S0 to S4 (§5).
4. B1 to B8 (§4.4).
5. The harvest arm (D1 (b)).
6. D3, the real `!` run in the main clone. Its SessionStart re-baselines `$C/.legacyguard/`.
7. The final integrity checks (§6 items 6 and 7).
8. On a later day, D4.

## 9. Open decisions for the user

- **D1. Harvest.**
  - (a) Main arm only: no `/legacyguard:index`, so the state is what SessionStart leaves (realistic first use).
  - (b) Also a harvest arm, in a second clone `$W/repos/arrow-076fd55e-harvest` at the same sha (cloned with
    `--no-hardlinks` from the URL, then `.legacyguard/` added to its `.git/info/exclude` as `ensure_clone` does). It
    runs after all first-day main-arm work (§8 order step 5) and before D3:
    - It has **its own venv** `$W/envs/arrow-076fd55e-harvest` with `pip install -e` of that clone (§1), its own
      `python:` key and its own `.legacyguard/`.
    - `lg.py --skill index` runs arrow's suite under the harvest plugin first.
    - Then T01, T07, T09, T14, T16 and T19 run there in that order, with the same §4.2 rule. Inputs and drops are
      compared with the main arm. The fixtures' pickled `self` should show up as "pickled self" drops.
  - (c) Harvest arm only.
  - **Recommended: (b).** Characterize's inputs come only from the diff pipeline, and with no harvest that pipeline is
    only half fed. The index run also tests arrow's `addopts` (coverage gate, `--junitxml=junit.xml` relative to the
    cwd) inside the indexer.
- **D2. Where the results go.**
  - (a) `docs/validation/2026-12-sprint7-7-arrow.md` and `-results.json` in this repo, uncommitted, for the user to
    commit.
  - (b) Only in `$W/realcheck-7-7/`.
  - **Recommended: (a)**, as earlier validation runs did. Raw stdout and snapshots stay in the workdir.
- **D3. The real `!` invocation.**
  - (a) After every main-arm step (including B1 to B8 and the pass modes), in the **main clone**:
    1. The driver snapshots the current locales file to `snap/D3-pre/`.
    2. The user starts `claude --plugin-dir /Users/sumit/Documents/LegacyGuard/repo/legacyguard` with cwd `$C`.
    3. They wait until SessionStart has finished (its status message disappears; a first SessionStart under a new
       `CLAUDE_PLUGIN_DATA` may build a new guard venv, so this can take minutes).
    4. They record `CLAUDE_PLUGIN_DATA` (for example with `!echo $CLAUDE_PLUGIN_DATA`) and the outer time.
    5. They type `/legacyguard:characterize arrow/locales.py::CzechLocale._format_timeframe`. The skill has
       `disable-model-invocation`, so Claude cannot start it.

    The output is compared with T19's and R1's: same rows, same reason texts, and case counts within the seed-driven
    churn R1 showed. This SessionStart re-baselines `$C/.legacyguard/`, which is why it comes last.
  - (b) Leave it unchecked.
  - **Recommended: (a).** It is the only way to close "the real `!` skill invocation" in the Sprint 7.7 unverified
    list, and the comparison basis (the same clone and arm) keeps the differences down to the harness.
- **D4. Another day.**
  - (a) Repeat S0 to S4 at least one local midnight later, after the §5.3 integrity checks.
  - (b) Leave it unchecked.
  - **Recommended: (a).**
- **D5. Hand-planted bugs B1 to B8.**
  - (a) Include them as frozen above.
  - (b) Skip them and rely on characterize's own mutant numbers.
  - **Recommended: (a).** Characterize's mutants are chosen by the same tool that picks the cases, so they cannot show
    the blind spots that B7 and B8 aim at.
- **D6. T21 (`arrow/arrow.py` whole-file run, after the chain).**
  - (a) Include it. The snapshots keep T07 to T15's results.
  - (b) Drop it.
  - **Recommended: (a).** Whether a whole-file run silently drops earlier per-method tests is a real usability
    question.
- **D7. Target Python.**
  - (a) 3.12.16 as set up.
  - (b) Add a second venv on 3.14 (arrow's newest CI) for T01 and T16 only.
  - **Recommended: (a)**, because it keeps one variable. 3.14 stays listed as unchecked.
- **D8. A run that hangs.**
  - (a) The driver kills it at 120 s (as the `!` would), cleans up orphan processes and any leftover candidate as in §3,
    records "killed", and goes on.
  - (b) Stop the whole check on the first kill.
  - **Recommended: (a).**
