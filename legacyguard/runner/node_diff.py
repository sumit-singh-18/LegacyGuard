"""M5 step 4 (plan docs/research/2026-12-13-m5-plan.md): the guard side of a TS/JS behavioural check for one target.

Runs legacyguard/runners/node/runner.mjs three times (OLD-A, OLD-B, NEW) in parallel, each in its own temp folder and
process group, under the OS sandbox when one starts with Node (no network, writes only to its temp folder, the tree
read-only), then compares the outcomes with the same rules as the Python check:
- an input where OLD-A and OLD-B disagree is noise and not compared;
- an input blocked (file write, network, subprocess) or not set up in any run is not compared;
- an input whose OLD and NEW outcomes differ makes the target DIFFERENT, with a counterexample;
- otherwise VERIFIED only when every changed line ran: old-tree lines in OLD-A, new-tree lines in NEW, on compared
  inputs only; else UNTESTED with the reach (or the reason nothing was compared).

The guard does not parse TS/JS here: the caller gives the target, the changed lines and the inputs (the TS adapter,
step 2, will). Standard library only."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from runner import os_sandbox

RUNNER = Path(__file__).resolve().parents[1] / "runners" / "node" / "runner.mjs"
ITEM_TIMEOUT_S = 5.0  # per input, as the Python worker
STARTUP_S = 10.0  # Node start, loader, imports (guess)
COMPARED_KEYS = ("k", "v", "type", "then", "state")
_PROBED: dict[str, bool] = {}


def node() -> str | None:
    return shutil.which("node")


def typescript_support(binary: str | None = None) -> str:
    """'strip', 'transform' or '' (Node too old for TypeScript files)."""
    binary = binary or node()
    if not binary:
        return ""
    try:
        res = subprocess.run([binary, "-p", "process.features.typescript || ''"], capture_output=True, text=True,
                             timeout=20)
        return res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _sandboxed(cmd: list[str], binary: str, writable: list[str], readonly: list[str], mode: str) -> list[str]:
    name, build = os_sandbox._builder()
    if mode == "off" or build is None:
        return cmd
    if binary not in _PROBED:
        tmp = tempfile.gettempdir()
        try:
            res = os_sandbox.run(build([binary, "-e", ""], [tmp], []), timeout=20, capture_output=True)
            _PROBED[binary] = res.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _PROBED[binary] = False
    if not _PROBED[binary]:
        return cmd
    return build(cmd, [p for p in writable if os.path.exists(p)], [p for p in readonly if os.path.exists(p)], False)


MAX_RESTARTS = 3


def run_tree(root: str, file: str, qualname: str, items: list[dict], *, sandbox: str = "auto",
             item_timeout_s: float = ITEM_TIMEOUT_S, binary: str | None = None) -> list[dict]:
    """Runner processes on one tree. A process killed on a timeout or crashed marks its first missing input
    "timeout"/"crash"; a fresh process then runs the rest (at most MAX_RESTARTS times), else they are "not_run"."""
    out: list[dict] = []
    rest = list(items)
    for attempt in range(MAX_RESTARTS + 1):
        got = _run_once(root, file, qualname, rest, sandbox=sandbox, item_timeout_s=item_timeout_s, binary=binary)
        cut = next((i for i, o in enumerate(got) if o.get("k") == "not_run"), len(got))
        out += got[:cut]
        rest = rest[cut:]
        if not rest:
            return out
    return out + [{"id": it["id"], "k": "not_run"} for it in rest]


def _run_once(root: str, file: str, qualname: str, items: list[dict], *, sandbox: str, item_timeout_s: float,
              binary: str | None) -> list[dict]:
    binary = binary or node()
    if not binary:
        return [{"id": it["id"], "k": "setup_failed", "error": "node not installed"} for it in items]
    work = tempfile.mkdtemp(prefix="lg-node-")
    try:
        out = Path(work) / "out.jsonl"
        spec = Path(work) / "spec.json"
        spec.write_text(json.dumps({"root": os.path.realpath(root), "file": file, "qualname": qualname, "out": str(out),
                                    "timeout_ms": int(item_timeout_s * 1000), "items": items}))
        cmd = _sandboxed([binary, "--no-warnings", str(RUNNER), str(spec)], binary, [work], [root], sandbox)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "npm_"))}
        env.update({"TZ": "UTC", "LANG": "C", "LC_ALL": "C"})
        err = ""
        try:
            res = os_sandbox.run(cmd, timeout=STARTUP_S + item_timeout_s * max(1, len(items)), cwd=work, env=env,
                                 capture_output=True, text=True)
            if res.returncode:
                err = ((res.stderr or "").strip().splitlines() or [f"exit {res.returncode}"])[-1]
        except subprocess.TimeoutExpired:
            err = "timeout"
        got = {}
        if out.exists():
            for line in out.read_text().splitlines():
                try:
                    o = json.loads(line)
                    got[o["id"]] = o
                except (ValueError, KeyError):
                    continue
        outcomes, missing = [], False
        for it in items:
            if it["id"] in got:
                outcomes.append(got[it["id"]])
            elif not missing:
                missing = True
                outcomes.append({"id": it["id"], "k": "timeout" if err == "timeout" else "crash",
                                 "error": err})
            else:
                outcomes.append({"id": it["id"], "k": "not_run"})
        return outcomes
    finally:
        shutil.rmtree(work, ignore_errors=True)


@dataclass
class NodeResult:
    status: str  # different | verified | untested
    reason: str = ""
    counterexample: dict | None = None
    compared: int = 0
    reached_old: list = field(default_factory=list)
    reached_new: list = field(default_factory=list)
    unreached: dict = field(default_factory=dict)
    noisy: int = 0
    blocked: dict = field(default_factory=dict)


def comparable(o: dict) -> dict:
    return {k: o.get(k) for k in COMPARED_KEYS if k in o}


def _show(o: dict) -> str:
    if o.get("k") == "return":
        return f"returns {json.dumps(o.get('v'))}"
    if o.get("k") == "raise":
        return f"throws {o.get('type')}: {o.get('v')}"
    return o.get("k", "?")


def compare(old_a: list[dict], old_b: list[dict], new: list[dict], items: list[dict], changed_old: list[int],
            changed_new: list[int], qualname: str = "target") -> NodeResult:
    compared, noisy, blocked = [], 0, {}
    for it, a, b, n in zip(items, old_a, old_b, new):
        kinds = {a.get("k"), b.get("k"), n.get("k")}
        if kinds & {"setup_failed", "timeout", "crash", "not_run"}:
            continue
        if "blocked" in kinds:
            for o in (a, b, n):
                for kind in o.get("blocks") or []:
                    blocked[kind] = blocked.get(kind, 0) + 1
            continue
        if comparable(a) != comparable(b):
            noisy += 1
            continue
        if comparable(a) != comparable(n):
            ce = {"input": it, "old": comparable(a), "new": comparable(n), "recipe": n.get("recipe")}
            what = it.get("args") if "args" in it else f"harness seed {it.get('seed')}"
            return NodeResult("different", f"{qualname}({json.dumps(what)[1:-1] if isinstance(what, list) else what}): "
                              f"old {_show(a)}, new {_show(n)}", ce, len(compared) + 1, noisy=noisy, blocked=blocked)
        compared.append((a, n))
    reached_old = sorted({ln for a, _ in compared for ln in a.get("lines", [])} & set(changed_old))
    reached_new = sorted({ln for _, n in compared for ln in n.get("lines", [])} & set(changed_new))
    miss_old = sorted(set(changed_old) - set(reached_old))
    miss_new = sorted(set(changed_new) - set(reached_new))
    res = NodeResult("untested", compared=len(compared), reached_old=reached_old, reached_new=reached_new,
                     unreached={"old": miss_old, "new": miss_new}, noisy=noisy, blocked=blocked)
    if not compared:
        if blocked:
            res.reason = "needs " + ", ".join(f"{k} ({v})" for k, v in sorted(blocked.items()))
        elif noisy:
            res.reason = f"non-deterministic: old code disagreed with itself on {noisy} of {len(items)} inputs"
        else:
            res.reason = "no input could be run (set-up failed or timed out)"
        return res
    total = len(changed_old) + len(changed_new)
    if miss_old or miss_new:
        where = [f"new line {ln}" for ln in miss_new] + [f"old line {ln}" for ln in miss_old]
        res.reason = (f"inputs reached {total - len(miss_old) - len(miss_new)} of {total} changed lines; "
                      f"{', '.join(where[:4])} never ran")
        return res
    res.status = "verified"
    res.reason = f"no difference on {len(compared)} inputs; every changed line ran"
    return res


def check(old_root: str, new_root: str, file: str, qualname: str, items: list[dict], changed_old: list[int],
          changed_new: list[int], *, sandbox: str = "auto", item_timeout_s: float = ITEM_TIMEOUT_S) -> NodeResult:
    """OLD-A, OLD-B and NEW in parallel, then compare."""
    with ThreadPoolExecutor(3) as pool:
        futs = [pool.submit(run_tree, root, file, qualname, items, sandbox=sandbox, item_timeout_s=item_timeout_s)
                for root in (old_root, old_root, new_root)]
        old_a, old_b, new = (f.result() for f in futs)
    return compare(old_a, old_b, new, items, changed_old, changed_new, qualname)
