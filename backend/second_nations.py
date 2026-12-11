"""
FILE GUIDE — dual / secondary nationality rules
===============================================
What this file does:
    Loads OOTP second_nations.csv plus a small set of supplemental diaspora /
    territory rules. When a player is created with a primary nationality, rolls
    for an optional secondary citizenship.

Who calls it:
    seed.py, roster_fill.py, sim/development.py via assign_secondary_nation.

Key concepts:
    - Rows are keyed by geography source_id (nations.csv / geography.xml id),
      not database primary keys.
    - pct: percent chance this secondary applies when rolling independently.
    - use_name: if true, generate the player name from the secondary nation.
    - At most one secondary nationality is assigned per player.
    - City rows (city_second_nations.csv) are a separate, narrow mechanism
      keyed by city source id. They run after birthplace assignment and only
      when the player has no secondary nation yet.
"""

from __future__ import annotations

import csv
import random
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from backend.config import get_settings
from backend.names_parser import NationProfile, OOTPNameGenerator


@dataclass(frozen=True)
class SecondNationRule:
    """One primary→secondary nationality chance row."""

    primary_source_id: int
    second_source_id: int
    pct: float
    use_name: bool


@dataclass(frozen=True)
class SecondaryNationChoice:
    """Result of rolling secondary nationality for a primary nation."""

    profile: NationProfile
    use_name: bool


@dataclass(frozen=True)
class CitySecondNationRule:
    """One birthplace-city→secondary nationality rule."""

    city_source_id: int
    nation_source_id: int
    city_name: str
    state_name: str
    second_source_id: int
    pct: float
    use_name: bool


# Geography source ids for supplemental diaspora / dual-citizenship patterns
# that are missing or under-represented in second_nations.csv.
# Format: (primary_source_id, second_source_id, pct, use_name)
_SUPPLEMENTAL_RULES: tuple[tuple[int, int, float, int], ...] = (
    # Mexican-Americans (Mexico → USA); USA → Mexico already in CSV at 0.5%
    (124, 206, 4.0, 1),
    # First Nations ↔ USA / Canada
    (254, 206, 45.0, 0),
    (254, 36, 40.0, 0),
    (206, 254, 0.8, 1),
    (36, 254, 1.5, 1),
    # India–England / South Asian diaspora in England
    (90, 61, 3.0, 1),
    (61, 90, 1.5, 1),
)


def _csv_path() -> Path:
    return get_settings().data_dir / "csv" / "second_nations.csv"


def _city_csv_path() -> Path:
    return get_settings().data_dir / "csv" / "city_second_nations.csv"


def _clean_place_name(raw: str | None) -> str:
    return (raw or "").strip().replace("_", "")


def _parse_pct(raw: str | None) -> float | None:
    if raw is None:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        return float(stripped)
    except ValueError:
        return None


@lru_cache(maxsize=1)
def load_second_nation_rules() -> tuple[SecondNationRule, ...]:
    """Load CSV rules and merge supplemental diaspora pairs (extensible)."""
    rules: list[SecondNationRule] = []
    path = _csv_path()
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                primary_raw = (row.get("nation_id") or "").strip()
                second_raw = (row.get("second_nation_id") or "").strip()
                if not primary_raw or not second_raw:
                    continue
                pct = _parse_pct(row.get("pct"))
                if pct is None or pct <= 0:
                    continue
                use_name_raw = (row.get("use_name") or "0").strip() or "0"
                rules.append(
                    SecondNationRule(
                        primary_source_id=int(primary_raw),
                        second_source_id=int(second_raw),
                        pct=pct,
                        use_name=use_name_raw not in {"0", "false", "False"},
                    )
                )

    # One rule per primary→secondary pair. A direct row and a broad regional
    # row for the same pair must not stack into two independent chances.
    # Keep the stronger approved row (Italy→Vatican stays 90%, not 94%).
    resolved: dict[tuple[int, int], SecondNationRule] = {}
    for rule in rules:
        key = (rule.primary_source_id, rule.second_source_id)
        current = resolved.get(key)
        if current is None or rule.pct > current.pct:
            resolved[key] = rule
    rules = list(resolved.values())

    existing = set(resolved)
    for primary_id, second_id, pct, use_name in _SUPPLEMENTAL_RULES:
        key = (primary_id, second_id)
        if key in existing:
            continue
        rules.append(
            SecondNationRule(
                primary_source_id=primary_id,
                second_source_id=second_id,
                pct=pct,
                use_name=bool(use_name),
            )
        )
        existing.add(key)

    return tuple(rules)


