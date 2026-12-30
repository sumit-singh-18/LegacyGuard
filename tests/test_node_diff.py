"""M5 step 4: OLD-A/OLD-B/NEW Node runs compared on the guard side (runner/node_diff.py)."""
import shutil
from pathlib import Path

import pytest

from runner import node_diff

FIX = Path(__file__).resolve().parent / "fixtures" / "ts" / "plain"
pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"),
                                reason="node with TypeScript type stripping not installed")


def trees(tmp_path, old_text, new_text, name="src/fee.ts"):
    for side, text in (("old", old_text), ("new", new_text)):
        root = tmp_path / side
        shutil.copytree(FIX, root)
        (root / name).write_text(text)
    return str(tmp_path / "old"), str(tmp_path / "new")


BASE = (FIX / "src" / "fee.ts").read_text()
LATE = [{"id": i, "args": [d, 100]} for i, d in enumerate([0, 3, 6, 9, 30])]


def test_behaviour_change_is_different_with_a_counterexample(tmp_path):
    old, new = trees(tmp_path, BASE, BASE.replace("balance * 0.1 + days", "balance * 0.2 + days"))
    r = node_diff.check(old, new, "src/fee.ts", "lateFee", LATE, [15], [15])
    assert r.status == "different"
    assert r.counterexample["old"]["v"] != r.counterexample["new"]["v"]
    assert "lateFee(6, 100)" in r.reason


def test_same_behaviour_with_every_changed_line_run_is_verified(tmp_path):
    old, new = trees(tmp_path, BASE, BASE.replace("balance * 0.1 + days", "days + balance * 0.1"))
    r = node_diff.check(old, new, "src/fee.ts", "lateFee", LATE, [15], [15])
    assert r.status == "verified", r.reason


def test_unreached_changed_line_is_untested(tmp_path):
    old, new = trees(tmp_path, BASE, BASE.replace("balance * 0.1 + days", "days + balance * 0.1"))
    r = node_diff.check(old, new, "src/fee.ts", "lateFee", [{"id": 1, "args": [1, 100]}], [15], [15])
    assert r.status == "untested"
    assert "never ran" in r.reason and r.unreached == {"old": [15], "new": [15]}


def test_blocked_inputs_are_not_compared(tmp_path):
    old, new = trees(tmp_path, BASE, BASE.replace("return 1; }", "return 2; }"))
    r = node_diff.check(old, new, "src/fee.ts", "saves", [{"id": 1, "args": ["a"]}], [24], [24])
    assert r.status == "untested" and r.reason.startswith("needs file write")


def test_noise_in_old_is_not_compared(tmp_path):
    noisy = BASE + "\nlet n = 0;\nexport function counter(x: number) { n += 1; return x + n; }\n"
    old, new = trees(tmp_path, noisy, noisy)
    # the same process keeps module state: inputs 1 and 2 see n=1 and n=2 in every run, so they agree
    r = node_diff.check(old, new, "src/fee.ts", "counter", [{"id": 1, "args": [1]}, {"id": 2, "args": [1]}], [], [])
    assert r.status == "verified" and r.compared == 2


def test_endless_loop_times_out_without_hanging(tmp_path):
    loop = BASE + "\nexport function spin(x: number) { while (x > 0) {} return x; }\n"
    old, new = trees(tmp_path, loop, loop)
    out = node_diff.run_tree(new, "src/fee.ts", "spin", [{"id": 1, "args": [0]}, {"id": 2, "args": [1]},
                                                         {"id": 3, "args": [0]}], item_timeout_s=0.5)
    assert [o["k"] for o in out] == ["return", "timeout", "return"]


def _harness(tmp_path, body, target="src/fee.ts::Account.charge"):
    p = tmp_path / "h.ts"
    p.write_text(f'import {{ Account }} from "@tree/src/fee";\nexport const TARGET = "{target}";\n{body}\n')
    return str(p)


GOOD = "export function generate(rng: any) { return { self: new Account(rng.int(0, 500)), args: [rng.int(0, 200)] }; }"


