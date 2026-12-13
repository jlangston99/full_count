"""
FILE GUIDE — logo_management/apply.py
=====================================
SIM-404: Safe batch rename/move apply for ready_to_apply proposals (SIM-398).

Preview → collision gate → transactional apply job. Never silent overwrite.
Active/Historical are protected. Writes operation history via SIM-406 writer API
(`operations.create_operation` / items) for Operations/rollback.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.logo_management import config, db, operations, proposals

LARGE_BATCH_THRESHOLD = 50
SAMPLE_LIMIT = 25

STATUS_APPLIED = "applied"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"

_job_lock = threading.Lock()
_job_state: dict[str, Any] = {
    "running": False,
    "cancel": False,
    "pause": False,
    "operation_id": None,
    "phase": "idle",
    "processed": 0,
    "total": 0,
    "applied": 0,
    "failed": 0,
    "skipped": 0,
    "blocked_collisions": 0,
    "message": None,
    "started_at": None,
    "finished_at": None,
    "writes_disk": True,
}


class ApplyError(ValueError):
    """User-facing apply validation error."""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_apply_job_state() -> dict[str, Any]:
    with _job_lock:
        return dict(_job_state)


def request_cancel_apply() -> bool:
    """Cancel via job flag (SIM-406 may also set operations meta flags)."""
    with _job_lock:
        if not _job_state["running"]:
            return False
        _job_state["cancel"] = True
        _job_state["pause"] = False
        _job_state["message"] = "Cancel requested — stopping at next checkpoint."
        return True


def request_pause_apply() -> bool:
    """Pause at next checkpoint (called from operations.request_pause)."""
    with _job_lock:
        if not _job_state["running"]:
            return False
        _job_state["pause"] = True
        _job_state["message"] = "Pause requested — pausing at next checkpoint."
        return True


def request_resume_apply() -> bool:
    """Clear in-process pause so a running worker continues."""
    with _job_lock:
        _job_state["pause"] = False
        if _job_state["running"]:
            _job_state["message"] = "Resumed."
            return True
        return False


def _update_job(**kwargs: Any) -> None:
    with _job_lock:
        _job_state.update(kwargs)


def _read_control(conn, operation_id: str) -> dict[str, bool]:
    row = conn.execute(
        "SELECT status, meta_json FROM operations WHERE operation_id = ?",
        (operation_id,),
    ).fetchone()
    if not row:
        return {"pause_requested": False, "cancel_requested": False, "status": None}
    try:
        meta = json.loads(row["meta_json"] or "{}")
    except json.JSONDecodeError:
        meta = {}
    job = get_apply_job_state()
    return {
        "pause_requested": bool(meta.get("pause_requested") or job.get("pause")),
        "cancel_requested": bool(meta.get("cancel_requested") or job.get("cancel")),
        "status": row["status"],
    }


def _parse_json_list(raw: str | None) -> list:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else []


def _normalize_filename(name: str) -> str:
    cleaned = Path(name or "").name.strip()
    if not cleaned or cleaned in {".", ".."}:
        raise ApplyError("Proposed filename is empty or invalid.")
    if any(ch in cleaned for ch in '<>:"/\\|?*'):
        raise ApplyError(f"Illegal characters in filename: {cleaned}")
    return cleaned


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return str(a).lower() == str(b).lower()


def _path_occupied(target: Path, *, self_path: Path) -> bool:
    if _same_file(target, self_path):
        return False
    if target.exists():
        return True
    parent = target.parent
    if not parent.is_dir():
        return False
    want = target.name.lower()
    try:
        for child in parent.iterdir():
            if child.name.lower() == want and not _same_file(child, self_path):
                return True
    except OSError:
        return False
    return False


def _current_category_ids(conn, asset_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT category_id FROM asset_categories WHERE asset_id = ? ORDER BY category_id",
        (asset_id,),
    ).fetchall()
    return [row["category_id"] for row in rows]


def _folder_tag_for(path: Path, repository: str) -> str:
    try:
        root = config.game_logos_dir() if repository == config.REPO_GAME else config.NEW_LIBRARY_ROOT
        rel = path.parent.relative_to(root)
        parts = rel.parts
        return parts[0] if parts else ""
    except Exception:  # noqa: BLE001
        return path.parent.name


def _load_ready_rows(conn, *, proposal_ids: list[str] | None = None) -> list[Any]:
    if proposal_ids:
        placeholders = ",".join("?" for _ in proposal_ids)
        return conn.execute(
            f"""
            SELECT p.*, a.current_path AS asset_path, a.current_filename AS asset_filename,
                   a.status AS asset_status, a.repository AS asset_repository
            FROM proposals p
            JOIN assets a ON a.asset_id = p.asset_id
            WHERE p.proposal_id IN ({placeholders})
            ORDER BY p.updated_at ASC
            """,
            proposal_ids,
        ).fetchall()
    return conn.execute(
        """
        SELECT p.*, a.current_path AS asset_path, a.current_filename AS asset_filename,
               a.status AS asset_status, a.repository AS asset_repository
        FROM proposals p
        JOIN assets a ON a.asset_id = p.asset_id
        WHERE p.status = ?
        ORDER BY p.updated_at ASC
        """,
        (proposals.STATUS_READY,),
    ).fetchall()


def _plan_row(conn, row) -> dict[str, Any]:
    proposed_name = _normalize_filename(row["proposed_filename"])
    source = Path(row["asset_path"])
    target = source.with_name(proposed_name)
    category_ids = [str(x) for x in _parse_json_list(row["proposed_category_ids"])]
    before_cats = _current_category_ids(conn, row["asset_id"])
    protected = row["asset_status"] in config.PROTECTED_STATUSES
    rename_needed = proposed_name != row["asset_filename"]

    collisions: list[dict[str, Any]] = []
    if rename_needed and _path_occupied(target, self_path=source):
        collisions.append(
            {
                "kind": "filesystem",
                "path": str(target),
                "filename": proposed_name,
                "reason": "Target path already exists on disk.",
            }
        )

    index_hits = proposals.detect_collisions(
        conn,
        proposed_filename=proposed_name,
        exclude_proposal_id=row["proposal_id"],
        exclude_asset_id=row["asset_id"],
    )
    for hit in index_hits:
        if hit.get("kind") == "asset":
            hit_path = Path(hit.get("path") or "")
            if hit_path and _same_file(hit_path, target):
                collisions.append({**hit, "reason": "Indexed asset already occupies target path."})
            elif (hit.get("filename") or "").lower() == proposed_name.lower() and rename_needed:
                if not hit_path or not _same_file(hit_path, source):
                    collisions.append(
                        {**hit, "reason": "Another indexed asset already uses this filename."}
                    )
        elif hit.get("kind") == "proposal" and hit.get("status") == proposals.STATUS_READY:
            collisions.append(
                {**hit, "reason": "Another ready_to_apply proposal targets this filename."}
            )

    reason = None
    disposition = "applyable"
    if row["status"] != proposals.STATUS_READY:
        disposition = "skipped"
        reason = f"Proposal status is {row['status']}, not ready_to_apply."
    elif not source.is_file():
        disposition = "failed"
        reason = "Source file missing on disk."
    elif protected:
        disposition = "skipped"
        reason = "Active/Historical logos are protected from organize apply."
    elif collisions:
        disposition = "blocked_collision"
        reason = "Unresolved filename/path collision — no silent overwrite."

    after_status = row["asset_status"]
    if disposition == "applyable" and row["asset_status"] == config.STATUS_NEW:
        after_status = config.STATUS_ORGANIZED

    return {
        "proposal_id": row["proposal_id"],
        "asset_id": row["asset_id"],
        "repository": row["asset_repository"],
        "asset_status": row["asset_status"],
        "protected": protected,
        "current_filename": row["asset_filename"],
        "proposed_filename": proposed_name,
        "before_path": str(source),
        "after_path": str(target),
        "rename_needed": rename_needed,
        "before_category_ids": before_cats,
        "after_category_ids": category_ids,
        "after_asset_status": after_status,
        "disposition": disposition,
        "reason": reason,
        "collisions": collisions,
    }


def _failed_plan(row, exc: Exception) -> dict[str, Any]:
    return {
        "proposal_id": row["proposal_id"],
        "asset_id": row["asset_id"],
        "disposition": "failed",
        "reason": str(exc),
        "collisions": [],
        "protected": row["asset_status"] in config.PROTECTED_STATUSES,
        "current_filename": row["asset_filename"],
        "proposed_filename": row["proposed_filename"],
        "before_path": row["asset_path"],
        "after_path": row["asset_path"],
        "rename_needed": False,
        "before_category_ids": [],
        "after_category_ids": _parse_json_list(row["proposed_category_ids"]),
        "after_asset_status": row["asset_status"],
        "asset_status": row["asset_status"],
        "repository": row["asset_repository"],
    }


def _dedupe_intra_batch(plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_paths: dict[str, str] = {}
    seen_names: dict[str, tuple[str, str]] = {}
    for plan in plans:
        if plan["disposition"] != "applyable":
            continue
        path_key = plan["after_path"].lower()
        if path_key in seen_paths:
            plan["disposition"] = "blocked_collision"
            plan["reason"] = "Intra-batch collision — two proposals target the same path."
            plan["collisions"] = [
                *(plan.get("collisions") or []),
                {
                    "kind": "batch",
                    "proposal_id": seen_paths[path_key],
                    "path": plan["after_path"],
                    "reason": "Another item in this batch targets the same path.",
                },
            ]
            continue
        seen_paths[path_key] = plan["proposal_id"]
        parent_key = str(Path(plan["after_path"]).parent).lower()
        name_key = f"{parent_key}::{plan['proposed_filename'].lower()}"
        if name_key in seen_names:
            peer_id, _ = seen_names[name_key]
            plan["disposition"] = "blocked_collision"
            plan["reason"] = "Intra-batch collision — same target filename in the same folder."
            plan["collisions"] = [
                *(plan.get("collisions") or []),
                {
                    "kind": "batch",
                    "proposal_id": peer_id,
                    "filename": plan["proposed_filename"],
                    "reason": "Another item in this batch targets the same filename.",
                },
            ]
        else:
            seen_names[name_key] = (plan["proposal_id"], plan["after_path"])
    return plans


def _build_plans(conn, *, proposal_ids: list[str] | None = None) -> list[dict[str, Any]]:
    plans: list[dict[str, Any]] = []
    for row in _load_ready_rows(conn, proposal_ids=proposal_ids):
        try:
            plans.append(_plan_row(conn, row))
        except ApplyError as exc:
            plans.append(_failed_plan(row, exc))
    return _dedupe_intra_batch(plans)


def preview_apply(
    *,
    proposal_ids: list[str] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Dry-run plan for ready_to_apply proposals. Never writes disk."""
    conn = db.connect(db_path)
    try:
        rows = _load_ready_rows(conn, proposal_ids=proposal_ids)
        if proposal_ids:
            found = {row["proposal_id"] for row in rows}
            missing = [pid for pid in proposal_ids if pid not in found]
        else:
            missing = []
        plans = _build_plans(conn, proposal_ids=proposal_ids)
        applyable = [p for p in plans if p["disposition"] == "applyable"]
        blocked = [p for p in plans if p["disposition"] == "blocked_collision"]
        skipped = [p for p in plans if p["disposition"] == "skipped"]
        failed = [p for p in plans if p["disposition"] == "failed"]
        protected = [p for p in plans if p.get("protected")]
        return {
            "ok": True,
            "writes_disk": False,
            "total": len(plans),
            "applyable": len(applyable),
            "blocked_collisions": len(blocked),
            "skipped": len(skipped),
            "failed": len(failed),
            "protected": len(protected),
            "missing_proposals": missing,
            "requires_large_confirm": len(applyable) >= LARGE_BATCH_THRESHOLD,
            "large_batch_threshold": LARGE_BATCH_THRESHOLD,
            "can_apply": len(applyable) > 0,
            "block_reason": (
                None
                if len(blocked) == 0
                else (
                    f"{len(blocked)} item(s) blocked by unresolved collisions — "
                    "they stay ready_to_apply; applyable rows can still run."
                )
            ),
            "sample": plans[:SAMPLE_LIMIT],
            "collision_list": blocked[:SAMPLE_LIMIT],
            "protected_list": protected[:SAMPLE_LIMIT],
            "messages": {
                "protection": (
                    "Active/Historical logos are never auto-reclassified or physically "
                    "renamed by organize apply. Entity logo_path assignments are untouched."
                ),
                "collision": (
                    "Unresolved filename/path collisions block apply for those items. "
                    "No silent overwrite and no automatic numeric suffix without an "
                    "explicit user decision."
                ),
            },
        }
    finally:
        conn.close()


