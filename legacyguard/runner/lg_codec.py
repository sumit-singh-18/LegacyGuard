"""Value encoding shared by the guard and the target interpreter. Standard library only.

encode_input: reversible, for function arguments. canon: never fails, deterministic, for comparing results.
"""
from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import decimal
import enum
import importlib
import io
import sys
import traceback
import types
import itertools
import json
import math
import os
import pickle
import re
import uuid

MAX_DEPTH = 8
MAX_ITEMS = 2000
MAX_PICKLE = 20000
_ADDR = re.compile(r"0x[0-9a-fA-F]{6,}")


class Unencodable(Exception):
    pass


# The worker and the harvest plugin import this file as the top-level module "lg_codec"; the guard imports it as
# "runner.lg_codec". Objects described by a Construct are built only in the target interpreter: building one in the
# guard would import and run the project's code in the guard's own process.
IN_TARGET = __name__ == "lg_codec"


# Process ids (Task 6.8d, reworked after validation run 4). The worker gives the project's code its real pid and ppid,
# so every OS lookup on them works (C extensions included), and registers them here; canon then writes them as
# "<pid>"/"<parent pid>", so OLD-A, OLD-B and NEW (three processes) agree on a stored or printed pid. Empty in the guard
# and when determinism is off. Ids below PID_MASK_MIN are never masked: small numbers are common constants (200, 404,
# 500), and a pid left unmasked only makes the old code disagree with itself (untested, with its cause), never hides
# a difference.
PID_MASK_MIN = 1000
PIDS: dict = {}
_PID_RE: dict = {}
# Numbers of the current call's input that are also registered pids (set by the worker around each call, empty in the
# guard and between calls). Such a number may be the input echoed back rather than a pid, so canon writes it as an
# input-anchored token, {"t": "procid", "v": "<pid>", "or": 10054} or "<pid or 10054>" in text, and `same` accepts the
# label or the number in that position. Empty: canon's output is exactly what it was before tokens existed.
COLLIDE: set = set()


def set_pids(pid: int, ppid: int, also=()) -> None:
    """Mask pid and ppid in canon. `also`: earlier pids of the same process tree that the project saw as its own (a
    warm server's pid, read by modules it imported before forking this child).

    Known limit: in a warm child the server is also the real parent, so `also` makes os.getppid() read "<pid>" too.
    Under warm workers an edit from `return os.getpid()` to `return os.getppid()` is then verified (cold: different).
    The swap is hidden whenever the new side runs warm (both warm, or only the old side fell back to cold); an
    unchanged os.getppid() with one side warm and the other cold gives a false "different"."""
    PIDS.clear()
    _PID_RE.clear()
    COLLIDE.clear()
    for value, label in [(pid, "<pid>"), *((p, "<pid>") for p in also), (ppid, "<parent pid>")]:
        if isinstance(value, int) and value >= PID_MASK_MIN and value not in PIDS:
            PIDS[value] = label
    if PIDS:
        # The lookbehinds keep a number already inside a token ("<pid or 10054>") from being masked again: a route's
        # exception message is scrubbed in the worker and once more by canon.
        _PID_RE["re"] = re.compile(r"(?<!<pid or )(?<!<parent pid or )(?<![0-9])(" + "|".join(str(v) for v in PIDS) + r")(?![0-9])")


def _pid_text(match) -> str:
    n = int(match.group(1))
    label = PIDS[n]
    return f"<{label[1:-1]} or {n}>" if n in COLLIDE else label


# Folders of the check itself (2026-12-16). The old and the new code live in two trees, and each runs in its own throwaway
# working folder, so `str(Path(__file__).parent)` or `os.getcwd()` read as a change although nothing changed. Every run of
# a check registers the same trees (the baseline, with or without the state folder in front, and the working tree) and its
# own working folder; canon writes them as labels. The two labels differ, so `getcwd()` -> `dirname(__file__)` stays a
# difference. Empty in the guard.
TREE_LABEL, WORK_LABEL = "<project>", "<working folder>"
_FOLDERS: dict = {}


def _spellings(path) -> set:
    """path as given and resolved, without a trailing separator; the filesystem root is never masked."""
    if not path:
        return set()
    return {p for p in (str(path).rstrip("/\\"), os.path.realpath(path).rstrip("/\\")) if len(p) > 2}


WORK_NAME = r"lg-cwd-(?:base-)?[\w]+(?:-[\w]+)?"  # runner/scratch.py names every working folder so


