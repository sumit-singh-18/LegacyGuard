"""/legacyguard:characterize <file[::qualname]> (Sprint 7.7, ROADMAP D3): characterization tests for a file.

Guard side; never runs project code in this process. Each function's inputs (the behavioural diff's own pipeline:
harvested test args, repo examples, grid, Hypothesis) run three times on the working tree in fresh cold workers: once
with the guard's frozen clock and seeds (run A), twice without them, with other hash seeds and working folders (B, C).
An input is kept only when the three agree exactly, nothing was blocked, stubbed or timed out, it entered the function
body, and it is not a low-entropy result that drew randomness or read the clock. Selection: one case per outcome class,
then a greedy cover of planted bugs over inputs (our adaptation of Fraser & Zeller 2010, section 4). Only values with
an exact literal and no absolute path of this machine are written. The file is run under pytest in the OS sandbox;
failing or unrun cases are removed and it runs again; only then does it replace the old file, and its sha256 is
recorded in .legacyguard/characterize.json (the test-file checks skip a file that matches that record, R2-2).

The tests pin current behaviour, not correct behaviour (Feathers). Nothing goes into session.json (D11).
"""
from __future__ import annotations

import ast
import concurrent.futures as cf
import contextlib
import datetime as _dt
import hashlib
import json
import os
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from guardlib import checks, paths, pytestgen, symbols
from guardlib import config as cfgmod
from indexer.coverage_map import load_harvest
from runner import affected_tests, examples, mutants, noise, os_sandbox
from runner import diff

CHARACTERIZE_DEADLINE_S = 90
SHARE_INPUTS_S = 15
SHARE_MATRIX_S = 15
SHARE_PYTEST_S = 25
MARGIN_S = 5
CALL_LIMIT_S = 1.5
MAX_FUNCTIONS = 8
MAX_INPUTS = 60
MAX_CASES = 10
MUTANTS = 16
MAX_ROUNDS = 3
MIN_RUNS_S = 8
MIN_MATRIX_S = 5
MIN_ROUND_S = 8
IMPORT_ESTIMATE_S = 2.0
MUTANT_CALL_S = 0.5
PROBE_ABOVE = 3            # more functions than this: a probe run measures import time first
LOW_INT = 16               # |int| at most this is a low-entropy result
LOW_STR = 2
LOW_ITEMS = 4
OUT_DIR = ("tests", "legacyguard")
PREFIX = "test_characterize_"
CANDIDATE = "_lgcandidate_"
LOCK_NAME = "characterize.lock"
MARK = "# legacyguard-characterize: qualname="
HEADER_LINE = re.compile(r"^legacyguard-characterize: target=(?P<target>.+?) digest=sha256:(?P<digest>[0-9a-f]{64})$", re.M)
SOURCE_RANK = {"tests": 0, "examples": 1, "carved": 1}
NO_SELF = "no writable self (constructor needs values the guard could not write)"
TIME_NOTE = "not run in this call (time); run again with ::qualname"
COUNT_CAP_NOTE = f"not run in this call (at most {MAX_FUNCTIONS} functions per run); run again with ::qualname"
LOW_ENTROPY = "reads randomness or the clock; its result could match by chance"
DUNDER = re.compile(r"^__\w+__$")
SANDBOX_ERRNOS = {1, 13, 30}  # EPERM, EACCES, EROFS


class Refused(Exception):
    """A refusal before any work (or the lock held): the message is shown to the developer as it is."""


@dataclass
class FnReport:
    qualname: str
    cases: int = 0
    note: str = ""            # why there are none, or what the cases cover
    classes: int = 0
    mutants_total: int = 0
    mutants_killed: int = 0
    survived: list = field(default_factory=list)
    on: str = ""              # for methods: the constructor the cases use
    dropped: dict = field(default_factory=dict)  # this function's dropped inputs by reason


@dataclass
class Report:
    rel: str
    out: str = ""
    written: bool = False
    stop: str = ""            # why nothing was written
    functions: list = field(default_factory=list)   # FnReport
    dropped: dict = field(default_factory=dict)     # reason -> count
    causes: dict = field(default_factory=dict)      # disagreement cause -> inputs
    removed: list = field(default_factory=list)     # (case, first line of the failure)
    notes: list = field(default_factory=list)
    seeds: tuple = ()
    sandbox: str = ""
    folder: str = ""
    timings: dict = field(default_factory=dict)
    budget_hit: list = field(default_factory=list)
    force: bool = False
    kept_failing: dict = field(default_factory=dict)  # qualname -> kept (merged) cases that fail under pytest now

    @property
    def total_cases(self) -> int:
        return sum(f.cases for f in self.functions)


@dataclass
class Cand:
    qualname: str
    index: int                # position in run A
    item: dict
    outcome: dict
    kind: str                 # returns | raises
    param: str                # the pytest.param source without its id
    imports: set
    rank: tuple
    key: tuple
    recipe: object = None
    ctor: str = ""
    mpos: int = -1            # position among the inputs of the planted-bug run


class _Clock:
    def __init__(self, started: float | None):
        self.started = started if started is not None else time.monotonic()
        self.deadline = self.started + CHARACTERIZE_DEADLINE_S
        self.prep_s = 0.0

    def left(self) -> float:
        return self.deadline - time.monotonic()

    def avail(self, share: float, calls_after: int = 0) -> float:
        """What a phase may take: its share, or what is left minus the margin and the folder prepares still to come."""
        return min(share, self.left() - MARGIN_S - self.prep_s * calls_after)


# ---- target and files ----

def output_name(rel: str) -> str:
    """tests/legacyguard file name (R1-5): the relative path joined with `__`, .py dropped; a 6-hex sha256 of the path
    appended when a part itself contains `__`."""
    parts = rel[:-3].split("/")
    name = PREFIX + "__".join(parts)
    if any("__" in p for p in parts):
        name += "_" + hashlib.sha256(rel.encode()).hexdigest()[:6]
    return name + ".py"


def _check_target(cfg, rel: str) -> str:
    rel = (rel or "").strip()
    if not rel:
        raise Refused("Usage: /legacyguard:characterize <file[::qualname]> [force]")
    root = Path(cfg.root).resolve()
    path = (root / rel).resolve() if not os.path.isabs(rel) else Path(rel).resolve()
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        raise Refused(f"{rel} is outside the project ({cfg.root}).") from None
    if not rel.endswith(".py"):
        raise Refused(f"{rel} is not a Python file.")
    if not path.is_file():
        raise Refused(f"{rel}: no such file.")
    if rel == ".legacyguard" or rel.startswith(".legacyguard/"):
        raise Refused(f"{rel} is in LegacyGuard's own folder.")
    if not paths.in_scope(rel, cfg.raw.get("scope", ".")):
        raise Refused(f"{rel} is outside the guarded scope ({cfg.raw.get('scope')}).")
    if checks.is_test_path(rel):
        raise Refused(f"{rel} is a test file; characterize writes tests for application code.")
    return rel


def split_target(target: str) -> tuple[str, str | None]:
    if "::" in target:
        rel, qual = target.split("::", 1)
        return rel, (qual.strip() or None)
    return target, None


def _is_overload_stub(sym) -> bool:
    """A typing `@overload` stub: a bare decorator whose last dotted part is `overload` (`overload`, `typing.overload`,
    `typing_extensions.overload`, `t.overload`); a call such as `@overload_handler(...)` or `@overload()` is not one."""
    for dec in getattr(sym, "decorators", None) or []:
        dec = dec.strip()
        if "(" in dec:
            continue
        if dec.rsplit(".", 1)[-1] == "overload":
            return True
    return False


