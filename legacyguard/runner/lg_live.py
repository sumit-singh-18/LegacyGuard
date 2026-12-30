"""pytest plugin: observe the edited functions while the project's own tests run them (live replay, 2026-12-16).

Every other input source of the guard is data: it is encoded, sent to a worker and rebuilt. An object that cannot make
that trip (a form, a graph, a URL map, a command with options) left its function untested, although the project's own
tests build it. Here nothing is rebuilt. The tests run in the old and in the new tree, and each call into an edited
function is recorded where it happens: a digest of what went in, what came out, what the call left behind, and the
changed lines it ran.

In "vary" mode the process forks at a recorded call. The child owns a copy of the live objects, changes one value, makes
the call and reports; the test itself goes on in the parent as if nothing had happened.

Runs in the target interpreter. Standard library, lg_codec and lg_worker only. Any failure inside the plugin loses a
record, never a test.
"""
from __future__ import annotations

import _thread
import copy
import dis
import gc
import hashlib
import inspect
import io
import itertools
import json
import os
import random
import re
import select
import signal
import sys
import tempfile
import threading
import time
import types

import lg_codec
import lg_scope
import lg_worker

CFG: dict = {}
MAX_NODES = 1500           # containers read for one snapshot; a larger object is read less deep instead
DEPTHS = (6, 3, 1)
MAX_OUTCOME = 40000        # characters of one stored outcome; a longer one is kept as its digest
CALLS_PER_TEST = 40        # calls of one function considered per test
DISTINCT_PER_TEST = 12     # distinct ones kept per test
CALLS_PER_KEY = 1500
KEPT_PER_KEY = 400
READ_NODES = 400000        # containers read for one function over the whole run; a count, so every run stops at the same call
READ_PER_TEST = 12000      # and within one test, so that the first tests do not use it all up
BANK_PER_SLOT = 8
VARIANTS_PER_BASE = 48
LEAF_VARIANTS = 32         # more, of values inside the arguments
MAX_LEAVES = 24
LEAF_NODES = 200
MAX_SWAPPED = 16           # longest text an edit's regex is tried on: this runs in the test process, which nothing interrupts
SLOW_FORK_S = 0.25         # a repeated call slower than this gives its place to a spare one
VARIANT_S = 1.0
_VARARGS, _VARKW = 0x04, 0x08
_GEN = inspect.CO_GENERATOR | inspect.CO_ASYNC_GENERATOR
_RETURNS = {op for name, op in dis.opmap.items() if name in ("RETURN_VALUE", "RETURN_CONST")}
_YIELDS = {op for name, op in dis.opmap.items() if name in ("YIELD_VALUE", "YIELD_FROM", "SEND", "RESUME", "AWAIT")}

_clock = time.monotonic    # taken before any test fakes the clock
_fork, _exit, _kill, _waitpid = getattr(os, "fork", None), os._exit, os.kill, getattr(os, "waitpid", None)
_select = select.select
STATE: dict = {"test": "", "deadline": 0.0, "stopped": False, "tests": 0}
_codes: dict = {}
_known: dict = {}
_real: dict = {}
RECORDS: dict = {}
_local = threading.local()


class _TooBig(Exception):
    pass


class _Path(frozenset):
    """The `seen` set lg_codec.canon passes down, counting how many containers one snapshot has read."""
    def __new__(cls, items=(), count=None):
        self = super().__new__(cls, items)
        self.count = count if count is not None else [0]
        return self

    def __or__(self, other):
        self.count[0] += 1
        if self.count[0] > MAX_NODES:
            raise _TooBig()
        return _Path(frozenset.__or__(self, other), self.count)


READ = [0]


def snap(value, inside: str = "all") -> tuple:
    """(canonical form, depth read). Bounded by the number of containers, so the same value is read the same way in
    every tree; the depth is part of the answer because forms read to different depths cannot be compared."""
    lg_codec.INSIDE["read"] = inside
    for depth in DEPTHS:
        path = _Path()
        try:
            return lg_codec.canon(value, lg_codec.MAX_DEPTH - depth, path), depth
        except _TooBig:
            continue
        finally:
            READ[0] += path.count[0] + 1
    return {"t": "big", "v": type(value).__name__}, 0


def digest(enc) -> str:
    return hashlib.sha1(json.dumps(enc, sort_keys=True, default=str).encode("utf-8", "replace")).hexdigest()[:20]


def opaque(enc) -> bool:
    """A returned value whose text says nothing about what it does: a function, an iterator, a bare object."""
    t = enc.get("t")
    return t in ("callable", "big", "deep") or (t == "repr" and "0x" in str(enc.get("v")))


# ---- which code to watch ----

