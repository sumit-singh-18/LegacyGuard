"""Live replay (2026-12-16): judge an edit on the calls the project's own tests make, where they make them.

The other inputs of the behavioral diff are data, so an object that cannot be encoded left its function untested. Here
the project's tests run on OLD-A, OLD-B and NEW with a plugin (runner/lg_live.py) that records each call into the edited
functions: what went in (a digest), what came out, what it left behind, which changed lines it ran. Calls are paired by
test and by what went in, so an edit that changes the number or order of calls does not shift the pairs.

A second round, only when the first shows no difference, runs the tests behind a few recorded calls again. At each of
them the process forks and the child makes the call with one value changed: after Danglot et al. (DCI, 2020), who vary
existing tests to expose a commit's behaviour, but on the live objects instead of the test's text. The old function also
runs there with bugs planted in its changed lines, which says how much the observed calls can tell apart.
"""
from __future__ import annotations

import ast
import concurrent.futures as cf
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from guardlib import config as cfgmod
from indexer.coverage_map import clean_env
from runner import affected_tests, examples, lg_codec, mutants, os_sandbox, scratch

RUNNER = Path(__file__).resolve().parent
PLUGIN_FILES = ("lg_codec.py", "lg_live.py", "lg_scope.py", "lg_stubs.py", "lg_worker.py", "lgrand.py")
DEFAULTS = {"enabled": True, "timeout_s": 40, "max_files": 8, "vary": True}
MAX_BASES = 5
SPARE_BASES = 7
VARY_S = 5.0              # forked calls of one function in one tree
OBSERVE_SHARE = 0.6
MIN_LEFT_S = 3.0
FLOOR_S = 20.0            # what live calls get even when the other inputs used up the check's time: they are the better evidence
MAX_TESTS_MAPPED = 60
NOTE = {"none": "none of the project's tests mention it", "pytest": "pytest is not installed in the project's Python",
        "calls": "the tests tried never called it", "failed": "the project's tests could not be run"}


def settings(cfg) -> dict:
    got = cfg.behavioral_diff.get("live")
    if got is False:
        return {**DEFAULTS, "enabled": False}
    return {**DEFAULTS, **(got if isinstance(got, dict) else {})}


# ---- what to run and what to watch ----

def test_files(root: str, targets: list, limit: int) -> list[str]:
    """Test files likely to run the targets, best first: named after the module, then those that name the function, its
    class or its module. Static, so it needs no index; a wrong guess costs time only."""
    words = []
    for t in targets:
        parts = [p for p in t.qualname.split(".") if p != "<locals>"]
        words.append((Path(t.file).stem.strip("_"), Path(t.file).parent.name, parts))
    ranked = []
    for rel in examples._test_files(root):
        name = Path(rel).name
        if not (name.startswith("test_") or name.endswith("_test.py") or name in ("test.py", "tests.py")):
            continue
        try:
            path = Path(root) / rel
            if path.stat().st_size > 2_000_000:
                continue
            text = path.read_text(errors="replace")
        except OSError:
            continue
        score = 0
        bare = re.sub(r"^tests?_?|_?tests?$", "", Path(rel).stem)
        for stem, folder, parts in words:
            if stem not in ("", "init") and (bare == stem or (len(stem) > 3 and (stem in bare or (len(bare) > 3 and bare in stem)))):
                score += 6 if bare == stem else 4
            for i, word in enumerate(reversed(parts)):
                if not word.startswith("__") and re.search(rf"\b{re.escape(word)}\b", text):
                    score += 5 if i == 0 else 3
            if stem not in ("", "init") and re.search(rf"\b{re.escape(stem)}\b", text):
                score += 1
            if folder and bare == folder:
                score += 2
        if score:
            ranked.append((-score, rel))
    return [rel for _, rel in sorted(ranked)[:limit]]


