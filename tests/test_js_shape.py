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
    real = new.replace('"hex", options', '"hexa", options')
    assert only_private(check(tmp_path / "real", make_cfg, old, real, test)["Chain.hex"], "`last` of `Chain`")
    old, real = (s.replace("private last", "last") for s in (old, real))
    r = check(tmp_path / "seen", make_cfg, old, real, test)["Chain.hex"]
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
    assert got["Color.constructor"].status == diff.DIFFERENT  # red() shows it


def test_fields_that_are_not_renamed_ones():
    assert shape("class A { private a = 1; }", "class A { private b = 1; }").renamed == {("A", "b"): ("a", js_shape.DECLARED)}
    assert not shape("class A { a = 1; }", "class A { b = 1; }").renamed                      # public: part of what users see
    assert not shape("class A { private a = 1; }", "class A { b = 1; }").renamed              # it became public
    assert not shape("class A { private a = 1; private c = 1; }", "class A { private b = 1; private d = 1; }").renamed  # which is which?
    assert shape("class B { private _a = 1; } class A extends B {}", "class B { private a = 1; } class A extends B {}").renamed[("A", "a")][0] == "_a"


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
    """Also where the call leaves it alone: the two calls did not start from states known to be the same."""
    got = check(tmp_path, make_cfg, STORE, STORE_NEW)
    assert only_private(got["Store.empty"], "`rows` of `Store`") and only_private(got["Store.add"], "`rows` of `Store`")
    r = check(tmp_path / "b", make_cfg, STORE, STORE_NEW.replace("!this.rows.size", "!!this.rows.size"))["Store.empty"]
    assert r.status == diff.DIFFERENT


def test_nothing_is_overlooked_when_reading_fails(monkeypatch):
    assert js_shape.settle({"k": "return", "v": 1}, {"k": "return", "v": 2}, shape(CHAIN, CHAIN)) is None
    monkeypatch.setattr(js_shape, "_classes", lambda *a: 1 / 0)
    assert not shape(COLOR, COLOR.replace("_r", "r"))


# ---------------------------------------------------------------- differences only private state shows

def only_private(r, *names):
    """Untested, with a reason that names the fields and does not call the edit checked."""
    assert r.status == diff.UNTESTED and not r.differences and r.reason.startswith("only private state differs after the edit ("), r
    assert all(n in r.reason for n in names) and "; the result, the arguments and the public fields were the same in " in r.reason, r.reason
    return True


READER = """export class Reader {
  private index = 0;
  private marks: number[] = [];
  protected seen = 0;
  total = 0;
  read(n: number) {
    this.index += n;
    this.marks.push(1, 2);
    return n * 2;
  }
}
"""


@runs
@pytest.mark.parametrize("old, new, field", [
    ("private index = 0;", "private index = 0;\n  private base = 7;", "`base` of `Reader`"),       # a new one that holds a value
    ("private index = 0;", "private index = 0;\n  #n = 1;\n  private base = this.#n;", "`base` of `Reader`"),
    ("push(1, 2)", "push(2, 1)", "`marks` of `Reader`"),                                          # the same in another order
    ("marks: number[] = []", "marks: any = { push() {} }", "`marks` of `Reader`"),                # ... in another form
    ("this.index += n", "this.index += n + 1", "`index` of `Reader`"),                            # moves on by more
    ("private index = 0;", "private index = 3;", "`index` of `Reader`"),                          # starts elsewhere
    ("  private index = 0;\n", "  private index = 0;\n  private _x = 1;\n", "`_x` of `Reader`"),
])
def test_a_difference_in_private_state_alone_is_no_verdict(tmp_path, make_cfg, old, new, field):
    text = READER.replace(old, new).replace("return n * 2;", "return 2 * n;")
    assert only_private(check(tmp_path, make_cfg, READER, text)["Reader.read"], field)


@runs
@pytest.mark.parametrize("old, new", [
    ("return n * 2", "return n * 3"),                    # the result
    ("this.marks.push", "this.total += 1;\n    this.marks.push"),   # a public field
    ("this.marks.push", "this.seen += 1;\n    this.marks.push"),    # subclasses use a protected one
])
def test_a_visible_change_beside_a_private_one_is_a_difference(tmp_path, make_cfg, old, new):
    r = check(tmp_path, make_cfg, READER, READER.replace("this.index += n", "this.index += n + 1").replace(old, new))["Reader.read"]
    assert r.status == diff.DIFFERENT, r


