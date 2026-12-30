"""Live replay for TypeScript/JavaScript (2026-12-23): judge an edit on the calls the project's own tests make.

The other inputs of the Node check are JSON, so a function that takes an object with methods, a callback or `unknown`, and a
factory whose changed line sits in the function it returns, stayed untested although the project's tests call them. Here
each tree's private copy (runner/js_tests.py) gets the edited file with recording code added around the edited functions,
the project's vitest, jest or node:test files run on OLD-A, OLD-B and NEW, and the recorded calls are paired by test, by
what went in and by occurrence. The rules follow runner/live.py. When nothing differs, recorded calls whose arguments are
plain data are made again in the ordinary Node check with one value changed (source "live-varied"). A pass these calls gave
gets its planted bugs there too, on the varied calls: the recorded ones alone cannot say what they would notice.

Watched: the edited function and the functions nested in it. A nested function's own outcome counts only when it is
called after the edited one has ended (it was returned or stored); called while that runs, it is a step on the way, and
the edited function's outcome shows what matters. A call that returned a function counts as a run of its lines only when
such nested calls were compared: they are what shows its effect.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from lang import typescript as T
from runner import js_tests, lg_codec, node_tests, ts_inputs

NODE = Path(__file__).resolve().parents[1] / "runners" / "node"
MAX_FILES = 4      # (guess) test files per check, nearest first
MAX_BASES = 6      # (guess) recorded calls varied per function
MAX_VARIED = 80    # (guess)
MAX_BASE = 6000    # (guess) characters of a recorded call's arguments; longer ones are not varied
MAX_NESTED = 20    # (guess) nested functions watched per edited one, those with a changed line first
FLOOR_S = 20.0     # as runner/live.py: what live calls get when the other inputs used up the time
BUDGET_S = 40.0
NOTE = {"none": "none of the project's tests load the file", "calls": "the tests tried never called it",
        "failed": "the project's tests could not be run", "form": "its form cannot be recorded (a generator, a constructor of a derived class, or a `var` named like a parameter)",
        "rewrite": "the code that records calls could not be put into the file",
        "eval": "the code that records calls could not be started: it needs eval, which the place where the project's tests run did not allow",
        "hung": "the project's tests ended on the old code but not on the new code within the time limit"}
WORDED = ("in {} call{} of the project's tests the two versions differ at most in words of an error that the engine takes from the code or its compiled "
          "form, which shows neither a change nor sameness; {} others showed no difference")
FUNCS = (*T.FUNC_NODES, "method_definition")
ROOT_MARK = "__LG_ROOT__"
BLOCKED = "blocked"  # in place of a unit id (those hold a "|"): the recorder could not be started
GENERATORS = ("generator_function_declaration", "generator_function")
CLOSE = -9  # orders at one byte (see `_edited`): what closes a node has CLOSE - its first byte, so the inner of two closes first


# ---------------------------------------------------------------- reading the edited function

@dataclass
class Unit:
    """A watched function: the edited one (key "") or one nested in it."""
    key: str
    node: object
    lines: dict = field(default_factory=dict)  # changed line -> its report has an exact place (`instrument` decides; js_reach.py)


def _inner(node) -> list:
    """Every function nested in `node`, in source order."""
    out = []
    for c in node.children:
        if c.is_named and c.type in FUNCS:  # the keyword `function` has the same type as an unnamed function
            out.append(c)
        out += _inner(c)
    return out


def _root(node):
    while node.parent is not None:
        node = node.parent
    return node


def _place(node, top) -> str:
    """Where a nested function stands in `top`, written so that the same function has the same place after an edit."""
    parts = []
    while node.id != top.id:
        p = node.parent
        if node.type in FUNCS:
            parts.append("fn")
        if p.type == "pair":
            parts.append("." + T.text(p.child_by_field_name("key")))
        elif p.type == "variable_declarator":
            parts.append("=" + T.text(p.child_by_field_name("name")))
        elif p.type == "arguments":
            at = [c.id for c in p.named_children if c.type != "comment"].index(node.id)
            parts.append(f"{T.text(p.parent.child_by_field_name('function') or p.parent.child_by_field_name('constructor'))[:60]}({at})")
        elif node.type in ("function_declaration", "method_definition"):
            parts.append(T.text(node.child_by_field_name("name")))
        elif p.type == "return_statement":
            parts.append("return")
        node = p
    return "/".join(reversed(parts))


def _find(source: str, dialect: str, qualname: str, line: int):
    """The function node of a target, or None."""
    found = None
    want = qualname.rsplit(".", 1)[-1]

    def walk(n):
        nonlocal found
        if found is not None or n.start_point[0] + 1 > line and n.start_point[0] > line:
            return
        if n.start_point[0] + 1 == line:
            fn = n if n.type in FUNCS else n.child_by_field_name("value") if n.type in (
                "variable_declarator", "public_field_definition", "field_definition", "export_statement") else None
            if fn is not None and fn.type in FUNCS:
                name = n.child_by_field_name("name") or n.child_by_field_name("property")
                if want == "default" or T.text(name) == want:
                    found = fn
                    return
        for c in n.children:
            walk(c)
    walk(T.parse(source, dialect).root_node)
    return found


def _bound(node) -> list[str]:
    """Names a parameter pattern binds."""
    if node.type in ("identifier", "shorthand_property_identifier_pattern"):
        return [T.text(node)]
    if node.type in ("member_expression", "subscript_expression"):
        return []  # an assignment to `a[0]` or `a.b` gives the name `a` no value
    out = []
    for c in node.named_children:
        if c.type == "type_annotation" or node.type in ("assignment_pattern", "object_assignment_pattern") and c.id == node.child_by_field_name("right").id:
            continue
        if node.type in ("required_parameter", "optional_parameter") and c.id == getattr(node.child_by_field_name("value"), "id", None):
            continue
        if node.type == "pair_pattern" and c.id == node.child_by_field_name("key").id:
            continue
        out += _bound(c)
    return out


def _param_names(fn) -> list[str]:
    ps = fn.child_by_field_name("parameters") or fn.child_by_field_name("parameter")
    return [n for n in (_bound(ps) if ps is not None else []) if n != "this"]


def _rebound(node) -> set[str]:
    """Names that code under `node` binds again, parameters left out: read before that place some of them throw."""
    out: set = set()
    for c in node.children:
        if c.type == "variable_declarator" or c.type in T.CLASS_NODES or c.type in FUNCS and c.type != "method_definition":
            name = c.child_by_field_name("name")
        elif c.type == "for_in_statement" and c.child_by_field_name("kind") is not None:
            name = c.child_by_field_name("left")
        else:
            name = c.child_by_field_name("parameter") if c.type == "catch_clause" else None
        out |= set(_bound(name)) if name is not None else set()
        out |= {T.text(name)} if name is not None and name.type == "type_identifier" else set()
        out |= _rebound(c)
    return out


def _declared(node, kinds: tuple) -> set[str]:
    """Names that `var` (or let/const) declarations under `node` bind, those in nested functions left out."""
    out: set = set()
    for c in node.children:
        if c.type in kinds:
            for d in c.named_children:
                if d.type == "variable_declarator":
                    out |= set(_bound(d.child_by_field_name("name")))
        if c.type not in FUNCS:
            out |= _declared(c, kinds)
    return out


def _prologue_end(body) -> int:
    """The byte after a body's directives ("use strict"): code put in front of them would switch them off."""
    end = body.start_byte + 1
    for c in body.named_children:
        if c.type == "comment":
            continue
        if c.type != "expression_statement" or [x.type for x in c.named_children] != ["string"]:
            break
        end = c.end_byte
    return end


def _within(node, kind: str) -> list:
    """The nodes of one kind under `node`, those in nested functions too."""
    out, todo = [], [node]
    while todo:
        n = todo.pop()
        todo += n.named_children
        if n.type == kind:
            out.append(n)
    return out


