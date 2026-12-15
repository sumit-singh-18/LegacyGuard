"""M5 (plan D6 a): inputs for a TS/JS target without a harness, guard side.

In order: literal calls of the function found in the repository (test files first; every argument a literal:
numbers, strings, booleans, null, undefined, arrays and objects of literals), then a grid from type annotations and
defaults, with numbers around the constants of the changed lines. A method's receiver is `new Class(...)` with the
arguments of a literal `new Class(...)` in the repository, else a grid for the constructor's parameters, else none.
Items are runner.mjs items: {"id", "args", "construct"?, "source"}."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from lang import typescript as T

MAX_FILES = 400          # (guess) files scanned for literal calls
MAX_LITERAL = 30         # (guess)
GRID_ITEMS = 40          # (guess, plan) annotation grid size
EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")

NUMBERS = [0, 1, -1, 2, 10, 100, 0.5, -3.5, 1000000]
STRINGS = ["", "a", "abc", " ", "A-1", "hello world", "0", "x/y"]
NONE = {"t": "undefined"}


def _files(root: str) -> list[str]:
    try:
        res = subprocess.run(["git", "-C", root, "ls-files", "-z", *[f"*{e}" for e in EXTS]], capture_output=True,
                             timeout=20)
        names = [n for n in res.stdout.decode("utf8", "replace").split("\0") if n]
    except (OSError, subprocess.TimeoutExpired):
        names = []
    if not names:
        names = [str(p.relative_to(root)) for p in Path(root).rglob("*") if p.suffix in EXTS
                 and "node_modules" not in p.parts][:MAX_FILES]
    names = [n for n in names if "node_modules/" not in n and not n.endswith(".d.ts")]
    tests = [n for n in names if re.search(r"(^|/)(tests?|__tests__)/|\.(test|spec)\.", n)]
    return (tests + [n for n in names if n not in tests])[:MAX_FILES]


class _NotLiteral(Exception):
    pass


def literal(node):
    """A JSON value for a literal node (undefined as the runner's tag), else _NotLiteral."""
    t = node.type
    if t == "number":
        s = T.text(node).replace("_", "")
        try:
            return int(s, 0) if re.fullmatch(r"-?(0[xob])?[0-9a-fA-F]+", s) else float(s)
        except ValueError:
            raise _NotLiteral
    if t == "string":
        try:
            return json.loads('"' + T.text(node)[1:-1].replace('\\"', '"').replace('"', '\\"') + '"')
        except ValueError:
            return T.text(node)[1:-1]
    if t == "template_string" and not any(c.type == "template_substitution" for c in node.named_children):
        return T.text(node)[1:-1]
    if t in ("true", "false"):
        return t == "true"
    if t == "null":
        return None
    if t == "undefined" or (t == "identifier" and T.text(node) == "undefined"):
        return NONE
    if t == "unary_expression" and T.text(node.child_by_field_name("operator")) == "-":
        v = literal(node.child_by_field_name("argument"))
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return -v
        raise _NotLiteral
    if t == "array":
        return [literal(c) for c in node.named_children]
    if t == "object":
        out = {}
        for c in node.named_children:
            if c.type != "pair":
                raise _NotLiteral
            k = c.child_by_field_name("key")
            key = T.text(k)[1:-1] if k.type == "string" else T.text(k)
            if key in ("t", "v"):  # would read as a runner tag
                raise _NotLiteral
            out[key] = literal(c.child_by_field_name("value"))
        return out
    if t in ("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression"):
        return literal(node.named_children[0])
    raise _NotLiteral


def literal_calls(root: str, name: str, constructor: bool = False, limit: int = MAX_LITERAL) -> list[list]:
    """Argument lists of literal calls `name(...)` / `x.name(...)` (or `new name(...)`) in the repository."""
    out, seen = [], set()
    for rel in _files(root):
        try:
            src = (Path(root) / rel).read_bytes()
        except OSError:
            continue
        if name.encode() not in src:
            continue
        tree = T.parse(src, T.dialect_for(rel))
        stack = [tree.root_node]
        while stack and len(out) < limit:
            n = stack.pop()
            stack.extend(reversed(n.children))  # source order
            want = "new_expression" if constructor else "call_expression"
            if n.type != want:
                continue
            fn = n.child_by_field_name("constructor" if constructor else "function")
            if fn is None:
                continue
            called = T.text(fn) if fn.type == "identifier" else (
                T.text(fn.child_by_field_name("property")) if fn.type == "member_expression" else "")
            if called != name:
                continue
            args = n.child_by_field_name("arguments")
            try:
                vals = [literal(a) for a in args.named_children] if args is not None else []
            except _NotLiteral:
                continue
            key = json.dumps(vals, sort_keys=True)
            if key not in seen:
                seen.add(key)
                out.append(vals)
        if len(out) >= limit:
            break
    return out


def object_types(source: str, dialect: str = "typescript") -> dict:
    """{name: [(field, annotation, optional)]} for `interface X {...}` and `type X = {...}` in one file."""
    out: dict = {}
    try:
        tree = T.parse(source, dialect)
    except Exception:  # noqa: BLE001
        return out
    stack = [tree.root_node]
    while stack:
        n = stack.pop()
        stack.extend(n.named_children)
        body = None
        if n.type == "interface_declaration":
            body = n.child_by_field_name("body")
        elif n.type == "type_alias_declaration":
            v = n.child_by_field_name("value")
            body = v if v is not None and v.type == "object_type" else None
        if body is None or n.child_by_field_name("name") is None:
            continue
        fields = []
        for f in body.named_children:
            if f.type != "property_signature":
                continue
            ty = f.child_by_field_name("type")
            fields.append((T.text(f.child_by_field_name("name")), T.text(ty).lstrip(":").strip() if ty else "",
                           "?" in T.text(f).split(":")[0]))
        out[T.text(n.child_by_field_name("name"))] = fields
    return out


TYPES: dict = {}  # set by build(): the object types of the target's file
CLASSES: dict = {}  # set by build(): {class name: (file relative to root, receivers [args lists])}
_ROOT: list = [""]


IMPORT_RE = re.compile(r"""import\s*(?:type\s*)?\{([^}]*)\}\s*from\s*["'](\.{1,2}/[^"']+)["']""")


def resolve_relative(root: str, rel: str, spec: str) -> str | None:
    """The file a relative import names, as the TypeScript compiler would find it ("./rate" -> "src/rate.ts")."""
    base = Path(rel).parent / spec
    stem = Path(re.sub(r"\.(js|mjs|cjs|jsx)$", "", base.as_posix()))
    for cand in [base] + [stem.with_name(stem.name + e) for e in (".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs")] + \
            [base / ("index" + e) for e in (".ts", ".js")]:
        norm = Path(os.path.normpath(cand))
        if norm.suffix and not norm.as_posix().startswith("../") and (Path(root) / norm).is_file():
            return norm.as_posix()
    return None


def relative_imports(root: str, rel: str, source: str):
    """[([orig, local] or [name], file)] for `import { a, b as c } from "./x"` in one file (type-only names left out)."""
    out = []
    for m in IMPORT_RE.finditer(source):
        if re.match(r"import\s*type\b", m.group(0)):
            continue
        names = [[y.strip() for y in x.strip().split(" as ")] for x in m.group(1).split(",")
                 if x.strip() and not x.strip().startswith("type ")]
        target = resolve_relative(root, rel, m.group(2))
        if target is not None:
            out.append((names, target))
    return out


MAX_CALLERS = 4  # (guess) callers of edited TS functions run per edit


def callers(work_root: str, base_root: str, rel: str, edited: list, limit: int = MAX_CALLERS) -> list:
    """M5: unchanged top-level functions and class methods that call an edited top-level function by name, in its own
    file or in files that import it by a relative path; same file first. runner.diff.Target with via/callee fields."""
    from runner.diff import Target
    by_name = {t.qualname: t for t in edited if t.kind == "function" and "." not in t.qualname}
    if not by_name or limit <= 0:
        return []
    taken = {(t.file, t.qualname) for t in edited}
    files = [rel] + [f for f in _files(work_root) if f != rel]
    out = []
    for f in files:
        if len(out) >= limit:
            break
        if f.endswith((".tsx", ".jsx")) or re.search(r"(^|/)(tests?|__tests__|__mocks__|node_modules)/|\.(test|spec)\.", f):
            continue
        try:
            after = (Path(work_root) / f).read_text()
            before = (Path(base_root) / f).read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if f == rel:
            local = {n: n for n in by_name}
        else:
            if not any(n in after for n in by_name):
                continue
            local = {}
            for names, target in relative_imports(work_root, f, after):
                if target != rel:
                    continue
                for parts in names:
                    if parts[0] in by_name:
                        local[parts[-1]] = parts[0]
            if not local:
                continue
        dialect = T.dialect_for(f)
        try:
            a_syms, a_calls = T.extract(after, dialect)
            b_syms = {x.qualname: x for x in T.extract(before, dialect)[0]}
        except Exception:  # noqa: BLE001
            continue
        a_by = {x.qualname: x for x in a_syms}
        seen = []
        for c in a_calls:
            if c.caller is None or c.called_name not in local:
                continue
            parts = c.caller.split(".")
            q = parts[0] if a_by.get(parts[0]) is not None and a_by[parts[0]].kind == "function" else ".".join(parts[:2])
            sym = a_by.get(q)
            if sym is None or not T.targetable(q, sym.kind, a_by) or (f, q) in taken or q in [x for x, _ in seen]:
                continue
            old = b_syms.get(q)
            if old is None or not T.same_code(before, after, old, sym, dialect):
                continue  # new or edited itself: not a caller target
            seen.append((q, local[c.called_name]))
        for q, callee in seen:
            if len(out) >= limit:
                break
            t, sym, old = by_name[callee], a_by[q], b_syms[q]
            out.append(Target(f, q, sym.kind, old.params, T.sha(sym.node_text + "|" + t.code_hash),
                              source=old.node_text, source_start=old.line_start, new_source=sym.node_text,
                              new_source_start=sym.line_start, via=f"calls {callee}", via_file=rel, callees=[callee],
                              callee_file=rel, callee_old_gate=t.old_gate, callee_new_gate=t.new_gate))
            taken.add((f, q))
    return out


def classes_in(root: str, rel: str, source: str) -> dict:
    """Project classes a parameter annotation can name: those declared in the file and those it imports by name from a
    relative path ({name: (file, constructor params or None)})."""
    out: dict = {}
    dialect = T.dialect_for(rel)
    try:
        syms = T.extract(source, dialect)[0]
    except Exception:  # noqa: BLE001
        return out
    for sym in syms:
        if sym.kind == "class":
            ctor = next((x for x in syms if x.qualname == f"{sym.qualname}.constructor"), None)
            out[sym.qualname] = (rel, ctor.params if ctor else [])
    for names, target in relative_imports(root, rel, source):
        try:
            other = T.extract((Path(root) / target).read_text(), T.dialect_for(target))[0]
        except Exception:  # noqa: BLE001
            continue
        for parts in names:
            orig, local = parts[0].strip(), parts[-1].strip()
            if local != orig:
                continue  # an alias: the runner resolves classes by their exported name
            sym = next((x for x in other if x.qualname == orig and x.kind == "class"), None)
            if sym is not None:
                ctor = next((x for x in other if x.qualname == f"{orig}.constructor"), None)
                out[orig] = (target, ctor.params if ctor else [])
    return out


def _pool(ann: str | None, default: str | None, consts: list, depth: int = 0) -> list:
    nums = list(dict.fromkeys([c for c in consts if isinstance(c, (int, float)) and not isinstance(c, bool)]
                              + [c + d for c in consts if isinstance(c, int) and not isinstance(c, bool) for d in (-1, 1)]
                              + NUMBERS))
    strs = list(dict.fromkeys([c for c in consts if isinstance(c, str)] + STRINGS))
    a = (ann or "").strip()
    if a.endswith("[]") or a.startswith("Array<") or a.startswith("ReadonlyArray<"):
        inner = a[:-2] if a.endswith("[]") else a[a.index("<") + 1:-1]
        p = _pool(inner, None, consts, depth + 1)
        if not p:
            return [[]]
        return [[], [p[0]], p[:3], [p[1 % len(p)], p[0]]]
    if a in CLASSES and depth < 2:
        file, ctor_params = CLASSES[a]
        rows = literal_calls(_ROOT[0], a, constructor=True, limit=4) or grid(ctor_params, consts, 4, depth + 1)
        return [{"t": "new", "cls": a, "from": file, "args": r} for r in rows]
    if a in TYPES and depth < 3:
        fields = TYPES[a]
        pools = [(f, _pool(fa, None, consts, depth + 1), opt) for f, fa, opt in fields]
        if any(not p and not opt for _, p, opt in pools):
            return []
        objs = []
        for i in range(4):
            objs.append({f: p[(i * (j + 1)) % len(p)] for j, (f, p, opt) in enumerate(pools) if p and not (opt and i == 3)})
        return objs
    if "|" in a:
        out = []
        for part in [x.strip() for x in a.split("|")]:
            out += _pool(part, None, consts, depth + 1)[:4]
        return out or [NONE]
    if re.fullmatch(r"""(["'`]).*\1""", a):
        return [a[1:-1]]
    if re.fullmatch(r"-?\d+(\.\d+)?", a):
        return [json.loads(a)]
    if a in ("number", "bigint"):
        return nums
    if a == "string":
        return strs
    if a == "boolean":
        return [True, False]
    if a in ("null",):
        return [None]
    if a in ("undefined", "void"):
        return [NONE]
    if a.startswith("Record<") or a == "object" or a.startswith("{"):
        return [{}, {"a": 1}, {"key": "x"}]
    if a == "Date":
        return []
    if not a:
        if default is not None:
            try:
                d = literal(T.parse(default, "typescript").root_node.named_children[0].named_children[0])
            except (_NotLiteral, IndexError, AttributeError):
                d = None
            if isinstance(d, bool):
                return [True, False]
            if isinstance(d, (int, float)):
                return nums
            if isinstance(d, str):
                return strs
            if isinstance(d, list):
                return [[], [1], ["a", "b"]]
        return nums[:4] + strs[:4] + [True, None]
    return []  # a named type the grid cannot build


def grid(params: list[dict], consts: list, n: int = GRID_ITEMS, depth: int = 0) -> list[list]:
    pools = []
    for p in params:
        if p["name"].startswith("...") or p["name"].startswith("{") or p["name"].startswith("["):
            break  # rest and destructured parameters: stop here (later parameters get their defaults)
        pool = _pool(p.get("annotation"), p.get("default"), consts, depth)
        if p.get("optional") and pool:
            pool = pool + [NONE]
        if not pool:
            if p.get("optional"):
                break
            return []  # a required parameter the grid cannot build
        pools.append(pool)
    if not pools:
        return [[]]
    out, seen = [], set()
    for i in range(n * 3):
        row = [pool[(i + j * (i // len(pool) + 1)) % len(pool)] for j, pool in enumerate(pools)]
        key = json.dumps(row, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(row)
        if len(out) >= n:
            break
    return out


def constants(source_lines: list[str]) -> list:
    out = []
    for line in source_lines:
        for m in re.finditer(r"""(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])|"([^"\\]{0,40})"|'([^'\\]{0,40})'""", line):
            if m.group(1) is not None or m.group(2) is not None:
                out.append(m.group(1) if m.group(1) is not None else m.group(2))
            else:
                v = json.loads(m.group(0))
                out.append(v)
    return list(dict.fromkeys(out))


def build(root: str, t, after_source: str | None = None) -> list[dict]:
    """Inputs for a TS target (runner.diff.Target with kind function or method), built from the code before the edit
    in `root` plus the edit's constants."""
    name = t.qualname.split(".")[-1]
    changed = [ln for a, b in t.new_gate for ln in range(a, b + 1)]
    new_lines = (t.new_source or "").split("\n")
    edit_lines = [new_lines[ln - t.new_source_start] for ln in changed if 0 <= ln - t.new_source_start < len(new_lines)]
    old_lines = (t.source or "").split("\n")
    edit_lines += [old_lines[ln - t.source_start] for a, b in t.old_gate for ln in range(a, b + 1)
                   if 0 <= ln - t.source_start < len(old_lines)]
    consts = constants(edit_lines)
    TYPES.clear()
    CLASSES.clear()
    _ROOT[0] = root
    try:
        text = (Path(root) / t.file).read_text()
        TYPES.update(object_types(text, T.dialect_for(t.file)))
        CLASSES.update(classes_in(root, t.file, text))
    except OSError:
        pass
    rows = [(a, "literal") for a in literal_calls(root, name)]
    rows += [(a, "grid") for a in grid(t.params, consts)]
    receivers: list = [None]
    if t.kind == "method":
        cls = t.qualname.split(".")[0]
        ctor = None
        try:
            src = (Path(root) / t.file).read_text()
            ctor = next((s for s in T.extract(src, T.dialect_for(t.file))[0] if s.qualname == f"{cls}.constructor"), None)
        except OSError:
            pass
        receivers = literal_calls(root, cls, constructor=True, limit=6) or \
            (grid(ctor.params, consts, 4) if ctor is not None else [[]])
        if not receivers:
            return []
    items, seen = [], set()
    for i, (args, src) in enumerate(rows):
        item = {"args": args, "source": src}
        if t.kind == "method":
            item["construct"] = receivers[i % len(receivers)]
        key = json.dumps(item, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        item["id"] = len(items)
        items.append(item)
    return items
