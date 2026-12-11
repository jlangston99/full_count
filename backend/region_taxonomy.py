"""
FILE GUIDE — nested region taxonomy (SIM-382)
=============================================
What this file does:
    Defines the authoring geography tree (World → Americas/Asia/Europe/Africa →
    leaf subregions) and default nation placements. Persists placement overrides
    and a confirm flag in saves/region_taxonomy.json without touching LeagueRegion.

Who calls it:
    routers/regions.py for GET/PATCH/POST taxonomy endpoints; tests.

Key concepts:
    - Template hierarchy for confirm-location UX; not league play buckets.
    - Leaf nodes hold nation membership; mid-tier nodes group leaves only.
    - Confirming records that the user reviewed placements; does not migrate
      coarse LeagueRegion enum or region_nations.csv.
"""

from __future__ import annotations

import json
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from backend.region_data import canonicalize_nation_name, league_region_by_nation_name, nation_id_by_name

TAXONOMY_STORE_NAME = "region_taxonomy.json"
_STORE_VERSION = 1
_lock = threading.RLock()

# Leaf ids used for nation placement (match user catalog labels).
LEAF_NORTH_AMERICA = "north-america"
LEAF_CENTRAL_AMERICA = "central-america"
LEAF_CARIBBEAN = "caribbean"
LEAF_SOUTH_AMERICA = "south-america"
LEAF_ASIA = "asia"
LEAF_MIDDLE_EAST = "middle-east"
LEAF_SE_ASIA = "se-asia"
LEAF_PACIFIC = "pacific"
LEAF_EUROPE = "europe"
LEAF_AFRICA = "africa"

LEAF_LABELS: dict[str, str] = {
    LEAF_NORTH_AMERICA: "North America",
    LEAF_CENTRAL_AMERICA: "Central America",
    LEAF_CARIBBEAN: "Caribbean",
    LEAF_SOUTH_AMERICA: "South America",
    LEAF_ASIA: "Asia",
    LEAF_MIDDLE_EAST: "Middle East",
    LEAF_SE_ASIA: "SE Asia",
    LEAF_PACIFIC: "Pacific",
    LEAF_EUROPE: "Europe",
    LEAF_AFRICA: "Africa",
}

# Static tree shape (membership filled at runtime).
TAXONOMY_TREE: dict[str, Any] = {
    "id": "world",
    "label": "World",
    "kind": "root",
    "children": [
        {
            "id": "americas",
            "label": "Americas",
            "kind": "group",
            "children": [
                {"id": LEAF_NORTH_AMERICA, "label": LEAF_LABELS[LEAF_NORTH_AMERICA], "kind": "leaf"},
                {"id": LEAF_CENTRAL_AMERICA, "label": LEAF_LABELS[LEAF_CENTRAL_AMERICA], "kind": "leaf"},
                {"id": LEAF_CARIBBEAN, "label": LEAF_LABELS[LEAF_CARIBBEAN], "kind": "leaf"},
                {"id": LEAF_SOUTH_AMERICA, "label": LEAF_LABELS[LEAF_SOUTH_AMERICA], "kind": "leaf"},
            ],
        },
        {
            "id": "asia-group",
            "label": "Asia",
            "kind": "group",
            "children": [
                {"id": LEAF_ASIA, "label": LEAF_LABELS[LEAF_ASIA], "kind": "leaf"},
                {"id": LEAF_MIDDLE_EAST, "label": LEAF_LABELS[LEAF_MIDDLE_EAST], "kind": "leaf"},
                {"id": LEAF_SE_ASIA, "label": LEAF_LABELS[LEAF_SE_ASIA], "kind": "leaf"},
                {"id": LEAF_PACIFIC, "label": LEAF_LABELS[LEAF_PACIFIC], "kind": "leaf"},
            ],
        },
        {"id": LEAF_EUROPE, "label": LEAF_LABELS[LEAF_EUROPE], "kind": "leaf"},
        {"id": LEAF_AFRICA, "label": LEAF_LABELS[LEAF_AFRICA], "kind": "leaf"},
    ],
}

