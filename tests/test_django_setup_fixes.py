"""Fixes F1 and F2 from the DRF real-project check (plan docs/research/2026-12-03-f1-f2-django-setup-plan.md).

F1: a log file opened at Django setup (a `LOGGING` FileHandler inside the tree) is redirected like a cache, not
refused; when route introspection still fails, the index says why. F2: code that puts the throwaway working folder on
sys.path at import (Celery's DjangoFixup does `sys.path.insert(0, os.getcwd())`) no longer makes project modules load
from that folder. Celery is not a dev dependency; a package __init__ doing the same stands in for it."""
from __future__ import annotations

import os
import shutil

import pytest

from indexer import db, routes as index_routes
from runner import diff, lg_worker

from conftest import call, write_tree
from test_django_routes import PROJECT, SETTINGS, VIEWS, build, check, edit, meta, rows

LOGGING_IN_TREE = '''
import os
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGGING = {
    "version": 1,
    "handlers": {"file": {"class": "logging.FileHandler", "filename": os.path.join(BASE_DIR, "{path}")}},
    "loggers": {"django": {"handlers": ["file"], "level": "INFO"}},
}
'''


def _logging_project(path: str, keep: str) -> dict:
    files = dict(PROJECT)
    files["config/settings.py"] = SETTINGS + LOGGING_IN_TREE.replace("{path}", path)
    files[keep] = ""  # the log folder exists in the tree, as in a real project
    return files


# ---------------------------------------------------------------------------------------------------------------- F1

@pytest.mark.parametrize("real, expected", [
    ("/p/proj/private/log/django_debug.log", True),
    ("/p/proj/app.log", True),
    ("/p/proj/app.log.3", True),
    ("/p/proj/logs/out.txt", True),
    ("/p/proj/LOG/x.json", True),
    ("/p/proj/catalog.py", False),
    ("/p/proj/blog/post.txt", False),
    ("/p/proj/output.txt", False),
    ("/p/proj/log", False),  # a file named log, not a folder
    ("/p/proj/x.logx", False),
])
def test_f1_log_like_paths(monkeypatch, real, expected):
    monkeypatch.setitem(lg_worker.SCRATCH, "protect", ["/p/proj/"])
    assert lg_worker._cache_like(real) is expected


def test_f1_project_logging_file_handler_is_redirected(tmp_path, make_cfg):
    files = _logging_project("log/debug.log", "log/.keep")
    new = edit(VIEWS, 'return HttpResponse(f"hello {name}")', 'return HttpResponse(f"hi {name}")')
    cfg, root, base = build(tmp_path, make_cfg, files=files, new_files={"shop/views.py": new})
    assert any(r.path == "/hello/" for r in rows(cfg)), "routes were not introspected"
    assert meta(cfg, "routes_introspect_error") == ""
    _, res = check(cfg, root, base, "shop/views.py")
    assert res["GET /hello/"].status == diff.DIFFERENT, res["GET /hello/"].reason
    assert not (root / "log" / "debug.log").exists() and not (base / "log" / "debug.log").exists()


def test_f1_rotating_name_in_a_logs_folder(tmp_path, make_cfg):
    files = _logging_project("logs/app.log.1", "logs/.keep")
    cfg, _, _ = build(tmp_path, make_cfg, files=files)
    assert any(r.path == "/hello/" for r in rows(cfg))
    assert not (tmp_path / "proj" / "logs" / "app.log.1").exists()


def test_f1b_failed_introspection_is_named(tmp_path, make_cfg):
    files = _logging_project("out/debug.txt", "out/.keep")  # not log-like: still refused at setup
    cfg, _, _ = build(tmp_path, make_cfg, files=files)
    error = meta(cfg, "routes_introspect_error")
    assert "GuardBlocked" in error and "file write" in error, error
    conn = db.connect(cfg.root)
    try:
        out = index_routes.rebuild(conn, cfg)
    finally:
        conn.close()
    assert out["source"] == "decorators"
    assert any(n.startswith("route introspection failed (") and n.endswith("routes come from decorators only")
               for n in out["notes"]), out
    assert not (tmp_path / "proj" / "out" / "debug.txt").exists()


