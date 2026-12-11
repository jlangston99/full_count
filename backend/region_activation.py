"""
FILE GUIDE — per-save region activation / scrub (SIM-496)
=========================================================
What this file does:
    Stores which region names are active for play selectors on the current save
    (WorldMeta.active_regions). Templates stay in the global catalog; deactivate
    only removes a name from this save's active set.

Who calls it:
    routers/regions.py for activation endpoints and filtered GET /api/regions;
    tests.

Key concepts:
    - Null active_regions = legacy behavior (no filtering).
    - Explicit list (including empty) = configured; play selectors show active ∪
      relevant (league.region already in use) plus World and countries.
    - Activation is save-scoped via WorldMeta; switching saves switches the set.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import LeagueRegion
from backend.models import League, WorldMeta
from backend.region_data import list_custom_regions, list_league_regions
from backend.region_taxonomy import LEAF_LABELS, get_taxonomy_snapshot
from backend.world_io import has_active_world

WORLD_NAME = LeagueRegion.WORLD.value


def _ensure_meta(db: Session) -> WorldMeta:
    meta = db.get(WorldMeta, 1)
    if meta is None:
        meta = WorldMeta(id=1, name="Worldwide Federation", kind="save")
        db.add(meta)
        db.flush()
    return meta


def get_stored_active_regions(db: Session | None) -> list[str] | None:
    """Return the raw per-save list, or None when unset / no world."""
    if db is None or not has_active_world():
        return None
    meta = db.get(WorldMeta, 1)
    if meta is None:
        return None
    raw = getattr(meta, "active_regions", None)
    if raw is None:
        return None
    if not isinstance(raw, list):
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        name = str(item or "").strip()
        if not name or name == WORLD_NAME or name in seen:
            continue
        seen.add(name)
        cleaned.append(name)
    return cleaned


def is_activation_configured(db: Session | None) -> bool:
    return get_stored_active_regions(db) is not None


def catalog_play_region_names(db: Session | None = None) -> list[str]:
    """All template region names that can be activated (OG map + customs)."""
    names: list[str] = []
    seen: set[str] = set()
    for row in list_league_regions():
        name = str(row.get("name") or "").strip()
        if not name or name == WORLD_NAME or name in seen:
            continue
        seen.add(name)
        names.append(name)
    for custom in list_custom_regions(db):
        name = str(custom.get("name") or "").strip()
        if not name or name == WORLD_NAME or name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def relevant_region_names(db: Session | None) -> list[str]:
    """Region strings already used by leagues in this save (stay visible)."""
    if db is None or not has_active_world():
        return []
    names: list[str] = []
    seen: set[str] = set()
    try:
        rows = db.scalars(select(League.region).where(League.region.is_not(None))).all()
    except Exception:
        return []
    catalog = set(catalog_play_region_names(db))
    for raw in rows:
        name = str(raw or "").strip()
        if not name or name == WORLD_NAME or name in seen:
            continue
        # Nations used as single-country league regions stay via kind=country.
        if name not in catalog:
            continue
        seen.add(name)
        names.append(name)
    return sorted(names)


def _normalize_names(names: object) -> list[str]:
    if not isinstance(names, list):
        raise ValueError("active_names must be a list of region names.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in names:
        name = str(item or "").strip()
        if not name or name == WORLD_NAME:
            continue
        if name in seen:
            continue
        seen.add(name)
        cleaned.append(name)
    return cleaned


def set_active_regions(db: Session, names: list[str] | None) -> dict[str, Any]:
    """Replace the save's active set. Pass None to restore legacy unconstrained mode."""
    if not has_active_world():
        raise RuntimeError("No active world.")
    meta = _ensure_meta(db)
    if names is None:
        meta.active_regions = None
    else:
        meta.active_regions = _normalize_names(names)
    db.commit()
    return get_activation_snapshot(db)


def _initialize_from_catalog_if_needed(db: Session) -> list[str]:
    current = get_stored_active_regions(db)
    if current is not None:
        return list(current)
    return catalog_play_region_names(db)


def activate_region(db: Session, name: str) -> dict[str, Any]:
    cleaned = str(name or "").strip()
    if not cleaned or cleaned == WORLD_NAME:
        raise ValueError("Region name is required.")
    if not has_active_world():
        raise RuntimeError("No active world.")
    active = _initialize_from_catalog_if_needed(db)
    if cleaned not in active:
        active.append(cleaned)
    return set_active_regions(db, active)


