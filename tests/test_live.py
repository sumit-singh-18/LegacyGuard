"""Live replay (runner/live.py, runner/lg_live.py): edited functions judged on the calls the project's own tests make."""
import sys

import pytest

from conftest import write_tree
from runner import diff, live

pytest.importorskip("pytest")

# A Form cannot be built from a signature and cannot be pickled (it holds a lock and a lambda).
FORM = '''
import threading


class Field:
    def __init__(self, name, check, strict=False):
        self.name, self.check, self.strict = name, check, strict


class Form:
    def __init__(self, *fields):
        if not fields or not all(isinstance(f, Field) for f in fields):
            raise TypeError("a form needs fields")
        self.lock = threading.Lock()
        self.fields = list(fields)
        self.seen = []

    def validate(self, data):
        errors = {}
        for f in self.fields:
            value = data.get(f.name)
            if value is None:
                errors[f.name] = "missing"
            elif not f.check(value):
                errors[f.name] = "bad"
        self.seen.append(len(errors))
        return errors


def label(form, field):
    if not isinstance(form, Form) or not isinstance(field, Field):
        raise TypeError("form and field wanted")
    text = field.name.title()
    if field.strict:
        text += " *"
    return text


def pairs(form):
    if not isinstance(form, Form):
        raise TypeError("a form is wanted")
    for f in form.fields:
        yield f.name
'''
TESTS = '''
from pkg.forms import Field, Form, label, pairs


def make():
    return Form(Field("age", lambda v: v > 0), Field("name", lambda v: bool(v)))


def test_ok():
    assert make().validate({"age": 3, "name": "x"}) == {}


def test_some_errors():
    assert make().validate({"age": -1})


def test_label():
    form = make()
    assert label(form, form.fields[0])


def test_pairs():
    assert list(pairs(make()))
'''


def check(tmp_path, make_cfg, old, new, tests=TESTS, **bd):
    files = {"pkg/__init__.py": "", "tests/test_forms.py": tests}
    root = write_tree(tmp_path / "proj", {**files, "pkg/forms.py": new})
    base = write_tree(tmp_path / "base", {**files, "pkg/forms.py": old})
    old, new = (base / "pkg/forms.py").read_text(), (root / "pkg/forms.py").read_text()
    assert old != new
    cfg = make_cfg(root, behavioral_diff={"live": {"enabled": True}, **bd})
    targets = diff.changed_targets("pkg/forms.py", old, new)
    return {r.qualname: r for r in diff.run(cfg, str(base), str(root), targets, harvest={})}


def test_difference_on_an_object_only_the_tests_can_build(tmp_path, make_cfg):
    new = FORM.replace('errors[f.name] = "missing"', 'errors[f.name] = "absent"')
    r = check(tmp_path, make_cfg, FORM, new)["Form.validate"]
    assert r.status == diff.DIFFERENT, r.reason
    first = r.differences[0]
    assert first["source"] == "live" and "test_some_errors" in first["call"]
    assert "missing" in first["before"] and "absent" in first["after"]
    assert "[live]" in diff.format_wake(r, "f1")


def test_refactor_passes_on_live_calls(tmp_path, make_cfg):
    new = FORM.replace('''            if value is None:
                errors[f.name] = "missing"
            elif not f.check(value):
                errors[f.name] = "bad"''', '''            problem = "missing" if value is None else "" if f.check(value) else "bad"
            if problem:
                errors[f.name] = problem''')
    r = check(tmp_path, make_cfg, FORM, new)["Form.validate"]
    assert r.status == diff.DONE, r.reason
    assert r.live_calls == 2 and r.live_varied and r.statements_reached == r.statements_total
    assert "observed in place" in diff.format_note([r])


def test_without_live_calls_it_is_untested(tmp_path, make_cfg):
    new = FORM.replace('text += " *"', 'text += " (*)"')
    r = check(tmp_path, make_cfg, FORM, new, live={"enabled": False})["label"]
    assert r.status == diff.UNTESTED


