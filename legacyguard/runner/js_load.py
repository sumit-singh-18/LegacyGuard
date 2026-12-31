"""Why TypeScript/JavaScript code could not be loaded, or a file it wants was not there: the change's fault, or this check's?

Node loads the project's files itself, without its bundler, its browser, or a package or generated file that is not here. A failure
that comes from that says nothing about the change: the function is untested, with the reason. What stays a fault of the change:
a syntax error, a module of the project that was deleted or misspelt, a package that no package.json names.

A file that loaded before the change is evidence: had it needed what Node lacks, it would not have loaded. So whatever the error looks
like, it is the change's fault when the old version had what the new one misses (_removed, runner/js_source.py): the name was imported
or defined, the same statement ran, the same module was found. Only what the old version did not do yet can be this check's lack.

Judged by the error codes of Node, never by an error's text alone: a project's own Error("Cannot find module 'x'") has no such code.
An undefined name and a member of what Node has only in part have no code; there the error's type and the source decide:
- a name of the browser, one that the file itself declares with `declare`, and, in a script (a file without import, export or
  require), any name: another script of the page may define it. In a module an unknown name is a fault of the change.
Limits, all left as faults of the change: a global that only a .d.ts file or `declare global` names, `globalThis.window.x`, and an error
that the project's own code throws while it loads (a missing setting, say). And forms that Node cannot load where the old version did,
while a bundler or a compiler may: the project's own stand-in for a class of the browser dropped for the browser's, `with { type: "json" }`
removed, the exports of a CommonJS file written in a form that Node does not read, a package moved from ES modules to CommonJS together
with its lines for __dirname or require, an ending that only a bundler adds (./T for T.ios.ts, an alias @/App for App.vue), and a
tsconfig path to the folder of an installed package.
Limits, left as untested: a misspelt global in a script of a page, a misspelt export of an installed CommonJS package, and a name that a
package defined for all (a shim of the browser) when the change drops that package and also edits the statement that needs the name.
Used by the hooks, the Stop audit and CI alike (node_diff.run_targets)."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from runner import js_source

NOT_FOUND = ("ERR_MODULE_NOT_FOUND", "MODULE_NOT_FOUND")
BUNDLED = {"ERR_UNKNOWN_FILE_EXTENSION": "a file of a kind that only a bundler loads", "ERR_UNSUPPORTED_ESM_URL_SCHEME": "a module that only a bundler provides",
           "ERR_UNSUPPORTED_NODE_MODULES_TYPE_STRIPPING": "a package of TypeScript files, which Node does not compile",
           "ERR_IMPORT_ATTRIBUTE_MISSING": "JSON in the way that a bundler or the TypeScript compiler allows"}
ENDINGS = (".ts", ".mts", ".cts", ".js", ".mjs", ".cjs", ".json", ".node", ".wasm")
JSX = (".tsx", ".jsx")
LEFT_OUT = ".legacyguard/left_out.json"  # in the old version's tree: ignored files that were too large to copy (guardlib/node_base.py)
WITHHELD = ".legacyguard/withheld"       # there too: stands for a package that may have been built from the changed code
_NAME = re.compile(r"Cannot find (?:package|module) '([^']+)'")
_FROM = re.compile(r" imported from (\S.*)$", re.M)
_IN_TREE = re.compile(rf"^(?:file://)?<project>/(?:\.legacyguard/baseline/)?(?:{re.escape(WITHHELD)}/)?")
_NPM = re.compile(r"^(?:@[a-z0-9-][\w.-]*/)?[a-z0-9-][\w.-]*$")
_UNDEFINED = re.compile(r"^([\w$]+) is not defined")
BROWSER = re.compile(r"""^(?:window|document|location|history|screen|self|top|parent|frames|opener|localStorage|sessionStorage|indexedDB|alert|confirm|prompt
    |customElements|matchMedia|getComputedStyle|getSelection|(?:request|cancel)(?:AnimationFrame|IdleCallback)|(?:add|remove)EventListener|importScripts
    |inner(?:Width|Height)|devicePixelRatio|scroll(?:To|By|X|Y)|visualViewport|caches|chrome|browser|jQuery|\$
    |XMLHttpRequest|DOMParser|XMLSerializer|FileReader|Image|Audio|Option|Worker|SharedWorker|Notification|trustedTypes
    |\w*Element|\w*Observer|(?:UI|Mouse|Keyboard|Pointer|Touch|Drag|Focus|Input|Wheel|Clipboard|Hash\w*|Pop\w*)Event
    |Node|NodeList|NodeFilter|Document|DocumentFragment|ShadowRoot|Range|Selection|Window|Text|CSS\w*|SVG\w*|DOM(?:Rect|Point|Matrix)\w*|\w*(?:Audio|Rendering)Context)$""", re.X)
MODULES = (".mjs", ".mts")  # never CommonJS, and no script of a page that shares its names
COMMONJS = ("require", "module", "exports", "__dirname", "__filename")
_SCHEME = re.compile(r"Received protocol '([\w.+-]+:)'")
_JSON_OF = re.compile(r'Module "([^"]+)" needs an import attribute')
_NAMED_EXPORT = re.compile(r"Named export '([^']+)' not found\. The requested module '([^']+)' is a CommonJS module")
_UNCOMPILED = "the edited file could not be loaded without compiling it"  # node_diff.compare
_META_USE = r"\bimport\.meta\.(?:env|hot|webpack\w*)\s*(?:\??\.\s*{0}\b|\[)|\{{[^}}]*\b{0}\b[^}}]*\}}\s*=\s*import\.meta\b"
_IN_PART = r"\b(localStorage|sessionStorage|navigator)(?:\??\.\w+)*\??\.{}\b"  # Node has these, without all of their members
_MEMBER = re.compile(r"\(reading '(\w+)'\)$|\.(\w+) is not a function$")
_MODULE = re.compile(r"^\s*(?:import|export)\b|\brequire\s*\(|\bmodule\.exports\b|\bexports\.\w", re.M)
_PACKAGE_JSON = re.compile(r" in (\S.*?package\.json)\b")
_SUBPATH = re.compile(r"^Package subpath '([^']+)'")
_BUNDLER_META = re.compile(r"\bimport\.meta\.(env|glob\w*|hot|webpack\w*)\b")


def settle(results: list, runs: dict, old_root: str, new_root: str) -> None:
    """Untested, with the reason, for each result that only comes from what this check lacks. runs: {position: (inputs, NodeResult, ...)}."""
    for i, r in enumerate(results):
        try:
            _settle(r, (runs.get(i) or (None, None))[1], old_root, new_root)
        except Exception:  # noqa: BLE001 - the result stands as it is
            continue


def _settle(r, res, old_root: str, new_root: str) -> None:
    from runner import diff, node_diff
    outcomes = getattr(res, "outcomes", None) or {}
    trees = (old_root, new_root)
    why = ""
    if r.status == diff.BROKEN:
        why = explain(_load(outcomes.get("new")), r.file, trees, False, _Before(r.file, trees))
    elif r.status == diff.UNTESTED and r.reason.startswith(_UNCOMPILED):
        error = _load(outcomes.get("new"))
        if error and _missing_export(error.get("message") or "", _Before(r.file, trees)):
            r.status, r.reason = diff.BROKEN, f"the edited file no longer loads: {error.get('name')}: {error['message'].splitlines()[0][:292]}"
    elif r.status == diff.UNTESTED and r.reason.startswith(node_diff.NONE_RAN):
        why = explain(_load(outcomes.get("old_a")), r.file, trees, True) or explain(_load(outcomes.get("new")), r.file, trees, False)
    elif r.status == diff.DIFFERENT:
        kept = []
        for d in r.differences:
            absent = explain(_raised(d.get("before_raw")), r.file, trees, True) or explain(_raised(d.get("after_raw")), r.file, trees, False)
            why = why or absent
            if not absent:
                kept.append(d)
        if kept:
            why = ""
        if why or kept:
            r.differences = kept
    if why:
        r.status, r.reason, r.strength, r.verdict = diff.UNTESTED, why, "", ""


def _load(outcomes) -> dict:
    """What the runner says about a failed import, when every input failed for it."""
    if not outcomes or any(o.get("k") != "setup_failed" or not o.get("load") for o in outcomes):
        return {}
    return outcomes[0]["load"]


def _raised(raw) -> dict:
    """The error of a call in the same form, when it has a code of its own."""
    then = raw.get("then") if isinstance(raw, dict) else None
    raw = then if isinstance(then, dict) and then.get("k") == "raise" else raw
    if not isinstance(raw, dict) or raw.get("k") != "raise" or not isinstance(raw.get("own"), dict) or not isinstance(raw["own"].get("v"), list):
        return {}
    own = {k.get("v"): v for k, v in (e for e in raw["own"]["v"] if isinstance(e, list) and len(e) == 2) if isinstance(k, dict) and isinstance(v, dict)}

    def text(key):
        v = own.get(key, {}).get("v")
        return v if isinstance(v, str) else ""
    stack = own.get("requireStack", {}).get("v")
    return {"code": text("code"), "url": text("url"), "path": text("path"), "message": str(raw.get("v")),
            "from": stack[0].get("v") if isinstance(stack, list) and stack and isinstance(stack[0], dict) else ""}


# ---------------------------------------------------------------- what the version before the change had

class _Before:
    """The version before the change, which loaded in this very run, beside the new one. Read when first asked for."""

    def __init__(self, file: str, trees: tuple[str, str]):
        self.file, self.trees, self._old = file, trees, None

    @property
    def old(self) -> dict[str, js_source.Source]:
        """The files that were loaded."""
        if self._old is None:
            self._old = js_source.loaded(self.trees[0], self.file)
        return self._old

    def new(self, rel: str) -> js_source.Source:
        return js_source.Source(self.trees[1], rel)

    def had_name(self, name: str, at: str) -> bool:
        """The old version of the failing file imported or defined the name, or a file of the project defined it for all. In a file
        that is new, code may have come from an old one: one that had the name and has it no longer."""
        now = js_source.Source(self.trees[0], at)
        if name in now.names | now.globals | self.new(at).type_only or any(name in s.globals for s in self.old.values()):
            return True
        return not now.there and any(name in s.names and name not in self.new(f).names for f, s in self.old.items())

    def ran(self, at: str, place: str) -> bool:
        """The very statement that fails now ran in the old version."""
        m = re.search(r":(\d+):(\d+)$", place)
        statement = self.new(at).always_runs(int(m.group(1)), int(m.group(2))) if m else ""
        return bool(statement) and at in self.old and statement in self.old[at].statements()

    def imported(self, module: str, importer: str = "") -> bool:
        """The old version loaded this module, or a file of this package, under the same name."""
        where = [self.old[importer]] if importer in self.old else self.old.values()
        return any(spec == module or spec.startswith(module + "/") for s in where for spec, _ in s.imports)


def _removed(error: dict, code: str, message: str, file: str, at: str, before: _Before) -> bool:
    """The new version misses what the old one had."""
    if code == "ERR_UNSUPPORTED_ESM_URL_SCHEME" and (m := _SCHEME.search(message)):
        from guardlib.node_base import BUILTIN
        names = [spec[len(m.group(1)):] for f in {file, *before.old} for spec, _ in before.new(f).imports if spec.startswith(m.group(1))]
        return any(n in BUILTIN or before.imported("node:" + n) for n in names)
    if code == "ERR_IMPORT_ATTRIBUTE_MISSING" and (m := _JSON_OF.search(message)):
        module = _IN_TREE.sub("", m.group(1))

        def importing(root, s):
            return [bool(re.search(r"\b(?:with|assert)\s*\{", js_source.text(node))) for spec, node in s.imports if js_source.target(root, s.rel, spec) == module]
        return any(True in importing(before.trees[0], s) and False in importing(before.trees[1], before.new(f)) for f, s in before.old.items())
    if "name" not in error or code:
        return False
    undefined = _UNDEFINED.match(message) if error["name"] == "ReferenceError" else None
    member = _part(error, before.trees[1]) if error["name"] == "TypeError" else ""
    name = undefined.group(1) if undefined else member
    if undefined and _elsewhere(name, at, before.trees[1]):
        return False
    return bool(name) and before.had_name(name, at) or before.ran(at, error.get("at") or "")


def _elsewhere(name: str, at: str, root: str) -> bool:
    """The new file itself says that the name is defined elsewhere, or it is a script of a page and another script defines the name."""
    text = _read(root, at)
    if re.search(rf"\bdeclare\s+(?:const|let|var|function|class|namespace|enum)\s+{re.escape(name)}(?![\w$])", text):
        return True
    if not text or _MODULE.search(text) or not at.endswith(".js"):
        return False
    files = [f for f in _git(root, "grep", "-lwF", "--untracked", "-z", "-e", name, "--", "*.js").split("\0") if f and f != at]
    return any(not _MODULE.search(s.text) and name in s.names | s.globals for s in (js_source.Source(root, f) for f in files[:50]))


def _missing_export(message: str, before: _Before) -> bool:
    """A named import from a CommonJS file of the project that has no such export: compiled, the name is undefined as well."""
    m = _NAMED_EXPORT.search(message)
    for f in {before.file, *before.old} if m else ():
        for spec, node in before.new(f).imports:
            module = js_source.target(before.trees[1], f, spec) if spec == m.group(2) else None
            if not module or "node_modules" in module.split("/"):
                continue
            if f in before.old and js_source.text(node) in before.old[f].statements():
                return True
            body = before.new(module).text
            if not re.search(rf"(?<![\w$]){re.escape(m.group(1))}(?![\w$])", body) and not re.search(r"\brequire\s*\(|\.\.\.", body):
                return True
    return False


def _part(error: dict, root: str) -> str:
    """The object of the browser that Node has only in part and that this TypeError is about, or ""."""
    member = _MEMBER.search(error.get("message") or "")
    m = re.search(_IN_PART.format(member.group(1) or member.group(2)), _line(root, error.get("at") or "")) if member else None
    return m.group(1) if m else ""


# ---------------------------------------------------------------- the reason

def explain(error: dict, file: str, trees: tuple[str, str], old: bool, before: _Before | None = None) -> str:
    """Why this error says nothing about the change, or "". file: the one that was run; old: the version before the change failed.
    before: when the new version does not load and the old one did."""
    code, message = error.get("code") or "", error.get("message") or ""
    at = _IN_TREE.sub("", re.sub(r"(:\d+)*$", "", error.get("at") or "")) or file
    if before and _removed(error, code, message, file, at, before):
        return ""
    who = "the code before the change" if old else "the code"
    if code in BUNDLED:
        return f"Node could not load it: {who} imports {BUNDLED[code]} ({message.splitlines()[0][:160]})"
    if code == "ERR_PACKAGE_PATH_NOT_EXPORTED" and (m := _PACKAGE_JSON.search(message)):
        where, sub = _IN_TREE.sub("", os.path.dirname(m.group(1))), _SUBPATH.match(message)
        return _not_offered(where, sub.group(1) if sub else ".", trees, old, who, before)
    if code in NOT_FOUND:
        name = _NAME.search(message)
        importer = error.get("from") or (m.group(1) if (m := _FROM.search(message)) else "")
        importer = _IN_TREE.sub("", importer) if importer else file
        if error.get("url") or name and name.group(1).startswith((".", "/", "<project>")):
            path = error.get("url") or name.group(1)
            path = os.path.join(os.path.dirname(importer), path) if path.startswith(".") else _IN_TREE.sub("", path)
            return _no_file(path, trees, old, who, before)
        return _no_package(name.group(1), importer, trees, old, who, before) if name else ""
    if code == "ENOENT" and old and error.get("path"):
        return _not_copied(_IN_TREE.sub("", error["path"]), trees, who)
    if "name" not in error:  # an error of a call, not of loading
        return ""
    undefined = _UNDEFINED.match(message) if error["name"] == "ReferenceError" else None
    if undefined and BROWSER.match(undefined.group(1)):
        return f"Node could not load it: {who} uses the browser's `{undefined.group(1)}` while {at} loads"
    if undefined and undefined.group(1) in COMMONJS and not at.endswith(MODULES) and _module_type(trees[not old], at) != "module":
        return f"Node could not load it: {who} uses `{undefined.group(1)}` in {at}, which works only once compiled to CommonJS"
    if undefined:
        name, text = undefined.group(1), _read(trees[not old], at)
        if re.search(rf"\bdeclare\s+(?:const|let|var|function|class|namespace|enum)\s+{re.escape(name)}(?![\w$])", text):
            return f"Node could not load it: {who} uses `{name}`, which the file declares and only a bundler or another script defines"
        if text and not _MODULE.search(text) and not at.endswith((*MODULES, ".cjs", ".cts")):
            return f"Node could not load it: {at} uses `{name}` while it loads, which another script of the page may define"
    if error["name"] == "TypeError" and (part := _part(error, trees[not old])):
        return f"Node could not load it: {who} uses a part of the browser's `{part}` that Node lacks, while {at} loads"
    if error["name"] == "TypeError" and (m := _BUNDLER_META.search(line := _line(trees[not old], error.get("at") or ""))) and _about_meta(message, line):
        return f"Node could not load it: {who} uses import.meta.{m.group(1)}, which only a bundler provides"
    if error["name"] == "SyntaxError" and "." in os.path.basename(at) and not at.endswith((*ENDINGS, *JSX)):
        return f"Node could not load it: {who} imports {BUNDLED['ERR_UNKNOWN_FILE_EXTENSION']} ({at})"
    return ""


def _about_meta(message: str, line: str) -> bool:
    """The error is about import.meta itself, not about something else on its line."""
    if "import.meta" in message:
        return True
    if (m := re.search(r"\.(glob\w*) is not a function$", message)):  # "(intermediate value).glob"
        return f"import.meta.{m.group(1)}" in line
    m = re.search(r"\(reading '([^']+)'\)|property '([^']+)' of", message)
    return bool(m) and bool(re.search(_META_USE.format(re.escape(m.group(1) or m.group(2))), line))


def _read(root: str, rel: str) -> str:
    try:
        return (Path(root) / rel).read_text()
    except (OSError, ValueError):
        return ""


def _line(root: str, at: str) -> str:
    m = re.match(r"(.*?):(\d+)(?::\d+)?$", at)
    lines = _read(root, _IN_TREE.sub("", m.group(1))).split("\n") if m else []
    return lines[int(m.group(2)) - 1] if m and int(m.group(2)) <= len(lines) else ""


def _module_type(root: str, rel: str) -> str:
    for folder in _above(rel):
        meta = _package(root, folder)
        if meta is not None:
            return str(meta.get("type") or "")
    return ""


def _above(rel: str) -> list[str]:
    """The folders from the file's own up to the top, "" last."""
    out = [os.path.dirname(rel)]
    while out[-1]:
        out.append(os.path.dirname(out[-1]))
    return out


