"""M5 step 4 (plan docs/research/2026-12-13-m5-plan.md): the guard side of a TS/JS behavioural check for one target.

Runs legacyguard/runners/node/runner.mjs three times (OLD-A, OLD-B, NEW) in parallel, each in its own temp folder and
process group, under the OS sandbox when one starts with Node (no network, writes only to its temp folder, the tree
read-only), then compares the outcomes with the same rules as the Python check:
- an input where OLD-A and OLD-B disagree is noise and not compared;
- an input blocked (file write, network, subprocess) or not set up in any run is not compared;
- an input whose OLD and NEW outcomes differ makes the target DIFFERENT, with a counterexample;
- otherwise VERIFIED only when every changed line ran: old-tree lines in OLD-A, new-tree lines in NEW, on compared
  inputs only; else UNTESTED with the reach (or the reason nothing was compared). V8's counts are confirmed first by one
  more run in each tree with the changed lines reporting (`_really_ran`).

The caller gives the target, the changed lines and the inputs."""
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
COMPARED_KEYS = ("k", "v", "type", "ctor", "own", "then", "state")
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
             gate_file: str | None = None, restarts: int = MAX_RESTARTS, deadline: float | None = None,
             gate_source: str | None = None) -> list[dict]:
    """Runner processes on one tree. An input that loops for ever is marked "timeout" by the runner's watchdog, which
    ends the process (a crash marks the first missing input "crash"); a fresh process then runs the rest (at most
    `restarts` times and until `deadline`, time.monotonic()), else they are "not_run", as is the one the deadline cut off."""
    out: list[dict] = []
    rest = list(items)
    for attempt in range(restarts + 1):
        if deadline is not None and deadline - time.monotonic() < 0.5:
            break
        got = _run_once(root, file, qualname, rest, sandbox=sandbox, item_timeout_s=item_timeout_s, binary=binary,
                        source=source, gate_file=gate_file, deadline=deadline, gate_source=gate_source)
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
              deadline: float | None = None, gate_source: str | None = None) -> list[dict]:
    binary = binary or node()
    if not binary:
        return [{"id": it["id"], "k": "setup_failed", "error": "node not installed"} for it in items]
    work = tempfile.mkdtemp(prefix="lg-node-")
    try:
        out = Path(work) / "out.jsonl"
        spec = Path(work) / "spec.json"
        state = os.path.join(".legacyguard", "baseline")  # the baseline tree: the project it belongs to is masked too
        trees = [root] + ([root[:-len(state)]] if root.rstrip(os.sep).endswith(os.sep + state) else [])
        folders = lg_codec._folder_table(trees, [work])
        spec.write_text(json.dumps({"root": os.path.realpath(root), "file": file, "qualname": qualname, "out": str(out),
                                    "timeout_ms": int(item_timeout_s * 1000), "items": items,
                                    "folders": {"labels": folders["labels"], "text": folders["text"].pattern},
                                    "aliases": ts_config.aliases(os.path.realpath(root)),
                                    **({"source": source} if source is not None else {}),
                                    **({"gate_file": gate_file} if gate_file and gate_file != file else {}),
                                    **({"gate_source": gate_source} if gate_source is not None and gate_file and gate_file != file else {})}))
        cmd = _sandboxed([binary, "--no-warnings", str(RUNNER), str(spec)], binary, [work], [root], sandbox)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "npm_"))}
        env.update({"TZ": "UTC", "LANG": "C", "LC_ALL": "C"})
        err, cut = "", False
        try:
            limit = STARTUP_S + item_timeout_s * max(1, len(items))
            if deadline is not None and deadline - time.monotonic() < limit:
                limit, cut = max(0.5, deadline - time.monotonic()), True
            res = os_sandbox.run(cmd, timeout=limit, cwd=work, env=env,
                                 capture_output=True, text=True)
            if res.returncode:
                err = ((res.stderr or "").strip().splitlines() or [f"exit {res.returncode}"])[-1]
        except subprocess.TimeoutExpired:
            err = "not_run" if cut else "timeout"  # the check's time was used up: that says nothing about the input it was at
        got = {}
        if out.exists():
            for line in out.read_text(encoding="utf-8").split("\n"):  # not splitlines(): JSON leaves U+2028 and others as they are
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
                outcomes.append({"id": it["id"], "k": err if err in ("timeout", "not_run") else "crash", **({"error": err} if err != "not_run" else {})})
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
    overlooked: dict = field(default_factory=dict)  # runner.js_shape: {what the edit's form explains: calls}
    private: list = field(default_factory=list)     # private fields that differed in calls that were otherwise the same
    private_calls: int = 0                          # those calls: no evidence of a difference nor of its absence
    weak: tuple = (frozenset(), frozenset())        # lines (old, new) known only from V8's counts, or only roughly
    hung: list = field(default_factory=list)  # inputs on which both old runs ended and the new code did not
    stuck: int = 0        # the last so many of `hung`: the sandbox stopped the old code on them, so they make no slowdown
    revived: int = 0      # inputs on which only the new code ended
    cut_off: int = 0      # inputs that never ran in one of the versions
    unsure: bool = False  # a reached line is known only from V8's counts, or only roughly (LOOSE_NOTE)
    counted: list = field(default_factory=list)  # positions of the inputs that support the result (runner.js_rating): compared, nothing overlooked


RAISED_REASON = "no input ran to completion: every one ended in the same error in both versions, which says nothing about a call that works"
NONE_RAN = "no input could be run"
OPAQUE_REASON = "it returns a function or an iterator on every input, and a call alone does not show what that does"

PARTIAL_NOTE = "items far down a long list, past the limit, were not compared"


