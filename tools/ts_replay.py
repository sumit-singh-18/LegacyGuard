"""Replay a TypeScript project's own commits through the guard (M5 validation): the parent commit is the baseline and
the commit is the edit. Reads a local clone only. Each commit gets a repository of its own in a temp folder, whose session
baseline is made by guardlib.baseline.create, and its files go through the calls the edit hook makes (scripts/post_edit.py), all
written before the first is checked. Until 2026-12-30 the trees were `git archive` copies without git: the guard then lists files in
the order of the folder, not of git, so among equally near test files live replay ran other ones than in a session.

    python tools/ts_replay.py <clone> --src 'src/*.ts' --out results.json [--limit N] [--commits a,b] [--own-tests] [--jobs N]

The clone's node_modules is linked into every tree, as in a session. --own-tests runs the check on the tree a session would
have, the parent with the commit's source (never the commit's tests), and runs the project's own tests on both sides.
--no-live leaves out live replay, to see what it adds. --no-type-checks turns ts-jest's type errors off in both trees: old code does not fit the types of packages installed now.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import functools
import copy
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import Counter
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "legacyguard"
sys.path.insert(0, str(PLUGIN))

from guardlib import baseline, config as cfgmod, engine, node_base  # noqa: E402
from runner import affected_tests, diff as differ, node_diff, node_tests, scratch  # noqa: E402, F401 - node_diff: scripts ask it which tree runs


def git(repo: str, *args: str) -> bytes:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True).stdout


def export(repo: str, commit: str, to: Path) -> None:
    to.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", commit))) as tar:
        tar.extractall(to, filter="data") if sys.version_info >= (3, 12) else tar.extractall(to)


def is_test(path: str) -> bool:
    if {"__tests__", "__fixtures__", "__snapshots__", "__mocks__"} & set(path.split("/")[:-1]):
        return True
    return any(path.endswith(f".{kind}.{ext}") for kind in ("spec", "test") for ext in ("ts", "tsx", "js", "mjs", "cjs"))


def checkout(repo: str, commit: str, root: Path) -> None:
    """A repository of its own at this commit, with the packages installed in `repo`."""
    commit = git(repo, "rev-parse", "--verify", f"{commit}^{{commit}}").decode().strip()
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(Path(repo).resolve()), str(root)], check=True, capture_output=True)
    git(str(root), "checkout", "-q", "--detach", commit)
    mods = Path(repo).resolve() / "node_modules"
    if mods.is_dir() and not (root / "node_modules").exists():
        (root / "node_modules").symlink_to(mods)


def project(repo: str, commit: str, src: str | None, root: Path, untyped: bool = False) -> cfgmod.Config:
    """A repository at the commit's parent, with a session begun there, then the commit on top. src: only the source files under
    it, which is what a session's edit leaves while the tests are still the old ones; None: all of the commit."""
    commit = git(repo, "rev-parse", "--verify", f"{commit}^{{commit}}").decode().strip()
    checkout(repo, f"{commit}~1", root)
    if untyped:
        no_type_checks(root)
    cfg = cfgmod.Config(root=str(root), raw=copy.deepcopy(cfgmod.DEFAULTS))
    baseline.create(cfg)
    for line in git(repo, "diff", "--name-status", "--no-renames", f"{commit}~1", commit, "--", *([src] if src else [])).decode().splitlines():
        kind, path = line.split("\t", 1)
        if src and is_test(path):
            continue
        if kind == "D":
            (root / path).unlink()
        else:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(git(repo, "show", f"{commit}:{path}"))
    if untyped and not src:
        no_type_checks(root)
    if why := node_base.refresh(cfg):
        raise RuntimeError(why)
    return cfg


def no_type_checks(tree: Path) -> None:
    package = tree / "package.json"
    data = json.loads(package.read_text()) if package.exists() else {}
    if isinstance(data.get("jest"), dict):
        options = data["jest"].setdefault("globals", {}).setdefault("ts-jest", {})
        options["diagnostics"] = False
        package.write_text(json.dumps(data, indent=2))
    f = tree / "jest.config.js"
    if f.exists() and "module.exports" in f.read_text():
        with f.open("a") as out:
            out.write("\nmodule.exports.globals = { ...module.exports.globals, 'ts-jest': "
                      "{ ...(module.exports.globals || {})['ts-jest'], diagnostics: false } };\n")


