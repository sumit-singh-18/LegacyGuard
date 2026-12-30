"""TS/JS: a pass says how sure it is, by the rules of a Python pass (guardlib/assurance.py through runner/js_rating.py)."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import types

import pytest

from conftest import PLUGIN, write_tree
from guardlib import assurance, baseline, ci, engine, harness, ledger, sessionmap
from runner import diff, js_rating, node_diff

node_only = pytest.mark.skipif(node_diff.typescript_support() not in ("strip", "transform"),
                               reason="node with TypeScript type stripping not installed")


def V(x):
    return {"t": "bool", "v": x} if isinstance(x, bool) else {"t": "v", "v": x}


def rec(**fields):
    return {"t": "dict", "v": [[V(k), v] for k, v in fields.items()]}


def ret(v, lines=(1,), **more):
    return {"k": "return", "v": v, "lines": list(lines), "state": {"args": None, "self": None}, **more}


def judged(old, new=None, old_lines=(1,), new_lines=(1,), items=None, killed=0, total=0, shape=None, **fields):
    """A Result for made-up outcomes of harness samples, judged by the ordinary comparison and rated."""
    new = new or old
    items = items or [{"id": i, "harness": "h", "seed": str(i), "source": "harness"} for i in range(len(old))]
    res = node_diff.compare(old, old, new, items, list(old_lines), list(new_lines), "f", shape)
    res.outcomes = {"old_a": old, "old_b": old, "new": new}
    r = diff.Result("src/a.ts", "f", {"verified": diff.DONE, "different": diff.DIFFERENT}.get(res.status, diff.UNTESTED), "h", res.reason)
    r.mutants_killed, r.mutants_total, r.overlooked = killed, total, dict(res.overlooked)
    for k, v in fields.items():
        setattr(r, k, v)
    js_rating.rate(r, (items, res, list(old_lines), list(new_lines)))
    return r


# ---------------------------------------------------------------- shapes and species

def test_every_kind_of_the_encoder_is_known():
    text = (PLUGIN / "runners" / "node" / "lgcanon.mjs").read_text()
    code = "\n".join(x for x in text.split("export function decode")[0].split("\n") if not x.strip().startswith("//"))
    kinds = set(re.findall(r'\bt: "(\w+)"', code))
    assert {"map", "error", "unread", "typed"} <= kinds and kinds == set(js_rating.KINDS)


DISTINCT = [
    V(None), {"t": "undefined"}, V(True), V(False), V(0), V(1), V(-1), {"t": "float", "v": "1.5"}, {"t": "float", "v": "nan"}, V(""), V("a"), V("ab"),
    {"t": "bigint", "v": "1"}, {"t": "symbol", "v": "a"}, {"t": "js_date", "v": "Invalid Date"}, {"t": "js_date", "v": "2026-01-01T00:00:00.000Z"},
    {"t": "list", "v": []}, {"t": "list", "v": [V(True)]}, {"t": "list", "v": [V(False)]}, {"t": "list", "v": [{"t": "hole"}]}, {"t": "list", "v": [{"t": "undefined"}]},
    {"t": "list", "v": [], "cls": "Stack"}, {"t": "list", "v": [], "own": rec(index=V(1))}, {"t": "set", "v": []}, {"t": "map", "v": []}, rec(),
    {"t": "map", "v": [[V("a"), V(1)]]}, {"t": "map", "v": [[V("a"), V(True)]]}, rec(a=V(1)), rec(b=V(1)), rec(a=V("x")), rec(a={"t": "undefined"}),
    {"t": "obj", "cls": "A", "state": rec(a=V(1))}, {"t": "obj", "cls": "B", "state": rec(a=V(1))}, {"t": "obj", "cls": "A", "state": rec(a=V(None))},
    {"t": "typed", "cls": "Uint8Array", "v": [1]}, {"t": "typed", "cls": "Int8Array", "v": [1]}, {"t": "typed", "cls": "Int8Array", "v": [-1]},
    {"t": "typed", "cls": "Int8Array", "v": []}, {"t": "buffer", "cls": "ArrayBuffer", "v": [1]}, {"t": "buffer", "v": "detached"},
    {"t": "error", "cls": "TypeError", "v": "no"}, {"t": "error", "cls": "RangeError", "v": "no"}, {"t": "error", "cls": "TypeError", "v": "no", "state": rec(code=V("E"))},
    {"t": "error", "cls": "TypeError", "v": "no", "ctor": "Mine"}, {"t": "regexp", "v": "/a/"}, {"t": "promise"}, {"t": "cycle"}, {"t": "deep"}, {"t": "unread", "v": "x"},
    {"t": "callable", "v": "f"}, {"t": "class", "v": "f"}, {"t": "news", "v": 1}, {"t": "news", "v": 2},
]


def test_shapes_do_not_collapse_and_show_no_value():
    shapes = [repr(js_rating.shape(c)) for c in DISTINCT]
    twice = {s for s in shapes if shapes.count(s) > 1}
    assert not twice, twice
    same = [(V(3), V(99)), (V("abc"), V("xyz")), (rec(a=V(1), b=V("q")), rec(a=V(7), b=V("r"))), ({"t": "js_date", "v": "2026"}, {"t": "js_date", "v": "2027"}),
            ({"t": "map", "v": [[V("a"), V(1)]]}, {"t": "map", "v": [[V("b"), V(2)]]}), ({"t": "typed", "cls": "Int8Array", "v": [1, 2]}, {"t": "typed", "cls": "Int8Array", "v": [3, 4]})]
    assert all(js_rating.shape(a) == js_rating.shape(b) for a, b in same)


def test_a_species_is_lines_ending_and_shape():
    sig = js_rating.signature
    thrown = {"k": "raise", "type": "TypeError", "v": "x", "lines": [1]}
    assert sig(ret(V(1), [1, 9]), [1]) == sig(ret(V(2), [1]), [1]) != sig(ret(V(2), []), [1])  # line 9 did not change
    many = [ret(V(1)), ret(V(1), awaited=True), thrown, {**thrown, "awaited": True}, {**thrown, "type": "RangeError"}, {**thrown, "own": rec(code=V("E"))},
            {**thrown, "ctor": "Mine"}, ret({"t": "callable", "v": "g"}, then=ret(V(1))), ret({"t": "callable", "v": "g"}, then={"k": "raise", "type": "E", "v": ""})]
    assert len({sig(o, [1]) for o in many}) == len(many)
    assert sig({**thrown, "v": "another text"}, [1]) == sig(thrown, [1])


# ---------------------------------------------------------------- the rules

def test_the_same_record_and_thresholds_as_python():
    old = [ret(V(i + 1)) for i in range(60)]
    r = judged(old, killed=6, total=8)
    assert r.assurance == assurance.record(["x"] * 60, True, 6, 8) and (r.strength, r.verdict) == ("strong", "verified(strong)")
    assert judged(old[:59], killed=6, total=8).strength == "moderate"
    assert judged(old, killed=3, total=8).strength == "moderate"
    apart = [ret({"t": "class", "v": str(i)}) for i in range(60)]
    assert judged(apart, killed=3, total=8).strength == "weak"
    once = [*old[:59], ret(V(None))]
    assert judged(once, killed=8, total=8).assurance["f1"] == 1


def test_without_generator_samples_only_planted_bugs_count():
    old = [ret(V(i)) for i in range(100)]
    grid = [{"id": i, "args": [i], "source": "grid"} for i in range(100)]
    for killed, total, want in ((8, 8, "moderate"), (4, 4, "moderate"), (3, 3, "weak"), (3, 8, "weak"), (0, 0, "weak")):
        r = judged(old, items=grid, killed=killed, total=total)
        assert (r.strength, r.assurance["samples"], r.assurance["u_hat"]) == (want, "none", None), (killed, total)


def test_no_rating_where_there_is_no_pass():
    old = [ret(V(1), [1]) for _ in range(60)]
    r = judged(old, old_lines=(1, 2))
    assert (r.status, r.strength, r.verdict, r.assurance["strength"]) == (diff.UNTESTED, "", "unreached", None)
    r = judged(old, [ret(V(2)) for _ in old])
    assert (r.strength, r.verdict, r.assurance["strength"]) == ("", "different", None)
    r = judged([{"id": i, "k": "setup_failed", "error": "x"} for i in range(60)])
    assert (r.strength, r.verdict, r.assurance["n"], r.assurance["strength"]) == ("", "untestable", 0, None)
    r = diff.Result("a.ts", "f", diff.UNTESTED, "h", "Node.js is not installed")
    js_rating.rate(r, None)
    assert (r.strength, r.verdict, r.assurance) == ("", "untestable", {})


def test_what_the_node_check_knows_less_about_lowers_the_rating():
    old = [ret(V(1)) for _ in range(80)]
    assert judged(old, killed=8, total=8).strength == "strong"
    assert judged(old, killed=0, total=3).strength == "weak"  # untested for Python: the inputs notice nothing
    assert judged(old, killed=8, total=8, reach_note=node_diff.LOOSE_NOTE).strength == "moderate"
    partly = [*old[:60], *(ret(V(1), partial=True) for _ in range(20))]
    r = judged(partly, killed=8, total=8)
    assert r.assurance["f1"] == 20 and r.strength == "moderate"
    unread = [*old[:50], *(ret(V(1), cut=True) for _ in range(30))]
    assert judged(unread, killed=8, total=8).assurance["n"] == 50


class Renamed:
    """Stands for runner.js_shape.Shape: `Old` is now called `New`."""
    passed_on, owner, made, known = (), "", False, frozenset()
    classes = {"New": "Old"}
    renamed, added, removed, shown, held, private = {}, frozenset(), frozenset(), frozenset(), frozenset(), {}


def test_overlooked_differences_are_no_evidence():
    def obj(name):
        return {"t": "obj", "cls": name, "state": rec()}
    old = [ret(V(1)) for _ in range(60)] + [ret(obj("Old")) for _ in range(60)]
    new = [ret(V(1)) for _ in range(60)] + [ret(obj("New")) for _ in range(60)]
    r = judged(old, new, killed=8, total=8, shape=Renamed())
    assert r.status == diff.DONE and r.assurance["n"] == 60 and r.assurance["species"] == 1
    old = [ret(V(1), []) for _ in range(60)] + old[60:]  # only the overlooked calls ran the changed line
    r = judged(old, [ret(V(1), []) for _ in range(60)] + new[60:], killed=8, total=8, shape=Renamed())
    assert r.status == diff.DONE and r.strength == "weak"


# ---------------------------------------------------------------- planted bugs

def score(monkeypatch, runs, old=None, control=None, **kw):
    """mutant_score of made-up runs: the old code itself first (default: as OLD-A), then one per planted bug."""
    old = old or [{"id": 0, "k": "return", "v": 1, "ms": 1}]
    left = iter([control or old, *runs])
    monkeypatch.setattr(node_diff, "run_tree", lambda *a, **k: next(left))
    monkeypatch.setattr(node_diff.Path, "read_text", lambda *a, **k: "")
    plan = [{"line": 1, "col": 1, "from": "a", "to": "b", "source": ""} for _ in runs]
    got = node_diff.mutant_score("r", "f.ts", "f", [{"id": i} for i in range(len(old))], old, [1], plan=plan, **kw)
    return got["killed"], got["total"]


def outs(*values):
    return [{"id": i, "k": v} if v in ("not_run", "crash", "timeout") else {"id": i, "k": "return", "v": v} for i, v in enumerate(values)]


def test_a_planted_bug_the_time_cut_off_is_not_caught(monkeypatch):
    seen, same = outs(2), outs(1)
    assert score(monkeypatch, [seen, same]) == (1, 2)
    assert score(monkeypatch, [[{"id": 0, "k": "setup_failed", "error": "import: SyntaxError: x"}], seen]) == (1, 1)
    assert score(monkeypatch, [outs("timeout")]) == (1, 1)  # it hangs
    assert score(monkeypatch, [outs("crash"), seen]) == (1, 2)  # the process gave nothing at all: it may not be the bug
    assert score(monkeypatch, [outs("not_run"), seen]) == (1, 2)  # the check's own deadline (node_diff._run_once)
    assert score(monkeypatch, [outs("not_run")]) == (0, 0)
    two = outs(1, 1)
    assert score(monkeypatch, [outs(1, "not_run"), outs(2, "not_run"), outs(1, "crash")], old=two) == (2, 3)
    assert score(monkeypatch, [seen], old=[{"id": 0, "k": "return", "v": 1, "ms": 900}]) == (0, 0)


def test_only_inputs_on_which_the_old_code_agrees_with_itself_judge_a_planted_bug(monkeypatch):
    old = outs(1, 2, 3)
    assert score(monkeypatch, [outs(1, 7, 3), outs(1, 2, 4)], old=old, control=outs(1, 7, 3)) == (1, 2)
    assert score(monkeypatch, [outs(1, 9, 3)], old=old, judged=[0, 2]) == (0, 1)
    for control in (outs(5, 6, 7), outs("not_run", "not_run", "not_run"), outs("crash", "not_run", "not_run")):
        assert score(monkeypatch, [outs(8, 8, 8)], old=old, control=control) == (0, 0)


def test_the_wording_of_an_engine_error_does_not_catch_a_planted_bug(monkeypatch):
    """V8 quotes the source in "n + 1 is not iterable"; another kind of error, or another ending, is a difference."""
    def thrown(text, kind="TypeError"):
        return [{"id": 0, "k": "raise", "type": kind, "v": text}]
    old = thrown("n + 1 is not iterable")
    runs = [thrown("n + 2 is not iterable"), thrown("n + 1 is not iterable", "RangeError"), outs(1)]
    assert score(monkeypatch, runs, old=old) == (2, 3)
    assert score(monkeypatch, [thrown("b", "Error")], old=thrown("a", "Error")) == (1, 1)


SPARE = "  const spare = 1 + 2 + 3 + 4 + n;\n"  # no planted bug in it can show
COUNTER = "let calls = 0;\nexport function f(n: number): string {\n" + SPARE + "%s  return `${calls}:${n}`;\n}\n"
WAIT = "Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 400)"
STATEFUL = {
    "noisy": COUNTER % "  calls++;\n  if (n === 0) return `${process.pid}`;\n",
    "slow": COUNTER % f"  if (!calls) {WAIT};\n  calls++;\n",
    "blocked": COUNTER % "  calls++;\n  if (n === 0) return String(fetch('http://localhost'));\n",
}


@node_only
@pytest.mark.parametrize("name", STATEFUL)
def test_what_the_module_remembers_does_not_catch_planted_bugs(project, name):
    """One input left out of the runs, or not judged, shifts every later result of a function that counts its calls."""
    before = STATEFUL[name]
    cfg = project({"src/a.ts": before}, {"src/a.ts": before.replace("1 + 2 + 3 + 4 + n", "n + 1 + 2 + 3 + 4")})
    r = check(cfg)["f"]
    assert r.status == diff.DONE and r.mutants_killed == 0 and r.strength == "weak", (r.reason, r.mutants_killed, r.mutants_total)
    assert r.mutants_total == (0 if name == "slow" else 8)  # every process ran all the inputs, but for a slow one


@node_only
@pytest.mark.parametrize("name", STATEFUL)
@pytest.mark.parametrize("part", (False, True))
def test_the_old_code_planted_as_a_bug_is_never_caught(tmp_path, name, part):
    root = str(write_tree(tmp_path / "p", {"src/a.ts": STATEFUL[name]}))
    items = [{"id": i, "args": [i - 2], "source": "grid"} for i in range(12)]
    old, again = (node_diff.run_tree(root, "src/a.ts", "f", items) for _ in range(2))
    keep = [i for i in range(12) if old[i]["k"] == "return" and node_diff.comparable(old[i]) == node_diff.comparable(again[i])]
    kw = {"judged": keep}
    if part:  # a caller that hands over the counted inputs alone
        items, old, kw = [items[i] for i in keep], [old[i] for i in keep], {}
    same = {"line": 3, "col": 1, "from": "x", "to": "x", "source": STATEFUL[name]}
    assert node_diff.mutant_score(root, "src/a.ts", "f", items, old, [3], plan=[same, same], **kw)["killed"] == 0


# ---------------------------------------------------------------- the whole check

PRICE = '''export function price(n: number, vip: boolean): number {
  const off = vip && n > 100 ? 10 : 0;
  return n * 2 - off;
}
'''
SAME = PRICE.replace("n * 2 - off", "2 * n - off")
HARNESS = '''export const TARGET = "src/a.ts::price";
export function generate(rng: any) { return { args: [rng.int(1, 300), rng.bool(0.5)] }; }
'''


@pytest.fixture
def project(tmp_path, make_cfg):
    def make(before: dict, after: dict, live: bool = False, mutants: int = 8):
        root = write_tree(tmp_path / "p", {**before, **after})
        cfg = make_cfg(root, behavioral_diff={"mutants": mutants, "live": {"enabled": live}}, harness={"request": "off"})
        write_tree(baseline.baseline_dir(cfg), before)
        with ledger.locked(cfg.state_dir) as data:
            data["baseline_ok"] = True
        return cfg
    return make


def check(cfg, rel="src/a.ts") -> dict:
    targets = engine.targets_for(cfg, rel, {"findings": []})
    return {r.qualname: r for r in diff.run(cfg, str(baseline.baseline_dir(cfg)), str(cfg.root), targets)}


@node_only
def test_a_harness_gives_a_strong_pass_everywhere_it_is_shown(project, monkeypatch):
    before = PRICE.replace("- off;", "- off + 7 * n;")
    cfg = project({"src/a.ts": before}, {"src/a.ts": before.replace("n * 2", "2 * n")})
    assert harness.submit(cfg, "src/a.ts::price", HARNESS).startswith("Valid")
    r = check(cfg)["price"]
    assert r.status == diff.DONE and r.assurance["samples"] == "harness" and r.assurance["n"] >= assurance.N_MIN, r.assurance
    assert (r.strength, r.verdict) == ("strong", "verified(strong)"), r.assurance
    assert "Strength strong: 60 generator samples" in diff.format_note([r]) and assurance.GENERATOR_NOTE in diff.format_note([r])
    assert "strength strong" in ci.report(cfg, ci.Outcome(base="x", results=[r]))
    sys.path.insert(0, str(PLUGIN / "scripts"))
    try:
        import post_edit
    finally:
        sys.path.remove(str(PLUGIN / "scripts"))
    monkeypatch.setattr(post_edit, "load_guard", lambda event, fp=None: (str(cfg.root), cfg))
    post_edit.handle({"tool_input": {"file_path": str(cfg.root) + "/src/a.ts"}, "cwd": str(cfg.root)})
    with ledger.locked(cfg.state_dir) as data:
        shown = sessionmap.build(cfg, data)
        f = next(f for f in data["findings"] if f["kind"] == "verified" and f["item"] == "price")
    assert (f["strength"], f["verdict"], f["assurance"]["n"]) == ("strong", "verified(strong)", 60) and "generator samples" in f["evidence"]
    assert '"strength": "strong"' in json.dumps(shown)


@node_only
def test_without_a_harness_moderate_at_best_and_weak_with_few_planted_bugs(project):
    r = check(project({"src/a.ts": PRICE}, {"src/a.ts": SAME}))["price"]
    assert r.status == diff.DONE and r.mutants_total < assurance.MIN_PLANTED and r.strength == "weak", (r.mutants_total, r.strength)
    assert "no generator samples" in diff.format_note([r])


@node_only
def test_enough_planted_bugs_give_moderate(project):
    before = PRICE.replace("return n * 2 - off;", "return n * 2 - off + 7 * n;")
    r = check(project({"src/a.ts": before}, {"src/a.ts": before.replace("n * 2", "2 * n")}))["price"]
    assert r.status == diff.DONE and r.mutants_total >= assurance.MIN_PLANTED and r.strength == "moderate", (r.mutants_total, r.strength)


@node_only
def test_an_unreached_function_and_a_caller(project):
    before = '''export function f(n: number): number {
  if (n === 123456789.25 && Math.random() > 2) {
    return n * 3;
  }
  return n;
}
'''
    r = check(project({"src/a.ts": before}, {"src/a.ts": before.replace("n * 3", "3 * n")}))["f"]
    assert r.status == diff.UNTESTED and not r.strength and r.verdict == "unreached" and r.assurance["strength"] is None


@node_only
def test_a_caller_is_weak(project):
    more = "export function twice(n: number): number { return price(n, true) * 2; }\n"
    got = check(project({"src/a.ts": PRICE + more}, {"src/a.ts": SAME + more}))
    assert got["twice"].status == diff.DONE and got["twice"].via and got["twice"].strength == "weak" and got["twice"].verdict == "verified(weak)"


@node_only
def test_a_pass_from_replayed_calls_alone_is_weak(project):
    before = '''export function f(s: { read(): number }): number {
  return s.read() * 2;
}
'''
    test = '''import test from "node:test";
import { f } from "../src/a.ts";
class Box { n: number; constructor(n: number) { this.n = n; } read() { return this.n; } }
test("f", () => { f(new Box(1)); f(new Box(5)); });
'''
    r = check(project({"src/a.ts": before, "tests/a.test.ts": test, "package.json": '{"type": "module"}'},
                      {"src/a.ts": before.replace("s.read() * 2", "2 * s.read()")}, live=True))["f"]
    assert r.status == diff.DONE and r.live_compared and (r.strength, r.verdict) == ("weak", "verified(weak)"), (r.reason, r.strength)


@node_only
def test_noise_does_not_catch_planted_bugs(project):
    """An input on which the old code disagrees with itself differs under every planted bug."""
    before = '''export function f(n: number): number {
  const spare = 1 + 2 + 3 + 4;
  return n > 1 ? process.pid : n + spare * 0;
}
'''
    r = check(project({"src/a.ts": before}, {"src/a.ts": before.replace("1 + 2 + 3 + 4", "4 + 3 + 2 + 1")}))["f"]
    assert r.dropped_nondeterministic and r.status == diff.DONE and r.mutants_total >= 4 and r.mutants_killed == 0 and r.strength == "weak", (
        r.mutants_killed, r.mutants_total, r.reason)


def test_a_pass_the_samples_did_not_give_is_not_rated_by_them():
    """Sixty samples that never ran the changed line, and calls of the project's tests that did."""
    old = [ret(V(1), []) for _ in range(60)]
    for killed, total, overlooked, want in ((0, 0, {}, "weak"), (3, 3, {}, "weak"), (8, 8, {}, "moderate"), (8, 8, {"class": 1}, "weak"), (0, 8, {}, "weak")):
        r = judged(old, killed=killed, total=total, status=diff.DONE, overlooked=overlooked)
        assert (r.strength, r.assurance["n"], r.assurance["samples"]) == (want, 0, "none"), (killed, total, overlooked)
        assert "the 60 generator samples did not reach every changed line and were left out" in assurance.text(r.assurance)


