"""Run the behavioral diff for files and record what it found. Shared by PostToolUse and Stop."""
from __future__ import annotations

import re

from pathlib import Path

import lang
from guardlib import baseline, checks, intent, ledger, paths, symbols, virtual, waivers
from runner import diff as differ
from runner import live, noise


NODE_EXTS = (".ts", ".mts", ".cts", ".tsx", ".js", ".mjs", ".cjs", ".jsx")


def _node_source(rel: str) -> bool:
    """M5: a TS/JS source file the TS adapter handles; not tests, type declarations, dependencies or build output."""
    if not rel.endswith(NODE_EXTS) or rel.endswith(".d.ts"):
        return False
    parts = rel.split("/")
    if any(p in ("node_modules", "dist", "build", "coverage", "__tests__", "test", "tests", "__mocks__") for p in parts[:-1]):
        return False
    if re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", parts[-1]) or parts[-1].endswith((".config.js", ".config.ts", ".min.js")):
        return False
    import lang
    return lang.for_path(rel) is not None


def is_guarded_source(cfg, rel: str | None) -> bool:
    return bool(rel) and (rel.endswith(".py") or _node_source(rel)) and paths.in_scope(rel, cfg.scope) \
        and not rel.startswith(".legacyguard/") and not checks.is_test_path(rel) \
        and not paths.matches_any(rel, cfg.raw.get("frozen") or [])


MAX_DEPENDENTS = 8


def _sym_pair(cfg, rel: str, qualname: str):
    """(symbol in the baseline, symbol now) for a function, or None if it is not a function in both."""
    before, after = baseline.read_baseline(cfg, rel), virtual.read_current(str(Path(cfg.root) / rel))
    if before is None or after is None:
        return None
    then = next((s for s in symbols.extract(before)[0] if s.qualname == qualname), None)
    now = next((s for s in symbols.extract(after)[0] if s.qualname == qualname), None)
    if then is None or now is None or now.kind == "class":
        return None
    return then, now


def _required(params: list[dict]) -> int:
    """Parameters a call must fill: no default, not self/cls, not *args/**kwargs."""
    return sum(1 for p in params if p.get("default") is None and p["name"] not in ("self", "cls") and not p["name"].startswith("*"))


def _covered(conn, file: str, qualname: str) -> bool:
    if conn is None:
        return False
    try:
        return conn.execute("SELECT 1 FROM test_cover WHERE file=? AND qualname=? LIMIT 1", (file, qualname)).fetchone() is not None
    except Exception:  # noqa: BLE001 - an index without coverage simply ranks nothing first
        return False


def _own_hash(cfg, file: str, qualname: str) -> str | None:
    """The hash of a function's current code alone (not of what it calls), so session memory ends when it is edited."""
    text = virtual.read_current(str(Path(cfg.root) / file))
    if text is None:
        return None
    sym = next((s for s in symbols.extract(text)[0] if s.qualname == qualname), None)
    return symbols.sha(sym.node_text) if sym is not None else None


class _Buildable:
    """Static guess whether the guard can build an instance of a class, for ranking its methods (roadmap 6.5).

    The worker builds `self` from constructor calls written in the repo (examples.constructor_calls over the class's
    own file and the files the index says call it, or files naming it without an index), then from __init__ type
    hints, then with no arguments. So a class is unlikely to be built when its own __init__ has a required parameter
    with no type hint and that same search finds no call to it. A class without its own __init__ is not judged.
    Each class is judged once per check."""

    def __init__(self, root: str, conn=None):
        self.root = root
        self.conn = conn
        self._symbols: dict[str, dict] = {}
        self._classes: dict[tuple[str, str], str] = {}

    def why_not(self, file: str, qualname: str, kind: str) -> str:
        """Why the method's instance is unlikely to be built, or "" when nothing says so."""
        if kind != "method" or "." not in qualname:
            return ""
        cls = qualname.rsplit(".", 1)[0]
        if (file, cls) not in self._classes:
            self._classes[(file, cls)] = self._judge(file, cls)
        return self._classes[(file, cls)]

    def _judge(self, file: str, cls: str) -> str:
        from runner import examples
        if file not in self._symbols:
            text = virtual.read_current(str(Path(self.root) / file))
            self._symbols[file] = {s.qualname: s for s in symbols.extract(text)[0]} if text is not None else {}
        init = self._symbols[file].get(f"{cls}.__init__")
        if init is None:
            return ""
        params = init.params[1:]  # the first parameter is the instance, whatever it is called
        untyped = [p["name"] for p in params if p.get("default") is None and not p["name"].startswith("*") and not p.get("annotation")]
        if not untyped:
            return ""
        name = cls.rsplit(".", 1)[-1]
        names = [p["name"] for p in params if not p["name"].startswith("*")]
        if examples.constructor_calls(self.root, file, name, names, examples.calling_files(self.conn, name, file)):
            return ""
        return ("the guard is unlikely to build their class (its __init__ has required parameters with no type hint, "
                "and no call to the class was found in the repo)")


def skipped_note(skipped: list[dict]) -> str:
    """One line per reason for the callers (and, Sprint 7.5, routes: entries with kind "route") left out of a check,
    so none is dropped silently (roadmap 6.5)."""
    by_reason: dict[tuple[str, str], list[str]] = {}
    for s in skipped:
        by_reason.setdefault((s.get("kind") or "caller", s["reason"]), []).append(s["qualname"])
    lines = []
    for (kind, reason), names in by_reason.items():
        n = len(names)
        shown = ", ".join(names[:5]) + (f", +{n - 5} more" if n > 5 else "")
        noun = "route" if kind == "route" else "caller"
        lines.append(f"{n} {noun}{'s' if n != 1 else ''} not run: {reason} ({shown}). Nothing is known about "
                     f"{'them' if n != 1 else 'it'} from execution.")
    return "\n".join(lines)


def dependents(cfg, rel: str, changed: list[differ.Target], taken: set[str], *, memory: dict | None = None,
               skipped: list | None = None, limit: int | None = None) -> list[differ.Target]:
    """Functions that call an edited one, up to two steps away (FR-41, roadmap B7).

    An edit to a shared helper changes what its callers return, and the helper itself is often the one function that
    cannot be run. Callers are resolved through imports (guardlib/callgraph.py), not matched by name.

    Only MAX_DEPENDENTS fit, so callers likely to be callable go first (static signals only; validation run 1 lost its
    budget to methods whose instances could not be built). The order:
      1. nearer first (1 hop before 2), resolved edges before name-only ones;
      2. callers the tests run (test_cover in the index), since their inputs and instances can be harvested;
      3. plain functions before methods, which need an instance;
      4. fewer required parameters;
      5. the edited file before others, then by file and name.
    Two signals come before all of these and put a caller last (roadmap 6.5; validation run 2 lost the budget to
    youtube-dl extractor methods that never ran): first, earlier in this session it came out untested because no
    input ran to completion or its instance could not be built (`memory`, the ledger's "callers_unrunnable", valid
    while the caller's own code is unchanged); then the static guess in _Buildable. Callers past the budget (`limit`,
    at most MAX_DEPENDENTS) go into `skipped` with their reason, which skipped_note turns into the note's lines.

    A caller reached by several edges keeps its best-ranked one for `via` and the ranking. It is gated on the changed
    statements of every edited function it reaches, one or two hops away: it passes only if its inputs run all of them
    (runner/diff.py caller_gate, compare_one)."""
    from guardlib import callgraph
    from indexer import db
    if not changed:
        return []
    conn = db.connect(cfg.root) if db.exists(cfg.root) else None
    try:
        edges = []
        try:
            for t in changed:
                edges += [(e, t) for e in callgraph.callers(cfg.root, rel, t.qualname, conn, hops=2)]
        except Exception:  # noqa: BLE001 - no callers is a smaller check, never a failed one
            edges = []
        names = {t.qualname for t in changed}
        combined = symbols.sha("|".join(sorted(t.code_hash for t in changed)))
        callers: dict = {}   # (file, qualname) -> {"best": (rank, edge), "edited": [targets], "pair": (then, now), ...}
        buildable = _Buildable(cfg.root, conn)
        for e, t in edges:
            key = (e.file, e.qualname)
            if e.qualname in taken or (e.file == rel and e.qualname in names):
                continue
            if key not in callers:
                if not is_guarded_source(cfg, e.file):
                    continue
                pair = _sym_pair(cfg, e.file, e.qualname)
                if pair is None:
                    continue
                remembered = ledger.unrunnable_caller(memory, f"{e.file}::{e.qualname}", symbols.sha(pair[1].node_text))
                why = f"earlier in this session {remembered}" if remembered else ""
                static = ""
                if not why:
                    try:
                        static = buildable.why_not(e.file, e.qualname, pair[1].kind)
                    except Exception:  # noqa: BLE001 - a guess that fails puts nothing last
                        static = ""
                callers[key] = {"best": None, "edited": [], "pair": pair, "covered": _covered(conn, e.file, e.qualname),
                                "remembered": why, "static": static}
            c = callers[key]
            then, now = c["pair"]
            rank = (bool(c["remembered"]), bool(c["static"]), e.hops, e.how != "resolved", not c["covered"], now.kind == "method", _required(then.params),
                    e.file != rel, e.file, e.qualname)
            if c["best"] is None or rank < c["best"][0]:
                c["best"] = (rank, e)
            if t not in c["edited"]:
                c["edited"].append(t)
    finally:
        if conn is not None:
            conn.close()
    budget = MAX_DEPENDENTS if limit is None else max(0, min(MAX_DEPENDENTS, limit))
    ranked = sorted(callers.values(), key=lambda c: c["best"][0])
    if skipped is not None:
        if budget >= MAX_DEPENDENTS:
            over = f"over the limit of {budget} callers per edit (callers more likely to run went first)"
        elif budget == 0:
            over = f"the run's {differ.MAX_FUNCTIONS} places went to the edited functions"
        else:
            over = (f"only {budget} of the run's {differ.MAX_FUNCTIONS} places were left after the edited functions "
                    "(callers more likely to run went first)")
        for c in ranked[budget:]:
            e = c["best"][1]
            skipped.append({"file": e.file, "qualname": e.qualname, "via_file": rel,
                            "reason": c["remembered"] or c["static"] or over})
    out = []
    for c in ranked[:budget]:
        e, (then, now) = c["best"][1], c["pair"]
        callee = e.callee.rsplit(".", 1)[-1]
        out.append(differ.Target(e.file, e.qualname, now.kind, then.params, symbols.sha(now.node_text + "|calls|" + combined),
                                 source=then.node_text, via=f"calls {callee}", via_file=rel, **differ.caller_gate(c["edited"])))
    return out


