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


def test_private_state_alone_in_recorded_calls_is_no_verdict(tmp_path, make_cfg):
    old = BOX.replace("  items:", "  private items:").replace("  async load", "  count(get: { n(): number }) {\n    this.items.push(\"c\");\n    return get.n();\n  }\n  async load")
    tests = suite('test("box", () => { const b = new Box({ add() {} }, "a"); b.put("b"); b.count({ n: () => 1 }); });', "Box")
    r = check(tmp_path, make_cfg, old, old.replace("this.items.push(x)", "this.items.unshift(x)"), tests)["Box.put"]
    assert r.status == diff.UNTESTED and r.live_calls and "only private state differs after the edit (`items` of `Box`)" in r.reason, r
    r = check(tmp_path / "b", make_cfg, old, old.replace('push("c")', 'push("d")').replace("get.n()", "get.n() + 1"), tests)["Box.count"]
    assert r.status == diff.DIFFERENT and r.differences[0]["source"] == "live", r


def test_this_that_only_one_side_left_unchanged_is_compared_with_what_it_was():
    """The recorder writes nothing for an unchanged side; what it was before the call is needed to tell what changed."""
    from runner import js_shape
    shape = js_shape.read([("class A { private i = 0; n = 0; }", "class A { private i = 0; n = 0; } ", "typescript")])

    def text(**fields):
        return json.dumps({"t": "obj", "cls": "A", "state": {"t": "dict", "v": [[{"t": "v", "v": k}, {"t": "v", "v": v}] for k, v in fields.items()]}})
    rec = {"id": "A.f|", "file": "t", "test": "", "in": "d", "n": 0, "k": "return", "v": '{"t": "undefined"}', "lines": [], "args": '{"t": "list", "v": []}',
           "args1": None, "self1": None, "self": text(i=0, n=0)}
    key = ("t", "", "d", 0)
    for after, private in ((text(i=1, n=0), ["`i` of `A`"]), (text(i=1, n=1), [])):
        got = js_live.compare({key: rec}, {key: rec}, {key: {**rec, "self1": after}}, shape)
        assert list(got["private"]) == private and len(got["differences"]) == (not private)
    bare = {k: v for k, v in rec.items() if k != "self"}
    assert js_live.compare({key: bare}, {key: bare}, {key: {**bare, "self1": text(i=1, n=0)}}, shape)["differences"]


def test_private_state_that_one_side_left_unchanged_in_recorded_calls(tmp_path, make_cfg):
    old = "export class Log {\n  private last = 0;\n  seen = 0;\n  put(x: any) {\n    if (x.tag() > 5) this.last = 1;\n    return 1;\n  }\n}\n"
    tests = suite('test("log", () => { new Log().put({ tag: () => 3 }); });', "Log")
    r = check(tmp_path / "private", make_cfg, old, old.replace("> 5", "> 2"), tests)["Log.put"]
    assert r.status == diff.UNTESTED and "only private state differs after the edit (`last` of `Log`)" in r.reason, r
    r = check(tmp_path / "public", make_cfg, old.replace("this.last", "this.seen"), old.replace("this.last", "this.seen").replace("> 5", "> 2"), tests)["Log.put"]
    assert r.status == diff.DIFFERENT, r


def test_long_arguments_that_one_side_left_unchanged_are_written_too(tmp_path, make_cfg):
    old = "export class In { private k = 0; bump() { this.k++; } }\nexport class Log {\n  put(x: any) {\n    if (x.tag() > 5) x.a.bump();\n    return 1;\n  }\n}\n"
    tests = suite('test("log", () => { new Log().put({ a: new In(), pad: "z".repeat(7000), tag: () => 3 }); });', "Log, In")
    r = check(tmp_path, make_cfg, old, old.replace("> 5", "> 2"), tests)["Log.put"]
    assert r.status == diff.UNTESTED and "`k` of `In`" in r.reason, r


