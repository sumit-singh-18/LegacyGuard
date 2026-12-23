"""The same break made again after it was fixed: its finding opens again and wakes (identity is the code's hash, so the
ledger already knows it). And an undone edit clears a failing project test even when no function is left to re-check."""
import sys

import pytest

from conftest import PLUGIN, write_tree
from guardlib import engine, ledger
from indexer import db

OLD = "def fee(n: int):\n    return n * 2\n"
BAD = OLD.replace("* 2", "* 3")
WORSE = OLD.replace("* 2", "* 5")
TEST = "from bank.core import fee\n\n\ndef test_fee():\n    assert fee(2) == 4\n"


@pytest.fixture
def project(tmp_path, make_cfg):
    files = {"bank/__init__.py": "", "bank/core.py": OLD, "tests/test_core.py": TEST, "conftest.py": ""}
    root = write_tree(tmp_path / "p", files)
    cfg = make_cfg(root, behavioral_diff={"mutants": 0, "live": {"enabled": False}}, harness={"enabled": False})
    write_tree(cfg.state_dir / "baseline", files)
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    return root, cfg


@pytest.fixture
def edit(project, monkeypatch):
    sys.path.insert(0, str(PLUGIN / "scripts"))
    try:
        import _common
        import post_edit
    finally:
        sys.path.remove(str(PLUGIN / "scripts"))
    root, cfg = project
    monkeypatch.setattr(post_edit, "load_guard", lambda event, fp=None: (str(root), cfg))

    def do(text):
        """The wake text of an edit, or None when it did not wake."""
        (root / "bank/core.py").write_text(text)
        try:
            post_edit.handle({"tool_input": {"file_path": str(root / "bank/core.py")}, "cwd": str(root)})
        except _common.Wake as woke:
            return str(woke)
        return None
    return do


def states(cfg, kind):
    return [f["state"] for f in ledger.load(cfg.state_dir)["findings"] if f["kind"] == kind]


def test_the_same_break_after_a_fix_wakes_again(project, edit):
    _, cfg = project
    assert "fee" in edit(BAD)
    assert edit(OLD) is None and states(cfg, "behavior_difference") == ["resolved"]
    assert "fee" in (edit(BAD) or ""), states(cfg, "behavior_difference")
    assert states(cfg, "behavior_difference") == ["open"]
    assert edit(BAD + "\n# a comment\n") is None  # still open, already said


def test_going_back_to_an_earlier_break_wakes_again(project, edit):
    _, cfg = project
    assert edit(BAD) and edit(WORSE)
    assert states(cfg, "behavior_difference") == ["superseded", "open"]
    assert "6" in (edit(BAD) or "")
    assert states(cfg, "behavior_difference") == ["open", "superseded"]


def cover(root):
    conn = db.connect(str(root))
    conn.execute("INSERT INTO test_cover(test_id, file, qualname) VALUES (?,?,?)", ("tests.test_core.test_fee", "bank/core.py", "fee"))
    conn.commit()
    conn.close()


def test_a_failing_test_clears_on_revert_without_targets_and_opens_again(project, edit, monkeypatch):
    root, cfg = project
    cover(root)
    # The function itself could not be checked, so only its test shows the break.
    from runner import diff
    real = diff.run
    monkeypatch.setattr(diff, "run", lambda *a, **k: [diff.Result(t.file, t.qualname, t.code_hash, diff.UNTESTED, reason="needs a database") for t in a[3]])
    assert "test regression" in edit(BAD)
    assert states(cfg, "test_regression") == ["open"]
    assert edit(OLD) is None
    assert states(cfg, "test_regression") == ["resolved"]
    assert "test regression" in (edit(BAD) or "")
    assert states(cfg, "test_regression") == ["open"]
    assert real is not diff.run


def test_a_comment_edit_repeats_nothing_about_a_test_that_still_fails(project, edit):
    root, cfg = project
    cover(root)
    assert edit(BAD)
    assert edit(BAD + "\n# note\n") is None
    assert states(cfg, "test_regression").count("open") == 1


def test_failing_tests_beyond_the_first_two_are_counted(project, edit, monkeypatch):
    monkeypatch.setattr(engine, "affected_tests", lambda *a: ["one", "two", "three", "four", "five"])
    text = edit(BAD)
    assert "two" in text and "three" not in text and "3 more of the project's tests passed on the session baseline" in text
