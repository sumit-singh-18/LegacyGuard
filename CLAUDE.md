# LegacyGuard: project context

A Claude Code plugin (v0.5.1) that guards Python backends while Claude edits them. It began as a hackathon
project (USM Hatchathon 2026, Legacy Tech track, team turnback-lab). It makes no model calls and needs no API
key. Everything runs through Claude Code hooks, an MCP server and slash-command skills.

## What it does

1. **SessionStart** (`scripts/session_start.py`): sets up the guard's own venv, writes `.legacyguard/config.yaml`
   (`guardlib/autosetup.py`), creates the **baseline** as a git worktree at HEAD plus any dirty files
   (`guardlib/baseline.py`), and builds the SQLite index (`indexer/`).
2. **UserPromptSubmit** (`scripts/prompt_context.py`): looks up indexed functions the prompt names and adds
   their blast radius as context. It never blocks.
3. **PreToolUse Edit|Write** (`scripts/pre_edit.py`): applies the edit in memory (`guardlib/virtual.py`) and
   runs static checks (`guardlib/checks.py`): frozen files, OpenAPI, migration and event-schema breaks, removed
   routes or params, and weakened, deleted or skipped tests. The decision comes from `guardlib/policy.py`:
   advisory allows, guarded asks (at most 3 prompts per session), strict denies.
4. **PostToolUse Edit|Write** (`scripts/post_edit.py`, async with `asyncRewake`): the **behavioral diff**.
   - `runner/diff.py::changed_targets`: tree-sitter symbol diff picks the changed functions, plus functions that
     read a changed module constant. Functions whose edit is only comments, whitespace or their own docstring are
     skipped (`same_code`; docstrings count when the file reads `__doc__` or imports ply/docopt/click).
     `guardlib/engine.py::dependents` adds callers resolved through imports (`guardlib/callgraph.py`, up to 2 hops,
     at most `MAX_DEPENDENTS`=8). Callers likely to be callable go first: nearer and resolved, covered by tests,
     plain functions before methods, fewer required parameters.
   - `runner/inputs.py::build`: inputs come from the args harvested from tests (`runner/legacyguard_harvest.py`,
     a sys.setprofile pytest plugin), then literal calls in the repo (`runner/examples.py`), then a grid of
     edge values (ties, NaN, inf), then Hypothesis built from annotations and defaults.
   - `runner/lg_worker.py` runs in the **target project's interpreter**. It monkeypatches socket, sqlite3,
     open(write), subprocess and os.system to block them, and gives each call a 5 s SIGALRM. It runs old twice
     (self-diff, Diffy-style noise filter) and new once, as 3 parallel subprocesses.
   - `compare_one`: compares the return value or the exception type and message. A "verified" status needs
     every changed statement to be run by some input (traced line gate; reason e.g. "inputs reached 1 of 2 changed
     statements; line 45 never ran"). A caller carries the changed statements of every edited function it reaches
     (`diff.caller_gate`); the worker traces those lines in that file while running the caller (`gate_lines`), and the
     same rule applies. `Result.statements_reached/total` go into the pass note and the ledger evidence.
   - A difference exits 2, which wakes Claude with a counterexample (`format_wake`). Findings live in
     `.legacyguard/session.json` (`guardlib/ledger.py`).
5. **Stop** (`scripts/stop_audit.py`, `guardlib/audit.py`): audits the whole working tree against the baseline
   (this catches shell edits) and writes `.legacyguard/reports/<session>.md` and `.html` (`guardlib/report.py`,
   `guardlib/sessionmap.py`).

MCP tools (`mcp_server/server.py`): `impact`, `contract`, `diff_report`. Skills (`skills/*/SKILL.md`):
index, status, impact, map, waive, pin, mode, characterize. All of them call `scripts/lg.py --skill <name>`.

## Statuses

`verified` (no difference on the inputs tried, and every changed statement was run by some input; for a caller,
every changed statement of the edited functions it calls), `different` (for a caller whose inputs ran none of the
changed statements, the wake text and evidence say the difference may come from elsewhere), `broken` (the module no
longer imports), `untested` (with a reason: DB, network, file write, uncallable, timeout, not every changed statement
reached, non-deterministic; for a route also: every request answered the same 4xx before the handler ran, no request
entered the handler, or the route is new in this edit), `slowdown` (only the new code timed out where both old runs finished fast, confirmed
by a re-run under the full limit; never a detection, never fails CI, waivable). Comment-, whitespace- and docstring-only edits produce no result at all.

## Sprint 1 (branch sprint1-foundations, 2026-11-13)

- **Tests:** `tests/` (pytest; 1037 passed + 11 skipped locally on 3.10 after the F1/F2 fixes (2026-12-03); on 3.12 the full run before the last SessionStart fail-open fix had 3 failures, which pass after it (full 3.12 not rerun)). Run with `.venv-dev/bin/python -m pytest -q`. To run target code on
  another interpreter: `LG_TEST_TARGET_PY=/path/to/python3.x`. CI: `.github/workflows/tests.yml`.
- **Sandbox, 3 layers:** (1) OS sandbox around the worker (`runner/os_sandbox.py`: sandbox-exec on macOS,
  bubblewrap on Linux, probed once; config `behavioral_diff.os_sandbox: auto|off`). (2) PEP 578 audit hook in
  `lg_worker.py` (deletes, renames, os.open writes, rmtree, spawn/fork/kill, raw sockets, sqlite, ctypes during
  calls). (3) The original monkeypatches.
- **State oracle:** the worker reports `state` (canonical form of mutable args and `self` after the call).
  `compare_one` compares it, and the counterexample text shows `..., then items=[...]`.
- **Determinism:** seeded `random`/numpy, a frozen clock that ticks 1 ms per reading, and repeatable uuid1/4,
  reset before every input (config `behavioral_diff.deterministic`). Global module attributes are patched, plus
  `from x import y` names in the project's own modules and `django.utils.timezone`.

## Sprint 2 (same branch, 2026-11-13)

- **Methods (B3):** `lg_worker._instance_maker` builds `self` from constructor calls found in the repo
  (`examples.constructor_calls`, tests first), then from `__init__` type hints (4 rotating variants, offset per
  field), then a no-argument constructor. Methods get at least 4 inputs, so each variant runs.
- **Runtime types (B4):** the harvest plugin records `types` per parameter. `inputs.with_runtime_types` fills
  missing hints, but only with hints the builder can build (`BUILDABLE_HINT`).
- **Affected tests (C4):** `runner/affected_tests.py` plus `engine.affected_tests`, called from `post_edit.py`
  after the diff. It runs the tests the coverage map links to the changed functions, on the baseline (cached in
  `session.json` as `old_test_results`) and on the working tree, sandboxed. A test that passed before and fails
  now becomes a `test_regression` finding and a wake. Config `affected_tests: {enabled, max_tests, timeout_s}`.
- **Warm workers (A3, partial):** `runner/lg_server.py` (target interpreter) and `runner/warm.py` (client).
  There is one fork-server per tree on a Unix socket in the temp folder. The baseline server keeps project modules
  warm; the work server keeps only third-party ones. Any failure falls back to the cold worker. Config
  `behavioral_diff.warm`. Tests default to cold; `tests/test_warm.py` opts in. The hooks themselves are still
  separate processes: the full daemon in docs/ARCHITECTURE.md is not built.

## Sprint 3 (branch sprint3, 2026-11-13)

- **Confidence (B6):** `runner/mutants.py` plants up to 8 bugs in the old function's changed lines. They run
  in OLD-A only (`diff._with_mutants`); `lg_worker._run_mutants` runs an identity check first. The result is
  `Result.mutants_killed/total` and `diff.confidence_text`, shown in the pass note and the ledger. Config
  `behavioral_diff.mutants` (0 turns it off).
- **Time limits:** after 2 timeouts a function's calls get 0.5 s; after 10 timeouts or 10 s in total, the
  rest are `skipped_slow`.
- **Call graph (B7):** `guardlib/callgraph.py` resolves callers through imports (aliases, relative imports,
  module attributes, self/cls, Class.method), 2 hops. `engine.dependents` uses it; no index is needed. Name-only
  edges are kept only for unique function names.
- **Routes (C3):** `runner/routes_diff.py` plus `engine.route_targets`. Targets of kind "route" carry HTTP
  requests (literal test-client calls first, then generated). The worker's `run_route` uses Flask
  `test_client` or Starlette `TestClient`. It needs `app:` in the config and the routes table (Flask
  introspection added). Django routes: see Sprint 7.5.
- **Fix:** `datetime.datetime`/`date` are swapped to the frozen versions only during calls
  (`frozen_datetime_module`). The global swap broke pydantic and FastAPI imports.

## Sprint 4 (branch sprint4, 2026-11-13)

- **Stand-ins (C1):** `runner/lg_stubs.py`, used in "stub and compare" mode. sqlite3, psycopg/pymysql/MySQLdb,
  requests, httpx and urllib are answered in process (no rows, HTTP 200 {}). Outcomes carry `io` (the SQL with
  params, HTTP method/url/body, COMMIT/ROLLBACK), and `diff._comparable` compares it. Params named
  conn/connection/db/cursor/cur get fakes via `lg_codec.FakeMarker`; ORM sessions are still untested. Clients
  with their own transport (Starlette TestClient) pass through. Config `behavioral_diff.io: stub|block`.
  Nothing is recorded from real services on purpose (side effects).
- **declare_change (D1):** `guardlib/intent.py` plus the MCP tool. Declarations live in `session.json`
  "declarations"; their examples run as inputs with `expect`, checked against the new code only.
  `engine.record` marks differences "intended" while the examples hold (callers too); a failing example wakes.
  Optional `scope` (Python only): one expression over the parameters saying for which calls the change is meant. `runner/lg_scope.py`
  checks it when declared and judges it where the function runs, before the call. Judging runs no project code apart from a metaclass's
  own type lookups, and works only on exact built-in types; no answer counts as outside. A difference outside the scope is still reported, a slowdown outside
  it is its own finding. Storing a scoped declaration reopens the function's `intended` findings until a check judges them. A caller's
  difference is accepted through its callee's declaration without applying the scope; the evidence says so. Known: a function put back
  to its original and then declared with a scope leaves one open finding until it is edited again.
- **CI (E1):** `guardlib/ci.py`, `scripts/lg_ci.py`, root `action.yml` (composite). The base worktree goes in
  the session baseline dir so engine functions work unchanged. This repo dogfoods it in tests.yml (`guard` job,
  PRs only, fail-on none).
- **Fixes:** the worker's `open()` replacement is a callable object (Python 3.10 pathlib bound it as a
  method); socket binds to loopback are allowed (urllib3 probes `::1` at import).

## Sprint 5 (on main, 2026-11-14), from validation run 1 (docs/validation/2026-11-bugsinpy.md)

Built with the researcher/implementer/reviewer agents (.claude/agents/, /sprint-loop); each task passed review.
- **Honest verified (A):** see the Statuses section. Every changed statement must be reached; callers are gated
  on the edited functions they reach (worker spec "gate", traced into "gate_lines"); no-op edits skipped.
- **Harness (C):** `tools/validate.py --fix-tests with|without|both`; "without" uses a synthetic base commit and is
  the headline number; records every input source behind a detection.
- **Planted bugs (D):** `runner/mutants.py` adds mutmut-style string operators and a MutRex subset of regex
  operators (CCR, RM, QC, M2C, CCN, CA); verbose/ignore-case aware; lookaround bodies, backreferences and their
  groups, and scoped-flag groups left alone; every mutant must compile with the call's flags.
- **Inputs (B):** examples.py resolves test arguments through variables, loops, parametrize, fixtures and module
  constants; `lg_codec.Construct` recipes for objects built in tests (decoded only in the worker); edit-derived
  inputs (source "edit", always weak): literals spliced into strings, dict values, numbers around changed
  constants, and regex samples from old vs new patterns in a child process under a 2 s budget (3 s floor).
- **Carving (E):** before the main runs, one baseline run records the arguments callers pass into the edited
  function (worker `run_capture`); added as source "carved" (not weak), counts on Result and in the note. A
  recorded `self` is dropped when its class, another class in the file, or an imported base changed
  (`_class_reshaped`; not covered: `import x; x.Base`, star imports, installed packages).
- **Methods judged on their own effect on self:** the worker snapshots self before each call and reports only
  attributes added, changed or removed by the call; `__init__`/`__post_init__`/`__setstate__`/`__new__` are
  judged on the whole instance. Counterexamples name what changed (`then self.last=1` vs `then self unchanged`).

## Sprint 6 (on main, 2026-11-15), from validation run 2 (docs/validation/2026-11-run2.md)

Same agent loop; every task passed review. Held-out set for run 3: docs/validation/holdout-set.md (never tuned on).
- **6.1** edit inputs also applied on carved calls; callers get edit inputs; guessed caller inputs inherit weak.
- **6.2** the function's own test files first; pytest fixtures and str.format resolved (cached, capped).
- **6.3** edit splices inside Construct-recipe string arguments (prefix, suffix, word positions).
- **6.4** guard inputs (`examples._edit_guards`, `inputs._guard_items`): values on both sides of constants in the
  if/elif/while conditions enclosing a changed statement; typed params filtered by hint, untyped by the default's
  type or the compared constants (`_fits_guard`); builtins/self skipped. `DATE_POOL` when the edit or examples look
  date-related (`DATE_LIKE`). All source "edit", weak, under MAX_EDIT_ITEMS. Callers do not get guards/dates yet.
- **6.5** callers unlikely to run rank last (session memory of callers whose old side cannot run); open differences
  are never cut; skipped callers are named in the note, wake, Stop report, session map and CI.
- **6.6** `slowdown` status (`diff.slowdown_candidates`, `confirm_slowdowns`, at most 2 re-runs; worker reports
  `seconds`/`limits`); shown in ledger, map ("slow" callers), report, CI comment; `validate.py` counts it as checked
  but never as a detection.

## Sprint 6.8 (on main, 2026-11-15), general runnability from validation run 3 (docs/validation/2026-11-run3.md)

Plan in docs/ROADMAP.md section 3d. Success metric: the unchecked share on both sets.
- **6.8b** bytes, bytearray and memoryview parameters get inputs (`inputs.BYTES_HINTS`, `BYTES_POOL`, hint
  rewrite of `a|b` unions, edit splicing and guard values for bytes constants). The codec tags bytearray and
  memoryview separately so values round-trip and print as Python literals. Known weak spot: `_grid_values` and
  `_fits_hint` still strip `|None` by substring, so `list[int|None]` loses element Nones there.
- **6.8a** writes during module import, `setup_django`, `self` construction and input building are redirected,
  not refused: `lg_worker.setup_phase()` turns a `SETUP` flag on, and a write to a cache-like path (a path part
  below the project or home containing "cache", or a `.pickle`/`.pkl`/`.cache` suffix) goes to
  `<run scratch>/shadow/<real path>` and is read back from there. The flag is forced off around every compared
  call, so writes during a call stay blocked; writes into the project or home outside cache-like paths stay
  blocked at import. Each run (and each warm-server child) gets a fresh scratch folder. HOME, XDG_CACHE_HOME and
  TMPDIR are not changed. The audit hook no longer mistakes the int mode of `os.mkdir`/`chmod`/`truncate` for a
  file descriptor. Gaps: `os.path.exists`/`stat`/`listdir` do not see shadow files; `_cache_like` is a broad
  name heuristic; Linux bubblewrap not verified.
- **6.8c** `self` as a last resort (`lg_worker._instance_maker` after the repo-call, type-hint and no-argument
  paths): a recorded instance from tests or carved calls (`_carved_selves`, not weak), then placeholder
  constructor arguments (`_placeholder_maker`: None, 0, 1, '', 'x', [], {}, a namespace, a no-op function, True,
  ordered by annotation, harvested types and name hints; at most 24 attempts, stops after 2 hung ones, cached per
  class per run in `_LAST_RESORT`, chosen by count only so time never decides), then an instance made without
  `__init__` (`_bypass_maker`: `object.__new__` plus literal and parameter assignments from `__init__`). Inputs on
  a placeholder or bypass `self` are weak: both-raise is dropped; a difference still wakes, with a hedge, but CI
  fails only when some difference is on a real instance (`diff.placeholder_only`; placeholder-only is a
  `::warning` and its own report section). If old and new build the placeholder differently the inputs are not
  compared. `tools/validate.py` counts placeholder-only results apart (never as detections or quiet; the case
  stays unchecked).
