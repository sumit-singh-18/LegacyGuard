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
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from runner import lg_codec, os_sandbox, ts_config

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


MAX_RESTARTS = 5
AFTER_TIMEOUT_S = 1.0  # (guess) per input once one input of the same function has timed out
CHECK_S = 60.0  # (as the Python check's timeout_s) all functions of one check together


def run_tree(root: str, file: str, qualname: str, items: list[dict], *, sandbox: str = "auto",
             item_timeout_s: float = ITEM_TIMEOUT_S, binary: str | None = None, source: str | None = None,
             gate_file: str | None = None, restarts: int = MAX_RESTARTS, deadline: float | None = None) -> list[dict]:
    """Runner processes on one tree. An input that loops for ever is marked "timeout" by the runner's watchdog, which
    ends the process (a crash marks the first missing input "crash"); a fresh process then runs the rest (at most
    `restarts` times and until `deadline`, time.monotonic()), else they are "not_run"."""
    out: list[dict] = []
    rest = list(items)
    for attempt in range(restarts + 1):
        if deadline is not None and deadline - time.monotonic() < 0.5:
            break
        got = _run_once(root, file, qualname, rest, sandbox=sandbox, item_timeout_s=item_timeout_s, binary=binary,
                        source=source, gate_file=gate_file, deadline=deadline)
        if any(o.get("k") == "timeout" for o in got):
            item_timeout_s = min(item_timeout_s, AFTER_TIMEOUT_S)
        cut = next((i for i, o in enumerate(got) if o.get("k") == "not_run"), len(got))
        out += got[:cut]
        rest = rest[cut:]
        if not rest:
            return out
    return out + [{"id": it["id"], "k": "not_run"} for it in rest]