def _package(root: str, folder: str) -> dict | None:
    try:
        meta = json.loads((Path(root) / folder / "package.json").read_text())
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError):
        return None


def needs(meta: dict | None) -> set[str]:
    return {name for k in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
            if isinstance((meta or {}).get(k), dict) for name in meta[k]}


# ---------------------------------------------------------------- packages

def _no_package(name: str, importer: str, trees: tuple[str, str], old: bool, who: str, before: _Before | None = None) -> str:
    top = "/".join(name.split("/")[: 2 if name.startswith("@") else 1])
    above = _above(importer)
    if any((Path(trees[1]) / f / "node_modules" / top).exists() for f in above):
        return ""
    named = [any(top in needs(_package(root, f)) for f in above) for root in trees]
    if not old:
        there = _behind_alias(name, importer, trees)
        if there:
            return next((why for path in there if (why := _no_file(path, trees, old, who))), "")
        if before and not named[1] and before.imported(name, importer) and top not in _own_packages(trees[1]):
            return ""  # it was found under this name, and nothing says that it is to be installed
    if not any(named):
        if not _NPM.match(name) or any((Path(trees[1]) / f / top).is_dir() for f in ("", "src")):
            return f"Node could not load it: {who} imports {name}, which is no package but a short name that the project's bundler resolves"
        if not old and any((Path(trees[1]) / f / "node_modules").is_dir() for f in above):
            return ""  # the others are installed, and no package.json names this one
    if old and named[0] and not named[1]:
        return f"the code before the change needs the package {top}, which the change removed from package.json and which is not installed"
    return f"the package {top} is not installed; install the project's packages (npm ci)"