def _def_lines(text: str, line: int, qualname: str) -> tuple | None:
    """(first line, decorators included; the def line; last line) of the function at or around `line`."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    name = qualname.rsplit(".", 1)[-1]
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            if first <= line <= node.end_lineno and (best is None or abs(node.lineno - line) < abs(best[1] - line)):
                best = (first, node.lineno, node.end_lineno)
    return best


def _chains(*texts: str) -> list[list[str]]:
    """[["self", "meta", "strict"], ...]: attributes the function reads from its parameters, those in conditions first."""
    found: dict = {}
    for text in texts:
        tree = examples._dedent_parse(text or "")
        fn = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))), None) if tree else None
        if fn is None:
            continue
        a = fn.args
        params = {p.arg for p in [*a.posonlyargs, *a.args, *a.kwonlyargs]}
        tests = [n.test for n in ast.walk(fn) if isinstance(n, (ast.If, ast.While, ast.IfExp, ast.Assert))]
        guarded = {id(x) for t in tests for x in ast.walk(t)}
        for node in ast.walk(fn):
            chain, cur = [], node
            while isinstance(cur, ast.Attribute) and isinstance(cur.ctx, ast.Load):
                chain.append(cur.attr)
                cur = cur.value
            if chain and len(chain) <= 3 and isinstance(cur, ast.Name) and cur.id in params:
                key = (cur.id, *reversed(chain))
                found[key] = min(found.get(key, 1), 0 if id(node) in guarded else 1)
    return [list(k) for k, _ in sorted(found.items(), key=lambda kv: kv[1])][:24]


def _probed(*texts: str) -> list[list[str]]:
    """[["annot", "__forward_arg__"], ...]: attributes the function asks a parameter for by name, with getattr or hasattr.
    A value that has one takes another path than the plain values tests usually pass."""
    out = []
    for text in texts:
        tree = examples._dedent_parse(text or "")
        fn = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))), None) if tree else None
        if fn is None:
            continue
        params = {p.arg for p in [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]} - {"self", "cls"}
        for n in ast.walk(fn):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("getattr", "hasattr") and len(n.args) > 1
                    and isinstance(n.args[0], ast.Name) and n.args[0].id in params and isinstance(n.args[1], ast.Constant)
                    and isinstance(n.args[1].value, str) and [n.args[0].id, n.args[1].value] not in out):
                out.append([n.args[0].id, n.args[1].value])
    return out[:4]


def _pool(t, edit: dict | None) -> list:
    """What the edit itself mentions, encoded: its literals, changed text, numbers and compared constants."""
    if not edit:
        return []
    values = [*edit.get("matched", []), *edit.get("fragments", []), *edit.get("literals", []), *(n for pair in edit.get("numbers", []) for n in pair),
              *(c for g in edit.get("guards", []) for c in g["consts"])]
    out, seen = [], set()
    for v in values:
        if isinstance(v, (str, bytes)) and len(v) > 60 or v is None or any(v == p for p, _ in edit.get("patterns", [])):
            continue
        key = (type(v), v)
        if key not in seen:
            seen.add(key)
            out.append(lg_codec.encode_input(v))
    return out[:24]


def _watch(t, tree_root: str, old: bool, edit: dict | None) -> dict | None:
    """One target as the plugin in one tree reads it, or None when its text is not where it should be."""
    line = t.source_start if old else (t.new_source_start or None)
    try:
        text = (Path(tree_root) / t.file).read_text(errors="replace")
    except OSError:
        return None
    if line is None or not line:
        from guardlib import symbols
        line = next((s.line_start for s in symbols.extract(text)[0] if s.qualname == t.qualname), None)
    found = _def_lines(text, line, t.qualname) if line else None
    if found is None:
        return None
    gate = t.old_gate if old else t.new_gate
    return {"key": t.qualname, "file": t.file, "name": t.qualname.rsplit(".", 1)[-1], "first": found[0], "def": found[1],
            "last": found[2], "gate": gate, "attrs": _chains(t.source, t.new_source),
            "patterns": (edit or {}).get("patterns") or [], "matched": (edit or {}).get("matched") or [],
            "probed": _probed(t.source, t.new_source), "want": MAX_BASES, "pool": _pool(t, edit), "vary_s": VARY_S,
            "scope": t.scope}


# ---- one pytest run ----

def _run(cfg, tree_root: str, tests: list[str], watch: list[dict], mode: str, limit: float, trees: list[str],
         probe, malloc: bool = False) -> dict | None:
    """The plugin's records from one pytest run in one tree, or None when the run gave none. malloc: Python takes all its
    memory from the C library, so object addresses, and what follows from them, are others than in a normal run."""
    py = cfgmod.target_python(cfg)
    began = time.monotonic()
    with scratch.current(cfg, tree_root) as cwd, tempfile.TemporaryDirectory(prefix="lglive") as tmp:
        plug = Path(tmp) / "plugin"
        plug.mkdir()
        for name in PLUGIN_FILES:
            shutil.copy(RUNNER / name, plug / name)
        out, req = Path(tmp) / "out.json", Path(tmp) / "req.json"
        work = [w for w in (cwd.folder, cwd.path) if w and cwd.strategy != "off"]
        base = Path(tmp) / "t"
        req.write_text(json.dumps({"root": tree_root, "trees": trees, "work": [*work, str(base)], "targets": watch, "mode": mode, "scatter": int(malloc),
                                   "limit_s": max(1.0, limit - 2.0), "out": str(out)}))
        env = clean_env(cfg)
        extra = [str(Path(tree_root) / r) for r in cfg.raw.get("source_roots") or []]
        env["PYTHONPATH"] = os.pathsep.join([*extra, tree_root, str(plug)])
        env["LG_LIVE"] = str(req)
        if cfg.raw.get("django_settings"):
            env.setdefault("DJANGO_SETTINGS_MODULE", str(cfg.raw["django_settings"]))
        env.pop("PYTEST_XDIST_WORKER", None)
        launch = affected_tests.LAUNCH
        if malloc:  # for this interpreter alone: put back before pytest, a test or a child process can see it
            own = {k: env[k] for k in ("PYTHONMALLOC",) if k in env}
            env["PYTHONMALLOC"] = "malloc"
            launch = f"import os; os.environ.pop('PYTHONMALLOC', None); os.environ.update({own!r}); del os; {launch}"
        args = [str(Path(tree_root) / n) for n in tests]
        flag = affected_tests.cov_flag(cfg, env, probe=probe, root=tree_root)
        xdist = bool(probe and probe[1])

        def command(more: list[str], cov: list[str]) -> list[str]:
            cmd = [py, "-B", "-c", launch, "-q", "-p", "lg_live", "-p", "no:cacheprovider", "-p", "no:randomly",
                   "-W", "ignore::pytest.PytestUnknownMarkWarning", "--no-header", "--tb=no", "--continue-on-collection-errors", *cov, f"--basetemp={base}", f"--rootdir={tree_root}", *more, *args]
            writable = [tempfile.gettempdir(), tmp] + ([cwd.path] if cwd.strategy != "off" else [])
            return os_sandbox.wrap(cmd, py, writable=writable, readonly=[str(cfg.root), tree_root],
                                   mode=str(cfg.behavioral_diff.get("os_sandbox", "auto")))
        # One process is needed. -n 0 first: a conftest may implement a hook of xdist, which fails when that is switched
        # off. Then, after a usage error or a crash of pytest itself, without xdist and the project's own options.
        for more, cov in ((["-n", "0"] if xdist else [], flag), ([*(["-p", "no:xdist"] if xdist else []), "-o", "addopts="], [])):
            left = limit - (time.monotonic() - began)
            if left < 1:
                return None
            try:
                done = os_sandbox.run(command(more, cov), left, cwd=cwd.path, env=env, capture_output=True, text=True)
            except subprocess.TimeoutExpired:
                done = None
            except OSError:
                return None
            try:
                got = json.loads(out.read_text())
            except (OSError, ValueError):
                got = None
            if malloc and got is None and done is not None and "Fatal Python error" in (done.stderr or ""):
                # Free-threaded builds do not start with this allocator.
                return _run(cfg, tree_root, tests, watch, mode, limit - (time.monotonic() - began), trees, probe)
            if done is None or (got is not None and done.returncode not in (3, 4)) or (got or {}).get("tests"):
                return got
        return got


def _three(cfg, baseline_root, work_root, tests, old_watch, new_watch, mode, limit, probe) -> tuple:
    """(OLD-A, OLD-B, NEW) records; planted bugs go to OLD-A only. OLD-B has other object addresses."""
    trees = [baseline_root, work_root, str(cfg.root)]
    plain = [{k: v for k, v in w.items() if k != "mutants"} for w in old_watch]
    with cf.ThreadPoolExecutor(3) as pool:
        runs = [pool.submit(_run, cfg, root, [t for t in tests if (Path(root) / t.split("::")[0]).is_file()], watch, mode, limit, trees, probe, malloc)
                for root, watch, malloc in ((baseline_root, old_watch, False), (baseline_root, plain, True), (work_root, new_watch, False))]
        return tuple(r.result() for r in runs)


# ---- comparing ----

def _comparable(o: dict) -> dict | None:
    from runner import diff
    return diff._comparable(o)


def _same_depth(x: dict, y: dict) -> bool:
    """Both outcomes were read equally deep. An object past the reading limit in one version only cannot be compared."""
    if x.get("outcome") == "return" == y.get("outcome") and x.get("depth") != y.get("depth"):
        return False
    dx, dy = x.get("depths") or {}, y.get("depths") or {}
    return all(dx[k] == dy[k] for k in set(dx) & set(dy))


def _sort_scope(got: dict, scope: str, judged: dict | None, row: dict | None) -> None:
    """Count one compared call and file its difference: under "intended" when a declared scope is true for the call."""
    from runner import diff
    judged = diff._scope_of({"scope": judged}) if scope else None
    got["outside"] += judged is not None and not judged["in"]
    if row is not None:
        got["intended" if judged and judged["in"] else "differences"].append({**row, "scope": judged} if judged else row)


def _difference(call: str, test: str, ca: dict, cn: dict, source: str) -> dict:
    from runner import diff
    same_state = lg_codec.same(ca.get("s") or {}, cn.get("s") or {})
    # The plugin reports only the arguments a call changed, so one missing on this side was left as it was.
    before, after = (diff._show_outcome(*x).replace(" not readable", " unchanged") for x in ((ca, cn), (cn, ca)))
    return {"call": call, "before": before, "after": after, "source": source, "args": [],
            "has_self": False, "before_raw": ca, "after_raw": cn, "special": False, "state": not same_state, "placeholder_self": False,
            "noise": same_state and ca["k"] == cn["k"] == "return" and diff._float_noise(ca["v"], cn["v"]), "clock_only": False, "test": test}


def _compare(name: str, a: dict, b: dict, n: dict, masks: tuple, scope: str = "") -> dict:
    """{"differences", "compared", "returned", "noisy", "lines_old", "lines_new", "bases"} for one function's calls."""
    got = {"differences": [], "intended": [], "outside": 0, "compared": 0, "returned": 0, "noisy": 0, "lines_old": set(), "lines_new": set(),
           "bases": []}
    ib, i_n = ({(r["test"], r["in"], r["n"]): r for r in x["kept"]} for x in (b, n))
    # Everything the old code was seen to do on one input within one test, in either run. A result that depends on
    # something the digest does not show (a cache, a drawn value) gives several, and then one of them in the new code is
    # no news. Other tests do not count: the test is what fixes the state around the call.
    seen: dict = {}
    for r in [*a["kept"], *b["kept"]]:
        c = _comparable(r["o"])
        if c is not None and c not in (have := seen.setdefault((r["test"], r["in"]), [])) and len(have) < 20:
            have.append(c)
    for ra in a["kept"]:
        key = (ra["test"], ra["in"], ra["n"])
        rb, rn = ib.get(key), i_n.get(key)
        if rb is None or rn is None:
            continue
        ca, cb, cn = (_comparable(r["o"]) for r in (ra, rb, rn))
        if ca is None or cb is None or cn is None or not _same_depth(ra["o"], rn["o"]):
            continue
        if not _same_depth(ra["o"], rb["o"]) or not lg_codec.same_run(ca, cb, masks[0], masks[1]):
            got["noisy"] += 1
            continue
        same = lg_codec.same_run(ca, cn, masks[0], masks[2])
        if not same and any(lg_codec.same_run(c, cn, masks[0], masks[2]) for c in seen[key[:2]]):
            got["noisy"] += 1
            continue
        got["bases"].append(ra)
        if not same:
            got["compared"] += 1
            got["returned"] += ca["k"] == "return"
            got["lines_old"] |= set(ra["lines"])
            got["lines_new"] |= set(rn["lines"])
            _sort_scope(got, scope, rn.get("scope"), _difference(f"{name}({ra['call']}) in {ra['test']}", ra["test"], ca, cn, "live"))
        elif not (ra["o"].get("opaque") or rn["o"].get("opaque")):
            # A returned function or iterator: equal names say nothing about what it does, so it is no evidence.
            _sort_scope(got, scope, rn.get("scope"), None)
            got["compared"] += 1
            got["returned"] += ca["k"] == "return"
            got["lines_old"] |= set(ra["lines"])
            got["lines_new"] |= set(rn["lines"])
        else:
            got["opaque"] = got.get("opaque", 0) + 1
    return got