def test_variation_flips_an_attribute_the_tests_never_set(tmp_path, make_cfg):
    """No test has a strict field. Forking at the live call and flipping field.strict reaches the changed line."""
    new = FORM.replace('text += " *"', 'text += " (*)"')
    r = check(tmp_path, make_cfg, FORM, new)["label"]
    assert r.status == diff.DIFFERENT, r.reason
    first = r.differences[0]
    assert first["source"] == "live-varied" and "with field.strict=True" in first["call"]
    assert "may never occur in real use" in diff.format_wake(r, "f1")


def test_unreached_statement_stays_untested(tmp_path, make_cfg):
    new = FORM.replace('''    if field.strict:
        text += " *"''', '''    if field.strict:
        text += " *"
    if len(form.fields) > 90:
        text += "!"''')
    r = check(tmp_path, make_cfg, FORM, new)["label"]
    assert r.status == diff.UNTESTED and "never ran" in r.reason and r.statements_reached < r.statements_total


def test_generator_values_are_compared(tmp_path, make_cfg):
    r = check(tmp_path, make_cfg, FORM, FORM.replace("yield f.name", "yield f.name.upper()"))["pairs"]
    assert r.status == diff.DIFFERENT, r.reason
    assert "age" in r.differences[0]["before"] and "AGE" in r.differences[0]["after"]


def test_effect_on_self_is_compared(tmp_path, make_cfg):
    r = check(tmp_path, make_cfg, FORM, FORM.replace("self.seen.append(len(errors))", "self.seen.append(bool(errors))"))["Form.validate"]
    assert r.status == diff.DIFFERENT, r.reason
    assert "self.seen" in r.differences[0]["after"]


def test_random_results_are_not_a_difference(tmp_path, make_cfg):
    old = FORM.replace("return text\n", "return text + str(__import__('time').time_ns())\n")
    r = check(tmp_path, make_cfg, old, old.replace('text += " *"', 'text = text + " *"'))["label"]
    assert r.status == diff.UNTESTED and not r.differences


def test_returned_function_is_no_evidence(tmp_path, make_cfg):
    old = FORM + '''

def checker(form, limit):
    if not isinstance(form, Form):
        raise TypeError("a form is wanted")

    def run(n):
        return n > limit
    return run
'''
    tests = TESTS + '''

def test_checker():
    from pkg.forms import checker
    assert callable(checker(make(), 3))
'''
    got = check(tmp_path, make_cfg, old, old.replace("return n > limit", "return n >= limit"), tests)
    assert got["checker"].status == diff.UNTESTED
    assert "functions or iterators" in got["checker"].live_note


def test_caught_exceptions_are_not_outcomes(tmp_path, make_cfg):
    old = FORM + '''

def first(form):
    if not isinstance(form, Form):
        raise TypeError("a form is wanted")
    try:
        form.fields[99]
    except IndexError:
        note = "short"
    return None
'''
    tests = TESTS + '''

def test_first():
    from pkg.forms import first
    assert first(make()) is None
'''
    r = check(tmp_path, make_cfg, old, old.replace('note = "short"', 'note = "small"'), tests)["first"]
    assert not r.differences and r.live_compared
    assert r.status == diff.UNTESTED and r.reason.startswith(diff.BLIND_REASON)  # nobody reads `note`


def test_planted_bugs_score_live_calls(tmp_path, make_cfg):
    new = FORM.replace('errors[f.name] = "missing"', 'errors.update({f.name: "missing"})')
    r = check(tmp_path, make_cfg, FORM, new)["Form.validate"]
    assert r.status == diff.DONE, r.reason
    assert r.mutants_total and r.mutants_killed


