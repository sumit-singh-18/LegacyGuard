"""A changed line counts as run only when it did (runner/js_reach.py): V8's counts take the lines behind a call that threw for run."""
import json
import os
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

from conftest import write_tree  # noqa: E402
from guardlib import ledger  # noqa: E402
from runner import js_live, js_reach, node_diff  # noqa: E402

COMPILER = Path(os.environ.get("LEGACYGUARD_TEST_JS") or "/nonexistent") / "node_modules" / "typescript"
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
    "a later link without arguments": (H + "  return x\n    ?.trim()\n    .at();\n}\n", 4, "at()", "at(undefined)", [[None]], "ab"),
    "an optional call on its own line": (H + "  return x?.at\n    ?.(1);\n}\n", 3, "1", "+1", [[None]], "ab"),
    **{f"the right side of {op}": (H + f"  let z = x;\n  z {op} {{\n    a: () => 1,\n  }};\n  return typeof z;\n}}\n", 4, "() => 1", "() => 2", *seen)
       for op, seen in (("??=", ([[1]], None)), ("||=", ([[1]], None)), ("&&=", ([[None]], 1)))},
    "a text on the right side of ??=": (H + "  let z = x;\n  z ??= `1\n    2`;\n  return z.length;\n}\n", 4, "2`", "3`", [["a"]], None),
    "a function on the right side of ??=": (H + "  let z = x;\n  z ??=\n    class { static a = 1; };\n  return z.name;\n}\n", 4, "1", "2", [[1]], None),
    "a default in an array pattern": (H + "  const [\n    a =\n      -1,\n  ] = x;\n  return a;\n}\n", 4, "-1", "-1.0", [[[5]]], []),
    "a default in an object pattern": (H + "  const {\n    length =\n      Number(1),\n  } = x;\n  return length;\n}\n", 4, "1", "+1", [["ab"]], 7),
    "a name with its default": (H + "  const {\n    length = 1,\n  } = x;\n  return length;\n}\n", 3, "1", "+1", [["ab"]], 7),
    "a renamed one": (H + "  const {\n    length: n = 1,\n  } = x;\n  return n;\n}\n", 3, "1", "+1", [["ab"]], 7),
    "one behind the bracket of its pattern": (H + "  const\n    { length = 1 } = x;\n  return length;\n}\n", 3, "1", "+1", [["ab"]], 7),
    "a line of a parameter's default": ("export function f(x: any, y = {\n  retries: 3,\n}) {\n  return x === y;\n}\n", 2, "3", "+3", [[1, 2], [1, 1]], 1),
    "the same in a call": ("export function f(x: any, y = Math.max(\n  2,\n)) {\n  return y;\n}\n", 2, "2", "+2", [[1, 2]], 1),
    "a parameter with its default": ("export function f(x: any,\n  y: any = 1,\n) {\n  return y;\n}\n", 2, "1", "+1", [[1, 2]], 1),
    "a function as the default": ("export function f(x: any,\n  y: any = () => 1,\n) {\n  return y.name;\n}\n", 2, "=> 1", "=> 2", [[1, 2]], 1),
    "a method behind && and before a type assertion": (H + "  const o = { v: 5, m(k: any) { return this.v + k; } };\n  return x &&\n    o.m!(1);\n}\n", 4, "1", "+1", [[0]], 1),
    "an operator at the start of a line of an arrow function": (H + "  const g = (a: any) =>\n    a\n    || 1 + 2;\n  return g(x);\n}\n", 4, "1 + 2", "2 + 1", [[5]], 0),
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


