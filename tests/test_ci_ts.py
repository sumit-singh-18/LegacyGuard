"""CI mode for TypeScript and JavaScript (guardlib/ci_ts.py): the files a pull request changes get the checks of an edit."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

from conftest import PLUGIN, TARGET_PY, write_tree  # noqa: E402
import lang  # noqa: E402
from guardlib import app_openapi, baseline, checks, ci, ci_ts, engine, ledger, migration_drift, node_base  # noqa: E402
from runner import diff, node_diff  # noqa: E402

needs_node = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")
REAL = os.environ.get("LEGACYGUARD_TEST_JS")
IGNORE = ".legacyguard/\nnode_modules/\n"
ESM = '{"type": "module"}'


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def repo(tmp_path, old, new, installed=None, name="proj", ignore=""):
    """A repository whose base commit holds `old`, with `new` on top (None: the file is deleted). installed: what git never sees."""
    root = write_tree(tmp_path / name, {".gitignore": IGNORE + ignore, "package.json": ESM, **old})
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    write_tree(root, {**{k: v for k, v in new.items() if v is not None}, **(installed or {})})
    for rel in [k for k, v in new.items() if v is None]:
        (root / rel).unlink()
    git(root, "add", "-A")
    return root


def run(root, **kw):
    cfg, out = ci.run(str(root), "HEAD", TARGET_PY, index=False, **kw)
    return cfg, out, {f"{r.file}::{r.qualname}": r for r in out.results}


def package(name, body, **meta):
    return {f"node_modules/{name}/package.json": json.dumps({"name": name, "version": "1.0.0", "type": "module", "main": "index.js", **meta}),
            f"node_modules/{name}/index.js": body}


PRICE = """// prices


export function discount(price: number, rate: number): number {
  return price * (1 - rate);
}

