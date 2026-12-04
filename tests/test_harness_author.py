"""M4 (plan docs/research/2026-12-04-m4-plan.md §3): the scripted, no-model harness author and the redaction used for
the Claude author."""
from __future__ import annotations

import sys
from pathlib import Path

from guardlib import harness

from test_harness import PICK_NEW, PICK_OLD, check, project

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import harness_author  # noqa: E402

TYPED_OLD = '''
import decimal
from typing import Optional


def shape(a: int, b: float, c: str, d: list[int], e: dict[str, int], f: Optional[str], g: tuple[int, str],
          h: "int | None", i: decimal.Decimal, j=3, k=None, *rest, **more) -> str:
    out = [type(x).__name__ for x in (a, b, c, d, e, f, g, h, i, j, k)]
    if d and all(isinstance(x, int) for x in d):
        out.append("ints")
    return ",".join(out)
'''
TYPED_NEW = TYPED_OLD.replace('out.append("ints")', 'out.append("int list")')


def test_scripted_harness_is_valid_and_draws_by_annotation(tmp_path):
    cfg = project(tmp_path, TYPED_OLD, TYPED_NEW)
    t = harness.find_target(cfg, "pkg/r.py::shape")
    code = harness_author.scripted(t)
    compile(code, "h.py", "exec")
    assert "rest" not in code and "more" not in code  # *args and **kwargs are left empty
    report = harness.submit(cfg, "pkg/r.py::shape", code)
    assert report.startswith("Valid"), report
    _, r = check(cfg, "shape")
    shown = [d["call"] for d in r.differences]
    assert r.status == "different" and shown, r.reason
    assert all("[harness" in c or "harness" not in c for c in shown)


def test_scripted_expressions_for_annotations():
    e = harness_author.expr
    assert e("int") == "rng.int(-1000, 1000)" and e(None) == "_any(rng)" and e("SomeClass") == "_any(rng)"
    assert e("Optional[int]").startswith("rng.maybe(") and e("int | None").startswith("rng.maybe(")
    assert e("list[str]").startswith("rng.list(") and e("Dict[str, int]").startswith("_dict(")
    assert e("tuple[int, ...]").startswith("tuple(rng.list(") and e("set[int]").startswith("_set(")
    ns = {}
    exec(harness_author.HELPERS, ns)
    from runner import lgrand
    for ann in ("int", "Optional[list[int]]", "dict[str, list[int]]", "tuple[int, str]", "int | str", "frozenset[int]",
                "bytes", "decimal.Decimal"):
        for seed in range(20):
            eval(e(ann), {**ns, "rng": lgrand.Rng(seed), "decimal": __import__("decimal")})


def test_scripted_author_is_the_floor_on_a_hard_guard(tmp_path):
    # The no-model author draws ints in [-1000, 1000]: it cannot reach `n > 1000000 and n % 9973 == 4321`, and says so.
    cfg = project(tmp_path, PICK_OLD, PICK_NEW)
    report = harness.submit(cfg, "pkg/r.py::pick", harness_author.scripted(harness.find_target(cfg, "pkg/r.py::pick")))
    assert report.startswith("Valid") and "not reached: line 3" in report, report


def test_redaction_round_trip_hides_the_project_names():
    text = ('Harness request for acme/core/w.py::run\nfrom acme.core.w import run\nTARGET = "acme/core/w.py::run"\n'
            "acme_tools stays; xacme stays")
    names = ["acme"]
    hidden = harness_author.redact(text, names)
    assert "acme/" not in hidden and "acme." not in hidden and "proj/core/w.py" in hidden
    assert "acme_tools stays; xacme stays" in hidden
    assert harness_author.unredact(hidden, names) == text


def test_names_to_hide_skips_generic_folders():
    class T:
        file = "src/acme/w.py"
    assert harness_author.names_to_hide(T, "acme.w") == ["acme"]
