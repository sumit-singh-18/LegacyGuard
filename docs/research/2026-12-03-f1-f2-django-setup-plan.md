# Fixes for F1 and F2 from the DRF check (plan, 2026-12-03)

Source: `docs/validation/2026-12-03-drf-tacticalrmm.md` §4. Both findings stop whole classes of Django projects from being
checked at all, so they come before M1's code. Run directly (no sprint loop). Decisions D1-D4 at the end are the
user's; the build starts after they are answered.

**Answered (the user, 2026-12-03): D1 (a), D2 (a), D3 (a), D4 (a), all as recommended.** Built the same day; results in
`docs/validation/2026-12-03-drf-tacticalrmm.md` §8. Build note: F1b's SessionStart note had to tolerate `refresh`
returning nothing (hooks fail open; three existing tests caught it).

## F1: a log file inside the tree is refused at setup

**What happens:** tacticalrmm's `LOGGING` has `logging.FileHandler` on `<tree>/tacticalrmm/private/log/django_debug.log`.
`django.setup()` runs `dictConfig`, which opens the file in append mode. Under `setup_phase()` 6.8a redirects only
cache-like paths (`_cache_like`: a path part containing "cache", or `.pickle/.pkl/.cache`), so the open is refused,
`django.setup()` raises `GuardBlocked`, every worker reports the setup error, and route introspection exits 1. The
index then falls back to decorators (0 Django routes) **with no message**.

**Fix (F1a), recommended D1 (a):** add log-like paths to the setup redirect: `_cache_like` becomes `_redirectable`,
true for today's rule or a path below the project or home whose name ends `.log` or `.log.<digits>` (rotating handlers)
or that has a folder part named `log` or `logs` (case-insensitive). Everything else in 6.8a stays: only during
`setup_phase()`, written to `<run scratch>/shadow/<real path>`, read back from there, append mode starts from the real
file's content, the real file is never touched. During a compared call nothing is redirected, as now: a handler opened
at setup keeps writing to its shadow file through the open descriptor (never compared); a `delay=True` handler opening
on first log record during a call is refused, and `logging` swallows that error (`Handler.handleError`) in both trees.

**Fix (F1b), visibility:** when introspection fails, `indexer/routes.introspect` keeps the last line of the child's
stderr (it has the exception) and the index stores it as meta `routes_introspect_error`; `/legacyguard:index` and the
SessionStart context say "route introspection failed (`GuardBlocked: ...`); routes come from decorators only". Today
this case is silent.

## F2: Celery's Django fixup puts the throwaway folder on `sys.path`

**What happens:** `tacticalrmm/__init__.py` imports its Celery app; `Celery(...)` installs `DjangoFixup`, whose
`install` runs `sys.path.insert(0, os.getcwd())` (`celery/fixups/django.py` line 79). The cwd is the Sprint 7.4
throwaway clone of the tree, so every project module imported after that (all `INSTALLED_APPS`, since settings import
first) comes from the clone. The clone has the same bytes, but the worker's tree check (`run_function`,
`lg_worker.py` near line 2826) reports `wrong_tree`, and line tracing and gates are keyed on tree paths, so nothing is
compared. Any Django project using Celery's fixup hits this; so does any code that puts `''`, `.` or `os.getcwd()` on
`sys.path` at import (common in `manage.py`-style bootstraps).

**Measured (a throwaway probe script, not guard code, not kept):** `django.setup()` plus three app modules, cwd = a clone:
64 project modules load from the clone, 29 from the tree. Removing the cwd entry after setup is too late (the 64 are
already loaded). With a path-mapping finder in place of `PathFinder`: 0 from the clone, 93 from the tree, `django.setup()`
fine. The first probe broke psycopg's import because the replacement finder lacked `PathFinder`'s other methods
(`find_distributions`, used by `importlib.metadata`); a subclass of `PathFinder` fixed that.

