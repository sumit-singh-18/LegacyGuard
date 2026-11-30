"""/legacyguard:pin output, pinned as golden text before its literal writer moved to guardlib/pytestgen.py (Sprint 7.7 test 1).

The golden was first taken from scripts/lg_more.py as it was; after the move it changed only where D9 (b) says: the
shared header (sys.path entries added only if absent, the root appended, the exact-file check) and the call through
`subject`."""
import copy
import datetime
import decimal
import sys
from pathlib import Path

import pytest

from guardlib import config as cfgmod
from runner import lg_codec

from guardlib import pytestgen


def _arg(name, value, kind="pos"):
    return {"name": name, "kind": kind, "value": lg_codec.encode_input(value)}


def _finding(id_, item, args, before_raw, call, before, after, file="pkg/calc.py"):
    return {"id": id_, "file": file, "item": item, "kind": "behavior_difference",
            "counterexamples": [{"call": call, "before": before, "after": after, "args": args, "before_raw": before_raw}]}


CASES = {
    "plain": _finding("LG-1", "add", [_arg("a", 1), _arg("b", 2)], {"k": "return", "v": lg_codec.canon(3)}, "add(1, 2)", "3", "4"),
    "kw": _finding("LG-2", "scale", [_arg("x", 2.5), _arg("factor", 3, "kw")], {"k": "return", "v": lg_codec.canon([7.5, "x"])},
                   "scale(2.5, factor=3)", "[7.5, 'x']", "[7.5]"),
    "raise": _finding("LG-3", "parse", [_arg("text", "a/b")], {"k": "raise", "type": "ValueError", "message": "bad ratio: 'a/b'"},
                      "parse('a/b')", "ValueError: bad ratio: 'a/b'", "0.5"),
    "decimal": _finding("LG-4", "price", [_arg("amount", decimal.Decimal("10.50"))], {"k": "return", "v": lg_codec.canon(decimal.Decimal("9.45"))},
                        "price(Decimal('10.50'))", "Decimal('9.45')", "Decimal('9.4')"),
    "date": _finding("LG-5", "next_day", [_arg("d", datetime.date(2024, 2, 28))], {"k": "return", "v": lg_codec.canon(datetime.date(2024, 2, 29))},
                     "next_day(date(2024, 2, 28))", "date(2024, 2, 29)", "date(2024, 3, 1)"),
}

GOLDEN = {
    'plain': '"""Pinned by /legacyguard:pin LG-1: add(1, 2) returned 3 at the session baseline, and an edit changed it to 4."""\nimport sys\nfrom datetime import date, datetime\nfrom decimal import Decimal\nfrom pathlib import Path\n\nimport pytest\n\n_ROOT = Path(__file__).resolve().parents[2]\n_HOME = _ROOT\n_SOURCES = []\n_FIRST = [p for p in _SOURCES + [_HOME] if p != _ROOT]  # never _ROOT: the root is only ever appended\nfor _p in reversed(_FIRST):\n    if str(_p) not in sys.path:\n        sys.path.insert(0, str(_p))\nif str(_ROOT) not in sys.path:\n    sys.path.append(str(_ROOT))  # last: a root-level http.py must not shadow the standard library\nimport pkg.calc as subject  # noqa: E402\n\n_FILE = Path(subject.__file__).resolve()\n_WANT = (_ROOT / \'pkg/calc.py\').resolve()\nif _FILE != _WANT:\n    raise ImportError(f"pkg.calc was imported from {_FILE}, not from {_WANT}: an installed copy?")\n\n\ndef test_pinned_LG_1():\n    assert subject.add(1, 2) == 3\n',
    'kw': '"""Pinned by /legacyguard:pin LG-2: scale(2.5, factor=3) returned [7.5, \'x\'] at the session baseline, and an edit changed it to [7.5]."""\nimport sys\nfrom datetime import date, datetime\nfrom decimal import Decimal\nfrom pathlib import Path\n\nimport pytest\n\n_ROOT = Path(__file__).resolve().parents[2]\n_HOME = _ROOT\n_SOURCES = []\n_FIRST = [p for p in _SOURCES + [_HOME] if p != _ROOT]  # never _ROOT: the root is only ever appended\nfor _p in reversed(_FIRST):\n    if str(_p) not in sys.path:\n        sys.path.insert(0, str(_p))\nif str(_ROOT) not in sys.path:\n    sys.path.append(str(_ROOT))  # last: a root-level http.py must not shadow the standard library\nimport pkg.calc as subject  # noqa: E402\n\n_FILE = Path(subject.__file__).resolve()\n_WANT = (_ROOT / \'pkg/calc.py\').resolve()\nif _FILE != _WANT:\n    raise ImportError(f"pkg.calc was imported from {_FILE}, not from {_WANT}: an installed copy?")\n\n\ndef test_pinned_LG_2():\n    assert subject.scale(2.5, factor=3) == [7.5, \'x\']\n',
    'raise': '"""Pinned by /legacyguard:pin LG-3: parse(\'a/b\') returned ValueError: bad ratio: \'a/b\' at the session baseline, and an edit changed it to 0.5."""\nimport sys\nfrom datetime import date, datetime\nfrom decimal import Decimal\nfrom pathlib import Path\n\nimport pytest\n\n_ROOT = Path(__file__).resolve().parents[2]\n_HOME = _ROOT\n_SOURCES = []\n_FIRST = [p for p in _SOURCES + [_HOME] if p != _ROOT]  # never _ROOT: the root is only ever appended\nfor _p in reversed(_FIRST):\n    if str(_p) not in sys.path:\n        sys.path.insert(0, str(_p))\nif str(_ROOT) not in sys.path:\n    sys.path.append(str(_ROOT))  # last: a root-level http.py must not shadow the standard library\nimport pkg.calc as subject  # noqa: E402\n\n_FILE = Path(subject.__file__).resolve()\n_WANT = (_ROOT / \'pkg/calc.py\').resolve()\nif _FILE != _WANT:\n    raise ImportError(f"pkg.calc was imported from {_FILE}, not from {_WANT}: an installed copy?")\n\n\ndef test_pinned_LG_3():\n    with pytest.raises(Exception) as caught:\n        subject.parse(\'a/b\')\n    assert type(caught.value).__name__ == \'ValueError\'\n    assert str(caught.value) == "bad ratio: \'a/b\'"\n',
    'decimal': '"""Pinned by /legacyguard:pin LG-4: price(Decimal(\'10.50\')) returned Decimal(\'9.45\') at the session baseline, and an edit changed it to Decimal(\'9.4\')."""\nimport sys\nfrom datetime import date, datetime\nfrom decimal import Decimal\nfrom pathlib import Path\n\nimport pytest\n\n_ROOT = Path(__file__).resolve().parents[2]\n_HOME = _ROOT\n_SOURCES = []\n_FIRST = [p for p in _SOURCES + [_HOME] if p != _ROOT]  # never _ROOT: the root is only ever appended\nfor _p in reversed(_FIRST):\n    if str(_p) not in sys.path:\n        sys.path.insert(0, str(_p))\nif str(_ROOT) not in sys.path:\n    sys.path.append(str(_ROOT))  # last: a root-level http.py must not shadow the standard library\nimport pkg.calc as subject  # noqa: E402\n\n_FILE = Path(subject.__file__).resolve()\n_WANT = (_ROOT / \'pkg/calc.py\').resolve()\nif _FILE != _WANT:\n    raise ImportError(f"pkg.calc was imported from {_FILE}, not from {_WANT}: an installed copy?")\n\n\ndef test_pinned_LG_4():\n    assert subject.price(Decimal("10.50")) == Decimal("9.45")\n',
    'date': '"""Pinned by /legacyguard:pin LG-5: next_day(date(2024, 2, 28)) returned date(2024, 2, 29) at the session baseline, and an edit changed it to date(2024, 3, 1)."""\nimport sys\nfrom datetime import date, datetime\nfrom decimal import Decimal\nfrom pathlib import Path\n\nimport pytest\n\n_ROOT = Path(__file__).resolve().parents[2]\n_HOME = _ROOT\n_SOURCES = []\n_FIRST = [p for p in _SOURCES + [_HOME] if p != _ROOT]  # never _ROOT: the root is only ever appended\nfor _p in reversed(_FIRST):\n    if str(_p) not in sys.path:\n        sys.path.insert(0, str(_p))\nif str(_ROOT) not in sys.path:\n    sys.path.append(str(_ROOT))  # last: a root-level http.py must not shadow the standard library\nimport pkg.calc as subject  # noqa: E402\n\n_FILE = Path(subject.__file__).resolve()\n_WANT = (_ROOT / \'pkg/calc.py\').resolve()\nif _FILE != _WANT:\n    raise ImportError(f"pkg.calc was imported from {_FILE}, not from {_WANT}: an installed copy?")\n\n\ndef test_pinned_LG_5():\n    assert subject.next_day(date.fromisoformat("2024-02-28")) == date.fromisoformat("2024-02-29")\n',
}


