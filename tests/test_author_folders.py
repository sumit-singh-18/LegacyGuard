"""tools/author_folders.py: neutral folders keep the map outside the authors' folder and share identical requests."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import author_folders  # noqa: E402


def _dump(tmp_path):
    dump = tmp_path / "dump"
    for case, text in (("caseA__with", "request one"), ("caseA__without", "request one"), ("caseB__change", "request two")):
        (dump / case).mkdir(parents=True)
        (dump / case / "pkg__mod.py__f.txt").write_text(text)
    doc = tmp_path / "prompt.md"
    doc.write_text("# Prompt\n\n---\nRead REQUEST_PATH and write HARNESS_PATH.\n")
    return dump, doc


def test_neutral_and_mapback(tmp_path):
    dump, doc = _dump(tmp_path)
    authors = tmp_path / "authors"
    author_folders.main(["neutral", str(dump), str(authors), str(doc)])
    map_file = tmp_path / "authors.map.json"
    m = json.loads(map_file.read_text())
    assert sorted(m["by_hash"].values()) == ["req-01", "req-02"]
    assert len(m["uses"]) == 3
    assert not list(authors.rglob("*.json"))
    for d in authors.iterdir():
        assert "case" not in str(d) and "pkg" not in (d / "prompt.txt").read_text().replace(str(authors), "")
        assert str(d / "harness.py") in (d / "prompt.txt").read_text()
    (authors / "req-01" / "harness.py").write_text("TARGET = 'x'\n")
    assert author_folders.mapback(authors, map_file) == ["req-02"]
    assert (dump / "caseA__with" / "pkg__mod.py__f.py").read_text() == "TARGET = 'x'\n"
    assert (dump / "caseA__without" / "pkg__mod.py__f.py").is_file()


def test_map_inside_authors_folder_is_refused(tmp_path):
    dump, doc = _dump(tmp_path)
    authors = tmp_path / "authors"
    with pytest.raises(SystemExit):
        author_folders.main(["neutral", str(dump), str(authors), str(doc), "--map", str(authors / "map.json")])