def test_a_name_of_a_const_enum_on_its_own_line_is_not_computed():
    text = "const enum E { B }\nexport function f(x: any) {\n  const a = E\n    .B;\n  x\n    .b();\n  x\n    .c = a;\n  return y && x\n    .m!(E\n    .B.toFixed());\n}\n"
    code = js_reach.mark(text, "typescript", [4, 6, 8, 10, 11])[0]
    assert "(__lg_r$(4), E\n    .B)" in code and '[(__lg_r$(6), "b")]()' in code and '[(__lg_r$(8), "c")] = a' in code, code
    assert "y && (__lg_r$(10), x)\n    .m!(" in code and "(__lg_r$(11), E\n    .B).toFixed()" in code, code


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


# ---------------------------------------------------------------- live replay: the same lines, on the project's own calls

CAUGHT = "  let n = 0;\n  try {\n    n = Math.max(\n      x.size(),\n      1 + 2,\n    );\n  } catch {}\n  return n;\n}\n"
OWN = "js:{ size: () => 1, a: () => 1 }"
ONLY_LIVE = {
    "a throw before the line": (H + CAUGHT, 6, "1 + 2", "2 + 1", [[1]], OWN),
    "a call without arguments that is left out": (H + "  return x?.a\n    ?.() || undefined;\n}\n", 3, "undefined", "void 0", [[None]], OWN),
    "a call without arguments of what may be missing": (H + "  return x.a\n    ?.() || undefined;\n}\n", 3, "undefined", "void 0", [["ab"]], OWN),
    "a name with its default beside another": ("export function f(x: any, {\n  a = 1,\n  b = 2,\n}: any = {}) {\n  return a + b;\n}\n", 3, "2", "+2",
                                               [[1, {"b": 1}]], 1),
}
# A function that starts on the changed line has to be called itself, and these calls do not do that.
NOT_CALLED = {k for k in SKIPPED if "() =>" in SKIPPED[k][0].split("\n")[SKIPPED[k][1] - 1]}


def together(cases, calls):
    """The cases as functions f0, f1, ... of one file: (old text, new text, [a call of each with its arguments])."""
    olds, news, made = [], [], []
    for i, (old, line, a, b, skip, enter) in enumerate(cases.values()):
        old = old.replace("function f(", f"function f{i}(")
        rows = old.split("\n")
        assert a in rows[line - 1]
        rows[line - 1] = b.join(rows[line - 1].rsplit(a, 1))
        olds.append(old)
        news.append("\n".join(rows))
        made += [f"m.f{i}({', '.join(x[3:] if str(x).startswith('js:') else json.dumps(x) for x in args)})"
                 for args in ([*skip, *skip] if calls == "skip" else [*skip, [enter]])]
    return "".join(olds), "".join(news), made


def live_only(tmp_path, make_cfg, monkeypatch, old, new, calls):
    """The results of live replay alone; the project's one test makes `calls`."""
    from test_js_live import check as whole
    monkeypatch.setattr(node_diff, "check", lambda *a, **k: node_diff.NodeResult("untested"))
    monkeypatch.setattr("runner.diff.MAX_FUNCTIONS", 99)
    body = "\n".join(f"try {{ {c}; }} catch {{}}" for c in calls)
    tests = f'import test from "node:test";\nimport * as m from "../src/m.ts";\ntest("calls", async () => {{\n{body}\n}});\n'
    return whole(tmp_path, make_cfg, old, new, tests, live={"timeout_s": 60}, timeout_s=90)


def judged(got, status):
    from runner import diff
    assert not {k: r.live_note or r.reason for k, r in got.items() if not r.live_compared}
    return {k: (r.status, r.reason) for k, r in got.items() if r.status != status} if status == diff.UNTESTED else \
        {k: (r.status, r.reason, r.reach_note) for k, r in got.items() if r.status != status or r.reach_note}