def _want(code):
    """The target this code object is, or None. Matched by file, name and first line, so nested functions and
    functions behind decorators are found, which looking a name up in its module cannot do."""
    try:
        return _codes[code]
    except KeyError:
        pass
    name = code.co_filename
    if name not in _real:
        _real[name] = os.path.realpath(name) if name and not name.startswith("<") else ""
    found = None
    for t in CFG["by_file"].get(_real[name], ()):
        if code.co_name == t["name"] and t["first"] <= code.co_firstlineno <= t["def"]:
            found = t
    _codes[code] = found
    return found


def _inner(code) -> list:
    """Targets whose text contains this code object (a comprehension or a local function), for line tracing."""
    key = (code, "in")
    if key not in _codes:
        _want(code)
        _codes[key] = [t for t in CFG["by_file"].get(_real[code.co_filename], ()) if t["first"] <= code.co_firstlineno <= t["last"]]
    return _codes[key]


def _params(code) -> tuple:
    n = code.co_argcount + code.co_kwonlyargcount
    names = list(code.co_varnames[:n])
    star = code.co_varnames[n] if code.co_flags & _VARARGS else None
    dstar = code.co_varnames[n + (1 if star else 0)] if code.co_flags & _VARKW else None
    return names, star, dstar


def _inputs(frame) -> dict:
    names, star, dstar = _params(frame.f_code)
    loc = frame.f_locals
    return {n: loc[n] for n in [*names, star, dstar] if n is not None and n in loc}


def _entry(code, args: dict) -> tuple:
    """(digest of everything that goes in, {name: canonical form}). A constructor's empty instance is left out."""
    forms = {}
    for i, (name, value) in enumerate(args.items()):
        if i == 0 and code.co_name in lg_worker._BUILDERS:
            continue
        forms[name] = snap(value)
    return digest({n: [c, d] for n, (c, d) in forms.items()}), forms


def _left(code, args: dict, forms: dict) -> tuple:
    """What the call left in its mutable arguments, and the depths read. Only arguments the call changed are kept: both
    trees started from equal ones, so leaving the rest out hides nothing."""
    state, depths = {}, {}
    for name, value in args.items():
        if not lg_worker._watchable(value) and not isinstance(value, (io.StringIO, io.BytesIO)) and not lg_codec.slots_of(type(value)):
            continue
        after, depth = snap(value)
        before = forms.get(name)
        depths[name] = [before[1] if before else depth, depth]
        if before is not None and before[0] == after and before[1] == depth:
            continue
        if before is not None and before[1] != depth:
            continue  # it grew past the reading limit: before and after were not read alike
        if name == "self" and before is not None:
            after = lg_worker._effect(before[0], after)
            if after is None:
                continue
        state[name] = after
    return state, depths


def _outcome(kind: str, value, code, args, forms, yields=None) -> dict:
    if kind == "return":
        enc, depth = snap(value, "bare")
        out = {"outcome": "return", "value": enc, "depth": depth}
        if yields is not None:
            out["value"] = {"t": "list", "v": yields}
        elif opaque(enc):
            out["opaque"] = True
    else:
        out = {"outcome": "raise", "type": type(value).__name__, "message": lg_codec._scrub(str(value))[:500]}
        if lg_worker.deliberate(value):
            out["deliberate"] = True
    state, depths = _left(code, args, forms)
    if state:
        out["state"] = state
        out.pop("opaque", None)
    if depths:
        out["depths"] = depths
    if "value" in out and len(json.dumps(out["value"], default=str)) > MAX_OUTCOME:
        out["value"] = {"t": "digest", "v": digest(out["value"])}
    for name, left in (out.get("state") or {}).items():
        if len(json.dumps(left, default=str)) > MAX_OUTCOME:
            out["state"][name] = {"t": "digest", "v": digest(left)}
    return out


def _shown(args: dict) -> str:
    """The call as a person reads it: plain values in full, objects by class."""
    def one(v):
        if isinstance(v, (str, bytes, int, float, bool, type(None), list, tuple, dict, set, frozenset)):
            try:
                text = lg_codec.display(lg_codec.canon(v, lg_codec.MAX_DEPTH - 2, _Path()))
            except Exception:  # noqa: BLE001
                text = f"<{type(v).__name__}>"
        else:
            text = f"<{type(v).__name__}>"
        return text if len(text) <= 80 else text[:79] + "…"
    return ", ".join(f"{n}={one(v)}" for n, v in args.items() if n not in ("self", "cls"))[:400]


# ---- values to vary ----

_PLAIN = (bool, int, float, str, bytes, type(None))


def _plain(v) -> bool:
    return type(v) in _PLAIN and not (isinstance(v, (str, bytes)) and len(v) > 400)


