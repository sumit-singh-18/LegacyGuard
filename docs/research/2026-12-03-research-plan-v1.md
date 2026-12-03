# LegacyGuard research plan v1: calibrated, multi-language behavioral checks for coding-agent edits

Draft of 2026-12-03, for review by Savi before anything is committed. Two people: Savi and Claude.
Nothing here is built. Section 10 is the build order for Claude Code; its condensed form, with the fixed
contracts, is [build order v1](2026-12-03-build-order-v1.md). Every claim about prior work has a source in
section 14; the claims marked **[verify]** must be checked again before they appear in a paper.

---

## 0. How to use this document

- **Savi:** read sections 1 to 4 for the idea, 8 for how we will prove it, 10 for the work, 12 for what can go wrong.
- **Claude Code:** work one milestone of section 10 at a time, with the repo's `sprint-loop` skill (researcher,
  implementer, reviewer). Before each milestone, write its own plan file in `docs/research/` and get it reviewed.
  Do not start a milestone whose decision gate (section 10) has not passed. Do not change thresholds after seeing
  held-out results (section 8.6).
- Numbers in this plan that are guesses are marked *(guess)*. Thresholds are starting values, tuned only on the
  tuning set.

---

## 1. The problem and the thesis

Coding agents edit code faster than anyone checks it. Tests catch what they were written to catch; the rest goes
through. On SWE-bench Verified, 29.6% of test-passing agent patches behave differently from the developer's fix
(PatchDiff, ICSE 2026). Agents are also much weaker outside Python (Multi-SWE-bench), and most agent work is in
JavaScript and TypeScript (SWE-PolyBench). So the need is largest where the tooling is thinnest.

Three questions an agent (and the developer behind it) needs answered after each edit, **within seconds**:

1. **Did this edit change what the code does?** If yes, show the input and both results.
2. **If no difference was found, how much does that "no" mean?** Today every tool says "no difference found" with
   no measure of how hard it looked.
3. **Was the change intended?** The agent knows what it meant to change; that intent should be checkable.

**Thesis.** A tool can answer all three, for several languages, inside the agent loop, by combining:
(a) a language-neutral core that runs old and new code on the same inputs;
(b) input generators written by the agent but **validated and sampled by the tool**, so that the agent supplies
domain knowledge (how to build valid objects) while the tool keeps control of the verdict;
(c) a verdict that carries **three independent pieces of evidence**: every changed statement was reached, planted
bugs on the changed lines were caught, and a statistical estimate of how much unexplored behavior remains;
(d) intent declared as executable code (examples plus a scope predicate), not prose.

---

## 2. What exists, and the gap

