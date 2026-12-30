"""A changed line counts as run only when it did (runner/js_reach.py): V8's counts take the lines behind a call that threw for run."""
import json
import os
import subprocess

import pytest

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

from conftest import write_tree  # noqa: E402
from guardlib import ledger  # noqa: E402
from runner import js_live, js_reach, node_diff  # noqa: E402

pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")


def check(tmp_path, old, new, lines, inputs, name="src/m.ts", call="f", **kw):
    """`lines`: the changed lines in both versions."""
    roots = [write_tree(tmp_path / side, {"package.json": '{"type": "module"}' if name.endswith("ts") else "{}", name: text}) for side, text in (("old", old), ("new", new))]
    return node_diff.check(*map(str, roots), name, call, [{"id": i, "args": a} for i, a in enumerate(inputs)], lines, lines, **kw)


NEVER = {
    "a call that throws": ("export function f(x: any) {\n  const n = x.size();\n  return n + 1;\n}\n", 3, "n + 1", "1 + n"),
    "a getter that throws": ("const o = { get size(): number { throw new Error('no'); } };\nexport function f(x: any) {\n  const n = o.size;\n  return n + 1;\n}\n",
                             4, "n + 1", "1 + n"),
    "an await that rejects": ("export async function f(x: any) {\n  const n = await Promise.reject(new Error('no'));\n  return n + 1;\n}\n", 3, "n + 1", "1 + n"),
    "an error before the await": ("export async function f(x: any) {\n  const n = await x.size();\n  return n + 1;\n}\n", 3, "n + 1", "1 + n"),
    "a generator nobody advances": ("export function* f(x: any) {\n  yield x;\n  yield x + 1;\n}\n", 3, "x + 1", "1 + x"),
    "a callback that throws": ("export function f(x: any) {\n  const n = [1].map((k) => x.size(k));\n  return n.length + 1;\n}\n", 3, "n.length + 1", "1 + n.length"),
    "an error that is caught": ("export function f(x: any) {\n  try {\n    x.size();\n    x = 1 + 2;\n  } catch {}\n  return 0;\n}\n", 4, "1 + 2", "2 + 1"),
    "a later argument": ("const g = (...a: any[]) => a.length;\nexport function f(x: any) {\n  return g(\n    x.size(),\n    1 + 2,\n  );\n}\n", 5, "1 + 2", "2 + 1"),
    "a later link of a chain": ("export function f(x: any) {\n  return x\n    .size()\n    .toFixed(1 + 2);\n}\n", 4, "1 + 2", "2 + 1"),
    "a later property": ("export function f(x: any) {\n  return {\n    a: x.size(),\n    b: 1 + 2,\n  };\n}\n", 4, "1 + 2", "2 + 1"),
    "the end of a statement": ("export function f(x: any) {\n  let n = `${x.size()}\n    one two`;\n  return n;\n}\n", 3, "one two", "two one"),
}


@pytest.mark.parametrize("case", NEVER)
def test_a_line_behind_an_early_end_did_not_run(tmp_path, case):
    old, line, a, b = NEVER[case]
    assert old.split("\n")[line - 1].count(a) == 1
    r = check(tmp_path, old, old.replace(a, b), [line], [[1], ["a"], [{}]])
    assert r.status == "untested" and r.unreached == {"old": [line], "new": [line]}, r.reason
    if case == "a generator nobody advances":  # what it returned says nothing, whichever lines ran
        assert r.reason == node_diff.OPAQUE_REASON
    else:
        assert f"new line {line}, old line {line} never ran" in r.reason and "0 of 2" in r.reason


def test_inputs_that_return_and_inputs_that_throw_together_are_judged_as_before(tmp_path):
    old = NEVER["a call that throws"][0].replace("x.size()", "x.toFixed(0).length")
    r = check(tmp_path, old, old.replace("n + 1", "1 + n"), [3], [["a"], [12], [None], [7]])
    assert r.status == "verified" and r.compared == 4, r.reason
    assert [3 in o["lines"] for o in r.outcomes["new"]] == [False, True, False, True]
    r = check(tmp_path / "d", old, old.replace("n + 1", "n + 2"), [3], [["a"], [12]])
    assert r.status == "different"