def _folder_table(trees, work=(), temp=None) -> dict:
    """{path: label} and the patterns that find those paths; {} when there is nothing to mask. temp: the folder that holds
    every working folder. All of them are masked there, not only this run's: a value recorded in the old code's run
    (a carved argument) carries that run's folder into the new one, which must read it the same way."""
    labels = {p: WORK_LABEL for w in work for p in _spellings(w)}
    labels.update({p: TREE_LABEL for t in trees for p in _spellings(t)})  # a tree that is its own cwd is the project
    if not labels:
        return {}
    # Longest first. Only a whole path: "/app" is not masked in "/apple", "/srv/app" or "http://host/app". The
    # baseline lies in the working tree's state folder, so that part belongs to the project's own path.
    alts = [re.escape(p) for p in sorted(labels, key=len, reverse=True)]
    alt = "|".join([re.escape(t) + "/" + WORK_NAME for t in sorted(_spellings(temp), key=len, reverse=True)] + alts)
    text = r"(?:(?<=file://)|(?<![\w./~]))(" + alt + r")((?:/\.legacyguard/baseline)?)(?![\w-])"
    return {"labels": labels, "text": re.compile(text), "raw": re.compile(os.fsencode(text))}


def set_folders(trees, work=(), temp=None) -> None:
    """Mask the check's trees as "<project>" and its working folders as "<working folder>" in canon and in messages."""
    _FOLDERS.clear()
    _FOLDERS.update(_folder_table(trees, work, temp))


def mask_folders(value, trees, work=()):
    """The same masking on plain JSON data from another runner (the Node one), strings at any depth."""
    table = _folder_table(trees, work)

    def walk(v):
        if isinstance(v, str):
            return table["text"].sub(lambda m: _folder_text(m, table), v)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v

    return walk(value) if table else value


def _folder_text(match, table=None) -> str:
    label = (table or _FOLDERS)["labels"].get(match.group(1), WORK_LABEL)
    return label if label == TREE_LABEL else label + match.group(2)


def _folder_bytes(match) -> bytes:
    return _folder_text(_FOLDERS["text"].match(os.fsdecode(match.group(0)))).encode()


def _scrub(text: str) -> str:
    if _FOLDERS:
        text = _FOLDERS["text"].sub(_folder_text, text)
    text = _ADDR.sub("0x…", text)
    pid_re = _PID_RE.get("re")
    return pid_re.sub(_pid_text, text) if pid_re is not None else text


_DIGITS = re.compile(r"[0-9]+")
_NUMBER_TAGS = ("float", "Decimal", "date", "datetime", "time", "uuid", "bigint", "enum")


def input_numbers(item: dict) -> set:
    """Every number of at least PID_MASK_MIN in one input's encoded arguments (item["args"] only, never its call text):
    JSON ints (not bools) and timedelta fields, by absolute value (a minus sign is not part of a digit run), every whole
    digit run in the text of strings and of float, Decimal, date, time, uuid, bigint and enum values, in construct
    arguments, and in the bytes of bytes, bytearray and memoryview values (read as latin-1). Pickled values stay
    opaque, and nothing is decoded or built, so no project code runs."""
    found: set = set()

    def text(s) -> None:
        if isinstance(s, str):
            for run in _DIGITS.findall(s):
                if len(run) <= 20:
                    found.add(int(run))

    def walk(enc, depth: int = 0) -> None:
        if depth > MAX_DEPTH + 4 or not isinstance(enc, dict):
            return
        t, v = enc.get("t"), enc.get("v")
        if t == "v":
            if isinstance(v, int) and not isinstance(v, bool):
                # By its absolute value: -4980 prints as "-4980", whose digit run 4980 the text scrub masks.
                found.add(abs(v))
            else:
                text(v)
        elif t in _NUMBER_TAGS:
            text(v)
        elif t == "timedelta":
            # [days, seconds, microseconds]: str() and .days/.seconds/.microseconds show each one.
            for x in v if isinstance(v, list) else []:
                if isinstance(x, int) and not isinstance(x, bool):
                    found.add(abs(x))
        elif t in ("bytes", "bytearray", "memoryview"):
            if isinstance(v, str):
                try:
                    text(base64.b64decode(v).decode("latin-1"))
                except ValueError:
                    pass
        elif t in ("list", "tuple", "set", "frozenset"):
            for x in v or []:
                walk(x, depth + 1)
        elif t == "dict":
            for pair in v or []:
                for x in pair:
                    walk(x, depth + 1)
        elif t == "construct":
            for x in enc.get("args") or []:
                walk(x, depth + 1)
            for pair in enc.get("kw") or []:
                walk(pair[1], depth + 1)

    for arg in item.get("args") or []:
        walk(arg.get("value") if isinstance(arg, dict) else None)
    return {n for n in found if n >= PID_MASK_MIN}