def unread_note(calls: int) -> str:
    return f"; {calls} call{'s' if calls != 1 else ''} gave or took something that could not be read in full" if calls else ""


def _opaque(o: dict) -> bool:
    return o.get("k") == "return" and "then" not in o and bool(o.get("opaque"))


ENDED, UNENDED = frozenset(("return", "raise", "blocked")), frozenset(("timeout", "crash"))


def unended_note(res: NodeResult, inputs: int) -> str:
    """Why inputs that ended in one version alone keep a pass back, or ""."""
    return "; ".join(f"only the {side} code did not finish on {k} of {inputs} inputs" + (f", {call}" if call else "")
                     for side, k, call in (("new", len(res.hung), _call(res.hung[0]) if res.hung else ""), ("old", res.revived, "")) if k)


def _call(item: dict) -> str:
    return f"the first with {json.dumps(item['args'])[1:-1][:80] or 'no argument'}" if "args" in item else ""


def unread(old: dict, new: dict) -> bool:
    """Something of the result could not be read: two equal ones are no evidence of sameness."""
    return bool(old.get("cut") or new.get("cut"))


def silent(old: dict, new: dict) -> bool:
    """A returned function says nothing about what it does: such a call reaches no line, in either tree."""
    return _opaque(old) and _opaque(new)


# "Cannot assign to read only property 'x' of function '<all of its text>'"; the engine's exact wording, never a project's own
_QUOTED = re.compile(r"^(Cannot assign to read only property '[^']*' of function )'.*", re.S)
_UNPACKED = re.compile(r"^Cannot destructure (property '[^']*' of )?'.*' as it is ", re.S)


def engine_text(kind: str | None, message):
    """The engine words some of its own errors with the source text they happened in; another spelling is no other behaviour."""
    if kind != "TypeError" or not isinstance(message, str):
        return message
    return _QUOTED.sub(r"\1'<its source>'", _UNPACKED.sub("Cannot destructure <its source> as it is ", message))


def comparable(o: dict) -> dict:
    out = {k: o.get(k) for k in COMPARED_KEYS if k in o}
    if out.get("k") == "raise":
        out["v"] = engine_text(out.get("type"), out.get("v"))
    then = out.get("then")
    if isinstance(then, dict) and then.get("k") == "raise":
        out["then"] = {**then, "v": engine_text(then.get("type"), then.get("v"))}
    return out


def _show(o: dict) -> str:
    if o.get("k") == "return":
        return f"returns {json.dumps(o.get('v'))}"
    if o.get("k") == "raise":
        return _thrown_text(o)
    return o.get("k", "?")


def _thrown_text(o: dict) -> str:
    return (f"throws {o.get('type')}" + (f" (class {o['ctor']})" if o.get("ctor") else "") + f": {o.get('v')}"
            + (f" with {js_display(o['own'])}" if o.get("own") else ""))


def compare(old_a: list[dict], old_b: list[dict], new: list[dict], items: list[dict], changed_old: list[int],
            changed_new: list[int], qualname: str = "target", shape=None) -> NodeResult:
    from runner import js_shape
    compared, noisy, blocked, diffs, overlooked, private, private_calls, cut = [], 0, {}, [], {}, {}, 0, 0
    hung, stuck, revived, cut_off, counted = [], [], 0, 0, []
    imp = [o for o in new if o.get("k") == "setup_failed" and str(o.get("error", "")).startswith("import:")]
    if new and len(imp) == len(new) and any(o.get("k") in ("return", "raise", "blocked") for o in old_a):
        why = str(imp[0].get("error", ""))[8:]
        # Fine once compiled or bundled, refused by Node's own loader: a named import from a CommonJS package, and an
        # installed package whose files import each other without endings.
        if "CommonJS module" in why or re.search(r"imported from \S*/node_modules/", why):
            why = why[:300]
            return NodeResult("untested", f"the edited file could not be loaded without compiling it ({why.splitlines()[0]})")
        return NodeResult("broken", f"the edited file no longer loads: {str(imp[0].get('error', ''))[8:300]}")
    for i, (it, a, b, n) in enumerate(zip(items, old_a, old_b, new)):
        kinds = {a.get("k"), b.get("k"), n.get("k")}
        old = {a.get("k"), b.get("k")}
        if old <= ENDED and n.get("k") in UNENDED:  # those the old code was stopped on last: they make no slowdown
            (stuck if "blocked" in old else hung).append(it)
        elif old <= UNENDED and n.get("k") in ENDED:
            revived += 1
        elif "not_run" in kinds:
            cut_off += 1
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
        alike, settled = comparable(a) == comparable(n), None
        if not alike:
            settled = js_shape.settle(comparable(a), comparable(n), shape)
            if settled and settled.private:
                private.update(dict.fromkeys(settled.private))
                private_calls += 1
                continue
            if settled:
                for what in settled.notes:
                    overlooked[what] = overlooked.get(what, 0) + 1
                alike = True
        if alike and unread(a, n):
            cut += 1
            continue
        if not alike:
            diffs.append({"input": it, "old": comparable(a), "new": comparable(n), "recipe": n.get("recipe"),
                          "args_canon": a.get("args_canon")})
        compared.append((a, n))
        if not settled and not silent(a, n):
            counted.append(i)
    hung += stuck
    telling = [(a, n) for a, n in compared if not silent(a, n)]
    reached_old = sorted({ln for a, _ in telling for ln in a.get("lines", [])} & set(changed_old))
    reached_new = sorted({ln for _, n in telling for ln in n.get("lines", [])} & set(changed_new))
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
                          unreached={"old": miss_old, "new": miss_new}, hung=hung, stuck=len(stuck), revived=revived, cut_off=cut_off, counted=counted)
    res = NodeResult("untested", compared=len(compared), reached_old=reached_old, reached_new=reached_new,
                     unreached={"old": miss_old, "new": miss_new}, noisy=noisy, blocked=blocked, overlooked=overlooked,
                     private=list(private), private_calls=private_calls, hung=hung, stuck=len(stuck), revived=revived, cut_off=cut_off, counted=counted)
    if private:
        # Never a pass, also when the other calls ran every changed line: what is stored differently after some calls may
        # show in a later one, and the calls that show it are the ones where the edit had an effect.
        res.reason = js_shape.private_reason(res.private, private_calls, len(compared))
        return res
    if not compared:
        if blocked:
            res.reason = "needs " + ", ".join(f"{k} ({v})" for k, v in sorted(blocked.items()))
        elif noisy:
            res.reason = f"non-deterministic: old code disagreed with itself on {noisy} of {len(items)} inputs"
        elif cut:
            res.reason = f"no input could be judged{unread_note(cut)}"
        else:
            errors = Counter(str(o.get("error") or o.get("k")) for o in [*old_a, *new] if o.get("k") in ("setup_failed", "timeout", "crash"))
            why = errors.most_common(1)[0][0].replace("\n", " ")[:200] if errors else "the check's time was used up"
            res.reason = f"{NONE_RAN} ({why})"
        return res
    total = len(changed_old) + len(changed_new)
    if not telling:
        res.reason = OPAQUE_REASON
        return res
    if miss_old or miss_new:
        where = [f"new line {ln}" for ln in miss_new] + [f"old line {ln}" for ln in miss_old]
        res.reason = (f"inputs reached {total - len(miss_old) - len(miss_new)} of {total} changed lines; "
                      f"{', '.join(where[:4])} never ran" + unread_note(cut))
        return res
    if not any(a.get("k") == "return" for a, _ in compared):
        res.reason = RAISED_REASON
        return res
    if hung or revived or cut_off:
        among = any(it.get("entry") and "not_run" in (a.get("k"), b.get("k"), n.get("k")) for it, a, b, n in zip(items, old_a, old_b, new))
        res.reason = unended_note(res, len(items)) or (f"{cut_off} of {len(items)} inputs never ran{', some built for the changed table entries among them' if among else ''}: the check stopped after inputs that did not end, "
                                                       "or its time was used up")
        return res
    res.status = "verified"
    res.reason = f"no difference on {len(compared)} inputs; every changed line ran" + (f"; {PARTIAL_NOTE}" if any(o.get("partial") for pair in compared for o in pair) else "")
    return res


