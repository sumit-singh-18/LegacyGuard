// M5 step 1: canonical, comparable form of JS values. Node built-ins only. The tagged shape follows
// legacyguard/runner/lg_codec.canon ({"t": kind, "v": ...}); kinds that only JS has get their own tags:
// undefined, symbol, js_date, typed, error, promise. Maps and Sets are order-independent (sorted by the JSON text of
// the canonical key), plain objects are "dict"s with sorted keys, class instances are "obj" with their own fields.

export const MAX_DEPTH = 8;
export const MAX_ITEMS = 200;
export const BUDGET = { left: Infinity }; // values one reading may visit (live replay sets it: objects there can be whole graphs)

function floatRepr(n) {
  if (Number.isNaN(n)) return "nan";
  if (n === Infinity) return "inf";
  if (n === -Infinity) return "-inf";
  if (Object.is(n, -0)) return "-0.0";
  return String(n);
}

const keyText = (c) => JSON.stringify(c);
const sortBy = (arr, f) => arr.sort((a, b) => (f(a) < f(b) ? -1 : f(a) > f(b) ? 1 : 0));

function className(v) {
  const proto = Object.getPrototypeOf(v);
  return proto && proto.constructor && proto.constructor.name ? proto.constructor.name : "Object";
}

export function canon(value, depth = 0, seen = new Set()) {
  if (BUDGET.left-- <= 0) throw new Error("too large to read");
  if (value === undefined) return { t: "undefined" };
  if (value === null) return { t: "v", v: null };
  const ty = typeof value;
  if (ty === "boolean" || ty === "string") return { t: "v", v: value };
  if (ty === "number") {
    if (Number.isInteger(value) && !Object.is(value, -0)) {
      return Math.abs(value) < 2 ** 53 ? { t: "v", v: value } : { t: "float", v: floatRepr(value) };
    }
    return { t: "float", v: floatRepr(value) };
  }
  if (ty === "bigint") return { t: "bigint", v: value.toString() };
  if (ty === "symbol") return { t: "symbol", v: value.description ?? "" };
  if (ty === "function") {
    if (/^class[\s{]/.test(Function.prototype.toString.call(value))) return { t: "class", v: value.name || "?" };
    return { t: "callable", v: value.name || "<anonymous>" };
  }
  if (depth > MAX_DEPTH) return { t: "deep" };
  if (seen.has(value)) return { t: "cycle" };
  seen = new Set(seen).add(value);
  const next = (x) => canon(x, depth + 1, seen);
  if (value instanceof Date) return { t: "js_date", v: Number.isNaN(value.getTime()) ? "Invalid Date" : value.toISOString() };
  if (value instanceof Error) {
    return { t: "error", cls: value.name || className(value), v: String(value.message ?? "") };
  }
  if (typeof value.then === "function" && value instanceof Promise) return { t: "promise" };
  if (Array.isArray(value)) return { t: "list", v: value.slice(0, MAX_ITEMS).map(next) };
  if (ArrayBuffer.isView(value) && !(value instanceof DataView)) {
    return { t: "typed", cls: className(value), v: Array.from(value.slice(0, MAX_ITEMS), (x) => (typeof x === "bigint" ? x.toString() : x)) };
  }
  if (value instanceof Map) {
    const items = [...value.entries()].slice(0, MAX_ITEMS).map(([k, v]) => [next(k), next(v)]);
    return { t: "dict", v: sortBy(items, (kv) => keyText(kv[0])) };
  }
  if (value instanceof Set) {
    return { t: "set", v: sortBy([...value].slice(0, MAX_ITEMS).map(next), keyText) };
  }
  if (value instanceof URL || value instanceof URLSearchParams) return { t: "obj", cls: className(value), state: { t: "v", v: String(value) } };
  if (value instanceof RegExp) return { t: "regexp", v: String(value) };
  const own = Object.keys(value).sort().slice(0, MAX_ITEMS);
  const symbols = Object.getOwnPropertySymbols(value).filter((k) => Object.prototype.propertyIsEnumerable.call(value, k));
  const pairs = [...own.map((k) => [{ t: "v", v: k }, next(value[k])]), ...sortBy(symbols.map((k) => [next(k), next(value[k])]), (kv) => keyText(kv[0]))];
  const proto = Object.getPrototypeOf(value);
  if (proto === Object.prototype || proto === null) return { t: "dict", v: pairs };
  const state = { t: "dict", v: pairs };
  return { t: "obj", cls: className(value), state };
}

// Plain JSON inputs to JS values: tags for what JSON cannot hold.
// classes: {"<from>::<cls>": constructor} for {"t": "new", "cls", "from", "args"} tags (an argument built as
// `new Cls(...args)`); building one runs project code, so the runner decodes under its blocks.
export function decode(x, classes = null) {
  if (Array.isArray(x)) return x.map((v) => decode(v, classes));
  if (x && typeof x === "object") {
    if (x.t === "new") {
      const C = classes?.[`${x.from}::${x.cls}`];
      if (typeof C !== "function") throw Object.assign(new Error(`class ${x.cls} from ${x.from} was not found`), { name: "SetupError" });
      return new C(...decode(x.args ?? [], classes));
    }
    if (x.t === "undefined") return undefined;
    if (x.t === "bigint") return BigInt(x.v);
    if (x.t === "float") return { nan: NaN, inf: Infinity, "-inf": -Infinity, "-0.0": -0 }[x.v] ?? Number(x.v);
    if (x.t === "symbol") return Symbol(x.v);
    if (x.t === "js_fn") { // a stand-in callback: gives back its argument, or always the same value
      const v = "v" in x ? decode(x.v, classes) : undefined;
      return "v" in x ? function standIn() { return v; } : function standIn(a) { return a; };
    }
    if (x.t === "js_date") return new Date(x.v);
    if (x.t === "js_map") return new Map(x.v.map(([k, v]) => [decode(k, classes), decode(v, classes)]));
    if (x.t === "js_set") return new Set(x.v.map((v) => decode(v, classes)));
    if (x.t === "v") return x.v;
    const out = {};
    for (const [k, v] of Object.entries(x)) out[k] = decode(v, classes);
    return out;
  }
  return x;
}