SHEET = '''import type { Sheet } from "some-package";
export function f(s: Sheet): number {
  if (s.kind !== "tax") throw new Error("kind");
  return s.rows.length * 2 + s.rows[0].n * 7 - 1;
}
'''
COUNTED_SHEET = '''import type { Sheet } from "some-package";
let calls = 0;
export function f(s: Sheet): string {
  calls++;
  if (s.kind !== "tax") throw new Error("kind");
  const spare = 1 + 2 + 3 + 4 + s.n;
  return `${calls}:${s.name.trim()}`;
}
'''
SHEET_TEST = '''import test from "node:test";
import { f } from "../src/a.ts";
const make = (n: number, name: string): any => ({ kind: ["t", "ax"].join(""), n, name, rows: [{ n }] });
test("f", () => { for (const n of [1, 2]) f(make(n, "a" + n)); });
'''  # built at run time: no input read from the test file's text gets past the first line


def replayed_only(project, source, *edit):
    cfg = project({"src/a.ts": source, "tests/a.test.ts": SHEET_TEST, "package.json": '{"type": "module"}'}, {"src/a.ts": source.replace(*edit)}, live=False)
    r = check(cfg)["f"]
    assert r.status == diff.UNTESTED and not r.mutants_total, r.reason  # the built inputs give no pass, so nothing is planted on them
    return cfg