def test_the_tree_and_the_tests_are_left_alone(tmp_path, make_cfg):
    """A varied path must not let the forked call write into the project."""
    old = FORM + '''

def save(form, where, strict=False):
    if not isinstance(form, Form):
        raise TypeError("a form is wanted")
    if strict:
        open(where, "w").write("x")
    return 1
'''
    tests = TESTS + '''

def test_save():
    from pkg.forms import save
    import pkg.forms
    assert save(make(), pkg.forms.__file__) == 1
'''
    r = check(tmp_path, make_cfg, old, old.replace("    return 1\n", "    return 0 + 1\n"), tests)["save"]
    assert r.status == diff.DONE, r.reason
    assert (tmp_path / "proj/pkg/forms.py").read_text().startswith("import threading")
    assert (tmp_path / "base/pkg/forms.py").read_text().startswith("import threading")


def test_switch_and_notes(tmp_path, make_cfg):
    new = FORM.replace('"missing"', '"absent"')
    r = check(tmp_path, make_cfg, FORM, new, tests="def test_x():\n    pass\n")["Form.validate"]
    assert r.status != diff.DIFFERENT or r.differences[0]["source"] != "live"


def test_files_are_ranked_by_name_and_mention(tmp_path, make_cfg):
    root = write_tree(tmp_path / "p", {"pkg/forms.py": FORM, "tests/test_forms.py": "", "tests/test_other.py": "validate = 1\n",
                                       "tests/test_none.py": "x = 1\n", "tests/helpers.py": "validate\n"})
    t = diff.Target("pkg/forms.py", "Form.validate", "method", [], "h")
    assert live.test_files(str(root), [t], 8) == ["tests/test_forms.py", "tests/test_other.py"]


@pytest.mark.skipif(sys.version_info < (3, 10), reason="dev interpreter only")
def test_attribute_chains_put_conditions_first():
    text = "def f(self, a):\n    x = self.one\n    if a.two.three and self.four:\n        return a.one\n    return x\n"
    got = live._chains(text)
    assert got.index(["self", "four"]) < got.index(["self", "one"]) and ["a", "two", "three"] in got


def test_result_that_depends_on_hidden_state_is_not_a_difference(tmp_path, make_cfg):
    """The old code gives 0 or 1 on the same input, by a counter the arguments do not show. The new code giving the
    other one first is no evidence of a change."""
    old = FORM + """

COUNT = []


def turn(form):
    if not isinstance(form, Form):
        raise TypeError("a form is wanted")
    COUNT.append(1)
    return len(COUNT) % 2
"""
    tests = TESTS + """

def test_turn():
    from pkg.forms import turn
    form = make()
    assert [turn(form) for _ in range(4)]
"""
    r = check(tmp_path, make_cfg, old, old.replace("return len(COUNT) % 2", "return (len(COUNT) + 1) % 2"), tests)["turn"]
    assert r.status == diff.UNTESTED and "disagreed with itself" in r.reason


def test_only_test_modules_are_run(tmp_path, make_cfg):
    root = write_tree(tmp_path / "p", {"pkg/forms.py": FORM, "pkg/testing.py": "validate = 1\n", "tests/test_forms.py": ""})
    t = diff.Target("pkg/forms.py", "Form.validate", "method", [], "h")
    assert live.test_files(str(root), [t], 8) == ["tests/test_forms.py"]


SLOTTED = """
class Token:
    __slots__ = ("text", "pos")

    def __init__(self, text):
        self.text, self.pos = text, 0


def read(token):
    if not isinstance(token, Token):
        raise TypeError("a token is wanted")
    token.pos += 1
    return token.text.upper()
"""


def test_slotted_objects_are_told_apart(tmp_path, make_cfg):
    """repr shows nothing of a class with __slots__. Read that way all tokens look alike, and a wrong result for one
    passes as the right result of another."""
    tests = TESTS + """

def test_read():
    from pkg.forms import Token, read
    assert [read(Token(t)) for t in ("a", "b")]
"""
    old = FORM + SLOTTED
    got = check(tmp_path / "x", make_cfg, old, old.replace("token.text.upper()", "'A'"), tests)["read"]
    assert got.status == diff.DIFFERENT and "'B'" in got.differences[0]["before"]
    got = check(tmp_path / "y", make_cfg, old, old.replace("token.pos += 1", "token.pos += 2"), tests)["read"]
    assert got.status == diff.DIFFERENT and "pos" in got.differences[0]["after"], got.reason


