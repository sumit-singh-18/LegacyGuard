"""Live replay for TypeScript/JavaScript (2026-12-23): judge an edit on the calls the project's own tests make.

The other inputs of the Node check are JSON, so a function that takes an object with methods, a callback or `unknown`, and a
factory whose changed line sits in the function it returns, stayed untested although the project's tests call them. Here
each tree's private copy (runner/js_tests.py) gets the edited file with recording code added around the edited functions,
the project's vitest, jest or node:test files run on OLD-A, OLD-B and NEW, and the recorded calls are paired by test, by
what went in and by occurrence. The rules follow runner/live.py. When nothing differs, recorded calls whose arguments are
plain data are made again in the ordinary Node check with one value changed (source "live-varied"); no planted bugs here.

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
FUNCS = (*T.FUNC_NODES, "method_definition")
ROOT_MARK = "__LG_ROOT__"
BLOCKED = "blocked"  # in place of a unit id (those hold a "|"): the recorder could not be started
GENERATORS = ("generator_function_declaration", "generator_function")


# ---------------------------------------------------------------- reading the edited function

@dataclass
class Unit:
    """A watched function: the edited one (key "") or one nested in it."""
    key: str
    node: object
    lines: dict = field(default_factory=dict)  # changed line -> the function's probe goes at its start


def _inner(node) -> list:
    """Every function nested in `node`, in source order."""
    out = []
    for c in node.children:
        if c.is_named and c.type in FUNCS:  # the keyword `function` has the same type as an unnamed function
            out.append(c)
        out += _inner(c)
    return out


def _depth(node) -> int:
    n = 0
    while node is not None:
        n += node.type in FUNCS
        node = node.parent
    return n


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


def _declared(node, kinds: tuple, into_functions: bool) -> set[str]:
    """Names that `var` (or let/const) declarations under `node` bind."""
    out: set = set()
    for c in node.children:
        if c.type in kinds:
            for d in c.named_children:
                if d.type == "variable_declarator":
                    out |= set(_bound(d.child_by_field_name("name")))
        if into_functions or c.type not in FUNCS:
            out |= _declared(c, kinds, into_functions)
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
    if body is not None and _declared(body, ("variable_declaration",), False) & set(_param_names(fn)):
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
    text = source.split("\n")
    for ln in changed:
        if not 1 <= ln <= len(text):
            continue
        starting = [nested[f.id] for f in _inner(top) if f.start_point[0] + 1 == ln]
        if not starting:
            col = len(text[ln - 1].encode()) - len(text[ln - 1].lstrip().encode())
            node = top.descendant_for_point_range((ln - 1, col), (ln - 1, col))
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
    params -= _declared(units[""].node, ("variable_declaration", "lexical_declaration"), True)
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


def _probe_edits(how: tuple, probe: str, deep: int) -> list[tuple]:
    """The edits (see `_edited`) that put `probe` at a place `_anchor` gave, all but ("start",)."""
    if how[0] == "before":
        return [(how[1].start_byte, 5, f"{probe}; ")]
    if how[0] == "into":
        return [(how[1].start_byte + 1, 5, f" {probe}; ")]
    if how[0] == "after":
        return [(how[1], 5, f" {probe}; ")]
    if how[0] == "wrap_statement":
        return [(how[1].start_byte, 4, f"{{ {probe}; "), (how[1].end_byte, -4 - deep, " }")]
    return [(how[1].start_byte, 6, f"({probe}, "), (how[1].end_byte, -6 - deep, ")")]


def _edited(data: bytes, edits: list[tuple]) -> str:
    """The text with each (byte, order at that byte, text to put there, bytes replaced) applied."""
    out, at = [], 0
    for pos, _, text, *cut in sorted(edits, key=lambda e: (e[0], e[1])):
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
    The project's compiler compiles what is put into the functions too, perhaps for ES5: no spread, no for-of, and no
    `arguments` inside the added arrow function (there TypeScript's ES5 output means the arrow's own)."""
    data = source.encode()
    edits: list[tuple] = []  # (byte, order at that byte, text, bytes replaced)
    lg = _prefix(source)
    for name, units, names, fresh in watched:
        for place, u in units.items():
            fn, body = u.node, u.node.child_by_field_name("body")
            deep = 10 * _depth(fn)  # at one byte, what an inner function closes comes first
            uid = json.dumps(f"{name}|{place}")
            head_probes = ""
            for ln in u.lines:
                how = _anchor(data, fn, ln)
                reads = [n for n in sorted(fresh) if _visible(fn, n)]
                values = ", {" + ", ".join(f"{json.dumps(n)}: {n}" for n in reads) + "}" if reads else ""
                probe = f"{lg}r$({json.dumps(f'{ln}|{place}')}{values})"
                if how[0] == "start":
                    head_probes += probe + ", "
                else:
                    edits += _probe_edits(how, probe, deep)
            is_async = "async " if any(c.type == "async" for c in fn.children) else ""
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
                start = (f" var arguments = {lg}a$;" if kind == "variable" else "") + start
                opening, closing = f"{kept} {'' if ctor else 'return '}{call}{{{start}", f"}}{after}); "
                if at == body.end_byte - 1:  # an empty body: both go to one byte, where closing comes first
                    edits.append((at, 1, opening + closing))
                else:
                    edits += [(at, 1, opening), (body.end_byte - 1, -1 - deep, closing)]
                for x in uses:
                    key = "arguments: " if x.type == "shorthand_property_identifier" else ""
                    edits.append((x.start_byte, 9, f"{key}{lg}a$", x.end_byte - x.start_byte))
            else:
                edits.append((body.start_byte, 1, f"{call}({head_probes}"))
                edits.append((body.end_byte, -1 - deep, "))"))
    code = _edited(data, edits)
    if T.has_errors(code, dialect) and not T.has_errors(source, dialect):
        return None
    tail = _tail().replace("__lg_", lg)
    first, rest = code.split("\n", 1) if code.startswith("#!") and "\n" in code else ("", code)
    return (first + "\n" if first else "") + ("" if dialect == "javascript" else "// @ts-nocheck\n") + rest + "\n;\n" + tail