# Explicit splits from coarse LeagueRegion membership.
_CENTRAL_AMERICA_NATIONS = frozenset(
    {
        "Belize",
        "Costa Rica",
        "El Salvador",
        "Guatemala",
        "Honduras",
        "Mexico",
        "Nicaragua",
        "Panama",
    }
)
_NORTH_AMERICA_EXTRAS = frozenset({"Bermuda", "Saint-Pierre & Miquelon"})
_SOUTH_AMERICA_EXTRAS = frozenset({"Guyana", "Suriname"})
_SE_ASIA_NATIONS = frozenset(
    {
        "Brunei",
        "Cambodia",
        "East Timor",
        "Indonesia",
        "Laos",
        "Malaysia",
        "Myanmar",
        "Philippines",
        "Singapore",
        "Thailand",
        "Vietnam",
    }
)
_MIDDLE_EAST_NATIONS = frozenset(
    {
        "Armenia",
        "Azerbaijan",
        "Bahrain",
        "Georgia",
        "Iran",
        "Iraq",
        "Israel",
        "Jordan",
        "Kurdistan",
        "Kuwait",
        "Lebanon",
        "Oman",
        "Palestine",
        "Qatar",
        "Saudi Arabia",
        "Syria",
        "United Arab Emirates",
        "Yemen",
    }
)


