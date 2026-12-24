"""Live replay for TypeScript/JavaScript (runner/js_live.py): an edit judged on the calls the project's own tests make.

Most tests use node:test, which needs nothing installed; the last ones run vitest and jest when LEGACYGUARD_TEST_JS is set."""
import json
import os
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

from conftest import write_tree  # noqa: E402
from guardlib import engine, ledger  # noqa: E402
from runner import diff, js_live, node_diff  # noqa: E402

pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")
REAL = os.environ.get("LEGACYGUARD_TEST_JS")


def check(tmp_path, make_cfg, old, new, tests, name="src/m.ts", extra=None, links=None, **bd):
    files = {"package.json": '{"type": "module"}', **(extra or {}), **({"test/m.test.ts": tests} if isinstance(tests, str) else tests)}
    root = write_tree(tmp_path / "p", {**files, name: new})
    cfg = make_cfg(root)
    cfg.behavioral_diff.update(bd)
    base = write_tree(cfg.state_dir / "baseline", {**files, name: old})
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    if links:
        (root / "node_modules").symlink_to(links)
    targets = [t for t in engine.targets_for(cfg, name, {"findings": []}) if not t.via]
    return {r.qualname: r for r in diff.run(cfg, str(base), str(root), targets)}


def suite(body, names, frm="../src/m.ts"):
    return f'import test from "node:test";\nimport assert from "node:assert";\nimport {{ {names} }} from "{frm}";\n{body}\n'


CART = """interface Cart { prices(): number[] }
export function total(cart: Cart): number {
  let sum = 0;
  for (const p of cart.prices()) sum += p;
  return sum;
}
"""
CART_TEST = suite('test("sums", () => { total({ prices: () => [1, 2] }); total({ prices: () => [] }); });', "total")


def test_a_call_only_the_tests_can_make_shows_the_change(tmp_path, make_cfg):
    r = check(tmp_path, make_cfg, CART, CART.replace("sum = 0", "sum = 1"), CART_TEST)["total"]
    assert r.status == diff.DIFFERENT and r.differences[0]["source"] == "live", r
    d = r.differences[0]
    assert "in test/m.test.ts" in d["call"] and (d["before"], d["after"]) in {("returns 0", "returns 1"), ("returns 3", "returns 4")}


def test_the_same_behaviour_passes_and_live_can_be_switched_off(tmp_path, make_cfg):
    new = CART.replace("sum += p", "sum = sum + p")
    r = check(tmp_path, make_cfg, CART, new, CART_TEST)["total"]
    assert r.status == diff.DONE and r.live_compared == 2 and r.statements_reached == r.statements_total, r
    r = check(tmp_path / "off", make_cfg, CART, new, CART_TEST, live=False)["total"]
    assert r.status == diff.UNTESTED and not r.live_calls


FACTORY = """export function rule(limit: { max: number }, options?: { each?: boolean }) {
  return {
    check: (value: unknown) => {
      return typeof value === "number" && value < limit.max;
    },
    text: () => "too big",
  };
}
"""
FACTORY_TEST = suite('test("rule", () => { const r = rule({ max: 3 }); r.check(2); r.check(3); r.check("a"); r.text(); });', "rule")


def test_a_change_inside_a_returned_function_is_seen_when_the_tests_call_it(tmp_path, make_cfg):
    r = check(tmp_path, make_cfg, FACTORY, FACTORY.replace("value < limit", "value <= limit"), FACTORY_TEST)["rule"]
    assert r.status == diff.DIFFERENT, r
    (d,) = [d for d in r.differences if d["source"] == "live"]
    assert "check" in d["call"] and (d["before"], d["after"]) == ("returns false", "returns true")


def test_a_refactored_returned_function_passes_only_when_it_was_called(tmp_path, make_cfg):
    new = FACTORY.replace("value < limit.max", "limit.max > value")
    assert check(tmp_path, make_cfg, FACTORY, new, FACTORY_TEST)["rule"].status == diff.DONE
    never = suite('test("rule", () => { rule({ max: 3 }); });', "rule")
    r = check(tmp_path / "never", make_cfg, FACTORY, new, never)["rule"]
    assert r.status == diff.UNTESTED, r


def test_an_option_no_test_passes_is_not_a_pass(tmp_path, make_cfg):
    new = FACTORY.replace("return typeof value", "return !options?.each && typeof value")
    r = check(tmp_path, make_cfg, FACTORY, new, FACTORY_TEST)["rule"]
    assert r.status == diff.UNTESTED and "`options`" in r.reason and "undefined in every call" in r.reason, r


def test_noise_and_endless_loops_give_no_pass(tmp_path, make_cfg):
    noisy = CART.replace("return sum;", "return sum + process.hrtime()[1] + Math.random();")
    r = check(tmp_path, make_cfg, noisy, noisy.replace("sum += p", "sum = sum + p"), CART_TEST)["total"]
    assert r.status == diff.UNTESTED and "disagreed with itself" in r.reason, r
    new = CART.replace("let sum = 0;", "let sum = 0;\n  while (cart.prices().length === 0) sum = 0;")
    r = check(tmp_path / "loop", make_cfg, CART, new, CART_TEST, live={"timeout_s": 6})["total"]
    assert r.status != diff.DONE and r.live_note == js_live.NOTE["hung"], r


