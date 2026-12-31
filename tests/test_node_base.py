"""The session baseline of a TypeScript/JavaScript project (guardlib/node_base.py): both versions run with the packages installed
now, and the old one with the repository's own packages and generated files as they were."""
import json
import os
import shutil
import subprocess

import pytest

pytest.importorskip("tree_sitter_typescript")

from conftest import PLUGIN, write_tree  # noqa: E402
from guardlib import audit, baseline, engine, ledger, node_base  # noqa: E402
from runner import diff, js_tests, node_diff  # noqa: E402

needs_node = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")
ESM = '{"type": "module"}'
CORE = "export function rate(n: number): number {\n  return n * 2;\n}\n"
APP = 'import { rate } from "@ws/core";\n\nexport function fee(n: number): number {\n  return rate(n) + 1;\n}\n'
APP2 = APP.replace("rate(n) + 1", "1 + rate(n)")
USES = 'import { round } from "money";\n\nexport function fee(n: number): number {\n  return round(n * 2);\n}\n'
USES2 = USES.replace("n * 2", "2 * n")
WORKSPACE = {"packages/core/package.json": '{"name": "@ws/core", "type": "module", "main": "index.ts"}', "packages/core/index.ts": CORE,
             "packages/app/package.json": ESM, "packages/app/fee.ts": APP}
NESTED = {"packages/app/package.json": ESM, "packages/app/fee.ts": USES}
F = "packages/app/fee.ts::fee"


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True, text=True).stdout


def money(at, add):
    return {f"{at}/money/package.json": '{"name": "money", "type": "module", "main": "index.js"}',
            f"{at}/money/index.js": f"export const round = (n) => Math.round(n) + {add};\n"}


def link(root, at, to):
    (root / at).parent.mkdir(parents=True, exist_ok=True)
    (root / at).symlink_to(to)


def project(tmp_path, make_cfg, files, installed=None, links=(), ignore="node_modules/\ndist/\n", **cfg):
    root = write_tree(tmp_path / "proj", {".gitignore": ignore + ".legacyguard/\n", **files})
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "one")
    write_tree(root, installed or {})
    for at, to in links:
        link(root, at, to)
    return root, make_cfg(root, **cfg)


def start(cfg):
    info = baseline.create(cfg)
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    return info


def check(cfg, *files):
    """What the hooks do for an edit of these files."""
    out = {}
    for rel in files:
        node_base.refresh(cfg)
        for r in diff.run(cfg, str(baseline.baseline_dir(cfg)), str(cfg.root), engine.targets_for(cfg, rel, {"findings": []})):
            out[f"{r.file}::{r.qualname}"] = r
    return out


WS_LINK = [("node_modules/@ws/core", "../../packages/core")]


@needs_node
def test_an_edited_workspace_package_is_the_old_one_for_the_old_version(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, WORKSPACE, links=WS_LINK)
    assert start(cfg)["node_failed"] == [] and baseline.changed_files(cfg) == []
    write_tree(root, {"packages/core/index.ts": CORE.replace("* 2", "* 3"), "packages/app/fee.ts": APP2})
    got = check(cfg, "packages/app/fee.ts")
    assert got[F].status == diff.DIFFERENT, got


@needs_node
@pytest.mark.parametrize("top", [True, False])
def test_a_folder_with_packages_of_its_own(tmp_path, make_cfg, top):
    root, cfg = project(tmp_path, make_cfg, NESTED, {**money("packages/app/node_modules", 0.25), **(money("node_modules", 0.5) if top else {})})
    start(cfg)
    assert baseline.changed_files(cfg) == []
    write_tree(root, {"packages/app/fee.ts": USES2})
    assert check(cfg, "packages/app/fee.ts")[F].status == diff.DONE


@needs_node
def test_packages_installed_changed_and_removed_during_the_session(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, NESTED)
    start(cfg)
    write_tree(root, {"packages/app/fee.ts": USES2})
    r = check(cfg, "packages/app/fee.ts")[F]
    assert r.status == diff.UNTESTED and "the package money is not installed" in r.reason
    write_tree(root, money("node_modules", 0.5))  # at the top: found by walking up
    assert check(cfg, "packages/app/fee.ts")[F].status == diff.DONE
    write_tree(root, money("packages/app/node_modules", 0.25))  # another version further down
    assert check(cfg, "packages/app/fee.ts")[F].status == diff.DONE
    link(root, "packages/app/node_modules/@ws/app", "../..")  # a package of the repository comes in: the folder is no longer one link
    assert check(cfg, "packages/app/fee.ts")[F].status == diff.DONE
    here = baseline.baseline_dir(cfg) / "packages/app/node_modules"
    assert not here.is_symlink() and os.path.realpath(here / "@ws/app") == str((baseline.baseline_dir(cfg) / "packages/app").resolve())
    shutil.rmtree(root / "packages/app/node_modules")
    assert check(cfg, "packages/app/fee.ts")[F].status == diff.DONE
    assert not (here / "money").is_symlink() and not (here / "@ws/app").is_symlink()


