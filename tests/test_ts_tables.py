"""M5: an edit that changes only entries of a table outside the function (`new Map([["tr", new Set(["th"])]])`, an object
literal, an array): the changed entries become inputs of the functions that read it, and a pass needs an input that
names one of them."""
from __future__ import annotations

import json
import time

import pytest

from conftest import write_tree
from guardlib import baseline, engine
from lang import ts_tables
from runner import diff, node_diff, ts_inputs

node_only = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"),
                               reason="node with TypeScript type stripping not installed")


@pytest.fixture
def run(tmp_path, make_cfg):
    def go(before: dict, after: dict, rel: str = "src/a.ts", live: bool | dict = False):
        root = write_tree(tmp_path / "p", {**before, **after})
        cfg = make_cfg(root, behavioral_diff={"mutants": 2, "live": live if isinstance(live, dict) else {"enabled": live}})
        write_tree(baseline.baseline_dir(cfg), before)
        targets = engine.targets_for(cfg, rel, {"findings": []})
        results = node_diff.run_targets(cfg, str(baseline.baseline_dir(cfg)), str(root), targets)
        return {r.qualname: r for r in results}
    return go


def edit(source: str, *pairs) -> tuple[dict, dict]:
    new = source
    for old, repl in pairs:
        assert old in new, old
        new = new.replace(old, repl)
    return {"src/a.ts": source}, {"src/a.ts": new}


def entries(before: str, after: str, name: str = "f") -> list:
    """[(constant, what is shown, what an input must name)] for one function."""
    rows = [t for t in ts_changed(before, after) if t.qualname == name]
    return [(e["constant"], e["show"], e["need"]) for t in rows for e in t.tables]


def ts_changed(before: str, after: str) -> list:
    from lang import typescript
    return typescript.changed_targets("src/a.ts", before, after, "typescript")


# ---------------------------------------------------------------- which entries changed

READ = "export function f(x: string) { return X.has(x); }\n"


@pytest.mark.parametrize("before, after, want", [
    ('new Set(["a", "b"])', 'new Set(["a", "b", "c"])', [("`c`", ["c"])]),
    ('new Set(["a", "b"])', 'new Set(["a"])', [("`b`", ["b"])]),
    ('new Map([["a", 1], ["b", 2]])', 'new Map([["a", 1], ["b", 3]])', [("`b`", ["b"])]),
    ('new Map([["a", P], ["b", P]])', 'new Map([["a", P], ["b", new Set(["p", "q"])]])', [("`b` with `q`", ["b", "q"])]),
    ('new Map([["a", P]])', 'new Map([["a", P], ["b", P]])', [("`b` with `p`", ["b", "p"])]),
    ('new Map(Object.entries({ a: 1 }))', 'new Map(Object.entries({ a: 1, b: 1 }))', [("`b`", ["b"])]),
    ('new Set("a b".split(" "))', 'new Set("a b c".split(" "))', [("`c`", ["c"])]),
    ('new Set([...L, "z"])', 'new Set([...L, "z", "y"])', [("`y`", ["y"])]),
    ('new Set([Kind.A])', 'new Set([Kind.A, Kind.B])', [("`beta`", ["beta"])]),
    # the same entries: another order, another way to write them, comments, another container
    ('new Map([["a", 1], ["b", P]])', 'new Map([\n  ["b", new Set(["p"])], // why\n  ["a", 1],\n])', []),
    ('new Set(["a", "b"])', "new Set(['b', /* x */ 'a',])", []),
    ("{ a: (n) => n }", "{ a: n => n }", []),
    ("{ a: (n: number) => { return n; } }", "{ a: (n) => { return n } }", []),
    ("{ a: () => 'q', b: 1 }", '{ a: () => "q", b: 1 }', []),
    ("{ a: Math.max(1, 2) }", "{ a: Math.max(1, 2,) }", []),
    ("{ a: \"it's\" }", "{ a: 'it\\'s' }", []),
    ("[\"\\u00e9\", 'a\\n']", "['\\xe9', `a\\n`]", []),
    ("{ a: 2, b: 1000, c: 255, d: 0.5 }", "{ a: 2.0, b: 1e3, c: 0xff, d: .5 }", []),
    ('[{ id: "a", v: 1 }]', '[{ v: 1, id: "a" }]', []),
    # and these are changes
    ("{ a: (n) => n + 1 }", "{ a: (n) => n + 2 }", [("`a`", ["a"])]),
    ("{ a: () => { return 1 } }", "{ a: () => { return; 1 } }", [("`a`", ["a"])]),
    ("{ a: (n) => n }", "{ a: async (n) => n }", [("`a`", ["a"])]),
    ("{ a: g([1, , 2]) }", "{ a: g([1, 2]) }", [("`a`", ["a"])]),
    ("{ a: () => { for (;1;) q() } }", "{ a: () => { for (;;1) q() } }", [("`a`", ["a"])]),
    ('new Set([1])', 'new Set(["1"])', [("`1`", [1]), ("`1`", ["1"])]),
    ('{ a: 1 }', '{ a: 1, "": 2, "b`\\n": 3 }', [('""', [""]), ('"b`\\n"', ["b`\n"])]),
])
def test_changed_entries(before, after, want):
    head = 'enum Kind { A = "alpha", B = "beta" }\nconst P = new Set(["p"]);\nconst L = ["l"];\n'
    got = entries(f"{head}const X = {before};\n{READ}", f"{head}const X = {after};\n{READ}")
    assert [(show, need) for _, show, need in got] == want