@runs
def test_a_field_marked_by_its_underscore_is_named_as_that(tmp_path, make_cfg):
    old = "export class Box {\n  _cbs: number;\n  constructor(n: number) {\n    this._cbs = n;\n  }\n}\n"
    new = old.replace("  _cbs:", "  private cbs:").replace("_cbs", "cbs")
    r = check(tmp_path, make_cfg, old, new)["Box.constructor"]
    (note,) = r.overlooked
    assert r.status == diff.DONE and note == "field marked private by its underscore `_cbs` of `Box` is now called `cbs`", r
    r = check(tmp_path / "b", make_cfg, old, old.replace("= n;", "= n + 1;"))["Box.constructor"]
    assert only_private(r, "`_cbs` of `Box` marked private by its underscore")


def obj(cls, **fields):
    return {"t": "obj", "cls": cls, "state": {"t": "dict", "v": [[val(k), v if isinstance(v, dict) else val(v)] for k, v in fields.items()]}}


def val(v):
    return {"t": "v", "v": v}


def settle(texts, a, b, args=(None, None), this=(None, None)):
    """None for a visible difference, else the names of the private fields that differ."""
    texts = texts if isinstance(texts, tuple) else (texts, texts)
    old, new = ({"k": "return", "v": v, "state": {"args": x, "self": s}} for v, x, s in zip((a, b), args, this))
    got = js_shape.settle(old, new, shape(*texts))
    return None if got is None else list(got.private)


INNER = "class In { private p = 0; q = 0; } class Out { private i = new In(); open = new In(); }"


def test_private_state_at_any_depth():
    one, two, bad = obj("In", p=1, q=1), obj("In", p=2, q=1), obj("In", p=1, q=2)
    p = ["`p` of `In`"]
    assert settle(INNER, one, two) == p and settle(INNER, one, bad) is None
    assert settle(INNER, obj("Out", i=one, open=one), obj("Out", i=one, open=two)) == p
    assert settle(INNER, obj("Out", i=one, open=one), obj("Out", i=one, open=bad)) is None
    assert settle(INNER, obj("Out", i=one, open=one), obj("Out", i=bad, open=one)) == ["`i` of `Out`"]  # all of it is behind a private field
    for t in ("list", "set"):
        assert settle(INNER, {"t": t, "v": [one, bad]}, {"t": t, "v": [bad, two] if t == "set" else [two, bad]}) == p
        assert settle(INNER, {"t": t, "v": [one, bad]}, {"t": t, "v": [two, two]}) is None
    pair = [{"t": "dict", "v": [[val("a"), x]]} for x in (one, two)]
    assert settle(INNER, *pair) == p


def test_private_state_of_arguments_of_this_and_of_a_returned_function():
    one, two, bad = obj("In", p=1, q=1), obj("In", p=2, q=1), obj("In", p=1, q=2)
    p = ["`p` of `In`"]
    assert settle(INNER, val(1), val(1), args=[{"t": "list", "v": [x]} for x in (one, two)]) == p
    assert settle(INNER, val(1), val(1), args=[{"t": "list", "v": [x]} for x in (one, bad)]) is None
    assert settle(INNER, one, two, this=(one, two)) == p                      # returns this
    assert settle(INNER, val(1), val(1), this=(one, None)) is None            # nothing to compare it with
    s = shape(INNER, INNER)
    fn = {"k": "return", "v": {"t": "callable", "v": "f"}, "state": {}}
    assert js_shape.settle({**fn, "then": {"k": "return", "v": one}}, {**fn, "then": {"k": "return", "v": two}}, s).private
    assert js_shape.settle({**fn, "then": {"k": "return", "v": one}}, {**fn, "then": {"k": "raise", "type": "E", "v": ""}}, s) is None


