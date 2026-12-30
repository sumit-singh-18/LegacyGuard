"""TS/JS: an input that never ran, or on which only one version ends, is no evidence that nothing changed."""
import time

import pytest

from runner import diff, node_diff
from runner.node_diff import node
from test_ts_tables import edit, run  # noqa: F401 - run is a fixture

COUNT = "export function f(n: number) { let c = 0; while (n > 0) { n--; c++; } return c; }\n"
LENGTH = "export function f(s: string) { let i = 0; while (i < s.length) i++; return i; }\n"


@pytest.fixture(autouse=True)
def short_limit(monkeypatch):
    monkeypatch.setitem(node_diff.check.__kwdefaults__, "item_timeout_s", 1.0)
    monkeypatch.setattr(node_diff, "AFTER_TIMEOUT_S", 0.5)


def outcomes(*kinds):
    return [{"id": i, "k": k, "v": 1, "lines": [1], "error": k} for i, k in enumerate(kinds)]


def judged(a, new, b=None):
    return node_diff.compare(outcomes(*a), outcomes(*(b or a)), outcomes(*new), [{"id": i, "args": [i]} for i in range(len(a))], [1], [1], "f")


def test_what_keeps_a_pass_back():
    R, T, N = "return", "timeout", "not_run"
    assert judged([R, R], [R, R]).status == "verified"
    assert judged([R, T], [R, T]).status == "verified"  # neither ends: nothing to tell
    assert judged([R, T], [R, R], b=[R, R]).status == "verified"  # the old code itself is not sure
    for a, new, words in (([R, R], [R, T], "only the new code did not finish on 1 of 2"), ([R, R], [R, "crash"], "only the new code did not finish on 1 of 2"),
                          ([R, T], [R, R], "only the old code did not finish on 1 of 2"), ([R, N, N], [R, N, N], "2 of 3 inputs never ran"),
                          ([R, R, R], [R, T, N], "only the new code did not finish on 1 of 3")):
        got = judged(a, new)
        assert got.status == "untested" and words in got.reason, (a, new, got.reason)
    got = judged([R, R], ["raise", T])
    assert got.status == "different" and [it["id"] for it in got.hung] == [1]  # said beside the difference
    got = judged(["blocked", R], [T, T])
    assert [it["id"] for it in got.hung] == [1, 0] and got.stuck == 1  # what the old code was stopped on comes last: it makes no slowdown


@pytest.mark.skipif(not node(), reason="node not installed")
def test_new_code_that_never_ends_is_a_slowdown(run):  # noqa: F811
    for source, pair, call in ((COUNT, ("n > 0", "n !== 0"), "f(-"), (LENGTH, ("i < s.length", "i !== s.length || s === 'a'"), 'f("a")')):
        r = run(*edit(source, pair))["f"]
        assert r.status == diff.SLOWDOWN and r.slowdowns[0]["call"].startswith(call), (r.status, r.reason)
        assert "within 0.5 s" in diff.slowdown_text(r.slowdowns[0]) and not r.reason
        assert "within 0.5 s" in diff.format_slowdown_wake(r, "F1")


@pytest.mark.skipif(not node(), reason="node not installed")
def test_old_code_that_never_ended_is_not_the_same(run):  # noqa: F811
    r = run(*edit(COUNT.replace("n > 0", "n !== 0"), ("n !== 0", "n > 0")))["f"]
    assert r.status == diff.UNTESTED and "only the old code did not finish" in r.reason
    r = run(*edit(COUNT.replace("n > 0", "n !== 0"), ("let c = 0", "let c: number = 0 + 0")))["f"]
    assert r.status == diff.DONE, r.reason


LOOP = "export function f(s: string, n: number) { let c = 0; for (let t = n; t > 0; t -= s.length) c++; return c; }\n"
CALLS = 'import { f } from "../src/a.ts";\nf("ab", 4); ' + " ".join(f'f("", {i});' for i in range(1, 9)) + ' f("0", 3);\n'


