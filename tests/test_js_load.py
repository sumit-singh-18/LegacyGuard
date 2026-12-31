"""runner/js_load.py: a failure that comes from Node without a bundler, a browser, a package or a build is no fault of the change."""
import json
import os
import subprocess

import pytest

pytest.importorskip("tree_sitter_typescript")

from conftest import write_tree  # noqa: E402
from guardlib import baseline, engine, node_base  # noqa: E402
from runner import diff, js_load, node_diff  # noqa: E402

needs_node = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")
FEE = "export function fee(n: number): number {\n  return n * 2;\n}\n"
MODULE = {"type": "module", "dependencies": {"listed": "1", "winlib": "1"}}
FILES = {"package.json": json.dumps(MODULE), "src/fee.ts": FEE, "src/View.tsx": "export const V = <a/>;\n", "src/x.css": "a {}\n", "src/App.vue": "<template/>\n", "src/d.json": '{"v": 2}',
         "src/win.ts": "export const V = window.innerWidth;\n", "src/gone.ts": "export const V = 2;\n", "src/bad.ts": "export const V = (;\n",
         ".gitignore": ".legacyguard/\nnode_modules/\n*.js\n*.json\n!package.json\n!d.json\nmade/\n",
         "web/package.json": "{}", "web/app.cjs": "function fee(n) {\n  return n * 2;\n}\nmodule.exports = { fee };\n"}
INSTALLED = {"node_modules/other/package.json": "{}", "node_modules/winlib/package.json": '{"name": "winlib", "type": "module", "main": "i.js"}',
             "node_modules/winlib/i.js": "document.title = 'x';\nexport const V = 2;\n",
             "node_modules/tslib-x/package.json": '{"name": "tslib-x", "type": "module", "main": "i.ts"}', "node_modules/tslib-x/i.ts": "export const V: number = 2;\n",
             "node_modules/conds/package.json": '{"name": "conds", "exports": {".": {"browser": "./i.js"}, "./sub/*": {"browser": "./*.js"}, "./off": null}}', "node_modules/conds/i.js": "export const V = 2;\n",
             "node_modules/esm/package.json": '{"name": "esm", "module": "i.js"}', "node_modules/esm/i.js": "export const V = 2;\n",
             "node_modules/hollow/package.json": '{"name": "hollow"}'}
SCRIPT = "function fee(n) {\n  return n * 2;\n}\n"


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


def checked(tmp_path, make_cfg, old, new, installed=INSTALLED, only=""):
    """The one function of the edited file, checked as after an edit in a session. A new file of None is deleted."""
    root = write_tree(tmp_path / "proj", old)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "one")
    write_tree(root, installed)
    cfg = make_cfg(root)
    baseline.create(cfg)
    write_tree(root, {k: v for k, v in new.items() if v is not None})
    for rel in [k for k, v in new.items() if v is None]:
        (root / rel).unlink()
    rel = next(iter(new))
    assert not node_base.refresh(cfg)
    targets = [t for t in engine.targets_for(cfg, rel, {"findings": []}) if only in ("", t.qualname)]
    (r,) = diff.run(cfg, str(baseline.baseline_dir(cfg)), str(root), targets)
    return r


def importing(name):
    return f'import {{ V }} from "{name}";\n' + FEE.replace("n * 2", "V ? 2 * n : n")


@needs_node
@pytest.mark.parametrize("text, says", [
    (importing("./x.css"), '".css"'), (importing("./App.vue"), '".vue"'), (importing("./View"), "src/View.tsx: JSX files are not run yet"), (importing("./View.js"), "JSX"),
    (importing("./d.json"), "JSON in the way"), (importing("virtual:rates"), "only a bundler provides"), (importing("@/rates"), "short name"), (importing("$lib/rates"), "short name"),
    (importing("src/win"), "short name"), (importing("./win"), "the browser's `window` while src/win.ts loads"), (importing("winlib"), "`document` while node_modules/winlib/i.js loads"),
    ("const V = import.meta.env.VITE_V ?? 2;\n" + FEE.replace("* 2", "* V"), "import.meta.env"), ("$(() => 1);\n" + FEE.replace("n * 2", "2 * n"), "`$`"),
    ("const V = import.meta.glob('./*.ts') ? 2 : 1;\n" + FEE.replace("* 2", "* V"), "import.meta.glob"), ("const { VITE_V } = import.meta.env;\n" + FEE.replace("* 2", "* (VITE_V ? 1 : 2)"), "import.meta.env"),
    (importing("listed/deep"), "the package listed is not installed; install"), (importing("./made/v"), "src/made/v is not there and git ignores it"),
    (importing("tslib-x"), "a package of TypeScript files"), (importing("conds"), "conds offers `.` only to"), (importing("conds/sub/a"), "conds offers `./sub/a` only to"),
    (importing("esm"), "node_modules/esm names its code only in the field `module`"), (importing("./win?worker"), "src/win.ts?worker"),
    ("declare const __DEV__: boolean;\nconst V = __DEV__ ? 2 : 1;\n" + FEE.replace("* 2", "* V"), "`__DEV__`, which the file declares"),
    ("const V = navigator.serviceWorker.controller ? 1 : 2;\n" + FEE.replace("* 2", "* V"), "`navigator`"),
    ("const V = Number(localStorage.getItem('v') ?? 2);\n" + FEE.replace("* 2", "* V"), "`localStorage`")])