export const label = (price: number): string => (discount(price, 0.5) < 1 ? "sale" : "full");
"""
PRICE_JS = PRICE.replace(": number", "").replace(": string", "")


@needs_node
@pytest.mark.parametrize("name, text, meta", [("src/price.ts", PRICE, ESM), ("src/price.js", PRICE_JS, ESM),
                                              ("lib/price.js", PRICE_JS.replace("export ", "") + "module.exports = { discount, label };\n", "{}")])
def test_a_behaviour_change_fails_with_file_and_line(tmp_path, name, text, meta):
    root = repo(tmp_path, {name: text, "package.json": meta}, {name: text.replace("1 - rate", "1 + rate")})
    cfg, out, got = run(root)
    assert got[f"{name}::discount"].status == diff.DIFFERENT, got
    assert got[f"{name}::label"].via == "calls discount" and got[f"{name}::label"].status == diff.DIFFERENT, got
    notes = ci.annotations(cfg, out)
    assert any(n.startswith(f"::error file={name},line=4,title=LegacyGuard: discount behaves differently::") for n in notes), notes
    assert any(n.startswith(f"::error file={name},line=8,title=LegacyGuard: label behaves differently::Not edited, but it calls") for n in notes), notes
    text = ci.report(cfg, out)
    assert "**2 behave differently**" in text and f"**`{name}::discount`**" in text
    assert ci.exit_code(cfg, out, "difference") == 1 and ci.exit_code(cfg, out, "none") == 0
    entries = [{"kind": "behavior_difference", "file": r.file, "item": r.qualname, "code_hash": r.code_hash} for r in out.failing(cfg)]
    (root / ".legacyguard/waivers.json").write_text(json.dumps(entries))
    assert ci.exit_code(ci.load_cfg(str(root), TARGET_PY), out, "difference") == 0


@needs_node
def test_a_refactor_passes_and_a_comment_says_nothing(tmp_path):
    root = repo(tmp_path, {"src/price.ts": PRICE}, {"src/price.ts": PRICE.replace("return price * (1 - rate)", "const kept = 1 - rate;\n  return price * kept")})
    cfg, out, got = run(root)
    r = got["src/price.ts::discount"]
    assert r.status == diff.DONE and r.strength, r
    text = ci.report(cfg, out)
    line = next(x for x in text.splitlines() if x.startswith("- `src/price.ts::discount`"))
    assert diff.confidence_text(r) in line and diff.assurance_text(r) in line and "reached" in line, line
    assert "**0 behave differently**" in text and ci.exit_code(cfg, out, "difference") == 0 and not ci.annotations(cfg, out)
    (root / "src/price.ts").write_text(PRICE.replace("// prices", "// prices, in euros"))
    cfg, out, got = run(root)
    assert not got and not out.breaks and not out.skipped and not out.notes and not out.node_notes and ci.exit_code(cfg, out, "any") == 0


PY = {"shop/__init__.py": "", "shop/pricing.py": "def twice(price: float) -> float:\n    return price * 2\n\n\ndef fee(price: float) -> float:\n    return twice(price) + 1\n"}


@needs_node
def test_python_and_typescript_in_one_change(tmp_path):
    py = {"shop/pricing.py": PY["shop/pricing.py"].replace("* 2", "* 3")}
    alone = ci.run(str(repo(tmp_path, PY, py, name="alone")), "HEAD", TARGET_PY)
    both = ci.run(str(repo(tmp_path, {**PY, "web/price.ts": PRICE}, {**py, "web/price.ts": PRICE.replace("1 - rate", "1 + rate")}, name="both")), "HEAD", TARGET_PY)

    def python_part(cfg, out):
        lines = ci.report(cfg, out).splitlines()
        at = next(i for i, x in enumerate(lines) if "shop/pricing.py::" in x)
        mine = [x for x in lines[at:] if "shop/pricing.py" in x or x.startswith("  - ") and ("twice(" in x or "fee(" in x)]
        return mine, [x for x in ci.annotations(cfg, out) if "file=shop/pricing.py" in x], [(r.qualname, r.status, r.differences, r.code_hash) for r in out.results if r.file.endswith(".py")]
    assert python_part(*alone) == python_part(*both) and python_part(*alone)[1]
    assert {(r.file, r.qualname, r.status) for r in both[1].results} == {
        ("shop/pricing.py", "twice", diff.DIFFERENT), ("shop/pricing.py", "fee", diff.DIFFERENT),
        ("web/price.ts", "discount", diff.DIFFERENT), ("web/price.ts", "label", diff.DIFFERENT)}
    assert "**4 behave differently**" in ci.report(*both)


CART = """interface Cart { prices(): number[] }
export function total(cart: Cart): number {
  let sum = 0;
  for (const p of cart.prices()) sum += p;
  return sum;
}
"""
CART_TEST = """import { %s } from "%s";
import { total } from "../src/cart";
test("sums", () => { total({ prices: () => [1, 2] }); total({ prices: () => [] }); });
"""


@needs_node
@pytest.mark.parametrize("tool", ["node:test", pytest.param("vitest", marks=pytest.mark.skipif(not REAL, reason="LEGACYGUARD_TEST_JS is not set"))])
def test_a_change_only_the_projects_tests_show_is_found(tmp_path, tool):
    files = {"src/cart.ts": CART, "test/cart.test.ts": CART_TEST % ("test", tool)}
    root = repo(tmp_path, files, {"src/cart.ts": CART.replace("sum = 0", "sum = 1")}, ignore="node_modules\n")
    if tool == "vitest":
        (root / "node_modules").symlink_to(Path(REAL) / "node_modules")
    cfg, out, got = run(root)
    r = got["src/cart.ts::total"]
    assert r.status == diff.DIFFERENT and r.differences[0]["source"] == "live" and "in test/cart.test.ts" in ci.report(cfg, out), r
    assert ci.exit_code(cfg, out, "difference") == 1
    (root / "src/cart.ts").write_text(CART.replace("sum += p", "sum = sum + p"))
    cfg, out, got = run(root)
    assert got["src/cart.ts::total"].status == diff.DONE and "calls made by the project's own tests" in ci.report(cfg, out)


# ---------------------------------------------------------------- Node

def one_node(tmp_path, monkeypatch, script):
    """A PATH on which `node` is this script, or nothing."""
    keep = tmp_path / "bin"
    keep.mkdir()
    for tool in ("git", "sh"):
        (keep / tool).symlink_to(subprocess.run(["which", tool], capture_output=True, text=True).stdout.strip())
    if script:
        (keep / "node").write_text(script)
        (keep / "node").chmod(0o755)
    monkeypatch.setenv("PATH", str(keep))


OLD_NODE = """#!/bin/sh
if [ "$1" = "-p" ]; then echo ""; exit 0; fi
if [ "$1" = "-e" ]; then exit 0; fi
echo "SyntaxError: The requested module 'node:module' does not provide an export named 'stripTypeScriptTypes'" >&2
exit 1
"""


@pytest.mark.parametrize("script, reason", [("", "Node.js is not installed"), (OLD_NODE, "too old")])
def test_without_a_node_that_can_run_it_the_code_is_untested(tmp_path, monkeypatch, script, reason):
    changed = {"src/price.ts": PRICE.replace("1 - rate", "1 + rate"), "src/other.js": PRICE_JS.replace("1 - rate", "1 + rate")}
    root = repo(tmp_path, {"src/price.ts": PRICE, "src/other.js": PRICE_JS}, changed)
    one_node(tmp_path, monkeypatch, script)
    cfg, out, got = run(root)
    assert len(got) == 4 and all(r.status == diff.UNTESTED and reason in r.reason for r in got.values()), got
    text = ci.report(cfg, out)
    assert "4 could not be checked" in text and all(f"- `{key}`: {r.reason}" in text for key, r in got.items())
    assert ci.exit_code(cfg, out, "difference") == ci.exit_code(cfg, out, "any") == 0


# ---------------------------------------------------------------- packages, workspaces, generated files

USES = 'import { round } from "money";\nexport function fee(n: number): number {\n  return round(n * 2);\n}\n'
MONEY = "export const round = (n) => Math.round(n) + 0.5;\n"


@needs_node
def test_packages_only_the_head_tree_has(tmp_path):
    changed = {"src/fee.ts": USES.replace("n * 2", "2 * n")}
    _, _, got = run(repo(tmp_path, {"src/fee.ts": USES}, changed, package("money", MONEY)))
    assert got["src/fee.ts::fee"].status == diff.DONE, got
    # a package of its own inside a folder of the repository: another version than the one at the top
    inner = {f"packages/app/{k}": v for k, v in package("money", MONEY.replace("0.5", "0.25")).items()}
    root = repo(tmp_path, {"packages/app/fee.ts": USES, "packages/app/package.json": ESM}, {"packages/app/fee.ts": changed["src/fee.ts"]},
                {**package("money", MONEY), **inner}, name="nested")
    assert run(root)[2]["packages/app/fee.ts::fee"].status == diff.DONE


@needs_node
def test_a_workspace_package_is_the_one_of_each_tree(tmp_path):
    """node_modules/@ws/core links to packages/core of the head tree; followed from the base, old code would run on the new package."""
    core = "export function rate(n: number): number {\n  return n * 2;\n}\n"
    app = 'import { rate } from "@ws/core";\nexport function fee(n: number): number {\n  return rate(n) + 1;\n}\n'
    files = {"packages/core/package.json": json.dumps({"name": "@ws/core", "type": "module", "main": "index.ts"}), "packages/core/index.ts": core,
             "packages/app/package.json": ESM, "packages/app/fee.ts": app}
    root = repo(tmp_path, files, {"packages/core/index.ts": core.replace("* 2", "* 3"), "packages/app/fee.ts": app.replace("rate(n) + 1", "1 + rate(n)")})
    (root / "node_modules/@ws").mkdir(parents=True)
    (root / "node_modules/@ws/core").symlink_to("../../packages/core")
    got = run(root)[2]
    assert got["packages/core/index.ts::rate"].status == diff.DIFFERENT and got["packages/app/fee.ts::fee"].status == diff.DIFFERENT, got


@needs_node
def test_packages_that_are_installed_nowhere(tmp_path):
    plain = "export function fee(n: number): number {\n  return n * 2;\n}\n"
    swap = 'export function pick(n) {\n  return require("a-lib").f(n);\n}\n'
    old = {"src/both.ts": USES, "src/added.ts": plain, "src/swap.cjs": swap.replace("export ", "") + "module.exports = { pick };\n"}
    new = {"src/both.ts": USES.replace("n * 2", "2 * n"), "src/added.ts": 'import { round } from "money/deep.js";\n' + plain.replace("n * 2", "round(n)"),
           "src/swap.cjs": old["src/swap.cjs"].replace("a-lib", "b-lib")}
    root = repo(tmp_path, old, new)
    cfg, out, got = run(root)
    assert set(got) == {"src/both.ts::fee", "src/added.ts::fee", "src/swap.cjs::pick"}, got
    for r in got.values():
        assert r.status == diff.UNTESTED and "is not installed" in r.reason and "npm ci" in r.reason and not r.differences, r
    assert ci.exit_code(cfg, out, "any") == 0 and not ci.annotations(cfg, out)


@needs_node
def test_an_import_of_a_package_nobody_declared_is_still_broken(tmp_path):
    plain = "export function fee(n: number): number {\n  return n * 2;\n}\n"
    root = repo(tmp_path, {"src/fee.ts": plain}, {"src/fee.ts": 'import { round } from "no-such";\n' + plain.replace("n * 2", "round(n)")}, package("money", MONEY))
    cfg, out, got = run(root)
    assert got["src/fee.ts::fee"].status == diff.BROKEN and ci.exit_code(cfg, out, "difference") == 1, got
    # ... and one that package.json declares, but the job did not install, is not
    (root / "package.json").write_text(json.dumps({"type": "module", "dependencies": {"no-such": "^1.0.0"}}))
    assert run(root)[2]["src/fee.ts::fee"].status == diff.UNTESTED


@needs_node
def test_generated_files_git_does_not_hold(tmp_path):
    use = 'import { VAT } from "./generated/rates";\nimport { limit } from "./limit.js";\nexport function fee(n: number): number {\n  return limit(n * VAT);\n}\n'
    old = {"src/fee.ts": use, "src/limit.ts": "export function limit(n: number): number {\n  return Math.min(n, 5);\n}\n", "package.json": ESM}
    new = {"src/fee.ts": use.replace("n * VAT", "VAT * n"), "src/limit.ts": old["src/limit.ts"].replace("5", "6")}
    made = {"src/generated/rates.ts": "export const VAT = 1.5;\n",
            "src/limit.js": "export function limit(n) {\n  return Math.min(n, 6);\n}\n",   # compiled from the edited limit.ts: not the old code's
            "dist/fee.js": "x", "venv/pyvenv.cfg": "", "venv/lib/a.js": "x"}
    root = repo(tmp_path, old, new, made, ignore="generated/\nsrc/*.js\ndist/\nvenv/\n")
    got = run(root)[2]
    assert got["src/fee.ts::fee"].status == diff.DIFFERENT, got   # 5 against 6, not "could not be loaded"
    base = root / ".legacyguard/baseline"
    assert (base / "src/generated/rates.ts").exists()
    assert not any((base / x).exists() for x in ("src/limit.js", "dist", "venv"))


@needs_node
def test_build_output_of_a_workspace_package(tmp_path):
    """packages/core is used through its built dist/. The old code may run on it only while the change leaves the sources of core,
    and of the packages core is built from, alone."""
    app = 'import { rate } from "@ws/core";\nexport function fee(n: number): number {\n  return rate(n) + 1;\n}\n'
    old = {"packages/core/package.json": json.dumps({"name": "@ws/core", "type": "module", "main": "dist/index.js", "dependencies": {"@ws/low": "*"}}),
           "packages/core/src/index.ts": "export const rate = (n: number) => n * 2;\n", "packages/low/package.json": '{"name": "@ws/low"}',
           "packages/low/index.ts": "export const LOW = 1;\n", "packages/app/package.json": ESM, "packages/app/fee.ts": app}
    new = {"packages/app/fee.ts": app.replace("rate(n) + 1", "1 + rate(n)")}
    built = {"packages/core/dist/index.js": "export const rate = (n) => n * 2;\n"}
    for name, more, made, status, reason in (
            ("alone", {}, built, diff.DONE, "every changed line ran"),
            ("core", {"packages/core/src/index.ts": "export const rate = (n: number) => 2 * n;\n"}, built, diff.UNTESTED, "may have been built from the changed code"),
            ("low", {"packages/low/index.ts": "export const LOW = 2;\n"}, built, diff.UNTESTED, "may have been built from the changed code"),
            ("nowhere", {}, {}, diff.UNTESTED, "packages/core/dist/index.js is not there and git ignores it")):
        root = repo(tmp_path, old, {**new, **more}, made, name=name, ignore="dist/\n")
        (root / "node_modules/@ws").mkdir(parents=True)
        (root / "node_modules/@ws/core").symlink_to("../../packages/core")
        r = run(root)[2]["packages/app/fee.ts::fee"]
        assert r.status == status and reason in r.reason, (name, r)


APP = 'import { rate } from "@ws/core";\nexport function fee(n: number): number {\n  return rate(n) + 1;\n}\n'
CORE_JS = "export const rate = (n) => n * 3;\n"


@needs_node
@pytest.mark.parametrize("out, at, ignore", [
    ("dist-esm", "packages/core", "dist-esm/\n"), ("lib", "packages/core", "packages/core/lib/*.js\n"),  # lib/ also holds a file that git knows
    ("", "dist/libs/core", "dist/\n"),                                                                  # one output folder at the top, linked
    ("copy", "node_modules/@ws/core", "")])                                                              # installed as a copy, not a link
def test_old_code_never_runs_on_what_was_built_from_the_new(tmp_path, out, at, ignore):
    """core changes in a data file alone, so nothing else in the report would show it."""
    main = f"{out}/index.js" if out and out != "copy" else "index.js"
    meta = json.dumps({"name": "@ws/core", "type": "module", "main": main})
    old = {"packages/core/package.json": meta, "packages/core/rates.json": '{"r": 2}', "packages/core/lib/index.d.ts": "export {};\n",
           "packages/core/src/index.ts": "export const rate = (n: number) => n * 2;\n", "packages/app/fee.ts": APP}
    root = repo(tmp_path, old, {"packages/core/rates.json": '{"r": 3}', "packages/app/fee.ts": APP.replace("rate(n) + 1", "1 + rate(n)")},
                {f"{at}/package.json": meta, f"{at}/{main}": CORE_JS}, ignore=ignore)
    if out != "copy":
        (root / "node_modules/@ws").mkdir(parents=True)
        (root / "node_modules/@ws/core").symlink_to(f"../../{at}")
    r = run(root)[2]["packages/app/fee.ts::fee"]
    assert r.status == diff.UNTESTED, r
    assert out == "copy" or "which git ignores; the file that is there now may have been built from the changed code" in r.reason, r.reason


LIVE = 'import { rate } from "@ws/core";\ninterface C { n(): number }\nexport function fee(c: C): number {\n  return rate(c.n()) + 1;\n}\n'
LIVE_TEST = 'import test from "node:test";\nimport { fee } from "../fee.ts";\ntest("x", () => { fee({ n: () => 3 }); fee({ n: () => 4 }); });\n'


@needs_node
@pytest.mark.parametrize("session", [False, True])
@pytest.mark.parametrize("case, status", [("linked", diff.DIFFERENT), ("copied", diff.DIFFERENT), ("moved", diff.UNTESTED)])
def test_replayed_calls_of_the_old_code_use_the_old_package(tmp_path, make_cfg, case, status, session):
    """Only the project's own tests can call fee, and rate changes. moved: the package has another folder after the change."""
    meta, core = json.dumps({"name": "@ws/core", "type": "module", "main": "src/index.js"}), "export const rate = (n) => n * 2;\n"
    old = {"packages/core/package.json": meta, "packages/core/src/index.js": core, "packages/app/package.json": ESM, "packages/app/fee.ts": LIVE, "packages/app/test/fee.test.ts": LIVE_TEST}
    new = {"packages/app/fee.ts": LIVE.replace("rate(c.n()) + 1", "1 + rate(c.n())"), "packages/core/src/index.js": core.replace("* 2", "* 3")}
    if case == "moved":
        new = {**new, "packages/core/package.json": None, "packages/core/src/index.js": None, "libs/core/package.json": meta, "libs/core/src/index.js": core.replace("* 2", "* 3")}
    copied = {"node_modules/@ws/core/package.json": meta, "node_modules/@ws/core/src/index.js": core.replace("* 2", "* 3")} if case == "copied" else {}
    root = repo(tmp_path, old, {} if session else new, {} if session else copied)
    at = root / "node_modules/@ws/core"

    def install(folder):
        at.parent.mkdir(parents=True, exist_ok=True)
        at.unlink(missing_ok=True)
        at.symlink_to(f"../../{folder}/core")
    if not session:
        if case != "copied":
            install("libs" if case == "moved" else "packages")
        assert run(root)[2]["packages/app/fee.ts::fee"].status == status
        return
    if case == "copied":
        write_tree(root, {**copied, "node_modules/@ws/core/src/index.js": core})
    else:
        install("packages")
    cfg = make_cfg(root)
    baseline.create(cfg)
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    write_tree(root, {**{k: v for k, v in new.items() if v is not None}, **copied})
    for rel in [k for k, v in new.items() if v is None]:
        (root / rel).unlink()
    if case == "moved":
        install("libs")
    node_base.refresh(cfg)
    (r,) = [r for r in diff.run(cfg, str(baseline.baseline_dir(cfg)), str(root), engine.targets_for(cfg, "packages/app/fee.ts", {"findings": []})) if r.qualname == "fee"]
    assert r.status == status, r