def _set_memberships_conn(conn, asset_id: str, category_ids: list[str]) -> None:
    unique_ids = list(dict.fromkeys(category_ids or []))
    for cid in unique_ids:
        row = conn.execute(
            "SELECT category_id FROM categories WHERE category_id = ?", (cid,)
        ).fetchone()
        if not row:
            raise ApplyError(f"Unknown category_id: {cid}")
    conn.execute("DELETE FROM asset_categories WHERE asset_id = ?", (asset_id,))
    now = utc_now()
    for cid in unique_ids:
        conn.execute(
            """
            INSERT INTO asset_categories (asset_id, category_id, assigned_at)
            VALUES (?, ?, ?)
            """,
            (asset_id, cid, now),
        )


def _mark_proposal(conn, proposal_id: str, status: str, *, note: str | None = None) -> None:
    now = utc_now()
    if note:
        conn.execute(
            """
            UPDATE proposals
            SET status = ?, reviewer_note = CASE
                    WHEN reviewer_note IS NULL OR reviewer_note = '' THEN ?
                    ELSE reviewer_note
                END,
                updated_at = ?, decided_at = COALESCE(decided_at, ?)
            WHERE proposal_id = ?
            """,
            (status, note, now, now, proposal_id),
        )
    else:
        conn.execute(
            """
            UPDATE proposals
            SET status = ?, updated_at = ?, decided_at = COALESCE(decided_at, ?)
            WHERE proposal_id = ?
            """,
            (status, now, now, proposal_id),
        )