LOOSE_NOTE = "some of these lines could not be followed exactly"


def _marked(root: str, rel: str, changed: list[int]) -> tuple | None:
    """runner.js_reach.mark of a tree's file. Not for threads: they would share one parser."""
    try:
        from lang import typescript as T
        from runner import js_reach
        return js_reach.mark((Path(root) / rel).read_text(), T.dialect_for(rel), changed)
    except Exception:  # noqa: BLE001 - the rule for calls that returned holds then
        return None


def _really_ran(root: str, file: str, qualname: str, items: list[dict], got: list[dict], changed: list[int], marked: tuple | None, *,
                sandbox: str, item_timeout_s: float, gate_file: str | None, deadline: float | None) -> tuple[list[dict], set]:
    """(`got` with each outcome's `lines` cut to the changed lines that ran, the lines known only from V8's counts). V8 counts
    lines that never ran (runner/js_reach.py), so the inputs that count for something run once more on a text whose changed
    lines report. What cannot be followed so counts only when the call returned."""
    want = set(changed)
    use = [i for i, o in enumerate(got) if o.get("k") in ("return", "raise") and want & set(o.get("lines") or ())]
    if not use or marked and not marked[1]:
        return got, set()  # not marked: first lines of functions only, whose entries are counted
    rel = gate_file or file
    follow, loose = marked[1:] if marked else (want, want)
    again = run_tree(root, file, qualname, [items[i] for i in use], sandbox=sandbox, item_timeout_s=item_timeout_s, gate_file=gate_file,
                     deadline=deadline, **({"gate_source": marked[0]} if rel != file else {"source": marked[0]})) if marked else [{}] * len(use)
    out, sure, weak = list(got), set(), set()
    for i, o in zip(use, again):
        a = got[i]
        lines, returned, reported = set(a["lines"]), a["k"] == "return", "ran" in o
        # The same outcome shows that the reports changed nothing; the engine's own errors name the code they happened in.
        same = reported and (comparable(o) == comparable(a) or o.get("k") == a["k"] == "raise" and o.get("type") == a.get("type") == "TypeError")
        doubt = loose if reported and (same or returned) else follow
        drop = (follow - set(o["ran"]) if reported else set()) | (set() if returned else doubt)
        out[i] = {**a, "lines": sorted(lines - drop)}
        sure |= want & lines - drop - doubt
        weak |= want & lines & doubt
    return out, weak - sure


def _note_weak(res: NodeResult, weak_old: set, weak_new: set) -> None:
    res.weak = (weak_old, weak_new)
    res.unsure = bool(weak_old & set(res.reached_old) or weak_new & set(res.reached_new))
    if res.status == "verified" and res.unsure:
        res.reason = res.reason.replace("every changed line ran", f"every changed line counts as run, but {LOOSE_NOTE}")
    elif "never ran" in res.reason and (weak_old | weak_new):
        res.reason += f" ({LOOSE_NOTE})"


