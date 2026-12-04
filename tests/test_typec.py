"""M4: the type-C builder (tools/typec.py) applies rope refactorings that keep behaviour."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("rope")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import typec  # noqa: E402

SRC = '''
def total(items, rate):
    subtotal = 0
    for x in items:
        subtotal += x
    tax = subtotal * rate
    count = len(items)
    final = subtotal + tax
    return final * 2 + count
'''


def _repo(tmp_path) -> Path:
    root = tmp_path / "r"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "m.py").write_text(SRC.lstrip())
    for cmd in (["init", "-q"], ["add", "-A"], [*typec.GIT_ID, "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(root), *cmd], check=True)
    return root


@pytest.mark.parametrize("op", typec.OPS)
def test_each_operation_keeps_behaviour(tmp_path, op):
    root = _repo(tmp_path)
    assert typec.apply(root, "pkg/m.py", "total", op), op
    after = (root / "pkg" / "m.py").read_text()
    assert after != SRC.lstrip()
    ns_old, ns_new = {}, {}
    exec(SRC, ns_old)
    exec(after, ns_new)
    for items, rate in (([], 0.1), ([1, 2, 3], 0.5), ([10], 2)):
        assert ns_old["total"](items, rate) == ns_new["total"](items, rate)


def test_inline_skips_compound_values(tmp_path):
    # rope 1.16.0 would inline `final = subtotal + tax` into `final * 2` as `subtotal + tax * 2`: only atoms inline.
    fn = dict(typec.functions(SRC))["total"]
    kind, offset = typec._plan("inline-local", SRC, fn)
    assert SRC[offset:offset + 5] == "count"


def test_names_used_in_comprehensions_are_left_alone():
    src = "def f(d):\n    out = []\n    for key in d:\n        out.append(key)\n    n = 1\n    return ','.join(key for key in out), n\n"
    fn = dict(typec._all_defs(src))["f"]
    assert "key" not in typec._locals(fn) and "out" not in typec._locals(fn) and "n" in typec._locals(fn)


def test_function_selection_rule():
    got = dict(typec.functions(SRC + "\nclass C:\n    def __init__(self):\n        pass\n    def short(self):\n        return 1\n"))
    assert list(got) == ["total"]  # dunders and functions under MIN_STATEMENTS are left out
