"""
FILE GUIDE — logo_management/service.py
=======================================
Query helpers for Logo Management Overview / Browse (SIM-354 Phase 1),
Folder Manager memberships (SIM-395), Naming Rules preview (SIM-396),
Organize Logos proposal review (SIM-398), and exact duplicate review (SIM-405).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.logo_management import (
    apply as apply_mod,
    config,
    db,
    duplicates,
    import_workflow,
    naming_rules,
    operations,
    organize_groups,
    proposal_generation,
    proposals,
)
from backend.logo_management.scanner import (
    get_scan_state,
    request_cancel,
    start_scan_background,
)


def _organize_assist_status() -> dict[str, Any]:
    """SIM-537 / SIM-542: CLIP/OCR + optional LLM refine capability snapshot."""
    try:
        from backend.logo_management import suggest_assist

        return suggest_assist.capability_status()
    except Exception as exc:  # noqa: BLE001
        return {
            "numpy": False,
            "ocr": False,
            "clip_runtime": False,
            "index_loaded": False,
            "llm_refine_default": False,
            "llm_refine_enabled": False,
            "llm_api_key_configured": False,
            "llm_refine_available": False,
            "error": str(exc),
        }


def start_scan(*, include_new_library: bool = True) -> dict:
    return start_scan_background(include_new_library=include_new_library)


def get_scan_status() -> dict:
    return get_scan_state()


def cancel_scan() -> dict:
    ok = request_cancel()
    return {"ok": ok, "scan": get_scan_state()}


def _memberships_for_asset(conn, asset_id: str) -> list[dict]:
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


def _row_to_asset(row, *, conn=None, include_memberships: bool = True) -> dict:
    out = {
        "asset_id": row["asset_id"],
        "repository": row["repository"],
        "path": row["current_path"],
        "filename": row["current_filename"],
        "extension": row["extension"],
        "original_path": row["original_path"],
        "original_filename": row["original_filename"],
        "content_hash": row["content_hash"],
        "size_bytes": row["size_bytes"],
        "mtime": row["mtime"],
        "width": row["width"],
        "height": row["height"],
        "has_alpha": bool(row["has_alpha"]) if row["has_alpha"] is not None else None,
        "format": row["format"],
        "status": row["status"],
        "folder_tag": row["folder_tag"],
        "error": row["error"],
        "indexed_at": row["indexed_at"],
        "updated_at": row["updated_at"],
        "has_thumbnail": bool(
            row["content_hash"] and (config.THUMB_DIR / f"{row['content_hash']}.png").is_file()
        ),
    }
    if include_memberships and conn is not None:
        out["categories"] = _memberships_for_asset(conn, row["asset_id"])
    elif include_memberships:
        out["categories"] = []
    return out


def _staging_counts(
    *,
    proposal_counts: dict[str, Any],
    duplicate_stats: dict[str, Any],
    db_path: Path | None = None,
) -> dict[str, Any]:
    """SIM-541: Overview staging badges — convert / organize / unreviewed dupes."""
    convert_stats = config.count_pending_convert_files(db_path=db_path)
    pending_organize = int(proposal_counts.get("pending_review") or 0)
    unreviewed_exact = int(duplicate_stats.get("duplicate_groups_unreviewed") or 0)
    unreviewed_soft = int(duplicate_stats.get("soft_match_groups_unreviewed") or 0)
    unreviewed_variants = int(duplicate_stats.get("variant_groups_unreviewed") or 0)
    unreviewed_duplicates = unreviewed_exact + unreviewed_soft + unreviewed_variants
    try:
        from backend.logo_management import convert_png

        watch = convert_png.get_watch_service().status()
        watch_pending = int(watch.get("pending") or 0) if watch.get("running") else 0
    except Exception:  # noqa: BLE001
        watch = None
        watch_pending = 0
    pending_convert = int(convert_stats.get("pending_convert") or 0)
    if watch_pending > pending_convert:
        pending_convert = watch_pending
    return {
        "pending_convert": pending_convert,
        "pending_organize": pending_organize,
        "unreviewed_duplicates": unreviewed_duplicates,
        "unreviewed_exact": unreviewed_exact,
        "unreviewed_soft": unreviewed_soft,
        "unreviewed_variants": unreviewed_variants,
        "convert_queue_path": convert_stats.get("convert_queue_path"),
        "convert_queue_exists": convert_stats.get("convert_queue_exists"),
        "convert_watch_pending": watch_pending,
        "convert_watch_running": bool(watch.get("running")) if isinstance(watch, dict) else False,
    }


def get_overview(db_path: Path | None = None) -> dict:
    # Apply any saved Settings so library root / convert defaults stay in sync.
    settings = config.load_settings(db_path)
    conn = db.connect(db_path)
    try:
        total = conn.execute("SELECT COUNT(*) AS c FROM assets").fetchone()["c"]
        by_status = {
            row["status"]: row["c"]
            for row in conn.execute(
                "SELECT status, COUNT(*) AS c FROM assets GROUP BY status ORDER BY status"
            )
        }
        by_repo = {
            row["repository"]: row["c"]
            for row in conn.execute(
                "SELECT repository, COUNT(*) AS c FROM assets GROUP BY repository"
            )
        }
        by_folder = [
            {"folder_tag": row["folder_tag"], "count": row["c"]}
            for row in conn.execute(
                "SELECT folder_tag, COUNT(*) AS c FROM assets "
                "GROUP BY folder_tag ORDER BY c DESC LIMIT 20"
            )
        ]
        last_run = conn.execute(
            "SELECT id, started_at, finished_at, status, files_seen, files_upserted, "
            "files_skipped, files_errored, message, roots_scanned "
            "FROM scan_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        proposal_counts = proposals.proposal_counts(db_path)
        duplicate_stats = duplicates.duplicate_counts(db_path)
        import_stats = import_workflow.import_overview_stats(db_path)
        from backend.logo_management import embed_index

        variant_index = embed_index.index_status(db_path=db_path)
        staging = _staging_counts(
            proposal_counts=proposal_counts,
            duplicate_stats=duplicate_stats,
            db_path=db_path,
        )
        return {
            "total_assets": total,
            "by_status": by_status,
            "by_repository": by_repo,
            "top_folders": by_folder,
            "proposals": proposal_counts,
            "pending_review": proposal_counts.get("pending_review", 0),
            "ready_to_apply": proposal_counts.get(proposals.STATUS_READY, 0),
            "duplicates": duplicate_stats,
            "duplicate_groups": duplicate_stats.get("duplicate_groups", 0),
            "duplicate_groups_unreviewed": duplicate_stats.get("duplicate_groups_unreviewed", 0),
            "filename_collision_groups": duplicate_stats.get("filename_collision_groups", 0),
            "variant_groups": duplicate_stats.get("variant_groups", 0),
            "variant_groups_unreviewed": duplicate_stats.get("variant_groups_unreviewed", 0),
            "variant_index": variant_index,
            "import": import_stats,
            "pending_imports": import_stats.get("pending_imports", 0),
            "recently_imported": import_stats.get("recently_imported", 0),
            "import_job": import_workflow.get_import_job_state(),
            "proposal_job": proposal_generation.get_proposal_job_state(),
            "organize_assist": _organize_assist_status(),
            "apply_job": apply_mod.get_apply_job_state(),
            "operations_running": operations.get_running_indicator(db_path),
            "recent_operations": operations.recent_activity(limit=6, db_path=db_path),
            "last_scan_at": db.get_meta(conn, "last_scan_at"),
            "last_scan_status": db.get_meta(conn, "last_scan_status"),
            "last_proposal_run_at": db.get_meta(conn, "last_proposal_run_at"),
            "last_proposal_run_status": db.get_meta(conn, "last_proposal_run_status"),
            "last_apply_at": db.get_meta(conn, "last_apply_at"),
            "last_apply_status": db.get_meta(conn, "last_apply_status"),
            "last_import_at": import_stats.get("last_import_at"),
            "last_import_status": import_stats.get("last_import_status"),
            "last_run": dict(last_run) if last_run else None,
            "scan": get_scan_state(),
            "game_logos_dir": str(config.game_logos_dir()),
            "new_library_root": settings.get("new_library_root") or str(config.NEW_LIBRARY_ROOT),
            "new_library_available": bool(
                settings.get("new_library_available", config.new_library_available())
            ),
            "settings": settings,
            "staging": staging,
            "pending_convert": staging["pending_convert"],
            "pending_organize": staging["pending_organize"],
            "unreviewed_duplicates": staging["unreviewed_duplicates"],
            "scan_incremental": True,
            "scan_behavior": (
                "Incremental: unchanged path/size/mtime files are skipped; "
                "only new or modified files are re-hashed."
            ),
            "sections": [
                {"id": "overview", "label": "Overview", "ready": True},
                {"id": "browse", "label": "Browse Logos", "ready": True},
                {"id": "organize", "label": "Organize Logos", "ready": True, "phase": 2},
                {"id": "folders", "label": "Folder Manager", "ready": True, "phase": 2},
                {"id": "import", "label": "Import Logos", "ready": True, "phase": 3},
                {"id": "duplicates", "label": "Duplicates", "ready": True, "phase": 4},
                {"id": "operations", "label": "Operations", "ready": True, "phase": 3},
                {"id": "settings", "label": "Settings", "ready": True, "phase": "B"},
            ],
        }
    finally:
        conn.close()


def get_lm_settings(db_path: Path | None = None) -> dict[str, Any]:
    """SIM-541: library root + convert defaults (env bootstrap, DB override)."""
    settings = config.load_settings(db_path)
    convert_stats = config.count_pending_convert_files(db_path=db_path)
    return {
        "ok": True,
        "settings": settings,
        "staging_preview": {
            "pending_convert": convert_stats.get("pending_convert", 0),
            "convert_queue_path": convert_stats.get("convert_queue_path"),
            "convert_queue_exists": convert_stats.get("convert_queue_exists"),
        },
        "note": (
            "Library root and convert defaults persist in the Logo Management metadata DB. "
            "Env OOTP_LOGO_LIBRARY_ROOT / LOGO_LIBRARY_ROOT remains the bootstrap default "
            "when nothing is saved."
        ),
    }


def update_lm_settings(
    payload: dict[str, Any] | None = None, db_path: Path | None = None
) -> dict[str, Any]:
    """SIM-541 / SIM-542: save Settings without requiring an env edit."""
    body = payload or {}
    # Allow flat or nested {settings: {...}} payloads from the UI.
    if isinstance(body.get("settings"), dict) and (
        "new_library_root" in body["settings"]
        or "convert" in body["settings"]
        or "llm_refine" in body["settings"]
    ):
        body = body["settings"]
    settings = config.save_settings(body, db_path=db_path)
    return get_lm_settings(db_path)


def reset_lm_settings(db_path: Path | None = None) -> dict[str, Any]:
    """SIM-541: clear saved Settings → env defaults."""
    config.reset_settings(db_path=db_path)
    return get_lm_settings(db_path)


def search_assets(
    *,
    q: str | None = None,
    status: str | None = None,
    repository: str | None = None,
    folder_tag: str | None = None,
    category_id: str | None = None,
    limit: int = 48,
    offset: int = 0,
    db_path: Path | None = None,
) -> dict:
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    clauses: list[str] = []
    params: list = []

    if q:
        clauses.append(
            "(a.current_filename LIKE ? OR a.current_path LIKE ? OR a.folder_tag LIKE ?)"
        )
        like = f"%{q}%"
        params.extend([like, like, like])
    if status:
        clauses.append("a.status = ?")
        params.append(status)
    if repository:
        clauses.append("a.repository = ?")
        params.append(repository)
    if folder_tag:
        clauses.append("a.folder_tag = ?")
        params.append(folder_tag)
    if category_id:
        clauses.append(
            "EXISTS (SELECT 1 FROM asset_categories ac "
            "WHERE ac.asset_id = a.asset_id AND ac.category_id = ?)"
        )
        params.append(category_id)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    conn = db.connect(db_path)
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM assets a {where}", params
        ).fetchone()["c"]
        rows = conn.execute(
            f"""
            SELECT a.* FROM assets a {where}
            ORDER BY a.current_filename COLLATE NOCASE
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [_row_to_asset(row, conn=conn) for row in rows],
        }
    finally:
        conn.close()


