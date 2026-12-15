// M5: module hooks for the Node runner (registered by runner.mjs through module.register). Node built-ins only.
// - "@tree/<path>" resolves to <tree root>/<path> (the tree, OLD or NEW, this process runs), so one harness file serves
//   both trees. Extensions are tried in order when the path has none.
// - The target file gets one line appended that hands its function or class to the runner, exported or not:
//   ESM `export { NAME as __lg_target__ };`, CommonJS `module.exports.__lg_target__ = NAME;`. Appending at the end
//   keeps every byte offset (and so the coverage) in place.
// - TypeScript (D2 a): the target file is stripped in place by Node (types become spaces, so every byte offset and so
//   the coverage stays exact); a target strip mode refuses (enum, namespace, parameter properties) arrives already
//   transformed by the runner, which maps coverage back through the source map. Other TS files (harnesses, project modules) are transformed with Node's own
//   stripTypeScriptTypes(mode "transform"); their line numbers are not used.

import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, resolve as resolvePath } from "node:path";
import { stripTypeScriptTypes } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

let ROOT = null;
let TARGET_URL = null;
let TARGET_NAME = null;
let SOURCE_OVERRIDE = null; // a planted-bug copy of the target file's text (mutants run in OLD only)
let EXTRA = []; // class names of the target file used as arguments ({"t": "new"} tags), exported as __lg_c_<name>
let ALIASES = []; // tsconfig paths and baseUrl, read by runner/ts_config.py (same matching rule as its candidates())
let GATE_URL = null; // a caller's run: the edited function's file, loaded so its line offsets match the runner's
let GATE_TRANSFORMED = null;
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
  return next(specifier, context);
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
  return !/^\s*(import\s|import\{|export\s|export\{)/m.test(source);
}

const isTs = (path) => /\.[mc]?ts$/.test(path);

export async function load(url, context, next) {
  if (url !== TARGET_URL) {
    if (!url.startsWith("file:") || url.includes("/node_modules/")) return next(url, context);
    const path = fileURLToPath(url);
    if (!isTs(path)) return next(url, context);
    const raw = readFileSync(path, "utf8");
    if (url === GATE_URL) {
      const cjsGate = isCommonJs(path, raw);
      if (GATE_TRANSFORMED !== null) return { format: cjsGate ? "commonjs" : "module", source: GATE_TRANSFORMED, shortCircuit: true };
      return { format: cjsGate ? "commonjs-typescript" : "module-typescript", source: raw, shortCircuit: true };
    }
    const code = stripTypeScriptTypes(raw, { mode: "transform", sourceUrl: url });
    return { format: isCommonJs(path, raw) ? "commonjs" : "module", source: code, shortCircuit: true };
  }
  const path = fileURLToPath(url);
  const ts = /\.[mc]?ts$/.test(path);
  const raw = SOURCE_OVERRIDE ?? readFileSync(path, "utf8");
  const cjs = isCommonJs(path, raw);
  let source = TRANSFORMED ?? raw;
  if (TARGET_NAME !== "default") source += cjs ? `\n;module.exports.__lg_target__ = ${TARGET_NAME};\n` : `\n;export { ${TARGET_NAME} as __lg_target__ };\n`;
  for (const n of EXTRA) {
    source += cjs ? `\n;module.exports.__lg_c_${n} = ${n};\n` : `\n;export { ${n} as __lg_c_${n} };\n`;
  }
  const asTs = ts && TRANSFORMED === null;
  const format = cjs ? (asTs ? "commonjs-typescript" : "commonjs") : (asTs ? "module-typescript" : "module");
  return { format, source, shortCircuit: true };
}
