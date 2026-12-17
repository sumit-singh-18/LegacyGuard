# Live replay: results (2026-12-17)

**On 49 fresh bugs from 26 new projects, LegacyGuard found 16 with live replay and 9 without it. It left 19 unchecked instead of 30.**
No harness, no model, without the fix's own tests. Rules fixed before the run: [pre-registration](2026-12-17-live-replay-preregistration.md).

| Fresh set, guard 8e64f14, one run each | live replay on | off |
|---|---|---|
| found, by the pre-registered rule | **16 of 49** | 9 of 49 |
| of those, the example shown is clearly about the bug (Claude's reading) | 10 | 6 |
| missed: compared and called unchanged | 14 | 10 |
| unchecked | 19 | 30 |
| median / longest time per bug | 11.7 s / 43.5 s | 2.0 s / 19.3 s |

**False alarms, pre-registered run:** 1 of 152 edited functions (99 of them judged on live calls), edited without changing what they do.
One more alarm came on a function that was not edited (lark), from the older inputs.

## What was wrong in the design

Every input was treated as data: encoded, sent to another process and rebuilt. Objects that cannot make that trip (forms, graphs,
parsers, commands) left their functions unchecked, although the project's own tests build them. Live replay runs those tests on the old
and the new code and compares each call into the edited function where it happens. Then it forks at a few of those calls and changes one value.

## The other sides of it

- **More is called unchanged that is not.** 14 bugs were missed instead of 10, because functions that were unchecked are now compared.
  10 of the 14 passes were labelled "weak", 4 "moderate" (markdown-it-py 01d077a, voluptuous 44593ce, inflect 30cc087, pypdf 327d953).
- **Six found rows show a real difference, but not clearly the bug:** more-itertools (both), pyparsing 51560ca, mistune 18af19b,
  poetry-core 2d23cb5 and python-dotenv 7914148. In the last one, two of the three examples were noise (a `Path`'s own cache).
- **It costs time:** about 10 s more per check at the median. The hook runs in the background.
- **The first mined set flattered it.** There, live replay finds 14 of 27 without a harness (it was 4), but it was built while reading that set.

## Why 19 stayed unchecked

- Not every changed statement ran (lark 7d106df, sqlglot e257220, wheel, loguru 0c9c814, anyio 5a4ee36).
- The tests tried never called the function (pygments 2f0d713, sqlglot dae69ec, poetry-core 43d08bf, watchdog, both).
- The tests could not run in the sandbox or the environment (mistletoe 1ff9806, dateutil 2283058, beets 10afa46).
- Calls were seen but gave nothing to compare, or never the same twice (lark b974cae, pyjwt 9efc7a7, sphinx 5aff16e, build, both, anyio f94ec6b).

## Fixed after reading these results

Numbers after this point are **not clean** for this set.

- **Places are not behaviour.** An object that keeps a stack entry holds a line number, and any edit moves the lines below it (the pyparsing alarm).
- **A module is compared by name.** An object that refers to a module was read into the module's globals, the guard's own cache
  included (the lark alarm, older than live replay).
- **Standard-library slots are not read.** A `Path` fills its slots on first use (the python-dotenv noise).
- **A difference whose two texts read the same now says where it lies** ("differs at self.exprs[1].lshift_line.lineno").

Rerun with these fixes (not clean): the same 16 found, 14 missed, 19 unchecked. The three noisy projects give no alarm on the first draw.
A second random draw of functions (seed 2) gave 1 alarm in 149 edited functions (93 judged on live calls), plus one on a function that
was not edited. Both print their own source text (`Callpoint.from_current` in boltons, a traceback in jsonschema's `run`), so
rewording a line really changes their output. Left as it is, and listed as a limit.

## Limits

- A function that outputs source text (tracebacks, call points) reads as changed when a line is only reworded.
- CI on 8e64f14 failed once on macOS / Python 3.10 (`test_changed_pattern_constant`, read "verified") and passed on a rerun. The input
  builder for that test works under a time limit, so a slow machine is the likely cause; not confirmed.
- The projects are small to middle-sized pure-Python libraries with good tests. A backend with thin tests gains less.
- The functions for the false-alarm run are drawn from those the tests mention, and the edits are simple (a `return` value put in a local name).
- "Clearly about the bug" is one reader's judgement, by the author of the tool.
- One test tool was removed and the fresh set rebuilt before any guard run; see the pre-registration.
- First mined set rerun: `tools/validation/mined-live.yaml`, in environments with pytest, which the first measurement did not have.

## Related work used

- Elbaum et al., [Carving and Replaying Differential Unit Test Cases from System Test Cases](https://digitalcommons.unl.edu/csearticles/4) (2008): unit checks taken from system tests.
- Danglot et al., [An approach and benchmark to detect behavioral changes of commits in continuous integration](https://arxiv.org/abs/1902.08482)
  (DCI, 2020): vary existing tests to expose a commit's behaviour change. Live replay varies the live values, not the test's text.
- Du et al., Revealing Regressions: A Comparative Study of State-Capture Strategies (2026): comparing inner return values and deeper
  state finds more regressions.