@needs_node
def test_a_moved_package_gives_a_readable_reason(tmp_path):
    meta, core = json.dumps({"name": "@ws/core", "type": "module", "main": "i.ts"}), "export const rate = (n: number) => n * 2;\n"
    root = repo(tmp_path, {"packages/core/package.json": meta, "packages/core/i.ts": core, "packages/app/fee.ts": APP},
                {"packages/core/package.json": None, "packages/core/i.ts": None, "libs/core/package.json": meta, "libs/core/i.ts": core, "packages/app/fee.ts": APP.replace("rate(n) + 1", "1 + rate(n)")})
    (root / "node_modules/@ws").mkdir(parents=True)
    (root / "node_modules/@ws/core").symlink_to("../../libs/core")
    r = run(root)[2]["packages/app/fee.ts::fee"]
    assert r.status == diff.UNTESTED and "the package in libs/core, which is not in the version before the change" in r.reason, r.reason


def test_which_packages_count_as_unchanged(tmp_path):
    files = {"package.json": '{"name": "all"}', "tsconfig.base.json": "{}", "README.md": "x", **{f"p/{n}/package.json": json.dumps({"name": f"@w/{n}", **m}) for n, m in (
        ("low", {}), ("mid", {"dependencies": {"@w/low": "*"}}), ("high", {"devDependencies": {"@w/mid": "*"}}), ("alone", {}), ("sly", {}), ("near", {}))},
        "p/low/i.ts": "1", "p/alone/i.ts": 'import fs from "node:fs";\nimport "path";\nimport "./j";\nimport "@w/alone/x";\n', "p/sly/i.ts": 'export * from "@libs/low";\n',
        "p/near/i.ts": 'const x = require("../nearly/i");\n'}
    root = repo(tmp_path, files, {})
    every = {"", *(f"p/{n}" for n in ("low", "mid", "high", "alone", "sly", "near"))}

    def same(*changed):
        found = node_base.Unchanged(root, lambda: list(changed))
        return {f for f in every if f in found}
    assert same() == every
    assert same("p/low/i.ts") == {"p/alone"} and same("p/high/i.ts") == {"p/low", "p/mid", "p/alone"}
    assert same("README.md", "LICENSE", "docs/a.png", "package-lock.json", "yarn.lock", ".github/x.json", ".vscode/s.json", ".gitignore") == {"p/low", "p/mid", "p/high", "p/alone"}
    assert same("NOTICE", "x/COPYING.txt", "licence.md", "AUTHORS", "CODEOWNERS") == {"p/low", "p/mid", "p/high", "p/alone"}
    for one in ("shared/notice.ts", "data/authors.json", "data/contributors.yaml", "license.js", "copying.d.ts", "shared/caf\u00e9.ts"):
        assert same(one) == set(), one
    for one in ("tsconfig.base.json", "shared/x.ts", "schema/rates.yaml", ".swcrc", "Makefile", "x.proto", "tools/gen.py", ".github.yaml"):
        assert same(one) == set(), one