- **6.8d** old-vs-old disagreement names its cause (`runner/noise.py::causes`, guard side, explains only, never
  changes what is compared; labels for heuristic causes are hedged: "values that look like random tokens"). The
  untested reason reads e.g. "non-deterministic: old code disagreed with itself on 2 of 3 inputs: object addresses
  in the return value (2)"; causes are also in the ledger evidence and `tools/validate.py` records and metrics.
  Benign noise is frozen at the source, identically for old and new, only when the caller is project code
  (`lg_worker._from_project`): `time.monotonic`, `perf_counter`, `process_time`, `thread_time` (+ `_ns`; 1 ms per
  reading from 1000.0), thread ids and default thread names. Process ids are **not** faked (a fake pid 4242 broke code
  that asks the OS about its own process, e.g. `psutil.Process(os.getpid())`, found in run 4): the project gets the
  real pid and ppid, and `lg_codec.canon` writes them as `<pid>`/`<parent pid>` (`lg_codec.set_pids`, set by
  `install_determinism`; ints equal to a pid and whole-number occurrences in strings, reprs and exception messages;
  only ids >= `PID_MASK_MIN`=1000, since smaller ones are common constants and an unmasked pid only makes old disagree
  with itself). A warm-server child also masks the server's pid, which modules imported before the fork read; known
  limit: the server is the child's real parent, so under warm workers `os.getppid()` also reads `<pid>` (a getpid ->
  getppid edit is hidden whenever the new side runs warm, even if the old side fell back to cold; an unchanged
  `getppid()` with one side warm and the other cold gives a false "different"). In
  containers with pids below 1000 (e.g. Docker CI) stored pids are not masked, so those functions are untested again
  (process-ids cause). Caveat: thread ids are still faked, and they carry the same OS-handoff risk the fake pid had
  (see HANDOFF follow-ups).
  **Pid collisions with inputs (fix 2026-11-29, plan `docs/research/2026-11-pid-masking-plan.md`, plan review PASS
  round 4, build review PASS round 4; user decisions D1-D6 as recommended):** a plain input number equal to a masked
  pid used to become `<pid>` on one side only (warm servers made it repeat for the server's lifetime), a false
  "different" (seen in CI twice). Now `_call_once` sets `lg_codec.COLLIDE` from `input_numbers(item)` (ints and digit
  runs in the encoded `item["args"]`, every tag's `v` string, bytes base64-decoded; never runs project code; cleared
  in `finally`); a collision is written as `{"t":"procid","v":"<pid>","or":N}` / `<pid or N>` in text, and
  `lg_codec.same` (used at every guard-side comparison: `compare_one`, OLD-A vs OLD-B, `same_state`, `_state_parts`,
  `_show_outcome`, `intent.matches`) accepts the label, the literal N or a token with the same N in that position.
  Without a collision output is byte-identical to before; `same` fails closed; `_PID_RE` lookbehinds keep a second
  scrub from nesting tokens; sets and dict keys sort by literal form only under a collision; worker-side `_same` and
  `_effect` stay `==` (one process, one item). A 500-character cut raise message is compared as a prefix, allowing
  only the token growth of the matched part (per direction) plus a cut-off token fragment. `noise` names "process
  ids" for these. Limits: a derived value (`x + 1`) equal to a pid collided until 2026-12-16 (`same_run`, see M3); a real pid and a colliding input in
  one set can sort apart; route body messages and fallback reprs (also cut) use full matching; on a colliding input
  the last few characters (up to the allowance) of a cut raise message are not compared; a cut raise message whose
  one side ends inside a number the other side shows whole as a token reads different (about 0.2-0.3% of random cut
  pairs in a fuzz); a message cut through a plain `<pid>` label (`...<pi`) against a digit at the same place reads
  equal on any input; pickled arguments are not scanned. **Fix 2026-12-01 (CI flake):** a negative input int (-4980) used to
  put -4980, not 4980, in `COLLIDE`, while the scrub masks the digit run inside "-4980/10"; on Linux each worker runs
  under its own bwrap parent (no `--unshare-pid`), so only one side's ppid matched. `input_numbers` now adds ints by
  absolute value and walks `timedelta` fields too. Limit: an enum input is walked by name only, so its value is not
  an input number. Tests: `test_nondeterminism.py` (token, equality, compare_one,
  input walk, cold parent pid, noise cause), `test_warm.py` (server-pid collision, real change next to one),
  `test_intent.py`, `test_django_routes.py::test_29c_route_id_equal_to_server_pid`; `conftest.skip_if_low_pids`
  (D5) guards the tests that need pids >= 1000.
  `time.sleep` and timed waits
  that run out (`Event.wait`, `Condition.wait`, `Queue.get`, `Thread.join`, `select.select`) advance the frozen
  clocks by the requested timeout, so deadline loops end. Not covered: `Lock`/`Semaphore.acquire(timeout)`,
  selectors, socket timeouts (a timed-out call after 200+ frozen readings is reported as a deadline loop on a
  frozen clock). An edit that only adds or removes a clock read stays a difference with a `clock_note` hedge.
  `id()` values and the order of id-hashed sets: see "Memory addresses" below.
- **Memory addresses (2026-12-30, `diff.drop_address_differences`, `is_address_noise`, `lg_worker.scatter_memory`):** OLD-A and OLD-B can agree on `id()`, `hash()` of an
  object or the order of a set while NEW has others: a false "different". Before a function is reported, the old code runs on its inputs in two more processes, one with
  another allocator (PYTHONMALLOC=malloc). Only at a place where those two disagree, and only by a value the old code gives there on that same input (or an address like
  it, a float's last digits, the same items in another order), is a difference excused. At most two rounds, 6 s together, ended early to leave 3 s for live replay; past
  the time the difference stands. In live replay OLD-B runs with that allocator. Up to 4 differing inputs get up to 32 repeats a round: few repeats of a value that comes
  out either way agree by chance. Still alarms: an address glued to letters, `id() % 97`. Check a change with 1,000 repeats of its tests, on the cluster.
- **6.8e** unreached changed statements are diagnosed and fed back into inputs (`runner/feedback.py`, guard side).
  `diagnose` walks the function's ast from each unreached statement up to its def: if/elif/else, while, for (iterable
  not empty), except, try-else, match case, nested defs, and the early exits before it (`if c: return`, `assert`); a
  line after an unconditional return/raise, or under `if False`, is named dead. Comprehension filters are not
  diagnosed: the line gate is per statement, so the tracer cannot tell whether a filter inside one ran. The untested reason gets the chain in
  words, plus where the inputs stopped ("line 7 only runs when the `if not table` on line 2 does not return and ...; the
  inputs reached line 4 but the early `return` there always happened"). `diff.second_pass` then runs one bounded extra round (at most
  `feedback.MAX_FEEDBACK_ITEMS`=40 inputs per edited function, not callers or routes) when the result is untested for
  an unreached reason and the check's limit (3 s floor to build, 1.5 s left after building to run; the run limit is
  what the check's limit has left, never more) and the function's own 10 s budget have time left: bases are the
  first-pass inputs that got furthest along the chain (the worker reports each input's own lines, spec `input_lines`),
  and each new input changes the tested parameters to values built to meet the whole chain, then one parameter at a
  time (compared constants and neighbours, None, truthiness, isinstance samples, `in`/`not in`, len, str methods,
  startswith/endswith, regex strings from a walk of the pattern, dict keys, two-parameter relations, defaults).
  Conditions over parameters, literals and whitelisted builtins/str methods are evaluated in the guard process on
  plain decoded values only (never project code; no growing operators on large operands; values over
  `feedback.MAX_SIZE`=10,000 items are neither read nor built, and a condition needing one is skipped with a note;
  the regex walk stops past `MAX_REGEX_TEXT`; regex off the main thread only on short text; the 2 s build deadline is
  checked inside each plan too) to rank candidates. Inputs are source "feedback", weak; outcomes are appended and
  `compare_one` runs again (`diff._second_compare`), so status rules are unchanged: a changed statement counts as
  reached by the second pass only when a second-pass input that `compare_one` compared ran it (`Result.compared`);
  both-raise guesses, timeouts, set-up failures and old-vs-old disagreements do not count, and are named in the
  reason (`feedback_raised`, `feedback_dropped`). A difference only on second-pass inputs (`feedback_only`) still
  wakes and fails CI like other edit guesses, with a hedge in the wake and ledger, and is listed apart by
  `tools/validate.py`. Result fields `unreached_chains`, `feedback_tried/reached/seconds/note` (also in
  `tools/validate.py` records). Fixtures: about
  0.11 to 0.28 s added per check (one more round of the three worker processes; on a project with slow imports that
  round costs its import time again unless warm workers are on). Cannot aim at: `self` attributes, results of other
  calls, globals, files or other external data; conditions with more than 3 tested parameters are only built step by
  step, not searched.
- **6.8f** held-out set 2 (`docs/validation/holdout-set-2.md`, 9 BugsInPy bugs in ansible, fastapi, scrapy, chosen
  before any run) and validation run 4 (`docs/validation/2026-11-run4.md`). `tools/validate.py` has a third set,
  `holdout2` (`HOLDOUT2`, "Held-out set 2"; `HELD_OUT` = both held-out sets), reported apart in metrics, tables and the
  top summary lines. Run 4: held-out set 2 had 8 of 9 unchecked without fix tests and found 1 of 9 (2 of 9 with fix
  tests). The frozen-pid regression it found (thefuck-1) is fixed; see 6.8d. Open findings: home-directory writes at import that are not cache-like are still refused; one function was "verified" on a
  placeholder `self`, possibly without the input that shows the bug (not checked). Do not tune on set 2 without a set 3.

## Sprint 7.4 Part A (on main, 2026-11-20), A2 throwaway working folder

Plan: docs/research/2026-11-sprint7-4-plan.md (with the reviewer's round-2 corrections).
- `runner/scratch.py` (guard side): every process that runs project code for a check (cold worker, warm-server child,
  affected-tests pytest) gets a working folder in the system temp folder, never the real tree as a writable cwd.
  `behavioral_diff.cwd_mode: auto|clone|copy|empty|off` (default auto) and `behavioral_diff.cwd: <subdir>`. Auto: a
  copy-on-write clone file by file (`clonefile(2)` via ctypes on macOS, the FICLONE ioctl on Linux; never `cp -c`,
  whose fallback is silent) when a probe clone works and the tree has at most `MAX_CLONE_FILES`=20,000 files; else a
  copy when at most `MAX_COPY_FILES`=2,000 files and `MAX_COPY_BYTES`=50 MB; else `off` (the real tree, read-only
  under the OS sandbox) when an OS sandbox is active, else `empty`. A clone that fails on one file after a good probe
  copies that file, but the copied bytes are capped at 50 MB, then off/empty with the reason; there is no uncapped
  copy. Only the probe result is cached (`.legacyguard/cwd_strategy.json`, keyed by tree, devices, platform, mode).
- Listing rule, both trees: walk the tree; prune `.git` (folders, and a worktree's `.git` pointer file), caches,
  `node_modules`, `.eggs`, `*.egg-info`, `htmlcov`, `build`/`dist`/`_build` at the tree's top level only (`pkg/build/`
  stays), folders holding `pyvenv.cfg` or `conda-meta`, nested `.git` folders, and sub-folders on another device
  (mount points). The working tree's folder has git-ignored files; the baseline never
  had them (as before).
- Phase 1 is safety only: imports still come from the real tree (absolute `sys_path`), and the worker adds the folder
  to `SCRATCH["protect"]` (`lg_worker.use_cwd`, also in the warm child; with `cwd: <subdir>` the whole folder root
  is protected too, request `cwd_root`, so `../x.txt` is refused as it was in the tree), so writes there during a call are refused
  and setup cache writes redirected, exactly as for the tree. pytest has no in-process guard, so a test's relative
  writes land in the folder. pytest runs through a launcher (`affected_tests.LAUNCH`) that drops only `''` and `.`
  from `sys.path`, with absolute test paths and `--rootdir=<tree>`; results stay keyed by relative nodeids.
- One folder per tree per check: `scratch.for_trees` (re-entrant, prepares on first use, releases at the outermost
  exit); `post_edit` opens it once around `differ.run` and `engine.affected_tests`; the Stop audit and `ci.run` (so
  `tools/validate.py`) open one block for their whole run; `scratch.current` prepares on demand only for direct
  callers. OLD-A and OLD-B share the baseline's folder. Part A clones both trees per check (2k-file fixture: clone
  0.27 s, copy 0.42 s per tree on this Mac).
- The Markdown session report (not the session-map HTML) has an "Isolation" line (OS sandbox and working-folder labels with file and byte counts); without
  an OS sandbox it says absolute-path writes are stopped only by the in-process guards. A cwd change does nothing for
  absolute-path writes: 6.8a's redirect/refusal and the OS sandbox handle those.
- The working folder has no `.git`, so project code (or a test) that runs `git` from the cwd finds no repository.
- Limits: a write that gets past the in-process layers in OLD-A can be seen by OLD-B; in a Stop audit or a `ci.run`
  (so `tools/validate.py`) one folder per tree is shared across all files of the run, so such a write can also be
  seen by later files' checks; `lg_codec.canon` did not mask the folder path until 2026-12-16 (see "Mined set" below; a result holding the cwd differed
  between trees, as tree paths already did; the hook pid in the folder name is base 36, so pid masking leaves it
  alone); `_sweep` can misjudge pids across containers that share /tmp with separate pid namespaces; the warm server itself keeps the tree as its cwd, so a module storing
  `os.getcwd()` at import gives untested or a difference on a warm/cold mix, never a hidden one; `empty` mode makes
  relative reads fail (if old and new raise the same error, no difference is seen); `indexer/routes.py` and
  `coverage_map.py` still run in the tree; target code calling `os.chdir` changes the cwd for later inputs.
- Tuning-set run after 7.4 (`--fix-tests both`, 2026-11-20): 8 of 9 detected without the fix's tests, 9 of 9 with
  them; thefuck-1 quiet without, detected with; every function's status and reason identical to run 4 plus the
  thefuck-1 fix. Every case used `clone` (clonefile, 18 to 927 files) under sandbox-exec, one folder per tree per
  case and mode. Held-out sets not run.
- Follow-ups: Part B (done, see below), 7.4b bwrap overlay, phase 2 imports from the folder, the
  empty-mode relative-read rule, masking cwd paths in `lg_codec.canon` (see HANDOFF).

## Sprint 7.6 Part A (on main, 2026-11-22), contract tools: oasdiff and Django model drift

Plan: docs/research/2026-11-sprint7-6-plan.md (reviewer PASS round 3; user decisions D1-D6, D8 at its top).
- **`guardlib/contract_tools.py`**: `find` (config `contract_tools.oasdiff: auto|false|<path>`, `makemigrations: auto|false`; else
  `shutil.which`), cached in `.legacyguard/tools.json` with the binary's stat and version; `run` never raises; decisions
  come from parsed JSON, never exit codes. `refresh(cfg, reset_counters)`: only SessionStart passes True; Stop and
  `ci.run` keep the counters. Notes are `(kind, text)` pairs shown once per session (`ledger` `tool_notes`).
- **oasdiff** (v1.39.0 read at the tag; JSON `level` is an int, 3 ERR / 2 WARN / 1 INFO; `id` may be missing):
  `checks.check_http_file(..., tools=)` runs `oasdiff breaking <base> <rev> -f json` when the configured contract file
  is edited, in PreToolUse (timeout `pre_edit_timeout_s`=0.8), at Stop and in `ci.run` (`timeout_s`=20). ERR changes
  become `Break`s (source `oasdiff`), WARN a context note; anything else (missing tool, timeout, bad JSON, broken YAML,
  new contract file) falls back to `contracts_parse` exactly as before (`tools=None` is today's path). Each spec text is
  parsed once (`contracts_parse.http_items_from`). Internal refs only: `--allow-external-refs=false`. Sibling-file
  `$ref`s: copied into temp trees and run only under `os_sandbox.wrap` (no network, writes only to its temp folder);
  without an OS sandbox oasdiff is not run (D8). Remote, absolute, out-of-tree, symlinked-out refs, too many or
  unreadable files: never given to oasdiff. Runs with a temp cwd and no `OASDIFF_CONFIG`, so a project's `.oasdiff.*`
  is ignored (D5); `--open` is never passed. Skip rule: `tools.json["oasdiff"]["pre_edit_timeouts"]`; a pre-edit
  timeout adds 1, a run in time sets 0, at 2 PreToolUse skips oasdiff with one note; reset only at SessionStart or
  when the binary's stat or the config changes (so at most two pre-edit timeouts per session per binary).
- **Django model drift** (`guardlib/migration_drift.py`, target side `runner/lg_migrations.py`, stdlib, Django imported
  after `lg_worker.prepare`): `makemigrations --check --dry-run`, non-interactive, verbosity 1, under the worker set-up
  (blocks, stubs, OS sandbox, throwaway cwd, `-B`), no database. Four patches: `check_consistent_history` and
  `run_formatters` to no-ops; the non-interactive questioner's not-null and `auto_now_add` questions record a
  `needs-default:<model>.<field>` item and return None so detection goes on (no exit 3); `detect_conflicts` records
  `{app: leaves}` and returns {} (no CommandError). Operations are read from `write_migration_files`. Runs in both
  trees; only items new in the working tree are reported (a conflict is new for a new app or a grown leaf set), so old
  drift never hides new drift. Baseline result cached in `migration_drift_base` (key: baseline commit, generation,
  `django_settings`, target interpreter realpath/mtime, io, source_roots, env; Django version checked after the run).
  - PostToolUse: when a models or migrations file was edited, run outside the ledger lock inside the check's
    `for_trees` block; a context note only, never a wake on its own (D2).
  - Stop: `audit.run(cfg, data, log=)` opens one `for_trees` block for drift and the behavioural diff, computes drift
    before `_contract_findings(drift=...)` so drift items join `seen_items` before the `not_applied` sweep; findings are
    `contract_break` (D6, source `makemigrations`), `file` = the app's models file, `code_hash` = sha(item) (plus leaves
    for a conflict), the same in CI. A failed or not-checked run leaves drift findings unchanged.
  - CI: `ci.run` adds drift breaks after the same waiver key; `Outcome.notes`; third-party app drift
    (`django-app:<app>`) annotated `::warning` without `file=`.
- Also: `ledger.SOURCES` gains `oasdiff` and `makemigrations`; fixed a crash when a Django migration `.py` was edited
  with no `contracts.db` (`audit._migrations` and `pre_edit._read_migrations` did `path / None`); the report has a
  "Contract tools" line; `requirements-dev.txt` adds `django>=4.2` (D3); oasdiff is not installed in CI (D4).
- Measured (this Mac): pre_edit with a fast fake oasdiff 0.03 to 0.13 s; with a hanging fake 0.82 s; drift `run_tree`
  about 0.19 s per tree on the fixture (0.28 s whole process on Django 6.1.3 and 5.2.19).
- Limits: the real oasdiff binary was never run here (timing, JSON shape only pinned by a fake; tests 14-15 skip
  without it); Linux bwrap for the sibling-ref path not verified; Django 6.0 not run (5.2.19, 6.1.3 were); no real
  Django project (`django.setup()` cost unknown); Stop end to end through `stop_audit.handle` not tested; "not checked"
  notes at Stop are not deduplicated. Only edits to the contract file itself run oasdiff (a `$ref`'d sibling edit is not
  diffed at PreToolUse). Parser and oasdiff waiver items differ. Drift needs the settings and the DB driver to import in
  the worker, else "not checked". A renamed field shows as remove plus add. A drift waiver is keyed on Django's one-line
  description, so it survives a later type change with the same description. Turning the check off mid-session sweeps
  drift findings to `not_applied` (reads as fixed).
- Tests: `tests/test_contract_tools.py`, `tests/test_pre_edit_oasdiff.py`, `tests/test_migration_drift.py`
  (`tests/oasdiff_fake.py` pins the v1.39.0 JSON shape).

## Sprint 7.6 Part B (on main, 2026-11-26), code-first OpenAPI

Plan: docs/research/2026-11-sprint7-6b-plan.md (reviewer PASS round 3; user decisions D1 FastAPI-style `app.openapi()`
only, M1 block the Stop once, D10 a paused check restarts only on a cache-key change, the rest as recommended).
- **Why a separate script:** a model-only edit (a pydantic field renamed) gives no behavioural targets
  (`changed_targets` excludes classes), so the spec is built by `runner/lg_openapi.py` (target side, stdlib), not a
  worker spec. It runs `lg_worker.prepare` (blocks, stubs, scratch, OS sandbox, throwaway cwd), `reset_determinism`,
  then `load_app` and `app.openapi()` under `setup_phase()`; writes canonical JSON (`jsonable_encoder` only when FastAPI
  is loaded) plus the project files it imported, the app file, FastAPI/pydantic versions and blocks.
- **`guardlib/app_openapi.py`** (guard side): `enabled` (config `contract_tools.openapi_from_app: auto|false`),
  `applies` (D6 trigger), `cache_key`, `run_tree`, `compute` (one deadline `SPEC_BUDGET_S`=45 s; the baseline built twice
  in parallel with the working tree; a half-built baseline retried once and never cached; byte-equal specs skip the
  tool; old-A vs old-B diffed once per session and cached as the noise list; oasdiff with `internal_only`
  (`--allow-external-refs=false`) or the parser fallback), the cache file `.legacyguard/app_openapi_base.json` (M3;
  deleted at SessionStart after the ledger reset), failure memory, wake/context texts, `record_run`.
- **Noise rule (D4):** an old-vs-new break that old-vs-old also reports is dropped; a break is hedged only when it shares
  `(operation, path)` with a WARN/ERR old-vs-old change. Default-value and operationId changes are INFO in oasdiff
  (read in rules.go, not run), so import-time defaults do not hedge real breaks.
- **Trigger (D6):** no cache or a different key: any guarded source edit runs the check once (that builds the cache);
  then only files in the baseline's import set, the last complete working-tree run's import set, or the app module. A
  cached `kind: none` (no `openapi()`) stops later runs, so an app that gains `openapi()` during the session is not
  checked until the next session. **Pause (D10):** a check whose baseline was not fully built
  records `app_openapi.failed {attempts, detail, paused}` under the key (updated under the store lock from the
  session.json read there); after `MAX_BASE_ATTEMPTS`=2 the check is paused until the key changes, with one
  `app-openapi-paused` note and a "paused" report line. If both attempts built one identical text it is cached with
  `stable: None` instead: every later break of the session is hedged (non-blocking RISK, never a wake).
- **PostToolUse:** `compute` runs outside the lock inside the check's `for_trees` block; the wake (D3: new ERR items,
  once per item per session, re-checked against `app_openapi_seen` under the store lock) is raised before the
  no-targets return, so a model-only edit wakes; `wakeups` goes up once if either the diff or the spec wakes. WARN and
  hedged breaks are context notes.