@lru_cache(maxsize=1)
def rules_by_primary_source_id() -> dict[int, tuple[SecondNationRule, ...]]:
    """Group second-nation rules by primary geography source id."""
    grouped: dict[int, list[SecondNationRule]] = {}
    for rule in load_second_nation_rules():
        grouped.setdefault(rule.primary_source_id, []).append(rule)
    return {key: tuple(value) for key, value in grouped.items()}


def _city_rule_locations() -> dict[int, tuple[int, str, str]]:
    """City source id → (nation source id, city name, state name)."""
    states: dict[int, tuple[int, str]] = {}
    states_path = get_settings().data_dir / "csv" / "states.csv"
    if states_path.exists():
        with states_path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    state_id = int((row.get("id") or "").strip())
                    nation_source_id = int((row.get("nation_id") or "").strip())
                except ValueError:
                    continue
                states[state_id] = (nation_source_id, _clean_place_name(row.get("name")))

    locations: dict[int, tuple[int, str, str]] = {}
    cities_path = get_settings().data_dir / "csv" / "cities.csv"
    if cities_path.exists():
        with cities_path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    city_id = int((row.get("id") or "").strip())
                    state_id = int((row.get("state_id") or "").strip())
                except ValueError:
                    continue
                state = states.get(state_id)
                if state is None:
                    continue
                nation_source_id, state_name = state
                locations[city_id] = (
                    nation_source_id,
                    _clean_place_name(row.get("name")),
                    state_name,
                )
    return locations


@lru_cache(maxsize=1)
def load_city_second_nation_rules() -> tuple[CitySecondNationRule, ...]:
    """Load city-level rules, resolving source ids to birthplace names."""
    path = _city_csv_path()
    if not path.exists():
        return ()
    locations = _city_rule_locations()
    rules: list[CitySecondNationRule] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                city_id = int((row.get("city_id") or "").strip())
                second_id = int((row.get("second_nation_id") or "").strip())
            except ValueError:
                continue
            pct = _parse_pct(row.get("pct"))
            if pct is None or pct <= 0:
                continue
            location = locations.get(city_id)
            if location is None:
                continue
            nation_source_id, city_name, state_name = location
            use_name_raw = (row.get("use_name") or "0").strip() or "0"
            rules.append(
                CitySecondNationRule(
                    city_source_id=city_id,
                    nation_source_id=nation_source_id,
                    city_name=city_name,
                    state_name=state_name,
                    second_source_id=second_id,
                    pct=pct,
                    use_name=use_name_raw not in {"0", "false", "False"},
                )
            )
    return tuple(rules)


@lru_cache(maxsize=1)
def city_rules_by_primary_source_id() -> dict[int, tuple[CitySecondNationRule, ...]]:
    grouped: dict[int, list[CitySecondNationRule]] = {}
    for rule in load_city_second_nation_rules():
        grouped.setdefault(rule.nation_source_id, []).append(rule)
    return {key: tuple(value) for key, value in grouped.items()}


