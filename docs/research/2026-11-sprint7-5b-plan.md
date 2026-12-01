# Sprint 7.5b build spec: Django REST framework in route diffing

Researcher agent, 2026-11-30. Code read on main (Sprint 7.5, the two fixes after 7.5, and 7.7 landed). This plan
contains no product code. Nothing was installed, downloaded or cloned. DRF is **not installed** on this machine, so
every DRF statement below comes from reading DRF's source at tag **3.18.3** on GitHub. Behaviour that follows from
that source but has not been run is marked *inference*. Real Django behaviour is cited from the installed Django
6.1.3 (`.venv-dev`). **Reviewer rounds 1-3: REVISE; all folded in below (§0). The body has been rewritten
to agree with §0, and where a later round corrects an earlier one, the later round wins.**

Sources:
- CLAUDE.md "Sprint 7.5", "Fix after 7.5 (URLconf reading)", "Sprint 7.2a";
- `docs/research/2026-11-sprint7-5-plan.md` (D2, D5, D10, test 7d, §10);
- `docs/validation/2026-11-d16-bakerydemo.md` (the note "15 DRF ViewSet routes are not diffed yet");
- the code, cited as file:function (line numbers are main today);
- DRF 3.18.3 source and release notes, PyPI metadata, and the D16 project's own `api.py` files (read only, §2).

Fixtures in this plan are generic: a project `config/`, an app `shop/` with `Item`, `Tag`, `ItemSerializer`,
`ItemViewSet`, `PingView`, `echo` and an `api/` router module. No held-out project from
`docs/validation/holdout-set.md` or `holdout-set-2.md` is used or named, and no code or test may name the D16 project
or its framework.

## User decisions (coordinator fills this in)

- 2026-11-30, asked after reviewer PASS (round 4): **D1-D14 and D9b accepted as recommended (a)**, including D1:
  install `djangorestframework==3.18.3` from PyPI into `.venv-dev` and `/private/tmp/claude-501/venv310` and pin it in
  `requirements-dev.txt`. D14: the user picks the real DRF project and says whether cloning is allowed after the build.
- Reviewer round-4 notes for the build: cite `throttling.py` (`SimpleRateThrottle.__init__` reads a class-level `rate`
  before `get_rate()`) instead of "inference"; footnote that `ScopedRateThrottle` calls `get_rate()` per request, so a
  class `rate` is ignored there.

## 0. Reviewer corrections

### Round 1 (REVISE), each folded into the body

- **R1-1 Empty `include_route` was ambiguous.**
  - Problem: `path("", include(router.urls))` has route "", the same value as "no list include", so step 1b never
    claimed its rows.
  - Fix: the column is now `list_include`, JSON. It is `{}` when a row is under no list include, and `{"route": raw,
    "ordinal": n}` when it is (n = the position of that list include among the list includes the walk met in that
    URLconf file).
  - `claim_rows` gains **step 0**, before steps 1 and 3, for own rows with a non-empty `list_include`. Those rows are
    claimed only by the matching include entry, so a plain `path("items/", x)` in the same file cannot take router rows.
  - Where: §4.1 Columns, §4.5.4. Tests: T17 (empty route), T17b (`"api/"`).
- **R1-2 Nested `Meta` and constant-driven attributes.**
  - A class's attribute statements now include the non-def statements of its nested classes, at any depth (methods
    excluded). An `S.Meta` edit counts toward the outermost class `S`.
  - A class-level statement that reads a module constant the edit changed (`diff._changed_constants`, identifier walk)
    counts as changed.
  - Where: §4.2.4. Test: T10 (`Meta.fields`; `permission_classes = DEFAULT_PERMS`).