def value_numbers(value, depth: int = 0, _seen=None) -> set:
    """input_numbers for arguments built in the worker (M2 harness records), read from the live values: ints by
    absolute value, digit runs in the text of str, float, Decimal, date/time, uuid and bytes values, inside lists,
    tuples, sets, dicts (keys too) and instance __dict__s (read with vars(), so no project code runs; __slots__ and
    properties are not read). Depth-limited; anything else is skipped."""
    import datetime as _dt
    import decimal as _dec
    import uuid as _uuid
    found: set = set()
    seen = set() if _seen is None else _seen

    def text(s: str) -> None:
        for run in _DIGITS.findall(s):
            if len(run) <= 20:
                found.add(int(run))

    def walk(v, d: int) -> None:
        if d > MAX_DEPTH + 4 or len(seen) > 5000:
            return
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, int):
            found.add(abs(int(v)))
        elif isinstance(v, str):
            text(v)
        elif isinstance(v, (float, _dec.Decimal, _dt.date, _dt.time, _uuid.UUID)):
            text(str(v))
        elif isinstance(v, _dt.timedelta):
            found.update((abs(v.days), v.seconds, v.microseconds))
        elif isinstance(v, (bytes, bytearray, memoryview)):
            text(bytes(v[:4096]).decode("latin-1"))
        elif isinstance(v, (list, tuple, set, frozenset)):
            if id(v) in seen:
                return
            seen.add(id(v))
            for x in list(v)[:2000]:
                walk(x, d + 1)
        elif isinstance(v, dict):
            if id(v) in seen:
                return
            seen.add(id(v))
            for k, x in list(v.items())[:2000]:
                walk(k, d + 1)
                walk(x, d + 1)
        else:
            try:
                attrs = object.__getattribute__(v, "__dict__")
            except Exception:  # noqa: BLE001 - no __dict__ (slots, builtins): skipped
                return
            if isinstance(attrs, dict) and id(v) not in seen:
                seen.add(id(v))
                for k, x in list(attrs.items())[:2000]:
                    walk(x, d + 1)

    try:
        walk(value, depth)
    except Exception:  # noqa: BLE001 - fail open: fewer numbers, today's masking
        pass
    return {n for n in found if n >= PID_MASK_MIN}


def set_collisions(numbers) -> None:
    """The current call's input numbers that are also registered pids (see COLLIDE)."""
    COLLIDE.clear()
    COLLIDE.update(n for n in numbers if n in PIDS)


def clear_collisions() -> None:
    COLLIDE.clear()


def _simple(value):
    """Tagged form of an atomic value, or None if it is not atomic."""
    if value is None or isinstance(value, (bool, str)):
        return {"t": "v", "v": value}
    if isinstance(value, enum.Enum):
        return {"t": "enum", "cls": _class_ref(type(value)), "v": value.name}
    if isinstance(value, int):
        return {"t": "v", "v": value} if abs(value) < 2**53 else {"t": "bigint", "v": str(value)}
    if isinstance(value, float):
        return {"t": "float", "v": repr(value)}
    if isinstance(value, decimal.Decimal):
        return {"t": "Decimal", "v": str(value)}
    if isinstance(value, dt.datetime):
        return {"t": "datetime", "v": value.isoformat()}
    if isinstance(value, dt.date):
        return {"t": "date", "v": value.isoformat()}
    if isinstance(value, dt.time):
        return {"t": "time", "v": value.isoformat()}
    if isinstance(value, dt.timedelta):
        return {"t": "timedelta", "v": [value.days, value.seconds, value.microseconds]}
    if isinstance(value, uuid.UUID):
        return {"t": "uuid", "v": str(value)}
    if isinstance(value, (bytes, bytearray)):
        # bytearray keeps its own tag: it decodes back to a mutable bytearray, and a function that returns one where the
        # other version returned bytes behaves differently.
        tag = "bytes" if isinstance(value, bytes) else "bytearray"
        return {"t": tag, "v": base64.b64encode(bytes(value)).decode()}
    if isinstance(value, memoryview):
        return _memoryview(value)
    return None


