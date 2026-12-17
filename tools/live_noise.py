"""False-alarm stress test for live replay: edit functions of real projects without changing what they do, run the guard.

Every difference reported is a false alarm by construction. Functions are drawn with a fixed seed from those the project's
tests mention. The edit puts the value of each `return` in a local name first, or adds a `pass` when there is none.

    .venv-dev/bin/python tools/live_noise.py tools/validation/mined-live.yaml --workdir ~/lg-validation --out noise.json --per-project 12
"""
from __future__ import annotations

import argparse
import ast
import json
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "legacyguard"), str(HERE)]

import validate as v  # noqa: E402
import yaml  # noqa: E402
from guardlib import baseline, checks, ci, symbols  # noqa: E402
from runner import diff, examples  # noqa: E402


def rewritten(text: str, sym) -> str | None:
    """The file with one function edited to an equivalent form, or None."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    fn = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name == sym.qualname.rsplit(".", 1)[-1] and sym.line_start <= n.lineno <= sym.line_end), None)
    if fn is None or fn.body[0].lineno == fn.lineno:
        return None
    lines = text.split("\n")
    nested = {id(x) for n in ast.walk(fn) if n is not fn and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) for x in ast.walk(n)}
    done = 0
    for r in sorted((n for n in ast.walk(fn) if isinstance(n, ast.Return) and n.value is not None and id(n) not in nested),
                    key=lambda n: -n.lineno):
        head = lines[r.lineno - 1].encode()[: r.col_offset].decode()
        if head.strip():  # `if x: return y` on one line
            continue
        src = ast.get_source_segment(text, r.value)
        if src is None or "\n" in src:
            continue
        lines[r.lineno - 1: r.end_lineno] = [f"{head}lg_value = {src}", f"{head}return lg_value"]
        done += 1
    if not done:
        body = fn.body[1] if len(fn.body) > 1 and ast.get_docstring(fn) is not None else fn.body[0]
        indent = re.match(r"\s*", lines[body.lineno - 1]).group()
        lines.insert(body.lineno - 1, f"{indent}if True:\n{indent}    pass")
    new = "\n".join(lines)
    try:
        ast.parse(new)
    except SyntaxError:
        return None
    return new


def pick(clone: Path, rng: random.Random, n: int) -> list[tuple[str, str]]:
    files = [f for f in v._git(clone, "ls-files", "*.py").splitlines() if not checks.is_test_path(f) and not f.startswith(("docs", "examples", "setup", "tools", "scripts"))]
    words: set = set()
    for rel in examples._test_files(str(clone)):
        words |= set(re.findall(r"\w+", (clone / rel).read_text(errors="replace")))
    found = []
    for rel in files:
        for s in symbols.extract((clone / rel).read_text(errors="replace"))[0]:
            if s.kind != "class" and "<locals>" not in s.qualname and any(p in words for p in s.qualname.split(".")):
                found.append((rel, s.qualname))
    rng.shuffle(found)
    return found[:n]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest")
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-project", type=int, default=12)
    ap.add_argument("--group", type=int, default=4)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    work = Path(a.workdir).expanduser()
    rows, seen = [], set()
    for case in yaml.safe_load(Path(a.manifest).read_text())["cases"]:
        name = case["repo"].split("/")[-1]
        if name in seen or (a.only and name not in a.only):
            continue
        seen.add(name)
        clone = v.ensure_clone(v.resolve_repo(str(case["repo"]), Path(a.manifest).parent), work)
        head = case.get("fixed") or case["head"]
        v.reset_clone(clone, head)
        python = v.resolve_python(case, clone, v.ensure_setup(case, clone, work))
        chosen = pick(clone, random.Random(f"{a.seed}:{name}"), a.per_project)
        for i in range(0, len(chosen), a.group):
            v.reset_clone(clone, head)
            v.ensure_setup(case, clone, work)
            edited = []
            for rel, q in chosen[i: i + a.group]:
                text = (clone / rel).read_text()
                sym = next((s for s in symbols.extract(text)[0] if s.qualname == q), None)
                new = rewritten(text, sym) if sym else None
                if new:
                    (clone / rel).write_text(new)
                    edited.append(q)
            t0, cfg = time.monotonic(), None
            try:
                cfg, out = ci.run(str(clone), head, python, overrides=v.overrides_for(case))
            finally:
                if cfg is not None:
                    baseline.remove(cfg)
            for r in out.results:
                rows.append({"project": name, "edited": r.qualname in edited, "seconds": round(time.monotonic() - t0, 1), **v._function(r),
                             "differences": [{k: d[k] for k in ("call", "before", "after", "source")} for d in r.differences[:3]]})
                if r.status in (diff.DIFFERENT, diff.BROKEN) and not r.route:
                    d = (r.differences or [{}])[0]
                    print("ALARM", name, r.qualname, r.status, d.get("source"), str(d.get("call"))[:200], "|", str(d.get("before"))[:200], "=>", str(d.get("after"))[:200], flush=True)
        mine = [r for r in rows if r["project"] == name and r["edited"]]
        print(name, {s: sum(r["status"] == s for r in mine) for s in ("verified", "untested", "different", "broken")},
              "live", sum(bool((r.get("live") or {}).get("compared")) for r in mine), flush=True)
        v.reset_clone(clone, head)
        Path(a.out).write_text(json.dumps(rows, indent=1, default=str))
    mine = [r for r in rows if r["edited"]]
    print("edited", len(mine), {s: sum(r["status"] == s for r in mine) for s in ("verified", "untested", "different", "broken")},
          "with live calls", sum(bool((r.get("live") or {}).get("compared")) for r in mine))
    return 0


if __name__ == "__main__":
    sys.exit(main())
