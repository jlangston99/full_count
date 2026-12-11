"""
FILE GUIDE — logo_management/duplicates.py
==========================================
Exact duplicate detection + review decisions (SIM-405 / SIM-354 §11).
Soft-match duplicate queue (SIM-539 / SIM-535d): exact_name / same_size /
size_stem for New assets vs Active/Historical library (standalone logo-tools
parity). Same protect / confirm-delete → trash + Operations gates as SHA-256.

Exact groups share a SHA-256 content_hash (≥2 members). Soft groups share a
name/size/stem key with *different* hashes. Reviewers pick a canonical and
optionally mark extras; auto-delete never runs.
"""

from __future__ import annotations

import hashlib
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from backend.logo_management import config, db

ROLE_CANONICAL = "canonical"
ROLE_DUPLICATE = "duplicate"
ROLE_EXCLUDED = "excluded"
MEMBER_ROLES = frozenset({ROLE_CANONICAL, ROLE_DUPLICATE, ROLE_EXCLUDED})

MARK_DUPLICATE = "duplicate"
MARK_EXCLUDED = "excluded"
MARK_NONE = "none"
MARK_OPTIONS = frozenset({MARK_DUPLICATE, MARK_EXCLUDED, MARK_NONE})

# Soft-match noise cap (standalone duplicates.py same_size filter).
SAME_SIZE_LIBRARY_CAP = 10

# Stem strip tokens — sorter.PREFIXES/SUFFIXES + Full Count naming variants.
STEM_PREFIXES: tuple[str, ...] = (
    "jerseys",
    "jersey",
    "caps",
    "cap",
    "pants",
    "socks",
    "ballcap",
)
STEM_SUFFIXES: tuple[str, ...] = (
    "wordmark_away",
    "wordmark_home",
    "wm_away",
    "wm_home",
    "throwback_away",
    "throwback_home",
    "tb_away",
    "tb_home",
    "alt_away",
    "alt_home",
    "small_away",
    "small_home",
    "insig_away",
    "insig_home",
    "wordmark",
    "wm",
    "throwback",
    "tb",
    "secondary",
    "alt",
    "small",
    "insig",
    "circle",
    "square",
    "shield",
    "home",
    "away",
)


class SoftMatchType(str, Enum):
    EXACT_NAME = "exact_name"
    SAME_SIZE = "same_size"
    SIZE_STEM = "size_stem"

    @property
    def label(self) -> str:
        return {
            SoftMatchType.EXACT_NAME: "Exact name",
            SoftMatchType.SAME_SIZE: "Same size",
            SoftMatchType.SIZE_STEM: "Size + stem",
        }[self]

    @property
    def priority(self) -> int:
        # Higher = more specific; one pair keeps the strongest type only.
        return {
            SoftMatchType.EXACT_NAME: 3,
            SoftMatchType.SIZE_STEM: 2,
            SoftMatchType.SAME_SIZE: 1,
        }[self]


SOFT_MATCH_TYPES = frozenset(m.value for m in SoftMatchType)


class DuplicateError(ValueError):
    """User-facing duplicate review validation error."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _memberships_for_asset(conn, asset_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT c.category_id, c.name, c.family, c.parent_id
        FROM asset_categories ac
        JOIN categories c ON c.category_id = ac.category_id
        WHERE ac.asset_id = ?
        ORDER BY c.family, c.name COLLATE NOCASE
        """,
        (asset_id,),
    ).fetchall()
    return [
        {
            "category_id": row["category_id"],
            "name": row["name"],
            "family": row["family"],
            "parent_id": row["parent_id"],
        }
        for row in rows
    ]


def _member_payload(conn, row, *, decision_role: str | None = None) -> dict[str, Any]:
    status = row["status"]
    protected = status in config.PROTECTED_STATUSES
    return {
        "asset_id": row["asset_id"],
        "repository": row["repository"],
        "path": row["current_path"],
        "filename": row["current_filename"],
        "status": status,
        "folder_tag": row["folder_tag"],
        "size_bytes": row["size_bytes"],
        "width": row["width"],
        "height": row["height"],
        "content_hash": row["content_hash"],
        "has_thumbnail": bool(
            row["content_hash"] and (config.THUMB_DIR / f"{row['content_hash']}.png").is_file()
        ),
        "protected": protected,
        "categories": _memberships_for_asset(conn, row["asset_id"]),
        "role": decision_role,
        "is_canonical": decision_role == ROLE_CANONICAL,
    }