def test_repr_with_the_objects_own_id_is_stable():
    from runner import lg_codec

    class Tag:
        __slots__ = ()

        def __repr__(self):
            return f"<tag @ {id(self)}>"
    assert lg_codec.canon(Tag())["v"] == "<tag @ 0x…>"


def test_places_modules_and_path_caches_are_not_behaviour():
    """Found on fresh projects (2026-12-17): an object that kept a stack entry or a module, and a Path argument, read as
    changed although the code did the same."""
    import pathlib
    import re
    import traceback

    from runner import lg_codec

    class Holder:
        pass
    a, b = Holder(), Holder()
    a.made, b.made = traceback.extract_stack(limit=1)[0], None
    b.made = traceback.extract_stack(limit=1)[0]
    assert a.made.lineno != b.made.lineno and lg_codec.canon(a) == lg_codec.canon(b)
    a.lib = re
    before = lg_codec.canon(a)
    re.compile("never compiled before")
    assert lg_codec.canon(a) == before and "module" in str(before)
    path = pathlib.PurePosixPath("/a/b")
    lg_codec.INSIDE["read"] = "all"
    try:
        before = lg_codec.canon(path)
        path.parts, path.name
        assert lg_codec.canon(path) == before
    finally:
        lg_codec.INSIDE["read"] = None


def test_hidden_difference_is_named(tmp_path, make_cfg):
    """Both versions return a Form, so the short texts are the same: the message says where the two differ."""
    old = FORM + """

def grow(form):
    if not isinstance(form, Form):
        raise TypeError("a form is wanted")
    made = Form(*form.fields)
    made.seen = [1]
    return made
"""
    tests = TESTS + """

def test_grow():
    from pkg.forms import grow
    assert grow(make())
"""
    r = check(tmp_path, make_cfg, old, old.replace("made.seen = [1]", "made.seen = [2]"), tests)["grow"]
    assert r.status == diff.DIFFERENT
    assert "differs at result.seen[0]: 1" in r.differences[0]["before"] and "differs at result.seen[0]: 2" in r.differences[0]["after"]


# ---- deeper variations, rejections, blind passes (2026-12-17, from the misses of the fresh set) ----

def test_property_is_varied(tmp_path, make_cfg):
    """`text` is a property, so it cannot be set; the edit only matters when it is empty."""
    src = '''class Block:
    def __init__(self, lines):
        self.lines = tuple(lines)

    @property
    def text(self):
        return "".join(self.lines)


def render(block):
    if not isinstance(block, Block):
        raise TypeError("a block is wanted")
    out = ["<"]
    if block.text:
        out.append(block.text)
    out.append(">")
    return out
'''
    tests = '''from pkg.forms import Block, render


def test_render():
    assert render(Block(["a"])) == ["<", "a", ">"]
'''
    r = check(tmp_path, make_cfg, src, src.replace("    if block.text:\n        out.append", "    out.append"), tests)["render"]
    assert r.status == diff.DIFFERENT and r.differences[0]["source"] == "live-varied"
    assert "block.text=''" in r.differences[0]["call"], r.differences[0]["call"]


def test_value_inside_an_argument_is_varied(tmp_path, make_cfg):
    src = '''class State:
    pass


def join(token, state):
    if not isinstance(state, State):
        raise TypeError("a state is wanted")
    text = "".join(c["raw"] for c in token["children"])
    return text.replace("<br>", "|")
'''
    tests = '''from pkg.forms import State, join


def test_join():
    assert join({"children": [{"raw": "ab"}]}, State()) == "ab"
'''
    r = check(tmp_path, make_cfg, src, src.replace('text.replace("<br>", "|")', "text"), tests)["join"]
    assert r.status == diff.DIFFERENT, r.reason
    assert "token['children'][0]['raw']=" in r.differences[0]["call"], r.differences[0]["call"]


