from __future__ import annotations

"""
FILE GUIDE — geography CSV lookups
==================================
What this file does:
    Reads nations.csv, regions.csv, and region_nations.csv to map nation names
    to league regions, population, and geography IDs used when seeding tournaments.
    Also merges DB-backed custom regions into the Create League catalog and player
    source pools.

Who calls it:
    seed_data.py, postseason_seed.py, region/nation API routers, and
    franchise_events.create_club_team (single-country default).

Key concepts:
    - NATION_NAME_ALIASES: alternate spellings (USA, Chinese Taipei → Taiwan).
    - Cached loaders: CSV files are read once and memoized for performance.
    - Custom regions: install-global store (saves/regions.json), not per-.sim tables.
"""

import csv
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from backend.config import get_settings
from backend.enums import LeagueRegion

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

REGION_ID_TO_ENUM: dict[int, LeagueRegion] = {
    1: LeagueRegion.PACIFIC,
    2: LeagueRegion.EASTERN_ASIA,
    3: LeagueRegion.EUROPE,
    4: LeagueRegion.AFRICA,
    5: LeagueRegion.WESTERN_ASIA,
    6: LeagueRegion.ANGLO_AMERICA,
    7: LeagueRegion.CENTRAL_AMERICA_AND_CARIBBEAN,
    8: LeagueRegion.SOUTH_AMERICA,
}

ENUM_TO_REGION_ID: dict[str, int] = {region.value: region_id for region_id, region in REGION_ID_TO_ENUM.items()}

# Alternate geography/nation labels mapped to nations.csv canonical names.
NATION_NAME_ALIASES: dict[str, str] = {
    "United States": "USA",
    "The United States": "USA",
    "US": "USA",
    "U.S.": "USA",
    "U.S.A.": "USA",
    "Chinese Taipei": "Taiwan",
    "Holland": "The Netherlands",
    "Netherlands": "The Netherlands",
    "Czech Republic": "Czechia",
    "Korea": "South Korea",
    "Ivory Coast": "Côte d'Ivoire",
    "Turkey": "Türkiye",
    "UK": "England",
    "United Kingdom": "England",
    # Official English name vs nations.csv / geography.xml "São Tomé & Principe"
    "São Tomé and Príncipe": "São Tomé & Principe",
    "São Tomé and Principe": "São Tomé & Principe",
    "Sao Tome and Principe": "São Tomé & Principe",
    "Sao Tome & Principe": "São Tomé & Principe",
    "Sao Tome and Príncipe": "São Tomé & Principe",
    "Hawaii": "Hawai'i",
    "Hawai‘i": "Hawai'i",
    "Maori": "Māori",
    "Aotearoa": "Māori",
    "Republic of the Congo": "Congo",
    "Republic of Congo": "Congo",
    # Legacy label vs nations.csv / geography.xml "US Virgin Islands" (ISO VIR; not VGB)
    "Virgin Islands": "US Virgin Islands",
    "U.S. Virgin Islands": "US Virgin Islands",
    "United States Virgin Islands": "US Virgin Islands",
}

CUSTOM_REGION_OPTION_ID_BASE = 200_000

# Original world-map buckets (excludes World) seeded as editable custom_regions.
DEFAULT_EDITABLE_REGION_VALUES: frozenset[str] = frozenset(
    member.value for member in LeagueRegion if member is not LeagueRegion.WORLD
)
# Hidden one-shot marker so deleted defaults are not re-inserted on every list.
DEFAULT_REGIONS_SEEDED_MARKER = "__defaults_seeded__"


def _csv_path(name: str) -> Path:
    return get_settings().data_dir / "csv" / name


def _session_or_default(db: Session | None) -> Session | None:
    if db is not None:
        return db
    try:
        from backend.database import SessionLocal

        return SessionLocal()
    except Exception:
        return None


def _close_ephemeral(session: Session | None, owned: bool) -> None:
    if owned and session is not None:
        session.close()


def nation_names_for_region_id(region_id: int) -> list[str]:
    """Canonical nations.csv names for a built-in region_id (from region_nations.csv)."""
    name_by_id = {nation_id: name for name, nation_id in nation_id_by_name().items()}
    names = [name_by_id[nation_id] for nation_id in _csv_nation_ids_for_region_id(region_id) if nation_id in name_by_id]
    return sorted(names)


def ensure_default_regions(db: Session | None = None) -> int:
    """
    One-shot: materialize the original 8 world-map regions in the global store.

    After the first successful seed (defaults_seeded), missing names are not
    re-inserted so delete of an OG region sticks (CSV membership remains the fallback).
    Returns count of default-named regions present after ensure.
    """
    from backend.global_regions_store import ensure_store_ready

    store = ensure_store_ready(db)
    return sum(1 for row in store["regions"] if row["name"] in DEFAULT_EDITABLE_REGION_VALUES)

