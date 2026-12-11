from __future__ import annotations

"""
FILE GUIDE — tournament host city pools
=======================================
Canonical tournament host city pools (city/country keys match ballpark seed data).

What this file does:
    Lists which cities host international and regional tournaments. Maps display
    labels to ballpark database keys and defines rotation (per game, yearly, etc.).

Who calls it:
    ballpark_seed_data.py, seed repair, and tournament creation when setting host_cities.

Key concepts:
    - HOST_CITY_ALIASES: fixes spelling differences between UI labels and ballparks.tsv.
    - HOME_BALLPARK_TOURNAMENT_ABBRS: playoffs use home team stadiums, not neutral sites.
"""

# User-facing labels -> (city, country) stored on games / ballparks
HOST_CITY_ALIASES: dict[str, tuple[str, str]] = {
    "Washington DC": ("Washington", "USA"),
    "Ho Chi Minh City": ("Saigon", "Vietnam"),
    "Kuala Lumper": ("Kuala Lumpur", "Malaysia"),
    "Phnon Penh": ("Phnom Penh", "Cambodia"),
    "Phnum Pénh": ("Phnom Penh", "Cambodia"),
    "Taipei": ("New Taipei City", "Chinese Taipei"),
    "Sao Paulo": ("São Paulo", "Brazil"),
    "Rio de Janerio": ("Rio de Janeiro", "Brazil"),
    "Asuncion": ("Asunción", "Paraguay"),
    "Montevideo": ("Montevideo City", "Uruguay"),
    "Bogota": ("Bogotá", "Colombia"),
    "San Jose (Costa Rica)": ("San Jose", "Costa Rica"),
}


def host_city(label: str, country: str) -> tuple[str, str]:
    """Resolve a display label to (city, country) keys used in ballpark data."""
    return HOST_CITY_ALIASES.get(label, (label, country))


def host_cities(*entries: tuple[str, str], rotation: str = "per_event") -> dict:
    """Build a host_cities + host_city_rotation config fragment for a tournament spec."""
    return {
        "host_cities": [{"city": city, "country": country} for city, country in entries],
        "host_city_rotation": rotation,
    }


