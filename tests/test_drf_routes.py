"""Sprint 7.5b: Django REST framework in route diffing. ViewSet, @action, @api_view and APIView rows in the index;
targets narrowed by DRF's mixins (D6), reached through serializer and permission classes (D7) and class attributes
(D9b, never verified); requests and bodies under the database block; throttles; the static router-registration,
list-include and @action checks.

Each test builds a small generic project (config/, shop/, api/) in tmp_path. The module is skipped when DRF is not
importable in the target interpreter (LG_TEST_TARGET_PY)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from guardlib import checks, engine
from indexer import __main__ as indexer_main
from indexer import db, routes as index_routes
from runner import diff, drf_routers, lg_codec, routes_diff

from conftest import TARGET_PY, write_tree

if subprocess.run([TARGET_PY, "-c", "import django, rest_framework"], capture_output=True).returncode != 0:
    pytest.skip("Django REST framework is not installed in the target interpreter", allow_module_level=True)

SETTINGS = '''
SECRET_KEY = "fixture-not-secret"
DEBUG = True
ALLOWED_HOSTS = ["testserver"]
ROOT_URLCONF = "config.urls"
INSTALLED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "django.contrib.sessions", "rest_framework", "shop"]
MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "db.sqlite3"}}
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
USE_TZ = True
TEMPLATES = []
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
'''

MODELS = '''
from django.db import models


class Tag(models.Model):
    label = models.CharField(max_length=30, unique=True)


class Item(models.Model):
    name = models.CharField(max_length=50)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    tags = models.ManyToManyField(Tag, blank=True)
'''

SERIALIZERS = '''
from rest_framework import serializers

from .models import Item, Tag


class TagSerializer(serializers.ModelSerializer):
    def to_representation(self, instance):
        return super().to_representation(instance)

    class Meta:
        model = Tag
        fields = ["label"]


class ItemSerializer(serializers.ModelSerializer):
    tags = TagSerializer(many=True, required=False)

    def validate_name(self, value):
        if value == "bad":
            raise serializers.ValidationError("bad name")
        return value

    class Meta:
        model = Item
        fields = ["name", "price", "tags"]


class StatsSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    label = serializers.CharField()

    class Meta:
        ref_name = "stats"
'''

PERMISSIONS = '''
from rest_framework.permissions import BasePermission


class IsA(BasePermission):
    def has_permission(self, request, view):
        return True


class IsB(BasePermission):
    def has_permission(self, request, view):
        return True


class IsC(BasePermission):
    def has_permission(self, request, view):
        return False


class PingPermission(BasePermission):
    message = "ping denied"

    def has_permission(self, request, view):
        return request.user.is_authenticated
'''

VIEWS = '''
from rest_framework import viewsets
from rest_framework.decorators import action, api_view
from rest_framework.generics import ListCreateAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from .models import Item, Tag
from .permissions import IsA, IsB, IsC, PingPermission
from .serializers import ItemSerializer, StatsSerializer, TagSerializer

DEFAULT_PERMS = [AllowAny]


class ItemViewSet(viewsets.ModelViewSet):
    queryset = Item.objects.all()
    serializer_class = ItemSerializer
    permission_classes = [(IsA & IsB) | ~IsC]
    extra_label = "items"

    @action(detail=False)
    def stats(self, request):
        return Response(StatsSerializer({"count": 2, "label": self.extra_label}).data)

    @stats.mapping.post
    def reset_stats(self, request):
        return Response({"reset": True})

    @action(detail=True, methods=["post"], url_path="archive-now")
    def archive(self, request, pk=None):
        return Response({"archived": pk})


class TagViewSet(viewsets.ModelViewSet):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer


class PingBase(APIView):
    def get(self, request):
        return Response({"msg": self.greeting})


class PingView(PingBase):
    permission_classes = DEFAULT_PERMS
    greeting = "pong"

    def get(self, request):
        return Response({"msg": self.greeting})

    def post(self, request):
        return Response({"echo": request.data})


class StatsView(APIView):
    serializer_class = StatsSerializer

    def get(self, request):
        return Response(StatsSerializer({"count": 1, "label": "s"}).data)


class GuardedView(APIView):
    authentication_classes = []
    permission_classes = [PingPermission]

    def get(self, request):
        return Response({"ok": True})


class GuardedDefaultView(APIView):
    permission_classes = [PingPermission]

    def get(self, request):
        return Response({"ok": True})


class TwoPerMinute(AnonRateThrottle):
    rate = "2/min"


class ThrottledView(APIView):
    throttle_classes = [TwoPerMinute]

    def get(self, request):
        return Response({"ok": True})


@api_view(["GET", "POST"])
def echo(request):
    return Response({"method": request.method})


@api_view()
def ping2(request):
    return Response({"ping": 2})


class ItemList(ListCreateAPIView):
    queryset = Item.objects.all()
    serializer_class = ItemSerializer
'''

API_URLS = '''
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from shop.views import (GuardedDefaultView, GuardedView, ItemList, ItemViewSet, PingView, StatsView, TagViewSet,
                        ThrottledView, echo, ping2)

router = DefaultRouter()
router.register("items", ItemViewSet, basename="item")
router.register("tags", TagViewSet, basename="tag")

urlpatterns = [
    path("", include(router.urls)),
    path("ping/", PingView.as_view()),
    path("guarded/", GuardedView.as_view()),
    path("stats/", StatsView.as_view()),
    path("guarded-default/", GuardedDefaultView.as_view()),
    path("throttled/", ThrottledView.as_view()),
    path("echo/", echo),
    path("ping2/", ping2),
    path("list/", ItemList.as_view()),
]
'''

ROOT_URLS = '''
from django.urls import include, path

urlpatterns = [
    path("api/", include("api.urls")),
]
'''

TESTS = '''
def test_items(client):
    client.post("/api/items/", {"name": "bad"}, format="json")
    client.post("/api/items/", {"name": "x"}, format="json")
    client.post("/api/items/", {"name": "x", "price": "1.00"}, format="json")
    client.post("/api/tags/", {"label": "x"}, format="json")
'''

PROJECT = {"config/__init__.py": "", "config/settings.py": SETTINGS, "config/urls.py": ROOT_URLS, "shop/__init__.py": "",
           "shop/models.py": MODELS, "shop/serializers.py": SERIALIZERS, "shop/permissions.py": PERMISSIONS,
           "shop/views.py": VIEWS, "shop/tests.py": TESTS, "api/__init__.py": "", "api/urls.py": API_URLS}


def _git(root):
    (root / ".gitignore").write_text(".legacyguard/\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def build(tmp_path, make_cfg, files=None, new_files=None, **cfg_extra):
    """The project with the index and baseline_routes of the baseline (as SessionStart builds them), then the edit."""
    files = dict(PROJECT if files is None else files)
    root = write_tree(tmp_path / "proj", files)
    cfg = make_cfg(root, django_settings="config.settings", **{"behavioral_diff": {"mutants": 0}, **cfg_extra})
    base = write_tree(cfg.state_dir / "baseline", files)
    _git(root)
    indexer_main.refresh(cfg)
    conn = db.connect(cfg.root)
    try:
        index_routes.snapshot_baseline(conn)
        conn.commit()
    finally:
        conn.close()
    for rel, text in (new_files or {}).items():
        if text is None:
            (root / rel).unlink()
        else:
            write_tree(root, {rel: text})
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


def by_route(cfg, table="routes"):
    return {(r.method, r.path): r for r in rows(cfg, table)}


def edit(src: str, old: str, new: str) -> str:
    assert old in src, old
    return src.replace(old, new, 1)


def targets(cfg, rel):
    skipped: list = []
    got = engine.targets_for(cfg, rel, {"findings": []}, skipped=skipped)
    return got, skipped


def check(cfg, root, base, rel):
    got, _ = targets(cfg, rel)
    results = diff.run(cfg, str(base), str(root), got, harvest={}) if got else []
    return got, {r.qualname: r for r in results}


def route_names(ts):
    return [t.qualname for t in ts if t.kind == "route"]


def breaks(cfg, rel, before, after, notes=None):
    return checks.run_checks(cfg, rel, before, after, {}, notes=notes)


# ------------------------------------------------------------------------------------------------------------ index

def test_t1_viewset_rows(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    got = by_route(cfg)
    for base, vs, name in (("/api/items/", "ItemViewSet", "item"), ("/api/tags/", "TagViewSet", "tag")):
        lst, create = got[("GET", base)], got[("POST", base)]
        assert (lst.method_source, lst.drf["kind"], lst.drf["action"], lst.drf["basename"]) == ("viewset", "viewset", "list", name)
        assert lst.qualname == "ListModelMixin.list" and "rest_framework" in lst.file
        assert create.drf["action"] == "create" and create.drf["detail"] is False
        assert lst.view_class == vs and ["shop/views.py", vs] in lst.view_mro
        assert lst.list_include == {"route": "", "ordinal": 0} and lst.urlconf_file == "api/urls.py"
        detail = base + "<pk>/"
        assert {m for m, p in got if p == detail} == {"GET", "PUT", "PATCH", "DELETE"}
        assert got[("PATCH", detail)].drf["action"] == "partial_update" and got[("GET", detail)].drf["detail"] is True
    assert not any(".json" in p or "format" in p for _, p in got)
    assert int(meta(cfg, "drf_suffix_rows")) > 0
    root = got[("GET", "/api/")]
    assert root.view_class == "APIRootView" and root.drf["kind"] == "apiview"
    assert json.loads(meta(cfg, "route_notes")) == []
    assert meta(cfg, "drf_version") == "3.18.3"
    # D7 refs: serializer (and TagSerializer through `tags = TagSerializer(many=True)`), the permission holder's classes
    refs = {(f, q) for f, q, _ in got[("GET", "/api/items/")].drf["refs"]}
    assert {("shop/serializers.py", "ItemSerializer"), ("shop/serializers.py", "TagSerializer"),
            ("shop/permissions.py", "IsA"), ("shop/permissions.py", "IsB"), ("shop/permissions.py", "IsC")} <= refs


def test_t2_action_rows(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    got = by_route(cfg)
    stats, reset = got[("GET", "/api/items/stats/")], got[("POST", "/api/items/stats/")]
    assert (stats.qualname, stats.file, stats.drf["action"], stats.drf["detail"]) == ("ItemViewSet.stats", "shop/views.py", "stats", False)
    assert (reset.qualname, reset.drf["action"]) == ("ItemViewSet.reset_stats", "reset_stats")
    archive = got[("POST", "/api/items/<pk>/archive-now/")]
    assert archive.qualname == "ItemViewSet.archive" and archive.drf["detail"] is True
    assert ("GET", "/api/items/<pk>/archive-now/") not in got


ROUTER_SHAPES = '''
from django.urls import include, path
from rest_framework.routers import SimpleRouter

from shop.views import ItemViewSet, TagViewSet

flat = SimpleRouter(trailing_slash=False)
flat.register("items", ItemViewSet, basename="item")
paths = SimpleRouter(use_regex_path=False)
paths.register("tags", TagViewSet, basename="tag")
rooted = SimpleRouter()
rooted.register("", ItemViewSet, basename="item-root")

urlpatterns = [
    path("flat/", include(flat.urls)),
    path("paths/", include(paths.urls)),
    path("root/", include(rooted.urls)),
]
'''


def test_t3_router_shapes(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg, {**PROJECT, "api/urls.py": ROUTER_SHAPES})
    got = by_route(cfg)
    assert got[("GET", "/api/flat/items")].own_pattern == "^items$"
    assert ("GET", "/api/flat/items/<pk>") in got
    tags = got[("GET", "/api/paths/tags/<str:pk>/")]
    assert tags.own_pattern == "tags/<str:pk>/" and tags.converters["pk"]["kind"] == "str"
    assert got[("GET", "/api/root/")].own_pattern == "^$"
    assert got[("GET", "/api/root/<pk>/")].own_pattern == "^(?P<pk>[^/.]+)/$"
    assert got[("GET", "/api/root/stats/")].own_pattern == "^stats/$"
    assert {r.list_include["ordinal"] for r in rows(cfg)} == {0, 1, 2}


def test_t4_apiview_and_generic_rows(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    got = by_route(cfg)
    ping = got[("GET", "/api/ping/")]
    assert ping.drf["kind"] == "apiview" and ping.drf["action"] == "" and ping.qualname == "PingView.get"
    assert ping.method_source == "class" and ping.list_include == {}
    lst, create = got[("GET", "/api/list/")], got[("POST", "/api/list/")]
    assert (lst.drf["action"], create.drf["action"]) == ("list", "create")
    assert lst.qualname == "ListCreateAPIView.get" and ["shop/views.py", "ItemList"] in lst.view_mro


def _rows_with_seed(tmp_path, make_cfg, seed):
    old = os.environ.get("PYTHONHASHSEED")
    os.environ["PYTHONHASHSEED"] = seed
    try:
        cfg, _, _ = build(tmp_path / f"s{seed}", make_cfg)
        return [(r.method, r.path, r.qualname, r.file, r.view_class) for r in rows(cfg) if r.path in ("/api/echo/", "/api/ping2/")]
    finally:
        if old is None:
            os.environ.pop("PYTHONHASHSEED", None)
        else:
            os.environ["PYTHONHASHSEED"] = old


def test_t5_api_view_rows_and_target(tmp_path, make_cfg):
    a = _rows_with_seed(tmp_path, make_cfg, "0")
    b = _rows_with_seed(tmp_path, make_cfg, "1")
    assert a == b == [("GET", "/api/echo/", "echo", "shop/views.py", "echo"), ("POST", "/api/echo/", "echo", "shop/views.py", "echo"),
                      ("GET", "/api/ping2/", "ping2", "shop/views.py", "ping2")]
    cfg, _, _ = build(tmp_path / "t", make_cfg)
    got = by_route(cfg)
    assert got[("GET", "/api/echo/")].view_mro == [] and got[("GET", "/api/echo/")].method_source == "api_view"
    assert not any(r.view_class == "WrappedAPIView" or "decorators" in r.qualname for r in rows(cfg))
    write_tree(Path(cfg.root), {"shop/views.py": edit(VIEWS, 'return Response({"ping": 2})', 'return Response({"ping": 3})')})
    ts, _ = targets(cfg, "shop/views.py")
    assert route_names(ts) == ["GET /api/ping2/"]


def test_t6_unreadable_and_version_meta(tmp_path, make_cfg):
    views = VIEWS + '''

def viewset_like(request):
    return Response({})


viewset_like.actions = {"get": "list"}
'''
    urls = edit(API_URLS, '    path("ping/"', '    path("vs/", viewset_like),\n    path("ping/"')
    urls = edit(urls, "ThrottledView, echo, ping2)", "ThrottledView, echo, ping2, viewset_like)")
    root = write_tree(tmp_path / "proj", {**PROJECT, "shop/views.py": views, "api/urls.py": urls})
    cfg = make_cfg(root, django_settings="config.settings")
    _git(root)
    report = indexer_main.refresh(cfg)
    assert report["routes"]["notes"] == ["1 DRF-style routes could not be read"]
    assert "/api/vs/" not in {r.path for r in rows(cfg)}
    assert meta(cfg, "drf_version") == "3.18.3"


def test_t7_upgrade_rebuilds_once_and_adds_columns(tmp_path, make_cfg):
    import sqlite3
    path = tmp_path / "old" / ".legacyguard" / "index.db"
    path.parent.mkdir(parents=True)
    old = sqlite3.connect(path)
    cols = ", ".join(f"{c} TEXT" for c in ("method", "path", "handler_qualname", "handler_file", "source") + db.ROUTE_COLUMNS[:-2])
    for t in ("routes", "baseline_routes"):
        old.execute(f"CREATE TABLE {t}({cols})")
    old.commit()
    old.close()
    conn = db.connect(str(tmp_path / "old"))
    try:
        for t in ("routes", "baseline_routes"):
            have = {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}
            assert {"drf", "list_include"} <= have
    finally:
        conn.close()
    cfg, _, _ = build(tmp_path, make_cfg)
    conn = db.connect(cfg.root)
    conn.execute("UPDATE meta SET value = '7.5' WHERE key = 'routes_version'")
    conn.execute("UPDATE routes SET drf = ''")
    conn.commit()
    conn.close()
    report = indexer_main.refresh(cfg)
    assert "routes" in report and by_route(cfg)[("GET", "/api/items/")].drf["kind"] == "viewset"
    assert "routes" not in indexer_main.refresh(cfg)
    assert meta(cfg, "routes_version") == index_routes.ROUTES_VERSION == "7.5b"


# ---------------------------------------------------------------------------------------------------------- targets

T8_VIEWS = edit(VIEWS, '''    extra_label = "items"
''', '''    extra_label = "items"

    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.save()

    def get_queryset(self):
        return super().get_queryset()
''')


def test_t8_drf_hook_targets(tmp_path, make_cfg):
    files = {**PROJECT, "shop/views.py": T8_VIEWS}
    cases = [("return super().list(request, *args, **kwargs)", "return super().list(request, *args, **kwargs)  or None",
              ["GET /api/items/"]),
             ("        serializer.save()\n", "        serializer.save()\n        return None\n", ["POST /api/items/"]),
             ("return super().update(request, *args, **kwargs)", "return super().update(request, *args, **kwargs) or None",
              ["PATCH /api/items/<pk>/", "PUT /api/items/<pk>/"])]
    for i, (old, new, want) in enumerate(cases):
        cfg, _, _ = build(tmp_path / str(i), make_cfg, files, {"shop/views.py": edit(T8_VIEWS, old, new)})
        ts, _ = targets(cfg, "shop/views.py")
        assert sorted(route_names(ts)) == sorted(want), (old, route_names(ts))
    cfg, _, _ = build(tmp_path / "q", make_cfg, files,
                      {"shop/views.py": edit(T8_VIEWS, "return super().get_queryset()", "return super().get_queryset().all()")})
    ts, skipped = targets(cfg, "shop/views.py")
    # the 4 slots in the 4.2.5 order (targets_for then sorts routes by name)
    assert sorted(route_names(ts)) == sorted(["POST /api/items/", "POST /api/items/stats/", "GET /api/items/", "GET /api/items/stats/"])
    over = [s for s in skipped if s.get("kind") == "route"]
    assert over and all("routes per edited function" in s["reason"] for s in over)
    assert "DELETE /api/items/<pk>/" in {s["qualname"] for s in over}


def test_t9a_serializer_validator_reaches_post_rows(tmp_path, make_cfg):
    cfg, root, base = build(tmp_path, make_cfg, new_files={
        "shop/serializers.py": edit(SERIALIZERS, 'ValidationError("bad name")', 'ValidationError("bad item name")')})
    ts, res = check(cfg, root, base, "shop/serializers.py")
    names = route_names(ts)
    # the ItemViewSet and ItemList POST rows first (4.2.5), then one GET in the last slot
    assert sorted(names) == sorted(["POST /api/items/", "POST /api/items/stats/", "POST /api/list/", "GET /api/items/"])
    r = res["POST /api/items/"]
    assert r.status == diff.DIFFERENT, (r.status, r.reason)
    assert any("bad item name" in json.dumps(d["after"]) or "bad item name" in str(d["after"]) for d in r.differences)


def test_t9bc_nested_serializer_and_permission_holders(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path / "b", make_cfg, new_files={
        "shop/serializers.py": edit(SERIALIZERS, "return super().to_representation(instance)",
                                    "return dict(super().to_representation(instance))")})
    names = route_names(targets(cfg, "shop/serializers.py")[0])
    assert any(n.startswith(("GET /api/items/", "POST /api/items/")) for n in names)
    assert any("/api/tags/" in n for n in names)
    for i, cls in enumerate(("IsB", "IsC")):
        text = PERMISSIONS
        old = f"class {cls}(BasePermission):\n    def has_permission(self, request, view):\n        return "
        new = f"class {cls}(BasePermission):\n    def has_permission(self, request, view):\n        x = 1\n        return "
        cfg, _, _ = build(tmp_path / f"c{i}", make_cfg, new_files={"shop/permissions.py": edit(text, old, new)})
        names = route_names(targets(cfg, "shop/permissions.py")[0])
        assert names and all("/api/items/" in n for n in names), (cls, names)


def _result(cfg, root, base, rel, name):
    ts, res = check(cfg, root, base, rel)
    assert name in res, (name, route_names(ts), list(res))
    return [t for t in ts if t.qualname == name][0], res[name]


def test_t10a_meta_attribute_never_verified(tmp_path, make_cfg):
    cfg, root, base = build(tmp_path, make_cfg, new_files={
        "shop/serializers.py": edit(SERIALIZERS, 'ref_name = "stats"', 'ref_name = "stats2"')})
    t, r = _result(cfg, root, base, "shop/serializers.py", "GET /api/stats/")
    assert t.route_basis == "class attribute"
    assert r.status == diff.UNTESTED and r.reason.startswith(diff.CLASS_ATTR_REASON), (r.status, r.reason)


def test_t10b_constant_read_by_class_attribute(tmp_path, make_cfg):
    cfg, root, base = build(tmp_path, make_cfg, new_files={
        "shop/views.py": edit(VIEWS, "DEFAULT_PERMS = [AllowAny]", "DEFAULT_PERMS = [AllowAny, IsA]")})
    ts, res = check(cfg, root, base, "shop/views.py")
    assert {"GET /api/ping/", "POST /api/ping/"} <= set(route_names(ts))
    for name in ("GET /api/ping/", "POST /api/ping/"):
        assert res[name].status == diff.UNTESTED and res[name].reason.startswith(diff.CLASS_ATTR_REASON), res[name].reason


def test_t10c_attribute_plus_method_edit_is_never_verified(tmp_path, make_cfg):
    after = edit(VIEWS, "    permission_classes = DEFAULT_PERMS\n", "    permission_classes = [AllowAny]\n")
    after = edit(after, '''    greeting = "pong"

    def get(self, request):
        return Response({"msg": self.greeting})''', '''    greeting = "pong"

    def get(self, request):
        msg = self.greeting
        return Response({"msg": msg})''')
    cfg, root, base = build(tmp_path, make_cfg, new_files={"shop/views.py": after})
    t, r = _result(cfg, root, base, "shop/views.py", "GET /api/ping/")
    assert t.route_basis == "class attribute" and "class attributes of `PingView`" in t.route_note
    assert r.statements_total and r.statements_reached == r.statements_total
    assert r.status == diff.UNTESTED and r.reason.startswith(diff.CLASS_ATTR_REASON), (r.status, r.reason)


def test_t10d_class_attribute_target_can_be_different(tmp_path, make_cfg):
    cfg, root, base = build(tmp_path, make_cfg, new_files={
        "shop/views.py": edit(VIEWS, 'extra_label = "items"', 'extra_label = "things"')})
    _, r = _result(cfg, root, base, "shop/views.py", "GET /api/items/stats/")
    assert r.status == diff.DIFFERENT, (r.status, r.reason)


PLAIN_CBV = '''

from django.views.generic import TemplateView


class AboutView(TemplateView):
    template_name = "about.html"
'''


def test_t10e_plain_django_cbv_attribute(tmp_path, make_cfg):
    views = VIEWS + PLAIN_CBV
    urls = edit(API_URLS, '    path("ping/"', '    path("about/", AboutView.as_view()),\n    path("ping/"')
    urls = edit(urls, "from shop.views import (", "from shop.views import (AboutView, ")
    files = {**PROJECT, "shop/views.py": views, "api/urls.py": urls}
    cfg, _, _ = build(tmp_path, make_cfg, files, {"shop/views.py": edit(views, '"about.html"', '"about2.html"')})
    ts, _ = targets(cfg, "shop/views.py")
    about = [t for t in ts if t.qualname == "GET /api/about/"]
    assert about and about[0].route_basis == "class attribute"


def test_t10f_method_only_and_docstring_only(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path / "m", make_cfg, new_files={
        "shop/views.py": edit(VIEWS, 'return Response({"ok": True})\n\n\nclass GuardedDefaultView',
                              'return Response({"ok": 1})\n\n\nclass GuardedDefaultView')})
    ts, _ = targets(cfg, "shop/views.py")
    assert route_names(ts) == ["GET /api/guarded/"] and not any(t.route_basis for t in ts)
    cfg, _, _ = build(tmp_path / "d", make_cfg, new_files={
        "shop/views.py": edit(VIEWS, "class StatsView(APIView):\n", 'class StatsView(APIView):\n    """Stats."""\n\n')})
    assert targets(cfg, "shop/views.py")[0] == []


def test_t10g_fifth_row_of_a_class_is_skipped(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg, new_files={
        "shop/views.py": edit(VIEWS, "    queryset = Item.objects.all()\n    serializer_class = ItemSerializer\n    permission_classes",
                              "    queryset = Item.objects.all()\n    serializer_class = ItemSerializer\n    page_note = 1\n    permission_classes")})
    ts, skipped = targets(cfg, "shop/views.py")
    attr = [t for t in ts if t.route_basis == "class attribute"]
    assert len(attr) == 4
    over = [s for s in skipped if s.get("kind") == "route" and "per edited class" in s["reason"]]
    assert over and all(s["file"] == "shop/views.py" for s in over)


def test_t10h_deleted_handler_merged_with_attribute_is_never_verified(tmp_path, make_cfg):
    after = edit(VIEWS, '''    permission_classes = DEFAULT_PERMS
    greeting = "pong"

    def get(self, request):
        return Response({"msg": self.greeting})

''', '''    permission_classes = [AllowAny]
    greeting = "pong"

''')
    cfg, root, base = build(tmp_path, make_cfg, new_files={"shop/views.py": after})
    t, r = _result(cfg, root, base, "shop/views.py", "GET /api/ping/")
    assert t.old_handler and not t.handler and t.route_basis == "class attribute"
    assert r.status == diff.UNTESTED and r.reason.startswith(diff.CLASS_ATTR_REASON), (r.status, r.reason)
    assert r.statements_reached   # the old handler ran: without the basis this would have passed


def test_t10i_hash_follows_the_attribute(tmp_path, make_cfg):
    hashes = []
    for i, label in enumerate(("things", "stuff")):
        cfg, _, _ = build(tmp_path / str(i), make_cfg, new_files={
            "shop/views.py": edit(VIEWS, 'extra_label = "items"', f'extra_label = "{label}"')})
        ts, _ = targets(cfg, "shop/views.py")
        hashes.append({t.qualname: t.code_hash for t in ts}["GET /api/items/stats/"])
    assert hashes[0] != hashes[1]


# --------------------------------------------------------------------------------------------------------- requests

def _decoded(item):
    return {a["name"]: lg_codec.decode(a["value"]) for a in item["args"]}


def test_t11_format_json_literal_becomes_a_json_body(tmp_path, make_cfg):
    cfg, root, _ = build(tmp_path, make_cfg)
    row = by_route(cfg)[("POST", "/api/items/")]
    items = routes_diff.requests_for(str(root), "POST", row.path, [], row)
    bodies = [_decoded(i).get("json") for i in items if i["source"] == "tests"]
    assert {"name": "bad"} in bodies and {"name": "x", "price": "1.00"} in bodies
    generated = [_decoded(i) for i in items if i["source"] == "generated"]
    assert generated == [{"method": "POST", "path": "/api/items/"}]   # the bodyless POST only (D8)


def test_t12_bodies_and_the_database(tmp_path, make_cfg):
    cfg, root, base = build(tmp_path, make_cfg, new_files={
        "shop/serializers.py": edit(SERIALIZERS, 'ValidationError("bad name")', 'ValidationError("bad item name")')})
    ts, _ = targets(cfg, "shop/serializers.py")
    t = next(t for t in ts if t.qualname == "POST /api/items/")
    want = [None, {"name": "x"}, {"name": "x", "price": "1.00"}]
    t.requests = [routes_diff._item("POST", "/api/items/", "tests", body) for body in want]
    res = diff.run(cfg, str(base), str(root), [t], harvest={})
    r = res[0]
    assert r.status == diff.UNTESTED and "database" in r.reason, (r.status, r.reason)
    outs = _worker_outcomes(cfg, root, t)
    # (a) bodyless: 400 with both required fields, no block; (b) name only: 400 price missing; (c) full body: blocked
    a, b, c = outs
    assert a["status"] == 400 and set(a["body"]) == {"name", "price"} and not a["blocked"]
    assert b["status"] == 400 and set(b["body"]) == {"price"} and not b["blocked"]
    assert c["blocked"] == ["database"]
    tag_t = differ_route(cfg, "POST /api/tags/", [{"label": "x"}])
    (d,) = _worker_outcomes(cfg, root, tag_t)
    assert d["blocked"] == ["database"]   # (d) UniqueValidator queries in the field loop
    get_t = differ_route(cfg, "GET /api/items/", [None])
    (e,) = _worker_outcomes(cfg, root, get_t)
    assert e["blocked"] == ["database"]


def differ_route(cfg, name, bodies):
    method, path = name.split(" ", 1)
    t = diff.Target("shop/views.py", name, "route", [], "h", handler={})
    t.requests = [routes_diff._item(method, path, "tests", body) for body in bodies]
    return t


def _run_route(cfg, root, t):
    key = f"config.urls:{t.qualname}"
    spec = [{"module": "config.urls", "qualname": t.qualname, "kind": "http", "framework": "django", "app": "",
             "inputs": t.requests}]
    return diff._run_worker(cfg, TARGET_PY, str(root), [str(root)], spec, 60)[key]


def _worker_outcomes(cfg, root, t):
    """The worker's raw outcome per request of one route target, run on the given tree."""
    out = []
    for o in _run_route(cfg, root, t)["results"]:
        v = lg_codec.decode(o["value"]) if o.get("outcome") == "return" else None
        out.append({"status": (v or {}).get("status"), "body": (v or {}).get("body"),
                    "blocked": sorted(set(o.get("blocked_kinds") or [])), "raw": o})
    return out


