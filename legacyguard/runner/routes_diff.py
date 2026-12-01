"""Whole API routes, old against new (roadmap C3).

When a changed function (or one of its callers) is a route handler, the guard also sends the same HTTP requests to
the app in the baseline and in the working tree, in process (Flask's test client, Starlette/FastAPI's TestClient),
and compares status, content type and body. That is the level where an API change hurts its consumers, and it
covers handlers that take a Request or a pydantic body the function-level diff cannot build.

Requests come from the project's tests first (literal `client.get("/items/1")` and `.post(..., json={...})`
calls), then from the route itself: path parameters filled from the handler's type hints, and query parameters
varied one at a time.
"""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from runner import examples, lg_codec

MAX_REQUESTS = 24
METHODS = ("get", "post", "put", "patch", "delete")
# FastAPI/Starlette {name} or {name:path}; Flask <name> or <int:name>
_PARAM = re.compile(r"\{(\w+)(?::\w+)?\}|<(?:(\w+):)?(\w+)>")
SAMPLES = {"int": [1, 2, 0, 42], "float": [1.5, 0.0], "str": ["abc", "x-1", "Hello"], "bool": [True, False], "": ["1", "abc"],
           # Sprint 7.5: Django's own path converters
           "uuid": ["12345678-1234-5678-1234-567812345678"], "slug": ["abc", "x-1"], "path": ["a/b", "x"]}
MAX_TEST_METHODS = 3  # D4: extra methods a default-GET Django function view gets from literal test calls
BODY_METHODS = ("post", "put", "patch", "delete")


@dataclass
class Row:
    """One routes-table row (Sprint 7.5: with the Django columns; '' or empty for Flask, FastAPI and decorator rows)."""
    method: str
    path: str
    file: str
    qualname: str
    url_name: str = ""
    urlconf_file: str = ""
    own_pattern: str = ""
    regex: str = ""
    converters: dict = field(default_factory=dict)
    view_class: str = ""
    view_file: str = ""
    view_mro: list = field(default_factory=list)
    method_source: str = ""
    # Sprint 7.5b: {} unless DRF ({kind, action, detail, basename, refs [[file, qualname, attr]]}); {} unless the row
    # sits under an include() of a list in its URLconf file ({route, ordinal}).
    drf: dict = field(default_factory=dict)
    list_include: dict = field(default_factory=dict)

    @property
    def django(self) -> bool:
        return bool(self.regex or self.method_source)


ROW_SQL = ("SELECT method, path, handler_file, handler_qualname, url_name, urlconf_file, own_pattern, regex, converters, "
           "view_class, view_file, view_mro, method_source, drf, list_include FROM {table}")


def _json_field(text, default):
    try:
        value = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def rows_from(conn, table: str = "routes") -> list[Row]:
    """Every row of a routes table as Row objects; [] when the table cannot be read."""
    if conn is None:
        return []
    try:
        raw = conn.execute(ROW_SQL.format(table=table)).fetchall()
    except Exception:  # noqa: BLE001 - an index without the table or the columns
        return []
    out = []
    for r in raw:
        out.append(Row(r[0], r[1], r[2], r[3], r[4] or "", r[5] or "", r[6] or "", r[7] or "", _json_field(r[8], {}),
                       r[9] or "", r[10] or "", _json_field(r[11], []), r[12] or "", _json_field(r[13], {}),
                       _json_field(r[14], {})))
    return out


def path_params(path: str) -> list[tuple[str, str]]:
    """[(name, converter)] in a route path. The converter is Flask's (int, float, path...) or ''."""
    out = []
    for m in _PARAM.finditer(path):
        if m.group(1):
            out.append((m.group(1), ""))
        else:
            out.append((m.group(3), m.group(2) or ""))
    return out


def template_regex(path: str) -> re.Pattern:
    """The route path as a regex that matches concrete paths: /items/{id} matches /items/7."""
    out, last = "", 0
    for m in _PARAM.finditer(path):
        out += re.escape(path[last:m.start()]) + "[^/]+"
        last = m.end()
    return re.compile("^" + out + re.escape(path[last:]) + "$")


def fill(path: str, values: dict) -> str:
    return _PARAM.sub(lambda m: str(values.get(m.group(1) or m.group(3), "1")), path)


def _hint(annotation: str | None, converter: str) -> str:
    ann = (annotation or "").replace(" ", "")
    for t in ("int", "float", "bool", "str"):
        if ann == t or ann.startswith(f"{t}|") or converter == t:
            return t
    return ""


