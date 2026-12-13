"""
FILE GUIDE — logo_management/proposals.py
=========================================
Persisted rename/category proposals + human review decisions (SIM-398 / SIM-397).

Organize Logos reviews these rows. Approve moves status to `ready_to_apply` only —
never renames, moves, or writes logo files (Phase 3 Operations). Shared upsert
helpers let SIM-397's generation job fill the same table. SIM-542 also mirrors
accept/reject into suggestion_decisions for cross-session assist persistence.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.logo_management import categories, config, db, naming_rules, suggestion_store

STATUS_PENDING = "pending"
STATUS_UNCERTAIN = "uncertain"
STATUS_READY = "ready_to_apply"
STATUS_REJECTED = "rejected"
STATUS_DEFERRED = "deferred"
STATUS_APPLIED = "applied"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"

REVIEWABLE = frozenset({STATUS_PENDING, STATUS_UNCERTAIN, STATUS_DEFERRED})
QUEUE_STATUSES = frozenset(
    {
        STATUS_PENDING,
        STATUS_UNCERTAIN,
        STATUS_READY,
        STATUS_REJECTED,
        STATUS_DEFERRED,
        STATUS_APPLIED,
        STATUS_FAILED,
        STATUS_SKIPPED,
    }
)
ACTIVE_NAME_STATUSES = frozenset({STATUS_PENDING, STATUS_UNCERTAIN, STATUS_READY, STATUS_DEFERRED})

ACTION_APPROVE = "approve"
ACTION_REJECT = "reject"
ACTION_DEFER = "defer"
ACTIONS = frozenset({ACTION_APPROVE, ACTION_REJECT, ACTION_DEFER})

PROTECTED_ASSET_STATUSES = frozenset({"Active", "Historical"})


class ProposalError(ValueError):
    """User-facing proposal/review validation error."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _parse_json_list(raw: str | None) -> list:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else []


def _dump_list(value: list | None) -> str:
    return json.dumps(list(value or []), separators=(",", ":"))


