# Sprint 7.7 build spec: `/legacyguard:characterize <file[::qualname]>` (ROADMAP D3)

Researcher agent, 2026-11-30, main at d99a074 ("Fix pid collisions with input numbers"). Plan only: no product code,
no commit. Starting point: row 7.7 of docs/research/2026-11-sprint7.md; where the code says otherwise the row is
corrected (section 1). **Reviewer rounds 1-3: REVISE; round 4: REVISE with two non-blocking items, folded in by the user's choice
(no fifth plan review; the build reviewer checks R4-1 and R4-2). All rounds are folded into the body, which agrees with
section 0 everywhere; section 0 only records what changed and why. The implementer follows the body.**

## User decisions (coordinator fills this in)

- 2026-11-30, asked after reviewer round 4 (REVISE, 2 non-blocking items): **fold round 4 into the plan and build**
  (no 5th plan review; the build reviewer checks both items).
- 2026-11-30: **D1-D12 accepted as recommended** (D1 (a) developer only; D2 (a); D3 (b) for project classes, (a) for
  third-party; D4 (c); D5 (a); D6 (a); D7 (a); D8 (a); D9 (b); D10 (a); D11 (a); D12 caps as listed).

## 0. Reviewer corrections

### Round 1 (reviewer, 2026-11-30), all folded into the body

- R1-1 Acceptance fixture `discount(total)` (the `clamp` boundary mutant was equivalent); test 11 reads junit and
  requires exactly the boundary cases to fail with an AssertionError (§9 tests 10, 11; §8 report).
- R1-2 The matrix run passes run-A positions (`indexes`) so `self` is rebuilt the same way; credited only when the
  `self` recipe matches (§5.3, §6; test 10b).
- R1-3 The skill's `!` command runs under the Bash tool's 2-minute timeout; a hard internal deadline and per-phase
  shares; a time-driven function cap; empty-string expansion of an omitted argument (§3.1, §8; test 1b).
- R1-4 Candidate file next to the final one, `os.replace` after the final pass, a lock, a `target=` check (§7.2, §7.3).
- R1-5 File name from the relative path with a `__` separator (§4.6, §7.1).
- R1-6 Expected values holding an absolute path of this machine are refused (§4.1; test 3).
- R1-7 Low-entropy nondeterminism: draw detection in run A, residual disclosed, injectable seeds (§5; test 3).
- R1-8 The sandboxed pytest run sets no `PYTHONPATH` (§7.3; test 15).
- R1-9 A case missing from junit is removed; xdist off; Django without pytest-django refused (§7.3; §12).
- R1-10 Raises that never entered the function and possible sandbox refusals are dropped (§4.3; test 5b).
- R1-11 `::qualname` merge keeps imports; the Stop/PreToolUse test checks skip recorded characterize files (§7.2,
  §7.4; test 14). **Corrected by R2-2.**
- R1-12 Objects: a case is skipped when any asserted attribute has no literal (§4.5, D3).
- R1-13 Greedy cover over inputs is our adaptation of μTest's assertion minimization (§2, §6).

### Round 2 (reviewer, 2026-11-30), all folded into the body

- **R2-1 Stale body text.** The body was rewritten section by section to agree with round 1: §1 item 10, §2, §3.4,
  §3.5, §4.1-4.3, §4.6, §5.2-5.4, §6, §7.1-7.3, §8, §9 (tests 1b, 3, 5b, 10b, 12b, 13, 14, 15, 17), §12. Explicit-path
  collection is now verified: `_pytest/python.py::pytest_collect_file` (in `.venv-dev`, pytest for Python 3.12) skips
  the `python_files` match when `parent.session.isinitpath(file_path)`, read here. Test 12b stays as a pin; the
  `.bak` fallback is gone.
- **R2-2 The test-check skip.** `audit._test_with_code` (audit.py 301-317) does not call `check_test_file`; it records
  a separate `test_edited_with_code` RISK. The only caller of `check_test_file` is `checks.run_checks` (line 499),
  which also serves PreToolUse and `ci.run`. A header digest alone is forgeable: Claude could Write a characterize file
  with assertions removed and a recomputed digest. Now the skip needs a guard-side record:
  - characterize writes `.legacyguard/characterize.json` `{rel path: sha256}` after each successful write;
  - `run_checks` skips `check_test_file` only when the after-text's sha256 equals the recorded value for that path;
  - a valid header with an unrecorded digest is checked as before;
  - `_test_with_code` is left unchanged (see §7.4 for why).
  Test 14 covers all three paths.
- **R2-3 D4 (c) and nested NaN.** `assert result == expected` fails for `[nan]` before `_kinds` runs, so nested NaN
  stays skipped under (c). `_kinds` uses exact types. Known-safe stdlib subclasses that canon writes as plain literals
  are mapped to their family: namedtuple to tuple; OrderedDict, defaultdict and Counter to dict. Any other subclass
  gets its own `module:qualname` kind, so the sandboxed run removes such cases (§4.2, D4).
- **R2-4 Clock reads were too broad** (the project-only rule below is replaced by R3-2). `_fake_time` and `_fake_time_ns` tick for every caller (logging included), and
  `_CLOCK["reads"]` counts reads during argument building and the self build too. Run A now counts only
  `project_reads`: readings whose caller passes `_from_project`, taken between snapshots made immediately before and
  after `fn(...)` (§5.3).
- **R2-5 Draw detection details.**
  - `_DJ_RANDOM.getstate()` is added.
  - numpy's `get_state()` is compared by its name, key-array bytes, position, has_gauss and cached gaussian, never by
    `==` on the tuple.
  - "Low-entropy" is defined by shape (bool, None, a small int, a short str, a container of at most 4 items, any
    raise), not by reordering, which can never reach the filter (§5.3).
- **R2-6 An installed copy could be tested.** After the import, the generated header raises ImportError unless
  `Path(subject.__file__).resolve()` lies inside the expected folder (root plus `sys_rel`, or a source root). Path
  entries are added only if absent (§4.6).
- **R2-7 Budget overruns.** Characterize mode gives every call a 1.5 s limit (`call_limit`). Each function's budget
  is its share minus one call limit. The last-resort `self` search is skipped. Each function gets a mutant budget of
  matrix share / n, passed in the plan. The import probe counts against the run share (§8.1).
- **R2-8 Targets without a code object.** For builtin aliases, `functools.partial` objects and callable instances,
  `entered` is unknown: raise cases are dropped as "cannot tell whether the error came from the arguments", and
  returns are kept. A wrapper without `functools.wraps` makes binding errors look "entered" (limit). A
  `PermissionError` without an errno is kept (real behaviour); only OSError with errno EPERM, EACCES or EROFS is
  dropped (§4.3).
- **R2-9 Path spellings.** The machine-path refusal matches both the given and the resolved form of each path
  (`/var/folders/...` and `/private/var/...`, a tree reached through a symlink) (§4.1).
- **Accepted residuals:**
  - `a_/b.py` and `a/_b.py` both flatten to `a___b`; the `target=` check turns that into a refusal (§12).
  - A project with `python_files = *.py` collects a stale `_lgcandidate_*` file until the next run deletes it (§12).
- **Decision comments folded into §11:**
  - D4: (c) with R2-3, else (b).
  - D8: with R2-4 and R2-5.
  - D9: (b) with the `__file__` check.
  - D11: (a) only with the guard-side record.
  - D12: with the R2-7 budgets.
- **Disagreements:** none.

### Round 3 (reviewer, 2026-11-30), all folded into the body

- **R3-1 Building `self` is time-bounded too.** The call limit covered only `fn(...)` inside `_with_timeout`. Building
  `self` happens outside it, with no limit:
  - `_instance_maker` probes every repo constructor call, up to 4 `_synth` variants and `owner()` (lg_worker.py
    730-785);
  - `_call_once_inner` rebuilds `self` per input in `_build_args`, under `setup_phase()`, before `_with_timeout`
    (2653-2661).
  A hanging `__init__` blocked the run until the `_run_worker` timeout. In characterize mode, each `_instance_maker`
  probe and each `_build_args` now runs in `_with_timeout(..., call_limit)`. A timeout there is `setup_failed`,
  "building self timed out". §4.4 and §8.1 now give the bound as imports + n × (budget + 2 × call limit), and test 17
  checks that form.