@pytest.mark.parametrize("where", ["this", "arguments"])
def test_what_is_too_long_is_not_written_again_for_every_call(tmp_path, make_cfg, monkeypatch, where):
    old = "export class Doc {\n  text: string;\n  private n = 0;\n  constructor(text: string) { this.text = text; }\n  at(x: any) {\n    if (x.n() > 5) this.n = 1;\n    return 1;\n  }\n}\n"
    big, pad = ('"x".repeat(300000)', '""') if where == "this" else ('""', '"x".repeat(300000)')
    tests = suite(f'test("doc", () => {{ const d = new Doc({big}); for (let i = 0; i < 30; i++) d.at({{ n: () => 0, i, pad: {pad} }}); }});', "Doc")
    sizes, read = [], js_live._records
    monkeypatch.setattr(js_live, "_records", lambda path, *a: (sizes.append(Path(path).stat().st_size), read(path, *a))[1])
    r = check(tmp_path, make_cfg, old, old.replace("this.n = 1", "this.n = 2"), tests)["Doc.at"]
    assert r.live_calls == 30 and len(sizes) == 3 and max(sizes) < 100_000, (sizes, r)


def test_a_pass_of_the_other_inputs_does_not_hide_private_state_in_recorded_calls(tmp_path, make_cfg):
    old = "export class Log {\n  private last: unknown = 0;\n  put(x: any) {\n    this.last = x?.tag ? 1 : 0;\n    return 1;\n  }\n}\n"
    tests = suite('test("log", () => { new Log().put({ tag() {} }); });', "Log")
    r = check(tmp_path, make_cfg, old, old.replace("? 1 : 0", "? 2 : 0"), tests)["Log.put"]
    assert r.status == diff.UNTESTED and "`last` of `Log`" in r.reason and "more showed no difference" in r.reason, r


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


# ---------------------------------------------------------------- the project's compiler and the recording code

def _recorded(source, dialect, names):
    """`source` with recording code around the named functions, every line of them marked as changed."""
    watched = []
    for name in names:
        want = name.rsplit(".", 1)[-1]
        start = next(i for i, s in enumerate(source.split("\n"), 1) if js_live._find(source, dialect, want, i) is not None)
        top = js_live._find(source, dialect, want, start)
        units, _ = js_live.read_units(source, dialect, name, start, list(range(start + 1, top.end_point[0] + 1)))
        watched.append((name, units, {p: js_live._taken(u.node, None) for p, u in units.items()}, set()))
    return js_live.instrument(source, dialect, watched)


ES3 = {"program", "function_declaration", "function_expression", "identifier", "formal_parameters", "statement_block", "if_statement", "unary_expression",
       "parenthesized_expression", "expression_statement", "assignment_expression", "call_expression", "arguments", "return_statement", "variable_declaration",
       "variable_declarator", "try_statement", "catch_clause", "sequence_expression", "number", "string", "string_fragment", "escape_sequence",
       "binary_expression", "member_expression", "property_identifier", "object", "pair", "comment", "empty_statement", "undefined",
       "array", "subscript_expression", "for_statement", "update_expression", "else_clause", "ternary_expression", "true", "false"}


def test_only_a_string_literal_holds_code_that_needs_more_than_es5():
    """The project's compiler gets this text: with TypeScript's ES5 target `[...set]` is an empty list."""
    tail = js_live._tail().replace(js_live.ROOT_MARK, '"/x"')
    root = js_live.T.parse(tail, "javascript").root_node
    kinds, texts = set(), []

    def walk(n):
        kinds.add(n.type)
        if n.type == "string":
            texts.append(js_live.T.text(n))
        for c in n.children:
            if c.is_named:
                walk(c)
    walk(root)
    assert not root.has_error and kinds <= ES3, kinds - ES3
    whole = max(texts, key=len)
    assert whole.isascii() and "\n" not in whole
    outside = tail.replace(whole, "")
    assert len(outside) < 2000 and not any(w in outside for w in ("=>", "...", "`", "?.", "??", "const ", "let ", " of ", "Map", "Set", "Symbol"))
    recorder = json.loads(whole)
    assert "function canon(" in recorder and "[...names, ...symbols]" in recorder and "[...lines]" in recorder and "__LG_" not in recorder


