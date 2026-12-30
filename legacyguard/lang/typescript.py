"""M5 (plan docs/research/2026-12-13-m5-plan.md, step 2): the TypeScript/JavaScript adapter, guard side.

tree-sitter-typescript (typescript and tsx grammars) and tree-sitter-javascript (javascript, JSX included), pinned in
requirements.txt (D1 a). Three adapters share this code, one per grammar.

Symbols: function declarations (generator and async too), `const f = () => ...` / `function` expressions bound to a
name, classes, class methods, getters and setters, class fields holding a function, and `export default function`
without a name ("default"). Qualnames: `f`, `Class.method`, nested functions as `outer.inner`.

Targets (changed_targets): top-level functions and class methods whose code changed apart from comments and
whitespace; a nested function's change is the enclosing function's (its text changes too). Gates are the changed
lines, from a line diff of the function's text, minus blank, comment-only and brace-only lines: old-tree lines for
what was removed or changed, new-tree lines for what was added or changed. The Node runner reports V8 coverage per
line (a line counts when its first code character ran), so a gate line is a line, not a statement."""
from __future__ import annotations

import difflib
import os
import re

from tree_sitter import Language, Parser

from lang.base import Call, RunnerSpec, Symbol, TestPlan, sha

_LANGS: dict[str, Language] = {}


def _language(dialect: str) -> Language:
    if dialect not in _LANGS:
        if dialect == "javascript":
            import tree_sitter_javascript as tsj
            _LANGS[dialect] = Language(tsj.language())
        else:
            import tree_sitter_typescript as tst
            _LANGS[dialect] = Language(tst.language_tsx() if dialect == "tsx" else tst.language_typescript())
    return _LANGS[dialect]


_PARSERS: dict[str, Parser] = {}


def parse(source: str | bytes, dialect: str = "typescript"):
    if dialect not in _PARSERS:
        _PARSERS[dialect] = Parser(_language(dialect))
    return _PARSERS[dialect].parse(source.encode() if isinstance(source, str) else source)


def text(node) -> str:
    return node.text.decode("utf8", "replace") if node is not None else ""


def dialect_for(path: str | None) -> str:
    ext = os.path.splitext(str(path or ""))[1].lower()
    if ext in (".js", ".mjs", ".cjs", ".jsx"):
        return "javascript"
    if ext == ".tsx":
        return "tsx"
    return "typescript"


FUNC_NODES = ("function_declaration", "generator_function_declaration", "function_expression", "arrow_function",
              "generator_function", "function")
CLASS_NODES = ("class_declaration", "abstract_class_declaration", "class")


def params_of(func) -> list[dict]:
    out = []
    ps = func.child_by_field_name("parameters")
    if ps is None:
        single = func.child_by_field_name("parameter")  # `x => x`
        return [{"name": text(single), "annotation": None, "default": None, "optional": False}] if single else []
    for p in ps.named_children:
        name = ann = default = None
        optional = p.type == "optional_parameter"
        if p.type in ("required_parameter", "optional_parameter"):
            pat = p.child_by_field_name("pattern")
            name = text(pat)
            ann = text(p.child_by_field_name("type")).lstrip(":").strip() or None
            default = text(p.child_by_field_name("value")) or None
        elif p.type == "identifier":
            name = text(p)
        elif p.type == "assignment_pattern":
            name, default = text(p.child_by_field_name("left")), text(p.child_by_field_name("right"))
        elif p.type in ("rest_pattern", "object_pattern", "array_pattern"):
            name = text(p)
        else:
            continue
        if name:
            out.append({"name": name, "annotation": ann, "default": default, "optional": optional or default is not None})
    return out


def _decorators(node) -> list[str]:
    """Decorators written before a class (on its export statement or itself) or before a method in a class body."""
    out = []
    prev = node.prev_named_sibling
    while prev is not None and prev.type == "decorator":
        out.insert(0, text(prev).lstrip("@").strip())
        prev = prev.prev_named_sibling
    for c in node.children:
        if c.type == "decorator":
            out.append(text(c).lstrip("@").strip())
    if node.parent is not None and node.parent.type == "export_statement":
        out = [text(c).lstrip("@").strip() for c in node.parent.children if c.type == "decorator"] + out
    return out


