# D14: DRF route diffing on a real project (tacticalrmm), results (2026-12-03)

Plan: `docs/research/2026-12-03-drf-check-plan.md` (selection rule, edit rule and predictions written before the
clone). Project chosen by that rule, not by hand: `amidaware/tacticalrmm` at `271759af3e0656f45c5bcb61ddc99841b7594803`
(Django 4.2.30, DRF 3.15.2). Guard at main after the cov follow-ups. No guard code was changed during the check.
Drivers and raw output: `/private/tmp/claude-501/lg-validation/realcheck-drf/` (`results.jsonl`, `run_all.log`,
`index.json`, `index_F1_as_shipped.json`); nothing from the clone is committed.

## 1. Setup and deviations from the plan

| # | Deviation | Why |
|---|---|---|
| D-1 | `django-allauth==65.2.0` installed from its sdist (`--no-binary=django-allauth`), not a wheel | no wheel exists; the package is pure Python and project modules import it, so (c) is met in spirit |
| D-2 | `tacticalrmm/local_settings.py` added in both trees, setting `LOG_DIR` to a temp folder | finding F1: as shipped, `django.setup()` is refused by the guard (see 4) |
| D-3 | the same file sets `BETA_API_ENABLED = True` | the `beta/v1` router (the project's only ViewSets) is mounted only with this flag; without it K5 had nothing to check |
| D-4 | pango installed with Homebrew (user approved) | `ee.reporting` imports weasyprint, which needs pango at import; the project's DEMO switch was rejected because it changes behaviour widely |

Venv from Python 3.12, uWSGI left out as planned. Config: `django_settings: tacticalrmm.settings`, env `GHACTIONS=1`,
mutants 0, cold workers.

## 2. Index

- 342 route rows, **336 with the view in the project**, built in 3.34 s. Methods: GET 124, POST 122, PUT 41,
  DELETE 40, PATCH 15. `method_source`: class 294, api_view 31, viewset 9, default 2. `drf_suffix_rows` 7,
  `drf_unread` 0.
- First `django.setup()` in a worker 3.69 s, later ones about 0.46 s.
- As shipped (before D-2) the index had **0 routes**: introspection exited 1 with no message and the decorator fallback
  found nothing (F1).

## 3. Edits (31, chosen by `find_edits.py` from the plan's rule)

123 targets in all. Status counts per kind and variant:

| Kind | Variant | Function targets | Route targets |
|---|---|---|---|
| K1 (ViewSet actions) | - | no matching definition (the ViewSets do not override actions) | - |
| K2 (APIView methods, 3) | noop / raise | 3 untested / 3 untested | 3 untested / 3 untested |
| K3 (`@api_view`, 3) | noop / raise | 5 untested / 5 untested | 4 untested / 4 untested |
| K4 (`has_permission`, 3) | noop / raise | 3 untested / 3 untested | 12 untested / 12 untested |
| K5 (`router.register` deleted, 2) | delete | - | 6 different, 6 untested |
| K6 (`path()` deleted, 2) | delete | - | 3 different |
| K7 (serializer class attr, 3) | attr | **0 targets** | 0 targets |
| K8 (plain functions, 3) | noop / raise | 18 untested / 18 untested | 6 untested / 6 untested |

Untested reasons (all 104 untested results):

| Reason | Count |
|---|---|
| route: every request was answered 401 before the handler ran, in both versions | 52 |
| function: could not run, the module resolved to the throwaway-folder copy (wrong tree, F2) | 34 |
| function: no inputs could be built for its signature | 20 |
| route / function: needs the network | 4 / 2 |
| function: needs a database connection | 2 |

- **No false alarm:** no noop edit gave `different`.
- **No behaviour change found:** none of the 15 raise edits was detected. Every route under them was answered 401
  before the handler; every function target was wrong-tree, uninputtable, or blocked.
- K5: each deleted registration gave 3 `route:django` breaks (GET list, GET detail, PUT detail) and its own 3 routes
  read different (404 against 401); the other router's routes in the same file were untested (401). The route reasons
  add that `urlpatterns` in `beta/v1/urls.py` cannot be read entry by entry (it is `router.urls` plus a list), which is
  true and expected.
- K6: `users/` gave 2 breaks (GET, POST) and 2 different; `agents/` `""` gave 1 break and 1 different. Correct.
- Timing: `targets_for` 0.01 to 1.74 s; `diff.run` 1.14 to 4.28 s, median 1.65 s per edit.

## 4. Findings

- **F1 (setup blocked by a log file):** the project's `LOGGING` has a `FileHandler` on
  `tacticalrmm/private/log/django_debug.log`. Opening it during `django.setup()` is a write into the project at
  import, which the guard refuses (6.8a redirects only cache-like paths). Result: `GuardBlocked` in every worker, an
  empty route index with no message, and every check untested. Any Django project that logs to a file inside the tree
  hits this. Not fixed.
- **F2 (Celery puts the cwd on `sys.path`):** `tacticalrmm/celery.py` creates `Celery(...)` at import; celery's
  `DjangoFixup.install` (`celery/fixups/django.py` line 79) runs `sys.path.insert(0, os.getcwd())`. The cwd is the
  throwaway clone of the tree (Sprint 7.4), so project modules imported after that come from the copy and
  `run_function` reports the wrong tree for every function target (34 results). Confirmed with a traced
  `sys.path.insert`. Any Django project using Celery's Django fixup hits this. Not fixed.
- **401 before the handler:** the default `IsAuthenticated` with knox answers every anonymous request 401, so no
  handler, and no custom permission class, runs. This is the expected 7.2a rule working, but it means a typical
  authenticated DRF API gets no behavioural route check today. Sending credentials would need a test user, so a
  database.
- **K7 has no targets here:** this project instantiates serializers inside handlers instead of naming them in
  `serializer_class`, so `drf.refs` has none and class-attribute edits reach no route. Not wrong, but the 7.5b
  class-attribute path is not exercised on this project.
- The login and credential-check views (`AllowAny`) did run, and answered "needs the network" (they reach redis or a
  lookup before answering), so no `AllowAny` view gave a comparable response.

## 5. Predictions against outcomes

| Prediction (plan §5) | Outcome |
|---|---|
| Project rows a much larger share than bakerydemo's 1 of 646 | right: 336 of 342 |
| Most rows from APIView and `@api_view`; ViewSet rows from `beta/v1` | right: 294 class, 31 api_view, 9 viewset |
| K1-K3 raise: routes untested (401) | right for routes; function targets were untested for F2, which was not predicted |
| An `AllowAny` view gives different | wrong: the two matched `AllowAny` views needed the network |
| Noop: untested, never different | right: 0 false alarms |
| K4 raise: different (permission runs for anonymous) | **wrong**: `IsAuthenticated` comes first in `permission_classes` and answers 401 before the custom class runs |
| K5 / K6: one break per removed route method | right (3 per registration, 2 and 1 per path) |
| K7: class-attribute targets, never verified | **wrong**: 0 targets (serializers not named on views) |
| K8: raise different when inputs can be built | not reached: inputs built for none of the raise targets that ran, the rest F2 or blocked |
| `django.setup()` 1 to 3 s cold | first 3.69 s (over), later 0.46 s |

## 6. What this says

On a real, authenticated, database-backed DRF project the static checks work (K5, K6 correct, no noise) and the
guard gave no false alarm, but the behavioural route and function checks found nothing: 0 of 15 behaviour-changing
edits detected, every one untested with a stated reason. Two of the causes are guard problems that hit whole classes
of Django projects (F1 log files at setup, F2 Celery's cwd path); the others (401 before the handler, database) are
known limits that need a credentials and test-database mode.

## 7. Unchecked

- Warm workers (all runs cold); `ci.run` and the Stop audit on this project; Linux bubblewrap.
- Detection after F1 and F2 are fixed (unknown how many of the 34 wrong-tree targets would then run).
- K1 (no matching definitions) and K7's class-attribute path on a real project.
- Django 4.2 now ran for indexing and diffing; DRF 3.15.2 ran (tests pin 3.18.3). Django 6.0 still not run.

## 8. Rerun after the F1 and F2 fixes (2026-12-03)

Fixes: `docs/research/2026-12-03-f1-f2-django-setup-plan.md` (D1-D4 all (a)). Same pin, same 31 edits from
`edits.json`, deviation D-2 (the `LOG_DIR` override) **dropped**; D-1, D-3, D-4 kept. Output `fix-index.json`,
`fix-results.jsonl`, `fix-run_all.log` in the same folder.

- **Index:** builds as shipped: 342 rows from the framework, `routes_introspect_error` empty, 2.77 s. Before the fix,
  without the override, it was 0 rows from the decorators with no message. The project's own
  `tacticalrmm/private/log/django_debug.log` is byte-identical after the run (the handler wrote to the shadow copy).
- **Static checks:** every break identical to the first run (K5 3 per registration, K6 2 and 1).
- **F2:** all 34 `wrong_tree` function results now run in the tree. They became: 22 untested "no input ran to
  completion" (every input raised before the end; the guessed inputs pass strings where the view expects a request),
  7 "needs a database", 2 "needs the network", and **3 different**.
- **The 3 differences** are the K2 raise edits (`CheckCredsV2.post`, `LoginViewV2.post`,
  `GetDeleteActiveLoginSessionsPerUser.get`), found by calling the method directly with inputs from literal calls in
  the repo, e.g. `post(request='/reporting/assets/')`: old raises `AttributeError: 'str' object has no attribute
  'data'`, new raises `ValueError: lg-probe`. The difference is real (the edit raises before the old failure), but the
  input is not a request, so this is weak evidence: a bug placed later in those methods would not be seen.
- **No false alarm:** no noop edit read different (29 function and 25 route results untested). Routes: 52 still
  401-untested.
- Timing: `diff.run` median 2.61 s per edit (1.73 to 7.75 s), up from 1.65 s, because functions now run.
- Prediction (plan, written before the rerun): index builds without the override, the 34 become runnable and most then
  read untested for other reasons, routes stay 401: **right**. Same project the findings came from: not independent.
