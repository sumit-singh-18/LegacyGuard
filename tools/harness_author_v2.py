"""M4b (plan docs/research/2026-12-12-m4b-plan.md, A1 to A3): the second scripted, no-model harness author.

M4's author (`harness_author.scripted`, kept unchanged so M4 can be repeated) drew values from annotations only. This
one also reads how the function uses each parameter (ast of the code before the edit) and builds values of that shape:

- attributes read (`p.a`, `p.a.b`) and methods called (`p.m()`) -> a namespace holding them (str, dict or list when
  the methods are all that type's methods); keys read (`p["k"]`, `p.get("k")`, `"k" in p`) -> a dict with those keys;
  loops and `len` -> a list whose elements have the loop variable's shape; `p(...)` -> a function returning a drawn
  value; constants `p` is compared with -> drawn often; `isinstance(p, C)` and project-class annotations -> an
  instance of C built through its constructor: a literal call found in the repository (tests first), else arguments
  drawn for its signature at run time.
- methods: `self` is built only through the class's constructor (the same two ways), never without `__init__`; when
  that fails in a sample, the harness leaves `self` out and the tool builds it (then it counts as a placeholder).
- feedback rounds (A2): given the last validation report, the conditions guarding the statements it did not reach are
  read the same way, and their shapes and constants are drawn first in most samples. After an invalid report the
  author drops constructors (the usual cause) and keeps shapes only.

Everything here is static text; the harness it writes resolves classes in the target's module at run time.
"""
from __future__ import annotations

import ast
import os
import re
import subprocess

from harness_author import HELPERS, _literal, _split_union, expr

MAX_CALLS = 6           # literal constructor calls kept per class
MAX_FILES = 200         # files searched for them
MAX_CONSTS = 12         # compared constants kept per value
BUILTIN_ANN = {"int", "float", "bool", "str", "bytes", "bytearray", "Decimal", "decimal.Decimal", "list", "List",
               "Sequence", "Iterable", "MutableSequence", "Collection", "set", "Set", "frozenset", "FrozenSet",
               "AbstractSet", "tuple", "Tuple", "dict", "Dict", "Mapping", "MutableMapping", "Any", "object"}
STR_METHODS = set(dir(str)) - set(dir(object))
DICT_METHODS = set(dir(dict)) - set(dir(object))
LIST_METHODS = set(dir(list)) - set(dir(object))


# ---------------------------------------------------------------- usage analysis (static)

def _node() -> dict:
    return {"attrs": {}, "keys": {}, "methods": [], "elem": None, "iter": False, "called": False, "consts": [],
            "classes": [], "none": False, "num": False, "truthy": False, "text": False}


def _const_ok(v) -> bool:
    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
        return False  # repr is not Python
    return isinstance(v, (int, float, str, bytes, bool, type(None))) and (not isinstance(v, (str, bytes)) or len(v) <= 60)


