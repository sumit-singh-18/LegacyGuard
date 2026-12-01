"""Contract and test-integrity checks: pure functions comparing a file before and after (FR-12 step 4, FR-17)."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from guardlib import contracts_parse as cp
from guardlib import route_decorators, symbols
from guardlib.symbol_diff import diff as symbol_diff

DEPENDENCY_DEFAULT = re.compile(r"\b(Depends|Security|BackgroundTasks)\b")


@dataclass
class Break:
    kind: str       # http, db, messages, test
    item: str       # stable identity of what broke
    subject: str    # short description for people
    source: str     # schema, routes, tests
    contract: str   # file that defines the contract
    line: int | None = None  # 1-based line in the contract file, when known (squawk, Sprint 7.6 Part C)

    def text(self) -> str:
        return f"{self.subject} ({self.contract})"


def is_test_path(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    return name.endswith(".py") and ("tests" in parts[:-1] or "test" in parts[:-1] or name.startswith("test_") or name.endswith("_test.py"))


def is_under(rel: str, folder: str | None) -> bool:
    return bool(folder) and (rel == folder.rstrip("/") or rel.startswith(folder.rstrip("/") + "/"))


def _compare(before: dict[str, str], after: dict[str, str]) -> tuple[list[str], list[tuple[str, str, str]]]:
    removed = sorted(set(before) - set(after))
    retyped = sorted((k, before[k], after[k]) for k in set(before) & set(after) if before[k] != after[k])
    return removed, retyped


def _http_breaks(rel: str, a: dict[str, str], b: dict[str, str]) -> list[Break]:
    removed, retyped = _compare(a, b)
    out = []
    for item in removed:
        label, _, rest = item.partition(":")
        word = {"route": "route removed", "param": "parameter removed or renamed", "field": "response field dropped"}[label]
        out.append(Break("http", item, f"{word}: {rest}", "schema", rel))
    out += [Break("http", f"{i}|retype", f"field retyped: {i.split(':', 1)[1]} {x} to {y}", "schema", rel) for i, x, y in retyped if not i.startswith("route:")]
    return out


TOOL_NOTE_KIND = {"missing": "oasdiff", "refused": "oasdiff-refused", "failed": "oasdiff-failed", "timeout": "oasdiff-timeout"}
SLOW_NOTE = ("LegacyGuard: oasdiff took longer than {t} s here twice in a row; the pre-edit check now uses the built-in "
             "parser, and the Stop audit still runs oasdiff.")


def _oasdiff_breaks(rel: str, before: str, after: str, tools, specs) -> list[Break] | None:
    """Breaks from oasdiff, or None to keep the parser's (with a note in tools.notes saying why)."""
    from guardlib import contract_tools
    if not before.strip():
        return None  # a new contract file: nothing to diff, no note
    if not tools.allow_oasdiff:
        tools.notes.append(("oasdiff-slow", SLOW_NOTE.format(t=tools.timeout)))
        return None
    res = contract_tools.oasdiff_breaking(tools.cfg, rel, before, after, tools.trees, tools.timeout, specs=specs, pre_edit=tools.pre_edit)
    if isinstance(res, contract_tools.Refusal):
        if res.kind in TOOL_NOTE_KIND and res.reason:
            tools.notes.append((TOOL_NOTE_KIND[res.kind], "LegacyGuard: " + res.reason))
        return None
    out = []
    for change in res.errs:
        item, subject = contract_tools.break_fields(rel, change)
        out.append(Break("http", item, subject, "oasdiff", rel))
    if res.warns:
        n = len(res.warns)
        texts = "; ".join(w.get("text") or w.get("id") or "?" for w in res.warns[:3])
        tools.notes.append((None, f"LegacyGuard: oasdiff also reports {n} possible breaking change{'s' if n != 1 else ''} it cannot confirm "
                                  f"in {rel}: {texts}."))
    return out


