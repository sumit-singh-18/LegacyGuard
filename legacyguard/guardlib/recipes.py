"""M2 (research plan v1 §4.4): recipes on the guard side. Seeds per target, and shrinking a counterexample recipe.

A recipe is a draw log from runner/lgrand.py: [[kind, bounds, value], ...]. Shrinking edits the log only: it never
needs to understand the values, so the same code shrinks inputs of every language. A candidate is kept when `holds`
(one OLD-A, OLD-B, NEW round on that recipe, replayed with tail="low") still reports the difference."""
from __future__ import annotations

import time

from guardlib.symbols import sha

SHRINK_BUDGET_S = 10.0  # (guess) tuning split only
SHRINK_MAX_CANDIDATES = 120  # (guess)


def seeds(target_key: str, n: int) -> list[int]:
    """n seeds for a target, stable across runs and machines: the first 8 bytes of sha(key) plus 0..n-1."""
    base = int(sha(target_key)[:15], 16)
    return [base + i for i in range(n)]


def size(log: list) -> tuple:
    """Order for "smaller": fewer entries first, then smaller magnitudes and shorter values."""
    def mag(v):
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, (int, float)):
            return abs(v)
        if isinstance(v, (str, bytes, list)):
            return len(v)
        return 0
    return (len(log), sum(mag(e[2]) for e in log if len(e) > 2))


def _low(entry: list):
    """The simplest value an entry's bounds allow: 0 when in range, else the bound nearest to 0."""
    kind, bounds = entry[0], entry[1]
    if kind in ("int", "float") and len(bounds) == 2:
        lo, hi = bounds
        return 0 if lo <= 0 <= hi else (lo if abs(lo) <= abs(hi) else hi)
    if kind in ("choice", "const"):
        return 0
    if kind in ("bool", "seed"):
        return False
    return entry[2]


def _candidates(log: list):
    """Smaller logs, in the order tried: drop halves, drop single entries, then simplify single values (to the low
    value, then steps of half, a quarter, ... of the distance toward it)."""
    n = len(log)
    step = n // 2
    while step >= 1:
        for i in range(0, n, step):
            yield log[:i] + log[i + step:]
        step //= 2
    for i, e in enumerate(log):
        low = _low(e)
        if e[2] != low:
            yield log[:i] + [[e[0], e[1], low]] + log[i + 1:]
            if isinstance(e[2], int) and not isinstance(e[2], bool) and isinstance(low, int):
                # Steps toward the low value: half the distance, a quarter, ... down to 1, so a value just past a
                # boundary (x > 1000) shrinks to the boundary in a few kept steps.
                gap, sign = abs(e[2] - low), (1 if e[2] > low else -1)
                d = gap // 2
                while d >= 1:
                    yield log[:i] + [[e[0], e[1], e[2] - sign * d]] + log[i + 1:]
                    d //= 2


def shrink(log: list, holds, budget_s: float = SHRINK_BUDGET_S, max_candidates: int = SHRINK_MAX_CANDIDATES,
           clock=time.monotonic) -> tuple[list, dict]:
    """Shrink a recipe while `holds(candidate_log)` stays True. Returns (smallest log found, stats). `holds` may return
    the log the run actually drew (a replay can draw fewer or fresh values); then that log is kept instead. Stops at the
    budget, the candidate cap, or when no candidate is smaller."""
    best = [list(e) for e in log]
    tried = kept = 0
    began = clock()
    improved = True
    while improved:
        improved = False
        for cand in _candidates(best):
            if tried >= max_candidates or clock() - began >= budget_s:
                return best, {"tried": tried, "kept": kept, "stopped": "budget"}
            if size(cand) >= size(best):
                continue
            tried += 1
            got = holds(cand)
            if got:
                # The run's own draw log is the real recipe (a replay may draw more, with low values past the end).
                drawn = got if isinstance(got, list) else cand
                if size(drawn) < size(best):
                    best = [list(e) for e in drawn]
                    kept += 1
                    improved = True
                    break
    return best, {"tried": tried, "kept": kept, "stopped": "minimal"}