def test_t12f_action_edit_verifies_or_differs(tmp_path, make_cfg):
    same = edit(VIEWS, 'return Response(StatsSerializer({"count": 2, "label": self.extra_label}).data)',
                'data = StatsSerializer({"count": 2, "label": self.extra_label}).data\n        return Response(data)')
    cfg, root, base = build(tmp_path / "s", make_cfg, new_files={"shop/views.py": same})
    _, r = _result(cfg, root, base, "shop/views.py", "GET /api/items/stats/")
    assert r.status == diff.DONE, (r.status, r.reason)
    other = edit(VIEWS, '{"count": 2, "label": self.extra_label}', '{"count": 3, "label": self.extra_label}')
    cfg, root, base = build(tmp_path / "d", make_cfg, new_files={"shop/views.py": other})
    _, r = _result(cfg, root, base, "shop/views.py", "GET /api/items/stats/")
    assert r.status == diff.DIFFERENT, (r.status, r.reason)


def test_t13_permissions(tmp_path, make_cfg):
    cfg, root, base = build(tmp_path / "a", make_cfg, new_files={
        "shop/views.py": edit(VIEWS, 'return Response({"ok": True})\n\n\nclass GuardedDefaultView',
                              'return Response({"ok": 1})\n\n\nclass GuardedDefaultView')})
    _, r = _result(cfg, root, base, "shop/views.py", "GET /api/guarded/")
    assert r.status == diff.UNTESTED and "answered 403 before the handler ran" in r.reason, r.reason
    cfg, root, base = build(tmp_path / "b", make_cfg, new_files={
        "shop/permissions.py": edit(PERMISSIONS, '"ping denied"', '"no ping"')})
    ts, res = check(cfg, root, base, "shop/permissions.py")
    assert res["GET /api/guarded/"].status == diff.DIFFERENT, res["GET /api/guarded/"].reason
    d = res["GET /api/guarded-default/"]
    assert d.status == diff.UNTESTED and "answered 403 before the handler ran" in d.reason, d.reason


