"""Django REST framework router registrations and `@action` decorators read from source, old against new (Sprint 7.5b,
D10 and D12). Guard side, ast only: no Django, no DRF.

Under the D2 database block a removed `router.register(...)` prefix or `@action` path would read "untested", not
"different" (the old tree is blocked, the new one answers 404), so the static check reads both texts: registrations are
paired by (router, prefix), then by (router, viewset); the index rows a registration served are found by
`claim_reg_rows` (bounded to the URLconfs that use the router's `.urls`); `action_breaks` compares one method's
`@action(...)` arguments.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from runner import django_urls

ROUTER_CLASSES = ("rest_framework.routers.SimpleRouter", "rest_framework.routers.DefaultRouter")
MAX_URLCONF_FILES = 200
DEFAULT_ROUTER = "DefaultRouter"


@dataclass
class Reg:
    router_id: str          # "<module>.<name>" for a router made in this file, the resolved dotted name for an imported one
    router_call: str        # the resolved class the router was made from ("" for an imported router)
    router_kwargs: dict     # literal keyword arguments of that call (non-literal ones as "<expr>")
    prefix: str
    viewset_text: str
    basename: str | None
    condition: str
    line: int
    router_name: str = ""   # the receiver as written (`router`, `m.router`)

    @property
    def viewset_name(self) -> str:
        return self.viewset_text.rsplit(".", 1)[-1]

    def text(self) -> str:
        base = f", basename={self.basename!r}" if self.basename is not None else ""
        return f"{self.router_name}.register({self.prefix!r}, {self.viewset_text}{base})"


@dataclass
class Reading:
    regs: list[Reg] = field(default_factory=list)
    routers: dict = field(default_factory=dict)   # router_id -> (call, kwargs, local name)
    readable: bool = True
    mentions: bool = False                        # some `.register(` call on a router (defined here or imported)


def module_of(rel: str) -> str:
    mod = rel[:-3] if rel.endswith(".py") else rel
    mod = mod.replace("/", ".")
    return mod[:-len(".__init__")] if mod.endswith(".__init__") else mod


def _literal(node):
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001
        return "<expr>"


def _routerish(name: str) -> bool:
    return "router" in name.rsplit(".", 1)[-1].lower()


def read(text: str | None, module: str) -> Reading | None:
    """The router registrations of a module (module level, under if/try with their conditions), or None when the text
    does not parse. `readable` is False when a registration cannot be read (a loop or comprehension, a non-literal
    prefix, `registry` mutation, a receiver that cannot be resolved)."""
    if not text:
        return Reading()
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    imports = django_urls._imports(tree)
    star = any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree))
    out = Reading()
    local: dict[str, str] = {}   # local name -> router_id

    def router_call(value) -> tuple[str, dict] | None:
        if not isinstance(value, ast.Call):
            return None
        dotted = django_urls._dotted(value.func)
        if dotted is None:
            return None
        full = django_urls._resolve(dotted, imports)
        if full in ROUTER_CLASSES or full.rsplit(".", 1)[-1].endswith("Router"):
            return full, {k.arg: _literal(k.value) for k in value.keywords if k.arg}
        return None

    def receiver(node) -> tuple[str, str] | None:
        """(router_id, name as written) of a `.register` receiver, or None when it cannot be resolved."""
        dotted = django_urls._dotted(node)
        if dotted is None:
            return None
        if dotted in local:
            return local[dotted], dotted
        head = dotted.split(".", 1)[0]
        if head in imports:
            return django_urls._resolve(dotted, imports), dotted
        return None

    def is_candidate(node) -> bool:
        """A `.register(` receiver that is a router: one made here, or a name (or call) that reads like a router."""
        dotted = django_urls._dotted(node)
        if dotted is not None and dotted in local:
            return True
        return _routerish(dotted or django_urls._unparse(node))

    def register_calls(node):
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "register" \
                    and is_candidate(sub.func.value):
                yield sub

    def registry_touched(node) -> bool:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Attribute) and sub.attr == "registry" and is_candidate(sub.value):
                return True
        return False

    def take(call: ast.Call, cond: list[str]) -> None:
        out.mentions = True
        got = receiver(call.func.value)
        if got is None or (star and django_urls._dotted(call.func.value) not in local):
            out.readable = False
            return
        router_id, written = got
        kw = {k.arg: k.value for k in call.keywords if k.arg}
        prefix_node = call.args[0] if call.args else kw.get("prefix")
        viewset_node = call.args[1] if len(call.args) > 1 else kw.get("viewset")
        basename_node = call.args[2] if len(call.args) > 2 else kw.get("basename")
        prefix = django_urls._string(prefix_node) if prefix_node is not None else None
        if prefix is None or viewset_node is None or any(isinstance(a, ast.Starred) for a in call.args) \
                or any(k.arg is None for k in call.keywords):
            out.readable = False
            return
        basename = None
        if basename_node is not None:
            basename = django_urls._string(basename_node)
            if basename is None:
                basename = django_urls._unparse(basename_node)
        info = out.routers.get(router_id)
        out.regs.append(Reg(router_id, info[0] if info else "", dict(info[1]) if info else {}, prefix,
                            django_urls._unparse(viewset_node), basename, " and ".join(cond), getattr(call, "lineno", 0),
                            written))

    def stmt(node, cond: list[str]) -> None:
        if isinstance(node, ast.If):
            test = django_urls._unparse(node.test)
            for s in node.body:
                stmt(s, cond + [test])
            for s in node.orelse:
                stmt(s, cond + [f"not ({test})"])
            return
        if isinstance(node, ast.Try) or (hasattr(ast, "TryStar") and isinstance(node, getattr(ast, "TryStar"))):
            for s in [*node.body, *node.orelse]:
                stmt(s, cond + ["try"])
            for h in node.handlers:
                label = f"except {django_urls._unparse(h.type)}" if h.type is not None else "except"
                for s in h.body:
                    stmt(s, cond + [label])
            for s in node.finalbody:
                stmt(s, cond)
            return
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            made = router_call(node.value) if node.value is not None else None
            if made is not None and len(targets) == 1 and isinstance(targets[0], ast.Name):
                rid = f"{module}.{targets[0].id}"
                local[targets[0].id] = rid
                out.routers[rid] = (made[0], made[1], targets[0].id)
                return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return   # only module-level registrations are read
        if registry_touched(node):
            out.mentions = True
            out.readable = False
            return
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute) \
                and node.value.func.attr == "register" and is_candidate(node.value.func.value):
            take(node.value, cond)
            for inner in node.value.args + [k.value for k in node.value.keywords]:
                if next(register_calls(inner), None) is not None:
                    out.readable = False
            return
        if next(register_calls(node), None) is not None:
            out.mentions = True
            out.readable = False   # a loop, a comprehension, a with block, an expression we do not read

    for node in tree.body:
        stmt(node, [])
    return out


# ------------------------------------------------------------------------------------------------ pairing

def pair(old: list[Reg], new: list[Reg]) -> list[tuple[Reg, Reg | None]]:
    """[(old registration, new one or None)] for every old registration, paired by (router_id, prefix) then by
    (router_id, viewset text)."""
    left = list(new)
    out = []
    unpaired = []
    for r in old:
        same = next((n for n in left if (n.router_id, n.prefix) == (r.router_id, r.prefix)), None)
        if same is not None:
            left.remove(same)
            out.append((r, same))
        else:
            unpaired.append(r)
    for r in unpaired:
        same = next((n for n in left if (n.router_id, n.viewset_text) == (r.router_id, r.viewset_text)), None)
        if same is not None:
            left.remove(same)
        out.append((r, same))
    return out


def removed(old: list[Reg], new: list[Reg]) -> list[Reg]:
    """Old registrations whose (router, prefix) no new registration serves unconditionally or under the same
    condition."""
    return [r for r in old if not any((n.router_id, n.prefix) == (r.router_id, r.prefix)
                                      and (not n.condition or n.condition == r.condition) for n in new)]


def follow_renames(old: Reading, new: Reading) -> Reading:
    """`new` with a renamed router variable read under its old id: when routers made in this file disappear and the
    same number appear, and each old one has exactly one new one made by the same call (class and arguments) and
    vice versa, the new ids are mapped back, so renaming `router` reads as no change."""
    gone = [rid for rid in old.routers if rid not in new.routers]
    fresh = [rid for rid in new.routers if rid not in old.routers]
    if not gone or len(gone) != len(fresh):
        return new
    mapping = {}
    for rid in gone:
        made = old.routers[rid][:2]
        same = [n for n in fresh if new.routers[n][:2] == made]
        back = [o for o in gone if old.routers[o][:2] == made]
        if len(same) != 1 or len(back) != 1:
            return new
        mapping[same[0]] = rid
    return Reading(regs=[replace(r, router_id=mapping.get(r.router_id, r.router_id)) for r in new.regs],
                   routers={mapping.get(k, k): v for k, v in new.routers.items()},
                   readable=new.readable, mentions=new.mentions)


def changed(old_reg: Reg, new_reg: Reg | None) -> bool:
    if new_reg is None:
        return True
    return (old_reg.prefix, old_reg.viewset_text, old_reg.basename, old_reg.condition) != \
        (new_reg.prefix, new_reg.viewset_text, new_reg.basename, new_reg.condition)


def router_changes(old: Reading, new: Reading) -> dict[str, list[str]]:
    """{router_id: [what changed]} for routers made in this file in both texts: "trailing_slash" (by truthiness),
    "default_to_simple" (DefaultRouter -> another class), "call" (any other change of the class or its arguments)."""
    out: dict[str, list[str]] = {}
    for rid, (call, kwargs, _) in old.routers.items():
        if rid not in new.routers:
            continue
        ncall, nkwargs, _ = new.routers[rid]
        what = []
        if bool(kwargs.get("trailing_slash", True)) != bool(nkwargs.get("trailing_slash", True)):
            what.append("trailing_slash")
        if call.rsplit(".", 1)[-1] == DEFAULT_ROUTER and ncall.rsplit(".", 1)[-1] != DEFAULT_ROUTER:
            what.append("default_to_simple")
        if (call, kwargs) != (ncall, nkwargs) and not what:
            what.append("call")
        if what:
            out[rid] = what
    return out


# ------------------------------------------------------------------------------------------------ rows

def _uses_router_urls(text: str, router_id: str, module: str) -> bool:
    """True when the URLconf text (of `module`) uses `<router>.urls`: the router's local name when `module` defines it,
    or a name that resolves (through absolute imports) to the router's dotted name."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    imports = django_urls._imports(tree)
    local = router_id[len(module) + 1:] if router_id.rsplit(".", 1)[0] == module else None
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "urls":
            dotted = django_urls._dotted(node.value)
            if dotted is None:
                continue
            if local is not None and dotted == local:
                return True
            if django_urls._resolve(dotted, imports) == router_id:
                return True
    return False