@pytest.mark.skipif(not node(), reason="node not installed")
def test_inputs_behind_five_that_hang(run):  # noqa: F811
    before, after = edit(LOOP, ("return c", "return s === '0' ? c + 1 : c"))
    r = run({**before, "tests/a.test.ts": CALLS}, after)["f"]
    assert r.status == diff.DIFFERENT or r.status == diff.UNTESTED and "never ran" in r.reason, (r.status, r.reason)


@pytest.mark.skipif(not node(), reason="node not installed")
@pytest.mark.parametrize("pair, status, words", [
    (("n > 0", "n !== 0"), diff.SLOWDOWN, ""),
    (("return c", "return c + 0"), diff.DONE, ""),
])
def test_replayed_calls_do_not_hide_it(run, pair, status, words):  # noqa: F811
    test = 'import test from "node:test";\nimport { f } from "../src/a.ts";\ntest("f", () => { f(1); f(2); });\n'
    before, after = edit(COUNT, pair)
    r = run({**before, "tests/a.test.ts": test, "package.json": '{"type": "module"}'}, after, live=True)["f"]
    assert r.status == status, (r.status, r.reason)
    before, after = edit(COUNT.replace("n > 0", "n !== 0"), ("n !== 0", "n > 0"))
    r = run({**before, "tests/a.test.ts": test, "package.json": '{"type": "module"}'}, after, live=True)["f"]
    assert r.status == diff.UNTESTED and "only the old code did not finish" in r.reason, (r.status, r.reason)


TESTED = {"package.json": '{"type": "module"}'}


def suite(body, before=""):
    return {**TESTED, "tests/a.test.ts": f'import test from "node:test";\nimport {{ f }} from "../src/a.ts";\n{before}\ntest("f", () => {{ {body} }});\n'}


@pytest.mark.skipif(not node(), reason="node not installed")
def test_a_difference_in_replayed_calls_is_said_before_the_slowdown(run):  # noqa: F811
    source = ("interface El { k(): number }\nexport function f(n: number, el?: El) {\n  let c = 0;\n  while (n > 0) { n--; c++; }\n"
              "  return el ? el.k() + 1 : c;\n}\n")
    before, after = edit(source, ("n > 0", "n !== 0"), ("+ 1 : c", "+ 2 : c"))
    r = run({**before, **suite("f(2, { k: () => 5 });")}, after, live=True)["f"]
    assert r.status == diff.DIFFERENT and "returns 7" in r.differences[0]["after"], (r.status, r.reason)
    assert r.slowdowns and "Separately, the new code ran past 5 s" in diff.format_wake(r, "F1")


@pytest.mark.skipif(not node(), reason="node not installed")
def test_a_pass_when_only_the_projects_test_never_ends(run):  # noqa: F811
    source = "export function f(n: number) {\n  let c = 0;\n  while (n > 100000) { n -= 50000; c++; }\n  return c;\n}\n"
    before, after = edit(source, ("n > 100000) { n -= 50000;", "n > 100000 || n * 2 === 197530) { if (n * 2 !== 197530) n -= 50000;"))
    r = run({**before, **suite("f(3); f(big);", 'const big = Number("987" + "65");')}, after, live={"enabled": True, "timeout_s": 8})["f"]
    assert r.status == diff.UNTESTED and "tests ended on the old code but not on the new" in r.reason, (r.status, r.reason)


@pytest.mark.skipif(not node(), reason="node not installed")
def test_a_hang_beside_another_wording_of_an_error(run):  # noqa: F811
    source = ("export function f(s: any) {\n  if (s?.tag !== 'q' + 7) return 0;\n  if (s.w !== 'x') throw new Error('bad w');\n"
              "  let c = 0, n = s.n;\n  while (n > 0) { n--; c++; }\n  return c;\n}\n")
    before, after = edit(source, ("n > 0", "n !== 0"), ("'bad w'", "'w is bad'"))
    r = run({**before, **suite("""f(JSON.parse('{"tag":"q7","n":3,"w":"x"}'));""")}, after, live=True)["f"]
    assert r.status == diff.UNTESTED and "only the new code did not finish" in r.reason, (r.status, r.reason)


