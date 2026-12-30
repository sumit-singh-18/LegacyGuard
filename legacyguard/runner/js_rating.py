"""Assurance signals for a TS/JS result (research plan v1 sections 4.8 and 4.9): the record, strength and verdict that
runner.diff.set_verdicts gives a Python result, through the same guardlib.assurance.record and thresholds. No I/O, no run
of its own: it reads what the check already has.

A species is, as for Python, (old signature, new signature) of one compared generator sample: the changed lines it ran, how
the call ended, and a value-free shape of the result. `shape` reads the Node runner's canonical form (lgcanon.mjs), whose
own kinds assurance.shape does not know. It is finer than that one in one point: a plain object, which stands for Python's
dict and for its small classes alike, shows the names of its fields and the kind of each. A finer shape can only split
behaviours, so it never raises a rating. As there, nothing below the second level is looked at.

Where the Node check knows less than the Python one, the rating is lowered, never raised:
- a sample whose result was read in part only (`partial`) is a behaviour seen once, whatever it looks like;
- a call whose difference the edit's own form explained (`overlooked`) does not count (NodeResult.counted): the others must
  reach every changed line and return a value by themselves, or the pass is weak;
- when only calls replayed from the project's tests gave the pass, the samples did not reach every changed line and are
  left out: bugs planted on variations of those calls count (js_live._vary), without them the pass is weak;
- the inputs noticed none of diff.BLIND_PLANTED planted bugs: untested for Python, here weak, since no status changes;
- the reach of a line is known only roughly (`reach_note`): never strong."""
from __future__ import annotations

import json

from guardlib import assurance

# The kinds lgcanon.mjs writes. tests/test_ts_ratings.py reads them from its text, so that a new one cannot be forgotten.
PLAIN = ("undefined", "hole", "deep", "cycle", "promise", "unread", "rest")  # nothing more to tell
NAMED = ("callable", "class")
TEXTS = ("symbol", "regexp")
NUMBERS = ("typed", "buffer")
KINDS = frozenset(("v", "bool", "float", "bigint", "js_date", "list", "set", "map", "dict", "obj", "error", *PLAIN, *NAMED, *TEXTS, *NUMBERS))


def _kind(c) -> str:
    """What `typeof` and the class tell of one value."""
    t, v = c.get("t"), c.get("v")
    if t == "v":
        return "null" if v is None else "string" if isinstance(v, str) else "number"
    return "number" if t == "float" else f"{t} {c.get('cls') or ''}".strip()


def _fields(state) -> tuple:
    """The names of an object's fields with the kind of each."""
    pairs = (state or {}).get("v") if (state or {}).get("t") == "dict" else None
    return tuple(sorted((k["t"] if k["t"] == "rest" else f"{k['t']} {k.get('v')}", _kind(x)) for k, x in pairs or []))


def _inner(items, depth: int, read) -> tuple:
    return tuple(sorted({repr(read(x)) for x in items})) if depth < 1 else ()


def shape(c, depth: int = 0) -> tuple:
    """assurance.shape for a value of lgcanon.mjs. An unknown kind keeps its whole text: too many behaviours are seen, too few not."""
    if not isinstance(c, dict) or c.get("t") not in KINDS:
        return ("unknown", json.dumps(c, sort_keys=True, default=repr))
    t, v = c["t"], c.get("v")
    if t in ("v", "float", "bigint"):
        return assurance.shape(c)
    if t == "bool":
        return (t, v)
    if t == "js_date":
        return (t, v == "Invalid Date")
    if t in NAMED:
        return (t, v)
    if t in TEXTS:
        out: tuple = (t, assurance._bucket(len(v or "")))
    elif t in NUMBERS:
        out = (t, v) if isinstance(v, str) else (t, assurance._bucket(len(v or [])), _inner(
            v or [], 0, lambda x: x.get("t") if isinstance(x, dict) else assurance._number(x)))
    elif t in ("list", "set"):
        out = (t, assurance._bucket(len(v or [])), _inner(v or [], depth, lambda x: shape(x, depth + 1)))
    elif t in ("dict", "map"):
        out = (t, assurance._bucket(len(v or [])), _inner(v or [], depth, lambda p: (shape(p[0], depth + 1), shape(p[1], depth + 1))))
        if t == "dict":
            out += (_fields(c),)
    elif t == "obj":
        out = (t, shape(c.get("state"), depth + 1) if depth < 1 else (), _fields(c.get("state")))
    elif t == "error":
        out = (t, c.get("ctor"), assurance._bucket(len(v or "")), _fields(c.get("state")))
    else:
        out = (t,)
    return (*out, c.get("cls"), _fields(c.get("own")))