def test_f1b_good_introspection_clears_the_error(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    assert meta(cfg, "routes_introspect_error") == ""
    assert "introspection" not in (meta(cfg, "route_notes") or "")


# ---------------------------------------------------------------------------------------------------------------- F2

CWD_ON_PATH = {
    "getcwd": "import os, sys\nsys.path.insert(0, os.getcwd())\n",
    "empty": "import sys\nsys.path.insert(0, '')\n",
    "dot": "import sys\nsys.path.insert(0, '.')\n",
}


def _worker_tree(tmp_path, how: str):
    """A tree whose package __init__ puts the cwd on sys.path, and a copy of it as the working folder. The copy's
    module answers differently, so a value says which file ran."""
    tree = write_tree(tmp_path / "tree", {"boot/__init__.py": CWD_ON_PATH[how], "where.py": "def which():\n    return 'tree'\n",
                                          "meta.py": "import importlib.metadata as m\n\ndef ver():\n    return bool(m.version('pytest'))\n"})
    folder = tmp_path / "lg-cwd-copy"
    shutil.copytree(tree, folder)
    (folder / "where.py").write_text("def which():\n    return 'copy'\n")
    return tree, folder


@pytest.mark.parametrize("how", sorted(CWD_ON_PATH))
def test_f2_imports_come_from_the_tree(tmp_path, run_worker, how):
    tree, folder = _worker_tree(tmp_path, how)
    out = run_worker(tree, [{"module": "boot", "qualname": "__name__", "inputs": []},
                            {"module": "where", "qualname": "which", "inputs": [call()]}],
                     cwd=str(folder), cwd_root=str(folder))
    r = out["where:which"]
    assert r["status"] == "ran", r
    assert r["results"][0]["value"]["v"] == "tree"


def test_f2_metadata_still_works(tmp_path, run_worker):
    tree, folder = _worker_tree(tmp_path, "getcwd")
    out = run_worker(tree, [{"module": "boot", "qualname": "__name__", "inputs": []},
                            {"module": "meta", "qualname": "ver", "inputs": [call()]}], cwd=str(folder))
    r = out["meta:ver"]
    assert r["status"] == "ran" and r["results"][0]["value"]["v"] is True, r


def test_f2_sub_folder_maps_to_the_tree_root(tmp_path, run_worker):
    tree, folder = _worker_tree(tmp_path, "getcwd")
    (folder / "sub").mkdir()
    out = run_worker(tree, [{"module": "boot", "qualname": "__name__", "inputs": []},
                            {"module": "where", "qualname": "which", "inputs": [call()]}],
                     cwd=str(folder / "sub"), cwd_root=str(folder))
    assert out["where:which"]["results"][0]["value"]["v"] == "tree", out["where:which"]


def test_f2_tree_as_cwd_maps_nothing(tmp_path, run_worker):
    tree, _ = _worker_tree(tmp_path, "getcwd")
    out = run_worker(tree, [{"module": "boot", "qualname": "__name__", "inputs": []},
                            {"module": "where", "qualname": "which", "inputs": [call()]}], cwd=str(tree))
    assert out["where:which"]["results"][0]["value"]["v"] == "tree"


def test_f2_file_only_in_the_folder_names_the_cause(tmp_path, run_worker):
    tree, folder = _worker_tree(tmp_path, "getcwd")
    (folder / "extra.py").write_text("def f():\n    return 1\n")
    out = run_worker(tree, [{"module": "boot", "qualname": "__name__", "inputs": []},
                            {"module": "extra", "qualname": "f", "inputs": [call()]}], cwd=str(folder))
    r = out["extra:f"]
    assert r["status"] == "wrong_tree" and "throwaway working folder" in r["reason"], r


DJANGO_CWD_INIT = "import os, sys\nsys.path.insert(0, os.getcwd())\n"


@pytest.mark.parametrize("warm", [False, True])
def test_f2_django_function_and_route_after_cwd_insert(tmp_path, make_cfg, warm):
    if warm and not hasattr(os, "fork"):
        pytest.skip("warm workers need fork()")
    files = dict(PROJECT)
    files["config/__init__.py"] = DJANGO_CWD_INIT  # imported first by django.setup(), as tacticalrmm's celery app is
    new = edit(VIEWS, 'return f"item-{pk}"', 'raise ValueError("lg-probe")')
    cfg, root, base = build(tmp_path, make_cfg, files=files, new_files={"shop/views.py": new},
                            behavioral_diff={"mutants": 0, "warm": warm})
    try:
        _, res = check(cfg, root, base, "shop/views.py")
    finally:
        if warm:
            from guardlib import config as cfgmod
            from runner import warm as warm_mod
            warm_mod.stop_all(cfg, cfgmod.target_python(cfg), [(str(base), "baseline"), (str(root), "work")])
    label = res["label"]
    assert "resolved to" not in (label.reason or ""), label.reason
    assert label.status == diff.DIFFERENT, label.reason