def reach(root: str, rel: str, before: str, router_id: str, rows) -> set[str]:
    """The URLconf files (from the rows' distinct urlconf_file values, at most MAX_URLCONF_FILES) that use the router's
    `.urls`. The edited file is read from `before`, the others from the tree."""
    files = sorted({r.urlconf_file for r in rows if r.urlconf_file and not r.urlconf_file.startswith("/")})[:MAX_URLCONF_FILES]
    out = set()
    for f in files:
        if f == rel:
            text = before
        else:
            try:
                text = (Path(root) / f).read_text(errors="replace")
            except OSError:
                continue
        if _uses_router_urls(text, router_id, module_of(f)):
            out.add(f)
    return out


def _plain_routes(text: str) -> set[str]:
    return {e.route for e in (django_urls.entries(text) or []) if e.kind != "other" and not e.is_include and e.route is not None}


def _prefix_matches(own: str, prefix: str) -> bool:
    if own.startswith("^"):
        return bool(re.match(re.escape("^" + prefix) + r"(/|\$|\\\.)", own))
    return own == prefix or own.startswith(prefix + "/")


def _owner_of(text: str, f: str, router_id: str, rows_in_file: list):
    """Review round 1 (item 1): a function telling, for a row of the URLconf `f`, whether this router served it
    ("mine"), another list include did ("other"), or the file cannot tell ("ambiguous"). A row under a list include
    is matched to the include entries of the file (by ordinal when the list is literal and the counts agree, else by
    route) whose `list_ref` is this router's `.urls`; a row under no visible include (`urlpatterns += router.urls`) is
    this router's only when the file uses no other `.urls`."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return lambda r: "ambiguous"
    imports = django_urls._imports(tree)
    module = module_of(f)
    local = router_id[len(module) + 1:] if router_id.rsplit(".", 1)[0] == module else None

    def resolves(ref: str) -> bool:
        if not ref.endswith(".urls"):
            return False
        base = ref[:-len(".urls")]
        return (local is not None and base == local) or django_urls._resolve(base, imports) == router_id
    bases = {django_urls._dotted(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "urls"}
    bases.discard(None)
    entries = django_urls.entries(text) or []
    cands = [e for e in entries if e.kind != "other" and e.list_include]
    literal = bool(entries) and all(e.kind != "other" for e in entries)
    ordinals = {(r.list_include or {}).get("ordinal") for r in rows_in_file if r.list_include}
    trust = literal and len(cands) == len(ordinals)
    alone = len(bases) <= 1 and len(cands) <= 1

    def owner(r) -> str:
        li = r.list_include or {}
        if li:
            n = li.get("ordinal")
            if trust and isinstance(n, int) and 0 <= n < len(cands) and cands[n].route == li.get("route"):
                return "mine" if resolves(cands[n].list_ref) else "other"
            same = [e for e in cands if e.route == li.get("route")]
            if same:
                hits = [resolves(e.list_ref) for e in same]
                return "mine" if all(hits) else "other" if not any(hits) else "ambiguous"
            return "mine" if alone else "ambiguous"
        return "mine" if alone else "ambiguous"
    return owner


def claim_reg_rows(root: str, rel: str, before: str, regs: list[Reg], rows) -> tuple[dict[int, list], set]:
    """R1-6: {index of a registration in `regs`: the rows it served}, and the (method, path) of rows claimed by
    registrations of more than one router (ambiguous: targets and a note, never a break). Candidates are rows of the
    URLconfs in the router's reach that sit under a list include or have an own pattern no plain entry of that
    URLconf has; the viewset's last name must equal the row's view class; a viewset registered more than once on a
    router is split by prefix, an empty prefix taking what the other registrations of that router do not."""
    rows = [r for r in (rows or []) if r.method != "ANY"]
    texts: dict[str, str] = {}

    def plain(f: str) -> set[str]:
        if f not in texts:
            if f == rel:
                texts[f] = before
            else:
                try:
                    texts[f] = (Path(root) / f).read_text(errors="replace")
                except OSError:
                    texts[f] = ""
        return _plain_routes(texts[f])
    reaches: dict[str, set] = {}
    known: dict[str, list[Reg]] = {}   # router_id -> its registrations here and in the files around it
    out: dict[int, list] = {}
    owners: dict = {}
    unsure: set = set()

    def owner(router_id: str, r) -> str:
        key = (router_id, r.urlconf_file)
        if key not in owners:
            plain(r.urlconf_file)
            owners[key] = _owner_of(texts[r.urlconf_file], r.urlconf_file, router_id,
                                    [x for x in rows if x.urlconf_file == r.urlconf_file])
        return owners[key](r)
    for i, reg in enumerate(regs):
        if reg.router_id not in reaches:
            reaches[reg.router_id] = reach(root, rel, before, reg.router_id, rows)
            known[reg.router_id] = [o for o in regs if o.router_id == reg.router_id]
            # an imported router is registered in its own module (and maybe in its URLconfs) too
            home = reg.router_id.rsplit(".", 1)[0]
            others = set(reaches[reg.router_id]) | {f for f in django_urls.module_files(home) if (Path(root) / f).exists()}
            for f in sorted(others - {rel}):
                try:
                    got = read((Path(root) / f).read_text(errors="replace"), module_of(f))
                except OSError:
                    got = None
                known[reg.router_id] += [o for o in (got.regs if got else []) if o.router_id == reg.router_id]
        files = reaches[reg.router_id]
        cands = [r for r in rows if r.urlconf_file in files and r.view_class.rsplit(".", 1)[-1] == reg.viewset_name
                 and (r.list_include or r.own_pattern not in plain(r.urlconf_file))]
        whose = {id(r): owner(reg.router_id, r) for r in cands}
        cands = [r for r in cands if whose[id(r)] != "other"]
        unsure |= {(r.method, r.path) for r in cands if whose[id(r)] == "ambiguous"}
        same = [o for o in known[reg.router_id] if o.viewset_name == reg.viewset_name]
        if len(same) == 1:
            out[i] = cands
        elif reg.prefix:
            out[i] = [r for r in cands if _prefix_matches(r.own_pattern, reg.prefix)]
        else:
            others_p = [o.prefix for o in same if o.prefix]
            out[i] = [r for r in cands if not any(_prefix_matches(r.own_pattern, p) for p in others_p)]
    by_row: dict = {}
    for i, got in out.items():
        for r in got:
            by_row.setdefault((r.method, r.path), set()).add(regs[i].router_id)
    ambiguous = {k for k, v in by_row.items() if len(v) > 1} | unsure
    return out, ambiguous


def root_rows(root: str, rel: str, before: str, router_id: str, rows) -> list:
    """DefaultRouter's api-root rows in the router's reach that this router served (rows the file cannot attribute to
    it are left out: no break)."""
    files = reach(root, rel, before, router_id, rows)
    out = []
    for f in sorted(files):
        try:
            text = before if f == rel else (Path(root) / f).read_text(errors="replace")
        except OSError:
            continue
        mine = [r for r in rows if r.urlconf_file == f]
        owner = _owner_of(text, f, router_id, mine)
        out += [r for r in mine if r.view_class.rsplit(".", 1)[-1] == "APIRootView" and r.method != "ANY" and owner(r) == "mine"]
    return out


# ------------------------------------------------------------------------------------------------ @action

@dataclass
class ActionSpec:
    methods: tuple
    detail: object
    url_path: object


def _action_of(decorators: list[str], name: str) -> ActionSpec | None:
    """The `@action(...)` of a method from its decorator texts ("@action(detail=True)"), or None when it has none."""
    for dec in decorators or []:
        text = dec.lstrip("@").strip()
        try:
            node = ast.parse(text, mode="eval").body
        except (SyntaxError, ValueError):
            continue
        if not isinstance(node, ast.Call) or django_urls._called(node.func) != "action":
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        methods = _literal(kw["methods"]) if "methods" in kw else ["get"]
        methods = tuple(sorted(str(m).lower() for m in methods)) if isinstance(methods, (list, tuple)) else ("<expr>",)
        detail = _literal(kw["detail"]) if "detail" in kw else None
        url_path = _literal(kw["url_path"]) if "url_path" in kw else name
        return ActionSpec(methods, detail, url_path)
    return None


def action_changes(before_sym, after_sym, siblings_after: list) -> tuple[str, set[str]] | None:
    """D12: what an edit did to one `@action` method: ("all", set()) when every route of it is gone (decorator removed,
    url_path or detail changed, renamed without a url_path), ("methods", {dropped methods}) when literal methods were
    dropped, None when nothing static changed. `after_sym` is None when the method is gone; `siblings_after` are the
    other functions of the edited file (a rename keeps the routes when one of them carries the same action)."""
    old_name = before_sym.qualname.rsplit(".", 1)[-1]
    old = _action_of(before_sym.decorators, old_name)
    if old is None:
        return None
    if after_sym is None:
        cls = before_sym.qualname.rsplit(".", 1)[0] if "." in before_sym.qualname else ""
        for s in siblings_after:
            if cls and s.qualname.rsplit(".", 1)[0] != cls:
                continue
            got = _action_of(s.decorators, s.qualname.rsplit(".", 1)[-1])
            if got is not None and got == old:
                return None   # renamed, routes unchanged (same url_path, methods and detail)
        return ("all", set())
    new = _action_of(after_sym.decorators, after_sym.qualname.rsplit(".", 1)[-1])
    if new is None or new.url_path != old.url_path or new.detail != old.detail:
        return ("all", set())
    if "<expr>" in old.methods or "<expr>" in new.methods:
        return None
    dropped = set(old.methods) - set(new.methods)
    return ("methods", dropped) if dropped else None
