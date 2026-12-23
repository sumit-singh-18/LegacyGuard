"""M5: a TS/JS edit end to end through the PostToolUse hook (engine.targets_for -> diff.run -> node_diff)."""
from __future__ import annotations

import json
import sys

import pytest

from conftest import PLUGIN, write_tree
from guardlib import engine, ledger
from runner import diff, node_diff, ts_inputs

pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"),
                                reason="node with TypeScript type stripping not installed")

PRICING = '''export interface Line { price: number; qty: number }

export function total(lines: Line[]): number {
  let sum = 0;
  for (const l of lines) {
    sum += l.price * l.qty;
  }
  return sum;
}

export function discount(amount: number, vip: boolean): number {
  if (vip && amount > 100) {
    return amount * 0.9;
  }
  return amount;
}

export class Cart {
  items: number[] = [];
  constructor(public owner: string) {}
  add(n: number): number {
    this.items.push(n);
    return this.items.length;
  }
}
'''
TEST = '''import { discount, total } from "../src/pricing";
discount(150, true);
discount(50, false);
total([{ price: 2, qty: 3 }]);
'''


def _hook(tmp_path, make_cfg, monkeypatch, new_text):
    sys.path.insert(0, str(PLUGIN / "scripts"))
    try:
        import _common
        import post_edit
    finally:
        sys.path.remove(str(PLUGIN / "scripts"))
    files = {"src/pricing.ts": PRICING, "tests/pricing.test.ts": TEST}
    root = write_tree(tmp_path / "p", {**files, "src/pricing.ts": new_text})
    cfg = make_cfg(root, behavioral_diff={"mutants": 4})
    write_tree(cfg.state_dir / "baseline", files)
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    monkeypatch.setattr(post_edit, "load_guard", lambda event, fp=None: (str(root), cfg))
    event = {"tool_input": {"file_path": str(root / "src/pricing.ts")}, "cwd": str(root)}
    return _common, post_edit, event, cfg


def test_guarded_source_rules():
    class C:
        scope = ["."]
        raw = {}
    for rel, want in [("src/a.ts", True), ("src/a.mjs", True), ("src/a.test.ts", False), ("src/a.d.ts", False),
                      ("node_modules/x/a.js", False), ("__tests__/a.ts", False), ("dist/a.js", False)]:
        assert engine._node_source(rel) is want, rel


def test_behaviour_change_wakes_with_a_counterexample(tmp_path, make_cfg, monkeypatch):
    _common, post_edit, event, cfg = _hook(tmp_path, make_cfg, monkeypatch, PRICING.replace("amount * 0.9", "amount * 0.8"))
    with pytest.raises(_common.Wake) as woke:
        post_edit.handle(event)
    text = str(woke.value)
    assert "behavior difference" in text and "src/pricing.ts::discount" in text
    assert "discount(150, true)" in text and "returns 135" in text and "returns 120" in text
    with ledger.locked(cfg.state_dir) as data:
        assert any(f["kind"] == "behavior_difference" and f["item"] == "discount" for f in data["findings"])


def test_same_behaviour_is_a_note_with_reach_and_planted_bugs(tmp_path, make_cfg, monkeypatch):
    _common, post_edit, event, cfg = _hook(tmp_path, make_cfg, monkeypatch,
                                           PRICING.replace("sum += l.price * l.qty;", "sum += l.qty * l.price;"))
    out = post_edit.handle(event)
    note = out["hookSpecificOutput"]["additionalContext"]
    assert "ran src/pricing.ts::total before and after this edit: no difference" in note
    assert "planted" in note.lower() or "bugs" in note.lower()


def test_method_gets_a_receiver_and_state_change_is_different(tmp_path, make_cfg, monkeypatch):
    _common, post_edit, event, cfg = _hook(tmp_path, make_cfg, monkeypatch,
                                           PRICING.replace("this.items.push(n);", "this.items.push(n, n);"))
    with pytest.raises(_common.Wake) as woke:
        post_edit.handle(event)
    text = str(woke.value)
    assert "Cart.add" in text and "new Cart(" in text


def test_comment_only_edit_gives_nothing(tmp_path, make_cfg, monkeypatch):
    _common, post_edit, event, cfg = _hook(tmp_path, make_cfg, monkeypatch,
                                           PRICING.replace("return amount;", "return amount; // unchanged"))
    assert post_edit.handle(event) is None