def test_a_map_key_keeps_its_type_and_the_key_of_an_object_has_none():
    read = "export function f(x: any) { return X.get(x); }\n"
    for old, new, count in (('new Map([[1, 1], [977, 5]])', 'new Map([[1, 1], ["977", 5]])', 2), ('new Map([[977, 5]])', 'new Map([[977, 5], ["977", 6]])', 1),
                            ('new Map(Object.entries({ 977: 5 }))', 'new Map([["977", 5]])', 0), ("new Map([[977, 5]])", "new Map([[977.0, 5]])", 0),
                            ('new Map()', 'new Map([[977, 5]])', 1), ('new Map([[977, 5]])', 'new Map([])', 1), ('Object.fromEntries([])', '({ a: 1 })', 1),
                            ('Object.fromEntries([[977, 5]])', '({ "977": 5 })', 0), ('({ 977: 5 })', '({ "977": 5 })', 0)):
        assert len(entries(f"const X: any = {old};\n{read}", f"const X: any = {new};\n{read}")) == count, (old, new)


def test_an_entry_that_the_code_names_itself_needs_no_input_that_names_it():
    src = "const X = { retries: 3, wait: 10, by: { slow: 1 } };\nexport function f(x: number) { return BODY; }\n"
    def of(body, old, new):
        s = src.replace("BODY", body)
        return [(show, need) for _, show, need in entries(s, s.replace(old, new))]
    assert of("x > X.retries", "retries: 3", "retries: 5") == [("`retries`", [])]
    assert of("x > X['retries']", "retries: 3", "retries: 5") == [("`retries`", [])]
    assert of("x > X.wait", "retries: 3", "retries: 5") == []  # it reads another entry only
    assert of("Object.is({ ...X, x }.retries, 5)", "retries: 3", "retries: 5") == [("`retries`", [])]
    assert of("run({ ...X, x })", "retries: 3", "retries: 5") == [("`retries`", ["retries"])]  # whatever happens there
    assert of("X[x]", "retries: 3", "retries: 5") == [("`retries`", ["retries"])]
    assert of("X.by[x]", "slow: 1", "slow: 2") == [("`by` with `slow`", ["slow"])]


