// M5 step 3 (plan docs/research/2026-12-13-m5-plan.md): runs one TS/JS target function on a list of inputs in ONE tree
// and writes one JSON outcome line per input. Node built-ins only (the lg_worker rule). Provisional choices D2-D5 (a):
// Node's own type stripping, V8 precise coverage through node:inspector, our own fake clock and timers, async results
// awaited within the per-input limit.
//
// Usage: node runner.mjs <spec.json>   spec: {root, file, qualname, out, timeout_ms?, source?, items: [...]}
//   source: the target file's text to run instead of the file (a planted bug); line numbers must stay the same.
//   gate_source: the same for gate_file. Text made by runner/js_reach.py reports the changed lines it runs: outcome "ran".
//   item: {id, args: [...]}                         plain inputs (lgcanon.decode form)
//         {id, harness: "/abs/h.ts", seed: N, log?}  a harness recipe (generate(rng)); log replays a recipe
//         {id, harness: "/abs/h.ts", example: i}     the i-th record of the harness's examples()
// Outcome: {id, k: return|raise|blocked|setup_failed, v?, then?, error?, state: {args, self}, lines, blocks, recipe?,
//           args_canon, ms}. An endless synchronous loop cannot be cut from inside its own thread: a watchdog
//           thread writes the input's "timeout" line and kills the process (the guard starts a new one for the rest).

import { readFileSync, appendFileSync } from "node:fs";
import { register, stripTypeScriptTypes, syncBuiltinESMExports } from "node:module";
import { pathToFileURL } from "node:url";
import { Worker } from "node:worker_threads";
import { Session } from "node:inspector";
import { Rng } from "./lgrand.mjs";
import { BUDGET, FOLDERS, canon, decode, isOpaque, thrown } from "./lgcanon.mjs";

const spec = JSON.parse(readFileSync(process.argv[2], "utf8"));
const ROOT = spec.root.replace(/\/$/, "");
if (spec.folders) { // {labels: {folder: name}, text: pattern}, runner/lg_codec's: named before anything is sorted, cut or put in a checksum
  const { labels, text } = spec.folders, known = Object.keys(labels), find = new RegExp(text, "g");
  FOLDERS.mask = (s) => (known.some((k) => s.includes(k)) ? s.replace(find, (_, path, state) => labels[path] + (labels[path] === "<project>" ? "" : state)) : s);
}
const TARGET_PATH = `${ROOT}/${spec.file}`;
const TARGET_URL = pathToFileURL(TARGET_PATH).href;
const [OWNER, ...REST] = spec.qualname.split(".");
const METHOD = REST.join(".");
const LIMIT = spec.timeout_ms ?? 5000;
const write = (o) => appendFileSync(spec.out, JSON.stringify(o, (k, v) => (typeof v === "bigint" ? v.toString() : v)) + "\n");

// The watchdog: BEAT[0] goes up when an input starts and when it ends (odd: one is running), BEAT[1] is its position.
const BEAT = new Int32Array(new SharedArrayBuffer(8));
new Worker(`
  const { workerData: { beat, out, limit, ids } } = require("node:worker_threads");
  const { appendFileSync } = require("node:fs");
  for (;;) {
    const seen = Atomics.load(beat, 0);
    if (Atomics.wait(beat, 0, seen, seen % 2 ? limit : Infinity) === "timed-out") {
      appendFileSync(out, JSON.stringify({ id: ids[Atomics.load(beat, 1)], k: "timeout", error: "timeout", blocks: [] }) + "\\n");
      process.kill(process.pid, "SIGKILL");
    }
  }`, { eval: true, execArgv: [], workerData: { beat: BEAT, out: spec.out, limit: LIMIT + 500, ids: spec.items.map((it) => it.id) } }).unref();
const beat = () => { Atomics.add(BEAT, 0, 1); Atomics.notify(BEAT, 0); };