def _read_errors(node) -> bool:
    """`node` is in a `try` whose `catch` binds the error, also when a function between them is only made there."""
    while (p := node.parent) is not None:
        if p.type == "try_statement" and node.type == "statement_block" and _binds_error(p):
            return True
        node = p
    return False


_AROUND = ("parenthesized_expression", "non_null_expression", "as_expression", "satisfies_expression", "type_assertion")


def _text_escapes(spot: tuple, fn) -> bool:
    """V8 words an error of the code at `spot` otherwise once the report is there, and project code may read that before the
    engine's text is back: the name in "p is not iterable" is lost (`const [a] = p`), and a default value or a class field runs
    in no recorded call. Such a line gets no report and never counts."""
    if len(spot) < 2 or not hasattr(spot[1], "parent"):
        return False
    from runner import js_reach
    node = spot[1]
    while node.parent.type in _AROUND:
        node = node.parent
    p, core = node.parent, node
    while core.type in _AROUND and core.named_children:
        core = core.named_children[-1 if core.type == "type_assertion" else 0]
    left = p.child_by_field_name("name") if p.type == "variable_declarator" else p.child_by_field_name("left") if p.type in js_reach.DEFAULTS else None
    left = p.child_by_field_name("pattern") if p.type in ("required_parameter", "optional_parameter") else left
    if spot[0] in ("wrap", "got") and core.type in ("identifier", "this") and left is not None and left.type == "array_pattern" and left.id != node.id:
        return True
    quoted = spot[0] == "key" or spot[0] in ("wrap", "got") and (
        p.type in ("member_expression", "subscript_expression", "spread_element") or p.type in ("call_expression", "new_expression") and node.type != "arguments")
    if not quoted:
        return False
    while node.id != fn.id:
        p = node.parent
        if p.id == fn.id:
            return node.id != fn.child_by_field_name("body").id
        if p.type in ("public_field_definition", "field_definition") and not any(c.type == "static" for c in p.children):
            return True
        node = p
    return False


def _binds_error(node) -> bool:
    handler = node.child_by_field_name("handler")
    return handler is not None and handler.child_by_field_name("parameter") is not None


def _own_arguments(node) -> list:
    """Uses of `arguments` that mean the function whose body is `node`, those in nested functions left out."""
    out = []
    for c in node.children:
        if c.type in ("identifier", "shorthand_property_identifier") and T.text(c) == "arguments":
            out.append(c)
        elif c.type not in FUNCS:
            out += _own_arguments(c)
        elif c.type == "method_definition":  # its computed name is read by the code around it
            out += _own_arguments(c.child_by_field_name("name"))
    return out


def _strict(fn) -> bool:
    """Strict-mode code as far as the file shows it. "use strict" counts only among the directives a file or a function begins with."""
    node = fn.child_by_field_name("body")
    while node is not None:
        if node.type == "class_body" or node.type == "program" and any(c.type in ("import_statement", "export_statement") for c in node.named_children):
            return True
        if node.type == "program" or node.type == "statement_block" and node.parent.type in FUNCS:
            for c in node.named_children:
                if c.type in ("comment", "hash_bang_line"):
                    continue
                if c.type != "expression_statement" or [x.type for x in c.named_children if x.type != "comment"] != ["string"]:
                    break
                if T.text(c)[1:11] == "use strict" and T.text(c)[11:12] == T.text(c)[:1]:
                    return True
        node = node.parent
    return False


def _arguments_kind(fn) -> str:
    """How the name `arguments` moves with the body of a function that is not an arrow function:
    "renamed": it means what the call passed everywhere, so the body's own uses are renamed.
    "local": a let, const or function declared directly in the body gives it one meaning everywhere: nothing to do. Nor when a
    default value shares it, perhaps later, and one of the two sides assigns it (or may, with eval): both mean the function's own
    (a `var` in the body would be another one).
    "variable": the body gives it another value somewhere (or may: with, and eval in code that shows no strict mode). Only sloppy
    mode allows that, and there the moved body gets a variable `arguments` that starts with the real one, as in the function."""
    body = fn.child_by_field_name("body")
    local, other, evals, var = False, "arguments" in _param_names(fn), False, False

    def binds(node) -> bool:
        return node is not None and "arguments" in _bound(node)

    def walk(n, inner: bool):
        nonlocal local, other, evals, var
        for c in n.children:
            if not c.is_named:
                continue
            if c.type in FUNCS and c.type != "arrow_function":  # it has its own `arguments`
                if c.type.endswith("function_declaration") and not inner and binds(c.child_by_field_name("name")):
                    local, other, var = local or n.id == body.id, other or n.id != body.id, var or n.id != body.id
                if c.type == "method_definition":
                    walk(c.child_by_field_name("name"), inner)
                continue
            if c.type == "variable_declarator" and binds(c.child_by_field_name("name")) and not inner and n.type == "lexical_declaration" \
                    and n.parent.id == body.id:
                local = True
            elif c.type in ("assignment_expression", "augmented_assignment_expression", "for_in_statement") and binds(c.child_by_field_name("left")) \
                    or c.type == "update_expression" and binds(c.child_by_field_name("argument")) \
                    or not inner and binds(c.child_by_field_name({"catch_clause": "parameter", "variable_declarator": "name"}.get(c.type, ""))) \
                    or c.type == "with_statement":
                other = True
                var = var or n.type == "variable_declaration" or not inner and c.type == "for_in_statement" and any(x.type == "var" for x in c.children)
            elif c.type == "call_expression" and T.text(c.child_by_field_name("function")) == "eval":
                evals = True
            walk(c, inner or c.type == "arrow_function")  # what an arrow function declares is its own; it shares the rest
    walk(body, False)
    in_body, sloppy_eval = other, evals and not _strict(fn)
    params, evals = fn.child_by_field_name("parameters"), False
    if params is not None:
        walk(params, False)
    default_eval = evals and not _strict(fn)
    if local or not var and (other or sloppy_eval or default_eval) and (default_eval or _default_reads_arguments(fn)):
        return "local"
    return "variable" if in_body or sloppy_eval else "renamed"


def _default_reads_arguments(fn) -> bool:
    params = fn.child_by_field_name("parameters")
    if params is None:
        return False
    own = {(p.child_by_field_name("pattern") or p.child_by_field_name("left") or p).id for p in params.named_children}
    stack = [params]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        if n.type in ("identifier", "shorthand_property_identifier", "shorthand_property_identifier_pattern") and T.text(n) == "arguments" \
                and n.id not in own:
            return True
    return False


def _default_around(node, fn):
    """The default value in the parameters of `fn` that `node` is or stands in, or None."""
    from runner import js_reach
    while node.id != fn.id:
        p = node.parent
        if p.type in js_reach.DEFAULTS and node == p.child_by_field_name(js_reach.VALUES[p.type]):
            return node
        node = p
    return None


def _head_may_throw(fn, value) -> bool:
    """Between the default value `value` and the body of `fn` runs code with which a call may end."""
    from runner import js_reach
    params, before, n = fn.child_by_field_name("parameters"), set(), value
    while n.id != params.id:  # `x.o` in `({ a = 1 } = x.o) =>` stands behind the 1 and runs before it
        p = n.parent
        first = p.child_by_field_name(js_reach.VALUES[p.type]) if p.type in js_reach.DEFAULTS else None
        before |= {first.id} if first is not None else set()
        n = p
    names = {n.id: n for kind in ("identifier", "shorthand_property_identifier", "shorthand_property_identifier_pattern") for n in _within(params, kind)}
    early = {T.text(n) for n in names.values() if n.end_byte <= value.end_byte}
    late: set = set()  # of a parameter that is bound after `value`, a default value can read the name too soon: `b = b + 1`
    stack = list(params.children)
    while stack:
        n = stack.pop()
        if n.end_byte <= value.end_byte or n.id in before or n.type in FUNCS or n.type == "type_annotation":
            continue
        if n.type in ("call_expression", "new_expression", "member_expression", "subscript_expression", "await_expression", "spread_element",
                      "template_substitution") or n.type in T.CLASS_NODES or n.type in ("object_pattern", "array_pattern") and n.start_byte >= value.end_byte:
            return True
        if n.id in names and T.text(n) not in early:
            if T.text(n) in late:
                return True
            late.add(T.text(n))
        stack += n.children
    return False