def _is_accessor(sym) -> bool:
    """A property's `@<name>.setter`, `.deleter` or `.getter` definition; it shares the getter's qualname."""
    name = sym.qualname.rsplit(".", 1)[-1]
    return any(dec.strip() in (f"{name}.setter", f"{name}.deleter", f"{name}.getter") for dec in sym.decorators or [])


def _functions(text: str) -> tuple[list, list, list]:
    """(symbols to characterize, [(qualname, why skipped)], notes). Module functions and methods of classes (top-level
    or nested); nested functions, classes and dunder methods are skipped (D6). One symbol per qualname: `@overload`
    stubs and property setters/deleters/getters are dropped, and of the definitions left the last one in source order
    is kept (the binding a top-to-bottom import leaves)."""
    syms = symbols.extract(text)[0]
    kinds = {s.qualname: s.kind for s in syms}
    stubs: dict = {}
    accessors: dict = {}
    rest = []
    for s in syms:
        if s.kind == "class":
            continue
        if _is_overload_stub(s):
            stubs[s.qualname] = stubs.get(s.qualname, 0) + 1
            continue
        if s.kind == "method" and _is_accessor(s):
            accessors[s.qualname] = accessors.get(s.qualname, 0) + 1
            continue
        rest.append(s)
    last: dict = {}
    count: dict = {}
    for s in rest:
        last[s.qualname] = s
        count[s.qualname] = count.get(s.qualname, 0) + 1
    keep, skipped, notes = [], [], []
    seen: set = set()
    for s in syms:  # source order of first appearance, so a qualname keeps its place
        q = s.qualname
        if s.kind == "class" or q in seen:
            continue
        seen.add(q)
        if q not in last:
            if q in stubs:
                skipped.append((q, "only `@overload` stubs (no implementation in this file)"))
            elif q in accessors:
                skipped.append((q, "a property accessor without its @property definition"))
            continue
        k = last[q]
        parent = q.rsplit(".", 1)[0] if "." in q else ""
        if parent and kinds.get(parent) != "class":
            skipped.append((q, "a nested function"))
            continue
        if DUNDER.match(k.name):
            skipped.append((q, "a dunder method (D6)"))
            continue
        if q in stubs:
            notes.append(f"{q}: {stubs[q]} `@overload` stubs skipped; the implementation is characterized")
        if q in accessors:
            notes.append(f"{q}: property setter/deleter skipped; the getter is characterized")
        if count[q] > 1:
            notes.append(f"{q}: defined {count[q]} times in the file; the last definition (line {k.line_start}) is "
                         "characterized")
        keep.append(k)
    return keep, skipped, notes


def digest_of(text: str) -> str:
    return hashlib.sha256(HEADER_LINE.sub(lambda m: m.group(0)[:m.start("digest") - m.start()], text).encode("utf-8")).hexdigest()


def read_header(text: str) -> dict | None:
    """{"target", "valid"} from a generated file's header line, or None when it has none."""
    m = HEADER_LINE.search(text)
    if m is None:
        return None
    return {"target": m.group("target"), "valid": digest_of(text) == m.group("digest")}


def _record_path(cfg) -> Path:
    return Path(cfg.state_dir) / checks.CHARACTERIZE_RECORD


def _write_record(cfg, out_rel: str, digest: str) -> None:
    """characterize.json[out_rel] = sha256 of the file, written atomically (temp file, then os.replace), under the lock.
    A corrupt or missing record counts as {}."""
    path = _record_path(cfg)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[out_rel] = digest
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


@contextlib.contextmanager
def _lock(cfg):
    import fcntl
    Path(cfg.state_dir).mkdir(parents=True, exist_ok=True)
    fh = open(Path(cfg.state_dir) / LOCK_NAME, "a+")  # noqa: SIM115
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("another characterize run is in progress") from None
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


def _replace(candidate: Path, final: Path) -> None:
    os.replace(candidate, final)  # atomic within one folder


# ---- outcomes: agreement, drops ----

BLOCKED_WHY = {"database": "used a database", "network": "used the network", "file write": "wrote files",
               "subprocess": "started a subprocess"}


def _drop_reason(o: dict | None) -> str | None:
    """Why one run's outcome rules the input out before agreement, or None."""
    if o is None:
        return "did not run"
    kind = o.get("outcome")
    if kind == "blocked" or o.get("blocked_kinds"):
        kinds = o.get("blocked_kinds") or []
        return " and ".join(sorted({BLOCKED_WHY.get(k, k) for k in kinds})) or "was blocked by the guard"
    if kind == "timeout":
        return "timed out"
    if kind == "skipped_slow":
        return "not run (the function's time ran out)"
    if kind == "setup_failed":
        detail = o.get("detail") or ""
        if detail == "building self timed out":
            return "building self timed out"
        if detail.startswith("could not build"):
            return NO_SELF
        return f"could not be set up ({detail[:80]})"
    if kind == "exit":
        return f"ended with {o.get('detail')} (no exit code recorded)"
    if kind not in ("return", "raise"):
        return f"ended as {kind}"
    if o.get("io"):
        return "used a database or the network"
    return None


def _agree_key(o: dict, recipe) -> str:
    return json.dumps([diff._comparable(o), o.get("type_ref"), o.get("entered"), recipe], sort_keys=True)


def _low_value(enc) -> bool:
    if not isinstance(enc, dict):
        return False
    t, v = enc.get("t"), enc.get("v")
    if t == "v":
        if v is None or isinstance(v, bool):
            return True
        if isinstance(v, int):
            return -LOW_INT <= v <= LOW_INT
        if isinstance(v, str):
            return len(v) <= LOW_STR
        return False
    if t in ("list", "tuple", "set", "frozenset", "dict"):
        return len(v or []) <= LOW_ITEMS
    return False


def _arg_value(item: dict, name: str):
    for a in item.get("args") or []:
        if a.get("name") == name:
            return a.get("value")
    return None


def _low_entropy(o: dict, item: dict) -> bool:
    """A raise; a return of bool, None, a small int, a short str or a container of at most 4 items; or an argument or
    self state change whose values are of these shapes (§5.3)."""
    if o["outcome"] == "raise":
        return True
    if _low_value(o.get("value")):
        return True
    for name, value in (o.get("state") or {}).items():
        if name == "self" and isinstance(value, dict) and value.get("effect"):
            if any(_low_value(v) for _, v in ((value.get("state") or {}).get("v") or [])):
                return True
            continue
        if json.dumps(value, sort_keys=True) == json.dumps(_arg_value(item, name), sort_keys=True):
            continue  # unchanged argument
        if _low_value(value):
            return True
    return False


def _has_tag(enc, tags) -> bool:
    if isinstance(enc, dict):
        if enc.get("t") in tags:
            return True
        return any(_has_tag(x, tags) for x in enc.values() if isinstance(x, (dict, list)))
    if isinstance(enc, list):
        return any(_has_tag(x, tags) for x in enc)
    return False


# ---- literals for one case ----

MUTABLE_TAGS = ("list", "dict", "set", "bytearray", "construct", "memoryview")


