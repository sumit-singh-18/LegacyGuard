"""Declared changes: Claude states which behavior change it intends, with examples the guard checks (roadmap D1).

Without this, an intended change wakes Claude with a "behavior difference", and Claude can only answer in prose.
With `declare_change`, Claude names the function, describes the change and gives examples such as
`{"call": "parse_int_list('5-8')", "returns": "[5, 6, 7]"}`. The guard runs the examples on the current code at
once and reports what holds. From then on, in this session, differences in that function are recorded as intended
(no wake) as long as every declared example still holds; if one stops holding, Claude is woken. Differences in
other functions still wake Claude, and every declaration is listed in the report for the developer, who still
decides: a declaration is a checked statement, not a waiver.

A `scope` narrows the declaration to some calls: a Python expression over the parameters (runner/lg_scope.py says what it
may contain), such as `days == 5 and unit != 'h'`. Only differences on calls where it is true are intended. It is
evaluated where the code runs, on the arguments before the call, with the current code's defaults filled in.
"""
from __future__ import annotations

import ast
import datetime as dt
from pathlib import Path

from guardlib import ledger, symbols
from runner import examples as ex
from runner import lg_codec, lg_scope


class IntentError(ValueError):
    pass


NODE_FILES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")


def _python_only(file: str) -> None:
    if file.endswith(NODE_FILES):
        raise IntentError(f"declare_change works for Python functions only, and {file} is TypeScript or JavaScript. Differences there "
                          "keep being reported; the developer can accept one with /legacyguard:waive")
    if not file.endswith(".py"):
        raise IntentError(f"declare_change works for Python functions only, and {file} is not a Python file")


def resolve(cfg, function: str) -> tuple[str, str]:
    """(file, qualname) for "path/to/file.py::qualname" or a qualname that is unique in the index."""
    if "::" in function:
        file, qualname = function.split("::", 1)
        if not (Path(cfg.root) / file).is_file():
            raise IntentError(f"{file} does not exist in this project")
        _python_only(file)
        return file, qualname
    from indexer import db
    if not db.exists(cfg.root):
        raise IntentError("give the function as path/to/file.py::name (there is no index to look it up)")
    conn = db.connect(cfg.root)
    try:
        rows = conn.execute("SELECT DISTINCT file, qualname FROM symbols WHERE qualname = ? OR name = ?", (function, function)).fetchall()
    finally:
        conn.close()
    if len(rows) != 1:
        found = ", ".join(f"{r[0]}::{r[1]}" for r in rows[:5]) or "nothing"
        raise IntentError(f"'{function}' matched {found}; give it as path/to/file.py::qualname")
    return rows[0][0], rows[0][1]


def _params(cfg, file: str, qualname: str, every: bool = False) -> list[str]:
    text = (Path(cfg.root) / file).read_text(errors="replace")
    sym = next((s for s in symbols.extract(text)[0] if s.qualname == qualname), None)
    if sym is None:
        raise IntentError(f"{qualname} is not defined in {file}")
    return [p["name"] for p in (sym.params if every else [p for p in sym.params if p["name"] not in ("self", "cls")])
            if every or not p["name"].startswith("*")]


def parse_scope(cfg, file: str, qualname: str, scope: str) -> str:
    """The scope as stored, or IntentError saying what is wrong with it. Read with ast only; nothing is run."""
    if not isinstance(scope, str):
        raise IntentError(f"the scope must be text: {lg_scope.FORM}")
    if not scope.strip():
        return ""
    names = [p.lstrip("*") for p in _params(cfg, file, qualname, every=True)]
    try:
        lg_scope.check(scope, [n for n in names if n and n not in ("cls", "/")])
    except lg_scope.ScopeError as exc:
        raise IntentError(str(exc)) from exc
    return scope.strip()


