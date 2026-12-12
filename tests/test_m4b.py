"""M4b (plan docs/research/2026-12-12-m4b-plan.md): harness-built self (A3), returned callables (A4), the scripted
author's object and namespace builders (A1) and feedback rounds (A2). Fixtures only; no model is called."""
from __future__ import annotations

from test_harness import check, project

from guardlib import harness
from runner import diff

# A3: __init__ rejects every placeholder argument, so the tool's own self is made without the constructor (weak).
CACHE_OLD = '''
class Cache:
    def __init__(self, limit):
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 5:
            raise ValueError("limit must be an int of at least 5")
        self.limit = limit
        self.items = {}

    def put(self, k, v):
        self.items[k] = v
        if len(self.items) > self.limit:
            self.items.pop(next(iter(self.items)))
        return len(self.items)
'''
CACHE_NEW = CACHE_OLD.replace("if len(self.items) > self.limit:", "if len(self.items) >= self.limit:")
CACHE_HARNESS = '''
from pkg.r import Cache

TARGET = "pkg/r.py::Cache.put"


def generate(rng):
    c = Cache(rng.int(5, 7))
    for i in range(rng.int(0, 8)):
        c.items["k%d" % i] = i
    return {"self": c, "k": rng.string(min=1, max=3), "v": rng.int(0, 9)}
'''


def test_a3_a_receiver_the_harness_built_is_not_a_placeholder(tmp_path):
    cfg = project(tmp_path, CACHE_OLD, CACHE_NEW)
    assert harness.submit(cfg, "pkg/r.py::Cache.put", CACHE_HARNESS).startswith("Valid")
    _, r = check(cfg, "Cache.put")
    assert r.status == diff.DIFFERENT, r.reason
    harness_diffs = [d for d in r.differences if d.get("harness")]
    assert harness_diffs and not any(d["placeholder_self"] for d in harness_diffs)
    assert not diff.placeholder_only(r)


# A4: the changed line is inside a closure the target returns; nothing calls it unless the guard does.
ADDER_OLD = '''
def make_adder(n):
    def add(x=1):
        return x + n
    return add
'''
ADDER_NEW = ADDER_OLD.replace("return x + n", "return x + n + 1")
ADDER_NOOP = ADDER_OLD.replace("return x + n", "return n + x")
ADDER_HARNESS = '''
TARGET = "pkg/r.py::make_adder"


def generate(rng):
    return {"n": rng.int(0, 9)}
'''


def test_a4_a_returned_closure_is_called_and_compared(tmp_path):
    cfg = project(tmp_path, ADDER_OLD, ADDER_NEW)
    report = harness.submit(cfg, "pkg/r.py::make_adder", ADDER_HARNESS)
    assert report.startswith("Valid") and "not reached: none" in report, report
    _, r = check(cfg, "make_adder")
    assert r.status == diff.DIFFERENT, r.reason
    assert any("calling it returns" in d["before"] for d in r.differences), r.differences[0]


def test_a4_an_equivalent_closure_edit_is_verified(tmp_path):
    cfg = project(tmp_path, ADDER_OLD, ADDER_NOOP)
    assert harness.submit(cfg, "pkg/r.py::make_adder", ADDER_HARNESS).startswith("Valid")
    _, r = check(cfg, "make_adder")
    assert r.status == diff.DONE, r.reason


def test_a4_a_harness_call_hook_is_left_alone(tmp_path):
    """With call(target, record) the harness decides what to run; the guard does not call the result again."""
    cfg = project(tmp_path, ADDER_OLD, ADDER_NEW)
    code = ADDER_HARNESS + "\n\ndef call(target, record):\n    return target(**record)\n"
    assert harness.submit(cfg, "pkg/r.py::make_adder", code).startswith("Valid")
    _, r = check(cfg, "make_adder")
    assert r.status == diff.UNTESTED, r.reason


# ---------------------------------------------------------------- A2 keep-best, A1/A2 scripted author v2