# Sprint 7.5: Django routes.
MAX_ROUTES_PER_HANDLER = 4   # D5, Django only: routes per edited function
MAX_URLCONF_ROUTES = 6       # D8: routes per edited URLconf
MAX_TEST_METHODS = 3         # D4: extra methods of a default-GET function view, from literal test calls
DJANGO_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")


def _meta(cfg, key: str, default: str = "") -> str:
    from indexer import db
    if not db.exists(cfg.root):
        return default
    try:
        conn = db.connect(cfg.root)
    except Exception:  # noqa: BLE001
        return default
    try:
        return db.get_meta(conn, key, default) or default
    except Exception:  # noqa: BLE001
        return default
    finally:
        conn.close()


def django_mode(cfg) -> bool:
    """Sprint 7.5 (D1): routes are Django's when `django_settings` is set and `app` is not, or when both are set and the
    index found that the app is a Django WSGI/ASGI handler (meta route_framework = django)."""
    if not cfg.raw.get("django_settings"):
        return False
    if not cfg.raw.get("app"):
        return True
    return _meta(cfg, "route_framework") == "django"


def _routes_on(cfg) -> bool:
    return bool(cfg.raw.get("app")) or django_mode(cfg)


def _in_tree(rel: str) -> bool:
    return bool(rel) and not rel.startswith("/")


def _route_handler(cfg, file: str, qualname: str) -> dict:
    return {"module": differ.module_for(file, cfg.root)[0], "qualname": qualname} if _in_tree(file) and qualname else {}


# Sprint 7.5b (D6): which DRF rows an edited method of a view class reaches, read from DRF 3.18.3's mixins and generics.
DRF_SIX = ("list", "create", "retrieve", "update", "partial_update", "destroy")
DRF_HOOKS = {"perform_create": {"create"}, "get_success_headers": {"create"}, "perform_update": {"update", "partial_update"},
             "perform_destroy": {"destroy"}, "paginate_queryset": {"list"}, "get_paginated_response": {"list"},
             "paginator": {"list"}}
DRF_OBJECT_HOOKS = ("get_object", "check_object_permissions")


def drf_hook_filter(rows: list, method_name: str) -> list:
    """D6: rows (of classes whose MRO has the edited method) that the method can run. Rows with no `drf.action` keep the
    7.5 rule (all of them). An action name (DRF's six or one of the class's `@action`s) reaches rows of that action
    (`update` also `partial_update`); perform_* and pagination hooks reach their actions; get_object and
    check_object_permissions the detail rows; anything else every row."""
    actions = {(r.drf or {}).get("action") for r in rows if (r.drf or {}).get("action")}
    if method_name in DRF_SIX or method_name in actions:
        wanted = {method_name} | ({"partial_update"} if method_name == "update" else set())
        keep = lambda r: r.drf.get("action") in wanted  # noqa: E731
    elif method_name in DRF_HOOKS:
        keep = lambda r: r.drf.get("action") in DRF_HOOKS[method_name]  # noqa: E731
    elif method_name in DRF_OBJECT_HOOKS:
        keep = lambda r: r.drf.get("detail") is True or r.drf.get("action") in ("retrieve", "update", "partial_update", "destroy")  # noqa: E731
    else:
        return rows
    return [r for r in rows if not (r.drf or {}).get("action") or keep(r)]


def route_targets(cfg, targets: list[differ.Target], skipped: list | None = None) -> list[differ.Target]:
    """API routes whose handler is among the targets, with the requests to send (roadmap C3). Needs `app:` in the
    config (or Django mode, Sprint 7.5) and the routes table from the index.

    Sprint 7.5, Django mode: also the routes whose view class has an edited method in its recorded MRO (a hook method
    such as get_queryset or get_context_data, or a project mixin's method), gated on that method's changed statements
    (D5); a default-GET function view also gets the methods literal test calls use (D4); at most MAX_ROUTES_PER_HANDLER
    routes per edited function, the rest named in `skipped`."""
    from indexer import db
    from runner import routes_diff
    if not _routes_on(cfg) or not targets or not db.exists(cfg.root):
        return []
    django = django_mode(cfg)
    conn = db.connect(cfg.root)
    try:
        by_key = {(t.file, t.qualname): t for t in targets if t.kind != "route"}
        planned: list[tuple] = []   # (edited target, row, method, via MRO)
        own_rows = routes_diff.routes_for(conn, set(by_key))
        if django:
            own_rows = sorted(own_rows, key=routes_diff.drf_order)   # Sprint 7.5b (4.2.5); stable for plain Django rows
        for row in own_rows:
            planned.append((by_key[(row.file, row.qualname)], row, row.method, False))
        if django:
            # An edited request handler (get, post, ...) is matched by its own rows above; through the MRO it would also
            # target its class's other methods' routes, which never run it.
            edited = [t for t in by_key.values() if not t.via and "." in t.qualname
                      and t.qualname.rsplit(".", 1)[1] not in DJANGO_HTTP_METHODS]
            handled = {(row.method, row.path) for _, row, _, _ in planned}
            for t in edited:
                cls, method_name = t.qualname.rsplit(".", 1)
                all_mro = routes_diff.mro_rows(conn, {(t.file, cls)})
                # Sprint 7.5b (D6): DRF rows narrowed by what DRF's mixins call; D7: rows whose view names the class.
                mro = [row for row in drf_hook_filter(all_mro, method_name)
                       if (row.method, row.path) not in handled and (row.file, row.qualname) != (t.file, t.qualname)]
                taken = {(row.method, row.path) for row in mro}
                refs = [row for row in routes_diff.ref_rows(conn, {(t.file, cls)})
                        if (row.method, row.path) not in handled and (row.method, row.path) not in taken
                        and (row.file, row.qualname) != (t.file, t.qualname)]
                for row in sorted(mro + refs, key=routes_diff.drf_order):
                    planned.append((t, row, row.method, True))
            extra = []
            for t, row, method, via in planned:
                if row.method_source == "default":
                    for m in routes_diff.test_methods(cfg.root, row)[:MAX_TEST_METHODS]:
                        extra.append((t, row, m, via))
            planned += extra
        out: list[differ.Target] = []
        names: set[str] = set()
        per_target: dict = {}
        for h, row, method, via in planned:
            name = f"{method} {row.path}"
            if name in names:
                continue
            key = (h.file, h.qualname)
            if django and per_target.get(key, 0) >= MAX_ROUTES_PER_HANDLER:
                if skipped is not None:
                    skipped.append({"file": h.file, "qualname": name, "via_file": h.file, "kind": "route",
                                    "reason": f"over the limit of {MAX_ROUTES_PER_HANDLER} routes per edited function"})
                continue
            per_target[key] = per_target.get(key, 0) + 1
            names.add(name)
            requests = routes_diff.requests_for(cfg.root, method, row.path, routes_diff.handler_params(conn, row.file, row.qualname),
                                                row if row.django else None)
            # Sprint 7.2a: a route is judged by the changed statements its requests ran, like a caller: the handler's own
            # (its entry gate after a decorator-only edit), or, when the handler is only a caller, the edited function's.
            # A route never gets `via`: that drives caller-only logic (carving, the caller hedge, ledger "via" text).
            if via:
                gate = differ.caller_gate([h])  # D5: an edited hook or mixin method of the view class
                handler = _route_handler(cfg, row.file, row.qualname)
            elif h.via:
                gate = {"callees": list(h.callees), "callee_file": h.callee_file, "callee_new_gate": list(h.callee_new_gate),
                        "callee_old_gate": list(h.callee_old_gate), "entry_gate": h.entry_gate}
                handler = _route_handler(cfg, row.file, row.qualname)
            else:
                gate = differ.caller_gate([h]) if (h.new_gate or h.old_gate) else {"callees": [h.qualname]}
                handler = {"module": differ.module_for(row.file, cfg.root)[0], "qualname": row.qualname}
            out.append(differ.Target(row.file if not via else h.file, name, "route", [], symbols.sha(f"{name}|{h.code_hash}"),
                                     requests=requests, handler=handler, **gate))
        return out
    except Exception:  # noqa: BLE001 - a route that cannot be planned is skipped, never a failed check
        return []
    finally:
        conn.close()