def _args_source(args: list, ctx) -> tuple[str, str] | None:
    pos, kw = [], []
    for a in args:
        lit = pytestgen.literal(a.get("value"), ctx)
        if lit is None:
            return None
        if pytestgen.too_long(lit):
            ctx.refuse("too long to read")
            return None
        kind = a.get("kind", "pos")
        if kind == "varargs":
            pos.append("*" + lit)
        elif kind == "varkw":
            kw.append("**" + lit)
        elif kind == "kw":
            kw.append(f"{a['name']!r}: {lit}")
        else:
            pos.append(lit)
    tup = "(" + ", ".join(pos) + ("," if len(pos) == 1 and not pos[0].startswith("*") else "") + ")"
    return tup, "{" + ", ".join(kw) + "}"


def _states_source(o: dict, item: dict, ctx) -> str | None:
    """[("arg", where, expected, kinds) | ("attr", name, expected, kinds) | ("gone", name, None, None)], or None
    (ctx.why) when any watched value has no literal: the whole case or nothing (R1-12)."""
    out = []
    pos_names = [a.get("name") for a in item.get("args") or [] if a.get("kind", "pos") == "pos"]
    kinds_by_name = {a.get("name"): a.get("kind", "pos") for a in item.get("args") or []}
    for name, value in sorted((o.get("state") or {}).items()):
        if name == "self":
            if not (isinstance(value, dict) and value.get("effect") and (value.get("state") or {}).get("t") == "dict"):
                return ctx.refuse("an effect on self that is not a set of attributes")
            for k, v in value["state"]["v"]:
                if k.get("t") != "v" or not isinstance(k.get("v"), str) or not k["v"].isidentifier():
                    return ctx.refuse("an effect on self under a name that is not an attribute")
                if v.get("t") == "removed":
                    out.append(f"('gone', {k['v']!r}, None, None)")
                    continue
                if v.get("t") == "float" and v.get("v") == "nan":
                    return ctx.refuse("NaN inside a container")
                lit = pytestgen.literal(v, ctx, False)
                if lit is None:
                    return None
                out.append(f"('attr', {k['v']!r}, {lit}, {pytestgen.kinds_of(v)!r})")
            continue
        kind = kinds_by_name.get(name)
        if kind == "pos":
            where = repr(pos_names.index(name))
        elif kind == "kw":
            where = repr(name)
        else:
            return ctx.refuse("the state of a * or ** argument")
        if value.get("t") == "float" and value.get("v") == "nan":
            return ctx.refuse("NaN inside a container")
        lit = pytestgen.literal(value, ctx, False)
        if lit is None:
            return None
        out.append(f"('arg', {where}, {lit}, {pytestgen.kinds_of(value)!r})")
    text = "[" + ", ".join(out) + "]"
    if pytestgen.too_long(text):
        return ctx.refuse("too long to read")
    return text


def _class_key(o: dict) -> tuple:
    changed = bool(o.get("state"))
    if o["outcome"] == "raise":
        return ("raise", o.get("type_ref"), changed)
    v = o.get("value") or {}
    t, x = v.get("t"), v.get("v")
    if t == "v" and (x is None or isinstance(x, bool)):
        kind = repr(x)
    elif t == "v" and isinstance(x, int) or t in ("bigint", "float", "Decimal"):
        try:
            n = float(x)
            kind = "nan" if n != n else ("inf" if n in (float("inf"), float("-inf")) else ("neg" if n < 0 else "zero" if n == 0 else "pos"))
        except (TypeError, ValueError):
            kind = "?"
    elif t == "v" and isinstance(x, str) or t in ("bytes", "bytearray", "list", "tuple", "set", "frozenset", "dict"):
        kind = "empty" if not x else "non-empty"
    else:
        kind = ""
    return ("return", t, kind, changed)


def _make_case(cfg, fn: dict, i: int, item: dict, o: dict, recipe, binding: str, machine, subject: str, project_class):
    """(Cand, None) or (None, why it has no literal form)."""
    ctx_in = pytestgen.Ctx("input", subject, project_class)
    ctx_out = pytestgen.Ctx("expected", subject, project_class, machine)
    made = _args_source(item.get("args") or [], ctx_in)
    if made is None:
        return None, ctx_in.why or "an argument has no literal form"
    args_src, kw_src = made
    ctor = ""
    if binding in ("method", "property"):
        if not isinstance(recipe, dict) or recipe.get("kind") != "call":
            return None, NO_SELF
        made_ctor = _args_source(recipe.get("args") or [], ctx_in)
        if made_ctor is None:
            return None, NO_SELF
        make = f"lambda: (({made_ctor[0]}, {made_ctor[1]}), {args_src}, {kw_src})"
        shown = [pytestgen.literal(a.get("value"), pytestgen.Ctx("input", subject, project_class)) for a in recipe.get("args") or []]
        names = [("" if a.get("kind", "pos") == "pos" else f"{a.get('name')}=") for a in recipe.get("args") or []]
        ctor = f"{fn['qualname'].rsplit('.', 1)[0]}({', '.join(n + str(v) for n, v in zip(names, shown))})"
    else:
        lazy = _has_tag(item.get("args"), MUTABLE_TAGS)
        make = f"lambda: ({args_src}, {kw_src})" if lazy else f"({args_src}, {kw_src})"
    states = _states_source(o, item, ctx_out)
    if states is None:
        return None, ctx_out.why or "a changed argument has no literal form"
    if o["outcome"] == "return":
        expected, kinds = pytestgen.expected_literal(o.get("value") or {}, ctx_out)
        if expected is None:
            return None, ctx_out.why or "the result has no literal form"
        if pytestgen.too_long(expected):
            return None, "too long to read"
        param = f"{make}, {expected}, {kinds!r}, {states}"
        kind = "returns"
    else:
        message = o.get("message") or ""
        why = pytestgen.text_problem(message, machine)
        if why:
            return None, why
        ref = o.get("type_ref") or ""
        cls = ctx_out.class_expr(ref) if o.get("type_importable") else None
        name = ref.rsplit(":", 1)[-1].rsplit(".", 1)[-1] if ref else (o.get("type") or "Exception")
        cut = len(message) == pytestgen.CUT_MESSAGE
        param = f"{make}, {cls or 'Exception'}, {name!r}, {message!r}, {cut!r}, {states}"
        kind = "raises"
    rank = (SOURCE_RANK.get(item.get("source"), 2), len(param), i)
    return Cand(fn["qualname"], i, item, o, kind, param, ctx_in.imports | ctx_out.imports, rank, _class_key(o), recipe, ctor), None


# ---- the generated file ----

