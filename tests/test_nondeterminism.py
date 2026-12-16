"""Task 6.8d: old code that disagrees with itself. The cause is named in the untested reason, and common benign
sources (clocks other than time.time, thread ids, default thread names) are frozen for the project's own code, and
process ids stay real but are written as <pid> when compared, so such functions can be compared. Real differences next
to them must still be found."""
import re

from runner import diff, lg_codec, noise

from conftest import call, skip_if_low_pids, write_tree

SRC = '''
import asyncio
import os
import threading
import time
import uuid
from time import perf_counter


class Box:
    pass


class Tracker:
    def __init__(self):
        self.started = None
        self.owner = None
        self.pid = None

    def start(self, x: int):
        n = x
        self.started = time.monotonic()
        self.owner = threading.get_ident()
        self.pid = os.getpid()
        return n


def with_address(x: int):
    n = x
    return repr(Box()), n


def object_id(x: int):
    n = x
    return id(Box()), n


def timed(x: int):
    n = x
    began = perf_counter()
    return round(perf_counter() - began, 6), time.perf_counter_ns() > 0, n


def thread_name(x: int):
    n = x
    return threading.Thread(target=print).name, threading.current_thread().ident, n


def token(x: int):
    n = x
    return uuid.uuid4().hex, n


def secret(x: int):
    n = x
    return os.urandom(8).hex(), n


def waits(x: int):
    n = x
    deadline = time.monotonic() + 0.05
    rounds = 0
    while time.monotonic() < deadline:
        time.sleep(0.01)
        rounds += 1
    return rounds, n


def loop_timer(x: int):
    n = x
    async def main():
        fired = []
        asyncio.get_running_loop().call_later(0.01, fired.append, 1)
        await asyncio.sleep(0.05)
        return fired
    return asyncio.run(main()), n
'''


def _run(tmp_path, make_cfg, old_src, new_src):
    root = write_tree(tmp_path / "proj", {"pkg/__init__.py": "", "pkg/m.py": new_src})
    base = write_tree(tmp_path / "base", {"pkg/__init__.py": "", "pkg/m.py": old_src})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0, "max_inputs": 12})
    targets = diff.changed_targets("pkg/m.py", (base / "pkg/m.py").read_text(), (root / "pkg/m.py").read_text())
    return {r.qualname: r for r in diff.run(cfg, str(base), str(root), targets, harvest={})}


def test_benign_noise_is_comparable(tmp_path, make_cfg):
    skip_if_low_pids()  # these rely on pid masking, and pids below PID_MASK_MIN are never masked (6.8d)
    # A refactor (n = x -> n = x + 0) of functions that read clocks, thread and process ids, thread names, uuids and
    # object reprs: the old code agrees with itself, so each one is checked and verified.
    got = _run(tmp_path, make_cfg, SRC, SRC.replace("n = x\n", "n = x + 0\n"))
    for name in ("Tracker.start", "with_address", "timed", "thread_name", "token", "waits", "loop_timer"):
        assert got[name].status == diff.DONE, (name, got[name].reason)
        assert got[name].dropped_nondeterministic == 0, name


def test_real_non_determinism_names_its_cause(tmp_path, make_cfg):
    got = _run(tmp_path, make_cfg, SRC, SRC.replace("n = x\n", "n = x + 0\n"))
    secret, ident = got["secret"], got["object_id"]
    assert secret.status == diff.UNTESTED and secret.reason.startswith("non-deterministic: old code disagreed with itself on")
    assert "random tokens in the return value" in secret.reason, secret.reason
    assert secret.nondeterministic_causes == {noise.RANDOM_TOKENS: secret.dropped_nondeterministic}
    assert ident.status == diff.UNTESTED and "object ids in the return value" in ident.reason, ident.reason


def test_changed_value_next_to_noise_is_still_found(tmp_path, make_cfg):
    skip_if_low_pids()  # these rely on pid masking, and pids below PID_MASK_MIN are never masked (6.8d)
    # The frozen sources and the address scrub apply to old and new alike: a value the edit changes stays a difference.
    new = (SRC.replace("    return repr(Box()), n\n", "    return repr(Box()), n + 1\n")
              .replace("        self.pid = os.getpid()\n", "        self.pid = os.getpid() + 1\n")
              .replace("    return round(perf_counter() - began, 6), time.perf_counter_ns() > 0, n\n",
                       "    perf_counter()\n    return round(perf_counter() - began, 6), time.perf_counter_ns() > 0, n\n")
              .replace("threading.Thread(target=print).name", "threading.Thread(target=print, name='w').name"))
    got = _run(tmp_path, make_cfg, SRC, new)
    for name in ("with_address", "Tracker.start", "timed", "thread_name"):
        assert got[name].status == diff.DIFFERENT, (name, got[name].reason)
    # The pid itself is real (the OS knows it) and shown as <pid>; pid + 1 is just a number, so it differs.
    first = got["Tracker.start"].differences[0]
    assert "self.pid=<pid>" in first["before"] and re.search(r"self\.pid=\d+", first["after"]), first
    assert "0x…" in got["with_address"].differences[0]["before"]


def test_clock_extra_reading_is_a_difference(tmp_path, make_cfg):
    # One more reading of the frozen monotonic clock moves the stored value: the frozen clock does not hide it.
    new = SRC.replace("        self.started = time.monotonic()\n", "        time.monotonic()\n        self.started = time.monotonic()\n")
    got = _run(tmp_path, make_cfg, SRC, new)
    assert got["Tracker.start"].status == diff.DIFFERENT
    assert "self.started" in got["Tracker.start"].differences[0]["before"]


