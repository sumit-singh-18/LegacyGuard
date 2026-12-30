"""M3 (research plan v1 §4.8, §4.9): assurance signals for a "no difference" result, and the verdict.

Pure functions, no I/O. Plan: docs/research/2026-12-04-m3-plan.md (D1 harness samples only, D2 statuses kept with
added `verdict`/`strength`, D3 one top-up round, D4 strength on M alone without samples, D6 change-region species).

Every signal is relative to the generator that drew the samples: a generator that never makes an important kind of
input can score well. That is why the reach gate G and the planted-bug score M are separate checks."""
from __future__ import annotations

import math
from collections import Counter

DELTA = 0.05        # (guess) Û at or below this, with N_MIN samples, lets the stopping rule end sampling
N_MIN = 60          # (guess)
M_STRONG = 0.75     # (guess)
M_MODERATE = 0.5    # (guess)
U_MODERATE = 0.10   # (guess)

GENERATOR_NOTE = "relative to the generator: inputs it never makes are not covered"


# ---- shape and species ----

def _bucket(n: int) -> str:
    return "0" if n <= 0 else "1" if n == 1 else "2-3" if n <= 3 else "4-7" if n <= 7 else "8+"


def _number(x) -> str:
    if isinstance(x, bool):
        return f"bool:{x}"
    try:
        f = float(x)
    except (TypeError, ValueError):
        return "num"
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return "zero" if f == 0 else "pos" if f > 0 else "neg"


def shape(enc, depth: int = 0):
    """A coarse, value-free shape of a canonical (lg_codec) value: type tags to depth 2, lengths bucketed, numbers by
    sign (zero, pos, neg, nan, inf), strings by length bucket."""
    if not isinstance(enc, dict):
        return ("?",)
    t = enc.get("t")
    v = enc.get("v")
    if t == "v":
        if v is None:
            return ("none",)
        if isinstance(v, bool):
            return ("bool", v)
        if isinstance(v, (int, float)):
            return ("int" if isinstance(v, int) else "num", _number(v))
        if isinstance(v, str):
            return ("str", _bucket(len(v)))
        return ("v",)
    if t in ("float", "Decimal", "bigint"):
        return (t, _number(v))
    if t in ("list", "tuple", "set", "frozenset"):
        items = v or []
        inner = tuple(sorted({repr(shape(x, depth + 1)) for x in items})) if depth < 1 else ()
        return (t, _bucket(len(items)), inner)
    if t == "dict":
        items = v or []
        inner = tuple(sorted({repr((shape(k, depth + 1), shape(x, depth + 1))) for k, x in items})) if depth < 1 else ()
        return (t, _bucket(len(items)), inner)
    if t == "obj":
        state = enc.get("state")
        return ("obj", enc.get("cls"), shape(state, depth + 1) if depth < 1 else ())
    if t in ("bytes", "bytearray", "memoryview"):
        return (t,)
    return (t or "?", enc.get("cls")) if enc.get("cls") else (t or "?",)


def outcome_kind(o: dict) -> str:
    k = (o or {}).get("outcome")
    if k == "raise":
        return f"raise:{o.get('type')}"
    return k or "?"


def signature(o: dict, lines) -> tuple:
    """One tree's signature of a sample: changed-statement lines it ran, outcome kind, shape of the result."""
    value_shape = shape(o.get("value")) if (o or {}).get("outcome") == "return" else ()
    return (tuple(sorted(lines or ())), outcome_kind(o), repr(value_shape))


def species(old: dict, old_lines, new: dict, new_lines) -> tuple:
    return (signature(old, old_lines), signature(new, new_lines))


# ---- estimators ----

def counts(all_species: list) -> tuple[int, int, int, int]:
    """(n, distinct species, f1 = seen once, f2 = seen twice)."""
    c = Counter(all_species)
    freq = Counter(c.values())
    return len(all_species), len(c), freq.get(1, 0), freq.get(2, 0)