FORMS = """function own(a, b) {
  "use strict";
  const n = arguments.length;
  return [n, this === undefined, { arguments }.arguments[0], (() => arguments.length)()];
}
function loose(a) {
  arguments[0] = 5;
  return [a, typeof this, (function () { return arguments.length; })(1, 2, 3)];
}
function __lg_call$(x) {
  return x + 1;
}
module.exports = { own, loose, __lg_call$ };
"""


def test_strict_mode_arguments_and_names_stay_as_they_were(tmp_path):
    made = _recorded(FORMS, "javascript", ["own", "loose", "__lg_call$"])
    assert '"use strict";; var ' in made.split("\n")[1]  # still the first thing in the body, on its own line
    (tmp_path / "old.cjs").write_text(FORMS)
    (tmp_path / "new.cjs").write_text(made.replace(js_live.ROOT_MARK, json.dumps(str(tmp_path))))
    out, ran = tmp_path / "out.jsonl", {}
    for n in ("old.cjs", "new.cjs"):
        ran[n] = _node(f'import m from "{(tmp_path / n).as_uri()}"; const {{ own, loose, __lg_call$ }} = m;'
                       "console.log(JSON.stringify([own(1, 2, 3), loose(1), __lg_call$(1)]));", out=out)
    assert ran["old.cjs"] == ran["new.cjs"] and json.loads(ran["new.cjs"]) == [[3, True, 1, 3], [5, "object", 3], 2]
    assert {json.loads(x)["id"] for x in out.read_text().splitlines()} >= {"own|", "loose|", "__lg_call$|"}


# Sloppy mode lets a function give the name `arguments` another value. Each is called with ({callee, arguments: [1, 2, 3]}, 5).
BOUND = {
    "destructured": "const { arguments } = node;\n  return arguments.length;",
    "destructured with a default": "const { arguments = [] } = node;\n  return arguments.length;",
    "let read in an arrow": "let arguments = node.arguments;\n  return [1].map(() => arguments.length)[0];",
    "function": "function arguments() { return 1; }\n  return typeof arguments;",
    "assigned, read in an arrow": "arguments = node.arguments;\n  return [1].map(() => arguments.length)[0];",
    "read, then assigned": "const n = arguments.length;\n  arguments = node.arguments;\n  return [n, arguments.length];",
    "assigned in an arrow": "[1].forEach(() => { arguments = node.arguments; });\n  return arguments.length;",
    "assigned by a pattern": "({ arguments } = node);\n  return arguments.length;",
    "counted up": "arguments++;\n  return String(arguments);",
    "var without a value": "var arguments;\n  return arguments.length;",
    "var pattern": "var { callee, arguments } = node, n = arguments.length;\n  return [callee, n];",
    "loop": "let n = arguments.length;\n  for (const { arguments } of [node, node]) n += arguments.length;\n  return n;",
    "loop without a declaration": "for (arguments of [node]) ;\n  return Object.keys(arguments);",
    "catch": "try { throw [1, 2, 3, 4]; } catch (arguments) { node = arguments.length; }\n  return [node, arguments.length];",
    "block": "if (node) { const arguments = [1]; node = arguments; }\n  return [node, arguments.length];",
    "function in a block": "const n = arguments.length;\n  { function arguments() { return 1; } }\n  return [n, typeof arguments];",
    "eval": "const n = arguments.length;\n  eval('var arguments = [1]');\n  return [n, arguments.length, eval('arguments[0]')];",
    "with": "const n = arguments.length;\n  with (node) { return [n, arguments.length]; }",
    "element set": "arguments[0] = 7;\n  return [node, arguments.length];",
    "element set, name assigned": "arguments[0] = 7;\n  arguments = [];\n  return [node, arguments.length];",
    "parameter set": "node = 8;\n  return [arguments[0], arguments.length];",
    "element of a pattern": "[arguments[0]] = [6];\n  return [node, arguments.length];",
    "an arrow's own": "const f = (arguments) => arguments.length, g = () => { const { arguments } = node; return arguments.length; };\n"
                      "  return [f('abcd'), g(), arguments.length];",
    "computed method name": "return Object.keys({ [arguments[1]]() { return 1; } });",
}
CALL_BOUND = 'const node = () => ({ callee: "c", arguments: [1, 2, 3] }); console.log(JSON.stringify(m.f(node(), 5)));'