def _by_name(fn) -> str:
    """The parameters as a list expression, for a function whose `arguments` a compiler may have lost."""
    ps = fn.child_by_field_name("parameters")
    names, last = _param_names(fn), [c for c in ps.named_children if c.type != "comment"][-1:] if ps is not None else []
    inner = last[0].child_by_field_name("pattern") or last[0] if last else None
    if inner is not None and inner.type == "rest_pattern" and [c.type for c in inner.named_children] == ["identifier"]:
        return f"[{', '.join(names[:-1])}].concat({names[-1]})"
    return f"[{', '.join(names)}]"


def _recordable(fn) -> bool:
    body = fn.child_by_field_name("body")
    # The body moves into an arrow function, where `var a` no longer shares the parameter `a`.
    if body is not None and _declared(body, ("variable_declaration",)) & set(_param_names(fn)):
        return False
    if body is None or fn.type in GENERATORS or any(c.type == "*" for c in fn.children):
        return False
    if fn.type == "method_definition" and T.text(fn.child_by_field_name("name")) == "constructor":
        cls = fn.parent.parent
        return not any(c.type == "class_heritage" and "extends" in T.text(c) for c in cls.children)
    return True


def read_units(source: str, dialect: str, qualname: str, start: int, changed: list[int]) -> tuple | None:
    """({place: Unit}, needs) of an edited function: `needs` gives, for each changed line, the places that must have run it.
    A line on which nested functions start is run only when those have run: the code around them says nothing about them."""
    from runner import js_reach
    top = _find(source, dialect, qualname, start)
    if top is None:
        return None
    nested, seen = {}, {}
    for fn in _inner(top):
        place = _place(fn, top)
        seen[place] = seen.get(place, 0) + 1
        nested[fn.id] = (f"{place}#{seen[place]}", fn)
    units = {"": Unit("", top)}
    needs: dict = {}
    data, root = source.encode(), _root(top)
    count = data.count(b"\n") + 1
    for ln in changed:
        if not 1 <= ln <= count:
            continue
        starting = [nested[f.id] for f in _inner(top) if f.start_point[0] + 1 == ln]
        if not starting:
            node = js_reach.first_code(data, root, ln)
            while node is not None and node.id != top.id and node.id not in nested:
                node = node.parent
            starting = [nested[node.id]] if node is not None and node.id in nested else [("", top)]
        for place, fn in starting:
            units.setdefault(place, Unit(place, fn)).lines[ln] = True
        needs[ln] = [place for place, _ in starting]
    for place, fn in nested.values():
        if len(units) <= MAX_NESTED:
            units.setdefault(place, Unit(place, fn))
    return units, needs


def newly_read(units: dict, source: str, dialect: str, changed: list[int], other: str, other_dialect: str, other_changed: list[int]) -> set[str]:
    """Parameters (of the edited function or one nested in it) that the changed lines read on this side only."""
    def read(src, lang, lines):
        return {n for n, at in T._names_read(T.parse(src, lang).root_node).items() if at & set(lines)}
    params = {n for u in units.values() for n in _param_names(u.node)}
    # A probe that reads a name declared again further down would throw: such names are left out.
    params -= _rebound(units[""].node)
    return (read(source, dialect, changed) - read(other, other_dialect, other_changed)) & params


def _visible(fn, name: str) -> bool:
    """`name` is a parameter of `fn` or of a function around it (so a probe in `fn` may read it)."""
    while fn is not None:
        if fn.type in FUNCS and name in _param_names(fn):
            return True
        fn = fn.parent
    return False


# ---------------------------------------------------------------- adding the recording code

def _anchor(source: bytes, fn, ln: int) -> tuple:
    """Where the probe of changed line `ln` goes: ("start",) = the body's first statement, ("before", node), ("wrap", node),
    ("into", node) = first in a block, ("after", byte)."""
    if fn.start_point[0] + 1 >= ln:
        return ("start",)
    line = source.split(b"\n")[ln - 1]
    col = len(line) - len(line.lstrip())
    rest = re.match(rb"\}\s*", line[col:])
    if rest and line[col + rest.end():].strip():
        col += rest.end()  # "} else if (x) {": the brace belongs to the branch before it
    node = fn.descendant_for_point_range((ln - 1, col), (ln - 1, col))
    body = fn.child_by_field_name("body")
    while node is not None and node.id != fn.id:
        p = node.parent
        if node.id == body.id or p.id == body.id and body.type == "statement_block" and node.end_byte <= _prologue_end(body):
            return ("start",)
        if p.type in ("statement_block", "switch_case", "switch_default") and node.is_named and node.type != "comment" \
                and node.id != getattr(p.child_by_field_name("value"), "id", None):
            return ("before", node)
        if node.type in ("else_clause", "catch_clause", "finally_clause"):
            inner = node.child_by_field_name("body") or next((c for c in node.named_children if c.type != "comment"), None)
            if inner is not None and inner.type == "if_statement":
                cond = inner.child_by_field_name("condition")
                return ("wrap", next(c for c in cond.named_children if c.type != "comment"))
            if inner is not None and inner.type == "statement_block":
                return ("into", inner)
            return ("wrap_statement", inner)
        if node.type in ("switch_case", "switch_default"):
            colon = next(c for c in node.children if c.type == ":")
            return ("after", colon.end_byte)
        if p.type in ("if_statement", "for_statement", "for_in_statement", "while_statement", "do_statement", "else_clause") \
                and node.type.endswith("statement") and node.type != "statement_block":
            return ("wrap_statement", node)
        if p.type == "ternary_expression" and node.id != p.child_by_field_name("condition").id and node.is_named and node.type != "comment":
            return ("wrap", node)
        if p.type == "binary_expression" and node.id == p.child_by_field_name("right").id \
                and T.text(p.child_by_field_name("operator")) in ("&&", "||", "??"):
            return ("wrap", node)
        node = p
    return ("start",)


def _prefix(source: str) -> str:
    """The start of every added name: one the file does not use."""
    lg = "__lg_"
    while lg in source:
        lg = "_" + lg
    return lg


def _edited(data: bytes, edits: list[tuple]) -> str:
    """The text with each (byte, order at that byte, text to put there, bytes replaced) applied, equal ones that replace once."""
    out, at = [], 0
    once = [*[e for e in edits if len(e) < 4], *{e for e in edits if len(e) == 4}]
    # Of two around the same node the first opens first and closes last.
    for _, (pos, _, text, *cut) in sorted(enumerate(once), key=lambda e: (*e[1][:2], e[0] if e[1][1] >= 0 else -e[0])):
        out += [data[at:pos], text.encode()]
        at = pos + sum(cut)
    return b"".join([*out, data[at:]]).decode()


def _tail() -> str:
    """What goes after the file's code: ES3 functions, and the recorder as a string literal (live-loader.js says why)."""
    canon = re.sub(r"^export ", "", (NODE / "lgcanon.mjs").read_text(), flags=re.M)
    recorder = (NODE / "live-recorder.js").read_text()
    recorder = recorder[recorder.index("(function (ROOT)"):].strip().replace("__LG_CANON__", canon)
    loader = (NODE / "live-loader.js").read_text()
    # json.dumps writes ASCII only, so the literal is one line for every JavaScript version.
    return loader[loader.index("var __lg_live$"):].replace("__LG_TEXT__", json.dumps(recorder))