def _memoryview(value: memoryview) -> dict:
    """A memoryview by its contents (and item format, when not plain bytes). A released view has none: it is tagged as
    released, so canon never fails on it."""
    try:
        data = value.tobytes()
        fmt = value.format
    except ValueError:
        return {"t": "memoryview", "v": None, "released": True}
    out = {"t": "memoryview", "v": base64.b64encode(data).decode()}
    if fmt != "B":
        out["fmt"] = fmt
    return out


def _class_ref(cls) -> str:
    return f"{cls.__module__}:{cls.__qualname__}"


def _load_class(ref: str):
    module, qual = ref.split(":")
    obj = importlib.import_module(module)
    for part in qual.split("."):
        obj = getattr(obj, part)
    return obj


def _key(encoded) -> str:
    return json.dumps(encoded, sort_keys=True, ensure_ascii=False)


# Stand-ins the worker builds when decoding {"t": "fake", "v": kind}: "db" a connection, "cursor" a cursor (lg_stubs).
FAKES: dict = {}


class FakeMarker:
    """Placeholder in an input for a stand-in object the worker creates (a database connection or cursor)."""

    def __init__(self, kind: str):
        self.__lg_fake__ = kind

    def __repr__(self):
        return f"<fake {self.__lg_fake__}>"


class Construct:
    """Recipe for an object a test builds, such as Command('ls -la', ''): the worker imports cls and calls it with args.

    cls is "module:qualname". The object is built again for every call, so one call's changes never reach the next."""

    def __init__(self, cls: str, args=(), kwargs=None):
        self.cls, self.args, self.kwargs = cls, list(args), dict(kwargs or {})

    def __repr__(self):
        parts = [repr(a) for a in self.args] + [f"{k}={v!r}" for k, v in self.kwargs.items()]
        return f"{self.cls.split(':')[-1]}({', '.join(parts)})"


def encode_input(value, depth: int = 0):
    """Reversible encoding. Falls back to pickle for rich objects; raises Unencodable otherwise."""
    if depth > MAX_DEPTH:
        raise Unencodable("too deep")
    if isinstance(value, FakeMarker):
        return {"t": "fake", "v": value.__lg_fake__}
    if isinstance(value, Construct):
        return {"t": "construct", "cls": value.cls, "args": [encode_input(a, depth + 1) for a in value.args],
                "kw": [[k, encode_input(v, depth + 1)] for k, v in value.kwargs.items()]}
    simple = _simple(value)
    if simple is not None:
        return simple
    t = type(value)
    if t in (list, tuple):
        if len(value) > MAX_ITEMS:
            raise Unencodable("too large")
        return {"t": t.__name__, "v": [encode_input(v, depth + 1) for v in value]}
    if t in (set, frozenset):
        return {"t": t.__name__, "v": sorted((encode_input(v, depth + 1) for v in value), key=_key)}
    if t is dict:
        if len(value) > MAX_ITEMS:
            raise Unencodable("too large")
        return {"t": "dict", "v": [[encode_input(k, depth + 1), encode_input(v, depth + 1)] for k, v in value.items()]}
    try:
        blob = pickle.dumps(value, protocol=4)
    except Exception as exc:
        raise Unencodable(f"{t.__name__}: {exc}") from exc
    if len(blob) > MAX_PICKLE:
        raise Unencodable(f"{t.__name__}: pickle too large")
    return {"t": "pickle", "cls": _class_ref(t), "v": base64.b64encode(blob).decode()}