@needs_node
@pytest.mark.parametrize("fails", ["_link_packages", "names"])
def test_nothing_is_judged_when_the_packages_could_not_be_linked(tmp_path, monkeypatch, fails):
    """The old code would find the changed package."""
    root = repo(tmp_path, {"packages/core/package.json": '{"name": "@ws/core", "type": "module", "main": "i.ts"}', "packages/core/i.ts": "export const rate = (n: number) => n * 2;\n", "packages/app/fee.ts": APP},
                {"packages/core/i.ts": "export const rate = (n: number) => n * 3;\n", "packages/app/fee.ts": APP.replace("rate(n) + 1", "1 + rate(n)")})
    (root / "node_modules/@ws").mkdir(parents=True)
    (root / "node_modules/@ws/core").symlink_to("../../packages/core")
    assert run(root)[2]["packages/app/fee.ts::fee"].status == diff.DIFFERENT
    real = getattr(node_base, fails)

    def failing(*a):
        if fails == "names" and "-co" not in a:
            return real(*a)
        raise OSError("no space")
    monkeypatch.setattr(node_base, fails, failing)
    cfg, out, got = run(root)
    assert {r.status for r in got.values()} == {diff.UNTESTED} and "could not be linked" in got["packages/app/fee.ts::fee"].reason, got
    assert any("could not be linked" in n for n in out.node_notes)


