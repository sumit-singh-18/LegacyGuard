"""M2 (research plan v1 §4.3, §4.5): generator harnesses for Python targets. Plan: docs/research/2026-12-03-m2-plan.md.

A harness is written by the agent (or a scripted author in tests); the tool validates it on the OLD code only, stores
it under .legacyguard/harnesses/py/, and the check samples recipes from it. The agent never decides a verdict: it only
supplies a generator.

Store layout: <key>.py (the harness) and <key>.json (metadata: target, old_hash, valid, report, submissions per edit).
The key is the file path with "/" as "__", then "__", then the qualname."""
from __future__ import annotations

import ast
import json
import os
import re
import time
from pathlib import Path

from guardlib import baseline, symbols, virtual
from guardlib import config as cfgmod
from guardlib.symbols import sha

SAMPLES = 60              # (guess) recipes per target in a check, and in validation (= assurance.N_MIN, M3)
DETERMINISM_SEEDS = 5     # (guess) seeds run twice when validating
MIN_VALID = 0.7           # (guess) share of samples that must get past the harness's own code
MAX_SUBMISSIONS = 3       # (guess) per target per edit
VALIDATE_TIMEOUT_S = 20.0  # (guess) one validation run on OLD

TEMPLATE = '''"""Harness for {target}. Draw every value from rng; no clock, I/O or randomness of your own."""
from {module} import {name_import}

TARGET = "{target}"


def generate(rng):
    # rng.int(lo, hi), rng.float(lo, hi), rng.decimal(lo, hi, places), rng.bool(p), rng.choice(seq),
    # rng.string(alphabet, min, max), rng.bytes(min, max), rng.list(gen, min, max), rng.maybe(gen, p)
    # Return the call's arguments: {{"args": [...], "kwargs": {{...}}}} or a dict of keyword arguments.
    # For a method, put the receiver under "self", built through the class's own constructor (as the project builds
    # it). Without one the guard builds a stand-in instance, and results on it count as weaker evidence.
    return {{{kwargs}}}


def examples():  # optional: fixed records you believe matter (boundaries)
    return []

# Optional: def call(target, record) to make the call yourself, e.g. to call the function the target returns with
# arguments of your own (draw them in generate and keep them in the record). Without call(), a function or closure the
# target returns is called once with no arguments and that result is compared too.
'''


def settings(cfg) -> dict:
    raw = dict(cfgmod.DEFAULTS.get("harness") or {})
    raw.update(cfg.raw.get("harness") or {})
    return raw


def enabled(cfg) -> bool:
    return bool(settings(cfg).get("enabled", True))


def key(file: str, qualname: str) -> str:
    return file.replace("/", "__") + "__" + qualname


def folder(cfg) -> Path:
    return Path(cfg.state_dir) / "harnesses" / "py"


def is_node(file: str) -> bool:
    """M5: a TS/JS target (its harness is a TS module run by the Node runner)."""
    import lang
    adapter = lang.for_path(file)
    return adapter is not None and adapter.name in ("typescript", "tsx", "javascript")


def paths(cfg, file: str, qualname: str) -> tuple[Path, Path]:
    k = key(file, qualname)
    if is_node(file):
        ts = Path(cfg.state_dir) / "harnesses" / "ts"
        return ts / f"{k}.ts", ts / f"{k}.json"
    return folder(cfg) / f"{k}.py", folder(cfg) / f"{k}.json"


TS_TEMPLATE = '''// Harness for {target}. Draw every value from rng; no clock, I/O or randomness of your own.
import {{ {name_import} }} from "@tree/{module_path}";

export const TARGET = "{target}";

export function generate(rng: any) {{
  // rng.int(lo, hi), rng.float(lo, hi), rng.decimal(lo, hi, places), rng.bool(p), rng.choice(seq),
  // rng.string(alphabet, min, max), rng.bytes(min, max), rng.list(gen, min, max), rng.maybe(gen, p)
  // Return the call's arguments: {{ args: [...] }}, or for a method {{ self: new Class(...), args: [...] }}.
  // A fake for a dependency (an HTTP client, a store) is a plain object or class written here; whatever it records
  // in its own fields is compared as the argument's state after the call.
  return {{ args: [{args}] }};
}}

export function examples() {{ // optional: fixed records you believe matter (boundaries)
  return [];
}}
// Optional: export function call(target, record) to make the call yourself.
'''