def test_valid_harness_reports_reach(tmp_path):
    h = _harness(tmp_path, GOOD)
    r = node_diff.validate_harness(str(FIX), "src/fee.ts", "Account.charge", h, [7, 9], samples=20)
    assert r["valid"], r["text"]
    assert r["reach"]["reached"] == [7, 9]


def test_harness_refusals(tmp_path):
    wrong = node_diff.validate_harness(str(FIX), "src/fee.ts", "Account.charge",
                                       _harness(tmp_path, GOOD, target="src/fee.ts::x"), [7], samples=5)
    assert "TARGET must be" in wrong["text"]
    impure = node_diff.validate_harness(str(FIX), "src/fee.ts", "Account.charge", _harness(
        tmp_path, "let c = 0;\nexport function generate(rng: any) { c += 1; return { self: new Account(c), args: [1] }; }"),
        [7], samples=5)
    assert not impure["valid"] and "not deterministic" in impure["text"]
    broken = node_diff.validate_harness(str(FIX), "src/fee.ts", "Account.charge", _harness(
        tmp_path, "export function generate(rng: any) { if (rng.bool(0.9)) throw new Error('no'); "
                  "return { self: new Account(1), args: [1] }; }"), [7], samples=20)
    assert not broken["valid"] and "got past the harness" in broken["text"]


def test_mutants_keep_line_numbers_and_skip_strings():
    src = 'function f(a: number) {\n  if (a > 3 && a !== 9) { return "x > y"; }\n  return a * 2; // a + b\n}\n'
    ms = node_diff.mutants(src, [2, 3], k=8)
    assert ms and all(m["source"].count("\n") == src.count("\n") for m in ms)
    assert {m["line"] for m in ms} == {2, 3}
    assert all('"x > y"' in m["source"] and "// a + b" in m["source"] for m in ms)
    assert ("*", "/") in {(m["from"], m["to"]) for m in ms}


def test_mutant_score_kills_with_good_inputs_not_with_weak_ones(tmp_path):
    items = LATE
    old = node_diff.run_tree(str(FIX), "src/fee.ts", "lateFee", items)
    good = node_diff.mutant_score(str(FIX), "src/fee.ts", "lateFee", items, old, [14, 15])
    assert good["total"] >= 4 and good["killed"] >= good["total"] - 2, good
    weak_items = [{"id": 1, "args": [0, 100]}]
    weak_old = node_diff.run_tree(str(FIX), "src/fee.ts", "lateFee", weak_items)
    weak = node_diff.mutant_score(str(FIX), "src/fee.ts", "lateFee", weak_items, weak_old, [14, 15])
    assert weak["killed"] < good["killed"]


QUOTES = (FIX / "src" / "quotes.ts").read_text()
QH = str(FIX / "quotes.harness.ts")
QITEMS = [{"id": i, "harness": QH, "seed": str(i)} for i in range(30)]


def test_fake_http_client_via_harness_different_and_verified(tmp_path):
    old, new = trees(tmp_path, QUOTES, QUOTES.replace("/ 100;", "/ 1000;"), name="src/quotes.ts")
    r = node_diff.check(old, new, "src/quotes.ts", "priceOf", QITEMS, [10], [10])
    assert r.status == "different" and r.counterexample["recipe"]
    old, new = trees(tmp_path / "b", QUOTES, QUOTES.replace("res.status !== 200", "200 !== res.status"),
                     name="src/quotes.ts")
    r = node_diff.check(old, new, "src/quotes.ts", "priceOf", QITEMS, [7], [7])
    assert r.status == "verified", r.reason


def test_fake_records_requests_so_a_url_change_is_different(tmp_path):
    # the fake is an argument and records each URL in its own state, so a changed request is a changed effect
    old, new = trees(tmp_path, QUOTES, QUOTES.replace("encodeURIComponent(sku)", "sku"), name="src/quotes.ts")
    r = node_diff.check(old, new, "src/quotes.ts", "priceOf", QITEMS, [6], [6])
    assert r.status == "different", r.reason
    assert r.counterexample["old"]["state"] != r.counterexample["new"]["state"]