def _pick(bases: list[dict]) -> list[list]:
    """A few recorded calls to vary: first one per distinct set of changed lines run (most lines first), then others of
    different shape, short ones first."""
    ranked = sorted(bases, key=lambda r: (r["o"]["outcome"] != "return", -len(r["lines"]), len(r["call"]), r["test"], r["in"]))
    out, seen = [], set()
    for key in (lambda r: tuple(r["lines"]), lambda r: (tuple(r["lines"]), r["o"].get("type") or json.dumps(r["o"].get("value"))[:60])):
        for r in ranked:
            k = key(r)
            if k not in seen and len(out) < MAX_BASES and r not in out:
                seen.add(k)
                out.append(r)
    # Spares, for calls that turn out too slow to repeat (a first call that fills a cache is slow in every fork).
    out += [r for r in ranked if r not in out][:SPARE_BASES]
    return [[r["test"], r["in"], r["n"]] for r in out]


def _compare_varied(name: str, a: dict, b: dict, n: dict, masks: tuple, scope: str = "") -> dict:
    got = {"differences": [], "intended": [], "outside": 0, "compared": 0, "returned": 0, "noisy": 0, "lines_old": set(), "lines_new": set(), "killed": 0, "total": 0,
           "survived": []}
    from runner import diff
    ib, i_n = ({tuple(v["base"]): v for v in x["varied"]} for x in (b, n))
    caught: dict = {}
    for va in a["varied"]:
        for change, hit in va["mutants"].items():
            caught[change] = caught.get(change, False) or hit
        vb, vn = ib.get(tuple(va["base"])), i_n.get(tuple(va["base"]))
        if vb is None or vn is None:
            continue
        for text, oa in va["variants"].items():
            ob, on = vb["variants"].get(text), vn["variants"].get(text)
            if ob is None or on is None:
                continue
            ca, cb, cn = _comparable(oa), _comparable(ob), _comparable(on)
            if ca is None or cb is None or cn is None or not _same_depth(oa, on) or not _same_depth(oa, ob):
                continue
            if ca["k"] == cn["k"] == "raise" and not diff.rejection_changed(oa, on):
                continue  # both reject a value nobody passed: two different rejections prove nothing
            if not lg_codec.same_run(ca, cb, masks[0], masks[1]):
                got["noisy"] += 1
                continue
            same = lg_codec.same_run(ca, cn, masks[0], masks[2])
            if same and (oa.get("opaque") or on.get("opaque")):
                continue
            got["compared"] += 1
            got["returned"] += ca["k"] == "return"
            got["lines_old"] |= set(oa.get("lines") or ())
            got["lines_new"] |= set(on.get("lines") or ())
            change = text.rsplit("#", 1)[0]
            _sort_scope(got, scope, on.get("scope"), None if same else
                        _difference(f"{name}({va['call']}) in {va['base'][0]}, with {change}", va["base"][0], ca, cn, "live-varied"))
    got["total"], got["killed"] = len(caught), sum(caught.values())
    got["survived"] = [c for c, hit in caught.items() if not hit][:5]
    return got


