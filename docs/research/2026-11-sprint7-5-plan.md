# Sprint 7.5 build spec: Django route diffing (ROADMAP C3, Django part)

Researcher agent, 2026-11-27, main at f3a7621 (Task 7.6 Part D on top). **Reviewer rounds 1-3: REVISE; all revised below. Round 4: PASS.**

**User decisions (coordinator fills this in):**

- 2026-11-27, asked after reviewer PASS (round 4):
  - **D2:** (a) block database connections in every Django process, functions included ("needs a database").
  - **D15:** (a) a handler absent in the old tree is not entered, for all frameworks.
  - **D10:** (a) 7.5 is plain Django only; 7.5b may download `djangorestframework` (dev venvs and CI) when it starts. 7.5 downloads nothing.
  - **D1, D3-D9, D11-D14, D17:** accepted as recommended (D17 (b): test environment set up and torn down per route run only).
  - **D16:** asked after the build (which real Django project, and whether cloning it is allowed).
- 2026-11-29, asked after the build:
  - **D16:** wagtail/bakerydemo; cloning it and pip-installing its requirements into a throwaway scratchpad venv is allowed. Nothing from it is committed.
- Reviewer round-4 optional items to take in the build: test 29 reads counters through `diff._run_worker(...)` (as
  `tests/test_warm.py` line 152 does), not `differ.run`; when `include()` is given a module object, record its `__name__`.

**Reviewer corrections (reviewer fills this in; they override anything below):**

-

**Round-1 corrections (reviewer, 2026-11-27), folded in; each marked "R1-n" where it lands. They override earlier
text.**
- R1-1 The untested rule is restated from `compare_one` (diff.py 613-647): differences are checked first; with no
  difference, **any** request with `blocked_kinds` makes the whole route untested with the block reason, even when
  other requests were compared and reached every changed statement. Fixed in §0 item 4, D2, D3, §8; new test 15b.
- R1-2 D2 also turns a real difference into untested when an edit adds or removes a DB call (one side blocked, the
  other returns). Said in D2 and §9; new test 15c. Today's false pass is confirmed by the reviewer's probe. No
  validation doc mentions Django, so the tuning and held-out numbers do not move; the "unverified" about them is
  dropped.
- R1-3 The dummy backend (`DATABASES = {}`) overrides `ensure_connection` and `_cursor` (dummy/base.py 59-60); a
  base-class patch misses it (re-run here: `type(connections["default"]).ensure_connection is not` the base's, and the
  patched base was never called). The patch now goes on `type(connections[alias])` for every configured alias
  (`ensure_connection`, and `_cursor` where the class overrides it) plus the base class (§5.10). New test 15d;
  acceptance criterion 3 extended.
- R1-4 `setup_test_environment` placement is one rule now: new **D17**, recommended (b) call it in `_django_caller`
  with `teardown_test_environment()` after each route run, never in the warm server or in `setup_django`. Measured:
  set-up plus teardown 11-13 µs, and teardown restores `DEBUG`, `ALLOWED_HOSTS` and the e-mail backend (probe, both
  versions). D13, §5.10, §5.11, §9 rewritten; new test 29b (function reading `settings.DEBUG` and sending mail gives the
  same result warm and cold, with and without a route target in the same check).
- R1-5 D7 rewritten: `django/middleware/csrf.py:18` imports `get_random_string` by name, so replacing that function does
  not reach CSRF. Instead the module global `django.utils.crypto.secrets` (read per call, crypto.py 77 / 62) is replaced
  by a seeded object whose `choice` is reseeded in `reset_determinism`, keeping the real `compare_digest`. Probe (both
  versions): two `_get_new_csrf_string()` calls after reseeding gave the same value. Installed in `setup_django`
  (cold, per child in the work server) and inherited by warm baseline children; reseeded per input. Test 21 rewritten.
- R1-6 D1: INTROSPECT calls `prepare(request, with_django=bool(DJANGO) and not APP)`, so with `app:` set the settings
  were never set up there. INTROSPECT now runs `setup_django` whenever `django_settings` is set (§5.3). New tests 7b,
  7c for the handler branch and `django_mode` from the `route_framework` meta.