def check_http_file(rel: str, before: str, after: str, tools=None) -> list[Break]:
    """OpenAPI contract changes. tools (contract_tools.ToolContext) lets oasdiff replace the parser's result for this
    file; any failure of the tool path falls back to the parser with a note. tools=None: the parser alone."""
    if tools is None:
        try:
            a, b = cp.http_items(before), cp.http_items(after)
        except Exception:  # noqa: BLE001 - a broken YAML edit: Claude's next step will reveal it; never block on our parse
            return []
        return _http_breaks(rel, a, b)
    try:
        import yaml
        a_spec, b_spec = yaml.safe_load(before) or {}, yaml.safe_load(after) or {}
        a, b = cp.http_items_from(a_spec), cp.http_items_from(b_spec)
    except Exception:  # noqa: BLE001 - as above; the tool is not run on a spec the parser cannot read either
        return []
    parsed = _http_breaks(rel, a, b)
    try:
        found = _oasdiff_breaks(rel, before, after, tools, (a_spec, b_spec))
    except Exception as exc:  # noqa: BLE001 - hooks fail open: the parser's result stands
        tools.notes.append(("oasdiff-failed", f"LegacyGuard: oasdiff step failed: {type(exc).__name__}; the built-in parser was used."))
        return parsed
    return parsed if found is None else found


SQUAWK_NOTE_KIND = {"missing": "squawk", "failed": "squawk-failed", "unstartable": "squawk-failed",
                    "timeout": "squawk-timeout", "parse": "squawk-parse"}
SQUAWK_SLOW_NOTE = ("LegacyGuard: squawk took longer than {t:g} s here twice in a row; the pre-edit check now uses the "
                    "built-in patterns, and the Stop audit still runs squawk.")
SQUAWK_STOPPED_NOTE = ("LegacyGuard: squawk timed out or could not start on {rel}, so it was not run on the remaining SQL "
                       "migrations of this run; the built-in patterns were used for them.")
# squawk rules the regexes in contracts_parse already cover, with the regex label (D2 a: the regex item stands)
SQUAWK_OVERLAP = {"ban-drop-column": "column dropped", "renaming-column": "column renamed", "ban-drop-table": "table dropped",
                  "changing-column-type": "column retyped", "renaming-table": "table renamed"}


def _squawk_unchecked(state: dict, rel: str, kind: str) -> None:
    state.setdefault("squawk_unchecked", set()).add(rel)
    state.setdefault("squawk_unchecked_kind", {})[rel] = kind


def _squawk_breaks(rel: str, before: str, after: str, tools, new_statements: dict, sqlite_items: list[str]) -> list[Break]:
    """Sprint 7.6 Part C: squawk's breaking rules on one .sql migration, new in this edit, as Breaks that add to the
    regex and SQLite items (D2 a). [] on any refusal, with a note in tools.notes and rel marked unchecked in tools.state.
    Locking and run-time risks are one note (kind None) per file; ignored and unknown rules give nothing."""
    from guardlib import contract_tools
    state = tools.state if tools.state is not None else {}
    if state.get("squawk_stopped"):  # time rule: one timeout or failed start per run
        _squawk_unchecked(state, rel, "stopped")
        if not state.get("squawk_stopped_noted"):
            state["squawk_stopped_noted"] = True
            tools.notes.append(("squawk-stopped", SQUAWK_STOPPED_NOTE.format(rel=state["squawk_stopped"])))
        return []
    if not tools.allow_squawk:
        tools.notes.append(("squawk-slow", SQUAWK_SLOW_NOTE.format(t=tools.timeout)))
        _squawk_unchecked(state, rel, "slow")
        return []
    res = contract_tools.squawk_lint(tools.cfg, rel, before, after, tools.timeout, pre_edit=tools.pre_edit)
    _, config_note = contract_tools.squawk_pg_version(tools.cfg)
    if config_note and not (isinstance(res, contract_tools.Refusal) and res.kind in ("off", "missing")):
        tools.notes.append(("squawk-config", config_note))  # only when squawk was found (and so could use the value)
    if isinstance(res, contract_tools.Refusal):
        if res.kind in SQUAWK_NOTE_KIND and res.reason:
            tools.notes.append((SQUAWK_NOTE_KIND[res.kind], "LegacyGuard: " + res.reason))
        _squawk_unchecked(state, rel, res.kind)
        if res.kind in ("timeout", "unstartable"):
            state["squawk_stopped"] = rel
        return []
    items, unknown = contract_tools.squawk_items(before, after, res)
    contract_tools.record_unknown_rules(tools.cfg, unknown)
    spans = {k: v for k, v in cp.dangerous_statement_spans(contract_tools.prepare(after)).items() if k in new_statements}
    out, risks = [], []
    for it in items:
        if it.cls == "risk":
            risks.append(it)
        if it.cls != "break":
            continue
        label = SQUAWK_OVERLAP.get(it.rule)
        lo, hi = it.span
        if label and any(k.split(":", 1)[0] == label and any(lo <= o < hi for o in offs) for k, offs in spans.items()):
            continue  # the regex item for this statement stands
        if it.rule in ("ban-drop-column", "renaming-column") and any(
                all(re.search(rf"\b{re.escape(part)}\b", it.window, re.I) for part in col.split(":", 1)[1].split(".", 1))
                for col in sqlite_items):
            continue  # `ALTER TABLE t DROP c`: the SQLite item column:t.c names table and column
        subject = f"{it.message} (squawk {it.rule}, line {it.line}): {it.window[:80]}"
        out.append(Break("db", it.key, subject, "squawk", rel, line=it.line))
    if risks:
        n = len(risks)
        listed = "; ".join(f"{r.rule} (line {r.line})" for r in risks[:3]) + (f"; +{n - 3} more" if n > 3 else "")
        tools.notes.append((None, f"LegacyGuard: squawk also reports {n} locking or run-time risk{'s' if n != 1 else ''} "
                                  f"in {rel}: {listed}."))
    return out


