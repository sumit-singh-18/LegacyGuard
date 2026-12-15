"""Path aliases of a TS/JS project: `compilerOptions.paths` and `baseUrl` from its tsconfig.json / jsconfig.json files
(comments, trailing commas and relative `extends` read). Guard side; the Node loader gets the result in its data."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

MAX_CONFIGS = 50  # (guess)
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/', re.S)
_COMMA = re.compile(r'"(?:[^"\\]|\\.)*"|,(?=\s*[}\]])')


def loads(text: str) -> dict:
    """JSON with comments and trailing commas."""
    text = _TOKEN.sub(lambda m: m.group(0) if m.group(0).startswith('"') else " ", text.lstrip("﻿"))
    out = json.loads(_COMMA.sub(lambda m: "" if m.group(0) == "," else m.group(0), text))
    return out if isinstance(out, dict) else {}


def _options(root: Path, path: Path, depth: int = 0) -> dict:
    """{"base": folder or None, "paths": {pattern: [targets]}, "paths_dir": folder} with `extends` applied."""
    out: dict = {"base": None, "paths": None, "paths_dir": None}
    if depth > 5:
        return out
    try:
        if not path.resolve().is_relative_to(root.resolve()):
            return out
        conf = loads(path.read_text())
    except (OSError, ValueError):
        return out
    ext = conf.get("extends") or []
    for e in [ext] if isinstance(ext, str) else ext:
        if isinstance(e, str) and e.startswith("."):  # a package's config is not read
            base = path.parent / e
            got = _options(root, base if base.suffix == ".json" else base.with_name(base.name + ".json"), depth + 1)
            out.update({k: v for k, v in got.items() if v is not None})
    opts = conf.get("compilerOptions")
    opts = opts if isinstance(opts, dict) else {}
    if isinstance(opts.get("baseUrl"), str):
        out["base"] = path.parent / opts["baseUrl"]
    if isinstance(opts.get("paths"), dict):
        out["paths"], out["paths_dir"] = opts["paths"], path.parent
    return out


def aliases(root: str) -> list[dict]:
    """[{"scope": folder, "pattern": "@/*", "targets": ["src/*"]}] relative to root, deepest folder first, then the
    longest prefix first (the TypeScript compiler's rule). `baseUrl` alone is the pattern "*"."""
    base = Path(root)
    try:
        res = subprocess.run(["git", "-C", root, "ls-files", "-z", "tsconfig.json", "jsconfig.json", "*/tsconfig.json",
                              "*/jsconfig.json"], capture_output=True, timeout=20)
        found = [n for n in res.stdout.decode("utf8", "replace").split("\0") if n and "node_modules/" not in n]
    except (OSError, subprocess.TimeoutExpired):
        found = []
    names = sorted({*found, *(n for n in ("tsconfig.json", "jsconfig.json") if (base / n).is_file())})
    out, seen = [], set()
    for name in sorted(names, key=lambda n: (n.endswith("jsconfig.json"), n))[:MAX_CONFIGS]:
        scope = os.path.dirname(name)
        if scope in seen:
            continue  # tsconfig.json wins over jsconfig.json in one folder
        seen.add(scope)
        got = _options(base, base / name)

        def rel(folder: Path, target: str) -> str | None:
            r = os.path.relpath(os.path.normpath(folder / target), base)
            return None if r.startswith("..") else r
        rows = {p: [x for x in (rel(got["base"] or got["paths_dir"], t) for t in ts if isinstance(t, str)) if x]
                for p, ts in (got["paths"] or {}).items() if isinstance(ts, list) and p.count("*") <= 1}
        if got["base"] is not None:
            b = rel(got["base"], "*")
            if b:
                rows["*"] = rows.get("*", []) + [b]
        out += [{"scope": scope, "pattern": p, "targets": ts} for p, ts in rows.items() if ts]
    return sorted(out, key=lambda a: (-len(a["scope"]), "*" in a["pattern"], -len(a["pattern"].split("*")[0])))


def candidates(table: list[dict], rel: str, spec: str) -> list[str]:
    """The paths (relative to the root) an import of `spec` in file `rel` may name through the aliases."""
    scope = None
    out: list[str] = []
    for a in table:
        if a["scope"] and not rel.startswith(a["scope"] + "/"):
            continue
        if scope is None:
            scope = a["scope"]
        if a["scope"] != scope:
            break  # only the nearest config applies
        pre, star, post = a["pattern"].partition("*")
        if star:
            if not (spec.startswith(pre) and spec.endswith(post) and len(spec) >= len(pre) + len(post)):
                continue
            mid = spec[len(pre):len(spec) - len(post)]
        elif spec == pre:
            mid = ""
        else:
            continue
        out += [t.replace("*", mid) for t in a["targets"]]
    return out