def _pool(entries: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return entries


# --- Regional club-city pools (match league home cities) ---

ESL_HOSTS = _pool(
    [
        host_city("Berlin", "Germany"),
        host_city("Moscow", "Russia"),
        host_city("Warsaw", "Poland"),
        host_city("Prague", "Czechia"),
        host_city("Athens", "Greece"),
        host_city("London", "England"),
        host_city("Amsterdam", "Netherlands"),
        host_city("Rome", "Italy"),
        host_city("Paris", "France"),
        host_city("Madrid", "Spain"),
    ]
)

ABC_HOSTS = _pool(
    [
        host_city("Lagos", "Nigeria"),
        host_city("Cairo", "Egypt"),
        host_city("Tunis", "Tunisia"),
        host_city("Accra", "Ghana"),
        host_city("Casablanca", "Morocco"),
        host_city("Johannesburg", "South Africa"),
        host_city("Addis Ababa", "Ethiopia"),
        host_city("Nairobi", "Kenya"),
        host_city("Kinshasa", "Democratic Republic of the Congo"),
        host_city("Dar es Salaam", "Tanzania"),
    ]
)

BFA_HOSTS = _pool(
    [
        host_city("Mumbai", "India"),
        host_city("New Delhi", "India"),
        host_city("Karachi", "Pakistan"),
        host_city("Dhaka", "Bangladesh"),
        host_city("Tehran", "Iran"),
        host_city("Dubai", "United Arab Emirates"),
        host_city("Tel Aviv", "Israel"),
        host_city("Baghdad", "Iraq"),
        host_city("Riyadh", "Saudi Arabia"),
        host_city("Doha", "Qatar"),
    ]
)

NABL_HOSTS = _pool(
    [
        host_city("New York", "USA"),
        host_city("Washington DC", "USA"),
        host_city("Toronto", "Canada"),
        host_city("Montreal", "Canada"),
        host_city("Syracuse", "USA"),
        host_city("Chicago", "USA"),
        host_city("Los Angeles", "USA"),
        host_city("Seattle", "USA"),
        host_city("Vancouver", "Canada"),
        host_city("Austin", "USA"),
        host_city("San Antonio", "USA"),
    ]
)

PBL_HOSTS = _pool(
    [
        host_city("Sydney", "Australia"),
        host_city("Jakarta", "Indonesia"),
        host_city("Port Moresby", "Papua New Guinea"),
        host_city("Ho Chi Minh City", "Vietnam"),
        host_city("Bangkok", "Thailand"),
        host_city("Kuala Lumper", "Malaysia"),
        host_city("Phnon Penh", "Cambodia"),
        host_city("Yangon", "Myanmar"),
        host_city("Manila", "Philippines"),
        host_city("Auckland", "New Zealand"),
    ]
)

TAL_HOSTS = _pool(
    [
        host_city("Tokyo", "Japan"),
        host_city("Seoul", "South Korea"),
        host_city("Beijing", "China"),
        host_city("Hong Kong", "Hong Kong"),
        host_city("Ulaanbaatar", "Mongolia"),
        host_city("Pyongyang", "North Korea"),
        host_city("Macau", "Macau"),
        host_city("Taipei", "Chinese Taipei"),
        host_city("Lhasa", "Tibet"),
        host_city("Kathmandu", "Nepal"),
    ]
)

CCAA_HOSTS = _pool(
    [
        host_city("Mexico City", "Mexico"),
        host_city("Monterrey", "Mexico"),
        host_city("Tegucigalpa", "Honduras"),
        host_city("Guatemala City", "Guatemala"),
        host_city("Managua", "Nicaragua"),
        host_city("San Jose (Costa Rica)", "Costa Rica"),
        host_city("Panama City", "Panama"),
        host_city("Santo Domingo", "Dominican Republic"),
        host_city("San Juan", "Puerto Rico"),
        host_city("Havana", "Cuba"),
    ]
)

LSAB_HOSTS = _pool(
    [
        host_city("Caracas", "Venezuela"),
        host_city("Bogota", "Colombia"),
        host_city("Lima", "Peru"),
        host_city("Santiago", "Chile"),
        host_city("Quito", "Ecuador"),
        host_city("Sao Paulo", "Brazil"),
        host_city("Buenos Aires", "Argentina"),
        host_city("Rio de Janerio", "Brazil"),
        host_city("Asuncion", "Paraguay"),
        host_city("Montevideo", "Uruguay"),
    ]
)


def world_cup_host_pool() -> list[tuple[str, str]]:
    """All club-city host markets, one entry per region (no duplicate blocks)."""
    return (
        ESL_HOSTS
        + ABC_HOSTS
        + BFA_HOSTS
        + NABL_HOSTS
        + PBL_HOSTS
        + TAL_HOSTS
        + CCAA_HOSTS
        + LSAB_HOSTS
    )


def _entries(pool: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"city": city, "country": country} for city, country in pool]


TOURNAMENT_HOST_CONFIG: dict[str, dict] = {
    # GAC + league playoffs: no entry → home-team ballpark
    "WC": {
        "host_cities": _entries(world_cup_host_pool()),
        "host_city_rotation": "per_event",
    },
    "WBC": {
        "host_cities": _entries(world_cup_host_pool()),
        "host_city_rotation": "yearly",
    },
    "EURO": host_cities(*ESL_HOSTS, rotation="per_game"),
    "AFRC": host_cities(*ABC_HOSTS, rotation="per_game"),
    "WAC": host_cities(*BFA_HOSTS, rotation="per_game"),
    "AMRC": host_cities(*NABL_HOSTS, rotation="per_game"),
    "PIL": host_cities(*PBL_HOSTS, rotation="per_game"),
    "BT": host_cities(*TAL_HOSTS, rotation="per_game"),
    "MAC": host_cities(*CCAA_HOSTS, rotation="per_game"),
    "USAP": host_cities(*LSAB_HOSTS, rotation="per_game"),
}

# Tournaments that must never use host-city override (home team / series home).
HOME_BALLPARK_TOURNAMENT_ABBRS = frozenset({"GAC", "WCC", "PBLP", "TALP", "ESLP", "ABCP", "BFAP", "NABLP", "CCAAP", "LSABP"})