def test_library_clocks_stay_real(run_worker, tmp_path):
    skip_if_low_pids()  # these rely on pid masking, and pids below PID_MASK_MIN are never masked (6.8d)
    # Code outside the project (here asyncio, threading) keeps the real clock and ids; the project's code gets frozen ones.
    root = write_tree(tmp_path / "p", {"m.py": '''
        import asyncio, os, threading, time
        def probe():
            loop = asyncio.new_event_loop()
            try:
                lib = loop.time()
            finally:
                loop.close()
            return time.monotonic(), lib > 1001, threading.get_ident(), os.getpid(), threading.Thread().name
    '''})
    out = run_worker(root, [{"module": "m", "qualname": "probe", "inputs": [call(), call()]}])["m:probe"]
    first, second = (r["value"] for r in out["results"])
    assert first == second
    mono, lib_real, ident, pid, name = (lg_codec.display(v) for v in first["v"])
    assert mono == "1000.001" and ident == "1" and pid == "<pid>" and name == "'Thread-1'"
    assert isinstance(out["env"]["pid"], int) and out["env"]["pid"] > 0 and out["env"]["threads"]


def _ret(v, state=None):
    out = {"k": "return", "v": lg_codec.canon(v)}
    if state:
        out["s"] = {k: lg_codec.canon(x) for k, x in state.items()}
    return out


ENV_A = {"pid": 501, "ppid": 1, "threads": [6100000001, 77], "clocks": {"monotonic": [5000.0, 5003.0], "time": [1.7e9, 1.7e9 + 3]}, "paths": ["/tmp/lgrunA"]}
ENV_B = {"pid": 502, "ppid": 1, "threads": [6200000002, 78], "clocks": {"monotonic": [5010.0, 5012.0], "time": [1.7e9 + 10, 1.7e9 + 12]}, "paths": ["/tmp/lgrunB"]}


def test_causes_by_kind():
    c = noise.causes
    assert c(_ret("<Foo at 0x1f>"), _ret("<Foo at 0x2e>")) == [(noise.ADDRESSES, "the return value")]
    assert c(_ret(140230000000016), _ret(140230000004096)) == [(noise.IDS, "the return value")]
    assert c(_ret(None, {"self": {"owner": 6100000001}}), _ret(None, {"self": {"owner": 6200000002}}), ENV_A, ENV_B) == [(noise.THREAD_IDS, "self")]
    assert c(_ret(f"pid 501"), _ret(f"pid 502"), ENV_A, ENV_B) == [(noise.PROCESS_IDS, "the return value")]
    assert c(_ret(5001.25), _ret(5011.5), ENV_A, ENV_B) == [(noise.TIME, "the return value")]
    assert c(_ret(int(5001.25e9)), _ret(int(5011.5e9)), ENV_A, ENV_B) == [(noise.TIME, "the return value")]
    assert c(_ret("at 2026-11-16 10:00:01"), _ret("at 2026-11-16 10:00:09")) == [(noise.TIME, "the return value")]
    assert c(_ret("id 9b2f3c0e-1d2a-4c55-9e0a-0123456789ab"), _ret("id 0c1d2e3f-4a5b-4c6d-8e7f-fedcba987654")) == [(noise.UUIDS, "the return value")]
    assert c(_ret(["b", "a", "c"]), _ret(["a", "c", "b"])) == [(noise.ORDER, "the return value")]
    assert c(_ret("a,b,c"), _ret("c,a,b")) == [(noise.ORDER, "the return value")]
    assert c(_ret("/tmp/lgrunA/x.txt"), _ret("/tmp/lgrunB/x.txt"), ENV_A, ENV_B) == [(noise.TEMP_NAMES, "the return value")]
    assert c(_ret("/var/tmpab12cd34/f"), _ret("/var/tmpzz98yy76/f")) == [(noise.TEMP_NAMES, "the return value")]
    assert c(_ret("Thread-3 (run)"), _ret("Thread-4 (run)")) == [(noise.THREAD_NAMES, "the return value")]
    assert c(_ret(1.0000000000001), _ret(1.0000000000002)) == [(noise.FLOAT_NOISE, "the return value")]
    assert c(_ret(0.8444218515250481), _ret(0.7579544029403025)) == [(noise.RANDOM_NUMBERS, "the return value")]
    assert c(_ret(b"\x01\x02\x03\x04\x05\x06\x07\x08\x09"), _ret(b"\x13\x14\x15\x16\x17\x18\x19\x1a\x1b")) == [(noise.RANDOM_BYTES, "the return value")]
    assert c(_ret("3f9a1c22d0e4b7aa"), _ret("0b7e5d11c2a4f9e3")) == [(noise.RANDOM_TOKENS, "the return value")]
    # A random hex token that happens to be all digits or all letters a-f (os.urandom(8).hex() about once in 1,800).
    assert c(_ret("0874934817709286"), _ret("3a2004882199707e")) == [(noise.RANDOM_TOKENS, "the return value")]
    assert c(_ret("bcff5cec6b8f49ba"), _ret("abcdefabcdefabcd")) == [(noise.RANDOM_TOKENS, "the return value")]
    assert c(_ret("yes"), _ret("no")) == [(noise.OTHER, "the return value")]
    assert c(_ret(1), None) == [(noise.UNFINISHED, "the outcome")]
    raised = {"k": "raise", "type": "ValueError", "message": "worker 501 busy"}
    assert c(raised, {**raised, "message": "worker 502 busy"}, ENV_A, ENV_B) == [(noise.PROCESS_IDS, "the exception")]