def _behind_alias(name: str, importer: str, trees: tuple[str, str]) -> list[str]:
    """The files that the importer's names starting with `name` stand for by the project's own tsconfig.json: paths, which this check
    follows as the compiler does, so one that is not found is misspelt. baseUrl counts when it holds the folder that is named."""
    from runner import ts_config
    table = ts_config.aliases(trees[1])
    out = []
    for spec in dict.fromkeys(s for s, _ in js_source.Source(trees[1], importer).imports if s == name or s.startswith(name + "/")) if table else ():
        out += ts_config.candidates([a for a in table if a["pattern"] != "*"], importer, spec)
        if "/" in spec:
            out += [c for c in ts_config.candidates([a for a in table if a["pattern"] == "*"], importer, spec) if (Path(trees[1]) / os.path.dirname(c)).is_dir()]
    out = [c for c in out if "node_modules" not in c.split("/")]
    return out if not any((Path(trees[1]) / c).is_file() for c in out) else []


def _own_packages(root: str) -> set[str]:
    """The names of the packages that the repository itself holds."""
    from guardlib import node_base
    return {str((_package(root, f) or {}).get("name")) for f in node_base._package_folders(root)}


def _is_own(folder: str, root: str) -> bool:
    """A package of the repository, also when node_modules holds a link to it."""
    real = os.path.relpath(os.path.realpath(os.path.join(root, folder)), os.path.realpath(root))
    return not real.startswith("..") and "node_modules" not in real.split("/")


