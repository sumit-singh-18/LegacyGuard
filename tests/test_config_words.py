"""`os_sandbox: off` as the README shows it: YAML reads the bare word as False, and it must still mean off."""
import pytest

from guardlib import ci, config as cfgmod
from runner import os_sandbox


def _load(tmp_path, text):
    (tmp_path / ".legacyguard").mkdir(exist_ok=True)
    (tmp_path / ".legacyguard" / "config.yaml").write_text(text)
    return cfgmod.load_config(str(tmp_path))


@pytest.mark.parametrize("word,want", [("off", "off"), ("'off'", "off"), ("no", "off"), ("on", "auto"), ("auto", "auto")])
def test_bare_yaml_words_keep_their_meaning(tmp_path, word, want):
    cfg = _load(tmp_path, f"behavioral_diff:\n  os_sandbox: {word}\n  cwd_mode: {word}\nharness:\n  request: {word}\n")
    assert cfg.behavioral_diff["os_sandbox"] == cfg.behavioral_diff["cwd_mode"] == want
    assert cfg.raw["harness"]["request"] == {"off": "off", "on": "wake"}.get("off" if want == "off" else word, word)


def test_off_really_leaves_the_sandbox_out(tmp_path):
    cfg = _load(tmp_path, "behavioral_diff:\n  os_sandbox: off\n")
    assert os_sandbox.wrap(["x"], "python", [], [], mode=str(cfg.behavioral_diff["os_sandbox"])) == ["x"]
    assert not os_sandbox.active("python", str(cfg.behavioral_diff["os_sandbox"]))


def test_overrides_are_spelled_too_and_real_booleans_stay(tmp_path):
    cfg = _load(tmp_path, "behavioral_diff:\n  deterministic: off\n")
    ci.apply_overrides(cfg, {"behavioral_diff": {"cwd_mode": False}})
    assert cfg.behavioral_diff["cwd_mode"] == "off" and cfg.behavioral_diff["deterministic"] is False
    assert cfg.behavioral_diff["os_sandbox"] == "auto"