def taxonomy_store_path() -> Path:
    from backend.config import get_settings

    path = Path(get_settings().saves_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path / TAXONOMY_STORE_NAME


def _empty_store() -> dict[str, Any]:
    return {
        "version": _STORE_VERSION,
        "confirmed": False,
        "confirmed_at": None,
        # leaf_id -> sorted nation names (overrides defaults when key present)
        "placements": {},
    }


def _normalize_store(raw: object) -> dict[str, Any]:
    store = _empty_store()
    if not isinstance(raw, dict):
        return store
    store["version"] = int(raw.get("version") or _STORE_VERSION)
    store["confirmed"] = bool(raw.get("confirmed"))
    confirmed_at = raw.get("confirmed_at")
    store["confirmed_at"] = str(confirmed_at) if confirmed_at else None
    placements: dict[str, list[str]] = {}
    raw_placements = raw.get("placements") or {}
    if isinstance(raw_placements, dict):
        for leaf_id, names in raw_placements.items():
            key = str(leaf_id).strip()
            if key not in LEAF_LABELS:
                continue
            cleaned: list[str] = []
            seen: set[str] = set()
            for item in names or []:
                canonical = canonicalize_nation_name(str(item))
                if canonical is None or canonical in seen:
                    continue
                seen.add(canonical)
                cleaned.append(canonical)
            placements[key] = sorted(cleaned)
    store["placements"] = placements
    return store


def _read_store_unlocked() -> dict[str, Any]:
    path = taxonomy_store_path()
    if not path.is_file():
        return _empty_store()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_store()
    return _normalize_store(data)


def _write_store_unlocked(store: dict[str, Any]) -> None:
    path = taxonomy_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = _normalize_store(store)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def default_leaf_for_nation(nation_name: str, league_region: str | None = None) -> str | None:
    """Map a nation to a taxonomy leaf using OG LeagueRegion + explicit splits."""
    name = canonicalize_nation_name(nation_name) or str(nation_name or "").strip()
    if not name:
        return None
    region = league_region if league_region is not None else league_region_by_nation_name().get(name)
    if region is None:
        return None

    if name in _NORTH_AMERICA_EXTRAS:
        return LEAF_NORTH_AMERICA
    if name in _SOUTH_AMERICA_EXTRAS:
        return LEAF_SOUTH_AMERICA
    if name in _CENTRAL_AMERICA_NATIONS:
        return LEAF_CENTRAL_AMERICA
    if name in _SE_ASIA_NATIONS:
        return LEAF_SE_ASIA
    if name in _MIDDLE_EAST_NATIONS:
        return LEAF_MIDDLE_EAST

    if region == "Anglo America":
        return LEAF_NORTH_AMERICA
    if region == "Central America & Caribbean":
        return LEAF_CARIBBEAN
    if region == "South America":
        return LEAF_SOUTH_AMERICA
    if region == "Europe":
        return LEAF_EUROPE
    if region == "Africa":
        return LEAF_AFRICA
    if region == "Eastern Asia":
        return LEAF_ASIA
    if region == "Western Asia":
        return LEAF_ASIA
    if region == "Pacific":
        return LEAF_PACIFIC
    return None


def build_default_placements() -> dict[str, list[str]]:
    """Default leaf → nation names from CSV membership + split rules."""
    placements: dict[str, list[str]] = {leaf_id: [] for leaf_id in LEAF_LABELS}
    for name, league_region in league_region_by_nation_name().items():
        leaf = default_leaf_for_nation(name, league_region)
        if leaf is None:
            continue
        placements[leaf].append(name)
    return {leaf_id: sorted(names) for leaf_id, names in placements.items()}


def _effective_placements(store: dict[str, Any] | None = None) -> dict[str, list[str]]:
    base = build_default_placements()
    current = store if store is not None else _read_store_unlocked()
    overrides = current.get("placements") or {}
    if not overrides:
        return base
    # When any override exists, start from defaults then replace overridden leaves,
    # and re-home nations listed on an overridden leaf away from other leaves.
    result = {leaf_id: list(names) for leaf_id, names in base.items()}
    claimed: set[str] = set()
    for leaf_id, names in overrides.items():
        if leaf_id not in LEAF_LABELS:
            continue
        result[leaf_id] = list(names)
        claimed.update(names)
    if claimed:
        for leaf_id, names in list(result.items()):
            if leaf_id in overrides:
                continue
            result[leaf_id] = [n for n in names if n not in claimed]
    return result


def _unassigned_nations(placements: dict[str, list[str]]) -> list[str]:
    assigned = {name for names in placements.values() for name in names}
    return sorted(name for name in nation_id_by_name() if name not in assigned)


def _annotate_tree(node: dict[str, Any], placements: dict[str, list[str]]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": node["id"],
        "label": node["label"],
        "kind": node["kind"],
    }
    children = node.get("children") or []
    if children:
        out["children"] = [_annotate_tree(child, placements) for child in children]
        out["nation_count"] = sum(int(child.get("nation_count") or 0) for child in out["children"])
    else:
        names = list(placements.get(node["id"], []))
        out["nation_names"] = names
        out["nation_count"] = len(names)
    return out


def get_taxonomy_snapshot() -> dict[str, Any]:
    """Full taxonomy payload for the confirm-location UI."""
    with _lock:
        store = _read_store_unlocked()
        placements = _effective_placements(store)
        unassigned = _unassigned_nations(placements)
        leaves = [
            {
                "id": leaf_id,
                "label": label,
                "nation_names": list(placements.get(leaf_id, [])),
                "nation_count": len(placements.get(leaf_id, [])),
            }
            for leaf_id, label in LEAF_LABELS.items()
        ]
        return {
            "tree": _annotate_tree(deepcopy(TAXONOMY_TREE), placements),
            "leaves": leaves,
            "unassigned": unassigned,
            "confirmed": bool(store.get("confirmed")),
            "confirmed_at": store.get("confirmed_at"),
            "has_overrides": bool(store.get("placements")),
            # Coarse LeagueRegion remains the league/BQ source of truth this phase.
            "league_region_unchanged": True,
        }


def set_placements(placements_payload: dict[str, list[str]]) -> dict[str, Any]:
    """Replace leaf membership from a full or partial leaf→nations map."""
    if not isinstance(placements_payload, dict):
        raise ValueError("placements must be an object of leaf_id → nation_names[]")

    normalized: dict[str, list[str]] = {}
    seen: set[str] = set()
    for leaf_id, names in placements_payload.items():
        key = str(leaf_id).strip()
        if key not in LEAF_LABELS:
            raise ValueError(f"Unknown taxonomy leaf: {leaf_id!r}")
        cleaned: list[str] = []
        for item in names or []:
            canonical = canonicalize_nation_name(str(item))
            if canonical is None:
                raise ValueError(f"Unknown nation: {item!r}")
            if canonical in seen:
                raise ValueError(f"Nation {canonical!r} appears in more than one leaf.")
            seen.add(canonical)
            cleaned.append(canonical)
        normalized[key] = sorted(cleaned)

    # Fill missing leaves from current effective so partial updates don't wipe.
    with _lock:
        store = _read_store_unlocked()
        current = _effective_placements(store)
        for leaf_id in LEAF_LABELS:
            if leaf_id not in normalized:
                kept = [n for n in current.get(leaf_id, []) if n not in seen]
                normalized[leaf_id] = kept
        store["placements"] = normalized
        # Editing placements clears confirmation until the user re-confirms.
        store["confirmed"] = False
        store["confirmed_at"] = None
        _write_store_unlocked(store)
    return get_taxonomy_snapshot()


def move_nation(nation_name: str, leaf_id: str) -> dict[str, Any]:
    """Move one nation into a leaf (removing it from any other leaf)."""
    canonical = canonicalize_nation_name(nation_name)
    if canonical is None:
        raise ValueError(f"Unknown nation: {nation_name!r}")
    target = str(leaf_id or "").strip()
    if target not in LEAF_LABELS:
        raise ValueError(f"Unknown taxonomy leaf: {leaf_id!r}")

    with _lock:
        store = _read_store_unlocked()
        placements = _effective_placements(store)
        for leaf in LEAF_LABELS:
            placements[leaf] = [n for n in placements.get(leaf, []) if n != canonical]
        placements[target] = sorted([*placements.get(target, []), canonical])
        store["placements"] = placements
        store["confirmed"] = False
        store["confirmed_at"] = None
        _write_store_unlocked(store)
    return get_taxonomy_snapshot()


def confirm_taxonomy(*, confirmed: bool = True) -> dict[str, Any]:
    """Mark current placements as reviewed/confirmed (or clear the flag)."""
    from datetime import datetime, timezone

    with _lock:
        store = _read_store_unlocked()
        # Persist effective placements so confirm freezes the reviewed set.
        if confirmed and not store.get("placements"):
            store["placements"] = _effective_placements(store)
        store["confirmed"] = bool(confirmed)
        store["confirmed_at"] = datetime.now(timezone.utc).isoformat() if confirmed else None
        _write_store_unlocked(store)
    return get_taxonomy_snapshot()


def reset_taxonomy_to_defaults() -> dict[str, Any]:
    """Clear overrides and confirmation; fall back to derived defaults."""
    with _lock:
        _write_store_unlocked(_empty_store())
    return get_taxonomy_snapshot()


def rename_nation_in_taxonomy(old_name: str, new_name: str) -> int:
    """Rewrite a nation label in persisted taxonomy placements. Returns leaves touched."""
    old = str(old_name or "").strip()
    new = str(new_name or "").strip()
    if not old or not new or old == new:
        return 0
    with _lock:
        store = _read_store_unlocked()
        placements = store.get("placements") or {}
        if not isinstance(placements, dict) or not placements:
            return 0
        touched = 0
        rewritten: dict[str, list[str]] = {}
        for leaf_id, names in placements.items():
            current = list(names or [])
            next_names: list[str] = []
            changed = False
            for name in current:
                if name == old:
                    next_names.append(new)
                    changed = True
                else:
                    next_names.append(name)
            if changed:
                touched += 1
            rewritten[str(leaf_id)] = sorted(set(next_names))
        if touched:
            store["placements"] = rewritten
            _write_store_unlocked(store)
        return touched
