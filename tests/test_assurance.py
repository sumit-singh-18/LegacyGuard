"""M3 (research plan v1 §4.8-4.9, plan docs/research/2026-12-04-m3-plan.md §5): assurance signals and verdicts."""
from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guardlib import assurance, harness, ledger
from runner import diff

from test_harness import FEE_HARNESS, FEE_NOOP, FEE_OLD, PICK_NEW, PICK_OLD, check, project


# ------------------------------------------------------------------------------------------- hand-computed values

def test_estimators_match_hand_computed_values():
    assert assurance.good_turing(10, 1) == 0.1                      # f1 = 1, f2 = 0: Û = 1/n
    assert assurance.chao_jost(10, 1, 0) is None                    # the f2 = 0 variant is never used
    assert assurance.good_turing(20, 3) == pytest.approx(0.15)
    assert assurance.chao_jost(20, 3, 2) == pytest.approx(0.15 * 57 / 61)
    assert assurance.good_turing(0, 0) is None and assurance.rule_of_three(0) is None
    assert assurance.rule_of_three(60) == pytest.approx(0.05) and assurance.rule_of_three(2) == 1.0
    assert assurance.exact_p95(60) == pytest.approx(1 - 0.05 ** (1 / 60))
    assert assurance.counts(["a", "a", "b", "c", "c", "c", "d"]) == (7, 4, 2, 1)


def test_record_and_strength_thresholds():
    rec = assurance.record(["x"] * 60, True, 6, 8)
    assert (rec["n"], rec["species"], rec["f1"], rec["u_hat"], rec["m"]) == (60, 1, 0, 0.0, 0.75)
    assert rec["strength"] == "strong" and rec["stop"] and rec["samples"] == "harness"
    assert assurance.record(["x"] * 59, True, 6, 8)["strength"] == "moderate"      # below N_MIN
    assert assurance.record(["x"] * 60, True, 3, 8)["strength"] == "moderate"      # M below the strong cut, Û low
    assert assurance.record([str(i) for i in range(60)], True, 3, 8)["strength"] == "weak"
    none = assurance.record([], True, 4, 8)
    assert none["samples"] == "none" and none["u_hat"] is None and none["strength"] == "moderate"  # D4: M alone
    assert assurance.record([], True, 8, 8)["strength"] == "moderate"             # never strong without samples
    assert assurance.record([], True)["strength"] == "weak"
    assert "no generator samples" in assurance.text(none) and assurance.GENERATOR_NOTE in assurance.text(none)


def test_no_verified_without_the_gate():
    assert assurance.strength(False, 1.0, 0.0, 1000) is None
    assert assurance.record(["x"] * 100, False, 8, 8)["strength"] is None
    assert assurance.verdict("untested", "inputs reached 1 of 2 changed statements; line 4 never ran") == "unreached"
    assert assurance.verdict("untested", "needs a database") == "untestable"
    assert assurance.verdict("verified", strength_label="moderate") == "verified(moderate)"
    assert assurance.verdict("different", intended=True) == "intended"
    assert assurance.verdict("slowdown") == "slowdown"


# ---------------------------------------------------------------------------------------------------- shape

def _v(x):
    return {"t": "v", "v": x}


def test_shape_ignores_values_and_buckets_lengths():
    s = assurance.shape
    assert s(_v(5)) == s(_v(900)) != s(_v(0)) != s(_v(-3))
    assert s({"t": "float", "v": "nan"}) == ("float", "nan") and s({"t": "float", "v": "-inf"}) == ("float", "-inf")
    assert s(_v("ab")) == s(_v("xy")) != s(_v("abcd"))
    assert s({"t": "list", "v": [_v(1), _v(2)]}) == s({"t": "list", "v": [_v(7), _v(9), _v(4)]})  # 2-3 bucket
    assert s({"t": "list", "v": [_v(1)] * 5}) != s({"t": "list", "v": [_v(1)] * 9})
    deep = {"t": "list", "v": [{"t": "list", "v": [{"t": "list", "v": [_v(1)]}]}]}
    assert s(deep) == s({"t": "list", "v": [{"t": "list", "v": [{"t": "dict", "v": []}]}]})  # depth 2 only


def test_species_from_lines_outcome_and_shape():
    ret = {"outcome": "return", "value": _v(3)}
    assert assurance.species(ret, [5], ret, [5]) == assurance.species({"outcome": "return", "value": _v(40)}, [5], ret, [5])
    assert assurance.species(ret, [5], ret, [5]) != assurance.species(ret, [], ret, [])
    boom = {"outcome": "raise", "type": "ValueError", "message": "x"}
    assert assurance.signature(boom, [])[1] == "raise:ValueError"


