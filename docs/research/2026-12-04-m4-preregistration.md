# M4 pre-registration (2026-12-04): fixed before any held-out run

Safeguard 4 of the M4 plan (`docs/research/2026-12-04-m4-plan.md`): the gate, the held-out list, the type-C rule and
cases, and the Claude author prompt are committed here before any run on them. A fail is reported as a fail. The tuned
values (safeguard 3) go into `docs/research/<date>-m4-frozen.md` after the tuning run, also before any held-out run.

## Gate (D6 (a))

Go to M5 only if both hold:
1. Held-out set 2, without the fix's tests, **scripted (no-model) author**: at most **5 of 9** cases unchecked, taking
   the median over **3 runs** per case (safeguard 5). Run 4 and M0 had 8 of 9.
2. **No new false alarm on type-C cases**: no case in `typec-holdout` reads DIFFERENT. Every DIFFERENT on any type-C
   case is listed with its counterexample for the user's hand check (safeguard 7); one the user confirms as a real
   behaviour change by rope (not a false alarm) is reported as such, not dropped.
Claude-author results are a secondary column with a training-data contamination caveat (BugsInPy is public); they
never decide the gate (safeguard 1). Before any held-out run, the one-off macOS 3.10 false alarm in the M3 top-up test
is explained or shown not to recur (safeguard 6).

## Files and hashes (sha256, first 16 hex)

| What | File | Hash |
|---|---|---|
| Held-out set 2 (9 bugs, frozen since 2026-11-18) | `tools/validation/holdout2.yaml` | cf0fa8ea7bbd5886 |
| Tuning set | `tools/validation/manifest.yaml` | a6282bd9c58a7113 |
| Type-C rule | `tools/typec.py` (docstring) | 65e5b451b73ef4da |
| Type-C cases (43) | `tools/validation/typec.yaml`, `tools/validation/typec-patches/` | 0aaa139c3e7f8f17 |
| Scripted author | `tools/harness_author.py` | cf5d2e327dedb719 |
| Claude author prompt | `docs/research/2026-12-04-m4-claude-author-prompt.md` | 6d75a350331d8744 |

## Type-C cases as built

rope 1.16.0. 45 cases, not the plan's 60: youtube-dl 10 and tqdm 10 (`typec-tuning`); ansible 10, fastapi 10, scrapy 5
(`typec-holdout`; scrapy's touched files hold only 5 eligible functions); thefuck 0 (no function of 5 or more
statements in the touched files). While building the rule, rope 1.16.0's inline-local was found to drop parentheses
(`v = a + b` inlined into `v * 2` gave `a + b * 2`); the rule now inlines only atomic values. Other rope
operations are not proven behaviour-preserving; a DIFFERENT on a type-C case is read by hand before it counts.

## Change on the tuning split (2026-12-04, before any held-out run)

The first tuning run found rope renaming a local into part of a generator expression that binds the same name
(typec-tqdm-05; details in `docs/research/2026-12-04-m4-frozen.md`). The rule now leaves alone any local that a nested
scope mentions, and every case was rebuilt: **43 cases** (youtube-dl 10, tqdm 9 in `typec-tuning`; ansible 10, fastapi
9, scrapy 5 in `typec-holdout`). The hashes above are of the rebuilt rule and cases; the first build (45 cases, commit
3228cc8) is superseded. No held-out type-C case had been run.

## Safeguard 6 met (2026-12-04, before any held-out run)

The M3 top-up false alarm was explained: a harness-drawn int equal to a process id was masked on one side only (the
collision set did not see harness-built arguments). Fixed in c9f4506 with a test that fails without the fix. A separate
CI break the same day (every FastAPI test request answered 500) came from opentelemetry-api 1.46.0 under FastAPI's
telemetry, not from the guard; dev requirements cap it (035d89f), and CI on 035d89f was green on all six jobs. The
held-out runs use guard commit 035d89f; neither change touches a frozen value, the gate, the case lists or the author.
