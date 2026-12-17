"""Python source for tests the guard writes: /legacyguard:pin and /legacyguard:characterize (Sprint 7.7).

Guard side only. Values arrive in lg_codec's tagged form (encode_input for arguments, canon for results); nothing here
imports or runs project code. A value is written only when it has an exact Python literal form; otherwise the reason
is recorded (Ctx.why) and the case is skipped by the caller.
"""
from __future__ import annotations

import decimal
import hashlib
import os
import re
import tempfile
from pathlib import Path

from runner import lg_codec

MAX_LITERAL = 2000           # characters of one argument or expected literal (Fraser & Zeller: readable assertions)
CUT_MESSAGE = lg_codec.CUT   # an exception message of exactly this length was cut by the worker
PID_TOKEN = re.compile(r"<(?:parent )?pid(?: or [0-9]+)?>")
ADDRESS = "0x…"         # lg_codec._scrub writes object addresses as this
NO_LITERAL = {"fake": "a stand-in database connection", "pickle": "an object recorded from a test (pickled)",
              "procid": "process id", "deep": "too deep", "cycle": "a cycle", "removed": "removed",
              "unencodable": "a value the guard could not encode"}
SCALAR_KINDS = {bool: "bool", int: "int", str: "str", type(None): "NoneType"}
CLASS_KINDS = {"date": "datetime:date", "datetime": "datetime:datetime", "time": "datetime:time",
               "timedelta": "datetime:timedelta", "uuid": "uuid:UUID", "memoryview": "builtins:memoryview"}


class Ctx:
    """What one literal needs: the imports it adds (late block, after the header's sys.path lines) and, when it has
    no literal, the first reason why.

    role "input" (arguments, never checked for addresses or paths: they come from the repo or the generators) or
    "expected" (return values, state after the call, `self` effects, exception messages)."""

    def __init__(self, role: str = "expected", subject: str = "", project_class=None, machine_paths=()):
        self.role = role
        self.subject = subject
        self.project_class = project_class or (lambda ref: False)
        self.machine_paths = [p for p in machine_paths if p]
        self.imports: set[str] = set()
        self.why = ""

    def refuse(self, why: str):
        if not self.why:
            self.why = why
        return None

    def class_expr(self, ref: str) -> str | None:
        """A Python expression for the class "module:qualname": subject.X for the subject's own module, builtins by
        name, others through an aliased import. None when it cannot be imported by name (<locals>)."""
        if not isinstance(ref, str) or ":" not in ref:
            return None
        module, qual = ref.split(":", 1)
        if "<" in qual or not all(p.isidentifier() for p in qual.split(".")) or not all(p.isidentifier() for p in module.split(".")):
            return None
        if module == "builtins":
            return qual
        if module == self.subject:
            return f"subject.{qual}"
        alias = module_alias(module)
        self.imports.add(f"import {module} as {alias}  # noqa: E402")
        return f"{alias}.{qual}"


def module_alias(module: str) -> str:
    return f"_m_{module.split('.')[-1]}_{hashlib.sha256(module.encode()).hexdigest()[:6]}"


def text_problem(text: str, machine_paths) -> str:
    """Why an expected string cannot be written: an object address, a process id or an absolute path of this machine."""
    if ADDRESS in text:
        return "an object address"
    if PID_TOKEN.search(text):
        return "a process id"
    if "<project>" in text or "<working folder>" in text:  # lg_codec.set_folders labels a path inside the check's folders
        return "an absolute path on this machine"
    for p in machine_paths:
        if p and p in text:
            return "an absolute path on this machine"
    return ""


def machine_paths(paths) -> list[str]:
    """Each path both as given and resolved (R2-9): /var/folders/... and /private/var/..., a tree behind a symlink."""
    out: list[str] = []
    for p in paths:
        if not p:
            continue
        for form in (str(p).rstrip(os.sep), os.path.realpath(str(p)).rstrip(os.sep)):
            if form and form != os.sep and form not in out:
                out.append(form)
    return sorted(out, key=len, reverse=True)


def default_machine_paths(cfg_root: str, extra=()) -> list[str]:
    return machine_paths([cfg_root, tempfile.gettempdir(), str(Path.home()), *extra])


def _b64(v) -> bytes:
    import base64
    return base64.b64decode(v)


