"""What an edit to a TS/JS file changes about how values look, not about what the code does. Guard side, reads text only.

`read` takes from the texts before and after the edit which fields of which classes are private, and four forms after which
results look different although they are the same: a class or a private field has another name, a class has a new or removed
field that is undefined, a function hands a new optional parameter on. `settle` compares two outcomes by that:
- they differ in something a user of the code can see: a difference, whatever else there is;
- they differ in one of the four forms only: the same, and what was overlooked is named;
- they differ in private fields only: no verdict. Private state counts only through what a user of the class can see, now or
  in a later call, so such a call shows neither a change nor that nothing changed, and the fields are named.

Private: declared `private`, `#x`, or a name that starts with an underscore and is not declared `protected`; in both texts
when both have the field. All else is visible, also every field of a class whose text was not read, and two kinds of private
field: one that a public getter or method just returns, and what is public in an object that was handed to the constructor (a
listener, a list to fill), since the caller still holds it.

Not known, so such a call is "private only" although somebody could see it: a getter that does more than return the field (a
copy, a joined text), an object handed over by another method than the constructor or through a variable of its own. Classes are
told apart by name: one in a package that is called like a class that was read is taken for that one."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

from lang import typescript as T

# Calls that store their arguments one by one: a new `undefined` there is one more element.
_STORES = {"push", "unshift", "splice", "concat", "of", "fill", "add", "set", "append", "call", "apply", "bind"}
_UNDEFINED = {"t": "undefined"}
_NO_FIELDS = {"t": "dict", "v": []}
DECLARED, MARKED, VISIBLE = "private field", "field marked private by its underscore", ""  # how a field is private, in words


@dataclass
class _Class:
    fields: dict = field(default_factory=dict)  # declared field: how it is private
    assigned: set = field(default_factory=set)  # fields the class assigns, declared or not
    held: set = field(default_factory=set)      # fields the constructor sets to one of its parameters as it is
    shown: set = field(default_factory=set)     # fields that a public getter or method without parameters just returns
    methods: set = field(default_factory=set)
    base: str = ""


@dataclass
class Shape:
    classes: dict = field(default_factory=dict)  # new class name: old one
    renamed: dict = field(default_factory=dict)  # (old class name, new field): (old field, how it was private)
    added: set = field(default_factory=set)      # (old class name, field) that only the new text has
    removed: set = field(default_factory=set)    # ... only the old text has
    private: dict = field(default_factory=dict)  # (old class name, field): how it is private in every text that has it
    held: set = field(default_factory=set)       # (old class name, field) that keeps what the constructor was given
    shown: set = field(default_factory=set)      # (old class name, field) that a public getter or method returns
    known: set = field(default_factory=set)      # old names of the classes that both texts have
    passed_on: tuple = ()                        # new optional parameters the edited function only hands on
    owner: str = ""                              # class of the method that is called: `this` is one, also under another name
    made: bool = False                           # ... and so is the result, when that method is the constructor

    def __bool__(self) -> bool:
        return any(vars(self).values())

    def unseen(self) -> set:
        """The private fields with nothing in them that somebody outside may hold."""
        return self.private.keys() - self.held - self.shown


@dataclass
class Settled:
    notes: list  # what was overlooked, in words
    private: list  # private fields that differ, when nothing else does: the call is no evidence either way


# ---------------------------------------------------------------- reading the edit

@lru_cache(maxsize=128)
def _classes(source: str, dialect: str) -> list:
    """(name, _Class) of the classes that have a name of their own."""
    from runner import js_live
    out = []
    stack = [T.parse(source, dialect).root_node]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        name, body = (n.child_by_field_name(k) for k in ("name", "body")) if n.type in T.CLASS_NODES else (None, None)
        if name is None or body is None:
            continue
        c = _Class(assigned={f for f, _ in _assigned(body)})
        for x in [x for h in n.children if h.type == "class_heritage" for x in h.named_children]:
            if x.type not in ("implements_clause", "comment"):  # JavaScript has no node for `extends` and its class
                c.base = T.text(x.named_children[0] if x.type == "extends_clause" else x)
        for m in body.named_children:
            nm = m.child_by_field_name("name") or m.child_by_field_name("property")
            if nm is None:
                continue
            if m.type in ("public_field_definition", "field_definition"):
                if not any(x.type == "static" for x in m.children):
                    c.fields[T.text(nm)] = _privacy(T.text(nm), m)
            elif m.type == "method_definition":
                c.methods.add(T.text(nm))
                if not _privacy(T.text(nm), m) and not m.child_by_field_name("parameters").named_children:
                    code = [x for x in m.child_by_field_name("body").named_children if x.type != "comment"]
                    if len(code) == 1 and code[0].type == "return_statement":
                        c.shown |= {_of_this(x) for value in code[0].named_children for x in _values(value)}
                if T.text(nm) == "constructor":
                    params = {T.text(p.child_by_field_name("pattern") or p): p for p in m.child_by_field_name("parameters").named_children}
                    own = {k: p for k, p in params.items() if any(x.type in ("accessibility_modifier", "readonly") for x in p.children)}
                    c.fields.update({k: _privacy(k, p) for k, p in own.items()})
                    given = set(js_live._param_names(m))
                    c.held = {*own, *(f for f, value in _assigned(m) if any(_root(x) in given for x in _values(value)))}
        out.append((T.text(name), c))
    return out


def _privacy(name: str, node) -> str:
    said = {T.text(x) for x in node.children if x.type == "accessibility_modifier"}
    if "private" in said or name.startswith("#"):
        return DECLARED
    return MARKED if name.startswith("_") and "protected" not in said else VISIBLE


def _assigned(body) -> list[tuple]:
    """(name, value) of each `this.name = value` inside a class, classes nested in it left out."""
    out, stack = [], list(body.children)
    while stack:
        n = stack.pop()
        if n.type in T.CLASS_NODES:
            continue
        stack.extend(n.children)
        left = n.child_by_field_name("left") if n.type == "assignment_expression" else None
        if _of_this(left):
            out.append((_of_this(left), n.child_by_field_name("right")))
    return out


def _values(node) -> list:
    """The expressions whose value `node` may have: read through parentheses, type casts, `a ?? b`, `a || b`, `a && b` and `c ? a : b`."""
    if node.type in ("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression", "type_assertion"):
        inner = [c for c in node.named_children if c.type != "comment"]
        return _values(inner[-1 if node.type == "type_assertion" else 0])
    if node.type == "binary_expression" and T.text(node.child_by_field_name("operator")) in ("??", "||", "&&"):
        return _values(node.child_by_field_name("left")) + _values(node.child_by_field_name("right"))
    if node.type == "ternary_expression":
        return _values(node.child_by_field_name("consequence")) + _values(node.child_by_field_name("alternative"))
    return [node]


def _root(node) -> str:
    """"a" for the expressions `a`, `a.b` and `a?.b.c`, else ""."""
    while node.type == "member_expression":
        node = node.child_by_field_name("object")
    return T.text(node) if node.type == "identifier" else ""


def _of_this(node) -> str:
    """"x" for the expression `this.x`, else ""."""
    if node is None or node.type != "member_expression" or T.text(node.child_by_field_name("object")) != "this":
        return ""
    return T.text(node.child_by_field_name("property"))


def _by_class(texts: list) -> dict:
    """{class name: _Class} over all (text, dialect); None for a name that two classes have."""
    out: dict = {}
    for source, dialect in texts:
        for name, c in _classes(source, dialect) if source else ():
            out[name] = None if name in out else c
    return out


def _whole(name: str, classes: dict) -> _Class:
    """A class with what it has from its bases. `#x` is left out, since no value shows it. A field that is only assigned may be
    declared `protected` in a base that was not read: visible then."""
    out, seen = _Class(), set()
    while classes.get(name) and name not in seen:
        seen.add(name)
        c = classes[name]
        out.fields.update({f: how and out.fields.get(f, how) for f, how in c.fields.items()})
        out.assigned |= c.assigned
        out.held |= c.held
        out.shown |= c.shown
        name = c.base
    loose = {f: MARKED if f.startswith("_") and not name else VISIBLE for f in out.assigned}
    out.fields = {f: how for f, how in {**loose, **out.fields}.items() if not f.startswith("#")}
    return out


def _compare_classes(shape: Shape, old: dict, new: dict) -> None:
    gone, come = [k for k, c in old.items() if c and k not in new], [k for k, c in new.items() if c and k not in old]

    def members(c):
        return {*c.fields, *c.assigned, *c.methods}
    for n in come:
        same = [o for o in gone if members(old[o]) and members(old[o]) == members(new[n])]
        if len(same) == 1 and sum(members(new[x]) == members(new[n]) for x in come) == 1:
            shape.classes[n] = same[0]
    for n in new:
        o = shape.classes.get(n, n)
        if not new[n] or not old.get(o):
            continue
        shape.known.add(o)
        before, after = _whole(o, old), _whole(n, new)
        lost, found = ({f: how for f, how in x.fields.items() if f not in y.fields} for x, y in ((before, after), (after, before)))
        pairs = {g: f for f in lost for g in found if lost[f] and f.lstrip("_") == g.lstrip("_")}
        rest = [f for f in lost if f not in pairs.values()], [g for g in found if g not in pairs]
        if len(rest[0]) == len(rest[1]) == 1 and lost[rest[0][0]] and found[rest[1][0]]:
            pairs[rest[1][0]] = rest[0][0]
        shape.renamed.update({(o, g): (f, lost[f]) for g, f in pairs.items()})
        shape.added |= {(o, g) for g in found if g not in pairs}
        shape.removed |= {(o, f) for f in lost if f not in pairs.values()}
        now = {f: g for g, f in pairs.items()}
        for f in {**before.fields, **after.fields}:
            g = now.get(f, f)
            how = {side.fields[x] for side, x in ((before, f), (after, g)) if x in side.fields}
            if VISIBLE not in how:
                shape.private[o, f] = MARKED if MARKED in how else DECLARED
            if f in before.held and g in after.held:
                shape.held.add((o, f))
            if f in before.shown or g in after.shown:
                shape.shown.add((o, f))


def _function(source: str, dialect: str, qualname: str):
    """The function's own node (with the parameters), or None."""
    sym = next((s for s in T.extract(source, dialect)[0] if s.qualname == qualname), None)
    node = T._node_at(source, sym.line_start, dialect) if sym else None
    stack = [node] if node is not None else []
    while stack:
        n = stack.pop(0)
        if n.child_by_field_name("parameters") is not None:
            return n
        stack.extend(n.children)
    return None