def _symbol(qual, kind, node, func, whole, decs) -> Symbol:
    body = func.child_by_field_name("body") if func is not None else node.child_by_field_name("body")
    end = body.start_byte if body is not None else whole.end_byte
    sig = whole.text[: max(0, end - whole.start_byte)].decode("utf8", "replace").strip()
    return Symbol(qual, kind, whole.start_point[0] + 1, whole.end_point[0] + 1, sig, sha(sig), sha(whole.text), decs,
                  params_of(func) if func is not None else [], text(whole), sha("\n".join(decs)))


def extract(source: str | bytes, dialect: str = "typescript") -> tuple[list[Symbol], list[Call]]:
    tree = parse(source, dialect)
    symbols: list[Symbol] = []
    calls: list[Call] = []

    def walk(node, scope: list[str], func: str | None, in_class: bool):
        for child in node.children:
            t = child.type
            if t in ("function_declaration", "generator_function_declaration"):
                nm = text(child.child_by_field_name("name"))
                qual = ".".join(scope + [nm])
                symbols.append(_symbol(qual, "function", child, child, child, []))
                walk(child, scope + [nm], qual, False)
                continue
            if t in CLASS_NODES and child.child_by_field_name("name") is not None:
                nm = text(child.child_by_field_name("name"))
                qual = ".".join(scope + [nm])
                symbols.append(_symbol(qual, "class", child, None, child, _decorators(child)))
                body = child.child_by_field_name("body")
                if body is not None:
                    walk(body, scope + [nm], func, True)
                continue
            if t == "method_definition" and in_class:
                nm = text(child.child_by_field_name("name"))
                qual = ".".join(scope + [nm])
                symbols.append(_symbol(qual, "method", child, child, child, _decorators(child)))
                walk(child, scope + [nm], qual, False)
                continue
            if t in ("public_field_definition", "field_definition") and in_class:
                val = child.child_by_field_name("value")
                nm = child.child_by_field_name("name") or child.child_by_field_name("property")
                if val is not None and val.type in FUNC_NODES and nm is not None:
                    qual = ".".join(scope + [text(nm)])
                    symbols.append(_symbol(qual, "method", child, val, child, _decorators(child)))
                    walk(val, scope + [text(nm)], qual, False)
                    continue
            if t == "variable_declarator":
                val = child.child_by_field_name("value")
                nm = child.child_by_field_name("name")
                if val is not None and val.type in FUNC_NODES and nm is not None and nm.type == "identifier":
                    qual = ".".join(scope + [text(nm)])
                    whole = child.parent if child.parent is not None and len(child.parent.named_children) == 1 else child
                    symbols.append(_symbol(qual, "function", child, val, whole, []))
                    walk(val, scope + [text(nm)], qual, False)
                    continue
            if t == "export_statement":
                val = child.child_by_field_name("value")
                if val is not None and val.type in FUNC_NODES:  # export default function (x) {...}
                    qual = ".".join(scope + ["default"])
                    symbols.append(_symbol(qual, "function", child, val, child, []))
                    walk(val, scope + ["default"], qual, False)
                    continue
            if t in ("call_expression", "new_expression"):
                fn = child.child_by_field_name("function") or child.child_by_field_name("constructor")
                name = None
                if fn is not None and fn.type == "identifier":
                    name = text(fn)
                elif fn is not None and fn.type == "member_expression":
                    name = text(fn.child_by_field_name("property")) or None
                if name:
                    calls.append(Call(func, name, child.start_point[0] + 1))
            walk(child, scope, func, in_class if t in ("class_body",) else False)

    walk(tree.root_node, [], None, False)
    return symbols, calls


def has_errors(source: str | bytes, dialect: str = "typescript") -> bool:
    return parse(source, dialect).root_node.has_error


# ---------------------------------------------------------------- the diff

_TYPE_NODES = {"type_annotation", "type_parameters", "type_arguments", "asserts_annotation", "type_predicate_annotation",
               "implements_clause", "type_alias_declaration", "interface_declaration", "abstract_method_signature",
               "method_signature", "function_signature"}
_PARAMS = ("required_parameter", "optional_parameter")


def _is_type(n) -> bool:
    """A node that only the type checker reads: it is gone when the code runs."""
    if n.type in _TYPE_NODES:
        return True
    p = n.parent
    if p is None:
        return False
    if n.type in ("accessibility_modifier", "readonly"):
        return p.type not in _PARAMS  # `constructor(private x)` assigns a field
    if n.type == "override_modifier":  # so does `constructor(override x)`
        return p.type not in _PARAMS or any(c.type in ("accessibility_modifier", "readonly") for c in p.children)
    if n.type in ("?", "!"):
        return p.type in ("optional_parameter", "public_field_definition", "variable_declarator", "non_null_expression")
    if p.type in ("as_expression", "satisfies_expression"):
        return n.start_byte != p.children[0].start_byte
    return False