def load_meta(cfg, file: str, qualname: str) -> dict:
    try:
        return json.loads(paths(cfg, file, qualname)[1].read_text())
    except (OSError, ValueError):
        return {}


def _save_meta(cfg, file: str, qualname: str, meta: dict) -> None:
    path = paths(cfg, file, qualname)[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, indent=1, sort_keys=True, default=str))
    os.replace(tmp, path)


def old_hash(t) -> str:
    """What a stored harness is tied to: the target's code before the edit."""
    return sha(t.source or "")


def stored(cfg, t) -> Path | None:
    """A valid stored harness for target t whose OLD code hash still matches, else None."""
    if not enabled(cfg) or t.kind == "route" or t.via:
        return None
    path, _ = paths(cfg, t.file, t.qualname)
    meta = load_meta(cfg, t.file, t.qualname)
    if path.is_file() and meta.get("valid") and meta.get("old_hash") == old_hash(t):
        return path
    return None


def constants(t) -> list:
    """Literals on the changed lines of both versions, for constant seeding (lgrand.SEED_P)."""
    out: list = []
    for src, start, gate in ((t.source, t.source_start, t.old_gate), (t.new_source, t.new_source_start, t.new_gate)):
        if not src or not start:
            continue
        lines = src.splitlines()
        for lo, hi in gate or []:
            for n in range(lo, hi + 1):
                i = n - start
                if 0 <= i < len(lines):
                    out += _literals(lines[i])
    seen, uniq = set(), []
    for c in out:
        k = (type(c).__name__, c)
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq[:40]


def _literals(line: str) -> list:
    try:
        tree = ast.parse(line.strip().rstrip(":") or "0", mode="eval")
    except SyntaxError:
        try:
            tree = ast.parse(re.sub(r"^\s*(if|elif|while|return|assert)\b", "", line).strip().rstrip(":") or "0", mode="eval")
        except SyntaxError:
            return [int(m) for m in re.findall(r"(?<![\w.])-?\d+(?![\w.])", line)]
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, (int, float, str)) and not isinstance(n.value, bool)]


def items_for(cfg, t, samples: int | None = None) -> list[dict]:
    """The harness inputs for a check: examples() first (as many as the harness gives; the worker reports any it
    lacks), then seeded recipes. Each carries "args": [] so code that walks plain inputs skips it."""
    path = stored(cfg, t)
    if path is None:
        return []
    from guardlib import recipes
    meta = load_meta(cfg, t.file, t.qualname)
    n = int(samples if samples is not None else settings(cfg).get("samples", SAMPLES))
    consts = constants(t)
    base = {"source": "harness", "harness": str(path), "args": [], "constants": consts}
    items = [{**base, "recipe": {"example": i}} for i in range(int(meta.get("examples") or 0))]
    items += [{**base, "recipe": {"seed": s}} for s in recipes.seeds(f"{t.file}::{t.qualname}", n)]
    return items


# ---- finding the target ----

class HarnessError(Exception):
    pass


def find_target(cfg, target: str):
    """The diff Target for "path/to/file.py::qualname" (or a unique qualname), from the baseline and the working tree.
    Raises HarnessError when it is not a changed function or method of this session."""
    import lang
    if "::" in target:
        rel, qualname = target.split("::", 1)
    else:
        raise HarnessError('give the target as "path/to/file.py::qualname"')
    adapter = lang.for_path(rel)
    if adapter is None:
        raise HarnessError(f"no language adapter for {rel}")
    before = baseline.read_baseline(cfg, rel)
    after = virtual.read_current(str(Path(cfg.root) / rel))
    if before is None or after is None:
        raise HarnessError(f"{rel} is not in both the baseline and the working tree")
    for t in adapter.changed_targets(rel, before, after):
        if t.qualname == qualname:
            return t
    raise HarnessError(f"{qualname} in {rel} is not a function or method this session changed")