def test_reason_names_the_cause():
    t = diff.Target("m.py", "f", "function", [{"name": "a0"}], "h")
    items = [call(1), call(2), call(3)]

    def ran(*values):
        return {"status": "ran", "results": [{"outcome": "return", "value": lg_codec.canon(v)} for v in values], "lines": None}
    a = ran("<X at 0x1f>", "<X at 0x2f>", 7)
    b = ran("<X at 0x3f>", "<X at 0x4f>", 7)
    r = diff.compare_one(t, items, a, b, ran("<X at 0x1f>", "<X at 0x2f>", 7), True)
    assert r.status == diff.UNTESTED
    assert r.reason == "non-deterministic: old code disagreed with itself on 2 of 3 inputs: object addresses in the return value (2)"
    assert r.nondeterministic_causes == {noise.ADDRESSES: 2}


def test_plain_values_get_no_benign_label():
    # Heuristic labels must not excuse ordinary values that differ: words, round numbers, sizes.
    c = noise.causes
    assert c(_ret("approved"), _ret("rejected")) == [(noise.OTHER, "the return value")]
    assert c(_ret(0.25), _ret(0.75)) == [(noise.OTHER, "the return value")]
    assert c(_ret(3600000000), _ret(3600000008)) == [(noise.OTHER, "the return value")]
    assert c(_ret(b"ok"), _ret(b"no")) == [(noise.OTHER, "the return value")]
    for label in (noise.IDS, noise.RANDOM_NUMBERS, noise.RANDOM_TOKENS, noise.RANDOM_BYTES):
        assert label.startswith(("values that look like", "bytes that look"))


WAITS = '''
import queue
import select
import threading
import time

LIMIT = 0.1


def on_event(x: int):
    n = x
    event = threading.Event()
    rounds = 0
    deadline = time.monotonic() + LIMIT
    while time.monotonic() < deadline:
        event.wait(0.01)
        rounds += 1
    return rounds, n


def on_condition(x: int):
    n = x
    cond = threading.Condition()
    rounds = 0
    deadline = time.perf_counter() + LIMIT
    with cond:
        while time.perf_counter() < deadline:
            cond.wait(0.01)
            rounds += 1
    return rounds, n


def on_queue(x: int):
    n = x
    q = queue.Queue()
    rounds = 0
    deadline = time.time() + LIMIT
    while time.time() < deadline:
        try:
            q.get(timeout=0.01)
        except queue.Empty:
            rounds += 1
    return rounds, n


def on_join(x: int):
    # The thread stays alive until the loop is over (it waits for `done`, set after the loop), so every join(0.01)
    # times out and the round count depends on the frozen clocks only. A thread that ends on its own after a real
    # delay would race the loop's real duration, which is not repeatable on a slow machine.
    n = x
    done = threading.Event()
    t = threading.Thread(target=done.wait, daemon=True)
    t.start()
    rounds = 0
    deadline = time.monotonic() + LIMIT
    while time.monotonic() < deadline and t.is_alive():
        t.join(0.01)
        rounds += 1
    done.set()
    t.join()
    return rounds, n


def on_select(x: int):
    n = x
    rounds = 0
    deadline = time.monotonic() + LIMIT
    while time.monotonic() < deadline:
        select.select([], [], [], 0.01)
        rounds += 1
    return rounds, n
'''
WAIT_NAMES = ("on_event", "on_condition", "on_queue", "on_join", "on_select")


def test_library_wait_deadline_loops_finish(tmp_path, make_cfg):
    # A loop that waits in Event/Condition/Queue/Thread.join/select until a deadline read from a frozen clock: the
    # frozen clocks move on by each timed-out wait, so it ends after as many rounds as with the real clock.
    got = _run(tmp_path, make_cfg, WAITS, WAITS.replace("n = x\n", "n = x + 0\n"))
    for name in WAIT_NAMES:
        assert got[name].status == diff.DONE, (name, got[name].reason)


def test_deadline_edit_is_detected(tmp_path, make_cfg):
    got = _run(tmp_path, make_cfg, WAITS, WAITS.replace("LIMIT = 0.1", "LIMIT = 0.05"))
    for name in WAIT_NAMES:
        assert got[name].status == diff.DIFFERENT, (name, got[name].reason)


def test_uncovered_wait_on_frozen_clock_says_so(run_worker, tmp_path):
    # Lock.acquire(timeout=...) is not one of the covered waits: the loop runs out of time, and the outcome says it did
    # so after many frozen clock readings.
    root = write_tree(tmp_path / "p", {"m.py": '''
        import threading, time
        def spin():
            lock = threading.Lock()
            lock.acquire()
            deadline = time.monotonic() + 3600
            while time.monotonic() < deadline:
                lock.acquire(timeout=0.001)
            return 1
    '''})
    out = run_worker(root, [{"module": "m", "qualname": "spin", "inputs": [call()]}])["m:spin"]
    assert out["results"][0]["outcome"] == "timeout" and out["results"][0]["clock_loop"] >= 200