def erase_types(source: str, dialect: str) -> str:
    """The source with everything only the type checker reads replaced by spaces (line numbers kept)."""
    data = bytearray(source.encode("utf-8"))
    stack = [parse(source, dialect).root_node]
    while stack:
        n = stack.pop()
        if _is_type(n):
            for i in range(n.start_byte, n.end_byte):
                if data[i] not in (10, 13):
                    data[i] = 32
        else:
            stack.extend(n.children)
    return data.decode("utf-8")


def _tokens(node) -> list[str]:
    """Leaf texts without comments and types: the code that runs, apart from whitespace."""
    out = []

    def walk(n):
        if n.type == "comment" or _is_type(n):
            return
        if n.child_count == 0:
            out.append(text(n))
            return
        if n.type in ("string", "template_string"):
            out.append(text(n))
            return
        for c in n.children:
            walk(c)
    walk(node)
    return out


def _node_at(source: str, line: int, dialect: str):
    tree = parse(source, dialect)
    best = None

    def walk(n):
        nonlocal best
        if n.start_point[0] + 1 == line and n.type in ("function_declaration", "generator_function_declaration",
                                                         "method_definition", "public_field_definition",
                                                         "field_definition", "lexical_declaration",
                                                         "variable_declaration", "variable_declarator",
                                                         "export_statement"):
            if best is None:
                best = n
        if n.start_point[0] + 1 <= line <= n.end_point[0] + 1:
            for c in n.children:
                walk(c)
    walk(tree.root_node)
    return best


def same_code(before: str, after: str, b: Symbol, a: Symbol, dialect: str) -> bool:
    nb, na = _node_at(before, b.line_start, dialect), _node_at(after, a.line_start, dialect)
    return nb is not None and na is not None and _shape(nb) == _shape(na)


def _shape(node) -> list[str]:
    """The tree as it runs: its named nodes and tokens. Left out: comments, types, what wraps something for the type checker
    (`x as T`, `x!`, `x?: T`), and the semicolons and trailing commas that only a formatter adds or takes away. Semicolons and
    commas that mean something stay: in a `for` header, an empty statement, a gap in an array, after a field named like the first
    word of the next member (`get;` before `x() {}`)."""
    out = []

    def walk(n):
        if n.type == "comment" or _is_type(n):
            return
        if n.child_count == 0 or n.type in ("string", "template_string"):
            out.append(text(n))
            return
        wrapper = n.type in ("as_expression", "satisfies_expression", "non_null_expression", "type_assertion", "required_parameter", "optional_parameter")
        out.extend([] if wrapper else ["<" + n.type])
        kids = [c for c in n.children if c.type != "comment"]
        for i, c in enumerate(kids):
            if c.type == ";" and n.type not in ("for_statement", "empty_statement") \
                    and not (n.type == "class_body" and i and text(kids[i - 1]) in ("static", "get", "set", "accessor")):
                continue
            if c.type == "," and 0 < i < len(kids) - 1 and kids[i + 1].type in (")", "]", "}") and kids[i - 1].type not in (",", "["):
                continue
            walk(c)
        out.extend([] if wrapper else [">"])
    walk(node)
    return out


def _code_rows(source: str, dialect: str) -> tuple[set[int], dict[int, int]]:
    """The rows (0-based) with code on them: a token that is neither part of a comment nor a bracket, comma or semicolon. Read from
    the tree, because a row that begins with `*` or `/*` may be code (`* rate`, `/* why */ n + 1`). Then the blank rows inside a
    text of several rows, each with the row the text starts on: nothing can say of a blank row that it ran."""
    out, blank, stack, rows = set(), {}, [parse(source, dialect).root_node], source.split("\n")
    while stack:
        n = stack.pop()
        if n.type in ("comment", "html_comment"):
            continue
        if n.child_count and n.type != "template_string":
            stack.extend(n.children)
        elif n.end_byte > n.start_byte and n.type not in _BRACKETS:
            for row in range(n.start_point[0], n.end_point[0] + 1):
                if rows[row].strip():
                    out.add(row)
                else:
                    blank[row] = n.start_point[0]
    return out, blank