def _item(method: str, path: str, source: str, body=None, params=None, form=None) -> dict | None:
    args = [{"name": "method", "kind": "kw", "value": lg_codec.encode_input(method)},
            {"name": "path", "kind": "kw", "value": lg_codec.encode_input(path)}]
    try:
        if body is not None:
            args.append({"name": "json", "kind": "kw", "value": lg_codec.encode_input(body)})
        if params:
            args.append({"name": "params", "kind": "kw", "value": lg_codec.encode_input(params)})
        if form is not None:
            args.append({"name": "form", "kind": "kw", "value": lg_codec.encode_input(form)})
    except Exception:  # noqa: BLE001
        return None
    return {"args": args, "source": source}


def django_matcher(row: Row):
    """Sprint 7.5: a test URL matches a Django row when the row's composed regex matches it without its leading slash
    (the way Django's resolver reads a path); None when the regex does not compile."""
    try:
        rx = re.compile("^" + row.regex)
    except (re.error, TypeError, ValueError, RecursionError):
        return None
    return lambda url: rx.match(url[1:] if url.startswith("/") else url) is not None


_REVERSE = ("reverse", "reverse_lazy")


def _call_name(node) -> str:
    return getattr(node, "id", None) or getattr(node, "attr", "") or ""


def _reverse_url(node, row: Row):
    """The URL of reverse("name", args=[...]) / kwargs={...} (or reverse_lazy) for this row: the name must be the
    row's url_name, the arguments literals; built from the display path. None when it does not apply."""
    if not (isinstance(node, ast.Call) and _call_name(node.func) in _REVERSE and node.args and row.url_name):
        return None
    name = node.args[0]
    if not (isinstance(name, ast.Constant) and name.value == row.url_name):
        return None
    kw = {k.arg: k.value for k in node.keywords if k.arg}
    args_node = kw.get("args", node.args[1] if len(node.args) > 1 else None)
    kwargs_node = kw.get("kwargs", node.args[2] if len(node.args) > 2 else None)
    args = examples._literal(args_node) if args_node is not None else []
    kwargs = examples._literal(kwargs_node) if kwargs_node is not None else {}
    if args is examples._NO or kwargs is examples._NO or not isinstance(args, (list, tuple)) or not isinstance(kwargs, dict):
        return None
    if row.path.startswith("/re:"):
        return None
    names = [n for n, _ in path_params(row.path)]
    values = dict(zip(names, args))
    values.update({str(k): v for k, v in kwargs.items()})
    if set(names) - set(values):
        return None
    return fill(row.path, values)


def _local_urls(func) -> dict:
    """{name: value node} for names assigned exactly once in a function (url = reverse(...) or url = "/x/")."""
    counts: dict = {}
    values: dict = {}
    for node in ast.walk(func):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            n = node.targets[0].id
            counts[n] = counts.get(n, 0) + 1
            values[n] = node.value
    return {n: v for n, v in values.items() if counts[n] == 1}


def _django_items(tree, method: str, row: Row, match) -> list[dict]:
    """Sprint 7.5: Django test-client calls for this row: a literal URL, reverse(...) of the row's name, or a local name
    assigned once from either; the second argument (or data=) is GET's query or the request's form data, JSON with
    content_type="application/json"."""
    out = []
    funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))] or [tree]
    for func in funcs:
        local = _local_urls(func)
        for node in ast.walk(func):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == method.lower() and node.args):
                continue
            first = node.args[0]
            if isinstance(first, ast.Name) and first.id in local:
                first = local[first.id]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                url = first.value
            else:
                url = _reverse_url(first, row)
                if url is None:
                    continue
            url, _, query = url.partition("?")
            if not match(url):
                continue
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            data_node = kw.get("data", node.args[1] if len(node.args) > 1 else None)
            data = examples._literal(data_node) if data_node is not None else None
            if data is examples._NO:
                continue
            ctype = kw.get("content_type")
            ctype = ctype.value if isinstance(ctype, ast.Constant) and isinstance(ctype.value, str) else ""
            fmt = kw.get("format")   # Sprint 7.5b (D8): DRF's APIClient `format="json"` sends a JSON body
            if isinstance(fmt, ast.Constant) and fmt.value == "json":
                ctype = ctype or "application/json"
            body = examples._literal(kw["json"]) if "json" in kw else None
            if body is examples._NO:
                continue
            params = dict(p.split("=", 1) for p in query.split("&") if "=" in p) if query else None
            form = None
            if method.upper() in ("GET", "HEAD", "OPTIONS"):
                if isinstance(data, dict):
                    params = {**(params or {}), **data}
            elif data is not None:
                if "json" in ctype:
                    body = data
                elif isinstance(data, dict):
                    form = data
            item = _item(method, url, "tests", body, params, form)
            if item:
                out.append(item)
    return out