def check_migration(rel: str, folder_scripts_before: list[str], folder_scripts_after: list[str], before: str, after: str,
                    tools=None) -> list[Break]:
    """Dangerous statements (regex items stmt:<label>:<name>) and, when the folder's scripts run in SQLite, dropped or
    retyped columns. tools (contract_tools.ToolContext, .sql files under contracts.db only) adds squawk's breaks."""
    out: dict[str, Break] = {}
    new_statements = {k: v for k, v in cp.dangerous_statements(after).items() if k not in cp.dangerous_statements(before)}
    for item, label in new_statements.items():
        out[f"stmt:{item}"] = Break("db", f"stmt:{item}", f"{label}: {item.split(':', 1)[1]} in a migration", "schema", rel)
    a, b = cp.sql_schema(folder_scripts_before), cp.sql_schema(folder_scripts_after)
    sqlite_items: list[str] = []
    if a is not None and b is not None:
        removed, retyped = _compare(a, b)
        for item in removed:
            col = item.split(":", 1)[1]
            if not any(col.split(".")[-1] == k.split(":", 1)[1] for k in new_statements):
                out[item] = Break("db", item, f"column dropped: {col}", "schema", rel)
                sqlite_items.append(item)
        for item, x, y in retyped:
            out[f"{item}|retype"] = Break("db", f"{item}|retype", f"column retyped: {item.split(':', 1)[1]} {x} to {y}", "schema", rel)
    if tools is not None and rel.endswith(".sql"):
        try:
            for brk in _squawk_breaks(rel, before, after, tools, new_statements, sqlite_items):
                out.setdefault(brk.item, brk)
        except Exception as exc:  # noqa: BLE001 - hooks fail open: the regex and SQLite items stand
            tools.notes.append(("squawk-failed", f"LegacyGuard: squawk step failed: {type(exc).__name__}; the built-in "
                                                 "patterns were used."))
            _squawk_unchecked(tools.state if tools.state is not None else {}, rel, "failed")
    return list(out.values())


def check_event_schema(rel: str, before: str, after: str) -> list[Break]:
    stem = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    removed, retyped = _compare(cp.event_items(stem, before), cp.event_items(stem, after))
    out = [Break("messages", i, f"event field removed: {i.split(':', 1)[1]}", "schema", rel) for i in removed]
    out += [Break("messages", f"{i}|retype", f"event field retyped: {i.split(':', 1)[1]} {x} to {y}", "schema", rel) for i, x, y in retyped]
    return out


def _routes_of(defs) -> dict[str, tuple[str, str]]:
    """{route id: (handler qualname, path)} from decorators."""
    out = {}
    for s in defs:
        for dec in s.decorators:
            for owner, method, path in route_decorators.parse(dec):
                out[f"{owner} {method} {path}"] = (s.qualname, path)
    return out