_BRACKETS = set("{}()[];,")


def changed_lines(b: Symbol, a: Symbol, before: str, after: str, dialect: str) -> tuple[list[int], list[int]]:
    """(old lines, new lines) that a line diff of the function's text marks as changed, code lines only. Types are left
    out: a line whose types alone changed runs the same. For two functions whose code differs there is always a line: an edit without
    one would not be checked, and nobody would be told."""
    def lines(source, sym):
        text = erase_types(source, dialect)
        whole, bare = source.split("\n"), text.split("\n")
        span = slice(sym.line_start - 1, sym.line_end)
        return bare[span], [x.strip() if x == w else re.sub(r"\s*([^\w\s])\s*", r"\1", x.strip())
                            for x, w in zip(bare[span], whole[span])], _code_rows(text, dialect)
    (old, old_keys, (old_code, old_blank)), (new, new_keys, (new_code, new_blank)) = lines(before, b), lines(after, a)

    def differing(left, right, old_row, new_row):
        """The changed rows, each as the row that `old_row` or `new_row` gives for it (None: left out)."""
        o_out, n_out = set(), set()
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
            if tag != "equal":
                o_out |= {old_row(b.line_start - 1 + i) for i in range(i1, i2)}
                n_out |= {new_row(a.line_start - 1 + j) for j in range(j1, j2)}
        return tuple([row + 1 for row in sorted(x - {None})] for x in (o_out, n_out))
    found = differing(old_keys, new_keys, lambda i: i if i in old_code else None, lambda j: j if j in new_code else None)
    if not any(found):   # a bracket or a comma alone, or a blank row inside a text: there the row the text starts on
        found = differing(old_keys, new_keys, lambda i: i if old[i - b.line_start + 1].strip() else old_blank.get(i),
                          lambda j: j if new[j - a.line_start + 1].strip() else new_blank.get(j))
    return found if any(found) else differing(old, new, lambda i: i, lambda j: j)


def targetable(qualname: str, kind: str, by_name: dict) -> bool:
    """Top-level functions and class methods (not nested functions, not methods of nested classes)."""
    parts = qualname.split(".")
    if kind == "function":
        return len(parts) == 1
    if kind == "method":
        return len(parts) == 2 and by_name.get(parts[0]) is not None and by_name[parts[0]].kind == "class"
    return False


def _module_constants(source: str, dialect: str) -> dict:
    """{name: (tokens of its value, names the value reads)} for the module's own variables that are not functions."""
    out = {}
    for n in parse(source, dialect).root_node.named_children:
        if n.type == "export_statement":
            n = n.child_by_field_name("declaration") or n
        if n.type not in ("lexical_declaration", "variable_declaration"):
            continue
        for d in n.named_children:
            name, value = d.child_by_field_name("name"), d.child_by_field_name("value")
            if d.type == "variable_declarator" and name is not None and name.type == "identifier" and value is not None \
                    and value.type not in FUNC_NODES:
                out[text(name)] = (_tokens(value), set(_names_read(value)))
    return out


def constant_texts(source: str, dialect: str, names: set[str]) -> list[str]:
    out = []
    for n in parse(source, dialect).root_node.named_children:
        n = n.child_by_field_name("declaration") or n if n.type == "export_statement" else n
        for d in n.named_children if n.type in ("lexical_declaration", "variable_declaration") else []:
            if text(d.child_by_field_name("name")) in names:
                out.append(text(d))
    return out


def _names_read(node) -> dict:
    """{name: lines it is read on} in `node`, types left out."""
    out: dict = {}
    stack = [node]
    while stack:
        n = stack.pop()
        if _is_type(n):
            continue
        if n.type in ("identifier", "shorthand_property_identifier"):
            out.setdefault(text(n), set()).add(n.start_point[0] + 1)
        stack.extend(n.children)
    return out


def changed_constants(before: str, after: str, dialect: str) -> set[str]:
    """Module constants in both versions whose value changed, or that read one that did."""
    old, new = _module_constants(before, dialect), _module_constants(after, dialect)
    changed = {k for k in old.keys() & new.keys() if old[k][0] != new[k][0]}
    while True:
        more = {k for k in old.keys() & new.keys() if k not in changed and new[k][1] & changed}
        if not more:
            return changed
        changed |= more


_BLOCKS = ("statement_block", "for_statement", "for_in_statement", "switch_body", "catch_clause", "class_static_block")


