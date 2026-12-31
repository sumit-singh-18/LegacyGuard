"""What a TS/JS file defines, imports and runs while it loads, read from its text: for runner/js_load.py, which asks whether the version
before the change had what the new one lacks. Only what is certain counts: code in a function is not said to run."""
from __future__ import annotations

import os
from pathlib import Path

from lang.typescript import dialect_for, parse, text

MAX_FILES = 2_000  # (guess) files followed from one file
FUNCTIONS = {"function_declaration", "function_expression", "generator_function", "generator_function_declaration", "arrow_function", "method_definition"}
NAMED = {"function_declaration", "generator_function_declaration", "class_declaration", "abstract_class_declaration", "enum_declaration", "internal_module", "module"}
GLOBALS = ("globalThis", "window", "self", "global", "this")
TYPES = {"type_annotation", "type_alias_declaration", "interface_declaration", "type_arguments", "type_parameters"}  # `typeof x` in one is no use of x
BRANCHES = {"if_statement": ("condition",), "ternary_expression": ("condition",), "switch_statement": ("value",), "while_statement": ("condition",),
            "for_in_statement": ("right",), "for_statement": ("initializer", "condition")}  # the parts that run in any case


class Source:
    def __init__(self, root: str, rel: str):
        self.rel = rel
        try:
            self.text = (Path(root) / rel).read_text()
        except (OSError, ValueError):
            self.text = ""
        self.there = bool(self.text)
        self._values: set[str] | None = None
        self.names: set[str] = set()       # bound at the top of the file, by an import (also of a type) or a definition
        self.type_only: set[str] = set()   # those of them that `import type` brings: no value when the code runs
        self.globals: set[str] = set()     # set for every file: globalThis.x = ...
        self.imports: list[tuple[str, object]] = []  # (specifier, statement) loaded with the file, whatever it does
        self.top = parse(self.text, dialect_for(rel)).root_node if self.text else None
        for node in self.top.named_children if self.top else ():
            self._statement(node)

    def _statement(self, node) -> None:
        if node.type == "ambient_declaration":  # `declare const x`: says that x is defined elsewhere
            return
        source = node.child_by_field_name("source") if node.type in ("import_statement", "export_statement") else None
        types = any(c.type == "type" for c in node.children[:2])
        if source is not None and not types and not self._elided(node):
            self.imports.append((text(source)[1:-1], node))
        if node.type == "import_statement":
            for c in node.named_children:
                if c.type in ("import_clause", "import_require_clause"):
                    found = _imported(c)
                    self.names |= found
                    if types:
                        self.type_only |= found
            return
        inner = node.child_by_field_name("declaration") if node.type == "export_statement" else node
        inner = node if inner is None else inner
        for c in (inner, *(inner.named_children if inner.type == "expression_statement" else ())):
            if c.type in NAMED and c.child_by_field_name("name") is not None:
                self.names.add(text(c.child_by_field_name("name")))
        if inner.type == "lexical_declaration":
            for d in inner.named_children:
                self.names |= _pattern(d.child_by_field_name("name")) if d.type == "variable_declarator" else set()
        self._runs(inner, node, True)

    def _elided(self, node) -> bool:
        """TypeScript drops an import whose names are used as types only."""
        clause = next((c for c in node.named_children if c.type == "import_clause"), None)
        if clause is None or not self.rel.endswith((".ts", ".mts", ".cts", ".tsx")):
            return False
        if self._values is None:
            self._values, stack = set(), [n for n in self.top.named_children if n.type != "import_statement"]
            while stack:
                n = stack.pop()
                if n.type in TYPES:
                    continue
                if n.type in ("identifier", "shorthand_property_identifier"):
                    self._values.add(text(n))
                stack += n.named_children
        return not _imported(clause) & self._values

    def _runs(self, node, statement, top: bool) -> None:
        """Through the code that runs with the file. top: not inside a function that is called where it stands."""
        stack = [(node, top)]
        while stack:
            n, top = stack.pop()
            if n.type == "ambient_declaration":
                continue
            if n.type in FUNCTIONS:
                called = n.parent
                while called is not None and called.type == "parenthesized_expression":
                    called = called.parent
                if called is None or called.type not in ("call_expression", "member_expression"):
                    continue
                if n.type not in ("function_expression", "arrow_function") or not _is_callee(n, called):
                    continue
                top = False
            elif n.type == "variable_declaration" and top:  # var: of the whole file, also from inside a block
                for d in n.named_children:
                    self.names |= _pattern(d.child_by_field_name("name")) if d.type == "variable_declarator" else set()
            elif n.type in ("assignment_expression", "augmented_assignment_expression"):  # x = ..., x ??= ...
                left = n.child_by_field_name("left")
                if left.type == "identifier" and top:
                    self.names.add(text(left))
                elif left.type == "member_expression" and _object(left) in GLOBALS:
                    self.globals.add(text(left.child_by_field_name("property")))
            elif n.type == "call_expression":
                args = n.child_by_field_name("arguments")
                first = args.named_children[0] if args is not None and args.named_children else None
                called = text(n.child_by_field_name("function"))
                if called == "require" and first is not None and first.type == "string" and _always(n, statement):
                    self.imports.append((text(first)[1:-1], statement))
                elif called == "Object.defineProperty" and len(args.named_children) > 1 and text(first) in GLOBALS and args.named_children[1].type == "string":
                    self.globals.add(text(args.named_children[1])[1:-1])
            stack += [(c, top) for c in n.named_children]

    def always_runs(self, line: int, column: int) -> str:
        """The text of the top-level statement at this place (both from 1), when what stands there runs whenever the file loads; else ""."""
        lines = self.text.split("\n")
        if self.top is None or not 0 < line <= len(lines):
            return ""
        at = (line - 1, len(lines[line - 1][: column - 1].encode()))
        node = self.top.descendant_for_point_range(at, at)
        while node is not None and node.parent is not None and node.parent.type != "program":
            node = node.parent
        inner = self.top.descendant_for_point_range(at, at)
        return text(node) if node is not None and node.type != "program" and _always(inner, node) else ""

    def statements(self) -> set[str]:
        return {text(n) for n in self.top.named_children} if self.top else set()


