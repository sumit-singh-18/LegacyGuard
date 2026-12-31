"""tools/ts_replay.py and tools/ts_oracle.py, the parts that need no clone."""
import json
import subprocess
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


def test_the_replay_tool_checks_in_the_trees_of_a_session(tmp_path, monkeypatch):
    """Baseline and project are git trees, as in a session: file lists, and with them the test files live replay picks, come
    from git. The tests are the parent's, the source is the commit's."""
    from guardlib import baseline
    from runner import diff, js_live, node_tests
    repo = tmp_path / "repo"
    names = [f"t{i}" for i in (5, 2, 9, 1, 7, 3)]
    files = {"src/a.ts": "export const f = (n: number) => n * 2;\n", ".gitattributes": "test export-ignore\n",
             **{f"test/{n}.test.ts": 'import test from "node:test";\nimport { f } from "../src/a";\ntest("x", () => { f(1); });\n' for n in names}}
    for k, v in files.items():
        (repo / k).parent.mkdir(parents=True, exist_ok=True)
        (repo / k).write_text(v)

    def git(*a, at=repo):
        return subprocess.run(["git", "-C", str(at), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "old")
    (repo / "src/a.ts").write_text(files["src/a.ts"].replace("n * 2", "2 * n"))
    (repo / "test/t2.test.ts").write_text("// gone\n")
    git("commit", "-qam", "new")
    seen = []

    def run(cfg, base, root, targets):
        assert Path(base) == baseline.baseline_dir(cfg) and Path(git("rev-parse", "--show-toplevel", at=base)) == Path(base).resolve()
        assert "2 * n" in (Path(root) / "src/a.ts").read_text() and "n * 2" in (Path(base) / "src/a.ts").read_text()
        assert git("status", "--porcelain", at=root) == "M src/a.ts"
        seen.append(node_tests.select(base, "src/a.ts", ["f"], js_live.MAX_FILES))
        return [diff.Result(t.file, t.qualname, diff.UNTESTED, t.code_hash) for t in targets]
    monkeypatch.setattr(diff, "run", run)
    row = ts_replay.replay(str(repo), "HEAD", "src/*.ts", session=True)
    assert [r["target"] for r in row["results"]] == ["src/a.ts::f"] and seen == [[f"test/{n}.test.ts" for n in ("t1", "t2", "t3", "t5")]]
    assert not (repo / ".legacyguard").exists() and git("worktree", "list").count("\n") == 0


def test_the_tests_replay_tool_picks_as_the_hook_does(tmp_path, make_cfg):
    import ts_tests_replay
    from guardlib import baseline
    root = tmp_path / "p"
    body = 'import test from "node:test";\nimport { %s } from "../src/index";\ntest("x", () => { %s(1); });\n'
    files = {"src/index.ts": 'export * from "./a";\n', "src/a.ts": "".join(f"export const f{i} = (n: number) => n * 2;\n" for i in range(10)),
             **{f"test/t{i}.test.ts": body % (f"f{i}", f"f{i}") for i in range(10)}}
    for k, v in files.items():
        (root / k).parent.mkdir(parents=True, exist_ok=True)
        (root / k).write_text(v)
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(root), *args], check=True)
    cfg = make_cfg(root)
    baseline.create(cfg)
    (root / "src/index.ts").write_text('export { f1 } from "./a";\n')
    assert ts_tests_replay.pick(cfg, ["src/index.ts"]) == []
    (root / "src/a.ts").write_text(files["src/a.ts"].replace("f9 = (n: number) => n * 2", "f9 = (n: number) => n * 3"))
    assert ts_tests_replay.pick(cfg, ["src/index.ts", "src/a.ts"])[0] == "test/t9.test.ts"