- **Stop:** `audit._app_openapi` after the drift check; findings are `contract_break`, source `app-openapi` (D9),
  `contract_kind: "http"`. Lifecycle (`_oas_findings`): standing -> FAILURE, `recorded`/`not_applied` -> `open` (blocks
  once, M1); hedged -> RISK `hedged`, `open`/`applied`/`not_applied` -> `recorded` (M2); `waived` stays; `recorded`
  findings no longer reported go to `not_applied`. A not-checked or paused run sweeps nothing. D5: a code-first break
  equal on `(id, operation, path, text)` to an oasdiff break of the static `contracts.http` file in the same run is
  dropped.
- **CI:** `ci._app_openapi` runs once whenever a guarded `.py` changed (no cache); standing breaks after the waiver key,
  hedged lines and notes in `out.notes`; `app:` pseudo-files annotated without `file=`; counts toward failure only
  under `fail_on: any` (M4).
- Also: `oasdiff_breaking(internal_only=, label=)` (refusal texts say "the app's generated spec", temp paths stripped);
  `ledger.SOURCES` gains `app-openapi`, session keys `app_openapi`, `app_openapi_seen`; the report's "Contract tools"
  line has an "app OpenAPI: ..." part; `tests/oasdiff_fake.py` gains `diff` (oasdiff levels) and `diff-loud` (a default
  change at level 2, a stand-in for the hedge path, not oasdiff's real level) modes.
- Measured (this Mac, fixture): spec build 0.22 to 0.23 s per tree; whole PostToolUse check 0.38 to 0.39 s on the first
  check of a session, about 0.26 s later (cached baseline).
- Limits: FastAPI-shaped `app.openapi()` only; mounted sub-apps and `include_in_schema=False` routes are not in the
  spec; a project that replaces `openapi()` is compared on what it returns; reordering `methods=[...]` changes the
  operationId (INFO, not reported); a baseline that cannot be built costs the first two guarded edits up to 45 s each,
  then the check pauses (a transient failure is not retried until the key changes); pydantic renames a component when a
  second model of the same name appears, and the parser fallback then compares none of its fields (it names them in a
  note); only the baseline is built twice, so a nondeterministic working tree with a stable baseline is not detected;
  a wake can repeat a break the PreToolUse oasdiff check already asked about (D5 dedupes only at Stop and in CI);
  waiver items differ between oasdiff and the parser; the trigger set misses modules imported only inside functions;
  CI runs it on every PR that changes a guarded `.py`; the worst-case PostToolUse sum (85 s first check, 60 s later,
  before the diff) can still pass the 150 s hook limit with a large diff (fails open; Stop repeats it); at the deadline
  a `run_tree` thread is not waited for. Unverified: the real oasdiff binary (JSON loading, timing, rule output for a
  rename, default change, pure component rename), FastAPI with pydantic v1 or versions other than 0.162.x, Linux
  bubblewrap. Do not validate it on held-out set 2.
- **Fix after Part B (process groups):** on CI's bubblewrap 0.11.1 a timed-out `subprocess.run` killed only bwrap; the
  Python inside was reparented to init and kept spinning (test 17's hanging import left three spec builds at ~90% CPU
  for the whole suite, so an unrelated regex-draw test ran out of time on every Ubuntu job). `os_sandbox.run(cmd,
  timeout, ...)` has `subprocess.run` semantics, starts the child in its own session and on timeout (or any other
  exception) kills the whole process group with SIGKILL, then reaps it before raising. Used by every runner of project
  code: the diff worker, affected tests, route introspection, coverage map, Django drift, the spec build, the sandbox
  probe, and `contract_tools._run` (oasdiff). Left alone on purpose: `warm.py`'s long-lived server (already its own
  session) and `inputs.py`'s guard-side regex child. Tests: `tests/test_process_group.py`; test 17 checks its three
  build pids are gone. Limits: grandchildren left after a clean exit are not killed; the reap can add up to 5 s; a
  KeyboardInterrupt landing after the child was reaped could in principle `killpg` a reused group id (tiny window).
  Side effects: children no longer share the hook's process group, so a kill aimed at the hook's group (if Claude Code
  ends a timed-out hook that way, which is inference, not known) no longer reaches them; bwrap's `--die-with-parent`
  (short-lived runs) and the worker's per-call alarm still bound them on Linux, but on macOS and without an OS sandbox a
  hung spec build, drift run, introspection import, coverage pytest or oasdiff would keep running. On Linux the
  sandboxed Python is not the session leader, so project code calling `os.setsid()` at import leaves the group and
  escapes the timeout kill (not refused by the worker today; `--unshare-pid` or refusing setsid/setpgid would close it;
  reasoning only, not run).
- Tests: `tests/test_app_openapi.py` (21, real FastAPI; module skip without it, Flask test has its own importorskip),
  `tests/test_app_openapi_guard.py` (18, canned builds, no FastAPI).

## Sprint 7.6 Part C (on main, 2026-11-26), squawk for SQL migrations

Plan: docs/research/2026-11-sprint7-6c-plan.md (reviewer PASS round 3; user decisions D8 one real-binary check, D7 (b)
`squawk-cli==2.74.0` in `requirements-dev.txt`, D3 squawk's own break set, the rest as recommended).
- **Where:** `.sql` files under `contracts.db` only (a Django migration `.py` never runs squawk). PreToolUse (cap
  `pre_edit_timeout_s`=0.8, skip rule per tool: `pre_edit_allowed(cfg, "squawk")`, `_bump_timeouts(..., tool)`), Stop
  and `ci.run`, through `checks.run_checks(..., allow_squawk, tool_state)`; not PostToolUse (D1). Config
  `contract_tools.squawk: auto|false|<path>`, optional `squawk_pg_version` (quoted string, `^[0-9]{1,4}(\.[0-9]{1,4}){0,2}$`;
  ints taken, floats and bools refused with a note) and `squawk_assume_in_transaction` (default false) (D6).
- **Run (`contract_tools.squawk_lint`):** `prepare()` strips a BOM, turns `\r\n` and lone `\r` into `\n` (squawk breaks
  lines on all three) and rewrites `squawk-ignore*` comments to the same length so they silence nothing (D5). A fresh
  `lg-squawk-*` folder is the cwd; squawk gets `--reporter json --config squawk.toml [before.sql] after.sql` (relative:
  squawk globs every path), our own config file (so a project `.squawk.toml` found by squawk's walk-up search is
  ignored), `input=b""`, no `--include`/`--exclude`, env without `GITHUB_ACTIONS` and `SQUAWK_*`. Through
  `_run(cmd, timeout, cwd, env, input=None, text=True)` and `os_sandbox.run` (process-group kill); `text=False` decodes
  UTF-8 with `errors="replace"`; oasdiff's call is unchanged. Results come from parsed JSON (exit code only checked for
  consistency); any `level: "Error"` (syntax error) is a `parse` refusal.
- **Mapping (D3, `SQUAWK_CLASSES`):** break = the 21 default-on rules squawk tags "backwards compatibility" plus
  `ban-drop-column`; risk = locking and run-time rules, one context/report/CI note per file, never a finding (D4);
  ignored = `prefer-*`, `ban-char-field`, timeout rules, enum ordering, `unused-ignore`; unknown rule names are counted
  ("1 unknown rule ignored", capped list of 20 in `tools.json`). Opt-in rules are never enabled (D9).
- **Items (D2 a, supplement):** the regex items (`contracts_parse.dangerous_statements`, now built on
  `dangerous_statement_spans`) are unchanged; squawk adds `Break`s (source `squawk`, `Break.line` set) only for
  violations in the new text that are not in the old. Key `squawk:<rule>:<window[:80]>:<sha12(window)>`, the window
  being the enclosing statement found on comment-blanked text. A squawk item is dropped when one of the five overlapping
  rules hits a statement a new regex item already covers, or when a `ban-drop-column`/`renaming-column` window names
  the table and column of a new SQLite `column:<t>.<c>` item.
- **Fail-open:** missing binary (one note per session, only when a `.sql` under `contracts.db` is checked, D10), bad
  configured path, timeout, failed start, bad output, parse error or an exception: the regex check alone, one note per
  kind, the file marked unchecked with a kind (`off, missing, timeout, unstartable, failed, parse, slow, stopped`).
  **Time rule:** at Stop and in `ci.run` (one `tool_state` per run) the first timeout or failed start stops squawk for
  the rest of the run; later files get the regex check only with one `squawk-stopped` note (bounds the time spent
  under the ledger lock).
- **Lifecycle (D11, `audit._squawk_kept`):** switched off (`squawk: false`) sweeps open squawk findings to `not_applied`
  ("squawk switched off" in the report); every other unchecked kind keeps them open.
- Also: `ledger.SOURCES` gains `squawk`; CI annotations carry `line=` when known; the "Contract tools" report line shows
  a squawk part when `contracts.db` is set; the `--version` probe in `refresh` runs through `os_sandbox.run`.
- Measured (squawk-cli 2.74.0, macOS arm64): direct run median 0.0046 s; `squawk_lint` 0.0066 s; whole `pre_edit.handle`
  in process 0.008 s with squawk, 0.0015 s without. The real binary confirmed the JSON shape (squawk's own snapshots
  byte for byte), zero-based lines and UTF-8 byte columns, BOM and CR handling, exit codes (1 for config, missing-file
  and non-UTF-8 errors, 2 for usage errors), `--config` replacing the walk-up search, and that block comments and string
  literals are not reported by squawk.