def test_str_subclass_keeps_its_class(tmp_path, make_cfg):
    src = '''class Word(str):
    def __init__(self, text):
        self.last = text.split()[-1] if text.split() else ""


def plural(word):
    if not isinstance(word, Word):
        raise TypeError("a word is wanted")
    return word + "s" if word.last[:1].isupper() else word[:-1] + "ies"
'''
    tests = '''from pkg.forms import Word, plural


def test_plural():
    assert plural(Word("Sally")) == "Sallys"
'''
    r = check(tmp_path, make_cfg, src, src.replace("word.last[:1].isupper()", "word[:1].isupper()"), tests)["plural"]
    assert any("word='Sally sally'" in d["call"] for d in r.differences), (r.reason, r.differences[:1])


def test_attribute_asked_for_by_name(tmp_path, make_cfg):
    old = FORM + '''

def kind(note, form):
    if not isinstance(form, Form):
        raise TypeError("a form is wanted")
    note = getattr(note, "inner", note)
    return str(note).startswith("a")
'''
    tests = TESTS + '''

def test_kind():
    from pkg.forms import kind
    assert kind("abc", make())
'''
    r = check(tmp_path, make_cfg, old, old.replace('    note = getattr(note, "inner", note)\n', ""), tests)["kind"]
    assert r.status == diff.DIFFERENT and "an object with inner=" in r.differences[0]["call"], (r.reason, r.differences[:1])


REJECT = '''class Wrong(Exception):
    pass


def size(text: str) -> int:
    if not text:
        raise Wrong("empty")
    return len(text)
'''


def _plain_check(tmp_path, make_cfg, old, new):
    root = write_tree(tmp_path / "proj", {"pkg/__init__.py": "", "pkg/m.py": new})
    base = write_tree(tmp_path / "base", {"pkg/__init__.py": "", "pkg/m.py": old})
    return {r.qualname: r for r in diff.run(make_cfg(root), str(base), str(root), diff.changed_targets("pkg/m.py", old, new), harvest={})}


def test_another_error_for_a_rejected_value(tmp_path, make_cfg):
    got = _plain_check(tmp_path, make_cfg, REJECT, REJECT.replace('raise Wrong("empty")', 'raise TypeError("empty")'))["size"]
    assert got.status == diff.DIFFERENT
    assert got.differences[0]["before_raw"]["type"] == "Wrong" and got.differences[0]["after_raw"]["type"] == "TypeError"


def test_other_rejections_stay_quiet(tmp_path, make_cfg):
    """A check that names a wrong type better than len() did, and an assert: no finding on guesses."""
    assert not diff.rejection_changed({"deliberate": True, "type": "Wrong"}, {"type": "Wrong"})
    for i, (old, new) in enumerate([
            ("def size(text):\n    n = len(text)\n    return n\n",
             "def size(text):\n    if not hasattr(text, '__len__'):\n        raise ValueError('text is wanted')\n    n = len(text)\n    return n\n"),
            ("def size(text):\n    assert text\n    return len(text)\n",
             "def size(text):\n    if not text:\n        raise ValueError('empty')\n    return len(text)\n")]):
        got = _plain_check(tmp_path / str(i), make_cfg, old, new)["size"]
        assert not got.differences, (i, got.differences[:1])


def test_blind_pass_is_not_verified():
    t = diff.Target.__new__(diff.Target)
    t.__dict__.update(qualname="f", file="m.py", via="", kind="function")
    for total, killed, status in ((4, 0, diff.UNTESTED), (3, 0, diff.UNTESTED), (2, 0, diff.DONE), (4, 1, diff.DONE)):
        r = diff.Result("m.py", "f", diff.DONE, "h", mutants_total=total, mutants_killed=killed)
        diff.drop_blind_passes([t], {"f": r})
        assert r.status == status, (total, killed)
        assert (diff.BLIND_REASON in r.reason) == (status == diff.UNTESTED)


def test_part_a_regex_matches_is_rewritten():
    from runner import examples, inputs
    old = 'import re\ndef f(t):\n    t = re.sub(r"\\s*([ap]m)$", r" \\1", t)\n    return t\n'
    edit = examples.edit_info(old, "import re\ndef f(t):\n    return t\n")
    assert "am" in edit["matched"] and " am" in edit["matched"]
    assert "12am" in inputs.swapped("12 am", edit["patterns"], "am")