def test_reason_for_a_clock_loop():
    t = diff.Target("m.py", "f", "function", [{"name": "a0"}], "h")
    timed_out = {"status": "ran", "results": [{"outcome": "timeout", "clock_loop": 900}], "lines": None}
    r = diff.compare_one(t, [call(1)], timed_out, timed_out, timed_out, True)
    assert r.status == diff.UNTESTED
    assert "1 inputs ran past the time limit; 1 of them after many frozen clock readings (a loop waiting for a deadline on the frozen clock" in r.reason


CLOCKED = '''
import logging
import time

log = logging.getLogger(__name__)


def measure(x: int):
    t0 = time.monotonic()
    total = sum(range(x % 50))
    return round(time.monotonic() - t0, 6), total
'''


def test_added_clock_read_is_a_hedged_difference(tmp_path, make_cfg):
    # An edit that only adds a clock read shifts the frozen clock by 1 ms: it stays a difference (as for time.time),
    # with a note that it may be the shift alone.
    new = CLOCKED.replace("    return round(", "    log.debug('t %s', time.monotonic())\n    return round(")
    r = _run(tmp_path, make_cfg, CLOCKED, new)["measure"]
    assert r.status == diff.DIFFERENT
    assert "read the frozen clock a different number of times" in r.clock_note
    assert r.clock_note in diff.format_wake(r, "LG-1")
    # A value change that does not touch the clock gets no such note.
    plain = _run(tmp_path / "plain", make_cfg, CLOCKED, CLOCKED.replace("range(x % 50)", "range(x % 49)"))["measure"]
    assert plain.status == diff.DIFFERENT and not plain.clock_note


def test_pid_given_to_project_code_works_with_the_os(run_worker, tmp_path):
    # The pid the project's code reads must be one the OS knows: code (or a C extension) that asks the OS about its own
    # process, at import time or during a call, gets the same answer as outside the guard.
    root = write_tree(tmp_path / "p", {"m.py": '''
        import os
        AT_IMPORT = os.getpgid(os.getpid()) == os.getpgrp()
        def probe():
            return AT_IMPORT, os.getpgid(os.getpid()) == os.getpgrp(), os.getsid(os.getpid()) == os.getsid(0)
    '''})
    out = run_worker(root, [{"module": "m", "qualname": "probe", "inputs": [call()]}])["m:probe"]
    assert out.get("status") == "ran", out
    result = out["results"][0]
    assert result["outcome"] == "return", result
    assert lg_codec.display(result["value"]) == "(True, True, True)"


def test_pid_masking_in_canon():
    # Guard side (nothing registered): numbers stay numbers.
    assert lg_codec.PIDS == {} and lg_codec.canon(54321) == {"t": "v", "v": 54321}
    try:
        lg_codec.set_pids(54321, 777, also=(54000,))
        assert lg_codec.canon(54321) == lg_codec.canon(54000) == {"t": "procid", "v": "<pid>"}
        assert lg_codec.display(lg_codec.canon(54321)) == "<pid>"
        assert lg_codec.canon(777) == {"t": "v", "v": 777}  # below PID_MASK_MIN: a common constant, never masked
        assert lg_codec.canon(54322) == {"t": "v", "v": 54322} and lg_codec.canon(True) == {"t": "v", "v": True}
        assert lg_codec.canon("worker-54321 of 154321 at 543210")["v"] == "worker-<pid> of 154321 at 543210"
        assert lg_codec.canon(RuntimeError) != lg_codec.canon(54321)
    finally:
        lg_codec.PIDS.clear()
        lg_codec._PID_RE.clear()


# ---- pid collisions: an input number equal to a live pid (input-anchored tokens) ----

import base64  # noqa: E402
import contextlib  # noqa: E402
import os  # noqa: E402

import pytest  # noqa: E402


@contextlib.contextmanager
def _pids(pid, ppid, also=(), collide=()):
    try:
        lg_codec.set_pids(pid, ppid, also=also)
        lg_codec.set_collisions(collide)
        yield
    finally:
        lg_codec.PIDS.clear()
        lg_codec._PID_RE.clear()
        lg_codec.clear_collisions()


def test_pid_collision_token_in_canon():
    with _pids(54321, 7777, also=(54000,), collide={54321, 7777, 99}):
        assert lg_codec.COLLIDE == {54321, 7777}  # only registered pids: 99 is not one
        assert lg_codec.canon(54321) == {"t": "procid", "v": "<pid>", "or": 54321}
        assert lg_codec.canon(7777) == {"t": "procid", "v": "<parent pid>", "or": 7777}
        assert lg_codec.canon(54000) == {"t": "procid", "v": "<pid>"}  # a pid that is not an input number
        assert lg_codec.canon("order-54321")["v"] == "order-<pid or 54321>"
        assert lg_codec.canon("p 7777 and 54000")["v"] == "p <parent pid or 7777> and <pid>"
        once = lg_codec._scrub("bad 54321 and 54321")
        assert once == "bad <pid or 54321> and <pid or 54321>" and lg_codec._scrub(once) == once
        assert lg_codec._scrub("x <pid or 543") == "x <pid or 543"  # a token cut at 500 is left alone
        assert lg_codec.display(lg_codec.canon(54321)) == "<pid or 54321>"
        assert lg_codec.display(lg_codec.canon((54321, 7777))) == "(<pid or 54321>, <parent pid or 7777>)"
        lg_codec.clear_collisions()
        assert lg_codec.canon(54321) == {"t": "procid", "v": "<pid>"}
        assert lg_codec.canon("order-54321")["v"] == "order-<pid>"
        assert lg_codec.display(lg_codec.canon(54321)) == "<pid>"


