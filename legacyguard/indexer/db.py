"""SQLite index: the four lookup tables (D-005, D-019). Schema from ARCHITECTURE.md §5."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, blob_sha TEXT, indexed_at TEXT);
CREATE TABLE IF NOT EXISTS symbols(id INTEGER PRIMARY KEY, qualname TEXT, name TEXT, kind TEXT, file TEXT, line_start INT, line_end INT,
    signature TEXT, signature_hash TEXT, decorators TEXT, params TEXT);
CREATE INDEX IF NOT EXISTS symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS symbols_file ON symbols(file);
CREATE TABLE IF NOT EXISTS calls(caller_symbol_id INT, called_name TEXT, file TEXT, line INT);
CREATE INDEX IF NOT EXISTS calls_name ON calls(called_name);
CREATE INDEX IF NOT EXISTS calls_file ON calls(file);
CREATE TABLE IF NOT EXISTS test_cover(test_id TEXT, file TEXT, qualname TEXT);
CREATE INDEX IF NOT EXISTS cover_symbol ON test_cover(file, qualname);
CREATE TABLE IF NOT EXISTS routes(method TEXT, path TEXT, handler_qualname TEXT, handler_file TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS baseline_routes(method TEXT, path TEXT, handler_qualname TEXT, handler_file TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS contracts(kind TEXT, path TEXT, item TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS cochange(file_a TEXT, file_b TEXT, support INT, confidence REAL);
CREATE INDEX IF NOT EXISTS cochange_a ON cochange(file_a);
"""


def db_path(root: str) -> Path:
    return Path(root) / ".legacyguard" / "index.db"


def connect(root: str) -> sqlite3.Connection:
    path = db_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _ensure_route_columns(conn)
    return conn


# Sprint 7.5 (D11): Django rows carry more than METHOD, path and handler. Added to both route tables when missing, so an
# index built before 7.5 keeps working; Flask/FastAPI and decorator rows leave them ''.
ROUTE_COLUMNS = ("url_name", "urlconf_file", "own_pattern", "regex", "converters", "view_class", "view_file", "view_mro",
                 "method_source",
                 # Sprint 7.5b (D2, D11): JSON, {} unless DRF / unless the row sits under an include() of a list
                 "drf", "list_include")
ROUTE_FIELDS = ("method", "path", "handler_qualname", "handler_file", "source") + ROUTE_COLUMNS


def _ensure_route_columns(conn) -> None:
    for table in ("routes", "baseline_routes"):
        have = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for col in ROUTE_COLUMNS:
            if col in have:
                continue
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT DEFAULT ''")
            except sqlite3.OperationalError as exc:
                # Two processes connecting at once: the other one added it first.
                if "duplicate column name" not in str(exc).lower():
                    raise
    conn.commit()


def exists(root: str) -> bool:
    return db_path(root).exists()


def set_meta(conn, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))


def get_meta(conn, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default
