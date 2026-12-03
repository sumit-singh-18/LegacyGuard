"""/legacyguard:index under a project's pytest-cov addopts (Sprint 7.7 fixes F5/F6, docs/research/2026-12-sprint7-7-fixes-plan.md).

The coverage map must still map test-function pairs when the project's addopts start pytest-cov, must not let those
addopts write into the tree, and must name any file the suite changes in the tree (never undoing it). Fixtures are
generic git repos in tmp_path. Needs pytest-cov in the target interpreter (requirements-dev.txt pins it); the module
skips without it.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from indexer import __main__ as indexer_main
from indexer import coverage_map, db
from runner import affected_tests, os_sandbox

from conftest import PLUGIN, TARGET_PY, write_tree


def _has_cov() -> bool:
    done = subprocess.run([TARGET_PY, "-c", "import pytest_cov"], capture_output=True)
    return done.returncode == 0


pytestmark = pytest.mark.skipif(not _has_cov(), reason="pytest-cov is not installed in the target interpreter")

COV_INI = """[pytest]
pythonpath = .
addopts = --cov=pkg --cov-report=xml --cov-fail-under=99 --junitxml=junit.xml
"""
JUNIT = '<?xml version="1.0" encoding="utf-8"?>\n<testsuites name="kept by the project"></testsuites>\n'
CALC = """
def add(a, b):
    return a + b


def unused(a):
    return a * 2
"""
TESTS = """
from pkg.calc import add


def test_add_small():
    assert add(1, 2) == 3


def test_add_negative():
    assert add(-1, -2) == -3
