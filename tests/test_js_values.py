"""What the TypeScript check tells apart in a result (runners/node/lgcanon.mjs): each pair here once passed as "no difference", or must not alarm."""
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_typescript")

from conftest import write_tree  # noqa: E402
from guardlib import engine, ledger  # noqa: E402
from runner import diff, js_live, js_shape, node_diff  # noqa: E402

pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")
REAL = os.environ.get("LEGACYGUARD_TEST_JS")
LGCANON = Path(node_diff.RUNNER).with_name("lgcanon.mjs")
# What the cases below build their values with.
MAKE = """import { runInNewContext } from "node:vm";
import { readFileSync } from "node:fs";
const far = (s: string): any => runInNewContext(s);  // a value of another realm
const many = (at: number, v: any, n = 300) => Array.from({ length: n }, (_, i) => i === at ? v : 0);
const keyed = (at: number, v: any, n = 300) => many(at, v, n).map((x, i): [any, any] => ["k" + i, x]);
const put = (o: any, p: any) => Object.assign(o, p);
const gone = () => { const b = new ArrayBuffer(8); structuredClone(b, { transfer: [b] }); return b; };
const bad = (o: any) => Object.defineProperty(o, "k", { enumerable: true, get() { throw new Error("no"); } });
const graph = (n: number) => { const all: any[] = Array.from({ length: n }, (_, i) => ({ i })); for (const x of all) for (const y of all) x["r" + y.i] = y; return all[0]; };
const core = (p: any) => { try { readFileSync("/none"); } catch (e) { return put(e, p); } };
class Low extends Error {}
class Rows extends Array {}
class Table extends Map {}
// Collections that keep their data themselves, and values behind a Proxy that hands methods the value itself.
class Cache extends Map {
  #in = new Map();
  constructor(...all: any[]) { super(); for (const [k, v] of all) this.#in.set(k, v); }
  get size() { return this.#in?.size ?? 0; }
  entries() { return this.#in.entries(); }
}
class Bag extends Set {
  #in = new Set();
  constructor(...all: any[]) { super(); for (const v of all) this.#in.add(v); }
  get size() { return this.#in?.size ?? 0; }
  values() { return this.#in.values(); }
  [Symbol.iterator]() { return this.#in.values(); }
}
class Site extends URL { get [Symbol.toStringTag]() { return "Site"; } }
const behind = (o: any) => new Proxy(o, { get(t, k) { const v = Reflect.get(t, k, t); return typeof v === "function" ? v.bind(t) : v; } });
const paths = (n = 300) => Array.from({ length: n }, (_, i) => import.meta.dirname + "/f" + i);
"""


def check(tmp_path, old, new, how="return"):
    text = MAKE + "export function f(n: number): any {\n  %s %s;\n}\n"
    if how == "throw":   # one input returns, so that a pass is possible
        text = MAKE + "export function f(n: number): any {\n  if (n > 1) %s %s;\n}\n"
    line = MAKE.count("\n") + 2
    roots = [write_tree(tmp_path / side, {"package.json": '{"type": "module"}', "m.ts": text % (how, value)}) for side, value in (("old", old), ("new", new))]
    return node_diff.check(*map(str, roots), "m.ts", "f", [{"id": i, "args": [i]} for i in range(3)], [line], [line])


