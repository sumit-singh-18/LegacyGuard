"""The `scope` of a declared change: for which calls the change is meant (research plan v1 §4.10).

A scope is one Python expression over the function's parameter names, such as `days == 5 and unit != 'h'`. `check` reads
it with `ast` when it is declared; nothing is run then. `judge` evaluates it where the function runs, on the arguments
as they are before the call. Only True puts a call inside the scope: an error, a value that is neither True nor False,
or arguments that cannot be read leave the call outside, with the reason.

What a scope may contain: parameter names, literals, comparisons, `and`/`or`/`not`, `in`, `is`, + - * / // % & | ^,
`x if c else y`, indexing, slicing, list/set/dict/tuple displays, comprehensions, stored attributes (`order.total`,
`self.rate`), and calls to the built-ins in CALLS.

Judging must not change what the function then receives, or a real difference could disappear from both sides. So no
code of the project runs: attributes are read where they are stored (a property or a method is refused), and operators,
built-ins, loops and indexing work only on values whose exact type is one listed below, with everything they hold. Any
other value (an object of the project, a subclass, an iterator, an array) gives no answer. `len(order.lines)` and
`any(x.total > 5 for x in orders)` read stored lists and attributes and work; `len(order)` does not. The work is
counted and capped, because no time limit can stop one long operation of the interpreter.

Runs in the target interpreter (lg_worker, lg_live) and in the guard (check only). Standard library only.
"""
from __future__ import annotations

import ast
import collections
import datetime
import decimal
import enum
import fractions
import inspect
import operator
import pathlib
import re
import sys
import types
import uuid

MAX_LENGTH = 500
CALLS = {"len": len, "isinstance": isinstance, "abs": abs, "min": min, "max": max, "sorted": sorted, "any": any, "all": all,
         "str": str, "int": int, "float": float}
TYPES = {"str": str, "int": int, "float": float, "bool": bool, "bytes": bytes, "list": list, "tuple": tuple, "dict": dict,
         "set": set, "frozenset": frozenset}   # as the second argument of isinstance only (str, int and float are also calls)
KEYWORDS = {"min": {"default", "key"}, "max": {"default", "key"}, "sorted": {"reverse", "key"}}
KEYS = {"len", "abs", "str", "int", "float"}   # what key= may name
FORM = ("a scope is one Python expression over the parameter names, for example \"days == 5 and unit != 'h'\"; the only calls "
        f"allowed are {', '.join(CALLS)}")
_NODES = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub, ast.UAdd, ast.Invert, ast.BinOp, ast.Add,
          ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.BitAnd, ast.BitOr, ast.BitXor, ast.Compare, ast.cmpop, ast.IfExp,
          ast.Name, ast.Load, ast.Store, ast.Constant, ast.Attribute, ast.Subscript, ast.Slice, ast.Tuple, ast.List, ast.Set, ast.Dict,
          ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.Call, ast.keyword)
_NAMED = {"Lambda": "a lambda", "Await": "await", "Yield": "yield", "YieldFrom": "yield", "NamedExpr": "an assignment", "Pow": "`**`",
          "LShift": "`<<`", "RShift": "`>>`", "MatMult": "`@`", "Starred": "a starred value", "JoinedStr": "an f-string"}


class ScopeError(ValueError):
    pass