COPIES = ["const t = { ...X }; return t[x] ?? 0;", "return ({ ...X })[x] ?? 0;", "const { a, ...rest } = X; return rest[x] ?? 0;",
          "const { [x]: v } = X; return v ?? 0;", "const t = X; return t[x] ?? 0;", "const { ...t } = { ...X, q: 1 }; const u = t; return u[x] ?? 0;"]


@pytest.mark.parametrize("body", COPIES)
def test_a_lookup_in_a_copy_needs_the_key(body):
    src = "const X = { a: 1, zeta: 2 };\nexport function f(x: string) { " + body + " }\n"
    assert entries(src, src.replace("zeta: 2", "zeta: 3")) == [("X", "`zeta`", ["zeta"])]
    inside = "export function f(x: string) { const X = { a: 1, zeta: 2 }; " + body + " }\n"
    assert ("X", "`zeta`", ["zeta"]) in entries(inside, inside.replace("zeta: 2", "zeta: 3"))


def test_the_size_of_a_table_needs_no_key():
    for x, read in (("{ a: 1 }", "Object.keys(X)[x.length]"), ('new Set(["a"])', "X.size")):
        src = f"const X = {x};\nexport function f(x: string) {{ return {read}; }}\n"
        got = entries(src, src.replace("a: 1", "a: 1, b: 2").replace('"a"', '"a", "b"'))
        assert got == [("X", "`b`", [] if read == "X.size" else ["b"])]


def test_a_table_read_by_position():
    src = 'const X = ["a", "b"];\nexport function f(n: number) { return X[n]; }\n'
    assert entries(src, src.replace('"b"]', '"b", "c"]')) == [("X", "position 2", [2])]
    order = 'const X = ["a", "b"];\nexport function f(s: string) { return X.indexOf(s); }\n'
    assert [e[1] for e in entries(order, order.replace('"a", "b"', '"b", "a"'))] == ["`a`", "`b`"]


def test_tables_inside_the_function():
    src = 'export function f(x: string) {\n  return ["td", "th"].includes(x);\n}\n'
    assert [e[1:] for e in entries(src, src.replace('"th"]', '"th", "tr"]'))] == [("`tr`", ["tr"])]
    named = 'export function f(x: string) {\n  const cells = new Set(["td"]);\n  return cells.has(x);\n}\n'
    assert entries(named, named.replace('["td"]', '["td", "th"]')) == [("cells", "`th`", ["th"])]
    result = 'export function f(x: string) {\n  return { state: "open", x };\n}\n'
    assert entries(result, result.replace('"open"', '"shut"')) == []  # a result, not a table something is looked up in
    options = 'export function f(x: string) {\n  const args = { kind: "a", x };\n  return make(args);\n}\n'
    assert entries(options, options.replace('"a"', '"b"')) == []
    built = 'export function f(x: string) {\n  const out = ["a"];\n  const by = { a: 1 };\n  by[x] = 2;\n  out.push(x);\n  return [out.join(), by];\n}\n'
    assert entries(built, built.replace('["a"]', '["b"]').replace("a: 1", "a: 3")) == []


def test_the_code_names_the_inner_key_but_not_a_member():
    src = """const T = { ca: { rate: 7, of: ["us"] } };
export function f(s: string, l: string) {
  if (l === "mx") return 0;
  BODY
}
"""
    one = src.replace("BODY", "return T[s].rate;")
    assert entries(one, one.replace("rate: 7", "rate: 8")) == [("T", "`ca` with `rate`", ["ca"])]
    one = src.replace("BODY", "const { rate } = T[s]; return rate;")
    assert entries(one, one.replace("rate: 7", "rate: 8")) == [("T", "`ca` with `rate`", ["ca"])]
    one = src.replace("BODY", "return T[s].of.includes(l);")
    assert entries(one, one.replace('["us"]', '["us", "mx"]')) == [("T", "`ca` with `of` with `mx`", ["ca", "mx"])]


# ---------------------------------------------------------------- the whole check

