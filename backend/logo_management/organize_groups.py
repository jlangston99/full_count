"""
FILE GUIDE — logo_management/organize_groups.py
===============================================
SIM-564: Organize queue grouped by existing visual variant groups.

Grouping is read-time only. Variant detection in variants.py / embed_index
is unchanged. Split records an Organize overlay so a member can be reviewed
alone without rewriting the stored variant group.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from backend.logo_management import apply as apply_mod
from backend.logo_management import db, operations, proposals

SPLIT_META_KEY = "organize_variant_splits"

_SUFFIX_RE = re.compile(
    r"(?:^|[_\-\s])("
    r"alt|alternate|light|dark|white|black|red|blue|navy|gold|"
    r"small|large|cap|jersey|home|away|"
    r"\d{2,4}(?:x\d{2,4})?"
    r")(?:$|[_\-\s.])",
    re.IGNORECASE,
)


class OrganizeGroupError(ValueError):
    """User-facing Organize group validation error."""


def _load_splits(conn) -> set[str]:
    raw = db.get_meta(conn, SPLIT_META_KEY, "[]") or "[]"
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return set()
    if not isinstance(value, list):
        return set()
    return {str(x) for x in value if x}


def _save_splits(conn, splits: set[str]) -> None:
    db.set_meta(conn, SPLIT_META_KEY, json.dumps(sorted(splits), separators=(",", ":")))


def _table_splits(conn) -> set[str]:
    try:
        rows = conn.execute("SELECT asset_id FROM organize_variant_splits").fetchall()
    except Exception:
        return set()
    return {str(row["asset_id"]) for row in rows if row["asset_id"]}


def _all_splits(conn) -> set[str]:
    return _load_splits(conn) | _table_splits(conn)


def _group_was_edited(conn, group_id: str) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM organize_variant_edits WHERE group_id = ?",
            (group_id,),
        ).fetchone()
        return bool(row)
    except Exception:
        return False


def _mark_group_edited(conn, group_id: str) -> None:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    conn.execute(
        """
        INSERT INTO organize_variant_edits (group_id, edited_at)
        VALUES (?, ?)
        ON CONFLICT(group_id) DO UPDATE SET edited_at = excluded.edited_at
        """,
        (group_id, now),
    )


def split_member(
    group_id: str,
    asset_id: str | None = None,
    proposal_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Pull one member out of Organize grouping. Does not change variant detection."""
    conn = db.connect(db_path)
    try:
        resolved = (asset_id or "").strip()
        if not resolved and proposal_id:
            row = conn.execute(
                "SELECT asset_id FROM proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            resolved = row["asset_id"] if row else ""
        if not group_id or not resolved:
            raise OrganizeGroupError("group_id and asset_id or proposal_id are required.")
        splits = _load_splits(conn)
        splits.add(str(resolved))
        _save_splits(conn, splits)
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        conn.execute(
            """
            INSERT INTO organize_variant_splits (asset_id, group_id, split_at)
            VALUES (?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET group_id = excluded.group_id, split_at = excluded.split_at
            """,
            (resolved, group_id, now),
        )
        conn.commit()
    finally:
        conn.close()
    remaining = None
    try:
        remaining = get_group_card(group_id, db_path=db_path)
        if remaining.get("kind") != "variant_group":
            remaining = None
    except OrganizeGroupError:
        remaining = None
    return {
        "ok": True,
        "group_id": group_id,
        "asset_id": resolved,
        "proposal_id": proposal_id,
        "split": True,
        "remaining": remaining,
        "writes_disk": False,
    }


def hash_to_group_id(conn) -> dict[str, str]:
    return _hash_to_group(conn)


def annotate_proposal(
    conn,
    item: dict[str, Any],
    *,
    hash_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    mapping = hash_map if hash_map is not None else _hash_to_group(conn)
    splits = _all_splits(conn)
    asset = item.get("asset") or {}
    asset_id = item.get("asset_id") or asset.get("asset_id")
    content_hash = asset.get("content_hash") or item.get("content_hash") or ""
    if not content_hash and asset_id:
        row = conn.execute(
            "SELECT content_hash FROM assets WHERE asset_id = ?", (asset_id,)
        ).fetchone()
        content_hash = row["content_hash"] if row else ""
    gid = None
    if asset_id and asset_id not in splits and content_hash:
        gid = mapping.get(str(content_hash).lower())
    item["group_id"] = gid
    item["content_hash"] = content_hash
    item["existing_category_ids"] = _asset_categories(conn, asset_id) if asset_id else []
    item["group_size"] = 1
    item["group_disagrees"] = False
    item["requires_edit"] = False
    item["kind"] = "single"
    return item


def build_cards(conn, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_group: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        gid = item.get("group_id")
        if gid:
            by_group.setdefault(gid, []).append(item)
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        gid = item.get("group_id")
        members = by_group.get(gid) if gid else None
        if gid and members and len(members) > 1:
            if gid in seen:
                continue
            seen.add(gid)
            cats = {tuple(m.get("existing_category_ids") or []) for m in members}
            disagrees = len(cats) > 1
            edited = _group_was_edited(conn, gid)
            representative = members[0]
            member_rows = []
            for member in members:
                asset = member.get("asset") or {}
                member_rows.append(
                    {
                        "proposal_id": member.get("proposal_id"),
                        "asset_id": member.get("asset_id"),
                        "current_filename": member.get("current_filename"),
                        "proposed_filename": member.get("proposed_filename"),
                        "has_thumbnail": bool(asset.get("has_thumbnail")),
                    }
                )
            cards.append(
                {
                    **representative,
                    "card_id": gid,
                    "kind": "variant_group",
                    "group_id": gid,
                    "group_size": len(members),
                    "member_count": len(members),
                    "count_label": f"{len(members)} variants",
                    "group_label": f"{len(members)} variants",
                    "representative": representative,
                    "members": member_rows,
                    "member_ids": [m.get("proposal_id") for m in members],
                    "member_asset_ids": [m.get("asset_id") for m in members],
                    "group_member_ids": [m.get("asset_id") for m in members],
                    "group_proposal_ids": [m.get("proposal_id") for m in members],
                    "group_disagrees": disagrees,
                    "folders_disagree": disagrees,
                    "requires_edit": disagrees and not edited,
                    "proposed_filename": representative.get("proposed_filename"),
                    "proposed_category_ids": representative.get("proposed_category_ids") or [],
                }
            )
        else:
            cards.append(
                {
                    **item,
                    "card_id": item.get("proposal_id"),
                    "kind": "single",
                    "representative": item,
                    "members": [
                        {
                            "proposal_id": item.get("proposal_id"),
                            "asset_id": item.get("asset_id"),
                            "current_filename": item.get("current_filename"),
                            "proposed_filename": item.get("proposed_filename"),
                            "has_thumbnail": bool((item.get("asset") or {}).get("has_thumbnail")),
                        }
                    ],
                    "member_ids": [item.get("proposal_id")],
                    "member_asset_ids": [item.get("asset_id")],
                    "member_count": 1,
                    "group_size": 1,
                    "folders_disagree": False,
                    "requires_edit": False,
                }
            )
    return cards


def get_group_card(group_id: str, db_path: Path | None = None) -> dict[str, Any]:
    members = _group_members(group_id, db_path=db_path)
    if not members:
        raise OrganizeGroupError(f"No pending proposals in group {group_id}.")
    conn = db.connect(db_path)
    try:
        cards = build_cards(conn, members)
    finally:
        conn.close()
    if not cards:
        raise OrganizeGroupError(f"Unknown variant group: {group_id}")
    return cards[0]


def edit_group(
    group_id: str,
    *,
    proposed_filename: str | None = None,
    proposed_category_ids: list[str] | None = None,
    reviewer_note: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    members = _group_members(group_id, db_path=db_path)
    if not members:
        raise OrganizeGroupError("No pending proposals in this group.")
    shared_cats = (
        proposed_category_ids
        if proposed_category_ids is not None
        else list(members[0].get("proposed_category_ids") or [])
    )
    shared_name = proposed_filename or members[0].get("proposed_filename") or "logo.png"
    names = unique_member_names(members, shared_stem=shared_name)
    updated = []
    for member in members:
        updated.append(
            proposals.update_proposal(
                member["proposal_id"],
                proposed_filename=names[member["proposal_id"]],
                proposed_category_ids=shared_cats,
                reviewer_note=reviewer_note,
                db_path=db_path,
            )
        )
    conn = db.connect(db_path)
    try:
        _mark_group_edited(conn, group_id)
        conn.commit()
        cards = build_cards(conn, updated)
    finally:
        conn.close()
    card = cards[0] if cards else {"group_id": group_id, "members": updated}
    card["ok"] = True
    card["names"] = names
    card["filenames"] = [names[m["proposal_id"]] for m in members]
    card["updated"] = len(members)
    card["writes_disk"] = False
    return card


def _hash_to_group(conn) -> dict[str, str]:
    mapping: dict[str, str] = {}
    rows = conn.execute("SELECT group_id, member_hashes FROM variant_groups").fetchall()
    for row in rows:
        try:
            hashes = json.loads(row["member_hashes"] or "[]")
        except json.JSONDecodeError:
            hashes = []
        gid = str(row["group_id"])
        for content_hash in hashes:
            if content_hash:
                mapping[str(content_hash).lower()] = gid
    return mapping


def _asset_categories(conn, asset_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT category_id FROM asset_categories WHERE asset_id = ? ORDER BY category_id",
        (asset_id,),
    ).fetchall()
    return [row["category_id"] for row in rows]


def distinguishing_suffix(filename: str) -> str:
    stem = Path(filename or "").stem
    found: list[str] = []
    for match in _SUFFIX_RE.finditer(f"_{stem}_"):
        token = match.group(1).lower()
        if token not in found:
            found.append(token)
    if not found:
        return ""
    return "_" + "_".join(found)


def unique_member_names(
    members: list[dict[str, Any]],
    *,
    shared_stem: str,
) -> dict[str, str]:
    """Assign per-member filenames that keep a distinguishing suffix and do not collide."""
    used: set[str] = set()
    out: dict[str, str] = {}
    stem = Path(shared_stem or "logo").stem or "logo"
    for member in members:
        proposal_id = member["proposal_id"]
        current = member.get("current_filename") or member.get("proposed_filename") or "logo.png"
        ext = Path(current).suffix or Path(member.get("proposed_filename") or ".png").suffix or ".png"
        suffix = distinguishing_suffix(current)
        candidate = f"{stem}{suffix}{ext}"
        n = 2
        while candidate.lower() in used:
            candidate = f"{stem}{suffix}_{n}{ext}"
            n += 1
        used.add(candidate.lower())
        out[proposal_id] = candidate
    return out


def annotate_proposal_groups(
    items: list[dict[str, Any]],
    *,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    conn = db.connect(db_path)
    try:
        hash_group = _hash_to_group(conn)
        splits = _all_splits(conn)
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            asset = item.get("asset") or {}
            asset_id = item.get("asset_id") or asset.get("asset_id")
            content_hash = (asset.get("content_hash") or item.get("content_hash") or "")
            if not content_hash and asset_id:
                row = conn.execute(
                    "SELECT content_hash FROM assets WHERE asset_id = ?", (asset_id,)
                ).fetchone()
                content_hash = row["content_hash"] if row else ""
            gid = None
            if asset_id and asset_id not in splits and content_hash:
                gid = hash_group.get(str(content_hash).lower())
            item["group_id"] = gid
            item["content_hash"] = content_hash
            item["existing_category_ids"] = _asset_categories(conn, asset_id) if asset_id else []
            if gid:
                grouped.setdefault(gid, []).append(item)
        for gid, members in grouped.items():
            member_ids = [m.get("asset_id") for m in members]
            proposal_ids = [m.get("proposal_id") for m in members]
            cats = {tuple(m.get("existing_category_ids") or []) for m in members}
            disagrees = len(cats) > 1
            for member in members:
                member["group_member_ids"] = member_ids
                member["group_proposal_ids"] = proposal_ids
                member["group_size"] = len(members)
                member["group_disagrees"] = disagrees
        for item in items:
            if not item.get("group_id"):
                item["group_member_ids"] = [item.get("asset_id")]
                item["group_proposal_ids"] = [item.get("proposal_id")]
                item["group_size"] = 1
                item["group_disagrees"] = False
        return items
    finally:
        conn.close()


def collapse_items_to_groups(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse annotated proposals into Organize cards (group or single)."""
    cards: list[dict[str, Any]] = []
    seen_groups: set[str] = set()
    by_group: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        gid = item.get("group_id")
        if gid and int(item.get("group_size") or 1) > 1:
            by_group.setdefault(gid, []).append(item)
    for item in items:
        gid = item.get("group_id")
        if gid and int(item.get("group_size") or 1) > 1:
            if gid in seen_groups:
                continue
            seen_groups.add(gid)
            members = by_group.get(gid) or [item]
            representative = members[0]
            cards.append(
                {
                    **representative,
                    "kind": "group",
                    "group_id": gid,
                    "group_size": len(members),
                    "group_label": f"{len(members)} variants",
                    "members": members,
                    "group_member_ids": [m.get("asset_id") for m in members],
                    "group_proposal_ids": [m.get("proposal_id") for m in members],
                    "group_disagrees": any(m.get("group_disagrees") for m in members),
                    "requires_edit": any(m.get("group_disagrees") for m in members),
                }
            )
        else:
            cards.append({**item, "kind": "single", "members": [item]})
    return cards


def list_grouped_proposals(
    listed: dict[str, Any],
    *,
    limit: int,
    offset: int,
    db_path: Path | None = None,
) -> dict[str, Any]:
    items = annotate_proposal_groups(list(listed.get("items") or []), db_path=db_path)
    cards = collapse_items_to_groups(items)
    total = len(cards)
    page = cards[offset : offset + limit]
    return {
        **listed,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": page,
        "grouped": True,
        "writes_disk": False,
    }


def _group_members(
    group_id: str,
    *,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    listed = proposals.list_proposals(
        status=None,
        limit=200,
        offset=0,
        db_path=db_path,
    )
    # list_proposals caps at 200; load all reviewable rows for this group.
    conn = db.connect(db_path)
    try:
        hash_group = _hash_to_group(conn)
        splits = _all_splits(conn)
        hashes = [h for h, gid in hash_group.items() if gid == group_id]
        if not hashes:
            raise OrganizeGroupError(f"Unknown variant group: {group_id}")
        placeholders = ",".join("?" for _ in hashes)
        rows = conn.execute(
            f"""
            SELECT p.*
            FROM proposals p
            JOIN assets a ON a.asset_id = p.asset_id
            WHERE LOWER(a.content_hash) IN ({placeholders})
              AND p.status IN (?, ?, ?)
            """,
            [*hashes, proposals.STATUS_PENDING, proposals.STATUS_UNCERTAIN, proposals.STATUS_DEFERRED],
        ).fetchall()
        members = []
        for row in rows:
            payload = proposals._row_to_proposal(conn, row)
            if payload.get("asset_id") in splits:
                continue
            members.append(payload)
        annotate_proposal_groups(members, db_path=db_path)
        return members
    finally:
        conn.close()
        del listed


def decide_group(
    group_id: str,
    *,
    action: str,
    proposed_category_ids: list[str] | None = None,
    proposed_filename: str | None = None,
    reviewer_note: str | None = None,
    edited: bool = False,
    apply_now: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Approve/edit/reject/defer a whole Organize variant group."""
    action = (action or "").strip().lower()
    if action not in {"approve", "reject", "defer", "edit"}:
        raise OrganizeGroupError("action must be approve, reject, defer, or edit.")
    members = _group_members(group_id, db_path=db_path)
    if len(members) < 1:
        raise OrganizeGroupError("No pending proposals in this group.")

    disagrees = any(m.get("group_disagrees") for m in members)
    conn = db.connect(db_path)
    try:
        already_edited = edited or _group_was_edited(conn, group_id)
    finally:
        conn.close()
    if action == "edit":
        conn = db.connect(db_path)
        try:
            _mark_group_edited(conn, group_id)
            conn.commit()
        finally:
            conn.close()
        already_edited = True
    if action == "approve" and disagrees and not already_edited:
        raise OrganizeGroupError(
            "Group members disagree on folders — edit before approve."
        )

    shared_cats = proposed_category_ids
    if shared_cats is None:
        shared_cats = list(members[0].get("proposed_category_ids") or [])

    shared_name = proposed_filename or members[0].get("proposed_filename") or "logo.png"
    names = unique_member_names(members, shared_stem=shared_name)

    updated: list[dict[str, Any]] = []
    for member in members:
        payload = proposals.update_proposal(
            member["proposal_id"],
            proposed_filename=names[member["proposal_id"]],
            proposed_category_ids=shared_cats,
            reviewer_note=reviewer_note,
            db_path=db_path,
        )
        updated.append(payload)

    decide_action = "approve" if action in {"approve", "edit"} else action
    results = []
    for member in updated:
        results.append(
            proposals.decide_proposal(
                member["proposal_id"],
                action=decide_action,
                reviewer_note=reviewer_note,
                allow_collision=False,
                db_path=db_path,
            )
        )

    apply_result = None
    operation_id = None
    if apply_now and decide_action == "approve":
        ids = [m["proposal_id"] for m in updated]
        apply_result = apply_mod.run_apply_job(
            proposal_ids=ids,
            confirm_large=True,
            db_path=db_path,
        )
        operation_id = apply_result.get("operation_id")
        if operation_id:
            conn = db.connect(db_path)
            try:
                row = conn.execute(
                    "SELECT meta_json FROM operations WHERE operation_id = ?",
                    (operation_id,),
                ).fetchone()
                meta = {}
                if row and row["meta_json"]:
                    try:
                        meta = json.loads(row["meta_json"])
                    except json.JSONDecodeError:
                        meta = {}
                meta["variant_group_id"] = group_id
                operations.update_operation(conn, operation_id, meta=meta)
                conn.commit()
            finally:
                conn.close()

    return {
        "ok": all(r.get("ok") for r in results) and (
            apply_result is None or bool(apply_result.get("ok"))
        ),
        "group_id": group_id,
        "action": action,
        "members": len(members),
        "member_count": len(members),
        "names": names,
        "decisions": results,
        "apply": apply_result,
        "operation_id": operation_id,
        "writes_disk": bool(apply_now and decide_action == "approve"),
        "learned_examples": len(members) if decide_action in {"approve", "reject"} else 0,
    }


def rollback_group_operation(operation_id: str, db_path: Path | None = None) -> dict[str, Any]:
    return operations.rollback_operation(operation_id, db_path=db_path)
