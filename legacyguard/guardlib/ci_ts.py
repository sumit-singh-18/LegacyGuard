"""The TypeScript/JavaScript part of CI mode (guardlib/ci.py): changed files get the behavioral check of an edit.

The base worktree gets the packages and generated files of its side from guardlib/node_base.py, as a session's baseline does. A
package or file that is not there makes a function untested, never different (runner/js_load.py)."""
from __future__ import annotations

from pathlib import Path

import lang
from guardlib import baseline, engine, node_base
from runner import diff, live, node_diff

TOO_OLD = "the installed Node.js is too old (LegacyGuard needs 22.18 or later)"
NO_GRAMMARS = ("The changed files were not checked: LegacyGuard's own environment lacks tree-sitter-typescript or tree-sitter-javascript "
               "(legacyguard/requirements.txt)")


def changed_files(cfg, base: str) -> list[str]:
    """The changed TS/JS files that the hooks would guard."""
    return [n for n in node_base.names(cfg.root, "diff", "--name-only", "-z", base) if n.endswith(engine.NODE_EXTS) and engine.is_guarded_source(cfg, n)]


def no_grammars(cfg, base: str) -> str:
    """The note for changed TS/JS files when this Python has no parser for them, or ""."""
    if lang.get("typescript") is not None:
        return ""
    return NO_GRAMMARS if node_base.names(cfg.root, "diff", "--name-only", "-z", base, "--", *(f"*{e}" for e in engine.NODE_EXTS)) else ""


def prepare(cfg, target: Path, base: str) -> list[str]:
    """Packages and generated files for the base worktree; what could not be done, as notes. The functions concerned are then untested."""
    unchanged = node_base.Unchanged(cfg.root, lambda: node_base.names(cfg.root, "diff", "--name-only", "--no-renames", "-z", base))
    failed, left = node_base.prepare(cfg, target, unchanged)
    return failed + [f"too large, or too many files, to copy into the version before the change: {', '.join(left[:5])}" + (f" and {len(left) - 5} more" if len(left) > 5 else "")] * bool(left)


# ---------------------------------------------------------------- the check

def _add_reads(own, reader) -> None:
    """`own`, a function edited itself or a reader of a constant changed in one file, also reads one changed in another file:
    the lines that read it are to run as well."""
    if own.via:
        own.via, own.callees = f"{own.via}, {', '.join(reader.callees)}", [*own.callees, *reader.callees]
        own.callee_old_gate = own.callee_old_gate + [g for g in reader.callee_old_gate if g not in own.callee_old_gate]
        own.callee_new_gate = own.callee_new_gate + [g for g in reader.callee_new_gate if g not in own.callee_new_gate]
    own.old_gate = sorted([*own.old_gate, *(g for g in reader.old_gate if g not in own.old_gate)])
    own.new_gate = sorted([*own.new_gate, *(g for g in reader.new_gate if g not in own.new_gate)])
    own.edit_text = tuple("\n".join(x for x in pair if x) for pair in zip(own.edit_text or ("", ""), reader.edit_text or ("", "")))
    own.tables = [*own.tables, *reader.tables]


READS = "reads the constant "


