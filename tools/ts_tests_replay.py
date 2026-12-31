"""Check the guard's runs of a TypeScript project's own vitest/jest tests against a plain run (M5 Tier 1 validation).

For each of the newest commits that change both source and tests: the baseline is the commit, the edit puts the commit's
source files back to its parent (the bug returns). Truth is a plain run of the whole suite on both trees, outside the
guard. A second edit only adds a comment to each file: anything reported there is a false alarm. Local clones only.
Until 2026-12-30 both trees were `git archive` copies without git, and the test files were picked without the names of the changed
functions, also for a file with no changed function: other files ran than in a session, whose hook runs none for such a file.

    python tools/ts_tests_replay.py <clone> --src src/ --tests test/ --limit 6 --out results.json
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "legacyguard"
sys.path[:0] = [str(PLUGIN), str(Path(__file__).resolve().parent)]

from guardlib import baseline, config as cfgmod, engine, node_base  # noqa: E402
from runner import js_tests, node_diff, node_tests  # noqa: E402
from ts_replay import checkout, git  # noqa: E402


def commits(repo: str, src: str, tests: str, limit: int) -> list[tuple[str, list[str]]]:
    out = []
    for c in git(repo, "log", "--no-merges", "--format=%h", "-400").decode().split():
        try:
            names = git(repo, "diff", "--name-only", "--diff-filter=M", f"{c}~1", c).decode().split("\n")
        except subprocess.CalledProcessError:
            continue
        files = [n for n in names if n.startswith(src) and n.endswith((".ts", ".js", ".mts"))]
        if files and any(n.startswith(tests) for n in names):
            out.append((c, files))
        if len(out) >= limit:
            break
    return out


def plain(root: Path, runner: str) -> dict[str, str]:
    """{test id: status} of the whole suite, run by the tool itself in the folder."""
    script = js_tests._entry_script(str(root), ".", runner)
    with tempfile.TemporaryDirectory() as tmp:
        report = os.path.join(tmp, "r.json")
        args = ["run", "--reporter=json"] if runner == "vitest" else ["--json"]
        subprocess.run([node_diff.node(), script, *args, f"--outputFile={report}"], cwd=root, capture_output=True, timeout=120)
        data = json.loads(Path(report).read_text())
    out: dict = {}
    for s in data["testResults"]:
        file = os.path.relpath(os.path.realpath(s["name"]), os.path.realpath(root))
        if s["status"] == "failed" and not s["assertionResults"]:
            out[f"{file}::*"] = "failed"
        for t in s["assertionResults"]:
            name = f"{file}::{' > '.join([*t['ancestorTitles'], t['title']])}"
            if out.get(name) != "failed":
                out[name] = t["status"]
    return out


def pick(cfg, files: list[str]) -> list[str]:
    """The test files the edit hook runs (engine.affected_tests): by the names of the changed functions, none for a file without one."""
    out: list = []
    for f in files:
        names = [t.qualname for t in engine.targets_for(cfg, f, {"findings": []})]
        out += node_tests.select(str(cfg.root), f, names) if names else []
    return list(dict.fromkeys(out))


def fresh(cfg) -> None:
    if why := node_base.refresh(cfg):  # as the hook does before each check
        raise RuntimeError(why)


def one(repo: str, commit: str, files: list[str]) -> dict:
    row = {"commit": commit, "files": files}
    with tempfile.TemporaryDirectory(prefix="lg-tests-replay-") as tmp:
        root = Path(tmp) / "p"
        checkout(repo, commit, root)
        cfg = cfgmod.Config(root=str(root), raw=copy.deepcopy(cfgmod.DEFAULTS))
        baseline.create(cfg)
        base = baseline.baseline_dir(cfg)
        for f in files:
            (root / f).write_bytes(git(repo, "show", f"{commit}~1:{f}"))
        picked = pick(cfg, files)
        for f in files:
            (root / f).write_bytes(git(repo, "show", f"{commit}:{f}"))
        runner = js_tests._declared(root) or "vitest"
        if js_tests._entry_script(str(root), ".", runner) is None:
            return {**row, "skipped": f"{runner} is not installed in this clone"}
        fixed = plain(root, runner)
        for f in files:
            (root / f).write_text((root / f).read_text() + "\n// a comment changes nothing\n")
        cache: dict = {}
        fresh(cfg)
        quiet, cache, seen = node_tests.compare(cfg, str(base), str(root), picked, cache, 90)
        for f in files:
            (root / f).write_bytes(git(repo, "show", f"{commit}~1:{f}"))
        began = time.monotonic()
        fresh(cfg)
        found, cache, _ = node_tests.compare(cfg, str(base), str(root), picked, cache, 90)
        row["seconds"] = round(time.monotonic() - began, 1)
        buggy = plain(root, runner)
    dead = {k[:-3] for k, v in buggy.items() if k.endswith("::*")}
    truth = {k for k, v in fixed.items() if v == "passed" and (buggy.get(k) == "failed" or k.split("::")[0] in dead)}
    got = {r["nodeid"] for r in found}
    row.update(picked=len(picked), compared=len(seen), truth=len(truth), found=len(got & truth), extra=sorted(got - truth),
               missed_in_picked=sorted(t for t in truth - got if t.split("::")[0] in picked),
               missed_not_picked=sorted(t for t in truth - got if t.split("::")[0] not in picked),
               false_alarms=[r["nodeid"] for r in quiet])
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--src", default="src/")
    ap.add_argument("--tests", default="test/")
    ap.add_argument("--limit", type=int, default=6)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(lambda c: one(a.repo, *c), commits(a.repo, a.src, a.tests, a.limit)))
    Path(a.out).write_text(json.dumps(rows, indent=1))
    for r in rows:
        if r.get("skipped"):
            print(r["commit"], "not run:", r["skipped"])
            continue
        print(r["commit"], *(f"{k}={r[k]}" for k in ("picked", "compared", "truth", "found", "seconds")),
              *(f"{k}={len(r[k])}" for k in ("extra", "missed_in_picked", "missed_not_picked", "false_alarms")))


if __name__ == "__main__":
    main()