URLCONF_REMOVED_NOTE = "the edit removed its entry from {rel}"
URLCONF_VIEW_NOTE = "the edited URLconf now routes it to `{view}`"
# Sprint 7.5 fix (D2, D4, D5, D12).
URLCONF_CONDITION_NOTE = ("the edit made its entry depend on `{cond}`; route runs use Django's test environment with DEBUG "
                          "off, so an entry under `settings.DEBUG` is not served there")
URLCONF_UNREAD_NOTE = ("the edited URLconf's urlpatterns in {rel} could not be read entry by entry, so this route was run "
                       "only because it belongs to that URLconf")
URLCONF_UNCLAIMED_NOTE = ("the edit changed a part of urlpatterns the guard cannot read ({expr}); this route was run because "
                          "no readable entry serves it")
URLCONF_DEBUG_SKIP = "served only when `{cond}`; route runs use Django's test environment with DEBUG off"


def _urlconf_prefix(rows, rel: str, root_urlconf_files: set[str]) -> str:
    """The display prefix the URLconf `rel` is included under ('' for the root URLconf), read from one of its own rows."""
    if rel in root_urlconf_files:
        return ""
    for r in rows:
        if r.urlconf_file == rel and r.own_pattern and r.path.endswith(r.own_pattern):
            return r.path[1:len(r.path) - len(r.own_pattern)]
    return ""


def _project_first(rows: list) -> list:
    """Rows whose handler file is in the project first, then the rest, each group in the order given."""
    return [r for r in rows if _in_tree(r.file)] + [r for r in rows if not _in_tree(r.file)]


def _debug_cond(entries) -> str:
    return next((e.condition for e in entries if e.condition), "") or "settings.DEBUG"


def urlconf_route_targets(cfg, rel: str, before: str | None, after: str | None,
                          taken: set[str] | frozenset = frozenset(), skipped: list | None = None) -> list[differ.Target]:
    """Sprint 7.5 (D8): an edit to a Django URLconf targets the baseline routes of the `urlpatterns` entries it removed
    or changed (route text, view, kwargs, name, condition): a removed or moved path answers 404 in the edited code
    (different); a view swap is compared on its responses. Rows are assigned to entries by django_urls.claim_rows (D6).
    Removed entries first, then changed ones, at most MAX_URLCONF_ROUTES. No gate (M == 0): the baseline row's handler
    must be entered in the edited code. Additions get no target.

    Sprint 7.5 fix: rows of an entry that was DEBUG-only are not run (route runs set DEBUG off) and go to `skipped`
    (D12). When an opaque part of the list changed (D4), the rows no readable entry serves are run with basis
    "unclaimed"; when the list cannot be read at all (D5), the URLconf's own rows, project handlers first, with basis
    "file". Neither basis ever passes (diff._route_verdict). When the edit removed the binding (D13), every old entry
    counts as removed, project-handler rows first."""
    from indexer import db
    from runner import django_urls, routes_diff
    if not django_mode(cfg) or before is None or after is None or before == after or not db.exists(cfg.root):
        return []
    rb, ra = django_urls.readability(before), django_urls.readability(after)
    if "syntax" in (rb, ra):
        return []   # R2-4: the edited file no longer imports; the diff reports that on its own
    conn = db.connect(cfg.root)
    try:
        rows = routes_diff.rows_from(conn, "baseline_routes")
        own = [r for r in rows if r.urlconf_file == rel and r.method != "ANY"]
        root_module = db.get_meta(conn, "django_root_urlconf", "") or ""
        is_root = bool(root_module) and any(rel == f or rel.endswith("/" + f) for f in django_urls.module_files(root_module))
        if not own and not is_root:
            return []   # not a URLconf the index knows (a root URLconf of includes only has no rows of its own)
        removed_binding = rb in ("literal", "partial") and ra == "none"
        unreadable = "unreadable" in (rb, ra)
        pairs, dynamic = django_urls.changed(before, after, missing_as_empty=removed_binding)
        prefix = _urlconf_prefix(rows, rel, {rel} if is_root else set())
        old_entries = django_urls.entries(before) or []
        claimed, unclaimed = django_urls.claim_rows(old_entries, rows, rel, prefix, is_root) if old_entries else ([], [])

        def rows_of(entry) -> list:
            for i, e in enumerate(old_entries):
                if e is entry or e == entry:
                    return claimed[i]
            return []
        chosen: list[tuple] = []   # (row, old entry, new entry, basis, skip reason)
        for old, new in pairs:
            skip = URLCONF_DEBUG_SKIP.format(cond=old.condition or "settings.DEBUG") if old.debug_only else ""
            chosen += [(r, old, new, "", skip) for r in rows_of(old)]
        if removed_binding:
            chosen = [c for c in chosen if _in_tree(c[0].file)] + [c for c in chosen if not _in_tree(c[0].file)]
        gone: list = []
        if unreadable:
            chosen += [(r, None, None, "file", "") for r in _project_first(own)]
        elif dynamic or removed_binding:
            gone = django_urls.changed_opaque(before, after, missing_as_empty=removed_binding)
            if gone:
                skip = URLCONF_DEBUG_SKIP.format(cond=_debug_cond(gone)) if all(e.debug_only for e in gone) else ""
                chosen += [(r, None, None, "unclaimed", skip) for r in _project_first(unclaimed)]
        out: list[differ.Target] = []
        names = set(taken)
        for r, old, new, basis, skip in chosen:
            name = f"{r.method} {r.path}"
            if name in names:
                continue
            names.add(name)
            if skip:
                if skipped is not None:
                    skipped.append({"file": rel, "qualname": name, "via_file": rel, "kind": "route", "reason": skip})
                continue
            if len(out) >= MAX_URLCONF_ROUTES:
                if skipped is not None:
                    skipped.append({"file": rel, "qualname": name, "via_file": rel, "kind": "route",
                                    "reason": f"over the limit of {MAX_URLCONF_ROUTES} routes per URLconf edit"})
                continue
            if basis == "file":
                text, note = "dynamic|" + symbols.sha(before) + "|" + symbols.sha(after), URLCONF_UNREAD_NOTE.format(rel=rel)
            elif basis == "unclaimed":
                expr = ", ".join(e.text for e in gone)
                text, note = "unclaimed|" + expr + "|" + symbols.sha(after), URLCONF_UNCLAIMED_NOTE.format(expr=expr)
            else:
                text = old.text + "|" + (new.text if new is not None else "removed")
                if new is not None and new.condition != old.condition:
                    text += "|" + new.condition
                notes = [URLCONF_REMOVED_NOTE.format(rel=rel) if new is None else
                         URLCONF_VIEW_NOTE.format(view=new.view_text) if new.view_text != old.view_text and not old.is_include else ""]
                if new is not None and new.condition and new.condition != old.condition:
                    notes.append(URLCONF_CONDITION_NOTE.format(cond=new.condition))
                note = "; ".join(n for n in notes if n)
            handler = _route_handler(cfg, r.file, r.qualname)
            requests = routes_diff.requests_for(cfg.root, r.method, r.path, routes_diff.handler_params(conn, r.file, r.qualname), r)
            out.append(differ.Target(rel, name, "route", [], symbols.sha(f"{name}|urlconf|{text}"), requests=requests,
                                     handler=handler, route_note=note, route_basis=basis,
                                     handler_name="" if handler else (r.qualname or "")))
        return out
    except Exception:  # noqa: BLE001 - a route that cannot be planned is skipped, never a failed check
        return []
    finally:
        conn.close()