SETS = '''const pOnly = new Set(["p"]);
const closes = new Map<string, Set<string>>([
  ["tr", new Set(["tr", "th"])],
  ["div", pOnly],
]);
export function f(open: string, top: string): boolean {
  return closes.get(open)?.has(top) ?? false;
}
'''


@node_only
@pytest.mark.parametrize("old, new, named", [
    ('["tr", "th"]', '["tr", "th", "td"]', ("tr", "td")),
    ('  ["div", pOnly],\n', '  ["div", pOnly],\n  ["listing", pOnly],\n', ("listing", "p")),
    ('  ["div", pOnly],\n', "", ("div", "p")),
    ('new Set(["p"])', 'new Set(["p", "dt"])', ("div", "dt")),
])
def test_map_of_sets(run, old, new, named):
    r = run(*edit(SETS, (old, new)))["f"]
    assert r.status == diff.DIFFERENT and all(json.dumps(x) in r.differences[0]["call"] for x in named)


@node_only
@pytest.mark.parametrize("source, old, new, named", [
    ('const X = { usd: 2, eur: 3 };\nexport function f(c: string) { return X[c as "usd"] ?? 0; }\n', "eur: 3", "eur: 4", "eur"),
    ('const X: Record<string, number> = { usd: 2 };\nexport function f(n: number, c: string) { return n * (X[c] ?? 1); }\n', "usd: 2", "usd: 2, jpy: 7", "jpy"),
    ('const X = new Set(["br", "hr"]);\nexport function f(c: string) { return X.has(c); }\n', '"br", "hr"', '"br"', "hr"),
    ('const X = ["br", "hr"];\nexport function f(c: string | null) { return X.includes(c ?? ""); }\n', '"hr"', '"hr", "wbr"', "wbr"),
    ('const X = ["br", "hr"];\nexport function f(c: unknown) { return X.includes(c as string); }\n', '"hr"', '"hr", "wbr"', "wbr"),
    ('const X = ["br", "hr"];\nexport function f(c: string[]) { return c.filter((x) => X.includes(x)).length; }\n', '"hr"', '"hr", "wbr"', "wbr"),
    ('const X = ["br", "hr"];\nexport function f(...c: string[]) { return c.filter((x) => X.includes(x)).length; }\n', '"hr"', '"hr", "wbr"', "wbr"),
    ('interface El { name: string; depth: number }\nconst X = ["br", "hr"];\nexport function f(c: El) { return X.includes(c.name) ? c.depth : -1; }\n',
     '"hr"', '"hr", "wbr"', "wbr"),
    ('const X = new Map([[404, "missing"], [500, "failed"]]);\nexport function f(c: number) { return X.get(c); }\n', "500", "503", "503"),
    ('const X = { a: 1, b: 2 };\nexport function f(c: keyof typeof X) { return X[c]; }\n', "b: 2", "b: 3", "b"),
    ('type Kind = "a" | "b";\nconst X: Record<Kind, number> = { a: 1, b: 2 };\nexport function f(c: Kind) { return X[c]; }\n', "b: 2", "b: 3", "b"),
    ('const X = { limit: 700 };\nexport function f(n: number) { return n > X.limit; }\n', "700", "800", "700"),
])
def test_other_tables(run, source, old, new, named):
    r = run(*edit(source, (old, new)))["f"]
    assert r.status == diff.DIFFERENT, r.reason
    assert any(named in d["call"] or str(int(named) + 1) in d["call"] if named.isdigit() else named in d["call"] for d in r.differences)


@node_only
def test_a_map_key_that_becomes_a_text(run):
    source = "const X = new Map<any, number>([[1, 1], [977, 5]]);\nexport function f(n: %s) { return X.get(n) ?? 0; }\n"
    r = run(*edit(source % "number", ("[977, 5]", '["977", 5]')))["f"]
    assert r.status == diff.DIFFERENT and any("977" in d["call"] for d in r.differences), r.reason
    r = run(*edit(source % "boolean", ("[977, 5]", '["977", 5]')))["f"]
    assert r.status == diff.UNTESTED and "no input used one of them" in r.reason, r.reason