def decode(enc):
    t = enc["t"]
    v = enc.get("v")
    if t == "v":
        return v
    if t == "bigint":
        return int(v)
    if t == "float":
        return float(v)
    if t == "Decimal":
        return decimal.Decimal(v)
    if t == "datetime":
        return dt.datetime.fromisoformat(v)
    if t == "date":
        return dt.date.fromisoformat(v)
    if t == "time":
        return dt.time.fromisoformat(v)
    if t == "timedelta":
        return dt.timedelta(days=v[0], seconds=v[1], microseconds=v[2])
    if t == "uuid":
        return uuid.UUID(v)
    if t == "bytes":
        return base64.b64decode(v)
    if t == "bytearray":
        return bytearray(base64.b64decode(v))
    if t == "memoryview":
        if v is None:
            raise ValueError("a released memoryview cannot be rebuilt")
        view = memoryview(base64.b64decode(v))
        return view.cast(enc["fmt"]) if enc.get("fmt") else view
    if t == "list":
        return [decode(x) for x in v]
    if t == "tuple":
        return tuple(decode(x) for x in v)
    if t == "set":
        return {decode(x) for x in v}
    if t == "frozenset":
        return frozenset(decode(x) for x in v)
    if t == "dict":
        return {decode(k): decode(x) for k, x in v}
    if t == "enum":
        return _load_class(enc["cls"])[v]
    if t == "fake":
        return FAKES[v]()
    if t == "construct":
        if not IN_TARGET:
            raise ValueError("objects from a recipe are built only in the target interpreter")
        cls = _load_class(enc["cls"])
        return cls(*[decode(a) for a in enc.get("args", [])], **{k: decode(x) for k, x in enc.get("kw", [])})
    if t == "pickle":
        return pickle.loads(base64.b64decode(v))  # noqa: S301 - written by this guard during the developer's own test run
    raise ValueError(f"unknown tag {t}")


# Live replay (lg_live) tells calls apart by what went in, so there an object with __slots__ is read slot by slot and an
# in-memory file by its content ("all"); for outcomes only slotted objects without a repr of their own are ("bare").
# None, the default, leaves both to repr, as the other runs always did.
INSIDE: dict = {"read": None}
_SLOTS: dict = {}
_STDLIB = getattr(sys, "stdlib_module_names", None) or frozenset({"pathlib", "collections", "fractions", "ipaddress", "uuid", "typing", "weakref"})
# Where code is, not what it does: an edit moves every line below it, so their line numbers are left out.
_PLACES = (traceback.FrameSummary, types.CodeType, types.FrameType, types.TracebackType)


def slots_of(cls) -> list:
    """[(name, descriptor)] of the __slots__ a class and its bases declare. Not those of the standard library: they hold
    caches filled on first use (a Path's parsed parts), and its reprs say what matters."""
    if cls not in _SLOTS:
        _SLOTS[cls] = [(k, d) for c in cls.__mro__ if "__slots__" in vars(c) and
                       c.__module__.split(".")[0] not in _STDLIB for k, d in vars(c).items()
                       if type(d).__name__ == "member_descriptor"]
    return _SLOTS[cls]


def _insides(value) -> dict | None:
    """{name: value} of what repr would hide, or None to read the value as usual. Runs no project code."""
    if isinstance(value, (io.StringIO, io.BytesIO)):
        return None if INSIDE["read"] != "all" or value.closed else {"content": value.getvalue(), "position": value.tell()}
    found = slots_of(type(value))
    if not found or (INSIDE["read"] == "bare" and type(value).__repr__ is not object.__repr__):
        return None
    out = {}
    for name, d in found:
        try:
            out[name] = d.__get__(value)
        except AttributeError:  # never assigned
            continue
    return {**out, **(getattr(value, "__dict__", None) or {})}


def canon(value, depth: int = 0, seen=None):
    """Deterministic comparable form. Sets and dicts are order-independent; object ids are scrubbed."""
    seen = seen if seen is not None else set()
    if PIDS and type(value) is int and value in PIDS:
        if value in COLLIDE:
            return {"t": "procid", "v": PIDS[value], "or": value}
        return {"t": "procid", "v": PIDS[value]}
    if _FOLDERS and type(value) is bytes:
        value = _FOLDERS["raw"].sub(_folder_bytes, value)
    simple = _simple(value)
    if simple is not None:
        if simple["t"] == "v" and isinstance(simple["v"], str):
            return {"t": "v", "v": _scrub(simple["v"])}
        return simple
    if depth > MAX_DEPTH:
        return {"t": "deep"}
    if id(value) in seen:
        return {"t": "cycle"}
    seen = seen | {id(value)}
    if isinstance(value, (list, tuple)):
        name = "tuple" if isinstance(value, tuple) else "list"
        return {"t": name, "v": [canon(v, depth + 1, seen) for v in list(value)[:MAX_ITEMS]]}
    if isinstance(value, (set, frozenset)):
        return {"t": "set", "v": sorted((canon(v, depth + 1, seen) for v in value), key=_sort_key())}
    if isinstance(value, dict):
        items = [[canon(k, depth + 1, seen), canon(v, depth + 1, seen)] for k, v in value.items()]
        key = _sort_key()
        return {"t": "dict", "v": sorted(items, key=lambda kv: key(kv[0]))}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        state = {f.name: getattr(value, f.name, None) for f in dataclasses.fields(value)}
        return {"t": "obj", "cls": _class_ref(type(value)), "state": canon(state, depth + 1, seen)}
    if isinstance(value, type):
        return {"t": "class", "v": _class_ref(value)}
    if isinstance(value, types.ModuleType):
        # By name: its globals are the whole program, the guard's own state included, not this object's.
        return {"t": "repr", "cls": "module", "v": f"<module {value.__name__!r}>"}
    if isinstance(value, _PLACES):
        name = getattr(value, "name", None) or getattr(value, "co_name", None) or ""
        return {"t": "repr", "cls": _class_ref(type(value)), "v": f"<{type(value).__name__} {name}>"}
    if callable(value) and hasattr(value, "__qualname__"):
        return {"t": "callable", "v": f"{getattr(value, '__module__', '?')}:{value.__qualname__}"}
    state = (_insides(value) if INSIDE["read"] else None)
    if state is None:
        state = getattr(value, "__dict__", None)
    if isinstance(state, dict):
        kept = {k: v for k, v in state.items() if k != "_state" and not k.startswith("_prefetched")}
        return {"t": "obj", "cls": _class_ref(type(value)), "state": canon(kept, depth + 1, seen)}
    return {"t": "repr", "cls": _class_ref(type(value)), "v": _scrub(repr(value).replace(str(id(value)), "0x…"))[:2000]}


