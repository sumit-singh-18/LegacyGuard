"""Harmless TS/JS differences that follow from the edit's own form (runner/js_shape.py), and the real ones beside them."""
import pytest

pytest.importorskip("tree_sitter_typescript")
pytest.importorskip("tree_sitter_javascript")

from guardlib import engine, ledger  # noqa: E402
from conftest import write_tree  # noqa: E402
from runner import diff, js_shape, node_diff  # noqa: E402
from test_js_live import suite  # noqa: E402

runs = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"), reason="needs Node with type stripping")


def check(tmp_path, make_cfg, old, new, test=None, name="src/m.ts", callers=False, extra=None):
    files = {"package.json": '{"type": "module"}', **(extra or {}), **({"test/m.test.ts": test} if test else {})}
    root = write_tree(tmp_path / "p", {**files, name: new})
    cfg = make_cfg(root)
    base = write_tree(cfg.state_dir / "baseline", {**files, name: old})
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    targets = [t for t in engine.targets_for(cfg, name, {"findings": []}) if callers or not t.via]
    return {r.qualname: r for r in diff.run(cfg, str(base), str(root), targets)}


def shape(old, new, qualname=""):
    return js_shape.read([(old, new, "typescript")], qualname)


CHAIN = """class Rule { constructor(readonly name: string, readonly options: any[] = []) {} }
class Builder { rules: Rule[] = []; }
export class Chain {
  private builder = new Builder();
  private last?: Rule;
  hex() {
    return this.rule("hex");
  }
  private rule(name: string, ...options: any[]) {
    this.last = new Rule(name, options);
    this.builder.rules.push(this.last);
    return "ok";
  }
}
"""
CHAIN_NEW = CHAIN.replace("hex() {", "hex(options?: object) {").replace('this.rule("hex")', 'this.rule("hex", options)')


@runs
def test_an_optional_parameter_that_is_only_handed_on(tmp_path, make_cfg):
    r = check(tmp_path, make_cfg, CHAIN, CHAIN_NEW)["Chain.hex"]
    assert r.status == diff.DONE and "`options` was handed on as undefined" in " ".join(r.overlooked), r
    assert "Not counted as a difference" in diff.format_note([r])


@runs
def test_live_calls_overlook_it_too_and_still_see_a_real_change(tmp_path, make_cfg):
    test = suite('test("hex", () => { const c = new Chain(); c.hex(); });', "Chain")
    old, new = (s.replace("private builder", "constructor(private cb: () => void = () => {}) {}\n  private builder") for s in (CHAIN, CHAIN_NEW))
    r = check(tmp_path, make_cfg, old, new, test)["Chain.hex"]
    assert r.status == diff.DONE and r.live_compared and r.overlooked, (r.live_note, r.live_calls, r.live_noisy)
    r = check(tmp_path / "real", make_cfg, old, new.replace('"hex", options', '"hexa", options'), test)["Chain.hex"]
    assert r.status == diff.DIFFERENT and not r.overlooked


@pytest.mark.parametrize("old, new", [
    ("add(x: any) { this.items.push(x); }", "add(x: any, y?: any) { this.items.push(x, y); }"),        # one more element
    ("add(x: any) { this.keep(x); }", "add(x: any, y?: any) { this.keep(x, y); return 1; }"),          # another change too
    ("add(x: any) { this.keep(x); }", "add(x: any, y: any = 1) { this.keep(x, y); }"),                 # never undefined
    ("add(x: any) { this.keep(x); }", "add(x: any, y?: any) { this.keep(y, x); }"),                    # not the last argument
    ("add(x: any) { this.keep(x); }", "add(y?: any, x?: any) { this.keep(x, y); }"),                   # not added at the end
    ("add(x: any) { this.keep(x); }", "add(x: any, y?: any) { if (y) this.keep(x, y); }"),             # used otherwise
    ("add(x: any) { this.keep([x]); }", "add(x: any, y?: any) { this.keep([x, y]); }"),                # in a list of its own
])
def test_other_uses_of_a_new_parameter_are_not_handing_on(old, new):
    src = "class A { items: any[] = []; keep(...xs: any[]) { this.items = xs; } %s }"
    assert not shape(src % old, src % new, "A.add").passed_on


