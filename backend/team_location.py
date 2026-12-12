from __future__ import annotations

"""
FILE GUIDE — team city and geography matching
=============================================
What this file does:
    Resolves team cities to geography.xml entries, handles multi-city clubs,
    and provides display labels like 'Sydney, NSW, AUS' for clubs and capitals.

Who calls it:
    serializers.py, home_venue.py, ballpark.py, and location validation tools.

Key concepts:
    - Multi-city label: 'San Antonio / Austin' splits into rotating home venues.
    - Aliases: many display city names differ from geography.xml spellings.
"""

import re
import unicodedata
import xml.etree.ElementTree as ET
from functools import lru_cache

from backend.config import get_settings
from backend.region_data import NATION_NAME_ALIASES
from backend.team_scope import is_national_team
from backend.models import Team


MULTI_CITY_SEPARATOR = " / "

# Collapse "St." / "St" abbreviations so they match "Saint …" geography labels.
_ST_ABBREV_RE = re.compile(r"\bst\.?\b", re.IGNORECASE)

# Nation labels on teams that differ from geography.xml NATION name.
NATION_GEOGRAPHY_ALIASES: dict[str, str] = {
    "Chinese Taipei": "Taiwan",
    "Democratic Republic of the Congo": "DR Congo",
    "Czech Republic": "Czechia",
    "United States": "USA",
    "The United States": "USA",
    "US": "USA",
    "U.S.": "USA",
    "U.S.A.": "USA",
    "Ivory Coast": "Côte d'Ivoire",
    "Turkey": "Türkiye",
    "UK": "England",
    "United Kingdom": "England",
    # Official English name vs geography.xml "São Tomé & Principe"
    "São Tomé and Príncipe": "São Tomé & Principe",
    "São Tomé and Principe": "São Tomé & Principe",
    "Sao Tome and Principe": "São Tomé & Principe",
    "Sao Tome & Principe": "São Tomé & Principe",
    "Sao Tome and Príncipe": "São Tomé & Principe",
    "Virgin Islands": "US Virgin Islands",
    "U.S. Virgin Islands": "US Virgin Islands",
    "United States Virgin Islands": "US Virgin Islands",
}

# Display city + country -> geography.xml lookup target.
# Value is either a city name within the team's country, or (nation, city) override.
CITY_GEOGRAPHY_OVERRIDES: dict[tuple[str, str], str | tuple[str, str]] = {
    ("Cambodia", "Phnom Penh"): "Phnom Penh",
    ("Cambodia", "Phnum Pénh"): "Phnom Penh",
    ("Macau", "Macau"): "Aomen",
    ("Tibet", "Lhasa"): "Lasa",
    ("Ethiopia", "Addis Ababa"): "Addis Ababa",
    ("Ethiopia", "Addis Abeba"): "Addis Ababa",
    ("Colombia", "Bogotá"): "Bogota",
    ("Hong Kong", "Hong Kong"): "Hong Kong Island",
    ("Nigeria", "Lagos"): "Lagos",
    ("India", "Mumbai"): "Bombay",
    ("Israel", "Tel Aviv"): "Tel Aviv-Yafo",
    ("Panama", "Panama City"): "Panama",
    ("Guatemala", "Guatemala City"): "Guatemala",
    ("Uruguay", "Montevideo City"): "Montevideo",
    # Lebanon: English Tripoli vs geography.xml Tarabulus as-Sam (do not alias globally — Libya has Tripoli)
    ("Lebanon", "Tripoli"): "Tarabulus as-Sam",
    # SIM-524 UAT: club labels that are not exact CITY names in-country
    ("Bolivia", "Santa Cruz"): "Santa Cruz de la Sierra",
    ("Marshall Islands", "Majuro"): "Rita",  # atoll/state name; capital city is Rita
}