def own_tests(cfg, base: Path, root: Path, files: list, names: dict) -> dict:
    """The parent's tests on the parent's code against the same tests on the commit's source."""
    picked = list(dict.fromkeys(t for f in files for t in node_tests.select(str(root), f, names.get(f, ()))))
    began = time.monotonic()
    failed, _, new = node_tests.compare(cfg, str(base), str(root), picked, {}, float(affected_tests.settings(cfg)["timeout_s"])) \
        if picked else ([], {}, {})
    return {"picked": picked, "ran": len(new), "failed": [r["nodeid"] for r in failed],
            "message": failed[0]["message"][:300] if failed else "", "seconds": round(time.monotonic() - began, 2)}


def replay(repo: str, commit: str, src: str, tests: bool = False, untyped: bool = False,
           session: bool = False, live: bool = True) -> dict:
    subject = git(repo, "log", "-1", "--format=%s", commit).decode().strip()
    files = [f for f in git(repo, "diff", "--name-only", "--diff-filter=M", f"{commit}~1", commit, "--", src).decode().split("\n") if f and not is_test(f)]
    row = {"commit": commit, "subject": subject, "files": files, "results": []}
    with tempfile.TemporaryDirectory(prefix="lg-replay-") as tmp:
        root = Path(tmp) / "p"
        cfg = project(repo, commit, src if tests or session else None, root, untyped)
        cfg.raw["behavioral_diff"].setdefault("live", {})["enabled"] = live
        names: dict = {}
        base = baseline.baseline_dir(cfg)
        for f in files:
            began = time.monotonic()
            targets = engine.targets_for(cfg, f, {"findings": []})
            names[f] = [t.qualname for t in targets if not t.via]
            with scratch.for_trees(cfg, str(base), str(root)):
                results = differ.run(cfg, str(base), str(root), targets) if targets else []
            spent = round(time.monotonic() - began, 2)
            for t, r in zip(targets, results):
                first = next(iter(r.differences), {})
                row["results"].append({
                    "target": f"{t.file}::{t.qualname}", "via": t.via, "status": r.status, "reason": r.reason,
                    "inputs": r.inputs_tried, "compared": r.inputs_compared, "differences": len(r.differences),
                    "live": [r.live_calls, r.live_compared, r.live_noisy], "live_note": r.live_note, "source": first.get("source"), "overlooked": r.overlooked, "private": r.private, "private_calls": r.private_calls,
                    "reached": [r.statements_reached, r.statements_total], "mutants": [r.mutants_killed, r.mutants_total],
                    "strength": r.strength or None, "verdict": r.verdict, "assurance": r.assurance, "reach_note": r.reach_note,
                    "call": first.get("call"), "before": first.get("before"), "after": first.get("after"), "file_s": spent})
        if tests:
            tested = [f for f in files if names.get(f)]  # as in a session: no changed function, no test run
            row["own_tests"] = own_tests(cfg, base, root, tested, names) if tested else None
    return row


def _one(repo: str, src: str, tests: bool, untyped: bool, session: bool, live: bool, commit: str) -> dict:
    try:
        return replay(repo, commit, src, tests, untyped, session, live)
    except Exception as exc:  # noqa: BLE001 - a commit that cannot be replayed is listed, not hidden
        return {"commit": commit, "error": f"{type(exc).__name__}: {exc}", "results": []}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--src", default="src/*.ts")
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--commits", default="")
    ap.add_argument("--own-tests", action="store_true")
    ap.add_argument("--session-tree", action="store_true", help="the tree of --own-tests, without running those tests apart")
    ap.add_argument("--no-type-checks", action="store_true")
    ap.add_argument("--no-live", action="store_true")
    ap.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args()
    commits = a.commits.split(",") if a.commits else \
        git(a.repo, "log", "--no-merges", "--diff-filter=M", "--format=%h", "--", a.src).decode().split()

    rows = []
    # Processes, not threads: runner.ts_inputs keeps the current target's types and texts in module variables.
    one = functools.partial(_one, a.repo, a.src, a.own_tests, a.no_type_checks, a.session_tree, not a.no_live)
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as pool:
        for row in pool.map(one, commits[: a.limit or None]):
            rows.append(row)
            Path(a.out).write_text(json.dumps(rows, indent=1))
    own = Counter(r["status"] for x in rows for r in x["results"] if not r["via"])
    callers = Counter(r["status"] for x in rows for r in x["results"] if r["via"])
    print(f"{len(rows)} commits, {sum(1 for x in rows if x['results'])} with a checked function, "
          f"{sum(1 for x in rows if x.get('error'))} errors\nedited functions: {dict(own)}\ncallers: {dict(callers)}")


if __name__ == "__main__":
    main()
