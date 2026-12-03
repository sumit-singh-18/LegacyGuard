# Sprint 7.7 fixes: build plan for the arrow check's findings F1, F2, F5, F6, F7 (and F3, optional)

Researcher agent, 2026-12-02, main at 9fc5675 ("Real-project check of 7.7 characterize on arrow 1.4.0 (day 1 and D3)").
**Build plan only: no code was changed, no test was run for this plan, nothing was committed.**

**Plan review: PASS round 2 (2026-12-02).** **User decisions (2026-12-02): D1-D10 all (a)**: D5 add
`pytest-cov==7.1.0` to `requirements-dev.txt`; D6 `--no-cov` in the coverage map, affected tests and characterize's
candidate runs; D9 re-run the affected arrow targets in a fresh clone after the build, reported as a re-check.
**Round-2 optional items, folded in by the coordinator (build to these):** (i) the "`runs_avail` is at most 45" bound
assumes `started` is not in the future (true in production; `test_f2b` injects a future `started`, which is fine);
(ii) the count cap is checked before the inputs deadline in the inputs loop, so `test_f2b`'s count-cap wording holds at
any speed; (iii) `cov_flag` also treats `--disable-plugin-autoload` (pytest >= 8.4) in ini addopts or `PYTEST_ADDOPTS`
like the environment variable; (iv) §8 limit: an `@x.getter` redefinition replaces the runtime getter while the
`@property` body is kept (planted bugs turn off through the identity check; cases still pin runtime behaviour).

## 0. Reviewer corrections

### Round 1 (reviewer, 2026-12-02): REVISE. F7 confirmed. Every item is folded into the body.

- **R1-1 (F1, D2).** A property setter shares its getter's qualname. "Keep the last definition" would then keep the
  setter, but the worker resolves the qualname to the getter (`raw.fget`). Definitions decorated `<name>.setter`,
  `<name>.deleter` or `<name>.getter` are now skipped with a note, and the `@property` definition is kept (§1.2 step
  2). New test `test_f1h_property_setter`. §1.3 is corrected: the diff pipeline's last-wins rule also hides an edit
  to a property getter that is followed by its setter. That is pre-existing and listed in §8.
