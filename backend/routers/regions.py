"""
FILE GUIDE — Geographic regions (reference data + custom regions)
================================================================

API area: League region catalog and CRUD for user-defined regions.

Example URLs:
  GET    /api/regions
  GET    /api/regions/activation
  PUT    /api/regions/activation
  POST   /api/regions/activation/activate
  POST   /api/regions/activation/deactivate
  POST   /api/regions/activation/reset
  GET    /api/regions/taxonomy
  PATCH  /api/regions/taxonomy/placements
  POST   /api/regions/taxonomy/move
  POST   /api/regions/taxonomy/confirm
  POST   /api/regions/taxonomy/reset
  GET    /api/regions/custom
  POST   /api/regions/custom
  GET    /api/regions/custom/{region_id}
  PATCH  /api/regions/custom/{region_id}
  DELETE /api/regions/custom/{region_id}

Who calls it:
  - CreateLeague.jsx region picker (world-map + custom + country options).
  - CreateRegions.jsx management UI (templates + per-save activation).
  - Taxonomy endpoints remain for API/tests (Confirm Locations UI removed in SIM-402).
  - Tests (`test_nations_api.py`, `test_custom_regions.py`, `test_region_taxonomy.py`,
    `test_region_activation.py`).

Custom regions persist in the install-global store (saves/regions.json), not
inside individual .sim saves. Taxonomy placements use saves/region_taxonomy.json.
Per-save activation lives on WorldMeta.active_regions (SIM-496).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.enums import LeagueRegion
from backend.global_regions_store import (
    create_stored_region,
    delete_stored_region,
    get_stored_region,
    region_name_taken,
    update_stored_region,
)
from backend.region_activation import (
    activate_region,
    annotate_custom_regions,
    deactivate_region,
    filter_play_region_options,
    get_activation_snapshot,
    reset_activation,
    set_active_regions,
)
from backend.region_data import (
    DEFAULT_REGIONS_SEEDED_MARKER,
    canonicalize_nation_name,
    list_custom_regions,
    list_league_region_options,
    list_league_region_options_with_customs,
    nation_id_by_name,
)
from backend.region_taxonomy import (
    confirm_taxonomy,
    get_taxonomy_snapshot,
    move_nation,
    reset_taxonomy_to_defaults,
    set_placements,
)
from backend.world_io import has_active_world

router = APIRouter(prefix="/api/regions", tags=["regions"])


def _normalize_nation_names(raw: object) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="nation_names must be a list of nation names.")
    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw:
        canonical = canonicalize_nation_name(str(item))
        if canonical is None:
            raise HTTPException(status_code=400, detail=f"Unknown nation: {item!r}")
        if canonical in seen:
            continue
        seen.add(canonical)
        normalized.append(canonical)
    return normalized


def _assert_name_available(name: str, *, exclude_id: int | None = None, db: Session | None = None) -> str:
    cleaned = str(name or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Region name is required.")
    if len(cleaned) > 120:
        raise HTTPException(status_code=400, detail="Region name must be 120 characters or fewer.")
    if cleaned == LeagueRegion.WORLD.value:
        raise HTTPException(status_code=400, detail=f"Name {cleaned!r} is reserved.")
    if cleaned == DEFAULT_REGIONS_SEEDED_MARKER:
        raise HTTPException(status_code=400, detail=f"Name {cleaned!r} is reserved.")
    if cleaned in nation_id_by_name():
        raise HTTPException(status_code=400, detail=f"Name {cleaned!r} collides with a nation name.")
    if region_name_taken(cleaned, exclude_id=exclude_id, db=db):
        raise HTTPException(status_code=409, detail=f"Region {cleaned!r} already exists.")
    return cleaned


# =============================================================================
# Region catalog
# =============================================================================


@router.get("")
def list_regions(
    db: Session = Depends(get_db),
    scope: str = Query(
        default="play",
        description="play = active∪relevant for selectors; all = full catalog (authoring).",
    ),
) -> list[dict[str, int | str]]:
    """
    Return world-map regions, custom regions, and nation names for leagues.

    Each item has id, name, sort_order, and kind (\"region\" | \"custom_region\" | \"country\").
    Create League groups these in the region picker; stored league.region is the name.
    When this save has configured activation, scope=play filters region rows.
    """
    try:
        options = list_league_region_options_with_customs(db)
    except OSError:
        # Global store write/read hiccup — still serve CSV builtins + countries (SIM-212).
        options = list(list_league_region_options())
    if str(scope or "play").strip().lower() == "all":
        return options
    return filter_play_region_options(options, db)


# =============================================================================
# Per-save activation / scrub (SIM-496)
# =============================================================================


def _require_active_world() -> None:
    if not has_active_world():
        raise HTTPException(status_code=409, detail="No active world.")


@router.get("/activation")
def get_region_activation(db: Session = Depends(get_db)) -> dict:
    """Per-save active region set plus template/taxonomy seed catalog."""
    return get_activation_snapshot(db)


@router.put("/activation")
def put_region_activation(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Replace active names. Body: { active_names: string[] | null }."""
    _require_active_world()
    if "active_names" not in payload:
        raise HTTPException(status_code=400, detail="active_names is required (list or null).")
    raw = payload.get("active_names")
    try:
        if raw is None:
            return set_active_regions(db, None)
        return set_active_regions(db, raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/activation/activate")
def post_activate_region(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Add one template region to this save's active set. Body: { name }."""
    _require_active_world()
    try:
        return activate_region(db, str(payload.get("name") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/activation/deactivate")
def post_deactivate_region(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Scrub one region from selectors without deleting its template. Body: { name }."""
    _require_active_world()
    try:
        return deactivate_region(db, str(payload.get("name") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/activation/reset")
def post_reset_activation(db: Session = Depends(get_db)) -> dict:
    """Clear activation so this save restores legacy unconstrained selectors."""
    _require_active_world()
    try:
        return reset_activation(db)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# =============================================================================
# Nested taxonomy (SIM-382) — confirm-location; does not change LeagueRegion
# =============================================================================


@router.get("/taxonomy")
def get_region_taxonomy() -> dict:
    """Nested World → continent → leaf taxonomy with nation placements."""
    return get_taxonomy_snapshot()


@router.patch("/taxonomy/placements")
def patch_taxonomy_placements(payload: dict = Body(...)) -> dict:
    """Replace leaf membership. Body: { placements: { leaf_id: [nation, ...] } }."""
    try:
        return set_placements(payload.get("placements") or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/taxonomy/move")
def post_taxonomy_move(payload: dict = Body(...)) -> dict:
    """Move one nation into a leaf. Body: { nation_name, leaf_id }."""
    try:
        return move_nation(str(payload.get("nation_name") or ""), str(payload.get("leaf_id") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/taxonomy/confirm")
def post_taxonomy_confirm(payload: dict | None = Body(default=None)) -> dict:
    """Mark current placements as reviewed/confirmed (or clear with confirmed: false)."""
    body = payload or {}
    confirmed = True if "confirmed" not in body else bool(body.get("confirmed"))
    return confirm_taxonomy(confirmed=confirmed)


@router.post("/taxonomy/reset")
def post_taxonomy_reset() -> dict:
    """Clear placement overrides and confirmation; restore derived defaults."""
    return reset_taxonomy_to_defaults()


@router.get("/custom")
def list_custom(db: Session = Depends(get_db)) -> list[dict]:
    """List editable regions (OG 8 + user-defined) with membership + active flags."""
    try:
        regions = list_custom_regions(db)
    except OSError:
        regions = []
    return annotate_custom_regions(regions, db)


@router.post("/custom")
def create_custom(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Create a custom region with optional nation membership (install-global)."""
    name = _assert_name_available(payload.get("name"), db=db)
    nation_names = _normalize_nation_names(payload.get("nation_names"))
    sort_order = int(payload.get("sort_order") or 100)
    return create_stored_region(name=name, nation_names=nation_names, sort_order=sort_order, db=db)


@router.get("/custom/{region_id}")
def get_custom(region_id: int, db: Session = Depends(get_db)) -> dict:
    region = get_stored_region(region_id, db=db)
    if region is None:
        raise HTTPException(status_code=404, detail="Custom region not found.")
    return region


@router.patch("/custom/{region_id}")
def update_custom(region_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    existing = get_stored_region(region_id, db=db)
    if existing is None:
        raise HTTPException(status_code=404, detail="Custom region not found.")
    name = existing["name"]
    if "name" in payload:
        name = _assert_name_available(payload.get("name"), exclude_id=region_id, db=db)
    sort_order = existing["sort_order"]
    if "sort_order" in payload and payload.get("sort_order") is not None:
        sort_order = int(payload["sort_order"])
    nation_names = existing["nation_names"]
    if "nation_names" in payload:
        nation_names = _normalize_nation_names(payload.get("nation_names"))
    updated = update_stored_region(
        region_id,
        name=name if "name" in payload else None,
        nation_names=nation_names if "nation_names" in payload else None,
        sort_order=sort_order if "sort_order" in payload and payload.get("sort_order") is not None else None,
        db=db,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Custom region not found.")
    return updated


@router.delete("/custom/{region_id}")
def delete_custom(region_id: int, db: Session = Depends(get_db)) -> dict:
    if not delete_stored_region(region_id, db=db):
        raise HTTPException(status_code=404, detail="Custom region not found.")
    return {"ok": True, "id": region_id}