BOX = """type Log = { add(x: string): void };
export class Box {
  items: string[] = [];
  log: Log;
  constructor(log: Log, start: string) {
    this.log = log;
    this.items.push(start);
  }
  put(x: string) {
    this.items.push(x);
  }
  async load(get: { n(): Promise<number> }) {
    const n = await get.n();
    return n + 1;
  }
}
"""
BOX_TEST = suite('test("box", async () => { const b = new Box({ add() {} }, "a"); b.put("b"); await b.load({ n: async () => 1 }); });', "Box")


def test_what_a_call_does_to_its_arguments_is_compared_and_shown(tmp_path, make_cfg):
    old = "type Bag = { items: string[], tag(): string };\nexport function mark(bag: Bag): void {\n  bag.items.push(bag.tag());\n}\n"
    tests = suite('test("mark", () => { mark({ items: ["a"], tag: () => "b" }); });', "mark")
    r = check(tmp_path, make_cfg, old, old.replace("push", "unshift"), tests)["mark"]
    (d,) = [d for d in r.differences if d["source"] == "live"]
    assert d["before"] == 'returns undefined, then argument 1.items[0] = "a"' and d["after"] == 'returns undefined, then argument 1.items[0] = "b"', d


def test_methods_and_promises(tmp_path, make_cfg):
    r = check(tmp_path, make_cfg, BOX, BOX.replace("this.items.push(x)", "this.items.unshift(x)"), BOX_TEST)["Box.put"]
    (d,) = [d for d in r.differences if d["source"] == "live"]
    assert d["state"] and '["a", "b"]' in d["before"] and '["b", "a"]' in d["after"], r
    r = check(tmp_path / "load", make_cfg, BOX, BOX.replace("n + 1", "n + 2"), BOX_TEST)["Box.load"]
    assert [(d["before"], d["after"]) for d in r.differences if d["source"] == "live"] == [("returns 2", "returns 3")]


def test_a_constructor_is_judged_on_the_object_it_makes(tmp_path, make_cfg):
    new = BOX.replace("this.items.push(start)", "this.items.push(start, start)")
    r = check(tmp_path, make_cfg, BOX, new, BOX_TEST)["Box.constructor"]
    assert r.status == diff.DIFFERENT and any(d["source"] == "live" and '["a", "a"]' in d["after"] for d in r.differences), r


def test_calls_of_two_test_files_are_not_mixed(tmp_path, make_cfg):
    """The same input under the same test name gives another result in the second file: pairs must stay within a file."""
    old = "let rate = 1;\nexport const set = (r: number) => { rate = r; };\nexport function fee(o: { n(): number }) {\n  return o.n() * rate;\n}\n"
    t = 'test("fee", () => { set(%d); fee({ n: () => 2 }); });'
    tests = {f"test/{k}.test.ts": suite(t % k, "set, fee") for k in (1, 2, 3)}
    r = check(tmp_path, make_cfg, old, old.replace("o.n() * rate", "rate * o.n()"), tests)["fee"]
    assert r.status == diff.DONE and r.live_compared == 3 and not r.live_noisy, r


def test_recorded_data_calls_are_varied(tmp_path, make_cfg):
    old = "export function label(kind: Kind, opts: Opts) {\n  return opts.long ? kind.name + '!' : kind.name;\n}\n"
    old = "type Opts = { long: boolean, make(): void }; type Kind = { name: string, make(): void };\n" + old
    tests = suite('test("label", () => { label({ name: "a" }, { long: false }); });', "label")
    r = check(tmp_path, make_cfg, old, old.replace("'!'", "'?'"), tests)["label"]
    assert r.status == diff.DIFFERENT and r.differences[0]["source"] == "live-varied", r
    assert "!" in r.differences[0]["before"] and "?" in r.differences[0]["after"]


# ---------------------------------------------------------------- the recording code itself

SHAPES = """#!/usr/bin/env node
export function shapes(a, b = 2, ...rest) {
  let out = [];
  if (a > 1) out.push("if");
  else if (a > 0)
    out.push("elseif");
  else {
    out.push("else");
  }
  switch (a) {
    case 1:
      out.push("one");
      break;
    default:
      out.push("def");
  }
  for (const x of rest)
    out.push(x);
  const pick = a
    ? "yes"
    : "no";
  const both = a &&
    b;
  try {
    if (b === 0) throw new Error("zero");
  } catch (e) {
    out.push(e.message);
  } finally {
    out.push(arguments.length);
  }
  const twice = rest.map((x) => ({ x }));
  return [out, pick, both, twice, this?.tag]
}
"""