def _class_fields(sym: symbols.Symbol) -> dict[str, str]:
    """Annotated fields of a class, from its own body."""
    root = symbols.parse(sym.node_text).root_node
    cls = next((c for c in root.children if c.type == "class_definition"), None)
    fields: dict[str, str] = {}
    if cls is None:
        return fields
    body = cls.child_by_field_name("body")
    for stmt in body.children if body is not None else []:
        if stmt.type == "expression_statement" and stmt.named_children and stmt.named_children[0].type == "assignment":
            asg = stmt.named_children[0]
            left, ty = asg.child_by_field_name("left"), asg.child_by_field_name("type")
            if left is not None and left.type == "identifier" and ty is not None:
                fields[symbols.text(left)] = symbols.text(ty)
    return fields


def _dict_keys(source: str) -> set[str]:
    out: set[str] = set()

    def walk(node):
        if node.type == "pair":
            k = node.child_by_field_name("key")
            if k is not None and k.type == "string":
                out.add(symbols.text(k).strip("\"'"))
        for c in node.children:
            walk(c)
    walk(symbols.parse(source).root_node)
    return out


DJANGO_NO_ROWS = "the path may lack an include() prefix (no index rows for this URLconf)"
DJANGO_NAME_NOTE = ("LegacyGuard: the URL name {name!r} is no longer in {rel} or any other URLconf the index knows; "
                    "reverse({name!r}) would fail")


DJANGO_UNREAD_NOTE = ("LegacyGuard: urlpatterns in {rel} is built in a way the guard cannot read, so removed routes in it "
                      "are not checked")
DJANGO_REMOVED_NOTE = "LegacyGuard: the edit removed urlpatterns from {rel}; every route it served is gone"
DJANGO_AMBIGUOUS_NOTE = ("LegacyGuard: more than one include() of a list in {rel} has the route {route!r}, and the guard "
                         "cannot tell which one served which index rows, so removing one of them is not checked route by "
                         "route")


class DjangoRows(list):
    """Baseline route rows, plus the root URLconf module from the index meta (`django_root_urlconf`) and the project root
    (Sprint 7.5b: router registrations read the URLconfs that use a router's `.urls`)."""
    root_urlconf = ""
    root = ""


DRF_ACTION_RE = re.compile(r"@[ \t]*(?:\w+\.)*action\(")   # Sprint 7.5b (D12): a method decorated with DRF's @action
DRF_UNREAD_NOTE = ("LegacyGuard: the router registrations in {rel} are made in a way the guard cannot read (a loop, a "
                   "non-literal prefix, a registry change or a router it cannot resolve), so removed DRF routes in it are "
                   "not checked")
DRF_AMBIGUOUS_NOTE = ("LegacyGuard: some routes of the router registrations in {rel} are served by more than one router "
                      "the guard cannot tell apart, so they get no removed-route break: {routes}")


def _drf_breaks(rel: str, before: str, after: str, rows, notes: list | None) -> list[Break]:
    """Sprint 7.5b (D10, D12): router registrations the edit removed (one break per method of each row the registration
    served, keyed `route:django <METHOD> <path>`), a router whose `trailing_slash` changed by truthiness (every row of
    it), DefaultRouter replaced (its api-root row), and `@action(...)` edits (dropped literal methods, a changed
    url_path or detail, a rename without url_path, the decorator removed). Rows served by more than one router are
    ambiguous: a note, never a break. A file whose registrations cannot all be read gives a note and no router breaks.
    Fails open."""
    try:
        return _drf_breaks_body(rel, before, after, rows, notes)
    except Exception:  # noqa: BLE001 - hooks fail open
        return []


