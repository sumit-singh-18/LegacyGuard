# LegacyGuard roadmap: from hackathon to a guard you can trust

Status: draft plan, 2026-11-13. **Sprint 1 is done on branch `sprint1-foundations`:** A1 (test suite and CI; the benchmark is still open), A2 (layers 1 and 2; the throwaway cwd is still open), B1 and B2. **Sprint 2 is done too:** B3, B4, C4, and A3 as per-tree warm fork-servers (the daemon is still open). **Sprint 3 is done:** B6, B7 and C3 (FastAPI/Starlette and Flask; Django routes are still open). **Sprint 4 is done:** C1 as stub-and-compare (real recorded answers are still open), D1, E1. It is based on a full read of v0.5.1 (about 5.6k lines of Python) and on the
research listed at the end.

## 0. Where it stands

The core idea holds up and has support in the literature. It is **regression verification without a
specification**: the old version is the oracle (Godlin & Strichman [R1]). The noise filter that runs the old
code twice is the same one Twitter's Diffy uses [W1]. The case for the product is strong: in a study of
SWE-bench Verified, **29.6% of patches that pass the tests behave differently from the developer's fix** [R3].
That is the gap LegacyGuard catches while Claude is still editing.

The prototype is also limited in ways that cap both trust and coverage:

| Area | Today | Problem |
|---|---|---|
| Oracle | Return value or exception type and message | Misses changes to arguments, `self`, globals, DB writes and HTTP calls. Backends mostly *do* things |
| Reach | DB, network and file writes come out `untested` | On a real backend most of the interesting functions are untested |
| Inputs | Harvested from tests, repo literals, a type grid, Hypothesis from annotations | Legacy code has no annotations; classes are built with `owner()` and no arguments |
| Non-determinism | Dropped (self-diff) | Functions that use time, random or uuid end up untested instead of controlled |
| Callers | Name match, 1 hop, at most 6 | False edges and missed edges ("edges come from matching names") |
| Sandbox | Monkeypatching | `os.remove`, `shutil.rmtree`, `os.rename`, `os.open`, `posix_spawn`, `ctypes` and raw `_socket` all get through. **A function under test can delete real files** |
| Speed | 3 cold interpreters per edit, full import and Django setup each time | Seconds to tens of seconds per edit; the check lags the agent loop |
| Engineering | No tests in the repo; ARCHITECTURE.md and TESTING.md missing | Nothing to measure regressions against, and no evidence for accuracy claims |
| "Verified" | "Ran the changed lines and saw no difference" | Says nothing about how strong the inputs were |

## 1. Advancements, ranked by value and effort

### Tier A: foundations (do these first; everything else builds on them)

**A1. Test suite, CI and a benchmark for accuracy.** Commit the missing design docs. Add pytest around
`compare_one`, `inputs.build`, `checks.*`, `policy` and `symbol_diff` (all close to pure functions). Turn
`guardlib/backtest.py` into a real benchmark with three parts:
- **Real regressions:** BugsInPy (493 bugs in 17 projects) [R9] and PyBugHive (149 validated bugs) [R10].
  Reverse each fix to get a buggy edit and measure the detection rate.
- **Synthetic regressions:** mutants from `mutmut` or `cosmic-ray` on target repos (boltons, humanize, a
  Django and a FastAPI app).
- **Behavior-preserving edits, to measure false positives:** automated refactorings (rope or LibCST renames,
  extract-method) and refactoring commits from history. Report detection rate, false-positive rate, untested
  rate, and p50/p95 latency for every release. *Without this, no claim about accuracy can be defended.*

**A2. Harden the sandbox (a safety issue, not a feature).**
1. Add a **PEP 578 audit hook** (`sys.addaudithook`) as a second layer. It sees `open`, `os.remove`,
   `os.rename`, `shutil.rmtree`, `socket.connect`, `subprocess.Popen`, `os.system`, `os.posix_spawn` and
   `ctypes.dlopen` no matter which import path the call came through. Audit hooks are a deny-list and
   **not** a security boundary [W3], so:
2. Add an **OS-level layer** where one is available: Linux `bwrap`/`unshare -n` plus a read-only bind of the
   repo (or Landlock); macOS `sandbox-exec` with a deny-network, deny-write-outside-tmp profile. Fall back to
   (1) alone, and say so in the report.
3. Run inside a **throwaway copy-on-write cwd**, so even a write that gets through cannot reach the repo or
   the baseline worktree.

**A3. Warm workers.** A fork-server per interpreter that imports the project, Django setup and heavy
dependencies once, then `fork()`s per check and swaps in only the changed module. This also gives per-function
process isolation, so one hang no longer makes every function `untested` (today one 60 s worker timeout fails
the whole batch, and SIGALRM does not stop C-level loops). Expect a 5 to 20x cut in latency on Django-sized
apps. Windows has no `fork`: keep the current spawn path there.

### Tier B: accuracy (fewer misses, fewer false alarms)

**B1. A richer oracle: compare state, not only return values.** After each call, canonicalize and compare
(a) the arguments after the call, since mutated lists and dicts are a classic silent change, (b) `self.__dict__`,
(c) module globals the function writes. CrossHair's `diffbehavior` already reports differences as
"after execution a=[...]" [W2]. The codec (`lg_codec.canon`) already exists; this is mostly plumbing.

**B2. Control non-determinism instead of dropping it.** In the worker, before each call: seed `random`,
`numpy.random` and `secrets` the same way for old and new; freeze the clock (patch `time.time`,
`datetime.now` and `date.today`, the way `time-machine` does); make `uuid.uuid4` and `os.urandom` deterministic;
fix `PYTHONHASHSEED`. Keep the self-diff for whatever is left (threads, set ordering). This turns a whole
class of `untested` into checked.

**B3. Build objects for real.** Replace `owner()` with a ladder:
harvested `self` from tests → `hypothesis.strategies.builds(cls)` driven by `__init__` annotations →
dataclass, attrs and Pydantic field introspection → constructor calls found in the repo → factory_boy or
model_bakery factories if the project has them. Today methods are the largest block of untested code.

**B4. Type information for untyped legacy code.** Extend the harvest plugin to record **runtime types**
(MonkeyType-style tracing [W5]) for arguments and return values, along with values. Feed those types into
`_strategy_for` when annotations are missing. Optionally ask pyright/basedpyright for inferred types. This
matters most in exactly the codebases the product is named for.

**B5. Inputs that aim at the change.** The tool already knows the changed lines (`gates`). Use them:
- **Coverage-guided search:** loop Hypothesis with `hypothesis.target()` on "distance to the changed lines",
  or run a short HypoFuzz/Atheris session per function with the new-code gate as the goal.