@pytest.mark.parametrize("old, new, a, b, private", [
    ("class A { private x = 1; }", "class A { x = 1; }", {"x": 1}, {"x": 2}, False),              # must be private in both
    ("class A { x = 1; }", "class A { private x = 1; }", {"x": 1}, {"x": 2}, False),
    ("class A { }", "class A { private x = 1; }", {}, {"x": 1}, True),
    ("class A { }", "class A { x = 1; }", {}, {"x": 1}, False),
    ("class A { private x = 1; }", "class A { }", {"x": 1}, {}, True),
    ("class A { x = 1; }", "class A { }", {"x": 1}, {}, False),
    ("class A { x = 1; }", "class A { #x = 1; }", {"x": 1}, {}, False),
    ("class A { private x = 1; }", "class A { #x = 1; }", {"x": 1}, {}, True),
    ("class A { x = 1; }", "class A { private y = 1; }", {"x": 1}, {"y": 1}, False),              # a public one is gone
    ("class A { constructor(private x: number) {} }",) * 2 + ({"x": 1}, {"x": 2}, True),
    ("class A { constructor(readonly x: number) {} }",) * 2 + ({"x": 1}, {"x": 2}, False),
    ("class A { protected x = 1; }",) * 2 + ({"x": 1}, {"x": 2}, False),
    ("class A { protected _x = 1; }",) * 2 + ({"_x": 1}, {"_x": 2}, False),
    ("class A { f() { this._x = 1; } }",) * 2 + ({"_x": 1}, {"_x": 2}, True),                     # never declared
    ("class B { protected _x = 1; } class A extends B { f() { this._x = 1; } }",) * 2 + ({"_x": 1}, {"_x": 2}, False),
    ("class A extends Far { f() { this._x = 1; } }",) * 2 + ({"_x": 1}, {"_x": 2}, False),        # Far may call it protected
    ("class A extends ns.Far { f() { this._x = 1; } }",) * 2 + ({"_x": 1}, {"_x": 2}, False),
    ("class A implements I { f() { this._x = 1; } }",) * 2 + ({"_x": 1}, {"_x": 2}, True),
    ("class B { private x = 1; } class A extends B<T> { y = 1; }",) * 2 + ({"x": 1}, {"x": 2}, True),
    ("class Other { private x = 1; }",) * 2 + ({"x": 1}, {"x": 2}, False),                        # a class not read
    ("class A { private x = 1; } namespace N { class A { x = 1; } }",) * 2 + ({"x": 1}, {"x": 2}, False),  # which one?
])
def test_what_counts_as_private(old, new, a, b, private):
    got = settle((old, new), obj("A", **a), obj("A", **b))
    assert bool(got) if private else got is None, got


HELD = "class In { private p = 0; q = 0; } class A { constructor(private x: any, private y = 0) {} }"


@pytest.mark.parametrize("texts, a, b, private", [
    (HELD, obj("In", p=1, q=1), obj("In", p=1, q=2), None),                       # what the maker of the object still holds
    (HELD, obj("In", p=1, q=1), obj("In", p=2, q=1), ["`p` of `In`"]),
    (HELD, {"t": "list", "v": []}, {"t": "list", "v": [val(1)]}, None),
    (HELD, val(1), val(2), ["`x` of `A`"]),                                       # a number is not held
    (HELD, val(None), obj("In", p=1, q=1), ["`x` of `A`"]),                       # another thing altogether is kept there
    ("class A { private x; constructor(x) { this.x = x; } }", {"t": "list", "v": []}, {"t": "list", "v": [val(1)]}, None),
    ("class A { private x; constructor(x) { this.x = [...x]; } }", {"t": "list", "v": []}, {"t": "list", "v": [val(1)]}, ["`x` of `A`"]),
    ((HELD, HELD.replace("private x: any,", "x: any,").replace("{} }", "{ this.x = [...x]; } private x: any; }")),
     {"t": "list", "v": []}, {"t": "list", "v": [val(1)]}, ["`x` of `A`"]),
])
def test_an_object_handed_to_the_constructor_is_still_visible(texts, a, b, private):
    assert settle(texts, obj("A", x=a), obj("A", x=b)) == private