- **R3-2 Clock reads through library helpers.** R2-4 counted a reading only when its immediate caller was project
  code, so `django.utils.timezone.now()`, `arrow.now()`, `pendulum.now()` or a shared helper package outside the tree
  were never counted. For example, `timezone.now().hour < 12` is frozen at 12:00 in A and real in B and C, so the
  three can agree by chance and give a flaky bool case. Now every frozen or real clock reading taken while
  `_IN_CALL["active"]` is set counts, unless a `logging` frame is on the stack (§5.3). Test 3 adds `morning()`, which
  reads the clock through a helper module on `sys_path` outside `cfg.root` and returns a bool. It must be dropped,
  while `logs_then_true` stays kept.
- **R3-3 §12 states that "any raise" counts as low-entropy on purpose.** The cost is a lost raise case, never a false
  pass.
- **Optional items, all taken:**
  - §4.6's snippet now matches its rules: with `sys_rel == ""` the root is only appended, and the `__file__` check
    accepts `_HOME` or any source root.
  - Test 3 `keys` asserts only on the probed two-word input (supplied as a repo example call) and on single-word
    inputs.
  - `characterize.json` is written atomically (temp file, then `os.replace`) under the lock (§7.3).
- **Disagreements:** none.

### Round 4 (reviewer, 2026-11-30), folded into the body by the user's choice

- **R4-1 The `__file__` check compares the exact file** (§4.6 snippet and rules; test 15). With `sys_rel == ""` a
  folder check accepted any file under the root, including a non-editable install in `<root>/.venv/.../site-packages`.
  The header now requires `Path(subject.__file__).resolve() == (_ROOT / "<rel path>").resolve()` (the `__init__.py`
  for a package). The `_inside` helper is gone; `_HOME`/`_SOURCES` remain only for `sys.path`. Test 15's
  installed-copy case puts the copy inside `<root>/.venv/...`.
- **R4-2 The event loop's own clock readings do not count** (§5.3; test 9). `_finish` runs coroutines through
  `asyncio.run` while `_IN_CALL` is set, and `BaseEventLoop._run_once` reads `self.time()`, i.e. the patched
  `time.monotonic`, every pass. Every low-entropy async result was therefore dropped. A reading is now skipped when
  its caller is `BaseEventLoop.time` called from `BaseEventLoop._run_once`, matched by code object. Project code
  calling `loop.time()` still counts. Test 9 adds `async def ready(): return True`, which must be kept.
- **Disagreements:** none.

## Summary

`/legacyguard:characterize pkg/pricing.py` (or `pkg/pricing.py::Cart.total`) writes
`tests/legacyguard/test_characterize_pkg__pricing.py`. It is plain pytest, with one parametrized test per function and
outcome kind, built from the inputs the guard already makes (harvested test args, repo examples, grid, Hypothesis).

Each input runs three times on the working tree in fresh cold worker processes:
- once with the guard's frozen clock and seeds;
- twice without them, with different hash seeds and different working folders.

An input is kept only when:
- all three runs agree on the return value or exception, and on the effect on mutable arguments and on `self`;
- no blocked, stubbed or timed-out call happened;
- it entered the function body;
- it is not a low-entropy outcome that read randomness or the clock (any reading during the call outside logging, R3-2).

Selection: each distinct outcome class first, then inputs that catch planted bugs no kept input catches yet. This
is a greedy set cover over inputs, our adaptation of Fraser & Zeller's assertion minimization. At most 10 cases per
function.

Only values with an exact Python literal form that hold no absolute path of this machine are written; the rest are
skipped with a reason. The candidate file is run under pytest in the OS sandbox. Failing or unrun cases are removed
and the file is run again; only then does it replace the old file.

The report lists kept and skipped cases with reasons. The file header says the tests pin current behaviour, not
correct behaviour (Feathers). No new dependency.

## 1. What the row got right, and what the code changes

Right: the three-run agreement, dropping io/blocked/timeout inputs, the selection order, no syrupy/ApprovalTests,
the sandboxed run with removal of failing cases, and sharing the literal writer with pin.

Corrections found in the code:

1. **The warm server ignores `deterministic`.** `lg_server.serve` calls `W.prepare(init)` once (lg_server.py 138), so
   a later request with `deterministic: False` runs in a forked child that still has the frozen clock. Every
   characterize run is cold.
2. **Every worker shares `PYTHONHASHSEED=0`** (`indexer/coverage_map.clean_env`), and `affected_tests.run` does too.
   Runs B and C and the sandboxed pytest run get their own seeds (§5.2).
3. **One `scratch.for_trees` block gives every run the same working folder.** Characterize calls `_run_worker`
   outside any block, so `scratch.current` prepares one folder per call (scratch.py 572-586).
4. **The worker records only the exception's class name.** A characterize-only `type_ref` (`module:qualname`) is
   added.
5. **The worker does not say how `self` was built per input.** A characterize-only `self_recipes` list is added.
   `_instance_maker` rotates recipes by input position.
6. **`_run_mutants` stops at the first killing input, uses its own enumerate index, and mutates only changed
   lines.** Characterize adds a kill matrix, run-A positions (`indexes`), and a whole-function gate.