"""


def git(root: Path, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout


def repo(tmp_path: Path, make_cfg, ini: str = COV_INI, extra: dict | None = None) -> object:
    files = {".gitignore": ".legacyguard/\n", "pytest.ini": ini, "junit.xml": JUNIT, "pkg/__init__.py": "",
             "pkg/calc.py": CALC, "tests/test_calc.py": TESTS, **(extra or {})}
    root = write_tree(tmp_path / "proj", files)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    return make_cfg(root)


def pairs(cfg) -> set:
    conn = db.connect(cfg.root)
    try:
        return {(r[0], r[1], r[2]) for r in conn.execute("SELECT test_id, file, qualname FROM test_cover")}
    finally:
        conn.close()


def status(root) -> str:
    return git(root, "status", "--porcelain")


def test_f5a_pairs_with_cov_addopts(tmp_path, make_cfg):
    cfg = repo(tmp_path, make_cfg)
    report = indexer_main.refresh(cfg, with_tests=True)
    tests = report["tests"]
    assert tests["rows"] > 0 and tests["status"] == "ok", tests
    add = {t for t, f, q in pairs(cfg) if (f, q) == ("pkg/calc.py", "add")}
    assert any(t.endswith("test_add_small") for t in add) and any(t.endswith("test_add_negative") for t in add), add
    assert tests["no_cov_retry"] is False


def test_f6a_tree_unchanged(tmp_path, make_cfg):
    cfg = repo(tmp_path, make_cfg)
    root = Path(cfg.root)
    before = status(root)
    report = indexer_main.refresh(cfg, with_tests=True)
    assert report["tests"]["rows"] > 0, report["tests"]
    assert status(root) == before
    assert (root / "junit.xml").read_text() == JUNIT
    assert not (root / "coverage.xml").exists() and not (root / ".coverage").exists()
    assert report["tests"]["changed_files"] == []


def test_f6b_changed_files_reported(tmp_path, make_cfg, capsys, monkeypatch):
    cfg = repo(tmp_path, make_cfg, extra={"tests/test_writes.py": """
        def test_writes_into_cwd():
            with open("out.txt", "w") as fh:
                fh.write("left by a test")
    """})
    report = indexer_main.refresh(cfg, with_tests=True)
    assert report["tests"]["changed_files"] == ["out.txt"], report["tests"]
    assert (Path(cfg.root) / "out.txt").read_text() == "left by a test"  # reported, never undone
    (Path(cfg.root) / "out.txt").unlink()  # the same bytes written again would not be a change
    sys.path.insert(0, str(PLUGIN / "scripts"))
    import lg
    monkeypatch.setattr(lg, "_cfg", lambda: cfg)
    lg.cmd_index(type("A", (), {"no_tests": False})())
    out = capsys.readouterr().out
    assert "The test suite changed these files in your tree: out.txt (LegacyGuard does not undo this)." in out, out


def test_f5b_no_cov_only_when_installed(tmp_path, make_cfg, monkeypatch):
    plain_ini = "[pytest]\npythonpath = .\n"
    cfg = repo(tmp_path, make_cfg, ini=plain_ini)
    monkeypatch.setattr(affected_tests, "pytest_available", lambda cfg, timeout=20: (True, False, False))
    seen = []
    real = os_sandbox.run

    def spy(cmd, *a, **kw):
        seen.append(list(cmd))
        return real(cmd, *a, **kw)

    monkeypatch.setattr(os_sandbox, "run", spy)
    report = indexer_main.refresh(cfg, with_tests=True)
    suite = [c for c in seen if "legacyguard_harvest" in c]
    assert suite and all("--no-cov" not in c for c in suite), suite
    assert report["tests"]["rows"] > 0 and report["tests"]["status"] == "ok", report["tests"]
    assert affected_tests.cov_flag(cfg, {}) == []


def test_f5c_zero_pairs_status(tmp_path, make_cfg, monkeypatch):
    cfg = repo(tmp_path, make_cfg)
    monkeypatch.setattr(coverage_map, "load_map", lambda conn, cfg, data_file: 0)
    report = indexer_main.refresh(cfg, with_tests=True)
    assert coverage_map.load_harvest(cfg), "the harvest recorded nothing"
    assert report["tests"]["status"] == coverage_map.ZERO_PAIRS
    assert report["tests"]["status"] != "ok"


@pytest.mark.parametrize("variant", ["autoload_off", "ini_no_cov", "env_no_pytest_cov", "forced_retry"])
def test_f5d_plugin_not_loaded(tmp_path, make_cfg, monkeypatch, variant):
    ini = "[pytest]\npythonpath = .\n" + ("addopts = -p no:cov\n" if variant == "ini_no_cov" else "")
    cfg = repo(tmp_path, make_cfg, ini=ini)
    if variant in ("autoload_off", "forced_retry"):
        monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    if variant == "env_no_pytest_cov":
        monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:pytest_cov")
    env = coverage_map.clean_env(cfg)
    assert affected_tests.cov_flag(cfg, env) == []
    if variant == "forced_retry":
        monkeypatch.setattr(affected_tests, "cov_flag", lambda *a, **kw: ["--no-cov"])
    report = indexer_main.refresh(cfg, with_tests=True)
    tests = report["tests"]
    assert tests["rows"] > 0 and tests["status"] == "ok", tests
    assert "unrecognized arguments" not in tests["tail"], tests
    assert tests["no_cov_retry"] is (variant == "forced_retry"), tests


def test_f5d_cov_flag_rules(tmp_path, make_cfg):
    cfg = repo(tmp_path, make_cfg, ini="[pytest]\naddopts = --cov=pkg\n")
    yes = (True, False, True)
    assert affected_tests.cov_flag(cfg, {}, probe=yes) == ["--no-cov"]
    assert affected_tests.cov_flag(cfg, {}, probe=(True, False, False)) == []
    assert affected_tests.cov_flag(cfg, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, probe=yes) == []
    assert affected_tests.cov_flag(cfg, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": ""}, probe=yes) == ["--no-cov"]
    assert affected_tests.cov_flag(cfg, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": "-p pytest_cov"},
                                   probe=yes) == ["--no-cov"]
    assert affected_tests.cov_flag(cfg, {"PYTEST_ADDOPTS": "--disable-plugin-autoload"}, probe=yes) == []
    assert affected_tests.cov_flag(cfg, {"PYTEST_ADDOPTS": "-pno:cov"}, probe=yes) == []
    root = Path(cfg.root)
    for name, text in (("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "-p no:cov"\n'),
                       ("tox.ini", "[pytest]\naddopts = --disable-plugin-autoload\n"),
                       ("setup.cfg", "[tool:pytest]\naddopts = -p no:pytest_cov\n")):
        (root / "pytest.ini").unlink(missing_ok=True)
        for other in ("pyproject.toml", "tox.ini", "setup.cfg"):
            (root / other).unlink(missing_ok=True)
        (root / name).write_text(text)
        assert affected_tests.cov_flag(cfg, {}, probe=yes) == [], name


def test_f6d_already_dirty_junit(tmp_path, make_cfg):
    cfg = repo(tmp_path, make_cfg, extra={"notes.txt": "kept\n", "tests/test_rewrite.py": """
        def test_rewrites_junit():
            with open("junit.xml", "a") as fh:
                fh.write("<!-- rewritten by the suite -->\\n")
    """})
    root = Path(cfg.root)
    (root / "junit.xml").write_text(JUNIT + "<!-- edited by the developer -->\n")
    (root / "notes.txt").write_text("kept, edited\n")
    (Path(cfg.state_dir) / "scratch.txt").write_text("ours")
    before = status(root)
    assert " M junit.xml" in before and " M notes.txt" in before
    report = indexer_main.refresh(cfg, with_tests=True)
    assert status(root) == before  # same status lines: only the fingerprint shows the rewrite
    changed = report["tests"]["changed_files"]
    assert changed == ["junit.xml"], report["tests"]
    assert not any(p.startswith(".legacyguard") for p in changed)
