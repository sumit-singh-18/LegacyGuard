"""An oracle for tools/ts_replay.py that does not use the guard: each commit's own tests run on its source and on its
parent's source. A test that passes on the new and not on the old source shows a behaviour change.

    python tools/ts_oracle.py <clone> --src src --files 'src/*.ts' --tests 'test/**/*.{test,spec}.ts' --out oracle.json

Needs vitest (or, with --runner jest, jest and ts-jest) installed in the clone. Project code runs outside the guard's
sandbox, as the project's own tests do. --since limits it to commits after that one; --jobs runs commits side by side."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ts_replay import export, git, is_test


def statuses(report: dict) -> dict:
    """Test name -> status. Tests that share a name count as passed only when all of them passed."""
    out: dict = {}
    for f in report["testResults"]:
        for t in f["assertionResults"]:
            key = f["name"].rsplit("/", 1)[-1] + "::" + t["fullName"]
            out[key] = t["status"] if out.get(key, "passed") == "passed" else out[key]
    return out


def run_jest(repo: str, root: Path) -> dict:
    """The project's spec files with one fixed config for every commit: types are not checked, so an old commit runs under
    the TypeScript installed now."""
    for f in root.glob("jest.config.*"):
        f.unlink()
    mods = Path(repo).resolve() / "node_modules"
    spec = "tsconfig.spec.json" if (root / "tsconfig.spec.json").exists() else "tsconfig.json"
    transform = {"^.+\\.tsx?$": [str(mods / "ts-jest"), {"tsconfig": str(root / spec), "diagnostics": False, "isolatedModules": True}]}
    (root / "oracle.config.json").write_text(json.dumps({
        "rootDir": str(root), "testEnvironment": "node", "transform": transform, "testMatch": ["**/*.spec.ts", "**/*.test.ts"],
        "cacheDirectory": str(root / ".oracle-cache")}))
    if not (root / "node_modules").exists():
        (root / "node_modules").symlink_to(mods)
    out = root / "oracle-out.json"
    try:
        subprocess.run([str(mods / ".bin/jest"), "--config", str(root / "oracle.config.json"), "--json", f"--outputFile={out}", "--maxWorkers=2"],
                       cwd=root, capture_output=True, timeout=180,
                       # Node 15 and later end the process on a rejection nobody handles; tests written before only got a warning.
                       env={**os.environ, "NODE_OPTIONS": "--unhandled-rejections=warn"})
    except subprocess.TimeoutExpired:
        return {}
    if not out.exists():
        return {}
    return statuses(json.loads(out.read_text()))


def run_own_jest(repo: str, root: Path) -> dict:
    """With the jest settings in the project's package.json, types not checked. For a clone whose packages are those of the commits."""
    mods = Path(repo).resolve() / "node_modules"
    if not (root / "node_modules").exists():
        (root / "node_modules").symlink_to(mods)
    config = json.loads((root / "package.json").read_text()).get("jest") or {}
    config = {**config, "rootDir": str(root), "cacheDirectory": str(root / ".oracle-cache"),
              "globals": {**config.get("globals", {}), "ts-jest": {"diagnostics": False, "isolatedModules": True}}}
    (root / "oracle.config.json").write_text(json.dumps(config))
    out = root / "oracle-out.json"
    try:
        subprocess.run([str(mods / ".bin/jest"), "--config", str(root / "oracle.config.json"), "--ci", "--json", f"--outputFile={out}",
                        "--maxWorkers=2"], cwd=root, capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        return {}
    return statuses(json.loads(out.read_text())) if out.exists() else {}


def run_own(repo: str, root: Path) -> dict:
    """With the test tool and the settings the commit itself has (vitest or jest), types not checked. For a clone whose packages
    are those of the commit (tools/ts_oracle_envs.py)."""
    package = json.loads((root / "package.json").read_text())
    mods = Path(repo).resolve() / "node_modules"
    if not (root / "node_modules").exists():
        (root / "node_modules").symlink_to(mods)
    out = root / "oracle-out.json"
    if (mods / ".bin/vitest").exists() and "vitest" in {**package.get("devDependencies", {}), **package.get("dependencies", {})}:
        cmd = [str(mods / ".bin/vitest"), "run", "--reporter=json", f"--outputFile={out}"]
    else:
        config = package.get("jest") or {}
        for f in root.glob("jest.config.*"):
            shown = subprocess.run(["node", "-e", "import(process.argv[1]).then(async m => { let c = m.default ?? m; if (typeof c === 'function') c = await c(); "
                                    "console.log(JSON.stringify(c)) })", str(f)], cwd=root, capture_output=True, text=True, timeout=30)
            config = json.loads(shown.stdout) if shown.returncode == 0 and shown.stdout.strip() else config
        old = config.get("globals", {}).get("ts-jest", {})
        config = {**config, "rootDir": str(root), "cacheDirectory": str(root / ".oracle-cache"), "collectCoverage": False,
                  "globals": {**config.get("globals", {}), "ts-jest": {**old, "diagnostics": False, "isolatedModules": True}}}
        config.pop("coverageThreshold", None)
        (root / "oracle.config.json").write_text(json.dumps(config))
        cmd = [str(mods / ".bin/jest"), "--config", str(root / "oracle.config.json"), "--ci", "--json", f"--outputFile={out}", "--maxWorkers=2"]
    try:
        done = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=240,
                              env={**os.environ, "CI": "1", "TZ": "America/New_York", "NODE_OPTIONS": "--unhandled-rejections=warn"})
    except subprocess.TimeoutExpired:
        return {}
    if not out.exists():
        run_own.last = ((done.stderr or "") + (done.stdout or "")).strip()[-600:]
        return {}
    return statuses(json.loads(out.read_text()))


