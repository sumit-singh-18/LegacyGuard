"""Which changed lines of a TS/JS file really ran, for the ordinary Node check (runner/node_diff.py).

V8's block coverage has no counter after a call that throws (nor in the body of a generator nobody advances), and none for some
parts of an expression that may be left out: the arguments of `x?.f(...)`, the right side of `a ??= ...`, a default value. The
lines there count as run. So before those counts decide a pass, the same inputs run once more on a text in which each changed
line says that it runs. `mark` makes that text, with the anchors of runner/js_live.py where the line begins a statement. Inside
a statement of several lines the report goes where the evaluation gets to the line, else to the end of the smallest expression
around it. Nothing is moved: no wrapper around the body, every line keeps its number.
Live replay (js_live.instrument) puts its reports at the same places: `spot` finds them, `edits_at` writes them.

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
TARGETS = ("array_pattern", "object_pattern", "pair_pattern", "rest_pattern", "assignment_pattern", "object_assignment_pattern")
HOLDERS = ("arguments", "array", "parenthesized_expression", "sequence_expression", "return_statement", "throw_statement",
           "await_expression", "template_substitution", "spread_element")
NAMING = ("variable_declarator", "assignment_expression", "pair", "field_definition", "public_field_definition")  # always evaluated
COMMENTS = ("comment", "html_comment")
CLOSING = (",", ";", "}", ")", "]")
NAMED_VALUE = ("pair", "variable_declarator", "field_definition", "public_field_definition")
WRAPPERS = ("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression")
OPERANDS = {"member_expression": "object", "subscript_expression": "object", "call_expression": "function", "binary_expression": "left",
            "non_null_expression": ""}
TAIL = """
;function {lg}r$(k) {{ var ran = globalThis[Symbol.for("legacyguard.ran")]; if (ran) ran.add(k); }}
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


def wrapped(n, how: str = "wrap") -> tuple | None:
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
    ("key", member access) = with the property's name, ("args", arguments) = with the first argument, or alone when there is none, ("before", statement)."""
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
                return wrapped(value)
        if n.type == "pair_pattern" and n.child_by_field_name("value").type == "assignment_pattern":
            value = n.child_by_field_name("value").child_by_field_name("right")
            return wrapped(value) if value.start_point[0] + 1 == ln else None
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
                # `E.B` stays as it is where it can: of a const enum the compiler leaves nothing for a computed name to read.
                plain = n.type == "." and obj.type == "identifier" and not _reference(p) and not _constructed(p) and p.parent.type not in TARGETS
                return ("wrap", p) if plain else ("key", p)
            return ("never", n) if _ends_early(p) or _constructed(p) else ("got", obj)
        if n.type in ("optional_chain", "?.", "[") and p.type == "subscript_expression":
            return ("wrap", p.child_by_field_name("index"))
        if n.type in ("optional_chain", "?.", "(") and p.type in ("call_expression", "arguments"):
            args = p if p.type == "arguments" else p.child_by_field_name("arguments")
            return ("args", args) if (args.parent.child_by_field_name("function") or args).type != "import" else None
        if not n.is_named and p.type in ("binary_expression", "assignment_expression", "augmented_assignment_expression", "variable_declarator"):
            right = p.child_by_field_name(VALUES[p.type])
            return wrapped(right) if right is not None and right.start_byte >= n.end_byte else None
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
            return wrapped(n, "got") or ("got", n)
        if p.type == "call_expression" and n.type == "arguments" and _ends_early(p):
            return ("args", n)
        if n.type.endswith("statement"):
            return None
        n = p
    return None


def _closes(token) -> bool:
    """A bracket or separator that ends something, or the `!` of `x!`: no code of its own."""
    return token.type in CLOSING or token.type == "!" and token.parent.type == "non_null_expression"


