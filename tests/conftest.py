"""Shared fixtures. The guard's packages live in legacyguard/, which is what the hooks put on sys.path too."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent / "legacyguard"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

from guardlib import config as cfgmod  # noqa: E402
from runner import lg_codec  # noqa: E402

WORKER = PLUGIN / "runner" / "lg_worker.py"
# The interpreter that runs target code. The worker is standard-library only, so it can differ from the one running
# pytest: LG_TEST_TARGET_PY=/path/to/python3.9 checks the worker on an older or newer Python.
TARGET_PY = os.environ.get("LG_TEST_TARGET_PY") or sys.executable


@pytest.fixture(autouse=True)
def _drop_session_cwd_caches(request):
    """Sprint 7.4 Part B: a session's baseline folder (lg-cwd-base-* in the temp folder) outlives the check that built
    it until the next SessionStart. After each test, drop every cache whose manifest lives under the test's tmp_path,
    so test runs leave nothing in the temp folder."""
    tmp = request.getfixturevalue("tmp_path") if "tmp_path" in request.fixturenames else None
    yield
    if tmp is None:
        return
    from runner import scratch
    for manifest in tmp.glob("**/.legacyguard/cwd_cache.json"):
        state = manifest.parent
        scratch.drop_session_cache(type("Cfg", (), {"state_dir": state, "root": str(state.parent)})())


def write_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip("\n"))
    return root


@pytest.fixture
def make_cfg(tmp_path):
    """A Config for a project at root, running target code in this interpreter (the worker is standard-library only)."""
    def make(root: Path, **overrides) -> cfgmod.Config:
        raw = copy.deepcopy(cfgmod.DEFAULTS)
        raw["python"] = TARGET_PY
        raw["behavioral_diff"]["warm"] = False  # tests use the cold worker unless they opt in (tests/test_warm.py)
        for key, value in overrides.items():
            if isinstance(raw.get(key), dict) and isinstance(value, dict):
                raw[key].update(value)
            else:
                raw[key] = value
        (root / ".legacyguard").mkdir(parents=True, exist_ok=True)
        return cfgmod.Config(root=str(root), raw=raw)
    return make


def call(*args, **kwargs) -> dict:
    """One input item in the worker's request format."""
    out = [{"name": f"a{i}", "kind": "pos", "value": lg_codec.encode_input(v)} for i, v in enumerate(args)]
    out += [{"name": k, "kind": "kw", "value": lg_codec.encode_input(v)} for k, v in kwargs.items()]
    return {"args": out, "source": "generated"}


@pytest.fixture
def run_worker(tmp_path):
    """Run lg_worker.py in a subprocess on a project folder and return its parsed result."""
    def run(root: Path, functions: list[dict], timeout: float = 60, **request_extra) -> dict:
        req, res = tmp_path / "req.json", tmp_path / "res.json"
        req.write_text(json.dumps({"root": str(root), "sys_path": [str(root)], "protect": [str(root)],
                                   "functions": functions, **request_extra}))
        done = subprocess.run([TARGET_PY, "-B", str(WORKER), str(req), str(res)], cwd=root,
                              capture_output=True, text=True, timeout=timeout)
        assert res.exists(), f"worker wrote no result: {done.stderr[-2000:]}"
        return json.loads(res.read_text())
    return run



def low_pid_reason() -> str | None:
    """Why a test that relies on pid masking cannot run here, or None. Pids below lg_codec.PID_MASK_MIN are never
    masked (6.8d), so when the OS pid counter is low (pytest's pid, or a fresh child's) the masked forms never appear."""
    child = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    pids = {"pytest": os.getpid(), "a new child": int(child.stdout.strip() or 0)}
    low = [f"{name} has pid {pid}" for name, pid in pids.items() if pid < lg_codec.PID_MASK_MIN]
    return f"pids are below PID_MASK_MIN={lg_codec.PID_MASK_MIN} here ({', '.join(low)}), so they are not masked" if low else None


def skip_if_low_pids() -> None:
    reason = low_pid_reason()
    if reason:
        pytest.skip(reason)