def duplicate_counts(db_path: Path | None = None) -> dict[str, int]:
    """Overview stats for exact-hash groups (not filename collisions)."""
    conn = db.connect(db_path)
    try:
        group_row = conn.execute(
            """
            SELECT COUNT(*) AS groups, COALESCE(SUM(member_count), 0) AS members
            FROM (
                SELECT content_hash, COUNT(*) AS member_count
                FROM assets
                WHERE content_hash IS NOT NULL AND content_hash != '' AND error IS NULL
                GROUP BY content_hash
                HAVING COUNT(*) >= 2
            )
            """
        ).fetchone()
        groups = int(group_row["groups"] or 0)
        members = int(group_row["members"] or 0)
        extras = max(0, members - groups)

        reviewed = conn.execute(
            """
            SELECT COUNT(*) AS c
            FROM duplicate_decisions d
            WHERE d.canonical_asset_id IS NOT NULL
              AND (
                SELECT COUNT(*) FROM assets a
                WHERE a.content_hash = d.content_hash
                  AND a.error IS NULL
              ) >= 2
            """
        ).fetchone()["c"]

        # Filename collisions: same filename, different content hash (distinct from exact dupes).
        filename_collisions = conn.execute(
            """
            SELECT COUNT(*) AS c FROM (
                SELECT LOWER(current_filename) AS name
                FROM assets
                WHERE error IS NULL
                GROUP BY LOWER(current_filename)
                HAVING COUNT(*) >= 2
                   AND COUNT(DISTINCT content_hash) >= 2
            )
            """
        ).fetchone()["c"]

        soft = soft_match_counts(db_path=db_path, conn=conn)
        variant_groups = conn.execute(
            "SELECT COUNT(*) AS c FROM variant_groups"
        ).fetchone()["c"]
        variant_reviewed = conn.execute(
            """
            SELECT COUNT(*) AS c FROM variant_decisions d
            WHERE d.canonical_asset_id IS NOT NULL
              AND EXISTS (SELECT 1 FROM variant_groups g WHERE g.group_id = d.group_id)
            """
        ).fetchone()["c"]
        return {
            "duplicate_groups": groups,
            "duplicate_members": members,
            "duplicate_extras": extras,
            "duplicate_groups_reviewed": int(reviewed or 0),
            "duplicate_groups_unreviewed": max(0, groups - int(reviewed or 0)),
            "filename_collision_groups": int(filename_collisions or 0),
            "variant_groups": int(variant_groups or 0),
            "variant_groups_reviewed": int(variant_reviewed or 0),
            "variant_groups_unreviewed": max(
                0, int(variant_groups or 0) - int(variant_reviewed or 0)
            ),
            **soft,
        }
    finally:
        conn.close()