// The target's text as V8 will see it. TypeScript that strips cleanly keeps every offset (types become spaces); syntax
// strip mode refuses (parameter properties, enums, namespaces) is transformed here with a source map, and coverage is
// mapped back to the original lines through it.
function prepare(path, url, raw) {
  // -> { gen, map }: map is generated line (0-based) -> [[genCol, originalLine 1-based], ...], or null (offsets kept)
  if (!/\.[mc]?ts$/.test(path)) return { gen: raw, map: null };
  try {
    stripTypeScriptTypes(raw, { mode: "strip" });
    return { gen: raw, map: null };
  } catch {
    try {
      const gen = stripTypeScriptTypes(raw, { mode: "transform", sourceMap: true, sourceUrl: url });
      return { gen, map: decodeMap(gen) };
    } catch { return { gen: raw, map: null }; } // the import then fails with Node's own message
  }
}
const RAW = spec.source ?? readFileSync(TARGET_PATH, "utf8");
const { gen: GEN, map: LINE_MAP } = prepare(TARGET_PATH, TARGET_URL, RAW);
// The file whose lines are reported: the target's, or (a caller of an edited function) the edited function's file.
const GATE_PATH = spec.gate_file ? `${ROOT}/${spec.gate_file}` : TARGET_PATH;
const GATE_URL = pathToFileURL(GATE_PATH).href;
const GATE = GATE_PATH === TARGET_PATH ? { gen: GEN, map: LINE_MAP }
  : (() => { try { return prepare(GATE_PATH, GATE_URL, spec.gate_source ?? readFileSync(GATE_PATH, "utf8")); } catch { return { gen: "", map: null }; } })();

function decodeMap(code) {
  const m = /\/\/# sourceMappingURL=data:application\/json[^,]*base64,([A-Za-z0-9+/=]+)\s*$/.exec(code);
  if (!m) return null;
  const map = JSON.parse(Buffer.from(m[1], "base64").toString("utf8"));
  const B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  const out = [];
  let srcLine = 0, srcCol = 0, srcIdx = 0, name = 0;
  for (const line of map.mappings.split(";")) {
    const segs = [];
    let genCol = 0;
    for (const seg of line.split(",")) {
      if (!seg) continue;
      const vals = [];
      let shift = 0, value = 0;
      for (const ch of seg) {
        const d = B64.indexOf(ch);
        value += (d & 31) << shift;
        if (d & 32) { shift += 5; continue; }
        vals.push(value & 1 ? -(value >> 1) : value >> 1);
        shift = 0; value = 0;
      }
      genCol += vals[0];
      if (vals.length >= 4) {
        srcIdx += vals[1]; srcLine += vals[2]; srcCol += vals[3];
        if (vals.length >= 5) name += vals[4];
        segs.push([genCol, srcLine + 1]);
      }
    }
    out.push(segs);
  }
  return out;
}

// {"t": "new"} argument tags: classes to resolve before the inputs run (those of the target file are exported by the
// loader under __lg_c_<name>).
const NEW_TAGS = [];
(function walk(x) {
  if (Array.isArray(x)) x.forEach(walk);
  else if (x && typeof x === "object") {
    if (x.t === "new" && typeof x.cls === "string" && typeof x.from === "string") NEW_TAGS.push([x.from, x.cls]);
    Object.values(x).forEach(walk);
  }
})(spec.items.map((it) => [it.args, it.construct]));
const EXTRA_NAMES = [...new Set(NEW_TAGS.filter(([f]) => f === spec.file).map(([, c]) => c))];

register(new URL("./loader-hooks.mjs", import.meta.url), {
  data: { root: ROOT, aliases: spec.aliases ?? [], targetUrl: TARGET_URL, targetName: OWNER, sourceOverride: spec.source ?? null,
          transformed: LINE_MAP ? GEN : null, extraNames: EXTRA_NAMES,
          gateUrl: GATE_URL !== TARGET_URL ? GATE_URL : null, gateTransformed: GATE_URL !== TARGET_URL && GATE.map ? GATE.gen : null,
          gateSource: GATE_URL !== TARGET_URL ? spec.gate_source ?? null : null },
});

