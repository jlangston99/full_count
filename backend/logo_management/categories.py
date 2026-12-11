"""
FILE GUIDE — logo_management/categories.py
==========================================
Category taxonomy + asset memberships for Logo Management (SIM-354 Phase 2 / SIM-395).

Folder assignments are many-to-many tags on stable asset IDs — never file copies.
Physical folder moves stay Phase 3. Category edits never change asset status or
entity logo_path assignments.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from backend.logo_management import db

# Spec §5 families
FAMILY_LOCATION = "location"
FAMILY_LETTER = "letter"
FAMILY_OBJECT = "object"
FAMILIES = frozenset({FAMILY_LOCATION, FAMILY_LETTER, FAMILY_OBJECT})

FAMILY_LABELS = {
    FAMILY_LOCATION: "Location / nickname",
    FAMILY_LETTER: "Letter / cap",
    FAMILY_OBJECT: "Object / theme",
}

# Seed roots only — no per-asset inventing.
DEFAULT_CATEGORIES: list[tuple[str, str, str | None]] = [
    # (family, name, parent_name) — parent_name None = root
    (FAMILY_LOCATION, "Cities", None),
    (FAMILY_LOCATION, "States / regions", None),
    (FAMILY_LOCATION, "Nicknames", None),
    (FAMILY_LETTER, "Single letter", None),
    (FAMILY_LETTER, "Two letter", None),
    (FAMILY_LETTER, "Wordmarks", None),
    (FAMILY_OBJECT, "Animals", None),
    (FAMILY_OBJECT, "Mammals", "Animals"),
    (FAMILY_OBJECT, "Birds", "Animals"),
    (FAMILY_OBJECT, "Objects", None),
    (FAMILY_OBJECT, "Themes", None),
]


class CategoryError(ValueError):
    """User-facing category/membership validation error."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _row_to_category(row, *, membership_count: int | None = None) -> dict:
    out = {
        "category_id": row["category_id"],
        "name": row["name"],
        "family": row["family"],
        "family_label": FAMILY_LABELS.get(row["family"], row["family"]),
        "parent_id": row["parent_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if membership_count is not None:
        out["membership_count"] = membership_count
    return out


def ensure_default_categories(conn) -> int:
    """Idempotent seed of default family roots. Returns rows inserted."""
    existing = {
        (row["family"], row["name"], row["parent_id"]): row["category_id"]
        for row in conn.execute(
            "SELECT category_id, family, name, parent_id FROM categories"
        ).fetchall()
    }
    if existing:
        # Already seeded (or user-created). Still ensure meta flag.
        if not db.get_meta(conn, "categories_seeded"):
            db.set_meta(conn, "categories_seeded", "1")
        return 0

    inserted = 0
    name_to_id: dict[tuple[str, str], str] = {}
    now = _now()
    for family, name, parent_name in DEFAULT_CATEGORIES:
        parent_id = None
        if parent_name:
            parent_id = name_to_id.get((family, parent_name))
            if not parent_id:
                continue
        category_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO categories (
                category_id, name, family, parent_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (category_id, name, family, parent_id, now, now),
        )
        name_to_id[(family, name)] = category_id
        inserted += 1
    db.set_meta(conn, "categories_seeded", "1")
    return inserted


_PIPELINE_FOLDERS = frozenset(
    {
        "zzz tobereviewed",
        "zzz tobepnged",
        "zzz todo",
    }
)

_LOCATION_FOLDER_HINTS = frozenset(
    {
        "!! location",
        "!! location nickname",
        "!! nickname",
    }
)


def _infer_family_for_folder(name: str) -> str:
    lowered = name.strip().lower()
    if len(name) == 2 and name[0] == "!" and name[1].isalpha():
        return FAMILY_LETTER
    if lowered in _LOCATION_FOLDER_HINTS:
        return FAMILY_LOCATION
    if lowered.startswith("!! location") or lowered.startswith("!! nickname"):
        return FAMILY_LOCATION
    return FAMILY_OBJECT


def _category_display_name(folder_name: str) -> str:
    # Letter folders stay as !A so they match library tags / proposal hints.
    if len(folder_name) == 2 and folder_name[0] == "!" and folder_name[1].isalpha():
        return folder_name.upper()
    return folder_name.strip()


def _top_folder_from_path(path_str: str | None, roots: list[Path]) -> str | None:
    """First path segment under a known library/game root, if any."""
    if not path_str:
        return None
    try:
        path = Path(path_str)
    except (TypeError, ValueError):
        return None
    candidates = [path]
    try:
        candidates.append(path.resolve())
    except OSError:
        pass
    for root in roots:
        root_candidates = [root]
        try:
            root_candidates.append(root.resolve())
        except OSError:
            pass
        for candidate in candidates:
            for root_candidate in root_candidates:
                try:
                    rel = candidate.relative_to(root_candidate)
                except ValueError:
                    continue
                if len(rel.parts) > 1:
                    return rel.parts[0]
    return None


def _sync_library_folder_memberships(
    conn,
    *,
    folder_to_category: dict[str, str],
    library_root: Path | None = None,
) -> dict[str, int]:
    """
    Assign scanned assets into categories when their folder_tag *or* on-disk
    path segment matches a top-level library folder (no file moves).

    Also repairs stale folder_tag values (e.g. '(root)' after a file was moved
    into a sort folder) and backfills empty proposed_category_ids.
    """
    if not folder_to_category:
        return {
            "memberships_added": 0,
            "memberships_skipped": 0,
            "assets_matched": 0,
            "folders_mapped": 0,
            "folder_tags_repaired": 0,
            "proposals_backfilled": 0,
        }

    from backend.logo_management import config as logo_config

    roots = [logo_config.game_logos_dir()]
    if library_root is not None:
        roots.append(Path(library_root))
    elif logo_config.NEW_LIBRARY_ROOT:
        roots.append(Path(logo_config.NEW_LIBRARY_ROOT))

    now = _now()
    added = 0
    skipped = 0
    matched = 0
    tags_repaired = 0
    proposals_backfilled = 0
    rows = conn.execute(
        """
        SELECT asset_id, folder_tag, current_path
        FROM assets
        """
    ).fetchall()
    for row in rows:
        tag = (row["folder_tag"] or "").strip()
        path_folder = _top_folder_from_path(row["current_path"], roots)
        # Prefer a real on-disk folder when folder_tag is missing/stale.
        effective = tag
        stale_tag = (not effective) or effective.lower() in {"(root)", "(unknown)"}
        if path_folder and stale_tag:
            if effective.lower() != path_folder.lower():
                conn.execute(
                    "UPDATE assets SET folder_tag = ?, updated_at = ? WHERE asset_id = ?",
                    (path_folder, now, row["asset_id"]),
                )
                tags_repaired += 1
            effective = path_folder

        category_id = folder_to_category.get(effective.lower()) if effective else None
        if not category_id and path_folder:
            category_id = folder_to_category.get(path_folder.lower())
        if not category_id:
            continue

        matched += 1
        existing = conn.execute(
            "SELECT 1 FROM asset_categories WHERE asset_id = ? AND category_id = ?",
            (row["asset_id"], category_id),
        ).fetchone()
        if existing:
            skipped += 1
        else:
            conn.execute(
                """
                INSERT INTO asset_categories (asset_id, category_id, assigned_at)
                VALUES (?, ?, ?)
                """,
                (row["asset_id"], category_id, now),
            )
            added += 1

        # Backfill empty proposed categories so Organize review shows the folder.
        prop = conn.execute(
            """
            SELECT proposal_id, proposed_category_ids, status
            FROM proposals
            WHERE asset_id = ?
            """,
            (row["asset_id"],),
        ).fetchone()
        if prop and prop["status"] not in {"ready_to_apply", "rejected", "applied"}:
            raw = (prop["proposed_category_ids"] or "").strip()
            if raw in {"", "[]", "null"}:
                conn.execute(
                    """
                    UPDATE proposals
                    SET proposed_category_ids = ?, updated_at = ?
                    WHERE proposal_id = ?
                    """,
                    (json.dumps([category_id]), now, prop["proposal_id"]),
                )
                proposals_backfilled += 1

    return {
        "memberships_added": added,
        "memberships_skipped": skipped,
        "assets_matched": matched,
        "folders_mapped": len(set(folder_to_category.values())),
        "folder_tags_repaired": tags_repaired,
        "proposals_backfilled": proposals_backfilled,
    }


def seed_categories_from_library_tree(
    *,
    library_root: Path | None = None,
    force: bool = False,
    db_path: Path | None = None,
) -> dict:
    """
    Pre-seed Folder Manager categories from the sorted OneDrive logos tree,
    then assign already-scanned assets whose folder_tag matches those folders.

    Idempotent: skips folders that already exist (same family + name).
    Skips uniform/pipeline folders. Membership sync is additive (never removes).
    """
    from backend.logo_management import config as logo_config

    root = Path(library_root) if library_root else logo_config.NEW_LIBRARY_ROOT
    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        already_seeded = db.get_meta(conn, "library_tree_seeded") == "1"

        if not root.is_dir():
            conn.commit()
            return {
                "ok": False,
                "error": f"Library root not found: {root}",
                "inserted": 0,
                "memberships_added": 0,
                "library_root": str(root),
            }

        existing_names = {
            (row["family"], row["name"].strip().lower()): row["category_id"]
            for row in conn.execute(
                "SELECT category_id, family, name FROM categories"
            ).fetchall()
        }

        inserted = 0
        skipped_existing = 0
        skipped_excluded = 0
        created: list[dict[str, str]] = []
        folder_to_category: dict[str, str] = {}
        now = _now()
        skip_taxonomy_inserts = already_seeded and not force

        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            name = entry.name
            lowered = name.strip().lower()
            if name in logo_config.EXCLUDED_TOP_FOLDERS or lowered in _PIPELINE_FOLDERS:
                skipped_excluded += 1
                continue
            if name.startswith(".") or name.startswith("_"):
                skipped_excluded += 1
                continue

            family = _infer_family_for_folder(name)
            display = _category_display_name(name)
            key = (family, display.strip().lower())
            category_id = existing_names.get(key)

            if category_id:
                skipped_existing += 1
            elif skip_taxonomy_inserts:
                # Categories already seeded earlier; still map folder → existing id when present.
                continue
            else:
                category_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO categories (
                        category_id, name, family, parent_id, created_at, updated_at
                    ) VALUES (?, ?, ?, NULL, ?, ?)
                    """,
                    (category_id, display, family, now, now),
                )
                existing_names[key] = category_id
                created.append({"category_id": category_id, "name": display, "family": family})
                inserted += 1

            # Map both on-disk folder name and display label for folder_tag matching.
            folder_to_category[lowered] = category_id
            folder_to_category[display.strip().lower()] = category_id

        membership = _sync_library_folder_memberships(
            conn,
            folder_to_category=folder_to_category,
            library_root=root,
        )

        db.set_meta(conn, "library_tree_seeded", "1")
        db.set_meta(conn, "library_tree_seeded_at", now)
        db.set_meta(conn, "library_tree_seed_root", str(root))
        db.set_meta(conn, "library_tree_memberships_synced_at", now)
        total = conn.execute("SELECT COUNT(*) AS c FROM categories").fetchone()["c"]
        conn.commit()

        repaired = membership.get("folder_tags_repaired", 0)
        backfilled = membership.get("proposals_backfilled", 0)
        if already_seeded and not force and inserted == 0:
            message = (
                f"Library tree categories already seeded; "
                f"assigned {membership['memberships_added']} folder memberships "
                f"({membership['assets_matched']} assets matched, "
                f"{membership['memberships_skipped']} already linked"
                + (f", repaired {repaired} folder tags" if repaired else "")
                + (f", backfilled {backfilled} proposals" if backfilled else "")
                + ")."
            )
        else:
            message = (
                f"Seeded {inserted} categories from {root} "
                f"(skipped {skipped_existing} existing, {skipped_excluded} excluded); "
                f"assigned {membership['memberships_added']} folder memberships "
                f"({membership['assets_matched']} assets matched"
                + (f", repaired {repaired} folder tags" if repaired else "")
                + (f", backfilled {backfilled} proposals" if backfilled else "")
                + ")."
            )

        return {
            "ok": True,
            "already_seeded": already_seeded and inserted == 0,
            "inserted": inserted,
            "skipped_existing": skipped_existing,
            "skipped_excluded": skipped_excluded,
            "created_sample": created[:20],
            "library_root": str(root),
            "total_categories": total,
            "memberships_added": membership["memberships_added"],
            "memberships_skipped": membership["memberships_skipped"],
            "assets_matched": membership["assets_matched"],
            "folders_mapped": membership["folders_mapped"],
            "folder_tags_repaired": repaired,
            "proposals_backfilled": backfilled,
            "message": message,
        }
    finally:
        conn.close()


def list_categories(
    *,
    family: str | None = None,
    parent_id: str | None = None,
    include_counts: bool = True,
    db_path: Path | None = None,
) -> dict:
    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        conn.commit()
        # Auto pre-seed from sorted library tree once (UAT SIM-354 #5).
        if db.get_meta(conn, "library_tree_seeded") != "1":
            seed_categories_from_library_tree(db_path=db_path)

        clauses: list[str] = []
        params: list = []
        if family:
            if family not in FAMILIES:
                raise CategoryError(f"Unknown family: {family}")
            clauses.append("c.family = ?")
            params.append(family)
        if parent_id is not None:
            if parent_id == "" or parent_id == "root":
                clauses.append("c.parent_id IS NULL")
            else:
                clauses.append("c.parent_id = ?")
                params.append(parent_id)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        if include_counts:
            rows = conn.execute(
                f"""
                SELECT c.*,
                       (SELECT COUNT(*) FROM asset_categories ac
                        WHERE ac.category_id = c.category_id) AS membership_count
                FROM categories c
                {where}
                ORDER BY c.family, c.name COLLATE NOCASE
                """,
                params,
            ).fetchall()
            items = [
                _row_to_category(row, membership_count=row["membership_count"])
                for row in rows
            ]
        else:
            rows = conn.execute(
                f"SELECT c.* FROM categories c {where} ORDER BY c.family, c.name COLLATE NOCASE",
                params,
            ).fetchall()
            items = [_row_to_category(row) for row in rows]

        return {
            "families": [
                {"id": key, "label": FAMILY_LABELS[key]}
                for key in (FAMILY_LOCATION, FAMILY_LETTER, FAMILY_OBJECT)
            ],
            "items": items,
            "total": len(items),
        }
    finally:
        conn.close()


def get_category(category_id: str, db_path: Path | None = None) -> dict | None:
    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        conn.commit()
        row = conn.execute(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM asset_categories ac
                    WHERE ac.category_id = c.category_id) AS membership_count
            FROM categories c
            WHERE c.category_id = ?
            """,
            (category_id,),
        ).fetchone()
        if not row:
            return None
        children = conn.execute(
            "SELECT category_id, name FROM categories WHERE parent_id = ? "
            "ORDER BY name COLLATE NOCASE",
            (category_id,),
        ).fetchall()
        out = _row_to_category(row, membership_count=row["membership_count"])
        out["children"] = [
            {"category_id": c["category_id"], "name": c["name"]} for c in children
        ]
        return out
    finally:
        conn.close()


def _get_category_row(conn, category_id: str):
    row = conn.execute(
        "SELECT * FROM categories WHERE category_id = ?", (category_id,)
    ).fetchone()
    if not row:
        raise CategoryError(f"Category not found: {category_id}")
    return row


def _assert_no_cycle(conn, category_id: str, new_parent_id: str | None) -> None:
    if new_parent_id is None:
        return
    if new_parent_id == category_id:
        raise CategoryError("A category cannot be its own parent.")
    cursor = new_parent_id
    seen = {category_id}
    while cursor:
        if cursor in seen:
            raise CategoryError("Reparent would create a cycle in the taxonomy.")
        seen.add(cursor)
        parent = conn.execute(
            "SELECT parent_id FROM categories WHERE category_id = ?", (cursor,)
        ).fetchone()
        if not parent:
            raise CategoryError(f"Parent category not found: {new_parent_id}")
        cursor = parent["parent_id"]


def create_category(
    *,
    name: str,
    family: str,
    parent_id: str | None = None,
    db_path: Path | None = None,
) -> dict:
    name = (name or "").strip()
    if not name:
        raise CategoryError("Category name is required.")
    if family not in FAMILIES:
        raise CategoryError(f"Unknown family: {family}. Expected one of {sorted(FAMILIES)}.")

    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        if parent_id:
            parent = _get_category_row(conn, parent_id)
            if parent["family"] != family:
                raise CategoryError("Parent must belong to the same family.")
        # Duplicate check within same parent + family
        dup = conn.execute(
            """
            SELECT category_id FROM categories
            WHERE family = ? AND name = ? COLLATE NOCASE
              AND (
                (parent_id IS NULL AND ? IS NULL)
                OR parent_id = ?
              )
            """,
            (family, name, parent_id, parent_id),
        ).fetchone()
        if dup:
            raise CategoryError(f"A category named '{name}' already exists under this parent.")

        now = _now()
        category_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO categories (
                category_id, name, family, parent_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (category_id, name, family, parent_id, now, now),
        )
        conn.commit()
        return get_category(category_id, db_path=db_path)  # type: ignore[return-value]
    finally:
        conn.close()


def update_category(
    category_id: str,
    *,
    name: str | None = None,
    parent_id: str | None | object = ...,
    db_path: Path | None = None,
) -> dict:
    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        row = _get_category_row(conn, category_id)
        new_name = row["name"] if name is None else name.strip()
        if not new_name:
            raise CategoryError("Category name is required.")

        if parent_id is ...:
            new_parent = row["parent_id"]
        else:
            new_parent = parent_id
            if new_parent:
                parent = _get_category_row(conn, new_parent)
                if parent["family"] != row["family"]:
                    raise CategoryError("Parent must belong to the same family.")
            _assert_no_cycle(conn, category_id, new_parent)

        dup = conn.execute(
            """
            SELECT category_id FROM categories
            WHERE family = ? AND name = ? COLLATE NOCASE
              AND category_id != ?
              AND (
                (parent_id IS NULL AND ? IS NULL)
                OR parent_id = ?
              )
            """,
            (row["family"], new_name, category_id, new_parent, new_parent),
        ).fetchone()
        if dup:
            raise CategoryError(f"A category named '{new_name}' already exists under this parent.")

        conn.execute(
            """
            UPDATE categories
            SET name = ?, parent_id = ?, updated_at = ?
            WHERE category_id = ?
            """,
            (new_name, new_parent, _now(), category_id),
        )
        conn.commit()
        return get_category(category_id, db_path=db_path)  # type: ignore[return-value]
    finally:
        conn.close()


def preview_delete_category(category_id: str, db_path: Path | None = None) -> dict:
    conn = db.connect(db_path)
    try:
        row = _get_category_row(conn, category_id)
        membership_count = conn.execute(
            "SELECT COUNT(*) AS c FROM asset_categories WHERE category_id = ?",
            (category_id,),
        ).fetchone()["c"]
        child_count = conn.execute(
            "SELECT COUNT(*) AS c FROM categories WHERE parent_id = ?",
            (category_id,),
        ).fetchone()["c"]
        return {
            "category": _row_to_category(row, membership_count=membership_count),
            "membership_count": membership_count,
            "child_count": child_count,
            "can_delete_empty": membership_count == 0 and child_count == 0,
            "notes": [
                "Deleting a category removes membership tags only — assets and files are never deleted.",
                "Active / Historical repository status is unchanged.",
                "Entity logo_path assignments are unchanged.",
            ],
        }
    finally:
        conn.close()


def delete_category(
    category_id: str,
    *,
    reassign_to: str | None = None,
    reparent_children_to: str | None | object = ...,
    force_remove_memberships: bool = False,
    db_path: Path | None = None,
) -> dict:
    """
    Delete a category. Memberships are reassigned or removed; assets are never deleted.
    """
    conn = db.connect(db_path)
    try:
        row = _get_category_row(conn, category_id)
        membership_count = conn.execute(
            "SELECT COUNT(*) AS c FROM asset_categories WHERE category_id = ?",
            (category_id,),
        ).fetchone()["c"]
        children = conn.execute(
            "SELECT category_id FROM categories WHERE parent_id = ?",
            (category_id,),
        ).fetchall()

        if membership_count and not reassign_to and not force_remove_memberships:
            raise CategoryError(
                f"Category has {membership_count} membership(s). "
                "Pass reassign_to or force_remove_memberships=true."
            )
        if children and reparent_children_to is ...:
            raise CategoryError(
                f"Category has {len(children)} child categor(ies). "
                "Pass reparent_children_to (category id or null for root)."
            )

        moved = 0
        removed = 0
        if membership_count and reassign_to:
            if reassign_to == category_id:
                raise CategoryError("Cannot reassign memberships to the same category.")
            dest = _get_category_row(conn, reassign_to)
            if dest["family"] != row["family"]:
                raise CategoryError("Reassign target must be in the same family.")
            # Move non-overlapping memberships
            now = _now()
            existing = {
                r["asset_id"]
                for r in conn.execute(
                    "SELECT asset_id FROM asset_categories WHERE category_id = ?",
                    (reassign_to,),
                ).fetchall()
            }
            source_assets = [
                r["asset_id"]
                for r in conn.execute(
                    "SELECT asset_id FROM asset_categories WHERE category_id = ?",
                    (category_id,),
                ).fetchall()
            ]
            for asset_id in source_assets:
                if asset_id in existing:
                    conn.execute(
                        "DELETE FROM asset_categories WHERE asset_id = ? AND category_id = ?",
                        (asset_id, category_id),
                    )
                    removed += 1
                else:
                    conn.execute(
                        """
                        UPDATE asset_categories
                        SET category_id = ?, assigned_at = ?
                        WHERE asset_id = ? AND category_id = ?
                        """,
                        (reassign_to, now, asset_id, category_id),
                    )
                    moved += 1
        elif membership_count and force_remove_memberships:
            conn.execute(
                "DELETE FROM asset_categories WHERE category_id = ?", (category_id,)
            )
            removed = membership_count

        if children:
            new_parent = None if reparent_children_to is None else reparent_children_to
            if new_parent:
                if new_parent == category_id:
                    raise CategoryError("Cannot reparent children onto the deleted category.")
                parent = _get_category_row(conn, new_parent)
                if parent["family"] != row["family"]:
                    raise CategoryError("Child reparent target must be same family.")
                _assert_no_cycle(conn, category_id, new_parent)
            for child in children:
                conn.execute(
                    "UPDATE categories SET parent_id = ?, updated_at = ? WHERE category_id = ?",
                    (new_parent, _now(), child["category_id"]),
                )

        conn.execute("DELETE FROM categories WHERE category_id = ?", (category_id,))
        conn.commit()
        return {
            "deleted_category_id": category_id,
            "memberships_moved": moved,
            "memberships_removed": removed,
            "children_reparented": len(children),
            "assets_deleted": 0,
            "status_changed": False,
        }
    finally:
        conn.close()


def preview_merge(source_id: str, target_id: str, db_path: Path | None = None) -> dict:
    if source_id == target_id:
        raise CategoryError("Source and target must be different categories.")
    conn = db.connect(db_path)
    try:
        source = _get_category_row(conn, source_id)
        target = _get_category_row(conn, target_id)
        if source["family"] != target["family"]:
            raise CategoryError("Merge is only allowed within the same family.")

        source_count = conn.execute(
            "SELECT COUNT(*) AS c FROM asset_categories WHERE category_id = ?",
            (source_id,),
        ).fetchone()["c"]
        target_count = conn.execute(
            "SELECT COUNT(*) AS c FROM asset_categories WHERE category_id = ?",
            (target_id,),
        ).fetchone()["c"]
        overlap = conn.execute(
            """
            SELECT COUNT(*) AS c FROM asset_categories s
            INNER JOIN asset_categories t
              ON s.asset_id = t.asset_id AND t.category_id = ?
            WHERE s.category_id = ?
            """,
            (target_id, source_id),
        ).fetchone()["c"]
        child_count = conn.execute(
            "SELECT COUNT(*) AS c FROM categories WHERE parent_id = ?",
            (source_id,),
        ).fetchone()["c"]
        return {
            "source": _row_to_category(source, membership_count=source_count),
            "target": _row_to_category(target, membership_count=target_count),
            "source_membership_count": source_count,
            "target_membership_count": target_count,
            "overlap_count": overlap,
            "memberships_to_move": source_count - overlap,
            "child_count": child_count,
            "notes": [
                "Merge moves membership tags onto the target category.",
                "Assets are never deleted; only the source category row is removed.",
                "Overlapping memberships (already on target) are dropped as duplicates.",
                "Active / Historical status and entity logo assignments are unchanged.",
            ],
        }
    finally:
        conn.close()


def merge_categories(
    source_id: str,
    target_id: str,
    *,
    db_path: Path | None = None,
) -> dict:
    preview = preview_merge(source_id, target_id, db_path=db_path)
    conn = db.connect(db_path)
    try:
        source = _get_category_row(conn, source_id)
        _get_category_row(conn, target_id)
        now = _now()

        existing = {
            r["asset_id"]
            for r in conn.execute(
                "SELECT asset_id FROM asset_categories WHERE category_id = ?",
                (target_id,),
            ).fetchall()
        }
        source_assets = [
            r["asset_id"]
            for r in conn.execute(
                "SELECT asset_id FROM asset_categories WHERE category_id = ?",
                (source_id,),
            ).fetchall()
        ]
        moved = 0
        dropped = 0
        for asset_id in source_assets:
            if asset_id in existing:
                conn.execute(
                    "DELETE FROM asset_categories WHERE asset_id = ? AND category_id = ?",
                    (asset_id, source_id),
                )
                dropped += 1
            else:
                conn.execute(
                    """
                    UPDATE asset_categories
                    SET category_id = ?, assigned_at = ?
                    WHERE asset_id = ? AND category_id = ?
                    """,
                    (target_id, now, asset_id, source_id),
                )
                moved += 1

        # Reparent children of source under target
        children = conn.execute(
            "SELECT category_id FROM categories WHERE parent_id = ?",
            (source_id,),
        ).fetchall()
        for child in children:
            # Avoid making target a descendant of itself via child that is target
            if child["category_id"] == target_id:
                conn.execute(
                    "UPDATE categories SET parent_id = ?, updated_at = ? WHERE category_id = ?",
                    (source["parent_id"], now, target_id),
                )
            else:
                _assert_no_cycle(conn, child["category_id"], target_id)
                conn.execute(
                    "UPDATE categories SET parent_id = ?, updated_at = ? WHERE category_id = ?",
                    (target_id, now, child["category_id"]),
                )

        conn.execute("DELETE FROM categories WHERE category_id = ?", (source_id,))
        conn.execute(
            "UPDATE categories SET updated_at = ? WHERE category_id = ?",
            (now, target_id),
        )
        conn.commit()
        return {
            "merged": True,
            "source_category_id": source_id,
            "target_category_id": target_id,
            "memberships_moved": moved,
            "memberships_dropped_as_overlap": dropped,
            "children_reparented": len(children),
            "assets_deleted": 0,
            "preview": preview,
            "target": get_category(target_id, db_path=db_path),
        }
    finally:
        conn.close()


def _assert_asset_exists(conn, asset_id: str) -> dict:
    row = conn.execute(
        "SELECT asset_id, status FROM assets WHERE asset_id = ?", (asset_id,)
    ).fetchone()
    if not row:
        raise CategoryError(f"Asset not found: {asset_id}")
    return dict(row)


def get_asset_memberships(asset_id: str, db_path: Path | None = None) -> dict:
    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        conn.commit()
        asset = _assert_asset_exists(conn, asset_id)
        rows = conn.execute(
            """
            SELECT c.*, ac.assigned_at
            FROM asset_categories ac
            JOIN categories c ON c.category_id = ac.category_id
            WHERE ac.asset_id = ?
            ORDER BY c.family, c.name COLLATE NOCASE
            """,
            (asset_id,),
        ).fetchall()
        memberships = [
            {**_row_to_category(row), "assigned_at": row["assigned_at"]} for row in rows
        ]
        # Overlaps = multiple memberships (by design for letter/object)
        by_family: dict[str, list] = {}
        for m in memberships:
            by_family.setdefault(m["family"], []).append(m)
        overlaps = {fam: items for fam, items in by_family.items() if len(items) > 1}
        return {
            "asset_id": asset_id,
            "status": asset["status"],
            "memberships": memberships,
            "overlaps_by_family": overlaps,
            "count": len(memberships),
        }
    finally:
        conn.close()


def set_asset_memberships(
    asset_id: str,
    category_ids: list[str],
    *,
    db_path: Path | None = None,
) -> dict:
    """Replace all memberships for an asset (identity/status unchanged)."""
    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        asset = _assert_asset_exists(conn, asset_id)
        status_before = asset["status"]
        unique_ids = list(dict.fromkeys(category_ids or []))
        for cid in unique_ids:
            _get_category_row(conn, cid)

        conn.execute("DELETE FROM asset_categories WHERE asset_id = ?", (asset_id,))
        now = _now()
        for cid in unique_ids:
            conn.execute(
                """
                INSERT INTO asset_categories (asset_id, category_id, assigned_at)
                VALUES (?, ?, ?)
                """,
                (asset_id, cid, now),
            )
        # Verify status untouched
        status_after = conn.execute(
            "SELECT status FROM assets WHERE asset_id = ?", (asset_id,)
        ).fetchone()["status"]
        if status_after != status_before:
            raise CategoryError("Internal error: category edit changed asset status.")
        conn.commit()
        return get_asset_memberships(asset_id, db_path=db_path)
    finally:
        conn.close()


def assign_memberships(
    *,
    asset_ids: list[str],
    category_ids: list[str],
    db_path: Path | None = None,
) -> dict:
    """Bulk add memberships (idempotent). Never changes asset status."""
    if not asset_ids:
        raise CategoryError("asset_ids is required.")
    if not category_ids:
        raise CategoryError("category_ids is required.")
    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        statuses_before = {}
        for asset_id in asset_ids:
            statuses_before[asset_id] = _assert_asset_exists(conn, asset_id)["status"]
        for cid in category_ids:
            _get_category_row(conn, cid)

        now = _now()
        added = 0
        skipped = 0
        for asset_id in asset_ids:
            for cid in category_ids:
                existing = conn.execute(
                    "SELECT 1 FROM asset_categories WHERE asset_id = ? AND category_id = ?",
                    (asset_id, cid),
                ).fetchone()
                if existing:
                    skipped += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO asset_categories (asset_id, category_id, assigned_at)
                    VALUES (?, ?, ?)
                    """,
                    (asset_id, cid, now),
                )
                added += 1

        for asset_id, before in statuses_before.items():
            after = conn.execute(
                "SELECT status FROM assets WHERE asset_id = ?", (asset_id,)
            ).fetchone()["status"]
            if after != before:
                raise CategoryError("Internal error: category edit changed asset status.")

        conn.commit()
        return {
            "added": added,
            "skipped_existing": skipped,
            "asset_count": len(asset_ids),
            "category_count": len(category_ids),
            "assets_deleted": 0,
            "status_changed": False,
        }
    finally:
        conn.close()


def remove_memberships(
    *,
    asset_ids: list[str],
    category_ids: list[str],
    db_path: Path | None = None,
) -> dict:
    if not asset_ids or not category_ids:
        raise CategoryError("asset_ids and category_ids are required.")
    conn = db.connect(db_path)
    try:
        statuses_before = {
            asset_id: _assert_asset_exists(conn, asset_id)["status"]
            for asset_id in asset_ids
        }
        placeholders_a = ",".join("?" * len(asset_ids))
        placeholders_c = ",".join("?" * len(category_ids))
        cur = conn.execute(
            f"""
            DELETE FROM asset_categories
            WHERE asset_id IN ({placeholders_a})
              AND category_id IN ({placeholders_c})
            """,
            [*asset_ids, *category_ids],
        )
        removed = cur.rowcount
        for asset_id, before in statuses_before.items():
            after = conn.execute(
                "SELECT status FROM assets WHERE asset_id = ?", (asset_id,)
            ).fetchone()["status"]
            if after != before:
                raise CategoryError("Internal error: category edit changed asset status.")
        conn.commit()
        return {
            "removed": removed,
            "asset_count": len(asset_ids),
            "category_count": len(category_ids),
            "assets_deleted": 0,
            "status_changed": False,
        }
    finally:
        conn.close()


def list_category_assets(
    category_id: str,
    *,
    limit: int = 48,
    offset: int = 0,
    db_path: Path | None = None,
) -> dict:
    from backend.logo_management.service import _row_to_asset

    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    conn = db.connect(db_path)
    try:
        ensure_default_categories(conn)
        conn.commit()
        cat = get_category(category_id, db_path=db_path)
        if not cat:
            raise CategoryError(f"Category not found: {category_id}")
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM asset_categories WHERE category_id = ?",
            (category_id,),
        ).fetchone()["c"]
        rows = conn.execute(
            """
            SELECT a.* FROM assets a
            INNER JOIN asset_categories ac ON ac.asset_id = a.asset_id
            WHERE ac.category_id = ?
            ORDER BY a.current_filename COLLATE NOCASE
            LIMIT ? OFFSET ?
            """,
            (category_id, limit, offset),
        ).fetchall()
        return {
            "category": cat,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [_row_to_asset(row, conn=conn) for row in rows],
        }
    finally:
        conn.close()