@node_only
def test_a_value_added_to_a_type_and_its_table(run):
    src = 'type Kind = "a" | "b";\nconst X: Record<Kind, number> = { a: 1, b: 2 };\nexport function f(c: Kind) { return X[c] ?? 0; }\n'
    r = run(*edit(src, ('"a" | "b"', '"a" | "b" | "c"'), ("b: 2", "b: 2, c: 3")))["f"]
    assert r.status == diff.DIFFERENT and '"c"' in r.differences[0]["call"]


@node_only
def test_imported_table(run):
    before = {"src/a.ts": 'export const rates = { usd: 2, eur: 3 };\n',
              "src/b.ts": 'import { rates as R } from "./a";\nexport function f(c: string): number {\n  return (R as Record<string, number>)[c] ?? 0;\n}\n'}
    r = run(before, {"src/a.ts": 'export const rates = { usd: 2, eur: 3, jpy: 5 };\n'})["f"]
    assert r.via == "reads the constant rates" and r.status == diff.DIFFERENT and '"jpy"' in r.differences[0]["call"]


@node_only
def test_a_method_reads_it_with_a_value_of_its_constructor(run):
    src = '''const rates = new Map([["us", new Map([["ca", 7]])]]);
export class Shop {
  constructor(private land: string) {}
  rate(state: string): number {
    return rates.get(this.land)?.get(state) ?? 0;
  }
}
'''
    r = run(*edit(src, ('["ca", 7]', '["ca", 7], ["tx", 6]')))["Shop.rate"]
    assert r.status == diff.DIFFERENT and '"us"' in r.differences[0]["call"] and '"tx"' in r.differences[0]["call"]


NARROW = '''const names = new Map([["aa", 1], ["bb", 2]]);
export function f(on: boolean): number {
  return names.get(on ? "aa" : "bb".toLowerCase()) ?? 0;
}
'''


@node_only
def test_no_input_can_name_the_entry(run):
    r = run(*edit(NARROW, ('["bb", 2]', '["bb", 2], ["cc", 3]')))["f"]
    assert r.status == diff.UNTESTED and r.mutants_total == 0
    assert "the edit changed entries of `names` (`cc`), and no input used one of them" in r.reason


@node_only
def test_the_key_alone_is_not_enough_for_a_lookup_on_two_levels(run):
    src = '''const closes = new Map([["tr", new Set(["th"])]]);
export class Stack {
  open: string[] = [];
  push(name: string): number {
    const c = closes.get(name);
    while (c && c.has(this.open[this.open.length - 1])) this.open.pop();
    return this.open.push(name);
  }
}
'''
    got = run(*edit(src, ('["tr", new Set(["th"])]', '["tr", new Set(["th"])], ["li", new Set(["p"])], ["td", new Set(["td"])]')))["Stack.push"]
    assert got.status == diff.UNTESTED and "`closes` (`li` with `p`, `td` with `td`)" in got.reason


def test_a_line_that_only_the_entry_inputs_reach_has_to_report_too(run, monkeypatch):
    src = """const X: Record<string, number> = { alphabet: 1, b: 2 };
export function f(k: string) {
  const v = X[k], none: any = null;
  if (v === undefined || v === 2) return 0;
  return v ? 1 : 2;
}
"""
    table = ("alphabet: 1", "alphabet: 3")
    ran = edit(src, table, ("v ? 1 : 2", "v ? 1 : 1 + 1"))
    r = run(*ran)["f"]
    assert r.status == diff.DONE and r.statements_reached == r.statements_total and r.reach_note == "", r.reason
    skipped = edit(src.replace("  return v ? 1 : 2;", "  none?.at(\n    1 + 2,\n  );\n  return 1;"), table, ("1 + 2", "2 + 1"))
    r = run(*skipped)["f"]
    assert r.status == diff.UNTESTED and "never ran" in r.reason, r.reason
    monkeypatch.setattr(node_diff, "_marked", lambda *a: None)
    r = run(*ran)["f"]
    assert r.status == diff.DONE and r.reach_note == node_diff.LOOSE_NOTE, r.reason


