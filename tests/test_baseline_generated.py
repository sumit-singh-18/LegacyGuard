"""Git-ignored files a package needs (a generated _version.py, data files) are in the baseline too (2026-12-16)."""
import subprocess

from guardlib import baseline, ci
from runner import diff
from conftest import write_tree  # isort: skip

SRC = "from pathlib import Path\nfrom ._version import VERSION\n\nRATE = int((Path(__file__).parent / 'data' / 'rate.dat').read_text())\n\n\ndef fee(n: int):\n    return n * RATE, VERSION\n"


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


def _project(tmp_path):
    root = write_tree(tmp_path / "proj", {"src/pkg/__init__.py": "", "src/pkg/m.py": SRC, "notes.txt": "x",
                                          ".gitignore": "_version.py\n*.dat\n*.log\n.env\n*.sqlite3\nbuild/\nscratch/\n.legacyguard/\n"})
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "one")
    write_tree(root, {"src/pkg/_version.py": "VERSION = '1'\n", "src/pkg/data/rate.dat": "3", "src/pkg/run.log": "l",
                      "src/pkg/.env": "SECRET=1", "src/pkg/dev.sqlite3": "d", "src/pkg/build/x.dat": "1", "scratch/big.dat": "9"})
    return root


def test_generated_files_reach_the_baseline(tmp_path, make_cfg):
    root = _project(tmp_path)
    cfg = make_cfg(root, behavioral_diff={"mutants": 0})
    info = baseline.create(cfg)
    base = baseline.baseline_dir(cfg)
    assert (base / "src/pkg/_version.py").read_text() == "VERSION = '1'\n" and (base / "src/pkg/data/rate.dat").read_text() == "3"
    for rel in ("src/pkg/run.log", "src/pkg/.env", "src/pkg/dev.sqlite3", "src/pkg/build/x.dat", "scratch/big.dat"):
        assert not (base / rel).exists(), rel
    assert info["dirty_files"] == [] and baseline.changed_files(cfg) == []
    new = SRC.replace("n * RATE", "n * RATE + 1")
    (root / "src/pkg/m.py").write_text(new)
    assert baseline.changed_files(cfg) == ["src/pkg/m.py"]
    r = diff.run(cfg, str(base), str(root), diff.changed_targets("src/pkg/m.py", SRC, new), harvest={})[0]
    assert r.status == diff.DIFFERENT and "'1'" in r.differences[0]["before"], (r.reason, r.differences)


def test_ci_baseline_has_them_and_the_limits_hold(tmp_path, make_cfg, monkeypatch):
    root = _project(tmp_path)
    cfg = make_cfg(root)
    base = ci._baseline_at(cfg, "HEAD")
    assert (base / "src/pkg/_version.py").exists()
    monkeypatch.setattr(baseline, "GENERATED_MAX_FILES", 1)
    base = ci._baseline_at(cfg, "HEAD")
    assert not (base / "src/pkg/_version.py").exists() and (base / "src/pkg/m.py").exists()