def instrument(source: str, dialect: str, watched: list[tuple]) -> str | None:
    """The file with the recording code. watched: [(target name, {place: Unit}, {place: parameter names, or None for
    `arguments`}, names the changed lines newly read)]. A
    TypeScript file gets one line on top: type checks are off for the recorded copy. ROOT_MARK stands for the copy's folder.
    The project's compiler compiles what is put into the functions too, perhaps for ES5: no spread of anything but a real array,
    no for-of, and no `arguments` inside the added arrow function (there TypeScript's ES5 output means the arrow's own).
    Reports go where js_reach.spot says; `Unit.lines` then tells which of them are exact. When that cannot be written, or not
    in js_reach.MARK_S, they go to the start of the statement (`_anchor`), and none is exact."""
    from runner import js_reach
    code = _with_reports(source, dialect, watched, time.monotonic() + js_reach.MARK_S)
    if code is None:
        code = _with_reports(source, dialect, watched, None)
    if code is None:
        return None
    tail = _tail().replace("__lg_", _prefix(source))
    first, rest = code.split("\n", 1) if code.startswith("#!") and "\n" in code else ("", code)
    return (first + "\n" if first else "") + ("" if dialect == "javascript" else "// @ts-nocheck\n") + rest + "\n;\n" + tail


def _with_reports(source: str, dialect: str, watched: list[tuple], end: float | None) -> str | None:
    """The file's own code with the reports and the calls of the recorder. end: the time by which exact places must be found;
    None = every report where its statement starts."""
    from runner import js_reach
    data = source.encode()
    edits: list[tuple] = []  # (byte, order at that byte, text, bytes replaced)
    tries: dict = {}  # {first byte: node}, for a nested function's are in the outer one too
    lg = _prefix(source)
    for name, units, names, fresh in watched:
        for place, u in units.items():
            fn, body = u.node, u.node.child_by_field_name("body")
            root = _root(fn)
            uid = json.dumps(f"{name}|{place}")
            reads = [n for n in sorted(fresh) if _visible(fn, n)]
            values = ", {" + ", ".join(f"{json.dumps(n)}: {n}" for n in reads) + "}" if reads else ""
            is_async = "async " if any(c.type == "async" for c in fn.children) else ""
            # `arguments` tells one call's default values from another's. An arrow function has none, and a compiler may move an async one's.
            own = fn.type != "arrow_function" and not is_async and "arguments" not in _param_names(fn)
            tries.update((n.start_byte, n) for n in _within(body, "try_statement"))
            head_probes, in_head, followed = "", False, set()
            for ln in u.lines:
                spot, u.lines[ln] = ("start",), True
                if fn.start_point[0] + 1 < ln:
                    if end is not None and time.monotonic() > end:
                        return None
                    found = js_reach.spot(data, root, ln) if end is not None else None
                    if found is None:
                        spot, u.lines[ln] = _anchor(data, fn, ln), end is not None
                    elif found[2].id != fn.id:
                        spot, u.lines[ln] = _anchor(data, fn, ln), False
                    else:
                        spot, u.lines[ln] = found[:2]
                spot, key = js_reach.off_the_callee(spot), json.dumps(f"{ln}|{place}")
                if _text_escapes(spot, fn):
                    u.lines[ln] = False
                elif spot[0] == "start":
                    head_probes += f"{lg}r$({key}{values}), "
                elif getattr(spot[1] if len(spot) > 1 else None, "start_byte", body.start_byte) < body.start_byte:
                    # A default value: it is evaluated before the recorder is called, which gets the report when the body begins.
                    if not own:  # a report counts once its default value is there, and has no place when the call may still end after that
                        value = _default_around(spot[1], fn)
                        if value is None or _head_may_throw(fn, value):
                            u.lines[ln] = False
                            continue
                        if value.id not in followed:
                            followed.add(value.id)
                            named = (js_reach.wrapped(value) or ("wrap", value))[1:]
                            edits += js_reach.edits_at(("got", *named), f"{lg}m$({uid}, true)") + js_reach.edits_at(("wrap", *named), f"{lg}m$({uid}, false)")
                    in_head = True
                    edits += js_reach.edits_at(spot, f"{lg}p$({uid}, {key}, {'arguments' if own else 'undefined'})")
                elif spot[0] == "args" and js_reach._first(spot[1]) is None and _read_errors(spot[1]):
                    u.lines[ln] = False  # compiled for ES5 `x.foo?.(...[])` is `x.foo.apply(x, [])`, and V8 says "x.foo.apply is not a function"
                else:
                    edits += js_reach.edits_at(spot, f"{lg}r$({key}{values})")
            if in_head:
                head_probes += f"{lg}h$({lg}r$, {uid}, {f'{lg}o$' if own else 'undefined'}{values}), "
            ctor = fn.type == "method_definition" and T.text(fn.child_by_field_name("name")) == "constructor"
            args = "arguments" if names[place] is None else "[" + ", ".join(names[place]) + "]"
            call = f"{lg}call$({uid}, {json.dumps(name)}, {'false' if place else 'true'}, {'undefined' if ctor else 'this'}, {args}, {is_async}({lg}r$) => "
            after = ", () => this" if ctor else f", undefined, {_by_name(fn)}" if is_async and args == "arguments" else ""
            if body.type == "statement_block":
                start = f" {head_probes[:-2]}; " if head_probes else ""
                at = _prologue_end(body)
                kind = _arguments_kind(fn) if fn.type != "arrow_function" else ""
                uses = _own_arguments(body) if kind == "renamed" else []
                kept = f"{';' if at > body.start_byte + 1 else ''}{f' var {lg}a$ = arguments;' if uses or kind == 'variable' else ''}"
                kept += f" var {lg}o$ = arguments;" if in_head and own else ""
                start = (f" var arguments = {lg}a$;" if kind == "variable" else "") + start
                opening, closing = f"{kept} {'' if ctor else 'return '}{call}{{{start}", f"}}{after}); "
                if at == body.end_byte - 1:  # an empty body: both go to one byte, where closing comes first
                    edits.append((at, 1, opening + closing))
                else:
                    edits += [(at, 1, opening), (body.end_byte - 1, CLOSE - body.start_byte + 0.5, closing)]
                for x in uses:
                    key = "arguments: " if x.type == "shorthand_property_identifier" else ""
                    edits.append((x.start_byte, 9, f"{key}{lg}a$", x.end_byte - x.start_byte))
            else:
                edits.append((body.start_byte, 1, f"{call}({head_probes}"))
                edits.append((body.end_byte, CLOSE - body.start_byte + 0.5, "))"))
    for n in tries.values():
        block = n.child_by_field_name("body")
        if _binds_error(n):
            # Around the `try`, not first in the `catch`: a pattern (`catch ({ message })`) reads the error before that.
            edits += [(block.start_byte, 0, "{ try "), (block.end_byte, CLOSE - block.start_byte, f" catch ({lg}c$) {{ {lg}e$({lg}c$); throw {lg}c$; }} }}")]
    code = _edited(data, edits)
    return None if T.has_errors(code, dialect) and not T.has_errors(source, dialect) else code


# ---------------------------------------------------------------- the runs and the comparison