def _always(node, statement) -> bool:
    while node is not None and node != statement:
        above = node.parent
        if above is None or node.type in FUNCTIONS:
            return False
        if above.type in BRANCHES and all(above.child_by_field_name(f) != node for f in BRANCHES[above.type]):
            return False
        if above.type == "binary_expression" and text(above.child_by_field_name("operator")) in ("&&", "||", "??") and above.child_by_field_name("right") == node:
            return False
        if above.type in ("public_field_definition", "field_definition") and not any(c.type == "static" for c in above.children):
            return False
        node = above
    return node is not None and node.type not in FUNCTIONS


def _is_callee(fn, called) -> bool:
    inner = called.child_by_field_name("function" if called.type == "call_expression" else "object")
    while inner is not None and inner.type == "parenthesized_expression" and inner.named_children:
        inner = inner.named_children[0]
    return inner == fn


def _object(member) -> str:
    """`window` in window.x, (window as any).x and (<any>window).x."""
    n = member.child_by_field_name("object")
    while n is not None and n.type in ("parenthesized_expression", "as_expression", "type_assertion", "non_null_expression") and n.named_children:
        n = n.named_children[-1 if n.type == "type_assertion" else 0]
    return text(n)


def _imported(clause) -> set[str]:
    out, stack = set(), [clause]
    while stack:
        n = stack.pop()
        if n.type == "import_specifier":
            out.add(text(n.child_by_field_name("alias") or n.child_by_field_name("name")))
        elif n.type == "identifier":
            out.add(text(n))
        else:
            stack += n.named_children
    return out


def _pattern(node) -> set[str]:
    """The names that a declaration's left side binds: x, { a, b: c = 1 }, [d]."""
    if node is None:
        return set()
    if node.type in ("identifier", "shorthand_property_identifier_pattern"):
        return {text(node)}
    if node.type in ("assignment_pattern", "object_assignment_pattern"):
        return _pattern(node.child_by_field_name("left"))
    if node.type == "pair_pattern":
        return _pattern(node.child_by_field_name("value"))
    return {x for c in node.named_children for x in _pattern(c)} if node.type in ("object_pattern", "array_pattern", "rest_pattern") else set()


def loaded(root: str, rel: str) -> dict[str, Source]:
    """The project's files that load with this one, itself included: through imports that run in any case. Packages are not followed."""
    from runner import ts_inputs
    ts_inputs.load_aliases(root)
    out: dict[str, Source] = {}
    todo = [rel]
    while todo and len(out) < MAX_FILES:
        f = todo.pop()
        if f in out:
            continue
        out[f] = Source(root, f)
        todo += [x for spec, _ in out[f].imports if (x := target(root, f, spec)) and "node_modules" not in x.split("/")]
    return out


def target(root: str, rel: str, spec: str) -> str | None:
    """The project's file that an import names, or None."""
    from runner import ts_inputs
    if spec.startswith("."):
        exact = os.path.normpath(os.path.join(os.path.dirname(rel), spec))
        if not exact.startswith("..") and (Path(root) / exact).is_file():
            return exact
    return ts_inputs.resolve_relative(root, rel, spec)