- **R1-2 (F5, F6, D6).** `--no-cov` is a usage error when pytest-cov is installed but not loaded: with
  `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, or with `-p no:cov` / `-p no:pytest_cov` in addopts or `PYTEST_ADDOPTS`.
  Detection rules plus a one-time retry without `--no-cov` are added (§3.2 item 1). New test `test_f5d_plugin_not_loaded` (autoload off, `no:cov` in addopts, `no:pytest_cov` in `PYTEST_ADDOPTS`, forced retry).
- **R1-3 (F6).** A before/after `git status` cannot see an already-dirty file being rewritten. Every path that is
  dirty or untracked before the run now also has its content fingerprint (`git hash-object`, else size and mtime) recorded and compared after. `.legacyguard/` is
  excluded (§3.2 item 3). New test `test_f6d_already_dirty_junit`.
- **R1-4 (F2).** The numbers were wrong. Because `left` is at most 90, the cap `RUNS_CAP_S` = 45 could never apply,
  so it is dropped. 8 functions need `runs_avail - probe_s - import_s >= 36`, which means the inputs phase (and
  everything before it) must take under about 6 to 7 s, not "under about 13 s". `run_count` takes
  `left = runs_avail - probe_s`, as the current loop does (§2.2, D3).
- **R1-5 (F2 tests).** `test_f2b` is now deterministic: it injects `started=` and asserts the count-cap wording either
  way. `test_f2d` scales the deadline and the phase shares down (§2.3).
- **R1-6 (D5).** The side effects of adding pytest-cov 7.1.0 are stated (§3.6 and D5):
  - it raises `coverage` in dev and CI above the guard's floor, so the floor is no longer tested;
  - it loads pytest-cov in LegacyGuard's own suite and in every target-interpreter subprocess of the tests;
  - existing tests that check the probe's 2-tuple or command lines must be updated;
  - `--no-cov` behaviour is verified on 7.1.0 only.
- **R1-7 (F7 wording).** Targets come from definitions, so `__self__` is the defining class (§4.5).

Source of the findings: `docs/validation/2026-12-sprint7-7-arrow.md` ("Findings" table, causes traced by the results
reviewer). Line numbers below are at 9fc5675.

Code read: `guardlib/characterize.py`, `guardlib/symbols.py`, `guardlib/symbol_diff.py`, `runner/diff.py`
(`changed_targets`, `function_spec`, `_with_mutants`, `_self_calls`), `guardlib/checks.py`, `guardlib/engine.py`,
`guardlib/pytestgen.py`, `runner/mutants.py::generate`, and `runner/lg_worker.py` (`_resolve` around line 520,
`_binding` 3084, `_compile_variant` 3234, `_run_mutants` 3242, `_mutant_matrix` around 3290, `_call_once` 3131). Also
`indexer/coverage_map.py::run_suite`, `indexer/__main__.py::refresh`, `runner/affected_tests.py` (`run`, `run_cases`,
`pytest_available`), and `runner/os_sandbox.py::wrap`. pytest-cov 7.1.0 was read in source in the arrow check venv
(`pytest_cov/plugin.py`).

Rules for the build:
- No model calls.
- `lg_worker.py`, `lg_codec.py` and `legacyguard_harvest.py` stay standard-library only.
- Tests use generic fixture shapes only: invented class, function and module names, no arrow code.
- The held-out projects are never named or used.
- Nothing is written into this repo's `.legacyguard/`.
- CLAUDE.md, PROGRESS, ROADMAP and HANDOFF are left to the coordinator.
- No commit.
- Test suites run one at a time.

## 1. F1: `@overload` stubs share one qualname

### 1.1 Cause, confirmed in code

- `symbols.extract` returns one `Symbol` per `def`, so `@overload` stubs and their implementation share a qualname.
  Each symbol carries `decorators` as text without the `@` (`symbols._decorators`, line 88), for example `"overload"` or
  `"typing.overload"`.
- `characterize._functions` (line 183) keeps every one of them.
- `_work` gives each a spec keyed `f"{spec['module']}:{s.qualname}"` (line 847). The worker answers per key, so the
  results of all six symbols land on one key.
  - `_drop_reason(None)` reads "did not run" (line 266) for the inputs whose positions have no result. That is
    T06's "did not run (59)".
  - `report.dropped` sums the drops of all six symbols (255). The row note uses one symbol's drops (59).
- `run` builds `source_order` from `keep` (line 1060 area, `[s.qualname for s in keep]`), so the qualname appears six
  times. `_finish_file`'s `order = [q for q in source_order if q in chosen]` then makes `_blocks_for` write six
  identical blocks with one test name (T17).
- `parse_blocks` (line 665) keeps every block, so the duplicates survive later merges. `kept_old` copies other
  qualnames' blocks verbatim.

### 1.2 The change (`guardlib/characterize.py` only)

1. **Stubs out.** `_functions` drops every symbol that has an overload decorator, before the dunder and nested
   checks.
   - An overload decorator is a decorator text whose last dotted part is `overload`, with no call parentheses (D1
     (a)). This covers `overload`, `typing.overload`, `typing_extensions.overload` and `t.overload`.
   - A new helper `_is_overload_stub(sym)` does the test.
   - Stubs get no report row. One note per qualname instead: "`q`: N `@overload` stubs skipped; the implementation is
     characterized".
   - When a qualname has only stubs, it is skipped with the reason "only `@overload` stubs (no implementation in this
     file)".
2. **Property accessors (R1-1).** A definition decorated `<name>.setter`, `<name>.deleter` or `<name>.getter` shares
   the qualname of its `@property` getter. `symbols.extract` gives two `A.x` symbols, decorated `['property']` and
   `['x.setter']`.
   - Such definitions are dropped in `_functions`. The match is a bare decorator text equal to `<last part of the
     qualname>.setter`, `.deleter` or `.getter`.
   - One note per qualname: "`q`: property setter/deleter skipped; the getter is characterized".
   - The `@property` definition is kept. That is what the worker calls (`_resolve` returns `raw.fget`; `_binding`
     returns "property").
   - When only accessors remain (a `.getter` redefinition with no `@property` in the file), the qualname is skipped
     with "a property accessor without its @property definition".
3. **Remaining duplicates.** After stubs and accessors are removed, a qualname can still appear more than once: a
     redefinition, or `if`/`else` and `try`/`except` branches.
   - D2 (a): keep the **last** definition in source order, which is the binding a plain top-to-bottom import leaves.
   - Add one note: "`q`: defined N times in the file; the last definition (line L) is characterized".
   - The kept symbol's `node_text` and `line_start` feed the planted bugs. When the runtime object is another branch,
     the worker's identity check already makes the planted bugs "not applicable", which is safe.
4. **One key per function.** `keep` holds unique qualnames after steps 1 to 3. A guard assertion in `_work` checks
   that the keys of `fns` are unique; if not, `Refused("internal: two functions share key ...")`. That fails open and
   writes nothing.
5. **Order without repeats.** `source_order` and `order` in `_finish_file` become `list(dict.fromkeys(...))`.
   `_blocks_for` writes a qualname once.
6. **Existing files with duplicate blocks (D8 (a)).**
   - In `_finish_file`, when `kept_old` is built, blocks with the same `(qualname, block text)` are collapsed to one.
   - Identical copies of the merged function's own block are replaced as before.
   - A note says "removed N duplicate test blocks for q (written by an older version)".
   - Copies that are not identical (same qualname, different text) are all kept. Only exact duplicates are
     collapsed.
7. **Counts agree.** Report rows and `report.dropped` come from the same per-function bookkeeping. With unique keys,
   the sum of every `FnReport.dropped` equals `sum(report.dropped.values())`. This is pinned by a test, not
   asserted at run time.

### 1.3 The same collision elsewhere (checked; changed only in characterize for this build)

"No change needed" below is argued for `@overload` only. Property accessors and conditional definitions are
pre-existing gaps in the diff pipeline. They are listed here and in §8, and not fixed in this build.

- **Diff pipeline:** `symbol_diff.diff` (`a`/`b` dicts, lines 24-25), `diff.changed_targets` (`now` dict, line 199),
  `diff._self_calls` (`defs`, line 1204) and `engine` (`_symbols`, line 82) all key by qualname, so the **last**
  definition wins.
  - For `@overload` the implementation comes last in a valid file (typing requires the stubs first), so an edit to
    the implementation is seen and diffed.
  - An edit to a stub alone is not seen. That is correct, because stubs never run.
  - There is no duplicate-key problem in the worker, because `changed_targets` returns one `Target` per qualname.
  - **Property accessors (R1-1):** a `@x.setter` that follows its `@property` getter is the last definition. An edit
    to the getter's body is therefore not seen by `symbol_diff` or `changed_targets`: the setter's text is what they
    compare. If the setter changes, the target's source and params are the setter's, while the worker runs the
    getter. Pre-existing, listed in §8, not fixed here.
- **Static checks** (`checks.py` lines 351, 475): signature and removed-parameter checks compare only the last
  definition. A parameter removed from an overload stub (a typing contract) is therefore not flagged. This is a
  pre-existing limit, listed in §8. It is not fixed here: it is a contract question, not a characterize bug.
- **pin:** `pytestgen.build_pinned_test` reads the ledger finding (module, qualname, counterexample) and no symbol
  list. It is unaffected.
- **Conditional definitions** (`if sys.version_info ...: def f` / `else: def f`) also collide in the diff pipeline.
  The last textual branch wins, which may not be the one that runs. This is pre-existing, listed in §8, and not
  changed.

### 1.4 Tests (`tests/test_characterize.py`)

The fixture module `pkg/over.py` holds:
- `from typing import overload`;
- a module function `convert` with two `@overload` stubs and an implementation;
- a class `Reader` with a method `token` that has two `@typing.overload` stubs and an implementation that writes
  into a dict argument (a state effect);
- a plain function `plain`.

| Test | Checks |
|---|---|
| `test_f1a_overload_whole_file` | A whole-file run reports exactly one row each for `convert`, `Reader.token` and `plain`. The overload note appears for `convert` and `Reader.token`. The written file has exactly one `def test_convert_returns` (counted with `ast`) and pytest collects the same number of cases as the report's total. |
| `test_f1b_overload_qualname_merge` | `::Reader.token` after a whole-file run gives one block for `Reader.token` and leaves the other blocks byte-identical. |
| `test_f1c_drop_counts_agree` | On both runs, the sum of every row's drops equals the sum of `report.dropped`. Uses `characterize.run` in process: these are tests, so in-process runs are fine. |
| `test_f1d_only_stubs` | A file whose qualname has only `@overload` stubs: `::q` is refused with "only `@overload` stubs". |
| `test_f1e_redefinition` | `def f` defined twice (no stubs): one row, the note names the last line, and the cases match the second body's behaviour. |
| `test_f1f_duplicate_blocks_collapsed` | Hand-make an old characterize file (valid header, recorded digest) holding two identical blocks for `g`. A `::other` merge leaves one `g` block and the note. |
| `test_f1g_stub_alias` | `import typing as t` with `@t.overload` is recognised, and `@overload_handler(...)` (a call) is not treated as a stub. |
| `test_f1h_property_setter` | Class `Box` with `@property def size(self)` (returns `len(self.items)`) and `@size.setter def size(self, v)`, with the setter defined last. A whole-file run gives one `Box.size` row, the accessor note, and cases written as attribute reads matching the getter. No case passes a `v` argument, and no input is dropped "raised before the function body ran". Planted bugs, when reported, change the getter's body (the survived texts come from it). |

### 1.5 Acceptance

- On the fixtures, no generated file contains two module-level functions with the same name (`ast` check).
- The report's case total equals the collected case count.
- Row drops sum to `report.dropped`.
- The existing 62 characterize tests and 8 pin tests still pass.
- `test_symbol_diff.py` is unchanged and passes.

### 1.6 Risks

- A project decorator named `overload` that is not a stub, but a dispatch registrar used bare, would be skipped as a
  stub. The `plum`-style `@overload` is also stub-like, so the risk is small. The note makes it visible.
- Keeping the last definition can characterize a branch that does not run at import (conditional definitions). The
  identity check disables planted bugs then, but cases still pin the runtime object's behaviour. That is real
  behaviour, but attributed to the wrong source line in the note. Listed as a limit.

## 2. F2: whole-file runs stop at 6 functions and say "(time)"

### 2.1 Cause, confirmed in code

- `runs_avail = clock.avail(SHARE_RUNS_S=30, calls_after=4)` (line 864) is at most 30 s.
- The loop `while n > 1 and (left - import_s) / n < 3 * CALL_LIMIT_S` (lines 880-882) reserves 4.5 s per function.
  With `import_s` at its 2.0 s estimate, n <= floor(28 / 4.5) = 6.
- `MAX_FUNCTIONS` = 8 is therefore never reached, even when the real run then takes 1 to 2 s.
- The inputs loop (line 815) writes "not run in this call (time)" both for the count cap and for the input deadline.
- The run cut adds `budget_hit "runs"`, which prints "Time budget hit in: runs" although no clock ran out.

### 2.2 The change (`guardlib/characterize.py`)

1. **Budget rule for the run phase (D3 (a)).** The run phase may use whatever the later phases do not need:
   ```
   reserve_after = SHARE_MATRIX_S + SHARE_PYTEST_S + clock.prep_s * 4
   runs_avail    = clock.left() - MARGIN_S - reserve_after
   ```
   - There is no extra cap (R1-4). Because `clock.left()` <= 90, `runs_avail` is at most 45 by construction.
     `SHARE_RUNS_S` is no longer read here. Keep the constant only if other code uses it, otherwise remove it.
   - **When 8 functions fit.** The count rule is unchanged: each function needs `3 * CALL_LIMIT_S` = 4.5 s of
     `left - import_s`, where `left = runs_avail - probe_s`. So 8 functions need
     `runs_avail - probe_s - import_s >= 36`. With probe plus import at about 2 to 3 s, that is `runs_avail` >= about
     38 to 39, so `clock.left()` >= about 83 to 84 when the run phase starts. In words: **everything before the run
     phase (re-exec, lock, inputs) must take under about 6 to 7 s**. Otherwise fewer functions run, and they are
     labelled "(time)" honestly.
   - Arrow check: inputs took about 1 s, so `runs_avail` = 89 - 5 - 40 = 44. Then (44 - 2) / 8 = 5.25 >= 4.5, so
     n = 8.
   - With the inputs phase at its 15 s worst case, `left` >= 75, so `runs_avail` >= 30, which is today's value (n = 6).
   - The 90 s deadline still holds: later phases are sized from `clock.left()` (`clock.avail`), and the 40 s reserve
     keeps pytest's `MIN_ROUND_S`. `runs_avail` is a timeout, not time spent: a run that finishes in 2 s leaves the
     rest to the matrix and pytest.
   - Factor the count into a pure helper `run_count(left, import_s, n_fns) -> n`, where `left = runs_avail - probe_s`
     as in today's loop, with the same loop and `MAX_FUNCTIONS` cap, so it can be unit-tested.
2. **Wording for the count cap.**
   - Functions after the first `MAX_FUNCTIONS` with inputs read "not run in this call (at most 8 functions per run);
     run again with ::qualname". This is set in the inputs loop when `len(fns) >= MAX_FUNCTIONS`, with no
     `budget_hit` entry.
   - Functions cut by the input deadline keep "not run in this call (time); ..." and `budget_hit "inputs"`.
   - Functions cut by `run_count` (real time short) keep "(time)" and `budget_hit "runs"`.
   - The summary line "Time budget hit in:" therefore appears only when a clock limited the run.
3. **No other change.** The function order stays source order with inputs. Clock-only readers using slots is
   unchanged and listed in §8.

### 2.3 Tests

| Test | Checks |
|---|---|
| `test_f2a_run_count_rule` | Pure, with `left = runs_avail - probe_s`: `run_count(42, 2.0, 10) == 8`, `run_count(37, 2.0, 10) == 7`, `run_count(30, 2.0, 10) == 6`, `run_count(8, 2.0, 3) == 1`, `run_count(42, 2.0, 5) == 5`. |
| `test_f2b_whole_file_reaches_eight` | Deterministic (R1-5). Fixture `pkg/many.py` with 10 tiny pure functions (`f0 ... f9`, each `return x + k`, with literal calls in a test file so inputs exist). `characterize.run(cfg, "pkg/many.py", started=time.monotonic() + 20)` gives the run 20 s of headroom, so slow CI (Linux bwrap, 3.10, cold imports) still enters the run phase with `left` >= 84. Asserts: 8 functions get cases; `f8` and `f9` read "at most 8 functions per run" (asserted unconditionally: the count cap is decided before any time check); no "Time budget hit". A second assertion without the injected start checks only the count-cap wording, which holds at any speed. |
| `test_f2c_time_wording_kept` | Monkeypatch `SHARE_INPUTS_S` to 0 (or the clock's `left`) so the inputs deadline cuts. The note says "(time)" and "Time budget hit in: inputs" is printed. |
| `test_f2d_deadline_bound` | Scaled down (R1-5). Monkeypatch `CHARACTERIZE_DEADLINE_S` = 20, `SHARE_INPUTS_S` = 4, `SHARE_MATRIX_S` = 3, `SHARE_PYTEST_S` = 8, `MARGIN_S` = 2, and lower `MIN_RUNS_S`/`MIN_MATRIX_S`/`MIN_ROUND_S` to match. A fixture with 8 functions that each sleep past `CALL_LIMIT_S`. The whole call finishes under 20 + 5 s and writes nothing or only passing cases. |

### 2.4 Acceptance

- With headroom (an injected `started`), 8 functions get cases.
- The count cap is worded apart from time.
- "Time budget hit" appears only when a clock limited the run.
- The scaled deadline bound holds in `test_f2d`.

### 2.5 Risks

- A larger run timeout means a file of 8 hanging functions spends up to about 45 s in runs, not 30 s, before the
  matrix and pytest. Pytest keeps its own 25 s share, so the total stays within 90 s, but the worst-case wall time
  moves closer to it.
- 8 functions are reached only when everything before the run phase takes under about 6 to 7 s. On projects with
  slow input building, whole-file runs still stop at 6 or 7, now labelled "(time)" correctly.
- Two more functions per whole-file run add about 0.3 to 1 s on fast projects (arrow: about 4.5 s per run today).

## 3. F5 and F6: `/legacyguard:index` with pytest-cov addopts

### 3.1 Cause, confirmed in code and in pytest-cov 7.1.0's source

- `coverage_map.run_suite` (lines 32-60) runs `python -m coverage run --rcfile=<shim> --data-file=<state>/coverage.db
  -m pytest -q -p no:cacheprovider -p legacyguard_harvest --no-header` with cwd = the project root, not sandboxed.
- The project's `addopts` apply. With `--cov=...` in them, pytest-cov's `pytest_load_initial_conftests` registers
  `CovPlugin`, which starts its **own** `coverage.Coverage` (`engine.Central`, `CovPlugin.start`).
- That second collector is why the outer `coverage run` data had 0 line bits and 0 contexts on arrow. This is
  **inferred** from the source (two collectors in one process; the inner one starts after the outer). It was not
  traced. The test in §3.4 confirms the effect, not the mechanism.
- The same addopts wrote `junit.xml` (`--junitxml=junit.xml`, relative to the cwd, which is the tree: a tracked file
  on arrow), `.coverage` and `coverage.xml` into the developer's tree.
- `-p no:cov` alone is **wrong**: it blocks the plugin, so the `--cov...` options in addopts become unknown and pytest
  stops with a usage error.
- pytest-cov's own switch is `--no-cov`. In 7.1.0 `CovPlugin.__init__` returns early with `_disabled = True` when
  `options.no_cov` is set, so no `Coverage` is started and no report or data file is written. `pytest_sessionstart`
  also returns at once. Read in `pytest_cov/plugin.py`, lines 236-238 and 281-284 of the installed copy.
- `--no-cov` is itself unknown when pytest-cov is not installed, so it may only be passed when the plugin is present.
- Why coverage_map stays in the tree (7.4 left it there on purpose):
  - Coverage's `source = <scope>` in the shim rc is relative to the cwd.
  - `load_map` keeps only measured files under `cfg.root` (`realpath` prefix).
  - pytest's `testpaths` apply only when pytest is invoked from the rootdir with no arguments.
  - Running from a throwaway folder would therefore measure or collect the wrong files.

  7.4's `scratch.current` is fine for `affected_tests` (explicit test paths plus `--rootdir`), but not for "run the
  whole suite as the project does".

### 3.2 The change

1. **Probe and "is pytest-cov loaded"** (`runner/affected_tests.py`, R1-2):
   - `XDIST_PROBE` becomes a three-word probe: pytest, xdist, `pytest_cov`, each found with
     `importlib.util.find_spec`. The parse check `len(words) != 2` becomes `!= 3`. `pytest_available` returns
     `(pytest, xdist, cov)`. Every caller that unpacks it is updated. At 9fc5675 the only caller is `characterize.run`
     (line 762, reads `probe[1]`), and no test checks the 2-tuple or these command lines (grep for
     `pytest_available`, `XDIST_PROBE`, `no-cov` in `tests/`). The builder re-greps before changing it.
   - **Installed is not loaded.** `--no-cov` is a pytest-cov option. When pytest-cov is installed but not loaded,
     pytest stops with "unrecognized arguments: --no-cov". That happens with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` (unless
     `-p pytest_cov` brings it back) and with `-p no:cov` or `-p no:pytest_cov` in the ini `addopts` or in
     `PYTEST_ADDOPTS`.
   - So a helper `cov_flag(cfg, env) -> list[str]` returns `["--no-cov"]` only when all of these hold:
     the probe found `pytest_cov`; `PYTEST_DISABLE_PLUGIN_AUTOLOAD` is unset or empty in the env passed to the child,
     or the addopts name `-p pytest_cov`; and neither the ini `addopts` (read with the same
     `pytest.ini`/`pyproject.toml`/`tox.ini`/`setup.cfg` lookup the existing ini helpers use) nor `PYTEST_ADDOPTS`
     contains `no:cov` or `no:pytest_cov`.
   - **Safety net, one retry.** Detection reads text, so it can miss a case (a conftest `pytest_plugins` trick, an
     ini file it does not parse). In `run_suite`, `run` and `run_cases`, if the exit code is 4 (usage error) and the
     output contains `unrecognized arguments: --no-cov`, run once more with the flag removed. The retry is logged in
     the result (`"no_cov_retry": true`) and counts against the same timeout or deadline.