def _meta(folder: str, trees: tuple[str, str], old: bool) -> dict:
    """The package.json of the version that failed; the old one has no installed packages of its own, and takes the project's."""
    return next((m for root in ((trees[0], trees[1]) if old else (trees[1],)) if (m := _package(root, folder)) is not None), {})


def _not_offered(folder: str, sub: str, trees: tuple[str, str], old: bool, who: str, before: _Before | None = None) -> str:
    """The package names this path in "exports", but under none of Node's conditions ("browser" alone, say). "": it does not name it, or
    it is a package of the repository from which the old version got it."""
    meta = _meta(folder, trees, old)
    offers = meta.get("exports")
    if before and _is_own(folder, trees[not old]) and before.imported(f"{meta.get('name')}{sub[1:]}"):
        return ""
    if isinstance(offers, dict) and any(k.startswith(".") for k in offers):
        named = offers.get(sub) or next((v for k, v in offers.items() if v and k.count("*") == 1 and len(sub) >= len(k) - 1
                                         and sub.startswith(k.split("*")[0]) and sub.endswith(k.split("*")[1])), None)
    else:
        named = offers if sub == "." else None
    name = folder.rsplit("node_modules/", 1)[-1]
    return f"Node could not load it: {who} imports {name}, and {name} offers `{sub}` only to a bundler or a browser" if named else ""