- **Symbolic search for small pure functions:** run `crosshair diffbehavior old new` [W2] against the
  baseline worktree, in the background with a time budget. This is the practical Python version of
  *shadow symbolic execution*, which runs old and new together and forks inputs where they diverge [R4, R5].
  CrossHair can say "no difference found" when one exists [W2], so treat a pass as evidence, never proof.

**B6. Measure how strong a "verified" is (new, cheap, and high-value).** After a pass, run a handful of
**mutants of the old function** (operator, boundary and constant swaps on the changed lines only) through the
same inputs. If the inputs kill 9 of 10 mutants, the pass means something. If they kill 1 of 10, report
"verified (weak inputs: 1/10 mutants caught)" and push more generation. Mutation score is a much better
predictor of fault detection than coverage: one study found suites with **100% coverage and only 4% mutation
score** [R8]. Meta's ACH uses mutants the same way, to harden tests against regressions [R7]. This turns a
binary status into a calibrated confidence, which is what a developer needs before trusting it.

**B7. Real call graph.** Replace name matching with resolved edges: PyCG (precision ~99%, recall ~70%) [R11],
or pyright/jedi reference resolution, plus **runtime edges** from the coverage-context run that already
happens in `/legacyguard:index`. Then raise the dependent re-run limit to 2 to 3 hops, ranked by fan-in and
test reach. InferCG shows that name-based candidates plus semantic filtering beat pure static analysis on
recall [R12]. Here Claude is already in the loop to do that filtering if it is ever needed.

### Tier C: reach (check the code that matters on a backend)

**C1. Record and replay at the I/O boundary.** This is the biggest win for backends. Run the **old** version
with I/O allowed only against a recorder: DB cursor calls, `requests`/`httpx` and Redis are captured as
(request → response). Run the **new** version against a **replayer** that serves the same responses. Then
compare (a) the return values and (b) **the sequence of I/O requests issued**: SQL text after normalization,
HTTP method, URL and body. A different query or a dropped write *is* the finding. Diffy does the same thing at
the service level [W1]; VCR.py-style cassettes show the mechanics. Where replay has no recorded answer
(because new code issued a new query), report "new I/O: SELECT ..." instead of failing.
*Feasibility:* medium. Patch at the DB-API (`cursor.execute`), `httpx`/`requests` transport and Django ORM
`connection.execute_wrapper` levels. Do not patch sockets.

**C2. Real test DB when the project has one.** If pytest-django or a `conftest` DB fixture exists, run the
diff inside a transaction on the project's test DB and roll back, so ORM code gets checked against real
semantics. Opt-in, since it needs the DB service (testcontainers can supply it).

**C3. Differential testing at the HTTP layer.** For FastAPI, Flask or Django apps (`app:` is already in the
config), send the same requests through `TestClient` to old and new and compare status, headers and body.
Requests come from harvested test traffic, plus **Schemathesis**, which generates requests from the OpenAPI
spec the guard already parses. This checks whole routes, and is the level where API breakage actually hurts
consumers.

**C4. Run the affected tests after each edit.** The coverage map already says which tests reach which
function. After a diff, run just those tests on the new code (regression test selection, Ekstazi-style [R13];
pytest-testmon is the Python tool). This is cheap and catches what developers already wrote down as intended.

**C5. Use mature contract tools instead of regexes.** `oasdiff` for OpenAPI breaking changes,
`buf breaking` for protobuf, `squawk` for unsafe Postgres migrations, `manage.py makemigrations --check`
for Django model drift, and Pydantic/SQLAlchemy model diffing for code-first schemas. Keep the current parsers
as a fallback when no binary is present.

### Tier D: intent (tell the change that was asked for from the one that wasn't)

**D1. Intent declaration through MCP.** Today, when a difference shows up, Claude replies in prose. Instead,
add an MCP tool `declare_change(function, description, examples=[(input, expected_output)])`. The guard then
(a) checks the examples on the new code, and (b) **closes differences that fall inside the declared scope**,
while still flagging differences in *other* functions or on inputs that contradict the declaration. This keeps
the no-API-key design (Claude in the session does the reasoning) and turns waivers into checked statements.
nl2postcond shows LLMs can turn intent into checkable postconditions that catch real bugs (64 Defects4J bugs)
[R6]. Expect some wrong specs [R6b], which is why the declared examples are executed, not trusted.

**D2. A budget for alert fatigue.** Google's experience is that developers ignore analyzers above roughly 10%
effective false positives. Keep the prompt budget, but rank findings by confidence (B6 score, source = tests
over generated, NaN/float-noise demoted, as now) and report precision per finding type from the benchmark (A1).

**D3. Characterization tests on demand.** Generalize `/legacyguard:pin` into `/legacyguard:characterize <module>`,
which writes approval/snapshot tests (Feathers' "characterization tests" from *Working Effectively with
Legacy Code*) from the generated inputs. The guard's knowledge then outlives the session and the plugin.
LLM test generators such as CoverUp reach 80% median line+branch coverage on Python modules [R2], and Claude
can do that job inside the session when asked.

### Tier E: distribution

**E1. CI/PR mode.** The same engine as a GitHub Action: baseline = merge base, targets = PR diff, output =
one PR comment with counterexamples and the session map. This guards PRs from humans, Copilot, Codex and
others, not only Claude Code sessions. It is the biggest lever for adoption.

**E2. More languages, later.** Tree-sitter, the symbol diff, the gates and the ledger are language-agnostic.
The worker and codec are not. TypeScript/Node is the natural second target. Estimate ~40% of the effort of the
Python runner. Do not start until Tier A-C are solid; depth in Python is the selling point.

## 2. Technical bottlenecks and how to handle them

| Bottleneck | Why it is hard | Mitigation |
|---|---|---|
| **Undecidability**: "no difference" is never proof | Equivalence is undecidable in general [R1] | Calibrated confidence (B6), symbolic search where it terminates (B5), and wording that never says "proved" (already a rule) |
| **Oracle noise**: timestamps, ordering, float rounding, memory addresses | Spurious differences cause alert fatigue | Control first (B2), then self-diff, then canonicalize (sort sets and dicts, scrub addresses, float tolerance, already partly done) |
| **Side effects and I/O** | Running them for real is unsafe; blocking them hides the logic | Record and replay (C1), transactional test DB (C2) |
| **Building valid inputs** for deep object graphs and untyped code | The input space is huge and most guesses are invalid | Harvest values *and* types (B4), build objects (B3), coverage-guided search toward the change (B5) |
| **Latency** inside the agent loop | Cold imports of Django and similar apps take seconds | Warm fork-server (A3), async rewake (already), run inputs incrementally and wake on the first difference |
| **Safety** of running code the agent just wrote | Python cannot sandbox itself | OS sandbox plus audit hooks plus copy-on-write cwd (A2) |
| **Import side effects** (settings, DB connections at import time) | Many legacy modules connect when imported | Lazy-connection stubs during import; report `import_blocked` precisely (already partial) |
| **Telling intended from unintended** | Only the developer or Claude knows the intent | Declared intent plus executable examples (D1) |
| **Environment drift**: the project venv is missing or the wrong Python | Untested everywhere | Clear setup report; optional `uv sync` into `.legacyguard/venv` from pyproject or lockfile |
| **Concurrency and async code** | Event loops, threads, Celery tasks | Run coroutines under a fresh loop (already); call Celery task bodies directly; flag threads as non-deterministic |
| **Scale**: monorepos and many-file edits | MAX_FUNCTIONS=12, one service per repo | Rank targets by risk (fan-in, routes, coverage), defer the rest to the Stop audit, support several services in config |