// ---------------------------------------------------------------- blocks (only while a compared call runs)
const BLOCKS = [];
let CALLING = false;
class GuardBlocked extends Error { constructor(kind, what) { super(`blocked by LegacyGuard: ${kind} (${what})`); this.name = "GuardBlocked"; } }
function guard(obj, name, kind) {
  const orig = obj?.[name];
  if (typeof orig !== "function") return;
  obj[name] = function (...a) {
    if (CALLING) { BLOCKS.push(kind); throw new GuardBlocked(kind, name); }
    return orig.apply(this, a);
  };
}
const fs = await import("node:fs");
const fsp = await import("node:fs/promises");
for (const n of ["writeFileSync", "writeFile", "appendFileSync", "appendFile", "mkdirSync", "mkdir", "rmSync", "rm",
  "rmdirSync", "rmdir", "unlinkSync", "unlink", "renameSync", "rename", "createWriteStream", "copyFileSync", "copyFile",
  "truncateSync", "truncate", "chmodSync", "chmod", "symlinkSync", "symlink"]) guard(fs.default, n, "file write");
for (const n of ["writeFile", "appendFile", "mkdir", "rm", "rmdir", "unlink", "rename", "copyFile", "truncate", "chmod",
  "symlink", "open"]) guard(fsp.default, n, "file write");
const net = (await import("node:net")).default;
for (const n of ["connect", "createConnection"]) guard(net, n, "network");
guard(net.Socket.prototype, "connect", "network");
for (const m of ["node:http", "node:https"]) { const h = (await import(m)).default; guard(h, "request", "network"); guard(h, "get", "network"); }
guard((await import("node:dns")).default, "lookup", "network");
guard(globalThis, "fetch", "network");
const cp = (await import("node:child_process")).default;
for (const n of ["spawn", "spawnSync", "exec", "execSync", "execFile", "execFileSync", "fork"]) guard(cp, n, "subprocess");
syncBuiltinESMExports();

// ---------------------------------------------------------------- determinism (reset before every input)
const RealDate = Date;
const realSetImmediate = setImmediate;
const realSetTimeout = setTimeout;
const START = RealDate.UTC(2026, 0, 1, 12, 0, 0);
let NOW = START;
const tick = () => (NOW += 1);
class FakeDate extends RealDate {
  constructor(...a) { if (a.length === 0) super(tick()); else super(...a); }
  static now() { return tick(); }
}
let TIMERS = [];
let TIMER_ID = 0;
function fakeSet(cb, ms, args, repeat) {
  const id = ++TIMER_ID;
  TIMERS.push({ id, at: NOW + Math.max(0, Number(ms) || 0), cb, args, repeat: repeat ? Math.max(1, Number(ms) || 1) : 0 });
  return id;
}
const fakeTimers = {
  setTimeout: (cb, ms, ...args) => fakeSet(cb, ms, args, false),
  setInterval: (cb, ms, ...args) => fakeSet(cb, ms, args, true),
  setImmediate: (cb, ...args) => fakeSet(cb, 0, args, false),
  clearTimeout: (id) => { TIMERS = TIMERS.filter((t) => t.id !== id); },
  clearInterval: (id) => { TIMERS = TIMERS.filter((t) => t.id !== id); },
  clearImmediate: (id) => { TIMERS = TIMERS.filter((t) => t.id !== id); },
};
let RNG = new Rng(0);
function reset() {
  NOW = START; TIMERS = []; TIMER_ID = 0; RNG = new Rng(0); BLOCKS.length = 0;
}
globalThis.Date = FakeDate;
Math.random = () => RNG.float(0, 1);
const perfNow = performance.now.bind(performance);
performance.now = () => tick() - START;
const webcrypto = globalThis.crypto;
if (webcrypto) {
  webcrypto.randomUUID = () => {
    const h = Array.from({ length: 32 }, () => RNG.int(0, 15).toString(16));
    h[12] = "4"; h[16] = ((parseInt(h[16], 16) & 3) | 8).toString(16);
    const s = h.join("");
    return `${s.slice(0, 8)}-${s.slice(8, 12)}-${s.slice(12, 16)}-${s.slice(16, 20)}-${s.slice(20)}`;
  };
  webcrypto.getRandomValues = (arr) => { for (let i = 0; i < arr.length; i++) arr[i] = RNG.int(0, 255); return arr; };
}
const TIMER_NAMES = Object.keys(fakeTimers);
const savedTimers = Object.fromEntries(TIMER_NAMES.map((n) => [n, globalThis[n]]));
const useFakeTimers = (on) => { for (const n of TIMER_NAMES) globalThis[n] = on ? fakeTimers[n] : savedTimers[n]; };

