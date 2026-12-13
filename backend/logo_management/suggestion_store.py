"""
FILE GUIDE — logo_management/suggestion_store.py
================================================
SIM-542: Persist organize-assist suggestion snapshots + accept/reject decisions.

Mirrors standalone logo tools `suggestion_store.py`, but lives in the Logo
Management SQLite DB (keyed by content_hash, with asset_id fallback) so
approve/reject survives regenerate and session restarts. Later refine
passes reuse those decisions when similar filename tokens appear.
Core Organize never requires this table — generation still works when empty.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from backend.logo_management import config, db

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_DEFERRED = "deferred"
STATUS_SKIPPED = "skipped"
STATUS_EDITED = "edited"

DECISION_STATUSES = frozenset(
    {
        STATUS_PENDING,
        STATUS_APPROVED,
        STATUS_REJECTED,
        STATUS_DEFERRED,
        STATUS_SKIPPED,
        STATUS_EDITED,
    }
)

# Regenerating proposals should not overwrite these human decisions.
SKIP_REGENERATE_STATUSES = frozenset({STATUS_APPROVED, STATUS_REJECTED})


def _dump(value: Any) -> str:
    return json.dumps(value if value is not None else [], separators=(",", ":"))


def _load_list(raw: str | None) -> list:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else []


def decision_key(*, content_hash: str | None = None, asset_id: str | None = None) -> str | None:
    """Stable key: prefer content hash, else asset id."""
    ch = (content_hash or "").strip().lower()
    if ch:
        return f"hash:{ch}"
    aid = (asset_id or "").strip()
    if aid:
        return f"asset:{aid}"
    return None


def _row_to_record(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "decision_key": row["decision_key"],
        "asset_id": row["asset_id"],
        "content_hash": row["content_hash"],
        "filename": row["filename"],
        "status": row["status"],
        "suggested_name": row["suggested_name"] or "",
        "folders": _load_list(row["folders_json"]),
        "category_ids": _load_list(row["category_ids_json"]),
        "applied_folders": _load_list(row["applied_folders_json"]),
        "ocr_text": row["ocr_text"] or "",
        "low_confidence": bool(row["low_confidence"]),
        "llm_used": bool(row["llm_used"]),
        "proposal_id": row["proposal_id"],
        "source_path": row["source_path"] or "",
        "updated_at": row["updated_at"],
    }


def get(
    *,
    content_hash: str | None = None,
    asset_id: str | None = None,
    db_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any] | None:
    key = decision_key(content_hash=content_hash, asset_id=asset_id)
    if not key:
        return None
    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        row = connection.execute(
            "SELECT * FROM suggestion_decisions WHERE decision_key = ?",
            (key,),
        ).fetchone()
        if row is None and asset_id and not (content_hash or "").strip():
            row = connection.execute(
                "SELECT * FROM suggestion_decisions WHERE asset_id = ? "
                "ORDER BY updated_at DESC LIMIT 1",
                (asset_id,),
            ).fetchone()
        return _row_to_record(row)
    finally:
        if owns:
            connection.close()


def put(
    *,
    filename: str,
    status: str = STATUS_PENDING,
    asset_id: str | None = None,
    content_hash: str | None = None,
    suggested_name: str = "",
    folders: list | None = None,
    category_ids: list | None = None,
    applied_folders: list | None = None,
    ocr_text: str = "",
    low_confidence: bool = False,
    llm_used: bool = False,
    proposal_id: str | None = None,
    source_path: str = "",
    force: bool = False,
    db_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any] | None:
    """
    Upsert a suggestion snapshot. By default does not overwrite approved/rejected.
    """
    key = decision_key(content_hash=content_hash, asset_id=asset_id)
    if not key or not filename:
        return None
    if status not in DECISION_STATUSES:
        status = STATUS_PENDING

    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        existing = connection.execute(
            "SELECT status FROM suggestion_decisions WHERE decision_key = ?",
            (key,),
        ).fetchone()
        if (
            existing
            and existing["status"] in SKIP_REGENERATE_STATUSES
            and not force
            and status == STATUS_PENDING
        ):
            return get(content_hash=content_hash, asset_id=asset_id, conn=connection)

        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        connection.execute(
            """
            INSERT INTO suggestion_decisions (
                decision_key, asset_id, content_hash, filename, status,
                suggested_name, folders_json, category_ids_json, applied_folders_json,
                ocr_text, low_confidence, llm_used, proposal_id, source_path, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(decision_key) DO UPDATE SET
                asset_id = excluded.asset_id,
                content_hash = COALESCE(excluded.content_hash, suggestion_decisions.content_hash),
                filename = excluded.filename,
                status = excluded.status,
                suggested_name = excluded.suggested_name,
                folders_json = excluded.folders_json,
                category_ids_json = excluded.category_ids_json,
                applied_folders_json = excluded.applied_folders_json,
                ocr_text = excluded.ocr_text,
                low_confidence = excluded.low_confidence,
                llm_used = excluded.llm_used,
                proposal_id = COALESCE(excluded.proposal_id, suggestion_decisions.proposal_id),
                source_path = excluded.source_path,
                updated_at = excluded.updated_at
            """,
            (
                key,
                asset_id,
                (content_hash or "").strip().lower() or None,
                filename,
                status,
                suggested_name or "",
                _dump(folders or []),
                _dump(category_ids or []),
                _dump(applied_folders or []),
                ocr_text or "",
                1 if low_confidence else 0,
                1 if llm_used else 0,
                proposal_id,
                source_path or "",
                now,
            ),
        )
        if owns:
            connection.commit()
        return get(content_hash=content_hash, asset_id=asset_id, conn=connection)
    finally:
        if owns:
            connection.close()


def mark_decision(
    *,
    status: str,
    content_hash: str | None = None,
    asset_id: str | None = None,
    applied_folders: list | None = None,
    proposal_id: str | None = None,
    filename: str | None = None,
    suggested_name: str | None = None,
    category_ids: list | None = None,
    folders: list | None = None,
    ocr_text: str | None = None,
    low_confidence: bool | None = None,
    llm_used: bool | None = None,
    source_path: str | None = None,
    db_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any] | None:
    """Record accept/reject/defer for a suggestion across sessions."""
    if status not in DECISION_STATUSES:
        raise ValueError(f"Invalid suggestion status: {status}")

    key = decision_key(content_hash=content_hash, asset_id=asset_id)
    if not key:
        return None

    owns = conn is None
    connection = conn or db.connect(db_path)
    try:
        existing = get(content_hash=content_hash, asset_id=asset_id, conn=connection)
        return put(
            filename=filename
            or (existing or {}).get("filename")
            or (asset_id or key),
            status=status,
            asset_id=asset_id or (existing or {}).get("asset_id"),
            content_hash=content_hash or (existing or {}).get("content_hash"),
            suggested_name=(
                suggested_name
                if suggested_name is not None
                else (existing or {}).get("suggested_name", "")
            ),
            folders=folders if folders is not None else (existing or {}).get("folders"),
            category_ids=(
                category_ids
                if category_ids is not None
                else (existing or {}).get("category_ids")
            ),
            applied_folders=(
                applied_folders
                if applied_folders is not None
                else (existing or {}).get("applied_folders")
            ),
            ocr_text=ocr_text if ocr_text is not None else (existing or {}).get("ocr_text", ""),
            low_confidence=(
                low_confidence
                if low_confidence is not None
                else bool((existing or {}).get("low_confidence"))
            ),
            llm_used=llm_used if llm_used is not None else bool((existing or {}).get("llm_used")),
            proposal_id=proposal_id or (existing or {}).get("proposal_id"),
            source_path=(
                source_path
                if source_path is not None
                else (existing or {}).get("source_path", "")
            ),
            force=True,
            conn=connection,
        )
    finally:
        if owns:
            connection.commit()
            connection.close()


LEARNING_STATUSES = frozenset({STATUS_APPROVED, STATUS_REJECTED, STATUS_EDITED})


def list_learning_records(
    *,
    db_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Approved/rejected/edited snapshots used as later suggestion evidence."""
    owns = conn is None
    try:
        connection = conn or db.connect(db_path)
    except Exception:
        return []
    try:
        rows = connection.execute(
            "SELECT * FROM suggestion_decisions WHERE status IN (?, ?, ?) "
            "ORDER BY updated_at DESC",
            (STATUS_APPROVED, STATUS_REJECTED, STATUS_EDITED),
        ).fetchall()
        return [rec for rec in (_row_to_record(row) for row in rows) if rec]
    except Exception:
        return []
    finally:
        if owns:
            try:
                connection.close()
            except Exception:
                pass


def should_skip_regenerate(
    *,
    content_hash: str | None = None,
    asset_id: str | None = None,
    db_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
) -> bool:
    record = get(
        content_hash=content_hash,
        asset_id=asset_id,
        db_path=db_path,
        conn=conn,
    )
    return bool(record and record.get("status") in SKIP_REGENERATE_STATUSES)


def record_from_assist(
    *,
    asset: dict[str, Any],
    proposal_id: str | None,
    assist: dict[str, Any] | None,
    proposed_filename: str | None = None,
    proposed_category_ids: list | None = None,
    db_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any] | None:
    """Snapshot an assist result as pending (or leave approved/rejected alone)."""
    assist = assist or {}
    return put(
        filename=asset.get("current_filename") or proposed_filename or "",
        status=STATUS_PENDING,
        asset_id=asset.get("asset_id"),
        content_hash=asset.get("content_hash"),
        suggested_name=assist.get("suggested_name")
        or (Path(proposed_filename).stem if proposed_filename else ""),
        folders=assist.get("folders") or [],
        category_ids=proposed_category_ids or assist.get("category_ids") or [],
        ocr_text=assist.get("ocr_text") or "",
        low_confidence=bool(assist.get("low_confidence")),
        llm_used=bool(assist.get("llm_used")),
        proposal_id=proposal_id,
        source_path=asset.get("current_path") or "",
        db_path=db_path,
        conn=conn,
    )


def record_proposal_decision(
    *,
    action: str,
    proposal: dict[str, Any],
    asset: dict[str, Any] | None = None,
    db_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any] | None:
    """Map proposal approve/reject/defer onto suggestion_decisions."""
    action_map = {
        "approve": STATUS_APPROVED,
        "reject": STATUS_REJECTED,
        "defer": STATUS_DEFERRED,
    }
    status = action_map.get(action)
    if not status:
        return None

    asset = asset or {}
    assist = proposal.get("assist") or {}
    folders = assist.get("folders") or []
    applied = []
    if status == STATUS_APPROVED:
        applied = [f.get("folder") for f in folders if isinstance(f, dict) and f.get("folder")]
        if not applied and proposal.get("proposed_categories"):
            applied = [
                c.get("name")
                for c in proposal["proposed_categories"]
                if isinstance(c, dict) and c.get("name")
            ]

    return mark_decision(
        status=status,
        content_hash=asset.get("content_hash") or proposal.get("content_hash"),
        asset_id=proposal.get("asset_id") or asset.get("asset_id"),
        filename=asset.get("current_filename")
        or proposal.get("current_filename")
        or proposal.get("proposed_filename"),
        suggested_name=assist.get("suggested_name")
        or Path(proposal.get("proposed_filename") or "").stem,
        folders=folders,
        category_ids=proposal.get("proposed_category_ids"),
        applied_folders=applied,
        ocr_text=assist.get("ocr_text"),
        low_confidence=assist.get("low_confidence"),
        llm_used=assist.get("llm_used"),
        proposal_id=proposal.get("proposal_id"),
        source_path=asset.get("current_path") or proposal.get("current_path") or "",
        db_path=db_path,
        conn=conn,
    )


def llm_refine_settings(db_path: Path | None = None) -> dict[str, Any]:
    """Effective feature flag + local CLIP status (flag default OFF)."""
    from backend.logo_management import clip_text

    flag = bool(config.LLM_REFINE_ENABLED)
    model = config.LLM_MODEL
    base_url = config.LLM_BASE_URL
    try:
        saved = config.load_settings(db_path)
        llm = saved.get("llm_refine") if isinstance(saved.get("llm_refine"), dict) else {}
        if "enabled" in llm:
            flag = bool(llm.get("enabled"))
        saved_model = str(llm.get("model") or "").strip()
        saved_base = str(llm.get("base_url") or "").strip()
        if saved_model and saved_model not in {"gpt-4o-mini", "gpt-4o"}:
            model = saved_model
        if saved_base and saved_base not in {
            "https://api.openai.com/v1",
            "https://api.openai.com/v1/",
        }:
            base_url = saved_base
    except Exception:  # noqa: BLE001
        pass

    local_ready = bool(clip_text.local_refine_available())
    runtime_ok = bool(clip_text.runtime_available())
    return {
        "llm_refine_default": False,
        "llm_refine_enabled": flag,
        "llm_api_key_configured": False,
        "llm_local_ready": local_ready,
        "llm_backend": "clip-local",
        "llm_refine_available": bool(flag and runtime_ok),
        "llm_model": model or "clip-vit-base-patch32",
        "llm_base_url": base_url or "local",
    }


def resolve_llm_refine(requested: bool, *, db_path: Path | None = None) -> bool:
    """Request wins only when the feature flag is on and local CLIP is ready."""
    if not requested:
        return False
    settings = llm_refine_settings(db_path=db_path)
    return bool(settings["llm_refine_available"])


def set_llm_refine_enabled(enabled: bool, db_path: Path | None = None) -> dict[str, Any]:
    """Persist feature flag via LM Settings. Refine runs locally in-game."""
    current = config.load_settings(db_path)
    payload = {
        "new_library_root": current.get("new_library_root"),
        "convert": current.get("convert"),
        "llm_refine": {
            **(current.get("llm_refine") or {}),
            "enabled": bool(enabled),
        },
    }
    config.save_settings(payload, db_path=db_path)
    return llm_refine_settings(db_path=db_path)