def test_t14_routed_and_new_action(tmp_path, make_cfg):
    plain = edit(VIEWS, "    @stats.mapping.post", "    def fresh(self, request, pk=None):\n        return Response({\"fresh\": pk})\n\n"
                 "    @stats.mapping.post")
    cfg, root, base = build(tmp_path, make_cfg, {**PROJECT, "shop/views.py": plain})
    t = differ_route(cfg, "DELETE /api/items/stats/", [None])
    t.requests.append(routes_diff._item("OPTIONS", "/api/items/", "tests"))
    assert _run_route(cfg, root, t)["routed"] == [False, True]
    # @action added to an existing method, after a session re-index on the edited tree: "the route is new in this edit".
    # A detail action: a list-level `items/fresh/` is matched by the old tree's detail route (pk "fresh"), which answers
    # 404 itself (routed True), so that one reads different, correctly.
    write_tree(root, {"shop/views.py": edit(plain, "    def fresh", "    @action(detail=True)\n    def fresh")})
    indexer_main.refresh(cfg)
    assert ("GET", "/api/items/<pk>/fresh/") in by_route(cfg)
    _, r = _result(cfg, root, base, "shop/views.py", "GET /api/items/<pk>/fresh/")
    assert r.status == diff.UNTESTED and "new in this edit" in r.reason, (r.reason, r.differences[:2], r.status_counts)


