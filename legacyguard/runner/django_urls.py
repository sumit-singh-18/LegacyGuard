"""Django URLconf entries read from source, old against new (Sprint 7.5, D8 and D9). Guard side, ast only: no Django.

A URLconf's `urlpatterns` is a module constant no function reads, so an edit to it gives no behavioural target of its
own. Here the list is read in both texts and its entries paired: by their text, then by their kind and literal route,
then the rest by `name=`, so a route text changed under the same name is one changed entry, not a removal plus an
addition. Entries that were removed or changed are what the engine turns into route targets
(engine.urlconf_route_targets) and what the static check reads for removed paths (checks._django_breaks).

Sprint 7.5 fix: the list is the first literal plus every addition at module level, inside `if` or inside `try`
(`+=`, `.append`, `.extend`, `.insert`, `urlpatterns = urlpatterns + [...]`), read as one ordered entry list. Each entry
carries the condition it sits under, and whether that condition (or the entry itself, for Django's `static()` helpers)
makes it DEBUG-only. A non-literal operand (`+ static(...)`, `+= helper()`) is an opaque "other" entry: the list is then
"partial", but its visible entries still pair and break. A list the reader cannot follow (a comprehension, a loop, a
plain assignment under `if`, a mutation inside a function) is "unreadable" (`entries` gives None). `claim_rows` tells
which index rows each entry serves.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

ROUTE_FUNCS = ("path", "re_path", "url")
SOURCES = ("django.urls", "django.conf.urls")
NAME = "urlpatterns"
# D2 (R3 optional): Django's helpers that return [] unless DEBUG is on, by module.
DEBUG_HELPERS = {"django.conf.urls.static": "static", "django.contrib.staticfiles.urls": "staticfiles_urlpatterns"}


class _NoBinding:
    def __repr__(self) -> str:
        return "NO_BINDING"


NO_BINDING = _NoBinding()   # _pattern_parts: the module has no module-level binding of urlpatterns


@dataclass
class Entry:
    kind: str                 # path, re_path, url or other
    route: str | None         # the literal route text, or None
    name: str | None          # the literal name=, or None
    view_text: str            # the view expression as written (normalised by ast.unparse)
    include_target: str | None  # include("api.urls") -> "api.urls"; None when the view is not an include()
    text: str                 # the whole element, normalised
    line: int
    condition: str = ""       # the enclosing if/try tests, joined with " and "; "" when unconditional
    debug_only: bool = False  # served only with DEBUG on (a positive DEBUG test, or a static() helper)
    # Sprint 7.5b (D11, R2-3, R3): the entry includes a list at run time (`include(router.urls)`, `include([...])`, a
    # pattern-list tuple, `admin.site.urls`), so its rows carry `list_include` and claim_rows' step 0 can claim them.
    list_include: bool = False
    # ... and the list is named, not written out (`router.urls`, `a.urls`, a name): the reference itself, which
    # removed_routes compares, since two such entries may share one route.
    list_ref: str = ""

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


def _imports(tree) -> dict[str, str]:
    """{local name: dotted module} from absolute imports only (R1-9): `import a.b as x` and `from a import b as x` give
    x -> a.b; `import a.b` gives a -> a. Relative imports (level > 0) are left out, so their names stay unresolved."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    out[a.asname] = a.name
                else:
                    head = a.name.split(".", 1)[0]
                    out[head] = head
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                if a.name != "*":
                    out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _dotted(node) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _resolve(dotted: str, imports: dict[str, str]) -> str:
    head, _, rest = dotted.partition(".")
    if head in imports:
        return imports[head] + ("." + rest if rest else "")
    return dotted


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


def _include_target(view, includes: set[str], imports: dict[str, str] | None = None) -> str | None:
    if not (isinstance(view, ast.Call) and _called(view.func) in includes):
        return None
    arg = view.args[0] if view.args else next((k.value for k in view.keywords if k.arg == "arg"), None)
    if isinstance(arg, (ast.Tuple, ast.List)) and arg.elts:
        arg = arg.elts[0]
    text = _string(arg)
    if text is not None:
        return text
    if arg is None:
        return ""
    dotted = _dotted(arg)
    if dotted is not None and imports:
        return _resolve(dotted, imports)
    return _unparse(arg)


