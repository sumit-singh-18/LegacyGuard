"""M5 (plan D6 a): inputs for a TS/JS target without a harness, guard side.

In order: literal calls of the function found in the repository (test files first; every argument a literal:
numbers, strings, booleans, null, undefined, arrays and objects of literals), then a grid from type annotations and
defaults, with numbers around the constants of the changed lines. A method's receiver is `new Class(...)` with the
arguments of a literal `new Class(...)` in the repository, else a grid for the constructor's parameters, else none.
After all of these, marked {"entry": True} because runner.node_diff runs them apart: inputs naming the entries the edit
changed in tables the function reads (entry_inputs).
Items are runner.mjs items: {"id", "args", "construct"?, "source"}."""
from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
from pathlib import Path

from lang import typescript as T
from runner import ts_config

MAX_FILES = 400          # (guess) files scanned for literal calls
MAX_LITERAL = 30         # (guess)
MAX_GRID = 200           # (guess) the grid grows to the longest value list, up to this
GRID_ITEMS = 40          # (guess, plan) annotation grid size
EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")

NUMBERS = [0, 1, -1, 2, 10, 100, 0.5, -3.5, 1000000]
STRINGS = ["", "a", "abc", " ", "A-1", "hello world", "0", "x/y",
           "a+b=c%20d&e=%2F&e=f#g?h\\i", "https://user:pw@example.com:8080/a/b?x=1&y=2#z"]  # text with every common separator
NONE = {"t": "undefined"}
# a plain day, leap day, the end and start of a year, the epoch (the runner's clock starts at 2026-01-01T12:00Z)
DATES = ["2026-01-15T09:30:00.000Z", "2024-02-29T00:00:00.000Z", "2025-12-31T23:59:59.000Z", "2026-01-01T00:00:00.000Z",
         "1970-01-01T00:00:00.000Z"]


def _files(root: str) -> list[str]:
    try:
        res = subprocess.run(["git", "-C", root, "ls-files", "-z", *[f"*{e}" for e in EXTS]], capture_output=True,
                             timeout=20)
        names = [n for n in res.stdout.decode("utf8", "replace").split("\0") if n]
    except (OSError, subprocess.TimeoutExpired):
        names = []
    if not names:
        names = [str(p.relative_to(root)) for p in Path(root).rglob("*") if p.suffix in EXTS
                 and not {"node_modules", ".legacyguard"} & set(p.relative_to(root).parts)][:MAX_FILES]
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
    """{name: [(field, annotation, optional)]} for `interface X {...}` and `type X = {...}` in one file, and
    {name: "annotation"} for any other alias (`type Kind = "a" | "b"`). A method or call signature is a field with the
    annotation "=>" (nothing to build); a base interface is the field ("...", its name, False)."""
    out: dict = {}
    try:
        tree = T.parse(source, dialect)
    except Exception:  # noqa: BLE001
        return out
    stack = [tree.root_node]
    while stack:
        n = stack.pop()
        stack.extend(n.named_children)
        name = n.child_by_field_name("name")
        if n.type not in ("interface_declaration", "type_alias_declaration") or name is None:
            continue
        fields = []
        if n.type == "interface_declaration":
            body = n.child_by_field_name("body")
            for c in n.named_children:
                if c.type in ("extends_type_clause", "extends_clause"):
                    fields += [("...", T.text(b), False) for b in c.named_children]
        else:
            body = n.child_by_field_name("value")
            if body is not None and body.type != "object_type":
                out[T.text(name)] = T.text(body)
                continue
        for f in body.named_children if body is not None else []:
            if f.type == "property_signature":
                ty = f.child_by_field_name("type")
                fields.append((T.text(f.child_by_field_name("name")).strip("'\""),
                               T.text(ty).lstrip(":").strip() if ty else "", "?" in T.text(f).split(":")[0]))
            elif f.type in ("method_signature", "call_signature", "construct_signature"):
                fields.append((T.text(f.child_by_field_name("name")) or "()", "=>", "?" in T.text(f).split("(")[0]))
        out[T.text(name)] = fields
    return out


TEST_STRINGS: list = []  # set by build(): strings the project's tests use next to the target's name
TEST_FILE = re.compile(r"(^|/)(tests?|__tests__)/|\.(test|spec)\.")
MAX_TEST_STRINGS = 80  # (guess)


def test_strings(root: str, name: str) -> list[str]:
    """String literals (values and quoted keys) in the top-level statements of test files that mention `name`: what the
    project itself feeds the function, also through tables and loops a literal call cannot show."""
    out: dict = {}
    for rel in _files(root):
        if not TEST_FILE.search(rel):
            break  # _files lists the tests first
        try:
            src = (Path(root) / rel).read_bytes()
        except OSError:
            continue
        if name.encode() not in src:
            continue
        for stmt in T.parse(src, T.dialect_for(rel)).root_node.named_children:
            if stmt.type == "import_statement" or not re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", T.text(stmt)):
                continue
            stack = [stmt]
            while stack and len(out) < MAX_TEST_STRINGS:
                n = stack.pop()
                stack.extend(reversed(n.named_children))
                if n.type == "string" and len(T.text(n)) <= 200 and T.text(n)[1:-1] != name:
                    try:
                        out.setdefault(json.loads('"' + re.sub(r"\\(['`])", r"\1", T.text(n)[1:-1]).replace('\\"', '"').replace('"', '\\"') + '"'))
                    except ValueError:
                        pass
    return list(out)


EDIT_STRINGS: list = []  # set by build(): test strings changed the way the edit changed the code
MAX_EDIT_STRINGS = 100   # (guess)
_REGEX = re.compile(r"(?<![\w)\]/])/(?![/*])((?:[^/\\\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])+)/([a-z]*)")


def regex_samples(body: str, flags: str = "") -> list[str]:
    """Strings a JavaScript regular expression matches (the Python walker; a lookahead's text is part of the sample);
    none when Python cannot read the pattern."""
    from runner.feedback import _regex_examples
    pattern = re.sub(r"\(\?<(?=[A-Za-z_])", "(?P<", body.replace("\\/", "/")).replace("(?=", "(?:")
    flag = (re.I if "i" in flags else 0) | (re.M if "m" in flags else 0) | (re.S if "s" in flags else 0)
    return [s for s in _regex_examples(pattern, flag, "search") if s][:4]


def named_constants(source: str, dialect: str, lines: list[str]) -> list[str]:
    """The text of the module's own `const X = ...` (a regular expression, string or number) for every X on `lines`."""
    used = set(re.findall(r"[A-Za-z_$][\w$]*", "\n".join(lines)))
    out = []
    for n in T.parse(source, dialect).root_node.named_children:
        n = n.child_by_field_name("declaration") or n if n.type == "export_statement" else n
        for d in n.named_children if n.type in ("lexical_declaration", "variable_declaration") else []:
            value = d.child_by_field_name("value")
            if value is not None and value.type in ("regex", "string", "number") and T.text(d.child_by_field_name("name")) in used:
                out.append(T.text(value))
    return out


