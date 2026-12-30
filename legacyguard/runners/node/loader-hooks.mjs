// M5: module hooks for the Node runner (registered by runner.mjs through module.register). Node built-ins only.
// - "@tree/<path>" resolves to <tree root>/<path> (the tree, OLD or NEW, this process runs), so one harness file serves
//   both trees. Extensions are tried in order when the path has none.
// - The target file gets one line appended that hands its function or class to the runner, exported or not:
//   ESM `export { NAME as __lg_target__ };`, CommonJS `module.exports.__lg_target__ = NAME;`. Appending at the end
//   keeps every byte offset (and so the coverage) in place.
// - TypeScript (D2 a): every file is stripped in place (types become spaces, so every byte offset and so the coverage
//   stays exact); a file strip mode refuses (enum, namespace, parameter properties) is transformed, the target by the
//   runner, which maps coverage back through the source map. Then elide.mjs drops imports used only as types.

import { existsSync, readFileSync, statSync } from "node:fs";
import { createRequire, stripTypeScriptTypes } from "node:module";
import { Script } from "node:vm";
import { dirname, resolve as resolvePath } from "node:path";
import { elideTypeImports, toJs, typeExports } from "./elide.mjs";
import { fileURLToPath, pathToFileURL } from "node:url";

let ROOT = null;
let TARGET_URL = null;
let TARGET_NAME = null;
let SOURCE_OVERRIDE = null; // a planted-bug copy of the target file's text (mutants run in OLD only)
let EXTRA = []; // class names of the target file used as arguments ({"t": "new"} tags), exported as __lg_c_<name>
let ALIASES = []; // tsconfig paths and baseUrl, read by runner/ts_config.py (same matching rule as its candidates())
let GATE_URL = null; // a caller's run: the edited function's file, loaded so its line offsets match the runner's
let GATE_TRANSFORMED = null;
let GATE_SOURCE = null; // the edited function's file with its changed lines reporting (runner/js_reach.py)
let TRANSFORMED = null; // the target already transformed to JS by the runner (TS that strip mode refuses)
const EXTS = ["", ".ts", ".mts", ".js", ".mjs", ".cts", ".cjs", "/index.ts", "/index.js"];

export async function initialize(data) {
  ROOT = data.root;
  ALIASES = data.aliases ?? [];
  TARGET_URL = data.targetUrl;
  TARGET_NAME = data.targetName;
  SOURCE_OVERRIDE = data.sourceOverride ?? null;
  TRANSFORMED = data.transformed ?? null;
  GATE_URL = data.gateUrl ?? null;
  GATE_TRANSFORMED = data.gateTransformed ?? null;
  GATE_SOURCE = data.gateSource ?? null;
  EXTRA = (data.extraNames ?? []).filter((n) => /^[A-Za-z_$][\w$]*$/.test(n));
}

function asFile(base) {
  const stem = base.replace(/\.(js|mjs|cjs|jsx)$/, "");
  const tries = [base, ...EXTS.filter(Boolean).map((e) => stem + e), ...EXTS.filter(Boolean).map((e) => base + e)];
  return tries.find((p) => p.startsWith(ROOT + "/") && existsSync(p) && statSync(p).isFile());
}

function aliased(rel, spec) {
  let scope = null;
  const out = [];
  for (const a of ALIASES) {
    if (a.scope && !rel.startsWith(a.scope + "/")) continue;
    scope ??= a.scope;
    if (a.scope !== scope) break;
    const star = a.pattern.indexOf("*");
    if (star < 0) { if (spec === a.pattern) out.push(...a.targets); continue; }
    const pre = a.pattern.slice(0, star), post = a.pattern.slice(star + 1);
    if (!spec.startsWith(pre) || !spec.endsWith(post) || spec.length < pre.length + post.length) continue;
    const mid = spec.slice(pre.length, spec.length - post.length);
    out.push(...a.targets.map((t) => t.replace("*", () => mid)));
  }
  return out;
}