def _bound_source(form):
    return f"function f(node) {{\n  {BOUND[form]}\n}}\nmodule.exports = {{ f }};\n"


@pytest.mark.parametrize("form", BOUND)
def test_a_function_that_binds_arguments_itself_gives_the_same_result(tmp_path, form):
    source, out, ran = _bound_source(form), tmp_path / "out.jsonl", []
    made = _recorded(source, "javascript", ["f"]).replace(js_live.ROOT_MARK, json.dumps(str(tmp_path)))
    for n, text in (("old.cjs", source), ("new.cjs", made)):
        (tmp_path / n).write_text(text)
        ran.append(_node(f'import m from "{(tmp_path / n).as_uri()}"; {CALL_BOUND}', out=out))
    assert ran[0] == ran[1] and ran[0].strip() not in ("", "undefined")
    (r,) = [r for r in map(json.loads, out.read_text().splitlines()) if r["id"] == "f|"]
    assert len(json.loads(r["args"])["v"]) == 2 and r["k"] == "return"


def test_a_parameter_named_arguments(tmp_path):
    source = "function f(arguments, b) {\n  const n = arguments.length;\n  return [n, [1].map(() => arguments.length)[0], b];\n}\nmodule.exports = { f };\n"
    top = js_live._find(source, "javascript", "f", 1)
    assert js_live._taken(top, None) == ["arguments", "b"]
    (tmp_path / "old.cjs").write_text(source)
    (tmp_path / "new.cjs").write_text(_recorded(source, "javascript", ["f"]).replace(js_live.ROOT_MARK, json.dumps(str(tmp_path))))
    out = tmp_path / "out.jsonl"
    ran = [_node(f'import m from "{(tmp_path / n).as_uri()}"; console.log(JSON.stringify(m.f([1, 2, 3], 5)));', out=out) for n in ("old.cjs", "new.cjs")]
    assert ran[0] == ran[1] and json.loads(ran[1]) == [3, 3, 5]
    args = [json.loads(r["args"])["v"] for r in map(json.loads, out.read_text().splitlines()) if r["id"] == "f|"]
    assert [len(a) for a in args] == [2] and len(args[0][0]["v"]) == 3


def test_strict_code_never_gets_a_variable_named_arguments():
    """`var arguments` does not parse in strict mode; code that shows no sign of either mode and calls eval is sloppy."""
    body = "{ eval('1'); return arguments.length; }"
    for src, var in ((f"function f(a) {body}\n", True), (f"export function f(a) {body}\n", False), (f"'use strict';\nfunction f(a) {body}\n", False),
                     ("function f(a) { 'use strict'; return eval('1') + arguments.length; }\n", False), (f"class A {{\nf(a) {body}\n}}\n", False),
                     (f"#!/usr/bin/env node\n// c\n'other';\n'use strict';\nfunction f(a) {body}\n", False),
                     (f"const x = 1;\n'use strict';\nfunction f(a) {body}\n", True), (f"{{ 'use strict'; }}\nfunction f(a) {body}\n", True),
                     ("function f(a) { const x = 1; 'use strict'; return eval('1') + arguments.length; }\n", True)):
        assert ("var arguments" in _recorded(src, "javascript", ["f"])) == var, src