# ---- the request ----

def request_text(cfg, t) -> str:
    """What the agent needs to write a harness: sources, changed statements, guard chains, examples, the contract."""
    import lang
    from runner import diff
    meta = load_meta(cfg, t.file, t.qualname)
    cap = int(settings(cfg).get("max_submissions", MAX_SUBMISSIONS))
    left = max(0, cap - int((meta.get("submissions") or {}).get(_new_hash(t), 0)))
    adapter = lang.for_path(t.file) or lang.get("python")
    chains = []
    try:
        chains = [p["text"] for p in adapter.guard_chain(t.source, t.source_start, [list(g) for g in t.old_gate])]
    except Exception:  # noqa: BLE001 - the request goes out without chains
        pass
    name = t.qualname.split(".")[0]
    node = is_node(t.file)
    module = "" if node else diff.module_for(t.file, str(baseline.baseline_dir(cfg)))[0]
    kwargs = ", ".join(f'"{p["name"]}": ...' for p in t.params if p["name"] not in ("self", "cls")
                       and not p["name"].startswith("*"))
    parts = [
        f"Harness request for {t.file}::{t.qualname} ({left} of {cap} submissions left for this edit).",
        f"Write a {'TypeScript' if node else 'Python'} generator harness and send it with submit_harness(target, code). It is validated on the code "
        "before the edit only; the guard then runs old and new code on the same recipes and judges them itself.",
        "Rules: draw every value from rng (no random, clock, files or network of your own); build inputs, do not assert; "
        "aim at the changed statements below.",
        f"\nCode before the edit (from line {t.source_start}):\n{_numbered(t.source, t.source_start)}",
        f"\nCode after the edit (from line {t.new_source_start}):\n{_numbered(t.new_source, t.new_source_start)}",
        f"\nChanged statements (before): {_ranges(t.old_gate)}; (after): {_ranges(t.new_gate)}",
    ]
    if chains:
        parts.append("\nWhat must hold to reach them:\n- " + "\n- ".join(chains))
    if meta.get("report"):
        parts.append("\nLast validation report:\n" + str(meta["report"].get("text") or "")[:3000])
    if node:
        import re as _re
        parts.append("\nTemplate:\n" + TS_TEMPLATE.format(
            target=f"{t.file}::{t.qualname}", name_import=name, module_path=_re.sub(r"\.[cm]?[jt]sx?$", "", t.file),
            args=", ".join(f"/* {p['name']} */" for p in t.params)))
    else:
        parts.append("\nTemplate:\n" + TEMPLATE.format(target=f"{t.file}::{t.qualname}", module=module, name_import=name,
                                                       kwargs=kwargs))
    return "\n".join(parts)


def _numbered(src: str, start: int) -> str:
    return "\n".join(f"{start + i:5d}  {ln}" for i, ln in enumerate((src or "").splitlines()))


def _ranges(gate) -> str:
    return ", ".join(f"line {a}" if a == b else f"lines {a}-{b}" for a, b in gate or []) or "none"


def _new_hash(t) -> str:
    return sha(t.new_source or "")


# ---- validation (on OLD only) ----

def _declared_target(code: str) -> str | None:
    """TARGET from the code's text (ast only: the harness is never run in the guard process)."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise HarnessError(f"the harness does not parse: {exc}") from None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(n, ast.Name) and n.id == "TARGET" for n in node.targets):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return node.value.value
    return None


def _examples_count(code: str) -> int | None:
    """len(examples()) when examples() returns a literal list, else None (then the worker finds out)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "examples":
            for ret in ast.walk(node):
                if isinstance(ret, ast.Return) and isinstance(ret.value, (ast.List, ast.Tuple)):
                    return len(ret.value.elts)
    return 0


