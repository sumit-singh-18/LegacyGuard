"""M5: tsconfig path aliases, the project's own node:test files, and re-checks after a revert (TS/JS)."""
import sys

import pytest

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

from conftest import PLUGIN, write_tree  # noqa: E402
from guardlib import engine, ledger  # noqa: E402
from runner import diff as differ, node_diff, node_tests, ts_config  # noqa: E402

pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"),
                                reason="needs Node with type stripping")

TSCONFIG = """{
  // comments, a URL in a string and trailing commas are all fine
  "extends": "./base",
  "compilerOptions": { "paths": { "@/*": ["./src/*"], "@deep/*": ["./missing/*", "./src/deep/*"], }, },
}"""
BASE = '{"compilerOptions": {"baseUrl": "."}, "docs": "https://example.com/*x*/"}'
RATE = "export class Rate { constructor(public pct: number) {} }\nexport const base = (n: number) => n;\n"
APPLY = """import { Rate } from "@/rate";
import { deep } from "@deep/d.js";

export function apply(r: Rate, n: number): number {
  return deep(n) + r.pct;
}
"""
DEEP = "export function deep(n: number): number { return n * 2; }\n"
USE = 'import { apply } from "src/apply";\nimport { Rate } from "@/rate";\nexport function use(n: number): number { return apply(new Rate(1), n); }\n'
TEST = """import { test, describe, it } from "node:test";
import assert from "node:assert";
import { use } from "@/use";
describe("use", () => {
  it("adds", () => { assert.equal(use(2), 5); });
  it("is a number", () => { assert.equal(typeof use(2), "number"); });
  it("was broken before", () => { assert.equal(use(2), 99); });
});
"""
FILES = {"tsconfig.json": TSCONFIG, "base.json": BASE, "src/rate.ts": RATE, "src/apply.ts": APPLY,
         "src/deep/d.ts": DEEP, "src/use.ts": USE, "tests/use.test.ts": TEST, "package.json": '{"type": "module"}'}


def project(tmp_path, make_cfg, **edits):
    root = write_tree(tmp_path / "p", {**FILES, **{k.replace("__", "/") + ".ts": v for k, v in edits.items()}})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0})
    write_tree(cfg.state_dir / "baseline", FILES)
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    return root, cfg


def test_alias_table_and_candidates(tmp_path):
    root = write_tree(tmp_path, {"tsconfig.json": TSCONFIG, "base.json": BASE})
    table = ts_config.aliases(str(root))
    assert ts_config.candidates(table, "src/a.ts", "@/rate") == ["src/rate", "@/rate"]
    assert ts_config.candidates(table, "src/a.ts", "@deep/d")[:2] == ["missing/d", "src/deep/d"]
    assert ts_config.aliases(str(tmp_path / "none")) == []


def test_aliased_imports_run_and_callers_are_found_through_them(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, src__apply=APPLY.replace("+ r.pct", "- r.pct"))
    targets = engine.targets_for(cfg, "src/apply.ts", {})
    assert [(t.qualname, t.via) for t in targets] == [("apply", ""), ("use", "calls apply")]
    for r in node_diff.run_targets(cfg, str(cfg.state_dir / "baseline"), str(root), targets):
        assert r.status == differ.DIFFERENT, r.reason


def test_own_tests_regression_is_reported_once_and_clears(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, src__apply=APPLY.replace("+ r.pct", "- r.pct"))
    assert node_tests.select(str(root), "src/apply.ts") == ["tests/use.test.ts"]  # through src/use.ts
    targets = engine.targets_for(cfg, "src/apply.ts", {})
    (wake,) = engine.affected_tests(cfg, "src/apply.ts", targets, "h1")  # only the test that passed before
    assert "tests/use.test.ts::use > adds" in wake and "The test imports src/apply.ts" in wake
    assert engine.affected_tests(cfg, "src/apply.ts", targets, "h1") == []
    (root / "src/apply.ts").write_text(APPLY)
    assert engine.affected_tests(cfg, "src/apply.ts", targets, "h2") == []
    (f,) = [f for f in ledger.load(cfg.state_dir)["findings"] if f["kind"] == "test_regression"]
    assert f["state"] == "resolved"