def test_targets_for_a_ts_file_skip_python_parts(tmp_path, make_cfg):
    files = {"src/pricing.ts": PRICING}
    root = write_tree(tmp_path / "p", {"src/pricing.ts": PRICING.replace("> 100", ">= 100")})
    cfg = make_cfg(root)
    write_tree(cfg.state_dir / "baseline", files)
    with ledger.locked(cfg.state_dir) as data:
        ts = engine.targets_for(cfg, "src/pricing.ts", data)
    assert [t.qualname for t in ts] == ["discount"]
    results = diff.run(cfg, str(cfg.state_dir / "baseline"), str(root), ts)
    assert results[0].status in (diff.DIFFERENT, diff.DONE, diff.UNTESTED)


STORE = '''interface Prices { get(sku: string): number | undefined }
export class Store {
  constructor(private prices: Prices) {}
  price(sku: string): number { return this.prices.get(sku) ?? 0; }
}

export function quote(store: Store, sku: string, qty: number): number {
  const p = store.price(sku);
  if (p > 50) {
    return p * qty * 0.95;
  }
  return p * qty;
}
'''
QUOTE_HARNESS = '''import { Store } from "@tree/src/store";
export const TARGET = "src/store.ts::quote";
export function generate(rng: any) {
  const m = new Map<string, number>([["a", rng.int(0, 100)], ["b", rng.int(0, 100)]]);
  return { args: [new Store(m), rng.choice(["a", "b", "c"]), rng.int(0, 5)] };
}
'''


def test_harness_request_submit_and_use_for_a_ts_target(tmp_path, make_cfg, monkeypatch):
    from guardlib import harness
    sys.path.insert(0, str(PLUGIN / "scripts"))
    try:
        import _common
        import post_edit
    finally:
        sys.path.remove(str(PLUGIN / "scripts"))
    new = STORE.replace("* 0.95", "* 0.9")
    root = write_tree(tmp_path / "p", {"src/store.ts": new})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0}, harness={"request": "note"})
    write_tree(cfg.state_dir / "baseline", {"src/store.ts": STORE})
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    monkeypatch.setattr(post_edit, "load_guard", lambda event, fp=None: (str(root), cfg))
    event = {"tool_input": {"file_path": str(root / "src/store.ts")}, "cwd": str(root)}
    note = post_edit.handle(event)["hookSpecificOutput"]["additionalContext"]
    assert "could not check src/store.ts::quote" in note and "harness_request" in note
    req = harness.request_text(cfg, harness.find_target(cfg, "src/store.ts::quote"))
    assert "TypeScript generator harness" in req and 'from "@tree/src/store"' in req
    rep = harness.submit(cfg, "src/store.ts::quote", QUOTE_HARNESS)
    assert rep.startswith("Valid") and "Stored" in rep
    assert (cfg.state_dir / "harnesses" / "ts").is_dir()
    with ledger.locked(cfg.state_dir) as data:
        data["harness_asked"] = []
    with pytest.raises(_common.Wake) as woke:
        post_edit.handle(event)
    assert "quote(" in str(woke.value) and "[harness" in str(woke.value)


RATES = '''export class Rate {
  constructor(public pct: number) {}
}
'''
APPLY = '''import { Rate } from "./rate";

export class Cart {
  constructor(public total: number) {}
}

export function apply(cart: Cart, rate: Rate): number {
  if (rate.pct > 10) {
    return cart.total - 10;
  }
  return cart.total;
}
'''


def test_class_typed_parameters_are_built_through_constructors(tmp_path, make_cfg, monkeypatch):
    _common, post_edit, event, cfg = None, None, None, None
    sys.path.insert(0, str(PLUGIN / "scripts"))
    try:
        import _common
        import post_edit
    finally:
        sys.path.remove(str(PLUGIN / "scripts"))
    new = APPLY.replace("cart.total - 10", "cart.total - 11")
    root = write_tree(tmp_path / "p", {"src/apply.ts": new, "src/rate.ts": RATES})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0})
    write_tree(cfg.state_dir / "baseline", {"src/apply.ts": APPLY, "src/rate.ts": RATES})
    with ledger.locked(cfg.state_dir) as data:
        data["baseline_ok"] = True
    monkeypatch.setattr(post_edit, "load_guard", lambda event, fp=None: (str(root), cfg))
    event = {"tool_input": {"file_path": str(root / "src/apply.ts")}, "cwd": str(root)}
    with pytest.raises(_common.Wake) as woke:
        post_edit.handle(event)
    text = str(woke.value)
    assert "apply(" in text and "Cart" in text and "Rate" in text


