"""Build a fresh mined set by script alone (2026-12-17): no row is chosen or dropped by reading it.

Input: the candidates tools/mine_fixes.py found (newest first per project). Per project, in that order, a candidate is
confirmed when the project's own test files pass on the fix and at least one of those tests fails with the bug's source
files put back, and the bug changes a function that exists before and after. The first two confirmed ones are kept.

    .venv-dev/bin/python tools/mined_fresh.py candidates.json [mined2|mined3]
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

R = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(R / "tools"), str(R / "legacyguard")]
import validate as v  # noqa: E402
import yaml  # noqa: E402
from runner import diff  # noqa: E402

W = Path.home() / "lg-validation"
OUT = W / "fresh"
PER_PROJECT = 2
SET = sys.argv[2] if len(sys.argv) > 2 else "mined2"
PREREG = {"mined2": "2026-12-17-live-replay-preregistration.md", "mined3": "2026-12-17-deeper-variations-preregistration.md"}
# PyPI name where it differs from the repository's, and the same test tools for every project.
DIST = {"markdown-it-py": "markdown-it-py[linkify,plugins]", "python-poetry/poetry-core": "poetry-core", "hatch": "hatchling",
        "filesystem_spec": "fsspec", "python-prompt-toolkit": "prompt-toolkit", "coveragepy": "coverage", "python-semver": "semver", "python-fire": "fire"}
TOOLS = ["pytest", "pytest-benchmark", "pytest-mock", "pytest-xdist", "pytest-subtests", "pytest-timeout", "hypothesis", "freezegun",
         "pyyaml", "pytz", "tzdata", "cryptography", "trustme", "parameterized", "setuptools", "packaging", "typing-extensions", "sh", "requests", "click", "virtualenv", "trio", "pillow"]


def sh(*a, **k):
    return subprocess.run([str(x) for x in a], capture_output=True, text=True, errors="replace", **k)


def env_for(name: str) -> Path:
    home, py = OUT / "envs" / name, OUT / "envs" / name / "bin/python"
    if not (home / "ok").exists():
        home.parent.mkdir(parents=True, exist_ok=True)
        sh("uv", "venv", "-q", "--clear", "--python", "3.12", home, check=True)
        for pkg in (DIST.get(name, name), *TOOLS):
            sh("uv", "pip", "install", "-q", "--only-binary", ":all:", "--python", py, pkg)
        (home / "ok").write_text("")
    return py


def generated(src: str, name: str) -> str:
    """Shell command that copies the version file a build writes, when the tree lacks it."""
    pkg = Path(src).name
    site = f"$HOME/lg-validation/fresh/envs/{name}/lib/python3.12/site-packages/{pkg}"
    return f'for f in _version.py version.py _version_info.py; do [ -e {src}/$f ] || [ ! -e "{site}/$f" ] || cp "{site}/$f" {src}/$f; done'


def junit(py: Path, tree: Path, tests: list[str], tag: str) -> dict:
    x = OUT / "junit" / f"{tag}.xml"
    x.parent.mkdir(parents=True, exist_ok=True)
    x.unlink(missing_ok=True)
    env = {k: val for k, val in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    env.update(PYTHONPATH=os.pathsep.join([str(tree / "src"), str(tree / "backend/src"), str(tree)]), PYTHONDONTWRITEBYTECODE="1")
    try:
        sh(py, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider", "-o", "addopts=", f"--junitxml={x}", *tests, cwd=tree, env=env, timeout=300)
    except subprocess.TimeoutExpired:
        return {}
    if not x.exists():
        return {}
    return {c.get("classname", "") + "::" + c.get("name", ""): next((t.tag for t in c if t.tag in ("failure", "error", "skipped")), "passed")
            for c in ET.parse(x).iter("testcase")}


def project(entry: dict) -> tuple[str, list[dict], list[str]]:
    repo, rows, log = entry["repo"], [], []
    name = repo.split("/")[1]
    if not entry["kept"]:
        return repo, rows, ["no candidate"]
    try:
        clone = v.ensure_clone(f"https://github.com/{repo}", W)
        py = env_for(name)
    except Exception as exc:  # noqa: BLE001
        return repo, rows, [f"setup: {str(exc)[-200:]}"]
    src = entry["src"]
    for c in entry["kept"]:
        if len(rows) == PER_PROJECT:
            break
        tag = f"{name}-{c['fixed'][:7]}"
        try:
            v.reset_clone(clone, c["fixed"])
            sh("bash", "-c", generated(src, name), cwd=clone)
            tests = [f for f, _ in c["tests"] if Path(f).name.startswith("test") and f.endswith(".py") or f.endswith("_test.py")]
            files = [f for f, _ in c["src"]]
            changed = []
            for f in files:
                good, bad = (clone / f).read_text(), v._git(clone, "show", f"{c['buggy']}:{f}")
                changed += [t.qualname for t in diff.changed_targets(f, good, bad) if t.source]
            if not tests or not changed:
                log.append(f"{tag}: {'no changed function' if tests else 'no test module'}")
                continue
            good = junit(py, clone, tests, tag + "-fixed")
            for f in files:
                (clone / f).write_text(v._git(clone, "show", f"{c['buggy']}:{f}") + "\n")
            bad = junit(py, clone, tests, tag + "-buggy")
            f2p = [t for t, s in good.items() if s == "passed" and bad.get(t) in ("failure", "error")]
            log.append(f"{tag}: {sum(s == 'passed' for s in good.values())} pass on the fix, {len(f2p)} fail with the bug")
            if f2p:
                roots = [str(Path(src).parent)] if str(Path(src).parent) != "." else []
                rows.append({"name": tag, "note": f"{c['subject']} ({', '.join(changed[:4])}) {c['date']}", "repo": f"https://github.com/{repo}",
                             "kind": "bug", "buggy": c["buggy"], "fixed": c["fixed"], "files": files, "fail_to_pass": len(f2p), "expect": "detected",
                             "set": SET, "source_roots": roots, "python": f"~/lg-validation/fresh/envs/{name}/bin/python",
                             "setup": [generated(src, name)]})
        except Exception as exc:  # noqa: BLE001
            log.append(f"{tag}: {type(exc).__name__} {str(exc)[-160:]}")
    v.reset_clone(clone, entry["kept"][0]["fixed"])
    return repo, rows, log


def main() -> int:
    entries = json.loads(Path(sys.argv[1]).read_text())
    rows, report = [], []
    with ThreadPoolExecutor(4) as pool:
        for repo, got, log in pool.map(project, entries):
            rows += got
            report.append(f"{repo}: kept {len(got)}\n" + "".join(f"  {x}\n" for x in log))
            print(report[-1], end="", flush=True)
    head = (f"# {SET} (2026-12-17), built by tools/mined_fresh.py: the newest confirmed fixes of projects never used to\n"
            f"# validate the guard. Pre-registration: docs/validation/{PREREG[SET]}\n")
    (R / f"tools/validation/{SET}.yaml").write_text(head + yaml.safe_dump({"cases": rows}, sort_keys=False, width=200, allow_unicode=True))
    (OUT / f"confirm-{SET}.txt").write_text("".join(report))
    print(len(rows), "bugs from", len({r["repo"] for r in rows}), "projects")
    return 0


if __name__ == "__main__":
    sys.exit(main())
