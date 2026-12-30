"""Tables in TS/JS code (object literals, arrays, Set, Map, and what is built from them) and the entries an edit changed.

An edit that changes only a table outside the function shows itself only on inputs that name a changed entry. `entries`
gives them for one function that reads the table: {"constant", "path": the entry's key, then the key or member inside its
value, "need": the part of the path an input must name (not what the function's own text names), "values": plain old and
new values at the end of the path, "near": unchanged keys or members, "show"}.

Read from the text, never run: constants, enums and spreads of the same file are followed, `Object.freeze/entries/
fromEntries/keys/assign` and `"a b".split(" ")` are understood. A key or member that is none of these (a call, a regular
expression, an imported name) is not an entry an input could name, and is left out. A table that itself comes out of any other
call or an expression is not read at all, so nothing is known of its entries: `def({...})`, a function called in place,
`cond ? {...} : {}`, `{...} || {}`, `.concat()`, `.map()`, `.filter()`, `JSON.parse()`."""
from __future__ import annotations

import json
import re
from itertools import zip_longest

from lang import typescript as T

MAX_DEPTH = 8
MAX_NEAR = 40
_WRAP = ("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression")
_LOOKUPS = ("get", "has", "includes", "indexOf", "lastIndexOf", "at", "hasOwnProperty")
_SEARCHES = (*_LOOKUPS, "find", "findIndex", "findLast", "some", "every", "filter")

# A value read from the text: ("v", plain value), ("x", text) for anything not understood, ("c", [items], ordered) for an
# array or Set, ("m", [(key, value)]) for an object, with True behind it for a Map (977 and "977" are two keys of a Map and one of an object).

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0", "\n": ""}


def _is_text(node) -> bool:
    return node.type == "string" or node.type == "template_string" and all(c.type != "template_substitution" for c in node.named_children)


def _string(raw: str) -> str:
    """What a string or template literal without parts holds."""
    def one(m):
        e = m.group(1)
        return chr(int(e.strip("ux{}"), 16)) if len(e) > 1 else _ESCAPES.get(e, e)
    out = re.sub(r"\\(u\{[0-9a-fA-F]{1,6}\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[\s\S])", one, raw[1:-1])
    return out.encode("utf-16", "surrogatepass").decode("utf-16", "surrogatepass")  # two halves are one character


def _number(raw: str):
    """The number a literal stands for, 2.0 as 2; None for a bigint."""
    raw = raw.replace("_", "")
    try:
        v = int(raw, 0) if re.match(r"0[xXoObB]", raw) else float(raw)
    except ValueError:
        return None
    return int(v) if abs(v) < 2 ** 53 and v == int(v) else v


def _shape(node) -> list | str:
    """Code that is compared but not understood, without what only its writing differs in: comments, types, quotes, a last
    comma, a semicolon at the end of a statement, parentheses around the one parameter of an arrow function."""
    t = node.type
    if _is_text(node):
        return json.dumps(_string(T.text(node)))
    if t == "number":
        return json.dumps(_number(T.text(node))) if _number(T.text(node)) is not None else T.text(node)
    if t == "property_identifier" and node.parent.type == "pair":
        return json.dumps(T.text(node))
    kids = [c for c in node.children if c.type != "comment" and not T._is_type(c)]
    if not kids or t in ("template_string", "regex"):
        return T.text(node)
    if t == "formal_parameters" and node.parent.type == "arrow_function" and len(kids) == 3 and \
            kids[1].type in ("identifier", "required_parameter") and (kids[1].child_count == 0 or not kids[1].child_by_field_name("value")):
        return _shape(kids[1].child_by_field_name("pattern") or kids[1])
    if kids[-1].type in (")", "]", "}") and len(kids) > 2 and kids[-2].type == "," and kids[-3].type not in (",", "["):
        del kids[-2]
    if t not in ("for_statement", "empty_statement"):
        kids = [c for c in kids if c.type != ";"]
    return [t, *(_shape(c) for c in kids)]


def _kids(node) -> list:
    return [c for c in node.named_children if c.type != "comment"] if node is not None else []