def test_live_replay_counts_a_part_that_was_left_out_only_when_it_was_entered(tmp_path, make_cfg, monkeypatch):
    from runner import diff
    cases = {**SKIPPED, **ONLY_LIVE}
    got = live_only(tmp_path / "skip", make_cfg, monkeypatch, *together(cases, "skip"))
    got = {k: got[f"f{i}"] for i, k in enumerate(cases)}
    assert judged(got, diff.UNTESTED) == {} and all("never ran" in r.reason for r in got.values())
    cases = {k: v for k, v in cases.items() if k not in NOT_CALLED}
    got = live_only(tmp_path / "enter", make_cfg, monkeypatch, *together(cases, "enter"))
    assert judged({k: got[f"f{i}"] for i, k in enumerate(cases)}, diff.DONE) == {}


@pytest.mark.skipif(not COMPILER.is_dir(), reason="no typescript package in LEGACYGUARD_TEST_JS")
def test_the_reports_mean_the_same_whatever_target_the_compiler_has(tmp_path):
    from test_js_live import _node, _recorded
    cases = {**SKIPPED, **ONLY_LIVE}
    old, _, _ = together(cases, "skip")
    calls = {how: together(cases, how)[2] for how in ("skip", "enter")}
    names = [f"f{i}" for i in range(len(cases))]
    (tmp_path / "old.ts").write_text(old)
    (tmp_path / "new.ts").write_text(_recorded(old, "typescript", names).replace(js_live.ROOT_MARK, json.dumps(str(tmp_path))))
    starts = [i for i, s in enumerate(old.split("\n")) if s.startswith("export function f")]
    seen = {}
    for target in ("ES5", "ES2015", "ESNext"):
        for how, made in calls.items():
            out = tmp_path / f"{target}-{how}.jsonl"
            tries = ", ".join(f"() => {c}" for c in made)
            got = json.loads(_node(f"""import ts from "{(COMPILER / 'lib/typescript.js').as_uri()}"; import fs from "node:fs"; import {{ createRequire }} from "node:module";
                const compilerOptions = {{ target: ts.ScriptTarget.{target}, module: ts.ModuleKind.CommonJS }}, all = [];
                for (const n of ["old", "new"]) {{
                  fs.writeFileSync(`{tmp_path}/{target}-${{n}}.cjs`, ts.transpileModule(fs.readFileSync(`{tmp_path}/${{n}}.ts`, "utf8"), {{ compilerOptions }}).outputText);
                  const m = createRequire("{tmp_path}/x.js")(`./{target}-${{n}}.cjs`);
                  all.push([{tries}].map((f) => {{ try {{ const v = f(); return typeof v + JSON.stringify(v) + v?.name; }} catch (e) {{ return e.name; }} }}));
                }}
                console.log(JSON.stringify(all));""", out=out))
            assert got[0] == got[1], (target, how)
            ran = js_live._records(str(out), [], str(tmp_path))
            seen[target, how] = {n: sorted({int(k.split("|")[0]) - at for r in ran[f"{n}|"].values() for k in r["lines"]}) for n, at in zip(names, starts)}
    assert seen["ES5", "skip"] == seen["ES2015", "skip"] == seen["ESNext", "skip"] and seen["ES5", "enter"] == seen["ES2015", "enter"] == seen["ESNext", "enter"]
    assert [k for (k, c), n in zip(cases.items(), names) if c[1] in seen["ES5", "skip"][n] and k not in NOT_CALLED] == []
    assert [k for (k, c), n in zip(cases.items(), names) if c[1] not in seen["ES5", "enter"][n] and k not in NOT_CALLED] == []


