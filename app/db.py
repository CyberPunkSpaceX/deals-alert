"""Tiny SQLite layer. One connection per call; WAL mode keeps the GUI and the
scheduler from tripping over each other."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    query TEXT NOT NULL,
    exclude_terms TEXT NOT NULL DEFAULT '',
    max_price REAL,
    min_price REAL,
    country TEXT NOT NULL DEFAULT 'CA',
    sources TEXT NOT NULL DEFAULT 'feeds',
    match_mode TEXT NOT NULL DEFAULT 'all',
    interval_minutes INTEGER NOT NULL DEFAULT 60,
    notify_email TEXT NOT NULL DEFAULT '',
    notify_sms TEXT NOT NULL DEFAULT '',
    notify_ntfy TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_run_at TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS deals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    price REAL,
    currency TEXT,
    url TEXT NOT NULL,
    image TEXT,
    store TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    notified_price REAL,
    notified_at TEXT,
    dismissed INTEGER NOT NULL DEFAULT 0,
    UNIQUE(alert_id, url)
);
CREATE INDEX IF NOT EXISTS deals_alert_seen ON deals(alert_id, last_seen DESC);
CREATE TABLE IF NOT EXISTS feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    country TEXT NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS usage (
    month TEXT NOT NULL,
    source TEXT NOT NULL,
    calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (month, source)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    found INTEGER NOT NULL DEFAULT 0,
    new INTEGER NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 0,
    message TEXT
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect() -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    with tx() as c:
        c.executescript(SCHEMA)


def query(sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
    with tx() as c:
        return c.execute(sql, params).fetchall()


def one(sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple | dict = ()) -> int:
    with tx() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid or cur.rowcount


def get_meta(key: str, default: str | None = None) -> str | None:
    row = one("SELECT value FROM meta WHERE key = ?", (key,))
    return row["value"] if row else default


def set_meta(key: str, value: str) -> None:
    execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def bump_usage(source: str, n: int = 1) -> None:
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    execute(
        "INSERT INTO usage(month, source, calls) VALUES(?, ?, ?) "
        "ON CONFLICT(month, source) DO UPDATE SET calls = calls + excluded.calls",
        (month, source, n),
    )


def usage_this_month(source: str) -> int:
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    row = one("SELECT calls FROM usage WHERE month = ? AND source = ?", (month, source))
    return int(row["calls"]) if row else 0


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None