def test_untested_with_the_reason(tmp_path, make_cfg, text, says):
    r = checked(tmp_path, make_cfg, FILES, {"src/fee.ts": text})
    assert r.status == diff.UNTESTED and says in r.reason, (r.status, r.reason)


@needs_node
@pytest.mark.parametrize("tail, status", [("(function ($) { $(fee); })(django.jQuery);\n", diff.UNTESTED), ("var label = gettext('Fee');\n", diff.UNTESTED),
                                          ("var fs = require('fs');\ngettext('Fee');\n", diff.BROKEN), ("null.x;\n", diff.BROKEN)])
def test_a_script_of_a_page_may_use_what_another_script_defines(tmp_path, make_cfg, tail, status):
    r = checked(tmp_path, make_cfg, {**FILES, "static/package.json": "{}", "static/a.js": SCRIPT, ".gitignore": ".legacyguard/\nnode_modules/\n"}, {"static/a.js": SCRIPT.replace("n * 2", "2 * n") + tail})
    assert r.status == status and (status == diff.BROKEN or "another script of the page" in r.reason), (r.status, r.reason)


@needs_node
@pytest.mark.parametrize("text, more", [
    (importing("./gone"), {"src/gone.ts": None}), (importing("./gnoe"), {}), (importing("./gnoe.css"), {}), (importing("./bad"), {}), ("const V = (;\n" + FEE, {}),
    (importing("nobody"), {}), ("const V = RATEE;\n" + FEE.replace("* 2", "* V"), {}), ("const T = {} as any;\nconst V = T.a.b + (import.meta.env?.V ?? 2);\n" + FEE.replace("* 2", "* V"), {}), (importing("./gone").replace("{ V }", "{ VV as V }"), {}), (importing("conds/other"), {}),
    (importing("conds/off"), {}), (importing("hollow"), {}), (importing("./gnoe?worker"), {}), ("const V = [].x.y(navigator.userAgent);\n" + FEE.replace("* 2", "* V"), {}), (importing("node:fss"), {}), ("windoww.x = 1;\n" + FEE.replace("n * 2", "2 * n"), {}), ('throw new Error("window is not defined");\n' + FEE.replace("n * 2", "2 * n"), {}),
    ('throw new Error("Cannot find package \'listed\' imported from x");\n' + FEE.replace("n * 2", "2 * n"), {})])
def test_still_a_fault_of_the_change(tmp_path, make_cfg, text, more):
    old = {k: v for k, v in FILES.items() if k != "src/bad.ts" or "./bad" in text}
    if "(;" in text:  # no parser finds the function in it: the check that runs it is asked directly
        root = write_tree(tmp_path / "x", old)
        write_tree(tmp_path / "y", {**old, "src/fee.ts": text})
        res = node_diff.check(str(root), str(tmp_path / "y"), "src/fee.ts", "fee", [{"id": 0, "args": [1]}], [2], [2])
        assert res.status == "broken" and not js_load.explain(res.outcomes["new"][0]["load"], "src/fee.ts", (str(root), str(tmp_path / "y")), False)
        return
    r = checked(tmp_path, make_cfg, old, {"src/fee.ts": text, **more})
    assert r.status == diff.BROKEN, (r.status, r.reason)