def test_broken_when_the_edited_file_no_longer_loads(tmp_path):
    old, new = trees(tmp_path, BASE, BASE + "\nthrow new Error('boom at load');\n")
    r = node_diff.check(old, new, "src/fee.ts", "lateFee", LATE, [15], [15])
    assert r.status == "broken" and "boom at load" in r.reason


def test_enum_in_the_target_file_is_transformed_and_lines_map_back(tmp_path):
    src = "enum Tier { Low, High }\n" + BASE  # every line of BASE moves down by one
    old, new = trees(tmp_path, src, src)
    (a, b) = node_diff.run_tree(new, "src/fee.ts", "lateFee", [{"id": 1, "args": [3, 100]}, {"id": 2, "args": [9, 100]}])
    assert a["k"] == b["k"] == "return"
    assert 16 in b["lines"] and 16 not in a["lines"] and 18 in a["lines"]


def test_paths_inside_the_check_are_not_a_change(tmp_path):
    """2026-12-16: the two trees and each run's working folder have different paths; a function returning one reads the same."""
    src = BASE + "\nexport function where(x: number) { return [process.cwd(), import.meta.dirname + '/data', x]; }\n"
    old, new = trees(tmp_path, src, src.replace("'/data', x]", "'/data', x + 0]"))
    items = [{"id": 1, "args": [1]}, {"id": 2, "args": [2]}]
    r = node_diff.check(old, new, "src/fee.ts", "where", items, [], [])
    assert r.status == "verified" and r.compared == 2, (r.reason, r.counterexample)
    old, new = trees(tmp_path / "b", src, src.replace("'/data', x]", "'/other', x]"))
    assert node_diff.check(old, new, "src/fee.ts", "where", items, [], []).status == "different"


def test_a_package_path_without_its_ending_loads(tmp_path):
    """A project compiled to CommonJS writes "pkg/lib/f"; require() finds the file, Node's module resolver does not."""
    old = 'import two from "pkg/lib/two";\nexport function fee(n: number) {\n  return n * two;\n}\n'
    base, work = trees(tmp_path, old, old.replace("n * two", "two * n"))
    pkg = {"node_modules/pkg/package.json": '{"name": "pkg"}', "node_modules/pkg/lib/two.js": "module.exports = 2;\n"}
    for t in (base, work):
        for rel, text in pkg.items():
            (Path(t) / rel).parent.mkdir(parents=True, exist_ok=True)
            (Path(t) / rel).write_text(text)
    res = node_diff.check(base, work, "src/fee.ts", "fee", [{"id": 0, "args": [3]}], [3], [3], sandbox="off")
    assert res.status == "verified", (res.status, res.reason)


def test_a_named_import_node_cannot_read_is_not_called_broken(tmp_path):
    old = "export function fee(n: number) {\n  return n * 2;\n}\n"
    base, work = trees(tmp_path, old, 'import { two } from "pkg";\n' + old.replace("2", "two"))
    for t in (base, work):
        (Path(t) / "node_modules/pkg").mkdir(parents=True)
        (Path(t) / "node_modules/pkg/package.json").write_text('{"name": "pkg", "main": "i.js"}')
        (Path(t) / "node_modules/pkg/i.js").write_text('module.exports = Object.assign({}, { two: 2 });\n')
    res = node_diff.check(base, work, "src/fee.ts", "fee", [{"id": 0, "args": [3]}], [2], [3], sandbox="off")
    assert res.status == "untested" and "without compiling it" in res.reason, (res.status, res.reason)


def test_a_returned_function_is_no_evidence(tmp_path):
    old = "export function rule(n: number) {\n  return (x: number) => x < n;\n}\n"
    base, work = trees(tmp_path, old, old.replace("x < n", "x <= n"))
    res = node_diff.check(base, work, "src/fee.ts", "rule", [{"id": 0, "args": [3]}], [2], [2], sandbox="off")
    assert (res.status, res.reason) == ("untested", node_diff.OPAQUE_REASON)