2. **`coverage_map.run_suite`:**
   - append `cov_flag(...)` (`--no-cov` only when pytest-cov is loaded, item 1);
   - append `--junitxml=<tempdir>/junit.xml` (the last `--junitxml` wins over addopts, as in `affected_tests`), in a
     `TemporaryDirectory` that is deleted afterwards;
   - keep `-p no:cacheprovider`.

   The cwd stays the tree (D4 (a)).
3. **Tree check after the run** (D4 (a)):
   - Before and after the suite, run `git status --porcelain=v1 -z --untracked-files=normal` in the tree (fails open:
     no git or an error means no check).
   - **Already-dirty paths (R1-3).** Comparing status lines alone misses a file that was already modified or
     untracked before the run (` M junit.xml` before and after). So, before the run, record a content fingerprint for
     every path the first status lists: `git hash-object --stdin-paths` in one call, falling back to
     `(size, mtime_ns)` from `os.stat` if that fails. After the run, fingerprint the same paths again. A path counts
     as changed if its status line is new or gone, or its fingerprint differs (a deleted path counts as changed).
   - Paths under `.legacyguard/` are excluded from both lists, so the index's own writes are never reported.
   - Untracked folders shown as one `dir/` entry are fingerprinted by walking them only if they hold at most 200
     files; otherwise only their presence is compared (stated in the note).
   - Paths that changed during the run are reported in `/legacyguard:index`'s output, at most 10 named: "The test suite
     changed these files in your tree: junit.xml, ... (LegacyGuard does not undo this)".
   - Nothing is restored or deleted. These are the developer's files.
   - `cmd_index` prints it. `refresh` returns it in `report["tests"]["changed_files"]`.
