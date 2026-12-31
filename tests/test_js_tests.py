"""M5 Tier 1: the project's own vitest and jest tests, on the baseline and on the edited code.

The real tools are used when LEGACYGUARD_TEST_JS names a folder whose node_modules holds vitest and jest (CI installs
them); the rest runs with a small stand-in that writes the same report."""
import json
import os
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

from conftest import write_tree  # noqa: E402
from guardlib import engine, ledger  # noqa: E402
from runner import js_tests, node_diff, node_tests, scratch  # noqa: E402

pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")

REAL = os.environ.get("LEGACYGUARD_TEST_JS")
RATE = "export function fee(n) { return n * 2; }\n"
TEST = """describe("fee", () => {
  it("doubles", () => { expect(fee(2)).toBe(4); });
  it("is a number", () => { expect(typeof fee(2)).toBe("number"); });
  it("was broken before", () => { expect(fee(2)).toBe(99); });
  it.skip("later", () => {});
});
"""
VITEST = 'import { describe, it, expect } from "vitest";\nimport { fee } from "../src/rate";\n' + TEST
JEST = 'const { fee } = require("../src/rate");\n' + TEST
# Reads the test's import, calls fee(2), and writes jest's report: what the real tools do, minus everything else.
FAKE = """import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { pathToFileURL } from "node:url";
const args = process.argv.slice(2);
const path = args.find((a) => a.startsWith("/"));
const out = args.find((a) => a.startsWith("--outputFile=")).slice(13);
const spec = readFileSync(path, "utf8").match(/from "(\\.[^"]+|@ws[^"]+)"/)[1];
const at = spec.startsWith(".") ? resolve(dirname(path), spec) + ".js" : resolve(process.cwd(), "node_modules", spec, "index.js");
let suite;
try {
  const m = await import(pathToFileURL(at));
  if (!m.fee) throw new SyntaxError("no export named fee");
  const ok = m.fee(2) === 4;
  suite = { status: ok ? "passed" : "failed", assertionResults: [{ ancestorTitles: ["fee"], title: "doubles",
    status: ok ? "passed" : "failed", failureMessages: ok ? [] : [`AssertionError: got ${m.fee(2)} at ${path}`] }] };
} catch (e) { suite = { status: "failed", message: String(e), assertionResults: [] }; }
writeFileSync(out, JSON.stringify({ testResults: [{ name: path, ...suite }] }));
"""


def fake_tool(name="vitest"):
    return {f"node_modules/{name}/package.json": json.dumps({"name": name, "bin": {name: "./cli.mjs"}}), f"node_modules/{name}/cli.mjs": FAKE}


def project(tmp_path, make_cfg, files, new, extra=None):
    """The working tree holds `files` with `new` on top, plus `extra` (installed things); the baseline holds `files`."""
    root = write_tree(tmp_path / "p", {**files, **new, **(extra or {})})
    cfg = make_cfg(root)
    write_tree(cfg.state_dir / "baseline", files)
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    return root, cfg


def compare(cfg, root, files, cache=None):
    return node_tests.compare(cfg, str(cfg.state_dir / "baseline"), str(root), files, {} if cache is None else cache, 90)


def test_which_tool_runs_a_file(tmp_path):
    write_tree(tmp_path, {
        "package.json": '{"devDependencies": {"jest": "1", "vitest": "1"}, "scripts": {"test": "jest --ci"}}',
        "pkg/a/package.json": '{"name": "a"}', "pkg/a/vitest.config.ts": "", "pkg/b/package.json": '{"jest": {}}',
        "other/package.json": '{"devDependencies": {"mocha": "1"}}', "bad/package.json": "{"})
    of = lambda f, text: js_tests.runner_of(str(tmp_path), f, text)  # noqa: E731
    assert of("test/x.test.ts", TEST) == ("jest", ".")  # the test script decides
    assert of("pkg/a/test/x.test.ts", TEST) == ("vitest", "pkg/a")
    assert of("pkg/b/x.test.ts", TEST) == ("jest", "pkg/b")
    assert of("pkg/a/x.test.ts", 'import { it } from "@jest/globals";') == ("jest", ".")  # the import wins over the folder
    assert of("bad/x.test.ts", TEST) == ("jest", ".")
    assert of("test/helper.ts", "export const describeIt = 1;\n") is None
    lone = write_tree(tmp_path / "lone", {"package.json": '{"devDependencies": {"mocha": "1"}}'})
    assert js_tests.runner_of(str(lone), "x.test.ts", TEST) is None  # another runner's globals


