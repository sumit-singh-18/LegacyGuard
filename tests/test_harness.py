"""M2 (research plan v1 §4.3-§4.5, plan docs/research/2026-12-03-m2-plan.md §5): generator harnesses end to end.

A scripted fake author supplies the harness text; no model is called."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from conftest import TARGET_PY, write_tree
from guardlib import config as cfgmod
from guardlib import engine, harness, ledger, recipes
from runner import diff

# A function the input builder cannot reach: its parameter is a project class with a required constructor argument.
FEE_OLD = '''
class Book:
    def __init__(self, entries):
        self.entries = entries


def fee(book: Book) -> int:
    total = 0
    for e in book.entries:
        total += e
    if total > 1000:
        return total // 10
    return 0
'''
FEE_NEW = FEE_OLD.replace("return total // 10", "return total // 10 + 1")
FEE_NOOP = FEE_OLD.replace("return total // 10", "return int(total // 10)")

FEE_HARNESS = '''
from pkg.r import Book

TARGET = "pkg/r.py::fee"


def generate(rng):
    return {"book": Book(rng.list(lambda g: g.int(0, 3000), 0, 4))}
'''

# A function whose inputs are built but never meet the guard of the changed statement.
PICK_OLD = '''
def pick(n: int) -> int:
    if n > 1000000 and n % 9973 == 4321:
        return n * 2
    return -1
'''
PICK_NEW = PICK_OLD.replace("return n * 2", "return n * 3")
PICK_HARNESS = '''
TARGET = "pkg/r.py::pick"


def generate(rng):
    return {"n": 9973 * rng.int(101, 400) + 4321}


def examples():
    return [{"n": 9973 * 101 + 4321}]
'''


def project(tmp_path, old: str, new: str, **harness_cfg):
    root = write_tree(tmp_path / "proj", {"pkg/__init__.py": "", "pkg/r.py": new})
    raw = copy.deepcopy(cfgmod.DEFAULTS)
    raw["python"] = TARGET_PY
    raw["behavioral_diff"]["warm"] = False
    raw["behavioral_diff"]["mutants"] = 0
    raw["harness"].update(harness_cfg)
    (root / ".legacyguard").mkdir(parents=True, exist_ok=True)
    cfg = cfgmod.Config(root=str(root), raw=raw)
    write_tree(cfg.state_dir / "baseline", {"pkg/__init__.py": "", "pkg/r.py": old})
    return cfg


def check(cfg, qualname: str):
    with ledger.locked(cfg.state_dir) as data:
        targets = engine.targets_for(cfg, "pkg/r.py", data)
    results = diff.run(cfg, str(cfg.state_dir / "baseline"), cfg.root, targets, harvest={})
    return targets, next(r for r in results if r.qualname == qualname)


# ------------------------------------------------------------------------------------------- no inputs could be built

def test_no_inputs_target_becomes_different_with_a_harness(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW)
    _, before = check(cfg, "fee")
    assert before.status == diff.UNTESTED and before.reason.startswith(diff.NO_INPUTS_REASON)
    report = harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS)
    assert report.startswith("Valid") and "Stored" in report, report
    _, after = check(cfg, "fee")
    assert after.status == diff.DIFFERENT, after.reason
    shown = after.differences[0]
    assert "[harness" in shown["call"] and shown.get("recipe"), shown


def test_no_inputs_target_with_a_noop_edit_is_verified(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NOOP)
    assert harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS).startswith("Valid")
    _, r = check(cfg, "fee")
    assert r.status == diff.DONE, r.reason
    assert r.statements_reached == r.statements_total > 0


# ---------------------------------------------------------------------------------------------- reached 0 of N

def test_unreached_guard_is_reached_by_a_harness(tmp_path):
    cfg = project(tmp_path, PICK_OLD, PICK_NEW)
    _, before = check(cfg, "pick")
    assert before.status == diff.UNTESTED and "reached 0 of 1" in before.reason
    report = harness.submit(cfg, "pkg/r.py::pick", PICK_HARNESS)
    assert report.startswith("Valid") and "not reached: none" in report, report
    _, after = check(cfg, "pick")
    assert after.status == diff.DIFFERENT, after.reason


# ---------------------------------------------------------------------------------------------- validation refusals

@pytest.mark.parametrize("code, words", [
    (FEE_HARNESS.replace("from pkg.r import Book", "from pkg.nowhere import Book"), "every sample failed in the harness"),
    (FEE_HARNESS.replace("def generate(rng):\n",
                         "COUNT = [0]\n\n\ndef generate(rng):\n    COUNT[0] += 1\n    rng.int(0, COUNT[0])\n"),
     "not deterministic"),
    (FEE_HARNESS.replace("    return {", "    if rng.bool(0.6):\n        raise ValueError('no')\n    return {"),
     "samples got past the harness's own code"),
    (FEE_HARNESS.replace('TARGET = "pkg/r.py::fee"', 'TARGET = "pkg/r.py::other"'), "TARGET must be"),
    (FEE_HARNESS.replace("def generate(rng):", "def make(rng):"), "no generate(rng)"),
    ("def generate(rng)\n", "does not parse"),
])
def test_validation_refuses_bad_harnesses(tmp_path, code, words):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW)
    report = harness.submit(cfg, "pkg/r.py::fee", code)
    assert words in report and "Not stored" in report, report
    with ledger.locked(cfg.state_dir) as data:
        targets = engine.targets_for(cfg, "pkg/r.py", data)
    assert harness.stored(cfg, next(t for t in targets if t.qualname == "fee")) is None


def test_fourth_submission_is_refused(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW)
    bad = FEE_HARNESS.replace('"pkg/r.py::fee"', '"pkg/r.py::x"')
    for left in (2, 1, 0):
        assert f"{left} submissions left" in harness.submit(cfg, "pkg/r.py::fee", bad)
    refused = harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS)
    assert refused.startswith("Not accepted: 3 harnesses") and "untested" in refused


def test_target_must_be_a_changed_function(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW)
    with pytest.raises(harness.HarnessError, match="not a function or method this session changed"):
        harness.submit(cfg, "pkg/r.py::Book.__init__", FEE_HARNESS)
    with pytest.raises(harness.HarnessError, match="path/to/file.py::qualname"):
        harness.find_target(cfg, "fee")


# ---------------------------------------------------------------------------------------------------- shrinking

def test_difference_is_shrunk_to_a_minimal_recipe(tmp_path, monkeypatch):
    # Minimality is what is checked here, not speed: under a loaded full suite the default 10 s budget can stop first.
    monkeypatch.setattr(recipes, "SHRINK_BUDGET_S", 120.0)
    cfg = project(tmp_path, FEE_OLD, FEE_NEW)
    assert harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS).startswith("Valid")
    _, r = check(cfg, "fee")
    first = r.differences[0]
    assert first.get("shrunk"), first
    assert "shrunk from" in first["call"], first["call"]
    # The smallest record that still differs: one entry just past the boundary (Book([1001])).
    log = first["recipe"]["log"] if isinstance(first["recipe"], dict) else first["recipe"]
    assert [e[2] for e in log if e[0] in ("int", "const")] == [1, 1001], log


# ------------------------------------------------------------------------------------------- reuse and invalidation

def test_stored_harness_is_reused_until_the_old_code_changes(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW)
    assert harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS).startswith("Valid")
    targets, _ = check(cfg, "fee")
    t = next(t for t in targets if t.qualname == "fee")
    assert harness.stored(cfg, t) is not None
    items = harness.items_for(cfg, t, samples=4)
    assert [i["recipe"] for i in items] == [{"seed": s} for s in recipes.seeds("pkg/r.py::fee", 4)]
    # The baseline's code of fee changes (a new session on a new commit): the harness no longer applies.
    write_tree(cfg.state_dir / "baseline", {"pkg/r.py": FEE_OLD.replace("total = 0", "total = 0  # start")
                                            .replace("for e in", "for e in list")})
    with ledger.locked(cfg.state_dir) as data:
        t2 = next(t for t in engine.targets_for(cfg, "pkg/r.py", data) if t.qualname == "fee")
    assert harness.stored(cfg, t2) is None and harness.items_for(cfg, t2) == []


# ---------------------------------------------------------------------------------------------------- the wake (D2)

def test_request_is_made_once_per_target_per_edit(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW)
    targets, r = check(cfg, "fee")
    data: dict = {}
    asks = harness.requests_for(cfg, data, targets, [r])
    assert [t.qualname for t, _ in asks] == ["fee"]
    text = harness.ask_text(cfg, asks)
    assert "harness_request(target)" in text and "pkg/r.py::fee" in text
    assert harness.requests_for(cfg, data, targets, [r]) == []  # asked already for this edit
    # A new edit of the same function asks again.
    (tmp_path / "proj" / "pkg" / "r.py").write_text(FEE_NEW.replace("+ 1", "+ 2"))
    targets2, r2 = check(cfg, "fee")
    assert [t.qualname for t, _ in harness.requests_for(cfg, data, targets2, [r2])] == ["fee"]


def test_no_request_when_off_verified_or_capped(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW, request="off")
    targets, r = check(cfg, "fee")
    assert harness.requests_for(cfg, {}, targets, [r]) == []
    cfg = project(tmp_path / "b", PICK_OLD, PICK_OLD.replace("return -1", "return -2"))
    targets, r = check(cfg, "pick")
    assert r.status != diff.UNTESTED and harness.requests_for(cfg, {}, targets, [r]) == []
    cfg = project(tmp_path / "c", FEE_OLD, FEE_NEW, max_submissions=1)
    targets, r = check(cfg, "fee")
    harness.submit(cfg, "pkg/r.py::fee", "TARGET = 'x'\n")
    assert harness.requests_for(cfg, {}, targets, [r]) == []


def test_fresh_author_changes_only_the_text(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW, author="fresh")
    targets, r = check(cfg, "fee")
    text = harness.ask_text(cfg, harness.requests_for(cfg, {}, targets, [r]))
    assert "fresh subagent" in text


def test_request_text_names_the_cap_from_settings(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NEW, max_submissions=5)
    text = harness.request_text(cfg, harness.find_target(cfg, "pkg/r.py::fee"))
    assert "5 of 5 submissions left" in text and 'TARGET = "pkg/r.py::fee"' in text and "def generate(rng)" in text


# ---------------------------------------------------------------------------------------------------- MCP tools

def test_mcp_tools_answer(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from mcp_server import server
    cfg = project(tmp_path, FEE_OLD, FEE_NEW)
    monkeypatch.setattr(server, "_load", lambda: cfg)
    assert "Harness request for pkg/r.py::fee" in server.harness_request("pkg/r.py::fee")
    assert server.harness_request("fee").startswith("No request:")
    assert server.submit_harness("pkg/r.py::fee", FEE_HARNESS).startswith("Valid")
    assert server.submit_harness("pkg/nowhere.py::f", FEE_HARNESS).startswith("Not accepted:")


# --------------------------------------------------------------------- harness inputs survive the input limit (M4)

def test_harness_inputs_are_not_cut_at_the_input_limit(tmp_path):
    """Found in M4: a function whose own inputs already filled max_inputs lost every harness input when carving
    trimmed the list back to the limit from the end (the harness was stored and valid, and never ran)."""
    caller = "from pkg.r import pick\n\n\ndef use(k: int) -> int:\n    return pick(k + 1)\n"
    cfg = project(tmp_path, PICK_OLD, PICK_NEW)
    cfg.raw["behavioral_diff"]["max_inputs"] = 6
    write_tree(Path(cfg.root), {"pkg/use.py": caller})
    write_tree(cfg.state_dir / "baseline", {"pkg/use.py": caller})
    write_tree(Path(cfg.root), {"tests/test_use.py": "from pkg.use import use\n\n\ndef test_use():\n    assert use(3) == -1\n"})
    _, before = check(cfg, "pick")
    assert before.status == diff.UNTESTED and "reached 0 of 1" in before.reason
    assert harness.submit(cfg, "pkg/r.py::pick", PICK_HARNESS).startswith("Valid")
    targets, after = check(cfg, "pick")
    assert after.status == diff.DIFFERENT, after.reason
    assert (after.assurance or {}).get("samples") == "harness", after.assurance


def test_merge_and_edit_items_keep_harness_inputs_last():
    from runner import inputs as input_lib
    plain = [{"args": [i], "source": "generated"} for i in range(5)]
    h = [{"args": [], "source": "harness", "harness": "/x.py", "recipe": {"seed": s}} for s in range(3)]
    carved = [{"args": [100 + i], "source": "carved"} for i in range(4)]
    merged, counts = diff._merge_carved(plain + h, carved, 6)
    assert merged[-3:] == h and len(merged) == 6 and counts["added"] == 3
    got, added = input_lib.with_carved_edit_items({"qualname": "f", "kind": "function", "params": []}, plain + h, None,
                                                  None, 6)
    assert got == plain + h and added == 0