def _tok(n, label="<pid>"):
    return {"t": "procid", "v": label, "or": n}


def _v(x):
    return {"t": "v", "v": x}


def _tup(*xs):
    return {"t": "tuple", "v": list(xs)}


PID = {"t": "procid", "v": "<pid>"}


def _both(a, b):
    """same in both directions; the two answers must agree."""
    one, two = lg_codec.same(a, b), lg_codec.same(b, a)
    assert one == two, (a, b)
    return one


def test_pid_collision_equality(monkeypatch):
    W, B, P = 10054, 20077, 30011
    # Equal.
    assert _both(_tok(W), _v(W)) and _both(_tok(W), PID)
    assert _both(_tok(W), _tok(W, "<parent pid>"))
    # PID_SRC.who, W shape (new side tokens the input) and B shape (old side tokens AT_IMPORT and the input).
    assert _both(_tup(PID, PID, _v("worker-<pid>"), _v(W)), _tup(PID, PID, _v("worker-<pid>"), _tok(W)))
    assert _both(_tup(_tok(B), PID, _v("worker-<pid>"), _tok(B)), _tup(PID, PID, _v("worker-<pid>"), _v(B)))
    assert _both(_v(f"bad {W}"), _v(f"bad <pid or {W}>"))  # an f-string
    assert _both(_v(f"<pid or {P}> <pid>"), _v(f"{P} <pid or {P}>"))  # mixed positions
    assert _both(_v(f"worker-<pid> n={W}"), _v(f"worker-<pid> n=<pid or {W}>"))
    raise_a, raise_b = {"k": "raise", "type": "ValueError", "message": f"bad {W}"}, {"k": "raise", "type": "ValueError", "message": f"bad <pid or {W}>"}
    assert _both(raise_a, raise_b)
    # Two 500-character messages cut at different points around a token, a cut through the token, a raw cut through a
    # number.
    cut = lambda s: s[:500]  # noqa: E731
    assert _both({"k": "raise", "type": "E", "message": cut(f"err <pid or {W}> " + "z" * 600)},
                 {"k": "raise", "type": "E", "message": cut(f"err {W} " + "z" * 600)})
    through_token = (cut("e " + "z" * 490 + f" <pid or {W}> end"), cut("e " + "z" * 490 + f" {W} end"))
    assert through_token[0].endswith("zzzz <pid or") and through_token[1].endswith("zzzz 10054 e")
    assert _both({"k": "raise", "type": "E", "message": through_token[0]}, {"k": "raise", "type": "E", "message": through_token[1]})
    through_number = (cut("e " + "z" * 494 + f" {W} end"), cut("e " + "z" * 494 + f" <pid or {W}> end"))
    assert through_number[0].endswith(" 100")
    assert _both({"k": "raise", "type": "E", "message": through_number[0]}, {"k": "raise", "type": "E", "message": through_number[1]})
    # Both sides cut, and the side that covered less of the message is the longer one after its cut token is
    # stripped: A has three tokens and no fragment, B one token and a cut "<pid or 2". Only matching A against B works.
    raw = "e 10054 10054 10054 " + "x" * 455 + " 20077 20077 " + "y" * 200
    two_cuts = (cut(raw.replace("10054", "<pid or 10054>")), cut(raw.replace("20077", "<pid or 20077>")))
    assert two_cuts[1].endswith("<pid or 2") and len(lg_codec._strip_fragment(two_cuts[1])) == 491
    assert _both({"k": "raise", "type": "E", "message": two_cuts[0]}, {"k": "raise", "type": "E", "message": two_cuts[1]})
    # The side that covered less holds more tokens, and the other side has a complete token after the match end: the
    # allowance counts only the tokens in the matched part.
    raw = "e 10054 10054 " + "x" * 470 + " 20077 " + "y" * 100
    late = (cut(raw.replace("10054", "<pid or 10054>")), cut(raw.replace("20077", "<pid or 20077>")))
    assert late[1].endswith("<pid or 20077> ") and not late[0].endswith(">"), late
    assert _both({"k": "raise", "type": "E", "message": late[0]}, {"k": "raise", "type": "E", "message": late[1]})
    # Known limit (R3-2): the last characters of the longer message, up to the allowance, are not compared.
    z1, z2 = f"err <pid or {W}> " + "y" * 481, f"err {W} " + "y" * 481 + "Z" * 9
    assert len(z1) == len(z2) == 500
    assert _both({"k": "raise", "type": "E", "message": z1}, {"k": "raise", "type": "E", "message": z2})

    # Not equal.
    c1 = f"err <pid or {W}> " + "x" * 476 + "12345"
    assert len(c1) == 500 and not _both({"k": "raise", "type": "E", "message": c1}, {"k": "raise", "type": "E", "message": c1[:-5] + "99999"})
    assert not _both(_tok(W), _v(W + 1))
    assert not _both(_tok(W), _tok(W + 1))  # a swap of two colliding inputs stays a difference
    ra, rb = f"x <pid or {W}> " + "a" * 483, f"x {W} " + "b" * 492
    assert len(ra) == len(rb) == 500 and not _both({"k": "raise", "type": "E", "message": ra}, {"k": "raise", "type": "E", "message": rb})
    covered = (cut(f"err <pid or {W}> " + "z" * 480 + "Q" * 200), cut(f"err {W} " + "z" * 480 + "R" * 200))
    assert not _both({"k": "raise", "type": "E", "message": covered[0]}, {"k": "raise", "type": "E", "message": covered[1]})
    # With no token at all, a message that ends in "<" or "<p" is compared in full.
    for end in ("<", "<p"):
        plain_a, plain_b = "q" * (500 - 9 - len(end)) + "AAAAAAAAA" + end, "q" * (500 - 9 - len(end)) + "BBBBBBBBB" + end
        assert not _both({"k": "raise", "type": "E", "message": plain_a}, {"k": "raise", "type": "E", "message": plain_b})
    # ... and a short fragment ("<", "<p") is stripped only where the other side has a digit at that place.
    for end, other in (("<p", "Xy"), ("<", "X")):
        short_a, short_b = "q" * (500 - len(end)) + end, "q" * (500 - len(other)) + other
        assert not _both({"k": "raise", "type": "E", "message": short_a}, {"k": "raise", "type": "E", "message": short_b})
    assert not _both(_tok(1), _v(True)) and not _both(_tok(W), _v(True))
    assert not _both(_v(f"a {W}1"), _v(f"a <pid or {W}>1"))
    assert not _both(_tup(PID, _v(P + 1)), _tup(PID, _v(P)))
    assert not _both(_tok(W), PID | {"v": "<parent pid>"})  # a plain label matches only its own label
    # Fail closed: an error inside the walk gives plain equality, never "equal".
    monkeypatch.setattr(lg_codec, "_same_tree", lambda a, b: 1 / 0)
    assert not lg_codec.same(_tok(W), _v(W)) and lg_codec.same(_v(W), _v(W))