CUSTOM_THROTTLE = '''


class Threshold(AnonRateThrottle):
    def allow_request(self, request, view):
        self.key = "fixed"
        self.history = self.cache.get(self.key, [])
        if len(self.history) >= 2:
            return False
        self.history.insert(0, 1)
        self.cache.set(self.key, self.history, 60)
        return True


class CountedView(APIView):
    throttle_classes = [Threshold]

    def get(self, request):
        return Response({"ok": True})
'''


@pytest.mark.parametrize("warm", [False, True])
def test_t15a_throttle_is_deterministic(tmp_path, make_cfg, warm):
    """D9 (a): requests 3-4 answer 429 in every tree, both old runs agree and the 429 text is equal; warm and cold
    give the same result (the timer is DRF's own `time.time`, frozen in both)."""
    from guardlib import config as cfgmod
    from runner import warm as warm_mod
    if warm and not hasattr(os, "fork"):
        pytest.skip("warm workers need fork")
    cfg, root, base = build(tmp_path, make_cfg, new_files={
        "shop/views.py": edit(VIEWS, '        return Response({"ok": True})\n\n\n@api_view',
                              '        ok = True\n        return Response({"ok": ok})\n\n\n@api_view')},
        behavioral_diff={"mutants": 0, "warm": warm})
    try:
        ts, _ = targets(cfg, "shop/views.py")
        t = next(t for t in ts if t.qualname == "GET /api/throttled/")
        t.requests = [routes_diff._item("GET", "/api/throttled/", "tests", params={"n": str(i)}) for i in range(4)]
        (r,) = diff.run(cfg, str(base), str(root), [t], harvest={})
        assert r.dropped_nondeterministic == 0 and r.status == diff.DONE, (r.status, r.reason)
        assert r.status_counts == {"200": 2, "429": 2}
        if warm:
            path = warm_mod.socket_path(cfg, cfgmod.target_python(cfg), str(base), "baseline")
            assert warm_mod._send(path, {"cmd": "ping"}, 2)["runs"] >= 2   # both old runs went through the warm server
    finally:
        if warm:
            warm_mod.stop_all(cfg, cfgmod.target_python(cfg), [(str(base), "baseline"), (str(root), "work")])


