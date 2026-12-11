"""
FILE GUIDE — install-global custom regions store
================================================
What this file does:
    Persists custom league regions outside individual .sim saves in
    ``saves/regions.json`` (name, nation_names, sort_order). Survives new /
    load / template switches.

Who calls it:
    region_data.py and routers/regions.py for list/CRUD and membership lookup.

Key concepts:
    - One-shot migrate from the active save only (never opens other .sim files).
    - defaults_seeded flag mirrors the old per-save marker so OG-8 seed is once.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

REGIONS_STORE_NAME = "regions.json"
_STORE_VERSION = 1
_lock = threading.RLock()


def regions_store_path() -> Path:
    from backend.config import get_settings

    path = Path(get_settings().saves_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path / REGIONS_STORE_NAME


def _empty_store() -> dict[str, Any]:
    return {
        "version": _STORE_VERSION,
        "defaults_seeded": False,
        "next_id": 1,
        "regions": [],
    }


def _normalize_store(raw: object) -> dict[str, Any]:
    store = _empty_store()
    if not isinstance(raw, dict):
        return store
    store["version"] = int(raw.get("version") or _STORE_VERSION)
    store["defaults_seeded"] = bool(raw.get("defaults_seeded"))
    regions: list[dict[str, Any]] = []
    max_id = 0
    for row in raw.get("regions") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        region_id = int(row.get("id") or 0)
        if region_id <= 0:
            continue
        nation_names = [
            str(n).strip()
            for n in (row.get("nation_names") or [])
            if str(n).strip()
        ]
        regions.append(
            {
                "id": region_id,
                "name": name,
                "sort_order": int(row.get("sort_order") or 100),
                "nation_names": sorted(set(nation_names)),
            }
        )
        max_id = max(max_id, region_id)
    store["regions"] = regions
    next_id = int(raw.get("next_id") or (max_id + 1))
    store["next_id"] = max(next_id, max_id + 1)
    return store


def _read_store_unlocked() -> dict[str, Any]:
    path = regions_store_path()
    if not path.is_file():
        return _empty_store()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_store()
    return _normalize_store(data)


def _write_store_unlocked(store: dict[str, Any]) -> None:
    path = regions_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = _normalize_store(store)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _is_uninitialized(store: dict[str, Any]) -> bool:
    return (not store.get("defaults_seeded")) and (not store.get("regions"))


def _regions_from_session(session: Session) -> tuple[list[dict[str, Any]], bool]:
    from sqlalchemy import select

    from backend.models import CustomRegion, CustomRegionNation
    from backend.region_data import DEFAULT_REGIONS_SEEDED_MARKER

    marker_present = False
    regions: list[dict[str, Any]] = []
    try:
        rows = list(session.scalars(select(CustomRegion).order_by(CustomRegion.sort_order, CustomRegion.name)).all())
    except Exception:
        return [], False
    for region in rows:
        if region.name == DEFAULT_REGIONS_SEEDED_MARKER:
            marker_present = True
            continue
        membership = list(
            session.scalars(
                select(CustomRegionNation.nation_name)
                .where(CustomRegionNation.region_id == region.id)
                .order_by(CustomRegionNation.nation_name)
            ).all()
        )
        regions.append(
            {
                "id": int(region.id),
                "name": str(region.name),
                "sort_order": int(region.sort_order),
                "nation_names": [str(n) for n in membership if n],
            }
        )
    return regions, marker_present


def _apply_imported(
    store: dict[str, Any],
    regions: list[dict[str, Any]],
    *,
    defaults_seeded: bool,
) -> None:
    if not regions and not defaults_seeded:
        return
    max_id = 0
    cleaned: list[dict[str, Any]] = []
    for row in regions:
        region_id = int(row["id"])
        max_id = max(max_id, region_id)
        cleaned.append(
            {
                "id": region_id,
                "name": str(row["name"]),
                "sort_order": int(row.get("sort_order") or 100),
                "nation_names": sorted({str(n) for n in (row.get("nation_names") or []) if n}),
            }
        )
    store["regions"] = cleaned
    store["next_id"] = max(int(store.get("next_id") or 1), max_id + 1)
    if defaults_seeded:
        store["defaults_seeded"] = True


def _migrate_if_needed(store: dict[str, Any], db: Session | None) -> bool:
    """Populate empty global store from the active save only. Returns True if changed.

    Never opens other ``.sim`` files — scanning every save held Windows locks
    (WinError 32) on inactive worlds like Olympics while another save was active.
    If the active save has no custom regions, defaults seeding fills the store.
    """
    if not _is_uninitialized(store):
        return False

    session = db
    owned = False
    if session is None:
        try:
            from backend.database import SessionLocal

            session = SessionLocal()
            owned = True
        except Exception:
            session = None
    try:
        if session is not None:
            regions, marker = _regions_from_session(session)
            if regions or marker:
                _apply_imported(store, regions, defaults_seeded=marker)
                return True
    finally:
        if owned and session is not None:
            session.close()
    return False


def ensure_store_ready(db: Session | None = None) -> dict[str, Any]:
    """Load store, one-shot migrate if empty, seed OG defaults if needed."""
    from backend.region_data import (
        DEFAULT_EDITABLE_REGION_VALUES,
        list_league_regions,
        nation_names_for_region_id,
    )

    with _lock:
        store = _read_store_unlocked()
        changed = _migrate_if_needed(store, db)

        if not store.get("defaults_seeded"):
            existing = {str(row["name"]) for row in store["regions"]}
            next_id = int(store.get("next_id") or 1)
            for row in list_league_regions():
                name = str(row["name"])
                if name not in DEFAULT_EDITABLE_REGION_VALUES:
                    continue
                if name in existing:
                    continue
                store["regions"].append(
                    {
                        "id": next_id,
                        "name": name,
                        "sort_order": int(row["sort_order"]),
                        "nation_names": nation_names_for_region_id(int(row["id"])),
                    }
                )
                existing.add(name)
                next_id += 1
            store["next_id"] = next_id
            store["defaults_seeded"] = True
            changed = True

        if changed:
            try:
                _write_store_unlocked(store)
            except OSError:
                # List/GET must still succeed with in-memory catalog (SIM-212).
                # Persist will retry on the next successful write path.
                pass
        return store


def list_stored_regions(db: Session | None = None) -> list[dict[str, Any]]:
    from backend.region_data import DEFAULT_EDITABLE_REGION_VALUES

    store = ensure_store_ready(db)
    result: list[dict[str, Any]] = []
    for region in sorted(store["regions"], key=lambda r: (int(r["sort_order"]), str(r["name"]).casefold())):
        result.append(
            {
                "id": int(region["id"]),
                "name": str(region["name"]),
                "sort_order": int(region["sort_order"]),
                "nation_names": list(region.get("nation_names") or []),
                "kind": "custom_region",
                "is_default": region["name"] in DEFAULT_EDITABLE_REGION_VALUES,
            }
        )
    return result


def get_stored_region(region_id: int, db: Session | None = None) -> dict[str, Any] | None:
    for row in list_stored_regions(db):
        if int(row["id"]) == int(region_id):
            return row
    return None


def find_stored_region_by_name(name: str, db: Session | None = None) -> dict[str, Any] | None:
    target = str(name or "").strip()
    if not target:
        return None
    for row in list_stored_regions(db):
        if row["name"] == target:
            return row
    return None


def region_name_taken(name: str, *, exclude_id: int | None = None, db: Session | None = None) -> bool:
    folded = str(name or "").strip().casefold()
    for row in list_stored_regions(db):
        if exclude_id is not None and int(row["id"]) == int(exclude_id):
            continue
        if str(row["name"]).casefold() == folded:
            return True
    return False


def create_stored_region(
    *,
    name: str,
    nation_names: list[str],
    sort_order: int = 100,
    db: Session | None = None,
) -> dict[str, Any]:
    from backend.region_data import DEFAULT_EDITABLE_REGION_VALUES

    with _lock:
        store = ensure_store_ready(db)
        region_id = int(store["next_id"])
        store["next_id"] = region_id + 1
        store["regions"].append(
            {
                "id": region_id,
                "name": name,
                "sort_order": int(sort_order),
                "nation_names": sorted(set(nation_names)),
            }
        )
        _write_store_unlocked(store)
        return {
            "id": region_id,
            "name": name,
            "sort_order": int(sort_order),
            "nation_names": sorted(set(nation_names)),
            "kind": "custom_region",
            "is_default": name in DEFAULT_EDITABLE_REGION_VALUES,
        }


def update_stored_region(
    region_id: int,
    *,
    name: str | None = None,
    nation_names: list[str] | None = None,
    sort_order: int | None = None,
    db: Session | None = None,
) -> dict[str, Any] | None:
    from backend.region_data import DEFAULT_EDITABLE_REGION_VALUES

    with _lock:
        store = ensure_store_ready(db)
        target = None
        for row in store["regions"]:
            if int(row["id"]) == int(region_id):
                target = row
                break
        if target is None:
            return None
        if name is not None:
            target["name"] = name
        if sort_order is not None:
            target["sort_order"] = int(sort_order)
        if nation_names is not None:
            target["nation_names"] = sorted(set(nation_names))
        _write_store_unlocked(store)
        return {
            "id": int(target["id"]),
            "name": str(target["name"]),
            "sort_order": int(target["sort_order"]),
            "nation_names": list(target.get("nation_names") or []),
            "kind": "custom_region",
            "is_default": target["name"] in DEFAULT_EDITABLE_REGION_VALUES,
        }


def delete_stored_region(region_id: int, db: Session | None = None) -> bool:
    with _lock:
        store = ensure_store_ready(db)
        before = len(store["regions"])
        store["regions"] = [row for row in store["regions"] if int(row["id"]) != int(region_id)]
        if len(store["regions"]) == before:
            return False
        _write_store_unlocked(store)
        return True


def remove_nation_from_all_regions(nation_name: str) -> int:
    """Drop a nation from every global region membership. Returns rows touched."""
    cleaned = str(nation_name or "").strip()
    if not cleaned:
        return 0
    with _lock:
        store = _read_store_unlocked()
        if _is_uninitialized(store):
            return 0
        touched = 0
        for row in store["regions"]:
            names = list(row.get("nation_names") or [])
            filtered = [n for n in names if n != cleaned]
            if len(filtered) != len(names):
                row["nation_names"] = filtered
                touched += 1
        if touched:
            _write_store_unlocked(store)
        return touched


def rename_nation_in_all_regions(old_name: str, new_name: str) -> int:
    """Rewrite a nation label across global region memberships. Returns rows touched."""
    old = str(old_name or "").strip()
    new = str(new_name or "").strip()
    if not old or not new or old == new:
        return 0
    with _lock:
        store = _read_store_unlocked()
        if _is_uninitialized(store):
            return 0
        touched = 0
        for row in store["regions"]:
            names = list(row.get("nation_names") or [])
            rewritten: list[str] = []
            changed = False
            for name in names:
                if name == old:
                    rewritten.append(new)
                    changed = True
                else:
                    rewritten.append(name)
            if not changed:
                continue
            # Preserve uniqueness if both old and new already present.
            row["nation_names"] = sorted(set(rewritten))
            touched += 1
        if touched:
            _write_store_unlocked(store)
        return touched