# Legacy / alternate city labels mapped to geography.xml CITY name within the team's country.
CITY_NAME_ALIASES: dict[str, str] = {
    "Saigon": "Ho Chi Minh City",
    "New Taipei City": "Taipei",
    "Yangon": "Rangoon",
    "Macau": "Aomen",
    "Lhasa": "Lasa",
    "Bogotá": "Bogota",
    "Bogota": "Bogota",
    "Hong Kong": "Hong Kong Island",
    "Eko": "Lagos",
    "Mumbai": "Bombay",
    "Tel Aviv": "Tel Aviv-Yafo",
    "Hill Country": "San Antonio",
    "Panama City": "Panama",
    "Guatemala City": "Guatemala",
    "Montevideo City": "Montevideo",
    # Guernsey capital: geography.xml uses abbreviated "St. Peter Port"
    "Saint Peter Port": "St. Peter Port",
    "St Peter Port": "St. Peter Port",
    # Unaccented São Tomé (accent stripping also covers this after nation resolve)
    "Sao Tome": "São Tomé",
    "Chattogram": "Chattagam",  # Bangladesh
    # SIM-524: legacy OOTP spellings → modern geography.xml names
    "Phnum Pénh": "Phnom Penh",
    "Addis Abeba": "Addis Ababa",
    "Asgabat": "Ashgabat",
    "Nur-Sultan": "Astana",
    "Qurgonteppa": "Bokhtar",
    "Samarkand": "Samarqand",
    "Buhoro": "Bukhara",
    "Tanger": "Tangier",  # Morocco
}


def team_city_label(team: Team) -> str:
    """Return the primary city label for display (capital for national teams)."""
    if is_national_team(team):
        return nation_capital_city(team.country) or team.country
    policy = getattr(team, "home_venue_policy", None) or "own"
    if policy != "own":
        return ""
    return (team.city or team.name or "").strip()


def parse_home_cities(city_label: str) -> list[str]:
    """Split a multi-city club label like 'San Antonio / Austin' into home venues."""
    if MULTI_CITY_SEPARATOR not in city_label:
        return []
    return [part.strip() for part in city_label.split(MULTI_CITY_SEPARATOR) if part.strip()]