BUILT = {**WORKSPACE, "packages/core/package.json": '{"name": "@ws/core", "type": "module", "main": "dist/index.js"}'}
JS = CORE.replace(": number", "")


@needs_node
def test_build_output_made_before_and_during_the_session(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, BUILT, {"packages/core/dist/index.js": JS}, WS_LINK)
    start(cfg)
    write_tree(root, {"packages/core/index.ts": CORE.replace("* 2", "* 3"), "packages/core/dist/index.js": JS.replace("* 2", "* 3"), "packages/app/fee.ts": APP2})
    assert check(cfg, "packages/app/fee.ts")[F].status == diff.DIFFERENT  # the old version has the output from before


@needs_node
@pytest.mark.parametrize("edited", [False, True])
def test_build_output_that_appears_during_the_session(tmp_path, make_cfg, edited):
    root, cfg = project(tmp_path, make_cfg, BUILT, links=WS_LINK)
    start(cfg)
    core = CORE.replace("* 2", "* 3") if edited else CORE
    write_tree(root, {"packages/core/index.ts": core, "packages/core/dist/index.js": core.replace(": number", ""), "packages/app/fee.ts": APP2})
    r = check(cfg, "packages/app/fee.ts")[F]
    if edited:
        assert r.status == diff.UNTESTED and "may have been built from the changed code" in r.reason, r.reason
    else:
        assert r.status == diff.DONE, r.reason


@needs_node
def test_generated_and_uncommitted_files_are_those_of_the_start(tmp_path, make_cfg):
    app = 'import { K } from "./gen/k.ts";\nimport { M } from "./more.ts";\n\nexport function fee(n: number): number {\n  return n * K + M;\n}\n'
    root, cfg = project(tmp_path, make_cfg, {"package.json": ESM, "src/fee.ts": app}, {"src/gen/k.ts": "export const K = 2;\n", "src/more.ts": "export const M = 1;\n"},
                        ignore="node_modules\ngen/\n")
    assert start(cfg)["dirty_files"] == ["src/more.ts"] and baseline.changed_files(cfg) == []
    write_tree(root, {"src/fee.ts": app.replace("n * K", "K * n")})
    assert check(cfg, "src/fee.ts")["src/fee.ts::fee"].status == diff.DONE
    write_tree(root, {"src/gen/k.ts": "export const K = 3;\n"})
    assert check(cfg, "src/fee.ts")["src/fee.ts::fee"].status == diff.DIFFERENT


@pytest.mark.parametrize("ignore", ["", "node_modules/\n", "node_modules\n"])
def test_the_links_are_no_changes_and_nothing_is_removed_through_them(tmp_path, make_cfg, ignore):
    files = {**WORKSPACE, "packages/b/package.json": ESM, "packages/b/x.ts": CORE}
    root, cfg = project(tmp_path, make_cfg, files, {**money("node_modules", 1), **money("packages/app/node_modules", 2), **money("packages/b/node_modules", 3)},
                        [*WS_LINK, ("packages/app/node_modules/@ws/core", "../../../core")], ignore)

    def content():
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and not {".git", ".legacyguard"} & set(p.relative_to(root).parts)}
    before = content()
    start(cfg)
    base = baseline.baseline_dir(cfg)
    assert not ignore or (base / "packages/b/node_modules").is_symlink() and (base / "packages/app/node_modules/money").is_symlink()
    assert baseline.changed_files(cfg) == []
    baseline.create(cfg)
    node_base.refresh(cfg)
    baseline.remove(cfg)
    assert not base.exists() and content() == before
    assert git(root, "worktree", "list").count("\n") == 1