- **R1-3 Merging method and class-attribute targets.**
  - When a class-attribute target names a route that is already targeted, the merged target takes
    `route_basis="class attribute"`, the attribute hash is added to its `code_hash`, and its notes are joined. It can
    then never read verified.
  - `file`, `handler`, `code_hash` and `route_note` are defined. `_basis_verdict` picks its text by basis value.
  - Over-cap class-attribute routes go into `skipped` with `kind: "route"`. (The "routes past `MAX_FUNCTIONS` are
    named in `skipped`" part is superseded by R2-2.)
  - Where: §4.2.4, §4.2.6. Test: T10c (an attribute plus a method edit, never verified; R2-4 moved it to
    `PingView`).
- **R1-4 Bodies.**
  - Correction: a bodyless POST gives `request.data == {}`, not 415. `Request._load_stream` sets `_stream = None` when
    `CONTENT_LENGTH` is 0, and `_parse` returns `{}` before choosing a parser. 415 needs a non-empty body with no
    matching parser.
  - Field validators run inside `to_internal_value`'s field loop. Only serializer-level validators run afterwards.
  - The generated `json={}` request adds nothing over the bodyless POST that `django_generated` already sends, so it
    is **dropped** (D8).
  - T9 and T12 now use test literals: `{"name": "x"}` (reaches `validate_name`, 400 on a missing field, no query), a
    full body (reaches `save()`, a database block), and a `unique=True` body (the validator queries).
  - Where: §4.3, §10.
- **R1-5 `refs` details.**
  - `refs` recurses through `OperandHolder` (`op1_class`, `op2_class`) and `SingleOperandHolder` (`op1_class`), now
    cited from permissions.py.
  - It follows `ListSerializer.child` for `many=True` fields.
  - Where: §4.1 `refs`. Test: T9 (`TagSerializer(many=True)`, `(A & B) | ~C`).
- **R1-6 Registration claims.**
  - Rows are claimed only within the router's reach: URLconfs that use `<router>.urls`, found by ast, or the rows'
    `list_include` file.
  - An ambiguous claim gives targets plus a note, never a break.
  - The empty-prefix rule is now explicit.
  - Where: §4.5.3. Test: T16 (two routers with the same prefix; an empty prefix).
- **R1-7 Routers imported from another module.**
  - `router.register(...)` on an imported name is read; the router's identity is the resolved dotted name.
  - A name that cannot be resolved gives the `drf-router-unread` note.
  - Where: §4.5.1. Test: T16 (an imported router).
- **R1-8 Two list includes with the same route.**
  - Matching uses the ordinal, but only when the list is "literal" and the number of non-string `include()` entries
    equals the runtime count.
  - Otherwise matching is by route alone, and only when exactly one entry has that route. Anything else gives no
    break and a `django-urlconf-ambiguous` note.
  - Where: §4.5.4. Test: T17c.
- **R1-9 Throttle timer order, settled from the code.**
  - `lg_worker.prepare` (3166-3190) calls `install_determinism()` (3179) before `setup_django` (3190).
  - The warm server calls the same `prepare` (lg_server.py 138).
  - So `SimpleRateThrottle.timer = time.time` binds to the frozen clock in both. The patch stays only as a defence.
  - LocMem clearing is **dropped** from the recommendation: it is not needed for determinism (OLD-A, OLD-B and NEW are
    separate processes sending the same sequence), and it would let a throttle edit read verified on an always-empty
    history. It remains option (c) with that trade-off stated.
  - Where: D9, §4.6. Test: T15 is split into T15a and T15b.
- **R1-10 `@api_view` rows.** `view_class` is the function's qualname, `view_file` its file, and `view_mro` is `[]`.
  `WrappedAPIView` never appears. Where: §4.1 step 3. Test: T5 (two `@api_view` functions in one file).
- **Optional items taken:**
  - `routed()` treats OPTIONS on a ViewSet as routed (it is served as metadata);
  - §2 wording: `trailing_slash` works by truthiness, `url_path` goes through `escape_curly_brackets`, the `_fetch_all`
    patch raises `RuntimeError`, and both `as_view`s set `view.login_required = False`;
  - the §4.5 "Unreadable" sentence is rewritten;
  - removing a `@x.mapping.post` is left to the behavioural run and listed as a limit (D12).

### Round 2 (REVISE), each folded into the body

- **R2-1 A merged target could pass on the deleted-handler path.**
  - Problem: `diff._route_verdict` sends deleted-handler targets to `_deleted_verdict` (diff.py 811-812) before it
    reads `route_basis`, and `_deleted_verdict` sets `r.status = DONE` (diff.py 872) without looking at the basis.
  - Fix: `_deleted_verdict` now returns `_basis_verdict(r, target.route_basis)` in place of DONE whenever
    `target.route_basis` is set. Its two earlier untested returns stay as they are, because they are more specific.
    The merge still covers `removed_route_targets` targets.
  - Where: §4.2.6, §4.2.7, §6. Test: T10h (a deleted `list` override plus an attribute change, never verified).
- **R2-2 Routes past `MAX_FUNCTIONS` are not dropped silently; the R1-3 premise was wrong.**
  - `diff.run` already records each one as UNTESTED "more than 12 functions changed at once" (diff.py 1845-1846).
  - `targets_for` keeps every non-caller in `ordered` (engine.py 627) and removes any `extra` entry whose (file,
    qualname) is still kept (629-630).
  - So the "named in `skipped`" sentence is dropped and §3 is corrected. The per-class limit of 4 still goes to
    `skipped`, because those routes are never handed to the run.
  - Where: §3, §4.2.6, §6.
- **R2-3 Step 0 must fall through, and `list_include` must reset.**
  - (a) Step 0 claims only the rows it can match. Unmatched rows go on to steps 1-4 exactly as today, so a runtime
    list include that the ast does not see as `include()` (`path("admin/", admin.site.urls)`, `path(x, (patterns,
    app, ns))`) keeps today's step-3 claim.
  - Step-0 candidates also count those shapes: entries whose view is a tuple or list literal, or a dotted name ending
    in `.urls`. This makes the ordinal counts agree in typical root URLconfs.
  - (b) `walk` resets `list_include` to `{}` when it enters an include whose `urlconf_module` has a `__file__`. Rows
    of a module included inside a list include therefore never carry the outer file's list include.
  - The ambiguity note is given only when two or more candidates share the route.
  - Where: §4.1 Columns, §4.5.4. Tests: T17d (a tuple-form entry next to `path("", include(router.urls))`), T17e (a
    module include nested in a list include).
- **R2-4 The tests now reach the rules they name.**
  - The §7 fixture is rewritten:
    - the permission composition allows anonymous requests (`IsA` and `IsB` return True, `IsC` returns False);
    - `Item.tags = ManyToManyField(Tag)`;
    - `TagViewSet` is defined and registered;
    - `GuardedView` uses a project permission `PingPermission` with a `message` (R3 wording fix: not `PingView`);
    - the second registration in T16 has its own basename.
  - T10 cases use routes that run fully, without the database (`PingView.get`, the `stats` action), with attribute
    changes that leave responses equal. The mixed T10c is `PingView.permission_classes` plus `PingView.get`.
  - T12 uses `TagViewSet`, and T13 edits `PingPermission.message`.
  - Where: §7.
- **Optional items taken:**
  - **Class docstring:** it is excluded from the attribute text unless the file matches `diff.DOC_READERS` (the
    `same_code` rule). This keeps CLAUDE.md's "docstring-only edits produce no result". DRF reads `__doc__` only for
    OPTIONS metadata and browsable-API descriptions, which route runs never request: OPTIONS rows are skipped, and no
    `Accept: text/html` header is sent.
  - **Two routers in one URLconf:** routers included at "v1/" and "v2/" in the same URLconf give the ambiguity note.
    This is listed in §9.

### Round 3 (REVISE, one blocking item), folded into the body

- **R3-1 (blocking) A permission's `message` never reaches an anonymous 403 under DRF's default authentication.**
  - DRF 3.18.3 `APIView.permission_denied` raises `NotAuthenticated` when `request.authenticators` is non-empty and
    no authenticator succeeded. That check comes before `PermissionDenied(detail=message)`.
  - With the defaults (session, basic), every anonymous denial is the 403 "Authentication credentials were not
    provided.", whatever `message` says.
  - Fix: the fixture's `GuardedView` sets `authentication_classes = []`, so the denial raises
    `PermissionDenied(detail=PingPermission.message)`, and T13's message edit is different on the 403 bodies.
  - T13 gains a second case: with default authenticators (`GuardedDefaultView`), the same message edit reads
    untested "every request was answered 403 before the handler ran".
  - §4.4 and §9 now say that, with default authenticators, anonymous denials carry DRF's `NotAuthenticated` text, so
    edits to a permission's `message` or `code` read untested; a permission edit shows only when `has_permission`
    flips.
- **Optional items taken:**
  - **Step-0 candidates:** a plain entry counts only when its view is a tuple or list literal whose **first element
    is not a string constant** (a pattern list), or a dotted name ending in `.urls`.
    - `path("x/", ("shop.urls_mod", "app", "ns"))` is a module include at run time and is not counted.
    - `include(name)`, where `name` is bound by a plain `import a.b as name` (an `ast.Import`), is a module include
      and is not counted.
    - A `from a import b` name stays a candidate, because it may be a module or a list. A wrong count only disables
      the ordinal; it never claims wrongly.
    - T17d now uses both tuple shapes.
  - **§9 limits:**
    - editing `REST_FRAMEWORK` in settings (`DEFAULT_PERMISSION_CLASSES`, `DEFAULT_THROTTLE_RATES`, `PAGE_SIZE`, ...)
      changes every DRF route but gives no route target;
    - constants imported from another module (a `constants.py`) are not followed by the class-attribute rule.
  - **T15a:** the throttle is on its own view, `ThrottledView` at `/api/throttled/`, with `throttle_classes =
    [TwoPerMinute]` where `TwoPerMinute(AnonRateThrottle)` sets `rate = "2/min"` (`SimpleRateThrottle` reads a class
    `rate` before falling back to `DEFAULT_THROTTLE_RATES`, *inference* from DRF's `__init__`). The routes of
    T10b/c/h on `/api/ping/` are never throttled.
  - **§0 wording:** R2-4 now says `GuardedView` uses `PingPermission`.

## 1. Summary

Today `lg_worker.django_routes` (lg_worker.py 2100-2191) drops every callback that has an `actions` attribute and no
`view_class`, and counts it for the index note.

DRF's `ViewSetMixin.as_view` never calls Django's `View.as_view`, so it never sets `view_class`. It sets `view.cls`,
`view.initkwargs` and `view.actions` instead, and returns `csrf_exempt(view)`. Django's `csrf_exempt` uses
`functools.wraps`, so those attributes are copied onto the wrapper.

`APIView.as_view` *does* call `super().as_view()`, so `APIView` subclasses and DRF generic views already get CBV rows
today. Two gaps remain there:
- the handler is DRF's own `get`, which calls `self.list` or `self.create` and lives outside the project;
- `@api_view` functions get the `WrappedAPIView` closure in DRF's `decorators.py` as their handler, so an edit to the
  user's function targets no route.

7.5b does four things:
1. **Index ViewSets:** one row per (pattern, method) from `actions`. The handler is the class that defines the action
   method. Format-suffix copies are skipped. Each row gets a JSON column `drf` (action, `detail`, `basename`, and the
   project classes the view refers to), plus a JSON column `list_include`.
2. **Target precisely:**
   - an edited action targets its own rows;
   - DRF's hooks are narrowed by a table taken from DRF's mixins;
   - edits to serializer and permission classes reach the views that name them;
   - **class-attribute edits** (nested `Meta` included) reach their routes and can never read "verified". Today they
     target nothing, because `diff.changed_targets` skips class symbols, and most DRF configuration is class
     attributes.
3. **Send sensible requests:**
   - JSON from `format="json"` in tests;
   - no `Accept` header, so DRF picks the first renderer, JSON by default;
   - the bodyless POST that `django_generated` already sends reaches DRF as `request.data == {}`.
4. **Add a static check** of `router.register(...)` and `@action(...)` edits. Under the D2 database block, a removed
   router prefix or `@action` path would otherwise read "untested" and not "different": the old tree is blocked and the
   new one answers 404.

**Expected value, stated plainly:**
- On a DRF project backed by a database, most route results will still be untested. Typical reasons are "needs a
  database" and "every request was answered 403 before the handler ran".
- What can be compared: validation errors for POST bodies that fail before `save()`, permission and authentication
  denials, `APIView` and `@api_view` views and `@action`s that do not query, and 405/404 routing.
- On the D16 project, 7.5b would turn the 15-row note into 15 indexed rows. It would check **no** edit there (§4.4).
- Most of the value comes from the static registration and `@action` breaks, and from not losing rows.

## 2. Evidence (DRF 3.18.3 source, read on GitHub; not run)

| Claim | Source |
|---|---|
| `ViewSetMixin.as_view(actions=None, **initkwargs)` raises `TypeError` without `actions`. The inner `view` sets `self.action_map = actions`, copies `get` to `head` when `head` is not given, and binds each `method -> getattr(self, action)` with `setattr`. It calls `update_wrapper(view, cls, updated=())` and then `update_wrapper(view, cls.dispatch, assigned=())`; sets `view.cls`, `view.initkwargs`, `view.actions` and `view.login_required = False`; and returns `csrf_exempt(view)`. The file never mentions `view_class`. | [viewsets.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/viewsets.py) |
| `initialize_request` sets `self.action = self.action_map.get(method)`, or `'metadata'` for OPTIONS, so OPTIONS is served even though it is not in `actions`. `get_extra_actions` finds methods whose `mapping` is a `MethodMapper` (`_is_extra_action`). `ViewSet(ViewSetMixin, APIView)`, `GenericViewSet(ViewSetMixin, GenericAPIView)`, `ModelViewSet(Create, Retrieve, Update, Destroy, ListModelMixin, GenericViewSet)`. | same |
| `APIView.as_view` calls `super().as_view(**initkwargs)`, sets `view.cls`, `view.initkwargs` and `view.login_required = False`, and returns `csrf_exempt(view)`. When `cls.queryset` is a `QuerySet`, its `_fetch_all` is replaced by a function that raises `RuntimeError`. `dispatch` runs `initial()` (format suffix, content negotiation, versioning, authentication, permissions, throttles) **inside** the `try`, then `getattr(self, method, http_method_not_allowed)`. `except Exception` goes to `handle_exception`, which calls `exception_handler` and re-raises (`raise_uncaught_exception`) when that returns `None`. `exception_handler` converts `Http404`, `PermissionDenied` and `APIException` into a `Response` and calls `set_rollback()`. With no authenticate header, a 401 becomes a 403. | [views.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/views.py) |
| Django's `View.as_view` sets `view.view_class = cls` (6.1.3 `views/generic/base.py` 107). `csrf_exempt` returns `wraps(view_func)(_view_wrapper)` (6.1.3 `views/decorators/csrf.py` 50-68), so the wrapper's `__dict__` carries `view_class`, `cls`, `actions` and `initkwargs`. | installed Django 6.1.3 |
| `api_view(http_method_names=None)`: the default is `['GET']`. `WrappedAPIView = type('WrappedAPIView', (APIView,), {...})`; `__name__` and `__module__` are taken from `func`, while `__qualname__` stays `'WrappedAPIView'`. `http_method_names` is built from `set(http_method_names) \| {'options'}`, so **its order depends on the hash seed**. Each method gets `def handler(self, *args, **kwargs): return func(*args, **kwargs)`. `func` is reachable only through that closure. The decorator returns `WrappedAPIView.as_view()`. | [decorators.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/decorators.py) |
| `action(methods=None, detail=None, url_path=None, url_name=None, **kwargs)`: `detail` is required, and the default method is `['get']`. It sets `func.mapping = MethodMapper(func, methods)`, `func.detail`, `func.url_path` (default `func.__name__`), `func.url_name` (`_` becomes `-`) and `func.kwargs`. `@x.mapping.post` maps another method to another function; the mapping stores method names. | same |
| `SimpleRouter(trailing_slash=True, use_regex_path=True)`: `self.trailing_slash = '/' if trailing_slash else ''` (truthiness, so any truthy value gives `'/'`). Regex mode uses `re_path` with lookup `(?P<pk>[^/.]+)`. Path mode uses `path` with `<str:pk>` (or `lookup_value_converter`), with `^` and `$` stripped. Routes: list `^{prefix}{trailing_slash}$` `{get: list, post: create}`; detail `^{prefix}/{lookup}{trailing_slash}$` `{get: retrieve, put: update, patch: partial_update, delete: destroy}`; plus the dynamic list and detail routes for `@action` (`url_path` through `escape_curly_brackets`, `mapping` from the action, name `{basename}-{url_name}`). An empty prefix turns `^/` into `^` in regex mode and drops the leading `/` in path mode. `get_method_map` keeps only actions the viewset has. `initkwargs` gain `basename` and `detail`, and then `viewset.as_view(mapping, **initkwargs)` is called. `register(prefix, viewset, basename=None)`: the default basename comes from `queryset.model`, and a duplicate basename raises. `DefaultRouter` adds `path('', APIRootView..., name='api-root')` (also in regex mode) and wraps everything in `format_suffix_patterns`. | [routers.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/routers.py) |
| `format_suffix_patterns(urlpatterns, suffix_required=False, allowed=None)` keeps each original and appends a copy right after it. The copy reuses `urlpattern.callback`, `default_args` and `name`. Regex copies get `regex.rstrip('$').rstrip('/') + r'\.(?P<format>[a-z0-9]+)/?$'`. Path copies get `<drf_format_suffix:format>`. It recurses into `include()`. | [urlpatterns.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/urlpatterns.py) |
| `Request._load_stream`: `CONTENT_LENGTH` 0 (or missing) gives `self._stream = None`. `_parse`: when the stream is `None` or there is no media type, it returns an empty `QueryDict` for form media types and `{}` otherwise, **before** `select_parser`. `UnsupportedMediaType` (415) is raised only when a non-empty body has no matching parser. | [request.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/request.py) |
| Mixins: `create` runs `get_serializer(data=...)`, `is_valid(raise_exception=True)`, `perform_create` (`save()`) and `get_success_headers`. `list` runs `filter_queryset(get_queryset())`, `paginate_queryset`, `get_serializer(many=True)` and the paginated response. `retrieve` runs `get_object`. `update` runs `get_object`, `is_valid` and `perform_update`. `partial_update` sets `partial=True` and calls `update`. `destroy` runs `get_object` and `perform_destroy`. | [mixins.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/mixins.py) |
| Generic views: each HTTP handler is one call. `ListCreateAPIView.get -> self.list`, `.post -> self.create`; `RetrieveUpdateDestroyAPIView` maps get, put, patch and delete to retrieve, update, partial_update and destroy; the other classes follow the same pattern. `get_object` calls `filter_queryset(get_queryset())`, `get_object_or_404` (which turns `TypeError`, `ValueError` and `ValidationError` into `Http404`) and `check_object_permissions`. | [generics.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/generics.py) |
| Serializers (reviewer's reading at 3.18.3; I did not open the file): `to_internal_value` calls each field's `run_validation`, which runs that field's validators (e.g. `UniqueValidator`) in the field loop, and calls `validate_<field>` there. Errors are raised after the loop. Serializer-level validators (`UniqueTogetherValidator`, `unique_for_*`) run afterwards in `run_validators`. `BaseSerializer.__new__` with `many=True` returns `many_init(...)`, a `ListSerializer` whose `.child` is the serializer. `_declared_fields` is a class-level dict of field instances. | [serializers.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/serializers.py) (per reviewer) |
| Permissions: `IsA & IsB` and `IsA \| IsB` give `OperandHolder(AND/OR, IsA, IsB)` with `op1_class` and `op2_class`. `~IsA` gives `SingleOperandHolder(NOT, IsA)` with `op1_class`. Holders hold classes, and a holder may be nested as an operand. Holders can be listed in `permission_classes` and are callable like classes. | [permissions.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/permissions.py) |
| `SessionAuthentication.authenticate` returns `None` for a missing or inactive user (`AnonymousUser.is_active` is False), so `enforce_csrf` runs only for an authenticated session user. `authenticate_header` is not overridden, so failures are 403. `BasicAuthentication` and `TokenAuthentication` return `None` without a header. | [authentication.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/authentication.py) |
| Content negotiation: a missing `Accept` header is `*/*`, which picks the **first** renderer. `?format=` or a format suffix restricts the renderers; a format with no match gives `Http404`, and no match at all gives 406. | [negotiation.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/negotiation.py) |
| Defaults: renderers `[JSONRenderer, BrowsableAPIRenderer]`; authentication `[SessionAuthentication, BasicAuthentication]`; permission `AllowAny`; throttles `[]`; pagination `None`; `FORMAT_SUFFIX_KWARG` and `URL_FORMAT_OVERRIDE` `'format'`; `TEST_REQUEST_DEFAULT_FORMAT` `'multipart'`. `api_settings` reloads only on `setting_changed` for `REST_FRAMEWORK`. | [settings.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/settings.py) |
| `APIClient(APIRequestFactory, django.test.Client)` takes `enforce_csrf_checks=False` and sets `request._dont_enforce_csrf_checks`, as Django's `ClientHandler` does. It adds `format=` encoding, `credentials()` and `force_authenticate`. | [test.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/test.py) |
| `SimpleRateThrottle`: `cache = default_cache`, `timer = time.time` (a class attribute bound when the class body runs), key `throttle_%(scope)s_%(ident)s` with the ident from `REMOTE_ADDR` / `X-Forwarded-For` or the user's pk. There is no uuid or random value in the key. `wait()` uses `self.now`. | [throttling.py@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/rest_framework/throttling.py) |
| Versions: the latest is **3.18.3** (2026-10-06, not yanked), with `requires_python >=3.10` and `django>=5.2`; classifiers list Django 5.2, 6.0 and 6.1 and Python 3.10-3.15. 3.18.0 (2026-08-07) dropped Django 4.2, 5.0 and 5.1 and added 6.1. 3.17.0 added Django 6.0 and dropped Python 3.9. 3.16.0 added Python 3.13. | [PyPI JSON](https://pypi.org/pypi/djangorestframework/json), [release-notes.md@3.18.3](https://raw.githubusercontent.com/encode/django-rest-framework/3.18.3/docs/community/release-notes.md) |
| D16 project: its `api.py` builds a `WagtailAPIRouter` (not a DRF router) and calls `register_endpoint` for 5 endpoints. Only `PersonApiViewSet(BaseAPIViewSet)` is the project's own; it has `model` and `name` and **no methods**. In Wagtail v7.2, `BaseAPIViewSet(GenericViewSet).get_urlpatterns` gives 3 routes per endpoint, and 5 × 3 = 15 matches the note. The D16 run used Wagtail 8.1; I read v7.2 (*inference*, consistent with the count). | [api.py@890285b](https://raw.githubusercontent.com/wagtail/bakerydemo/890285b/bakerydemo/api.py), [base/api.py@890285b](https://raw.githubusercontent.com/wagtail/bakerydemo/890285b/bakerydemo/base/api.py), [router.py@v7.2](https://raw.githubusercontent.com/wagtail/wagtail/v7.2/wagtail/api/v2/router.py), [views.py@v7.2](https://raw.githubusercontent.com/wagtail/wagtail/v7.2/wagtail/api/v2/views.py) |

Not found or not checked:
- DRF line numbers (raw files were read through a summariser, so functions are cited by name);
- DRF's async support;
- third-party routers (`drf-nested-routers`).

## 3. How DRF reaches the guard today (code walk)

- **Index:** `lg_worker.django_routes.emit` (2141-2174).
  - A ViewSet callback adds 1 to `meta["drf_viewsets"]` and gives no row. `indexer/routes.py::_store_meta` (154-165)
    turns that count into `DRF_NOTE` (151). Test 7d pins this.
  - An `APIView` subclass takes the CBV branch. A generic view's handler is `ListCreateAPIView.get` in
    site-packages, and `view_mro` keeps only project classes (`_in_tree`, 2095).
  - An `@api_view` function also takes the CBV branch:
    - `view_class` is recorded as `WrappedAPIView`;
    - its `view_file` and `view_mro` point at the project file, because `__module__` is copied from `func`, so all
      `@api_view` functions in one file share `[views.py, "WrappedAPIView"]`;
    - the handler is the closure in `rest_framework/decorators.py`;
    - row order follows a hash-seeded set.
- **List includes inside a URLconf:**
  - `include(router.urls)` and `include([...])` pass a list. `walk` keeps the outer `urlconf_file` (2181-2185), so
    those rows look like the file's **own** rows (`own_pattern` `^items/$`).
  - `claim_rows` (django_urls.py 605-661) claims own rows only through a plain entry with the same route (step 1).
    Step 3 (longest prefix) rescues `path("api/", include(router.urls))`.
  - `path("", include(router.urls))` leaves its rows unclaimed, so removing that entry gives the caveat break.
  - `urlpatterns += router.urls` is an opaque part. `urlpatterns = router.urls` is "unreadable".
- **Suffix rows:** `_regex_display` returns `re:<raw>` for `\.(?P<format>[a-z0-9]+)/?$`. Under a prefix this becomes
  `/api/re:^...`, which `django_generated` misses. That bug already exists for prefixed `re_path`s; D3 avoids it for
  DRF.
- **Targets:** `engine.route_targets` (252-337).
  - `routes_for` matches handler (file, qualname).
  - The MRO loop (270-283) targets every row of a class whose MRO has an edited non-HTTP-name method, at most 4,
    sorted by (method, path), so DELETE comes first.
  - `targets_for` (555-633) adds `route_targets` first, then later sources with `setdefault`, keyed by "METHOD path".
  - Routes past `MAX_FUNCTIONS`:
    - `targets_for` keeps every non-caller in `ordered` (627) and filters out any `skipped` entry whose target is still
      kept (629-630);
    - `diff.run` then records each route past the cap as UNTESTED "more than 12 functions changed at once" (diff.py
      1845-1846).
    - So they are reported, not lost (R2-2).
- **Class attributes:** `diff.changed_targets` (195-230) skips `c.after.kind == "class"`, so class-attribute edits
  give no target. `symbol_diff` reports a nested `S.Meta` as its own class symbol. `_changed_constants` (diff.py
  276-278) reaches only functions.
- **`_basis_verdict`** (diff.py 785-790) always uses `URLCONF_BASIS_REASON`. The basis values today are "file" and
  "unclaimed" (engine.py 399-446).
- **Worker:** `_django_caller` (2413-2526).
  - Django's `Client` sends no `HTTP_ACCEPT` (6.1.3 `test/client.py` 401-425).
  - `routed()` (2456-2472) returns True for any method of a ViewSet callback.
  - `GuardBlocked` is a `BaseException` (lg_worker.py 55), so DRF's `except Exception` does not catch it.
  - `prepare` (3166-3190) installs determinism (3179) before `setup_django` (3190), for cold workers and for the warm
    server (lg_server.py 138).
- **Static check:** `checks.check_python_source` (360-367) runs `_django_breaks` only when `"urlpatterns" in before`.

## 4. Design

### 4.1 Indexing (`lg_worker.django_routes`; stdlib-only at import; DRF read by duck typing)

New helper `_drf_view(cb)` walks `_unpartial` and `__wrapped__` (depth 20). It returns the first object whose `cls` is a
type and whose `actions` is a non-empty dict, with its `initkwargs`, or None.

`emit`, in this order:
1. **ViewSet** (`_drf_view` found):
   - For each `(method, action)` of `actions` in canonical order (get, post, put, patch, delete), skip head, options,
     trace and any method not in `cls.http_method_names`.
   - `fn = inspect.unwrap(getattr(cls, action, None))`; skip it when it is missing.
   - Row `[METHOD, path, fn.__qualname__, where(fn), extras]`, with `view_class = cls.__qualname__`, `view_file`,
     `view_mro` (project classes) and `method_source = "viewset"`.
   - `drf = {"kind": "viewset", "action": action, "detail": initkwargs.get("detail"), "basename":
     initkwargs.get("basename") or "", "refs": refs(cls)}`.
   - A callback with `actions` that `_drf_view` cannot read is counted in `meta["drf_unread"]`.
2. **Format-suffix copy** (D3): a pattern whose `p.callback` object was already emitted under the same `p.name`, and
   whose composed regex has a named group `format`, is skipped and counted in `meta["drf_suffix_rows"]`.
3. **`@api_view`** (CBV branch, D4, R1-10): `view_class` has a method `m` whose function has `__module__ ==
   "rest_framework.decorators"` and `"func"` in `__code__.co_freevars`.
   - Read `func` from the closure; `uf = inspect.unwrap(func)`.
   - Rows: handler `uf.__qualname__` and `where(uf)`; methods = `view_class.http_method_names` minus head, options
     and trace, sorted canonically; `method_source = "api_view"`.
   - `view_class = uf.__qualname__`, `view_file = where(uf)`, `view_mro = []`.
   - `drf = {"kind": "api_view", "action": "", "detail": None, "basename": "", "refs": refs(view_class)}`.
4. **Other `APIView` subclasses** (CBV branch; detected by `rest_framework.views.APIView` in the MRO, by module and
   name):
   - Rows as today.
   - `drf.kind` is "apiview". `drf.action` is the single name in the handler's `__code__.co_names` that belongs to
     {list, create, retrieve, update, partial_update, destroy}, for handlers from `rest_framework.generics` (D5);
     otherwise "".
5. Plain Django views: `drf` is `{}`.

`refs(cls)` (D7, R1-5) lists the project classes a view refers to through DRF's policy attributes. The attributes are
read with `getattr`, never called: `serializer_class`, `permission_classes`, `authentication_classes`,
`throttle_classes`, `pagination_class`, `filter_backends`, `parser_classes`, `renderer_classes`, `metadata_class`,
`versioning_class` and `content_negotiation_class`. The rules:
- `expand(x, depth)`:
  - a class gives every class in its `__mro__` that is in the tree;
  - an object with `op1_class` (`OperandHolder` and `SingleOperandHolder`) gives `expand(op1_class)` and
    `expand(op2_class)` when present, recursing through nested holders up to depth 4.
- Serializer classes also contribute their `_declared_fields` values, up to depth 2: a field instance whose type is
  in the tree, or a `ListSerializer` instance's `.child` type (`many=True`).
- Each entry is `[file, qualname, attr]`. Any exception gives `[]`.

Meta: `drf_version` (from `sys.modules["rest_framework"].VERSION`), `drf_suffix_rows` and `drf_unread`.
`drf_viewsets` is dropped.

**Columns (D2, D11, R1-1, R1-8):** two TEXT columns are appended to `db.ROUTE_COLUMNS`:
- `drf`: JSON, `{}` when not DRF.
- `list_include`: JSON. It is `{}` when the row is under no list include in its URLconf file, and otherwise `{"route":
  <raw own pattern of the nearest enclosing include() whose urlconf_module has no __file__>, "ordinal": <0-based
  position of that include among the list includes walk met directly in that URLconf file>}`.
  - `walk` keeps a per-file counter.
  - A list include inside another list include keeps the outer one, because that is the entry the file's ast shows.
  - `walk` resets `list_include` to `{}` when it enters an include whose `urlconf_module` has a `__file__` (a module
    include). Rows of `x.urls` inside `include([path("a/", include("x.urls"))])` are then `x.urls`'s own rows with
    `list_include == {}` (R2-3 b).
  - `admin.site.urls` and `(patterns, app, ns)` tuples are runtime list includes too, so their rows carry a
    `list_include`.

Other changes:
- `_framework_rows` makes `refs` files relative.
- `routes_diff.Row` gains `drf: dict` and `list_include: dict`, and `ROW_SQL` reads both.
- `ROUTES_VERSION = "7.5b"`. Old tables get the columns through `_ensure_route_columns`; a duplicate column counts as
  success.

### 4.2 Targets

1. **Own rows** (no change): `routes_for` matches a row's handler to the edited (file, qualname). This now covers an
   overridden `list`, a project base's `list` inherited by subclasses, and an edited `@api_view` function (step 3
   above).
2. **MRO rows** (D6): for rows whose `drf.action` is set, the existing loop is filtered by this table (from mixins.py
   and generics.py, §2):

   | edited method | rows targeted (of classes whose MRO has it) |
   |---|---|
   | an action name `a` (DRF's six, or one of the class's `@action` names) | rows whose `drf.action == a`; for `update`, also `partial_update` |
   | `perform_create`, `get_success_headers` | `create` |
   | `perform_update` | `update`, `partial_update` |
   | `perform_destroy` | `destroy` |
   | `get_object`, `check_object_permissions` | rows with `drf.detail` True, plus retrieve, update, partial_update and destroy |
   | `paginate_queryset`, `get_paginated_response`, `paginator` | `list` |
   | anything else | every row of the class (7.5 rule) |

   Rows without `drf.action` keep the 7.5 rule.
3. **Ref rows** (D7): an edited method of a class `C` targets the rows whose `drf.refs` has `C`
   (`routes_diff.ref_rows`). The gate is `differ.caller_gate([h])`, and the handler is the row's handler.
4. **Class-attribute targets** (D9b, R1-2, R1-3; Django mode only), new
   `engine.class_attr_targets(cfg, rel, before, after, skipped)`:
   - **Attribute text** of an outermost class `C` in the module: the ast-unparsed decorators and bases of `C`, then
     every statement of `C`'s body that is not a `def` or `async def`, recursing into nested classes (their own
     decorators, bases and non-def statements, at any depth) in source order. Methods at any depth are excluded.
   - **Docstrings:** a class's (or nested class's) docstring is left out of the attribute text unless the file
     matches `diff.DOC_READERS` (the `same_code` rule). A docstring-only edit therefore gives no result, as CLAUDE.md
     states. DRF reads `__doc__` only for OPTIONS metadata and browsable-API text, which route runs never request.
   - **Changed** when:
     - the attribute texts differ between before and after; or
     - some such statement reads (identifier walk, as `diff._reads_any`) a name in `diff._changed_constants(before,
       after)`, such as `permission_classes = DEFAULT_PERMS` after `DEFAULT_PERMS` changed at module level.
     - The changed statement's text, plus the constant's new text, form `attr_text`.
   - **Rows:** those whose `view_mro` or `drf.refs` holds `(rel, C.__qualname__)`. Ordered as in 4.2.5, at most
     `MAX_ROUTES_PER_HANDLER` per class. The rest go into `skipped` as `{"file": rel, "qualname": "METHOD path",
     "via_file": rel, "kind": "route", "reason": "over the limit of 4 routes per edited class"}`.
   - **Target fields:**
     - `file` = `rel` (the edited file);
     - qualname "METHOD path", kind "route";
     - `handler` = `_route_handler(cfg, row.file, row.qualname)` (empty outside the project; `handler_name` is then
       the row's qualname, as in `urlconf_route_targets`);
     - `requests` = `routes_diff.requests_for(...)`;
     - `code_hash = sha(f"{name}|classattr|{C}|{attr_text}")`, so the ledger finding changes whenever the attributes
       change;
     - gate `{"callees": [C]}` with no line ranges (M = 0);
     - `route_basis = "class attribute"`;
     - `route_note = "the edit changed class attributes of `C`"`.
5. **Order and cap** (D6): within one edited function or class, the 4 slots go to:
   1. non-detail body-method rows (create, POST `@action detail=False`);
   2. other non-detail rows;
   3. detail rows.

   Ties break on (method, path). Django rows without `drf` keep the 7.5 order.
6. **Merge in `engine.targets_for`** (R1-3). The order stays `route_targets`, `removed_route_targets`,
   `urlconf_route_targets`, then `class_attr_targets`. For a class-attribute target whose qualname is already in
   `targets` with kind "route":
   - the existing target gets `route_basis = "class attribute"` (unless it already has a URLconf basis, which is
     kept: both never verify);
   - `code_hash = sha(existing.code_hash + "|" + attr.code_hash)`;
   - `route_note` gets both notes joined with "; ".

   Otherwise the target is added with `setdefault`.
   - The merge applies to every route target, including deleted or renamed handlers from `removed_route_targets`;
     R2-1 makes the deleted path honour the basis.
   - Routes past `differ.MAX_FUNCTIONS` keep today's handling: `diff.run` records them UNTESTED "more than 12
     functions changed at once" (R2-2). Only the per-class limit of 4 (4.2.4) writes `skipped` entries.
   - `ci.py` 179 calls `class_attr_targets` and `drf_router_targets` and applies the same merge.
7. **Verdict** (R1-3, R2-1):
   - `diff._basis_verdict(r, basis)` chooses its reason by basis:
     - "file" and "unclaimed" keep `URLCONF_BASIS_REASON`;
     - "class attribute" gives `CLASS_ATTR_REASON = "the edit changed class attributes this route's view or its
       serializer or permission classes use; responses were compared, but equal responses do not show which requests
       read them"`, with the old status counts appended.
   - `diff._deleted_verdict` (853-873) returns `_basis_verdict(r, target.route_basis)` instead of setting DONE (872)
     when `target.route_basis` is set. Its two untested returns come first and are unchanged.
   - The other two DONE exits of `_route_verdict` (842, 849) already defer to the basis (839-840, 847-848).
   - A basis target can be different or untested, never verified. That includes a merged method-plus-attribute target
     with every changed statement reached, and a merged deleted-handler target whose old handler ran and whose path is
     still served.

**Gates stay consistent with 7.2a and 7.5:** own rows use the handler's gate (or its entry gate after a decorator-only
edit), MRO and ref rows use the edited method's changed statements, and class-attribute rows use the basis rule. "Only
compared requests count" and the early-4xx and new-route rules do not change.

### 4.3 Requests and the worker

- **Client (D8):** keep Django's `Client`, not `APIClient`.
  - DRF's client subclasses it with the same `ClientHandler` CSRF switch, and its extras are not needed.
  - Requests stay anonymous, so `SessionAuthentication.enforce_csrf` is never reached.
  - The worker imports nothing from DRF.
- **No `Accept` header:** DRF then uses the first renderer (JSON with the defaults). A project whose first renderer is
  the browsable API gets HTML, which is compared as text (4000 characters).
- **Bodies (D8, R1-4):**
  - **No generated body is added.**
    - `django_generated` already sends a bodyless POST, PUT or PATCH. With `CONTENT_LENGTH` 0, DRF's
      `_load_stream` sets no stream, and `_parse` returns `request.data == {}` before choosing a parser (request.py,
      §2).
    - On a `create` with required fields, that gives a 400 listing every missing field. Each field's
      `run_validation` fails at "required" before its validators run, so `{}` makes no query (*inference* from the
      reviewer's reading of serializers.py; T12 pins it).
    - A generated `json={}` would only add the JSON parser path on the text `{}`, so it is dropped.
  - **Test literals:** `_django_items` (routes_diff.py 183-229) also reads `format="json"` as a JSON body. A dict
    `data=` without `format` stays form data (multipart, like `APIClient`'s default).
  - **What a body reaches:**

    | body | what runs |
    |---|---|
    | name present, a required field missing | `validate_name` runs in the field loop, then 400 |
    | complete and valid | `save()` → "needs a database" |
    | a valid value for a `unique=True` field | that field's `UniqueValidator` queries in the loop → "needs a database", even when another field is missing (*inference*, T12) |
- **`routed()`** (lg_worker 2456): a callback that passes `_drf_view` is routed for `method.lower()` in `actions`, for
  `head` when `get` is in it, and for `options` (metadata). Otherwise it is unmatched.
- **Path samples:** DRF's lookup group `[^/.]+` goes through `_converter_samples`' regex branch. *Inference:* a
  non-numeric sample for an integer pk raises `ValueError` while the lookup is built, and that becomes `Http404` before
  any query. This is unverified with the dummy backend.
- **Exceptions:**
  - API exceptions become DRF responses, compared as status, content type and JSON body.
  - Other exceptions are re-raised and compared by type and message (7.5 D6).
  - `GuardBlocked` passes straight through.
  - DEBUG is off in route runs.
  - Response headers are not compared.

### 4.4 The database block and realistic value

| route | runs before any query | comparable? |
|---|---|---|
| any, with `IsAuthenticated` (or a custom permission) and anonymous requests | auth (no session cookie → `SessionBase._get_session` gives `{}` without loading, 6.1.3 `sessions/backends/base.py` 242-255), `has_permission` | partly (R3-1). With DRF's default authenticators, every anonymous denial is the 403 `NotAuthenticated` text, whatever the permission's `message` or `code` says. So a permission edit shows only when `has_permission` flips (403 ↔ handler runs), and the handler then usually queries. Only a view with `authentication_classes = []` raises `PermissionDenied(detail=message)` and compares the message. With the handler unentered in both trees the result is untested "answered 403 before the handler ran", unless the edited code *is* the permission (ref rows reach its gate) |
| `create` (POST), bodyless or with a test body that fails field validation (no unique field valid) | `get_serializer`, field loop including `validate_<field>` | yes, 400 errors |
| `create` with a complete body | `save()` | no: "needs a database" |
| `list`, `retrieve`, `update`, `partial_update`, `destroy` | queryset evaluation or `get_object` queries | no (one exception: the inferred `ValueError` → 404) |
| `@action`, `APIView` and `@api_view` that do not touch models | the whole handler | yes, fully |
| throttled routes | `check_throttles` (LocMem); a Redis cache → "needs the network" | yes (D9) |

**D16 project** (read only):
- 646 rows, 15 of them DRF-style (2.3%).
- All 15 come from a non-DRF router, and every handler is the framework's (GET only).
- 3 rows belong to `PersonApiViewSet`, which defines no methods.
- 7.5b would index the 15 rows and check **0** edits:
  - an edit to the class's two attributes would target 3 GET routes that query (untested "needs a database", and
    never verified anyway);
  - there is no project method to edit;
  - there is no `router.register` for the static check.

On a typical ModelViewSet project:
- `list`, `retrieve`, `update` and `destroy` code and queryset hooks stay untested;
- serializer validation is checked only on bodies that fail before `save()`;
- permissions are checked on anonymous requests;
- non-model API views are checked fully.

The honest-reason rules hold: one blocked request with no difference gives "needs a database" (7.5 R1-1), and a
class-attribute target never passes.

### 4.5 Static check: router registrations and `@action` (new `runner/drf_routers.py`, ast only)

1. **Reading** (R1-7): `registrations(text)` returns `Reg(router_id, router_call, router_kwargs, prefix, viewset_text,
   basename, condition, line)`, or None when unreadable.
   - A router is either:
     - a module-level `name = X(...)` where `X` resolves (through the `django_urls._imports` approach) to
       `rest_framework.routers.{SimpleRouter,DefaultRouter}` or a name ending in `Router`; its `router_id` is
       `<this module>.<name>`; or
     - an **imported** name (`from a.b import router`, `import a.b as m` then `m.router`); its `router_id` is the
       resolved dotted name (`a.b.router`), and `router_call` is "".
   - Registrations are module-level calls of the form `<router expr>.register(<literal prefix>, <viewset expr>,
     basename=<literal>?)`, including under `if`/`try`, with conditions recorded as in `django_urls`.
   - Unreadable (None): a `register` call in a loop or comprehension, a non-literal prefix, `registry` mutation, or a
     `register` receiver that cannot be resolved (star import, attribute of a call).
2. **Pairing:** by (router_id, prefix), then by (router_id, viewset text).
3. **Rows of a registration** (`claim_reg_rows`, R1-6):
   - **Reach:**
     - for a locally defined router, the URLconf files that contain `<name>.urls`;
     - for any router, URLconf files whose ast imports `router_id`'s module (or the name itself) and uses `.urls` on
       it.
     - These files are found by an ast scan of the index's distinct `urlconf_file` values under the project, at most
       `MAX_URLCONF_FILES`. Candidate rows have `urlconf_file` in the reach, and a non-empty `list_include` or an
       `own_pattern` that only a router could have produced (no plain entry claims it, `claim_rows` step 1).
   - **Viewset:** the candidate's `view_class` last name equals the viewset expression's last dotted name.
   - **Prefix:**
     - when the router registers that viewset once, every candidate is claimed;
     - when it registers it more than once, a non-empty prefix claims candidates whose `own_pattern` is `^<prefix>`
       followed by `/`, `$` or `\.` (regex mode), or `<prefix>` followed by `/` or the end (path mode);
     - an **empty prefix** claims the candidates of that viewset that no non-empty registration of the same router
       claims (its own patterns are `^$`, `^(?P<pk>...)/$` and `^<url_path>/$` in regex mode, and `""` or `<...>/` in
       path mode).
   - **Ambiguity:** a row claimed by registrations of more than one router (the same prefix and viewset in a v1 and a
     v2 URLconf, when the reach cannot separate them) is ambiguous. It gives targets and a `drf-router-ambiguous`
     note, never a break.
4. **Claiming in-file list includes** (`django_urls.claim_rows` step 0; R1-1, R1-8, R2-3), run first for own rows
   with a non-empty `list_include`:
   - **Candidates**, in entry order and numbered 0, 1, ...:
     - include entries whose `include()` argument is not a string constant (`router.urls`, a list literal, a name),
       except a name bound by a plain `import a.b as name` (`ast.Import`, a module include, R3). A `from a import b` name
       stays a candidate; a wrong count only disables the ordinal;
     - plain entries whose view is a tuple or list literal whose first element is not a string constant (a pattern
       list; `("shop.urls_mod", "app", "ns")` is a module include and does not count), or a dotted name ending in `.urls` (e.g.
       `admin.site.urls`).
   - **By ordinal:** the row is claimed by candidate number `ordinal` when the file reads "literal", the number of
     candidates equals the number of distinct `list_include` ordinals in the file's rows, and that candidate's route
     equals `list_include.route`.
   - **By route:** otherwise it is claimed by the single candidate whose route equals `list_include.route`, when
     exactly one does.
   - **Ambiguous:** when two or more candidates share that route and the ordinal was not trusted, the row is
     ambiguous. Steps 1-4 do not run for it. Removing one of those candidates gives no per-row break and a
     `django-urlconf-ambiguous` note naming the route.
   - **Fall-through:** when no candidate has the route (e.g. a shape the ast does not list), the row goes on to steps
     1-4 exactly as today, so today's step-3 longest-prefix claim is kept.
   - Rows claimed at step 0 are not offered to steps 1-4.
5. **Breaks** (D10), all fail open:
   - A removed registration (no new one under the same router_id and prefix, unconditional or under the same
     condition) gives one `Break("http", f"route:django {METHOD} {path}", f"route removed: {path} (router
     {router}.register({prefix!r}, {viewset}))", "routes", rel)` per unambiguous claimed row. With no rows, it gives
     one GET break with the 7.5 caveat.
   - A changed literal `trailing_slash` (by truthiness) breaks every unambiguous claimed row of that router.
   - `DefaultRouter` → `SimpleRouter` breaks the `api-root` row (a row whose `view_class` is `APIRootView` and whose
     `list_include` matches that router's include).
   - Other changes (viewset swap, basename, `use_regex_path`) give targets only.
6. **`@action` breaks** (D12): an edited method of a class with index rows whose handler is `(rel, qualname)` and whose
   `drf.action` is the method's name, with `action(...)` in the decorators before:
   - a dropped literal method → a break per dropped method's rows;
   - a changed literal `url_path` or `detail`, or a rename without `url_path` → a break for every row;
   - `@action` removed → a break for every row.
   - A `@x.mapping.post` removal is left to the behavioural run (old POST → handler, new → 405); that is a limit.
7. **Targets:** removed or changed registrations target their claimed rows (ambiguous ones included), project handlers
   first, at most `MAX_URLCONF_ROUTES`=6. A swap adds the view note. Function: `engine.drf_router_targets`.
8. **Trigger:** `check_python_source` and `targets_for` run the router reader when `".register(" in before`. The
   `@action` check runs when an edited method had `action` in its decorators.
9. **Unreadable list:** a file whose `register` calls cannot all be read gives a `drf-router-unread` note and no
   breaks. This applies when the before or after text has at least one `.register(` call on a name that is a router
   defined in that file or imported into it.

### 4.6 Determinism (D9, R1-9)

- **Responses:** DRF adds no timestamps, ETags or random values to responses by default. Pagination links are
  absolute (`http://testserver/...`) in both trees.
- **Throttle timer:**
  - `prepare` installs determinism before `setup_django` in cold workers and in the warm server. DRF's throttling
    module is imported only after that (by `django.setup()` or the URLconf walk), so `SimpleRateThrottle.timer`
    binds to the frozen `time.time`.
  - The 429 text ("Expected available in N seconds") therefore repeats, because the clock is reset per input.
  - `_django_caller` still sets `SimpleRateThrottle.timer = staticmethod(lambda: time.time())` when
    `"rest_framework.throttling" in sys.modules`, and restores it in `close()`. This is defensive, for a project that
    imports DRF before the worker's `prepare`, such as a `sitecustomize`.
- **Throttle history is not cleared** (recommended). OLD-A, OLD-B and NEW are separate processes that send the same
  request sequence, so their caches evolve the same way. Clearing would make every request a first request and let an
  edited throttle `allow_request` read verified on an always-empty history.
- **Keys:** the scope plus `127.0.0.1` (no uuid).
- **CSRF:** not reached; session keys are seeded (7.5 D7).

### 4.7 Warm server and DEBUG

- **URLconf walk:** `django_warm` walks the URLconf. This imports DRF and builds `router.urls` through `as_view` and
  `get_default_basename` (which reads `queryset.model._meta`). `APIView.as_view` patches the class queryset's
  `_fetch_all`. None of this queries.
- **No new DEBUG reads:** DRF adds no DEBUG test to URLconfs. `urlconf_reads_debug` scans project files only. DRF reads
  DEBUG only at request time, and route runs set it off.
- **Settings:** `api_settings` is read when classes are created. `setup_test_environment` sends no `setting_changed`
  for `REST_FRAMEWORK`.
- **Timer patch:** it happens per route run, never in the warm server.
- **Test:** T15a checks warm and cold agreement.

### 4.8 Versions and install (D1)

- **Version:** `djangorestframework==3.18.3` (2026-10-06, more than 7 weeks old). It requires Python ≥3.10 and
  Django ≥5.2, and lists Django 5.2, 6.0 and 6.1.
- **Local venvs:** `.venv-dev` (3.12, Django 6.1.3) and the 3.10 venv (Django 5.2.19) both fit.
- **CI** (`.github/workflows/tests.yml` 19-24, 54-55): `pip install -r requirements-dev.txt` on 3.10, 3.12 and 3.13
  gives Django 5.2.x on 3.10 (*inference*: Django 6 needs 3.12) and the newest 6.x elsewhere. Django 4.2 was never
  exercised (7.5 §10).
- **Install, one command at a time, at build start:**
  1. `/Users/sumit/Documents/LegacyGuard/repo/.venv-dev/bin/python -m pip install djangorestframework==3.18.3`
  2. `/private/tmp/claude-501/venv310/bin/python -m pip install djangorestframework==3.18.3`
- **`requirements-dev.txt`** gains:
  ```
  # Only for testing Django REST framework routes (Sprint 7.5b); pinned: tests pin DRF's error texts and router shapes
  djangorestframework==3.18.3
  ```
- `legacyguard/requirements.txt` does not change.

## 5. Decisions for the user

| # | Question | Options | Recommendation |
|---|---|---|---|
| D1 | DRF version and CI | (a) pin `==3.18.3` in `requirements-dev.txt`; install it in both venvs (4.8); (b) a range `>=3.16,<3.19` (3.16 is not declared for Django 6.x); (c) a separate requirements file | **(a)** |
| D2 | Where DRF facts live | (a) one JSON column `drf` plus `method_source` "viewset" and "api_view"; `ROW_SQL` reads it; (b) separate columns | **(a)** |
| D3 | Format-suffix copies | (a) skip them and count them; (b) index them, never target them; (c) index and target them | **(a)** |
| D4 | `@api_view` rows | (a) the handler is the user's function from the closure; methods sorted; `view_class` = the function's qualname; `view_mro` `[]`; (b) leave as `WrappedAPIView` | **(a)** |
| D5 | Generic view action | (a) from the handler's `co_names`; (b) a fixed table; (c) none | **(a)** (T4 pins `ListCreateAPIView`) |
| D6 | Narrowing MRO targets | (a) the 4.2.2 table and the 4.2.5 order; (b) the 7.5 rule | **(a)** |
| D7 | Policy classes | (a) `drf.refs` through holders and `ListSerializer.child`, nested serializer fields depth 2; (b) `serializer_class` only; (c) none | **(a)**; `get_serializer_class()` and `get_permissions()` overrides are a stated limit |
| D8 | Requests | (a) Django `Client`, no `Accept`, `format="json"` read from tests, **no** generated body (the bodyless request already yields `request.data == {}`); (b) also a generated `json={}` (adds only the JSON parser path); (c) `APIClient` | **(a)** |
| D9 | Throttling | (a) defensive timer patch only, no cache clearing; (b) also clear keys starting `throttle_` in initialized LocMem caches before each request; (c) clear initialized LocMem caches before each request | **(a)**: determinism needs no clearing, and clearing hides throttle edits (an `allow_request` edit could verify on an always-empty history); (b) and (c) only keep later requests informative |
| D9b | Class-attribute edits | (a) attribute text per outermost class with nested classes (`Meta`) and module constants read, docstrings excluded unless `DOC_READERS` matches; rows from `view_mro` or `drf.refs` (plain Django CBVs included); basis "class attribute"; merged into every route target, deleted-handler ones included (R2-1); never verified; (b) DRF classes only; (c) no target (today) | **(a)** |
| D10 | Static `router.register` check | (a) 4.5: local and imported routers, reach-bound claims, ambiguous → note, explicit empty prefix, `trailing_slash` and `Default→Simple` breaks; (b) targets only; (c) nothing | **(a)** |
| D11 | List includes in the same file | (a) `list_include` JSON (route and ordinal, reset at module includes); step 0 first; ordinal only for literal lists with matching counts, else a unique route; a shared route gives a note; no candidate means fall through to steps 1-4 (R2-3); (b) a heuristic without a column; (c) leave (caveat break) | **(a)**; it also fixes plain `include([...])` |
| D12 | `@action` edits | (a) static breaks (dropped method; `url_path`, `detail` or name change; decorator removed); `mapping.*` removals left to the behavioural run; (b) behavioural only | **(a)** |
| D13 | Notes and meta | (a) drop `DRF_NOTE`; "N DRF-style routes could not be read" only for `drf_unread`; meta `drf_version`, `drf_suffix_rows`; (b) keep the old note | **(a)** (7d rewritten) |
| D14 | Real-project check after the build | (a) the user picks a public DRF project on neither held-out list and says whether cloning into the scratchpad is allowed; plus an index-only rerun on the D16 project; (b) fixtures only | **(a)** |

## 6. Changes by file

- `legacyguard/runner/lg_worker.py`:
  - `_drf_view`, `_api_view_func`, `_drf_refs` (holders, `.child`), `_drf_action_of`;
  - `django_routes` (`emit` steps 1-5; `walk` keeps the per-file list-include ordinal and the suffix-copy set; meta);
  - `_django_caller` (`routed` for ViewSets including OPTIONS; defensive throttle timer patch and restore);
  - no `import rest_framework`.
- `legacyguard/indexer/db.py`: `ROUTE_COLUMNS += ("drf", "list_include")`.
- `legacyguard/indexer/routes.py`: `ROUTES_VERSION = "7.5b"`, `_framework_rows` (new columns, relative `refs`),
  `_store_meta` (D13).
- `legacyguard/runner/routes_diff.py`: `Row.drf` and `Row.list_include` (`ROW_SQL`), `ref_rows`, `drf_hook_rows`;
  `_django_items` reads `format="json"`.
- `legacyguard/guardlib/engine.py`:
  - `route_targets` (D6, D7, 4.2.5 order);
  - `class_attr_targets` (new);
  - `drf_router_targets` (new);
  - `targets_for` (merge rule; the cap handling for routes past `MAX_FUNCTIONS` is unchanged, R2-2).
- `legacyguard/runner/diff.py`:
  - `CLASS_ATTR_REASON`;
  - `_basis_verdict(r, basis)` chooses its text by basis, and the call sites (839-840, 847-848) pass
    `target.route_basis`;
  - `_deleted_verdict` defers to the basis instead of DONE (872, R2-1);
  - a helper `class_attr_text(tree, cls, keep_doc)` that `engine` reuses with `_changed_constants`, `_reads_any` and
    `DOC_READERS`.
- `legacyguard/runner/drf_routers.py` (new, ast only).
- `legacyguard/runner/django_urls.py`: `claim_rows` step 0; an ambiguity list returned for the note.
- `legacyguard/guardlib/checks.py`: `_drf_breaks` (router and `@action`), triggered by `".register(" in before` or an
  edited `@action`; `django-urlconf-ambiguous` and `drf-router-*` notes; fails open.
- `legacyguard/guardlib/ci.py` 179: the same target calls and merge.
- `requirements-dev.txt`: D1.
- `tests/test_drf_routes.py` (new); `tests/test_django_routes.py` (7d rewritten).

## 7. Tests (`tests/test_drf_routes.py`)

The module is skipped when `import rest_framework` fails in `LG_TEST_TARGET_PY` (as test_django_routes.py 23-24 does
for Django). Workers run one at a time.

**Fixture** (generic, built in `tmp_path`; R2-4). Settings have `rest_framework` in `INSTALLED_APPS`, sqlite (blocked
by D2), and the DRF defaults (`AllowAny`; session and basic authentication).
- `shop/models.py`:
  - `Tag(label = CharField(unique=True))`;
  - `Item(name = CharField(max_length=50), price = DecimalField(...), tags = ManyToManyField(Tag, blank=True))`.
- `shop/serializers.py`:
  - `TagSerializer(ModelSerializer)` with `to_representation` and `class Meta: model = Tag; fields = ["label"]`;
  - `ItemSerializer(ModelSerializer)` with `tags = TagSerializer(many=True, required=False)`, `validate_name`
    (raises `ValidationError("bad name")` for "bad"), and `class Meta: model = Item; fields = ["name", "price",
    "tags"]`;
  - `StatsSerializer(Serializer)` with `count = IntegerField()`, `label = CharField()`, and `class Meta:
    ref_name = "stats"` (a Meta attribute no compared response reads, for T10a).
- `shop/permissions.py`:
  - `IsA` and `IsB`, whose `has_permission` returns True;
  - `IsC`, whose `has_permission` returns False, so `~IsC` is True;
  - the composition `(IsA & IsB) | ~IsC` therefore **allows anonymous requests**;
  - `PingPermission(BasePermission)` with `message = "ping denied"` and `has_permission` returning
    `request.user.is_authenticated` (denies anonymous).
- `shop/views.py`:
  - `DEFAULT_PERMS = [AllowAny]`, a module constant in the same file as the views, because the R1-2 constant rule is
    same-file only (§9).
  - `ItemViewSet(ModelViewSet)`:
    - attributes: `queryset = Item.objects.all()`, `serializer_class = ItemSerializer`, `permission_classes =
      [(IsA & IsB) | ~IsC]`, `extra_label = "items"` (a class attribute read by `stats`);
    - `@action(detail=False) stats(self, request)`, returning `Response(StatsSerializer({"count": 2, "label":
      self.extra_label}).data)` with no database;
    - `@action(detail=True, methods=["post"], url_path="archive-now") archive`;
    - `@stats.mapping.post reset_stats`.
  - `TagViewSet(ModelViewSet)` with `queryset = Tag.objects.all()` and `serializer_class = TagSerializer`.
  - `PingBase(APIView)` with `get` returning `Response({"msg": self.greeting})`.
  - `PingView(PingBase)`:
    - `permission_classes = DEFAULT_PERMS`, `greeting = "pong"`;
    - its own `get` has the same body as `PingBase.get` (no database), and `post` echoes `request.data`.
  - `StatsView(APIView)` with `serializer_class = StatsSerializer` and a `get` returning
    `Response(StatsSerializer({"count": 1, "label": "s"}).data)`.
  - `GuardedView(APIView)` with `authentication_classes = []` (R3-1, so a denial raises
    `PermissionDenied(detail=message)`), `permission_classes = [PingPermission]`, and a `get` that returns a constant.
  - `GuardedDefaultView(APIView)`, the same but with the default authenticators.
  - `TwoPerMinute(AnonRateThrottle)` with `rate = "2/min"`, and `ThrottledView(APIView)` with `throttle_classes =
    [TwoPerMinute]` and a constant `get` (T15a only; no other view is throttled).
  - Two `@api_view` functions in the same file: `@api_view(["GET", "POST"]) echo` and `@api_view() ping2`.
  - `ItemList(ListCreateAPIView)` with `queryset` and `serializer_class = ItemSerializer`.
- `api/urls.py`:
  - `router = DefaultRouter()`, `router.register("items", ItemViewSet, basename="item")`,
    `router.register("tags", TagViewSet, basename="tag")`;
  - `urlpatterns = [path("", include(router.urls)), path("ping/", PingView.as_view()), path("guarded/",
    GuardedView.as_view()), path("stats/", StatsView.as_view()), path("guarded-default/", GuardedDefaultView.as_view()),
    path("throttled/", ThrottledView.as_view()), path("echo/", echo), path("ping2/", ping2), path("list/", ItemList.as_view())]`.
- The root `config/urls.py` has `path("admin/", admin.site.urls)` and `path("api/", include("api.urls"))`.
- Test literals live in `shop/tests.py`.

**Tests:**

| # | What |
|---|---|
| T1 | Index (D2, D3): ViewSet rows `GET,POST /api/items/` and `GET,PUT,PATCH,DELETE /api/items/<pk>/` (and the same for tags), `method_source` "viewset", `drf.action` per row, `drf.basename` "item"/"tag", handlers from DRF's mixins, `view_mro` holding `ItemViewSet`, `list_include == {"route": "", "ordinal": 0}` (in `api/urls.py`); no `.json` rows; meta `drf_suffix_rows` > 0; the api-root row; no note. |
| T2 | `@action` rows: `GET /api/items/stats/`, `POST /api/items/stats/` (handler `ItemViewSet.reset_stats`), `POST /api/items/<pk>/archive-now/` (detail True). |
| T3 | `SimpleRouter(trailing_slash=False)` and `SimpleRouter(use_regex_path=False)` shapes; an empty-prefix registration with its own basename (`register("", ItemViewSet, basename="item-root")`: `^$`, `^(?P<pk>[^/.]+)/$`, `^stats/$`). |
| T4 | `PingView` rows with `drf.kind` "apiview"; `ItemList` rows with `drf.action` list/create (D5). |
| T5 | `@api_view` (D4, R1-10): `echo` rows GET and POST and `ping2` row GET, each with its own handler, `view_class` "echo" / "ping2", `view_mro` `[]`; same rows and order with `PYTHONHASHSEED=0` and `1`; an edit to `ping2` targets only `GET /api/ping2/`. |
| T6 | D13: a callback with `actions` but no `cls` → no row, note "1 DRF-style routes could not be read"; `drf_version` meta. |
| T7 | Upgrade: `routes_version` "7.5" rebuilds once; `ALTER` of both columns on an old table. |
| T8 | Targets (D6, target lists only, no worker run): an overridden `ItemViewSet.list` → only `GET /api/items/`; `perform_create` → only `POST /api/items/`; `update` → PUT and PATCH; `get_queryset` → 4 rows in the 4.2.5 order, the rest in `skipped` with `kind: "route"`. |
| T9 | Refs (D7, R1-4, R1-5):<br>(a) editing `ItemSerializer.validate_name` (the "bad" message text) targets the `ItemViewSet` and `ItemList` POST rows first. With the test literal `client.post("/api/items/", {"name": "bad"}, format="json")` (price missing; the composed permission allows anonymous), `POST /api/items/` reaches `validate_name`'s changed line with no database block and reads different (400 bodies differ).<br>(b) editing `TagSerializer.to_representation` targets the `ItemViewSet` rows (via `ItemSerializer.tags`, `many=True` `.child`) and the `TagViewSet` rows (target lists only).<br>(c) editing `IsB.has_permission` (inside `(IsA & IsB) \| ~IsC`) and editing `IsC.has_permission` (inside `~`) each target `ItemViewSet` rows (target lists only). |
| T10 | Class attributes (D9b, R1-2, R1-3, R2-1, R2-4), on routes that run without the database:<br>(a) changing `StatsSerializer.Meta.ref_name` ("stats" → "stats2") targets `GET /api/stats/` (`StatsView` names `StatsSerializer`); the bodies are equal, so the result is untested `CLASS_ATTR_REASON`, never verified.<br>(b) `PingView.permission_classes = DEFAULT_PERMS`, with only `DEFAULT_PERMS = [AllowAny]` changed to `[AllowAny, IsA]` (both allow), targets `GET,POST /api/ping/`; responses are equal, so the result is untested `CLASS_ATTR_REASON`.<br>(c) mixed (R1-3): one edit changes `PingView.permission_classes` (`DEFAULT_PERMS` → `[AllowAny]`, both allow) and rewrites `PingView.get` with the same behaviour (`return Response({"msg": self.greeting})` → `msg = self.greeting` then `return Response({"msg": msg})`). `GET /api/ping/` reaches every changed statement of `get` and the responses are equal, but the merged target reads untested `CLASS_ATTR_REASON`, never verified.<br>(d) changing `ItemViewSet.extra_label` from "items" to "things" makes `GET /api/items/stats/` different (a class-attribute target can be different).<br>(e) a plain Django CBV `template_name` change targets its rows.<br>(f) a method-only edit gives no class-attribute target; a class docstring-only edit gives no target at all (no `DOC_READERS` match).<br>(g) a 5th row of one class is in `skipped` with `kind: "route"`.<br>(h, R2-1) `PingView(PingBase)`, where `PingView.get` overrides `PingBase.get` with an identical body. One edit deletes `PingView.get` and changes `PingView.permission_classes` (`DEFAULT_PERMS` → `[AllowAny]`). The deleted-handler target for `GET /api/ping/` (old handler ran; the new tree still serves the path through `PingBase.get`) is merged with the attribute target and reads untested `CLASS_ATTR_REASON`, never verified.<br>(i) the ledger `code_hash` changes when the attribute changes again. |
| T11 | Requests (D8): a `format="json"` test literal becomes a JSON body; no `Accept` header (JSON content type in the result); no generated body item. |
| T12 | Bodies (R1-4, R2-4), worker runs on `ItemViewSet` and `TagViewSet` (composed permission allows anonymous; `TagViewSet` uses `AllowAny`):<br>(a) a bodyless `POST /api/items/` gives 400 (name and price required), no `database` block;<br>(b) `{"name": "x"}` gives 400 (price missing), `validate_name` reached, no block;<br>(c) `{"name": "x", "price": "1.00"}` reaches `save()` and is untested "needs a database";<br>(d) `POST /api/tags/` with `{"label": "x"}` is blocked in `UniqueValidator` (pins the inference);<br>(e) `GET /api/items/` is "needs a database";<br>(f) a `stats` edit with the same output verifies, and with different output is different. |
| T13 | Permissions (R2-4, R3-1):<br>(a) editing `GuardedView.get` → untested "every request was answered 403 before the handler ran";<br>(b) editing `PingPermission.message` ("ping denied" → "no ping") → `GET /api/guarded/` (no authenticators) different on the 403 bodies (a class-attribute target can be different);<br>(c) the same message edit → `GET /api/guarded-default/` (default authenticators) untested "every request was answered 403 before the handler ran", since both bodies carry DRF's `NotAuthenticated` text. |
| T14 | `routed()`: `DELETE /api/items/stats/` unmatched; `OPTIONS /api/items/` routed; a new `@action` after a session re-index reads "the route is new in this edit". |
| T15a | Throttle determinism (D9 a): `ThrottledView` (`TwoPerMinute`, class `rate = "2/min"`), 4 requests to `/api/throttled/`: requests 3-4 answer 429 in every tree, both old runs agree (no non-deterministic result), and the 429 text is equal; the same results with warm workers on and off (fork-only skipif). |
| T15b | Throttle edits: a custom throttle class whose `allow_request` is edited (threshold 2 → 3) is **different** on request 3 (history builds up across requests). |
| T16 | Static (D10, R1-6, R1-7, R2-4):<br>(a) removing `router.register("items", ...)` gives one break per method per row; renaming the prefix gives breaks plus targets; a ViewSet swap gives targets only with the view note; adding `trailing_slash=False` breaks all rows;<br>(b) registrations in a loop give `drf-router-unread` and no break; a `routers.py` without `urlpatterns` still runs;<br>(c) **two routers** (`v1/urls.py`, `v2/urls.py`, included at `api/v1/` and `api/v2/` from different URLconfs) each register `"items"` to `ItemViewSet` with basenames "item-v1" and "item-v2"; removing v1's breaks only `/api/v1/items/...`;<br>(d) **empty prefix**: `register("", ItemViewSet, basename="item-root")` next to the `"items"` registration; removing it breaks the root list, detail and `stats` rows, not `/api/items/...`;<br>(e) an **imported router** (`from api.urls import router` in `shop/urls.py` with `router.register("extra", TagViewSet, basename="extra")`) is read and paired; an unresolvable receiver gives the unread note. |
| T17 | Static (D11, R1-1): removing `path("", include(router.urls))` gives per-row breaks via step 0, and a plain `path("items/", views.other)` in the same file does not claim router rows (path-mode router). |
| T17b | The same with `path("api/", include(router.urls))`. |
| T17c | R1-8: `path("", include(a.urls))` and `path("", include(b.urls))` in a literal list; removing the second breaks only b's rows (ordinal); with an opaque part (`+= extra()`) making the list partial, the same removal gives no break and a `django-urlconf-ambiguous` note. |
| T17d | R2-3 a: a root URLconf with `path("admin/", admin.site.urls)` (tuple-form list include at run time), a pattern-list tuple `path("legacy/", ([path("a/", views.hello)], "legacy", "legacy"))` (counted), a module tuple `path("mod/", ("shop.urls_mod", "mod", "mod"))` (not counted), and `path("", include(router.urls))`; removing the admin entry still breaks its rows (claimed at step 0 by ordinal, or by steps 1-4 when the counts differ); removing the router include breaks only router rows. |
| T17e | R2-3 b: `path("x/", include([path("a/", include("shop.inner_urls"))]))`; rows of `shop/inner_urls.py` have `list_include == {}`, and removing an entry from `shop/inner_urls.py` breaks its row through step 1 as today. |
| T18 | Static (D12): `@action(detail=True, methods=["post"])` → `methods=["get"]` breaks the POST row; a changed `url_path` breaks; a removed decorator breaks; a body-only edit gives none; removing `@stats.mapping.post` gives no static break (limit). |
| T19 | Regression: every existing `tests/test_django_routes.py` test passes unchanged except 7d; a plain Django project's index has `drf` `{}` and `list_include` `{}` on every row except rows under a list include. |

## 8. Acceptance criteria

1. T1-T5: the rows are as specified and deterministic across hash seeds. There are no suffix rows and no
   `WrappedAPIView`.
2. T8-T10: each target rule is pinned. Class-attribute and merged targets (deleted-handler ones included, T10h)
   never read verified, and T10 runs on routes that need no database, so the basis rule itself decides.
3. T12: the bodies' database behaviour is pinned.
4. T16-T18: static breaks use `route:django <METHOD> <path>`. Ambiguous claims never break. Every check fails open.
   T17d and T17e show that step 0 never takes a row away from today's steps 1-4 claims.
5. `lg_worker.py` imports only stdlib at import time and never imports `rest_framework`.
6. CI installs `djangorestframework==3.18.3` on 3.10, 3.12 and 3.13.
7. CLAUDE.md gets a "Sprint 7.5b" section after the build.

## 9. Limits (state them in CLAUDE.md after the build)

- **Database:** most DRF routes stay untested until a test-database mode exists.
- **Authentication:** requests are anonymous. With DRF's default authenticators, every anonymous denial carries
  the `NotAuthenticated` text, so edits to a permission's `message` or `code` read untested. A permission edit shows
  only when `has_permission` flips (R3-1).
- **Hidden view choices:**
  - `get_serializer_class()` and `get_permissions()` overrides are invisible to `refs`;
  - nested serializers are followed only through declared fields, to depth 2;
  - permission holders are followed to depth 4.
- **Class-attribute detection:**
  - it sees module constants of the same file only; constants imported from another module (a `constants.py`) are
    not followed;
  - editing `REST_FRAMEWORK` in settings (`DEFAULT_PERMISSION_CLASSES`, `DEFAULT_THROTTLE_RATES`, `PAGE_SIZE`, ...)
    changes every DRF route but gives no route target;
  - class docstrings count only when the file matches `DOC_READERS`;
  - a target never says which requests read the attribute;
  - an edit to a mixin class's attributes reaches only views whose `view_mro` has the mixin.
- **The D6 table** assumes DRF's mixin calls; projects that bypass them read "reached 0 of M".
- **Routers:**
  - third-party routers get rows but no registration check;
  - unreadable registrations give a note;
  - an ambiguous reach gives targets and a note, no break;
  - two routers that register the same prefix and viewset and are both included in one URLconf (`path("v1/",
    include(r1.urls))`, `path("v2/", include(r2.urls))`) are ambiguous. They could be told apart by comparing
    `list_include.route` with the entry that includes each router's `.urls`, but this is not built.
  - `urlpatterns = router.urls` is unreadable;
  - `@x.mapping.*` removals have no static break.
- **List-include ordinals** are used only for literal lists with matching counts.
- **Responses:**
  - format-suffix URLs are not run;
  - browsable-API HTML is compared as text.
- **Throttle timer:** the patch is defensive only.
- **Prefixed `re:` display** stays as it is for non-DRF `re_path`s.

## 10. What stays unverified, and open questions

- Nothing about DRF has been run here. The build starts by installing it, then runs T1-T19.
- Serializer internals are cited from the reviewer's reading. I did not open serializers.py.
- These points are inferences until T12 runs:
  - bodyless and missing-field bodies make no query;
  - `UniqueValidator` queries during the field loop;
  - an integer-pk `ValueError` → 404 happens before the dummy backend is reached.
- `rest_framework.throttling` import timing relative to `prepare`: from the code (§4.6), DRF is imported after
  determinism in both cold and warm processes. A project that imports DRF from `sitecustomize` was not checked.
- Django 6.0 with DRF is covered by DRF's matrix, not by our CI.
- The D16 count was checked against Wagtail v7.2 source, while the D16 run used 8.1.
