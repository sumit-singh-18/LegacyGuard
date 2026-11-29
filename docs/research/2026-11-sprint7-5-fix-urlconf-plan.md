# Sprint 7.5 fix: reading `urlpatterns +=` URLconfs, and the doubled "the handler" text

Researcher agent, 2026-11-29. Code read on main, the tree Sprint 7.5 and the name-lookup fix landed in. This plan
covers no product code.

Sources:
- `docs/validation/2026-11-d16-bakerydemo.md` (the D16 real-project check);
- CLAUDE.md "Sprint 7.5";
- `docs/research/2026-11-sprint7-5-plan.md` (D8, D9);
- the code, cited by file and line;
- two Django pages and Django 6.1.3's own source (section 2).

## User decisions (coordinator fills this in)

- 2026-11-29, asked after reviewer round 4 (REVISE; two blocking items in test specs 26 and 27, design sound):
  - **Round 4:** fold the four round-4 corrections into the plan and build; no fifth plan round. The build reviewer
    checks that the corrections were applied.
  - **D1-D13:** option (a) for every decision, as recommended.

## 0. Reviewer corrections

Round 1 (REVISE). Each correction and how it was resolved:

- **R1-1 DEBUG-only rows at run time.** Confirmed in code. `lg_worker._django_caller` calls
  `setup_test_environment(debug=False)` (2089-2095) before `django_urlconf_walk()` imports the URLconf (2101).
  INTROSPECT does not, so the index has the DEBUG-only rows, but cold route runs never serve them.
  - (a) The condition note now says that route runs use Django's test environment with DEBUG off (D2, 5.2).
  - (b) The warm-server mismatch is new decision D11. `django_warm` (2053-2066) walks the URLconf with no test
    environment, so a warm old tree would serve DEBUG-only routes and a cold new tree would not. This was inferred in round 1; the reviewer's
    round-2 run confirmed it. Round 1 recommended walking the URLconf with `settings.DEBUG` set to False; round 2
    replaced that with a reload design (R2-1), and round 3 replaced that with "do not warm a DEBUG-dependent URLconf" (R3-1).
  - (c) New decision D12: rows claimed by an entry whose condition mentions `DEBUG` are not targeted and are named in
    `skipped`.
  - Section 2 and the limits now say that DEBUG-only rows are 404 at run time.
- **R1-2 Test 9.** Section 5.4 now separates the texts. The engine puts the note in `route_note`, which is appended
  to every status at 1856-1858. `_route_verdict` puts the basis reason in `r.reason` only where DONE would be set.
  Test 9 now asserts UNTESTED, the same-early text and the exact note. New test 10 (an unconditional
  `+= helper_patterns()` that serves a project view) pins the DONE override.
- **R1-3 Loosening a condition.** In `changed`, a pair whose old condition is non-empty and whose new condition is
  empty, with equal text, is unchanged: no pair, no target, no break. Every other condition change is a changed pair.
  The condition note is added only when the new condition is non-empty and differs from the old one. Test 8(c) now
  matches.
- **R1-4 Step 1 of `claim_rows`.** Step 1 now also requires the row's path, minus `"/" + prefix`, to equal the entry's
  own display route. Rows under a list-include prefix fall to step 3. New test 15.
- **R1-5 Row set for a non-root URLconf.** The set is now defined (D6), and step 4 is off when the set cannot be
  bounded by a prefix. New test 13.
- **R1-6 Fail-open for the static check.** `_django_breaks` gets its own try/except returning `[]` (5.3). Acceptance
  6 and test 23 now monkeypatch a raise into both `_static(...)` and `urlconf_route_targets`. The callers are `pre_edit.py` 128,
  `audit.py` 54 and `ci.py` 168, and none of them has a local guard.