def test_t15b_throttle_edit_is_different(tmp_path, make_cfg):
    views = VIEWS + CUSTOM_THROTTLE
    urls = edit(API_URLS, '    path("ping/"', '    path("counted/", CountedView.as_view()),\n    path("ping/"')
    urls = edit(urls, "from shop.views import (", "from shop.views import (CountedView, ")
    files = {**PROJECT, "shop/views.py": views, "api/urls.py": urls}
    cfg, root, base = build(tmp_path, make_cfg, files, {"shop/views.py": edit(views, "len(self.history) >= 2", "len(self.history) >= 3")})
    ts, _ = targets(cfg, "shop/views.py")
    t = next(t for t in ts if t.qualname == "GET /api/counted/")
    t.requests = [routes_diff._item("GET", "/api/counted/", "tests", params={"n": str(i)}) for i in range(4)]
    (r,) = diff.run(cfg, str(base), str(root), [t], harvest={})
    assert r.status == diff.DIFFERENT, (r.status, r.reason)
    assert [d["call"] for d in r.differences] == ['GET /api/counted/ params={"n": "2"}']   # request 3 only


# ------------------------------------------------------------------------------------------------- static: routers

def _items(bs):
    return sorted(b.item for b in bs)


ITEM_ROWS = ["route:django DELETE /api/items/<pk>/", "route:django GET /api/items/", "route:django GET /api/items/<pk>/",
             "route:django GET /api/items/stats/", "route:django PATCH /api/items/<pk>/", "route:django POST /api/items/",
             "route:django POST /api/items/<pk>/archive-now/", "route:django POST /api/items/stats/",
             "route:django PUT /api/items/<pk>/"]