def test_stand_in_callbacks_and_symbols_are_given_and_shown(tmp_path):
    old = "export function f(g: (x: number) => number, k: symbol) {\n  return g(2) + 1 + (k.description ?? '');\n}\n"
    base, work = trees(tmp_path, old, old.replace("+ 1", "+ 2"))
    items = [{"id": i, "args": [g, {"t": "symbol", "v": "s"}]} for i, g in enumerate(({"t": "js_fn"}, {"t": "js_fn", "v": 5}))]
    res = node_diff.check(base, work, "src/fee.ts", "f", items, [2], [2], sandbox="off")
    assert [(d["old"]["v"]["v"], d["new"]["v"]["v"]) for d in res.differences] == [("3s", "4s"), ("6s", "7s")]
    assert [node_diff.input_text(a) for a in items[0]["args"]] == ["(x) => x", 'Symbol("s")'] and node_diff.input_text(items[1]["args"][0]) == "() => 5"


def test_a_package_built_for_bundlers_loads_or_is_not_called_broken(tmp_path):
    old = "export function fee(n: number) {\n  return n * 2;\n}\n"
    base, work = trees(tmp_path, old, 'import two from "pkg/es/two.js";\n' + old.replace("2", "two"))
    pkg = tmp_path / "elsewhere/node_modules/pkg"  # linked into both trees, as the baseline's packages are
    (pkg / "es").mkdir(parents=True)
    (pkg / "package.json").write_text('{"name": "pkg", "type": "module"}')
    (pkg / "es/two.js").write_text('import one from "./one";\nexport default one + 1;\n')
    (pkg / "es/one.js").write_text("export default 1;\n")
    for t in (base, work):
        (Path(t) / "node_modules").symlink_to(pkg.parent)
    args = ([{"id": 0, "args": [3]}], [2], [3])
    assert node_diff.check(base, work, "src/fee.ts", "fee", *args, sandbox="off").status == "verified"
    (pkg / "es/one.js").unlink()
    res = node_diff.check(base, work, "src/fee.ts", "fee", *args, sandbox="off")
    assert res.status == "untested" and "without compiling it" in res.reason, (res.status, res.reason)
    (Path(work) / "src/fee.ts").write_text('import two from "./gone";\n' + old.replace("2", "two"))
    assert node_diff.check(base, work, "src/fee.ts", "fee", *args, sandbox="off").status == "broken"


def test_the_text_names_what_changed_in_an_argument():
    def lst(*v):
        return {"t": "list", "v": [x if isinstance(x, dict) else {"t": "v", "v": x} for x in v]}

    def obj(**kw):
        return {"t": "obj", "cls": "E", "state": {"t": "dict", "v": [[{"t": "v", "v": k}, v if isinstance(v, dict) else {"t": "v", "v": v}]
                                                                     for k, v in kw.items()]}}
    done = {"k": "return", "v": {"t": "undefined"}}
    before, after = node_diff.pair_text({**done, "state": {"args": lst(1, lst(obj(a=1, b=2)))}}, {**done, "state": {"args": lst(1, lst(obj(a=1, b=3)))}})
    assert (before, after) == ("returns undefined, then argument 2[0].b = 2", "returns undefined, then argument 2[0].b = 3")
    before, after = node_diff.pair_text({**done, "state": {"args": None}}, {**done, "state": {"args": lst(lst(1))}}, {"args": lst(lst())})
    assert before.endswith("then argument 1 = []") and after.endswith("then argument 1 = [1]")
    before, after = node_diff.pair_text({**done, "state": {"args": None}}, {**done, "state": {"args": lst(1)}})
    assert before.endswith("arguments unchanged") and after.endswith("arguments changed")
    same = {**done, "state": {"args": lst(1), "self": None}}
    assert node_diff.pair_text(same, same) == ("returns undefined", "returns undefined")


def _package(root: Path, name: str, meta: str, files: dict) -> None:
    pkg = root / "node_modules" / name
    pkg.mkdir(parents=True)
    (pkg / "package.json").write_text(meta)
    for rel, text in files.items():
        (pkg / rel).write_text(text)


# Functions put on the export by a loop: Node lists none of them for `import * as`, the compiler copies them all.
KIT = 'const fns = { twice: (x) => 2 * x, half: (x) => x / 2 };\nfor (const k of Object.keys(fns)) exports[k] = fns[k];\n'