def test_a_name_the_changed_lines_newly_read_is_read_only_where_it_has_a_value(tmp_path, make_cfg, monkeypatch):
    from runner import diff
    old = """export function f(x: any, y: any = {
  n: 3,
}, o: any = 2, k: any = 1) {
  const c =
    x.a;
  for (const k of
    [x.b]) c.push(k);
  return c;
}
"""
    new = old.replace("n: 3", "n: +3").replace("    x.a;", "    o && k && x.a;").replace("[x.b]", "[(x).b]")
    units, _ = js_live.read_units(new, "typescript", "f", 1, [2, 5, 7])
    assert js_live.newly_read(units, new, "typescript", [2, 5, 7], old, "typescript", [2, 5, 7]) == {"o"}
    r = live_only(tmp_path, make_cfg, monkeypatch, old, new, ["m.f({ a: [1], b: 2 })", "m.f({ a: [], b: 1 }, 1, 3)"])["f"]
    assert r.status == diff.DONE and r.live_compared == 2 and not r.reach_note, r
    # Never given a value: the lines ran, but what the edit added did not take part.
    one = "export const f = (x: any, o?: any) => (y: any) => {\n  return [\n    x,\n  ];\n};\n"
    r = live_only(tmp_path / "held", make_cfg, monkeypatch, one, one.replace("    x,", "    o?.z ?? x,"), ["m.f(1)(2)"])["f"]
    assert r.status == diff.UNTESTED and "`o`, which was undefined" in r.reason, r


@pytest.mark.parametrize("head", ["export function f(", "export const f = ("])
def test_a_call_that_ends_in_its_default_values_leaves_no_report_to_the_next(tmp_path, make_cfg, monkeypatch, head):
    from runner import diff
    old = head + "x: any, y: any = {\n  n: 3,\n}, z: any = x.q.r)" + (" =>" if "const" in head else "") + " {\n  return [y.n, z];\n}\n"
    new = old.replace("n: 3", "n: +3")
    r = live_only(tmp_path, make_cfg, monkeypatch, old, new, ["m.f({})", "m.f({ q: { r: 1 } }, { n: 1 })"])["f"]
    assert r.status == diff.UNTESTED and r.live_compared == 1 and "new line 2" in r.reason, r
    assert ("const" in head) == (node_diff.LOOSE_NOTE in r.reason), r
    r = live_only(tmp_path / "safe", make_cfg, monkeypatch, old.replace("x.q.r", "1"), new.replace("x.q.r", "1"), ["m.f({})"])["f"]
    assert r.status == diff.DONE and not r.reach_note, r


DEFAULT = {
    "a member of an argument": ("(\n  x: any,\n  t: any = x.a,\n) => t", 3, "x.a", "(x).a || x.a", "{ a: 1 }", "{ a: 1 }, 5"),
    "a call": ("(\n  x: any,\n  t: any = G(),\n) => t", 3, "G()", "G(1)", "1", "1, 5"),
    "an async function": ("async function (\n  x: any,\n  { t = D.t, u = 1 }: any = {},\n) {\n  return [t, u];\n}", 3, "D.t", "D.t || D.t", "1", None),
    "an async arrow function": ("async ({\n  a = D.t,\n  b = 2,\n}: any = {}) => a + b", 2, "D.t", "D.t || D.t", "", "{ a: 3 }"),
    "a pattern with a default from elsewhere": ("({\n  a = D.t,\n  b = 2,\n}: any = D.o) => a + b", 2, "D.t", "D.t || D.t", "", "{ a: 3 }"),
    "a line inside the value": ("(\n  x: any,\n  t: any = Math.max(\n    2,\n  ),\n) => t", 4, "2", "+2", "1", "1, 5"),
    "a side of the value": ("(\n  x: any,\n  t: any = x.a\n    ? x.b()\n    : 7,\n) => t", 4, "x.b()", "(x).b(1)", "{ a: 1, b: () => 3 }", "{}"),
    "a function as the value": ("(\n  x: any,\n  t: any = () => D.t,\n) => t.name", 3, "=> D.t", "=> D.t || 0", None, "1, { name: 't' }"),
    "a nested arrow function": ("(x: any) => {\n  const h = ({\n    a = x.d,\n    b,\n  }: any) => [a, b];\n  return h(x.o);\n}", 3, "x.d", "x.d || x.d", "{ d: 1, o: {} }", "{ d: 1, o: { a: 2 } }"),
}


