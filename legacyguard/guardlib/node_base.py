"""What the old version of a TypeScript/JavaScript project needs beside its tracked files: for the session baseline
(guardlib/baseline.py) and for the base worktree of CI (guardlib/ci_ts.py).

Both lie inside the project (.legacyguard/baseline), so Node's search for packages, which walks up from the importing file, finds
the project's top node_modules from there too, always as it is now. Three things it does not find, or finds in the new version:
- a node_modules folder further down (packages/app/node_modules), whose packages may be other versions than those at the top;
- a package of the repository itself (a workspace): node_modules holds a link to its folder, or a copy, which is the edited one;
- files the project generates and git ignores.
link_packages() gives the old version links for the first two, and copies are made of the third. Both versions run with the packages
installed now: a package upgrade is not part of a comparison.

The copies in which the project's own tests run take their links from here (runner/js_tests.link_modules).

The links are brought up to date before every check of a session (refresh()), because packages can be installed at any time, one
refresh at a time (a lock). Each link is swapped in place. Only where a folder changes from one link to many, or back, is there a
moment without it: a check of another edit that runs just then may not find a package, and its function is then untested.
Nothing here writes through a link.

When that fails, the old code could run on the new version of a package and every check would find no difference. So nothing is judged
then: refresh() says why, and the functions are untested with that reason (untested()), in every check alike. The next check tries again.

Limits: an installed package that itself imports a package of the repository (a plugin, say) finds the edited one, also in the old
version: it is loaded from the project's node_modules and looks from there. And build output counts as unchanged after a change of
something that no rule here connects with it: Markdown or an image outside every package that the build reads (NO_INPUT), or a file of
another package that package.json does not name and no import reaches (a build script that reads ../schema/rates.yaml).

What git ignores may have been built from the sources, and then the old code must not run on it once they changed: it would be
the new code, and the check would pass. No name of a folder tells. At a session's start nothing has changed, so all of it is the old
version's. Later, and in CI, Unchanged says which packages of the repository nothing touched; what lies in another one is copied only if
it cannot be compiled code (no JavaScript in it, and nothing that a package.json or node_modules leads to). A function that needs what
was left out is untested, with the reason (runner/js_load.py)."""
from __future__ import annotations

import contextlib
import copy
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from guardlib import baseline, engine, paths
from runner import diff, js_load

STALE = "the packages of the version before the change could not be brought up to date"
NOT_LINKED = "packages could not be linked into the version before the change"
GENERATED_MAX_FILES = 5_000
GENERATED_MAX_BYTES = 100 * 1024 * 1024
MAX_WALKED = 20_000  # (guess) files looked at in one ignored folder, of any kind
MAX_READ = 2_000     # (guess) source files of one package whose imports are read
SKIPPED_DIRS = {"node_modules", "coverage", "htmlcov", "site-packages", "__pycache__"}
NOT_CODE = ("pyvenv.cfg", "conda-meta", ".git")
COMPILED = (".js", ".mjs", ".cjs", ".jsx", ".map", ".node", ".wasm", ".d.ts", ".d.mts", ".d.cts", ".tsbuildinfo")
PACKAGE_FILES = ("package.json", "*/package.json")
SOURCES = (*engine.NODE_EXTS, ".tsx", ".jsx")
# Changed files outside every package that no build reads. Any other one may change any build.
NO_INPUT = re.compile(r"""(?:^|/)(?:package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|\.gitignore|\.gitattributes|\.mailmap
    |\.editorconfig|(?:licen[cs]e|copying|notice|authors|contributors|codeowners)(?:\.md|\.txt)?|[^/]*\.(?:md|markdown|rst|adoc|png|jpe?g|gif|webp|ico))$
    |^\.(?:github|vscode|idea)/""", re.X | re.I)
LOCK_S = 10.0  # (guess) wait for another refresh
_IMPORT = re.compile(r"""(?:\bfrom|\bimport|\bimport\s*\(|\brequire\s*\()\s*["']([^"'\n]+)["']""")
BUILTIN = frozenset("""assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain events fs http
    http2 https inspector module net os path perf_hooks process punycode querystring readline repl stream string_decoder timers tls tty url util
    v8 vm wasi worker_threads zlib""".split())


def names(root, *args: str) -> list[str]:
    """File names from a git command with -z: as they are, not as git quotes them. Raises CalledProcessError when git fails: no
    names would read as "nothing changed"."""
    res = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=120, check=True)
    return [n for n in os.fsdecode(res.stdout).split("\0") if n]