# ---------------------------------------------------------------- files

def _no_file(path: str, trees: tuple[str, str], old: bool, who: str, before: _Before | None = None) -> str:
    tree = os.path.realpath(trees[not old])
    path, _, query = path.partition("?")
    entry = re.fullmatch(r"(?:.*/)?(node_modules/(?:@[^/]+/)?[^/]+)/(?:index\.\w+|package\.json)", path)
    if entry:
        folder = path[: entry.end(1)]
        meta = _meta(folder, trees, old)
        if before and _is_own(folder, tree) and before.imported(entry.group(1).split("/", 1)[1]):
            return ""  # a package of the repository, which the old version loaded
        field = next((k for k in ("module", "browser") if isinstance(meta.get(k), str)), None)
        if field and not meta.get("main") and not meta.get("exports"):
            return f"Node could not load it: {who} imports a package for bundlers: {entry.group(1)} names its code only in the field `{field}`"
    path = os.path.relpath(os.path.realpath(os.path.join(tree, path)), tree)  # a workspace's link followed
    withheld = path.startswith(WITHHELD + "/")
    path = path[len(WITHHELD) + 1:] if withheld else path
    if path.startswith("..") or "node_modules" in path.split("/"):
        return ""
    if os.path.basename(path) == "package.json" and isinstance(main := (_package(tree, os.path.dirname(path)) or {}).get("main"), str):
        path = os.path.normpath(os.path.join(os.path.dirname(path), main))
    stem = re.sub(r"\.(js|jsx)$", "", path)
    jsx = next((p for p in (*(stem + e for e in JSX), *(f"{path}/index{e}" for e in JSX)) if (Path(tree) / p).is_file()), None)
    if jsx:
        return f"{who} imports {jsx}: JSX files are not run yet"
    names = [path, *(path + e for e in ENDINGS), *(f"{path}/index{e}" for e in ENDINGS), *(stem + e for e in ENDINGS if stem != path)]
    asked = next((n for n in names if (Path(tree) / n).is_file()), None) if query else None
    if asked:
        return f"Node could not load it: {who} imports {asked}?{query}, a form that only a bundler knows"
    there = next((n for n in (names if old else ()) if (Path(trees[1]) / n).is_file()), None)
    if there and (why := _not_copied(there, trees, who)):
        return why
    if withheld and old:
        folder = next((f for f in _above(path) if (Path(tree) / WITHHELD / f / "package.json").is_file()), os.path.dirname(path))
        return f"{who} needs the package in {folder}, which is not in the version before the change"
    if there:
        return ""
    if any(_held(trees[0], n) for n in names) or not any(_generated(trees[1], n) for n in names):
        return ""
    return f"{path} is not there and git ignores it: build or generate the project's files first"


