// M5 (plan docs/research/2026-12-13-m5-plan.md, step 1): the tool's random source for TypeScript/JavaScript harnesses.
// Node built-ins only. A port of legacyguard/runner/lgrand.py: the same SplitMix64 stream, the same draw kinds and the
// same log format ([kind, bounds, value]), so a recipe means the same input in both languages.
// tests/test_lgrand_node.py checks that both produce identical values and logs for the same seeds and calls.
//
// Differences that JS forces, kept small:
// - a seed may be a decimal string (JSON numbers lose precision above 2^53; tool seeds reach 2^60).
// - int draws return a Number when the value is a safe integer, else a BigInt.
// - decimal(lo, hi, places) returns a Number (n / 10^places); its log holds the exact integer n, as in Python.
// - JS cannot tell 3 from 3.0, so an integral number constant counts as an int constant (Python adds +-1 neighbours
//   only for ints, not for integral floats).

export const MASK = (1n << 64n) - 1n;
const GOLDEN = 0x9E3779B97F4A7C15n;
export const SEED_P = 0.2; // (guess) as in lgrand.py; tuning split only
export const DEFAULT_ALPHABET = "abcxyzABC019 _-./:@";
const TWO53 = 2 ** 53;
const NONE = Symbol("none");

export function splitmix64(state) {
  state = (state + GOLDEN) & MASK;
  let z = state;
  z = ((z ^ (z >> 30n)) * 0xBF58476D1CE4E5B9n) & MASK;
  z = ((z ^ (z >> 27n)) * 0x94D049BB133111EBn) & MASK;
  return [state, z ^ (z >> 31n)];
}

export class ReplayExhausted extends Error {}

const num = (b) => (b >= BigInt(Number.MIN_SAFE_INTEGER) && b <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(b) : b);
const big = (v) => (typeof v === "bigint" ? v : typeof v === "string" ? BigInt(v) : BigInt(Math.trunc(Number(v))));
const isInt = (c) => typeof c === "bigint" || (typeof c === "number" && Number.isInteger(c));
const chars = (s) => Array.from(s); // code points, as Python's str

export class Rng {
  constructor(seed = 0, { log = null, constants = [], strict = false, tail = "fresh" } = {}) {
    this.state = big(seed) & MASK;
    this.replay = (log || []).map((e) => [...e]);
    this.pos = 0;
    this.log = [];
    this.constants = constants.filter((c) => typeof c === "string" || typeof c === "bigint"
      || (typeof c === "number" && Number.isFinite(c)));
    this.strict = strict;
    this.lowTail = tail === "low";
  }

  // ---- the stream and the log ----

  _next() {
    const [s, out] = splitmix64(this.state);
    this.state = s;
    return out;
  }

  _logged(kind) {
    if (this.pos < this.replay.length) {
      const entry = this.replay[this.pos];
      this.pos += 1;
      if (entry && entry[0] === kind) return entry[2];
      return NONE;
    }
    if (this.strict && this.replay.length) throw new ReplayExhausted(kind);
    return NONE;
  }

  _rawInt(lo, hi) {
    lo = big(lo); hi = big(hi);
    if (hi < lo) [lo, hi] = [hi, lo];
    const span = hi - lo + 1n;
    if (span > MASK) return num(lo + (((this._next() << 64n) | this._next()) % span));
    return num(lo + (this._next() % span));
  }

  _unit() {
    return Number(this._next() >> 11n) * (1.0 / TWO53);
  }

  _prim(kind, bounds, fresh, clamp) {
    const got = this._logged(kind);
    let value;
    if (got !== NONE && got !== null && got !== undefined) value = clamp(got);
    else if (this.lowTail) value = clamp(0);
    else value = fresh();
    this.log.push([kind, bounds, value]);
    return value;
  }

  // ---- primitive draws ----