def _node(code, args=(), out=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LG_", "NODE_"))}
    p = subprocess.run([node_diff.node(), "--input-type=module", "-e", code, *args], capture_output=True, text=True, timeout=30,
                       env={**env, **({"LG_LIVE_OUT": str(out)} if out else {})})
    assert p.returncode == 0, p.stderr
    return p.stdout


def test_recording_changes_nothing_and_says_which_lines_ran(tmp_path):
    lines = SHAPES.split("\n")
    code = [i for i, s in enumerate(lines, 1) if i > 2 and s.strip() and s.strip() not in ("}", "});")][:-1]
    units, needs = js_live.read_units(SHAPES, "javascript", "shapes", 2, code)
    made = js_live.instrument(SHAPES, "javascript", [("shapes", units, {p: js_live._taken(u.node, None) for p, u in units.items()}, set())])
    assert made and len(made.split("\n;")[0].split("\n")) == len(SHAPES.split("\n")) and set(needs) == set(code)
    (tmp_path / "old.mjs").write_text(SHAPES)
    (tmp_path / "new.mjs").write_text(made.replace(js_live.ROOT_MARK, json.dumps(str(tmp_path))))
    calls = 'console.log(JSON.stringify([m.shapes(2, 0, "r"), m.shapes(1), m.shapes(0), m.shapes.call({ tag: 1 }, 1, 1, "x")]));'
    out = tmp_path / "out.jsonl"
    run = {n: _node(f'const m = await import("{(tmp_path / n).as_uri()}");{calls}', out=out) for n in ("old.mjs", "new.mjs")}
    assert run["old.mjs"] == run["new.mjs"]
    rows = [r for r in map(json.loads, out.read_text().splitlines()) if r["id"] == "shapes|"]
    ran = [{lines[int(k.split("|")[0]) - 1].strip() for k in r["lines"]} for r in rows]
    assert {'if (a > 1) out.push("if");', 'out.push("def");', "out.push(x);", '? "yes"', "b;", "out.push(e.message);"} <= ran[0]
    assert 'out.push("one");' in ran[1] and "out.push(x);" not in ran[1] and "out.push(e.message);" not in ran[1]
    assert {': "no";', 'out.push("else");'} <= ran[2] and "b;" not in ran[2]


def test_forms_that_cannot_be_moved_are_left_alone():
    def top(src):
        return js_live._recordable(js_live._find(src, "javascript", "f", 1))
    assert not top("function f(a) { var a = a || 1; return a; }")
    assert not top("function* f(a) { yield a; }")
    assert top("function f(a) { var b = 1; return () => { var a = 2; return a + b; }; }")


def test_a_name_declared_again_is_not_read_by_a_probe():
    src = "function f(a, o) {\n  return () => {\n    const x = o;\n    const o2 = a;\n    { const o = 1; }\n    return x;\n  };\n}\n"
    units, _ = js_live.read_units(src, "javascript", "f", 1, [3, 4])
    assert js_live.newly_read(units, src, "javascript", [3, 4], "function f() {}\n", "javascript", []) == {"a"}


@pytest.mark.skipif(not REAL, reason="LEGACYGUARD_TEST_JS is not set")
@pytest.mark.parametrize("tool", ["vitest", "jest"])
def test_with_the_real_tools(tmp_path, make_cfg, tool):
    links = Path(REAL) / "node_modules"
    body = 'describe("cart", () => { it("sums", () => { total({ prices: () => [1, 2] }); }); it("empty", () => { total({ prices: () => [] }); }); });\n'
    if tool == "vitest":
        pkg, name, old = '{"type": "module", "devDependencies": {"vitest": "1"}}', "src/m.ts", CART
        tests = {"test/m.test.ts": 'import { describe, it } from "vitest";\nimport { total } from "../src/m";\n' + body}
    else:
        pkg, name = '{"scripts": {"test": "jest"}}', "src/m.js"
        old = "function total(cart) {\n  let sum = 0;\n  for (const p of cart.prices()) sum += p;\n  return sum;\n}\nmodule.exports = { total };\n"
        tests = {"test/m.test.js": 'const { total } = require("../src/m");\n' + body}
    r = check(tmp_path, make_cfg, old, old.replace("sum = 0", "sum = 1"), tests, name, {"package.json": pkg}, links)["total"]
    live = {d["test"].split()[-1]: d["call"] for d in r.differences if d["source"] == "live"}
    assert r.status == diff.DIFFERENT and set(live) == {"sums", "empty"} and f"in {next(iter(tests))} > " in live["sums"], r
    r = check(tmp_path / "same", make_cfg, old, old.replace("sum += p", "sum = sum + p"), tests, name, {"package.json": pkg}, links)["total"]
    assert r.status == diff.DONE and r.live_compared == 2, r


def test_source_text_quoted_in_an_error_of_a_recorded_call_is_not_a_change():
    said = "Cannot assign to read only property 'name' of function '() => { return %s; }'"
    one, two = ({"k": "raise", "type": "TypeError", "v": said % text, "args1": None, "self1": None} for text in ("x + 1", "1 + x"))
    assert js_live._outcome(one) == js_live._outcome(two)
    assert js_live._outcome({**one, "type": "Error"}) != js_live._outcome({**two, "type": "Error"})
