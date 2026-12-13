"""
FILE GUIDE — logo_management/learned_examples.py
================================================
SIM-563: every Organize approve / edit / reject becomes a labeled example
immediately. Approve/edit add the logo embedding under the folders that
were chosen. Reject stores a similarity-weighted negative. Undo/rollback
removes examples created by that operation. A full folder-index rebuild
keeps these labels.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.logo_management import config, db

SOURCE_APPROVED = "approved"
SOURCE_EDITED = "edited"
SOURCE_REJECTED = "rejected"
SESSION_META = "learned_session_count"

SCHEMA = """
CREATE TABLE IF NOT EXISTS learned_examples (
    example_id     TEXT PRIMARY KEY,
    content_hash   TEXT NOT NULL,
    source         TEXT NOT NULL,
    folders_json   TEXT NOT NULL DEFAULT '[]',
    embedding      BLOB,
    feature_dim    INTEGER,
    backend        TEXT,
    decision_at    TEXT NOT NULL,
    operation_id   TEXT,
    proposal_id    TEXT,
    asset_id       TEXT,
    source_path    TEXT
);
CREATE INDEX IF NOT EXISTS idx_learned_examples_hash
    ON learned_examples(content_hash);
CREATE INDEX IF NOT EXISTS idx_learned_examples_op
    ON learned_examples(operation_id);