HELPERS = '''

def _finish(value):
    """As the guard ran it: coroutines through asyncio.run, generators to their first 1000 items."""
    if inspect.iscoroutine(value):
        value = asyncio.run(value)
    if inspect.isgenerator(value):
        value = list(itertools.islice(value, 1000))
    return value


def _made(make):
    return make() if callable(make) else make


_SCALARS = {bool: "bool", int: "int", float: "float", str: "str", bytes: "bytes", bytearray: "bytearray",
            type(None): "NoneType"}
_FAMILIES = {list: "list", tuple: "tuple", set: "set", frozenset: "set", dict: "dict", OrderedDict: "dict",
             defaultdict: "dict", Counter: "dict"}


def _kinds(x):
    """Exact types (bool, int and float apart, a Decimal's exponent), with the element kinds of containers."""
    t = type(x)
    if t in _SCALARS:
        return _SCALARS[t]
    if t is Decimal:
        return "Decimal:" + str(x.as_tuple().exponent)
    family = _FAMILIES.get(t)
    if family is None and issubclass(t, tuple) and hasattr(t, "_fields"):
        family = "tuple"  # a namedtuple
    if family in ("list", "tuple"):
        return [family] + [_kinds(v) for v in x]
    if family == "set":
        return ["set"] + sorted((_kinds(v) for v in x), key=repr)
    if family == "dict":
        return ["dict"] + sorted(([_kinds(k), _kinds(v)] for k, v in x.items()), key=repr)
    return t.__module__ + ":" + t.__qualname__


def _type_name(x):
    return type(x).__module__ + ":" + type(x).__qualname__


def _attrs(obj):
    if dataclasses.is_dataclass(obj):
        return {f.name: getattr(obj, f.name, None) for f in dataclasses.fields(obj)}
    return {k: v for k, v in vars(obj).items() if k != "_state" and not k.startswith("_prefetched")}


class _NaN:
    pass


class _Is:
    def __init__(self, value):
        self.value = value


class _Named:
    def __init__(self, name):
        self.name = name


class _Repr:
    def __init__(self, cls, text):
        self.cls, self.text = cls, text


class _Obj:
    def __init__(self, cls, attrs, kinds):
        self.cls, self.attrs, self.kinds = cls, attrs, kinds


def _check_result(result, expected, kinds):
    if isinstance(expected, _NaN):
        assert type(result) is float and math.isnan(result)
    elif isinstance(expected, _Is):
        assert result is expected.value
    elif isinstance(expected, _Named):
        assert f"{result.__module__}:{result.__qualname__}" == expected.name
    elif isinstance(expected, _Repr):
        assert _type_name(result) == expected.cls
        assert repr(result) == expected.text
    elif isinstance(expected, _Obj):
        assert _type_name(result) == expected.cls
        assert _attrs(result) == expected.attrs
        assert _kinds(_attrs(result)) == expected.kinds
    else:
        assert result == expected
        assert _kinds(result) == kinds


def _check_states(states, args, kwargs, obj):
    for what, where, expected, kinds in states:
        if what == "gone":
            assert not hasattr(obj, where)
            continue
        value = getattr(obj, where) if what == "attr" else (args[where] if isinstance(where, int) else kwargs[where])
        assert value == expected
        assert _kinds(value) == kinds
'''

STD_IMPORTS = """import asyncio
import dataclasses
import inspect
import itertools
import math
import sys
from collections import Counter, OrderedDict, defaultdict
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
"""


def _docstring(rel: str, day: str, digest: str) -> str:
    return (f'"""Characterization tests for {rel}, written by /legacyguard:characterize on {day}.\n\n'
            "They pin what the code does now, not what it should do (Feathers, Working Effectively with Legacy Code). A failing case\n"
            "means behaviour changed: decide whether that was intended, then fix the code or regenerate this file.\n"
            "Each input gave the same result in three runs: one with a frozen clock and fixed random seeds, two with the real clock,\n"
            "unseeded randomness, different hash seeds and different working folders. A result that depends on randomness the guard\n"
            "cannot see (private random generators, secrets, the order of a small set) can still pass these runs by chance and fail\n"
            "later. Results can also depend on environment variables, locale, time zone, Python version or platform.\n"
            f"legacyguard-characterize: target={rel} digest=sha256:{digest}\n"
            '"""\n')


def _test_name(qualname: str, kind: str) -> str:
    return f"test_{qualname.replace('.', '__')}_{kind}"


def _call_lines(qualname: str, binding: str) -> list[str]:
    if binding in ("method", "property"):
        cls, name = qualname.rsplit(".", 1)
        call = f"obj.{name}" if binding == "property" else f"obj.{name}(*args, **kwargs)"
        return ["    ctor, args, kwargs = _made(make)", f"    obj = subject.{cls}(*ctor[0], **ctor[1])", call]
    return ["    args, kwargs = _made(make)", "    obj = None", f"subject.{qualname}(*args, **kwargs)"]


def _test_block(qualname: str, binding: str, kind: str, cases: list) -> str:
    setup = _call_lines(qualname, binding)
    call = setup[-1]
    params = "".join(f"    pytest.param({c.param}, id=\"c{i}\"),\n" for i, c in enumerate(cases))
    name = _test_name(qualname, kind)
    if kind == "returns":
        head = f'@pytest.mark.parametrize("make, expected, kinds, states", [\n{params}])\ndef {name}(make, expected, kinds, states):\n'
        body = setup[:-1] + [f"    result = _finish({call})", "    _check_result(result, expected, kinds)"]
    else:
        head = (f'@pytest.mark.parametrize("make, error, name, message, cut, states", [\n{params}])\n'
                f"def {name}(make, error, name, message, cut, states):\n")
        body = setup[:-1] + ["    with pytest.raises(error) as caught:", f"        _finish({call})",
                             "    if error is Exception:",
                             "        assert type(caught.value).__name__ == name",
                             "    else:",
                             "        assert type(caught.value) is error",
                             "    if cut:",
                             "        assert str(caught.value).startswith(message)",
                             "    else:",
                             "        assert str(caught.value) == message"]
    body.append("    _check_states(states, args, kwargs, obj)")
    return f"{MARK}{qualname}\n" + head + "\n".join(body) + "\n"


def render(rel: str, module: str, sys_rel: str, roots, day: str, blocks: list[tuple[str, str]], late: set) -> str:
    """The whole file. blocks: [(qualname, test function source with its marker line)], in order."""
    late_text = "".join(line + "\n" for line in sorted(late))
    body = (STD_IMPORTS + "\n" + pytestgen.header(rel, module, sys_rel, roots) + late_text + HELPERS
            + "".join("\n\n" + b.rstrip("\n") + "\n" for _, b in blocks))
    text = _docstring(rel, day, "0" * 64) + body
    return _docstring(rel, day, digest_of(text)) + body


def parse_blocks(text: str) -> tuple[list[tuple[str, str]], set, str | None]:
    """([(qualname, block)], late import lines, date) of a generated file, blocks kept verbatim."""
    lines = text.splitlines(keepends=True)
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return [], set(), None
    blocks = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_"):
            continue
        first = min([d.lineno for d in node.decorator_list] + [node.lineno])
        mark = lines[first - 2] if first >= 2 else ""
        if not mark.startswith(MARK):
            continue
        qual = mark[len(MARK):].strip()
        blocks.append((qual, "".join(lines[first - 2:node.end_lineno])))
    late = {ln.rstrip("\n") for ln in lines if re.match(r"^import [\w.]+ as _m_\w+  # noqa: E402$", ln.rstrip("\n"))}
    m = re.search(r"written by /legacyguard:characterize on (\d{4}-\d{2}-\d{2})\.", text)
    return blocks, late, (m.group(1) if m else None)


# ---- the run ----

def _seeds(seeds) -> tuple[int, int, int]:
    if seeds:
        return tuple(int(s) for s in seeds)
    r = random.SystemRandom()
    b = r.randint(1, 2**32 - 1)
    c = r.randint(1, 2**32 - 1)
    while c == b:
        c = r.randint(1, 2**32 - 1)
    return b, c, r.randint(1, 2**32 - 1)


