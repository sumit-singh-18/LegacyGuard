"""Live replay: V8 quotes the code in the messages of its own errors, reports of changed lines too. The project's code reads
the engine's own text: in a `catch` of a recorded function, and in everything an error reaches that leaves a recorded call."""
import json
import os
import random
import re
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_typescript")

from runner import js_live, node_diff  # noqa: E402
from test_js_live import COMPILER, REAL, TS_JEST, _node, _recorded, check  # noqa: E402
from test_ts_reach import live_only  # noqa: E402

pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")

# What a project does with the message: (what the `catch` binds, its code).
READ = {
    "includes": ("e: any", "note = e.message.includes('foo is not a function') ? 'old client' : 'failed';"),
    "exec": ("e: any", "note = /^(\\S+) is not/.exec(e.message)?.[1];"),
    "match": ("e: any", "note = e.message.match(/\\.(\\w+) is not a function/)?.[1];"),
    "slice": ("e: any", "note = e.message.slice(-20);"),
    "test": ("e: any", "if (!/foo is not a function/.test(e.message)) throw e;\n    note = 'no foo';"),
    "stack": ("e: any", "note = e.stack.split('\\n')[0];"),
    "changed": ("e: any", "e.message = 'more: ' + e.message;\n    note = [e.message, e.stack.split('\\n')[0]];"),
    "a pattern": ("{ message }: any", "note = message.slice(-20);"),
    "a pattern with defaults": ("{ message, code = message.length }: any", "let k = 1; message = message + code; note = [message, k];"),
    "a pattern on more lines": ("\n    {\n      message: m }: any // said\n  ", "note = m;"),
    "a default with a name the block declares too": ("{ message, code: c = z }: any", "const z = 5;\n    note = [message, c, z];"),
}
FLOWS = {
    "nested": "try {\n    try {\n      x%s;\n    } catch (e: any) {\n      note = e.message;\n      throw e;\n    }\n  } catch (e: any) {\n    note = [note, e.message];\n  }",
    "a nested function": "const go = () => {\n    x%s;\n  };\n  try {\n    go();\n  } catch (e: any) {\n    note = e.message;\n  }",
    "jumps": "out: for (const i of [1, 2]) {\n    try {\n      if (i === 2) break out;\n      x%s;\n    } catch (e: any) {\n"
             "      note += i + e.message;\n      continue out;\n    } finally {\n      note += 'f';\n    }\n  }",
    "a line of the catch": "try {\n    throw new Error('own');\n  } catch (e: any) {\n    try {\n      x%s;\n    } catch (f: any) { note = [e.message, f.message]; }\n  }",
}
NAMES = [*READ, *FLOWS]


def _file(link):
    made = ["try {\n    x%s;\n  } catch (" + bound + ") {\n    " + code + "\n  }" for bound, code in READ.values()]
    return "".join(f"export function f{i}(x: any) {{\n  const z = 3;\n  let note: any = '';\n  {text % link}\n  return {{ note, k: x.k }};\n}}\n"
                   for i, text in enumerate([*made, *FLOWS.values()]))


CALLS = [f"m.f{i}({{ k: {k} }})" for i in range(len(NAMES)) for k in ("2, foo() {}, bar() {}", "3")]
BOTH_WAYS = [("\n      .foo(1)", "\n      .bar(1)", "different"), (".foo(1)", ".bar(1)", "different"), ("\n      .foo(1)", ".bar(1)", "different"),
             ("\n      .foo(1)", "\n      .foo((1))", "verified"), (".foo(1)", "\n      .foo((1))", "verified"), ("\n      .foo(1)", ".foo((1))", "verified")]