def _bound(node) -> list:
    """The names a parameter or the left side of a declaration binds."""
    if node is None:
        return []
    if node.type in ("identifier", "shorthand_property_identifier_pattern"):
        return [text(node)]
    if node.type in ("required_parameter", "optional_parameter"):
        return _bound(node.child_by_field_name("pattern"))
    if node.type in ("assignment_pattern", "object_assignment_pattern"):
        return _bound(node.child_by_field_name("left"))
    if node.type == "pair_pattern":
        return _bound(node.child_by_field_name("value"))
    return [x for n in node.named_children for x in _bound(n)] if node.type in ("object_pattern", "array_pattern", "rest_pattern", "formal_parameters") else []


def _shadowed(root, names: set[str]) -> dict:
    """{name: [(start, end) in bytes]}: where a local declaration of the same name hides the module's. A `var` does not hide it
    from the function's own default values, nor a parameter from a computed name (`[K](K) {}`): both are read outside."""
    out: dict = {}

    def scope(node, kinds) -> object:
        while node.parent is not None and node.type not in kinds:
            node = node.parent
        return node

    def add(found, where, part=None) -> None:
        for name in found:
            if name in names and where.parent is not None:
                out.setdefault(name, []).append(((part and where.child_by_field_name(part) or where).start_byte, where.end_byte))
    stack = [root]
    while stack:
        n = stack.pop()
        stack.extend(n.named_children)
        if n.type in FUNC_NODES or n.type == "method_definition":
            add(_bound(n.child_by_field_name("parameters")) + _bound(n.child_by_field_name("parameter")), n, "parameters")
        if n.type in ("function_expression", "generator_function", "class") and n.child_by_field_name("name") is not None:
            add([text(n.child_by_field_name("name"))], n)
        elif n.type in ("function_declaration", "generator_function_declaration", "class_declaration", "abstract_class_declaration", "enum_declaration"):
            add([text(n.child_by_field_name("name"))], scope(n.parent, _BLOCKS))
        elif n.type == "variable_declarator" and n.parent is not None:
            var = n.parent.type == "variable_declaration"
            add(_bound(n.child_by_field_name("name")), scope(n.parent, (*FUNC_NODES, "method_definition", "class_static_block") if var else _BLOCKS), "body" if var else None)
        elif n.type == "for_in_statement" and n.child_by_field_name("kind") is not None:
            var = text(n.child_by_field_name("kind")) == "var"
            add(_bound(n.child_by_field_name("left")), scope(n, (*FUNC_NODES, "method_definition", "class_static_block")) if var else n, "body" if var else None)
        elif n.type == "catch_clause":
            add(_bound(n.child_by_field_name("parameter")), n)
    return out


def _lines_reading(source: str, dialect: str, sym: Symbol, names: set[str]) -> set[int]:
    """The lines of `sym` that read one of these module constants, not a parameter or a local of the same name."""
    if not names:
        return set()
    root = parse(source, dialect).root_node
    hidden, out, stack = _shadowed(root, names), set(), [root]
    while stack:
        n = stack.pop()
        if n.end_point[0] + 1 < sym.line_start or n.start_point[0] + 1 > sym.line_end or _is_type(n):
            continue
        if n.type in ("identifier", "shorthand_property_identifier") and sym.line_start <= n.start_point[0] + 1 <= sym.line_end and text(n) in names \
                and not any(a <= n.start_byte < b for a, b in hidden.get(text(n), ())):
            out.add(n.start_point[0] + 1)
        stack.extend(n.children)
    return out


def changed_targets(rel: str, before: str | None, after: str | None, dialect: str) -> list:
    from runner.diff import Target
    if before is None or after is None:
        return []
    old_syms = {s.qualname: s for s in extract(before, dialect)[0]}
    new_syms = {s.qualname: s for s in extract(after, dialect)[0]}
    out = []
    consts = changed_constants(before, after, dialect)
    scopes: list = []
    for q, a in new_syms.items():
        b = old_syms.get(q)
        if b is None or not targetable(q, a.kind, new_syms) or b.kind != a.kind:
            continue
        o_lines, n_lines = [], []
        if b.body_hash != a.body_hash and not same_code(before, after, b, a, dialect):
            o_lines, n_lines = changed_lines(b, a, before, after, dialect)
        own = bool(o_lines or n_lines)
        # a function that reads a changed module constant: judged on the lines that read it
        o_read, n_read = _lines_reading(before, dialect, b, consts), _lines_reading(after, dialect, a, consts)
        o_lines, n_lines = sorted({*o_lines, *o_read}), sorted({*n_lines, *n_read})
        if not o_lines and not n_lines:
            continue
        out.append(Target(rel, q, a.kind, b.params, sha(a.node_text + ("|constants|" + repr(sorted(
            (k, _module_constants(after, dialect)[k][0]) for k in consts)) if o_read or n_read else "")), old_gate=[[ln, ln] for ln in o_lines],
                          new_gate=[[ln, ln] for ln in n_lines], source=b.node_text, source_start=b.line_start,
                          new_source=a.node_text, new_source_start=a.line_start,
                          tables=_table_entries(before, after, dialect, scopes, b, a, consts if o_read or n_read else (), own)))
    return sorted(out, key=lambda t: t.qualname)