4. **Zero pairs is visible (D10 (a)):** in `coverage_map.build`, when the suite exit is 0 or 1 and `rows == 0` while the
   harvest recorded at least one function, set the status to "ran, but coverage recorded no test-function pairs (a
   coverage plugin in the project's pytest options may have replaced LegacyGuard's)". "Suite status: ok" alone is
   never printed with 0 pairs again.
5. **Same exposure in the other runners (D6 (a)):**
   - `affected_tests.run` and `run_cases` (characterize's candidate runs) also run under the project's addopts.
     Pytest-cov there costs time. With `--cov-fail-under` it makes the exit 1, which neither runner misreads today
     (both read junit per case; `run_cases` treats only exits 2, 3 and 4 as collection failures).
   - Under `cwd_mode off` (the real tree read-only under the OS sandbox), pytest-cov's `.coverage` write would fail at
     session end. That can turn a pass into an internal error (exit 3). This is inferred, not run.
   - Add `cov_flag(...)` to both, with the same one-time retry (item 1). Their own `--junitxml` already wins over
     addopts.
6. **Not done** (§8):
   - `-o addopts=""`: it also drops options a suite needs to run at all (`-p` plugins, `--ds`, `--import-mode`,
     markers).
   - Other output-writing addopts (`--html=`, `--report-log=`, `--alluredir=`): they still write into the tree. §3.2
     item 3 reports them.

### 3.3 Option D4 (b), not recommended now

Run the coverage suite under `os_sandbox.wrap` with the tree read-only and `.legacyguard/` plus the temp folder
writable. That guarantees an unmodified tree. But it blocks the network and every in-tree write for the developer's
whole suite (for example a `.hypothesis` folder in the cwd), which changes which tests pass and therefore what is
harvested. Whether sandbox-exec and bwrap allow a writable sub-folder inside a read-only bind would also have to be
checked first. bwrap does when the binds are ordered; sandbox-exec's rule order needs a test.

### 3.4 Tests (new `tests/test_coverage_map.py`)

Needs pytest-cov in the target interpreter: D5 (a) adds `pytest-cov==7.1.0` to `requirements-dev.txt`, and the module
skips without it. The fixture is a git repo with `pkg/calc.py`, `tests/test_calc.py` (2 tests), a tracked
`junit.xml`, and `pytest.ini` with `addopts = --cov=pkg --cov-report=xml --cov-fail-under=99 --junitxml=junit.xml`.

| Test | Checks |
|---|---|
| `test_f5a_pairs_with_cov_addopts` | `refresh(cfg, with_tests=True)` maps more than 0 test-function pairs, and both tests map to `pkg/calc.py::add`. |
| `test_f6a_tree_unchanged` | After the run, `git status --porcelain` equals its state before. The tracked `junit.xml` is byte-identical, and there is no `coverage.xml` or `.coverage` in the tree. |
| `test_f6b_changed_files_reported` | A test in the fixture writes `out.txt` into the cwd. The index output names `out.txt` and the file is left in place. |
| `test_f5b_no_cov_only_when_installed` | Monkeypatch the probe to "no pytest-cov". The command line has no `--no-cov`, and a plain fixture with no cov addopts still maps pairs. |
| `test_f5c_zero_pairs_status` | Force `load_map` to return 0 with a non-empty harvest. The status text is the new one, not "ok". |
| `test_f6c_affected_tests_no_cov` | In `tests/test_affected_tests.py`: with the cov addopts fixture, `run` and `run_cases` return passed cases, and no `.coverage` appears in the tree. |
| `test_f5d_plugin_not_loaded` | pytest-cov installed but not loaded, three variants: (1) `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` in the env, (2) `addopts = -p no:cov`, (3) `PYTEST_ADDOPTS="-p no:pytest_cov"` (fixtures with no `--cov` options, else pytest errors on its own). `cov_flag` returns `[]` for each, `refresh` maps pairs, and no usage error is reported. A fourth variant forces `cov_flag` to return `["--no-cov"]` on variant (1) and checks that the one retry runs and the result has `no_cov_retry` set. |
| `test_f6d_already_dirty_junit` | The tracked `junit.xml` is modified **before** the run (status ` M` before and after), and the fixture's addopts rewrite it. The report names `junit.xml` (its fingerprint changed). A second dirty file that the suite does not touch is not named, and nothing under `.legacyguard/` is named. |

### 3.5 Acceptance

- With pytest-cov addopts, `/legacyguard:index` maps pairs (> 0) and leaves the tree byte-identical in the fixture.
- An in-tree write by a test is named, not hidden and not undone.
- No usage error appears when pytest-cov is absent, or installed but not loaded.
- A file that was already dirty and is rewritten by the suite is named.

### 3.6 Risks

- `--no-cov` also silences coverage that a project's conftest reads (rare).
- A project that passes `--cov` through `PYTEST_ADDOPTS` is covered too, because `--no-cov` wins.
- A project that starts coverage another way (a `coverage` sitecustomize, `COVERAGE_PROCESS_START`) is not handled.
  It is listed in §8.
- `git status` on a huge tree adds time. It is bounded by a 20 s timeout and fails open. Fingerprinting dirty paths
  adds one `git hash-object` call per side.
- `--no-cov` behaviour was read in pytest-cov **7.1.0 only**. Older or newer pytest-cov versions are not verified;
  the one-time retry covers a version that lacks the option, not one that treats it differently.
- **Side effects of D5 (a) (R1-6):**
  - pytest-cov 7.1.0 requires `coverage[toml]>=7.10.6` and `pytest>=7`. Installing it raises the dev environment's
    coverage above the product's `coverage>=7.4` floor (`legacyguard/requirements.txt`), so that floor is no longer
    tested by the dev suite. Record it in §8, or add a CI job that pins `coverage==7.4.*` without pytest-cov (the
    F5/F6 tests skip there).
  - pytest-cov then auto-loads in LegacyGuard's own test runs and in every target subprocess the tests start with
    the dev interpreter. With no `--cov` options it is idle, but it is loaded.
  - With D6 (a), `--no-cov` then appears in every characterize and affected-tests command line in those tests. Any
    existing test that compares a command line or the probe's 2-tuple must be updated (none found at 9fc5675; the
    builder re-greps).