@pytest.mark.parametrize("old, new, status", BOTH_WAYS)
def test_code_that_reads_a_message_gets_the_engines_text(tmp_path, make_cfg, monkeypatch, old, new, status):
    got = live_only(tmp_path, make_cfg, monkeypatch, _file(old), _file(new), CALLS)
    got = {k: got[f"f{i}"] for i, k in enumerate(NAMES)}
    assert {k: r.status for k, r in got.items()} == dict.fromkeys(NAMES, status), [(k, r.reason, r.differences) for k, r in got.items()]
    assert "lg_" not in str([r.differences for r in got.values()]) and (status == "different" or {r.live_compared for r in got.values()} == {2})


@pytest.mark.skipif(not REAL, reason="LEGACYGUARD_TEST_JS is not set")
@pytest.mark.parametrize("tool", ["vitest", "jest", "ts-jest for ES5"])
def test_in_the_realm_of_the_real_tools(tmp_path, make_cfg, monkeypatch, tool):
    if "ts-jest" in tool and not TS_JEST.is_dir():
        pytest.skip("no ts-jest package in LEGACYGUARD_TEST_JS")
    monkeypatch.setattr(node_diff, "check", lambda *a, **k: node_diff.NodeResult("untested"))  # live replay alone
    typed = tool != "jest"
    code = "%sfunction f(x%s) {\n  let note%s = '';\n  try {\n    x\n      .foo(1);\n  } catch (e%s) {\n    %s\n  }\n  return { note, k: x.k };\n}\n"
    old = "".join((code % ("export " if typed else "", *[": any" if typed else ""] * 3, READ[k][1])).replace("function f", f"function f{i}")
                  for i, k in enumerate(("test", "slice")))
    old = old.replace("({ note }", "(note") if typed else old + "module.exports = { f0, f1 };\n"
    body = "test('both', () => {\n  for (const f of [f0, f1]) for (const x of [{ k: 2, foo() {}, bar() {} }, { k: 3 }]) { try { f(x); } catch {} }\n});\n"
    pkg = {"vitest": {"type": "module", "devDependencies": {"vitest": "1"}}, "jest": {"scripts": {"test": "jest"}}}.get(
        tool, {"scripts": {"test": "jest"}, "jest": {"preset": "ts-jest", "testEnvironment": "node"}})
    extra = {"package.json": json.dumps(pkg)}
    if "ts-jest" in tool:
        extra["tsconfig.json"] = json.dumps({"compilerOptions": {"target": "es5", "module": "commonjs", "lib": ["es2020"], "strict": True, "types": ["jest"]}})
    head = "const { f0, f1 } = require('../src/m');\n" if not typed else ("import { test } from 'vitest';\n" if tool == "vitest" else "") + "import { f0, f1 } from '../src/m';\n"
    ext = "ts" if typed else "js"
    for new, status in ((old.replace(".foo(1)", ".foo((1))"), "verified"), (old.replace(".foo(1)", ".bar(1)"), "different")):
        got = check(tmp_path / status, make_cfg, old, new, {f"test/m.test.{ext}": head + body}, f"src/m.{ext}", extra, Path(REAL) / "node_modules", live={"timeout_s": 60}, timeout_s=90)
        assert [(r.status, r.live_compared) for r in got.values()] == [(status, 2)] * 2, got