# ---------------------------------------------------------------------------------------------------- properties

@settings(max_examples=200, deadline=None)
@given(st.lists(st.integers(0, 12), min_size=1, max_size=200))
def test_estimator_properties(sample):
    n, _, f1, f2 = assurance.counts(sample)
    u = assurance.good_turing(n, f1)
    assert 0 <= u <= 1
    cj = assurance.chao_jost(n, f1, f2)
    assert cj is None or 0 <= cj <= u + 1e-12
    common = max(set(sample), key=sample.count)
    if sample.count(common) >= 2:  # one more sample of an already common species never raises f1
        assert assurance.counts(sample + [common])[2] <= f1


@settings(max_examples=200, deadline=None)
@given(st.floats(0, 1), st.floats(0, 1), st.one_of(st.none(), st.floats(0, 1)), st.integers(0, 200))
def test_strength_is_monotone(m1, m2, u, n):
    order = {"weak": 0, "moderate": 1, "strong": 2}
    lo, hi = sorted((m1, m2))
    assert order[assurance.strength(True, hi, u, n)] >= order[assurance.strength(True, lo, u, n)]
    if u is not None:
        assert order[assurance.strength(True, hi, u / 2, n)] >= order[assurance.strength(True, hi, u, n)]
    assert not math.isnan(lo)


# ------------------------------------------------------------------------------------------------------ end to end

def test_verified_with_a_harness_gets_signals_everywhere(tmp_path):
    cfg = project(tmp_path, FEE_OLD, FEE_NOOP)
    assert harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS).startswith("Valid")
    _, r = check(cfg, "fee")
    assert r.status == diff.DONE and r.assurance["samples"] == "harness"
    assert r.assurance["n"] >= assurance.N_MIN and r.assurance["gate"] and r.strength in ("strong", "moderate", "weak")
    assert r.verdict == f"verified({r.strength})" and r.topup_tried == 0  # two behaviours, none rare: no top-up
    note = diff.format_note([r])
    assert "generator samples" in note and assurance.GENERATOR_NOTE in note
    from guardlib import engine
    with ledger.locked(cfg.state_dir) as data:
        engine.record(cfg, data, [r])
        f = next(f for f in data["findings"] if f["kind"] == "verified")
    assert f["strength"] == r.strength and f["verdict"] == r.verdict and "generator samples" in f["evidence"]


def test_verified_without_a_harness_says_no_samples(tmp_path):
    old = "def double(x: int) -> int:\n    return x * 2\n"
    cfg = project(tmp_path, old, old.replace("x * 2", "x + x"))
    _, r = check(cfg, "double")
    assert r.status == diff.DONE and r.assurance["samples"] == "none" and r.assurance["u_hat"] is None
    assert r.strength in ("moderate", "weak") and "no generator samples" in diff.format_note([r])


def test_unreached_is_never_verified(tmp_path):
    cfg = project(tmp_path, PICK_OLD, PICK_NEW)
    _, r = check(cfg, "pick")
    assert r.status == diff.UNTESTED and r.verdict == "unreached" and not r.strength


def test_top_up_runs_only_when_the_stopping_rule_does_not_hold(tmp_path, monkeypatch):
    monkeypatch.setattr(assurance, "N_MIN", 10_000)  # the rule can never hold: one top-up round runs
    cfg = project(tmp_path, FEE_OLD, FEE_NOOP)
    assert harness.submit(cfg, "pkg/r.py::fee", FEE_HARNESS).startswith("Valid")
    _, r = check(cfg, "fee")
    shown = [(d.get("call"), d.get("before"), d.get("after"), d.get("source")) for d in r.differences][:3]
    assert r.status == diff.DONE, (r.reason, r.topup_tried, r.inputs_compared, shown)
    assert r.topup_tried == diff.TOPUP_SAMPLES
    assert r.assurance["n"] >= harness.SAMPLES + diff.TOPUP_SAMPLES - 5 and r.strength != "strong"


def test_few_planted_bugs_never_raise_the_strength():
    """2 of 2 caught is nearly no evidence (2026-12-17): real bugs passed as "moderate" on one or two planted ones."""
    assert assurance.record([], True, 2, 2)["strength"] == "weak"
    assert assurance.record([], True, 4, 4)["strength"] == "moderate"