LONG = "Array.from({ length: 300 }, (_, i) => i === %d ? 1 : 0)"
APART = {
    "true and 1": ("1", "true"), "false and 0": ("0", "false"), "inside a list": ("[1, 0]", "[true, 0]"), "as a value of a set": ("new Set([1])", "new Set([true])"),
    "a map and an object": ("new Map([['a', n]])", "({ a: n })"), "keys of a map": ("new Map([[1, n]])", "new Map([[true, n]])"),
    "a field of an error": ("Object.assign(new Error('x'), { status: 400 })", "Object.assign(new Error('x'), { status: 500 })"),
    "an error with and without a field": ("new Error('x')", "Object.assign(new Error('x'), { status: 500 })"),
    "the cause of an error": ("new Error('x', { cause: 1 })", "new Error('x', { cause: 2 })"),
    "the bytes of a buffer": ("new Uint8Array([1]).buffer", "new Uint8Array([2]).buffer"),
    "a data view": ("new DataView(new Uint8Array([1]).buffer)", "new DataView(new Uint8Array([2]).buffer)"),
    "the index of a match": ("/b/.exec('ab')", "/b/.exec('b')"), "a field of a list": ("Object.assign([1], { index: 1 })", "Object.assign([1], { index: 2 })"),
    "an item far down a list": (LONG % 250, LONG % 251), "the length of a long list": ("Array(300).fill(0)", "Array(301).fill(0)"),
    "a byte far down": ("new Uint8Array(300)", "new Uint8Array(300).fill(1, 299)"),
    "a boxed number": ("new Number(1)", "new Number(2)"), "floats in a typed array": ("new Float32Array([0.5])", "new Float32Array([0.25])"),
    "minus zero in a typed array": ("new Float64Array([-0])", "new Float64Array([0])"),
    "a key far down an object": ("Object.fromEntries(keyed(250, 1))", "Object.fromEntries(keyed(250, 2))"),
    "300 and 301 keys": ("Object.fromEntries(keyed(0, 0))", "Object.fromEntries(keyed(0, 0, 301))"),
    "a value far down a map": ("new Map(keyed(250, 1))", "new Map(keyed(250, 2))"),
    "far down a map, two values swapped": ("new Map(keyed(250, 1))", "new Map(keyed(251, 1))"),
    "a member far down a set": ("new Set(many(0, 0).map((_, i) => i))", "new Set(many(0, 0).map((_, i) => i === 250 ? -1 : i))"),
    "a map of another realm": ("far('new Map([[1, 1]])')", "far('new Map([[1, 2]])')"), "a set of another realm": ("far('new Set([1])')", "far('new Set([2])')"),
    "a date of another realm": ("far('new Date(1)')", "far('new Date(2)')"), "a pattern of another realm": ("far('/a/')", "far('/b/')"),
    "a buffer of another realm": ("far('new Uint8Array([1]).buffer')", "far('new Uint8Array([2]).buffer')"),
    "an error of another realm": ("far('Object.assign(new Error(1), { c: 1 })')", "far('Object.assign(new Error(1), { c: 2 })')"),
    "an error and one of a class of its own": ("new Error('x')", "new Low('x')"),
    "beside a getter that throws": ("bad({ a: 1 })", "bad({ a: 2 })"),
    "a field of a map": ("put(new Map(), { x: 1 })", "put(new Map(), { x: 2 })"), "a field of a set": ("put(new Set(), { x: 1 })", "put(new Set(), { x: 2 })"),
    "a field of a date": ("put(new Date(1), { x: 1 })", "put(new Date(1), { x: 2 })"),
    "a field of a typed array": ("put(new Uint8Array(1), { x: 1 })", "put(new Uint8Array(1), { x: 2 })"),
    "a list and one of a class of its own": ("[1]", "Rows.from([1])"), "a map and one of a class of its own": ("new Map()", "new Table()"),
    "a map that keeps its data itself": ("new Cache([1, 1])", "new Cache([1, 2])"), "a set that keeps its data itself": ("new Bag(1)", "new Bag(2)"),
    "far down such a map": ("new Cache(...keyed(250, 1))", "new Cache(...keyed(250, 2))"),
    "a map behind a proxy": ("behind(new Map([[1, 1]]))", "behind(new Map([[1, 2]]))"), "a set behind a proxy": ("behind(new Set([1]))", "behind(new Set([2]))"),
    "a date behind a proxy": ("behind(new Date(1))", "behind(new Date(2))"), "a map behind a proxy in an object": ("({ m: behind(new Map([[1, 1]])) })", "({ m: behind(new Map([[1, 2]])) })"),
    "a pattern behind a proxy": ("behind(/a/)", "behind(/b/)"), "a list behind a proxy": ("behind([1])", "behind([2])"), "bytes behind a proxy": ("behind(new Uint8Array([1]))", "behind(new Uint8Array([2]))"),
    "a text object behind a proxy": ("behind(new String('a'))", "behind(new String('b'))"), "an address behind a proxy": ("behind(new URL('http://a/'))", "behind(new URL('http://b/'))"),
    "an address with a tag of its own": ("new Site('http://a/')", "new Site('http://b/')"), "an error behind a proxy": ("behind(new Error('a'))", "behind(new Error('b'))"),
    "a detached buffer and an empty one": ("gone()", "new ArrayBuffer(0)"),
    "beside an item that cannot be read": ("Object.defineProperty([1, 2], 0, { get() { throw 1; } })", "Object.defineProperty([1, 3], 0, { get() { throw 1; } })"),
    "the name of an error, an object": ("put(new Error('x'), { name: { a: 1 } })", "put(new Error('x'), { name: { a: 2 } })"),
    "the message of an error, an object": ("put(new Error('x'), { message: { a: 1 } })", "put(new Error('x'), { message: { a: 2 } })"),
}
ALIKE = {"the order of keys": ("({ a: 1, b: 2 })", "({ b: 2, a: 1 })"), "a frozen object": ("({ a: 1 })", "Object.freeze({ a: 1 })"),
         "a long list": ("Array(300).fill(0)", "Array.from({ length: 300 }, () => 0)"), "the same boolean": ("true", "!false"),
         "paths in a long list": ("paths()",) * 2, "paths in a long set": ("new Set(paths())",) * 2, "paths in a long map": ("new Map(paths().map((p) => [p, p]))",) * 2,
         "paths in a long object": ("Object.fromEntries(paths().map((p) => [p, p]))",) * 2,
         "paths between other keys": ("Object.fromEntries([...paths(3), '/0', '/zzz'].map((p) => [p, 1]))",) * 2,
         "the working folder in a long list": ("many(250, process.cwd())",) * 2,
         "the order far down a set": ("new Set(many(0, 0).map((_, i) => i))", "new Set(many(0, 0).map((_, i) => i < 298 ? i : 597 - i))"),
         "the order far down a map": ("new Map(many(0, 0).map((_, i) => [i, i]))", "new Map(many(0, 0).map((_, i) => i < 298 ? [i, i] : [597 - i, 597 - i]))"),
         "a detached buffer": ("gone()",) * 2, "a plain object of another realm": ("({ a: 1 })", "far('({ a: 1 })')")}