def check(old_root: str, new_root: str, file: str, qualname: str, items: list[dict], changed_old: list[int],
          changed_new: list[int], *, sandbox: str = "auto", item_timeout_s: float = ITEM_TIMEOUT_S,
          gate_file: str | None = None, deadline: float | None = None, shape=None) -> NodeResult:
    """OLD-A, OLD-B and NEW in parallel, then compare. `gate_file`: the file the changed lines are in, when it is not
    the target's (a caller of an edited function). `shape`: runner.js_shape.read of the edit."""
    with ThreadPoolExecutor(3) as pool:
        futs = [pool.submit(run_tree, root, file, qualname, items, sandbox=sandbox, item_timeout_s=item_timeout_s,
                            gate_file=gate_file, deadline=deadline)
                for root in (old_root, old_root, new_root)]
        old_a, old_b, new = (f.result() for f in futs)
    res = compare(old_a, old_b, new, items, changed_old, changed_new, qualname, shape)
    if res.status == "verified" or res.status == "untested" and (res.reached_old or res.reached_new):
        marks = [_marked(root, gate_file or file, lines) for root, lines in ((old_root, changed_old), (new_root, changed_new))]
        with ThreadPoolExecutor(2) as pool:
            sides = [pool.submit(_really_ran, root, file, qualname, items, got, lines, marked, sandbox=sandbox, item_timeout_s=item_timeout_s,
                                 gate_file=gate_file, deadline=deadline)
                     for root, got, lines, marked in ((old_root, old_a, changed_old, marks[0]), (new_root, new, changed_new, marks[1]))]
            (old_a, weak_old), (new, weak_new) = (f.result() for f in sides)
        res = compare(old_a, old_b, new, items, changed_old, changed_new, qualname, shape)
        _note_weak(res, weak_old, weak_new)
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
SLOW_SHARE = 0.25  # (guess) of a planted bug's time per input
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


def _noticed(got: dict, real: dict) -> bool:
    """A planted bug's outcome differs, and not by the wording of a TypeError alone: V8 puts the source text into some of its own."""
    a, b = comparable(got), comparable(real)
    return a != b and not (a.get("k") == b.get("k") == "raise" and a.get("type") == b.get("type") == "TypeError" and {**a, "v": 0} == {**b, "v": 0})


def mutant_score(old_root: str, file: str, qualname: str, items: list[dict], old_outcomes: list[dict],
                 changed_old: list[int], *, k: int = MUTANTS_K, sandbox: str = "auto", item_timeout_s: float = AFTER_TIMEOUT_S,
                 plan: list | None = None, deadline: float | None = None, judged: list | None = None) -> dict:
    """{"killed", "total", "survivors"}: a mutant is killed when some input at `judged` (default: all) whose OLD-A outcome was a
    return or a raise gets another outcome on it (a planted bug that throws, hangs or changes a value counts).
    The old code itself runs first, as a planted bug does: the same path, the same inputs in one process. An input on which it
    disagrees with OLD-A tells nothing about a bug (a counter in the module, another input left out). Such an input, and one not in
    `judged`, still runs, so that every process has the same history: old code planted as a bug is never killed. Only inputs that
    did not end, or took the old code a good part of the limit, are left out of the runs.
    The score is a lower bound: a bug the end of the time cut off, or kept from starting, counts as not killed (only one that was
    cut off is a survivor by name). One that does not load is in neither number; no score when nothing can be judged or none ran."""
    source = (Path(old_root) / file).read_text()
    if plan is None:
        plan = mutants(source, changed_old, k)
    sent = [i for i, o in enumerate(old_outcomes) if o.get("k") not in (*UNENDED, "not_run") and o.get("ms", 0) <= item_timeout_s * 1000 * SLOW_SHARE]
    none = {"killed": 0, "total": 0, "survivors": []}

    def run(text: str) -> list[dict]:
        return run_tree(old_root, file, qualname, [items[i] for i in sent], sandbox=sandbox, item_timeout_s=item_timeout_s, source=text,
                        restarts=0, deadline=deadline)
    wanted = set(range(len(old_outcomes)) if judged is None else judged)
    if not plan or not wanted & set(sent):
        return none
    real = run(source)
    use = [n for n, i in enumerate(sent) if i in wanted and old_outcomes[i].get("k") in ("return", "raise")
           and comparable(real[n]) == comparable(old_outcomes[i])]
    if not use:
        return none

    def one(m):
        got = run(m["source"])
        if all(str(g.get("error", "")).startswith("import:") for g in got):
            return "no code"
        if got[0].get("k") == "not_run":
            return "not run"
        if got[0].get("k") == "crash":
            return False  # nothing came out of the process at all: it may not be the bug
        return any(_noticed(got[n], real[n]) for n in use if got[n].get("k") != "not_run")

    with ThreadPoolExecutor(4) as pool:
        kills = [x for x in zip(plan, pool.map(one, plan)) if x[1] != "no code"]
    if all(dead == "not run" for _, dead in kills):
        return none
    return {"killed": sum(dead is True for _, dead in kills), "total": len(kills),
            "survivors": [{k2: m[k2] for k2 in ("line", "col", "from", "to")} for m, dead in kills if dead is False]}


# ---------------------------------------------------------------- the check for the hooks (M5 step 4)