- Limits: PostgreSQL only (SQLite `AUTOINCREMENT`, MySQL backticks fail to parse: regex check only, with a note); the
  regex items still fire on statements inside `/* */` comments or strings (squawk does not; a veto is a follow-up, D2 c);
  the 25 compatibility-tagged opt-in rules (e.g. `ban-drop-index`, `ban-drop-trigger`, `ban-set-default`) are not run;
  squawk-only items exist only where squawk ran (a PreToolUse timeout followed by a clean Stop gives a new open finding
  that blocks the Stop once; CI without squawk has none); waivers hold only while the file's hash is unchanged;
  `_blank_comments` treats `--` or `/*` inside a string or dollar-quoted body as a comment, which can cut the key window
  short (key stability, not detection); a binary that finishes each file just under the timeout is not stopped by the
  time rule; a squawk found on a project-local `PATH` folder is trusted (regex items survive). With
  `assume_in_transaction` true, squawk 2.74.0 reports `ban-concurrent-index-creation-in-transaction` only after an
  explicit `BEGIN` (the plan's D6 text said every one). `ALTER TABLE t DROP identity` is a column drop to squawk; the
  fake excludes that word. Unverified: Linux and musl builds before CI, a panic's exit code, no network calls (inferred),
  hook timing as a separate process.
- Tests: `tests/test_sql_migration_checks.py` (today's regex behaviour pinned first), `tests/test_squawk.py` (fake and
  real binary; real tests find squawk on `PATH` or in pip's scripts folder), `tests/squawk_fake.py`.

## Sprint 7.6 Part D (on main, 2026-11-26), buf breaking for Protocol Buffers

Plan: docs/research/2026-11-sprint7-6d-plan.md (reviewer PASS round 3; user decisions D8 one checksum-verified
download, D7 (b) a pinned buf in CI, D1 (b) Stop and CI only, the rest as recommended; build note at its top).
- **Config:** new `contracts.proto: <folder>` (the import root, relative to scope; `.` is the scope root). Refused with
  a note (kind `config`, findings kept): names ending `.proto`/`.yaml`/`.yml`, `..`, absolute, outside scope.
  `contract_tools.buf: auto|false|<path>`, `buf_category: FILE|PACKAGE|WIRE_JSON|WIRE` (default FILE, buf's own; else
  a `buf-category` note and FILE). Auto-setup (`autosetup._proto_folder`) writes the key once from a single tracked
  `buf.yaml` (v1, or v2 with one module), relative to scope, only when inside it; `ci.load_cfg` maps it. No project
  `buf.yaml` is needed or read (D3, D5).
- **Run (`guardlib/proto_contract.py`, `contract_tools.buf_breaking`):** only `.proto` bytes under the folder are
  copied into a fresh `lg-buf-*` folder as `base/` and `rev/`, each with our own v2 `buf.yaml` (written after the
  files, so nothing collected can replace it; any folder component named `buf.yaml`, `buf.work.yaml` or `buf.lock`,
  any case, refuses the run). Command `buf breaking rev#format=dir --against base#format=dir --error-format json
  --disable-symlinks`, cwd the temp folder, every `BUF_*` stripped, `BUF_CACHE_DIR`/`BUF_CONFIG_DIR`/`BUF_DATA_DIR`/`HOME`
  inside it, stdin `b""`, through `_run` → `os_sandbox.run`, wrapped in the OS sandbox when active (D10). A v2
  `buf.yaml` in the input stops buf's walk-up config search at once, so a parent `buf.yaml`/`buf.work.yaml` is ignored
  (the real binary showed a parent `except:` silently dropping a rule without it). The real binary refuses
  `--config`/`--against-config` with a folder input, so they are not passed. Identical sides skip buf.
- **Output:** one JSON object per line, decided from the lines, not the exit code (100 for breaks and for compile
  errors). Every rule of the chosen category is a break (source `buf`); `COMPILE` lines are a `compile` or (for
  "imported file does not exist") `imports` refusal; BSR deps are never fetched (D4). Keys
  `buf:<rule>:<rel or ->:<message[:80]>:<sha12>`; `line` is None when the positions are 1/1/1/1 (FILE_NO_DELETE,
  MESSAGE_NO_DELETE, SERVICE_NO_DELETE); path-less rules are filed under the folder and annotated without `file=`.
  Oldest buf 1.32.0 (first v2 `buf.yaml`; D11), version parsed with an anchored ASCII regex, unknown versions tried.
- **Hooks:** Stop (`audit._proto` in order: unset → `buf-unset` note once when an in-scope `.proto` changed, None;
  invalid or out of scope → not checked, kind `config`, every Stop; no `.proto` changed → None; else `compute`) and
  `ci._buf`; one buf run per Stop. Not PreToolUse or PostToolUse (D1 b), although the measured cost passed the gate.
- **Lifecycle (D6, `audit._buf_findings`):** switched off, the key removed ("contracts.proto not set" in the report) or
  a Stop with no `.proto` change sweeps open buf findings; every other not-checked kind (missing, old, timeout, failed,
  compile, imports, refused, config, too large) keeps them. Lookup by `(file, item)`, so a waiver holds for the
  session across edits; a new session and CI use the hash. No built-in parser fallback (D9).
- Also: `ledger.SOURCES` gains `buf`; the "Contract tools" report line has a buf part when `contracts.proto` is set
  or a buf finding exists; `refresh` probes `buf --version` only when `contracts.proto` is set; the README documents
  the key. CI (`.github/workflows/tests.yml`) downloads buf v1.75.0 for the runner (`curl -fsSL`, `shasum -a 256 -c`
  against pinned values, fails on mismatch or an unknown runner) into `$RUNNER_TEMP` and sets `LEGACYGUARD_TEST_BUF`.
  Real-binary tests find buf via `LEGACYGUARD_TEST_BUF`, then `PATH`, and skip without it or below 1.32.0.
- Measured (buf 1.75.0, macOS arm64, median of 10): 3-file pair 0.089 s sandboxed (0.067 s not); 200-file module
  0.259 s (0.216 s). The cache gets only empty folders; HOME and XDG stay empty; the macOS sandbox denies writes and
  connects.
- Limits: FILE breaks include file and package moves (by design); buf versions 1.32 to 1.74 were not run (the COMPILE
  and import behaviour changed in 1.68; 1.52.x garbles MESSAGE_SAME_JSON_FORMAT's message and so its key); a lone CR
  puts every annotation on line 1 (CI shows `line=1`); a rename gives two findings (FIELD_SAME_NAME and
  FIELD_SAME_JSON_NAME); imports from outside the folder or BSR deps are never checked; Linux bubblewrap with buf first
  runs in CI; `getDescriptorAndLocationForDeletedMessage` read only by inference; the SessionStart `--version` probe
  runs unsandboxed with the full env (as for oasdiff and squawk).
- Tests: `tests/test_buf.py` (76, 9 need the real binary; `test_fake_matches_real` compares the fake's bytes to the
  real binary's), `tests/buf_fake.py`.

## Sprint 7.5 (on main, 2026-11-29), Django route diffing

Plan: docs/research/2026-11-sprint7-5-plan.md (reviewer PASS round 4; user decisions D2 (a) block the database in every
Django process, D15 (a) all frameworks, D10 (a) plain Django only (7.5b may download `djangorestframework`), D17 (b),
the rest as recommended). Build reviewer PASS round 2 (round 1: D12 and `debug=False` were not pinned by any test;
over-cap routes were worded as callers).
- **Django mode (D1, `engine.django_mode`):** `django_settings` set and `app` empty, or `app:` loading a Django
  `BaseHandler` (never called). INTROSPECT sets up Django before `load_app` whenever `django_settings` is set; with a
  Flask/FastAPI `app:` a Django set-up error is ignored. `lg_worker.django_routes` walks the resolver (include(),
  namespaces, converters, `re_path`; an include() of a module object records its `__name__`): one row per method,
  CBVs from `view_class` and `http_method_names` minus head/options/trace, function views from a declared
  `require_http_methods` list or GET (D4, plus up to 3 methods seen in literal test calls; deleted views fall back to
  `route_decorators.django_methods`). New route columns (D11, `ALTER TABLE`, duplicate column = success): `url_name`,
  `urlconf_file`, `own_pattern`, `regex`, `converters`, `view_class`, `view_file`, `view_mro`, `method_source`. An index
  built before 7.5 rebuilds its routes once (`ROUTES_VERSION`). Meta: `route_framework`, `django_root_urlconf`,
  `django_atomic_requests`. DRF: see Sprint 7.5b.
- **Requests (`routes_diff`):** `Row`; samples for int/str/slug/uuid/path converters and regex groups; test literals with
  `reverse`/`reverse_lazy`, form data, JSON, GET data as query params (appended to the path, `client.generic`).
- **Worker (`_django_caller`):** `setup_test_environment(debug=False)` per route run and torn down in `run_route`'s
  `finally` (D17 b: function diffs keep the project's settings; the warm server never calls it; failure = status
  `setup_failed`, untested "the Django test environment could not be set up"); `Client(raise_request_exception=False)`;
  cookies cleared before each request (D12); `secure=True` when `SECURE_SSL_REDIRECT` (D14); method-aware `routed`.
  Compared (D6): status, content type, body (JSON parsed, else text, 4000 chars); with `exc_info`, the exception type
  and message replace the body. `run_route` writes a never-compared `django` field (`env_setups`, `env_teardowns`,
  `urlconf_imported`). `_http_caller` returns `(call, close)`.
- **Database (D2, `block_django_db`, in `setup_django` for every Django process: cold workers, work-server children,
  the baseline server, INTROSPECT, `lg_migrations.py`):** `ensure_connection` (and `_cursor` where overridden) is
  patched on the base class and on the class of every alias in `connections.settings`, and every class attribute of a
  backend module that is that module's `complain` (the dummy backend of `DATABASES = {}`) is replaced, so any query
  appends `database` to BLOCKS and raises `GuardBlocked`. One blocked request makes the route (or function) untested
  "needs a database" when there is no difference. This ends a false pass (under `io: stub` an ORM call failed the same
  way on the FakeConnection in both trees) and costs one: an edit that adds or removes a query is untested, not
  different. `ATOMIC_REQUESTS` makes every route untested; the reason says so (D3, routes only).
- **Determinism (D7):** `django.utils.crypto.secrets` is replaced by a seeded object (real `compare_digest`), reseeded in
  `reset_determinism`, so CSRF tokens and session keys repeat.
- **Targets (`engine`):** CBV hook and mixin methods (`get_queryset`, `get_context_data`, ...) target the routes of every
  view class whose runtime MRO (`view_mro`, project classes only) has them, gated on the edited method; an edited handler
  method (`get`, `post`) targets only its own rows; at most `MAX_ROUTES_PER_HANDLER`=4 routes per edited function
  (Django only). urls.py edits (D8, `urlconf_route_targets`, new `runner/django_urls.py`, ast only): entries paired by
  route then name; changed or removed entries (and everything under a removed include()) target their baseline rows,
  a non-literal `urlpatterns` targets all of that file's rows, at most `MAX_URLCONF_ROUTES`=6; a root URLconf of
  include()s only is covered; additions get no target; a view swap with equal output stays untested, the reason naming
  the new view ("the edited URLconf now routes it to `views.hello2`"). Over-cap routes carry `kind: "route"` and are
  worded as routes in the note, the Stop report and CI ("Routes not run"); the session map leaves them out.
- **D15, all frameworks:** `_handler_span` returns `(span, absent)`; absent = the module imported and the qualname walk
  failed, or `ModuleNotFoundError` for the handler's own module (an import-time error stays unknown). Every request is
  then `entered` False in the old tree, so the new-route rule can fire. `changed_targets` never lists added functions,
  so this changes Flask/FastAPI results only when a new handler arrives as a target another way (a re-indexed session,
  `ci.run`'s head index with a caller or hook edit).
- **Static check (D9):** an entry removed from a literal `urlpatterns` gives `Break("http", "route:django <METHOD> <path>",
  ...)` per method of its index rows (per row for an include()), filed under the URLconf; without rows one `GET` break
  with an include-prefix caveat; a vanished URL name is a context note.
- **Warm baseline server (D13):** walks the URLconf tree and loads the middleware chain once; URLconf modules go into
  `STATE["warm"]`; ping gains `django_env`. A warm child does not re-import the URLconf.
- Measured (fixture, CBV `get` edit, 6 requests, median of 5 whole `diff.run`): cold 0.234 s (3.12 / 6.1.3), 0.222 s
  (3.10 / 5.2.19); warm first 0.244 / 0.241 s; warm later 0.061 / 0.047 s; one baseline worker 0.19 s cold, 0.018 s warm
  child. A same-shape Flask check is 0.178 s cold.
- Limits: most database views stay untested until a test-database mode exists; with `DATABASES = {}` even SQL-text-only
  code (`str(qs.query)`) is blocked (on sqlite it runs); `Base.get` edited while a subclass overrides `get` and calls
  `super()` targets no subclass route; an `app:` naming a Django handler without `django_settings` gives an empty
  framework table, not a fallback; the URLconf-cap report text says "routes of edited handlers" for a urls.py edit.
  Unverified: Django 4.2 and 6.0, backends other than sqlite and dummy, GuardBlocked through
  asgiref, streaming bodies, PUT/PATCH form encoding, Linux bubblewrap, `ci.run` end to end on Django, a Stop run with
  skipped routes. D16 real-project check (wagtail/bakerydemo, Django 6.0): `docs/validation/2026-11-d16-bakerydemo.md`;
  it found that a root urls.py with `urlpatterns +=` gives no removed-route break and targets the first 6 rows of the
  file (unrelated, reported verified), and that a route whose handler is outside the project reads "the handler the
  handler". Both fixed: see "Fix after 7.5 (URLconf reading)".
- **Fix after 7.5 (name lookups, 2026-11-29):** the first CI run timed out test 29 on every macOS job: Django's SMTP
  backend calls `socket.getfqdn()` before connecting, and the worker did not block `gethostbyaddr`, so a real reverse
  lookup ran (slow on GitHub's macOS runners; C code the per-call alarm cannot cut). `install_blocks` now answers
  questions about this machine locally ("", "localhost", "localhost.localdomain", `gethostname()`, loopback literals,
  "0.0.0.0", "::"): `getfqdn` -> "localhost", `gethostbyname(_ex)` -> 127.0.0.1, `gethostbyaddr`/`getnameinfo` of
  loopback -> fixed tuples; IP literals answer themselves; `NI_NUMERICHOST` is formatted, never looked up; every other
  name or address is refused as network. The audit hook refuses every `socket.gethostbyname`, `gethostbyaddr` and
  `getnameinfo` event for names, so no lookup reaches the resolver. Django mail through locmem is compared (test 18d);
  SMTP to a real host stays "needs the network". Limits: `getaddrinfo("localhost")` is still refused (IP literals only);
  `getfqdn()` reads "localhost" in every tree; `gethostbyname("::1")` returns "::1" where the real call raises; a
  `from socket import gethostbyaddr` taken before the blocks gets loopback refused; `_socket.getnameinfo` with
  `NI_NUMERICHOST` is refused (the audit event has no flags); C extensions that resolve or connect themselves (pycares,
  pycurl, grpc) bypass both Python layers and are stopped only by the OS sandbox.
- **Fix after 7.5 (URLconf reading, 2026-11-29; plan `docs/research/2026-11-sprint7-5-fix-urlconf-plan.md`, plan
  review REVISE x4 then folded in by user choice, build review PASS round 2; user decisions: (a) for D1-D13):**
  - `django_urls._pattern_parts` reads `urlpatterns = [...]` plus `+=`, `.extend`, `.append`, `.insert`,
    `urlpatterns = urlpatterns + X` / `X + urlpatterns`, at module level and inside `if`/`try` at any depth (D1); a
    `def`/`class` binding its own `urlpatterns` is ignored; anything else (loops, `with`, `match`, other writes) is
    unreadable. A non-literal addition is an opaque part: the list is "partial" and visible entries still pair and
    break (D3). `readability()`: literal, partial, unreadable, none, syntax (a parse error gives nothing).
  - `Entry.condition` is part of identity (D2): moving an entry under a condition is a change with an "only when ..."
    note; loosening a condition to none is no change. `Entry.debug_only` = a positive `settings.DEBUG`/`DEBUG` test (or
    an `and` holding one), or a Django `static()`/`staticfiles_urlpatterns()` call. Route runs have DEBUG off, so those
    rows always answer 404: they are not targeted (D12, skipped with a reason); their removal still breaks.
  - `claim_rows` (shared by engine and checks, D6, no index change) decides which index rows an entry serves: own rows
    by route and display path (a ported `regex_display` for `re_path`), include by file (absolute import aliases
    resolved; relative ones left to prefix rules), longest non-empty prefix, then the one empty-route include takes the
    leftover rows of other files. The row set is all rows for the root URLconf, own rows plus rows under the prefix
    for others.
  - Targets: removed pairs, then changed pairs; a changed opaque part targets the unclaimed rows (D4); a truly
    non-literal list targets the file's rows (D5); both project-handler first, at most 6. D4/D5 routes carry
    `Target.route_basis` and can never read verified (`URLCONF_BASIS_REASON`, untested). An edit that removes the
    `urlpatterns` binding counts as an empty list (D13): every route removed, project-handler targets first, one
    `django-urlconf-removed` note. An unreadable list in a URLconf the index knows gives a `django-urlconf-unread`
    note (D10). `_django_breaks` fails open.
  - Wording (D8): a route handler outside the project is named from the index row, "the handler `X` (outside the
    project)", else plain "the handler"; "the handler the handler" is gone.
  - Warm server (D11): with warm workers on, the baseline server imported the URLconf with the project's DEBUG while
    cold new-tree runs import it under DEBUG off, so DEBUG-only routes read DIFFERENT (200 against 404) on any view
    edit. `lg_worker.urlconf_reads_debug` scans the root URLconf and the project URLconfs it includes (ast, realpaths,
    200 files, depth 30); when one mentions DEBUG or `static()`, or cannot be read, the baseline server neither walks
    the URLconf nor pre-imports Django route spec modules, so each child imports it once, cold, as cold runs do. No
    URLconf code ever runs twice (a reload broke `register_converter` and `admin.site.register` in urls.py).
  - Real project (D16 rerun): renaming `search/` now targets only `GET /search/` and files `route:django GET /search/`;
    removing `sitemap.xml` targets only `GET /sitemap.xml` and breaks.
  - Limits: no URLconf/view warmth for DEBUG-dependent URLconfs; DEBUG reached only through a third-party URLconf or
    helper module is still warmed and can mismatch; view edits (`route_targets`) still target DEBUG-only rows (untested,
    404, using route slots); step 3's longest prefix lets a plain `path()` entry claim rows from an opaque part under
    its path (they can then pass verified on a rename); an after-text that imports `urlpatterns` (`from .base import
    urlpatterns`, star import) reads as "binding removed" (waivable breaks for every route); a whole deleted urls.py
    file; a removed catch-all include gives one break per row (D9).
  - Tests: `tests/test_django_routes.py` 78 (`test_uc01`-`test_uc27*`, `test_26_added_pattern_and_dynamic_urlpatterns`
    rewritten).
- Tests: `tests/test_django_routes.py` (51 at 7.5, real Django on both versions); `tests/test_worker.py::test_name_lookups_blocked`;
  `tests/test_route_rename.py` inserts name their columns.

## Sprint 7.5b (on main, 2026-11-30), Django REST framework in route diffing

Plan: docs/research/2026-11-sprint7-5b-plan.md (plan review REVISE x3, PASS round 4; user decisions D1-D14 and D9b as
recommended). Build review REVISE round 1 (two routers included in one URLconf: removing one's registration broke the
other's routes; renaming a router variable read as a removed include; the per-class cap let an already-targeted route
lose the class-attribute basis), PASS round 2. DRF 3.18.3 was read in source for the plan and then run.
- **D1:** `djangorestframework==3.18.3` in `requirements-dev.txt` (CI installs it; needs Python >= 3.10, Django >= 5.2).
  The worker never imports `rest_framework`; DRF objects are read by duck typing from `sys.modules`.
- **Indexing (`lg_worker.django_routes`, `ROUTES_VERSION` "7.5b", new columns `drf` JSON and `list_include`):**
  ViewSet callbacks (`cls`, `actions`, `initkwargs`, no `view_class`) give one row per action method (`method_source`
  "viewset"); `@api_view` rows point at the project function read from the closure (`view_class` = its qualname,
  `view_mro` empty, methods sorted); APIView/generic views stay on the CBV path, tagged, with the action from the
  handler's `co_names` (D5); format-suffix copies are skipped and counted (D3, meta `drf_suffix_rows`); `drf.refs` are
  the project classes a view names (serializer, permission classes through `&`/`|`/`~` holders to depth 4,
  `ListSerializer.child`, nested serializer fields to depth 2; D7). `list_include` records the enclosing list include
  (route and per-file ordinal, reset at module includes; D11). Meta `drf_version`, `drf_unread` ("N DRF-style routes
  could not be read", D13). `routed()` treats a ViewSet's actions, HEAD and OPTIONS as routed.
- **Targets (`engine`):** an edited action targets its own rows; hooks are narrowed by the mixin table (D6:
  `perform_create` -> create, `perform_update` -> update and partial_update, ...), order non-detail body routes first
  within the 4-route cap; edits to referenced serializer or policy classes reach the views that name them.
  **Class-attribute edits (D9b, `class_attr_targets`):** a class's attribute text (non-def statements, nested classes
  such as `Meta` included, docstrings only where `DOC_READERS` applies, plus class statements reading a module constant
  the edit changed, same file only) targets the routes of views whose MRO or refs hold the class (plain Django CBVs
  too), with `route_basis` "class attribute": never verified (`CLASS_ATTR_REASON`; `_basis_verdict` picks text by basis;
  `_deleted_verdict` defers to it). Merged into every route target the edit already has, without using a cap slot
  (`taken`), so a method edit plus an attribute edit is never verified. Per-class cap 4 goes to `skipped`.
- **Requests (D8):** Django `Client`, no `Accept` header (DRF picks JSON), no invented body (a bodyless POST already gives
  `request.data == {}`), `format="json"` test literals sent as JSON. Throttling (D9): the throttle timer is patched to the
  frozen clock defensively (cold workers already bind it after `install_determinism`), caches are not cleared, so a
  throttled view answers the same sequence in every run and an `allow_request` edit can still show.
- **Static checks (`runner/drf_routers.py`, ast only; `checks._drf_breaks`, fails open; D10, D12):** a removed
  `router.register`, a `trailing_slash` change, `DefaultRouter` -> `SimpleRouter`, and `@action` edits (a dropped method,
  `url_path`/`detail`/name change, decorator removed) give `route:django METHOD path` breaks. Registrations pair by
  (router, prefix); routers made in the file or imported (a receiver counts as a router when made in the file or its last
  dotted name contains "router"); `follow_renames` maps a renamed router variable (same constructor call) back to the
  old one. Rows are claimed only within a router's reach and by ownership (`_owner_of`: the include entry whose
  `X.urls` is this router, ordinal for literal lists, else route); anything unclear gives targets plus a
  `drf-router-ambiguous` note, never a break; an unresolvable receiver gives `drf-router-unread`. `claim_rows` step 0
  claims list-include rows first and lets unmatched rows fall through to the 7.5 steps; `removed_routes` compares the
  include reference only when two list includes share a route and condition (else a reference change is a change, not a
  removal); `django-urlconf-ambiguous` note.
- Observed with DRF 3.18.3 (tests pin it): a bodyless POST or `{"name": "x"}` gives 400 with no query; a full body is
  untested "needs a database"; `UniqueValidator` queries in the field loop; with the default authenticators an anonymous
  denial carries DRF's NotAuthenticated text, so edits to a permission's `message`/`code` read untested (visible only on
  a view with no authenticators); a throttled view gives 200, 200, 429, 429 in every run, warm and cold.
- Measured (fixture, median of 5): index 0.37 s (3.12) / 0.39 s (3.10); a cold `diff.run` of an action edit 0.52 s.
- Limits: on a database-backed DRF project most route results stay untested "needs a database" (the D2 block); editing
  `REST_FRAMEWORK` settings or a constant imported from another module gives no route target; `get_serializer_class()`
  and `get_permissions()` overrides are not followed; a router imported under a name without "router" gets no static
  check and no note; two vanished routers made by the same call read as removals; a URLconf that also uses another
  `.urls` (e.g. `admin.site.urls`) makes rows under a hidden include ambiguous (note only); a new list-level `@action`
  reads "different", not "new in this edit" (the old detail route answers its path with 404); `@x.mapping.post`
  removals are left to the behavioural run; `ScopedRateThrottle` reads its rate per request (a class `rate` is ignored).
  Real project (D14, tacticalrmm, Django 4.2.30, DRF 3.15.2; `docs/validation/2026-12-03-drf-tacticalrmm.md`): router
  and path deletion breaks right, no false alarm, 0 of 15 behaviour edits detected; open findings F1 (a `LOGGING`
  FileHandler in the tree is refused at `django.setup()`, so the index is empty) and F2 (Celery's `DjangoFixup` puts the
  throwaway cwd on `sys.path`: every function target is wrong-tree), both fixed (see "Fixes F1 and F2" below; rerun: index
  as shipped, the 34 wrong-tree results run, 3 of 15 raise edits differ on weak inputs, still no false alarm). Unverified: `ci.run` end to end with DRF, Django 6.0, Linux bubblewrap,
  the ambiguous path through an opaque list holding several routers' `.urls` (logic and a probe only).
- Tests: `tests/test_drf_routes.py` (43; skipped without DRF in the target interpreter), `tests/test_django_routes.py`
  (79, test 7d rewritten).
- **Fixes F1 and F2 (2026-12-03; plan `docs/research/2026-12-03-f1-f2-django-setup-plan.md`, user decisions D1-D4 (a),
  run directly):** F1 `lg_worker._cache_like` also redirects log-like setup writes (name ending `.log`/`.log.<n>`, or a
  folder part `log`/`logs`), so a `LOGGING` FileHandler in the tree no longer stops `django.setup()`; writes during a
  call stay refused. F1b: a failed introspection stores meta `routes_introspect_error` (the `LGROUTESERR` line, else the
  last stderr line, a timeout or an OS error) and a "route introspection failed (...); routes come from decorators
  only" note, printed by `/legacyguard:index` and said once at SessionStart. F2: `lg_worker.use_cwd` calls `map_folder`,
  which replaces `PathFinder` in `sys.meta_path` with `_TreeFinder` (a subclass, so `importlib.metadata` works): a
  module found inside the throwaway folder (code put `os.getcwd()`, `''` or `.` on `sys.path`, as Celery's DjangoFixup
  does) is looked up again with folder entries mapped to the tree (`cwd_root` -> root with a sub-folder); `sys.path` is
  left alone; nothing mapped when the cwd is the tree. A module only in the folder stays `wrong_tree`, and the reason
  now names the cause (F2b). Affected-tests pytest launcher unchanged (D3). Tests `tests/test_django_setup_fixes.py`
  (23). Limits: the log rule also redirects writes to any `log`/`logs` folder outside the project at setup (never a real
  write); a project building a different layout in its cwd at import is not mapped; the SessionStart note has no test of
  its own (the index note does); Linux bubblewrap not run.

## Sprint 7.7 (on main, 2026-11-30), `/legacyguard:characterize`

Plan: docs/research/2026-11-sprint7-7-plan.md (plan review REVISE x4, round 4's two non-blocking items folded in by user
choice; user decisions D1-D12 as recommended). Build review REVISE round 1 (C-level clock reads not counted; a
`::qualname` merge reported "they pass" with failing kept tests; pin's D9 changes untested), PASS round 2.
- **What:** `/legacyguard:characterize <file[::qualname]> [force]` (developer only, `disable-model-invocation`, D1)
  writes `tests/legacyguard/test_characterize_<path parts joined by __>.py`: plain pytest pinning current behaviour, not
  correct behaviour (the header says so). `scripts/lg_more.py::cmd_characterize` -> `guardlib/characterize.py`; literals,
  `_kinds` and the shared header live in `guardlib/pytestgen.py`, which pin now uses too (D9: pin's output pinned by a
  golden test first; pin now refuses methods with a pointer to characterize, writes a top-level NaN as `math.isnan`, and
  uses the shared header).
- **Inputs:** the diff's own pipeline (`diff.function_spec`, extracted with no behaviour change), at most 60 inputs per
  function; no carving and no second pass (D7); plain functions and methods; dunders skipped (D6); placeholder/bypass
  `self` skipped and the last-resort search not run (D5); `self` rebuilt only from a literal recipe (repo constructor
  call, type hints, no-argument), reported per input by the worker (`self_recipes`).
- **Three cold runs** (`diff._run_worker(..., overrides=)`, never warm; `overrides=None` is unchanged): A frozen clock and
  seeds; B and C real clock and random, fresh `PYTHONHASHSEED`s (printed, injectable for tests, D8) and separate working
  folders. Only inputs whose outcome (return, raise type and message, state effects) agrees in all three are kept.
  Run A also reports per-input randomness draws (random/numpy/uuid/Django secrets state before and after) and clock
  reads during the call (Python entry points, plus a `sys.setprofile` hook on C calls and counting wrappers on
  `time.localtime/gmtime/ctime/asctime/strftime` with no time argument; logging frames and asyncio's own
  `BaseEventLoop.time` from `_run_once` excluded). A draw or clock read with a low-entropy outcome (any raise, bool, None,
  int in [-16, 16], str of at most 2 characters, container of at most 4 items) drops the input. All of this is active
  only in characterize run A (`CHAR["on"] and DET["on"]`); normal worker runs are untouched.
- **Dropped with a reason:** io, blocked, timeouts, raises before the function body ran (binding errors; targets with no
  code object keep returns only), OSError with errno EPERM/EACCES/EROFS (possible sandbox refusals), values with no
  literal (pickles, fakes, pid tokens, `0x...` addresses, nested NaN, absolute paths of this machine in both spellings,
  `repr` of non-project classes), objects with an attribute that has no literal (D3: project classes asserted one level
  by `module:qualname` plus attributes, third-party objects skipped).
- **Assertions:** `assert result == expected` plus `assert _kinds(result) == ...` on exact types (D4 (c)); raises as
  `type(e) is X` and `str(e) == msg` (`startswith` for a 500-character cut); state effects on arguments and `self`.
- **Selection:** one case per outcome class, then a greedy cover over a whole-function mutant kill matrix (16 mutants,
  `indexes` keep each candidate's `self`), at most 10 cases per function. The greedy cover across inputs is our
  adaptation of Fraser & Zeller 2010 (they minimise assertions).
- **Verification and safety:** the file is written as `_lgcandidate_<name>` beside the final one, run under the OS
  sandbox with no `PYTHONPATH` (the header must make the import work: entries added only if absent, project root
  appended, then the imported module must be exactly the characterized file, else ImportError; R4-1), per-case junit,
  `-p no:xdist`; a case is kept only when junit says passed; up to 3 rounds; then `os.replace`. A lock
  (`.legacyguard/characterize.lock`), a header digest plus `target=` check decide overwrites (`force` overrides hand
  edits, never a `target=` collision, D2); `.legacyguard/characterize.json` records the digest of each written file, and
  `checks.run_checks` skips the test-weakening checks only when the file's sha matches that record (a forged header is
  checked). A `::qualname` merge keeps other functions' blocks and imports; if kept cases fail now it refuses (names
  them) unless `force`, and then the headline says how many fail. No session ledger record (D11). pytest missing in the
  target interpreter: refused (D10). Django projects without pytest-django: refused with a reason.
- **Budget:** a 90 s internal deadline (the skill's `!` command is killed at 2 minutes), split inputs/runs/matrix/
  pytest; at most 8 functions (time-driven), 1.5 s per call and per `self`/argument build ("building self timed out");
  a planted-bug run that fails or times out is reported, cases then chosen by outcome class only. Fails open: any error
  deletes the candidate and leaves the final file untouched.
- Measured (this Mac): small fixture 1.1 to 1.4 s whole command; a class with a 1 s `__init__` and a hanging one 13.5 s.
- Limits: inputs come only from the diff pipeline, so a boundary like `total < 100` gets no input 100 (condition guard
  values come from edits only; follow-up); clock reads on other threads and inside C extensions are not counted; a real
  time-tuple function bound before the wrappers counts even with an argument (loses a case); the profile hook slows
  run A, so a call-heavy function can time out there only (loses a case); hash-order and private-RNG nondeterminism
  of small results can still agree by chance (stated in the file header); CI and fresh clones have no
  `characterize.json`, so a regeneration that drops a test reads "test deleted" there; `a_/b.py` and `a/_b.py` share a
  name (refused by the `target=` check); a project with `python_files = *.py` may collect a stale `_lgcandidate_*` until
  the next run; Claude can still run `lg.py` through Bash. Unverified: Linux bubblewrap, slow-import projects (the 90 s margin), characterize itself run under a
  project's `--import-mode=importlib`, pytest-django projects (the real `!` skill invocation was checked on arrow, D3).
- **Fix after 7.7 (CI, cause label):** when runs B and C read the identical `time.time()` (two processes started
  together; seen once in CI), the cause is named from A against B, and A's frozen reading lay outside A's real clock
  window, so the reason read "unclassified values". Run A's env now also carries `frozen_time`/`frozen_monotonic`
  windows (frozen start to the highest frozen reading, `_FROZEN_HIGH`), read only by `noise.causes`; nothing compared
  changes, and the env is unchanged outside characterize run A. Limit: a coarse clock value (`date.today().year`, an
  hour) almost always agrees in B and C, goes A-vs-B and still reads "unclassified values" (dropped correctly; only
  the reason is vague).
- Tests: `tests/test_characterize.py` (62), `tests/test_pin.py` (8).
- **Fixes after the arrow check (2026-12-03; plan `docs/research/2026-12-sprint7-7-fixes-plan.md`, plan review REVISE
  round 1, PASS round 2; user decisions D1-D10 (a); build review PASS round 1):**
  - F1: `characterize._functions` returns `(keep, skipped, notes)`: bare decorators whose last dotted part is
    `overload` are stubs and are dropped ("N `@overload` stubs skipped"; a file with only stubs for a name: "only
    `@overload` stubs"); `<name>.setter`/`.deleter`/`.getter` definitions are dropped so the `@property` getter (what the
    worker resolves) is characterized; any other repeated qualname keeps the last definition with a note. Keys are
    unique (a guard refuses otherwise) and the block order has no repeats; D8: exact duplicate blocks left in an older
    file are collapsed on the next `::qualname` merge, with a note.
  - F2: the run phase gets `clock.left() - MARGIN_S - (SHARE_MATRIX_S + SHARE_PYTEST_S + 4*prep)` (`SHARE_RUNS_S`
    removed), so 8 functions fit when everything before the runs took under about 6-7 s; `run_count` is a pure helper;
    the count cap is checked before the inputs deadline and reads "not run in this call (at most 8 functions per run)";
    "(time)" and "Time budget hit" only when a clock limited the run. F3 (D7): a whole-file run names the earlier
    blocks it removed.
  - F5/F6: `affected_tests.pytest_available` probes three words (pytest, xdist, pytest-cov); `cov_flag` adds `--no-cov`
    only when pytest-cov is installed and loaded (not with `PYTEST_DISABLE_PLUGIN_AUTOLOAD`, `--disable-plugin-autoload`
    or `no:cov`/`no:pytest_cov` in `ini_addopts` (pytest.ini, .pytest.ini, pyproject.toml, tox.ini, setup.cfg) or
    `PYTEST_ADDOPTS`, unless `-p pytest_cov`); `run_with_cov_retry` retries once without it on exit 4 with
    "unrecognized arguments: --no-cov", within the same timeout. Used by the coverage map, `affected_tests.run` and
    `run_cases` (D6). The coverage map also passes its own `--junitxml` into its temp folder, and compares the tree
    before and after (`git status -z` plus `hash-object` fingerprints of already-dirty paths; `.legacyguard/` excluded;
    untracked folders over 200 files by presence; fails open), and `/legacyguard:index` names files the suite changed.
    D10: a run with harvest data but 0 pairs gets its own status text instead of "ok".
  - F7: `lg_worker._compile_variant` rebinds a bound method (`types.MethodType(new, fn.__self__)`), so classmethods get
    planted bugs in characterize and in the diff's confidence score.
  - `requirements-dev.txt` adds `pytest-cov==7.1.0` (D5): it brings coverage >= 7.10.6, so the guard's `coverage>=7.4`
    floor is no longer tested in dev or CI, and pytest-cov loads in the suite's own target subprocesses.
  - Re-check on arrow in fresh clones (D9; the project the findings came from, not independent evidence): `api.get`
    has no "did not run" and its counts agree; the parser file has no duplicate test names; classmethods are scored
    (9/16, 3/7, 0/16); whole-file runs reach 8 functions with no false "(time)"; `/legacyguard:index` maps 3196 pairs
    (was 0) and leaves every tracked file and the git status unchanged. Outputs in
    `/private/tmp/claude-501/lg-validation/realcheck-7-7-fix/`.
  - Follow-ups done (2026-12-03, `tests/test_cov_followups.py`): `ini_addopts` reads pytest 9's `pytest.toml` and
    `.pytest.toml` first (their `[pytest]` table; such a file is the config even when empty); the `cov_flag` probe gets
    `probe_budget(timeout, began)` = at most 20 s and never more than the caller's limit has left (none left: no probe,
    no flag); `coverage_map.tree_state` fails open on any error and decodes the top path with `os.fsdecode`.
  - Limits: `--no-cov` verified on pytest-cov 7.1.0 only; a probe now cut short by a small limit gives no `--no-cov`
    (the project's pytest-cov then runs); the tree check is not run on non-git projects; an `@x.getter` redefinition
    replaces the runtime getter while the `@property` body is kept (planted bugs then turn off); in the diff pipeline the
    last definition of a qualname still wins (a getter edit followed by a setter is not seen; pre-existing); Linux
    bubblewrap not run. Tests: f1a-f1h, f2a-f2d, f3a, f7a, f7c in `tests/test_characterize.py`; f7b, f7d in
    `tests/test_mutants.py`; f5a-f5d, f6a, f6b, f6d and `test_f5d_cov_flag_rules` in the new `tests/test_coverage_map.py`
    (skips without pytest-cov); f6c in `tests/test_affected_tests.py`.
- **Real-project check (arrow 1.4.0, 2026-12-02, day 1; plan `docs/research/2026-12-sprint7-7-realcheck-plan.md`,
  plan review PASS round 3, results review PASS round 2; write-up `docs/validation/2026-12-sprint7-7-arrow.md`):** 26
  runs through the skill's command line, longest 4.66 s, no overrun, kill or stray write; every written file passes
  under arrow's config, `--import-mode=importlib` and a non-editable install, and in five seed/time-zone runs (395 case
  runs, 0 failures). Planted bugs: the written tests caught 2 of 8 (arrow's own suite 6 of 8). Hand read: 73 cases, 39
  behaviour, 24 weak, 10 noise. Findings (reported, not fixed): F1 `@overload` stubs share one key, so a merge writes
  same-named duplicate tests and the drop counts disagree; F2 a whole-file run can never reach 8 functions (the run
  share allows 6) and says "(time)" also for the count cap; F3 a whole-file run drops earlier per-method blocks with
  only "not run in this call"; F4 harvested pickled `self` inputs fill the input cap and lower method results; F5
  `/legacyguard:index` with pytest-cov addopts maps 0 tests (no `-p no:cov`); F6 that index run rewrites tracked
  `junit.xml` and writes coverage files in the tree; F7 classmethods lose the planted-bug matrix (the recompiled text
  drops `@classmethod`). Confirmed limits F8-F11 (instant equality hides time zones, no boundary inputs, vague clock
  label, few inputs). D3: the user's real `/legacyguard:characterize` run gave the same output and a byte-identical
  file as the driver's `lg.py --skill` line, and a model-side Skill call was refused (`disable-model-invocation`).
  D4 (2026-12-03, one midnight later): integrity unchanged, S0-S4 395 of 395 passed again; the year boundary and the
  2027-03-14 DST change are still not reached.

## M0 of research plan v1 (on main, 2026-12-03), baseline freeze

Plan: docs/research/2026-12-03-m0-plan.md (run directly, no sprint loop, by the user's choice). Results:
docs/validation/2026-12-03-m0-baseline.md (+ `-results.json`, `-raw.md`). `tools/validate.py` writes `schema_version` 2,
`guard_commit` and an empty per-function `assurance` record (filled by M3); test `tests/test_validate_schema.py`.
Held-out set 2 identical to run 4 (8 of 9 unchecked without fix tests); thefuck-1 and luigi-33 changed as expected;
luigi-20 flips between unchecked and detected from run to run; black-19 carving captures 9 calls, not 14 (unexplained).

## M1 of research plan v1 (on main, 2026-12-03), language adapter seam

Plan: docs/research/2026-12-03-m1-plan.md (run directly). Structure only: no check gives a different result.
- `legacyguard/lang/`: `base.py` (Symbol and Call moved here unchanged; `sha`; `RunnerSpec`, `TestPlan`; the
  `LanguageAdapter` Protocol: `symbols`, `has_errors`, `changed_targets`, `guard_chain`, `insert_probes`, `mutants`,
  `runner`, `affected_tests`), `python.py` (the tree-sitter binding and `extract` moved verbatim; the only module that
  imports `tree_sitter_python`; delegates to `runner.diff.changed_targets`, `runner.feedback.diagnose`,
  `runner.mutants.generate`; `insert_probes` is None because the worker traces lines), `__init__.py` (registry by file
  extension, case-insensitive: `register(adapter, replace=False)` refuses a claimed extension, `unregister`, `get`,
  `for_path`, `names`; Python registered on import).
- `guardlib/symbols.py` is a compatibility module re-exporting the Python adapter's functions, so its ~20 callers are
  unchanged. Routed through the adapter: `symbol_diff.diff(before, after, path=None)` (no path: Python; a path no
  adapter claims: no changes), `engine.targets_for` (changed targets from `lang.for_path(rel)`; none without an
  adapter), and both `feedback.diagnose` calls in `runner/diff.py` (`_adapter(t.file).guard_chain`).
- Not moved: checks, indexer, characterize, intent, ci still call `guardlib.symbols` (Python); `is_guarded_source` is
  still `.py` only; the runner protocol (§5.2) and the TS adapter are M2/M5. `affected_tests` and `runner()` only
  describe today's Python path.
- Tests: `tests/test_lang_adapters.py` (10; a fake line-based `.fake` adapter drives the symbol diff, `targets_for` and
  the unreached explanation); no existing test changed.

## M2 of research plan v1 (on main, 2026-12-03), recipes and generator harnesses (Python)

Plan: docs/research/2026-12-03-m2-plan.md (run directly; the user delegated D1-D6, Claude chose (a) for each; build
notes at its end). The agent supplies a generator; the guard alone decides the verdict.
- **Random source** (`runner/lgrand.py`, stdlib, runs in the target): SplitMix64 (reference values pinned for the M5/M6
  runners), every primitive draw logged as `[kind, bounds, value]`; the log is the recipe. Replay clamps to the bounds
  asked now and continues fresh (or with the simplest values, `tail="low"`, when shrinking). Constant seeding: with
  `SEED_P`=0.2 an int/decimal/string draw takes a constant from the edit or a neighbour, as logged draws.
- **Recipes** (`guardlib/recipes.py`): `seeds(target, n)` stable per target; `shrink(log, holds)` drops halves and single
  entries, lowers values and steps integers toward the low value; 10 s budget, 120 candidates (guesses).
- **Harness contract:** a Python file with `TARGET = "file.py::qualname"`, `generate(rng)` returning a dict of keyword
  arguments or `{"args", "kwargs", "self"}`, optional `examples()` (run first) and `call(target, record)`.
- **Validation on OLD only** (`guardlib/harness.py::validate`): parses, TARGET matches, `generate` exists; one worker run
  on the baseline with seeds 0-4 twice (draws and arguments must match) and 50 seeded samples (at least 70% must get
  past the harness's own code); the report names which changed statements the samples reached, the guard chains of the
  rest and the values the guard's parameters took (D4). At most `max_submissions`=3 per target per edit (keyed by the
  new code's hash). Valid harnesses are stored in `.legacyguard/harnesses/py/<key>.py` + `.json`, tied to the OLD
  code's hash; a changed baseline function drops them. Never used for routes or callers.
- **Worker:** an item with `harness` builds its record from the harness module (cached per run) and the recipe (seed,
  log or example index); a harness failure is `setup_failed` with `harness_error`, never a difference. Outcomes carry
  the drawn `recipe` and canonical `args_canon`.
- **Check (`runner/diff.py`):** stored harness items are appended to every edited function's inputs (and give it inputs
  where none could be built). A difference shows `fee(**{...}) [harness, seed N]` and carries the recipe; the first
  harness difference of each different function is shrunk (`shrink_harness_differences`, one OLD-A/OLD-B/NEW round per
  candidate, shared 10 s budget) and goes first, "shrunk from K draws" (plus "(time ran out first)" when not minimal).
- **Asking (D2, `harness.requests_for`, `post_edit`):** once per target per edit, a target untested for "no inputs could
  be built" or unreached changed statements (not a decorator-only edit), with no valid harness and submissions left, is named; config
  `harness: {enabled, request: wake|note|off, author: session|fresh, samples, max_submissions}`. `wake` exits 2, `note`
  is context only; `author: fresh` changes only the text (asks for a subagent that sees the old code and the changed
  lines). MCP tools `harness_request(target)` and `submit_harness(target, code)`.
- Not in M2: fakes for database/HTTP in harnesses (D6), running the check inside `submit_harness` (D5), CI use of
  committed harnesses (stored ones are used; none are committed yet), any real model writing a harness.
- Tests: `tests/test_recipes.py` (11), `tests/test_harness.py` (18: no-inputs fixture DIFFERENT and noop VERIFIED,
  "reached 0 of 1" fixture reached, six validation refusals, fourth submission refused, shrink to `Book([1001])`
  through the real worker, reuse and hash invalidation, the request once per edit, off/verified/capped, fresh text,
  MCP tools).

## M3 of research plan v1 (on main, 2026-12-04), assurance signals and verdicts

Plan: docs/research/2026-12-04-m3-plan.md (run directly; user decisions D2-D6 (a), D1 delegated, Claude chose (a)).
- **`guardlib/assurance.py`** (pure): a compared generator sample's **species** is (OLD signature, NEW signature), a
  signature being the changed-statement lines it ran in that tree × outcome kind (`raise:<type>` apart) × a value-free
  **shape** of the result (tags to depth 2, lengths bucketed 0/1/2-3/4-7/8+, numbers zero/pos/neg/nan/inf). n, f1, f2;
  `good_turing` Û = f1/n; `chao_jost` only when f2 > 0 (the f2 = 0 variant is never used); `rule_of_three` 3/n and
  `exact_p95`; `strength` (G required; strong: M ≥ 0.75, Û ≤ 0.05, n ≥ 60; moderate: M ≥ 0.5 or Û ≤ 0.10; else weak;
  all *(guess)*); `verdict` (verified(strength), different/intended, slowdown, broken, unreached for a reach reason,
  untestable otherwise); `should_stop`; `record`; `text`.
- **Samples (D1):** only seeded harness recipes count (not `examples()`, tests, literals, grids or Hypothesis). Without a
  harness Û is None and strength comes from M alone, never strong (D4).
- **Check (`runner/diff.py`):** `topup_harness` (D3) runs one round of `TOPUP_SAMPLES`=60 more seeds for a verified
  edited function with a harness whose stopping rule does not hold, within the check's and the function's time, and
  compares the joined inputs again (a top-up sample can find a difference); `set_verdicts` fills `Result.assurance`,
  `strength`, `verdict` (and `topup_tried`). Statuses are unchanged (D2). Harness `samples` default is now 60.
- **Shown (D5):** pass note ("Strength moderate: 60 generator samples, 2 behaviours, 0 seen once (...)"; always says the
  signals are relative to the generator), ledger evidence plus `strength`/`verdict`/`assurance` on the verified
  finding (so the Stop report and session map show it; map nodes read "verified (moderate)"), CI comment,
  `tools/validate.py` per-function `assurance` (with `verdict`, `strength`).
- **Fix (2026-12-04, M4 safeguard 6):** the top-up test's one-off false DIFFERENT (a18cc3e macOS 3.10; again on
  914b267 Ubuntu 3.12 and macOS 3.13) was a pid collision: a harness-drawn int (2974) equal to a pid was masked as
  `<parent pid>` on one side only, because `lg_codec.input_numbers` reads `item["args"]` and harness items build their
  arguments in the worker. `_call_once` now adds `lg_codec.value_numbers` of the built arguments and `self` (ints by
  absolute value, digit runs in text, containers, instance `__dict__` via `object.__getattribute__`; no project code
  runs) for harness items.
  **Derived values (fixed 2026-12-16, CI flake on 7fed435, `2 * x` equal to a pid):** each run reports the ids it masks
  (`env["masked"]`) and `lg_codec.same_run` lets a plain `<pid>` on one side equal the number on the other only when it
  was that run's id (one side anchored at a time). `diff._excusable`: when the two old runs agree, each on its own id, the
  value is a real pid and only ids they share count (neighbouring ids would hide `getpid()` -> `getpid() + 1`). Limits: sets and dicts whose order the label changes, worker-side `_same`.
  Tests: `test_nondeterminism.py::test_harness_drawn_number_equal_to_a_pid_is_input_anchored` (fails without the fix),
  `test_value_numbers_reads_built_values`.
- **Fix (2026-12-08, found in M4's Claude-author column on ansible-5; held-out numbers not re-run):** a function whose
  own inputs already filled `max_inputs` (500) lost every harness input: they were appended last and carving's merge
  (`diff._merge_carved`) and `inputs.with_carved_edit_items` cut the list back to the limit from the end, so a valid
  stored harness never ran. Harness inputs are now never cut: the other inputs make room for them when they are added,
  and both trims set them aside (`inputs.split_harness`) and put them back last. Tests:
  `test_harness.py::test_harness_inputs_are_not_cut_at_the_input_limit` (fails without the fix),
  `test_merge_and_edit_items_keep_harness_inputs_last`.
- Limits: callers and routes get no species; the thresholds are guesses until tuned on the tuning split; species
  ignore values on purpose, so a generator that only varies values inside one shape gives Û near 0.
- Tests: `tests/test_assurance.py` (11: hand-computed estimators incl. f1 = 1, f2 = 0 → 1/n, thresholds, no verified
  without G, shape, species, Hypothesis properties, end to end with and without a harness, unreached, the top-up rule);
  `tests/test_validate_schema.py` now checks the filled record.

## M4b of research plan v1 (on main, 2026-12-12), iterating on Python after the failed M4 gate

Plan: docs/research/2026-12-12-m4b-plan.md (user decisions D1 (c), D2-D5 (a)). Held-out set 3 (the gate set, 8 BugsInPy
bugs, frozen before any M4b code): docs/validation/holdout-set-3.md, `tools/validation/holdout3.yaml`, set `holdout3`
in `tools/validate.py`; gate at most 4 of 8 unchecked. Never tune on sets 2 or 3.
- **A3 harness-built self:** a receiver the harness returns under "self" is the harness's input, not the tool's
  placeholder: the worker marks the outcome `harness_self`, and `compare_one` counts an input as on a placeholder only
  when neither tree's outcome has it. The request template asks for a receiver built through the class's constructor.
  Limit: the guard cannot tell a receiver built without `__init__`; the authors are told not to (the scripted one never does).
- **A4 returned callables (D4 a):** for a harness item without `call()`, a callable (not a class) the target returns is
  called once with no arguments inside the timed, traced call (`lg_worker._then`), and its outcome is compared as
  `then` (worker `_same`, `diff._comparable`, shown as "and calling it returns/raises ..."). Harness items only.
- **A2 feedback rounds (D3 a):** `validate.py`'s author loop makes up to `FEEDBACK_ROUNDS`=2 more submissions while the
  last is invalid or leaves changed statements unreached (`scripted2` and `dir:` authors; a `dir:` author's round k
  file is `<key>.r<k>.py`, and a missing one gets its request written as `<key>.r<k>.txt`). `harness.submit` never
  replaces a stored valid harness with one that reached fewer changed statement ranges (`reached_n`).
- **A1 scripted author v2** (`tools/harness_author_v2.py`, `--author scripted2`; M4's `tools/harness_author.py` is
  unchanged): usage trees per parameter from the code before the edit (attributes, methods, keys, loops, calls,
  compared constants, isinstance classes; loop variables and simple assignments followed), values shaped from them at
  run time (namespaces, dicts, lists, functions, str when only str methods are used); project classes and `self` built
  through constructors only: literal calls found in the repository (tests first, `git grep`) or arguments drawn for the
  signature, shaped by the class's `__init__` usage when it is defined in the target's file; a returned nested function
  holding a changed line gets a `call()` with drawn arguments; a feedback round aims 70% of samples at the usage read
  from the unreached statements' guard conditions, and after an invalid report drops constructors.
- Prompt for Claude authors: docs/research/2026-12-12-m4b-claude-author-prompt.md.
- Tuning (tuning split only, four runs): v2 also reads numeric use, string use (added to a str constant), builtin
  `isinstance` classes and a literal default's type; the record is always `{"kwargs", "self"}` (a parameter named `args`
  had been read as the record's key). Tuning split: 21 of 28 checked (M4 scripted 19, Claude 22), 0 type-C alarms.
- **Gate result** (pre-registration docs/research/2026-12-12-m4b-preregistration.md, commit 460dfcd; results
  docs/validation/2026-12-12-m4b.md): held-out set 3, scripted2, without fix tests, **4 of 8 unchecked** in all 3 runs
  (ansible-9, fastapi-5, -6, -7), exactly at the limit; no type-C DIFFERENT (typec-fastapi-07 BROKEN, excluded). Gate
  met. Held-out set 2 (apart): 7 of 9 unchecked. Claude-author column on set 3 (secondary, 30 authors, one at a
  time with the rest locked): 1 of 8 unchecked, fastapi-5 missed (verified on a real bug), 0 type-C DIFFERENT. Mined set
  (D1 b): see "Mined set" below. Not done: review.
- Tests: `tests/test_m4b.py` (13).

## M5 of research plan v1 (on main, 2026-12-13/14), TypeScript/JavaScript runner

Plan: docs/research/2026-12-13-m5-plan.md (user decisions D1-D7 all (a), 2026-12-14; progress in sections 6-7).
- **Grammars (D1):** `tree-sitter-typescript==0.23.2`, `tree-sitter-javascript==0.25.0` in `requirements.txt`;
  `lang/typescript.py` registers typescript/tsx/javascript adapters only when both import.
- **Adapter:** symbols (functions, `const f = () =>`, classes, methods, accessors, class-field functions, `default`),
  targets = top-level functions and class methods whose tokens (comments aside) changed; gates = changed code lines
  (not statements); guard chains; tree-sitter planted bugs.
- **Inputs (`runner/ts_inputs.py`, D6 a):** literal calls in the repo, then an annotation grid (same-file interfaces
  and object aliases built as objects); a method's receiver from literal `new Class(...)` or a constructor grid.
- **Node runner (`runners/node/`, built-ins only):** `lgrand.mjs` (same streams and logs as `lgrand.py`; seeds may be
  decimal strings), `lgcanon.mjs` (JS tags: undefined, bigint, js_date, typed, error, symbol, regexp),
  `loader-hooks.mjs` (`@tree/`; target stripped in place, or transformed by the runner when strip mode refuses it;
  other TS transformed; `source` override for planted bugs), `runner.mjs` (blocks for file writes, network,
  subprocess; frozen Date/performance.now, seeded Math.random/crypto, fake timers driven while a promise settles; V8
  precise coverage per input, mapped through the inline source map for transformed targets; `construct` receivers;
  harness `generate`/`examples`/`call`).
- **Guard side (`runner/node_diff.py`):** `check` (OLD-A/OLD-B/NEW in parallel, sandboxed, process-group kill, fresh
  process after a timeout; noise, blocks, set-up failures left out; different/verified/untested/broken with the line
  gate), `run_targets` (called by `diff.run` for TS/JS targets; fills ordinary `Result`s), `validate_harness`,
  `mutant_score`. Hooks: `engine.is_guarded_source`/`_node_source`, `targets_for` (own targets only for TS/JS);
  `post_edit` skips drift and app spec for non-Python edits. Harnesses: `harness.paths` -> `harnesses/ts/`,
  `validate_node`, TS template.
- **Class parameters and callers (2026-12-14):** a parameter typed with a project class (same file or relative
  import) is built as `new Class(...)` (`{"t": "new"}` input tag, built by the runner under the blocks); unchanged
  callers of an edited top-level function (same file or relative importers, at most 4) run with `gate_file`, so they
  are judged on the edited function's lines; the loader resolves extensionless relative imports.
- **Wider types and callers:** `ts_inputs._pool` builds Map, Set, Date, bigint, aliases and interfaces (bases included),
  from the target's file and its relative imports (`project_types`, at most 20 files); types with methods, function types
  and unknown names need a harness. `ts_inputs.callers` goes 2 hops and follows edited methods (`this.m()`, or `x.m()`
  where the class is imported and either no other scanned class has an `m` or the caller declares `x` as that class).
- **Aliases, own tests, re-checks:** `runner/ts_config.py` reads tsconfig `paths`/`baseUrl` (the loader gets the table in
  its data). `runner/node_tests.py` runs the project's test files that load the edited file (at most 8; failed
  twice = regression). `engine._ts_rechecks` re-runs open TS differences so a revert clears them.
- **Real project (2026-12-16, ufo, a tuning project; `docs/validation/2026-12-16-m5-ufo.md`, `tools/ts_replay.py`):** 54 of 65
  behaviour-changing commits found (3 before the fixes), 7 wrongly verified, no false alarm found. Added: `elide.mjs`
  (imports used only as types dropped, as compilers do); a watchdog thread in `runner.mjs` (an endless loop costs one
  limit; then 1 s per input, at most 5 restarts; `CHECK_S`=60 s for all functions of a check); `erase_types`/`_is_type`
  (type-only edits are no edits); `changed_constants` (readers of a changed module constant are targets, gated on the
  lines that read it); constructors, `URL` and symbol keys compared; inputs aimed at the edit (`edit_strings`,
  `regex_samples`, `named_constants`, `related_rows`, `table_rows`, `edit_values`, `test_strings`), grid up to
  `MAX_GRID`=200. Inputs come from the baseline tree; only the edited lines and their constants from the edit.
- **Readers of a changed constant (`typescript._lines_reading`, `_shadowed`):** a parameter or local of the same name is no read of the module's constant; checked against the
  TypeScript compiler's own resolution (16,390 reads in 1,200 library files, none missed; compiled files hardly show the rare forms: a default value or a computed name outside the reach of a
  `var` or parameter of that name). Not read: a parameter's decorator with the parameter's name. Methods set on a prototype inside a function (a class compiled to ES5) are no targets.
- **Constants across files:** functions that import a changed constant are run too (`ts_inputs.constant_readers`, at most 4,
  `via` "reads the constant X", gated on their own reading lines). Limits: re-exported constants are not followed.
- Limits: JSX/TSX not run; no routes for TS; callers by name, receiver types only from the caller's own text; gates are lines; module state persists across inputs within one process (as in the runner's design); Node >= 22.18 needed
  (older: untested with a reason).
- **Held-out project (2026-12-16, tinycolor, guard e5044d7, pre-registered):** 9 of 20 found, 6 quiet (4 of them renamed or
  removed functions), 5 unchecked; 3 of 39 no-change commits alarmed harmlessly. `docs/validation/2026-12-16-m5-holdout-tinycolor.md`;
  oracle `tools/ts_oracle.py`. Now spent: any change made after reading it needs another project to be measured on.
- **Removed or renamed functions (2026-12-16, after the held-out run):** `ts_inputs.removed_note` names them once per
  session as context (never a wake), with the files still importing the old name. Post-edit only: Stop and CI do not.
- **vitest and jest (2026-12-23, `runner/js_tests.py`; results `docs/validation/2026-12-23-ts-own-tests.md`):** a test file's tool
  comes from its import, else from the nearest folder set up for one (config file, test script, `jest` key, dependencies). Each
  tree gets its own private copy (`scratch.prepare_cwd`, never the session's cached folder, whose fingerprint the links would
  change) with `node_modules` rebuilt as links; a link to a workspace package points into the copy, or the baseline would load
  the edited code. Results come from the JSON report; a report that does not cover the file says nothing (None, not cached).
  Selection (`ts_inputs.loaded_files`) follows re-exports, `require()`, `import()` and bare imports; at one distance, tests
  naming a changed function go first. Limits: jest run on a fixture only; no monorepo run; a workspace package's git-ignored
  build output is missing in the baseline (its tests then fail there and are left out); `.tsx` tests are not picked;
  trees too large to copy are skipped; without an OS sandbox a test could write through the links.
- **Findings that come back (2026-12-23, all languages):** `ledger.add_finding(reopen=True)` opens a resolved or superseded
  finding again when the same code returns (it wakes, and Stop may block on it again). Tests an edit of this file broke
  (`engine.open_regressions`) run after every later edit of it, also with no target left, so undoing clears them; the same
  failure on the same target code is said once (`code` on the finding). `config.spell_words`: bare `off`/`on` for
  `os_sandbox`, `cwd_mode`, `harness.request`. Tests: `tests/test_reopened_findings.py`, `tests/test_config_words.py`.
- **Live replay for TS/JS (2026-12-23, `runner/js_live.py` + `runners/node/live-recorder.js`; results
  `docs/validation/2026-12-23-ts-live-replay.md`):** runs last in `node_diff.run_targets`, for edited functions that are untested or
  verified. Each of OLD-A, OLD-B, NEW gets its own copy in which the edited file is rewritten (tree-sitter): the body of the edited
  function and of the functions nested in it is wrapped, a probe marks each changed line, the recorder is appended. The project's test
  files (`node_tests.select`, at most 4) run there; calls pair by test file, test name, digest of arguments and `this`, occurrence.
  - A nested function counts by its own outcome only when called after the edited one ended (a returned validator, a stored callback).
    A returned function is no evidence, here and in the ordinary check (`node_diff.OPAQUE_REASON`; it used to pass as verified).
  - An edit that makes a returned function read a parameter that was undefined in every recorded call is untested, naming it.
  - Plain-data calls are made again with one value changed (source `live-varied`, plain functions only). A pass from live calls
    gets planted bugs on those variations only; without variations it is weak. NEW running out of time where OLD ended gives no pass.
  - Limits: the object a method is called on is part of the digest, so an edit that also changes how it is built unpairs its calls;
    generators, derived constructors and a `var` named like a parameter are not recorded; type checks are off in the recorded copy
    only; needs `process.getBuiltinModule` (Node 22.3). Config `behavioral_diff.live` as for Python (`enabled`, `timeout_s`).
- **Inputs and loading (2026-12-23):** `unknown`, `any` and type parameters get one value of every kind, function types get stand-in
  callbacks (`{"t": "js_fn"}`), `symbol` a symbol. The loader finds package files imported without their ending; a file only a
  compiler or bundler can load is untested, not BROKEN.
- **Third held-out project (2026-12-24, express-validator, guard a414d86, pre-registered; `docs/validation/2026-12-24-m5-holdout3-express-validator.md`):**
  33 of 57 found (13 without live replay), 13 quiet, 11 unchecked; 5 harmless alarms and 1 real in 58 no-change commits. Spent.
- **Fixes after it:** `import * as x from "pkg"` of a CommonJS package is rewritten in place, at the same length, to the default import
  (`loader-hooks.mjs::wholePackages`), because Node lists only the names it can read from the package's text; not under `"type": "module"`, not
  for packages with an `import` build, not when `x.default` is used. `node_diff.engine_text` drops source text that V8 quotes in its own
  TypeErrors (ordinary and live comparison). Limits: named imports Node cannot read are still untested; plain `.js` files other than the
  edited one are not rewritten.
- **Harmless alarms (2026-12-28, `runner/js_shape.py`; results `docs/validation/2026-12-28-ts-harmless-alarms.md`):** `read` finds in the edit a
  renamed class (same members), a renamed private field, a field only one side declares, a new optional parameter that is only handed on (last
  argument, the function otherwise word for word the same, callee not in `_STORES`), a private field whose declaration changed. `settle`,
  called where two outcomes differ (`node_diff.compare`, `js_live.compare`), overlooks a difference made of nothing else and names it
  (`Result.overlooked`, `diff.overlooked_text`: pass note, ledger, CI). The function's own lists and public fields are never overlooked.
- **Private state only (2026-12-29, `js_shape`, `Result.private`):** two results that agree in everything visible and differ in private fields (`private`,
  underscore; `protected` is visible) show neither a change nor sameness: the call does not count, and one such call makes the function untested, naming the
  fields. Visible all the same: a private field a getter or parameterless method just returns, and the public contents of an object handed to the
  constructor. Cost, accepted: on htmlparser2 (spent) harmless alarms 25 -> 0 functions, finds 31 -> 18 of 58 (those showing the commit's own change 21 ->
  14); express-validator finds 33 -> 30 of 57; no lost find became a pass. In evaluations count these results on their own. The recorder writes the
  receiver before the call when the call left it unchanged (each text up to 20,000 characters).
- **Fourth held-out project (2026-12-28, htmlparser2, guard c4d8887, pre-registered; `docs/validation/2026-12-28-m5-holdout4-htmlparser2.md`):** 31 of 58
  found, 10 quiet, 17 unchecked; harmless alarms on 25 of 222 edited functions (private state in forms `js_shape` does not know). Spent.
- **ES5 targets (2026-12-29):** the recorder and `lgcanon` are one string literal in the recorded file (`runners/node/live-loader.js`), run by an
  indirect eval in the test's realm, so the project's compiler never sees them. Compiled for ES5, `[...set]` had become an empty list, and
  every `Map` was recorded empty. Eval refused: not recorded, with the reason. What `instrument` puts into the functions is still compiled, so no
  spread, for-of or `arguments` in the added arrow function: `_arguments_kind` decides how the name `arguments` moves with the body (renamed, left alone, or a
  `var`), and a wrong decision there hides changes. Check a change to it with random functions, original against recorded, not with hand-written cases only.
- **Table entries as inputs (2026-12-30, `lang/ts_tables.py`, `ts_inputs.entry_inputs` / `unused_entries`, `node_diff._run_entries`, `tests/test_ts_tables.py`):**
  an edit to a constant table outside the function (`X[k]`, `X.has(k)`, `X.includes(k)`, Map, Set, list, spread, `Object.entries`) gives the function `tables`: the changed
  entries and what an input must name (`need`; empty: the entry has its part in every call, `X.size`). These inputs run after everybody else's, with their own limits, so they
  never cost another function its find; both runs are judged together. A pass in which no input that was compared and ran a judged line named a changed entry is untested,
  also when it came from replayed calls (they are not looked at for this). `node_diff.unread` and `node_diff.silent` say which calls are no evidence, for `compare` and for
  this rule alike. Limits: one used entry is enough, also across two tables; "used" means named in an argument or the receiver; a table built in code that is not read
  (loops, calls) has no entries. Map keys keep their type, object keys do not.
- **Inputs that never ran or never end (2026-12-30, `node_diff.unended_note`, `confirm_hangs`, `tests/test_js_unended.py`):** a pass needs every input to have run. An input
  on which only the new code does not finish is run again alone, last of all (old code within a tenth of the limit, new code past all of it, at most two per check): then the
  result is `slowdown`, as in Python, or a slowdown named beside a difference, which says more. Else, and when only the old code does not finish, untested
  (`Result.unended`), which replayed calls cannot turn into a pass; nor can other inputs when the project's tests ended on the old code alone and calls of this function are
  missing. What the sandbox stopped the old code on makes no slowdown (a retry loop then never ends). The check's own deadline makes an input `not_run`, never `timeout`.
  Inputs that never ran (`cut_off`: five hangs, or the time was used up) leave it to replayed calls alone to run every changed line. Both versions without end: nothing to
  tell, no obstacle. Known: five inputs that hang in both versions use up the restarts, so a harmless edit of such a function is untested.
- **Values that compared as equal (2026-12-30, `lgcanon.mjs`, `tests/test_js_values.py`):** `1` against `true`, a Map against an object, the fields of an error
  (thrown ones too: `own`), items past the 200th (count and checksum), `-0`, values of another realm (jest: `kindOf` never relies on `instanceof` alone), wrapped
  and subclassed collections (read through their own iterator). What could not be read is `unread` and supports no pass, on either side; items past the
  checksum's limit are named in the pass. A function whose every input ended in the same error is untested. Folders are masked in the encoder, before the
  checksum; stack frames in an error's fields are one mark. The header of `lgcanon.mjs` lists what is not told apart: keep it true. Check a change with random
  pairs against `assert.deepStrictEqual`, with proxies and subclasses among them. Node's records are read with `split("\n")`, never `splitlines()`: JSON leaves
  U+2028, U+2029 and U+0085 as they are, and a record cut in two was lost without a word (a wrong pass until 2026-12-30). Returned objects with a `next` method: `isOpaque`, stricter in live replay.
- **Ratings (2026-12-30, `runner/js_rating.py`, `NodeResult.counted`, `tests/test_ts_ratings.py`):** a TS/JS result gets `assurance`, `strength` and `verdict` as a Python
  one, through `assurance.record` with the same thresholds, in the same places (note, ledger, session map, CI) and in the rows of `tools/ts_replay.py`. Samples: the
  seeded inputs of a stored harness. `js_rating.shape` knows every kind `lgcanon.mjs` writes (a test reads them from its text: add a new kind there) and is finer than
  `assurance.shape`: the names and kinds of a plain object's fields count, so a result with keys made from the input is rated lower than in Python. `counted` leaves out
  calls whose difference was overlooked and returned functions. Planted bugs (`mutant_score`): the old code runs first as a bug would, on the same inputs in one process;
  only counted inputs on which it agrees with OLD-A judge, the others still run, so that a counter in the module is not a caught bug. A bug that the end of the time
  cut off or kept from starting counts as not caught; only one that does not load is not counted. Bugs are planted last of all (`_plant_all`), when every
  result is final: before, they could use up the check's time and a later function lost its result. Weak whatever the numbers: no planted bug noticed out of three or more (Python: untested), a pass
  that needs overlooked calls. A line followed only roughly: never strong. No top-up round, since it could change a status: with one sample lost, 59 are not enough for strong.
- **Lines that really ran (2026-12-29, `runner/js_reach.py`, `node_diff._really_ran`):** V8 has no counter after a call that throws, nor for parts that may be
  left out (arguments of `x?.f(...)`, the right side of `a ??= b`, defaults), so such lines counted as run: wrong passes. A pass now needs one more run in
  each tree on a text whose changed lines report themselves. "every changed line counts as run, but some of these lines could not be followed exactly" (also in
  the note and the ledger, `reach_note`) = V8 alone, or a loose line. A difference never depends on it. A line stands for the first code on it. Check a change to
  `mark` with random functions (behaviour with and without the reports; a line that begins with a traced call and never ran). `typescript.same_code` compares
  shapes of the tree: a formatter's commas and semicolons are no edit.
  Live replay (`js_live.instrument`) puts its reports at the same places (`js_reach.spot`). **Open:** one-line forms (`y ??= 1;`) count with their statement.
- **Messages of the engine in live replay (2026-12-30, `live-recorder.js` `plain`, `tests/test_js_messages.py`):** V8 quotes the source in its TypeErrors, reports
  too (`x[(__lg_r$(...) , "foo")] is not a function`), and a project that read this in a `catch` took another way: a wrong pass and a false alarm. The recorder now
  gives the engine's text back: before every `catch` with a name or a pattern in a recorded function (`{ try {...} catch (c) { e$(c); throw c; } }` around the block
  of the `try`), and when an error leaves a recorded call, thrown or as a rejected promise. Only the own `message` of a real error changes; `stack` is not read, Node writes
  it from `message` later. `unmarked` there and `js_live._unmarked` are the same rule in two languages: change both. `_unmarked`, DAMAGED and `worded` stay
  as the net below. A line that begins with `?.()` in such a `try` gets no report (ES5 output says `x.foo.apply is not a function`): it never counts.
  Nor does one whose error meets no recorded call on its way (a `.foo` line in a default value or a class field) or loses the name V8 would say (`const [a] =`, `p` on the next line):
  `_text_escapes`. Limits: compiled for ES5 or ES2015
  the compiler's own names (`_a.foo is not a function`) can differ between two versions. Check a change with random functions whose `catch` reads the message.
- **What the old version runs with, in sessions and CI (2026-12-30, `guardlib/node_base.py`, `guardlib/ci_ts.py`, `runner/js_load.py`, `runner/js_source.py`):** the baseline lies inside
  the project, so Node's search for packages reached the edited workspace packages and never a `node_modules` further down: wrong passes and false differences. `node_base` is the one
  place that decides which package, generated file and build output the old version gets, for hooks, the project's own tests (`js_tests.link_modules`), harness validation and CI. `refresh()`
  runs before every TS/JS check, under a lock; when it fails, every TS/JS result of that check is untested, differences too. Build output is used only while nothing it may have been
  built from has changed (`Unchanged`, `NO_INPUT`: what is not in that list counts). Never let old code fall back to a package of the new version: that reads as a pass.
  - **CI for TS/JS:** the same functions, statuses and reasons as in a session (compared on real commits: 82 of 82 functions). Needs Node 22.18 and the project's packages installed.
  - **A file that no longer loads** is broken only when it is the change's fault. `js_load` decides by Node's error codes and by what the old version of the text had (`_removed`);
    what only a browser, a bundler or a compiler can load is untested. Its docstring lists both kinds of limits: keep it true. Check a change to it with harmless forms (type import
    made a value import, page scripts, bundler constants) as well as with real faults: each rule for one side broke the other side once.
  - Not covered: a third-party package that imports a workspace package; a build that reads Markdown or an undeclared other package; package upgrades (both versions run with
    what is installed now); a changed file whose name is not UTF-8 (not checked at Stop). CI misses changed Python files whose names git quotes. No real monorepo has been run.
- `tests/test_undefined_names.py` finds names nobody defined in the guard's code: hooks fail open, so a missing import only made a check do less.
- `tools/ts_replay.py --jobs` uses processes: `ts_inputs` keeps the current target in module variables, so threads mixed them up. It replays a commit in a repository with a real session baseline
  (its results equal those of the hooks on 105 functions); before 2026-12-30 it used folders without git and live replay picked other test files. It writes all files of a commit before the first
  check, a session checks after each edit. `tools/ts_tests_replay.py` picks tests as the hook does: 84 of 88 broken tests, since an edit that leaves no changed function runs none.
- Tests: `tests/test_js_tests.py` (real tools when `LEGACYGUARD_TEST_JS` names a folder with vitest and jest; CI installs them),
  `tests/test_js_shape.py` (20), `tests/test_js_live.py` (17), `tests/test_lgrand_node.py` (4), `tests/test_node_runner.py` (9), `tests/test_node_diff.py` (25),
  `tests/test_ts_adapter.py` (15), `tests/test_ts_check.py` (15), `tests/test_ts_project.py` (7); Node tests skip without Node's type stripping. CI sets
  up Node 24.

## Mined set and its fixes (on main, 2026-12-16)

Set `mined` in `tools/validate.py` (`tools/validation/mined.yaml`, 27 bugs from July 2026 or later, confirmed by
`tools/mined_confirm.py`); pre-registration and results in `docs/validation/2026-12-16-mined-*.md`. One run on guard dbc394e:
scripted2 7 found by the rule (4 show the bug, 2 wake on a useless input, 1 false alarm), 6 missed, 14 unchecked; without
harnesses 4, 5, 18. The set is spent; later numbers on it are not clean. Fixes made after reading it:
- **Folder paths:** the check's trees and working folders are written as `<project>` and `<working folder>` in canon and
  messages (`lg_codec.set_folders`, from `lg_worker.use_cwd`; `mask_folders` for Node outcomes). Before, any function returning
  `os.getcwd()` or a path under `__file__` read as different. Every run masks the same trees and every `lg-cwd-*` folder in
  the temp folder, because a carved argument carries the old run's folder into the new run. Whole paths only. Limits: `io`
  events (SQL text, URLs) are not masked; a module that stores the cwd while a warm server loads it holds the tree.
- **Generated files:** `baseline.copy_generated` copies git-ignored files inside the project's packages (a `_version.py`,
  locale data, extensions built in place) into the baseline, at SessionStart and in `ci.run`. Not copied: dotfiles, caches,
  logs, databases, links; nothing at all above 5,000 files or 100 MB. Only folders under a tracked `__init__.py` are read.
- **Changed module constants:** `Target.edit_text` holds the old and new text of the changed, replaced or renamed constants
  a function reads (same file), and `_edit_of` builds edit inputs from it; such readers also get `source`, so examples
  from the repo. Before, `TOP = 5000` -> `5017` passed as verified. Limit: class attributes and constants imported from
  another Python file are not covered.
- Tests: `tests/test_folder_paths.py`, `tests/test_baseline_generated.py`, `tests/test_constant_edit_inputs.py`.

## Live replay (on main, 2026-12-17): calls judged where the project's own tests make them

Why: every other input is data (encoded, sent to a worker, rebuilt), so a function taking a form, a graph or a parser was
untested although the project's tests build one. Results: `docs/validation/2026-12-17-live-replay-results.md`.
- **`runner/lg_live.py`** (target side, stdlib; a pytest plugin, request file in env `LG_LIVE`): a trace function records each
  call into the edited functions, found by file, name and first line (so nested and decorated ones too): a digest of what
  went in, the outcome, what the call changed in its arguments, the changed lines run. Limits are counts (calls, containers
  read per test and per function), never seconds, so every run stops at the same call. `lg_codec.INSIDE` lets it read
  `__slots__` and in-memory files, which repr hides. Hypothesis gets a fixed seed; one variant of each parametrized test first.
- **`runner/live.py`** (guard side, called at the end of `diff._run`): picks tests (coverage map, else files ranked by name and
  mention), runs OLD-A, OLD-B and NEW at once under the OS sandbox, pairs calls by (test, digest, occurrence), drops what the old
  code disagrees on, also when the new result is one the old code gave on that input in the same test. Edited functions only
  (no routes, callers or decorator-only edits), when they are untested, passed, or differ only uselessly.
- **Variations:** when nothing differs, the process forks at up to 5 recorded calls and the child repeats the call with one
  argument or one attribute the function reads changed (values from the edit, from other calls, neighbours). Both-raise is
  dropped. Planted bugs run there too. Sources: `live`, and `live-varied` (a guess: hedged in the wake text).
- A returned function or iterator is no evidence (`Result.live_note` says so). `Result.live_*` go to notes, the ledger and
  `tools/validate.py`. Config `behavioral_diff.live: {enabled, timeout_s, max_files, vary}`; it gets at least `FLOOR_S`=20 s even
  when the other inputs used the check's time, so a slow project's check can pass 100 s.
- **Strength:** fewer than `assurance.MIN_PLANTED`=4 planted bugs never give more than weak.
- `lg_codec.canon` masks an object's own decimal id in its repr, writes modules, stack entries and code objects by name (an edit
  moves line numbers), and does not read standard-library `__slots__`. `diff.name_hidden_differences` says where two results
  with the same short text differ.
