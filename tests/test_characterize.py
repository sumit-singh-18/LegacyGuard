"""/legacyguard:characterize (Sprint 7.7): characterization tests for a file or one function.

Numbered after the plan's section 9 (docs/research/2026-11-sprint7-7-plan.md). Fixture projects are generic shapes in
tmp_path git repos. Tests that run a generated file need pytest in the target interpreter (skipped otherwise). Run
this file on its own, never in parallel with another pytest process.
"""
from __future__ import annotations

import base64
import datetime
import decimal
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from guardlib import characterize, checks, pytestgen
from runner import diff, lg_codec, warm

from conftest import PLUGIN, TARGET_PY, WORKER, call, write_tree

SEEDS = (11, 22, 33)
OUT = Path("tests/legacyguard")


def _has_pytest() -> bool:
    done = subprocess.run([TARGET_PY, "-c", "import pytest"], capture_output=True)
    return done.returncode == 0


needs_pytest = pytest.mark.skipif(not _has_pytest(), reason="pytest is not installed in the target interpreter")


def git(root: Path, *args) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def project(tmp_path: Path, make_cfg, files: dict, name: str = "proj", **overrides):
    root = write_tree(tmp_path / name, {".gitignore": ".legacyguard/\n", **files})
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
    return make_cfg(root, **overrides)


def char(cfg, target: str, force: bool = False, seeds=SEEDS):
    rel, qual = characterize.split_target(target)
    return characterize.run(cfg, rel, qual, force=force, seeds=seeds)


def out_file(cfg, rel: str) -> Path:
    return Path(cfg.root) / OUT / characterize.output_name(rel)


def junit(root: Path, test_file: Path, cwd: Path, env_extra: dict | None = None) -> dict:
    """{case name: "passed" | "failure: <message>" | "error: <message>"} from running one file under pytest."""
    report = cwd / f"junit-{time.monotonic_ns()}.xml"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(env_extra or {})
    subprocess.run([TARGET_PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}", f"--rootdir={root}",
                    str(test_file)], cwd=cwd, capture_output=True, text=True, env=env, timeout=120)
    out = {}
    for case in ET.parse(report).iter("testcase"):
        state = "passed"
        for tag in ("failure", "error"):
            el = case.find(tag)
            if el is not None:
                state = f"{tag}: {el.get('message') or ''}"
        out[case.get("name")] = state
    return out


def case_lines(text: str) -> dict:
    """{"test_name[cN]": its pytest.param line} for a generated file."""
    out, params = {}, []
    for ln in text.splitlines():
        if ln.strip().startswith("pytest.param("):
            params.append(ln)
        elif ln.startswith("def test_"):
            name = ln[4:ln.index("(")]
            for p in params:
                cid = p.rsplit('id="', 1)[1].split('"')[0]
                out[f"{name}[{cid}]"] = p
            params = []
    return out


# ---- 1b: the skill's command line ----

def test_1b_skill_command_line(monkeypatch, tmp_path, make_cfg):
    text = (PLUGIN / "skills" / "characterize" / "SKILL.md").read_text()
    assert '--skill characterize "$target" "$force"' in text
    assert "disable-model-invocation: true" in text
    sys.path.insert(0, str(PLUGIN / "scripts"))
    import argparse

    import lg_more
    cfg = make_cfg(tmp_path)
    seen = []
    monkeypatch.setattr(lg_more, "_cfg", lambda: cfg)
    monkeypatch.setattr(characterize, "run", lambda cfg, rel, qual, force=False, started=None: seen.append((rel, qual, force)) or characterize.Report(rel, stop="test"))
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    lg_more.register(sub)
    for word, force in (("", False), ("force", True), ("--force", True)):
        args = ap.parse_args(["characterize", "pkg/m.py::f", word])
        assert args.fn(args) == 0
        assert seen[-1] == ("pkg/m.py", "f", force)
    args = ap.parse_args(["characterize", "pkg/m.py", "please"])
    with pytest.raises(SystemExit) as stop:
        args.fn(args)
    assert "not understood" in str(stop.value.code)
    assert len(seen) == 3


# ---- 2: literals ----

def _enc(value):
    return lg_codec.canon(value)


@pytest.mark.parametrize("value", [
    None, True, 7, -3, "text", 2**60, 1.5, float("inf"), float("-inf"), decimal.Decimal("10.50"),
    datetime.date(2024, 2, 29), datetime.datetime(2024, 1, 15, 12, 0, 1), datetime.time(9, 30),
    datetime.timedelta(days=1, seconds=5, microseconds=7), uuid.UUID(int=5), b"\x00ab", bytearray(b"xy"),
    memoryview(b"ab"), [1, "a"], (1,), (), {1, 2}, frozenset({3}), {"a": [1, 2]}, [],
])
def test_2_literal_round_trips(value):
    for enc, role in ((lg_codec.encode_input(value), "input"), (_enc(value), "expected")):
        ctx = pytestgen.Ctx(role)
        lit = pytestgen.literal(enc, ctx)
        assert lit is not None, ctx.why
        ns = {"date": datetime.date, "datetime": datetime.datetime, "dt_time": datetime.time, "timedelta": datetime.timedelta,
              "UUID": uuid.UUID, "Decimal": decimal.Decimal}
        got = eval(lit, ns)  # noqa: S307 - our own literal
        want = lg_codec.decode(lg_codec.encode_input(value))
        assert got == want and type(got) is type(want) or (role == "expected" and isinstance(value, frozenset) and got == want)


def test_2_memoryview_format_and_released():
    view = memoryview(b"\x01\x00\x02\x00").cast("H")
    lit = pytestgen.literal(_enc(view), pytestgen.Ctx())
    assert eval(lit) == view and lit.endswith(".cast('H')")  # noqa: S307
    released = memoryview(b"x")
    released.release()
    ctx = pytestgen.Ctx()
    assert pytestgen.literal(_enc(released), ctx) is None and ctx.why == "a released memoryview"


def test_2_refused_expected_values(tmp_path):
    def why(enc, paths=()):
        ctx = pytestgen.Ctx("expected", machine_paths=pytestgen.machine_paths(paths))
        assert pytestgen.literal(enc, ctx) is None
        return ctx.why
    assert why({"t": "v", "v": "<object at 0x…>"}) == "an object address"
    for token in ("<pid>", "<parent pid>", "<pid or 4242>"):
        assert why({"t": "v", "v": f"ran as {token}"}) == "a process id"
    assert why({"t": "procid", "v": "<pid>"}) == "process id"
    assert why({"t": "pickle", "v": "x"}) == "an object recorded from a test (pickled)"
    assert why({"t": "fake", "v": "db"}) == "a stand-in database connection"
    assert why({"t": "list", "v": [{"t": "v", "v": 1}] * lg_codec.MAX_ITEMS}).startswith("a list of 2000 items")
    assert why({"t": "list", "v": [{"t": "float", "v": "nan"}]}) == "NaN inside a container"
    # Machine paths, given and resolved: the temp folder through /var and /private/var on macOS, a tree via a symlink.
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    for shown in (str(link), str(real.resolve())):
        assert why({"t": "v", "v": f"file at {shown}/x.py"}, [str(link)]) == "an absolute path on this machine"
    temp = tempfile.gettempdir()
    for shown in (temp, os.path.realpath(temp)):
        assert why({"t": "dict", "v": [[{"t": "v", "v": "k"}, {"t": "v", "v": shown + "/a"}]]}, [temp]) == "an absolute path on this machine"
    # Inputs holding such paths are accepted: they come from the repo or the generators.
    ctx = pytestgen.Ctx("input", machine_paths=pytestgen.machine_paths([temp]))
    assert pytestgen.literal({"t": "v", "v": temp + "/a"}, ctx) == repr(temp + "/a")


def test_2_kinds_match_the_written_helper():
    ns: dict = {}
    exec(characterize.STD_IMPORTS.replace("import pytest\n", "") + characterize.HELPERS, ns)  # noqa: S102
    from collections import Counter, OrderedDict, namedtuple
    Pair = namedtuple("Pair", "a b")
    for value in (True, 1, 1.0, "s", None, b"x", bytearray(b"x"), decimal.Decimal("1.50"), [1, True], (1.0,),
                  {1, "a"}, {"k": [1]}, OrderedDict(a=1), Counter("ab"), Pair(1, 2), datetime.date(2024, 1, 1),
                  uuid.UUID(int=1), frozenset({2})):
        assert ns["_kinds"](value) == pytestgen.kinds_of(_enc(value)), value

    class Lax(str):
        def __eq__(self, other):
            return True
        __hash__ = str.__hash__
    assert ns["_kinds"](Lax("x")) != pytestgen.kinds_of(_enc(Lax("x")))  # removed by the pytest run


