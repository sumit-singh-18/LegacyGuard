"""declare_change with a scope: only differences on calls the scope covers are intended (research plan v1 §4.10)."""
import ast
import collections
import enum
import json
import subprocess
import sys
import time
import types
from fractions import Fraction

import pytest

from conftest import PLUGIN, TARGET_PY, call, write_tree
from guardlib import audit, ci, engine, harness, intent, ledger, report
from runner import diff, lg_scope

OLD = '''
def price(days: int, unit: str = "d") -> int:
    """>>> price(5)
    >>> price(5, "h")
    >>> price(9)
    """
    total = days * 10
    return total
'''
AT_5 = OLD.replace("    return total\n", "    if days == 5:\n        total -= 1\n    return total\n")
AT_5_AND_9 = OLD.replace("    return total\n", "    if days in (5, 9):\n        total -= 1\n    return total\n")
FIVE = [{"call": "price(5)", "returns": "49"}]
KEY = "pkg/r.py::price"


def project(tmp_path, make_cfg, old, new, files=None, **bd):
    root = write_tree(tmp_path / "proj", {"pkg/__init__.py": "", "pkg/r.py": new, **(files or {})})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0, "live": {"enabled": False}, **bd})
    write_tree(cfg.state_dir / "baseline", {"pkg/__init__.py": "", "pkg/r.py": old, **(files or {})})
    return cfg


def begin(cfg):
    """A session with a baseline, as SessionStart leaves it: declare_change then checks the function again."""
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True


def check(cfg, rel="pkg/r.py", harvest=None):
    """What post_edit does: ({qualname: result}, {qualname: wake text})."""
    with ledger.locked(cfg.state_dir) as data:
        targets = engine.targets_for(cfg, rel, data)
    results = diff.run(cfg, str(cfg.state_dir / "baseline"), cfg.root, targets, harvest=harvest or {})
    with ledger.locked(cfg.state_dir) as data:
        wake = engine.record(cfg, data, results)
    return {r.qualname: r for r in results}, {r.qualname: diff.format_wake(r, f["id"]) for f, r in wake}


def finding(cfg, item="price", kind="behavior_difference"):
    return next((f for f in reversed(ledger.load(cfg.state_dir)["findings"]) if f["item"] == item and f["kind"] == kind), None)


# ---- 1: inside is intended, outside wakes ----

