"""Which changed lines of a TS/JS file really ran, for the ordinary Node check (runner/node_diff.py).

V8's block coverage has no counter after a call that throws (nor in the body of a generator nobody advances), and none for some
parts of an expression that may be left out: the arguments of `x?.f(...)`, the right side of `a ??= ...`, a default value. The
lines there count as run. So before those counts decide a pass, the same inputs run once more on a text in which each changed
line says that it runs. `mark` makes that text, with the anchors of runner/js_live.py where the line begins a statement. Inside
a statement of several lines the report goes where the evaluation gets to the line, else to the end of the smallest expression
around it. Nothing is moved: no wrapper around the body, every line keeps its number.

A line stands for the first code on it, after closing brackets and those that open a pattern; for `name = value` in a parameter list or a pattern that is the
value, so with the argument given the line did not run, though the name got a value.

What a report may not change: the name an anonymous function gets from where it stands, `this` of a method call, what `delete`
and `typeof` are applied to, an optional chain that ends early. Where such a place leaves no exact spot, the line is "loose":
reported when its statement starts, or not at all, and counted only for a call that returned."""
from __future__ import annotations

import re
import time

from lang import typescript as T
from runner import js_live

MARK_S = 3.0  # one file: the time goes up with the square of the lines in one expression
BLOCKS = ("statement_block", "switch_case", "switch_default")
SIMPLE = ("expression_statement", "lexical_declaration", "variable_declaration")
VALUES = {"variable_declarator": "value", "assignment_expression": "right", "augmented_assignment_expression": "right",
          "binary_expression": "right", "pair": "value", "subscript_expression": "index", "for_in_statement": "right",
          "for_statement": "condition", "arrow_function": "body", "assignment_pattern": "right", "object_assignment_pattern": "right",
          "required_parameter": "value", "optional_parameter": "value", "field_definition": "value", "public_field_definition": "value",
          "switch_case": "value"}
DEFAULTS = ("assignment_pattern", "object_assignment_pattern", "required_parameter", "optional_parameter")
HOLDERS = ("arguments", "array", "parenthesized_expression", "sequence_expression", "return_statement", "throw_statement",
           "await_expression", "template_substitution", "spread_element")
NAMING = ("variable_declarator", "assignment_expression", "pair", "field_definition", "public_field_definition")  # always evaluated
COMMENTS = ("comment", "html_comment")
CLOSING = (",", ";", "}", ")", "]")
NAMED_VALUE = ("pair", "variable_declarator", "field_definition", "public_field_definition")
WRAPPERS = ("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression")
TAIL = """
;function {lg}r$(k) {{ var ran = globalThis[Symbol.for("legacyguard.ran")]; if (ran) ran.add(k); }}
function {lg}v$(k, v) {{ {lg}r$(k); return v; }}
globalThis[Symbol.for("legacyguard.marked")] = true;
"""


def _same(a, b) -> bool:
    return a is not None and b is not None and a.id == b.id


def _first(node):
    return next((c for c in node.named_children if c.type != "comment"), None)


def _bare(node):
    """`node` without parentheses and what only the type checker reads."""
    while node.type in WRAPPERS and _first(node) is not None:
        node = _first(node)
    return node


def _anonymous(node) -> bool:
    """A function or class that would lose the name it takes from its place, or whose own first line this is."""
    node = _bare(node)
    return node.type in js_live.FUNCS or node.type in T.CLASS_NODES


def _reference(n) -> bool:
    """`n` stands for a place and not for its value: `x.m` in `(x.m)()`, `delete (x.m)`, `typeof (x)`, `(x.m) = 1`."""
    if _bare(n).type not in ("identifier", "member_expression", "subscript_expression"):
        return False
    while n.parent.type in WRAPPERS:
        n = n.parent
    p = n.parent
    if p.type == "unary_expression":
        return T.text(p.child_by_field_name("operator")) in ("delete", "typeof")
    return p.type == "update_expression" or p.type == "call_expression" and _same(n, p.child_by_field_name("function")) \
        or p.type in ("assignment_expression", "augmented_assignment_expression", "for_in_statement") and _same(n, p.child_by_field_name("left"))