def _run_tokens(node, leave_out: set) -> list[str]:
    """The code that runs, as words, without the given nodes and without the commas that end a list."""
    out: list[str] = []

    def walk(n):
        if n.id in leave_out or n.type == "comment" or T._is_type(n):
            return
        if n.child_count == 0 or n.type in ("string", "template_string"):
            if T.text(n) == ")":
                while out and out[-1] == ",":
                    out.pop()
            out.append(T.text(n))
            return
        for c in n.children:
            walk(c)
    walk(node)
    return out


def _passed_on(old_src: str, new_src: str, dialect: str, qualname: str) -> tuple:
    """Names of optional parameters added at the end when all the edit does with them is hand them on as last arguments."""
    old, new = _function(old_src, dialect, qualname), _function(new_src, dialect, qualname)
    if old is None or new is None:
        return ()
    had, has = T.params_of(old), T.params_of(new)
    extra = has[len(had):]
    if not extra or [p["name"] for p in has[:len(had)]] != [p["name"] for p in had] \
            or any(p["default"] is not None or p["name"].startswith((".", "{", "[")) for p in extra):
        return ()
    names = {p["name"] for p in extra}
    leave_out = {p.id for p in new.child_by_field_name("parameters").named_children if p.type != "comment"
                 and T.text(p.child_by_field_name("pattern") or p) in names}
    handed = False
    stack = [new]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        if n.type != "arguments":
            continue
        callee = n.parent.child_by_field_name("function") or n.parent.child_by_field_name("constructor")
        prop = callee.child_by_field_name("property") if callee is not None and callee.type == "member_expression" else callee
        if prop is None or T.text(prop) in _STORES:
            continue
        for a in reversed([a for a in n.named_children if a.type != "comment"]):
            if a.type != "identifier" or T.text(a) not in names:
                break
            leave_out.add(a.id)
            handed = True
    return tuple(p["name"] for p in extra) if handed and _run_tokens(old, set()) == _run_tokens(new, leave_out) else ()


