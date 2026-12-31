"""Session baseline (D-025, D-035): a worktree at HEAD plus the session-start contents of dirty files."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from guardlib import paths

OLD_STATE_GITIGNORE = """# Written by LegacyGuard. config.yaml and waivers.json stay committable.
baseline/
index.db
index.db-*
session.json
.session.*
guard.log
coverage.db
coverage.db-*
harvest.json
reports/
.hypothesis/
"""
STATE_GITIGNORE = """# Written by LegacyGuard. Everything in this folder is ignored by git, this file included,
# so the guard never adds to your project's list of changes.
# To share the settings with your team:  git add -f .legacyguard/config.yaml
*
"""


class BaselineError(Exception):
    pass


def _git(root: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=60)
    if check and res.returncode:
        raise BaselineError(res.stderr.strip() or f"git {args[0]} failed")
    return res


def baseline_dir(cfg) -> Path:
    return cfg.state_dir / "baseline"


def ensure_state_dir(cfg) -> None:
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    gi = cfg.state_dir / ".gitignore"
    # A file the guard wrote itself is brought up to date; one the developer changed is left alone.
    if not gi.exists() or gi.read_text() == OLD_STATE_GITIGNORE:
        gi.write_text(STATE_GITIGNORE)


def remove(cfg) -> None:
    target = baseline_dir(cfg)
    _git(cfg.root, "worktree", "remove", "--force", str(target), check=False)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    _git(cfg.root, "worktree", "prune", check=False)


def _dirty_entries(root: str) -> list[tuple[str, str]]:
    """(status, path) for tracked changes and untracked files, from git status."""
    res = _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
    tokens = res.stdout.split("\0")
    out, i = [], 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not token:
            continue
        code, path = token[:2], token[3:]
        if "R" in code or "C" in code:
            old = tokens[i]
            i += 1
            if "R" in code:
                out.append(("D", old))
        out.append(("D" if "D" in code else "M", path))
    return out


# Files git ignores but the code needs (2026-12-16): a _version.py written by the build, locale data, an extension built in
# place. A worktree never has them, so in the baseline the package failed to import or failed on every call.
GENERATED_MAX_FILES = 5_000
GENERATED_MAX_BYTES = 100 * 1024 * 1024
_NOT_GENERATED_DIRS = {"__pycache__", "node_modules", "build", "dist", "htmlcov", "site-packages"}
NOT_GENERATED_SUFFIXES = (".pyc", ".pyo", ".log", ".tmp", ".swp", ".orig", ".bak", ".db", ".sqlite", ".sqlite3", ".pid", "~")


def _packages(target: Path) -> list[str]:
    """The topmost folders of the baseline that hold a tracked __init__.py."""
    res = _git(str(target), "ls-files", "-z", "--", "*__init__.py", check=False)
    dirs = sorted({os.path.dirname(f) for f in res.stdout.split("\0") if os.path.basename(f) == "__init__.py"})
    out: list[str] = []
    for d in dirs:
        if d and not any(d.startswith(top + "/") for top in out):
            out.append(d)
    return out


def copy_generated(cfg, target: Path) -> int:
    """Copy git-ignored files inside the project's packages into the baseline; returns how many. Both trees then hold the
    same generated files. Caches, logs, databases, dotfiles and links are left out; nothing is copied when there are more
    than GENERATED_MAX_FILES or GENERATED_MAX_BYTES, or when anything fails (the baseline is then as before)."""
    try:
        tops = [d for d in _packages(target) if paths.in_scope(d, cfg.scope) or cfg.scope.startswith(d + "/")]
        if not tops:
            return 0
        res = _git(cfg.root, "ls-files", "-o", "-i", "--exclude-standard", "-z", "--", *tops, check=False)
        chosen, size = [], 0
        for rel in res.stdout.split("\0"):
            parts = rel.split("/")
            if not rel or any(p.startswith(".") or p in _NOT_GENERATED_DIRS for p in parts) or rel.endswith(NOT_GENERATED_SUFFIXES):
                continue
            src = Path(cfg.root) / rel
            if not paths.in_scope(rel, cfg.scope) or src.is_symlink() or not src.is_file() or (target / rel).exists() \
                    or not paths.stays_inside(target, target / rel):
                continue
            chosen.append(rel)
            size += src.stat().st_size
            if len(chosen) > GENERATED_MAX_FILES or size > GENERATED_MAX_BYTES:
                return 0
        for rel in chosen:
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(cfg.root) / rel, target / rel)
        return len(chosen)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return 0


# A checkout writes every file with the time of the checkout, so an unchanged file had another mtime in the baseline
# than in the working tree, and code that reports it (an HTTP Last-Modified header, a cache key) read as changed
# (2026-12-17, found by the false-alarm check). Files with the same bytes get the working tree's times.
TIMES_MAX_FILES = 20_000
TIMES_MAX_BYTES = 200 * 1024 * 1024


def match_times(cfg, target: Path) -> int:
    """Give every tracked baseline file whose bytes equal the working tree's the working tree's atime and mtime; returns
    how many. Stops (keeping what was done) past TIMES_MAX_FILES files or TIMES_MAX_BYTES read; fails open."""
    done, read = 0, 0
    try:
        res = _git(str(target), "ls-files", "-z", check=False)
        for rel in res.stdout.split("\0")[:TIMES_MAX_FILES]:
            if not rel:
                continue
            src, dst = Path(cfg.root) / rel, target / rel
            try:
                if src.is_symlink() or dst.is_symlink() or not src.is_file() or not dst.is_file():
                    continue
                s, d = src.stat(), dst.stat()
                if s.st_size != d.st_size or s.st_mtime_ns == d.st_mtime_ns:
                    continue
                read += 2 * s.st_size
                if read > TIMES_MAX_BYTES:
                    break
                if src.read_bytes() != dst.read_bytes():
                    continue
                os.utime(dst, ns=(s.st_atime_ns, s.st_mtime_ns))
                done += 1
            except OSError:
                continue
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return done


def create(cfg) -> dict:
    """Recreate the baseline. Returns {commit, dirty_files, node_failed, node_left_out} (the last two: guardlib/node_base.prepare).
    Raises BaselineError for a non-git repo or no commits."""
    root = cfg.root
    ensure_state_dir(cfg)
    if _git(root, "rev-parse", "--is-inside-work-tree", check=False).returncode:
        raise BaselineError("not a git repository")
    head = _git(root, "rev-parse", "--verify", "HEAD", check=False)
    if head.returncode:
        raise BaselineError("the repository has no commits yet")
    remove(cfg)
    target = baseline_dir(cfg)
    _git(root, "worktree", "add", "--detach", "--quiet", str(target), "HEAD")
    dirty = []
    for status, rel in _dirty_entries(root):
        if rel.startswith(".legacyguard/") or not paths.in_scope(rel, cfg.scope):
            continue
        src, dst = Path(root) / rel, target / rel
        if status == "D":
            dst.unlink(missing_ok=True)
        elif src.is_file() and paths.stays_inside(target, dst):
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.is_symlink():
                dst.unlink()  # never copy through a link
            shutil.copy2(src, dst)
        dirty.append(rel)
    copy_generated(cfg, target)
    try:
        from guardlib import node_base
        failed, left_out = node_base.prepare_session(cfg, target)  # TS/JS: packages and generated files of the old version
    except Exception as exc:  # noqa: BLE001 - the baseline stands without them
        failed, left_out = [f"{type(exc).__name__}: {exc}"], []
    match_times(cfg, target)
    return {"commit": head.stdout.strip(), "dirty_files": sorted(set(dirty)), "node_failed": failed, "node_left_out": left_out}


def _names(root: str) -> list[str]:
    """Tracked and new files, as they are named: git's -z, also for a name that is no UTF-8."""
    res = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True, timeout=60)
    if res.returncode:
        raise BaselineError(os.fsdecode(res.stderr).strip() or "git ls-files failed")
    return os.fsdecode(res.stdout).split("\0")


def changed_files(cfg) -> list[str]:
    """In-scope files that differ between the session baseline and the working tree, found by content."""
    target = baseline_dir(cfg)
    if not target.exists():
        return []
    res = _names(cfg.root)
    now = {f for f in res if f and not f.startswith(".legacyguard/") and paths.in_scope(f, cfg.scope)}
    res = _names(str(target))
    then = {f for f in res if f and not f.startswith(".legacyguard/") and paths.in_scope(f, cfg.scope)}
    out = []
    for rel in sorted(now | then):
        a, b = target / rel, Path(cfg.root) / rel
        if a.is_file() != b.is_file():
            out.append(rel)
        elif a.is_file() and (os.path.getsize(a) != os.path.getsize(b) or a.read_bytes() != b.read_bytes()):
            out.append(rel)
    return out


def read_baseline(cfg, rel: str) -> str | None:
    p = baseline_dir(cfg) / rel
    try:
        return p.read_text()
    except (OSError, UnicodeDecodeError):
        return None
