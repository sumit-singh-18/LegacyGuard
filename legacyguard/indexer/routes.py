"""Routes table (FR-06, D-030): ask the framework itself; fall back to reading decorators."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from guardlib import config as cfgmod, route_decorators
from indexer import db
from indexer.coverage_map import clean_env

RUNNER = Path(__file__).resolve().parent.parent / "runner"
ROUTES_VERSION = "7.5b"  # rows carry the Django and DRF columns; an index built before is rebuilt once (indexer.refresh)

# Sprint 7.2e: the app is loaded by lg_worker.load_app (`module:name` or `module:factory(literal args)`), with the same
# set-up as the worker: lg_worker.prepare (blocks, a run scratch folder, the tree protected) and setup_phase(), so a
# cache-like write while the factory or the URL conf runs is redirected, and the process runs under the OS sandbox.
# Any failure prints no LGROUTES line, and the routes table falls back to the decorators.
INTROSPECT = r"""
import inspect, json, os, sys
sys.path.insert(0, RUNNER_DIR)
import lg_worker
with open(REQUEST) as fh:
    request = json.load(fh)
# Sprint 7.5 (R1-6): Django is set up from our django_settings before any load_app, so a wsgi.py's setdefault of
# DJANGO_SETTINGS_MODULE does not decide which settings are used.
root_real, django_error = lg_worker.prepare(request, with_django=bool(DJANGO))
out = []
meta = None
def where(fn):
    try: return os.path.realpath(inspect.getsourcefile(inspect.unwrap(fn)))
    except Exception: return ""
with lg_worker.setup_phase():
    app = lg_worker.load_app(APP) if APP else None
    if APP and not lg_worker._is_django_handler(app):
        # R2-3: a Flask/FastAPI app is walked even when the repo's Django settings fail to import.
        def add(path, methods, ep, in_schema):
            if ep is None or not in_schema: return
            for m in sorted(methods or []):
                if m not in ("HEAD", "OPTIONS"):
                    out.append([m, path, ep.__qualname__, where(ep)])
        def walk(routes):
            for r in routes:
                contexts = getattr(r, "effective_route_contexts", None)  # FastAPI 0.16x keeps included routers nested
                if contexts is not None:
                    for c in contexts():
                        add(c.path, c.methods, c.endpoint, getattr(c, "include_in_schema", True))
                elif getattr(r, "routes", None):
                    walk(r.routes)
                else:
                    add(getattr(r, "path", ""), getattr(r, "methods", None), getattr(r, "endpoint", None), getattr(r, "include_in_schema", True))
        if hasattr(app, "url_map") and hasattr(app, "view_functions"):  # Flask
            for rule in app.url_map.iter_rules():
                view = app.view_functions.get(rule.endpoint)
                if view is None or rule.endpoint == "static":
                    continue
                for m in sorted(rule.methods or []):
                    if m not in ("HEAD", "OPTIONS"):
                        out.append([m, rule.rule, view.__qualname__, where(view)])
        else:
            walk(app.routes)
    elif DJANGO:
        # Sprint 7.5: Django mode (django_settings and no app, or an app that is a Django WSGI/ASGI handler).
        if django_error:
            print("LGROUTESERR" + json.dumps(django_error))
            raise SystemExit(1)
        out, meta = lg_worker.django_routes(root_real)
if meta is not None:
    print("LGROUTESMETA" + json.dumps(meta))