- Fresh set (49 bugs, pre-registered, guard 8e64f14): 16 found with live replay, 9 without; 14 and 10 missed; 19 and 30
  unchecked. Sets `mined` and `mined2` are spent: never tune on them.
- Tools: `tools/live_noise.py` (edits that change nothing: each difference is a false alarm), `tools/mined_fresh.py`.
- Limits: a function that outputs source text (tracebacks) reads as changed when a line is reworded; needs pytest in the
  project's Python and tests that call the function; no fork on Windows and none while other
  threads run (then no variations); tests that need the network or a service fail in the sandbox; big objects are read less
  deep; plain tracing slows call-heavy tests 2 to 6 times; Linux bubblewrap runs in CI on fixtures only.
- Tests: `tests/test_live.py`.
- **Deeper variations (2026-12-17, from reading mined2's misses; results `docs/validation/2026-12-17-deeper-variations-results.md`):**
  an error the old code raises itself (innermost frame in project code at a `raise`, not an assert; `lg_worker.deliberate`) whose
  type changes counts even on guessed inputs (`diff.rejection_changed`); a pass whose inputs notice none of at least
  `diff.BLIND_PLANTED`=3 planted bugs is untested (`drop_blind_passes`, `BLIND_REASON`); variation reaches properties, str/int
  subclasses, nested values (depth 3) and attributes read by name; regexes in the edit (`edit_info["patterns"]`, at most 3) rewrite the
  matched part of live text (`inputs.swapped`, time-limited, 16 characters off the main thread); the own conditions of changed statements
  give boundary values; `value + 1000` neighbours; up to `SPARE_BASES`=7 spare calls replace slow ones; pytest is retried `-n 0`, then
  `-p no:xdist -o addopts=` on exit 3/4. Regex child floor `REGEX_CHILD_MIN_S` 8 s (a CI flake at 3 s); the child builds Hypothesis's character table before
  `REGEX_DRAW_S` starts (`_build_character_table`; inside the limit a slow machine lost every sample and the edit passed). Mined set 3 (46 bugs, fresh,
  pre-registered): 24 found (previous guard 23), 14 missed, 8 unchecked; false alarms 2 of 139.
- **Same times in both trees:** `baseline.match_times` gives baseline files with the working tree's bytes its atime/mtime (session
  baseline and `ci.run`; at most 20,000 files / 200 MB read; fails open). Limit: values computed from a tree's path (Flask's ETag holds a
  checksum of the absolute path) still differ between trees.

