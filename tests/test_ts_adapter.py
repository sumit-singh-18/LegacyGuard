"""M5 step 2: the TypeScript/JavaScript adapter (lang/typescript.py): symbols, changed targets and gates, guard
chains, planted bugs, and the literal/grid inputs (runner/ts_inputs.py). Pure Python, no Node."""
import json

import pytest

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

import lang  # noqa: E402
from lang import typescript as T  # noqa: E402
from runner import ts_inputs  # noqa: E402

SRC = '''import { x } from "./x";
type Money = number;

export function fee(days: number, vip = false): Money {
  if (days > 5 && !vip) {
    return days * 2;
  }
  return 0;
}

export const late = async (n: number) => n + 1;

export class Account {
  balance = 0;
  @Log() charge(n: number): number {
    this.balance -= n;
    return this.balance;
  }
  get total() { return this.balance; }
  onEvent = (e: string) => { return e.length; };
  static make(): Account { return new Account(); }
}

function outer() {
  function inner() { return 1; }
  return inner;
}

export default function (a: string) { return a; }
'''


def names():
    return {s.qualname: s for s in T.extract(SRC)[0]}


def test_registered_by_extension():
    assert lang.for_path("a/b.ts").name == "typescript"
    assert lang.for_path("a/b.TSX").name == "tsx"
    assert lang.for_path("a/b.mjs").name == "javascript"
    assert lang.for_path("a/b.py").name == "python"


def test_symbols_and_params():
    n = names()
    for q in ("fee", "late", "Account", "Account.charge", "Account.total", "Account.onEvent", "Account.make",
              "outer", "outer.inner", "default"):
        assert q in n, q
    assert n["Account.charge"].kind == "method" and n["Account.charge"].decorators == ["Log()"]
    assert [(p["name"], p["annotation"], p["default"]) for p in n["fee"].params] == [
        ("days", "number", None), ("vip", None, "false")]
    js = {s.qualname for s in T.extract("function f(a, b = 1, ...c) { return a }\nconst g = x => x;", "javascript")[0]}
    assert js == {"f", "g"}


def test_changed_targets_gates_and_noise():
    new = SRC.replace("return days * 2;", "return days * 3;")
    (t,) = T.changed_targets("src/a.ts", SRC, new, "typescript")
    assert t.qualname == "fee" and t.old_gate == [[6, 6]] and t.new_gate == [[6, 6]]
    assert T.changed_targets("src/a.ts", SRC, SRC.replace("return 0;", "return 0; // none"), "typescript") == []
    assert T.changed_targets("src/a.ts", SRC, SRC.replace("  return 0;", "\n  return 0;"), "typescript") == []
    # a nested function's change belongs to its enclosing function
    nested = T.changed_targets("src/a.ts", SRC, SRC.replace("return 1; }", "return 2; }"), "typescript")
    assert [t.qualname for t in nested] == ["outer"]
    # an added line only: new gate, no old gate
    (added,) = T.changed_targets("src/a.ts", SRC, SRC.replace("    this.balance -= n;\n",
                                                              "    this.balance -= n;\n    this.balance -= 1;\n"),
                                 "typescript")
    assert added.qualname == "Account.charge" and added.old_gate == [] and added.new_gate == [[17, 17]]


def test_guard_chain_names_the_conditions():
    n = names()["fee"]
    (c,) = T.guard_chain(n.node_text, n.line_start, [[6, 6]])
    assert c["text"] == "line 6 only runs when `days > 5 && !vip` on line 5 is true."
    (e,) = T.guard_chain(n.node_text, n.line_start, [[8, 8]])
    assert "runs whenever" in e["text"]


def test_tree_sitter_mutants_keep_lines():
    ms = T.mutants(SRC, [5, 6], 8)
    assert {(m["from"], m["to"]) for m in ms} >= {(">", ">="), ("&&", "||"), ("*", "/")}
    assert all(m["source"].count("\n") == SRC.count("\n") for m in ms)
    assert ("!", "") in {(m["from"], m["to"]) for m in ms}