def _run_once(root: str, file: str, qualname: str, items: list[dict], *, sandbox: str, item_timeout_s: float,
              binary: str | None, source: str | None = None, gate_file: str | None = None,
              deadline: float | None = None) -> list[dict]:
    binary = binary or node()
    if not binary:
        return [{"id": it["id"], "k": "setup_failed", "error": "node not installed"} for it in items]
    work = tempfile.mkdtemp(prefix="lg-node-")
    try:
        out = Path(work) / "out.jsonl"
        spec = Path(work) / "spec.json"
        spec.write_text(json.dumps({"root": os.path.realpath(root), "file": file, "qualname": qualname, "out": str(out),
                                    "timeout_ms": int(item_timeout_s * 1000), "items": items,
                                    "aliases": ts_config.aliases(os.path.realpath(root)),
                                    **({"source": source} if source is not None else {}),
                                    **({"gate_file": gate_file} if gate_file and gate_file != file else {})}))
        cmd = _sandboxed([binary, "--no-warnings", str(RUNNER), str(spec)], binary, [work], [root], sandbox)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "npm_"))}
        env.update({"TZ": "UTC", "LANG": "C", "LC_ALL": "C"})
        err = ""
        try:
            limit = STARTUP_S + item_timeout_s * max(1, len(items))
            if deadline is not None:
                limit = min(limit, max(0.5, deadline - time.monotonic()))
            res = os_sandbox.run(cmd, timeout=limit, cwd=work, env=env,
                                 capture_output=True, text=True)
            if res.returncode:
                err = ((res.stderr or "").strip().splitlines() or [f"exit {res.returncode}"])[-1]
        except subprocess.TimeoutExpired:
            err = "timeout"
        got = {}
        state = os.path.join(".legacyguard", "baseline")  # the baseline tree: the project it belongs to is masked too
        trees = [root] + ([root[:-len(state)]] if root.rstrip(os.sep).endswith(os.sep + state) else [])
        if out.exists():
            for line in out.read_text().splitlines():
                try:
                    o = json.loads(line)
                    got[o["id"]] = lg_codec.mask_folders(o, trees, [work])
                except (ValueError, KeyError):
                    continue
        outcomes, missing = [], any(o.get("error") == "timeout" for o in got.values())  # the watchdog ended the process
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
    differences: list = field(default_factory=list)
    outcomes: dict = field(default_factory=dict)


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
    compared, noisy, blocked, diffs = [], 0, {}, []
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
            diffs.append({"input": it, "old": comparable(a), "new": comparable(n), "recipe": n.get("recipe"),
                          "args_canon": a.get("args_canon")})
        compared.append((a, n))
    reached_old = sorted({ln for a, _ in compared for ln in a.get("lines", [])} & set(changed_old))
    reached_new = sorted({ln for _, n in compared for ln in n.get("lines", [])} & set(changed_new))
    miss_old = sorted(set(changed_old) - set(reached_old))
    miss_new = sorted(set(changed_new) - set(reached_new))
    if diffs:
        # shown first: a call the repository really makes, else the shortest input
        diffs.sort(key=lambda d: (d["input"].get("source") not in ("literal", "table"), len(json.dumps(d["input"].get("args") or []))))
        d = diffs[0]
        it = d["input"]
        what = it.get("args") if "args" in it else f"harness seed {it.get('seed')}"
        return NodeResult("different", f"{qualname}({json.dumps(what)[1:-1] if isinstance(what, list) else what}): "
                          f"old {_show(d['old'])}, new {_show(d['new'])}", d, len(compared), noisy=noisy, blocked=blocked,
                          differences=diffs, reached_old=reached_old, reached_new=reached_new,
                          unreached={"old": miss_old, "new": miss_new})
    res = NodeResult("untested", compared=len(compared), reached_old=reached_old, reached_new=reached_new,
                     unreached={"old": miss_old, "new": miss_new}, noisy=noisy, blocked=blocked)
    if not compared:
        if blocked:
            res.reason = "needs " + ", ".join(f"{k} ({v})" for k, v in sorted(blocked.items()))
        elif noisy:
            res.reason = f"non-deterministic: old code disagreed with itself on {noisy} of {len(items)} inputs"
        else:
            errors = Counter(str(o.get("error") or o.get("k")) for o in [*old_a, *new] if o.get("k") in ("setup_failed", "timeout", "crash"))
            why = errors.most_common(1)[0][0].replace("\n", " ")[:200] if errors else "set-up failed or timed out"
            res.reason = f"no input could be run ({why})"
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
          changed_new: list[int], *, sandbox: str = "auto", item_timeout_s: float = ITEM_TIMEOUT_S,
          gate_file: str | None = None, deadline: float | None = None) -> NodeResult:
    """OLD-A, OLD-B and NEW in parallel, then compare. `gate_file`: the file the changed lines are in, when it is not
    the target's (a caller of an edited function)."""
    with ThreadPoolExecutor(3) as pool:
        futs = [pool.submit(run_tree, root, file, qualname, items, sandbox=sandbox, item_timeout_s=item_timeout_s,
                            gate_file=gate_file, deadline=deadline)
                for root in (old_root, old_root, new_root)]
        old_a, old_b, new = (f.result() for f in futs)
    res = compare(old_a, old_b, new, items, changed_old, changed_new, qualname)
    res.outcomes = {"old_a": old_a, "old_b": old_b, "new": new}
    return res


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
                 item_timeout_s: float = AFTER_TIMEOUT_S, plan: list | None = None, deadline: float | None = None) -> dict:
    """{"killed", "total", "survivors"}: a mutant is killed when some input whose OLD-A outcome was a return or a raise
    gets another outcome on it (a planted bug that throws, hangs or changes a value counts)."""
    if plan is None:
        source = (Path(old_root) / file).read_text()
        plan = mutants(source, changed_old, k)
    usable = [i for i, o in enumerate(old_outcomes) if o.get("k") in ("return", "raise")]
    if not plan or not usable:
        return {"killed": 0, "total": len(plan), "survivors": []}
    sub = [items[i] for i in usable]
    base = [comparable(old_outcomes[i]) for i in usable]

    def one(m):
        got = run_tree(old_root, file, qualname, sub, sandbox=sandbox, item_timeout_s=item_timeout_s, source=m["source"],
                       restarts=0, deadline=deadline)
        if got and got[0].get("k") == "not_run":
            return None  # out of time: not a verdict
        return any(comparable(g) != b for g, b in zip(got, base))

    with ThreadPoolExecutor(4) as pool:
        kills = list(pool.map(one, plan))
    survivors = [{k2: m[k2] for k2 in ("line", "col", "from", "to")} for m, dead in zip(plan, kills) if dead is False]
    return {"killed": sum(bool(x) for x in kills), "total": sum(x is not None for x in kills), "survivors": survivors}


# ---------------------------------------------------------------- the check for the hooks (M5 step 4)

def js_display(c, depth: int = 0) -> str:
    """A canonical value written as JS-like text for counterexamples."""
    if not isinstance(c, dict):
        return json.dumps(c)
    t, v = c.get("t"), c.get("v")
    if depth > 4:
        return "..."
    if t == "v":
        return json.dumps(v) if v is not None else "null"
    if t == "undefined":
        return "undefined"
    if t == "float":
        return {"nan": "NaN", "inf": "Infinity", "-inf": "-Infinity", "-0.0": "-0"}.get(v, v)
    if t == "bigint":
        return f"{v}n"
    if t == "list":
        return "[" + ", ".join(js_display(x, depth + 1) for x in v) + "]"
    if t == "dict":
        return "{" + ", ".join(f"{js_display(k, depth + 1)}: {js_display(x, depth + 1)}" for k, x in v) + "}"
    if t == "set":
        return "Set{" + ", ".join(js_display(x, depth + 1) for x in v) + "}"
    if t == "obj":
        return f"{c.get('cls')} " + js_display(c.get("state"), depth + 1)
    if t == "js_date":
        return f"Date({v})"
    if t == "error":
        return f"{c.get('cls')}({json.dumps(v)})"
    if t in ("callable", "class"):
        return f"<{t} {v}>"
    return json.dumps(v) if v is not None else t