def test_packages_that_git_holds_stay(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, {**NESTED, **money("packages/app/node_modules", 1)}, ignore="")
    write_tree(root, {"packages/app/node_modules/late/index.js": "1;\n"})
    start(cfg)
    here = baseline.baseline_dir(cfg) / "packages/app/node_modules"
    assert (here / "money/index.js").is_file() and not (here / "money").is_symlink() and not here.is_symlink()
    assert (here / "late/index.js").is_file()


def test_a_python_project_costs_nothing(tmp_path, make_cfg, monkeypatch):
    def no(*a, **k):
        raise AssertionError("not for this project")
    monkeypatch.setattr(node_base, "prepare", no)
    monkeypatch.setattr(node_base, "link_packages", no)
    _, cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/a.py": "X = 1\n", "package.json": "{}"}, money("node_modules", 1))
    info = start(cfg)
    node_base.refresh(cfg)
    assert info["node_failed"] == [] and not (baseline.baseline_dir(cfg) / "node_modules").exists()


def test_a_failure_leaves_the_baseline_as_it_was_without_them(tmp_path, make_cfg, monkeypatch):
    monkeypatch.syspath_prepend(str(PLUGIN / "scripts"))
    import session_start
    root, cfg = project(tmp_path, make_cfg, WORKSPACE, {"packages/core/dist/index.js": JS}, WS_LINK)

    def fails(*a, **k):
        raise PermissionError("no")
    monkeypatch.setattr(node_base.os, "symlink", fails)
    monkeypatch.setattr(node_base.shutil, "copy2", fails)
    notice = session_start.start_session(cfg, {"session_id": "s", "source": "startup"})
    assert "could not be linked" in notice and "could not be copied" in notice
    base = baseline.baseline_dir(cfg)
    assert ledger.load(cfg.state_dir)["baseline_ok"] and (base / "packages/app/fee.ts").is_file()
    assert not (base / "node_modules/@ws/core").exists() and not (base / "packages/core/dist/index.js").exists()
    node_base.refresh(cfg)  # and later checks go on


@needs_node
def test_through_the_hooks_and_the_stop_audit(tmp_path, make_cfg, monkeypatch):
    monkeypatch.syspath_prepend(str(PLUGIN / "scripts"))
    import post_edit
    import session_start
    root, cfg = project(tmp_path, make_cfg, WORKSPACE)
    (root / ".legacyguard").mkdir(exist_ok=True)
    (root / ".legacyguard/config.yaml").write_text("scope: .\nharness:\n  enabled: false\n")
    from guardlib import config
    cfg = config.load_config(str(root))
    event = {"cwd": str(root), "session_id": "s", "source": "startup"}
    session_start.start_session(cfg, event)
    link(root, *WS_LINK[0])  # npm install, only now
    write_tree(root, {"packages/core/index.ts": CORE.replace("* 2", "* 3"), "packages/app/fee.ts": APP2})
    session_start.start_session(cfg, {**event, "source": "resume"})
    from _common import Wake
    with pytest.raises(Wake):
        post_edit.handle({**event, "tool_name": "Edit", "tool_input": {"file_path": str(root / "packages/app/fee.ts")}})
    data = ledger.load(cfg.state_dir)
    assert [f["item"] for f in data["findings"] if f["kind"] == "behavior_difference" and f["file"] == "packages/app/fee.ts"], data["findings"]
    with ledger.locked(cfg.state_dir) as data:
        data["findings"].clear()
        audit.run(cfg, data)
        assert {f["file"] for f in data["findings"] if f["kind"] == "behavior_difference"} == {"packages/app/fee.ts", "packages/core/index.ts"}


STALE = {"packages/core/package.json": '{"name": "@ws/core", "type": "module", "main": "dist/index.js"}', "packages/core/index.ts": CORE, "packages/app/package.json": ESM,
         "packages/app/fee.ts": APP, "packages/app/fee.test.ts": 'import test from "node:test";\nimport assert from "node:assert";\nimport { fee } from "./fee.ts";\ntest("t", () => assert.equal(fee(1), 3));\n'}