def _is_debug_helper(node, imports: dict[str, str]) -> bool:
    """A call to Django's static() or staticfiles_urlpatterns(), reached through an import of their modules."""
    if not isinstance(node, ast.Call):
        return False
    dotted = _dotted(node.func)
    if dotted is None:
        return False
    full = _resolve(dotted, imports)
    module, _, attr = full.rpartition(".")
    return DEBUG_HELPERS.get(module) == attr


def _debug_test(test) -> bool:
    """D2 (R2-3 c): a positive DEBUG conjunct, `settings.DEBUG` or `DEBUG`, alone or in an `and`."""
    def flag(node) -> bool:
        return (isinstance(node, ast.Attribute) and node.attr == "DEBUG") or (isinstance(node, ast.Name) and node.id == "DEBUG")
    if flag(test):
        return True
    return isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And) and any(flag(v) for v in test.values)


# ------------------------------------------------------------------------------------------------ reading the list

def _is_name(node) -> bool:
    return isinstance(node, ast.Name) and node.id == NAME


def _mentions(node) -> bool:
    return any(_is_name(n) for n in ast.walk(node))


def _operands(value) -> list:
    """The operands of an `ast.Add` chain, left to right (a single operand otherwise)."""
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
        return _operands(value.left) + _operands(value.right)
    return [value]


def _elements(operand) -> list:
    """The elements an operand contributes: a literal's elements, or the operand itself as one opaque element."""
    if isinstance(operand, (ast.List, ast.Tuple)):
        return list(operand.elts)
    return [operand]


class _Unreadable(Exception):
    pass


def _binds_locally(fn) -> bool:
    """A def or class body with its own `urlpatterns` (assigned there, or a parameter) and no `global urlpatterns`."""
    if isinstance(fn, ast.ClassDef):
        nodes = [n for stmt in fn.body for n in ast.walk(stmt)
                 if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))]
        # a class attribute: bound directly in the class body
        return any(isinstance(n, ast.Name) and n.id == NAME and isinstance(n.ctx, ast.Store) for n in nodes)
    if any(isinstance(n, ast.Global) and NAME in n.names for n in ast.walk(fn)):
        return False
    args = fn.args
    params = [a.arg for a in [*getattr(args, "posonlyargs", []), *args.args, *args.kwonlyargs]]
    params += [a.arg for a in (args.vararg, args.kwarg) if a is not None]
    if NAME in params:
        return True
    return any(isinstance(n, ast.Name) and n.id == NAME and isinstance(n.ctx, ast.Store) for n in ast.walk(fn))


def _forbidden(node, handled: set[int]) -> bool:
    """True when a statement outside the readable forms writes or mutates the module's urlpatterns (D1)."""
    if id(node) in handled:
        return False
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and _binds_locally(node):
        return False
    if isinstance(node, ast.Lambda) and NAME in [a.arg for a in node.args.args]:
        return False
    if isinstance(node, ast.Name) and node.id == NAME and isinstance(node.ctx, (ast.Store, ast.Del)):
        return True
    if isinstance(node, (ast.Subscript, ast.Attribute)) and _is_name(node.value) and isinstance(node.ctx, (ast.Store, ast.Del)):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and _is_name(node.func.value):
        return True
    if isinstance(node, ast.Global) and NAME in node.names:
        return True
    return any(_forbidden(c, handled) for c in ast.iter_child_nodes(node))


