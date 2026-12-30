// Live replay for TS/JS (runner/js_live.py): the recorder. It records each call the project's tests make into the watched
// functions: a digest of what went in, what came out, what the call left changed, which changed lines ran.
// The whole text becomes one string in the edited file (live-loader.js says why) and is evaluated where the tests run, so it
// is an expression: a function that takes the copy's folder and gives the function that records a call.
// Built-ins come from process.getBuiltinModule: an import here would depend on the module format and on the tests' mocks.
// __LG_CANON__ is replaced by lgcanon.mjs without its export keywords.
(function (ROOT) {
"use strict";
__LG_CANON__
function state() {
  const key = Symbol.for("legacyguard.live");
  if (globalThis[key]) return globalThis[key];
  const get = typeof process === "object" && process ? process.getBuiltinModule : undefined;
  const out = get && process.env.LG_LIVE_OUT;
  const S = { on: Boolean(out), busy: false, open: new Map(), counts: new Map(), kept: new Map(), canon, BUDGET };
  if (S.on) {
    const fs = get.call(process, "fs"), crypto = get.call(process, "crypto");
    const append = fs.appendFileSync.bind(fs), hash = crypto.createHash.bind(crypto);
    S.write = (o) => append(out, JSON.stringify(o, (k, v) => (typeof v === "bigint" ? v.toString() : v)) + "\n");
    S.digest = (text) => hash("sha256").update(text).digest("hex").slice(0, 24);
  }
  return (globalThis[key] = S);
}
function currentTest() { // [test file, test name]; node:test runs one file per process and shows no name
  const G = globalThis;
  let file = "";
  for (const e of [typeof G.expect === "function" ? G.expect : undefined, G[Symbol.for("expect-global")]]) {
    try {
      const s = e?.getState?.();
      file ||= String(s?.testPath ?? "");
      if (s?.currentTestName) return [file, s.currentTestName];
    } catch { /* not a test runner's expect */ }
  }
  return [file || String(process.argv[1] ?? ""), ""];
}
function read(S, value) { // canonical JSON text of a value, or null when it is too large or cannot be read
  S.busy = true; // reading may run a getter of the project: not a call of its own
  S.BUDGET.left = 4000;
  try {
    return JSON.stringify(S.canon(value), (k, v) => (typeof v === "bigint" ? v.toString() : v)).split(ROOT).join("<project>");
  } catch { return null; } finally { S.busy = false; }
}
// TypeScript before 5.3 or so, target ES5: `arguments` in an async function is that of a generated helper, its one argument the
// state of the generator. Such a function's parameters are passed by name too (`named`).
function generated(args) {
  try {
    const s = args.length === 1 && args[0];
    return Boolean(s && Array.isArray(s.trys) && Array.isArray(s.ops) && typeof s.sent === "function" && typeof s.label === "number");
  } catch { return false; }
}
// owner: the edited function this one belongs to; own: this is the edited function itself, not one nested in it
return function call(id, owner, own, self, args, body, made, named) {
  const S = state();
  const none = () => {};
  if (!S.on || S.busy) return body(none);
  if (self === globalThis) self = undefined; // a plain call in sloppy mode
  const open = S.open.get(owner) ?? [];
  S.open.set(owner, open);
  const inside = !own && open.length > 0;
  const lines = new Set();
  const outer = inside ? open[open.length - 1] : undefined;
  const given_names = new Set(); // names a changed line newly reads that held a value ("line|place|name")
  const ran = (ln, values) => {
    lines.add(ln); outer?.add(ln);
    for (const k of values ? Object.keys(values) : []) if (values[k] !== undefined) { given_names.add(k); outer?.held.add(k); }
  };
  lines.held = given_names;
  const [file, name] = currentTest();
  const test = file + "\0" + name;
  const total = (S.kept.get(id) ?? 0), here = (S.kept.get(id + "\0" + test) ?? 0);
  const keep = !inside && total < 400 && here < 40;
  let given = null, args0 = null, self0 = null;
  if (keep) {
    if (named && generated(args)) {
      args = named;
      while (args.length && args[args.length - 1] === undefined) args.pop(); // as `arguments`: what was not passed is not there
    } else args = Array.from(args);
    args0 = read(S, args);
    self0 = self === undefined ? "" : read(S, self);
    if (args0 !== null && self0 !== null) given = S.digest(args0 + "\0" + self0);
    S.kept.set(id, total + 1);
    S.kept.set(id + "\0" + test, here + 1);
  }
  let n = 0;
  if (given) {
    const k = id + "\0" + test + "\0" + given;
    n = S.counts.get(k) ?? 0;
    S.counts.set(k, n + 1);
  }
  open.push(lines);
  let done = false;
  const end = (kind, value) => {
    if (done) return;
    done = true;
    const at = open.indexOf(lines);
    if (at >= 0) open.splice(at, 1);
    if (!keep) return;
    // What went in, to compare with and to show; a long text would be written again for every one of up to 400 calls.
    const before = (text) => (text !== null && text.length <= 20000 ? text : null);
    const o = { id, test: name, file: file.startsWith(ROOT) ? file.slice(ROOT.length + 1) : file, in: given, n, args: before(args0), lines: [...lines], held: [...given_names],
      recv: self !== undefined, k: kind };
    try {
      if (kind === "return") {
        const result = made ? made() : value;
        o.opaque = (typeof result === "function" && !/^class[\s{]/.test(Function.prototype.toString.call(result)))
          || (result !== null && typeof result === "object" && typeof result.next === "function");
        o.v = read(S, result);
      } else {
        o.type = String(value?.name ?? typeof value);
        o.v = String(value?.message ?? value).split(ROOT).join("<project>").slice(0, 500);
      }
      if (given) {
        const args1 = read(S, args), self1 = self === undefined ? "" : read(S, self);
        o.unread = args1 === null || self1 === null || o.v === null;
        o.args1 = args1 === args0 ? null : args1;
        o.self1 = self1 === self0 ? null : self1;
        if (self1 === self0) o.self = before(self0); // the other version may have changed it: then both sides are needed
      }
      S.write(o);
    } catch { /* a result that cannot be written is not recorded */ }
  };
  let result;
  try { result = body(ran); } catch (e) { end("raise", e); throw e; }
  if (typeof Promise === "function" && result instanceof Promise) result.then((v) => end("return", v), (e) => end("raise", e));
  else end("return", result);
  return result;
};
})
