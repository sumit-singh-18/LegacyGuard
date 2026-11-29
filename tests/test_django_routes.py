"""Sprint 7.5: Django route diffing. Index rows from the URL resolver, requests from Django test-client calls, the
worker's Django test client (database refused, test environment per route run), URLconf edits (targets and static
breaks), handlers absent in the old tree (all frameworks), and the warm baseline server.

Each test builds a small generic Django project in tmp_path. The module is skipped when Django is not importable in
the target interpreter (LG_TEST_TARGET_PY)."""
from __future__ import annotations

import json
import os
import subprocess
import time

import pytest

from guardlib import checks, engine, route_decorators, symbols
from indexer import __main__ as indexer_main
from indexer import db, routes as index_routes
from runner import diff, django_urls, routes_diff

from conftest import TARGET_PY, write_tree

if subprocess.run([TARGET_PY, "-c", "import django"], capture_output=True).returncode != 0:
    pytest.skip("Django is not installed in the target interpreter", allow_module_level=True)

SETTINGS = '''
SECRET_KEY = "fixture-not-secret"
DEBUG = True
ALLOWED_HOSTS = ["example.com"]
ROOT_URLCONF = "config.urls"
INSTALLED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "django.contrib.sessions", "shop"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "db.sqlite3"}}
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
USE_TZ = True
TEMPLATES = []
'''

URLS = '''
from django.urls import include, path, re_path

from shop import views

urlpatterns = [
    path("items/<int:pk>/", views.ItemView.as_view(), name="item"),
    path("hello/", views.hello, name="hello"),
    path("submit/", views.submit, name="submit"),
    path("both/", views.both, name="both"),
    path("count/", views.count, name="count"),
    re_path(r"^legacy/(?P<year>[0-9]{4})/$", views.legacy, name="legacy"),
    path("api/", include("api.urls", namespace="api")),
]
'''

VIEWS = '''
from django.http import HttpResponse, JsonResponse
from django.views import View
from django.views.decorators.http import require_http_methods, require_POST

from .models import Item


def label(pk):
    return f"item-{pk}"


class ItemView(View):
    def get(self, request, pk):
        return JsonResponse({"id": pk, "label": label(pk)})

    def post(self, request, pk):
        return JsonResponse({"created": pk}, status=201)


class ThingView(View):
    def get(self, request, tid):
        return JsonResponse({"tid": str(tid)})


def hello(request):
    name = request.GET.get("name", "world")
    return HttpResponse(f"hello {name}")


@require_POST
def submit(request):
    return JsonResponse({"ok": True})


@require_http_methods(["GET", "PUT"])
def both(request):
    return HttpResponse("both")


def count(request):
    return JsonResponse({"n": Item.objects.count()})


def legacy(request, year):
    return HttpResponse(year)
'''

MODELS = '''
from django.db import models


class Item(models.Model):
    name = models.CharField(max_length=20)
'''

API_URLS = '''
from django.urls import path

from shop import views

app_name = "api"
urlpatterns = [
    path("things/<uuid:tid>/", views.ThingView.as_view(), name="thing"),
]
'''

TESTS = '''
from django.urls import reverse


def test_item(client):
    client.get("/items/3/")
    client.get(reverse("item", args=[7]))


def test_hello(client):
    client.get("/hello/", {"name": "bob"})
'''

PROJECT = {"config/__init__.py": "", "config/settings.py": SETTINGS, "config/urls.py": URLS, "shop/__init__.py": "",
           "shop/models.py": MODELS, "shop/views.py": VIEWS, "api/__init__.py": "", "api/urls.py": API_URLS,
           "tests/__init__.py": "", "tests/test_views.py": TESTS}