def js_display(c, depth: int = 0) -> str:
    """A canonical value written as JS-like text for counterexamples."""
    if not isinstance(c, dict):
        return json.dumps(c)
    t, v = c.get("t"), c.get("v")
    if depth > 4:
        return "..."
    if c.get("own"):  # the extra fields of a list, a Map, a Date
        return f"{js_display({**c, 'own': None}, depth)} with {js_display(c['own'], depth + 1)}"
    named = f"{c['cls']} " if c.get("cls") else ""
    if t == "v":
        return json.dumps(v) if v is not None else "null"
    if t == "undefined":
        return "undefined"
    if t == "float":
        return {"nan": "NaN", "inf": "Infinity", "-inf": "-Infinity", "-0.0": "-0"}.get(v, v)
    if t == "bigint":
        return f"{v}n"
    if t == "list":
        return named + "[" + ", ".join(js_display(x, depth + 1) for x in v) + "]"
    if t == "map":
        return named + "Map{" + ", ".join(f"{js_display(k, depth + 1)} => {js_display(x, depth + 1)}" for k, x in v) + "}"
    if t in ("rest", "hole", "unread"):
        return {"rest": f"... {v}", "hole": "<empty>", "unread": f"<cannot be read: {v}>"}[t]
    if t == "dict":
        return "{" + ", ".join(f"{js_display(k, depth + 1)}: {js_display(x, depth + 1)}" for k, x in v) + "}"
    if t == "set":
        return named + "Set{" + ", ".join(js_display(x, depth + 1) for x in v) + "}"
    if t == "obj":
        return f"{c.get('cls')} " + js_display(c.get("state"), depth + 1)
    if t == "js_date":
        return f"Date({v})"
    if t == "error":
        return f"{c.get('cls')}({json.dumps(v)})" + (f" of class {c['ctor']}" if c.get("ctor") else "") + (f" with {js_display(c['state'], depth + 1)}" if c.get("state") else "")
    if t in ("callable", "class"):
        return f"<{t} {v}>"
    return json.dumps(v) if v is not None else t


def _outcome_text(o: dict) -> str:
    if o.get("k") == "return":
        out = f"returns {js_display(o.get('v'))}"
    elif o.get("k") == "raise":
        out = _thrown_text(o)
    else:
        out = str(o.get("k"))
    st = o.get("state") or {}
    if st.get("self"):
        out += f", then this = {js_display(st['self'])}"
    if o.get("then"):
        out += f" and calling it {_outcome_text(o['then'])}"
    return out


def _kind(c) -> str:
    c = c if isinstance(c, dict) else {}
    return c.get("cls") or {"list": "array", "dict": "object", "map": "Map", "bool": "boolean", "v": type(c.get("v")).__name__.replace("str", "string")}.get(c.get("t")) or str(c.get("t"))


def _first_difference(x, y, path: str, hidden=()) -> tuple[str, str, str] | None:
    """(where, old text, new text) of the first place two canonical values differ. hidden: (class, field) to pass over."""
    if x == y:
        return None
    if isinstance(x, dict) and isinstance(y, dict) and x.get("t") == y.get("t"):
        t, a, b = x.get("t"), x.get("v"), y.get("v")
        if t == "list" and isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            if d := next((d for i, (p, q) in enumerate(zip(a, b)) if (d := _first_difference(p, q, f"{path}[{i}]", hidden))), None):
                return d
        key = "state" if t in ("obj", "error") else "own"
        if (x.get(key) or y.get(key)) and all(x.get(k) == y.get(k) for k in ("cls", "ctor", *(["v"] if t != "list" else []))):  # only the fields differ
            seen = [s.get(key) or {"t": "dict", "v": []} for s in (x, y)]
            if hidden:
                seen = [{**s, "v": [p for p in s["v"] if (x.get("ctor") or x.get("cls"), p[0].get("v")) not in hidden]} if s.get("t") == "dict" else s for s in seen]
            return _first_difference(*seen, path, hidden)
        if t in ("dict", "map") and isinstance(a, list) and isinstance(b, list):
            left, right = ({json.dumps(k, sort_keys=True): (k, v) for k, v in side} for side in (a, b))
            for key in [*left, *(k for k in right if k not in left)]:
                k = (left.get(key) or right[key])[0]
                at = f"{path}.{k['v']}" if k.get("t") == "v" and isinstance(k.get("v"), str) else f"{path}[{js_display(k)}]"
                if key not in left or key not in right:
                    return (at, *(js_display(side[key][1]) if key in side else "absent" for side in (left, right)))
                if d := _first_difference(left[key][1], right[key][1], at, hidden):
                    return d
            if hidden:
                return None
    old, new = js_display(x), js_display(y)
    if old == new and isinstance(x, dict) and x.get("t") == y.get("t") == "set" and len(a) == len(b):  # deeper than is shown
        return next((d for p, q in zip(a, b) if (d := _first_difference(p, q, f"{path}, a member", hidden))), None)
    if old == new and _kind(x) != _kind(y):  # an array that became a typed one prints the same
        old, new = f"{_kind(x)} {old}", f"{_kind(y)} {new}"
    return path, old, new


def pair_text(old: dict, new: dict, given: dict | None = None, private=()) -> tuple[str, str]:
    """Both outcomes in words, with the first place where what the call did to its arguments differs, and the first place
    `this` or the result differs when the texts alone do not show it. given: {"args", "self"} before the call, for a side
    that reports "unchanged" as None. private: (class, field) of private fields, named only when nothing else differs."""
    before, after = _outcome_text(old), _outcome_text(new)

    def add(d) -> None:
        nonlocal before, after
        if d:
            before, after = f"{before}, then {d[0]} = {d[1]}", f"{after}, then {d[0]} = {d[2]}"
    sides = [{k: (o.get("state") or {}).get(k) or (given or {}).get(k) for k in ("args", "self")} for o in (old, new)]
    a, b = sides[0]["args"], sides[1]["args"]
    if a and b and a != b:
        rows = list(zip(a.get("v") or [], b.get("v") or []))
        add(next((d for hidden in (private, ()) for i, (p, q) in enumerate(rows) if (d := _first_difference(p, q, f"argument {i + 1}", hidden))), None))
    elif bool(a) != bool(b):
        before, after = (f"{x}, then its arguments {'changed' if s else 'unchanged'}" for x, s in ((before, a), (after, b)))
    if before == after and sides[0]["self"] and sides[1]["self"]:
        add(_first_difference(sides[0]["self"], sides[1]["self"], "this"))
    if before == after and old.get("k") == new.get("k") == "return":
        add(_first_difference(old.get("v"), new.get("v"), "the result"))
    if before == after and old.get("k") == new.get("k") == "raise":
        add(_first_difference(old.get("own"), new.get("own"), "the error"))
    return before, after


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
        if a.get("t") == "symbol":
            return f"Symbol({json.dumps(a.get('v'))})"
        if a.get("t") == "js_fn":
            return f"() => {input_text(a['v'], depth + 1)}" if "v" in a else "(x) => x"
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