@pytest.mark.parametrize("head", ["", "enum Kind { A, B }\n"])
def test_a_whole_package_import_has_every_function_as_when_compiled(tmp_path, head):
    old_text = head + "import * as kit from 'kit';\nconst start = kit.twice(1);\nexport function f(x: number) {\n  return kit.twice(x) + start;\n}\n"
    old, new = trees(tmp_path, old_text, old_text.replace("kit.twice(x)", "kit.half(x)"), "src/k.ts")
    for root in (old, new):
        (Path(root) / "package.json").write_text('{"name": "p"}')
        _package(Path(root), "kit", '{"name": "kit", "main": "index.js"}', {"index.js": KIT})
    line = 4 + bool(head)
    r = node_diff.check(old, new, "src/k.ts", "f", [{"id": 1, "args": [8]}], [line], [line])
    assert r.status == "different", r.reason
    assert (r.counterexample["old"]["v"]["v"], r.counterexample["new"]["v"]["v"]) == (18, 6)
    assert (r.reached_old, r.reached_new) == ([line], [line])


def test_a_whole_package_import_is_left_alone_where_node_reads_it_itself(tmp_path):
    text = "import * as kit from 'kit';\nimport * as path from 'path';\nexport function f(x: number) {\n  return [typeof kit.twice, typeof kit.default, path.basename('a/b'), x].join();\n}\n"
    dual = '{"name": "kit", "exports": {"import": "./index.mjs", "require": "./index.js"}}'
    cases = {"own": (None, '{"name": "kit", "main": "index.js"}', "undefined,object,b,1"),  # a project of modules: no compiler rule
             "dual": ('{"name": "p"}', dual, "function,undefined,b,1")}
    for case, (project, meta, want) in cases.items():
        old, new = trees(tmp_path / case, text, text, "src/k.ts")
        for root in (old, new):
            (Path(root) / "package.json").write_text(project or '{"name": "p", "type": "module"}')
            _package(Path(root), "kit", meta, {"index.js": KIT, "index.mjs": "export const twice = (x) => 2 * x;\n"})
        out = node_diff.run_tree(new, "src/k.ts", "f", [{"id": 1, "args": [1]}])[0]
        assert out["k"] == "return", (case, out)
        assert out["v"]["v"] == want, case


def test_source_text_quoted_in_an_error_is_not_a_change(tmp_path):
    base = ("'use strict';\nexport function f(x: number) {\n  const g = () => { return x + 1; };\n  Object.freeze(g);\n"
            "  (g as any).extra.y = 1;\n}\nexport function mark(x: number) {\n  const g = () => { return x + 1; };\n"
            "  (g as any).name = 'n';\n  return x;\n}\nexport function take(meta: any) {\n  const { req } = meta;\n  return req;\n}\n")
    old, new = trees(tmp_path, base, base.replace("x + 1", "1 + x").replace("(meta: any)", "(info: any)").replace("= meta;", "= info;"), "src/m.ts")
    r = node_diff.check(old, new, "src/m.ts", "mark", [{"id": 1, "args": [1]}], [], [])
    assert r.status == "untested" and "the same error in both versions" in r.reason, r.reason
    r = node_diff.check(old, new, "src/m.ts", "take", [{"id": 1, "args": [None]}, {"id": 2, "args": [{"req": 1}]}], [13], [13])
    assert r.status == "verified", r.reason
    a = {"k": "raise", "type": "TypeError", "v": "Cannot assign to read only property 'name' of function '() => { a; }'"}
    assert node_diff.comparable(a) != node_diff.comparable({**a, "v": a["v"].replace("'name'", "'length'")})
    assert node_diff.comparable({**a, "type": "Error"})["v"] == a["v"]  # only the engine's own errors
    own = {**a, "v": "Argument 1 of function 'add' must be a number"}  # a project's own message is compared whole
    assert node_diff.comparable(own)["v"] == own["v"]
    then = {"k": "return", "v": 1, "then": a}
    assert node_diff.comparable(then)["then"]["v"].endswith("'<its source>'") and then["then"]["v"] == a["v"]  # the record itself is left as it was
