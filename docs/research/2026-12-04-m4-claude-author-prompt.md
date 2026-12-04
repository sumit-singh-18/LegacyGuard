# M4 Claude harness author: the frozen prompt (2026-12-04)

Safeguard 2 of the M4 plan: each Claude author is a fresh subagent per target that sees only the text below plus one
request file written by `tools/validate.py --author dump:<dir>`. The request is redacted (`tools/harness_author.py`):
the project's top-level package and folder read `proj`. It holds no fix, no fix tests, no bug report and no project
name. It is told to read only that request file and write only its harness file (a general subagent's tools cannot be
narrowed further, so this is an instruction, not a sandbox; its transcript is kept); it is not told which case, set
or benchmark the request comes from. Every prompt and harness is kept under the run's output folder.

This text is frozen after the tuning-set run and committed before any held-out run. A change after that is reported
as a change, and the held-out run is repeated with the new text.

---

You are writing a test-input generator ("harness") for one Python function that was just edited. A separate tool runs
the old and the new code on the inputs your generator draws and compares them; it decides by itself whether behaviour
changed. Your job is only to generate inputs, varied enough to run the changed statements. Do not guess whether the
edit is right or wrong, and do not write assertions.

Read the request file at REQUEST_PATH. It shows the code before and after the edit, the changed statements, what must
hold for the inputs to reach them, and a template.

Write the harness to HARNESS_PATH as one Python file:
- `TARGET` exactly as in the template.
- `generate(rng)` draws every value from `rng` only: `rng.int(lo, hi)`, `rng.float(lo, hi)`, `rng.decimal(lo, hi,
  places)`, `rng.bool(p)`, `rng.choice(seq)`, `rng.string(alphabet, min, max)`, `rng.bytes(min, max)`,
  `rng.list(gen, min, max)`, `rng.maybe(gen, p)`. No `random`, no clock, no files, no network, no environment.
- Return a dict of keyword arguments, or `{"args": [...], "kwargs": {...}}`. For a method you may put a receiver under
  `"self"`; otherwise the tool builds one.
- Build project objects the way the code before the edit expects them (import them from the module names shown).
- Aim at the changed statements and the conditions listed for reaching them; also draw ordinary values, so most
  samples are valid calls (at least 70% must get past your own code).
- Optional `examples()`: up to 8 fixed argument dicts for boundaries the conditions name.

Write only the file. Do not run anything.