FEE = '''export class Plan {
  constructor(public name: string) {}
}

export function fee(days: number): number {
  if (days > 5) {
    return 1;
  }
  return 0;
}

export function feeTwice(days: number): number {
  return fee(days) + fee(days);
}
'''
BILL = '''import { fee as f } from "./fee";

export function bill(days: number): number {
  return f(days) * 10;
}

export function unrelated(days: number): number {
  return days;
}
'''


def test_callers_of_an_edited_function_are_found_and_judged_on_its_lines(tmp_path, make_cfg):
    from guardlib import engine
    from runner import diff as differ, node_diff
    new = FEE.replace("return 1;", "return 2;")
    root = write_tree(tmp_path / "p", {"src/fee.ts": new, "src/bill.ts": BILL})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0})
    write_tree(cfg.state_dir / "baseline", {"src/fee.ts": FEE, "src/bill.ts": BILL})
    targets = engine.targets_for(cfg, "src/fee.ts", {})
    assert [(t.file, t.qualname, t.via) for t in targets] == [
        ("src/fee.ts", "fee", ""), ("src/fee.ts", "feeTwice", "calls fee"), ("src/bill.ts", "bill", "calls fee")]
    results = {r.qualname: r for r in node_diff.run_targets(cfg, str(cfg.state_dir / "baseline"), str(root), targets)}
    bill = results["bill"]
    assert bill.status == differ.DIFFERENT
    assert any(d["call"] == "bill(10)" and d["before"].endswith("10") and d["after"].endswith("20")
               for d in bill.differences), bill.differences
    assert bill.statements_reached == 2 and not bill.unreached_note  # fee's line 7, in fee.ts (a transformed file)
    assert results["feeTwice"].status == differ.DIFFERENT


TYPED = """import type { Order as Ord } from "./types";

export function score(o: Ord, seen: Set<string>, rates: Map<string, number>, at: Date): number {
  if (o.kind === "bulk" && rates.size > 0) {
    return o.qty * 2 + at.getUTCDate();
  }
  return seen.size;
}
"""
TYPES = """export type Kind = "bulk" | "single";
interface Base { qty: number }
export interface Order extends Base { kind: Kind; note?: string }
"""


def test_imported_interfaces_maps_sets_and_dates_are_built(tmp_path, make_cfg):
    from guardlib import engine
    from runner import diff as differ, node_diff
    root = write_tree(tmp_path / "p", {"src/score.ts": TYPED.replace("* 2", "* 3"), "src/types.ts": TYPES})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0})
    base = write_tree(cfg.state_dir / "baseline", {"src/score.ts": TYPED, "src/types.ts": TYPES})
    (r,) = node_diff.run_targets(cfg, str(base), str(root), engine.targets_for(cfg, "src/score.ts", {}))
    assert r.status == differ.DIFFERENT, r.reason
    call = r.differences[0]["call"]
    assert '"kind": "bulk"' in call and "new Map([[" in call and "new Set(" in call and 'new Date("' in call


METER = """export class Meter {
  read(n: number): number {
    return n + 1;
  }
  twice(n: number): number { return this.read(n) * 2; }
}
"""
USE = """import { Meter } from "./meter";
import * as m from "./meter";
export function total(n: number): number { return new Meter().read(n); }
export function report(n: number): string { return "t" + total(n); }
export function other(q: { twice(n: number): number }): number { return 1; }
"""


def test_method_callers_and_callers_of_callers(tmp_path, make_cfg):
    from guardlib import engine
    from runner import diff as differ, node_diff
    root = write_tree(tmp_path / "p", {"src/meter.ts": METER.replace("n + 1", "n + 2"), "src/use.ts": USE})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0})
    base = write_tree(cfg.state_dir / "baseline", {"src/meter.ts": METER, "src/use.ts": USE})
    targets = engine.targets_for(cfg, "src/meter.ts", {})
    assert [(t.qualname, t.via) for t in targets] == [
        ("Meter.read", ""), ("Meter.twice", "calls Meter.read"), ("total", "calls Meter.read"),
        ("report", "calls total, which calls Meter.read")]
    for r in node_diff.run_targets(cfg, str(base), str(root), targets):
        assert r.status == differ.DIFFERENT and r.statements_reached == 2, (r.qualname, r.reason)