def literal(enc, ctx: Ctx, top: bool = True) -> str | None:
    """Python source for a tagged value, or None (ctx.why says why). Expected values: no addresses, pid tokens or
    machine paths in any string; NaN only at the top (as a marker, handled by the caller); objects, reprs and callables
    only at the top (the caller writes them as markers)."""
    if not isinstance(enc, dict):
        return ctx.refuse("an unknown value")
    t, v = enc.get("t"), enc.get("v")
    expected = ctx.role == "expected"
    if t in NO_LITERAL:
        return ctx.refuse(NO_LITERAL[t])
    if t == "v":
        if isinstance(v, str) and expected:
            why = text_problem(v, ctx.machine_paths)
            if why:
                return ctx.refuse(why)
        return repr(v)
    if t == "bigint":
        return str(v)
    if t == "float":
        if v == "nan":
            return ctx.refuse("NaN inside a container")
        return f'float("{v}")' if v in ("inf", "-inf") else str(v)
    if t == "Decimal":
        if "NaN" in str(v):
            return ctx.refuse("a Decimal NaN (never equal to itself)")
        return f'Decimal("{v}")'
    if t == "date":
        return f'date.fromisoformat("{v}")'
    if t == "datetime":
        return f'datetime.fromisoformat("{v}")'
    if t == "time":
        return f'dt_time.fromisoformat("{v}")'
    if t == "timedelta":
        return f"timedelta(days={int(v[0])}, seconds={int(v[1])}, microseconds={int(v[2])})"
    if t == "uuid":
        return f'UUID("{v}")'
    if t == "bytes":
        return repr(_b64(v))
    if t == "bytearray":
        return f"bytearray({_b64(v)!r})"
    if t == "memoryview":
        if v is None or enc.get("released"):
            return ctx.refuse("a released memoryview")
        out = f"memoryview({_b64(v)!r})"
        return out + (f".cast({enc['fmt']!r})" if enc.get("fmt") else "")
    if t in ("list", "tuple", "set", "frozenset"):
        if t in ("list", "tuple") and expected and len(v) >= lg_codec.MAX_ITEMS:
            return ctx.refuse(f"a list of {lg_codec.MAX_ITEMS} items (may have been cut)")
        items = [literal(x, ctx, False) for x in v]
        if any(i is None for i in items):
            return None
        joined = ", ".join(items)
        if t == "list":
            return f"[{joined}]"
        if t == "tuple":
            return f"({joined}{',' if len(items) == 1 else ''})"
        if t == "frozenset" and not expected:
            return f"frozenset({{{joined}}})" if items else "frozenset()"
        return f"{{{joined}}}" if items else "set()"
    if t == "dict":
        pairs = [(literal(k, ctx, False), literal(x, ctx, False)) for k, x in v]
        if any(a is None or b is None for a, b in pairs):
            return None
        return "{" + ", ".join(f"{a}: {b}" for a, b in pairs) + "}"
    if t == "enum":
        cls = ctx.class_expr(enc.get("cls"))
        if cls is None:
            return ctx.refuse("an enum class that cannot be imported by name")
        return f"{cls}.{v}" if isinstance(v, str) and v.isidentifier() else f"{cls}[{v!r}]"
    if t == "class":
        cls = ctx.class_expr(v)
        return cls if cls is not None else ctx.refuse("a class that cannot be imported by name")
    if t == "construct":
        if expected:
            return ctx.refuse("an object")
        cls = ctx.class_expr(enc.get("cls"))
        if cls is None:
            return ctx.refuse("an object whose class cannot be imported by name")
        args = [literal(a, ctx, False) for a in enc.get("args") or []]
        kws = [(k, literal(x, ctx, False)) for k, x in enc.get("kw") or []]
        if any(a is None for a in args) or any(x is None or not str(k).isidentifier() for k, x in kws):
            return ctx.refuse(ctx.why or "an object argument without a literal form")
        return f"{cls}({', '.join(args + [f'{k}={x}' for k, x in kws])})"
    if t == "obj":
        return ctx.refuse("an object of a library class" if not ctx.project_class(enc.get("cls")) else "an object inside a value")
    if t == "repr":
        return ctx.refuse("an object known only by its repr" if top else "an object inside a value")
    if t == "callable":
        return ctx.refuse("a function value inside a value")
    return ctx.refuse(f"a value of kind {t}")