# ---- Sprint 7.5b: DRF router registrations (D10) and class-attribute edits (D9b) ----
DRF_REG_REMOVED_NOTE = "the edit removed its registration {reg} from {rel}"
DRF_REG_VIEW_NOTE = "the edited router now routes it to `{view}`"
DRF_REG_CHANGED_NOTE = "the edit changed its registration {reg}"
DRF_ROUTER_CHANGED_NOTE = "the edit changed the router `{name}` itself"
CLASS_ATTR_NOTE = "the edit changed class attributes of `{cls}`"


def drf_router_targets(cfg, rel: str, before: str | None, after: str | None, taken: set[str] | frozenset = frozenset(),
                       skipped: list | None = None) -> list[differ.Target]:
    """Sprint 7.5b (D10, 4.5.7): the baseline routes of the `router.register(...)` calls this edit removed or changed
    (prefix, viewset, basename, condition), and of every registration of a router whose own arguments changed
    (`trailing_slash`, `use_regex_path`, the router class). Rows come from drf_routers.claim_reg_rows (ambiguous ones
    included), project handlers first, at most MAX_URLCONF_ROUTES; the rest go to `skipped`. No gate (M == 0)."""
    from indexer import db
    from runner import drf_routers, routes_diff
    if not django_mode(cfg) or before is None or after is None or before == after or ".register(" not in before \
            or not db.exists(cfg.root):
        return []
    module = drf_routers.module_of(rel)
    old, new = drf_routers.read(before, module), drf_routers.read(after, module)
    if old is None or new is None or not (old.readable and new.readable) or not old.regs:
        return []
    new = drf_routers.follow_renames(old, new)
    conn = db.connect(cfg.root)
    try:
        rows = routes_diff.rows_from(conn, "baseline_routes") or routes_diff.rows_from(conn)
        claims, _ = drf_routers.claim_reg_rows(cfg.root, rel, before, old.regs, rows)
        chosen: list[tuple] = []   # (row, note, text)
        for o, n in drf_routers.pair(old.regs, new.regs):
            if not drf_routers.changed(o, n):
                continue
            i = old.regs.index(o)
            if n is None or drf_routers.removed([o], new.regs):
                note = DRF_REG_REMOVED_NOTE.format(reg=o.text(), rel=rel)
            elif n.viewset_text != o.viewset_text:
                note = DRF_REG_VIEW_NOTE.format(view=n.viewset_text)
            else:
                note = DRF_REG_CHANGED_NOTE.format(reg=o.text())
            text = o.text() + "|" + (n.text() + "|" + n.condition if n is not None else "removed")
            chosen += [(r, note, text) for r in claims.get(i, [])]
        for rid, what in drf_routers.router_changes(old, new).items():
            name = (old.routers.get(rid) or ("", {}, rid))[2]
            note = DRF_ROUTER_CHANGED_NOTE.format(name=name)
            text = f"router|{rid}|{what}|{new.routers.get(rid)}"
            for i, reg in enumerate(old.regs):
                if reg.router_id == rid:
                    chosen += [(r, note, text) for r in claims.get(i, [])]
        chosen = [c for c in chosen if _in_tree(c[0].file)] + [c for c in chosen if not _in_tree(c[0].file)]
        out: list[differ.Target] = []
        names = set(taken)
        for r, note, text in chosen:
            name = f"{r.method} {r.path}"
            if name in names:
                continue
            names.add(name)
            if len(out) >= MAX_URLCONF_ROUTES:
                if skipped is not None:
                    skipped.append({"file": rel, "qualname": name, "via_file": rel, "kind": "route",
                                    "reason": f"over the limit of {MAX_URLCONF_ROUTES} routes per router edit"})
                continue
            handler = _route_handler(cfg, r.file, r.qualname)
            requests = routes_diff.requests_for(cfg.root, r.method, r.path, routes_diff.handler_params(conn, r.file, r.qualname), r)
            out.append(differ.Target(rel, name, "route", [], symbols.sha(f"{name}|drfrouter|{text}"), requests=requests,
                                     handler=handler, route_note=note, handler_name="" if handler else (r.qualname or "")))
        return out
    except Exception:  # noqa: BLE001 - a route that cannot be planned is skipped, never a failed check
        return []
    finally:
        conn.close()


def _changed_classes(before: str, after: str) -> dict[str, str]:
    """D9b (R1-2): {outermost class name: attribute text} for classes in both texts whose attribute statements changed
    (decorators, bases, non-def statements, nested classes such as Meta), or that read a module constant the edit
    changed. Docstrings count only when the file reads them (diff.DOC_READERS)."""
    keep = bool(differ.DOC_READERS.search(before) or differ.DOC_READERS.search(after))
    old, new = differ.class_attr_texts(before, keep), differ.class_attr_texts(after, keep)
    if old is None or new is None:
        return {}
    consts = differ._changed_constants(before, after)
    const_text = differ._module_assignments(after) if consts else {}
    out: dict[str, str] = {}
    for name in [n for n in new if n in old]:
        a, b = old[name], new[name]
        reads = sorted({c for t in b for c in differ.statement_names(t) & consts}) if consts else []
        if a == b and not reads:
            continue
        changed = [t for t in b if t not in a] + ["-" + t for t in a if t not in b]
        out[name] = "\n".join(changed + [const_text.get(c, c) for c in reads])
    return out


def class_attr_targets(cfg, rel: str, before: str | None, after: str | None, skipped: list | None = None,
                       taken: set[str] | frozenset = frozenset()) -> list[differ.Target]:
    """Sprint 7.5b (D9b, 4.2.4), Django mode: an edit to the class attributes of a class `C` (nested Meta included, or a
    same-file module constant they read) targets the routes whose view has `C` in its recorded MRO or names it through
    a DRF policy attribute (`drf.refs`): at most MAX_ROUTES_PER_HANDLER per class in the 4.2.5 order, the rest in
    `skipped`. Basis "class attribute": such a target can be different or untested, never verified. Routes already
    targeted (`taken`, route names) are always returned, for merge_class_attr, and use no slot (review round 1: the
    cap must never let an already targeted route escape the basis)."""
    from indexer import db
    from runner import routes_diff
    if not django_mode(cfg) or before is None or after is None or before == after or not db.exists(cfg.root):
        return []
    try:
        classes = _changed_classes(before, after)
    except Exception:  # noqa: BLE001
        return []
    if not classes:
        return []
    conn = db.connect(cfg.root)
    try:
        rows = [r for r in routes_diff.rows_from(conn) if r.method != "ANY"]
        out: list[differ.Target] = []
        names: set[str] = set()
        for cls, attr_text in classes.items():
            key = (rel, cls)
            hits = [r for r in rows if any(isinstance(c, list) and len(c) >= 2 and (c[0], c[1]) == key for c in r.view_mro)
                    or any(isinstance(c, list) and len(c) >= 2 and (c[0], c[1]) == key for c in (r.drf or {}).get("refs") or [])]
            hits = sorted(sorted(hits, key=lambda r: (r.method, r.path)), key=routes_diff.drf_order)
            count = 0
            for r in hits:
                name = f"{r.method} {r.path}"
                if name in names:
                    continue
                names.add(name)
                if name not in taken:
                    if count >= MAX_ROUTES_PER_HANDLER:
                        if skipped is not None:
                            skipped.append({"file": rel, "qualname": name, "via_file": rel, "kind": "route",
                                            "reason": f"over the limit of {MAX_ROUTES_PER_HANDLER} routes per edited class"})
                        continue
                    count += 1
                handler = _route_handler(cfg, r.file, r.qualname)
                requests = routes_diff.requests_for(cfg.root, r.method, r.path,
                                                    routes_diff.handler_params(conn, r.file, r.qualname), r)
                out.append(differ.Target(rel, name, "route", [], symbols.sha(f"{name}|classattr|{cls}|{attr_text}"),
                                         requests=requests, handler=handler, callees=[cls],
                                         route_basis=differ.CLASS_ATTR_BASIS, route_note=CLASS_ATTR_NOTE.format(cls=cls),
                                         handler_name="" if handler else (r.qualname or "")))
        return out
    except Exception:  # noqa: BLE001 - a route that cannot be planned is skipped, never a failed check
        return []
    finally:
        conn.close()


