# D14: Sprint 7.5b DRF route diffing on a real project, plan (2026-12-03)

D14 of the 7.5b plan (`2026-11-sprint7-5b-plan.md`): a real-project check of Django REST framework support. The user
asked Claude to choose the project, without confirmation bias. Everything in this file, the selection rule, the edit
rule and the predictions, is written **before** the clone is made or any guard run is seen. Results go to
`docs/validation/2026-12-03-drf-tacticalrmm.md`; deviations from this plan are listed there, never folded in silently.

## 1. Selection rule (fixed before looking at candidates)

GitHub search `topic:django-rest-framework language:Python pushed:>2026-06-01 archived:false`, sorted by stars,
descending (run 2026-12-03). Take the first repository that meets all of:

- (a) an application (a deployable project with its own models and URLconf), not a library or a DRF add-on;
- (b) it routes DRF views (ViewSets on a router, or APIView / `@api_view` views);
- (c) its Python requirements install on Python 3.12 (macOS arm64) from wheels; a requirement with no wheel is left out
  only when no project module imports it, and that is recorded;
- (d) its settings import without a running database or other service (the project's own CI settings count);
- (e) not on either held-out list, and not from the organisation of a held-out project.

Log, in order: (1) the `awx` repository: rejected by (e) (its organisation is a held-out-set-2 project). (2)
`amidaware/tacticalrmm`: (a) yes (Django RMM server, `api/tacticalrmm`); (b) yes (`beta/v1` has a `DefaultRouter` with
ViewSets; the other apps use APIView classes and `@api_view` functions); (d) yes with the project's CI switch
`GHACTIONS=1` (sets a PostgreSQL `DATABASES`, which is never connected at import, and the hosts the settings need);
(e) yes. (c) is checked at setup; if it fails, (3) `AdventureLog` is checked the same way, and so on. The license is
the project's own source-available license: the clone is used only to run the check and nothing from it is committed.

Pinned: `amidaware/tacticalrmm` at `271759af3e0656f45c5bcb61ddc99841b7594803` (develop, 2026-11-05). Django 4.2.30,
DRF 3.15.2 (the project's pins). The guard's own tests ran DRF 3.18.3 and Django 5.2/6.1, so this also reaches two
versions nobody ran (Django 4.2 was listed as unverified in Sprint 7.5).

## 2. Setup

- Clone into `/private/tmp/claude-501/lg-validation/repos/tacticalrmm-271759af`, checkout the pin.
- Venv `/private/tmp/claude-501/lg-validation/envs/tacticalrmm-271759af` from `/opt/homebrew/bin/python3.12`;
  `pip install --only-binary=:all: -r api/tacticalrmm/requirements.txt` minus `uWSGI` (an application server with no
  wheel; `settings.py` imports `uwsgi` inside `try/except ImportError`, and the pip package does not provide that
  module anyway). Anything else that fails is recorded under (c).
- Project root for the guard: a git-initialised copy of `api/tacticalrmm` (session layout as in D16: work tree plus a
  baseline copy), config `django_settings: tacticalrmm.settings`, `behavioral_diff.env: {GHACTIONS: "1"}`,
  `python:` the venv, mutants off (as in D16), cold workers.
- Drivers live in `realcheck-drf/` beside the other check folders; nothing from the clone is committed.

## 3. What is measured

1. **Index:** `indexer.refresh` time; route rows by method; rows per `method_source` (viewset, CBV, function);
   `drf_unread`, `drf_suffix_rows`, `drf_version` meta; rows whose view is in the project.
2. **Edits**, one at a time on the work tree, each restored afterwards; per edit: `engine.targets_for` (targets and
   their kinds), `diff.run` (status, reason, inputs), and for urls.py or router edits `checks._django_breaks` plus
   `checks._drf_breaks`; wall time of each step.

## 4. Edit rule (mechanical, fixed now)

Targets are found by a script (ast), never chosen by hand: project `.py` files under `api/tacticalrmm` except tests
and migrations, in sorted path order; for each kind, the **first 3** matching definitions (first 2 for K5-K6).

| Kind | Matching definition | Edits |
|---|---|---|
| K1 | a method named `list`, `retrieve`, `create`, `update`, `partial_update` or `destroy` in a class whose bases include a name ending `ViewSet` | `noop` and `raise` |
| K2 | a `get`/`post`/`put`/`patch`/`delete` method of a class whose bases include a name ending `APIView` or `View` | `noop` and `raise` |
| K3 | a function decorated with `api_view(...)` | `noop` and `raise` |
| K4 | a `has_permission` or `has_object_permission` method in a class whose bases include a name ending `Permission` | `noop` and `raise` |
| K5 | a `<router>.register(...)` call (statement) | delete the statement |
| K6 | the first `path(...)` element of a literal `urlpatterns` list in an app `urls.py` | delete the element |
| K7 | a class whose bases include a name ending `Serializer` | add a class attribute `lg_probe = 1` as its first statement |
| K8 | a plain module-level function (not a view, not in `views.py`) | `noop` and `raise` |

`noop`: insert `_lg_probe = 0` as the first body statement (after a docstring): behaviour-preserving. `raise`: insert
`raise ValueError("lg-probe")` as the first body statement: changes behaviour on every call that enters the body.

## 5. Predictions (written before any run)

- Index: most project rows come from APIView classes and `@api_view` functions; the `beta/v1` router gives ViewSet rows
  (one per action). Django admin is not mounted by name in most apps here, so the share of project rows is much higher
  than bakerydemo's 1 of 646.
- **Default permission is `IsAuthenticated` with knox token auth.** Requests carry no credentials, so most route
  requests are answered 401 or 403 before the handler runs. Prediction for K1-K3 `raise`: **untested** ("every request
  was answered 401/403 before the handler ran"), not different, for every view that keeps the default permission.
  A view with `AllowAny` (if any is matched) should give **different**.
- K1-K3 `noop`: untested (same reason). A `different` here would be a false alarm.
- K4 `raise`: different if the permission class runs for an anonymous request (DRF checks permissions after
  authentication, so `has_permission` does run for anonymous users); `has_object_permission` needs an object, so
  untested ("needs a database").
- K5: a `route:django METHOD path` break per removed router route (static check). K6: a break per method of the removed
  path's rows.
- K7: routes of views naming the serializer get targets with basis "class attribute" and are never verified.
- K8: plain-function diff; `raise` different when inputs can be built, else untested; `noop` verified or untested.
- Timing: `django.setup()` heavier than bakerydemo (many apps, channels, allauth): 1 to 3 s per cold worker.

## 6. Rules

- No guard code changes during the check. Findings are reported, not fixed here; a fix gets its own plan.
- Run one thing at a time (no parallel pytest or guard runs).
- Report every target kind and status, including the ones that read badly. Unchecked items are listed.