def _slots(args: dict, target) -> list:
    """(path, value) of what may be varied: the arguments, then the attributes the function's own text reads."""
    out = [((n,), v) for n, v in args.items() if n not in ("self", "cls")]
    for chain in target.get("attrs") or []:
        if chain[0] not in args:
            continue
        value = args[chain[0]]
        try:
            for part in chain[1:]:
                if CFG["mode"] == "vary":
                    value = getattr(value, part)  # properties too. Not while observing: reading one can change the object
                else:
                    value = inspect.getattr_static(value, part) if part not in getattr(value, "__dict__", {}) else value.__dict__[part]
        except Exception:  # noqa: BLE001
            continue
        if isinstance(value, _PLAIN + (list, tuple, dict, set, frozenset)):
            out.append((tuple(chain), value))
    return out


def _bank(rec: dict, args: dict, target) -> None:
    """Remember plain values seen in each slot: another call's value has the right kind for this one."""
    for path, value in _slots(args, target):
        value = _bare(value)
        if _plain(value):
            have = rec["bank"].setdefault(".".join(path), [])
            enc = lg_codec.encode_input(value)
            if len(have) < BANK_PER_SLOT and enc not in have:
                have.append(enc)


def _texts(v: str, pool: list) -> list:
    words = [p for p in pool if isinstance(p, str)]
    out = []
    for w in words[:10]:
        out += [w, v + w, w + v] if w else []
        if len(v) > 1 and w:
            mid = len(v) // 2
            out.append(v[:mid] + w + v[mid:])
    return out + ["", v + " ", v + v[:1], v.swapcase(), *([f"{v.capitalize()} {v.lower()}"] if v.isalpha() else [])]


def _bare(value):
    """A value of a project's own str, number, list or dict class as the plain kind; _like turns the changed one back."""
    for kind in (str, int, float, bytes, list, tuple, dict):
        if isinstance(value, kind) and type(value) is not kind and not isinstance(value, bool):
            if kind is dict:
                return {k: dict.__getitem__(value, k) for k in dict.keys(value)}
            return kind.__add__(value, kind(0)) if kind in (int, float) else kind.__getitem__(value, slice(None))
    return value


def _like(old, new):
    """`new` as an object of old's own class, when that is a subclass of a plain kind. In the child only: it runs the
    class's code."""
    cls = type(old)
    if cls is type(new) or old is None or new is None or cls in _PLAIN + (list, tuple, dict, set, frozenset):
        return new
    if isinstance(old, (dict, list)) and isinstance(new, (dict, list)):
        made = copy.copy(old)
        made.clear()
        (made.update if isinstance(old, dict) else made.extend)(new)
        return made
    if isinstance(old, tuple) and hasattr(cls, "_fields"):
        return cls(*new)
    return cls(new) if isinstance(old, _PLAIN + (tuple,)) else new


def _leaves(args: dict) -> list:
    """(path, value) of plain values inside the arguments, nearest first: the text of a token's child, a flag of a
    node in a list. A count bounds the search, so every tree finds the same ones."""
    out, seen, left = [], set(), LEAF_NODES
    queue = [((n,), v, 0) for n, v in args.items() if n not in ("self", "cls")]
    while queue and len(out) < MAX_LEAVES and left > 0:
        path, value, depth = queue.pop(0)
        left -= 1
        if isinstance(value, _PLAIN):
            if depth and value is not None and _plain(_bare(value)):
                out.append((path, value))
            continue
        if depth >= 4 or id(value) in seen or isinstance(value, (type, types.ModuleType, types.FunctionType, types.MethodType)):
            continue
        seen.add(id(value))
        if isinstance(value, dict):
            inside = [(("k", k), dict.__getitem__(value, k)) for k in list(dict.keys(value))[:12] if isinstance(k, (str, int))]
        elif isinstance(value, (list, tuple)):
            inside = [(("i", i), v) for i, v in enumerate(list(value)[:8])]
        else:
            inside = [(("a", k), v) for k, v in list(getattr(value, "__dict__", {}).items())[:20]]
            inside += [(("a", k), getattr(value, k)) for k, _ in lg_codec.slots_of(type(value))[:20] if hasattr(value, k)]
        queue += [((*path, step), v, depth + 1) for step, v in inside if not (isinstance(value, tuple) and isinstance(v, _PLAIN))]
    return out


def _leaf_values(value, pool: list) -> list:
    value = _bare(value)
    if isinstance(value, bool):
        return [not value]
    if isinstance(value, (int, float)):
        return [p for p in pool if isinstance(p, (int, float)) and not isinstance(p, bool) and p != value][:4] + [0, value + 1]
    if isinstance(value, str):
        mid = len(value) // 2
        return [x for w in pool if isinstance(w, str) and w for x in (value[:mid] + w + value[mid:], w)][:8] + [""]
    return []