class _Usage(ast.NodeVisitor):
    """Usage trees for the given root names, from one function (or from guard conditions)."""

    def __init__(self, roots: list[str]):
        self.trees = {r: _node() for r in roots}
        self.alias: dict[str, tuple] = {r: (r,) for r in roots}

    def path(self, e) -> tuple | None:
        if isinstance(e, ast.Name):
            return self.alias.get(e.id)
        if isinstance(e, ast.Attribute):
            p = self.path(e.value)
            return p + ("." + e.attr,) if p else None
        if isinstance(e, ast.Subscript):
            p = self.path(e.value)
            k = e.slice
            if p and isinstance(k, ast.Constant) and isinstance(k.value, (str, int)):
                return p + (("[", k.value),)
            return p + ("*",) if p else None
        if isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "get" and e.args \
                and isinstance(e.args[0], ast.Constant) and isinstance(e.args[0].value, (str, int)):
            p = self.path(e.func.value)
            return p + (("[", e.args[0].value),) if p else None
        return None

    def at(self, p: tuple) -> dict:
        n = self.trees[p[0]]
        for step in p[1:]:
            if step == "*":
                n["iter"] = True
                n["elem"] = n["elem"] or _node()
                n = n["elem"]
            elif isinstance(step, tuple):
                n = n["keys"].setdefault(step[1], _node())
            else:
                n = n["attrs"].setdefault(step[1:], _node())
        return n

    def visit_Attribute(self, e):
        p = self.path(e)
        if p:
            self.at(p)
        self.generic_visit(e)

    def visit_Subscript(self, e):
        p = self.path(e)
        if p:
            self.at(p)
        self.generic_visit(e)

    def visit_Call(self, e):
        f = e.func
        if isinstance(f, ast.Attribute):
            p = self.path(f.value)
            if p and f.attr != "get":
                n = self.at(p)
                n["attrs"].pop(f.attr, None)
                if f.attr not in n["methods"]:
                    n["methods"].append(f.attr)
                for a in e.args:  # p.startswith("x"), p.endswith(...): the argument is a constant of p's kind
                    if isinstance(a, ast.Constant) and _const_ok(a.value) and f.attr in STR_METHODS:
                        self._const(n, a.value)
                for a in e.args:
                    self.visit(a)
                return
            if p and f.attr == "get":
                self.path(e) and self.at(self.path(e))
        elif isinstance(f, ast.Name):
            p = self.alias.get(f.id)
            if p:
                self.at(p)["called"] = True
            if f.id == "isinstance" and len(e.args) == 2:
                p = self.path(e.args[0])
                if p:
                    names = e.args[1].elts if isinstance(e.args[1], ast.Tuple) else [e.args[1]]
                    n = self.at(p)
                    for c in names:
                        name = ast.unparse(c)
                        if name not in n["classes"]:
                            n["classes"].append(name)
            if f.id in ("range", "int", "float", "round", "abs", "divmod", "math.floor") and e.args:
                for a in e.args:
                    p = self.path(a)
                    if p:
                        self.at(p)["num"] = True
            if f.id in ("len", "list", "tuple", "sorted", "enumerate", "iter", "set", "sum", "max", "min") and e.args:
                p = self.path(e.args[0])
                if p:
                    self.at(p + ("*",))
        self.generic_visit(e)

    def _const(self, n: dict, v) -> None:
        if v not in n["consts"] and len(n["consts"]) < MAX_CONSTS:
            n["consts"].append(v)

    def visit_BinOp(self, e):
        texty = isinstance(e.op, (ast.Mod, ast.Add)) and any(isinstance(x, ast.Constant) and isinstance(x.value, str)
                                                             for x in (e.left, e.right))
        if texty and isinstance(e.op, ast.Add):
            for x in (e.left, e.right):
                p = self.path(x)
                if p:
                    self.at(p)["text"] = True  # added to a string constant: a string
        if not texty:
            for x in (e.left, e.right):
                p = self.path(x)
                if p:
                    self.at(p)["num"] = True
        self.generic_visit(e)

    def visit_AugAssign(self, e):
        p = self.path(e.target)
        if p and not isinstance(e.op, ast.Add):
            self.at(p)["num"] = True
        self.generic_visit(e)

    def visit_Compare(self, e):
        sides = [e.left, *e.comparators]
        for i, op in enumerate(e.ops):
            a, b = sides[i], sides[i + 1]
            if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                for x in (a, b):
                    p = self.path(x)
                    if p:
                        self.at(p)["num"] = True
            for x, y in ((a, b), (b, a)):
                p = self.path(x)
                if not p:
                    continue
                n = self.at(p)
                if isinstance(y, ast.Constant):
                    if y.value is None:
                        n["none"] = True
                    elif _const_ok(y.value):
                        if isinstance(op, (ast.In, ast.NotIn)) and x is b and isinstance(y.value, (str, int)):
                            self.at(p + (("[", y.value),))  # "k" in p: a key
                        else:
                            self._const(n, y.value)
                elif isinstance(y, (ast.Tuple, ast.List, ast.Set)) and x is a:
                    for el in y.elts:
                        if isinstance(el, ast.Constant) and _const_ok(el.value):
                            self._const(n, el.value)
        self.generic_visit(e)

    def visit_For(self, e):
        self._loop(e.target, e.iter)
        self.generic_visit(e)

    def visit_comprehension(self, e):
        self._loop(e.target, e.iter)
        self.generic_visit(e)

    def _loop(self, target, it):
        p = self.path(it)
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and it.func.attr in ("items", "values", "keys"):
            q = self.path(it.func.value)
            if q:
                self.at(q)["methods"].append(it.func.attr) if it.func.attr not in self.at(q)["methods"] else None
                p = None
        if p:
            self.at(p + ("*",))
            if isinstance(target, ast.Name):
                self.alias[target.id] = p + ("*",)

    def visit_Assign(self, e):
        p = self.path(e.value)
        if p:
            self.at(p)
            for t in e.targets:
                if isinstance(t, ast.Name):
                    self.alias[t.id] = p
        self.generic_visit(e)