NODE = "export class Node {\n  v = 2;\n}\n"
ITEM = 'import { Node } from "./node";\nexport class Item extends Node {}\n'
ITEMS = ITEM + FEE.replace("n * 2", "n * new Item().v")
USES_ITEM = 'import { Item } from "./item";\n' + FEE.replace("n * 2", "n * new Item().v")
PAGE = "var cfg = { rate: 2 };\nvar twice = cfg.rate * 2;\n" + SCRIPT
PATHS = json.dumps({"compilerOptions": {"paths": {"~/*": ["./src/*"], "@app/*": ["./src/*"]}}})
RATE_CJS = "exports.V = 2;\nexports.W = 3;\n"
CORE = {"packages/core/package.json": '{"name": "@ws/core", "type": "module", "exports": {".": "./i.js", "./sub": "./i.js"}}', "packages/core/i.js": "export const V = 2;\n"}
WS = {"node_modules/@ws/core": "../../packages/core"}


def swapped(text):
    """The same text with an edit in fee, so that there is something to check."""
    return text.replace("n * ", "1 * n * ") if "n * " in text else text.replace("2 * n", "n * 2")


@needs_node
@pytest.mark.parametrize("old, new", [
    ({"src/node.ts": NODE, "src/fee.ts": ITEMS}, {"src/fee.ts": swapped(ITEMS).replace('import { Node } from "./node";\n', "")}),
    ({"src/node.ts": NODE, "src/fee.ts": ITEMS}, {"src/fee.ts": swapped(ITEMS).replace("import { Node }", "import type { Node }")}),
    ({"src/node.ts": NODE, "src/item.ts": ITEM, "src/fee.ts": USES_ITEM}, {"src/fee.ts": swapped(USES_ITEM), "src/item.ts": "export class Item extends Node {}\n"}),
    ({"src/node.ts": NODE, "src/fee.ts": ITEMS}, {"src/fee.ts": swapped(USES_ITEM), "src/item.ts": "export class Item extends Node {}\n"}),
    ({"static/a.js": PAGE}, {"static/a.js": swapped(PAGE).replace("var cfg = { rate: 2 };\n", "")}),
    ({"static/a.js": PAGE}, {"static/a.js": swapped(PAGE).replace("var cfg =", "var config =")}),
    ({"static/a.js": PAGE.replace("var cfg", "(function () { window.cfg", 1).replace("2 };", "2 }; })();").replace("window", "globalThis")}, {"static/a.js": swapped(PAGE).replace("var cfg = { rate: 2 };\n", "").replace("cfg.rate", "1 * cfg.rate")}),
    ({"src/a.mjs": FEE.replace(": number", "")}, {"src/a.mjs": 'const V = require("./b.cjs");\n' + FEE.replace(": number", "").replace("* 2", "* V"), "src/b.cjs": "module.exports = 2;\n"}),
    ({"src/a.mts": FEE}, {"src/a.mts": 'const V = require("./b.cjs");\n' + FEE.replace("* 2", "* V"), "src/b.cjs": "module.exports = 2;\n"}),
    ({"src/a.cjs": SCRIPT + "module.exports = { fee };\n"}, {"src/a.cjs": swapped(SCRIPT) + "gettext;\nexports.fee = fee;\n"}),
    ({"src/a.js": 'const fs = require("node:fs");\nexports.fee = fee;\n' + SCRIPT}, {"src/a.js": 'import os from "node:os";\nconst fs = require("node:fs");\nexport { fee };\n' + swapped(SCRIPT)}),
    ({"src/fee.ts": 'import { createRequire } from "node:module";\nconst require = createRequire(import.meta.url);\nconst os = require("node:os");\n' + FEE},
     {"src/fee.ts": 'const os = require("node:os");\n' + swapped(FEE)}),
    ({"src/fee.ts": 'import "./dom";\nconst W = () => window.innerWidth;\nconst V = W();\n' + FEE, "src/dom.ts": "(globalThis as any).window = { innerWidth: 2 };\nexport {};\n"},
     {"src/fee.ts": "const W = () => window.innerWidth;\nconst V = W();\n" + swapped(FEE)}),
    ({"src/fee.ts": 'import "./dom";\nconst V = document.title;\n' + FEE, "src/dom.ts": "if (typeof document === 'undefined') (globalThis as any).document ??= { title: 2 };\nexport {};\n"},
     {"src/fee.ts": "const V = document.title + 1;\n" + swapped(FEE)}),
    ({"src/fee.ts": 'import "shim";\nconst V = window.innerWidth;\n' + FEE}, {"src/fee.ts": "const V = window.innerWidth;\n" + swapped(FEE)}),
    ({"src/fee.ts": 'import { navigator } from "./nav";\nconst V = navigator.gps.at;\n' + FEE, "src/nav.ts": "export const navigator = { gps: { at: 2 } };\n"},
     {"src/fee.ts": "const V = 1 * navigator.gps.at;\n" + swapped(FEE)}),
    ({"src/fee.ts": 'import d from "./d.json" with { type: "json" };\n' + FEE.replace("* 2", "* d.v")}, {"src/fee.ts": 'import d from "./d.json";\n' + swapped(FEE.replace("* 2", "* d.v"))}),
    ({"src/fee.ts": 'import os from "node:os";\n' + FEE}, {"src/fee.ts": 'import os from "nod:os";\nexport const eol = os.EOL;\n' + swapped(FEE)}),
    ({"src/fee.ts": importing("~/gone"), "tsconfig.json": PATHS}, {"src/fee.ts": swapped(importing("~/gone")), "tsconfig.json": "{}"}),
    ({"src/fee.ts": importing("~/gone"), "tsconfig.json": PATHS}, {"src/fee.ts": swapped(importing("~/gnoe"))}),
    ({"src/fee.ts": importing("./r.cjs"), "src/r.cjs": RATE_CJS}, {"src/fee.ts": swapped(importing("./r.cjs")), "src/r.cjs": "exports.W = 3;\n"}),
    ({"src/fee.ts": FEE, "src/r.cjs": RATE_CJS}, {"src/fee.ts": importing("./r.cjs").replace("{ V }", "{ VV as V }")}),
    ({"src/fee.ts": importing("@ws/core"), **CORE}, {"src/fee.ts": swapped(importing("@ws/core")), "packages/core/package.json": CORE["packages/core/package.json"].replace('".": "./i.js"', '".": {"browser": "./i.js"}')}),
    ({"src/fee.ts": importing("@ws/core/sub"), **CORE}, {"src/fee.ts": swapped(importing("@ws/core/sub")), "packages/core/package.json": CORE["packages/core/package.json"].replace("./sub", "./other")}),
    ({"src/fee.ts": importing("@ws/core"), **CORE, "packages/core/package.json": '{"name": "@ws/core", "type": "module", "main": "i.js"}'},
     {"src/fee.ts": swapped(importing("@ws/core")), "packages/core/package.json": '{"name": "@ws/core", "type": "module", "module": "i.js"}'}),
])
def test_what_the_old_version_had_and_the_change_removed_is_its_fault(tmp_path, make_cfg, old, new):
    """The old version loaded, and the same name, module or form is missing only now: neither the browser nor a bundler has part in it."""
    first = next(iter(new))
    (tmp_path / "proj/node_modules/@ws").mkdir(parents=True)
    (tmp_path / "proj/node_modules/@ws/core").symlink_to(WS["node_modules/@ws/core"])
    shim = {"node_modules/shim/package.json": '{"name": "shim", "main": "i.js"}', "node_modules/shim/i.js": "globalThis.window = { innerWidth: 2 };\n"}
    base = {**FILES, "static/package.json": "{}", ".gitignore": ".legacyguard/\nnode_modules/\nmade/\n"}
    if first == "src/a.js":
        base["package.json"] = "{}"
    r = checked(tmp_path, make_cfg, {**base, **old}, new, {**INSTALLED, **shim}, "fee")
    assert r.status == diff.BROKEN, (r.status, r.reason)