_REPORT = r"_+lg_[rpm]\$(?:\(\.\.\.\))?"  # as V8 writes `__lg_r$("3|")` when it quotes the code an error of its own happened in
_REPORT_KEY = re.compile(r'(\?\.)?\[\(?(?:' + _REPORT + r' , )*\\*"([^"\\]*)\\*"\)?\]')  # V8 writes x["a"] as x.a
_REPORT_VALUE = re.compile(r"\(" + _REPORT + " , ")  # (report, value)
_REPORT_AFTER = re.compile(", ?" + _REPORT + r"\]\[0\]")  # [value, report][0]
_REST = re.compile(r"__lg_|lg_[rpm]\$|[rpm]\$\(\.\.\.|\(_+(?:lg?)?(?:\\*\"|$)|\[\((?:\\*\"|$)", re.I)  # a report, or what is left of one in a text that was cut
_WHOLE = re.compile(r"is not (?:a (?:function|constructor)|(?:async )?iterable)|as it is (?:undefined|null)")  # V8's words behind the code it quotes
_CHECKSUM = re.compile(r"\.\.\. \d+ more \([0-9a-f]+\)")  # lgcanon.mjs cut the text, with the reports in it


DAMAGED = "<a text with a part of the check's own code in it>"  # stands for a text whose report could not be taken out


def _unmarked(text: str) -> str:
    """A text without the reports in it: the two versions have them at different places, which is no difference. One whose
    bracket is not there (the text was cut) stays."""
    def other(at: int, step: int) -> int:  # the bracket that closes (or opens) what is around the text from `at` on, or -1
        depth = 1
        while 0 <= at < len(text):
            depth += (text[at] in "([{") - (text[at] in ")]}") if step > 0 else (text[at] in ")]}") - (text[at] in "([{")
            if not depth:
                return at
            at += step
        return -1
    if not re.search(_REPORT, text):
        return text
    while (m := _REPORT_VALUE.search(text)) and (end := other(m.end(), 1)) >= 0:
        text = text[:m.start()] + text[m.end():end] + text[end + 1:]
    while (m := _REPORT_AFTER.search(text)) and (begin := other(m.start() - 1, -1)) >= 0:
        text = text[:begin] + text[begin + 1:m.start()] + text[m.end():]
    return _REPORT_KEY.sub(lambda m: (m[1] or ".") + m[2], text)


def _without_reports(r: dict) -> dict:
    """A record without the reports in its texts. Where something of a report may be left (the project cut or changed a message
    of the engine), DAMAGED stands for the text and the record is "damaged". (Not to be seen: a number made from one, such as
    its length.)"""
    left = False

    def clean(x):
        nonlocal left
        if isinstance(x, list):
            return [clean(v) for v in x]
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items()}
        if not isinstance(x, str) or not _REST.search(x):
            return x
        out = _unmarked(x)
        if _REST.search(out) or out != x and (not _WHOLE.search(out) or _CHECKSUM.search(out)):
            left, out = True, DAMAGED
        return out
    texts = ("args", "args1", "self", "self1", *(("v",) if r.get("k") == "return" else ()))  # JSON; the other fields are values
    out = {k: json.dumps(clean(json.loads(v))) if k in texts and isinstance(v, str) and _REST.search(v) else v if k in texts else clean(v)
           for k, v in r.items() if k in (*texts, "v", "own")}
    return {**r, **out, **({"damaged": True} if left else {})}


# What a report or the project's compiler can do to V8's words for the code an error happened in. TypeScript's ES5 output has
# variables `_a`, `_b`, ..., named after how many there are, and `f.apply(...)`; beside a report V8 names a value's kind.
_ITERABLE = re.compile(r"is not (?:async )?iterable")
_KIND = re.compile(r"iterable \(cannot read property |its return value is not ")
_CALLABLE = re.compile(r"^(.*?)(?:\((?:\.\.\.|intermediate value)\)|\.call|\.apply)* is not a (?:function|constructor)", re.S)
_APPLY = re.compile(r"\(reading 'apply'\)$|^Function\.prototype\.apply was called on ")
_HELPER = re.compile(r"(?<![\w$.])_(?:[a-z](?:_\d+)?|this)\b|\.call\b|\.apply\b|'apply'|\(intermediate value\)")


def _same_words(a: str, b: str) -> bool:
    if _ITERABLE.search(a) and _ITERABLE.search(b):
        return bool(_KIND.search(a) or _KIND.search(b))
    if not _HELPER.search(a) and not _HELPER.search(b):
        return False
    called = []
    for text in (a, b):
        m = _CALLABLE.match(text)
        if not m and not _APPLY.search(text):
            return False
        name = re.search(r"\.([\w$]+)$", m[1]) if m else None
        called.append(name and name[1])
    return called[0] == called[1] or None in called


def _only_words(a, b) -> bool:
    """Two outcomes are the same but for texts that a report or a compiler may have changed: evidence neither of a change nor
    of sameness. A list with a DAMAGED text in it may be that text in pieces."""
    if DAMAGED in (a, b):
        return isinstance(a, str) and isinstance(b, str)
    if isinstance(a, list) and isinstance(b, list) and any(x == DAMAGED or isinstance(x, dict) and x.get("v") == DAMAGED for x in a + b):
        return len(a) != len(b) or all(map(_only_words, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_only_words(v, b[k]) for k, v in a.items())
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_only_words, a, b))
    return a == b or isinstance(a, str) and isinstance(b, str) and _same_words(a, b)


def _records(path: str, trees: list[str], copy: str) -> dict:
    """{unit id: {(file, test, digest, occurrence): record}}; the first record of a key stays (a file loaded twice).
    Under BLOCKED: why the recorder could not be started, when some test process refused it."""
    out: dict = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").split("\n")  # not splitlines(): as in node_diff._run_once
    except OSError:
        return out
    for line in lines:
        try:
            r = lg_codec.mask_folders(json.loads(line), trees, [copy])
            if "id" not in r:
                out[BLOCKED] = {BLOCKED: str(r[BLOCKED])}
                continue
            out.setdefault(r["id"], {}).setdefault((r["file"], r["test"], r["in"], r["n"]), _without_reports(r))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _outcome(r: dict) -> dict:
    """The compared form: {"k", "v", "type"?, "state"}; what the call left unchanged is None."""
    def load(x):
        return json.loads(x) if isinstance(x, str) and x else None
    from runner import node_diff
    out = {"k": r["k"], "v": load(r["v"]) if r["k"] == "return" else r["v"]}
    if r["k"] == "raise":
        out["type"] = r.get("type")
        out["v"] = node_diff.engine_text(out["type"], out["v"])
        out["own"], out["ctor"] = r.get("own"), r.get("ctor")
    out["state"] = {"args": load(r.get("args1")), "self": load(r.get("self1"))}
    return out


def _before(r: dict) -> dict:
    """The arguments and the receiver before the call, as far as the record has them."""
    return {k: json.loads(r[k]) for k in ("args", "self") if r.get(k)}