def test_a_method_name_shared_by_two_classes_needs_a_declared_receiver(tmp_path, make_cfg):
    from guardlib import engine
    new = METER.replace("n + 1", "n + 2")
    other = "export class Book { read(n: number): number { return n; } }\n"
    use = """import { Meter as M } from "./meter";
import { Book } from "./book";
export function made(n: number): number { const m = new M(); return m.read(n); }
export function given(m: M, n: number): number { return m.read(n); }
export function book(b: Book, n: number): number { return b.read(n); }
export function both(m: M, b: Book): number { return b.read(1); }
export function unknown(x: any): number { return x.read(1); }
"""
    root = write_tree(tmp_path / "p", {"src/meter.ts": new, "src/use.ts": use, "src/book.ts": other})
    cfg = make_cfg(root)
    write_tree(cfg.state_dir / "baseline", {"src/meter.ts": METER, "src/use.ts": use, "src/book.ts": other})
    assert [t.qualname for t in engine.targets_for(cfg, "src/meter.ts", {})] == ["Meter.read", "Meter.twice", "made", "given"]


def test_removed_and_renamed_functions_are_named(tmp_path, make_cfg, monkeypatch):
    new = PRICING.replace("export function discount(", "export function rebate(")
    _common, post_edit, event, cfg = _hook(tmp_path, make_cfg, monkeypatch, new)
    write_tree(tmp_path / "p", {"src/shop.ts": "import { discount as d } from './pricing';\nexport const pay = (n: number) => d(n, true);\n",
                                "src/other.ts": "import { total } from './pricing';\n// discount\nexport const t = total;\n"})
    note = post_edit.handle(event)["hookSpecificOutput"]["additionalContext"]
    assert "src/pricing.ts no longer has `discount` (now `rebate`)" in note
    assert "Still importing `discount` from it: " in note and "src/shop.ts" in note and "src/other.ts" not in note
    assert post_edit.handle(event) is None  # said once


def test_removed_note_rules(tmp_path):
    from runner import ts_inputs
    before = "export class A { m() { return 1; } }\nexport function f() { return 1; }\nexport function g() { return 2; }\n"
    root = str(write_tree(tmp_path / "q", {"a.ts": before}))
    note = ts_inputs.removed_note(root, "a.ts", before, "export function g() { return 2; }\nexport { f } from './b';\n")
    assert "`A`" in note and "A.m" not in note and "`f` (the name is still there" in note and "`g`" not in note
    assert ts_inputs.removed_note(root, "a.ts", before, before + "export function h() { return 3; }\n") is None
    assert ts_inputs.removed_note(root, "a.ts", before, "export function g( {") is None


def test_values_for_open_and_function_types():
    ts_inputs.TYPES.clear()
    ts_inputs.CLASSES.clear()
    def pool(ann, consts=()):
        return ts_inputs._pool(ann, None, list(consts))
    for ann in ("unknown", "any", "T", "TValue"):
        assert {json.dumps(v) for v in ("a", 1, True, None, [], {})} <= {json.dumps(v) for v in pool(ann)}, ann
    assert pool("readonly unknown[]") and pool("Tree") == []  # a type nobody declared is no type parameter
    assert pool("() => void") == [{"t": "js_fn", "v": ts_inputs.NONE}]
    assert pool("(a: string) => string | undefined")[:2] == [{"t": "js_fn"}, {"t": "js_fn", "v": ""}]
    assert pool("(x: unknown) => x is string")[1:] == [{"t": "js_fn", "v": True}, {"t": "js_fn", "v": False}]
    assert pool("new (a: string) => Foo") == []
    kinds = {v["t"] for v in pool("Date | (() => Date)")}
    assert kinds == {"js_date", "js_fn"}
    assert ts_inputs._split("Map<string, () => void> | null", "|") == ["Map<string, () => void>", "null"]
    assert ts_inputs.constants(["const re = /02/; x = 007 + 1.5;"]) and ts_inputs.edit_values("x", ["if (x === 02) return"]) == []