def _git(root):
    (root / ".gitignore").write_text(".legacyguard/\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def build(tmp_path, make_cfg, files=None, new_files=None, session=True, **cfg_extra):
    """A Django project with the edit applied. session=True: the index (and baseline_routes) describe the baseline, as
    SessionStart builds them; False: the routes table describes the head tree and baseline_routes the baseline, as
    ci.run builds them."""
    files = dict(PROJECT if files is None else files)
    new_files = dict(new_files or {})
    root = write_tree(tmp_path / "proj", files if session else {**files, **new_files})
    cfg = make_cfg(root, django_settings="config.settings", **{"behavioral_diff": {"mutants": 0}, **cfg_extra})
    base = write_tree(cfg.state_dir / "baseline", files)
    _git(root)
    indexer_main.refresh(cfg)
    conn = db.connect(cfg.root)
    try:
        if session:
            index_routes.snapshot_baseline(conn)
        else:
            index_routes.rebuild_baseline(conn, cfg, str(base))
        conn.commit()
    finally:
        conn.close()
    if session:
        for rel in new_files:
            write_tree(root, {rel: new_files[rel]})
        for rel, text in new_files.items():
            if text is None:
                (root / rel).unlink()
    return cfg, root, base


def rows(cfg, table="routes"):
    conn = db.connect(cfg.root)
    try:
        return routes_diff.rows_from(conn, table)
    finally:
        conn.close()


def meta(cfg, key):
    conn = db.connect(cfg.root)
    try:
        return db.get_meta(conn, key)
    finally:
        conn.close()


def check(cfg, root, base, rel):
    """What a post-edit check runs for one file: engine.targets_for, then the diff."""
    targets = engine.targets_for(cfg, rel, {"findings": []})
    results = diff.run(cfg, str(base), str(root), targets, harvest={}) if targets else []
    return targets, {r.qualname: r for r in results}


def edit(src: str, old: str, new: str) -> str:
    assert old in src, old
    return src.replace(old, new)


# ------------------------------------------------------------------------------------------------------------ index

def test_1_cbv_rows_and_function_views(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    got = {(r.method, r.path): r for r in rows(cfg)}
    get, post = got[("GET", "/items/<int:pk>/")], got[("POST", "/items/<int:pk>/")]
    assert (get.qualname, post.qualname) == ("ItemView.get", "ItemView.post")
    assert get.file == "shop/views.py" and get.method_source == "class" and get.view_class == "ItemView"
    assert not any(m in ("HEAD", "OPTIONS", "TRACE") for m, _ in got)
    # test 3: declared lists and the default GET
    assert got[("POST", "/submit/")].method_source == "declared" and ("GET", "/submit/") not in got
    assert {m for m, p in got if p == "/both/"} == {"GET", "PUT"} and got[("PUT", "/both/")].method_source == "declared"
    assert got[("GET", "/hello/")].method_source == "default" and got[("GET", "/hello/")].qualname == "hello"
    assert meta(cfg, "route_framework") == "django" and meta(cfg, "django_root_urlconf") == "config.urls"


MIXIN_VIEWS = VIEWS + '''

class ShowMixin:
    def get(self, request, pk):
        return JsonResponse({"shown": pk})


class ShowView(ShowMixin, View):
    pass
'''


def test_2_inherited_handler_and_view_mro(tmp_path, make_cfg):
    files = {**PROJECT, "shop/views.py": MIXIN_VIEWS,
             "config/urls.py": edit(URLS, '    path("hello/"', '    path("show/<int:pk>/", views.ShowView.as_view(), name="show"),\n    path("hello/"')}
    cfg, _, _ = build(tmp_path, make_cfg, files)
    (row,) = [r for r in rows(cfg) if r.path == "/show/<int:pk>/"]
    assert (row.method, row.qualname, row.view_class) == ("GET", "ShowMixin.get", "ShowView")
    assert row.view_mro == [["shop/views.py", "ShowView"], ["shop/views.py", "ShowMixin"]]


def test_4_namespaced_include_and_5_regex_rows(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    got = {(r.method, r.path): r for r in rows(cfg)}
    thing = got[("GET", "/api/things/<uuid:tid>/")]
    assert thing.url_name == "api:thing" and thing.urlconf_file == "api/urls.py" and thing.own_pattern == "things/<uuid:tid>/"
    assert thing.converters["tid"]["kind"] == "uuid"
    legacy = got[("GET", "/legacy/<year>/")]
    assert legacy.regex.endswith("$") and legacy.converters["year"] == {"kind": "", "regex": "[0-9]{4}"}
    assert legacy.urlconf_file == "config/urls.py"


def test_5_regex_display_rules():
    import sys
    sys.path.insert(0, str(diff.WORKER.parent))
    import lg_worker as W
    assert W._regex_display(r"^legacy/(?P<year>[0-9]{4})/$") == "legacy/<year>/"
    assert W._regex_display(r"^a/(\d+)/$") == "a/<arg0>/"
    assert W._regex_display(r"^files/.*$").startswith("re:")


def test_6_old_index_gets_the_new_columns(tmp_path):
    import sqlite3
    path = tmp_path / ".legacyguard" / "index.db"
    path.parent.mkdir(parents=True)
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE routes(method TEXT, path TEXT, handler_qualname TEXT, handler_file TEXT, source TEXT)")
    old.execute("CREATE TABLE baseline_routes(method TEXT, path TEXT, handler_qualname TEXT, handler_file TEXT, source TEXT)")
    old.execute("INSERT INTO routes VALUES ('GET', '/x', 'h', 'a.py', 'framework')")
    old.commit()
    old.close()
    conn = db.connect(str(tmp_path))
    try:
        for table in ("routes", "baseline_routes"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            assert set(db.ROUTE_COLUMNS) <= cols
        # a second process that finds the column already there: "duplicate column name" is success
        db._ensure_route_columns(conn)
        conn.execute("UPDATE routes SET url_name = 'x'")
        assert index_routes.snapshot_baseline(conn) == 1
        assert conn.execute("SELECT url_name FROM baseline_routes").fetchone()[0] == "x"
    finally:
        conn.close()
    racing = sqlite3.connect(path)
    try:
        class Racy:
            def __init__(self, c):
                self.c = c

            def execute(self, sql, *a):
                if sql.startswith("PRAGMA"):
                    return [r for r in self.c.execute(sql, *a) if r[1] != "url_name"]  # stale view of the columns
                return self.c.execute(sql, *a)

            def commit(self):
                self.c.commit()
        db._ensure_route_columns(Racy(racing))   # ALTER hits "duplicate column name": no error
    finally:
        racing.close()


def test_6b_routes_built_by_an_older_version_are_rebuilt_once(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    conn = db.connect(cfg.root)
    conn.execute("DELETE FROM routes")
    conn.execute("INSERT INTO routes(method, path, handler_qualname, handler_file, source) "
                 "VALUES ('ANY', '/hello/', 'hello', 'shop/views.py', 'framework')")
    conn.execute("DELETE FROM meta WHERE key = 'routes_version'")
    conn.commit()
    conn.close()
    report = indexer_main.refresh(cfg)
    assert "routes" in report and ("GET", "/hello/") in {(r.method, r.path) for r in rows(cfg)}
    assert "routes" not in indexer_main.refresh(cfg)   # once


def test_7_introspection_writes_nothing_and_settings_error_falls_back(tmp_path, make_cfg):
    cfg, root, _ = build(tmp_path, make_cfg)
    assert not (root / "db.sqlite3").exists()
    assert not list(root.rglob("__pycache__"))
    bad = make_cfg(root, django_settings="config.nope")
    assert index_routes.introspect(bad) is None


WSGI = '''
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.missing_settings")
application = get_wsgi_application()
'''


def test_7b_wsgi_app_with_django_settings_gives_django_rows(tmp_path, make_cfg):
    cfg, root, _ = build(tmp_path, make_cfg, {**PROJECT, "config/wsgi.py": WSGI}, app="config.wsgi:application")
    assert meta(cfg, "route_framework") == "django"
    assert ("GET", "/items/<int:pk>/") in {(r.method, r.path) for r in rows(cfg)}
    assert engine.django_mode(cfg)


def test_7c_django_mode_rules(tmp_path, make_cfg):
    root = write_tree(tmp_path / "p", {"a.py": ""})
    assert engine.django_mode(make_cfg(root, django_settings="config.settings"))
    flask_like = make_cfg(root, django_settings="config.settings", app="app:app")
    assert not engine.django_mode(flask_like)
    conn = db.connect(str(root))
    db.set_meta(conn, "route_framework", "django")
    conn.commit()
    conn.close()
    assert engine.django_mode(flask_like)
    assert not engine.django_mode(make_cfg(root))


def test_7e_flask_app_with_broken_django_settings_keeps_framework_rows(tmp_path, make_cfg):
    pytest.importorskip("flask")
    files = {"web/__init__.py": "", "web/app.py": 'from flask import Flask\napp = Flask(__name__)\n\n\n@app.get("/ping")\ndef ping():\n    return "pong"\n'}
    root = write_tree(tmp_path / "proj", files)
    cfg = make_cfg(root, app="web.app:app", django_settings="config.nope")
    _git(root)
    indexer_main.refresh(cfg)
    conn = db.connect(cfg.root)
    try:
        got = [tuple(r) for r in conn.execute("SELECT method, path, handler_qualname, source FROM routes")]
    finally:
        conn.close()
    assert got == [("GET", "/ping", "ping", "framework")]


def test_7d_viewset_shaped_callback_gives_a_note_and_no_row(tmp_path, make_cfg):
    views = VIEWS + '''

def viewset_like(request):
    return HttpResponse("x")


viewset_like.actions = {"get": "list"}
'''
    urls = edit(URLS, '    path("hello/"', '    path("vs/", views.viewset_like),\n    path("hello/"')
    root = write_tree(tmp_path / "proj", {**PROJECT, "shop/views.py": views, "config/urls.py": urls})
    cfg = make_cfg(root, django_settings="config.settings")
    _git(root)
    report = indexer_main.refresh(cfg)
    assert report["routes"]["notes"] == ["1 DRF ViewSet routes are not diffed yet"]
    assert "/vs/" not in {r.path for r in rows(cfg)}


# --------------------------------------------------------------------------------------------------------- requests

def _row(cfg, method, path):
    return next(r for r in rows(cfg) if (r.method, r.path) == (method, path))


def test_8_reverse_and_literal_urls_become_requests(tmp_path, make_cfg):
    tests = TESTS + '''

def test_thing(client):
    client.get(reverse("api:thing", kwargs={"tid": "12345678-1234-5678-1234-567812345678"}))
    client.get(reverse("item", args=[some_id()]))
'''
    cfg, root, _ = build(tmp_path, make_cfg, {**PROJECT, "tests/test_views.py": tests})
    item = _row(cfg, "GET", "/items/<int:pk>/")
    paths = [routes_diff.lg_codec.decode(i["args"][1]["value"]) for i in routes_diff.requests_for(str(root), "GET", item.path, [], item)
             if i["source"] == "tests"]
    assert paths == ["/items/3/", "/items/7/"]
    thing = _row(cfg, "GET", "/api/things/<uuid:tid>/")
    got = [routes_diff.lg_codec.decode(i["args"][1]["value"]) for i in routes_diff.requests_for(str(root), "GET", thing.path, [], thing)]
    assert "/api/things/12345678-1234-5678-1234-567812345678/" in got


def _args(item):
    return {a["name"]: routes_diff.lg_codec.decode(a["value"]) for a in item["args"]}


def test_9_form_and_json_items(tmp_path, make_cfg):
    tests = TESTS + '''

def test_post(client):
    client.post("/items/5/", {"a": 1})
    client.post("/items/6/", {"b": 2}, content_type="application/json")
'''
    cfg, root, _ = build(tmp_path, make_cfg, {**PROJECT, "tests/test_views.py": tests})
    row = _row(cfg, "POST", "/items/<int:pk>/")
    items = [_args(i) for i in routes_diff.requests_for(str(root), "POST", row.path, [], row) if i["source"] == "tests"]
    assert {"method": "POST", "path": "/items/5/", "form": {"a": 1}} in items
    assert {"method": "POST", "path": "/items/6/", "json": {"b": 2}} in items
    hello = _row(cfg, "GET", "/hello/")
    got = [_args(i) for i in routes_diff.requests_for(str(root), "GET", hello.path, [], hello) if i["source"] == "tests"]
    assert got == [{"method": "GET", "path": "/hello/", "params": {"name": "bob"}}]


def test_10_generated_paths_resolve(tmp_path, make_cfg):
    cfg, root, _ = build(tmp_path, make_cfg)
    thing = _row(cfg, "GET", "/api/things/<uuid:tid>/")
    import re
    paths = [_args(i)["path"] for i in routes_diff.django_generated("GET", thing)]
    assert paths and all(re.match("^" + thing.regex, p[1:]) for p in paths)
    legacy = _row(cfg, "GET", "/legacy/<year>/")
    assert all(re.fullmatch(r"/legacy/[0-9]{4}/", _args(i)["path"]) for i in routes_diff.django_generated("GET", legacy))
    custom = routes_diff.Row("GET", "/y/<yyyy:year>/", "a.py", "h", regex=r"y/(?P<year>[0-9]{4})/\Z",
                             converters={"year": {"kind": "fourdigit", "regex": "[0-9]{4}"}})
    assert [_args(i)["path"] for i in routes_diff.django_generated("GET", custom)][0] == "/y/0000/"
    raw = routes_diff.Row("GET", "/re:^files/.*$", "a.py", "h", regex="files/.*$", method_source="default")
    assert all(_args(i)["path"].startswith("/files/") for i in routes_diff.django_generated("GET", raw))


def test_11_test_methods_for_a_default_get_view(tmp_path, make_cfg):
    tests = TESTS + '''

def test_more(client):
    client.delete("/hello/")
    client.post("/hello/", {"x": 1})
    client.put("/hello/")
    client.patch("/hello/")
'''
    cfg, root, _ = build(tmp_path, make_cfg, {**PROJECT, "tests/test_views.py": tests})
    hello = _row(cfg, "GET", "/hello/")
    assert routes_diff.test_methods(str(root), hello) == ["POST", "PUT", "PATCH"]  # at most 3
    new = edit(VIEWS, 'return HttpResponse(f"hello {name}")', 'return HttpResponse(f"hello {name}!")')
    root2 = tmp_path / "two"
    cfg2, root2, base2 = build(root2, make_cfg, {**PROJECT, "tests/test_views.py": TESTS + "\n\ndef test_d(client):\n    client.delete('/hello/')\n"},
                               {"shop/views.py": new})
    targets = engine.targets_for(cfg2, "shop/views.py", {"findings": []})
    assert {"GET /hello/", "DELETE /hello/"} <= {t.qualname for t in targets}


def test_11b_django_method_decorators_fallback(tmp_path, make_cfg):
    assert route_decorators.django_methods("require_POST") == ["POST"]
    assert route_decorators.django_methods("require_safe") == ["GET"]
    assert route_decorators.django_methods('require_http_methods(["GET", "put"])') == ["GET", "PUT"]
    assert route_decorators.django_methods("views.decorators.http.require_GET") == ["GET"]
    assert route_decorators.django_methods("require_http_methods(METHODS)") is None
    assert route_decorators.django_methods("login_required") is None
    # a deleted @require_POST view with no index row: its path comes from the baseline URLconf entry
    new_views = VIEWS.replace('@require_POST\ndef submit(request):\n    return JsonResponse({"ok": True})\n', "")
    new_urls = edit(URLS, '    path("submit/", views.submit, name="submit"),\n', "")
    cfg, root, base = build(tmp_path, make_cfg, None, {"shop/views.py": new_views, "config/urls.py": new_urls})
    conn = db.connect(cfg.root)
    conn.execute("DELETE FROM routes WHERE handler_qualname = 'submit'")
    conn.execute("DELETE FROM baseline_routes WHERE handler_qualname = 'submit'")
    conn.commit()
    assert index_routes.old_handler_routes(conn, "shop/views.py", "submit", ["require_POST"], django_root=cfg.root) == \
        [("POST", "/submit/", "urlconf")]
    conn.close()
    got = engine.removed_route_targets(cfg, "shop/views.py", (base / "shop/views.py").read_text(), new_views)
    assert [t.qualname for t in got] == ["POST /submit/"] and "include() prefix" in got[0].route_note


# ------------------------------------------------------------------------------------------- worker and verdicts

def test_12_cbv_get_edit_verified_then_different(tmp_path, make_cfg):
    same = edit(VIEWS, 'return JsonResponse({"id": pk, "label": label(pk)})', 'out = {"id": pk, "label": label(pk)}\n        return JsonResponse(out)')
    cfg, root, base = build(tmp_path, make_cfg, None, {"shop/views.py": same})
    targets, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /items/<int:pk>/"]
    assert r.status == diff.DONE, r.reason
    assert r.statements_reached == r.statements_total > 0 and r.requests_entered > 0
    assert "POST /items/<int:pk>/" not in results   # an edited handler is not matched to its class's other routes
    changed = edit(VIEWS, '"label": label(pk)}', '"label": label(pk).upper()}')
    cfg, root, base = build(tmp_path / "b", make_cfg, None, {"shop/views.py": changed})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /items/<int:pk>/"]
    assert r.status == diff.DIFFERENT
    d = r.differences[0]
    assert d["call"].startswith("GET /items/") and "item-" in d["before"] and "ITEM-" in d["after"]
    wake = diff.format_wake(r, "f1")
    assert "GET /items/" in wake


def test_13_function_view_edit(tmp_path, make_cfg):
    same = edit(VIEWS, 'name = request.GET.get("name", "world")', 'name = request.GET.get("name") or "world"')
    cfg, root, base = build(tmp_path, make_cfg, None, {"shop/views.py": same})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /hello/"]
    assert r.status == diff.DONE, r.reason
    assert r.requests_entered == r.inputs_compared > 0
    changed = edit(VIEWS, 'f"hello {name}"', 'f"hi {name}"')
    cfg, root, base = build(tmp_path / "b", make_cfg, None, {"shop/views.py": changed})
    _, results = check(cfg, root, base, "shop/views.py")
    assert results["GET /hello/"].status == diff.DIFFERENT


ASYNC_VIEWS = VIEWS + '''

class AsyncView(View):
    async def get(self, request):
        word = "async"
        return HttpResponse(word)


async def ahello(request):
    word = "ahello"
    return HttpResponse(word)
'''
ASYNC_URLS = edit(URLS, '    path("hello/"', '    path("async/", views.AsyncView.as_view()),\n    path("ahello/", views.ahello),\n    path("hello/"')


def test_13b_async_views(tmp_path, make_cfg):
    new = edit(ASYNC_VIEWS, 'word = "async"', 'word = "as" + "ync"')
    new = edit(new, 'word = "ahello"', 'word = "ah" + "ello"')
    cfg, root, base = build(tmp_path, make_cfg, {**PROJECT, "shop/views.py": ASYNC_VIEWS, "config/urls.py": ASYNC_URLS},
                            {"shop/views.py": new})
    _, results = check(cfg, root, base, "shop/views.py")
    for name in ("GET /async/", "GET /ahello/"):
        r = results[name]
        # Recorded behaviour: threading.settrace sees the coroutine frames on asgiref's thread, so the gate is reached.
        assert r.status in (diff.DONE, diff.UNTESTED), (name, r.status, r.reason)
        if r.status == diff.DONE:
            assert r.statements_reached == r.statements_total > 0
        print(name, r.status, r.reason)


def test_14_500_compared_by_exception(tmp_path, make_cfg):
    views = edit(VIEWS, 'return HttpResponse("both")', 'raise ValueError("bad value 1")')
    changed = edit(views, '"bad value 1"', '"bad value 2"')
    cfg, root, base = build(tmp_path, make_cfg, {**PROJECT, "shop/views.py": views}, {"shop/views.py": changed})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /both/"]
    assert r.status == diff.DIFFERENT
    d = r.differences[0]
    assert "ValueError" in d["before"] and "bad value 1" in d["before"] and "bad value 2" in d["after"]
    assert "<html" not in diff.format_wake(r, "f1").lower()
    same = edit(views, 'raise ValueError("bad value 1")', 'msg = "bad value 1"\n    raise ValueError(msg)')
    cfg, root, base = build(tmp_path / "b", make_cfg, {**PROJECT, "shop/views.py": views}, {"shop/views.py": same})
    _, results = check(cfg, root, base, "shop/views.py")
    assert results["GET /both/"].status == diff.DONE, results["GET /both/"].reason


def test_15_database_view_needs_a_database(tmp_path, make_cfg):
    new = edit(VIEWS, 'return JsonResponse({"n": Item.objects.count()})', 'n = Item.objects.count()\n    return JsonResponse({"n": n})')
    for io in ("stub", "block"):
        cfg, root, base = build(tmp_path / io, make_cfg, None, {"shop/views.py": new}, behavioral_diff={"mutants": 0, "io": io})
        _, results = check(cfg, root, base, "shop/views.py")
        r = results["GET /count/"]
        assert r.status == diff.UNTESTED and r.reason.startswith("needs a database"), (io, r.reason)
        assert not (root / "db.sqlite3").exists() and not (base / "db.sqlite3").exists()


PARTIAL_DB = '''

def stock(request):
    total = 1
    if request.GET.get("full"):
        total = Item.objects.count()
    return JsonResponse({"total": total})
'''


def test_15b_one_blocked_request_makes_the_route_untested(tmp_path, make_cfg):
    views = VIEWS + PARTIAL_DB
    urls = edit(URLS, '    path("hello/"', '    path("stock/", views.stock),\n    path("hello/"')
    tests = TESTS + '\n\ndef test_stock(client):\n    client.get("/stock/")\n    client.get("/stock/", {"full": "1"})\n'
    files = {**PROJECT, "shop/views.py": views, "config/urls.py": urls, "tests/test_views.py": tests}
    same = edit(views, "    total = 1\n", "    total = 0 + 1\n")
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": same})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /stock/"]
    assert r.status == diff.UNTESTED and r.reason.startswith("needs a database"), r.reason
    assert r.inputs_compared >= 1
    differs = edit(views, "    total = 1\n", "    total = 2\n")
    cfg, root, base = build(tmp_path / "b", make_cfg, files, {"shop/views.py": differs})
    _, results = check(cfg, root, base, "shop/views.py")
    assert results["GET /stock/"].status == diff.DIFFERENT


def test_15c_an_added_query_is_untested_not_different(tmp_path, make_cfg):
    new = edit(VIEWS, '    name = request.GET.get("name", "world")\n', '    name = request.GET.get("name", "world")\n    Item.objects.count()\n')
    cfg, root, base = build(tmp_path, make_cfg, None, {"shop/views.py": new})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /hello/"]
    assert r.status == diff.UNTESTED and r.reason.startswith("needs a database"), r.reason


def test_15d_dummy_backend_orm_and_cursor_are_blocked(tmp_path, make_cfg):
    settings = SETTINGS.replace('DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "db.sqlite3"}}', "DATABASES = {}")
    views = VIEWS + '''

def raw(request):
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("SELECT 1")
    return HttpResponse("raw")
'''
    urls = edit(URLS, '    path("hello/"', '    path("raw/", views.raw),\n    path("hello/"')
    files = {**PROJECT, "config/settings.py": settings, "shop/views.py": views, "config/urls.py": urls}
    new = edit(views, 'return JsonResponse({"n": Item.objects.count()})', 'n = Item.objects.count()\n    return JsonResponse({"n": n})')
    new = edit(new, 'return HttpResponse("raw")', 'word = "raw"\n    return HttpResponse(word)')
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": new})
    _, results = check(cfg, root, base, "shop/views.py")
    for name in ("GET /count/", "GET /raw/"):
        r = results[name]
        assert r.status == diff.UNTESTED and r.reason.startswith("needs a database"), (name, r.reason)
        assert not any("ImproperlyConfigured" in (d.get("before") or "") for d in r.differences)


def test_15e_atomic_requests_reason(tmp_path, make_cfg):
    settings = SETTINGS.replace('"NAME": "db.sqlite3"}', '"NAME": "db.sqlite3", "ATOMIC_REQUESTS": True}')
    new = edit(VIEWS, 'f"hello {name}"', 'f"hello {name}" + ""')
    cfg, root, base = build(tmp_path, make_cfg, {**PROJECT, "config/settings.py": settings}, {"shop/views.py": new})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /hello/"]
    assert r.status == diff.UNTESTED
    assert "needs a database (ATOMIC_REQUESTS opens a database connection for every request)" in r.reason, r.reason


HELPERS = '''
from shop.models import Item


def how_many(n: int) -> int:
    return Item.objects.count() + n
'''


def test_16_function_diff_of_an_orm_helper_needs_a_database(tmp_path, make_cfg):
    files = {**PROJECT, "shop/helpers.py": HELPERS}
    new = edit(HELPERS, "return Item.objects.count() + n", "return n + Item.objects.count()")
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/helpers.py": new})
    _, results = check(cfg, root, base, "shop/helpers.py")
    r = results["how_many"]
    assert r.status == diff.UNTESTED and "needs a database" in r.reason, r.reason


def test_17_debug_true_404_body_is_the_plain_page(tmp_path, make_cfg):
    urls = edit(URLS, '    path("items/', '    path("extra/", views.hello),\n    path("items/')
    tests = TESTS + '\n\ndef test_missing(client):\n    client.get("/items/0/")\n'
    views = edit(VIEWS, "    def get(self, request, pk):\n", "    def get(self, request, pk):\n        if pk == 0:\n            raise Http404(\"no item\")\n")
    views = edit(views, "from django.http import HttpResponse", "from django.http import Http404, HttpResponse")
    files = {**PROJECT, "shop/views.py": views, "tests/test_views.py": tests}
    cfg, root, base = build(tmp_path, make_cfg, files, {"config/urls.py": urls})
    _, results = check(cfg, root, base, "config/urls.py")
    assert results == {}  # an added pattern gives no target (test 26)
    # The view's own 404 for /items/0/ is compared. With DEBUG=True left on (settings say True), Django's technical 404
    # page lists the patterns tried, which differ now that urls.py gained "extra/" before "items/"; under
    # setup_test_environment(debug=False) both trees answer the plain page, so the edit (equal behaviour) passes.
    same = edit(views, '"label": label(pk)}', '"label": label(pk) + ""}')
    cfg, root, base = build(tmp_path / "b", make_cfg, files, {"shop/views.py": same, "config/urls.py": urls})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /items/<int:pk>/"]
    assert r.status == diff.DONE, (r.reason, r.differences[:1])
    assert r.status_counts.get("404"), r.status_counts


CSRF_VIEWS = VIEWS + '''

def cookie(request):
    if request.COOKIES.get("seen"):
        resp = HttpResponse("again")
    else:
        resp = HttpResponse("first")
    resp.set_cookie("seen", "1")
    return resp
'''


def test_18_csrf_hosts_and_18b_cookies_cleared(tmp_path, make_cfg):
    urls = edit(URLS, '    path("hello/"', '    path("cookie/", views.cookie),\n    path("hello/"')
    # two different requests (repeats are deduplicated), so a cookie kept from the first would reach the second
    tests = TESTS + '\n\ndef test_cookie(client):\n    client.get("/cookie/", {"n": "1"})\n    client.get("/cookie/", {"n": "2"})\n\n\ndef test_p(client):\n    client.post("/items/4/")\n'
    files = {**PROJECT, "shop/views.py": CSRF_VIEWS, "config/urls.py": urls, "tests/test_views.py": tests}
    new = edit(CSRF_VIEWS, 'resp = HttpResponse("first")', 'resp = HttpResponse("fir" + "st")')
    new = edit(new, 'resp = HttpResponse("again")', 'resp = HttpResponse("aga" + "in")')
    new = edit(new, 'return JsonResponse({"created": pk}, status=201)', 'out = {"created": pk}\n        return JsonResponse(out, status=201)')
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": new})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["POST /items/<int:pk>/"]
    assert r.status == diff.DONE, r.reason
    assert r.status_counts == {"201": r.inputs_compared}   # CSRF let the POST through; ALLOWED_HOSTS did not answer 400
    # D12: cookies are cleared before each request, so no request carries "seen" and the changed "again" line never
    # runs (with the cookie kept, the second request would run it and the route would pass)
    c = results["GET /cookie/"]
    assert c.status == diff.UNTESTED and "never ran" in c.reason, c.reason
    assert c.statements_reached == 1 and c.statements_total == 2, c.reason


MAIL_VIEWS = VIEWS + '''

def mailer(request):
    from django.core import mail
    from django.core.mail import send_mail
    who = request.GET.get("to", "x")
    send_mail("hi", f"hello {who}", "a@example.com", [f"{who}@example.com"])
    last = mail.outbox[-1]
    return JsonResponse({"sent": len(mail.outbox) > 0, "body": last.body, "to": last.to, "has_id": "Message-ID" in last.message()})
'''


def test_18d_mail_through_locmem_is_compared(tmp_path, make_cfg):
    """The test environment's locmem backend takes the mail; Django's make_msgid reads socket.getfqdn(), which the
    worker answers locally, so the view is compared (D17), not untested "needs the network"."""
    urls = edit(URLS, '    path("hello/"', '    path("mail/", views.mailer),\n    path("hello/"')
    tests = TESTS + '\n\ndef test_mail(client):\n    client.get("/mail/", {"to": "bob"})\n'
    files = {**PROJECT, "shop/views.py": MAIL_VIEWS, "config/urls.py": urls, "tests/test_views.py": tests}
    same = edit(MAIL_VIEWS, 'f"hello {who}"', '"hello " + who')
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": same})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /mail/"]
    assert r.status == diff.DONE, r.reason
    changed = edit(MAIL_VIEWS, 'f"hello {who}"', 'f"hi {who}"')
    cfg, root, base = build(tmp_path / "b", make_cfg, files, {"shop/views.py": changed})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /mail/"]
    assert r.status == diff.DIFFERENT, r.reason
    assert any("hello bob" in json.dumps(d) and "hi bob" in json.dumps(d) for d in r.differences), r.differences[:1]


def test_18c_secure_ssl_redirect(tmp_path, make_cfg):
    settings = SETTINGS + "SECURE_SSL_REDIRECT = True\n"
    new = edit(VIEWS, 'f"hello {name}"', 'f"hello {name}" + ""')
    cfg, root, base = build(tmp_path, make_cfg, {**PROJECT, "config/settings.py": settings}, {"shop/views.py": new})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /hello/"]
    assert r.status == diff.DONE, r.reason
    assert "301" not in r.status_counts


LOGIN_VIEWS = VIEWS.replace("from django.views import View\n", "from django.contrib.auth.decorators import login_required\nfrom django.views import View\n") + '''

@login_required
def private(request):
    word = "private"
    return HttpResponse(word)
'''


def test_19_login_required_view(tmp_path, make_cfg):
    settings = SETTINGS + 'LOGIN_URL = "/login/"\n'
    urls = edit(URLS, '    path("hello/"', '    path("private/", views.private),\n    path("hello/"')
    files = {**PROJECT, "config/settings.py": settings, "shop/views.py": LOGIN_VIEWS, "config/urls.py": urls}
    new = edit(LOGIN_VIEWS, 'word = "private"', 'word = "priv" + "ate"')
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": new})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /private/"]
    assert r.status == diff.UNTESTED and "none of the" in r.reason and "reached the changed lines" in r.reason, r.reason


HTTP404_VIEWS = VIEWS.replace("from django.http import HttpResponse, JsonResponse", "from django.http import Http404, HttpResponse, JsonResponse") + '''

def missing(request):
    reason = "never"
    raise Http404(reason)
'''


def test_20_method_aware_routed(tmp_path, make_cfg):
    import sys
    urls = edit(URLS, '    path("hello/"', '    path("missing/", views.missing),\n    path("hello/"')
    files = {**PROJECT, "shop/views.py": HTTP404_VIEWS, "config/urls.py": urls}
    new = edit(HTTP404_VIEWS, 'reason = "never"', 'reason = "nev" + "er"')
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": new})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /missing/"]
    assert r.status == diff.DONE, r.reason   # the view's own 404, routed True, changed line reached
    # a DELETE to a class view without delete() answers 405 with routed False
    from conftest import call
    spec = [{"module": "config.urls", "qualname": "DELETE /items/<int:pk>/", "kind": "http", "framework": "django", "app": "",
             "inputs": [call(method="DELETE", path="/items/3/"), call(method="GET", path="/items/3/"), call(method="POST", path="/submit/"),
                        call(method="GET", path="/submit/")]}]
    out = diff._run_worker(cfg, TARGET_PY, str(root), [str(root)], spec, 60)["config.urls:DELETE /items/<int:pk>/"]
    assert out["statuses"] == [405, 200, 200, 405]
    assert out["routed"] == [False, True, True, False]


TOKEN_VIEWS = VIEWS.replace("from django.views import View\n", "from django.middleware.csrf import get_token\nfrom django.views import View\n") + '''

def token(request):
    value = get_token(request)
    return HttpResponse(value)
'''


def test_21_csrf_token_is_repeatable(tmp_path, make_cfg):
    from conftest import call
    urls = edit(URLS, '    path("hello/"', '    path("token/", views.token),\n    path("hello/"')
    root = write_tree(tmp_path / "proj", {**PROJECT, "shop/views.py": TOKEN_VIEWS, "config/urls.py": urls})
    spec = [{"module": "config.urls", "qualname": "GET /token/", "kind": "http", "framework": "django", "app": "",
             "inputs": [call(method="GET", path="/token/"), call(method="GET", path="/token/")]}]
    bodies = {}
    for det in (True, False):
        cfg = make_cfg(root, django_settings="config.settings", behavioral_diff={"deterministic": det})
        runs = [diff._run_worker(cfg, TARGET_PY, str(root), [str(root)], spec, 60)["config.urls:GET /token/"] for _ in range(2)]
        bodies[det] = [[o["value"]["v"] for o in run["results"]] for run in runs]
    assert bodies[True][0] == bodies[True][1]           # OLD-A and OLD-B agree
    assert bodies[True][0][0] == bodies[True][0][1]     # reseeded per input
    assert bodies[False][0] != bodies[False][1]         # without determinism the token is random


HOOK_VIEWS = VIEWS + '''

class ListingMixin:
    def extra(self):
        return {"mixin": 1}


class ListingView(ListingMixin, View):
    def get(self, request):
        return JsonResponse(self.get_context_data())

    def get_context_data(self):
        data = {"kind": "listing"}
        data.update(self.extra())
        return data
'''
HOOK_URLS = edit(URLS, '    path("hello/"', '    path("listing/", views.ListingView.as_view(), name="listing"),\n    path("hello/"')


def test_22_hook_and_mixin_methods_target_their_view_routes(tmp_path, make_cfg):
    files = {**PROJECT, "shop/views.py": HOOK_VIEWS, "config/urls.py": HOOK_URLS}
    new = edit(HOOK_VIEWS, 'data = {"kind": "listing"}', 'data = dict(kind="listing")')
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": new})
    targets, results = check(cfg, root, base, "shop/views.py")
    route = next(t for t in targets if t.qualname == "GET /listing/")
    assert route.callees == ["ListingView.get_context_data"] and route.handler["qualname"] == "ListingView.get"
    assert results["GET /listing/"].status == diff.DONE, results["GET /listing/"].reason
    mixin = edit(HOOK_VIEWS, 'return {"mixin": 1}', 'return {"mixin": 2}')
    cfg, root, base = build(tmp_path / "b", make_cfg, files, {"shop/views.py": mixin})
    _, results = check(cfg, root, base, "shop/views.py")
    assert results["GET /listing/"].status == diff.DIFFERENT
    # an edited hook that the requests never reach
    unreached = edit(HOOK_VIEWS, '        return data\n', '        if self.extra() is None:\n            data = {}\n        return data\n')
    cfg, root, base = build(tmp_path / "c", make_cfg, files, {"shop/views.py": unreached})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["GET /listing/"]
    assert r.status == diff.UNTESTED and r.statements_reached < r.statements_total, r.reason
    assert "of ListingView.get_context_data" in r.reason or "of get_context_data" in r.reason, r.reason


def test_23_routes_per_handler_cap_is_django_only(tmp_path, make_cfg):
    views = VIEWS + '''

class ShowMixin:
    def get(self, request, **kw):
        word = "shown"
        return HttpResponse(word)
''' + "".join(f"\n\nclass Show{i}(ShowMixin, View):\n    pass\n" for i in range(6))
    urls = edit(URLS, '    path("hello/"', "".join(f'    path("s{i}/", views.Show{i}.as_view()),\n' for i in range(6)) + '    path("hello/"')
    files = {**PROJECT, "shop/views.py": views, "config/urls.py": urls}
    new = edit(views, 'word = "shown"', 'word = "sh" + "own"')
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": new})
    skipped: list = []
    data: dict = {"findings": []}
    targets = engine.targets_for(cfg, "shop/views.py", data, skipped=skipped)
    routes = [t.qualname for t in targets if t.kind == "route"]
    assert len(routes) == 4
    over = [s for s in skipped if "over the limit of 4 routes" in s["reason"]]
    assert len(over) == 2 and all(s["kind"] == "route" for s in over)
    # worded as routes, never as callers: the post-edit note, the ledger, the Stop report, the session map and CI
    note = engine.skipped_note(skipped)
    assert note.startswith("2 routes not run: over the limit of 4 routes per edited function (GET /s"), note
    assert "caller" not in note, note
    stored = {k: v for k, v in data["callers_skipped"].items() if "over the limit of 4 routes" in v["reason"]}
    assert len(stored) == 2 and all(v["kind"] == "route" for v in stored.values()), stored
    from guardlib import ci, report
    steps = [x["text"] for x in report._skipped_steps(data)]
    assert any(t.startswith("2 routes of edited handlers were not run: over the limit of 4 routes") for t in steps), steps
    assert not any("caller" in t for t in steps), steps
    out = ci.Outcome(base="x", skipped=list(skipped))
    text = ci.report(cfg, out)
    assert "<summary>Routes not run</summary>" in text and "2 routes not run: over the limit" in text, text
    assert "Callers not run" not in text, text


def test_23_flask_handler_on_six_routes_keeps_all(tmp_path, make_cfg):
    pytest.importorskip("flask")
    app = 'from flask import Flask\napp = Flask(__name__)\n\n\n' + "".join(f'@app.get("/r{i}")\n' for i in range(6)) + 'def h():\n    word = "x"\n    return word\n'
    files = {"web/__init__.py": "", "web/app.py": app}
    root = write_tree(tmp_path / "proj", files)
    cfg = make_cfg(root, app="web.app:app")
    write_tree(cfg.state_dir / "baseline", files)
    _git(root)
    indexer_main.refresh(cfg)
    (root / "web/app.py").write_text(app.replace('word = "x"', 'word = "y"'))
    targets = engine.targets_for(cfg, "web/app.py", {"findings": []})
    assert len([t for t in targets if t.kind == "route"]) == 6


# ---------------------------------------------------------------------------------------------- urls.py (D8, D9)

def _static(cfg, rel, before, after, notes=None):
    return checks.run_checks(cfg, rel, before, after, None, notes=notes)


def test_24_moved_path_is_different_and_breaks_per_method(tmp_path, make_cfg):
    new = edit(URLS, 'path("items/<int:pk>/"', 'path("item/<int:pk>/"')
    cfg, root, base = build(tmp_path, make_cfg, None, {"config/urls.py": new})
    targets, results = check(cfg, root, base, "config/urls.py")
    for name in ("GET /items/<int:pk>/", "POST /items/<int:pk>/"):
        assert results[name].status == diff.DIFFERENT, (name, results[name].reason)
        assert "404" in results[name].differences[0]["after"]
    breaks = _static(cfg, "config/urls.py", URLS.lstrip("\n"), new.lstrip("\n"))
    assert sorted(b.item for b in breaks) == ["route:django GET /items/<int:pk>/", "route:django POST /items/<int:pk>/"]
    assert all(b.contract == "config/urls.py" for b in breaks)
    from guardlib import waivers
    waivers.add(cfg, {"id": "w1", "kind": "contract_break", "file": "config/urls.py", "item": "route:django GET /items/<int:pk>/",
                      "code_hash": symbols.sha(new.lstrip("\n"))}, "moved on purpose")
    left = [b.item for b in breaks if not waivers.is_waived(cfg, "contract_break", "config/urls.py", b.item, symbols.sha(new.lstrip("\n")))]
    assert left == ["route:django POST /items/<int:pk>/"]


SWAP_VIEWS = VIEWS + '''

def hello2(request):
    name = request.GET.get("name", "world")
    return HttpResponse(f"hello {name}")


def hello3(request):
    return HttpResponse("other")
'''


def test_25_view_swaps_and_name_change(tmp_path, make_cfg):
    files = {**PROJECT, "shop/views.py": SWAP_VIEWS}
    other = edit(URLS, "views.hello, name", "views.hello3, name")
    cfg, root, base = build(tmp_path, make_cfg, files, {"config/urls.py": other})
    _, results = check(cfg, root, base, "config/urls.py")
    assert results["GET /hello/"].status == diff.DIFFERENT
    same = edit(URLS, "views.hello, name", "views.hello2, name")
    cfg, root, base = build(tmp_path / "b", make_cfg, files, {"config/urls.py": same})
    _, results = check(cfg, root, base, "config/urls.py")
    r = results["GET /hello/"]
    assert r.status == diff.UNTESTED
    assert "no request reached the handler hello in the edited code" in r.reason
    assert "the edited URLconf now routes it to `views.hello2`" in r.reason
    renamed = edit(URLS, 'views.hello, name="hello"', 'views.hello, name="greeting"')
    cfg, root, base = build(tmp_path / "c", make_cfg, files, {"config/urls.py": renamed})
    _, results = check(cfg, root, base, "config/urls.py")
    assert results["GET /hello/"].status == diff.DONE, results["GET /hello/"].reason
    notes: list = []
    assert _static(cfg, "config/urls.py", URLS.lstrip("\n"), renamed.lstrip("\n"), notes) == []
    assert [k for k, _ in notes] == ["django-url-name"] and "'hello'" in notes[0][1]


def test_26_added_pattern_and_dynamic_urlpatterns(tmp_path, make_cfg):
    added = edit(URLS, '    path("hello/"', '    path("new/", views.hello),\n    path("hello/"')
    cfg, root, base = build(tmp_path, make_cfg, None, {"config/urls.py": added})
    assert engine.urlconf_route_targets(cfg, "config/urls.py", URLS.lstrip("\n"), added.lstrip("\n")) == []
    assert _static(cfg, "config/urls.py", URLS.lstrip("\n"), added.lstrip("\n")) == []
    dynamic = URLS + '\nurlpatterns += [path("more/", views.hello)]\n'
    got = engine.urlconf_route_targets(cfg, "config/urls.py", URLS.lstrip("\n"), dynamic.lstrip("\n"))
    own = [r for r in rows(cfg, "baseline_routes") if r.urlconf_file == "config/urls.py"]
    assert len(got) == min(6, len(own)) == 6


def test_26b_include_changes_target_the_rows_under_it(tmp_path, make_cfg):
    renamed = edit(URLS, 'namespace="api"', 'namespace="v1"')
    cfg, root, base = build(tmp_path, make_cfg, None, {"config/urls.py": renamed})
    got = engine.urlconf_route_targets(cfg, "config/urls.py", URLS.lstrip("\n"), renamed.lstrip("\n"))
    assert [t.qualname for t in got] == ["GET /api/things/<uuid:tid>/"]
    removed = edit(URLS, '    path("api/", include("api.urls", namespace="api")),\n', "")
    got = engine.urlconf_route_targets(cfg, "config/urls.py", URLS.lstrip("\n"), removed.lstrip("\n"))
    assert [t.qualname for t in got] == ["GET /api/things/<uuid:tid>/"]
    breaks = _static(cfg, "config/urls.py", URLS.lstrip("\n"), removed.lstrip("\n"))
    assert [b.item for b in breaks] == ["route:django GET /api/things/<uuid:tid>/"]


def test_26b_root_urlconf_of_includes_only(tmp_path, make_cfg):
    root_urls = 'from django.urls import include, path\n\nurlpatterns = [\n    path("shop/", include("shop.urls")),\n    path("api/", include("api.urls", namespace="api")),\n]\n'
    shop_urls = URLS.replace('    path("api/", include("api.urls", namespace="api")),\n', "")
    files = {**PROJECT, "config/urls.py": root_urls, "shop/urls.py": shop_urls}
    moved = edit(root_urls, 'path("api/"', 'path("v2/"')
    cfg, root, base = build(tmp_path, make_cfg, files, {"config/urls.py": moved})
    got = engine.urlconf_route_targets(cfg, "config/urls.py", root_urls, moved)
    assert [t.qualname for t in got] == ["GET /api/things/<uuid:tid>/"]
    # an entry of the included URLconf, under its prefix
    gone = edit(shop_urls, '    path("hello/", views.hello, name="hello"),\n', "")
    got = engine.urlconf_route_targets(cfg, "shop/urls.py", shop_urls.lstrip("\n"), gone.lstrip("\n"))
    assert [t.qualname for t in got] == ["GET /shop/hello/"]
    assert [b.item for b in _static(cfg, "shop/urls.py", shop_urls.lstrip("\n"), gone.lstrip("\n"))] == ["route:django GET /shop/hello/"]


def test_26c_pairing_by_name_and_reordering(tmp_path, make_cfg):
    files = {**PROJECT, "shop/views.py": SWAP_VIEWS}
    moved = edit(URLS, 'path("hello/", views.hello, name="hello")', 'path("greet/", views.hello3, {"x": 1}, name="hello")')
    cfg, root, base = build(tmp_path, make_cfg, files, {"config/urls.py": moved})
    pairs, dynamic = django_urls.changed(URLS, moved)
    assert not dynamic and len(pairs) == 1 and pairs[0][1] is not None
    targets, results = check(cfg, root, base, "config/urls.py")
    assert [t.qualname for t in targets] == ["GET /hello/"]
    assert results["GET /hello/"].status == diff.DIFFERENT
    assert [b.item for b in _static(cfg, "config/urls.py", URLS.lstrip("\n"), moved.lstrip("\n"))] == ["route:django GET /hello/"]
    lines = URLS.splitlines(keepends=True)
    i, j = next(k for k, s in enumerate(lines) if '"hello/"' in s), next(k for k, s in enumerate(lines) if '"submit/"' in s)
    lines[i], lines[j] = lines[j], lines[i]
    swapped = "".join(lines)
    assert django_urls.changed(URLS, swapped) == ([], False)
    assert engine.urlconf_route_targets(cfg, "config/urls.py", URLS.lstrip("\n"), swapped.lstrip("\n")) == []
    assert _static(cfg, "config/urls.py", URLS.lstrip("\n"), swapped.lstrip("\n")) == []


# ------------------------------------------------------------------------------------------ absent handlers (D15)

THING_HOOK = edit(VIEWS, '        return JsonResponse({"tid": str(tid)})', '        return JsonResponse(self.payload(tid))\n\n'
                  '    def payload(self, tid):\n        return {"tid": str(tid)}')
THING_GROWN = edit(THING_HOOK, '        return {"tid": str(tid)}', '        out = {"tid": str(tid)}\n        return out\n\n'
                   '    def delete(self, request, tid):\n        return JsonResponse(self.payload(tid), status=200)')
THING_FILES = {**PROJECT, "shop/views.py": THING_HOOK}


def test_27a_cbv_gaining_a_method_after_a_reindex(tmp_path, make_cfg):
    # The edited hook payload() targets every route of its view class (D5), the new DELETE row included once the routes
    # table is rebuilt mid-session; ThingView.delete is absent in the old tree, so the route is new, not different (D15).
    cfg, root, base = build(tmp_path, make_cfg, THING_FILES, {"shop/views.py": THING_GROWN})
    indexer_main.refresh(cfg)   # /legacyguard index mid-session: the routes table now has the DELETE row
    _, results = check(cfg, root, base, "shop/views.py")
    assert results["GET /api/things/<uuid:tid>/"].status == diff.DONE
    r = results["DELETE /api/things/<uuid:tid>/"]
    assert r.status == diff.UNTESTED and r.reason.startswith("the route is new in this edit"), r.reason


def test_27b_same_through_the_head_index(tmp_path, make_cfg):
    cfg, root, base = build(tmp_path, make_cfg, THING_FILES, {"shop/views.py": THING_GROWN}, session=False)
    targets = diff.changed_targets("shop/views.py", (base / "shop/views.py").read_text(), (root / "shop/views.py").read_text())
    routes = engine.route_targets(cfg, targets)
    results = {r.qualname: r for r in diff.run(cfg, str(base), str(root), targets + routes, harvest={})}
    r = results["DELETE /api/things/<uuid:tid>/"]
    assert r.status == diff.UNTESTED and r.reason.startswith("the route is new in this edit"), r.reason


def _new_handler_results(tmp_path, make_cfg, files, new_files, handler_file, handler, **cfg_extra):
    """The head index (as ci.run builds it) has the new handler's rows. changed_targets never lists an added function,
    so the route target is made by route_targets from a target naming the new handler, the shape it has for an edited
    one (D15 is about what the worker and the verdict do with it)."""
    root = write_tree(tmp_path / "proj", {**files, **new_files})
    cfg = make_cfg(root, behavioral_diff={"mutants": 0}, **cfg_extra)
    base = write_tree(cfg.state_dir / "baseline", files)
    _git(root)
    indexer_main.refresh(cfg)
    t = diff.Target(handler_file, handler, "function", [], symbols.sha(handler))
    routes = engine.route_targets(cfg, [t])
    assert routes, "no route target for the new handler"
    return {r.qualname: r for r in diff.run(cfg, str(base), str(root), routes, harvest={})}


def test_27c_new_flask_and_fastapi_handlers_are_new_routes(tmp_path, make_cfg):
    pytest.importorskip("flask")
    flask_app = 'from flask import Flask\napp = Flask(__name__)\n\n\n@app.get("/a")\ndef a():\n    return "a"\n'
    new = flask_app + '\n\n@app.get("/b")\ndef b():\n    return "b"\n'
    got = _new_handler_results(tmp_path / "f", make_cfg, {"web/__init__.py": "", "web/app.py": flask_app}, {"web/app.py": new},
                               "web/app.py", "b", app="web.app:app")
    assert got["GET /b"].status == diff.UNTESTED and got["GET /b"].reason.startswith("the route is new"), got["GET /b"].reason
    pytest.importorskip("fastapi")
    fast = 'from fastapi import FastAPI\napp = FastAPI()\n\n\n@app.get("/a")\ndef a():\n    return {"a": 1}\n'
    newf = fast + '\n\n@app.get("/b")\ndef b():\n    return {"b": 1}\n'
    got = _new_handler_results(tmp_path / "x", make_cfg, {"api/__init__.py": "", "api/app.py": fast}, {"api/app.py": newf},
                               "api/app.py", "b", app="api.app:app")
    assert got["GET /b"].status == diff.UNTESTED and got["GET /b"].reason.startswith("the route is new"), got["GET /b"].reason


def test_27d_handler_in_a_brand_new_file(tmp_path, make_cfg):
    pytest.importorskip("flask")
    app = 'from flask import Flask\napp = Flask(__name__)\n\n\n@app.get("/a")\ndef a():\n    return "a"\n'
    new_app = app + "\nfrom web import extra  # noqa: E402,F401\n"
    extra = 'from web.app import app\n\n\n@app.get("/b")\ndef b():\n    return "b"\n'
    got = _new_handler_results(tmp_path / "f", make_cfg, {"web/__init__.py": "", "web/app.py": app},
                               {"web/app.py": new_app, "web/extra.py": extra}, "web/extra.py", "b", app="web.app:app")
    assert got["GET /b"].status == diff.UNTESTED and got["GET /b"].reason.startswith("the route is new"), got["GET /b"].reason
    # Django: a view in a new module, wired in the same edit
    views2 = 'from django.http import HttpResponse\n\n\ndef fresh(request):\n    return HttpResponse("fresh")\n'
    urls = edit(URLS, "from shop import views\n", "from shop import views\nfrom shop import views2\n")
    urls = edit(urls, '    path("hello/"', '    path("fresh/", views2.fresh),\n    path("hello/"')
    got = _new_handler_results(tmp_path / "d", make_cfg, PROJECT, {"shop/views2.py": views2, "config/urls.py": urls},
                               "shop/views2.py", "fresh", django_settings="config.settings")
    r = got["GET /fresh/"]
    assert r.status == diff.UNTESTED and r.reason.startswith("the route is new"), r.reason


def test_27e_handler_module_that_fails_to_import_for_another_reason(tmp_path, make_cfg):
    import sys
    sys.path.insert(0, str(diff.WORKER.parent))
    import lg_worker as W
    root = write_tree(tmp_path / "p", {"pkg/__init__.py": "", "pkg/bad.py": "import not_a_module_here\n\ndef h():\n    return 1\n",
                                         "pkg/attr.py": "import os\nX = os.not_an_attribute\n\ndef h():\n    return 1\n"})
    sys.path.insert(0, str(root))
    try:
        assert W._handler_span({"module": "pkg.bad", "qualname": "h"}) == (None, False)
        assert W._handler_span({"module": "pkg.gone", "qualname": "h"}) == (None, True)
        assert W._handler_span({"module": "pkg", "qualname": "nope"}) == (None, True)
        # an AttributeError raised while the module imports is not "absent": the handler may well be there
        assert W._handler_span({"module": "pkg.attr", "qualname": "h"}) == (None, False)
    finally:
        sys.path.remove(str(root))


SETUP_FAILS = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import django
from django.conf import settings
settings.configure(SECRET_KEY="x", ROOT_URLCONF="nowhere", INSTALLED_APPS=[], DATABASES={})
django.setup()
from django.test import utils as test_utils
calls = []
def boom(*args, **kwargs):
    calls.append("setup")
    raise RuntimeError("no test environment here")
test_utils.setup_test_environment = boom
test_utils.teardown_test_environment = lambda: calls.append("teardown")
import lg_worker
out = lg_worker.run_route({"framework": "django", "requests": [{"method": "GET", "path": "/"}]})
print(json.dumps({"out": out, "calls": calls}))
"""


def test_27f_test_environment_that_cannot_be_set_up(tmp_path):
    """D17: a failed setup_test_environment gives setup_failed (untested, never broken), and the teardown is not
    called for an environment that was never set up."""
    res = subprocess.run([TARGET_PY, "-I", "-c", SETUP_FAILS, str(diff.WORKER.parent)], capture_output=True, text=True,
                         timeout=60, cwd=str(tmp_path))
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["calls"] == ["setup"], got
    out = got["out"]
    assert out["status"] == "setup_failed", out
    assert out["reason"].startswith("the Django test environment could not be set up: RuntimeError: no test environment"), out
    r = diff.compare_one(diff.Target("shop/views.py", "GET /", "route", [], "h"), [], out, out, out, True)
    assert r.status == diff.UNTESTED and r.reason.startswith("could not run: the Django test environment"), r.reason


def test_28_deleted_view_still_in_urls_is_broken_and_deleted_with_entry_is_different(tmp_path, make_cfg):
    gone = VIEWS.replace('@require_POST\ndef submit(request):\n    return JsonResponse({"ok": True})\n', "")
    cfg, root, base = build(tmp_path, make_cfg, None, {"shop/views.py": gone})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["POST /submit/"]
    assert r.status == diff.BROKEN, r.reason
    urls = edit(URLS, '    path("submit/", views.submit, name="submit"),\n', "")
    cfg, root, base = build(tmp_path / "b", make_cfg, None, {"shop/views.py": gone, "config/urls.py": urls})
    _, results = check(cfg, root, base, "shop/views.py")
    r = results["POST /submit/"]
    assert r.status == diff.DIFFERENT and "404" in r.differences[0]["after"], r.reason


# --------------------------------------------------------------------------------------------------- warm and cost

FN_VIEWS = VIEWS + '''

def debug_flag(n: int):
    from django.conf import settings
    return settings.DEBUG, n


def notify(n: int):
    from django.core.mail import send_mail
    send_mail("s", "b", "a@example.com", ["b@example.com"])
    return n
'''


@pytest.mark.skipif(not hasattr(os, "fork"), reason="warm workers need fork()")
def test_29_warm_baseline_server_and_29b_function_settings(tmp_path, make_cfg):
    from guardlib import config as cfgmod
    from runner import warm
    settings = SETTINGS + 'EMAIL_HOST = "mail.invalid"\n'
    files = {**PROJECT, "config/settings.py": settings, "shop/views.py": FN_VIEWS}
    new = edit(FN_VIEWS, '"label": label(pk)}', '"label": label(pk) + ""}')
    new = edit(new, "    return settings.DEBUG, n\n", "    return settings.DEBUG, n + 0\n")
    new = edit(new, "    return n\n", "    return n + 0\n")
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": new}, behavioral_diff={"mutants": 0, "warm": True})
    py = cfgmod.target_python(cfg)
    cold = make_cfg(root, django_settings="config.settings", behavioral_diff={"mutants": 0, "warm": False})
    targets = engine.targets_for(cfg, "shop/views.py", {"findings": []})
    route = next(t for t in targets if t.qualname == "GET /items/<int:pk>/")
    fns = [t for t in targets if t.qualname in ("debug_flag", "notify")]
    try:
        timings = {}
        results = {}
        for label, c in (("warm1", cfg), ("warm2", cfg), ("cold", cold)):
            started = time.monotonic()
            results[label] = {r.qualname: r for r in diff.run(c, str(base), str(root), targets, harvest={})}
            timings[label] = round(time.monotonic() - started, 3)
        print("check seconds", timings)
        for label in ("warm1", "warm2", "cold"):
            got = results[label]
            assert got["GET /items/<int:pk>/"].status == diff.DONE, (label, got["GET /items/<int:pk>/"].reason)
            assert got["debug_flag"].status == diff.DONE, (label, got["debug_flag"].reason)
            assert got["notify"].status == diff.UNTESTED and "needs the network" in got["notify"].reason, (label, got["notify"].reason)
        ping = warm._send(warm.socket_path(cfg, py, str(base), "baseline"), {"cmd": "ping"}, 2)
        assert {"config.urls", "api.urls"} <= set(ping["warm"]) and ping["django_env"] is False
        # Raw worker results: a forked baseline child imports no URLconf again and sets the test environment up once.
        spec = [{"module": "config.urls", "qualname": route.qualname, "kind": "http", "framework": "django", "app": "",
                 "inputs": route.requests, "handler": route.handler}]
        paths = [str(base)]
        warm_out = diff._run_worker(cfg, py, str(base), paths, spec, 60)[f"config.urls:{route.qualname}"]
        cold_out = diff._run_worker(cold, py, str(base), paths, spec, 60)[f"config.urls:{route.qualname}"]
        assert warm_out["django"] == {"env_setups": 1, "env_teardowns": 1, "urlconf_imported": []}
        assert {"config.urls", "api.urls"} <= set(cold_out["django"]["urlconf_imported"])
        assert warm_out["results"] == cold_out["results"]
        # 29b: functions alone (no route in the check) give the same results warm and cold, in either order.
        for order in (fns, list(reversed(fns)), [route] + fns, fns + [route]):
            for c in (cfg, cold):
                got = {r.qualname: r for r in diff.run(c, str(base), str(root), order, harvest={})}
                assert got["debug_flag"].status == diff.DONE and got["notify"].status == diff.UNTESTED
        from conftest import call
        flag = [{"module": "shop.views", "qualname": "debug_flag", "inputs": [call(1)]}]
        for c in (cfg, cold):
            for functions in (flag, flag + spec, spec + flag):
                out = diff._run_worker(c, py, str(base), paths, functions, 60)
                assert out["shop.views:debug_flag"]["results"][0]["value"]["v"][0]["v"] is True, out["shop.views:debug_flag"]
    finally:
        warm.stop_all(cfg, py, [(str(base), "baseline"), (str(root), "work")])


def test_30_cost_log(tmp_path, make_cfg):
    """Not an assertion on time: cold per-check seconds for test 12's fixture (the warm numbers are in test 29)."""
    same = edit(VIEWS, 'return JsonResponse({"id": pk, "label": label(pk)})', 'out = {"id": pk, "label": label(pk)}\n        return JsonResponse(out)')
    cfg, root, base = build(tmp_path, make_cfg, None, {"shop/views.py": same})
    targets = engine.targets_for(cfg, "shop/views.py", {"findings": []})
    seconds = []
    for _ in range(3):
        started = time.monotonic()
        got = {r.qualname: r for r in diff.run(cfg, str(base), str(root), targets, harvest={})}
        seconds.append(round(time.monotonic() - started, 3))
        assert got["GET /items/<int:pk>/"].status == diff.DONE
    print("cold check seconds", seconds, json.dumps([t.qualname for t in targets]))
