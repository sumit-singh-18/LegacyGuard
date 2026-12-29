"""tools/ts_oracle.py over a whole project, each commit with the locked packages it had itself. For a machine with many cores.

    python tools/ts_oracle_envs.py <clone> --since <commit> --out DIR [--jobs 12] [--work /dev/shm/x]

Commits with the same package.json dependencies and lock file share one installation. Installation scripts are never run.
Writes DIR/oracle.json ({commit: row, with "env" and "installed"}) and, for the guard's run later, DIR/<env>.tar with the
node_modules folder. Where the lock file no longer installs, the packages of the commit's date are taken (npm --before)."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import types
from pathlib import Path

import ts_oracle
from ts_replay import git, is_test

LOCKS = {"package-lock.json": ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--legacy-peer-deps"],
         "yarn.lock": ["npx", "-y", "yarn@1", "install", "--frozen-lockfile", "--ignore-scripts", "--ignore-engines", "--non-interactive"],
         "pnpm-lock.yaml": ["npx", "-y", "pnpm@10", "install", "--frozen-lockfile", "--ignore-scripts"]}


# Tools the tests do not need whose packages, or packages of theirs, are no longer to be had.
GONE = {"dtslint", "docs-ts", "tslint", "tslint-config-standard", "tslint-etc", "import-path-rewrite"}


def show(repo: str, commit: str, path: str) -> str:
    done = subprocess.run(["git", "-C", repo, "show", f"{commit}:{path}"], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""


def commits(repo: str, since: str, files: str) -> list[str]:
    """Commits that modify a source file which is no test, newest first."""
    out = []
    span = [f"{since}..HEAD"] if since else []
    for c in git(repo, "log", *span, "--no-merges", "--diff-filter=M", "--format=%h", "--", files).decode().split():
        changed = git(repo, "diff-tree", "-r", "--no-commit-id", "--name-only", "--diff-filter=M", c, "--", files).decode().split()
        if any(not is_test(f) and not f.endswith(".d.ts") for f in changed):
            out.append(c)
    return out


def env_of(repo: str, commit: str) -> str:
    package = json.loads(show(repo, commit, "package.json") or "{}")
    text = json.dumps([package.get("dependencies"), package.get("devDependencies")], sort_keys=True)
    return hashlib.sha256("|".join([text, *(show(repo, commit, k) for k in LOCKS)]).encode()).hexdigest()[:10]


def install(repo: str, commit: str, to: Path) -> str:
    """A clone at the commit with its packages; says how they were installed."""
    subprocess.run(["git", "clone", "-q", "--no-checkout", repo, str(to)], check=True)
    git(str(to), "checkout", "-q", commit)
    date = git(repo, "log", "-1", "--format=%cI", commit).decode().strip()
    for lock, cmd in LOCKS.items():
        if (to / lock).exists():
            try:
                done = subprocess.run(cmd, cwd=to, capture_output=True, text=True, timeout=600, env={**os.environ, "HUSKY": "0", "CI": "1"})
            except subprocess.TimeoutExpired:
                continue
            if done.returncode == 0 and (to / "node_modules").is_dir():
                return lock
            shutil.rmtree(to / "node_modules", ignore_errors=True)
    package = json.loads((to / "package.json").read_text())
    dropped = sorted(GONE & set(package.get("devDependencies", {})))
    if dropped:
        package["devDependencies"] = {k: v for k, v in package["devDependencies"].items() if k not in GONE}
        (to / "package.json").write_text(json.dumps(package))
        if (to / "package-lock.json").exists():
            done = subprocess.run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", "--legacy-peer-deps"], cwd=to, capture_output=True,
                                  text=True, timeout=900)
            if done.returncode == 0:
                return "package-lock.json without " + ", ".join(dropped)
            shutil.rmtree(to / "node_modules", ignore_errors=True)
    for lock in LOCKS:
        (to / lock).unlink(missing_ok=True)
    done = subprocess.run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", "--legacy-peer-deps", "--no-package-lock", f"--before={date}"],
                          cwd=to, capture_output=True, text=True, timeout=900)
    return f"before {date[:10]}" + (" without " + ", ".join(dropped) if dropped else "") if done.returncode == 0 else "failed: " + " ".join(x for x in done.stderr.splitlines() if "error" in x)[:300]


def group(a, env: str, members: list[str]) -> dict:
    home = Path(a.work) / env
    try:
        how = install(a.repo, members[0], home)
        if how.startswith("failed"):
            return {c: {"env": env, "installed": how, "passing": 0, "old_passing": 0, "changed": []} for c in members}
        args = types.SimpleNamespace(repo=str(home), src=a.src, runner="own", tests="")
        rows = {}
        for c in members:
            ts_oracle.run_own.last = ""
            try:
                rows[c] = {**ts_oracle.one(args, c), "env": env, "installed": how}
            except Exception as exc:  # noqa: BLE001 - one commit's failure is a row
                rows[c] = {"env": env, "installed": how, "passing": 0, "old_passing": 0, "changed": [], "error": f"{type(exc).__name__}: {exc}"[:300]}
            if not rows[c]["passing"]:
                rows[c]["said"] = ts_oracle.run_own.last
        if a.keep:
            subprocess.run(["tar", "cf", str(Path(a.out) / f"{env}.tar"), "-C", str(home), "node_modules"], check=True)
        return rows
    except Exception as exc:  # noqa: BLE001
        return {c: {"env": env, "installed": f"failed: {type(exc).__name__}: {exc}"[:300], "passing": 0, "old_passing": 0, "changed": []} for c in members}
    finally:
        shutil.rmtree(home, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--src", default="src")
    ap.add_argument("--files", default="src/*.ts")
    ap.add_argument("--since", default="")
    ap.add_argument("--jobs", type=int, default=12)
    ap.add_argument("--work", required=True, help="a fast folder for the installations; emptied afterwards")
    ap.add_argument("--keep", action="store_true", help="store each installation as a tar file in --out")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    a.repo = str(Path(a.repo).resolve())
    Path(a.out).mkdir(parents=True, exist_ok=True)
    Path(a.work).mkdir(parents=True, exist_ok=True)
    todo = commits(a.repo, a.since, a.files)[: a.limit or None]
    groups: dict = {}
    for c in todo:
        groups.setdefault(env_of(a.repo, c), []).append(c)
    rows: dict = {}
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as pool:  # processes: run_own.last is per process
        for f in concurrent.futures.as_completed([pool.submit(group, a, e, m) for e, m in groups.items()]):
            rows.update(f.result())
            (Path(a.out) / "oracle.json").write_text(json.dumps({c: rows[c] for c in todo if c in rows}, indent=1))
    ran = [r for r in rows.values() if r["passing"]]
    print(f"{len(rows)} commits in {len(groups)} installations, tests ran on {len(ran)}, a behaviour change shown on "
          f"{sum(bool(r['changed']) for r in ran)}; not installed: {sum(r['installed'].startswith('failed') for r in rows.values())}")


if __name__ == "__main__":
    main()