# ---- into the results ----

def _rank(d: dict) -> tuple:
    return (d["noise"], d["source"] != "live", d["before_raw"]["k"] != "return", d["after_raw"]["k"] != "return", len(d["call"]) + len(d["before"]) + len(d["after"]))


def _merge(t, r, got: dict) -> None:
    """Add what live calls showed to a result. A difference decides. Otherwise the function passes only when live calls
    and the earlier inputs together ran every changed statement; a pass already given stays."""
    from runner import diff
    r.live_compared += got["compared"]
    r.live_noisy += got["noisy"]
    r.intended += sorted(got["intended"], key=_rank)   # inside a declared scope: agreement as far as the rest goes
    r.outside_compared += got["outside"]
    if got["differences"]:
        useless = r.status == diff.DIFFERENT and diff.placeholder_only(r)
        r.differences = sorted(got["differences"], key=_rank) + r.differences
        r.status = diff.DIFFERENT
        r.reason = ""
        if useless:
            r.placeholder_note = ""
        r.only_special = r.only_float_noise = False
        if all(d["noise"] for d in r.differences):
            r.only_float_noise = True
        r.feedback_only = False
        r.inputs_compared += got["compared"]
        r.inputs_completed += got["returned"]
        return
    if r.status == diff.UNTESTED and got["noisy"] and not got["compared"] and not r.live_compared and not r.inputs_completed:
        r.reason = f"non-deterministic: the old code disagreed with itself on all {got['noisy']} calls the project's tests made"
    if r.status != diff.UNTESTED or not got["returned"]:
        return
    gate, old = (t.new_gate, False) if t.new_gate else (t.old_gate, True)
    # What earlier inputs reached counts when some of them returned; otherwise every changed statement is still open.
    todo = [x[:2] for x in r.unreached_ranges] if r.statements_total and r.inputs_completed else [list(x) for x in gate]
    r.inputs_compared += got["compared"]
    r.inputs_completed += got["returned"]
    if not gate:
        r.status, r.reason = diff.DONE, ""
        return
    missed = examples.coverage(todo, sorted(got["lines_old" if old else "lines_new"]))[1] if todo else []
    hit = len(gate) - len(missed)
    r.live_reached += len(todo) - len(missed)
    r.statements_total, r.statements_reached = len(gate), hit
    r.unreached_ranges = [[s, e, old] for s, e in missed]
    if got["noisy"] >= got["compared"]:
        r.reason = f"non-deterministic: old code disagreed with itself on {got['noisy']} of {got['noisy'] + got['compared']} calls the tests made"
    elif missed:
        where = " (in the code before the edit)" if old else ""
        r.reason = (f"inputs reached {hit} of {len(gate)} changed statements, calls from the project's own tests included; "
                    f"{diff._lines_word(missed)} {examples.show_ranges(missed)}{where} never ran")
        r.unreached_chains = []
    else:
        r.status, r.reason = diff.DONE, ""
        r.baseline_unrunnable = False