CREATE INDEX IF NOT EXISTS idx_learned_examples_proposal
    ON learned_examples(proposal_id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_table(conn) -> None:
    conn.executescript(SCHEMA)


def _folder_names(folders: list | None) -> list[str]:
    out: list[str] = []
    for item in folders or []:
        if isinstance(item, dict):
            name = item.get("folder") or item.get("name")
        else:
            name = item
        text = str(name or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _embed(path: str | Path | None):
    if not path:
        return None, None, None
    file_path = Path(path)
    if not file_path.is_file():
        return None, None, None
    try:
        from backend.logo_management import embed_index

        vec = embed_index.extract_features(file_path)
        if vec is None:
            return None, None, None
        backend = "clip" if embed_index.clip_available() else "handcrafted"
        return vec, int(vec.shape[0]), backend
    except Exception:
        return None, None, None


def session_count(db_path: Path | None = None, conn=None) -> int:
    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        ensure_table(connection)
        raw = db.get_meta(connection, SESSION_META, "0") or "0"
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            return 0
    finally:
        if owns:
            connection.close()


def _bump_session(conn) -> int:
    count = session_count(conn=conn) + 1
    db.set_meta(conn, SESSION_META, str(count))
    return count


def _theme_folder_names() -> dict[str, str]:
    root = Path(config.NEW_LIBRARY_ROOT)
    names: dict[str, str] = {}
    if not root.is_dir():
        return names
    try:
        for entry in root.iterdir():
            if entry.is_dir():
                names[entry.name.lower()] = entry.name
    except OSError:
        return names
    return names


def _resolve_labels(folders: list | None) -> list[str]:
    labels = _folder_names(folders)
    theme = _theme_folder_names()
    resolved: list[str] = []
    for label in labels:
        mapped = theme.get(label.lower(), label)
        if mapped not in resolved:
            resolved.append(mapped)
    return resolved


def add_example(
    *,
    source: str,
    content_hash: str | None,
    folders: list | None,
    source_path: str | Path | None = None,
    proposal_id: str | None = None,
    asset_id: str | None = None,
    operation_id: str | None = None,
    db_path: Path | None = None,
    conn=None,
) -> dict[str, Any] | None:
    if source not in {SOURCE_APPROVED, SOURCE_EDITED, SOURCE_REJECTED}:
        return None
    key = (content_hash or "").strip().lower()
    labels = _resolve_labels(folders)
    if not key or not labels:
        return None
    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        ensure_table(connection)
        replaced = 0
        if proposal_id:
            cur = connection.execute(
                "DELETE FROM learned_examples WHERE proposal_id = ?",
                (proposal_id,),
            )
            replaced = int(cur.rowcount or 0)
        vec, dim, backend = _embed(source_path)
        blob = None
        if vec is not None:
            blob = vec.astype("float32").tobytes()
        example_id = str(uuid.uuid4())
        connection.execute(
            """
            INSERT INTO learned_examples (
                example_id, content_hash, source, folders_json, embedding,
                feature_dim, backend, decision_at, operation_id, proposal_id,
                asset_id, source_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                example_id,
                key,
                source,
                json.dumps(labels, separators=(",", ":")),
                blob,
                dim,
                backend,
                _now(),
                operation_id,
                proposal_id,
                asset_id,
                str(source_path or ""),
            ),
        )
        if replaced == 0:
            _bump_session(connection)
        if owns:
            connection.commit()
        return get_example(example_id, conn=connection)
    finally:
        if owns:
            connection.close()


def get_example(example_id: str, *, conn=None, db_path: Path | None = None) -> dict[str, Any] | None:
    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        ensure_table(connection)
        row = connection.execute(
            "SELECT * FROM learned_examples WHERE example_id = ?",
            (example_id,),
        ).fetchone()
        return _row(row)
    finally:
        if owns:
            connection.close()


def _row(row) -> dict[str, Any] | None:
    if row is None:
        return None
    try:
        folders = json.loads(row["folders_json"] or "[]")
    except json.JSONDecodeError:
        folders = []
    return {
        "example_id": row["example_id"],
        "content_hash": row["content_hash"],
        "source": row["source"],
        "folders": folders if isinstance(folders, list) else [],
        "embedding": row["embedding"],
        "feature_dim": row["feature_dim"],
        "backend": row["backend"],
        "decision_at": row["decision_at"],
        "operation_id": row["operation_id"],
        "proposal_id": row["proposal_id"],
        "asset_id": row["asset_id"],
        "source_path": row["source_path"] or "",
    }


def list_examples(
    *,
    db_path: Path | None = None,
    conn=None,
    source: str | None = None,
) -> list[dict[str, Any]]:
    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        ensure_table(connection)
        if source:
            rows = connection.execute(
                "SELECT * FROM learned_examples WHERE source = ? ORDER BY decision_at",
                (source,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM learned_examples ORDER BY decision_at"
            ).fetchall()
        return [item for item in (_row(row) for row in rows) if item]
    finally:
        if owns:
            connection.close()


def attach_operation(
    operation_id: str,
    proposal_ids: list[str],
    *,
    db_path: Path | None = None,
    conn=None,
) -> int:
    ids = [str(x) for x in proposal_ids if x]
    if not operation_id or not ids:
        return 0
    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        ensure_table(connection)
        placeholders = ",".join("?" for _ in ids)
        cur = connection.execute(
            f"""
            UPDATE learned_examples
            SET operation_id = ?
            WHERE proposal_id IN ({placeholders})
              AND (operation_id IS NULL OR operation_id = '')
            """,
            [operation_id, *ids],
        )
        if owns:
            connection.commit()
        return int(cur.rowcount or 0)
    finally:
        if owns:
            connection.close()


def remove_for_operation(
    operation_id: str,
    *,
    db_path: Path | None = None,
    conn=None,
) -> int:
    if not operation_id:
        return 0
    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        ensure_table(connection)
        cur = connection.execute(
            "DELETE FROM learned_examples WHERE operation_id = ?",
            (operation_id,),
        )
        if owns:
            connection.commit()
        return int(cur.rowcount or 0)
    finally:
        if owns:
            connection.close()


def learn_from_proposal(
    *,
    action: str,
    proposal: dict[str, Any],
    asset: dict[str, Any] | None = None,
    edited: bool = False,
    db_path: Path | None = None,
    conn=None,
) -> dict[str, Any] | None:
    asset = asset or {}
    assist = proposal.get("assist") or {}
    folders: list[Any] = []
    if action == "approve":
        folders = list(proposal.get("proposed_categories") or [])
        if not _folder_names(folders):
            folders = list(assist.get("folders") or [])
        source = SOURCE_EDITED if edited else SOURCE_APPROVED
    elif action == "reject":
        folders = list(assist.get("folders") or [])
        if not _folder_names(folders):
            folders = list(proposal.get("proposed_categories") or [])
        source = SOURCE_REJECTED
    else:
        return None
    return add_example(
        source=source,
        content_hash=asset.get("content_hash") or proposal.get("content_hash"),
        folders=folders,
        source_path=asset.get("current_path") or proposal.get("current_path"),
        proposal_id=proposal.get("proposal_id"),
        asset_id=proposal.get("asset_id") or asset.get("asset_id"),
        db_path=db_path,
        conn=conn,
    )


def rescore_pending_proposals(*, db_path: Path | None = None) -> int:
    """Re-score remaining pending/uncertain proposals after a decision."""
    from backend.logo_management import folder_embed_index, proposals, suggest_assist

    conn = db.connect(db_path)
    updated = 0
    try:
        index = folder_embed_index.FolderEmbedIndex()
        try:
            index.load()
        except Exception:
            pass
        rows = conn.execute(
            """
            SELECT p.*, a.current_path, a.content_hash, a.current_filename
            FROM proposals p
            JOIN assets a ON a.asset_id = p.asset_id
            WHERE p.status IN (?, ?)
            """,
            (proposals.STATUS_PENDING, proposals.STATUS_UNCERTAIN),
        ).fetchall()
        for row in rows:
            path = Path(row["current_path"] or "")
            if not path.is_file():
                continue
            try:
                assist = suggest_assist.assist_for_image(path, index=index)
            except Exception:
                continue
            meta = assist.to_meta()
            conn.execute(
                "UPDATE proposals SET assist_json = ?, updated_at = ? WHERE proposal_id = ?",
                (json.dumps(meta, separators=(",", ":")), _now(), row["proposal_id"]),
            )
            updated += 1
        conn.commit()
        return updated
    finally:
        conn.close()


def replay_accuracy(
    decisions: list[dict[str, Any]],
    *,
    score_fn,
) -> dict[str, Any]:
    """Replay decisions in order; report accuracy before each learn step."""
    hits = 0
    total = 0
    curve: list[dict[str, Any]] = []
    for i, decision in enumerate(decisions):
        expected = set(_folder_names(decision.get("expected_folders") or decision.get("folders")))
        ranked = score_fn(decision, i) or []
        top = []
        for item in ranked:
            name = item[0] if isinstance(item, (tuple, list)) else item.get("folder")
            if name:
                top.append(str(name))
        total += 1
        ok = bool(expected and top and top[0] in expected)
        if ok:
            hits += 1
        curve.append({"step": i + 1, "correct": ok, "accuracy": hits / total})
    return {
        "steps": total,
        "correct": hits,
        "accuracy": (hits / total) if total else 0.0,
        "curve": curve,
        "rose": bool(curve) and curve[-1]["accuracy"] >= curve[0]["accuracy"],
    }