def test_own_condition_gives_its_constants():
    from runner import examples
    old = "def f(day=None):\n    if 59 < day < 366:\n        return 1\n    return 0\n"
    assert examples.edit_info(old, old.replace("59 < day < 366", "day > 59"))["guards"] == [{"name": "day", "consts": [59, 366]}]


def test_run_again_when_pytest_itself_fails(tmp_path, make_cfg, monkeypatch):
    """xdist stays loaded at first (a conftest may implement its hooks); a crash of pytest gets one plainer run."""
    import subprocess
    root = write_tree(tmp_path / "proj", {"tests/test_a.py": ""})
    seen = []
    monkeypatch.setattr(live.os_sandbox, "run", lambda cmd, *a, **k: seen.append(cmd) or subprocess.CompletedProcess(cmd, 3, "", ""))
    live._run(make_cfg(root), str(root), ["tests/test_a.py"], [], "observe", 20, [str(root)], (True, True, False))
    first, second = (" ".join(c) for c in seen)
    assert "-n 0" in first and "no:xdist" not in first
    assert "no:xdist" in second and "addopts=" in second and "-n 0" not in second


@pytest.mark.parametrize("slow, varied", [((), [0, 1]), ((0,), [1, 2])])
def test_spare_calls_replace_slow_ones(monkeypatch, slow, varied):
    # The plugin imports its neighbours as top-level modules; they must not stay importable for other tests.
    for name in ("lg_live", "lg_worker", "lg_codec", "lg_stubs", "lgrand"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.syspath_prepend(str(live.RUNNER))
    import lg_live
    for name in ("lg_live", "lg_worker", "lg_codec", "lg_stubs", "lgrand"):
        sys.modules.pop(name, None)
    bases = [["t", str(i), 0] for i in range(4)]
    now = [0.0]
    monkeypatch.setitem(lg_live.RECORDS, "f", {"varied": [], "bases": bases, "want": 2, "spares": 2, "owed": 0, "spent": 0.0})
    monkeypatch.setitem(lg_live.STATE, "deadline", 1e9)
    for name, fake in {"_clock": lambda: now[0], "_function": lambda *a: print, "variants": lambda *a: [], "_bodies": lambda *a: [],
                       "_dump": lambda: None, "_shown": lambda a: "", "threading": type("T", (), {"active_count": staticmethod(lambda: 1)})}.items():
        monkeypatch.setattr(lg_live, name, fake)
    for i, base in enumerate(bases):
        def fork(*a, i=i):
            now[0] += 1.0 if i in slow else 0.01
            return {"outcome": "return"}
        monkeypatch.setattr(lg_live, "_forked", fork)
        frame = type("F", (), {"f_code": None, "f_locals": {}})
        lg_live._vary(frame, {"key": "f", "vary_s": 5.0}, {}, base)
    assert [int(v["base"][1]) for v in lg_live.RECORDS["f"]["varied"]] == varied


def test_slow_regex_of_an_edit_does_not_hang_the_tests(tmp_path, make_cfg):
    """The edit that fixes a regex that backtracks for ever is also the one whose regex gets tried on live values."""
    src = '''import re


class Box:
    pass


def clean(text, box):
    if not isinstance(box, Box):
        raise TypeError("a box is wanted")
    if len(text) > 30:
        return text
    return re.sub(r"(a+)+$", "", text)
'''
    tests = f'''from pkg.forms import Box, clean


def test_clean():
    assert clean("{'a' * 40}b", Box())
    assert clean("xaa", Box()) == "x"
'''
    import time
    began = time.monotonic()
    r = check(tmp_path, make_cfg, src, src.replace('return re.sub(r"(a+)+$", "", text)', "return text"), tests)["clean"]
    assert r.status == diff.DIFFERENT, r.reason
    assert time.monotonic() - began < 60