def parse_example(qualname: str, params: list[str], example: dict) -> dict:
    """One worker input with "expect": {"k": "return", "v": canon} or {"k": "raise", "type": name}."""
    name = qualname.rsplit(".", 1)[-1]
    text = str(example.get("call", "")).strip()
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError as exc:
        raise IntentError(f"cannot read the call {text!r}: {exc.msg}") from exc
    func = getattr(node, "func", None)
    if not isinstance(node, ast.Call) or (getattr(func, "id", None) != name and getattr(func, "attr", None) != name):
        raise IntentError(f"{text!r} is not a call to {name}")
    args = []
    for i, a in enumerate(node.args):
        value = ex._literal(a)
        if value is ex._NO or i >= len(params):
            raise IntentError(f"{text!r}: positional argument {i + 1} is not a plain literal value")
        args.append({"name": params[i], "kind": "pos", "value": lg_codec.encode_input(value)})
    for k in node.keywords:
        value = ex._literal(k.value)
        if value is ex._NO or k.arg not in params:
            raise IntentError(f"{text!r}: keyword {k.arg} is not a parameter of {name} with a plain literal value")
        args.append({"name": k.arg, "kind": "kw", "value": lg_codec.encode_input(value)})
    if "raises" in example:
        expect = {"k": "raise", "type": str(example["raises"]).split(".")[-1].split("(")[0].strip()}
    elif "returns" in example:
        raw = example["returns"]
        if isinstance(raw, str):
            try:
                raw = ast.literal_eval(raw)
            except (ValueError, SyntaxError):
                pass  # a plain string result, given without quotes
        expect = {"k": "return", "v": lg_codec.canon(raw)}
    else:
        raise IntentError(f"{text!r}: say what it returns (\"returns\") or which exception it raises (\"raises\")")
    return {"args": args, "source": "declared", "expect": expect, "call": text}


def matches(expect: dict, outcome: dict, masked: list | None = None) -> bool:
    """masked: the process ids the run wrote as labels, so a declared number equal to one still matches."""
    if expect["k"] == "raise":
        return outcome.get("outcome") == "raise" and outcome.get("type") == expect["type"]
    return outcome.get("outcome") == "return" and lg_codec.same_run(outcome.get("value"), expect["v"], masked)


def describe(expect: dict) -> str:
    return f"raises {expect['type']}" if expect["k"] == "raise" else f"returns {lg_codec.display(expect['v'], plain_decimal=True)}"


def got_text(outcome: dict) -> str:
    if outcome.get("outcome") == "return":
        return f"returns {lg_codec.display(outcome['value'], plain_decimal=True)}"
    if outcome.get("outcome") == "raise":
        return f"raises {outcome['type']}: {outcome.get('message', '')[:120]}"
    return outcome.get("outcome", "did not run")


def run_examples(cfg, file: str, qualname: str, items: list[dict], scope: str = "") -> list[dict]:
    """The declared examples on the current working tree. [{call, expected, got, ok}], and with a scope its judgement of
    each example's arguments ("scope": {in, why})."""
    from guardlib import config as cfgmod
    from runner import diff
    module, sys_rel = diff.module_for(file, cfg.root)
    paths = list(dict.fromkeys([*(cfg.raw.get("source_roots") or []), sys_rel, ""]))
    roots = [str(Path(cfg.root) / p) if p else cfg.root for p in paths]
    spec = {"module": module, "qualname": qualname, "inputs": [{k: v for k, v in i.items() if k != "expect"} for i in items],
            **({"scope": scope} if scope else {})}
    out = diff._run_worker(cfg, cfgmod.target_python(cfg), cfg.root, roots, [spec], float(cfg.behavioral_diff["timeout_s"]))
    res = out.get(f"{module}:{qualname}") or {}
    if res.get("status") != "ran":
        reason = out.get(diff.FAILED) or res.get("reason") or res.get("status") or "it could not be run"
        return [{"call": i["call"], "expected": describe(i["expect"]), "got": f"not run: {reason}", "ok": False,
                 **({"scope": lg_scope.unjudged(f"the example could not be run: {reason}")} if scope else {})} for i in items]
    return [{"call": i["call"], "expected": describe(i["expect"]), "got": got_text(o), "ok": matches(i["expect"], o),
             **({"scope": o.get("scope") or lg_scope.unjudged(got_text(o) + (f": {o['detail']}" if o.get("detail") else ""))} if scope else {})}
            for i, o in zip(items, res["results"])]