## 3. How feasible this is for developers in practice

| Item | Effort (1 dev) | Risk | Value for users | Notes |
|---|---|---|---|---|
| A1 tests + benchmark | 1–2 wk | Low | Indirect, but needed | Turns claims into numbers |
| A2 sandbox hardening | 3–5 d | Low | **High (safety)** | Audit hook is ~100 lines; the OS layer differs per platform |
| A3 warm workers | 1–2 wk | Medium | High | `fork` plus Django needs care (DB connections, threads) |
| B1 state oracle | 2–3 d | Low | High | Reuses the codec |
| B2 determinism | 3–5 d | Low | Medium-high | Patching inside the worker only |
| B3 object building | 1 wk | Medium | High | Methods are most of real code |
| B4 runtime types | 3–5 d | Low | High for legacy | Extends the existing harvest plugin |
| B5 targeted inputs / CrossHair | 1–2 wk | Medium | Medium | CrossHair is CPython-only, best on pure code |
| B6 mutation confidence | 1 wk | Low | **High (trust)** | Mutants only on changed lines, so it stays cheap |
| B7 call graph | 1 wk | Medium | Medium | PyCG is unmaintained; pyright/jedi is more durable |
| C1 record/replay | 3–4 wk | High | **Very high for backends** | Design the boundary API carefully; start with DB-API and httpx |
| C2 test DB | 1 wk | Medium | High where available | Opt-in |
| C3 HTTP differential | 1–2 wk | Medium | High | Schemathesis does the request generation |
| C4 affected tests | 3–5 d | Low | High | Coverage map already exists |
| C5 contract tools | 1 wk | Low | Medium | Optional binaries |
| D1 intent MCP | 1 wk | Medium | High | Turns waivers into checked statements |
| E1 CI mode | 2 wk | Low | **Very high (adoption)** | Same engine, new entry point |
| E2 TypeScript | 6–8 wk | High | Market-dependent | Later |

**Suggested order.** Sprint 1: A1, A2, B1, B2. Sprint 2: A3, B3, B4, C4. Sprint 3: B6, B7, C3.
Sprint 4: C1 and D1. Then E1. Re-run the benchmark after each sprint and publish the numbers in the README.

## 3b. Validation on real repositories (after the sprints)

During the sprints, every feature ships with tests on small fixture projects (`tests/`). After that comes a
separate validation phase on real open-source Python code, and the guard gets fixed based on what it finds:

1. **Pick the repos.** Pure-Python libraries (boltons, humanize, more-itertools), a Django app, a FastAPI app,
   and BugsInPy subjects (real bugs with known fixes).
2. **Replay history.** For each repo, replay recent commits through `guardlib/backtest.py`, and replay reversed
   bug fixes (the bug should be caught) and pure refactors (nothing should be flagged).
3. **Live sessions.** Run real Claude Code sessions with the plugin installed on those repos, using the README's
   kind of requests. Record wakes, false alarms, untested reasons and latency.
4. **Triage and fix.** Each false alarm or miss becomes a fixture test in `tests/` first, then a fix.
5. **Publish the numbers** in section 4 in the README.

**How to run.** `tools/validate.py` replays cases from a manifest (YAML or JSON; see
`tools/validation/manifest.example.yaml`, whose entries are placeholders to fill from research). A `bug` case checks
out the `fixed` commit and puts the `buggy` source files into the working tree (the guard should report a
difference; only differences in the bug's `files`, taken from BugsInPy's `bug_patch.txt`, or in their callers count);
a `change` case checks out `head` against `base` with `expect: quiet|detected`. Each case runs through
`guardlib.ci.run` (its `overrides` add `app`, `source_roots` and mutants on). Run `.venv-dev/bin/python tools/validate.py MANIFEST --workdir DIR --out DIR`:
repositories are cloned into `--workdir` and reused, per-repo `setup` commands run once (`$LG_VENV` is a cached venv
folder), and `results.json` plus `results.md` go to `--out` with the detection rate, false-alarm rate, untested
share, mutation score, median/p95 time per case and the target Python version. A case that fails (including an
interpreter that cannot run or is older than 3.7) is recorded as `error` and the run goes on; a case where no
function was verified, different or broken is `unchecked`. Rates count neither; both are listed separately.
`--fix-tests with|without|both` (default `both`) sets what the baseline of a bug case holds of the fix commit's own
tests. `with` uses the fixed commit as is. `without` builds a synthetic base commit with `git commit-tree` (parent:
the fixed commit; tree: the fixed tree with every test file that differs between buggy and fixed restored to its
buggy version or removed), checks it out and plants the bug on top, so neither OLD nor NEW has the fix's regression
test and no test-integrity breaks appear. "Without fix tests" is the headline detection rate: that test does not
exist until the bug is found. With `both`, stdout and `results.md` show the two modes side by side, `results.json`
has `metrics` (the headline mode), `metrics_by_mode` and one record per case and mode (`fix_tests`,
`synthetic_base`, `fix_tests_restored`). Change cases run once and count in both modes. Test files are
`checks.is_test_path`, anything under a `test`/`tests`/`unittests` folder, `conftest.py`, files named like tests,
and non-`.py` files under `testing`/`test_data`/`testdata`/`fixtures` (a `.py` there, such as `numpy/testing`, is
source), never the bug's own files. Every detected case records `deciding_input`. Its `call`, `args` and `source`
(tests, examples, generated, declared) are the counterexample **shown first**, not the only one: the guard sorts
differences tests, then examples first. `sources` lists every source that produced a difference in a credited
function. `independent_sources` drops a source whose differing inputs only repeat a tests/examples call, because the
grid and Hypothesis reuse example values. Each function's record keeps `difference_sources`, `independent_sources`
and up to 50 `differing_inputs`. Per mode, `deciding_sources` counts true detections (expected detected) by source.
It splits them into tests/examples only, also other sources, and other sources only (independent sources), and
keeps the shown-first count as `first_shown`. The harness itself is tested on local fixture repos (`tests/test_validate.py`).