def test_an_entry_that_was_used_and_changed_nothing_passes(run):
    src = 'const X: Record<string, number> = { a: 1 };\nexport function f(c: string) { return X[c] ?? 0; }\n'
    assert run(*edit(src, ("a: 1", "a: 1, z: 0")))["f"].status == diff.DONE


@node_only
@pytest.mark.parametrize("body", COPIES[:4])
def test_a_copy_that_no_input_reaches_and_one_that_an_input_does(run, body):
    src = "const X: any = { a: 1, zeta: 2 };\nexport function f(on: boolean) { const x = on ? 'a' : 'b'; " + body + " }\n"
    r = run(*edit(src, ("zeta: 2", "zeta: 3")))["f"]
    assert r.status == diff.UNTESTED and "`X` (`zeta`), and no input used one of them" in r.reason


@node_only
def test_a_computed_key_in_a_pattern(run):
    src = "const X: any = { a: 1, zeta: 2 };\nexport function f(x: string) { const { [x]: v } = X; return v ?? 0; }\n"
    assert run(*edit(src, ("zeta: 2", "zeta: 3")))["f"].status == diff.DIFFERENT


STEP = """const WAIT: Record<string, number> = { a: 1, b: 2 };
export function f(kind: string, n: number) { const step = WAIT[kind] ?? 1; let c = 0; for (let t = n; t > 0; t -= step) c++; return c; }
"""
ZEROS = ("a: 1, b: 2", "a: 3, b: 2, off: 0, no: 0, nil: 0, x0: 0, y0: 0, z0: 0")
CALLS = {"tests/a.test.ts": 'import { f } from "../src/a";\nf("a", 7);\n'}


@node_only
def test_entries_on_which_the_new_code_hangs_hide_no_other_find(run):
    before, after = edit(STEP, ZEROS)
    r = run({**before, **CALLS}, after)["f"]
    assert r.status == diff.DIFFERENT and '"a", 7' in r.differences[0]["call"]


@node_only
def test_functions_after_such_ones_are_still_checked(run):
    """The entry inputs of all functions share a time of their own; what they cut off is said."""
    hang = "".join(f"export function f{i}(kind: string, n: number) {{ const step = WAIT[kind] ?? 1; let c = {i}; for (let t = n; t > 0; t -= step) c++; return c > 1e9; }}\n"
                   for i in range(5))
    src = STEP.splitlines()[0] + "\n" + hang + "export function z(k: string) { return WAIT[k] ?? -1; }\n"
    began = time.monotonic()
    got = run(*edit(src, ZEROS))
    assert got["z"].status == diff.DIFFERENT and time.monotonic() - began < node_diff.ENTRY_S + 25
    assert not any("not run" in r.reason for r in got.values())
    states = [got[f"f{i}"].status for i in range(5)]  # they do loop for ever after the edit; at most two are run again to say so
    assert set(states) <= {diff.UNTESTED, diff.SLOWDOWN} and states.count(diff.SLOWDOWN) <= diff.MAX_SLOWDOWN_CHECKS, states


@node_only
def test_entry_inputs_that_were_cut_off_leave_no_pass(run, monkeypatch):
    monkeypatch.setattr(node_diff, "ENTRY_S", 0.0)
    src = 'const X: Record<string, number> = { a: 1 };\nexport function f(c: string) { return X[c] ?? 0; }\n'
    r = run(*edit(src, ("a: 1", "a: 1, zeta: 3")))["f"]
    assert r.status == diff.UNTESTED and "never ran, some built for the changed table entries among them" in r.reason, r.reason