def _path_text(path: tuple) -> str:
    return "".join(p if isinstance(p, str) and i == 0 else f".{p}" if isinstance(p, str) else f".{p[1]}" if p[0] == "a" else f"[{p[1]!r}]"
                   for i, p in enumerate(path))


def _set_attr(owner, name: str, value) -> None:
    """Give an object this attribute value, also where it is a property or the object is frozen. In the child only."""
    try:
        setattr(owner, name, value)
        return
    except Exception:  # noqa: BLE001
        pass
    if name in getattr(owner, "__dict__", {}):
        object.__setattr__(owner, name, value)
        return
    cls = type(owner)
    owner.__class__ = type(cls.__name__, (cls,), {name: value, "__slots__": (), "__module__": cls.__module__, "__qualname__": cls.__qualname__})


def _put(args: dict, path: tuple, value) -> None:
    """Change the value at `path` in this process's own copy of the arguments."""
    if len(path) == 1:
        args[path[0]] = _like(args[path[0]], value)
        return
    steps = [("a", p) if isinstance(p, str) else p for p in path[1:]]
    owner = args[path[0]]
    for kind, key in steps[:-1]:
        owner = getattr(owner, key) if kind == "a" else owner[key]
    kind, key = steps[-1]
    if kind == "a":
        _set_attr(owner, key, _like(getattr(owner, key), value))
    else:
        owner[key] = _like(owner[key], value)


def _others(value, pool: list, bank: list, depth: int = 0) -> list:
    """Other values of the same kind as this one: what the edit mentions first, then values seen in other calls, then
    simple neighbours. None appears only when some real call passed it."""
    out: list = []
    value = _bare(value)
    if isinstance(value, bool):
        out = [not value]
    elif value is None:
        out = [b for b in bank if b is not None] + [p for p in pool if p is not None][:6]
    elif isinstance(value, (int, float)):
        near = [p for p in pool if isinstance(p, (int, float)) and not isinstance(p, bool)]
        out = [x for p in near for x in (p, p + 1, p - 1)] + [value + 1, value - 1, 0, -value, value + 1000]
    elif isinstance(value, str):
        out = _texts(value, pool)
    elif isinstance(value, bytes):
        out = [x for p in pool if isinstance(p, bytes) for x in (p, value + p, p + value)] + [b"", value + value[:1]]
    elif isinstance(value, (list, tuple)) and type(value) in (list, tuple):
        kind = type(value)
        items = list(value)
        out = [items[:1], items + items[:1], items[::-1]] if items else []
        if depth == 0:
            for i in sorted({0, len(items) - 1}) if items else []:
                if _plain(items[i]):
                    out += [items[:i] + [x] + items[i + 1:] for x in _others(items[i], pool, [], 1)[:10]]
        out = [kind(x) for x in [[], *out]]
    elif type(value) is dict:
        out = [{}]
        if depth == 0:
            for k in list(value)[:6]:
                out.append({a: b for a, b in value.items() if a != k})
            for k in [p for p in pool if isinstance(p, str) and p and p not in value][:4] if value and all(isinstance(k, str) for k in value) else []:
                out.append({**value, k: True})  # an option the edit asks for
            for k in list(value)[:6]:
                if _plain(value[k]):
                    out += [{**value, k: x} for x in _others(value[k], pool, [], 1)[:6]]
    elif type(value) in (set, frozenset):
        out = [type(value)()]
    out += [b for b in bank if not (value is None and b is None)]
    seen, kept = {repr((type(value), value))[:500]}, []
    for x in out:
        r = repr((type(x), x))[:500]
        if r not in seen:
            seen.add(r)
            kept.append(x)
    return kept


def _swapped(value, target) -> list:
    """A text with the part an edit's regex matches written the other ways it accepts: "12 am" as "12am"."""
    if not isinstance(value, str) or len(value) > MAX_SWAPPED:
        return []
    value, out = _bare(value), []
    for pattern, flags in target.get("patterns") or []:
        m = re.search(pattern, value, flags)
        out += [value[: m.start()] + t + value[m.end():] for t in target.get("matched") or [] if t != m.group()] if m and m.group() else []
    return out


class _Holder(types.SimpleNamespace):
    """A stand-in object with one attribute."""
    def __init__(self, name, value):
        super().__init__(**{name: value})

    def __repr__(self):
        return "<an object with " + ", ".join(f"{k}={v!r}" for k, v in vars(self).items()) + ">"


def _turns(lists: list, limit: int) -> list:
    """One of each list, then a second of each, so none is starved."""
    out = []
    for turn in itertools.zip_longest(*lists):
        out += [v for v in turn if v is not None]
        if len(out) >= limit:
            break
    return out[:limit]


