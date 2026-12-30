// Canonical, comparable form of JS values. Node built-ins only. It is also evaluated as text inside the live recorder
// (live-recorder.js), without its export keywords: a plain script, no imports. The tagged shape follows
// legacyguard/runner/lg_codec.canon ({"t": kind, "v": ...}); kinds that only JS has get their own tags: bool (Python's == takes
// true for 1), undefined, hole, symbol, js_date, map, typed, buffer, error, promise, regexp. A plain object is a "dict" with
// sorted keys, an instance an "obj" with its class and fields. Beside "v": "cls" (the class, for lists, Maps and so on only when
// it is a subclass), "own" (extra fields of a list, Map, Date ...), "state" (the fields of an instance or an error) and "ctor" (the
// class of an error that goes by another name). "unread" stands for what cannot be read, "rest" for items past MAX_ITEMS.
// In the fields of an error the frames of a stack are replaced by a mark: a copied stack changes when a line moves.
//
// NOT told apart, so a change in one of these alone is not seen:
// - the order of keys; the order of a Map or a Set within its first MAX_ITEMS entries and within the others
// - frozen objects, objects without a prototype, properties that are not enumerable (a RegExp's lastIndex)
// - objects past item MAX_ITEMS of a list, Map, Set or object (only their kind counts); items past the checksum's limit,
//   counted as "not read"; extra fields of a list of more than LONG_LIST items
// - anything deeper than MAX_DEPTH levels; one object in two places against two equal ones; a value of another realm against an equal one of this
// - what only code shows: `#x` and other hidden state behind a getter or method (Headers, Response), static fields, functions
//   (inside objects too) and classes beyond their name, iterators and promises inside objects
// - in an error's fields, a position on a line written like a stack frame ("\n    at input.yaml:3:5")
// The fields of errors share a limit (ERROR_VALUES). What lies past it is "unread" too. Whatever is unread sets BUDGET.cut, and the
// callers count such a call as no evidence of sameness. Items the checksum left out set BUDGET.partial: a pass names them.

export const MAX_DEPTH = 8;
export const MAX_ITEMS = 200;
export const ERROR_VALUES = 4000; // values read in the fields of all errors of one reading: they often point at whole graphs
export const LONG_LIST = 10000;
export const LIST_CHARS = 100000, ALL_CHARS = 200000; // characters (a number counts as one) in one checksum, in all of one reading
// left: values one reading may visit, set by live replay. The others belong to the reading that runs (see canon).
export const BUDGET = { left: Infinity, errors: 0, chars: 0, inError: false, cut: false, partial: false };
export const FOLDERS = { mask: (text) => text }; // names the folders of the check the same in every run; set by the callers
const TOO_LARGE = new Error("too large to read");