class Scope:
    """One version of a file: its tree and the values its module constants and enums hold."""

    def __init__(self, source: str, dialect: str):
        self.root = T.parse(source, dialect).root_node
        self.names: dict = {}
        self._held: dict = {}
        self.diffs: dict = {}  # {constant: _diff to the other version}, for the next function that reads it
        for n in self.root.named_children:
            n = n.child_by_field_name("declaration") or n if n.type == "export_statement" else n
            if n.type == "enum_declaration":
                self.names[T.text(n.child_by_field_name("name"))] = n
            for d in _kids(n) if n.type in ("lexical_declaration", "variable_declaration") else []:
                name, value = d.child_by_field_name("name"), d.child_by_field_name("value")
                if name is not None and name.type == "identifier" and value is not None:
                    self.names[T.text(name)] = value

    def constant(self, name: str) -> tuple:
        if name not in self._held:
            self._held[name] = self._name(name, 0)
        return self._held[name]

    def read(self, node, depth: int = 0) -> tuple:
        got = self._read(node, depth) if node is not None and depth <= MAX_DEPTH else None
        return got or ("x", json.dumps(_shape(node)) if node is not None else "")

    def _read(self, node, depth: int) -> tuple | None:
        from runner.ts_inputs import NONE, _NotLiteral, literal
        t, kids = node.type, _kids(node)

        def sub(n):
            return self.read(n, depth + 1)
        if t in _WRAP:
            return sub(kids[0]) if kids else None
        if t == "type_assertion":
            return sub(kids[-1])
        if t == "array":
            items: list = []
            for k in kids:
                if k.type != "spread_element":
                    items.append(sub(k))
                    continue
                got = sub(k.named_children[0])
                items += got[1] if got[0] == "c" else [("c", [a, b], True) for a, b in got[1]] if got[0] == "m" else [got]
            return ("c", items, True)
        if t == "object":
            pairs: dict = {}
            for k in kids:
                if k.type == "spread_element":
                    got = sub(k.named_children[0])
                    for key, v in got[1] if got[0] == "m" else [(got, got)]:
                        pairs[_key(key)] = (key, v)
                    continue
                name = k.child_by_field_name("key") or k.child_by_field_name("name") or k
                key = sub(name.named_children[0]) if name.type == "computed_property_name" else \
                    ("v", T.text(name)) if "identifier" in name.type else sub(name)
                value = self._name(T.text(k), depth) if k.type == "shorthand_property_identifier" else \
                    sub(k.child_by_field_name("value")) if k.type == "pair" else ("x", json.dumps(_shape(k)))
                pairs[_key(key)] = (key, value)
            return ("m", list(pairs.values()))
        if t == "new_expression":
            made, args = T.text(node.child_by_field_name("constructor")), _kids(node.child_by_field_name("arguments"))
            got = sub(args[0]) if args else ("c", [], True)
            if made in ("Set", "ReadonlySet"):
                return ("c", list({_id(x): x for x in got[1]}.values()), False) if got[0] == "c" else None
            pairs = _pairs(got, _id) if made == "Map" else None
            return None if pairs is None else ("m", pairs, True)
        if t == "call_expression":
            return self._call(node, sub)
        if t == "identifier" and T.text(node) != "undefined":
            return self._name(T.text(node), depth)
        if t in ("member_expression", "subscript_expression"):
            of, at = sub(node.child_by_field_name("object")), node.child_by_field_name("property") or node.child_by_field_name("index")
            key = ("v", T.text(at)) if t == "member_expression" else sub(at)
            return next((v for k, v in of[1] if _key(k) == _key(key)), None) if of[0] == "m" else None
        if _is_text(node):
            return ("v", _string(T.text(node)))
        if t == "number":
            return ("v", _number(T.text(node))) if _number(T.text(node)) is not None else None
        try:
            v = literal(node)
        except _NotLiteral:
            return None
        return ("x", "undefined") if v is NONE else ("v", v) if not isinstance(v, (list, dict)) else None

    def _name(self, name: str, depth: int) -> tuple:
        node = self.names.get(name)
        if node is None or node.type != "enum_declaration":
            return self.read(node, depth + 1) if node is not None else ("x", name)
        out, last = [], -1
        for k in _kids(node.child_by_field_name("body")):
            value = self.read(k.child_by_field_name("value"), depth + 1) if k.type == "enum_assignment" else \
                ("v", last + 1) if last is not None else ("x", T.text(k))
            last = value[1] if value[0] == "v" and isinstance(value[1], int) else None
            out.append((("v", T.text(k.child_by_field_name("name") or k).strip("\"'")), value))
        return ("m", out)

    def _call(self, node, sub) -> tuple | None:
        fn, args = node.child_by_field_name("function"), [sub(a) for a in _kids(node.child_by_field_name("arguments"))]
        name = re.sub(r"\s", "", T.text(fn))
        if name == "Object.create":
            return ("m", [])
        if not args or fn.type != "member_expression":
            return None
        first = args[0]
        if name == "Object.freeze":
            return first
        if name == "Object.fromEntries":
            pairs = _pairs(first, _key)
            return None if pairs is None else ("m", pairs)
        if name == "Object.assign" and all(a[0] == "m" for a in args):
            return ("m", list({_key(k): (k, v) for a in args for k, v in a[1]}.values()))
        if first[0] == "m" and name in ("Object.entries", "Object.keys", "Object.values"):
            first = ("m", [(("v", word(k[1])) if k[0] == "v" else k, v) for k, v in first[1]])
            return ("c", [{"entries": ("c", [k, v], True), "keys": k, "values": v}[name[7:]] for k, v in first[1]], True)
        text = sub(fn.child_by_field_name("object"))
        if T.text(fn.child_by_field_name("property")) == "split" and text[0] == first[0] == "v" and isinstance(text[1], str) \
                and isinstance(first[1], str) and first[1]:
            return ("c", [("v", x) for x in text[1].split(first[1])], True)
        return None