@needs_node
@pytest.mark.parametrize("how", ["lock", "error", "git"])
def test_nothing_is_judged_with_links_that_may_be_old(tmp_path, make_cfg, monkeypatch, how):
    """The build was made while core was unchanged, so the old version is linked to it; then core is edited and built again. When the links
    cannot be brought up to date, the old code would run on the new build, and every check would say that nothing changed."""
    monkeypatch.syspath_prepend(str(PLUGIN / "scripts"))
    import post_edit
    from guardlib import harness
    root, cfg = project(tmp_path, make_cfg, STALE, None, WS_LINK)
    (root / ".legacyguard").mkdir(exist_ok=True)
    (root / ".legacyguard/config.yaml").write_text("scope: .\n")
    start(cfg)
    built = "export const rate = (n) => n * 2;\n"
    write_tree(root, {"packages/core/dist/index.js": built})
    assert check(cfg, "packages/app/fee.ts") == {}
    write_tree(root, {"packages/core/dist/index.js": built.replace("2", "3"), "packages/core/index.ts": CORE.replace("2", "3"), "packages/app/fee.ts": APP2})
    real, lock, held = node_base._link_packages, node_base._one_at_a_time(cfg), how == "lock"

    def failing(*a):
        raise OSError("no space")
    if held:
        monkeypatch.setattr(node_base, "LOCK_S", 0.2)
        lock.__enter__()
    elif how == "error":
        monkeypatch.setattr(node_base, "_link_packages", failing)
    else:
        monkeypatch.setattr(node_base.baseline, "changed_files", failing)
    why = "could not be brought up to date"
    assert why in node_base.refresh(cfg)

    def found():
        return [(f["kind"], f["evidence"]) for f in ledger.load(cfg.state_dir)["findings"] if f["item"] == "fee" and f["state"] != "superseded"]
    ran = []
    monkeypatch.setattr(engine, "affected_tests", lambda *a: ran.append(a) or [])
    said = post_edit.handle({"cwd": str(root), "session_id": "s", "tool_name": "Edit", "tool_input": {"file_path": str(root / "packages/app/fee.ts")}})
    assert why in json.dumps(said) and not ran
    assert [k for k, _ in found()] == ["untested"] and why in found()[0][1]
    with pytest.raises(harness.HarnessError, match=why):
        harness.submit(cfg, F, "export function generate(rng: any) { return { args: [1] }; }\n")
    assert not (harness.load_meta(cfg, "packages/app/fee.ts", "fee").get("submissions"))
    with ledger.locked(cfg.state_dir) as data:
        audit._behavior_findings(cfg, data, ["packages/app/fee.ts"])
    assert [k for k, _ in found()] == ["untested"] and why in found()[0][1]
    # The Stop audit tries again, and says what it finds then.
    if held:
        lock.__exit__(None, None, None)
    monkeypatch.undo()
    assert node_base._link_packages is real
    with ledger.locked(cfg.state_dir) as data:
        audit._behavior_findings(cfg, data, ["packages/app/fee.ts"])
    assert [k for k, _ in found()] == ["untested"] and "may have been built from the changed code" in found()[0][1], found()


def test_the_check_after_a_declaration_says_that_the_links_may_be_old(tmp_path, make_cfg, monkeypatch):
    from guardlib import intent
    root, cfg = project(tmp_path, make_cfg, STALE, None, WS_LINK)
    start(cfg)
    write_tree(root, {"packages/app/fee.ts": APP2})
    with ledger.locked(cfg.state_dir) as data:
        data["declarations"] = {F: {"scope": "n > 0", "description": "x", "examples": []}}
    real = engine.targets_for

    def scoped(*a, **kw):
        targets = real(*a, **kw)
        for t in targets:
            t.scope = "n > 0"
        return targets
    monkeypatch.setattr(engine, "targets_for", scoped)
    monkeypatch.setattr(node_base, "refresh", lambda cfg: "the links could not be brought up to date")
    monkeypatch.setattr(diff, "run", lambda *a: pytest.fail("ran on links that may be old"))
    assert "Checked now: the links could not be brought up to date" in intent._recheck_text(cfg, "packages/app/fee.ts", "fee", set())


def test_no_repository_is_no_failure_but_a_broken_one_is(tmp_path, make_cfg):
    root = write_tree(tmp_path / "plain", WORKSPACE)
    write_tree(root / ".legacyguard/baseline", WORKSPACE)
    assert node_base.refresh(make_cfg(root)) == ""
    (root / ".git").write_text("gitdir: gone\n")
    assert node_base.STALE in node_base.refresh(make_cfg(root))


def test_a_changed_file_with_a_name_git_quotes_is_seen(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, {**WORKSPACE, "shared/caf\u00e9.ts": "1\n"})
    start(cfg)
    write_tree(root, {"shared/caf\u00e9.ts": "2\n"})
    assert [f.encode() for f in baseline.changed_files(cfg)] == ["shared/caf\u00e9.ts".encode()]