def _project_class(cfg, sys_rels) -> callable:
    root = Path(cfg.root).resolve()
    bases = [root / str(r) for r in cfg.raw.get("source_roots") or []] + [root / s for s in sys_rels if s] + [root]
    cache: dict = {}

    def check(ref) -> bool:
        if not isinstance(ref, str) or ":" not in ref:
            return False
        module = ref.split(":", 1)[0]
        if module not in cache:
            parts = module.split(".")
            hit = False
            for base in bases:
                p = base.joinpath(*parts)
                for cand in (Path(str(p) + ".py"), p / "__init__.py"):
                    if cand.is_file():
                        try:
                            cand.resolve().relative_to(root)
                            hit = True
                        except ValueError:
                            pass
                if hit:
                    break
            cache[module] = hit
        return cache[module]
    return check


def _overrides(char_request: dict, deterministic: bool | None, seed: int | None) -> dict:
    req = dict(char_request)
    if deterministic is not None:
        req["deterministic"] = deterministic
    return {"request": req, "env": {"PYTHONHASHSEED": str(seed)} if seed is not None else {}, "cold": True}


def run(cfg, rel: str, qualname: str | None = None, force: bool = False, seeds=None, started: float | None = None) -> Report:
    clock = _Clock(started)
    rel = _check_target(cfg, rel)
    text = (Path(cfg.root) / rel).read_text(encoding="utf-8", errors="replace")
    keep, skipped, fn_notes = _functions(text)
    if qualname:
        names = [s.qualname for s in keep]
        if qualname not in names:
            known = sorted(names + [q for q, _ in skipped])
            if qualname in known:
                raise Refused(f"{rel}::{qualname} cannot be characterized: {dict(skipped)[qualname]}.")
            raise Refused(f"{rel} has no function {qualname}. Its functions: {', '.join(known) or 'none'}.")
        keep = [s for s in keep if s.qualname == qualname]
        skipped = []
        fn_notes = [n for n in fn_notes if n.startswith(qualname + ": ")]
    out_dir = Path(cfg.root).joinpath(*OUT_DIR)
    final = out_dir / output_name(rel)
    final_rel = final.relative_to(cfg.root).as_posix()
    candidate = out_dir / (CANDIDATE + final.name)
    report = Report(rel, out=final_rel, force=bool(force))
    report.functions = [FnReport(q, note=f"skipped: {why}") for q, why in skipped]
    report.notes.extend(fn_notes)
    with _lock(cfg):
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob(CANDIDATE + "*.py"):
            with contextlib.suppress(OSError):
                stale.unlink()
        old_text = final.read_text(encoding="utf-8", errors="replace") if final.exists() else None
        _check_final(cfg, rel, final_rel, old_text, force)
        probe = affected_tests.pytest_available(cfg)
        if probe is not None and not probe[0]:
            raise Refused(f"pytest is not installed in the project's Python ({cfgmod.target_python(cfg)}); characterize "
                          "runs the tests it writes before keeping them, so nothing was written.")
        no_xdist = bool(probe and probe[1])
        own = "/".join(OUT_DIR) + "/"
        saved = list(examples.EXCLUDED_PREFIXES)
        examples.EXCLUDED_PREFIXES[:] = saved + [own + PREFIX, own + CANDIDATE]  # our own files are not examples
        try:
            _work(cfg, rel, text, keep, qualname, report, clock, _seeds(seeds), candidate, final, final_rel, old_text, no_xdist,
                  probe)
        finally:
            examples.EXCLUDED_PREFIXES[:] = saved
            examples._TEST_FILES.clear()
            with contextlib.suppress(OSError):
                candidate.unlink()
    return report


def _check_final(cfg, rel: str, final_rel: str, old_text: str | None, force: bool) -> None:
    if old_text is None:
        return
    head = read_header(old_text)
    if head and head["target"] != rel:
        raise Refused(f"{final_rel} belongs to {head['target']} (name collision); it was not changed.")
    if head and head["valid"] and checks.characterize_recorded(cfg, final_rel, old_text):
        return
    if not force:
        raise Refused(f"{final_rel} was edited by hand or not written by characterize here; add force to overwrite it.")