print("LGROUTES" + json.dumps(out))
lg_worker.drop_scratch()
"""


def introspect(cfg, timeout: int = 60, root: str | None = None, meta: dict | None = None) -> list[list] | None:
    """[[METHOD, path, handler qualname, handler file (real path)(, extras)]] from the framework, or None. `root` is the
    tree to ask (Sprint 7.2b: ci.run asks the baseline tree for baseline_routes); it defaults to the project root.
    Sprint 7.5: Django rows carry a fifth field (extras, see lg_worker.django_routes), and `meta` gets the framework's
    meta line (framework, root_urlconf, atomic_requests, drf_version, drf_suffix_rows, drf_unread) when one was
    printed."""
    if not (cfg.raw.get("app") or cfg.raw.get("django_settings")):
        return None
    from runner import os_sandbox
    bd = cfg.behavioral_diff
    py = cfgmod.target_python(cfg)
    root = str(root or cfg.root)
    roots = [str(Path(root) / r) for r in (cfg.raw.get("source_roots") or [])] + [root]
    try:
        with tempfile.TemporaryDirectory(prefix="lgroutes") as tmp:
            req = Path(tmp) / "req.json"
            req.write_text(json.dumps({"root": root, "sys_path": roots, "protect": [root], "cwd": root,
                                       "scratch": str(Path(tmp) / "scratch"), "django_settings": cfg.raw.get("django_settings"),
                                       "deterministic": False, "io": str(bd.get("io", "stub"))}))
            script = (f"RUNNER_DIR={str(RUNNER)!r}\nREQUEST={str(req)!r}\nAPP={cfg.raw.get('app')!r}\n"
                      f"DJANGO={cfg.raw.get('django_settings')!r}\n" + INTROSPECT)
            cmd = os_sandbox.wrap([py, "-B", "-c", script], py, writable=[tempfile.gettempdir(), tmp], readonly=[root],
                                  mode=str(bd.get("os_sandbox", "auto")))
            res = os_sandbox.run(cmd, timeout, cwd=root, env=clean_env(cfg), capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        _note_error(meta, f"timed out after {timeout} s")
        return None
    except (OSError, ValueError) as exc:
        _note_error(meta, f"{type(exc).__name__}: {exc}")
        return None
    for line in res.stdout.splitlines():
        if line.startswith("LGROUTESERR"):
            try:
                _note_error(meta, str(json.loads(line[len("LGROUTESERR"):])))
            except ValueError:
                pass
        elif line.startswith("LGROUTESMETA"):
            try:
                if meta is not None:
                    meta.update(json.loads(line[len("LGROUTESMETA"):]))
            except ValueError:
                pass
        elif line.startswith("LGROUTES"):
            try:
                return json.loads(line[len("LGROUTES"):])
            except ValueError:
                return None
    if meta is not None and "introspect_error" not in meta:
        tail = [ln.strip() for ln in (res.stderr or "").splitlines() if ln.strip()]
        _note_error(meta, tail[-1] if tail else f"exit code {res.returncode}, no output")
    return None


def _note_error(meta: dict | None, text: str) -> None:
    """Fix F1b (2026-12-03): why introspection gave nothing, so the index can say so instead of silently using the
    decorators (a Django setup refused by the guard gave 0 routes with no message)."""
    if meta is not None:
        meta["introspect_error"] = text[:300]


INTROSPECT_NOTE = "route introspection failed ({error}); routes come from decorators only"


def from_decorators(conn) -> list[tuple]:
    rows = []
    for s in conn.execute("SELECT qualname, file, decorators FROM symbols WHERE decorators != '[]'"):
        for dec in json.loads(s["decorators"]):
            for _, method, path in route_decorators.parse(dec):
                rows.append((method, path, s["qualname"], s["file"], "decorator") + EMPTY_EXTRAS)
    return rows


EMPTY_EXTRAS = ("",) * len(db.ROUTE_COLUMNS)
INSERT_ROUTES = (f"INSERT INTO routes({', '.join(db.ROUTE_FIELDS)}) VALUES ({', '.join('?' * len(db.ROUTE_FIELDS))})")


def _framework_rows(live: list[list], root: str) -> list[tuple]:
    """Introspected rows with handler files relative to the tree they came from. Sprint 7.5: Django rows' URLconf,
    view and view-MRO files are made relative the same way; files outside the tree stay absolute (Django's own views
    stay visible to the map but never match a target)."""
    prefix = str(Path(root).resolve()) + "/"

    def rel(f: str) -> str:
        return f[len(prefix):] if f and f.startswith(prefix) else (f or "")
    out = []
    for row in live:
        m, p, q, f = row[:4]
        extras = row[4] if len(row) > 4 and isinstance(row[4], dict) else {}
        if not extras:
            out.append((m, p, q, rel(f), "framework") + EMPTY_EXTRAS)
            continue
        mro = [[rel(file), name] for file, name in extras.get("view_mro") or []]
        drf = dict(extras.get("drf") or {})
        if drf:
            # Sprint 7.5b: the classes a DRF view refers to, with files relative like the handler's
            drf["refs"] = [[rel(file), name, attr] for file, name, attr in drf.get("refs") or []]
        out.append((m, p, q, rel(f), "framework", extras.get("url_name") or "", rel(extras.get("urlconf_file") or ""),
                    extras.get("own_pattern") or "", extras.get("regex") or "",
                    json.dumps(extras.get("converters") or {}, sort_keys=True), extras.get("view_class") or "",
                    rel(extras.get("view_file") or ""), json.dumps(mro), extras.get("method_source") or "",
                    json.dumps(drf, sort_keys=True), json.dumps(extras.get("list_include") or {}, sort_keys=True)))
    return out


# Sprint 7.5b (D13): ViewSets are indexed now; only a callback with `actions` the worker could not read is noted.
DRF_UNREAD_NOTE = "{n} DRF-style routes could not be read"


def _store_meta(conn, meta: dict) -> list[str]:
    """Sprint 7.5: the framework meta in the index (route_framework, django_root_urlconf, django_atomic_requests), and
    the index notes it gives. Sprint 7.5b: drf_version, drf_suffix_rows (format-suffix copies skipped), drf_unread."""
    framework = meta.get("framework") or ""
    db.set_meta(conn, "route_framework", framework)
    db.set_meta(conn, "django_root_urlconf", meta.get("root_urlconf") or "")
    db.set_meta(conn, "django_atomic_requests", json.dumps(meta.get("atomic_requests") or []))
    db.set_meta(conn, "drf_version", str(meta.get("drf_version") or ""))
    db.set_meta(conn, "drf_suffix_rows", str(int(meta.get("drf_suffix_rows") or 0)))
    db.set_meta(conn, "drf_unread", str(int(meta.get("drf_unread") or 0)))
    notes = []
    if meta.get("drf_unread"):
        notes.append(DRF_UNREAD_NOTE.format(n=int(meta["drf_unread"])))
    db.set_meta(conn, "route_notes", json.dumps(notes))
    return notes


def rebuild(conn, cfg) -> dict:
    conn.execute("DELETE FROM routes")
    meta: dict = {}
    live = introspect(cfg, meta=meta)
    if live is not None:
        rows = _framework_rows(live, cfg.root)
        source = "framework"
    else:
        rows = from_decorators(conn)
        source = "decorators"
    notes = _store_meta(conn, meta if live is not None else {})
    error = meta.get("introspect_error") if live is None else None
    db.set_meta(conn, "routes_introspect_error", error or "")
    if error:
        notes = notes + [INTROSPECT_NOTE.format(error=error)]
        db.set_meta(conn, "route_notes", json.dumps(notes))
    conn.executemany(INSERT_ROUTES, rows)
    out = {"routes": len(rows), "source": source}
    if notes:
        out["notes"] = notes
    return out


# ---- Sprint 7.2b: the routes of the code before the edit, for deleted and renamed handlers ----
# The routes table describes different trees in different places: a session builds it at SessionStart, when the
# working tree equals the baseline, while ci.run (and tools/validate.py) refresh it on the head tree. baseline_routes
# always describes the baseline, so a handler the edit deleted or renamed still has its old METHOD and path.
INSERT_BASELINE = (f"INSERT INTO baseline_routes({', '.join(db.ROUTE_FIELDS)}) "
                   f"VALUES ({', '.join('?' * len(db.ROUTE_FIELDS))})")


def snapshot_baseline(conn) -> int:
    """SessionStart, right after the index refresh: the working tree equals the baseline, so the routes table is the
    baseline's. Copied as it is (framework or decorator rows, every column)."""
    cols = ", ".join(db.ROUTE_FIELDS)
    conn.execute("DELETE FROM baseline_routes")
    conn.execute(f"INSERT INTO baseline_routes({cols}) SELECT {cols} FROM routes")
    return conn.execute("SELECT COUNT(*) FROM baseline_routes").fetchone()[0]