def compare(a: dict, b: dict, n: dict, shape=None, loose: tuple = ((), ())) -> dict:
    """One watched function's calls in the three runs. loose: what `lines` of the old and the new side hold without an exact
    place for the report; that counts only for calls that returned (as in node_diff._really_ran)."""
    from runner import js_shape
    got = {"overlooked": {}, "private": {}, "private_calls": 0, "differences": [], "compared": 0, "returned": 0, "noisy": 0, "opaque": 0, "lines_old": set(), "lines_new": set(),
           "opaque_old": set(), "opaque_new": set(), "held": set(), "unread": 0, "partial": 0, "worded": 0}
    seen: dict = {}
    for r in [*a.values(), *b.values()]:
        if r["in"] and not r.get("unread") and not r.get("damaged"):
            seen.setdefault((r["file"], r["test"], r["in"]), []).append(_outcome(r))
    for key, ra in a.items():
        rb, rn = b.get(key), n.get(key)
        if rb is None or rn is None:
            continue
        if not ra["in"] or any(r.get("unread") for r in (ra, rb, rn)):
            got["unread"] += 1
            continue
        oa, ob, on = _outcome(ra), _outcome(rb), _outcome(rn)
        damaged = ra.get("damaged") or rn.get("damaged")
        if oa != ob or (oa != on and on in seen.get(key[:3], ())):
            got["noisy"] += 1
            continue
        if oa != on:
            before = {**_before(rn), **_before(ra)}  # what a side left unchanged is None; both had the same before
            settled = js_shape.settle(*({**o, "state": {k: v or before.get(k) for k, v in o["state"].items()}} for o in (oa, on)), shape)
            if settled and settled.private:
                got["private"].update(dict.fromkeys(settled.private))
                got["private_calls"] += 1
                continue
            if settled and not damaged:
                for what in settled.notes:
                    got["overlooked"][what] = got["overlooked"].get(what, 0) + 1
                on = oa
            elif settled or _only_words(oa, on):  # `settled` and damaged
                got["worded"] += 1
                continue
        if oa == on and damaged:  # the lost text may have named what changed
            got["worded"] += 1
            continue
        if oa == on and (ra.get("cut") or rn.get("cut")):  # something of it could not be read
            got["unread"] += 1
            continue
        if oa == on and (ra.get("opaque") or rn.get("opaque")):
            got["opaque"] += 1
            got["opaque_old"] |= set(ra["lines"])
            got["opaque_new"] |= set(rn["lines"])
            continue
        got["compared"] += 1
        got["partial"] += bool(ra.get("partial") or rn.get("partial"))
        got["returned"] += oa["k"] == "return"
        for side, r, rough in (("lines_old", ra, loose[0]), ("lines_new", rn, loose[1])):
            got[side] |= set(r["lines"]) - (set(rough) if r["k"] != "return" else set())
        got["held"] |= {*ra.get("held", ()), *rn.get("held", ())}
        if oa != on:
            got["differences"].append({"record": ra, "old": oa, "new": on})
    return got


def wants(t, r) -> bool:
    from runner import diff
    return not t.via and t.kind in ("function", "method") and bool(t.source and t.new_source) and r.status in (diff.UNTESTED, diff.DONE)


def _shown(t, place: str, record: dict) -> str:
    from runner import node_diff
    args = ""
    if record.get("args"):
        try:
            args = ", ".join(node_diff.js_display(x) for x in json.loads(record["args"])["v"])
        except (ValueError, KeyError, TypeError):
            pass
    args = args if len(args) <= 400 else args[:400] + "..."
    where = re.sub(r"#1$", "", place).replace("/fn", "").replace("fn", "")
    call = f"the function that {t.qualname} makes at `{where}`, called with ({args})," if place else f"{t.qualname}({args})"
    return f"{call} in {record['file']}" + (f" > {record['test']}" if record["test"] else "")


def _add_private(r, names, calls: int) -> None:
    r.private += [x for x in names if x not in r.private]
    r.private_calls += calls


def _merge(t, r, total: dict, needs: tuple, fresh: set) -> list | None:
    """As runner/live.py: a difference decides; otherwise the function passes only when every changed line ran, in the
    other inputs or in these calls; a pass already given stays. Returns the (side, line) no call ran when that is what keeps
    the function untested, for the varied calls to reach."""
    from runner import diff, js_shape, node_diff
    r.live_compared, r.live_noisy = total["compared"], total["noisy"]
    for what, k in total["overlooked"].items():
        r.overlooked[what] = r.overlooked.get(what, 0) + k
    _add_private(r, total["private"], total["private_calls"])
    if total["differences"]:
        rows = []
        for d in total["differences"]:
            before, after = node_diff.pair_text(d["old"], d["new"], _before(d["record"]), total["hidden"])
            rows.append({"call": _shown(t, d["place"], d["record"]), "before": before, "after": after, "source": "live", "before_raw": d["old"], "after_raw": d["new"],
                         "special": False, "noise": False, "state": d["old"]["state"] != d["new"]["state"], "args": [], "has_self": False,
                         "test": d["record"]["test"]})
        rows.sort(key=lambda d: (d["before_raw"]["k"] != "return", len(d["call"]) + len(d["before"]) + len(d["after"])))
        r.differences = rows + r.differences
        r.status, r.reason = diff.DIFFERENT, ""
        r.inputs_compared += total["compared"]
        r.inputs_completed += total["returned"]
        return None
    if r.private:
        r.inputs_compared += total["compared"]
        r.status, r.reason = diff.UNTESTED, js_shape.private_reason(r.private, r.private_calls, r.inputs_compared)
        return None
    if total["worded"]:
        r.inputs_compared += total["compared"]
        r.status, r.reason = diff.UNTESTED, WORDED.format(total["worded"], "s" if total["worded"] != 1 else "", total["compared"])
        return None
    never = sorted(fresh - total["held"])
    factory = total["nested"] and not r.reached_lines.get("new")
    if r.status != diff.UNTESTED or not total["returned"]:
        if r.status == diff.UNTESTED and total["noisy"] and not total["compared"] and not r.inputs_completed:
            r.reason = f"non-deterministic: the old code disagreed with itself on all {total['noisy']} calls the project's tests made"
        return None
    hit, missed, open_lines, rough, doubt, noted = 0, [], [], False, False, bool(r.reach_note)
    for side, need in (("old", needs[0]), ("new", needs[1])):
        ran = total[f"lines_{side}"]
        for ln, places in need.items():
            # The other inputs' reach counts only for a line that no nested function starts on: they stop at the returned function.
            # Nor when some of those inputs never ran: then these calls have to show it alone.
            earlier = r.inputs_completed and not r.cut_off and places == [""] and ln in (r.reached_lines or {}).get(side, ())
            keys = {f"{ln}|{p}" for p in places}
            if earlier or keys <= ran:
                hit += 1
                rough |= not (keys <= ran and not keys & total["loose"][side]) and (noted or not earlier)
            else:
                doubt |= bool(keys & total["loose"][side])
                missed.append(f"{side} line {ln}")
                open_lines.append((side, ln) if places == [""] else None)
    r.inputs_compared += total["compared"]
    r.inputs_completed += total["returned"]
    r.live_reached = hit
    r.statements_total, r.statements_reached = hit + len(missed), hit
    r.reach_note = node_diff.LOOSE_NOTE if rough else ""  # about the lines that count
    if total["noisy"] >= total["compared"]:
        r.reason = f"non-deterministic: old code disagreed with itself on {total['noisy']} of {total['noisy'] + total['compared']} calls the tests made"
    elif never and factory:
        r.reason = (f"the edit makes a returned function read {', '.join(f'`{n}`' for n in never)}, which was undefined in every "
                    "call the project's own tests made")
        r.unreached_chains = []
    elif missed:
        if not r.cut_off:
            r.reason = (f"inputs reached {hit} of {hit + len(missed)} changed lines, calls from the project's own tests included; "
                        f"{', '.join(missed[:4])} never ran" + (f" ({node_diff.LOOSE_NOTE})" if doubt else "") + node_diff.unread_note(total["unread"]))
        r.unreached_chains = []
        return open_lines
    else:
        r.status, r.reason, r.unreached_ranges, r.unreached_chains = diff.DONE, node_diff.PARTIAL_NOTE if total["partial"] else "", [], []
    return None


def run(cfg, baseline_root: str, work_root: str, targets: list, results: dict, left: float, later: list | None = None) -> None:
    """Changes `results` ({(file, qualname): Result}) in place for the edited functions that want it. later: gets what
    node_diff._plant_all needs to plant bugs on the varied calls of a pass."""
    s = cfg.behavioral_diff.get("live")
    s = s if isinstance(s, dict) else {"enabled": s is not False}
    if not s.get("enabled", True):
        return
    end = time.monotonic() + min(float(s.get("timeout_s", BUDGET_S)), max(left, FLOOR_S))
    by_file: dict = {}
    for t in targets:
        if (t.file, t.qualname) in results and wants(t, results[(t.file, t.qualname)]):
            by_file.setdefault(t.file, []).append(t)
    for file, mine in by_file.items():
        if end - time.monotonic() > 3:
            _one_file(cfg, baseline_root, work_root, file, mine, results, end, [] if later is None else later)