MAX_SHAPE_FILES = 20  # (guess) files a target imports that are read for their classes


def shape_of(baseline_root: str, work_root: str, t):
    """runner.js_shape.read for a target: its own file, the edited function's file for a caller, and the project files these
    import, whose classes the values may be of."""
    from lang import typescript as T
    from runner import js_shape, ts_inputs
    own = [t.file, *([t.callee_file] if t.via and t.callee_file and t.callee_file != t.file else [])]
    texts = {f: (_read(baseline_root, f), _read(work_root, f)) for f in own}
    try:
        near = [f for g in own for root, src in zip((baseline_root, work_root), texts[g]) if src
                for _, f in ts_inputs.relative_imports(root, g, src, types=True)]
    except Exception:  # noqa: BLE001 - the own files are enough
        near = []
    for f in list(dict.fromkeys(near))[:MAX_SHAPE_FILES]:
        texts.setdefault(f, (_read(baseline_root, f), _read(work_root, f)))
    shape = js_shape.read([(old, new, T.dialect_for(f)) for f, (old, new) in texts.items()], "" if t.via else t.qualname)
    cls, _, name = t.qualname.rpartition(".")
    cls = cls.rpartition(".")[2]
    shape.owner, shape.made = shape.classes.get(cls, cls), bool(cls) and name == "constructor"
    return shape


def _fill(r, t, items: list[dict], res: NodeResult, old_lines: list[int], new_lines: list[int], shape) -> None:
    """The comparison's outcome as the Result the ledger, notes and wakes read."""
    from runner import diff as differ
    import lang
    r.status, r.reason, r.unreached_ranges, r.unreached_chains = differ.UNTESTED, "", [], []
    if res.status != "verified":  # the score of an earlier pass on fewer inputs
        r.mutants_total, r.mutants_killed, r.mutants_survived = 0, 0, []
    r.overlooked, r.private, r.private_calls = dict(res.overlooked), list(res.private), res.private_calls
    r.inputs_tried = len(items)
    r.inputs_compared = res.compared
    r.dropped_nondeterministic = res.noisy
    r.statements_total = len(old_lines) + len(new_lines)
    r.statements_reached = len(res.reached_old) + len(res.reached_new)
    r.reached_lines = {"old": res.reached_old, "new": res.reached_new}
    r.reach_note = LOOSE_NOTE if res.unsure else ""
    r.unended, r.cut_off = unended_note(res, len(items)), res.cut_off
    r.inputs_completed = sum(1 for o in res.outcomes.get("new", []) if o.get("k") == "return")
    if res.status == "different":
        r.status = differ.DIFFERENT
        for d in res.differences:
            it = d["input"]
            before, after = pair_text(d["old"], d["new"], private=shape.unseen())
            r.differences.append({"call": call_text(t, it, d.get("args_canon")), "before": before, "after": after,
                                  "source": "harness" if it.get("harness") else it.get("source", "grid"),
                                  "before_raw": d["old"], "after_raw": d["new"], "special": False, "noise": False,
                                  "state": (d["old"].get("state") != d["new"].get("state")), "args": [],
                                  "has_self": "construct" in it,
                                  **({"recipe": d["recipe"]} if d.get("recipe") else {})})
        if t.via and r.statements_total and not r.statements_reached:
            r.unreached_note = (f"The inputs never ran the changed statements of {differ.callee_names(t.callees)} "
                                f"(reached 0 of {r.statements_total}), so this difference may come from elsewhere: an "
                                "earlier edit this session, another function, or non-determinism")
        return
    if res.status == "broken":
        r.status, r.reason = differ.BROKEN, res.reason
        return
    r.reason = res.reason
    if res.status == "untested":
        missed = [[ln, ln] for ln in res.unreached.get("old", [])] if not res.private else []
        if missed and t.source and not t.via:
            try:
                chains = lang.for_path(t.file).guard_chain(t.source, t.source_start, missed)
                r.unreached_ranges = missed
                r.unreached_chains = [c["text"] for c in chains]
                r.reason += "; " + " ".join(c["text"] for c in chains[:2])
            except Exception:  # noqa: BLE001 - the reason goes out without chains
                pass
        if res.blocked and not res.compared and not res.private:
            kind = sorted(res.blocked)[0]
            r.reason = differ.BLOCK_REASON.get(kind, res.reason)
        return
    r.status = differ.DONE