# ---------------------------------------------------------------- the runs and the comparison

def _records(path: str, trees: list[str], copy: str) -> dict:
    """{unit id: {(file, test, digest, occurrence): record}}; the first record of a key stays (a file loaded twice).
    Under BLOCKED: why the recorder could not be started, when some test process refused it."""
    out: dict = {}
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            r = lg_codec.mask_folders(json.loads(line), trees, [copy])
            if "id" not in r:
                out[BLOCKED] = {BLOCKED: str(r[BLOCKED])}
                continue
            out.setdefault(r["id"], {}).setdefault((r["file"], r["test"], r["in"], r["n"]), r)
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


def compare(a: dict, b: dict, n: dict, shape=None) -> dict:
    """One watched function's calls in the three runs."""
    from runner import js_shape
    got = {"overlooked": {}, "private": {}, "private_calls": 0, "differences": [], "compared": 0, "returned": 0, "noisy": 0, "opaque": 0, "lines_old": set(), "lines_new": set(),
           "opaque_old": set(), "opaque_new": set(), "held": set(), "unread": 0, "partial": 0}
    seen: dict = {}
    for r in [*a.values(), *b.values()]:
        if r["in"] and not r.get("unread"):
            seen.setdefault((r["file"], r["test"], r["in"]), []).append(_outcome(r))
    for key, ra in a.items():
        rb, rn = b.get(key), n.get(key)
        if rb is None or rn is None:
            continue
        if not ra["in"] or any(r.get("unread") for r in (ra, rb, rn)):
            got["unread"] += 1
            continue
        oa, ob, on = _outcome(ra), _outcome(rb), _outcome(rn)
        if oa != ob or (oa != on and on in seen[key[:3]]):
            got["noisy"] += 1
            continue
        if oa != on:
            before = {**_before(rn), **_before(ra)}  # what a side left unchanged is None; both had the same before
            settled = js_shape.settle(*({**o, "state": {k: v or before.get(k) for k, v in o["state"].items()}} for o in (oa, on)), shape)
            if settled and settled.private:
                got["private"].update(dict.fromkeys(settled.private))
                got["private_calls"] += 1
                continue
            if settled:
                for what in settled.notes:
                    got["overlooked"][what] = got["overlooked"].get(what, 0) + 1
                on = oa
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
        got["lines_old"] |= set(ra["lines"])
        got["lines_new"] |= set(rn["lines"])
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
    never = sorted(fresh - total["held"])
    factory = total["nested"] and not r.reached_lines.get("new")
    if r.status != diff.UNTESTED or not total["returned"]:
        if r.status == diff.UNTESTED and total["noisy"] and not total["compared"] and not r.inputs_completed:
            r.reason = f"non-deterministic: the old code disagreed with itself on all {total['noisy']} calls the project's tests made"
        return None
    hit, missed, open_lines = 0, [], []
    for side, need in (("old", needs[0]), ("new", needs[1])):
        ran = total[f"lines_{side}"]
        for ln, places in need.items():
            # The other inputs' reach counts only for a line that no nested function starts on: they stop at the returned function.
            # Nor when some of those inputs never ran: then these calls have to show it alone.
            earlier = r.inputs_completed and not r.cut_off and places == [""] and ln in (r.reached_lines or {}).get(side, ())
            if earlier or all(f"{ln}|{p}" in ran for p in places):
                hit += 1
            else:
                missed.append(f"{side} line {ln}")
                open_lines.append((side, ln) if places == [""] else None)
    r.inputs_compared += total["compared"]
    r.inputs_completed += total["returned"]
    r.live_reached = hit
    r.statements_total, r.statements_reached = hit + len(missed), hit
    if total["noisy"] >= total["compared"]:
        r.reason = f"non-deterministic: old code disagreed with itself on {total['noisy']} of {total['noisy'] + total['compared']} calls the tests made"
    elif never and factory:
        r.reason = (f"the edit makes a returned function read {', '.join(f'`{n}`' for n in never)}, which was undefined in every "
                    "call the project's own tests made")
        r.unreached_chains = []
    elif missed:
        if not r.cut_off:
            r.reason = (f"inputs reached {hit} of {hit + len(missed)} changed lines, calls from the project's own tests included; "
                        f"{', '.join(missed[:4])} never ran" + node_diff.unread_note(total["unread"]))
        r.unreached_chains = []
        return open_lines
    else:
        r.status, r.reason, r.unreached_ranges, r.unreached_chains = diff.DONE, node_diff.PARTIAL_NOTE if total["partial"] else "", [], []
    return None