def _drf_breaks_body(rel: str, before: str, after: str, rows, notes: list | None) -> list[Break]:
    from runner import drf_routers
    root = getattr(rows, "root", "") or ""
    rows = [r for r in (rows or []) if r.method != "ANY"]
    out: dict[str, Break] = {}
    module = drf_routers.module_of(rel)
    if ".register(" in before:
        old, new = drf_routers.read(before, module), drf_routers.read(after, module)
        if old is not None and new is not None and (old.mentions or new.mentions):
            new = drf_routers.follow_renames(old, new)
            if not (old.readable and new.readable):
                if notes is not None:
                    notes.append(("drf-router-unread", DRF_UNREAD_NOTE.format(rel=rel)))
            else:
                claims, amb = drf_routers.claim_reg_rows(root, rel, before, old.regs, rows)
                hidden: set = set()

                def add(r, text):
                    if (r.method, r.path) in amb:
                        hidden.add(f"{r.method} {r.path}")
                        return
                    item = f"route:django {r.method} {r.path}"
                    out.setdefault(item, Break("http", item, f"route removed: {r.path} ({text})", "routes", rel))
                for reg in drf_routers.removed(old.regs, new.regs):
                    i = old.regs.index(reg)
                    got = claims.get(i, [])
                    if got:
                        for r in got:
                            add(r, f"router {reg.text()}")
                    else:
                        path = "/" + reg.prefix + ("/" if reg.prefix else "")
                        item = f"route:django GET {path}"
                        out.setdefault(item, Break("http", item, f"route removed: {path} (router {reg.text()}); "
                                                   f"{DJANGO_NO_ROWS}", "routes", rel))
                for rid, what in drf_routers.router_changes(old, new).items():
                    name = (old.routers.get(rid) or ("", {}, rid))[2]
                    if "trailing_slash" in what:
                        for i, reg in enumerate(old.regs):
                            if reg.router_id == rid:
                                for r in claims.get(i, []):
                                    add(r, f"router {name}: trailing_slash changed")
                    if "default_to_simple" in what:
                        for r in drf_routers.root_rows(root, rel, before, rid, rows):
                            add(r, f"router {name}: no longer a DefaultRouter, so its API root is gone")
                if hidden and notes is not None:
                    notes.append(("drf-router-ambiguous", DRF_AMBIGUOUS_NOTE.format(rel=rel, routes=", ".join(sorted(hidden)))))
    if DRF_ACTION_RE.search(before):
        a_defs, _ = symbols.extract(before)
        b_defs, _ = symbols.extract(after)
        b_by = {s.qualname: s for s in b_defs}
        for sym in a_defs:
            if sym.kind == "class" or not any("action(" in d for d in sym.decorators or []):
                continue
            short = sym.qualname.rsplit(".", 1)[-1]
            mine = [r for r in rows if (r.file, r.qualname) == (rel, sym.qualname) and (r.drf or {}).get("action") == short]
            if not mine:
                continue
            got = drf_routers.action_changes(sym, b_by.get(sym.qualname), [s for s in b_defs if s.qualname != sym.qualname])
            if got is None:
                continue
            kind, dropped = got
            for r in mine:
                if kind == "all" or r.method.lower() in dropped:
                    item = f"route:django {r.method} {r.path}"
                    out.setdefault(item, Break("http", item, f"route removed: {r.path} (@action {sym.qualname} changed)",
                                               "routes", rel))
    return list(out.values())


def _django_breaks(rel: str, before: str, after: str, rows, notes: list | None) -> list[Break]:
    """Sprint 7.5 (D9): entries removed from `urlpatterns` (their literal route is served by no new entry that is
    unconditional or under the same condition). One break per method of the entry's index rows (the rows it claims,
    django_urls.claim_rows), keyed `route:django <METHOD> <path>` like the Flask/FastAPI `route:{owner} {method}
    {path}`. Without index rows, one GET break on the entry's own route, with a prefix caveat. Filed under the URLconf
    itself (there is no OpenAPI document for a Django route). A URL name that disappears from every URLconf is a
    context note, never a break; so is a known URLconf whose list cannot be read (D10) or whose binding the edit
    removed (D13). Fails open: any error gives no breaks and no notes."""
    try:
        return _django_breaks_body(rel, before, after, rows, notes)
    except Exception:  # noqa: BLE001 - hooks fail open (R1-6)
        return []