def list_custom_regions(db: Session | None = None) -> list[dict]:
    """Return custom regions with membership nation names (canonical) from the global store."""
    from backend.global_regions_store import list_stored_regions

    return list_stored_regions(db)


def custom_region_names(db: Session | None = None) -> set[str]:
    return {row["name"] for row in list_custom_regions(db)}


def find_custom_region_by_name(region_name: str, db: Session | None = None) -> dict | None:
    """Return global custom region dict for an exact name, or None."""
    from backend.global_regions_store import find_stored_region_by_name

    return find_stored_region_by_name(region_name, db=db)


def nation_source_ids_for_custom_region(region_name: str, db: Session | None = None) -> tuple[int, ...] | None:
    """CSV/geography nation ids for a custom region membership list.

    Returns None when no custom region with that name exists.
    Returns () when the region exists but has empty membership.
    """
    from backend.global_regions_store import find_stored_region_by_name

    region = find_stored_region_by_name(region_name, db=db)
    if region is None:
        return None
    names = list(region.get("nation_names") or [])
    id_by_name = nation_id_by_name()
    ids: list[int] = []
    for name in names:
        canonical = NATION_NAME_ALIASES.get(name, name)
        nation_id = id_by_name.get(canonical) or id_by_name.get(name)
        if nation_id is not None:
            ids.append(int(nation_id))
    return tuple(ids)


def nation_source_ids_for_league_region(region: str | LeagueRegion) -> tuple[int, ...]:
    """Nation geography/CSV ids eligible for a league region (from region_nations.csv).

    When ``region`` is a single country name (or alias), returns that nation's id only.
    Custom regions are resolved from the install-global store when present.
    """
    return resolve_nation_source_ids(region, db=None)


def resolve_nation_source_ids(region: str | LeagueRegion, db: Session | None = None) -> tuple[int, ...]:
    """Resolve player-source nation CSV ids for custom, built-in, or country regions.

    Editable custom_regions (including the seeded OG 8) override CSV membership when present.
    """
    region_value = region.value if isinstance(region, LeagueRegion) else str(region)

    custom_ids = nation_source_ids_for_custom_region(region_value, db=db)
    if custom_ids is not None:
        return custom_ids

    region_id = ENUM_TO_REGION_ID.get(region_value)
    if region_id is not None:
        return _csv_nation_ids_for_region_id(region_id)

    canonical = NATION_NAME_ALIASES.get(region_value, region_value)
    nation_id = nation_id_by_name().get(canonical) or nation_id_by_name().get(region_value)
    if nation_id is not None:
        return (nation_id,)

    return ()


def _csv_nation_ids_for_region_id(region_id: int) -> tuple[int, ...]:
    path = _csv_path("region_nations.csv")
    if not path.exists():
        return ()

    ids: list[int] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            row_region_id = row.get("region_id") or row.get("\ufeffregion_id")
            if row_region_id is None or int(row_region_id) != region_id:
                continue
            ids.append(int(row["nation_id"]))
    return tuple(ids)


@lru_cache(maxsize=1)
def nation_id_by_name() -> dict[str, int]:
    """Nation geography/CSV id keyed by nations.csv name."""
    path = _csv_path("nations.csv")
    if not path.exists():
        return {}

    ids: dict[str, int] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            ids[row["name"].strip()] = int(row["id"])
    return ids


@lru_cache(maxsize=1)
def league_region_by_nation_id() -> dict[int, str]:
    """LeagueRegion display value keyed by nations.csv id (from region_nations.csv)."""
    path = _csv_path("region_nations.csv")
    if not path.exists():
        return {}

    regions: dict[int, str] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            row_region_id = row.get("region_id") or row.get("\ufeffregion_id")
            if row_region_id is None:
                continue
            region = REGION_ID_TO_ENUM.get(int(row_region_id))
            if region is None:
                continue
            regions[int(row["nation_id"])] = region.value
    return regions


@lru_cache(maxsize=1)
def league_region_by_nation_name() -> dict[str, str]:
    """LeagueRegion display value keyed by nations.csv name."""
    id_by_name = nation_id_by_name()
    region_by_id = league_region_by_nation_id()
    return {
        name: region_by_id[nation_id]
        for name, nation_id in id_by_name.items()
        if nation_id in region_by_id
    }


def league_region_for_nation_name(name: str) -> str | None:
    """Resolve a nation name to its LeagueRegion display label, if mapped."""
    stripped = name.strip()
    canonical = NATION_NAME_ALIASES.get(stripped, stripped)
    return league_region_by_nation_name().get(canonical)