def _apply_one(conn, plan: dict[str, Any], *, item_id: str) -> str:
    asset_id = plan["asset_id"]
    proposal_id = plan["proposal_id"]
    source = Path(plan["before_path"])
    target = Path(plan["after_path"])

    def _finish_item(status: str, *, error: str | None = None, **after: Any) -> str:
        operations.update_operation_item(
            conn,
            item_id,
            status=status,
            error=error,
            **after,
        )
        operations.recount_operation(conn, conn.execute(
            "SELECT operation_id FROM operation_items WHERE item_id = ?", (item_id,)
        ).fetchone()["operation_id"])
        return status

    if plan["disposition"] == "blocked_collision":
        return _finish_item(
            operations.ITEM_SKIPPED,
            error=plan.get("reason") or "Collision",
            reversible=False,
        )

    if plan["disposition"] == "skipped":
        _mark_proposal(conn, proposal_id, STATUS_SKIPPED, note=plan.get("reason"))
        return _finish_item(
            operations.ITEM_SKIPPED, error=plan.get("reason"), reversible=False
        )

    if plan["disposition"] == "failed":
        _mark_proposal(conn, proposal_id, STATUS_FAILED, note=plan.get("reason"))
        return _finish_item(
            operations.ITEM_FAILED, error=plan.get("reason"), reversible=False
        )

    asset = conn.execute("SELECT * FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
    if not asset:
        _mark_proposal(conn, proposal_id, STATUS_FAILED, note="Asset missing from index.")
        return _finish_item(
            operations.ITEM_FAILED, error="Asset missing from index.", reversible=False
        )

    if asset["status"] in config.PROTECTED_STATUSES:
        _mark_proposal(conn, proposal_id, STATUS_SKIPPED, note="Protected Active/Historical.")
        return _finish_item(
            operations.ITEM_SKIPPED,
            error="Protected Active/Historical — skipped at apply time.",
            reversible=False,
        )

    if not source.is_file():
        if target.is_file() and plan["rename_needed"]:
            source = target
        else:
            _mark_proposal(conn, proposal_id, STATUS_FAILED, note="Source file missing.")
            return _finish_item(
                operations.ITEM_FAILED, error="Source file missing.", reversible=False
            )

    if plan["rename_needed"] and _path_occupied(target, self_path=source):
        return _finish_item(
            operations.ITEM_SKIPPED,
            error="Target path occupied at apply time — no overwrite.",
            reversible=False,
        )

    renamed = False
    try:
        if plan["rename_needed"] and not _same_file(source, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
            renamed = True
            if not target.is_file():
                raise ApplyError("Rename reported success but target file is missing.")

        final_path = target if plan["rename_needed"] else source
        final_name = final_path.name
        st = final_path.stat()
        after_status = plan["after_asset_status"]

        conn.execute(
            """
            UPDATE assets
            SET current_path = ?,
                current_filename = ?,
                extension = ?,
                size_bytes = ?,
                mtime = ?,
                status = ?,
                folder_tag = ?,
                updated_at = ?,
                error = NULL
            WHERE asset_id = ?
            """,
            (
                str(final_path),
                final_name,
                final_path.suffix.lower(),
                int(st.st_size),
                float(st.st_mtime),
                after_status,
                _folder_tag_for(final_path, asset["repository"]),
                utc_now(),
                asset_id,
            ),
        )
        _set_memberships_conn(conn, asset_id, plan["after_category_ids"])
        refreshed = conn.execute(
            "SELECT current_path, current_filename, status FROM assets WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        if refreshed["current_path"] != str(final_path) or refreshed["current_filename"] != final_name:
            raise ApplyError("Metadata update did not match filesystem result.")
        if (
            refreshed["status"] in config.PROTECTED_STATUSES
            and asset["status"] not in config.PROTECTED_STATUSES
        ):
            raise ApplyError("Refusing to promote asset into protected status via organize apply.")

        _mark_proposal(conn, proposal_id, STATUS_APPLIED)
        return _finish_item(
            operations.ITEM_APPLIED,
            after_path=str(final_path),
            after_filename=final_name,
            after_asset_status=after_status,
            after_category_ids=plan["after_category_ids"],
            reversible=True,
        )
    except Exception as exc:  # noqa: BLE001
        if renamed and target.is_file() and not source.exists():
            try:
                target.rename(source)
            except OSError:
                _mark_proposal(conn, proposal_id, STATUS_FAILED, note=str(exc))
                return _finish_item(
                    operations.ITEM_FAILED,
                    error=f"{exc} (file left at after_path; metadata not fully updated)",
                    after_path=str(target),
                    after_filename=target.name,
                    reversible=False,
                )
        _mark_proposal(conn, proposal_id, STATUS_FAILED, note=str(exc))
        return _finish_item(operations.ITEM_FAILED, error=str(exc), reversible=False)


def _honor_controls(conn, operation_id: str, *, index: int) -> str:
    """Return continue | cancel. Blocks while paused until resume/cancel."""
    while True:
        ctrl = _read_control(conn, operation_id)
        if ctrl.get("cancel_requested") or ctrl.get("status") == operations.OP_CANCELLED:
            return "cancel"
        if ctrl.get("status") in {operations.OP_COMPLETED, operations.OP_FAILED}:
            return "cancel"
        if ctrl.get("pause_requested"):
            operations.update_operation(
                conn,
                operation_id,
                status=operations.OP_PAUSED,
                resume_from=index,
                message=f"Paused at checkpoint (resume_from={index}).",
                merge_meta={"pause_requested": False},
            )
            conn.commit()
            _update_job(phase="paused", message="Paused at checkpoint.")
            time.sleep(0.25)
            continue
        if ctrl.get("status") == operations.OP_PAUSED:
            _update_job(phase="paused", message="Paused at checkpoint.")
            time.sleep(0.25)
            continue
        return "continue"


def run_apply_job(
    *,
    proposal_ids: list[str] | None = None,
    confirm_large: bool = False,
    resume_operation_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    preview = preview_apply(proposal_ids=proposal_ids, db_path=db_path)
    applyable = preview["applyable"]

    if applyable == 0 and not resume_operation_id:
        raise ApplyError("Nothing applyable in scope (collisions/protected/missing).")
    if preview["requires_large_confirm"] and not confirm_large and not resume_operation_id:
        raise ApplyError(
            f"Large batch ({applyable} items) requires confirm_large=true "
            f"(threshold {LARGE_BATCH_THRESHOLD})."
        )

    conn = db.connect(db_path)
    try:
        if resume_operation_id:
            op = operations.get_operation_row(conn, resume_operation_id)
            if not op:
                raise ApplyError(f"Unknown operation: {resume_operation_id}")
            if op["status"] not in {
                operations.OP_PAUSED,
                operations.OP_CANCELLED,
                operations.OP_FAILED,
                operations.OP_PENDING,
            }:
                raise ApplyError(
                    f"Operation {resume_operation_id} is not resumable ({op['status']})."
                )
            operation_id = resume_operation_id
            item_rows = conn.execute(
                """
                SELECT * FROM operation_items
                WHERE operation_id = ? AND status = ?
                ORDER BY sequence ASC
                """,
                (operation_id, operations.ITEM_PENDING),
            ).fetchall()
            pending_ids = [r["proposal_id"] for r in item_rows if r["proposal_id"]]
            plans_by_id = {
                p["proposal_id"]: p for p in _build_plans(conn, proposal_ids=pending_ids)
            }
            work = [
                (r["item_id"], plans_by_id[r["proposal_id"]])
                for r in item_rows
                if r["proposal_id"] in plans_by_id
            ]
            operations.update_operation(
                conn,
                operation_id,
                status=operations.OP_RUNNING,
                message="Resuming organize apply…",
                started_at=op.get("started_at") or utc_now(),
                merge_meta={"pause_requested": False, "cancel_requested": False},
            )
            conn.commit()
        else:
            plans = _build_plans(conn, proposal_ids=proposal_ids)
            executable = [p for p in plans if p["disposition"] != "blocked_collision"]
            blocked_left = sum(1 for p in plans if p["disposition"] == "blocked_collision")
            op = operations.create_operation(
                conn,
                action_type=operations.ACTION_ORGANIZE_APPLY,
                total_items=len(executable),
                message="Organize apply started.",
                confirm_large=confirm_large,
                meta={
                    "proposal_ids": proposal_ids,
                    "blocked_left_in_queue": blocked_left,
                    "preview_counts": {
                        "applyable": preview["applyable"],
                        "blocked_collisions": preview["blocked_collisions"],
                        "skipped": preview["skipped"],
                        "failed": preview["failed"],
                    },
                },
            )
            operation_id = op["operation_id"]
            work = []
            for idx, plan in enumerate(executable):
                item = operations.add_operation_item(
                    conn,
                    operation_id=operation_id,
                    sequence=idx,
                    proposal_id=plan["proposal_id"],
                    asset_id=plan["asset_id"],
                    status=operations.ITEM_PENDING,
                    before_path=plan.get("before_path"),
                    after_path=plan.get("after_path"),
                    before_filename=plan.get("current_filename"),
                    after_filename=plan.get("proposed_filename"),
                    before_asset_status=plan.get("asset_status"),
                    after_asset_status=plan.get("after_asset_status"),
                    before_category_ids=plan.get("before_category_ids"),
                    after_category_ids=plan.get("after_category_ids"),
                    reversible=plan["disposition"] == "applyable",
                )
                work.append((item["item_id"], plan))
            operations.update_operation(
                conn,
                operation_id,
                status=operations.OP_RUNNING,
                started_at=utc_now(),
                message="Applying ready_to_apply proposals…",
                collision_count=blocked_left,
            )
            conn.commit()
    finally:
        conn.close()

    _update_job(
        running=True,
        cancel=False,
        pause=False,
        operation_id=operation_id,
        phase="applying",
        processed=0,
        total=len(work),
        applied=0,
        failed=0,
        skipped=0,
        blocked_collisions=preview.get("blocked_collisions", 0),
        message="Applying ready_to_apply proposals…",
        started_at=utc_now(),
        finished_at=None,
        writes_disk=True,
    )

    applied = failed = skipped = 0
    cancelled = False
    try:
        for index, (item_id, plan) in enumerate(work):
            conn = db.connect(db_path)
            try:
                action = _honor_controls(conn, operation_id, index=index)
                if action == "cancel":
                    cancelled = True
                    break

                operations.update_operation(
                    conn,
                    operation_id,
                    status=operations.OP_RUNNING,
                    resume_from=index,
                    message=f"Applying {index + 1}/{len(work)}…",
                )
                result = _apply_one(conn, plan, item_id=item_id)
                conn.commit()
            finally:
                conn.close()

            if result == operations.ITEM_APPLIED:
                applied += 1
            elif result == operations.ITEM_FAILED:
                failed += 1
            else:
                skipped += 1

            _update_job(
                processed=index + 1,
                applied=applied,
                failed=failed,
                skipped=skipped,
                message=f"Applied {applied}, failed {failed}, skipped {skipped}.",
            )

        conn = db.connect(db_path)
        try:
            if cancelled:
                final_status = operations.OP_CANCELLED
                message = (
                    f"Cancelled at checkpoint after {applied + failed + skipped}/{len(work)}. "
                    "Remaining pending items can be resumed."
                )
            elif failed and applied == 0 and skipped == 0:
                final_status = operations.OP_FAILED
                message = f"Apply failed ({failed} failed)."
            else:
                final_status = operations.OP_COMPLETED
                message = f"Completed: applied {applied}, failed {failed}, skipped {skipped}."

            operations.recount_operation(conn, operation_id)
            operations.update_operation(
                conn,
                operation_id,
                status=final_status,
                finished_at=utc_now(),
                message=message,
                merge_meta={"pause_requested": False, "cancel_requested": False},
            )
            db.set_meta(conn, "last_apply_at", utc_now())
            db.set_meta(conn, "last_apply_status", final_status)
            try:
                from backend.logo_management import learned_examples

                applied_ids = [
                    plan["proposal_id"]
                    for plan in plans
                    if plan.get("disposition") == "applyable"
                ]
                learned_examples.attach_operation(
                    operation_id, applied_ids, conn=conn
                )
            except Exception:  # noqa: BLE001
                pass
            conn.commit()
        finally:
            conn.close()

        _update_job(
            running=False,
            cancel=False,
            pause=False,
            phase="idle" if not cancelled else "cancelled",
            message=message,
            finished_at=utc_now(),
        )
        return {
            "ok": not cancelled and failed == 0,
            "operation_id": operation_id,
            "applied": applied,
            "failed": failed,
            "skipped": skipped,
            "blocked_collisions": preview.get("blocked_collisions", 0),
            "cancelled": cancelled,
            "status": final_status,
            "message": message,
            "job": get_apply_job_state(),
            "writes_disk": True,
        }
    except Exception as exc:  # noqa: BLE001
        conn = db.connect(db_path)
        try:
            operations.update_operation(
                conn,
                operation_id,
                status=operations.OP_FAILED,
                finished_at=utc_now(),
                message=str(exc),
            )
            conn.commit()
        finally:
            conn.close()
        _update_job(running=False, phase="failed", message=str(exc), finished_at=utc_now())
        raise


def start_apply_background(
    *,
    proposal_ids: list[str] | None = None,
    confirm_large: bool = False,
    resume_operation_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    with _job_lock:
        if _job_state["running"]:
            return {
                "ok": False,
                "error": "An apply job is already running.",
                "job": dict(_job_state),
            }

    try:
        if not resume_operation_id:
            preview = preview_apply(proposal_ids=proposal_ids, db_path=db_path)
            if preview["applyable"] == 0:
                return {
                    "ok": False,
                    "error": preview.get("block_reason")
                    or "Nothing applyable in scope (collisions/protected/missing).",
                    "preview": preview,
                    "writes_disk": False,
                }
            if preview["requires_large_confirm"] and not confirm_large:
                return {
                    "ok": False,
                    "error": (
                        f"Large batch ({preview['applyable']} items) requires "
                        f"confirm_large=true (threshold {LARGE_BATCH_THRESHOLD})."
                    ),
                    "requires_large_confirm": True,
                    "preview": preview,
                    "writes_disk": False,
                }
    except ApplyError as exc:
        return {"ok": False, "error": str(exc), "writes_disk": False}

    def _runner() -> None:
        try:
            run_apply_job(
                proposal_ids=proposal_ids,
                confirm_large=confirm_large,
                resume_operation_id=resume_operation_id,
                db_path=db_path,
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(
                running=False,
                phase="failed",
                message=str(exc),
                finished_at=utc_now(),
            )

    thread = threading.Thread(target=_runner, name="logo-organize-apply", daemon=True)
    thread.start()
    time.sleep(0.05)
    return {
        "ok": True,
        "job": get_apply_job_state(),
        "writes_disk": True,
        "message": "Apply job started.",
    }