@needs_node
@pytest.mark.parametrize("old, new", [
    ({"src/fee.ts": 'export const later = () => import("./win");\n' + FEE}, {"src/fee.ts": 'import "./win";\nexport const later = () => import("./win");\n' + swapped(FEE)}),
    ({"src/fee.ts": "function wide() {\n  return window.innerWidth;\n}\n" + FEE}, {"src/fee.ts": "function wide() {\n  return window.innerWidth;\n}\nconst V = wide();\n" + swapped(FEE)}),
    ({"src/fee.ts": "const DEV = false;\nif (DEV) window.innerWidth;\n" + FEE}, {"src/fee.ts": "const DEV = true;\nif (DEV) window.innerWidth;\n" + swapped(FEE)}),
    ({"src/fee.ts": "declare const VERSION: string;\nexport const said = () => VERSION;\n" + FEE}, {"src/fee.ts": "declare const VERSION: string;\nexport const said = VERSION;\n" + swapped(FEE)}),
    ({"src/fee.ts": "// Node, a class of ours\nexport function at(Node: number) {\n  const Text = Node;\n  return Text;\n}\n" + FEE}, {"src/fee.ts": "export class Item extends Node {}\n" + swapped(FEE)}),
    ({"src/node.ts": NODE, "src/fee.ts": 'import { Node } from "./node";\nexport const make = () => new Node();\n' + FEE},
     {"src/fee.ts": 'import { Node } from "./node";\nimport "./page";\nexport const make = () => new Node();\n' + swapped(FEE), "src/page.ts": "export class Page extends Node {}\n"}),
    ({"src/fee.ts": "export declare var VERSION: string;\n" + FEE}, {"src/fee.ts": "export declare var VERSION: string;\nexport const said = VERSION;\n" + swapped(FEE)}),
    ({"src/fee.ts": FEE}, {"src/fee.ts": 'import db from "bun:sqlite";\nexport const open = db;\n' + swapped(FEE)}),
    ({"src/fee.ts": FEE, **CORE}, {"src/fee.ts": 'import { V } from "@ws/core";\nexport const W = V;\n' + swapped(FEE), "packages/core/package.json": CORE["packages/core/package.json"].replace('".": "./i.js"', '".": {"browser": "./i.js"}')}),
])
def test_what_the_old_version_never_ran_is_not(tmp_path, make_cfg, old, new):
    (tmp_path / "proj/node_modules/@ws").mkdir(parents=True)
    (tmp_path / "proj/node_modules/@ws/core").symlink_to(WS["node_modules/@ws/core"])
    r = checked(tmp_path, make_cfg, {**FILES, ".gitignore": ".legacyguard/\nnode_modules/\n", **old}, new, INSTALLED, "fee")
    assert r.status == diff.UNTESTED and "Node could not load it" in r.reason, (r.status, r.reason)