def prepare(cfg, target: Path, unchanged: Unchanged | None = None) -> tuple[list[str], list[str]]:
    """Fill the old version's tree. unchanged None: the project is that version (a session's start). Returns (what failed, what was
    left out for its size). After a failure the tree is as it was before that step."""
    failed, left = [], []
    try:
        left = _copy_generated(cfg, target, unchanged)
        note = target / js_load.LEFT_OUT
        if left and paths.stays_inside(target, note):
            note.parent.mkdir(exist_ok=True)
            note.write_text(json.dumps(left))
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        failed.append(f"generated files could not be copied into the version before the change ({type(exc).__name__})")
    try:
        link_packages(cfg, target, unchanged)
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        failed.append(f"{NOT_LINKED} ({type(exc).__name__})")
    return failed, left


def prepare_session(cfg, target: Path) -> tuple[list[str], list[str]]:
    """prepare() for a new session baseline. Nothing for a project without a package.json or without code the hooks check in Node."""
    if not _concerned(cfg.root, cfg):
        return [], []
    return prepare(cfg, target)


def refresh(cfg) -> str:
    """Before a check of TS/JS code in a session: the links as the project's node_modules are now. Returns "", or why that could not
    be done: then the old version may find packages of the new one, and what is checked is untested() with this reason."""
    target = baseline.baseline_dir(cfg)
    try:
        if target.is_dir() and _concerned(cfg.root, cfg):
            whole = copy.copy(cfg)
            whole.raw = {**cfg.raw, "scope": "."}
            link_packages(cfg, target, Unchanged(cfg.root, lambda: baseline.changed_files(whole)))
    except Exception as exc:  # noqa: BLE001 - hooks fail open, and say so
        here = Path(os.path.realpath(cfg.root))
        if isinstance(exc, subprocess.CalledProcessError) and not any((p / ".git").exists() for p in (here, *here.parents)):
            return ""  # no repository: git knows no packages here (create() makes no baseline for such a folder)
        return f"{STALE} ({str(exc) if isinstance(exc, TimeoutError) else type(exc).__name__}); the next check tries again"
    return ""


def untested(targets: list, why: str) -> list:
    """The results of a check that did not run."""
    return [diff.Result(t.file, t.qualname, diff.UNTESTED, t.code_hash, reason=why, via=t.via, via_file=t.via_file, callees=list(t.callees),
                        scope=getattr(t, "scope", "")) for t in targets]


def forget_untested(data: dict, targets: list) -> None:
    """Drop what an earlier check said that could not run for this reason: these functions are checked now, and the ledger keeps the first
    text it was given for the same code."""
    now = {(t.file, t.qualname) for t in targets}
    data["findings"] = [f for f in data["findings"] if not (was_stale(f) and (f["file"], f["item"]) in now)]


def was_stale(f: dict) -> bool:
    return f["kind"] == "untested" and STALE in f["evidence"]


def _concerned(root, cfg) -> bool:
    found = names(root, "ls-files", "-z", "--", *PACKAGE_FILES, *(f"*{e}" for e in engine.NODE_EXTS))
    return any(os.path.basename(n) == "package.json" for n in found) and any(n.endswith(engine.NODE_EXTS) and engine.is_guarded_source(cfg, n) for n in found)


# ---------------------------------------------------------------- which packages of the repository are as they were

@contextlib.contextmanager
def _one_at_a_time(cfg):
    """Two hooks can run at once. Raises TimeoutError when the other one takes too long; no lock where the system has none."""
    try:
        import fcntl
    except ImportError:
        yield
        return
    with open(Path(cfg.state_dir) / "node_links.lock", "w") as fh:
        end = time.monotonic() + LOCK_S
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise TimeoutError("another check is still linking packages") from None
                time.sleep(0.02)
        yield  # closing the file gives the lock back


def _package(folder) -> dict:
    return js_load._package(str(folder), "") or {}


def _package_folders(root) -> set[str]:
    """The folders that hold a package.json git knows, and the top."""
    return {"", *(os.path.dirname(n) for n in names(root, "ls-files", "-co", "--exclude-standard", "-z", "--", *PACKAGE_FILES))}