// Run the fake timers until the promise settles, the queue is empty, or the limit passes.
async function settle(promise, deadline) {
  let done = false, value, error, failed = false;
  promise.then((v) => { done = true; value = v; }, (e) => { done = true; failed = true; error = e; });
  for (let spins = 0; !done; spins++) {
    await new Promise((r) => realSetImmediate(r));
    if (done) break;
    if (perfNow() > deadline) throw Object.assign(new Error("timeout"), { lgTimeout: true });
    if (TIMERS.length) {
      TIMERS.sort((a, b) => a.at - b.at || a.id - b.id);
      const t = TIMERS.shift();
      if (t.at > NOW) NOW = t.at;
      if (t.repeat) TIMERS.push({ ...t, at: NOW + t.repeat });
      try { t.cb(...t.args); } catch { /* a throwing timer callback does not end the call */ }
    } else if (spins > 50) {
      await new Promise((r) => realSetTimeout(r, 5)); // real I/O that is not blocked: give it a moment
    }
  }
  if (failed) throw error;
  return value;
}

// ---------------------------------------------------------------- coverage (V8 precise, target file only)
const session = new Session();
session.connect();
const post = (method, params = {}) => {
  let out, err;
  session.post(method, params, (e, r) => { err = e; out = r; });
  if (err) throw err;
  return out;
};
post("Profiler.enable");
post("Profiler.startPreciseCoverage", { callCount: true, detailed: true });

const SOURCE = GATE.gen;
const GATE_MAP = GATE.map;
const LINE_STARTS = [0];
for (let i = 0; i < SOURCE.length; i++) if (SOURCE[i] === "\n") LINE_STARTS.push(i + 1);
function lineOf(offset) {
  let lo = 0, hi = LINE_STARTS.length - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (LINE_STARTS[mid] <= offset) lo = mid; else hi = mid - 1; }
  return lo;
}
function linesRun() {
  const res = post("Profiler.takePreciseCoverage");
  const script = res?.result?.find((s) => s.url === GATE_URL);
  if (!script) return [];
  const counts = new Int32Array(SOURCE.length + 2).fill(-1);
  const fns = [...script.functions].sort((a, b) => a.ranges[0].startOffset - b.ranges[0].startOffset
    || b.ranges[0].endOffset - a.ranges[0].endOffset);
  for (const f of fns) for (const r of f.ranges) counts.fill(r.count, r.startOffset, Math.min(r.endOffset, SOURCE.length));
  // A function that was entered ran the line its own text starts on: "export function f(" begins outside f's range.
  const entered = new Set();
  for (const f of fns) if (f.ranges[0].count > 0 && f.ranges[0].startOffset > 0) entered.add(lineOf(f.ranges[0].startOffset));
  const out = [];
  for (let ln = 0; ln < LINE_STARTS.length; ln++) {
    let i = LINE_STARTS[ln];
    const end = ln + 1 < LINE_STARTS.length ? LINE_STARTS[ln + 1] : SOURCE.length;
    while (i < end && /\s/.test(SOURCE[i])) i++;
    if (!(i < end && (counts[i] > 0 || entered.has(ln)))) continue;
    if (!GATE_MAP) { out.push(ln + 1); continue; }
    const col = i - LINE_STARTS[ln];
    const segs = GATE_MAP[ln] || [];
    let orig = null;
    for (const [c, o] of segs) { if (c <= col) orig = o; else break; }
    if (orig === null && segs.length) orig = segs[0][1];
    if (orig !== null) out.push(orig);
  }
  return [...new Set(out)].sort((a, b) => a - b);
}

