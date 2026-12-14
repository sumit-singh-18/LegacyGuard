"""M5 step 3: the Node runner (legacyguard/runners/node/runner.mjs) on TS/JS fixtures. Node built-ins only; TypeScript
through Node's own type stripping (plan D2 a), line reach through V8 precise coverage (D3 a)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
REPO = Path(__file__).resolve().parents[1]
RUNNER = REPO / "legacyguard" / "runners" / "node" / "runner.mjs"
FIX = REPO / "tests" / "fixtures" / "ts" / "plain"


def _node_ok():
    if NODE is None:
        return False
    out = subprocess.run([NODE, "-p", "process.features.typescript || ''"], capture_output=True, text=True)
    return out.stdout.strip() in ("strip", "transform")


pytestmark = pytest.mark.skipif(not _node_ok(), reason="node with TypeScript type stripping not installed")


def run(tmp_path, qualname, items, file="src/fee.ts", root=FIX):
    out = tmp_path / "out.jsonl"
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"root": str(root), "file": file, "qualname": qualname, "out": str(out), "items": items}))
    res = subprocess.run([NODE, str(RUNNER), str(spec)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert res.returncode == 0, res.stderr
    return [json.loads(line) for line in out.read_text().splitlines()]


def test_plain_function_returns_and_lines_follow_the_branch(tmp_path):
    a, b = run(tmp_path, "lateFee", [{"id": 1, "args": [3, 100]}, {"id": 2, "args": [9, 100]}])
    assert (a["k"], a["v"]) == ("return", {"t": "v", "v": 0})
    assert (b["k"], b["v"]) == ("return", {"t": "v", "v": 19})
    assert 15 not in a["lines"] and 17 in a["lines"]
    assert 15 in b["lines"] and 17 not in b["lines"]


def test_async_function_with_timer_clock_and_random_is_repeatable(tmp_path):
    first = run(tmp_path, "later", [{"id": 1, "args": [7]}, {"id": 2, "args": [7]}])
    again = run(tmp_path, "later", [{"id": 1, "args": [7]}])
    assert first[0]["k"] == "return"
    assert first[0]["v"] == first[1]["v"] == again[0]["v"]  # reset per input, and across processes
    assert first[0]["v"]["v"][0] == {"t": "v", "v": 7}


def test_file_write_during_the_call_is_blocked(tmp_path):
    (o,) = run(tmp_path, "saves", [{"id": 1, "args": ["a"]}])
    assert o["k"] == "blocked" and o["blocks"] == ["file write"]
    assert not (tmp_path / "lg-blocked-write.txt").exists()


def test_method_with_a_harness_receiver_reports_self_state_and_recipe(tmp_path):
    h = str(FIX / "charge.harness.ts")
    a, b, c = run(tmp_path, "Account.charge", [{"id": 1, "harness": h, "seed": 1}, {"id": 1, "harness": h, "seed": 1},
                                                {"id": 3, "args": [5]}])
    assert a["k"] == "return" and a["harness_self"] is True
    assert a["recipe"] == b["recipe"] and a["v"] == b["v"]
    assert a["state"]["self"]["cls"] == "Account"
    assert c["k"] == "setup_failed"  # a method without a receiver


def test_commonjs_module_unexported_name_and_raise(tmp_path):
    ok, bad = run(tmp_path, "total", [{"id": 1, "args": [[{"price": 2, "qty": 3}, {"price": 1, "qty": 1}]]},
                                      {"id": 2, "args": [None]}], file="src/legacy.cjs")
    assert ok["v"] == {"t": "v", "v": 7}
    assert bad["k"] == "raise" and bad["type"] == "TypeError"


def test_canon_tags_js_only_values(tmp_path):
    script = ("import { canon } from %s; console.log(JSON.stringify([undefined, NaN, -0, 10n, new Map([[2,'b'],[1,'a']]),"
              " new Set([3,1]), new Date(0), new Uint8Array([1,2])].map((v) => canon(v))));") % json.dumps(
        (REPO / "legacyguard" / "runners" / "node" / "lgcanon.mjs").as_uri())
    res = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    got = json.loads(res.stdout)
    assert got[0] == {"t": "undefined"}
    assert got[1] == {"t": "float", "v": "nan"} and got[2] == {"t": "float", "v": "-0.0"}
    assert got[3] == {"t": "bigint", "v": "10"}
    assert [k[0]["v"] for k in got[4]["v"]] == [1, 2]
    assert [x["v"] for x in got[5]["v"]] == [1, 3]
    assert got[6] == {"t": "js_date", "v": "1970-01-01T00:00:00.000Z"}
    assert got[7]["t"] == "typed"