def merge_class_attr(targets: dict, attr: differ.Target) -> None:
    """R1-3: a class-attribute target whose route is already targeted joins that target (basis "class attribute" unless
    a URLconf basis is already set, both hashes, both notes), so it can never read verified; otherwise it is added."""
    have = targets.get(attr.qualname)
    if have is None:
        targets[attr.qualname] = attr
        return
    if have.kind != "route":
        return
    if not have.route_basis:
        have.route_basis = differ.CLASS_ATTR_BASIS
    have.code_hash = symbols.sha(have.code_hash + "|" + attr.code_hash)
    have.route_note = "; ".join(n for n in (have.route_note, attr.route_note) if n)


PREFIX_NOTE = ("the route's path was read from the decorator of {name}, so it may lack a router or blueprint prefix "
               "(the framework's own routes for the code before the edit were not available)")
URLCONF_PREFIX_NOTE = ("the route's path was read from the URLconf entry naming {name}, so it may lack an include() prefix "
                       "(the framework's own routes for the code before the edit were not available)")


def _successor(old, rows: list[tuple[str, str, str]], added: list, taken: set[str]):
    """The function added in the same file that serves one of the old handler's METHOD and path in the edited code's
    decorators (a delete plus an add that symbol_diff could not pair as a rename, because the body changed too). The
    old handler's decorator paths count as well as the index's, which may carry a prefix. Exactly one, or None."""
    from guardlib import route_decorators
    wanted = {(m, p) for m, p, _ in rows}
    for dec in old.decorators or []:
        wanted |= {(m, p) for _, m, p in route_decorators.parse(dec)}
    found = [s for s in added if s.qualname not in taken and s.kind == old.kind
             and {(m, p) for dec in (s.decorators or []) for _, m, p in route_decorators.parse(dec)} & wanted]
    return found[0] if len(found) == 1 else None


def _body_gate(before: str, sym) -> list[list[int]]:
    """The whole body of a function in the code before the edit as one statement range: reached when any request ran
    any line of it (a docstring gives no line event, so it is skipped)."""
    from runner import examples
    first = examples.entry_gate(before, sym)
    return [[first[0][0], max(first[0][0], sym.line_end)]] if first else []


def removed_route_targets(cfg, rel: str, before: str | None, after: str | None, taken: set[str] | frozenset = frozenset()) -> list[differ.Target]:
    """Sprint 7.2b: routes whose handler the edit deleted or renamed. changed_targets skips both (the old name is gone),
    and route_targets only matches the index's handlers to current targets, so without this they would get no route
    result at all.

    The old handler's METHOD and path come from old_handler_routes (baseline_routes, then routes, then the old function's
    own decorators with a prefix caveat). One route target per METHOD and path, with requests built from the old
    function's parameters, file = the handler's file:
      - renamed (symbol_diff renamed or visibility_changed, or a delete plus an add in this file whose new function's
        decorators serve one of the same METHOD and path): gated on the entry gate of the new function in the edited
        code, so a pass needs a request that ran the renamed handler. A path changed in the same edit gives 404 in the
        edited code: different. The old tree traces the old function as the handler.
      - deleted: gated on the old function's whole body in the code before the edit (callee_old_gate, judged by the old
        tree's requests), so "reached" means some request ran the old handler. Expected: old 2xx/4xx against new 404/405,
        different. When the edited code still serves the same path the same way (the handler moved to another file),
        the route passes only if the old handler ran and the responses agree.
    Routes only in the edited code get no target here: an addition is never a finding. A decorator-only edit to a
    handler that keeps its name (A4) is not a rename: route_targets handles it from the routes table as it stands."""
    from indexer import db, routes as index_routes
    from runner import examples, routes_diff
    from guardlib import symbol_diff
    if not _routes_on(cfg) or before is None or after is None:
        return []
    try:
        changes = symbol_diff.diff(before, after)
    except Exception:  # noqa: BLE001 - a file that cannot be compared gives no route targets, never a failed check
        return []
    gone = [c for c in changes if c.kind in ("deleted", "renamed", "visibility_changed") and c.before.kind != "class"]
    if not gone:
        return []
    added = [c.after for c in changes if c.kind == "added" and c.after.kind != "class"]
    conn = db.connect(cfg.root) if db.exists(cfg.root) else None
    out: list[differ.Target] = []
    seen = set(taken)
    paired: set[str] = set()
    try:
        module = differ.module_for(rel, cfg.root)[0]
        for c in gone:
            old = c.before
            rows = index_routes.old_handler_routes(conn, rel, old.qualname, old.decorators,
                                                   django_root=cfg.root if django_mode(cfg) else None)
            if not rows:
                continue
            new = c.after if c.kind != "deleted" else _successor(old, rows, added, paired)
            if new is not None:
                paired.add(new.qualname)
                entry = examples.entry_gate(after, new)
                gate = {"callees": [new.qualname], "callee_file": rel, "callee_new_gate": entry, "entry_gate": bool(entry)}
                handler, how, text = {"module": module, "qualname": new.qualname}, "renamed", old.node_text + "|" + new.node_text
            else:
                body = _body_gate(before, old)
                gate = {"callees": [old.qualname], "callee_file": rel, "callee_old_gate": body}
                handler, how, text = {}, "deleted", old.node_text
            for method, path, source in rows:
                name = f"{method} {path}"
                if name in seen:
                    continue
                seen.add(name)
                row = index_routes.old_row(conn, rel, old.qualname, method, path)
                requests = routes_diff.requests_for(cfg.root, method, path, old.params, row)
                note = (PREFIX_NOTE.format(name=old.qualname) if source == "decorator" else
                        URLCONF_PREFIX_NOTE.format(name=old.qualname) if source == "urlconf" else "")
                out.append(differ.Target(rel, name, "route", [], symbols.sha(f"{name}|{how}|{text}"), requests=requests,
                                         handler=handler, old_handler={"module": module, "qualname": old.qualname},
                                         route_note=note, **gate))
        return out
    except Exception:  # noqa: BLE001 - a route that cannot be planned is skipped, never a failed check
        return out
    finally:
        if conn is not None:
            conn.close()


def _ts_rechecks(cfg, rel: str, data: dict, own: list, before: str | None, after: str | None) -> list:
    """TS/JS functions with an open difference from this file that the edit no longer targets: run again, so that a
    revert clears the finding (the Python rule in targets_for)."""
    have = {(t.file, t.qualname) for t in own}
    out = []
    for f in data.get("findings") or []:
        if f["kind"] != "behavior_difference" or f["state"] != "open" or (f["file"], f["item"]) in have:
            continue
        if not ((f["file"] == rel and not f.get("via")) or f.get("via_file") == rel):
            continue
        adapter = lang.for_path(f["file"])
        old_text = before if f["file"] == rel else baseline.read_baseline(cfg, f["file"])
        new_text = after if f["file"] == rel else virtual.read_current(str(Path(cfg.root) / f["file"]))
        if adapter is None or old_text is None or new_text is None:
            continue
        old = {s.qualname: s for s in adapter.symbols(old_text)[0]}.get(f["item"])
        new = {s.qualname: s for s in adapter.symbols(new_text)[0]}.get(f["item"])
        if old is None or new is None or new.kind not in ("function", "method"):
            continue
        gate = differ.caller_gate([t for t in own if t.file == rel and not t.via
                                   and t.qualname in (f.get("callees") or [])]) if f.get("via") else {}
        if f.get("via") and not gate.get("callee_file"):
            gate["callee_file"] = rel
        out.append(differ.Target(f["file"], f["item"], new.kind, old.params, symbols.sha(new.node_text + "|recheck"),
                                 source=old.node_text, source_start=old.line_start, new_source=new.node_text,
                                 new_source_start=new.line_start, via=f.get("via") or "",
                                 via_file=rel if f.get("via") else "", **gate))
        have.add((f["file"], f["item"]))
    return out