def kinds_of(enc):
    """The exact-type kinds the generated _kinds() helper computes, from a canon value (D4 (c)): scalar type names,
    "Decimal:<exponent>", [family, element kinds...] for list and tuple, ["set"|"dict", sorted element kinds...],
    module:qualname for anything else. Must agree with KINDS_HELPER."""
    t, v = enc.get("t"), enc.get("v")
    if t == "v":
        return SCALAR_KINDS.get(type(v), "?")
    if t == "bigint":
        return "int"
    if t == "float":
        return "float"
    if t == "Decimal":
        return "Decimal:" + str(decimal.Decimal(v).as_tuple().exponent)
    if t in ("bytes", "bytearray"):
        return t
    if t in CLASS_KINDS:
        return CLASS_KINDS[t]
    if t in ("list", "tuple"):
        return [t] + [kinds_of(x) for x in v]
    if t in ("set", "frozenset"):
        return ["set"] + sorted((kinds_of(x) for x in v), key=repr)
    if t == "dict":
        return ["dict"] + sorted(([kinds_of(k), kinds_of(x)] for k, x in v), key=repr)
    if t == "enum":
        return enc.get("cls")
    if t == "class":
        return "builtins:type"
    if t in ("obj", "repr"):
        return enc.get("cls")
    return "?"


def expected_literal(enc, ctx: Ctx) -> tuple[str | None, object]:
    """(source of the expected value or marker, kinds) for a return value. Top-level NaN, project objects, reprs,
    classes and callables are written as markers checked by _check_result."""
    t, v = enc.get("t"), enc.get("v")
    if t == "float" and v == "nan":
        return "_NaN()", None
    if t == "class":
        cls = ctx.class_expr(v)
        return (f"_Is({cls})", None) if cls else (ctx.refuse("a class that cannot be imported by name"), None)
    if t == "callable":
        if not isinstance(v, str) or text_problem(v, ctx.machine_paths):
            return ctx.refuse("a function value"), None
        return f"_Named({v!r})", None
    if t == "repr":
        cls = enc.get("cls")
        if not ctx.project_class(cls):
            return ctx.refuse("an object of a library class"), None
        if not isinstance(v, str) or len(v) >= MAX_LITERAL:
            return ctx.refuse("an object whose repr is too long to read"), None
        why = text_problem(v, ctx.machine_paths)
        if why:
            return ctx.refuse(why), None
        return f"_Repr({cls!r}, {v!r})", None
    if t == "obj":
        cls = enc.get("cls")
        if not ctx.project_class(cls):
            return ctx.refuse("an object of a library class"), None
        state = enc.get("state") or {}
        if state.get("t") != "dict":
            return ctx.refuse("an object whose attributes cannot be read"), None
        if any((k.get("t") != "v" or not isinstance(k.get("v"), str)) for k, _ in state.get("v") or []):
            return ctx.refuse("an object with attribute names that are not strings"), None
        attrs = literal(state, ctx, False)
        if attrs is None:
            return None, None
        return f"_Obj({cls!r}, {attrs}, {kinds_of(state)!r})", None
    lit = literal(enc, ctx, True)
    if lit is None:
        return None, None
    return lit, kinds_of(enc)


def too_long(*texts: str) -> bool:
    return any(t is not None and len(t) > MAX_LITERAL for t in texts)


# ---- the shared header: import path and the exact-file check (§4.6, R2-6, R4-1) ----

def header(rel: str, module: str, sys_rel: str, source_roots) -> str:
    home = f"_ROOT / {sys_rel!r}" if sys_rel else "_ROOT"
    sources = ", ".join(f"_ROOT / {str(r)!r}" for r in source_roots or [] if str(r) not in ("", "."))
    return (
        "_ROOT = Path(__file__).resolve().parents[2]\n"
        f"_HOME = {home}\n"
        f"_SOURCES = [{sources}]\n"
        "_FIRST = [p for p in _SOURCES + [_HOME] if p != _ROOT]  # never _ROOT: the root is only ever appended\n"
        "for _p in reversed(_FIRST):\n"
        "    if str(_p) not in sys.path:\n"
        "        sys.path.insert(0, str(_p))\n"
        "if str(_ROOT) not in sys.path:\n"
        "    sys.path.append(str(_ROOT))  # last: a root-level http.py must not shadow the standard library\n"
        f"import {module} as subject  # noqa: E402\n"
        "\n"
        "_FILE = Path(subject.__file__).resolve()\n"
        f"_WANT = (_ROOT / {rel!r}).resolve()\n"
        "if _FILE != _WANT:\n"
        f'    raise ImportError(f"{module} was imported from {{_FILE}}, not from {{_WANT}}: an installed copy?")\n'
    )