## Sprint 7.1 (on main, 2026-11-22), impact on the resolved call graph

Spec: docs/research/2026-11-sprint7.md row 7.1.
- `impact.compute(..., mode="resolved"|"names", limit, deadline, cache)`. Resolved mode runs `callgraph.callers` per
  matched definition (test files skipped); caller sources are `resolved` or `name` (a bare call of a name defined once).
  Names mode is the old `calls`-table match and stays the default. Callers carry `via_file` and, in resolved mode,
  `reaches` (the matched definition they lead to); `render` adds an "also matched" line for bare names and tags callers
  of a non-first match `-> file::qualname`; `render_tree` nests by `(via_file, via)`. Routes join on every matched
  definition. `Impact` gains `mode`, `note`, `fallback` ("error"|"budget"), `truncated`/`truncated_reason`, `targets`.
- Who uses which: the MCP `impact` tool and `/legacyguard:impact` (`lg.py cmd_impact`, one compute for text and tree)
  use resolved with a 20 s budget (`INTERACTIVE_BUDGET_S`); the session map uses resolved with one 3 s budget and one
  parse cache per build (`sessionmap.RESOLVE_BUDGET_S`); `pre_edit` and `prompt_context` stay on names (1 s budget,
  never call callgraph). On an exception or a spent budget, compute falls back to names with a visible note.