7. **`pytest.raises(match=...)` is `re.search` against the message plus PEP 678 notes**
   ([pytest reference](https://docs.pytest.org/en/stable/reference/reference.html)). The plan asserts the exact type
   and `str(...) ==` the message (§4.3).
8. **`affected_tests._parse_junit` folds parametrized cases**, and `affected_tests.run` sets `PYTHONPATH`. A new
   `run_cases` keeps per-case ids and sets no `PYTHONPATH` (§7.3).
9. **Two pin bugs:**
   - `build_pinned_test` adds only `parents[2]` to `sys.path`, ignoring `sys_rel` and `source_roots`;
   - methods are called as `Cls().method(...)`;
   - `== float("nan")` can never pass.
   D9 decides whether they are fixed.
10. **Time limit.** Each `!` command in a skill runs under the Bash tool's default 2-minute timeout, and a killed
    command aborts the invocation; an omitted named argument expands to an empty string
    ([Claude Code docs: skills](https://code.claude.com/docs/en/skills), opened 2026-11-30). Characterize therefore
    has a hard internal deadline of 90 s (§8.1).
11. **`check_test_file` has one caller,** `checks.run_checks` (checks.py 499), shared by PreToolUse, Stop and
    `ci.run`. `audit._test_with_code` records a separate RISK.

## 2. Sources

- Feathers: a characterization test records what the code actually does, not what it should do, and is kept unless
  the behaviour is confirmed to be a bug. — [Michael Feathers, "Characterization Testing"](https://michaelfeathers.silvrback.com/characterization-testing)
  (opened 2026-11-30). The book *Working Effectively with Legacy Code* (ch. 13) is the original; it was not opened
  here.
- Fraser & Zeller 2010, μTest, section 4 (PDF opened and read, pages 1-6):
  - assertions come from running a test on the original and on every mutant;
  - they are minimized *within each test case* ("finding a subset for each test case that is sufficient to detect all
    mutations") as a minimum set cover, with a greedy heuristic: best assertion first, then the one that detects the
    most undetected mutants;
  - comparing objects across traces is unsafe because of memory addresses;
  - string assertions are used only "if no memory locations are included in the string".
  — [Fraser & Zeller, "Mutation-driven Generation of Unit Tests and Oracles", ISSTA 2010](https://www.st.cs.uni-saarland.de/publications/files/fraser-issta-2010.pdf)
  **Inference (ours):** applying the same greedy cover to choose *inputs* across a function is an adaptation, not
  something the paper evaluates.
- syrupy 7.0.3 (2026-11-21): `Requires-Python >=3.11`, pytest >=8. — [PyPI: syrupy](https://pypi.org/project/syrupy/)
- ApprovalTests 21.1.0 (2026-11-22): `Requires-Python >=3.11`, tested on 3.11-3.15. The page also says "We support
  python 3.10 and above"; it contradicts itself, and the metadata says 3.11. — [PyPI: approvaltests](https://pypi.org/project/approvaltests/)
- Claude Code skills: the 2-minute timeout for `!` commands; a named placeholder with no argument expands to an empty
  string. — [Claude Code docs: skills](https://code.claude.com/docs/en/skills)
- pytest: `raises(match=)` uses `re.search` on the string and its `__notes__`. — [pytest reference](https://docs.pytest.org/en/stable/reference/reference.html).
  Explicit-path collection: `_pytest/python.py::pytest_collect_file`, read in `.venv-dev`.
- **Inference:** syrupy or ApprovalTests would be a new dependency of the *target* project, whose interpreter can be
  older than 3.11 (the worker is documented to run on 3.9). The row's decision holds.

## 3. Wiring

### 3.1 Skill file: `legacyguard/skills/characterize/SKILL.md` (new)

```
---
name: characterize
description: Developer writes characterization tests (current behaviour, not correct behaviour) for a file or one function under tests/legacyguard/.
argument-hint: <file[::qualname]> [force]
arguments: target force
disable-model-invocation: true
allowed-tools: Bash(python3 *lg.py*)
---

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lg.py" --skill characterize "$target" "$force" 2>&1`

Show the output above to the developer as it is.
```

An omitted `force` arrives as `""`. `cmd_characterize` accepts `""`, `force` and `--force`, and refuses anything else
in that slot.

### 3.2 `scripts/lg_more.py`

- `register`: a `characterize` sub-parser with `target` and an optional `force` (`nargs="?"`, default `""`).
- `cmd_characterize(args)`:
  - `cfg = _cfg()`;
  - parse `target` (§3.4);
  - `report = characterize.run(cfg, rel, qualname, force=...)`, then `print(characterize.render_report(report))`;
    return 0.
  - `characterize.Refused` becomes `sys.exit(text)`, which `lg.main` prints under `--skill`.
  - Any other exception prints "characterize stopped: <type>: <message>". The final file is untouched (§7.3).
- `_literal` and `build_pinned_test` move to `guardlib/pytestgen.py`; `cmd_pin` imports them from there. Nothing else
  imports `lg_more._literal` (grep), so no alias is kept.
- `cmd_pin`'s docstring ("the only guard write outside .legacyguard/ ... (D-028)") names characterize as the second
  such command. CLAUDE.md's skill list and the skills table in `legacyguard/README.md` gain it.

### 3.3 New `guardlib/characterize.py` (guard side; never runs project code in process)

- Public: `run(cfg, rel, qualname=None, force=False, seeds=None) -> Report`, `render_report(report) -> str`,
  `class Refused(Exception)`.
- `seeds` is for tests only: `(seed_b, seed_c, seed_pytest)`.
- Module constants (not config; tests monkeypatch them):
  - `CHARACTERIZE_DEADLINE_S = 90`
  - `SHARE_INPUTS_S = 15`, `SHARE_RUNS_S = 30`, `SHARE_MATRIX_S = 15`, `SHARE_PYTEST_S = 25`, `MARGIN_S = 5`
  - `CALL_LIMIT_S = 1.5`
  - `MAX_FUNCTIONS = 8`, `MAX_INPUTS = 60`, `MAX_CASES = 10`, `MUTANTS = 16`, `MAX_ROUNDS = 3`
- Imports:
  - `runner.diff`: `module_for`, `_comparable`, `_index`, `_run_worker`, `function_spec`
  - `indexer.coverage_map.load_harvest`
  - `runner.mutants`, `runner.affected_tests`, `runner.noise`
  - `guardlib.pytestgen`, `guardlib.symbols`, `guardlib.paths`, `guardlib.checks`

### 3.4 Target parsing and which functions

- **Target.** `target` is `path[::qualname]`. The path is resolved against `cfg.root`, and must stay inside it once
  resolved. Refused with a message when the file:
  - is not a `.py` file, or is missing;
  - lies outside `cfg.scope` (`paths.in_scope`) or under `.legacyguard/`;
  - is a test file (`checks.is_test_path`).
- **Functions kept:** `symbols.extract` on the working-tree file gives module-level functions and methods of classes
  (top-level or nested), all resolvable by `lg_worker._resolve`.
- **Skipped with a reason:**
  - nested functions, classes, dunder methods (`__init__` included, D6);
  - methods whose instance lookup differs from the class function: a `functools.cached_property`, a `partialmethod`,
    or a non-function object in the class dict. Reason: "attribute lookup on the instance differs from the class
    function";
  - worker statuses `uncallable`, `missing`, `import_error`, `wrong_tree`.
- **With `::qualname`:** only that function. An unknown qualname is refused, with the file's qualnames listed.
- **Cap:** time-driven, at most `MAX_FUNCTIONS = 8` (§8.1). Functions past the cap are listed as "not run in this
  call (time); run again with ::qualname".

### 3.5 Same input pipeline

- **Shared builder.** The non-route loop body of `diff._run` becomes `diff.function_spec(cfg, conn, t, harvest,
  work_root, alias_cache, regex_cache) -> (spec, items, sym, sys_rel, reason)`. `_run` calls it in the same place,
  with no behaviour change.
- **Target.** characterize builds `Target(rel, qualname, kind, params, code_hash, source=node_text,
  source_start=line_start)` with `new_source=""` and `via=""`. `_edit_of` then returns None, so there are no
  edit-derived inputs.
- **Input cap:** `MAX_INPUTS = 60` per function, replacing `bd["max_inputs"]`.
- **Dropped before any run** (they cannot be written): inputs with `has_self` (a pickled `self`) and inputs whose
  arguments contain `pickle` or `fake` tags. They are counted for the report.
- **Not in 7.7 (D7):** carving, the 6.8e second pass, declared examples.

## 4. What can be written (`guardlib/pytestgen.py`)

### 4.1 `literal(enc, ctx, role) -> str | None`

- `role` is `"input"` or `"expected"`. Expected covers return values, argument state after the call, `self` effects
  and exception messages.
- `ctx` collects imports and records the first failing reason in `ctx.why`.

| Tag (lg_codec) | Literal | Notes |
|---|---|---|
| `v` (None, bool, int < 2^53, str) | `repr(v)` | expected only: refused if the text has `0x…`, a pid token (`<pid>`, `<parent pid>`, `<pid or N>`) or a machine path (below) |
| `bigint` | the digits | |
| `float` | `v`; `float("nan")`, `float("inf")`, `float("-inf")` | NaN: §4.2 |
| `Decimal` | `Decimal("v")` | its exponent is checked by `_kinds` (D4 (c)) |
| `date`, `datetime` | `date.fromisoformat("v")`, `datetime.fromisoformat("v")` | |
| `time` | `dt_time.fromisoformat("v")` | |
| `timedelta` | `timedelta(days=a, seconds=b, microseconds=c)` | |
| `uuid` | `UUID("v")` | |
| `bytes` | `repr(base64-decoded)` | |
| `bytearray` | `bytearray(b'...')` | |
| `memoryview` | `memoryview(b'...')`, plus `.cast("fmt")` when a `fmt` is given | a released view gives None |
| `list`, `tuple`, `set`, `frozenset` | literal; `frozenset({...})` for inputs | canon writes frozenset as `set`; for expected values `_kinds` only knows "set family" |
| `dict` | `{k: v}` | |
| `enum` | `Cls.NAME`, with an import | the class must be importable |
| `construct` (inputs only) | `Cls(args..., k=v)`, with an import | built fresh per case (§4.5) |
| `fake`, `pickle`, `procid`, `deep`, `cycle`, `removed` | None | reasons: "a stand-in database connection", "an object recorded from a test (pickled)", "process id", "too deep", "a cycle", "removed" |
| `obj` (expected only) | D3: class plus attributes, only for project classes | otherwise None, reason "an object of a library class" |
| `repr` (expected only) | `repr(result) == '...'` plus a class check | only for classes of project modules, only without `0x…`, only under 2000 characters (Fraser & Zeller's string-assertion rule) |
| `class` | `result is Cls` | importable only |
| `callable` | `f"{r.__module__}:{r.__qualname__}" == "m:q"` | |

- **Project class:** the dotted module of `cls` resolves to a file under `cfg.root`, probed against the tree,
  `sys_rel` folders and `source_roots` without importing anything.
- **Machine paths (expected only):** any string, at any depth and inside reprs and messages, that contains one of the
  paths below is refused with reason "an absolute path on this machine". Each path is matched both as given and as
  resolved by `os.path.realpath` (on macOS `tempfile.gettempdir()` gives `/var/folders/...` while the realpath is
  `/private/var/...`; a tree can be reached through a symlink). The paths:
  - `cfg.root`;
  - the temp folder;
  - `Path.home()`;
  - the target interpreter's `sys.prefix` and `sys.base_prefix` (reported by run A in `env`);
  - the run's working folders.
- **Inputs:** neither address-checked nor path-checked. They come from the developer's own repo or the generators,
  and are not scrubbed.
- **Size:** a case with an argument or expected literal over 2000 characters is skipped ("too long to read"). A
  list or tuple with exactly `lg_codec.MAX_ITEMS` (2000) items may have been cut by canon and is skipped.

### 4.2 Equality: `==` plus `_kinds` (D4 (c))

- **Return cases:** `assert result == expected`, then `assert _kinds(result) == KINDS`, where `KINDS` is computed on
  the guard side from the canon tags.
- **`_kinds(x)`** is a small helper written into the file:
  - scalars by exact type: `bool`, `int`, `float`, `str`, `bytes`, `bytearray`, `NoneType`, and `Decimal` with its
    exponent (`"Decimal:-2"`);
  - containers by exact type family, with element kinds: lists and tuples in order; sets and dict items sorted by
    `repr` of their kinds;
  - `type(x) is ...`, never `isinstance`. A known-safe stdlib subclass that canon writes as a plain literal maps to
    its family: a tuple subclass with `_fields` (namedtuple) to `tuple`; `OrderedDict`, `defaultdict` and `Counter` to
    `dict`;
  - any other type gives `module:qualname`, which never equals a family. Such cases (for example a str subclass with
    a lax `__eq__`) fail in the sandboxed run and are removed (§7.3).
- **NaN:** a top-level NaN is asserted with `math.isnan(result)`. Any NaN nested in a container is skipped ("NaN
  inside a container"), because `==` fails before `_kinds` runs.

### 4.3 Exceptions

- **Worker, characterize mode** (spec `"characterize": True). On a raise outcome:
  - `type_ref` = `f"{type(exc).__module__}:{type(exc).__qualname__}"`;
  - `errno` (`getattr(exc, "errno", None)`);
  - `entered`: True when some traceback frame's `f_code` is the target's own code object (`inspect.unwrap(fn)`, its
    `__func__` for methods); False when none is; None when the target has no `__code__` (a builtin alias such as
    `parse = json.loads`, a `functools.partial`, a callable instance).
- **Dropped (guard side), with reasons:**
  - `entered` False: "raised before the function body ran (the arguments did not fit its signature)";
  - `entered` None: "cannot tell whether the error came from the arguments" (returns from such targets are kept);
  - `OSError` (`PermissionError` included) with errno EPERM, EACCES or EROFS: "may be the sandbox refusing an
    operation". A `PermissionError` with errno None is kept: it is the application's own.
  - Limit: a decorator without `functools.wraps` hides the original code, so a binding error inside the wrapper reads
    "entered".
- **Written:**

```python
with pytest.raises(ValueError) as caught:
    _finish(subject.parse_ratio(*args, **kwargs))
assert type(caught.value) is ValueError
assert str(caught.value) == message
```

- **Exception classes:** builtins need no import; others are imported by `type_ref`. A class that cannot be imported
  (`<locals>`, or the import fails in the sandboxed run) falls back to `pytest.raises(Exception)` plus
  `type(caught.value).__name__ == "Name"`.
- **Messages:** a message of exactly 500 characters (`lg_codec.CUT`) counts as cut, and the test uses
  `str(caught.value).startswith(message)`. Messages with `0x…`, a pid token or a machine path are skipped.
- **`exit` outcomes** (SystemExit, KeyboardInterrupt) are skipped: the worker records no exit code.

### 4.4 Methods and `self`

**Worker, characterize mode:**
- `run_function` reports `self_recipes[i]` next to `results[i]`.
- `_instance_maker` attaches `make.recipe(i)` to each maker it returns, and stops after the no-argument path. Carved,
  placeholder and bypass `self` are never tried, which saves the up-to-12 s placeholder search; such classes get
  "no writable self".
- Each `_instance_maker` probe (one per repo constructor call, each `_synth` variant, `owner()`) and each
  `_build_args` in `_call_once_inner` runs in `_with_timeout(..., call_limit)` (R3-1). A timeout during a probe makes
  that recipe fail like any other exception. A timeout in `_build_args` makes the input `setup_failed`, "building self
  timed out".
- With the flag off nothing changes.

| Path | Recipe | Written |
|---|---|---|
| repo constructor call (`self_calls`) | `{"kind": "call", "args": call["args"]}` | when every argument has a literal |
| `__init__` type hints | `{"kind": "call", "args": [...]}` from a new `_synth_args(cls, 0, variant)` (the pos/kw `_synth` passes, through `encode_input`) | when literal |
| no-argument constructor | `{"kind": "call", "args": []}` | yes |
| none of these worked | `self` is not built; inputs are `setup_failed` | no: "no writable self (constructor needs values the guard could not write)" |

**Calls written:**
- function: `subject.f(...)`;
- staticmethod and classmethod: `subject.Cls.f(...)`;
- property: `subject.Cls(<ctor>).prop`;
- instance method: `obj = subject.Cls(<ctor>)`, then `obj.m(...)`.

Every call goes through `_finish`, copied from `lg_worker._finish`: `asyncio.run` for coroutines,
`list(islice(g, 1000))` for generators.

### 4.5 State effects (state oracle): asserted

- **Arguments are built fresh per case:** `pytest.param(lambda: ((items,), {}), ...)` when any argument is mutable or a
  Construct, plain tuples otherwise. After the call, every watched argument gets `assert <arg> == <state>`, and its
  `_kinds`.
- **`self`:** for each changed attribute, `assert obj.total == 5`; for each removed one, `assert not hasattr(obj,
  "cache")`. An effect that is not a dict of attributes is skipped.
- **Whole case or nothing:** a case is skipped when any watched argument, attribute or object attribute has no
  literal (R1-12).

### 4.6 The generated file

```python
"""Characterization tests for pkg/pricing.py, written by /legacyguard:characterize on 2026-11-30.

They pin what the code does now, not what it should do (Feathers, Working Effectively with Legacy Code). A failing case
means behaviour changed: decide whether that was intended, then fix the code or regenerate this file.
Each input gave the same result in three runs: one with a frozen clock and fixed random seeds, two with the real clock,
unseeded randomness, different hash seeds and different working folders. A result that depends on randomness the guard
cannot see (private random generators, secrets, the order of a small set) can still pass these runs by chance and fail
later. Results can also depend on environment variables, locale, time zone, Python version or platform.
legacyguard-characterize: target=pkg/pricing.py digest=sha256:<64 hex>
"""
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_HOME = _ROOT / "src"                      # module_for's sys_rel folder; written as _ROOT when sys_rel is ""
_SOURCES = [_ROOT / "lib"]                 # source_roots, config order (an empty list when none)
_FIRST = [p for p in _SOURCES + [_HOME] if p != _ROOT]   # never _ROOT: the root is only ever appended
for _p in reversed(_FIRST):                # inserted at 0, ending in config order with _HOME last of them
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
if str(_ROOT) not in sys.path:
    sys.path.append(str(_ROOT))            # root last: a root-level http.py must not shadow the stdlib
import pkg.pricing as subject  # noqa: E402

_FILE = Path(subject.__file__).resolve()
_WANT = (_ROOT / "src/pkg/pricing.py").resolve()   # the characterized file's path relative to the root (R4-1)
if _FILE != _WANT:
    raise ImportError(f"pkg.pricing was imported from {_FILE}, not from {_WANT}: an installed copy?")
```

Rules:
- **`sys.path`:** `_HOME` and `source_roots` entries other than `_ROOT` are inserted at 0, only if absent, in config
  order with `_HOME` after them. `_ROOT` is never inserted at 0, only appended if absent, even when `sys_rel == ""`
  (then `_HOME` is `_ROOT` and the loop skips it) (R3 optional).
- **The `__file__` check (R2-6, made exact by R4-1)** compares the imported file with the exact file characterized:
  `Path(subject.__file__).resolve() == (_ROOT / "<rel path>").resolve()`. `<rel path>` is the relative target path,
  which for a package is its `__init__.py`. Any other file raises ImportError naming both paths, including an
  installed copy inside the project (`<root>/.venv/lib/pythonX/site-packages/pkg/pricing.py`), which a folder check
  would have accepted. The `_HOME`/`_SOURCES` lines remain only for `sys.path`.
- One `test_<qualname with . as __>_returns` and one `..._raises` per function, only when they have cases. Ids `c0..`
  in selection order.
- Helpers `_finish` and `_kinds` are written in full.
- Imports are sorted. A `::qualname` merge keeps the union of the old and new import blocks (§7.2).
- Python 3.8-compatible syntax: no `match`, no runtime `X | Y`.
- File name (R1-5): the relative path with `/` joined as `__` and `.py` dropped, prefixed with `test_characterize_`.
  When a path part itself contains `__`, a 6-hex sha256 of the relative path is appended.
- The `legacyguard-characterize:` line holds `target=` and the sha256 of the file with that line's digest blanked.

## 5. Determinism

### 5.1 The problem

The worker resets these before every input (`install_determinism`, `reset_determinism`, `lg_codec.canon`):
- the clock is frozen (1 ms per reading from 2024-01-15);
- `random` and numpy are seeded, and Django's secrets too (`_DJ_RANDOM`);
- uuid1/4 are repeatable and thread ids are faked;
- pids are masked as `<pid>` and object addresses are scrubbed to `0x…`.

Plain pytest does none of this, so a value recorded under the guard may never occur again.

### 5.2 The three runs

| Run | `deterministic` | `PYTHONHASHSEED` | Working folder | Role |
|---|---|---|---|---|
| A | True (unless the project set it False) | 0 | own | frozen view; draw and clock detection; base for the matrix |
| B | False | seed B: random 1..2^32-1, or injected | own | real clock, unseeded randomness, real pids, another hash seed and cwd |
| C | False | seed C: another random seed, or injected | own | a second real run |

- **How they run:** all three cold (`warm.run` skipped), in parallel (3 threads, as in `diff._run`), one request per
  run holding every function of the file. Each request has `"characterize": True` and `call_limit` = 1.5 s.
- **Strict agreement:** for each input, `json.dumps(diff._comparable(o), sort_keys=True)`, `type_ref`, `entered` and
  `self_recipes[i]` are equal in all three. `lg_codec.same` is not used.
- **What disagreement catches:**
  - clock and date values: A is frozen in 2024, B and C read the real clock;
  - random, uuid and secrets draws: A is seeded, B and C are not. They differ *when the draw changes the outcome among
    many possible values*. Few-valued outcomes can agree by chance, which §5.3 handles;
  - hash-order of str/bytes collections turned into lists: three different seeds. Again by chance for small
    collections;
  - pids: A shows `<pid>`; B and C show two different real pids (pids below 1000 too);
  - cwd: three folders;
  - `id()` values as ints: usually differ between processes; not guaranteed.
- Disagreeing inputs are counted and named with `noise.causes(A, B, env_a, env_b)` for the report.

### 5.3 Draws and clock reads (low-entropy filter), and other worker changes

**Run A only, characterize mode.** `_call_once_inner` snapshots immediately before and after `fn(...)`, after
`_build_args` and the self build:
- `random.getstate()`, `_IDS.getstate()` (uuid), `_DJ_RANDOM.getstate()`;
- numpy's `np.random.get_state()` when numpy is loaded, compared field by field: the name, the key array's
  `tobytes()`, the position, has_gauss and the cached gaussian (never `==` on the tuple);
- `_CLOCK["call_reads"]`, a new counter (R3-2). Every clock reading taken while `_IN_CALL["active"]` is set adds 1,
  frozen or real and whoever the caller is (project code, `django.utils.timezone`, arrow, pendulum, a helper package
  outside the tree). Two exceptions: a reading with a frame of the `logging` package on the stack (module
  `__name__` is `logging` or starts with `logging.`; walk at most 64 frames); and a reading whose caller is
  `BaseEventLoop.time` called directly from `BaseEventLoop._run_once` (R4-2: `_finish` runs coroutines through
  `asyncio.run`, whose loop reads the patched `time.monotonic` every pass). The check is on those two frames'
  `f_code` (`asyncio.base_events.BaseEventLoop.time.__code__` and `._run_once.__code__`), so project code calling
  `loop.time()` still counts. Counted at every entry point:
  `_fake_time`, `_fake_time_ns`, the frozen datetime `now`/`today`/`utcnow`, and `_frozen_clock`'s `reading`, which
  counts before it decides whether to freeze. Reads during argument building and the `self` build fall outside the
  active flag and do not count.

The outcome gains `draws: bool` (any state changed) and `clock: bool` (`call_reads` grew).

**Guard side.** An agreeing input with `draws` or `clock` is dropped, with reason "reads randomness or the clock; its
result could match by chance", when its outcome is low-entropy:
- a raise;
- a return of bool, None, an int in [-16, 16], a str of at most 2 characters;
- a list, tuple, set, frozenset or dict of at most 4 items;
- or any argument or `self` state change whose values are of these shapes.

**Other worker changes**, all behind the characterize flag or new optional keys:
- `type_ref`, `errno` and `entered` on raises;
- `self_recipes`;
- `call_limit`: `min(limit, call_limit)` for each call;
- the `_instance_maker` early stop;
- the matrix (§6).

**Guard side, `diff._run_worker(cfg, py, root, sys_path, functions, timeout, warm_names=None, overrides=None)`.**
`overrides = {"request": {...}, "env": {...}, "cold": bool}`:
- request keys are merged after the defaults, so `deterministic` can be forced False;
- env keys are merged after `clean_env`, which sets `PYTHONHASHSEED`;
- `cold` skips `warm.run`.

With `overrides=None` the request and env are byte-identical to today (test 4).

### 5.4 What remains (limits; the file header states the first two)

- **Randomness the guard cannot see:** private `random.Random()` instances seeded from the OS, `random.SystemRandom`,
  `secrets` and `os.urandom` (bound at import), and hash order of small collections without any draw. An input whose
  result depends on these with two equally likely outcomes agrees in A, B and C with probability about 1/4, and then
  fails about half of later runs. So roughly 1/8 of such inputs end up written and flaky.
- **Environment:** environment variables, locale, time zone, Python version and platform are the same in all runs.
- **Same cwd in every run:** under `cwd_mode: off` or `empty`, cwd-dependent values survive. The Isolation line in the
  report says so.
- **Object addresses:** canon scrubs them in every run, so they agree. They are refused at the literal stage instead,
  expected values only.
- **Order dependence:** module-level state carried between calls. The sandboxed run catches it among the kept cases,
  not against the rest of the developer's suite.
- **Coincidental pid:** a value equal to the run's pid is masked in A only, so it is dropped. Rare and harmless.

## 6. Selection

Per function, over the inputs that passed §5 and §4:

1. **Outcome classes first.**
   - Class key for a return: `(canon tag, kind)`. Kind is the value for None and bool; the sign for numbers (neg,
     zero, pos, NaN, inf); empty or non-empty for str, bytes and containers.
   - Class key for a raise: `type_ref`.
   - Both keys also record whether an argument or `self` changed.
   - For each class, its best candidate is kept, ranked by source (`tests`, `examples`, then grid and Hypothesis) and
     then by shortest literal text (μTest also prefers short tests).
   - With more than 10 classes, the first 10 by that rank.
2. **Then planted bugs** (our adaptation of Fraser & Zeller's section 4 greedy cover, from assertions to inputs).
   - **Plan:** `mutants.generate(t.source, t.source_start, [[t.source_start, last_line]], limit=MUTANTS,
     module_source=file_text)`. The gate is the whole function.
   - **Matrix run:** one more cold worker call with A's settings (deterministic, hash seed 0), the candidates only, and
     `plan["matrix"] = True`.
     - `plan["budget"]` = `SHARE_MATRIX_S / n_functions` and `plan["call_s"]` = `MUTANT_CALL_S` (0.5 s);
       `_run_mutants` reads them instead of the fixed 10 s.
     - `spec["indexes"]` holds each candidate's position in run A; `_run_mutants` uses that position for the identity
       check and every mutant call (`position = indexes[k] if k < len(indexes) else k`).
     - After the identity check, every candidate runs against every mutant. The result is
       `kills: [[candidate k, ...] per mutant]`, with `timeouts` listed apart.
   - **Crediting:** a candidate is credited only when its matrix `self_recipes` entry equals run A's. Timeouts are
     never credited (a hung test is not a failing test).
   - **Greedy cover:** keep adding the candidate that kills the most mutants no kept case kills, ties by rank, until
     nothing adds a kill or the function has 10 cases.
   - **No plan:** decorated functions (property, staticmethod, classmethod) or no mutable site. Step 2 is skipped and
     the report says so, as it does when the matrix share has run out.
3. **Report line:** "kept cases catch k of m planted bugs", from the matrix restricted to the cases left after §7.3.

**Inference:** the candidates already behave the same without determinism, so a kill under A's settings should also
be a kill under plain pytest. A mutant that itself starts reading the clock is the exception. Test 11 checks the real
thing under pytest.

## 7. Files, the sandboxed run, the audit

### 7.1 Location and import

- **Output:** `<cfg.root>/tests/legacyguard/test_characterize_<path name>.py`, as pin's folder (D2). `cfg.scope` does
  not move it.
- **Import:** `import <module> as subject`, with the module from `diff.module_for(rel, cfg.root)`, plus the header of
  §4.6.

### 7.2 Overwrite and merge rules

- **No final file:** write.
- **The final file's header is valid** (its digest matches the file), `target=` equals the requested file, and the
  file's sha256 equals `.legacyguard/characterize.json[rel]`: overwrite or merge.
- **Otherwise** refuse:
  - a different `target=`: "tests/legacyguard/X.py belongs to <other target> (name collision)". `force` does not
    override this; the name is not ours to take;
  - hand-edited or unrecorded: "tests/legacyguard/X.py was edited by hand or not written by characterize here; add
    force to overwrite it". `force` overwrites.
- **`::qualname` merge:**
  - test functions of other qualnames are kept verbatim (parsed with `ast`);
  - the import block is the union of the old and new imports;
  - kept test functions whose qualname is no longer in the source file are dropped, with a report line ("dropped
    tests for Cart.old_total (no longer in pkg/cart.py)");
  - the named function's tests are replaced.
- **Idempotent:** same tree, harvest and index, an unloaded machine, and injected seeds give a byte-identical file.
  The date is kept from the old header when the body is unchanged. Time budgets can change selection on a loaded
  machine; the report says when a budget was hit.

### 7.3 Run, remove, replace

New `affected_tests.run_cases(cfg, tree_root, rel_paths, timeout, env_extra) -> {nodeid[id]: {outcome, message}} |
None`; `run` is unchanged. It uses:
- the same launcher (`LAUNCH`), `os_sandbox.wrap`, `-p no:cacheprovider`, `--junitxml` and `--rootdir=<tree>`;
- its own throwaway folder (no enclosing `for_trees`);
- `PYTHONHASHSEED` = seed P (random, or injected);
- **no `PYTHONPATH`**: removed from the env, so the header alone must make the import work;
- `-p no:xdist` when xdist is importable in the target interpreter (a cheap probe);
- a junit reader that keeps the `[c3]` id.

Steps:
1. Take the lock `.legacyguard/characterize.lock` (`fcntl.flock`, non-blocking). If it is held, refuse: "another
   characterize run is in progress".
2. Delete stale `tests/legacyguard/_lgcandidate_*.py` files.
3. Write the candidate as `tests/legacyguard/_lgcandidate_<final name>`. The same folder means the same `conftest.py`
   files. The name does not match the default `test_*.py`, so a stale candidate is not collected by the developer's
   suite. Explicit paths are collected regardless (verified, §2).
4. Run it.
   - A case is kept only if its junit entry says passed.
   - Failed or errored cases are removed, with the first line of the message (200 characters).
   - Cases missing from junit are removed as "not run under pytest (the project's pytest options may stop or deselect
     it)".
5. Re-render and run again, up to `MAX_ROUNDS = 3` rounds in all, each needing at least 8 s of the pytest share.
6. When the last round passes with cases left: `os.replace(candidate, final)` (atomic in one folder), then record
   `characterize.json[rel] = sha256(final)`. The record is written atomically, still under the lock: read the JSON,
   update it, write `characterize.json.tmp`, then `os.replace` it over `characterize.json`. A corrupt or missing record
   counts as `{}`, so the file is then checked normally (fail-safe).
7. In every other case the candidate is deleted and the final file is untouched:
   - no cases left;
   - no time left;
   - pytest missing in the target interpreter (D10: refuse);
   - a collection error;
   - a timeout;
   - no junit file.
   The reason is printed. A collection error aborts without removing cases. When it is Django's
   `ImproperlyConfigured` or `AppRegistryNotReady`, the reason says "importing <module> needs Django set up;
   pytest-django with DJANGO_SETTINGS_MODULE is needed to run these tests".
8. Release the lock. A SIGKILL leaves at most a candidate (deleted by the next run) and a lock file whose `flock` the
   kernel has released.

### 7.4 The test-file checks (PreToolUse, Stop, CI)

- `checks.run_checks` (line 499) skips `check_test_file` for a path when the after-text's sha256 equals
  `.legacyguard/characterize.json[rel]`. The record is guard-side, so a header with a recomputed digest is not enough.
  Any edit by hand or by Claude changes the hash, and the file is checked as before.
- `ci.run` and fresh clones have no record (`.legacyguard/` is git-ignored), so there the file is checked normally:
  a regeneration that drops a test function reads "test deleted" in CI. This is a limit, accepted (§12).
- `audit._test_with_code` stays unchanged. Its `test_edited_with_code` RISK ("test edited with the code it tests") is
  recorded, never blocks, and is true and useful for a regeneration in a session that also changed the code:
  regenerating after an edit re-pins the new behaviour.

## 8. Budget, fail-open, report

### 8.1 Budget

- **Hard deadline:** `CHARACTERIZE_DEADLINE_S = 90` from process start, which leaves 30 s of the 2-minute limit for
  start-up, the bootstrap and venv re-exec.
- **Each phase** takes `min(its share, what is left - MARGIN_S)`:

| Phase | Share | Minimum to start | When there is not enough left |
|---|---|---|---|
| inputs | 15 s (`SEED_BUDGET_S` per function, capped by what is left) | none | fewer inputs |
| probe and three runs | 30 s | 8 s | stop: "no time to run the functions" |
| matrix | 15 s | 5 s | step 2 skipped: "no time for planted bugs" |
| pytest rounds | 25 s | 8 s per round | stop, nothing written: "no time left to run the tests" |

- **Folder prepares:** the first `scratch.current` prepare is timed. That time, times the calls left (probe, 3 runs,
  matrix, up to 3 pytest rounds), is reserved before each phase.
- **Probe and function cap:** with more than 3 functions, a probe run (one function, zero inputs) measures import
  time. It is part of the run share, with its own folder. With 3 or fewer, the import estimate is 2 s.
  `n = min(MAX_FUNCTIONS, len(functions))`, lowered until `(SHARE_RUNS_S - probe - import) / n >= 3 * CALL_LIMIT_S`,
  so each function's budget below is at least one call limit.
- **Per-function worker budget:** `spec["budget"]` as given in the next bullet (R3-1). The `_run_worker` timeout is
  the run share left.
- **Bounded work per run:** the last-resort `self` search is skipped (§4.4), and every call, every `self` probe and
  every `_build_args` is capped at 1.5 s (R3-1). Per function, the budget is checked before each input. An input
  costs at most one capped build and one capped call, so a function can overrun its budget by at most 2 × call limit.
  Each run is therefore bounded by imports + n × (budget + 2 × 1.5 s), and the per-function budget is
  `(run share left - import estimate) / n - 2 * CALL_LIMIT_S`. In characterize mode `run_function` sets `fn_deadline`
  *before* `_instance_maker`, and the maker stops probing once the deadline has passed. Probes and inputs then share
  one window: a probe can overrun it by one call limit, after which no input starts, so 2 × call limit still bounds
  the overrun.

### 8.2 Fail-open

- Any exception or refusal deletes the candidate and leaves the final file and `characterize.json` untouched.
- Nothing goes into `session.json` (D11).

### 8.3 Report

```
Wrote tests/legacyguard/test_characterize_pkg__pricing.py: 14 cases for 3 of 4 functions; they pass under pytest
(sandboxed: sandbox-exec, throwaway folder clone; hash seeds B=81273 C=4410 pytest=99102).
  discount     5 cases: 3 outcome classes; catch 7 of 8 planted bugs (survived: `return 0` -> `return 1`)
  parse_ratio  4 cases: ValueError (2 messages), return; catch 5 of 6 planted bugs
  Cart.add     5 cases on Cart(['a']) from tests/test_cart.py; checks self.items
  Cart.total   none: no writable self (constructor needs values the guard could not write)
Dropped inputs: 23 disagreed between runs (clock values 11, random values 8, process ids 4); 3 read randomness or the
clock with a result that could match by chance; 6 used a database or the network; 2 timed out; 4 raised before the
function body ran; 31 had no literal form (pickled objects 20, object addresses 4, absolute paths 3, NaN inside a
container 4); 2 failed under pytest (removed: AssertionError: assert [...] == [...]).
These tests pin current behaviour, not correct behaviour. Review them before committing.
```

## 9. Tests (`tests/test_characterize.py`, `tests/test_pin.py`; run one file at a time, never in parallel)

- **Fixtures:** generic shapes in `tmp_path` git repos, built with `write_tree` and `make_cfg` (warm off). No real
  project names.
- **pytest in the target:** tests that run a generated file skip when `TARGET_PY` has no pytest.
- **Seeds:** injected through `characterize.run(..., seeds=...)`. Hash-order tests find their seeds at test time with
  a probe subprocess that checks which seeds reorder the fixture's two strings.

1. `test_pin.py`, written before the move: pin's output for a plain function, a keyword argument, a raise, a Decimal
   and a date is pinned as golden text. After the move it is byte-identical, except where D9 (b) intentionally
   changes the header (golden updated in the same commit, with the diff shown in review).
   1b. The skill command line with `force` empty (`""`), `force` and `--force`; anything else is refused.
2. Literal table: every tag in §4.1 round-trips (`eval(literal(enc))` equals `decode(enc)`) or gives its reason.
   Refused for expected values: `0x…`, pid tokens, released memoryview, pickles, fakes, 2000-item lists, and machine
   paths in given and realpath forms (the temp folder via `/var` and `/private/var` on macOS; a tree reached through a
   symlink). Inputs holding such paths are accepted.
3. Agreement and the low-entropy filter. Fixture functions:
   - `stamp() -> time.time()` and `today_year()`;
   - `roll() -> random.random()` and `token() -> uuid.uuid4().hex`;
   - `coin() -> random.random() < 0.5`;
   - `keys(words) -> list(set(words))`, with injected seeds that reorder the fixture's two-word input (a repo example
     call `keys(["alpha", "beta"])`, the words chosen by the probe);
   - `where() -> os.getcwd()`, with `cwd_mode: copy` pinned;
   - `here() -> str(Path(__file__).parent)`;
   - `me() -> os.getpid()`;
   - `logs_then_true()`, which calls `logging.info` and returns True: kept, because readings with a `logging` frame
     on the stack do not count;
   - `morning()`, in the project, which returns `clockhelp.now().hour < 12`. `clockhelp` is a helper module in a
     folder on the request's `sys_path` outside `cfg.root`, which calls `datetime.now()`. It must be dropped as
     "reads randomness or the clock" (R3-2);
   - `add(a, b)`.
   Asserted:
   - `add` and `logs_then_true` get cases;
   - for `keys`, the probed two-word input is never written and single-word inputs are. Other generated multi-word
     inputs are not asserted, since they may agree deterministically;
   - `stamp`, `today_year`, `roll`, `token`, `coin`, `where`, `here`, `me` and `morning` get no cases, and each drop
     reason names its cause.
4. `_run_worker(..., overrides=...)` never calls `warm.run` (monkeypatched to fail), and the child sees the given
   `PYTHONHASHSEED` and `deterministic`. With `overrides=None` the request JSON and env are unchanged.
5. io, blocked and timeout: a function that writes a file, one that calls `subprocess.run`, one that queries a fake
   connection, and one that loops forever give no cases, each with its reason.
   5b. Generator artifacts and sandbox refusals:
   - a TypeError from a wrong argument count is dropped as "raised before the function body ran";
   - a function that raises TypeError itself is kept;
   - `parse = json.loads` (no code object) keeps returns and drops raises;
   - `open(path, "w")` under the sandbox (EACCES or EPERM) is dropped;
   - `raise PermissionError("not allowed")` (errno None) is kept.
6. Exceptions: built-in; project-defined (imported); defined inside a function (name fallback); a 600-character
   message (`startswith`); a message with `0x…` (case skipped); a message with the tree path (case skipped).
7. Methods:
   - `self` from a repo constructor call with literals: written;
   - from `__init__` hints: written;
   - from a no-argument constructor: written;
   - a class with only placeholder-able constructors: "no writable self", and the run takes no placeholder search
     time;
   - property and classmethod calls;
   - a `cached_property` and a `partialmethod`: skipped with their reason.
8. State: `sort_in_place(items)` asserts the argument after the call; `Counter.add` asserts the changed attribute; a
   removed attribute asserts `not hasattr`; an attribute without a literal skips the whole case.
9. An async function and a generator go through `_finish`. `async def ready(): return True` is kept, not dropped by
   the clock filter: the event loop's own readings do not count (R4-2).
10. Selection: a function with 5 outcome classes and 40 candidates keeps one per class first. The greedy step adds
    input 100, which kills `total < 100` -> `total <= 100` in `discount`. Never more than 10 cases. A looping mutant's
    timeouts are not credited.
    10b. A method whose class has two repo constructor calls (rotating `self_calls`): a mutant observable only on the
    second instance is credited to the candidate at that run-A position, and the written case uses that constructor.
11. **Acceptance.** Fixture `discount(total)` (`if total < 100: return 0; return total // 10`) and
    `parse_ratio(text)`.
    - Generate, then run `TARGET_PY -m pytest --junitxml` on the file: every case passes.
    - Copy the tree with the generated file and change `total < 100` to `total <= 100`: exactly the cases with input
      100 end in `<failure>` with an AssertionError, all others pass, and there is no `<error>`.
    - A `parse_ratio` message mutant: only its raise cases fail, by the same rule.
12. Removal: a function reading a module-level counter (it passes in worker order and fails in file order) has the
    failing case removed and the rest written. A project `conftest.py` with an autouse fixture that raises: nothing
    written, final file unchanged, reason printed. A project `addopts = -x`: cases after the first failure are removed
    as "not run under pytest", and the next round passes.
    12b. Explicit-path collection: a `_lgcandidate_` file runs when passed by path and is not collected by a plain
    `pytest tests/` in the fixture project.
13. Overwrite rules:
    - recorded and unchanged: overwritten;
    - one edited character: refused;
    - with `force`: overwritten;
    - a valid header with a different `target=` (built by hand to collide): refused even with `force`;
    - a `::qualname` merge keeps other functions verbatim and the union of imports;
    - a merge drops tests whose qualname is gone, with a report line;
    - two runs on an unchanged tree with injected seeds give a byte-identical file;
    - a kill simulated between the candidate write and the replace (exception injected) leaves the final file
      unchanged, and the next run deletes the candidate.
14. Test-file checks (`checks.run_checks` with the after-text):
    - a regenerated, recorded file with fewer test functions gives no `test deleted`;
    - the same file with one test removed by hand gives `test deleted`;
    - a file whose header digest is valid but not recorded in `characterize.json` gives the normal checks (so a
      forged header is checked);
    - `audit._test_with_code` still records its RISK.
15. Import path, with no `PYTHONPATH` in the sandboxed run: a plain layout (`pkg/` at the root), a `src/` layout and a
    `source_roots` entry all import. A non-editable installed copy of the fixture package inside
    `<root>/.venv/lib/pythonX/site-packages/` and earlier on `sys.path`, with `sys_rel == ""`, makes the header raise
    ImportError naming both paths (R4-1). A root-level `http.py` does not shadow the stdlib's `http` in the
    generated file.
16. Refusals: a test file, a file outside scope, a missing file, an unknown qualname (the qualnames are listed), a
    `.legacyguard/` path, a second run while the lock is held.
17. Budget: `characterize.CHARACTERIZE_DEADLINE_S` and the shares monkeypatched small (they are module constants, not
    config). Nothing is written and the report says which phase ran out. Bound check (R3-1): a fixture class with
    8 methods whose `__init__` sleeps 1 s, and one whose `__init__` never returns.
    - Each run's measured wall time is at most imports + n × (budget + 2 × call limit), with the import time taken
      from the probe.
    - The hanging class's methods are `setup_failed` "building self timed out".
    - No function is FAILED "timed out" by the `_run_worker` timeout.
    - The test also records the measured times.

## 10. Acceptance criteria

1. Test 11 passes: the generated file passes on the current code and fails on the planted boundary mutant, only on
   the boundary cases. No new dependency: requirements files are unchanged, and the generated file imports only the
   stdlib, pytest and the project.
2. Tests 3 and 2: values that depend on the clock, random, uuid, hash order, cwd, pid or a machine path are never
   written. Low-entropy results that read randomness or the clock (any reading during the call outside logging, R3-2) are dropped.
3. Test 1: pin's output is unchanged for the shapes it supported (or changed only where D9 (b) says).
4. Test 14: guard-written regenerations pass the test-file checks, and edited or forged files do not.
5. The whole command stays under 90 s on the fixtures (test 17), and the existing suite passes with
   `overrides=None` and the extracted `function_spec`.

## 11. Open decisions for the user

- **D1 Who may run it.** (a) developer only, `disable-model-invocation: true`, like pin; (b) Claude may call it too.
  Recommend (a): it writes into `tests/`. Claude can still run `lg.py` through Bash (§12).
- **D2 Overwrite rule.** (a) digest plus guard-side record, `target=` check, candidate-then-replace, lock, `force`
  to override hand edits; (b) always overwrite; (c) never overwrite, write `*.new.py`. Recommend (a).
- **D3 Returned objects (`obj` tag).**
  - (a) Skip with a reason.
  - (b) One level, for project classes (the module resolves under `cfg.root`; dataclasses included): the class is
    compared by `module:qualname`, every attribute is asserted with a small `_attrs(obj)` helper (canon's
    `_state`/`_prefetched*` exclusion and dataclass-field rule), and the case is skipped when any attribute has no
    literal.
  - (c) A `vars(result) == {...}` dict.
  Recommend (b) for project classes and (a) for third-party ones (they would pin library internals); (c) breaks on
  Django models (`_state`) and slots.
- **D4 Equality.**
  - (a) Plain `==`: bool, int and float conflated; Decimal scale ignored; a lax-`__eq__` subclass passes falsely.
  - (b) An emitted `_same(actual, expected)` with canon-like families and NaN equality at any depth.
  - (c) `==` plus `_kinds` with exact types and known-safe stdlib subclasses mapped (§4.2); nested NaN skipped.
  Recommend (c); (b) if nested-NaN cases matter.
- **D5 Placeholder and bypass `self`.** (a) skip, with no search in characterize mode; (b) write the placeholder
  constructor when it is literal. Recommend (a).
- **D6 Dunder methods, `__init__` included.** (a) skip in 7.7; (b) `__init__` via the whole-instance state. Recommend
  (a).
- **D7 Carving and the second pass.** (a) not in 7.7; (b) carve callers' calls (one more run). Recommend (a).
- **D8 Hash seeds.** (a) fresh random seeds for B, C and pytest, printed in the report, injectable for tests; (b)
  fixed seeds 1, 2, 3. Both have the §5.4 residual, reduced by the draw/clock filter (§5.3). Recommend (a).
- **D9 pin.** (a) move unchanged, bugs documented; (b) also fix its import path and method constructor through the
  shared header of §4.6 (add-if-absent, root appended, `__file__` check). Recommend (b), after test 1 pins today's
  output.
- **D10 pytest missing in the target interpreter.** (a) refuse and write nothing; (b) write unverified with a warning.
  Recommend (a).
- **D11 Ledger.** (a) no `session.json` record; the only state is `.legacyguard/characterize.json` (needed by §7.4);
  (b) also a session note and a Stop report line. Recommend (a).
- **D12 Caps.** 10 cases per function, 16 mutants, at most 8 functions (time-driven), 60 inputs, 1.5 s per call, a
  90 s deadline. Recommend as listed.

## 12. Limits and what stays unverified

- **Hidden randomness:** an input that depends on randomness the guard cannot see (§5.4) can be written with
  probability about 1/4 and then flake. Stated in the file header.
- **Environment:** values that depend on environment variables, locale, time zone, Python version or platform can
  fail elsewhere. cwd-dependent values survive under `cwd_mode: off|empty`.
- **Addresses as ints:** only caught when they differ between processes.
- **Weaker than canon:** `==` plus `_kinds` is still weaker than canon for nested NaN (skipped) and for unordered
  containers' element kinds.
- **Skipped shapes:** third-party objects, pickled inputs, non-buildable `self`, dunders, `exit` outcomes and nested
  NaN are skipped.
- **Raises count as low-entropy (on purpose):** a function that draws a token or stamps the time and then raises a
  fixed validation error loses that raise case. That is a lost case, not a false pass (R3-3).
- **Clock-read filter:** readings with a `logging` frame on the stack are never counted, so a result that depends on
  a time read inside a logging handler or filter would be missed (unlikely). Other library readings now count
  (R3-2), so a low-entropy function that calls any timing library also loses its cases.
- **Binding errors:** a decorator without `functools.wraps` makes them read "entered"; targets without a code object
  lose their raise cases.
- **Mutant kills** are measured under the deterministic run.
- **Order dependence** on tests outside the generated file is not detected.
- **Django:** modules that import models are refused unless the project runs pytest-django. A header that calls
  `django.setup()` is a follow-up.
- **No record in CI and fresh clones:** there a regeneration that drops a test function reads "test deleted".
- **Bash bypass:** Claude can run `lg.py characterize ... force` through Bash; `disable-model-invocation` only hides
  the skill. Claude could also write `.legacyguard/characterize.json` through a shell. Both need a deliberate shell
  command, which the Stop audit and session report already surface as shell edits only if they touch guarded files
  (inference, not checked).
- **Name collisions:** `a_/b.py` and `a/_b.py` both flatten to `test_characterize_a___b.py`; the `target=` check
  refuses the second.
- **Stale candidates:** a project with `python_files = *.py` collects a stale `_lgcandidate_*` file until the next run
  deletes it.
- **Unverified:**
  - whether a project's `--import-mode=importlib` changes how the header's `sys.path` lines behave;
  - Linux bubblewrap for the pytest run (same path as affected tests);
  - timing on a real project: nothing was measured for this plan and no command ran except reading pytest's source;
  - the 90 s deadline's margin against the venv bootstrap on a cold machine.