def plan(cfg, files: list[str], results: list, notes: list) -> list[list]:
    """The targets per changed file, as the hooks pick them for an edit of that file (engine.targets_for). A function edited
    itself is judged as such, whichever other file it depends on; any other function is run once, for the first file that
    leads to it (as Python callers). Those past the hooks' limit per file are added to `results` as untested, a file that
    cannot be read this way to `notes`."""
    per_file = []
    for rel in files:
        try:
            targets = engine.targets_for(cfg, rel, {"findings": []})
            changed = lang.for_path(rel).changed_targets(rel, *(_text(root, rel) for root in (baseline.baseline_dir(cfg), cfg.root)))
        except Exception as exc:  # noqa: BLE001 - one file takes no other file's check with it, and is named
            notes.append(f"`{rel}` was not checked: reading it failed ({type(exc).__name__}: {str(exc)[:200]})")
            continue
        per_file.append(targets)
        kept = {t.qualname for t in targets if t.file == rel and not t.via}
        for t in changed:
            if t.qualname not in kept:
                results.append(diff.Result(rel, t.qualname, diff.UNTESTED, t.code_hash,
                                           reason=f"not run: over the limit of {diff.MAX_FUNCTIONS} changed functions per file"))
    seen = {(t.file, t.qualname): t for targets in per_file for t in targets if not t.via}
    seen.update({(r.file, r.qualname): None for r in results if (r.file, r.qualname) not in seen})
    out = []
    for targets in per_file:
        mine = []
        for t in targets:
            other = seen.setdefault((t.file, t.qualname), t)
            if other is t:
                mine.append(t)
            elif other is not None and t.via.startswith(READS) and (not other.via or other.via.startswith(READS)):
                _add_reads(other, t)
        out.append(mine)
    return out


def check(cfg, out, base_dir: str, root: str, files: list[str]) -> None:
    """Adds the results for the changed TS/JS files, and their lines in the new code, to the Outcome."""
    results: list = []
    stale = next((n for n in out.node_notes if n.startswith(node_base.NOT_LINKED)), "")
    for targets in plan(cfg, files, results, out.node_notes):
        if not targets:
            continue
        if stale:  # the old code could find the changed packages
            results += node_base.untested(targets, stale)
            continue
        try:
            results += diff.run(cfg, base_dir, root, targets)
        except Exception as exc:  # noqa: BLE001 - one file's check that fails takes no other result with it, and is named
            results += [diff.Result(t.file, t.qualname, diff.UNTESTED, t.code_hash, reason=f"the check failed ({type(exc).__name__}: {str(exc)[:200]})",
                                    via=t.via, via_file=t.via_file, callees=list(t.callees)) for t in targets]
    old_node = bool(node_diff.node()) and not node_diff.typescript_support()
    lines: dict = {}
    for r in results:
        if old_node and r.status == diff.UNTESTED and r.reason.startswith(node_diff.NONE_RAN):
            r.reason = TOO_OLD
        if r.file not in lines:
            lines[r.file] = {s.qualname: s.line_start for s in lang.for_path(r.file).symbols(_text(root, r.file) or "")[0]}
        out.lines[f"{r.file}::{r.qualname}"] = lines[r.file].get(r.qualname, 1)
    out.results += results


def _text(root, rel: str) -> str | None:
    try:
        return (Path(root) / rel).read_text()
    except (OSError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------- the report

def notes(r) -> list[str]:
    """What the hooks' note says about a TS/JS result beyond the report's ordinary line; nothing for a Python file."""
    if not r.file.endswith(engine.NODE_EXTS):
        return []
    replayed = live.text(r)
    replayed = replayed[:1].lower() + replayed[1:]
    if r.status == diff.DONE:
        return [x for x in (f"the inputs {diff.reached_text(r)}" if r.statements_total else "", replayed) if x]
    if r.status == diff.UNTESTED:
        return [x for x in (replayed,) if x]
    return [r.unreached_note] if r.unreached_note else []


SHOWN = 300  # (guess) characters of one side of a difference: an object with all its fields can take thousands


def shown(r, d: dict) -> dict:
    """The difference as the report shows it. TS/JS: on one line, long texts cut to the place where the two sides part."""
    if not r.file.endswith(engine.NODE_EXTS):
        return d
    call, a, b = (" ".join(str(d[k]).split("\n")) for k in ("call", "before", "after"))
    if max(len(a), len(b)) > SHOWN:
        at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        start = max(0, at - SHOWN // 3)
        head = f"{a[:min(start, 60)]} ... " if start else ""
        a, b = (head + x[start:start + SHOWN - 60] + (" ..." if len(x) > start + SHOWN - 60 else "") for x in (a, b))
    return {**d, "call": call if len(call) <= SHOWN else call[:SHOWN] + " ...", "before": a, "after": b}