def test_regression_unloadable_file_and_cleanup(tmp_path, make_cfg):
    files = {"package.json": '{"type": "module"}', "src/rate.js": RATE, "test/rate.test.js": VITEST}
    root, cfg = project(tmp_path, make_cfg, files, {"src/rate.js": RATE.replace("* 2", "* 3")}, fake_tool())
    assert node_tests.select(str(root), "src/rate.js") == ["test/rate.test.js"]
    mine = f"lg-cwd-{scratch._b36(os.getpid())}-*"  # other checks on this machine use the same temp folder
    before = set(Path(tempfile.gettempdir()).glob(mine))
    found, cache, new = compare(cfg, root, ["test/rate.test.js"])
    assert [r["nodeid"] for r in found] == ["test/rate.test.js::fee > doubles"]
    assert found[0]["message"] == "AssertionError: got 6 at test/rate.test.js"  # no random folder in what is shown
    assert cache["node:test/rate.test.js"]["cases"]["test/rate.test.js::fee > doubles"]["outcome"] == "passed"
    assert set(Path(tempfile.gettempdir()).glob(mine)) <= before
    assert (root / "node_modules/vitest/cli.mjs").exists()  # deleting the copy does not follow its links
    (root / "src/rate.js").write_text(RATE.replace("fee", "charge"))
    (r,) = compare(cfg, root, ["test/rate.test.js"])[0]
    assert "no longer loads: SyntaxError: no export named fee" in r["message"]
    (root / "src/rate.js").write_text(RATE)
    assert compare(cfg, root, ["test/rate.test.js"])[0] == []


def test_a_workspace_link_does_not_lead_the_baseline_to_the_edited_code(tmp_path, make_cfg):
    files = {"package.json": '{"private": true}', "packages/rate/package.json": '{"name": "@ws/rate", "type": "module"}',
             "packages/rate/index.js": RATE, "packages/app/package.json": '{"type": "module", "devDependencies": {"vitest": "1"}}',
             "packages/app/x.test.js": VITEST.replace("../src/rate", "@ws/rate")}
    root, cfg = project(tmp_path, make_cfg, files, {"packages/rate/index.js": RATE.replace("* 2", "* 3")}, fake_tool())
    link = root / "packages/app/node_modules/@ws/rate"
    link.parent.mkdir(parents=True)
    link.symlink_to("../../../rate")
    found, cache, _ = compare(cfg, root, ["packages/app/x.test.js"])
    assert [r["nodeid"] for r in found] == ["packages/app/x.test.js::fee > doubles"], cache


@pytest.mark.parametrize("case", ["not installed", "tool fails", "new test file", "no copy"])
def test_nothing_is_claimed_when_the_run_says_nothing(tmp_path, make_cfg, case):
    files = {"package.json": '{"type": "module"}', "src/rate.js": RATE, "test/rate.test.js": VITEST}
    extra = {} if case == "not installed" else fake_tool()
    if case == "tool fails":
        extra["node_modules/vitest/cli.mjs"] = "process.exit(1);\n"
    root, cfg = project(tmp_path, make_cfg, files, {"src/rate.js": RATE.replace("* 2", "* 3")}, extra)
    if case == "new test file":
        (cfg.state_dir / "baseline/test/rate.test.js").unlink()
    if case == "no copy":
        cfg.behavioral_diff["cwd_mode"] = "off"
    assert compare(cfg, root, ["test/rate.test.js"]) == ([], {}, {})


def test_report_of_another_file_is_ignored(tmp_path):
    report = tmp_path / "r.json"
    suite = {"name": str(tmp_path / "xa.test.js"), "status": "passed", "assertionResults": []}
    report.write_text(json.dumps({"testResults": [suite]}))
    assert js_tests.read_report(str(report), str(tmp_path / "a.test.js"), "a.test.js") is None
    assert js_tests.read_report(str(tmp_path / "none"), "a", "a") is None
    for odd in ("[]", "null", '{"testResults": [null]}', '{"testResults": [{"name": null}]}'):
        report.write_text(odd)
        assert js_tests.read_report(str(report), "a", "a") is None
    report.write_text(json.dumps({"testResults": [{**suite, "assertionResults": [None, {"title": "t", "status": "passed"}]}]}))
    assert list(js_tests.read_report(str(report), suite["name"], "f")["cases"]) == ["f::t"]


