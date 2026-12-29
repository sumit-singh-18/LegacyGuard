"""What an edit to a TS/JS file changes about how values look, not about what the code does. Guard side, reads text only.

A class or a private field gets another name, a class gets a field nobody has filled yet, a function hands a new optional
parameter on: every result then looks different although nothing a user of the code relies on changed. `read` finds those
four forms in the edit; `settle` says whether two outcomes differ in nothing else. What is overlooked is always named in the
result, and any other difference stands.

A private field that changed its kind of container (an array became a Map) is not overlooked: its contents cannot be
compared, so a call that changed it proves nothing either way."""
from __future__ import annotations

from dataclasses import dataclass, field

from lang import typescript as T

# Calls that store their arguments one by one: a new `undefined` there is one more element.
_STORES = {"push", "unshift", "splice", "concat", "of", "fill", "add", "set", "append", "call", "apply", "bind"}
_CONTAINERS = {"list", "dict", "set", "obj"}
_UNDEFINED = {"t": "undefined"}


@dataclass
class _Class:
    fields: dict = field(default_factory=dict)  # own field: (private, declaration text)
    methods: set = field(default_factory=set)
    base: str = ""


@dataclass
class Shape:
    classes: dict = field(default_factory=dict)  # new class name: old one
    renamed: dict = field(default_factory=dict)  # (old class name, new field): old field, private ones
    added: set = field(default_factory=set)      # (old class name, field) that only the new text has
    removed: set = field(default_factory=set)    # ... only the old text has
    stored: set = field(default_factory=set)     # (old class name, private field) whose declaration changed
    passed_on: tuple = ()                        # new optional parameters the edited function only hands on

    def __bool__(self) -> bool:
        return bool(self.classes or self.renamed or self.added or self.removed or self.stored or self.passed_on)


@dataclass
class Settled:
    notes: list  # what was overlooked, in words
    stored: list  # private fields that could not be compared and that the call changed (or may have)


# ---------------------------------------------------------------- reading the edit

def _classes(source: str, dialect: str) -> dict:
    """{class name: _Class} of the classes that have a name of their own; a name used twice is left out."""
    out: dict = {}
    twice = set()
    stack = [T.parse(source, dialect).root_node]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        name, body = (n.child_by_field_name(k) for k in ("name", "body")) if n.type in T.CLASS_NODES else (None, None)
        if name is None or body is None:
            continue
        c = _Class()
        for h in n.children:
            if h.type == "class_heritage":
                inner = next((x for x in h.children if x.type == "extends_clause"), h)
                c.base = next((T.text(x) for x in inner.children if x.type == "identifier"), "")
        for m in body.named_children:
            nm = m.child_by_field_name("name") or m.child_by_field_name("property")
            if nm is None:
                continue
            if m.type in ("public_field_definition", "field_definition"):
                if not any(x.type == "static" for x in m.children):
                    _own(c, T.text(nm), m)
            elif m.type == "method_definition":
                c.methods.add(T.text(nm))
                if T.text(nm) == "constructor":
                    for p in m.child_by_field_name("parameters").named_children:
                        if any(x.type in ("accessibility_modifier", "readonly") for x in p.children):
                            _own(c, T.text(p.child_by_field_name("pattern")), p)
        for a in _assigned(body):
            c.fields.setdefault(a, (a.startswith("_"), ""))
        if T.text(name) in out:
            twice.add(T.text(name))
        out[T.text(name)] = c
    return {k: v for k, v in out.items() if k not in twice}


def _own(c: _Class, name: str, node) -> None:
    private = name.startswith("_") or any(x.type == "accessibility_modifier" and T.text(x) == "private" for x in node.children)
    c.fields[name] = (private, " ".join(T.text(node).split()))


def _assigned(body) -> list[str]:
    """Names in `this.name = ...` inside a class, classes nested in it left out."""
    out, stack = [], list(body.children)
    while stack:
        n = stack.pop()
        if n.type in T.CLASS_NODES:
            continue
        stack.extend(n.children)
        left = n.child_by_field_name("left") if n.type == "assignment_expression" else None
        if left is not None and left.type == "member_expression" and T.text(left.child_by_field_name("object")) == "this":
            out.append(T.text(left.child_by_field_name("property")))
    return out


