"""M4 (plan docs/research/2026-12-04-m4-plan.md §3): harness authors for validation runs. No model is called here.

- `scripted(t, module)`: the rule-based, no-model author (safeguard 1: the gate number comes from it). It writes a
  harness from what the request gives: parameter names, annotations, literal defaults. Constants of the edit are
  seeded by the random source itself (lgrand constant seeding). Methods leave `self` to the worker's instance maker.
- `redact` / `unredact` (safeguard 2): the text a Claude author sees has the project's top-level package and folder
  names replaced by neutral ones; a submitted harness is mapped back before validation.
"""
from __future__ import annotations

import ast
import re

PLACEHOLDER_PKG = "proj"
MAX_DEPTH = 2


def _split_union(ann: str) -> tuple[str, bool]:
    """(annotation without None, whether None is allowed)."""
    a = ann.replace(" ", "")
    m = re.fullmatch(r"(?:typing\.)?Optional\[(.+)\]", a)
    if m:
        return m.group(1), True
    parts = _top_level(a, "|")
    if len(parts) > 1 and "None" in parts:
        rest = [p for p in parts if p != "None"]
        return "|".join(rest), True
    m = re.fullmatch(r"(?:typing\.)?Union\[(.+)\]", a)
    if m:
        parts = _top_level(m.group(1), ",")
        if "None" in parts:
            return ("Union[" + ",".join(p for p in parts if p != "None") + "]") if len(parts) > 2 else \
                next(p for p in parts if p != "None"), True
    return a, False


def _top_level(text: str, sep: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in text:
        if ch in "[(":
            depth += 1
        elif ch in "])":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [p for p in out if p]


def _args(a: str) -> list[str]:
    m = re.fullmatch(r"[\w.]+\[(.*)\]", a)
    return _top_level(m.group(1), ",") if m else []


def expr(ann: str | None, r: str = "rng", depth: int = 0) -> str:
    """A Python expression drawing a value for this annotation from the random source named r."""
    if not ann or depth > MAX_DEPTH:
        return f"_any({r})"
    a, optional = _split_union(ann)
    if optional:
        return f"{r}.maybe(lambda g{depth}: {expr(a, f'g{depth}', depth + 1)})"
    base = re.sub(r"^(typing|collections\.abc)\.", "", a.split("[")[0])
    inner = _args(a)
    if "|" in a and not inner:
        opts = _top_level(a, "|")
        return f"[{', '.join(f'lambda g{depth}: ' + expr(o, f'g{depth}', depth + 1) for o in opts)}][{r}.int(0, {len(opts) - 1})]({r})"
    if base == "int":
        return f"{r}.int(-1000, 1000)"
    if base == "float":
        return f"{r}.float(-1000.0, 1000.0)"
    if base == "bool":
        return f"{r}.bool()"
    if base == "str":
        return f"{r}.string(min=0, max=12)"
    if base in ("bytes", "bytearray"):
        return f"{base}({r}.bytes(0, 12))"
    if base in ("Decimal", "decimal.Decimal"):
        return f"{r}.decimal(-1000, 1000, 2)"
    if base in ("list", "List", "Sequence", "Iterable", "MutableSequence", "Collection", "set", "Set", "frozenset",
                "FrozenSet", "AbstractSet"):
        elem = expr(inner[0] if inner else None, f"g{depth}", depth + 1)
        made = f"{r}.list(lambda g{depth}: {elem}, 0, 5)"
        if base.lower() in ("set", "abstractset"):
            return f"_set({made})"
        if base.lower() == "frozenset":
            return f"frozenset(_set({made}))"
        return made
    if base in ("tuple", "Tuple"):
        if len(inner) == 2 and inner[1] == "...":
            return f"tuple({r}.list(lambda g{depth}: {expr(inner[0], f'g{depth}', depth + 1)}, 0, 5))"
        if inner:
            return "(" + ", ".join(expr(x, r, depth + 1) for x in inner) + ("," if len(inner) == 1 else "") + ")"
        return f"tuple({r}.list(lambda g{depth}: _any(g{depth}), 0, 4))"
    if base in ("dict", "Dict", "Mapping", "MutableMapping"):
        k = expr(inner[0] if inner else "str", f"g{depth}", depth + 1)
        v = expr(inner[1] if len(inner) > 1 else None, f"g{depth}", depth + 1)
        return f"_dict({r}.list(lambda g{depth}: ({k}, {v}), 0, 4))"
    if base in ("Any", "object"):
        return f"_any({r})"
    return f"_any({r})"  # a project or library class: the floor author does not build it


def _literal(text: str | None):
    if text is None:
        return False, None
    try:
        return True, ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return False, None


HELPERS = '''

def _any(r):
    k = r.int(0, 6)
    if k == 0:
        return None
    if k == 1:
        return r.int(-1000, 1000)
    if k == 2:
        return r.string(min=0, max=12)
    if k == 3:
        return r.list(lambda g: g.int(-100, 100), 0, 5)
    if k == 4:
        return _dict(r.list(lambda g: (g.string(min=1, max=6), g.int(-100, 100)), 0, 4))
    if k == 5:
        return r.bool()
    return r.float(-1000.0, 1000.0)


def _set(items):
    out = set()
    for x in items:
        try:
            out.add(x)
        except TypeError:
            pass
    return out


def _dict(pairs):
    out = {}
    for k, v in pairs:
        try:
            out[k] = v
        except TypeError:
            pass
    return out
'''


def scripted(t) -> str:
    """The no-model harness for target t: one draw per parameter from its annotation (a literal default is used about
    a third of the time), keyword arguments only; *args and **kwargs are left empty."""
    lines = [f'"""Scripted (no model) harness for {t.file}::{t.qualname}, written by tools/harness_author.py."""',
             "import decimal", "", f'TARGET = "{t.file}::{t.qualname}"', HELPERS, "", "def generate(rng):", "    out = {}"]
    for p in t.params:
        name = p.get("name") or ""
        if not name or name.startswith("*") or name in ("self", "cls"):
            continue
        ok, value = _literal(p.get("default"))
        draw = expr(p.get("annotation"))
        if ok:
            lines.append(f"    out[{name!r}] = {value!r} if rng.bool(0.3) else {draw}")
        else:
            lines.append(f"    out[{name!r}] = {draw}")
    lines.append("    return out")
    return "\n".join(lines) + "\n"


# ---- redaction for the Claude author (safeguard 2) ----

def names_to_hide(t, module: str) -> list[str]:
    """The project's top-level package and the target file's top folder: what would name the project."""
    out = []
    for name in (module.split(".")[0], t.file.split("/")[0] if "/" in t.file else ""):
        if name and name not in out and len(name) >= 3 and name not in ("src", "lib", "app", "tests"):
            out.append(name)
    return out


def redact(text: str, names: list[str]) -> str:
    for i, name in enumerate(sorted(names, key=len, reverse=True)):
        text = re.sub(rf"(?<![\w]){re.escape(name)}(?![\w])", PLACEHOLDER_PKG + ("" if i == 0 else str(i)), text)
    return text


def unredact(code: str, names: list[str]) -> str:
    ordered = sorted(names, key=len, reverse=True)
    for i in reversed(range(len(ordered))):
        alias = PLACEHOLDER_PKG + ("" if i == 0 else str(i))
        code = re.sub(rf"(?<![\w]){re.escape(alias)}(?![\w])", ordered[i], code)
    return code