def _outcome_text(o: dict) -> str:
    if o.get("k") == "return":
        out = f"returns {js_display(o.get('v'))}"
    elif o.get("k") == "raise":
        out = f"throws {o.get('type')}: {o.get('v')}"
    else:
        out = str(o.get("k"))
    st = o.get("state") or {}
    if st.get("self"):
        out += f", then this = {js_display(st['self'])}"
    if o.get("then"):
        out += f" and calling it {_outcome_text(o['then'])}"
    return out


def input_text(a, depth: int = 0) -> str:
    """An input as built by runner.ts_inputs (plain JSON plus "undefined" and "new" tags) written as JS."""
    if depth > 4:
        return "..."
    if isinstance(a, dict):
        if a.get("t") == "undefined":
            return "undefined"
        if a.get("t") == "new":
            return f"new {a.get('cls')}({', '.join(input_text(x, depth + 1) for x in a.get('args') or [])})"
        if a.get("t") == "js_date":
            return f"new Date({json.dumps(a.get('v'))})"
        if a.get("t") in ("js_map", "js_set"):
            return f"new {a['t'][3:].capitalize()}({input_text(a.get('v') or [], depth + 1)})"
        if a.get("t") in ("bigint", "float", "v"):
            return js_display(a)
        return "{" + ", ".join(f"{json.dumps(k)}: {input_text(v, depth + 1)}" for k, v in a.items()) + "}"
    if isinstance(a, list):
        return "[" + ", ".join(input_text(x, depth + 1) for x in a) + "]"
    return json.dumps(a)


def call_text(t, item: dict, args_canon=None) -> str:
    name = t.qualname.rsplit(".", 1)[-1]
    if item.get("harness"):
        return f"{name}(...{js_display(args_canon) if args_canon else '?'}) [harness, seed {item.get('seed')}]"
    args = ", ".join(input_text(a) for a in item.get("args") or [])
    recv = ""
    if name == "constructor":
        return f"new {t.qualname.split('.')[0]}({args})"
    if "construct" in item:
        recv = f"new {t.qualname.split('.')[0]}({', '.join(input_text(a) for a in item['construct'])})."
    return f"{recv}{name}({args})"


def _read(root: str, rel: str) -> str | None:
    try:
        return (Path(root) / rel).read_text()
    except (OSError, UnicodeDecodeError):
        return None


