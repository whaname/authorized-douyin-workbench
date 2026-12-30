from __future__ import annotations

import sqlite3
from pathlib import Path


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    item_count INTEGER NOT NULL DEFAULT 0,
    source_dir TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS catalog_items (
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    aweme_id TEXT NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    published_at TEXT,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    media_type TEXT NOT NULL DEFAULT 'video',
    source_url TEXT NOT NULL,
    cover_path TEXT,
    digg_count INTEGER NOT NULL DEFAULT 0,
    comment_count INTEGER NOT NULL DEFAULT 0,
    share_count INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(account_id, aweme_id)
);

CREATE TABLE IF NOT EXISTS download_jobs (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('queued','running','succeeded','partial','failed','cancelled')),
    total INTEGER NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '排队中',
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS download_items (
    job_id TEXT NOT NULL REFERENCES download_jobs(id) ON DELETE CASCADE,
    aweme_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','downloading','downloaded','skipped','failed','cancelled')),
    file_path TEXT,
    bytes INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    PRIMARY KEY(job_id, aweme_id)
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON download_jobs(status, created_at);
"""


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.executescript(SCHEMA)
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(catalog_items)").fetchall()
            }
            if "metadata_json" not in columns:
                connection.execute(
                    "ALTER TABLE catalog_items ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
                )

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def fetch_one(self, sql: str, params: tuple[object, ...] = ()) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(sql, params).fetchone()

    def fetch_all(self, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return list(connection.execute(sql, params).fetchall())

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> int:
        with self.connect() as connection:
            cursor = connection.execute(sql, params)
            connection.commit()
            return cursor.rowcount