def test_a_default_value_of_a_function_without_its_own_arguments_counts_when_it_was_evaluated(tmp_path, make_cfg, monkeypatch):
    from runner import diff
    top = "const D: any = { t: 4, o: {} };\nconst G = (n?: number) => 3;\n"
    texts = []
    for side in (0, 1):
        texts.append(top)
        for i, (text, line, a, b, *_) in enumerate(DEFAULT.values()):
            rows = text.split("\n")
            assert a in rows[line - 1]
            rows[line - 1] = rows[line - 1].replace(a, b) if side else rows[line - 1]
            texts[side] += f"export const f{i} = " + "\n".join(rows) + ";\n"
    for column, status in ((4, diff.DONE), (5, diff.UNTESTED)):
        some = {k: (i, d[column]) for i, (k, d) in enumerate(DEFAULT.items()) if d[column] is not None}
        got = live_only(tmp_path / str(column), make_cfg, monkeypatch, *texts, [f"await m.f{i}({args})" for i, args in some.values()])
        assert {k: (r.status, r.reason, r.reach_note) for k, (i, _) in some.items() if (r := got[f"f{i}"]).status != status or r.reach_note or not r.live_compared} == {}


@pytest.mark.parametrize("old, a, b, calls", [
    ("(x: any, y: any = x.a\n  ? x.b()\n  : x.c) => y", "x.b()", "(x).b(1)", ["{ a: 1 }", "{ c: 1 }", "{}, 2"]),
    ("({\n  a = 1,\n}: any, b: any = b + 1) => a", "1,", "+1,", ["{}", "{ a: 3 }, 2", "{ a: 4 }, 2"])])  # `b` read before it is there
def test_a_default_value_that_threw_leaves_no_report_to_a_later_one(tmp_path, make_cfg, monkeypatch, old, a, b, calls):
    from runner import diff
    old = f"export const f = {old};\n"
    r = live_only(tmp_path, make_cfg, monkeypatch, old, old.replace(a, b), [f"m.f({c})" for c in calls])["f"]
    assert r.status == diff.UNTESTED and r.live_compared == 2, r


def test_live_replay_says_when_a_line_was_followed_only_roughly(tmp_path, make_cfg, monkeypatch):
    from runner import diff
    old = "export function f(x: any) {\n  class Q {\n    a;\n    b = x;\n  }\n  return Object.keys(new Q()).length;\n}\n"
    r = live_only(tmp_path, make_cfg, monkeypatch, old, old.replace("a;", "c;"), ["m.f(1)"])["f"]
    assert r.status == diff.DONE and node_diff.LOOSE_NOTE in diff.format_note([r]), r


def test_a_file_whose_places_take_too_long_is_replayed_with_every_line_loose(tmp_path, make_cfg, monkeypatch):
    from runner import diff
    monkeypatch.setattr(js_reach, "MARK_S", -1)
    old = "export function f(x: any) {\n  if (!x) return 0;\n  return x\n    .size()\n    .toFixed(1 + 2);\n}\n"
    new = old.replace("1 + 2", "2 + 1")
    r = live_only(tmp_path, make_cfg, monkeypatch, old, new, ["m.f(0)", "m.f({})"])["f"]
    assert r.status == diff.UNTESTED and "never ran" in r.reason and r.live_compared == 2, r
    r = live_only(tmp_path / "returned", make_cfg, monkeypatch, old, new, ["m.f({ size: () => 2 })"])["f"]
    assert r.status == diff.DONE and node_diff.LOOSE_NOTE in diff.format_note([r]), r


