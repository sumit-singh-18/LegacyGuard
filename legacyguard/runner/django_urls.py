"""Django URLconf entries read from source, old against new (Sprint 7.5, D8 and D9). Guard side, ast only: no Django.

A URLconf's `urlpatterns` is a module constant no function reads, so an edit to it gives no behavioural target of its
own. Here the literal list is read in both texts and its entries paired: by their kind and literal route first, then the
rest by `name=`, so a route text changed under the same name is one changed entry, not a removal plus an addition.
Entries that were removed or changed are what the engine turns into route targets (engine.urlconf_route_targets) and
what the static check reads for removed paths (checks._django_breaks). A `urlpatterns` that is not one literal list
(`+=`, `.append`, a comprehension, `router.urls`, `+ static(...)`) is "dynamic": nothing is paired, every route of the
URLconf counts.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

ROUTE_FUNCS = ("path", "re_path", "url")
SOURCES = ("django.urls", "django.conf.urls")


@dataclass
class Entry:
    kind: str                 # path, re_path, url or other
    route: str | None         # the literal route text, or None
    name: str | None          # the literal name=, or None
    view_text: str            # the view expression as written (normalised by ast.unparse)
    include_target: str | None  # include("api.urls") -> "api.urls"; None when the view is not an include()
    text: str                 # the whole element, normalised
    line: int

    @property
    def is_include(self) -> bool:
        return self.include_target is not None


def _aliases(tree) -> tuple[dict[str, str], set[str]]:
    """({local name: route function}, include names) from `from django.urls import ...`; the plain names otherwise."""
    funcs: dict[str, str] = {}
    includes: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in SOURCES:
            for a in node.names:
                if a.name in ROUTE_FUNCS:
                    funcs[a.asname or a.name] = a.name
                elif a.name == "include":
                    includes.add(a.asname or a.name)
    for f in ROUTE_FUNCS:
        funcs.setdefault(f, f)
    includes.add("include")
    return funcs, includes


def _called(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _string(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _unparse(node) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # noqa: BLE001
        return ""


def _include_target(view, includes: set[str]) -> str | None:
    if not (isinstance(view, ast.Call) and _called(view.func) in includes):
        return None
    arg = view.args[0] if view.args else next((k.value for k in view.keywords if k.arg == "arg"), None)
    if isinstance(arg, (ast.Tuple, ast.List)) and arg.elts:
        arg = arg.elts[0]
    text = _string(arg)
    return text if text is not None else _unparse(arg) if arg is not None else ""


def _urlpatterns_value(tree):
    """The literal list or tuple assigned to urlpatterns, or None when there is not exactly one top-level assignment of
    a literal, or when it is changed later (+=, .append/.extend/.insert, another assignment anywhere)."""
    assigned = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "urlpatterns" for t in node.targets):
            assigned.append(node)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "urlpatterns":
            assigned.append(node)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and node.target.id == "urlpatterns":
            return None
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and isinstance(node.func.value, ast.Name) and node.func.value.id == "urlpatterns"
              and node.func.attr in ("append", "extend", "insert", "__iadd__")):
            return None
    if len(assigned) != 1 or assigned[0] not in tree.body:
        return None
    value = assigned[0].value
    return value if isinstance(value, (ast.List, ast.Tuple)) else None


def entries(text: str | None) -> list[Entry] | None:
    """The entries of a literal `urlpatterns`, or None (no such list, a dynamic one, or text that does not parse)."""
    if not text:
        return None
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    value = _urlpatterns_value(tree)
    if value is None:
        return None
    funcs, includes = _aliases(tree)
    out = []
    for el in value.elts:
        if isinstance(el, ast.Call) and _called(el.func) in funcs:
            kw = {k.arg: k.value for k in el.keywords if k.arg}
            route_node = el.args[0] if el.args else kw.get("route")
            view = el.args[1] if len(el.args) > 1 else kw.get("view")
            name_node = kw.get("name")
            if name_node is None and len(el.args) > 3:
                name_node = el.args[3]
            out.append(Entry(funcs[_called(el.func)], _string(route_node) if route_node is not None else None,
                             _string(name_node) if name_node is not None else None,
                             _unparse(view) if view is not None else "", _include_target(view, includes) if view is not None else None,
                             _unparse(el), getattr(el, "lineno", 0)))
        else:
            out.append(Entry("other", None, None, "", None, _unparse(el), getattr(el, "lineno", 0)))
    return out


def changed(before: str | None, after: str | None) -> tuple[list[tuple[Entry, Entry | None]], bool]:
    """([(old entry, new entry or None)] for each entry the edit removed or changed, dynamic). Pairing: by (kind, route)
    first, then the rest by name=. An entry that is not a route call ("other") makes the result dynamic when it
    changed. With either side dynamic, ([], True)."""
    old, new = entries(before), entries(after)
    if old is None or new is None:
        return [], True
    others_old = sorted(e.text for e in old if e.kind == "other")
    others_new = sorted(e.text for e in new if e.kind == "other")
    dynamic = others_old != others_new
    old_routes = [e for e in old if e.kind != "other"]
    left = [e for e in new if e.kind != "other"]
    pairs: list[tuple[Entry, Entry | None]] = []
    unpaired: list[Entry] = []
    for e in old_routes:
        same = next((n for n in left if n.text == e.text), None)
        if same is None:
            same = next((n for n in left if n.kind == e.kind and n.route == e.route and e.route is not None), None)
        if same is not None:
            left.remove(same)
            if same.text != e.text:
                pairs.append((e, same))
        else:
            unpaired.append(e)
    for e in unpaired:
        same = next((n for n in left if e.name and n.name == e.name), None)
        if same is not None:
            left.remove(same)
            pairs.append((e, same))
        else:
            pairs.append((e, None))
    # removed first, then changed
    pairs.sort(key=lambda p: p[1] is not None)
    return pairs, dynamic


def removed_routes(before: str | None, after: str | None) -> list[Entry] | None:
    """D9: old entries whose literal route text appears in no new entry (the old path is gone, whatever the names say);
    None when either side is not a literal list."""
    old, new = entries(before), entries(after)
    if old is None or new is None:
        return None
    kept = {(e.kind == "re_path" or e.kind == "url", e.route) for e in new if e.kind != "other"}
    return [e for e in old if e.kind != "other" and e.route is not None
            and (e.kind == "re_path" or e.kind == "url", e.route) not in kept]


def removed_names(before: str | None, after: str | None) -> list[str]:
    old, new = entries(before) or [], entries(after) or []
    have = {e.name for e in new if e.name}
    return sorted({e.name for e in old if e.name and e.name not in have})


def route_display(entry: Entry) -> str:
    """The display form of an entry's own route: a path() route as written; a regex with ^ and $ dropped and named
    groups as <name> (the index's display rule, simplified: used only to match path prefixes)."""
    text = entry.route or ""
    if entry.kind == "path":
        return text
    text = text[1:] if text.startswith("^") else text
    text = text[:-1] if text.endswith("$") else text[:-2] if text.endswith("\\Z") else text
    return re.sub(r"\(\?P<(\w+)>[^)]*\)", r"<\1>", text)


def module_files(module: str) -> list[str]:
    """Relative file candidates for a dotted module name."""
    base = module.replace(".", "/")
    return [base + ".py", base + "/__init__.py"]