def _one_file(cfg, baseline_root, work_root, file, mine, results, end, later: list) -> None:
    from runner import diff, node_diff
    dialect = T.dialect_for(file)

    def note(kind, targets=mine):
        for t in targets:
            results[(t.file, t.qualname)].live_note = NOTE[kind]
    tests = node_tests.select(baseline_root, file, [t.qualname for t in mine], MAX_FILES)
    tests = [f for f in tests if (Path(work_root) / f).is_file()]
    if not tests:
        return note("none")
    old_src, new_src = (Path(root, file).read_text() for root in (baseline_root, work_root))
    watched = []  # (target, old side, new side)
    for t in mine:
        old = read_units(old_src, dialect, t.qualname, t.source_start, [ln for a, b in t.old_gate for ln in range(a, b + 1)])
        new = read_units(new_src, dialect, t.qualname, t.new_source_start, [ln for a, b in t.new_gate for ln in range(a, b + 1)])
        if not old or not new or not _recordable(old[0][""].node) or not _recordable(new[0][""].node):
            note("form", [t])
            continue
        _pair_up(old[0], new[0])
        watched.append((t, old, new))
    if not watched:
        return
    changed = {t.qualname: ([ln for x, y in t.old_gate for ln in range(x, y + 1)], [ln for x, y in t.new_gate for ln in range(x, y + 1)])
               for t in mine}
    reads = {t.qualname: (newly_read(old[0], old_src, dialect, changed[t.qualname][0], new_src, dialect, changed[t.qualname][1]),
                          newly_read(new[0], new_src, dialect, changed[t.qualname][1], old_src, dialect, changed[t.qualname][0]))
             for t, old, new in watched}
    fresh = {q: new for q, (_, new) in reads.items()}
    sides = []
    for side in (1, 2):
        units = [(w[0].qualname, {p: u for p, u in w[side][0].items() if _recordable(u.node)}, w) for w in watched]
        sides.append([(q, us, {p: _taken(u.node, w[3 - side][0].get(p)) for p, u in us.items()}, reads[q][side - 1]) for q, us, w in units])
    trees = [baseline_root, work_root]
    ended: dict = {}
    # Here, not in the threads below: they would share one parser.
    texts = instrument(old_src, dialect, sides[0]), instrument(new_src, dialect, sides[1])
    if None in texts:
        return note("rewrite")
    with js_tests.copies(cfg) as held_a, js_tests.copies(cfg) as held_b, js_tests.copies(cfg) as held_n, \
            tempfile.TemporaryDirectory(prefix="lg-js-live-") as tmp, cf.ThreadPoolExecutor(3) as pool:
        tmp = os.path.realpath(tmp)

        def one(role, held, root, text):
            copy = held.get(root)
            if copy is None:
                return None
            target = os.path.join(copy, file)
            if os.path.islink(target) or os.path.realpath(target) != target:
                return None  # never write through a link into the project
            Path(target).write_text(text.replace(ROOT_MARK, json.dumps(copy)))
            out = os.path.join(tmp, f"{role}.jsonl")
            ran = node_tests.run_recorded(cfg, root, tests, end - time.monotonic(), held, out)
            ended[role] = ran == "ended"
            return _records(out, [*trees, str(cfg.root)], copy) if ran else None
        a, b, n = pool.map(lambda x: one(*x), (("a", held_a, baseline_root, texts[0]), ("b", held_b, baseline_root, texts[0]),
                                               ("n", held_n, work_root, texts[1])))
    if a is None or b is None or n is None or not (a or b or n):
        return note("failed" if a is None or b is None or n is None else "calls")
    refused = next((x[BLOCKED][BLOCKED] for x in (a, b, n) if BLOCKED in x), "")
    hung = ended.get("a") and ended.get("b") and not ended.get("n")
    for t, old, new in watched:
        r = results[(t.file, t.qualname)]
        shape = node_diff.shape_of(baseline_root, work_root, t)
        total = {"overlooked": {}, "private": {}, "private_calls": 0, "hidden": shape.unseen(), "differences": [], "compared": 0, "returned": 0, "noisy": 0, "opaque": 0, "lines_old": set(), "lines_new": set(),
                 "opaque_old": set(), "opaque_new": set(), "nested": 0, "held": set(), "unread": 0, "partial": 0, "worded": 0}
        total["loose"] = {side: {f"{ln}|{p}" for p, u in units.items() for ln, exact in u.lines.items() if not exact}
                          for side, units in (("old", old[0]), ("new", new[0]))}
        for place in old[0].keys() & new[0].keys():
            uid = f"{t.qualname}|{place}"
            got = compare(a.get(uid, {}), b.get(uid, {}), n.get(uid, {}), replace(shape, owner="") if place else shape,
                          (total["loose"]["old"], total["loose"]["new"]))
            for what, k in got["overlooked"].items():
                total["overlooked"][what] = total["overlooked"].get(what, 0) + k
            total["private"].update(got["private"])
            r.live_calls += len(a.get(uid, {}))
            for k in ("compared", "returned", "noisy", "opaque", "private_calls", "unread", "partial", "worded"):
                total[k] += got[k]
            for k in ("lines_old", "lines_new", "opaque_old", "opaque_new", "held"):
                total[k] |= got[k]
            total["nested"] += got["returned"] if place else 0
            total["differences"] += [{**d, "place": place} for d in got["differences"]]
        if refused and not total["differences"]:  # calls are missing: those recorded elsewhere cannot give a pass
            why = f"{NOTE['eval']} ({refused})"
            if r.status == diff.UNTESTED:
                r.reason = "; ".join(x for x in (r.reason, why) if x)
            else:
                r.live_note = why
            continue
        if not r.live_calls:
            r.live_note = NOTE["calls"]
            continue
        if total["opaque"] and not total["compared"]:
            r.live_note = "it returned functions or iterators, whose behaviour a call alone does not show"
        if total["nested"]:
            total["lines_old"] |= total["opaque_old"]
            total["lines_new"] |= total["opaque_new"]
        if hung and not total["differences"]:
            note("hung", [t])  # the call that hangs is in no record: these calls cannot give a pass
            for uid in (f"{t.qualname}|{place}" for place in old[0].keys() & new[0].keys()):
                if a.get(uid, {}).keys() & b.get(uid, {}).keys() - n.get(uid, {}).keys():  # nor keep one: calls of this function are missing
                    r.unended = r.unended or NOTE["hung"]
            if not total["private"]:
                continue
        missed = _merge(t, r, total, (old[1], new[1]), fresh[t.qualname])
        if not r.differences and end - time.monotonic() > 2:
            _vary(cfg, baseline_root, work_root, t, r, shape, list(a.get(f"{t.qualname}|", {}).values()), missed, end, later)


def _taken(fn, other) -> list | None:
    """What a call is told apart by: the parameters both versions have (an edit that adds one must not unpair every call),
    or None for all `arguments` when both versions take the same (and none is called `arguments`)."""
    mine = _param_names(fn)
    theirs = _param_names(other.node) if other is not None else mine
    if mine == theirs and fn.type != "arrow_function" and "arguments" not in mine:
        return None
    return [n for n in mine if n in theirs]


# ---------------------------------------------------------------- the recorded calls with one value changed

class _NotData(Exception):
    pass