def _work(cfg, rel, text, keep, qualname, report: Report, clock: _Clock, seeds, candidate: Path, final: Path,
          final_rel: str, old_text: str | None, no_xdist: bool, probe=None) -> None:
    report.seeds = seeds
    seed_b, seed_c, seed_p = seeds
    py = cfgmod.target_python(cfg)
    examples._TEST_FILES.clear()
    harvest = load_harvest(cfg)
    conn = diff._index(cfg)
    alias_cache: dict = {}
    fns: list[dict] = []
    t0 = time.monotonic()
    by_name = {f.qualname: f for f in report.functions}

    def fn_report(q: str) -> FnReport:
        if q not in by_name:
            by_name[q] = FnReport(q)
            report.functions.append(by_name[q])
        return by_name[q]

    # ---- inputs ----
    inputs_until = time.monotonic() + max(0.0, clock.avail(SHARE_INPUTS_S))
    for s in keep:
        # The count cap is decided before the clock, so its wording never depends on speed.
        if len(fns) >= MAX_FUNCTIONS:
            fn_report(s.qualname).note = COUNT_CAP_NOTE
            continue
        if time.monotonic() > inputs_until:
            fn_report(s.qualname).note = TIME_NOTE
            if "inputs" not in report.budget_hit:
                report.budget_hit.append("inputs")
            continue
        t = diff.Target(rel, s.qualname, s.kind, s.params, s.body_hash, source=s.node_text, source_start=s.line_start)
        try:
            spec, items, _sym, sys_rel, reason, _ex = diff.function_spec(cfg, conn, t, harvest, cfg.root, alias_cache, {},
                                                                         max_inputs=MAX_INPUTS)
        except Exception as exc:  # noqa: BLE001 - one function's inputs failing must not stop the others
            spec, items, sys_rel, reason = None, [], "", f"inputs could not be built ({type(exc).__name__})"
        if reason:
            fn_report(s.qualname).note = f"none: {reason}"
            continue
        kept, early = [], {}
        for item in items:
            why = None
            if item.get("has_self"):
                why = "no literal form: an object recorded from a test (pickled self)"
            elif _has_tag(item.get("args"), ("pickle",)):
                why = "no literal form: an object recorded from a test (pickled)"
            elif _has_tag(item.get("args"), ("fake",)):
                why = "no literal form: a stand-in database connection"
            if why:
                report.dropped[why] = report.dropped.get(why, 0) + 1
                early[why] = early.get(why, 0) + 1
            else:
                kept.append(item)
        fn_report(s.qualname).dropped = dict(early)
        if not kept:
            fn_report(s.qualname).note = "none: " + "; ".join(f"{w} ({n})" for w, n in sorted(early.items()))
            continue
        spec["inputs"] = kept
        fns.append({"sym": s, "target": t, "spec": spec, "sys_rel": sys_rel, "key": f"{spec['module']}:{s.qualname}"})
        fn_report(s.qualname)
    report.timings["inputs_s"] = round(time.monotonic() - t0, 2)
    keys = [f["key"] for f in fns]
    if len(keys) != len(set(keys)):
        dup = next(k for k in keys if keys.count(k) > 1)
        raise Refused(f"internal: two functions share key {dup}; nothing was written")
    if conn is not None:
        with contextlib.suppress(Exception):
            conn.close()
    if not fns:
        report.stop = "no function had inputs that can be written"
        return
    module = fns[0]["spec"]["module"]
    sys_rel = fns[0]["sys_rel"]
    roots = cfg.raw.get("source_roots") or []
    path_list = [str(Path(cfg.root) / p) if p else str(cfg.root) for p in dict.fromkeys([*roots, sys_rel, ""])]
    char_req = {"characterize": True, "call_limit": CALL_LIMIT_S}
    det = bool(cfg.behavioral_diff.get("deterministic", True))

    # ---- probe and three runs ----
    # The run phase may use what the later phases do not need (D3 (a)): the matrix and pytest shares and four folder
    # prepares (matrix and up to three pytest rounds). clock.left() <= 90, so this is at most 45 s; it is a timeout,
    # not time spent.
    reserve_after = SHARE_MATRIX_S + SHARE_PYTEST_S + clock.prep_s * 4
    runs_avail = clock.left() - MARGIN_S - reserve_after
    if runs_avail < MIN_RUNS_S:
        report.stop = "no time to run the functions"
        report.budget_hit.append("runs")
        return
    probe_s, import_s = 0.0, IMPORT_ESTIMATE_S
    if len(fns) > PROBE_ABOVE:
        began = time.monotonic()
        probe_spec = {**{k: v for k, v in fns[0]["spec"].items() if k not in ("self_calls", "self_types")}, "inputs": []}
        got = diff._run_worker(cfg, py, cfg.root, path_list, [probe_spec], runs_avail, None, _overrides(char_req, None, None))
        probe_s = time.monotonic() - began
        prep = float((got.get("__cwd__") or {}).get("seconds") or 0.0)
        clock.prep_s = prep
        import_s = max(0.0, probe_s - prep)
        report.timings["probe_s"] = round(probe_s, 2)
    left = runs_avail - probe_s
    n = run_count(left, import_s, len(fns))
    per_fn = (left - import_s) / n - 2 * CALL_LIMIT_S
    if per_fn < CALL_LIMIT_S:
        report.stop = "no time to run the functions"
        report.budget_hit.append("runs")
        return
    for f in fns[n:]:
        fn_report(f["sym"].qualname).note = TIME_NOTE
    if n < len(fns):
        report.budget_hit.append("runs")
    fns = fns[:n]
    specs = [{**f["spec"], "budget": per_fn} for f in fns]
    report.timings.update({"functions": n, "per_function_budget_s": round(per_fn, 2), "import_estimate_s": round(import_s, 2),
                           "run_timeout_s": round(left, 2)})
    began = time.monotonic()
    with cf.ThreadPoolExecutor(3) as pool:
        futures = [pool.submit(diff._run_worker, cfg, py, cfg.root, path_list, specs, left, None, _overrides(char_req, *opt))
                   for opt in ((None, None), (False, seed_b), (False, seed_c))]
        runs = [fu.result() for fu in futures]
    report.timings["runs_s"] = round(time.monotonic() - began, 2)
    report.timings["run_bound_s"] = round(import_s + n * (per_fn + 2 * CALL_LIMIT_S), 2)
    failed = next((r[diff.FAILED] for r in runs if diff.FAILED in r), None)
    if failed:
        report.stop = f"the runs did not finish: {failed}"
        return
    run_a, run_b, run_c = runs
    if not clock.prep_s:
        clock.prep_s = float((run_a.get("__cwd__") or {}).get("seconds") or 0.0)
    report.folder = (run_a.get("__cwd__") or {}).get("label", "")
    report.sandbox = os_sandbox.describe()
    if (run_a.get("__cwd__") or {}).get("strategy") in ("off", "empty"):
        report.notes.append("All three runs had the same working folder (cwd_mode off or empty), so values that depend on "
                            "it were not caught by the runs.")
    env_a = None
    machine_extra = [(r.get("__cwd__") or {}).get("path") for r in runs]
    project_class = _project_class(cfg, [f["sys_rel"] for f in fns])
    subject = module

    # ---- agreement, filters, literals ----
    cands: dict[str, list[Cand]] = {}
    bindings: dict[str, str] = {}
    for f in fns:
        q, key = f["sym"].qualname, f["key"]
        fr = fn_report(q)
        ra, rb, rc = run_a.get(key) or {}, run_b.get(key) or {}, run_c.get(key) or {}
        if ra.get("status") != "ran":
            fr.note = f"none: {ra.get('status', 'not run')}" + (f" ({ra.get('reason')})" if ra.get("reason") else "")
            continue
        env_a = env_a or ra.get("env")
        prefixes = (ra.get("env") or {}).get("prefix") or []
        machine = pytestgen.default_machine_paths(cfg.root, [*prefixes, *machine_extra])
        bindings[q] = ra.get("binding") or "function"
        if ra.get("no_self"):
            fr.on = ""
        items = f["spec"]["inputs"]
        fn_drops: dict = {}

        def drop(why: str) -> None:
            report.dropped[why] = report.dropped.get(why, 0) + 1
            fn_drops[why] = fn_drops.get(why, 0) + 1
        recipes = [ra.get("self_recipes") or [], rb.get("self_recipes") or [], rc.get("self_recipes") or []]
        mine = []
        for i, item in enumerate(items):
            outs = [(r.get("results") or [None] * len(items))[i] if i < len(r.get("results") or []) else None for r in (ra, rb, rc)]
            why = next((w for w in (_drop_reason(o) for o in outs) if w), None)
            if why:
                drop(why)
                continue
            rec = [rs[i] if i < len(rs) else None for rs in recipes]
            keys = {_agree_key(o, r) for o, r in zip(outs, rec)}
            if len(keys) > 1:
                # The cause is named from the two unfrozen runs when they differ (noise reads real clocks and pids
                # against each run's env); otherwise from the frozen run against one of them.
                if _agree_key(outs[1], rec[1]) != _agree_key(outs[2], rec[2]):
                    found = noise.causes(diff._comparable(outs[1]), diff._comparable(outs[2]), rb.get("env"), rc.get("env"))
                else:
                    found = noise.causes(diff._comparable(outs[0]), diff._comparable(outs[1]), ra.get("env"), rb.get("env"))
                found_causes = sorted({c for c, _ in found})
                for cause in found_causes:
                    report.causes[cause] = report.causes.get(cause, 0) + 1
                drop(f"disagreed between runs ({', '.join(found_causes)})" if found_causes else "disagreed between runs")
                continue
            o = outs[0]
            if o["outcome"] == "raise":
                if o.get("entered") is False:
                    why = "raised before the function body ran (the arguments did not fit its signature)"
                elif o.get("entered") is None:
                    why = "cannot tell whether the error came from the arguments"
                elif o.get("errno") in SANDBOX_ERRNOS:
                    why = "may be the sandbox refusing an operation"
                if why:
                    drop(why)
                    continue
            if (o.get("draws") or o.get("clock")) and _low_entropy(o, item):
                drop(LOW_ENTROPY)
                continue
            cand, why = _make_case(cfg, {"qualname": q}, i, item, o, rec[0], bindings[q], machine, subject, project_class)
            if cand is None:
                drop(NO_SELF if why == NO_SELF else f"no literal form: {why}")
                continue
            mine.append(cand)
        if not mine and not fr.note:
            ranked = sorted(fn_drops.items(), key=lambda kv: (-kv[1], kv[0]))
            fr.note = "none: " + ("; ".join(f"{why} ({n})" for why, n in ranked[:3]) if ranked else "no input passed the checks")
        for why, n in fn_drops.items():
            fr.dropped[why] = fr.dropped.get(why, 0) + n
        if mine:
            cands[q] = mine

    # ---- selection: outcome classes, then planted bugs ----
    chosen: dict[str, list[Cand]] = {}
    for q, mine in cands.items():
        best: dict = {}
        for c in sorted(mine, key=lambda c: c.rank):
            best.setdefault(c.key, c)
        first = sorted(best.values(), key=lambda c: c.rank)[:MAX_CASES]
        chosen[q] = first
        fn_report(q).classes = len(best)
    matrix_avail = clock.avail(SHARE_MATRIX_S, calls_after=3)
    kills: dict = {}  # qualname -> (changes, {cand index: set(mutants)})
    plans = {}
    for f in fns:
        q = f["sym"].qualname
        if q not in cands:
            continue
        try:
            plans[q] = mutants.generate(f["sym"].node_text, f["sym"].line_start, [[f["sym"].line_start, f["sym"].line_end]],
                                        limit=MUTANTS, module_source=text)
        except Exception:  # noqa: BLE001
            plans[q] = None
    with_plan = [f for f in fns if plans.get(f["sym"].qualname)]
    if with_plan and matrix_avail >= MIN_MATRIX_S:
        share = matrix_avail / len(with_plan)
        mspecs = []
        for f in with_plan:
            q = f["sym"].qualname
            mine = cands[q]
            for k, c in enumerate(mine):
                c.mpos = k
            plan = {**plans[q], "matrix": True, "budget": max(0.5, share - 2 * CALL_LIMIT_S), "call_s": MUTANT_CALL_S}
            mspecs.append({**f["spec"], "inputs": [c.item for c in mine], "indexes": [c.index for c in mine],
                           "budget": share, "mutants": plan})
        began = time.monotonic()
        got = diff._run_worker(cfg, py, cfg.root, path_list, mspecs, matrix_avail, None, _overrides(char_req, None, None))
        report.timings["matrix_s"] = round(time.monotonic() - began, 2)
        if diff.FAILED in got:
            # The cases are still written (they passed the three runs); only their planted-bug score is unknown.
            report.notes.append(f"the planted-bug run did not finish ({got[diff.FAILED]}); cases chosen by outcome class only")
            if got[diff.FAILED] == "timed out":
                report.budget_hit.append("matrix")
            with_plan = []
        for f in with_plan:
            q = f["sym"].qualname
            r = got.get(f["key"]) or {}
            m = r.get("mutation") or {}
            if not m.get("matrix") or not m.get("applicable"):
                if m.get("reason"):
                    report.notes.append(f"{q}: no planted bugs ({m['reason']})")
                continue
            mine = cands[q]
            recipes = r.get("self_recipes") or []
            credit: dict = {}
            for mi, row in enumerate(m.get("kills") or []):
                for k in row:
                    if k < len(mine) and (recipes[k] if k < len(recipes) else None) == mine[k].recipe:
                        credit.setdefault(k, set()).add(mi)
            kills[q] = (m.get("changes") or [], credit)
            chosen[q] = greedy(chosen[q], mine, credit)
    elif with_plan:
        report.budget_hit.append("matrix")
        report.notes.append("no time for planted bugs")
    for f in fns:
        q = f["sym"].qualname
        if q in cands and not plans.get(q):
            report.notes.append(f"{q}: no planted bugs (decorated, or no spot to mutate)")

    # ---- write, run under pytest, remove, replace ----
    _finish_file(cfg, rel, module, sys_rel, roots, chosen, bindings, kills, report, clock, seed_p, candidate, final,
                 final_rel, old_text, qualname, no_xdist, list(dict.fromkeys(s.qualname for s in keep)), probe)


