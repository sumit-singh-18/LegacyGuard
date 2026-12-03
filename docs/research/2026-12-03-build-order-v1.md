# Build order v1: LegacyGuard multi-language + assurance (for Claude Code)

Full reasoning and sources: [research plan v1](2026-12-03-research-plan-v1.md). This file is the build order only (it condenses section 10 of the research plan, plus the fixed contracts from sections 4-5).

## Rules
- One milestone at a time, via `sprint-loop` (researcher → implementer → reviewer PASS). Write `docs/research/<date>-<M>-plan.md` first.
- Do not start a milestone until the previous gate passes.
- No verdict comes from an LLM. The agent only supplies a generator; the guard samples, runs and decides.
- Never "verified" unless every changed statement was reached (gate G).
- Thresholds are tuned on the tuning split only, then frozen and committed before any held-out run. Unchecked cases never count as passes.
- Existing test suite must stay green after every milestone.
- When a milestone's checks pass (suite green, its accept criteria met), commit to `main` and push without asking, then check CI (user rule, 2026-12-03). No Claude attribution lines.
- Values marked (tune) are starting points.

## Contracts (fixed for all milestones)

**Verdicts:** `DIFFERENT | INTENDED | SLOWDOWN | VERIFIED(strong|moderate|weak) | UNREACHED | UNTESTABLE(reason)`

**Harness file** `.legacyguard/harnesses/<lang>/<target-key>.<ext>`, same file for OLD and NEW:
- `TARGET` = `"path::Qualified.name"` (required)
- `generate(rng)` → argument record; randomness only from `rng` (required)
- `call(args)` → result (required)
- `examples()` → fixed records (optional)
- `observe(result, args)` → extra state to compare (optional)
- `fakes` → doubles for DB/HTTP/clock; their received calls are compared (optional)

**rng** (identical algorithm in every runtime): SplitMix64; `int, decimal, float, bool, choice, string, bytes, list, maybe`. Every draw logged → **recipe**. Replay mode returns logged draws (clamped), then fresh. Constant seeding: p=0.2 (tune) draw a literal from changed lines (±1 / one edit).

**Runner protocol** (JSON files):
- request: `{protocol:1, tree:old|new, root, cwd, harness, target, recipes:[{id, log|seed}], probes:{file,map}, determinism:{clock,seed}, limits:{per_call_s:5,total_s}, mutant}`
- result per recipe: `{id, log, setup:ok|failed, outcome:return|raise|timeout|blocked, value:{canonical}, state, io, probes:[ids], seconds, blocked_kinds}`

**Assurance (generator samples only, compared samples only):**
- G: all changed statements hit (OLD lines for removed code, NEW lines for added code)
- M: killed / valid planted bugs on OLD changed lines (k: 8 interpreted, 4 compiled in loop; 10 in CI)
- species = (OLD sig, NEW sig); sig = probe set with guard arm × outcome kind × coarse shape (types depth 2; length buckets 0,1,2–3,4–7,8+; number sign/zero/NaN/inf). No raw values.
- Û = f1/n (Good–Turing); report Chao–Jost refinement only if f2 > 0; never the f2 = 0 variant
- p95 = 3/n

**Stopping rule:**
```
loop until budget B (loop: 20 s Py/TS, 30 s Go; CI: 300 s) (tune):
  run batch (tests → examples → generator), OLD-A, OLD-B, NEW; drop OLD-A≠OLD-B
  if OLD≠NEW: confirm alone → shrink recipe → intent check → DIFFERENT|INTENDED
  if G and Û ≤ 0.05 and n ≥ 60: break   (tune)
  if not G and feedback rounds left (2 loop): send guard chain + value profile, accept new harness
no difference: not G → UNREACHED; else run mutants →
  strong: M≥0.75 and Û≤0.05 and n≥60 | moderate: M≥0.5 or Û≤0.10 | weak (tune)
```

**Shrinking:** on the draw log: delete entries, numbers toward 0/low bound, shorter strings/lists; keep if OLD-A=OLD-B≠NEW still holds; time-boxed.

**Intent:** `declare_change(function, description, examples, scope?)`; scope = predicate in target language over the arg record. Diff where scope true → INTENDED; else DIFFERENT. Report scopes matching no differing sample.

## Milestones

### M0 Baseline freeze (1 wk)
- Re-run tuning + held-out set 2 on main; save to `docs/validation/<date>-m0-baseline.md` + json.
- `tools/validate.py`: results schema version; per-function `assurance` field (empty).
- Accept: verdicts match run 4 + later fixes, or each change explained.

### M1 Language adapter seam, Python only (2–3 wk)
- New `legacyguard/lang/base.py`: `LanguageAdapter` with `symbols, changed_targets, guard_chain, insert_probes, mutants, runner, affected_tests`.
- New `lang/python.py`: move parsing from `guardlib/symbols.py` (only module binding `tree_sitter_python`).
- Route `symbol_diff`, `engine.targets_for`, `runner/feedback.diagnose` through the adapter; registry by file extension.
- Accept: full suite unchanged; test registering a second fake adapter.