- **R1-7 D10 on files that are not URLconfs.** `_pattern_parts` now returns `NO_BINDING` or None (unreadable) or the
  parts. The note fires only for "unreadable", and only when `rel` is a URLconf the index knows (the engine's `own or
  is_root` rule). New negative test 20.
- **R1-8 Interaction test (now test 21).** It now calls `index_routes._urlconf_paths` directly and asserts `["/hello/", "/debug-hello/"]` in
  file order. The call is direct because `old_handler_routes` returns `baseline_routes` rows first (routes.py 227-237).
- **R1-9 Relative imports.** An `ImportFrom` with `level > 0` is left unresolved, so it falls back to the prefix
  rules. Test 1 has one assertion for it.
- **R1-10 Bug 2 wording.** `who` is now "the handler `RedirectView.get` (outside the project)". Test 16's prefix is
  adjusted. `tests/test_route_gates.py` 609 and 635 ("the handler h ...") are listed under regression test 28.
- **Optional, all adopted:**
  - Test 17 notes that 821 and 827 also fail on main, but only for a target with `old_handler` and `callees=[]`, which
    production never builds (engine 478-479).
  - Test 11 uses one edit.
  - D1 lists `match` among the forms that give None, and ignores bindings local to a function.
  - `claim_rows` no longer takes `imports`, because aliases are already resolved into `include_target`.

Round 2 (REVISE). The reviewer ran test 22 on main with `ROOT_PLUS`, `warm: true` and three `diff.run` calls.
`GET /debug-hello/` was DIFFERENT on every check (old 200, new 404), so the D11 mismatch is **confirmed**, no longer
inferred. Test 22's wording is fixed: the baseline server is warm from the first check, and the assertion holds on
every check.

- **R2-1 D11 must not change how views import.**
  - Problem: `django_warm` is what first imports the project's modules in the baseline server (diff.py 1797;
    lg_server.py 137-138). Setting DEBUG off around the whole walk would import views with DEBUG off in the old tree
    only, so a module-level `FLAG = settings.DEBUG` would give a false DIFFERENT in function diffs.
  - New design (D11, 5.5):
    1. Walk with the project's DEBUG, exactly as today.
    2. Set `settings.DEBUG = False`, call `clear_url_caches()`, reload only the walked URLconf modules whose file is
       in the project (innermost first, root last), and walk again.
    3. Restore DEBUG in a `finally`.
  - The cost is stated exactly in D11. New test 24 (numbered after round 3) covers a module-level `FLAG`. `test_29_warm_baseline_server_and_29b_function_settings`'s assertions are kept.
- **R2-2 Step 1's path check and regex entries.** `route_display` is replaced for regex entries by a port of
  `lg_worker._regex_display` (1786ff): `re:` fallbacks and `<argN>` groups come out exactly as the row's path does.
  Step 3 uses the same display. New regression test 25 (numbered after round 3) renames `re_path(r"^page/(\d+)/$", ...)`.
- **R2-3 D12 scope.**
  - (a) D12 now also covers D4. The unclaimed rows of a changed opaque part are skipped when that part's **old**
    condition is DEBUG-only. Test 9 now asserts `skipped`. Acceptance 7 is unchanged, and now holds.
  - (b) The **old** entry's condition counts.
  - (c) "DEBUG-only" means a positive conjunct, `settings.DEBUG` or `DEBUG`, in the enclosing `if` tests. It is
    computed from the ast, never from the text. `else` branches and `if not settings.DEBUG:` are not DEBUG-only. Test
    1 has the assertion.
- **R2-4 Parse failures.** `readability()` returns "syntax" for text that does not parse. That gives no D10 note, no
  URLconf targets and no break. Assertions are in tests 4 and 20.
- **R2-5 Test 9's expected text.** `{expr}` is the **old** text of each changed or removed opaque part, as
  `ast.unparse` prints it (single quotes). Test 9's literal is fixed. An opaque part that is only added gives no
  targets, the same rule as other additions.
- **Optional, both adopted:**
  - A class body that binds `urlpatterns` is ignored, like a function-local binding.
  - `route_targets` (view edits) still targets DEBUG-only rows. This is listed as a limit with its cost.

Round 3 (REVISE, the last allowed revision before round 4):

- **R3-1 D11 must never run a URLconf body twice.**
  - Confirmed in `.venv-dev` (Django 6.1.3): `register_converter` raises on a repeated name
    (`django/urls/converters.py` 53-55), and `admin.site.register` raises `AlreadyRegistered` (`admin/sites.py` 132).
    The registry is process state, so both the reload and the drop-and-reimport fallback fail.
  - D11 (a) is now the reviewer's suggested design. A new standard-library-only `lg_worker.urlconf_reads_debug` checks
    the root URLconf and the project URLconfs it statically includes with `ast`. If any of them mentions `DEBUG`, or
    cannot be parsed, the baseline server does not walk the URLconf, so each child imports it once, cold, after DEBUG
    is set off, exactly as cold runs do. Otherwise the server warms as today.
  - There is no reload and no `sys.modules` surgery. The cost (no URLconf or view warmth for DEBUG-dependent
    projects) is stated in D11, 5.5 and the limits. `test_29_warm_baseline_server_and_29b_function_settings` is
    unchanged.
  - New test 27: `warm: true`, a DEBUG-dependent urls.py calling `register_converter`, a route using the converter
    and a view edit. Warm results must equal the cold run's and never mention "already registered".
- **R3-2 A removed binding.** New decision D13 (recommended (a)). When the before text is readable, the after text has
  no `urlpatterns` binding, and the file is a known URLconf, the after list counts as empty. Every visible old entry
  is then removed (breaks and removed-pair targets, with D12 applied), and the old opaque parts count as changed, with
  one note. New test 26.
- **R3-3 Numbering and references.**
  - The tests are renumbered 1-28 with no gap: the module-level `FLAG` test is now 24, the regex test 25, and the
    regression list 28; 26 and 27 are new.
  - The acceptance criteria are renumbered 1-10.
  - Existing tests are named by function (for example `test_24_moved_path_is_different_and_breaks_per_method`).
  - New tests are named `test_uc<NN>_*`, which collides with no existing name.
- **Optional (taken: treat as `debug_only`).** A `static(...)` or `staticfiles_urlpatterns(...)` part, imported from
  Django's modules, is `debug_only` wherever it appears, including Django's unconditional documented form. Its D4
  rows are skipped, not targeted (D2, test 1).

Round 4 (REVISE). The user decided to fold these corrections in and build without a fifth review round; the build
reviewer checks them.

- **R4-1 Test 26 against the claim rules.**
  - Rule added to D13 and 5.2 (the recommended option): for a removed binding, removed-pair targets go project-handler
    rows first, then the rest, each in claim order, capped at 6; rows over the cap go to `skipped`.
  - Test 26 now expects `/items` GET, `/items` POST, `/hello` GET, `/submit` POST, `/things/<uuid:tid>/` GET, then
    `GET /go/`. The other `/go/` rows are skipped as over the cap, and the DEBUG rows are skipped by D12.
- **R4-2 Test 27's ping field.** It now asserts `"config.urls" not in ping["warm"]` and `ping["django_env"] is False`.
  `django_env` is a bool (`lg_server._django_env` 67-74).
- **R4-3 `urlconf_reads_debug`.**
  - (a) Candidates are realpathed before `_in_tree`, and a root URLconf not found under the project counts as True.
  - (b) Calls to Django's `static(...)` and `staticfiles_urlpatterns(...)` count as mentions.
  - Both rules are folded into D11 steps 1 and 3, and test 27 has unit assertions for each (the unconditional
    `+ static(...)` form, a missing root file, a symlinked `sys.path` entry).
- **R4-4 D13 note kind.** The note now uses a new kind, `django-urlconf-removed`, kept apart from
  `django-urlconf-unread`. Test 26 asserts the kind.

## 1. Summary

**Bug 1 is a false pass.** `runner/django_urls.py::_urlpatterns_value` (lines 82-100) returns None as soon as it sees
any of these:
- `urlpatterns += ...` (91-92);
- `.append/.extend/.insert/__iadd__` (93-96);
- more than one assignment (97).

The common root shape is exactly that: `urlpatterns = [...]`, then `if settings.DEBUG: urlpatterns += static(...)`,
then `urlpatterns += [path("", include(...))]`. With None:
- `entries` (103-130) returns None, `changed` (133-166) returns `([], True)` and `removed_routes` (169-177) returns
  None.
- `guardlib/checks.py::_django_breaks` (263-300) files no break.
- `guardlib/engine.py::urlconf_route_targets` (342-401) takes the `dynamic` branch (363-365). That branch lists every
  row whose `urlconf_file == rel` in table order, and the cap `MAX_URLCONF_ROUTES`=6 (209, 383-387) keeps the first
  six.

**Why those six were admin rows.** `lg_worker.django_routes.walk` (1961-1975) gives rows of a list include, such as
`admin.site.urls`, the outer `urlconf_file`: `inner` is None at 1969 and 1972. So they count as the root's own rows,
and they come first. Their handlers live in site-packages, so `_route_handler` (248-249) returns `{}`, and the result is
DONE "entry unknown" (`diff.py` 803-808).

**The fix.**
- Read the first literal plus every addition at module level, inside `if` or inside `try`, as one ordered entry list.
  Each entry carries a `condition`.
- A non-literal addition becomes an opaque "other" entry. The list is then *partial*, but the visible entries still
  pair and still break.
- One shared routine assigns each row to the entry that serves it.
- A route picked only because the list could not be read never reads "verified".
- Entries under a `DEBUG` condition are not run, because route runs set DEBUG off.

**Bug 2.** `diff.py:768` falls back to the name "the handler", and 799, 805 and 807 then print "the handler {name}".
821 and 827 ("the old handler {name}") have the same pattern. Fix: build the noun phrase once. When the index row knows
the qualname of a handler outside the project, use that qualname.

## 2. Evidence about the Django shapes

From the sources:
- Django's docs give `urlpatterns = [ ... ] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)` for
  serving files during development. The helper "works only in debug mode and only if the given prefix is local".
  Source: [How to manage static files](https://docs.djangoproject.com/en/5.2/howto/static-files/).
- Django "runs through each URL pattern, in order, and stops at the first one that matches". `urlpatterns` "should be
  a sequence of `path()` and/or `re_path()` instances". Source:
  [URL dispatcher](https://docs.djangoproject.com/en/5.2/topics/http/urls/).
- In Django 6.1.3, read in `.venv-dev`:
  - `django/conf/urls/static.py` 21-30: `static()` returns `[]` unless `DEBUG` is on and the prefix is local.
  - `django/contrib/staticfiles/urls.py` 5 and 18-19: `urlpatterns = []`, then
    `if settings.DEBUG and not urlpatterns: urlpatterns += staticfiles_urlpatterns()`.
  - `AdminSite.urls` returns the tuple `(self.get_urls(), "admin", self.name)` (`django/contrib/admin/sites.py`
    325-326).

From the guard's own code:
- **DEBUG-only rows are always 404 at run time (R1-1).** INTROSPECT imports the URLconf with the project's settings, so
  with `DEBUG = True` the index has the rows from `if settings.DEBUG:` and from `static()`. A cold route run calls
  `setup_test_environment(debug=False)` before it imports the URLconf (`lg_worker` 2093 before 2101). Module-level
  `if settings.DEBUG:` is therefore False there, and those paths answer 404 from routing in both trees.
- **Reviewer probe on main:** editing `views.hello` under the section 6 fixture gave `GET /debug-hello/` untested,
  "answered 404 before the handler ran", while `GET /hello/` was DIFFERENT.

Inferred: order matters to Django only when patterns overlap. Pairing, removal and claiming here never depend on the
order of entries, so the read order only needs to be stable.

## 3. How the pieces interact today

All line numbers are on main.

- **`_urlpatterns_value`** (django_urls.py 82-100). Today: one top-level literal, else None. After: replaced by
  `_pattern_parts` (5.1).
- **`entries`** (103-130). Today: elements of that literal; a non-route element is `kind="other"`. After: every part,
  each with a `condition`; opaque parts are "other".
- **`changed`** (133-166). Today: None on either side gives `([], True)`; when an "other" text changes it reports
  `dynamic`, and pairing still runs; entries pair by exact text, then `(kind, route)`, then `name`. After: the same
  order, plus the condition rules in R1-3; "other" entries are compared with their conditions.
- **`removed_routes`** (169-177). Today: None on either side gives None; an entry counts as kept when some new entry
  has the same regex-ness and route. After: kept only by a new entry that is unconditional or has the same condition
  (D2).
- **`removed_names`** (180-183). Today: `entries(...) or []`, so a dynamic side means no notes, silently. After: no
  code change; it now sees the `+=` entries.
- **include() matching** (engine 366-371, checks 279-284; two copies). Today: a row matches by the include's module
  file, or when its path starts with `"/"+prefix+route`. An empty route matches every row in another file. An include
  of a module object keeps the alias text (`_include_target` 72-79). After: one shared `claim_rows` (D6).
- **Non-include matching** (engine 373-374, checks 285-286). Today: `own_pattern == entry.route`, which also claims
  list-include rows whose inner pattern happens to be equal (R1-4). After: D6 step 1 also checks the path.
- **Dynamic targeting** (engine 363-365). Today: every own row in table order, capped at 6. After: unclaimed rows (D4)
  or the whole-file fallback with project rows first (D5); neither is ever "verified".
- **Verdict** (diff.py 761-810). Today: with no gate and an unknown entry the route is DONE "entry unknown". After:
  unchanged for entry-paired targets (D7); basis `unclaimed`/`file` gets the D5 override.
- **Warm baseline** (`django_warm` 2053-2066). Today: imports the URLconf under the project's DEBUG; cold runs import
  it under DEBUG False. After: D11.
- **`_urlconf_paths`** (indexer/routes.py 252-273). Today: uses `entries`, so an `+=` URLconf gives deleted views no
  urlconf path. After: works once `entries` reads the file.
- **Static check callers** (checks.py 328 and 465; pre_edit.py 128, audit.py 54, ci.py 168). Today: `_django_breaks`
  runs without a guard. After: wrapped (R1-6).

The existing `test_26_added_pattern_and_dynamic_urlpatterns` (`tests/test_django_routes.py` 977-985) pins today's
behaviour: an `+=` edit gives 6 targets. Its second half must be rewritten (test 18).

## 4. Decisions for the user

Each decision has a recommended option, and the test that pins it is named.

### D1. Which forms build a readable list

**(a) Recommended.** Statements count when they are at module level, or at any depth inside `if`/`elif`/`else` or
`try`/`except`/`else`/`finally` blocks at module level. The readable forms:
- `urlpatterns = X` or `urlpatterns: T = X`, unconditional. This resets the list; a later unconditional plain
  assignment without self-reference starts it again.
- `urlpatterns += X`, `.extend(X)`, `.append(el)`, `.insert(i, el)`. For `insert`, a constant `0` prepends; any other
  index appends.
- `urlpatterns = urlpatterns + X` appends; `urlpatterns = X + urlpatterns` prepends.

Here `X` is a List or Tuple literal, or an `ast.Add` chain of literals, opaque operands and, at most once, `urlpatterns`.

**Function and class bodies.** A `def` that binds its own `urlpatterns` locally and has no `global urlpatterns` uses a
different variable, so it is ignored. So is a `class` body that binds `urlpatterns`: that is a class attribute, not the
module global (R2 optional).

**Parse failure (R2-4).** Text that does not parse is "syntax", not unreadable. It gets no URLconf targets, no break
and no D10 note. The edited file no longer imports, and the diff reports that on its own.

**Forms that give None (truly non-literal):**
- a first value that is not a literal or an Add chain;
- a plain assignment under `if`, `try` or `match`;
- any statement inside a `match` block (optional item);
- a write or mutation of the module-level name inside a `def` without a local binding, a loop, a comprehension or a
  `with`;
- `urlpatterns[...] =`, `del urlpatterns...`, or a `global urlpatterns` that writes;
- any other method call on `urlpatterns`.

**(b)** Top-level and `if` only. **(c)** Top-level `+=` only.

Recommendation (a): `try: import x; urlpatterns += [...] except ImportError: pass` is the common way to add an optional
debug app. Pinned by test 4.

### D2. Entries under a condition

**(a) Recommended.**
- **Condition text.** Each entry carries `condition`: `ast.unparse` of the enclosing tests joined with " and ";
  `not (T)` for `else`; `try` and `except <type>` for try blocks; "" when unconditional.
- **`debug_only` (R2-3 c).** Each entry also carries `debug_only: bool`, computed from the ast and never from the text.
  It is True when some enclosing `if` test, taken in its true branch, is a positive DEBUG conjunct:
  - the test itself is `Attribute(attr="DEBUG")` or `Name("DEBUG")`;
  - or the test is a `BoolOp(And)` that has such a value.

  An `else` branch, `if not settings.DEBUG:` and `if settings.DEBUG or X:` are not DEBUG-only.
- **`static()` parts are DEBUG-only (R3 optional).** An opaque part that is a call to `static` or
  `staticfiles_urlpatterns`, imported from `django.conf.urls.static` or `django.contrib.staticfiles.urls` (through
  `_aliases`-style import tracking), is `debug_only` wherever it appears. Both return `[]` unless DEBUG is on (section
  2), so their rows are 404 in every route run. Django's documented unconditional form, `urlpatterns = [...] +
  static(settings.MEDIA_URL, ...)`, therefore has its D4 rows skipped too. An `Add` chain with such a call keeps its
  other parts as they are.
- **Pairing in `changed` (R1-3):**
  - Equal text with the old condition non-empty and the new one "" is **unchanged**. Loosening a condition is an
    addition, so there is no target and no break.
  - Any other change of condition with equal text is a changed pair. That covers "" to `C`, and `C1` to `C2`.
  - The `(kind, route)` and name steps pair across conditions as before.
  - The changed-pair target gets `URLCONF_CONDITION_NOTE` only when the new condition is non-empty and differs from the
    old one. The note reads: "the edit made its entry depend on `{cond}`; route runs use Django's test environment
    with DEBUG off, so an entry under `settings.DEBUG` is not served there".
- **Removals for D9:**
  - An old unconditional entry whose route is now served only under a condition counts as removed. The break text says
    "the edited URLconf serves it only when `{cond}`".
  - A removed conditional entry's break says "(it was served only when `{cond}`)".

**(b)** Ignore conditions. Moving a route under `if settings.DEBUG:` would then pass silently.

Recommendation (a). Pinned by test 8.

### D3. Removed-route breaks when the list is partial

**(a) Recommended.** File breaks for visible entries, with no caveat. **(b)** File them with a caveat ("may still be
served by `<expr>`"). **(c)** File none.

Recommendation (a). Breaks are waivable. An entry moved into an opaque helper in the same edit is rare; it is listed as
a limit. Pinned by test 6.

### D4. Targets when an opaque part's text changed

**(a) Recommended.** Target the *unclaimed* rows, meaning rows in the D6 row set that no visible entry claims:
- project-handler rows first, then the rest, in table order, capped at 6;
- each target has `route_basis="unclaimed"` and the route note `URLCONF_UNCLAIMED_NOTE`;
- `{expr}` in that note lists the **old** text of each opaque part that has no equal `(condition, text)` in the new
  list, as `ast.unparse` prints it, joined with ", " (R2-5);
- an opaque part that only appears in the new list gives no targets (an addition);
- when every such old part is `debug_only`, the unclaimed rows are skipped, not targeted (D12, R2-3 a);
- with no difference, the D5 verdict rule applies;
- visible pairs are planned first.

**(b)** Every own row, as today.

Recommendation (a). Pinned by tests 9 and 10.

### D5. A list that is truly non-literal (`_pattern_parts` None on either side)

**(a) Recommended.**
- **Order:** project rows first (handler file in the tree, `engine._in_tree(r.file)`), then the others, in table
  order, capped at 6. Each target has `route_basis="file"` and the route note `URLCONF_UNREAD_NOTE`.
- **Verdict:** a difference is DIFFERENT. Wherever `_route_verdict` would set DONE (806 and 809, "entry unknown"
  included), it leaves UNTESTED with `URLCONF_BASIS_REASON` instead. The same applies to `route_basis="unclaimed"`.

**(b)** As (a), but allow DONE for an entered project handler. **(c)** Keep today's behaviour.

Recommendation (a): these routes were not chosen because the edit touched them. Pinned by tests 10 and 11.

### D6. Which rows an entry serves (`django_urls.claim_rows(entries, rows, rel, prefix, is_root)`)

**(a) Recommended: static claiming, with no index change.**

**Row set (R1-5):** rows whose method is not ANY, chosen by where `rel` sits:
- **Root URLconf:** every row.
- **Non-root with a non-empty `prefix`:** own rows (`urlconf_file == rel`) plus rows whose path starts with
  `"/" + prefix`.
- **Non-root with `prefix == ""`:** own rows plus rows whose `urlconf_file` matches an include target of `rel` by
  file. Step 4 is off in this case.

**Claiming steps**, applied to each row in the set in this order:
1. **Own row, plain entry (R1-4).** An own row is claimed by a non-include entry only when all of these hold:
   - its `own_pattern` equals the entry's route;
   - `row.path == "/" + prefix + display(entry)`;
   - the `url_name` agrees when both have one (engine 374).

   Here `display` is the worker's rule (R2-2):
   - a `path()` route is used as written;
   - a `re_path`/`url` route goes through `regex_display`, a verbatim port of `lg_worker._regex_display` (1786ff).
     That is pure string code: `re:` + raw for an escaped alnum or leftover metacharacters, and `<argN>` for unnamed
     groups.

   A unit test checks the port against `lg_worker._regex_display` on a list of patterns. `route_display` is kept only
   for the no-rows break text (checks.py 292).
2. **File match.** A row of another file is claimed by the include entry whose resolved module file matches (through
   `module_files` and `endswith("/" + f)`).
   - Aliases resolve through absolute imports: `import a.b as x` and `from a import b as x` turn `include(x)` into
     `a.b`. This also matches absolute site-packages paths.
   - Relative imports (`level > 0`) stay unresolved (R1-9).
3. **Prefix.** A remaining row whose path starts with `"/" + prefix + display(entry)` is claimed by the entry
   with the longest **non-empty** route. This covers nested includes and list includes such as `admin.site.urls` and
   `(lib_patterns, ...)`.
4. **Empty-route include.** Remaining rows of other files go to the single empty-route include entry, if exactly one
   exists and step 4 is on. Otherwise they stay unclaimed.

The function returns the claimed rows for each entry index, plus the unclaimed rows. It never raises on rows with empty
fields.

**(b)** A new route column `entry_pattern`, written by `walk`, plus a `ROUTES_VERSION` bump.

Recommendation (a): no worker or index change, and it fixes the empty-route, module-object and list-include cases.
Pinned by tests 12, 13, 14 and 15.

### D7. Paired entries whose handler is outside the project

**(a) Recommended.** Keep 7.2a: DONE "entry unknown" on equal responses, with the D8 wording. **(b)** UNTESTED.

Recommendation (a): the changed entry did run on those paths. Pinned by test 16.

### D8. Bug 2 wording

**(a) Recommended.** A display-only field `Target.handler_name`, set from `r.qualname` when `_route_handler` gives
`{}`. Then `who` is:
- "the handler `{name}` (outside the project)" when `handler_name` is set (R1-10);
- "the handler {short}" when the qualname is known;
- "the handler" otherwise.

**(b)** Always "the handler", once.

Recommendation (a). Pinned by tests 16 and 17.

### D9. A removed catch-all include gives one break per claimed row (checks.py 287-290)

**(a) Recommended.** Keep that: each break is real and waivable. **(b)** Cap the breaks and add a summary break.

Recommendation (a). Listed as a limit.

### D10. An unreadable list in the static check (R1-7)

**(a) Recommended.** Add one note when all of these hold:
- `before != after`;
- `readability()` is "unreadable" on either side: not "none" (`NO_BINDING`) and not "syntax" (R2-4);
- `rel` is a URLconf the index knows: some row has `urlconf_file == rel`, or `rel` is the root URLconf's file
  (`django_root_urlconf` meta through `module_files`).

The note is `("django-urlconf-unread", "LegacyGuard: urlpatterns in {rel} is built in a way the guard cannot read, so
removed routes in it are not checked")`.

**(b)** Stay silent.

Recommendation (a). Pinned by tests 19 and 20.

### D11. The warm baseline server and DEBUG (R1-1 b; confirmed on main by the reviewer; redesigned in R3-1)

**The bug (confirmed).** On main, with `warm: true`, the baseline server imports the URLconf under the project's DEBUG.
Cold route runs import it under DEBUG off. A DEBUG-only row was therefore DIFFERENT (old 200, new 404) on every check
of a view edit.

**Constraint (R3-1).** A project URLconf body must never run twice in one process lineage. A urls.py may call
`register_converter(...)`, which Django recommends doing in urls.py; in Django 6.x a repeated name raises
`ValueError("Converter ... is already registered")` (`django/urls/converters.py` 53-55). A urls.py may also call
`admin.site.register(...)`, which raises `AlreadyRegistered` (`admin/sites.py` 132). The reviewer reproduced the
converter case in `.venv-dev`, with Django 6.1.3, for both a reload and a drop-and-reimport. The registry is process
state, so forked children inherit it.

**(a) Recommended: do not warm a DEBUG-dependent URLconf.** New `lg_worker.urlconf_reads_debug(root_real) -> bool`
(standard library only: `ast`, `os`, `sys`) runs at the start of `django_warm`, before anything imports the URLconf.
1. Find the root module from `settings.ROOT_URLCONF`. Look up its file without importing it: for each `sys.path`
   entry, try `<entry>/<a>/<b>.py` and `<entry>/<a>/<b>/__init__.py`.
   - Pass each existing candidate through `os.path.realpath` **before** the `_in_tree(path, root_real)` check (R4-3 a).
     `root_real` is a realpath, and `sys.path` entries may not be (macOS `/var` against `/private/var`). The same rule
     applies to the included URLconfs in step 4.
   - Keep the first candidate that passes.
   - A root URLconf whose file is **not found under the project** counts as True ("do not warm"), like an unreadable
     one (R4-3 a).
2. Parse the file with `ast`. If it does not parse, or cannot be read, the answer is True (do not warm; cold
   behaviour is safe).
3. The answer is True if any node is one of these:
   - `Name(id="DEBUG")` or `Attribute(attr="DEBUG")`;
   - a call to `static(...)` or `staticfiles_urlpatterns(...)` (R4-3 b), recognised by the same import tracking as the
     `debug_only` rule (D2): the name is imported from `django.conf.urls.static` or `django.contrib.staticfiles.urls`,
     or reached as an attribute of those modules.

   Both helpers test DEBUG internally, so Django's documented unconditional form `urlpatterns = [...] +
   static(settings.MEDIA_URL, ...)` counts as a mention, and warm and cold then agree on its `^media/` route.
4. Follow statically included URLconfs:
   - the string first argument of every `include(...)` call;
   - the module of every `import a.b` / `from a import b` whose name is used as an `include(...)` argument.
   Resolve each one the same way. Only project files are followed; third-party files are skipped. Each file is visited
   once, with at most 200 files and depth 30. Any project file that meets 2 or 3 makes the answer True.
5. Otherwise the answer is False.

What `django_warm` does with the answer:
- **True:** skip `django_urlconf_walk()` entirely, return `[]`, and still load the middleware.
  `ClientHandler.load_middleware()` does not import the URLconf. Each child then imports the URLconf once, cold, after
  `_django_caller` has set DEBUG off (2093-2101), exactly as a cold run does. No URLconf body ever runs twice, so
  `register_converter` and `admin.site.register` behave as they do cold.
- **False:** walk as today. That URLconf has no import-time DEBUG dependence, so warm and cold agree.

Exact cost:
- **Lost warmth.** For a project whose root URLconf, or a project URLconf it includes, mentions `DEBUG`, the baseline
  server warms neither the URLconf nor the modules it alone pulls in (views, forms). Every warm baseline child imports
  them, as a cold run does, so route runs on those projects get no warm speed-up. The common root shape (section 2)
  mentions `settings.DEBUG`, so this is the usual case for such projects. Function diffs import their own module in
  the child either way.
- **What still mismatches.** A URLconf that reaches DEBUG only indirectly is warmed and can still mismatch. Examples
  are a third-party URLconf it includes (for example `django.contrib.staticfiles.urls`, which tests `settings.DEBUG`),
  or a helper module that reads DEBUG and returns patterns. This is a limit.
- **Mentions that are not tests.** "Mentions DEBUG" is deliberately broader than a DEBUG test, so a comment-free
  `DEBUG` name in any position counts. That only costs warmth.
- **Time.** One `ast` pass over a few project files, once per baseline server.
- **`test_29_warm_baseline_server_and_29b_function_settings` is unchanged.** Its fixture URLconf does not mention DEBUG, so it stays `urlconf_imported == []` in a warm
  child.

Other options:
- **(b)** Reload the URLconf under DEBUG off (round-2 design). Rejected: it runs URLconf bodies twice (R3-1).
- **(c)** Set DEBUG off around the whole walk (round-1 design). Rejected: views would import with DEBUG off in the old
  tree only (R2-1).
- **(d)** List it only as a limit.

Recommendation (a). Pinned by tests 22, 24 and 27.

### D12. Targets for entries under a DEBUG condition (R1-1 c)

**(a) Recommended.** These rows are not targeted:
- rows claimed by an entry whose **old** entry is `debug_only` (R2-3 b, c);
- the D4 unclaimed rows, when every changed old opaque part is `debug_only` (R2-3 a).

Each goes to `skipped` with `kind: "route"` and the reason "served only when `{cond}`; route runs use Django's test
environment with DEBUG off".
- The old entry's condition decides. An entry that was unconditional and is moved under `if settings.DEBUG:` is still
  targeted, and its run shows the 404 (test 8 a).
- Static breaks are still filed.
- Other conditions are targeted as usual, for example `"debug_toolbar" in settings.INSTALLED_APPS`, an `else` branch,
  or `if not settings.DEBUG:`.
- `route_targets` (view edits) is not changed. See the limits.

**(b)** Target them. They would always be untested "answered 404 before the handler ran" and would use cap slots.

Recommendation (a). Pinned by tests 8(d) and 9.

### D13. The edit removes or renames the `urlpatterns` binding (R3-2)

When `readability(before)` is "literal" or "partial", `readability(after)` is "none" (no binding), and `rel` is a
URLconf the index knows (the D10 rule):

- **(a) Recommended.** Treat the after list as empty: `entries(after) := []` inside `changed`, `removed_routes` and
  `changed_opaque` (a keyword `missing_as_empty=True`, passed by the engine and the static check only).
  - Every visible old entry is removed. That gives one `route:django` break per claimed row, or the no-rows break, and
    removed-pair targets with D12 applied. They are capped at 6 and **ordered project-handler rows first** (row file in
    the tree, `engine._in_tree(r.file)`), then the rest, each group in claim order (R4-1). In claim order, entries come
    in list order and each entry's rows in table order. On the D16 shape, plain entry order would again spend the cap
    on site-packages admin rows. Rows over the cap go to `skipped`.
  - Every old opaque part counts as changed, so its unclaimed rows follow the pairs, under the D4 rules, within the
    cap.
  - The breaks also get one context note of a new kind (R4-4): `("django-urlconf-removed", "LegacyGuard: the edit
    removed urlpatterns from {rel}; every route it served is gone")`. It is kept apart from `django-urlconf-unread`
    (D10), because the CI and report consumers key on the kind.
- **(b)** Give only the D10 note and D5 targets.

Recommendation (a). The routes really are gone, which is the same situation as Bug 1, so this should not be silent.

Other cases:
- "none" before and after: nothing, as today.
- "none" before and "literal" after: an addition, nothing.
- A known URLconf deleted as a whole file: the engine's `after is None` guard (engine 352) still gives nothing. That is
  a limit, and it is not changed here.

Pinned by test 26.


## 5. Changes (files and functions)

### 5.1 `legacyguard/runner/django_urls.py` (ast only)

- **`Entry`:** gains `condition: str = ""` and `debug_only: bool = False`, added last. It is constructed only at 124
  and 129.
- **New `regex_display(raw)`:** a verbatim port of `lg_worker._regex_display` (R2-2). `display(entry)` uses it for
  `re_path`/`url` and the route as written for `path`.
- **`_pattern_parts(tree)`** replaces `_urlpatterns_value` (82-100). It returns `NO_BINDING` (a module sentinel: no
  module-level binding), or None (unreadable, per D1), or an ordered `list[tuple[ast.expr, str]]` of (element node,
  condition).
  - It walks `tree.body` recursively through `If`, `Try` and `getattr(ast, "TryStar", ())`; `TryStar` is 3.11+.
  - Forbidden forms are found with an `ast.walk` scan, skipping `def`s that bind `urlpatterns` locally without
    `global` (D1).
  - An opaque operand is one element, which becomes a `kind="other"` entry with `text=ast.unparse(node)`.
- **`entries(text)`:** iterates the parts. It returns None for both `NO_BINDING` and None, which keeps every current
  caller unchanged.
- **New `readability(text) -> "literal" | "partial" | "unreadable" | "none" | "syntax"`** for D10, D5 and R2-4.
  "syntax" means `ast.parse` failed. `urlconf_route_targets` returns `[]` when either side is "syntax", and
  `_django_breaks` returns `[]` with no note.
- **`_imports(tree)`:** absolute imports only (R1-9). `_include_target` (72-79) resolves a Name or Attribute through it.
- **`changed` (133-166):**
  - The exact-text step at 148 compares `(text, condition)`. When the texts are equal and only the condition differs,
    the rule in D2 / R1-3 applies (loosening is no pair).
  - The `(kind, route)` and name steps then run as today.
  - `others_old/new` (140-141) compare `(condition, text)` pairs.
  - The signature `(pairs, dynamic)` is kept, so `test_26c_pairing_by_name_and_reordering`'s `== ([], False)` stays valid.
- **`removed_routes`:** uses the D2 kept rule. New `only_when(after, entry) -> str`.
- **New `changed_opaque(before, after) -> list[Entry]`:** the old "other" entries with no equal `(condition, text)` in
  the new list (D4, R2-5).
- **New `claim_rows(entries, rows, rel, prefix, is_root)`** (D6). It is pure and imports nothing new.
- **Module docstring (1-10):** updated.

### 5.2 `legacyguard/guardlib/engine.py`

`urlconf_route_targets` (342-401):
1. Read both sides, then call `changed`.
2. Call `claim_rows` once on the old entries, replacing 366-375.
3. Plan the targets:
   - pairs: removed first, then changed; for a D13 edit (binding removed), the removed-pair rows go project-handler
     rows first, then the rest, each in claim order (R4-1);
   - then, if either side is unreadable, the D5 rows (`route_basis="file"`, `route_note=URLCONF_UNREAD_NOTE`);
   - else, if `dynamic`, the D4 unclaimed rows (`route_basis="unclaimed"`, `route_note=URLCONF_UNCLAIMED_NOTE`).
4. Leave D12 rows out and add them to `skipped`.
5. Keep the cap and the skipped list (380-387).
6. Set `handler_name=r.qualname` when `_route_handler` gives `{}`.
7. Add `URLCONF_CONDITION_NOTE` per D2.

New constants sit beside 328-329:
- `URLCONF_CONDITION_NOTE`.
- `URLCONF_UNREAD_NOTE = "the edited URLconf's urlpatterns in {rel} could not be read entry by entry, so this route was
  run only because it belongs to that URLconf"`.
- `URLCONF_UNCLAIMED_NOTE = "the edit changed a part of urlpatterns the guard cannot read ({expr}); this route was run
  because no readable entry serves it"`.
- `URLCONF_DEBUG_SKIP`.

### 5.3 `legacyguard/guardlib/checks.py`

`_django_breaks` (263-300):
- Use `claim_rows` in place of 279-286.
- Add the D2 condition texts. The key stays `route:django <METHOD> <path>`.
- Add the D10 note. The "known URLconf" test reuses `rows`, plus the root file from `django_root_urlconf`, which
  `_django_rows` (303-320) also reads.
- Add the D13 note (kind `django-urlconf-removed`) when the binding is removed from a known URLconf (R4-4).
- **Wrap the whole body** in `try/except Exception` that returns `[]` and leaves `notes` as it was (R1-6).

### 5.4 `legacyguard/runner/diff.py`

**`Target`** (39-71) gains `route_basis: str = ""` and `handler_name: str = ""`. Neither goes into a worker spec;
1739-1740 sends only `t.handler`.

**Which text goes where (R1-2):**
- `route_note` holds what the engine knows: the D2 condition note, `URLCONF_UNREAD_NOTE` and `URLCONF_UNCLAIMED_NOTE`.
  1856-1858 appends it to every result's reason, whatever the status.
- `r.reason` gets `URLCONF_BASIS_REASON` only from the D5 override inside `_route_verdict`.
- Every other branch keeps its own reason. Same-early 4xx, for example, stays "every request was answered 404 before
  the handler ran, in both versions", followed by "; " and the note.

**`URLCONF_BASIS_REASON`** = "this route was not chosen by an entry the edit changed, so equal responses do not show
the edit was checked", followed by `f" (responses before the edit: {codes})"` when there are status counts.

**`_route_verdict`** (761-810):
- Replace 768 with:
  `short = callee_names(target.callees) if target.callees else ((target.handler or {}).get("qualname") or "").rsplit(".", 1)[-1]`.
- Build `who` per D8.
- 799, 805 and 807 use `{who}`.
- 774, 783 and 788 use `short or "the handler"`.
- Pass `short` to `_deleted_verdict`; 821 and 827 then say `"the old handler" + (f" {short}" if short else "")`.
- At 806 and 809: when `target.route_basis` is set, leave the status UNTESTED and set `r.reason =
  URLCONF_BASIS_REASON...`.

### 5.5 `legacyguard/runner/lg_worker.py` and `runner/lg_server.py` (D11 only)

- **New `urlconf_reads_debug(root_real)`** (D11 (a) steps 1-5). It uses `ast`, `os` and `sys` only, so the
  standard-library rule holds, and it never imports project code. Any exception inside it counts as True.
- **`django_warm` (2053-2066):** `if urlconf_reads_debug(STATE root): names = []`, otherwise the walk as today. The
  middleware is loaded in both cases. `lg_server` (137-138) passes `STATE["root_real"]` (new optional parameter,
  default `""`, which means "walk as today").
- No `settings.DEBUG` change, no reload and no `sys.modules` surgery.

`lg_codec.py` is untouched. `django_urls.py` stays ast-only. No model calls. Hooks fail open: `urlconf_route_targets`
keeps its try at 398-399, and `_django_breaks` gets its own (5.3).

## 6. Tests

All tests go in `tests/test_django_routes.py` after `test_26c_pairing_by_name_and_reordering`, using `build`, `check`,
`_static` and `edit`, on real Django. Every test must fail on main unless it is marked as a regression test.

**Naming (R3-3).** New test functions are named `test_uc<NN>_<what>`, for example `test_uc05_rename_targets_only_that_entry`.
`NN` is the number in this list. That prefix keeps them apart from the existing `test_24_*` to `test_30_*`. Existing
tests are always named in full by function.

The generic fixture shape `ROOT_PLUS` is the existing fixture's `config/urls.py` rewritten as the common root shape:

```python
ROOT_PLUS = '''
from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path
from django.views.generic import RedirectView

from api import urls as api_urls
from shop import views

urlpatterns = [
    path("go/", RedirectView.as_view(url="/hello/"), name="go"),          # handler outside the project, first in table order
    path("items/<int:pk>/", views.ItemView.as_view(), name="item"),
    path("hello/", views.hello, name="hello"),
    path("submit/", views.submit, name="submit"),
]

if settings.DEBUG:
    urlpatterns += static("/media/", document_root="/nonexistent")       # opaque, DEBUG-only, handler outside the project
    urlpatterns += [path("debug-hello/", views.hello, name="debug-hello")]

urlpatterns += [path("", include(api_urls))]                              # catch-all include of a module object, last
'''
```

The fixture's settings have `DEBUG = True`, so the index has the `/media/` and `/debug-hello/` rows (section 2).
RedirectView gives 5 rows, first in table order. Main's fallback therefore picks them plus `GET /items/...`, which
reproduces the D16 symptom.

1. **`entries(ROOT_PLUS)`.**
   - The visible routes in order are `go/, items/<int:pk>/, hello/, submit/, debug-hello/, ""`.
   - `debug-hello/` has `condition == "settings.DEBUG"` and `debug_only is True`.
   - The `static(` part is `debug_only`. So is the `static(...)` operand in Django's unconditional documented form
     `urlpatterns = [path("a/", views.hello)] + static(settings.MEDIA_URL, document_root="/x")` (R3 optional).
   - In variants under `if not settings.DEBUG:`, under the `else:` of
     `if settings.DEBUG:`, and under `if settings.DEBUG or X:`, the entries have `debug_only is False` (R2-3 c).
   - There is exactly one "other" entry, starting `static(`.
   - The include has `include_target == "api.urls"`.
   - A variant with `from . import api_urls` keeps `include_target == "api_urls"`, unresolved (R1-9).
   - Main: None.
2. **`changed`, rename.** `changed(ROOT_PLUS, hello/→greet/)` returns `([(hello, greet)], False)`. Main:
   `([], True)`.
3. **`removed_routes`.** `removed_routes(ROOT_PLUS, without hello/)` returns `[hello]`. Main: None.
4. **(D1) One assertion per form.**
   - Readable: `= [..] + static(..)`, `= [x] + urlpatterns`, `.append`, `.extend`, `.insert(0, ..)`, a
     `try/except ImportError` block (condition `try`), an `else:` branch (`not (...)`), and a helper `def` that binds
     its own local `urlpatterns`.
   - `readability() == "unreadable"`: a comprehension, `= build()`, a loop that appends, a plain assignment under
     `if`, an append in a `def` without a local binding, `urlpatterns[0] =`, `del urlpatterns[0]`, and a `match`
     block.
   - `"none"`: a module that only mentions the word `urlpatterns`, and a module whose only binding of `urlpatterns` is
     in a class body.
   - `"syntax"`: `ROOT_PLUS` with an unclosed bracket (R2-4). `urlconf_route_targets(ROOT_PLUS, broken) == []`.
   - Main: None for all of them, so the readable assertions fail.
5. **(Bug 1 targeting)** Build `ROOT_PLUS`, rename `hello/` to `greet/`. Targets are `["GET /hello/"]`. Main: 6
   targets starting `GET /go/`.
6. **(D3, D9)** The same edit. `_static` items are `["route:django GET /hello/"]`, and no text says "may still be
   served". Main: `[]`.
7. **End to end.** `check` on the same edit gives `GET /hello/` DIFFERENT, with 404 after, and no `GET /go/` target.
   Main: no `/hello/` target, and DONE `/go/` results.
8. **(D2, D12)**
   - (a) Moving `path("hello/", ...)` into the `if settings.DEBUG:` addition gives break `route:django GET /hello/`
     whose text contains "only when `settings.DEBUG`". `GET /hello/` is a target, and its result is DIFFERENT (404
     after, because route runs have DEBUG off), with `URLCONF_CONDITION_NOTE` in its reason.
   - (b) Removing the `debug-hello/` addition gives a break containing "served only when `settings.DEBUG`".
   - (c) (R1-3) Moving `debug-hello/` out of the `if` gives `changed(...) == ([], False)`, no target and no break.
   - (d) (D12) Changing the `debug-hello/` entry's name gives no target. `skipped` holds `GET /debug-hello/` with
     "served only when `settings.DEBUG`".
   - Main: (a), (b) and (d) fail (no break; the fallback targets). (c) gives 6 fallback targets, so it fails too.
9. **(D4 with D12: a DEBUG-only opaque part)** Edit `static("/media/", ...)` to `static("/files/", ...)`.
   - `django_urls.changed_opaque(ROOT_PLUS, edited)` gives one entry whose text is
     `static('/media/', document_root='/nonexistent')`. These are the old text and the single quotes `ast.unparse`
     prints (R2-5).
   - `urlconf_route_targets` gives no target.
   - `skipped` names every `/media/...` row with "served only when `settings.DEBUG`".
   - No `/go/` row is targeted.
   - Main: 6 targets including `/go/`.
10. **(D4, served and equal: the DONE override, R1-2)**
    - Fixture: `ROOT_PLUS` plus an unconditional `urlpatterns += helper_patterns()`.
    - `shop/extra.py` has `def helper_patterns(prefix="extra/"): return [path(prefix, views.hello)]`.
    - Edit the call text to `helper_patterns("extra/")`.
    - The target `GET /extra/` has `route_basis == "unclaimed"`.
    - Its result is UNTESTED. Its reason starts with `URLCONF_BASIS_REASON`'s first clause and contains
      `URLCONF_UNCLAIMED_NOTE.format(expr="helper_patterns()")`.
    - Adding a second, new `+= helper_patterns("more/")` alone gives no target (an addition).
    - Main: 6 fallback targets. If `/extra/` were among them it would be DONE.
11. **(D5)**
    - Fixture: `urlpatterns = [p for p in BASE]`, where `BASE` is a literal list of the fixture's entries with `go/`
      first.
    - One edit: append `path("other/", views.submit)` to `BASE`.
    - Every target with a project handler comes before any target whose row file starts with "/".
    - No result is DONE. Every no-difference result is UNTESTED with `URLCONF_BASIS_REASON`, and its reason contains
      "could not be read entry by entry".
    - Main: `/go/` comes first and is DONE.
12. **(D6, catch-all include)**
    - Removing `urlpatterns += [path("", include(api_urls))]` gives targets `["GET /things/<uuid:tid>/"]` and breaks
      `["route:django GET /things/<uuid:tid>/"]`. There is nothing for `/hello/` or `/go/`.
    - Second fixture: one literal list with `path("", include("api.urls"))` and `path("shop/", include("shop.urls"))`.
      Removing the empty-route entry claims no `/shop/...` row.
    - Main: the first case gives no break; the second claims the shop rows through `startswith("/")`.
13. **(D6, non-root URLconf, R1-5)**
    - Fixture: a root of includes only, `path("", include("shop.urls"))` and `path("api/", include("api.urls"))`.
      `shop/urls.py` has its view entries plus `path("", include("extra.urls"))`, where `extra/urls.py` has one entry.
      `shop/urls.py` is non-root with prefix "", so its row set is its own rows plus the `extra/urls.py` rows matched
      by file, and step 4 is off.
    - Removing the `include("extra.urls")` entry from `shop/urls.py` targets and breaks exactly the `extra/urls.py`
      rows, never `/api/...`.
    - Main: the include's start is `"/"`, so `startswith("/")` also claims the `/api/` rows (engine 369-371, checks
      281-284), and the exact-list assertion fails.
14. **(D6, list include)**
    - Fixture: `path("lib/", (lib_patterns, "lib", "lib"))`, where `lib_patterns` is a literal list in a project
      module.
    - Removing it gives one break per row, `route:django GET /lib/...`, with no `DJANGO_NO_ROWS` caveat, and targets
      exactly those rows.
    - Main: one caveat break, `GET /lib/`, and no target.
15. **(D6 step 1, R1-4)**
    - Fixture: root `path("x/", views.hello)` plus `path("lib/", (lib_patterns, ...))`, where `lib_patterns` also has
      `path("x/", views.submit)`.
    - Renaming the root `x/` to `y/` targets and breaks only `GET /x/`, never `/lib/x/`.
    - Main: `own_pattern == "x/"` also claims the `/lib/x/` rows.
16. **(Bug 2, D7, D8, R1-10)** Edit `name="go"` to `name="goto"`.
    - First assert that the row's file starts with "/".
    - `GET /go/` is DONE. Its reason starts "entry unknown: the handler `RedirectView.get` (outside the project) could
      not be traced", and "the handler the handler" is not in it.
    - Main: the doubled text.
17. **(Bug 2, every branch)** Unit tests of `_route_verdict` and `_deleted_verdict`.
    - Targets: `kind="route"`, `callees=[]`, `handler={}`, with and without `handler_name`.
    - Handcrafted `facts` for 799, 805, 807, 821 and 827 (the last two with `old_handler` set).
    - No reason contains "the handler the handler", "the old handler the handler" or "not traced) could not be
      traced".
    - Main fails at 799, 805 and 807, and also at 821 and 827. Production never builds those last two targets:
      engine 478-479 always sets `callees=[old.qualname]`, so Bug 2 is reachable only through `urlconf_route_targets`.
18. **(Rewrite of `test_26_added_pattern_and_dynamic_urlpatterns`, 977-985)**
    - `URLS + 'urlpatterns += [path("more/", views.hello)]'` now gives `urlconf_route_targets == []` and no break.
    - The "non-literal" half moves to test 11's shape.
    - Main: the new assertion fails.
19. **(D10)** `_static(..., notes)` on test 11's edit gives exactly one `django-urlconf-unread` note and breaks `[]`.
    Main: no note.
20. **(D10 negative, R1-7, R2-4)** None of these gives the note:
    - a project module that is not a URLconf (no route row, not the root), whose text says `urlpatterns` and reads
      `extra = build(urlpatterns_from_elsewhere)`;
    - a test file that mentions `urlpatterns` in a string;
    - the root URLconf edited into text that does not parse. That case also gives breaks `[]`.
21. **(Interaction, R1-8)** Call `index_routes._urlconf_paths(conn, str(cfg.root), "hello")` directly on the
    `ROOT_PLUS` index. It returns `["/hello/", "/debug-hello/"]` (file order, as the loop at 270-272 appends). Main:
    `[]`.
22. **(D11, warm DEBUG-only route; confirmed on main by the reviewer)**
    - Config `behavioral_diff.warm: true`, `ROOT_PLUS`, edit the body of `views.hello`.
    - Run `check` three times. The baseline server is warm from the first check.
    - `GET /debug-hello/` is not DIFFERENT on any check. It is UNTESTED, "answered 404 before the handler ran".
    - `GET /hello/` is DIFFERENT on every check.
    - Main: `GET /debug-hello/` is DIFFERENT on every check (old 200 "hello world", new 404), as the reviewer measured.
23. **(Fail-open, R1-6)** Monkeypatch `django_urls.claim_rows` to raise. Then `_static(...)` returns `[]` with no
    exception, and `urlconf_route_targets(...)` returns `[]`. Main: `claim_rows` does not exist, so the monkeypatch
    fails.
24. **(D11 must not touch views, R2-1; a regression test on main)**
    - Fixture: `shop/flags.py` with `from django.conf import settings`, `FLAG = settings.DEBUG` at module level, and
      `def flag(): return FLAG`. `shop/views.py` imports `shop.flags`.
    - Config `warm: true`. Edit the body of `flag` to `value = FLAG` then `return value`.
    - Run `check` three times, once with the fixture's `URLS` (no DEBUG mention, so it is warmed) and once with
      `ROOT_PLUS` (not warmed). `flag`'s function result is DONE on every check, never DIFFERENT.
    - It passes on main. It fails against the rejected designs (b) and (c), which is why it guards D11 (a).
25. **(Regex entry, R2-2)**
    - Fixture: `ROOT_PLUS` plus `re_path(r"^page/(\d+)/$", views.legacy)` (the fixture view takes one positional argument) and `re_path(r"^about/?$", views.hello)`.
    - Renaming the first pattern to `r"^p/(\d+)/$"` targets exactly `GET /re:^page/(\d+)/$`: the row path the worker
      gives, asserted from `rows(cfg)` first. It breaks with `route:django GET <that path>`, with no `DJANGO_NO_ROWS`
      caveat.
    - The same holds for `^about/?$`.
    - A unit assertion: `django_urls.regex_display(x) == lg_worker._regex_display(x)` for `^page/(\d+)/$`,
      `^about/?$`, `^legacy/(?P<year>[0-9]{4})/$`, `^(?:x)/$` and `^a\.b/$`.
    - On main, with a single literal list, this passes through `own_pattern`. It is a regression test against the D6
      step-1 path check.
26. **(D13: the binding removed, R3-2)** On `ROOT_PLUS`, an edit that renames `urlpatterns` to `patterns` everywhere in
    the file:
    - `urlconf_route_targets` gives exactly these targets, in this order (R4-1, project-first):
      `GET /items/<int:pk>/`, `POST /items/<int:pk>/`, `GET /hello/`, `POST /submit/`, `GET /things/<uuid:tid>/`
      (the project row claimed by the removed `""` include), then `GET /go/` (the first `/go/` row in table order).
      Assert each row list from `rows(cfg, "baseline_routes")` first, so the methods match the index.
    - `skipped` holds the other four `/go/` rows with the over-cap reason, and the `/debug-hello/` and `/media/...`
      rows with "served only when `settings.DEBUG`" (D12).
    - `_static(..., notes)` gives a break for every non-DEBUG row: `route:django <METHOD> <path>` for `/go/`,
      `/items/<int:pk>/`, `/hello/`, `/submit/`, `/things/<uuid:tid>/`, plus `/debug-hello/` with its condition text.
      It also gives exactly one note, of kind `django-urlconf-removed`, whose text contains "removed urlpatterns from
      config/urls.py". There is no `django-urlconf-unread` note.
    - The same edit on a non-URLconf module (`shop/helpers.py` defining `urlpatterns = []` with no route rows) gives
      nothing.
    - Main: no break, no note, and the dynamic fallback targets.
27. **(D11 never runs a URLconf twice, R3-1)**
    - Fixture: `config/urls.py` defines `class YearConverter` (`regex = "[0-9]{4}"`, `to_python=int`, `to_url=str`),
      calls `register_converter(YearConverter, "yyyy")`, and has `path("year/<yyyy:y>/", views.year_view)`.
      `if settings.DEBUG:` adds `path("debug-year/<yyyy:y>/", views.year_view)`. `shop/views.py` gains
      `def year_view(request, y): return HttpResponse(str(y))`.
    - Unit assertions on `lg_worker.urlconf_reads_debug(root)`:
      - True for this fixture and for `ROOT_PLUS`; False for the fixture's `URLS`;
      - True for a root of includes whose included project `shop/urls.py` mentions `settings.DEBUG`;
      - True when the root file does not parse;
      - True for an unconditional `urlpatterns = [path("a/", views.hello)] + static(settings.MEDIA_URL,
        document_root="/x")` with no `DEBUG` name (R4-3 b);
      - True when `ROOT_URLCONF` names a module with no file under the project (R4-3 a);
      - True when the project is reached through a symlinked `sys.path` entry (a `tmp_path` symlink to the project
        folder put first on `sys.path`) and the root mentions DEBUG, so the realpath rule is applied (R4-3 a).
    - Config `warm: true`. Edit the body of `year_view` to return `str(y + 0)`. Run `check` three times, then once more
      with `warm: false`.
    - For every route target, on every check:
      - the status and reason equal the cold run's;
      - no reason contains "already registered", "could not be set up" or "ImportError";
      - `GET /debug-year/<yyyy:y>/` is never DIFFERENT.
    - The baseline server's ping has `"config.urls" not in ping["warm"]` and `ping["django_env"] is False` (R4-2).
      `django_env` is the bool from `lg_server._django_env` (67-74); the warmed module names are in `ping["warm"]`.
    - Main: with `warm: true`, `GET /debug-year/...` is DIFFERENT (warm old 200, cold new 404), while it is untested
      cold, so the equality assertion fails. The round-2 reload design fails the "already registered" assertion.
28. **Regression.** These pass unchanged:
    - in `tests/test_django_routes.py`: `test_24_moved_path_is_different_and_breaks_per_method`,
      `test_25_view_swaps_and_name_change`, `test_26b_include_changes_target_the_rows_under_it`,
      `test_26b_root_urlconf_of_includes_only`, `test_26c_pairing_by_name_and_reordering` (including
      `changed(URLS, swapped) == ([], False)`),
      `test_28_deleted_view_still_in_urls_is_broken_and_deleted_with_entry_is_different` and
      `test_29_warm_baseline_server_and_29b_function_settings` (`urlconf_imported == []` in a warm child, `debug_flag`
      True);
    - `tests/test_route_gates.py` 609 (`"no request reached the handler h"`) and 635 (`"entry unknown: the handler h
      could not be traced"`);
    - `tests/test_route_rename.py`.

Run each file alone, never in parallel:
- `.venv-dev/bin/python -m pytest -q tests/test_django_routes.py`
- then `tests/test_route_gates.py`
- then `tests/test_route_rename.py`
- then the rest of the suite, one file at a time.

## 7. Acceptance criteria

1. On `ROOT_PLUS`, renaming or removing an entry targets exactly that entry's routes and gives exactly their
   `route:django` breaks (tests 5-7).
2. No route with `route_basis` "unclaimed" or "file" is ever DONE, and a difference is still DIFFERENT (tests 9-11).
3. Claiming follows D6: the empty-route include, the non-root URLconf, the list include and the step-1 path check
   (tests 12-15). Regex entries are claimed as before (test 25).
4. Bug 2:
   - No reason contains "the handler the handler", "the old handler the handler" or "not traced) could not be traced"
     (tests 16 and 17).
   - `grep -n 'handler {name}' legacyguard/runner/diff.py` is empty.
   - `test_route_gates.py` 609 and 635 are unchanged.
5. Literal-list behaviour is unchanged: every function listed in test 28 passes, and
   `test_26_added_pattern_and_dynamic_urlpatterns` passes as rewritten (test 18).
6. Fail-open:
   - `django_urls.py` imports only `ast`, `re` and `dataclasses`.
   - `lg_codec.py` is unchanged.
   - `lg_worker.py` and `lg_server.py` change only per 5.5 (`ast`, `os`, `sys`).
   - An exception in `claim_rows` gives `[]` from both the static check and the engine (test 23).
7. DEBUG-only rows are never targeted from a URLconf edit (tests 8 d, 9 and 26). That covers rows of a `debug_only`
   old entry, and the unclaimed rows of a `debug_only` opaque part, `static()` included.
8. Warm and cold runs agree on DEBUG-dependent URLconfs (tests 22 and 27). No project URLconf body runs twice in one
   process (test 27). Views keep the project's import-time DEBUG (test 24).
9. Removing the `urlpatterns` binding from a known URLconf gives breaks, a note and targets (test 26).
10. Optional: rerun the D16 driver on the same real project, kept out of tests and code. Expect one `GET /search/`
    target and one break for the rename, and one break for the sitemap removal. Record the result in the D16
    write-up.

## 8. Limits (state these in CLAUDE.md after the build; this plan does not touch it)

- **DEBUG-only routes are never served in route runs.** Route runs set DEBUG off before the URLconf is imported, so
  rows under `if settings.DEBUG:` (and `static()` rows) answer 404 in both trees. Their entries are checked by the
  static break only (D12). Function diffs keep the project's DEBUG.
- **Other conditions are not evaluated.** They count as present for pairing and claiming, and rows exist only if the
  condition held when the index was built.
- **D11 (no warmth for DEBUG-dependent URLconfs).**
  - A project whose root URLconf, or a project URLconf it includes, mentions `DEBUG` gets no URLconf or view warmth in
    the baseline server; children import them cold.
  - A URLconf that reaches DEBUG only through a third-party URLconf (for example `django.contrib.staticfiles.urls`) or
    through a helper module is still warmed and can still mismatch.
  - URLconfs found only by non-literal includes are not followed.
- **View edits (`route_targets`) still target DEBUG-only rows.** After D11 those rows are untested "404 before the
  handler ran" and use `MAX_ROUTES_PER_HANDLER` slots. Rows carry no condition, so skipping them there would need an
  index column (R2 optional; not done).
- **Deleting a known URLconf file** as a whole still gives no URLconf targets and no break (engine's `after is None`
  guard; D13 covers only a removed binding).
- **Syntax errors.** An edit that leaves the URLconf unparsable gives no URLconf targets, no break and no note (R2-4).
- **A false removal break** comes from an entry moved into an opaque helper in the same edit (D3). It is waivable.
- **Unclaimed rows.** An empty-route include with more than one candidate, or in a non-root URLconf with an empty
  prefix, leaves rows unclaimed. They run only as basis "unclaimed" or "file", which never passes.
- **Relative imports** in include aliases are not resolved, so those includes fall back to the prefix rules (R1-9).
- **A removed catch-all include** can give hundreds of breaks (D9).
- **`entry_pattern`** (D6 b) is not built.
- **`.insert(i, ...)`** at a non-zero or non-constant index is read as an append. Order is not used.
- **The cap text** still says "routes of edited handlers" for a urls.py edit (`report.py` 138, a known 7.5 limit).
- **Database-backed projects** stay mostly untested (7.5 D2). The static break is what this fix restores.

## 9. Open questions and gaps

- Mutations inside `with` blocks or loops in real projects were not surveyed. D1 treats them as unreadable.
- `urlconf_reads_debug` resolves module files from `sys.path` by name. Namespace packages without `__init__.py` are
  covered by the `<a>/<b>.py` form. Path-hook importers (zip apps, editable installs with custom finders) are not
  resolved, so such a URLconf is treated as not mentioning DEBUG and is warmed as today.
- Django 4.2 was not exercised. The parser is ast-only and version-independent.
