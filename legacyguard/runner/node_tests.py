"""M5: the project's own test files that reach an edited TS/JS file, run on the baseline and on the edited code.

Selection is by imports (a test file that imports the edited file, directly or through other project files), since there
is no coverage map for TS. `node:test` files run here, in the check's throwaway working folder; vitest and jest files run
through runner/js_tests.py. One process per test file, under the OS sandbox."""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from runner import js_tests, node_diff, os_sandbox, scratch, ts_config, ts_inputs

REGISTER = Path(__file__).resolve().parents[1] / "runners" / "node" / "test-register.mjs"
TEST_FILE = re.compile(r"(^|/)(tests?|__tests__)/|\.(test|spec)\.[cm]?[jt]s$|(^|/)test[-_.][^/]*\.[cm]?[jt]s$")
NODE_TEST = re.compile(r"""(from|import|require\()\s*["']node:test["']""")
MAX_TEST_FILES = 8  # (guess)
MAX_DEPTH = 6


def select(root: str, rel: str, names=(), limit: int = MAX_TEST_FILES) -> list[str]:
    """Test files (node:test, vitest, jest) that load `rel`, nearest first; at one distance, those that mention one of
    `names` (the changed functions) first, then those named after the file: behind an index file every test is as near."""
    words = [w for w in {n.rsplit(".", 1)[-1] for n in names} if re.fullmatch(r"[\w$]+", w) and w not in ("default", "constructor")]
    mention = re.compile("|".join(rf"(?<![\w$]){re.escape(w)}(?![\w$])" for w in sorted(words))) if words else None
    stem = Path(rel).name.split(".")[0]

    def rank(f):
        return (not (mention and mention.search(texts[f])), stem not in re.split(r"[^\w$-]", Path(f).name))
    texts: dict = {}
    importers: dict = {}
    ts_inputs.load_aliases(root)
    for f in ts_inputs._files(root):
        try:
            texts[f] = (Path(root) / f).read_text()
        except (OSError, UnicodeDecodeError):
            continue
        for target in ts_inputs.loaded_files(root, f, texts[f]):
            importers.setdefault(target, []).append(f)
    out, seen, layer = [], {rel}, [rel]
    for _ in range(MAX_DEPTH):
        layer = [f for x in layer for f in importers.get(x, []) if not (f in seen or seen.add(f))]
        out += sorted((f for f in layer if TEST_FILE.search(f) and (NODE_TEST.search(texts[f]) or js_tests.runner_of(root, f, texts[f]))),
                      key=rank)
        if not layer or len(out) >= limit:
            break
    return out[:limit]


def _cases(report: Path, file: str) -> dict[str, dict]:
    out: dict = {}

    def walk(node, path):
        for c in node:
            if c.tag == "testsuite":
                walk(c, [*path, c.get("name") or ""])
            elif c.tag == "testcase":
                bad = c.find("failure")
                bad = bad if bad is not None else c.find("error")
                outcome = "failed" if bad is not None else "skipped" if c.find("skipped") is not None else "passed"
                name = f"{file}::{' > '.join([*path, c.get('name') or ''])}"
                if out.get(name, {}).get("outcome") != "failed":  # two tests of one name: one failure fails it
                    out[name] = {"outcome": outcome, "message": (bad.get("message") or "") if bad is not None else ""}
    try:
        walk(ET.parse(report).getroot(), [])
    except (ET.ParseError, OSError):
        pass
    return out


def run_file(cfg, tree: str, file: str, timeout: float, held: js_tests.Copies) -> dict | None:
    """{"cases": {id: {outcome, message}}, "load_error": text} for one test file, or None (no such file in this tree, no
    Node, timeout)."""
    try:
        text = (Path(tree) / file).read_text()
    except (OSError, UnicodeDecodeError):
        return None
    if not NODE_TEST.search(text):
        found = js_tests.runner_of(tree, file, text)
        return js_tests.run_file(cfg, tree, file, *found, timeout, held) if found else None
    binary = node_diff.node()
    if not binary or timeout <= 0:
        return None
    tree = os.path.realpath(tree)
    with scratch.current(cfg, tree) as cwd, tempfile.TemporaryDirectory(prefix="lg-node-test-") as tmp:
        report = Path(tmp) / "junit.xml"
        cmd = [binary, "--no-warnings", "--import", REGISTER.as_uri(), "--test-reporter=junit",
               f"--test-reporter-destination={report}", str(Path(tree) / file)]
        writable = [tempfile.gettempdir(), tmp] + ([cwd.path] if cwd.strategy != "off" else [])
        cmd = node_diff._sandboxed(cmd, binary, writable, [str(cfg.root), tree],
                                   str(cfg.behavioral_diff.get("os_sandbox", "auto")))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "npm_"))}
        env.update({"TZ": "UTC", "LANG": "C", "LC_ALL": "C",
                    "LG_TEST_LOADER": json.dumps({"root": tree, "aliases": ts_config.aliases(tree)})})
        try:
            res = os_sandbox.run(cmd, timeout, cwd=cwd.path, env=env, capture_output=True, text=True)
        except (subprocess.TimeoutExpired, OSError):
            return None
        cases = _cases(report, file)
        error = ""
        if res.returncode and not cases:
            lines = [x.strip() for x in (res.stderr or "").splitlines() if x.strip()]
            error = next((x for x in lines if re.match(r"\w*Error\b", x)), lines[-1] if lines else f"exit {res.returncode}")
        return {"cases": cases, "load_error": error}