// ---------------------------------------------------------------- the target
let OWNER_VALUE;
let TARGET_MOD = {};
try {
  const mod = await import(TARGET_URL);
  TARGET_MOD = mod;
  OWNER_VALUE = OWNER === "default" ? (mod.default?.default ?? mod.default) : (mod.__lg_target__ ?? mod.default?.__lg_target__);
  if (OWNER_VALUE === undefined) throw new Error(`${OWNER} was not found in ${spec.file}`);
} catch (e) {
  const load = { name: String(e?.name), message: String(e?.message), code: e?.code, url: e?.url, from: e?.requireStack?.[0], // for runner/js_load.py
    at: /(?:file:\/\/)?\/[^\n()]*?:\d+(?::\d+)?(?=\)?$)/m.exec(String(e?.stack))?.[0] };
  for (const it of spec.items) write({ id: it.id, k: "setup_failed", error: `import: ${e?.name}: ${e?.message}`, load });
  process.exit(0);
}
const CLASSES = {};
for (const [from, cls] of NEW_TAGS) {
  const key = `${from}::${cls}`;
  if (key in CLASSES) continue;
  try {
    if (from === spec.file) CLASSES[key] = TARGET_MOD[`__lg_c_${cls}`] ?? TARGET_MOD.default?.[`__lg_c_${cls}`];
    else {
      const m = await import(pathToFileURL(`${ROOT}/${from}`).href);
      CLASSES[key] = m[cls] ?? m.default?.[cls] ?? (m.default?.name === cls ? m.default : undefined);
    }
  } catch { CLASSES[key] = undefined; }
}

function resolveTarget(self) {
  if (METHOD === "constructor") return { fn: (...a) => new OWNER_VALUE(...a), self: OWNER_VALUE }; // the result is the instance
  if (!METHOD) return { fn: OWNER_VALUE, self: undefined };
  const isStatic = typeof OWNER_VALUE[METHOD] === "function" && !(METHOD in (OWNER_VALUE.prototype ?? {}));
  if (isStatic) return { fn: OWNER_VALUE[METHOD], self: OWNER_VALUE };
  const desc = OWNER_VALUE.prototype ? Object.getOwnPropertyDescriptor(OWNER_VALUE.prototype, METHOD) : undefined;
  if (desc && desc.get && METHOD_KIND !== "set") return { fn: desc.get, self };
  if (desc && desc.set && METHOD_KIND === "set") return { fn: desc.set, self };
  let fn = OWNER_VALUE.prototype?.[METHOD];
  if (typeof fn !== "function" && self && typeof self[METHOD] === "function") fn = self[METHOD]; // a class field
  return { fn, self };
}
const METHOD_KIND = spec.method_kind ?? "";

const harnesses = new Map();
async function harnessOf(path) {
  if (!harnesses.has(path)) harnesses.set(path, await import(pathToFileURL(path).href));
  return harnesses.get(path);
}

function recordShape(rec) {
  if (Array.isArray(rec)) return { args: rec, self: undefined };
  if (rec && typeof rec === "object" && ("args" in rec || "self" in rec)) return { args: rec.args ?? [], self: rec.self };
  return { args: [rec], self: undefined };
}