H = "export function f(x: any, y: any) {\n"
# What may be left out without a counter in V8: (code, changed line, its old and new text, inputs that skip it, inputs that enter it).
SKIPPED = {
    "an index behind a call of several lines": (H + "  return x?.split(\n    ',',\n  )[0];\n}\n", 4, "0", "+0", [[None]], "a,b"),
    "the same behind a type assertion": (H + "  return x?.split(\n    ',',\n  )![0];\n}\n", 4, "0", "+0", [[None]], "a,b"),
    "a method behind a type assertion": (H + "  return x?.split(\n    ',',\n  )!.at(0);\n}\n", 4, "0", "+0", [[None]], "a,b"),
    "an index on its own line": (H + "  return x\n    ?.a\n    [1 + 2];\n}\n", 4, "1 + 2", "2 + 1", [[None]], {"a": "abcd"}),
    "an optional index with the bracket on the next line": (H + "  return x?.\n    [1 + 2];\n}\n", 3, "1 + 2", "2 + 1", [[None]], "abcd"),
    "arguments of an optional call": (H + "  x?.at({\n    click: () => 1 + 2,\n  });\n  return 0;\n}\n", 3, "click", "tap", [[None]], "ab"),
    "the same, returned": (H + "  return x?.at({\n    click: () => 1 + 2,\n  });\n}\n", 3, "click", "tap", [[None]], "ab"),
    "a text of two lines": (H + "  return x?.at(`1\n    2`);\n}\n", 3, "2`", "3`", [[None]], "ab"),
    "a later argument, after a bracket": (H + "  return x?.concat([\n    1\n  ], y ?? 1 + 2)?.length;\n}\n", 4, "1 + 2", "2 + 1", [[None]], [[]]),
    "a later link": (H + "  return x\n    ?.trim()\n    .slice(1);\n}\n", 4, "1", "+1", [[None]], "ab"),
    "a later link without arguments": (H + "  return x\n    ?.trim()\n    .at();\n}\n", 4, "at()", "at( )", [[None]], "ab"),
    "an optional call on its own line": (H + "  return x?.at\n    ?.(1);\n}\n", 3, "1", "+1", [[None]], "ab"),
    **{f"the right side of {op}": (H + f"  let z = x;\n  z {op} {{\n    a: () => 1,\n  }};\n  return typeof z;\n}}\n", 4, "() => 1", "() => 2", *seen)
       for op, seen in (("??=", ([1], None)), ("||=", ([1], None)), ("&&=", ([[None]], 1)))},
    "a text on the right side of ??=": (H + "  let z = x;\n  z ??= `1\n    2`;\n  return z.length;\n}\n", 4, "2`", "3`", [["a"]], None),
    "a function on the right side of ??=": (H + "  let z = x;\n  z ??=\n    class { static a = 1; };\n  return z.name;\n}\n", 4, "1", "2", [[1]], None),
    "a default in an array pattern": (H + "  const [\n    a =\n      -1,\n  ] = x;\n  return a;\n}\n", 4, "-1", "- 1", [[[5]]], []),
    "a default in an object pattern": (H + "  const {\n    length =\n      Number(1),\n  } = x;\n  return length;\n}\n", 4, "1", "+1", [["ab"]], 7),
    "a name with its default": (H + "  const {\n    length = 1,\n  } = x;\n  return length;\n}\n", 3, "1", "+1", [["ab"]], 7),
    "a renamed one": (H + "  const {\n    length: n = 1,\n  } = x;\n  return n;\n}\n", 3, "1", "+1", [["ab"]], 7),
    "one behind the bracket of its pattern": (H + "  const\n    { length = 1 } = x;\n  return length;\n}\n", 3, "1", "+1", [["ab"]], 7),
    "a line of a parameter's default": ("export function f(x: any, y = {\n  retries: 3,\n}) {\n  return x === y;\n}\n", 2, "3", "+3", [[1, 2], [1, 1]], 1),
    "the same in a call": ("export function f(x: any, y = Math.max(\n  2,\n)) {\n  return y;\n}\n", 2, "2", "+2", [[1, 2]], 1),
    "a parameter with its default": ("export function f(x: any,\n  y: any = 1,\n) {\n  return y;\n}\n", 2, "1", "+1", [[1, 2]], 1),
    "a function as the default": ("export function f(x: any,\n  y: any = () => 1,\n) {\n  return y.name;\n}\n", 2, "=> 1", "=> 2", [[1, 2]], 1),
    "a clause that is only fallen into": (H + "  switch (x) {\n    case 1:\n    case 2: return 5;\n  }\n  return 6;\n}\n", 4, "2", "+2", [[1]], 2),
}