def variants(args: dict, target) -> list:
    """[(description, path, new value)] for one live call, taking turns between the slots so none is starved."""
    pool = target.get("pool_values") or []
    lists = []
    for path, value in _slots(args, target):
        name = ".".join(path)
        bank = [lg_codec.decode(e) for e in (target.get("bank") or {}).get(name, [])]
        try:
            lists.append([(name, path, x) for x in [*_swapped(value, target), *_others(value, pool, bank)]])
        except Exception:  # noqa: BLE001
            continue
        for param, attr in target.get("probed") or []:
            if path == (param,) and not hasattr(value, attr):
                # The function asks this parameter for an attribute by name: a value that has it.
                lists.append([(name, path, _Holder(attr, x)) for x in [value, *bank][:4] if _plain(x)])
    try:
        leaves = [[(_path_text(p), p, x) for x in _leaf_values(v, pool)] for p, v in _leaves(args)]
    except Exception:  # noqa: BLE001
        leaves = []
    out = _turns(lists, VARIANTS_PER_BASE)
    known = {name for name, _, _ in out}
    out += _turns([v for v in leaves if v and v[0][0] not in known], LEAF_VARIANTS)
    done = []
    for name, path, x in out:
        text = repr(x) if isinstance(x, _Holder) else lg_codec.display(snap(x, "bare")[0])
        done.append((f"{name}={text if len(text) <= 120 else text[:119] + '…'}#{digest([name, text])[:6]}", path, x))
    return done


# ---- running one variant in a forked child ----

def _function(code, loc: dict):
    """The function object running this code, so it can be called again. With several (closures made in a loop), the
    one whose closure holds this frame's own values."""
    found = [f for f in gc.get_referrers(code) if isinstance(f, types.FunctionType) and f.__code__ is code]
    for f in found:
        try:
            if all(cell.cell_contents is loc.get(n, cell.cell_contents) for n, cell in zip(code.co_freevars, f.__closure__ or ())):
                return f
        except ValueError:  # an empty cell
            continue
    return None


def _call_args(code, args: dict) -> tuple:
    names, star, dstar = _params(code)
    pos = [args[n] for n in names[: code.co_argcount]]
    kw = {n: args[n] for n in names[code.co_argcount:]}
    pos += list(args.get(star, ())) if star else []
    kw.update(args.get(dstar, {}) if dstar else {})
    return pos, kw


def _child(fn, code, args: dict, change, target, body, fd) -> None:
    """Never returns. One call on this process's own copy of the live objects."""
    sys.settrace(None)
    threading.settrace(None)
    out = {"outcome": "lost"}
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, 1)
        os.dup2(null, 2)
        args = dict(args)
        random.seed(0)
        lg_worker.install_blocks()
        lg_worker._IN_CALL["active"] = True
        if change is not None:
            _put(args, *change)  # behind the blocks: a setter or a constructor of the project may run
        _, forms = _entry(code, args)
        judged = lg_scope.judge(target["scope"], args) if target.get("scope") else None
        if body is not None:
            fn.__code__ = body
        pos, kw = _call_args(code, args)
        random.seed(0)
        lg_worker.scatter_memory(0)
        lines: set = set()
        gate = target["gate_lines"]

        def trace(frame, event, arg):
            if not any(t is target for t in _inner(frame.f_code)):
                return None

            def local(fr, ev, a):
                if ev == "line" and fr.f_lineno in gate:
                    lines.add(fr.f_lineno)
                return local
            return local

        def run():
            sys.settrace(trace)
            try:
                return lg_worker._finish(fn(*pos, **kw))
            finally:
                sys.settrace(None)
        try:
            # The fork happened inside a trace callback, where CPython records nothing; call_tracing turns it back on.
            value = sys.call_tracing(run, ())
            out = _outcome("return", value, code, args, forms)
        except lg_worker.GuardBlocked as exc:
            out = {"outcome": "blocked", "detail": str(exc)}
        except Exception as exc:  # noqa: BLE001
            out = _outcome("raise", exc, code, args, forms)
        out["lines"] = sorted(lines)
        if judged is not None:
            out["scope"] = judged
    except BaseException:  # noqa: BLE001
        out = {"outcome": "lost"}
    try:
        lg_worker.GUARD_WRITES["allowed"] = True
        data = json.dumps(out, default=str).encode("utf-8", "replace")
        while data:
            data = data[os.write(fd, data):]
    finally:
        _exit(0)