def _ran(*values, states=None):
    results = []
    for i, v in enumerate(values):
        out = {"outcome": "return", "value": v}
        if states and states[i] is not None:
            out["state"] = states[i]
        results.append(out)
    return {"status": "ran", "results": results, "lines": None}


def test_compare_one_excuses_input_pid_collision():
    from conftest import call
    W = 10054
    t = diff.Target("m.py", "f", "function", [{"name": "a0"}], "h")
    items = [call(W)]
    # (i) old literal, new token.
    r = diff.compare_one(t, items, _ran(_v(W)), _ran(_v(W)), _ran(_tok(W)), True)
    assert r.status == diff.DONE and r.inputs_compared == 1, (r.status, r.reason)
    # (ii) OLD-A token, OLD-B literal: compared, not dropped as non-deterministic.
    r = diff.compare_one(t, items, _ran(_tok(W)), _ran(_v(W)), _ran(_v(W)), True)
    assert r.inputs_compared == 1 and r.dropped_nondeterministic == 0 and r.status == diff.DONE
    # (iii) a new token with "or" W against an old literal W + 1: different.
    r = diff.compare_one(t, items, _ran(_v(W + 1)), _ran(_v(W + 1)), _ran(_tok(W)), True)
    assert r.status == diff.DIFFERENT
    # (iv) a real return-value difference whose state differs only by a token: no state part in the text.
    obj = lambda n: {"t": "obj", "cls": "m:Box", "state": {"t": "dict", "v": [[_v("n"), n]]}}  # noqa: E731
    r = diff.compare_one(t, items, _ran(_v(1), states=[{"self": obj(_v(W))}]), _ran(_v(1), states=[{"self": obj(_v(W))}]),
                         _ran(_v(2), states=[{"self": obj(_tok(W))}]), True)
    assert r.status == diff.DIFFERENT
    d = r.differences[0]
    assert d["before"] == "1" and d["after"] == "2" and not d["state"], d
    # (iv b) a real state difference next to a token-only one: only the real one is named. self has attributes a
    # (changed) and n (token only); argument xs is a list with the same mix.
    obj2 = lambda a, n: {"t": "obj", "cls": "m:Box", "state": {"t": "dict", "v": [[_v("a"), _v(a)], [_v("n"), n]]}}  # noqa: E731
    old_s = {"self": obj2(1, _v(W)), "xs": {"t": "list", "v": [_v(W), _v(1)]}}
    new_s = {"self": obj2(2, _tok(W)), "xs": {"t": "list", "v": [_tok(W), _v(2)]}}
    r = diff.compare_one(t, items, _ran(_v(0), states=[old_s]), _ran(_v(0), states=[old_s]), _ran(_v(0), states=[new_s]), True)
    assert r.status == diff.DIFFERENT
    d = r.differences[0]
    assert d["state"] and "self.a=1" in d["before"] and "self.a=2" in d["after"], d
    assert "xs[1]=1" in d["before"] and "xs[1]=2" in d["after"], d
    assert "self.n" not in d["before"] + d["after"] and "xs[0]" not in d["before"] + d["after"], d
    # (v) a set and a dict with a colliding item, one side built with the collision, the other with no pids at all.
    # {W, "a"} and {W: 1, "a": 2}: under the plain key the string sorts before W but after the token, so only the
    # collision sort (by literal form) puts the token where W is on the side with no pids.
    values = ({W, 5}, {W: 1, 5: 2}, {"order-10054", "a"}, {W, "a"}, {W: 1, "a": 2})
    plain = tuple(lg_codec.canon(v) for v in values)
    with _pids(W, 777, collide={W}):
        masked = tuple(lg_codec.canon(v) for v in values)
    assert _tok(W) in masked[0]["v"] and masked[1]["v"][0][0] == _tok(W), masked
    assert masked[3]["v"] == [_v("a"), _tok(W)] and masked[4]["v"][1][0] == _tok(W), masked
    for old, new in zip(plain, masked):  # each token sorted where its number sorts on the side with no pids
        assert lg_codec._literal_form(new) == old
    for old, new in zip(plain, masked):
        r = diff.compare_one(t, items, _ran(old), _ran(old), _ran(new), True)
        assert r.status == diff.DONE, (old, new, r.reason)