| System | Languages | Where / speed | Inputs beyond existing tests | Mechanical "reached the change" gate | Confidence for "no difference" | Executable intent |
|---|---|---|---|---|---|---|
| RealDiff (2026, open source) | 6 (.NET, Java, Node/TS, Go, Rust, Python) | CI | No: runs existing tests on both revisions | No | No (learns noise) | No |
| Testora (ICSE 2026) | Python | CI, ~12 min/PR | LLM tests | No | No | No (LLM reads PR text) |
| DiffTestGen (2026 preprint) | Python | CI, ~16 min/PR | LLM tests, change-directed | Coverage target, not a pass gate | No | No (uses Testora's classifier) |
| ORION (2026 preprint) | Python | CI, ~15 min/PR | LLM tests from structured oracles | No | No | Partly (JSON oracle from PR text) |
| PatchGuru (2026 preprint) | Python | CI, ~9 min/PR | LLM drivers | No | No | Yes (spec inferred from PR text) |
| ChangeGuard (2024/25 preprint) | Python | offline | Learning-guided execution | No | No | No |
| Keploy | any (network level) | record/replay | Recorded traffic | No | No | No |
| Diffblue Testing Agent (2026) | Java, Python | CI/batch | Generated tests of current behavior | n/a | n/a | No |
| TDAD (2026 preprint) | Python | in loop | No: selects existing tests | No | No | No |
| **LegacyGuard today** | Python | in loop, seconds | Yes (harvested, generated, carved) | **Yes** | Mutation score only | Examples only (`declare_change`) |
| **This plan** | Python, TS/JS, Go (Java later) | in loop + CI | Yes, plus agent-written generators | Yes | Yes, three signals, calibrated | Examples + scope predicate |

**The gap, stated carefully.** In our search we found no system that does all six columns. Pieces exist:
multi-language comparison on existing tests (RealDiff), LLM-written change-directed tests (Testora, DiffTestGen,
ORION, PatchGuru, all Python and all in CI), residual-risk estimation for fuzzing (STADS; Lee and Böhme, ICSE 2026),
and mutation-guided generation (Meta's ACH). **[verify]** before the paper: re-search for "residual risk" or
"statistical guarantee" applied to differential or regression testing of code changes; re-check RealDiff's README
(we read only a Hacker News summary and a news summary; the GitHub page refused our fetches).

---

## 3. Contributions (what a paper would claim)

- **C1. Generator-harness differential testing.** The agent writes a *generator* (a function from a seeded random
  source to an input), not fixed tests. The tool validates it on the old code first, samples it, and runs old,
  old again and new on the same samples. Because inputs come from a seeded "choice sequence", the tool can
  reproduce, compare and **shrink** a counterexample in any language without knowing that language's values.
- **C2. An assurance-carrying verdict.** "No difference" comes with (i) the reach gate, (ii) the planted-bug score
  on changed lines, (iii) a species-discovery estimate of unseen behavior in the changed region and a rule-of-three
  bound, all relative to the generator. We test empirically whether these signals predict missed regressions
  (calibration), which no prior regression-detection paper reports.
- **C3. A language-neutral architecture** (runner protocol, change-region probes, recipe-based PRNG, tree-sitter
  change detection and mutants) with runners for Python, TypeScript/JavaScript and Go, running in seconds.
- **C4. Executable intent in the loop.** `declare_change` gains a scope predicate in the target language, so
  differences inside the declared scope are "intended" and outside it are regressions.
- **C5. RegBench-X**, a benchmark of regressions, intended changes and behavior-preserving changes in Python,
  TS/JS and Go, plus an empirical study (section 8), including one new question: **does the agent that made an edit
  write weaker checks for its own edit than a fresh agent does?**

The paper does not depend on every contribution landing. C1 + C2 on Python alone is a publishable core (section 12).

---

## 4. The algorithm: change-anchored differential sampling (CADS)

### 4.1 Terms

- **OLD**: the session baseline (or a PR's merge base). **NEW**: the working tree.
- **Target** `t`: a changed function or method (from the symbol diff), or a caller of one.
- **Changed statements** `C_old(t)`, `C_new(t)`: statements the edit changed, in each version (today's "gates").
- **Recipe** `r`: the sequence of values a generator drew from the tool's random source. A recipe is the identity
  of an input in every language.
- **Run** `R(tree, t, r)`: outcome kind (return, raise, timeout, blocked), canonical value, observed state, I/O
  events, and which change-region probes fired.
- **Compared sample**: a recipe where OLD-A and OLD-B agree (noise filter, as today) and setup succeeded in both
  trees.

### 4.2 Pipeline per edit

```
edit lands ──► symbol diff (tree-sitter, per language) ──► targets: changed fns, callers (≤2 hops), routes
          ──► Tier 0: static checks (contracts, test integrity, frozen)        [exists; extend to new languages]
          ──► Tier 1: project tests that reach the change, OLD vs NEW           [exists for Python; new runners]
          ──► Tier 2: generator harness for each target not fully reached
                 ├─ harness exists and still valid? reuse
                 └─ else ask the agent (MCP: harness_request / submit_harness), validate on OLD, repair loop
          ──► sample recipes ─► run OLD-A, OLD-B, NEW (sandboxed, deterministic) ─► compare
          ──► difference? confirm ─► shrink recipe ─► intent check ─► wake the agent
          ──► no difference? gate ─► feedback rounds for unreached statements ─► planted bugs ─► estimators
          ──► verdict with evidence ─► ledger, report, CI annotation
```

### 4.3 The harness contract (same shape in every language)

A harness is one file per target, written in the target's language, stored at
`.legacyguard/harnesses/<lang>/<target-key>.<ext>`. It must export:

| Export | Required | Meaning |
|---|---|---|
| `TARGET` | yes | `"path/to/file.ext::Qualified.name"` |
| `generate(rng)` | yes | Draws an input from `rng` only (no other randomness, clock, I/O). Returns a plain record of arguments, and may build project objects |
| `examples()` | no | A short list of fixed records (boundaries the agent believes matter) |
| `call(args)` | yes | Calls the target and returns its result (and, for methods, the receiver) |
| `observe(result, args)` | no | Extra state to compare: mutated arguments, receiver fields, calls made to fakes |
| `fakes` | no | Test doubles for databases, HTTP clients, clocks: the same fakes in both trees; the calls they receive become part of the compared output (the language-neutral form of today's `lg_stubs`) |

The harness file is **identical** for OLD and NEW; the runner resolves its imports against each tree. The tool
owns `rng`. Example, TypeScript:

```ts
// .legacyguard/harnesses/ts/src__pricing.ts__lateFee.ts
import type { Rng } from "legacyguard-harness";
import { lateFee } from "@tree/src/pricing";        // "@tree" resolves to OLD or NEW per run
export const TARGET = "src/pricing.ts::lateFee";
export function generate(rng: Rng) {
  return { days: rng.int(-3, 60), balance: rng.decimal(0, 10_000, 2) };
}
export function examples() { return [{ days: 5, balance: 5 }, { days: 6, balance: 0 }]; }
export function call(a: { days: number; balance: number }) { return lateFee(a.days, a.balance); }
```

Go (the runner writes it into the package directory of a throwaway copy, as `lg_harness_test.go`, so unexported
functions are reachable):

```go
// TARGET: internal/billing/fees.go::LateFee
func lgGenerate(r *lgrand.Rng) map[string]any { return map[string]any{"days": r.Int(-3, 60), "balance": r.Decimal(0, 10000, 2)} }
func lgCall(a map[string]any) any { return LateFee(a["days"].(int), a["balance"].(float64)) }
```

Python keeps today's engine for plain functions; the harness is used only where today's inputs do not reach.

### 4.4 The random source: recipes and shrinking

- `rng` is a SplitMix64 stream *(any small, fully specified PRNG works; the point is identical output in every
  runtime)*, with one tiny library per runtime: `int(lo,hi)`, `decimal(lo,hi,places)`, `float(lo,hi)`, `bool(p)`,
  `choice(list)`, `string(alphabet,min,max)`, `bytes(min,max)`, `list(gen,min,max)`, `maybe(gen,p)`.
- **Every draw is logged** as a (kind, bounds, value) entry. The log is the recipe.
- **Constant seeding** (EvoSuite/Pynguin idea, already used by Sprint 5): with probability 0.2 *(guess)* an `int`,
  `decimal` or `string` draw returns a literal from the changed lines, or that literal ±1 or with one edit,
  clamped to the requested bounds. The edit's own constants then appear far more often than by chance.
- **Replay**: given a recipe, `rng` returns the logged values in order (clamped to the requested bounds), then
  fresh values when the log runs out. This is the "choice sequence" model of Hypothesis (MacIver and Donaldson,
  ECOOP 2020), and it is what makes shrinking language-neutral.
- **Shrinking a counterexample**: try, in order, deleting log entries, moving numbers toward 0 or the low bound,
  shortening strings and lists, and keep any change after which OLD-A = OLD-B ≠ NEW still holds, up to a time
  budget. The tool never needs to understand the values.

### 4.5 Getting a harness: request, validate, repair

1. **Request.** When a target is not fully reached by Tiers 1 and 2's existing harness, the post-edit hook does not
   guess. It returns (Python) or wakes the agent with a short request; the agent calls MCP
   `harness_request(target)`, which returns: the target's OLD and NEW source, the changed statements, the guard chain
   in front of each (today's `feedback.diagnose`, made language-neutral in 4.7), constructor and call-site examples
   from the repo (today's `examples.py`), the language template, and the rules above.
2. **Submit.** The agent calls `submit_harness(target, code)`. The tool validates synchronously, **on OLD only**:
   - compiles or imports (with a time limit);
   - `generate` is deterministic: the same seed gives the same recipe and the same canonical args, twice;
   - validity: at least 70% *(guess)* of 50 samples finish setup on OLD without an exception from the harness
     itself (exceptions from the target are fine: they are outcomes);
   - reach: which changed statements of OLD the samples reached (probes, 4.6).
   It returns a structured report: compile errors, invalid-sample examples, reached and unreached statements with
   their guard chains, and the values the guard operands took (value profile, 4.7).
3. **Repair.** At most 3 *(guess)* submissions per target per edit; then the target is "untestable: no valid
   harness", with the last report. (OSS-Fuzz-gen, CoverUp, TestART and YATE all show compile-and-coverage feedback
   loops raise success; we cap rounds because TestART reports repair loops that repeat themselves.)
4. **Reuse.** A harness is stored with the OLD code hash of its target and its validity stats. On later edits it is
   reused while it still compiles; it is re-validated, not rewritten.
5. **Fresh author option.** Config `harness_author: session | fresh`. `fresh` asks a subagent with no view of the
   edit's reasoning to write the harness from OLD code and the changed-line list only. RQ6 compares the two.

The agent never decides a verdict. It only supplies a generator; the tool samples, runs and judges.

### 4.6 Running: three runs, determinism, change-region probes

- **Three runs per recipe**, as today: OLD-A, OLD-B (noise filter: drop the recipe if they disagree, with the
  cause classified as today), NEW. All three use the same recipe, a frozen clock and seeded randomness where the
  runtime allows (section 6), inside the OS sandbox with a throwaway working folder (exists).
- **Change-region probes** (language-neutral reach measurement). In the throwaway copy only, insert a probe call
  `__lg_hit(id)` before each changed statement and at the start of each arm of each guard in the guard chain, using
  tree-sitter statement boundaries. Probes record per-recipe hits and are reset between recipes. This gives per-input
  reach in compiled languages without whole-program coverage tools. RealDiff also rewrites Go and Rust sources
  into build caches, which suggests the approach is workable. Fallback if a probe insertion does not compile:
  per-process coverage (`go test -coverprofile`, V8 coverage), which gives reach per run, not per recipe.
- **Comparison**: canonical value of the result, the receiver, mutated arguments, `observe()` output, and calls to
  fakes, through a canonical JSON encoder per runtime (type tags, sorted keys, float repr, NaN and infinities,
  cycles marked, sizes capped), with today's `lg_codec` rules (pid masking, float noise) ported.

### 4.7 Feedback for unreached statements

When the gate is not met, the next request to the agent says, per unreached statement: its guard chain (the
conditions that must hold, from the language's tree-sitter tree, as `feedback.diagnose` does with Python's `ast`),
the best sample so far (the one whose probes got furthest along the chain), and the **values the guard operands
took** in the samples (a value profile, in the spirit of branch distance in search-based testing). This is the
execution feedback that Mokav, CoverUp and DiffTestGen show is what makes LLM test generation reach code. At most
2 *(guess)* feedback rounds in the loop; more in CI.

### 4.8 Assurance signals for a "no difference"

Computed only over **generator samples** (not fixed examples or project tests), because the statistics assume
samples drawn from one distribution.

1. **Reach gate `G`**: every changed statement (in OLD for removed code, in NEW for added code) was hit by at least
   one compared sample. Unchanged rule from today: no "verified" without it.
2. **Planted-bug score `M`**: up to k mutants on OLD's changed lines (relational, arithmetic, boolean, constant ±1,
   negated condition, removed statement, swapped return), built from a tree-sitter operator table per language
   (universalmutator shows regex-level rules carry across languages; tree-sitter avoids most invalid mutants). Each
   mutant runs on the same samples; killed if any compared sample's outcome differs from OLD's. `M` = killed / valid
   mutants. Survivors are listed with their operator. k = 4 in the loop for compiled languages, 8 to 10 otherwise
   and in CI *(guess)*.
3. **Unseen behavior `Û`**: define a sample's **behavior species** as the pair (OLD signature, NEW signature), where
   a signature is (set of probe ids hit, with guard arm taken) × outcome kind × a coarse **shape** of the result
   (type tags to depth 2; lengths bucketed 0, 1, 2–3, 4–7, 8+; numbers as negative, zero, positive, NaN, inf).
   Values are deliberately left out: with values every sample is its own species and the estimate is useless.
   With n samples, f1 species seen once and f2 seen twice, v1 uses the Good–Turing estimate `Û = f1/n`: the
   probability that the next sample shows behavior in the changed region not seen yet. When f2 > 0 the Chao–Jost
   sample-coverage refinement `Û = (f1/n)·((n−1)f1 / ((n−1)f1 + 2 f2))` may be reported beside it. Do not use the
   Chao–Jost f2 = 0 variant: it returns 0 when a single behavior has been seen exactly once (checked numerically while
   writing this plan), which would hide exactly the rare-behavior signal we want.
   This is STADS's discovery probability applied to the changed region. Lee and Böhme (ICSE 2026) give a
   dependency-aware estimator with lower error; it is a planned upgrade, not v1.
4. **Rule-of-three bound `p95`**: with n compared samples and no difference, the 95% upper bound on the probability
   that the next sample from this generator shows a difference is about `3/n`.

**What these mean, stated honestly in every report:** all of them are relative to the generator. A generator that
never produces an important kind of input can score well. That is why the gate and the planted bugs are separate
checks, and why section 8 measures calibration on real regressions instead of trusting the formulas.

### 4.9 Verdicts and the stopping rule

```
verdict(t) ∈ { DIFFERENT, INTENDED, SLOWDOWN, VERIFIED(strong|moderate|weak), UNREACHED, UNTESTABLE(reason) }

loop for target t within budget B (in loop: 20 s TS/Python, 30 s Go; CI: 300 s)   (guess)
    draw a batch of recipes (examples + generator samples + project tests, Tier 1 first)
    run OLD-A, OLD-B, NEW; keep compared samples
    if some compared sample has OLD ≠ NEW:
        re-run it alone (confirm, as Task 6.6 does for slowdowns); shrink; check intent (4.10)
        return DIFFERENT or INTENDED, with the shrunk recipe as the counterexample
    update G, species counts, Û, p95
    if G holds and Û ≤ δ (0.05) and n ≥ N_min (60): break
    if G fails and feedback rounds remain: send feedback (4.7), accept a new harness version, continue
on exit with no difference:
    if not G: return UNREACHED (with guard chains)              # never "verified"
    run planted bugs → M
    strong   if M ≥ 0.75 and Û ≤ 0.05 and n ≥ N_min
    moderate if M ≥ 0.5 or Û ≤ 0.10
    weak     otherwise
```

The thresholds (`δ`, `N_min`, the `M` cut-offs) are tuned on the tuning split only, then frozen (section 8.6).

### 4.10 Intent as code

Extend the existing `declare_change(function, description, examples)` with an optional `scope`: a predicate in the
target language over the harness's argument record, for example `scope: (a) => a.days === 5`. Rules:

- examples must hold on NEW (as today);
- a difference on a sample where `scope` is true is INTENDED; outside it, DIFFERENT (a regression candidate);
- a scope that matches no differing sample is reported ("declared but not observed").

This makes the agent's intent checkable the way PatchGuru's inferred specifications are, but it is declared at edit
time by the agent that knows the intent, and it is executed, not read by an LLM.

---

## 5. Architecture

### 5.1 Language adapter interface (Python side, new package `legacyguard/lang/`)

```python
class LanguageAdapter(Protocol):
    name: str                          # "python" | "typescript" | "go" | ...
    extensions: tuple[str, ...]
    def symbols(self, source: bytes) -> list[Symbol]            # tree-sitter queries; replaces symbols.py's Python-only parse
    def changed_targets(self, rel, before, after) -> list[Target] # symbol diff + changed statements per target
    def guard_chain(self, source, line) -> list[Guard]           # 4.7
    def insert_probes(self, source, lines) -> tuple[str, dict]    # 4.6; returns new source and probe-id map
    def mutants(self, source, lines, k) -> list[Mutant]           # 4.8 (2)
    def runner(self) -> RunnerSpec                               # command, env, sandbox needs, build step
    def affected_tests(self, root, rel) -> TestPlan | None        # Tier 1
```

`guardlib/symbols.py` is the only module that binds `tree_sitter_python` today; it becomes the Python adapter.

### 5.2 Runner protocol (JSON over files, as the Python worker already uses)

Request (`req.json`):
```json
{"protocol": 1, "tree": "old|new", "root": "...", "cwd": "...", "harness": "path or null",
 "target": "src/pricing.ts::lateFee", "recipes": [{"id": 7, "log": [...] } , {"id": 8, "seed": 123}],
 "probes": {"file": "src/pricing.ts", "map": {"p1": 12, "p2": 14}},
 "determinism": {"clock": "2024-01-01T00:00:00Z", "seed": 0}, "limits": {"per_call_s": 5, "total_s": 20},
 "mutant": null}
```
Result (`res.json`), one record per recipe:
```json
{"id": 8, "log": [...], "setup": "ok|failed", "outcome": "return|raise|timeout|blocked",
 "value": {"canonical": "..."}, "state": {...}, "io": [...], "probes": ["p1"], "seconds": 0.004,
 "blocked_kinds": []}
```
Plus a run-level header: runtime version, sandbox used, build seconds, errors.

### 5.3 What stays as it is
Hooks, ledger, policy, waivers, reports, session map, CI action, contract tools (oasdiff, buf, squawk are already
language-neutral), the OS sandbox and throwaway working folder, the warm-server idea (later: warm Node and Go build
caches matter more than warm Python).

---

## 6. Runners per language

### 6.1 Python
Keep today's engine for Tiers 1 and 2. Add the harness path for targets it cannot reach (the main cause of
"unchecked" in run 4), and the assurance signals. Probes: keep `settrace`.

### 6.2 TypeScript and JavaScript (Node)
- **Loading**: an ESM loader plus CommonJS require hook that transpiles TS with esbuild, maps `@tree/` to OLD or NEW,
  and inserts probes into the target file only. Source maps keep line numbers right.
- **Determinism**: `@sinonjs/fake-timers` (Date, timers), seeded `Math.random` and `crypto.randomUUID`, fixed `TZ`
  and locale; network refused by the OS sandbox (reported as "blocked: network").
- **Tier 1**: run test files that import the changed module (static import graph from tree-sitter), with the
  project's own runner (vitest, jest or `node --test`), on both trees; compare per-test results.
- **Mutants**: tree-sitter operator table; transpile is fast, so k = 8 in the loop.
- **Latency target**: p50 under 10 s for a plain function after the first run *(guess)*.

### 6.3 Go
- **Harness**: generated `lg_harness_test.go` in the target package of each throwaway tree; recipes come in through
  a file named by an environment variable; results go out as JSONL. `go test -run TestLG -count=1` with the build
  cache warm.
- **Probes**: source rewrite of the changed function only, `lgprobe.Hit(id)`; `lgrand` and `lgcanon` copied into a
  temporary module path inside the throwaway copy.
- **Determinism**: inject a clock where the code takes one; otherwise rely on the OLD-A/OLD-B filter.
- **Latency**: first build can be slow; in-loop k = 4 mutants, CI more.

### 6.4 Java and Kotlin (after the paper's core)
CI-first: JUnit driver, JaCoCo for coverage fallback, probe rewrite with tree-sitter-java. Diffblue is strong here;
we position as a per-edit verdict, not test generation.

---

## 7. Safety

The OS sandbox is the boundary for every non-Python runtime (Python additionally keeps its audit hooks).
No OS sandbox (Windows, or a cluster without unprivileged user namespaces) means static checks only for those
languages, said in the report. Harness code is agent-written code and runs under the same sandbox. Fakes are the
only allowed route to I/O.

---

## 8. Evaluation

### 8.1 Research questions
- **RQ1 Effectiveness.** How many regressions does it detect, and how many false alarms does it raise on
  behavior-preserving changes, per language, compared with the baselines?
- **RQ2 Reach.** What share of edited functions ends unchecked, and how much does each tier (tests, today's
  generators, agent harness, feedback rounds) contribute?
- **RQ3 Assurance.** Do `G`, `M`, `Û` and `p95` predict missed regressions? Calibration of the verdict strengths,
  and the AUC of each signal at separating misses from true no-change cases.
- **RQ4 Cost.** Latency (p50, p95) per edit and per language; tokens per harness; harness acceptance rate and rounds.
- **RQ5 Intent.** How accurate is the scope predicate at separating intended from unintended differences, compared
  with an LLM classifier reading the change description (Testora-style)?
- **RQ6 Author independence.** Does the agent that made the edit write weaker harnesses (lower reach, lower `M`,
  more misses) than a fresh agent?
- **RQ7 (stretch, maybe paper 2) In the loop.** With the guard on, do agents introduce fewer regressions on
  multi-language tasks, at what cost in resolve rate and time? (TDAD reports about 70% fewer regressions for
  Python test selection; this is the comparable measurement.)

### 8.2 Benchmark: RegBench-X
Per language (Python, TS/JS, Go), four case types:

| Type | How it is built | Expected verdict |
|---|---|---|
| A. Regression | A fixed commit with the fix's source changes reverted, the fix's tests left out (today's "without fix tests" mode in `tools/validate.py`) | DIFFERENT on a function the fix touched, or a caller |
| B. Intended change | The fix itself applied to the buggy commit, with intent declared from the fix's test (scope plus examples) | INTENDED, and no DIFFERENT outside scope |
| C. Behavior-preserving | Automated refactorings applied by tools (rename, extract function, inline variable) to sampled functions, plus real refactor commits with unchanged tests | no DIFFERENT |
| D. Agent patches | Test-passing agent patches vs gold patches, PatchDiff-style, with a manually adjudicated sample | report only (exploratory) |

Sources: Python from BugsInPy (our existing sets) and RegBench-Py if released **[verify]**; TS/JS and Go from
Multi-SWE-bench and SWE-PolyBench task commits; Java (optional) from RegMiner4APR. Target at least 60 type-A and
60 type-C cases per language *(guess)*, with selection rules written down and frozen before any run, a tuning split
and a held-out split (as runs 3 and 4 did).

### 8.3 Baselines
1. **Existing tests only**, OLD vs NEW (what agents do today).
2. **Trace diff on existing tests** (RealDiff's approach): run RealDiff itself if its license and setup allow
   **[verify]**, else our Tier 1 with value capture as a stand-in, labelled as such.
3. **LLM-generated tests without gate or statistics** (DiffTestGen/Testora style), Python only, using their
   released artifacts where possible.
4. **The agent checking itself**: Claude Code asked to confirm its edit did not change behavior.
5. **LegacyGuard today** (Python).
6. **Ablations of ours**: without harness, without feedback, without constant seeding, without shrinking;
   session vs fresh author; Claude vs an open-weight model as author.

### 8.4 Metrics
Detection rate (type A), false-alarm rate (type C), intent accuracy (type B), unchecked share, verdict calibration
(reliability diagram, Brier score), AUC per assurance signal, latency, tokens, harness acceptance rate, rounds.

### 8.5 Statistics
Bootstrap 95% confidence intervals for rates; McNemar's test for paired detection comparisons; Wilcoxon signed-rank
for paired latencies; at least 3 seeds per LLM configuration, with run-to-run spread reported (ORION reports an F1
standard deviation of about 0.05 across runs).

### 8.6 Rules that keep the results honest
- Thresholds and prompts are tuned on the tuning split only, then frozen and committed before the held-out run.
- Held-out cases are chosen and committed before any run on them (already the practice since run 3).
- Report unchecked cases separately; never count them as passes.
- Contamination: prefer cases committed after the authoring model's training cutoff; report results split by date.

### 8.7 Threats to validity
Generator-relative statistics; small samples per language; LLM nondeterminism; benchmark construction by fix
reversal is not the same as agent-made regressions (hence type D and RQ7); probe insertion changes the program
(mitigated: probes are side-effect-free calls, and a no-probe re-run confirms each difference).

---

## 9. Using the Magnolia cluster

- **What needs GPUs:** only the harness author in large experiments. Serve an open-weight code model with vLLM so that
  RQ2 to RQ6 can run thousands of harness requests reproducibly, with fixed weights and seeds, and without API cost.
  Claude (through the API) is run on a smaller sample for comparison.
- **What needs CPUs:** the runners and benchmark cases, many in parallel.
- **Check first** **[verify with cluster admins]**: container support (often Apptainer rather than Docker), whether
  unprivileged user namespaces allow `bwrap`, outbound network for package installs, job time limits, storage quotas.
- **Not planned:** training or fine-tuning. A possible later extra is a small model fine-tuned on harness-repair
  trajectories, but nothing in the core depends on it.

---

## 10. Build order for Claude Code

Each milestone: write `docs/research/<date>-<milestone>-plan.md`, review it, build, reviewer PASS, then the gate.
Effort is for Savi plus Claude Code *(guess)*.

**M0. Freeze the starting point (1 week).**
Re-run held-out set 2 and the tuning set on current main; record the numbers in `docs/validation/` as the baseline.
Add a results schema version and a per-function "assurance" field (empty for now) to `tools/validate.py` output.
*Accept:* identical verdicts to run 4 plus later fixes, or each change explained.

**M1. Language adapter seam, Python only (2 to 3 weeks).**
Create `legacyguard/lang/` with the adapter interface (5.1); move Python parsing out of `guardlib/symbols.py` into
`lang/python.py` without behavior change; route `symbol_diff`, `engine.targets_for` and `feedback.diagnose` through
the adapter.
*Accept:* the full test suite passes unchanged; a new test proves a second fake adapter can be registered.

**M2. Recipes, harness contract and validation, in Python (3 weeks).**
`guardlib/recipes.py` (SplitMix64, draw log, replay, constant seeding, shrinking), Python `lgrand` for the worker,
`guardlib/harness.py` (store, validate on OLD, determinism check, validity rate, reach report), MCP tools
`harness_request` and `submit_harness`, post-edit wake text for "harness needed".
*Accept:* fixtures where today's engine says "no inputs could be built" or "reached 0 of N" get a valid harness from
a scripted fake author and become DIFFERENT or VERIFIED as appropriate; shrinking reduces a planted difference to a
minimal recipe; same seed gives identical recipes across 100 runs.

**M3. Assurance and verdicts (1 to 2 weeks).**
`guardlib/assurance.py`: species signature, f1/f2 counting, Good–Turing estimate (Chao–Jost refinement only when f2 > 0), rule-of-three, verdict lattice and
stopping rule (4.9), as pure functions with property-based tests; reports, ledger, CI comment and session map show
the strength and the signals.
*Accept:* estimator unit tests against hand-computed values; no "verified" without `G`.

**M4. Python validation and decision gate (2 weeks).**
Run held-out set 2 and new Python type-A/type-C cases with the harness path on (scripted author first, then Claude,
then an open model on Magnolia).
*Gate (go to M5 only if):* the unchecked share on held-out set 2 drops clearly below run 4's 8 of 9, and there are no
new false alarms on type-C cases. If not, fix Python first; the multi-language work waits.
This milestone's results are enough for a workshop paper or a first preprint (C1 + C2).

**M5. TypeScript/JavaScript runner (4 to 5 weeks).**
`lang/typescript.py` (tree-sitter-typescript and -javascript), `legacyguard/runners/node/` (`runner.mjs`,
`loader.mjs` with esbuild and probes, `lgrand.mjs`, `lgcanon.mjs`), Tier 1 via the project's test runner, mutants,
sandbox wrapping.
*Accept:* fixture projects (plain functions, classes, async functions, a module with a fake HTTP client) produce the
same verdict kinds as the Python fixtures; p50 latency recorded.

**M6. Go runner (3 to 4 weeks).**
`lang/go.py`, `legacyguard/runners/go/` (test-file template, `lgrand`, `lgcanon`, `lgprobe`), build-cache handling.
*Accept:* as M5, on Go fixtures.

**M7. RegBench-X (3 to 4 weeks, can overlap M5 and M6).**
Extend `tools/validate.py` with the four case types, per-language setup, and the manifest format; build cases from
the sources in 8.2 on Magnolia.
*Accept:* every case reproducible from its manifest entry; selection rules committed before runs.

**M8. Experiments and preprint (4 weeks).**
RQ1 to RQ6 with the frozen configuration; figures; artifact package; arXiv preprint.

**M9 (stretch). In-the-loop study, RQ7 (3 to 4 weeks).**
Claude Code headless with the plugin on a sample of Multi-SWE-bench tasks, with and without the guard; plus an
open agent on Magnolia.

Rough total: about 6 months to the preprint at a steady pace *(guess)*; M4 (about 2 months in) is the first point
with publishable results.

---

## 11. Publication plan

- **Preprint** on arXiv (cs.SE) after M8; an earlier short version after M4 is possible (workshop on LLMs for code or
  agentic software engineering).
- **Venues** to target with the full paper: ICSE, FSE, ISSTA or ASE research tracks; a tool-demo paper as well.
  **[verify]** current deadlines on each conference's call for papers before planning dates.
- **Artifact:** the tool, RegBench-X with manifests and setup scripts, raw results, and scripts to redraw every
  figure, archived with a DOI (Zenodo) for the artifact evaluation track.
- **Co-author:** for a first paper, a faculty co-author (for example your current research supervisor) helps a great
  deal with framing, venue choice and review. Worth asking once M4 has results.
- **Outline:** 1 Introduction (agents, the three questions, contributions) · 2 Motivating example · 3 Approach (CADS:
  harness contract, recipes, probes, assurance, intent) · 4 Implementation (three runtimes) · 5 RegBench-X ·
  6 Evaluation (RQ1 to RQ6) · 7 Discussion (what statistics relative to a generator can and cannot say) ·
  8 Threats · 9 Related work (section 2's table, expanded) · 10 Conclusion.

---

## 12. Risks, and what still stands if they happen

| Risk | Likelihood *(guess)* | Effect | Response |
|---|---|---|---|
| Agent harnesses rarely become valid | Medium | No gain in reach | OSS-Fuzz-gen and test-generation papers show repair loops work; fall back to the fresh-author option and richer context (call sites, constructors); report honestly |
| Statistics do not predict misses | Medium | C2's calibration claim weakens | Still publishable as a negative result with analysis; `G` and `M` remain useful; try the dependency-aware estimator |
| Go/TS latency too high in the loop | Medium for Go | In-loop claim limited to some languages | CI mode for those; warm build caches; fewer mutants |
| Probes break compilation | Low to medium | No per-recipe reach | Per-process coverage fallback |
| A competitor publishes the same combination | Low to medium | Novelty narrows | Preprint early after M4; the calibration study and RQ6 are hard to scoop quickly |
| Benchmark construction too slow | Medium | Fewer cases | Start with Python and TS; Go as a smaller set |
| Scope creep | High | Nothing finishes | The M4 gate; one language at a time |

**Fallback paper if multi-language slips:** Python only, C1 + C2 + RQ2/RQ3/RQ6, compared with Testora, DiffTestGen
and ORION on their own Python data. That is still a new contribution (assurance and author independence).

---

## 13. Questions for Savi (decide before M1)

1. **Language order:** TypeScript before Go, as planned, or does your interest favor another?
2. **Harness author in CI:** allow an API key (or a model on Magnolia) for CI and experiments, keeping the
   no-API-key rule only for the interactive plugin?
3. **Name:** keep "LegacyGuard" for the paper, or give the method its own name (CADS is a placeholder)?
4. **Time per week:** the timeline assumes steady work; tell me the real number and I'll rescale.
5. **Co-author:** do you want to bring in a faculty advisor at M4?

**Answers (the user, 2026-12-03):**
1. Language order: TypeScript/JavaScript first, then Go (as planned).
2. Harness author for CI and experiments: most likely a model on the cluster; cluster access is pending. Until then,
   M2-M4 use the scripted author and the interactive session; the plugin itself stays without an API key.
3. Name: open. Working proposal: keep **LegacyGuard** as the tool name and **CADS** (change-anchored differential
   sampling) as the method name in the paper; to be settled before the M4 preprint.
4. Hours per week: not given; the timeline is not rescaled.
5. Faculty co-author: the user is looking for one and will say when there is one.

---

## 14. Sources

Prior work in the gap table
- RealDiff, runtime behavior diffing for pull requests, six languages: Hacker News "Show HN", 2026-08-27, https://github.com/issacnitin/RealDiff (README not read directly; [verify])
- Testora: Pradel, ICSE 2026, https://arxiv.org/abs/2503.18597
- DiffTestGen: arXiv 2607.16024, https://arxiv.org/abs/2607.16024
- ORION and RegBench-Py: arXiv 2610.35223, https://arxiv.org/abs/2610.35223
- PatchGuru: arXiv 2602.05270, https://arxiv.org/abs/2602.05270
- ChangeGuard: Gröninger, Souza, Pradel, arXiv 2410.16092, https://arxiv.org/abs/2410.16092
- LExecutor: Souza and Pradel, ESEC/FSE 2023, https://arxiv.org/abs/2302.02343
- Keploy: https://github.com/keploy/keploy
- Diffblue Testing Agent: Business Wire, 2026-03-24
- TDAD: arXiv 2603.17973, https://arxiv.org/abs/2603.17973
- PatchDiff (Are "Solved Issues" in SWE-bench Really Solved Correctly?): Wang, Pradel, Liu, ICSE 2026, https://arxiv.org/abs/2503.15223
- Partial Contracts Suffice (sound LLM-inferred regression verification, C): arXiv 2607.10291 (already ROADMAP R1b)

Methods used
- STADS (software testing as species discovery): Böhme, TOSEM, https://arxiv.org/abs/1803.02130
- Dependency-aware residual risk analysis: Lee and Böhme, ICSE 2026, https://mpi-softsec.github.io/papers/ICSE26-dependency.pdf
- Chao and Jost (2012), coverage-based rarefaction and extrapolation, Ecology (sample-coverage estimator) [verify exact formula in the paper before M3]
- AFLGo (directed greybox fuzzing, patch testing): Böhme et al., CCS 2017; PaZZER (directed fuzzing in CI): Sharma, Cadar, Metzman, 2024
- Shadow symbolic execution: Palikareva, Kuchta, Cadar, ICSE 2016 (already ROADMAP R4)
- Mokav: Etemadi et al., JSS, https://arxiv.org/abs/2406.10375
- OSS-Fuzz-gen (LLM fuzz targets, compile-error feedback): https://github.com/google/oss-fuzz-gen
- CoverUp (FSE 2025), TestART (arXiv 2408.03095), YATE (arXiv 2507.18316): coverage and repair feedback loops
- Meta ACH (mutation-guided LLM test generation, LLM equivalent-mutant detector): https://arxiv.org/abs/2501.12862
- LLMs for equivalent mutant detection: https://arxiv.org/abs/2408.01760 ; multi-lingual extension https://arxiv.org/abs/2607.00511
- universalmutator (multi-language regex mutants): Groce et al., ICSE 2018 tool track
- Property-based tests from LLMs: Vikram et al., https://arxiv.org/abs/2307.04346
- Hypothesis reducer (choice-sequence shrinking): MacIver and Donaldson, ECOOP 2020 [verify citation details]
- EvoSuite / Pynguin constant and dynamic seeding (already ROADMAP 3c)
- LspRag (LSP context for test generation, ICSE 2026): https://arxiv.org/abs/2510.22210
- SCIP code intelligence protocol (cross-file symbols in many languages): https://github.com/scip-code/scip

Benchmarks and context
- Multi-SWE-bench: https://arxiv.org/abs/2504.02605
- SWE-PolyBench: https://arxiv.org/abs/2504.08703
- RegMiner: https://arxiv.org/abs/2109.12389 ; RegMiner4APR: https://arxiv.org/abs/2506.13182
- XRepoTest (multilingual repo-level test generation): https://arxiv.org/abs/2608.25939
- PROBE (code generation across languages; Rust compile failures): https://arxiv.org/abs/2607.13820
