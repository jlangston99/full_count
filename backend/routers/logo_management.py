"""
FILE GUIDE — Logo Management API (SIM-354 Phase 1–3)
====================================================
Overview, browse/search, thumbnails, scan; Folder Manager categories +
memberships (SIM-395); Naming Rules (SIM-396); Organize review queue (SIM-398);
exact duplicate review (SIM-405 — no auto-delete);
soft-match duplicate queue (SIM-539 — name/size/stem);
visual near-duplicates / variants (SIM-536 — CLIP embed index).

Example URLs:
  GET  /api/logo-management/overview
  GET  /api/logo-management/assets?q=&status=&repository=&category_id=&limit=&offset=
  GET  /api/logo-management/assets/{asset_id}
  GET  /api/logo-management/assets/{asset_id}/thumbnail
  GET  /api/logo-management/assets/{asset_id}/memberships
  PUT  /api/logo-management/assets/{asset_id}/memberships
  POST /api/logo-management/memberships/assign
  POST /api/logo-management/memberships/remove
  GET  /api/logo-management/categories
  POST /api/logo-management/categories
  GET  /api/logo-management/categories/{id}
  PATCH /api/logo-management/categories/{id}
  DELETE /api/logo-management/categories/{id}
  GET  /api/logo-management/categories/{id}/preview-delete
  GET  /api/logo-management/categories/{id}/assets
  POST /api/logo-management/categories/merge/preview
  POST /api/logo-management/categories/merge
  GET  /api/logo-management/proposals
  GET  /api/logo-management/proposals/groups/{group_id}
  PATCH /api/logo-management/proposals/groups/{group_id}
  POST /api/logo-management/proposals/groups/{group_id}/decide
  POST /api/logo-management/proposals/groups/{group_id}/split
  GET  /api/logo-management/proposals/{id}
  PATCH /api/logo-management/proposals/{id}
  POST /api/logo-management/proposals/{id}/decide
  POST /api/logo-management/proposals/batch-decide
  POST /api/logo-management/proposals/seed
  POST /api/logo-management/proposals/generate
  GET  /api/logo-management/proposals/generate
  POST /api/logo-management/proposals/generate/cancel
  GET  /api/logo-management/duplicates
  GET  /api/logo-management/duplicates/soft
  GET  /api/logo-management/duplicates/soft/{group_id}
  PUT  /api/logo-management/duplicates/soft/{group_id}/canonical
  DELETE /api/logo-management/duplicates/soft/{group_id}/decision
  POST /api/logo-management/duplicates/soft/{group_id}/delete
  GET  /api/logo-management/duplicates/variants
  GET  /api/logo-management/duplicates/variants/index
  POST /api/logo-management/duplicates/variants/index
  POST /api/logo-management/duplicates/variants/index/cancel
  GET  /api/logo-management/folder-index
  POST /api/logo-management/folder-index
  POST /api/logo-management/folder-index/cancel
  GET  /api/logo-management/library-thumb/{content_hash}
  GET  /api/logo-management/duplicates/variants/{group_id}
  PUT  /api/logo-management/duplicates/variants/{group_id}/canonical
  DELETE /api/logo-management/duplicates/variants/{group_id}/decision
  POST /api/logo-management/duplicates/variants/{group_id}/delete
  GET  /api/logo-management/duplicates/{content_hash}
  PUT  /api/logo-management/duplicates/{content_hash}/canonical
  DELETE /api/logo-management/duplicates/{content_hash}/decision
  POST /api/logo-management/duplicates/{content_hash}/delete
  GET  /api/logo-management/scan
  POST /api/logo-management/scan
  POST /api/logo-management/scan/cancel
  GET  /api/logo-management/naming-rules
  PUT  /api/logo-management/naming-rules
  POST /api/logo-management/naming-rules/reset
  POST /api/logo-management/naming-rules/preview
  GET  /api/logo-management/settings
  PUT  /api/logo-management/settings
  POST /api/logo-management/settings/reset
  GET  /api/logo-management/suggestions/decision
  GET  /api/logo-management/llm-refine
  POST /api/logo-management/categories/seed-from-library
  POST /api/logo-management/convert-png
  GET  /api/logo-management/convert-png
  GET  /api/logo-management/convert-png/watch
  POST /api/logo-management/convert-png/watch
  POST /api/logo-management/convert-png/watch/stop
  POST /api/logo-management/convert-png/watch/scan
  POST /api/logo-management/apply/preview
  GET  /api/logo-management/apply
  POST /api/logo-management/apply
  POST /api/logo-management/apply/cancel
  POST /api/logo-management/apply/pause
  POST /api/logo-management/apply/resume
  GET  /api/logo-management/operations
  GET  /api/logo-management/operations/running
  GET  /api/logo-management/operations/{id}
  POST /api/logo-management/operations/{id}/pause
  POST /api/logo-management/operations/{id}/resume
  POST /api/logo-management/operations/{id}/cancel
  POST /api/logo-management/operations/{id}/retry
  POST /api/logo-management/operations/{id}/reconcile
  GET  /api/logo-management/operations/{id}/rollback-preview
  POST /api/logo-management/operations/{id}/rollback
  GET  /api/logo-management/operations/{id}/export
  POST /api/logo-management/import/scan
  GET  /api/logo-management/import
  POST /api/logo-management/import/cancel
  GET  /api/logo-management/import/sessions
  GET  /api/logo-management/import/sessions/{id}
  POST /api/logo-management/import/sessions/{id}/preview
  POST /api/logo-management/import/sessions/{id}/apply
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from backend.logo_management import (
    categories,
    duplicates,
    import_workflow,
    operations,
    organize_groups,
    proposals,
    service,
)

router = APIRouter(prefix="/api/logo-management", tags=["logo-management"])


class NamingRulesUpdate(BaseModel):
    """Persist structured Naming Rules (docs/logos.md-compatible)."""

    rules: dict[str, Any] = Field(default_factory=dict)


class LmSettingsUpdate(BaseModel):
    """SIM-541 / SIM-542: library root, convert defaults, optional LLM refine flag."""

    new_library_root: str | None = None
    convert: dict[str, Any] | None = None
    llm_refine: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None


class NamingPreviewRequest(BaseModel):
    """Live filename preview — read-only; optional draft rules override saved config."""

    filename: str | None = None
    asset_id: str | None = None
    tokens: dict[str, str] | None = None
    colors: list[str] | None = None
    variant: str | None = None
    rules: dict[str, Any] | None = None


class CategoryCreate(BaseModel):
    name: str
    family: str
    parent_id: str | None = None


class CategoryUpdate(BaseModel):
    name: str | None = None
    parent_id: str | None = None
    clear_parent: bool = False


class MergeBody(BaseModel):
    source_id: str
    target_id: str


class MembershipsReplace(BaseModel):
    category_ids: list[str] = Field(default_factory=list)


class BulkMemberships(BaseModel):
    asset_ids: list[str]
    category_ids: list[str]


class ProposalUpdate(BaseModel):
    proposed_filename: str | None = None
    proposed_category_ids: list[str] | None = None
    reviewer_note: str | None = None
    uncertain: bool | None = None


class ProposalDecide(BaseModel):
    action: str  # approve | reject | defer
    reviewer_note: str | None = None


class ProposalBatchDecide(BaseModel):
    proposal_ids: list[str]
    action: str
    reviewer_note: str | None = None


class ProposalGroupEdit(BaseModel):
    proposed_filename: str | None = None
    proposed_category_ids: list[str] | None = None
    reviewer_note: str | None = None


class ProposalGroupDecide(BaseModel):
    action: str
    proposed_filename: str | None = None
    proposed_category_ids: list[str] | None = None
    reviewer_note: str | None = None
    apply_now: bool = True


class ProposalGroupSplit(BaseModel):
    asset_id: str | None = None
    proposal_id: str | None = None


class ProposalSeed(BaseModel):
    repository: str | None = "new"
    asset_status: str | None = "New"
    limit: int = 500


class ProposalGenerate(BaseModel):
    """SIM-397 / SIM-537 / SIM-542: proposal generation (no disk apply)."""

    status: str = "New"
    repository: str | None = None
    include_protected: bool = False
    visual_assist: bool = True
    # Honored only when feature flag ON + API key configured (default OFF).
    llm_refine: bool = False


class DuplicateCanonical(BaseModel):
    """SIM-405: pick canonical member of an exact-hash group (metadata only)."""

    canonical_asset_id: str
    mark_others: str = "duplicate"  # duplicate | excluded | none
    note: str | None = None


class DuplicateDeleteBody(BaseModel):
    """UAT: intentionally delete selected non-protected duplicate copies."""

    asset_ids: list[str] = Field(default_factory=list)
    confirm: bool = False
    keep_canonical: bool = True


class VariantIndexBuildBody(BaseModel):
    """SIM-536: build / rebuild visual embed index + variant clusters."""

    threshold: float | None = None
    download_clip: bool = True
    max_embed: int | None = None
    force_reembed: bool = False
    sync: bool = False  # True = run inline (tests / small libs)


class FolderIndexBuildBody(BaseModel):
    """SIM-562: kNN folder-vote index over the labeled library."""

    download_clip: bool = False
    incremental: bool = True
    force_reembed: bool = False
    sync: bool = False


class SeedLibraryCategoriesBody(BaseModel):
    """Pre-seed Folder Manager from sorted logos tree."""

    library_root: str | None = None
    force: bool = False


class ConvertPngBody(BaseModel):
    """OOTP Tools toPNG parity — convert paths/folders to PNG."""

    paths: list[str] = Field(default_factory=list)
    remove_background: bool = False
    delete_original: bool = False
    output_dir: str | None = None


class ConvertWatchBody(BaseModel):
    """SIM-538: folder watch for convert queue (png_service parity)."""

    watch_path: str
    output_dir: str | None = None
    remove_background: bool = False
    delete_original: bool = False
    scan_existing: bool = True


class ApplyPreviewBody(BaseModel):
    """SIM-404: dry-run plan for ready_to_apply proposals."""

    proposal_ids: list[str] | None = None


class ApplyStartBody(BaseModel):
    """SIM-404: start / resume safe batch rename-move apply."""

    proposal_ids: list[str] | None = None
    confirm_large: bool = False
    resume_operation_id: str | None = None


class ImportScanBody(BaseModel):
    """SIM-407: select sources and run scan → detect → proposal queue."""

    sources: list[str] = Field(default_factory=list)
    use_new_library: bool = False
    generate_proposals: bool = True


class ImportApplyBody(BaseModel):
    """SIM-407: previewed import apply into managed new-library layout."""

    confirm: bool = False
    asset_ids: list[str] | None = None


def _category_http(exc: Exception) -> HTTPException:
    if isinstance(exc, categories.CategoryError):
        return HTTPException(status_code=400, detail=str(exc))
    raise exc


def _proposal_http(exc: Exception) -> HTTPException:
    if isinstance(exc, proposals.ProposalError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, organize_groups.OrganizeGroupError):
        return HTTPException(status_code=409, detail=str(exc))
    raise exc


def _duplicate_http(exc: Exception) -> HTTPException:
    if isinstance(exc, duplicates.DuplicateError):
        return HTTPException(status_code=400, detail=str(exc))
    raise exc


def _operation_http(exc: Exception) -> HTTPException:
    if isinstance(exc, operations.OperationError):
        return HTTPException(status_code=400, detail=str(exc))
    raise exc


def _import_http(exc: Exception) -> HTTPException:
    if isinstance(exc, import_workflow.ImportWorkflowError):
        return HTTPException(status_code=400, detail=str(exc))
    raise exc


@router.get("/overview")
def overview() -> dict:
    """Repository statistics, last scan, and section readiness for the dashboard."""
    return service.get_overview()


@router.get("/assets")
def list_assets(
    q: str | None = Query(None, description="Filename / path / folder search"),
    status: str | None = Query(None, description="Active | Historical | New | Error | …"),
    repository: str | None = Query(None, description="game | new"),
    folder_tag: str | None = Query(None),
    category_id: str | None = Query(None, description="Filter by category membership"),
    limit: int = Query(48, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """Paged search over indexed metadata — does not walk the filesystem."""
    return service.search_assets(
        q=q,
        status=status,
        repository=repository,
        folder_tag=folder_tag,
        category_id=category_id,
        limit=limit,
        offset=offset,
    )


@router.get("/assets/{asset_id}")
def asset_detail(asset_id: str) -> dict:
    asset = service.get_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    return asset


@router.get("/assets/{asset_id}/thumbnail")
def asset_thumbnail(asset_id: str) -> FileResponse:
    path = service.thumb_path_for_asset(asset_id)
    if not path:
        raise HTTPException(status_code=404, detail="Thumbnail not available.")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/library-thumb/{content_hash}")
def library_thumbnail(content_hash: str) -> FileResponse:
    """SIM-562: thumbnail for a labeled-library neighbour, keyed by SHA-256."""
    path = service.library_thumb_path(content_hash)
    if not path:
        raise HTTPException(status_code=404, detail="Library thumbnail not available.")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/assets/{asset_id}/memberships")
def asset_memberships(asset_id: str) -> dict:
    try:
        return categories.get_asset_memberships(asset_id)
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.put("/assets/{asset_id}/memberships")
def replace_asset_memberships(asset_id: str, body: MembershipsReplace) -> dict:
    try:
        return categories.set_asset_memberships(asset_id, body.category_ids)
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.post("/memberships/assign")
def bulk_assign_memberships(body: BulkMemberships) -> dict:
    try:
        return categories.assign_memberships(
            asset_ids=body.asset_ids, category_ids=body.category_ids
        )
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.post("/memberships/remove")
def bulk_remove_memberships(body: BulkMemberships) -> dict:
    try:
        return categories.remove_memberships(
            asset_ids=body.asset_ids, category_ids=body.category_ids
        )
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.get("/categories")
def list_categories(
    family: str | None = Query(None),
    parent_id: str | None = Query(None),
) -> dict:
    try:
        return categories.list_categories(family=family, parent_id=parent_id)
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.post("/categories")
def create_category(body: CategoryCreate) -> dict:
    try:
        return categories.create_category(
            name=body.name, family=body.family, parent_id=body.parent_id
        )
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.post("/categories/seed-from-library")
def seed_categories_from_library(body: SeedLibraryCategoriesBody | None = None) -> dict:
    """Pre-seed Folder Manager categories from the sorted new-library folder tree."""
    payload = (body or SeedLibraryCategoriesBody()).model_dump()
    result = service.seed_categories_from_library(payload)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or result)
    return result


@router.post("/categories/merge/preview")
def merge_preview(body: MergeBody) -> dict:
    try:
        return categories.preview_merge(body.source_id, body.target_id)
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.post("/categories/merge")
def merge_categories_endpoint(body: MergeBody) -> dict:
    try:
        return categories.merge_categories(body.source_id, body.target_id)
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.get("/categories/{category_id}")
def get_category(category_id: str) -> dict:
    cat = categories.get_category(category_id)
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found.")
    return cat


@router.patch("/categories/{category_id}")
def patch_category(category_id: str, body: CategoryUpdate) -> dict:
    try:
        parent_arg: Any = ...
        if body.clear_parent:
            parent_arg = None
        elif "parent_id" in body.model_fields_set:
            parent_arg = body.parent_id
        return categories.update_category(
            category_id, name=body.name, parent_id=parent_arg
        )
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.get("/categories/{category_id}/preview-delete")
def preview_delete_category(category_id: str) -> dict:
    try:
        return categories.preview_delete_category(category_id)
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.delete("/categories/{category_id}")
def delete_category(
    category_id: str,
    reassign_to: str | None = Query(None),
    reparent_children_to: str | None = Query(None),
    clear_children_parent: bool = Query(False),
    force_remove_memberships: bool = Query(False),
) -> dict:
    try:
        reparent: Any = ...
        if clear_children_parent:
            reparent = None
        elif reparent_children_to is not None:
            reparent = reparent_children_to
        return categories.delete_category(
            category_id,
            reassign_to=reassign_to,
            reparent_children_to=reparent,
            force_remove_memberships=force_remove_memberships,
        )
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.get("/categories/{category_id}/assets")
def category_assets(
    category_id: str,
    limit: int = Query(48, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    try:
        return categories.list_category_assets(category_id, limit=limit, offset=offset)
    except categories.CategoryError as exc:
        raise _category_http(exc) from exc


@router.get("/scan")
def scan_status() -> dict:
    return service.get_scan_status()


@router.post("/scan")
def scan_start(include_new_library: bool = Query(True)) -> dict:
    """Start a read-only incremental inventory scan (background)."""
    return service.start_scan(include_new_library=include_new_library)


@router.post("/scan/cancel")
def scan_cancel() -> dict:
    return service.cancel_scan()


@router.get("/naming-rules")
def get_naming_rules() -> dict:
    """Current Naming Rules plus defaults (docs/logos.md mapping)."""
    return service.get_naming_rules()


@router.put("/naming-rules")
def put_naming_rules(body: NamingRulesUpdate) -> dict:
    """Save Naming Rules to the metadata DB. Does not rename files."""
    return service.update_naming_rules(body.model_dump())


@router.post("/naming-rules/reset")
def reset_naming_rules() -> dict:
    """Restore docs/logos.md-aligned defaults."""
    return service.reset_naming_rules()


@router.post("/naming-rules/preview")
def preview_naming_rules(body: NamingPreviewRequest) -> dict:
    """Live filename preview + collision awareness. Never writes or renames."""
    result = service.preview_naming(
        filename=body.filename,
        asset_id=body.asset_id,
        tokens=body.tokens,
        colors=body.colors,
        variant=body.variant,
        rules=body.rules,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "Preview failed.")
    return result


@router.get("/settings")
def get_lm_settings() -> dict:
    """SIM-541: library root + convert defaults (env bootstrap, DB override)."""
    return service.get_lm_settings()


@router.put("/settings")
def put_lm_settings(body: LmSettingsUpdate) -> dict:
    """SIM-541: save library root / convert defaults without editing env only."""
    return service.update_lm_settings(body.model_dump(exclude_none=True))


@router.post("/settings/reset")
def reset_lm_settings() -> dict:
    """SIM-541: clear saved Settings and restore env-backed defaults."""
    return service.reset_lm_settings()


@router.get("/llm-refine")
def get_llm_refine() -> dict:
    """SIM-542: feature flag + key availability (default OFF)."""
    return {"ok": True, **service.get_llm_refine_settings()}


@router.get("/suggestions/decision")
def get_suggestion_decision(
    content_hash: str | None = Query(None),
    asset_id: str | None = Query(None),
) -> dict:
    """SIM-542: persisted accept/reject for an assist suggestion."""
    if not content_hash and not asset_id:
        raise HTTPException(
            status_code=400, detail="Provide content_hash or asset_id."
        )
    item = service.get_suggestion_decision(
        content_hash=content_hash, asset_id=asset_id
    )
    if not item:
        raise HTTPException(status_code=404, detail="No suggestion decision found.")
    return {"ok": True, "decision": item}


@router.get("/proposals")
def list_proposals(
    status: str | None = Query(
        None,
        description="pending | uncertain | ready_to_apply | rejected | deferred | pending_review",
    ),
    q: str | None = Query(None),
    collision: bool | None = Query(None),
    repository: str | None = Query(None),
    asset_status: str | None = Query(None),
    sort: str = Query("updated_desc"),
    limit: int = Query(48, ge=1, le=200),
    offset: int = Query(0, ge=0),
    grouped: bool = Query(False, description="SIM-564: collapse variant groups into cards"),
) -> dict:
    """Paged Organize Logos review queue. Metadata only — no filesystem mutations."""
    try:
        return service.list_proposals(
            status=status,
            q=q,
            collision=collision,
            repository=repository,
            asset_status=asset_status,
            sort=sort,
            limit=limit,
            offset=offset,
            grouped=grouped,
        )
    except proposals.ProposalError as exc:
        raise _proposal_http(exc) from exc


@router.post("/proposals/seed")
def seed_proposals(body: ProposalSeed) -> dict:
    """Seed pending proposals from Naming Rules (bridge / small batches). No disk writes."""
    try:
        return service.seed_organize_proposals(body.model_dump())
    except proposals.ProposalError as exc:
        raise _proposal_http(exc) from exc


@router.get("/proposals/generate")
def proposal_generate_status() -> dict:
    """Monitor SIM-397 proposal generation job."""
    return {"job": service.get_proposal_generation_status(), "writes_disk": False}


@router.post("/proposals/generate")
def proposal_generate_start(body: ProposalGenerate | None = None) -> dict:
    """
    Start background proposal generation (SIM-397 / SIM-537).

    Defaults to New assets only. Never renames/moves files.
    visual_assist (default true) may read image bytes for OCR/CLIP; degrades
    without Tesseract/models. llm_refine defaults false and is ignored unless
    the SIM-542 feature flag is on and an API key is configured.
    Active/Historical excluded unless include_protected=true (metadata-only then).
    """
    payload = body or ProposalGenerate()
    result = service.start_proposal_generation(
        status=payload.status,
        repository=payload.repository,
        include_protected=payload.include_protected,
        visual_assist=payload.visual_assist,
        llm_refine=payload.llm_refine,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("error") or result)
    return result


@router.post("/proposals/generate/cancel")
def proposal_generate_cancel() -> dict:
    """Cancel an in-flight proposal generation job at the next checkpoint."""
    return service.cancel_proposal_generation()


@router.post("/proposals/batch-decide")
def batch_decide_proposals(body: ProposalBatchDecide) -> dict:
    """Batch approve/reject/defer. Collisions block conflicting approve rows."""
    try:
        return service.batch_decide_proposals(body.model_dump())
    except proposals.ProposalError as exc:
        raise _proposal_http(exc) from exc


@router.get("/proposals/groups/{group_id}")
def get_proposal_group(group_id: str) -> dict:
    """SIM-564: one Organize card for an existing variant group."""
    try:
        return service.get_organize_group(group_id)
    except (proposals.ProposalError, organize_groups.OrganizeGroupError) as exc:
        raise _proposal_http(exc) from exc


@router.patch("/proposals/groups/{group_id}")
def patch_proposal_group(group_id: str, body: ProposalGroupEdit) -> dict:
    """SIM-564: copy folders to every member; names keep per-member suffixes."""
    try:
        return service.edit_organize_group(group_id, body.model_dump(exclude_unset=True))
    except (proposals.ProposalError, organize_groups.OrganizeGroupError) as exc:
        raise _proposal_http(exc) from exc


@router.post("/proposals/groups/{group_id}/decide")
def decide_proposal_group(group_id: str, body: ProposalGroupDecide) -> dict:
    """SIM-564: one decision for the whole variant group; approve applies as one Operations batch."""
    try:
        result = service.decide_organize_group(group_id, body.model_dump())
    except (proposals.ProposalError, organize_groups.OrganizeGroupError) as exc:
        raise _proposal_http(exc) from exc
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.post("/proposals/groups/{group_id}/split")
def split_proposal_group(group_id: str, body: ProposalGroupSplit) -> dict:
    """SIM-564: pull one member out of the group card for solo review."""
    try:
        return service.split_organize_group(group_id, body.model_dump())
    except (proposals.ProposalError, organize_groups.OrganizeGroupError) as exc:
        raise _proposal_http(exc) from exc


@router.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: str) -> dict:
    item = service.get_proposal(proposal_id)
    if not item:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    return item


@router.patch("/proposals/{proposal_id}")
def patch_proposal(proposal_id: str, body: ProposalUpdate) -> dict:
    """Edit proposed name/categories before approve. Never writes disk."""
    try:
        return service.update_proposal(proposal_id, body.model_dump(exclude_unset=True))
    except proposals.ProposalError as exc:
        raise _proposal_http(exc) from exc


@router.post("/proposals/{proposal_id}/decide")
def decide_proposal(proposal_id: str, body: ProposalDecide) -> dict:
    """Single approve → ready_to_apply only; reject/defer. No filesystem change."""
    try:
        result = service.decide_proposal(proposal_id, body.model_dump())
    except proposals.ProposalError as exc:
        raise _proposal_http(exc) from exc
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.get("/duplicates")
def list_duplicates(
    reviewed: str | None = Query(
        "all", description="all | reviewed | unreviewed"
    ),
    q: str | None = Query(None, description="Filename / path / folder / asset id"),
    limit: int = Query(48, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """
    Exact SHA-256 duplicate groups (≥2 assets). Metadata index only — never deletes files.
    Filename collisions (same name, different hash) are counted separately, not listed here.
    """
    try:
        return service.list_duplicate_groups(
            reviewed=reviewed, q=q, limit=limit, offset=offset
        )
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.get("/duplicates/soft")
def list_soft_matches(
    reviewed: str | None = Query(
        "all", description="all | reviewed | unreviewed"
    ),
    match_type: str | None = Query(
        None, description="exact_name | same_size | size_stem"
    ),
    q: str | None = Query(None, description="Filename / path / folder / asset id"),
    limit: int = Query(48, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """
    Soft-match groups: New vs Active/Historical with same name, size+stem, or size
    (different SHA-256). Same protect / confirm-delete gates as exact-hash queue.
    """
    try:
        return service.list_soft_match_groups(
            reviewed=reviewed,
            match_type=match_type,
            q=q,
            limit=limit,
            offset=offset,
        )
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.get("/duplicates/soft/{group_id}")
def get_soft_match_group(group_id: str) -> dict:
    """Members of one soft-match group with protected flags and prior decision."""
    group = service.get_soft_match_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Soft-match group not found.")
    return group


@router.put("/duplicates/soft/{group_id}/canonical")
def set_soft_match_canonical(group_id: str, body: DuplicateCanonical) -> dict:
    """
    Designate canonical soft-match member; optionally mark extras duplicate-of / Excluded.
    Never deletes files. Never changes Active/Historical status.
    """
    try:
        return service.set_soft_match_canonical(group_id, body.model_dump())
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.delete("/duplicates/soft/{group_id}/decision")
def clear_soft_match_decision(group_id: str) -> dict:
    """Clear soft-match canonical/member roles. Does not delete files."""
    try:
        return service.clear_soft_match_decision(group_id)
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.post("/duplicates/soft/{group_id}/delete")
def delete_soft_match_assets(group_id: str, body: DuplicateDeleteBody) -> dict:
    """
    Delete selected soft-match copies (non-protected only).

    Moves files to `.logo_management/_trash/duplicates/` and records Operations.
    Active/Historical are never deleted. Requires confirm=true.
    """
    try:
        return service.delete_soft_match_assets(group_id, body.model_dump())
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.get("/duplicates/variants")
def list_variant_groups(
    reviewed: str | None = Query(
        "all", description="all | reviewed | unreviewed"
    ),
    q: str | None = Query(None, description="Filename / path / folder / asset id"),
    limit: int = Query(48, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """
    Visual near-duplicate groups (different SHA-256, similar CLIP / handcrafted embed).
    Build the index first via POST /duplicates/variants/index.
    """
    try:
        return service.list_variant_groups(
            reviewed=reviewed, q=q, limit=limit, offset=offset
        )
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.get("/duplicates/variants/index")
def variant_index_status() -> dict:
    """Embed backend capabilities + last build stats + job state."""
    return service.variant_index_status()


@router.post("/duplicates/variants/index")
def build_variant_index(body: VariantIndexBuildBody | None = None) -> dict:
    """
    Build / rebuild visual embed index and cluster near-duplicates.
    Defaults to background job; set sync=true for inline (tests).
    Gracefully uses handcrafted features if CLIP model/runtime is missing.
    """
    payload = (body or VariantIndexBuildBody()).model_dump()
    sync = bool(payload.pop("sync", False))
    if payload.get("max_embed") is None:
        payload.pop("max_embed", None)
    try:
        if sync:
            return service.run_variant_index_build(payload)
        return service.start_variant_index_build(payload)
    except Exception as exc:  # noqa: BLE001
        from backend.logo_management import embed_index

        if isinstance(exc, embed_index.EmbedError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise


@router.post("/duplicates/variants/index/cancel")
def cancel_variant_index() -> dict:
    """Request cancel of a running embed index build."""
    return service.cancel_variant_index_build()


@router.get("/folder-index")
def folder_index_status() -> dict:
    """SIM-562: kNN labeled-library index status + last incremental build stats."""
    return service.folder_index_status()


@router.post("/folder-index")
def build_folder_index(body: FolderIndexBuildBody | None = None) -> dict:
    """
    Build / rebuild the kNN folder-vote index.
    Incremental rebuild embeds only new or changed files. Defaults to a background job.
    """
    payload = (body or FolderIndexBuildBody()).model_dump()
    sync = bool(payload.pop("sync", False))
    if sync:
        return service.run_folder_index_build(payload)
    return service.start_folder_index_build(payload)


@router.post("/folder-index/cancel")
def cancel_folder_index() -> dict:
    """Request cancel of a running folder-vote index build."""
    return service.cancel_folder_index_build()


@router.get("/duplicates/variants/{group_id}")
def get_variant_group(group_id: str) -> dict:
    """Members of one visual variant group with protected flags and prior decision."""
    group = service.get_variant_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Variant group not found.")
    return group


@router.put("/duplicates/variants/{group_id}/canonical")
def set_variant_canonical(group_id: str, body: DuplicateCanonical) -> dict:
    """
    Designate canonical variant member; optionally mark extras duplicate-of / Excluded.
    Never deletes files. Never changes Active/Historical status.
    """
    try:
        return service.set_variant_canonical(group_id, body.model_dump())
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.delete("/duplicates/variants/{group_id}/decision")
def clear_variant_decision(group_id: str) -> dict:
    """Clear variant canonical/member roles. Does not delete files."""
    try:
        return service.clear_variant_decision(group_id)
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.post("/duplicates/variants/{group_id}/delete")
def delete_variant_assets(group_id: str, body: DuplicateDeleteBody) -> dict:
    """
    Delete selected variant copies (non-protected only).

    Moves files to `.logo_management/_trash/duplicates/` and records Operations.
    Active/Historical are never deleted. Requires confirm=true.
    """
    try:
        return service.delete_variant_assets(group_id, body.model_dump())
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.get("/duplicates/{content_hash}")
def get_duplicate_group(content_hash: str) -> dict:
    """Members of one exact-hash group with protected flags and prior decision."""
    group = service.get_duplicate_group(content_hash)
    if not group:
        raise HTTPException(status_code=404, detail="Duplicate group not found.")
    return group


@router.put("/duplicates/{content_hash}/canonical")
def set_duplicate_canonical(content_hash: str, body: DuplicateCanonical) -> dict:
    """
    Designate canonical asset; optionally mark extras duplicate-of / Excluded in metadata.
    Never deletes files. Never changes Active/Historical status.
    """
    try:
        return service.set_duplicate_canonical(content_hash, body.model_dump())
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.delete("/duplicates/{content_hash}/decision")
def clear_duplicate_decision(content_hash: str) -> dict:
    """Clear canonical/member roles for a group. Does not delete files."""
    try:
        return service.clear_duplicate_decision(content_hash)
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.post("/duplicates/{content_hash}/delete")
def delete_duplicate_assets(content_hash: str, body: DuplicateDeleteBody) -> dict:
    """
    Delete selected duplicate copies (non-protected only).

    Moves files to `.logo_management/_trash/duplicates/` and records Operations.
    Active/Historical are never deleted. Requires confirm=true.
    """
    try:
        return service.delete_duplicate_assets(content_hash, body.model_dump())
    except duplicates.DuplicateError as exc:
        raise _duplicate_http(exc) from exc


@router.get("/convert-png")
def convert_png_status() -> dict:
    """Capabilities for in-app Convert v2 (loaders, rembg/delete policy, watch)."""
    return service.convert_png_capabilities()


@router.post("/convert-png")
def convert_png(body: ConvertPngBody) -> dict:
    """Convert file/folder paths to PNG (PSD/SVG/raster; optional rembg). Writes Operations."""
    try:
        return service.convert_to_png(body.model_dump())
    except Exception as exc:  # noqa: BLE001
        from backend.logo_management import convert_png as convert_mod

        if isinstance(exc, convert_mod.ConvertError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise


@router.get("/convert-png/watch")
def convert_png_watch_status() -> dict:
    """Status of the convert folder watcher."""
    return service.convert_watch_status()


@router.post("/convert-png/watch")
def convert_png_watch_start(body: ConvertWatchBody) -> dict:
    """Start watching a folder for new convertible files (default keep originals)."""
    try:
        return service.start_convert_watch(body.model_dump())
    except Exception as exc:  # noqa: BLE001
        from backend.logo_management import convert_png as convert_mod

        if isinstance(exc, convert_mod.ConvertError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise


@router.post("/convert-png/watch/stop")
def convert_png_watch_stop() -> dict:
    """Stop the convert folder watcher."""
    return service.stop_convert_watch()


@router.post("/convert-png/watch/scan")
def convert_png_watch_scan() -> dict:
    """Enqueue existing files in the active watch folder."""
    try:
        return service.scan_convert_watch()
    except Exception as exc:  # noqa: BLE001
        from backend.logo_management import convert_png as convert_mod

        if isinstance(exc, convert_mod.ConvertError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise


@router.post("/apply/preview")
def apply_preview(body: ApplyPreviewBody | None = None) -> dict:
    """
    SIM-404 dry-run: collision gate + protected skips for ready_to_apply proposals.
    Never writes disk.
    """
    payload = (body or ApplyPreviewBody()).model_dump()
    return service.preview_apply(payload)


@router.get("/apply")
def apply_status() -> dict:
    """Monitor in-flight organize apply job (SIM-404)."""
    return service.get_apply_status()


@router.post("/apply")
def apply_start(body: ApplyStartBody | None = None) -> dict:
    """
    Start background apply of ready_to_apply proposals (SIM-404).

    Unresolved collisions block conflicting rows (no silent overwrite).
    Large batches require confirm_large=true. Active/Historical are skipped.
    """
    payload = (body or ApplyStartBody()).model_dump()
    result = service.start_apply(payload)
    if not result.get("ok"):
        status = 409 if result.get("requires_large_confirm") or result.get("preview") else 400
        raise HTTPException(status_code=status, detail=result)
    return result


@router.post("/apply/cancel")
def apply_cancel() -> dict:
    """Cancel apply at the next checkpoint."""
    return service.cancel_apply()


@router.post("/apply/pause")
def apply_pause() -> dict:
    """Pause apply at the next checkpoint (SIM-406 control flags)."""
    result = service.pause_apply()
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.post("/apply/resume")
def apply_resume() -> dict:
    """Resume a paused apply job, or continue after pause_requested cleared."""
    result = service.resume_apply_job()
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.get("/operations")
def list_operations(
    status: str | None = Query(None, description="pending|running|paused|completed|failed|cancelled|rolled_back|active"),
    action_type: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """SIM-406: Operations history list with progress and sync warning."""
    return service.list_operations(
        status=status, action_type=action_type, limit=limit, offset=offset
    )


@router.get("/operations/running")
def operations_running() -> dict:
    """Running/paused jobs + apply worker indicator for Overview."""
    return service.operations_running_indicator()


@router.get("/operations/{operation_id}")
def get_operation(operation_id: str) -> dict:
    item = service.get_operation(operation_id)
    if not item:
        raise HTTPException(status_code=404, detail="Operation not found.")
    return item


@router.post("/operations/{operation_id}/pause")
def pause_operation(operation_id: str) -> dict:
    try:
        return service.pause_operation(operation_id)
    except operations.OperationError as exc:
        raise _operation_http(exc) from exc


@router.post("/operations/{operation_id}/resume")
def resume_operation(operation_id: str) -> dict:
    try:
        return service.resume_operation(operation_id)
    except operations.OperationError as exc:
        raise _operation_http(exc) from exc


@router.post("/operations/{operation_id}/cancel")
def cancel_operation(operation_id: str) -> dict:
    try:
        return service.cancel_operation(operation_id)
    except operations.OperationError as exc:
        raise _operation_http(exc) from exc


@router.post("/operations/{operation_id}/retry")
def retry_operation(operation_id: str) -> dict:
    try:
        return service.retry_operation(operation_id)
    except operations.OperationError as exc:
        raise _operation_http(exc) from exc


@router.post("/operations/{operation_id}/reconcile")
def reconcile_operation(operation_id: str) -> dict:
    try:
        return service.reconcile_operation(operation_id)
    except operations.OperationError as exc:
        raise _operation_http(exc) from exc


@router.get("/operations/{operation_id}/rollback-preview")
def rollback_preview(operation_id: str) -> dict:
    try:
        return service.preview_rollback(operation_id)
    except operations.OperationError as exc:
        raise _operation_http(exc) from exc


@router.post("/operations/{operation_id}/rollback")
def rollback_operation(operation_id: str) -> dict:
    """
    Safe rollback: verifies FS+metadata match after-state for every applied item.
    Conflicts abort with zero disk changes.
    """
    try:
        result = service.rollback_operation(operation_id)
    except operations.OperationError as exc:
        raise _operation_http(exc) from exc
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.get("/operations/{operation_id}/export")
def export_operation(
    operation_id: str,
    format: str = Query("json", alias="format", description="json | csv"),
) -> Response:
    try:
        payload = service.export_operation_log(operation_id, fmt=format)
    except operations.OperationError as exc:
        raise _operation_http(exc) from exc
    return Response(
        content=payload["content"],
        media_type=payload["media_type"],
        headers={
            "Content-Disposition": f'attachment; filename="{payload["filename"]}"',
        },
    )


@router.get("/import")
def import_status() -> dict:
    """SIM-407: monitor Import Logos job (scan/detect/queue/apply)."""
    return service.get_import_status()


@router.post("/import/scan")
def import_scan_start(body: ImportScanBody | None = None) -> dict:
    """
    Start import scan → detect existing (path/hash) → create New records →
    queue proposals for Organize. Never assigns entities; never promotes to Active.
    """
    payload = (body or ImportScanBody()).model_dump()
    try:
        result = service.start_import_scan(payload)
    except import_workflow.ImportWorkflowError as exc:
        raise _import_http(exc) from exc
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.post("/import/cancel")
def import_cancel() -> dict:
    """Cancel in-flight import scan/apply at the next checkpoint."""
    return service.cancel_import()


@router.get("/import/sessions")
def list_import_sessions(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict:
    return service.list_import_sessions(limit=limit, offset=offset)


@router.get("/import/sessions/{session_id}")
def get_import_session(session_id: str) -> dict:
    session = service.get_import_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Import session not found.")
    return session


@router.post("/import/sessions/{session_id}/preview")
def import_preview(session_id: str, body: ImportApplyBody | None = None) -> dict:
    """Dry-run import apply plan — collision-aware, no disk writes."""
    payload = (body or ImportApplyBody()).model_dump()
    try:
        return service.preview_import(session_id, payload)
    except import_workflow.ImportWorkflowError as exc:
        raise _import_http(exc) from exc


@router.post("/import/sessions/{session_id}/apply")
def import_apply(session_id: str, body: ImportApplyBody | None = None) -> dict:
    """
    Apply previewed import into managed new-library layout.

    Writes operation history (SIM-406). Blocks unresolved collisions.
    Never rewrites Active/Historical paths or entity logo assignments.
    """
    payload = (body or ImportApplyBody()).model_dump()
    try:
        result = service.start_import_apply(session_id, payload)
    except import_workflow.ImportWorkflowError as exc:
        raise _import_http(exc) from exc
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result)
    return result