@node_only
def test_the_same_entries_written_differently_change_nothing(run):
    before, after = edit(NARROW, ('[["aa", 1], ["bb", 2]]', '[\n  ["bb", 2],\n  ["aa", 1], // first\n]'))
    r = run(before, after)["f"]
    assert r.status == diff.DONE


@node_only
def test_a_pass_from_replayed_calls_alone_is_no_pass(run):
    test = '''import test from "node:test";
import assert from "node:assert";
import { f } from "../src/a.ts";
test("f", () => { assert.equal(f(true), 1); assert.equal(f(false), 2); });
'''
    before, after = edit(NARROW, ('["bb", 2]', '["bb", 2], ["cc", 3]'))
    r = run({**before, "tests/a.test.ts": test, "package.json": '{"type": "module"}'}, after, live=True)["f"]
    assert r.status == diff.UNTESTED and "no input used one of them" in r.reason
    assert not r.live_compared or "were not looked at" in r.reason


@node_only
def test_the_same_when_no_input_could_be_built(run):
    source = "interface El { name(): string }\nconst X: Record<string, number> = { a: 1, zeta: 2 };\nexport function f(el: El) { return X[el.name()] ?? 0; }\n"
    test = '''import test from "node:test";
import { f } from "../src/a.ts";
test("f", () => { f({ name: () => "a" }); f({ name: () => "q" }); });
'''
    before, after = edit(source, ("zeta: 2", "zeta: 3"))
    r = run({**before, "tests/a.test.ts": test, "package.json": '{"type": "module"}'}, after, live=True)["f"]
    assert r.live_compared == 2 and r.status == diff.UNTESTED and "were not looked at" in r.reason, r.reason


@node_only
@pytest.mark.parametrize("table, old, new, body", [
    ('new Set(["a", "b"])', '"b"', '"yolk"', "X.size + el.name().length"),
    ("{ lim: 5, other: 1 }", "lim: 5", "lim: 6", "el.name().length > X.lim"),
])
def test_replayed_calls_are_enough_for_an_entry_that_needs_no_input(run, table, old, new, body):
    source = f"interface El {{ name(): string }}\nconst X = {table};\nexport function f(el: El) {{ return {body}; }}\n"
    test = '''import test from "node:test";
import { f } from "../src/a.ts";
test("f", () => { f({ name: () => "a" }); f({ name: () => "q" }); });
'''
    before, after = edit(source, (old, new))
    r = run({**before, "tests/a.test.ts": test, "package.json": '{"type": "module"}'}, after, live=True)["f"]
    assert r.live_compared == 2 and r.status == diff.DONE, r.reason


@node_only
@pytest.mark.parametrize("result", [
    "{ get value() { if (!open) throw new Error('closed'); return v; } }",
    "(n: number) => n * v",
    "[v, v].values()",
])
def test_an_input_whose_result_says_nothing_uses_no_entry(run, result):
    source = ("let open = false;\nconst X: Record<string, number> = { a: 1, zeta: 2 };\n"
              f"export function f(k: string): any {{\n  const v = X[k];\n  return v > 1 ? {result} : 0;\n}}\n")
    r = run(*edit(source, ("zeta: 2", "zeta: 3")))["f"]
    assert r.status == diff.UNTESTED and "no input used one of them" in r.reason, (r.status, r.reason)


# ---------------------------------------------------------------- the inputs

