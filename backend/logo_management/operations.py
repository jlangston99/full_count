"""
FILE GUIDE — logo_management/operations.py
==========================================
SIM-406 Operations history / progress / export / safe rollback.

Shared writer API used by SIM-404 apply.py (conn-first helpers) and by
SIM-407 import later. Monitor UX, pause/resume/cancel flags, reconcile,
export, and guarded rollback live here.

Conn-first writer contract (SIM-404):
  create_operation(conn, action_type=..., ...)
  add_operation_item(conn, operation_id=..., ...)
  update_operation(conn, operation_id, ...)
  update_operation_item(conn, item_id, ...)
  get_operation(conn, operation_id)  # also high-level get_operation(id, db_path=)
  recount_operation(conn, operation_id)
"""

from __future__ import annotations

import csv
import io
import json
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.logo_management import config, db

# --- Status aliases (OP_* for SIM-404; STATUS_* for monitor/rollback) ---
OP_PENDING = STATUS_PENDING = "pending"
OP_RUNNING = STATUS_RUNNING = "running"
OP_PAUSED = STATUS_PAUSED = "paused"
OP_COMPLETED = STATUS_COMPLETED = "completed"
OP_FAILED = STATUS_FAILED = "failed"
OP_CANCELLED = STATUS_CANCELLED = "cancelled"
OP_ROLLING_BACK = STATUS_ROLLING_BACK = "rolling_back"
OP_ROLLED_BACK = STATUS_ROLLED_BACK = "rolled_back"

ITEM_PENDING = "pending"
ITEM_APPLIED = "applied"
ITEM_FAILED = "failed"
ITEM_SKIPPED = "skipped"
ITEM_BLOCKED = "blocked"
ITEM_CANCELLED = "cancelled"
ITEM_ROLLED_BACK = "rolled_back"

ACTION_ORGANIZE_APPLY = "organize_apply"
ACTION_APPLY_RENAME_MOVE = ACTION_ORGANIZE_APPLY  # alias
ACTION_IMPORT_APPLY = "import_apply"
ACTION_ROLLBACK = "rollback"
ACTION_CATEGORY_MEMBERSHIP = "category_membership"
ACTION_SCAN = "scan"
ACTION_PROPOSAL_GENERATE = "proposal_generate"
ACTION_DUPLICATE_DELETE = "duplicate_delete"
ACTION_CONVERT_PNG = "convert_png"

ACTIVE_STATUSES = frozenset({OP_PENDING, OP_RUNNING, OP_PAUSED, OP_ROLLING_BACK})
TERMINAL_STATUSES = frozenset({OP_COMPLETED, OP_FAILED, OP_CANCELLED, OP_ROLLED_BACK})
REVERSIBLE_ACTIONS = frozenset(
    {ACTION_ORGANIZE_APPLY, ACTION_CATEGORY_MEMBERSHIP, ACTION_IMPORT_APPLY}
)

_control_lock = threading.Lock()
_live_controls: dict[str, dict[str, Any]] = {}


class OperationError(Exception):
    """User-facing operations / rollback error."""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [str(x) for x in data]


def _dump_json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, separators=(",", ":"), sort_keys=True)


def _meta_from_row(row) -> dict[str, Any]:
    raw = row["meta_json"] if row is not None and "meta_json" in row.keys() else "{}"
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _asset_category_ids(conn: sqlite3.Connection, asset_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT category_id FROM asset_categories WHERE asset_id = ? ORDER BY category_id",
        (asset_id,),
    ).fetchall()
    return [r["category_id"] for r in rows]