def _sort_key():
    """Order of set items and dict keys. With a collision, a token sorts where its number would, so a side that wrote
    the input as a token and a side that kept it as a number put the items in the same order. Otherwise today's key."""
    return (lambda x: _key(_literal_form(x))) if COLLIDE else _key


_TOKEN = re.compile(r"<(pid|parent pid) or ([0-9]+)>")
_LABEL_NAMES = ("pid", "parent pid")


def _literal_form(x):
    """x with every token read as its number: {"t": "v", "v": N} for a token value, N for "<pid or N>" in text."""
    if isinstance(x, dict):
        if x.get("t") == "procid" and "or" in x:
            return {"t": "v", "v": x["or"]}
        return {k: _literal_form(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_literal_form(v) for v in x]
    if isinstance(x, str) and "<" in x:
        return _TOKEN.sub(lambda m: m.group(2), x)
    return x


# Tolerant equality (pid collisions). A token {"t": "procid", "v": L, "or": N} (or "<L or N>" in text) means: this
# position held N, an input number that is also a live pid of this process, so it was either the pid or the input.
# It matches the plain label L, the literal N, or any token with the same N. Everything else is compared exactly.
_HAS_TOKEN = re.compile(r'<(?:pid|parent pid) or [0-9]|"or": ')
_TEXT_PART = re.compile(r"<(pid|parent pid) or ([0-9]+)>|<(pid|parent pid)>|(?<![0-9])([0-9]+)(?![0-9])")
CUT = 500  # exception messages are cut at this many characters after the scrub (lg_worker._call_once)


def same(a, b) -> bool:
    """True when two canonical values (or diff comparables) are equal, a token being equal to its label or its number.
    Fails closed: on any error the answer is plain equality of the JSON forms."""
    try:
        ka, kb = _key(a), _key(b)
    except Exception:  # noqa: BLE001
        return False
    if ka == kb:
        return True
    if not (_HAS_TOKEN.search(ka) or _HAS_TOKEN.search(kb) or _cut_token(a) or _cut_token(b)):
        return False
    try:
        return bool(_same_tree(a, b))
    except Exception:  # noqa: BLE001
        return False


_PLAIN_LABEL = re.compile(r"<(?:parent )?pid>")
MAX_ANCHORINGS = 16


def _anchorings(masked) -> list:
    """{label: number} choices for one run's masked ids ([[number, label], ...]): one number per label at a time."""
    by: dict = {}
    for n, label in masked or []:
        if type(n) is int and isinstance(label, str):
            by.setdefault(label, []).append(n)
    if not by:
        return []
    return [dict(zip(by, combo)) for combo in itertools.islice(itertools.product(*by.values()), MAX_ANCHORINGS)]


def _anchor(x, numbers: dict):
    """x with every plain pid label written as a token carrying the number it stood for in that run."""
    if isinstance(x, dict):
        if x.get("t") == "procid" and "or" not in x and x.get("v") in numbers:
            return {**x, "or": numbers[x["v"]]}
        return {k: _anchor(v, numbers) for k, v in x.items()}
    if isinstance(x, list):
        return [_anchor(v, numbers) for v in x]
    if isinstance(x, str):
        return _PLAIN_LABEL.sub(lambda m: f"{m.group(0)[:-1]} or {numbers[m.group(0)]}>" if m.group(0) in numbers else m.group(0), x)
    return x


def same_run(a, b, masked_a=None, masked_b=None) -> bool:
    """`same`, for two values from two processes whose masked ids are known (env "masked"). A value computed from the
    input can equal one process's id: that side then reads "<pid>" and the other the number. They are equal when the
    number is that process's id. One side is anchored at a time, so a real pid still equals the other side's."""
    if same(a, b):
        return True
    try:
        for x, y, masked in ((a, b, masked_a), (b, a, masked_b)):
            if masked and _PLAIN_LABEL.search(_key(x)) and any(same(_anchor(x, numbers), y) for numbers in _anchorings(masked)):
                return True
    except Exception:  # noqa: BLE001 - fails closed, as same does
        pass
    return False


def _cut_token(x) -> bool:
    """A raise outcome whose message was cut at CUT characters, perhaps through a token (its digits gone). Whether the
    end really is a cut token is decided by _same_message."""
    message = x.get("message") if isinstance(x, dict) else None
    return isinstance(message, str) and len(message) == CUT and _strip_fragment(message) != message


def _is_token(x) -> bool:
    return isinstance(x, dict) and x.get("t") == "procid" and "or" in x


def _token_matches(tok: dict, other) -> bool:
    n = tok["or"]
    if type(n) is not int:
        return False
    if _is_token(other):
        return type(other["or"]) is int and other["or"] == n
    if not isinstance(other, dict) or set(other) != {"t", "v"}:
        return False
    if other["t"] == "procid":
        return other["v"] == tok["v"]
    return other["t"] == "v" and type(other["v"]) is int and other["v"] == n


def _same_tree(a, b) -> bool:
    if _is_token(a):
        return _token_matches(a, b)
    if _is_token(b):
        return _token_matches(b, a)
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return False
        raised = "t" not in a and "raise" in (a.get("k"), a.get("outcome")) and a.get("k") == b.get("k") and a.get("outcome") == b.get("outcome")
        for k in a:
            if raised and k == "message" and isinstance(a[k], str) and isinstance(b[k], str):
                if not _same_message(a[k], b[k]):
                    return False
            elif not _same_tree(a[k], b[k]):
                return False
        return True
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same_tree(x, y) for x, y in zip(a, b))
    if isinstance(a, str) and isinstance(b, str):
        return _same_text(a, b)
    return type(a) is type(b) and a == b


