"""An oracle for tools/ts_replay.py that does not use the guard: each commit's own tests run on its source and on its
parent's source. A test that passes on the new and not on the old source shows a behaviour change.

    python tools/ts_oracle.py <clone> --src src --files 'src/*.ts' --tests 'test/**/*.{test,spec}.ts' --out oracle.json

Needs vitest installed in the clone. Project code runs outside the guard's sandbox, as the project's own tests do."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from ts_replay import export, git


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
    return {f["name"].rsplit("/", 1)[-1] + "::" + t["fullName"]: t["status"]
            for f in json.loads(out.read_text())["testResults"] for t in f["assertionResults"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--src", default="src")
    ap.add_argument("--files", default="src/*.ts")
    ap.add_argument("--tests", default="test/**/*.{test,spec}.ts")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = {}
    for c in git(a.repo, "log", "--no-merges", "--diff-filter=M", "--format=%h", "--", a.files).decode().split():
        with tempfile.TemporaryDirectory(prefix="lg-oracle-") as tmp:
            tmp = Path(tmp).resolve()
            export(a.repo, c, tmp / "new")
            export(a.repo, c, tmp / "old")
            export(a.repo, f"{c}~1", tmp / "parent")
            shutil.rmtree(tmp / "old" / a.src)
            shutil.copytree(tmp / "parent" / a.src, tmp / "old" / a.src)
            new, old = run_tests(a.repo, tmp / "new", a.tests), run_tests(a.repo, tmp / "old", a.tests)
        rows[c] = {"subject": git(a.repo, "log", "-1", "--format=%s", c).decode().strip(),
                   "passing": sum(v == "passed" for v in new.values()),
                   "changed": [k for k, v in new.items() if v == "passed" and old.get(k) != "passed"]}
        Path(a.out).write_text(json.dumps(rows, indent=1))
    ran = [r for r in rows.values() if r["passing"]]
    print(f"{len(rows)} commits, tests ran on {len(ran)}, a behaviour change shown on {sum(bool(r['changed']) for r in ran)}")


if __name__ == "__main__":
    main()