def targets_for(cfg, rel: str, data: dict, skipped: list | None = None) -> list[differ.Target]:
    """Changed functions, the functions that call them, and functions with an open difference.

    A revert must be proved by running the function again, and that includes a caller whose difference came from this file.

    The run takes the first MAX_FUNCTIONS targets, so the order is: changed functions, anything with an open
    difference (never cut), routes, callers in their ranked order. Callers that do not fit are cut here rather than
    by the run, added to `skipped` (see skipped_note) and kept in the ledger (_remember_skipped)."""
    before, after = baseline.read_baseline(cfg, rel), virtual.read_current(str(Path(cfg.root) / rel))
    adapter = lang.for_path(rel)  # M1: the language adapter decides what changed; no adapter, no changed targets
    targets = {t.qualname: t for t in (adapter.changed_targets(rel, before, after) if adapter is not None else [])}
    if adapter is not None and adapter.name != "python":
        # M5: TS/JS edits are checked on their own changed functions, then on unchanged callers of edited top-level
        # functions (same file, or importing it by a relative path); routes and declarations are Python only.
        own = list(targets.values())[: differ.MAX_FUNCTIONS]
        room = differ.MAX_FUNCTIONS - len(own)
        if room > 0 and before is not None and after is not None:
            try:  # functions in other files that import a constant this edit changed
                from runner import ts_inputs
                readers = ts_inputs.constant_readers(str(cfg.root), str(baseline.baseline_dir(cfg)), rel, before, after,
                                                     {(t.file, t.qualname) for t in own}, min(room, ts_inputs.MAX_CALLERS))
            except Exception:  # noqa: BLE001 - fail open: the edited file's functions alone
                readers = []
        else:
            readers = []
        room -= len(readers)
        if room > 0 and own:
            try:
                from runner import ts_inputs
                own += ts_inputs.callers(str(cfg.root), str(baseline.baseline_dir(cfg)), rel, own,
                                         min(room, ts_inputs.MAX_CALLERS))
            except Exception:  # noqa: BLE001 - fail open: the edited functions alone
                pass
        own += [r for r in readers if (r.file, r.qualname) not in {(t.file, t.qualname) for t in own}]
        return (_ts_rechecks(cfg, rel, data, own, before, after) + own)[: differ.MAX_FUNCTIONS]
    own = list(targets)
    room = differ.MAX_FUNCTIONS - len(targets)
    extra: list[dict] = []
    deps = dependents(cfg, rel, list(targets.values()), set(targets), memory=data.get("callers_unrunnable"),
                      skipped=extra, limit=room)
    for dep in deps:
        targets[dep.qualname] = dep
    for route in route_targets(cfg, list(targets.values()), skipped=extra):
        targets[route.qualname] = route
    # Sprint 7.2b: routes of handlers this edit deleted or renamed, placed with the other routes.
    for route in removed_route_targets(cfg, rel, before, after, set(targets)):
        targets.setdefault(route.qualname, route)
    # Sprint 7.5 (D8): routes of the URLconf entries this edit removed or changed.
    for route in urlconf_route_targets(cfg, rel, before, after, set(targets), skipped=extra):
        targets.setdefault(route.qualname, route)
    # Sprint 7.5b: routes of the router registrations this edit removed or changed (D10), then class-attribute edits
    # (D9b), merged into any route already targeted (R1-3).
    for route in drf_router_targets(cfg, rel, before, after, set(targets), skipped=extra):
        targets.setdefault(route.qualname, route)
    routes_now = {q for q, t in targets.items() if t.kind == "route"}
    for route in class_attr_targets(cfg, rel, before, after, skipped=extra, taken=routes_now):
        merge_class_attr(targets, route)
    for t in targets.values():
        decl = intent.declaration_for(data, t.file, t.qualname)
        if decl and t.kind != "route":
            t.declared, t.scope = decl["examples"], decl.get("scope") or ""
    if after is not None and before is not None:
        now = {s.qualname: s for s in symbols.extract(after)[0]}
        then = {s.qualname: s for s in symbols.extract(before)[0]}
        for f in data["findings"]:
            if f["kind"] != "behavior_difference" or f["state"] != "open" or f["item"] in targets:
                continue
            q = f["item"]
            if f["file"] == rel and not f.get("via"):
                if q in now and q in then and now[q].kind != "class":
                    targets[q] = differ.Target(rel, q, now[q].kind, then[q].params, symbols.sha(now[q].node_text))
            elif f.get("via_file") == rel:
                pair = _sym_pair(cfg, f["file"], q)
                if pair is not None:
                    # Still judged by the changed statements of every edited function it reaches, while they have any.
                    wanted = set(f.get("callees") or [f["via"].split()[-1]])
                    short = {w.rsplit(".", 1)[-1] for w in wanted}
                    edited = [t for t in targets.values() if t.file == rel and not t.via
                              and (t.qualname in wanted or (not f.get("callees") and t.qualname.rsplit(".", 1)[-1] in short))]
                    gate = differ.caller_gate(edited)
                    targets[q] = differ.Target(f["file"], q, pair[1].kind, pair[0].params, symbols.sha(pair[1].node_text + "|recheck"),
                                               via=f["via"], via_file=rel, **gate)
    dep_order = {d.qualname: i for i, d in enumerate(deps)}
    # Anything with an open difference is re-run, whoever added it: a revert can only clear it by running it again.
    open_diffs = {(f["file"], f["item"]) for f in data["findings"] if f["kind"] == "behavior_difference" and f["state"] == "open"}

    def place(t):
        if t.qualname in own:
            return (0, 0, t.qualname)
        if (t.file, t.qualname) in open_diffs:
            return (1, 0, t.qualname)
        if t.kind == "route":
            return (2, 0, t.qualname)
        if t.qualname in dep_order:
            return (3, dep_order[t.qualname], t.qualname)
        return (1, 0, t.qualname)
    ordered = sorted(targets.values(), key=place)
    if len(ordered) > differ.MAX_FUNCTIONS:
        # Re-checks and routes pushed some ranked callers past the run's limit: name them rather than drop them silently.
        for t in ordered[differ.MAX_FUNCTIONS:]:
            if place(t)[0] == 3:
                extra.append({"file": t.file, "qualname": t.qualname, "via_file": rel,
                              "reason": f"the run's {differ.MAX_FUNCTIONS} places went to the edited functions, open differences "
                                        "and routes, and to callers more likely to run"})
        ordered = [t for i, t in enumerate(ordered) if i < differ.MAX_FUNCTIONS or place(t)[0] != 3]
    kept = {(t.file, t.qualname) for t in ordered}
    extra[:] = [s for s in extra if (s["file"], s["qualname"]) not in kept]
    _remember_skipped(data, extra)
    if skipped is not None:
        skipped.extend(extra)
    return ordered


def _remember_skipped(data: dict, skipped: list[dict]) -> None:
    """Callers left out of a check stay in the ledger as "callers_skipped" {file::qualname: {reason, via_file}}
    until a later check runs them (record removes them), for the Stop report and session map (roadmap 6.5).
    They are not written into "callers_run": the session map reads every entry there as "tried, could not be run".
    Sprint 7.5: a route left out (kind "route") is kept there with its kind, so the report names it as a route and
    the session map, which draws callers only, leaves it out."""
    store = data.setdefault("callers_skipped", {})
    for s in skipped:
        store[f"{s['file']}::{s['qualname']}"] = {"reason": s["reason"][:200], "via_file": s["via_file"],
                                                  **({"kind": s["kind"]} if s.get("kind") else {})}


def prune_skipped(data: dict, changed: list[str]) -> None:
    """At Stop: forget skipped callers whose edited file no longer differs from the baseline (the edit was undone),
    so the report does not list callers of code that is no longer changed."""
    store = data.get("callers_skipped") or {}
    still = set(changed)
    for key in [k for k, s in store.items() if s.get("via_file") not in still]:
        store.pop(key, None)


def _record_slowdown(cfg, data: dict, r, via: dict, wake: list) -> None:
    # Task 6.6: its own finding kind, never a behavior difference. It wakes Claude in guarded and strict mode only,
    # and nothing blocks on it.
    evidence = "; ".join(differ.slowdown_text(s) for s in r.slowdowns[:differ.MAX_SHOWN]) or r.reason
    waived = waivers.is_waived(cfg, "slowdown", r.file, r.qualname, r.code_hash)
    f, new = ledger.add_finding(data, kind="slowdown", status=ledger.SLOWDOWN, source="diff", subject=r.subject, file=r.file, item=r.qualname,
                                evidence=evidence, code_hash=r.code_hash, state="waived" if waived else "open",
                                extra={"slowdowns": r.slowdowns[:differ.MAX_SHOWN], "inputs_compared": r.inputs_compared, **via}, reopen=True)
    for old in data["findings"]:
        if old is not f and old["file"] == r.file and old["item"] == r.qualname and (
                old["kind"] in ("verified", "untested") or (old["kind"] == "slowdown" and old["state"] == "open")):
            old["state"] = "superseded"
    if new and f["state"] == "open" and cfg.mode in ("guarded", "strict"):
        wake.append((f, r))


