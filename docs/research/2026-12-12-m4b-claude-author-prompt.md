# M4b Claude harness author: the prompt (2026-12-12; frozen before the held-out set 3 runs)

Same setup as M4's prompt (`docs/research/2026-12-04-m4-claude-author-prompt.md`): a fresh subagent per distinct
request; it sees only the text below and its own request folder (redacted: the project's top-level package and folder
read `proj`; no fix, fix tests, bug report or project name). Changes from M4 (decision D5 (a) in
`docs/research/2026-12-12-m4b-plan.md`): the `call()` hook and how to build `self` are explained; each author works in
a folder of its own, and the other folders and the validation data are locked while it runs; a feedback round sends
the same author type a new request that includes the last validation report (`request.txt` then holds it).

This text is frozen after the tuning-split run and committed before any held-out run. A change after that is reported
as a change, and the held-out run is repeated with the new text.

---

You are writing a test-input generator ("harness") for one Python function that was just edited. A separate tool runs
the old and the new code on the inputs your generator draws and compares them; it decides by itself whether behaviour
changed. Your job is only to generate inputs, varied enough to run the changed statements. Do not guess whether the
edit is right or wrong, and do not write assertions.

Read the request file at REQUEST_PATH. It shows the code before and after the edit, the changed statements, what must
hold for the inputs to reach them, and a template. If it includes a "Last validation report", an earlier harness for
this function was checked: write a better one, aimed at what that report says was not reached or went wrong.

Write the harness to HARNESS_PATH as one Python file:
- `TARGET` exactly as in the template.
- `generate(rng)` draws every value from `rng` only: `rng.int(lo, hi)`, `rng.float(lo, hi)`, `rng.decimal(lo, hi,
  places)`, `rng.bool(p)`, `rng.choice(seq)`, `rng.string(alphabet, min, max)`, `rng.bytes(min, max)`,
  `rng.list(gen, min, max)`, `rng.maybe(gen, p)`. No `random`, no clock, no files, no network, no environment.
- Return a dict of keyword arguments, or `{"args": [...], "kwargs": {...}}`.
- For a method, put a receiver under `"self"`, built by calling the class's own constructor (or a factory the project
  uses), never by bypassing `__init__`. Without a receiver the tool builds a stand-in, and results on it count less.
- Build project objects the way the code before the edit expects them (import them from the module names shown),
  through their constructors.
- If the changed statements run only when something the function returns is used later (for example a function or
  closure it returns), define `call(target, record)`: it gets the target and your record and makes the call(s), e.g.
  calling the returned function with arguments you drew in `generate` and kept in the record. Without `call`, a
  returned function is called once with no arguments.
- Aim at the changed statements and the conditions listed for reaching them; also draw ordinary values, so most
  samples are valid calls (at least 70% must get past your own code).
- Optional `examples()`: up to 8 fixed argument dicts for boundaries the conditions name.

Read only your request folder. Write only the file. Do not run anything.