def rebuild_baseline(conn, cfg, base_dir: str) -> dict:
    """ci.run: ask the framework in the baseline tree. When introspection gives nothing the table stays empty, and the
    lookup for an old handler falls back to the routes table, then to the old function's own decorators."""
    conn.execute("DELETE FROM baseline_routes")
    live = introspect(cfg, root=base_dir, meta={})
    rows = _framework_rows(live, base_dir) if live is not None else []
    conn.executemany(INSERT_BASELINE, rows)
    return {"routes": len(rows), "source": "framework" if live is not None else "none"}


def old_handler_routes(conn, file: str, qualname: str, decorators: list[str],
                       django_root: str | None = None) -> list[tuple[str, str, str]]:
    """[(METHOD, path, source)] a handler served in the code before the edit, looked up in this order:
    1. baseline_routes; 2. routes (a session's index is the baseline's); 3. the old function's own route decorators, read
    by the shared parser (source "decorator": no router or blueprint prefix is known, so the path may lack one).
    ANY rows (Django before Sprint 7.5) give no requests and are left out.
    Sprint 7.5 (D4 fallback), Django mode (`django_root` is the project root): with no row and no route decorator, a
    function view's own require_GET/POST/safe or require_http_methods([...]) decorator gives the methods, and the
    baseline URLconf entries whose view names the function give the paths (source "urlconf": no include() prefix is
    known, so the path may lack one).
    In ci.run the routes table describes the head tree, so step 2 matters only when baseline_routes is empty there (the
    baseline could not be introspected). A handler that is truly gone has no head row and falls through to step 3; a
    head row under the same file and qualname belongs to a function that still exists, which symbol_diff would not
    report as deleted or renamed in the first place."""
    for table in ("baseline_routes", "routes"):
        if conn is None:
            break
        try:
            rows = conn.execute(f"SELECT method, path, source FROM {table} WHERE handler_file = ? AND handler_qualname = ?",
                                (file, qualname)).fetchall()
        except Exception:  # noqa: BLE001 - an index without the table falls through to the next source
            rows = []
        rows = sorted({(m, p, s or "framework") for m, p, s in rows if m != "ANY"})
        if rows:
            return rows
    out = []
    for dec in decorators or []:
        for _, method, path in route_decorators.parse(dec):
            out.append((method, path, "decorator"))
    if not out and django_root and "." not in qualname:
        methods = None
        for dec in decorators or []:
            methods = route_decorators.django_methods(dec) or methods
        for path in _urlconf_paths(conn, django_root, qualname):
            for m in methods or ["GET"]:
                out.append((m, path, "urlconf"))
    return sorted(set(out))


