"""Developer controls: waive, pin, mode, status (FR-19, FR-22 to FR-25)."""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

_STARTED = time.monotonic()  # characterize's 90 s deadline counts from here (after the venv re-exec)


def _cfg():
    from guardlib import config as cfgmod
    from guardlib import projects
    try:
        cfg, note = projects.for_command(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    except cfgmod.ConfigMissing:
        sys.exit("LegacyGuard is not set up here: this folder is not a Python git project, and no project inside it is guarded.")
    except cfgmod.ConfigError as exc:
        sys.exit(f"LegacyGuard config is invalid: {exc}")
    if note:
        print(note + "\n")
    return cfg


def cmd_status(args) -> int:
    from guardlib import ledger, report
    cfg = _cfg()
    print(report.render(ledger.load(cfg.state_dir), cfg))
    return 0


def cmd_waive(args) -> int:
    from guardlib import ledger, waivers
    cfg = _cfg()
    reason = (args.reason or "").strip()
    if not reason:
        sys.exit('A waiver needs a reason: /legacyguard:waive <id> "<reason>"')
    with ledger.locked(cfg.state_dir) as data:
        f = ledger.find(data, args.id)
        if f is None:
            sys.exit(f"{args.id}: no such finding in this session. /legacyguard:status lists them.")
        if f["kind"] not in ("behavior_difference", "contract_break", "slowdown"):
            sys.exit(f"{f['id']} is {f['status']}; only behavior differences, contract breaks and slowdowns can be waived.")
        waivers.add(cfg, f, reason)
        f["state"] = "waived"
    print(f"Waived {f['id']} ({f['subject']}). It stays quiet until this code changes. Recorded in .legacyguard/waivers.json.")
    return 0


def cmd_mode(args) -> int:
    from guardlib import config as cfgmod
    cfg = _cfg()
    if args.mode not in cfgmod.MODES:
        sys.exit(f"Mode must be one of {', '.join(cfgmod.MODES)}.")
    path = cfgmod.config_path(cfg.root)
    text = path.read_text()
    new, n = re.subn(r"^mode:.*$", f"mode: {args.mode}", text, flags=re.M)
    path.write_text(new if n else f"mode: {args.mode}\n{text}")
    print(f"Mode is now {args.mode}. It applies to the next edit.")
    return 0


def cmd_pin(args) -> int:
    """One of the two guard writes outside .legacyguard/ (with /legacyguard:characterize), and only on this explicit
    developer command (D-028)."""
    from guardlib import ledger
    from guardlib.pytestgen import build_pinned_test
    cfg = _cfg()
    data = ledger.load(cfg.state_dir)
    f = ledger.find(data, args.id)
    if f is None:
        sys.exit(f"{args.id}: no such finding in this session.")
    if f["kind"] != "behavior_difference" or not f.get("counterexamples"):
        sys.exit(f"{f['id']} has no counterexample to pin.")
    try:
        source = build_pinned_test(f, cfg)
    except ValueError as exc:
        sys.exit(f"{f['id']} cannot be pinned: {exc}.")
    out = Path(cfg.root) / "tests" / "legacyguard" / f"test_pinned_{f['id'].replace('-', '_')}.py"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(source)
    print(f"Wrote {out.relative_to(cfg.root)}. It replays {f['counterexamples'][0]['call']} and expects {f['counterexamples'][0]['before']}.")
    return 0


FORCE_WORDS = ("", "force", "--force")


def cmd_characterize(args) -> int:
    """Characterization tests for a file or one function (Sprint 7.7). With cmd_pin, the only guard writes outside
    .legacyguard/, and only on this explicit developer command (D-028)."""
    from guardlib import characterize
    word = (args.force or "").strip() or ("--force" if getattr(args, "force_flag", False) else "")
    if word not in FORCE_WORDS:
        sys.exit(f"characterize: {word!r} is not understood; the only option after the target is force.")
    cfg = _cfg()
    rel, qualname = characterize.split_target(args.target or "")
    try:
        report = characterize.run(cfg, rel, qualname, force=bool(word), started=_STARTED)
    except characterize.Refused as exc:
        sys.exit(str(exc))
    except Exception as exc:  # noqa: BLE001 - the final file is untouched (the candidate is deleted on the way out)
        sys.exit(f"characterize stopped: {type(exc).__name__}: {exc}")
    print(characterize.render_report(report))
    return 0


def cmd_backtest(args) -> int:
    """No Claude involved: replays real commits and planted bugs through the guard's checks (FR-28)."""
    import json
    from guardlib import backtest
    from indexer.coverage_map import build, load_harvest
    from indexer import db
    cfg = _cfg()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.harvest:
        os.environ["LG_HARVEST_MAX"] = "10"
        from indexer.coverage_map import run_suite
        code, tail, _ = run_suite(cfg, timeout=args.harvest_timeout, extra_args=args.harvest)
        print(f"harvest: tests exit {code}; {tail}")
    harvest = load_harvest(cfg)
    print(f"harvest has {len(harvest)} functions, {sum(len(v['inputs']) for v in harvest.values())} calls")
    if args.bugs:
        r = backtest.planted(cfg, Path(args.bugs), harvest, out / "planted.json")
        print(json.dumps({k: v for k, v in r.items() if k != "bugs"}))
    if args.commits:
        r = backtest.replay(cfg, args.commits, tuple(args.prefix), harvest, out / "replay.json")
        print(json.dumps(r["summary"], indent=1))
    return 0


def cmd_map(args) -> int:
    from guardlib import ledger, sessionmap
    cfg = _cfg()
    path = sessionmap.write(cfg, ledger.load(cfg.state_dir))
    print(f"Wrote {path.relative_to(cfg.root)}. Open it in a browser: {path}")
    if args.open:
        import webbrowser
        webbrowser.open(path.as_uri())
    return 0


def register(sub) -> None:
    p = sub.add_parser("map", help="write this session's blast radius map")
    p.add_argument("--open", action="store_true", help="also open it in the default browser")
    p.set_defaults(fn=cmd_map)
    p = sub.add_parser("backtest", help="replay real commits and planted bugs (no Claude)")
    p.add_argument("--commits", type=int, default=0)
    p.add_argument("--prefix", nargs="*", default=["src/", "tests/"])
    p.add_argument("--bugs")
    p.add_argument("--out", default="backtest-results")
    p.add_argument("--harvest", nargs="*")
    p.add_argument("--harvest-timeout", type=int, default=1500)
    p.set_defaults(fn=cmd_backtest)
    p = sub.add_parser("status", help="findings, mode and prompts used")
    p.set_defaults(fn=cmd_status)
    p = sub.add_parser("waive", help="accept a finding, with a reason")
    p.add_argument("id")
    p.add_argument("reason", nargs="?")
    p.set_defaults(fn=cmd_waive)
    p = sub.add_parser("mode", help="advisory, guarded or strict")
    p.add_argument("mode")
    p.set_defaults(fn=cmd_mode)
    p = sub.add_parser("pin", help="write a regression test from a counterexample")
    p.add_argument("id")
    p.set_defaults(fn=cmd_pin)
    p = sub.add_parser("characterize", help="write characterization tests for a file or one function")
    p.add_argument("target", nargs="?", default="")
    p.add_argument("force", nargs="?", default="")  # the skill passes "$force", which is "" when omitted
    p.add_argument("--force", dest="force_flag", action="store_true")
    p.set_defaults(fn=cmd_characterize)
