"""Claude-author folders for M4-style runs (no model calls here).

  neutral <dump dir> <authors dir> <prompt doc> [--map FILE]
      Copy every redacted request written by `validate.py --author dump:<dump dir>` into <authors dir>/req-NN/request.txt
      (no case or project name in any path an author sees; identical request texts share one folder, so one author per
      distinct request) and write the frozen prompt (the text after the first "\\n---\\n" of <prompt doc>, with
      REQUEST_PATH and HARNESS_PATH filled in) as req-NN/prompt.txt.
  mapback <authors dir> [--map FILE]
      Copy each req-NN/harness.py back next to every request that used it (<key>.py), for `--author dir:<dump dir>`.

The map (request path -> folder id) holds the original paths, which name the projects, so it is kept outside the authors'
folder: by default <authors dir>.map.json beside it. Run each author on its own folder only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path


def default_map(authors: Path) -> Path:
    return authors.parent / f"{authors.name}.map.json"


def neutral(dump: Path, authors: Path, prompt_doc: Path, map_file: Path) -> dict:
    if map_file.resolve().is_relative_to(authors.resolve()):
        raise SystemExit("the map must be outside the authors' folder (it names the projects)")
    frozen = prompt_doc.read_text().split("\n---\n", 1)[1].strip() + "\n"
    authors.mkdir(parents=True, exist_ok=True)
    m = json.loads(map_file.read_text()) if map_file.exists() else {"by_hash": {}, "uses": []}
    for txt in sorted(dump.rglob("*.txt")):
        text = txt.read_text()
        h = hashlib.sha256(text.encode()).hexdigest()[:16]
        rid = m["by_hash"].get(h)
        if rid is None:
            rid = f"req-{len(m['by_hash']) + 1:02d}"
            m["by_hash"][h] = rid
            d = authors / rid
            d.mkdir(exist_ok=True)
            (d / "request.txt").write_text(text)
            (d / "prompt.txt").write_text(frozen.replace("REQUEST_PATH", str(d / "request.txt"))
                                          .replace("HARNESS_PATH", str(d / "harness.py")))
        use = {"request": str(txt), "harness_out": str(txt.with_suffix(".py")), "id": rid}
        if use not in m["uses"]:
            m["uses"].append(use)
    map_file.write_text(json.dumps(m, indent=1))
    return m


def mapback(authors: Path, map_file: Path) -> list[str]:
    m = json.loads(map_file.read_text())
    missing = []
    for u in m["uses"]:
        h = authors / u["id"] / "harness.py"
        if h.is_file():
            shutil.copyfile(h, u["harness_out"])
        else:
            missing.append(u["id"])
    return sorted(set(missing))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("neutral")
    n.add_argument("dump", type=Path)
    n.add_argument("authors", type=Path)
    n.add_argument("prompt_doc", type=Path)
    n.add_argument("--map", type=Path)
    b = sub.add_parser("mapback")
    b.add_argument("authors", type=Path)
    b.add_argument("--map", type=Path)
    a = p.parse_args(argv)
    map_file = a.map or default_map(a.authors)
    if a.cmd == "neutral":
        m = neutral(a.dump, a.authors, a.prompt_doc, map_file)
        print(len(m["by_hash"]), "distinct requests,", len(m["uses"]), "uses; map:", map_file)
    else:
        missing = mapback(a.authors, map_file)
        print("missing:", missing)
    return 0


if __name__ == "__main__":
    sys.exit(main())