def test_literal_calls_and_grid(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.ts").write_text(SRC)
    (tmp_path / "src" / "use.test.ts").write_text(
        'fee(7, true);\nfee(-1);\nfee(x, 2);\nacct.charge(5);\nnew Account();\nfee(7, true);\nfee(undefined, [1, {"k": "v"}]);\n')
    assert ts_inputs.literal_calls(str(tmp_path), "fee") == [[7, True], [-1], [{"t": "undefined"}, [1, {"k": "v"}]]]
    assert ts_inputs.literal_calls(str(tmp_path), "charge") == [[5]]
    assert ts_inputs.literal_calls(str(tmp_path), "Account", constructor=True) == [[]]
    g = ts_inputs.grid([{"name": "n", "annotation": "number", "default": None, "optional": False},
                        {"name": "s", "annotation": "'a' | 'b'", "default": None, "optional": True}], [42], n=10)
    assert len(g) == 10 and any(r[0] == 42 for r in g) and any(r[0] == 43 for r in g)
    assert {r[1] if not isinstance(r[1], dict) else "undef" for r in g} <= {"a", "b", "undef"}
    assert ts_inputs.grid([{"name": "d", "annotation": "Unknown", "default": None, "optional": False}], []) == []


def test_interfaces_build_objects():
    ts_inputs.TYPES.clear()
    ts_inputs.TYPES.update(ts_inputs.object_types("interface Line { price: number; qty?: number }"))
    pool = ts_inputs._pool("Line[]", None, [])
    assert pool[0] == [] and isinstance(pool[1][0], dict) and "price" in pool[1][0]


def test_annotations_are_split_outside_brackets():
    ts_inputs.TYPES.clear()
    ts_inputs.CLASSES.clear()
    pool = lambda a: ts_inputs._pool(a, None, [])  # noqa: E731
    assert "a" in pool("string | number[]") and [0] in pool("string | number[]")
    assert all(v["t"] == "js_map" for v in pool("Map<string, number | null>"))
    assert all(v["t"] == "bigint" for v in pool("bigint"))
    assert pool("(x: number) => string")[0] == {"t": "js_fn"} and pool("Promise<number>") == []
    ts_inputs.TYPES.update(ts_inputs.object_types(
        "interface A extends B { x: number }\ninterface C { get(k: string): number }\ntype L = L[];\ntype K = 'p' | 'q';"))
    assert pool("A") == []  # its base is not known
    assert pool("C") == []  # a method: nothing to build
    assert pool("K") == ["p", "q"]
    pool("L")  # a type that names itself ends


def test_relative_imports_read_every_clause(tmp_path):
    (tmp_path / "x.ts").write_text("export const a = 1;")
    src = ('import d, { a as b, type T } from "./x";\nimport * as ns from "./x.js";\n'
           'import type { U } from "./x";\nexport { a } from "./x";\nimport z from "pkg";\n')
    got = [n for n, _ in ts_inputs.relative_imports(str(tmp_path), "y.ts", src)]
    assert got == [{"b": "a", "d": "default"}, {"ns": "*"}]
    assert len(ts_inputs.relative_imports(str(tmp_path), "y.ts", src, types=True)) == 4


def test_strings_from_tests_and_rest_parameters(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "a.test.ts").write_text(
        'import { join } from "../src/a";\ndescribe("x", () => { const t = { "//h/p": 1, \'it\\\'s\': "q\\"d" }; for (const k of t) join(k); });\n'
        'describe("other", () => { const u = "not this"; });\n')
    got = ts_inputs.test_strings(str(tmp_path), "join")
    assert {"//h/p", "it's", 'q"d'} <= set(got) and "not this" not in got
    rest = [{"name": "base", "annotation": "string", "default": None, "optional": False},
            {"name": "...input", "annotation": "string[]", "default": None, "optional": False}]
    ts_inputs.TEST_STRINGS.clear()
    assert {len(r) for r in ts_inputs.grid(rest, [])} == {1, 2, 3, 4}
    opts = [{"name": "{ strict }", "annotation": "{ strict: boolean }", "default": "{}", "optional": True}]
    assert len(ts_inputs.grid(opts, [])) > 1


def test_types_alone_are_not_an_edit():
    old = "export function f(a: string, b = 1): string {\n  const x = a as string;\n  return x!.trim();\n}\n"
    new = "export function f<T>(a?: string | T, b = 1): Out<T> {\n  const x = a as unknown as string;\n  return x.trim();\n}\n"
    assert T.changed_targets("a.ts", old, new, "typescript") == []
    (t,) = T.changed_targets("a.ts", old, new.replace(".trim()", ".trimEnd()"), "typescript")
    assert t.new_gate == [[3, 3]]
    p = "class A { constructor(x: number) {\n  g(x);\n} }"  # `private x` assigns a field: that is an edit
    assert T.changed_targets("a.ts", p, p.replace("x: number", "private x: number"), "typescript")


def test_strings_aim_at_the_edit():
    got = ts_inputs.edit_strings(["m(/([^/?]*)/)"], ["m(/([^/?#]*)/)"], ["//h.com/p", "a/b"])
    assert "//h.com/p#" in got and "#a/b" in got and got.index("//h.com/p#") < 8
    assert "A/B" in ts_inputs.edit_strings(["m(/x/)"], ["m(/x/i)"], ["a/b"])


def test_regex_samples_and_named_constants():
    assert any(s.startswith("/") and ":" in s for s in ts_inputs.regex_samples(r"\/(?=[A-Za-z]:)"))
    assert ts_inputs.regex_samples("(") == []
    src = 'const SLASH_RE = /\\//g;\nexport const N = 7;\nconst other = /z/;\n'
    assert ts_inputs.named_constants(src, "typescript", ["x.replace(SLASH_RE, N)"]) == [r"/\//g", "7"]


def test_related_rows_tables_and_tested_values(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "a.test.ts").write_text(
        'const tests = [{ base: "/api", input: "/api?x", out: "?" }, { base: "/b", out: 1 }];\n'
        "for (const t of tests) expect(cut(t.input, t.base)).toBe(t.out);\n")
    params = [{"name": "input", "annotation": "string", "default": None, "optional": False},
              {"name": "base", "annotation": "string", "default": None, "optional": False}]
    assert ts_inputs.table_rows(str(tmp_path), "cut", params) == [["/api?x", "/api"]]
    rows = ts_inputs.related_rows(params, ["/"])
    assert any(a != b and a.startswith(b) for a, b in rows) and any(a != b and b.startswith(a) for a, b in rows)
    assert ts_inputs.related_rows(params[:1], []) == []
    got = ts_inputs.edit_values("val", ["if (typeof val === 'boolean' || val !== 0) {"])
    assert [json.dumps(v) for v in got] == ["true", "false", '"a"', "1", "0"]
    assert ts_inputs._pool("Record<string, string | string[]>", None, [])[0] == {}
    assert any([] in o.values() for o in ts_inputs._pool("Record<string, string | string[]>", None, []))


def test_readers_of_a_changed_constant_are_targets():
    old = ('const RE = /^a/;\nexport const ALL = [RE];\nconst f0 = () => 1;\n'
           'export function f(s: string) {\n  const y = 1;\n  return RE.test(s);\n}\n'
           'export function g(s: string) {\n  return ALL.some((r) => r.test(s));\n}\nexport function h() { return 2; }\n')
    got = T.changed_targets("a.ts", old, old.replace("/^a/", "/^a/i"), "typescript")
    assert [(t.qualname, t.old_gate, t.new_gate) for t in got] == [("f", [[6, 6]], [[6, 6]]), ("g", [[9, 9]], [[9, 9]])]
    assert got[0].code_hash != T.changed_targets("a.ts", old, old.replace("/^a/", "/^b/"), "typescript")[0].code_hash
    assert T.changed_targets("a.ts", old, old.replace("/^a/;", "/^a/ as RegExp; // note"), "typescript") == []


SHADOWED = """var K = 5;
var B = (function () {
  function B(n) { this.n = n; }
  B.prototype.go = function (x) { return x + this.n; };
  return B;
}());
%s
"""


@pytest.mark.parametrize("code, reads", [
    ("function f() { return K; }", True),
    ("function f() { return { K }; }", True),
    ("function f(x = K) { return x; }", True),
    ("function f() { if (1) { let K = 3; } return K; }", True),
    ("function f() { const g = (K) => K; return g(K); }", True),
    ("function f(x = K) { if (x > 100) { var K = 2; g(K); } return x; }", True),
    ("function f({ a = K } = {}) { var K = 2; return a; }", True),
    ("function f(g = () => K) { for (var K of [1]) g(); return g(); }", True),
    ("function f() { return { [K](K) { return K; } }; }", True),
    ("function f() { return { [K]() { var K = 1; return K; } }; }", True),
    ("function f() { class C { static { for (var K of [1]) g(K); } } return [C, K]; }", True),
    ("function f(K) { return K + 1; }", False),
    ("function f(K, x = K) { return x; }", False),
    ("function f() { class C { static { for (var K of [1]) g(K); } } return C; }", False),
    ("function f({ a: [K] }) { return K; }", False),
    ("function f() { if (1) { var K = 2; } return K; }", False),
    ("function f() { for (const K of [1]) return K; }", False),
    ("function f() { try { g(); } catch (K) { return K; } }", False),
    ("function f() { return [1].map(K => K); }", False),
    ("function f(o) { return o.K + ({ K: 1 }).K; }", False),
])
def test_a_local_of_the_same_name_is_no_module_constant(code, reads):
    before = SHADOWED % code
    after = before.replace("K = 5", "K = 6").replace("x + this.n", "x - this.n")
    got = {t.qualname for t in T.changed_targets("a.js", before, after, "javascript")}
    # The class compiled to a function: its inner function was taken for a reader of the changed variable around it, and
    # an edit in a method passed when the constructor had run.
    assert got == ({"f"} if reads else set())
