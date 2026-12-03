"""Test coverage map (FR-05) and argument harvest. Runs the suite once with coverage.py dynamic contexts."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import coverage

from guardlib import config as cfgmod
from guardlib import symbols

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SECRET_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD")
GIT_TIMEOUT_S = 20
WALK_LIMIT = 200           # untracked folders with more files are compared by presence only
NAMED_CHANGES = 10
ZERO_PAIRS = ("ran, but coverage recorded no test-function pairs (a coverage plugin in the project's pytest options "
              "may have replaced LegacyGuard's)")


def clean_env(cfg) -> dict:
    env = {k: v for k, v in os.environ.items() if not any(w in k.upper() for w in SECRET_WORDS) and not k.startswith("CLAUDE")}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0"})
    env.update({str(k): str(v) for k, v in (cfg.behavioral_diff.get("env") or {}).items()})
    return env


def is_test_path(rel: str) -> bool:
    from guardlib.checks import is_test_path as check
    return check(rel) or rel.endswith("/conftest.py") or rel == "conftest.py"


def run_suite(cfg, timeout: int = 600, extra_args: list[str] | None = None,
              info: dict | None = None) -> tuple[int | None, str, Path]:
    """Run the tests under coverage and the harvest plugin. Returns (exit code, output tail, coverage data path).

    The cwd stays the tree (coverage's source, load_map's root filter and pytest's testpaths need it). `--no-cov` when
    pytest-cov will load (its own collector would replace ours), with one retry without it on a usage error, and our
    own --junitxml in a temporary folder (the last one wins over the project's addopts). When info is given, it gets
    "no_cov_retry" and "changed_files": tree files the suite created, changed or deleted (git status before and after,
    plus content fingerprints of paths already dirty), which are reported, never undone."""
    from runner import affected_tests
    began = time.monotonic()
    py = cfgmod.target_python(cfg)
    state = cfg.state_dir
    data_file = state / "coverage.db"
    data_file.unlink(missing_ok=True)
    harvest_out = state / "harvest.json"
    with tempfile.TemporaryDirectory(prefix="lgshim") as shim:
        shim_path = Path(shim)
        os.symlink(Path(coverage.__file__).parent, shim_path / "coverage")
        for name in ("lg_codec.py", "legacyguard_harvest.py"):
            shutil.copy(PLUGIN_ROOT / "runner" / name, shim_path / name)
        scope = cfg.scope.rstrip("/") or "."
        rc = shim_path / "coveragerc"
        rc.write_text(f"[run]\ndynamic_context = test_function\nsource = {scope}\nbranch = false\n")
        env = clean_env(cfg)
        env["PYTHONPATH"] = str(shim_path) + os.pathsep + os.pathsep.join(str(Path(cfg.root) / r) for r in cfg.raw.get("source_roots") or [])
        env.update({"LG_HARVEST_OUT": str(harvest_out), "LG_HARVEST_ROOT": cfg.root})
        junit = shim_path / "junit.xml"
        flag = affected_tests.cov_flag(cfg, env, probe_timeout=affected_tests.probe_budget(timeout, began))

        def build(cov: list[str]) -> list[str]:
            return [py, "-m", "coverage", "run", f"--rcfile={rc}", f"--data-file={data_file}", "-m", "pytest", "-q",
                    "-p", "no:cacheprovider", "-p", "legacyguard_harvest", "--no-header", *cov, f"--junitxml={junit}",
                    *(extra_args or [])]
        before = tree_state(cfg) if info is not None else None
        try:
            from runner import os_sandbox
            # the project's tests: end every process on a timeout
            res = affected_tests.run_with_cov_retry(
                build, flag, lambda cmd, left: os_sandbox.run(cmd, left, cwd=cfg.root, env=env, capture_output=True,
                                                              text=True), timeout, began)
        except subprocess.TimeoutExpired:
            _changes(cfg, before, info)
            return None, f"test suite timed out after {timeout}s", data_file
        except OSError as exc:
            return None, f"could not start {py}: {exc}", data_file
        if info is not None:
            info["no_cov_retry"] = bool(getattr(res, "no_cov_retry", False))
        _changes(cfg, before, info)
    tail = "\n".join((res.stdout + res.stderr).strip().splitlines()[-3:])
    return res.returncode, tail, data_file


# ---- what the suite changed in the tree (Sprint 7.7 fixes, F6): reported, never undone ----

def _git(top: str, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", "-C", top, *args], input=stdin, capture_output=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None


def _status(top: str, own: str) -> dict | None:
    """{path relative to the repo top: two-letter status} from `git status --porcelain=v1 -z`, without paths under
    LegacyGuard's own folder; None when git cannot tell."""
    done = _git(top, "status", "--porcelain=v1", "-z", "--untracked-files=normal")
    if done is None or done.returncode != 0:
        return None
    parts = done.stdout.decode("utf-8", "surrogateescape").split("\0")
    out: dict = {}
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in "RC":
            i += 1  # the source path of a rename or copy follows
        if own and (path == own or path.startswith(own)):
            continue
        out[path] = code
    return out


def _stat_print(full: str):
    try:
        st = os.stat(full)
    except OSError:
        return None
    return ("stat", st.st_size, st.st_mtime_ns)


def _dir_print(full: str):
    files = []
    for base, _dirs, names in os.walk(full):
        for name in names:
            files.append(os.path.join(base, name))
            if len(files) > WALK_LIMIT:
                return ("dir", "presence only")
    return ("dir", tuple(sorted((os.path.relpath(f, full), _stat_print(f)) for f in files)))


def _fingerprints(top: str, paths) -> tuple[dict, list]:
    """({path: fingerprint}, [large untracked folders]). Files: `git hash-object --stdin-paths` in one call, else
    (size, mtime_ns); untracked folders: their files' (size, mtime_ns), or presence only above WALK_LIMIT files; a
    missing path: None."""
    out: dict = {}
    large: list = []
    files = []
    for p in paths:
        full = os.path.join(top, p)
        if p.endswith("/"):
            out[p] = _dir_print(full) if os.path.isdir(full) else None
            if out[p] == ("dir", "presence only"):
                large.append(p)
        elif os.path.isfile(full):
            files.append(p)
        else:
            out[p] = None
    if files:
        done = _git(top, "hash-object", "--stdin-paths", stdin=("\n".join(files) + "\n").encode("utf-8", "surrogateescape"))
        hashes = done.stdout.decode().split() if done is not None and done.returncode == 0 else []
        if len(hashes) == len(files) and not any("\n" in f for f in files):
            out.update(zip(files, hashes))
        else:
            out.update((f, _stat_print(os.path.join(top, f))) for f in files)
    return out, large


def tree_state(cfg) -> dict | None:
    """The tree's git status and the fingerprints of every path it lists, or None (no git, or an error: no check).
    Fails open: any error (a non-UTF-8 repository path, an unreadable file) gives None."""
    try:
        return _tree_state(cfg)
    except Exception:  # noqa: BLE001 - the check fails open
        return None


def _tree_state(cfg) -> dict | None:
    done = _git(str(cfg.root), "rev-parse", "--show-toplevel")
    if done is None or done.returncode != 0:
        return None
    top = os.fsdecode(done.stdout).strip()
    try:
        own = Path(os.path.realpath(cfg.state_dir)).relative_to(os.path.realpath(top)).as_posix().rstrip("/") + "/"
    except ValueError:
        own = ""
    status = _status(top, own)
    if status is None:
        return None
    prints, large = _fingerprints(top, status)
    return {"top": top, "own": own, "status": status, "prints": prints, "large": large}


def changed_files(before: dict | None, cfg) -> tuple[list[str], list[str]] | None:
    """(paths whose status line is new, gone or different, or whose fingerprint changed, [large folders compared by
    presence only]); paths relative to the project root when inside it. None when the check could not run."""
    if before is None:
        return None
    after = _status(before["top"], before["own"])
    if after is None:
        return None
    changed = {p for p in set(before["status"]) | set(after) if before["status"].get(p) != after.get(p)}
    prints, _ = _fingerprints(before["top"], before["prints"])
    changed |= {p for p, fp in before["prints"].items() if prints.get(p) != fp}
    top = os.path.realpath(before["top"])
    root = os.path.realpath(str(cfg.root))
    prefix = "" if root == top else os.path.relpath(root, top).replace(os.sep, "/") + "/"
    names = sorted(p[len(prefix):] if prefix and p.startswith(prefix) else p for p in changed)
    return names, list(before["large"])


def _changes(cfg, before, info: dict | None) -> None:
    if info is None:
        return
    try:
        got = changed_files(before, cfg)
    except Exception:  # noqa: BLE001 - the check fails open
        got = None
    if got is not None:
        info["changed_files"], info["large_folders"] = got


def changes_text(changed: list[str], large: list[str] | None = None) -> str:
    """The index's line about files the suite changed in the tree, or "" when there are none."""
    if not changed:
        return ""
    shown = ", ".join(changed[:NAMED_CHANGES]) + (f" and {len(changed) - NAMED_CHANGES} more" if len(changed) > NAMED_CHANGES else "")
    text = f"The test suite changed these files in your tree: {shown} (LegacyGuard does not undo this)."
    if large:
        text += (f" Untracked folders with more than {WALK_LIMIT} files were compared by presence only: "
                 f"{', '.join(large[:NAMED_CHANGES])}.")
    return text


def _innermost(defs: list, line: int):
    best = None
    for d in defs:
        if d.kind != "class" and d.line_start < line <= d.line_end or (d.kind != "class" and d.line_start == d.line_end == line):
            if best is None or d.line_start > best.line_start:
                best = d
    return best


def load_map(conn, cfg, data_file: Path) -> int:
    """Fill test_cover from coverage contexts. Returns the number of rows."""
    conn.execute("DELETE FROM test_cover")
    if not data_file.exists():
        return 0
    data = coverage.CoverageData(basename=str(data_file))
    data.read()
    rows = set()
    root = os.path.realpath(cfg.root) + os.sep
    for measured in data.measured_files():
        real = os.path.realpath(measured)
        if not real.startswith(root):
            continue
        rel = real[len(root):].replace(os.sep, "/")
        if is_test_path(rel):
            continue
        defs, _ = symbols.extract(Path(real).read_bytes())
        for line, contexts in data.contexts_by_lineno(measured).items():
            ctxs = [c for c in contexts if c]
            if not ctxs:
                continue
            sym = _innermost(defs, line)
            if sym is None:
                continue
            rows.update((c.split("|")[0], rel, sym.qualname) for c in ctxs)
    conn.executemany("INSERT INTO test_cover(test_id, file, qualname) VALUES (?,?,?)", sorted(rows))
    return len(rows)


def load_harvest(cfg) -> dict:
    path = cfg.state_dir / "harvest.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def build(conn, cfg, timeout: int = 600) -> dict:
    from indexer import db as idb
    info: dict = {}
    code, tail, data_file = run_suite(cfg, timeout, info=info)
    rows = load_map(conn, cfg, data_file)
    status = "ok" if code == 0 else ("no-run" if code is None else f"tests exited {code}")
    if code in (0, 1) and rows == 0 and load_harvest(cfg):
        status = ZERO_PAIRS  # never "ok" with 0 pairs (D10)
    idb.set_meta(conn, "coverage_status", status)
    idb.set_meta(conn, "coverage_tail", tail)
    return {"status": status, "rows": rows, "tail": tail, "changed_files": info.get("changed_files", []),
            "large_folders": info.get("large_folders", []), "no_cov_retry": bool(info.get("no_cov_retry"))}
