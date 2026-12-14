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
import re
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
             item_timeout_s: float = ITEM_TIMEOUT_S, binary: str | None = None, source: str | None = None) -> list[dict]:
    """Runner processes on one tree. A process killed on a timeout or crashed marks its first missing input
    "timeout"/"crash"; a fresh process then runs the rest (at most MAX_RESTARTS times), else they are "not_run"."""
    out: list[dict] = []
    rest = list(items)
    for attempt in range(MAX_RESTARTS + 1):
        got = _run_once(root, file, qualname, rest, sandbox=sandbox, item_timeout_s=item_timeout_s, binary=binary,
                        source=source)
        cut = next((i for i, o in enumerate(got) if o.get("k") == "not_run"), len(got))
        out += got[:cut]
        rest = rest[cut:]
        if not rest:
            return out
    return out + [{"id": it["id"], "k": "not_run"} for it in rest]


def _run_once(root: str, file: str, qualname: str, items: list[dict], *, sandbox: str, item_timeout_s: float,
              binary: str | None, source: str | None = None) -> list[dict]:
    binary = binary or node()
    if not binary:
        return [{"id": it["id"], "k": "setup_failed", "error": "node not installed"} for it in items]
    work = tempfile.mkdtemp(prefix="lg-node-")
    try:
        out = Path(work) / "out.jsonl"
        spec = Path(work) / "spec.json"
        spec.write_text(json.dumps({"root": os.path.realpath(root), "file": file, "qualname": qualname, "out": str(out),
                                    "timeout_ms": int(item_timeout_s * 1000), "items": items,
                                    **({"source": source} if source is not None else {})}))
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
    status: str  # different | verified | untested | broken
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
    imp = [o for o in new if o.get("k") == "setup_failed" and str(o.get("error", "")).startswith("import:")]
    if new and len(imp) == len(new) and any(o.get("k") in ("return", "raise", "blocked") for o in old_a):
        return NodeResult("broken", f"the edited file no longer loads: {str(imp[0].get('error', ''))[8:300]}")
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


# ---------------------------------------------------------------- harness validation (M5 step 5)

def validate_harness(old_root: str, file: str, qualname: str, harness: str, changed_old: list[int], *,
                     samples: int | None = None, sandbox: str = "auto") -> dict:
    """The Python rules (guardlib/harness.validate) for a TS/JS harness, on the code before the edit only:
    TARGET names this target, generate exists, seeds 0-4 give the same draws and arguments twice, at least MIN_VALID of
    the samples get past the harness's own code; the report names the changed lines the samples reached."""
    from guardlib import harness as pyh
    from guardlib import recipes
    import re
    want = f"{file}::{qualname}"
    out: dict = {"valid": False, "checks": {}, "reach": {}}
    try:
        code = Path(harness).read_text()
    except OSError as exc:
        out["text"] = f"Invalid: the harness could not be read ({exc})."
        return out
    m = re.search(r"""^export\s+const\s+TARGET\s*(?::\s*string\s*)?=\s*["'`]([^"'`]+)["'`]""", code, re.M)
    if not m or m.group(1) != want:
        out["text"] = f'Invalid: TARGET must be exported as "{want}" (found {m.group(1) if m else None!r}).'
        return out
    if not re.search(r"^export\s+(async\s+)?function\s+generate\s*\(|^export\s+const\s+generate\s*=", code, re.M):
        out["text"] = "Invalid: the harness exports no generate(rng) function."
        return out
    det = list(range(pyh.DETERMINISM_SEEDS))
    seeds = recipes.seeds(want, samples or pyh.SAMPLES)
    items = [{"id": i, "harness": harness, "seed": str(s)} for i, s in enumerate(det + det + seeds)]
    got = run_tree(old_root, file, qualname, items, sandbox=sandbox)
    k = len(det)
    first, second, rest = got[:k], got[k:2 * k], got[2 * k:]
    harness_err = [o for o in got if o.get("k") == "setup_failed" and str(o.get("error", "")).startswith("harness")]
    if got and all(o.get("k") == "setup_failed" for o in got):
        out["text"] = f"Invalid: every sample failed before the call: {str(got[0].get('error', ''))[:400]}."
        return out
    det_bad = [i for i, (x, y) in enumerate(zip(first, second))
               if (x.get("recipe"), x.get("args_canon")) != (y.get("recipe"), y.get("args_canon"))]
    out["checks"]["deterministic"] = not det_bad
    ok = [o for o in rest if o.get("k") not in ("setup_failed", "crash", "not_run")]
    rate = len(ok) / len(rest) if rest else 0.0
    out["checks"]["valid_rate"] = round(rate, 3)
    lines = {ln for o in ok for ln in o.get("lines", [])}
    reached = sorted(set(changed_old) & lines)
    unreached = sorted(set(changed_old) - lines)
    out["reach"] = {"reached": reached, "unreached": unreached}
    text = []
    if det_bad:
        text.append(f"Invalid: generate is not deterministic: seed {det[det_bad[0]]} gave different draws or arguments "
                    "on two runs (draw only from rng).")
    if rate < pyh.MIN_VALID:
        ex = next((str(o.get("error", "")) for o in rest if o in harness_err), "")
        text.append(f"Invalid: only {len(ok)} of {len(rest)} samples got past the harness's own code (at least "
                    f"{int(pyh.MIN_VALID * 100)}% needed); for example: {ex[:300]}")
    out["valid"] = not det_bad and rate >= pyh.MIN_VALID
    kinds: dict = {}
    for o in ok:
        kinds[o["k"]] = kinds.get(o["k"], 0) + 1
    text.append(f"{'Valid: ' if out['valid'] else ''}{len(ok)} of {len(rest)} samples ran on the code before the edit "
                f"({', '.join(f'{v} {k}' for k, v in sorted(kinds.items()))}); changed lines reached: "
                f"{reached or 'none'}; not reached: {unreached or 'none'}.")
    out["text"] = " ".join(text)
    return out


