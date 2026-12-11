"""
FILE GUIDE — logo_management/variants.py
========================================
SIM-536 visual near-duplicate / variant review (Phase 4).

Groups assets whose distinct content hashes cluster by CLIP or handcrafted
embedding similarity. Same protect / confirm-delete → trash + Operations
gates as exact SHA-256 duplicates. Soft name/size/stem matches are out of
scope (SIM-539).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from backend.logo_management import config, db, embed_index
from backend.logo_management.duplicates import (
    MARK_DUPLICATE,
    MARK_EXCLUDED,
    MARK_NONE,
    MARK_OPTIONS,
    ROLE_CANONICAL,
    ROLE_DUPLICATE,
    ROLE_EXCLUDED,
    DuplicateError,
    _member_payload,
    _now,
    _trash_root,
)


def variant_counts(db_path: Path | None = None, conn=None) -> dict[str, int]:
    own = conn is None
    if own:
        conn = db.connect(db_path)
    try:
        groups = conn.execute("SELECT COUNT(*) AS c FROM variant_groups").fetchone()["c"]
        reviewed = conn.execute(
            """
            SELECT COUNT(*) AS c FROM variant_decisions d
            WHERE d.canonical_asset_id IS NOT NULL
              AND EXISTS (SELECT 1 FROM variant_groups g WHERE g.group_id = d.group_id)
            """
        ).fetchone()["c"]
        return {
            "variant_groups": int(groups or 0),
            "variant_groups_reviewed": int(reviewed or 0),
            "variant_groups_unreviewed": max(0, int(groups or 0) - int(reviewed or 0)),
        }
    finally:
        if own:
            conn.close()


def list_variant_groups(
    *,
    reviewed: str | None = None,
    q: str | None = None,
    limit: int = 48,
    offset: int = 0,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Paged visual near-duplicate groups (different content hashes)."""
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    filter_key = (reviewed or "all").strip().lower()
    if filter_key not in {"all", "reviewed", "unreviewed"}:
        raise DuplicateError("reviewed must be all, reviewed, or unreviewed.")

    conn = db.connect(db_path)
    try:
        params: list[Any] = []
        q_clause = ""
        if q:
            like = f"%{q.strip()}%"
            # member_hashes is a JSON array of content hashes; also match filenames via assets.
            q_clause = """
              AND (
                g.member_hashes LIKE ?
                OR g.group_id LIKE ?
                OR EXISTS (
                  SELECT 1 FROM assets aq
                  WHERE aq.error IS NULL
                    AND aq.content_hash IS NOT NULL
                    AND instr(g.member_hashes, '"' || aq.content_hash || '"') > 0
                    AND (
                      aq.current_filename LIKE ? OR aq.current_path LIKE ?
                      OR aq.folder_tag LIKE ? OR aq.asset_id LIKE ?
                    )
                )
              )
            """
            params.extend([like, like, like, like, like, like])

        reviewed_join = "LEFT JOIN variant_decisions d ON d.group_id = g.group_id"
        reviewed_clause = ""
        if filter_key == "reviewed":
            reviewed_clause = " AND d.canonical_asset_id IS NOT NULL"
        elif filter_key == "unreviewed":
            reviewed_clause = " AND (d.canonical_asset_id IS NULL OR d.group_id IS NULL)"

        base = f"""
            FROM variant_groups g
            {reviewed_join}
            WHERE 1=1{q_clause}{reviewed_clause}
        """
        total = conn.execute(f"SELECT COUNT(*) AS c {base}", params).fetchone()["c"]
        rows = conn.execute(
            f"""
            SELECT g.group_id, g.member_hashes, g.member_hash_count, g.max_similarity,
                   g.built_at, d.canonical_asset_id, d.reviewed_at, d.note, d.mark_others
            {base}
            ORDER BY
                CASE WHEN d.canonical_asset_id IS NULL THEN 0 ELSE 1 END,
                g.member_hash_count DESC,
                g.max_similarity DESC,
                g.group_id
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

        items: list[dict[str, Any]] = []
        for row in rows:
            hashes = json.loads(row["member_hashes"] or "[]")
            preview = conn.execute(
                """
                SELECT asset_id, content_hash, current_filename, status
                FROM assets
                WHERE content_hash IN ({placeholders}) AND error IS NULL
                ORDER BY
                    CASE status WHEN 'Active' THEN 0 WHEN 'Historical' THEN 1 ELSE 2 END,
                    current_filename COLLATE NOCASE
                LIMIT 1
                """.format(placeholders=",".join("?" * len(hashes))),
                hashes,
            ).fetchone() if hashes else None
            member_count = conn.execute(
                f"""
                SELECT COUNT(*) AS c FROM assets
                WHERE error IS NULL AND content_hash IN ({",".join("?" * len(hashes))})
                """,
                hashes,
            ).fetchone()["c"] if hashes else 0
            protected_count = conn.execute(
                f"""
                SELECT COUNT(*) AS c FROM assets
                WHERE error IS NULL AND status IN ('Active', 'Historical')
                  AND content_hash IN ({",".join("?" * len(hashes))})
                """,
                hashes,
            ).fetchone()["c"] if hashes else 0
            items.append(
                {
                    "group_id": row["group_id"],
                    "member_hashes": hashes,
                    "member_hash_count": int(row["member_hash_count"]),
                    "member_count": int(member_count),
                    "protected_count": int(protected_count or 0),
                    "max_similarity": row["max_similarity"],
                    "sample_filename": preview["current_filename"] if preview else None,
                    "canonical_asset_id": row["canonical_asset_id"],
                    "reviewed": bool(row["canonical_asset_id"]),
                    "reviewed_at": row["reviewed_at"],
                    "note": row["note"],
                    "mark_others": row["mark_others"],
                    "preview_asset_id": preview["asset_id"] if preview else None,
                    "has_thumbnail": bool(
                        preview
                        and preview["content_hash"]
                        and (config.THUMB_DIR / f"{preview['content_hash']}.png").is_file()
                    ),
                    "kind": "visual_variant",
                    "kind_label": "Visual variant (near-duplicate)",
                    "built_at": row["built_at"],
                }
            )

        counts = {**variant_counts(conn=conn), **_exact_counts_subset(conn)}
        status = embed_index.index_status(db_path=db_path)
        return {
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "reviewed_filter": filter_key,
            "items": items,
            "counts": counts,
            "index": status,
            "writes_disk": False,
            "auto_deletes": False,
            "distinctions": {
                "exact_duplicate": "Same SHA-256 — Exact duplicates tab.",
                "variant": "Different hash, visually similar via CLIP / handcrafted embed.",
                "soft_match": "Name/size/stem — separate soft-match queue (not here).",
            },
        }
    finally:
        conn.close()


def _exact_counts_subset(conn) -> dict[str, int]:
    group_row = conn.execute(
        """
        SELECT COUNT(*) AS groups FROM (
            SELECT content_hash FROM assets
            WHERE content_hash IS NOT NULL AND content_hash != '' AND error IS NULL
            GROUP BY content_hash HAVING COUNT(*) >= 2
        )
        """
    ).fetchone()
    return {"duplicate_groups": int(group_row["groups"] or 0)}


def get_variant_group(group_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    if not group_id or not str(group_id).strip():
        return None
    gid = str(group_id).strip().lower()
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM variant_groups WHERE group_id = ?", (gid,)
        ).fetchone()
        if not row:
            # tolerate non-lowered ids
            row = conn.execute(
                "SELECT * FROM variant_groups WHERE group_id = ?", (str(group_id).strip(),)
            ).fetchone()
        if not row:
            return None
        hashes = json.loads(row["member_hashes"] or "[]")
        if not hashes:
            return None
        members = conn.execute(
            f"""
            SELECT * FROM assets
            WHERE error IS NULL AND content_hash IN ({",".join("?" * len(hashes))})
            ORDER BY
                CASE status WHEN 'Active' THEN 0 WHEN 'Historical' THEN 1 ELSE 2 END,
                content_hash,
                current_filename COLLATE NOCASE
            """,
            hashes,
        ).fetchall()
        if len(members) < 2:
            return None

        decision = conn.execute(
            "SELECT * FROM variant_decisions WHERE group_id = ?", (row["group_id"],)
        ).fetchone()
        role_by_id: dict[str, str] = {}
        if decision and decision["canonical_asset_id"]:
            role_by_id[decision["canonical_asset_id"]] = ROLE_CANONICAL
            for mrow in conn.execute(
                "SELECT asset_id, role FROM variant_member_roles WHERE group_id = ?",
                (row["group_id"],),
            ).fetchall():
                role_by_id[mrow["asset_id"]] = mrow["role"]

        member_payloads = [
            _member_payload(conn, m, decision_role=role_by_id.get(m["asset_id"]))
            for m in members
        ]
        # Annotate similarity relative to first hash cluster peer when available.
        for payload in member_payloads:
            payload["variant_of_hashes"] = [
                h for h in hashes if h != payload["content_hash"]
            ]

        protected = [m for m in member_payloads if m["protected"]]
        return {
            "group_id": row["group_id"],
            "member_hashes": hashes,
            "member_hash_count": int(row["member_hash_count"]),
            "member_count": len(member_payloads),
            "protected_count": len(protected),
            "max_similarity": row["max_similarity"],
            "members": member_payloads,
            "canonical_asset_id": decision["canonical_asset_id"] if decision else None,
            "reviewed": bool(decision and decision["canonical_asset_id"]),
            "reviewed_at": decision["reviewed_at"] if decision else None,
            "note": decision["note"] if decision else None,
            "mark_others": decision["mark_others"] if decision else None,
            "has_protected_extras": any(
                m["protected"]
                and (not decision or m["asset_id"] != decision["canonical_asset_id"])
                for m in member_payloads
            ),
            "kind": "visual_variant",
            "kind_label": "Visual variant (near-duplicate)",
            "writes_disk": False,
            "auto_deletes": False,
            "safety": {
                "files_deleted": 0,
                "message": (
                    "Choosing a canonical records metadata only. "
                    "Active/Historical members stay protected; nothing is deleted."
                ),
            },
            "built_at": row["built_at"],
        }
    finally:
        conn.close()


def set_variant_canonical(
    group_id: str,
    *,
    canonical_asset_id: str,
    mark_others: str = MARK_DUPLICATE,
    note: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    mark = (mark_others or MARK_DUPLICATE).strip().lower()
    if mark not in MARK_OPTIONS:
        raise DuplicateError("mark_others must be duplicate, excluded, or none.")

    group = get_variant_group(group_id, db_path=db_path)
    if not group:
        raise DuplicateError("Variant group not found (need ≥2 visually similar assets).")

    member_ids = {m["asset_id"] for m in group["members"]}
    if canonical_asset_id not in member_ids:
        raise DuplicateError("Canonical asset must be a member of this variant group.")

    gid = group["group_id"]
    now = _now()
    protected_extras: list[str] = []
    status_updates = 0
    roles_written = 0

    conn = db.connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO variant_decisions(
                group_id, canonical_asset_id, mark_others, note, reviewed_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(group_id) DO UPDATE SET
                canonical_asset_id = excluded.canonical_asset_id,
                mark_others = excluded.mark_others,
                note = excluded.note,
                reviewed_at = excluded.reviewed_at,
                updated_at = excluded.updated_at
            """,
            (gid, canonical_asset_id, mark, note, now, now),
        )
        conn.execute("DELETE FROM variant_member_roles WHERE group_id = ?", (gid,))

        for member in group["members"]:
            aid = member["asset_id"]
            if aid == canonical_asset_id:
                conn.execute(
                    """
                    INSERT INTO variant_member_roles(
                        asset_id, group_id, role, duplicate_of, decided_at, note
                    ) VALUES (?, ?, ?, NULL, ?, ?)
                    """,
                    (aid, gid, ROLE_CANONICAL, now, note),
                )
                roles_written += 1
                continue

            if member["protected"]:
                protected_extras.append(aid)

            if mark == MARK_NONE:
                continue

            role = ROLE_EXCLUDED if mark == MARK_EXCLUDED else ROLE_DUPLICATE
            conn.execute(
                """
                INSERT INTO variant_member_roles(
                    asset_id, group_id, role, duplicate_of, decided_at, note
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (aid, gid, role, canonical_asset_id, now, note),
            )
            roles_written += 1

            if mark == MARK_EXCLUDED and not member["protected"]:
                conn.execute(
                    "UPDATE assets SET status = ?, updated_at = ? WHERE asset_id = ?",
                    (config.STATUS_EXCLUDED, now, aid),
                )
                status_updates += 1

        conn.commit()
    finally:
        conn.close()

    refreshed = get_variant_group(gid, db_path=db_path)
    assert refreshed is not None
    return {
        "ok": True,
        "writes_disk": False,
        "files_deleted": 0,
        "roles_written": roles_written,
        "status_updates": status_updates,
        "protected_extras": protected_extras,
        "protected_warning": bool(protected_extras),
        "message": (
            "Canonical recorded in metadata. No files were deleted."
            + (
                f" {len(protected_extras)} Active/Historical extra(s) stay protected "
                "(not status-changed)."
                if protected_extras
                else ""
            )
        ),
        "group": refreshed,
    }


def clear_variant_decision(group_id: str, db_path: Path | None = None) -> dict[str, Any]:
    group = get_variant_group(group_id, db_path=db_path)
    if not group:
        raise DuplicateError("Variant group not found.")
    gid = group["group_id"]
    conn = db.connect(db_path)
    try:
        conn.execute("DELETE FROM variant_member_roles WHERE group_id = ?", (gid,))
        conn.execute("DELETE FROM variant_decisions WHERE group_id = ?", (gid,))
        conn.commit()
    finally:
        conn.close()
    refreshed = get_variant_group(gid, db_path=db_path)
    return {
        "ok": True,
        "cleared": True,
        "files_deleted": 0,
        "writes_disk": False,
        "group": refreshed,
    }


def delete_variant_assets(
    group_id: str,
    *,
    asset_ids: list[str],
    confirm: bool = False,
    keep_canonical: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Delete selected variant copies (non-protected only) → trash + Operations."""
    if not confirm:
        raise DuplicateError("confirm=true is required to delete variant files.")
    ids = [str(a).strip() for a in (asset_ids or []) if str(a).strip()]
    if not ids:
        raise DuplicateError("Select at least one variant asset to delete.")

    group = get_variant_group(group_id, db_path=db_path)
    if not group:
        raise DuplicateError("Variant group not found.")

    members = {m["asset_id"]: m for m in group["members"]}
    canonical_id = group.get("canonical_asset_id")
    deleted: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for aid in ids:
        member = members.get(aid)
        if not member:
            blocked.append({"asset_id": aid, "reason": "Not a member of this variant group."})
            continue
        if member.get("protected") or member.get("status") in config.PROTECTED_STATUSES:
            blocked.append(
                {
                    "asset_id": aid,
                    "filename": member.get("filename"),
                    "reason": "Active/Historical logos are protected and cannot be deleted here.",
                }
            )
            continue
        if keep_canonical and canonical_id and aid == canonical_id:
            blocked.append(
                {
                    "asset_id": aid,
                    "filename": member.get("filename"),
                    "reason": "Canonical member is kept by default — clear canonical or uncheck it.",
                }
            )
            continue

        src = Path(member["path"])
        trash_name = f"{aid[:8]}_{member.get('filename') or src.name}"
        dest = _trash_root() / trash_name
        if dest.exists():
            dest = _trash_root() / f"{aid}_{src.name}"
        try:
            if src.is_file():
                shutil.move(str(src), str(dest))
            elif not src.exists():
                dest = None
            else:
                failed.append(
                    {
                        "asset_id": aid,
                        "filename": member.get("filename"),
                        "reason": "Path is not a file.",
                    }
                )
                continue
            deleted.append(
                {
                    "asset_id": aid,
                    "filename": member.get("filename"),
                    "before_path": str(src),
                    "trash_path": str(dest) if dest else None,
                }
            )
        except OSError as exc:
            failed.append(
                {
                    "asset_id": aid,
                    "filename": member.get("filename"),
                    "reason": str(exc),
                }
            )

    if not deleted and (blocked or failed):
        raise DuplicateError(
            "No files deleted. "
            + "; ".join((b.get("reason") or "blocked") for b in (blocked + failed)[:3])
        )

    from backend.logo_management import operations as operations_mod

    conn = db.connect(db_path)
    try:
        op = operations_mod.create_operation(
            conn,
            action_type=operations_mod.ACTION_DUPLICATE_DELETE,
            total_items=len(ids),
            message=f"Delete {len(deleted)} variant file(s) → trash.",
            status=operations_mod.OP_RUNNING,
            meta={
                "reversible": False,
                "writes_disk": True,
                "kind": "visual_variant",
                "group_id": group["group_id"],
                "trash_root": str(_trash_root()),
            },
        )
        operation_id = op["operation_id"]
        operations_mod.update_operation(
            conn, operation_id, started_at=_now(), status=operations_mod.OP_RUNNING
        )

        seq = 0
        for item in deleted:
            seq += 1
            operations_mod.add_operation_item(
                conn,
                operation_id=operation_id,
                sequence=seq,
                asset_id=item["asset_id"],
                status=operations_mod.ITEM_APPLIED,
                before_path=item["before_path"],
                after_path=item.get("trash_path"),
                before_filename=item.get("filename"),
                after_filename=item.get("filename"),
                reversible=False,
            )
            conn.execute("DELETE FROM asset_categories WHERE asset_id = ?", (item["asset_id"],))
            conn.execute("DELETE FROM proposals WHERE asset_id = ?", (item["asset_id"],))
            conn.execute(
                "DELETE FROM variant_member_roles WHERE asset_id = ?", (item["asset_id"],)
            )
            conn.execute(
                "DELETE FROM duplicate_member_roles WHERE asset_id = ?", (item["asset_id"],)
            )
            conn.execute("DELETE FROM assets WHERE asset_id = ?", (item["asset_id"],))

        for item in blocked:
            seq += 1
            operations_mod.add_operation_item(
                conn,
                operation_id=operation_id,
                sequence=seq,
                asset_id=item["asset_id"],
                status=operations_mod.ITEM_SKIPPED,
                before_filename=item.get("filename"),
                error=item.get("reason"),
                reversible=False,
            )
        for item in failed:
            seq += 1
            operations_mod.add_operation_item(
                conn,
                operation_id=operation_id,
                sequence=seq,
                asset_id=item["asset_id"],
                status=operations_mod.ITEM_FAILED,
                before_filename=item.get("filename"),
                error=item.get("reason"),
                reversible=False,
            )

        # Refresh membership for this group; drop decision if under-populated.
        remaining_hashes = json.loads(
            conn.execute(
                "SELECT member_hashes FROM variant_groups WHERE group_id = ?",
                (group["group_id"],),
            ).fetchone()["member_hashes"]
        )
        remaining = conn.execute(
            f"""
            SELECT COUNT(*) AS c FROM assets
            WHERE error IS NULL AND content_hash IN ({",".join("?" * len(remaining_hashes))})
            """,
            remaining_hashes,
        ).fetchone()["c"]
        if remaining < 2:
            conn.execute(
                "DELETE FROM variant_decisions WHERE group_id = ?", (group["group_id"],)
            )
            conn.execute(
                "DELETE FROM variant_member_roles WHERE group_id = ?", (group["group_id"],)
            )
            conn.execute(
                "DELETE FROM variant_groups WHERE group_id = ?", (group["group_id"],)
            )
        elif canonical_id and any(d["asset_id"] == canonical_id for d in deleted):
            conn.execute(
                "DELETE FROM variant_decisions WHERE group_id = ?", (group["group_id"],)
            )

        operations_mod.recount_operation(conn, operation_id)
        final_status = (
            operations_mod.OP_FAILED
            if failed and not deleted
            else operations_mod.OP_COMPLETED
        )
        operations_mod.finalize_summary_operation(
            conn,
            operation_id,
            status=final_status,
            message=(
                f"Moved {len(deleted)} variant(s) to trash"
                + (f"; blocked {len(blocked)}" if blocked else "")
                + (f"; failed {len(failed)}" if failed else "")
                + "."
            ),
            total_items=len(ids),
            applied_count=len(deleted),
            failed_count=len(failed),
            skipped_count=len(blocked),
            finished_at=_now(),
        )
        conn.commit()
    finally:
        conn.close()

    refreshed = get_variant_group(group["group_id"], db_path=db_path)
    return {
        "ok": True,
        "writes_disk": True,
        "files_deleted": len(deleted),
        "deleted": deleted,
        "blocked": blocked,
        "failed": failed,
        "trash_root": str(_trash_root()),
        "operation_id": operation_id,
        "message": (
            f"Deleted {len(deleted)} variant file(s) (moved to trash). "
            "Active/Historical were never touched."
        ),
        "group": refreshed,
    }