def run_tests(repo: str, root: Path, pattern: str) -> dict:
    for f in [*root.glob("vite*.config.*"), *root.glob("jest.config.*")]:
        f.unlink()
    (root / "vitest.config.mjs").write_text(f"export default {{ test: {{ globals: true, include: [{json.dumps(pattern)}] }} }}")
    if not (root / "node_modules").exists():
        (root / "node_modules").symlink_to(Path(repo).resolve() / "node_modules")
    out = root / "oracle-out.json"
    try:
        subprocess.run([str(Path(repo).resolve() / "node_modules/.bin/vitest"), "run", "--reporter=json", f"--outputFile={out}"],
                       cwd=root, capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        return {}
    if not out.exists():
        return {}
    return statuses(json.loads(out.read_text()))


def one(a, c: str) -> dict:
    run = {"jest": lambda root: run_jest(a.repo, root), "own-jest": lambda root: run_own_jest(a.repo, root),
           "own": lambda root: run_own(a.repo, root),
           "vitest": lambda root: run_tests(a.repo, root, a.tests)}[a.runner]
    with tempfile.TemporaryDirectory(prefix="lg-oracle-") as tmp:
        tmp = Path(tmp).resolve()
        export(a.repo, c, tmp / "new")
        export(a.repo, c, tmp / "old")
        export(a.repo, f"{c}~1", tmp / "parent")
        shutil.rmtree(tmp / "old" / a.src)
        shutil.copytree(tmp / "parent" / a.src, tmp / "old" / a.src)
        for test in [f for f in (tmp / "new" / a.src).rglob("*") if f.is_file() and is_test(f.relative_to(tmp / "new").as_posix())]:
            to = tmp / "old" / test.relative_to(tmp / "new")  # tests beside the source stay the commit's own
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(test, to)
        new, old = run(tmp / "new"), run(tmp / "old")
    return {"subject": git(a.repo, "log", "-1", "--format=%s", c).decode().strip(),
            "passing": sum(v == "passed" for v in new.values()),
            "old_passing": sum(v == "passed" for v in old.values()), "changed": [k for k, v in new.items() if v == "passed" and old.get(k) != "passed"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--src", default="src")
    ap.add_argument("--files", default="src/*.ts")
    ap.add_argument("--tests", default="test/**/*.{test,spec}.ts")
    ap.add_argument("--runner", choices=("vitest", "jest", "own-jest", "own"), default="vitest")
    ap.add_argument("--since", default="")
    ap.add_argument("--commits", default="", help="only these, comma separated; other rows already in --out are kept")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    span = [f"{a.since}..HEAD"] if a.since else []
    commits = git(a.repo, "log", *span, "--no-merges", "--diff-filter=M", "--format=%h", "--", a.files).decode().split()
    redo = [c for c in commits if not a.commits or c in a.commits.split(",")]
    kept = json.loads(Path(a.out).read_text()) if a.commits and Path(a.out).exists() else {}
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        fresh = dict(zip(redo, pool.map(lambda c: one(a, c), redo)))
    rows = {c: fresh.get(c) or kept[c] for c in commits if c in fresh or c in kept}
    Path(a.out).write_text(json.dumps(rows, indent=1))
    ran = [r for r in rows.values() if r["passing"]]
    print(f"{len(rows)} commits, tests ran on {len(ran)}, a behaviour change shown on {sum(bool(r['changed']) for r in ran)}")


if __name__ == "__main__":
    main()