@pytest.mark.parametrize("where", ["index", "folder"])
def test_a_name_that_is_not_utf8_leaves_the_stop_audit_on(tmp_path, make_cfg, where):
    """index: only git knows the file (a Mac cannot make it). folder: it is there and has changed."""
    code = "def twice(x: int) -> int:\n    return x * 2\n"
    root, cfg = project(tmp_path, make_cfg, {"plain.py": code})
    odd = os.fsencode(root) + b"/caf\xe9.py"
    if where == "folder":
        try:
            with open(odd, "wb") as fh:
                fh.write(code.encode())
        except OSError:
            pytest.skip("this file system takes UTF-8 names only")
        git(root, "add", "-A")
        git(root, "commit", "-qm", "odd")
    start(cfg)
    if where == "folder":
        with open(odd, "wb") as fh:
            fh.write(code.replace("* 2", "* 3").encode())
    else:
        blob = git(root, "hash-object", "-w", "plain.py").strip().encode()
        subprocess.run(["git", "-C", str(root), "update-index", "--add", "--cacheinfo", b"100644," + blob + b",caf\xe9.py"], check=True)
    write_tree(root, {"plain.py": code.replace("* 2", "* 3")})
    with ledger.locked(cfg.state_dir) as data:
        audit.run(cfg, data)
    assert [(f["file"], f["kind"]) for f in ledger.load(cfg.state_dir)["findings"]] == [("plain.py", "behavior_difference")]


def test_refreshes_at_the_same_time(tmp_path, make_cfg):
    """Each finds the links whole or makes them; none stops with an error or leaves its work behind."""
    from concurrent.futures import ThreadPoolExecutor
    root, cfg = project(tmp_path, make_cfg, WORKSPACE, money("packages/app/node_modules", 1))
    start(cfg)
    here = baseline.baseline_dir(cfg) / "packages/app/node_modules"
    at = root / "packages/app/node_modules/@ws/core"
    for i in range(6):  # with a package of the repository in it the folder is no longer one link, and back
        if i % 2:
            at.unlink()
        else:
            link(root, "packages/app/node_modules/@ws/core", "../../../core")
        with ThreadPoolExecutor(6) as pool:
            assert [f.result() for f in [pool.submit(node_base.link_packages, cfg, baseline.baseline_dir(cfg), None) for _ in range(6)]] == [None] * 6
        assert (here / "money/index.js").is_file() and (here / "@ws/core").exists() == (not i % 2)
        assert not [p for p in baseline.baseline_dir(cfg).rglob(".lg-*")]


@needs_node
def test_code_cannot_write_through_the_links(tmp_path, make_cfg):
    root, cfg = project(tmp_path, make_cfg, NESTED, money("packages/app/node_modules", 1))
    at = root / "packages/app/node_modules/money"
    (at / "index.js").write_text('import fs from "node:fs";\nexport const round = (n) => {\n  try { fs.writeFileSync(new URL("./mark", import.meta.url), "x"); } catch {}\n  try { fs.writeFileSync("packages/app/node_modules/money/mark2", "x"); } catch {}\n  return n;\n};\n')
    start(cfg)
    write_tree(root, {"packages/app/fee.ts": USES2})
    check(cfg, "packages/app/fee.ts")
    assert sorted(p.name for p in at.iterdir()) == ["index.js", "package.json"]


def test_the_copy_for_the_projects_tests_loads_the_same(tmp_path, make_cfg):
    """js_tests builds its own links into a copy of each tree: a link to the project itself leads into the copy too."""
    root, cfg = project(tmp_path, make_cfg, {**WORKSPACE, "package.json": '{"name": "all"}'}, links=[*WS_LINK, ("node_modules/all", "..")])
    start(cfg)
    base = baseline.baseline_dir(cfg)
    copy = tmp_path / "copy"
    shutil.copytree(base, copy, symlinks=True, ignore=shutil.ignore_patterns("node_modules", ".git"))
    js_tests.link_modules(str(root), str(copy))
    for name in ("@ws/core", "all"):
        for tree in (base, copy):
            assert tree.resolve() in ((tree / "node_modules" / name).resolve(), *(tree / "node_modules" / name).resolve().parents), (name, tree)
    assert json.loads((copy / "node_modules/all/package.json").read_text())["name"] == "all"