def run_count(left: float, import_s: float, n_fns: int) -> int:
    """How many functions the three runs take: at most MAX_FUNCTIONS, each needing 3 * CALL_LIMIT_S of the run timeout
    left after the import (left = the run phase's time minus the probe run). At least 1 when there is a function."""
    n = min(MAX_FUNCTIONS, n_fns)
    while n > 1 and (left - import_s) / n < 3 * CALL_LIMIT_S:
        n -= 1
    return n


def greedy(first: list, mine: list, credit: dict, cap: int = MAX_CASES) -> list:
    """The cases after the outcome classes, plus the candidates that kill the most planted bugs no kept case kills yet,
    ties by rank, until nothing adds a kill or there are `cap` cases. credit: {candidate position: {mutant, ...}}
    (timeouts and candidates whose `self` was built differently are never in it)."""
    picked = list(first)[:cap]
    covered: set = set()
    for c in picked:
        covered |= credit.get(c.mpos, set())
    while len(picked) < cap:
        best, best_gain = None, 0
        for c in mine:
            if c in picked:
                continue
            gain = len(credit.get(c.mpos, set()) - covered)
            if gain > best_gain or (gain and gain == best_gain and c.rank < best.rank):
                best, best_gain = c, gain
        if best is None:
            break
        picked.append(best)
        covered |= credit.get(best.mpos, set())
    return picked


def _blocks_for(chosen: dict, bindings: dict, order: list[str]) -> tuple[list[tuple[str, str]], set, dict]:
    """New test blocks in source order, their imports, and {node name: (qualname, kind, case index)}."""
    blocks, late, ids = [], set(), {}
    for q in order:
        cases = chosen.get(q) or []
        for kind in ("returns", "raises"):
            mine = [c for c in cases if c.kind == kind]
            if not mine:
                continue
            blocks.append((q, _test_block(q, bindings.get(q, "function"), kind, mine)))
            for i, c in enumerate(mine):
                ids[f"{_test_name(q, kind)}[c{i}]"] = c
                late |= c.imports
    return blocks, late, ids