def good_turing(n: int, f1: int) -> float | None:
    """Û = f1/n: the estimated probability that the next sample shows a behaviour not seen yet. None without samples."""
    return None if n <= 0 else f1 / n


def chao_jost(n: int, f1: int, f2: int) -> float | None:
    """The Chao-Jost (2012) sample-coverage refinement of Û, only when f2 > 0. The f2 = 0 variant is not used: it
    gives 0 for f1 = 1, hiding exactly the rare behaviour this signal is for."""
    if n <= 1 or f2 <= 0:
        return None
    if f1 == 0:
        return 0.0
    return (f1 / n) * ((n - 1) * f1 / ((n - 1) * f1 + 2 * f2))


def rule_of_three(n: int) -> float | None:
    """About 3/n: with n samples and no difference, a 95% upper bound on the chance the next sample differs."""
    return None if n <= 0 else min(1.0, 3.0 / n)


def exact_p95(n: int) -> float | None:
    return None if n <= 0 else 1.0 - 0.05 ** (1.0 / n)


# ---- strength, verdict, stopping ----

def should_stop(gate: bool, u_hat: float | None, n: int) -> bool:
    return bool(gate) and u_hat is not None and u_hat <= DELTA and n >= N_MIN


MIN_PLANTED = 4


def strength(gate: bool, m: float | None, u_hat: float | None, n: int) -> str | None:
    """strong | moderate | weak for a result with no difference; None when the gate does not hold (never verified).
    D4: without generator samples Û is None and only M counts (never strong); without planted bugs only Û counts."""
    if not gate:
        return None
    if m is not None and m >= M_STRONG and should_stop(gate, u_hat, n):
        return "strong"
    if (m is not None and m >= M_MODERATE) or (u_hat is not None and u_hat <= U_MODERATE):
        return "moderate"
    return "weak"


def verdict(status: str, reason: str = "", intended: bool = False, strength_label: str | None = None) -> str:
    """D2: the research plan's verdict from today's status and reason (statuses are unchanged)."""
    from runner.diff import REACH_REASONS
    if status == "verified":
        return f"verified({strength_label or 'weak'})"
    if status == "different":
        return "intended" if intended else "different"
    if status in ("slowdown", "broken"):
        return status
    if status == "untested":
        return "unreached" if (reason or "").startswith(REACH_REASONS) else "untestable"
    return status


def record(samples: list, gate: bool, mutants_killed: int = 0, mutants_total: int = 0) -> dict:
    """The assurance record of one result. samples: species of each compared generator sample."""
    n, distinct, f1, f2 = counts(samples)
    u = good_turing(n, f1)
    m = (mutants_killed / mutants_total) if mutants_total else None
    enough = mutants_total >= MIN_PLANTED  # one bug of one caught says nearly nothing
    return {"samples": "harness" if n else "none", "n": n, "species": distinct, "f1": f1, "f2": f2,
            "u_hat": _r(u), "u_cj": _r(chao_jost(n, f1, f2)), "p95": _r(rule_of_three(n)), "p95_exact": _r(exact_p95(n)),
            "m": _r(m), "gate": bool(gate), "strength": strength(gate, m if enough else None, u, n), "stop": should_stop(gate, u, n)}


def _r(x):
    return None if x is None else round(x, 4)


def text(rec: dict) -> str:
    """One clause for notes and reports."""
    if not rec or rec.get("strength") is None:
        return ""
    parts = []
    if rec.get("n"):
        parts.append(f"{rec['n']} generator samples, {rec['species']} behaviours, {rec['f1']} seen once "
                     f"(unseen-behaviour estimate {rec['u_hat']:.2f}, next-sample difference bound {rec['p95']:.2f})")
    else:
        parts.append(f"{rec.get('left_out') or 'no generator samples'}, so no estimate of unseen behaviour")  # left_out: runner/js_rating.py
    if rec.get("m") is not None:
        parts.append(f"planted-bug score {rec['m']:.2f}")
    return f"strength {rec['strength']}: " + "; ".join(parts) + f"; {GENERATOR_NOTE}"