## 3c. Sprint 5: from validation run 1 (docs/validation/2026-11-bugsinpy.md)

Baseline to beat: 2 of 7 checkable BugsInPy bugs detected without the fix's own tests, 2 unchecked.

**Done (2026-11-14), every task passed review. Result (docs/validation/2026-11-run2.md): 4 of 9 bugs detected without the fix's tests (4 of 5 checkable), 6 of 9 with them, no false alarms; seven earlier "verified" results are now honestly untested.**

| Task | What | Acceptance |
|---|---|---|
| A | Gate callers on the callee's changed lines; gate every changed statement, not any; skip comment/whitespace-only changes; skip callers that cannot be called | No result is "verified" unless an input reached every changed statement it claims; tqdm 4 and youtube-dl 5 (no fix tests) become unchecked/untested instead of quiet; existing tests still pass |
| B | Inputs from tests and from the edit: arguments passed through local variables, objects for parameters built from constructor calls in tests, edit literals and regex character classes spliced into examples | youtube-dl 10 and thefuck 7 get inputs that distinguish the versions; youtube-dl 1 and 3 detected without the fix tests |
| C | Harness: "without fix tests" mode on a synthetic base commit (headline number), and the source of each deciding input | Both numbers reported per run |
| D | Planted bugs for strings and regexes | js_to_json-style changes get a confidence score |
| E | Record the arguments callers pass to the edited function and reuse them as its inputs | tqdm 4's format_meter reached with total=None and a numeric unit_scale, or a stated reason why not |
| F | Re-run the nine bugs in both modes | A reviewer-checked comparison with run 1 |

**Sprint 5 design decisions (research reviewed 2026-11-14):**
- B, inputs: a static constant pool from the code and its tests plus a dynamic pool of values the changed
  function compares against at run time, reused with set probabilities instead of always (EvoSuite seeding:
  constant seeding alone raised branch coverage 57% to 62% at PConstant 0.5 on affected classes, with only minor
  mutation-score differences; Pynguin defaults: constant and dynamic seeding on, dynamic pool capped at 50). Reusing
  objects from existing tests also helped (Rojas, Fraser, Arcuri, STVR 2016,
  https://eprints.whiterose.ac.uk/101955/; https://pynguin.readthedocs.io/latest/api.html). Inference (our
  heuristics, not shown by the papers): values between an edit's old and new constants; for a regex edit, sampling
  strings from both regexes (Hypothesis from_regex, matching how the code calls them: match, search or fullmatch)
  and keeping the ones the two treat differently. Like shadow symbolic execution, this needs an input that already
  reaches the change, which is why Task A's gate comes first (Palikareva, Kuchta, Cadar, ICSE 2016,
  http://srg.doc.ic.ac.uk/files/papers/shadow-icse-16.pdf).
- D, planted bugs: mutmut's string operators (escape sequences kept, identical mutants dropped, split/rsplit only
  with maxsplit; https://raw.githubusercontent.com/boxed/mutmut/HEAD/src/mutmut/mutation/mutators.py) and a subset
  of MutRex's 13 regex operators (2.3% equivalent mutants over 33 regexes; Arcaini, Gargantini, Riccobene, Mutation
  2017, https://cs.unibg.it/gargantini/research/papers/mutrex_mutation17.pdf).
- E, caller arguments: test carving records the pre-state at the call and replays it (Elbaum et al., TSE 2009,
  carved suites found about as many faults as the system tests). Replay is fragile: 49 of 361 calls replayed in the
  Fuzzing Book's Python carver (https://www.fuzzingbook.org/html/Carver.html). Inference: a placeholder for values
  that cannot be stored, keeping the rest of the call, and reporting the replay rate.

## 3d. Sprints 6-8 (planned 2026-11-14 from validation run 2 and the open roadmap items)

**Method change: a held-out set.** Sprint 5 and 6 tune against the same nine bugs, which risks overfitting. Sprint 6
adds a second, held-out set of BugsInPy bugs from other projects, chosen by the researcher with the same criteria and
never used to tune the guard. Every later validation run reports both sets; the held-out number is the one for the
README.

**Sprint 6, input quality (from docs/validation/2026-11-run2.md, ranked by misses each would turn into detections):**

| Task | What | Evidence / target |
|---|---|---|
| 6.1 | Carved calls and callers' example calls as bases for edit inputs (and edit inputs for callers) | youtube-dl 1 without fix tests |
| 6.2 | Example files that import the function from its own module come first; resolve fixtures and `str.format` | thefuck 7 with fix tests; thefuck 1 |
| 6.3 | Splice edit literals into string arguments of constructed objects | thefuck 7 without fix tests (unverified) |
| 6.4 | Inputs aimed at the condition guarding a changed statement; a pool of library date formats | tqdm 4, youtube-dl 5 (least certain) |
| 6.5 | Skip callers that cannot be called (static and from earlier results in the session) | time and budget, no detections |
| 6.6 | A guarded "slowdown" result for timeouts only in the new code (never counted as a detection) | new evidence kind (youtube-dl 10) |
| 6.7 | Held-out corpus + validation run 3 on both sets | generalisation |

**Sprint 6.8, general runnability (added 2026-11-15 from validation run 3; reviewer-agreed ahead of Sprint 7).**
Run 3 left 8 of 10 held-out bugs unchecked: the guard could not run the code. Nothing in Sprint 7 can be measured
until it can. Success metric: the **unchecked share** on both sets first, detections second. All fixes are general;
fixtures are built from generic shapes, and no holdout bug number appears in commits or tests.

| Task | What | Class from run 3 |
|---|---|---|
| 6.8a | Allow writes during import and input setup but redirect them (scratch HOME/XDG_CACHE_HOME, repo cache dirs as scratch); keep blocking during the call | import blocked by a file write (black, tornado) |
| 6.8b | `bytes`/`bytearray`/`memoryview` input builders | no inputs for the signature |
| 6.8c | Build `self` as a last resort (`object.__new__` plus defaults, carved `self`, placeholders for required params); results labelled weaker | `self` cannot be built |
| 6.8d | Classify old-vs-old disagreement (addresses in repr, threads, time) and normalise; report "non-deterministic" with the cause | old code disagrees with itself |
| 6.8e | Diagnose, then feed unreached-line and guard info back into input generation (hardest, least certain) | inputs never reach the edit |
| 6.8f | New fresh held-out set (10 bugs, other projects, chosen before the fixes) and run 4 | the current holdout set has been seen |