def wants(t, r) -> bool:
    """Edited Python functions with no real difference yet: the untested ones, and passes, which may rest on weak inputs."""
    from runner import diff
    if t.via or t.kind == "route" or not t.source or t.entry_gate or r is None:
        return False
    if r.status == diff.DIFFERENT:
        return diff.placeholder_only(r) or (not r.declared_failures and all(
            d["before_raw"]["k"] == d["after_raw"]["k"] == "raise" for d in r.differences))
    return r.status in (diff.UNTESTED, diff.DONE)


def run(cfg, conn, baseline_root: str, work_root: str, targets: list, results: dict, edits: dict, left: float) -> None:
    """Both rounds, for every target that wants them. edits: {(file, qualname): edit info}. Results are changed in
    place."""
    s = settings(cfg)
    mine = [t for t in targets if wants(t, results.get(t.qualname))]
    if not s["enabled"] or not mine:
        return
    began = time.monotonic()
    budget = min(float(s["timeout_s"]), max(left, FLOOR_S))

    def time_left() -> float:
        return budget - (time.monotonic() - began)

    def note(kind: str) -> None:
        for t in mine:
            results[t.qualname].live_note = NOTE[kind]
    tests = []
    if conn is not None:
        tests = affected_tests.select(conn, work_root, [(t.file, t.qualname) for t in mine], MAX_TESTS_MAPPED)
    tests = tests or test_files(baseline_root, mine, int(s["max_files"]))
    if not tests:
        return note("none")
    if time_left() < MIN_LEFT_S:
        return
    probe = affected_tests.pytest_available(cfg)
    if not probe or not probe[0]:
        return note("pytest")
    old_watch, new_watch, watched = [], [], []
    for t in mine:
        edit = edits.get((t.file, t.qualname))
        o, n = _watch(t, baseline_root, True, edit), _watch(t, work_root, False, edit)
        if o and n:
            old_watch.append(o)
            new_watch.append(n)
            watched.append(t)
    if not watched:
        return
    a, b, n = _three(cfg, baseline_root, work_root, tests, old_watch, new_watch, "observe",
                     min(time_left(), budget * OBSERVE_SHARE), probe)
    if not (a and b and n) or not (a["tests"] and b["tests"] and n["tests"]):
        return note("failed")
    masks = tuple(x.get("masked") or [] for x in (a, b, n))
    again = []
    for t, o, w in zip(watched, old_watch, new_watch):
        r = results[t.qualname]
        ra, rb, rn = (x["records"][t.qualname] for x in (a, b, n))
        name = t.qualname.rsplit(".", 1)[-1]
        got = _compare(name, ra, rb, rn, masks, t.scope)
        r.live_calls = len(ra["kept"])
        if not ra["kept"]:
            r.live_note = NOTE["calls"]
            continue
        if got.get("opaque") and not got["compared"]:
            r.live_note = "it returned functions or iterators, whose behaviour a call alone does not show"
        _merge(t, r, got)
        if got["differences"] or not got["bases"]:
            continue
        bases = _pick(got["bases"])
        o.update(bases=bases, bank=ra["bank"])
        w.update(bases=bases, bank=ra["bank"])
        try:
            limit = int(cfg.behavioral_diff.get("mutants", 8))
            plan = mutants.generate(t.source, t.source_start, t.old_gate, limit) if limit > 0 else None
        except Exception:  # noqa: BLE001 - planted bugs are a bonus
            plan = None
        if plan:
            o["mutants"] = plan
        again.append((t, o, w))
    if not again or not s["vary"] or time_left() < MIN_LEFT_S:
        return
    files = sorted({b[0].split("::")[0] for _, o, _ in again for b in o["bases"]})
    a, b, n = _three(cfg, baseline_root, work_root, files, [x[1] for x in again], [x[2] for x in again], "vary", time_left(), probe)
    if not (a and b and n):
        return
    masks = tuple(x.get("masked") or [] for x in (a, b, n))
    for t, _, _ in again:
        r = results[t.qualname]
        got = _compare_varied(t.qualname.rsplit(".", 1)[-1], *(x["records"][t.qualname] for x in (a, b, n)), masks, t.scope)
        r.live_varied = got["compared"]
        if got["total"] and (not r.mutants_total or got["killed"] / got["total"] > r.mutants_killed / r.mutants_total):
            r.mutants_total, r.mutants_killed, r.mutants_survived = got["total"], got["killed"], got["survived"]
        _merge(t, r, got)


def text(r) -> str:
    """One clause for notes and the ledger ("" when no call was observed)."""
    if not r.live_calls:
        return f"The project's own tests gave no calls to compare: {r.live_note}" if r.live_note else ""
    out = f"{r.live_calls} distinct calls made by the project's own tests were observed in place in both versions"
    if r.live_varied:
        out += f", and {r.live_varied} variations of them, each with one value changed"
    if r.live_noisy:
        out += f" ({r.live_noisy} left out: the old code disagreed with itself)"
    return out + (f"; {r.live_note}" if r.live_note else "")