# ---- 4: _run_worker overrides ----

def test_4_run_worker_overrides(tmp_path, make_cfg, monkeypatch):
    root = write_tree(tmp_path / "proj", {"m.py": '''
        import os, time
        def probe():
            return [os.environ.get("PYTHONHASHSEED"), time.time() == 1705320000.001]
    '''})
    cfg = make_cfg(root)

    def no_warm(*a, **k):
        raise AssertionError("warm.run must not be called")
    monkeypatch.setattr(warm, "run", no_warm)
    spec = [{"module": "m", "qualname": "probe", "inputs": [call()]}]
    got = diff._run_worker(cfg, TARGET_PY, str(root), [str(root)], spec, 60, None,
                           {"request": {"deterministic": False}, "env": {"PYTHONHASHSEED": "4242"}, "cold": True})
    assert got["m:probe"]["results"][0]["value"] == lg_codec.canon(["4242", False])
    assert got["__cwd__"]["path"]
    got = diff._run_worker(cfg, TARGET_PY, str(root), [str(root)], spec, 60, None, {"request": {}, "env": {}, "cold": True})
    assert got["m:probe"]["results"][0]["value"] == lg_codec.canon(["0", True])
    # Without overrides: warm.run is asked first, and the request and env are exactly as before.
    seen = {}

    def fake_warm(cfg_, py, root_, mode, request, res, timeout, env):
        seen["request"], seen["env"] = dict(request), dict(env)
        return {"m:probe": {"status": "ran"}}
    monkeypatch.setattr(warm, "run", fake_warm)
    out = diff._run_worker(cfg, TARGET_PY, str(root), [str(root)], spec, 60)
    assert out == {"m:probe": {"status": "ran"}}
    assert set(seen["request"]) == {"root", "cwd", "cwd_root", "sys_path", "protect", "functions", "scratch",
                                    "django_settings", "deterministic", "io", "warm"}
    assert seen["request"]["deterministic"] is True
    from indexer.coverage_map import clean_env
    want = clean_env(cfg)
    want.pop("PYTHONPATH", None)
    assert seen["env"] == want


# ---- 16: refusals ----