def _not_copied(path: str, trees: tuple[str, str], who: str) -> str:
    """The reason for a file that only the project has now, not the version before the change; "" when git holds it."""
    if path.startswith(("..", "/")) or (Path(trees[0]) / path).exists() or not (Path(trees[1]) / path).exists() or not _ignore_rule(trees[1], path):
        return ""
    try:
        left = json.loads((Path(trees[0]) / LEFT_OUT).read_text())
    except (OSError, ValueError):
        left = []
    large = any(path == x or x.endswith("/") and path.startswith(x) for x in left)
    return f"{who} needs {path}, which git ignores; " + ("it was too large, or one of too many files, to copy" if large else
                                                        "the file that is there now may have been built from the changed code, so it was not used")


def _git(root: str, *args: str) -> str:
    try:
        return os.fsdecode(subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=20).stdout)
    except (OSError, subprocess.SubprocessError):
        return ""


def _held(root: str, name: str) -> bool:
    """Git held this file before the change, so its absence is no missing build."""
    return bool(_git(root, "ls-files", "--", f":(literal){name}"))


def _ignore_rule(root: str, name: str) -> str:
    rule = _git(root, "check-ignore", "-v", "--", name).split("\t")[0].split(":", 2)[-1]
    return "" if rule.startswith("!") else rule


def _generated(root: str, name: str) -> bool:
    """Git ignores the file by its name or folder. A rule for a whole kind of files ("*.js") would cover any misspelt name."""
    last = _ignore_rule(root, name).rstrip("/").rsplit("/", 1)[-1]
    return bool(last) and not re.fullmatch(r"\*(\.d)?\.[\w{},\[\]?]+", last)