def _is_value(n) -> bool:
    """`n` can be written as `(report, n)` where it stands, apart from the name it may take from there."""
    p = n.parent
    if not n.is_named or n.type in ("comment", "spread_element", "empty_statement") or n.type.endswith(("declaration", "statement")):
        return False
    if p.type in HOLDERS:
        return not (p.type == "parenthesized_expression" and _reference(n))
    if p.type == "for_statement" and _same(n, p.child_by_field_name("increment")):
        return True
    return p.type in VALUES and n.type != "statement_block" and _same(n, p.child_by_field_name(VALUES[p.type])) \
        or p.type == "ternary_expression" and not _same(n, p.child_by_field_name("condition"))


def _is_slot(n) -> bool:
    return _is_value(n) and not _anonymous(n)


def _named_by_target(n) -> str | None:
    """The variable an anonymous function takes its name from as a default value or in `a ??= ...`, parts that may be left out."""
    p = n.parent
    if p.type not in DEFAULTS and not (p.type == "augmented_assignment_expression" and T.text(p.child_by_field_name("operator")) in ("??=", "||=", "&&=")):
        return None
    left = p.child_by_field_name("left") or p.child_by_field_name("pattern")
    return T.text(left) if left is not None and left.type in ("identifier", "shorthand_property_identifier_pattern") else None


def _wrap(n, how: str = "wrap") -> tuple | None:
    """(how, node, name to keep) for a value, or None."""
    if not _is_value(n):
        return None
    if not _anonymous(n):
        return (how, n)
    name = _named_by_target(n)
    return (how, n, name) if name else None


def _ends_early(node) -> bool:
    """`node`, the object of a member access or what is called, is part of an optional chain: `a?.b` in `a?.b.c`."""
    while node is not None and node.type in ("member_expression", "call_expression", "subscript_expression", "non_null_expression"):
        if any(c.type in ("optional_chain", "?.") for c in node.children):
            return True
        node = node.child_by_field_name("object") or node.child_by_field_name("function") or _first(node)
    return False


def _constructed(node) -> bool:
    """`node` is what `new` is applied to: `a.b` in `new a.b()`."""
    while node.parent.type in ("member_expression", "subscript_expression", "non_null_expression"):
        node = node.parent
    return node.parent.type == "new_expression" and _same(node, node.parent.child_by_field_name("constructor"))


def _next(token):
    """The first token behind `token` when it is on the same line."""
    n = token
    while n is not None and n.next_sibling is None:
        n = n.parent
    n = n.next_sibling if n is not None else None
    if n is None or n.start_point[0] != token.end_point[0]:
        return None
    while n.children:
        n = n.children[0]
    return n if n.end_byte > n.start_byte else None


