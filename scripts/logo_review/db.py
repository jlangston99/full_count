"""
================================================================================
FILE GUIDE — logo_review/db.py (reviewer database)
================================================================================

What this file does:
    Creates and opens the SQLite database that holds the reviewer's state:
    one row per indexed image, the duplicate sets those images fall into, and
    every decision you make in the review UI.

Why a database instead of a JSON file:
    52,000 files is too many to re-scan on every page load, and you will review
    them across several sittings. SQLite gives instant paging and means closing
    the browser tab never loses progress.

Nothing in here touches the OneDrive library. Decisions are recorded only —
apply.py is the single place that moves or renames real files.
================================================================================
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id          INTEGER PRIMARY KEY,
    path        TEXT    NOT NULL UNIQUE,
    folder_tag  TEXT    NOT NULL,
    filename    TEXT    NOT NULL,
    stem        TEXT    NOT NULL,
    ext         TEXT    NOT NULL,
    size        INTEGER NOT NULL,
    mtime       REAL    NOT NULL,
    md5         TEXT,
    dhash       TEXT,
    width       INTEGER,
    height      INTEGER,
    has_alpha   INTEGER,
    error       TEXT,
    indexed_at  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_files_md5        ON files(md5);
CREATE INDEX IF NOT EXISTS idx_files_dhash      ON files(dhash);
CREATE INDEX IF NOT EXISTS idx_files_folder_tag ON files(folder_tag);

-- kind:   'exact' (identical bytes) | 'near' (visually similar)
-- queue:  'A' same-folder exact | 'B' cross-folder exact | 'C' near-duplicate
-- status: 'pending' | 'done'
CREATE TABLE IF NOT EXISTS sets (
    id      INTEGER PRIMARY KEY,
    kind    TEXT NOT NULL,
    key     TEXT NOT NULL,
    queue   TEXT NOT NULL,
    status  TEXT NOT NULL DEFAULT 'pending',
    UNIQUE(kind, key)
);
CREATE INDEX IF NOT EXISTS idx_sets_queue_status ON sets(queue, status);

-- distance: bits differing from the set's reference image (near sets only;
-- always 0 for exact sets, where every member is byte-identical)
CREATE TABLE IF NOT EXISTS set_members (
    set_id   INTEGER NOT NULL REFERENCES sets(id) ON DELETE CASCADE,
    file_id  INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    distance INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (set_id, file_id)
);
CREATE INDEX IF NOT EXISTS idx_set_members_file ON set_members(file_id);

-- action: 'delete' | 'rename' | 'move' | 'keep'
-- payload: new filename for rename, destination folder tag for move
CREATE TABLE IF NOT EXISTS decisions (
    id         INTEGER PRIMARY KEY,
    file_id    INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    set_id     INTEGER REFERENCES sets(id) ON DELETE SET NULL,
    action     TEXT    NOT NULL,
    payload    TEXT,
    created_at TEXT    NOT NULL,
    applied_at TEXT,
    UNIQUE(file_id)
);
CREATE INDEX IF NOT EXISTS idx_decisions_applied ON decisions(applied_at);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


# Columns added after the first release. CREATE TABLE IF NOT EXISTS will not
# add them to a database that already exists, so they are applied by hand.
MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("set_members", "distance", "INTEGER NOT NULL DEFAULT 0"),
)


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """Open the reviewer database, creating it if needed."""
    config.ensure_dirs()
    conn = sqlite3.connect(db_path or config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, definition in MIGRATIONS:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