def test_handing_on_is_read_through_types_comments_and_trailing_commas():
    old = "class A { add(x: string) { return this.keep(x, 1); } }"
    new = "class A { add(\n x: number, // first\n y?: Opts,\n) {\n  /* on */ return this.keep(\n x, 1, y,\n ); } }"
    assert shape(old, new, "A.add").passed_on == ("y",)


@runs
def test_the_functions_own_list_is_never_overlooked(tmp_path, make_cfg):
    old = "export class A { items: any[] = [];\n  keep(...xs: any[]) { this.items = xs; }\n  add(x: number) {\n    this.keep(x);\n  }\n}\n"
    new = old.replace("add(x: number)", "add(x: number, y?: any)").replace("this.keep(x)", "this.keep(x, y)")
    r = check(tmp_path, make_cfg, old, new)["A.add"]
    assert r.status == diff.DIFFERENT, r


RESULT = """export class Result { constructor(readonly value: number) {} ok() { return this.value > 0; } }
export function run(n: number) {
  return new Result(n);
}
"""


@runs
def test_a_renamed_class(tmp_path, make_cfg):
    new = RESULT.replace("Result", "ResultImpl")
    r = check(tmp_path, make_cfg, RESULT, new)["run"]
    assert r.status == diff.DONE and "class `Result` is now called `ResultImpl`" in r.overlooked, r
    r = check(tmp_path / "b", make_cfg, RESULT, new.replace("(n);", "(n + 1);"))["run"]
    assert r.status == diff.DIFFERENT


@runs
def test_a_class_edited_in_a_file_the_target_imports(tmp_path, make_cfg):
    old = 'import { Item } from "./item.ts";\nexport function make(n: number) {\n  return new Item(n);\n}\n'
    item = "export class Item {\n  size: number;\n  constructor(n: number) { this.size = n; }\n}\n"
    root = write_tree(tmp_path / "p", {"package.json": '{"type": "module"}', "src/m.ts": old.replace("(n);", "(n + 0);"),
                                       "src/item.ts": item.replace("size: number;", "size: number;\n  note?: string;")})
    cfg = make_cfg(root)
    base = write_tree(cfg.state_dir / "baseline", {"package.json": '{"type": "module"}', "src/m.ts": old, "src/item.ts": item})
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    targets = [t for t in engine.targets_for(cfg, "src/m.ts", {"findings": []}) if not t.via]
    r = diff.run(cfg, str(base), str(root), targets)[0]
    assert r.status == diff.DONE and "the new field `note` of `Item` was undefined" in r.overlooked, r


def test_a_class_is_renamed_only_when_its_members_say_so():
    old = "class A { x = 1; f() {} }"
    assert shape(old, "class B { x = 1; f() {} }").classes == {"B": "A"}
    assert not shape(old, "class B { x = 1; g() {} }").classes            # another class
    assert not shape(old, "class B { x = 1; f() {} } class C { x = 1; f() {} }").classes  # which one?
    assert not shape(old, "class A { x = 1; f() {} } class B { x = 1; f() {} }").classes  # a copy, the old one stays
    assert not shape("class A extends Error {}", "class B extends Error {}").classes      # nothing to tell them by


COLOR = """export class Color {
  private _r: number;
  private _ok = true;
  constructor(r: number) { this._r = r; }
  red() {
    return this._r;
  }
}
"""


@runs
def test_a_renamed_private_field(tmp_path, make_cfg):
    new = COLOR.replace("_r", "r").replace("_ok", "ok")
    got = check(tmp_path, make_cfg, COLOR, new)
    assert {r.status for r in got.values()} == {diff.DONE}, got
    assert "private field `_r` of `Color` is now called `r`" in got["Color.red"].overlooked
    got = check(tmp_path / "b", make_cfg, COLOR, new.replace("this.r = r;", "this.r = r + 1;"))
    assert got["Color.constructor"].status == diff.DIFFERENT