OUTSIDE = """export function plain(x: any): any {
  return x
    .foo(1);
}
export async function later(x: any): Promise<any> {
  await 0;
  return x
    .foo(1);
}
export function made(x: any): any {
  return Promise.resolve(x).then((y: any) => {
    return y
      .foo(1);
  }).catch((e: any) => {
    return e.message;
  });
}
export async function settled(x: any): Promise<any> {
  const all = await Promise.allSettled([1, 2].map(async (i: number) => {
    await 0;
    return x
      .foo(i);
  }));
  return all.map((r: any) => r.reason.message);
}
export async function awaited(x: any): Promise<any> {
  try {
    await later(x);
  } catch ({ message }: any) {
    return [message,
      1];
  }
}
export function thrown(what: any): any {
  try {
    if (typeof what === "function")
      what();
    throw what;
  } catch (e: any) {
    return e;
  }
}
export function unpacked(what: any): any {
  try {
    throw what;
  } catch ({ message }: any) {
    return message;
  }
}
export function kept(x: any): any {
  "use strict";
  let got: any;
  try {
    got = x
      .foo(1);
  } catch (e: any) {
    got = [e.name, e instanceof TypeError, Object.keys(e), JSON.stringify(Object.getOwnPropertyDescriptor(e, "message")), e.stack.split("\\n")[0]];
    e = 1;
  }
  return got;
}
export function inside(x: any): any {
  try {
    return x.foo
      ?.();
  } catch (e: any) {
    return e.message;
  }
}
export function spread(x: any): any {
  return x.foo
    ?.
    (
    );
}
"""
READS = r"""
import vm from "node:vm";
const out = [], say = (e) => e instanceof Error ? [e.name, e.message, e.stack.split("\n")[0]] : e;
const { m } = globalThis;
for (const f of [m.plain, m.later, m.made, m.settled, m.awaited, m.kept]) {
  try { out.push(await f({})); } catch (e) { out.push(say(e)); }
}
for (const f of [m.inside, m.spread]) for (const x of [{ foo: 5 }, {}, { foo: () => 7 }]) { try { out.push(f(x)); } catch (e) { out.push(target === "ES5" ? "" : e.message); } }
await m.later({}).catch((e) => out.push(e.message));
const own = new TypeError("x[(__lg_r(...) , 'a')] lg_r$ is not a function"), child = new (class Mine extends Error { get message() { return "m"; } })();
const frozen = Object.freeze(new TypeError("frozen")), getter = Object.defineProperty(new Error("a"), "message", { get() { return "g"; }, configurable: true });
const proxy = new Proxy(new Error("p"), {});
const other = vm.runInNewContext("new TypeError('there')"), lazy = new Error("first");
for (const v of [own, child, frozen, getter, proxy, other, lazy, undefined, null, 0, "text", Symbol.for("s"), { message: 5 }, Object.create(Error.prototype), Object.create(null)]) {
  const before = v && typeof v === "object" && v !== proxy ? JSON.stringify(Object.getOwnPropertyDescriptors(v)) : "";
  const back = m.thrown(v);
  out.push([back === v, before === (before && JSON.stringify(Object.getOwnPropertyDescriptors(v)))]);
}
lazy.message = "second"; out.push(lazy.stack.split("\n")[0]);
for (const v of [own, { message: 5 }, undefined, null]) { try { out.push(m.unpacked(v)); } catch (e) { out.push(e.message); } }
const deep = () => deep() + 1; out.push(m.thrown(deep).name);
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(not COMPILER.is_dir(), reason="no typescript package in LEGACYGUARD_TEST_JS")
@pytest.mark.parametrize("target", ["ES5", "ES2015", "ESNext"])
def test_what_leaves_a_recorded_call_is_as_it_would_be_without_the_recording(tmp_path, target):
    names = re.findall(r"function (\w+)\(", OUTSIDE)
    texts = {"old": OUTSIDE, "new": _recorded(OUTSIDE, "typescript", names).replace(js_live.ROOT_MARK, json.dumps(str(tmp_path)))}
    got = {}
    for side, text in texts.items():
        (tmp_path / f"{side}.ts").write_text(text)
        load = f"""import ts from "{(COMPILER / 'lib/typescript.js').as_uri()}"; import fs from "node:fs"; import {{ createRequire }} from "node:module";
            const compilerOptions = {{ target: ts.ScriptTarget.{target}, module: ts.ModuleKind.CommonJS, lib: ["es2020"] }};
            fs.writeFileSync("{tmp_path}/{side}.cjs", ts.transpileModule(fs.readFileSync("{tmp_path}/{side}.ts", "utf8"), {{ compilerOptions }}).outputText);
            globalThis.target = "{target}"; globalThis.m = createRequire("{tmp_path}/x.js")("./{side}.cjs");"""
        got[side] = json.loads(_node(load + READS, out=tmp_path / f"{side}.jsonl"))
    assert got["new"] == got["old"] and "x.foo is not a function" in str(got["old"][0]), got
    # ES5 has `x.foo.apply(x, [])` for a call that holds a spread, which V8 names so: in a `try` such a line has no report.
    ran = {json.loads(row)["id"]: json.loads(row)["lines"] for row in (tmp_path / "new.jsonl").read_text().splitlines()}
    first = {n: next(i for i, row in enumerate(OUTSIDE.split("\n"), 1) if f"function {n}(" in row) for n in names}
    assert f"{first['inside'] + 3}|" not in ran["inside|"] and f"{first['inside'] + 2}|" in ran["inside|"] and {f"{first['spread'] + 2}|", f"{first['spread'] + 3}|"} <= set(ran["spread|"]), ran
    assert '"blocked"' not in (tmp_path / "new.jsonl").read_text() and "lg_" not in (tmp_path / "new.jsonl").read_text().replace("(__lg_r(...) , 'a')] lg_r$", "")


def test_the_recorder_and_the_check_take_the_same_out_of_a_text():
    """`js_live._unmarked` reads the texts of records, `unmarked` in live-recorder.js the errors themselves."""
    report = "__lg_r$(...)"
    texts = [f'x[({report} , "foo")] is not a function', f'x?.[({report} , {report} , "a")].b is not a function', f"({report} , x.u)", f"[x.a(...)[0],{report}][0] is not a function",
             f'Error: x[({report} , \\"a\\")]?.[({report} , \\"b\\")][[(__lg_p$(...) , f(...)[1]),__lg_m$(...)][0]] is odd', "(__lg_r$ , x) is not iterable", f"cut x[({report} , ",
             f"cut ({report} , x.a", f"b], {report}][0]", "nothing", "x[(lg_r$(...) , 'a')]", f"({report} , ({report} , ü\U0001f600)).a", f'{report}{report}', f'x[({report} , "a")]\nx[({report} , "a")]']
    r = random.Random(1)
    parts = [report, "(", ")", "[", "]", " , ", ",", "[0]", '"a"', "x", ".b", "?.", f"({report} , ", f", {report}][0]", f'[({report} , "k")]', "{", "}", '\\"', " is not a function"]
    texts += ["".join(r.choice(parts) for _ in range(r.randint(1, 14))) for _ in range(1500)]
    got = json.loads(_node(js_live._tail().replace(js_live.ROOT_MARK, '"/x"') + f""";
        const live = __lg_load$(), texts = {json.dumps(texts)};
        console.log(JSON.stringify(texts.map((t) => {{ const e = new TypeError(t); live.plain(e); return [e.message, e.stack.slice(0, e.message.length + 11)]; }})));"""))
    assert [m for m, _ in got] == [js_live._unmarked(t) for t in texts]
    assert all(head == f"TypeError: {m}" or not m for m, head in got) and sum(m != t for (m, _), t in zip(got, texts)) > 300


def test_an_error_that_cannot_change_stays_and_nothing_else_of_it_is_touched():
    got = json.loads(_node(js_live._tail().replace(js_live.ROOT_MARK, '"/x"') + r""";
        import vm from "node:vm";
        const live = __lg_load$(), text = 'x[(__lg_r$(...) , "foo")] is not a function', out = [];
        const all = { frozen: Object.freeze(new TypeError(text)), sealed: Object.seal(new TypeError(text)), other: vm.runInNewContext("new TypeError(t)", { t: text }), like: { message: text },
          fields: Object.assign(new TypeError(text), { note: text, cause: text }), enumerable: Object.defineProperty(new Error(), "message", { value: text, enumerable: true, configurable: true }) };
        let asked = 0;
        const get = () => { asked++; return text; }, own = Object.defineProperty(new Error(), "message", { get, set: get }), child = new (class extends Error { get message() { return get(); } })();
        const traps = Object.fromEntries(Object.getOwnPropertyNames(Reflect).map((k) => [k, (...a) => { asked++; return Reflect[k](...a); }]));
        for (const v of [own, child, new Proxy(new TypeError(text), traps), new Proxy(all.like, traps), undefined, null, 1, text, Symbol(text), Object.create(all.like)]) live.plain(v);
        out.push(asked);
        String.prototype.slice = Object.defineProperty = RegExp.prototype.exec = RegExp.prototype.test = () => { throw new Error("the project's"); };
        for (const [k, e] of Object.entries(all)) { live.plain(e); const d = Object.getOwnPropertyDescriptor(e, "message"); out.push([k, e.message.length, d.enumerable, d.writable, Object.keys(e), e.note?.length, e.cause?.length]); }
        console.log(JSON.stringify(out));"""))
    n, m = len('x[(__lg_r$(...) , "foo")] is not a function'), len("x.foo is not a function")
    assert got == [0, ["frozen", n, False, False, [], None, None], ["sealed", m, False, True, [], None, None], ["other", m, False, True, [], None, None],
                   ["like", n, True, True, ["message"], None, None], ["fields", m, False, True, ["note", "cause"], n, n], ["enumerable", m, True, False, ["message"], None, None]]


HELPERS = """function safe(g: any) { try { return g(); } catch (e: any) { return e.message.includes('foo is not a function') ? 'old client' : 'failed'; } }
function make(g: any) { try { return new g().a; } catch (e: any) { return e.message.includes('foo is not a function') ? 'old client' : 'failed'; } }
"""
ESCAPES = {  # code whose error meets no recorded call on its way, or loses the name the engine would say
    "a default value": ("const h = (a: any = x%s) => a;\n  return [n, safe(h)];", ".foo(1)", "\n    .foo(1)", "\n    .bar(1)", "\n    .foo((1))"),
    "a default value of a function": ("function h(a: any = x%s) { return a; }\n  return [n, safe(h)];", ".foo(1)", "\n    .foo(1)", "\n    .bar(1)", "\n    .foo((1))"),
    "a class field": ("class K { a = x%s; }\n  return [n, make(K)];", ".foo(1)", "\n    .foo(1)", "\n    .bar(1)", "\n    .foo((1))"),
    "a list pattern": ("const p = x.p, q = x.q;\n  let note: any = '';\n  try {\n    const [a] =%s; note = a;\n  } catch (e: any) { note = e.message.includes('p is not iterable'); }\n"
                       "  return [n, note];", " p", "\n      p", "\n      q", "\n      p, z = 0"),
    "a list pattern with `this`": ("let note: any = '';\n  try {\n    const [a] =%s; note = a;\n  } catch (e: any) { note = e.message.includes('this is not iterable'); }\n"
                                   "  return [n, note];", " this", "\n      this", "\n      x.p", "\n      this, z = 0"),
}


@pytest.mark.parametrize("old, new, want", [(2, 3, {"different"}), (1, 4, {"untested", "verified"})])
def test_where_the_engines_text_cannot_come_back_the_line_gets_no_report(tmp_path, make_cfg, monkeypatch, old, new, want):
    def file(k):
        return HELPERS + "".join(f"export function f{i}(x: any) {{\n  const n = x.k;\n  {row[0] % row[k]}\n}}\n" for i, row in enumerate(ESCAPES.values()))
    calls = [f"m.f{i}({{ k: {k}, p: 5, q: 5 }})" for i in range(len(ESCAPES)) for k in (2, 3)]
    got = live_only(tmp_path, make_cfg, monkeypatch, file(old), file(new), calls)
    assert {k: r.live_compared for k, r in got.items()} == {f"f{i}": 2 for i in range(len(ESCAPES))}
    assert {r.status for r in got.values()} <= want, [(k, r.status, r.reason, r.differences) for k, r in got.items()]