// The kinds of objects. instanceof fails for a value of another realm (under jest: errors of fs, results of structuredClone).
const TYPES = globalThis.process?.getBuiltinModule?.("util")?.types ?? {};
const tagOf = (v) => Object.prototype.toString.call(v).slice(8, -1);
// instanceof finds what `types` does not: a Proxy around a value of this realm.
export const isPromise = (v) => TYPES.isPromise(v) || (typeof Promise === "function" && v instanceof Promise);
const KINDS = Object.entries({
  promise: isPromise,
  date: (v) => TYPES.isDate(v) || v instanceof Date,
  error: (v) => TYPES.isNativeError(v) || v instanceof Error || tagOf(v) === "DOMException",
  list: (v) => Array.isArray(v),
  buffer: (v) => TYPES.isAnyArrayBuffer(v) || TYPES.isDataView(v),
  typed: (v) => TYPES.isTypedArray(v),
  map: (v) => TYPES.isMap(v) || v instanceof Map,
  set: (v) => TYPES.isSet(v) || v instanceof Set,
  url: (v) => /^URL(SearchParams)?$/.test(tagOf(v)) || (typeof URL === "function" && (v instanceof URL || v instanceof URLSearchParams)),
  regexp: (v) => TYPES.isRegExp(v) || v instanceof RegExp,
  boxed: (v) => TYPES.isBoxedPrimitive(v),
});
const CLASSED = { list: "Array", map: "Map", set: "Set", typed: "", buffer: "", boxed: "" }; // whose class is named, unless it is this one
function kindOf(v) {
  try { return KINDS.find(([, is]) => is(v))?.[0] ?? "object"; } catch { return "object"; }
}
const isClass = (f) => /^class[\s{]/.test(Function.prototype.toString.call(f));

// A result that a call alone does not describe: a function, or an iterator that shows no state (generators, those of the built-in
// collections, an object whose `next` is a closure). An instance with a method called next is described by its fields, unless
// `anyNext` (recorded calls): a lazy iterator shows some fields and hides where its values come from.
export function isOpaque(v, anyNext = false) {
  try {
    if (typeof v === "function") return !isClass(v);
    return v !== null && typeof v === "object" && typeof v.next === "function" && (anyNext || Object.prototype.hasOwnProperty.call(v, "next") || !Object.keys(v).length);
  } catch { return false; }
}

function floatRepr(n) {
  if (Number.isNaN(n)) return "nan";
  if (n === Infinity) return "inf";
  if (n === -Infinity) return "-inf";
  if (Object.is(n, -0)) return "-0.0";
  return String(n);
}

// The frames of a stack: lines that end in line and column, or that stand for the engine's own code.
const FRAMES = /(?:\n[ \t]+at [^\n]*(?::\d+:\d+\)?|\((?:<anonymous>|native|index \d+)\))(?=\n|$))+/g;
function textOf(x) {
  const text = FOLDERS.mask(String(x));
  return BUDGET.inError && text.includes("\n") ? text.replace(FRAMES, "\n    at <stack>") : text;
}
const described = (e) => { try { return String(e); } catch { return Object.prototype.toString.call(e); } }; // what was thrown, when it is no error
// The name or message of an error as text; one that is an object without a text of its own as JSON.
function say(get) {
  try {
    const x = get(), text = textOf(x);
    return typeof x === "object" && text.startsWith("[object ") ? textOf(JSON.stringify(x)) : text;
  } catch {
    BUDGET.cut = true;
    return "<cannot be read>";
  }
}
const sortBy = (arr, f) => arr.map((x) => [f(x), x]).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)).map(([, x]) => x);

function className(v) {
  const proto = Object.getPrototypeOf(v);
  return (proto && proto.constructor && proto.constructor.name) || "Object";
}

// ---------------------------------------------------------------- the checksum
const SEED = 0x811c9dc5, HOLE = Symbol("hole"), UNREAD = Symbol("unread"), NUMBER = new Float64Array(1), WORDS = new Uint32Array(NUMBER.buffer);
function stir(h) {
  h = Math.imul(h ^ (h >>> 16), 0x85ebca6b);
  h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35);
  return h ^ (h >>> 16);
}

// The checksum h with one more value in it: a plain value whole, an object by its kind only.
function mix(h, x) {
  if (typeof x === "number") {
    NUMBER[0] = x;
    BUDGET.chars -= 1;
    return Number.isNaN(x) ? stir(h ^ 0x7ff80000) : stir(stir(h ^ WORDS[0]) ^ WORDS[1]);
  }
  const kind = x === null ? "null" : Array.isArray(x) ? "list" : typeof x;
  const text = kind + (kind === "list" || kind === "object" || kind === "function" ? "" : " " + textOf(x));
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 0x01000193);
  BUDGET.chars -= text.length;
  return stir(h ^ text.length);
}

// What stands past MAX_ITEMS: how much, and a checksum; nothing when there is no more. add(h, i): the checksum h with item i in it,
// or undefined when there is none (total is Infinity for what only an iterator tells; size is what the value says itself).
// form "list": the place of an item counts; "set": it does not; "pairs": nor here, and the entry is a pair as the others.
function restOf(total, add, form, size = total) {
  if (total <= MAX_ITEMS) return [];
  const floor = Math.max(0, BUDGET.chars - LIST_CHARS);
  let sum = SEED, i = MAX_ITEMS;
  for (; i < total && BUDGET.chars > floor; i++) {
    const h = add(form === "list" ? sum : SEED, i);
    if (h === undefined) total = i;
    else sum = form === "list" ? h : (sum + h) | 0;
  }
  if (total <= MAX_ITEMS) return [];
  if (i < total) BUDGET.partial = true;
  const all = total === Infinity ? Math.max(Number(size) || 0, i) : total;
  const what = `${all - MAX_ITEMS} more` + (i < total ? `, ${all - i || "others"} of them not read` : ""), check = (sum >>> 0).toString(16);
  return [form === "pairs" ? [{ t: "rest", v: what }, { t: "rest", v: check }] : { t: "rest", v: `${what} (${check})` }];
}