def _text_pattern(a: str, b_numbers: set) -> str:
    """A regex for text a in which every token, label and colliding number also accepts its other written forms."""
    parts, pos = [], 0
    for m in _TEXT_PART.finditer(a):
        parts.append(re.escape(a[pos:m.start()]))
        pos = m.end()
        if m.group(1):
            label, n = m.group(1), m.group(2)
            forms = [re.escape(f"<{label}>")] + [re.escape(f"<{name} or {n}>") for name in _LABEL_NAMES]
            parts.append("(?:" + "|".join(forms) + f"|(?<![0-9]){n}(?![0-9]))")
        elif m.group(3):
            label = re.escape(m.group(3))
            parts.append(f"(?:<{label}>|<{label} or [0-9]+>)")
        else:
            n = m.group(4)
            parts.append(f"(?:{n}|<(?:pid|parent pid) or {n}>)" if n in b_numbers else n)
    parts.append(re.escape(a[pos:]))
    return "".join(parts)


def _token_numbers(text: str) -> set:
    return {m.group(2) for m in _TOKEN.finditer(text)}


def _same_text(a: str, b: str) -> bool:
    if a == b:
        return True
    if "<" not in a and "<" not in b:
        return False
    return re.fullmatch(_text_pattern(a, _token_numbers(b)), b) is not None


_FRAGMENT_WORDS = ("pid or ", "parent pid or ")


def _strip_fragment(text: str, strong: bool = False) -> str:
    """text without a token cut off at its very end ("... <pid or 100"); nothing else is ever stripped. strong: only a
    fragment that already names a token ("<pid or", "<parent pid or 1"), never a shorter one such as "<" or "<pi"."""
    i = text.rfind("<")
    if i < 0 or ">" in text[i:]:
        return text
    rest = text[i + 1:]
    if re.fullmatch(r"(?:pid|parent pid) or(?: [0-9]*)?", rest):
        return text[:i]
    if not strong and any(w.startswith(rest) for w in _FRAGMENT_WORDS):
        return text[:i]
    return text