@lru_cache(maxsize=1)
def list_league_regions() -> tuple[dict[str, int | str], ...]:
    """LeagueRegion buckets from regions.csv, ordered by sort_order."""
    path = _csv_path("regions.csv")
    if not path.exists():
        return tuple(
            {"id": region_id, "name": region.value, "sort_order": region_id}
            for region_id, region in sorted(REGION_ID_TO_ENUM.items())
        )

    regions: list[dict[str, int | str]] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            region_id = int(row["id"])
            region = REGION_ID_TO_ENUM.get(region_id)
            if region is None:
                continue
            regions.append(
                {
                    "id": region_id,
                    "name": region.value,
                    "sort_order": int(row.get("sort_order") or region_id),
                }
            )
    return tuple(sorted(regions, key=lambda item: int(item["sort_order"])))


def canonicalize_league_region(region: str, db: Session | None = None) -> str | None:
    """
    Return a stored league.region value if valid: LeagueRegion label, custom region, or nation name.

    Nation aliases (e.g. United States → USA) normalize to nations.csv names.
    """
    value = str(region or "").strip()
    if not value:
        return None
    if value in {member.value for member in LeagueRegion}:
        return value
    for custom in list_custom_regions(db):
        if custom["name"] == value:
            return value
    canonical = NATION_NAME_ALIASES.get(value, value)
    names = nation_id_by_name()
    if canonical in names:
        return canonical
    if value in names:
        return value
    return None


def canonicalize_nation_name(name: str) -> str | None:
    """Normalize a nation label to nations.csv canonical name, or None if unknown."""
    value = str(name or "").strip()
    if not value:
        return None
    canonical = NATION_NAME_ALIASES.get(value, value)
    names = nation_id_by_name()
    if canonical in names:
        return canonical
    if value in names:
        return value
    return None


def default_country_for_league_region(region: str | None, db: Session | None = None) -> str | None:
    """Country name when a league region is exactly one country, else None.

    A nations.csv country (or alias) is that country. A custom or built-in
    region is a single country only when its membership list has one nation.
    Multi-country regions return None so the commissioner types the country.
    """
    text = str(region or "").strip()
    if not text:
        return None
    custom = find_custom_region_by_name(text, db=db)
    if custom is not None:
        names: list[str] = []
        for raw in custom.get("nation_names") or []:
            canonical = canonicalize_nation_name(str(raw))
            if canonical and canonical not in names:
                names.append(canonical)
        if len(names) == 1:
            return names[0]
        return None
    return canonicalize_nation_name(text)


@lru_cache(maxsize=1)
def list_league_region_options() -> tuple[dict[str, int | str], ...]:
    """
    Create-league picker catalog without DB customs: world-map regions (incl. World) + nations.

    Prefer ``list_league_region_options_with_customs`` when a Session is available.
    """
    return tuple(_builtin_and_country_options())


def list_league_region_options_with_customs(db: Session | None = None) -> list[dict[str, int | str]]:
    """Full picker catalog including custom regions (kind: custom_region).

    Seeded OG-8 names stay as kind \"region\" (not duplicated under custom).
    """
    options = list(_builtin_and_country_options())
    # Insert customs after built-in regions / World, before countries.
    country_start = next((i for i, row in enumerate(options) if row.get("kind") == "country"), len(options))
    builtin_names = {str(row["name"]) for row in options if row.get("kind") == "region"}
    custom_rows: list[dict[str, int | str]] = []
    for custom in list_custom_regions(db):
        if custom["name"] in builtin_names:
            continue
        custom_rows.append(
            {
                "id": CUSTOM_REGION_OPTION_ID_BASE + int(custom["id"]),
                "name": custom["name"],
                "sort_order": int(custom["sort_order"]),
                "kind": "custom_region",
            }
        )
    custom_rows.sort(key=lambda item: (int(item["sort_order"]), str(item["name"]).casefold()))
    return options[:country_start] + custom_rows + options[country_start:]


def _builtin_and_country_options() -> list[dict[str, int | str]]:
    options: list[dict[str, int | str]] = []
    for row in list_league_regions():
        options.append({**row, "kind": "region"})

    if not any(item["name"] == LeagueRegion.WORLD.value for item in options):
        options.append(
            {
                "id": 9,
                "name": LeagueRegion.WORLD.value,
                "sort_order": 9,
                "kind": "region",
            }
        )

    for name, nation_id in sorted(nation_id_by_name().items(), key=lambda item: item[0].casefold()):
        options.append(
            {
                "id": 1000 + int(nation_id),
                "name": name,
                "sort_order": 1000 + int(nation_id),
                "kind": "country",
            }
        )
    return options


@lru_cache(maxsize=1)
def nation_population_by_name() -> dict[str, int]:
    """Population keyed by nations.csv name (for cross-reference)."""
    path = _csv_path("nations.csv")
    if not path.exists():
        return {}

    populations: dict[str, int] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            name = row["name"].strip()
            populations[name] = max(0, int(row.get("pop") or 0))
    return populations