def _all_fields(name: str, classes: dict) -> dict:
    """The fields of a class and of its bases in the same file."""
    out, seen = {}, set()
    while name in classes and name not in seen:
        seen.add(name)
        out = {**classes[name].fields, **out}
        name = classes[name].base
    return out


def _compare_classes(shape: Shape, old: dict, new: dict) -> None:
    gone, come = [k for k in old if k not in new], [k for k in new if k not in old]

    def members(c):
        return {*c.fields, *c.methods}
    for n in come:
        same = [o for o in gone if members(old[o]) and members(old[o]) == members(new[n])]
        if len(same) == 1 and sum(members(new[x]) == members(new[n]) for x in come) == 1:
            shape.classes[n] = same[0]
    for n in new:
        o = shape.classes.get(n, n)
        if o not in old:
            continue
        before, after = _all_fields(o, old), _all_fields(n, new)
        lost, found = [f for f in before if f not in after], [f for f in after if f not in before]
        pairs = {g: f for f in lost for g in found if before[f][0] and f.lstrip("_") == g.lstrip("_")}
        rest = [f for f in lost if f not in pairs.values()], [g for g in found if g not in pairs]
        if len(rest[0]) == len(rest[1]) == 1 and before[rest[0][0]][0] and after[rest[1][0]][0]:
            pairs[rest[1][0]] = rest[0][0]
        shape.renamed.update({(o, g): f for g, f in pairs.items()})
        shape.added |= {(o, g) for g in found if g not in pairs}
        shape.removed |= {(o, f) for f in lost if f not in pairs.values()}
        shape.stored |= {(o, f) for f in before if before[f][0] and f in after and after[f][0] and before[f][1] != after[f][1]}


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
        for i, (old_src, new_src, dialect) in enumerate(files):
            if old_src is None or new_src is None or old_src == new_src:
                continue
            _compare_classes(shape, _classes(old_src, dialect), _classes(new_src, dialect))
            if qualname and not i:
                shape.passed_on = _passed_on(old_src, new_src, dialect, qualname)
    except Exception:  # noqa: BLE001 - nothing is overlooked then
        return Shape()
    return shape


# ---------------------------------------------------------------- comparing two outcomes