def test_input_numbers_walk():
    import datetime as dt
    import decimal
    from conftest import call
    C = lg_codec.Construct("m:Box", [10061], {"size": "w-10062"})
    item = call(10054, 2**53 + 1, "id 10055 of 10056", 10057.5, decimal.Decimal("10058.25"), dt.date(2026, 11, 29),
                C, b"id=10063", bytearray(b"10064"), True, 999, [12000, {"k": 13000}])
    got = lg_codec.input_numbers(item)
    assert {10054, 2**53 + 1, 10055, 10056, 10057, 10058, 2026, 10061, 10062, 10063, 10064, 12000, 13000} <= got
    assert 999 not in got and 1 not in got and 29 not in got  # below PID_MASK_MIN; True is not a number
    route = {"args": [{"name": "method", "kind": "kw", "value": lg_codec.encode_input("GET")},
                      {"name": "path", "kind": "kw", "value": lg_codec.encode_input("/items/10070/")}],
             "source": "generated", "call": "f(10071)"}
    assert lg_codec.input_numbers(route) == {10070}  # the call text is never read
    pickled = {"args": [{"name": "a0", "kind": "pos", "value": {"t": "pickle", "cls": "m:X", "v": base64.b64encode(b"10072").decode()}}],
               "source": "10073"}
    assert lg_codec.input_numbers(pickled) == set()


def test_input_numbers_sign_and_timedelta():
    # CI flake on c2b1c57: input n=-4980 with a parent pid 4980. The text "-4980/10" holds the digit run 4980, so the
    # number counts by its absolute value, as a digit run in text already does ("-4980.5", Decimal("-4980")).
    import datetime as dt
    import decimal
    item = call(-10054, -(2**53 + 1), -10057.5, decimal.Decimal("-10058"), [-12000], lg_codec.Construct("m:Box", [-10061], {}),
                dt.timedelta(days=-10065, seconds=10066, microseconds=10067), -999)
    got = lg_codec.input_numbers(item)
    assert {10054, 2**53 + 1, 10057, 10058, 12000, 10061, 10065, 10066, 10067} <= got, got
    assert all(n >= lg_codec.PID_MASK_MIN for n in got) and 999 not in got
    W = 10054
    with _pids(W, 777, collide=lg_codec.input_numbers(call(-W))):
        assert lg_codec.COLLIDE == {W}
        new = lg_codec.canon(f"-{W}/10")
        assert new == _v(f"-<pid or {W}>/10")
        assert lg_codec.canon(-W) == _v(-W)  # a negative int is not a pid: never masked
    assert _both(new, _v(f"-{W}/10"))
    assert not _both(new, _v(f"-{W + 1}/10"))


def test_cold_negative_input_whose_digits_are_the_parent_pid(run_worker, tmp_path):
    # The CI flake itself, end to end: fmt(n=-P) returned "-P/10" and one side wrote "-<parent pid>/10".
    root = write_tree(tmp_path / "p", {"m.py": "def fmt(n):\n    return f'{n}/10'\n"})
    skip_if_low_pids()
    P = os.getpid()
    out = run_worker(root, [{"module": "m", "qualname": "fmt", "inputs": [call(-P)]}])["m:fmt"]
    assert out["env"]["ppid"] == P, "the worker's parent must be pytest itself (no launcher in between)"
    got = out["results"][0]["value"]
    assert got == _v(f"-<parent pid or {P}>/10"), got
    assert lg_codec.same(got, _v(f"-{P}/10"))  # what a side without that parent pid writes


def test_cold_input_equal_to_parent_pid(run_worker, tmp_path):
    root = write_tree(tmp_path / "p", {"m.py": "def echo(x):\n    return x\n"})
    skip_if_low_pids()
    P = os.getpid()
    out = run_worker(root, [{"module": "m", "qualname": "echo", "inputs": [call(P), call(f"n={P}")]}])["m:echo"]
    assert out["env"]["ppid"] == P, "the worker's parent must be pytest itself (no launcher in between)"
    got = out["results"]
    assert got[0]["value"] == {"t": "procid", "v": "<parent pid>", "or": P}, got
    assert got[1]["value"] == {"t": "v", "v": f"n=<parent pid or {P}>"}, got


def test_process_id_cause_for_masked_values():
    # D6: what stays different after the tokens (a pid read on one old run only, a derived value) is named.
    c = noise.causes
    pid = {"k": "return", "v": {"t": "procid", "v": "<pid>"}}
    assert c(pid, {"k": "return", "v": {"t": "v", "v": 4321}}) == [(noise.PROCESS_IDS, "the return value")]
    assert c({"k": "return", "v": _tok(4321)}, {"k": "return", "v": {"t": "v", "v": 4322}}) == [(noise.PROCESS_IDS, "the return value")]
    assert c(_ret("worker <pid> at 5"), _ret("worker 4321 at 5")) == [(noise.PROCESS_IDS, "the return value")]
    assert c(_ret("worker <pid or 4321> at 5"), _ret("worker 4322 at 5")) == [(noise.PROCESS_IDS, "the return value")]
    assert c(_ret("worker <pid> at 5"), _ret("worker 4321 at 6")) != [(noise.PROCESS_IDS, "the return value")]
    assert c(pid, {"k": "return", "v": {"t": "v", "v": True}}) == [(noise.OTHER, "the return value")]