**Sprint 7 order after review:** 6.8 first; then 7.4 (A2 throwaway cwd; acceptance includes "black imports" since a
cwd change alone does not stop an absolute-path write) and 7.2 (route correctness; a route is not "verified" when
every request returned the same early 4xx; reached N of M rule); then 7.1 (impact on the resolved graph, last, no
bearing on the unchecked rate). Django route diffing (7.5) and `/legacyguard:characterize` (7.7) wait for the
runnability and determinism fixes; contract tools (7.6) are independent and may run in parallel, split into
oasdiff and `makemigrations --check` first, squawk and buf optional. Unverified research claims (bwrap
`--tmp-overlay` flag and version, oasdiff JSON fields, `cp -c` behaviour) must be confirmed before building.

**7.2 decisions (2026-11-20, plan `docs/research/2026-11-sprint7-2-plan.md` section 0):** split into 7.2a (Flask
`.route` parser, decorator edits as code, route gates and early answers, factory apps) and 7.2b (deleted and renamed
handlers, which needs baseline routes in CI). "Reached N of M" counts changed statements, with request counts in the
text; decorator edits are their own `decorators_changed` kind (not in the signature hash); index introspection runs
under the OS sandbox with the worker's set-up. Follow-ups: "only compared inputs count" for functions and callers;
harvesting literal test-client `headers=` (header names only in printed text).