def _forked(fn, code, args, change, target, body=None) -> dict:
    """Run _child in a fork and read its answer; a child past the time limit is killed."""
    r, w = os.pipe()
    pid = _fork()
    if pid == 0:
        try:
            os.close(r)
            _child(fn, code, args, change, target, body, w)
        finally:
            _exit(1)
    os.close(w)
    chunks, end = [], _clock() + VARIANT_S
    timed_out = False
    try:
        while True:
            left = end - _clock()
            if left <= 0 or not _select([r], [], [], left)[0]:
                timed_out = True
                break
            data = os.read(r, 65536)
            if not data:
                break
            chunks.append(data)
    finally:
        os.close(r)
        try:
            _kill(pid, signal.SIGKILL)
        except OSError:
            pass
        _waitpid(pid, 0)
    if timed_out:
        return {"outcome": "timeout"}
    try:
        return json.loads(b"".join(chunks))
    except ValueError:
        return {"outcome": "lost"}


def _bodies(code, target, fn) -> list:
    """[(what was planted, code object)]: the old function with one bug planted, first the unchanged text."""
    plan = target.get("mutants")
    if not plan or code.co_freevars:
        return []
    out = []
    for change, source in [("", plan["identity"]), *((m["change"], m["source"]) for m in plan["mutants"])]:
        try:
            new = lg_worker._compile_variant(fn, source, plan["name"])
            out.append((change, new.__code__))
        except Exception:  # noqa: BLE001
            if not change:
                return []
    return out


def _vary(frame, target, args: dict, base: list) -> None:
    key = target["key"]
    out = RECORDS[key]["varied"]
    if threading.active_count() > 1 or _clock() > STATE["deadline"] or RECORDS[key]["spent"] > target["vary_s"]:
        return
    # The best calls first; a spare only in place of one that was too slow.
    rec = RECORDS[key]
    spare = rec["bases"].index(base) >= rec["want"]
    rec["spares"] -= spare
    if spare and rec["owed"] <= 0:
        return
    rec["owed"] -= spare
    began = _clock()
    code = frame.f_code
    fn = _function(code, frame.f_locals)
    if fn is None:
        return
    end = min(STATE["deadline"], began + target["vary_s"] - RECORDS[key]["spent"])
    shown = _shown(args)
    same = _forked(fn, code, args, None, target)
    if _clock() - began > SLOW_FORK_S and rec["spares"] > rec["owed"]:
        rec["owed"] += 1
        rec["spent"] += _clock() - began
        return
    got = {"base": base, "call": shown, "same": same, "variants": {}, "mutants": {}}
    out.append(got)
    for text, path, value in variants(args, target):
        if _clock() > end:
            break
        got["variants"][text] = _forked(fn, code, args, (path, value), target)
    bodies = _bodies(code, target, fn)
    if bodies and _strip(_forked(fn, code, args, None, target, bodies[0][1])) == _strip(same):
        for change, body in bodies[1:]:
            if _clock() > end + target["vary_s"]:
                break
            planted = _forked(fn, code, args, None, target, body)
            got["mutants"][change] = planted["outcome"] == "timeout" or _strip(planted) != _strip(same)
    RECORDS[key]["spent"] += _clock() - began
    _dump()  # a later test may hang: what is known is kept


def _strip(o: dict) -> dict:
    return {k: o.get(k) for k in ("outcome", "value", "type", "message", "state")}


# ---- the tracer ----

def _full(rec) -> bool:
    """Nothing more is recorded for this function. In the vary round only its own time limit counts: the calls to vary
    were recorded within the first round's limits."""
    if CFG["mode"] == "vary":
        return len(rec["varied"]) >= min(len(rec["bases"]), rec["want"])
    return rec["calls"] >= CALLS_PER_KEY or len(rec["kept"]) >= KEPT_PER_KEY or rec["read"] > READ_NODES


def _begin(frame, target):
    """Start a record for this call, or None when it is over a limit or cannot be read."""
    rec = RECORDS[target["key"]]
    per = rec["tests"].setdefault(STATE["test"], {"calls": 0, "seen": {}, "read": 0})
    if per["calls"] >= CALLS_PER_TEST or per["read"] > READ_PER_TEST or _full(rec):
        rec["skipped"] += 1
        return None
    per["calls"] += 1
    rec["calls"] += 1
    began = READ[0]
    try:
        args = _inputs(frame)
        sig, forms = _entry(frame.f_code, args)
    except Exception:  # noqa: BLE001 - a half-built object, a repr that raises
        rec["unreadable"] += 1
        return None
    finally:
        rec["read"] += READ[0] - began
        per["read"] += READ[0] - began
    n = per["seen"].get(sig, 0)
    per["seen"][sig] = n + 1
    if n > (2 if all(d == DEPTHS[0] for _, d in forms.values()) else DISTINCT_PER_TEST) or (n == 0 and len(per["seen"]) > DISTINCT_PER_TEST):
        rec["skipped"] += 1
        return None
    if CFG["mode"] == "vary":
        base = [STATE["test"], sig, n]
        if base in target["bases"] and _fork is not None:
            _vary(frame, target, args, base)
        return None
    try:
        _bank(rec, args, target)
    except Exception:  # noqa: BLE001
        pass
    return {"frame": frame, "target": target, "args": args, "forms": forms, "lines": set(), "exc": None, "yields": None,
            "in": sig, "n": n, "shown": _shown(args),
            "scope": lg_scope.judge(target["scope"], args) if target.get("scope") else None}  # now: the call may change them