def test_a_test_file_that_no_longer_loads_is_a_regression(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, src__apply=APPLY.replace("export function apply", "export function applied"))
    found, _, _ = node_tests.compare(cfg, str(cfg.state_dir / "baseline"), str(root), ["tests/use.test.ts"], {}, 60)
    assert {r["nodeid"].split("::")[1] for r in found} == {"use > adds", "use > is a number"}
    assert all("no longer loads" in r["message"] and "apply" in r["message"] for r in found)


def test_a_revert_clears_the_open_differences(tmp_path, make_cfg, monkeypatch):
    sys.path.insert(0, str(PLUGIN / "scripts"))
    try:
        import _common
        import post_edit
    finally:
        sys.path.remove(str(PLUGIN / "scripts"))
    root, cfg = project(tmp_path, make_cfg, src__apply=APPLY.replace("+ r.pct", "- r.pct"))
    monkeypatch.setattr(post_edit, "load_guard", lambda event, fp=None: (str(root), cfg))
    event = {"tool_input": {"file_path": str(root / "src/apply.ts")}, "cwd": str(root)}
    with pytest.raises(_common.Wake) as woke:
        post_edit.handle(event)
    assert "test regression" in str(woke.value)

    def open_items():
        return {f["item"] for f in ledger.load(cfg.state_dir)["findings"] if f["state"] == "open"}
    assert "apply" in open_items() and "use" not in open_items()  # a caller does not repeat its source's difference
    (root / "src/apply.ts").write_text(APPLY)
    post_edit.handle(event)
    assert open_items() == set()


def test_an_open_caller_difference_is_rechecked_after_a_revert(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg)  # nothing differs from the baseline any more
    data = {"findings": [{"kind": "behavior_difference", "state": "open", "file": "src/use.ts", "item": "use",
                          "via": "calls apply", "via_file": "src/apply.ts", "callees": ["apply"]}]}
    (t,) = engine.targets_for(cfg, "src/apply.ts", data)
    assert (t.file, t.qualname, t.via) == ("src/use.ts", "use", "calls apply")
    (r,) = node_diff.run_targets(cfg, str(cfg.state_dir / "baseline"), str(root), [t])
    assert r.status == differ.DONE and r.via == "calls apply", r.reason


def test_functions_importing_a_changed_constant_are_checked(tmp_path, make_cfg):
    files = {"src/re.ts": "export const PROTO = /^\\w+:/;\nexport const LIMIT = 3;\n",
             "src/url.ts": 'import { PROTO as P, LIMIT } from "./re";\nexport function has(s: string): boolean {\n  return P.test(s);\n}\n'
                           "export function cap(n: number): number {\n  return Math.min(n, LIMIT);\n}\n",
             "src/ns.ts": 'import * as re from "./re";\nexport function many(s: string[]) {\n  return s.filter((x) => re.PROTO.test(x)).length;\n}\n'}
    root = write_tree(tmp_path / "p", {**files, "src/re.ts": files["src/re.ts"].replace("\\w+:", "\\w{2,}:")})
    cfg = make_cfg(root)
    write_tree(cfg.state_dir / "baseline", files)
    targets = engine.targets_for(cfg, "src/re.ts", {"findings": []})
    assert {(t.file, t.qualname, t.via) for t in targets} == {
        ("src/url.ts", "has", "reads the constant PROTO"), ("src/ns.ts", "many", "reads the constant PROTO")}
    got = {r.qualname: r for r in node_diff.run_targets(cfg, str(cfg.state_dir / "baseline"), str(root), targets)}
    assert got["has"].status == differ.DIFFERENT, got["has"].reason
    assert got["has"].statements_reached and got["has"].via_file == "src/re.ts"
    (root / "src/re.ts").write_text(files["src/re.ts"])
    data = {"findings": [{"kind": "behavior_difference", "state": "open", "file": "src/url.ts", "item": "has",
                          "via": "reads the constant PROTO", "via_file": "src/re.ts", "callees": ["PROTO"]}]}
    (t,) = engine.targets_for(cfg, "src/re.ts", data)
    (r,) = node_diff.run_targets(cfg, str(cfg.state_dir / "baseline"), str(root), [t])
    assert t.qualname == "has" and r.status == differ.DONE, r.reason
