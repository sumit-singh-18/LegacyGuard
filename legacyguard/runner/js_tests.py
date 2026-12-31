"""M5 Tier 1: run one vitest or jest test file of the project, on the baseline or on the edited tree.

Both tools write while they run (bundled configs, caches, snapshots) and find their config, plugins and dependencies by
walking up from the package folder. So each tree gets a private throwaway copy (runner/scratch.py) with its node_modules
folders rebuilt as links to the project's own. A link that points at a package of the project itself (a workspace) is
pointed at the copy instead: followed as it is, the baseline's run would load the edited code. Which package the old version
finds under a name is decided in one place, guardlib/node_base.py, and read from the baseline's links. Results come from the JSON
report, never from the exit code. The process runs under the OS sandbox: no network, no writes in the project."""
from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

from runner import node_diff, os_sandbox, scratch

RUNNERS = ("vitest", "jest")
IMPORTS = {"vitest": re.compile(r"""(from|import|require\()\s*["']vitest["']"""),
           "jest": re.compile(r"""(from|import|require\()\s*["']@jest/globals["']""")}
GLOBALS = re.compile(r"^\s*(describe|test|it)(\.\w+)*\s*[(`]", re.M)  # a file that uses the runner's globals
CONFIG = re.compile(r"^(vitest|jest)\.(config|workspace)\.\w+$")
MAX_MODULE_DIRS = 200  # node_modules folders linked into one copy (guess)
SKIP_DIRS = {"node_modules", ".git", ".legacyguard", "dist", "build", "coverage"}
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _package(folder: Path) -> dict:
    try:
        data = json.loads((folder / "package.json").read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _declared(folder: Path) -> str | None:
    """The runner a folder is set up for: a config file, else package.json (a "jest" key, the test script, the
    dependencies). When both are dependencies, the test script decides, else vitest."""
    try:
        for name in sorted(os.listdir(folder)):
            m = CONFIG.match(name)
            if m:
                return m.group(1)
    except OSError:
        return None
    data = _package(folder)
    scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    script = " ".join(str(v) for k, v in scripts.items() if str(k).startswith("test"))
    for runner in RUNNERS:
        if re.search(rf"\b{runner}\b", script):
            return runner
    if isinstance(data.get("jest"), dict):
        return "jest"
    deps = {k for key in ("dependencies", "devDependencies") if isinstance(data.get(key), dict) for k in data[key]}
    return next((r for r in RUNNERS if r in deps), None)


def _up(root: str, file: str):
    """The folders from the file's own up to the root."""
    folder, top = (Path(root) / file).parent, Path(root)
    while True:
        yield folder
        if folder == top or top not in folder.parents:
            return
        folder = folder.parent


def runner_of(root: str, file: str, text: str) -> tuple[str, str] | None:
    """(runner, package folder relative to root) for a test file, or None when neither tool runs it."""
    named = next((r for r in RUNNERS if IMPORTS[r].search(text)), None)
    if not named and not GLOBALS.search(text):
        return None
    for folder in _up(root, file):
        found = _declared(folder)
        if found and named in (None, found):
            return found, os.path.relpath(folder, root)
    return (named, ".") if named else None


def _entry_script(root: str, home: str, runner: str) -> str | None:
    """The tool's own script in the project's node_modules, nearest to the package first."""
    for folder in _up(root, os.path.join(home, "x")):
        base = folder / "node_modules" / runner
        found = _package(base).get("bin")
        found = found.get(runner) if isinstance(found, dict) else found
        if isinstance(found, str) and (base / found).is_file():
            return str((base / found).resolve())
    return None


def link_modules(project: str, copy: str, old: str = "") -> int:
    """Rebuild the project's node_modules folders inside the copy, entry by entry; returns how many folders. old: the baseline, when
    the copy is one of it."""
    project, copy, old = os.path.realpath(project), os.path.realpath(copy), old and os.path.realpath(old)
    count = 0

    def in_copy(path: str) -> str:
        """The copy's own version of a path in the baseline; build output at the top is not copied, so it stays the baseline's."""
        path = os.path.normpath(path)
        inside = os.path.relpath(path, old) if (path + os.sep).startswith(old + os.sep) else ""
        return os.path.join(copy, inside) if inside and os.path.isdir(os.path.join(copy, inside)) else path

    def leads_to(path: str) -> str | None:
        """What this entry of a node_modules folder of the project is in the copy; None: the old version has no such package."""
        rel = os.path.relpath(path, project)
        if old:
            folder = os.path.join(old, rel[: rel.rindex("node_modules") + len("node_modules")])
            decided = os.path.join(old, rel)
            if not os.path.islink(folder) and os.path.lexists(decided):
                return in_copy(os.path.join(os.path.dirname(decided), os.readlink(decided)) if os.path.islink(decided) else decided)
        real = os.path.realpath(path)
        inside = os.path.relpath(real, project) if (real + os.sep).startswith(project + os.sep) else ""  # "." for the project itself
        if not inside or "node_modules" in inside.split(os.sep):
            return path
        if os.path.isdir(os.path.join(copy, inside)):
            return os.path.join(copy, inside)  # a workspace package: this tree's copy, not the working tree
        return None if old else path

    def link(src: str, dst: str, scope: bool):
        if os.path.islink(dst):
            os.unlink(dst)  # node_modules is itself a link (usual in git worktrees): the tool would write through it
        os.makedirs(dst, exist_ok=True)
        with os.scandir(src) as entries:
            for e in entries:
                if e.name.startswith("."):
                    continue  # .bin, .cache, .vite: the copy gets its own
                to = os.path.join(dst, e.name)
                if scope and e.name.startswith("@") and e.is_dir(follow_symlinks=False):
                    link(e.path, to, False)
                    continue
                real = leads_to(e.path)
                if real and not os.path.lexists(to):
                    os.symlink(real, to)
    for folder, dirs, _ in os.walk(project):
        rel = os.path.relpath(folder, project)
        if "node_modules" in dirs and count < MAX_MODULE_DIRS and os.path.isdir(os.path.join(copy, rel)):
            link(os.path.join(folder, "node_modules"), os.path.join(copy, rel, "node_modules"), True)
            count += 1
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
    return count


class Copies:
    """One private copy per tree, made on first use and deleted by close()."""

    def __init__(self, cfg):
        self.cfg, self.made, self.lock = cfg, {}, threading.Lock()

    def get(self, tree: str) -> str | None:
        """The copy's folder, or None when the tree cannot be copied here (too large, no writable temp folder)."""
        tree = os.path.realpath(tree)
        with self.lock:
            if tree not in self.made:
                cwd = scratch.prepare_cwd(self.cfg, tree, scratch.sandboxed(self.cfg))
                self.made[tree] = cwd
                if cwd.strategy in scratch.CACHE_STRATEGIES:
                    try:
                        link_modules(str(self.cfg.root), cwd.folder, "" if tree == os.path.realpath(str(self.cfg.root)) else tree)
                    except OSError:
                        cwd.strategy = "off"
            cwd = self.made[tree]
            return os.path.realpath(cwd.folder) if cwd.strategy in scratch.CACHE_STRATEGIES else None

    def close(self) -> None:
        with self.lock:
            for cwd in self.made.values():
                scratch.release(cwd)
            self.made = {}


@contextlib.contextmanager
def copies(cfg):
    held = Copies(cfg)
    try:
        yield held
    finally:
        held.close()


def _command(runner: str, script: str, paths: list[str], report: str, tmp: str) -> list[str]:
    if runner == "vitest":
        return [script, "run", *paths, "--reporter=json", f"--outputFile={report}", "--coverage.enabled=false"]
    return [script, "--runTestsByPath", *paths, "--json", f"--outputFile={report}", "--coverage=false", "--watchman=false",
            "--watchAll=false", "--runInBand", f"--cacheDirectory={os.path.join(tmp, 'cache')}"]


def read_report(report: str, path: str, file: str) -> dict | None:
    """{"cases", "load_error"} from the JSON report (one format, jest's, for both tools); None when it does not cover
    the file: the tool itself failed, which says nothing about the code."""
    try:
        data = json.loads(Path(report).read_text())
        suites = [s for s in data["testResults"] if os.path.realpath(s["name"]) == os.path.realpath(path)]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not suites:
        return None
    cases: dict = {}
    error = ""
    for s in suites:
        tests = [t for t in s.get("assertionResults") or [] if isinstance(t, dict)]
        for t in tests:
            name = f"{file}::{' > '.join([*(t.get('ancestorTitles') or []), t.get('title') or ''])}"
            outcome = t["status"] if t.get("status") in ("passed", "failed") else "skipped"
            message = ANSI.sub("", "\n".join(str(m) for m in t.get("failureMessages") or []))
            if cases.get(name, {}).get("outcome") != "failed":  # two tests of one name: one failure fails it
                cases[name] = {"outcome": outcome, "message": message}
        if s.get("status") == "failed" and not tests:
            lines = [x.strip() for x in ANSI.sub("", str(s.get("message") or "")).splitlines() if x.strip()]
            error = next((x for x in lines if re.match(r"\w*Error\b", x)), lines[0] if lines else "no reason given")
    return {"cases": cases, "load_error": error}


def run_file(cfg, tree: str, file: str, runner: str, home: str, timeout: float, held: Copies) -> dict | None:
    """The file's results on this tree, or None (no Node, tool not installed, no copy, timeout, no report)."""
    copy = held.get(tree)
    if copy is None:
        return None
    path = os.path.join(copy, file)
    with tempfile.TemporaryDirectory(prefix="lg-js-test-") as tmp:
        report = os.path.join(os.path.realpath(tmp), "report.json")
        if not _run(cfg, tree, copy, [path], runner, home, timeout, report):
            return None
        got = read_report(report, path, file)
    if got:  # the copy's folder has a random name: keep it out of what is shown
        got["load_error"] = got["load_error"].replace(copy + os.sep, "")
        for c in got["cases"].values():
            c["message"] = c["message"].replace(copy + os.sep, "")
    return got


def record(cfg, tree: str, files: list[str], runner: str, home: str, timeout: float, held: Copies, out: str) -> str:
    """Run the files in one process with the recorder of runner/js_live.py writing to `out`. "ended", "cut" (out of
    time, with calls recorded), or "" when no test ran and no call was recorded; whether the tests pass does not matter."""
    copy = held.get(tree)
    if copy is None:
        return ""
    with tempfile.TemporaryDirectory(prefix="lg-js-test-") as tmp:
        report = os.path.join(os.path.realpath(tmp), "report.json")
        paths = [os.path.join(copy, f) for f in files]
        ended = _run(cfg, tree, copy, paths, runner, home, timeout, report, {"LG_LIVE_OUT": out})
        if not ended:
            return "cut" if os.path.exists(out) else ""
        return "ended" if os.path.exists(out) or any((read_report(report, p, p) or {}).get("cases") for p in paths) else ""


def _run(cfg, tree: str, copy: str, paths: list[str], runner: str, home: str, timeout: float, report: str, extra=None) -> bool:
    binary = node_diff.node()
    script = _entry_script(os.path.realpath(str(cfg.root)), home, runner)
    if not binary or not script or timeout <= 0:
        return False
    tmp = os.path.dirname(report)
    cmd = node_diff._sandboxed([binary, *_command(runner, script, paths, report, tmp)], binary, [tempfile.gettempdir(), tmp, copy],
                               [str(cfg.root), os.path.realpath(tree)], str(cfg.behavioral_diff.get("os_sandbox", "auto")))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "npm_", "VITEST", "JEST_", "LG_"))}
    env.update({"TZ": "UTC", "LANG": "C", "LC_ALL": "C", "NO_COLOR": "1", **(extra or {})})
    try:
        os_sandbox.run(cmd, timeout, cwd=os.path.join(copy, home), env=env, input=b"", capture_output=True)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return True