def _has_binding(tree) -> bool:
    """Some statement outside defs and classes binds or mutates urlpatterns."""
    def walk(node) -> bool:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not _binds_locally(node) and _forbidden(node, set())
        if isinstance(node, ast.Name) and node.id == NAME and isinstance(node.ctx, (ast.Store, ast.Del)):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and _is_name(node.func.value):
            return True
        if isinstance(node, (ast.Subscript, ast.Attribute)) and _is_name(node.value) and isinstance(node.ctx, (ast.Store, ast.Del)):
            return True
        return any(walk(c) for c in ast.iter_child_nodes(node))
    return walk(tree)


def _pattern_parts(tree):
    """D1: NO_BINDING (no module-level binding of urlpatterns), None (built in a way this reader cannot follow), or the
    ordered [(element node, condition, debug_only)] of the list: the first unconditional literal (or Add chain) plus
    every `+=`, `.append`, `.extend`, `.insert` and `urlpatterns = urlpatterns + X` at module level or inside
    if/elif/else and try/except/else/finally blocks."""
    if not _has_binding(tree):
        return NO_BINDING
    handled: set[int] = set()
    parts: list | None = None
    try_star = getattr(ast, "TryStar", ())

    def add(elements, cond: list[str], debug: bool, front: bool = False):
        nonlocal parts
        if parts is None:
            raise _Unreadable  # a mutation before the first assignment
        new = [(el, " and ".join(cond), debug) for el in elements]
        parts = new + parts if front else parts + new

    def chain(value) -> tuple[list, list] | None:
        """(prepended, appended) elements of a value that may reference urlpatterns once; None when it is not readable."""
        ops = _operands(value)
        selves = [i for i, o in enumerate(ops) if _is_name(o)]
        if len(selves) > 1 or any(_mentions(o) for o in ops if not _is_name(o)):
            return None
        if not selves:
            return [], [el for o in ops for el in _elements(o)]
        i = selves[0]
        return [el for o in ops[:i] for el in _elements(o)], [el for o in ops[i + 1:] for el in _elements(o)]

    def stmt(node, cond: list[str], debug: bool, guarded: bool):
        nonlocal parts
        if isinstance(node, ast.If):
            test = _unparse(node.test)
            for s in node.body:
                stmt(s, cond + [test], debug or _debug_test(node.test), True)
            for s in node.orelse:
                stmt(s, cond + [f"not ({test})"], debug, True)
            return
        if isinstance(node, (ast.Try, *((try_star,) if try_star else ()))):
            for s in node.body:
                stmt(s, cond + ["try"], debug, True)
            for h in node.handlers:
                label = f"except {_unparse(h.type)}" if h.type is not None else "except"
                for s in h.body:
                    stmt(s, cond + [label], debug, True)
            for s in node.orelse:
                stmt(s, cond + ["try"], debug, True)
            for s in node.finalbody:
                stmt(s, cond, debug, True)
            return
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not any(_mentions(t) for t in targets):
                return
            if isinstance(node, ast.AnnAssign) and node.value is None:
                handled.add(id(node))   # a bare annotation binds nothing
                return
            if len(targets) != 1 or not _is_name(targets[0]) or guarded:
                raise _Unreadable  # a plain assignment under if/try, a tuple target, a subscript
            value = node.value
            if not isinstance(value, (ast.List, ast.Tuple, ast.BinOp)) or (isinstance(value, ast.BinOp) and not isinstance(value.op, ast.Add)):
                raise _Unreadable  # the first value is not a literal or an Add chain
            got = chain(value)
            if got is None:
                raise _Unreadable
            front, back = got
            if not _mentions(value):
                parts = []
            elif parts is None:
                raise _Unreadable
            add(front, cond, debug, front=True)
            add(back, cond, debug)
            handled.add(id(node))
            return
        if isinstance(node, ast.AugAssign) and _is_name(node.target):
            if not isinstance(node.op, ast.Add):
                raise _Unreadable
            if _mentions(node.value):
                raise _Unreadable
            add([el for o in _operands(node.value) for el in _elements(o)], cond, debug)
            handled.add(id(node))
            return
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute)
                and _is_name(node.value.func.value)):
            call, attr = node.value, node.value.func.attr
            if call.keywords or any(isinstance(a, ast.Starred) for a in call.args) or any(_mentions(a) for a in call.args):
                raise _Unreadable
            if attr == "extend" and len(call.args) == 1:
                add([el for o in _operands(call.args[0]) for el in _elements(o)], cond, debug)
            elif attr == "append" and len(call.args) == 1:
                add([call.args[0]], cond, debug)
            elif attr == "insert" and len(call.args) == 2:
                first = isinstance(call.args[0], ast.Constant) and call.args[0].value == 0 and not isinstance(call.args[0].value, bool)
                add([call.args[1]], cond, debug, front=first)
            else:
                raise _Unreadable  # any other method call on urlpatterns
            handled.add(id(node))
            return
        # anything else (a def, a loop, a with, a match, an expression) is checked by the scan below

    try:
        for node in tree.body:
            stmt(node, [], False, False)
        if parts is None:
            return None
        if any(_forbidden(node, handled) for node in tree.body):
            return None
    except (_Unreadable, RecursionError):
        return None
    return parts