def run_targets(cfg, baseline_root: str, work_root: str, targets: list) -> list:
    """The TS/JS part of runner.diff.run: one Result per target, same statuses and fields the ledger, notes and wakes
    read. Inputs: stored TS harnesses, then runner.ts_inputs (literal calls, annotation grid)."""
    from runner import diff as differ, ts_inputs
    import lang
    bd = cfg.behavioral_diff
    sandbox = str(bd.get("os_sandbox", "auto"))
    k = int(bd.get("mutants", MUTANTS_K))
    support = typescript_support()
    total_s = min(CHECK_S, float(bd.get("timeout_s", CHECK_S)))
    deadline = time.monotonic() + total_s
    out = []
    for t in targets[: differ.MAX_FUNCTIONS]:
        r = differ.Result(t.file, t.qualname, differ.UNTESTED, t.code_hash)
        r.via, r.via_file, r.callees = t.via, t.via_file, list(t.callees)
        out.append(r)
        if not node():
            r.reason = "Node.js is not installed, so TypeScript/JavaScript code cannot be run"
            continue
        if t.file.endswith((".ts", ".mts", ".cts", ".tsx")) and support not in ("strip", "transform"):
            r.reason = "the installed Node.js is too old to run TypeScript (needs 22.18 or later)"
            continue
        if t.file.endswith((".tsx", ".jsx")):
            r.reason = "JSX files are not run yet"
            continue
        if t.kind not in ("function", "method"):
            r.reason = "only functions and methods are run"
            continue
        if deadline - time.monotonic() < 1:
            r.reason = f"not run: the check's {total_s:.0f} s limit was used by the functions before it"
            continue
        try:
            items = stored_harness_items(cfg, t) + ts_inputs.build(baseline_root, t, _read(work_root, t.file))
        except Exception as exc:  # noqa: BLE001 - fail open with a reason
            items, r.reason = [], f"inputs could not be built ({type(exc).__name__})"
        for i, it in enumerate(items):
            it["id"] = i
        if not items:
            r.reason = r.reason or differ.NO_INPUTS_REASON
            continue
        # A caller (t.via) is judged on the edited function's changed lines, in that function's file.
        og, ng = (t.callee_old_gate, t.callee_new_gate) if t.via else (t.old_gate, t.new_gate)
        old_lines = [ln for a, b in og for ln in range(a, b + 1)]
        new_lines = [ln for a, b in ng for ln in range(a, b + 1)]
        res = check(baseline_root, work_root, t.file, t.qualname, items, old_lines, new_lines, sandbox=sandbox,
                    gate_file=t.callee_file if t.via else None, deadline=deadline)
        r.inputs_tried = len(items)
        r.inputs_compared = res.compared
        r.dropped_nondeterministic = res.noisy
        r.statements_total = len(old_lines) + len(new_lines)
        r.statements_reached = len(res.reached_old) + len(res.reached_new)
        r.inputs_completed = sum(1 for o in res.outcomes.get("new", []) if o.get("k") == "return")
        if res.status == "different":
            r.status = differ.DIFFERENT
            for d in res.differences:
                it = d["input"]
                r.differences.append({"call": call_text(t, it, d.get("args_canon")), "before": _outcome_text(d["old"]),
                                      "after": _outcome_text(d["new"]),
                                      "source": "harness" if it.get("harness") else it.get("source", "grid"),
                                      "before_raw": d["old"], "after_raw": d["new"], "special": False, "noise": False,
                                      "state": (d["old"].get("state") != d["new"].get("state")), "args": [],
                                      "has_self": "construct" in it,
                                      **({"recipe": d["recipe"]} if d.get("recipe") else {})})
            if t.via and r.statements_total and not r.statements_reached:
                r.unreached_note = (f"The inputs never ran the changed statements of {differ.callee_names(t.callees)} "
                                    f"(reached 0 of {r.statements_total}), so this difference may come from elsewhere: an "
                                    "earlier edit this session, another function, or non-determinism")
            continue
        if res.status == "broken":
            r.status, r.reason = differ.BROKEN, res.reason
            continue
        r.reason = res.reason
        if res.status == "untested":
            missed = [[ln, ln] for ln in res.unreached.get("old", [])]
            if missed and t.source and not t.via:
                try:
                    chains = lang.for_path(t.file).guard_chain(t.source, t.source_start, missed)
                    r.unreached_ranges = missed
                    r.unreached_chains = [c["text"] for c in chains]
                    r.reason += "; " + " ".join(c["text"] for c in chains[:2])
                except Exception:  # noqa: BLE001 - the reason goes out without chains
                    pass
            if res.blocked and not res.compared:
                kind = sorted(res.blocked)[0]
                r.reason = differ.BLOCK_REASON.get(kind, res.reason)
            continue
        r.status = differ.DONE
        if k and old_lines and not t.via:
            try:
                src = (Path(baseline_root) / t.file).read_text()
                plan = lang.for_path(t.file).mutants(t.source, t.source_start, t.old_gate, k, module_source=src)
                score = mutant_score(baseline_root, t.file, t.qualname, items, res.outcomes["old_a"], old_lines,
                                     sandbox=sandbox, plan=plan, deadline=deadline)
                r.mutants_total, r.mutants_killed = score["total"], score["killed"]
                r.mutants_survived = [f"line {m['line']}: {m['from']} -> {m['to'] or '(removed)'}"
                                      for m in score["survivors"]]
            except Exception:  # noqa: BLE001 - no confidence score, the result stands
                pass
    return out


# ---------------------------------------------------------------- stored TS harnesses (M5 step 5)
# Storage, caps and replacement rules are guardlib.harness's (paths() puts TS harnesses under harnesses/ts/).

def stored_harness_items(cfg, t) -> list[dict]:
    """Seeded items for a stored, valid TS harness tied to the old code's hash."""
    from guardlib import harness as pyh, recipes
    if not pyh.enabled(cfg):
        return []
    p, _ = pyh.paths(cfg, t.file, t.qualname)
    meta = pyh.load_meta(cfg, t.file, t.qualname)
    if not p.is_file() or not meta.get("valid") or meta.get("old_hash") != pyh.old_hash(t):
        return []
    n = int(pyh.settings(cfg).get("samples", pyh.SAMPLES))
    return [{"harness": str(p), "seed": str(s), "source": "harness"}
            for s in recipes.seeds(f"{t.file}::{t.qualname}", n)]