def test_the_other_inputs_stay_as_they_were(tmp_path):
    """Entries come last and are marked: they get a run of their own, and no other input is dropped or meets another receiver."""
    src = '''const X = new Set([ENTRIES]);
export class C {
  constructor(private a: string, private n: number) {}
  m(s: string, k: number) { return X.has(s) ? k + this.n : 0; }
}
'''
    before = src.replace("ENTRIES", '"a"')
    after = src.replace("ENTRIES", ", ".join(f'"e{i}"' for i in range(400)))
    root = str(write_tree(tmp_path / "q", {"src/a.ts": before}))
    t, = ts_changed(before, after)
    assert len(t.tables) == 401
    got = ts_inputs.build(root, t, after)
    t.tables = []
    plain = ts_inputs.build(root, t, after)
    extra = len(got) - len(plain)
    assert 0 < extra <= ts_inputs.MAX_ENTRY_ROWS and [i["id"] for i in got] == list(range(len(got)))
    assert got[:-extra] == plain and all(i["entry"] for i in got[-extra:])
    named = {v for i in got[-extra:] for v in i["args"] if isinstance(v, str) and v.startswith("e")}
    assert len(named) >= 20 and any(int(v[1:]) > 300 for v in named)  # spread over all of them


def test_a_text_of_the_tests_with_the_new_entry_in_place_of_another(tmp_path):
    src = 'const X = new Set(["div", "ul"]);\nexport function f(html: string) { return html.split(/[<>]/).filter((x) => X.has(x)); }\n'
    root = str(write_tree(tmp_path / "q", {"src/a.ts": src, "tests/a.test.ts": 'import { f } from "../src/a";\nfor (const x of ["<p><div>x"]) f(x);\n'}))
    t, = ts_changed(src, src.replace('"ul"', '"ul", "menu"'))
    assert ["<p><menu>x"] in [i["args"] for i in ts_inputs.build(root, t, "")]


def test_what_counts_as_an_input_that_used_an_entry():
    entry = {"constant": "X", "path": ["li", "p"], "need": ["li", "p"], "values": [], "near": [], "show": "`li` with `p`"}
    class t:
        tables = [entry]
    def why(old, new=None, twin=None):
        return ts_inputs.unused_entries(t, {"old_a": [old], "old_b": [twin or old], "new": [new or old]}, [3], [3])
    ran = {"k": "return", "v": {"t": "v", "v": 1}, "lines": [3]}
    def args(*xs):
        return {"t": "list", "v": [{"t": "v", "v": x} for x in xs]}
    assert why({**ran, "args_canon": args("li", "p")}) == ""
    assert "`X` (`li` with `p`)" in why({**ran, "args_canon": args("li")})
    assert why({**ran, "args_canon": args("li", "p"), "lines": [2]})             # never got to the line that reads it
    assert why({**ran, "args_canon": args("li", "p"), "k": "timeout"})
    assert why({**ran, "args_canon": args("li", "p")}, twin={**ran, "v": 2})     # not compared: the old code disagreed with itself
    state = {"t": "dict", "v": [[{"t": "v", "v": "self"}, {"t": "obj", "cls": "p", "state": {"t": "dict", "v": [[{"t": "v", "v": "p"}, {"t": "v", "v": 1}]]}}],
                                [{"t": "v", "v": "args"}, args("li")]]}
    assert why({**ran, "args_canon": state})                                     # a field called `p` is no value
    for kind in ("dict", "map"):  # keys of a Map or a plain object are, in either written form
        assert why({**ran, "args_canon": {"t": "list", "v": [{"t": kind, "v": [[{"t": "v", "v": "li"}, {"t": "v", "v": "p"}]]}]}}) == ""
    entry["need"] = [True]
    assert not why({**ran, "args_canon": args(True)}) and not why({**ran, "args_canon": {"t": "list", "v": [{"t": "bool", "v": True}]}})
    entry["need"] = ["td", "td"]
    assert why({**ran, "args_canon": args("td")}) and not why({**ran, "args_canon": args("td", "td")})


def test_tables_reading_never_stops_a_check(monkeypatch):
    monkeypatch.setattr(ts_tables, "Scope", lambda *a: 1 / 0)
    src = 'const X = new Set(["a"]);\n' + READ
    t, = ts_changed(src, src.replace('"a"', '"b"'))
    assert t.tables == []