def _parse(text: str | None):
    if not text:
        return None
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def readability(text: str | None) -> str:
    """'literal' (every entry is a route call), 'partial' (some entry is opaque: `+ static(...)`, `+= helper()`),
    'unreadable' (built in a way the reader cannot follow), 'none' (no module-level urlpatterns) or 'syntax' (the text
    does not parse)."""
    if not text:
        return "none"
    tree = _parse(text)
    if tree is None:
        return "syntax"
    parts = _pattern_parts(tree)
    if parts is NO_BINDING:
        return "none"
    if parts is None:
        return "unreadable"
    got = _entries_of(tree, parts)
    return "partial" if any(e.kind == "other" for e in got) else "literal"


def _plain_imports(tree) -> set[str]:
    """Names bound by a plain `import a.b as name` (or `import a`): a module, so include(name) is a module include."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.add(a.asname or a.name.split(".", 1)[0])
    return out


def _list_kind(view, includes: set[str], modules: set[str]) -> tuple[bool, str]:
    """(list include, reference text) for an entry's view (Sprint 7.5b step-0 candidates, R2-3 a, R3)."""
    if isinstance(view, ast.Call) and _called(view.func) in includes:
        arg = view.args[0] if view.args else next((k.value for k in view.keywords if k.arg == "arg"), None)
        if arg is None or _string(arg) is not None:
            return False, ""
        if isinstance(arg, (ast.Tuple, ast.List)):
            first = arg.elts[0] if arg.elts else None
            if first is not None and _string(first) is not None:
                return False, ""   # include(("shop.urls", "app")): a module include
            if isinstance(arg, ast.Tuple) and first is not None and not isinstance(first, (ast.List, ast.Tuple, ast.Call)):
                return True, _unparse(first)   # include((router.urls, "app")): the named list
            return True, ""
        if isinstance(arg, ast.Name) and arg.id in modules:
            return False, ""
        return True, _unparse(arg)
    if isinstance(view, (ast.Tuple, ast.List)):
        first = view.elts[0] if view.elts else None
        return (first is not None and _string(first) is None), ""
    dotted = _dotted(view)
    if dotted is not None and dotted.endswith(".urls"):
        return True, dotted
    return False, ""


def _entries_of(tree, parts) -> list[Entry]:
    funcs, includes = _aliases(tree)
    imports = _imports(tree)
    modules = _plain_imports(tree)
    out = []
    for el, cond, debug in parts:
        if isinstance(el, ast.Call) and _called(el.func) in funcs:
            kw = {k.arg: k.value for k in el.keywords if k.arg}
            route_node = el.args[0] if el.args else kw.get("route")
            view = el.args[1] if len(el.args) > 1 else kw.get("view")
            name_node = kw.get("name")
            if name_node is None and len(el.args) > 3:
                name_node = el.args[3]
            listed, ref = _list_kind(view, includes, modules) if view is not None else (False, "")
            out.append(Entry(funcs[_called(el.func)], _string(route_node) if route_node is not None else None,
                             _string(name_node) if name_node is not None else None,
                             _unparse(view) if view is not None else "",
                             _include_target(view, includes, imports) if view is not None else None,
                             _unparse(el), getattr(el, "lineno", 0), cond, debug, listed, ref))
        else:
            out.append(Entry("other", None, None, "", None, _unparse(el), getattr(el, "lineno", 0), cond,
                             debug or _is_debug_helper(el, imports)))
    return out