def _inside(token, fn, ln: int) -> tuple | None:
    """The spot of a line that begins inside a statement: ("wrap", node), ("name", node) = an object's shorthand property,
    ("key", member access) = with the property's name, ("args", arguments) = with the first argument, ("before", statement)."""
    n = token
    while n.id != fn.id and n.start_byte == token.start_byte:
        p = n.parent
        if n.type == "shorthand_property_identifier":
            return ("name", n)
        if _is_slot(n):
            return ("wrap", n)
        if p.type in BLOCKS and n.is_named and n.type != "comment":
            return ("before", n)
        if n.type == "{" and p.type == "statement_block":
            return ("into", p)
        if p.type in DEFAULTS:
            value = p.child_by_field_name(VALUES[p.type])
            if value is not None and value.start_point[0] + 1 == ln:
                return _wrap(value)
        if n.type == "pair_pattern" and n.child_by_field_name("value").type == "assignment_pattern":
            value = n.child_by_field_name("value").child_by_field_name("right")
            return _wrap(value) if value.start_point[0] + 1 == ln else None
        if n.type in ("lexical_declaration", "variable_declaration") and p.type == "for_statement":
            n = _first(n)
            p = n.parent
        inner = _first(n) if n.type == "spread_element" else n.child_by_field_name("value") if n.type in NAMED_VALUE else None
        if inner is not None:
            return ("wrap", inner) if _is_slot(inner) else None
        if n.type in (".", "optional_chain", "?.") and p.type == "member_expression":
            obj, prop = p.child_by_field_name("object"), p.child_by_field_name("property")
            if obj.type == "import":
                return None
            if prop.type == "property_identifier":
                return ("key", p)
            return ("never", n) if _ends_early(p) or _constructed(p) else ("got", obj)
        if n.type in ("optional_chain", "?.", "[") and p.type == "subscript_expression":
            return ("wrap", p.child_by_field_name("index"))
        if n.type in ("optional_chain", "?.", "(") and p.type in ("call_expression", "arguments"):
            args = p if p.type == "arguments" else p.child_by_field_name("arguments")
            return ("args", args) if (args.parent.child_by_field_name("function") or args).type != "import" else None
        if not n.is_named and p.type in ("binary_expression", "assignment_expression", "augmented_assignment_expression", "variable_declarator"):
            right = p.child_by_field_name(VALUES[p.type])
            return _wrap(right) if right is not None and right.start_byte >= n.end_byte else None
        if n.type in ("?", ":") and p.type == "ternary_expression":
            side = p.child_by_field_name("consequence" if n.type == "?" else "alternative")
            return ("wrap", side) if _is_slot(side) else None
        if n.type == "while" and p.type == "do_statement":
            return ("wrap", _first(p.child_by_field_name("condition")))
        n = p
    return None


def _finished(token, fn) -> tuple | None:
    """The end of the smallest value around `token`, ("got", expression), or of the simple statement, ("done", statement).
    Everything in an expression that may be left out is such a value: the way up never leaves one without a report."""
    n = token
    while n.id != fn.id:
        p = n.parent
        if n.type in SIMPLE:
            return None if p.type in ("for_statement", "for_in_statement") else ("done", n)
        if _is_value(n) and not (p.type in NAMING and _anonymous(n)):
            return _wrap(n, "got") or ("got", n)
        if p.type == "call_expression" and n.type == "arguments" and _ends_early(p):
            return ("args", n)
        if n.type.endswith("statement"):
            return None
        n = p
    return None


def _closes(token) -> bool:
    """A bracket or separator that ends something, or the `!` of `x!`: no code of its own."""
    return token.type in CLOSING or token.type == "!" and token.parent.type == "non_null_expression"


def _spot(data: bytes, root, ln: int) -> tuple | None:
    """(spot, exact, function) of a line, or None when V8's counts say it right: the line a function starts on (its entries are
    counted), and code outside every function."""
    lines = data.split(b"\n")
    if not 1 <= ln <= len(lines) or not lines[ln - 1].strip():
        return None
    line = lines[ln - 1]
    col = len(line) - len(line.lstrip())
    token = root.descendant_for_point_range((ln - 1, col), (ln - 1, col))
    while token.type in COMMENTS or _closes(token) or token.type in ("{", "[") and token.parent.type in ("object_pattern", "array_pattern"):
        behind = _next(token)
        if behind is None:
            break
        token = behind
    if token.type in COMMENTS:
        return None
    if _closes(token):  # brackets alone
        token = root.descendant_for_point_range((ln - 1, col), (ln - 1, col))
    fn = token
    while fn is not None and not (fn.type in js_live.FUNCS and fn.is_named):
        fn = fn.parent
    if fn is None or fn.start_point[0] + 1 == ln or fn.child_by_field_name("body") is None:
        return None
    body = fn.child_by_field_name("body")
    if token.start_byte < body.start_byte:  # a further line of the head: a default value, or it counts once the body is entered
        return _inside(token, fn, ln) or _finished(token, fn) or ("start",), True, fn
    how = js_live._anchor(data, fn, ln)
    if _same(token.parent, body) and not token.is_named or how[0] == "start" and body.type == "statement_block":
        return ("start",), True, fn
    if token.type == "else" and how[0] == "wrap":  # "} else if (" with the condition on the next line
        return how, True, fn
    if how[0] in ("before", "wrap", "wrap_statement") and how[1].start_point[0] + 1 == ln and not (how[0] == "wrap" and _anonymous(how[1])):
        return how, True, fn
    if token.type == "case":  # falling into a clause from the one before does not evaluate its value
        return ("wrap", token.parent.child_by_field_name("value")), True, fn
    if how[0] == "into" or how[0] == "after" and token.start_byte >= how[1] - 1 or token.type == "default":
        clause = how[1].start_point[0] + 1 if how[0] == "into" else data[:how[1]].count(b"\n") + 1
        if clause == ln:
            return how, True, fn
    found = _inside(token, fn, ln) or _finished(token, fn)
    if found:
        return found, found[0] != "never", fn
    if how[0] == "wrap" and _anonymous(how[1]):
        return None
    return how, not re.search(rb"[\w$\"'`]", line), fn  # brackets alone are no code