LAST = """function lastArg(node) {
  const { arguments } = node.expression();
  const last = arguments.length - 1;
  return last;
}
module.exports = { lastArg };
"""
LAST_TEST = """const test = require("node:test");
const { lastArg } = require("../src/m.js");
test("last", () => { for (const v of [["a", "b", "c"], [1, 2]]) lastArg({ expression: () => ({ arguments: v }) }); });
"""


@pytest.mark.parametrize("form", ["const { arguments } = node.expression();", "arguments = node.expression().arguments;",
                                  "var { arguments } = node.expression();", "'no directive'.length; 'use strict'; var { arguments } = node.expression();"])
def test_a_change_behind_a_value_named_arguments_is_seen(tmp_path, make_cfg, form):
    old = LAST.replace("const { arguments } = node.expression();", form)

    def run(name, new):
        return check(tmp_path / name, make_cfg, old, new, {"test/m.test.js": LAST_TEST}, name="src/m.js", extra={"package.json": "{}"})["lastArg"]
    r = run("differs", old.replace("length - 1", "length > 1 ? 7 : 0"))
    assert r.status == diff.DIFFERENT and ("returns 2", "returns 7") in {(d["before"], d["after"]) for d in r.differences}, r
    r = run("same", old.replace("length - 1", "length + -1"))
    assert r.status == diff.DONE and r.live_compared == 2, r


def test_a_string_after_other_code_does_not_make_a_file_strict(tmp_path, make_cfg):
    old = "const x = 1;\n'use strict';\n" + LAST.replace("const {", "var {")
    r = check(tmp_path, make_cfg, old, old.replace("length - 1", "length > 1 ? 7 : 0"), {"test/m.test.js": LAST_TEST}, name="src/m.js",
              extra={"package.json": "{}"})["lastArg"]
    assert r.status == diff.DIFFERENT, r


@pytest.mark.parametrize("form, first", [("arguments = node.expression().arguments;", "returns 2"), ("var { arguments } = node.expression();", "returns 0")])
def test_a_default_value_that_reads_a_changed_arguments_later(tmp_path, make_cfg, form, first):
    """An assignment reaches the function's own `arguments`, which the default value reads; a `var` is another variable."""
    old = LAST.replace("const { arguments } = node.expression();", form).replace("(node)", "(node, get = () => arguments.length)") \
        .replace("arguments.length - 1", "get() - 1")
    r = check(tmp_path, make_cfg, old, old.replace("get() - 1", "get() + 6"), {"test/m.test.js": LAST_TEST}, name="src/m.js",
              extra={"package.json": "{}"})["lastArg"]
    assert r.status == diff.DIFFERENT and first in {d["before"] for d in r.differences}, r


@pytest.mark.parametrize("default, body, last", [
    ("set = (v) => { arguments = v; }", "set(node.expression().arguments);", "arguments.length"),
    ("set = (v) => eval('arguments = v')", "set(node.expression().arguments);", "arguments.length"),
    ("get = () => arguments.length", "eval('1'); arguments = node.expression().arguments;", "get()"),
    ("get = () => arguments.length", "eval('arguments = node.expression().arguments');", "get()"),
    ("get = () => ({ arguments })", "arguments = node.expression().arguments;", "get().arguments.length"),
    ("set = (o) => { ({ arguments } = o); }", "set(node.expression());", "arguments.length"),
    ("get = () => arguments.length", "[1].forEach(() => { for (var arguments of [[1]]) ; }); arguments = node.expression().arguments;", "get()")])