@pytest.mark.parametrize("dialect, params, value, held", [
    ("typescript", "x?: any[]", "x ?? []", True),
    ("typescript", "x?: any[]", "x || []", True),
    ("typescript", "x?: any[]", "x ? x : []", True),
    ("typescript", "x: unknown", "x as any[]", True),
    ("typescript", "x: any", "x satisfies any[]", True),
    ("typescript", "x: any", "<any[]>x", True),
    ("typescript", "x?: any[]", "(x!)", True),
    ("typescript", "x?: any", "((x as any[]) ?? [])", True),
    ("typescript", "x: any[] = []", "x", True),
    ("javascript", "x = []", "x", True),
    ("typescript", "{ x }: { x: any[] }", "x", True),
    ("javascript", "{ a: { x = [] }, ...rest } = {}", "x", True),
    ("typescript", "o: { x: any[] }", "o.x", True),
    ("typescript", "o?: { a: { x: any[] } }", "o?.a.x ?? []", True),
    ("javascript", "o", "o && o.x || []", True),
    ("typescript", "x: any[]", "[...x]", False),
    ("typescript", "x: any[]", "x.slice()", False),
    ("javascript", "y = x", "x", False),           # a default value is no parameter
    ("typescript", "x: any[]", "other.x", False),
])
def test_the_forms_in_which_a_constructor_keeps_what_it_was_given(dialect, params, value, held):
    text = "class A { %s constructor(%s) { this._x = %s; } }" % ("private _x: any;" if dialect == "typescript" else "", params, value)
    a, b = ({"k": "return", "v": obj("A", _x={"t": "list", "v": v})} for v in ([], [val(1)]))
    got = js_shape.settle(a, b, js_shape.read([(text, text, dialect)]))
    assert (got is None) == held, got


SHOWN = "class A { private _x = 1; private y = 1; %s }"


@pytest.mark.parametrize("reader, seen", [
    ("get x(): number { return this._x; }", True),
    ("getX() { return this._x }", True),
    ("get x() {\n    // as given\n    return this._x;\n  }", True),
    ("get x() { return this._x as readonly string[]; }", True),
    ("get x() { return this._x!; }", True),
    ("get x() { return (this._x); }", True),
    ("get x() { return this._x ?? []; }", True),
    ("private get x() { return this._x; }", False),
    ("_getX() { return this._x; }", False),
    ("getX(n) { return this._x; }", False),       # what it gives may depend on n
    ("get x() { return this._x > 1; }", False),   # says less than the field; the calls show what it says
])
def test_a_private_field_that_the_class_shows_is_visible(reader, seen):
    text = SHOWN % reader
    assert settle(text, obj("A", _x=1, y=1), obj("A", _x=2, y=1)) == (None if seen else ["`_x` of `A`"])
    assert settle(text, obj("A", _x=1, y=1), obj("A", _x=1, y=2)) == ["`y` of `A`"]
    other = text.replace("_x", "x_")
    assert settle((text, other), obj("A", _x=1, y=1), obj("A", x_=1, y=1)) == []     # another name, the same value
    assert settle((text, other), obj("A", _x=1, y=1), obj("A", x_=2, y=1)) == (None if seen else ["`x_` of `A`"])


def test_a_private_field_that_became_public_under_nearly_its_name():
    texts = "class A { private _a = 1; }", "class A { a = 1; }"
    assert settle(texts, obj("A", _a=1), obj("A", a=1)) == [] and settle(texts, obj("A", _a=1), obj("A", a=2)) is None


@runs
def test_this_of_a_subclass_that_was_not_read(tmp_path, make_cfg):
    old = "export class Base {\n  private a = 1;\n  run(f: () => number) {\n    return f();\n  }\n}\n"
    new = old.replace("  run", "  private b = 2;\n  run").replace("return f()", "this.b++;\n    return f()")
    test = suite('class Sub extends Base { c = 1; }\ntest("run", () => { new Sub().run(() => 1); });', "Base")
    s = shape(old, new)
    s.owner = "Base"
    one, two = obj("Sub", a=1, c=1), obj("Sub", a=1, b=2, c=1)
    out = [{"k": "return", "v": val(1), "state": {"args": None, "self": x}} for x in (one, two)]
    assert js_shape.settle(*out, s).private == ["`b` of `Base`"]
    assert js_shape.settle(*({**o, "v": o["state"]["self"]} for o in out), s) is None        # returned: any object may be that
    other = {**out[1], "state": {"args": None, "self": obj("Sub", a=1, b=2, c=2)}}
    assert js_shape.settle(out[0], other, s) is None
    s.made = True  # the outcome of a constructor
    assert js_shape.settle(*({**o, "v": o["state"]["self"], "state": {}} for o in out), s).private == ["`b` of `Base`"]
    old, new = (t.replace("  run", "  constructor() {\n    this.a = 1;%s\n  }\n  run" % x) for t, x in ((old, ""), (new, "\n    this.b = 3;")))
    r = check(tmp_path, make_cfg, old, new, test)["Base.constructor"]
    assert only_private(r, "`b` of `Base`"), r