@needs_node
@pytest.mark.parametrize("ending", ["txt", "csv", "json"])
def test_an_ignored_data_file_is_there_for_both(tmp_path, monkeypatch, ending):
    use = f'import fs from "node:fs";\nexport function fee(n: number): number {{\n  return n * Number(fs.readFileSync(new URL("./r.{ending}", import.meta.url), "utf8"));\n}}\n'
    root = repo(tmp_path, {"src/fee.ts": use}, {"src/fee.ts": use.replace("return n *", "return 1 * n *")}, {f"src/r.{ending}": "3"}, ignore=f"r.{ending}\n")
    assert run(root)[2]["src/fee.ts::fee"].status == diff.DONE
    monkeypatch.setattr(node_base, "GENERATED_MAX_BYTES", 0)  # not copied: the old code's failure to read it is no difference
    cfg, out, got = run(root)
    assert got["src/fee.ts::fee"].status == diff.UNTESTED and "it was too large, or one of too many files, to copy" in got["src/fee.ts::fee"].reason, got
    assert any(f"src/r.{ending}" in n and "too large" in n for n in out.node_notes) and ci.exit_code(cfg, out, "any") == 0


def test_nothing_is_written_through_a_link_out_of_the_base(tmp_path):
    """The base holds links to a folder elsewhere; the change puts ignored folders in their place."""
    away = write_tree(tmp_path / "away", {"gen/keep.txt": "k", "x/keep.txt": "k"})
    root = repo(tmp_path, {"src/fee.ts": PRICE}, {})
    for name in ("gen", "x"):
        (root / name).symlink_to(away / name)
    (root / ".gitignore").write_text(IGNORE)
    git(root, "add", "-A")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "links")
    for name in ("gen", "x"):
        (root / name).unlink()
    write_tree(root, {".gitignore": IGNORE + "gen/\n", "gen/a.json": "1", "x/package.json": "{}", "x/node_modules/zz/package.json": "{}", "src/fee.ts": PRICE.replace("1 - rate", "1 + rate")})
    git(root, "add", "-A")
    assert run(root)[2]["src/fee.ts::discount"].status == diff.DIFFERENT  # x, a changed path, is a folder now
    assert sorted(str(p.relative_to(away)) for p in away.rglob("*") if p.is_file()) == ["gen/keep.txt", "x/keep.txt"]