def test_t16a_registration_removed_renamed_swapped_and_trailing_slash(tmp_path, make_cfg):
    cfg, root, _ = build(tmp_path, make_cfg)
    gone = edit(API_URLS, 'router.register("items", ItemViewSet, basename="item")\n', "")
    assert _items(breaks(cfg, "api/urls.py", API_URLS, gone)) == ITEM_ROWS
    renamed = edit(API_URLS, 'router.register("items"', 'router.register("goods"')
    assert _items(breaks(cfg, "api/urls.py", API_URLS, renamed)) == ITEM_ROWS
    write_tree(root, {"api/urls.py": renamed})
    ts, _ = targets(cfg, "api/urls.py")
    assert ts and all("/api/items/" in t.qualname for t in ts) and len(ts) <= engine.MAX_URLCONF_ROUTES
    swapped = edit(API_URLS, 'router.register("items", ItemViewSet', 'router.register("items", TagViewSet')
    assert breaks(cfg, "api/urls.py", API_URLS, swapped) == []
    write_tree(root, {"api/urls.py": swapped})
    ts, _ = targets(cfg, "api/urls.py")
    assert ts and all("now routes it to `TagViewSet`" in t.route_note for t in ts)
    flat = edit(API_URLS, "router = DefaultRouter()", "router = DefaultRouter(trailing_slash=False)")
    got = _items(breaks(cfg, "api/urls.py", API_URLS, flat))
    assert set(ITEM_ROWS) <= set(got) and "route:django GET /api/tags/" in got
    simple = edit(edit(API_URLS, "router = DefaultRouter()", "router = SimpleRouter()"),
                  "import DefaultRouter", "import DefaultRouter, SimpleRouter")
    assert _items(breaks(cfg, "api/urls.py", API_URLS, simple)) == ["route:django GET /api/"]