@pytest.mark.skipif(not node(), reason="node not installed")
def test_a_retry_the_sandbox_makes_endless_is_no_slowdown(run):  # noqa: F811
    r = run(*edit("export async function f(u: string) {\n  return await fetch(u);\n}\n",
                  ("return await fetch(u);", "for (;;) { try { return await fetch(u); } catch {} }")))["f"]
    assert r.status == diff.UNTESTED and not r.slowdowns, (r.status, r.reason)


@pytest.mark.skipif(not node(), reason="node not installed")
def test_the_end_of_the_checks_time_is_not_the_inputs_fault(tmp_path):
    (tmp_path / "a.ts").write_text("export function f(n: number) { if (n) for (;;) {} return n; }\n")
    items = [{"id": i, "args": [i]} for i in range(3)]
    kinds = [o["k"] for o in node_diff.run_tree(str(tmp_path), "a.ts", "f", items, item_timeout_s=30, deadline=time.monotonic() + 2)]
    assert kinds == ["return", "not_run", "not_run"]
    kinds = [o["k"] for o in node_diff.run_tree(str(tmp_path), "a.ts", "f", items, item_timeout_s=0.5, deadline=time.monotonic() + 30)]
    assert kinds == ["return", "timeout", "timeout"]


def test_a_planted_bug_that_ran_out_of_time_is_not_caught(monkeypatch, tmp_path):
    (tmp_path / "a.ts").write_text("")
    items, old = [{"id": 0, "args": [0]}, {"id": 1, "args": [1]}], outcomes("return", "return")
    for ran, want in ((("return", "not_run"), (0, 1)), (("return", "timeout"), (1, 1)), (("raise", "not_run"), (1, 1)), (("return", "return"), (0, 1))):
        runs = iter([outcomes("return", "return"), outcomes(*ran)])  # the old code itself runs first
        monkeypatch.setattr(node_diff, "run_tree", lambda *a, runs=runs, **k: next(runs))
        got = node_diff.mutant_score(str(tmp_path), "a.ts", "f", items, old, [1], plan=[{"line": 1, "col": 1, "from": "<", "to": "<=", "source": ""}])
        assert (got["killed"], got["total"]) == want, ran


def test_which_functions_are_confirmed_first(monkeypatch):
    asked = []
    monkeypatch.setattr(node_diff, "run_tree", lambda root, file, name, items, **k: asked.append(name) or [{"id": 0, "k": "return" if root == "old" else "timeout"}])
    rows = []
    for name, status, stuck in (("a", diff.DIFFERENT, 0), ("b", diff.UNTESTED, 1), ("c", diff.UNTESTED, 0), ("d", diff.UNTESTED, 0)):
        t = type("T", (), {"qualname": name, "file": "a.ts", "via": "", "callee_file": "", "kind": "function"})()
        rows.append((diff.Result("a.ts", name, status, "h"), t, node_diff.NodeResult("untested", hung=[{"id": 0, "args": [1]}], stuck=stuck)))
    node_diff.confirm_hangs(rows, "old", "new", "off")
    assert set(asked) == {"c", "d"} and [r.status for r, _, _ in rows] == [diff.DIFFERENT, diff.UNTESTED, diff.SLOWDOWN, diff.SLOWDOWN]


def test_the_text_says_how_each_version_was_run_again():
    r = diff.Result("a.ts", "f", diff.SLOWDOWN, "h")
    r.slowdowns = [{"call": "f(-1)", "new_limit_s": 5.0, "old_seconds": 0.5, "old_within": True, "old_runs": 2, "source": "grid"}]
    text = diff.format_slowdown_wake(r, "F1")
    assert "the old code finished within its limit of 0.5 s, the new code did not within 5 s" in text and "10%" not in text