- `callgraph`: `Edge.callee_file` (default ""), optional `stats` (`capped` names over MAX_CANDIDATE_FILES, `limit_hit`,
  `deadline_hit`), `skip`, `follow`, `cache` (parsed files and `git grep` lists shared across calls), `deadline`. All
  default to None, so `engine.py`'s caller targets are unchanged. Resolved mode does not follow dunders (constructor
  calls do not resolve to `__init__`).
- Measured (this repo, 8 changed functions, `sessionmap.build`): names 0.11 to 0.16 s; resolved without cache 6.8 to
  7.9 s; with cache and budget 2.7 to 2.8 s. Limits: the budget can overshoot by one `git grep` (own 20 s timeout) plus
  one parse; when it runs out, which functions stay resolved depends on ledger order and the note gives a count only;
  the Stop hook end to end and the ledger-lock hold time were not measured.

## Sprint 7.4 Part B (on main, 2026-11-21), baseline working folder once per session

Spec: docs/research/2026-11-sprint7-4-plan.md section 9 item 0 ("Part B detail").
- `scratch.session_baseline`: the post-edit hook and the Stop audit (`for_trees(..., session_cache=True)`) reuse one
  clone or copy of the session baseline across checks; only the working tree is cloned per check. Only `clone`/`copy`
  are cached; `empty`/`off` stay per check. Applies only when session.json has `baseline_ok` and the tree is
  `state_dir/baseline`; otherwise (and `ci.run`, so `tools/validate.py`, whose base worktree is rebuilt per run and
  already cloned once per run) Part A.