**7.2b done (2026-11-21, reviewer PASS round 2):** `baseline_routes` (SessionStart snapshot, `ci.run` introspects the
base); old-handler lookup baseline_routes -> routes -> old decorators (prefix caveat); delete targets gated on the old
body, rename targets on the new function's entry. Review round 1 added a rule: a deleted route passes only when the
edited code still routes the path (a handler that 404s for unknown ids matches the router's 404). 7.2 is complete;
next per 3d: 7.4 Part B, then 7.1.

**7.4 Part B done (2026-11-21, reviewer PASS round 3):** the session baseline's working folder is cloned once and
reused by the post-edit hook and Stop audit (stale key, fingerprint, flock, retired folders dropped at SessionStart
before the baseline rebuild and again after the ledger reset). `ci.run` stays per run. Next: 7.1.

**7.1 done (2026-11-22, reviewer PASS round 2):** the MCP `impact` tool, `/legacyguard:impact` and the session map
resolve callers through imports (`impact.compute(mode="resolved")`); pre_edit and prompt_context stay on names.
Bounded: a parse cache plus a 3 s budget per session-map build and 20 s for the tool and skill, falling back to names
with a note. Sprint 7 items left: 7.5 (Django routes), 7.6 (contract tools), 7.7 (`/legacyguard:characterize`).

**7.6 Part A done (2026-11-22):** plan `docs/research/2026-11-sprint7-6-plan.md` (reviewed in 3 rounds; user decisions
D1 oasdiff in PreToolUse with a 0.8 s cap and parser fallback, plus Stop and CI; D2 drift as a PostToolUse note and a
Stop finding; D3 Django in dev requirements; D4 no oasdiff in CI). `contract_tools`, oasdiff for the OpenAPI contract
file, Django `makemigrations --check` drift (new in the working tree only, no database). Later parts (plan section
10): B code-first OpenAPI (`app.openapi()` in both trees), C squawk, D buf. Sprint 7 items left: 7.6 B-D, 7.5, 7.7.

**7.6 Part B done (2026-11-26):** plan `docs/research/2026-11-sprint7-6b-plan.md` (reviewed in 3 rounds; user decisions
D1 FastAPI-style `app.openapi()` only, M1 block the Stop once, D10 a paused check restarts only on a cache-key change).
The app's generated spec is built in both trees by `runner/lg_openapi.py` (baseline twice, as a noise filter) and
diffed with oasdiff or the parser; PostToolUse wake, Stop finding, CI annotation. Catches a schema-only change (a model
field renamed) that no route or function diff sees. Sprint 7 items left: 7.6 C (squawk) and D (buf), 7.5, 7.7.

**7.6 Part C done (2026-11-26):** plan `docs/research/2026-11-sprint7-6c-plan.md` (reviewed in 3 rounds; user decisions
D8 one real-binary check, D7 `squawk-cli==2.74.0` in dev requirements and CI, D3 squawk's own break set). squawk
lints `.sql` migrations under `contracts.db` in PreToolUse (0.8 s cap), Stop and CI, with our own config and ignore
comments neutralised; its breaking rules add to the regex items, locking rules are notes; every failure falls back to
the regexes. Real binary run once: JSON and positions confirmed, about 5 ms per run. Sprint 7 items left: 7.6 D (buf),
7.5, 7.7. Follow-ups: a squawk veto of regex hits in comments and strings (D2 c); a version-gated short list of opt-in
rules (D9).

**7.6 Part D done (2026-11-26):** plan `docs/research/2026-11-sprint7-6d-plan.md` (reviewed in 3 rounds; user decisions
D8 one real-binary check, D7 a pinned, checksum-verified buf in CI, D1 Stop and CI only). `buf breaking` compares the
`.proto` files under the new `contracts.proto` folder, copied into a temp folder with our own `buf.yaml` on each side,
no network, the OS sandbox when available. FILE category by default. 7.6 (contract tools) is complete. Sprint 7 items
left: 7.5 (Django routes), 7.7 (`/legacyguard:characterize`). Follow-ups: PreToolUse for buf (measured cost passed the
gate); a proto parser fallback (D9); the module layout from a project `buf.yaml` (D3 b).

**7.5 done (2026-11-29):** plan `docs/research/2026-11-sprint7-5-plan.md` (reviewed in 4 rounds; user decisions D2
block the database in every Django process, D15 all frameworks, D10 plain Django only). Django URLconf routes are
indexed (CBV methods, converters, includes), diffed through Django's test client with `DEBUG=False`, the database
blocked ("needs a database") and CSRF randomness seeded; urls.py edits target the baseline rows they change. Sprint 7
item left: 7.7 (`/legacyguard:characterize`). Follow-ups: 7.5b DRF ViewSets (the user allowed installing
`djangorestframework`); a test-database mode so database views can be compared; a real Django project (D16).

**D16 (2026-11-29):** 7.5 on wagtail/bakerydemo (Django 6.0): indexing and setup hold up (646 rows in 3.05 s), but no
edit was checked, and a root urls.py with `urlpatterns +=` disables the urls.py checks and gives false "verified"
routes. Fixed the same day (CLAUDE.md "Fix after 7.5 (URLconf reading)"). See `docs/validation/2026-11-d16-bakerydemo.md`.

**7.7 done (2026-11-30):** plan `docs/research/2026-11-sprint7-7-plan.md` (reviewed in 4 rounds; user decisions
D1-D12 as recommended). `/legacyguard:characterize <file[::qualname]>` writes plain pytest characterization tests from
the diff's inputs: three cold runs (one frozen, two on the real clock with fresh hash seeds) must agree, cases that
read randomness or the clock with a low-entropy result are dropped, cases are chosen by outcome class and then by
planted-bug kills, and the file is verified under the sandbox before it replaces the old one. Pin now shares its test
writer. Sprint 7 is complete. Follow-ups: 7.5b DRF ViewSets; condition guard values as characterize inputs (a boundary
like `x < 100` gets no input 100 today); a real-project check of characterize.

**7.7 real-project check, day 1 (2026-12-02):** arrow 1.4.0, plan `docs/research/2026-12-sprint7-7-realcheck-plan.md`
(PASS round 3), results `docs/validation/2026-12-sprint7-7-arrow.md` (PASS round 2). Safe, fast and stable, but the
written tests caught 2 of 8 planted bugs (arrow's own suite 6 of 8). Bugs to fix in a later build (user decides): F1
`@overload` stubs, F2 whole-file 6-function cap and "(time)" label, F5 `/legacyguard:index` under pytest-cov addopts
(also F6: it rewrites tracked `junit.xml`), F7 classmethod mutants. Limits: F3 whole-file run drops per-method blocks,
F4 harvested pickled `self` crowds out method inputs, F8-F11. D3 (the user's real `!` run, 2026-12-02) matched the driver's runs byte for byte; final integrity checks passed. Pending: D4 (later day).
**Fixes after the arrow check (2026-12-03):** plan `docs/research/2026-12-sprint7-7-fixes-plan.md` (PASS round 2,
D1-D10 (a)); F1, F2, F3 note, F5/F6, F7 built, build review PASS round 1; a fresh-clone re-check on arrow shows each
failure gone. Optional follow-ups: timeout for the `cov_flag` probe, `tree_state` fail-open, `pytest.toml` addopts.

**7.5b done (2026-11-30):** plan `docs/research/2026-11-sprint7-5b-plan.md` (reviewed in 4 rounds; user decisions
D1-D14 and D9b as recommended). DRF 3.18.3 is pinned in `requirements-dev.txt`. ViewSet, `@api_view` and APIView routes
are indexed and diffed; class-attribute edits (`permission_classes`, serializer `Meta`) target routes but never read
verified; removed `router.register` calls and changed `@action`s are static breaks, with unclear router ownership giving
a note only. Follow-ups: a real DRF project check (D14), a test-database mode (most DRF routes need a database).
**D14 done (2026-12-03):** tacticalrmm (`docs/validation/2026-12-03-drf-tacticalrmm.md`): 336 of 342 rows in the project,
K5/K6 breaks correct, no false alarm, 0 of 15 raise edits detected (401 before the handler, F1 log FileHandler refused at
setup, F2 Celery's cwd on `sys.path`). **F1 and F2 fixed** the same day (plan
`docs/research/2026-12-03-f1-f2-django-setup-plan.md`); rerun: index as shipped, 3 of 15 raise edits differ on weak inputs.

**Sprint 7, open roadmap items that need no new research:** C5 contract tools (oasdiff, squawk, `makemigrations
--check`, buf when present); D3 `/legacyguard:characterize`; C3 Django route diffing; A2 layer 3 (throwaway copy-on-write working folder); route-diff
validation on the FastAPI and Flask apps picked in run 1's research.

**Sprint 8, larger items:** A3 the per-project daemon; C1 recorded answers from the project's test database
(record and replay within a rolled-back transaction, C2).

**Deferred, with reason:** E2 (TypeScript) stays out of scope until the Python results on the held-out set are
stable; depth in Python is the product's claim.

## 3e. Next phase: multi-language behavioural checks with assurance (planned 2026-12-03)

Status: proposal, nothing built. Full reasoning and sources: [research plan v1](research/2026-12-03-research-plan-v1.md);
build order and fixed contracts: [build order v1](research/2026-12-03-build-order-v1.md). One milestone at a time with
`/sprint-loop`, each with its own `docs/research/<date>-<M>-plan.md`; no milestone starts before the previous gate passes.

| Milestone | What | Gate / accept |
|---|---|---|
| M0 | Baseline freeze: re-run tuning set and held-out set 2 on main; results schema version, empty per-function `assurance` field in `tools/validate.py` | verdicts match run 4 plus later fixes, or each change explained  **Done 2026-12-03:** [baseline](validation/2026-12-03-m0-baseline.md); held-out set 2 unchanged (8 of 9 unchecked) |
| M1 | `legacyguard/lang/` adapter seam, Python only | suite unchanged; a second fake adapter registers  **Done 2026-12-03:** [plan](research/2026-12-03-m1-plan.md); `tests/test_lang_adapters.py` |
| M2 | Recipes (SplitMix64, replay, shrink), harness contract, `harness_request`/`submit_harness` | scripted author turns "no inputs" fixtures into DIFFERENT/VERIFIED  **Done 2026-12-03:** [plan](research/2026-12-03-m2-plan.md); `tests/test_recipes.py`, `tests/test_harness.py` |
| M3 | `guardlib/assurance.py`: G, M, Good-Turing U, 3/n, verdict lattice | hand-computed estimator tests; no VERIFIED without G **Done 2026-12-04:** [plan](research/2026-12-04-m3-plan.md); `tests/test_assurance.py` |
| M4 | Python validation, **decision gate** | unchecked share on held-out set 2 clearly below run 4's 8/9, no new type-C false alarms **Failed 2026-12-07** ([M4](validation/2026-12-07-m4.md): 8 of 9). **M4b passed 2026-12-12** ([plan](research/2026-12-12-m4b-plan.md), [results](validation/2026-12-12-m4b.md)): held-out set 3, scripted v2, 4 of 8 unchecked (limit 4), no type-C DIFFERENT; Claude column 1 of 8 |
| M4b mined set | 27 fresh Python bugs, reported apart | **run 2026-12-16** ([results](validation/2026-12-16-mined-results.md)): 7 found by the rule (4 show the bug, 1 false alarm, since fixed), 6 missed, 14 unchecked. Biggest gap: objects the guard cannot build. Claude-written harnesses not measured on it |
| Live replay | the project's own tests run on old and new code, each call into an edited function compared in place | **built 2026-12-17** ([results](validation/2026-12-17-live-replay-results.md)): 49 fresh bugs, 16 found (9 without it), 14 missed (10), 19 unchecked (30); 1 false alarm in 152 edited functions, since fixed. Deeper variations (2026-12-17, [results](validation/2026-12-17-deeper-variations-results.md)): on 46 new fresh bugs 24 found (previous guard 23), 14 missed, 8 unchecked, 2 false alarms in 139. Next: passes on live calls that never take the bug's path, values derived from tree paths |
| M5-M6 | TypeScript/JavaScript runner, then Go | same verdict kinds as the Python fixtures **M5 built 2026-12-14** ([plan](research/2026-12-13-m5-plan.md)): fixtures give DIFFERENT, VERIFIED, untested (reach, block), BROKEN. First real project (ufo, a tuning project): 3 of 65 behaviour-changing commits found at first, 54 after fixes, 7 wrongly verified ([results](validation/2026-12-16-m5-ufo.md)). **Held-out project (tinycolor): 9 of 20 found, 6 quiet, 5 unchecked** ([results](validation/2026-12-16-m5-holdout-tinycolor.md)). Own vitest and jest tests run since 2026-12-23 ([results](validation/2026-12-23-ts-own-tests.md)). **Second held-out project (class-validator): 4 of 26 found, 20 unchecked** ([results](validation/2026-12-23-m5-holdout2-class-validator.md)). Live replay for TypeScript built after it ([results](validation/2026-12-23-ts-live-replay.md), not clean: 14 of 26). **Third held-out project (express-validator): 33 of 57 found, 13 quiet, 11 unchecked** ([results](validation/2026-12-24-m5-holdout3-express-validator.md)). **Fourth held-out project (htmlparser2): 31 of 58 found, 10 quiet, 17 unchecked, 25 harmless alarms in 222 edited functions** ([results](validation/2026-12-28-m5-holdout4-htmlparser2.md)). M6 (Go) not started: needs Go installed |
| M7-M9 | RegBench-X, experiments and preprint, in-the-loop study | see the build order |

Open before M1 (the user decides): language order, API key or cluster model for CI/experiments, method name, hours per
week, faculty co-author at M4.
Answered 2026-12-03: TypeScript first; CI/experiment author likely the cluster model (access pending); name open
(working: LegacyGuard tool, CADS method); hours not given; co-author being sought.

## 3f. Where we are (reviewed 2026-12-29)

**Plan against record** ([build order](research/2026-12-03-build-order-v1.md), started 2026-12-03; planned effort was a guess for the user plus Claude Code):

| Milestone | Planned | Actually | State |
|---|---|---|---|
| Before the plan: sprints 1 to 7 (Python tool, API routes, contracts, CI) | not planned in weeks | 2026-11-06 to 2026-12-03 | done |
| M0 to M3: baseline, language adapter, input writer (harness), confidence ratings | 7 to 9 weeks | 2026-12-03 to 12-04 | done for Python |
| M4: Python gate | 2 weeks | 2026-12-04 to 12-12 | failed once (8 of 9 unchecked), then passed exactly at its limit (4 of 8) |
| M5: TypeScript/JavaScript | 4 to 5 weeks | 2026-12-13 to 12-24 | built; four held-out projects run; alarm target missed, confidence ratings not built for it |
| Not in the plan: live replay (Python 12-17, TypeScript 12-23), 122 mined Python bugs | none | 2026-12-16 to 12-23 | done |
| M6: Go | 3 to 4 weeks | | not started, Go is not installed |
| M7: benchmark (RegBench-X) | 3 to 4 weeks | | cases exist, no common manifest |
| M8: experiments and preprint | 4 weeks | | not started |
| M9: study with an agent in the loop (stretch) | 3 to 4 weeks | | not started |

By planned effort 13 to 16 of 20 to 24 weeks are done if Go is left out (about two thirds), of 23 to 28 with Go (a bit more than half). In
calendar time that took three weeks. **The rest will not go that fast:** building was the part Claude Code speeds up; experiments wait for a
model, a paper for people.

**What the paper promised, and what exists** ([contributions](research/2026-12-03-research-plan-v1.md), section 3):

| | Promise | State |
|---|---|---|
| C1 | the agent writes an input generator, not tests | built for both languages; measured with a real model on 17 Python bugs only |
| C2 | a pass says how sure it is, and that rating predicts misses | ratings built for Python only; whether they predict misses was never tested. The data for Python exists |
| C3 | the same design in several languages | Python and TypeScript; no Go |
| C4 | an intended change can be limited by a scope | built for Python (2026-12-29); TypeScript has no declared changes yet; not compared with a model's judgement (RQ5) |
| C5 | a public benchmark | Python: 158 bugs, 43 harmless edits (goal 60). TypeScript: 161 held-out commits that change behaviour, 190 that show none. No single manifest, no harmless edits made by tools for TypeScript |

**The open question for the paper:** most of the recent gains came from live replay, which runs the project's own tests on both versions. The plan lists that idea
as a *baseline* (8.3, RealDiff). C1 and C2 have to show something beyond it, or the paper's claim has to change. This has to be
answered with an experiment before writing, not after.

**Against the targets in section 4:**

| Target | Python | TypeScript: express-validator | TypeScript: htmlparser2 (latest, clean) |
|---|---|---|---|
| Found, of those checked: over 70% | 24 of 38 (63%), mined set 3 | 33 of 46 (72%); 25 of 46 (54%) if only the main change counts | 31 of 41 (76%); 21 of 41 (51%) if only the main change counts |
| False alarms on harmless edits: under 5% | 2 of 139 functions (1.4%) | 5 of 34 functions (15%), all from true but harmless internal differences: **missed**. Fixed 2026-12-28 ([results](validation/2026-12-28-ts-harmless-alarms.md)): 0 of 34 on the same project, which is not a clean number | 25 of 222 functions (11%): **missed**, the fix did not carry over |
| Not checked: under 30% | 8 of 46 (17%) | 11 of 57 (19%) | 17 of 58 (29%) |
| 95% of checks under 10 s | 33 s per bug (several functions each): **missed** | 8.4 s per file | 14.1 s per file: **missed** |
| SWE-bench patches (PatchDiff style) | not started | not planned | not planned |

Different projects and rules, one run each: read them as a position, not as a comparison between languages. The Django time was never measured.

**What is left, in order.** Dates are Claude's estimate from the pace so far, not a promise; the venue dates were read on the official pages on 2026-12-29.

| By | Step | Done when | Needs the user |
|---|---|---|---|
| 2027-01-08 | A. Finish the tool: ES5 fault, private-field alarms, table entries as inputs, confidence ratings for TypeScript, scope for `declare_change` (C4) | one new held-out TypeScript project with harmless alarms below 5% | no |
| 2027-01-15 | B. **Freeze the tool.** No new features after this, faults only | the frozen commit is named here | no |
| 2027-01-22 | C. M7: one manifest over all cases, at least 17 more harmless Python edits, harmless edits made by tools for TypeScript, held-out part marked | every case reruns from its entry | disk space (12 GB free) |
| 2027-01-31 | D. Experiments without a model: found and false alarms with confidence intervals, do the ratings predict misses (RQ3), time (RQ4), against "only the project's tests" and "trace comparison only", parts switched off one by one | the tables exist; the open question above is answered | no |
| 2027-01-31 | **Decision: which claim, which venue** | written here | **yes** |
| 2027-02-14 | E. Experiments with a model: input writer (RQ2), scope against a model's judgement (RQ5), same or fresh author (RQ6) | 3 runs each | **model access** (cluster or API key), by the end of January |
| 2027-03-10 | F. Paper, figures, artifact, preprint | submitted | **co-author, method name, own writing and review** |

**Venues:** AIware 2027 paper 26 February (8 pages); **ASE 2027** abstract 4 March, paper 10 March; ICSE 2028 abstract 23 June, paper 30 June. ASE answers on
10 June, before the ICSE date, so ASE first and ICSE as the fallback fit together. ISSTA 2027 (11 January) is too early.

**Without model access** the fallback of the research plan holds in part: a paper on C2 and the benchmark in two languages, without RQ2, RQ5 and RQ6.

**Left out until after the preprint:** Go (M6), JSX/TSX, Express and Fastify routes, the study in the loop (M9), a database mode for Django, the 10-second target.

**Largest risk, as the plan said: scope creep.** The last three days with commits (23, 24 and 28 December) all went into measuring and repairing TypeScript. Each new project showed
new gaps, and it will go on doing so. The freeze in step B is there to stop that.

## 4. Success metrics to publish

- Detection rate on BugsInPy reversals and on mutants (target: >70% for functions that can be checked).
- False-positive rate on behavior-preserving refactors (target: <5%, following the Google guidance).
- Share of changed functions that come out `untested` (target: from today's majority on backends to <30%).
- p95 latency from edit to verdict (target: <10 s on a mid-size Django app).
- PatchDiff-style replication: run the guard on SWE-bench Verified agent patches against gold patches and
  measure how many of the ~30% divergent patches [R3] it flags.

## References

Papers
- [R1] [Regression verification](https://consensus.app/papers/details/w:78722482-7b29-450d-ac17-d91f00843e15/?utm_source=claude_code). Godlin & Strichman, DAC 2009.
- [R1b] [Partial Contracts Suffice: Sound, LLM-Inferred Regression Verification](https://consensus.app/papers/details/w:ca15361f-5f93-4192-b672-5ffc6a571af6/?utm_source=claude_code). Charalambous et al., 2026 (preprint).
- [R2] [CoverUp: Effective High Coverage Test Generation for Python](https://consensus.app/papers/details/w:42572836-a856-4581-a9f3-2d85fd3d8e24/?utm_source=claude_code). Pizzorno & Berger, FSE 2025.
- [R3] [Are "Solved Issues" in SWE-bench Really Solved Correctly?](https://consensus.app/papers/details/w:5bcaa0cc-bfec-423b-a41e-dd92ae95fd32/?utm_source=claude_code). Wang et al., ICSE 2026 (PatchDiff).
- [R4] [Shadow of a doubt](https://consensus.app/papers/details/w:a4fda703-a868-4246-bf3e-f3165d06a5e9/?utm_source=claude_code). Palikareva, Kuchta & Cadar, ICSE 2016.
- [R5] [Shadow Symbolic Execution for Testing Software Patches](https://consensus.app/papers/details/w:bb539aa4-21b9-40f8-b3a7-2b09850a4446/?utm_source=claude_code). Kuchta et al., TOSEM 2018.
- [R6] [Can LLMs Transform Natural Language Intent into Formal Method Postconditions?](https://consensus.app/papers/details/w:22affa87-df13-47f9-99a2-1079c6bdeb54/?utm_source=claude_code). Endres et al., FSE 2024.
- [R6b] [Talk is Cheap, Logic is Hard: Benchmarking LLMs on Post-Condition Formalization](https://consensus.app/papers/details/w:7131d8ab-9d1d-42e1-88ac-45f427ab6382/?utm_source=claude_code). Prasetya et al., 2026 (preprint).
- [R7] [Mutation-Guided LLM-based Test Generation at Meta](https://consensus.app/papers/details/w:686bec44-33f1-4dca-a38e-971f76a3e651/?utm_source=claude_code). Harman et al., FSE 2025.
- [R8] [Mutation-Guided Unit Test Generation With a Large Language Model](https://consensus.app/papers/details/w:3b815094-d632-40be-973b-8c3833c0b672/?utm_source=claude_code). Wang et al., TSE 2026.
- [R9] [BugsInPy](https://consensus.app/papers/details/w:60eb91aa-b82d-47ce-a35b-65b53927376e/?utm_source=claude_code). Widyasari et al., FSE 2020.
- [R10] [PyBugHive](https://consensus.app/papers/details/w:be0037b3-1dad-4948-9a35-49b7021e1c15/?utm_source=claude_code). Antal et al., IEEE Access 2024.
- [R11] [PyCG: Practical Call Graph Generation in Python](https://consensus.app/papers/details/w:e8bdd6a7-3a57-4370-b2b0-616eb765e982/?utm_source=claude_code). Salis et al., ICSE 2021.
- [R12] [InferCG: Python Call Graphs via Static Analysis and LLMs](https://consensus.app/papers/details/w:942a7906-e384-4235-921f-68aa884d6e43/?utm_source=claude_code). Xiang et al., TOSEM 2026.
- [R13] [Practical regression test selection with dynamic file dependencies (Ekstazi)](https://consensus.app/papers/details/w:16a8b303-b613-43bb-9691-096592adec2a/?utm_source=claude_code). Gligoric et al., ISSTA 2015.
- [R14] [The Patchwork Problem in LLM-Generated Code](https://consensus.app/papers/details/w:4f93c48b-72c3-40c9-8fba-18366362fc34/?utm_source=claude_code). Mothukuri et al., 2026 (preprint). Structural incoherence that evades tests; supports C5 and B7.
- Sadowski et al., "Lessons from Building Static Analysis Tools at Google", CACM 2018 (the ~10% false-positive threshold).
- M. Feathers, *Working Effectively with Legacy Code* (characterization tests).

Tools and posts
- [W1] Diffy: [Twitter engineering blog](https://blog.x.com/engineering/en_us/a/2015/diffy-testing-services-without-writing-tests), [repo](https://github.com/twitter-archive/diffy)
- [W2] CrossHair `diffbehavior`: [docs](https://crosshair.readthedocs.io/en/stable/diff_behavior.html), [false "same" report](https://www.github.com/pschanely/CrossHair/discussions/193)
- [W3] [PEP 578: Runtime Audit Hooks](https://peps.python.org/pep-0578/) (explicitly not a sandbox)
- [W4] [Hypothesis Ghostwriter `--equivalent`](https://hypothesis.readthedocs.io/en/latest/ghostwriter.html)
- [W5] [MonkeyType (Instagram)](https://instagram-engineering.com/let-your-code-type-hint-itself-introducing-open-source-monkeytype-a855c7284881)
- [W6] [Claude Code hooks reference](https://code.claude.com/docs/en/hooks) (`asyncRewake`)
- Schemathesis, oasdiff, buf, squawk, pytest-testmon, mutmut, time-machine, VCR.py: see each project's docs.