## 4. F7: classmethods lose the planted-bug matrix

### 4.1 Cause, confirmed in code

- `mutants.generate` parses the function's text, which starts at the `def` line (tree-sitter's `function_definition`
  node). Its `fn.decorator_list` check (line 667) therefore never sees a decorator.
- The worker resolves a classmethod to the bound method `getattr(owner, name)` (`lg_worker.py` around line 535).
  `_compile_variant` (line 3234) compiles the text again in the module's globals and returns the plain function
  `namespace[name]`, without the class binding.
- The identity check (`_run_mutants` line 3260, `_mutant_matrix` around line 3308) calls it with the item's arguments,
  so `cls` is missing. It reports "the function behaves differently when recompiled on its own".
- This is the same code for the **normal diff path** (`diff._with_mutants` puts `mutants` in OLD-A's spec, and the worker
  runs `_run_mutants`). Every edited classmethod there also gets no confidence score today.
- Other bindings:
  - A **staticmethod** resolves to `raw.__func__`, a plain function, so recompiling is correct.
  - A **property** resolves to `raw.fget` with the owner and `make_self`, called like a method, so recompiling is
    correct.
  - An **instance method** is the raw function plus `make_self`, so recompiling is correct.

### 4.2 The change (`runner/lg_worker.py`, standard library only)

