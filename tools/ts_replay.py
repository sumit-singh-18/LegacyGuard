"""Replay a TypeScript project's own commits through the guard (M5 validation): the parent commit is the baseline and
the commit is the edit. Reads a local clone only; every tree is a `git archive` copy in a temp folder.

    python tools/ts_replay.py <clone> --src 'src/*.ts' --out results.json [--limit N] [--commits a,b]
"""
from __future__ import annotations

import argparse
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

from guardlib import config as cfgmod, engine  # noqa: E402
from runner import node_diff  # noqa: E402


def git(repo: str, *args: str) -> bytes:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True).stdout


def export(repo: str, commit: str, to: Path) -> None:
    to.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", commit))) as tar:
        tar.extractall(to, filter="data") if sys.version_info >= (3, 12) else tar.extractall(to)


def replay(repo: str, commit: str, src: str) -> dict:
    subject = git(repo, "log", "-1", "--format=%s", commit).decode().strip()
    files = [f for f in git(repo, "diff", "--name-only", "--diff-filter=M", f"{commit}~1", commit, "--", src).decode().split("\n") if f]
    row = {"commit": commit, "subject": subject, "files": files, "results": []}
    with tempfile.TemporaryDirectory(prefix="lg-replay-") as tmp:
        root = Path(tmp) / "p"
        export(repo, commit, root)
        raw = copy.deepcopy(cfgmod.DEFAULTS)
        cfg = cfgmod.Config(root=str(root), raw=raw)
        base = Path(cfg.state_dir) / "baseline"
        export(repo, f"{commit}~1", base)
        for f in files:
            began = time.monotonic()
            targets = engine.targets_for(cfg, f, {"findings": []})
            results = node_diff.run_targets(cfg, str(base), str(root), targets)
            spent = round(time.monotonic() - began, 2)
            for t, r in zip(targets, results):
                first = next(iter(r.differences), {})
                row["results"].append({
                    "target": f"{t.file}::{t.qualname}", "via": t.via, "status": r.status, "reason": r.reason,
                    "inputs": r.inputs_tried, "compared": r.inputs_compared, "differences": len(r.differences),
                    "reached": [r.statements_reached, r.statements_total], "mutants": [r.mutants_killed, r.mutants_total],
                    "call": first.get("call"), "before": first.get("before"), "after": first.get("after"), "file_s": spent})
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--src", default="src/*.ts")
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--commits", default="")
    a = ap.parse_args()
    commits = a.commits.split(",") if a.commits else \
        git(a.repo, "log", "--no-merges", "--diff-filter=M", "--format=%h", "--", a.src).decode().split()
    rows = []
    for c in commits[: a.limit or None]:
        try:
            rows.append(replay(a.repo, c, a.src))
        except Exception as exc:  # noqa: BLE001 - a commit that cannot be replayed is listed, not hidden
            rows.append({"commit": c, "error": f"{type(exc).__name__}: {exc}", "results": []})
        Path(a.out).write_text(json.dumps(rows, indent=1))
    own = Counter(r["status"] for x in rows for r in x["results"] if not r["via"])
    callers = Counter(r["status"] for x in rows for r in x["results"] if r["via"])
    print(f"{len(rows)} commits, {sum(1 for x in rows if x['results'])} with a checked function, "
          f"{sum(1 for x in rows if x.get('error'))} errors\nedited functions: {dict(own)}\ncallers: {dict(callers)}")


if __name__ == "__main__":
    main()