THROWN = {"a field of an error": APART["a field of an error"], "an error with and without a field": APART["an error with and without a field"],
          "the cause of an error": APART["the cause of an error"], "an error of another realm": APART["an error of another realm"],
          "beside a getter that throws": ("bad(put(new Error('x'), { status: 1 }))", "bad(put(new Error('x'), { status: 2 }))"),
          "beside a large graph": ("put(new Error('x'), { a: graph(9), status: 1 })", "put(new Error('x'), { a: graph(9), status: 2 })"),
          "the name of an error, an object": APART["the name of an error, an object"], "the message of an error, an object": APART["the message of an error, an object"],
          "a plain object": ("({ code: 1 })", "({ code: 2 })"), "a list": ("[1]", "['1']"), "an error of a class of its own": ("new Error('x')", "new Low('x')"),
          "deep in an error": ("put(new Error('x'), { a: { b: { c: { d: { e: { f: 1 } } } } } })", "put(new Error('x'), { a: { b: { c: { d: { e: { f: 2 } } } } } })"),
          "far down a message": ("new Error('x'.repeat(600) + 1)", "new Error('x'.repeat(600) + 2)")}


@pytest.mark.parametrize("case", APART)
def test_values_a_caller_can_tell_apart_differ(tmp_path, case):
    r = check(tmp_path, *APART[case])
    assert r.status == "different", r.reason


@pytest.mark.parametrize("case", THROWN)
def test_what_is_thrown_counts(tmp_path, case):
    r = check(tmp_path, *THROWN[case], how="throw")
    assert r.status == "different", r.reason
    before, after = node_diff.pair_text(r.counterexample["old"], r.counterexample["new"])
    assert before != after, before


@pytest.mark.parametrize("case", ALIKE)
def test_values_that_are_alike_pass(tmp_path, case):
    assert check(tmp_path, *ALIKE[case]).status == "verified"


def test_a_function_that_only_threw_is_not_verified(tmp_path):
    texts = ["export function f(o: any) {\n  return o.load(%s);\n}\n" % x for x in ("1 + 2", "2 + 1")]
    roots = [write_tree(tmp_path / side, {"package.json": '{"type": "module"}', "m.ts": t}) for side, t in zip("on", texts)]
    r = node_diff.check(*map(str, roots), "m.ts", "f", [{"id": 0, "args": [1]}, {"id": 1, "args": [{}]}], [2], [2])
    assert r.status == "untested" and "ended in the same error" in r.reason, r.reason
    r = node_diff.check(*map(str, roots), "m.ts", "f", [{"id": 0, "args": [1]}, {"id": 1, "args": [None]}], [2], [2])
    assert r.status == "untested"