def awaits_scope(data: dict, f: dict) -> bool:
    """Whether this open difference was found before its function's change was declared with the present scope, so nothing
    has judged it under that scope."""
    scope = (declaration_for(data, f["file"], f["item"]) or {}).get("scope") if f["kind"] == "behavior_difference" else None
    return bool(scope) and f["state"] == "open" and f.get("scope") != scope


def _recheck(cfg, file: str, qualname: str):
    """(result, finding) of the function checked again under the declaration just stored, or None when there is nothing to
    check yet (the function is unchanged, no session baseline) or it could not be done. A finding keeps only a few of the
    inputs that differed, so which of them lie inside a scope is not known without running them."""
    from guardlib import baseline, engine
    from runner import diff, scratch
    try:
        data = ledger.load(cfg.state_dir)
        path = Path(cfg.root) / file
        text = path.read_text(errors="replace")
        if not data.get("baseline_ok"):
            return None
        targets = [t for t in engine.targets_for(cfg, file, data) if t.kind != "route" and (
            (t.file, t.qualname) == (file, qualname) or (t.callee_file == file and qualname in t.callees))]  # callers: their calls are inputs too
        if not any((t.file, t.qualname) == (file, qualname) for t in targets):
            return None
        base = str(baseline.baseline_dir(cfg))
        why = ""
        if not file.endswith(".py"):
            from guardlib import node_base
            why = node_base.refresh(cfg)  # packages may have been installed since the last check
        with scratch.for_trees(cfg, base, cfg.root, session_cache=True):
            results = node_base.untested(targets, why) if why else diff.run(cfg, base, cfg.root, targets)
        r = next(r for r in results if (r.file, r.qualname) == (file, qualname))
        with ledger.locked(cfg.state_dir) as data:
            if path.read_text(errors="replace") != text or (declaration_for(data, file, qualname) or {}).get("scope") != r.scope:
                return None  # edited or declared again meanwhile
            engine.record(cfg, data, [r])
            return r, next((f for f in reversed(data["findings"]) if f["kind"] == "behavior_difference" and f["file"] == file
                            and f["item"] == qualname and f["code_hash"] == r.code_hash), None)
    except Exception:  # noqa: BLE001 - the declaration stands; the next check applies it
        return None


def _recheck_text(cfg, file: str, qualname: str, reopened: set) -> str:
    """What the check just made says. reopened: ids of the findings an earlier declaration had accepted."""
    from runner import diff
    got = _recheck(cfg, file, qualname)
    judged = got[1]["id"] if got and got[1] and got[0].status == diff.DIFFERENT else None
    left = [f["id"] for f in ledger.load(cfg.state_dir)["findings"] if f["id"] in reopened - {judged} and f["state"] == "open"]
    again = (f" Accepted under an earlier declaration and open again, because nothing has judged it under this scope: {', '.join(left)}."
             if left else "")
    if got is None:
        return "It has not been applied to any difference yet; the next check of this function applies it." + again
    r, finding = got
    if r.scope_only or (r.status == diff.DIFFERENT and finding is not None and finding["state"] != "intended"):
        head = f"Checked now [{finding['id']}]: " if finding else "Checked now: "
        lines = [head + r.scope_note + "."]
        if not r.scope_only:
            lines += ["  " + diff._difference_line(d) for d in r.differences[:diff.MAX_SHOWN]]
            lines.append("These stay reported. Revise the code, or declare again with a scope that covers them if they are intended too.")
        slow = diff.slowdown_outside(r)
        if slow is not None:
            lines.append(f"Recorded apart, because the scope does not cover it: {diff.slowdown_text(slow.slowdowns[0])}.")
        return "\n".join(lines) + again
    said = [r.scope_note or r.reason or r.status] + ([diff.slowdown_text(r.slowdowns[0])] if r.status == diff.SLOWDOWN and r.slowdowns else [])
    return f"Checked now: {'. Separately, '.join(said)}.{again}"