class Unchanged:
    """`folder in unchanged`: nothing changed in the package that this folder of the repository belongs to, nor in what it is built
    from: packages inside it, those it depends on, and all outside every package that a build could read. A package that imports something by another
    way than its dependencies counts as changed: where that leads is not known. changed: gives the changed files, asked for once."""

    def __init__(self, root, changed):
        self.root, self._changed, self._folders, self._touched, self._closed = str(root), changed, None, set(), {}

    def owner(self, path: str) -> str:
        while path and path not in self._folders:
            path = os.path.dirname(path)
        return path

    def _read(self) -> None:
        self._folders = _package_folders(self.root)
        self.metas = {f: _package(Path(self.root) / f) for f in self._folders}
        touched, changed = set(), self._changed()
        for name in changed:
            folder = self.owner(os.path.dirname(name))
            if not folder and not NO_INPUT.search(name):
                touched = set(self._folders)
                break
            touched |= {f for f in self._folders if not f or folder == f or folder.startswith(f + "/")}
        while True:
            called = {str(self.metas[f].get("name")) for f in touched}
            more = {f for f in self._folders - touched if js_load.needs(self.metas[f]) & called}
            if not more:
                break
            touched |= more
        self._touched, self.any = touched, bool(changed)

    def __contains__(self, path: str) -> bool:
        if self._folders is None:
            self._read()
        folder = self.owner(path)
        if not self.any:
            return True
        if folder in self._touched:
            return False
        if folder not in self._closed:
            self._closed[folder] = self._reads_only_its_own(folder)
        return self._closed[folder]

    def _reads_only_its_own(self, folder: str) -> bool:
        files = [n for n in names(self.root, "ls-files", "-z", "--", folder + "/") if n.endswith(SOURCES)]
        if len(files) > MAX_READ:
            return False
        known = {*js_load.needs(self.metas[folder]), *js_load.needs(self.metas[""]), str(self.metas[folder].get("name")), *BUILTIN}
        for name in files:
            try:
                text = (Path(self.root) / name).read_text(errors="replace")
            except OSError:
                return False
            for spec in _IMPORT.findall(text):
                if spec.startswith("."):
                    if not (os.path.normpath(os.path.join(os.path.dirname(name), spec)) + "/").startswith(folder + "/"):
                        return False
                elif not spec.startswith(("node:", "#")) and "/".join(spec.split("/")[: 2 if spec.startswith("@") else 1]) not in known:
                    return False
        return True


# ---------------------------------------------------------------- packages

def _entries(modules: str, project: str, own: dict[str, tuple[str, str]]) -> dict[str, tuple[str, str | None]]:
    """{name, with its scope: (path, folder when it is one of the repository's own packages, "" for its top, else None)}: a link into
    the repository, or a copy of the version it has. own: {name: (folder, version)}."""
    out: dict = {}

    def scan(folder: str, scope: str):
        with os.scandir(folder) as found:
            for e in found:
                if e.name.startswith("."):
                    continue
                link = e.is_symlink()
                if not scope and e.name.startswith("@") and not link and e.is_dir():
                    scan(e.path, e.name + "/")
                    continue
                real = os.path.realpath(e.path) if link else ""
                inside = "" if real == project else os.path.relpath(real, project) if real.startswith(project + os.sep) else None
                if inside is not None and "node_modules" in inside.split(os.sep):
                    inside = None
                name = scope + e.name
                if inside is None and name in own and (meta := _package(e.path)) and meta.get("version") == own[name][1]:
                    inside = own[name][0]
                out[name] = (e.path, inside)
    if os.path.isdir(modules):
        scan(modules, "")
    return out


def link_packages(cfg, target: Path, unchanged: Unchanged | None) -> None:
    """Bring the old version's node_modules folders in line with the project's. At the top only links to packages of the repository
    are needed: all else is found by walking up. Further down, a whole folder is one link unless it holds such a package."""
    with _one_at_a_time(cfg):
        _link_packages(cfg, target, unchanged)