MOVED = {
    "a method on its own line": ("  return x\n    .size();\n", "  return x.size();\n", "{ size: () => 1 }", "{}"),
    "a method of a method": ("  return x\n    ?.a\n    .size(1);\n", "  return x?.a.size(1);\n", "{ a: { size: () => 1 } }", "{ a: {} }"),
    "a message in a result": ("  try {\n    return x\n      .size(\"a\");\n  } catch (e: any) {\n    return e.message;\n  }\n",
                              "  try {\n    return x.size(\"a\");\n  } catch (e: any) {\n    return e.message;\n  }\n", "{ size: () => 1 }", "{}"),
    "a value that is unpacked": ("  const [a] =\n    x.a;\n  return a;\n", "  const [a] = x.a;\n  return a;\n", "{ a: [1] }", "{ a: {} }"),
    "a value that is gone through": ("  for (const a of\n    x.a) return a;\n", "  for (const a of x.a) return a;\n", "{ a: [1] }", "{ a: {} }"),
}


def test_the_engines_errors_do_not_show_where_a_report_stands(tmp_path, make_cfg, monkeypatch):
    from runner import diff
    old, new = ("".join(f"export function f{i}(x: any) {{\n  const k = {side};\n{m[side]}}}\n" for i, m in enumerate(MOVED.values())) for side in (0, 1))
    calls = [f"m.f{i}({m[k]})" for i, m in enumerate(MOVED.values()) for k in (2, 3)]
    got = live_only(tmp_path, make_cfg, monkeypatch, old, new, calls)
    assert {k: r.differences for k, r in zip(MOVED, got.values()) if r.status != diff.DONE or r.live_compared != 2} == {}
    keys = 'Error: x[(__lg_r$(...) , \\"a\\")]?.[(__lg_r$(...) , __lg_r$(...) , \\"b\\")][[(__lg_p$(...) , f(...)[1]),__lg_r$(...)][0]] is odd'
    assert js_live._unmarked(keys) == "Error: x.a?.b[f(...)[1]] is odd"


# Errors two versions word differently: (old text, new text, the calls, the status).
WORDED = {
    "a text of the project's own": ("if (x) throw new TypeError('first value is not iterable');", "if (x) throw new TypeError('Expected list: value is not iterable');", "different"),
    "a template of the project's own": ("if (x) throw new TypeError(`${y} is not iterable`);", "if (x) throw new TypeError(`${y}, that is not iterable`);", "different"),
    "another method": ("x?._a();", "x?._b();", "different"),
    "a name like one of the compiler's": ("if (x) throw new TypeError('_a is not a function');", "if (x) throw new TypeError('_b is not a function');", "untested"),
    "another such name": ("if (x) throw new TypeError('_this is not a function');", "if (x) throw new TypeError('this is not a function');", "untested"),
}


def test_an_error_in_other_words_never_counts_as_the_same(tmp_path, make_cfg, monkeypatch):
    old, new = ("".join(f"export function f{i}(x: any, y: any) {{\n  {w[side]}\n  return 1;\n}}\n" for i, w in enumerate(WORDED.values())) for side in (0, 1))
    calls = [c for i in range(len(WORDED)) for c in (f"m.f{i}({{}}, 5)", f"m.f{i}(null, 5)")]
    got = live_only(tmp_path, make_cfg, monkeypatch, old, new, calls)
    assert {k: r.status for k, r in zip(WORDED, got.values())} == {k: w[2] for k, w in WORDED.items()}, got
    assert "in words" in got["f3"].reason


@pytest.mark.parametrize("a, b, same", [
    ("O.a is not a function", "_a.a is not a function", True), ("O.a is not a function", "_a.b is not a function", False),
    ("y(...) is not a function", "y.apply(...) is not a function", True), ("x.a is not a function", "y.a is not a function", False),
    ("x.n is not a function", "Cannot read properties of undefined (reading 'apply')", True),
    ("_a.call(...).n is not a function", "_a.call.apply(...).n is not a function", True),
    ("x is not iterable", "object is not iterable (cannot read property Symbol(Symbol.iterator))", True), ("x is not iterable", "y is not iterable", False),
    ("q is not iterable", "q is not a function or its return value is not iterable", True), ("_a", "_b", False)])