def _plant_bugs(r, t, items: list[dict], res: NodeResult, old_lines: list[int], baseline_root: str, k: int, sandbox: str, deadline: float) -> None:
    """The confidence score of a pass, judged on the inputs that support it."""
    import lang
    if k and old_lines and not t.via:
        try:
            src = (Path(baseline_root) / t.file).read_text()
            plan = lang.for_path(t.file).mutants(t.source, t.source_start, t.old_gate, k, module_source=src)
            score = mutant_score(baseline_root, t.file, t.qualname, items, res.outcomes["old_a"], old_lines, sandbox=sandbox,
                                 plan=plan, deadline=deadline, judged=res.counted)
            r.mutants_total, r.mutants_killed = score["total"], score["killed"]
            r.mutants_survived = [f"line {m['line']}: {m['from']} -> {m['to'] or '(removed)'}"
                                  for m in score["survivors"]]
        except Exception:  # noqa: BLE001 - no confidence score, the result stands
            pass


ENTRY_S = 15.0       # (guess) all functions of one check together, inside CHECK_S: inputs built for changed table entries
ENTRY_SHARE_S = 4.0  # (guess) what one function gets of it at least
ENTRY_ITEM_S = 2.0   # (guess) per input: they are guesses, and one that hangs must not cost the others their time


PLANT_S = 10.0       # as lg_worker.MUTANT_BUDGET_S: what planted bugs get when the check's own time is used up


def _plant_all(rows: list, baseline_root: str, k: int, sandbox: str, deadline: float) -> None:
    """Last of all, for the functions that passed: a score takes no time from another function's check, from the inputs for table
    entries or from replayed calls. rows: (result, target, [(inputs, NodeResult, old lines, longest time)]); the next of a
    function's lists of inputs is used only when the one before gave no score.
    Nothing is planted later than FLOOR_S after the check's limit, which replayed calls may take too: the hook runs the project's
    tests after this, and the wake for a difference goes out behind them, inside the limit in hooks.json."""
    from runner import diff as differ, js_live
    rows = [x for x in rows if x[0].status == differ.DONE and not x[1].via and x[2]]
    end = max(deadline, min(time.monotonic() + PLANT_S, deadline + js_live.FLOOR_S))
    for i, (r, t, lists) in enumerate(rows):
        if time.monotonic() >= end:
            return
        until = time.monotonic() + max(0.0, end - time.monotonic()) / (len(rows) - i)
        for items, res, old_lines, longest in lists:
            if not r.mutants_total:
                _plant_bugs(r, t, items, res, old_lines, baseline_root, k, sandbox, min(until, time.monotonic() + longest))


def _run_entries(rows: list, baseline_root: str, work_root: str, sandbox: str, deadline: float) -> None:
    """The inputs built for changed table entries (runner.ts_inputs.entry_inputs), after the other inputs of every function and in
    processes of their own, so that one that hangs or takes long costs no other input its run; then all are judged together.
    rows: (result, target, the other inputs, these, the others' NodeResult, old lines, new lines, shape)."""
    from runner import diff as differ
    end = min(deadline, time.monotonic() + ENTRY_S)
    rows = [x for x in rows if x[3] and x[0].status in (differ.UNTESTED, differ.DONE)]
    for i, (r, t, items, extra, res, old_lines, new_lines, shape) in enumerate(rows):
        left = end - time.monotonic()
        got = check(baseline_root, work_root, t.file, t.qualname, extra, old_lines, new_lines, sandbox=sandbox, item_timeout_s=ENTRY_ITEM_S,
                    gate_file=t.callee_file if t.via else None, shape=shape,
                    deadline=time.monotonic() + min(left, max(ENTRY_SHARE_S, left / (len(rows) - i))))
        both = {side: [*res.outcomes.get(side, []), *ran] for side, ran in got.outcomes.items()}
        whole = compare(both["old_a"], both["old_b"], both["new"], items + extra, old_lines, new_lines, t.qualname, shape)
        whole.outcomes = both
        sure = [set(a) - res.weak[n] | set(b) - got.weak[n] for n, (a, b) in
                enumerate(((res.reached_old, got.reached_old), (res.reached_new, got.reached_new)))]
        _note_weak(whole, *((res.weak[n] | got.weak[n]) - sure[n] for n in (0, 1)))
        _fill(r, t, items + extra, whole, old_lines, new_lines, shape)
        res.outcomes, res.hung, res.stuck, res.status, res.counted = both, whole.hung, whole.stuck, whole.status, whole.counted


def confirm_hangs(rows: list, baseline_root: str, work_root: str, sandbox: str) -> None:
    """As runner.diff.confirm_slowdowns: an input on which only the new code did not finish runs again alone, the old code with
    a small share of the full limit, then the new code with all of it. Only that makes a slowdown; without it the function
    stays untested. Runs last (about 6 s at most, also past the check's limit): a difference, from these inputs or from
    replayed calls, says more, and then the slowdown is named beside it. rows: (result, target, NodeResult)."""
    from runner import diff as differ
    short = ITEM_TIMEOUT_S * differ.SLOWDOWN_OLD_SHARE
    picked = [(r, t, res.hung[0]) for want in (differ.UNTESTED, differ.DIFFERENT) for r, t, res in rows  # first those it tells most about
              if r.status == want and len(res.hung) > res.stuck][:differ.MAX_SLOWDOWN_CHECKS]

    def confirmed(row) -> bool:
        _, t, it = row
        where = {"sandbox": sandbox, "restarts": 0, "gate_file": t.callee_file if t.via else None}
        return run_tree(baseline_root, t.file, t.qualname, [it], item_timeout_s=short, **where)[0].get("k") in ("return", "raise") and \
            run_tree(work_root, t.file, t.qualname, [it], item_timeout_s=ITEM_TIMEOUT_S, **where)[0].get("k") == "timeout"
    if not picked:
        return
    with ThreadPoolExecutor(len(picked)) as pool:
        for (r, t, it), sure in zip(picked, pool.map(confirmed, picked)):
            if sure:
                r.slowdowns.append({"call": call_text(t, it), "new_limit_s": ITEM_TIMEOUT_S, "old_seconds": short, "old_within": True, "old_runs": 2,
                                    "source": "harness" if it.get("harness") else it.get("source", "grid")})
                if r.status == differ.UNTESTED:
                    r.status, r.reason = differ.SLOWDOWN, "" if r.reason == r.unended or r.reason.startswith(NONE_RAN) else r.reason