def _link_packages(cfg, target: Path, unchanged: Unchanged | None) -> None:
    root, target = os.path.realpath(str(cfg.root)), Path(os.path.realpath(target))
    folders = _package_folders(root)
    metas = {f: _package(Path(root) / f) for f in folders}
    own_names = {str(m["name"]): (f, m.get("version")) for f, m in metas.items() if m.get("name")}
    plans: dict = {}  # folder: its entries
    for folder in folders:
        if (target / folder).is_dir() and paths.stays_inside(target, target / folder / "node_modules" / "x", own_link=root):
            plans[folder] = _entries(os.path.join(root, folder, "node_modules"), root, own_names)
    own = {inside: None for entries in plans.values() for _, inside in entries.values() if inside is not None}
    lacking = _lacking(root, target, set(own))
    for f in own:
        own[f] = _old_folder(root, target, f, f in lacking, unchanged)
    for folder, entries in plans.items():
        here = target / folder / "node_modules"
        if folder and entries and all(inside is None for _, inside in entries.values()):
            _whole(here, os.path.join(root, folder, "node_modules"), root)
            continue
        wanted = {}
        for n, (path, inside) in entries.items():
            if inside is None:
                to = path if folder else None
            elif own[inside] is not None or os.path.islink(path):
                to = own[inside] or os.path.join(root, inside)
            else:
                to = path  # a copy, as it was
            if to:
                wanted[n] = to
        if not _ours(here, root):
            _drop_others(here, wanted, root)
            for name, to in wanted.items():
                _point(here / name, to)
            continue
        fresh = here.with_name(".lg-node_modules")  # one link until now: its place is taken when all are made
        shutil.rmtree(fresh, ignore_errors=True)  # of a run that was stopped
        for name, to in wanted.items():
            _point(fresh / name, to)
        here.unlink()
        if wanted:
            os.rename(fresh, here)


def _old_folder(root: str, target: Path, folder: str, lacking: bool, unchanged: Unchanged | None) -> str | None:
    """Where the old version finds a package of the repository: None for the project's own, as nothing changed there; else its
    folder in the old tree, or what stands for a package that this tree lacks and that would be the changed one."""
    held = (target / folder).is_dir()
    if held and not lacking:
        return str(target / folder)
    if unchanged is None or folder in unchanged:
        return None
    if held:
        return str(target / folder)
    stand_in = target / js_load.WITHHELD / folder
    if not (stand_in / "package.json").is_file():
        main = _package(Path(root) / folder).get("main")
        main = "./" + os.path.normpath(main) if isinstance(main, str) and not main.startswith(("/", "..")) else "./index.js"
        stand_in.mkdir(parents=True, exist_ok=True)
        # Without this folder Node walks on, up to the project's node_modules; "exports" makes it stop here.
        (stand_in / "package.json").write_text(json.dumps({"exports": {".": main, "./*": "./*"}}))
    return str(stand_in)


def _ours(link: Path, root: str) -> bool:
    """A link this module made: git holds relative ones, if any."""
    return link.is_symlink() and os.readlink(link).startswith(root + os.sep)


def _point(link: Path, to: str) -> None:
    if link.is_symlink():
        if os.readlink(link) == to:
            return
    elif link.exists():
        return  # a package that git holds
    link.parent.mkdir(parents=True, exist_ok=True)
    fresh = link.with_name(f".lg-{link.name}")
    fresh.unlink(missing_ok=True)
    os.symlink(to, fresh)
    os.replace(fresh, link)


def _drop_others(here: Path, wanted: dict, root: str) -> None:
    """Links to packages that are gone from the project."""
    if here.is_dir() and not here.is_symlink():
        scopes = [d for d in here.iterdir() if d.name.startswith("@") and d.is_dir() and not d.is_symlink()]
        for folder in (here, *scopes):
            for link in list(folder.iterdir()):
                if str(link.relative_to(here)) not in wanted and _ours(link, root):
                    link.unlink(missing_ok=True)


def _whole(here: Path, to: str, root: str) -> None:
    if here.is_dir() and not here.is_symlink():
        _drop_others(here, {}, root)
        for folder in [d for d in here.iterdir() if d.is_dir() and not d.is_symlink() and not any(d.iterdir())]:
            folder.rmdir()
        if any(here.iterdir()):  # packages that git holds: they stay, the others are linked beside them
            for name, (path, _) in _entries(to, root).items():
                _point(here / name, path)
            return
        here.rmdir()
    _point(here, to)


# ---------------------------------------------------------------- generated files

def _skipped_dir(root: Path, rel: str) -> bool:
    name, here = os.path.basename(rel), root / rel
    return name.startswith(".") or name in SKIPPED_DIRS or here.is_symlink() or any((here / x).exists() for x in NOT_CODE)


def _wanted(name: str) -> bool:
    return not os.path.basename(name).startswith(".") and not name.endswith(baseline.NOT_GENERATED_SUFFIXES)