def declare(cfg, function: str, description: str, examples: list[dict], scope: str = "") -> str:
    """Check the examples now, store the declaration, mark open differences in the function as intended if they hold.
    With a scope every example must lie inside it, and the function is checked again to sort its differences."""
    if not examples:
        raise IntentError("give at least one example: {\"call\": \"f(1)\", \"returns\": \"2\"}")
    file, qualname = resolve(cfg, function)
    params = _params(cfg, file, qualname)
    scope = parse_scope(cfg, file, qualname, scope or "")
    items = [parse_example(qualname, params, e) for e in examples[:20]]
    checked = run_examples(cfg, file, qualname, items, scope)
    outside = [c for c in checked if scope and not c["scope"]["in"]]
    if outside:
        raise IntentError(f"every example must lie inside the scope `{scope}`, and {len(outside)} of {len(checked)} do not: "
                          + "; ".join(c["call"] + (f" ({c['scope']['why']})" if c["scope"]["why"] else "") for c in outside[:5])
                          + (". No scope can be applied to this function as it is; declare the change without one"
                             if any(lg_scope.HIDDEN in c["scope"]["why"] for c in outside) else
                             ". Widen the scope or leave these examples out" if any(not c["scope"]["why"] for c in outside) else
                             ". The scope gives no answer for them: change it, or leave these examples out"))
    ok = all(c["ok"] for c in checked)
    key = f"{file}::{qualname}"
    with ledger.locked(cfg.state_dir) as data:
        data.setdefault("declarations", {})[key] = {"description": description.strip()[:500], "examples": items,
                                                    "time": dt.datetime.now().isoformat(timespec="seconds"), "held": ok, **({"scope": scope} if scope else {})}
        marked, reopened = 0, set()
        mine = [f for f in data["findings"] if f["kind"] == "behavior_difference" and f["file"] == file and f["item"] == qualname]
        if scope:
            # What an earlier declaration accepted is not known to lie inside this scope: open until a check has judged it.
            for f in mine:
                if f["state"] == "intended":
                    f["state"] = "open"
                    reopened.add(f["id"])
            data["stop_blocked_for"] = [i for i in data.get("stop_blocked_for") or [] if i not in reopened]
        elif ok:
            for f in mine:
                if f["state"] == "open":
                    f["state"], f["intent"] = "intended", description.strip()[:500]
                    f.pop("scope", None)
                    f.pop("scope_note", None)
                    marked += 1
    lines = [f"Declared change to {key}: {description.strip()}"]
    lines += [f"  {'ok  ' if c['ok'] else 'FAIL'} {c['call']}: expected {c['expected']}, got {c['got']}" for c in checked]
    if ok and scope:
        lines.append(f"All {len(checked)} examples hold on the current code and lie inside the scope `{scope}`. Differences in {qualname} are now "
                     "recorded as intended only on calls where the scope is true, while these examples keep holding. Any other difference is "
                     "still reported. The developer sees this declaration in the report.")
        lines.append(_recheck_text(cfg, file, qualname, reopened))
    elif ok:
        lines.append(f"All {len(checked)} examples hold on the current code. Differences in {qualname} are now recorded as intended "
                     f"while these examples keep holding{f'; {marked} open difference(s) marked intended' if marked else ''}. "
                     "Differences in other functions are still reported. The developer sees this declaration in the report.")
    else:
        lines.append("Not every example holds, so nothing was marked intended. Fix the code or the examples and declare again."
                     + (f" Accepted under an earlier declaration and open again: {', '.join(sorted(reopened))}." if reopened else ""))
    return "\n".join(lines)


def declaration_for(data: dict, file: str, qualname: str) -> dict | None:
    return (data.get("declarations") or {}).get(f"{file}::{qualname}")
