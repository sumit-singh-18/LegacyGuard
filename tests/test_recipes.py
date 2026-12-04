"""M2 (research plan v1 §4.4): the random source (runner/lgrand.py) and recipe shrinking (guardlib/recipes.py)."""
from __future__ import annotations

import decimal
import json
import subprocess
import sys

from conftest import PLUGIN, TARGET_PY
from guardlib import recipes
from runner import lgrand


# ------------------------------------------------------------------------------------------------------ the stream

def test_splitmix64_matches_the_reference_values():
    # Pinned so the TypeScript and Go runners (M5, M6) can be checked against the same numbers.
    state, out = 0, []
    for _ in range(4):
        state, o = lgrand.splitmix64(state)
        out.append(o)
    assert out == [0xE220A8397B1DCDAF, 0x6E789E6AA1B965F4, 0x06C45D188009454F, 0xF88BB8A8724C81EC]
    assert lgrand.splitmix64(1)[1] == 0x910A2DEC89025CC1
    assert lgrand.splitmix64(1 << 63)[1] == 0x481EC0A212A9F3DB


def _sample(r: lgrand.Rng):
    return [r.int(-50, 50), r.float(0, 1), r.decimal(0, 100, 2), r.bool(), r.choice("xyz"), r.string(min=0, max=6),
            r.bytes(0, 4), r.list(lambda g: g.int(0, 9), 0, 5), r.maybe(lambda g: g.int(1, 3))]


def test_draws_are_in_bounds_and_typed():
    for seed in range(200):
        r = lgrand.Rng(seed, constants=[7, "abc", 2.0])
        i, f, d, b, c, s, by, li, m = _sample(r)
        assert -50 <= i <= 50 and 0 <= f <= 1 and decimal.Decimal(0) <= d <= decimal.Decimal(100)
        assert d.as_tuple().exponent == -2 and isinstance(b, bool) and c in "xyz" and len(s) <= 6
        assert isinstance(by, bytes) and len(by) <= 4 and all(0 <= x <= 9 for x in li) and m in (None, 1, 2, 3)


def test_replay_gives_the_same_values_and_log():
    r = lgrand.Rng(11, constants=[1000, "abc"])
    first = _sample(r)
    again = lgrand.Rng(999, log=r.log, constants=[1000, "abc"])  # the seed does not matter while the log lasts
    assert _sample(again) == first and again.log == r.log


def test_replay_clamps_to_new_bounds_and_continues_past_the_log():
    r = lgrand.Rng(0, log=[["int", [0, 100], 90]])
    assert r.int(0, 10) == 10  # clamped to the bounds asked now
    assert r.int(0, 3) in range(4)  # past the log: fresh
    low = lgrand.Rng(0, log=[["int", [0, 100], 90]], tail="low")
    assert low.int(0, 10) == 10 and low.int(5, 9) == 5 and low.int(-3, 3) == 0 and low.bool() is False


def test_constant_seeding_uses_edit_constants_and_replays_exactly():
    hits = 0
    for seed in range(300):
        r = lgrand.Rng(seed, constants=[1000])
        v = r.int(0, 5000)
        hits += v in (999, 1000, 1001)
        assert lgrand.Rng(0, log=r.log, constants=[1000]).int(0, 5000) == v
    assert 30 <= hits <= 120  # about SEED_P (0.2) of 300, plus chance


def test_same_seed_gives_identical_recipes_across_100_processes():
    code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import lgrand\n"
            "r = lgrand.Rng(int(sys.argv[2]), constants=[42, 'key'])\n"
            "[r.int(0, 10**6), r.string(min=0, max=20), r.list(lambda g: g.float(-1, 1), 0, 6), r.decimal(-5, 5, 3)]\n"
            "print(json.dumps(r.log, default=str))")
    outs = set()
    for i in range(100):
        done = subprocess.run([TARGET_PY, "-I", "-c", code, str(PLUGIN / "runner"), "12345"], capture_output=True,
                              text=True, timeout=30, env={"PYTHONHASHSEED": str(i)})
        assert done.returncode == 0, done.stderr
        outs.add(done.stdout)
    assert len(outs) == 1 and json.loads(outs.pop())


def test_lgrand_is_standard_library_only():
    text = (PLUGIN / "runner" / "lgrand.py").read_text()
    imports = {ln.split()[1].split(".")[0] for ln in text.splitlines() if ln.startswith(("import ", "from "))}
    assert imports <= set(sys.stdlib_module_names) | {"__future__"}, imports


# -------------------------------------------------------------------------------------------------------- recipes

def test_seeds_are_stable_per_target():
    a, b = recipes.seeds("pkg/m.py::f", 3), recipes.seeds("pkg/m.py::g", 3)
    assert a == recipes.seeds("pkg/m.py::f", 3) and len(set(a)) == 3 and a != b and a[1] == a[0] + 1


def _gen(r):
    return r.int(-5000, 5000), r.string(min=0, max=10), r.int(0, 9)


def test_shrink_reaches_the_minimal_recipe():
    def holds(log):
        r = lgrand.Rng(1, log=log, tail="low")
        x, s, _ = _gen(r)
        return r.log if (x > 1000 and len(s) >= 3) else False
    start = next(r for r in (lgrand.Rng(seed) for seed in range(500)) if (lambda v: v[0] > 1000 and len(v[1]) >= 3)(_gen(r)))
    best, stats = recipes.shrink(start.log, holds)
    assert stats["stopped"] == "minimal", stats
    assert _gen(lgrand.Rng(1, log=best, tail="low")) == (1001, "aaa", 0)


def test_shrink_stops_at_its_budget():
    ticks = iter(range(1000))
    def holds(log):  # holds for every value above 0, so shrinking takes about 30 kept steps of halving
        return log if log and log[0][2] > 0 else False
    best, stats = recipes.shrink([["int", [0, 10**9], 10**9]], holds, budget_s=3, clock=lambda: next(ticks))
    assert stats["stopped"] == "budget" and stats["tried"] <= 3


def test_shrink_keeps_the_original_when_nothing_smaller_holds():
    log = [["int", [0, 100], 57]]
    best, stats = recipes.shrink(log, lambda cand: False)
    assert best == log and stats["kept"] == 0 and stats["stopped"] == "minimal"