@node_only
def test_bugs_are_planted_on_variations_of_replayed_calls(project):
    cfg = replayed_only(project, SHEET, "* 2 + s", "* 2 + 1 * s")
    cfg.behavioral_diff["live"] = {"enabled": True}
    r = check(cfg)["f"]
    assert r.status == diff.DONE and r.live_varied and r.mutants_total >= assurance.MIN_PLANTED and r.strength == "moderate", (r.reason, r.mutants_total)


@node_only
def test_a_counter_does_not_catch_bugs_planted_on_variations(project):
    """The variations that both versions refuse are not judged, and they moved the counter in the first run too."""
    cfg = replayed_only(project, COUNTED_SHEET, "1 + 2 + 3 + 4 + s.n", "s.n + 1 + 2 + 3 + 4")
    cfg.behavioral_diff["live"] = {"enabled": True}
    r = check(cfg)["f"]
    assert r.status == diff.DONE and r.live_varied and (r.mutants_killed, r.mutants_total, r.strength) == (0, 8, "weak"), (r.reason, r.mutants_killed)


@node_only
def test_samples_that_did_not_reach_the_change_are_named(project):
    cfg = replayed_only(project, SHEET, "* 2 + s", "* 2 + 1 * s")
    cfg.behavioral_diff["live"] = {"enabled": True}
    assert harness.submit(cfg, "src/a.ts::f", '''export const TARGET = "src/a.ts::f";
export function generate(rng: any) { return { args: [{ kind: "x", n: rng.int(1, 300), rows: [] }] }; }
''').startswith("Valid")
    r = check(cfg)["f"]
    text = diff.format_note([r])
    assert r.status == diff.DONE and r.assurance["n"] == 0 and r.strength == "moderate", (r.reason, r.assurance)
    assert "the 60 generator samples did not reach every changed line and were left out" in text and "no generator samples" not in text