export async function resolve(specifier, context, next) {
  if (specifier.startsWith("@tree/") && ROOT) {
    const rel = specifier.slice("@tree/".length);
    for (const ext of EXTS) {
      const p = `${ROOT}/${rel}${ext}`;
      if (existsSync(p) && !p.endsWith("/")) return { url: pathToFileURL(p).href, shortCircuit: true };
    }
  }
  // TypeScript projects import siblings without an extension ("./rate") or with the ".js" spelling of a ".ts" file;
  // inside the tree, try what the TypeScript compiler would.
  if (ROOT && context.parentURL?.startsWith("file:") && !/^(node|file|data):/.test(specifier)) {
    const parent = fileURLToPath(context.parentURL);
    if (parent.startsWith(ROOT + "/") && !parent.slice(ROOT.length).includes("/node_modules/")) {
      const relative = /^\.\.?(\/|$)/.test(specifier);
      const bases = relative ? [resolvePath(dirname(parent), specifier)]
        : aliased(parent.slice(ROOT.length + 1), specifier).map((c) => `${ROOT}/${c}`);
      for (const base of bases) {
        const p = asFile(base);
        if (p) return { url: pathToFileURL(p).href, shortCircuit: true };
      }
    }
  }
  try {
    return await next(specifier, context);
  } catch (e) {
    // A project compiled to CommonJS may import a package's file without its ending ("pkg/lib/file"), and a package built
    // for bundlers does so between its own files (it may be linked in from outside the tree): require() finds those, the
    // module resolver does not.
    if (e?.code !== "ERR_MODULE_NOT_FOUND" && e?.code !== "ERR_UNSUPPORTED_DIR_IMPORT") throw e;
    const from = context.parentURL ?? "";
    if (!ROOT || !(from.startsWith(pathToFileURL(ROOT + "/").href) || (from.startsWith("file:") && from.includes("/node_modules/")))) throw e;
    let found;
    try { found = createRequire(context.parentURL).resolve(specifier); } catch { throw e; }
    if (!found.startsWith("/")) throw e;
    return { url: pathToFileURL(found).href, shortCircuit: true };
  }
}

