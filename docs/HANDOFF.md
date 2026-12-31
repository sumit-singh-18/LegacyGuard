# Handoff (2026-12-28, after the fourth held-out TypeScript project)

Start a new session in `/Users/sumit/Documents/LegacyGuard/repo` and say: "Read docs/HANDOFF.md and continue."

**State:** M0 to M5 are done (M4 failed, M4b passed its gate). Live replay is built for Python and, since 2026-12-23, for
TypeScript. The project's own vitest and jest tests run for TypeScript since 2026-12-23. The running log is `docs/PROGRESS.md`; results are in
`docs/validation/`; the current behaviour and limits are in `CLAUDE.md`.

**Where the project stands:** `docs/ROADMAP.md` section 3f (milestones, targets, what blocks what).

**Clean TypeScript numbers:** htmlparser2 (2026-12-28, `docs/validation/2026-12-28-m5-holdout4-htmlparser2.md`): 31 of 58 found, 10 quiet, 17 unchecked, harmless
alarms on 25 of 222 edited functions (target below 5%: missed). express-validator (2026-12-24): 33 of 57 found, 13 quiet, 11 unchecked. All five
TypeScript projects are spent; the next clean number needs a new one. Scripts and results: `~/lg-validation/ts/hp-*`.

**Plan with dates up to the paper:** `docs/ROADMAP.md` section 3f, "What is left" (tool freeze 2027-01-15, decision on claim and venue 2027-01-31, ASE 2027 paper 2027-03-10).

