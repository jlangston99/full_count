"""
FILE GUIDE — logo_management/db.py
==================================
SQLite metadata store for Logo Management assets (SIM-354 Phase 1–3 + SIM-536).

Database/manifest is the source of truth for inventory (§4). Asset IDs are
stable UUIDs independent of filename or folder. Phase 2 adds category taxonomy
and many-to-many memberships (no filesystem moves). Phase 3 adds operations /
operation_items history for batch apply (SIM-404) and Operations UI (SIM-406),
plus exact-hash duplicate review (SIM-405). Phase 4 (SIM-536) adds visual
embeddings and near-duplicate variant groups.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.logo_management import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    asset_id        TEXT PRIMARY KEY,
    repository      TEXT NOT NULL,
    current_path    TEXT NOT NULL UNIQUE,
    current_filename TEXT NOT NULL,
    extension       TEXT NOT NULL,
    original_path   TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    content_hash    TEXT,
    size_bytes      INTEGER NOT NULL,
    mtime           REAL NOT NULL,
    width           INTEGER,
    height          INTEGER,
    has_alpha       INTEGER,
    format          TEXT,
    status          TEXT NOT NULL,
    naming_status   TEXT,
    review_status   TEXT,
    folder_tag      TEXT,
    error           TEXT,
    indexed_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_status ON assets(status);
CREATE INDEX IF NOT EXISTS idx_assets_hash ON assets(content_hash);
CREATE INDEX IF NOT EXISTS idx_assets_repo ON assets(repository);
CREATE INDEX IF NOT EXISTS idx_assets_filename ON assets(current_filename);
CREATE INDEX IF NOT EXISTS idx_assets_folder_tag ON assets(folder_tag);
CREATE INDEX IF NOT EXISTS idx_assets_stem_search ON assets(current_filename, status, repository);

CREATE TABLE IF NOT EXISTS scan_runs (
    id              INTEGER PRIMARY KEY,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    status          TEXT NOT NULL,
    roots_scanned   TEXT,
    files_seen      INTEGER NOT NULL DEFAULT 0,
    files_upserted  INTEGER NOT NULL DEFAULT 0,
    files_skipped   INTEGER NOT NULL DEFAULT 0,
    files_errored   INTEGER NOT NULL DEFAULT 0,
    message         TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    category_id     TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    family          TEXT NOT NULL,
    parent_id       TEXT REFERENCES categories(category_id) ON DELETE SET NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_categories_family ON categories(family);
CREATE INDEX IF NOT EXISTS idx_categories_parent ON categories(parent_id);
CREATE INDEX IF NOT EXISTS idx_categories_name ON categories(name);

CREATE TABLE IF NOT EXISTS asset_categories (
    asset_id        TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    category_id     TEXT NOT NULL REFERENCES categories(category_id) ON DELETE CASCADE,
    assigned_at     TEXT NOT NULL,
    PRIMARY KEY (asset_id, category_id)
);
CREATE INDEX IF NOT EXISTS idx_asset_categories_category ON asset_categories(category_id);
CREATE INDEX IF NOT EXISTS idx_asset_categories_asset ON asset_categories(asset_id);

-- Phase 2 proposals (SIM-397 generation + SIM-398 review). Approve → ready_to_apply only; no disk writes.
CREATE TABLE IF NOT EXISTS proposals (
    proposal_id            TEXT PRIMARY KEY,
    asset_id               TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    proposed_filename      TEXT NOT NULL,
    proposed_category_ids  TEXT NOT NULL DEFAULT '[]',
    current_filename       TEXT NOT NULL,
    source                 TEXT NOT NULL DEFAULT 'manual',
    confidence             REAL,
    uncertain              INTEGER NOT NULL DEFAULT 0,
    status                 TEXT NOT NULL,
    collision              INTEGER NOT NULL DEFAULT 0,
    collision_details      TEXT NOT NULL DEFAULT '[]',
    rationale              TEXT,
    assist_json            TEXT,
    reviewer_note          TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    decided_at             TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_proposals_asset ON proposals(asset_id);
CREATE INDEX IF NOT EXISTS idx_proposals_status ON proposals(status);
CREATE INDEX IF NOT EXISTS idx_proposals_filename ON proposals(proposed_filename);
CREATE INDEX IF NOT EXISTS idx_proposals_collision ON proposals(collision);
CREATE INDEX IF NOT EXISTS idx_proposals_status_updated ON proposals(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_proposals_uncertain ON proposals(uncertain);

-- SIM-397: cancellable/monitorable proposal generation jobs (metadata-only).
CREATE TABLE IF NOT EXISTS proposal_runs (
    id                   INTEGER PRIMARY KEY,
    started_at           TEXT NOT NULL,
    finished_at          TEXT,
    status               TEXT NOT NULL,
    scope_status         TEXT,
    scope_repository     TEXT,
    include_protected    INTEGER NOT NULL DEFAULT 0,
    assets_seen          INTEGER NOT NULL DEFAULT 0,
    proposals_upserted   INTEGER NOT NULL DEFAULT 0,
    proposals_skipped    INTEGER NOT NULL DEFAULT 0,
    collisions_flagged   INTEGER NOT NULL DEFAULT 0,
    message              TEXT
);

-- SIM-404 / SIM-406: shared operation history for batch apply + Operations/rollback.
CREATE TABLE IF NOT EXISTS operations (
    operation_id      TEXT PRIMARY KEY,
    action_type       TEXT NOT NULL,
    status            TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT,
    total_items       INTEGER NOT NULL DEFAULT 0,
    applied_count     INTEGER NOT NULL DEFAULT 0,
    failed_count      INTEGER NOT NULL DEFAULT 0,
    skipped_count     INTEGER NOT NULL DEFAULT 0,
    collision_count   INTEGER NOT NULL DEFAULT 0,
    message           TEXT,
    confirm_large     INTEGER NOT NULL DEFAULT 0,
    resume_from       INTEGER NOT NULL DEFAULT 0,
    meta_json         TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_operations_status ON operations(status);
CREATE INDEX IF NOT EXISTS idx_operations_created ON operations(created_at);

CREATE TABLE IF NOT EXISTS operation_items (
    item_id              TEXT PRIMARY KEY,
    operation_id         TEXT NOT NULL REFERENCES operations(operation_id) ON DELETE CASCADE,
    sequence             INTEGER NOT NULL,
    proposal_id          TEXT,
    asset_id             TEXT NOT NULL,
    status               TEXT NOT NULL,
    before_path          TEXT,
    after_path           TEXT,
    before_filename      TEXT,
    after_filename       TEXT,
    before_asset_status  TEXT,
    after_asset_status   TEXT,
    before_category_ids  TEXT NOT NULL DEFAULT '[]',
    after_category_ids   TEXT NOT NULL DEFAULT '[]',
    error                TEXT,
    reversible           INTEGER NOT NULL DEFAULT 1,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_operation_items_op ON operation_items(operation_id, sequence);
CREATE INDEX IF NOT EXISTS idx_operation_items_asset ON operation_items(asset_id);
CREATE INDEX IF NOT EXISTS idx_operation_items_status ON operation_items(status);

-- SIM-405: exact SHA-256 duplicate review (canonical pick; no file deletion).
CREATE TABLE IF NOT EXISTS duplicate_decisions (
    content_hash         TEXT PRIMARY KEY,
    canonical_asset_id   TEXT REFERENCES assets(asset_id) ON DELETE SET NULL,
    mark_others          TEXT,
    note                 TEXT,
    reviewed_at          TEXT,
    updated_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_duplicate_decisions_canonical
    ON duplicate_decisions(canonical_asset_id);

CREATE TABLE IF NOT EXISTS duplicate_member_roles (
    asset_id             TEXT PRIMARY KEY REFERENCES assets(asset_id) ON DELETE CASCADE,
    content_hash         TEXT NOT NULL,
    role                 TEXT NOT NULL,
    duplicate_of         TEXT REFERENCES assets(asset_id) ON DELETE SET NULL,
    decided_at           TEXT NOT NULL,
    note                 TEXT
);
CREATE INDEX IF NOT EXISTS idx_duplicate_member_roles_hash
    ON duplicate_member_roles(content_hash);
CREATE INDEX IF NOT EXISTS idx_duplicate_member_roles_of
    ON duplicate_member_roles(duplicate_of);

-- SIM-407: Import Logos sessions (scan → detect → queue → preview → apply).
CREATE TABLE IF NOT EXISTS import_sessions (
    session_id       TEXT PRIMARY KEY,
    status           TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    started_at       TEXT,
    finished_at      TEXT,
    sources_json     TEXT NOT NULL DEFAULT '[]',
    use_new_library  INTEGER NOT NULL DEFAULT 0,
    summary_json     TEXT NOT NULL DEFAULT '{}',
    message          TEXT,
    operation_id     TEXT
);
CREATE INDEX IF NOT EXISTS idx_import_sessions_status ON import_sessions(status);
CREATE INDEX IF NOT EXISTS idx_import_sessions_created ON import_sessions(created_at);

CREATE TABLE IF NOT EXISTS import_session_items (
    item_id            TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL REFERENCES import_sessions(session_id) ON DELETE CASCADE,
    sequence           INTEGER NOT NULL,
    source_path        TEXT NOT NULL,
    asset_id           TEXT,
    linked_asset_id    TEXT,
    detect_status      TEXT NOT NULL,
    needs_copy         INTEGER NOT NULL DEFAULT 0,
    target_path        TEXT,
    target_filename    TEXT,
    proposal_id        TEXT,
    apply_status       TEXT,
    error              TEXT,
    content_hash       TEXT,
    protected_match    INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_import_items_session ON import_session_items(session_id, sequence);
CREATE INDEX IF NOT EXISTS idx_import_items_detect ON import_session_items(detect_status);
CREATE INDEX IF NOT EXISTS idx_import_items_apply ON import_session_items(apply_status);

-- SIM-536: visual embeddings + near-duplicate (variant) groups.
CREATE TABLE IF NOT EXISTS asset_embeddings (
    content_hash     TEXT PRIMARY KEY,
    backend          TEXT NOT NULL,
    feature_dim      INTEGER NOT NULL,
    embedding        BLOB NOT NULL,
    sample_path      TEXT,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_embeddings_backend
    ON asset_embeddings(backend, feature_dim);

CREATE TABLE IF NOT EXISTS variant_groups (
    group_id             TEXT PRIMARY KEY,
    member_hashes        TEXT NOT NULL,
    member_hash_count    INTEGER NOT NULL,
    max_similarity       REAL,
    built_at             TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_variant_groups_count
    ON variant_groups(member_hash_count);

CREATE TABLE IF NOT EXISTS variant_decisions (
    group_id             TEXT PRIMARY KEY,
    canonical_asset_id   TEXT REFERENCES assets(asset_id) ON DELETE SET NULL,
    mark_others          TEXT,
    note                 TEXT,
    reviewed_at          TEXT,
    updated_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_variant_decisions_canonical
    ON variant_decisions(canonical_asset_id);

CREATE TABLE IF NOT EXISTS variant_member_roles (
    asset_id             TEXT PRIMARY KEY REFERENCES assets(asset_id) ON DELETE CASCADE,
    group_id             TEXT NOT NULL,
    role                 TEXT NOT NULL,
    duplicate_of         TEXT REFERENCES assets(asset_id) ON DELETE SET NULL,
    decided_at           TEXT NOT NULL,
    note                 TEXT
);
CREATE INDEX IF NOT EXISTS idx_variant_member_roles_group
    ON variant_member_roles(group_id);
CREATE INDEX IF NOT EXISTS idx_variant_member_roles_of
    ON variant_member_roles(duplicate_of);

CREATE TABLE IF NOT EXISTS organize_variant_splits (
    asset_id     TEXT PRIMARY KEY,
    group_id     TEXT NOT NULL,
    split_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_organize_variant_splits_group
    ON organize_variant_splits(group_id);

CREATE TABLE IF NOT EXISTS organize_variant_edits (
    group_id     TEXT PRIMARY KEY,
    edited_at    TEXT NOT NULL
);

-- SIM-539: soft-match duplicate review (exact_name / same_size / size_stem).
CREATE TABLE IF NOT EXISTS soft_duplicate_decisions (
    group_id             TEXT PRIMARY KEY,
    match_type           TEXT NOT NULL,
    group_key            TEXT NOT NULL,
    canonical_asset_id   TEXT REFERENCES assets(asset_id) ON DELETE SET NULL,
    mark_others          TEXT,
    note                 TEXT,
    reviewed_at          TEXT,
    updated_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_soft_duplicate_decisions_canonical
    ON soft_duplicate_decisions(canonical_asset_id);
CREATE INDEX IF NOT EXISTS idx_soft_duplicate_decisions_type
    ON soft_duplicate_decisions(match_type);

CREATE TABLE IF NOT EXISTS soft_duplicate_member_roles (
    group_id             TEXT NOT NULL,
    asset_id             TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    role                 TEXT NOT NULL,
    duplicate_of         TEXT REFERENCES assets(asset_id) ON DELETE SET NULL,
    decided_at           TEXT NOT NULL,
    note                 TEXT,
    PRIMARY KEY (group_id, asset_id)
);
CREATE INDEX IF NOT EXISTS idx_soft_duplicate_member_roles_asset
    ON soft_duplicate_member_roles(asset_id);
CREATE INDEX IF NOT EXISTS idx_soft_duplicate_member_roles_of
    ON soft_duplicate_member_roles(duplicate_of);

-- SIM-542: persist assist suggestion snapshots + accept/reject across sessions.
CREATE TABLE IF NOT EXISTS suggestion_decisions (
    decision_key         TEXT PRIMARY KEY,
    asset_id             TEXT,
    content_hash         TEXT,
    filename             TEXT NOT NULL,
    status               TEXT NOT NULL,
    suggested_name       TEXT,
    folders_json         TEXT NOT NULL DEFAULT '[]',
    category_ids_json    TEXT NOT NULL DEFAULT '[]',
    applied_folders_json TEXT NOT NULL DEFAULT '[]',
    ocr_text             TEXT,
    low_confidence       INTEGER NOT NULL DEFAULT 0,
    llm_used             INTEGER NOT NULL DEFAULT 0,
    proposal_id          TEXT,
    source_path          TEXT,
    updated_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_suggestion_decisions_asset
    ON suggestion_decisions(asset_id);
CREATE INDEX IF NOT EXISTS idx_suggestion_decisions_hash
    ON suggestion_decisions(content_hash);
CREATE INDEX IF NOT EXISTS idx_suggestion_decisions_status
    ON suggestion_decisions(status);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """Idempotent ADD COLUMN for upgrades of existing SQLite files."""
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    names = {row[1] for row in rows}
    if column not in names:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    config.ensure_dirs()
    conn = sqlite3.connect(str(db_path or config.DB_PATH), timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    # SIM-537: assist metadata on proposals (existing DBs need ALTER).
    _ensure_column(conn, "proposals", "assist_json", "assist_json TEXT")
    # Seed default taxonomy on first connect (idempotent).
    from backend.logo_management import categories as categories_mod

    inserted = categories_mod.ensure_default_categories(conn)
    if inserted:
        conn.commit()
    return conn


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
