# Held-out validation set 3 (chosen 2026-12-12, never used for tuning): the M4b gate set

Chosen by Claude on 2026-12-12, after the user's decision D1 (c) in `docs/research/2026-12-12-m4b-plan.md`. Chosen
**before any M4b code was written** and before any LegacyGuard run on these bugs. Manifest:
`tools/validation/holdout3.yaml`. Reported apart from the tuning set and held-out sets 1 and 2.

**Weaker than sets 1 and 2, stated up front.** BugsInPy has no unused project left (set 2's walk found that only
ansible, fastapi and scrapy still qualified after set 1). So set 3 continues set 2's walk in the same three projects.
Claude read these projects' code while diagnosing M4's failures on set 2. The M4b fixes (A1 to A4) are general and
are tuned only on the tuning split. Still, set 3 is not independent of the person building those fixes. A second,
cleaner set mined from other projects (D1 (b)) will be reported apart, never as a gate number.

Unlike set 2, this set was **not** reviewed by a separate reviewer agent, and no user check was asked for. The
"How it is reached" column comes from reading the patches and the code at the buggy commit. None of those calls was
run. Running them would mean running these bugs before the gate.

Source of every row: BugsInPy snapshot `11c5f1eea954a42132cfd06bf257766a7963e0fd` (the same as set 2), cloned to
`~/lg-validation/bugsinpy` (`bug.info`, `bug_patch.txt`).

## Criteria

These are set 2's C1 to C5, unchanged, plus one rule taken from set 2's setup:

- **C1 Hashes.** The patch applied to the buggy commit's files gives exactly the fixed commit's files. Checked by
  script for every pick (`git archive` of the buggy commit, `patch -p1`, `cmp` against `git show` of the fixed commit).
- **C2 Imports on Python 3.10.** As in set 2. Added: **C2a**, the changed module's import chain (module-level
  imports, read statically, including `if`/`try` bodies) must not reach `ansible.constants`. Set 2's ansible 4 failed
  at setup for this reason: `ansible.constants` creates `~/.ansible/tmp` at import, and the sandbox refuses that. The
  rule came from a setup failure, not from any guard result.
- **C3 to C5** as in set 2 (compiled projects; reach by a direct in-memory call; a shared call that both versions
  accept).
- Whether LegacyGuard would detect the bug was never considered.

## Method

Continue set 2's walk. Rounds visit ansible, fastapi and scrapy in that order. Each round takes, from each project,
the next bug in numeric order (after set 2's picks) that meets the criteria. The cap is 3 per project. Set 2's
reserves that were never run (fastapi 5, scrapy 36) are next in the walk and are eligible. ansible 5 was run in set
2, so it is not. Replacement rule as in set 2: a pick that fails `--check-setup` is replaced by the next qualifying
bug of the same project. None was needed.

## Set (8 counted bugs, no control)

| # | Case | buggy | fixed | Changed function | How it is reached (read, not run) |
|---|---|---|---|---|---|
| 1 | ansible 7 | cd146b836e032df785ecd9eb711c6ef23c2228b8 | 4ec1437212b2fb3c313e44ed5a76b105f2151622 | `module_utils/network/eos/config/vlans/vlans.py` `generate_commands` | `generate_commands(10, {'name': 'a'}, {'name': 'b'})`: buggy also emits `no name` |
| 2 | ansible 9 | 9276dd2007a73172ed99ab5a56cded4298d3cd2b | 6f1bb37feb81acd99157f5ba0933fecd747015a2 | `modules/packaging/os/redhat_subscription.py` `Rhsm.subscribe_by_pool_ids` | `Rhsm(module).subscribe_by_pool_ids({'p1': None})` with an in-memory module object that returns canned pool listings and records `run_command` args. Buggy passes `'--quantity', None`. C4 judgement: passes (no subprocess, since the module object is in memory), but the difference shows only in what the module object recorded. The `main()` hunk is not reachable and not scored |
| 3 | ansible 10 | e368f788f71c338cd3f049d5d6bdc643a51c0514 | a4b59d021368285490f7cda50c11ac4f7a8030b5 | `modules/system/pamd.py` `PamdService.remove` (+ `PamdRule.__init__`) | remove the last rule of a two-rule service: buggy `AttributeError` |
| 4 | fastapi 5 | 7cea84b74ca3106a7f861b774e9d215e5228728f | 75a07f24bf01a31225ee687f3e2b3fc1981b67ab | `fastapi/utils.py` `create_cloned_field` | a response field whose model has a sub-model field: buggy does not clone the sub-model |
| 5 | fastapi 6 | 5db99a27cf640864b4793807811848698c5ff4a2 | 874d24181e779ebc6e1c52afb7d6598f863fd6a8 | `fastapi/dependencies/utils.py` `request_body_to_args` (async) | a form field typed plain `list` and a `FormData` with a repeated key: buggy keeps one value |
| 6 | fastapi 7 | cc4c13e4ae3f65fc76c23962b316df4a60e0c7e0 | 19c77e35bdde33aeec1eb2cfa680f95016492b69 | `fastapi/exception_handlers.py` `request_validation_exception_handler` (async) | a validation error whose `ctx` holds a `Decimal`: buggy raises `TypeError` while rendering |
| 7 | scrapy 36 | cb8140a42a27ede87b0880372024f2f1804618b8 | cf9be5344a89dd8e14f8241ec69de9c984ec1e05 | `scrapy/utils/misc.py` `create_instance` | a class whose `from_settings` returns None: buggy returns None, fixed raises `TypeError` |
| 8 | scrapy 37 | 1d5c270ce8caf954ce83c8db262e2a35707e0c5e | f701f5b0db10faef08e4ed9a21b98fd72f9cfc9a | `scrapy/http/request/__init__.py` `Request._set_url` | `Request('foo:bar')`: buggy accepts, fixed raises `ValueError` |

8 bugs, not 9: scrapy has only two qualifying bugs left (38 to 40 fail C2, as set 2 recorded), and the cap is not
waived. The gate threshold (D2 (a), "at most 5 of 9") is therefore applied as a share: **at most 4 of 8 unchecked**
(5/9 = 0.56, and 4/8 = 0.50 is the largest count of 8 at or below that share). Frozen now, before any run.

## Rejected (walk order, first failed criterion)

- **ansible 6** (C2a): `ansible/galaxy/collection.py`'s chain imports `ansible.constants`. The same check flags set
  2's ansible 4, as expected.
- **ansible 8** (C2a): `ansible/plugins/shell/powershell.py` imports `ansible.plugins`, which imports
  `ansible.constants`.
- **scrapy 38 to 40** (C2): an unguarded `collections` import, as recorded in set 2. Not re-checked.
- Walk end: ansible stopped at the cap after 10, fastapi at the cap after 7, and scrapy ran out after 37.

## Environment and setup check

Same pins as set 2. The fastapi rows pin `starlette>=0.12.9,<=0.12.9` in their own `pyproject.toml`, so they use set
2's starlette-0.12.9 venv (pydantic 1.9.0). Scrapy 36 is 2.1.0 and 37 is 1.7.0 (`six.PY2`-guarded `collections`
import in `item.py`). `--check-setup` on 2026-12-12 (`~/lg-validation/m4b-setup3.log`): **8 of 8 ready**. Every
changed module imported on both trees under sandbox-exec, Python 3.10.22.