def record(cfg, data: dict, results: list[differ.Result]) -> list[tuple[dict, differ.Result]]:
    """Add findings to the ledger. Returns new, unwaived differences (and, in guarded or strict mode, new slowdowns):
    the ones that may wake Claude."""
    wake: list[tuple[dict, differ.Result]] = []
    # A caller two steps away is quiet when the caller between it and the edit already shows the difference.
    edited = {r.qualname.rsplit(".", 1)[-1]: r.status for r in results if r.via}
    edited.update({r.qualname.rsplit(".", 1)[-1]: r.status for r in results if not r.via})
    for r in results:
        # Any result for a function means it was tried this time, as a caller or as an edited function.
        (data.get("callers_skipped") or {}).pop(f"{r.file}::{r.qualname}", None)
        via = {"via": r.via, "via_file": r.via_file, **({"callees": r.callees} if r.callees else {})} if r.via else {}
        if r.via:
            # What happened to each caller is kept for the session map, whether or not it becomes a finding.
            outcome = {differ.DONE: "agree", differ.DIFFERENT: "differ", differ.BROKEN: "differ", differ.SLOWDOWN: "slow"}.get(r.status, "not_run")
            data.setdefault("callers_run", {})[f"{r.file}::{r.qualname}"] = {
                "status": outcome, "inputs": r.inputs_compared, "via": r.via, "reason": (r.reason or "")[:160],
                "statements": [r.statements_reached, r.statements_total],
                "example": (f"{r.differences[0]['call']} gave {r.differences[0]['before']} before and {r.differences[0]['after']} after"
                            if r.differences else differ.slowdown_text(r.slowdowns[0]) if r.status == differ.SLOWDOWN and r.slowdowns else "")[:300]}
            # Remembered so later edits in this session rank it last (dependents, roadmap 6.5).
            try:
                ledger.note_caller_outcome(data, f"{r.file}::{r.qualname}", _own_hash(cfg, r.file, r.qualname),
                                           r.status == differ.UNTESTED and getattr(r, "baseline_unrunnable", False), r.reason or "")
            except Exception:  # noqa: BLE001 - memory is a ranking hint; losing it never fails the record
                pass
            # A caller is in the report only when it shows something the edited function's own result does not.
            # Its agreement on a few inputs says little while the function it calls is known to differ or went
            # unchecked, and a second finding for a break already reported at its source is noise.
            was_open = any(f["kind"] == "behavior_difference" and f["file"] == r.file and f["item"] == r.qualname and f["state"] == "open"
                           for f in data["findings"])
            # The function `via` names (for a caller two steps away, the caller in between) and every edited function
            # the caller reaches: a difference already reported at any of them makes the caller's own finding noise.
            callees = list(dict.fromkeys([r.via.split()[-1]] + [c.rsplit(".", 1)[-1] for c in r.callees]))
            statuses = [edited.get(c) for c in callees]
            source_status = next((s for s in statuses if s in (differ.DIFFERENT, differ.BROKEN)), None)
            if source_status is None and any(f["kind"] == "behavior_difference" and f["state"] == "open" and not f.get("via") and f["file"] == r.via_file
                                             and f["item"].rsplit(".", 1)[-1] in callees for f in data["findings"]):
                # At Stop only the callers may be re-run; the edited function's own open difference is already in the ledger.
                source_status = differ.DIFFERENT
            if r.status == differ.UNTESTED:
                continue
            if r.status == differ.DONE and not was_open:
                continue
            if r.status in (differ.DIFFERENT, differ.BROKEN) and source_status in (differ.DIFFERENT, differ.BROKEN):
                continue
            if r.status == differ.SLOWDOWN and (source_status or differ.SLOWDOWN in statuses):
                continue  # the edited function's own result already shows it
        if r.status == differ.SLOWDOWN:
            _record_slowdown(cfg, data, r, via, wake)
        elif r.status in (differ.DIFFERENT, differ.BROKEN):
            status = ledger.DIFFERENCE if r.status == differ.DIFFERENT else ledger.FAILURE
            shown = [{k: d[k] for k in ("call", "before", "after", "source")} for d in r.differences[:differ.MAX_SHOWN]]
            evidence = "; ".join(f"{d['call']} before {d['before']} after {d['after']}" for d in shown) or r.reason
            waived = waivers.is_waived(cfg, "behavior_difference", r.file, r.qualname, r.code_hash)
            # A declared change (declare_change) whose examples all hold is recorded as intended, and so are callers
            # whose difference comes from a declared function. A declared example that fails always wakes Claude.
            decl = intent.declaration_for(data, r.file, r.qualname)
            callee_decl = None
            if r.via:
                callee = r.via.split()[-1]
                callee_decl = next((d for k, d in (data.get("declarations") or {}).items()
                                    if k.startswith(f"{r.via_file}::") and k.rsplit("::", 1)[1].rsplit(".", 1)[-1] == callee), None)
            # A declaration with a scope covers only differences judged to lie inside that very scope; one stored while
            # this check was running has judged nothing yet.
            scope = (decl or {}).get("scope") or ""
            covered = decl is not None and (not scope or (r.scope == scope and r.scope_only))
            intended = not r.declared_failures and (covered or callee_decl is not None)
            if r.declared_failures:
                evidence = "; ".join(f"{d['call']} declared {d['expected']} got {d['got']}" for d in r.declared_failures[:differ.MAX_SHOWN])
            if r.unreached_note:
                evidence += f". {r.unreached_note}"
            if r.placeholder_note:
                evidence += f". {r.placeholder_note}"
            if getattr(r, "clock_note", ""):
                evidence += f". {r.clock_note}"
            if getattr(r, "feedback_only", False):
                evidence += f". {differ.FEEDBACK_ONLY_TEXT}"
            if r.scope_note:
                evidence += f". {r.scope_note}"
            elif scope and r.scope != scope and not intended:
                evidence += f". The change was declared for calls where `{scope}` while this check ran, so that scope was not applied to it"
            if intended and not covered and callee_decl.get("scope"):
                evidence += (f". The change was declared in {callee} for calls where `{callee_decl['scope']}`; that scope is about "
                             f"{callee}'s arguments and was not applied to this caller")
            state = "waived" if waived else "intended" if intended else "open"
            extra = {"counterexamples": r.differences[:differ.MAX_SHOWN], "inputs_compared": r.inputs_compared,
                     "statements": [r.statements_reached, r.statements_total], **via}
            if r.self_placeholder and r.placeholder_note:
                extra["placeholder_self"] = r.self_placeholder
            if getattr(r, "feedback_only", False):
                extra["feedback_only"] = True  # Task 6.8e: still a finding (CI fails as for other edit guesses), hedged
            if r.carved_captured or r.carved_unstored:
                extra["carved"] = {"captured": r.carved_captured, "added": r.carved_added, "replayed": r.carved_replayed,
                                   "already": r.carved_already, "unstored": r.carved_unstored}
            if intended:
                extra["intent"] = (decl if covered else callee_decl)["description"]
            if r.scope:
                extra["scope"], extra["scope_note"] = r.scope, r.scope_note
            if r.declared_failures:
                extra["declared_failures"] = r.declared_failures[:differ.MAX_SHOWN]
            f, new = ledger.add_finding(data, kind="behavior_difference", status=status, source="diff", subject=r.subject, file=r.file, item=r.qualname, evidence=evidence,
                                        code_hash=r.code_hash, state=state, extra=extra, reopen=True)
            if not new and r.scope and r.scope == scope and f["state"] in ("open", "intended"):
                # The same code judged under a scope declared since: the finding takes this judgement, and one that was
                # intended and no longer is counts as new.
                new = f["state"] == "intended" and state == "open"
                if new:
                    data["stop_blocked_for"] = [i for i in data.get("stop_blocked_for") or [] if i != f["id"]]
                f.update({"evidence": evidence, "state": state, **extra})
            for old in data["findings"]:
                if old is not f and old["kind"] == "behavior_difference" and old["file"] == r.file and old["item"] == r.qualname and old["state"] == "open":
                    old["state"] = "superseded"
            for old in data["findings"]:
                if old["kind"] in ("verified", "untested") and old["file"] == r.file and old["item"] == r.qualname:
                    old["state"] = "superseded"
            if new and state == "open":
                wake.append((f, r))
            slow = differ.slowdown_outside(r)
            if slow is not None:
                _record_slowdown(cfg, data, slow, via, wake)
            elif r.scope_only:
                for old in data["findings"]:
                    if old["kind"] == "slowdown" and old["state"] == "open" and old["file"] == r.file and old["item"] == r.qualname:
                        old["state"] = "resolved"
        elif r.status == differ.DONE:
            for old in data["findings"]:
                if old["file"] == r.file and old["item"] == r.qualname and old["kind"] in ("behavior_difference", "slowdown", "untested", "verified") and old["state"] in ("open", "recorded"):
                    old["state"] = "resolved" if old["kind"] in ("behavior_difference", "slowdown") else "superseded"
            f, new = ledger.add_finding(data, kind="verified", status=ledger.VERIFIED, source="diff", subject=r.subject, file=r.file, item=r.qualname,
                                        evidence=f"{r.inputs_compared} inputs compared, {r.inputs_completed} returned a value" +
                                                 (f", {r.dropped_nondeterministic} dropped as non-deterministic" +
                                                  (f" ({noise.summary(r.nondeterministic_detail, 2)})" if getattr(r, "nondeterministic_detail", None) else "")
                                                  if r.dropped_nondeterministic else "") +
                                                 (f"; {differ.reached_text(r)}" + (f" of {differ.callee_names(r.callees)}" if r.via and r.callees else "")
                                                  if r.statements_total else "") +
                                                 (f" ({r.feedback_reached} of them only by {r.feedback_tried} second-pass inputs aimed at "
                                                  "the conditions around them)" if getattr(r, "feedback_reached", 0) else "") +
                                                 (f"; {differ.confidence_text(r)}" if r.mutants_total else "") +
                                                 (f"; {differ.assurance_text(r)}" if differ.assurance_text(r) else "") +
                                                 (f"; {differ.carved_text(r)}" if differ.carved_text(r) else "") +
                                                 (f"; {live.text(r)}" if getattr(r, "live_calls", 0) else "") +
                                                 (f"; {differ.placeholder_text(r)}" if r.placeholder_inputs else "") +
                                                 (f"; {differ.overlooked_text(r)}" if getattr(r, "overlooked", None) else "") +
                                                 (f"; {r.scope_note}" if getattr(r, "scope_note", "") else "") +
                                                 (f"; {r.reason}" if getattr(r, "route", False) and r.reason else ""),
                                        code_hash=r.code_hash, state="recorded",
                                        extra={"inputs_compared": r.inputs_compared, "mutants": [r.mutants_killed, r.mutants_total],
                                               "statements": [r.statements_reached, r.statements_total],
                                               "strength": getattr(r, "strength", "") or "weak",
                                               "verdict": getattr(r, "verdict", "") or "verified(weak)",
                                               "assurance": getattr(r, "assurance", None) or {}, **via})
            if not new:
                f["state"] = "recorded"
                if getattr(r, "scope_note", "") and r.scope_note not in f["evidence"]:
                    f["evidence"] += f"; {r.scope_note}"
        else:
            for old in data["findings"]:
                if old["file"] == r.file and old["item"] == r.qualname and old["kind"] in ("verified", "untested") and old["state"] == "recorded":
                    old["state"] = "superseded"
            f, new = ledger.add_finding(data, kind="untested", status=ledger.UNTESTED, source="diff", subject=r.subject, file=r.file, item=r.qualname,
                                        evidence=(f"untested because it {r.reason}" if r.reason.startswith(("needs", "writes", "starts")) else
                                                  f"untested because: {r.reason}") + (f"; {r.scope_note}" if getattr(r, "scope_note", "") else ""),
                                        code_hash=r.code_hash, state="recorded")
            if not new:
                f["state"] = "recorded"
    return wake