// ---------------------------------------------------------------- reading a value
// One value in canonical form. What cannot be read (a detached buffer, a getter that throws) becomes a tag of its own, so that
// what stands beside it is kept. Among the fields of an error (BUDGET.inError) the limit marks a value instead of ending the reading.
function visit(get, depth, seen) {
  try { return encode(get(), depth, seen); } catch (e) {
    if (e === TOO_LARGE && !BUDGET.inError) throw e;
    BUDGET.cut = true;
    return { t: "unread", v: e === TOO_LARGE ? e.message : say(() => described(e)) };
  }
}
const plainly = (get) => { try { return get(); } catch { BUDGET.cut = true; return UNREAD; } }; // for the checksum

// The names of the own enumerable fields; indexed: without those of the items of a list.
function namesOf(value, indexed) {
  if (indexed && value.length > LONG_LIST) return [];
  const names = Object.keys(value), symbols = Object.getOwnPropertySymbols(value).filter((k) => Object.prototype.propertyIsEnumerable.call(value, k));
  if (!indexed) return [...names, ...symbols];
  while (names.length && String(names[names.length - 1] >>> 0) !== names[names.length - 1]) symbols.push(names.pop()); // indexes come first
  return symbols;
}

function fieldsOf(value, names, next) {
  const keys = sortBy(names, textOf);
  return { t: "dict", v: [...keys.slice(0, MAX_ITEMS).map((k) => [typeof k === "symbol" ? next(() => k) : { t: "v", v: textOf(k) }, next(() => value[k])]),
    ...restOf(keys.length, (h, i) => mix(mix(h, keys[i]), plainly(() => value[keys[i]])), "pairs")] };
}

function errorOf(value, next) {
  const cls = say(() => value.name || className(value)), ctor = say(() => className(value));
  const names = namesOf(value).filter((k) => !["name", "message", "stack"].includes(k));
  for (const k of ["cause", "errors"]) if (Object.prototype.hasOwnProperty.call(value, k) && !names.includes(k)) names.push(k);
  return { t: "error", cls, v: say(() => value.message ?? ""), ...(ctor !== cls ? { ctor } : {}), ...(names.length ? { state: inError(() => fieldsOf(value, names, next)) } : {}) };
}
function inError(read) {
  const outside = BUDGET.inError;
  BUDGET.inError = true;
  try { return read(); } finally { BUDGET.inError = outside; }
}

const itemsOf = (value, one) => Array.from({ length: Math.min(value.length, MAX_ITEMS) }, (_, i) => one(i));
const itemAt = (list, i) => { const x = list[i]; return x === undefined && !(i in list) ? HOLE : x; };
// The first items of an iterable, how many there are (Infinity: more than these), and the iterator, which stands behind them.
function firstOf(iterable) {
  const from = iterable[Symbol.iterator](), items = [];
  while (items.length < MAX_ITEMS) {
    const { done, value } = from.next();
    if (done) return [items, items.length, from];
    items.push(value);
  }
  return [items, Infinity, from];
}
const numberOf = (x) => (typeof x === "bigint" ? x.toString() : Number.isInteger(x) && !Object.is(x, -0) ? x : floatRepr(x));