@pytest.mark.parametrize("case", SKIPPED)
def test_what_may_be_left_out_counts_only_when_it_was_entered(tmp_path, case):
    old, line, a, b, skip, enter = SKIPPED[case]
    rows = old.split("\n")
    assert a in rows[line - 1]
    rows[line - 1] = b.join(rows[line - 1].rsplit(a, 1))
    r = check(tmp_path / "skip", old, "\n".join(rows), [line], [*skip, *skip])
    assert r.status == "untested" and r.unreached == {"old": [line], "new": [line]}, r.reason
    r = check(tmp_path / "enter", old, "\n".join(rows), [line], [*skip, [enter]])
    assert r.status == "verified" and not r.unsure and "every changed line ran" in r.reason, r.reason


def test_a_message_that_quotes_the_report_does_not_make_unrun_lines_count(tmp_path):
    old = H + "  let n = 0;\n  try {\n    n = x\n      .size(1 + 0);\n    n = 1 + 2;\n  } catch (e: any) {\n    return e.message;\n  }\n  return n;\n}\n"
    r = check(tmp_path, old, old.replace("1 + 2", "2 + 2").replace("1 + 0", "0 + 1"), [5, 6], [[1], [2]])
    assert r.status == "untested" and r.unreached == {"old": [6], "new": [6]}, r.reason


def test_a_pass_that_rests_on_the_engines_counts_says_so(tmp_path, make_cfg, monkeypatch):
    from test_js_live import check as whole
    from runner import diff
    old = "export function f(n: number) {\n  const a = n * 2;\n  return a + 1;\n}\n"
    new = old.replace("a + 1", "1 + a")
    assert node_diff.LOOSE_NOTE not in diff.format_note([whole(tmp_path / "exact", make_cfg, old, new, "")["f"]])
    monkeypatch.setattr(js_reach, "mark", lambda *a: None)
    r = whole(tmp_path, make_cfg, old, new, "")["f"]
    assert r.status == diff.DONE and f"reached 2 of 2 changed statements ({node_diff.LOOSE_NOTE})" in diff.format_note([r])


def test_a_pass_on_a_line_followed_only_roughly_says_so(tmp_path):
    old = "export function f(x: any) {\n  class Q {\n    a;\n    b = x;\n  }\n  return Object.keys(new Q()).length;\n}\n"
    assert js_reach.mark(old, "typescript", [3, 4])[1:] == ({3, 4}, {3})
    r = check(tmp_path, old, old.replace("a;", "c;"), [3], [[1]])
    assert r.status == "verified" and r.unsure and r.reason.endswith("every changed line counts as run, but " + node_diff.LOOSE_NOTE)


def test_a_line_without_a_place_for_a_report_does_not_count(tmp_path):
    old = "class P {\n  #a = [1];\n  f(x: any) {\n    return (x as P)\n      ?.#a\n      .length;\n  }\n}\n"
    assert js_reach.mark(old, "typescript", [4, 5, 6])[1:] == ({4, 5, 6}, {5})
    one = "export " + old
    r = check(tmp_path, one, one.replace("?.#a", "?.#a!"), [5], [[None]], call="P.f")
    assert r.status == "untested", r.reason


SIZE = {"size": {"t": "js_fn", "v": 1}}