def test_16_refusals(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/m.py": "def f(x):\n    return x\n",
                                       "other/n.py": "def g():\n    return 1\n",
                                       "pkg/tests/test_m.py": "def test_f():\n    pass\n"}, scope="pkg")
    cases = {"pkg/tests/test_m.py": "is a test file", "other/n.py": "outside the guarded scope", "pkg/missing.py": "no such file",
             ".legacyguard/x.py": "no such file", "../elsewhere.py": "outside the project"}
    for target, words in cases.items():
        with pytest.raises(characterize.Refused) as refused:
            char(cfg, target)
        assert words in str(refused.value), (target, refused.value)
    (Path(cfg.root) / ".legacyguard" / "x.py").write_text("def h():\n    return 1\n")
    with pytest.raises(characterize.Refused, match="LegacyGuard's own folder"):
        char(cfg, ".legacyguard/x.py")
    with pytest.raises(characterize.Refused) as refused:
        char(cfg, "pkg/m.py::nope")
    assert "has no function nope" in str(refused.value) and "Its functions: f" in str(refused.value)
    # A second run while the lock is held.
    with open(Path(cfg.state_dir) / characterize.LOCK_NAME, "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(characterize.Refused, match="another characterize run is in progress"):
            char(cfg, "pkg/m.py")
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    assert not out_file(cfg, "pkg/m.py").exists()


# ---- 3: agreement and the low-entropy filter ----

HELPER = {"clockhelp.py": '''
    import datetime


    def now():
        return datetime.datetime.now()
''', "arrowish.py": '''
    from datetime import datetime as dt_datetime  # bound at import: the worker's swap of datetime.datetime misses it
    from time import localtime


    def now():
        return dt_datetime.now()


    def hour():
        return localtime().tm_hour
'''}

NOISY = {
    "pkg/__init__.py": "",
    "pkg/noisy.py": '''
        import datetime
        import logging
        import os
        import random
        import time
        import uuid
        from pathlib import Path

        import clockhelp

        LOG = logging.getLogger("pkg.noisy")


        def stamp():
            return time.time()


        def today_year():
            return datetime.date.today().year


        def roll():
            return random.random()


        def token():
            return uuid.uuid4().hex


        def coin():
            return random.random() < 0.5


        def keys(words: list):
            return list(set(words))


    ''',
    "pkg/noisy2.py": '''
        import logging
        import os
        from pathlib import Path

        import clockhelp

        LOG = logging.getLogger("pkg.noisy2")


        def where():
            return os.getcwd()


        def here():
            return str(Path(__file__).parent)


        def me():
            return os.getpid()


        def logs_then_true():
            LOG.warning("checked")
            return True


        def morning():
            return clockhelp.now().hour < 12


        def add(a: int, b: int):
            return a + b
    ''',
    "pkg/noisy3.py": '''
        import time

        import arrowish


        def arrow_morning():
            return arrowish.now().hour < 25


        def tuple_hour():
            return time.localtime().tm_hour < 25


        def twice(a: int):
            return a * 2
    ''',
    "tests/test_noisy.py": '''
        from pkg.noisy import keys


        def test_keys():
            assert sorted(keys(["alpha", "beta"])) == ["alpha", "beta"]
            assert keys(["solo"]) == ["solo"]
    ''',
}


def _order_seeds(words) -> tuple[int, int]:
    """Two hash seeds under which list(set(words)) comes out in an order other than under seed 0 (run A)."""
    code = f"print(list(set({list(words)!r})))"

    def order(seed):
        return subprocess.run([TARGET_PY, "-c", code], capture_output=True, text=True,
                              env={**os.environ, "PYTHONHASHSEED": str(seed)}).stdout
    base = order(0)
    found = [s for s in range(1, 200) if order(s) != base][:2]
    assert len(found) == 2
    return found[0], found[1]


def test_3_worker_flags_draws_and_clock_reads(tmp_path, run_worker):
    """Run A's own flags: a draw, a clock read through a helper outside the tree (R3-2), a read inside logging (not
    counted), and the event loop's own readings (not counted, R4-2) next to a project call of loop.time() (counted)."""
    helper = write_tree(tmp_path / "helpers", HELPER)
    root = write_tree(tmp_path / "proj", {"m.py": '''
        import asyncio, logging, random, time
        import arrowish, clockhelp

        def arrow_morning():
            return arrowish.now().hour < 25

        def arrow_hour():
            return arrowish.hour() < 25

        def tuple_hour():
            return time.localtime().tm_hour < 25

        def tuple_given():
            return time.strftime("%Y", time.gmtime(0)) == "1970"

        def logged_tuple():
            logging.Formatter("%(asctime)s").format(logging.makeLogRecord({"msg": "x"}))
            return True

        def coin():
            return random.random() < 0.5

        def morning():
            return clockhelp.now().hour < 12

        def logs_then_true():
            logging.getLogger("m").warning("x")
            return True

        async def ready():
            return True

        async def loop_time():
            asyncio.get_running_loop().time()
            return True

        def plain(x):
            return x + 1
    '''})
    names = ("coin", "morning", "logs_then_true", "ready", "loop_time", "plain", "arrow_morning", "arrow_hour",
             "tuple_hour", "tuple_given", "logged_tuple")
    fns = [{"module": "m", "qualname": q, "inputs": [call(1)] if q == "plain" else [call()]} for q in names]
    out = run_worker(root, fns, characterize=True, call_limit=1.5, sys_path=[str(root), str(helper)])
    flags = {q: (out[f"m:{q}"]["results"][0]["draws"], out[f"m:{q}"]["results"][0]["clock"]) for q in names}
    assert flags == {"coin": (True, False), "morning": (False, True), "logs_then_true": (False, False),
                     "ready": (False, False), "loop_time": (False, True), "plain": (False, False),
                     # C-level readings: a datetime.now bound at import outside the tree, the time-tuple functions
                     # without a time argument (counted); with one (not counted); inside logging (not counted)
                     "arrow_morning": (False, True), "arrow_hour": (False, True), "tuple_hour": (False, True),
                     "tuple_given": (False, False), "logged_tuple": (False, False)}


def test_3_agreement_and_low_entropy(tmp_path, make_cfg):
    helper = write_tree(tmp_path / "helpers", HELPER)
    seed_b, seed_c = _order_seeds(["alpha", "beta"])
    cfg = project(tmp_path, make_cfg, NOISY, source_roots=[str(helper)], behavioral_diff={"cwd_mode": "copy"})
    r = char(cfg, "pkg/noisy.py", seeds=(seed_b, seed_c, 5))
    r2 = char(cfg, "pkg/noisy2.py", seeds=(seed_b, seed_c, 5))
    assert r.written, characterize.render_report(r)
    assert r2.written, characterize.render_report(r2)
    r3 = char(cfg, "pkg/noisy3.py", seeds=(seed_b, seed_c, 5))
    assert r3.written, characterize.render_report(r3)
    notes = {f.qualname: f for f in r.functions + r2.functions + r3.functions}
    assert notes["twice"].cases
    assert notes["add"].cases and notes["logs_then_true"].cases
    for q in ("stamp", "today_year", "roll", "token", "coin", "where", "here", "me", "morning", "arrow_morning",
              "tuple_hour"):
        assert notes[q].cases == 0, (q, notes[q])
    for q in ("arrow_morning", "tuple_hour"):  # True in all three runs: dropped only because they read the clock
        assert characterize.LOW_ENTROPY in " ".join(notes[q].dropped), (q, notes[q])
    text = out_file(cfg, "pkg/noisy.py").read_text()
    assert "test_stamp_" not in text and "test_morning_" not in out_file(cfg, "pkg/noisy2.py").read_text()
    assert "test_keys_returns" in text
    keys_block = text[text.index("qualname=keys"):]
    keys_block = keys_block[:keys_block.index("def test_keys_returns")]
    assert "'alpha', 'beta'" not in keys_block and "'beta', 'alpha'" not in keys_block
    assert "['solo']" in keys_block
    drops = {q: notes[q].dropped for q in notes}
    why = lambda q: " ".join(drops[q])  # noqa: E731
    assert "time readings" in why("stamp") or characterize.LOW_ENTROPY in why("stamp")
    assert "disagreed" in why("today_year")
    assert "disagreed" in why("roll") and "disagreed" in why("token")
    assert "disagreed" in why("coin") or characterize.LOW_ENTROPY in why("coin")
    assert "an absolute path on this machine" in why("where")  # the same label in all three runs (set_folders)
    assert "an absolute path on this machine" in why("here")
    assert "process ids" in why("me") or "disagreed" in why("me")
    assert "disagreed" in why("morning") or characterize.LOW_ENTROPY in why("morning")
    assert any("disagreed" in w and "set or dict iteration order" in w for w in drops["keys"]), drops["keys"]


def test_3_low_entropy_rule():
    item = {"args": [{"name": "items", "kind": "pos", "value": lg_codec.encode_input([1, 2])}]}
    low = characterize._low_entropy
    assert low({"outcome": "raise"}, item)
    for value in (True, None, 16, -16, "ab", [1, 2, 3, 4], {"a": 1}):
        assert low({"outcome": "return", "value": lg_codec.canon(value)}, item), value
    for value in (17, "abc", [1, 2, 3, 4, 5], 0.5):
        assert not low({"outcome": "return", "value": lg_codec.canon(value)}, item), value
    unchanged = {"outcome": "return", "value": lg_codec.canon(1000), "state": {"items": lg_codec.canon([1, 2])}}
    assert not low(unchanged, item)
    changed = {"outcome": "return", "value": lg_codec.canon(1000), "state": {"items": lg_codec.canon([2, 1])}}
    assert low(changed, item)


# ---- 5, 5b: blocked, stubbed, timed out; artifacts of the generators and the sandbox ----

def test_5_io_blocked_timeout(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/io.py": '''
        import subprocess


        def save(text: str):
            with open("out.txt", "w") as fh:
                fh.write(text)
            return len(text)


        def shell(word: str):
            return subprocess.run(["echo", word], capture_output=True).returncode


        def count(conn):
            return conn.execute("select count(*) from t").fetchone()


        def lookup(key: str):
            import sqlite3
            return sqlite3.connect("app.db").execute("select v from t where k = ?", (key,)).fetchone()


        def spin():
            while True:
                pass
    '''})
    r = char(cfg, "pkg/io.py")
    notes = {f.qualname: f for f in r.functions}
    assert not r.written and all(f.cases == 0 for f in r.functions)
    assert "wrote files" in notes["save"].note
    assert "started a subprocess" in notes["shell"].note
    assert "a stand-in database connection" in notes["count"].note
    assert "used a database or the network" in notes["lookup"].note
    assert "timed out" in notes["spin"].note or "time ran out" in notes["spin"].note


def test_5b_entered_and_sandbox_errors(tmp_path, run_worker, make_cfg):
    root = write_tree(tmp_path / "w", {"m.py": '''
        def one(x):
            raise TypeError("my own")
    '''})
    out = run_worker(root, [{"module": "m", "qualname": "one", "inputs": [call(1), call(1, 2)]}], characterize=True)
    first, second = out["m:one"]["results"]
    assert first["entered"] is True and first["type_ref"] == "builtins:TypeError" and first["type_importable"] is True
    assert second["entered"] is False  # the arguments did not fit: the body never ran
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/errs.py": '''
        import errno


        class Memo:
            def __init__(self, fn):
                self.fn = fn

            def __call__(self, *args):
                return self.fn(*args)


        @Memo
        def parse(text: str):
            if not text.isdigit():
                raise ValueError("not a number")
            return int(text)


        def own_type_error(x: int):
            raise TypeError(f"wanted a name, got {x}")


        def refused(x: int):
            raise PermissionError(errno.EACCES, "Permission denied")


        def app_refusal(x: int):
            raise PermissionError("not allowed")
    ''', "tests/test_errs.py": '''
        from pkg.errs import parse


        def test_parse():
            assert parse("12") == 12
    '''})
    r = char(cfg, "pkg/errs.py")
    assert r.written, characterize.render_report(r)
    notes = {f.qualname: f for f in r.functions}
    text = out_file(cfg, "pkg/errs.py").read_text()
    assert "test_own_type_error_raises" in text
    assert "test_parse_returns" in text and "test_parse_raises" not in text
    assert any("cannot tell whether the error came from the arguments" in w for w in notes["parse"].dropped)
    assert notes["refused"].cases == 0 and "may be the sandbox refusing an operation" in notes["refused"].note
    assert "test_app_refusal_raises" in text and "'not allowed'" in text


# ---- 6: exceptions ----

def test_6_exceptions(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/errors.py": '''
        class PriceError(Exception):
            pass


        def builtin_error(x: int):
            raise ValueError(f"bad value {x % 2}")


        def project_error(x: int):
            raise PriceError("no price")


        def local_error(x: int):
            class LocalError(Exception):
                pass
            raise LocalError("made inside")


        def long_message(x: int):
            raise ValueError("x" * 600)


        def address_message(x: int):
            raise ValueError(repr(object()))


        def path_message(x: int):
            raise ValueError(f"cannot read {__file__}")
    '''})
    r = char(cfg, "pkg/errors.py")
    assert r.written, characterize.render_report(r)
    notes = {f.qualname: f for f in r.functions}
    text = out_file(cfg, "pkg/errors.py").read_text()
    assert "ValueError, 'ValueError', 'bad value 0'" in text or "ValueError, 'ValueError', 'bad value 1'" in text
    assert "subject.PriceError, 'PriceError', 'no price'" in text
    assert "Exception, 'LocalError', 'made inside'" in text
    assert "ValueError, 'ValueError', '" + "x" * 500 + "', True" in text
    assert notes["address_message"].cases == 0 and "an object address" in notes["address_message"].note
    assert notes["path_message"].cases == 0 and "an absolute path on this machine" in notes["path_message"].note


# ---- 7: methods and self ----

METHODS = {"pkg/__init__.py": "", "pkg/shapes.py": '''
    class Tally:
        def __init__(self, start):
            self.n = start

        def bump(self, by: int):
            self.n += by
            return self.n


    class Square:
        def __init__(self, size: int):
            self.size = size

        def area(self):
            return self.size * self.size


    class Box:
        def __init__(self):
            self.items = []

        def count(self):
            return len(self.items)

        @property
        def empty(self):
            return not self.items

        @classmethod
        def doubled(cls, n: int):
            return n * 2


    class Needy:
        def __init__(self, link):
            if not hasattr(link, "cursor"):
                raise TypeError("needs a connection")

        def go(self):
            return 1
''', "pkg/odd.py": '''
    from functools import cached_property, partialmethod


    class Odd:
        @cached_property
        def heavy(self):
            return 1

        def _set(self, value):
            return value

        def setone(self):
            return 0

        setone = partialmethod(_set, 1)
''', "tests/test_shapes.py": '''
    from pkg.shapes import Tally


    def test_tally():
        assert Tally(5).bump(1) == 6
'''}


def test_7_methods(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, METHODS)
    r = char(cfg, "pkg/shapes.py")
    assert r.written, characterize.render_report(r)
    notes = {f.qualname: f for f in r.functions}
    text = out_file(cfg, "pkg/shapes.py").read_text()
    assert notes["Tally.bump"].cases and "lambda: (((5,), {})" in text           # a repo constructor call
    assert notes["Square.area"].cases and "obj = subject.Square(*ctor[0], **ctor[1])" in text  # __init__ hints
    assert notes["Box.count"].cases and "lambda: (((), {})" in text              # no-argument constructor
    assert notes["Box.empty"].cases and "result = _finish(obj.empty)" in text     # property
    assert notes["Box.doubled"].cases and "subject.Box.doubled(*args, **kwargs)" in text  # classmethod
    assert notes["Needy.go"].cases == 0 and characterize.NO_SELF in notes["Needy.go"].note
    odd = {f.qualname: f for f in char(cfg, "pkg/odd.py").functions}
    for q in ("Odd.heavy", "Odd.setone"):
        assert odd[q].cases == 0 and "attribute lookup on the instance differs from the class function" in odd[q].note
    # No placeholder search for Needy: the three runs stay far below the 12 s it can take.
    assert r.timings["runs_s"] < 6


# ---- 8: state ----

def test_8_state(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/state.py": '''
        def sort_in_place(items: list[int]):
            items.sort()


        class Bag:
            def __init__(self):
                self.total = 0
                self.cache = {"warm": True}
                self.handle = None

            def add(self, n: int):
                self.total += n
                return self.total

            def forget(self):
                del self.cache

            def attach(self):
                self.handle = object()
                return 1
    '''})
    r = char(cfg, "pkg/state.py")
    assert r.written, characterize.render_report(r)
    notes = {f.qualname: f for f in r.functions}
    text = out_file(cfg, "pkg/state.py").read_text()
    block = text[text.index("qualname=sort_in_place"):]
    assert "('arg', 0, [" in block and "lambda: ((" in block
    assert "('attr', 'total'," in text
    assert "('gone', 'cache', None, None)" in text
    assert notes["Bag.attach"].cases == 0 and any("an object" in w for w in notes["Bag.attach"].dropped)


# ---- 9: async functions and generators ----

def test_9_async_and_generators(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/flow.py": '''
        async def double(x: int):
            return x * 2


        def evens(n: int):
            yield from range(0, min(n, 20), 2)


        async def ready():
            return True
    '''})
    r = char(cfg, "pkg/flow.py")
    assert r.written, characterize.render_report(r)
    notes = {f.qualname: f for f in r.functions}
    assert notes["double"].cases and notes["evens"].cases
    assert notes["ready"].cases == 1, notes["ready"]  # the event loop's own clock readings do not count (R4-2)
    text = out_file(cfg, "pkg/flow.py").read_text()
    assert "result = _finish(subject.evens(*args, **kwargs))" in text


# ---- 10, 10b: selection ----

PRICING = {"pkg/__init__.py": "", "pkg/pricing.py": '''
    def discount(total):
        if total < 100:
            return 0
        return total // 10


    def parse_ratio(text):
        a, b = text.split("/")
        if not b.strip():
            raise ValueError(f"no denominator in {text!r}")
        return int(a) / int(b)
''', "tests/test_pricing.py": '''
    from pkg.pricing import discount, parse_ratio


    def test_discount():
        assert discount(250) == 25
        assert discount(5) == 0


    def test_parse_ratio():
        assert parse_ratio("3/4") == 0.75
'''}


def _cand(i, rank, kills=()):
    c = characterize.Cand("f", i, {}, {}, "returns", f"p{i}", set(), (2, rank, i), ("k", i))
    c.mpos = i
    return c


def test_10_greedy_cover_unit():
    mine = [_cand(i, 10) for i in range(40)]
    credit = {3: {0, 1}, 7: {1, 2}, 9: {2}, 12: {5}}
    picked = characterize.greedy(mine[:5], mine, credit)
    assert [c.index for c in picked] == [0, 1, 2, 3, 4, 7, 12]  # 3 already covers 0 and 1; 7 adds 2; 12 adds 5
    assert len(characterize.greedy(mine[:10], mine, {k: {k} for k in range(40)})) == characterize.MAX_CASES


def test_10_selection(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, PRICING)
    r = char(cfg, "pkg/pricing.py::discount")
    assert r.written, characterize.render_report(r)
    fr = next(f for f in r.functions if f.qualname == "discount")
    assert fr.classes >= 5 and fr.cases <= characterize.MAX_CASES
    text = out_file(cfg, "pkg/pricing.py").read_text()
    # `total < 100` -> `total <= 100` is killed by a kept case: either the boundary input 100, or the str input whose
    # TypeError message names the operator ("'<' not supported ..."), which is a class representative already, so the
    # greedy step has nothing left to add for it (plan deviation, see the report).
    assert "pytest.param(((100,), {}), 10, 'int', [], id=" in text or "\"'<' not supported" in text
    assert "((250,), {}), 25" in text and "((5,), {}), 0" in text      # the repo's own examples represent their classes
    assert fr.mutants_total and fr.mutants_killed == fr.mutants_total, characterize.render_report(r)


def test_10_looping_mutant_is_not_credited(tmp_path, run_worker):
    root = write_tree(tmp_path / "w", {"m.py": '''
        def countdown(n):
            while n != 0:
                n -= 1
            return n
    '''})
    from runner import mutants
    src = (root / "m.py").read_text()
    plan = mutants.generate(src, 1, [[1, 4]], limit=16, module_source=src)
    plan = {**plan, "matrix": True, "budget": 10, "call_s": 0.3}
    spec = {"module": "m", "qualname": "countdown", "inputs": [call(3), call(0)], "indexes": [5, 9], "mutants": plan}
    out = run_worker(root, [spec], characterize=True, call_limit=1.5)["m:countdown"]["mutation"]
    assert out["matrix"] and out["total"] == len(out["kills"]) == len(out["timeouts"])
    looping = [i for i, slow in enumerate(out["timeouts"]) if slow]
    assert looping, out["changes"]
    for i in looping:
        assert not set(out["kills"][i]) & set(out["timeouts"][i])


def test_10b_credit_follows_the_instance(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/shelf.py": '''
        class Shelf:
            def __init__(self, cap):
                self.cap = cap

            def scaled(self, n: int):
                if self.cap > 10:
                    return n * self.cap
                return n
    ''', "tests/test_shelf.py": '''
        from pkg.shelf import Shelf


        def test_shelf():
            assert Shelf(5).scaled(2) == 2
            assert Shelf(20).scaled(2) == 40
    '''})
    r = char(cfg, "pkg/shelf.py")
    assert r.written, characterize.render_report(r)
    fr = next(f for f in r.functions if f.qualname == "Shelf.scaled")
    text = out_file(cfg, "pkg/shelf.py").read_text()
    assert "lambda: (((20,), {})" in text  # a case on the second instance, the only one the `n * self.cap` bugs show on
    # `self.cap > 10` -> `>= 10` / `> 11` need a cap of 10 or 11, which no repo constructor gives: they survive
    assert fr.mutants_total and fr.mutants_total - fr.mutants_killed == 2, characterize.render_report(r)
    assert fr.survived == ["`Gt -> GtE`", "`10 -> 11`"], characterize.render_report(r)


# ---- 11: acceptance ----

@needs_pytest
def test_11_acceptance(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, PRICING)
    r = char(cfg, "pkg/pricing.py")
    assert r.written, characterize.render_report(r)
    root = Path(cfg.root)
    test_file = out_file(cfg, "pkg/pricing.py")
    now = junit(root, test_file, tmp_path)
    assert now and all(v == "passed" for v in now.values()), now
    text = test_file.read_text()
    assert "import pytest" in text and "pkg.pricing" in text
    imports = {ln.split()[1] for ln in text.splitlines() if ln.startswith(("import ", "from "))}
    assert imports <= {"asyncio", "dataclasses", "inspect", "itertools", "math", "sys", "collections", "datetime", "decimal",
                       "pathlib", "uuid", "pytest", "pkg.pricing"}

    def mutated(name, old, new):
        copy = tmp_path / name
        shutil.copytree(root, copy, ignore=shutil.ignore_patterns(".git", ".legacyguard"))
        src = copy / "pkg" / "pricing.py"
        src.write_text(src.read_text().replace(old, new))
        return junit(copy, copy / test_file.relative_to(root), tmp_path)

    boundary = mutated("boundary", "total < 100", "total <= 100")
    cases = case_lines(text)
    assert set(boundary) == set(cases), (boundary, cases)
    for name, state in boundary.items():
        line = cases[name]
        # the boundary cases: input 100, and a raise whose message names the mutated operator
        expect_fail = (name.startswith("test_discount_returns") and line.strip().startswith("pytest.param(((100,)")) or (
            name.startswith("test_discount_raises") and "'<' not supported" in line)
        assert (state != "passed") == expect_fail, (name, state, line)
        if state != "passed":
            assert state.startswith("failure") and ("AssertionError" in state or state.startswith("failure: assert")), state
    assert any(v != "passed" for v in boundary.values()), boundary

    message = mutated("message", "no denominator in", "missing denominator in")
    for name, state in message.items():
        if name.startswith("test_parse_ratio_raises"):
            continue
        assert state == "passed", (name, state)
    raises = {k: v for k, v in message.items() if k.startswith("test_parse_ratio_raises")}
    assert raises
    for name, state in raises.items():
        line = cases[name]
        assert (state != "passed") == ("no denominator in" in line), (name, state, line)
        if state != "passed":
            assert state.startswith("failure") and "AssertionError" in state or state.startswith("failure: assert")


# ---- 12, 12b: removal under pytest ----

TALLY = {"pkg/__init__.py": "", "pkg/seen.py": '''
    _SEEN = []


    def tally(x: int):
        _SEEN.append(x)
        n = len(_SEEN)
        if n == 6:
            return "six"
        if n == 8:
            return None
        return n - 2
''', "tests/test_seen.py": '''
    from pkg.seen import tally


    def test_tally():
        tally(7)
'''}


@needs_pytest
def test_12_order_dependence_is_removed(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, TALLY)
    r = char(cfg, "pkg/seen.py")
    assert r.written, characterize.render_report(r)
    assert r.removed and all("assert" in why.lower() for _, why in r.removed), r.removed
    assert r.total_cases >= 1
    assert "Removed after running under pytest" in characterize.render_report(r)


@needs_pytest
def test_12_failing_conftest_writes_nothing(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {**PRICING, "tests/conftest.py": '''
        import pytest


        @pytest.fixture(autouse=True)
        def broken():
            raise RuntimeError("fixture broke")
    '''})
    final = out_file(cfg, "pkg/pricing.py")
    final.parent.mkdir(parents=True, exist_ok=True)
    r = char(cfg, "pkg/pricing.py")
    assert not r.written and not final.exists()
    assert "no cases left" in r.stop or "collected" in r.stop
    assert r.removed and "fixture broke" in " ".join(why for _, why in r.removed)
    assert not list(final.parent.glob(characterize.CANDIDATE + "*"))


@needs_pytest
def test_12_stop_on_first_failure(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {**TALLY, "pytest.ini": "[pytest]\naddopts = -x\n"})
    r = char(cfg, "pkg/seen.py")
    assert r.written, characterize.render_report(r)
    whys = [why for _, why in r.removed]
    assert any(w.startswith("not run under pytest") for w in whys), whys
    assert r.timings["pytest_rounds"] >= 2


@needs_pytest
def test_12b_candidate_is_collected_only_by_path(tmp_path):
    root = write_tree(tmp_path / "proj", {"tests/legacyguard/_lgcandidate_test_characterize_x.py": "def test_c():\n    pass\n",
                                          "tests/test_plain.py": "def test_p():\n    pass\n"})
    plain = subprocess.run([TARGET_PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--collect-only", "tests/"],
                           cwd=root, capture_output=True, text=True)
    assert "test_plain.py" in plain.stdout and "_lgcandidate_" not in plain.stdout
    direct = subprocess.run([TARGET_PY, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                             "tests/legacyguard/_lgcandidate_test_characterize_x.py"], cwd=root, capture_output=True, text=True)
    assert "1 passed" in direct.stdout


# ---- 13: overwrite rules ----

def forge(text: str, target: str | None = None) -> str:
    """The same file with a recomputed (valid) header digest, optionally naming another target."""
    if target is not None:
        text = re.sub(r"target=\S+", f"target={target}", text, count=1)
    text = re.sub(r"digest=sha256:[0-9a-f]{64}", "digest=sha256:" + "0" * 64, text, count=1)
    return re.sub(r"digest=sha256:[0-9a-f]{64}", "digest=sha256:" + characterize.digest_of(text), text, count=1)


@needs_pytest
def test_13_overwrite_rules(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, PRICING)
    final = out_file(cfg, "pkg/pricing.py")
    assert char(cfg, "pkg/pricing.py").written
    first = final.read_text()
    # recorded and unchanged: overwritten (and byte-identical with the same seeds on an unchanged tree)
    assert char(cfg, "pkg/pricing.py").written
    assert final.read_text() == first
    # one edited character: refused
    final.write_text(first.replace("def _made(make):", "def _made(make) :", 1))
    with pytest.raises(characterize.Refused, match="edited by hand"):
        char(cfg, "pkg/pricing.py")
    # with force: overwritten
    assert char(cfg, "pkg/pricing.py", force=True).written
    assert final.read_text() == first
    # a valid header naming another target: refused even with force
    other = forge(first, "pkg/other.py")
    assert characterize.read_header(other) == {"target": "pkg/other.py", "valid": True}
    final.write_text(other)
    with pytest.raises(characterize.Refused, match="name collision"):
        char(cfg, "pkg/pricing.py", force=True)
    assert final.read_text() == other


ERRORS = {"pkg/__init__.py": "", "pkg/errors.py": '''
    class RatioError(ValueError):
        pass
''', "pkg/pricing.py": '''
    from pkg import errors


    def discount(total):
        if total < 100:
            return 0
        return total // 10


    def parse_ratio(text):
        a, b = text.split("/")
        if not b.strip():
            raise errors.RatioError(f"no denominator in {text!r}")
        return int(a) / int(b)
''', "tests/test_pricing.py": PRICING["tests/test_pricing.py"]}


@needs_pytest
def test_13_qualname_merge(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, ERRORS)
    final = out_file(cfg, "pkg/pricing.py")
    assert char(cfg, "pkg/pricing.py").written
    first = final.read_text()
    old_blocks, old_late, _ = characterize.parse_blocks(first)
    ratio = [b for q, b in old_blocks if q == "parse_ratio"]
    assert ratio and old_late, first  # parse_ratio's RatioError needs a late import of pkg.errors
    src = Path(cfg.root) / "pkg" / "pricing.py"
    src.write_text(src.read_text().replace("return total // 10", "return total // 5"))
    r = char(cfg, "pkg/pricing.py::discount")
    assert r.written, characterize.render_report(r)
    text = final.read_text()
    blocks, late, _ = characterize.parse_blocks(text)
    assert [b for q, b in blocks if q == "parse_ratio"] == ratio  # kept verbatim
    assert old_late <= late                                       # the union of imports
    assert "((250,), {}), 50" in text                             # discount regenerated
    assert [q for q, _ in blocks].index("discount") < [q for q, _ in blocks].index("parse_ratio")  # source order
    # parse_ratio's behaviour changed: its kept cases fail, so a ::discount merge is refused (nothing written) ...
    merged = final.read_text()
    src.write_text(src.read_text().replace("no denominator in", "missing denominator in"))
    r = char(cfg, "pkg/pricing.py::discount")
    assert not r.written and final.read_text() == merged
    assert "kept tests of other functions fail now: parse_ratio (" in r.stop, r.stop
    assert "they pass under pytest" not in characterize.render_report(r)
    # ... unless forced, and then the headline says they fail
    r = char(cfg, "pkg/pricing.py::discount", force=True)
    assert r.written and r.kept_failing.get("parse_ratio"), characterize.render_report(r)
    head = characterize.render_report(r).splitlines()[0]
    assert f"but {r.kept_failing['parse_ratio']} kept cases for parse_ratio fail" in head, head
    assert [b for q, b in characterize.parse_blocks(final.read_text())[0] if q == "parse_ratio"] == ratio
    # parse_ratio is gone from the file: its tests are dropped, with a report line
    src.write_text(src.read_text().replace("def parse_ratio(", "def parse_fraction("))
    r = char(cfg, "pkg/pricing.py::discount")
    assert r.written, characterize.render_report(r)
    blocks, _, _ = characterize.parse_blocks(final.read_text())
    assert {q for q, _ in blocks} == {"discount"}
    assert "dropped tests for parse_ratio (no longer in pkg/pricing.py)" in characterize.render_report(r)


@needs_pytest
def test_13_kill_between_write_and_replace(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, PRICING)
    final = out_file(cfg, "pkg/pricing.py")
    assert char(cfg, "pkg/pricing.py").written
    before = final.read_bytes()
    src = Path(cfg.root) / "pkg" / "pricing.py"
    src.write_text(src.read_text().replace("return total // 10", "return total // 5"))
    stash = tmp_path / "stash.py"

    def killed(candidate, final_path):
        shutil.copy(candidate, stash)  # what a killed process leaves behind
        raise KeyboardInterrupt

    monkeypatch.setattr(characterize, "_replace", killed)
    with pytest.raises(KeyboardInterrupt):
        char(cfg, "pkg/pricing.py")
    assert final.read_bytes() == before
    candidate = final.with_name(characterize.CANDIDATE + final.name)
    shutil.copy(stash, candidate)  # a real kill skips the `finally` that removes it
    monkeypatch.undo()
    r = char(cfg, "pkg/pricing.py")
    assert r.written, characterize.render_report(r)
    assert not candidate.exists()
    assert "((250,), {}), 50" in final.read_text()


# ---- 14: test-file checks ----

@needs_pytest
def test_14_recorded_regeneration_passes_checks(tmp_path, make_cfg):
    from guardlib import audit, ledger
    from indexer import db as idb
    cfg = project(tmp_path, make_cfg, PRICING)
    final = out_file(cfg, "pkg/pricing.py")
    rel = final.relative_to(cfg.root).as_posix()
    assert char(cfg, "pkg/pricing.py").written
    first = final.read_text()
    src = Path(cfg.root) / "pkg" / "pricing.py"
    src.write_text(src.read_text().split("def parse_ratio")[0])  # parse_ratio deleted: its tests go
    r = char(cfg, "pkg/pricing.py")
    assert r.written, characterize.render_report(r)
    second = final.read_text()
    assert len(checks._test_functions(second)) < len(checks._test_functions(first)), second
    # a regenerated, recorded file with fewer test functions: no "test deleted"
    assert checks.run_checks(cfg, rel, first, second, None) == []
    # the same file with one test removed by hand: "test deleted"
    blocks, _, _ = characterize.parse_blocks(first)
    by_hand = first.replace(blocks[-1][1], "")
    assert any(b.subject.startswith("test deleted") for b in checks.run_checks(cfg, rel, first, by_hand, None))
    # a valid header that is not recorded: the normal checks (a forged header is checked)
    forged = forge(by_hand)
    assert characterize.read_header(forged)["valid"]
    assert any(b.subject.startswith("test deleted") for b in checks.run_checks(cfg, rel, first, forged, None))
    # audit._test_with_code still records its RISK
    conn = idb.connect(cfg.root)
    conn.execute("INSERT INTO test_cover(test_id, file, qualname) VALUES (?,?,?)",
                 (rel[:-3].replace("/", ".") + ".test_discount_returns", "pkg/pricing.py", "discount"))
    conn.commit()
    conn.close()
    data = ledger.fresh("s")
    audit._test_with_code(cfg, data, [rel, "pkg/pricing.py"])
    assert [f["kind"] for f in data["findings"]] == ["test_edited_with_code"]
    assert data["findings"][0]["status"] == ledger.RISK


# ---- 15: import path ----

def _layout(tmp_path, make_cfg, name: str, prefix: str, **overrides):
    files = {f"{prefix}pkg/__init__.py": "", f"{prefix}pkg/pricing.py": PRICING["pkg/pricing.py"],
             "tests/test_pricing.py": PRICING["tests/test_pricing.py"]}
    return project(tmp_path, make_cfg, files, name=name, **overrides)


@needs_pytest
@pytest.mark.parametrize("prefix, roots", [("", []), ("src/", []), ("lib/", ["lib"])], ids=["plain", "src", "source_roots"])
def test_15_layouts_import_without_pythonpath(tmp_path, make_cfg, prefix, roots):
    cfg = _layout(tmp_path, make_cfg, "proj", prefix, source_roots=roots)
    r = char(cfg, f"{prefix}pkg/pricing.py")
    assert r.written, characterize.render_report(r)
    test_file = Path(cfg.root) / OUT / characterize.output_name(f"{prefix}pkg/pricing.py")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    now = junit(Path(cfg.root), test_file, elsewhere)
    assert now and all(v == "passed" for v in now.values()), now


@needs_pytest
def test_15_installed_copy_is_refused(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, PRICING)
    assert char(cfg, "pkg/pricing.py").written
    root = Path(cfg.root)
    v = sys.version_info if TARGET_PY == sys.executable else None
    site = root / ".venv" / "lib" / (f"python{v.major}.{v.minor}" if v else "python3") / "site-packages"
    shutil.copytree(root / "pkg", site / "pkg")
    test_file = out_file(cfg, "pkg/pricing.py")
    env = {k: val for k, val in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(site)
    done = subprocess.run([TARGET_PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--rootdir={root}", str(test_file)],
                          cwd=tmp_path, capture_output=True, text=True, env=env, timeout=120)
    out = done.stdout + done.stderr
    assert done.returncode != 0, out
    assert "ImportError" in out and "an installed copy?" in out, out
    assert str((site / "pkg" / "pricing.py").resolve()) in out and str((root / "pkg" / "pricing.py").resolve()) in out, out


@needs_pytest
def test_15_root_http_does_not_shadow_stdlib(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {**PRICING, "http.py": "SHADOW = True\n"})
    r = char(cfg, "pkg/pricing.py")
    assert r.written, characterize.render_report(r)
    test_file = out_file(cfg, "pkg/pricing.py")
    probe = test_file.with_name("test_zz_probe.py")
    probe.write_text(test_file.read_text() + "\n\ndef test_zz_http():\n    import http\n"
                     "    assert not hasattr(http, 'SHADOW') and hasattr(http, 'HTTPStatus')\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    now = junit(Path(cfg.root), probe, elsewhere)
    assert now.get("test_zz_http") == "passed", now
    assert all(v == "passed" for v in now.values()), now


# ---- 17: budget ----

def test_17_small_deadline_writes_nothing(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, PRICING)
    monkeypatch.setattr(characterize, "CHARACTERIZE_DEADLINE_S", 12)
    r = char(cfg, "pkg/pricing.py")
    assert not r.written and not out_file(cfg, "pkg/pricing.py").exists()
    assert r.budget_hit == ["runs"] and r.stop == "no time to run the functions"
    assert "no time to run the functions" in characterize.render_report(r)
    assert not list(out_file(cfg, "pkg/pricing.py").parent.glob(characterize.CANDIDATE + "*"))


SLOW = {"pkg/__init__.py": "", "pkg/slow.py": '''
    import time


    class Hang:
        def __init__(self):
            while True:
                pass

        def poke(self, x: int):
            return x


    class SlowInit:
        def __init__(self):
            time.sleep(1)
''' + "".join(f'''
        def m{i}(self, x: int):
            return x + {i}
''' for i in range(1, 9))}


@needs_pytest
def test_17_run_bound(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, SLOW)
    monkeypatch.setattr(characterize, "SHARE_MATRIX_S", 0)
    walls = []
    real = diff._run_worker

    def timed(*a, **kw):
        began = time.monotonic()
        try:
            return real(*a, **kw)
        finally:
            walls.append(round(time.monotonic() - began, 2))

    monkeypatch.setattr(diff, "_run_worker", timed)
    began = time.monotonic()
    r = char(cfg, "pkg/slow.py")
    total = time.monotonic() - began
    report = characterize.render_report(r)
    t = r.timings
    print("test_17 timings:", json.dumps({**t, "worker_walls_s": walls, "total_s": round(total, 2)}))
    assert not r.stop.startswith("the runs did not finish"), report
    assert "probe_s" in t and len(walls) >= 4, (t, walls)
    for w in walls[1:4]:  # the three runs (the probe is first)
        assert w <= t["run_bound_s"] + 0.5, (w, t)
    hang = next(f for f in r.functions if f.qualname == "Hang.poke")
    assert "building self timed out" in hang.note, report
    assert total < characterize.CHARACTERIZE_DEADLINE_S, total


@needs_pytest
def test_17_failed_matrix_run_is_reported(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, PRICING)
    real = diff._run_worker

    def matrix_times_out(cfg_, py, root, path_list, specs, *a, **kw):
        if any((s.get("mutants") or {}).get("matrix") for s in specs):
            return {diff.FAILED: "timed out"}
        return real(cfg_, py, root, path_list, specs, *a, **kw)

    monkeypatch.setattr(diff, "_run_worker", matrix_times_out)
    r = char(cfg, "pkg/pricing.py")
    report = characterize.render_report(r)
    assert r.written, report
    assert "matrix" in r.budget_hit, report
    assert "Note: the planted-bug run did not finish (timed out); cases chosen by outcome class only." in report
    assert all(f.mutants_total == 0 for f in r.functions), report


def test_3_cause_named_when_the_unfrozen_runs_agree(tmp_path, make_cfg, monkeypatch):
    """B and C can return the same reading (two processes calling time.time() within the float's resolution); the
    cause is then named from A (frozen clock) against B, and must still say "time readings", not "unclassified"."""
    import threading
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/st.py": '''
        import time


        def stamp():
            return time.time()
    '''})
    real = diff._run_worker
    got_b, b_done = {}, threading.Event()

    def runs(cfg_, py, root, path_list, specs, timeout, edit, overrides=None, **kw):
        out = real(cfg_, py, root, path_list, specs, timeout, edit, overrides, **kw)
        seed = ((overrides or {}).get("env") or {}).get("PYTHONHASHSEED")
        if seed == "11":
            got_b.update(out)
            b_done.set()
        elif seed == "22":  # C returns B's very values: the two unfrozen runs agree
            assert b_done.wait(60)
            out = {**out, "pkg.st:stamp": {**out["pkg.st:stamp"], "results": got_b["pkg.st:stamp"]["results"]}}
        return out

    monkeypatch.setattr(diff, "_run_worker", runs)
    r = char(cfg, "pkg/st.py", seeds=(11, 22, 33))
    fr = next(f for f in r.functions if f.qualname == "stamp")
    assert fr.cases == 0 and fr.dropped == {"disagreed between runs (time readings)": 1}, characterize.render_report(r)


# ---- Sprint 7.7 fixes (docs/research/2026-12-sprint7-7-fixes-plan.md): F7 classmethods keep planted bugs ----

SHAPES = {"pkg/__init__.py": "", "pkg/figure.py": '''
    class Shape:
        def __init__(self, k: int):
            self.k = k

        @classmethod
        def from_sides(cls, a: int, b: int):
            if a > b:
                return cls.__name__ + str(a * b)
            return cls.__name__ + str(a + b)

        @staticmethod
        def scale(a: int, b: int):
            if a > b:
                return a * b
            return a - b

        @property
        def twice(self):
            if self.k > 3:
                return self.k * 2
            return self.k + 1
''', "tests/test_figure.py": '''
    from pkg.figure import Shape


    def test_figure():
        assert Shape.from_sides(3, 2) == "Shape6"
        assert Shape.from_sides(1, 4) == "Shape5"
        assert Shape.scale(3, 2) == 6
        assert Shape.scale(1, 4) == -3
        assert Shape(5).twice == 10
        assert Shape(1).twice == 2
'''}


def test_f7a_classmethod_matrix_characterize(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, SHAPES)
    r = char(cfg, "pkg/figure.py")
    text = characterize.render_report(r)
    assert r.written, text
    fr = next(f for f in r.functions if f.qualname == "Shape.from_sides")
    assert fr.cases and fr.mutants_total > 0, text
    assert "Shape.from_sides: no planted bugs" not in text and "recompiled on its own" not in text, text


def test_f7c_static_property_unchanged(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, SHAPES)
    r = char(cfg, "pkg/figure.py")
    text = characterize.render_report(r)
    assert r.written, text
    rows = {f.qualname: (f.cases, f.classes, f.mutants_total, f.mutants_killed, list(f.survived)) for f in r.functions}
    # Pinned on this fixture before the F7 change (lg_worker._compile_variant): plain-function bindings are untouched.
    assert rows["Shape.scale"] == (4, 3, 5, 5, []), text
    assert rows["Shape.twice"] == (1, 1, 8, 3, ["`Gt -> GtE`", "`3 -> 4`", "`returns None`"]), text


# ---- Sprint 7.7 fixes, F1: @overload stubs, property accessors and repeated definitions share one qualname ----

OVER = {"pkg/__init__.py": "", "pkg/over.py": '''
    import typing
    from typing import overload


    @overload
    def convert(x: int) -> int: ...
    @overload
    def convert(x: str) -> str: ...
    def convert(x):
        if isinstance(x, int):
            return x * 2
        return x.upper()


    class Reader:
        @typing.overload
        def token(self, box: dict) -> int: ...
        @typing.overload
        def token(self, box: list) -> int: ...
        def token(self, box):
            box["seen"] = len(box) + 10
            return len(box) * 3


    def plain(n: int):
        if n > 5:
            return n - 5
        return n + 100
''', "tests/test_over.py": '''
    from pkg.over import Reader, convert, plain


    def test_over():
        assert convert(3) == 6
        assert convert("ab") == "AB"
        assert Reader().token({"k": 5}) == 6
        assert plain(4) == 104
        assert plain(9) == 4
'''}


def _defs(text: str) -> list[str]:
    import ast
    return [n.name for n in ast.parse(text).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _collected(root: Path, test_file: Path, cwd: Path) -> int:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run([TARGET_PY, "-m", "pytest", "-q", "--collect-only", "-p", "no:cacheprovider", f"--rootdir={root}",
                           str(test_file)], cwd=cwd, capture_output=True, text=True, env=env, timeout=120)
    return sum(1 for ln in done.stdout.splitlines() if "::" in ln)


def _drops_agree(r) -> None:
    rows = sum(sum(f.dropped.values()) for f in r.functions)
    assert rows == sum(r.dropped.values()), (rows, r.dropped, [(f.qualname, f.dropped) for f in r.functions])


@needs_pytest
def test_f1a_overload_whole_file(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OVER)
    r = char(cfg, "pkg/over.py")
    text = characterize.render_report(r)
    assert r.written, text
    names = [f.qualname for f in r.functions]
    assert sorted(names) == ["Reader.token", "convert", "plain"], names
    for q in ("convert", "Reader.token"):
        assert f"{q}: 2 `@overload` stubs skipped; the implementation is characterized" in r.notes, r.notes
    assert "did not run" not in text, text
    out = out_file(cfg, "pkg/over.py").read_text()
    defs = _defs(out)
    assert defs.count("test_convert_returns") == 1 and len(defs) == len(set(defs)), defs
    assert _collected(Path(cfg.root), out_file(cfg, "pkg/over.py"), tmp_path) == r.total_cases, text


def test_f1b_overload_qualname_merge(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OVER)
    first = char(cfg, "pkg/over.py")
    assert first.written, characterize.render_report(first)
    before = characterize.parse_blocks(out_file(cfg, "pkg/over.py").read_text())[0]
    r = char(cfg, "pkg/over.py::Reader.token")
    assert r.written, characterize.render_report(r)
    out = out_file(cfg, "pkg/over.py").read_text()
    after = characterize.parse_blocks(out)[0]
    assert len([q for q, _ in after if q == "Reader.token"]) == len([q for q, _ in before if q == "Reader.token"]) >= 1
    assert [b for b in after if b[0] != "Reader.token"] == [b for b in before if b[0] != "Reader.token"]
    defs = _defs(out)
    assert len(defs) == len(set(defs)), defs


def test_f1c_drop_counts_agree(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, OVER)
    whole = char(cfg, "pkg/over.py")
    _drops_agree(whole)
    one = char(cfg, "pkg/over.py::convert")
    _drops_agree(one)
    assert [f.qualname for f in one.functions] == ["convert"]


def test_f1d_only_stubs(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/shapes.py": '''
        from typing import overload


        @overload
        def shape(x: int) -> int: ...
        @overload
        def shape(x: str) -> str: ...


        def real(x: int):
            return x + 1
    '''})
    with pytest.raises(characterize.Refused) as stop:
        char(cfg, "pkg/shapes.py::shape")
    assert "only `@overload` stubs" in str(stop.value)
    keep, skipped, _notes = characterize._functions((Path(cfg.root) / "pkg/shapes.py").read_text())
    assert [s.qualname for s in keep] == ["real"] and dict(skipped)["shape"].startswith("only `@overload` stubs")


def test_f1e_redefinition(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/twice.py": '''
        def f(n: int):
            return n + 1


        def f(n: int):
            if n > 3:
                return n * 7
            return n - 70
    ''', "tests/test_twice.py": '''
        from pkg.twice import f


        def test_f():
            assert f(5) == 35
            assert f(1) == -69
    '''})
    r = char(cfg, "pkg/twice.py")
    text = characterize.render_report(r)
    assert r.written, text
    assert [f.qualname for f in r.functions] == ["f"], text
    assert "f: defined 2 times in the file; the last definition (line 5) is characterized" in r.notes, r.notes
    out = out_file(cfg, "pkg/twice.py").read_text()
    assert "((5,), {}), 35" in out and "((1,), {}), -69" in out, out
    assert "((5,), {}), 6" not in out, out


def test_f1f_duplicate_blocks_collapsed(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/pair.py": '''
        def g(n: int):
            if n > 2:
                return n * 4
            return n + 40


        def other(n: int):
            return n - 1
    ''', "tests/test_pair.py": '''
        from pkg.pair import g, other


        def test_pair():
            assert g(3) == 12
            assert g(1) == 41
            assert other(5) == 4
    '''})
    first = char(cfg, "pkg/pair.py")
    assert first.written, characterize.render_report(first)
    final = out_file(cfg, "pkg/pair.py")
    text = final.read_text()
    blocks = characterize.parse_blocks(text)[0]
    g_block = next(b for q, b in blocks if q == "g")
    # An older version wrote the same block twice: duplicate it, then give the file a valid digest and record it.
    old = text.replace(g_block, g_block + "\n\n" + g_block, 1)
    head = characterize.HEADER_LINE.search(old)
    old = old.replace(head.group("digest"), characterize.digest_of(old))
    final.write_text(old)
    final_rel = final.relative_to(cfg.root).as_posix()
    characterize._write_record(cfg, final_rel, __import__("hashlib").sha256(final.read_bytes()).hexdigest())
    assert [q for q, _ in characterize.parse_blocks(old)[0]].count("g") == 2 * [q for q, _ in blocks].count("g")
    r = char(cfg, "pkg/pair.py::other")
    assert r.written, characterize.render_report(r)
    after = characterize.parse_blocks(final.read_text())[0]
    assert [b for q, b in after if q == "g"] == [b for q, b in blocks if q == "g"]
    assert "removed 1 duplicate test blocks for g (written by an older version)" in r.notes, r.notes


def test_f1g_stub_alias():
    text = '''
import typing as t


def overload_handler(kind):
    def wrap(fn):
        return fn
    return wrap


@t.overload
def a(x: int) -> int: ...
def a(x):
    return x


@overload_handler("x")
def b(x):
    return x
'''
    keep, skipped, notes = characterize._functions(text)
    assert [s.qualname for s in keep] == ["overload_handler", "a", "b"]
    assert notes == ["a: 1 `@overload` stubs skipped; the implementation is characterized"]
    stub = next(s for s in characterize.symbols.extract(text)[0] if s.qualname == "a")
    assert characterize._is_overload_stub(stub)
    for decs in (["overload"], ["typing.overload"], ["typing_extensions.overload"], ["t.overload"]):
        assert characterize._is_overload_stub(type("S", (), {"decorators": decs})())
    for decs in (["overload_handler('x')"], ["overload()"], ["overloaded"], []):
        assert not characterize._is_overload_stub(type("S", (), {"decorators": decs})())


def test_f1h_property_setter(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/box.py": '''
        class Box:
            def __init__(self, items: list):
                self.items = items

            @property
            def size(self):
                if len(self.items) > 2:
                    return len(self.items) * 10
                return len(self.items)

            @size.setter
            def size(self, v):
                self.items = list(range(v + 7))
    ''', "tests/test_box.py": '''
        from pkg.box import Box


        def test_box():
            assert Box([1, 2, 3]).size == 30
            assert Box([]).size == 0
    '''})
    r = char(cfg, "pkg/box.py")
    text = characterize.render_report(r)
    assert r.written, text
    assert [f.qualname for f in r.functions] == ["Box.__init__", "Box.size"], text
    assert "Box.size: property setter/deleter skipped; the getter is characterized" in r.notes, r.notes
    fr = r.functions[1]
    assert fr.cases, text
    assert not any(w.startswith("raised before the function body ran") for w in r.dropped), r.dropped
    out = out_file(cfg, "pkg/box.py").read_text()
    assert "result = _finish(obj.size)" in out, out
    for line in case_lines(out).values():
        assert "}), (), {}), " in line, line   # (constructor), then no arguments: no `v` in any case
    assert all("7" not in s for s in fr.survived), fr.survived              # planted bugs come from the getter


# ---- Sprint 7.7 fixes, F2: whole-file runs reach 8 functions; the count cap is worded apart from time ----

MANY = {"pkg/__init__.py": "", "pkg/many.py": "".join(f'''
    def f{k}(x: int):
        return x + {k * 11 + 20}

''' for k in range(10)), "tests/test_many.py": "from pkg.many import " + ", ".join(f"f{k}" for k in range(10)) + "\n\n\n"
    "def test_many():\n" + "".join(f"    assert f{k}({k + 30}) == {k + 30 + k * 11 + 20}\n" for k in range(10))}
CAP_NOTE = "not run in this call (at most 8 functions per run); run again with ::qualname"


def test_f2a_run_count_rule():
    assert characterize.run_count(42, 2.0, 10) == 8
    assert characterize.run_count(37, 2.0, 10) == 7
    assert characterize.run_count(30, 2.0, 10) == 6
    assert characterize.run_count(8, 2.0, 3) == 1
    assert characterize.run_count(42, 2.0, 5) == 5


@needs_pytest
def test_f2b_whole_file_reaches_eight(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, MANY)
    r = characterize.run(cfg, "pkg/many.py", seeds=SEEDS, started=time.monotonic() + 20)
    text = characterize.render_report(r)
    assert r.written, text
    rows = {f.qualname: f for f in r.functions}
    assert sum(1 for f in r.functions if f.cases) == 8, text
    assert rows["f8"].note == CAP_NOTE and rows["f9"].note == CAP_NOTE, text
    assert "Time budget hit" not in text, text
    # Without the injected start, only the count-cap wording is asserted: it is decided before any time check.
    plain = characterize.run(cfg, "pkg/many.py", seeds=SEEDS)
    rows = {f.qualname: f for f in plain.functions}
    assert rows["f8"].note == CAP_NOTE and rows["f9"].note == CAP_NOTE, characterize.render_report(plain)


def test_f2c_time_wording_kept(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, MANY)
    monkeypatch.setattr(characterize, "SHARE_INPUTS_S", 0)
    r = char(cfg, "pkg/many.py")
    text = characterize.render_report(r)
    assert not r.written and "inputs" in r.budget_hit, text
    assert rows_note(r, "f0") == "not run in this call (time); run again with ::qualname", text
    assert "Time budget hit in: inputs" in text, text
    assert "at most 8 functions" not in text, text


def rows_note(r, q: str) -> str:
    return next(f.note for f in r.functions if f.qualname == q)


@needs_pytest
def test_f2d_deadline_bound(tmp_path, make_cfg, monkeypatch):
    cfg = project(tmp_path, make_cfg, {"pkg/__init__.py": "", "pkg/sleepy.py": "import time\n\n" + "".join(f'''
        def s{k}(x: int):
            time.sleep(3)
            return x + {k}

    ''' for k in range(8)), "tests/test_sleepy.py": "from pkg.sleepy import " + ", ".join(f"s{k}" for k in range(8))
        + "\n\n\ndef test_sleepy():\n" + "".join(f"    s{k}(1)\n" for k in range(8))})
    for name, value in (("CHARACTERIZE_DEADLINE_S", 20), ("SHARE_INPUTS_S", 4), ("SHARE_MATRIX_S", 3), ("SHARE_PYTEST_S", 8),
                        ("MARGIN_S", 2), ("MIN_RUNS_S", 3), ("MIN_MATRIX_S", 2), ("MIN_ROUND_S", 3)):
        monkeypatch.setattr(characterize, name, value)
    began = time.monotonic()
    r = char(cfg, "pkg/sleepy.py")
    total = time.monotonic() - began
    assert total < 20 + 5, (total, r.timings, characterize.render_report(r))
    out = out_file(cfg, "pkg/sleepy.py")
    if r.written:
        now = junit(Path(cfg.root), out, tmp_path)
        assert now and all(v == "passed" for v in now.values()), now
    else:
        assert not out.exists()


# ---- Sprint 7.7 fixes, F3 (D7 (a)): a whole-file run names the earlier blocks it removed ----

def test_f3a_whole_file_names_removed_blocks(tmp_path, make_cfg):
    cfg = project(tmp_path, make_cfg, MANY)
    one = char(cfg, "pkg/many.py::f9")
    assert one.written, characterize.render_report(one)
    r = characterize.run(cfg, "pkg/many.py", seeds=SEEDS, started=time.monotonic() + 20)
    text = characterize.render_report(r)
    assert r.written, text
    assert (f"removed the earlier tests for f9 (this run did not characterize it: {CAP_NOTE}); run again with ::f9 to "
            "get them back") in r.notes, text
    assert "f9" not in {q for q, _ in characterize.parse_blocks(out_file(cfg, "pkg/many.py").read_text())[0]}
