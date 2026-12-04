"""M0: the results.json format of tools/validate.py (schema version, guard commit, assurance record)."""
import importlib.util
import json
import re
from pathlib import Path

from runner import diff

TOOL = Path(__file__).resolve().parent.parent / "tools" / "validate.py"
_spec = importlib.util.spec_from_file_location("lg_validate_schema", TOOL)
validate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(validate)


def test_function_record_carries_the_assurance_record():
    # M0 left the record empty; M3 fills it from the result (signals, strength, verdict).
    r = diff.Result("m.py", "f", diff.DONE, "h1", inputs_compared=3)
    rec = validate._function(r)
    assert rec["assurance"] == {"verdict": "", "strength": None}
    # each record gets its own dict, so filling one later never changes another
    assert validate._function(r)["assurance"] is not rec["assurance"]
    r.assurance, r.strength, r.verdict = {"n": 60, "u_hat": 0.0}, "moderate", "verified(moderate)"
    assert validate._function(r)["assurance"] == {"n": 60, "u_hat": 0.0, "verdict": "verified(moderate)",
                                                  "strength": "moderate"}


def test_results_json_carries_schema_version_and_guard_commit(tmp_path):
    manifest = tmp_path / "m.yaml"
    manifest.write_text("set: tuning\ncases:\n  - name: only-case\n    kind: change\n    repo: x\n")
    out = tmp_path / "out"
    validate.run(manifest, tmp_path / "work", out, only=["no-such-case"], echo=lambda *_: None)
    data = json.loads((out / "results.json").read_text())
    assert data["schema_version"] == validate.SCHEMA_VERSION == 2
    commit = data["guard_commit"]
    assert commit is None or re.fullmatch(r"[0-9a-f]{40}(-dirty)?", commit)
    assert data["cases"] == []