def _plain(c: dict):
    """A canonical value as an input of the Node runner; _NotData for what cannot be rebuilt. An instance becomes a plain
    object with its fields, functions left out: code that calls a method on it throws in both versions, which is no news."""
    t, v = c.get("t"), c.get("v")
    if t in ("v", "bool"):
        return v
    if t in ("undefined", "bigint", "float", "js_date", "symbol"):
        return c
    if t == "obj" and isinstance(c.get("state"), dict) and c["state"].get("t") == "dict":
        return _plain(c["state"])
    if t == "list":
        return [_plain(x) for x in v]
    if t == "hole":
        return {"t": "undefined"}
    if t == "map" and all(k.get("t") != "rest" for k, _ in v):
        return {"t": "js_map", "v": [[_plain(k), _plain(x)] for k, x in v]}
    if t == "set":
        return {"t": "js_set", "v": [_plain(x) for x in v]}
    if t == "dict" and all(k.get("t") == "v" and isinstance(k.get("v"), str) and k["v"] != "t" for k, _ in v):
        return {k["v"]: _plain(x) for k, x in v if x.get("t") not in ("callable", "class")}
    raise _NotData


def _others(v, consts: list) -> list:
    """Other values for one place: its own kind first, then one of each other kind."""
    texts = [c for c in consts if isinstance(c, str)][:3]
    nums = [c for c in consts if isinstance(c, (int, float)) and not isinstance(c, bool)][:3]
    kinds = ["a", 1, True, None, ts_inputs.NONE, *([] if isinstance(v, list) else [[v]]), ["a", "b"], {"a": 1}]
    if isinstance(v, bool):
        own = [not v]
    elif isinstance(v, (int, float)):
        own = [*nums, v + 1, v - 1, 0, -v]
    elif isinstance(v, str):
        own = [*texts, "", v + "x", v[:-1]]
    elif isinstance(v, list):
        own = [[], v[:1], [*v, v[0]] if v else ["a"], [v]]
    else:
        own = []
    return [x for x in [*own, *kinds] if x != v or type(x) is not type(v)]


def _places(x, path=(), depth: int = 0) -> list[tuple]:
    out = [path] if path else []
    if depth < 3 and isinstance(x, list):
        out += [p for i, v in enumerate(x[:4]) for p in _places(v, (*path, i), depth + 1)]
    elif depth < 3 and isinstance(x, dict) and "t" not in x:
        out += [p for k, v in list(x.items())[:8] for p in _places(v, (*path, k), depth + 1)]
    return out


def _at(x, path):
    for k in path:
        x = x[k]
    return x


def _with(x, path, value):
    if not path:
        return value
    x = list(x) if isinstance(x, list) else dict(x)
    x[path[0]] = _with(x[path[0]], path[1:], value)
    return x


def varied(records: list[dict], consts: list) -> list[dict]:
    """Items for the Node runner: recorded calls with one value changed, a few places of each call at a time."""
    bases, seen = [], set()
    for r in sorted((r for r in records if r.get("args") and len(r["args"]) < MAX_BASE and not r.get("recv")), key=lambda r: len(r["args"])):
        try:
            args = _plain(json.loads(r["args"]))
        except (_NotData, ValueError, KeyError, TypeError):
            continue
        shape = re.sub(r'"(?:[^"\\]|\\.)*"(?!:)|-?\d[\d.e+-]*', "0", json.dumps(args, sort_keys=True))
        if shape not in seen and args:
            seen.add(shape)
            bases.append(args)
    step = max(1, len(bases) // MAX_BASES)
    queues = []
    for args in bases[::step][:MAX_BASES]:
        per_place = [[_with(args, p, v) for v in _others(_at(args, p), consts)] for p in _places(args)]
        queues.append([row[i] for i in range(max(map(len, per_place), default=0)) for row in per_place if i < len(row)])
    items, keys, i = [], set(), 0
    while len(items) < MAX_VARIED and any(i < len(q) for q in queues):
        for q in queues:
            key = json.dumps(q[i], sort_keys=True) if i < len(q) else None
            if key and key not in keys and len(items) < MAX_VARIED:
                keys.add(key)
                items.append({"id": len(items), "args": q[i], "source": "live-varied"})
        i += 1
    return items


def _vary(cfg, baseline_root, work_root, t, r, shape, records: list[dict], missed: list | None, end: float, later: list) -> None:
    """later: see `run`."""
    from runner import diff, js_shape, node_diff
    lines = [(t.source or "").split("\n")[ln - t.source_start] for a, b in t.old_gate for ln in range(a, b + 1)
             if 0 <= ln - t.source_start < len((t.source or "").split("\n"))]
    lines += [(t.new_source or "").split("\n")[ln - t.new_source_start] for a, b in t.new_gate for ln in range(a, b + 1)
              if 0 <= ln - t.new_source_start < len((t.new_source or "").split("\n"))]
    items = varied(records, ts_inputs.constants(lines))
    if not items:
        return
    gates = [[ln for a, b in g for ln in range(a, b + 1)] for g in (t.old_gate, t.new_gate)]
    res = node_diff.check(baseline_root, work_root, t.file, t.qualname, items, *gates,
                          sandbox=str(cfg.behavioral_diff.get("os_sandbox", "auto")), deadline=end, shape=shape)
    if res.status == "broken":
        return
    # A changed value is a guess: two different complaints about it are no news.
    found = [d for d in res.differences if not d["old"]["k"] == d["new"]["k"] == "raise"]
    r.live_varied = res.compared
    r.unended = r.unended or node_diff.unended_note(res, len(res.outcomes.get("new", [])))
    if found:
        for d in found:
            before, after = node_diff.pair_text(d["old"], d["new"], private=shape.unseen())
            r.differences.append({"call": node_diff.call_text(t, d["input"]), "before": before, "after": after, "source": "live-varied", "before_raw": d["old"],
                                  "after_raw": d["new"], "special": False, "noise": False, "args": [], "has_self": False,
                                  "state": d["old"].get("state") != d["new"].get("state")})
        r.differences.sort(key=lambda d: (d["before_raw"]["k"] != "return", d["after_raw"]["k"] != "return", len(d["call"])))
        r.status, r.reason = diff.DIFFERENT, ""
        r.inputs_compared += res.compared
        return
    for what, k in res.overlooked.items():
        r.overlooked[what] = r.overlooked.get(what, 0) + k
    _add_private(r, res.private, res.private_calls)
    if r.private:
        r.inputs_compared += res.compared
        r.status, r.reason = diff.UNTESTED, js_shape.private_reason(r.private, r.private_calls, r.inputs_compared)
        return
    kinds = Counter(o.get("k") for o in res.outcomes.get("new", []))
    r.inputs_compared += res.compared
    r.inputs_completed += kinds["return"]
    if missed and kinds["return"]:
        ran = {("old", ln) for ln in res.reached_old} | {("new", ln) for ln in res.reached_new}
        left = [m for m in missed if m is None or m not in ran]
        r.statements_reached += len(missed) - len(left)
        r.live_reached = r.statements_reached
        r.reach_note = node_diff.LOOSE_NOTE if res.unsure else r.reach_note
        if not left:
            r.status, r.reason, r.unreached_ranges = diff.DONE, "", []
        else:
            shown = [f"{m[0]} line {m[1]}" for m in left if m]
            r.reason = (f"inputs reached {r.statements_reached} of {r.statements_total} changed lines, calls from the project's own tests and "
                        f"variations of them included; {', '.join(shown[:4]) or 'a returned function'} never ran")
    if r.status == diff.DONE and not r.unended:
        # Only varied calls that gave a value: an invented one that both versions refuse would notice a bug by its error's text.
        later.append((r, items, replace(res, counted=[i for i in res.counted if res.outcomes["old_a"][i].get("k") == "return"]), gates[0]))


def _pair_up(old: dict, new: dict) -> None:
    """A nested function watched on one side is watched on the other too, when it is there."""
    for one, other in ((old, new), (new, old)):
        top = other[""].node
        seen: dict = {}
        places = {}
        for fn in _inner(top):
            p = _place(fn, top)
            seen[p] = seen.get(p, 0) + 1
            places[f"{p}#{seen[p]}"] = fn
        for place in list(one):
            if place and place not in other and place in places:
                other[place] = Unit(place, places[place])