def first_code(data: bytes, root, ln: int):
    """The first code on a line, or the bracket when brackets are all there is; None for a blank line or a comment."""
    lines = data.split(b"\n")
    if not 1 <= ln <= len(lines):
        return None
    line = lines[ln - 1]
    col = len(line) - len(line.lstrip())
    first = token = root.descendant_for_point_range((ln - 1, col), (ln - 1, col))
    if not line.strip():
        return token if token.type.startswith(("template_string", "string_fragment")) else None  # a blank row of a text
    while token.type in COMMENTS or _closes(token) or token.type in ("{", "[") and token.parent.type in ("object_pattern", "array_pattern"):
        behind = _next(token)
        if behind is None:
            break
        token = behind
    return None if token.type in COMMENTS else first if _closes(token) else token


def _before_bang(n) -> bool:
    """tree-sitter reads `y && x.m!(1)` as `(y && x.m)!(1)`: what looks like the value `x.m` is what the call calls."""
    p = n.parent
    while p.end_byte == n.end_byte and p.parent is not None:
        p = p.parent
    return p.type == "non_null_expression" and _first(p).end_byte == n.end_byte


def _leftmost(n):
    """What the evaluation of `n` begins with, when that is a value of its own: `x` in `x.m[1]`."""
    while n.type in OPERANDS:
        n = n.child_by_field_name(OPERANDS[n.type]) or _first(n)
    return n if n.type in ("identifier", "this", "parenthesized_expression", "array", "string", "number") else None


def _called(args) -> tuple | None:
    """The spot of a call without arguments: the last thing before it. None: only a spread of nothing in it will do, for which
    V8 words its error otherwise when what is called is no function."""
    if any(c.type in ("optional_chain", "?.") for c in args.parent.children):
        return None
    f = args.parent.child_by_field_name("function")
    while f is not None and f.type == "non_null_expression":
        f = _first(f)
    if f is None or f.type == "identifier":
        return ("wrap", f) if f is not None else None
    if f.type == "subscript_expression":
        return ("got", f.child_by_field_name("index"))
    return ("key", f) if f.type == "member_expression" and f.child_by_field_name("property").type == "property_identifier" else None


def spot(data: bytes, root, ln: int) -> tuple | None:
    """(spot, exact, function) of a line, or None when V8's counts say it right: the line a function starts on (its entries are
    counted), and code outside every function."""
    found = _find_spot(data, root, ln)
    if found is None:
        return None
    how, exact, fn = found
    if how[0] == "args" and _first(how[1]) is None:
        how = _called(how[1]) or how
    how = off_the_callee(how)
    return how, exact and how[0] != "never", fn


def off_the_callee(how: tuple) -> tuple:
    """`how`, moved when `(report, x.m)` would stand before a `!` that belongs to `x.m`, and a call of it lose its `this`."""
    if how[0] not in ("wrap", "got") or not _before_bang(how[1]):
        return how
    begin = _leftmost(how[1]) if how[0] == "wrap" else None
    return ("wrap", begin) if begin is not None else ("never",)


def _find_spot(data: bytes, root, ln: int) -> tuple | None:
    token = first_code(data, root, ln)
    if token is None:
        return None
    fn = token
    while fn is not None and not (fn.type in js_live.FUNCS and fn.is_named):
        fn = fn.parent
    if fn is None or fn.start_point[0] + 1 == ln or fn.child_by_field_name("body") is None:
        return None
    body = fn.child_by_field_name("body")
    if token.start_byte < body.start_byte:  # a further line of the head: a default value, or it counts once the body is entered
        return _inside(token, fn, ln) or _finished(token, fn) or ("start",), True, fn
    how = js_live._anchor(data, fn, ln)
    if body.type == "statement_block" and (_same(token.parent, body) and not token.is_named or how[0] == "start"):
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
    return how, not re.search(rb"[\w$\"'`]", data.split(b"\n")[ln - 1]), fn  # brackets alone are no code


def _key(name: str) -> str:
    """A property's name in an object literal. Not computed: compiled for ES5 the functions after a computed name lose theirs."""
    return f'"{name}"' if name != "__proto__" else '["__proto__"]'