  int(lo, hi) {
    let a = big(lo), b = big(hi);
    if (b < a) [a, b] = [b, a];
    if (this.constants.length && this._seeding()) {
      const pool = this._intConstants().filter((c) => big(c) >= a && big(c) <= b);
      if (pool.length) {
        return this._prim("const", [pool.length], () => pool[this._rawInt(0, pool.length - 1)],
          (v) => (isInt(v) && big(v) >= a && big(v) <= b ? num(big(v)) : pool[0]));
      }
    }
    return this._prim("int", [num(a), num(b)], () => this._rawInt(a, b), (v) => {
      let x = big(v);
      if (x < a) x = a;
      if (x > b) x = b;
      return num(x);
    });
  }

  float(lo = 0.0, hi = 1.0) {
    let a = Number(lo), b = Number(hi);
    if (b < a) [a, b] = [b, a];
    return this._prim("float", [a, b], () => a + this._unit() * (b - a), (v) => Math.min(Math.max(Number(v), a), b));
  }

  decimal(lo, hi, places = 2) {
    const scale = 10 ** places;
    const a = Math.round(Number(lo) * scale), b = Math.round(Number(hi) * scale);
    const n = this.int(Math.min(a, b), Math.max(a, b));
    return Number(n) / scale;
  }

  bool(p = 0.5) {
    return this._rawBool(p, "bool");
  }

  _rawBool(p, kind) {
    return Boolean(this._prim(kind, [p], () => this._unit() < p, (v) => Boolean(v)));
  }

  choice(seq) {
    const items = typeof seq === "string" ? chars(seq) : Array.from(seq);
    if (!items.length) throw new RangeError("choice from an empty sequence");
    const n = items.length;
    const i = this._prim("choice", [n], () => this._rawInt(0, n - 1), (v) => ((Number(v) % n) + n) % n);
    return items[i];
  }

  // ---- composite draws: their parts are logged ----

  string(alphabet = DEFAULT_ALPHABET, min = 0, max = 12) {
    if (this.constants.length && this._seeding()) {
      const pool = this.constants.filter((c) => typeof c === "string" && chars(c).length >= min && chars(c).length <= max);
      if (pool.length) {
        const base = this.choice(pool);
        if (this.bool(0.5)) return base;
        return this._mutate(base, alphabet || DEFAULT_ALPHABET, min, max);
      }
    }
    const n = this.int(min, max);
    const alpha = alphabet || DEFAULT_ALPHABET;
    let out = "";
    for (let i = 0; i < n; i++) out += this.choice(alpha);
    return out;
  }

  bytes(min = 0, max = 12) {
    const n = this.int(min, max);
    const out = new Uint8Array(n);
    for (let i = 0; i < n; i++) out[i] = this.int(0, 255);
    return out;
  }

  list(gen, min = 0, max = 8) {
    const n = this.int(min, max);
    const out = [];
    for (let i = 0; i < n; i++) out.push(gen(this));
    return out;
  }

  maybe(gen, p = 0.5) {
    return this.bool(p) ? gen(this) : null;
  }

  // ---- constant seeding ----

  _seeding() {
    return this._rawBool(SEED_P, "seed");
  }

  _intConstants() {
    const out = [];
    for (const c of this.constants) {
      if (isInt(c)) {
        const b = big(c);
        out.push(num(b), num(b - 1n), num(b + 1n));
      }
    }
    return [...new Map(out.map((v) => [String(v), v])).values()];
  }

  _mutate(base, alphabet, lo, hi) {
    const cs = chars(base);
    let op = this.int(0, 2);
    if (!cs.length) op = 1;
    if (op === 0) {
      const i = this.int(0, cs.length - 1);
      return cs.slice(0, i).join("") + this.choice(alphabet) + cs.slice(i + 1).join("");
    }
    if (op === 1 && cs.length < hi) {
      const i = this.int(0, cs.length);
      return cs.slice(0, i).join("") + this.choice(alphabet) + cs.slice(i).join("");
    }
    if (cs.length > lo && cs.length) {
      const i = this.int(0, cs.length - 1);
      return cs.slice(0, i).join("") + cs.slice(i + 1).join("");
    }
    return base;
  }
}