def test_values_are_shown_as_a_reader_knows_them():
    v = lambda x: {"t": "v", "v": x}  # noqa: E731
    assert node_diff.js_display({"t": "bool", "v": False}) == "false"
    assert node_diff.js_display({"t": "map", "v": [[v("a"), {"t": "bool", "v": True}]]}) == 'Map{"a" => true}'
    assert node_diff.js_display({"t": "list", "v": [v(1), {"t": "rest", "v": "5 more (ab)"}], "own": {"t": "dict", "v": [[v("index"), v(2)]]}}) == '[1, ... 5 more (ab)] with {"index": 2}'
    assert json.dumps("x") in node_diff.js_display({"t": "error", "cls": "E", "v": "x", "state": {"t": "dict", "v": [[v("code"), v(7)]]}})


def unlike(tmp_path, body, new=None, args=({},)):
    """The old code with `1` for %s against the new one with `2`; the input that returns early makes a pass possible."""
    roots = [write_tree(tmp_path / side, {"package.json": '{"type": "module"}', "m.ts": MAKE + "export function f(o: any): any {\n%s\n}\n" % body.replace("%s", x)})
             for side, x in (("old", "1"), ("new", new or "2"))]
    return node_diff.check(*map(str, roots), "m.ts", "f", [{"id": i, "args": [a]} for i, a in enumerate(args)], [], [])


def test_what_cannot_be_read_does_not_end_the_run(tmp_path):
    for i, body in enumerate(("o.e = bad(new Error('q')); return %s;", "o.e = bad({}); return %s;", "o.b = gone(); return %s;")):
        r = unlike(tmp_path / str(i), body, args=[{}, {}, {}])
        assert (r.status, len(r.differences)) == ("different", 3), r.reason
    r = unlike(tmp_path / "gone", body, "1", [{}, {}, {}])
    assert (r.status, r.compared) == ("verified", 3), r.reason  # detached: nothing is left unread


@pytest.mark.parametrize("body", ["return bad({ a: 1 });", "return [bad({})];", "o.e = bad({}); return 1;", "return new Proxy(new Map(), {});", "throw bad(new Error('x'));",
                                  "return Object.defineProperty(new Error('x'), 'name', { get() { throw 1; } });"])
def test_what_neither_side_could_read_is_no_sameness(tmp_path, body):
    r = unlike(tmp_path, "if (o.quiet) return 1;\n  " + body, args=[{}, {}, {"quiet": True}])
    assert r.compared == 1 and [o["k"] for o in r.outcomes["new"]] != ["setup_failed"] * 3, r.reason
    r = unlike(tmp_path / "all", body)
    assert r.status == "untested" and "could not be read in full" in r.reason, r.reason


@pytest.mark.parametrize("body", ["const c: any = { a: 1 }; c.me = c; throw c;", "throw Object.create(null);"])
def test_a_thrown_object_without_a_text_of_its_own_is_read(tmp_path, body):
    r = unlike(tmp_path, "if (o.quiet) return 1;\n  " + body, args=[{}, {"quiet": True}])
    assert (r.status, r.compared) == ("verified", 2) and r.outcomes["new"][0]["v"] == "[object Object]", r.reason


def test_an_error_that_points_at_a_large_graph_is_read_up_to_a_limit(tmp_path):
    r = unlike(tmp_path, "if (o.quiet) return 1;\n  throw put(new Error('x'), { node: graph(9), status: 1 });", args=[{}, {"quiet": True}])
    out = r.outcomes["new"][0]
    assert len(json.dumps(out)) < 200_000 and out["ms"] < 1500 and "too large to read" in json.dumps(out["own"]) and out["cut"]
    assert r.compared == 1  # what was not read is no evidence that nothing changed
    r = unlike(tmp_path / "one", "throw put(new Error('x'), { node: graph(9) });")
    assert r.status == "untested" and "could not be read in full" in r.reason, r.reason


