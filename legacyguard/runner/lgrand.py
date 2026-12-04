"""M2 (research plan v1 §4.4): the tool's random source for generator harnesses. Standard library only: it runs inside
the target interpreter (lg_worker) and in the guard.

A SplitMix64 stream, fully specified so the TypeScript and Go runners (M5, M6) produce the same values from the same
seed. Every primitive draw is logged as [kind, bounds, value]; the log is the recipe, the identity of an input. Given a
log, draws replay it in order (clamped to the bounds asked now), then continue from the seed when it runs out: the
"choice sequence" model, which is what makes shrinking language-neutral (the shrinker edits logs, never values it
must understand).

Shrinking replays with tail="low": draws past the log's end take the simplest value instead of a fresh one.

Constant seeding: with probability SEED_P an int, decimal or string draw returns a constant from the edit (or a
neighbour of one), clamped to the bounds. Whether to seed and which constant are themselves logged draws, so replay is
exact."""
from __future__ import annotations

import decimal as _decimal

MASK = (1 << 64) - 1
GOLDEN = 0x9E3779B97F4A7C15
SEED_P = 0.2  # (guess) share of int/decimal/string draws that use a constant from the edit; tuning split only
DEFAULT_ALPHABET = "abcxyzABC019 _-./:@"


def splitmix64(state: int) -> tuple[int, int]:
    """(new state, output). The reference algorithm (Steele, Lea and Flood 2014; Vigna's C version)."""
    state = (state + GOLDEN) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, z ^ (z >> 31)


class ReplayExhausted(Exception):
    """Not raised by default; Rng(strict=True) raises it when a replayed log runs out (used by tests)."""


class Rng:
    def __init__(self, seed: int = 0, log: list | None = None, constants=(), strict: bool = False, tail: str = "fresh"):
        self.state = int(seed) & MASK
        self.replay = [list(e) for e in (log or [])]
        self.pos = 0
        self.log: list[list] = []
        self.constants = [c for c in constants if isinstance(c, (int, float, str, _decimal.Decimal)) and not isinstance(c, bool)]
        self.strict = strict
        # tail "low": past the end of a replayed log (or where it no longer fits), draw the simplest value the bounds
        # allow instead of a fresh one. The shrinker replays this way, so a shorter log means simpler values.
        self.low_tail = tail == "low"

    # ---- the stream and the log ----

    def _next(self) -> int:
        self.state, out = splitmix64(self.state)
        return out

    def _logged(self, kind: str):
        """The next replayed value when the log has one of this kind at this position, else None."""
        if self.pos < len(self.replay):
            entry = self.replay[self.pos]
            self.pos += 1
            if entry and entry[0] == kind:
                return entry[2]
            return None  # a different kind here: the generator took another path; draw fresh
        if self.strict and self.replay:
            raise ReplayExhausted(kind)
        return None

    def _raw_int(self, lo: int, hi: int) -> int:
        """lo..hi inclusive. Modulo, not rejection: identical in every runtime; the bias is below 2^-40 for ranges
        under 2^24."""
        lo, hi = int(lo), int(hi)
        if hi < lo:
            lo, hi = hi, lo
        span = hi - lo + 1
        if span > MASK:
            return lo + (self._next() << 64 | self._next()) % span
        return lo + self._next() % span

    def _prim(self, kind: str, bounds: list, fresh, clamp):
        got = self._logged(kind)
        if got is not None:
            value = clamp(got)
        elif self.low_tail:
            value = clamp(0)
        else:
            value = fresh()
        self.log.append([kind, bounds, value])
        return value

    # ---- primitive draws ----

    def int(self, lo: int, hi: int) -> int:
        lo, hi = (int(lo), int(hi)) if lo <= hi else (int(hi), int(lo))
        if self.constants and self._seeding():
            pool = [c for c in self._int_constants() if lo <= c <= hi]
            if pool:
                return self._prim("const", [len(pool)], lambda: pool[self._raw_int(0, len(pool) - 1)],
                                  lambda v: v if isinstance(v, int) and lo <= v <= hi else pool[0])
        return self._prim("int", [lo, hi], lambda: self._raw_int(lo, hi), lambda v: min(max(int(v), lo), hi))

    def float(self, lo: float = 0.0, hi: float = 1.0) -> float:
        lo, hi = (float(lo), float(hi)) if lo <= hi else (float(hi), float(lo))

        def fresh():
            return lo + (self._next() >> 11) * (1.0 / (1 << 53)) * (hi - lo)
        return self._prim("float", [lo, hi], fresh, lambda v: min(max(float(v), lo), hi))

    def decimal(self, lo, hi, places: int = 2) -> _decimal.Decimal:
        scale = 10 ** int(places)
        a, b = int(_decimal.Decimal(str(lo)) * scale), int(_decimal.Decimal(str(hi)) * scale)
        n = self.int(min(a, b), max(a, b))
        return _decimal.Decimal(n).scaleb(-int(places))

    def bool(self, p: float = 0.5) -> bool:
        return self._raw_bool(p, "bool")

    def _raw_bool(self, p: float, kind: str) -> bool:
        def fresh():
            return (self._next() >> 11) * (1.0 / (1 << 53)) < p
        return bool(self._prim(kind, [p], fresh, lambda v: bool(v)))

    def choice(self, seq):
        seq = list(seq)
        if not seq:
            raise IndexError("choice from an empty sequence")
        i = self._prim("choice", [len(seq)], lambda: self._raw_int(0, len(seq) - 1), lambda v: int(v) % len(seq))
        return seq[i]

    # ---- composite draws: their parts are logged ----

    def string(self, alphabet: str = DEFAULT_ALPHABET, min: int = 0, max: int = 12) -> str:  # noqa: A002
        if self.constants and self._seeding():
            pool = [c for c in self.constants if isinstance(c, str) and min <= len(c) <= max]
            if pool:
                base = self.choice(pool)
                if self.bool(0.5):
                    return base
                return self._mutate(base, alphabet or DEFAULT_ALPHABET, min, max)
        n = self.int(min, max)
        alphabet = alphabet or DEFAULT_ALPHABET
        return "".join(self.choice(alphabet) for _ in range(n))

    def bytes(self, min: int = 0, max: int = 12) -> bytes:  # noqa: A002
        n = self.int(min, max)
        return bytes(self.int(0, 255) for _ in range(n))

    def list(self, gen, min: int = 0, max: int = 8) -> list:  # noqa: A002
        n = self.int(min, max)
        return [gen(self) for _ in range(n)]

    def maybe(self, gen, p: float = 0.5):
        return gen(self) if self.bool(p) else None

    # ---- constant seeding ----

    def _seeding(self) -> bool:
        return self._raw_bool(SEED_P, "seed")

    def _int_constants(self) -> list:
        out = []
        for c in self.constants:
            if isinstance(c, int):
                out += [c, c - 1, c + 1]
            elif isinstance(c, (float, _decimal.Decimal)) and c == int(c):
                out.append(int(c))
        return list(dict.fromkeys(out))

    def _mutate(self, base: str, alphabet: str, lo: int, hi: int) -> str:
        """The constant with one character replaced, inserted or deleted, kept within [lo, hi] characters."""
        op = self.int(0, 2)
        if not base:
            op = 1
        if op == 0:
            i = self.int(0, len(base) - 1)
            return base[:i] + self.choice(alphabet) + base[i + 1:]
        if op == 1 and len(base) < hi:
            i = self.int(0, len(base))
            return base[:i] + self.choice(alphabet) + base[i:]
        if len(base) > lo and base:
            i = self.int(0, len(base) - 1)
            return base[:i] + base[i + 1:]
        return base