def record_isolation(data: dict) -> None:
    """What isolated the last check's processes, for the session report (Task 7.4): the OS sandbox and the working
    folders. Left as it was when nothing ran."""
    from runner import os_sandbox, scratch
    cwd = scratch.describe()
    if cwd != "not used":
        data["isolation"] = {"os_sandbox": os_sandbox.describe(), "cwd": cwd}


def open_regressions(data: dict, rel: str) -> list[str]:
    """Tests with an open regression that an edit of this file caused: run again after every edit of it, or undoing the
    edit (which leaves no changed function to pick tests by) would never clear them."""
    return [f["item"] for f in data.get("findings") or [] if f["kind"] == "test_regression" and f["state"] == "open" and f.get("edited_file") == rel]


def affected_tests(cfg, rel: str, targets: list[differ.Target], code_hash: str | None) -> list[str]:
    """Run the project's tests that reach the changed functions, and those this file already broke, on the baseline and on
    the edited code, record regressions, and return the wake texts for new ones (roadmap C4). Without targets it only
    clears. Returns [] when there is no coverage map."""
    from indexer import db
    from runner import affected_tests as at
    s = at.settings(cfg)
    node_side = rel.endswith(NODE_EXTS)  # M5: node:test, vitest and jest files, picked by their imports (no coverage map needed)
    if not s["enabled"] or not (node_side or db.exists(cfg.root)):
        return []
    with ledger.locked(cfg.state_dir) as data:
        cache = dict(data.get("old_test_results") or {})
        again = open_regressions(data, rel)
    if not targets:
        picked = []
    elif node_side:
        from runner import node_tests
        picked = node_tests.select(str(cfg.root), rel, [t.qualname for t in targets])
    else:
        conn = db.connect(cfg.root)
        try:
            picked = at.select(conn, cfg.root, [(t.file, t.qualname) for t in targets], int(s["max_tests"]))
        finally:
            conn.close()
    picked = list(dict.fromkeys([(n.split("::", 1)[0] if node_side else n) for n in again] + picked))
    if not picked:
        return []
    if node_side:
        regressions, cache, new = node_tests.compare(cfg, str(baseline.baseline_dir(cfg)), str(cfg.root), picked, cache,
                                                     float(s["timeout_s"]))
        nodeids = list(new)
    else:
        nodeids = picked
        regressions, cache, new = at.compare(cfg, str(baseline.baseline_dir(cfg)), cfg.root, nodeids, cache)
    reaches = sorted({t.qualname for t in targets})
    code = sorted(t.code_hash for t in targets)  # what the check looked at: a comment elsewhere in the file changes only code_hash
    wakes: list[str] = []
    with ledger.locked(cfg.state_dir) as data:
        data["old_test_results"] = cache
        failing = {r["nodeid"] for r in regressions}
        for f in data["findings"]:
            if f["kind"] == "test_regression" and f["state"] == "open" and f["item"] in nodeids and f["item"] not in failing \
                    and (new.get(f["item"]) or {}).get("outcome") == "passed":
                f["state"] = "resolved"
        for r in regressions if targets else []:
            test_file = r["nodeid"].split("::", 1)[0]
            same = next((f for f in data["findings"] if f["kind"] == "test_regression" and f["item"] == r["nodeid"] and f["state"] == "open"
                         and f.get("code") == code), None)
            if same:  # already said about this very code; a waiver must still name the file as it is now
                same.update({"code_hash": code_hash, "key": f"test_regression|{test_file}|{r['nodeid']}|{code_hash}"})
                continue
            waived = waivers.is_waived(cfg, "test_regression", test_file, r["nodeid"], code_hash)
            f, is_new = ledger.add_finding(data, kind="test_regression", status=ledger.FAILURE, source="tests", subject=r["nodeid"], file=test_file,
                                           item=r["nodeid"], evidence=(r["message"].splitlines() or ["the test fails"])[0][:300], code_hash=code_hash,
                                           state="waived" if waived else "open", extra={"reaches": reaches, "edited_file": rel, "code": code}, reopen=True)
            for old in data["findings"]:
                if old is not f and old["kind"] == "test_regression" and old["item"] == r["nodeid"] and old["state"] == "open":
                    old["state"] = "superseded"
            if is_new and not waived:
                text = at.format_wake(r, f["id"], reaches)
                if node_side:  # picked by imports: whether the test runs these functions is not known
                    text = text.replace(f"The test runs {', '.join(reaches[:4])}, which changed this session.",
                                        f"The test imports {rel}, where {', '.join(reaches[:4])} changed this session.")
                wakes.append(text)
        if wakes:
            data["wakeups"] += 1
    return wakes
