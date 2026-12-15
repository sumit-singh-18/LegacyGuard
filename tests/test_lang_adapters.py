"""M1 of research plan v1: the language adapter seam (plan docs/research/2026-12-03-m1-plan.md). Python is the only real
adapter; a fake line-based adapter proves a second language can be registered and is used by the symbol diff, the
changed-target step of engine.targets_for and the unreached-statement explanation in runner.diff."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import lang
from guardlib import engine, symbol_diff, symbols
from lang.base import Call, LanguageAdapter, RunnerSpec, Symbol, TestPlan, sha
from runner import diff

from conftest import PLUGIN, write_tree


class FakeAdapter:
    """A toy language: a definition is a line `def <name>`, its body every line up to the next definition."""
    name = "fake"
    extensions = (".fake",)

    def __init__(self):
        self.chains: list = []

    def symbols(self, source):
        text = source.decode() if isinstance(source, bytes) else source
        lines = text.splitlines()
        starts = [i for i, ln in enumerate(lines) if re.match(r"def \w+$", ln)]
        out = []
        for k, i in enumerate(starts):
            end = (starts[k + 1] if k + 1 < len(starts) else len(lines)) - 1
            name = lines[i].split()[1]
            body = "\n".join(lines[i:end + 1])
            out.append(Symbol(name, "function", i + 1, end + 1, lines[i], sha(lines[i]), sha(body), [], [], body, sha("")))
        return out, []

    def has_errors(self, source):
        return False

    def changed_targets(self, rel, before, after):
        if before is None or after is None:
            return []
        return [diff.Target(rel, c.qualname, "function", [], sha(c.after.node_text))
                for c in symbol_diff.diff(before, after, rel) if c.kind == "body_changed"]

    def guard_chain(self, source, start, missed, executed=None):
        self.chains.append((start, missed))
        return [{"text": "fake chain"}]

    def insert_probes(self, source, lines):
        return source, {}

    def mutants(self, source, start, gate, limit, module_source=None):
        return []

    def runner(self):
        return RunnerSpec("fake", "fake-runner")

    def affected_tests(self, root, rel):
        return None


@pytest.fixture
def fake():
    adapter = FakeAdapter()
    lang.register(adapter)
    try:
        yield adapter
    finally:
        lang.unregister("fake")


# --------------------------------------------------------------------------------------------------------- registry

def test_python_is_registered_by_extension():
    py = lang.for_path("pkg/m.py")
    assert py is lang.get("python") and py.name == "python" and isinstance(py, LanguageAdapter)
    assert lang.for_path("pkg/M.PY") is py
    assert lang.for_path("README.md") is None and lang.for_path("Makefile") is None and lang.for_path(None) is None
    assert "python" in lang.names()


def test_register_refuses_a_claimed_extension_unless_replaced():
    class Other(FakeAdapter):
        name = "other"
        extensions = (".py",)
    with pytest.raises(ValueError, match="already handled by the python adapter"):
        lang.register(Other())
    py = lang.get("python")
    try:
        lang.register(Other(), replace=True)
        assert lang.for_path("m.py").name == "other"
    finally:
        lang.unregister("other")
        lang.register(py, replace=True)
    assert lang.for_path("m.py") is py


def test_fake_adapter_registers_and_unregisters(fake):
    assert lang.for_path("src/a.fake") is fake and isinstance(fake, LanguageAdapter)
    assert "fake" in lang.names() and "python" in lang.names()  # M5 adds typescript, tsx, javascript
    lang.unregister("fake")
    assert lang.for_path("src/a.fake") is None
    lang.register(fake)  # the fixture unregisters it again


def test_python_adapter_describes_its_runner_and_tests():
    py = lang.get("python")
    spec = py.runner()
    assert spec.name == "python-worker" and spec.stdlib_only and not spec.needs_build
    assert Path(spec.entry).name == "lg_worker.py" and Path(spec.entry).is_file()
    assert py.affected_tests("/r", "m.py") == TestPlan("pytest", "coverage_map")
    assert py.insert_probes("def f():\n    return 1\n", [2]) is None  # Python traces lines; no probes


# ------------------------------------------------------------------------------------------------- the fake is used

def test_symbol_diff_uses_the_adapter_for_the_path(fake):
    before, after = "def a\nx = 1\ndef b\ny = 1\n", "def a\nx = 2\ndef b\ny = 1\n"
    assert [(c.kind, c.qualname) for c in symbol_diff.diff(before, after, "m.fake")] == [("body_changed", "a")]
    assert symbol_diff.diff(before, after, "m.unknown") == []  # no adapter, no changes
    assert symbol_diff.diff("def f():\n    return 1\n", "def f():\n    return 2\n")[0].kind == "body_changed"  # Python


def test_targets_for_takes_changed_targets_from_the_adapter(fake, tmp_path, make_cfg):
    root = write_tree(tmp_path / "proj", {"src/m.fake": "def a\nx = 2\ndef b\ny = 1\n"})
    cfg = make_cfg(root)
    write_tree(cfg.state_dir / "baseline", {"src/m.fake": "def a\nx = 1\ndef b\ny = 1\n"})
    targets = engine.targets_for(cfg, "src/m.fake", {"findings": []})
    assert [(t.file, t.qualname) for t in targets] == [("src/m.fake", "a")]


def test_targets_for_without_an_adapter_gives_nothing(tmp_path, make_cfg):
    root = write_tree(tmp_path / "proj", {"src/m.txt": "def a\nx = 2\n"})
    cfg = make_cfg(root)
    write_tree(cfg.state_dir / "baseline", {"src/m.txt": "def a\nx = 1\n"})
    assert engine.targets_for(cfg, "src/m.txt", {"findings": []}) == []


def test_unreached_explanation_goes_through_the_adapter(fake):
    t = diff.Target("src/m.fake", "a", "function", [], "h", source="def a\nx = 1\n", source_start=1,
                    new_source="def a\nx = 2\n", new_source_start=1)
    r = diff.Result("src/m.fake", "a", diff.UNTESTED, "h", reason="inputs reached 0 of 1 changed statements")
    r.unreached_ranges = [(2, 2, False)]
    diff._explain_unreached(r, t, {"lines": []})
    assert fake.chains == [(1, [[2, 2]])] and r.reason.endswith("; fake chain")


# ------------------------------------------------------------------------------------------------------- the shim

def test_symbols_module_forwards_to_the_python_adapter():
    src = "class C:\n    @dec\n    def m(self, x: int = 1):\n        return g(x)\n"
    a, b = symbols.extract(src), lang.get("python").symbols(src)
    assert a == b and [s.qualname for s in a[0]] == ["C", "C.m"] and a[1][0].called_name == "g"
    assert symbols.Symbol is Symbol and symbols.Call is Call and symbols.sha("x") == sha("x")
    assert symbols.has_errors("def f(:\n") and not lang.get("python").has_errors("x = 1\n")


def test_only_the_python_adapter_binds_tree_sitter_python():
    binders = sorted(str(p.relative_to(PLUGIN)) for p in PLUGIN.rglob("*.py")
                     if re.search(r"^\s*(import|from)\s+tree_sitter_python\b", p.read_text(), re.M))
    assert binders == ["lang/python.py"], binders