def read(files: list[tuple[str | None, str | None, str]], qualname: str = "") -> Shape:
    """files: (text before, text after, dialect): the target's own file first, then others whose classes it may meet.
    qualname: the edited function, for the parameters it hands on ('' for a caller)."""
    shape = Shape()
    try:
        _compare_classes(shape, *(_by_class([(f[side], f[2]) for f in files]) for side in (0, 1)))
        if qualname and files and files[0][0] and files[0][1]:
            shape.passed_on = _passed_on(*files[0], qualname)
    except Exception:  # noqa: BLE001 - nothing is overlooked then
        return Shape()
    return shape


# ---------------------------------------------------------------- comparing two outcomes

class _Walk:
    def __init__(self, shape: Shape):
        self.shape = shape
        self.notes: dict = {}    # what was overlooked; ordered, once each
        self.private: dict = {}  # private fields that differ

    def outcome(self, o: dict, n: dict) -> bool:
        """Two results of a call: {"k", "v", "type"?, "then"? (the result of calling the returned function)}."""
        if any(o.get(k) != n.get(k) for k in ("k", "type")) or bool(o.get("then")) != bool(n.get("then")):
            return False
        if o.get("k") != "return":
            a, b = ({**x, "cls": x.get("ctor") or x.get("type"), "own": x.get("own") or _NO_FIELDS} for x in (o, n))
            return a["v"] == b["v"] and self._class(a["cls"], b["cls"]) and self._own_fields(a, b, "own")
        made = self.shape.owner if self.shape.made else ""
        return self.alike(o.get("v"), n.get("v"), root=True, owner=made) and (not o.get("then") or self.outcome(o["then"], n["then"]))

    def alike(self, o, n, root: bool = False, owner: str = "") -> bool:
        """The same in all that is visible. root: this value is what the function returned or was called on, so its own
        lists belong to the function. owner: a class it is known to be of."""
        if o == n:
            return True
        if not isinstance(o, dict) or not isinstance(n, dict) or o.get("t") != n.get("t"):
            return False
        t, a, b = o.get("t"), o.get("v"), n.get("v")
        if t == "obj":
            return self._class(o.get("cls"), n.get("cls")) and self._fields(o, n, root, owner)
        if t == "class":
            return self._class(a, b)
        if not self._class(o.get("cls") or t, n.get("cls") or t):
            return False
        if t == "error":
            a, b = ({**x, "cls": x.get("ctor") or x.get("cls")} for x in (o, n))
            return o.get("v") == n.get("v") and self._class(a["cls"], b["cls"]) and self._own_fields(a, b, "state")
        if not self._own_fields(o, n, "own"):
            return False
        if a == b:
            return True
        if not isinstance(a, list) or not isinstance(b, list) or len(a) != len(b):
            return False
        if t == "list":
            return all(self.alike(x, y) for x, y in zip(a, b))
        if t in ("dict", "map"):
            return all(p[0] == q[0] and self.alike(p[1], q[1]) for p, q in zip(a, b))
        return t == "set" and self._members([x for x in a if x not in b], [y for y in b if y not in a])

    def _own_fields(self, o, n, key: str) -> bool:
        """The fields an error, a list, a Map ... has besides its contents; without any there is no entry for them."""
        x, y = ({"cls": o.get("cls"), "state": e.get(key) or _NO_FIELDS} for e in (o, n))
        return x == y or self._fields(x, y, False, "")

    def _members(self, a: list, b: list) -> bool:
        """Of two sets: their order comes from the members' whole text, private state included."""
        for x in a:
            at = next((i for i, y in enumerate(b) if self._try(lambda w: w.alike(x, y))), None)
            if at is None:
                return False
            b.pop(at)
        return not b

    def _try(self, compare) -> bool:
        """What a comparison that fails had noted on its way does not count."""
        inner = _Walk(self.shape)
        same = compare(inner)
        if same:
            self.notes.update(inner.notes)
            self.private.update(inner.private)
        return same

    def _class(self, old, new) -> bool:
        if old == new:
            return True
        if self.shape.classes.get(new) != old:
            return False
        self.notes[f"class `{old}` is now called `{new}`"] = True
        return True

    def _fields(self, o, n, root: bool, owner: str) -> bool:
        cls = owner if owner and o.get("cls") not in self.shape.known else o.get("cls")
        x, y = o.get("state"), n.get("state")
        if not all(isinstance(s, dict) and s.get("t") == "dict" for s in (x, y)):
            return self.alike(x, y)
        old, new = _by_name(x), _by_name(y)
        if old is None or new is None:
            return False
        now = {}
        for name in [k for k in new if k not in old]:
            was, how = self.shape.renamed.get((cls, name), (None, ""))
            if was in old and was not in new:
                new[was] = new.pop(name)
                now[was] = name
                self.notes[f"{how} `{was}` of `{cls}` is now called `{name}`"] = True
            elif (cls, name) in self.shape.added and new[name] == _UNDEFINED:
                del new[name]
                self.notes[f"the new field `{name}` of `{cls}` was undefined"] = True
        for name in [k for k in old if k not in new and (cls, k) in self.shape.removed and old[k] == _UNDEFINED]:
            del old[name]
            self.notes[f"the removed field `{name}` of `{cls}` was undefined"] = True
        return all(self._field(cls, k, now.get(k, k), old, new, root) for k in {**old, **new})

    def _field(self, cls, name, now, old: dict, new: dict, root: bool) -> bool:
        if name in old and name in new and self._try(lambda w: w._value(cls, name, old[name], new[name], root)):
            return True
        kind = _kind(old.get(name))
        if (cls, name) in self.shape.shown or (cls, name) in self.shape.held and kind and kind == _kind(new.get(name)):
            return False  # read through the class, or by whoever made the object and still holds what it keeps
        how = self.shape.private.get((cls, name))
        if how:
            self.private[f"`{now}` of `{cls}`" + (" marked private by its underscore" if how == MARKED else "")] = True
        return bool(how)

    def _value(self, cls, name, o, n, root: bool) -> bool:
        if self.shape.passed_on and not root and all(isinstance(v, dict) and v.get("t") == "list" for v in (o, n)):
            a, b = o.get("v"), n.get("v")
            k = len(b) - len(a)
            if 0 < k <= len(self.shape.passed_on) and all(x == _UNDEFINED for x in b[len(a):]):
                names = ", ".join(f"`{p}`" for p in self.shape.passed_on)
                self.notes[f"the new parameter {names} was handed on as undefined, so `{name}` of `{cls}` holds it"] = True
                return all(self.alike(x, y) for x, y in zip(a, b))
        return self.alike(o, n)