def _ending(o: dict) -> tuple:
    if o.get("k") == "return":
        return ("return", shape(o.get("v")))
    if o.get("k") == "raise":
        return (f"raise:{o.get('type')}", o.get("ctor"), shape(o["own"]) if o.get("own") else ())
    return (o.get("k") or "?",)


def signature(o: dict, changed) -> tuple:
    """One tree's signature of a sample. `awaited`: the call gave a promise, whose outcome this is."""
    return (tuple(sorted(set(o.get("lines") or ()) & set(changed))), bool(o.get("awaited")), repr(_ending(o)),
            repr(_ending(o["then"])) if o.get("then") else "")


def species(old: dict, old_lines, new: dict, new_lines) -> tuple:
    return (signature(old, old_lines), signature(new, new_lines))


def samples(items: list, res, old_lines, new_lines) -> list:
    """The species of each compared generator sample. Only seeded harness items count, as for Python."""
    old, new = res.outcomes.get("old_a") or [], res.outcomes.get("new") or []
    return [("read in part", i) if old[i].get("partial") or new[i].get("partial") else species(old[i], old_lines, new[i], new_lines)
            for i in res.counted if i < len(items) and items[i].get("harness") and "seed" in items[i]]


def _reached(res, old_lines, new_lines, positions) -> bool:
    ran = ({ln for i in positions for ln in res.outcomes[side][i].get("lines") or ()} for side in ("old_a", "new"))
    return all(set(lines) <= got for lines, got in zip((old_lines, new_lines), ran))


def _alone(res, old_lines, new_lines) -> bool:
    """The calls that count give the pass without those that differed in something overlooked."""
    return _reached(res, old_lines, new_lines, res.counted) and any(res.outcomes["old_a"][i].get("k") == "return" for i in res.counted)


def _left_out(items: list, res, old_lines, new_lines) -> dict:
    """What assurance.text says about compared samples that a pass from replayed calls does not rest on."""
    mine = [i for i in res.counted if i < len(items) and items[i].get("harness") and "seed" in items[i]]
    why = "did not give this pass" if _reached(res, old_lines, new_lines, mine) else "did not reach every changed line"
    return {"left_out": f"the {len(mine)} generator samples {why} and were left out"} if mine else {}


def rate(r, run: tuple | None) -> None:
    """Fill r.assurance, r.strength and r.verdict. run: (items, NodeResult, old lines, new lines) of the inputs the guard built,
    or None when none ran."""
    from runner import diff
    passed = r.status == diff.DONE
    built = bool(run and not r.via and run[1].outcomes)
    replayed = passed and not r.via and not (built and run[1].status == "verified")  # calls of the project's tests gave the pass
    if built or passed:
        r.assurance = assurance.record(samples(*run) if built and not replayed else [], passed, r.mutants_killed, r.mutants_total)
        if built and replayed:
            r.assurance.update(_left_out(*run))
    if passed:
        strength = r.assurance["strength"]
        if r.overlooked and (replayed or built and not _alone(*run[1:])) or r.mutants_total >= diff.BLIND_PLANTED and not r.mutants_killed:
            strength = "weak"
        elif strength == "strong" and r.reach_note:
            strength = "moderate"
        r.strength = r.assurance["strength"] = strength
    r.verdict = assurance.verdict(r.status, r.reason, intended=r.scope_only, strength_label=r.strength or None)