VIEW = "export interface Props { rate: number }\nconst root = document.body;\nexport const V = 2;\nexport function show(p: Props): void { root.append(String(p.rate)); }\n"
TYPED = "export function fee(n: number, p?: Props): number {\n  return n * 2;\n}\n"
WITH_VALUE = TYPED.replace("n * 2", "n * V")
DEFINED = "const __DEV__ = process.env.NODE_ENV !== 'production';\nconst rate = __DEV__ ? 2 : 2;\n" + FEE.replace("* 2", "* rate")


@needs_node
@pytest.mark.parametrize("old, new, says", [
    # TypeScript drops an import that is used for types only: the old version never loaded the file
    ({"src/view.ts": VIEW, "src/fee.ts": 'import { Props } from "./view";\n' + TYPED}, {"src/fee.ts": 'import { Props, V } from "./view";\n' + WITH_VALUE}, "`document` while src/view.ts loads"),
    ({"src/view.ts": VIEW, "src/index.ts": 'export * from "./view";\n', "src/fee.ts": 'import { Props } from "./index";\n' + TYPED},
     {"src/fee.ts": 'import { Props, V } from "./index";\n' + WITH_VALUE}, "`document` while src/view.ts loads"),
    ({"src/view.ts": VIEW.replace("document.body", "import.meta.env.VITE_X as any"), "src/fee.ts": 'import { Props } from "./view";\n' + TYPED},
     {"src/fee.ts": 'import { Props, V } from "./view";\n' + WITH_VALUE}, "import.meta.env"),
    ({"src/view.ts": VIEW, "src/fee.ts": 'import { V } from "./view";\ntype Rate = typeof V;\nexport const add = (a: number, b: typeof V) => a + b;\n' + FEE},
     {"src/fee.ts": 'import { V } from "./view";\ntype Rate = typeof V;\nexport const add = (a: number, b: typeof V) => a + b;\n' + FEE.replace("* 2", "* V")}, "`document` while src/view.ts loads"),
    # a constant that the bundler defines from now on
    ({"src/fee.ts": DEFINED}, {"src/fee.ts": DEFINED.replace("const __DEV__ = process.env.NODE_ENV !== 'production'", "declare const __DEV__: boolean").replace("n * rate", "rate * n")}, "`__DEV__`, which the file declares"),
    # a script of a page split in two
    ({"static/a.js": PAGE}, {"static/a.js": swapped(PAGE).replace("var cfg = { rate: 2 };\n", ""), "static/config.js": "var cfg = { rate: 2 };\n"}, "another script of the page"),
    ({"static/a.js": PAGE}, {"static/a.js": swapped(PAGE).replace("var cfg = { rate: 2 };\n", ""), "static/config.js": "(function () {\n  window.cfg = { rate: 2 };\n})();\n"}, "another script of the page"),
    ({"static/a.js": "function getRate() { return 2; }\nvar rate = getRate();\n" + SCRIPT}, {"static/a.js": "var rate = getRate();\n" + swapped(SCRIPT), "static/util.js": "function getRate() { return 2; }\n"}, "another script of the page"),
    # a path to the types of a package that is not installed
    ({"tsconfig.json": json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"listed": ["./node_modules/@types/listed"]}}}), "src/fee.ts": FEE}, {"src/fee.ts": importing("listed")}, "the package listed is not installed"),
])
def test_a_harmless_change_of_form_is_no_fault(tmp_path, make_cfg, old, new, says):
    r = checked(tmp_path, make_cfg, {**FILES, "static/package.json": "{}", ".gitignore": ".legacyguard/\nnode_modules/\n", **old}, new, INSTALLED, "fee")
    assert r.status == diff.UNTESTED and says in r.reason, (r.status, r.reason)