def _django_breaks_body(rel: str, before: str, after: str, rows, notes: list | None) -> list[Break]:
    from runner import django_urls
    rb, ra = django_urls.readability(before), django_urls.readability(after)
    if "syntax" in (rb, ra):
        return []   # R2-4: the edited file no longer imports; the diff reports that on its own
    root_module = getattr(rows, "root_urlconf", "") or ""
    out: dict[str, Break] = {}
    rows = [r for r in (rows or []) if r.method != "ANY"]
    own = [r for r in rows if r.urlconf_file == rel]
    is_root = bool(root_module) and any(rel == f or rel.endswith("/" + f) for f in django_urls.module_files(root_module))
    known = bool(own) or is_root
    removed_binding = known and rb in ("literal", "partial") and ra == "none"
    prefix = ""
    if not is_root:
        for r in own:
            if r.own_pattern and r.path.endswith(r.own_pattern):
                prefix = r.path[1:len(r.path) - len(r.own_pattern)]
                break
    gone = django_urls.removed_routes(before, after, missing_as_empty=removed_binding)
    old_entries = django_urls.entries(before) or []
    ambiguous: set = set()
    claimed, _ = django_urls.claim_rows(old_entries, rows, rel, prefix, is_root, ambiguous) if gone else ([], [])
    new_entries = django_urls.entries(after) or []
    for e in gone or []:
        if e.list_include and e.route in ambiguous:
            # Sprint 7.5b (R1-8): two list includes share this route and the ordinal cannot be trusted
            if notes is not None:
                notes.append(("django-urlconf-ambiguous", DJANGO_AMBIGUOUS_NOTE.format(route=e.route, rel=rel)))
            continue
        idx = next((i for i, x in enumerate(old_entries) if x == e), None)
        matched = claimed[idx] if idx is not None else []
        cond = django_urls.only_when(new_entries, e)
        extra = (f" (it was served only when `{e.condition}`)" if e.condition else "") + \
                (f"; the edited URLconf serves it only when `{cond}`" if cond else "")
        if matched:
            for r in matched:
                item = f"route:django {r.method} {r.path}"
                out.setdefault(item, Break("http", item, f"route removed: {r.path} (view {e.view_text}){extra}", "routes", rel))
        else:
            path = "/" + django_urls.route_display(e)
            item = f"route:django GET {path}"
            out.setdefault(item, Break("http", item, f"route removed: {path} (view {e.view_text}){extra}; {DJANGO_NO_ROWS}",
                                       "routes", rel))
    if notes is not None:
        elsewhere = {r.url_name.split(":")[-1] for r in rows if r.url_name and r.urlconf_file != rel}
        for name in django_urls.removed_names(before, after):
            if name not in elsewhere:
                notes.append(("django-url-name", DJANGO_NAME_NOTE.format(name=name, rel=rel)))
        if known and before != after and "unreadable" in (rb, ra):
            notes.append(("django-urlconf-unread", DJANGO_UNREAD_NOTE.format(rel=rel)))
        if removed_binding:
            notes.append(("django-urlconf-removed", DJANGO_REMOVED_NOTE.format(rel=rel)))
    return list(out.values())


def _django_rows(cfg):
    """Baseline route rows (else the routes table) in Django mode, as DjangoRows with the root URLconf module; None
    when routes are not Django's."""
    try:
        from guardlib import engine
        from indexer import db
        from runner import routes_diff
        if not engine.django_mode(cfg):
            return None
        if not db.exists(cfg.root):
            return []
        conn = db.connect(cfg.root)
        try:
            out = DjangoRows(routes_diff.rows_from(conn, "baseline_routes") or routes_diff.rows_from(conn, "routes"))
            out.root_urlconf = db.get_meta(conn, "django_root_urlconf", "") or ""
            out.root = str(cfg.root)
            return out
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - hooks fail open: no rows, the caveat break
        return []