def entries(text: str | None) -> list[Entry] | None:
    """The entries of `urlpatterns` in order, or None (no binding, a list this reader cannot follow, or text that does
    not parse)."""
    tree = _parse(text)
    if tree is None:
        return None
    parts = _pattern_parts(tree)
    if parts is None or parts is NO_BINDING:
        return None
    return _entries_of(tree, parts)


def _sides(before, after, missing_as_empty: bool):
    old, new = entries(before), entries(after)
    if missing_as_empty and old is not None and new is None and readability(after) == "none":
        new = []   # D13: the edit removed the binding, so every old entry is gone
    return old, new


def changed(before: str | None, after: str | None, missing_as_empty: bool = False) -> tuple[list[tuple[Entry, Entry | None]], bool]:
    """([(old entry, new entry or None)] for each entry the edit removed or changed, dynamic). Pairing: by text first
    (equal text under another condition is a changed pair, except that dropping a condition is no change), then by
    (kind, route), then the rest by name=. An opaque entry ("other") makes the result dynamic when its (condition,
    text) changed. With either side unreadable, ([], True). missing_as_empty (D13): an after text with no binding
    counts as an empty list."""
    old, new = _sides(before, after, missing_as_empty)
    if old is None or new is None:
        return [], True
    others_old = sorted((e.condition, e.text) for e in old if e.kind == "other")
    others_new = sorted((e.condition, e.text) for e in new if e.kind == "other")
    dynamic = others_old != others_new
    old_routes = [e for e in old if e.kind != "other"]
    left = [e for e in new if e.kind != "other"]
    pairs: list[tuple[Entry, Entry | None]] = []
    unpaired: list[Entry] = []
    for e in old_routes:
        same = next((n for n in left if n.text == e.text and n.condition == e.condition), None)
        if same is not None:
            left.remove(same)
            continue
        same = next((n for n in left if n.text == e.text), None)
        if same is not None:
            left.remove(same)
            if not (e.condition and not same.condition):   # R1-3: loosening a condition is an addition
                pairs.append((e, same))
            continue
        same = next((n for n in left if n.kind == e.kind and n.route == e.route and e.route is not None), None)
        if same is not None:
            left.remove(same)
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


def changed_opaque(before: str | None, after: str | None, missing_as_empty: bool = False) -> list[Entry]:
    """D4 (R2-5): the old opaque entries with no equal (condition, text) in the new list; [] when either side cannot be
    read. An opaque part that only appears in the new list is an addition and is not listed."""
    old, new = _sides(before, after, missing_as_empty)
    if old is None or new is None:
        return []
    left = [(e.condition, e.text) for e in new if e.kind == "other"]
    out = []
    for e in old:
        if e.kind != "other":
            continue
        if (e.condition, e.text) in left:
            left.remove((e.condition, e.text))
        else:
            out.append(e)
    return out


def _regexy(e: Entry) -> bool:
    return e.kind in ("re_path", "url")


def removed_routes(before: str | None, after: str | None, missing_as_empty: bool = False) -> list[Entry] | None:
    """D9: old entries whose literal route is served by no new entry that is unconditional or under the same condition
    (D2: an old path now served only under a condition counts as removed); None when either side cannot be read."""
    old, new = _sides(before, after, missing_as_empty)
    if old is None or new is None:
        return None
    out = []
    for e in old:
        if e.kind == "other" or e.route is None:
            continue
        # Sprint 7.5b (R1-8): when two or more list includes share this route and condition, each is served only by
        # the same reference; otherwise a changed reference (a renamed router variable) is a change, not a removal.
        shared = e.list_include and sum(1 for o in old if o.kind != "other" and o.list_include and o.route == e.route
                                        and o.condition == e.condition) >= 2
        if not any(n.kind != "other" and _regexy(n) == _regexy(e) and n.route == e.route
                   and (not n.condition or n.condition == e.condition) and (not shared or n.list_ref == e.list_ref)
                   for n in new):
            out.append(e)
    return out