def get_asset(asset_id: str, db_path: Path | None = None) -> dict | None:
    conn = db.connect(db_path)
    try:
        row = conn.execute("SELECT * FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
        if not row:
            return None
        asset = _row_to_asset(row, conn=conn)
        by_family: dict[str, list] = {}
        for cat in asset.get("categories") or []:
            by_family.setdefault(cat["family"], []).append(cat)
        asset["overlaps_by_family"] = {
            fam: items for fam, items in by_family.items() if len(items) > 1
        }
        return asset
    finally:
        conn.close()


def thumb_path_for_asset(asset_id: str, db_path: Path | None = None) -> Path | None:
    conn = db.connect(db_path)
    try:
        row = conn.execute(
            "SELECT content_hash FROM assets WHERE asset_id = ?", (asset_id,)
        ).fetchone()
        if not row or not row["content_hash"]:
            return None
        path = config.THUMB_DIR / f"{row['content_hash']}.png"
        return path if path.is_file() else None
    finally:
        conn.close()


def get_naming_rules(db_path: Path | None = None) -> dict[str, Any]:
    return naming_rules.rules_public_view(naming_rules.load_rules(db_path))


def update_naming_rules(payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    saved = naming_rules.save_rules(payload.get("rules") or payload, db_path=db_path)
    return naming_rules.rules_public_view(saved)


def reset_naming_rules(db_path: Path | None = None) -> dict[str, Any]:
    return naming_rules.rules_public_view(naming_rules.reset_rules(db_path))


def preview_naming(
    *,
    filename: str | None = None,
    asset_id: str | None = None,
    tokens: dict[str, str] | None = None,
    colors: list[str] | None = None,
    variant: str | None = None,
    rules: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    return naming_rules.preview_filename(
        filename=filename,
        asset_id=asset_id,
        tokens=tokens,
        colors=colors,
        variant=variant,
        rules=rules,
        db_path=db_path,
    )


def list_proposals(**kwargs) -> dict[str, Any]:
    return proposals.list_proposals(**kwargs)


def get_proposal(proposal_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    return proposals.get_proposal(proposal_id, db_path=db_path)


def update_proposal(proposal_id: str, payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    return proposals.update_proposal(
        proposal_id,
        proposed_filename=payload.get("proposed_filename"),
        proposed_category_ids=payload.get("proposed_category_ids"),
        reviewer_note=payload.get("reviewer_note"),
        uncertain=payload.get("uncertain"),
        db_path=db_path,
    )


def decide_proposal(proposal_id: str, payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    return proposals.decide_proposal(
        proposal_id,
        action=payload.get("action") or "",
        reviewer_note=payload.get("reviewer_note"),
        allow_collision=bool(payload.get("allow_collision")),
        db_path=db_path,
    )


def batch_decide_proposals(payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    return proposals.batch_decide(
        proposal_ids=payload.get("proposal_ids") or [],
        action=payload.get("action") or "",
        reviewer_note=payload.get("reviewer_note"),
        db_path=db_path,
    )


def get_organize_group(group_id: str, db_path: Path | None = None) -> dict[str, Any]:
    return organize_groups.get_group_card(group_id, db_path=db_path)


def edit_organize_group(group_id: str, payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    return organize_groups.edit_group(
        group_id,
        proposed_filename=payload.get("proposed_filename"),
        proposed_category_ids=payload.get("proposed_category_ids"),
        reviewer_note=payload.get("reviewer_note"),
        db_path=db_path,
    )


def decide_organize_group(group_id: str, payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    return organize_groups.decide_group(
        group_id,
        action=payload.get("action") or "",
        proposed_filename=payload.get("proposed_filename"),
        proposed_category_ids=payload.get("proposed_category_ids"),
        reviewer_note=payload.get("reviewer_note"),
        apply_now=payload.get("apply_now", True),
        db_path=db_path,
    )


def split_organize_group(group_id: str, payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    return organize_groups.split_member(
        group_id,
        asset_id=payload.get("asset_id"),
        proposal_id=payload.get("proposal_id"),
        db_path=db_path,
    )


def seed_organize_proposals(payload: dict[str, Any] | None = None, db_path: Path | None = None) -> dict[str, Any]:
    body = payload or {}
    return proposals.seed_proposals_from_naming_rules(
        repository=body.get("repository", "new"),
        asset_status=body.get("asset_status", "New"),
        limit=int(body.get("limit") or 500),
        db_path=db_path,
    )


def proposal_overview_counts(db_path: Path | None = None) -> dict[str, int]:
    return proposals.proposal_counts(db_path)


def start_proposal_generation(
    *,
    status: str = "New",
    repository: str | None = None,
    include_protected: bool = False,
    visual_assist: bool = True,
    llm_refine: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    return proposal_generation.start_proposal_generation_background(
        status=status,
        repository=repository,
        include_protected=include_protected,
        visual_assist=visual_assist,
        llm_refine=llm_refine,
        db_path=db_path,
    )


def get_llm_refine_settings(db_path: Path | None = None) -> dict[str, Any]:
    """SIM-542: feature flag + key availability (default OFF)."""
    from backend.logo_management import suggestion_store

    return suggestion_store.llm_refine_settings(db_path=db_path)


def set_llm_refine_enabled(enabled: bool, db_path: Path | None = None) -> dict[str, Any]:
    """SIM-542: persist Settings override for LLM refine feature flag."""
    from backend.logo_management import suggestion_store

    return suggestion_store.set_llm_refine_enabled(bool(enabled), db_path=db_path)


def get_suggestion_decision(
    *,
    content_hash: str | None = None,
    asset_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    from backend.logo_management import suggestion_store

    return suggestion_store.get(
        content_hash=content_hash,
        asset_id=asset_id,
        db_path=db_path,
    )


def get_proposal_generation_status() -> dict[str, Any]:
    return proposal_generation.get_proposal_job_state()


def cancel_proposal_generation() -> dict[str, Any]:
    ok = proposal_generation.request_cancel_proposals()
    return {"ok": ok, "job": proposal_generation.get_proposal_job_state()}


def preview_apply(payload: dict[str, Any] | None = None, db_path: Path | None = None) -> dict[str, Any]:
    body = payload or {}
    ids = body.get("proposal_ids")
    return apply_mod.preview_apply(
        proposal_ids=list(ids) if ids else None,
        db_path=db_path,
    )


def start_apply(payload: dict[str, Any] | None = None, db_path: Path | None = None) -> dict[str, Any]:
    body = payload or {}
    ids = body.get("proposal_ids")
    return apply_mod.start_apply_background(
        proposal_ids=list(ids) if ids else None,
        confirm_large=bool(body.get("confirm_large")),
        resume_operation_id=body.get("resume_operation_id"),
        db_path=db_path,
    )


def get_apply_status() -> dict[str, Any]:
    return {"job": apply_mod.get_apply_job_state(), "writes_disk": True}


def cancel_apply() -> dict[str, Any]:
    ok = apply_mod.request_cancel_apply()
    job = apply_mod.get_apply_job_state()
    # Prefer SIM-406 operation control when an operation id is known.
    if job.get("operation_id"):
        try:
            operations.request_cancel(job["operation_id"])
        except Exception:  # noqa: BLE001
            pass
    return {"ok": ok, "job": apply_mod.get_apply_job_state()}


def pause_apply() -> dict[str, Any]:
    job = apply_mod.get_apply_job_state()
    operation_id = job.get("operation_id")
    if not operation_id:
        return {"ok": False, "error": "No running apply operation.", "job": job}
    result = operations.request_pause(operation_id)
    return {"ok": True, "operation": result, "job": apply_mod.get_apply_job_state()}


def resume_apply_job() -> dict[str, Any]:
    job = apply_mod.get_apply_job_state()
    operation_id = job.get("operation_id")
    if operation_id:
        result = operations.request_resume(operation_id)
        return {"ok": True, "operation": result, "job": apply_mod.get_apply_job_state()}
    return {"ok": False, "error": "No apply operation to resume.", "job": job}


# --- SIM-406 Operations ---


def list_operations(**kwargs) -> dict[str, Any]:
    return operations.list_operations(**kwargs)


def get_operation(operation_id: str, **kwargs) -> dict[str, Any] | None:
    return operations.get_operation(operation_id, **kwargs)


def pause_operation(operation_id: str, db_path=None) -> dict[str, Any]:
    return operations.request_pause(operation_id, db_path=db_path)


def resume_operation(operation_id: str, db_path=None) -> dict[str, Any]:
    return operations.request_resume(operation_id, db_path=db_path)


def cancel_operation(operation_id: str, db_path=None) -> dict[str, Any]:
    return operations.request_cancel(operation_id, db_path=db_path)


def retry_operation(operation_id: str, db_path=None) -> dict[str, Any]:
    return operations.retry_failed_items(operation_id, db_path=db_path)


def reconcile_operation(operation_id: str, db_path=None) -> dict[str, Any]:
    return operations.reconcile_operation(operation_id, db_path=db_path)


def preview_rollback(operation_id: str, db_path=None) -> dict[str, Any]:
    return operations.preview_rollback(operation_id, db_path=db_path)


def rollback_operation(operation_id: str, db_path=None) -> dict[str, Any]:
    return operations.rollback_operation(operation_id, db_path=db_path)


def export_operation_log(operation_id: str, *, fmt: str = "json", db_path=None) -> dict[str, Any]:
    return operations.export_operation_log(operation_id, fmt=fmt, db_path=db_path)


def operations_running_indicator(db_path=None) -> dict[str, Any]:
    return operations.get_running_indicator(db_path=db_path)


def list_duplicate_groups(**kwargs) -> dict[str, Any]:
    return duplicates.list_duplicate_groups(**kwargs)


def get_duplicate_group(content_hash: str, db_path: Path | None = None) -> dict[str, Any] | None:
    return duplicates.get_duplicate_group(content_hash, db_path=db_path)


def set_duplicate_canonical(
    content_hash: str, payload: dict[str, Any], db_path: Path | None = None
) -> dict[str, Any]:
    return duplicates.set_canonical(
        content_hash,
        canonical_asset_id=payload.get("canonical_asset_id") or "",
        mark_others=payload.get("mark_others") or duplicates.MARK_DUPLICATE,
        note=payload.get("note"),
        db_path=db_path,
    )


def clear_duplicate_decision(content_hash: str, db_path: Path | None = None) -> dict[str, Any]:
    return duplicates.clear_decision(content_hash, db_path=db_path)


def delete_duplicate_assets(
    content_hash: str, payload: dict[str, Any], db_path: Path | None = None
) -> dict[str, Any]:
    return duplicates.delete_duplicate_assets(
        content_hash,
        asset_ids=list(payload.get("asset_ids") or []),
        confirm=bool(payload.get("confirm")),
        keep_canonical=payload.get("keep_canonical", True),
        db_path=db_path,
    )


def list_soft_match_groups(**kwargs) -> dict[str, Any]:
    return duplicates.list_soft_match_groups(**kwargs)


def get_soft_match_group(group_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    return duplicates.get_soft_match_group(group_id, db_path=db_path)


def set_soft_match_canonical(
    group_id: str, payload: dict[str, Any], db_path: Path | None = None
) -> dict[str, Any]:
    return duplicates.set_soft_canonical(
        group_id,
        canonical_asset_id=payload.get("canonical_asset_id") or "",
        mark_others=payload.get("mark_others") or duplicates.MARK_DUPLICATE,
        note=payload.get("note"),
        db_path=db_path,
    )


def clear_soft_match_decision(group_id: str, db_path: Path | None = None) -> dict[str, Any]:
    return duplicates.clear_soft_decision(group_id, db_path=db_path)


def delete_soft_match_assets(
    group_id: str, payload: dict[str, Any], db_path: Path | None = None
) -> dict[str, Any]:
    return duplicates.delete_soft_duplicate_assets(
        group_id,
        asset_ids=list(payload.get("asset_ids") or []),
        confirm=bool(payload.get("confirm")),
        keep_canonical=payload.get("keep_canonical", True),
        db_path=db_path,
    )


def list_variant_groups(**kwargs) -> dict[str, Any]:
    return duplicates.list_variant_groups(**kwargs)


def get_variant_group(group_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    return duplicates.get_variant_group(group_id, db_path=db_path)


def set_variant_canonical(
    group_id: str, payload: dict[str, Any], db_path: Path | None = None
) -> dict[str, Any]:
    return duplicates.set_variant_canonical(
        group_id,
        canonical_asset_id=payload.get("canonical_asset_id") or "",
        mark_others=payload.get("mark_others") or duplicates.MARK_DUPLICATE,
        note=payload.get("note"),
        db_path=db_path,
    )


def clear_variant_decision(group_id: str, db_path: Path | None = None) -> dict[str, Any]:
    return duplicates.clear_variant_decision(group_id, db_path=db_path)


def delete_variant_assets(
    group_id: str, payload: dict[str, Any], db_path: Path | None = None
) -> dict[str, Any]:
    return duplicates.delete_variant_assets(
        group_id,
        asset_ids=list(payload.get("asset_ids") or []),
        confirm=bool(payload.get("confirm")),
        keep_canonical=payload.get("keep_canonical", True),
        db_path=db_path,
    )


def variant_index_status(db_path: Path | None = None) -> dict[str, Any]:
    from backend.logo_management import embed_index

    return embed_index.index_status(db_path=db_path)


def start_variant_index_build(payload: dict[str, Any] | None = None, db_path=None) -> dict[str, Any]:
    from backend.logo_management import embed_index

    body = payload or {}
    threshold = body.get("threshold")
    return embed_index.start_index_build(
        threshold=float(threshold) if threshold is not None else None,
        download_clip=bool(body.get("download_clip", True)),
        max_embed=int(body.get("max_embed") or embed_index.DEFAULT_MAX_EMBED),
        force_reembed=bool(body.get("force_reembed")),
        db_path=db_path,
    )


def run_variant_index_build(payload: dict[str, Any] | None = None, db_path=None) -> dict[str, Any]:
    """Synchronous build (tests / small libraries)."""
    from backend.logo_management import embed_index

    body = payload or {}
    threshold = body.get("threshold")
    return embed_index.run_index_build(
        threshold=float(threshold) if threshold is not None else None,
        download_clip=bool(body.get("download_clip", False)),
        max_embed=int(body.get("max_embed") or embed_index.DEFAULT_MAX_EMBED),
        force_reembed=bool(body.get("force_reembed")),
        db_path=db_path,
    )


def cancel_variant_index_build() -> dict[str, Any]:
    from backend.logo_management import embed_index

    ok = embed_index.request_cancel_index()
    return {"ok": ok, "job": embed_index.get_index_job_state()}


def folder_index_status() -> dict[str, Any]:
    from backend.logo_management import folder_embed_index

    return folder_embed_index.folder_index_status()


def start_folder_index_build(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    from backend.logo_management import folder_embed_index

    body = payload or {}
    return folder_embed_index.start_folder_index_build(
        download_clip=bool(body.get("download_clip", False)),
        incremental=bool(body.get("incremental", True)),
        force_reembed=bool(body.get("force_reembed", False)),
    )


def run_folder_index_build(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    from backend.logo_management import folder_embed_index

    body = payload or {}
    return folder_embed_index.run_folder_index_build(
        download_clip=bool(body.get("download_clip", False)),
        incremental=bool(body.get("incremental", True)),
        force_reembed=bool(body.get("force_reembed", False)),
    )


def cancel_folder_index_build() -> dict[str, Any]:
    from backend.logo_management import folder_embed_index

    ok = folder_embed_index.request_cancel_folder_index()
    return {"ok": ok, "job": folder_embed_index.get_folder_index_job_state()}


def library_thumb_path(content_hash: str):
    from backend.logo_management import folder_embed_index

    return folder_embed_index.ensure_library_thumb(content_hash)


def duplicate_overview_counts(db_path: Path | None = None) -> dict[str, int]:
    return duplicates.duplicate_counts(db_path)


def seed_categories_from_library(
    payload: dict[str, Any] | None = None, db_path: Path | None = None
) -> dict[str, Any]:
    from backend.logo_management import categories as categories_mod

    body = payload or {}
    root = body.get("library_root")
    return categories_mod.seed_categories_from_library_tree(
        library_root=Path(root) if root else None,
        force=bool(body.get("force")),
        db_path=db_path,
    )


def convert_to_png(
    payload: dict[str, Any] | None = None, db_path: Path | None = None
) -> dict[str, Any]:
    from backend.logo_management import convert_png

    body = payload or {}
    # Default keep originals — never coerce missing key to True.
    delete_original = bool(body.get("delete_original") or False)
    output_dir = body.get("output_dir")
    return convert_png.convert_paths(
        list(body.get("paths") or []),
        remove_background=bool(body.get("remove_background")),
        delete_original=delete_original,
        output_dir=output_dir,
        db_path=db_path,
    )


def convert_png_capabilities(db_path: Path | None = None) -> dict[str, Any]:
    from backend.logo_management import convert_png

    return convert_png.convert_png_capabilities(db_path=db_path)


def start_convert_watch(
    payload: dict[str, Any] | None = None, db_path: Path | None = None
) -> dict[str, Any]:
    from backend.logo_management import convert_png

    body = payload or {}
    watch_path = body.get("watch_path") or body.get("path")
    return convert_png.get_watch_service().start(
        watch_path,
        output_dir=body.get("output_dir"),
        remove_background=bool(body.get("remove_background")),
        delete_original=bool(body.get("delete_original") or False),
        scan_existing=body.get("scan_existing", True),
        db_path=db_path,
    )


def stop_convert_watch() -> dict[str, Any]:
    from backend.logo_management import convert_png

    return convert_png.get_watch_service().stop()


def convert_watch_status() -> dict[str, Any]:
    from backend.logo_management import convert_png

    return {"ok": True, **convert_png.get_watch_service().status()}


def scan_convert_watch() -> dict[str, Any]:
    from backend.logo_management import convert_png

    return convert_png.get_watch_service().scan_existing_now()


# --- SIM-407 Import Logos ---


def start_import_scan(payload: dict[str, Any] | None = None, db_path: Path | None = None) -> dict[str, Any]:
    body = payload or {}
    return import_workflow.start_import_scan_background(
        sources=list(body.get("sources") or []),
        use_new_library=bool(body.get("use_new_library")),
        generate_proposals=body.get("generate_proposals", True),
        db_path=db_path,
    )


def run_import_scan_sync(payload: dict[str, Any] | None = None, db_path: Path | None = None) -> dict[str, Any]:
    """Synchronous import scan (tests / small batches)."""
    body = payload or {}
    return import_workflow.run_import_scan(
        sources=list(body.get("sources") or []),
        use_new_library=bool(body.get("use_new_library")),
        generate_proposals=body.get("generate_proposals", True),
        db_path=db_path,
    )


def get_import_status() -> dict[str, Any]:
    return {
        "job": import_workflow.get_import_job_state(),
        "assigns_entities": False,
        "writes_disk": False,
    }


def cancel_import() -> dict[str, Any]:
    ok = import_workflow.request_cancel_import()
    return {"ok": ok, "job": import_workflow.get_import_job_state()}


def get_import_session(session_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    return import_workflow.get_session(session_id, db_path=db_path)


def list_import_sessions(**kwargs) -> dict[str, Any]:
    return import_workflow.list_sessions(**kwargs)


def preview_import(session_id: str, payload: dict[str, Any] | None = None, db_path: Path | None = None) -> dict[str, Any]:
    body = payload or {}
    ids = body.get("asset_ids")
    return import_workflow.preview_import_apply(
        session_id,
        asset_ids=list(ids) if ids else None,
        db_path=db_path,
    )


def start_import_apply(
    session_id: str, payload: dict[str, Any] | None = None, db_path: Path | None = None
) -> dict[str, Any]:
    body = payload or {}
    ids = body.get("asset_ids")
    return import_workflow.start_import_apply_background(
        session_id,
        confirm=bool(body.get("confirm")),
        asset_ids=list(ids) if ids else None,
        db_path=db_path,
    )


def run_import_apply_sync(
    session_id: str, payload: dict[str, Any] | None = None, db_path: Path | None = None
) -> dict[str, Any]:
    body = payload or {}
    ids = body.get("asset_ids")
    return import_workflow.run_import_apply(
        session_id,
        confirm=bool(body.get("confirm")),
        asset_ids=list(ids) if ids else None,
        db_path=db_path,
    )


def import_overview_counts(db_path: Path | None = None) -> dict[str, Any]:
    return import_workflow.import_overview_stats(db_path)
