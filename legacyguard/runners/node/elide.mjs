// TypeScript drops an import whose name is only used as a type, even without the `type` keyword; Node's stripping keeps
// it, and the module then fails to link ("does not provide an export named ..."). This does what the compiler does, on
// code whose types are already gone: a name that appears nowhere else is blanked. Lengths never change, so offsets and
// source maps hold. Type names a module exports through `export { T }` get an undefined value to link against.
import { stripTypeScriptTypes } from "node:module";

const ID = "[A-Za-z_$][\\w$]*";
const IMPORT = new RegExp(`(^|[;\\n])([ \\t]*)import\\s+(?!["'(*])([^;"'()]*?)\\s+from\\s*(["'])[^"'\\n]+\\4[ \\t]*;?`, "g");
const blank = (s) => s.replace(/[^\n\r]/g, " ");

// Comments out, strings kept; "\//" is the end of a regular expression, not a comment.
const withoutComments = (s) => s.replace(/"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|(?<!\\)\/\/[^\n]*|(?<!\\)\/\*[\s\S]*?\*\//g,
  (m) => (m[0] === "/" ? blank(m) : m));
const uses = (code, name) => new RegExp(`(?<![\\w$])${name.replace(/\$/g, "\\$")}(?![\\w$])`).test(code);

export function elideTypeImports(code) {
  const imports = [...code.matchAll(IMPORT)];
  if (!imports.length) return code;
  let rest = code;
  for (const m of imports) rest = rest.slice(0, m.index) + blank(m[0]) + rest.slice(m.index + m[0].length);
  rest = withoutComments(rest);
  let out = code;
  for (const m of imports) {
    const clause = m[3];
    let kept = 0;
    let next = clause.replace(/\{[^}]*\}/, (block) => "{" + block.slice(1, -1).replace(/[^,]+,?/g, (part) => {
      const name = new RegExp(`(${ID})\\s*,?\\s*$`).exec(part)?.[1];
      if (!name) return part;
      if (uses(rest, name)) { kept++; return part; }
      return blank(part);
    }) + "}");
    const ns = new RegExp(`\\*\\s*as\\s+(${ID})`).exec(next);
    if (ns && uses(rest, ns[1])) kept++;
    const def = new RegExp(`^(${ID})\\s*,?`).exec(next);
    if (def && uses(rest, def[1])) kept++;
    else if (def && kept) next = blank(def[0]) + next.slice(def[0].length);
    const whole = kept || !/[\w$]/.test(clause) ? m[0].replace(clause, () => next) : m[1] + blank(m[0].slice(m[1].length));
    out = out.slice(0, m.index) + whole + out.slice(m.index + m[0].length);
  }
  return out;
}

// Interfaces and type aliases of `raw` that `code` (the same file without types) still exports by name.
export function typeExports(raw, code) {
  const names = new Set([...raw.matchAll(new RegExp(`^\\s*(?:export\\s+)?(?:declare\\s+)?(?:interface|type)\\s+(${ID})`, "gm"))].map((m) => m[1]));
  let extra = "";
  for (const n of names) {
    const declared = new RegExp(`(?:const|let|var|function\\*?|class|enum)\\s+${n.replace(/\$/g, "\\$")}(?![\\w$])`).test(code);
    if (declared) continue;
    const listed = [...code.matchAll(/export\s*\{([^}]*)\}(?!\s*from)/g)].some((m) => uses(m[1], n));
    extra += listed ? `\n;var ${n};` : `\n;var ${n};export { ${n} };`;
  }
  return extra;
}

// A TS module's text as JavaScript: types stripped in place when Node can, else transformed (line numbers then move).
export function toJs(raw, url, cjs) {
  let code;
  try { code = stripTypeScriptTypes(raw, { mode: "strip" }); } catch { code = stripTypeScriptTypes(raw, { mode: "transform", sourceUrl: url }); }
  return cjs ? code : elideTypeImports(code) + typeExports(raw, code);
}
