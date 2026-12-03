"""Follow-ups from the 7.7 fix review (2026-12-03): the pytest-cov probe stays inside the caller's limit, pytest 9's
pytest.toml / .pytest.toml addopts are read, and the coverage map's tree check fails open. No pytest-cov needed."""
from __future__ import annotations

import time

from indexer import coverage_map
from runner import affected_tests

from conftest import write_tree

YES = (True, False, True)


def test_pytest_toml_addopts_read_first(tmp_path):
    root = write_tree(tmp_path / "p", {
        "pytest.toml": '[pytest]\naddopts = ["-p", "no:cov", "-q"]\n',
        "pytest.ini": "[pytest]\naddopts = --cov=pkg\n",
    })
    assert affected_tests.ini_addopts(str(root)) == "-p no:cov -q"


def test_dot_pytest_toml_string_addopts(tmp_path):
    root = write_tree(tmp_path / "p", {".pytest.toml": '[pytest]\naddopts = "-p no:cov"\n',
                                       "setup.cfg": "[tool:pytest]\naddopts = --cov=pkg\n"})
    assert affected_tests.ini_addopts(str(root)) == "-p no:cov"


def test_empty_pytest_toml_is_still_the_config_file(tmp_path):
    # pytest uses pytest.toml even when it has no [pytest] table, so pyproject's addopts are not read
    root = write_tree(tmp_path / "p", {"pytest.toml": "# nothing\n",
                                       "pyproject.toml": '[tool.pytest.ini_options]\naddopts = "-p no:cov"\n'})
    assert affected_tests.ini_addopts(str(root)) == ""


def test_pytest_toml_no_cov_turns_the_flag_off(tmp_path, make_cfg):
    root = write_tree(tmp_path / "p", {"pytest.toml": '[pytest]\naddopts = ["-p", "no:cov"]\n', "m.py": "X = 1\n"})
    cfg = make_cfg(root)
    assert affected_tests.cov_flag(cfg, {}, probe=YES) == []


def test_probe_gets_what_is_left_of_the_limit(tmp_path, make_cfg, monkeypatch):
    cfg = make_cfg(write_tree(tmp_path / "p", {"m.py": "X = 1\n"}))
    seen = []

    def fake(cfg_, timeout=20):
        seen.append(timeout)
        return YES
    monkeypatch.setattr(affected_tests, "pytest_available", fake)
    began = time.monotonic() - 3
    assert affected_tests.cov_flag(cfg, {}, probe_timeout=affected_tests.probe_budget(5, began)) == ["--no-cov"]
    assert seen and 0 < seen[0] <= 2.0  # 5 s limit, 3 s already used
    assert affected_tests.probe_budget(600, time.monotonic()) == 20.0  # never more than 20 s


def test_no_time_left_skips_the_probe(tmp_path, make_cfg, monkeypatch):
    cfg = make_cfg(write_tree(tmp_path / "p", {"m.py": "X = 1\n"}))
    monkeypatch.setattr(affected_tests, "pytest_available", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))
    assert affected_tests.cov_flag(cfg, {}, probe_timeout=0) == []


def test_tree_state_fails_open(tmp_path, make_cfg, monkeypatch):
    cfg = make_cfg(write_tree(tmp_path / "p", {"m.py": "X = 1\n"}))

    def boom(*a, **k):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad path")
    monkeypatch.setattr(coverage_map, "_tree_state", boom)
    assert coverage_map.tree_state(cfg) is None