def test_a_default_value_and_the_body_share_the_functions_arguments(tmp_path, make_cfg, default, body, last):
    old = LAST.replace("const { arguments } = node.expression();", body).replace("(node)", f"(node, {default})") \
        .replace("arguments.length - 1", f"{last} - 1")
    r = check(tmp_path, make_cfg, old, old.replace(f"{last} - 1", f"{last} > 1 ? 7 : 0"), {"test/m.test.js": LAST_TEST}, name="src/m.js",
              extra={"package.json": "{}"})["lastArg"]
    assert r.status == diff.DIFFERENT and ("returns 2", "returns 7") in {(d["before"], d["after"]) for d in r.differences}, r


def test_without_eval_the_code_runs_as_before_and_says_why_nothing_was_recorded(tmp_path):
    (tmp_path / "m.mjs").write_text(_recorded(SHAPES, "javascript", ["shapes"]).replace(js_live.ROOT_MARK, json.dumps(str(tmp_path))))
    (tmp_path / "old.mjs").write_text(SHAPES)
    out, ran = tmp_path / "out.jsonl", []
    for n in ("old.mjs", "m.mjs"):
        p = subprocess.run([node_diff.node(), "--disallow-code-generation-from-strings", "--input-type=module", "-e",
                            f'const m = await import("{(tmp_path / n).as_uri()}"); console.log(JSON.stringify([m.shapes(2, 0, "r"), m.shapes(1)]));'],
                           capture_output=True, text=True, timeout=30, env={**os.environ, "LG_LIVE_OUT": str(out)})
        assert p.returncode == 0, p.stderr
        ran.append(p.stdout)
    assert ran[0] == ran[1]
    got = js_live._records(str(out), [], str(tmp_path))
    assert list(got) == [js_live.BLOCKED] and "Code generation from strings disallowed" in got[js_live.BLOCKED][js_live.BLOCKED]


NO_EVAL = 'globalThis.eval = () => { throw new EvalError("eval is not allowed here"); };\n'


def test_a_place_without_eval_is_untested_with_that_reason(tmp_path, make_cfg):
    new = CART.replace("sum += p", "sum = sum + p")
    blocked = CART_TEST.replace('test("sums"', NO_EVAL + 'test("sums"')
    r = check(tmp_path, make_cfg, CART, new, blocked)["total"]
    assert r.status == diff.UNTESTED and "needs eval" in r.reason and "eval is not allowed here" in r.reason, r
    assert "needs eval" in diff.format_note([r])
    # Another test file records its calls: some are missing all the same, so no pass; a difference still counts.
    two = {"test/a.test.ts": blocked, "test/m.test.ts": CART_TEST}
    r = check(tmp_path / "two", make_cfg, CART, new, two)["total"]
    assert r.status == diff.UNTESTED and r.live_calls and "needs eval" in r.reason, r
    r = check(tmp_path / "differs", make_cfg, CART, CART.replace("sum = 0", "sum = 1"), two)["total"]
    assert r.status == diff.DIFFERENT and r.differences[0]["source"] == "live", r


COMPILER = Path(REAL or "/nonexistent") / "node_modules" / "typescript"
TS_JEST = Path(REAL or "/nonexistent") / "node_modules" / "ts-jest"

KINDS = """export function keep(box: any, more?: any) {
  const out = box.pick();
  return out;
}
export async function later(a: any, b?: any, ...rest: any[]) {
  const n = await a.n();
  return [n + (b || 2), rest];
}
export class Shelf {
  items: any;
  constructor(items: any) {
    this.items = items;
  }
  count(...names: any[]) {
    const n = arguments.length;
    return [n, names, this.items];
  }
  async each(f: any) {
    const all = [];
    for (const x of [1, 2]) {
      all.push(await f(x, this.items));
    }
    return all;
  }
}
export function maker(limit: any) {
  return {
    check: (v: any) => {
      return v < limit.max && limit;
    },
  };
}
"""
KINDS_CALLS = """
const { keep, later, Shelf, maker } = require(process.argv[1]);
const box = (v) => ({ v, pick() { return this.v; } });
(async () => {
  for (const v of [new Map([["a", 1], ["b", new Set([2])]]), new Set([3, "x"]), new Uint8Array([1, 2]), new BigInt64Array([5n, 6n]), 12345678901234567890n,
    { deep: [new Map([[{ k: 1 }, 1n]])] }]) keep(box(v), v);
  await later({ n: async () => 1 });
  await later({ n: async () => 1, tag: "t" }, 3, "x", new Map([[1, 2]]));
  const s = new Shelf(new Map([["k", 1n]]));
  s.count("a", "b");
  await s.each(async (x, items) => [x, items]);
  const { check } = maker({ max: 3, seen: new Set([1]) });
  check(2); check(4);
})();
"""


