"""Hooks fail open, so a name nobody defined shows up only as a check that quietly did less. Found here instead."""
import ast
import builtins
import dis
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted(p.relative_to(ROOT).as_posix() for d in ("legacyguard", "tools") for p in (ROOT / d).rglob("*.py"))


def undefined(source: str) -> set[str]:
    tree = ast.parse(source)
    if any(isinstance(n, ast.ImportFrom) and n.names[0].name == "*" for n in ast.walk(tree)):
        return set()
    code = compile(source, "x", "exec")
    loaded, stored, stack = set(), set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__builtins__", "__spec__"}, [code]
    while stack:
        c = stack.pop()
        stack += [k for k in c.co_consts if isinstance(k, types.CodeType)]
        for i in dis.get_instructions(c):
            if i.opname == "STORE_GLOBAL" or (i.opname == "STORE_NAME" and c is code):
                stored.add(i.argval)
            elif i.opname == "LOAD_GLOBAL":
                loaded.add(i.argval)
    return loaded - stored


@pytest.mark.parametrize("path", FILES)
def test_every_global_name_exists(path):
    assert not undefined((ROOT / path).read_text())


def test_the_check_sees_a_missing_import():
    assert undefined("def f():\n    return node_diff.x\n") == {"node_diff"}
    assert not undefined("import a\nX = 1\ndef f():\n    global Y\n    Y = X\n    return a.b(Y, len)\n")