def only_when(after, entry: Entry) -> str:
    """The condition under which the edited list still serves the entry's route ('' when it does not serve it at all).
    `after` is the edited text or its entries."""
    new = entries(after) if isinstance(after, str) or after is None else after
    for n in new or []:
        if n.kind != "other" and _regexy(n) == _regexy(entry) and n.route == entry.route and n.condition:
            return n.condition
    return ""


def removed_names(before: str | None, after: str | None) -> list[str]:
    old, new = entries(before) or [], entries(after) or []
    have = {e.name for e in new if e.name}
    return sorted({e.name for e in old if e.name and e.name not in have})


def route_display(entry: Entry) -> str:
    """The display form of an entry's own route: a path() route as written; a regex with ^ and $ dropped and named
    groups as <name> (simplified; used only for the text of a break with no index rows)."""
    text = entry.route or ""
    if entry.kind == "path":
        return text
    text = text[1:] if text.startswith("^") else text
    text = text[:-1] if text.endswith("$") else text[:-2] if text.endswith("\\Z") else text
    return re.sub(r"\(\?P<(\w+)>[^)]*\)", r"<\1>", text)


def display(entry: Entry) -> str:
    """The worker's display rule for an entry's own route (R2-2): a path() route as written, a regex through
    regex_display, so it compares equal to the tail of the row's path."""
    text = entry.route or ""
    return text if entry.kind == "path" else regex_display(text)


def regex_display(raw: str) -> str:
    """A verbatim port of lg_worker._regex_display (R2-2): a RegexPattern as a display path, ^ and $ dropped,
    (?P<name>...) as <name>, unnamed groups as <arg0>...; the raw regex prefixed 're:' when metacharacters are left over."""
    text = raw[1:] if raw.startswith("^") else raw
    if text.endswith("\\Z"):
        text = text[:-2]
    elif text.endswith("$") and not text.endswith("\\$"):
        text = text[:-1]
    out, i, unnamed = "", 0, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt.isalnum():
                return "re:" + raw
            out += nxt
            i += 2
            continue
        if c == "(":
            depth, j = 0, i
            while j < len(text):
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= len(text):
                return "re:" + raw
            group = text[i:j + 1]
            if group.startswith("(?P<"):
                out += "<" + group[4:group.index(">")] + ">"
            elif group.startswith("(?"):
                return "re:" + raw
            else:
                out += f"<arg{unnamed}>"
                unnamed += 1
            i = j + 1
            continue
        if c in ".^$*+?{}[]|)":
            return "re:" + raw
        out += c
        i += 1
    return out


def module_files(module: str) -> list[str]:
    """Relative file candidates for a dotted module name."""
    base = module.replace(".", "/")
    return [base + ".py", base + "/__init__.py"]


def _file_match(urlconf_file: str, module: str | None) -> bool:
    if not module or not urlconf_file:
        return False
    return any(urlconf_file == f or urlconf_file.endswith("/" + f) for f in module_files(module))