# ---- /legacyguard:pin (moved from scripts/lg_more.py, D9 (b)) ----

def _literal(enc) -> str | None:
    """Python source for a tagged value, or None if it has no simple literal form (pin's own, unchanged)."""
    t, v = enc.get("t"), enc.get("v")
    if t == "v":
        return repr(v)
    if t == "bigint":
        return v
    if t == "float":
        return f'float("{v}")' if v in ("nan", "inf", "-inf") else v
    if t == "Decimal":
        return f'Decimal("{v}")'
    if t == "date":
        return f'date.fromisoformat("{v}")'
    if t == "datetime":
        return f'datetime.fromisoformat("{v}")'
    if t in ("list", "tuple", "set"):
        items = [_literal(x) for x in v]
        if any(i is None for i in items):
            return None
        joined = ", ".join(items)
        return {"list": f"[{joined}]", "tuple": f"({joined}{',' if len(items) == 1 else ''})", "set": f"{{{joined}}}" if items else "set()"}[t]
    if t == "dict":
        pairs = [(_literal(k), _literal(x)) for k, x in v]
        if any(a is None or b is None for a, b in pairs):
            return None
        return "{" + ", ".join(f"{a}: {b}" for a, b in pairs) + "}"
    return None


def build_pinned_test(finding: dict, cfg) -> str:
    """D9 (b): the shared header (sys.path entries added only if absent, the root appended, the exact-file check), the
    function called through `subject`, a top-level NaN checked with math.isnan. A method is refused: the ledger does
    not record how the guard built its instance, and `Cls()` was a guess."""
    from runner import diff as differ
    ce = finding["counterexamples"][0]
    module, sys_rel = differ.module_for(finding["file"], cfg.root)
    qual = finding["item"]
    if "." in qual:
        raise ValueError("it is a method, and the guard does not record how it built the instance; "
                         f"/legacyguard:characterize {finding['file']}::{qual} writes tests with the constructor it used")
    pos, kw = [], []
    for a in ce["args"]:
        if a["name"] == "self":
            raise ValueError("the counterexample needs an object recorded from a test, which has no literal form")
        lit = _literal(a["value"])
        if lit is None:
            raise ValueError(f"argument {a['name']} has no literal form")
        if a.get("kind") == "kw":
            kw.append(f"{a['name']}={lit}")
        elif a.get("kind") == "varargs":
            pos.append("*" + lit)
        elif a.get("kind") == "varkw":
            kw.append("**" + lit)
        else:
            pos.append(lit)
    call = f"subject.{qual}({', '.join(pos + kw)})"
    before = ce["before_raw"]
    uses_math = False
    if before["k"] == "return":
        value = before["v"]
        if value.get("t") == "float" and value.get("v") == "nan":
            body = f"    assert math.isnan({call})\n"
            uses_math = True
        else:
            expected = _literal(value)
            if expected is None:
                raise ValueError("the expected result has no literal form")
            body = f"    assert {call} == {expected}\n"
    else:
        body = (f"    with pytest.raises(Exception) as caught:\n        {call}\n"
                f"    assert type(caught.value).__name__ == {before['type']!r}\n    assert str(caught.value) == {before['message']!r}\n")
    safe = finding["id"].replace("-", "_")
    roots = cfg.raw.get("source_roots") or []
    return (f'"""Pinned by /legacyguard:pin {finding["id"]}: {ce["call"]} returned {ce["before"]} at the session baseline, and an edit changed it to {ce["after"]}."""\n'
            + ("import math\n" if uses_math else "")
            + "import sys\nfrom datetime import date, datetime\nfrom decimal import Decimal\nfrom pathlib import Path\n\nimport pytest\n\n"
            + header(finding["file"], module, sys_rel, roots)
            + f"\n\ndef test_pinned_{safe}():\n{body}")