def test_which_ignored_files_the_base_version_gets(tmp_path, make_cfg):
    """All of an unchanged package (a); of a changed one (b, and the top, which holds it) what cannot have been compiled from it."""
    old = {"packages/a/package.json": '{"name": "a"}', "packages/a/src/i.ts": "1", "packages/a/lib/held.js": "1", "packages/b/package.json": '{"name": "b"}', "packages/b/i.ts": "1"}
    made = {k: "2" for k in ("packages/a/dist/i.js", "packages/a/dist/lib/deep.js", "packages/a/dist/build/deep.cjs", "packages/a/dist/i.js.map", "packages/a/lib/made.js",
                             "packages/a/coverage/x.js", "packages/a/src/made/t.json", "packages/a/src/made/.env.json", "packages/b/dist/i.js", "packages/b/lib/i.js",
                             "packages/b/made/lib/i.js", "packages/b/data/data.csv", "packages/b/data/run.log", "packages/b/gen/t.ts", ".cache/x.js", "made/top.mjs", "data/t.json", "env/pyvenv.cfg", "env/x.js")}
    root = repo(tmp_path, old, {"packages/b/i.ts": "3"}, made, ignore="dist/\nmade/\ndata/\ngen/\nmade.js\npackages/b/lib/\ncoverage/\n.cache/\nenv/\n")
    base = ci._baseline_at(make_cfg(root), "HEAD")
    held = {str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()}
    assert ci_ts.prepare(make_cfg(root), base, "HEAD") == []
    got = {str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()} - held
    assert got == {"packages/a/dist/i.js", "packages/a/dist/lib/deep.js", "packages/a/dist/build/deep.cjs", "packages/a/dist/i.js.map", "packages/a/lib/made.js",
                   "packages/a/src/made/t.json", "packages/b/data/data.csv", "packages/b/gen/t.ts", "data/t.json"}, got


@needs_node
@pytest.mark.parametrize("ignore, status", [("generated/\n", diff.UNTESTED), ("", diff.BROKEN)])
def test_a_new_import_of_a_file_that_is_not_there(tmp_path, ignore, status):
    ts = "export function fee(n: number): number {\n  return n * 2;\n}\n"
    cjs = "function fee(n) { return n * 2; }\nmodule.exports = { fee };\n"
    root = repo(tmp_path, {"src/a.ts": ts, "src/b.cjs": cjs}, {"src/a.ts": 'import { V } from "./generated/v";\n' + ts.replace("* 2", "* V"),
                                                              "src/b.cjs": 'const { V } = require("./generated/v");\n' + cjs.replace("* 2", "* V")}, ignore=ignore)
    got = run(root)[2]
    assert [r.status for r in got.values()] == [status, status] and (status == diff.BROKEN or all("src/generated/v is not there" in r.reason for r in got.values())), got


# ---------------------------------------------------------------- what must not start, odd files, the command line