def _pairs(v: tuple, name) -> list | None:
    """The pairs of a list of [key, value] or of another table, one per `name` of a key."""
    if v[0] == "m":
        return list({name(k): (k, x) for k, x in v[1]}.values())
    if v[0] != "c" or any(x[0] != "c" or len(x[1]) != 2 for x in v[1]):
        return None
    return list({name(x[1][0]): (x[1][0], x[1][1]) for x in v[1]}.values())


def word(v) -> str:
    """A plain value as a key is compared: 404 and "404" name the same entry of an object."""
    return v if isinstance(v, str) else json.dumps(v)


def _key(v: tuple) -> str:
    return "v:" + word(v[1]) if v[0] == "v" else _id(v)


def _by_key(*tables: tuple):
    """{name of a key: (key, value)} of one table, or of two that are compared: by type only when all are Maps."""
    name = _id if all(len(t) > 2 for t in tables) else _key
    got = [{name(k): (k, v) for k, v in t[1]} for t in tables]
    return got if len(got) > 1 else got[0]


def _id(v: tuple) -> str:
    """Equal for equal values; the fields of an object and the members of a Set in any order."""
    if v[0] == "c":
        return ("[" if v[2] else "{") + ",".join(map(_id, v[1]) if v[2] else sorted(map(_id, v[1]))) + "]"
    if v[0] == "m":
        return "m" + ",".join(sorted(f"{k}={_id(x)}" for k, (_, x) in _by_key(v).items())) + "]"
    return v[0] + json.dumps(v[1])


def _same(a: tuple, b: tuple) -> bool:
    if a[0] == b[0] == "c":
        x, y = [_id(i) for i in a[1]], [_id(i) for i in b[1]]
        return x == y if a[2] and b[2] else set(x) == set(y)
    if a[0] == b[0] == "m":
        x, y = _by_key(a, b)
        return x.keys() == y.keys() and all(_same(x[k][1], y[k][1]) for k in x)
    return a[:2] == b[:2] and type(a[1]) is type(b[1])