@pytest.mark.parametrize("text, line, fine", [  # fine: an input that returns, without which nothing passes
    ("export function f(x: any) {\n  const n = x.size() + 0;\n  return n;\n}\n", 2, SIZE),
    ("export function f(x: any) {\n  return x\n    .size(0);\n}\n", 3, SIZE),
    ("export function f(x: any) {\n  return Math.max(\n    1,\n    x.size(0),\n  );\n}\n", 4, SIZE),
    ("export function f(x: any) {\n  if (x === undefined ||\n      x.size(0)) return 1;\n  return 2;\n}\n", 3, SIZE),
    ("export function f(x: any) {\n  if (x !== 0) throw new Error('no');\n  return 2;\n}\n", 2, 0),
    ("export function f({ size }: any = null) {\n  return size;\n}\n", 1, SIZE),
])
def test_the_line_that_throws_ran(tmp_path, text, line, fine):
    changed = text.split("\n")
    changed[line - 1] = changed[line - 1].replace("0", " 0").replace("}: any", " }: any")
    r = check(tmp_path, text, "\n".join(changed), [line], [[None], [None], [fine]])
    assert r.status == "verified" and [o["k"] for o in r.outcomes["new"]] == ["raise", "raise", "return"], r.reason
    assert all(line in o["lines"] for side in ("old_a", "new") for o in r.outcomes[side]), r.outcomes


def test_a_caller_is_judged_on_the_lines_of_the_edited_file(tmp_path):
    for name, kind in (("ts", '{"type": "module"}'), ("js", '{"type": "module"}')):
        old = "export function part(x) {\n  const n = x.length.toFixed(0);\n  return n + 1;\n}\n"
        files = {"package.json": kind, f"src/top.{name}": f'import {{ part }} from "./m.{name}";\nexport function top(x) {{\n  return part(x);\n}}\n'}
        roots = [str(write_tree(tmp_path / name / s, {**files, f"src/m.{name}": t})) for s, t in (("old", old), ("new", old.replace("n + 1", "n + (1)")))]

        def run(*inputs):
            return node_diff.check(*roots, f"src/top.{name}", "top", [{"id": i, "args": [a]} for i, a in enumerate(inputs)], [3], [3], gate_file=f"src/m.{name}")
        assert run("ab", 1).status == "verified"
        assert run(1, 2).status == "untested"


def test_a_file_that_cannot_be_marked_counts_only_calls_that_returned(tmp_path, monkeypatch):
    monkeypatch.setattr(js_reach, "mark", lambda *a: None)
    old = NEVER["a call that throws"][0].replace("x.size()", "x.toFixed(0).length")
    r = check(tmp_path, old, old.replace("n + 1", "1 + n"), [3], [["a"], [None]])
    assert r.status == "untested" and node_diff.LOOSE_NOTE in r.reason
    assert check(tmp_path / "two", old, old.replace("n + 1", "1 + n"), [3], [["a"], [2]]).status == "verified"


# ---------------------------------------------------------------- the reports change nothing