def test_what_only_the_engine_and_the_compiler_word(a, b, same):
    assert js_live._only_words({"v": [a, 1]}, {"v": [b, 1]}) == js_live._only_words({"v": [b, 1]}, {"v": [a, 1]}) == same
    assert not js_live._only_words({"v": [a, 1]}, {"v": [b, 2]})


def reports_stay_in_messages(monkeypatch):
    """The recorder no longer gives the project the engine's own text (tests/test_js_messages.py): what the check does with a
    report that is left in a text."""
    tail, there = js_live._tail(), "if (!isError?.(e)) return;"
    assert there in tail
    monkeypatch.setattr(js_live, "_tail", lambda: tail.replace(there, "return;"))


def test_a_message_the_project_cuts_is_no_evidence_and_stops_nothing(tmp_path, make_cfg, monkeypatch):
    from runner import diff
    reports_stay_in_messages(monkeypatch)
    caught = "  try {{\n{}  }} catch (e: any) {{\n    return {};\n  }}\n"
    unpack = ("    const { q } = x.u;\n    return q;\n", "    const { q } =\n      (x.u);\n    return q;\n")
    call = ("    return x.foo(1);\n", "    return x\n      .foo((1));\n")
    forms = [(unpack, "[e.message.slice(0, 53), { a: 1 }]"), (call, "[e.message.slice(0, 14)]"), (call, "e.message.split(' ')"), (call, "e.message.toUpperCase()"),
             (call, "[e.message.slice(0, 5)]"), (call, "e.message.slice(0, 16)"), (call, "'bad: ' + e.message"), (call, "e.stack.split('\\n')[0]")]
    old, new = ("".join(f"export function f{i}(x: any) {{\n{caught.format(edit[side], what)}}}\n" for i, (edit, what) in enumerate(forms))
                + f"export function last(x: any) {{\n  return x + {side + 1};\n}}\n" for side in (0, 1))
    got = live_only(tmp_path, make_cfg, monkeypatch, old, new, [*(f"m.f{i}({{}})" for i in range(len(forms))), "m.last(1)"])
    assert got["last"].status == diff.DIFFERENT and got["last"].live_compared == 1, got["last"]
    assert [got[f"f{i}"].status for i in range(len(forms))] == [diff.UNTESTED] * 6 + [diff.DONE] * 2, got
    assert "at most in words" in got["f2"].reason


# (the cut message, what stands beside it before and after the edit, the status): another call shows no difference and runs every line.
@pytest.mark.parametrize("cut, values, status", [
    ("e.message.slice(0, 20)", ("x.k * 2", "x.k * 2"), "untested"), ("e.message.slice(0, 20)", ("x.k * 2", "x.k + 2"), "different"),
    ("e.message.split(' ')", ("x.k * 2", "x.k + 2"), "different"), ("e.message.toUpperCase()", ("x.k * 2", "x.k * 2"), "untested"),
    ("e.message.slice(0, 3)", ("x.k * 2", "x.k * 2"), "untested"), ("'a[m$(...)'", ("x.k * 2", "x.k + 2"), "different")])
def test_a_cut_message_hides_no_other_difference(tmp_path, make_cfg, monkeypatch, cut, values, status):
    reports_stay_in_messages(monkeypatch)
    old, new = (f"export function f(x: any) {{\n  let note: any = '';\n  try {{\n    x\n      .{name}(1);\n  }} catch (e: any) {{ note = {cut}; }}\n"
                f"  return {{ note, total: {value} }};\n}}\n" for name, value in zip(("foo", "bar"), values))
    got = live_only(tmp_path, make_cfg, monkeypatch, old, new, ["m.f({ k: 2, foo() {}, bar() {} })", "m.f({ k: 3 })"])["f"]
    assert got.status == status, got
    if status == "different" and "message" in cut:
        assert "9" in got.differences[0]["before"] or "6" in got.differences[0]["before"]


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