def edit_strings(old_lines: list[str], new_lines: list[str], bases: list[str]) -> list[str]:
    """Strings aimed at an edit: strings its regular expressions match, the string constants and the literal characters of regular expressions on the changed
    lines, put at the start, the end and next to the separators of strings the tests use; and those strings in upper
    case when the edit adds or drops a regex `i` flag or a case conversion."""
    def parts(lines):
        text = "\n".join(lines)
        words = {m.group(1) or m.group(2) for m in re.finditer(r"""\"([^\"\\\n]{1,20})\"|'([^'\\\n]{1,20})'""", text)}
        regexes = _REGEX.findall(text)
        marks = {c for body, _ in regexes for c in re.sub(r"\\[wWdDsSbBux0]", "", body) if not c.isalnum() and c not in "\\()[]|"}
        words |= {s for body, flags in regexes for s in regex_samples(body, flags)}
        case = sum("i" in flags for _, flags in regexes) + len(re.findall(r"to(?:Locale)?(?:Lower|Upper)Case", text))
        return words | marks, case
    (old, old_case), (new, new_case) = parts(old_lines), parts(new_lines)
    tokens = sorted(old ^ new, key=lambda s: (-len(s), s)) + sorted(old & new)  # what the edit added or dropped first
    out: dict = {}
    for b in bases[:12] if old_case != new_case else []:
        out.setdefault(b.upper())
    step = max(1, len(bases) // 4)
    rich = sorted(bases, key=lambda s: -len({c for c in s if not c.isalnum()}))[:4]  # strings with the most structure
    picked = list(dict.fromkeys([*rich, *bases[::step], *([] if bases else ["a", "a/b", STRINGS[-1]])]))[:8]
    for token in tokens:
        for b in picked:
            cut = next((i for i in range(len(b) * 2 // 3, len(b)) if not b[i].isalnum()), len(b) // 2)
            for s in (token, token + b, b + token, b[:cut] + token + b[cut:], b + token + "a"):
                out.setdefault(s)
        if len(out) >= MAX_EDIT_STRINGS:
            break
    return list(out)[:MAX_EDIT_STRINGS]


TYPES: dict = {}  # set by build(): object types and aliases of the target's file and the files it imports
CLASSES: dict = {}  # set by build(): {class name: (file relative to root, constructor params)}
_NEWS: dict = {}  # literal `new X(...)` calls found, per build()
_ROOT: list = [""]


IMPORT_RE = re.compile(r"""\b(import|export)\s+(type\s+)?([^;"'()]*?)\s*from\s*["']([^"']+)["']""")
LOAD_RE = re.compile(r"""\b(?:require\s*\(|import\s*\(|import(?=\s*["']))\s*["']([^"']+)["']""")
_ALIASES: dict = {}  # {root: ts_config.aliases(root)}, read again by each build(), callers() and test selection


def load_aliases(root: str) -> list[dict]:
    _ALIASES[root] = ts_config.aliases(root)
    return _ALIASES[root]


def resolve_relative(root: str, rel: str, spec: str) -> str | None:
    """The project file an import names, as the TypeScript compiler would find it: "./rate" -> "src/rate.ts", or
    "@/rate" through a tsconfig alias. None for a package."""
    if spec.startswith("."):
        return _as_file(root, Path(rel).parent / spec)
    table = _ALIASES[root] if root in _ALIASES else load_aliases(root)
    return next((f for f in (_as_file(root, Path(c)) for c in ts_config.candidates(table, rel, spec)) if f), None)


def _as_file(root: str, base: Path) -> str | None:
    stem = Path(re.sub(r"\.(js|mjs|cjs|jsx)$", "", base.as_posix()))
    for cand in [base] + [stem.with_name(stem.name + e) for e in (".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs")] + \
            [base / ("index" + e) for e in (".ts", ".js")]:
        norm = Path(os.path.normpath(cand))
        if norm.suffix and not norm.as_posix().startswith("../") and (Path(root) / norm).is_file():
            return norm.as_posix()
    return None


def loaded_files(root: str, rel: str, source: str) -> list[str]:
    """The project files a file loads when it runs: imports, re-exports, `import "./x"`, require() and import() of a
    literal. Type-only imports load nothing."""
    specs = [m.group(4) for m in IMPORT_RE.finditer(source) if not m.group(2)] + [m.group(1) for m in LOAD_RE.finditer(source)]
    found = (resolve_relative(root, rel, s) for s in specs)
    return [f for f in dict.fromkeys(found) if f]


def relative_imports(root: str, rel: str, source: str, types: bool = False):
    """[({local name: exported name}, file)] for the imports of project files in one file; "default" for a default import, "*"
    for a namespace. `types` adds type-only imports and re-exports (`export ... from`)."""
    out = []
    for m in IMPORT_RE.finditer(source):
        if not types and (m.group(1) == "export" or m.group(2)):
            continue
        target = resolve_relative(root, rel, m.group(4))
        if target is None:
            continue
        names: dict = {}
        clause = m.group(3)
        braces = re.search(r"\{([^}]*)\}", clause)
        for x in braces.group(1).split(",") if braces else []:
            x = x.strip()
            if x.startswith("type "):
                if not types:
                    continue
                x = x[5:].strip()
            if x:
                parts = [y.strip() for y in x.split(" as ")]
                names[parts[-1]] = parts[0]
        for x in re.sub(r"\{[^}]*\}", "", clause).split(","):
            x = x.strip()
            if x.startswith("*"):
                names[x.split(" as ")[-1].strip()] = "*"
            elif x:
                names[x] = "default"
        out.append((names, target))
    return out


MAX_TYPE_FILES = 20  # (guess) files read for the types a target's parameters name


def project_types(root: str, rel: str) -> tuple[dict, dict]:
    """(object types and aliases, {class: (file, constructor params)}) declared in a file and in the files it reaches
    by relative imports, nearest first; the nearest declaration of a name wins."""
    types: dict = {}
    classes: dict = {}
    queue, seen = [rel], {rel}
    while queue:
        f = queue.pop(0)
        try:
            src = (Path(root) / f).read_text()
            syms = T.extract(src, T.dialect_for(f))[0]
        except Exception:  # noqa: BLE001 - an unreadable file declares nothing
            continue
        for name, v in object_types(src, T.dialect_for(f)).items():
            types.setdefault(name, v)
        for sym in syms:
            if sym.kind != "class" or "." in sym.qualname or re.search(rf"\babstract\s+class\s+{re.escape(sym.qualname)}\b", src):
                continue
            if f != rel and not re.search(rf"\bexport\s+(default\s+)?class\s+{re.escape(sym.qualname)}\b", src):
                continue  # the runner could not import it
            ctor = next((x for x in syms if x.qualname == f"{sym.qualname}.constructor"), None)
            classes.setdefault(sym.qualname, (f, ctor.params if ctor else []))
        for names, target in relative_imports(root, f, src, types=True):
            if f == rel:
                for local, orig in names.items():
                    if local != orig and orig not in ("*", "default"):
                        types.setdefault(local, orig)
            if target not in seen and len(seen) < MAX_TYPE_FILES:
                seen.add(target)
                queue.append(target)
    return types, classes


MAX_CALLERS = 4  # (guess) callers of edited TS functions run per edit
MAX_HOPS = 2


def _local_names(imports: list, file: str, cls: str, same_file: bool) -> set[str]:
    """The names class `cls` of `file` has in a file with these imports."""
    out = {cls} if same_file else set()
    return out | {loc for names, target in imports if target == file for loc, orig in names.items() if orig == cls}


def _receiver_is(text: str, method: str, classes: set[str]) -> bool:
    """Does this function's text call `method` on a value it declares as one of `classes`: `new C(...).m()`, or `x.m()`
    with `x: C` (a parameter or variable) or `x = new C(...)`? Only what the function itself says is read."""
    m = re.escape(method)
    for c in map(re.escape, classes):
        if re.search(rf"\bnew\s+{c}\s*\([^()]*\)\s*\)?\s*\.\s*{m}\s*\(", text):
            return True
        for v in re.findall(rf"(?<![\w$.])([A-Za-z_$][\w$]*)\s*(?:\??\s*:\s*{c}\s*(?=[,)=;|\n])|=\s*new\s+{c}\s*\()", text):
            if re.search(rf"(?<![\w$.]){re.escape(v)}\s*[?!]?\s*\.\s*{m}\s*\(", text):
                return True
    return False


def callers(work_root: str, base_root: str, rel: str, edited: list, limit: int = MAX_CALLERS) -> list:
    """M5: unchanged top-level functions and class methods that call an edited function or method, then their callers
    (MAX_HOPS), nearest first, as runner.diff.Target with via/callee fields (the gate is always the edited function's).
    A function is followed in its own file and in files importing it by a relative path. A method `C.m` is followed as
    `this.m()` in C, and as `x.m()` in files that declare or import C: any `x` when no other scanned class has an `m`,
    else only an `x` the caller itself declares as a C."""
    from runner.diff import Target
    if limit <= 0:
        return []
    load_aliases(work_root)
    taken = {(t.file, t.qualname) for t in edited}
    files = [rel] + [f for f in _files(work_root) if f != rel]
    files = [f for f in files if not f.endswith((".tsx", ".jsx"))
             and not re.search(r"(^|/)(tests?|__tests__|__mocks__|node_modules)/|\.(test|spec)\.", f)]
    texts: dict = {}
    for f in files:
        try:
            texts[f] = (Path(work_root) / f).read_text()
        except (OSError, UnicodeDecodeError):
            pass
    parsed: dict = {}

    def info(f):
        if f not in parsed:
            dialect = T.dialect_for(f)
            try:
                before = (Path(base_root) / f).read_text()
                syms, calls = T.extract(texts[f], dialect)
                parsed[f] = (before, {x.qualname: x for x in syms}, calls,
                             {x.qualname: x for x in T.extract(before, dialect)[0]},
                             relative_imports(work_root, f, texts[f], types=True))
            except Exception:  # noqa: BLE001 - new or unreadable file: no callers in it
                parsed[f] = None
        return parsed[f]

    def calls_of(f, file, qualname):
        """Names under which file `f` calls `file::qualname`, and the pattern a caller's text must hold."""
        _, syms, _, _, imports = info(f)
        cls, _, name = qualname.rpartition(".")
        if cls:
            if f == file or any(target == file and cls in names.values() for names, target in imports):
                return {name}, rf"\.\s*{re.escape(name)}\s*\("
            return set(), ""
        if f == file:
            return {name}, rf"(?<![\w$.]){re.escape(name)}\s*[(<]"
        local = set()
        pats = []
        for names, target in imports:
            for loc, orig in names.items() if target == file else []:
                if orig == "*":
                    local.add(name)
                    pats.append(rf"(?<![\w$.]){re.escape(loc)}\s*\.\s*{re.escape(name)}\s*[(<]")
                elif orig == name:
                    local.add(loc)
                    pats.append(rf"(?<![\w$.]){re.escape(loc)}\s*[(<]")
        return local, "|".join(pats)

    out: list = []
    frontier = [(t.file, t.qualname, t, "") for t in edited if t.kind in ("function", "method")]
    for _hop in range(MAX_HOPS):
        found = []
        for file, qualname, origin, path in frontier:
            cls, _, name = qualname.rpartition(".")
            near = [file] + [f for f in files if f != file]
            unique = True
            if cls:
                owners = {(f, q) for f in near if f in texts and name in texts[f] and info(f)
                          for q, x in info(f)[1].items() if x.kind == "method" and q.rpartition(".")[2] == name}
                unique = len(owners) <= 1
            for f in near:
                # an importing file names the function, its class, or (default import) only its module
                if f not in texts or (f != file and name != "default" and name not in texts[f]) or info(f) is None:
                    continue
                local, pattern = calls_of(f, file, qualname)
                if not local:
                    continue
                before, syms, calls, old_syms, _ = info(f)
                for c in calls:
                    if c.caller is None or c.called_name not in local:
                        continue
                    parts = c.caller.split(".")
                    top = syms.get(parts[0])
                    q = parts[0] if top is not None and top.kind == "function" else ".".join(parts[:2])
                    sym, old = syms.get(q), old_syms.get(q)
                    if sym is None or old is None or (f, q) in taken or not T.targetable(q, sym.kind, syms):
                        continue
                    if not re.search(pattern, sym.node_text):
                        continue
                    if cls and not unique and not (f == file and q.startswith(cls + ".")
                                                   and re.search(rf"\bthis\s*\.\s*{re.escape(name)}\s*\(", sym.node_text)) \
                            and not _receiver_is(sym.node_text, name, _local_names(info(f)[4], file, cls, f == file)):
                        continue  # maybe some other class's method of the same name
                    if not T.same_code(before, texts[f], old, sym, T.dialect_for(f)):
                        continue  # edited itself
                    via = f"calls {qualname}" + (f", which {path}" if path else "")
                    out.append(Target(f, q, sym.kind, old.params, T.sha(sym.node_text + "|" + origin.code_hash),
                                      source=old.node_text, source_start=old.line_start, new_source=sym.node_text,
                                      new_source_start=sym.line_start, via=via, via_file=origin.file,
                                      callees=[origin.qualname], callee_file=origin.file,
                                      callee_old_gate=origin.old_gate, callee_new_gate=origin.new_gate, tables=origin.tables))
                    taken.add((f, q))
                    found.append((f, q, origin, via))
                    if len(out) >= limit:
                        return out
        frontier = found
    return out


def constant_readers(work_root: str, base_root: str, rel: str, before: str, after: str, taken: set,
                     limit: int = MAX_CALLERS) -> list:
    """Functions in other files that read a module constant of `rel` whose value the edit changed, through an import
    (aliases and namespaces followed, re-exports not). Judged on their own lines that read it."""
    from runner.diff import Target
    dialect = T.dialect_for(rel)
    changed = T.changed_constants(before, after, dialect)
    if not changed or limit <= 0:
        return []
    load_aliases(work_root)
    out = []
    for f in _files(work_root):
        if f == rel or TEST_FILE.search(f) or "node_modules/" in f or f.endswith((".tsx", ".jsx")):
            continue
        try:
            new, old = (Path(work_root) / f).read_text(), (Path(base_root) / f).read_text()
        except (OSError, UnicodeDecodeError):
            continue
        local: dict = {}  # {name in f: the constant}
        for names, target in relative_imports(work_root, f, new) if any(c in new for c in changed) else []:
            if target == rel:
                local.update({loc: orig for loc, orig in names.items() if orig in changed or orig == "*"})
        if not local:
            continue
        d = T.dialect_for(f)
        new_syms = {s.qualname: s for s in T.extract(new, d)[0]}
        old_syms = {s.qualname: s for s in T.extract(old, d)[0]}
        for q, a in new_syms.items():
            b = old_syms.get(q)
            if b is None or (f, q) in taken or b.kind != a.kind or not T.targetable(q, a.kind, new_syms):
                continue
            read = {c for loc, c in local.items() if c != "*" and T._lines_reading(new, d, a, {loc})}
            stars = {loc for loc, c in local.items() if c == "*"}
            read |= {c for c in changed for loc in stars if re.search(rf"(?<![\w$.]){re.escape(loc)}\s*\.\s*{re.escape(c)}(?![\w$])", a.node_text)}
            if not read:
                continue
            names = {loc for loc, c in local.items() if c in read} | stars
            gates = [[[ln, ln] for ln in sorted(T._lines_reading(src, d, s, names))] for src, s in ((old, b), (new, a))]
            texts = tuple("\n".join(T.constant_texts(src, dialect, read)) for src in (before, after))
            out.append(Target(f, q, a.kind, b.params, T.sha(a.node_text + "|constants|" + texts[1]), old_gate=gates[0],
                              new_gate=gates[1], source=b.node_text, source_start=b.line_start, new_source=a.node_text,
                              new_source_start=a.line_start, via="reads the constant " + ", ".join(sorted(read)), via_file=rel,
                              callees=sorted(read), callee_file=f, callee_old_gate=gates[0], callee_new_gate=gates[1],
                              edit_text=texts, tables=_imported_entries(before, after, dialect, (old, b), (new, a), d, local, read, stars)))
            if len(out) >= limit:
                return out
    return out


def _imported_entries(before: str, after: str, dialect: str, old: tuple, new: tuple, d: str, local: dict, read: set, stars: set) -> list[dict]:
    """The entries the edit changed in imported tables (lang.ts_tables) for a function given as (file text, symbol) twice."""
    try:
        from lang import ts_tables
        readers = tuple((ts_tables.Scope(text, d), sym) for text, sym in (old, new))
        return ts_tables.of_constants(ts_tables.Scope(before, dialect), ts_tables.Scope(after, dialect),
                                      {c: {loc for loc, orig in local.items() if orig == c} for c in read}, readers, stars)
    except Exception:  # noqa: BLE001 - fail open: the function is checked without them
        return []


def removed_note(root: str, rel: str, before: str | None, after: str | None) -> str | None:
    """What the diff cannot compare: functions, methods and classes of `rel` that the edit removed or renamed, and the
    files that still import a name `rel` no longer has."""
    if before is None or after is None or T.has_errors(after, T.dialect_for(rel)):
        return None
    from guardlib import symbol_diff
    then = {s.qualname: s for s in T.extract(before, T.dialect_for(rel))[0]}
    gone = {c.qualname: c for c in symbol_diff.diff(before, after, rel) if c.kind in ("deleted", "renamed", "visibility_changed")
            and (c.before.kind == "class" or T.targetable(c.qualname, c.before.kind, then))}
    gone = {q: c for q, c in gone.items() if "." not in q or q.split(".")[0] not in gone}  # a removed class says it all
    if not gone:
        return None
    # The name can live on: an import, a re-export, or a constant holding something other than a plain function.
    bound = set(T._module_constants(after, T.dialect_for(rel)))
    for m in IMPORT_RE.finditer(after):
        bound |= set(re.findall(r"[\w$]+", m.group(3)))
    stars = re.search(r"\bexport\s*\*\s*from\b", after) is not None
    words = []
    for q, c in gone.items():
        if c.new_qualname:
            words.append(f"`{q}` (now `{c.new_qualname}`)")
        else:
            words.append(f"`{q}`" + (" (the name is still there, but not as a function written in this file)" if q in bound else ""))
    missing = {q for q in gone if "." not in q and q not in bound and q != "default"}
    users: dict = {}
    if missing and not stars:
        load_aliases(root)
        for f in _files(root):
            if f == rel or "node_modules/" in f:
                continue
            try:
                text = (Path(root) / f).read_text()
            except (OSError, UnicodeDecodeError):
                continue
            if not any(q in text for q in missing):
                continue
            for names, target in relative_imports(root, f, text):
                for orig in set(names.values()) & missing if target == rel else ():
                    users.setdefault(orig, set()).add(f)
    more = f", +{len(words) - 8} more" if len(words) > 8 else ""
    out = (f"{rel} no longer has {', '.join(words[:8])}{more}. There is no old and new version to run side by side, so "
           "nothing is known about this part of the edit.")
    for q, files in sorted(users.items()):
        shown = sorted(files)
        out += f" Still importing `{q}` from it: {', '.join(shown[:5])}" + (f", +{len(shown) - 5} more" if len(shown) > 5 else "") + "."
    return out


def _split(a: str, sep: str) -> list[str]:
    """Split a type at `sep` outside brackets and quotes."""
    out, depth, quote, cur = [], 0, "", ""
    for ch in a:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'`":
            quote = ch
        elif ch in "<([{":
            depth += 1
        elif ch in ">)]}" and not (ch == ">" and cur.endswith("=")):  # "=>" closes nothing
            depth -= 1
        elif ch == sep and depth == 0:
            out.append(cur.strip())
            cur = ""
            continue
        cur += ch
    return [x for x in [*out, cur.strip()] if x]


def _fields(name: str, depth: int = 0) -> list | None:
    """The fields of an object type with its base interfaces' fields; None when a base is not known."""
    own = TYPES.get(name)
    if not isinstance(own, list) or depth > 4:
        return None
    out: dict = {}
    for f in own:
        if f[0] == "...":
            base = _fields(f[1], depth + 1)
            if base is None:
                return None
            out.update({b[0]: b for b in base})
    out.update({f[0]: f for f in own if f[0] != "..."})
    return list(out.values())


def _is_function(ann: str) -> bool:
    """A function type: an arrow outside brackets, or a constructor type."""
    return len(_split(ann.replace("=>", "\0"), "\0")) > 1 or bool(re.match(r"(abstract\s+)?new\s*\(", ann))


def _callbacks(ann: str, consts: list, depth: int) -> list:
    """Stand-ins for a function parameter: one that gives back its argument, and some that always return a value of its type."""
    if re.match(r"(abstract\s+)?new\s*\(", ann):
        return []
    result = ann.replace("=>", "\0", 1).split("\0", 1)[1].strip() if ann.startswith("(") else ""
    result = "boolean" if re.match(r"(asserts\s+)?\w+\s+is\s", result) else result
    values = _pool(result, None, consts, depth + 1)[:4] if result and not result.startswith("Promise<") else []
    takes = not re.match(r"\(\s*\)", ann)
    return [*([{"t": "js_fn"}] if takes else []), *({"t": "js_fn", "v": v} for v in values or [NONE])]


def _anything(consts: list, strs: list) -> list:
    """Values for a parameter that takes any value (`unknown`, `any`, a type parameter): one of every kind first."""
    texts = [s for s in [*EDIT_STRINGS, *TEST_STRINGS, *(c for c in consts if isinstance(c, str))] if s][:12]
    nums = [c for c in consts if isinstance(c, (int, float)) and not isinstance(c, bool)][:6]
    return ["a", 1, True, None, NONE, [], {}, "", 0, False, -1, 2.5, "1", ["a", "b"], [1, 2], {"a": 1}, {"a": None}, {"t": "js_date", "v": DATES[0]},
            {"t": "float", "v": "nan"}, *texts, *nums, *strs[:6]]


def _pool(ann: str | None, default: str | None, consts: list, depth: int = 0) -> list:
    nums = list(dict.fromkeys([c for c in consts if isinstance(c, (int, float)) and not isinstance(c, bool)]
                              + [c + d for c in consts if isinstance(c, int) and not isinstance(c, bool) for d in (-1, 1)]
                              + NUMBERS))
    strs = list(dict.fromkeys([c for c in consts if isinstance(c, str)] + STRINGS + EDIT_STRINGS + TEST_STRINGS))
    a = (ann or "").strip()
    if depth > 6:
        return []  # a type that names itself
    union = _split(a, "|")
    if any(_is_function(part) for part in union):  # what follows the arrow is its result, a union too
        return _callbacks(a, consts, depth)
    if len(union) > 1:
        return [v for part in union for v in _pool(part, None, consts, depth + 1)[:max(8, 60 // len(union))]]
    if a.startswith("(") and a.endswith(")"):
        return _pool(a[1:-1].strip(), default, consts, depth)  # what was in brackets may be a union or a function
    a = re.sub(r"^readonly\s+", "", a)
    generic = re.fullmatch(r"(Map|ReadonlyMap|Set|ReadonlySet|Readonly|Partial|Required)<(.*)>", a, re.S)
    if generic:
        kind, inner = generic.group(1), _split(generic.group(2), ",")
        if kind.endswith("Map") and len(inner) == 2:
            ks, vs = _pool(inner[0], None, consts, depth + 1), _pool(inner[1], None, consts, depth + 1)
            if not ks or not vs:
                return [{"t": "js_map", "v": []}]
            return [{"t": "js_map", "v": [[ks[(i + o) % len(ks)], vs[(i + o) % len(vs)]] for i in range(n)]}
                    for n, o in ((0, 0), (1, 0), (min(3, len(ks)), 0), (min(2, len(ks)), 1))]
        if kind.endswith("Set") and len(inner) == 1:
            vs = _pool(inner[0], None, consts, depth + 1)
            return [{"t": "js_set", "v": vs[:n]} for n in ((0, 1, 3) if vs else (0,))]
        return _pool(generic.group(2), None, consts, depth + 1)
    if a.endswith("[]") or a.startswith("Array<") or a.startswith("ReadonlyArray<"):
        inner = a[:-2] if a.endswith("[]") else a[a.index("<") + 1:-1]
        p = _pool(inner, None, consts, depth + 1)
        if not p:
            return [[]]
        return [[], [p[0]], p[:3], [p[1 % len(p)], p[0]]]
    if a in CLASSES and depth < 2:
        file, ctor_params = CLASSES[a]
        if a not in _NEWS:
            _NEWS[a] = literal_calls(_ROOT[0], a, constructor=True, limit=4)
        rows = _NEWS[a] or grid(ctor_params, consts, 4, depth + 1)
        return [{"t": "new", "cls": a, "from": file, "args": r} for r in rows]
    if isinstance(TYPES.get(a), str):
        return _pool(TYPES[a], None, consts, depth + 1)
    if a in TYPES and depth < 4:
        fields = _fields(a)
        if fields is None or any(f[0] == "t" for f in fields):  # "t" would read as a runner tag
            return []
        pools = [(f, _pool(fa, None, consts, depth + 1), opt) for f, fa, opt in fields]
        if any(not p and not opt for _, p, opt in pools):
            return []
        objs = []
        for i in range(4):
            objs.append({f: p[(i * (j + 1)) % len(p)] for j, (f, p, opt) in enumerate(pools) if p and not (opt and i == 3)})
        return objs
    if re.fullmatch(r"""(["'`]).*\1""", a):
        return [a[1:-1]]
    if re.fullmatch(r"-?\d+(\.\d+)?", a):
        return [json.loads(a)]
    if a == "number":
        return nums
    if a in ("unknown", "any") or (re.fullmatch(r"[A-Z]|T[A-Z]\w*", a) and a not in TYPES and a not in CLASSES):
        return _anything(consts, strs)
    if a == "bigint":
        return [{"t": "bigint", "v": str(c)} for c in nums if isinstance(c, int)]
    if a == "string":
        return strs
    if a == "boolean":
        return [True, False]
    if a in ("null",):
        return [None]
    if a in ("undefined", "void"):
        return [NONE]
    record = re.fullmatch(r"Record<(.*)>", a, re.S)
    if record and len(_split(record.group(1), ",")) == 2 and depth < 4:
        ks, vs = (_pool(x, None, consts, depth + 1) for x in _split(record.group(1), ","))
        ks = [k for k in ks if isinstance(k, str) and k not in ("", "t", "v", "__proto__")] or ["a", "key"]
        if vs:
            step = max(1, len(vs) // 24)
            picked = vs[::step]
            return [{}, *({ks[i % min(len(ks), 3)]: v} for i, v in enumerate(picked)),
                    *({"a": picked[i], "b": picked[(i * 3 + 1) % len(picked)], "c": "x"} for i in range(min(8, len(picked))))]
    if a.startswith("Record<") or a == "object" or a.startswith("{"):
        return [{}, {"a": 1}, {"key": "x"}]
    if a == "Date":
        return [{"t": "js_date", "v": d} for d in DATES]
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
    rest = False
    for p in params:
        if p["name"].startswith("..."):
            ann = (p.get("annotation") or "").strip()
            one = _pool(ann[:-2] if ann.endswith("[]") else None, None, consts, depth)
            if one:
                size = len(one)
                pools.append([[], *([v] for v in one), *([one[i], one[(i * 3 + 1) % size]] for i in range(size)),
                              *([one[i], one[(i + 1) % size], one[(i * 5 + 2) % size]] for i in range(size))])
                rest = True
            break
        if p["name"].startswith(("{", "[")) and not p.get("annotation"):
            break  # a destructured parameter with no type: it and the later ones get their defaults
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
    if n == GRID_ITEMS:  # every value of the longest pool at least once
        n = min(MAX_GRID, max(n, *map(len, pools)))
    out, seen = [], set()
    for i in range(n * 3):
        row = [pool[(i + j * (i // len(pool) + 1)) % len(pool)] for j, pool in enumerate(pools)]
        if rest:
            row = [*row[:-1], *row[-1]]
        key = json.dumps(row, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(row)
        if len(out) >= n:
            break
    return out


MAX_RELATED = 60  # (guess)


def related_rows(params: list[dict], consts: list) -> list[list]:
    """Rows where one string argument is built from another (the same, or it plus more text): what code that compares,
    strips or joins its arguments tells apart, and what independent values almost never give."""
    at = [i for i, p in enumerate(params) if not p["name"].startswith(("{", "[", "...")) and
          "string" in _split(p.get("annotation") or ("string" if (p.get("default") or "")[:1] in "\"'" and p.get("default") else ""), "|")]
    if len(at) < 2:
        return []
    others = [_pool(p.get("annotation"), p.get("default"), consts)[:1] or ([NONE] if p.get("optional") else []) for p in params
              if not p["name"].startswith("...")]
    if any(not o for o in others):
        return []
    bases = [s for s in dict.fromkeys(TEST_STRINGS + STRINGS) if s.strip() and len(s) <= 40][:6]
    marks = [c for c in dict.fromkeys(c for s in [*(x for x in consts if isinstance(x, str)), *TEST_STRINGS] for c in s if not c.isalnum())][:8]
    tails = list(dict.fromkeys(["", "x", *(m + "x" for m in marks), *(m * 2 + "x" for m in marks), *marks]))
    out = []
    for tail in tails:
        for b in bases:
            for j, k in ((at[0], at[1]), (at[1], at[0])):
                row = [o[0] for o in others]
                row[k], row[j] = b, b + tail
                out.append(row)
    step = max(1, len(out) // MAX_RELATED)
    return out[::step][:MAX_RELATED]


def table_rows(root: str, name: str, params: list[dict], limit: int = 60) -> list[list]:
    """Rows from the tables of tests that mention `name`: object literals with the parameters' names as keys
    (`{ input: "/a", base: "/b", out: "/" }`)."""
    names = [p["name"] for p in params]
    need = [p["name"] for p in params if not p.get("optional")] or names[:1]
    if not names or any(not re.fullmatch(r"[\w$]+", n) for n in need):
        return []
    out = []
    for rel in _files(root):
        if not TEST_FILE.search(rel) or len(out) >= limit:
            break
        try:
            src = (Path(root) / rel).read_bytes()
        except OSError:
            continue
        if not re.search(rb"(?<![\w$])" + re.escape(name).encode() + rb"(?![\w$])", src):
            continue
        stack = [T.parse(src, T.dialect_for(rel)).root_node]
        while stack and len(out) < limit:
            n = stack.pop()
            stack.extend(reversed(n.named_children))
            if n.type != "object":
                continue
            got = {}
            for c in n.named_children:
                if c.type == "pair":
                    k = c.child_by_field_name("key")
                    try:
                        got[T.text(k).strip("\"'")] = literal(c.child_by_field_name("value"))
                    except _NotLiteral:
                        pass
            if all(x in got for x in need):
                row = [got.get(x, NONE) for x in names]
                while row and row[-1] == NONE:
                    row.pop()
                out.append(row)
    return out


def edit_values(name: str, lines: list[str]) -> list:
    """Values the edited lines test a parameter against: `typeof x === "boolean"`, `x !== 0`, `Array.isArray(x)`."""
    text, n = "\n".join(lines), re.escape(name)
    samples = {"boolean": [True, False], "number": [0, 1, 2.5], "string": ["", "a"], "undefined": [NONE], "object": [None, {"a": 1}],
               "bigint": [{"t": "bigint", "v": "1"}], "symbol": [{"t": "symbol", "v": "s"}],
               "function": [{"t": "js_fn"}, {"t": "js_fn", "v": 1}]}
    out = [v for k in re.findall(rf"typeof\s+{n}\s*[!=]==?\s*[\"'](\w+)[\"']", text) for v in samples.get(k, [])]
    if out:  # the other side of the test: a value of another kind
        out += ["a", 1]
    for raw in re.findall(rf"(?<![\w$.]){n}\s*(?:[!=]==?|[<>]=?)\s*(-?\d+(?:\.\d+)?|null|undefined|true|false)(?![\w.])", text):
        try:
            out.append(NONE if raw == "undefined" else json.loads(raw))
        except ValueError:
            pass  # a leading zero
    if re.search(rf"isArray\({n}\)", text):
        out += [[], ["a"], ["a", "b"], "a", {"a": 1}, NONE]
    return [json.loads(x) for x in dict.fromkeys(json.dumps(v) for v in out)]


MAX_ENTRIES = 24      # (guess) changed table entries inputs are built for, spread over all of them
MAX_ENTRY_ROWS = 80   # (guess) inputs built for them, besides all others
_ENTRY_BASES = (1, 0, 4)  # which value of its pool every other argument has, one row each


def _hold(ann: str | None, default: str | None, v, consts: list, depth: int = 0) -> list:
    """Values of a parameter's type that hold `v`: itself, in a list, Set, Map or object, as an argument of a class."""
    a = re.sub(r"^readonly\s+", "", (ann or "").strip())
    kind = "boolean" if isinstance(v, bool) else "number" if isinstance(v, (int, float)) else "string" if isinstance(v, str) else ""
    if depth > 4:
        return []

    def inside(x):
        return _hold(x, None, v, consts, depth + 1)

    def some(x):
        return (_pool(x, None, consts, depth + 1) or [NONE])[0]
    if not a:
        like = "" if default is None else "string" if default[:1] in "\"'`" else "number" if re.match(r"-?[\d.]", default) else \
            "boolean" if default in ("true", "false") else "string[]" if default.startswith("[") else "unknown"
        return inside(like) if like else [v]
    union = _split(a, "|")
    if any(_is_function(part) for part in union):
        return []
    if len(union) > 1:
        return [x for part in union for x in inside(part)]
    if a.startswith("(") and a.endswith(")"):
        return inside(a[1:-1])
    generic = re.fullmatch(r"(Map|ReadonlyMap|Record|Set|ReadonlySet|Array|ReadonlyArray|Readonly|Partial|Required)<(.*)>", a, re.S)
    if a.endswith("[]") or generic and generic.group(1).endswith("Array"):
        return [[x] for x in inside(a[:-2] if a.endswith("[]") else generic.group(2))]
    if generic:
        name, inner = generic.group(1), _split(generic.group(2), ",")
        if name.endswith("Set"):
            return [{"t": "js_set", "v": [x]} for x in inside(inner[0])]
        if len(inner) != 2:
            return inside(generic.group(2))
        pairs = [(k, some(inner[1])) for k in inside(inner[0])] + [(some(inner[0]), x) for x in inside(inner[1])]
        if name == "Record":
            return [{k or "a": x} for k, x in pairs if isinstance(k, str) and k not in ("t", "v", "__proto__")]
        return [{"t": "js_map", "v": [[k, x]]} for k, x in pairs]
    if a in CLASSES and depth < 2:
        file, params = CLASSES[a]
        return [{"t": "new", "cls": a, "from": file, "args": row} for row in _rows_holding(params, [v], consts, depth + 1)]
    if isinstance(TYPES.get(a), str):
        return inside(TYPES[a])
    fields = _fields(a) if a in TYPES else None
    if a.startswith("{"):
        fields = object_types(f"type X = {a}").get("X")
    if fields:
        base = _pool(a, None, consts, depth) if a in TYPES else [{f: some(x) for f, x, opt in fields if not opt}]
        return [{**b, f: x} for b in base for f, ty, _ in fields if f not in ("t", "v", "...") for x in inside(ty)[:2]]
    if a in ("unknown", "any") or (re.fullmatch(r"[A-Z]|T[A-Z]\w*", a) and a not in TYPES):
        return [v]
    if re.fullmatch(r"keyof\s+typeof\s+[\w$.]+", a):
        return [v] if kind == "string" else []
    if re.fullmatch(r"""(["'`]).*\1""", a):
        return [v] if a[1:-1] == v else []
    if kind == "number" and a == "string":
        return [str(v)]
    if kind == "string" and a == "number" and re.fullmatch(r"-?\d+(\.\d+)?", v):
        return [float(v) if "." in v else int(v)]
    return [v] if kind and a == kind or v is None and a == "null" or kind == "number" and a == repr(v) else []


def _together(a, b) -> list:
    """Two values for one parameter, each holding a part of the entry, as one that holds both."""
    if isinstance(a, list) and isinstance(b, list):
        return [a + b, b + a]
    if isinstance(a, dict) and isinstance(b, dict):
        if a.get("t") == b.get("t") and a.get("t") in ("js_set", "js_map"):
            return [{**a, "v": a["v"] + b["v"]}]
        if "t" not in a and "t" not in b:
            return [{**a, k: v} for k, v in b.items() if a.get(k) != v] if a.keys() == b.keys() else [{**a, **b}]
    return []


def _rows_holding(params: list[dict], parts: list, consts: list, depth: int = 0, given: list | None = None, own: int = 0) -> list[list]:
    """Argument lists that hold every one of `parts` (a table entry's key, or key and member), the other arguments filled
    from their types; as many parts as fit when not all do. `given`: arguments known to work, used where nothing is put.
    The parameters from `own` on are tried first."""
    params = params[:next((i for i, p in enumerate(params) if p["name"].startswith(("{", "[")) and not p.get("annotation")), len(params))]
    rest = params[-1]["name"].startswith("...") if params else False
    pools, holds = [], []
    for i, p in enumerate(params):
        if p["name"].startswith("..."):
            pools.append([[]])
        elif given is not None and i < len(given):
            pools.append([given[i]])
        else:
            pools.append(_pool(p.get("annotation"), p.get("default"), consts, depth) or ([NONE] if p.get("optional") else []))
        holds.append([_hold(p.get("annotation"), p.get("default"), v, consts, depth)[:8] for v in parts])
    order = [*range(own, len(params)), *range(min(own, len(params)))]
    puts: list = []
    if len(parts) > 1:
        for i in order:
            for j in order:
                for a in holds[i][0]:
                    for b in holds[j][1]:
                        puts += [{i: a, j: b}] if i != j else [{i: x} for x in _together(a, b)]
    puts = puts or [{i: a} for part in range(len(parts)) for i in order for a in holds[i][part]]
    puts = [put for put in puts if all(pool or i in put for i, pool in enumerate(pools))]
    rows = [[put[i] if i in put else pool[at % len(pool)] for i, pool in enumerate(pools)] for at in _ENTRY_BASES for put in puts]
    return [[*row[:-1], *row[-1]] for row in rows] if rest else rows


def _spread(items: list, n: int) -> list:
    """At most n of them, from the first to the last."""
    return items if len(items) <= n else [items[i * len(items) // n] for i in range(n)]


def entry_inputs(t, consts: list, ctor_params: list[dict], receivers: list) -> list[tuple]:
    """[(receiver, arguments)] that name the table entries the edit changed (t.tables), taken in turns: the key and the
    member inside its value together where two places take them (a method's receiver counts), a text of the tests with an
    unchanged entry replaced by the changed one, then old and new values (these first for an entry the code names itself)."""
    queues = []
    n = len(ctor_params) if t.kind == "method" and receivers != [None] else 0
    givens = [[*g, *[NONE] * (n - len(g))][:n] for g in receivers[:2]] if n else [None]

    def holding(parts, given=givens[0]):
        return _rows_holding([*ctor_params, *t.params] if n else t.params, parts, consts, given=given, own=n) if parts else []
    for e in _spread(t.tables, MAX_ENTRIES):
        path = [k for k in e["need"] or e["path"] if k is not None][:2]
        rows = [row for turn in itertools.zip_longest(*(holding(path, g) for g in givens)) for row in turn if row is not None]
        nums = [x + d for x in e["values"] if isinstance(x, (int, float)) and not isinstance(x, bool) for d in (0, 1, -1)]
        ends = [r for v in [*[x for x in e["values"] if isinstance(x, str)], *nums] for r in holding([v])[:2]]
        near = "|".join(re.escape(w) for w in e["near"] if w)
        words = re.compile(rf"(?<![\w$-])(?:{near})(?![\w$-])")
        texts = [words.sub(lambda _: str(path[0]), s) for s in TEST_STRINGS if s not in e["near"] and words.search(s)] if path and near else []
        swapped = [r for s in texts[:2] for r in holding([s])[:1]]
        queues.append([*rows[:1], *swapped, *rows[1:], *ends] if e["need"] else [*ends, *swapped, *rows])
    out, seen = [], set()
    for turn in range(max(map(len, queues), default=0)):
        for rows in queues:
            if turn < len(rows) and len(out) < MAX_ENTRY_ROWS:
                row = rows[turn]
                pair = (row[:n], row[n:]) if n else (receivers[len(out) % len(receivers)], row)
                key = json.dumps(pair, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    out.append(pair)
    return out


def _named(c, out: dict, state: bool = False) -> dict:
    """{value: how often it stands} in a recorded input (runner canon form). The names of an instance's own fields are not
    values; the keys of a plain object or Map are."""
    if isinstance(c, dict):
        t, v = c.get("t"), c.get("v")
        if t in ("v", "bool", "float"):
            word = v if isinstance(v, str) else json.dumps(v)
            out[word] = out.get(word, 0) + 1
        elif t in ("list", "set"):
            for x in v:
                _named(x, out)
        elif t in ("dict", "map"):
            for k, x in v:
                if not state:
                    _named(k, out)
                _named(x, out)
        elif t == "obj":
            _named(c.get("state"), out, True)
    return out


def unused_entries(t, outcomes: dict, old_lines: list[int], new_lines: list[int], first: int = 0) -> str:
    """Why a pass would say nothing about the table entries the edit changed, or "". An entry was used when one compared
    input holds its key (and the member inside the key's value) somewhere in its arguments or receiver, and ran a line
    the function is judged by; an entry with nothing to name has its part in every call, and a pass means those lines ran.
    `first`: the position of the first input built for the entries. That is all it shows: not that the value got as far as
    the table, nor that every changed entry was used."""
    from lang.ts_tables import word
    from runner.node_diff import comparable, silent, unread
    if any(not e["need"] for e in t.tables):
        return ""
    by_key: dict = {}  # {the first value to name: all values to name, per entry}
    for e in t.tables:
        need = [word(k) for k in e["need"]]
        by_key.setdefault(need[0], []).append(need)
    for a, b, new in zip(outcomes.get("old_a", []), outcomes.get("old_b", []), outcomes.get("new", [])):
        if not all(o.get("k") in ("return", "raise") for o in (a, b, new)) or comparable(a) != comparable(b) or unread(a, new) or silent(a, new):
            continue
        if not (set(a.get("lines", [])) & set(old_lines) or set(new.get("lines", [])) & set(new_lines)):
            continue
        given = a.get("args_canon") or {}
        both = {k.get("v"): x for k, x in given["v"]} if given.get("t") == "dict" else {"args": given}
        have = _named(both.get("self"), _named(both.get("args"), {}))
        if any(all(have.get(k, 0) >= need.count(k) for k in need) for key in have for need in by_key.get(key, ())):
            return ""
    cut = [i for i, runs in enumerate(zip(*(outcomes.get(k, []) for k in ("old_a", "old_b", "new")))) if i >= first
           and any(o.get("k") in ("timeout", "crash", "not_run") for o in runs)]
    shown: dict = {}
    for e in t.tables:
        shown.setdefault(e["constant"], []).append(e["show"])
    return ("the edit changed entries of " + "; ".join(
        f"`{c}` ({', '.join(s[:3])}" + (f", +{len(s) - 3} more" if len(s) > 3 else "") + ")" for c, s in shown.items())
        + ", and no input used one of them" + (f" ({len(cut)} inputs built for this did not run to the end)" if cut else ""))


def constants(source_lines: list[str]) -> list:
    out = []
    for line in source_lines:
        for m in re.finditer(r"""(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])|"([^"\\]{0,40})"|'([^'\\]{0,40})'""", line):
            if m.group(1) is not None or m.group(2) is not None:
                out.append(m.group(1) if m.group(1) is not None else m.group(2))
            else:
                n = m.group(0)  # "02" (in a regex, say) is a number here but not JSON
                out.append(float(n) if "." in n else int(n))
    return list(dict.fromkeys(out))


def build(root: str, t, after_source: str | None = None) -> list[dict]:
    """Inputs for a TS target (runner.diff.Target with kind function or method), built from the code before the edit
    in `root` plus the edit's constants."""
    name = t.qualname.split(".")[-1]
    changed = [ln for a, b in t.new_gate for ln in range(a, b + 1)]
    new_lines = (t.new_source or "").split("\n")
    edit_lines = [new_lines[ln - t.new_source_start] for ln in changed if 0 <= ln - t.new_source_start < len(new_lines)]
    old_lines = (t.source or "").split("\n")
    new_edit = list(edit_lines)
    edit_lines += [old_lines[ln - t.source_start] for a, b in t.old_gate for ln in range(a, b + 1)
                   if 0 <= ln - t.source_start < len(old_lines)]
    old_edit = edit_lines[len(new_edit):]
    dialect = T.dialect_for(t.file)
    try:  # constants the edited lines name: the module before the edit, and after it for the new lines
        before = (Path(root) / t.file).read_text()
    except (OSError, UnicodeDecodeError):
        before = ""
    old_edit += named_constants(before, dialect, old_edit)
    new_edit += named_constants(after_source or before, dialect, new_edit)
    if t.edit_text:  # the changed constants are in another file
        old_edit.append(t.edit_text[0])
        new_edit.append(t.edit_text[1])
    consts = constants(new_edit + old_edit)
    TYPES.clear()
    CLASSES.clear()
    _NEWS.clear()
    _ROOT[0] = root
    load_aliases(root)
    types, classes = project_types(root, t.file)
    TYPES.update(types)
    CLASSES.update(classes)
    ctor_target = name == "constructor"
    owner = t.qualname.split(".")[0]
    TEST_STRINGS[:] = test_strings(root, owner if ctor_target else name)
    EDIT_STRINGS[:] = edit_strings(old_edit, new_edit, TEST_STRINGS) if edit_lines else []
    rows = [(a, "literal") for a in literal_calls(root, owner if ctor_target else name, constructor=ctor_target)]
    rows += [(a, "table") for a in table_rows(root, name, t.params)] if not ctor_target else []
    for i, p in enumerate(t.params):
        head = [_pool(q.get("annotation"), q.get("default"), consts)[1:2] for q in t.params[:i]]
        if all(head):
            rows += [([h[0] for h in head] + [v], "edit") for v in edit_values(p["name"], old_edit + new_edit)]
    rows += [(a, "edit") for a in related_rows(t.params, consts)]
    rows += [(a, "grid") for a in grid(t.params, consts)]
    receivers: list = [None]
    ctor = None
    if t.kind == "method" and not ctor_target:
        cls = t.qualname.split(".")[0]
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
        if t.kind == "method" and not ctor_target:
            item["construct"] = receivers[i % len(receivers)]
        key = json.dumps(item, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        items.append(item)
    if t.tables and after_source:  # a value the edit adds to a type together with its table entry
        for alias, ty in object_types(after_source, dialect).items():
            both = [_split(x, "|") for x in (TYPES.get(alias), ty) if isinstance(x, str)]
            if len(both) == 2 and all(re.fullmatch(r"""(["'`]).*\1|-?\d+""", x) for part in both for x in part):
                TYPES[alias] = " | ".join(dict.fromkeys([*both[0], *both[1]]))
    if t.tables:
        have = {json.dumps([i.get("construct"), i["args"]], sort_keys=True) for i in items}
        items += [{"args": args, "source": "edit", "entry": True, **({} if given is None else {"construct": given})}
                  for given, args in entry_inputs(t, consts, ctor.params if ctor is not None else [], receivers)
                  if json.dumps([given, args], sort_keys=True) not in have]
    for i, item in enumerate(items):
        item["id"] = i
    return items