def _category_summaries(conn, category_ids: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for cid in category_ids:
        row = conn.execute(
            "SELECT category_id, name, family, parent_id FROM categories WHERE category_id = ?",
            (cid,),
        ).fetchone()
        if row:
            out.append(
                {
                    "category_id": row["category_id"],
                    "name": row["name"],
                    "family": row["family"],
                    "parent_id": row["parent_id"],
                    "family_label": categories.FAMILY_LABELS.get(row["family"], row["family"]),
                }
            )
        else:
            out.append({"category_id": cid, "name": "(missing)", "family": "", "missing": True})
    return out


def _asset_payload(row) -> dict[str, Any]:
    return {
        "asset_id": row["asset_id"],
        "repository": row["repository"],
        "path": row["current_path"],
        "filename": row["current_filename"],
        "status": row["status"],
        "folder_tag": row["folder_tag"],
        "has_thumbnail": bool(
            row["content_hash"] and (config.THUMB_DIR / f"{row['content_hash']}.png").is_file()
        ),
        "protected": row["status"] in PROTECTED_ASSET_STATUSES,
        "content_hash": row["content_hash"],
        "width": row["width"] if "width" in row.keys() else None,
        "height": row["height"] if "height" in row.keys() else None,
    }


def detect_collisions(
    conn,
    *,
    proposed_filename: str,
    exclude_proposal_id: str | None = None,
    exclude_asset_id: str | None = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Competing indexed assets + other active proposals with the same filename."""
    name = Path(proposed_filename or "").name
    if not name:
        return []
    hits: list[dict[str, Any]] = []

    asset_clauses = ["LOWER(current_filename) = LOWER(?)"]
    asset_params: list[Any] = [name]
    if exclude_asset_id:
        asset_clauses.append("asset_id != ?")
        asset_params.append(exclude_asset_id)
    for row in conn.execute(
        f"""
        SELECT asset_id, current_filename, current_path, status, repository
        FROM assets
        WHERE {' AND '.join(asset_clauses)}
        ORDER BY current_path COLLATE NOCASE
        LIMIT ?
        """,
        [*asset_params, limit],
    ).fetchall():
        hits.append(
            {
                "kind": "asset",
                "asset_id": row["asset_id"],
                "filename": row["current_filename"],
                "path": row["current_path"],
                "status": row["status"],
                "repository": row["repository"],
            }
        )

    prop_clauses = [
        "LOWER(proposed_filename) = LOWER(?)",
        f"status IN ({','.join('?' for _ in ACTIVE_NAME_STATUSES)})",
    ]
    prop_params: list[Any] = [name, *ACTIVE_NAME_STATUSES]
    if exclude_proposal_id:
        prop_clauses.append("proposal_id != ?")
        prop_params.append(exclude_proposal_id)
    if exclude_asset_id:
        prop_clauses.append("asset_id != ?")
        prop_params.append(exclude_asset_id)
    for row in conn.execute(
        f"""
        SELECT proposal_id, asset_id, proposed_filename, status
        FROM proposals
        WHERE {' AND '.join(prop_clauses)}
        ORDER BY updated_at DESC
        LIMIT ?
        """,
        [*prop_params, limit],
    ).fetchall():
        hits.append(
            {
                "kind": "proposal",
                "proposal_id": row["proposal_id"],
                "asset_id": row["asset_id"],
                "filename": row["proposed_filename"],
                "status": row["status"],
            }
        )
    return hits[:limit]


def _parse_assist(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _row_to_proposal(conn, row, *, include_asset: bool = True) -> dict[str, Any]:
    category_ids = [str(x) for x in _parse_json_list(row["proposed_category_ids"])]
    collisions = _parse_json_list(row["collision_details"])
    assist_raw = None
    try:
        assist_raw = row["assist_json"]
    except (KeyError, IndexError):
        assist_raw = None
    payload = {
        "proposal_id": row["proposal_id"],
        "asset_id": row["asset_id"],
        "proposed_filename": row["proposed_filename"],
        "proposed_category_ids": category_ids,
        "proposed_categories": _category_summaries(conn, category_ids),
        "current_filename": row["current_filename"],
        "source": row["source"],
        "confidence": row["confidence"],
        "uncertain": bool(row["uncertain"]),
        "status": row["status"],
        "collision": bool(row["collision"]),
        "collision_details": collisions,
        "rationale": row["rationale"],
        "assist": _parse_assist(assist_raw),
        "reviewer_note": row["reviewer_note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "decided_at": row["decided_at"],
        "writes_disk": False,
        "apply_phase": 3,
    }
    if include_asset:
        asset_row = conn.execute(
            "SELECT * FROM assets WHERE asset_id = ?", (row["asset_id"],)
        ).fetchone()
        payload["asset"] = _asset_payload(asset_row) if asset_row else None
    return payload


def refresh_collision_flags(conn, proposal_id: str) -> None:
    row = conn.execute(
        "SELECT proposal_id, asset_id, proposed_filename FROM proposals WHERE proposal_id = ?",
        (proposal_id,),
    ).fetchone()
    if not row:
        return
    hits = detect_collisions(
        conn,
        proposed_filename=row["proposed_filename"],
        exclude_proposal_id=row["proposal_id"],
        exclude_asset_id=row["asset_id"],
    )
    # Collisions are review blockers — mark uncertain so Organize can filter them.
    conn.execute(
        """
        UPDATE proposals
        SET collision = ?,
            collision_details = ?,
            uncertain = CASE WHEN ? = 1 THEN 1 ELSE uncertain END,
            status = CASE
                WHEN ? = 1 AND status = 'pending' THEN 'uncertain'
                ELSE status
            END,
            updated_at = ?
        WHERE proposal_id = ?
        """,
        (
            1 if hits else 0,
            _dump_list(hits),
            1 if hits else 0,
            1 if hits else 0,
            _now(),
            proposal_id,
        ),
    )


def upsert_proposal(
    *,
    asset_id: str,
    proposed_filename: str,
    proposed_category_ids: list[str] | None = None,
    source: str = "manual",
    confidence: float | None = None,
    uncertain: bool = False,
    rationale: str | None = None,
    assist: dict[str, Any] | None = None,
    status: str | None = None,
    force: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Create or refresh a proposal for an asset.

    By default does not overwrite ready_to_apply / rejected rows (SIM-397 idempotency).
    Pass force=True for explicit manual review edits that recreate a decision.
    """
    name = Path(proposed_filename or "").name.strip()
    if not name:
        raise ProposalError("proposed_filename is required.")
    if status and status not in QUEUE_STATUSES:
        raise ProposalError(f"Invalid status: {status}")

    conn = db.connect(db_path)
    try:
        categories.ensure_default_categories(conn)
        asset = conn.execute("SELECT * FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
        if not asset:
            raise ProposalError(f"Asset not found: {asset_id}")

        cat_ids = list(dict.fromkeys(str(x) for x in (proposed_category_ids or []) if x))
        for cid in cat_ids:
            row = conn.execute(
                "SELECT 1 FROM categories WHERE category_id = ?", (cid,)
            ).fetchone()
            if not row:
                raise ProposalError(f"Unknown category_id: {cid}")

        existing = conn.execute(
            "SELECT * FROM proposals WHERE asset_id = ?", (asset_id,)
        ).fetchone()
        now = _now()
        target_status = status or (STATUS_UNCERTAIN if uncertain else STATUS_PENDING)
        assist_json = (
            json.dumps(assist, separators=(",", ":")) if assist is not None else None
        )

        if existing and existing["status"] in {STATUS_READY, STATUS_REJECTED} and not force:
            return _row_to_proposal(conn, existing)

        if existing:
            proposal_id = existing["proposal_id"]
            conn.execute(
                """
                UPDATE proposals SET
                    proposed_filename = ?,
                    proposed_category_ids = ?,
                    current_filename = ?,
                    source = ?,
                    confidence = ?,
                    uncertain = ?,
                    status = ?,
                    rationale = ?,
                    assist_json = ?,
                    updated_at = ?,
                    decided_at = NULL
                WHERE proposal_id = ?
                """,
                (
                    name,
                    _dump_list(cat_ids),
                    asset["current_filename"],
                    source,
                    confidence,
                    1 if uncertain or target_status == STATUS_UNCERTAIN else 0,
                    target_status,
                    rationale,
                    assist_json,
                    now,
                    proposal_id,
                ),
            )
        else:
            proposal_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO proposals (
                    proposal_id, asset_id, proposed_filename, proposed_category_ids,
                    current_filename, source, confidence, uncertain, status,
                    collision, collision_details, rationale, assist_json, reviewer_note,
                    created_at, updated_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '[]', ?, ?, NULL, ?, ?, NULL)
                """,
                (
                    proposal_id,
                    asset_id,
                    name,
                    _dump_list(cat_ids),
                    asset["current_filename"],
                    source,
                    confidence,
                    1 if uncertain or target_status == STATUS_UNCERTAIN else 0,
                    target_status,
                    rationale,
                    assist_json,
                    now,
                    now,
                ),
            )

        refresh_collision_flags(conn, proposal_id)
        # Also refresh peers that may collide with this new name.
        peers = detect_collisions(
            conn,
            proposed_filename=name,
            exclude_proposal_id=proposal_id,
            exclude_asset_id=asset_id,
        )
        for peer in peers:
            if peer.get("kind") == "proposal" and peer.get("proposal_id"):
                refresh_collision_flags(conn, peer["proposal_id"])

        conn.commit()
        row = conn.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        return _row_to_proposal(conn, row)
    finally:
        conn.close()


def proposal_counts(db_path: Path | None = None) -> dict[str, int]:
    conn = db.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS c FROM proposals GROUP BY status"
        ).fetchall()
        counts = {status: 0 for status in QUEUE_STATUSES}
        for row in rows:
            counts[row["status"]] = row["c"]
        counts["pending_review"] = counts[STATUS_PENDING] + counts[STATUS_UNCERTAIN]
        counts["pending"] = counts[STATUS_PENDING]
        counts["uncertain"] = counts[STATUS_UNCERTAIN]
        counts["total"] = sum(row["c"] for row in rows)
        counts["collisions"] = conn.execute(
            "SELECT COUNT(*) AS c FROM proposals WHERE collision = 1 "
            "AND status IN (?, ?, ?)",
            (STATUS_PENDING, STATUS_UNCERTAIN, STATUS_DEFERRED),
        ).fetchone()["c"]
        return counts
    finally:
        conn.close()


def list_proposals(
    *,
    status: str | None = None,
    q: str | None = None,
    collision: bool | None = None,
    repository: str | None = None,
    asset_status: str | None = None,
    sort: str = "updated_desc",
    limit: int = 48,
    offset: int = 0,
    grouped: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    if status and status not in QUEUE_STATUSES and status != "pending_review":
        raise ProposalError(f"Unknown status filter: {status}")

    clauses: list[str] = []
    params: list[Any] = []
    if status == "pending_review":
        clauses.append("p.status IN (?, ?)")
        params.extend([STATUS_PENDING, STATUS_UNCERTAIN])
    elif status:
        clauses.append("p.status = ?")
        params.append(status)
    if q:
        like = f"%{q.strip()}%"
        clauses.append(
            "(p.proposed_filename LIKE ? OR p.current_filename LIKE ? OR a.current_path LIKE ?)"
        )
        params.extend([like, like, like])
    if collision is True:
        clauses.append("p.collision = 1")
    elif collision is False:
        clauses.append("p.collision = 0")
    if repository:
        clauses.append("a.repository = ?")
        params.append(repository)
    if asset_status:
        clauses.append("a.status = ?")
        params.append(asset_status)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    order = {
        "updated_desc": "p.updated_at DESC",
        "updated_asc": "p.updated_at ASC",
        "filename_asc": "p.proposed_filename COLLATE NOCASE ASC",
        "filename_desc": "p.proposed_filename COLLATE NOCASE DESC",
        "current_asc": "p.current_filename COLLATE NOCASE ASC",
    }.get(sort, "p.updated_at DESC")

    conn = db.connect(db_path)
    try:
        from backend.logo_management import organize_groups

        total = conn.execute(
            f"""
            SELECT COUNT(*) AS c
            FROM proposals p
            JOIN assets a ON a.asset_id = p.asset_id
            {where}
            """,
            params,
        ).fetchone()["c"]
        fetch_limit = 100000 if grouped else limit
        fetch_offset = 0 if grouped else offset
        rows = conn.execute(
            f"""
            SELECT p.*
            FROM proposals p
            JOIN assets a ON a.asset_id = p.asset_id
            {where}
            ORDER BY {order}
            LIMIT ? OFFSET ?
            """,
            [*params, fetch_limit, fetch_offset],
        ).fetchall()
        hash_map = organize_groups.hash_to_group_id(conn)
        items = [
            organize_groups.annotate_proposal(conn, _row_to_proposal(conn, row), hash_map=hash_map)
            for row in rows
        ]
        cards = organize_groups.build_cards(conn, items) if grouped else organize_groups.build_cards(conn, items)
        by_proposal = {}
        for card in cards or []:
            for pid in card.get("member_ids") or []:
                by_proposal[pid] = card
        for item in items:
            card = by_proposal.get(item.get("proposal_id"))
            if card and card.get("kind") == "variant_group":
                item["member_ids"] = list(card.get("member_ids") or [])
                item["member_count"] = card.get("member_count")
                item["group_id"] = card.get("group_id")
            else:
                item["member_ids"] = [item.get("proposal_id")]
                item["member_count"] = 1
        payload = {
            "total": total,
            "limit": limit,
            "offset": offset,
            "sort": sort,
            "status": status,
            "items": items,
            "counts": proposal_counts(db_path),
            "writes_disk": False,
            "grouped": bool(grouped),
            "learned_session_count": __import__(
                "backend.logo_management.learned_examples", fromlist=["session_count"]
            ).session_count(db_path=db_path),
            "messages": {
                "protection": (
                    "Active and Historical logos stay protected. Organize never assigns a "
                    "logo to a team or league — that remains a separate entity edit."
                ),
                "apply": (
                    "Approving queues items as ready_to_apply. Disk rename/move happens in "
                    "Phase 3 Operations — not here."
                ),
            },
        }
        if grouped:
            page_cards = (cards or [])[offset : offset + limit]
            page_ids = {
                pid
                for card in page_cards
                for pid in (card.get("member_ids") or [])
                if pid
            }
            payload["cards"] = page_cards
            payload["card_total"] = len(cards or [])
            payload["total"] = len(cards or [])
            payload["items"] = [row for row in items if row.get("proposal_id") in page_ids]
        return payload
    finally:
        conn.close()


def get_proposal(proposal_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        if not row:
            return None
        from backend.logo_management import organize_groups

        return organize_groups.annotate_proposal(conn, _row_to_proposal(conn, row))
    finally:
        conn.close()


def update_proposal(
    proposal_id: str,
    *,
    proposed_filename: str | None = None,
    proposed_category_ids: list[str] | None = None,
    reviewer_note: str | None = None,
    uncertain: bool | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Manual edit of name/categories before approve. Does not write disk."""
    conn = db.connect(db_path)
    try:
        categories.ensure_default_categories(conn)
        row = conn.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        if not row:
            raise ProposalError(f"Proposal not found: {proposal_id}")

        name = row["proposed_filename"]
        if proposed_filename is not None:
            name = Path(proposed_filename).name.strip()
            if not name:
                raise ProposalError("proposed_filename cannot be empty.")

        cat_ids = [str(x) for x in _parse_json_list(row["proposed_category_ids"])]
        if proposed_category_ids is not None:
            cat_ids = list(dict.fromkeys(str(x) for x in proposed_category_ids if x))
            for cid in cat_ids:
                found = conn.execute(
                    "SELECT 1 FROM categories WHERE category_id = ?", (cid,)
                ).fetchone()
                if not found:
                    raise ProposalError(f"Unknown category_id: {cid}")

        note = row["reviewer_note"] if reviewer_note is None else reviewer_note
        unc = row["uncertain"] if uncertain is None else (1 if uncertain else 0)
        # Editing a decided row returns it to pending for re-review.
        new_status = row["status"]
        decided_at = row["decided_at"]
        if row["status"] in {STATUS_READY, STATUS_REJECTED, STATUS_DEFERRED}:
            new_status = STATUS_UNCERTAIN if unc else STATUS_PENDING
            decided_at = None

        conn.execute(
            """
            UPDATE proposals SET
                proposed_filename = ?,
                proposed_category_ids = ?,
                uncertain = ?,
                status = ?,
                reviewer_note = ?,
                updated_at = ?,
                decided_at = ?
            WHERE proposal_id = ?
            """,
            (name, _dump_list(cat_ids), unc, new_status, note, _now(), decided_at, proposal_id),
        )
        refresh_collision_flags(conn, proposal_id)
        peers = detect_collisions(
            conn,
            proposed_filename=name,
            exclude_proposal_id=proposal_id,
            exclude_asset_id=row["asset_id"],
        )
        for peer in peers:
            if peer.get("kind") == "proposal" and peer.get("proposal_id"):
                refresh_collision_flags(conn, peer["proposal_id"])
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        payload = _row_to_proposal(conn, updated)
        try:
            from backend.logo_management import learned_examples

            asset = conn.execute(
                "SELECT * FROM assets WHERE asset_id = ?", (row["asset_id"],)
            ).fetchone()
            old_cats = [str(x) for x in _parse_json_list(row["proposed_category_ids"])]
            new_cats = [str(x) for x in (payload.get("proposed_category_ids") or [])]
            if new_cats and new_cats != old_cats:
                learned_examples.learn_from_proposal(
                    action="approve",
                    proposal=payload,
                    asset=dict(asset) if asset else None,
                    edited=True,
                    conn=conn,
                )
                conn.commit()
                learned_examples.rescore_pending_proposals(db_path=db_path)
        except Exception:  # noqa: BLE001
            pass
        return payload
    finally:
        conn.close()


def _apply_decision(
    conn,
    row,
    *,
    action: str,
    reviewer_note: str | None,
    allow_collision: bool,
) -> dict[str, Any]:
    if action not in ACTIONS:
        raise ProposalError(f"Unknown action: {action}")

    proposal_id = row["proposal_id"]
    refresh_collision_flags(conn, proposal_id)
    row = conn.execute(
        "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
    ).fetchone()

    if action == ACTION_APPROVE:
        if row["collision"] and not allow_collision:
            return {
                "ok": False,
                "proposal_id": proposal_id,
                "error": "Unresolved filename collision — edit the proposed name before approve.",
                "collision": True,
                "collision_details": _parse_json_list(row["collision_details"]),
                "status": row["status"],
            }
        new_status = STATUS_READY
    elif action == ACTION_REJECT:
        new_status = STATUS_REJECTED
    else:
        new_status = STATUS_DEFERRED

    note = row["reviewer_note"] if reviewer_note is None else reviewer_note
    now = _now()
    conn.execute(
        """
        UPDATE proposals SET
            status = ?,
            reviewer_note = ?,
            updated_at = ?,
            decided_at = ?
        WHERE proposal_id = ?
        """,
        (new_status, note, now, now, proposal_id),
    )
    # Approving never mutates asset status, path, or memberships.
    asset = conn.execute(
        "SELECT status, current_path, current_filename, content_hash "
        "FROM assets WHERE asset_id = ?",
        (row["asset_id"],),
    ).fetchone()
    updated = conn.execute(
        "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
    ).fetchone()
    proposal_payload = _row_to_proposal(conn, updated)
    # SIM-542: mirror accept/reject into durable suggestion_decisions.
    try:
        suggestion_store.record_proposal_decision(
            action=action,
            proposal=proposal_payload,
            asset=dict(asset) if asset else None,
            conn=conn,
        )
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.logo_management import learned_examples

        learned_examples.learn_from_proposal(
            action=action,
            proposal=proposal_payload,
            asset=dict(asset) if asset else None,
            conn=conn,
        )
    except Exception:  # noqa: BLE001
        pass
    return {
        "ok": True,
        "proposal_id": proposal_id,
        "status": new_status,
        "writes_disk": False,
        "asset_unchanged": {
            "status": asset["status"] if asset else None,
            "path": asset["current_path"] if asset else None,
            "filename": asset["current_filename"] if asset else None,
        },
        "proposal": proposal_payload,
    }


def decide_proposal(
    proposal_id: str,
    *,
    action: str,
    reviewer_note: str | None = None,
    allow_collision: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        if not row:
            raise ProposalError(f"Proposal not found: {proposal_id}")
        result = _apply_decision(
            conn,
            row,
            action=action,
            reviewer_note=reviewer_note,
            allow_collision=allow_collision,
        )
        if result.get("ok"):
            conn.commit()
            try:
                from backend.logo_management import learned_examples

                learned_examples.rescore_pending_proposals(db_path=db_path)
            except Exception:  # noqa: BLE001
                pass
        else:
            conn.rollback()
        return result
    finally:
        conn.close()


def batch_decide(
    *,
    proposal_ids: list[str],
    action: str,
    reviewer_note: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Apply approve/reject/defer to many proposals.

    Approve: unresolved collisions are blocked (not force-approved). Other selected
    non-colliding rows may still succeed — the batch is not "fully" approved until
    conflicts are resolved.
    """
    ids = list(dict.fromkeys(str(x) for x in (proposal_ids or []) if x))
    if not ids:
        raise ProposalError("proposal_ids is required.")
    if action not in ACTIONS:
        raise ProposalError(f"Unknown action: {action}")

    conn = db.connect(db_path)
    try:
        # Pre-scan mutual collisions among the batch for approve.
        blocked_ids: set[str] = set()
        if action == ACTION_APPROVE:
            rows_by_id = {}
            for pid in ids:
                row = conn.execute(
                    "SELECT * FROM proposals WHERE proposal_id = ?", (pid,)
                ).fetchone()
                if row:
                    rows_by_id[pid] = row
                    refresh_collision_flags(conn, pid)
            # Reload after refresh
            rows_by_id = {
                pid: conn.execute(
                    "SELECT * FROM proposals WHERE proposal_id = ?", (pid,)
                ).fetchone()
                for pid in ids
                if conn.execute(
                    "SELECT 1 FROM proposals WHERE proposal_id = ?", (pid,)
                ).fetchone()
            }
            name_groups: dict[str, list[str]] = {}
            for pid, row in rows_by_id.items():
                if not row:
                    continue
                key = row["proposed_filename"].lower()
                name_groups.setdefault(key, []).append(pid)
                if row["collision"]:
                    blocked_ids.add(pid)
            for group in name_groups.values():
                if len(group) > 1:
                    blocked_ids.update(group)

        results: list[dict[str, Any]] = []
        approved = 0
        rejected = 0
        deferred = 0
        blocked = 0
        missing = 0

        for pid in ids:
            row = conn.execute(
                "SELECT * FROM proposals WHERE proposal_id = ?", (pid,)
            ).fetchone()
            if not row:
                missing += 1
                results.append({"ok": False, "proposal_id": pid, "error": "Not found."})
                continue
            if action == ACTION_APPROVE and pid in blocked_ids:
                blocked += 1
                refresh_collision_flags(conn, pid)
                fresh = conn.execute(
                    "SELECT * FROM proposals WHERE proposal_id = ?", (pid,)
                ).fetchone()
                results.append(
                    {
                        "ok": False,
                        "proposal_id": pid,
                        "error": "Unresolved filename collision — edit before approve.",
                        "collision": True,
                        "collision_details": _parse_json_list(fresh["collision_details"])
                        if fresh
                        else [],
                        "status": fresh["status"] if fresh else row["status"],
                    }
                )
                continue

            result = _apply_decision(
                conn,
                row,
                action=action,
                reviewer_note=reviewer_note,
                allow_collision=False,
            )
            results.append(result)
            if not result.get("ok"):
                blocked += 1
            elif action == ACTION_APPROVE:
                approved += 1
            elif action == ACTION_REJECT:
                rejected += 1
            else:
                deferred += 1

        conn.commit()
        try:
            from backend.logo_management import learned_examples

            learned_examples.rescore_pending_proposals(db_path=db_path)
        except Exception:  # noqa: BLE001
            pass
        fully_applied = blocked == 0 and missing == 0
        return {
            "ok": fully_applied,
            "action": action,
            "writes_disk": False,
            "requested": len(ids),
            "approved": approved,
            "rejected": rejected,
            "deferred": deferred,
            "blocked_collisions": blocked if action == ACTION_APPROVE else 0,
            "missing": missing,
            "fully_approved": action == ACTION_APPROVE and fully_applied and approved == len(ids),
            "message": (
                None
                if fully_applied
                else (
                    "Some selected proposals still have unresolved filename collisions. "
                    "Edit conflicting names, then approve those rows."
                    if action == ACTION_APPROVE
                    else "Some proposals could not be updated."
                )
            ),
            "results": results,
            "counts": proposal_counts(db_path),
        }
    finally:
        conn.close()


def seed_proposals_from_naming_rules(
    *,
    repository: str | None = "new",
    asset_status: str | None = "New",
    limit: int = 500,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Lightweight bridge for Organize UAT when SIM-397 generation is not yet run:
    create/refresh pending proposals via Naming Rules preview. Never writes disk.
    """
    limit = max(1, min(int(limit), 5000))
    conn = db.connect(db_path)
    try:
        clauses = ["1=1"]
        params: list[Any] = []
        if repository:
            clauses.append("repository = ?")
            params.append(repository)
        if asset_status:
            clauses.append("status = ?")
            params.append(asset_status)
        rows = conn.execute(
            f"""
            SELECT asset_id, current_filename FROM assets
            WHERE {' AND '.join(clauses)}
            ORDER BY current_filename COLLATE NOCASE
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
    finally:
        conn.close()

    created = 0
    refreshed = 0
    skipped = 0
    items: list[dict[str, Any]] = []
    for row in rows:
        preview = naming_rules.preview_filename(
            filename=row["current_filename"],
            asset_id=row["asset_id"],
            db_path=db_path,
        )
        if not preview.get("ok"):
            skipped += 1
            continue
        proposed = preview["preview"]["proposed_filename"]
        memberships = categories.get_asset_memberships(row["asset_id"], db_path=db_path)
        cat_ids = [m["category_id"] for m in memberships.get("memberships") or []]
        before = get_proposal_for_asset(row["asset_id"], db_path=db_path)
        item = upsert_proposal(
            asset_id=row["asset_id"],
            proposed_filename=proposed,
            proposed_category_ids=cat_ids,
            source="rule",
            confidence=0.55 if preview["preview"].get("changed") else 0.35,
            uncertain=bool(preview.get("collision")) or not preview["preview"].get("changed"),
            rationale="Seeded from Naming Rules preview for Organize review (no disk apply).",
            db_path=db_path,
        )
        if before:
            refreshed += 1
        else:
            created += 1
        items.append(item)

    return {
        "ok": True,
        "created": created,
        "refreshed": refreshed,
        "skipped": skipped,
        "examined": len(rows),
        "writes_disk": False,
        "counts": proposal_counts(db_path),
        "items_sample": items[:10],
    }


def get_proposal_for_asset(asset_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM proposals WHERE asset_id = ?", (asset_id,)
        ).fetchone()
        return _row_to_proposal(conn, row) if row else None
    finally:
        conn.close()
