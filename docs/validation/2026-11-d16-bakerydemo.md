# D16: Sprint 7.5 Django route diffing on a real project (2026-11-29)

Project: wagtail/bakerydemo, shallow clone at 890285b (2026-11-02), chosen by the user (D16). It was not in either held-out
set, and no guard code was changed for this run. Django 6.0.10 and Wagtail 8.1 (the wagtail dependency also installs DRF).
Python 3.12.16, macOS arm64. Settings `bakerydemo.settings.dev`, with no database file. Guard on main at 90f7d1b.

The clone, its venv and both driver scripts live only in the session scratchpad and are not committed:
- `setup_index.py` builds the session layout: a work tree, a baseline copy, `indexer.refresh` and `snapshot_baseline`.
- `check_edits.py` applies one edit at a time. It runs `engine.targets_for`, then `diff.run`, then
  `checks._django_breaks` (for urls.py edits only), and restores the file after each edit.

## Headline

- **Indexing works on a real project.** 112 files in 3.05 s gave 646 route rows: 430 GET, 124 POST, 57 PUT, 28 DELETE
  and 7 PATCH, `route_framework` = django. The note "15 DRF ViewSet routes are not diffed yet" came out as designed.
- **Only 1 of the 646 rows is the project's own view** (`GET /search/`). Every other row belongs to Django admin, Wagtail
  admin, documents, images or the API. All Wagtail pages are served through the one catch-all `include(wagtail_urls)`.
  So edits to page models (`get_context`, `serve`, `get_posts`) target no route.
- **No edit was checked.** Every result was untested ("needs a database", or the inputs could not be built because the
  database is blocked), or it ran routes the edit does not touch.
- **Bug found: a common root urls.py shape breaks both URLconf checks** (details below). A removed route gets no static
  break, and 6 unrelated admin routes run and are reported "verified".

## Timing

| What | Time |
|---|---|
| `django.setup()` alone, 3 runs | 0.86 s (first), 0.57 s, 0.56 s |
| Resolver walk after setup | 0.055 to 0.077 s |
| Full index (`indexer.refresh`) | 3.05 s |
| `targets_for` | 0.05 to 0.27 s |
| `diff.run`, search view edit (function plus route), cold | 1.12 to 1.54 s |
| The same, warm, first and second check | 1.28 s, then 0.86 s |
| `diff.run`, `BlogIndexPage.get_context` edit, cold / warm ×2 | 0.98 s / 0.72 s, 0.72 s |

On this fixture `django.setup()` cost about 0.2 s; here it costs about 0.56 s on every cold worker. Warm checks save
about 0.4 to 0.7 s. They are still well under the hook budget.

## Edits and results

| Edit | Targets | Result |
|---|---|---|
| `search` view: page size 10 → 12 | function `search`; route `GET /search/` | function untested ("no input ran to completion", 183 inputs tried); route untested "needs a database" |
| `search` view: query key `q` → `query` | same | same |
| `BlogIndexPage.get_context`: one line added | method only (no route: pages are served by the catch-all) | untested: "building a BlogIndexPage was blocked: database is blocked" |
| root urls.py: `search/` → `find/` | **6 unrelated `/django-admin/` routes** | all 6 **"verified"**; **no static break** for the removed `GET /search/` |
| root urls.py: remove `path("sitemap.xml", sitemap)` | **the same 6 admin routes** | all 6 "verified"; **no static break** |

### Bug 1 (important): `urlpatterns +=` turns off both URLconf checks

bakerydemo's root urls.py assigns one literal `urlpatterns = [...]`. It then adds to the list twice:
- `urlpatterns += ...` inside `if settings.DEBUG:`, which is Django's documented way to add static-file routes in development;
- `urlpatterns += [path("", include(wagtail_urls))]` at the end.

`django_urls._urlpatterns_value` returns None as soon as it sees any `+=`. That has two effects:
- `urlconf_route_targets` treats the list as non-literal and targets every row of the file. The 6-route cap then keeps
  the first 6 rows in table order, which are the Django admin routes. None of them is the edited entry.
- `removed_routes` returns None, so `_django_breaks` files no break at all.

Together, renaming or removing a route gives no break. The Stop report instead shows 6 "verified" routes that the edit
never touches. That is a false pass, not just a missed check.

Possible fixes (not built):
- Read `urlpatterns = [literal]` followed by top-level `urlpatterns += [literal]` (also inside a top-level `if`) as one
  list of entries. Additions that are not literals, such as `staticfiles_urlpatterns()`, would make the list partial,
  but the entries that can be seen would still be paired.
- When the list really is non-literal, prefer the rows whose handler is in the project, and never call a route that
  was chosen only because of the cap "verified".

### Bug 2 (minor): "the handler the handler could not be traced"

When a route's handler is outside the project (here, Django admin views in site-packages), the target has no handler
qualname. `diff.py` falls back to the name "the handler" and then writes "the handler {name}". The same wording is
probably reached for Flask and FastAPI routes whose handler is outside the project. The fix is to say "the handler"
once.

### Not a bug, but worth knowing

- The function-level `search` result says "no input ran to completion" and does not say the database was the reason.
  The route result says "needs a database". The two reasons differ for the same cause.
- `GET /django-admin/login/` answered 500 in the baseline, presumably because the blocked database raised inside the
  admin login view. That is consistent in both trees, so it is not a difference.

## What this says about 7.5

- The machinery is sound on a real project with Django 6.0: the resolver walk, CBV rows, the DRF note, the database
  block, the warm server, and no network leaks or hangs. Django 6.0 is now exercised, at least on this project; 4.2 is
  still not.
- On a Wagtail-style, database-backed site the route diff checks nothing, because of the D2 database block and because
  pages are served through the catch-all. Until there is a test-database mode, the realistic value of 7.5 on such
  projects is the static urls.py check, and Bug 1 currently disables that check for the most common root urls.py shape.

## Rerun after the fix (2026-11-29)

Both bugs were fixed (plan `docs/research/2026-11-sprint7-5-fix-urlconf-plan.md`). Same clone, same scripts:

| Edit | Targets | Result |
|---|---|---|
| root urls.py: `search/` → `find/` | `GET /search/` only | untested "needs a database"; break `route:django GET /search/` |
| root urls.py: remove `sitemap.xml` | `GET /sitemap.xml` only | untested "needs a database; the edit removed its entry"; break `route:django GET /sitemap.xml` |
| the three view and model edits | unchanged | unchanged (untested through the database block) |

No unrelated admin route runs and nothing reads "verified". Bug 2's wording is not reached by these edits (no target
with an outside handler); it is pinned by fixture tests.