def run(cfg, baseline_root: str, work_root: str, targets: list, results: dict, left: float) -> None:
    """Changes `results` ({(file, qualname): Result}) in place for the edited functions that want it."""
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
            _one_file(cfg, baseline_root, work_root, file, mine, results, end)


def _one_file(cfg, baseline_root, work_root, file, mine, results, end) -> None:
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
                 "opaque_old": set(), "opaque_new": set(), "nested": 0, "held": set(), "unread": 0, "partial": 0}
        for place in old[0].keys() & new[0].keys():
            uid = f"{t.qualname}|{place}"
            got = compare(a.get(uid, {}), b.get(uid, {}), n.get(uid, {}), replace(shape, owner="") if place else shape)
            for what, k in got["overlooked"].items():
                total["overlooked"][what] = total["overlooked"].get(what, 0) + k
            total["private"].update(got["private"])
            r.live_calls += len(a.get(uid, {}))
            for k in ("compared", "returned", "noisy", "opaque", "private_calls", "unread", "partial"):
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
            _vary(cfg, baseline_root, work_root, t, r, shape, list(a.get(f"{t.qualname}|", {}).values()), missed, end)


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


def _vary(cfg, baseline_root, work_root, t, r, shape, records: list[dict], missed: list | None, end: float) -> None:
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
        if not left:
            r.status, r.reason, r.unreached_ranges = diff.DONE, "", []
        else:
            shown = [f"{m[0]} line {m[1]}" for m in left if m]
            r.reason = (f"inputs reached {r.statements_reached} of {r.statements_total} changed lines, calls from the project's own tests and "
                        f"variations of them included; {', '.join(shown[:4]) or 'a returned function'} never ran")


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