FORMS = """'use strict'
const seen = []
const note = (x) => { seen.push(x); return x }
function plain() {
  'use strict'
  return [this === undefined]
}
class Box {
  constructor(v) {
    this.v = v
  }
  get
  self() { return this }
  add(
    n,
    m = 1
  ) {
    this.v += n + m
    return this
  }
}
function* count(n) {
  for (
    let i = 0;
    i < n;
    i++
  ) yield i
}
async function f(a, b = {}, ...rest) {
  const box = new Box(a)
  const named = {
    one: () => 1,
    two: function () { return 2 },
    three: class {},
    a, // a comment
    /* another */ ...b,
    [note('k')]: note('v'),
    get four() { return 4 },
  }
  const x = () => 1,
    y = note(a),
    z = (
      () => 2
    )
  let out = [named.one.name, named.two.name, named.three.name, x.name, z.name]
  out.push(box
    .add(1)
    .self
    .add(2, 3)
    .v)
  out.push(b
    ?.c
    ?.d
    .e)
  out.push(new Box
    .prototype.constructor(5).v)
  if (a > 1) out.push('if')
  else if (a > 0)
    out.push('elseif')
  else {
    out.push('else')
  }
  switch (a) {
    case 0:
    case 1:
      out.push('one')
      break
    case note(2): out.push('two')
    default:
      out.push('def')
  }
  outer:
  for (const p of [1, 2, 3]) {
    for (const q in { u: 1, w: 2 }) {
      if (p === 2) continue outer
      if (q === 'w')
        break
      out.push(p + q)
    }
  }
  let i = 0
  do {
    i++
    if (i === 2) continue
  } while (
    i < 3
  )
  while (i-- > 0)
    out.push(i)
  const t = a
    ? note('t')
    // a comment alone
    : note('e')
  const w = a ?
    /* yes */ note('w') :
    note('u')
  const s = a &&
    note(b.c)
    || note('or')
    , c2 = 1
  try {
    if (a === 3) throw new TypeError(
      'three'
    )
  } catch (e) {
    out.push(e.message)
  } finally {
    out.push('fin')
  }
  const m = { n: 1, m() { return this === m }, get z() { return 1 } }
  const more2 = [(
    m.m
  )(), (
    (m
      .m)
  )(), typeof (
    nope
  ), delete (
    m.n
  ), m.n, (a, `1
    2`), new (
    Box
  )(1).v]
  ;(
    m.n
  ) = 5;
  (
    m.n
  )++
  let left = 2
  while (left--, {
    k: () => 1 }, left > 0) m.n++
  if (m.n++, `a
    b` === m.z) return 'never'
  const seq = () => {
    return m.n, {
      k: () => 1,
    }
  }
  let taken
  taken ??=
    (class {})
  taken ??= () => 1
  const { fun =
    (() => 1), cls = class {}, h: { o1 = 1,
      o2 = 2 } = {} } = {}
  const quiet = [box?.none
    ?.(1), box
    ?.add(
      1
    )
    .add(
    ).v, null
    ?.a[
      1]]
  const text = `a${
    note(t)
  }
  b`
  const more = await Promise.all([
    note(1),
    (async () => 2)(),
    ...rest,
  ])
  ;[1, 2].forEach((k) => {
    out.push(k *
      2)
  })
  var g = (k) =>
    k + arguments.length
  out.push(typeof
    undefinedName, g(1))
  return {
    out, seen, i, t, s, c2, text, more, y,
    n: [...count(3)],
    z: named.k,
    p: plain(),
    q: [more2, m.n, Object.keys(seq()), taken.name, fun.name, cls.name, o1, o2, quiet]
  }
}
module.exports = { f }
"""