def test_a2_a_later_harness_that_reaches_less_does_not_replace_the_stored_one(tmp_path):
    from test_harness import PICK_HARNESS, PICK_NEW, PICK_OLD
    cfg = project(tmp_path, PICK_OLD, PICK_NEW)
    assert "not reached: none" in harness.submit(cfg, "pkg/r.py::pick", PICK_HARNESS)
    weak = 'TARGET = "pkg/r.py::pick"\n\n\ndef generate(rng):\n    return {"n": rng.int(0, 9)}\n'
    text = harness.submit(cfg, "pkg/r.py::pick", weak)
    assert text.startswith("Valid") and "the stored one is kept" in text, text
    assert "9973" in harness.stored(cfg, harness.find_target(cfg, "pkg/r.py::pick")).read_text()


def _author(cfg, qualname, report=None):
    import sys
    from pathlib import Path
    tools = str(Path(__file__).resolve().parents[1] / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import harness_author_v2
    t = harness.find_target(cfg, f"pkg/r.py::{qualname}")
    return t, harness_author_v2.scripted(t, "pkg.r", str(cfg.state_dir / "baseline"), report)


# A1: unannotated parameters whose shape only the function body tells.
SHAPES_OLD = '''
def route_cost(route, opts):
    if not route.methods:
        return 0
    total = 0
    for leg in route.legs:
        total += leg.km * opts["rate"]
    if opts.get("mode") == "express":
        return total * 2
    return total
'''
SHAPES_NEW = SHAPES_OLD.replace("return total * 2", "return total * 3")


def test_a1_shapes_reach_a_guard_the_m4_author_cannot(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import harness_author
    cfg = project(tmp_path, SHAPES_OLD, SHAPES_NEW)
    t = harness.find_target(cfg, "pkg/r.py::route_cost")
    old = harness.submit(cfg, "pkg/r.py::route_cost", harness_author.scripted(t))
    assert "not reached: none" not in old, old  # M4's author: attribute and key reads fail on its values
    _, code = _author(cfg, "route_cost")
    report = harness.submit(cfg, "pkg/r.py::route_cost", code)
    assert report.startswith("Valid") and "not reached: none" in report, report
    _, r = check(cfg, "route_cost")
    assert r.status == diff.DIFFERENT, r.reason


# A1: a project class built through its constructor, from a literal call written in the repository, and self.
LEDGER_OLD = '''
class Account:
    def __init__(self, owner, limit):
        if limit not in (100, 250):
            raise ValueError("unknown limit")
        self.owner = owner
        self.limit = limit
        self.spent = 0

    def spend(self, amount):
        if self.spent + amount > self.limit:
            return False
        self.spent += amount
        return True


def charge(acct, amount):
    if isinstance(acct, Account) and acct.limit == 250:
        return acct.spend(amount)
    return None
'''
LEDGER_NEW = LEDGER_OLD.replace("return acct.spend(amount)", "return acct.spend(amount + 1)")
LEDGER_TEST = "from pkg.r import Account\n\n\ndef test_a():\n    assert Account('ann', 250).spend(10)\n"


def test_a1_an_object_comes_from_a_constructor_call_in_the_repo(tmp_path):
    from conftest import write_tree
    cfg = project(tmp_path, LEDGER_OLD, LEDGER_NEW)
    write_tree(cfg.state_dir / "baseline", {"tests/test_a.py": LEDGER_TEST})
    import subprocess
    base = cfg.state_dir / "baseline"
    subprocess.run(["git", "init", "-q", str(base)], check=True)
    subprocess.run(["git", "-C", str(base), "add", "-A"], check=True)
    _, code = _author(cfg, "charge")
    assert "Account" in code and "'ann', 250" in code, code
    report = harness.submit(cfg, "pkg/r.py::charge", code)
    assert report.startswith("Valid") and "not reached: none" in report, report
    _, r = check(cfg, "charge")
    assert r.status == diff.DIFFERENT, r.reason


def test_a3_the_author_builds_self_through_the_constructor(tmp_path):
    cfg = project(tmp_path, CACHE_OLD, CACHE_OLD.replace("self.items[k] = v", "self.items[k] = (v,)"))
    _, code = _author(cfg, "Cache.put")
    assert 'out["self"] = me' in code
    report = harness.submit(cfg, "pkg/r.py::Cache.put", code)
    assert report.startswith("Valid"), report
    _, r = check(cfg, "Cache.put")
    real = [d for d in r.differences if d.get("harness") and not d["placeholder_self"]]
    assert r.status == diff.DIFFERENT and real, (r.reason, r.differences[:1])


# A2: the first round misses a narrow guard; the feedback round aims at its constants.
NARROW_OLD = '''
def tier(code, qty):
    if code == "GOLD-7" and qty > 40:
        return qty * 3
    return qty
'''
NARROW_NEW = NARROW_OLD.replace("return qty * 3", "return qty * 4")


def test_a2_a_feedback_round_reaches_what_the_first_missed(tmp_path):
    cfg = project(tmp_path, NARROW_OLD, NARROW_NEW)
    t, first = _author(cfg, "tier")
    # strip the compared constants from round one, as if the body had not shown them
    first = first.replace("'consts': ['GOLD-7']", "'consts': []").replace("'consts': [40]", "'consts': []")
    r1 = harness.submit(cfg, "pkg/r.py::tier", first)
    assert "not reached: none" not in r1, r1
    report = harness.load_meta(cfg, t.file, t.qualname)["report"]
    _, second = _author(cfg, "tier", report)
    assert "FOCUS = {" in second and "GOLD-7" in second.split("FOCUS = ")[1].split("\n")[0], second
    r2 = harness.submit(cfg, "pkg/r.py::tier", second)
    assert "not reached: none" in r2, r2


# A4 (author side): a returned closure that takes arguments is called by the harness's call().
SCALE_OLD = '''
def scaler(k):
    def apply(x):
        if x > 10:
            return x * k
        return x
    return apply
'''
SCALE_NEW = SCALE_OLD.replace("return x * k", "return x * k + 1")


def test_a4_the_author_calls_a_returned_closure_with_drawn_arguments(tmp_path):
    cfg = project(tmp_path, SCALE_OLD, SCALE_NEW)
    _, code = _author(cfg, "scaler")
    assert "def call(target, record)" in code
    report = harness.submit(cfg, "pkg/r.py::scaler", code)
    assert report.startswith("Valid") and "not reached: none" in report, report
    _, r = check(cfg, "scaler")
    assert r.status == diff.DIFFERENT, r.reason


def test_a1_usage_reads_numbers_and_builtin_classes():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import harness_author_v2
    src = "def f(total, args, name):\n    if total > 3:\n        pass\n    for a in args:\n        if isinstance(a, bytes):\n            pass\n    return name.strip()\n"
    u = harness_author_v2.usage(src, ["total", "args", "name"])
    assert u["total"]["num"] and 3 in u["total"]["consts"]
    assert u["args"]["elem"]["classes"] == ["bytes"]
    assert u["name"]["methods"] == ["strip"]


QUOTE_OLD = '''
def quote_all(args):
    out = []
    for a in args:
        if isinstance(a, bytes):
            a = a.decode("latin-1")
        out.append(a)
    return " ".join(str(x) for x in out)
'''


def test_a1_a_parameter_named_args_is_passed_as_a_keyword(tmp_path):
    cfg = project(tmp_path, QUOTE_OLD, QUOTE_OLD.replace('a.decode("latin-1")', 'a.decode("latin-1") + "!"'))
    _, code = _author(cfg, "quote_all")
    report = harness.submit(cfg, "pkg/r.py::quote_all", code)
    assert report.startswith("Valid") and "not reached: none" in report, report