def submit(cfg, target: str, code: str) -> str:
    """Validate a harness on OLD and store it when valid. Returns the report text for the agent."""
    if not enabled(cfg):
        return "Harnesses are switched off in this project (harness.enabled: false)."
    t = find_target(cfg, target)
    meta = load_meta(cfg, t.file, t.qualname)
    subs = dict(meta.get("submissions") or {})
    used = int(subs.get(_new_hash(t), 0))
    cap = int(settings(cfg).get("max_submissions", MAX_SUBMISSIONS))
    if used >= cap:
        return (f"Not accepted: {cap} harnesses were already submitted for {t.file}::{t.qualname} in this edit; it stays "
                f"untested (no valid harness).")
    subs[_new_hash(t)] = used + 1
    report = validate_node(cfg, t, code) if is_node(t.file) else validate(cfg, t, code)
    path, _ = paths(cfg, t.file, t.qualname)
    had = path.is_file() and meta.get("valid") and meta.get("old_hash") == old_hash(t)
    reached = len((report.get("reach") or {}).get("reached") or [])
    meta.update(target=f"{t.file}::{t.qualname}", submissions=subs, report=report)
    if report["valid"] and had and reached < int(meta.get("reached_n") or 0):
        # M4b A2: a later harness never replaces a stored one that reached more changed statements.
        _save_meta(cfg, t.file, t.qualname, meta)
        return (report["text"] + f" Not stored: the stored harness reached {meta.get('reached_n')} changed statement "
                f"ranges and this one {reached}, so the stored one is kept. {cap - used - 1} submissions left for this edit.")
    if report["valid"]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code)
        meta.update(valid=True, old_hash=old_hash(t), examples=report.get("examples", 0), stored=time.time(),
                    reached_n=reached)
    elif not (path.is_file() and meta.get("valid") and meta.get("old_hash") == old_hash(t)):
        meta.update(valid=False)
    _save_meta(cfg, t.file, t.qualname, meta)
    tail = (" Stored; the next check of this function uses it." if report["valid"] else
            f" Not stored. {cap - used - 1} submissions left for this edit.")
    return report["text"] + tail


def validate_node(cfg, t, code: str) -> dict:
    """M5: the same rules for a TS/JS harness, through the Node runner (runner.node_diff.validate_harness)."""
    from guardlib import node_base
    from runner import node_diff
    why = node_base.refresh(cfg)  # packages may have been installed since the last check
    if why:
        raise HarnessError(f"{why}. This does not count as a submission; send the harness again")
    tmp = Path(cfg.state_dir) / "harnesses" / "ts" / f"_candidate_{key(t.file, t.qualname)}.ts"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(code)
    try:
        rep = node_diff.validate_harness(str(baseline.baseline_dir(cfg)), t.file, t.qualname, str(tmp),
                                         [ln for a, b in t.old_gate for ln in range(a, b + 1)],
                                         samples=int(settings(cfg).get("samples", SAMPLES)),
                                         sandbox=str(cfg.behavioral_diff.get("os_sandbox", "auto")))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    rep["reach"] = {"reached": [[ln, ln] for ln in rep.get("reach", {}).get("reached", [])],
                    "unreached": [[ln, ln] for ln in rep.get("reach", {}).get("unreached", [])]}
    return rep