def _serialize_item(row) -> dict[str, Any]:
    return {
        "item_id": row["item_id"],
        "operation_id": row["operation_id"],
        "sequence": int(row["sequence"]),
        "proposal_id": row["proposal_id"],
        "asset_id": row["asset_id"],
        "status": row["status"],
        "before_path": row["before_path"],
        "after_path": row["after_path"],
        "before_filename": row["before_filename"],
        "after_filename": row["after_filename"],
        "before_asset_status": row["before_asset_status"],
        "after_asset_status": row["after_asset_status"],
        "before_category_ids": _parse_json_list(row["before_category_ids"]),
        "after_category_ids": _parse_json_list(row["after_category_ids"]),
        "error": row["error"],
        "reversible": bool(row["reversible"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _item_counts(conn: sqlite3.Connection, operation_id: str) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT status, COUNT(*) AS c FROM operation_items
        WHERE operation_id = ? GROUP BY status
        """,
        (operation_id,),
    ).fetchall()
    counts: dict[str, int] = {
        "pending": 0,
        "applied": 0,
        "failed": 0,
        "skipped": 0,
        "blocked": 0,
        "cancelled": 0,
        "rolled_back": 0,
    }
    for row in rows:
        counts[str(row["status"])] = int(row["c"])
    return counts


def _not_reversible_reason(row, meta: dict[str, Any], applied: int) -> str | None:
    status = row["status"]
    if status == OP_ROLLED_BACK:
        return "Already rolled back."
    if status in ACTIVE_STATUSES:
        return "Operation still in progress — wait for completion or cancel first."
    if status not in {OP_COMPLETED, OP_FAILED}:
        return f"Status {status} is not rollback-eligible."
    if row["action_type"] not in REVERSIBLE_ACTIONS:
        return f"Action type {row['action_type']} is not reversible."
    if meta.get("reversible") is False:
        return "Marked not reversible."
    if applied <= 0:
        return "No applied items to reverse."
    if meta.get("rolled_back_by"):
        return "Already rolled back."
    return None


def _serialize_operation(row, *, items_summary: dict[str, int] | None = None) -> dict[str, Any]:
    meta = _meta_from_row(row)
    status = row["status"]
    total = int(row["total_items"] or 0)
    applied = int(row["applied_count"] or 0)
    failed = int(row["failed_count"] or 0)
    skipped = int(row["skipped_count"] or 0)
    progress_current = applied + failed + skipped + int((items_summary or {}).get("blocked", 0) or 0)
    if items_summary:
        progress_current = (
            items_summary.get("applied", 0)
            + items_summary.get("failed", 0)
            + items_summary.get("skipped", 0)
            + items_summary.get("blocked", 0)
            + items_summary.get("cancelled", 0)
            + items_summary.get("rolled_back", 0)
        )
    can_rollback = (
        _not_reversible_reason(row, meta, applied) is None and status == OP_COMPLETED and applied > 0
    )
    return {
        "operation_id": row["operation_id"],
        "action_type": row["action_type"],
        "status": status,
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "total_items": total,
        "applied_count": applied,
        "failed_count": failed,
        "skipped_count": skipped,
        "collision_count": int(row["collision_count"] or 0),
        "message": row["message"],
        "confirm_large": bool(row["confirm_large"]),
        "resume_from": int(row["resume_from"] or 0),
        "progress_current": progress_current,
        "progress_total": total,
        "progress_pct": round((progress_current / total) * 100, 1) if total else 0.0,
        "pause_requested": bool(meta.get("pause_requested")),
        "cancel_requested": bool(meta.get("cancel_requested")),
        "reversible": can_rollback,
        "not_reversible_reason": _not_reversible_reason(row, meta, applied),
        "rollback_of": meta.get("rollback_of"),
        "rolled_back_by": meta.get("rolled_back_by"),
        "sync_warning": bool(meta.get("sync_warning", True)),
        "meta": meta,
        "meta_json": row["meta_json"],
        "item_counts": items_summary,
    }


# ---------------------------------------------------------------------------
# Conn-first writer API (SIM-404 apply.py)
# ---------------------------------------------------------------------------


def create_operation(
    conn: sqlite3.Connection,
    *,
    action_type: str,
    total_items: int = 0,
    message: str | None = None,
    confirm_large: bool = False,
    meta: dict[str, Any] | None = None,
    status: str = OP_PENDING,
) -> dict[str, Any]:
    operation_id = str(uuid.uuid4())
    now = utc_now()
    base_meta = {
        "reversible": action_type in REVERSIBLE_ACTIONS,
        "sync_warning": True,
        "pause_requested": False,
        "cancel_requested": False,
        **(meta or {}),
    }
    conn.execute(
        """
        INSERT INTO operations (
            operation_id, action_type, status, created_at, started_at, finished_at,
            total_items, applied_count, failed_count, skipped_count, collision_count,
            message, confirm_large, resume_from, meta_json
        ) VALUES (?, ?, ?, ?, NULL, NULL, ?, 0, 0, 0, 0, ?, ?, 0, ?)
        """,
        (
            operation_id,
            action_type,
            status,
            now,
            max(0, int(total_items)),
            message,
            1 if confirm_large else 0,
            _dump_json(base_meta),
        ),
    )
    row = conn.execute(
        "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
    ).fetchone()
    return _serialize_operation(row)


def add_operation_item(
    conn: sqlite3.Connection,
    *,
    operation_id: str,
    sequence: int,
    asset_id: str,
    status: str = ITEM_PENDING,
    proposal_id: str | None = None,
    before_path: str | None = None,
    after_path: str | None = None,
    before_filename: str | None = None,
    after_filename: str | None = None,
    before_asset_status: str | None = None,
    after_asset_status: str | None = None,
    before_category_ids: list[str] | None = None,
    after_category_ids: list[str] | None = None,
    error: str | None = None,
    reversible: bool = True,
) -> dict[str, Any]:
    item_id = str(uuid.uuid4())
    now = utc_now()
    conn.execute(
        """
        INSERT INTO operation_items (
            item_id, operation_id, sequence, proposal_id, asset_id, status,
            before_path, after_path, before_filename, after_filename,
            before_asset_status, after_asset_status,
            before_category_ids, after_category_ids,
            error, reversible, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            item_id,
            operation_id,
            int(sequence),
            proposal_id,
            asset_id,
            status,
            before_path,
            after_path,
            before_filename,
            after_filename,
            before_asset_status,
            after_asset_status,
            _dump_json(before_category_ids or []),
            _dump_json(after_category_ids or []),
            error,
            1 if reversible else 0,
            now,
            now,
        ),
    )
    row = conn.execute(
        "SELECT * FROM operation_items WHERE item_id = ?", (item_id,)
    ).fetchone()
    return _serialize_item(row)


def update_operation(
    conn: sqlite3.Connection,
    operation_id: str,
    *,
    status: str | None = None,
    message: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
    resume_from: int | None = None,
    confirm_large: int | bool | None = None,
    collision_count: int | None = None,
    meta: dict[str, Any] | None = None,
    merge_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
    ).fetchone()
    if not row:
        raise OperationError("Operation not found.")
    fields: list[str] = []
    params: list[Any] = []
    if status is not None:
        fields.append("status = ?")
        params.append(status)
    if message is not None:
        fields.append("message = ?")
        params.append(message)
    if started_at is not None:
        fields.append("started_at = ?")
        params.append(started_at)
    if finished_at is not None:
        fields.append("finished_at = ?")
        params.append(finished_at)
    if resume_from is not None:
        fields.append("resume_from = ?")
        params.append(int(resume_from))
    if confirm_large is not None:
        fields.append("confirm_large = ?")
        params.append(1 if confirm_large else 0)
    if collision_count is not None:
        fields.append("collision_count = ?")
        params.append(int(collision_count))
    current_meta = _meta_from_row(row)
    if meta is not None:
        current_meta = dict(meta)
    if merge_meta:
        current_meta.update(merge_meta)
    if meta is not None or merge_meta:
        fields.append("meta_json = ?")
        params.append(_dump_json(current_meta))
    if not fields:
        return _serialize_operation(row, items_summary=_item_counts(conn, operation_id))
    params.append(operation_id)
    conn.execute(
        f"UPDATE operations SET {', '.join(fields)} WHERE operation_id = ?",
        params,
    )
    updated = conn.execute(
        "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
    ).fetchone()
    return _serialize_operation(updated, items_summary=_item_counts(conn, operation_id))


def update_operation_item(
    conn: sqlite3.Connection,
    item_id: str,
    *,
    status: str | None = None,
    error: str | None = ...,  # type: ignore[assignment]
    reversible: bool | None = None,
    after_path: str | None = None,
    after_filename: str | None = None,
    after_asset_status: str | None = None,
    after_category_ids: list[str] | None = None,
    before_path: str | None = None,
    before_filename: str | None = None,
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM operation_items WHERE item_id = ?", (item_id,)
    ).fetchone()
    if not row:
        raise OperationError("Operation item not found.")
    fields = ["updated_at = ?"]
    params: list[Any] = [utc_now()]
    if status is not None:
        fields.append("status = ?")
        params.append(status)
    if error is not ...:
        fields.append("error = ?")
        params.append(error)
    if reversible is not None:
        fields.append("reversible = ?")
        params.append(1 if reversible else 0)
    if after_path is not None:
        fields.append("after_path = ?")
        params.append(after_path)
    if after_filename is not None:
        fields.append("after_filename = ?")
        params.append(after_filename)
    if after_asset_status is not None:
        fields.append("after_asset_status = ?")
        params.append(after_asset_status)
    if after_category_ids is not None:
        fields.append("after_category_ids = ?")
        params.append(_dump_json(after_category_ids))
    if before_path is not None:
        fields.append("before_path = ?")
        params.append(before_path)
    if before_filename is not None:
        fields.append("before_filename = ?")
        params.append(before_filename)
    params.append(item_id)
    conn.execute(
        f"UPDATE operation_items SET {', '.join(fields)} WHERE item_id = ?",
        params,
    )
    updated = conn.execute(
        "SELECT * FROM operation_items WHERE item_id = ?", (item_id,)
    ).fetchone()
    return _serialize_item(updated)


def recount_operation(conn: sqlite3.Connection, operation_id: str) -> dict[str, int]:
    counts = _item_counts(conn, operation_id)
    blocked = counts.get("blocked", 0)
    conn.execute(
        """
        UPDATE operations SET
            applied_count = ?,
            failed_count = ?,
            skipped_count = ?,
            collision_count = ?,
            total_items = (SELECT COUNT(*) FROM operation_items WHERE operation_id = ?)
        WHERE operation_id = ?
        """,
        (
            counts.get("applied", 0),
            counts.get("failed", 0),
            counts.get("skipped", 0) + counts.get("cancelled", 0),
            blocked,
            operation_id,
            operation_id,
        ),
    )
    return counts


def finalize_summary_operation(
    conn: sqlite3.Connection,
    operation_id: str,
    *,
    status: str,
    message: str | None = None,
    total_items: int = 0,
    applied_count: int = 0,
    failed_count: int = 0,
    skipped_count: int = 0,
    collision_count: int = 0,
    finished_at: str | None = None,
    merge_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Close a job-style operation (scan / proposal gen) with summary counts."""
    finished = finished_at or utc_now()
    update_operation(
        conn,
        operation_id,
        status=status,
        message=message,
        finished_at=finished,
        collision_count=collision_count,
        merge_meta=merge_meta,
    )
    conn.execute(
        """
        UPDATE operations SET
            total_items = ?,
            applied_count = ?,
            failed_count = ?,
            skipped_count = ?,
            collision_count = ?
        WHERE operation_id = ?
        """,
        (
            max(0, int(total_items)),
            max(0, int(applied_count)),
            max(0, int(failed_count)),
            max(0, int(skipped_count)),
            max(0, int(collision_count)),
            operation_id,
        ),
    )
    row = conn.execute(
        "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
    ).fetchone()
    return _serialize_operation(row)


def get_operation_row(conn: sqlite3.Connection, operation_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
    ).fetchone()
    if not row:
        return None
    return _serialize_operation(row, items_summary=_item_counts(conn, operation_id))


def get_operation(
    first: str | sqlite3.Connection,
    second: str | None = None,
    *,
    include_items: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """
    Dual signature:
      get_operation(conn, operation_id) -> dict | None   # SIM-404
      get_operation(operation_id, *, include_items=, db_path=)  # monitor
    """
    if second is not None or isinstance(first, sqlite3.Connection):
        conn = first  # type: ignore[assignment]
        operation_id = second if second is not None else None
        if operation_id is None:
            raise TypeError("get_operation(conn, operation_id) requires operation_id")
        out = get_operation_row(conn, operation_id)
        if out and include_items:
            items = conn.execute(
                """
                SELECT * FROM operation_items
                WHERE operation_id = ? ORDER BY sequence ASC
                """,
                (operation_id,),
            ).fetchall()
            out["items"] = [_serialize_item(r) for r in items]
        return out

    operation_id = str(first)
    conn = db.connect(db_path)
    try:
        return get_operation(conn, operation_id, include_items=include_items)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# High-level monitor helpers
# ---------------------------------------------------------------------------


def list_operations(
    *,
    status: str | None = None,
    action_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db_path: Path | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        if status == "active":
            clauses.append(f"status IN ({','.join('?' for _ in ACTIVE_STATUSES)})")
            params.extend(sorted(ACTIVE_STATUSES))
        else:
            clauses.append("status = ?")
            params.append(status)
    if action_type:
        clauses.append("action_type = ?")
        params.append(action_type)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    conn = db.connect(db_path)
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM operations {where}", params
        ).fetchone()["c"]
        rows = conn.execute(
            f"""
            SELECT * FROM operations {where}
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
        items = [
            _serialize_operation(row, items_summary=_item_counts(conn, row["operation_id"]))
            for row in rows
        ]
        running = conn.execute(
            f"""
            SELECT COUNT(*) AS c FROM operations
            WHERE status IN ({','.join('?' for _ in ACTIVE_STATUSES)})
            """,
            sorted(ACTIVE_STATUSES),
        ).fetchone()["c"]
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "running_count": running,
            "items": items,
            "sync_note": (
                "If logos live under OneDrive or another sync client, pause sync "
                "during physical rename/move to avoid partial copies or locks."
            ),
        }
    finally:
        conn.close()


def recent_activity(*, limit: int = 8, db_path: Path | None = None) -> list[dict[str, Any]]:
    return list_operations(limit=limit, offset=0, db_path=db_path)["items"]


def get_running_indicator(db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        rows = conn.execute(
            f"""
            SELECT * FROM operations
            WHERE status IN ({','.join('?' for _ in ACTIVE_STATUSES)})
            ORDER BY started_at DESC, created_at DESC
            """,
            sorted(ACTIVE_STATUSES),
        ).fetchall()
        jobs = [
            _serialize_operation(row, items_summary=_item_counts(conn, row["operation_id"]))
            for row in rows
        ]
        apply_job = None
        try:
            from backend.logo_management import apply as apply_mod

            apply_job = apply_mod.get_apply_job_state()
        except Exception:  # noqa: BLE001
            apply_job = None
        return {
            "running": len(jobs) > 0 or bool(apply_job and apply_job.get("running")),
            "count": len(jobs),
            "jobs": jobs,
            "apply_job": apply_job,
            "sync_note": (
                "OneDrive/cloud sync may interfere with physical rename/move. "
                "Prefer pausing sync while Operations jobs run."
            ),
        }
    finally:
        conn.close()


def request_pause(operation_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if not row:
            raise OperationError("Operation not found.")
        if row["status"] != OP_RUNNING:
            raise OperationError("Only running operations can be paused.")
        update_operation(
            conn,
            operation_id,
            message="Pause requested — will stop at next safe checkpoint.",
            merge_meta={"pause_requested": True},
        )
        conn.commit()
        with _control_lock:
            _live_controls.setdefault(operation_id, {})["pause_requested"] = True
        try:
            from backend.logo_management import apply as apply_mod

            state = apply_mod.get_apply_job_state()
            if state.get("running") and state.get("operation_id") == operation_id:
                apply_mod.request_pause_apply()
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True, "operation": get_operation(operation_id, include_items=False, db_path=db_path)}
    finally:
        conn.close()


def request_resume(operation_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if not row:
            raise OperationError("Operation not found.")
        if row["status"] not in {OP_PAUSED, OP_CANCELLED, OP_FAILED}:
            # Also allow resume when apply worker still has pause flag mid-run
            if row["status"] != OP_RUNNING:
                raise OperationError("Only paused (or retryable) operations can be resumed.")
        resume_from = int(row["resume_from"] or 0)
        update_operation(
            conn,
            operation_id,
            status=OP_RUNNING,
            message=f"Resume requested from checkpoint {resume_from}.",
            merge_meta={"pause_requested": False, "cancel_requested": False},
        )
        conn.commit()
        with _control_lock:
            _live_controls[operation_id] = {
                "pause_requested": False,
                "cancel_requested": False,
            }
        started = False
        try:
            from backend.logo_management import apply as apply_mod

            state = apply_mod.get_apply_job_state()
            if state.get("running") and state.get("operation_id") == operation_id:
                apply_mod.request_resume_apply()
                started = True
            elif not state.get("running"):
                apply_mod.start_apply_background(
                    resume_operation_id=operation_id,
                    confirm_large=True,
                    db_path=db_path,
                )
                started = True
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": True,
                "operation": get_operation(operation_id, include_items=False, db_path=db_path),
                "resume_from": resume_from,
                "worker_started": False,
                "note": f"Flags cleared; apply worker not started ({exc}).",
            }
        return {
            "ok": True,
            "operation": get_operation(operation_id, include_items=False, db_path=db_path),
            "resume_from": resume_from,
            "worker_started": started,
        }
    finally:
        conn.close()


def request_cancel(operation_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if not row:
            raise OperationError("Operation not found.")
        if row["status"] not in {OP_RUNNING, OP_PAUSED, OP_PENDING}:
            raise OperationError("Only active operations can be cancelled.")
        if row["status"] == OP_PENDING:
            update_operation(
                conn,
                operation_id,
                status=OP_CANCELLED,
                finished_at=utc_now(),
                message="Cancelled before start.",
                merge_meta={"cancel_requested": True, "pause_requested": False},
            )
            conn.execute(
                """
                UPDATE operation_items
                SET status = ?, updated_at = ?
                WHERE operation_id = ? AND status = ?
                """,
                (ITEM_CANCELLED, utc_now(), operation_id, ITEM_PENDING),
            )
            recount_operation(conn, operation_id)
            conn.commit()
            return {
                "ok": True,
                "immediate": True,
                "operation": get_operation(operation_id, include_items=False, db_path=db_path),
            }
        update_operation(
            conn,
            operation_id,
            message="Cancel requested — will stop at next safe checkpoint.",
            merge_meta={"cancel_requested": True, "pause_requested": False},
        )
        conn.commit()
        with _control_lock:
            ctrl = _live_controls.setdefault(operation_id, {})
            ctrl["cancel_requested"] = True
            ctrl["pause_requested"] = False
        try:
            from backend.logo_management import apply as apply_mod

            state = apply_mod.get_apply_job_state()
            if state.get("running") and state.get("operation_id") == operation_id:
                apply_mod.request_cancel_apply()
        except Exception:  # noqa: BLE001
            pass
        return {
            "ok": True,
            "immediate": False,
            "operation": get_operation(operation_id, include_items=False, db_path=db_path),
        }
    finally:
        conn.close()


def retry_failed_items(operation_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if not row:
            raise OperationError("Operation not found.")
        if row["status"] in ACTIVE_STATUSES:
            raise OperationError("Cannot retry while operation is still active.")
        if row["action_type"] == ACTION_ROLLBACK:
            raise OperationError("Retry is not supported for rollback operations.")
        failed = conn.execute(
            """
            SELECT COUNT(*) AS c FROM operation_items
            WHERE operation_id = ? AND status IN (?, ?)
            """,
            (operation_id, ITEM_FAILED, ITEM_BLOCKED),
        ).fetchone()["c"]
        if not failed:
            raise OperationError("No failed/blocked items to retry.")
        now = utc_now()
        conn.execute(
            """
            UPDATE operation_items
            SET status = ?, error = NULL, updated_at = ?, reversible = 1
            WHERE operation_id = ? AND status IN (?, ?)
            """,
            (ITEM_PENDING, now, operation_id, ITEM_FAILED, ITEM_BLOCKED),
        )
        min_seq = conn.execute(
            """
            SELECT MIN(sequence) AS s FROM operation_items
            WHERE operation_id = ? AND status = ?
            """,
            (operation_id, ITEM_PENDING),
        ).fetchone()["s"]
        update_operation(
            conn,
            operation_id,
            status=OP_PAUSED,
            finished_at=None,
            resume_from=int(min_seq or 0),
            message=f"Retry queued for {failed} item(s). Resume to continue.",
            merge_meta={
                "pause_requested": False,
                "cancel_requested": False,
                "retry_at": now,
            },
        )
        # finished_at=None won't clear via update_operation — set explicitly
        conn.execute(
            "UPDATE operations SET finished_at = NULL WHERE operation_id = ?",
            (operation_id,),
        )
        recount_operation(conn, operation_id)
        conn.commit()
        return {
            "ok": True,
            "retried": int(failed),
            "operation": get_operation(operation_id, db_path=db_path),
            "note": "Failed/blocked rows reset to pending — resume to retry via apply worker.",
        }
    finally:
        conn.close()


def reconcile_operation(operation_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if not row:
            raise OperationError("Operation not found.")
        items = conn.execute(
            "SELECT * FROM operation_items WHERE operation_id = ? ORDER BY sequence",
            (operation_id,),
        ).fetchall()
        findings: list[dict[str, Any]] = []
        applied_ok = 0
        applied_mismatch = 0
        pending = 0
        for item in items:
            if item["status"] == ITEM_PENDING:
                pending += 1
                findings.append(
                    {
                        "item_id": item["item_id"],
                        "asset_id": item["asset_id"],
                        "state": "pending",
                        "detail": "Not yet applied.",
                    }
                )
                continue
            if item["status"] != ITEM_APPLIED:
                findings.append(
                    {
                        "item_id": item["item_id"],
                        "asset_id": item["asset_id"],
                        "state": item["status"],
                        "detail": item["error"],
                    }
                )
                continue
            asset = conn.execute(
                "SELECT * FROM assets WHERE asset_id = ?", (item["asset_id"],)
            ).fetchone()
            after_path = item["after_path"]
            issues: list[str] = []
            if not asset:
                issues.append("Asset missing from index.")
            else:
                if after_path and asset["current_path"] != after_path:
                    issues.append(
                        f"Index path {asset['current_path']} != recorded after {after_path}."
                    )
                if item["after_filename"] and asset["current_filename"] != item["after_filename"]:
                    issues.append("Index filename mismatch vs after_filename.")
                if after_path and not Path(after_path).is_file():
                    issues.append("After path missing on disk.")
                if (
                    item["before_path"]
                    and after_path
                    and item["before_path"] != after_path
                    and Path(item["before_path"]).is_file()
                    and Path(after_path).is_file()
                ):
                    issues.append("Both before and after paths exist on disk.")
            if issues:
                applied_mismatch += 1
                findings.append(
                    {
                        "item_id": item["item_id"],
                        "asset_id": item["asset_id"],
                        "state": "mismatch",
                        "detail": "; ".join(issues),
                    }
                )
            else:
                applied_ok += 1
                findings.append(
                    {
                        "item_id": item["item_id"],
                        "asset_id": item["asset_id"],
                        "state": "ok",
                        "detail": "FS + metadata match after-state.",
                    }
                )

        adjusted = False
        apply_running = False
        try:
            from backend.logo_management import apply as apply_mod

            state = apply_mod.get_apply_job_state()
            apply_running = bool(
                state.get("running") and state.get("operation_id") == operation_id
            )
        except Exception:  # noqa: BLE001
            apply_running = False

        if row["status"] in {OP_RUNNING, OP_PAUSED} and not apply_running and pending == 0:
            new_status = OP_COMPLETED if applied_mismatch == 0 else OP_FAILED
            update_operation(
                conn,
                operation_id,
                status=new_status,
                finished_at=row["finished_at"] or utc_now(),
                message=f"Reconciled after interrupt → {new_status}.",
                merge_meta={"reconciled_at": utc_now()},
            )
            conn.commit()
            adjusted = True
        elif row["status"] == OP_RUNNING and not apply_running and pending > 0:
            update_operation(
                conn,
                operation_id,
                status=OP_PAUSED,
                message=(
                    f"Reconciled: partial apply ({applied_ok} ok, {pending} pending). "
                    "Resume or cancel."
                ),
                merge_meta={"reconciled_at": utc_now()},
            )
            conn.commit()
            adjusted = True

        return {
            "ok": True,
            "operation_id": operation_id,
            "applied_ok": applied_ok,
            "applied_mismatch": applied_mismatch,
            "pending": pending,
            "adjusted": adjusted,
            "findings": findings,
            "operation": get_operation(operation_id, include_items=False, db_path=db_path),
        }
    finally:
        conn.close()


def export_operation_log(
    operation_id: str,
    *,
    fmt: str = "json",
    db_path: Path | None = None,
) -> dict[str, Any]:
    op = get_operation(operation_id, include_items=True, db_path=db_path)
    if not op:
        raise OperationError("Operation not found.")
    fmt = (fmt or "json").lower()
    if fmt not in {"json", "csv"}:
        raise OperationError("format must be json or csv.")
    if fmt == "json":
        return {
            "format": "json",
            "filename": f"operation-{operation_id}.json",
            "media_type": "application/json",
            "content": json.dumps(op, indent=2),
        }
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=[
            "sequence",
            "item_id",
            "asset_id",
            "proposal_id",
            "status",
            "before_path",
            "after_path",
            "before_filename",
            "after_filename",
            "before_asset_status",
            "after_asset_status",
            "before_category_ids",
            "after_category_ids",
            "error",
            "reversible",
        ],
    )
    writer.writeheader()
    for item in op.get("items") or []:
        writer.writerow(
            {
                "sequence": item["sequence"],
                "item_id": item["item_id"],
                "asset_id": item["asset_id"],
                "proposal_id": item.get("proposal_id") or "",
                "status": item["status"],
                "before_path": item.get("before_path") or "",
                "after_path": item.get("after_path") or "",
                "before_filename": item.get("before_filename") or "",
                "after_filename": item.get("after_filename") or "",
                "before_asset_status": item.get("before_asset_status") or "",
                "after_asset_status": item.get("after_asset_status") or "",
                "before_category_ids": "|".join(item.get("before_category_ids") or []),
                "after_category_ids": "|".join(item.get("after_category_ids") or []),
                "error": item.get("error") or "",
                "reversible": item.get("reversible"),
            }
        )
    return {
        "format": "csv",
        "filename": f"operation-{operation_id}.csv",
        "media_type": "text/csv",
        "content": buf.getvalue(),
    }


# ---------------------------------------------------------------------------
# Safe rollback
# ---------------------------------------------------------------------------


def _verify_item_after_state(conn: sqlite3.Connection, item) -> list[str]:
    conflicts: list[str] = []
    if not item["reversible"]:
        conflicts.append("Item marked not reversible.")
        return conflicts
    if item["status"] != ITEM_APPLIED:
        conflicts.append(f"Item status is {item['status']}, not applied.")
        return conflicts

    asset = conn.execute(
        "SELECT * FROM assets WHERE asset_id = ?", (item["asset_id"],)
    ).fetchone()
    if not asset:
        conflicts.append("Asset missing from index.")
        return conflicts

    after_path = item["after_path"]
    before_path = item["before_path"]
    if not after_path or not before_path:
        conflicts.append("Missing before/after path history.")
        return conflicts

    if asset["current_path"] != after_path:
        conflicts.append(
            f"Index path changed since apply ({asset['current_path']} ≠ {after_path})."
        )
    if item["after_filename"] and asset["current_filename"] != item["after_filename"]:
        conflicts.append("Index filename no longer matches after-state.")

    after_file = Path(after_path)
    before_file = Path(before_path)
    if not after_file.is_file():
        conflicts.append(f"After file missing on disk: {after_path}")

    if before_path != after_path and before_file.exists():
        conflicts.append(f"Rollback target occupied — would overwrite {before_path}.")

    other = conn.execute(
        "SELECT asset_id FROM assets WHERE current_path = ? AND asset_id != ?",
        (before_path, item["asset_id"]),
    ).fetchone()
    if other:
        conflicts.append(f"Another asset ({other['asset_id']}) now owns before_path.")

    expected_cats = sorted(_parse_json_list(item["after_category_ids"]))
    actual_cats = sorted(_asset_category_ids(conn, item["asset_id"]))
    if expected_cats and actual_cats != expected_cats:
        conflicts.append("Category memberships changed since apply.")

    if item["after_asset_status"] and asset["status"] != item["after_asset_status"]:
        conflicts.append(
            f"Asset status changed ({asset['status']} ≠ {item['after_asset_status']})."
        )
    return conflicts


def _restore_categories(conn: sqlite3.Connection, asset_id: str, category_ids: list[str]) -> None:
    conn.execute("DELETE FROM asset_categories WHERE asset_id = ?", (asset_id,))
    now = utc_now()
    for cid in category_ids:
        exists = conn.execute(
            "SELECT 1 FROM categories WHERE category_id = ?", (cid,)
        ).fetchone()
        if not exists:
            continue
        conn.execute(
            """
            INSERT INTO asset_categories (asset_id, category_id, assigned_at)
            VALUES (?, ?, ?)
            """,
            (asset_id, cid, now),
        )


def preview_rollback(operation_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if not row:
            raise OperationError("Operation not found.")
        meta = _meta_from_row(row)
        applied = int(row["applied_count"] or 0)
        reason = _not_reversible_reason(row, meta, applied)
        items = conn.execute(
            """
            SELECT * FROM operation_items
            WHERE operation_id = ? AND status = ?
            ORDER BY sequence DESC
            """,
            (operation_id, ITEM_APPLIED),
        ).fetchall()
        conflicts: list[dict[str, Any]] = []
        ok_items: list[str] = []
        for item in items:
            problems = _verify_item_after_state(conn, item)
            if problems:
                conflicts.append(
                    {
                        "item_id": item["item_id"],
                        "asset_id": item["asset_id"],
                        "conflicts": problems,
                    }
                )
            else:
                ok_items.append(item["item_id"])
        safe = reason is None and len(conflicts) == 0 and len(ok_items) > 0
        return {
            "operation_id": operation_id,
            "safe": safe,
            "reversible": reason is None,
            "not_reversible_reason": reason,
            "items_to_reverse": len(ok_items),
            "conflict_count": len(conflicts),
            "conflicts": conflicts,
            "message": (
                "Rollback is safe."
                if safe
                else (reason or "Conflicts detected — rollback aborted without changes.")
            ),
        }
    finally:
        conn.close()


def rollback_operation(operation_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    preview = preview_rollback(operation_id, db_path=db_path)
    if not preview["safe"]:
        return {
            "ok": False,
            "aborted": True,
            "partial": False,
            "error": preview.get("not_reversible_reason")
            or preview.get("message")
            or "Rollback blocked by conflicts.",
            "preview": preview,
        }

    conn = db.connect(db_path)
    try:
        source = conn.execute(
            "SELECT * FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if not source:
            raise OperationError("Operation not found.")

        items = conn.execute(
            """
            SELECT * FROM operation_items
            WHERE operation_id = ? AND status = ? AND reversible = 1
            ORDER BY sequence DESC
            """,
            (operation_id, ITEM_APPLIED),
        ).fetchall()

        for item in items:
            conflicts = _verify_item_after_state(conn, item)
            if conflicts:
                return {
                    "ok": False,
                    "aborted": True,
                    "partial": False,
                    "error": "Conflict detected during preflight; no changes made.",
                    "conflicts": [
                        {
                            "item_id": item["item_id"],
                            "asset_id": item["asset_id"],
                            "conflicts": conflicts,
                        }
                    ],
                }

        now = utc_now()
        rb = create_operation(
            conn,
            action_type=ACTION_ROLLBACK,
            total_items=len(items),
            message=f"Rolling back {operation_id}",
            meta={"reversible": False, "rollback_of": operation_id, "sync_warning": True},
            status=OP_ROLLING_BACK,
        )
        rollback_id = rb["operation_id"]
        update_operation(conn, rollback_id, started_at=now)
        reversed_count = 0

        for seq, item in enumerate(items):
            before_path = item["before_path"]
            after_path = item["after_path"]
            assert before_path and after_path

            conflicts = _verify_item_after_state(conn, item)
            if conflicts:
                update_operation(
                    conn,
                    rollback_id,
                    status=OP_FAILED,
                    finished_at=utc_now(),
                    message="Rollback stopped mid-flight after conflict; review findings.",
                )
                recount_operation(conn, rollback_id)
                conn.commit()
                return {
                    "ok": False,
                    "aborted": False,
                    "partial": reversed_count > 0,
                    "error": "Conflict after preflight during rollback execution.",
                    "reversed_count": reversed_count,
                    "rollback_operation_id": rollback_id,
                    "conflicts": [
                        {
                            "item_id": item["item_id"],
                            "asset_id": item["asset_id"],
                            "conflicts": conflicts,
                        }
                    ],
                }

            after_file = Path(after_path)
            before_file = Path(before_path)
            if after_path != before_path:
                before_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(after_file), str(before_file))

            before_name = item["before_filename"] or before_file.name
            asset = conn.execute(
                "SELECT * FROM assets WHERE asset_id = ?", (item["asset_id"],)
            ).fetchone()
            new_status = item["before_asset_status"] or (
                asset["status"] if asset else config.STATUS_NEW
            )
            conn.execute(
                """
                UPDATE assets SET
                    current_path = ?,
                    current_filename = ?,
                    extension = ?,
                    status = ?,
                    updated_at = ?,
                    folder_tag = ?,
                    error = NULL
                WHERE asset_id = ?
                """,
                (
                    before_path,
                    before_name,
                    before_file.suffix.lower(),
                    new_status,
                    now,
                    before_file.parent.name,
                    item["asset_id"],
                ),
            )
            _restore_categories(
                conn, item["asset_id"], _parse_json_list(item["before_category_ids"])
            )

            add_operation_item(
                conn,
                operation_id=rollback_id,
                sequence=seq,
                proposal_id=item["proposal_id"],
                asset_id=item["asset_id"],
                status=ITEM_APPLIED,
                before_path=after_path,
                after_path=before_path,
                before_filename=item["after_filename"],
                after_filename=before_name,
                before_asset_status=item["after_asset_status"],
                after_asset_status=new_status,
                before_category_ids=_parse_json_list(item["after_category_ids"]),
                after_category_ids=_parse_json_list(item["before_category_ids"]),
                reversible=False,
            )
            update_operation_item(
                conn, item["item_id"], status=ITEM_ROLLED_BACK, reversible=False
            )
            reversed_count += 1

        update_operation(
            conn,
            operation_id,
            status=OP_ROLLED_BACK,
            message=f"Rolled back by {rollback_id}.",
            merge_meta={"rolled_back_by": rollback_id, "reversible": False},
        )
        recount_operation(conn, rollback_id)
        update_operation(
            conn,
            rollback_id,
            status=OP_COMPLETED,
            finished_at=utc_now(),
            message=f"Rollback of {operation_id} completed ({reversed_count} item(s)).",
        )
        conn.commit()
        try:
            from backend.logo_management import learned_examples

            learned_examples.remove_for_operation(operation_id, db_path=db_path)
        except Exception:  # noqa: BLE001
            pass

        verify_failures: list[dict[str, Any]] = []
        for item in items:
            asset = conn.execute(
                "SELECT current_path FROM assets WHERE asset_id = ?",
                (item["asset_id"],),
            ).fetchone()
            if not asset or asset["current_path"] != item["before_path"]:
                verify_failures.append(
                    {
                        "asset_id": item["asset_id"],
                        "expected": item["before_path"],
                        "actual": asset["current_path"] if asset else None,
                    }
                )
            elif not Path(item["before_path"]).is_file():
                verify_failures.append(
                    {
                        "asset_id": item["asset_id"],
                        "expected": item["before_path"],
                        "actual": "missing on disk",
                    }
                )

        if verify_failures:
            return {
                "ok": False,
                "aborted": False,
                "partial": True,
                "error": "Rollback finished but post-verification failed for some items.",
                "reversed_count": reversed_count,
                "rollback_operation_id": rollback_id,
                "verify_failures": verify_failures,
                "source_operation": get_operation(operation_id, db_path=db_path),
                "rollback_operation": get_operation(rollback_id, db_path=db_path),
            }

        return {
            "ok": True,
            "aborted": False,
            "partial": False,
            "reversed_count": reversed_count,
            "rollback_operation_id": rollback_id,
            "source_operation": get_operation(operation_id, db_path=db_path),
            "rollback_operation": get_operation(rollback_id, db_path=db_path),
        }
    finally:
        conn.close()