def test_minus_zero_and_many_numbers_in_the_checksum():
    code = """import { canon } from %s;
const at = (v, n = 300) => { const a = Array(n).fill(0); a[n - 1] = v; return JSON.stringify(canon(a)); };
const long = JSON.stringify(canon(Array(300000).fill(1.5))), words = canon(Array(5000).fill("x".repeat(100))).v[200].v;
console.log(JSON.stringify([at(0) !== at(-0), at(1) !== at("1"), at(null) !== at(undefined), at(1n) !== at(1), at(NaN) === at(0 / 0), at(true) !== at("true"),
  at(1, 99999) !== at(2, 99999), / of them not read/.test(long), long.length < 5000, words]));""" % json.dumps(LGCANON.as_uri())
    got = json.loads(subprocess.run([node_diff.node(), "--input-type=module", "-e", code], capture_output=True, text=True, check=True).stdout)
    assert got[:9] == [True] * 9 and "of them not read" in got[9], got


@pytest.mark.parametrize("body", ["o.push(Object.assign([1], { index: %s })); return 1;", "return { a: { b: { c: { d: { e: Object.assign([1], { index: %s }) } } } } };",
                                  "o.push(put(new Map(), { a: { b: { c: { d: { e: { g: %s } } } } } })); return 1;", "return new Set([{ a: { b: { c: { d: { e: %s } } } } }]);",
                                  "return put(new Error('x'), { a: { b: { c: { d: { e: { f: %s } } } } } });"])
def test_both_sides_of_a_difference_never_read_the_same(tmp_path, body):
    r = unlike(tmp_path, body, args=[[]])
    before, after = node_diff.pair_text(r.counterexample["old"], r.counterexample["new"])
    assert r.status == "different" and before != after and "1" in before.split("then")[-1] and "2" in after.split("then")[-1], (before, after)


def test_the_private_fields_of_an_error_class_without_a_name_of_its_own(tmp_path):
    for how in ("return", "throw"):
        for named in ("", " this.name = 'H';"):
            texts = [("export class H extends Error { private _n = %s; constructor(m: string) { super(m);" + named + " } }\n"
                      "export function f(n: number): any { if (n) " + how + " new H('x'); return 0; }\n") % x for x in "12"]
            roots = [write_tree(tmp_path / f"{how}{len(named)}{side}", {"package.json": '{"type": "module"}', "m.ts": t}) for side, t in zip("on", texts)]
            r = node_diff.check(*map(str, roots), "m.ts", "f", [{"id": i, "args": [i]} for i in (0, 1)], [], [], shape=js_shape.read([(*texts, "typescript")], "f"))
            assert (r.status, r.private) == ("untested", ["`_n` of `H`"]), (how, named, r.reason)


def test_a_returned_iterator_says_nothing(tmp_path):
    for i, (a, b) in enumerate((("[1].values()", "[2].values()"), ("(function* () { yield 1; })()", "(function* () { yield 2; })()"))):
        r = check(tmp_path / str(i), a, b)
        assert (r.status, r.reason) == ("untested", node_diff.OPAQUE_REASON)
    r = check(tmp_path / "own", "({ next: () => 1 })", "({ next: () => 2 })")
    assert (r.status, r.reason) == ("untested", node_diff.OPAQUE_REASON)


def test_an_instance_with_a_method_called_next_is_read(tmp_path):
    text = "export class Tok {\n  at = 0;\n  next() { return this.at++; }\n  constructor(n: any) {\n    this.at = %s;\n  }\n}\n"
    for new, status in (("1 + n", "verified"), ("n + 2", "different")):
        roots = [write_tree(tmp_path / new[0] / side, {"package.json": '{"type": "module"}', "m.ts": text % x}) for side, x in (("old", "n + 1"), ("new", new))]
        r = node_diff.check(*map(str, roots), "m.ts", "Tok.constructor", [{"id": i, "args": [i]} for i in (1, 2)], [5], [5])
        assert r.status == status, r.reason


def test_a_stack_copied_into_a_field(tmp_path):
    text = "export function f(n: any): any {\n  if (n === 1) return 0;\n  const e: any = new Error('x'); e.orig = %s; e.s = %s; throw e;\n}\n"

    def run(name, old, new, above=""):
        roots = [write_tree(tmp_path / name / side, {"package.json": '{"type": "module"}', "m.ts": t}) for side, t in (("old", text % old), ("new", above + text % new))]
        return node_diff.check(*map(str, roots), "m.ts", "f", [{"id": i, "args": [i]} for i in (1, 2)], [3], [3 + len(above.splitlines())])
    a, b = ("e.stack", "n + 1"), ("e.stack", "1 + n")
    assert run("moved", a, a, "// one more line\n").status == "verified"
    r = run("column", a, b)
    assert r.status == "verified", r.reason
    assert run("list", ("Array(300).fill(e.stack)", "n + 1"), ("Array(300).fill(e.stack)", "n + 1"), "//\n").status == "verified"
    assert run("text", a, ("'More: ' + e.stack", "n + 1")).status == "different"
    assert run("after", ("e.stack + '\\nmore'", "1"), ("e.stack + '\\nless'", "1")).status == "different"