def test_harness_drawn_number_equal_to_a_pid_is_input_anchored(run_worker, tmp_path):
    # M4 safeguard 6 (CI flake on the M3 top-up test): a harness-drawn int equal to a pid was masked as <pid> on one side
    # only, because the collision set was read from item["args"], which harness items do not have. The numbers now come
    # from the built argument values, so the drawn number is written as an input-anchored token.
    skip_if_low_pids()
    root = write_tree(tmp_path / "p", {"m.py": '''
        class Box:
            def __init__(self, items):
                self.items = items
        def f(n, box):
            return n, len(box.items)
    ''', "h.py": '''
        import os
        from m import Box
        TARGET = "m.py::f"
        def generate(rng):
            return {"n": os.getpid(), "box": Box([os.getpid()])}
    '''})
    item = {"source": "harness", "harness": str(root / "h.py"), "recipe": {"seed": 0}}
    out = run_worker(root, [{"module": "m", "qualname": "f", "inputs": [item]}])["m:f"]
    result = out["results"][0]
    assert result["outcome"] == "return", result
    first = result["value"]["v"][0]
    assert first.get("t") == "procid" and "or" in first, first


def test_value_numbers_reads_built_values():
    class Thing:
        def __init__(self):
            self.n, self.tag = 4980, "id-12345"
    got = lg_codec.value_numbers([[-2974, 7], {"k": 1500.5}, Thing(), b"x9999", True, None])
    assert got == {2974, 1500, 4980, 12345, 9999}


# ---- pid collisions of computed values: no input number to anchor to, so the run's own ids settle it ----

def _ran_as(value, pid, ppid=1001, also=()):
    with _pids(pid, ppid, also=also):
        enc = lg_codec.canon(value)
        return {"status": "ran", "results": [{"outcome": "return", "value": enc}], "executed": [], "clock_reads": [],
                "env": {"pid": pid, "ppid": ppid, "masked": sorted([n, label] for n, label in lg_codec.PIDS.items())}}


def _compare_runs(old_a, old_b, new):
    from runner import diff
    t = diff.Target("m.py", "f", "function", [], "h")
    return diff.compare_one(t, [{"source": "examples", "args": {}}], old_a, old_b, new, True)


def test_computed_value_equal_to_a_pid_is_not_a_difference():
    # CI flake 2026-12-16: double(x) gave 2 * x equal to one worker's pid, so one side read <pid>, the other the number.
    for value in (54320, [1, 54320], "order 54320 done", {"n": 54320}):
        for pids in ((54320, 54400, 54500), (54400, 54500, 54320), (54400, 54320, 54500)):
            r = _compare_runs(*[_ran_as(value, p) for p in pids])
            assert not r.differences and r.inputs_compared == 1 and not r.dropped_nondeterministic, (value, pids, r.differences)
    r = _compare_runs(_ran_as(54320, 54400, 54320), _ran_as(54320, 54500), _ran_as(54320, 54600))  # the parent's pid
    assert not r.differences
    # both old runs are children of one warm server, and the value equals that server's id
    r = _compare_runs(_ran_as(54000, 54400, also=(54000,)), _ran_as(54000, 54401, also=(54000,)), _ran_as(54000, 54500, also=(54100,)))
    assert not r.differences


def test_real_changes_next_to_a_computed_collision_are_found():
    assert _compare_runs(_ran_as(54320, 54320), _ran_as(54320, 54400), _ran_as(54321, 54500)).differences
    assert _compare_runs(_ran_as(54321, 54400), _ran_as(54321, 54401), _ran_as(54320, 54320)).differences
    assert _compare_runs(_ran_as("id 54320", 54320), _ran_as("id 54320", 54400), _ran_as("id 54322", 54500)).differences
    # os.getpid() replaced by a constant that is no run's pid, and by the parent's pid
    assert _compare_runs(_ran_as(54320, 54320), _ran_as(54400, 54400), _ran_as(54999, 54500)).differences
    assert _compare_runs(_ran_as(54320, 54320), _ran_as(54400, 54400), _ran_as(1001, 54500)).differences
    # getpid() became getpid() + 1, and the new worker's id is one below an old one (workers started together)
    assert _compare_runs(_ran_as(54320, 54320), _ran_as(54321, 54321), _ran_as(54320, 54319)).differences
    # a genuine pid still agrees across the three processes
    assert not _compare_runs(_ran_as(54320, 54320), _ran_as(54400, 54400), _ran_as(54500, 54500)).differences


def test_worker_reports_the_ids_it_masks(run_worker, tmp_path):
    root = write_tree(tmp_path / "p", {"m.py": "def f():\n    return 1\n"})
    env = run_worker(root, [{"module": "m", "qualname": "f", "inputs": [call()]}])["m:f"]["env"]
    want = {n for n in (env["pid"], env["ppid"]) if n >= lg_codec.PID_MASK_MIN}
    assert {n for n, _ in env["masked"]} == want