def _growth(text: str) -> int:
    return sum(len(m.group(0)) - len(m.group(2)) for m in _TOKEN.finditer(text))


def _same_message(a: str, b: str) -> bool:
    """Exception messages, cut at CUT characters. When both were cut, a token makes one side longer than the other
    before the cut, so one side is matched as a prefix of the other, and the other side's unmatched tail may be at most
    the growth of the tokens in the matched part (plus a cut-off token). Known limit: those last characters are not
    compared."""
    if _same_text(a, b):
        return True
    if len(a) != CUT or len(b) != CUT:
        return False
    a2, b2 = _strip_fragment(a), _strip_fragment(b)
    if not (_TOKEN.search(a) or _TOKEN.search(b)):
        # No complete token on either side: a short fragment ("<", "<pi") is stripped only where the other side has a
        # number at the same place, so a message that merely ends in "<" or "<p" is still compared in full.
        a2 = a2 if a2 == _strip_fragment(a, strong=True) or b[len(a2):len(a2) + 1].isdigit() else a
        b2 = b2 if b2 == _strip_fragment(b, strong=True) or a[len(b2):len(b2) + 1].isdigit() else b
    fragment = max(len(a) - len(a2), len(b) - len(b2))
    cut_token = len("<parent pid or >") + fragment if fragment else 0
    # Both directions: the side that covered less of the original message can be the longer one after stripping, and
    # the tail is measured from the match's end. The allowance counts only the tokens in the matched part: a token in
    # the longer side's unmatched tail made no room for itself.
    for short, long in ((a2, b2), (b2, a2)):
        m = re.match(_text_pattern(short, _token_numbers(long)), long)
        if m is not None and len(long) - m.end() <= max(0, _growth(short) - _growth(long[:m.end()])) + cut_token:
            return True
    return False


def display(enc, plain_decimal: bool = False) -> str:
    """Short Python-like text for a tagged value."""
    t = enc.get("t")
    v = enc.get("v")
    if t == "procid" and "or" in enc and isinstance(v, str):
        return f"<{v[1:-1]} or {enc['or']}>"
    if t == "v":
        return repr(v)
    if t == "bigint":
        return v
    if t == "float":
        return v
    if t == "Decimal":
        return v if plain_decimal else f'Decimal("{v}")'
    if t in ("bytes", "bytearray", "memoryview"):
        if v is None:
            return "<released memoryview>"
        try:
            text = repr(base64.b64decode(v))
        except (ValueError, TypeError):
            return f"<{t}>"
        return text if t == "bytes" else f"{t}({text})"
    if t == "date":
        return f'date.fromisoformat("{v}")'
    if t == "datetime":
        return f'datetime.fromisoformat("{v}")'
    if t in ("list", "tuple", "set", "frozenset"):
        inner = ", ".join(display(x, plain_decimal) for x in v)
        return {"list": f"[{inner}]", "tuple": f"({inner})"}.get(t, f"{{{inner}}}")
    if t == "dict":
        return "{" + ", ".join(f"{display(k, plain_decimal)}: {display(x, plain_decimal)}" for k, x in v) + "}"
    if t == "enum":
        return f"{enc['cls'].split(':')[-1]}.{v}"
    if t == "pickle":
        return f"<{enc['cls'].split(':')[-1]} from a test>"
    if t == "fake":
        return f"<fake {v}>"
    if t == "construct":
        parts = [display(a, plain_decimal) for a in enc.get("args", [])] + [f"{k}={display(x, plain_decimal)}" for k, x in enc.get("kw", [])]
        return f"{enc['cls'].split(':')[-1]}({', '.join(parts)})"
    if t == "obj":
        return f"<{enc['cls'].split(':')[-1]}>"
    if t == "digest":
        return f"<a large value, digest {v[:8]}>"
    if t == "repr":
        return v
    if t == "removed":
        return "<removed>"
    if t == "exception":
        return f"raises {enc['type']}: {enc['message']}"
    return str(v) if v is not None else f"<{t}>"


def is_finite_number(value) -> bool:
    return not (isinstance(value, float) and (math.isnan(value) or math.isinf(value)))