def _leaves(v: tuple) -> list:
    return [x for part in v[1] for y in (part if v[0] == "m" else (part,)) for x in _leaves(y)] if v[0] in "cm" else [v]


def _members(items: list) -> list:
    """Changed members of a list or Set; a member that is a list or object goes by its first plain value (`{name: "x", ...}`)."""
    out = []
    for item in items:
        leaves = [x for k, v in item[1] for x in _leaves(v)] if item[0] == "m" else _leaves(item)
        if leaves and leaves[0][0] == "v":
            out.append(((leaves[0][1],), [x[1] for x in leaves[1:6] if x[0] == "v"]))
    return out


def _whole(v: tuple) -> list:
    """Every path into a value that was added or removed with its key."""
    if v[0] == "m":
        return [((k[1], *path), values) for k, sub in v[1] if k[0] == "v" for path, values in _whole(sub)] or [((), [])]
    return _members(v[1]) or [((), [])] if v[0] == "c" else [((), [v[1]] if v[0] == "v" else [])]


def _diff(old: tuple | None, new: tuple | None) -> list:
    """[(path, plain values at its end)] for what differs."""
    if old is None or new is None:
        return _whole(old or new)
    if _same(old, new):
        return []
    if old[0] == new[0] == "m":
        x, y = _by_key(old, new)
        return [((key[1], *path), values) for i, (key, _) in {**x, **y}.items() if key[0] == "v"
                for path, values in _diff(x[i][1] if i in x else None, y[i][1] if i in y else None)] or [((), [])]
    if old[0] == new[0] == "c":
        x, y = ({_id(i): i for i in side[1]} for side in (old, new))
        return _members([v for i, v in {**x, **y}.items() if i not in x or i not in y]) or [((), [])]
    return [((), [v[1] for v in (old, new) if v[0] == "v"])]


# ---------------------------------------------------------------- how a function reads a table

def _up(node):
    while node.parent is not None and node.parent.type in _WRAP:
        node = node.parent
    return node


def _is(a, b) -> bool:
    return a is not None and b is not None and (a.start_byte, a.end_byte) == (b.start_byte, b.end_byte)


def _use(node, scope: Scope, sym, static: set, kinds: set, depth: int = 0) -> None:
    """One place where a table stands: `static` gets the entries named there, `kinds` "key" (`X[k]`), "any" (another lookup
    or a loop), "given" (handed on or changed: whatever happens there), "position" (`indexOf`) or "size" (`X.size`: every
    entry has its part, whatever the input). A copy (`{...X}`, `const t = X`, the rest of a pattern) is followed."""
    node = _up(node)
    p = node.parent
    if p is None:
        return

    def follow(name) -> None:
        got = _uses(scope, sym, {T.text(name)}, depth=depth + 1) if name is not None and name.type == "identifier" and depth < 3 else (set(), set())
        static.update(got[0])
        kinds.update(got[1] if any(got) else {"given"})
    name = p.child_by_field_name("name")
    if p.type == "member_expression" and _is(p.child_by_field_name("object"), node):
        name, outer = T.text(p.child_by_field_name("property")), _up(p).parent
        if outer is None or outer.type != "call_expression" or not _is(outer.child_by_field_name("function"), _up(p)):
            kinds.add("size") if name in ("size", "length") else static.add(name)
            return
        args = _kids(outer.child_by_field_name("arguments"))
        key = scope.read(args[0]) if args else ("x", "")
        if name in _LOOKUPS and key[0] == "v":
            static.add(word(key[1]))
        else:
            kinds.add("key" if name == "at" else "any" if name in _SEARCHES else "given")
            if name in ("indexOf", "lastIndexOf", "findIndex"):
                kinds.add("position")
    elif p.type == "subscript_expression" and _is(p.child_by_field_name("object"), node):
        key = scope.read(p.child_by_field_name("index"))
        written = p.parent is not None and p.parent.type == "assignment_expression" and _is(p.parent.child_by_field_name("left"), p)
        static.add(word(key[1])) if key[0] == "v" else kinds.add("given" if written else "key")
    elif p.type == "spread_element" and p.parent is not None and p.parent.type == "object":
        _use(p.parent, scope, sym, static, kinds, depth)
    elif p.type == "variable_declarator" and name is not None and name.type == "identifier":
        follow(name)
    elif p.type == "variable_declarator" and name is not None and name.type == "object_pattern":
        for k in _kids(name):
            at = k.child_by_field_name("key") or k.child_by_field_name("left") or k
            if k.type == "rest_pattern":
                follow(k.named_children[0] if k.named_children else None)
            elif at.type == "computed_property_name":
                key = scope.read(at.named_children[0])
                static.add(word(key[1])) if key[0] == "v" else kinds.add("key")
            else:
                static.add(_string(T.text(at)) if at.type == "string" else T.text(at))
    else:
        looks = p.type == "for_in_statement" or p.type == "binary_expression" and T.text(p.child_by_field_name("operator")) == "in"
        kinds.add("any" if looks or p.type == "spread_element" else "given")