@needs_node
def test_python_only_checks_do_not_start_and_no_file_is_checked_twice(tmp_path, monkeypatch):
    spec = {"openapi": "3.0.0", "paths": {"/a": {"get": {"responses": {"200": {"description": "ok"}}}}}}
    old = {"src/price.ts": PRICE, "app/models.ts": "// from django.db import models\n" + PRICE, "openapi.json": json.dumps(spec)}
    root = repo(tmp_path, old, {"src/price.ts": PRICE.replace("1 - rate", "1 + rate"), "app/models.ts": old["app/models.ts"].replace("< 1", "< 3"),
                                "openapi.json": json.dumps({**spec, "paths": {}})})

    def never(*a, **k):
        raise AssertionError("a Python-only check started")
    for where, name in ((migration_drift, "compute"), (app_openapi, "compute"), (engine, "route_targets"), (engine, "removed_route_targets"), (engine, "urlconf_route_targets"),
                        (engine, "drf_router_targets"), (engine, "class_attr_targets"), (engine, "dependents")):
        monkeypatch.setattr(where, name, never)
    monkeypatch.setattr(app_openapi, "enabled", lambda cfg: True)
    seen, ran = [], []
    real, real_run = checks.run_checks, diff.run
    monkeypatch.setattr(checks, "run_checks", lambda cfg, rel, *a, **k: seen.append(rel) or real(cfg, rel, *a, **k))
    monkeypatch.setattr(diff, "run", lambda cfg, a, b, targets, **k: ran.extend((t.file, t.qualname) for t in targets) or real_run(cfg, a, b, targets, **k))
    cfg, out, got = run(root, overrides={"contracts": {"http": "openapi.json"}})
    assert sorted(seen) == ["app/models.ts", "openapi.json", "src/price.ts"]
    assert len(ran) == len(set(ran)) == len(out.results) == len(got) == 3, ran
    assert [b.item for rel, b in out.breaks if rel == "openapi.json"] and not any("failed" in n for n in out.notes), (out.breaks, out.notes)


@needs_node
def test_files_that_have_no_other_side_or_cannot_be_read(tmp_path):
    many = "".join(f"export function f{i:02}(n: number): number {{\n  return n + {i};\n}}\n" for i in range(14))
    broken = PRICE.replace("return price", "return (((price")
    old = {"src/gone.ts": PRICE, "src/before.ts": PRICE, "src/bad_new.ts": PRICE, "src/bad_old.ts": broken, "src/many.ts": many, "src/view.tsx": PRICE,
           "src/pre\u00e7o.ts": PRICE, "src/types.d.ts": "export type A = 1;\n", "src/price.test.ts": PRICE}
    new = {"src/gone.ts": None, "src/before.ts": None, "src/after.ts": PRICE.replace("< 1", "< 3"), "src/fresh.ts": PRICE.replace("< 1", "< 3"),
           "src/bad_new.ts": broken, "src/bad_old.ts": PRICE, "src/many.ts": many.replace("n +", "1 + n +"), "src/view.tsx": PRICE.replace("< 1", "< 3"),
           "src/pre\u00e7o.ts": PRICE.replace("< 1", "< 3"), "src/types.d.ts": "export type A = 2;\n", "src/price.test.ts": PRICE.replace("< 1", "< 3")}
    root = repo(tmp_path, old, new)
    cfg, out, got = run(root)
    by_file = {}
    for r in out.results:
        by_file.setdefault(r.file, []).append(r)
    assert not {"src/gone.ts", "src/before.ts", "src/after.ts", "src/fresh.ts", "src/types.d.ts", "src/price.test.ts"} & set(by_file), by_file
    assert [r.status for r in by_file["src/pre\u00e7o.ts"]] == [diff.DIFFERENT]
    assert len(by_file["src/many.ts"]) == 14 and [r.qualname for r in by_file["src/many.ts"] if r.status == diff.UNTESTED] == ["f12", "f13"]
    assert "limit" in got["src/many.ts::f12"].reason
    assert "JSX" in got["src/view.tsx::label"].reason
    assert {r.status for r in by_file["src/bad_new.ts"]} == {diff.BROKEN} and {r.status for r in by_file["src/bad_old.ts"]} == {diff.UNTESTED}, by_file
    ci.report(cfg, out), ci.annotations(cfg, out)


@needs_node
def test_a_function_edited_itself_is_judged_on_its_own_lines(tmp_path):
    """fee (edited) calls rate (edited): it is no unchanged caller of rate, whichever file comes first."""
    rate = "export function rate(n: number): number {\n  return n * 2;\n}\n"
    fee = 'import { rate } from "./%s";\nexport function fee(n: number, vip = false): number {\n  if (n === 123456.5) return 1;\n  return rate(n);\n}\n'
    for name in ("a_rate", "z_rate"):
        root = repo(tmp_path, {f"src/{name}.ts": rate, "src/fee.ts": fee % name}, {f"src/{name}.ts": rate.replace("n * 2", "2 * n"),
                                                                                  "src/fee.ts": (fee % name).replace("return 1;", "return 1 + 0;")}, name=name)
        got = run(root)[2]
        assert got[f"src/{name}.ts::rate"].status == diff.DONE and not got["src/fee.ts::fee"].via, got