def test_a_pass_names_the_items_that_were_not_compared(tmp_path):
    r = check(tmp_path, "Array(300000).fill(1.5)", "Array(300000).fill(3 / 2)")
    assert r.status == "verified" and r.reason.endswith(node_diff.PARTIAL_NOTE) and "every changed line ran" in r.reason, r.reason
    assert node_diff.PARTIAL_NOTE not in check(tmp_path / "short", "Array(3000).fill(1.5)", "Array(3000).fill(3 / 2)").reason


def test_maps_and_sets_of_a_recorded_call_are_varied_again():
    v = lambda x: {"t": "v", "v": x}  # noqa: E731
    row = lambda c: {"args": json.dumps({"t": "list", "v": [c, v("x"), {"t": "bool", "v": True}]})}  # noqa: E731
    assert js_live._plain({"t": "map", "v": [[v("a"), {"t": "bool", "v": True}]]}) == {"t": "js_map", "v": [["a", True]]}
    assert js_live._plain({"t": "set", "v": [v(1)]}) == {"t": "js_set", "v": [1]}
    assert len(js_live.varied([row({"t": "map", "v": [[v("a"), v(1)]]})], [])) > 10 and len(js_live.varied([row({"t": "set", "v": [v(1)]})], [])) > 10
    with pytest.raises(js_live._NotData):
        js_live._plain({"t": "map", "v": [[{"t": "rest", "v": "5 more"}, {"t": "rest", "v": "ab"}]]})


# ---------------------------------------------------------------- the same in recorded calls

def recorded(tmp_path, make_cfg, body, new="2", jest=False):
    """f with `1` for %s in the old code; the project's only test calls it with functions, which no other input can."""
    head = "" if jest else "import { createRequire } from 'node:module';\nconst require = createRequire(import.meta.url);\n"
    text = head + ("" if jest else "export ") + "function f(o) {\n  if (o.quiet()) return 0;\n  %s\n}\n" + ("module.exports = { f };\n" if jest else "")
    calls = "try { f({ quiet: () => false, load: () => 1 }); } catch {} f({ quiet: () => true, load: () => 1 });"
    if jest:
        name, files = "src/m.js", {"package.json": '{"scripts": {"test": "jest"}}', "test/m.test.js": 'const { f } = require("../src/m");\ntest("a", async () => { %s });\n' % calls}
    else:
        name, files = "src/m.mjs", {"package.json": '{"type": "module"}', "test/m.test.mjs": 'import test from "node:test";\nimport { f } from "../src/m.mjs";\ntest("a", () => { %s });\n' % calls}
    root = write_tree(tmp_path / "p", {**files, name: text % body.replace("%s", new)})
    cfg = make_cfg(root)
    base = write_tree(cfg.state_dir / "baseline", {**files, name: text % body.replace("%s", "1")})
    with ledger.locked(cfg.state_dir) as d:
        d["baseline_ok"] = True
    if jest:
        (root / "node_modules").symlink_to(Path(REAL) / "node_modules")
    return diff.run(cfg, str(base), str(root), [t for t in engine.targets_for(cfg, name, {"findings": []}) if not t.via])[0]


CONFIG = "config: { rows: Array.from({ length: 100 }, (_, i) => ({ a: Array(60).fill(i) })) }"


def test_paths_past_the_200th_item_in_a_recorded_call(tmp_path, make_cfg):
    r = recorded(tmp_path, make_cfg, "return Array.from({ length: 300 }, (_, i) => import.meta.dirname + '/' + (i + o.load() + 0 * %s));")
    assert (r.status, r.live_noisy) == (diff.DONE, 0), r.reason