def test_fields_that_are_not_renamed_ones():
    assert shape("class A { private a = 1; }", "class A { private b = 1; }").renamed == {("A", "b"): "a"}
    assert not shape("class A { a = 1; }", "class A { b = 1; }").renamed                      # public: part of what users see
    assert not shape("class A { private a = 1; }", "class A { b = 1; }").renamed              # it became public
    assert not shape("class A { private a = 1; private c = 1; }", "class A { private b = 1; private d = 1; }").renamed  # which is which?
    assert shape("class B { private _a = 1; } class A extends B {}", "class B { private a = 1; } class A extends B {}").renamed[("A", "a")] == "_a"


META = """export class Meta {
  type: string;
  constructor(args: { type: string; name?: string }) {
    this.type = args.type;
  }
}
"""
META_NEW = META.replace("type: string;\n  c", "type: string;\n  name?: string;\n  c").replace("args.type;", "args.type;\n    this.name = args.name;")


@runs
def test_a_new_field_counts_only_when_it_holds_something(tmp_path, make_cfg):
    use = 'import { Meta } from "../src/m.ts";\nnew Meta({ type: "a" });\n'
    r = check(tmp_path, make_cfg, META.replace("; name?: string", ""), META_NEW, extra={"src/use.ts": use})["Meta.constructor"]
    assert r.status == diff.DONE and "the new field `name` of `Meta` was undefined" in r.overlooked, r
    r = check(tmp_path / "b", make_cfg, META, META_NEW, extra={"src/use.ts": use.replace('"a"', '"a", name: "b"')})["Meta.constructor"]
    assert r.status == diff.DIFFERENT and '"b"' in r.differences[0]["after"]
    r = check(tmp_path / "c", make_cfg, META, META_NEW.replace("args.name", "args.name ?? null"), extra={"src/use.ts": use})["Meta.constructor"]
    assert r.status == diff.DIFFERENT


STORE = """export class Store {
  private rows: number[] = [];
  get empty(): boolean {
    return !this.rows.length;
  }
  add(n: number): void {
    this.rows.push(n);
  }
}
"""
STORE_NEW = STORE.replace("number[] = []", "Set<number> = new Set()").replace(".length", ".size").replace(".push(", ".add(")


@runs
def test_a_private_field_kept_in_another_container(tmp_path, make_cfg):
    got = check(tmp_path, make_cfg, STORE, STORE_NEW)
    assert got["Store.empty"].status == diff.DONE and "what it held was not compared" in " ".join(got["Store.empty"].overlooked), got
    r = got["Store.add"]
    assert r.status == diff.UNTESTED and "`rows` of `Store` is stored" in r.reason, r
    r = check(tmp_path / "b", make_cfg, STORE, STORE_NEW.replace("!this.rows.size", "!!this.rows.size"))["Store.empty"]
    assert r.status == diff.DIFFERENT


@runs
def test_a_private_field_with_another_start_value_is_a_difference(tmp_path, make_cfg):
    old = "export class C {\n  private n = 0;\n  up() {\n    this.n += 1;\n  }\n}\n"
    r = check(tmp_path, make_cfg, old, old.replace("n = 0", "n = 5").replace("+= 1", "= this.n + 1"))["C.up"]
    assert r.status == diff.DIFFERENT


def test_nothing_is_overlooked_without_an_edit_or_when_reading_fails(monkeypatch):
    assert not shape(CHAIN, CHAIN) and js_shape.settle({"k": "return", "v": 1}, {"k": "return", "v": 2}, shape(CHAIN, CHAIN)) is None
    monkeypatch.setattr(js_shape, "_classes", lambda *a: 1 / 0)
    assert not shape(COLOR, COLOR.replace("_r", "r"))