def run_recorded(cfg, tree: str, files: list[str], timeout: float, held: js_tests.Copies, out: str) -> str:
    """Run the files on this tree's copy with the recorder of runner/js_live.py, one process per tool (node:test: per file).
    "ended", "cut" (some file ran out of time) or "" (nothing ran)."""
    end = time.monotonic() + timeout
    groups: dict = {}
    done = []
    for f in files:
        try:
            text = (Path(tree) / f).read_text()
        except (OSError, UnicodeDecodeError):
            continue
        found = ("node", f) if NODE_TEST.search(text) else js_tests.runner_of(tree, f, text)
        if found:
            groups.setdefault(found, []).append(f)
    copy, binary = held.get(tree), node_diff.node()
    if copy is None or not binary:
        return ""
    for (tool, home), group in groups.items():
        left = end - time.monotonic()
        if left <= 0:
            done.append("cut")
            break
        if tool != "node":
            done.append(js_tests.record(cfg, tree, group, tool, home, left, held, out))
            continue
        cmd = node_diff._sandboxed([binary, "--no-warnings", "--import", REGISTER.as_uri(), os.path.join(copy, home)], binary,
                                   [tempfile.gettempdir(), copy], [str(cfg.root), os.path.realpath(tree)],
                                   str(cfg.behavioral_diff.get("os_sandbox", "auto")))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "npm_", "LG_"))}
        env.update({"TZ": "UTC", "LANG": "C", "LC_ALL": "C", "LG_LIVE_OUT": out,
                    "LG_TEST_LOADER": json.dumps({"root": copy, "aliases": ts_config.aliases(copy)})})
        try:
            os_sandbox.run(cmd, left, cwd=copy, env=env, capture_output=True)
            done.append("ended")
        except subprocess.TimeoutExpired:
            done.append("cut")
        except OSError:
            continue
    return "cut" if "cut" in done else "ended" if "ended" in done else ""


def _regressions(old: dict | None, new: dict | None) -> list[dict]:
    if not old or not new:
        return []
    out = []
    for name, before in old["cases"].items():
        after = new["cases"].get(name)
        if before["outcome"] != "passed":
            continue
        if after is not None and after["outcome"] == "failed":
            out.append({"nodeid": name, "message": after["message"]})
        elif after is None and new["load_error"]:
            out.append({"nodeid": name, "message": f"the test file no longer loads: {new['load_error']}"})
    return out


def compare(cfg, baseline_root: str, work_root: str, files: list[str], cache: dict, timeout: float):
    """(regressions, cache, new results by test id). A regression passed on the baseline and failed twice on the edited
    code. Baseline results are kept in `cache` under "node:<file>" for the session."""
    end = time.monotonic() + timeout

    def one(file):
        key = f"node:{file}"
        old = cache.get(key) or run_file(cfg, baseline_root, file, end - time.monotonic(), held)
        new = run_file(cfg, work_root, file, end - time.monotonic(), held) if old else None
        bad = _regressions(old, new)
        if bad:
            again = run_file(cfg, work_root, file, end - time.monotonic(), held)
            still = {r["nodeid"] for r in _regressions(old, again)}
            bad = [r for r in bad if r["nodeid"] in still]
        return key, old, new, bad
    regressions, results = [], {}
    with js_tests.copies(cfg) as held, cf.ThreadPoolExecutor(3) as pool:
        for key, old, new, bad in pool.map(one, files):
            if old:
                cache[key] = old
            results.update((new or {}).get("cases") or {})
            regressions += bad
    return regressions, cache, results