# ---------------------------------------------------------------- planted bugs (M5 step 6, text level)
# Until the TS parser lands (D1), operators are swapped on the changed lines' text, outside strings, template literals,
# regex-looking spans and comments. Each mutant keeps every line number. At most MUTANTS_K, spread over the lines.

MUTANTS_K = 8  # (guess) as the plan
_SWAPS = [("===", "!=="), ("!==", "==="), ("<=", "<"), (">=", ">"), ("&&", "||"), ("||", "&&"), ("??", "||"),
          ("<", "<="), (">", ">="), ("+", "-"), ("-", "+"), ("*", "/"), ("/", "*"), ("%", "*")]
_TOKEN = re.compile(r"===|!==|<=|>=|&&|\|\||\?\?|=>|\+\+|--|\+=|-=|\*=|/=|[<>+\-*/%]|\btrue\b|\bfalse\b|"
                    r"\b\d+(?:\.\d+)?\b|!(?!=)")


def _code_spans(line: str) -> list[tuple[int, int]]:
    """Parts of one line outside strings, template literals and // comments (a regex literal is not detected)."""
    spans, i, start, quote = [], 0, 0, None
    while i < len(line):
        c = line[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote, start = None, i + 1
        elif c in "\"'`":
            spans.append((start, i))
            quote = c
        elif line.startswith("//", i) or line.startswith("/*", i):
            spans.append((start, i))
            return [s for s in spans if s[1] > s[0]]
        i += 1
    if not quote:
        spans.append((start, len(line)))
    return [s for s in spans if s[1] > s[0]]


def mutants(source: str, lines: list[int], k: int = MUTANTS_K) -> list[dict]:
    """[{"line", "col", "from", "to", "source"}]: one operator swap each, round-robin over the changed lines."""
    text_lines = source.split("\n")
    per_line: list[list[dict]] = []
    for ln in sorted(set(lines)):
        if not 1 <= ln <= len(text_lines):
            continue
        line = text_lines[ln - 1]
        found = []
        for a, b in _code_spans(line):
            for m in _TOKEN.finditer(line, a, b):
                tok, to = m.group(0), None
                if tok in ("=>", "++", "--", "+=", "-=", "*=", "/="):
                    continue
                if tok == "true":
                    to = "false"
                elif tok == "false":
                    to = "true"
                elif tok == "!":
                    to = ""
                elif tok[0].isdigit():
                    to = str(int(tok) + 1) if tok.isdigit() else None
                else:
                    to = dict(_SWAPS).get(tok)
                if to is None:
                    continue
                new_line = line[:m.start()] + to + line[m.end():]
                src = "\n".join(text_lines[:ln - 1] + [new_line] + text_lines[ln:])
                found.append({"line": ln, "col": m.start() + 1, "from": tok, "to": to, "source": src})
        if found:
            per_line.append(found)
    out: list[dict] = []
    while len(out) < k and any(per_line):
        for group in per_line:
            if group and len(out) < k:
                out.append(group.pop(0))
    return out


def mutant_score(old_root: str, file: str, qualname: str, items: list[dict], old_outcomes: list[dict],
                 changed_old: list[int], *, k: int = MUTANTS_K, sandbox: str = "auto",
                 item_timeout_s: float = ITEM_TIMEOUT_S) -> dict:
    """{"killed", "total", "survivors"}: a mutant is killed when some input whose OLD-A outcome was a return or a raise
    gets another outcome on it (a planted bug that throws, hangs or changes a value counts)."""
    source = (Path(old_root) / file).read_text()
    plan = mutants(source, changed_old, k)
    usable = [i for i, o in enumerate(old_outcomes) if o.get("k") in ("return", "raise")]
    if not plan or not usable:
        return {"killed": 0, "total": len(plan), "survivors": []}
    sub = [items[i] for i in usable]
    base = [comparable(old_outcomes[i]) for i in usable]

    def one(m):
        got = run_tree(old_root, file, qualname, sub, sandbox=sandbox, item_timeout_s=item_timeout_s, source=m["source"])
        return any(comparable(g) != b for g, b in zip(got, base))

    with ThreadPoolExecutor(4) as pool:
        kills = list(pool.map(one, plan))
    survivors = [{k2: m[k2] for k2 in ("line", "col", "from", "to")} for m, dead in zip(plan, kills) if not dead]
    return {"killed": sum(kills), "total": len(plan), "survivors": survivors}