def validate(cfg, t, code: str) -> dict:
    """{"valid", "text", "checks", "reach", "examples"}: compiles, deterministic, valid samples, reach on OLD."""
    from guardlib import recipes
    from runner import diff
    out: dict = {"valid": False, "checks": {}, "reach": {}, "examples": 0}
    want = f"{t.file}::{t.qualname}"
    try:
        declared = _declared_target(code)
    except HarnessError as exc:
        out["text"] = f"Invalid: {exc}."
        return out
    if declared != want:
        out["text"] = f'Invalid: TARGET must be "{want}" (found {declared!r}).'
        return out
    if not re.search(r"^def generate\s*\(", code, re.M):
        out["text"] = "Invalid: the harness has no generate(rng) function."
        return out
    n_examples = _examples_count(code) or 0
    out["examples"] = n_examples
    base = str(baseline.baseline_dir(cfg))
    tmp = folder(cfg) / f"_candidate_{key(t.file, t.qualname)}.py"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(code)
    try:
        consts = constants(t)
        common = {"source": "harness", "harness": str(tmp), "args": [], "constants": consts, "validate": True}
        det_seeds = list(range(DETERMINISM_SEEDS))
        samples = recipes.seeds(want, SAMPLES)
        items = ([{**common, "recipe": {"seed": s}} for s in det_seeds] * 2
                 + [{**common, "recipe": {"seed": s}} for s in samples])
        module, sys_rel = diff.module_for(t.file, base)
        spec = {"module": module, "qualname": t.qualname, "inputs": items, "input_lines": True}
        py = cfgmod.target_python(cfg)
        sys_path = [str(Path(base) / sys_rel) if sys_rel else base]
        if sys_rel:
            sys_path.append(base)
        res = diff._run_worker(cfg, py, base, sys_path, [spec], VALIDATE_TIMEOUT_S)
        got = res.get(f"{module}:{t.qualname}") or {}
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    if got.get("status") != "ran":
        out["text"] = f"Invalid: the target could not be run on the code before the edit ({got.get('status')}: {got.get('reason', '')[:300]})."
        return out
    results = got.get("results") or []
    k = len(det_seeds)
    first, second, rest = results[:k], results[k:2 * k], results[2 * k:]
    harness_fail = [r for r in results if r.get("harness_error")]
    if harness_fail and len(harness_fail) == len(results):
        out["text"] = f"Invalid: every sample failed in the harness itself: {harness_fail[0].get('detail', '')[:400]}."
        out["checks"]["imports"] = False
        return out
    det_bad = [i for i, (x, y) in enumerate(zip(first, second))
               if (x.get("recipe"), x.get("args_canon")) != (y.get("recipe"), y.get("args_canon"))]
    out["checks"]["deterministic"] = not det_bad
    ok = [r for r in rest if not r.get("harness_error")]
    rate = len(ok) / len(rest) if rest else 0.0
    out["checks"]["valid_rate"] = round(rate, 3)
    lines = set(got.get("lines") or [])
    reached = [list(g) for g in t.old_gate if any(a <= n <= b for a, b in [g] for n in lines)]
    unreached = [list(g) for g in t.old_gate if list(g) not in reached]
    out["reach"] = {"reached": reached, "unreached": unreached}
    text = []
    if det_bad:
        text.append(f"Invalid: generate is not deterministic: seed {det_seeds[det_bad[0]]} gave different draws or "
                    f"arguments on two runs (draw only from rng).")
    if rate < MIN_VALID:
        ex = next((r.get("detail", "") for r in rest if r.get("harness_error")), "")
        text.append(f"Invalid: only {len(ok)} of {len(rest)} samples got past the harness's own code (at least "
                    f"{int(MIN_VALID * 100)}% needed); for example: {ex[:300]}")
    valid = not det_bad and rate >= MIN_VALID
    out["valid"] = valid
    outcomes = {}
    for r in ok:
        outcomes[r.get("outcome")] = outcomes.get(r.get("outcome"), 0) + 1
    head = "Valid" if valid else ""
    summary = (f"{head + ': ' if head else ''}{len(ok)} of {len(rest)} samples ran on the code before the edit "
               f"({', '.join(f'{v} {k}' for k, v in sorted(outcomes.items()))}); changed statements reached: "
               f"{_ranges(reached)}; not reached: {_ranges(unreached)}.")
    text.append(summary)
    if unreached:
        try:
            import lang
            adapter = lang.for_path(t.file) or lang.get("python")
            chains = adapter.guard_chain(t.source, t.source_start, unreached, sorted(lines))
            text += [c["text"] for c in chains]
            out["reach"]["profile"] = value_profile(chains, [r.get("args_canon") for r in ok])
            if out["reach"]["profile"]:
                text.append("Values the generated arguments took: " + "; ".join(
                    f"{name}: {vals}" for name, vals in out["reach"]["profile"].items()))
        except Exception:  # noqa: BLE001 - the report goes out without chains
            pass
    out["text"] = " ".join(text)
    return out


