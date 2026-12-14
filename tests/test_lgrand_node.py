"""M5 step 1: the Node port of the random source (legacyguard/runners/node/lgrand.mjs) gives the same values and the
same draw log as runner/lgrand.py for the same seeds, calls, constants and replayed logs."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from runner import lgrand

NODE = shutil.which("node")
MJS = Path(__file__).resolve().parents[1] / "legacyguard" / "runners" / "node" / "lgrand.mjs"
pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")

# One program, written twice: each step is [method, args]. "list" draws ints from 0..9 per element.
PROGRAM = [
    ["int", [-5, 60]], ["int", [0, 0]], ["int", [10, 3]], ["float", [0, 1]], ["float", [-2.5, 7.25]],
    ["bool", [0.3]], ["choice", [["a", "b", "c", "d"]]], ["string", ["abc", 0, 6]], ["string", []],
    ["bytes", [0, 4]], ["list", [0, 5]], ["maybe", [0.5]], ["int", [-(2 ** 40), 2 ** 40]], ["decimal", [0, 100, 2]],
]


def _py(seed, constants=(), log=None, tail="fresh"):
    r = lgrand.Rng(seed, log=log, constants=constants, tail=tail)
    out = []
    for name, args in PROGRAM:
        if name == "list":
            v = r.list(lambda g: g.int(0, 9), *args)
        elif name == "maybe":
            v = r.maybe(lambda g: g.int(0, 9), *args)
        elif name == "bytes":
            v = list(r.bytes(*args))
        elif name == "decimal":
            v = float(r.decimal(*args))
        else:
            v = getattr(r, name)(*args)
        out.append(v)
    return {"values": out, "log": r.log}


NODE_SCRIPT = """
import { Rng } from %s;
const req = JSON.parse(process.argv.at(-1));
const out = [];
for (const c of req.cases) {
  const r = new Rng(c.seed, {constants: c.constants, log: c.log, tail: c.tail});
  const vals = [];
  for (const [name, args] of req.program) {
    let v;
    if (name === "list") v = r.list((g) => g.int(0, 9), ...args);
    else if (name === "maybe") v = r.maybe((g) => g.int(0, 9), ...args);
    else if (name === "bytes") v = Array.from(r.bytes(...args));
    else v = r[name](...args);
    vals.push(v);
  }
  out.push({values: vals, log: r.log});
}
console.log(JSON.stringify(out, (k, v) => (typeof v === "bigint" ? Number(v) : v)));
"""


def _node(cases):
    script = NODE_SCRIPT % json.dumps(MJS.as_uri())
    req = json.dumps({"program": PROGRAM, "cases": cases})
    res = subprocess.run([NODE, "--input-type=module", "-e", script, req], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _norm(x):
    """JSON round trip, so Python tuples/ints and JS numbers compare alike."""
    return json.loads(json.dumps(x))


def test_same_seed_gives_the_same_values_and_log_in_both_languages():
    cases = [{"seed": s, "constants": [], "log": None, "tail": "fresh"} for s in range(40)]
    got = _node(cases)
    for c, js in zip(cases, got):
        assert _norm(_py(c["seed"])) == js, c["seed"]


def test_constant_seeding_matches():
    consts = [7, 100, "ab", "hello"]
    cases = [{"seed": s, "constants": consts, "log": None, "tail": "fresh"} for s in range(40)]
    got = _node(cases)
    for c, js in zip(cases, got):
        assert _norm(_py(c["seed"], constants=consts)) == js, c["seed"]


def test_replay_and_low_tail_match():
    base = _py(3)["log"]
    short = base[: len(base) // 2]
    cases = [{"seed": 9, "constants": [], "log": base, "tail": "fresh"},
             {"seed": 9, "constants": [], "log": short, "tail": "fresh"},
             {"seed": 9, "constants": [], "log": short, "tail": "low"}]
    got = _node(cases)
    assert _norm(_py(9, log=base)) == got[0]
    assert _norm(_py(9, log=short)) == got[1]
    assert _norm(_py(9, log=short, tail="low")) == got[2]


def test_node_port_uses_built_ins_only():
    text = MJS.read_text()
    assert "import " not in text.split("export const MASK")[0].replace("// ", "")  # no imports at all