def check_python_source(rel: str, before: str, after: str, http: dict[str, str] | None, contract_file: str | None,
                        django_rows=None, notes: list | None = None) -> list[Break]:
    """Route, handler-parameter and response-model changes visible in Python. Sprint 7.5: with `django_rows` (Django
    mode) a URLconf's removed entries too (D9)."""
    out: list[Break] = []
    if django_rows is not None and "urlpatterns" in before:
        out += _django_breaks(rel, before, after, django_rows, notes)
    if django_rows is not None and (".register(" in before or DRF_ACTION_RE.search(before)):
        have = {b.item for b in out}
        out += [b for b in _drf_breaks(rel, before, after, django_rows, notes) if b.item not in have]
    a_defs, _ = symbols.extract(before)
    b_defs, _ = symbols.extract(after)
    a_by = {s.qualname: s for s in a_defs}
    b_by = {s.qualname: s for s in b_defs}
    a_routes, b_routes = _routes_of(a_defs), _routes_of(b_defs)
    contract = contract_file or rel
    for rid, (qual, path) in a_routes.items():
        if rid not in b_routes:
            out.append(Break("http", f"route:{rid}", f"route removed: {rid.split(' ', 1)[1]} (handler {qual})", "routes", contract))
            continue
        new_sym = b_by.get(b_routes[rid][0])
        old_sym = a_by.get(qual)
        if old_sym is None or new_sym is None:
            continue
        old_params = {p["name"] for p in old_sym.params if not (p["default"] and DEPENDENCY_DEFAULT.search(p["default"]))}
        new_params = {p["name"] for p in new_sym.params}
        for gone in sorted(old_params - new_params):
            out.append(Break("http", f"param:{rid}:{gone}", f"parameter removed or renamed: {gone} on {rid.split(' ', 1)[1]}", "routes", contract))
    http = http or {}
    schemas = cp.schema_names(http)
    for q, s in a_by.items():
        if s.kind == "class" and s.name in schemas:
            t = b_by.get(q)
            if t is None:
                out.append(Break("http", f"schema:{s.name}", f"response schema removed: {s.name}", "schema", contract))
                continue
            old_f, new_f = _class_fields(s), _class_fields(t)
            published = {k.split(".", 1)[1] for k in http if k.startswith(f"field:{s.name}.")}
            for field in sorted((set(old_f) - set(new_f)) & published):
                out.append(Break("http", f"field:{s.name}.{field}", f"response field dropped: {s.name}.{field}", "schema", contract))
            for field in sorted((set(old_f) & set(new_f)) & published):
                if old_f[field] != new_f[field]:
                    out.append(Break("http", f"field:{s.name}.{field}|retype", f"response field retyped: {s.name}.{field} {old_f[field]} to {new_f[field]}", "schema", contract))
    if a_routes:  # a module of route handlers: dict keys it returns are response fields
        names = cp.response_field_names(http)
        for q, s in a_by.items():
            t = b_by.get(q)
            if s.kind == "class" or t is None:
                continue
            for key in sorted((_dict_keys(s.node_text) - _dict_keys(t.node_text)) & names):
                out.append(Break("http", f"key:{q}.{key}", f"response key removed: {key} in {q}", "routes", contract))
    return out


_ASSERT_METHOD = re.compile(r"^(self\.assert\w+|pytest\.raises|pytest\.approx|self\.fail)\b")


def _test_functions(source: str) -> dict[str, symbols.Symbol]:
    defs, _ = symbols.extract(source)
    return {d.qualname: d for d in defs if d.kind != "class" and d.name.startswith("test")}


def _assertions(sym: symbols.Symbol) -> list[str]:
    found: list[str] = []

    def walk(node):
        if node.type == "assert_statement":
            found.append(" ".join(symbols.text(node).split()))
            return
        if node.type == "call":
            fn = node.child_by_field_name("function")
            if fn is not None and _ASSERT_METHOD.match(symbols.text(fn)):
                found.append(" ".join(symbols.text(node).split()))
                return
        for c in node.children:
            walk(c)
    walk(symbols.parse(sym.node_text).root_node)
    return found


def _is_strong(assertion: str) -> bool:
    return bool(re.search(r"==|!=|<=|>=|<|>|\bin\b|\bis\b|approx|raises|assert[A-Z]", assertion))


_DISABLED = re.compile(r"pytest\.mark\.(skip|xfail)|unittest\.skip")


CHARACTERIZE_RECORD = "characterize.json"  # {rel path: sha256 of the file characterize wrote} (Sprint 7.7)