def _function(source: str):
    try:
        tree = ast.parse(_dedent(source))
    except SyntaxError:
        return None
    return next((n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))), None)


def _dedent(src: str) -> str:
    lines = (src or "").splitlines()
    pad = min((len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()), default=0)
    return "\n".join(ln[pad:] for ln in lines)


def usage(source: str, names: list[str]) -> dict:
    fn = _function(source)
    u = _Usage(names)
    if fn is not None:
        for stmt in fn.body:
            u.visit(stmt)
    return _clean(u.trees)


def _clean(trees: dict) -> dict:
    """Plain data (repr-safe) for the harness text."""
    def c(n):
        return {"attrs": {k: c(v) for k, v in n["attrs"].items()}, "keys": {k: c(v) for k, v in n["keys"].items()},
                "methods": list(n["methods"]), "elem": c(n["elem"]) if n["elem"] else None, "iter": n["iter"],
                "called": n["called"], "consts": list(n["consts"]), "classes": list(n["classes"]), "none": n["none"],
                "num": n["num"], "truthy": n["truthy"], "text": n["text"]}
    return {k: c(v) for k, v in trees.items()}


def focus(t, report: dict | None, names: list[str]) -> dict:
    """A2: usage trees read from the conditions guarding the statements the last validation did not reach."""
    unreached = ((report or {}).get("reach") or {}).get("unreached") or []
    if not unreached:
        return {}
    try:
        from runner import feedback
        chains = feedback.diagnose(t.source, t.source_start, [list(g) for g in unreached])
    except Exception:  # noqa: BLE001 - no focus, plain shapes
        return {}
    u = _Usage(names)
    for ch in chains:
        for cond in ch.get("conds") or []:
            test = getattr(cond, "test", None)
            if isinstance(test, ast.AST):
                u.visit(test)
                # a bare truth test on a path (if p.x:, if not p:) wants it non-empty / truthy, or empty when negated
                bare = test.operand if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) else test
                p = u.path(bare)
                if p:
                    want = bool(cond.need) != (bare is not test)
                    n = u.at(p)
                    if want:
                        n["truthy"] = True
                    else:
                        u._const(n, None)
    return {k: v for k, v in _clean(u.trees).items() if _interesting(v)}


def _interesting(n: dict) -> bool:
    return bool(n["attrs"] or n["keys"] or n["methods"] or n["elem"] or n["iter"] or n["called"] or n["consts"]
                or n["classes"] or n["none"] or n["num"] or n["truthy"])


# ---------------------------------------------------------------- constructor calls written in the repository

def _class_names(ann: str | None, n: dict | None) -> list[str]:
    out = []
    if ann:
        a, _ = _split_union(ann)
        base = re.sub(r"^(typing|collections\.abc)\.", "", a.split("[")[0])
        if base and base not in BUILTIN_ANN and re.fullmatch(r"[A-Za-z_][\w.]*", base) and base[0].isupper():
            out.append(base)
    for c in (n or {}).get("classes") or []:
        if re.fullmatch(r"[A-Za-z_][\w.]*", c) and c.split(".")[-1][:1].isupper() and c not in out:
            out.append(c)
    return out