def check(text: str, params: list) -> ast.Expression:
    """The parsed scope. params: the function's parameter names (`self` included for a method, stars left off). Raises
    ScopeError with a message for whoever declared it."""
    text = text.strip()
    if len(text) > MAX_LENGTH:
        raise ScopeError(f"the scope is {len(text)} characters long; the limit is {MAX_LENGTH}")
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise ScopeError(f"cannot read the scope {text!r} ({getattr(exc, 'msg', None) or exc}): {FORM}") from exc
    params = set(params)
    bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    fine = set()       # Name nodes whose place already makes them right
    for node in ast.walk(tree):
        if not isinstance(node, _NODES):
            what = _NAMED.get(type(node).__name__, f"{type(node).__name__}")
            raise ScopeError(f"the scope {text!r} contains {what}, which is not allowed: {FORM}")
        if isinstance(node, ast.comprehension) and node.is_async:
            raise ScopeError(f"the scope {text!r} contains await, which is not allowed: {FORM}")
        if isinstance(node, (ast.Attribute, ast.Subscript)) and not isinstance(node.ctx, ast.Load):
            raise ScopeError(f"the scope {text!r} assigns to an attribute or an item in a loop, which is not allowed: {FORM}")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                raise ScopeError(f"the scope reads `{node.attr}`; attributes with a double underscore are not allowed")
            if isinstance(node.value, ast.Name) and node.value.id == "self":
                fine.add(node.value)
        if isinstance(node, ast.Call):
            _check_call(node, params | bound, fine)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name) or node in fine:
            continue
        if node.id.startswith("__"):
            raise ScopeError(f"the scope uses the name `{node.id}`; names with a double underscore are not allowed")
        if isinstance(node.ctx, ast.Store):
            if node.id == "self":
                raise ScopeError("the scope uses `self` as a loop variable")
        elif node.id == "self" and "self" in params:
            raise ScopeError("the scope uses `self` as a value; only its stored attributes can be read, for example \"self.rate == 2\"")
        elif node.id not in params and node.id not in bound:
            known = ", ".join(sorted(params - {"self"})) or "none"
            raise ScopeError(f"the scope uses `{node.id}`, which is not a parameter of the function (its parameters: {known})")
    if not any(isinstance(n, ast.Name) and n.id in params for n in ast.walk(tree)):
        raise ScopeError(f"the scope {text!r} reads no parameter, so it says nothing about the call. Leave it out to declare the change "
                         "for every call")
    return tree


def _check_call(node: ast.Call, taken: set, fine: set) -> None:
    name = node.func.id if isinstance(node.func, ast.Name) else None
    if name not in CALLS:
        shown = f"{name}(...)" if name else f".{node.func.attr}(...)" if isinstance(node.func, ast.Attribute) else "a call"
        raise ScopeError(f"the scope calls {shown}, which is not allowed: {FORM}")
    if name in taken:
        raise ScopeError(f"the scope calls {name}(...), but `{name}` is a name of its own here")
    fine.add(node.func)
    for k in node.keywords:
        if k.arg not in KEYWORDS.get(name, ()):
            raise ScopeError(f"the scope passes {k.arg or '**'}= to {name}(...), which is not allowed")
        if k.arg == "key":
            if not isinstance(k.value, ast.Name) or k.value.id not in KEYS or k.value.id in taken:
                raise ScopeError(f"key= in the scope can only be one of {', '.join(sorted(KEYS))}")
            fine.add(k.value)
    if name == "isinstance":
        kinds = node.args[1] if len(node.args) == 2 else None
        for kind in kinds.elts if isinstance(kinds, ast.Tuple) else [kinds]:
            if not isinstance(kind, ast.Name) or kind.id not in TYPES or kind.id in taken:
                raise ScopeError(f"isinstance in the scope takes a value and one of the types {', '.join(TYPES)} (or a tuple of them)")
            fine.add(kind)


# ---- evaluating, in the target's process ----

WORK = 500_000        # (guess) elements read per evaluation, longer texts and numbers counting for more; 0.1 to 0.2 s
MAX_SIZE = 100_000    # length of a repeated text or list, and of the padding a `%` format asks for
MAX_BITS = 100_000    # of a whole number
MAX_EXPONENT = 10_000  # of a Decimal: int() writes all its digits out
MAX_DIGITS = 5_000    # of a text given to int()
HIDDEN = "is not a parameter of the function as it is called"

_NONE = object()
_ATOMS = {type(None), type(...), bool, float, complex, datetime.date, datetime.timedelta}
_TEXTS = {str, bytes, bytearray}
_LISTS = {list, tuple, set, frozenset, collections.deque}
_DICTS = {dict, collections.OrderedDict, collections.defaultdict}
_PATHS = {pathlib.PurePosixPath, pathlib.PureWindowsPath, pathlib.PosixPath, pathlib.WindowsPath}
_SLOTTED = {fractions.Fraction, *_PATHS}    # written in Python, over values the project gave them
_TIMES = {datetime.datetime, datetime.time}
_SIZED = _TEXTS | _LISTS | _DICTS | {range}
_KNOWN = _ATOMS | _SIZED | _SLOTTED | _TIMES | {int, decimal.Decimal, uuid.UUID}
_OPS = {"Add": operator.add, "Sub": operator.sub, "Mult": operator.mul, "Div": operator.truediv, "FloorDiv": operator.floordiv,
        "Mod": operator.mod, "BitAnd": operator.and_, "BitOr": operator.or_, "BitXor": operator.xor}