def characterize_recorded(cfg, rel: str, after: str | None) -> bool:
    """True when `after` is byte for byte the file /legacyguard:characterize last wrote at rel, by the guard-side record
    in .legacyguard/characterize.json (a header digest alone is not enough: anyone can recompute it). A missing or
    unreadable record is no record, so the file is checked as before."""
    if after is None:
        return False
    try:
        data = json.loads((Path(cfg.state_dir) / CHARACTERIZE_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError, TypeError):
        return False
    want = data.get(rel) if isinstance(data, dict) else None
    return isinstance(want, str) and want == hashlib.sha256(after.encode("utf-8")).hexdigest()


def check_test_file(rel: str, before: str | None, after: str | None) -> list[Break]:
    a, b = _test_functions(before or ""), _test_functions(after or "")
    out: list[Break] = []
    for q, s in a.items():
        t = b.get(q)
        if t is None:
            out.append(Break("test", f"deleted:{q}", f"test deleted: {q}", "tests", rel))
            continue
        old, new = Counter(_assertions(s)), Counter(_assertions(t))
        lost = list((old - new).elements())
        gained = list((new - old).elements())
        if not any(_DISABLED.search(d) for d in s.decorators) and any(_DISABLED.search(d) for d in t.decorators):
            out.append(Break("test", f"disabled:{q}", f"test disabled: {q}", "tests", rel))
        if sum(old.values()) > sum(new.values()):
            out.append(Break("test", f"assertion_removed:{q}", f"assertion removed from {q}: {lost[0][:80] if lost else ''}", "tests", rel))
        else:
            strong_lost = [x for x in lost if _is_strong(x)]
            weak_gained = [x for x in gained if not _is_strong(x)]
            if strong_lost and weak_gained:
                out.append(Break("test", f"assertion_weakened:{q}", f"assertion weakened in {q}: {strong_lost[0][:60]} became {weak_gained[0][:40]}", "tests", rel))
    return out


def _tool_context(cfg, trees, notes, tool_timeout, allow_oasdiff, pre_edit, allow_squawk=True, tool_state=None):
    try:
        from guardlib import contract_tools
        timeout = tool_timeout if tool_timeout is not None else contract_tools.settings(cfg)["timeout_s"]
        return contract_tools.ToolContext(cfg, tuple(trees), float(timeout), notes if notes is not None else [],
                                          allow_oasdiff, pre_edit, allow_squawk,
                                          tool_state if tool_state is not None else {})
    except Exception:  # noqa: BLE001 - e.g. a timeout in the config that is not a number: the built-in checks alone
        return None


def run_checks(cfg, rel: str, before: str | None, after: str, http: dict[str, str] | None, read_migrations=None,
               trees=None, notes=None, tool_timeout=None, allow_oasdiff=True, pre_edit=False, allow_squawk=True,
               tool_state=None) -> list[Break]:
    """All checks that apply to one file change. trees (base tree, revision tree) turns on contract tools: oasdiff for
    the OpenAPI contract file, squawk for `.sql` files under contracts.db (Sprint 7.6 Part C); their notes go to `notes`
    as (kind, text) pairs (contract_tools.take_notes). tool_state: one dict the caller creates per run (Stop, ci.run) and
    passes for every file, for squawk's time rule and the files it did not lint (ToolContext.state)."""
    before_text = before or ""
    if rel == cfg.contract_path("http"):
        tools = None
        if trees is not None:
            tools = _tool_context(cfg, trees, notes, tool_timeout, allow_oasdiff, pre_edit)
        return check_http_file(rel, before_text, after, tools)
    db_dir = cfg.contract_path("db")
    if is_under(rel, db_dir) or ("/migrations/" in rel and rel.endswith(".py")):  # Django keeps a migrations folder per app
        scripts_before, scripts_after = read_migrations(rel, before_text, after) if read_migrations else ([], [])
        tools = None
        if trees is not None and is_under(rel, db_dir) and rel.endswith(".sql"):
            tools = _tool_context(cfg, trees, notes, tool_timeout, allow_oasdiff, pre_edit, allow_squawk, tool_state)
        return check_migration(rel, scripts_before, scripts_after, before_text, after, tools)
    if is_under(rel, cfg.contract_path("messages")) and rel.endswith(".json"):
        return check_event_schema(rel, before_text, after)
    if is_test_path(rel):
        if characterize_recorded(cfg, rel, after):
            return []  # a regeneration written by /legacyguard:characterize itself (D11 (a), R2-2)
        return check_test_file(rel, before, after)
    if rel.endswith(".py"):
        wanted = "urlpatterns" in before_text or ".register(" in before_text or bool(DRF_ACTION_RE.search(before_text))
        rows = _django_rows(cfg) if wanted else None
        return check_python_source(rel, before_text, after, http, cfg.contract_path("http"), rows, notes)
    return []