@pytest.mark.skipif(not COMPILER.is_dir(), reason="no typescript package in LEGACYGUARD_TEST_JS")
def test_records_are_the_same_whatever_target_the_compiler_has(tmp_path):
    """Map, Set, typed arrays and bigint, lines, `this`, `arguments` and async functions, compiled for ES5 and for ES2020."""
    made = _recorded(KINDS, "typescript", ["keep", "later", "Shelf.count", "Shelf.each", "maker"])
    (tmp_path / "m.ts").write_text(made.replace(js_live.ROOT_MARK, json.dumps(str(tmp_path))))
    rows = {}
    for target in ("ES5", "ES2020"):
        _node(f"""import ts from "{(COMPILER / 'lib/typescript.js').as_uri()}"; import fs from "node:fs";
              const compilerOptions = {{ target: ts.ScriptTarget.{target}, module: ts.ModuleKind.CommonJS }};
              fs.mkdirSync("{tmp_path}/{target}");
              fs.writeFileSync("{tmp_path}/{target}/m.js", ts.transpileModule(fs.readFileSync("{tmp_path}/m.ts", "utf8"), {{ compilerOptions }}).outputText);""")
        assert ("=>" in (tmp_path / target / "m.js").read_text().split("var __lg_live$")[0]) == (target == "ES2020")
        out = tmp_path / f"{target}.jsonl"
        p = subprocess.run([node_diff.node(), "-e", KINDS_CALLS, str(tmp_path / target / "m.js")], capture_output=True, text=True, timeout=30,
                           env={**os.environ, "LG_LIVE_OUT": str(out)})
        assert p.returncode == 0, p.stderr
        rows[target] = [{**json.loads(x), "file": ""} for x in out.read_text().splitlines()]  # `file` names the compiled file here
    assert rows["ES5"] == rows["ES2020"]
    kept = [json.loads(r["v"]) for r in rows["ES5"] if r["id"] == "keep|"]
    one = {"t": "v", "v": 1}
    assert kept[0] == {"t": "map", "v": [[{"t": "v", "v": "a"}, one], [{"t": "v", "v": "b"}, {"t": "set", "v": [{"t": "v", "v": 2}]}]]}
    assert len(kept[1]["v"]) == 2 and kept[2]["v"] == [1, 2] and kept[3] == {"t": "typed", "cls": "BigInt64Array", "v": ["5", "6"]}
    assert kept[4] == {"t": "bigint", "v": "12345678901234567890"} and '"bigint"' in json.dumps(kept[5]), kept
    assert all(r["lines"] for r in rows["ES5"] if not r["id"].startswith("maker|") or "check" in r["id"])
    later = [json.loads(r["args"])["v"] for r in rows["ES5"] if r["id"] == "later|"]
    assert [len(a) for a in later] == [1, 4] and later[1][2] == {"t": "v", "v": "x"} and later[1][3]["v"], later