def run_targets(cfg, baseline_root: str, work_root: str, targets: list) -> list:
    """The TS/JS part of runner.diff.run: one Result per target, same statuses and fields the ledger, notes and wakes
    read. Inputs: stored TS harnesses, then runner.ts_inputs (literal calls, annotation grid)."""
    from runner import diff as differ, ts_inputs
    bd = cfg.behavioral_diff
    sandbox = str(bd.get("os_sandbox", "auto"))
    k = int(bd.get("mutants", MUTANTS_K))
    support = typescript_support()
    total_s = min(CHECK_S, float(bd.get("timeout_s", CHECK_S)))
    deadline = time.monotonic() + total_s
    out = []
    ran = []     # (result, target, NodeResult): see confirm_hangs
    runs = {}    # position: (inputs, NodeResult, old lines, new lines), for runner.js_rating
    tables = []  # functions that read a table whose entries the edit changed: see _run_entries
    targets = targets[: differ.MAX_FUNCTIONS]
    for t in targets:
        r = differ.Result(t.file, t.qualname, differ.UNTESTED, t.code_hash)
        r.via, r.via_file, r.callees = t.via, t.via_file, list(t.callees)
        out.append(r)
        if t.tables:  # also when nothing below runs: calls replayed from the project's tests can still give a pass
            tables.append((r, t, [], [], NodeResult("untested"), [], [], None))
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
        items, extra = [it for it in items if not it.get("entry")], [it for it in items if it.get("entry")]
        if not items and not extra:
            r.reason = r.reason or differ.NO_INPUTS_REASON
            continue
        # A caller (t.via) is judged on the edited function's changed lines, in that function's file.
        og, ng = (t.callee_old_gate, t.callee_new_gate) if t.via else (t.old_gate, t.new_gate)
        old_lines = [ln for a, b in og for ln in range(a, b + 1)]
        new_lines = [ln for a, b in ng for ln in range(a, b + 1)]
        shape = shape_of(baseline_root, work_root, t)
        res = NodeResult("untested")
        runs[len(out) - 1] = (items, res, old_lines, new_lines)
        if t.tables:
            tables[-1] = (r, t, items, extra, res, old_lines, new_lines, shape)
        if not items:
            r.reason = differ.NO_INPUTS_REASON
            ran.append((r, t, res))
            continue
        res = check(baseline_root, work_root, t.file, t.qualname, items, old_lines, new_lines, sandbox=sandbox,
                    gate_file=t.callee_file if t.via else None, deadline=deadline, shape=shape)
        runs[len(out) - 1] = (items, res, old_lines, new_lines)
        if t.tables:
            tables[-1] = (*tables[-1][:4], res, *tables[-1][5:])
        ran.append((r, t, res))
        _fill(r, t, items, res, old_lines, new_lines, shape)
    left = deadline - time.monotonic()
    try:
        _run_entries(tables, baseline_root, work_root, sandbox, deadline)
    except Exception:  # noqa: BLE001 - the other inputs' results stand, and a pass still needs an input that used an entry
        pass
    replayed: list = []  # (result, inputs, NodeResult, old lines): varied calls of the project's tests, for planted bugs
    if node() and support:
        try:
            from runner import js_live
            js_live.run(cfg, baseline_root, work_root, targets, {(t.file, t.qualname): r for t, r in zip(targets, out) if not t.via},
                        left, replayed)
        except Exception as exc:  # noqa: BLE001 - the other inputs' results stand
            for r in out:
                r.live_note = r.live_note or f"replaying them failed ({type(exc).__name__})"
    from runner import js_load
    js_load.settle(out, runs, baseline_root, work_root)  # what only comes from this check having no bundler, browser, package or build
    for r in out:
        if r.status == differ.DONE and r.unended:  # calls replayed from the project's tests say nothing about these inputs
            r.status, r.reason = differ.UNTESTED, r.unended
    for r, t, items, _, res, old_lines, new_lines, _ in tables:
        why = ts_inputs.unused_entries(t, res.outcomes, old_lines, new_lines, len(items)) if r.status == differ.DONE else ""
        if why:
            r.status = differ.UNTESTED
            r.reason = why + ("; the calls replayed from the project's own tests were not looked at for this" if r.live_compared else "")
    try:
        confirm_hangs(ran, baseline_root, work_root, sandbox)
    except Exception:  # noqa: BLE001 - the functions stay untested, with the reason
        pass
    more = {id(row[0]): row[3] for row in tables}
    plants = []
    for i, (r, t) in enumerate(zip(out, targets)):
        lists = [(run[0] + more.get(id(r), []), run[1], run[2], CHECK_S)] if (run := runs.get(i)) and run[1].status == "verified" else []
        plants.append((r, t, lists + [(*row[1:], PLANT_S) for row in replayed if row[0] is r]))
    _plant_all(plants, baseline_root, k, sandbox, deadline)
    from runner import js_rating
    for i, r in enumerate(out):
        try:
            js_rating.rate(r, runs.get(i))
        except Exception:  # noqa: BLE001 - signals are extra: the status stands, and a pass without them reads as weak
            r.assurance, r.strength, r.verdict = {}, "", ""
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
