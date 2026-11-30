# Build plan: pid masking no longer turns an input number into a false "different"

Researcher agent, 2026-11-29. Plan only: no product code, no commit. Scope is the pid-collision false "different"
recorded in HANDOFF ("Flaky test seen in CI") and the 6.8d pid rules in CLAUDE.md. **Revised after reviewer rounds
1–3 (REVISE each); the corrections are listed in section 0 and override earlier text. A later round overrides an
earlier one where they differ.**

## User decisions (coordinator fills this in)

- 2026-11-29, asked after reviewer PASS (round 4): **D1-D6** accepted as recommended (D1 (f) the input-anchored
  `<pid or N>` token, fallback drop the colliding input; D2 show `<pid or N>`; D3 declared examples use `same`;
  D4 walk only the encoded `item["args"]`, bytes scanned; D5 harden the pid-below-1000 test flake; D6 noise names
  "process ids", strings included).

## 0. Reviewer corrections

### Round 3

Each item is marked "R3-n" where it lands. Round 3 overrides rounds 1 and 2 where they differ.

- **R3-1 No digit-run strip; net allowance.** The R2-2 rule stripped a trailing digit run from both sides. That hid a
  real difference in a number ending at character 500. Changes in step 1:
  - The digit-run case is removed from step 1 and from R2-2. The only fragment stripped is an unterminated
    `<pid or …` / `<parent pid or …` at the very end.
  - A raw number cut on the token side (`...12`) is an escaped literal, so `re.match` already accepts it as a prefix
    of `12345`. On the other side the digits fall in the unmatched tail.
  - The allowance is now the net offset: `|growth(A) - growth(B)|`, plus `len("<parent pid or >")` plus the stripped
    fragment's length when one was stripped. Two sides with tokens at the same places get offset 0.
  - Re-prototyped (scratchpad `cut_proto3.py`):
    - not equal: `"err <pid or 10054> " + "x"*476 + "12345"` vs the same text ending `"99999"`;
    - not equal: the R2-2 A/B pair;
    - not equal: a tail that differs at a covered position;
    - equal: a cut through a token, and a raw cut through a number.

  Test 2 adds the digits pair as not equal.
- **R3-2 Name and pin the remaining blind spot.** Even with R3-1, the last characters of the longer message, up to
  the allowance, are not compared. They match text the token side cut off and never recorded.
  - Prototype: `"err <pid or 10054> " + "y"*481` vs `"err 10054 " + "y"*481 + "Z"*9` is equal.
  - This is accepted: it needs a colliding input, a raise and a 500-character message, and it covers only a few
    characters per token.
  - Section 10 adds the limit.
  - Test 2's case is reworded "differs at a position both sides cover -> not equal", and the `"Z"*9` pair is added as
    "equal (known limit)".

### Round 2

Each item is marked "R2-n" where it lands.