def _finish(call, frame, arg) -> bool:
    """Handle a frame's "return" event. True when the call is over, False when a generator only paused."""
    code = frame.f_code
    op = code.co_code[frame.f_lasti] if 0 <= frame.f_lasti < len(code.co_code) else None
    raised = arg is None and call["exc"] is not None and op not in _RETURNS and op not in _YIELDS
    if code.co_flags & _GEN and not raised and op not in _RETURNS:
        call["yields"] = call["yields"] or []
        if len(call["yields"]) < 200:
            call["yields"].append(snap(arg, "bare")[0])
        return False
    if code.co_flags & inspect.CO_COROUTINE and not raised and op not in _RETURNS:
        return False
    yields = (call["yields"] or []) if code.co_flags & _GEN else None
    if raised and not isinstance(call["exc"], Exception):
        return True  # pytest's own control flow (skip, exit), KeyboardInterrupt
    rec, began = RECORDS[call["target"]["key"]], READ[0]
    out = (_outcome("raise", call["exc"], code, call["args"], call["forms"]) if raised
           else _outcome("return", arg, code, call["args"], call["forms"], yields))
    rec["read"] += READ[0] - began
    rec["kept"].append({"test": STATE["test"], "in": call["in"], "n": call["n"], "lines": sorted(call["lines"]), "o": out,
                        "call": call["shown"], **({"scope": call["scope"]} if call["scope"] else {})})
    return True


def _watched(code):
    """(target, targets whose text contains this code), or None for code outside them, which is nearly all of it."""
    target = _want(code)
    inner = _inner(code) if target is None and _real[code.co_filename] in CFG["by_file"] else ()
    _known[code] = found = (target, inner) if target is not None or inner else None
    return found


def _enter(frame, event, arg):
    # Runs on every Python call of the tests: one lookup for code that is not watched.
    try:
        watched = _known[frame.f_code]
    except KeyError:
        watched = _watched(frame.f_code)
    if watched is None or event != "call" or STATE["stopped"]:
        return None
    target, inner = watched
    code = frame.f_code
    stack = getattr(_local, "stack", None)
    if stack is None:
        stack = _local.stack = []
    if inner:
        owner = next((c for c in reversed(stack) if c["target"] in inner), None)
        return _line_tracer(owner, code) if owner is not None else None
    call = next((c for c in getattr(_local, "paused", []) if c["frame"] is frame), None)
    if call is None:
        if not STATE["test"]:
            return None  # import or collection: the two trees need not do that the same way
        try:
            call = _begin(frame, target)
        except Exception:  # noqa: BLE001
            call = None
        if call is None:
            return None
        lg_worker.scatter_memory(RECORDS[target["key"]]["calls"])
    stack.append(call)
    gate = _gate_of(code, target)
    frame.f_trace_lines = not gate <= call["lines"]

    def local(fr, ev, a):
        if ev == "line":
            if fr.f_lineno in gate:
                call["lines"].add(fr.f_lineno)
                fr.f_trace_lines = not gate <= call["lines"]
        elif ev == "exception":
            call["exc"] = a[1] if isinstance(a[1], BaseException) else None
        elif ev == "return":
            if call in stack:
                del stack[next(i for i, c in enumerate(stack) if c is call):]
            paused = _local.paused = [c for c in getattr(_local, "paused", []) if c is not call]
            try:
                if not _finish(call, fr, a):
                    paused.append(call)
            except Exception:  # noqa: BLE001
                RECORDS[target["key"]]["unreadable"] += 1
        return local
    return local


def _line_tracer(call, code):
    """For code inside a watched function. Line events stop once every changed line of this code has run."""
    gate = _gate_of(code, call["target"])
    if gate <= call["lines"]:
        return None

    def local(fr, ev, a):
        if ev == "line" and fr.f_lineno in gate:
            call["lines"].add(fr.f_lineno)
            if gate <= call["lines"]:
                fr.f_trace_lines = False
        return local
    return local


def _gate_of(code, target) -> frozenset:
    """The changed lines this code object itself can run."""
    key = (code, target["key"])
    if key not in _codes:
        _codes[key] = frozenset(n for _, _, n in code.co_lines() if n in target["gate_lines"])
    return _codes[key]