@pytest.mark.parametrize("mark", ["\u2028", "\u2029", "\x85"])
def test_a_text_with_a_rare_line_end_is_compared(tmp_path, make_cfg, mark):
    """JSON leaves these characters as they are and str.splitlines() cuts at them: the record was lost, and the calls left made a pass."""
    code = "export function f(s: string): string {\n  return s.length > 1 ? s + '%s' : s;\n}\n"
    roots = [write_tree(tmp_path / side, {"package.json": '{"type": "module"}', "m.ts": code % end}) for side, end in (("old", "!"), ("new", "?"))]
    r = node_diff.check(*map(str, roots), "m.ts", "f", [{"id": i, "args": [v]} for i, v in enumerate(["a", f"a{mark}b"])], [2], [2])
    assert (r.status, r.compared) == ("different", 2), r.reason
    r = recorded(tmp_path, make_cfg, f"return o.load() + '\\u{ord(mark):04x}' + %s;")
    assert r.status == diff.DIFFERENT, r.reason


def test_an_error_too_large_to_read_in_a_recorded_call(tmp_path, make_cfg):
    r = recorded(tmp_path, make_cfg, "throw Object.assign(new Error('x'), { " + CONFIG + ", status: o.load() + %s });")
    assert r.status == diff.DIFFERENT and '"status": 2' in r.differences[0]["before"] and '"status": 3' in r.differences[0]["after"], r.reason
    r = recorded(tmp_path / "same", make_cfg, "throw Object.assign(new Error('x'), { " + CONFIG + ", status: o.load() + 0 * %s });")
    assert r.status == diff.UNTESTED and r.live_compared == 1 and "could not be read in full" in r.reason, r.reason


def test_a_map_behind_a_proxy_and_a_partly_read_list_in_recorded_calls(tmp_path, make_cfg):
    proxy = "return new Proxy(new Map([[1, o.load() + %s]]), { get(t, k) { const v = Reflect.get(t, k, t); return typeof v === 'function' ? v.bind(t) : v; } });"
    r = recorded(tmp_path, make_cfg, proxy)
    assert r.status == diff.DIFFERENT, r.reason
    r = recorded(tmp_path / "long", make_cfg, "return Array(300000).fill(o.load() + 0 * %s);")
    assert r.status == diff.DONE and node_diff.PARTIAL_NOTE in r.reason, r.reason


@pytest.mark.parametrize("body", [
    """class It { constructor(src) { this.src = src; } next() { return this.src.next(); } [Symbol.iterator]() { return this; } }
  return new It([o.load() + %s].values());""",
    "class P { #x; at = 0; constructor(x) { this.#x = x; } next() { return { done: this.at++ > 0, value: this.#x }; } }\n  return new P(o.load() + %s);",
])
def test_an_iterator_that_hides_its_source_in_a_recorded_call(tmp_path, make_cfg, body):
    r = recorded(tmp_path, make_cfg, body)
    assert r.status == diff.UNTESTED and r.live_compared == 1 and "never ran" in r.reason, r.reason  # the quiet call alone


def test_a_getter_that_throws_in_a_recorded_call(tmp_path, make_cfg):
    r = recorded(tmp_path, make_cfg, "throw Object.defineProperty(Object.assign(new Error('x'), { status: o.load() + %s }), 'k', { enumerable: true, get() { throw 1; } });")
    assert r.status == diff.DIFFERENT, r.reason


@pytest.mark.skipif(not REAL, reason="LEGACYGUARD_TEST_JS is not set")
@pytest.mark.parametrize("body", [
    "try { require('fs').readFileSync('/none'); } catch (e) { e.status = o.load() + %s; throw e; }",
    "return structuredClone(new Map([[1, o.load() + %s]]));", "return structuredClone(new Set([o.load() + %s]));", "return structuredClone(new Date(o.load() + %s));",
    "return structuredClone(o.load() + %s > 2 ? /a/ : /b/);", "return structuredClone(new Uint8Array([o.load() + %s]).buffer);",
    "return new DOMException('x' + (o.load() + %s), 'AbortError');", "return require('fs').promises.readFile('/none' + (o.load() + %s)).catch((e) => e.path);",
], ids=["thrown", "map", "set", "date", "pattern", "buffer", "dom", "promise"])
def test_values_of_another_realm_under_jest(tmp_path, make_cfg, body):
    r = recorded(tmp_path, make_cfg, body, jest=True)
    assert r.status == diff.DIFFERENT, r.reason


def test_the_encoder_and_the_recorder_share_one_scope_without_a_name_in_both():
    names = [set(re.findall(r"^(?:export )?(?:async )?(?:function|const|let) (\w+)", LGCANON.with_name(f).read_text(), re.M)) for f in ("lgcanon.mjs", "live-recorder.js")]
    assert names[0] and names[1] and not names[0] & names[1]