def _nodes(root, first: int, last: int):
    """The nodes that start on these lines, types left out, in source order."""
    stack = [root]
    while stack:
        n = stack.pop()
        if n.end_point[0] + 1 < first or n.start_point[0] + 1 > last or T._is_type(n):
            continue
        if n.start_point[0] + 1 >= first:
            yield n
        stack.extend(reversed(n.named_children))


def _uses(scope: Scope, sym, names: set, member: str = "", depth: int = 0) -> tuple[set, set]:
    """(entries named, kinds) of every place the function reads one of `names`, or `<name>.member` (`import * as name`)."""
    static: set = set()
    kinds: set = set()
    for n in _nodes(scope.root, sym.line_start, sym.line_end):
        if n.type not in ("identifier", "shorthand_property_identifier") or T.text(n) not in names:
            continue
        if n.parent.type == "variable_declarator" and _is(n.parent.child_by_field_name("name"), n):
            continue
        if member:
            if n.parent.type != "member_expression" or T.text(n.parent.child_by_field_name("property")) != member:
                continue
            n = n.parent
        _use(n, scope, sym, static, kinds, depth)
    return static, kinds


def _spelled(key: str, text: str) -> bool:
    """Does the code itself take `key` out of a value: `.key`, `["key"]`, `.get("key")`, `const { key } = ...`?"""
    k = re.escape(key)
    return re.search(rf"\.\s*{k}(?![\w$])|(?:\[|\.\s*get\()\s*[\"']{k}[\"']|\{{[^{{}}]*(?<![\w$]){k}(?![\w$])[^{{}}]*\}}\s*=(?![=>])", text) is not None


def _shown(k) -> str:
    w = word(k)
    return f"`{w[:40]}`" if w.isprintable() and w.strip() and "`" not in w else json.dumps(w[:40])


def _entries(label: str, old: tuple, new: tuple, static: set, kinds: set, texts: str, changed: list | None = None) -> list[dict]:
    if old[0] not in "cm" or new[0] not in "cm" or not (static or kinds):
        return []
    lists = old[0] == new[0] == "c"
    members = bool(kinds & {"any", "given"}) or kinds == {"size"} and not static
    rows = [(path, values, "") for path, values in (_diff(old, new) if changed is None else changed) if path] if not lists or members else []
    if lists and "position" in kinds and old[2] and new[2]:
        have = {word(path[0]) for path, _, _ in rows}
        moved = [v for pair in zip_longest(old[1], new[1]) if None in pair or _id(pair[0]) != _id(pair[1]) for v in pair if v]
        rows += [(path, values, "") for path, values in dict((word(p[0]), (p, v)) for p, v in _members(moved)).values()
                 if word(path[0]) not in have]
    if lists and ("key" in kinds or not members):  # read by position: `X[i]`, `X[0]`
        rows += [((i,), [v[1] for v in pair if v and v[0] == "v"], f"position {i}")
                 for i, pair in enumerate(zip_longest(old[1], new[1])) if None in pair or not _same(*pair)]
    keys = [[word(k[1]) for k, _ in side[1] if k[0] == "v"] if side[0] == "m" else [word(k[1]) for k in side[1] if k[0] == "v"] for side in (old, new)]
    touched = {word(path[0]) for path, _, _ in rows}
    kept = set(keys[1]) - touched
    near = [k for k in dict.fromkeys(keys[0]) if k in kept][:MAX_NEAR]
    looked_up = bool(kinds - {"size"})
    out = []
    for path, values, show in rows:
        named = word(path[0]) in static
        if not looked_up and not named and "size" not in kinds:
            continue  # the function reads other entries only
        inner = [k for k in path[1:] if not _spelled(word(k), texts)]
        need = [path[0], *inner] if looked_up else inner if named else []
        out.append({"constant": label, "path": list(path), "need": need, "values": values, "near": near,
                    "show": show or " with ".join(map(_shown, path))})
    return out