def _cfg(tmp_path):
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "calc.py").write_text("")
    return cfgmod.Config(root=str(root), raw=copy.deepcopy(cfgmod.DEFAULTS))


@pytest.mark.parametrize("name", sorted(CASES))
def test_1_pin_output_is_golden(tmp_path, name):
    assert pytestgen.build_pinned_test(CASES[name], _cfg(tmp_path)) == GOLDEN[name]


def test_1_pin_refuses_methods(tmp_path):
    finding = _finding("LG-6", "Calc.add", [_arg("a", 1)], {"k": "return", "v": lg_codec.canon(2)}, "Calc.add(1)", "2", "3")
    with pytest.raises(ValueError, match=r"/legacyguard:characterize pkg/calc\.py::Calc\.add"):
        pytestgen.build_pinned_test(finding, _cfg(tmp_path))


NAN = _finding("LG-7", "ratio", [_arg("x", 0.0)], {"k": "return", "v": lg_codec.canon(float("nan"))}, "ratio(0.0)", "nan", "0.0")


def test_1_pin_nan_uses_isnan(tmp_path):
    text = pytestgen.build_pinned_test(NAN, _cfg(tmp_path))
    assert text.splitlines()[1] == "import math"
    assert "    assert math.isnan(subject.ratio(0.0))\n" in text


def test_1_pinned_files_run_under_pytest(tmp_path):
    import os
    import subprocess

    from conftest import TARGET_PY
    cfg = _cfg(tmp_path)
    root = Path(cfg.root)
    (root / "pkg" / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef ratio(x):\n    return x * float('nan')\n\n\n"
                                          "def parse(text):\n    raise ValueError(f'bad ratio: {text!r}')\n")
    out = root / "tests" / "legacyguard"
    out.mkdir(parents=True)
    for name, finding in (("plain", CASES["plain"]), ("raise", CASES["raise"]), ("nan", NAN)):
        (out / f"test_pinned_{name}.py").write_text(pytestgen.build_pinned_test(finding, cfg))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run([TARGET_PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--rootdir={root}", str(out)],
                          cwd=elsewhere, capture_output=True, text=True, env=env, timeout=120)
    if "No module named pytest" in done.stderr:
        pytest.skip("pytest is not installed in the target interpreter")
    assert done.returncode == 0 and "3 passed" in done.stdout, done.stdout + done.stderr