- Folder `lg-cwd-base-*` in the temp folder (`_sweep` skips that prefix explicitly: "base" would parse as a base-36
  pid). Manifest `.legacyguard/cwd_cache.json` {path, strategy, label, files, nbytes, stale_key, fingerprint, retired}.
  Stale key: baseline_commit, `warm._generation`, realpath and st_dev of the baseline, st_dev of the temp folder,
  cwd_mode, cwd sub-folder, LIST_VERSION; also rebuilt when the folder is gone or its fingerprint (entry count, file
  bytes, newest st_mtime_ns over files and folders; one os.walk + lstat) changed. The folder stays in
  `SCRATCH["protect"]`; a pytest relative write in it (affected tests) changes the fingerprint, so the next check re-clones.
- Concurrency: reuse is checked without a lock (manifest replaced atomically), then again under an exclusive flock on
  `.legacyguard/cwd_cache.lock`, where builds happen. A new folder goes into `retired` before it is filled (a hook killed
  mid-build leaves nothing untracked); a replaced folder goes into `retired` and is never deleted by a hook.
  `drop_session_cache` (SessionStart, before the baseline rebuild and again after the ledger reset; not on
  resume/compact of the same session) deletes the cached folder and every retired one, then the manifest. The second
  drop deletes a folder an old-session hook built while the baseline was half rebuilt (after `git worktree add`, before
  the dirty files were copied: its key, same commit and final generation, would match the new session's). A folder
  built after it sees the new ledger and the finished baseline; the key is read again under the lock before a build.
  The cache lock is not held across the rebuild: SessionStart would then take it before the ledger lock, the reverse
  of the Stop audit's order.
- Only a path that is an `lg-cwd-base-*` folder directly in the temp folder (parent's realpath equals the temp
  folder's), not a symlink and outside the project, is reused or deleted, whatever the manifest says.
- Fails open: any cache error gives a per-check folder (Part A). Labels: "...; built for this session, kept for later
  checks" or "...; reused from an earlier check this session (checked in 0.01 s)" in the Isolation line.
- Cost per check at 2k files (this Mac): baseline 0.25 s clone / 0.41 s copy (Part A) -> 0.013 s reuse (the fingerprint);
  fingerprint 0.12 s at 20k files.
- Limits: two overlapping post-edit hooks can use the cached folder at once, so a relative write by one check's
  baseline affected-tests pytest can be seen by the other's baseline pytest (diff workers cannot write there during
  calls; baseline test results are cached per session in `old_test_results`; the fingerprint catches the write only at
  the start of the next check); retired folders build up until the next SessionStart (one per rebuild); deleting `.legacyguard/` by hand
  leaves the cached folder in the temp folder; a write that restores mtime with `os.utime` and keeps the size and count
  would evade the fingerprint (utime is refused by the audit hook during calls); either SessionStart drop can delete a
  folder an async check of the previous session is still using (that check's baseline is being rebuilt anyway).
- Tests: `tests/test_baseline_cache.py`; conftest drops caches under each test's tmp_path after the test.

## Sprint 7.2a (on main, 2026-11-20), route-diff correctness

Plan: docs/research/2026-11-sprint7-2-plan.md (section 0 has the user's decisions and the reviewer's corrections).
- **(d) one route-decorator parser** (`guardlib/route_decorators.py::parse`, ast-based) for `checks._routes_of` and
  `indexer/routes.from_decorators`; both regexes are gone. `get/post/put/patch/delete` and Flask `route`/`api_route`
  (no `methods` = GET; HEAD/OPTIONS dropped; methods upper-cased; non-literal `methods` gives no rows). The static
  "route removed" check now covers `.route` handlers and narrowed `methods=[...]`; the index fallback finds them.
- **(a) decorators count as code:** `Symbol.decorators_hash` and a separate `decorators_changed` kind in `symbol_diff`
  (not in the signature hash, so no stale-caller findings). `changed_targets` accepts it; when only the decorators
  changed the gate is the first body statement (`examples.entry_gate`, docstring skipped; `Target.entry_gate`), so a pass
  needs an input that got past the decorators. The code hash adds the decorators' hash. A wrapper without
  `functools.wraps` hides the body from `_span`: untested, never a false verified.
- **(b) routes are gated:** `engine.route_targets` gives each route the handler's gate (`caller_gate([h])`) or, for a
  handler that is only a caller, that caller's callee gate; plus `Target.handler` {module, qualname}. Routes never get
  `via`. The worker's `run_route` traces on every thread (`threading.settrace` only, previous hook restored; Starlette
  runs the app on a portal thread and sync endpoints on a worker thread) with `_route_tracer`: per-request buckets
  (`request_gate`, `entered`, `statuses`); a frame records into the bucket current when it started, and threads alive
  when a request timed out are not traced again. Rules (`diff._route_facts`, `_route_verdict`): N counts changed
  statements run by **compared** requests only (stricter than functions); M > 0: the statement rule decides (verified
  only when N == M; "none of the R requests reached the changed lines of h ... (reached 0 of M ...)" plus "every request
  was answered 401 before the handler ran, in both versions" when that holds; "requests reached N of M ...; line X never
  ran (k of R requests reached any)"); M == 0 (handler only reads a changed constant): same early 4xx in both trees ->
  untested, else some compared request must have entered the handler in the new tree. Entry unknown (handler not
  resolved) -> status alone, with a hedge; a pass on responses alone says "entry unknown" in its reason. The new-route
  rule comes before differences: every compared request 404/405 from routing in the old tree (the worker's per-request
  `routed`: Flask's own request adapter, matched without pushing the context; Starlette's `router`/`route`/`endpoint`
  scope keys, where a mount whose router matched nothing and a partial match (method not in the route's) are unmatched;
  `routed` is None when the router did not run, e.g. a middleware answered first or passed a copied scope, and None
  never fires the rule) and entered in the new -> untested "the route is new in this edit" (a
  path moved in a decorator, head-tree index). A 404 from a dependency, hook or decorator the edit removed stays
  different. Differences stay different; the "may come from elsewhere" hedge applies to routes too, except for a route
  gated on its own handler's entry gate; callers and routes reached through a caller keep it, worded "never got past
  the changed decorators of f, or never called it". A route gated on `callee_old_gate` uses the old tree's requests.
  Result fields `route`, `requests_reached`, `requests_entered`, `status_counts` (old tree); `reached_text` adds "(k of
  R requests reached them)"; `tools/validate.py` records `statements` and `route`. Routes previously "verified" on
  all-401/all-422 responses now show as untested (intended). Trace cost: about 1.2 ms per request on a trivial
  FastAPI endpoint (1 ms to 2.2 ms).
- **(e) factory apps:** `lg_worker.load_app` (`module:name` or `module:factory(literal args)`, Flask CLI's rule; a bare
  function name is called with no arguments; no eval, attribute chains or starred args -> ValueError, untested with
  that text), built under `setup_phase()`, cached per process (`_APPS`, failures too). `_http_caller` and index
  introspection use it. INTROSPECT now runs with `lg_worker.prepare` (blocks, run scratch folder, tree protected),
  `setup_phase()` and the OS sandbox (`os_sandbox.wrap`, tree read-only); any failure falls back to the decorators.
  Limit: handlers defined inside `create_app` have `<locals>` qualnames that match no symbol, so they get no route
  target (and their entry cannot be traced); blueprints and module-level views work.
- Tests: `tests/test_route_decorators.py`, `tests/test_route_gates.py` (A1-A4 with both index shapes, method decorator,
  C, D1-D4, rule order, handler's own 404 in Flask and FastAPI, a dropped 404 dependency or decorator and a dropped 405 dependency stay
  different, a middleware 404 before the router is not read as routing,
  the caller hedge with an entry gate, E1-E6, bare factory, leftover threads).
- Follow-ups: "only compared inputs count" for functions and callers; harvesting literal test-client `headers=`
  (header names only in printed text).

## Sprint 7.2b (on main, 2026-11-21), deleted and renamed route handlers

Plan: docs/research/2026-11-sprint7-2-plan.md section (c). Reviewer PASS in round 2.
- **`baseline_routes`** (`indexer/db.py`, same columns as `routes`) always describes the baseline: SessionStart copies
  `routes` into it right after `refresh` (`routes.snapshot_baseline`, `session_start.snapshot_baseline_routes`; a later
  `/legacyguard index` may rebuild `routes` on the edited tree, the copy stays); `ci.run` introspects the baseline tree
  (`routes.rebuild_baseline`, `introspect(cfg, root=base_dir)`: ROOTS, cwd, protect and the sandbox's read-only tree
  follow `root`); the old rows are deleted and committed first (also under `--no-index`), so a failure never leaves
  another base's rows. In CI an empty baseline_routes falls through to `routes` (the head index); a truly gone handler
  has no head row there and reaches the decorators.
- **Lookup for an old handler** (`routes.old_handler_routes`): baseline_routes -> routes -> the old function's own
  decorators via `route_decorators.parse` (source "decorator"; the result's reason then says the path "may lack a router
  or blueprint prefix"). ANY rows are left out.
- **`engine.removed_route_targets(cfg, rel, before, after, taken)`**, called by `targets_for` (placed with the routes,
  within MAX_FUNCTIONS) and `ci.run`: one route target per old `METHOD path`, requests from the old function's params,
  `file` = the handler's file, `code_hash` = sha("METHOD path|deleted|" + old text) or "|renamed|" + old and new text.
  - Renamed (`renamed`/`visibility_changed`, or a delete plus an add in the same file whose new function's decorators
    serve one of the old METHOD/path pairs): gated on the new function's entry gate (`entry_gate` True, no hedge);
    `handler` = new name, `Target.old_handler` = old name, traced in the old tree (`_tree_specs`). A path changed in the
    same edit gives new 404: different.
  - Deleted: gated on the old function's whole body as one range (`callee_old_gate`, old tree's requests); `handler` is
    empty (entry unknown in the new tree). Old 2xx/4xx vs new 404/405: different, plus the static "route removed".
    With no difference (`diff._deleted_verdict`), it passes only when the old handler ran **and** the edited code still
    serves the path (some compared request has `routed` True in the new tree, or entered a handler there): a handler
    moved to another file. Otherwise untested, "the edited code no longer serves GET /x: ... every request was answered
    404 in both versions (the old handler ... ran ... and answered them itself)" (review round 1: a handler that 404s
    for unknown ids matches the router's own 404). `Result.route_deleted`; `reached_text` says "the old handler ran
    (k of R requests ran it)" instead of "N of M changed statements".
  - Routes only in the edited code get no target. `Target.route_note` carries the prefix caveat into `Result.reason`.
- **A4 reconciled:** a decorator-only path change on a function that keeps its name is `decorators_changed`, not a rename,
  so `removed_route_targets` gives nothing and `route_targets` works from the routes table as in 7.2a: session index ->
  `GET /a` different; head index (ci.run) -> `GET /b` "new in this edit", with the removal of `GET /a` reported by the
  static "route removed" check only.
- Tests: `tests/test_route_rename.py` (B1-B5 incl. both B5 forms, FastAPI B1-B3, delete plus add, moved handler verified
  and changed, A4 not a rename, lookup order, SessionStart and ci.run table filling, `introspect(root=)`, a deleted
  handler that answered 404 itself is untested in FastAPI and Flask).
- Limits: a handler file deleted whole gets no route target; open route findings are not re-run after a revert; a
  deleted route's own (deleted) tests are not harvested; the prefix caveat is in `Result.reason`, which pass notes do not
  print; a new catch-all route that itself answers 404 sets `routed` True, so a deleted handler whose old body also
  answered 404 could pass (narrow, not handled); `ci.run` adds route targets without the MAX_FUNCTIONS skipped note
  (pre-existing).
- Follow-up (optional): make `route_targets` read `baseline_routes` for edited handlers, so CI also checks a
  decorator-only path change behaviourally (today only the static check reports the removed path there).

## Known gaps still open

- `ARCHITECTURE.md` and `TESTING.md` from the hackathon are still missing. `docs/ARCHITECTURE.md` is the new
  design. IDs like FR-xx, D-0xx and NFR-xx point into the old docs.
- MAX_FUNCTIONS=12 targets per edit (routes and callers included). `/legacyguard:impact`, the MCP `impact` tool and the session map resolve callers through imports (7.1); the pre_edit and prompt_context hooks still match by name.
- Hooks are still short-lived processes (no daemon yet). With Django, the working-tree server still runs `django.setup()` cold in every check.
- Not yet verified on Linux bubblewrap or on a real Django project (7.6 drift ran on fixtures only). Throwaway cwd: see Sprint 7.4 (phase 1, safety only).

## Conventions

- Python 3.10+. Hooks fail open. All state goes under `.legacyguard/`, which is git-ignored.
- `runner/lg_worker.py`, `runner/lg_codec.py` and `runner/legacyguard_harvest.py` run inside the *target*
  interpreter and must stay standard-library only.
- Messages shown to Claude are factual and replayable. They never claim proof.
- Roadmap and research: `docs/ROADMAP.md`.