class _Walk:
    def __init__(self, shape: Shape, unchanged: set):
        self.shape, self.unchanged = shape, unchanged
        self.notes: dict = {}  # ordered, once each
        self.stored: dict = {}

    def alike(self, o, n, root: bool = False, top: bool = False) -> bool:
        """root: this value is what the function returned or was called on, so its own lists belong to the function."""
        if o == n:
            return True
        if not isinstance(o, dict) or not isinstance(n, dict) or o.get("t") != n.get("t"):
            return False
        t, a, b = o.get("t"), o.get("v"), n.get("v")
        if t == "obj":
            return self._class(o.get("cls"), n.get("cls")) and self._fields(o, n, root, top)
        if t == "class":
            return self._class(a, b)
        if t in ("list", "set") and isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(self.alike(x, y) for x, y in zip(a, b))
        if t == "dict" and isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(p[0] == q[0] and self.alike(p[1], q[1]) for p, q in zip(a, b))
        return False

    def _class(self, old, new) -> bool:
        if old == new:
            return True
        if self.shape.classes.get(new) != old:
            return False
        self.notes[f"class `{old}` is now called `{new}`"] = True
        return True

    def _fields(self, o, n, root: bool, top: bool) -> bool:
        cls = o.get("cls")
        x, y = o.get("state"), n.get("state")
        if not all(isinstance(s, dict) and s.get("t") == "dict" for s in (x, y)):
            return self.alike(x, y)
        old, new = _by_name(x), _by_name(y)
        if old is None or new is None:
            return False
        for name in [k for k in new if k not in old]:
            was = self.shape.renamed.get((cls, name))
            if was is not None and was in old and was not in new:
                new[was] = new.pop(name)
                self.notes[f"private field `{was}` of `{cls}` is now called `{name}`"] = True
            elif (cls, name) in self.shape.added and new[name] == _UNDEFINED:
                del new[name]
                self.notes[f"the new field `{name}` of `{cls}` was undefined"] = True
        for name in [k for k in old if k not in new and (cls, k) in self.shape.removed and old[k] == _UNDEFINED]:
            del old[name]
            self.notes[f"the removed field `{name}` of `{cls}` was undefined"] = True
        return old.keys() == new.keys() and all(self._value(cls, k, old[k], new[k], root, top) for k in old)

    def _value(self, cls, name, o, n, root: bool, top: bool) -> bool:
        kinds = {v.get("t") for v in (o, n) if isinstance(v, dict)}
        if (cls, name) in self.shape.stored and len(kinds) == 2 and kinds <= _CONTAINERS:
            if not (top and name in self.unchanged):
                self.stored[f"`{name}` of `{cls}`"] = True
            else:
                self.notes[f"private field `{name}` of `{cls}` is stored differently now; what it held was not compared"] = True
            return True
        if self.shape.passed_on and not root and kinds == {"list"}:
            a, b = o.get("v"), n.get("v")
            k = len(b) - len(a)
            if 0 < k <= len(self.shape.passed_on) and all(x == _UNDEFINED for x in b[len(a):]):
                names = ", ".join(f"`{p}`" for p in self.shape.passed_on)
                self.notes[f"the new parameter {names} was handed on as undefined, so `{name}` of `{cls}` holds it"] = True
                return all(self.alike(x, y) for x, y in zip(a, b))
        return self.alike(o, n)


def _by_name(state: dict) -> dict | None:
    """{field name or key text: value}; None when a key is no plain string or symbol."""
    out = {}
    for pair in state.get("v") or []:
        key = pair[0]
        if not isinstance(key, dict) or not isinstance(key.get("v"), str):
            return None
        out[key["v"] if key.get("t") == "v" else f"{key.get('t')} {key['v']}"] = pair[1]
    return out


def _self_before(args_canon) -> dict | None:
    """The receiver before the call, from the runner's `args_canon` ({args, self} for a method)."""
    if not isinstance(args_canon, dict) or args_canon.get("t") != "dict":
        return None
    return next((v for k, v in args_canon.get("v") or [] if isinstance(k, dict) and k.get("v") == "self"), None)


def _untouched(before, after) -> set:
    """Names of the receiver's fields the call left as they were."""
    if not all(isinstance(s, dict) and isinstance(s.get("state"), dict) and s["state"].get("t") == "dict" for s in (before, after)):
        return set()
    x, y = _by_name(before["state"]), _by_name(after["state"])
    return {k for k in x if k in y and x[k] == y[k]} if x is not None and y is not None else set()


def settle(old: dict, new: dict, shape: Shape | None, before: tuple = (None, None)) -> Settled | None:
    """None: the outcomes differ in something the edit's form does not explain. before: `args_canon` of the two calls."""
    if not shape or old.get("k") != new.get("k") or old.get("type") != new.get("type") or old.get("then") != new.get("then"):
        return None
    a, b = old.get("state") or {}, new.get("state") or {}
    if any(bool(a.get(k)) != bool(b.get(k)) for k in ("args", "self")):
        return None
    left, right = (_untouched(_self_before(c), s.get("self")) for c, s in zip(before, (a, b)))
    walk = _Walk(shape, left & right)
    same = walk.alike(old.get("v"), new.get("v"), root=True) if old.get("k") == "return" else old.get("v") == new.get("v")
    if not (same and walk.alike(a.get("args"), b.get("args")) and walk.alike(a.get("self"), b.get("self"), root=True, top=True)):
        return None
    return Settled(list(walk.notes), list(walk.stored))


def stored_reason(names: list) -> str:
    return (f"the edit changed how {', '.join(names[:3])} is stored, and the calls changed what is in it: "
            "the contents before and after the edit cannot be compared")