def literal_calls(root: str | None, class_name: str) -> list:
    """[(args, kwargs)] of calls `ClassName(...)` written with literal arguments only, tests first."""
    if not root:
        return []
    short = class_name.split(".")[-1]
    try:
        files = subprocess.run(["git", "-C", root, "grep", "-l", "-w", short, "--", "*.py"], capture_output=True,
                               text=True, timeout=20).stdout.split()
    except (OSError, subprocess.SubprocessError):
        files = []
    files.sort(key=lambda f: (not re.search(r"(^|/)tests?(/|_)|test_", f), f))
    out: list = []
    for rel in files[:MAX_FILES]:
        try:
            tree = ast.parse(open(os.path.join(root, rel), encoding="utf-8", errors="replace").read())
        except (OSError, SyntaxError, ValueError):
            continue
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            name = n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id if isinstance(n.func, ast.Name) else ""
            if name != short or any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords):
                continue
            try:
                args = [ast.literal_eval(a) for a in n.args]
                kwargs = {k.arg: ast.literal_eval(k.value) for k in n.keywords}
            except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                continue
            call = (args, kwargs)
            if call not in out and repr(call).__len__() < 400:
                out.append(call)
            if len(out) >= MAX_CALLS:
                return out
    return out


def init_usage(root: str | None, file: str, class_name: str) -> dict:
    """{parameter: usage tree} of the class's __init__, when the class is defined in the target's own file."""
    if not root:
        return {}
    try:
        tree = ast.parse(open(os.path.join(root, file), encoding="utf-8", errors="replace").read())
    except (OSError, SyntaxError, ValueError):
        return {}
    parts, scope = class_name.split("."), tree.body
    cls = None
    for part in parts:
        cls = next((n for n in scope if isinstance(n, ast.ClassDef) and n.name == part), None)
        if cls is None:
            return {}
        scope = cls.body
    init = next((n for n in scope if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
    if init is None:
        return {}
    names = [a.arg for a in init.args.posonlyargs + init.args.args + init.args.kwonlyargs][1:]
    u = _Usage(names)
    for stmt in init.body:
        u.visit(stmt)
    return _clean(u.trees)


# ---------------------------------------------------------------- the harness text

RUNTIME = '''

import importlib
import inspect
import types

_MOD = []


def _module():
    if not _MOD:
        _MOD.append(importlib.import_module(MODULE))
    return _MOD[0]


def _resolve(name):
    obj = _module()
    for part in name.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    return obj if isinstance(obj, type) else None


def _construct(rng, name, depth):
    """An instance of the named class through its constructor, or None: a literal call from the repository, else
    arguments drawn for the constructor's signature."""
    cls = _resolve(name)
    if cls is None or depth > 2:
        return None
    return _instance(rng, cls, CALLS.get(name) or [], depth, INITS.get(name) or {})


def _instance(rng, cls, calls, depth, init=None):
    if calls and rng.bool(0.7):
        args, kwargs = calls[rng.int(0, len(calls) - 1)]
        try:
            return cls(*args, **kwargs)
        except Exception:
            pass
    try:
        sig = inspect.signature(cls)
    except (TypeError, ValueError):
        sig = None
    for _ in range(2):
        kwargs = {}
        if sig is not None:
            for p in sig.parameters.values():
                if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                    continue
                if p.default is not p.empty and rng.bool(0.6):
                    continue
                if init and p.name in init:
                    kwargs[p.name] = _shape(rng, init[p.name], depth + 1)
                else:
                    kwargs[p.name] = _for_annotation(rng, p.annotation, depth + 1)
        try:
            return cls(**kwargs)
        except Exception:
            continue
    return None


def _for_annotation(rng, ann, depth):
    if ann is inspect.Parameter.empty:
        return _any(rng)
    if ann in (int,):
        return rng.int(-100, 100)
    if ann in (str,):
        return rng.string(min=0, max=8)
    if ann in (bool,):
        return rng.bool()
    if ann in (float,):
        return rng.float(-100.0, 100.0)
    if isinstance(ann, type) and ann.__module__ not in ("builtins", "typing", "inspect") and depth <= 2:
        made = _instance(rng, ann, [], depth)
        if made is not None:
            return made
    return _any(rng)


def _fn(value):
    return lambda *a, **k: value


BUILTIN = {"int": lambda g: g.int(-100, 100), "float": lambda g: g.float(-100.0, 100.0),
           "str": lambda g: g.string(min=0, max=10), "bytes": lambda g: g.bytes(0, 10), "bool": lambda g: g.bool(),
           "list": lambda g: g.list(_any, 0, 4), "tuple": lambda g: tuple(g.list(_any, 0, 4)),
           "dict": lambda g: _dict(g.list(lambda h: (h.string(min=1, max=5), _any(h)), 0, 3)),
           "set": lambda g: _set(g.list(lambda h: h.int(-9, 9), 0, 4))}


def _number(rng, n):
    v = rng.int(-50, 1000) if rng.bool(0.7) else rng.float(-50.0, 1000.0)
    if n.get("truthy") and not v:
        v = 1
    return v


def _shape(rng, n, depth=0):
    """A value shaped by usage tree n."""
    if n is None:
        return _any(rng)
    if n.get("truthy") and not (n["attrs"] or n["keys"] or n["methods"] or n["elem"] or n["iter"] or n["num"]
                                or n["classes"] or n["called"]):
        for _ in range(4):  # a bare truth test with no other use: any truthy value
            v = _any(rng)
            if v:
                return v
        return 1
    if n["none"] and rng.bool(0.15):
        return None
    if n["consts"] and rng.bool(0.45):
        return n["consts"][rng.int(0, len(n["consts"]) - 1)]
    if n["classes"] and rng.bool(0.6):
        name = n["classes"][rng.int(0, len(n["classes"]) - 1)]
        if name in BUILTIN:
            return BUILTIN[name](rng)
        made = None if SAFE else _construct(rng, name, depth)
        if made is not None:
            return made
    if n.get("text") and not (n["attrs"] or n["keys"] or n["called"]) and rng.bool(0.85):
        return rng.string(min=0, max=10)
    if n["num"] and not (n["attrs"] or n["keys"] or n["elem"] or n["called"]) and rng.bool(0.8):
        return _number(rng, n)
    if depth > 3:
        return _any(rng)
    methods = set(n["methods"])
    if n["called"]:
        return _fn(_any(rng))
    if methods and not n["attrs"] and methods <= STR_METHODS and not n["keys"]:
        return rng.string(min=0, max=12)
    if n["keys"] or (methods and methods <= DICT_METHODS and not n["attrs"]):
        out = {}
        for k, sub in n["keys"].items():
            if rng.bool(0.85):
                out[k] = _shape(rng, sub, depth + 1)
        for _ in range(rng.int(0, 2)):
            out[rng.string(min=1, max=5)] = _shape(rng, n["elem"], depth + 1) if n["elem"] else _any(rng)
        return out
    if n["attrs"] or methods - LIST_METHODS:
        ns = types.SimpleNamespace()
        for a, sub in n["attrs"].items():
            setattr(ns, a, _shape(rng, sub, depth + 1))
        for m in methods:
            setattr(ns, m, _fn(_any(rng)))
        return ns
    if n["iter"] or n["elem"] or methods:
        return rng.list(lambda g: _shape(g, n["elem"], depth + 1), 0, 4)
    return _any(rng)


STR_METHODS = set(dir(str)) - set(dir(object))
DICT_METHODS = set(dir(dict)) - set(dir(object))
LIST_METHODS = set(dir(list)) - set(dir(object))
'''


def returned_inner(t) -> tuple[str, list[str]] | None:
    """(name, parameter names) of a nested function holding a changed statement that the target returns by name;
    plain functions only (A4: the harness's call() then calls it with drawn arguments)."""
    fn = _function(t.source)
    if fn is None or not t.source_start:
        return None
    rows = {n for lo, hi in t.old_gate or [] for n in range(lo, hi + 1)}
    returned = {r.value.id for r in ast.walk(fn) if isinstance(r, ast.Return) and isinstance(r.value, ast.Name)}
    for n in ast.walk(fn):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n is not fn and n.name in returned:
            span = range(n.lineno + t.source_start - 1, (n.end_lineno or n.lineno) + t.source_start)
            if rows & set(span):
                names = [a.arg for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs]
                return n.name, names
    return None


def _inner_usage(t, name: str, params: list[str]) -> dict:
    fn = _function(t.source)
    for n in ast.walk(fn) if fn else []:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name and n is not fn:
            u = _Usage(params)
            for stmt in n.body:
                u.visit(stmt)
            return _clean(u.trees)
    return {}


CALL_INNER = '''

def call(target, record):
    """The target returns a function holding the changed lines: call it with the drawn arguments."""
    kw = dict(record["kwargs"])
    inner = kw.pop("_inner", {})
    got = target(**kw)
    if callable(got) and not isinstance(got, type):
        return got(**inner)
    return got
'''


def scripted(t, module: str = "", root: str | None = None, report: dict | None = None) -> str:
    """The harness text for target t. module: the target's import name; root: the baseline tree (for constructor calls);
    report: the last validation report for this target (a feedback round), or None for the first round."""
    params = [p for p in t.params if (p.get("name") or "") and not p["name"].startswith("*")]
    names = [p["name"] for p in params]
    use = usage(t.source, names)
    safe = bool(report) and not report.get("valid", False)  # after an invalid harness: no constructors
    fc = focus(t, report, names) if report else {}
    owner = t.qualname.rsplit(".", 1)[0] if "." in t.qualname and names[:1] in (["self"], ["cls"]) else ""
    calls: dict = {}
    inits: dict = {}
    if not safe:
        wanted = [c for p in params if p["name"] not in ("self", "cls")
                  for c in _class_names(p.get("annotation"), use.get(p["name"]))]
        wanted += [c for n in fc.values() for c in n.get("classes", [])]
        if owner and names[0] == "self":
            wanted.insert(0, owner)
        for c in dict.fromkeys(wanted):
            calls[c] = literal_calls(root, c)
            inits[c] = init_usage(root, t.file, c)
    lines = [f'"""Scripted (no model) harness v2 for {t.file}::{t.qualname}, written by tools/harness_author_v2.py'
             f'{" (feedback round)" if report else ""}."""',
             "import decimal", "", f'TARGET = "{t.file}::{t.qualname}"', f"MODULE = {module!r}",
             f"SAFE = {safe!r}", f"USE = {use!r}", f"FOCUS = {fc!r}", f"CALLS = {calls!r}", f"INITS = {inits!r}", HELPERS, RUNTIME, "",
             "def generate(rng):", "    out = {}"]
    if fc:
        lines.append("    aim = rng.bool(0.7)")
    else:
        lines.append("    aim = False")
    if owner and names[0] == "self" and not safe:
        lines += [f"    me = _construct(rng, {owner!r}, 0)", "    if me is not None:", '        out["self"] = me']
    for p in params:
        name = p["name"]
        if name in ("self", "cls"):
            continue
        ok, value = _literal(p.get("default"))
        ann = p.get("annotation")
        classes = _class_names(ann, use.get(name))
        typed = bool(ann) and not classes and re.sub(r"^(typing|collections\.abc)\.", "",
                                                     _split_union(ann)[0].split("[")[0]) in BUILTIN_ANN - {"Any", "object"}
        default_draw = expr(ann) if typed else f"_shape(rng, USE[{name!r}])"
        if not ann and ok and type(value) in (bool, int, float, str, bytes):
            # no annotation, but a literal default says the type: draw that type most of the time
            default_draw = f"({expr(type(value).__name__)} if rng.bool(0.6) else _shape(rng, USE[{name!r}]))"
        line = f"    out[{name!r}] = {default_draw}"
        if name in fc:
            line = f"    out[{name!r}] = _shape(rng, FOCUS[{name!r}]) if aim else {default_draw}"
        lines.append(line)
        if ok:
            lines.append(f"    if rng.bool(0.3):\n        out[{name!r}] = {value!r}")
    inner = returned_inner(t) if not owner else None
    tail = ""
    if inner:
        iname, iparams = inner
        iuse = _inner_usage(t, iname, iparams)
        lines.append(f"    INNER = {iuse!r}")
        lines.append(f"    out['_inner'] = {{k: _shape(rng, INNER.get(k)) for k in {iparams!r} if rng.bool(0.9)}}")
        tail = CALL_INNER
    # explicit form: a parameter named "args" or "kwargs" must not read as the record's own keys
    lines.append('    me = out.pop("self", None)')
    lines.append('    rec = {"kwargs": out}')
    lines.append('    if me is not None:\n        rec["self"] = me')
    lines.append("    return rec")
    return "\n".join(lines) + "\n" + tail