- R1-7 D15 corrected: `/legacyguard index` can rebuild `routes` mid-session, so a session can have rows for new
  handlers. "Absent" now uses the same test `run_function` uses for "missing" (lg_worker.py 1685-1688: an
  `AttributeError`, or a `ModuleNotFoundError` for the handler's own module), so a new handler in a brand-new file is
  absent too. Test 27 extended (new-file handler, post-re-index session). `ci.run` and `tools/validate.py` results may
  change; not to be checked on held-out sets.
- R1-8 Every decision is now pinned by a test or dropped: D12 (test 18b), D14 (18c), D3 (15e), D4 fallback (11b), D8
  `include()` and pairing by name (26b, 26c), D10 index note (7d), async view (13b).
- R1-9 Acceptance criterion 6 is structural now (the child does not import the URLconf again; with D17 (b),
  `setup_test_environment` is called once per route run and torn down); timing stays a log line (test 29, 30).
- R1-10 D9 uses one waiver key, one break per method from the index rows. (Superseded by R2-2: the key is
  `route:django <METHOD> <path>`, matching the Flask/FastAPI `route:{owner} {method} {path}` shape of checks.py 221, 269.)
- R1-11 A urls.py view swap with identical output stays untested (test 25), and the reason now names the new view
  expression: "the edited URLconf now routes it to `views.hello2`" (§5.6 `route_note`, §5.9).
- Optional items taken: D5 records each view class's runtime MRO (project classes only) at introspection instead of
  static base resolution; D11 treats "duplicate column name" as success; `urlconf_file`/`view_file` are stored relative
  like `handler_file`; `block_django_db` also applies to `lg_migrations.py` (it calls `prepare(with_django=True)`,
  line 126; makemigrations never connects after its patches, so this only turns a stray connection into a recorded
  block); the D5 per-handler cap is Django only; `seen["env_note"]` is dropped (a failed test-environment set-up makes
  the route untested with that reason); GuardBlocked through asgiref is in §10.

**Round-2 corrections (reviewer, 2026-11-27), folded in; each marked "R2-n" where it lands. They override earlier
text, round 1 included.**
- R2-1 Aliases come from `connections.settings` (iterating `connections`), not `settings.DATABASES`: with
  `DATABASES = {}` Django adds `"default"` (dummy engine) only when `connections.settings` is first read (reviewer probe,
  both versions). New probe here (both versions, `DATABASES = {}`): `list(connections.settings)` gave `['default']`
  (`django.db.backends.dummy.base`). Patching only `ensure_connection` and `_cursor` made `ensure_connection()` and
  `cursor()` raise `GuardBlocked`, but **an ORM `count()` still raised the dummy's `ImproperlyConfigured`**, because
  the dummy module assigns its `complain` function to ten class attributes (`quote_name`, `_cursor`,
  `ensure_connection`, `_commit`, `_set_autocommit`, introspection methods; dummy/base.py 20-67) and query compilation
  reaches `ops.quote_name` first. Replacing every class attribute in the backend module that `is complain` with the
  guard made the ORM `count()` raise `GuardBlocked` with `BLOCKS == ['database']` (both versions). §5.10 and D2 now
  say both steps; test 15d pins the ORM path.
- R2-2 D9 key is `route:django <METHOD> <path>`: the Flask/FastAPI "route removed" key is `route:{owner} {method}
  {path}` (checks.py 221-222 `_routes_of`, used at 269, e.g. `route:app GET /x`); `route:<METHOD> <path>` is the
  OpenAPI parser's item (contracts_parse.py 42). R1-10, D9, §5.7, test 24 and acceptance criterion 4 agree.
- R2-3 INTROSPECT with `APP` set ignores `django_error` unless the loaded object is a Django `BaseHandler`, so a
  Flask/FastAPI app in a repo whose Django settings fail to import keeps its framework rows (§5.3); new test 7e.
- R2-4 Acceptance criterion 3 is limited to the sqlite and dummy backends (no other driver is installed in either
  venv); other backends move to §10.
- R2-5 §5.7 finds the rows of a removed `include()` entry the way §5.6 does (rows from the included URLconf or deeper,
  or whose display path starts with the entry's prefix), so test 26b's break per method per row holds.
- Optional items taken: §5.9 states that a test-environment set-up failure reads "could not run: the Django test
  environment could not be set up: ..." through `compare_one`'s generic branch on purpose, and that a failure on the
  new tree only is untested, not broken; D17 and §9 note that the Django template engine reads `settings.DEBUG` once
  when it is built (template/backends/django.py 23, `options.setdefault("debug", settings.DEBUG)`), so the first run
  in a process fixes template `debug`, which changes no compared value (it affects template error pages and
  `{% debug %}`-style context only); the D3 suffix applies to route results only; test 29 gets its counters from a
  `django` field the worker adds to each route result (so a forked child reports them in its result file); §5.7 files
  the break under `rel` (the URLconf) on purpose, not `contract_file`, because a Django route lives in that file and
  there is no OpenAPI document for it.

**Round-3 corrections (reviewer, 2026-11-27), folded in; marked "R3-1" where they land.**
- R3-1 Test 29 read fields nothing defined. §5.11: `django_warm` adds every URLconf module it imports to
  `STATE["warm"]`, because the ping reply lists only `sorted(STATE["warm"])` (lg_server.py 134) and only `_warm()`
  fills it today, so an included `api.urls` would otherwise not be listed; the ping reply gains `"django_env":
  hasattr(_TestState, "saved_data")` (False when Django is not loaded), which is safe because `warm.py` reads only
  `.get("ok")` from replies (warm.py 102, 116). §5.10: the route result's `django` field is defined (per route run,
  written after `close()`, never compared). Test 29 now names both.
- Optional items taken: §8 says the empty-`DATABASES` guard also blocks SQL-text-only code (`str(qs.query)`), which on
  sqlite runs and is compared; §5.10 says the guard should change nothing in `lg_migrations.py` (makemigrations skips
  the history check for the dummy backend, makemigrations.py 151, and 7.6 Part A already no-ops that check), with the
  drift tests in test 31 as the regression check.

Self-contained: the implementer should not need the 7.2 plan, but this part reuses 7.2a/7.2b code
(`engine.route_targets`, `engine.removed_route_targets`, `routes.old_handler_routes`, `diff._route_facts`,
`diff._route_verdict`, `diff._deleted_verdict`, `lg_worker.run_route`, `_route_tracer`, `_handler_span`) and the 7.6
Part A Django set-up (`lg_worker.setup_django`, `prepare(with_django=...)`, config key `django_settings`).
Spec origin: `docs/research/2026-11-sprint7.md` row 7.5 (unreviewed sketch), `docs/ROADMAP.md` C3.

Fixtures in this plan are generic shapes (a project `config/` + an app `shop/` with `Item`, `ItemView`, `hello`,
`submit`, an included `api/` URLconf with a namespace). None of the held-out cases in `docs/validation/holdout-set.md`
or `holdout-set-2.md` is used or named.

Nothing was downloaded, installed, cloned or committed. Every Django claim below was read in the installed source of
**Django 6.1.3** (`.venv-dev`, Python 3.12.16) and **Django 5.2.19** (`/private/tmp/claude-501/venv310`, Python 3.10.22);
line numbers are given as 6.1.3 / 5.2.19. Measurements were taken on a small fixture project in the session scratchpad
(`.../scratchpad/djsite`, 9 URL patterns, 3 middleware-relevant settings), never in the repo. Django REST framework is
not installed anywhere on this machine, so every DRF statement is **unverified** (D10).

## What the sketch got right, and what it missed

| Sketch (sprint7.md row 7.5) | What the source and the probes say |
|---|---|
| `cb.view_class`, one row per defined method in `http_method_names` minus head/options/trace, handler `ViewClass.get` | **Confirmed.** `View.as_view` sets `view.view_class = cls` (`views/generic/base.py` 107 / 107) and leaves `__qualname__` as `View.as_view.<locals>.view` on purpose (comment at 108-110). `http_method_names` is `get, post, put, patch, delete, head, options, trace` (43 / 43). Probe: `ItemView` gave `GET` and `POST` rows with handler `ItemView.get` / `ItemView.post` on both versions. **Missed:** the handler should be the class that *defines* the method (`getattr(cls, m).__qualname__`, e.g. `Mixin.get`), and hook methods (`get_queryset`, `get_context_data`, `dispatch`, `form_valid`) are where most CBV edits land; they are not handlers (D5). |
| Function views: GET plus methods seen in tests | **Partly.** `require_http_methods(list)` keeps the list in the wrapper's closure (`views/decorators/http.py` 20-56 / 21-57; `require_GET`, `require_POST`, `require_safe` are instances, 70-77). Probe: reading the `request_method_list` free variable while walking `__wrapped__` gave `['POST']` for a `@require_POST` view and `['GET','PUT']` for `@require_http_methods(["GET","PUT"])`, `None` for a plain view, on both versions. So the declared list is used when present; GET plus test-seen methods only when it is absent (D4). |
| Store `url_name`; `reverse("name", args=[...])` in tests turned into paths | **Sound.** Names are per pattern (`URLPattern.name`, resolvers.py 427); namespaces come from each `URLResolver.namespace` (514) on the way down. Probe: walking `get_resolver().url_patterns` and joining namespaces gave `api:thing` for an `include("api.urls", namespace="api")`; `reverse("api:thing", args=[...])` matched. Static reading of `reverse(...)` with literal args is new code (5.3). |
| Regex patterns to placeholders | **Sound, and there is a better source.** `str(RegexPattern)` is the raw regex (238 / 238), so the existing walk stores `/^legacy/(?P<year>[0-9]{4})/$` as the path today. Every pattern (route or regex) exposes a compiled `.regex`; concatenating the segments' `regex.pattern` gives one regex per endpoint, and LegacyGuard's own `feedback._regex_examples` turned each of the fixture's 8 composed regexes into a matching concrete path (`items/0/`, `legacy/0000/`, `api/things/00000000-0000-0000-0000-000000000000/`). Display path: placeholders; matching and sampling: the regex (5.3). |
| `setup_test_environment()` with the RuntimeError guarded | **Confirmed**, with one correction: call it as **`setup_test_environment(debug=False)`**. A second call raises `RuntimeError("setup_test_environment() was already called ...")` (test/utils.py 125-130 / 126-131; probe printed the message). It adds `"testserver"` to `ALLOWED_HOSTS` (140 / 141), sets `DEBUG` to its `debug` argument, which defaults to the project's own `settings.DEBUG` (132-143), swaps the e-mail backend for locmem and instruments template rendering. Django's own runner passes `debug=False` (`test/runner.py` 454, 906; `debug_mode=False` default). With `DEBUG=True` the 404 page is the technical page that **lists every URL pattern** and the 500 page is the traceback page, so any urls.py edit would change every 404 body. Probe: fixture settings have `DEBUG = True`; with `debug=False` the 404 and 500 bodies were the short plain pages. R1-4: it is called per route run and undone with `teardown_test_environment()` (D17), so the guard against a second call is only defensive: `hasattr(django.test.utils._TestState, "saved_data")` (class at 116 / 117), not catching every RuntimeError. |
| `Client(raise_request_exception=False)` | **Confirmed.** Signature `Client(enforce_csrf_checks=False, raise_request_exception=True, ...)` (test/client.py 1053-1054 / 1052-1053). The exception is still kept: `check_exception` sets `response.exc_info` (800 / 800) from the `got_request_exception` signal (1084 / 1083). CSRF: `enforce_csrf_checks=False` makes the handler set `request._dont_enforce_csrf_checks = True` (183 / 183), so `CsrfViewMiddleware` lets POSTs through; probe: POST to a CBV with `CsrfViewMiddleware` on gave 201. |
| A 500 is compared by exception type and message, not the DEBUG page | **Confirmed.** Only uncaught exceptions send `got_request_exception` (core/handlers/exception.py 141 / 140); `Http404`, `PermissionDenied`, `BadRequest`, `SuspiciousOperation` become 404/403/400 responses without it (65-127). Probe: a view raising `ValueError("bad value 1")` gave status 500 with `exc_info` `('ValueError', 'bad value 1')`; the 404 had `exc_info` None. |
| `connection.execute_wrapper`: a view touching the database is untested "needs a database" | **Wrong hook.** `execute_wrapper` exists (db/backends/base/base.py 769 / 772), but it wraps `cursor.execute`, which runs only **after** `ensure_connection()` (271; called from `_cursor` 296 and the transaction helpers 454, 473). The connection attempt comes first, and in the worker it does not reach a database: under the default `io: stub` the sqlite3 connect is LegacyGuard's `FakeConnection`, and Django's backend fails on it. Probe: `GET /count/` (an ORM `count()`) gave **500 `AttributeError: 'FakeConnection' object has no attribute 'create_function'` in both trees**, which compares equal; under `io: block` it raised `GuardBlocked: database is blocked`. Patching `BaseDatabaseWrapper.ensure_connection` to record a `database` block and raise `GuardBlocked` gave the clean outcome (probe: `RAISED GuardBlocked`, the next request in the same client worked). R1-3: the dummy backend used for `DATABASES = {}` overrides `ensure_connection` and `_cursor` (dummy/base.py 59-60), so the patch must also go on each connection's own class. D2. |
| Warm `get_resolver().url_patterns` in the baseline server | **Confirmed and measured.** `get_resolver` is `functools.cache`d per urlconf (resolvers.py 108-116); `url_patterns` and `urlconf_module` are `cached_property` (719-740), so included URLconfs are imported lazily on first use. Probe: a forked child after `django.setup()` only took 35.5 ms (6.1.3) / 42.7 ms (5.2.19) for a client plus 5 requests; after warming the URLconf tree, `ClientHandler().load_middleware()` and the test environment in the parent, 5.3 / 5.8 ms (section 3). |
| (not mentioned) how `app:` names a Django project | Today Django mode is `django_settings` set and `app` empty (`indexer/routes.INTROSPECT`: `DJANGO and not APP`); `route_targets` and `removed_route_targets` return nothing without `app` (engine.py 210, 286), so Django gets ANY rows that are never used (`routes_diff.routes_for` drops ANY). The test client never needs a WSGI object: `ClientHandler` is a `BaseHandler` built from settings (client.py 158-211). D1. |
| (not mentioned) urls.py edits | Today an edit to `urls.py` gives no target at all: `urlpatterns` is a module constant no function reads. D8 reuses the 7.2b `baseline_routes` table. |
| (not mentioned) randomness | CSRF tokens and session keys come from `get_random_string`, which uses `secrets.choice` (utils/crypto.py 77 / 62); the worker's determinism does not cover `secrets` (no match in `lg_worker.py`). A template with `{% csrf_token %}` therefore differs between OLD-A and OLD-B and is dropped as non-deterministic (inferred from source; not run). `middleware/csrf.py` line 18 imports `get_random_string` by name, so only replacing the module global `django.utils.crypto.secrets` reaches it (probe: repeatable after reseeding; R1-5). D7. |

## 0. Summary

When the config has `django_settings` and no `app:` (or `app:` names a Django WSGI/ASGI handler, D1), route diffing
works for Django the way it works for Flask and FastAPI since 7.2a/7.2b:

1. **Index** (`indexer/routes.INTROSPECT`, Django branch rewritten; `setup_django` runs whenever `django_settings` is
   set, R1-6): walk `get_resolver().url_patterns` under the worker set-up and the OS sandbox. One row per endpoint and
   method, with the full display path (Django placeholders `<int:pk>`, regex groups turned into `<name>`), the composed
   regex, the converters' regexes, the namespaced URL name, the declaring URLconf file (relative) and its own pattern
   text, the view class (relative file) and its runtime MRO restricted to project classes, and where the methods came
   from. CBV: one row per method the class has (`http_method_names` minus head/options/trace), handler = the defining
   class's method. Function view: the `require_http_methods` list when present, else one `GET` row marked
   `method_source="default"`.
2. **Targets** (`engine.route_targets`): a Django route is a target when its handler is an edited function or caller
   (as today), or when an edited method belongs to its view class or a project class in its recorded MRO (D5). Function
   views without a declared list also get the methods literal test calls use (D4). New `engine.urlconf_route_targets`:
   an edit to a URLconf file targets the baseline routes of the `urlpatterns` entries the edit changed or removed (D8).
   `removed_route_targets` works in Django mode too.
3. **Requests** (`routes_diff`): literal test-client calls whose URL matches the route's regex, or that pass
   `reverse("name", args/kwargs literals)`; Django form data (`client.post(url, {...})`) and JSON
   (`content_type="application/json"`); then generated paths from converters (int/str/slug/uuid/path samples, regex
   samples for regex groups and custom converters).
4. **Worker** (`lg_worker._django_caller`): per route run, `setup_test_environment(debug=False)`, Django's test
   `Client(raise_request_exception=False)`, and `teardown_test_environment()` when the route's requests are done
   (D17 b, R1-4); cookies cleared before each request; the URLconf tree and the middleware chain loaded during set-up;
   `routed` from `resolve()` made method-aware (a CBV without that method, or a declared list without it, is unmatched,
   like Starlette's partial match). Responses compare status, content type and body; a 500 with `exc_info` compares the
   exception type and scrubbed message instead of the body (D6). Database connections are refused at
   `ensure_connection` (on the base class and on each configured connection's own class, R1-3) as a `database` block.
   **R1-1:** by the existing rule in `compare_one`, a route with no difference is untested "needs a database" as soon
   as **any** request was blocked, even if other requests were compared and reached every changed statement; a
   difference on the other requests still wins (differences are checked first). **R1-2:** a request blocked in one tree
   is not compared, so an edit that adds or removes a database call is untested, not `different` (D2).
5. **Verdicts**: unchanged 7.2a/7.2b rules (`_route_facts`, `_route_verdict`, `_deleted_verdict`), plus one change:
   a handler that is **absent** in the old tree (the same test `run_function` uses for "missing": an attribute missing
   after its module imported, or a `ModuleNotFoundError` for the handler's own module) reports `entered` False instead
   of None, so "the route is new in this edit" can fire for a CBV that gained a method or a handler in a new file (D15).
6. **Warm baseline server**: after `django.setup()` the server also loads the URLconf tree and the middleware modules
   once, and installs the D2 and D7 patches; it never calls `setup_test_environment` (D13, D17).

Out of scope (D10): DRF ViewSets and routers (DRF is not installed here; verifying needs a download).

## 1. Open decisions for the user (each with a recommendation)

| # | Decision | Recommendation |
|---|---|---|
| D1 | How `app:` names a Django project. (a) Django mode when `django_settings` is set and `app` is empty (today's INTROSPECT rule, and what auto-setup writes); additionally, an `app:` whose loaded object is a `django.core.handlers.base.BaseHandler` (`config.wsgi:application`, `config.asgi:application`) switches the worker and INTROSPECT to the Django branch, never calls the handler, and needs `django_settings` too; (b) require a sentinel `app: django`; (c) require the WSGI reference. | **(a).** The test client builds its own handler from settings (`ClientHandler(BaseHandler)`, client.py 158-211), so the WSGI object adds nothing; auto-setup already writes `django_settings` from the pytest config or `manage.py` (`autosetup._django_settings`), so Django projects need no new config. R1-6: today INTROSPECT calls `prepare(request, with_django=bool(DJANGO) and not APP)`, so with `app:` set the settings are never set up there and `load_app("config.wsgi:application")` would set them up from `wsgi.py`'s `setdefault`. Fixed: INTROSPECT (and the worker, which already does) runs `setup_django` **before** `load_app` whenever `django_settings` is set, so `DJANGO_SETTINGS_MODULE` is ours when `wsgi.py` runs. A `wsgi.py` that assigns the variable (not `setdefault`) after `django.setup()` has no effect (settings are already configured); unverified for one that assigns before importing Django in a way that reconfigures. (b) is a config change for every Django user; (c) is a needless import. Tests 7b, 7c. |
| D2 | Database access during a request. (a) Patch `ensure_connection` (and `_cursor` where the class overrides it) on `BaseDatabaseWrapper` **and** on `type(connections[alias])` for every alias in `connections.settings` (R2-1: not `settings.DATABASES`, which can still be `{}`; R1-3: the dummy backend of `DATABASES = {}` overrides both, dummy/base.py 59-60), and replace every class attribute of the backend's own module that is that module's `complain` function (the dummy backend; R2-1: otherwise an ORM query raises `ImproperlyConfigured` from `ops.quote_name` before any connection), so any connection attempt appends `database` to `BLOCKS` and raises `GuardBlocked`; install it in `setup_django` for **every** Django worker process (functions too, and `lg_migrations.py`, which shares `prepare(with_django=True)`); (b) only for route runs; (c) the sketch's `execute_wrapper`; (d) an in-memory sqlite test database with `migrate` per run. | **(a).** (c) never fires before the connection (2.4). Today under `io: stub` an ORM call fails inside Django on the `FakeConnection` (`AttributeError ... create_function`) identically in both trees, which compares equal: a route or function whose changed statements run before the query can come out "verified" while the rest never ran (probe here and the reviewer's probe `scratchpad/rev/run.py`). What (a) gives, by `compare_one`'s order (diff.py 613-647; R1-1): a difference on any compared request is still `different`; with no difference, **one** blocked request makes the whole route (or function) untested "needs a database", even when the other requests were compared and reached every changed statement. **R1-2, what (a) loses:** when an edit adds or removes a database call, today one tree raises the fake-connection error and the other returns, which is `different`; under (a) the side that connects is blocked, that request is not comparable, and the result is untested "needs a database". The loss is real (a new query in a view is not reported as a behaviour change); the gain is that no result rests on a fake-connection error, which is never real behaviour. (b) keeps the false pass for function diffs. (d) is a later sprint (migrations in the sandbox, a writable in-memory DB the blocks refuse today, unmeasured time). `GuardBlocked` is a `BaseException` (lg_worker.py 50), so Django's `convert_exception_to_response` (catches `Exception`) does not turn it into a 500; probe: the next request in the same client worked. No validation document mentions Django, so the tuning and held-out numbers do not move. Tests 15, 15b, 15c, 15d, 16. |
| D3 | `ATOMIC_REQUESTS=True` wraps every view in `transaction.atomic` (core/handlers/base.py 347-355), which opens a connection on every request, so under D2 every request is blocked and every route of such a project is untested. (a) Accept it and add to the reason "(ATOMIC_REQUESTS opens a database connection for every request)"; (b) set `ATOMIC_REQUESTS=False` in the worker. | **(a).** (b) changes transaction behaviour of the code under test. Because one blocked request already makes the route untested (R1-1), the reason text is the only effect; INTROSPECT records the setting per alias in the index meta so the guard side can add it. Test 15e. |
| D4 | Methods of a function view without a declared list. (a) Index row `GET` with `method_source="default"`; at target time add each of POST/PUT/PATCH/DELETE that a literal test call uses on a URL matching the route (or `reverse` of its name), at most 3 extra; with a declared `require_http_methods` list (read from the closure at index time), exactly that list minus HEAD/OPTIONS; (b) every method for every function view; (c) GET only. | **(a).** (b) sends POSTs to views that never expected them; (c) misses form-handling views. Fallback: `route_decorators.django_methods` reads `require_GET`, `require_POST`, `require_safe`, `require_http_methods([...])` (literal lists only) from a deleted function view's own decorators, used only by `old_handler_routes` step 3 when the index has no row for it. Tests 3, 11, 11b. |
| D5 | CBV hook methods and inherited handlers. (a) Store per row `view_class`, `view_file` and `view_mro` (the runtime `cls.__mro__` at introspection, keeping only classes defined in files inside the tree, as `[[file, qualname], ...]`); `route_targets` also matches an edited method `<C>.<m>` for any `C` in that list, gated on that method's changed statements (`caller_gate([edited])`), handler for entry tracing = the row's handler when its file is in the tree, else none (entry unknown); in Django mode at most `MAX_ROUTES_PER_HANDLER`=4 routes per edited function, the rest named in the skipped note; (b) handlers only. | **(a).** A `get_queryset`/`get_context_data`/`form_valid`/`dispatch` edit is the common CBV edit, and without (a) it gets no route at all (the call graph cannot see Django calling them). The runtime MRO (optional item taken) replaces static base resolution: exact, includes mixins imported any way. The gate keeps it honest. `_route_via` is True for these, so a difference keeps the "may come from elsewhere" hedge. The cap is **Django only**; Flask/FastAPI stay as they are. Tests 2, 22, 23. |
| D6 | What a Django response compares. (a) status, content type (before `;`), and body (JSON parsed when the type is JSON, else text, first 4000 chars; a streaming body joined up to 4000 bytes); when `response.exc_info` is set, the body is replaced by `{"exception": type name, "message": scrubbed message}`; `setup_test_environment(debug=False)`; (b) also keep the 500 body; (c) run with the project's `DEBUG`. | **(a).** With `debug=False` the 500 body is the same static page for any exception (probe); with the project's `DEBUG=True` the 404 page lists every URL pattern and would make every urls.py edit "different" on unrelated 404s (2.3). Headers are not compared (as for Flask/FastAPI). Http404/403/400 have no `exc_info` and are compared by body. Tests 14, 17. |
| D7 | Django's own randomness (CSRF tokens, session keys) under the determinism layer. (a) R1-5: when `behavioral_diff.deterministic` is on, replace the module global `django.utils.crypto.secrets` (looked up on every call, crypto.py 77 / 62) with an object whose `choice` draws from a `random.Random` reseeded in `reset_determinism()` before each input, and whose `compare_digest` and every other attribute are the real `secrets` ones; installed in `setup_django` right after `django.setup()` (cold processes, and per child in the work server) and in the warm baseline server (children inherit it; the reseed happens per input anyway); (b) leave it: pages with a CSRF token are dropped as non-deterministic. | **(a).** Replacing `get_random_string` would not reach CSRF: `middleware/csrf.py` line 18 imports it by name. Probe (both versions): with the seeded object, two `_get_new_csrf_string()` calls after reseeding were equal. Only `django.utils.crypto` reads `secrets` through the global; project code calling `secrets` directly is untouched (as today). Test 21. |
| D8 | urls.py edits. (a) New `engine.urlconf_route_targets(cfg, rel, before, after, taken)`: when `rel` is a URLconf file known to `baseline_routes` (column `urlconf_file`), parse `urlpatterns` in both texts (new `runner/django_urls.py`, ast only), pair entries by their literal route, then by `name`, and target the baseline rows of every entry that was **removed or changed** (route text, view expression, kwargs, name); an `include()` entry targets the rows under it; a URLconf whose `urlpatterns` is not one literal list (`+=`, comprehensions, `router.urls`, `static()`) targets all its baseline rows; at most `MAX_URLCONF_ROUTES`=6, removed first, rest in the skipped note. Gate: none (M == 0); handler = the baseline row's handler; `route_note` names the new view expression when it changed (R1-11). Additions get no target. (b) introspect the working tree's URLconf per check and diff tables; (c) nothing. | **(a).** It reuses the 7.2b idea (the baseline table describes the code before the edit) and the M == 0 rule of 7.2a: a removed or moved path answers 404 in the edited code and is `different`; a view swap with different output is `different`; with identical output it stays untested "no request reached the handler" because the new view is not traced, and the reason says "the edited URLconf now routes it to `views.hello2`" (R1-11); an unchanged response with the baseline handler entered in the edited code is verified. (b) costs a sandboxed process per check (about 0.2 s) for the same information. Tests 24, 25, 26, 26b, 26c. |
| D9 | Static checks for Django URLconfs (PreToolUse and Stop, no process). (a) `checks.check_python_source` gains a Django part: an entry removed from a literal `urlpatterns` list gives one `Break("http", f"route:django {method} {path}", f"route removed: {path} (view {view})", "routes", rel)` **per method** of its index rows (R2-2: the owner shape `route:{owner} {method} {path}` of the Flask/FastAPI check, checks.py 221, 269, with owner `django`, so waivers work the same way); a removed `include()` entry gives one break per method per row under it (R2-5); without index rows, one break keyed `route:django GET <own route>` with the caveat "may lack an include() prefix"; a URL name that disappears from the file and from every other URLconf in `baseline_routes` is a context note, not a break; (b) no static check. | **(a).** PreToolUse can ask before the edit lands, matching the decorator-based check Flask/FastAPI have. A name is a note because names move between files. Tests 24, 25. |
| D10 | DRF scope. (a) 7.5 covers plain Django only: `APIView` subclasses go through the CBV path if `as_view` sets `view_class` (unverified); a callback with an `actions` attribute and no `view_class` (the shape DRF ViewSet views are believed to have, unverified) gets **no rows** and one index note "N DRF ViewSet routes are not diffed yet"; 7.5b adds ViewSets after DRF is installed in `.venv-dev`; (b) build ViewSet support now from memory of DRF's API. | **(a), and the user must decide whether 7.5b may install `djangorestframework` (a download from PyPI into `.venv-dev` and the 3.10 venv).** This plan may not download anything. Test 7d pins the note with a plain function carrying an `actions` attribute (a shape test, not a DRF test). |
| D11 | Index schema for the new columns. (a) Add columns to `routes` and `baseline_routes` with `ALTER TABLE ... ADD COLUMN` when missing (`db.connect`), treating an `OperationalError` "duplicate column name" as success (two processes connecting at once): `url_name`, `urlconf_file`, `own_pattern`, `regex`, `converters` (JSON), `view_class`, `view_file`, `view_mro` (JSON), `method_source`, all default `''`; (b) a separate `django_routes` table. | **(a).** `snapshot_baseline` and `old_handler_routes` already copy and read these tables. Test 6. |
| D12 | Cookies between requests. (a) `client.cookies.clear()` before each Django request; (b) keep the client's cookie jar across a route's requests (what Flask's and Starlette's clients do today). | **(a)** for Django. Session and CSRF cookies set by one request change the next; per-request gate buckets assume independent requests. Not changed for Flask/FastAPI. Test 18b. |
| D13 | Warm baseline server for Django. (a) In baseline mode, after `prepare(with_django=True)` (which now also installs the D2 and D7 patches), under `setup_phase()`: walk the URLconf tree (every `url_patterns` of every `URLResolver`) and call `ClientHandler().load_middleware()` (imports the middleware modules); never `setup_test_environment` (D17); work mode unchanged; (b) only `url_patterns` as sketched. | **(a).** Measured child time 35.5 / 42.7 ms without warming, 5.3 / 5.8 ms with (the warm measurement also had the test environment set up in the parent; set-up plus teardown costs 11-13 µs, so dropping it from the server changes nothing measurable). Test 29 checks it structurally. |
| D14 | `SECURE_SSL_REDIRECT=True` makes `SecurityMiddleware` answer 301 before any view. (a) Send requests with `secure=True` when `settings.SECURE_SSL_REDIRECT` is truthy; (b) leave it. | **(a)**, unverified until test 18c runs. |
| D15 | A handler absent in the old tree. (a) `lg_worker._handler_span` reports **absent** by the same test `run_function` uses for "missing" (lg_worker.py 1685-1688: `AttributeError` on the qualname walk after the module imported, or `ModuleNotFoundError` whose `name` is the handler's own module or a parent package of it); `run_route` then reports `entered` False for every request (not None), so `_route_facts.known` holds and the new-route rule can fire; for **all** frameworks; (b) Django only; (c) leave it. | **(a).** R1-7: a session's routes table can hold rows for new handlers after `/legacyguard index` rebuilds it mid-session, and `ci.run` uses the head index; in both, a pure addition today reads as `different` (old 404/405 from routing vs new 200). Counting a missing own module as absent also covers a handler in a brand-new file. An import error of an existing module stays None (unknown). It changes results in `ci.run` (so `tools/validate.py`) and in re-indexed sessions for Flask/FastAPI too; that is not to be checked on held-out sets. Test 27. |
| D16 | Real-project check before closing the sprint (memory: fixture tests while building, real OSS repos after sprints). Cloning or running a third-party Django project is not allowed in this plan. | **Ask the user** after the build: which real Django project, and whether its clone is allowed. Fixture numbers say nothing about `django.setup()` on a project with many apps. |
| D17 | (R1-4) Where `setup_test_environment(debug=False)` runs. (a) In `setup_django` for every Django process (cold workers, work-server children, warm baseline server): every Django run, function diffs included, sees `DEBUG=False`, `ALLOWED_HOSTS + testserver`, locmem e-mail and instrumented templates; (b) in `_django_caller` for each route run, with `teardown_test_environment()` in a `finally` when the route's requests are done; never in the server or `setup_django`. | **(b).** Function diffs keep the project's own settings exactly as today, and warm and cold processes are the same by construction (the server never calls it, so a child never inherits it). Cost: set-up plus teardown 11-13 µs per route run (median of 50, both versions); teardown restored `DEBUG`, `ALLOWED_HOSTS` and the e-mail backend (probe). (a) is a real trade-off, not just a cost: with locmem mail, a function that sends mail would be compared instead of untested "needs the network", and functions reading `settings.DEBUG` would run with False, a behaviour change for every Django function diff that no test pins today. Request order (`targets_for`: own edits, rechecks, routes, callers; `ci.run` appends routes after callers, ci.py 175-178) no longer matters under (b). If set-up fails, the route is untested with "the Django test environment could not be set up: <error>" (no separate note). The Django template engine reads `settings.DEBUG` once when it is built (template/backends/django.py 23), so the first run in a process fixes template `debug` either way; it changes no compared value. Test 29b. |

## 2. Sources and confirmed claims (installed source, 6.1.3 / 5.2.19 line numbers)

### 2.1 URL resolver

- `get_resolver(urlconf=None)` uses `settings.ROOT_URLCONF` and a `functools.cache`d `URLResolver(RegexPattern(r"^/"), urlconf)` (resolvers.py 108-116).
- `URLResolver.url_patterns` is a `cached_property` reading `urlpatterns` from `urlconf_module` (also cached, `import_module`) (719-740 / 716-729); so included URLconfs import on first use. `URLResolver.namespace`, `.app_name` (514-515).
- `URLPattern(pattern, callback, default_args, name)` (422-427); `lookup_str` unwraps `functools.partial` and `view_class` (487-501).
- `RoutePattern.__str__` returns the route text (384 / 374); `RegexPattern.__str__` the raw regex (238); `LocalePrefixPattern.__str__` the active language prefix, `""` when `prefix_default_language=False` and the language is the default (388-420).
- `RoutePattern` keeps `converters` (name -> converter) from `_route_to_regex` (319); `RegexPattern.converters` is `{}` (200). Converters have a `regex` class attribute (probe printed `[0-9]+`, `[-a-zA-Z0-9_]+`, the uuid regex).
- Endpoint regexes end in `\Z` for routes and in the user's `$` for regex patterns (probe output).
- Probe (both versions): the walk with namespace joining gave exactly the fixture's 9 endpoints, `api:thing` for the namespaced include, and `resolve("/nope/")` raised `Resolver404`.

### 2.2 Views

- `View.http_method_names` (43), `as_view` sets `view_class` and `view_initkwargs` and copies `dispatch.__dict__` (107-118), `setup` aliases `head = get` (126-131), `dispatch` falls back to `http_method_not_allowed` (134-142), which answers 405 (`HttpResponseNotAllowed`).
- `require_http_methods(request_method_list)` returns a wrapper that answers 405 when `request.method not in request_method_list` (http.py 37, 53 / 38, 54); the list is a free variable of the wrapper; `require_GET/POST/safe` at 70-77.

### 2.3 Test client and test environment

- `setup_test_environment(debug=None)`: RuntimeError on a second call, `ALLOWED_HOSTS + ["testserver"]`, `DEBUG = debug` (default: the project's), locmem mail, instrumented templates, `deactivate()` (test/utils.py 120-165 / 121-152). 6.1 also overrides `MAILERS` when present (145-152), 5.2 only `EMAIL_BACKEND`. `teardown_test_environment()` (167 / 155) restores them; probe: after 50 set-up/teardown pairs `DEBUG`, `ALLOWED_HOSTS` and `EMAIL_BACKEND` were the project's again; median 13 µs (6.1.3) / 11 µs (5.2.19) per pair.
- Django's runner calls it with `debug=self.debug_mode`, default False (runner.py 454, 717, 906).
- `Client(...)` 1053-1054; `request()` connects `got_request_exception` to `store_exc_info` for the call (1084), `check_exception` sets `response.exc_info` (800), `response.resolver_match` is lazy `resolve(PATH_INFO, urlconf=wsgi_request.urlconf)` (1101).
- `ClientHandler.__call__` loads middleware once per handler instance (170-172), sets `_dont_enforce_csrf_checks` (183), disconnects `close_old_connections` around `request_started` and `request_finished` (175-177, 206-208).
- `response_for_exception` (exception.py 64-142): Http404 -> technical 404 when `DEBUG`, else the 404 handler; PermissionDenied -> 403; BadRequest/SuspiciousOperation -> 400 (technical 500 page with status 400 when DEBUG); anything else sends `got_request_exception` then `handle_uncaught_exception` (500).
- `Client(query_params=...)` exists in 5.2.19 (client.py 389-399) but was not checked on older versions; the worker passes GET parameters as `data=` (works on every version; unverified on 4.2, which is not installed).
- JSON bodies: `_encode_json` encodes a dict when the content type matches JSON (client.py 450-458 in 5.2.19).

### 2.4 Database

- `BaseDatabaseWrapper.ensure_connection` (base.py 271), called by `_cursor` (296) and by the autocommit helpers (454, 473); `execute_wrapper` (769 / 772) applies around `CursorWrapper._execute_with_wrappers` (utils.py 88), i.e. after a connection exists.
- The dummy backend (`DATABASES = {}`) sets `_cursor = complain` and `ensure_connection = complain` on its own class (dummy/base.py 59-60). Probe (6.1.3): with only the base class patched, `type(connections["default"]).ensure_connection is BaseDatabaseWrapper.ensure_connection` was False and `cursor()` raised the dummy's `ImproperlyConfigured`, never the patch (R1-3).
- The dummy backend module defines `complain()` (dummy/base.py 20) and assigns it to `quote_name`, `runshell`, four introspection methods, `_cursor`, `ensure_connection`, `_commit`, `_savepoint_commit` and `_set_autocommit` (33-67); an ORM query reaches `ops.quote_name` first (probe, R2-1). With `DATABASES = {}`, `connections.settings` adds the dummy `default` (probe: `['default']`, `django.db.backends.dummy.base`).
- `make_view_atomic` wraps a view in `transaction.atomic` per database with `ATOMIC_REQUESTS` (core/handlers/base.py 347-355).
- Sessions load lazily: `_get_session` reads the store only when a session key exists (contrib/sessions/backends/base.py 242-262), so `SessionMiddleware` plus `AuthenticationMiddleware` do not touch the database for a cookie-less request (consistent with the probe: only `/count/` touched it).
- Probe under `lg_worker.prepare` (io stub, blocks on), both versions: `/count/` -> 500 `AttributeError: 'FakeConnection' object has no attribute 'create_function'`; io block -> `GuardBlocked: database is blocked during the behavioral diff`; with the `ensure_connection` patch -> `GuardBlocked`, and the following request in the same client answered normally.
- `compare_one` (diff.py 613-647, R1-1): the new-route rule, then differences, then `if blocked:` -> untested with the block reasons. `blocked` collects `blocked_kinds` of every input, compared or not (547-548).

### 2.5 Randomness

- `get_random_string` -> `secrets.choice` through the module global `secrets` (crypto.py 7, 77 / 62); `constant_time_compare` -> `secrets.compare_digest` (82). CSRF secrets use `get_random_string`, imported by name in `middleware/csrf.py` line 18. Probe (both versions): replacing `django.utils.crypto.secrets` with a seeded object made `_get_new_csrf_string()` repeatable after reseeding. `lg_worker.py` has no `secrets`, `SystemRandom` or `urandom` handling (grep).

### 2.6 Versions

- Django 5.2.19 `Requires-Python: >=3.10`; Django 6.1.3 `Requires-Python: >=3.12` (dist-info METADATA). So the 3.10 target runs 5.2.x; everything in 2.1-2.5 matched on both versions except the line numbers and 6.1's `MAILERS`.
- Django 4.2 (the floor in `requirements-dev.txt`) and 6.0 are not installed: **unverified**.

### 2.7 This repository (f3a7621)

- `indexer/routes.INTROSPECT` Django branch: `walk(p.url_patterns, prefix + str(p.pattern))`, rows `["ANY", "/" + prefix + str(p.pattern), cb.__qualname__, file]` (routes.py 54-65). So a CBV row's handler is `View.as_view.<locals>.view` with a Django file, and a regex route keeps `^...$` in the path. It calls `prepare(request, with_django=bool(DJANGO) and not APP)` (routes.py 24).
- `routes_diff.requests_for` returns `[]` for ANY (128); `routes_for` drops ANY (150); `old_handler_routes` drops ANY (routes.py 167).
- `engine.route_targets` and `removed_route_targets` return `[]` without `app` (engine.py 210, 286); `diff._run` makes the route spec from `app` (diff.py 1703-1709) and marks a route without `app` untested "no requests could be built".
- `lg_worker._http_caller` knows Flask (`test_client`) and Starlette (`TestClient`) only (1443-1504); `setup_django` runs `django.setup()` under `setup_phase()` (2043-2054); `prepare(with_django=...)` (2057-2081); "missing" vs "import_error" in `run_function` (1685-1688).
- `lg_server`: baseline mode runs `prepare(with_django=True)` once and warms `spec["module"]` for each function; work mode calls `setup_django` in each child (lg_server.py 56-79).
- `lg_migrations.py` calls `lg_worker.prepare(request, with_django=True)` (line 126), so it gets the D2 patch.
- `checks.check_python_source`: "route removed" key `route:{owner} {method} {path}` built from `_routes_of` (checks.py 222, 269).
- `routes_diff._PARAM` already matches `<int:pk>` (Flask syntax, the same as Django's `path()` syntax) and `SAMPLES` has int/float/str/bool/"" (23-25); uuid and path converters fall to `["1", "abc"]`, which a uuid route never matches.
- `feedback._regex_examples(pattern, flags, fn)` (feedback.py 580) builds strings a regex accepts, checked with `re` itself.
- `diff.BLOCK_REASON["database"] = "needs a database"` (diff.py 33); a `blocked` outcome is not comparable (`_comparable`).
- `engine.targets_for` orders own edits, rechecks, routes, callers; `ci.run` appends route targets after callers (ci.py 175-178).

## 3. Measurements (this Mac, fixture in the scratchpad, median of 7 runs unless stated)

| What | 6.1.3 / Py 3.12 | 5.2.19 / Py 3.10 |
|---|---|---|
| Whole process under `sandbox-exec` (`os_sandbox.wrap`): `lg_worker.prepare` + `django.setup()` + test env + Client + URLconf + 7 requests | **0.193 s** (0.186-0.229) | **0.204 s** (0.201-0.290) |
| Same process shape without Django (`prepare` only) | 0.079 s | 0.084 s |
| So Django adds per worker process (cold) | about **0.11 s** | about **0.12 s** |
| Inside that process: `prepare` + `django.setup()` | 0.113 s | 0.116 s |
| `setup_test_environment` + `Client` + `url_patterns` | 0.018 s | 0.029 s |
| `setup_test_environment` + `teardown_test_environment` alone (median of 50, D17) | 13 µs | 11 µs |
| 7 requests (first one 6.6-9.8 ms: lazy middleware and URLconf import; later 0.1-0.7 ms) | 0.012 s | 0.006 s |
| Forked child (not sandboxed), Client + 5 requests, parent only `django.setup()` | 35.5 ms | 42.7 ms |
| Forked child, parent also warmed URLconf tree, middleware (and test env) | **5.3 ms** | **5.8 ms** |
| Plain (no LegacyGuard) first `django.setup()` | 0.197 s | 0.309 s (first run; includes cold disk cache) |

Cost per check, inferred from these numbers (not measured end to end, the code does not exist yet): a check runs OLD-A,
OLD-B and NEW as 3 parallel processes, so a Django route check adds about 0.11-0.12 s of wall time per check over a
Flask/FastAPI-sized route check when cold; with D13 the baseline sides drop to a few ms each and the working tree stays
cold (Django set up per child, as for Django function diffs today). Tracing adds about 1.2 ms per request (7.2a, FastAPI;
not measured for Django). The fixture is tiny: `django.setup()` on a real project with many apps is **unknown** (D16).
Test 30 logs the real per-check numbers once built.

## 4. Current code paths that change

`indexer/db.py` (schema), `indexer/routes.py` (INTROSPECT Django branch, `_framework_rows`, `snapshot_baseline`,
`rebuild_baseline`, `old_handler_routes`), `runner/routes_diff.py` (samples, regex rows, Django test literals,
`reverse`, form data, methods seen in tests), new `runner/django_urls.py` (guard side, ast), `guardlib/engine.py`
(`django_mode`, `route_targets`, `removed_route_targets`, new `urlconf_route_targets`, `targets_for`),
`guardlib/ci.py` (calls the new target builder), `guardlib/checks.py` (D9), `guardlib/route_decorators.py` (D4
fallback names only), `runner/diff.py` (`_run` Django spec, reason additions; verdict rules unchanged except D15's
effect), `runner/lg_worker.py` (`setup_django` patches, `_django_caller`, `_http_caller` dispatch, `block_django_db`,
D7, `_handler_span` absent flag, `run_route`), `runner/lg_server.py` (D13). Stdlib-only rule: `lg_worker.py` imports
Django only inside functions, after `prepare`.

## 5. Build plan (file by file)

### 5.1 `engine.django_mode(cfg)`

- `django_mode(cfg) -> bool`: `bool(cfg.raw.get("django_settings")) and not cfg.raw.get("app")`, or `app` and
  `django_settings` both set and the index meta `route_framework == "django"` (written by INTROSPECT when the loaded
  app is a `BaseHandler`, D1). No new config keys. `route_targets`, `removed_route_targets` and
  `urlconf_route_targets` use `cfg.raw.get("app") or django_mode(cfg)` where they use `app` today; the Django-only
  parts (5.6) check `django_mode(cfg)`.
- Constants (engine.py): `MAX_ROUTES_PER_HANDLER = 4` (D5, Django only), `MAX_URLCONF_ROUTES = 6` (D8),
  `MAX_TEST_METHODS = 3` (D4).

### 5.2 `indexer/db.py`

- After `executescript(SCHEMA)`, `_ensure_route_columns(conn)`: for `routes` and `baseline_routes`, `PRAGMA table_info`,
  then `ALTER TABLE <t> ADD COLUMN <c> TEXT DEFAULT ''` for each missing of `url_name, urlconf_file, own_pattern, regex,
  converters, view_class, view_file, view_mro, method_source`; an `sqlite3.OperationalError` whose text contains
  "duplicate column name" is success (D11). Idempotent.
- `snapshot_baseline` and `INSERT_BASELINE` list every column explicitly.

### 5.3 `indexer/routes.py` INTROSPECT, Django branch

- R1-6: `prepare(request, with_django=bool(DJANGO))` (not `and not APP`), so `setup_django` runs before any
  `load_app`. R2-3: with `APP` set, `django_error` is ignored unless the loaded object is a Django `BaseHandler` (then
  the run fails as today, no rows); a Flask/FastAPI app is walked as today even when the repo's Django settings fail
  to import. Without `APP`, `django_error` fails the run as today. After `load_app(APP)`, if the object is a
  `django.core.handlers.base.BaseHandler` (checked only when `"django" in sys.modules`), take the Django branch and
  print `LGROUTESMETA{"framework": "django", ...}`.
- New walk (stdlib plus Django at run time):

```
def walk(patterns, regex_prefix, display_prefix, namespaces, urlconf_file):
    for p in patterns:
        seg_rx = p.pattern.regex.pattern.lstrip("^")       # every pattern class has .regex (LocalePrefixPattern too)
        seg_disp = display(p.pattern)                        # RoutePattern: str(); RegexPattern: groups -> <name>, ^ and $ dropped
        if isinstance(p, URLResolver):
            walk(p.url_patterns, regex_prefix + seg_rx, display_prefix + seg_disp,
                 namespaces + ([p.namespace] if p.namespace else []), file_of(p.urlconf_module) or urlconf_file)
        else:
            emit(p, ...)
```

- `display(pattern)`: `RoutePattern` -> `str(pattern)`; `RegexPattern` -> strip a leading `^` and a trailing `$`/`\Z`,
  replace each `(?P<name>...)` with `<name>` and each unnamed group with `<arg0>`, `<arg1>`; if any regex metacharacter
  is left, the display path is the raw regex prefixed `re:`; `LocalePrefixPattern` -> its `str()` at index time.
- Converters per row: `{name: {"kind": converter class name lower-cased without "Converter", "regex":
  converter.regex}}`, merged from every level; regex groups get `kind ""` and their group regex (or `""`).
- Methods: CBV (`getattr(cb, "view_class", None)` is a class): every `m` in `cls.http_method_names` except
  head/options/trace with `hasattr(cls, m)`; handler = `getattr(cls, m)` (qualname and file of the defining function,
  `inspect.unwrap`), `method_source="class"`. Function view: walk `__wrapped__` for a code object with
  `request_method_list` in `co_freevars`, read the cell; found -> those methods minus HEAD/OPTIONS,
  `method_source="declared"`; else one `GET` row, `method_source="default"`. Handler = `inspect.unwrap(cb)`.
  `functools.partial` callbacks: unwrap `.func` first (as `lookup_str` does).
- `view_class`/`view_file`: the CBV's qualname and file; `view_mro`: `[[file, qualname] for c in cls.__mro__]` keeping
  classes whose source file is inside the tree (optional item taken, D5); empty for functions.
- `urlconf_file` = the innermost resolver's `urlconf_module.__file__`; `own_pattern` = `str(p.pattern)`;
  `url_name` = `":".join(namespaces + [p.name])` when `p.name`.
- `_framework_rows` makes `handler_file`, `urlconf_file`, `view_file` and every `view_mro` file relative to the tree
  the same way (optional item taken); files outside the tree stay absolute (Django's own generic views stay visible to
  `/legacyguard:map` but never match a target).
- DRF (D10 a): a callback with an `actions` attribute and no `view_class` gives no row; the count goes into
  `LGROUTESMETA{"drf_viewsets": n}`, which `rebuild` turns into one index note.
- Output: `LGROUTES` rows become `[method, path, qualname, file, extras]`; Flask/FastAPI rows keep 4 fields
  (`_framework_rows` fills `''`). `LGROUTESMETA` also carries `root_urlconf` and `atomic_requests` (aliases with
  `ATOMIC_REQUESTS`, D3); `rebuild` stores them in `meta` (`route_framework`, `django_root_urlconf`,
  `django_atomic_requests`).

### 5.4 `runner/routes_diff.py`

- `SAMPLES` gains `"uuid": ["12345678-1234-5678-1234-567812345678"]`, `"slug": ["abc", "x-1"]`,
  `"path": ["a/b", "x"]`. A converter kind not in `SAMPLES`, or a regex group, draws from
  `feedback._regex_examples(<group or converter regex>, 0, "fullmatch")` (first 3), else `["1", "abc"]`.
- A row with a non-empty `regex` matches test URLs with `re.compile("^" + regex)` against the URL without its leading
  slash, instead of `template_regex(path)`. A `re:` display path is never `fill()`ed; generated requests for it come
  from `_regex_examples("^" + regex, 0, "search")`.
- `from_tests` (Django rows only): the first argument may be `reverse("name", args=[literals])`, `reverse("name",
  kwargs={literals})`, `reverse_lazy(...)`, or a local name assigned once in the same function from such a call; the
  name must equal the row's `url_name`; the URL is built from the display path (args in order, kwargs by name);
  non-literal -> skipped. `client.post(url, {...})` / `data={...}` -> a form-data item (new arg `form`); with
  `content_type="application/json"` -> `json`; GET's second argument or `data=` -> `params`. Test files are those
  naming the path prefix (today) or the URL name.
- `test_methods(root, row) -> list[str]` (D4).
- `_item(...)` accepts `form=`.
- `routes_for(conn, handlers)` returns the new columns (a small row dataclass); `mro_rows(conn, classes)` returns rows
  whose `view_mro` contains one of the `(file, qualname)` pairs (D5).

### 5.5 New `runner/django_urls.py` (guard side, ast only)

- `entries(text) -> list[Entry] | None`: `None` unless the module has exactly one top-level `urlpatterns = [ ... ]`
  (a literal list or tuple) and no later `urlpatterns +=`/`.append`/`.extend`/reassignment. Each element that is a
  call of `path`, `re_path` or `url` (any alias from `from django.urls import ...`): `Entry(kind, route literal or None,
  name literal or None, view_text = ast.unparse(second arg), include_target, text = ast.unparse(node), line)`. Other
  elements: `Entry(kind="other", text=...)`.
- `changed(before, after) -> tuple[list[tuple[Entry, Entry | None]], bool]`: pairs entries by `(kind, route)`, then
  the remaining ones by `name` (so a route text change with the same name pairs, R1-8); returns `(before entry, after
  entry or None)` for each removed or changed entry, plus `dynamic` (either side `None`).

### 5.6 `guardlib/engine.py`

- `route_targets`: when `django_mode(cfg)`,
  1. rows by handler (today) **plus** `mro_rows` for edited methods `<C>.<m>` (D5). For an MRO match:
     `gate = differ.caller_gate([edited])`, `handler` = the row's handler when its file is in the tree, else `{}`.
  2. `method_source="default"` rows add `routes_diff.test_methods(...)` methods (at most `MAX_TEST_METHODS`).
  3. `MAX_ROUTES_PER_HANDLER` per edited target; extra routes go to `skipped` with reason "over the limit of 4 routes
     per edited function".
  4. `requests_for` gets the row (regex, converters, url_name).
- `removed_route_targets`: allowed in Django mode; `old_handler_routes` reads Django rows (no longer ANY) and, for a
  function view with no row, `route_decorators.django_methods` (5.8).
- New `urlconf_route_targets(cfg, rel, before, after, taken)` (D8): `rel` must appear as `urlconf_file` in
  `baseline_routes` (else `[]`); `django_urls.changed(before, after)`; for each `(old, new)` pair, baseline rows of
  that URLconf whose `own_pattern == old.route` (and `url_name` ends with `old.name` when both are set); an `include`
  entry -> every row whose `urlconf_file` is the included module's file or a deeper one under it (rows whose display
  path starts with the entry's display prefix); `dynamic` -> all rows of the URLconf; removed first, then changed; cap
  `MAX_URLCONF_ROUTES`; `code_hash` = `sha(name + "|urlconf|" + old.text + "|" + (new.text if new else "removed"))`;
  no `callees` (M == 0); `handler` = the row's handler; requests from the baseline row. `route_note` (R1-11): when
  `new` exists and `new.view_text != old.view_text`, "the edited URLconf now routes it to `<new.view_text>`"; when
  `new` is None, "the edit removed its entry from <rel>".
- `targets_for`: after `removed_route_targets`, `for route in urlconf_route_targets(...): targets.setdefault(...)`.
  `ci.run` the same (ci.py 177-178).

### 5.7 `guardlib/checks.py` (D9)

- `check_python_source` gets an optional rows lookup (passed from `run_checks`, which has `cfg`); when
  `django_urls.entries` gives both sides and an old entry's literal route text appears in no new entry (pairing by
  name does not matter here: the old path is gone), find its rows in `baseline_routes` (or `routes`): a `path`/`re_path`
  entry by `(urlconf_file, own_pattern)`; an `include()` entry (R2-5) by the same rule as §5.6, i.e. rows whose
  `urlconf_file` is the included module's file or one included below it, or whose display path starts with the
  entry's display prefix. For each row and method: `Break("http", f"route:django {method} {path}", f"route removed:
  {path} (view {view})", "routes", rel)` (R2-2). Without rows: one break `route:django GET /{entry.route}` with "may
  lack an include() prefix" in its text. The break is filed under `rel` (the URLconf) on purpose, not
  `contract_file`: there is no OpenAPI document for a Django route, and the waiver lookup is by file and item.
  Removed names: a context note, never a break.

### 5.8 `guardlib/route_decorators.py` (D4 fallback)

- `django_methods(dec) -> list[str] | None` for `require_GET`, `require_POST`, `require_safe`, and
  `require_http_methods([...])` with a literal list (also the `views.decorators.http.` dotted forms), upper-cased,
  HEAD/OPTIONS dropped; `None` for anything else.

### 5.9 `runner/diff.py`

- `_run`: for a route target in Django mode, spec `{"module": <meta django_root_urlconf or django_settings>,
  "qualname": t.qualname, "kind": "http", "framework": "django", "app": cfg.raw.get("app") or "", "inputs": ...,
  "handler": ...}`.
- Verdict rules unchanged. A 500's `exception` field is ordinary data in `value`; `_show_outcome` prints it as
  `500 ValueError: bad value 1`.
- Reasons: D3 adds "(ATOMIC_REQUESTS opens a database connection for every request)" after "needs a database" when
  the index meta says so, for route results only (a function diff has no request to wrap). R1-11: `Target.route_note` is appended to the reason of an untested urlconf target (today
  it is only used for the prefix caveat).
- A worker result `{"status": "setup_failed", "reason": "the Django test environment could not be set up: ..."}`
  (D17) goes through `compare_one`'s generic branch for a run that could not start and reads "could not run: the
  Django test environment could not be set up: ..."; that wording is intended. A failure in the new tree only gives
  untested, not broken (broken stays reserved for a module that no longer imports).

### 5.10 `runner/lg_worker.py`

- `setup_django`, after `django.setup()` succeeds and still in `setup_phase()`:
  1. `block_django_db()` (D2, R1-3): define `guarded(self, *a, **k)` that does `BLOCKS.append("database")` and raises
     `GuardBlocked("database is blocked during the behavioral diff (Django connection)")`; set it as
     `ensure_connection` on `BaseDatabaseWrapper` and, for every alias in `connections.settings` (R2-1; reading it is
     what adds the dummy `"default"` when `DATABASES = {}`), on `type(connections[alias])` (plus `_cursor` on that
     class when a class in its MRO below `BaseDatabaseWrapper` defines it). Then, if the backend's module
     (`sys.modules[cls.__module__]`) has a module-level `complain` function, replace every attribute of every class
     defined in that module whose value `is complain` with the guard (the dummy backend: 10 attributes, including
     `DatabaseOperations.quote_name`, which an ORM query reaches before any connection). Probe (both versions,
     `DATABASES = {}`): after both steps `Item.objects.count()`, `connections["default"].cursor()` and
     `ensure_connection()` each raised `GuardBlocked` with `BLOCKS == ['database']`; with the first step only, the ORM
     call raised `ImproperlyConfigured`. Creating the wrapper objects does not connect (sqlite and dummy checked;
     other backends unverified; failures are ignored per alias). Once per process.
  2. `django_determinism()` (D7, R1-5): when `DET["on"]`, `django.utils.crypto.secrets = _SeededSecrets()` whose
     `choice(seq)` uses `_DJ_RANDOM` and whose `__getattr__` returns the real `secrets` attribute (so
     `compare_digest`, `token_*` stay real); `reset_determinism()` reseeds `_DJ_RANDOM` with 0.
  Both apply to every Django process: cold workers, work-server children, the baseline server, INTROSPECT and
  `lg_migrations.py`.
- `_django_caller(seen)` returns `(call, close)`:
  1. Set-up (in `setup_phase()`): `setup_test_environment(debug=False)` unless `_TestState.saved_data` exists (then
     remember not to tear down); walk the URLconf tree; `Client(raise_request_exception=False)`;
     `client.handler.load_middleware()`; `secure = bool(getattr(settings, "SECURE_SSL_REDIRECT", False))` (D14). An
     exception here: `teardown_test_environment()` if we set it up, then raise as a set-up failure (5.9).
  2. `routed(method, path)`: `resolve(urlsplit(path).path)`; `Resolver404` -> False; a match whose callback has
     `view_class` without `method.lower()` (and not `head` with `get`) -> False; a declared method list without the
     method -> False; other exceptions -> None; else True.
  3. `call(method, path, json=None, params=None, form=None)`: `client.cookies.clear()` (D12);
     `seen["routed"] = routed(...)`; JSON -> `client.generic(method, path, data=json.dumps(json), content_type=
     "application/json", secure=secure)`; form -> `urlencode(form, doseq=True)` with
     `content_type="application/x-www-form-urlencoded"` for PUT/PATCH, `client.post(path, data=form, secure=secure)`
     for POST; GET/DELETE with `data=params`. `seen["status"] = resp.status_code`. Body: streaming -> joined up to
     4000 bytes; JSON content type -> `json.loads`, else text `[:4000]`. If `resp.exc_info`: body =
     `{"exception": type(exc).__name__, "message": lg_codec._scrub(str(exc))[:500]}`.
  4. `close()`: `teardown_test_environment()` if this caller set it up (D17 b).
  5. (R3-1) The `django` field: `_django_caller` keeps per-route-run counters `{"env_setups": 0|1, "env_teardowns":
     0|1, "urlconf_imported": [...]}`, where `urlconf_imported` is the sorted list of URLconf module names (the root
     `ROOT_URLCONF` and every `urlconf_name` met in the walk) that were not in `sys.modules` before its set-up and are
     after it. `run_route` writes `out["django"] = counters` **after** `close()` returns (so `env_teardowns` counts) and
     only for Django routes. It is never compared: `compare_one` reads only named keys of the run (`results`,
     `statuses`, `entered`, `routed`, `request_gate`, `lines`, `env`). A forked warm child returns it in its result
     file like any other key.
  A `GuardBlocked` raised inside the view propagates (not an `Exception`), so `_call_once` records `blocked`.
- `_http_caller(app_ref, seen, framework="")`: `framework == "django"`, or a loaded app that is a Django
  `BaseHandler` -> `_django_caller`; else today's code (with a no-op `close`).
- `run_route`: `try: ... finally: close()` around the requests; pass `spec.get("framework")`; when `_handler_span`
  reports **absent** (D15), `entered` is `[False] * len(inputs)`.
- `_handler_span` returns `(span, absent)`: absent when the qualname walk raises `AttributeError` after the module
  imported, or the import raises `ModuleNotFoundError` whose `name` equals the handler's module or a parent package
  of it (the `run_function` rule, 1685-1688); any other import error gives `(None, False)`.
- `lg_migrations.py` gets the D2 guard through `prepare(with_django=True)`; it should change nothing there:
  makemigrations skips the consistency check for the dummy backend (makemigrations.py 151) and 7.6 Part A already
  replaces `check_consistent_history` with a no-op, so the drift run opens no connection. Test 31 runs
  `tests/test_migration_drift.py` as the regression check.

### 5.11 `runner/lg_server.py` (D13)

- In `serve`, baseline mode with `django_settings` and no setup error (so `prepare` already ran `setup_django` with
  the D2 and D7 patches): under `W.setup_phase()` call `W.django_warm()`: walk the URLconf tree,
  `ClientHandler().load_middleware()`; exceptions ignored. R3-1: every URLconf module name it imports (the root
  `ROOT_URLCONF` and each `urlconf_name` met in the walk) is added to `STATE["warm"]`, so the ping reply's `warm` list
  (lg_server.py 134) shows it. It never calls `setup_test_environment` (D17). The ping reply gains
  `"django_env": hasattr(django.test.utils._TestState, "saved_data")` when `"django" in sys.modules`, else False;
  `warm.py` reads only `.get("ok")` from replies (102, 116), so the extra keys change nothing there. Work mode
  children: unchanged (`setup_django` per child, which now installs the patches too).

## 6. Tests (run one file at a time, never in parallel)

New `tests/test_django_routes.py`; each test builds a generic Django project in `tmp_path` (settings, `config/urls.py`,
`shop/views.py`, `shop/models.py`, `api/urls.py` with `app_name`, `tests/test_views.py`) and skips when Django is not
importable in the target interpreter. Run once with `.venv-dev/bin/python -m pytest -q tests/test_django_routes.py`,
then once with `LG_TEST_TARGET_PY=/private/tmp/claude-501/venv310/bin/python` (Django 5.2.19, Python 3.10).

Index
1. CBV with `get` and `post` gives two rows, handlers `ItemView.get`/`ItemView.post`, `method_source="class"`, file =
   `shop/views.py`; `head`/`options` never appear.
2. CBV inheriting `get` from a project mixin: handler `Mixin.get`, `view_class` = the subclass, `view_mro` lists the
   subclass and the mixin (relative files) and no Django class.
3. `@require_POST` -> one POST row `declared`; `@require_http_methods(["GET","PUT"])` -> GET and PUT; plain function
   -> one GET row `default`.
4. Namespaced include: path `/api/things/<uuid:tid>/`, `url_name` `api:thing`, `urlconf_file` `api/urls.py`
   (relative), `own_pattern` `things/<uuid:tid>/`, converters `{tid: uuid}`.
5. `re_path(r"^legacy/(?P<year>[0-9]{4})/$")`: display `/legacy/<year>/`, regex ends in `$`; a regex with leftover
   metacharacters gets `re:` display.
6. Old index without the new columns: `db.connect` adds them; a second connection whose ALTER hits "duplicate column
   name" succeeds; `snapshot_baseline` copies them.
7. INTROSPECT under the OS sandbox writes nothing into the tree, and a settings import error falls back to no rows.
7b. (R1-6) `app: config.wsgi:application` (a `wsgi.py` that `setdefault`s a different settings module which would
    fail to import) with `django_settings: config.settings`: INTROSPECT gives the Django rows and meta
    `route_framework = "django"`.
7c. (R1-6) `django_mode(cfg)` is True for `django_settings` alone, True for `app` + `django_settings` with the meta
    set, False for `app` + `django_settings` without it (a Flask app in a repo that also has Django settings).
7e. (R2-3) A Flask app (`app: app:app`) in a repo whose `django_settings` names a module that fails to import:
    INTROSPECT still gives the Flask framework rows (source "framework"), not the decorator fallback.
7d. (D10) A URL pattern whose callback is a plain function with an `actions` attribute gives no row and one index note
    "1 DRF ViewSet routes are not diffed yet".

Requests
8. `reverse("item", args=[3])` and `reverse("api:thing", kwargs={...})` in a test become `/items/3/` and the uuid path;
   a non-literal arg is skipped.
9. `client.post("/items/5/", {"a": 1})` becomes a form item; `content_type="application/json"` a JSON item.
10. Generated: uuid converter gives a path that resolves; a custom converter with `regex = "[0-9]{4}"` gives
    `0000`-shaped samples; a `re:` route uses regex samples.
11. `test_methods`: a default-GET function view with a literal `client.delete(...)` in tests gets a DELETE target;
    at most 3 extra methods.
11b. (D4 fallback) `route_decorators.django_methods`: `require_POST` -> `["POST"]`, `require_safe` -> `["GET"]`,
    `require_http_methods(["GET", "PUT"])` -> both, a non-literal list -> None; a deleted `@require_POST` view with no
    index row gets a `POST` deleted-handler target through `old_handler_routes`.

Worker and verdicts (through `differ.run` on baseline and work copies, cold workers)
12. Edited `ItemView.get` body (changed statement reached): verified, `statements_reached == total`; changed return
    value: different, wake text shows the request and both bodies.
13. Edited function view `hello`: verified / different; `entered` True.
13b. (async) An `async def` CBV `get` and an `async def` function view: verified or different as for sync views when
    `entered` is traced; if the tracer does not see the frames, the result must be untested or "entry unknown",
    never verified on an unreached gate (the test asserts whichever holds and records which, §10).
14. 500 compared by exception: `ValueError("bad value 1")` -> `ValueError("bad value 2")` is different, and the text
    shows the exception, not HTML; the same exception in both is not different.
15. Database view (`Item.objects.count()`): every request `blocked` -> untested "needs a database"; the same under
    `io: block`; the fixture tree has no `db.sqlite3` afterwards.
15b. (R1-1) A view where one request (say `?full=1`) queries the database and the other requests return before the
    query, with the changed statement reached by the non-blocked requests and no difference: untested "needs a
    database" (not verified). The same view with a difference on a non-blocked request: different.
15c. (R1-2) An edit that adds an ORM call to a view that returned without one: today's behaviour (stub
    `FakeConnection` error vs return) is `different`; under D2 the result is untested "needs a database". The test
    pins the new result and its reason.
15d. (R1-3, R2-1) `DATABASES = {}` (dummy backend) and a view calling `Item.objects.count()`, and one calling
    `connection.cursor()`: both untested "needs a database" (the ORM path through `ops.quote_name` included), never a
    compared `ImproperlyConfigured` 500.
15e. (D3) `ATOMIC_REQUESTS=True` with an sqlite `default`: a view that never queries is untested with "needs a
    database (ATOMIC_REQUESTS opens a database connection for every request)".
16. D2 for functions: a function diff of an ORM helper is untested "needs a database" (before: compared equal on the
    FakeConnection AttributeError).
17. `DEBUG = True` in the fixture settings: 404 bodies are the plain page; a urls.py edit that adds an unrelated
    pattern does not change a 404 body.
18. CSRF middleware on, POST without a token reaches the view (201). `ALLOWED_HOSTS = ["example.com"]`: requests are
    not answered 400.
18b. (D12) A view that sets a cookie on the first request and returns a different body when the cookie is present:
    every request gets the cookie-less body (cookies cleared), so old and new agree request by request.
18c. (D14) `SECURE_SSL_REDIRECT = True` with `SecurityMiddleware`: requests reach the view (not 301) and the route is
    verified on a reached edit.
19. `@login_required` view: M > 0 -> untested "none of the requests reached ..."; M == 0 -> "no request reached the
    handler".
20. Method-aware `routed`: CBV without `delete`: a DELETE answered 405 has `routed` False; a function view's own
    `raise Http404` has `routed` True and, with the changed line reached, is verified.
21. (R1-5) A view returning `get_token(request)` in its body: OLD-A and OLD-B agree, so the request is compared (not
    dropped as non-deterministic); with determinism off it is dropped. The token differs between two inputs of the same
    run only if the reseed is per input (asserts equal tokens for equal inputs).
22. Hook method (D5): editing `ItemView.get_context_data` (or a `get_queryset` used by an inherited Django `get`)
    gives a route target gated on that method; reached -> verified; not reached -> untested "reached 0 of M"; editing
    a method of a project mixin listed in `view_mro` matches too.
23. `MAX_ROUTES_PER_HANDLER` (Django only): a mixin method serving 6 patterns gives 4 route targets and a skipped note
    naming 2; a Flask handler on 6 routes still gives 6.

urls.py (D8, D9)
24. Changing `path("items/<int:pk>/", ...)` to `path("item/<int:pk>/", ...)` (same `name`): target `GET
    /items/<int:pk>/` and `POST /items/<int:pk>/` are different (new 404); the static check gives breaks
    `route:django GET /items/<int:pk>/` and `route:django POST /items/<int:pk>/`; a waiver on `route:django GET
    /items/<int:pk>/` silences only that one.
25. Swapping the view of `hello/` to another function with a different body: different. Swapping to one with the same
    output: untested "no request reached the handler hello in the edited code; the edited URLconf now routes it to
    `views.hello2`" (R1-11). Only `name=` changed: verified plus the "URL name removed" note.
26. Adding a pattern: no target, no break. Dynamic `urlpatterns += [...]`: every baseline row of that URLconf up to 6.
26b. (D8 include) Changing `include("api.urls", namespace="api")` to `include("api.urls", namespace="v1")` targets
    every baseline row under `/api/` (here 1); removing the include entry targets them and the static check gives a
    break per method per row (`route:django GET /api/things/<uuid:tid>/`), found through the included URLconf (R2-5).
26c. (D8 pairing by name) Changing an entry's view and kwargs while also renaming its route text, with the same
    `name="hello"`, pairs the two entries by name: one changed entry gives exactly one target for the old path (not
    a removed plus an added entry), different. The static check works on route texts, so it still reports the old
    path removed (test 24 shape). Two entries swapped in order with nothing else changed: no target, no break.

Absent handlers (D15, R1-7)
27. (a) A CBV gaining `post`, with the routes table rebuilt mid-session by `/legacyguard index` (so it has the POST
    row): untested "the route is new in this edit". (b) The same through `ci.run` with the head index. (c) A new
    Flask handler and a new FastAPI handler in an existing module, through `ci.run`: untested "new in this edit"
    (was different). (d) A new handler in a **brand-new file** (Django, Flask, FastAPI), through `ci.run`: absent in
    the old tree by the own-module rule, untested "new in this edit". (e) A handler whose module exists in the old tree
    but fails to import for another reason: `entered` None, unchanged behaviour.
28. Deleted function view still in urls.py: the URLconf import fails in the new tree -> broken; deleted view and its
    entry both removed: `removed_route_targets` gives a deleted-handler target, different (old 200, new 404).

Warm and cost
29. (R3-1) Baseline warm server with Django: after the first check, the server's `ping` reply lists the root URLconf
    and `api.urls` in `warm` (filled by `django_warm`, §5.11) and has `django_env` False (the server never set up the
    test environment). A second check's baseline route result has `django == {"env_setups": 1, "env_teardowns": 1,
    "urlconf_imported": []}` (§5.10 step 5; read from `differ.run`'s raw worker results, which a forked child returns
    in its result file), while a cold run of the same route has the URLconf modules in `urlconf_imported`. Results equal
    the cold run's. Timing is logged, not asserted.
29b. (R1-4) A function that returns `settings.DEBUG` and one that calls `send_mail(...)`: the same results warm and
    cold, with and without a route target in the same check (the function reads the project's `DEBUG`; `send_mail`
    stays untested "needs the network", never compared through locmem), in both orders that `targets_for` and `ci.run`
    produce.
30. Cost log (not an assertion): cold and warm per-check seconds for test 12's fixture on both interpreters.

Regression
31. Existing route test files pass unchanged except where D15 changes a pinned result (listed in the build report),
    run one at a time: `tests/test_route_gates.py`, `tests/test_route_rename.py`, `tests/test_route_decorators.py`,
    `tests/test_warm.py`, `tests/test_migration_drift.py`.

## 7. Acceptance criteria

1. A fixture CBV `get()` edit and a function-view edit each give route results (verified when the changed statements
   are reached and responses agree; different when the body changes), on Django 6.1.3/Py 3.12 and 5.2.19/Py 3.10.
2. A 500 is compared by exception type and message; the HTML of the error page never appears in a wake.
3. A view that touches the database is untested "needs a database", whether the configured backend is sqlite or the dummy
   backend of `DATABASES = {}` (R2-4: no other driver is installed; other backends are in §10); one blocked request makes the route untested when there is
   no difference; no file appears in the tree; under `io: stub` no ORM call is ever compared on a fake-connection error
   (routes and functions).
4. A urls.py edit that removes or moves a path gives a `different` route result and static breaks keyed
   `route:django <METHOD> <path>` (one per method); an added path gives nothing; a view swap with identical output names the new view in its
   reason.
5. Every route status comes from the unchanged 7.2a/7.2b rules (tests 12-28), plus D15's documented change.
6. Warm baseline (structural): the child does not import the URLconf again, and `setup_test_environment` is called
   once per route run (and torn down), never in the server (test 29). Timing is a log line.
7. Function diffs in a Django project see the same settings warm and cold and with or without routes in the check
   (test 29b).
8. No model calls; `lg_worker.py` and `lg_server.py` stay stdlib-only at import; no download; DRF untouched (D10).
9. The listed regression test files pass, each run alone.

## 8. Known limits to document

- Database views are untested until a test-database mode exists (D2). By `compare_one`'s order, one blocked request
  makes a route untested when no difference was seen, even if other requests were compared and reached the changed
  statements (R1-1). An edit that adds or removes a database call is untested, not `different` (R1-2).
  `ATOMIC_REQUESTS` makes every route untested (D3).
- DRF ViewSets/routers: no rows (D10). APIView: unverified.
- Login-protected views stop at the redirect (untested); `force_login` needs the database.
- Requests come from literal tests and converters only; template-driven forms, file uploads, headers and custom
  `HTTP_*` environ keys are not harvested.
- Per-host URLconfs (`request.urlconf` set by middleware): rows for the default URLconf only.
- `i18n_patterns`: rows carry the index-time language prefix.
- A URLconf with dynamic `urlpatterns` targets all its routes up to 6 (D8); a urls.py view swap with identical output
  is untested (the new view is not traced), with the new view named in the reason.
- Static D9 breaks need the index rows for the full path; otherwise one GET break with a prefix caveat.
- With `DATABASES = {}` the guard also blocks code that only builds SQL text (`str(qs.query)`, which reaches the dummy
  `ops.quote_name`), so it is untested "needs a database"; the same code on an sqlite project runs and is compared.
- Headers and cookies are not compared; cookies are cleared between Django requests (D12).
- `django.setup()` cost on a large project is unknown (D16); work-tree checks pay it per check.

## 9. Risks

- **D2 changes function diffs of Django code** from "compared" (on a fake-connection error) to untested, and turns the
  `different` that an added or removed query gives today into untested (R1-2): a new query in a view or function is no
  longer reported as a behaviour change until a test-database mode exists. No validation document covers Django, so
  the tuning and held-out numbers do not move.
- **D15 changes 7.2a behaviour** for new handlers wherever the routes table has their rows: `ci.run` (so
  `tools/validate.py`) and sessions re-indexed with `/legacyguard index` (R1-7), for all frameworks, including handlers
  in brand-new files. From `different` to untested "new in this edit". Test 27 pins it; do not check it on held-out
  sets. Choose D15 (b) or (c) to limit it.
- D17 (b) sets up and tears down the test environment around each route run in the same process as function runs; a
  route run that is killed by the per-call alarm inside a request still reaches the `finally` (the alarm raises in the
  main thread), but a hard kill of the process does not matter (the process ends). If the user picks D17 (a) instead,
  every Django function diff runs with `DEBUG=False` and locmem mail (a visible behaviour change, test 29b would pin
  it).
- Template engine `debug` is fixed by the first run in a process (template/backends/django.py 23); under D17 (b) a
  route run that builds the engine first leaves it at False for later function runs in that process. It changes no
  compared value (template error pages only), so it is a note, not a fix.
- D7 replaces `django.utils.crypto.secrets`; a project that patches it too may behave differently under the guard.
- A `GuardBlocked` raised through Django's handler skips `request_finished` and leaves the request's transaction state;
  the probe saw the next request work, but a project middleware holding state across requests could misbehave.
- Async views: whether `threading.settrace` sees their frames, and whether `GuardBlocked` propagates through asgiref's
  `async_to_sync` unchanged, are unverified (test 13b and §10).
- The ast-based urls.py diff misses URLconfs built by helper functions; those fall to the dynamic path.
- Creating `connections[alias]` objects to patch their classes (D2) is believed not to connect (it does not for the
  sqlite and dummy backends here); a third-party backend that connects in `__init__` would be blocked at set-up
  (setup error, so "not checked"), unverified.

## 10. What is unverified

- Everything about DRF (D10), Django 4.2 and 6.0 (not installed), Linux bubblewrap for these runs.
- D1 with a `wsgi.py` that assigns `DJANGO_SETTINGS_MODULE` before importing Django in a way that reconfigures.
- D14 (`SECURE_SSL_REDIRECT` with `secure=True`), PUT/PATCH form encoding (5.10 step 3), streaming responses.
- Async view tracing, and whether `GuardBlocked` (a `BaseException`) raised in an async view passes through asgiref's
  `async_to_sync` as itself or wrapped (test 13b records it).
- D2 on any backend other than sqlite and dummy (PostgreSQL, MySQL, Oracle, third-party): no driver is installed in
  either venv, so patching their connection classes, whether creating the wrapper connects, and whether an ORM query
  reaches `ensure_connection` before anything else are unverified (R2-4).
- End-to-end per-check cost: section 3 measured the pieces in probes that imitate the worker, not the built code.
- `query_params` availability before Django 5.1 (not used; the plan sends GET parameters as `data=`).