def team_home_cities(team: Team) -> list[str]:
    """Return list of home cities for multi-city clubs; empty for national teams."""
    if is_national_team(team):
        return []
    return parse_home_cities(team_city_label(team))


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _normalize_label(value: str) -> str:
    """Accent-insensitive label key; also folds &/and and St./Saint."""
    text = _strip_accents(value.strip()).lower()
    text = text.replace("&", " and ")
    text = _ST_ABBREV_RE.sub("saint", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def _geography_xml_path():
    """Resolved geography.xml path (primary, else fallback)."""
    settings = get_settings()
    geography_path = settings.geography_xml_path
    if not geography_path.exists():
        geography_path = settings.fallback_geography_xml_path
    return geography_path


def _geography_mtime() -> float:
    """File mtime for cache invalidation when geography.xml is edited on disk."""
    path = _geography_xml_path()
    try:
        return path.stat().st_mtime if path.exists() else 0.0
    except OSError:
        return 0.0


@lru_cache(maxsize=4)
def _nation_name_by_normalized_cached(mtime: float) -> dict[str, str]:
    """Map normalized nation label -> geography.xml NATION name."""
    return {_normalize_label(name): name for name in _cities_by_nation()}


def _nation_name_by_normalized() -> dict[str, str]:
    return _nation_name_by_normalized_cached(_geography_mtime())


def _resolve_nation_name(country: str) -> str:
    stripped = country.strip()
    if stripped in NATION_GEOGRAPHY_ALIASES:
        return NATION_GEOGRAPHY_ALIASES[stripped]
    if stripped in NATION_NAME_ALIASES and stripped in _cities_by_nation():
        return stripped
    aliased = NATION_NAME_ALIASES.get(stripped, stripped)
    if aliased in _cities_by_nation():
        return aliased
    # Fold accents / & vs and / St. vs Saint so common spellings still resolve.
    return _nation_name_by_normalized().get(_normalize_label(aliased), aliased)


def _resolve_geography_target(country: str, city: str) -> tuple[str, str]:
    stripped_country = country.strip()
    stripped_city = city.strip()
    override = CITY_GEOGRAPHY_OVERRIDES.get((stripped_country, stripped_city))
    if isinstance(override, tuple):
        return override[0], override[1]
    if isinstance(override, str):
        return _resolve_nation_name(stripped_country), override

    nation = _resolve_nation_name(stripped_country)
    geo_city = CITY_NAME_ALIASES.get(stripped_city, stripped_city)
    return nation, geo_city


def _city_lookup_candidates(city: str) -> list[str]:
    """Spellings to try for a city label, including reverse SIM-524 aliases.

    Keeps modern club labels resolvable even if geography.xml still has a legacy
    spelling (and vice versa) by trying both sides of CITY_NAME_ALIASES.
    """
    stripped = city.strip()
    candidates: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        if value and value not in seen:
            seen.add(value)
            candidates.append(value)

    add(stripped)
    aliased = CITY_NAME_ALIASES.get(stripped)
    if aliased:
        add(aliased)
    for legacy, modern in CITY_NAME_ALIASES.items():
        if stripped == modern:
            add(legacy)
    return candidates


@lru_cache(maxsize=4)
def _nation_capital_cities_cached(mtime: float) -> dict[str, str]:
    """Map geography nation name -> capital city name (from NATION capid)."""
    geography_path = _geography_xml_path()

    city_names: dict[str, str] = {}
    nation_capids: dict[str, str] = {}
    current_nation: str | None = None

    for event, elem in ET.iterparse(geography_path, events=("start", "end")):
        if event == "start" and elem.tag == "NATION":
            current_nation = elem.attrib.get("name")
            capid = elem.attrib.get("capid")
            if current_nation and capid:
                nation_capids[current_nation] = capid
            continue

        if event == "end" and elem.tag == "CITY":
            city_id = elem.attrib.get("id")
            city_name = elem.attrib.get("name")
            if city_id and city_name:
                city_names[city_id] = city_name
            elem.clear()
            continue

        if event == "end" and elem.tag == "NATION":
            elem.clear()

    return {
        nation: city_names[capid]
        for nation, capid in nation_capids.items()
        if capid in city_names
    }


def _nation_capital_cities() -> dict[str, str]:
    return _nation_capital_cities_cached(_geography_mtime())


def nation_capital_city(country: str) -> str | None:
    """Look up a nation's capital city name from geography.xml."""
    if not country:
        return None
    nation = _resolve_nation_name(country.strip())
    return _nation_capital_cities().get(nation)


@lru_cache(maxsize=4)
def _place_index_cached(mtime: float) -> dict:
    """Parse geography.xml: cities by nation, nation abbrs, and city regions."""
    geography_path = _geography_xml_path()

    cities_by_nation: dict[str, set[str]] = {}
    nation_abbr: dict[str, str] = {}
    city_region: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    # First geography city for each accent-folded label. Same winner as a
    # linear scan, without folding every city on every team lookup (SIM-334).
    normalized_cities: dict[str, dict[str, str]] = {}
    # Club labels sometimes use a STATE/atoll name (Majuro, Santa Cruz). Map
    # normalized state label -> (largest CITY, pop) for that nation/state.
    state_primary_meta: dict[str, dict[str, tuple[str, int]]] = {}
    current_nation: str | None = None
    current_region_abbr: str | None = None
    current_region_name: str | None = None

    for event, elem in ET.iterparse(geography_path, events=("start", "end")):
        if event == "start" and elem.tag == "NATION":
            current_nation = elem.attrib.get("name")
            if current_nation:
                cities_by_nation.setdefault(current_nation, set())
                abbr = (elem.attrib.get("abbr") or "").strip()
                if abbr:
                    nation_abbr[current_nation] = abbr
            continue

        if event == "start" and elem.tag == "STATE":
            current_region_abbr = (elem.attrib.get("abbr") or "").strip() or None
            current_region_name = (elem.attrib.get("name") or "").strip() or None
            continue

        if event == "end" and elem.tag == "STATE":
            current_region_abbr = None
            current_region_name = None
            elem.clear()
            continue

        if event == "end" and elem.tag == "CITY" and current_nation:
            city_name = elem.attrib.get("name")
            if city_name:
                cities_by_nation.setdefault(current_nation, set()).add(city_name)
                normalized_cities.setdefault(current_nation, {}).setdefault(
                    _normalize_label(city_name),
                    city_name,
                )
                try:
                    pop = int(float(elem.attrib.get("pop") or 0))
                except ValueError:
                    pop = 0
                key = (current_nation, city_name)
                existing = city_region.get(key)
                if existing is None or pop > existing[2]:
                    city_region[key] = (current_region_abbr, current_region_name, pop)
                if current_region_name:
                    state_key = _normalize_label(current_region_name)
                    nation_states = state_primary_meta.setdefault(current_nation, {})
                    prior = nation_states.get(state_key)
                    if prior is None or pop > prior[1]:
                        nation_states[state_key] = (city_name, pop)
            elem.clear()
            continue

        if event == "end" and elem.tag == "NATION":
            current_nation = None
            current_region_abbr = None
            current_region_name = None
            elem.clear()

    state_primary_city = {
        nation: {state: city for state, (city, _pop) in states.items()}
        for nation, states in state_primary_meta.items()
    }

    return {
        "cities_by_nation": cities_by_nation,
        "nation_abbr": nation_abbr,
        "city_region": city_region,
        "normalized_cities": normalized_cities,
        "state_primary_city": state_primary_city,
    }


def _place_index() -> dict:
    """Geography index, refreshed when geography.xml’s mtime changes."""
    return _place_index_cached(_geography_mtime())


def _cities_by_nation() -> dict[str, set[str]]:
    return _place_index()["cities_by_nation"]


def resolve_team_city(country: str, city: str) -> tuple[str | None, bool]:
    """Return (geography city name or None, matched_in_geography)."""
    if not city:
        return None, False

    cities = parse_home_cities(city)
    if cities:
        resolved = [_resolve_single_city(country, part) for part in cities]
        if all(matched for _, matched in resolved):
            return resolved[0][0], True
        return None, False

    return _resolve_single_city(country, city)


def _resolve_single_city(country: str, city: str) -> tuple[str | None, bool]:
    if not city:
        return None, False

    nation, query = _resolve_geography_target(country, city)
    index = _place_index()
    nation_cities = index["cities_by_nation"].get(nation, set())
    normalized = index["normalized_cities"].get(nation, {})
    state_primary = index["state_primary_city"].get(nation, {})

    # Prefer exact / aliased CITY matches; then STATE/atoll labels (SIM-524).
    candidates: list[str] = []
    seen: set[str] = set()
    for value in (*_city_lookup_candidates(query), *_city_lookup_candidates(city)):
        if value not in seen:
            seen.add(value)
            candidates.append(value)

    for candidate in candidates:
        if candidate in nation_cities:
            return candidate, True
        found = normalized.get(_normalize_label(candidate))
        if found:
            return found, True

    for candidate in candidates:
        state_city = state_primary.get(_normalize_label(candidate))
        if state_city:
            return state_city, True

    return None, False


def nation_abbreviation(country: str | None) -> str | None:
    """Return the geography.xml nation abbreviation for a country label."""
    if not country or not str(country).strip():
        return None
    nation = _resolve_nation_name(str(country).strip())
    return _place_index()["nation_abbr"].get(nation)


def _lookup_city_region(nation: str, city: str) -> tuple[str | None, str | None]:
    index = _place_index()
    direct = index["city_region"].get((nation, city))
    if direct:
        return direct[0], direct[1]
    canonical = index["normalized_cities"].get(nation, {}).get(_normalize_label(city))
    if not canonical:
        return None, None
    found = index["city_region"].get((nation, canonical))
    if found:
        return found[0], found[1]
    return None, None


def format_location_label(
    *,
    city: str | None,
    region_abbreviation: str | None = None,
    country_abbreviation: str | None = None,
    country: str | None = None,
) -> str:
    """Join city, region abbr, and country abbr, skipping empty or duplicate region."""
    parts: list[str] = []
    if city:
        parts.append(city)
    region = (region_abbreviation or "").strip()
    country_abbr = (country_abbreviation or "").strip()
    if region and region != country_abbr:
        parts.append(region)
    if country_abbr:
        parts.append(country_abbr)
    elif country:
        parts.append(country)
    return ", ".join(parts)


def resolve_city_place(country: str, city: str) -> dict:
    """Resolve a city to region/country abbreviations for display."""
    resolved, matched = resolve_team_city(country, city)
    country_abbr = nation_abbreviation(country)
    region_abbr = None
    region_name = None
    if matched and resolved:
        nation = _resolve_nation_name(country.strip())
        region_abbr, region_name = _lookup_city_region(nation, resolved)
    return {
        "city": resolved if matched else None,
        "matched": matched,
        "region_abbreviation": region_abbr,
        "region_name": region_name,
        "country_abbreviation": country_abbr,
    }


def _place_fields(country: str | None, resolved_city: str | None = None) -> dict:
    country_abbr = nation_abbreviation(country)
    region_abbr = None
    region_name = None
    if country and resolved_city:
        nation = _resolve_nation_name(country.strip())
        region_abbr, region_name = _lookup_city_region(nation, resolved_city)
    return {
        "region_abbreviation": region_abbr,
        "region_name": region_name,
        "country_abbreviation": country_abbr,
    }


def team_location_fields(team: Team) -> dict:
    """Build city, home_cities, and location_label fields for API responses."""
    if is_national_team(team):
        capital = nation_capital_city(team.country)
        place = _place_fields(team.country, capital)
        return {
            "city": capital,
            "home_cities": None,
            "home_venue_policy": "own",
            "city_geography_match": True,
            **place,
            "location_label": (
                format_location_label(
                    city=capital,
                    region_abbreviation=place["region_abbreviation"],
                    country_abbreviation=place["country_abbreviation"],
                    country=team.country,
                )
                if capital
                else (place["country_abbreviation"] or team.country)
            ),
        }

    policy = getattr(team, "home_venue_policy", None) or "own"
    if policy == "opponent":
        place = _place_fields(team.country)
        return {
            "city": None,
            "home_cities": None,
            "home_venue_policy": "opponent",
            "city_geography_match": True,
            **place,
            "location_label": "Opponent stadiums",
        }
    if policy == "neutral":
        place = _place_fields(team.country)
        return {
            "city": None,
            "home_cities": None,
            "home_venue_policy": "neutral",
            "city_geography_match": True,
            **place,
            "location_label": "Neutral site",
        }

    display_city = team_city_label(team)
    home_cities = team_home_cities(team)
    resolved, matched = resolve_team_city(team.country, display_city)
    place = _place_fields(team.country, resolved if matched else None)
    return {
        "city": display_city,
        "home_cities": home_cities or None,
        "home_venue_policy": "own",
        "city_geography_match": matched,
        **place,
        "location_label": format_location_label(
            city=display_city,
            region_abbreviation=place["region_abbreviation"],
            country_abbreviation=place["country_abbreviation"],
            country=team.country,
        ),
    }


def list_unmatched_club_cities(teams: list[Team]) -> list[dict]:
    """Find club teams whose city labels do not match geography.xml."""
    unmatched: list[dict] = []
    for team in teams:
        if is_national_team(team):
            continue
        if (getattr(team, "home_venue_policy", None) or "own") != "own":
            continue
        city_label = team_city_label(team)
        if not city_label:
            continue
        _, matched = resolve_team_city(team.country, city_label)
        if not matched:
            unmatched.append(
                {
                    "team_id": team.id,
                    "city": city_label,
                    "country": team.country,
                    "abbreviation": team.abbreviation,
                }
            )
    return unmatched


def list_geography_cities(
    *,
    country: str | None = None,
    query: str | None = None,
    limit: int | None = 100,
    country_abbreviations: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Return geography.xml cities for authoring searchable selects.

    When ``country`` is set and ``query`` is empty, returns every city in that
    nation (ignores ``limit``). Otherwise filters by substring match and applies
    ``limit``. Labels use ``"<city>, <region abr>, <country abr>"`` when abbreviations are known.
    """
    cities_by_nation = _cities_by_nation()
    abbrs = country_abbreviations or {}
    index = _place_index()
    city_region = index["city_region"]
    nation_abbr_map = index["nation_abbr"]

    if country and country.strip():
        nation = _resolve_nation_name(country.strip())
        nation_cities = {nation: cities_by_nation.get(nation, set())}
    else:
        nation_cities = cities_by_nation

    needle = _normalize_label(query) if query and query.strip() else ""
    rows: list[dict[str, str]] = []

    for nation_name, city_names in nation_cities.items():
        abbr = (
            abbrs.get(nation_name)
            or abbrs.get(_resolve_nation_name(nation_name))
            or nation_abbr_map.get(nation_name)
            or ""
        )
        for city_name in city_names:
            region_entry = city_region.get((nation_name, city_name))
            region_abbr, region_name = (region_entry[0], region_entry[1]) if region_entry else (None, None)
            if needle:
                city_hit = needle in _normalize_label(city_name)
                nation_hit = needle in _normalize_label(nation_name)
                abbr_hit = bool(abbr) and needle in _normalize_label(abbr)
                region_hit = bool(region_abbr) and needle in _normalize_label(region_abbr)
                if not (city_hit or nation_hit or abbr_hit or region_hit):
                    continue
            label = format_location_label(
                city=city_name,
                region_abbreviation=region_abbr,
                country_abbreviation=abbr or None,
                country=nation_name,
            )
            rows.append(
                {
                    "city": city_name,
                    "country": nation_name,
                    "country_abbreviation": abbr,
                    "region_abbreviation": region_abbr or "",
                    "region_name": region_name or "",
                    "label": label,
                }
            )

    rows.sort(key=lambda row: (row["city"].casefold(), row["country"].casefold()))

    # Full country lists stay uncapped so the UI can filter client-side.
    if country and country.strip() and not needle:
        return rows

    if limit is not None and limit > 0:
        return rows[:limit]
    return rows
