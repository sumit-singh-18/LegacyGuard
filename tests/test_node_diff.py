"""M5 step 4: OLD-A/OLD-B/NEW Node runs compared on the guard side (runner/node_diff.py)."""
import shutil
from pathlib import Path

import pytest

from runner import node_diff

FIX = Path(__file__).resolve().parent / "fixtures" / "ts" / "plain"
pytestmark = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"),
                                reason="node with TypeScript type stripping not installed")


def trees(tmp_path, old_text, new_text, name="src/fee.ts"):
    for side, text in (("old", old_text), ("new", new_text)):
        root = tmp_path / side
        shutil.copytree(FIX, root)
        (root / name).write_text(text)
    return str(tmp_path / "old"), str(tmp_path / "new")


BASE = (FIX / "src" / "fee.ts").read_text()
LATE = [{"id": i, "args": [d, 100]} for i, d in enumerate([0, 3, 6, 9, 30])]


def test_behaviour_change_is_different_with_a_counterexample(tmp_path):
    old, new = trees(tmp_path, BASE, BASE.replace("balance * 0.1 + days", "balance * 0.2 + days"))
    r = node_diff.check(old, new, "src/fee.ts", "lateFee", LATE, [15], [15])
    assert r.status == "different"
    assert r.counterexample["old"]["v"] != r.counterexample["new"]["v"]
    assert "lateFee(6, 100)" in r.reason


def test_same_behaviour_with_every_changed_line_run_is_verified(tmp_path):
    old, new = trees(tmp_path, BASE, BASE.replace("balance * 0.1 + days", "days + balance * 0.1"))
    r = node_diff.check(old, new, "src/fee.ts", "lateFee", LATE, [15], [15])
    assert r.status == "verified", r.reason


def test_unreached_changed_line_is_untested(tmp_path):
    old, new = trees(tmp_path, BASE, BASE.replace("balance * 0.1 + days", "days + balance * 0.1"))
    r = node_diff.check(old, new, "src/fee.ts", "lateFee", [{"id": 1, "args": [1, 100]}], [15], [15])
    assert r.status == "untested"
    assert "never ran" in r.reason and r.unreached == {"old": [15], "new": [15]}


def test_blocked_inputs_are_not_compared(tmp_path):
    old, new = trees(tmp_path, BASE, BASE.replace("return 1; }", "return 2; }"))
    r = node_diff.check(old, new, "src/fee.ts", "saves", [{"id": 1, "args": ["a"]}], [24], [24])
    assert r.status == "untested" and r.reason.startswith("needs file write")


def test_noise_in_old_is_not_compared(tmp_path):
    noisy = BASE + "\nlet n = 0;\nexport function counter(x: number) { n += 1; return x + n; }\n"
    old, new = trees(tmp_path, noisy, noisy)
    # the same process keeps module state: inputs 1 and 2 see n=1 and n=2 in every run, so they agree
    r = node_diff.check(old, new, "src/fee.ts", "counter", [{"id": 1, "args": [1]}, {"id": 2, "args": [1]}], [], [])
    assert r.status == "verified" and r.compared == 2


def test_endless_loop_times_out_without_hanging(tmp_path):
    loop = BASE + "\nexport function spin(x: number) { while (x > 0) {} return x; }\n"
    old, new = trees(tmp_path, loop, loop)
    out = node_diff.run_tree(new, "src/fee.ts", "spin", [{"id": 1, "args": [0]}, {"id": 2, "args": [1]},
                                                         {"id": 3, "args": [0]}], item_timeout_s=0.5)
    assert [o["k"] for o in out] == ["return", "timeout", "return"]


def _harness(tmp_path, body, target="src/fee.ts::Account.charge"):
    p = tmp_path / "h.ts"
    p.write_text(f'import {{ Account }} from "@tree/src/fee";\nexport const TARGET = "{target}";\n{body}\n')
    return str(p)


GOOD = "export function generate(rng: any) { return { self: new Account(rng.int(0, 500)), args: [rng.int(0, 200)] }; }"


def test_valid_harness_reports_reach(tmp_path):
    h = _harness(tmp_path, GOOD)
    r = node_diff.validate_harness(str(FIX), "src/fee.ts", "Account.charge", h, [7, 9], samples=20)
    assert r["valid"], r["text"]
    assert r["reach"]["reached"] == [7, 9]


def test_harness_refusals(tmp_path):
    wrong = node_diff.validate_harness(str(FIX), "src/fee.ts", "Account.charge",
                                       _harness(tmp_path, GOOD, target="src/fee.ts::x"), [7], samples=5)
    assert "TARGET must be" in wrong["text"]
    impure = node_diff.validate_harness(str(FIX), "src/fee.ts", "Account.charge", _harness(
        tmp_path, "let c = 0;\nexport function generate(rng: any) { c += 1; return { self: new Account(c), args: [1] }; }"),
        [7], samples=5)
    assert not impure["valid"] and "not deterministic" in impure["text"]
    broken = node_diff.validate_harness(str(FIX), "src/fee.ts", "Account.charge", _harness(
        tmp_path, "export function generate(rng: any) { if (rng.bool(0.9)) throw new Error('no'); "
                  "return { self: new Account(1), args: [1] }; }"), [7], samples=20)
    assert not broken["valid"] and "got past the harness" in broken["text"]