# ---- pytest hooks ----

def _load() -> None:
    with open(os.environ["LG_LIVE"]) as fh:
        CFG.update(json.load(fh))
    by_file: dict = {}
    for t in CFG["targets"]:
        t["gate_lines"] = {n for s, e in t["gate"] for n in range(s, e + 1)}
        t["bases"] = [list(b) for b in t.get("bases") or []]
        t["pool_values"] = [lg_codec.decode(e) for e in t.get("pool") or []]
        by_file.setdefault(os.path.realpath(os.path.join(CFG["root"], t["file"])), []).append(t)
        RECORDS[t["key"]] = {"kept": [], "tests": {}, "calls": 0, "skipped": 0, "unreadable": 0, "bank": {}, "varied": [], "spent": 0.0,
                             "read": 0, "bases": t["bases"], "want": t.get("want", len(t["bases"])),
                             "spares": max(0, len(t["bases"]) - t.get("want", len(t["bases"]))), "owed": 0}
    CFG["by_file"] = by_file


def pytest_configure(config):
    _load()
    temp = os.path.realpath(tempfile.gettempdir()) + os.sep
    lg_worker.SCRATCH["temp"] = temp
    lg_worker.SCRATCH["protect"] = [os.path.realpath(p) + os.sep for p in CFG["trees"]]
    lg_worker.PROJECT["root"] = os.path.realpath(CFG["root"]) + os.sep
    lg_worker.PROJECT["trees"] = CFG["trees"]
    lg_codec.set_folders(CFG["trees"], CFG["work"], temp)
    lg_codec.set_pids(os.getpid(), os.getppid())
    lg_worker.SCATTER["seed"] = CFG.get("scatter", 0)
    STATE["deadline"] = _clock() + float(CFG["limit_s"])
    if CFG["mode"] == "observe":
        _thread.start_new_thread(_at_deadline, (float(CFG["limit_s"]), time.sleep))


def pytest_collection_modifyitems(config, items):
    """Property-based tests draw the same examples in every run, or their calls could never be paired. Vary mode runs
    only the tests whose calls are varied."""
    core = sys.modules.get("hypothesis.core")
    if core is not None:
        core.global_force_seed = 0
    if CFG.get("mode") == "vary":
        wanted = {b[0] for t in CFG["targets"] for b in t["bases"]}
        items[:] = [i for i in items if i.nodeid in wanted]
        return
    # One variant of every parametrized test first, then a second, then the rest: when time runs out, what was seen is
    # spread over the tests instead of being the first test's hundred variants.
    seen: dict = {}
    order = []
    for i, item in enumerate(items):
        name = item.nodeid.split("[", 1)[0]
        seen[name] = seen.get(name, 0) + 1
        order.append((min(seen[name], 3), i, item))
    items[:] = [item for _, _, item in sorted(order, key=lambda o: o[:2])]


def _on() -> None:
    threading.settrace(_enter)
    sys.settrace(_enter)


def pytest_runtest_logstart(nodeid, location):
    STATE["test"] = nodeid
    random.seed(0)
    if not STATE["stopped"]:
        _on()


def pytest_runtest_setup(item):
    STATE["tests"] += 1
    _on()


def pytest_runtest_call(item):
    _on()


def pytest_runtest_logfinish(nodeid, location):
    sys.settrace(None)
    threading.settrace(None)
    STATE["test"] = ""
    _local.stack, _local.paused = [], []


def pytest_runtest_teardown(item, nextitem):
    if STATE["stopped"] or _clock() > STATE["deadline"] or all(_full(r) for r in RECORDS.values()):
        STATE["stopped"] = True
        item.session.shouldstop = "LegacyGuard has seen enough live calls"


def pytest_unconfigure(config):
    sys.settrace(None)
    threading.settrace(None)
    if CFG:
        _dump()


def _at_deadline(limit: float, sleep) -> None:
    """A test that outlasts the limit is killed with the process, so what is known is written first. Not started in the
    vary round, which forks."""
    sleep(limit)
    STATE["stopped"] = True
    for _ in range(5):
        try:
            return _dump()
        except RuntimeError:  # a record was being added
            sleep(0.05)


def _dump() -> None:
    out = {k: {x: r[x] for x in ("kept", "calls", "skipped", "unreadable", "bank", "varied")} for k, r in RECORDS.items()}
    tmp = f"{CFG['out']}.{_thread.get_ident()}.tmp"
    with open(tmp, "w") as fh:
        json.dump({"records": out, "stopped": STATE["stopped"], "tests": STATE["tests"], "masked": [[k, v] for k, v in lg_codec.PIDS.items()]}, fh, default=str)
    os.replace(tmp, CFG["out"])