@needs_node
def test_a_function_edited_itself_that_reads_a_constant_changed_elsewhere(tmp_path):
    use = 'import { LIMIT } from "./limits";\nexport function f(a: number): number {\n  if (a === %s) {\n    return LIMIT;\n  }\n  return a * 2;\n}\n'
    for name, value, status in (("never", "Math.PI * 1234", diff.UNTESTED), ("often", "10", diff.DIFFERENT)):
        old = {"src/limits.ts": "export const LIMIT = 10;\n", "src/f.ts": use % value}
        root = repo(tmp_path, old, {"src/limits.ts": "export const LIMIT = 11;\n", "src/f.ts": (use % value).replace("a * 2", "2 * a")}, name=name)
        got = run(root)[2]
        assert list(got) == ["src/f.ts::f"] and got["src/f.ts::f"].status == status, got


@needs_node
def test_an_unchanged_reader_of_constants_changed_in_two_files(tmp_path):
    use = 'import { A } from "./a";\nimport { B } from "./b";\nexport function f(n: number): number {\n  if (n === Math.PI * 1234) {\n    return B;\n  }\n  return n * 2 > 1e9 ? A : 0;\n}\n'
    root = repo(tmp_path, {"src/a.ts": "export const A = 1;\n", "src/b.ts": "export const B = 1;\n", "src/f.ts": use}, {"src/a.ts": "export const A = 2;\n", "src/b.ts": "export const B = 2;\n"})
    r = run(root)[2]["src/f.ts::f"]
    assert r.via == "reads the constant A, B" and r.status == diff.UNTESTED and "line 5 never ran" in r.reason, r


def test_without_a_parser_the_report_says_so(tmp_path, monkeypatch):
    root = repo(tmp_path, {"src/price.ts": PRICE}, {"src/price.ts": PRICE.replace("< 1", "< 3")})
    monkeypatch.setattr(lang, "for_path", lambda path: None)
    monkeypatch.setattr(lang, "get", lambda name: None)
    cfg, out, got = run(root)
    assert not got and out.node_notes == [ci_ts.NO_GRAMMARS] and "were not checked" in ci.report(cfg, out)


@needs_node
def test_a_check_that_fails_leaves_its_functions_untested(tmp_path, monkeypatch):
    root = repo(tmp_path, {"src/price.ts": PRICE, "src/two.ts": PRICE}, {"src/price.ts": PRICE.replace("< 1", "< 3"), "src/two.ts": PRICE.replace("< 1", "< 3")})
    real = diff.run
    monkeypatch.setattr(diff, "run", lambda cfg, a, b, targets, **k: 1 / 0 if targets[0].file == "src/price.ts" else real(cfg, a, b, targets, **k))
    cfg, out, got = run(root)
    assert got["src/price.ts::label"].status == diff.UNTESTED and "ZeroDivisionError" in got["src/price.ts::label"].reason
    assert got["src/two.ts::label"].status == diff.DIFFERENT
    monkeypatch.setattr(diff, "run", real)
    targets_for = engine.targets_for
    monkeypatch.setattr(engine, "targets_for", lambda cfg, rel, *a, **k: 1 / 0 if rel == "src/price.ts" else targets_for(cfg, rel, *a, **k))
    cfg, out, got = run(root)
    assert set(got) == {"src/two.ts::label"} and "- `src/price.ts` was not checked: reading it failed (ZeroDivisionError" in ci.report(cfg, out)


@needs_node
def test_long_texts_are_cut_to_where_the_two_sides_part(tmp_path):
    old = "export function f(a: number) {\n  return { list: Array.from({ length: 150 }, (_, i) => `item ${i}`), sum: a * 2, wide: 'x'.repeat(900) };\n}\n"
    root = repo(tmp_path, {"src/f.ts": old}, {"src/f.ts": old.replace("a * 2", "a * 3")})
    cfg, out, got = run(root)
    (note,) = ci.annotations(cfg, out)
    assert len(got["src/f.ts::f"].differences[0]["before"]) > 1500 and len(note) < 1000 and '"sum": 6' in note and '"sum": 9' in note, note
    assert note.split("::", 2)[2] in ci.report(cfg, out).replace("` before `", "  before ").replace("` after `", "  after ")


@needs_node
def test_the_command_line_end_to_end(tmp_path):
    root = repo(tmp_path, {"src/fee.ts": USES}, {"src/fee.ts": USES.replace("* 2", "* 3")}, package("money", MONEY))
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "change")
    summary = tmp_path / "summary.md"
    env = {**os.environ, "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_ACTIONS": "true"}
    cmd = [sys.executable, str(PLUGIN / "scripts/lg_ci.py"), "--root", str(root), "--base", "HEAD~1", "--python", TARGET_PY, "--fail-on"]
    res = subprocess.run([*cmd, "difference"], capture_output=True, text=True, env=env, timeout=300)
    assert res.returncode == 1, res.stderr[-1500:]
    assert "::error file=src/fee.ts,line=2,title=LegacyGuard: fee behaves differently::" in res.stdout and "`src/fee.ts::fee`" in summary.read_text()
    assert subprocess.run([*cmd, "none"], capture_output=True, text=True, env=env, timeout=300).returncode == 0
    assert (root / "node_modules/money/index.js").exists() and not (root / ".legacyguard/baseline").exists()
    assert not subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True).stdout