def list_duplicate_groups(
    *,
    reviewed: str | None = None,
    q: str | None = None,
    limit: int = 48,
    offset: int = 0,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Paged exact-hash duplicate groups.

    reviewed: all | reviewed | unreviewed (default all)
    """
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    filter_key = (reviewed or "all").strip().lower()
    if filter_key not in {"all", "reviewed", "unreviewed"}:
        raise DuplicateError("reviewed must be all, reviewed, or unreviewed.")

    conn = db.connect(db_path)
    try:
        having_extra = ""
        params: list[Any] = []
        if q:
            having_extra = (
                " AND EXISTS ("
                " SELECT 1 FROM assets aq "
                " WHERE aq.content_hash = a.content_hash "
                "   AND (aq.current_filename LIKE ? OR aq.current_path LIKE ? "
                "        OR aq.folder_tag LIKE ? OR aq.asset_id LIKE ?)"
                ")"
            )
            like = f"%{q}%"
            params.extend([like, like, like, like])

        reviewed_join = """
            LEFT JOIN duplicate_decisions d ON d.content_hash = a.content_hash
        """
        reviewed_clause = ""
        if filter_key == "reviewed":
            reviewed_clause = " AND d.canonical_asset_id IS NOT NULL"
        elif filter_key == "unreviewed":
            reviewed_clause = " AND (d.canonical_asset_id IS NULL OR d.content_hash IS NULL)"

        base_from = f"""
            FROM assets a
            {reviewed_join}
            WHERE a.content_hash IS NOT NULL AND a.content_hash != '' AND a.error IS NULL
            GROUP BY a.content_hash
            HAVING COUNT(*) >= 2{having_extra}{reviewed_clause}
        """

        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM (SELECT a.content_hash {base_from})",
            params,
        ).fetchone()["c"]

        rows = conn.execute(
            f"""
            SELECT a.content_hash AS content_hash,
                   COUNT(*) AS member_count,
                   SUM(CASE WHEN a.status IN ('Active', 'Historical') THEN 1 ELSE 0 END)
                     AS protected_count,
                   MIN(a.current_filename) AS sample_filename,
                   d.canonical_asset_id AS canonical_asset_id,
                   d.reviewed_at AS reviewed_at,
                   d.note AS note,
                   d.mark_others AS mark_others
            {base_from}
            ORDER BY
                CASE WHEN d.canonical_asset_id IS NULL THEN 0 ELSE 1 END,
                member_count DESC,
                a.content_hash
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

        items: list[dict[str, Any]] = []
        for row in rows:
            preview = conn.execute(
                """
                SELECT asset_id, content_hash FROM assets
                WHERE content_hash = ? AND error IS NULL
                ORDER BY
                    CASE status WHEN 'Active' THEN 0 WHEN 'Historical' THEN 1 ELSE 2 END,
                    current_filename COLLATE NOCASE
                LIMIT 1
                """,
                (row["content_hash"],),
            ).fetchone()
            items.append(
                {
                    "content_hash": row["content_hash"],
                    "member_count": int(row["member_count"]),
                    "protected_count": int(row["protected_count"] or 0),
                    "sample_filename": row["sample_filename"],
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
                    "kind": "exact_hash",
                    "kind_label": "Exact duplicate (identical SHA-256)",
                }
            )

        counts = duplicate_counts(db_path)
        return {
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "reviewed_filter": filter_key,
            "items": items,
            "counts": counts,
            "writes_disk": False,
            "auto_deletes": False,
            "distinctions": {
                "exact_duplicate": "Same SHA-256 content in two or more paths/names.",
                "filename_collision": "Same filename, different content hash — handled in Organize/apply, not here.",
                "variant": "Different hash but visually similar (CLIP / handcrafted embed) — see Visual variants.",
            },
        }
    finally:
        conn.close()


def get_duplicate_group(content_hash: str, db_path: Path | None = None) -> dict[str, Any] | None:
    if not content_hash or not content_hash.strip():
        return None
    digest = content_hash.strip().lower()
    conn = db.connect(db_path)
    try:
        members = conn.execute(
            """
            SELECT * FROM assets
            WHERE content_hash = ? AND error IS NULL
            ORDER BY
                CASE status WHEN 'Active' THEN 0 WHEN 'Historical' THEN 1 ELSE 2 END,
                current_filename COLLATE NOCASE
            """,
            (digest,),
        ).fetchall()
        if len(members) < 2:
            # Also try case-sensitive exact match if hashes were stored mixed.
            members = conn.execute(
                """
                SELECT * FROM assets
                WHERE content_hash = ? AND error IS NULL
                ORDER BY
                    CASE status WHEN 'Active' THEN 0 WHEN 'Historical' THEN 1 ELSE 2 END,
                    current_filename COLLATE NOCASE
                """,
                (content_hash.strip(),),
            ).fetchall()
        if len(members) < 2:
            return None

        decision = conn.execute(
            "SELECT * FROM duplicate_decisions WHERE content_hash = ?",
            (members[0]["content_hash"],),
        ).fetchone()
        role_by_id: dict[str, str] = {}
        if decision and decision["canonical_asset_id"]:
            role_by_id[decision["canonical_asset_id"]] = ROLE_CANONICAL
            for mrow in conn.execute(
                "SELECT asset_id, role FROM duplicate_member_roles WHERE content_hash = ?",
                (members[0]["content_hash"],),
            ).fetchall():
                role_by_id[mrow["asset_id"]] = mrow["role"]

        member_payloads = [
            _member_payload(conn, row, decision_role=role_by_id.get(row["asset_id"]))
            for row in members
        ]
        protected = [m for m in member_payloads if m["protected"]]
        return {
            "content_hash": members[0]["content_hash"],
            "member_count": len(member_payloads),
            "protected_count": len(protected),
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
            "kind": "exact_hash",
            "kind_label": "Exact duplicate (identical SHA-256)",
            "writes_disk": False,
            "auto_deletes": False,
            "safety": {
                "files_deleted": 0,
                "message": (
                    "Choosing a canonical records metadata only. "
                    "Active/Historical members stay protected; nothing is deleted."
                ),
            },
            "distinctions": {
                "exact_duplicate": "Same bytes (SHA-256) under different paths/names.",
                "filename_collision": "Same filename with different hashes — not listed here.",
                "variant": "Different hash but visually similar — use Visual variants.",
            },
        }
    finally:
        conn.close()


def set_canonical(
    content_hash: str,
    *,
    canonical_asset_id: str,
    mark_others: str = MARK_DUPLICATE,
    note: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Persist canonical pick + optional metadata roles for extras.

    mark_others:
      - duplicate: record duplicate-of link; leave status unless already Excluded
      - excluded: also set non-protected extras to Excluded status (metadata only)
      - none: clear extra roles; keep only canonical marker
    Never deletes files. Never changes Active/Historical status.
    """
    mark = (mark_others or MARK_DUPLICATE).strip().lower()
    if mark not in MARK_OPTIONS:
        raise DuplicateError("mark_others must be duplicate, excluded, or none.")

    group = get_duplicate_group(content_hash, db_path=db_path)
    if not group:
        raise DuplicateError("Duplicate group not found (need ≥2 assets with this hash).")

    member_ids = {m["asset_id"] for m in group["members"]}
    if canonical_asset_id not in member_ids:
        raise DuplicateError("Canonical asset must be a member of this exact-hash group.")

    digest = group["content_hash"]
    now = _now()
    protected_extras: list[str] = []
    status_updates = 0
    roles_written = 0

    conn = db.connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO duplicate_decisions(
                content_hash, canonical_asset_id, mark_others, note, reviewed_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(content_hash) DO UPDATE SET
                canonical_asset_id = excluded.canonical_asset_id,
                mark_others = excluded.mark_others,
                note = excluded.note,
                reviewed_at = excluded.reviewed_at,
                updated_at = excluded.updated_at
            """,
            (digest, canonical_asset_id, mark, note, now, now),
        )
        conn.execute(
            "DELETE FROM duplicate_member_roles WHERE content_hash = ?",
            (digest,),
        )

        for member in group["members"]:
            aid = member["asset_id"]
            if aid == canonical_asset_id:
                conn.execute(
                    """
                    INSERT INTO duplicate_member_roles(
                        asset_id, content_hash, role, duplicate_of, decided_at, note
                    ) VALUES (?, ?, ?, NULL, ?, ?)
                    """,
                    (aid, digest, ROLE_CANONICAL, now, note),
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
                INSERT INTO duplicate_member_roles(
                    asset_id, content_hash, role, duplicate_of, decided_at, note
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (aid, digest, role, canonical_asset_id, now, note),
            )
            roles_written += 1

            # Metadata-only Excluded: never touch Active/Historical.
            if mark == MARK_EXCLUDED and not member["protected"]:
                conn.execute(
                    "UPDATE assets SET status = ?, updated_at = ? WHERE asset_id = ?",
                    (config.STATUS_EXCLUDED, now, aid),
                )
                status_updates += 1

        conn.commit()
    finally:
        conn.close()

    refreshed = get_duplicate_group(digest, db_path=db_path)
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


def clear_decision(content_hash: str, db_path: Path | None = None) -> dict[str, Any]:
    """Remove canonical/member decisions for a hash. Does not restore Excluded statuses."""
    group = get_duplicate_group(content_hash, db_path=db_path)
    if not group:
        raise DuplicateError("Duplicate group not found.")
    digest = group["content_hash"]
    conn = db.connect(db_path)
    try:
        conn.execute("DELETE FROM duplicate_member_roles WHERE content_hash = ?", (digest,))
        conn.execute("DELETE FROM duplicate_decisions WHERE content_hash = ?", (digest,))
        conn.commit()
    finally:
        conn.close()
    refreshed = get_duplicate_group(digest, db_path=db_path)
    return {
        "ok": True,
        "cleared": True,
        "files_deleted": 0,
        "writes_disk": False,
        "group": refreshed,
    }


def _trash_root() -> Path:
    path = config.DATA_DIR / "_trash" / "duplicates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def delete_duplicate_assets(
    content_hash: str,
    *,
    asset_ids: list[str],
    confirm: bool = False,
    keep_canonical: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Delete selected duplicate copies (non-protected only).

    Moves files into `.logo_management/_trash/duplicates/` (recoverable),
    removes asset rows from the index, and writes an Operations history entry.
    Active/Historical assets are never deleted.
    """
    if not confirm:
        raise DuplicateError("confirm=true is required to delete duplicate files.")
    ids = [str(a).strip() for a in (asset_ids or []) if str(a).strip()]
    if not ids:
        raise DuplicateError("Select at least one duplicate asset to delete.")

    group = get_duplicate_group(content_hash, db_path=db_path)
    if not group:
        raise DuplicateError("Duplicate group not found (need ≥2 assets with this hash).")

    members = {m["asset_id"]: m for m in group["members"]}
    canonical_id = group.get("canonical_asset_id")
    deleted: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for aid in ids:
        member = members.get(aid)
        if not member:
            blocked.append({"asset_id": aid, "reason": "Not a member of this duplicate group."})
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
                dest = None  # already gone — still drop index row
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
            + "; ".join(
                (b.get("reason") or "blocked") for b in (blocked + failed)[:3]
            )
        )

    from backend.logo_management import operations as operations_mod

    conn = db.connect(db_path)
    try:
        op = operations_mod.create_operation(
            conn,
            action_type=operations_mod.ACTION_DUPLICATE_DELETE,
            total_items=len(ids),
            message=f"Delete {len(deleted)} duplicate file(s) → trash.",
            status=operations_mod.OP_RUNNING,
            meta={
                "reversible": False,
                "writes_disk": True,
                "content_hash": group["content_hash"],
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
            # Drop index + memberships/proposals for removed asset.
            conn.execute("DELETE FROM asset_categories WHERE asset_id = ?", (item["asset_id"],))
            conn.execute("DELETE FROM proposals WHERE asset_id = ?", (item["asset_id"],))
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

        # If canonical was deleted somehow, clear decision.
        remaining = conn.execute(
            "SELECT COUNT(*) AS c FROM assets WHERE content_hash = ?",
            (group["content_hash"],),
        ).fetchone()["c"]
        if remaining < 2:
            conn.execute(
                "DELETE FROM duplicate_decisions WHERE content_hash = ?",
                (group["content_hash"],),
            )
            conn.execute(
                "DELETE FROM duplicate_member_roles WHERE content_hash = ?",
                (group["content_hash"],),
            )
        elif canonical_id and any(d["asset_id"] == canonical_id for d in deleted):
            conn.execute(
                "DELETE FROM duplicate_decisions WHERE content_hash = ?",
                (group["content_hash"],),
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
                f"Moved {len(deleted)} duplicate(s) to trash"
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

    refreshed = get_duplicate_group(group["content_hash"], db_path=db_path)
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
            f"Deleted {len(deleted)} duplicate file(s) (moved to trash). "
            "Active/Historical were never touched."
        ),
        "group": refreshed,
    }


# ---------------------------------------------------------------------------
# SIM-536 visual variants (Phase 4) — re-export review helpers from variants.py
# ---------------------------------------------------------------------------
from backend.logo_management.variants import (  # noqa: E402
    clear_variant_decision,
    delete_variant_assets,
    get_variant_group,
    list_variant_groups,
    set_variant_canonical,
    variant_counts,
)


# ---------------------------------------------------------------------------
# Soft-match queue (SIM-539) — New vs library, name / size / stem
# ---------------------------------------------------------------------------


def normalize_stem(stem: str) -> str:
    """Strip common prefix/suffix tokens for size_stem matching (logo-tools parity)."""
    value = (stem or "").lower().replace(" ", "_").strip("_")
    changed = True
    while changed and value:
        changed = False
        for prefix in STEM_PREFIXES:
            if value.startswith(f"{prefix}_") or value == prefix:
                value = value[len(prefix) + 1 :] if value.startswith(f"{prefix}_") else ""
                value = value.strip("_")
                changed = True
                break
        for suffix in STEM_SUFFIXES:
            if value.endswith(f"_{suffix}") or value == suffix:
                value = value[: -(len(suffix) + 1)] if value.endswith(f"_{suffix}") else ""
                value = value.strip("_")
                changed = True
                break
    return value.strip("_")


def soft_group_id(match_type: str, group_key: str) -> str:
    """Stable SHA-256 id for a soft-match group (API path param, like content_hash)."""
    digest = hashlib.sha256(f"{match_type}\0{group_key}".encode("utf-8")).hexdigest()
    return digest


def _asset_row_brief(row) -> dict[str, Any]:
    status = row["status"]
    filename = row["current_filename"] or ""
    stem = Path(filename).stem
    return {
        "asset_id": row["asset_id"],
        "repository": row["repository"],
        "path": row["current_path"],
        "filename": filename,
        "status": status,
        "folder_tag": row["folder_tag"],
        "size_bytes": int(row["size_bytes"] or 0),
        "width": row["width"],
        "height": row["height"],
        "content_hash": row["content_hash"],
        "stem": stem,
        "stem_norm": normalize_stem(stem),
        "name_key": filename.lower(),
        "protected": status in config.PROTECTED_STATUSES,
        "is_new": status == config.STATUS_NEW,
        "is_library": status in config.PROTECTED_STATUSES,
    }


def _load_soft_sides(conn) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = conn.execute(
        """
        SELECT * FROM assets
        WHERE error IS NULL
          AND status IN (?, ?, ?)
        ORDER BY current_filename COLLATE NOCASE
        """,
        (config.STATUS_NEW, config.STATUS_ACTIVE, config.STATUS_HISTORICAL),
    ).fetchall()
    new_assets: list[dict[str, Any]] = []
    library: list[dict[str, Any]] = []
    for row in rows:
        brief = _asset_row_brief(row)
        if brief["is_new"]:
            new_assets.append(brief)
        elif brief["is_library"]:
            library.append(brief)
    return new_assets, library


def _pair_strongest_type(
    new_a: dict[str, Any],
    lib_a: dict[str, Any],
    *,
    library_by_size_count: dict[int, int],
) -> SoftMatchType | None:
    """Strongest soft match between one New asset and one library asset (hash must differ)."""
    nh = (new_a.get("content_hash") or "").strip().lower()
    lh = (lib_a.get("content_hash") or "").strip().lower()
    if nh and lh and nh == lh:
        return None  # exact-hash path owns identical bytes

    best: SoftMatchType | None = None

    if new_a["name_key"] and new_a["name_key"] == lib_a["name_key"]:
        best = SoftMatchType.EXACT_NAME

    if (
        new_a["size_bytes"]
        and new_a["size_bytes"] == lib_a["size_bytes"]
        and new_a["stem_norm"]
        and new_a["stem_norm"] == lib_a["stem_norm"]
    ):
        cand = SoftMatchType.SIZE_STEM
        if best is None or cand.priority > best.priority:
            best = cand

    size = new_a["size_bytes"]
    if (
        size
        and size == lib_a["size_bytes"]
        and library_by_size_count.get(size, 0) <= SAME_SIZE_LIBRARY_CAP
    ):
        cand = SoftMatchType.SAME_SIZE
        if best is None or cand.priority > best.priority:
            best = cand

    return best


def _group_key_for(match_type: SoftMatchType, new_a: dict[str, Any]) -> str:
    if match_type is SoftMatchType.EXACT_NAME:
        return new_a["name_key"]
    if match_type is SoftMatchType.SIZE_STEM:
        return f"{new_a['size_bytes']}:{new_a['stem_norm']}"
    return str(new_a["size_bytes"])


def compute_soft_match_groups(conn) -> list[dict[str, Any]]:
    """
    Build soft-match groups: New assets vs Active/Historical library.

    Pairwise matches collapse to the strongest type; groups require ≥1 New and
    ≥1 library member with distinct content hashes.
    """
    new_assets, library = _load_soft_sides(conn)
    if not new_assets or not library:
        return []

    library_by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    library_by_size: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for item in library:
        if item["name_key"]:
            library_by_name[item["name_key"]].append(item)
        library_by_size[item["size_bytes"]].append(item)
    library_by_size_count = {size: len(items) for size, items in library_by_size.items()}

    # group_id -> {match_type, group_key, member_ids, pair_notes}
    buckets: dict[str, dict[str, Any]] = {}
    member_index: dict[str, dict[str, Any]] = {
        a["asset_id"]: a for a in (*new_assets, *library)
    }

    for new_a in new_assets:
        candidates: list[dict[str, Any]] = []
        seen_lib: set[str] = set()
        for lib_a in library_by_name.get(new_a["name_key"], []):
            if lib_a["asset_id"] not in seen_lib:
                candidates.append(lib_a)
                seen_lib.add(lib_a["asset_id"])
        for lib_a in library_by_size.get(new_a["size_bytes"], []):
            if lib_a["asset_id"] not in seen_lib:
                candidates.append(lib_a)
                seen_lib.add(lib_a["asset_id"])

        for lib_a in candidates:
            match_type = _pair_strongest_type(
                new_a, lib_a, library_by_size_count=library_by_size_count
            )
            if match_type is None:
                continue
            gkey = _group_key_for(match_type, new_a)
            gid = soft_group_id(match_type.value, gkey)
            bucket = buckets.get(gid)
            if bucket is None:
                bucket = {
                    "group_id": gid,
                    "match_type": match_type.value,
                    "match_type_label": match_type.label,
                    "group_key": gkey,
                    "member_ids": set(),
                }
                buckets[gid] = bucket
            bucket["member_ids"].add(new_a["asset_id"])
            bucket["member_ids"].add(lib_a["asset_id"])

    groups: list[dict[str, Any]] = []
    for bucket in buckets.values():
        members = [member_index[aid] for aid in bucket["member_ids"] if aid in member_index]
        new_members = [m for m in members if m["is_new"]]
        lib_members = [m for m in members if m["is_library"]]
        if not new_members or not lib_members:
            continue
        hashes = {(m.get("content_hash") or "").strip().lower() for m in members}
        hashes.discard("")
        if len(hashes) < 2 and len(members) >= 2:
            # All hashed members share one digest — exact-hash queue owns them.
            continue
        if len(hashes) < 2 and all(m.get("content_hash") for m in members):
            continue

        protected_count = sum(1 for m in members if m["protected"])
        sample = sorted(
            members,
            key=lambda m: (
                0 if m["is_new"] else 1,
                m["filename"].lower(),
            ),
        )[0]
        groups.append(
            {
                "group_id": bucket["group_id"],
                "match_type": bucket["match_type"],
                "match_type_label": bucket["match_type_label"],
                "group_key": bucket["group_key"],
                "member_count": len(members),
                "new_count": len(new_members),
                "library_count": len(lib_members),
                "protected_count": protected_count,
                "sample_filename": sample["filename"],
                "preview_asset_id": sample["asset_id"],
                "has_thumbnail": bool(
                    sample.get("content_hash")
                    and (config.THUMB_DIR / f"{sample['content_hash']}.png").is_file()
                ),
                "kind": "soft_match",
                "kind_label": f"Soft match ({bucket['match_type_label']})",
                "_members": members,
            }
        )

    groups.sort(
        key=lambda g: (
            SoftMatchType(g["match_type"]).priority * -1,
            -g["member_count"],
            (g["sample_filename"] or "").lower(),
            g["group_id"],
        )
    )
    return groups


def soft_match_counts(
    db_path: Path | None = None, conn=None
) -> dict[str, Any]:
    """Overview stats for soft-match groups (New vs library)."""
    owns_conn = conn is None
    if owns_conn:
        conn = db.connect(db_path)
    try:
        groups = compute_soft_match_groups(conn)
        by_type = {t.value: 0 for t in SoftMatchType}
        reviewed = 0
        for g in groups:
            by_type[g["match_type"]] = by_type.get(g["match_type"], 0) + 1
            row = conn.execute(
                "SELECT canonical_asset_id FROM soft_duplicate_decisions WHERE group_id = ?",
                (g["group_id"],),
            ).fetchone()
            if row and row["canonical_asset_id"]:
                reviewed += 1
        total = len(groups)
        return {
            "soft_match_groups": total,
            "soft_match_groups_reviewed": reviewed,
            "soft_match_groups_unreviewed": max(0, total - reviewed),
            "soft_match_by_type": by_type,
        }
    finally:
        if owns_conn:
            conn.close()


def list_soft_match_groups(
    *,
    reviewed: str | None = None,
    match_type: str | None = None,
    q: str | None = None,
    limit: int = 48,
    offset: int = 0,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Paged soft-match groups (New vs library)."""
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    filter_key = (reviewed or "all").strip().lower()
    if filter_key not in {"all", "reviewed", "unreviewed"}:
        raise DuplicateError("reviewed must be all, reviewed, or unreviewed.")
    type_filter = (match_type or "").strip().lower() or None
    if type_filter and type_filter not in SOFT_MATCH_TYPES:
        raise DuplicateError("match_type must be exact_name, same_size, or size_stem.")

    conn = db.connect(db_path)
    try:
        groups = compute_soft_match_groups(conn)
        decisions = {
            row["group_id"]: row
            for row in conn.execute("SELECT * FROM soft_duplicate_decisions").fetchall()
        }

        items: list[dict[str, Any]] = []
        q_lower = (q or "").strip().lower()
        for g in groups:
            if type_filter and g["match_type"] != type_filter:
                continue
            decision = decisions.get(g["group_id"])
            is_reviewed = bool(decision and decision["canonical_asset_id"])
            if filter_key == "reviewed" and not is_reviewed:
                continue
            if filter_key == "unreviewed" and is_reviewed:
                continue
            if q_lower:
                hay = " ".join(
                    [
                        g.get("sample_filename") or "",
                        g.get("group_key") or "",
                        g.get("match_type") or "",
                        *(m.get("filename") or "" for m in g.get("_members") or []),
                        *(m.get("path") or "" for m in g.get("_members") or []),
                        *(m.get("folder_tag") or "" for m in g.get("_members") or []),
                        *(m.get("asset_id") or "" for m in g.get("_members") or []),
                    ]
                ).lower()
                if q_lower not in hay:
                    continue
            items.append(
                {
                    "group_id": g["group_id"],
                    "match_type": g["match_type"],
                    "match_type_label": g["match_type_label"],
                    "group_key": g["group_key"],
                    "member_count": g["member_count"],
                    "new_count": g["new_count"],
                    "library_count": g["library_count"],
                    "protected_count": g["protected_count"],
                    "sample_filename": g["sample_filename"],
                    "preview_asset_id": g["preview_asset_id"],
                    "has_thumbnail": g["has_thumbnail"],
                    "canonical_asset_id": (
                        decision["canonical_asset_id"] if decision else None
                    ),
                    "reviewed": is_reviewed,
                    "reviewed_at": decision["reviewed_at"] if decision else None,
                    "note": decision["note"] if decision else None,
                    "mark_others": decision["mark_others"] if decision else None,
                    "kind": "soft_match",
                    "kind_label": g["kind_label"],
                }
            )

        total = len(items)
        page = items[offset : offset + limit]
        counts = soft_match_counts(conn=conn)
        exact_counts = {
            k: v
            for k, v in duplicate_counts(db_path=db_path).items()
            if not k.startswith("soft_match")
        }
        # Avoid re-entering soft via duplicate_counts nesting: merge carefully.
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "reviewed_filter": filter_key,
            "match_type_filter": type_filter,
            "items": page,
            "counts": {**exact_counts, **counts},
            "writes_disk": False,
            "auto_deletes": False,
            "distinctions": {
                "exact_duplicate": "Same SHA-256 — listed under Exact duplicates.",
                "soft_match": (
                    "New vs Active/Historical with same name, size+stem, or size "
                    "(hash differs). Visual similarity is Phase 4 (SIM-536)."
                ),
                "exact_name": SoftMatchType.EXACT_NAME.label,
                "size_stem": SoftMatchType.SIZE_STEM.label,
                "same_size": SoftMatchType.SAME_SIZE.label,
            },
        }
    finally:
        conn.close()


def get_soft_match_group(group_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    if not group_id or not str(group_id).strip():
        return None
    gid = str(group_id).strip().lower()
    conn = db.connect(db_path)
    try:
        groups = compute_soft_match_groups(conn)
        match = next((g for g in groups if g["group_id"] == gid), None)
        if not match:
            return None

        decision = conn.execute(
            "SELECT * FROM soft_duplicate_decisions WHERE group_id = ?",
            (gid,),
        ).fetchone()
        role_by_id: dict[str, str] = {}
        if decision and decision["canonical_asset_id"]:
            role_by_id[decision["canonical_asset_id"]] = ROLE_CANONICAL
            for mrow in conn.execute(
                "SELECT asset_id, role FROM soft_duplicate_member_roles WHERE group_id = ?",
                (gid,),
            ).fetchall():
                role_by_id[mrow["asset_id"]] = mrow["role"]

        # Reload full asset rows for category payloads.
        member_payloads: list[dict[str, Any]] = []
        for brief in sorted(
            match["_members"],
            key=lambda m: (
                0 if m["status"] == config.STATUS_ACTIVE else 1 if m["status"] == config.STATUS_HISTORICAL else 2,
                m["filename"].lower(),
            ),
        ):
            row = conn.execute(
                "SELECT * FROM assets WHERE asset_id = ?",
                (brief["asset_id"],),
            ).fetchone()
            if not row:
                continue
            payload = _member_payload(
                conn, row, decision_role=role_by_id.get(brief["asset_id"])
            )
            payload["is_new"] = brief["is_new"]
            payload["is_library"] = brief["is_library"]
            payload["stem_norm"] = brief["stem_norm"]
            member_payloads.append(payload)

        protected = [m for m in member_payloads if m["protected"]]
        return {
            "group_id": gid,
            "match_type": match["match_type"],
            "match_type_label": match["match_type_label"],
            "group_key": match["group_key"],
            "member_count": len(member_payloads),
            "new_count": match["new_count"],
            "library_count": match["library_count"],
            "protected_count": len(protected),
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
            "kind": "soft_match",
            "kind_label": match["kind_label"],
            "writes_disk": False,
            "auto_deletes": False,
            "safety": {
                "files_deleted": 0,
                "message": (
                    "Choosing a canonical records metadata only. "
                    "Active/Historical members stay protected; nothing is deleted."
                ),
            },
            "distinctions": {
                "soft_match": "Name/size/stem collision with different SHA-256.",
                "exact_duplicate": "Identical bytes — use Exact duplicates queue.",
                "variant": "Visual similarity — Phase 4 (SIM-536), not listed here.",
            },
        }
    finally:
        conn.close()


def set_soft_canonical(
    group_id: str,
    *,
    canonical_asset_id: str,
    mark_others: str = MARK_DUPLICATE,
    note: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Persist canonical pick for a soft-match group (metadata only)."""
    mark = (mark_others or MARK_DUPLICATE).strip().lower()
    if mark not in MARK_OPTIONS:
        raise DuplicateError("mark_others must be duplicate, excluded, or none.")

    group = get_soft_match_group(group_id, db_path=db_path)
    if not group:
        raise DuplicateError("Soft-match group not found.")

    member_ids = {m["asset_id"] for m in group["members"]}
    if canonical_asset_id not in member_ids:
        raise DuplicateError("Canonical asset must be a member of this soft-match group.")

    gid = group["group_id"]
    now = _now()
    protected_extras: list[str] = []
    status_updates = 0
    roles_written = 0

    conn = db.connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO soft_duplicate_decisions(
                group_id, match_type, group_key, canonical_asset_id,
                mark_others, note, reviewed_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(group_id) DO UPDATE SET
                match_type = excluded.match_type,
                group_key = excluded.group_key,
                canonical_asset_id = excluded.canonical_asset_id,
                mark_others = excluded.mark_others,
                note = excluded.note,
                reviewed_at = excluded.reviewed_at,
                updated_at = excluded.updated_at
            """,
            (
                gid,
                group["match_type"],
                group["group_key"],
                canonical_asset_id,
                mark,
                note,
                now,
                now,
            ),
        )
        conn.execute(
            "DELETE FROM soft_duplicate_member_roles WHERE group_id = ?",
            (gid,),
        )

        for member in group["members"]:
            aid = member["asset_id"]
            if aid == canonical_asset_id:
                conn.execute(
                    """
                    INSERT INTO soft_duplicate_member_roles(
                        group_id, asset_id, role, duplicate_of, decided_at, note
                    ) VALUES (?, ?, ?, NULL, ?, ?)
                    """,
                    (gid, aid, ROLE_CANONICAL, now, note),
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
                INSERT INTO soft_duplicate_member_roles(
                    group_id, asset_id, role, duplicate_of, decided_at, note
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (gid, aid, role, canonical_asset_id, now, note),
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

    refreshed = get_soft_match_group(gid, db_path=db_path)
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


def clear_soft_decision(group_id: str, db_path: Path | None = None) -> dict[str, Any]:
    """Remove soft-match canonical/member decisions. Does not restore Excluded statuses."""
    group = get_soft_match_group(group_id, db_path=db_path)
    if not group:
        raise DuplicateError("Soft-match group not found.")
    gid = group["group_id"]
    conn = db.connect(db_path)
    try:
        conn.execute("DELETE FROM soft_duplicate_member_roles WHERE group_id = ?", (gid,))
        conn.execute("DELETE FROM soft_duplicate_decisions WHERE group_id = ?", (gid,))
        conn.commit()
    finally:
        conn.close()
    refreshed = get_soft_match_group(gid, db_path=db_path)
    return {
        "ok": True,
        "cleared": True,
        "files_deleted": 0,
        "writes_disk": False,
        "group": refreshed,
    }


def delete_soft_duplicate_assets(
    group_id: str,
    *,
    asset_ids: list[str],
    confirm: bool = False,
    keep_canonical: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """
    Delete selected soft-match copies (non-protected only).

    Same gates as exact-hash delete: confirm required, Active/Historical blocked,
    files moved to trash, Operations history recorded.
    """
    if not confirm:
        raise DuplicateError("confirm=true is required to delete soft-match files.")
    ids = [str(a).strip() for a in (asset_ids or []) if str(a).strip()]
    if not ids:
        raise DuplicateError("Select at least one soft-match asset to delete.")

    group = get_soft_match_group(group_id, db_path=db_path)
    if not group:
        raise DuplicateError("Soft-match group not found.")

    members = {m["asset_id"]: m for m in group["members"]}
    canonical_id = group.get("canonical_asset_id")
    deleted: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for aid in ids:
        member = members.get(aid)
        if not member:
            blocked.append({"asset_id": aid, "reason": "Not a member of this soft-match group."})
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
            message=f"Delete {len(deleted)} soft-match file(s) → trash.",
            status=operations_mod.OP_RUNNING,
            meta={
                "reversible": False,
                "writes_disk": True,
                "soft_group_id": group["group_id"],
                "match_type": group["match_type"],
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
                "DELETE FROM soft_duplicate_member_roles WHERE asset_id = ?",
                (item["asset_id"],),
            )
            conn.execute(
                "DELETE FROM duplicate_member_roles WHERE asset_id = ?",
                (item["asset_id"],),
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

        if canonical_id and any(d["asset_id"] == canonical_id for d in deleted):
            conn.execute(
                "DELETE FROM soft_duplicate_decisions WHERE group_id = ?",
                (group["group_id"],),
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
                f"Moved {len(deleted)} soft-match file(s) to trash"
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

    remaining_group = get_soft_match_group(group["group_id"], db_path=db_path)
    if remaining_group is None:
        conn = db.connect(db_path)
        try:
            conn.execute(
                "DELETE FROM soft_duplicate_decisions WHERE group_id = ?",
                (group["group_id"],),
            )
            conn.execute(
                "DELETE FROM soft_duplicate_member_roles WHERE group_id = ?",
                (group["group_id"],),
            )
            conn.commit()
        finally:
            conn.close()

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
            f"Deleted {len(deleted)} soft-match file(s) (moved to trash). "
            "Active/Historical were never touched."
        ),
        "group": remaining_group,
    }