def choose_city_secondary_nation(
    *,
    primary_source_id: int | None,
    birth_city: str | None,
    birth_state: str | None,
    generator: OOTPNameGenerator,
    rng: random.Random | None = None,
) -> SecondaryNationChoice | None:
    """Roll city-level rules for a birthplace, at most one hit."""
    if primary_source_id is None:
        return None
    city = _clean_place_name(birth_city)
    state = _clean_place_name(birth_state)
    if not city:
        return None
    options = city_rules_by_primary_source_id().get(int(primary_source_id), ())
    matches = [
        rule
        for rule in options
        if rule.city_name == city and (not state or rule.state_name == state)
    ]
    if not matches:
        return None
    rng = rng or random.Random()
    hits = [rule for rule in matches if rng.random() * 100.0 < rule.pct]
    if not hits:
        return None
    chosen = rng.choices(hits, weights=[rule.pct for rule in hits], k=1)[0]
    secondary = generator.nation_by_source_id(chosen.second_source_id)
    if secondary is None or secondary.source_id == primary_source_id:
        return None
    return SecondaryNationChoice(profile=secondary, use_name=chosen.use_name)


def assign_birth_city_secondary_nation(
    player,
    *,
    primary_source_id: int | None,
    generator: OOTPNameGenerator,
    nations_by_name: dict[str, object],
    rng: random.Random | None = None,
) -> SecondaryNationChoice | None:
    """Apply a city rule to a generated player with no existing secondary."""
    if getattr(player, "secondary_nation_id", None) is not None:
        return None
    choice = choose_city_secondary_nation(
        primary_source_id=primary_source_id,
        birth_city=getattr(player, "birth_city", None),
        birth_state=getattr(player, "birth_state", None),
        generator=generator,
        rng=rng,
    )
    if choice is None:
        return None
    secondary_row = nations_by_name.get(choice.profile.name)
    secondary_id = getattr(secondary_row, "id", None) if secondary_row is not None else None
    if secondary_id is None:
        return None
    player.secondary_nation_id = secondary_id
    return choice


def choose_secondary_nation(
    primary: NationProfile,
    generator: OOTPNameGenerator,
    rng: random.Random | None = None,
) -> SecondaryNationChoice | None:
    """
    Roll for at most one secondary nationality for ``primary``.

    Each rule is rolled independently (OOTP-style). If several hit, one is
    chosen weighted by pct. Territories with pct=100 always get that secondary.
    """
    rng = rng or random.Random()
    generator.ensure_loaded()
    options = rules_by_primary_source_id().get(primary.source_id, ())
    if not options:
        return None

    hits: list[SecondNationRule] = []
    for rule in options:
        # pct is already a percent (0.02 .. 100)
        if rng.random() * 100.0 < rule.pct:
            hits.append(rule)
    if not hits:
        return None

    chosen = rng.choices(hits, weights=[rule.pct for rule in hits], k=1)[0]
    secondary = generator.nation_by_source_id(chosen.second_source_id)
    if secondary is None or secondary.source_id == primary.source_id:
        return None
    return SecondaryNationChoice(profile=secondary, use_name=chosen.use_name)


def assign_nationalities(
    primary: NationProfile,
    generator: OOTPNameGenerator,
    nations_by_name: dict[str, object],
    rng: random.Random | None = None,
) -> tuple[int | None, int | None, NationProfile, NationProfile | None]:
    """
    Resolve DB nation ids and which profile to use for name generation.

    Returns:
        (nation_id, secondary_nation_id, name_profile, secondary_profile)
    """
    rng = rng or random.Random()
    secondary = choose_secondary_nation(primary, generator, rng=rng)
    primary_row = nations_by_name.get(primary.name)
    secondary_row = nations_by_name.get(secondary.profile.name) if secondary else None
    primary_id = getattr(primary_row, "id", None) if primary_row is not None else None
    secondary_id = getattr(secondary_row, "id", None) if secondary_row is not None else None
    name_profile = secondary.profile if secondary and secondary.use_name else primary
    secondary_profile = secondary.profile if secondary else None
    return primary_id, secondary_id, name_profile, secondary_profile