def test_t16b_unreadable_registrations(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    loop = edit(API_URLS, 'router.register("tags", TagViewSet, basename="tag")\n',
                'for p, v in [("tags", TagViewSet)]:\n    router.register(p, v, basename=p)\n')
    notes: list = []
    assert breaks(cfg, "api/urls.py", API_URLS, edit(loop, 'router.register("items", ItemViewSet, basename="item")\n', ""), notes) == []
    assert [k for k, _ in notes] == ["drf-router-unread"]
    routers_only = 'from rest_framework.routers import DefaultRouter\nfrom shop.views import ItemViewSet\n' \
                   'router = DefaultRouter()\nrouter.register("items", ItemViewSet, basename="item")\n'
    assert drf_routers.read(routers_only, "api.routers").regs[0].prefix == "items"
    # a file without urlpatterns still runs the router check (no rows reach it here: one caveat break)
    got = breaks(cfg, "api/routers.py", routers_only, routers_only.replace('router.register("items", ItemViewSet, basename="item")\n', ""))
    assert _items(got) == ["route:django GET /items/"] and checks.DJANGO_NO_ROWS in got[0].subject


V_URLS = '''
from django.urls import include, path
from rest_framework.routers import SimpleRouter

from shop.views import ItemViewSet

router = SimpleRouter()
router.register("items", ItemViewSet, basename="item-{v}")

urlpatterns = [path("", include(router.urls))]
'''
V_ROOT = '''
from django.urls import include, path

urlpatterns = [
    path("api/", include("api.urls")),
    path("api/v1/", include("v1.urls")),
    path("api/", include("mid.urls")),
]
'''
MID = '''
from django.urls import include, path

urlpatterns = [path("v2/", include("v2.urls"))]
'''


def test_t16c_two_routers_in_two_urlconfs(tmp_path, make_cfg):
    files = {**PROJECT, "config/urls.py": V_ROOT, "v1/__init__.py": "", "v1/urls.py": V_URLS.format(v="v1"),
             "v2/__init__.py": "", "v2/urls.py": V_URLS.format(v="v2"), "mid/__init__.py": "", "mid/urls.py": MID}
    cfg, _, _ = build(tmp_path, make_cfg, files)
    before = V_URLS.format(v="v1")
    got = _items(breaks(cfg, "v1/urls.py", before, edit(before, 'router.register("items", ItemViewSet, basename="item-v1")\n', "")))
    assert got and all(i.split(" ", 2)[2].startswith("/api/v1/items/") for i in got)
    assert "route:django GET /api/v1/items/" in got


def test_t16d_empty_prefix(tmp_path, make_cfg):
    urls = edit(API_URLS, 'router.register("tags"', 'router.register("", ItemViewSet, basename="item-root")\nrouter.register("tags"')
    cfg, _, _ = build(tmp_path, make_cfg, {**PROJECT, "api/urls.py": urls})
    got = _items(breaks(cfg, "api/urls.py", urls, edit(urls, 'router.register("", ItemViewSet, basename="item-root")\n', "")))
    paths = {i.split(" ", 2)[2] for i in got}
    assert {"/api/", "/api/<pk>/", "/api/stats/"} <= paths, got
    assert not any(p.startswith("/api/items/") or p.startswith("/api/tags/") for p in paths)


IMPORTED = '''
from api.urls import router
from shop.views import TagViewSet

router.register("extra", TagViewSet, basename="extra")
'''


def test_t16e_imported_router(tmp_path, make_cfg):
    urls = edit(API_URLS, "from rest_framework.routers import DefaultRouter\n",
                "from rest_framework.routers import DefaultRouter\n\n")
    urls = edit(urls, 'router.register("tags", TagViewSet, basename="tag")\n',
                'router.register("tags", TagViewSet, basename="tag")\n\nimport shop.extra_routes  # noqa: E402,F401\n')
    files = {**PROJECT, "api/urls.py": urls, "shop/extra_routes.py": IMPORTED}
    cfg, _, _ = build(tmp_path, make_cfg, files)
    assert ("GET", "/api/extra/") in by_route(cfg)
    reading = drf_routers.read(IMPORTED, "shop.extra_routes")
    assert reading.readable and reading.regs[0].router_id == "api.urls.router"
    got = _items(breaks(cfg, "shop/extra_routes.py", IMPORTED, IMPORTED.replace('router.register("extra", TagViewSet, basename="extra")\n', "")))
    assert "route:django GET /api/extra/" in got and not any("/api/tags/" in i for i in got)
    notes: list = []
    unresolved = 'from api.urls import *\n\nrouter.register("extra", TagViewSet)\n'
    assert breaks(cfg, "shop/extra_routes.py", unresolved, "", notes) == []
    assert [k for k, _ in notes] == ["drf-router-unread"]


R_FILE = '''
from rest_framework.routers import SimpleRouter

from shop.views import ItemViewSet

router = SimpleRouter()
router.register("items", ItemViewSet, basename="item-{v}")
'''
ONE_URLCONF = '''
from django.urls import include, path

from api.r1 import router as r1
from api.r2 import router as r2

urlpatterns = [
    path("v1/", include(r1.urls)),
    path("v2/", include(r2.urls)),
]
'''


def test_t16f_two_routers_included_in_one_urlconf(tmp_path, make_cfg):
    """r1 and r2 are made and registered in their own files and both included by one URLconf: removing one router's
    registration breaks only that router's rows."""
    r1, r2 = R_FILE.format(v="v1"), R_FILE.format(v="v2")
    cfg, _, _ = build(tmp_path, make_cfg, {**PROJECT, "api/urls.py": ONE_URLCONF, "api/r1.py": r1, "api/r2.py": r2})
    got = by_route(cfg)
    assert ("GET", "/api/v1/items/") in got and ("GET", "/api/v2/items/") in got
    for v, before in (("v1", r1), ("v2", r2)):
        notes: list = []
        after = edit(before, f'router.register("items", ItemViewSet, basename="item-{v}")\n', "")
        items = _items(breaks(cfg, f"api/r{v[1]}.py", before, after, notes))
        assert f"route:django GET /api/{v}/items/" in items, items
        assert all(i.split(" ", 2)[2].startswith(f"/api/{v}/items/") for i in items), items
        assert "drf-router-ambiguous" not in [k for k, _ in notes]


def test_t16g_renamed_router_variable_is_not_a_removal(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    renamed = API_URLS.replace("router = DefaultRouter()", "api_router = DefaultRouter()")
    renamed = renamed.replace("router.register(", "api_router.register(").replace("include(router.urls)", "include(api_router.urls)")
    assert "api_router.urls" in renamed and "\nrouter" not in renamed
    assert breaks(cfg, "api/urls.py", API_URLS, renamed) == []
    r1, r2 = R_FILE.format(v="v1"), R_FILE.format(v="v2")
    cfg, _, _ = build(tmp_path / "two", make_cfg, {**PROJECT, "api/urls.py": ONE_URLCONF, "api/r1.py": r1, "api/r2.py": r2})
    alias = ONE_URLCONF.replace("router as r1", "router as first").replace("include(r1.urls)", "include(first.urls)")
    assert breaks(cfg, "api/urls.py", ONE_URLCONF, alias) == []


def test_t10j_targeted_detail_action_keeps_the_class_attribute_basis_past_the_cap(tmp_path, make_cfg):
    """ItemViewSet has 4 non-detail rows, which fill the per-class slots; the edited detail action is already a target
    and must still take the class attribute basis, so it never reads verified."""
    after = edit(VIEWS, 'extra_label = "items"', 'extra_label = "things"')
    after = edit(after, '        return Response({"archived": pk})',
                 '        done = pk\n        return Response({"archived": done})')
    cfg, root, base = build(tmp_path, make_cfg, new_files={"shop/views.py": after})
    t, r = _result(cfg, root, base, "shop/views.py", "POST /api/items/<pk>/archive-now/")
    assert t.route_basis == "class attribute"
    assert r.status != diff.DONE, (r.status, r.reason)
    assert r.status == diff.DIFFERENT or r.reason.startswith(diff.CLASS_ATTR_REASON), (r.status, r.reason)


# --------------------------------------------------------------------------------------------- static: list includes

PATH_MODE = '''
from django.urls import include, path
from rest_framework.routers import SimpleRouter

from shop import views

router = SimpleRouter(use_regex_path=False)
router.register("items", views.ItemViewSet, basename="item")

urlpatterns = [
    path("items/", views.PingView.as_view()),
    path("{mount}", include(router.urls)),
]
'''


@pytest.mark.parametrize("mount", ["", "api/"])
def test_t17_router_include_removed(tmp_path, make_cfg, mount):
    urls = PATH_MODE.replace("{mount}", mount)
    cfg, _, _ = build(tmp_path, make_cfg, {**PROJECT, "api/urls.py": urls})
    got = _items(breaks(cfg, "api/urls.py", urls, edit(urls, f'    path("{mount}", include(router.urls)),\n', "")))
    pre = "/api/" + mount
    assert got and all(i.split(" ", 2)[2].startswith(pre + "items/") for i in got)
    assert f"route:django POST {pre}items/" in got and f"route:django GET {pre}items/<str:pk>/" in got
    assert not any("caveat" in i or "lack" in i for i in got)
    # the plain entry does not claim router rows
    plain = _items(breaks(cfg, "api/urls.py", urls, edit(urls, '    path("items/", views.PingView.as_view()),\n', "")))
    assert "route:django POST /api/items/" in plain if mount == "" else plain == ["route:django GET /api/items/", "route:django POST /api/items/"]
    if mount == "":
        assert not any("<str:pk>" in i for i in plain)


AB = '''
urls = [__import__("django.urls", fromlist=["path"]).path("{n}/", __import__("shop.views", fromlist=["x"]).ping2)]
'''
TWO_LISTS = '''
from django.urls import include, path

from shop import a, b

urlpatterns = [
    path("", include(a.urls)),
    path("", include(b.urls)),
]
'''


def test_t17c_two_list_includes_with_one_route(tmp_path, make_cfg):
    files = {**PROJECT, "shop/a.py": AB.replace("{n}", "one"), "shop/b.py": AB.replace("{n}", "two"), "api/urls.py": TWO_LISTS}
    cfg, _, _ = build(tmp_path, make_cfg, files)
    rows_ = by_route(cfg)
    assert rows_[("GET", "/api/one/")].list_include == {"route": "", "ordinal": 0}
    assert rows_[("GET", "/api/two/")].list_include == {"route": "", "ordinal": 1}
    no_b = edit(TWO_LISTS, '    path("", include(b.urls)),\n', "")
    assert _items(breaks(cfg, "api/urls.py", TWO_LISTS, no_b)) == ["route:django GET /api/two/"]
    partial = TWO_LISTS + "\n\ndef extra():\n    return []\n\n\nurlpatterns += extra()\n"
    notes: list = []
    assert breaks(cfg, "api/urls.py", partial, edit(partial, '    path("", include(b.urls)),\n', ""), notes) == []
    assert ("django-urlconf-ambiguous" in [k for k, _ in notes])


ROOT_17D = '''
from django.contrib import admin
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from shop import views

router = DefaultRouter()
router.register("items", views.ItemViewSet, basename="item")

urlpatterns = [
    path("admin/", admin.site.urls),
    path("legacy/", ([path("a/", views.ping2)], "legacy", "legacy")),
    path("mod/", ("shop.urls_mod", "mod", "mod")),
    path("", include(router.urls)),
]
'''
URLS_MOD = '''
from django.urls import path

from shop import views

urlpatterns = [path("m/", views.ping2)]
'''
ADMIN_SETTINGS = SETTINGS.replace('"django.contrib.contenttypes",', '"django.contrib.admin", "django.contrib.messages", "django.contrib.contenttypes",')
ADMIN_SETTINGS = ADMIN_SETTINGS.replace('"django.contrib.auth.middleware.AuthenticationMiddleware",',
                                        '"django.contrib.auth.middleware.AuthenticationMiddleware",\n    "django.contrib.messages.middleware.MessageMiddleware",')


def test_t17d_runtime_list_includes_in_a_root_urlconf(tmp_path, make_cfg):
    files = {**PROJECT, "config/settings.py": ADMIN_SETTINGS, "config/urls.py": ROOT_17D, "shop/urls_mod.py": URLS_MOD}
    cfg, _, _ = build(tmp_path, make_cfg, files)
    got_rows = by_route(cfg)
    assert got_rows[("GET", "/legacy/a/")].list_include == {"route": "legacy/", "ordinal": 1}
    assert got_rows[("GET", "/mod/m/")].list_include == {} and got_rows[("GET", "/mod/m/")].urlconf_file == "shop/urls_mod.py"
    assert got_rows[("GET", "/items/")].list_include == {"route": "", "ordinal": 2}
    admin_rows = {f"route:django {m} {p}" for m, p in got_rows if p.startswith("/admin/")}
    no_admin = edit(ROOT_17D, '    path("admin/", admin.site.urls),\n', "")
    got = set(_items(breaks(cfg, "config/urls.py", ROOT_17D, no_admin)))
    assert admin_rows and got == admin_rows
    no_router = edit(ROOT_17D, '    path("", include(router.urls)),\n', "")
    got = _items(breaks(cfg, "config/urls.py", ROOT_17D, no_router))
    assert got and all(i.split(" ", 2)[2].startswith("/items/") or i.endswith(" /") for i in got), got
    assert "route:django GET /items/" in got and not any("/admin/" in i or "/legacy/" in i or "/mod/" in i for i in got)


INNER = '''
from django.urls import path

from shop import views

urlpatterns = [path("b/", views.ping2), path("c/", views.echo)]
'''
OUTER_17E = '''
from django.urls import include, path

urlpatterns = [
    path("api/", include("api.urls")),
    path("x/", include([path("a/", include("shop.inner_urls"))])),
]
'''


def test_t17e_module_include_inside_a_list_include(tmp_path, make_cfg):
    files = {**PROJECT, "config/urls.py": OUTER_17E, "shop/inner_urls.py": INNER}
    cfg, _, _ = build(tmp_path, make_cfg, files)
    row = by_route(cfg)[("GET", "/x/a/b/")]
    assert row.list_include == {} and row.urlconf_file == "shop/inner_urls.py"
    got = _items(breaks(cfg, "shop/inner_urls.py", INNER, edit(INNER, 'path("b/", views.ping2), ', "")))
    assert got == ["route:django GET /x/a/b/"]


# ----------------------------------------------------------------------------------------------- static: @action

def test_t18_action_breaks(tmp_path, make_cfg):
    cfg, _, _ = build(tmp_path, make_cfg)
    rel = "shop/views.py"
    to_get = edit(VIEWS, 'methods=["post"], url_path="archive-now"', 'methods=["get"], url_path="archive-now"')
    assert _items(breaks(cfg, rel, VIEWS, to_get)) == ["route:django POST /api/items/<pk>/archive-now/"]
    moved = edit(VIEWS, 'url_path="archive-now"', 'url_path="archive-later"')
    assert _items(breaks(cfg, rel, VIEWS, moved)) == ["route:django POST /api/items/<pk>/archive-now/"]
    undecorated = edit(VIEWS, '    @action(detail=False)\n    def stats', '    def stats')
    assert "route:django GET /api/items/stats/" in _items(breaks(cfg, rel, VIEWS, undecorated))
    body = edit(VIEWS, '{"count": 2, "label": self.extra_label}', '{"count": 3, "label": self.extra_label}')
    assert breaks(cfg, rel, VIEWS, body) == []
    no_mapping = edit(VIEWS, "    @stats.mapping.post\n    def reset_stats", "    def reset_stats")
    assert breaks(cfg, rel, VIEWS, no_mapping) == []   # limit: left to the behavioural run


# ------------------------------------------------------------------------------------------------------- regression

def test_t19_plain_django_rows_have_empty_drf_columns(tmp_path, make_cfg):
    from test_django_routes import PROJECT as PLAIN
    cfg, _, _ = build(tmp_path, make_cfg, PLAIN)
    got = rows(cfg)
    assert got and all(r.drf == {} and r.list_include == {} for r in got)


def test_worker_never_imports_rest_framework():
    """Acceptance 5: the target-side files import only the standard library (and each other) at import time, and never
    rest_framework; the guard-side readers are ast only."""
    import ast
    std = set(sys.stdlib_module_names) | {"lg_codec", "lg_scope", "lg_stubs", "lgrand", "__future__"}
    for name in ("lg_worker.py", "lg_codec.py", "lg_scope.py", "legacyguard_harvest.py"):
        tree = ast.parse((diff.WORKER.parent / name).read_text())
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        mods = {a.name.split(".")[0] for n in top if isinstance(n, ast.Import) for a in n.names}
        mods |= {(n.module or "").split(".")[0] for n in top if isinstance(n, ast.ImportFrom)}
        assert mods <= std, (name, mods - std)
        anywhere = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        anywhere |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not any(m.split(".")[0] == "rest_framework" for m in anywhere), name
    for name in ("django_urls.py", "drf_routers.py"):
        tree = ast.parse((diff.WORKER.parent / name).read_text())
        mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not any(m.split(".")[0] in ("django", "rest_framework") for m in mods), (name, mods)