def _ignored_entries(root: Path):
    """Files and whole folders ("x/") that git ignores and that the code may need. Asked for the whole repository: git stops with an
    internal error for a folder that lies in an ignored one."""
    for rel in names(root, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z"):
        top = rel.rstrip("/") if rel.endswith("/") else os.path.dirname(rel)
        above = ["/".join(top.split("/")[: i + 1]) for i in range(top.count("/") + 1)] if top else []
        if not any(_skipped_dir(root, d) for d in above) and (rel.endswith("/") or _wanted(rel)):
            yield rel


def _lacking(root: str, target: Path, folders: set[str]) -> set[str]:
    """Those packages of which the old version has no copy of something that git ignores, or that it does not have at all."""
    out = {f for f in folders if not (target / f).is_dir()}
    if folders:
        for rel in _ignored_entries(Path(root)):
            of = [f for f in folders if rel.startswith(f + "/" if f else "")]
            if of and not (target / rel).exists():
                out.add(max(of, key=len))
    return out & folders


def _leads_to(root: Path) -> set[str]:
    """The paths that a package.json of the repository names, and the folders in it that a node_modules link leads to."""
    out: set[str] = set()

    def walk(folder: str, x):
        if isinstance(x, str) and not x.startswith(("/", "http")):
            out.add(os.path.normpath(os.path.join(folder, x.split("*")[0])))
        for y in x.values() if isinstance(x, dict) else x if isinstance(x, list) else ():
            walk(folder, y)
    folders = _package_folders(root)
    for folder in folders:
        meta = _package(root / folder)
        for key in ("main", "module", "browser", "types", "typings", "exports", "imports", "bin"):
            walk(folder, meta.get(key))
        real = os.path.realpath(root)
        out |= {inside for _, inside in _entries(os.path.join(real, folder, "node_modules"), real, {}).values() if inside}
    return out - {"."}


def _may_be_compiled(rel: str, files: list[str], leads: set[str], held) -> bool:
    """An ignored file or folder of a changed package that may have been built from its sources."""
    if any(f.endswith(COMPILED) for f in files):
        return True
    for x in leads:
        folder = os.path.dirname(x)
        if x == rel.rstrip("/") or rel.endswith("/") and (x + "/").startswith(rel) or folder and rel.startswith(folder + "/") and not held(x):
            return True
    return False


def _copy_generated(cfg, target: Path, unchanged: Unchanged | None) -> list[str]:
    """Copy what git ignores and the old version may have. An ignored folder comes whole or not at all, the small ones first; returns
    those left out for their size."""
    root = Path(cfg.root)
    groups, large, leads = [], [], None
    for rel in _ignored_entries(root):
        found = _files_of(root, rel)
        if unchanged is not None and os.path.dirname(rel.rstrip("/")) not in unchanged:
            leads = _leads_to(root) if leads is None else leads
            if found is not None and _may_be_compiled(rel, found, leads, lambda x: (target / x).is_file()):
                continue
        got = _to_copy(cfg, root, target, found) if found is not None else None
        (groups if got is not None else large).append((rel, *(got or ((), 0))))
    made: list[Path] = []
    count = size = 0
    try:
        for rel, files, nbytes in sorted(groups, key=lambda g: (g[2], g[0])):
            if count + len(files) > GENERATED_MAX_FILES or size + nbytes > GENERATED_MAX_BYTES:
                large.append((rel, (), 0))
                continue
            count, size = count + len(files), size + nbytes
            for f in files:
                (target / f).parent.mkdir(parents=True, exist_ok=True)
                made.append(target / f)
                shutil.copy2(root / f, target / f)
    except OSError:
        for f in made:
            f.unlink(missing_ok=True)
        raise
    return [rel for rel, *_ in large]


def _files_of(root: Path, rel: str) -> list[str] | None:
    """The files of one ignored entry, or None when there are too many."""
    if not rel.endswith("/"):
        return [rel]
    found, walked = [], 0
    for folder, dirs, files in os.walk(root / rel):
        here = os.path.relpath(folder, root)
        dirs[:] = [d for d in dirs if not _skipped_dir(root, os.path.join(here, d))]
        walked += len(files)
        found += [os.path.join(here, f) for f in files if _wanted(f)]
        if walked > MAX_WALKED or len(found) > GENERATED_MAX_FILES:
            return None
    return found


def _to_copy(cfg, root: Path, target: Path, found: list[str]):
    """(files to copy, their size), or None when that is too much."""
    chosen, size = [], 0
    for f in found:
        src, dst = root / f, target / f
        if src.is_symlink() or not src.is_file() or os.path.lexists(dst) or not paths.in_scope(f, cfg.scope) or not paths.stays_inside(target, dst):
            continue
        chosen.append(f)
        size += src.stat().st_size
    return None if size > GENERATED_MAX_BYTES else (chosen, size)