def test_a_shape_is_never_coarser_than_pythons():
    """Two results Python's shape tells apart are told apart here too, so no rating is higher for it."""
    from hypothesis import given, settings, strategies as st
    leaf = st.sampled_from([c for c in DISTINCT if c["t"] not in ("news",)])
    key = st.sampled_from(["a", "b", "ab"]).map(V)
    value = st.recursive(leaf, lambda x: st.one_of(
        st.builds(lambda t, v: {"t": t, "v": v}, st.sampled_from(["list", "set"]), st.lists(x, max_size=3)),
        st.builds(lambda t, v: {"t": t, "v": [list(p) for p in v]}, st.sampled_from(["dict", "map"]), st.lists(st.tuples(key, x), max_size=3)),
        st.builds(lambda c, v: {"t": "obj", "cls": c, "state": {"t": "dict", "v": [list(p) for p in v]}}, st.sampled_from("AB"), st.lists(st.tuples(key, x), max_size=3))), max_leaves=6)

    @settings(max_examples=60, deadline=None)
    @given(st.lists(value, min_size=2, max_size=12))
    def finer(values):
        seen: dict = {}
        for c in values:
            assert seen.setdefault(js_rating.shape(c), assurance.shape(c)) == assurance.shape(c)
    finer()


@node_only
def test_the_rows_of_the_replay_tool_carry_the_rating(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(PLUGIN.parent / "tools"))
    import ts_replay
    before = PRICE.replace("- off;", "- off + 7 * n;")
    repo = write_tree(tmp_path / "repo", {"src/a.ts": before})

    def commit():
        subprocess.run("git add -A && git -c user.name=t -c user.email=t@t commit -qm x", shell=True, cwd=repo, check=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    commit()
    write_tree(repo, {"src/a.ts": before.replace("n * 2", "2 * n")})
    commit()
    row = json.loads(json.dumps(ts_replay.replay(str(repo), "HEAD", "src/*.ts", live=False)))["results"][0]
    assert (row["status"], row["strength"], row["verdict"], row["reach_note"]) == (diff.DONE, "moderate", "verified(moderate)", "")
    assert row["assurance"]["samples"] == "none" and row["assurance"]["m"] == 1.0


def test_bugs_are_planted_when_every_result_is_final(project, monkeypatch):
    """A score that takes long costs no other function its check, nor its replayed calls."""
    from runner import js_live
    text = "".join(f"export function f{i}(n: number) {{\n  return n * 2 + {i};\n}}\n" for i in range(3))
    seen, clock = [], time.monotonic

    def noted(module, name, what):
        real = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *a, **k: (seen.append(what), real(*a, **k))[1])
    noted(node_diff, "check", "check")
    noted(js_live, "run", "live")
    noted(node_diff, "confirm_hangs", "hangs")
    limits = []
    monkeypatch.setattr(node_diff, "mutant_score", lambda *a, **k: (seen.append("plant"), limits.append(k["deadline"] - clock()),
                                                                     {"killed": 3, "total": 4, "survivors": []})[-1])
    got = check(project({"src/a.ts": text}, {"src/a.ts": text.replace("n * 2 + 0", "2 * n + 0").replace("n * 2 + 1", "2 * n + 1").replace("n * 2 + 2", "2 * n + 1")}, live=True))
    assert seen == ["check"] * 3 + ["live", "hangs", "plant", "plant"]
    assert [got[f"f{i}"].status for i in range(3)] == ["verified", "verified", "different"] and got["f0"].mutants_killed == got["f1"].mutants_killed == 3
    assert limits[0] < 0.6 * node_diff.CHECK_S < limits[1]  # the first of two gets half of the time that is left


def test_planting_stays_inside_what_replayed_calls_may_take(monkeypatch):
    from runner import js_live
    now, planted = [1000.0], []
    monkeypatch.setattr(node_diff.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(node_diff, "_plant_bugs", lambda *a: planted.append(a[-1] - now[0]))
    t = types.SimpleNamespace(via="")

    def plant(past):  # so many seconds after the check's own limit
        planted.clear()
        rows = [(diff.Result("a.ts", "f", diff.DONE, "x"), t, [([], None, [1], node_diff.CHECK_S)])]
        node_diff._plant_all(rows, "", 8, "off", now[0] - past)
        return planted
    assert plant(-30) == [30] and plant(5) == [node_diff.PLANT_S] and plant(js_live.FLOOR_S - 4) == [4]
    assert plant(js_live.FLOOR_S) == plant(js_live.FLOOR_S + 6) == []