_MRO, _DICT, _NAME = (type.__dict__[k].__get__ for k in ("__mro__", "__dict__", "__name__"))   # past a metaclass's own versions


def trust(*kinds) -> None:
    """The guard's own subclasses of date and datetime (the frozen clock) count as the types they stand for."""
    for kind in kinds:
        (_TIMES if issubclass(kind, datetime.datetime) else _ATOMS).add(kind)
        _KNOWN.add(kind)


def _defines(kind, name: str) -> bool:
    return any(name in _DICT(k) for k in _MRO(kind))


class _Reader:
    """What the rewritten scope calls instead of the plain operations, for one evaluation."""

    def __init__(self):
        self.left = WORK

    def spend(self, n: int) -> None:
        self.left -= n
        if self.left < 0:
            raise ScopeError("it would read more values than a scope may")

    def refuse(self, value):
        kind = type(value)
        if _defines(kind, "__next__"):
            raise ScopeError(f"a {_NAME(kind)} is an iterator, and reading it would use it up")
        raise ScopeError(f"a {_NAME(kind)} can only be read through its stored attributes: comparing, measuring or looping over it "
                         "would run its own code, which could change what the function receives")

    def plain(self, value):
        """value, once it and everything in it is of a known type."""
        stack = [value]
        self.spend(1)
        while stack:
            v = stack.pop()
            kind = type(v)
            if kind in _ATOMS:
                continue
            if kind is int:
                bits = v.bit_length()
                if bits > MAX_BITS:
                    raise ScopeError("a number is too large for a scope")
                self.spend(bits // 100)
            elif kind in _TEXTS:
                self.spend(len(v) // 1000)
            elif kind in _LISTS:
                self.spend(len(v))
                stack.extend(v)
            elif kind in _DICTS:
                self.spend(2 * len(v))
                stack.extend(v)
                stack.extend(dict.values(v))
            elif kind is range:
                self.spend(len(v))
            elif kind is decimal.Decimal:
                if v.is_finite() and abs(v.adjusted()) > MAX_EXPONENT:
                    raise ScopeError("a number is too large for a scope")
            elif kind in _TIMES:
                zone = v.tzinfo   # comparing asks it for its offset
                if not (zone is None or type(zone) is getattr(sys.modules.get("zoneinfo"), "ZoneInfo", None)
                        or type(zone) is datetime.timezone and type(zone.utcoffset(None)) is datetime.timedelta):
                    self.refuse(zone)
            elif kind in _SLOTTED:
                stored = [x.__get__(v, kind) for k in _MRO(kind) for name, x in _DICT(k).items()
                          if type(x) is types.MemberDescriptorType and _filled(x, v)]
                self.spend(len(stored))
                stack.extend(stored)
            elif kind is uuid.UUID:
                stack.append(v.int)
            else:
                self.refuse(v)
        return value

    def test(self, value):
        """value, once asking whether it is true runs no code of the project."""
        return value if type(value) in _SIZED else self.plain(value)

    def tested(self, values):
        for v in values:
            yield self.test(v)

    def size(self, value):
        return len(value) if type(value) in _SIZED else len(self.plain(value))

    def kind(self, value, kinds):
        return issubclass(type(value), kinds)      # isinstance would also ask the value's own __class__

    def whole(self, *args):
        for a in args:
            if type(self.plain(a)) in _TEXTS and len(a) > MAX_DIGITS:
                raise ScopeError("a text is too long to be read as a number")
        return int(*args)

    def op(self, name: str, a, b):
        self.plain(a)
        self.plain(b)
        if name == "Mult":
            for many, times in ((a, b), (b, a)):
                if type(many) in _TEXTS | _LISTS and type(times) in (int, bool):
                    if len(many) * times > MAX_SIZE:
                        raise ScopeError("it repeats a value more often than a scope may")
                    self.spend(max(0, len(many) * times) // 100)
        elif name == "Mod" and type(a) in _TEXTS:
            text = a if type(a) is str else a.decode("latin-1")
            widths = re.findall("[0-9]+", text)
            if "*" in text or any(len(w) > 6 for w in widths) or sum(map(int, widths)) > MAX_SIZE:
                raise ScopeError("a `%` format in it asks for a wider result than a scope may")
        return _OPS[name](a, b)

    def attr(self, obj, name: str):
        """A stored attribute, found without running a property, `__getattr__` or any other code of the project."""
        kind = type(obj)
        raw = inspect.getattr_static(obj, name, _NONE)
        if raw is _NONE:
            raise ScopeError(f"a {_NAME(kind)} has no stored attribute `{name}`")
        if not _defines(type(raw), "__get__"):
            return raw
        if type(raw) is types.MemberDescriptorType or type(raw).__name__ == "_tuplegetter":
            return raw.__get__(obj, kind)
        if type(raw) is types.GetSetDescriptorType and (raw.__objclass__ in _KNOWN or raw.__objclass__ is BaseException):
            return raw.__get__(obj, kind)
        if issubclass(kind, enum.Enum) and name in ("name", "value") and raw is inspect.getattr_static(enum.Enum, name, _NONE):
            return inspect.getattr_static(obj, f"_{name}_")
        if kind in _SLOTTED | {uuid.UUID} and type(raw) is property:
            return raw.__get__(self.plain(obj), kind)
        raise ScopeError(f"`{name}` of a {_NAME(kind)} is computed by code; a scope reads stored attributes only")

    def item(self, obj, key):
        if type(obj) in _DICTS:
            self.spend(len(obj))
            self.plain(tuple(obj))      # looking a key up compares it with the ones stored
            if not dict.__contains__(obj, key):
                raise KeyError(key)     # a defaultdict would add the key
            return dict.__getitem__(obj, key)
        return obj[key] if type(obj) in _SIZED else self.refuse(obj)

    def each(self, values, shape=None):
        if type(values) not in _SIZED:
            self.refuse(values)
        for v in values:
            self.spend(1)
            if shape:
                self.fits(v, shape)
            yield v

    def fits(self, value, shape) -> None:
        """`for a, (b, c) in ...` loops over each value once more, to take it apart."""
        if type(value) not in _SIZED:
            self.refuse(value)
        for part, inner in zip(value, shape):
            if inner:
                self.fits(part, inner)


def _filled(slot, obj) -> bool:
    try:
        slot.__get__(obj, type(obj))
    except AttributeError:
        return False
    return True


def _call(name: str, *args) -> ast.Call:
    return ast.Call(ast.Attribute(ast.Name("_lg", ast.Load()), name, ast.Load()), list(args), [])


class _Guarded(ast.NodeTransformer):
    """Every operation goes through _Reader. A value only handed on (to an attribute, an index, a loop, `is`) is not
    looked at; one that is computed with is checked whole."""

    def plain(self, node):
        node = self.visit(node)
        return node if isinstance(node, ast.Constant) else _call("plain", node)

    def test(self, node):
        return _call("test", self.visit(node))

    def visit_Attribute(self, node):
        return _call("attr", self.visit(node.value), ast.Constant(node.attr))

    def visit_Subscript(self, node):
        if isinstance(node.slice, ast.Slice):
            parts = [ast.Constant(None) if x is None else self.plain(x) for x in (node.slice.lower, node.slice.upper, node.slice.step)]
            return _call("item", self.visit(node.value), ast.Call(ast.Name("_lg_slice", ast.Load()), parts, []))
        return _call("item", self.visit(node.value), self.plain(node.slice))

    def visit_BinOp(self, node):
        return _call("op", ast.Constant(type(node.op).__name__), self.visit(node.left), self.visit(node.right))

    def visit_UnaryOp(self, node):
        return ast.UnaryOp(node.op, self.test(node.operand) if isinstance(node.op, ast.Not) else self.plain(node.operand))

    def visit_BoolOp(self, node):
        return ast.BoolOp(node.op, [*(self.test(v) for v in node.values[:-1]), self.visit(node.values[-1])])

    def visit_IfExp(self, node):
        return ast.IfExp(self.test(node.test), self.visit(node.body), self.visit(node.orelse))

    def visit_Compare(self, node):
        by_identity = [isinstance(o, (ast.Is, ast.IsNot)) for o in node.ops]
        sides = [self.visit(x) if all(by_identity[max(i - 1, 0):i + 1]) else self.plain(x) for i, x in enumerate([node.left, *node.comparators])]
        return ast.Compare(sides[0], node.ops, sides[1:])

    def visit_Set(self, node):
        return ast.Set([self.plain(x) for x in node.elts])

    def visit_Dict(self, node):
        return ast.Dict([k and self.plain(k) for k in node.keys],
                        [self.visit(v) if k else self.plain(v) for k, v in zip(node.keys, node.values)])

    def visit_comprehension(self, node):
        shape = _shape(node.target)
        return ast.comprehension(node.target, _call("each", self.visit(node.iter), *([ast.Constant(shape)] if shape else [])),
                                 [self.test(x) for x in node.ifs], 0)

    def _loops(self, node):
        return [self.visit(g) for g in node.generators]

    def visit_ListComp(self, node):
        return ast.ListComp(self.visit(node.elt), self._loops(node))

    visit_GeneratorExp = visit_ListComp     # read at once, but for any() and all()

    def visit_SetComp(self, node):
        return ast.SetComp(self.plain(node.elt), self._loops(node))

    def visit_DictComp(self, node):
        return ast.DictComp(self.plain(node.key), self.visit(node.value), self._loops(node))

    def visit_Call(self, node):
        name, args = node.func.id, node.args
        if name == "isinstance":
            return _call("kind", self.visit(args[0]), args[1])
        if name == "len" and len(args) == 1:
            return _call("size", self.visit(args[0]))
        if name in ("any", "all") and len(args) == 1:
            one = args[0]
            values = ast.GeneratorExp(self.visit(one.elt), self._loops(one)) if isinstance(one, ast.GeneratorExp) else \
                _call("each", self.visit(one))
            return ast.Call(node.func, [_call("tested", values)], [])
        if name == "int":
            return _call("whole", *(self.visit(a) for a in args))
        return ast.Call(node.func, [self.plain(a) for a in args],
                        [k if k.arg == "key" else ast.keyword(k.arg, self.plain(k.value)) for k in node.keywords])


def _shape(target):
    """None for a name, a tuple of shapes for a target that takes its value apart."""
    return tuple(_shape(x) for x in target.elts) if isinstance(target, (ast.Tuple, ast.List)) else None


_compiled: dict = {}


def _load(text: str, names):
    key = (text, tuple(names))
    if key not in _compiled:
        nodes = [n for n in ast.walk(ast.parse(text.strip(), mode="eval")) if isinstance(n, ast.Name)]
        known = {n.id for n in nodes if isinstance(n.ctx, ast.Store)} | {*names, *CALLS, *TYPES}
        missing = sorted({n.id for n in nodes} - known)
        if missing:
            raise ScopeError(f"`{missing[0]}` {HIDDEN} (it takes: {', '.join(names) or 'nothing'}); a decorator may hide its parameters, or "
                             "they were renamed")
        _compiled[key] = compile(ast.fix_missing_locations(_Guarded().visit(check(text, list(names)))), "<scope>", "eval")
    return _compiled[key]


def judge(text: str, args: dict) -> dict:
    """{"in": bool, "why": str}: whether this call lies inside the scope. args: every parameter's value, defaults filled
    in; none of them is changed. why is set when the scope gave no answer, which counts as outside."""
    try:
        value = eval(_load(text, args), {**CALLS, **TYPES, **args, "__builtins__": {}, "_lg": _Reader(), "_lg_slice": slice})  # noqa: S307
    except (KeyboardInterrupt, SystemExit):
        raise
    except ScopeError as exc:
        return {"in": False, "why": f"the scope could not be applied: {str(exc)[:300]}"}
    except BaseException as exc:  # noqa: BLE001 - also the worker's time limit
        if type(exc).__name__ == "CallTimeout":
            return {"in": False, "why": "the scope did not finish within its time limit"}
        return {"in": False, "why": f"the scope raised {type(exc).__name__}: {' '.join(str(exc).split())[:120]}".rstrip(": ")}
    if value is True or value is False:
        return {"in": value, "why": ""}
    return {"in": False, "why": f"the scope gave a value of type {_NAME(type(value))}, neither True nor False"}


def unjudged(why: str) -> dict:
    return {"in": False, "why": why}