for (const [position, item] of spec.items.entries()) {
  if (Atomics.load(BEAT, 0) % 2) beat(); // the last input ended
  Atomics.store(BEAT, 1, position);
  beat();
  reset();
  const began = perfNow();
  const out = { id: item.id, blocks: [] };
  let args, self, harness, rng;
  try {
    if (item.harness) {
      harness = await harnessOf(item.harness);
      let rec;
      if (item.example !== undefined) rec = (harness.examples?.() ?? [])[item.example];
      else {
        rng = new Rng(item.seed ?? 0, { log: item.log ?? null, constants: item.constants ?? [], tail: item.tail ?? "fresh" });
        rec = harness.generate(rng);
        out.recipe = rng.log;
      }
      ({ args, self } = recordShape(rec));
      out.harness_self = self !== undefined;
    } else {
      self = undefined;
      CALLING = true; // building arguments and the receiver runs project code: the same blocks apply
      try {
        args = decode(item.args ?? [], CLASSES);
        if (item.construct !== undefined && METHOD) self = new OWNER_VALUE(...decode(item.construct, CLASSES));
      } finally { CALLING = false; }
      if (BLOCKS.length) throw Object.assign(new Error(`building the inputs needs ${BLOCKS[0]}`), { name: "Blocked" });
    }
  } catch (e) {
    write({ ...out, k: "setup_failed", error: `${item.harness ? "harness" : "inputs"}: ${e?.name}: ${e?.message}` });
    continue;
  }
  const { fn, self: receiver } = resolveTarget(self);
  if (typeof fn !== "function") { write({ ...out, k: "setup_failed", error: `${spec.qualname} is not a function` }); continue; }
  if (METHOD && receiver === undefined) { write({ ...out, k: "setup_failed", error: "no receiver for a method" }); continue; }
  out.args_canon = receiver === undefined || !METHOD || METHOD === "constructor" ? canon(args) : canon({ args, self: receiver });
  reset();
  linesRun(); // drop the counts of building the input
  const ran = globalThis[Symbol.for("legacyguard.ran")] = new Set();
  const deadline = perfNow() + LIMIT;
  BUDGET.cut = BUDGET.partial = false;
  CALLING = true;
  useFakeTimers(true);
  try {
    let got = harness?.call ? harness.call(fn.bind(receiver), { args, self: receiver }) : fn.apply(receiver, args);
    if (got && typeof got.then === "function") {
      out.awaited = true; // not compared: runner/js_rating.py tells a promise from a plain result
      got = await settle(Promise.resolve(got), deadline);
    }
    if (harness && !harness.call && typeof got === "function" && !/^class[\s{]/.test(Function.prototype.toString.call(got))) {
      try {
        let then = got();
        if (then && typeof then.then === "function") then = await settle(Promise.resolve(then), deadline);
        out.then = { k: "return", v: canon(then) };
      } catch (e) { out.then = { k: "raise", ...thrown(e) }; }
    }
    out.k = "return";
    out.v = canon(got);
    out.opaque = isOpaque(got);
  } catch (e) {
    if (e?.lgTimeout) out.k = "timeout";
    else Object.assign(out, { k: "raise", ...thrown(e) });
  } finally {
    CALLING = false;
    useFakeTimers(false);
  }
  if (BLOCKS.length) { out.k = "blocked"; out.blocks = [...new Set(BLOCKS)]; }
  out.lines = linesRun();
  if (globalThis[Symbol.for("legacyguard.marked")]) out.ran = [...ran];
  out.state = { args: canon(args), self: receiver === undefined || !METHOD || METHOD === "constructor" ? null : canon(receiver) };
  out.cut = BUDGET.cut; // something of it could not be read
  out.partial = BUDGET.partial;
  out.ms = Math.round(perfNow() - began);
  write(out);
}
process.exit(0);