def test_differences_inside_the_scope_are_intended(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    text = intent.declare(cfg, KEY, "five days are cheaper", FIVE, scope="days == 5")
    assert "lie inside the scope `days == 5`" in text and "the next check of this function applies it" in text
    results, wake = check(cfg)
    r = results["price"]
    assert wake == {} and r.scope_only and r.verdict == "intended"
    assert finding(cfg)["state"] == "intended" and finding(cfg)["scope"] == "days == 5"
    assert "compared inputs lie outside it and none of them differs" in r.scope_note


def test_a_difference_outside_the_scope_wakes_and_is_the_one_shown(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    intent.declare(cfg, KEY, "five days are cheaper", FIVE, scope="days == 5")
    results, wake = check(cfg)
    r = results["price"]
    assert r.differences and all("days=9" in d["call"] for d in r.differences)
    assert r.intended and all("(5" in d["call"] or "days=5" in d["call"] for d in r.intended)
    assert "days=9" in wake["price"] and "days=5" not in wake["price"] and "declared only for calls where `days == 5`" in wake["price"]
    f = finding(cfg)
    assert f["state"] == "open" and all("days=9" in d["call"] for d in f["counterexamples"])


# ---- 2: the arguments before the call, defaults filled in ----

def test_scope_reads_the_arguments_before_the_call(tmp_path, make_cfg):
    old = '''
def drain(items: list) -> int:
    """>>> drain([1, 2])
    >>> drain([])
    """
    n = len(items)
    items.clear()
    return n
'''
    cfg = project(tmp_path, make_cfg, old, old.replace("return n", "return n + 1 if n == 2 else n"))
    intent.declare(cfg, "pkg/r.py::drain", "pairs count one more", [{"call": "drain([1, 2])", "returns": "3"}], scope="len(items) == 2")
    results, wake = check(cfg)
    assert wake == {} and results["drain"].scope_only  # after the call every list is empty


def test_scope_sees_defaults_the_call_left_out(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    text = intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5 and unit == 'd'")   # price(5) leaves unit out
    assert "All 1 examples hold" in text
    results, wake = check(cfg)
    assert "unit='h'" in wake["price"] and all("unit='d'" not in d["call"] for d in results["price"].differences)
    assert any("unit" not in d["call"] or "unit='d'" in d["call"] for d in results["price"].intended)


# ---- 3: a scope without an answer counts as false ----

@pytest.mark.parametrize("scope, said", [
    ("10 // (days - 9) < 0", "the scope raised ZeroDivisionError"),
    ("True if days == 5 else days", "the scope gave a value of type int, neither True nor False"),
])
def test_a_scope_without_an_answer_counts_as_outside_and_says_so(tmp_path, make_cfg, scope, said):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    intent.declare(cfg, KEY, "cheaper", FIVE, scope=scope)
    results, wake = check(cfg)
    assert all("days=9" in d["call"] and said in d["scope"]["why"] for d in results["price"].differences)
    assert said in wake["price"] and "which counts as outside" in wake["price"]


# ---- 4: declared but not observed ----

def test_a_scope_no_differing_input_matches_is_reported(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    example = [{"call": "price(7)", "returns": "70"}]
    intent.declare(cfg, KEY, "seven", example, scope="days == 7")
    _, wake = check(cfg)
    assert "declared but not observed" in wake["price"] and "days=5" in wake["price"]


def test_a_declaration_on_a_function_that_agrees_is_reported(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, OLD.replace("days * 10", "10 * days"))
    intent.declare(cfg, KEY, "five", [{"call": "price(5)", "returns": "50"}], scope="days == 5")
    results, wake = check(cfg)
    assert wake == {} and results["price"].status == diff.DONE
    assert "declared but not observed" in finding(cfg, kind="verified")["evidence"]
    assert "declared but not observed" in diff.format_note([results["price"]])


def test_a_declared_example_counts_as_observed(tmp_path, make_cfg):
    old = OLD.replace('    """>>> price(5)\n    >>> price(5, "h")\n    >>> price(9)\n    """\n', "")
    new = old.replace("    return total\n", "    if days == 48611:\n        total -= 1\n    return total\n")
    cfg = project(tmp_path, make_cfg, old, new)
    intent.declare(cfg, KEY, "one value", [{"call": "price(48611)", "returns": "486109"}], scope="days == 48611")
    results, wake = check(cfg)
    assert wake == {} and results["price"].scope_only and "not observed" not in results["price"].scope_note


# ---- 5: without a scope ----

def test_without_a_scope_and_old_declarations_still_load(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    intent.declare(cfg, KEY, "cheaper", FIVE)
    stored = ledger.load(cfg.state_dir)["declarations"][KEY]
    assert "scope" not in stored
    results, wake = check(cfg)
    assert wake == {} and finding(cfg)["state"] == "intended"   # the whole function, as before
    assert results["price"].scope_note == "" and "scope" not in finding(cfg)


# ---- 6: examples inside the scope ----

def test_an_example_outside_the_scope_refuses_the_declaration(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    with pytest.raises(intent.IntentError, match=r"every example must lie inside the scope `days == 5`, and 1 of 2 do not: price\(9\)"):
        intent.declare(cfg, KEY, "x", [*FIVE, {"call": "price(9)", "returns": "90"}], scope="days == 5")
    with pytest.raises(intent.IntentError, match="neither True nor False"):
        intent.declare(cfg, KEY, "x", FIVE, scope="days")
    assert not ledger.load(cfg.state_dir).get("declarations")


# ---- 7: what a scope may contain ----

@pytest.mark.parametrize("scope", [
    "days == 5 and unit != 'h'", "len(items) > 2", "isinstance(days, int)", "isinstance(days, (list, dict))", "not days", "-days < 3",
    "any(x == days for x in items)", "all(len(x) for x in items)", "max(items, default=0) > 1", "sorted(items, key=len)[0] == 'a'",
    "items[0]['k'] in (1, 2)", "items[1:3] == [1]", "order.total > 5", "self.rate == 2", "days is None", "1 < days <= 5", "kwargs['x'] == 1",
    "{k: v for k, v in items} == {}", "(days if unit else 3) == 3", "abs(int(days) - float(days)) < min(1, 2) and str(days) == '5'"])
def test_plain_scopes_are_accepted(scope):
    lg_scope.check(scope, ["self", "days", "unit", "items", "order", "kwargs"])


@pytest.mark.parametrize("scope, said", [
    ("days = 5", "cannot read"), ("(d := days) == 5", "an assignment"), ("lambda: days", "a lambda"), ("(yield days)", "yield"),
    ("await days", "await"), ("[x async for x in items]", "await"), ("open(days)", r"open\(\.\.\.\)"), ("unit.startswith('h')", r"\.startswith\(\.\.\.\)"),
    ("__import__('os')", "__import__"), ("days.__class__ is int", "__class__"), ("days ** days", r"`\*\*`"), ("f'{days}' == '5'", "f-string"),
    ("price == 5", "not a parameter of the function"), ("self == 5", "only its stored attributes"), ("len(*items)", "starred"),
    ("sorted(items, key=days)", "key="), ("isinstance(days, unit)", "isinstance in the scope"), ("True", "reads no parameter"),
    ("(lambda: 1)()", "a lambda|a call"), ("len(days, **items)", r"\*\*="), ("days == " + "1" * 600, "limit is 500"), ("eval", "not a parameter")])
def test_other_scopes_are_refused(scope, said):
    with pytest.raises(lg_scope.ScopeError, match=said):
        lg_scope.check(scope, ["self", "days", "unit", "items"])


def test_a_refused_scope_stores_nothing_and_runs_nothing(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    monkeypatch.setattr(intent, "run_examples", lambda *a, **k: pytest.fail("ran before the scope was checked"))
    with pytest.raises(intent.IntentError, match="only calls allowed are len"):
        intent.declare(cfg, KEY, "x", FIVE, scope="print(days)")
    assert not ledger.load(cfg.state_dir).get("declarations")


def test_a_parameter_named_like_a_builtin_is_not_called():
    with pytest.raises(lg_scope.ScopeError, match="name of its own"):
        lg_scope.check("len(x) == 1", ["x", "len"])
    assert lg_scope.judge("max == 3 and list == 4", {"max": 3, "list": 4})["in"]


class Color(enum.Enum):
    RED = 1


class Order:
    __slots__ = ("total", "__dict__")

    def __init__(self):
        self.total, self.lines, self.reads = 7, [1, 2], 0

    @property
    def size(self):
        self.reads += 1
        return 2

    def __getattr__(self, name):
        raise AssertionError("ran __getattr__")


def test_judging_reads_stored_values_only():
    order, point = Order(), collections.namedtuple("Point", "x y")(1, 2)
    j = lambda s, **a: lg_scope.judge(s, a)  # noqa: E731
    assert j("o.total == 7 and o.lines[1] == 2", o=order)["in"] and j("p.x == 1 and p.y == 2", p=point)["in"]
    assert j("c.name == 'RED' and c.value == 1", c=Color.RED)["in"] and j("f.numerator == 1", f=Fraction(1, 2))["in"]
    assert "computed by code" in j("o.size == 2", o=order)["why"] and order.reads == 0
    assert "no stored attribute" in j("o.nothing == 2", o=order)["why"]
    it = iter([1, 2, 3])
    assert "is an iterator" in j("any(x == 1 for x in it)", it=it)["why"] and list(it) == [1, 2, 3]
    inner = [iter([1])]
    assert "is an iterator" in j("any(1 in x for x in it)", it=inner)["why"] and list(inner[0]) == [1]
    d = collections.defaultdict(list)
    assert "KeyError" in j("d['k'] == []", d=d)["why"] and not d
    assert j("any(x == days for x in items)", days=2, items=[1, 2])["in"]       # names are seen inside a comprehension


class Touchy:
    """Every way the interpreter has of running code of an object's class counts as a touch."""
    touched = 0

    def __init__(self, *rows):
        self.rows, self.total = list(rows), 7


def _touch(name):
    def method(self, *args, **kwargs):
        Touchy.touched += 1
        raise AssertionError(f"ran {name}")
    return method


for _name in ("eq ne lt le gt ge hash len iter contains getitem bool abs int float index str repr format add radd sub rsub mul rmul "
              "mod rmod truediv rtruediv floordiv rfloordiv and rand or ror xor rxor neg pos invert reversed getattr getattribute "
              "instancecheck next trunc").split():
    if _name not in ("getattribute", "next"):
        setattr(Touchy, f"__{_name}__", _touch(_name))


class ListOf(list):
    __len__ = __iter__ = __contains__ = __eq__ = __getitem__ = __bool__ = _touch("a list's own method")


class IntOf(int):
    __eq__ = __lt__ = __gt__ = __index__ = __bool__ = __mul__ = __rmul__ = __hash__ = _touch("a number's own method")


@pytest.mark.parametrize("scope", [
    "x == 1", "1 != x", "x < 2", "1 < 2 < x", "x in [1]", "1 in x", "x in [x]", "x in {'k': 1}", "len(x) == 1", "x[0] == 1", "x[0:1] == 1",
    "any(r > 1 for r in x)", "all(x)", "any([x])", "max(x) == 1", "max(x, 1) == 1", "min([x, 1]) == 1", "sorted(x) == 1", "sorted([x, x]) == 1",
    "max([1], default=x) == 1", "sorted([1], reverse=x) == [1]", "str(x) == '1'", "str([x]) == '1'", "'%s' % x == '1'", "'%s' % (x,) == '1'",
    "int(x) == 1", "float(x) == 1", "abs(x) == 1", "-x == 1", "not x", "x or True", "x and True", "True if x else False", "x + 1 == 1",
    "1 + x == 1", "[1] * x == 1", "x % 2 == 1", "x & 1 == 1", "[x] == [x]", "(1, [x]) == (1, [x])", "{'k': x} == {'k': x}", "{x} == {1}",
    "{x: 1} == {}", "{r for r in [x]} == {1}", "{r: 1 for r in [x]} == {}", "[1, 2][x] == 1", "'ab'[x:] == 'b'", "{'k': 1}[x] == 1",
    "any(a == 1 for a, b in [x])", "any(a == 1 for a, (b, c) in [(1, x)])", "[r for r in [1] if x] == [1]", "keyed['k'] == 1", "'k' in keyed",
    "len(x.rows + x) == 1", "x"])
@pytest.mark.parametrize("make", [lambda: Touchy(1, 2), lambda: ListOf([1, 2]), lambda: IntOf(3)], ids=["object", "list", "int"])
def test_judging_runs_no_code_of_the_project(scope, make):
    x = make()
    keyed = {}
    dict.__setitem__(keyed, "k", 1)
    held = types.SimpleNamespace(x=x)
    if "keyed" in scope:    # a key of the project's, stored without asking it anything here
        class Key:
            __hash__ = lambda self: hash("k")  # noqa: E731
            __eq__ = _touch("a key's __eq__")
        keyed = {Key(): 1}
    Touchy.touched = 0
    got = lg_scope.judge(scope, {"x": x, "keyed": keyed, "held": held})
    assert Touchy.touched == 0 and not got["in"], got
    assert got["why"], (scope, got)


def test_what_a_scope_can_still_say_about_objects():
    j = lambda s, **a: lg_scope.judge(s, a)  # noqa: E731
    x, y = Touchy(1, 2), Touchy(3)
    for scope in ("len(x.rows) == 2", "x.rows[1] == 2", "len(xs) == 2", "xs[0].total == 7", "any(o.total == 7 for o in xs)", "x is not None and x.total > 5",
                  "not isinstance(x, list)", "d['a'].total == 7", "[o.total for o in xs] == [7, 7]", "all(n == 7 for n in (o.total for o in xs))",
                  "7 in (o.total for o in xs)", "any(o.total == 7 and k == 'a' for k, o in pairs)", "x.rows[:1] == [1]"):
        got = j(scope, x=x, xs=[x, y], d={"a": x}, pairs=[("a", x)])
        assert got == {"in": True, "why": ""}, (scope, got)


def test_values_of_the_standard_library_are_read():
    import datetime as dt
    import decimal
    import pathlib
    import uuid
    j = lambda s, **a: lg_scope.judge(s, a)  # noqa: E731
    noon = dt.datetime(2026, 1, 2, 12, tzinfo=dt.timezone.utc)
    assert j("d.year == 2026 and d > e and str(d.date) != ''", d=noon, e=noon - dt.timedelta(1))["why"].startswith("the scope could not be applied: `date`")
    assert j("d.year == 2026 and d > e", d=noon, e=noon - dt.timedelta(1))["in"]
    assert j("m * 2 == n and m > 1", m=decimal.Decimal("1.5"), n=decimal.Decimal(3))["in"]
    assert j("p.suffix == '.txt' and p == q", p=pathlib.Path("a/b.txt"), q=pathlib.Path("a/b.txt"))["in"]
    assert j("str(u) == t", u=uuid.UUID(int=5), t=str(uuid.UUID(int=5)))["in"]
    assert j("n in r and {1, 2} == t and q[0] == 1", n=3, r=range(5), t={1, 2}, q=collections.deque([1]))["in"]

    class Zone(dt.tzinfo):
        utcoffset = _touch("utcoffset")
    Touchy.touched = 0
    assert "Zone" in j("d == e", d=dt.datetime(2026, 1, 1, tzinfo=Zone()), e=noon)["why"] and Touchy.touched == 0


@pytest.mark.parametrize("scope", ["str(days) * 2000000000 == ''", "2000000000 * [days] == []", "'%0999999999d' % days == ''", "'%*d' % (days, 1) == ''",
                                   "'%.999999999f' % days == ''", "b * 100000 * 100000 == 1", 
                                   "str([[[days] * 90000] * 90000] * 9) == ''", "all(a <= b + c for a in xs for b in xs for c in xs)",
                                   "int(text) == 1", "int(big) == 1", "days / 2 in wide", "max(wide) == 1"])
def test_no_scope_can_run_long(scope):
    began = time.monotonic()
    import decimal
    got = lg_scope.judge(scope, {"days": 5, "b": 1 << 99_990, "xs": list(range(1000)), "wide": range(10**10), "text": "9" * 100_000, "big": decimal.Decimal("1e999999")})
    assert not got["in"] and got["why"] and time.monotonic() - began < 2, got


def test_a_loop_cannot_store_into_an_argument():
    for scope in ("[1 for self.rate in (1, 2)] == days", "[1 for days[0] in (1, 2)] == days"):
        with pytest.raises(lg_scope.ScopeError, match="assigns to an attribute"):
            lg_scope.check(scope, ["self", "days"])


def test_the_scope_is_never_evaluated_in_the_guard_process(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    monkeypatch.setattr(lg_scope, "judge", lambda *a: pytest.fail("evaluated in the guard's process"))
    begin(cfg)
    assert "days=9" in intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")


def test_scope_module_is_standard_library_only():
    names = {(n.module if isinstance(n, ast.ImportFrom) else n.names[0].name).split(".")[0]
             for n in ast.walk(ast.parse((PLUGIN / "runner" / "lg_scope.py").read_text())) if isinstance(n, (ast.Import, ast.ImportFrom))}
    assert names <= set(sys.stdlib_module_names)


def test_the_worker_gives_the_scope_nothing_to_run(tmp_path, run_worker):
    root = write_tree(tmp_path / "proj", {"m.py": '''
class Rows:
    def __len__(self):
        while True:
            open("left.txt", "w")


def f(kind, rows=Rows()):
    return kind
'''})
    o = run_worker(root, [{"module": "m", "qualname": "f", "inputs": [call(1)], "scope": "len(rows) == 1"}])["m:f"]["results"][0]
    assert o["outcome"] == "return" and "blocked_kinds" not in o and "a Rows can only be read through" in o["scope"]["why"]


# ---- 8: every source of differences ----

def test_harvested_and_carved_calls_respect_the_scope(tmp_path, make_cfg):
    old = '''
def rate(days, table):
    return table[0] * 10 + days


def seven():
    n = sum([3, 4])
    return rate(n, [n])


def five():
    n = sum([2, 3])
    return rate(n, [n])
'''
    cfg = project(tmp_path, make_cfg, old, old.replace("* 10", "* 11"))
    intent.declare(cfg, "pkg/r.py::rate", "x", [{"call": "rate(5, [2])", "returns": "27"}], scope="days == 5")
    results, wake = check(cfg)
    r = results["rate"]
    assert any(d["source"] == "carved" for d in r.differences) and any(d["source"] == "carved" for d in r.intended)
    assert "days=7" in wake["rate"] and all("days=5" not in d["call"] for d in r.differences)


METHOD = '''
class Meter:
    def __init__(self, rate: int = 2):
        self.rate = rate

    @property
    def double(self):
        return self.rate * 2

    def cost(self, days: int) -> int:
        return self.rate * days


def use():
    return [Meter(2).cost(3), Meter(4).cost(3)]
'''


def test_scope_on_a_method_reads_stored_attributes_of_self(tmp_path, make_cfg):
    new = METHOD.replace("return self.rate * days", "return self.rate * days + (1 if days == 3 else 0)")
    cfg = project(tmp_path, make_cfg, METHOD, new)
    example = {"call": "m.cost(3)", "returns": "7"}
    intent.declare(cfg, "pkg/r.py::Meter.cost", "x", [example], scope="self.rate == 2 and days == 3")
    results, wake = check(cfg)
    r = results["Meter.cost"]
    assert r.intended and r.differences and wake        # the meter with rate 4 lies outside
    assert all("7" in d["after"] for d in r.intended) and all(d["scope"] == {"in": False, "why": ""} for d in r.differences)
    with pytest.raises(intent.IntentError, match="computed by code"):
        intent.declare(cfg, "pkg/r.py::Meter.cost", "x", [example], scope="self.double == 4")


FEE = '''
def fee(entries):
    total = 0
    for e in entries:
        total += e
    return total
'''
FEE_HARNESS = '''
TARGET = "pkg/r.py::fee"


def generate(rng):
    return {"entries": rng.list(lambda g: g.int(0, 3000), 1, 2)}
'''


@pytest.mark.parametrize("scope", ["max(entries) > 2000", "entries[0] < 200"])
def test_harness_samples_and_shrinking_respect_the_scope(tmp_path, make_cfg, scope):
    cfg = project(tmp_path, make_cfg, FEE, FEE.replace("    return total\n", "    return total + 1\n"))
    out = harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS)
    assert out.startswith("Valid"), out
    intent.declare(cfg, "pkg/r.py::fee", "x", [{"call": "fee([1, 2001])" if "max" in scope else "fee([1, 2000])",
                                              "returns": "2003" if "max" in scope else "2002"}], scope=scope)
    results, wake = check(cfg)
    r = results["fee"]
    mine = [d for d in r.differences if d.get("harness")]
    assert wake and mine and any(d.get("harness") for d in r.intended)
    assert any("shrunk from" in d["call"] for d in mine)
    for d in mine:
        entries = ast.literal_eval(d["call"].split("**", 1)[1].split("}", 1)[0] + "}")["entries"]
        assert entries and not eval(scope, {"entries": entries}), d["call"]
        assert d["scope"] == {"in": False, "why": ""}   # and not shrunk to a list the scope cannot read


def test_a_harness_that_makes_the_call_itself_cannot_be_judged(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, FEE, FEE.replace("    return total\n", "    return total + 1\n"))
    out = harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS + "\n\ndef call(target, record):\n    return target(record['entries'])\n")
    assert out.startswith("Valid"), out
    intent.declare(cfg, "pkg/r.py::fee", "x", [{"call": "fee([1])", "returns": "2"}], scope="len(entries) > 0")
    results, _ = check(cfg)
    assert all("call() decides the arguments" in d["scope"]["why"] for d in results["fee"].differences if d.get("harness"))
    assert "call() decides the arguments" in results["fee"].scope_note


FORMS = '''
import threading


class Form:
    def __init__(self, *names):
        if not names:
            raise TypeError("names wanted")
        self.lock, self.names = threading.Lock(), [n() for n in names]


def label(form, sep):
    if not isinstance(form, Form):
        raise TypeError("a form is wanted")
    out, n = sep.join(form.names), len(form.names)
    form.names.clear()
    return out
'''
FORM_TESTS = '''
from pkg.r import Form, label


def test_one():
    assert label(Form(lambda: "a"), "-")


def test_two():
    assert label(Form(lambda: "a", lambda: "b"), "-")
'''


@pytest.mark.parametrize("change, scope, wakes", [
    ("return out + '!'", "len(form.names) == 2", "in tests/test_r.py::test_one"),
    ("return out + '!' if n == 2 else out", "len(form.names) == 2", None),
    # nothing the tests pass differs outside the scope; a varied call does
    ("return out + '!' if n == 2 or sep == '' else out", "len(form.names) == 2 and sep != ''", "[live-varied]"),
])
def test_live_replay_respects_the_scope(tmp_path, make_cfg, change, scope, wakes):
    cfg = project(tmp_path, make_cfg, FORMS, FORMS.replace("return out", change), {"tests/test_r.py": FORM_TESTS},
                  live={"enabled": True, "timeout_s": 40, "max_files": 8, "vary": True})
    with ledger.locked(cfg.state_dir) as data:   # a Form is no literal, so there is no example to declare
        data["declarations"] = {"pkg/r.py::label": {"description": "x", "examples": [], "scope": scope}}
    results, wake = check(cfg)
    r = results["label"]
    assert r.live_calls == 2 and any(d["source"] == "live" and "test_two" in d["call"] for d in r.intended), r
    if wakes:
        assert wakes in wake["label"] and all("scope" in d and not d["scope"]["in"] for d in r.differences)
    else:
        assert wake == {} and r.scope_only


FEED = '''
class Feed:
    def __init__(self, *rows):
        if not rows:
            raise TypeError("rows wanted")
        self.rows = [r() for r in rows]

    def __iter__(self):
        while self.rows:
            yield self.rows.pop(0)


def total(feed, unit):
    if not isinstance(feed, Feed):
        raise TypeError("a feed is wanted")
    out = 0
    for r in feed:
        out += r
    return out * 2
'''
FEED_TESTS = '''
from pkg.r import Feed, total


def test_one():
    assert total(Feed(lambda: 1), "d")


def test_two():
    assert total(Feed(lambda: 1, lambda: 200), "d")
'''
CART = '''
class Cart:
    def __init__(self, *lines):
        if not lines:
            raise TypeError("lines wanted")
        self.lines = [x() for x in lines]

    def __len__(self):
        self.lines = [x for x in self.lines if x > 0]
        return len(self.lines)


def total(cart, unit):
    if not isinstance(cart, Cart):
        raise TypeError("a cart is wanted")
    return sum(cart.lines)
'''
CART_TESTS = '''
from pkg.r import Cart, total


def test_one():
    assert total(Cart(lambda: 1, lambda: -5), "d")
'''


@pytest.mark.parametrize("old, new, tests, scope, kind", [
    (FEED, FEED.replace("out * 2", "out * 3"), FEED_TESTS, "any(r > 100 for r in feed)", "Feed"),
    (FEED, FEED.replace("out * 2", "out * 3"), FEED_TESTS, "5 in feed", "Feed"),
    (CART, CART.replace("sum(cart.lines)", "sum(max(x, 0) for x in cart.lines)"), CART_TESTS, "len(cart) == 9", "Cart"),
])
def test_a_scope_cannot_hide_a_change_by_using_the_arguments_up(tmp_path, make_cfg, old, new, tests, scope, kind):
    cfg = project(tmp_path, make_cfg, old, new, {"tests/test_r.py": tests}, live={"enabled": True, "timeout_s": 40, "max_files": 8, "vary": True})
    with ledger.locked(cfg.state_dir) as data:
        data["declarations"] = {"pkg/r.py::total": {"description": "x", "examples": [], "scope": scope}}
    results, wake = check(cfg)
    r = results["total"]
    assert r.status == diff.DIFFERENT and not r.intended and any(d["source"] == "live" for d in r.differences), r
    assert f"a {kind} can only be read through its stored attributes" in wake["total"]


def test_ci_reads_no_declarations(tmp_path):
    root = write_tree(tmp_path / "proj", {"pkg/__init__.py": "", "pkg/r.py": OLD})
    git = lambda *a: subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],  # noqa: E731
                                    check=True, capture_output=True)
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    write_tree(root, {"pkg/r.py": AT_5})
    (root / ".legacyguard").mkdir()
    (root / ".legacyguard/session.json").write_text(json.dumps({**ledger.fresh("s"), "declarations": {
        KEY: {"description": "x", "examples": [], "scope": "days == 5"}}}))
    cfg, out = ci.run(str(root), "HEAD", TARGET_PY, index=False)
    assert [r.qualname for r in out.failing(cfg)] == ["price"]


def test_a_caller_of_the_declared_function_is_judged_as_before(tmp_path, make_cfg):
    caller = '\n\ndef bill(days: int) -> str:\n    """>>> bill(5)"""\n    return f"{price(days)}"\n'
    seen = {}
    for name, scope in (("plain", ""), ("scoped", "days == 5")):
        cfg = project(tmp_path / name, make_cfg, OLD + caller, AT_5 + caller)
        intent.declare(cfg, KEY, "cheaper", FIVE, scope=scope)
        results, wake = check(cfg)
        r = results["bill"]
        with ledger.locked(cfg.state_dir) as data:     # its own result alone, or the callee's difference hides it
            engine.record(cfg, data, [r])
        f = finding(cfg, "bill")
        seen[name] = (r.status, [d["call"] for d in r.differences], r.scope_note, f and f["state"])
    assert seen["plain"][0] == diff.DIFFERENT and seen["plain"] == seen["scoped"]


# ---- 9: what the developer and Claude read ----

def test_report_and_tool_name_the_scope(tmp_path, make_cfg):
    for name, new, words in (("in", AT_5, "Claude declared this change (cheaper)"), ("out", AT_5_AND_9, "still behaves differently")):
        cfg = project(tmp_path / name, make_cfg, OLD, new)
        intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
        check(cfg)
        text = report.render(ledger.load(cfg.state_dir), cfg)
        line = next(x for x in text.splitlines() if words in x)
        assert "calls where `days == 5`" in line and "days == 5" in finding(cfg)["evidence"]


def test_mcp_tool_takes_a_scope(tmp_path, make_cfg, monkeypatch):
    pytest.importorskip("mcp")
    from mcp_server import server
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    monkeypatch.setattr(server, "_load", lambda: cfg)
    tool = getattr(server.declare_change, "fn", server.declare_change)
    assert "days == 5 and unit != 'h'" in tool.__doc__
    assert "lie inside the scope" in tool(KEY, "cheaper", FIVE, scope="days == 5")
    assert tool(KEY, "cheaper", FIVE, scope="open(days)").startswith("Not declared: the scope calls open(...)")


# ---- declaring after the difference was found ----

def test_declaring_sorts_differences_already_found(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    begin(cfg)
    _, wake = check(cfg)
    assert "price" in wake and finding(cfg)["state"] == "open"
    text = intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
    assert "Checked now" in text and "lie inside that scope" in text and finding(cfg)["state"] == "intended"


def test_a_scope_reopens_what_a_declaration_without_one_accepted(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    begin(cfg)
    check(cfg)
    intent.declare(cfg, KEY, "cheaper", FIVE)
    assert finding(cfg)["state"] == "intended"
    text = intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
    f = finding(cfg)
    assert "price(days=9" in text and "These stay reported" in text and "days=5" not in text.split("Checked now")[1]
    assert f["state"] == "open" and all("days=9" in d["call"] for d in f["counterexamples"])
    assert f["id"] in text


def test_an_unchecked_scope_reopens_too(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    check(cfg)
    intent.declare(cfg, KEY, "cheaper", FIVE)
    intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")     # no session baseline: nothing is run
    assert finding(cfg)["state"] == "open"


def slow_after(monkeypatch, runs: int):
    """Worker runs after the first `runs` of them end at their time limit."""
    real, seen = diff._run_worker, []

    def run(*args, **kwargs):
        seen.append(1)
        return real(*args, **kwargs) if len(seen) <= runs else {diff.FAILED: "timed out"}
    monkeypatch.setattr(diff, "_run_worker", run)


def test_a_recheck_that_times_out_reopens_too(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    begin(cfg)
    check(cfg)
    intent.declare(cfg, KEY, "cheaper", FIVE)
    accepted = finding(cfg)
    assert accepted["state"] == "intended"
    with monkeypatch.context() as m:
        slow_after(m, 1)     # the examples run, the check does not
        text = intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
    assert "timed out" in text and f"open again, because nothing has judged it under this scope: {accepted['id']}" in text
    assert finding(cfg)["state"] == "open" and "scope" not in finding(cfg)
    monkeypatch.setattr(audit.baseline, "changed_files", lambda cfg: ["pkg/r.py"])
    with ledger.locked(cfg.state_dir) as data:     # Stop judges it: only the call outside is left
        audit.run(cfg, data)
    assert finding(cfg)["state"] == "open" and all("days=9" in d["call"] for d in finding(cfg)["counterexamples"])


def test_failing_examples_reopen_too(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    begin(cfg)
    check(cfg)
    intent.declare(cfg, KEY, "cheaper", FIVE)
    text = intent.declare(cfg, KEY, "cheaper", [{"call": "price(5)", "returns": "1"}], scope="days == 5")
    assert "Not every example holds" in text and "open again" in text and finding(cfg)["state"] == "open"


# ---- a slowdown the scope does not cover ----

SLOW_AT_9 = AT_5.replace("    return total\n", "    if days == 9:\n        while True:\n            pass\n    return total\n")


@pytest.mark.parametrize("mode, wakes", [("guarded", True), ("strict", True), ("advisory", False)])
def test_a_slowdown_outside_the_scope_is_reported_beside_the_intended_change(tmp_path, make_cfg, mode, wakes):
    cfg = project(tmp_path, make_cfg, OLD, SLOW_AT_9)
    cfg.raw["mode"] = mode
    begin(cfg)
    text = intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
    assert "Recorded apart, because the scope does not cover it: the new code ran past" in text and "days=9" in text
    with ledger.locked(cfg.state_dir) as data:
        data["findings"] = []
    results, wake = check(cfg)
    assert results["price"].scope_only and finding(cfg)["state"] == "intended"
    slow = finding(cfg, kind="slowdown")
    assert slow["state"] == "open" and "days=9" in slow["evidence"]
    assert ("price" in wake) is wakes and (not wakes or f"slowdown [{slow['id']}]" in wake["price"] and "days=9" in wake["price"])
    write_tree(tmp_path / "proj", {"pkg/r.py": AT_5})
    check(cfg)
    assert finding(cfg, kind="slowdown")["state"] == "resolved"


def test_a_slowdown_inside_the_scope_stays_with_the_intended_change(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, SLOW_AT_9)
    cfg.raw["mode"] = "guarded"
    intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5 or days == 9")
    results, wake = check(cfg)
    assert wake == {} and finding(cfg, kind="slowdown") is None and "an input inside it also ran longer" in results["price"].scope_note


# ---- parameters a decorator hides ----

def test_hidden_parameters_are_named_and_widening_is_not_advised(tmp_path, make_cfg):
    hidden = "def bare(fn):\n    def inner(*a, **k):\n        return fn(*a, **k)\n    return inner\n\n\n@bare"
    cfg = project(tmp_path, make_cfg, OLD.replace("\ndef price", hidden + "\ndef price"), AT_5.replace("\ndef price", hidden + "\ndef price"))
    with pytest.raises(intent.IntentError, match="`days` is not a parameter of the function as it is called.*declare the change without one") as err:
        intent.declare(cfg, KEY, "x", FIVE, scope="days == 5")
    assert "Widen" not in str(err.value)
    cfg = project(tmp_path / "other", make_cfg, OLD, AT_5)
    with pytest.raises(intent.IntentError, match="The scope gives no answer for them") as err:
        intent.declare(cfg, KEY, "x", FIVE, scope="days")
    assert "Widen" not in str(err.value)
    with pytest.raises(intent.IntentError, match="Widen the scope"):
        intent.declare(cfg, KEY, "x", FIVE, scope="days == 9")


def test_a_check_that_began_before_the_declaration_accepts_nothing(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    with ledger.locked(cfg.state_dir) as data:
        targets = engine.targets_for(cfg, "pkg/r.py", data)
    results = diff.run(cfg, str(cfg.state_dir / "baseline"), cfg.root, targets, harvest={})
    intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
    with ledger.locked(cfg.state_dir) as data:
        assert engine.record(cfg, data, results)
    assert "that scope was not applied" in finding(cfg)["evidence"]


def test_a_failing_example_still_shows_what_differs_outside(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OLD, AT_5)
    intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
    write_tree(tmp_path / "proj", {"pkg/r.py": AT_5_AND_9.replace("total -= 1", "total -= 2")})
    _, wake = check(cfg)
    assert "declared change not holding" in wake["price"] and "outside the declared scope differ" in wake["price"] and "days=9" in wake["price"]


# ---- 10: TypeScript and JavaScript ----

@pytest.mark.parametrize("name", ["a.ts", "a.tsx", "a.js", "a.mjs"])
def test_typescript_is_refused_plainly(tmp_path, make_cfg, name):
    root = write_tree(tmp_path / "proj", {f"src/{name}": "export function f(a: number) { return a }\n"})
    with pytest.raises(intent.IntentError, match="works for Python functions only, and .* is TypeScript or JavaScript"):
        intent.declare(make_cfg(root), f"src/{name}::f", "x", [{"call": "f(1)", "returns": "1"}])


def test_stop_audit_applies_the_scope(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9)
    begin(cfg)
    intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
    monkeypatch.setattr(audit.baseline, "changed_files", lambda cfg: ["pkg/r.py"])
    with ledger.locked(cfg.state_dir) as data:
        blocking = audit.run(cfg, data)
    assert [f["item"] for f in blocking] == ["price"] and "days=9" in audit.block_reason(blocking)


def test_warm_workers_judge_the_scope_too(tmp_path, make_cfg):
    from runner import warm
    cfg = project(tmp_path, make_cfg, OLD, AT_5_AND_9, warm=True)
    try:
        intent.declare(cfg, KEY, "cheaper", FIVE, scope="days == 5")
        results, wake = check(cfg)
        assert "days=9" in wake["price"] and results["price"].intended
    finally:
        warm.stop_all(cfg, TARGET_PY, [(str(cfg.state_dir / "baseline"), "baseline"), (cfg.root, "work")])