def test_plain_objects_and_lists_are_visible():
    assert settle(INNER, {"t": "dict", "v": [[val("p"), val(1)]]}, {"t": "dict", "v": [[val("p"), val(2)]]}) is None
    assert settle(INNER, {"t": "list", "v": [val(1)]}, {"t": "list", "v": [val(2)]}) is None


def test_classes_of_other_files_and_moved_ones_are_known():
    a, b = obj("A", x=1), obj("A", x=2)

    def names(*files):
        got = js_shape.settle({"k": "return", "v": a}, {"k": "return", "v": b}, js_shape.read([(o, n, "typescript") for o, n in files]))
        return got and list(got.private)
    cls, use = "export class A { private x = 1; }", "export const f = 1;"
    assert names((use, use + ";"), (cls, cls)) == ["`x` of `A`"]
    assert names((use + cls, use), (None, cls)) == ["`x` of `A`"]
    assert names((use, use), (cls, cls), ("class A { x = 1; }",) * 2) is None  # two classes of that name


@runs
def test_an_argument_whose_private_state_the_call_changed(tmp_path, make_cfg):
    lib = "export class Pen {\n  private used = 0;\n  ink = 9;\n  spend(n: number) { this.used += n; }\n}\n"
    old = 'import { Pen } from "./pen.ts";\nexport function draw(pen: Pen) {\n  pen.spend(1);\n  return pen.ink;\n}\n'
    test = 'import test from "node:test";\nimport { Pen } from "../src/pen.ts";\nimport { draw } from "../src/m.ts";\ntest("draw", () => { draw(new Pen()); });\n'
    extra = {"src/pen.ts": lib}
    r = check(tmp_path, make_cfg, old, old.replace("spend(1)", "spend(2)"), test, extra=extra)["draw"]
    assert only_private(r, "`used` of `Pen`")
    r = check(tmp_path / "b", make_cfg, old, old.replace("spend(1)", "spend(2); pen.ink = 8"), test, extra=extra)["draw"]
    assert r.status == diff.DIFFERENT and "used" not in r.differences[0]["after"].split("argument 1")[-1], r.differences[0]


@runs
def test_a_private_difference_in_some_calls_is_no_pass(tmp_path, make_cfg):
    """The changed line also ran where nothing differs. Still no pass: a later call may read what was stored otherwise."""
    old = "export class Bag {\n  private rows: number[] = [];\n  add(n: number) {\n    if (n > -9) this.rows.push(n);\n  }\n}\n"
    r = check(tmp_path, make_cfg, old, old.replace("n > -9", "n > 0"))["Bag.add"]
    assert only_private(r, "`rows` of `Bag`") and "more showed no difference" in r.reason, r


@runs
def test_the_reason_reaches_the_note_the_ledger_and_ci(tmp_path, make_cfg):
    from guardlib import ci
    r = check(tmp_path, make_cfg, READER, READER.replace("+= n;", "+= n + 1;"))["Reader.read"]
    note = diff.format_note([r])
    assert "a later call, a getter or an object handed over earlier may still show it" in note
    assert "`index` of `Reader`" in note and "neither" in note and "Nothing is known" not in note and "could not check" not in note
    cfg = make_cfg(tmp_path / "p")
    with ledger.locked(cfg.state_dir) as data:
        assert engine.record(cfg, data, [r]) == []
    assert "`index` of `Reader`" in data["findings"][0]["evidence"]
    assert data["findings"][0]["kind"] == "untested"
    assert "`index` of `Reader`" in ci.report(cfg, ci.Outcome("base", results=[r]))


def test_values_that_print_the_same_are_told_apart_by_kind():
    a, b = {"t": "list", "v": [val(45)]}, {"t": "typed", "cls": "Uint8Array", "v": [45]}
    before, after = node_diff.pair_text({"k": "return", "v": a}, {"k": "return", "v": b})
    assert "array [45]" in before and "Uint8Array [45]" in after
    before, after = node_diff.pair_text(*({"k": "return", "v": val(1), "state": {"self": obj("A", s=x)}} for x in (a, b)))
    assert "this.s = array [45]" in before and "this.s = Uint8Array [45]" in after