def deactivate_region(db: Session, name: str) -> dict[str, Any]:
    """Remove from this save's active set without deleting templates or leagues."""
    cleaned = str(name or "").strip()
    if not cleaned or cleaned == WORLD_NAME:
        raise ValueError("Region name is required.")
    if not has_active_world():
        raise RuntimeError("No active world.")
    active = [n for n in _initialize_from_catalog_if_needed(db) if n != cleaned]
    return set_active_regions(db, active)


def reset_activation(db: Session) -> dict[str, Any]:
    """Clear activation state so selectors restore legacy (all regions) behavior."""
    return set_active_regions(db, None)


def allowed_play_region_names(db: Session | None) -> set[str] | None:
    """Names selectable in play UIs, or None when filtering is off."""
    active = get_stored_active_regions(db)
    if active is None:
        return None
    allowed = set(active) | set(relevant_region_names(db))
    allowed.add(WORLD_NAME)
    return allowed


def filter_play_region_options(
    options: list[dict[str, int | str]],
    db: Session | None,
) -> list[dict[str, int | str]]:
    """Filter kind=region|custom_region rows; always keep World and countries."""
    allowed = allowed_play_region_names(db)
    if allowed is None:
        return options
    filtered: list[dict[str, int | str]] = []
    for row in options:
        kind = str(row.get("kind") or "")
        name = str(row.get("name") or "")
        if kind == "country":
            filtered.append(row)
            continue
        if kind in {"region", "custom_region"}:
            if name in allowed:
                filtered.append(row)
            continue
        filtered.append(row)
    return filtered


def _template_rows(db: Session | None, active: list[str] | None) -> list[dict[str, Any]]:
    active_set = None if active is None else set(active)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in list_league_regions():
        name = str(row.get("name") or "").strip()
        if not name or name == WORLD_NAME or name in seen:
            continue
        seen.add(name)
        rows.append(
            {
                "name": name,
                "kind": "region",
                "active": True if active_set is None else name in active_set,
                "source": "builtin",
            }
        )
    for custom in list_custom_regions(db):
        name = str(custom.get("name") or "").strip()
        if not name or name == WORLD_NAME:
            continue
        entry = {
            "name": name,
            "kind": "custom_region",
            "id": int(custom["id"]),
            "nation_names": list(custom.get("nation_names") or []),
            "nation_count": len(custom.get("nation_names") or []),
            "active": True if active_set is None else name in active_set,
            "source": "custom",
        }
        if name in seen:
            # OG-8 seeded into customs — upgrade the builtin row in place.
            for idx, existing in enumerate(rows):
                if existing["name"] == name:
                    rows[idx] = {**existing, **entry, "kind": "custom_region"}
                    break
            continue
        seen.add(name)
        rows.append(entry)
    return rows


def taxonomy_seed_templates() -> list[dict[str, Any]]:
    """Leaf catalog available to seed Create Regions (does not imply activation)."""
    snapshot = get_taxonomy_snapshot()
    seeds: list[dict[str, Any]] = []
    for leaf in snapshot.get("leaves") or []:
        leaf_id = str(leaf.get("id") or "")
        label = str(leaf.get("label") or LEAF_LABELS.get(leaf_id) or leaf_id)
        if not label:
            continue
        names = list(leaf.get("nation_names") or [])
        seeds.append(
            {
                "id": leaf_id,
                "name": label,
                "kind": "taxonomy_leaf",
                "nation_names": names,
                "nation_count": len(names),
            }
        )
    return seeds


def get_activation_snapshot(db: Session | None) -> dict[str, Any]:
    active = get_stored_active_regions(db)
    relevant = relevant_region_names(db)
    return {
        "configured": active is not None,
        "active_names": active,
        "relevant_names": relevant,
        "templates": _template_rows(db, active),
        "taxonomy_seeds": taxonomy_seed_templates(),
        "has_active_world": bool(db is not None and has_active_world()),
    }


def annotate_custom_regions(regions: list[dict], db: Session | None) -> list[dict]:
    """Attach active flag for Create Regions / rankings without dropping templates."""
    active = get_stored_active_regions(db)
    if active is None:
        return [{**row, "active": True, "activation_configured": False} for row in regions]
    active_set = set(active) | set(relevant_region_names(db))
    return [
        {
            **row,
            "active": str(row.get("name") or "") in active_set,
            "activation_configured": True,
        }
        for row in regions
    ]