def _finish_file(cfg, rel, module, sys_rel, roots, chosen, bindings, kills, report: Report, clock: _Clock, seed_p,
                 candidate: Path, final: Path, final_rel: str, old_text, qualname, no_xdist, source_order,
                 probe=None) -> None:
    order = list(dict.fromkeys(q for q in source_order if q in chosen))
    old_blocks, old_late, old_day = parse_blocks(old_text) if old_text else ([], set(), None)
    kept_old: list[tuple[str, str]] = []
    if qualname and old_text:
        current = set(source_order)
        names = {s.qualname for s in symbols.extract((Path(cfg.root) / rel).read_text(encoding="utf-8", errors="replace"))[0]}
        seen_blocks: set = set()
        duplicates: dict = {}
        for q, b in old_blocks:
            if q == qualname:
                continue
            if q in current or q in names:
                if (q, b) in seen_blocks:  # an exact copy written by an older version (D8): keep one
                    duplicates[q] = duplicates.get(q, 0) + 1
                    continue
                seen_blocks.add((q, b))
                kept_old.append((q, b))
            else:
                if f"dropped tests for {q} (no longer in {rel})" not in report.notes:
                    report.notes.append(f"dropped tests for {q} (no longer in {rel})")
        for q, n in duplicates.items():
            report.notes.append(f"removed {n} duplicate test blocks for {q} (written by an older version)")
    cand_rel = candidate.relative_to(cfg.root).as_posix()
    rounds = 0
    pytest_until = time.monotonic() + max(0.0, clock.avail(SHARE_PYTEST_S))
    began = time.monotonic()
    while True:
        blocks, late, ids = _blocks_for(chosen, bindings, order)
        if not ids:
            report.stop = report.stop or "no cases left to write"
            return
        all_blocks = _merge_blocks(kept_old, blocks, source_order) if qualname else blocks
        day = _dt.date.today().isoformat()
        text = render(rel, module, sys_rel, roots, day, all_blocks, late | old_late)
        if old_day and old_text:
            same_day = render(rel, module, sys_rel, roots, old_day, all_blocks, late | old_late)
            if same_day == old_text:
                text = same_day
        if rounds >= MAX_ROUNDS:
            report.stop = f"cases still failed under pytest after {MAX_ROUNDS} rounds"
            return
        avail = min(pytest_until - time.monotonic(), clock.left() - MARGIN_S - clock.prep_s)
        if avail < MIN_ROUND_S:
            report.stop = "no time left to run the tests"
            report.budget_hit.append("pytest")
            return
        candidate.write_text(text, encoding="utf-8")
        rounds += 1
        res = affected_tests.run_cases(cfg, cfg.root, [cand_rel], avail, {"PYTHONHASHSEED": str(seed_p)}, no_xdist,
                                       probe=probe)
        if res is None:
            report.stop = "the tests did not finish under pytest (timeout, or no junit report)"
            return
        cases = res["cases"]
        collect = cases.get("__collect__")
        if collect is not None or (res["exit"] in (2, 3, 4) and not any(k.startswith(cand_rel + "::") for k in cases)):
            msg = (collect or {}).get("message") or res.get("output") or ""
            if "ImproperlyConfigured" in msg or "AppRegistryNotReady" in msg:
                report.stop = (f"importing {module} needs Django set up; pytest-django with DJANGO_SETTINGS_MODULE is "
                               "needed to run these tests")
            else:
                first = next((ln for ln in msg.splitlines() if ln.strip()), "")[:200]
                report.stop = f"the file could not be collected by pytest: {first}"
            return
        removed = 0
        for node, cand in ids.items():
            got = cases.get(f"{cand_rel}::{node}")
            if got is not None and got["outcome"] == "passed":
                continue
            if got is None:
                why = "not run under pytest (the project's pytest options may stop or deselect it)"
            else:
                first = next((ln for ln in (got.get("message") or "").splitlines() if ln.strip()), got["outcome"])
                why = first[:200]
            report.removed.append((f"{cand.qualname} {node.split('[')[-1].rstrip(']')}", why))
            chosen[cand.qualname] = [c for c in chosen[cand.qualname] if c is not cand]
            removed += 1
        if removed:
            continue
        # Kept blocks of other functions (a ::qualname merge) are never edited; when some of their cases fail now,
        # the merge is refused unless forced, and a forced write says so in its headline (never "they pass").
        failing: dict = {}
        for q, _ in kept_old:
            prefix = f"{cand_rel}::{_test_name(q, 'returns')[:-len('returns')]}"
            bad = [k for k, v in cases.items() if k.startswith(prefix) and k[len(prefix):].split("[")[0] in ("returns", "raises")
                   and v["outcome"] != "passed"]
            if bad:
                failing[q] = len(bad)
        if failing:
            report.kept_failing = failing
            if not report.force:
                names = ", ".join(f"{q} ({n})" for q, n in failing.items())
                report.stop = (f"kept tests of other functions fail now: {names} (their behaviour changed since they were "
                               "written); run without ::qualname to regenerate the whole file, or add force to write it "
                               "with them failing")
                return
        report.timings["pytest_s"] = round(time.monotonic() - began, 2)
        report.timings["pytest_rounds"] = rounds
        report.folder = report.folder or res.get("cwd", "")
        _replace(candidate, final)
        _write_record(cfg, final_rel, hashlib.sha256(final.read_bytes()).hexdigest())
        report.written = True
        if not qualname and old_text:
            now = {q for q, _ in all_blocks}
            for q in dict.fromkeys(q for q, _ in old_blocks):
                if q in now:
                    continue
                row = next((f for f in report.functions if f.qualname == q), None)
                if row is None:
                    continue  # no longer in the file: not something a ::q run can bring back
                report.notes.append(f"removed the earlier tests for {q} (this run did not characterize it: "
                                    f"{row.note or 'no cases'}); run again with ::{q} to get them back")
        for q in order:
            fr = next(f for f in report.functions if f.qualname == q)
            mine = chosen.get(q) or []
            fr.cases = len(mine)
            if mine and mine[0].ctor:
                fr.on = mine[0].ctor
            if q in kills:
                changes = kills[q][0]
                killed = _killed_by(kills[q], mine)
                fr.mutants_total = len(changes)
                fr.mutants_killed = len(killed)
                fr.survived = [f"`{changes[i]}`" for i in range(len(changes)) if i not in killed][:3]
        return


def _killed_by(kill_info, cases) -> set:
    """Planted bugs (by position) that some of the cases kill, from the credited matrix."""
    credit = kill_info[1]
    out: set = set()
    for c in cases:
        out |= credit.get(c.mpos, set())
    return out


def _merge_blocks(kept_old, new_blocks, source_order) -> list:
    """Other qualnames' blocks verbatim, the named function's new blocks, in source order (unknown names last)."""
    pos = {q: i for i, q in enumerate(source_order)}
    allb = list(kept_old) + list(new_blocks)
    return sorted(allb, key=lambda qb: pos.get(qb[0], len(pos)))


# ---- report ----

def render_report(r: Report) -> str:
    lines = []
    if r.written:
        n_fn = sum(1 for f in r.functions if f.cases)
        head = f"Wrote {r.out}: {r.total_cases} cases for {n_fn} of {len(r.functions)} functions; they pass under pytest"
        if r.kept_failing:
            fails = ", ".join(f"{n} kept cases for {q}" for q, n in r.kept_failing.items())
            head += f", but {fails} fail (behaviour changed since they were written; written because of force)"
        lines.append(head)
        lines.append(f"(sandboxed: {r.sandbox or 'unknown'}, throwaway folder {r.folder or 'unknown'}; hash seeds "
                     f"B={r.seeds[0]} C={r.seeds[1]} pytest={r.seeds[2]}).")
    else:
        lines.append(f"Nothing written for {r.rel}: {r.stop or 'no cases'}. {r.out} was not changed.")
    width = max([len(f.qualname) for f in r.functions] + [4])
    for f in r.functions:
        if f.cases:
            text = f"{f.cases} cases"
            if f.on:
                text += f" on {f.on}"
            if f.classes:
                text += f": {f.classes} outcome classes"
            if f.mutants_total:
                text += f"; catch {f.mutants_killed} of {f.mutants_total} planted bugs"
                if f.survived:
                    text += f" (survived: {'; '.join(f.survived)})"
        else:
            text = f.note or "none"
        lines.append(f"  {f.qualname.ljust(width)}  {text}")
    if r.dropped:
        merged: dict = {}
        for why, count in r.dropped.items():
            key = "disagreed between runs" if why.startswith("disagreed between runs") else why
            merged[key] = merged.get(key, 0) + count
        parts = []
        for why, count in sorted(merged.items(), key=lambda kv: (-kv[1], kv[0])):
            part = f"{count} {why}"
            if why == "disagreed between runs" and r.causes:
                part += f" ({noise.summary(r.causes, 4)})"
            parts.append(part)
        lines.append("Dropped inputs: " + "; ".join(parts) + ".")
    if r.removed:
        shown = "; ".join(f"{c}: {why}" for c, why in r.removed[:5])
        lines.append(f"Removed after running under pytest: {len(r.removed)} ({shown}).")
    for note in r.notes:
        lines.append(f"Note: {note}.")
    if r.budget_hit:
        lines.append(f"Time budget hit in: {', '.join(dict.fromkeys(r.budget_hit))}; a later run may choose differently.")
    lines.append("These tests pin current behaviour, not correct behaviour. Review them before committing.")
    return "\n".join(lines)