**Next, in this order (Claude's recommendation):**
0. **Done 2026-12-29:** the ES5 fault (recording code no longer goes through the project's compiler) and `scope` for `declare_change` (Python).
1. **Changed lines that never ran counted as run:** fixed 2026-12-29 for the ordinary Node check (`runner/js_reach.py`), 2026-12-30 in live replay
   (`js_live.instrument`). The published TypeScript numbers were measured before it.
   Also fixed (2026-12-30): values a caller can tell apart compared as equal; inputs that never ran, or on which only the
   new code loops for ever, stop a pass or make a slowdown (`node_diff.confirm_hangs`).
2. **Alarms from private state:** done 2026-12-29 (one general rule; what it costs in finds is in CLAUDE.md). To be checked on new projects, pre-registered.
3. Passes that say too much (13 of 57, 10 of 58): new entries of a table outside the function as inputs (done 2026-12-30); planted bugs on recorded (done 2026-12-30, with ratings)
   TypeScript calls, as Python has; live calls varied for methods too; what is passed to a stand-in the test supplies.
   Done 2026-12-30: TypeScript in CI, and the old version no longer runs on edited workspace packages (`guardlib/node_base.py`). In work: scope for `declare_change` in TypeScript.
   Then the open points at the end of `docs/PROGRESS.md`, then one pre-registered run on three fresh projects (tempo, io-ts, diff2html: do not read them before).
4. M7: one benchmark manifest over the Python and TypeScript cases that exist, plus harmless edits, at least 60 of each per language.
5. M8 needs the user: which model runs the experiments (cluster access), a co-author, the method's name.
6. M6 Go (needs Go installed), JSX/TSX, Express and Fastify routes: after the first preprint, unless the user decides otherwise.

**Running the suite:** one run at a time per temp folder. In parts at once it needs a separate `TMPDIR` per part (5 parts: about
5 minutes instead of 13). Set `LEGACYGUARD_TEST_JS` to a folder with vitest and jest (here `~/lg-validation/js-tools`).

**M3 is done (2026-12-04):** assurance signals and verdicts (plan `docs/research/2026-12-04-m3-plan.md`; CLAUDE.md
"M3"). `guardlib/assurance.py` (species, Good-Turing Û, Chao-Jost when f2 > 0, 3/n, strength, verdict, stopping rule),
a top-up round of 60 harness samples in `runner/diff.py`, strength in the pass note, ledger, Stop report, session map,
CI comment and `tools/validate.py`. Tests `tests/test_assurance.py` (11). 3.12: 1087 passed, 11 skipped. 3.10 (local
venv310): 1077 passed and the same 10 local-only `tests/test_coverage_map.py` failures as before M2 (pass in CI).

**M2 is done (2026-12-03):** recipes and generator harnesses for Python (plan `docs/research/2026-12-03-m2-plan.md`,
build notes at its end; CLAUDE.md "M2"). `runner/lgrand.py`, `guardlib/recipes.py`, `guardlib/harness.py`, the worker's
harness item kind, harness inputs and shrinking in `runner/diff.py`, the post-edit request (D2), MCP tools
`harness_request`/`submit_harness`. Tests `tests/test_recipes.py` (11), `tests/test_harness.py` (18). Full suite 3.12:
1074 passed, 11 skipped, 2 failed, both fixed and rerun alone (`lgrand` added to the DRF stdlib-import list; no harness
request for decorator-only edits). 3.10 (local venv310): 1066 passed; 10 `tests/test_coverage_map.py` failures ("the
harvest recorded nothing") that also fail on a clean HEAD checkout with that interpreter and pass in CI (local
environment, not investigated). Not yet done: any real model writing a harness (the tests use a scripted author), fakes
in harnesses (D6), CI use of committed harnesses.

**M1 is done (2026-12-03):** `legacyguard/lang/` (registry, `LanguageAdapter`, Python adapter; plan
`docs/research/2026-12-03-m1-plan.md`). Full suite unchanged: 1047 passed, 11 skipped on 3.12 (1037 + 10 new), no
existing test edited; 3.10 the same plus the M2 tests.

**M0 is done (2026-12-03):** `docs/validation/2026-12-03-m0-baseline.md` (+ `-results.json`, `-raw.md`). Held-out set 2
is identical to run 4: 8 of 9 unchecked without fix tests, 1 of 9 found (the number the M4 gate must beat). luigi-20
flips between unchecked and detected run to run, so M4 runs each held-out case at least 3 times. Open: black-19's
carving captures 9 calls where run 4 had 14 (status unchanged, not investigated: held-out set 1).

**7.7 arrow check: D4 done (2026-12-03).** Integrity unchanged, S0-S4 395 of 395 passed one midnight after day 1
(`docs/validation/2026-12-sprint7-7-arrow.md`, "D4: result"). The three fix follow-ups are done (probe timeout, fail-open
`tree_state`, `pytest.toml`). The 7.5b DRF check (D14) is done (2026-12-03): tacticalrmm, chosen by
the fixed rule in `docs/research/2026-12-03-drf-check-plan.md`; results `docs/validation/2026-12-03-drf-tacticalrmm.md`.
Static checks right (router and path deletions), 0 false alarms, but 0 of 15 behaviour-changing edits detected. Open
findings, not fixed (each needs its own plan): **F1** a `LOGGING` FileHandler inside the tree is refused at
`django.setup()` (empty index, every check untested); **F2** Celery's `DjangoFixup` puts the cwd (the throwaway clone)
on `sys.path`, so every function target is "wrong tree". Also: 401 before every handler (default `IsAuthenticated`).
F1 and F2 are **fixed** (2026-12-03, plan `docs/research/2026-12-03-f1-f2-django-setup-plan.md`, D1-D4 all (a));
tacticalrmm rerun as shipped: index 342 rows, the 34 wrong-tree results run, 3 of 15 raise edits differ (weak inputs),
no false alarm (validation doc §8).

## Rules the user set (keep these)
- **Authorship:** every commit is by the user only. No Claude co-author trailer and no PR attribution. Commit to `main` directly; no pull requests.
- **Commit and push automatically (2026-12-03):** when a task or milestone is finished and its checks pass (tests green;
  reviewer PASS when a review loop ran), commit to `main` and push without asking, then check CI. Never commit
  `.legacyguard/` or `.claude/worktrees/`; if tests fail, do not commit.
- **Plugin builds:** the old installed builds `legacyguard@legacyguard` 0.3.1 and `legacyguard@turnback-lab` 0.5.0 were
  turned off in `~/.claude/settings.json` (2026-11-21). They had no mkdir guard and left about 148 empty junk folders at
  the repo root (removed).
- **Agent workflow:** researcher, implementer and reviewer agents (`.claude/agents/`, skill `/sprint-loop`). Nothing is committed until the reviewer says PASS. Loop on corrections until it does (at most 4 rounds, then ask the user).
  - The project agent types may not be registered in a session. Then run them as `general-purpose` agents whose prompt starts with "read .claude/agents/<role>.md and follow it" (implementer: model opus).
  - Send corrections to the **same** agent with SendMessage, and the revised report back to the **same** reviewer.
  - **Run test suites one at a time, never in parallel** (concurrent runs share temp folders and gave a spurious failure once). Tell every agent this.
- **Plan updates:** revise the plan when a better approach is backed by real sources, and record decisions in `docs/ROADMAP.md`.
- **Overfitting guard:** never tune on the held-out bugs in `docs/validation/holdout-set.md` (black, tornado, httpie, cookiecutter, luigi) or `docs/validation/holdout-set-2.md` (ansible, fastapi, scrapy). No holdout project name in code, comments, tests or commit text. Fixtures use generic shapes.
- **Honesty:** quote the held-out number, not the pooled one. "Unchecked" is reported, never hidden.

## Where to read
- `CLAUDE.md`: what the plugin does, each sprint's changes (Sprint 6.8 has entries for 6.8a to 6.8f), conventions.
- `docs/ROADMAP.md` section 3d: Sprint 6.8 (added after run 3) and the revised Sprint 7 order.
- `docs/PROGRESS.md`: the running log.
- `docs/research/`: the reviewed build plans (`2026-11-sprint7-2-plan.md`, `-7-4-plan.md`, `-7-6-plan.md`).
- `docs/validation/2026-11-run3.md`: the write-up that motivated Sprint 6.8. Raw data in `2026-11-run3-raw.md` and `-results.json`.
- `docs/research/2026-12-03-research-plan-v1.md` and `-build-order-v1.md`: the next phase (M0-M9).
- `docs/validation/2026-12-03-m0-baseline.md`: M0, the current baseline (compare later milestones against it).
- `docs/validation/2026-11-run4.md`: run 4, the first measurement of Sprint 6.8, on held-out set 2 (`holdout-set-2.md`). Raw data in `2026-11-run4-raw.md` and `-results.json`.

## State at handoff
- `main` is pushed to `origin/main` with **7.5b** (DRF) on top of 7.7 (`/legacyguard:characterize`), 7.5 (Django routes), 7.6 Part D (buf), 7.6 Part C (squawk), Part B and the process-group fix. CI was green on all 6 jobs (macOS and Ubuntu, Python
  3.10, 3.12, 3.13; the `guard` job runs on PRs only). Working tree clean apart from the runtime folders
  `.legacyguard/` and `.claude/worktrees/` (never commit them). Recent commits: e839724 7.2b, ebd86f6 7.4 Part B,
  c3fe2f0 7.1, e90ff7f 7.6 Part A, fe0d0c5 7.6 Part B, ab1edb3 process-group fix, 6060062 7.6 Part C, then 7.6 Part D (see `git log`).
- **1037 passed, 11 skipped locally on 3.10** after the F1/F2 fixes (2026-12-03); the 3.12 full run before the last SessionStart fail-open fix had 3 failures, which pass after it. Earlier: **1014 passed, 11 skipped on 3.12** after the cov follow-ups. Before M0: **1005 passed, 11 skipped locally on 3.12 and 3.10** (2026-12-03, after the characterize fixes; pytest-cov 7.1.0 now in both venvs) (DRF 3.18.3 installed in both venvs; the 3.10 venv was wiped by temp cleanup again and recreated on 2026-12-01, the broken copy kept at `/private/tmp/claude-501/venv310.broken-20261201`) (CI runs the buf tests too, see below) (2 skipped: the real-oasdiff tests, no binary here; squawk-cli 2.74.0 is installed in both venvs, so its
  real-binary tests run). The 9 real-buf tests need `LEGACYGUARD_TEST_BUF=<path to buf 1.75.0>` (or buf on `PATH`); without
  it they skip (expect 11 skipped). The verified binary was left at
  `/private/tmp/claude-501/-Users-sumit-Documents-LegacyGuard/51a1ac6f-efe0-499a-958b-a667b5aa61b9/scratchpad/buf-bin/buf`
  (may be cleared; CI downloads its own, checksum-checked) on Python 3.12 (`.venv-dev/bin/python -m pytest -q`,
  about 230 to 300 s, Django 6.1.3 installed) and Python 3.10 (`/private/tmp/claude-501/venv310/bin/python -m pytest -q`).
  **The 3.10 venv was recreated on 2026-11-26 and again on 2026-12-01** (it was corrupt again: no `pyvenv.cfg`); FastAPI 0.162.5, Django 5.2.19
  installed. If tests import-fail there, do `/private/tmp/claude-501/venv310/bin/pip install -r requirements-dev.txt`. If the venv is gone, recreate it with
  `/opt/homebrew/bin/python3.10 -m venv /private/tmp/claude-501/venv310` and the same pip line. Without Django the drift
  tests skip instead of failing, so check the skip count (expect 2).
- Sprint 7 progress: 7.4 Part A and B, 7.2a, 7.2b, 7.1, 7.6 Parts A to D, 7.5, 7.7, 7.5b are done; then the arrow check and its fixes (a83102b), and M0 of research plan v1
  (see "Next" below).
- The run 3 and run 4 write-ups and the README headline (held-out set 2) are committed.

## Working notes from the last session
- Agents sometimes die with `API Error: Can't reach the API server (ENOTFOUND)`. Check what they left on disk first (a
  researcher wrote its whole plan file before dying), then resume the **same** agent with SendMessage; its context
  survives.
- For a new plan, the loop that worked: researcher writes `docs/research/<date>-sprint<N>-plan.md`, the reviewer reviews it
  (7.6 took 3 rounds), then ask the user the plan's open decisions with AskUserQuestion and record the answers at the top
  of the plan, then the implementer builds, then the reviewer (the one that reviewed the plan knows it best) reviews
  the build. The coordinator writes CLAUDE.md, PROGRESS, ROADMAP and HANDOFF; tell the implementer not to touch them,
  and tell the reviewer the docs are part of acceptance.
- After a push, `gh run list --commit <sha>` can be empty for a few seconds: loop until the run id appears, then
  `gh run watch <id> --exit-status`.
- The UserPromptSubmit hook in this repo adds "LegacyGuard impact data" blocks to prompts; it is the plugin guarding
  itself (names mode), not part of the user's message.

### Sprint 6.8, general runnability (from run 3). Success metric: the unchecked share on both sets, detections second.
| Task | State | Commit |
|---|---|---|
| 6.8a import- and setup-time cache writes redirected to a per-run scratch folder | done, reviewed | 9337db1 |
| 6.8b `bytes`/`bytearray`/`memoryview` inputs | done, reviewed | 6ee9daf |
| 6.8c stand-in `self` (placeholder args, bypass, carved), labelled weaker; placeholder-only differences warn in CI and are counted apart in `validate.py` | done, reviewed | bf4fdc3 |
| 6.8d name the cause of old-vs-old disagreement; freeze benign clock, pid and thread noise | done, reviewed | ee5dbd7 |
| 6.8e feedback from unreached changed lines into input generation | done, reviewed (PASS round 2) | this commit |
| 6.8f fresh held-out set (9 bugs in ansible, fastapi, scrapy, chosen BEFORE any run) and validation run 4 | done | committed (8a7b947) |

**6.8e done.** `legacyguard/runner/feedback.py` diagnoses the chain of conditions around each unreached changed statement and builds a bounded second pass (at most 40 weak `feedback` inputs per function, one round, inside the check's remaining time). Only lines of second-pass inputs that `compare_one` actually compared count as reached. Built values are capped (MAX_SIZE, MAX_REGEX_TEXT). Adds about 0.11 to 0.28 s per check on fixtures. Not covered: comprehension filters (the gate is per statement), `self` state, results of other calls, globals and external data, and conditions over more than 3 parameters. Optional follow-ups from the review: fold the repeated "only runs when …" wording and cap the reason length; add tests for a warm-server second pass and a placeholder-`self` second pass; non-regex evaluation off the main thread has no timer (it relies on size and operator checks). 381 tests pass on 3.12 and 3.10.

**6.8f done (committed in 8a7b947).** Held-out set 2 (`docs/validation/holdout-set-2.md`) was chosen and reviewer-checked before any run. At setup, ansible-4 was replaced by ansible-5 under the replacement rule (`~/.ansible/tmp` is created at import and refused by the sandbox), and the lxml and zope.interface pins were raised to the lowest arm64 cp310 wheels. `tools/validation/holdout2.yaml` and patches were added, and `tools/validate.py` gained the `holdout2` set (its summary names both held-out sets). Run 4 covered all three sets in both modes in 203 s. Write-up: `docs/validation/2026-11-run4.md`. Do not tune on set 2 without a set 3.

**Frozen-pid regression from run 4: fixed and reviewer-passed.** The 6.8d fake pid (4242) made `psutil.Process(os.getpid())` raise NoSuchProcess while inputs were set up, so thefuck-1 went from quiet/detected to unchecked. Project code now gets its real pid and ppid. `lg_codec.canon` writes them as `<pid>`/`<parent pid>` (only ids >= 1000), so old-vs-old still agrees, and warm-server children also mask the server's pid. thefuck-1 is back to run 3's outcome. No other validation case was re-run.

**After Sprint 6.8: Sprint 7.** Run 4's unchecked reason groups should inform the order: on held-out set 2, conditions on `self`, object attributes or argument contents never met (3 cases); signatures nothing could be built for (3); and placeholder-only `self` (2). See the run 4 write-up. The order agreed earlier with the reviewer (see ROADMAP 3d): 7.4 (A2 throwaway cwd; acceptance includes "black-style import with absolute-path write is handled", note 6.8a already redirects cache-like writes) and 7.2 (route correctness: a route is not "verified" when every request returned the same early 4xx; "reached N of M" rule) first; 7.1 (impact skill and MCP tool on the resolved call graph) last; 7.5 (Django routes) and 7.7 (`/legacyguard:characterize`) wait for the runnability and determinism fixes; 7.6 (contract tools) independent, split into oasdiff and `makemigrations --check` first. Research is in `docs/research/2026-11-sprint7.md`; its web-sourced claims are unverified (bwrap `--tmp-overlay` flag and version, oasdiff JSON fields, `cp -c`): confirm them before building. Then Sprint 8 (A3 daemon, C1/C2 recorded DB answers).

### Sprint 7.4 Part A (A2 throwaway working folder), built 2026-11-20, reviewer PASS, committed
Plan: `docs/research/2026-11-sprint7-4-plan.md` (updated with the reviewer's round-2 corrections). New
`legacyguard/runner/scratch.py`; wiring in `runner/diff.py`, `lg_worker.py` (`use_cwd`), `lg_server.py`,
`affected_tests.py` (launcher, absolute paths, `--rootdir`), `os_sandbox.active`, `scripts/post_edit.py`,
`guardlib/audit.py`, `guardlib/ci.py`, `guardlib/engine.py` (`record_isolation`), `guardlib/report.py` (Isolation
line), config defaults `cwd_mode: auto`, `cwd: null`. Tests: `tests/test_throwaway_cwd.py`, additions to
`tests/test_affected_tests.py` and `tests/test_warm.py`. Review round 1 REVISE (sub-folder `cwd:` protected only
the sub-folder); fixed with `cwd_root`, plus the optional items (fail-open `sandboxed`, base-36 pid in folder names,
top-level-only build/dist/_build pruning, `.git` pointer files left out). 423 tests pass on Python 3.12 and 3.10.
Tuning-set run after the fix: 8 of 9 / 9 of 9, thefuck-1 quiet without fix tests and detected with, no verdict or
function status/reason changed against run 4 plus the thefuck-1 fix; every case used `clone` under sandbox-exec.
The temp cleanup at midnight also gutted the cached thefuck venv in the validation workdir (moved aside as
`envs/thefuck-1848729c.broken-20261120`, rebuilt). Known limits added: one folder per tree shared across all files
of an audit or `ci.run`; the Isolation line is in the Markdown report only; `_sweep` can misjudge pids across
containers that share /tmp with separate pid namespaces. The 3.10 venv had lost
its `pyvenv.cfg` (temp cleanup) and was recreated; the broken one is at `/private/tmp/claude-501/venv310.broken-20261120`.

7.4 follow-ups, in order:
1. **Part B: done (2026-11-21, reviewer PASS round 3, committed on main).** See CLAUDE.md "Sprint 7.4 Part B".
   The post-edit hook and Stop audit reuse one clone of the session baseline (`scratch.session_baseline`); `ci.run`
   stays per run. Review fixes: deletion only of `lg-cwd-base-*` folders directly in the temp folder; SessionStart
   drops the cache before the baseline rebuild and again after the ledger reset. Check at 2k files: about 0.51 s ->
   0.27 s (clone). 519 tests on 3.12 and 3.10. Tuning set not re-run.
2. **7.4b bwrap overlay** (`--overlay-src` + `--tmp-overlay`): needs bwrap 0.11+ (CI's Ubuntu 24.04 has 0.9.0) and
   Linux 5.11+; changes the readonly rule (writes into the tree succeed into tmpfs).
3. **Phase 2: imports from the folder** (moves `__file__`-relative absolute writes into the folder).
4. **Empty-mode relative-read rule** (Q4): mark a relative read in an empty cwd as untested.
5. **Masking cwd/tree paths in `lg_codec.canon`** (the folder name also carries the hook pid, which canon may show as
   `<parent pid>` in the cold worker).

### Sprint 7.2a (route-diff correctness), built 2026-11-20, reviewer PASS (3 rounds), committed
Plan: `docs/research/2026-11-sprint7-2-plan.md` (section 0: the user's decisions and the reviewer's corrections). Built in
the order (d), (a), (b), (e). New `legacyguard/guardlib/route_decorators.py`; changes in `guardlib/checks.py`,
`indexer/routes.py` (shared parser; INTROSPECT through `lg_worker.prepare` + `load_app` under the OS sandbox),
`guardlib/symbols.py` (`decorators_hash`), `guardlib/symbol_diff.py` (`decorators_changed`), `runner/examples.py`
(`entry_gate`), `runner/diff.py` (entry gate, `Target.entry_gate`/`handler`, route gates in `gate_parts`/`_tree_specs`,
`_route_facts`/`_route_verdict`, Result `route`/`requests_reached`/`requests_entered`/`status_counts`, `reached_text`),
`guardlib/engine.py` (`route_targets` gates and handler), `runner/lg_worker.py` (`load_app`, `_APPS`, `_route_tracer`,
`run_route` with per-request buckets on every thread), `tools/validate.py` (records `statements` and `route`).
Tests: `tests/test_route_decorators.py`, `tests/test_route_gates.py`. Review round 1 REVISE fixed (new-route rule needs a
per-request `routed` flag from the worker; hedge exemption only for a route's own handler entry gate; "entry unknown"
note). Round 2 REVISE fixed: Starlette `routed` reads the router's scope keys (`routed` is None when the router
did not run), no 405 rewrite; Flask matches with its own request adapter. 467 tests on Python 3.12 and 3.10.
Tuning set re-run after the fixes (out `out-run72a-r1`): 8 of 9 / 9 of 9, 0 changes against `out-run74` in any verdict or function status or reason. Re-run because `compare_one` (shared with functions) changed.
Tuning-set run after 7.2a (`--fix-tests both`, tuning manifest only, out `out-run72a` in /private/tmp/claude-501/lg-validation): 8 of 9 detected without the fix's tests, 9 of 9 with; 0 changes in any verdict or any function's status or reason against `out-run74` (52 functions, untested share 71.2% in both modes). No tuning case has a route (no `app:`), so this shows only that functions are unchanged; the route rules are covered by the fixtures. Held-out sets not run.
Note for 7.3: routes that were "verified" on all-401 or all-422 responses now read untested; that is intended.
CI fix after 1c78663: threads started under `threading.settrace` must end with no trace function set, or Python 3.12+
keeps tracing on for the whole process (all later code about 2x slower; a regex draw then hit its 2 s cap). Use
`lg_worker._thread_trace(trace)` for any `threading.settrace`. Follow-up: `runner/legacyguard_harvest.py` uses `threading.setprofile`, which leaks the same way on 3.12+ (1.56x measured); give it a matching wrapper that calls `sys.setprofile(None)` when `run()` returns. Also `noise._token_pair`: an all-digit random hex
token now reads as a random token. 468 tests on Python 3.12 and 3.10.

**7.2b done (2026-11-21, reviewer PASS round 2, committed on main).** See CLAUDE.md "Sprint 7.2b" and docs/PROGRESS.md.
`baseline_routes` (SessionStart snapshot; `ci.run` introspects the base), lookup baseline_routes -> routes -> old
decorators (prefix caveat), delete targets gated on the old body, rename targets on the new function's entry. A deleted
route passes only when the edited code still routes the path (round-1 fix). 490 tests on 3.12 and 3.10. Tuning set not
re-run (no tuning case has a route). Optional follow-ups: CI behavioural check of a decorator-only path change
(`route_targets` reading `baseline_routes`); a new catch-all route answering 404 could let a deleted 404-answering handler
pass; `ci.run` lacks the MAX_FUNCTIONS skipped note (pre-existing).

**7.1 done (2026-11-22, reviewer PASS round 2, committed on main).** See CLAUDE.md "Sprint 7.1". The MCP `impact`
tool, `/legacyguard:impact` and the session map resolve callers through imports; pre_edit and prompt_context stay on
names. Session map: parse cache plus 3 s budget (2.7 s for 8 changed functions on this repo, was 7.9 s uncached);
tool and skill: 20 s. 543 tests on 3.12 and 3.10. Optional follow-ups: the budget note gives a count, not names; Stop
hook end-to-end and ledger-lock hold time not measured; a per-session parse cache could cut repeated Stops further.

**7.6 Part A done (2026-11-22, committed on main).** See CLAUDE.md "Sprint 7.6 Part A" and
`docs/research/2026-11-sprint7-6-plan.md` (user decisions at its top). oasdiff for the OpenAPI contract file
(PreToolUse 0.8 s cap with parser fallback, Stop, CI; sibling refs only under the OS sandbox) and Django
`makemigrations --check` drift (no database, new items only; PostToolUse note, Stop and CI findings). Django is now
in `requirements-dev.txt` (installed in `.venv-dev` 6.1.3 and the 3.10 venv 5.2.19). Unverified: the real oasdiff
binary (never run here), Linux bwrap sibling-ref path, Django 6.0, a real Django project.

**7.6 Part B done (2026-11-26, plan reviewed in 3 rounds, build reviewer PASS round 2, committed on main).** See
CLAUDE.md "Sprint 7.6 Part B" and `docs/research/2026-11-sprint7-6b-plan.md` (user decisions at its top). The app's
generated OpenAPI (`app.openapi()`, FastAPI only) is built in both trees by `runner/lg_openapi.py` (baseline twice as a
noise filter, cached per session in `.legacyguard/app_openapi_base.json`) and diffed with oasdiff or the parser;
PostToolUse wake (also with no function targets), Stop finding that blocks once, CI annotation. Optional follow-ups:
run the real oasdiff on a generated spec (JSON loading, rule levels behind the noise filter, a pure `$ref` rename);
FastAPI with pydantic v1; a real FastAPI app's import cost; Linux bwrap.

**Process-group fix after Part B (2026-11-26, committed on main).** Part B's first CI run failed on Ubuntu: timed-out
sandboxed children survived under bwrap 0.11.1 (found with a temporary `diag/ci-durations` branch, deleted afterwards).
`os_sandbox.run` now kills the whole process group; see CLAUDE.md "Fix after Part B". Open: project code calling
`os.setsid()` at import escapes the kill on Linux (`--unshare-pid` or refusing setsid/setpgid would close it); a hung
child is no longer killed with the hook's process group on macOS or without an OS sandbox.

**7.6 Part C done (2026-11-26, plan reviewed in 3 rounds, build reviewer PASS round 2, committed on main).** See
CLAUDE.md "Sprint 7.6 Part C" and `docs/research/2026-11-sprint7-6c-plan.md` (user decisions at its top). squawk lints
`.sql` migrations under `contracts.db` (PreToolUse, Stop, CI), adds its breaking rules to the regex items, and falls
back to the regexes on any failure. The real squawk 2.74.0 was run once (JSON and positions confirmed, about 5 ms) and
is now in `requirements-dev.txt`, so CI runs the real-binary tests. Optional follow-ups: a squawk veto of regex hits in
comments and strings (D2 c); a version-gated short list of opt-in rules (D9); refusing a tool binary resolved inside
the project (squawk and oasdiff).

**7.6 Part D done (2026-11-26, plan reviewed in 3 rounds, build reviewer PASS round 1, committed on main).** See
CLAUDE.md "Sprint 7.6 Part D" and `docs/research/2026-11-sprint7-6d-plan.md` (user decisions and a build note at its
top). `buf breaking` on the `.proto` files under the new `contracts.proto` folder, at Stop and in CI, in a temp folder
with our own `buf.yaml` per side. buf 1.75.0 was run once here (checksum-verified) and is downloaded in CI. Optional
follow-ups: PreToolUse for buf (measured 0.09 s / 0.26 s, under the gate); a proto parser fallback; reading the module
layout from a project `buf.yaml`.

**7.5 done (2026-11-29, plan reviewed in 4 rounds, build reviewer PASS round 2, committed on main).** See CLAUDE.md
"Sprint 7.5" and `docs/research/2026-11-sprint7-5-plan.md` (user decisions at its top). Django routes from the URLconf,
diffed through the test client (`DEBUG=False` per route run), the database blocked in every Django process ("needs a
database"; ends a false pass under `io: stub`, but an added or removed query is now untested, not different), CSRF
randomness seeded, urls.py edits targeting baseline rows, a static `route:django <METHOD> <path>` break. D15 (a handler
absent in the old tree is not entered) applies to all frameworks. **D16 done** (see below). Optional follow-ups: the URLconf-cap report text says
"routes of edited handlers" for a urls.py edit; a session-map test for skipped routes and a Stop run end to end with
them; a test-database mode; DRF (7.5b); `Base.get` with a `super()` override in a subclass.

**Fix after 7.5 (name lookups, committed on main):** 7.5's first CI run (a416214) timed out test 29 on all macOS jobs
(Ubuntu green): `socket.getfqdn()` from Django's SMTP backend ran a real reverse lookup, which the worker did not block.
The worker now answers lookups about this machine locally and refuses every other name lookup; see CLAUDE.md "Fix after
7.5". Reviewer PASS round 2.

**D16 real-project check (2026-11-29, not committed code; write-up `docs/validation/2026-11-d16-bakerydemo.md`):** the user
chose wagtail/bakerydemo and allowed the clone and installs (scratchpad only). 646 route rows in 3.05 s (1 is a project
view; Wagtail serves pages through one catch-all), `django.setup()` 0.56 to 0.86 s, checks 0.7 to 1.5 s. None of 5 edits
was checked. **Two bugs, not fixed:** (1) a root urls.py with `urlpatterns +=` (Django's documented DEBUG static
pattern) makes `django_urls._urlpatterns_value` give up, so a removed route gets no static break and
`urlconf_route_targets` runs the first 6 rows of the file (Django admin), which read "verified": a false pass;
(2) "the handler the handler could not be traced" when a route's handler is outside the project (`diff.py` name fallback).

**Fix after 7.5 (URLconf reading, committed on main):** both D16 bugs fixed; see CLAUDE.md "Fix after 7.5 (URLconf
reading)" and `docs/research/2026-11-sprint7-5-fix-urlconf-plan.md`. Plan review REVISE in all 4 rounds (the user chose
to fold the round-4 test-spec corrections in and build); build review REVISE round 1 (three decisions not pinned by
tests), PASS round 2. It also fixed a false DIFFERENT found on the way: with warm workers, DEBUG-only routes read 200
against 404 on any view edit. 851 passed, 11 skipped on Python 3.12 and 3.10. The D16 rerun on the real project now
targets and breaks the right route.

**Pid-collision flake (fixed 2026-11-29):** an input number equal to a live pid was masked on one side only and read
"different" (`test_warm.py::test_process_ids_agree_across_warm_children` on f3a7621; very likely
`test_django_routes.py::test_29_warm_baseline_server_and_29b_function_settings` on 3d03cb0). Fixed with the
input-anchored `<pid or N>` token and `lg_codec.same`; see CLAUDE.md "Pid collisions with inputs" and
`docs/research/2026-11-pid-masking-plan.md`. Plan review PASS round 4; build review REVISE rounds 1-3 (unpinned sort and
state filters, a one-direction guard, an allowance that counted unmatched tokens, found by a fuzz), PASS round 4. Not
run: a local Linux bubblewrap run, and repeated CI runs (the flake was rare).

**Bug found in passing (fixed 2026-12-23, `config.spell_words`):** the README shows `os_sandbox: off`, but YAML loads unquoted `off` as False;
every caller does `str(...)` and gets "False", which `os_sandbox.active`/`wrap` do not treat as off, so the sandbox
stays on (fails safe, but silently). `behavioral_diff.cwd_mode: off` has the same problem (`str(... or "auto")` turns
False into "auto"). Fix in config loading (map False to "off") or quote the values in the README.

**Older queue:** see the top of this file for what is next (D4 and the DRF check D14 are done). Each needs its own plan and review. The 7.4 follow-ups (7.4b bwrap overlay, phase 2 imports, empty-mode rule, cwd masking) stay
queued. 7.6 Part A optional follow-ups: run the real oasdiff once (timing, JSON shape against `tests/oasdiff_fake.py`);
Linux bwrap sibling-ref path; Django 6.0 and a real Django project; Stop end to end through `stop_audit.handle`;
dedupe "not checked" notes at Stop.

**Flaky test to harden:** `tests/test_warm.py` process-id tests fail when the OS pid counter has wrapped below 1000
(pids under `PID_MASK_MIN` are deliberately not masked, the 6.8d limit). Seen once on 2026-11-21 (pytest ran as pid
465); passed once pids climbed again. The tests should skip or pin a pid when the current pid is below 1000.

7.2 follow-ups (not built, user's decision):
1. "Only compared inputs count" for functions and callers (routes already count only compared requests).
2. Harvest literal test-client `headers=` into route requests; any printed text names header names only, never values.
3. Handlers defined inside `create_app` (`<locals>` qualnames) get no route target; normalising the qualname would
   give them targets, though their entry still could not be traced.

## Known open follow-ups (small)
- 7.5b DRF: most routes on a database-backed project stay untested until a test-database mode exists; `REST_FRAMEWORK`
  settings edits and cross-module constants give no route target; a router imported under a name without "router" gets
  no static check. Full list in CLAUDE.md "Sprint 7.5b".
- Test skips: a full run can show a few extra skips when the macOS pid counter wraps below 1000 mid-run
  (`skip_if_low_pids`, 7 tests); rerun with `-rs` to confirm the reason.
- 7.7 characterize: inputs come only from the diff pipeline, so boundaries in conditions (`x < 100`) get no input at the
  constant (feed `examples._edit_guards` with a whole-function gate); clock reads on other threads and inside C
  extensions are not counted; not run on a real project, Linux bubblewrap, `--import-mode=importlib` or pytest-django.
- Pid fix, known limit (documented, pinned by `test_warm.py::test_known_limit_warm_child_ppid_reads_as_pid`): a warm child masks the server's pid as `<pid>`, which it needs for module-level pids captured before the fork. The server is also the child's real parent, so `os.getppid()` reads `<pid>` too. An edit from `return os.getpid()` to `return os.getppid()` is "verified" under warm workers and "different" under cold. The swap is hidden whenever the new side runs warm (both warm, or only the old side fell back to cold); an unchanged `getppid()` with one side warm and the other cold gives a false "different".
- Thread ids are still faked (6.8d: `threading.get_ident`, `get_native_id`, `Thread.ident`/`native_id` return small stable numbers to project code), so they carry the same OS-handoff risk as the old fake pid. Failure modes:
  - `sys._current_frames()[get_ident()]` and `threading._active[get_ident()]` give KeyError or the wrong entry;
  - `signal.pthread_kill(get_ident(), …)` gets a bogus pthread_t;
  - `ctypes.pythonapi.PyThreadState_SetAsyncExc(ident, …)` is a no-op;
  - on Linux, a fake `native_id` breaks `/proc/<pid>/task/<tid>` and psutil thread lookups.
  Proposed fix: keep the idents real and map them in `lg_codec.canon` to stable labels in first-seen order, as was done for pids. Not started.
- LegacyGuard stop-hook audit on this session flagged `install_determinism` as "before None, after AttributeError: module 'lg_codec' has no attribute 'set_pids'". That is a false positive: the new `lg_worker` was run against the old `lg_codec`, so an edit in one worker file that depends on an edit in a sibling worker file was not checked together. Hypothesis only, until someone confirms how the baseline/working-tree runs load sibling modules (the guard's own runner files vs the tree's). To investigate.
- Run 4: home-directory writes at import that are not cache-like are still refused (`~/.ansible/tmp`, which forced the ansible-4 swap; tornado-14's `IOLoop` write).
- Run 4: ansible-3's `parse_distribution_file_Debian` was "verified" on a placeholder `self` (54 inputs, every changed statement reached), possibly without the input that shows the bug. Not credited; not checked by hand.
- `inputs._grid_values` and `_fits_hint` still strip `|None` by substring, so `list[int|None]` loses element Nones there (6.8b note).
- `id()` values and the order of id-hashed sets are classified, not normalised, in the old-vs-old check; one false "different" was seen on a set of id-hashed objects (pre-existing).
- 6.8d: `Lock`/`Semaphore.acquire(timeout)`, selectors and socket timeouts do not advance the frozen clocks; a timed-out call after 200+ frozen readings is reported as a deadline loop.
- 6.8a: `os.path.exists`/`stat`/`listdir` do not see redirected (shadow) files; `_cache_like` is a name heuristic; a SIGKILLed warm server leaks its scratch folder in temp.
- 6.8c: bypass instance copies only top-level `__init__` assignments; the harvested `__init__` types path is untested end to end; the warm-server path has no dedicated test.
- Callers do not get guard or date inputs: `diff._merged_edit` merges only literals, fragments, numbers and regexes.
- Not verified on Linux bubblewrap or on a real Django project (7.6 drift ran on fixtures only). The 7.4 FICLONE clone path is untested on a real reflink file system (CI's ext4 picks copy).
- Untracked `.legacyguard/` and `.claude/worktrees/` are runtime state; do not commit them.
- Several untested-reason texts were never re-run by hand (run 4's groups were read from the raw reasons).

## Results so far
- **Held-out set 2 (9 bugs, run 4, the clean number to publish): 8 of 9 unchecked without the fix's tests, 1 of 9 found; with them 7 of 9 unchecked, 2 of 9 found (one only through the fix's own test literals).**
- Held-out set 1 (10 bugs, run 4): 7 of 10 unchecked, 2 of 10 found without the fix's tests (run 3: 8 of 10, 1 of 10); with them 6 of 10 unchecked, 2 of 10 found. Set 1 influenced Sprint 6.8 indirectly, through run 3's failure classes, so this is weaker evidence.
- Tuning set (9 bugs, run 4): 8 of 9 found in both modes; thefuck-1 regressed to unchecked (6.8d frozen pid). The fix brings it back to quiet without fix tests and detected with them, re-run alone. This reflects tuning.
- False alarms not measured (no change cases).