def _table_entries(before: str, after: str, dialect: str, scopes: list, b: Symbol, a: Symbol, consts, own: bool) -> list[dict]:
    """The entries the edit changed in the tables this function reads (lang.ts_tables); none when they cannot be read.
    scopes: filled once per file."""
    try:
        from lang import ts_tables
        if not scopes:
            scopes += [ts_tables.Scope(before, dialect), ts_tables.Scope(after, dialect)]
        return ts_tables.of_constants(*scopes, {c: {c} for c in consts}, ((scopes[0], b), (scopes[1], a))) \
            + (ts_tables.of_function(*scopes, b, a) if own else [])
    except Exception:  # noqa: BLE001 - fail open: the function is checked without them
        return []


# ---------------------------------------------------------------- guard chains (the runner/feedback shape)

def _innermost(root, line: int):
    """The deepest named node that starts on `line`."""
    found = None

    def walk(n):
        nonlocal found
        if n.start_point[0] + 1 > line or n.end_point[0] + 1 < line:
            return
        if n.start_point[0] + 1 == line and n.is_named:
            found = n
            for c in n.named_children:
                if c.start_point[0] + 1 == line:
                    walk(c)
                    return
            return
        for c in n.named_children:
            walk(c)
    walk(root)
    return found


def _cond(n) -> str:
    c = n.child_by_field_name("condition")
    s = text(c)
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]
    return s


def chain_for(source: str, line: int, dialect: str, executed: set | None = None) -> list[str]:
    tree = parse(source, dialect)
    node = _innermost(tree.root_node, line)
    steps = []
    prev = node
    n = node.parent if node is not None else None
    while n is not None and n.type not in FUNC_NODES + ("method_definition", "function_declaration",
                                                       "generator_function_declaration", "program"):
        ln = n.start_point[0] + 1
        if n.type == "if_statement":
            alt = n.child_by_field_name("alternative")
            if alt is not None and prev is not None and alt.start_byte <= prev.start_byte < alt.end_byte:
                steps.append(f"`{_cond(n)}` on line {ln} is false")
            else:
                steps.append(f"`{_cond(n)}` on line {ln} is true")
        elif n.type in ("while_statement", "do_statement"):
            steps.append(f"the loop condition `{_cond(n)}` on line {ln} holds at least once")
        elif n.type in ("for_in_statement", "for_statement"):
            steps.append(f"the loop on line {ln} runs at least once")
        elif n.type == "catch_clause":
            steps.append(f"the `try` before line {ln} throws")
        elif n.type == "switch_case":
            steps.append(f"the switch value matches `{text(n.child_by_field_name('value'))}` on line {ln}")
        elif n.type == "switch_default":
            steps.append(f"no case of the switch matches before line {ln}")
        elif n.type == "ternary_expression":
            steps.append(f"`{_cond(n)}` on line {ln} decides the branch")
        elif n.type == "binary_expression":
            op = text(n.child_by_field_name("operator"))
            right = n.child_by_field_name("right")
            if op in ("&&", "||", "??") and prev is not None and right is not None and right.start_byte <= prev.start_byte:
                left = text(n.child_by_field_name("left"))
                steps.append({"&&": f"`{left}` on line {ln} is truthy", "||": f"`{left}` on line {ln} is falsy",
                              "??": f"`{left}` on line {ln} is null or undefined"}[op])
        prev = n
        n = n.parent
    steps.reverse()
    return steps


