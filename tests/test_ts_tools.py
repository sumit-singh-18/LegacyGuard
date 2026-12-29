"""tools/ts_replay.py and tools/ts_oracle.py, the parts that need no clone."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import ts_oracle  # noqa: E402
import ts_replay  # noqa: E402


@pytest.mark.parametrize("path, test", [
    ("src/Shop.ts", False), ("src/Shop.spec.ts", True), ("src/Shop.test.ts", True), ("src/__tests__/shop.ts", True),
    ("src/__fixtures__/helper.ts", True), ("src/__snapshots__/Shop.spec.ts.snap", True), ("src/testing/shop.ts", False)])
def test_test_files_beside_the_source(path, test):
    assert ts_replay.is_test(path) is test


def test_type_checks_are_turned_off_in_package_json(tmp_path):
    f = tmp_path / "package.json"
    f.write_text(json.dumps({"name": "shop", "jest": {"preset": "ts-jest", "globals": {"ts-jest": {"tsconfig": "a.json"}, "X": 1}}}))
    ts_replay.no_type_checks(tmp_path)
    assert json.loads(f.read_text()) == {"name": "shop", "jest": {"preset": "ts-jest", "globals": {
        "ts-jest": {"tsconfig": "a.json", "diagnostics": False}, "X": 1}}}


def test_a_package_without_jest_settings_is_left_alone(tmp_path):
    f = tmp_path / "package.json"
    f.write_text('{"name":"shop"}')
    ts_replay.no_type_checks(tmp_path)
    assert f.read_text() == '{"name":"shop"}'


def test_tests_sharing_a_name_pass_only_together():
    def row(status):
        return {"fullName": "adds", "status": status}
    report = {"testResults": [{"name": "/x/a.spec.ts", "assertionResults": [row("passed"), row("failed"), row("passed")]}]}
    assert ts_oracle.statuses(report) == {"a.spec.ts::adds": "failed"}