### M2 Recipes + harness path, Python (3 wk)
- `guardlib/recipes.py`: SplitMix64, draw log, replay, constant seeding, shrink.
- Python `lgrand` usable inside `runner/lg_worker.py` (stdlib only).
- `guardlib/harness.py`: store keyed by OLD code hash; validate on OLD only: compiles, determinism (same seed → same recipe and args ×2), validity ≥ 70% of 50 samples (tune), reach report (hit/unreached statements, guard chains, guard-operand value profile).
- MCP tools in `mcp_server/server.py`: `harness_request(target)`, `submit_harness(target, code)` (sync report; max 3 submissions per target per edit).
- `post_edit.py`: wake text "harness needed" when Tier 1 + current inputs leave G unmet.
- Config `harness_author: session|fresh`.
- Accept: fixtures that today give "no inputs could be built" / "reached 0 of N" become DIFFERENT or VERIFIED with a scripted fake author; shrink reaches minimal recipe on planted fixture; 100 runs same seed → identical recipes.

### M3 Assurance + verdicts (1–2 wk)
- `guardlib/assurance.py`: species, f1/f2, Û, p95, verdict lattice, stopping rule; pure functions + property-based tests.
- Show strength + signals in report, ledger, CI comment, session map.
- Accept: estimator tests vs hand-computed values (incl. f1=1,f2=0 → Û=1/n); no VERIFIED without G.

### M4 Python validation — DECISION GATE (2 wk)
- Run held-out set 2 + new Python type-A (regression) and type-C (behavior-preserving) cases; authors: scripted → Claude → open model.
- Gate to M5: unchecked share on held-out set 2 clearly below run 4's 8/9 AND no new false alarms on type C. Else iterate on Python.
- Output: `docs/validation/<date>-m4.md`; enough for workshop paper / first preprint.

### M5 TypeScript/JavaScript runner (4–5 wk)
- `lang/typescript.py` (tree-sitter-typescript/-javascript).
- `legacyguard/runners/node/`: `runner.mjs`, `loader.mjs` (esbuild transpile, `@tree/` → OLD|NEW, probes in target file only, source maps), `lgrand.mjs`, `lgcanon.mjs`.
- Determinism: fake timers, seeded `Math.random`/`crypto.randomUUID`, fixed TZ/locale; network refused by OS sandbox → "blocked".
- Tier 1: test files importing the changed module, project runner (vitest/jest/node --test), both trees, per-test compare.
- Mutants: tree-sitter operator table, k=8.
- Accept: fixtures (plain fn, class method, async fn, fake HTTP client) give same verdict kinds as Python fixtures; record p50/p95.

### M6 Go runner (3–4 wk)
- `lang/go.py`; `legacyguard/runners/go/`: `lg_harness_test.go` template in target package of each throwaway tree, recipes via env file, JSONL out, `go test -run TestLG -count=1`.
- `lgprobe` source rewrite of changed function only; `lgrand`, `lgcanon` copied into a temp module path; fallback `-coverprofile` if probes fail to compile.
- Mutants k=4 in loop.
- Accept: as M5 on Go fixtures.

### M7 RegBench-X (3–4 wk, overlaps M5–M6, run on Magnolia)
- Extend `tools/validate.py`: case types A regression (fix reverted, fix tests removed), B intended (fix applied + declared scope/examples), C behavior-preserving (tool refactorings + refactor commits), D agent patches (report only); per-language setup.
- Sources: BugsInPy (+RegBench-Py if public); Multi-SWE-bench + SWE-PolyBench (TS/JS, Go); RegMiner4APR (Java, optional).
- ≥60 A and ≥60 C per language (tune); selection rules + tuning/held-out split committed before runs.
- Accept: every case reproducible from its manifest entry.

### M8 Experiments + preprint (4 wk)
- RQ1 detection/false alarms · RQ2 unchecked share per tier · RQ3 calibration (reliability diagram, Brier, AUC of G/M/Û/p95) · RQ4 latency/tokens · RQ5 scope vs LLM intent classifier · RQ6 session vs fresh harness author.
- Baselines: existing tests only; trace diff on tests (RealDiff or labelled stand-in); LLM tests without gate (Python); agent self-check; LegacyGuard today; ablations (−harness, −feedback, −seeding, −shrink; Claude vs open model).
- Stats: bootstrap 95% CI, McNemar, Wilcoxon, ≥3 seeds.
- Output: figures scripts, artifact (Zenodo), arXiv preprint.

### M9 Stretch: in-the-loop study (3–4 wk)
- Claude Code headless with plugin vs without on Multi-SWE-bench sample; open agent on Magnolia. Measure regression rate, resolve rate, time.

## Open before M1 (Savi decides)
1. Language order (TS before Go?). 2. API key or Magnolia model allowed for CI/experiments? 3. Method name. 4. Hours/week. 5. Faculty co-author at M4?

Answered 2026-12-03: 1 TS first; 2 likely the cluster model (access pending); 3 open, working names LegacyGuard (tool) and CADS (method); 4 not given; 5 the user is looking for one.

## Verify before relying on
RealDiff README/license · Chao–Jost formula (before M3) · Hypothesis reducer citation · Magnolia: Apptainer, unprivileged userns for bwrap, network, time limits · conference deadlines.