**Fix (F2a), recommended D2 (a):** in `lg_worker.prepare`, after `use_cwd`, replace `importlib.machinery.PathFinder` in
`sys.meta_path` with `_TreeFinder(PathFinder)` (stdlib only). `find_spec(name, path, target)` calls the parent; if the
spec's origin, or for a namespace package any of its `submodule_search_locations`, is inside the throwaway folder, it
searches again with every `path`/`sys.path` entry inside the folder (`''` and `.` count as the cwd) mapped to the same
relative place in the tree, and returns that spec (or the original if the tree has no such file: then the tree check
still reports `wrong_tree`, now naming the cause). Mapping: folder root -> request `root`; with
`behavioral_diff.cwd: <subdir>`, `cwd_root` -> `root`. Only `clone` and `copy` modes map (`empty` has no project files,
`off` is the tree). Applies wherever `prepare` runs: cold workers, warm server and its children, INTROSPECT,
`lg_migrations.py`, `lg_openapi.py`, characterize. `sys.path` itself is left as the project made it.

**Fix (F2b), wording:** when `wrong_tree` still happens, the reason names the `sys.path` entry the module came from
("`accounts.views` resolved to `<folder>/accounts/views.py` through the sys.path entry `<folder>`, the throwaway working
folder added at import").

**Not in scope (D3 (a)):** the affected-tests pytest launcher. Under Celery it also imports project modules from the
clone, but the clone holds the same bytes and results are keyed by node id, so pass/fail is unaffected; the coverage
map runs in the tree. Option (b) installs the same finder in the launcher.

## Tests (fixtures; Celery is not a dev dependency, a module that does what the fixup does stands in)

1. F1: a Django fixture whose `LOGGING` writes `<tree>/proj/log/debug.log`: `django.setup()` succeeds, routes are
   indexed, a route diff runs, the tree file is never created or changed; same for `x.log.1` and a `logs/` folder.
   A non-log, non-cache write at import is still refused (6.8a pinned).
2. F1b: introspection that fails at setup stores `routes_introspect_error`, and `/legacyguard:index` prints it.
3. F2: a package whose `__init__` runs `sys.path.insert(0, os.getcwd())`: functions imported after it resolve to the
   tree, a raise edit reads `different` (today `wrong_tree`), a noop edit `verified`; also `''` and `.`; `cwd: <subdir>`;
   warm server and child; namespace package; `empty` and `off` modes unchanged.
4. F2: `importlib.metadata.version(...)` still works with the finder in place (the probe's psycopg failure).
5. Existing suite green on 3.12 and 3.10.

## Validation (D4 (a))

Rerun the same 31 edits of D14 on tacticalrmm without the `LOG_DIR` override (D-2 dropped; D-1, D-3, D-4 kept) and
report every status change against `results.jsonl`. Prediction, written now: the index builds without the override;
the 34 `wrong_tree` function results become runnable, and most then read untested for other reasons (no inputs,
network, database); route results stay 401-untested. This is the project the findings came from, so it is not
independent evidence; the gain on other projects is unknown.

## Limits known now

- F1a widens 6.8a: a setup-time write to any file under a `log`/`logs` folder in the tree or home is now redirected,
  not refused. It is still never a real write.
- F2a maps by relative path; a project that builds a different file layout in its cwd at import is not handled.
- Code that compares `module.__file__` with `os.getcwd()` sees the tree path, as it does with `cwd_mode: off`.

## Decisions for the user

- **D1** F1 scope: (a) log-like paths only (recommended); (b) every setup-time write under the project redirected
  (broader change to 6.8a; home still log/cache only).
- **D2** F2 approach: (a) the path-mapping finder (recommended); (b) turn the throwaway folder off for Django projects
  (loses the 7.4 safety); (c) strip the cwd entry after setup (measured: too late).
- **D3** affected-tests launcher: (a) leave it (recommended); (b) same finder there.
- **D4** validation: (a) rerun D14's 31 edits on tacticalrmm (recommended); (b) also pick a second Celery + Django
  project by a fixed rule first.