In `_compile_variant(fn, source, name)`, after compiling:
```python
new = namespace[name]
if inspect.ismethod(fn):                       # a classmethod resolved as owner.name (bound to the class)
    return types.MethodType(new, fn.__self__)
return new
```
Nothing else changes. The identity check then compares like with like. A recompiled function that still behaves
differently (zero-argument `super()` has no `__class__` cell, name-mangled `__x` attributes, other decorators such as
caches) keeps the existing "behaves differently" reason, so the change can never give a score on a function that does
not match itself.

Optional, no behaviour change: the docstring of `mutants.generate` says "None when decorated". That is not true for
tree-sitter text, so correct it to: "decorators are not in the text; the worker's identity check catches a decorator
that changes behaviour".

### 4.3 Tests

| Test | File | Checks |
|---|---|---|
| `test_f7a_classmethod_matrix_characterize` | `tests/test_characterize.py` | Fixture class `Shape` with `@classmethod def from_sides(cls, a, b)` that returns `cls.__name__ + str(a * b)` (the binding matters). The report shows "catch X of Y planted bugs" with Y > 0, and no "recompiled on its own" note. |
| `test_f7b_classmethod_diff_confidence` | `tests/test_mutants.py` or the diff tests | An edit to the body of that classmethod in the normal diff path gives `Result.mutants_total > 0`. |
| `test_f7c_static_property_unchanged` | `tests/test_characterize.py` | A `@staticmethod` and a `@property` in the same fixture still get planted-bug scores (non-regression), and their reports are unchanged from before the fix. Compute the expected values on the fixture before the change and pin them. |
| `test_f7d_super_still_refused` | `tests/test_mutants.py` | A method using zero-argument `super()` still reports "behaves differently when recompiled on its own". This pins the safe path. |