def _kind(c) -> str:
    """The kind of a value that has contents, "" for any other."""
    return c.get("cls") or c["t"] if isinstance(c, dict) and c.get("t") in ("obj", "list", "dict", "map", "set", "typed", "buffer") else ""


def _by_name(state: dict) -> dict | None:
    """{field name or key text: value}; None when a key is no plain string or symbol."""
    out = {}
    for pair in state.get("v") or []:
        key = pair[0]
        if not isinstance(key, dict) or not isinstance(key.get("v"), str):
            return None
        out[key["v"] if key.get("t") == "v" else f"{key.get('t')} {key['v']}"] = pair[1]
    return out


def settle(old: dict, new: dict, shape: Shape | None) -> Settled | None:
    """None: the outcomes differ in something a user of the code can see (or that was not read)."""
    if not shape:
        return None
    walk = _Walk(shape)
    a, b = old.get("state") or {}, new.get("state") or {}
    same = walk.outcome(old, new) and walk.alike(a.get("args") or None, b.get("args") or None) \
        and walk.alike(a.get("self") or None, b.get("self") or None, root=True, owner=shape.owner)
    return Settled(list(walk.notes), list(walk.private)) if same else None


def private_reason(names: list, calls: int, same: int) -> str:
    """names: the private fields that differ, in `calls` calls; same: how many others showed no difference."""
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return (f"only private state differs after the edit ({', '.join(names[:3])}{more}); the result, the arguments and the public fields were the same in "
            f"{calls} call{'s' if calls != 1 else ''}" + (f", and {same} more showed no difference" if same else ""))