def guard_chain(source: str, start: int, missed: list, executed=None, dialect: str = "typescript") -> list[dict]:
    """runner.feedback shape: one item per unreached range, {"range", "conditions", "text"}. `source` is the function's
    text and `start` its first line in the file; ranges and executed lines are file lines."""
    offset = start - 1
    out = []
    for rng in missed:
        first = rng[0]
        conds = chain_for(source, first - offset, dialect)
        conds = [re.sub(r"on line (\d+)", lambda m: f"on line {int(m.group(1)) + offset}", c) for c in conds]
        txt = (f"line {first} only runs when " + " and ".join(conds) + ".") if conds else \
            f"line {first} runs whenever the function runs past the lines before it."
        out.append({"range": list(rng), "conditions": conds, "text": txt})
    return out


# ---------------------------------------------------------------- planted bugs (tree-sitter, D-plan step 6)

_SWAP = {"===": "!==", "!==": "===", "==": "!=", "!=": "==", "<": "<=", "<=": "<", ">": ">=", ">=": ">",
         "&&": "||", "||": "&&", "??": "||", "+": "-", "-": "+", "*": "/", "/": "*", "%": "*"}


def mutants(source: str, lines: list[int], k: int, dialect: str = "typescript") -> list[dict]:
    """One change each on the given file lines, line numbers kept: binary operators swapped, `!` removed, booleans
    flipped, integers +1, a non-empty string literal emptied. Round-robin over lines, at most k."""
    tree = parse(source, dialect)
    data = source.encode()
    wanted = set(lines)
    per_line: dict[int, list[tuple[int, int, str, str]]] = {}

    def add(n, new: str):
        ln = n.start_point[0] + 1
        if ln in wanted and n.start_point[0] == n.end_point[0]:
            per_line.setdefault(ln, []).append((n.start_byte, n.end_byte, text(n), new))

    def walk(n):
        if n.type in ("binary_expression", "augmented_assignment_expression"):
            op = n.child_by_field_name("operator")
            if op is not None and text(op) in _SWAP:
                add(op, _SWAP[text(op)])
        elif n.type == "unary_expression":
            op = n.child_by_field_name("operator")
            if op is not None and text(op) == "!":
                add(op, "")
        elif n.type in ("true", "false"):
            add(n, "false" if n.type == "true" else "true")
        elif n.type == "number" and text(n).isdigit():
            add(n, str(int(text(n)) + 1))
        elif n.type == "string" and len(text(n)) > 2:
            add(n, text(n)[0] * 2)
        for c in n.children:
            walk(c)
    walk(tree.root_node)
    groups = [sorted(v) for _, v in sorted(per_line.items())]
    out = []
    while len(out) < k and any(groups):
        for g in groups:
            if g and len(out) < k:
                s, e, old, new = g.pop(0)
                src = (data[:s] + new.encode() + data[e:]).decode("utf8", "replace")
                line = source.encode()[:s].count(b"\n") + 1
                out.append({"line": line, "col": s - (data.rfind(b"\n", 0, s) + 1) + 1, "from": old, "to": new,
                            "source": src})
    return out


class TypeScriptAdapter:
    def __init__(self, name: str = "typescript", extensions=(".ts", ".mts", ".cts"), dialect: str = "typescript"):
        self.name = name
        self.extensions = tuple(extensions)
        self.dialect = dialect

    def symbols(self, source):
        return extract(source, self.dialect)

    def has_errors(self, source):
        return has_errors(source, self.dialect)

    def changed_targets(self, rel, before, after):
        return changed_targets(rel, before, after, self.dialect)

    def guard_chain(self, source, start, missed, executed=None):
        return guard_chain(source, start, missed, executed, self.dialect)

    def insert_probes(self, source, lines):
        return None  # V8 precise coverage, no probes (D3 a)

    def mutants(self, source, start, gate, limit, module_source=None):
        lines = sorted({ln for a, b in gate for ln in range(a, b + 1)})
        return mutants(module_source or source, lines, limit, self.dialect)

    def runner(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return RunnerSpec("node-runner", os.path.join(here, "runners", "node", "runner.mjs"), stdlib_only=True,
                          needs_build=False)

    def affected_tests(self, root, rel):
        return None  # picked by imports instead: runner/node_tests.py (node:test, vitest, jest)


def adapters() -> list[TypeScriptAdapter]:
    return [TypeScriptAdapter(),
            TypeScriptAdapter("tsx", (".tsx",), "tsx"),
            TypeScriptAdapter("javascript", (".js", ".mjs", ".cjs", ".jsx"), "javascript")]