def from_tests(root: str, method: str, path: str, files: list[str], row: Row | None = None) -> list[dict]:
    """Literal requests in the project's files that match this route: client.get("/items/1"), .post(..., json=...).
    Sprint 7.5: for a Django row, matched with the row's regex, reverse() of its name and Django's form data too."""
    pattern = template_regex(path)
    match = django_matcher(row) if row is not None and row.regex else None
    out = []
    for rel in files:
        try:
            tree = ast.parse((Path(root) / rel).read_text(errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue
        if match is not None:
            out += _django_items(tree, method, row, match)
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == method.lower() and node.args):
                continue
            first = node.args[0]
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                continue
            url, _, query = first.value.partition("?")
            if not pattern.match(url):
                continue
            kw = {k.arg: examples._literal(k.value) for k in node.keywords if k.arg in ("json", "params")}
            if any(v is examples._NO for v in kw.values()):
                continue
            params = kw.get("params") or (dict(p.split("=", 1) for p in query.split("&") if "=" in p) if query else None)
            item = _item(method, url, "tests", kw.get("json"), params)
            if item:
                out.append(item)
    return out


def generated(method: str, path: str, handler_params: list[dict]) -> list[dict]:
    """Path parameters from the handler's hints; for GET, each simple query parameter varied once."""
    by_name = {p["name"]: p for p in handler_params}
    pp = path_params(path)
    choices = [SAMPLES[_hint((by_name.get(n) or {}).get("annotation"), conv)] for n, conv in pp]
    out = []
    rows = max([len(c) for c in choices] or [1])
    for i in range(rows):
        values = {n: c[i % len(c)] for (n, _), c in zip(pp, choices)}
        item = _item(method, fill(path, values), "generated")
        if item:
            out.append(item)
    if method == "GET":
        names = {n for n, _ in pp}
        for p in handler_params:
            hint = _hint(p.get("annotation"), "")
            if p["name"] in names or p["name"] in ("self", "request") or not hint or "Depends" in (p.get("default") or ""):
                continue
            base = fill(path, {n: SAMPLES[_hint((by_name.get(n) or {}).get("annotation"), c)][0] for n, c in pp})
            for v in SAMPLES[hint][:2]:
                item = _item(method, base, "generated", None, {p["name"]: v})
                if item:
                    out.append(item)
    return out


def _converter_samples(conv: dict) -> list:
    """Values for one Django path parameter: the converter's samples that its regex accepts, else strings built from the
    regex, else ["1", "abc"]."""
    from runner import feedback
    kind, rx = (conv or {}).get("kind", ""), (conv or {}).get("regex", "")
    values = list(SAMPLES.get(kind, [])) if kind else []
    if rx and values:
        try:
            values = [v for v in values if re.fullmatch(rx, str(v))]
        except (re.error, TypeError, ValueError):
            pass
    if not values and rx:
        try:
            values = feedback._regex_examples(rx, 0, "fullmatch")[:3]
        except Exception:  # noqa: BLE001
            values = []
    return values or ["1", "abc"]


def django_generated(method: str, row: Row) -> list[dict]:
    """Sprint 7.5: paths built from the row's converters (Django samples, regex samples for regex groups and custom
    converters); a `re:` display path from samples of its whole regex."""
    out = []
    if row.path.startswith("/re:"):
        from runner import feedback
        try:
            found = feedback._regex_examples("^" + row.regex, 0, "search")[:3]
        except Exception:  # noqa: BLE001
            found = []
        for text in found:
            item = _item(method, "/" + text, "generated")
            if item:
                out.append(item)
        return out
    pp = [n for n, _ in path_params(row.path)]
    choices = [_converter_samples(row.converters.get(n)) for n in pp]
    for i in range(max([len(c) for c in choices] or [1])):
        values = {n: c[i % len(c)] for n, c in zip(pp, choices)}
        item = _item(method, fill(row.path, values), "generated")
        if item:
            out.append(item)
    return out


def test_files(root: str, path: str, row: Row | None = None) -> list[str]:
    prefix = path.split("{", 1)[0].split("<", 1)[0].rstrip("/") or "/"
    files = [f for f in examples.files_naming(root, prefix) if "test" in f.lower()]
    if row is not None and row.url_name:
        files += [f for f in examples.files_naming(root, row.url_name) if "test" in f.lower() and f not in files]
    return files


def test_methods(root: str, row: Row) -> list[str]:
    """D4: for a default-GET Django function view, the other methods (POST, PUT, PATCH, DELETE) that a literal test
    call uses on a URL matching the row (or reverse() of its name), at most MAX_TEST_METHODS."""
    match = django_matcher(row) if row.regex else None
    if match is None:
        return []
    found = []
    for rel in test_files(root, row.path, row):
        try:
            tree = ast.parse((Path(root) / rel).read_text(errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue
        for m in BODY_METHODS:
            if m.upper() not in found and _django_items(tree, m, row, match):
                found.append(m.upper())
    return found[:MAX_TEST_METHODS]


def requests_for(root: str, method: str, path: str, handler_params: list[dict], row: Row | None = None) -> list[dict]:
    if method == "ANY":
        return []
    if row is not None and row.django:
        items = from_tests(root, method, path, test_files(root, path, row), row) + django_generated(method, row)
    else:
        items = from_tests(root, method, path, test_files(root, path)) + generated(method, path, handler_params)
    seen, out = set(), []
    for item in items:
        key = json.dumps(item["args"], sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out[:MAX_REQUESTS]


def routes_for(conn, handlers: set[tuple[str, str]]) -> list[Row]:
    """Rows of routes whose handler is one of the (file, qualname) pairs, sorted by method, path, file, qualname."""
    if conn is None or not handlers:
        return []
    rows = [r for r in rows_from(conn) if (r.file, r.qualname) in handlers and r.method != "ANY"]
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (r.method, r.path, r.file, r.qualname)):
        if (r.method, r.path, r.file, r.qualname) not in seen:
            seen.add((r.method, r.path, r.file, r.qualname))
            out.append(r)
    return out


def mro_rows(conn, classes: set[tuple[str, str]]) -> list[Row]:
    """D5: Django rows whose view class's recorded MRO holds one of the (file, class qualname) pairs."""
    if conn is None or not classes:
        return []
    out = []
    for r in rows_from(conn):
        if r.method != "ANY" and any(tuple(c) in classes for c in r.view_mro if isinstance(c, list) and len(c) == 2):
            out.append(r)
    return sorted(out, key=lambda r: (r.method, r.path, r.file, r.qualname))


def ref_rows(conn, classes: set[tuple[str, str]]) -> list[Row]:
    """Sprint 7.5b (D7): DRF rows whose view refers to one of the (file, class qualname) pairs through a policy
    attribute (serializer, permission, authentication, throttle, pagination ... classes; `drf.refs`)."""
    if conn is None or not classes:
        return []
    out = []
    for r in rows_from(conn):
        refs = (r.drf or {}).get("refs") or []
        if r.method != "ANY" and any(isinstance(c, list) and len(c) >= 2 and (c[0], c[1]) in classes for c in refs):
            out.append(r)
    return sorted(out, key=lambda r: (r.method, r.path, r.file, r.qualname))


BODY_ROW_METHODS = ("POST", "PUT", "PATCH")


def drf_order(r: Row) -> tuple:
    """Sprint 7.5b (D6, 4.2.5): within one edited function or class, DRF rows go non-detail body-method rows first
    (create, a POST `@action(detail=False)`), then other non-detail rows, then detail rows; ties on (method, path).
    Rows without `drf` rank 0 (their own order is kept by a stable sort)."""
    if not r.drf:
        return (0, "", "")
    detail = r.drf.get("detail") is True or (r.drf.get("action") in DETAIL_ACTIONS)
    group = 2 if detail else (0 if r.method in BODY_ROW_METHODS else 1)
    return (group, r.method, r.path)


DETAIL_ACTIONS = ("retrieve", "update", "partial_update", "destroy")


def handler_params(conn, file: str, qualname: str) -> list[dict]:
    try:
        row = conn.execute("SELECT params FROM symbols WHERE file = ? AND qualname = ?", (file, qualname)).fetchone()
        return json.loads(row[0]) if row and row[0] else []
    except Exception:  # noqa: BLE001
        return []