def mark(source: str, dialect: str, lines: list[int]) -> tuple | None:
    """(text, lines that report, those of them that are loose), or None when the file cannot be written so
    (or not in MARK_S). A loose line may be one that never reports."""
    data = source.encode()
    root = T.parse(data, dialect).root_node
    if root.has_error:
        return None
    lg = js_live._prefix(source)
    edits, marked, loose = [], set(), set()

    def around(node, opening: str, closing: str) -> None:
        # At one byte the outer of two nodes opens first and closes last.
        edits.append((node.start_byte, 6 - node.end_byte * 1e-9, opening))
        edits.append((node.end_byte, -6 - node.start_byte * 1e-9, closing))
    end = time.monotonic() + MARK_S
    for ln in sorted(set(lines)):
        if time.monotonic() > end:
            return None
        at = _spot(data, root, ln)
        if at is None:
            continue
        how, exact, fn = at
        marked.add(ln)
        if not exact:
            loose.add(ln)
        ran = f"{lg}r$({ln})"
        body = fn.child_by_field_name("body")
        if how[0] == "start" and body.type == "statement_block":
            begin = js_live._prologue_end(body)
            edits.append((begin, 1, f"{';' if begin > body.start_byte + 1 else ''} {ran}; "))
        elif how[0] == "start":
            around(body, f"({ran}, ", ")")
        elif how[0] in ("wrap", "got"):
            opening, closing = (f"({ran}, ", ")") if how[0] == "wrap" else (f"{lg}v$({ln}, ", ")")
            if len(how) > 2:  # `{["a"]: () => 1}["a"]` is named as in `a = () => 1`
                opening, closing = f'{opening}{{["{how[2]}"]: ', f'}}["{how[2]}"]{closing}'
            elif how[0] == "got" and how[1].type == "sequence_expression":
                opening, closing = f"{opening}(", f"{closing})"
            around(how[1], opening, closing)
        elif how[0] == "name":
            around(how[1], f'["{T.text(how[1])}"]: ({ran}, ', ")")
        elif how[0] == "key":
            dot = next(c for c in how[1].children if c.type in (".", "optional_chain", "?."))
            name = how[1].child_by_field_name("property")
            edits.append((dot.start_byte, 7, "[", 1) if dot.type == "." else (dot.end_byte, 7, "["))
            edits.append((name.start_byte, 8, f'({ran}, "{T.text(name)}")]', name.end_byte - name.start_byte))
        elif how[0] == "args":
            edits.append((how[1].start_byte + 1, 2, f"...({ran}, []){', ' if _first(how[1]) is not None else ''}"))
        elif how[0] == "never":
            pass
        elif how[0] == "done" and how[1].parent.type in BLOCKS:
            edits.append((how[1].end_byte, 0, f"; {ran};"))
        elif how[0] == "done":
            edits += [(how[1].start_byte, 4, "{ "), (how[1].end_byte, -4, f"; {ran}; }}")]
        else:
            edits += js_live._probe_edits(how, ran, 0)
    text = js_live._edited(data, edits)
    if T.has_errors(text, dialect):
        return None
    return text + TAIL.format(lg=lg), marked, loose