def claim_rows(entries_: list[Entry], rows, rel: str, prefix: str, is_root: bool,
               ambiguous: set | None = None) -> tuple[list[list], list]:
    """D6: which index rows each entry of the URLconf `rel` serves. Returns ([rows claimed by entry i], unclaimed rows).

    Row set (R1-5), method ANY left out: every row for the root URLconf; for a non-root one, its own rows plus rows
    under its prefix, or, with an empty prefix, plus the rows of the URLconfs it includes by file (step 4 then off).
    Steps, per row: 1. an own row is claimed by a plain entry with the same route whose display path is the row's
    path (and whose name agrees); 2. a row of another file by the include entry whose module file it is; 3. a remaining
    row under `/<prefix><display>` by the entry with the longest non-empty display; 4. a remaining row of another file
    by the single empty-route include entry, when there is exactly one.

    Sprint 7.5b step 0 (D11, R1-1, R1-8, R2-3), first: an own row under a list include (`list_include` {route,
    ordinal}) is claimed by the candidate entry (a list include, a pattern-list tuple, a `.urls` name; numbered in entry
    order) with that ordinal when the list is literal and the candidate count equals the number of distinct ordinals
    in the file's rows, else by the one candidate with that route. Two or more candidates with the route make the row
    ambiguous: no step claims it and its route goes into `ambiguous`. No candidate with the route: steps 1-4 as before."""
    rows = [r for r in (rows or []) if (getattr(r, "method", "") or "") != "ANY"]
    entries_ = list(entries_ or [])
    lead = "/" + (prefix or "")
    includes = [e for e in entries_ if e.is_include]
    if is_root:
        pool = rows
    elif prefix:
        pool = [r for r in rows if r.urlconf_file == rel or (r.path or "").startswith(lead)]
    else:
        pool = [r for r in rows if r.urlconf_file == rel or any(_file_match(r.urlconf_file, e.include_target) for e in includes)]
    step4 = is_root or bool(prefix)
    claimed: list[list] = [[] for _ in entries_]
    unclaimed = []
    shown = [display(e) if e.kind != "other" else "" for e in entries_]
    empties = [i for i, e in enumerate(entries_) if e.is_include and not shown[i]]
    candidates = [i for i, e in enumerate(entries_) if e.kind != "other" and e.list_include]
    literal = all(e.kind != "other" for e in entries_)
    ordinals = {(r.list_include or {}).get("ordinal") for r in rows
                if r.urlconf_file == rel and isinstance(getattr(r, "list_include", None), dict) and r.list_include}
    trust = literal and len(candidates) == len(ordinals)
    for r in pool:
        path = r.path or ""
        own = r.urlconf_file == rel
        hit = None
        li = getattr(r, "list_include", None) or {}
        if own and isinstance(li, dict) and li:
            n = li.get("ordinal")
            if trust and isinstance(n, int) and 0 <= n < len(candidates) and entries_[candidates[n]].route == li.get("route"):
                claimed[candidates[n]].append(r)
                continue
            same = [i for i in candidates if entries_[i].route == li.get("route")]
            if len(same) == 1:
                claimed[same[0]].append(r)
                continue
            if len(same) > 1:
                if ambiguous is not None:
                    ambiguous.add(li.get("route"))
                continue
        if own:
            for i, e in enumerate(entries_):
                if e.kind == "other" or e.is_include or e.route is None:
                    continue
                if (r.own_pattern or "") == e.route and path == lead + shown[i] \
                        and (not (e.name and r.url_name) or r.url_name.split(":")[-1] == e.name):
                    hit = i
                    break
        if hit is None and not own:
            matches = [i for i, e in enumerate(entries_) if e.is_include and _file_match(r.urlconf_file, e.include_target)]
            if matches:
                under = [i for i in matches if path.startswith(lead + shown[i])]
                hit = max(under or matches, key=lambda i: len(shown[i]))
        if hit is None:
            best = None
            for i, e in enumerate(entries_):
                if e.kind == "other" or not shown[i] or not path.startswith(lead + shown[i]):
                    continue
                if best is None or len(shown[i]) > len(shown[best]) or (len(shown[i]) == len(shown[best])
                                                                         and e.is_include and not entries_[best].is_include):
                    best = i
            hit = best
        if hit is None and not own and step4 and len(empties) == 1:
            hit = empties[0]
        if hit is None:
            unclaimed.append(r)
        else:
            claimed[hit].append(r)
    return claimed, unclaimed