def of_constants(old: Scope, new: Scope, names: dict, readers: tuple, stars: set = frozenset()) -> list[dict]:
    """Changed entries of module constants for one function. names: {constant: its names where the function is}; readers:
    ((scope, symbol) before the edit, the same after it); stars: names of `import * as ...` that hold the constants."""
    out = []
    texts = "\n".join(sym.node_text for _, sym in readers)
    for constant, local in sorted(names.items()):
        static: set = set()
        kinds: set = set()
        for scope, sym in readers:
            for found in (_uses(scope, sym, set(local)), _uses(scope, sym, set(stars), constant) if stars else ((), ())):
                static |= set(found[0])
                kinds |= set(found[1])
        if constant not in old.diffs:
            old.diffs[constant] = _diff(old.constant(constant), new.constant(constant))
        out += _entries(constant, old.constant(constant), new.constant(constant), static, kinds, texts, old.diffs[constant])
    return out


def _local(scope: Scope, sym) -> tuple[dict, list]:
    """Tables written inside a function that something is looked up in: ({variable: (value, named, kinds)}, the unnamed ones)."""
    named: dict = {}
    loose = []
    for n in _nodes(scope.root, sym.line_start, sym.line_end):
        if n.type == "variable_declarator" and n.child_by_field_name("name").type == "identifier" and n.child_by_field_name("value") is not None:
            value = scope.read(n.child_by_field_name("value"))
            name = T.text(n.child_by_field_name("name"))
            if value[0] in "cm" and n.child_by_field_name("value").type != "identifier" and name not in scope.names:
                named[name] = (value, *_uses(scope, sym, {name}))
        elif n.type in ("array", "object", "new_expression"):
            top = _up(n)
            p = top.parent
            looked = p is not None and (p.type in ("member_expression", "subscript_expression") and _is(p.child_by_field_name("object"), top)
                                        or p.type == "variable_declarator" and p.child_by_field_name("name").type == "object_pattern"
                                        or p.type == "binary_expression" and T.text(p.child_by_field_name("operator")) == "in")
            value = scope.read(n) if looked else ("x", "")
            if value[0] in "cm":
                static: set = set()
                kinds: set = set()
                _use(n, scope, sym, static, kinds)
                loose.append((value, static, kinds, re.sub(r"\s+", " ", T.text(n))[:40]))
    return named, loose


def of_function(old: Scope, new: Scope, b, a) -> list[dict]:
    """Changed entries of the tables written inside an edited function."""
    (then, loose_then), (now, loose_now) = _local(old, b), _local(new, a)
    texts = b.node_text + "\n" + a.node_text
    out = []
    for name in then.keys() & now.keys():
        (x, s1, k1), (y, s2, k2) = then[name], now[name]
        if (k1 | k2) & {"key", "any"}:  # an object that is only built here and handed on is no table
            out += _entries(name, x, y, s1 | s2, k1 | k2, texts)
    for (x, s1, k1, _), (y, s2, k2, text) in zip(loose_then, loose_now) if len(loose_then) == len(loose_now) else []:
        if (k1 | k2) & {"key", "any"}:
            out += _entries(text, x, y, s1 | s2, k1 | k2, texts)
    return out