def edits_at(how: tuple, ran: str) -> list[tuple]:
    """The edits (js_live._edited) that put a report, the call `ran`, at a spot, all but ("start",). The project's compiler may compile them (live replay): they mean the
    same for ES5, where a spread of anything but a real array does not."""
    def around(node, opening: str, closing: str) -> list[tuple]:
        # At one byte the outer of two nodes opens first and closes last.
        return [(node.start_byte, 6 - node.end_byte * 1e-9, opening), (node.end_byte, js_live.CLOSE - node.start_byte, closing)]

    def statement(node, opening: str, closing: str) -> list[tuple]:
        return [(node.start_byte, 4, opening), (node.end_byte, js_live.CLOSE - node.start_byte + 0.25, closing)]
    kind = how[0]
    if kind in ("wrap", "got"):
        opening, closing = (f"({ran}, ", ")") if kind == "wrap" else ("[", f", {ran}][0]")
        if len(how) > 2:  # `{"a": () => 1}["a"]` is named as in `a = () => 1`
            p = how[1].parent  # a default value in a pattern has no name in ES5 output; nor has it behind a computed key there
            pattern = p.type in ("assignment_pattern", "object_assignment_pattern") and p.parent.type != "formal_parameters"
            key = f'["{how[2]}"]' if pattern else _key(how[2])
            opening, closing = f"{opening}{{{key}: ", f'}}["{how[2]}"]{closing}'
        elif kind == "got" and how[1].type == "sequence_expression":
            opening, closing = f"{opening}(", f"){closing}"
        return around(how[1], opening, closing)
    if kind == "name":
        return around(how[1], f"{_key(T.text(how[1]))}: ({ran}, ", ")")
    if kind == "key":
        dot = next(c for c in how[1].children if c.type in (".", "optional_chain", "?."))
        name = how[1].child_by_field_name("property")
        return [(dot.start_byte, 7, "[(", 1) if dot.type == "." else (dot.end_byte, 7, "[(", 0), (name.start_byte, 7.5, f"{ran}, "),
                (name.start_byte, 8, f'"{T.text(name)}")]', name.end_byte - name.start_byte)]  # two lines may be here
    if kind == "args":
        first = _first(how[1])
        if first is None:
            at = how[1].start_byte + 1  # two lines may be here: of two spreads V8 would no longer say what was called
            return [(at, 2, "...(", 0), (at, 2.5, f"{ran}, "), (at, 3, "[])", 0)]
        return around(_first(first) if first.type == "spread_element" else first, f"({ran}, ", ")")
    if kind == "done":
        return statement(how[1], "{ ", f"; {ran}; }}") if how[1].parent.type not in BLOCKS else statement(how[1], "", f"; {ran};")
    if kind == "wrap_statement":
        return statement(how[1], f"{{ {ran}; ", " }")
    if kind in ("before", "into", "after"):
        at = how[1] if kind == "after" else how[1].start_byte + (kind == "into")
        return [(at, 5, f"{'' if kind == 'before' else ' '}{ran}; ")]
    return []  # ("never",)


def mark(source: str, dialect: str, lines: list[int]) -> tuple | None:
    """(text, lines that report, those of them that are loose), or None when the file cannot be written so
    (or not in MARK_S). A loose line may be one that never reports."""
    data = source.encode()
    root = T.parse(data, dialect).root_node
    if root.has_error:
        return None
    lg = js_live._prefix(source)
    edits, marked, loose = [], set(), set()
    end = time.monotonic() + MARK_S
    for ln in sorted(set(lines)):
        if time.monotonic() > end:
            return None
        at = spot(data, root, ln)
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
        else:
            edits += edits_at(("wrap", body) if how[0] == "start" else how, ran)
    text = js_live._edited(data, edits)
    if T.has_errors(text, dialect):
        return None
    return text + TAIL.format(lg=lg), marked, loose