@pytest.mark.skipif(not COMPILER.is_dir(), reason="no typescript package in LEGACYGUARD_TEST_JS")
def test_functions_that_bind_arguments_compiled_for_es5(tmp_path):
    """Left out: forms where the ES5 output of the project's own code already means something else (a nested arrow function
    that reads `arguments`)."""
    forms = [f for f in BOUND if "arrow" not in f]
    for i, form in enumerate(forms):
        source = _bound_source(form)
        (tmp_path / f"old{i}.js").write_text(source)
        (tmp_path / f"new{i}.js").write_text(_recorded(source, "javascript", ["f"]).replace(js_live.ROOT_MARK, json.dumps(str(tmp_path))))
    got = json.loads(_node(f"""import ts from "{(COMPILER / 'lib/typescript.js').as_uri()}"; import fs from "node:fs"; import {{ createRequire }} from "node:module";
        const require = createRequire("{tmp_path}/x.js"), out = [];
        const compilerOptions = {{ target: ts.ScriptTarget.ES5, module: ts.ModuleKind.CommonJS, allowJs: true, alwaysStrict: false, strict: false }};
        for (let i = 0; i < {len(forms)}; i++) out.push(["old", "new"].map((k) => {{
          const text = ts.transpileModule(fs.readFileSync(`{tmp_path}/${{k}}${{i}}.js`, "utf8"), {{ compilerOptions, fileName: "m.js" }}).outputText;
          fs.writeFileSync(`{tmp_path}/${{k}}${{i}}.cjs`, text);
          try {{ return JSON.stringify(require(`./${{k}}${{i}}.cjs`).f({{ callee: "c", arguments: [1, 2, 3] }}, 5)); }} catch (e) {{ return String(e); }}
        }}));
        console.log(JSON.stringify(out));"""))
    assert {f: g for f, g in zip(forms, got) if g[0] != g[1]} == {}


STOCK = """export interface Stock { all(): Map<string, number> }
export function pick(stock: Stock, min: number) {
  const out = new Map<string, number>();
  stock.all().forEach((n, k) => {
    if (n >= min) out.set(k, n);
  });
  return out;
}
"""
STOCK_TEST = """import { pick } from "../src/m";
describe("stock", () => {
  it("picks", () => { expect(pick({ all: () => new Map([["a", 1], ["b", 2], ["c", 3]]) }, 2).size).toBe(2); });
  it("none", () => { pick({ all: () => new Map() }, 1); });
});
"""


@pytest.mark.skipif(not TS_JEST.is_dir(), reason="no ts-jest package in LEGACYGUARD_TEST_JS")
@pytest.mark.parametrize("target", ["es5", "es2020"])
def test_ts_jest_with_an_old_target_is_judged_as_with_a_new_one(tmp_path, make_cfg, target):
    extra = {"package.json": '{"scripts": {"test": "jest"}, "jest": {"preset": "ts-jest", "testEnvironment": "node"}}',
             "tsconfig.json": json.dumps({"compilerOptions": {"target": target, "module": "commonjs", "lib": ["es2020"], "strict": True, "types": ["jest"],
                                                               "esModuleInterop": True}})}

    def run(name, new):
        return check(tmp_path / name, make_cfg, STOCK, new, STOCK_TEST, extra=extra, links=Path(REAL) / "node_modules")["pick"]
    r = run("same", STOCK.replace("n >= min", "min <= n"))
    assert r.status == diff.DONE and r.live_compared >= 2 and r.statements_reached == r.statements_total > 0, r
    r = run("differs", STOCK.replace("n >= min", "n > min"))
    shown = [(d["before"], d["after"]) for d in r.differences if d["source"] == "live"]
    assert r.status == diff.DIFFERENT and len(shown) == 1 and all('"c"' in x for x in shown[0]) and '"b"' in shown[0][0] and '"b"' not in shown[0][1], r
    r = run("never", STOCK.replace("out.set(k, n);", "out.set(k, n);\n    if (n > 99) {\n      out.clear();\n    }"))
    assert r.status == diff.UNTESTED and "new line 7 never ran" in r.reason, r