def value_profile(chains: list[dict], args: list) -> dict:
    """D4 (a): for each parameter named in an unreached statement's conditions, a few distinct values (shown as text)
    it took in the generated arguments. Guard side only, from the canonical arguments."""
    from runner import lg_codec
    names: set = set()
    for c in chains:
        for cond in c.get("conds") or []:
            test = getattr(cond, "test", None)
            if isinstance(test, ast.AST):
                names.update(n.id for n in ast.walk(test) if isinstance(n, ast.Name))
    out: dict = {}
    for enc in args:
        if not isinstance(enc, dict) or enc.get("t") != "dict":
            continue
        for k, v in enc.get("v") or []:
            name = k.get("v") if isinstance(k, dict) else None
            if name in ("args", "kwargs") or (names and name not in names):
                continue
            seen = out.setdefault(name, [])
            shown = lg_codec.display(v)[:40]
            if shown not in seen and len(seen) < 6:
                seen.append(shown)
    return {k: ", ".join(v) for k, v in out.items() if v}


# ---- asking for a harness after a check (D2) ----

def _wants(t, r) -> bool:
    from runner import diff
    if t.kind == "route" or t.via or getattr(r, "status", None) != diff.UNTESTED:
        return False
    if getattr(t, "entry_gate", False):  # only the decorators changed: no changed statement for a harness to aim at
        return False
    reason = r.reason or ""
    return reason.startswith((diff.NO_INPUTS_REASON, diff.BLIND_REASON)) or (reason.startswith(diff.REACH_REASONS) and bool(r.unreached_ranges))


def requests_for(cfg, data: dict, targets: list, results: list) -> list:
    """Targets to ask a harness for after this check, once per target per edit: untested for no inputs or unreached
    changed statements, no valid stored harness, submissions left. Marks them asked in data["harness_asked"] (call it
    under the ledger lock, so of two overlapping hooks only the first asks)."""
    mode = str(settings(cfg).get("request", "wake"))
    if not enabled(cfg) or mode == "off":
        return []
    by_name = {(t.file, t.qualname): t for t in targets}
    asked = data.setdefault("harness_asked", [])
    cap = int(settings(cfg).get("max_submissions", MAX_SUBMISSIONS))
    out = []
    for r in results:
        t = by_name.get((r.file, r.qualname))
        if t is None or not _wants(t, r) or stored(cfg, t) is not None:
            continue
        mark = f"{t.file}::{t.qualname}::{_new_hash(t)}"
        used = int((load_meta(cfg, t.file, t.qualname).get("submissions") or {}).get(_new_hash(t), 0))
        if mark in asked or used >= cap:
            continue
        asked.append(mark)
        out.append((t, r))
    return out


def ask_text(cfg, asks: list) -> str:
    """The wake or note text naming the targets; the request itself comes from the harness_request tool."""
    fresh = str(settings(cfg).get("author", "session")) == "fresh"
    lines = []
    for t, r in asks:
        lines.append(f"LegacyGuard could not test {t.file}::{t.qualname} well: {r.reason[:300]}.")
    who = ("Give the job to a fresh subagent that sees only the code before the edit and the changed lines: have it call "
           "harness_request(target) and submit_harness(target, code)." if fresh else
           "Call harness_request(target) for what you need, write a generator harness, and send it with "
           "submit_harness(target, code).")
    lines.append(f"{who} It is validated on the old code only; the guard then runs old and new code on its recipes "
                 f"and decides the verdict. If you do not, the function stays untested.")
    return "\n".join(lines)


def request_mode(cfg) -> str:
    return str(settings(cfg).get("request", "wake"))
