"""M4 (plan docs/research/2026-12-04-m4-plan.md §4, D2 (a)): build behaviour-preserving (type-C) cases with rope.

The rule, frozen and committed before any run on the cases it makes:
1. Projects: the tuning manifest and held-out set 2. Per project, the first case in its manifest gives the commit (its
   `fixed` commit), the setup, the interpreter and the source roots; the files are those touched by every case of that
   project in the manifest.
2. Functions in those files at that commit: top-level functions and methods (not nested, not dunders) with at least
   MIN_STATEMENTS statements in their body. Ordered by sha256("<project>:<file>:<qualname>"), lowest first.
3. Each function gets one refactoring by rope (pinned in requirements-dev.txt), picked by that hash among
   rename-local, inline-local (only a local assigned once from a name, constant, attribute, call or subscript: rope
   1.16.0 inlines `v = a + b` into `v * 2` as `a + b * 2`) and extract-variable; rename and inline only touch a local
   that no nested scope (function, lambda, class, comprehension) mentions (rope 1.16.0 renamed `key` into part of a
   generator expression that binds its own `key`); if rope refuses it or nothing in the function fits it, the next of
   the three is tried, then the function is skipped. A result is kept only when the file still parses, only that file
   changed, and the function's text changed.
4. PER_PROJECT kept cases per project. Each is a local commit on top of the base in the validation clone (ref
   refs/lg-typec/<name>), and its patch is saved under tools/validation/typec-patches/ so it can be rebuilt.
Every case expects "quiet": a DIFFERENT on one is a false alarm, listed with its counterexample for a hand check.

    .venv-dev/bin/python tools/typec.py tools/validation/manifest.yaml tools/validation/holdout2.yaml \
        --workdir /private/tmp/claude-501/lg-validation --out tools/validation/typec.yaml
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import validate  # noqa: E402

MIN_STATEMENTS = 5
PER_PROJECT = 10
OPS = ("rename-local", "inline-local", "extract-variable")
NEW_NAME = "lg_renamed"
EXTRACTED = "lg_extracted"
GIT_ID = ["-c", "user.name=LegacyGuard type-C", "-c", "user.email=typec@invalid", "-c", "commit.gpgsign=false"]


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _statements(node) -> int:
    return sum(1 for n in ast.walk(node) if isinstance(n, ast.stmt)) - 1


def functions(source: str) -> list[tuple[str, ast.AST]]:
    """(qualname, def node) for top-level functions and methods of top-level classes, no dunders."""
    out = []
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((node.name, node))
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append((f"{node.name}.{sub.name}", sub))
    return [(q, n) for q, n in out if not (n.name.startswith("__") and n.name.endswith("__"))
            and _statements(n) >= MIN_STATEMENTS]


def _offset(source: str, line: int, col: int) -> int:
    lines = source.splitlines(keepends=True)
    # ast columns are UTF-8 byte offsets; rope wants character offsets.
    return sum(len(x) for x in lines[:line - 1]) + len(lines[line - 1].encode("utf-8")[:col].decode("utf-8", "replace"))


def _locals(fn) -> dict[str, list[ast.Name]]:
    """Plain local names assigned in the function (not parameters, not global/nonlocal), with every Name node."""
    params = {a.arg for a in fn.args.args + fn.args.kwonlyargs + fn.args.posonlyargs}
    params |= {a.arg for a in (fn.args.vararg, fn.args.kwarg) if a}
    declared = {n for x in ast.walk(fn) if isinstance(x, (ast.Global, ast.Nonlocal)) for n in x.names}
    # Comprehensions are scopes of their own too: rope 1.16.0 renamed `key` in a function where a generator
    # expression also binds `key`, and changed only part of the expression (tuning case typec-tqdm-05).
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, ast.ListComp, ast.SetComp, ast.DictComp,
              ast.GeneratorExp)
    nested = [x for x in ast.walk(fn) if x is not fn and isinstance(x, scopes)]
    inner = {id(n) for x in nested for n in ast.walk(x)}
    in_nested = {n.id for x in nested for n in ast.walk(x) if isinstance(n, ast.Name)}
    names: dict[str, list[ast.Name]] = {}
    for n in ast.walk(fn):
        if isinstance(n, ast.Name) and id(n) not in inner:
            names.setdefault(n.id, []).append(n)
    stored = {k for k, v in names.items() if any(isinstance(n.ctx, ast.Store) for n in v)}
    # A name that also appears in a nested scope is left alone (it may be a different binding there).
    return {k: v for k, v in names.items() if k in stored and k not in params and k not in declared and k not in in_nested}


def _plan(op: str, source: str, fn) -> tuple | None:
    """(kind, offsets) for rope, or None when nothing in the function fits op."""
    locs = _locals(fn)
    if op == "rename-local":
        for name in sorted(locs):
            if NEW_NAME not in locs and name != "_":
                n = min(locs[name], key=lambda x: (x.lineno, x.col_offset))
                return ("rename", _offset(source, n.lineno, n.col_offset))
    if op == "inline-local":
        for name in sorted(locs):
            assigns = [a for a in ast.walk(fn) if isinstance(a, ast.Assign) and len(a.targets) == 1
                       and isinstance(a.targets[0], ast.Name) and a.targets[0].id == name]
            stores = [n for n in locs[name] if isinstance(n.ctx, ast.Store)]
            loads = [n for n in locs[name] if isinstance(n.ctx, ast.Load)]
            # Atomic values only: rope 1.16.0 inlines `v = a + b` into `v * 2` as `a + b * 2` (no parentheses).
            atomic = (ast.Name, ast.Constant, ast.Attribute, ast.Call, ast.Subscript)
            if len(assigns) == 1 and len(stores) == 1 and loads and isinstance(assigns[0].value, atomic):
                n = assigns[0].targets[0]
                return ("inline", _offset(source, n.lineno, n.col_offset))
    if op == "extract-variable":
        for st in ast.walk(fn):
            if isinstance(st, (ast.Return, ast.Assign)) and isinstance(getattr(st, "value", None), ast.BinOp):
                v = st.value
                if v.lineno == v.end_lineno:
                    return ("extract", _offset(source, v.lineno, v.col_offset), _offset(source, v.end_lineno, v.end_col_offset))
    return None


def apply(root: Path, rel: str, qualname: str, op: str) -> bool:
    """Apply op to the function with rope; True when the result passes the keep rules."""
    from rope.base.project import Project
    source = (root / rel).read_text()
    fn = dict(functions(source)).get(qualname)
    if fn is None:
        return False
    plan = _plan(op, source, fn)
    if plan is None:
        return False
    project = Project(str(root), ropefolder=None)
    try:
        resource = project.get_resource(rel)
        if plan[0] == "rename":
            from rope.refactor.rename import Rename
            changes = Rename(project, resource, plan[1]).get_changes(NEW_NAME, resources=[resource])
        elif plan[0] == "inline":
            from rope.refactor.inline import create_inline
            changes = create_inline(project, resource, plan[1]).get_changes(resources=[resource])
        else:
            from rope.refactor.extract import ExtractVariable
            changes = ExtractVariable(project, resource, plan[1], plan[2]).get_changes(EXTRACTED)
        project.do(changes)
    except Exception:  # noqa: BLE001 - rope refused: the rule tries the next operation
        return False
    finally:
        project.close()
    after = (root / rel).read_text()
    try:
        new_fn = dict(_all_defs(after)).get(qualname)
    except SyntaxError:
        return False
    changed = validate._git(root, "diff", "--name-only").splitlines()
    return bool(new_fn) and changed == [rel] and ast.get_source_segment(after, new_fn) != ast.get_source_segment(source, fn)


def _all_defs(source: str):
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{node.name}.{sub.name}", sub


def build(manifests: list[Path], workdir: Path, out: Path, patches: Path, per_project: int = PER_PROJECT, echo=print) -> list[dict]:
    projects: dict[str, dict] = {}
    for m in manifests:
        held = validate.load_manifest(m)[0].get("set") == validate.HOLDOUT2
        for case in validate.load_manifest(m):
            if case.get("kind") != "bug" or case.get("expect") == validate.UNCHECKED:
                continue
            p = projects.setdefault(case["repo"], {"first": case, "files": [], "held": held, "dir": m.parent})
            for f in case.get("files") or []:
                if f not in p["files"]:
                    p["files"].append(f)
    cases = []
    patches.mkdir(parents=True, exist_ok=True)
    for repo, p in projects.items():
        first = p["first"]
        clone = validate.ensure_clone(validate.resolve_repo(str(repo), p["dir"]), workdir)
        validate.reset_clone(clone, first["fixed"])
        base = validate._git(clone, "rev-parse", "HEAD")
        project = validate._slug(str(repo)).rsplit("-", 1)[0]
        pool = []
        for rel in p["files"]:
            try:
                source = (clone / rel).read_text()
                pool += [(_hash(f"{project}:{rel}:{q}"), rel, q) for q, _ in functions(source)]
            except (OSError, SyntaxError):
                continue
        kept = 0
        for h, rel, qualname in sorted(pool):
            if kept >= per_project:
                break
            start = int(h[:8], 16) % len(OPS)
            for k in range(len(OPS)):
                op = OPS[(start + k) % len(OPS)]
                validate._git(clone, "checkout", "--quiet", "--force", "--detach", base)
                if apply(clone, rel, qualname, op):
                    name = f"typec-{project}-{kept + 1:02d}"
                    patch = validate._git(clone, "diff")
                    (patches / f"{name}.patch").write_text(patch + "\n")
                    validate._git(clone, *GIT_ID, "commit", "--quiet", "-am", f"type-C {op} on {rel}::{qualname}")
                    head = validate._git(clone, "rev-parse", "HEAD")
                    validate._git(clone, "update-ref", f"refs/lg-typec/{name}", head)
                    case = {k2: first[k2] for k2 in ("repo", "setup", "python", "source_roots", "app", "django_settings")
                            if first.get(k2)}
                    case.update({"name": name, "kind": "change", "base": base, "head": head, "expect": validate.QUIET,
                                 "set": validate.TYPEC_HOLDOUT if p["held"] else validate.TYPEC_TUNING,
                                 "note": f"{op} on {rel}::{qualname} (rope)", "function": f"{rel}::{qualname}", "op": op})
                    cases.append(case)
                    kept += 1
                    echo(f"{name}: {op} on {rel}::{qualname}")
                    break
        validate._git(clone, "checkout", "--quiet", "--force", "--detach", base)
        if kept < per_project:
            echo(f"{project}: only {kept} of {per_project} cases (pool {len(pool)} functions)")
    import yaml
    head = ("# Type-C (behaviour-preserving) cases built by tools/typec.py (rule in its docstring; plan "
            "docs/research/2026-12-04-m4-plan.md §4).\n# Every case expects quiet: a DIFFERENT is a false alarm. "
            "Heads are local commits (refs/lg-typec/<name>) in the validation clones; patches in typec-patches/.\n")
    out.write_text(head + yaml.safe_dump({"cases": cases}, sort_keys=False, width=120))
    return cases


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="typec", description="Build type-C cases with rope (M4).")
    p.add_argument("manifest", type=Path, nargs="+")
    p.add_argument("--workdir", type=Path, required=True)
    p.add_argument("--out", type=Path, default=HERE / "validation" / "typec.yaml")
    p.add_argument("--per-project", type=int, default=PER_PROJECT)
    a = p.parse_args(argv)
    build([m.resolve() for m in a.manifest], a.workdir.resolve(), a.out.resolve(), a.out.resolve().parent / "typec-patches",
          a.per_project)
    return 0


if __name__ == "__main__":
    sys.exit(main())
