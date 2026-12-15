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

import { existsSync, readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

let ROOT = null;
let TARGET_URL = null;
let TARGET_NAME = null;
let SOURCE_OVERRIDE = null; // a planted-bug copy of the target file's text (mutants run in OLD only)
let TRANSFORMED = null; // the target already transformed to JS by the runner (TS that strip mode refuses)
const EXTS = ["", ".ts", ".mts", ".js", ".mjs", ".cts", ".cjs", "/index.ts", "/index.js"];

export async function initialize(data) {
  ROOT = data.root;
  TARGET_URL = data.targetUrl;
  TARGET_NAME = data.targetName;
  SOURCE_OVERRIDE = data.sourceOverride ?? null;
  TRANSFORMED = data.transformed ?? null;
}

export async function resolve(specifier, context, next) {
  if (specifier.startsWith("@tree/") && ROOT) {
    const rel = specifier.slice("@tree/".length);
    for (const ext of EXTS) {
      const p = `${ROOT}/${rel}${ext}`;
      if (existsSync(p) && !p.endsWith("/")) return { url: pathToFileURL(p).href, shortCircuit: true };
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
    const code = stripTypeScriptTypes(raw, { mode: "transform", sourceUrl: url });
    return { format: isCommonJs(path, raw) ? "commonjs" : "module", source: code, shortCircuit: true };
  }
  const path = fileURLToPath(url);
  const ts = /\.[mc]?ts$/.test(path);
  const raw = SOURCE_OVERRIDE ?? readFileSync(path, "utf8");
  const cjs = isCommonJs(path, raw);
  let source = TRANSFORMED ?? raw;
  if (TARGET_NAME !== "default") source += cjs ? `\n;module.exports.__lg_target__ = ${TARGET_NAME};\n` : `\n;export { ${TARGET_NAME} as __lg_target__ };\n`;
  const asTs = ts && TRANSFORMED === null;
  const format = cjs ? (asTs ? "commonjs-typescript" : "commonjs") : (asTs ? "module-typescript" : "module");
  return { format, source, shortCircuit: true };
}