// The parts of an object by its kind, without its extra fields.
const PARTS = {
  promise: () => ({ t: "promise" }),
  date: (value) => ({ t: "js_date", v: Number.isNaN(value.getTime()) ? "Invalid Date" : value.toISOString() }),
  regexp: (value) => ({ t: "regexp", v: textOf(value) }),
  list: (value, next) => ({ t: "list", v: [...itemsOf(value, (i) => next(() => itemAt(value, i))),
    ...restOf(value.length, (h, i) => mix(h, plainly(() => itemAt(value, i))), "list")] }),
  typed: (value) => ({ t: "typed", v: [...itemsOf(value, (i) => numberOf(value[i])), ...restOf(value.length, (h, i) => mix(h, value[i]), "list")] }),
  buffer(value) {
    if ((TYPES.isDataView(value) ? value.buffer : value).detached) return { t: "buffer", v: "detached" };
    const bytes = TYPES.isDataView(value) ? new Uint8Array(value.buffer, value.byteOffset, value.byteLength) : new Uint8Array(value);
    return { ...PARTS.typed(bytes), t: "buffer" };
  },
  map(value, next) {
    // through the value's own method: a subclass may keep its data itself, and a Proxy has no storage
    const [items, total, from] = firstOf(value.entries());
    const add = (h) => { const { done, value: pair } = from.next(); return done ? undefined : mix(mix(h, pair[0]), pair[1]); };
    return { t: "map", v: [...sortBy(items.map(([k, v]) => [next(() => k), next(() => v)]), (kv) => JSON.stringify(kv[0])), ...restOf(total, add, "pairs", value.size)] };
  },
  set(value, next) {
    const [items, total, from] = firstOf(value);
    const add = (h) => { const { done, value: x } = from.next(); return done ? undefined : mix(h, x); };
    return { t: "set", v: [...sortBy(items.map((x) => next(() => x)), JSON.stringify), ...restOf(total, add, "set", value.size)] };
  },
};

function encode(value, depth, seen) {
  BUDGET.left -= 1;
  if (BUDGET.inError) BUDGET.errors -= 1;
  if (value === undefined) return { t: "undefined" };
  if (value === null) return { t: "v", v: null };
  const ty = typeof value;
  if (ty === "boolean") return { t: "bool", v: value };
  if (ty === "string") return { t: "v", v: textOf(value) };
  if (ty === "number") return Number.isSafeInteger(value) && !Object.is(value, -0) ? { t: "v", v: value } : { t: "float", v: floatRepr(value) };
  if (ty === "bigint") return { t: "bigint", v: value.toString() };
  if (value === HOLE) return { t: "hole" };
  if (ty === "symbol") return { t: "symbol", v: value.description ?? "" };
  if (ty === "function") return isClass(value) ? { t: "class", v: value.name || "?" } : { t: "callable", v: value.name || "<anonymous>" };
  if (depth > MAX_DEPTH) return { t: "deep" };
  if (seen.has(value)) return { t: "cycle" };
  if (BUDGET.left < 0 || (BUDGET.inError && BUDGET.errors < 0)) throw TOO_LARGE; // plain values are always read
  seen = new Set(seen).add(value);
  const kind = kindOf(value), next = (get) => visit(get, depth + 1, seen);
  if (kind === "error") return errorOf(value, next);
  const cls = className(value), proto = Object.getPrototypeOf(value);
  if (kind === "object") {
    const fields = fieldsOf(value, namesOf(value), next);
    // the prototype of plain objects, of any realm
    return proto === null || Object.prototype.hasOwnProperty.call(proto, "isPrototypeOf") ? fields : { t: "obj", cls, state: fields };
  }
  if (kind === "url") return { t: "obj", cls, state: { t: "v", v: textOf(value) } };
  const parts = kind === "boxed" ? { t: "obj", state: next(() => value.valueOf()) } : PARTS[kind](value, next);
  const own = namesOf(value, kind === "list" || kind === "typed");
  return { ...parts, ...(kind in CLASSED && cls !== CLASSED[kind] ? { cls } : {}), ...(own.length ? { own: fieldsOf(value, own, next) } : {}) };
}

export function canon(value) {
  Object.assign(BUDGET, { errors: ERROR_VALUES, chars: ALL_CHARS, inError: false });
  return visit(() => value, 0, new Set());
}

// What a call threw: type and message (its first 500 characters and a checksum of the others), the class where the type does not
// say it, and "own": the fields of an error, or all of another object.
export function thrown(e) {
  const c = e !== null && (typeof e === "object" || typeof e === "function") ? canon(e) : {};
  const text = say(() => e?.message ?? described(e)), more = text.slice(500);
  return { type: say(() => e?.name ?? typeof e), v: more ? `${text.slice(0, 500)}... ${more.length} more (${(mix(SEED, more) >>> 0).toString(16)})` : text,
    own: (c.t === "error" ? c.state : c.t && c) ?? null, ...(c.ctor ? { ctor: c.ctor } : {}) };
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