- **R2-1 Keep the scrub at `lg_worker.py:2301`.** Dropping it (R1-1's first fix) would cut before scrubbing. A pid
  or an address that straddles character 500 would then become an unmasked fragment, OLD-A and OLD-B would
  disagree, and AC2 would break.
  - Step 3 is now "no change at 2301". The `_PID_RE` lookbehind alone makes the second scrub (in `canon`'s str
    branch) a no-op on tokens.
  - Checked in scratch: `bad 10054 and 10054` gives `bad <pid or 10054> and <pid or 10054>`, and a second scrub
    returns the same string. A token cut at 500 (`x <pid or 100`) is left alone.
  - Section 2 item 5 and R1-1 are reworded. Test 1's twice-scrubbed assertion and test 6's one-token assertion stay.
- **R2-2 Bounded prefix rule for cut messages.** The round-1 "trim after the last token" rule could hide any tail.
  Replaced in step 1:
  - Strip only a dangling fragment at the very end: an unterminated `<`-fragment of `<pid or N>` or
    `<parent pid or N>` (R3-1 removed the digit-run case).
  - `re.match` the shorter side as a prefix of the longer.
  - Accept only when the longer side's unmatched tail is at most the allowance, as defined in R3-1 (net growth).
  - Applied only to the `message` of a raise comparable, both sides exactly 500 characters.
  - Prototype (scratchpad `cut_proto.py`): the reviewer's A/B pair is not equal, a tail that differs inside the
    window is not equal, and a real cut through a token (`...zzzz <pid or` vs `...zzzz 10054 e`) is equal.
  - Test 2 adds the A/B pair. Section 10 names route body messages (cut at 500 inside a dict leaf) and fallback reprs
    (`_scrub(repr)[:2000]`, `lg_codec.py:278`) as limits.
- **R2-3 The tree rule matches the string rule.** A token matches a plain label with no `or`, its literal N (an int,
  not a bool), or any token with the same N, whatever its label. `<pid or A>` vs `<pid or B>` (A != B) is not equal,
  so a swap of two colliding inputs stays a difference. Test 2 adds that case.
- **R2-4 Test 6's raising view exists in both trees with an edit.** The view and its URLconf entry are in the
  baseline and the working tree. The view gets `n = pk` -> `n = pk + 0` on a statement it runs before the `raise`, so
  its route target is gated and can be DONE.
- **Optional, both taken:**
  - Test 3(v) calls `set_pids(...)` before `set_collisions({W})`, since `COLLIDE` keeps only numbers in `PIDS`.
  - Test 4's functions each hold the edited `n = x` line before any branch: `echo` is `n = x; return n`, `shout`
    sets `n = x` before its `if`, `Box.put` sets `n = x` first. The gate is therefore reached on `call(W)`/`call(B)`.

### Round 1

Each item is marked "R1-n" where it lands.

- **R1-1 Double scrub of route exception bodies.** Confirmed: the body message is scrubbed at `lg_worker.py:2301`
  and again by `canon`'s str branch, and a token holds digits, so it would nest (`<pid or <pid or 10054>>`).
  Resolved, as corrected by R2-1:
  - `_PID_RE` gets the fixed-width lookbehinds `(?<!<pid or )(?<!<parent pid or )`, so `_scrub` is idempotent on
    tokens.
  - The scrub at 2301 stays (the round-1 plan to drop it was withdrawn in R2-1).

  Section 2 item 5 is corrected. Test 6 adds a route that raises with W in its message and asserts exactly one token.
- **R1-2 Token-vs-token and mixed-position strings.** Resolved:
  - The string rule in step 1 is the reviewer's construction, with one addition found by a scratch prototype: each
    literal `N` alternative carries digit boundaries. Without them, `a 100541` matched `a <pid or 10054>1` in one
    direction.
  - The tree rule: a token matches a plain label with no `or`, its literal, or any token with the same `or`
    (narrowed in R2-3).
  - Test 2 adds both cases.
  - Prototype result (scratchpad `same_proto.py`): 8 cases, each giving the expected answer in both directions,
    including `"<pid or P> <pid>"` vs `"P <pid or P>"` and `<pid or W>` vs `<parent pid or W>`.
- **R1-3 Test 8 under bubblewrap.** Resolved. Test 8 sets `behavioral_diff.os_sandbox: off`. Tests 7 and 8 first
  assert `env["ppid"] == os.getpid()`. The prototype confirmed that precondition for `conftest.run_worker` on macOS
  (ppid 7183 = pytest 7183).
- **R1-4 `shout` can never be DONE.** Resolved. `shout` gets a returning branch (`if x < 0: return x`), but the test
  uses only the raising input, and for that input asserts `not r.differences`, `inputs_compared == 1` and
  `dropped_nondeterministic == 0`. The item is built with `"weak": False` (`conftest.call` sets no weak flag).
- **R1-5 `who` must be `PID_SRC`.** Resolved: test 4 uses `tests/test_warm.py::PID_SRC` unchanged, `AT_IMPORT`
  included. The prototype ran the `call(B)` case today: `(<pid>, <pid>, 'worker-<pid>', <pid>)` vs
  `(<pid>, <pid>, 'worker-<pid>', B)`, so DIFFERENT. In that case AT_IMPORT equals B on the baseline side.
- **R1-6 Test 5 flake (child pid W+1).** Resolved: test 5 asserts DIFFERENT and accepts an `after` value in
  `{str(W + 1), "<pid>"}`.
- **R1-7 Missing comparison sites.** Resolved in step 4 and section 9:
  - (a) `_state_parts` and `_show_outcome` filters use `same`.
  - (b) `test_django_routes.py:1832` compares with `lg_codec.same` per result.
  - (c) Worker-side `==` stays, with the reason: `_same` (`lg_worker.py:2700`), used by `_run_mutants` at
    `:2729, :2745`, and `_effect` compare outcomes from one process and one item. `run_function` (`:2461`),
    `run_route` (`:2368`), `run_capture` (`:2625`) and `_run_mutants` (`:2729, :2744`) all go through `_call_once`,
    which sets `COLLIDE` from the item. Captured calls are stored with `encode_input`, not `canon`, so masking does
    not touch them.
  - (d) `same` fails closed.
- **R1-8 Sets and dict keys.** Resolved, not a limit any more. When `COLLIDE` is non-empty, `canon` sorts set items
  and dict items by the key of their literal form: a token is read as `{"t": "v", "v": or}`, and `<label or N>` in a
  string is read as `N`. With no collision the sort key is today's, so AC2 holds. Test 3 adds a two-element set and
  a dict with a colliding key.
- **R1-9 Which strings count, floats, bytes.** Resolved in D4 and step 1:
  - `input_numbers` walks only `item["args"]`, and only the `v` strings of every tag: `v`, `float`, `Decimal`,
    `date`, `datetime`, `time`, `uuid`, `bigint`, `enum` names, and construct args and kw.
  - It decodes `bytes`/`bytearray`/`memoryview` base64 and scans the bytes as latin-1 digit runs (cheap, standard
    library, no project code). Only `pickle` stays opaque.
  - The float claim was confirmed in scratch: with pid 10054 registered, `canon("10054.5")` gives `<pid>.5` today.
  - Test 9 pins a float-string input and a bytes input.
- **R1-10 The `who` sentence in 4(f).** Reworded per case (section 4f).
- **Optional 1 (500-character cut): taken**, with the bounded rule from R2-2 (the round-1 "trim after the last
  token" rule is withdrawn). It stays fail-closed.
- **Optional 2 (D6 for strings): taken.** `noise.causes` also names "process ids" when two strings differ only where
  one side has `<pid>`/`<parent pid>` (or a token) and the other has a digit run (step 6).

## 1. Problem in one paragraph

The worker gives project code its real pid and ppid. `lg_codec.canon` then writes any number equal to a registered
pid as `<pid>`/`<parent pid>`, so OLD-A, OLD-B and NEW (three processes) agree on a pid they store or print. The
masking cannot tell a pid from an ordinary number with the same value. When a function returns or prints a number
from its input, and that number equals a live pid on one side only, that side shows `<pid>` and the other shows the
number. The result then reads "different" although both versions behave the same. This is a product limit, not only
a flaky test: any function that echoes an input number can collide.

Under warm workers the collision repeats on every check while the server is alive. A server keeps its pid for up to
`IDLE_S` = 20 minutes (`runner/lg_server.py:31`), and generated inputs are fixed per signature
(`derandomize=True`, `runner/inputs.py::_generated`).

**Reproduced deterministically, today, on macOS.** The prototypes are in the session scratchpad, not in the repo.
- Setup: warm config with a `n = x` -> `n = x + 0` edit. A probe call reads a server's pid from a child's
  `env["ppid"]`: W for the work server, B for the baseline server. OLD-A, OLD-B and NEW then each run that pid as the
  input through `diff._run_worker`, and `diff.compare_one` decides.
- `echo(x)` on `call(W)`: DIFFERENT, before `6411`, after `<pid>`.
- `PID_SRC.who` on `call(W)`: DIFFERENT, before `(<pid>, <pid>, 'worker-<pid>', W)`, after
  `(<pid>, <pid>, 'worker-<pid>', <pid>)`.
- `PID_SRC.who` on `call(B)`: DIFFERENT, before `(<pid>, <pid>, 'worker-<pid>', <pid>)`, after
  `(<pid>, <pid>, 'worker-<pid>', B)`.

These are exactly the CI failure shapes, forced with no luck involved. Tests 4 and 5 are built on them.

## 2. How pids are masked today (every code path)

Registration:
- `runner/lg_codec.py:41-60`. `PID_MASK_MIN = 1000`. `set_pids(pid, ppid, also=())` fills `PIDS` {value: label}:
  - pid gives `<pid>`, each `also` gives `<pid>`, and ppid gives `<parent pid>`;
  - the first label wins, and values below `PID_MASK_MIN` or not ints are skipped;
  - it also builds `_PID_RE`, which matches whole digit runs: `(?<![0-9])(v1|v2|..)(?![0-9])`.
- Cold worker (`runner/lg_worker.py:1399-1400`, `install_determinism`): calls
  `set_pids(_REAL["getpid"](), _REAL["getppid"]())`. The ppid is the process that spawned the worker. That is the
  hook or guard, or bwrap on Linux when the OS sandbox wraps it (`diff.py:318-321`).
- Warm child (`runner/lg_server.py:98-101`): if `W.DET["on"]`, calls
  `set_pids(os.getpid(), STATE["server_ppid"], also=(STATE["server_pid"],))`. The server ids are set at server
  start (`:136`). All baseline children share the baseline server's pid, and all work children share the work
  server's pid. **That shared, long-lived pid is the likeliest collision partner.**
- Guard (pytest, hooks): `PIDS` is empty (`test_pid_masking_in_canon` pins this).

Where masking applies:
1. Ints: `canon` at `lg_codec.py:247-248`. `type(value) is int and value in PIDS` gives
   `{"t": "procid", "v": label}`.
   - This works at any depth: lists, tuples, sets, dict keys and values, dataclass fields, object `__dict__`, and the
     call's `state` (`_state_after` and `_self_before` both use `canon`, `lg_worker.py:1073-1130`).
   - Floats, Decimals, bools and bigints (abs >= 2**53) are not masked as numbers. Their text forms are masked when
     they become strings (R1-9).
2. Strings: `canon`'s str branch (`lg_codec.py:251-252`) passes every str leaf through `_scrub`
   (`lg_codec.py:63-66`), which removes addresses and then applies the pid regex.
3. Fallback reprs: `lg_codec.py:278`, `_scrub(repr(value))`.
4. Exception messages: `lg_worker.py:2681`, `lg_codec._scrub(str(exc))[:500]` (cut after the scrub).
5. Route exception bodies: `lg_worker.py:2301` scrubs the message inside the route `call`, and the body is then
   canon'd in `_call_once` (`lg_worker.py:2670`), which scrubs that str leaf again. Today this is harmless only
   because the labels `<pid>`/`<parent pid>` contain no digits. **A token such as `<pid or N>` does contain digits,
   so the second scrub must leave tokens alone: the `_PID_RE` lookbehind does that (R2-1).** The scrub at 2301 stays,
   because it runs before the cut at 500, so a pid or an address is never cut into an unmasked fragment.
6. Not masked: `io` events (`lg_stubs.EVENTS`, compared raw by `diff._comparable`, `diff.py:338-352`), the `env`
   snapshot (`lg_worker.py:1180-1185`, real `pid`/`ppid` for `noise.causes`), and stdout (not compared). The hook pid
   in `lg-cwd-` folder names is base 36 (`runner/scratch.py:306`).

Comparison:
- Guard side:
  - `diff.compare_one` (`diff.py:564-586`) compares the `json.dumps(sort_keys=True)` keys of `_comparable`.
  - The OLD-A vs OLD-B self-diff (`:573-576`) uses the same key, so a one-sided collision there drops the input as
    non-deterministic (cause "other": `noise._number` sees ints only, `noise.py:57,78`).
  - A collision on NEW only, or on both old runs (a shared server pid), gives DIFFERENT.
  - `_state_parts` and `_show_outcome` (`diff.py:395, 409, 419, 424-426`) choose the parts to print with `_key`.
  - `guardlib/intent.py:86,93-96`: a declared `returns` value is canon'd in the guard (no masking) and compared with
    `==` against the worker's masked value. That is the same latent bug.
- Worker side:
  - `lg_worker._same` (`:2700`, mutants) and `_effect` (`:1095-1107`) compare outcomes made in one process for one
    item.

## 3. Inputs vs pid ranges

Generators (`runner/inputs.py`):
- `int` hint: `st.one_of(st.integers(-1000, 1000), st.integers(-2**40, 2**40))`; half the draws come from the
  project pool when there is one (`:172-173`).
- int default: `st.integers(-1000, 1000)` (`:204`).
- Untyped parameter: `st.integers(-100, 100)` among others (`:200, :212`).
- Type variable: `st.integers(0, 20)` (`:186`).
- Grid: `SMALL_INTS = [0, 1, 2, 3]` plus pool ints (`:218, :270-271`).
- Edit constants: `_number_values` gives each constant, its neighbours and the midpoint (`:676-692`).

Measured locally (`_generated` for one `x: int`, `MAX_GENERATED` = 150):
- 144 distinct ints, of which 15 fall in [1000, 4194304]: 2011, 2040, 2698, 3634, 4611, 7827, 11633, 22242, 47275,
  51182, 69199, 71095, 178789, 1467852, 1549915.
- 10054 was not among them here. The CI set depends on the Hypothesis version and the pool, so this is only
  indicative.
- Harvested and example inputs (ports, years, ids, route path ids) are often 4–5 digit numbers too.

Pid ranges:
- Linux:
  - `PID_MAX_DEFAULT` is 0x8000 (32768), and `PID_MAX_LIMIT` on 64-bit is 4 * 1024 * 1024 —
    [include/linux/threads.h](https://raw.githubusercontent.com/torvalds/linux/master/include/linux/threads.h).
  - At `pid_max` the kernel "wraps back to a minimum PID value" —
    [kernel sysctl docs, pid_max](https://docs.kernel.org/admin-guide/sysctl/kernel.html).
  - systemd 243 raised `kernel.pid_max` to 4194304 by default on 64-bit systems —
    [systemd NEWS, "CHANGES WITH 243"](https://raw.githubusercontent.com/systemd/systemd/main/NEWS).
- macOS: `#define PID_MAX 99999` —
  [xnu bsd/sys/proc_internal.h](https://raw.githubusercontent.com/apple-oss-distributions/xnu/main/bsd/sys/proc_internal.h).
- Inference: generated values in [1000, 99999] overlap every platform's live pid range. Avoiding live pids at
  generation time is impossible, because the inputs are chosen before the worker processes exist.

**test_29 (Django):** `debug_flag(n)` returns `(settings.DEBUG, n)` with `n` echoed
(`tests/test_django_routes.py:1782-1784`, edit `n` -> `n + 0`). In `compare_one`, only a DIFFERENT result (or DONE)
leaves `r.reason` empty; every UNTESTED path sets one (`diff.py` ~645-690). An empty reason in the assertion
therefore means DIFFERENT, and for deterministic code with a fixed `DEBUG`, a pid collision is the only variation the
code shows.
- **Confirmed from code:** the mechanism, and that an empty reason means DIFFERENT.
- **Not confirmed:** that this particular run collided; the log did not print the values.
- The same test also compares warm and cold raw results with `==` (`:1832`), which is a third flake site (R1-7b).

## 4. Options

(a) **Mask only when the project read a pid** (patch `os.getpid`/`getppid` to set a flag). Rejected.
- Library code (`logging.LogRecord`, `multiprocessing`, `psutil`, C extensions) reads pids without going through the
  patched name.
- The `PID_SRC` shape reads the pid and echoes an input, so it still collides.
- The flag can differ between old and new (for example when the edit removes a log call), which gives one-sided
  masking again.

(b) **Compare unmasked values too** (equal if the masked or the raw leaf agrees). Rejected.
- Pids are allocated in sequence, and the three cold workers start together, so `P_new + 1 == P_old` is common.
- A `getpid()` -> `getpid() + 1` edit (`test_changed_value_next_to_noise_is_still_found`) would then read equal on
  every input of that run.

(c) **Fake pid.** Rejected; it was already tried and removed in 6.8d.
- A fake pid broke `psutil.Process(os.getpid())` (run 4).
- It hands the OS a wrong pid in `os.kill`, `getpgid`/`getsid` (`test_pid_given_to_project_code_works_with_the_os`),
  `/proc/<pid>/`, pid and lock files, `multiprocessing`, and logging `%(process)d`.
- Warm children forked after module-level reads would still see the server's real pid.

(d) **Exclude input numbers from masking.** Rejected alone.
- It fails the `call(B)` case. On the baseline side `AT_IMPORT` (the server's real pid) equals the input. Unmasked, it
  reads B on the old side and `<pid>` on the new side.

(e) **Avoid live pids in generated inputs.** Impossible (section 3).
- Variant (e'): drop a colliding input. It is simple and never hides a difference, but the input is lost for the
  server's whole life. Kept as the D1 fallback.

(f) **Recommended: input-anchored ambiguous token.**
- The worker knows which numbers appear in the current call's input. When such a number is also a registered pid,
  `canon` writes it as `{"t": "procid", "v": "<pid>", "or": 10054}` (or `<pid or 10054>` inside a string).
- The guard treats a token as equal to the same label, to its literal number, or to any token with the same `or`.
- Everything else is compared exactly as today.

How the reproduced cases come out (R1-10):
- `call(W)`, work server pid W: in the NEW work child, `os.getpid()` is the child's own pid (plain `<pid>`). Only
  `x` becomes `<pid or W>` (W is the child's real parent, labelled `<pid>` through `also`). OLD shows W, so position 3
  matches by literal and positions 0–2 by label.
- `call(B)`, baseline server pid B: on the OLD side, `AT_IMPORT` is B, so it becomes `<pid or B>`. `x` also becomes
  `<pid or B>`, and `os.getpid()` (the child) stays `<pid>`. NEW shows `<pid>` for `AT_IMPORT` and B for `x`.
  Position 0 matches by label, position 3 by literal.
- Shared cold ppid (an input equal to the guard's pid): all three sides carry `<parent pid or P>`. That is already
  equal byte for byte.

Why it is safe:
- With no collision the output is byte-identical to today's (sorting included, R1-8).
- `getpid()` vs `getpid() + 1` is unchanged, because `P+1` is not an input number.
- A difference can be hidden only on an input that itself equals a live pid, and only on that input. A function is
  falsely verified only if every compared input collides.
- Standard library only, no model calls, no new process. The cost is an O(input size) walk per call.

Remaining limit: derived values (`x + 1`, `x * 10`, `sum(xs)`) that equal a pid still collide.

## 5. Decisions needing the user

- **D1: approach.**
  - (f) input-anchored token **[recommended]**.
  - (e') drop a colliding input: simpler, but loses the input.
  - (b) full raw tolerance: rejected, it hides `pid + 1` edits.
- **D2: display.** Show `<pid or 10054>` **[recommended]**, or plain `<pid>` with the `or` kept only in the data.
- **D3: declared examples** (`intent.matches`) use the same tolerant equality. **[recommended: yes]**
- **D4: which input numbers count.** **[recommended]**
  - Walk only `item["args"]`: never `call`, `source`, `base` or other item text.
  - Collect JSON ints (not bools), and every whole digit run in the `v` strings of any tag: `v` strings, `float`,
    `Decimal`, `date`, `datetime`, `time`, `uuid`, `bigint`, `enum`, and construct args and kw, recursively.
  - Decode `bytes`/`bytearray`/`memoryview` base64 and scan the bytes as latin-1 digit runs.
  - Skip `pickle` (opaque), and never decode or `repr` a project object.
  - Keep values `>= PID_MASK_MIN`.
  - Route requests: the same walk over the request's encoded path, query, form and JSON fields.

  Alternative: canon the decoded arguments. That also sees pickled and constructed objects, but it runs project
  `__repr__` before the call. The placeholder `self` built by `make_self` is not in the item; its recipe numbers stay
  a limit unless the user wants `spec["self_recipe"]` args added.
- **D5: harden the pid-below-1000 flake** in the same change (tests only). The pid tests skip with a reason when the
  pid they rely on is below `PID_MASK_MIN`. **[recommended: yes]**
- **D6: name the cause for what remains.** `noise.causes` reports "process ids" for a `procid` vs an int, and for
  strings that differ only where one side has `<pid>`/`<parent pid>` (or a token) and the other a digit run.
  **[recommended: yes; explains only, as 6.8d requires]**

## 6. Build steps (exact files and functions)

The worker files stay standard library only. Hooks fail open, and a failure in the new code gives today's masking
(worker side) or today's `_key` equality (guard side).

1. `runner/lg_codec.py`
   - `COLLIDE: set = set()`: this call's input numbers that are also in `PIDS`. It is empty in the guard and between
     calls.
   - `input_numbers(item) -> set[int]`: the D4 walk.
   - `set_collisions(numbers)` sets `COLLIDE = {n for n in numbers if n in PIDS}`, and `clear_collisions()` empties
     it.
   - `_PID_RE` (in `set_pids`): add `(?<!<pid or )(?<!<parent pid or )` before the group, so a number already inside
     a token is never matched again (R1-1).
   - `canon` int branch (`:247-248`): if `value in COLLIDE`, return
     `{"t": "procid", "v": PIDS[value], "or": value}`.
   - `_scrub`: the replacement writes `f"<{label[1:-1]} or {n}>"` when `n in COLLIDE`.
   - `canon` set and dict sorting (`:263, :266`, R1-8): when `COLLIDE` is non-empty, the sort key is
     `_key(_literal_form(x))`. `_literal_form` maps a token to `{"t": "v", "v": or}` and `<label or N>` in strings to
     `N`, recursively. Otherwise the key is today's `_key`.
   - `display`: a token shows as `<pid or N>` (D2).
   - `same(a, b) -> bool`, the tolerant equality (R1-2):
     - Fast path: equal `json.dumps(sort_keys=True)` returns True. If neither text contains `" or "` inside `<...>`
       or an `"or"` key, return False.
     - Otherwise walk the trees. Equal `"t"` and keys are required, except that a token matches exactly three
       things (R2-3):
       - `{"t": "procid", "v": its label}` with no `or`;
       - `{"t": "v", "v": or}` (an int, not a bool);
       - any token with the same `or`, whatever its label.

       A token with a different `or` never matches. Lists, tuples, dict items and set items are compared position by
       position (sorted by literal form, R1-8). Other leaves are compared exactly.
     - Strings, side A against side B: build a regex from A with `re.escape` on every text part.
       - Each A-token `<L or N>` becomes `(?:<L>|<pid or N>|<parent pid or N>|(?<![0-9])N(?![0-9]))`.
       - Each A digit run equal to an `or` value of a B-token becomes `(?:N|<(?:pid|parent pid) or N>)`.
       - Each bare `<L>` becomes `(?:<L>|<L or \d+>)`.
       - Then `re.fullmatch` against B.
     - Cut messages (optional 1, R2-2). This applies only to the `message` of two raise comparables that are both
       exactly 500 characters.
       - Strip a dangling fragment from the end of each side, and nothing else (R3-1). A dangling fragment is the
         text from the last `<` when no `>` follows it and the text after `<` is a prefix of `pid or `/
         `parent pid or ` or matches `(pid|parent pid) or \d*`. Trailing digits are never stripped: a cut-off number
         on the token side is an escaped literal that `re.match` accepts as a prefix.
       - `growth(s)` = the sum over the complete tokens in `s` of `len("<L or N>") - len("N")`.
       - Allowance = `|growth(A) - growth(B)|`, plus, when a fragment was stripped, `len("<parent pid or >")` plus
         the longest stripped fragment.
       - `re.match` the shorter side's regex (built as above) against the longer side. It is equal only when the
         longer side's unmatched tail is at most the allowance. That tail is not compared (known limit, section
         10).
       - Every other string uses `fullmatch`.
     - Fail closed: any exception falls back to `json.dumps` equality, never to "equal" (R1-7d).
2. `runner/lg_worker.py::_call_once` (`:2642`)
   - After `_build_args` succeeds, call `lg_codec.set_collisions(lg_codec.input_numbers(item))`.
   - In a `finally` that covers `_self_before`, the call, `canon(value)`, the exception message and `_state_after`,
     call `lg_codec.clear_collisions()`.
   - Wrap `input_numbers` in `try/except`, giving an empty set.
   - All callers inherit this: `run_function`, `run_route`, `run_capture` and `_run_mutants` (R1-7c).
3. `runner/lg_worker.py:2301` (route exception body): **no change** (R2-1).
   - The scrub there runs inside the call with `COLLIDE` set, before the cut at 500, so it writes the tokens.
   - `canon`'s later scrub of the same str leaf skips them because of the `_PID_RE` lookbehind.
   - Result: exactly one token, and byte-identical output when there is no collision.
4. Guard comparisons:
   - `runner/diff.py::compare_one`:
     - self-diff (`:574`): `not lg_codec.same(ca, cb)` replaces `_key(ca) != _key(cb)`;
     - old vs new (`:585`): `not lg_codec.same(ca, cn)`;
     - `same_state` (`:586`): `same` on `s` and on `{"x": io}`.
   - `_state_parts` (`:395, :409`) and `_show_outcome` (`:419, :424-426`): every `_key(x) != _key(y)` filter becomes
     `not lg_codec.same(x, y)` (R1-7a). `_state_parts` and `_show_outcome` keep `_key` only for sorting.
   - `guardlib/intent.py::matches` (D3): `lg_codec.same(outcome.get("value"), expect["v"])`.
   - Worker-side `_same` and `_effect` stay `==`. Both sides of each comparison come from one process and one item,
     so they share the same `PIDS` and the same `COLLIDE` (R1-7c).
5. `tests/test_django_routes.py:1832`: compare `warm_out["results"]` and `cold_out["results"]` with `lg_codec.same`
   per result (lengths equal, and each pair equal) (R1-7b).
6. `runner/noise.py` (D6, optional 2):
   - In `_number`, or the leaf walk: a `procid` (token or not) against an int gives `PROCESS_IDS`.
   - For strings: if replacing every `<pid>`, `<parent pid>` and `<L or N>` on one side, and every digit run on the
     other side, by one placeholder gives equal strings, the cause is `PROCESS_IDS`.
7. Docs, for the implementer (out of this plan's scope): CLAUDE.md 6.8d and the `set_pids` docstring. This plan does
   not touch CLAUDE.md, ROADMAP, PROGRESS or HANDOFF.

## 7. Tests that fail before the fix (all deterministic)

How the collisions are forced:
- `set_pids` called in-process;
- handcrafted worker outputs;
- a warm server's pid read from a probe child's `env["ppid"]` (W for the work server, B for the baseline server);
- the cold worker's ppid, which is pytest's own pid under `conftest.run_worker` (a plain `subprocess.run`).

Process tests skip with a reason when the pid they use is below `PID_MASK_MIN` (D5), or when `os.fork` is missing
(warm). "Fails before" names how each test fails on today's code.

1. **`tests/test_nondeterminism.py::test_pid_collision_token_in_canon`** (in-process)
   - Setup: `set_pids(54321, 7777, also=(54000,))`, then `set_collisions({54321, 7777, 99})`.
   - `canon(54321) == {"t": "procid", "v": "<pid>", "or": 54321}`, and `canon(7777)` is the `<parent pid>` token.
   - `canon(54000)` stays a plain procid.
   - `canon("order-54321")["v"] == "order-<pid or 54321>"`.
   - `_scrub` applied twice still gives one token (R1-1).
   - `display` shows `<pid or 54321>`.
   - After `clear_collisions()`, today's exact forms come back.
   - Fails before: no `set_collisions`.
2. **`tests/test_nondeterminism.py::test_pid_collision_equality`** (in-process)
   - `same` holds for:
     - a token vs its literal int, and vs `<pid>`;
     - a token vs a token with the same `or` and a different label (`<pid or W>` vs `<parent pid or W>`);
     - the `PID_SRC` tuple, in both the W shape and the B shape;
     - an f-string;
     - mixed-position strings `"<pid or P> <pid>"` vs `"P <pid or P>"` (R1-2);
     - exception comparables;
     - two 500-character messages cut at different points around a token, including a cut through the token
       (`"...zzzz <pid or"` vs `"...zzzz 10054 e"`), and a raw cut through a number (optional 1, R2-2);
     - **equal (known limit, R3-2):** `"err <pid or 10054> " + "y"*481` vs `"err 10054 " + "y"*481 + "Z"*9`.
       The `Z`s fall in the uncovered tail.
   - `same` does not hold for:
     - `"err <pid or 10054> " + "x"*476 + "12345"` vs the same text ending `"99999"` (R3-1);
     - a token vs a different int;
     - `<pid or A>` vs `<pid or B>` with A != B (R2-3);
     - the R2-2 pair: A = `"x <pid or 10054> " + "a"*483` and B = `"x 10054 " + "b"*492`, both 500 characters;
     - two 500-character messages around a token that differ at a position both sides cover (R3-2);
     - a token vs `True`;
     - `"a 100541"` vs `"a <pid or 10054>1"`;
     - `(<pid>, P+1)` vs `(<pid>, P)` with no token;
     - an object whose `same` walk raises (fail closed).
   - Fails before: no `same`.
3. **`tests/test_nondeterminism.py::test_compare_one_excuses_input_pid_collision`** (handcrafted `a`, `b`, `n` in the
   new format, through `diff.compare_one`)
   - (i) Old literal, new token: DONE, `inputs_compared == 1`.
   - (ii) OLD-A token, OLD-B literal: compared, `dropped_nondeterministic == 0`.
   - (iii) New token with `or` W, old literal W+1: DIFFERENT.
   - (iv) A real return-value difference whose state differs only by a token: the counterexample text names no
     state part (R1-7a).
   - (v) A two-element set `{W, 5}`, and a dict `{W: 1, 5: 2}` with a colliding key. One side is built by `canon`
     after `set_pids(W, 777)` and then `set_collisions({W})` (in that order, since `COLLIDE` keeps only numbers in
     `PIDS`); the other side is built with no `PIDS`. Expected: DONE (R1-8).
   - Fails before: (i), (v) DIFFERENT; (ii) dropped; (iv) shows a state part. (iii) passes before and after.
4. **`tests/test_warm.py::test_input_equal_to_server_pid_is_not_a_difference`**
   - Fixture: `PID_SRC` unchanged (R1-5), plus three functions. Each one holds the edited `n = x` line as its first
     statement, before any branch, so the gate is reached on `call(W)`/`call(B)`:
     - `echo(x: int)`: `n = x`, then `return n`;
     - `shout(x: int)`: `n = x`, then `if n < 0: return n`, then `raise ValueError(f"bad {n}")`;
     - `Box.put(self, x: int)`: `n = x`, then `self.n = n`, returns None.
   - Edit: `n = x` -> `n = x + 0` in each function (and in `who`, as in today's test).
   - Start the servers with one `diff.run`. Read W from a probe `_run_worker` on the work tree and B from one on the
     baseline tree (`env["ppid"]`).
   - For each of `call(W)` and `call(B)` (non-weak items), run OLD-A, OLD-B and NEW and call `compare_one`. `echo`,
     `who` and `Box.put` must be DONE. `shout` (R1-4) must have `not r.differences`, `inputs_compared == 1` and
     `dropped_nondeterministic == 0`.
   - Fails before: `echo` and `who` were DIFFERENT for W, and `who` for B, in the prototype.
5. **`tests/test_warm.py::test_real_change_next_to_server_pid_collision_is_found`**
   - Same setup, edit `return n` -> `return n + 1`, on `call(W)`.
   - DIFFERENT, with `after` in `{str(W + 1), "<pid>"}` (R1-6).
   - Passes before; it guards against over-matching.
6. **`tests/test_django_routes.py::test_29c_route_id_equal_to_server_pid`** (warm, test 29 fixture and `build`)
   - Add a raising view and its URLconf entry to **both** the baseline and the working tree (R2-4). A view only in
     the working tree would answer 404 in the old tree and read "the route is new in this edit".
     - The view: `def boom(request, pk): n = pk; raise ValueError(f"no item {n}")`.
     - The edit `n = pk` -> `n = pk + 0` makes it a gated route target.
   - Requests: `GET /items/<W>/` (the body has `"id": pk`) and the raising route on `<W>`. Call `debug_flag(W)`.
   - All three must be DONE.
   - In the raising route's raw result, the body message holds exactly one `<pid or W>` and no nested token (R1-1).
   - Fails before: DIFFERENT, the same mechanism as test 4.
7. **`tests/test_nondeterminism.py::test_cold_input_equal_to_parent_pid`** (`run_worker`)
   - First assert `out["env"]["ppid"] == os.getpid()`. A launcher wrapper (pyenv shim, `LG_TEST_TARGET_PY`) then
     fails loudly instead of passing for the wrong reason (R1-3).
   - Then `echo(os.getpid())` gives `{"t": "procid", "v": "<parent pid>", "or": P}`.
   - Fails before: `{"t": "procid", "v": "<parent pid>"}` (seen in the prototype).
8. **`tests/test_intent.py::test_declared_example_survives_pid_collision`** (D3)
   - Config `behavioral_diff.os_sandbox: off` (R1-3).
   - Precondition: a probe worker's `env["ppid"] == os.getpid()`.
   - Declared `echo(P)` returns `P`, with P = pytest's pid, through `run_examples`: no declared failure.
   - Fails before: the worker gives `<parent pid>`, which is not equal to the literal.
9. **`tests/test_nondeterminism.py::test_input_numbers_walk`** (in-process)
   - Found: ints, bigint strings, digit runs in strings and route paths, the float input `10054.5` (gives 10054),
     a `Decimal`, a date string, construct args, and `bytes` holding `b"id=10054"` (R1-9).
   - Skipped: bools, values below `PID_MASK_MIN`, pickle payloads, and the item's `call`/`source` text.
   - Fails before: no `input_numbers`.

## 8. Acceptance criteria

- **AC1:** tests 1–9 pass, and tests 1–4 and 6–9 fail on the current code. Record the failing run in the PR text.
- **AC2:** with no collision, the worker output is byte-identical to today's (sorting included).
  `test_pid_masking_in_canon` passes unchanged, including the exact `{"t": "procid", "v": "<pid>"}`.
- **AC3:** these keep their current results:
  - `getpid()` vs `getpid() + 1` stays DIFFERENT;
  - the cold getpid -> getppid edit stays DIFFERENT;
  - the warm known limit is unchanged (`test_known_limit_warm_child_ppid_reads_as_pid`).
- **AC4:** no import outside the standard library in `lg_worker.py`/`lg_codec.py`, and no model calls. A failure in
  the new worker code leaves today's masking; a failure in `same` gives `_key` equality.
- **AC5:** the whole suite passes one file at a time (`.venv-dev/bin/python -m pytest -q <file>`) on macOS and
  Linux CI. `test_warm.py` and `test_django_routes.py` each pass three times in CI.

## 9. Existing tests that must keep passing

Run one file at a time. The three marked "run" were run for this plan, sequentially, on 2026-11-29, and all pass
today.
- `tests/test_nondeterminism.py` (15 passed, run):
  - `test_pid_masking_in_canon`;
  - `test_pid_given_to_project_code_works_with_the_os`;
  - `test_library_clocks_stay_real` (`pid == "<pid>"`);
  - `test_changed_value_next_to_noise_is_still_found`;
  - the benign-noise test (`Tracker.start` stores `os.getpid()`).
- `tests/test_warm.py` (5 passed, run):
  - `test_process_ids_agree_across_warm_children`;
  - `test_known_limit_warm_child_ppid_reads_as_pid`;
  - the cwd test (`<parent pid>` allowed in the folder name).
- `tests/test_codec.py` (5 passed, run): `test_canon_scrubs_addresses`.
- `tests/test_django_routes.py::test_29_warm_baseline_server_and_29b_function_settings`, with `:1832` changed to
  `lg_codec.same` (R1-7b).
- `tests/test_throwaway_cwd.py` (base-36 hook pid, `:564-565`).
- `tests/test_process_group.py`.
- `tests/test_baseline_cache.py`.
- `tests/test_intent.py`.
- `tests/test_carving.py` (the capture path goes through `_call_once`).
- The mutant tests in `tests/` that use `_run_mutants` (worker `_same` unchanged).

## 10. Limits after the fix

- A derived value (`x + 1`, `len(s) * 1000`, a sum) that equals a live pid on one side still reads "different". D6
  names the cause when the two old runs disagree.
- Input numbers that are not seen:
  - those inside pickled arguments;
  - those in the placeholder `self` recipe (D4).
- A token can hide a real difference on that one input only. It needs the input to equal a live pid, and one version
  to return its pid where the other returns the input.
- Sorting by literal form aligns a token with a literal. A side with a plain `<pid>` element (a real pid stored in a
  set) and the other side's token can still sort apart, and then read different. This needs a real pid and a
  colliding input in the same set.
- Cut raise messages (R3-2): on a colliding input, up to the allowance of characters at the end of the longer
  message are not compared. The allowance is the net token growth, plus `len("<parent pid or >")` and the fragment
  when a token was cut. Those characters match text the token side cut off and never recorded, so a difference
  there is hidden. This needs a colliding input, a raise and a 500-character message, and covers only a few
  characters per token. Test 2 pins it.
- Cut text outside raise messages (R2-2): the prefix rule applies only to the `message` of a raise comparable.
  These are cut after the scrub and compared with `fullmatch`, so a collision near the cut can still read
  "different":
  - route exception bodies (`lg_worker.py:2301`, cut at 500 inside a dict leaf);
  - fallback reprs (`_scrub(repr(value))[:2000]`, `lg_codec.py:278`).
- Unchanged from 6.8d:
  - pids below 1000 are not masked;
  - the warm `getppid` limit remains.

## 11. Gaps

- The test_29 CI log lacked the differing values, so the cause there is inferred, not observed.
- The CI value 10054 was not reproduced by local generation. No test depends on it.
- Linux bubblewrap was not run here.
  - Under bwrap the cold worker's ppid is bwrap, so cold-ppid collisions are per spawn. Tests 7 and 8 avoid this with
    their precondition and `os_sandbox: off`.
  - Warm children are forked by the server, so W and B do not depend on the sandbox.
- The researcher agent definition (`.claude/agents/researcher.md`) says "do not edit files". This plan file was
  written because the task asked for it, and it is the only file written in the repository.