@needs_node
def test_a_definition_that_only_a_module_or_a_comment_has_is_no_script_of_the_page(tmp_path, make_cfg):
    new = {"static/a.js": swapped(PAGE).replace("var cfg = { rate: 2 };\n", ""), "static/m.js": "export const cfg = { rate: 2 };\n", "static/c.js": "// var cfg\nfunction f(cfg) { return cfg; }\n"}
    r = checked(tmp_path, make_cfg, {**FILES, "static/package.json": "{}", ".gitignore": ".legacyguard/\nnode_modules/\n", "static/a.js": PAGE}, new, INSTALLED, "fee")
    assert r.status == diff.BROKEN, (r.status, r.reason)


@needs_node
def test_commonjs_names_depend_on_the_kind_of_project(tmp_path, make_cfg):
    text = "const HERE = __dirname;\n" + FEE.replace("n * 2", "HERE ? 2 * n : 0")
    assert checked(tmp_path / "a", make_cfg, FILES, {"src/fee.ts": text}).status == diff.BROKEN
    r = checked(tmp_path / "b", make_cfg, {**FILES, "package.json": "{}"}, {"src/fee.ts": text})
    assert r.status == diff.UNTESTED and "once compiled to CommonJS" in r.reason, r.reason


@needs_node
def test_errors_of_the_projects_own_code_are_differences(tmp_path, make_cfg):
    find = "export function find(name: string): string {\n  if (name) throw new Error(`Cannot find module 'plugin-${name}'`);\n  return name;\n}\n"
    r = checked(tmp_path, make_cfg, {**FILES, "src/fee.ts": find}, {"src/fee.ts": find.replace("throw new Error(`Cannot find module 'plugin-${name}'`)", 'return "default"')})
    assert r.status == diff.DIFFERENT, (r.status, r.reason)


@needs_node
@pytest.mark.parametrize("kept, says", [(True, "the package oldlib is not installed; install"), (False, "oldlib, which the change removed from package.json")])
def test_a_package_that_only_the_old_code_needs(tmp_path, make_cfg, kept, says):
    use = 'function pick(n) {\n  return require("oldlib").r(n);\n}\nmodule.exports = { pick };\n'
    old = {**FILES, "web/package.json": '{"dependencies": {"oldlib": "1"}}', "web/app.cjs": use}
    new = {"web/app.cjs": use.replace('require("oldlib").r(n)', "n + 1"), **({} if kept else {"web/package.json": "{}"})}
    r = checked(tmp_path, make_cfg, old, new)
    assert r.status == diff.UNTESTED and says in r.reason and not r.differences, (r.status, r.reason)


def test_a_result_that_cannot_be_judged_stays(tmp_path):
    r = diff.Result("a.ts", "f", diff.BROKEN, "", reason="x")
    js_load.settle([r], {0: ([], object())}, str(tmp_path), str(tmp_path))
    js_load.settle([r], {}, os.devnull, os.devnull)
    assert (r.status, r.reason) == (diff.BROKEN, "x")