@pytest.mark.skipif(not REAL, reason="LEGACYGUARD_TEST_JS is not set")
@pytest.mark.parametrize("tool", ["vitest", "jest"])
def test_with_the_real_tools(tmp_path, make_cfg, tool):
    if tool == "vitest":
        files = {"package.json": '{"type": "module", "devDependencies": {"vitest": "1"}}', "src/rate.ts": RATE.replace("(n)", "(n: number): number"),
                 "vitest.config.ts": 'import { defineConfig } from "vitest/config";\nexport default defineConfig({ test: { name: "unit" } });\n',
                 "test/rate.test.ts": VITEST, "test/snap.test.ts": 'import { it, expect } from "vitest";\nimport { fee } from "../src/rate";\n'
                                                                 'it("writes", () => { expect(fee(1) > 0).toMatchSnapshot(); });\n'}
        src, test = "src/rate.ts", "test/rate.test.ts"
    else:
        files = {"package.json": '{"scripts": {"test": "jest"}}', "src/rate.js": RATE.replace("export ", "") + "module.exports = { fee };\n",
                 "test/rate.test.js": JEST}
        src, test = "src/rate.js", "test/rate.test.js"
    root, cfg = project(tmp_path, make_cfg, files, {src: files[src].replace("* 2", "* 3")})
    (root / "node_modules").symlink_to(Path(REAL) / "node_modules")
    found, cache, new = compare(cfg, root, [test])
    assert [r["nodeid"] for r in found] == [f"{test}::fee > doubles"], (cache, new)
    assert "6" in found[0]["message"] and "\x1b" not in found[0]["message"]
    assert {k.split("> ")[1]: v["outcome"] for k, v in cache[f"node:{test}"]["cases"].items()} == {
        "doubles": "passed", "is a number": "passed", "was broken before": "failed", "later": "skipped"}
    if tool == "vitest":
        assert compare(cfg, root, ["test/snap.test.ts"])[0] == [] and not (root / "test/__snapshots__").exists()
        (root / src).write_text(files[src].replace("function fee", "function charge"))
        assert {r["nodeid"].split("> ")[1] for r in compare(cfg, root, [test], cache)[0]} == {"doubles", "is a number"}
    else:
        (root / src).write_text("syntax error here\n")
        assert all("no longer loads" in r["message"] for r in compare(cfg, root, [test], cache)[0])


@pytest.mark.skipif(not REAL, reason="LEGACYGUARD_TEST_JS is not set")
def test_the_hook_wakes_with_a_vitest_regression_and_clears_it(tmp_path, make_cfg):
    files = {"package.json": '{"type": "module", "devDependencies": {"vitest": "1"}}', "src/rate.ts": RATE.replace("(n)", "(n: number): number"),
             "test/rate.test.ts": VITEST}
    root, cfg = project(tmp_path, make_cfg, files, {"src/rate.ts": files["src/rate.ts"].replace("* 2", "* 3")})
    (root / "node_modules").symlink_to(Path(REAL) / "node_modules")
    targets = engine.targets_for(cfg, "src/rate.ts", {})
    (wake,) = engine.affected_tests(cfg, "src/rate.ts", targets, "h1")
    assert "test/rate.test.ts::fee > doubles" in wake
    (root / "src/rate.ts").write_text(files["src/rate.ts"])
    assert engine.affected_tests(cfg, "src/rate.ts", targets, "h2") == []
    (f,) = [f for f in ledger.load(cfg.state_dir)["findings"] if f["kind"] == "test_regression"]
    assert f["state"] == "resolved"


def test_selection_goes_through_index_files_and_requires(tmp_path):
    """Tests usually import the package's index file, which only re-exports; behind it every test is equally near."""
    names = [f"t{i}" for i in range(10)]
    write_tree(tmp_path, {
        "package.json": '{"devDependencies": {"vitest": "1"}}', "src/index.ts": 'export * from "./rate";\nexport type { T } from "./types";\n',
        "src/rate.ts": RATE, "src/types.ts": "export type T = number;\n", "src/old.js": "module.exports = 1;\n",
        **{f"test/{n}.test.ts": f'import {{ it }} from "vitest";\nimport {{ other }} from "../src";\nit("{n}", () => other());\n' for n in names},
        "test/z.test.ts": 'import { it } from "vitest";\nimport { fee } from "../src";\nit("z", () => fee(1));\n',
        "test/rate.test.ts": 'import { it } from "vitest";\nimport * as all from "../src";\nit("r", () => all);\n',
        "test/old.test.js": 'const old = require("../src/old");\ntest("old", () => old);\n'})
    picked = node_tests.select(str(tmp_path), "src/rate.ts", ["fee"])
    assert picked[:2] == ["test/z.test.ts", "test/rate.test.ts"] and len(picked) == node_tests.MAX_TEST_FILES
    assert node_tests.select(str(tmp_path), "src/types.ts") == []  # a type-only re-export loads nothing
    assert node_tests.select(str(tmp_path), "src/old.js") == ["test/old.test.js"]
