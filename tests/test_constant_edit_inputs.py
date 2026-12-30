"""Inputs aimed at a changed module constant (2026-12-16): the functions that read it are the edit's only code."""
import os
import subprocess
import sys
from pathlib import Path

from conftest import write_tree
from runner import diff, inputs


def _run(tmp_path, make_cfg, old, new):
    root = write_tree(tmp_path / "proj", {"pkg/__init__.py": "", "pkg/m.py": new})
    base = write_tree(tmp_path / "base", {"pkg/__init__.py": "", "pkg/m.py": old})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0})
    targets = diff.changed_targets("pkg/m.py", old, new)
    return {r.qualname: r for r in diff.run(cfg, str(base), str(root), targets, harvest={})}


PATTERN = 'import re\n\n_BAD = re.compile(r"[\\x00-\\x08]")\n\n\ndef clean(text: str) -> str:\n    return _BAD.sub("", text)\n'


def test_changed_pattern_constant(tmp_path, make_cfg):
    new = PATTERN.replace("\\x08]", "\\x08\\ufffe\\uffff]")
    assert new != PATTERN
    r = _run(tmp_path, make_cfg, PATTERN, new)["clean"]
    assert r.status == diff.DIFFERENT, r.reason


def test_renamed_pattern_constant(tmp_path, make_cfg):
    new = PATTERN.replace("\\x08]", "\\x08\\ufffe]").replace("_BAD", "_INVALID")
    r = _run(tmp_path, make_cfg, PATTERN, new)["clean"]
    assert r.status == diff.DIFFERENT, r.reason


def test_the_character_table_is_built_before_the_drawing_limit_starts(tmp_path):
    # A slow machine spent the whole limit on the table and lost every sample, so the edit passed (CI, 2026-12-30).
    code = """
import contextlib, pathlib, sys
sys.path.insert(0, sys.argv[1])
from runner import inputs
store, seen = pathlib.Path(sys.argv[2]), []

@contextlib.contextmanager
def limit(seconds):
    if seconds == inputs.REGEX_DRAW_S:
        seen.append(any(store.rglob("*charmap*")))
    yield

inputs._time_limit = limit
got = inputs._regex_samples([{"old": "[0-4]", "new": "[0-5]", "fn": "sub"}], store)
print(seen, bool(got))
"""
    store = tmp_path / "store"
    done = subprocess.run([sys.executable, "-I", "-c", code, str(Path(inputs.__file__).resolve().parent.parent), str(store)],
                          capture_output=True, text=True, timeout=120, env={**os.environ, "HYPOTHESIS_STORAGE_DIRECTORY": str(store)})
    assert done.stdout.strip() == "[True] True", done.stdout + done.stderr


def test_changed_words_and_limits(tmp_path, make_cfg):
    words = 'SKIP = ("draft", "void")\nTOP = 5000\n\n\ndef skip(kind: str) -> bool:\n    return kind in SKIP\n\n\ndef over(n: int) -> bool:\n    return n >= TOP\n\n\ndef same(n: int) -> int:\n    return n\n'
    got = _run(tmp_path, make_cfg, words, words.replace('"void"', '"void", "parked"').replace("5000", "5017"))
    assert set(got) == {"skip", "over"}
    assert got["skip"].status == diff.DIFFERENT and got["over"].status == diff.DIFFERENT, (got["skip"].reason, got["over"].reason)


def test_constant_texts_only_for_readers():
    old, new = "A = 1\nB = 2\n\ndef f(x):\n    return A\n", "A = 3\nB = 4\n\ndef f(x):\n    return A\n"
    (t,) = diff.changed_targets("m.py", old, new)
    assert t.edit_text == ("A = 1", "A = 3") and t.source == "def f(x):\n    return A"