function isCommonJs(path, source) {
  if (path.endsWith(".cjs") || path.endsWith(".cts")) return true;
  if (path.endsWith(".mjs") || path.endsWith(".mts")) return false;
  // .js/.ts: the nearest package.json's "type"; without one, Node's own rule: ESM syntax means a module
  let dir = path.slice(0, path.lastIndexOf("/"));
  while (dir && dir !== "/") {
    const pj = `${dir}/package.json`;
    if (existsSync(pj)) {
      let type;
      try { type = JSON.parse(readFileSync(pj, "utf8")).type; } catch { type = undefined; }
      if (type === "module") return false;
      if (type === "commonjs") return true;
      break;
    }
    dir = dir.slice(0, dir.lastIndexOf("/"));
  }
  if (/^\s*(import\s|import\{|export\s|export\{)/m.test(source)) return false;
  let code = source;
  if (isTs(path)) { try { code = stripTypeScriptTypes(source, { mode: "transform" }); } catch { /* V8 says what is wrong */ } }
  try { new Script(`(function (exports, require, module) {${code}\n})`); return true; } catch (e) {
    return !/import statement|import\.meta|'export'|await is only valid/.test(String(e?.message)); // minified ESM
  }
}

function projectType(path) {
  for (let dir = dirname(path); dir !== dirname(dir); dir = dirname(dir)) {
    if (!existsSync(`${dir}/package.json`)) continue;
    try { return JSON.parse(readFileSync(`${dir}/package.json`, "utf8")).type; } catch { return undefined; }
  }
  return undefined;
}

const PLAIN = new Map(); // package file -> plainCommonJs's answer

// Whether `spec`, imported by the file `path`, is an installed CommonJS package file that `import` and require() both find.
function plainCommonJs(spec, path) {
  if (/^\.|^\/|:/.test(spec)) return false;
  try {
    const file = createRequire(path).resolve(spec);
    if (PLAIN.has(file)) return PLAIN.get(file);
    PLAIN.set(file, false);
    const top = /^.*\/node_modules\/(?:@[^/]+\/)?[^/]+(?=\/)/.exec(file)?.[0]; // none for Node's own modules
    if (!top || !/\.c?js$/.test(file)) return false;
    const meta = existsSync(`${top}/package.json`) ? JSON.parse(readFileSync(`${top}/package.json`, "utf8")) : {};
    if (/"(import|module|module-sync)":/.test(JSON.stringify(meta.exports ?? null))) return false; // a build of its own for `import`
    PLAIN.set(file, isCommonJs(file, readFileSync(file, "utf8")));
    return PLAIN.get(file);
  } catch { return false; }
}

const WHOLE = /(^|[;\n])([ \t]*import)[ \t]+\*[ \t]*as[ \t]+([A-Za-z_$][\w$]*)[ \t]+(from[ \t]*(["'])([^"'\n]+)\5)/g;

// `import * as _ from "lodash"`: Node lists only the names it can read from the package's text (for lodash none), while
// compilers and bundlers put every property of module.exports on `_`. The default import is module.exports itself, so the
// statement is rewritten to that, at the same length. Not in a project of modules ("type": "module"): Node's rule holds there.
function wholePackages(code, path) {
  if (!code.includes("*") || /\.mts$|\.mjs$/.test(path) || projectType(path) === "module") return code;
  return code.replace(WHOLE, (all, start, head, name, from, _q, spec) => {
    if (new RegExp(`(?<![\\w$])${name.replace(/\$/g, "\\$")}\\s*\\??\\.\\s*default(?![\\w$])`).test(code)) return all;
    return plainCommonJs(spec, path) ? `${start}${head} ${name} ${from}`.padEnd(all.length) : all;
  });
}

const isTs = (path) => /\.[mc]?ts$/.test(path);

export async function load(url, context, next) {
  if (url !== TARGET_URL) {
    if (!url.startsWith("file:") || url.includes("/node_modules/")) return next(url, context);
    const path = fileURLToPath(url);
    const given = url === GATE_URL ? GATE_SOURCE : null;
    if (!isTs(path) && given === null) return next(url, context);
    const raw = given ?? readFileSync(path, "utf8");
    const cjs = isCommonJs(path, raw);
    if (!isTs(path)) return { format: cjs ? "commonjs" : "module", source: cjs ? raw : wholePackages(raw, path), shortCircuit: true };
    const done = url === GATE_URL && GATE_TRANSFORMED !== null;
    const js = done ? (cjs ? GATE_TRANSFORMED : elideTypeImports(GATE_TRANSFORMED) + typeExports(raw, GATE_TRANSFORMED)) : toJs(raw, url, cjs);
    const source = cjs ? js : wholePackages(js, path);
    return { format: cjs ? "commonjs" : "module", source, shortCircuit: true };
  }
  const path = fileURLToPath(url);
  const ts = /\.[mc]?ts$/.test(path);
  const raw = SOURCE_OVERRIDE ?? readFileSync(path, "utf8");
  const cjs = isCommonJs(path, raw);
  let source = TRANSFORMED ?? raw;
  if (ts && TRANSFORMED !== null && !cjs) source = elideTypeImports(TRANSFORMED) + typeExports(raw, TRANSFORMED);
  else if (ts && TRANSFORMED === null) source = toJs(raw, url, cjs);
  if (!cjs) source = wholePackages(source, path);
  if (TARGET_NAME !== "default") source += cjs ? `\n;module.exports.__lg_target__ = ${TARGET_NAME};\n` : `\n;export { ${TARGET_NAME} as __lg_target__ };\n`;
  for (const n of EXTRA) {
    source += cjs ? `\n;module.exports.__lg_c_${n} = ${n};\n` : `\n;export { ${n} as __lg_c_${n} };\n`;
  }
  const format = cjs ? "commonjs" : "module";
  return { format, source, shortCircuit: true };
}