### 4.4 Acceptance

- Classmethods get planted-bug scores in both characterize and the diff path.
- Staticmethod, property and instance-method results are unchanged.
- The identity check still refuses functions that do not survive recompilation.

### 4.5 Risks

- Very small. `fn.__self__` is the owner class the worker resolved. Targets come from definitions (the qualname of the
  `def`), so `__self__` is the class that defines the classmethod. A subclass that inherits it is not a separate
  target, so the recompiled variant is bound exactly as the original resolved one.

## 5. F3 (optional, cheap): a whole-file run drops earlier per-method blocks

Today a whole-file run regenerates the file. Blocks of functions it did not run (count cap or time) vanish, and the
report says only "not run in this call".

- **D7 (a), note only (recommended):** in `_finish_file`, when there is no qualname and `old_text` exists, compare
  `parse_blocks(old_text)` qualnames with the new blocks. For each qualname that had a block and has none now, add one
  note: "removed the earlier tests for q (this run did not characterize it: <its row note>); run again with ::q to get
  them back".
  - Test `test_f3a_whole_file_names_removed_blocks`: `::f9` first, then a whole-file run that caps before `f9`. The
    note names `f9`.
- **D7 (b):** keep the old blocks of functions not run in this call, with merge semantics, including the kept-failure
  refusal. This is better for users, but changes what a whole-file run means. It belongs to a later build.

## 6. Order of work, and the whole-suite check

Order of work:
1. F7. It is the smallest and independent.
2. F1.
3. F2. It touches the same `_work` code as F1, so it goes after F1.
4. F5/F6.
5. F3 (a) if chosen.

After each step, run the touched test files alone. At the end, run the whole suite once, alone:
`.venv-dev/bin/python -m pytest -q`. Expected: 976 passed and 11 skipped, plus the new tests (about 20). The new
coverage-map tests skip without pytest-cov.

## 7. Re-run on arrow after the build (optional, D9)

Re-run in a **fresh** clone `$W/repos/arrow-076fd55e-fixcheck` at `2c1f5185...` with its own venv. Do not use the
check's main clone: D4 of the check is still pending on it. Re-run these targets through the skill's command line:

| Target | Expected |
|---|---|
| T06 `api.py::get` | One row and no "did not run" drops, with cases from literal calls or a reason other than "did not run". |
| T16 then T17 then T18 | The parser file has exactly one `_parse_token` block, and pytest's case count equals the report total. |
| T20, T21 | 8 functions with cases when 8 have inputs. The count cap is worded apart. No "Time budget hit" unless a clock limited. With F3 (a), T21's report names the removed blocks. |
| T08, T11, T18 | A planted-bug score instead of "recompiled on its own". |
| The harvest-arm `/legacyguard:index` | More than 0 test-function pairs, and `git status` unchanged (`junit.xml` untouched). |

**Is this tuning?** arrow is not a held-out set, and these fixes were designed from arrow's findings. A re-run on
arrow shows that the specific failures are gone (a regression check on the finding project). It is **not**
independent evidence that the fixes generalise. The acceptance criteria are the fixture tests in §§1-5. The arrow
re-run is reported as "re-check on the finding project", and its numbers are not merged into any headline. Do not use
the held-out sets for it.

## 8. Limits after this build (to record)

- A project decorator named `overload`, used bare, is treated as a stub.
- With conditional or repeated definitions, characterize uses the last definition's source. The diff pipeline and the
  static checks also use the last definition, so a parameter removed from an `@overload` stub is not reported, and a
  conditional `def` can pick the branch that does not run (pre-existing).
- Property accessors: characterize skips `@x.setter`/`.deleter`/`.getter` and characterizes the `@property` getter.
  The diff pipeline still keys on the last definition, so an edit to a getter's body is not seen when a setter
  follows it, and a changed setter is reported with the setter's text and params (pre-existing, §1.3).
- Whole-file runs reach 8 functions only when everything before the run phase takes under about 6 to 7 s.
- Clock-only readers still use run slots in whole-file runs.
- `--no-cov` handling is verified on pytest-cov 7.1.0 only. With D5 (a), the dev suite no longer tests the product's
  `coverage>=7.4` floor.
- Other output-writing addopts (`--html=`, `--report-log=`, `--alluredir=`) and tests that write into the cwd still
  change the tree during `/legacyguard:index`. They are now reported, not prevented. D4 (b) would prevent them.
- Coverage started outside pytest-cov (`COVERAGE_PROCESS_START`, a sitecustomize) can still empty the coverage map.
  The new status text makes it visible.
- Recompiled planted bugs still lose zero-argument `super()`, name mangling and behaviour-changing decorators. The
  identity check refuses those, with an unchanged reason.
- F4 (pickled-self harvest items filling the 60-input cap) is not in scope. It is a candidate for a later build.

## 9. Open decisions (recommended option first)

- **D1. Which decorators mark an `@overload` stub.**
  - (a) Any bare decorator whose last dotted part is `overload` (`overload`, `typing.overload`, `t.overload`,
    `typing_extensions.overload`). **Recommended:** simple, ast-free, and covers aliases.
  - (b) Only names imported from `typing` or `typing_extensions`, resolved through the file's imports. Stricter, but
    more code.
- **D2. Same qualname defined more than once, after the stubs are removed.**
  - (a) Characterize the last definition, with a note. **Recommended.**
  - (b) Skip it with the reason "defined N times".
- **D3. F2 budget.**
  - (a) The run phase gets what the later phases do not need (`clock.left() - MARGIN_S - reserve_after`, at most 45 s
    by construction, no extra cap), so 8 functions are reachable whenever everything before the run phase took under
    about 6 to 7 s (arrow: about 1 s, so 44 s and 8 functions). **Recommended.**
  - (b) Raise `SHARE_RUNS_S` to 38 and cut `SHARE_PYTEST_S` to 17.
  - (c) Keep the budget, set `MAX_FUNCTIONS` = 6, and only fix the wording.
- **D4. F5/F6 tree protection.**
  - (a) `--no-cov` when pytest-cov is loaded (with a one-time retry without it on "unrecognized arguments"), our own
    `--junitxml` path, and a before/after `git status` plus content-fingerprint report of changed files (nothing
    undone). **Recommended.**
  - (b) Also run the coverage suite under the OS sandbox with the tree read-only except `.legacyguard/`.
  - (c) `-o addopts=""`.
- **D5. pytest-cov for the tests.**
  - (a) Add `pytest-cov==7.1.0` to `requirements-dev.txt`, so CI runs the F5/F6 tests (one PyPI package).
    **Recommended**, with the side effects in §3.6: coverage rises to >=7.10.6 in the dev env (the `>=7.4` floor is
    untested), and pytest-cov loads in the dev suite and its target subprocesses.
  - (b) No new dependency; the tests skip without it, and CI never runs them.
- **D6. `--no-cov` in `affected_tests.run` and `run_cases` too.**
  - (a) Yes. **Recommended:** speed, plus the `cwd_mode off` exit-3 risk.
  - (b) Coverage map only.
- **D7. F3.**
  - (a) A note naming the removed blocks. **Recommended**, cheap.
  - (b) Keep the old blocks of functions not run.
  - (c) Leave as is.
- **D8. Existing files with exact duplicate blocks.**
  - (a) Collapse them on the next merge, with a note. **Recommended.**
  - (b) Leave them (they stay broken until a whole-file run).
- **D9. Arrow re-run after the build.**
  - (a) Yes, in a fresh clone, reported as a re-check on the finding project, not as independent evidence.
    **Recommended.**
  - (b) Fixture tests only.
- **D10. Zero-pairs status text.**
  - (a) Yes. **Recommended.**
  - (b) No.