def test_a_marked_file_behaves_the_same_and_says_which_lines_ran(tmp_path):
    lines = FORMS.split("\n")
    text, marked, loose = js_reach.mark(FORMS, "javascript", list(range(1, len(lines) + 1)))
    assert len(text.split("\n;function")[0].split("\n")) == len(lines) and len(marked) > 90
    assert {lines[k - 1].strip() for k in loose} <= {"?.d", ".e)", ".prototype.constructor(5).v)", "i++", "let i = 0;", "for (const p of [1, 2, 3]) {", "self() { return this }",
                                                      ") yield i", "undefinedName, g(1))"}, [lines[k - 1] for k in loose]
    (tmp_path / "old.cjs").write_text(FORMS)
    (tmp_path / "new.cjs").write_text(text)
    calls = """const m = require(process.argv[1]); (async () => { const all = [];
      for (const a of [[0], [1, { c: { d: { e: 5 } } }, 7], [2, { c: { d: { e: 6 } } }], [3]]) {
        const ran = globalThis[Symbol.for("legacyguard.ran")] = new Set();
        let r; try { r = await m.f(...a); } catch (e) { r = [e.name, e.message]; }
        all.push([JSON.stringify(r), [...ran]]); }
      console.log(JSON.stringify(all)); })();"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("NODE_")}
    got = []
    for n in ("old.cjs", "new.cjs"):
        p = subprocess.run([node_diff.node(), "-e", calls, str(tmp_path / n)], capture_output=True, text=True, timeout=30, env=env)
        assert p.returncode == 0, p.stderr
        got.append(json.loads(p.stdout))
    assert [r for r, _ in got[0]] == [r for r, _ in got[1]] and '"elseif"' in got[0][1][0]
    ran = [{lines[k - 1].strip() for k in ks} for _, ks in got[1]]
    assert "out.push('else')" in ran[0] and "out.push('else')" not in ran[1] and "out.push('elseif')" in ran[1]
    assert "? note('t')" in ran[1] and "? note('t')" not in ran[0] and ": note('e')" in ran[0] and ": note('e')" not in ran[1]
    assert "'three'" in ran[3] and "'three'" not in ran[2] and "note(b.c)" not in ran[0] and "note(b.c)" in ran[1]
    always = {".add(2, 3)", "k + arguments.length", "z: named.k,", "'use strict'", "return [this === undefined]", "i < 3", "b`"}
    assert [always - r for r in ran] == [set()] * 4


def test_live_replay_leaves_the_same_forms_as_they_are(tmp_path):
    from test_js_live import _recorded
    text = _recorded(FORMS, "javascript", ["f"])
    (tmp_path / "old.cjs").write_text(FORMS)
    (tmp_path / "new.cjs").write_text(text.replace(js_live.ROOT_MARK, json.dumps(str(tmp_path))))
    calls = "const m = require(process.argv[1]); (async () => { const all = [];\n" \
            "for (const a of [[0], [1, { c: { d: { e: 5 } } }, 7], [2, { c: { d: { e: 6 } } }], [3]]) {\n" \
            "let r; try { r = await m.f(...a); } catch (e) { r = [e.name, e.message]; } all.push(r); } console.log(JSON.stringify(all)); })();"
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("NODE_")}, "LG_LIVE_OUT": str(tmp_path / "out")}
    got = [subprocess.run([node_diff.node(), "-e", calls, str(tmp_path / n)], capture_output=True, text=True, timeout=30, env=env) for n in ("old.cjs", "new.cjs")]
    assert got[0].stdout == got[1].stdout and '"elseif"' in got[0].stdout, got[1].stderr or got[1].stdout


# ---------------------------------------------------------------- live replay: empty functions, and the note

EMPTY = """interface Log { add(f: () => void): number }
export function total(log: Log): number {
  const n = log.add(() => {});
  log.add(function () {});
  return n + 1;
}
"""
EMPTY_TEST = """import test from "node:test";
import { total } from "../src/m.ts";
test("adds", () => { total({ add: (f) => { f(); return 2; } }); });
"""


def test_an_empty_nested_function_does_not_stop_live_replay(tmp_path, make_cfg):
    from test_js_live import check as live
    from runner import diff
    r = live(tmp_path, make_cfg, EMPTY, EMPTY.replace("n + 1", "n + 2"), EMPTY_TEST)["total"]
    assert r.status == diff.DIFFERENT and (r.differences[0]["before"], r.differences[0]["after"]) == ("returns 3", "returns 4"), r
    r = live(tmp_path / "same", make_cfg, EMPTY, EMPTY.replace("n + 1", "1 + n"), EMPTY_TEST)["total"]
    assert r.status == diff.DONE and r.live_compared == 1, r


def test_the_note_says_that_the_file_could_not_be_rewritten(tmp_path, make_cfg, monkeypatch):
    from test_js_live import check as live
    from runner import diff
    monkeypatch.setattr(js_live, "instrument", lambda *a: None)
    r = live(tmp_path, make_cfg, EMPTY, EMPTY.replace("n + 1", "1 + n"), EMPTY_TEST)["total"]
    assert r.status == diff.UNTESTED and "could not be put into the file" in diff.format_note([r]) and "tests could not be run" not in diff.format_note([r])


@pytest.mark.parametrize("old, new, lines", [
    ("  return n\n    * 2;", "  return n\n    * 3;", [3]),
    ("  return n > 1 ?\n    /* more */ n + 1 : 0;", "  return n > 1 ?\n    /* more */ n + 2 : 0;", [3]),
    ("  return `a\n  * one\n`;", "  return `a\n  * two\n`;", [3]),
    ("  return `a\n  /* one */\n`;", "  return `a\n  /* two */\n`;", [3]),
    ("  return `a\n    b`;", "  return `a\n  b`;", [3]),
    ("  return `a\n\nb`;", "  return `a\nb`;", [2]),
    ("  return `a`;", "  return `a\n\n  b`;", [2, 4]),
    ("  return [\n    n\n    , n];", "  return [\n    n\n    , , n];", [4]),
    ("  return [n\n    ,\n  ];", "  return [n\n    ,,\n  ];", [3]),
    ("  // one\n  return n;", "  // two\n  return n;", None),
    ("  /* one\n   * two\n   */\n  return n;", "  /* one\n   * three\n   */\n  return n;", None),
    ("  return n;", "  return (n as any);", [2]),
])
def test_a_changed_line_is_code_by_the_tree_not_by_how_it_begins(old, new, lines):
    from lang import typescript as T
    before, after = (f"export function f(n: number) {{\n{x}\n}}\n" for x in (old, new))
    got = T.changed_targets("src/m.ts", before, after, "typescript")
    assert [g for t in got for g in {ln for ln, _ in [*t.old_gate, *t.new_gate]}] == (lines or []), got


@pytest.mark.parametrize("old, new, same", [
    ("  return () => {\n  };", "  return () => {\n  }", True), ("  return [\n    n\n  ];", "  return [\n    n,\n  ];", True),
    ("  g(n);", "  g(\n    n,\n  )", True), ("  const { a, } = g(n)\n  return a", "  const { a } = g(n);\n  return a;", True),
    ("  return g(n as string, n!);", "  return g(n, n as any);", True), ("  const h = (a?: number) => a;", "  const h = (a: any) => a;", True),
    ("  const h = (a = 1) => a;", "  const h = (a: any) => a;", False),
    ("  if (n) g(n);", "  if (n); g(n);", False), ("  return n;", "  return\n  n;", False), ("  return [n,];", "  return [n,,];", False),
    ("  return [,];", "  return [];", False), ("  for (g(n); n;) return 1;", "  for (; g(n); n) return 1;", False),
    ("  const a = n\n  ;[1].map(g)", "  const a = n\n  [1].map(g)", False), ("  while (n);", "  while (n) {}", False),
    ("  return class { static; x() {} };", "  return class { static\n x() {} };", False),
    ("  return class { a; x() {} };", "  return class { a\n x() {} };", True),
    ("  let a = n, b = 1;", "  let a = (n, b = 1);", False)])
def test_semicolons_and_trailing_commas_a_formatter_moves_are_no_change(old, new, same):
    from lang import typescript as T
    before, after = (f"declare function g(n: any): any;\nexport function f(n: any) {{\n{x}\n}}\n" for x in (old, new))
    got = [t.qualname for t in T.changed_targets("src/m.ts", before, after, "typescript")]
    assert got == ([] if same else ["f"])


def test_rows_of_a_text_can_be_verified_blank_ones_too(tmp_path):
    from lang import typescript as T
    for i, (old, new) in enumerate([("`a`", "`a\n\n  b`"), ("`a\n  b`", "`a\n\n  b`")]):
        old, new = (f"export function f(x: any) {{\n  const s = {t};\n  return x ? s.length > 0 : s;\n}}\n" for t in (old, new))
        t, = T.changed_targets("src/m.ts", old, new, "typescript")
        gates = [[ln for a, b in g for ln in range(a, b + 1)] for g in (t.old_gate, t.new_gate)]
        roots = [str(write_tree(tmp_path / f"{i}{side}", {"package.json": '{"type": "module"}', "src/m.ts": x})) for side, x in (("old", old), ("new", new))]
        r = node_diff.check(*roots, "src/m.ts", "f", [{"id": 0, "args": [1]}], *gates)
        assert r.status == "verified" and not r.unsure, (gates, r.reason)


def test_override_alone_makes_a_parameter_a_field():
    from lang import typescript as T
    text = "class A extends B {\n  constructor(%s) {\n    super();\n  }\n}\n"
    for old, new, n in (("override x: any", "x: any", 1), ("private override x: any", "private x: any", 0)):
        assert len(T.changed_targets("src/m.ts", text % old, text % new, "typescript")) == n


def test_an_edit_on_a_line_that_looks_like_a_comment_is_checked(tmp_path, make_cfg):
    from guardlib import engine
    from runner import diff
    old = "export function f(n: number) {\n  return n\n    * 2;\n}\n"
    files = {"package.json": '{"type": "module"}'}
    root = write_tree(tmp_path / "p", {**files, "src/m.ts": old.replace("* 2", "* 3")})
    cfg = make_cfg(root)
    base = write_tree(cfg.state_dir / "baseline", {**files, "src/m.ts": old})
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    targets = engine.targets_for(cfg, "src/m.ts", {"findings": []})
    assert [r.status for r in diff.run(cfg, str(base), str(root), targets)] == [diff.DIFFERENT]