def _urlconf_paths(conn, root: str, name: str) -> list[str]:
    """Paths of the baseline URLconf entries whose view expression names the function (`views.name` or `name`): the
    URLconf files known to baseline_routes, read from the baseline tree when there is one, else from the project."""
    from runner import django_urls
    files: list[str] = []
    try:
        files = sorted({r[0] for r in conn.execute("SELECT DISTINCT urlconf_file FROM baseline_routes WHERE urlconf_file != ''")
                        if r[0] and not r[0].startswith("/")})
    except Exception:  # noqa: BLE001
        files = []
    base = Path(root) / ".legacyguard" / "baseline"
    out = []
    for rel in files:
        path = (base / rel) if (base / rel).exists() else (Path(root) / rel)
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        for e in django_urls.entries(text) or []:
            if e.route is not None and not e.is_include and e.view_text.rsplit(".", 1)[-1] == name:
                out.append("/" + django_urls.route_display(e))
    return out


def old_row(conn, file: str, qualname: str, method: str, path: str):
    """Sprint 7.5: the baseline (else current) Django row for an old handler's METHOD and path, so its requests are
    built from the row's regex and converters; None for other frameworks or when there is none."""
    from runner import routes_diff
    for table in ("baseline_routes", "routes"):
        for r in routes_diff.rows_from(conn, table):
            if (r.file, r.qualname, r.method, r.path) == (file, qualname, method, path) and r.django:
                return r
    return None