def test_mutants_keep_line_numbers_and_skip_strings():
    src = 'function f(a: number) {\n  if (a > 3 && a !== 9) { return "x > y"; }\n  return a * 2; // a + b\n}\n'
    ms = node_diff.mutants(src, [2, 3], k=8)
    assert ms and all(m["source"].count("\n") == src.count("\n") for m in ms)
    assert {m["line"] for m in ms} == {2, 3}
    assert all('"x > y"' in m["source"] and "// a + b" in m["source"] for m in ms)
    assert ("*", "/") in {(m["from"], m["to"]) for m in ms}


def test_mutant_score_kills_with_good_inputs_not_with_weak_ones(tmp_path):
    items = LATE
    old = node_diff.run_tree(str(FIX), "src/fee.ts", "lateFee", items)
    good = node_diff.mutant_score(str(FIX), "src/fee.ts", "lateFee", items, old, [14, 15])
    assert good["total"] >= 4 and good["killed"] >= good["total"] - 2, good
    weak_items = [{"id": 1, "args": [0, 100]}]
    weak_old = node_diff.run_tree(str(FIX), "src/fee.ts", "lateFee", weak_items)
    weak = node_diff.mutant_score(str(FIX), "src/fee.ts", "lateFee", weak_items, weak_old, [14, 15])
    assert weak["killed"] < good["killed"]


QUOTES = (FIX / "src" / "quotes.ts").read_text()
QH = str(FIX / "quotes.harness.ts")
QITEMS = [{"id": i, "harness": QH, "seed": str(i)} for i in range(30)]


def test_fake_http_client_via_harness_different_and_verified(tmp_path):
    old, new = trees(tmp_path, QUOTES, QUOTES.replace("/ 100;", "/ 1000;"), name="src/quotes.ts")
    r = node_diff.check(old, new, "src/quotes.ts", "priceOf", QITEMS, [10], [10])
    assert r.status == "different" and r.counterexample["recipe"]
    old, new = trees(tmp_path / "b", QUOTES, QUOTES.replace("res.status !== 200", "200 !== res.status"),
                     name="src/quotes.ts")
    r = node_diff.check(old, new, "src/quotes.ts", "priceOf", QITEMS, [7], [7])
    assert r.status == "verified", r.reason


def test_fake_records_requests_so_a_url_change_is_different(tmp_path):
    # the fake is an argument and records each URL in its own state, so a changed request is a changed effect
    old, new = trees(tmp_path, QUOTES, QUOTES.replace("encodeURIComponent(sku)", "sku"), name="src/quotes.ts")
    r = node_diff.check(old, new, "src/quotes.ts", "priceOf", QITEMS, [6], [6])
    assert r.status == "different", r.reason
    assert r.counterexample["old"]["state"] != r.counterexample["new"]["state"]


def test_broken_when_the_edited_file_no_longer_loads(tmp_path):
    old, new = trees(tmp_path, BASE, BASE + "\nthrow new Error('boom at load');\n")
    r = node_diff.check(old, new, "src/fee.ts", "lateFee", LATE, [15], [15])
    assert r.status == "broken" and "boom at load" in r.reason


def test_enum_in_the_target_file_is_transformed_and_lines_map_back(tmp_path):
    src = "enum Tier { Low, High }\n" + BASE  # every line of BASE moves down by one
    old, new = trees(tmp_path, src, src)
    (a, b) = node_diff.run_tree(new, "src/fee.ts", "lateFee", [{"id": 1, "args": [3, 100]}, {"id": 2, "args": [9, 100]}])
    assert a["k"] == b["k"] == "return"
    assert 16 in b["lines"] and 16 not in a["lines"] and 18 in a["lines"]


def test_paths_inside_the_check_are_not_a_change(tmp_path):
    """2026-12-16: the two trees and each run's working folder have different paths; a function returning one reads the same."""
    src = BASE + "\nexport function where(x: number) { return [process.cwd(), import.meta.dirname + '/data', x]; }\n"
    old, new = trees(tmp_path, src, src.replace("'/data', x]", "'/data', x + 0]"))
    items = [{"id": 1, "args": [1]}, {"id": 2, "args": [2]}]
    r = node_diff.check(old, new, "src/fee.ts", "where", items, [], [])
    assert r.status == "verified" and r.compared == 2, (r.reason, r.counterexample)
    old, new = trees(tmp_path / "b", src, src.replace("'/data', x]", "'/other', x]"))
    assert node_diff.check(old, new, "src/fee.ts", "where", items, [], []).status == "different"
