from __future__ import annotations

"""
FILE GUIDE — static league and tournament definitions
=====================================================
What this file does:
    Contains the master list of leagues, teams, schedules, relegation rules, and
    tournament specs for the fictional baseball world. The *active* seed is a
    WWF commissioner start: no club leagues; World Cup seed deferred until
    redesigned for 256 nations. The full authored universe is preserved as
    TEMPLATE_LEAGUE_SPECS / TEMPLATE_TOURNAMENT_SPECS for reference when you
    expand the world via Create League / Tournament.

Who calls it:
    seed.py and postseason_seed.py read LEAGUE_SPECS, RELEGATION_RULES, and
    TOURNAMENT_SPECS to populate the database.

Key concepts:
    - team() helper: builds one team dict (city, nickname, abbreviation, country).
    - STANDARD_CLUB_SCHEDULE: 100-game template for 10-team / 2-division leagues.
    - TEMPLATE_*: full designed world (8 leagues + cups/playoffs/GAC/WBC; WC gated).
    - PRO_REG_LAB_* / SUPER_TEST_RELEGATION_RULES: Phase 3 Super Test structure labs (SIM-389).
    - LEAGUE_SPECS / TOURNAMENT_SPECS: what actually seeds (empty by default).
"""

import copy
import math
import os
from contextlib import contextmanager
from typing import Iterator

from backend.enums import LeagueLevel, LeagueRegion, LeagueType
from backend.region_data import nation_id_by_name, nation_source_ids_for_league_region

def team(name: str, nick_name: str, abbreviation: str, country: str, subleague: str = "Main", division: str = "Main", city: str | None = None) -> dict:
    """Build one team specification dict for LEAGUE_SPECS (city defaults to name)."""
    return {
        "name": name,
        "nick_name": nick_name,
        "abbreviation": abbreviation,
        "country": country,
        "city": city or name,
        "subleague": subleague,
        "division": division,
    }


# --- Section: Schedule templates ---

# 10-team leagues: 5 per division → 15×4 divisional + 8×5 inter-division = 100 games.
STANDARD_CLUB_SCHEDULE = {
    "config_type": "by_opponent_class",
    "games_vs_division": 15,
    "games_vs_same_subleague": 8,
    "games_vs_other_subleague": 0,
}

# Flat / irregular lab leagues: fixed total keeps schedule generation simple.
FLAT_CLUB_SCHEDULE = {
    "config_type": "total_games",
    "total_games": 100,
}

# --- Section: League definitions ---

LEAGUE_SPECS: list[dict] = [
    {
        "name": "Pacific Baseball League",
        "abbreviation": "PBL",
        "region": LeagueRegion.PACIFIC,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 5,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"PBL": ["Archipelago", "Peninsula"]},
        "teams": [
            team("Sydney", "Blue Sox", "SBS", "Australia", "PBL", "Archipelago"),
            team("Auckland", "Tuatara", "ACK", "New Zealand", "PBL", "Archipelago"),
            team("Manila", "Sunkings", "MSK", "Philippines", "PBL", "Archipelago"),
            team("Jakarta", "Monsoons", "JAK", "Indonesia", "PBL", "Archipelago"),
            team("Saigon", "Sparks", "SAI", "Vietnam", "PBL", "Peninsula"),
            team("Bangkok", "Yakshas", "BGK", "Thailand", "PBL", "Peninsula"),
            team("Kuala Lumpur", "Tigers", "KUL", "Malaysia", "PBL", "Peninsula"),
            team("Phnom Penh", "Blue Dragons", "PPH", "Cambodia", "PBL", "Peninsula", city="Phnom Penh"),
            team("Yangon", "United", "YNG", "Myanmar", "PBL", "Peninsula"),
            team("Port Moresby", "Vipers", "PMV", "Papua New Guinea", "PBL", "Archipelago"),
        ],
    },
    {
        "name": "The Asia League",
        "abbreviation": "TAL",
        "region": LeagueRegion.EASTERN_ASIA,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 5,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"TAL": ["North", "South"]},
        "teams": [
            team("Tokyo", "Shoguns", "TKY", "Japan", "TAL", "North"),
            team("Beijing", "Guardian Lions", "BGL", "China", "TAL", "North"),
            team("Hong Kong", "Kites", "HKK", "Hong Kong", "TAL", "South"),
            team("Seoul", "Reapers", "SEO", "South Korea", "TAL", "North"),
            team("New Taipei City", "Magpies", "NTC", "Chinese Taipei", "TAL", "South"),
            team("Ulaanbaatar", "Nomads", "ULB", "Mongolia", "TAL", "North"),
            team("Macau", "Gold", "MCU", "Macau", "TAL", "South"),
            team("Kathmandu", "Yeti", "YETI", "Nepal", "TAL", "South"),
            team("Pyongyang", "Chollima", "PYG", "North Korea", "TAL", "North"),
            team("Lhasa", "Mountaineers", "LHA", "Tibet", "TAL", "South")
        ],
    },
    {
        "name": "European Super League",
        "abbreviation": "ESL",
        "region": LeagueRegion.EUROPE,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 10,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"ESL": ["East", "West"]},
        "teams": [
            team("London", "Rippers", "LON", "England", "ESL", "West"),
            team("Amsterdam", "Leafs", "AMS", "Netherlands", "ESL", "West"),
            team("Rome", "Emperors", "ROM", "Italy", "ESL", "West"),
            team("Berlin", "Bears", "BER", "Germany", "ESL", "East"),
            team("Paris", "Chat Noir", "PAR", "France", "ESL", "West"),
            team("Moscow", "Blizzard", "MOS", "Russia", "ESL", "East"),
            team("Warsaw", "Schaby", "WAR", "Poland", "ESL", "East"),
            team("Madrid", "Matadors", "MAD", "Spain", "ESL", "West"),
            team("Prague", "Dragons", "PRG", "Czechia", "ESL", "East"),
            team("Athens", "Philosophers", "ATH", "Greece", "ESL", "East"),
        ],
    },
    {
        "name": "African Baseball Confederation",
        "abbreviation": "ABC",
        "region": LeagueRegion.AFRICA,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 10,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"ABC": ["Desert", "Safari"]},
        "teams": [
            team("Eko", "Athletics", "EKO", "Nigeria", "ABC", "Desert", city="Lagos"),
            team("Cairo", "Scarabs", "CAI", "Egypt", "ABC", "Desert"),
            team("Johannesburg", "Kudu", "JHB", "South Africa", "ABC", "Safari"),
            team("Addis Ababa", "Lions", "AAL", "Ethiopia", "ABC", "Safari"),
            team("Nairobi", "Cheetaz", "NAR", "Kenya", "ABC", "Safari"),
            team("Kinshasa", "Léopards", "KIN", "Democratic Republic of the Congo", "ABC", "Safari"),
            team("Dar es Salaam", "Giraffes", "DES", "Tanzania", "ABC", "Safari"),
            team("Tunis", "Saracens", "TUN", "Tunisia", "ABC", "Desert"),
            team("Accra", "Black Stars", "ABS", "Ghana", "ABC", "Desert"),
            team("Casablanca", "Camels", "CAS", "Morocco", "ABC", "Desert"),
        ],
    },
    {
        "name": "Baseball Federation of Asia",
        "abbreviation": "BFA",
        "region": LeagueRegion.WESTERN_ASIA,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 10,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"BFA": ["Ocean", "Gulf"]},
        "teams": [
            team("Mumbai", "Directors", "MUM", "India", "BFA", "Ocean"),
            team("New Delhi", "Metropolitan Club", "NDMC", "India", "BFA", "Ocean"),
            team("Karachi", "Seafarers", "KAR", "Pakistan", "BFA", "Ocean"),
            team("Dhaka", "Mammoths", "DHK", "Bangladesh", "BFA", "Ocean"),
            team("Tehran", "Immortals", "TEH", "Iran", "BFA", "Ocean"),
            team("Dubai", "Oilers", "DUB", "United Arab Emirates", "BFA", "Gulf"),
            team("Tel Aviv", "Lightning", "TEL", "Israel", "BFA", "Gulf"),
            team("Baghdad", "Lamassu", "BAG", "Iraq", "BFA", "Gulf"),
            team("Riyadh", "Falcons", "RIY", "Saudi Arabia", "BFA", "Gulf"),
            team("Doha", "Pearls", "DOHA", "Qatar", "BFA", "Gulf")
        ],
    },
    {
        "name": "North American Baseball League",
        "abbreviation": "NABL",
        "region": LeagueRegion.ANGLO_AMERICA,   
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 10,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"NABL": ["East", "West"]},
        "teams": [
            team("New York", "Liberty", "NYL", "USA", "NABL", "East"),
            team("Chicago", "Blue Collars", "CBC", "USA", "NABL", "West"),
            team("Los Angeles", "Angels", "LAA", "USA", "NABL", "West"),
            team("Washington", "Grays", "WAS", "USA", "NABL", "East"),
            team("Seattle", "AquaSox", "SEA", "USA", "NABL", "West"),
            team("Hill Country", "Skyhawks", "HCS", "USA", "NABL", "West", city="San Antonio / Austin"),
            team("Toronto", "Maple Leafs", "TML", "Canada", "NABL", "East"),
            team("Montreal", "Expos", "MTL", "Canada", "NABL", "East"),
            team("Vancouver", "Salmon Kings", "VSK", "Canada", "NABL", "West"),
            team("Haudenosaunee", "Arrows", "HAU", "First Nations", "NABL", "East", city="Syracuse"),
        ],
    },
    {
        "name": "Caribbean Central American Association",
        "abbreviation": "CCAA",
        "region": LeagueRegion.CENTRAL_AMERICA_AND_CARIBBEAN,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 10,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"CCAA": ["Inland", "Coastal"]},
        "teams": [
            team("Mexico City", "Chupacabras", "MEX", "Mexico", "CCAA", "Inland"),
            team("Monterrey", "Mariposas", "MTR", "Mexico", "CCAA", "Inland"),
            team("Tegucigalpa", "Jaguars", "TGU", "Honduras", "CCAA", "Inland"),
            team("San Jose", "Sloths", "SJS", "Costa Rica", "CCAA", "Coastal"),
            team("Panama City", "Marauders", "PCM", "Panama", "CCAA", "Coastal"),
            team("Guatemala City", "Ocelotes", "GCM", "Guatemala", "CCAA", "Inland"),
            team("Managua", "Mariners", "MNG", "Nicaragua", "CCAA", "Inland"),
            team("Santo Domingo", "Astronomos", "SDO", "Dominican Republic", "CCAA", "Coastal"),
            team("San Juan", "Garitas", "SJG", "Puerto Rico", "CCAA", "Coastal"),
            team("Havana", "Sugar Kings", "HAV", "Cuba", "CCAA", "Coastal"),
        ],
    },
    {
        "name": "Liga SudAmericana de Béisbol",
        "abbreviation": "LSAB",
        "region": LeagueRegion.SOUTH_AMERICA,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 10,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"LSAB": ["Andes", "Amazon"]},
        "teams": [
            team("São Paulo", "Peacocks", "SÃO", "Brazil", "LSAB", "Amazon"),
            team("Buenos Aires", "Gauchos", "BAG", "Argentina", "LSAB", "Amazon"),
            team("Caracas", "Rojos", "CAR", "Venezuela", "LSAB", "Andes"),
            team("Bogotá", "Condors", "BOG", "Colombia", "LSAB", "Andes"),
            team("Rio de Janeiro", "Redeemers", "RIO", "Brazil", "LSAB", "Amazon"),
            team("Lima", "Gold Sox", "LGS", "Peru", "LSAB", "Andes"),
            team("Santiago", "Flamencos", "SNT", "Chile", "LSAB", "Andes"),
            team("Asunción", "Armadillos", "ASU", "Paraguay", "LSAB", "Amazon"),
            team("Quito", "Cinchonas", "QUI", "Ecuador", "LSAB", "Andes"),
            team("Montevideo City", "Torque", "MCT", "Uruguay", "LSAB", "Amazon"),
        ],
    }
]

# --- SIM-389 Phase 3: Pro/reg structure lab (Super Test only) ---
# Eight-league / `full` profile stays the 8 Top clubs with empty RELEGATION_RULES.
# Super Test mutates NABL into a true 2-subleague layout and appends these labs.

PRO_REG_LAB_LEAGUE_SPECS: list[dict] = [
    # S-01: flat Top ↔ flat High (single implicit table; names = abbr).
    {
        "name": "Nordic League",
        "abbreviation": "NORD",
        "region": LeagueRegion.EUROPE,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.TOP,
        "uses_dh": True,
        "max_teams_per_division": 8,
        "schedule": FLAT_CLUB_SCHEDULE,
        "subleagues": {"NORD": ["NORD"]},
        "teams": [
            team("Stockholm", "Mjölnir", "STM", "Sweden", "NORD", "NORD"),
            team("Oslo", "Fjords", "OSL", "Norway", "NORD", "NORD"),
            team("Copenhagen", "Mermaids", "CPH", "Denmark", "NORD", "NORD"),
            team("Helsinki", "Saunas", "HEL", "Finland", "NORD", "NORD"),
            team("Reykjavik", "Volcanoes", "REY", "Iceland", "NORD", "NORD"),
            team("Bergen", "Bryggen", "BRG", "Norway", "NORD", "NORD"),
            team("Gothenburg", "Göta", "GOT", "Sweden", "NORD", "NORD"),
            team("Tampere", "Ilves", "TMP", "Finland", "NORD", "NORD"),
        ],
    },
    {
        "name": "Nordic League 2",
        "abbreviation": "NORD2",
        "region": LeagueRegion.EUROPE,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.HIGH,
        "uses_dh": True,
        "max_teams_per_division": 8,
        "schedule": FLAT_CLUB_SCHEDULE,
        "subleagues": {"NORD2": ["NORD2"]},
        "teams": [
            team("Aarhus", "Vikings", "AAR", "Denmark", "NORD2", "NORD2"),
            team("Malmö", "Öresund", "MAL", "Sweden", "NORD2", "NORD2"),
            team("Turku", "Archipelago", "TKU", "Finland", "NORD2", "NORD2"),
            team("Trondheim", "Nidaros", "TRD", "Norway", "NORD2", "NORD2"),
            team("Uppsala", "Carolinians", "UPS", "Sweden", "NORD2", "NORD2"),
            team("Odense", "Funen", "ODE", "Denmark", "NORD2", "NORD2"),
            team("Stavanger", "Oilers", "STV", "Norway", "NORD2", "NORD2"),
            team("Espoo", "Tapiola", "ESP", "Finland", "NORD2", "NORD2"),
        ],
    },
    # S-02: ESL (2 divisions) ↔ ESL2 (3 divisions) — division count imbalance + S-08 scoped rules.
    {
        "name": "European Super League 2",
        "abbreviation": "ESL2",
        "region": LeagueRegion.EUROPE,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.HIGH,
        "uses_dh": True,
        "max_teams_per_division": 4,
        "schedule": FLAT_CLUB_SCHEDULE,
        "subleagues": {"ESL2": ["North", "Central", "South"]},
        "teams": [
            team("Dublin", "Harpists", "DUB", "Ireland", "ESL2", "North"),
            team("Edinburgh", "Castles", "EDI", "Scotland", "ESL2", "North"),
            team("Glasgow", "Clyde", "GLA", "Scotland", "ESL2", "North"),
            team("Cardiff", "Dragons", "CDF", "Wales", "ESL2", "North"),
            team("Vienna", "Metrostars", "VIE", "Austria", "ESL2", "Central"),
            team("Budapest", "Danubians", "BUD", "Hungary", "ESL2", "Central"),
            team("Prague", "Bohemians", "PR2", "Czechia", "ESL2", "Central"),
            team("Warsaw", "Vistula", "WA2", "Poland", "ESL2", "Central"),
            team("Lisbon", "Navigators", "LIS", "Portugal", "ESL2", "South"),
            team("Zagreb", "Warthogs", "ZAG", "Croatia", "ESL2", "South"),
            team("Bucharest", "Dracula", "BUC", "Romania", "ESL2", "South"),
            team("Belgrade", "Kalemegdan", "BEG", "Serbia", "ESL2", "South"),
        ],
    },
    # S-03 companion: NABL2 has 1 subleague / 2 divisions while Super Test NABL has 2 subleagues.
    {
        "name": "North American Baseball League 2",
        "abbreviation": "NABL2",
        "region": LeagueRegion.ANGLO_AMERICA,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.HIGH,
        "uses_dh": True,
        "max_teams_per_division": 5,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"NABL2": ["North", "South"]},
        "teams": [
            team("Boston", "Union", "BOS", "USA", "NABL2", "North"),
            team("Detroit", "Motors", "DET", "USA", "NABL2", "North"),
            team("Ottawa", "Redblacks", "OTT", "Canada", "NABL2", "North"),
            team("Calgary", "Stampeders", "CGY", "Canada", "NABL2", "North"),
            team("Denver", "Tops", "DEN", "USA", "NABL2", "North"),
            team("Houston", "Gamblers", "HOU", "USA", "NABL2", "South"),
            team("Miami", "Gators", "MIA", "USA", "NABL2", "South"),
            team("Phoenix", "Suns", "PHX", "USA", "NABL2", "South"),
            team("Atlanta", "Peaches", "ATL", "USA", "NABL2", "South"),
            team("New Orleans", "Bayou", "NOS", "USA", "NABL2", "South"),
        ],
    },
    # S-04: balanced ladder contrast — LSAB (2 div) ↔ LSAB2 (2 div).
    {
        "name": "Liga SudAmericana de Béisbol 2",
        "abbreviation": "LSAB2",
        "region": LeagueRegion.SOUTH_AMERICA,
        "type": LeagueType.CLUB,
        "level": LeagueLevel.HIGH,
        "uses_dh": True,
        "max_teams_per_division": 5,
        "schedule": STANDARD_CLUB_SCHEDULE,
        "subleagues": {"LSAB2": ["Andes", "Amazon"]},
        "teams": [
            team("La Paz", "Cóndores", "LPZ", "Bolivia", "LSAB2", "Andes"),
            team("Medellín", "Paisas", "MED", "Colombia", "LSAB2", "Andes"),
            team("Cali", "Valley", "CAL", "Colombia", "LSAB2", "Andes"),
            team("Guayaquil", "Pacific", "GYE", "Ecuador", "LSAB2", "Andes"),
            team("Valparaíso", "Ports", "VAL", "Chile", "LSAB2", "Andes"),
            team("Recife", "Reefs", "REC", "Brazil", "LSAB2", "Amazon"),
            team("Salvador", "Bahia", "SSA", "Brazil", "LSAB2", "Amazon"),
            team("Curitiba", "Araucárias", "CWB", "Brazil", "LSAB2", "Amazon"),
            team("Rosario", "Central", "ROS", "Argentina", "LSAB2", "Amazon"),
            team("Córdoba", "Sierras", "CBA", "Argentina", "LSAB2", "Amazon"),
        ],
    },
]


def _nabl_super_test_spec(base: dict) -> dict:
    """Restructure NABL into 2 subleagues (S-03 imbalance vs NABL2; pods in Phase 4)."""
    spec = copy.deepcopy(base)
    spec["subleagues"] = {"East": ["Atlantic"], "West": ["Pacific"]}
    # Cross-subleague schedule so the 2-pod league still plays a full season.
    spec["schedule"] = {
        "config_type": "by_opponent_class",
        "games_vs_division": 18,
        "games_vs_same_subleague": 0,
        "games_vs_other_subleague": 6,
    }
    for row in spec["teams"]:
        if row["division"] == "East":
            row["subleague"] = "East"
            row["division"] = "Atlantic"
        else:
            row["subleague"] = "West"
            row["division"] = "Pacific"
    return spec


def build_super_test_league_specs() -> list[dict]:
    """Eight Top clubs (NABL mutated) + Phase 3 pro/reg labs + Phase 4 table-berth flags."""
    specs: list[dict] = []
    for base in TEMPLATE_LEAGUE_SPECS:
        if base["abbreviation"] == "NABL":
            specs.append(_nabl_super_test_spec(base))
        else:
            specs.append(copy.deepcopy(base))
    specs.extend(copy.deepcopy(PRO_REG_LAB_LEAGUE_SPECS))
    # P-06: LSAB has no postseason; table GAC berths replace winner + at-large (2 spots → 16 GAC).
    for spec in specs:
        if spec.get("abbreviation") == "LSAB":
            spec["gac_table_berth"] = {"enabled": True, "spots": 2}
            break
    return specs


# Eight-league / full profile: empty by design (commissioner authoring elsewhere).
TEMPLATE_RELEGATION_RULES: list[dict] = []

# Super Test Phase 3 ladders — league_scope or division-scoped top_n / bottom_n.
SUPER_TEST_RELEGATION_RULES: list[dict] = [
    # S-01 / S-05: flat NORD ↔ NORD2 (+ S-07 wildcard zone on promotion).
    {
        "from_league": "NORD",
        "to_league": "NORD2",
        "to_subleague": "NORD2",
        "to_division": "NORD2",
        "spots": 1,
        "rule_type": "bottom_n",
        "league_scope": True,
    },
    {
        "from_league": "NORD2",
        "to_league": "NORD",
        "to_subleague": "NORD",
        "to_division": "NORD",
        "spots": 1,
        "rule_type": "top_n",
        "league_scope": True,
        "include_wildcard": True,
        "wildcard_spots": 1,
    },
    # S-02 / S-08: ESL (2 div) ↔ ESL2 (3 div) — division-scoped moves; South is the extra ESL2 pod.
    {
        "from_league": "ESL",
        "from_subleague": "ESL",
        "from_division": "East",
        "to_league": "ESL2",
        "to_subleague": "ESL2",
        "to_division": "Central",
        "spots": 1,
        "rule_type": "bottom_n",
    },
    {
        "from_league": "ESL",
        "from_subleague": "ESL",
        "from_division": "West",
        "to_league": "ESL2",
        "to_subleague": "ESL2",
        "to_division": "North",
        "spots": 1,
        "rule_type": "bottom_n",
    },
    {
        "from_league": "ESL2",
        "from_subleague": "ESL2",
        "from_division": "North",
        "to_league": "ESL",
        "to_subleague": "ESL",
        "to_division": "West",
        "spots": 1,
        "rule_type": "top_n",
    },
    {
        "from_league": "ESL2",
        "from_subleague": "ESL2",
        "from_division": "Central",
        "to_league": "ESL",
        "to_subleague": "ESL",
        "to_division": "East",
        "spots": 1,
        "rule_type": "top_n",
    },
    # S-03: NABL (2 subleagues) ↔ NABL2 (1 subleague / 2 divisions).
    {
        "from_league": "NABL",
        "to_league": "NABL2",
        "to_subleague": "NABL2",
        "to_division": "North",
        "spots": 1,
        "rule_type": "bottom_n",
        "league_scope": True,
    },
    {
        "from_league": "NABL2",
        "to_league": "NABL",
        "to_subleague": "East",
        "to_division": "Atlantic",
        "spots": 1,
        "rule_type": "top_n",
        "league_scope": True,
    },
    # S-04 / S-05: balanced LSAB ↔ LSAB2.
    {
        "from_league": "LSAB",
        "to_league": "LSAB2",
        "to_subleague": "LSAB2",
        "to_division": "Andes",
        "spots": 1,
        "rule_type": "bottom_n",
        "league_scope": True,
    },
    {
        "from_league": "LSAB2",
        "to_league": "LSAB",
        "to_subleague": "LSAB",
        "to_division": "Andes",
        "spots": 1,
        "rule_type": "top_n",
        "league_scope": True,
    },
]

RELEGATION_RULES: list[dict] = list(TEMPLATE_RELEGATION_RULES)

PLAYOFF_BRACKET_DEFAULTS: dict = {
    "seeded": True,
    "home_advantage": "division_winner",
    "games_per_round": 7,
}


def bracket_seeding(
    *,
    initial: str = "last_round",
    shuffle_within_band: bool = True,
    order_band_by_stage_record: bool = False,
    reseed_each_round: bool = True,
    reseed_metric: str = "entry_seed",
) -> dict:
    """Explicit bracket seeding settings for a tournament stage config."""
    config = {
        "initial": initial,
        "shuffle_within_band": shuffle_within_band,
        "reseed_each_round": reseed_each_round,
        "reseed_metric": reseed_metric,
    }
    if order_band_by_stage_record:
        config["order_band_by_stage_record"] = True
    return config


GAC_BRACKET_CONFIG: dict = {
    "team_count": 16,
    "seeded": True,
    "home_advantage": "better_record_after_round1",
    "seeding": bracket_seeding(
        initial="league_standing",
        reseed_each_round=True,
        reseed_metric="league_standing",
    ),
    "rounds": [
        {"round": 1, "games": 7},
        {"round": 2, "games": 7},
        {"round": 3, "games": 7},
        {"round": 4, "games": 7},
    ],
}

# Valid TournamentStage.format values (see backend.enums.TournamentStageFormat).
TOURNAMENT_STAGE_FORMATS: tuple[str, ...] = (
    "pool_play",
    "swiss",
    "single_elim",
    "double_elim",
    "triple_elim",
    "best_of_series",
)


def _group_names(count: int, *, prefix: str = "Group ") -> list[str]:
    return [f"{prefix}{chr(ord('A') + index)}" for index in range(count)]


def pool_play_stage(
    *,
    stage_number: int,
    name: str,
    group_names: list[str],
    games_per_pair: int = 1,
    advancement_rules: list[dict] | None = None,
    seeding: dict | None = None,
) -> dict:
    groups = [{"name": group_name} for group_name in group_names]
    config: dict = {"groups": groups, "games_per_pair": games_per_pair}
    if seeding is not None:
        config["seeding"] = seeding
    return {
        "stage_number": stage_number,
        "name": name,
        "format": "pool_play",
        "config": config,
        "groups": groups,
        "advancement_rules": advancement_rules or [],
    }


def swiss_stage(
    *,
    stage_number: int,
    name: str,
    group_names: list[str],
    rounds: int,
    advancement_rules: list[dict] | None = None,
) -> dict:
    groups = [{"name": group_name} for group_name in group_names]
    return {
        "stage_number": stage_number,
        "name": name,
        "format": "swiss",
        "config": {"groups": groups, "rounds": rounds},
        "groups": groups,
        "advancement_rules": advancement_rules or [],
    }


def _bracket_stage(
    format: str,
    *,
    stage_number: int,
    name: str,
    team_count: int,
    games: int = 7,
    seeding: dict | None = None,
    advancement_rules: list[dict] | None = None,
    **extra: object,
) -> dict:
    config: dict = {
        "team_count": team_count,
        "seeded": True,
        "default_games": games,
        "rounds": [],
    }
    if seeding is not None:
        config["seeding"] = seeding
    config.update(extra)
    return {
        "stage_number": stage_number,
        "name": name,
        "format": format,
        "config": config,
        "groups": [],
        "advancement_rules": advancement_rules or [],
    }


def single_elim_stage(
    *,
    stage_number: int,
    name: str,
    team_count: int,
    games: int = 1,
    advancement_rules: list[dict] | None = None,
    **extra: object,
) -> dict:
    return _bracket_stage(
        "single_elim",
        stage_number=stage_number,
        name=name,
        team_count=team_count,
        games=games,
        advancement_rules=advancement_rules,
        **extra,
    )


def double_elim_stage(
    *,
    stage_number: int,
    name: str,
    team_count: int,
    games: int = 7,
    **extra: object,
) -> dict:
    return _bracket_stage(
        "double_elim",
        stage_number=stage_number,
        name=name,
        team_count=team_count,
        games=games,
        **extra,
    )


def triple_elim_stage(
    *,
    stage_number: int,
    name: str,
    team_count: int,
    games: int = 7,
    **extra: object,
) -> dict:
    """Triple elimination bracket — teams eliminated after 3 series losses."""
    return _bracket_stage(
        "triple_elim",
        stage_number=stage_number,
        name=name,
        team_count=team_count,
        games=games,
        **extra,
    )


def top_n_from_each_group(*, spots: int, to_stage: int) -> dict:
    return {
        "from_group": None,
        "qualifier_type": "top_n",
        "spots": spots,
        "to_stage": to_stage,
    }


def rank_n_from_each_group(*, rank: int, to_stage: int) -> dict:
    return {
        "from_group": None,
        "qualifier_type": "rank_n",
        "spots": rank,
        "to_stage": to_stage,
    }


def ranks_from_each_group(*, ranks: list[int], to_stage: int) -> list[dict]:
    return [rank_n_from_each_group(rank=rank, to_stage=to_stage) for rank in ranks]


def round_winners_rule(*, round_number: int, to_stage: int) -> dict:
    return {
        "from_group": None,
        "qualifier_type": "round_winners",
        "spots": round_number,
        "to_stage": to_stage,
    }


def winners_rule(*, spots: int, to_stage: int) -> dict:
    return {
        "from_group": None,
        "qualifier_type": "winner",
        "spots": spots,
        "to_stage": to_stage,
    }


def regional_nations_entry_config(
    region: LeagueRegion,
    *,
    group_count: int | None = None,
) -> dict:
    """Regional nations from region_nations.csv; optional even group split at seed."""
    config: dict = {"source": "region", "region": region.value}
    if group_count is not None:
        config["group_count"] = group_count
        config["group_names"] = _group_names(group_count)
    return config


def international_tournament_spec(
    *,
    name: str,
    abbreviation: str,
    phase: str,
    entry_config: dict,
    stages: list[dict],
    qualifier_spots: list[dict] | None = None,
    wbc_qualifiers: list[dict] | None = None,
    recurrence_years: int = 1,
    age_band: str | None = None,
    prestige: int | None = None,
) -> dict:
    """Template for a national-team international tournament with explicit stages."""
    spec: dict = {
        "name": name,
        "abbreviation": abbreviation,
        "type": "international",
        "team_source": "national",
        "phase": phase,
        "league_abbreviation": None,
        "is_recurring": True,
        "recurrence_years": recurrence_years,
        "entry_config": entry_config,
        "stages": stages,
        "qualifier_spots": qualifier_spots or [],
        "wbc_qualifiers": wbc_qualifiers or [],
    }
    if age_band:
        spec["age_band"] = age_band
    if prestige is not None:
        spec["prestige"] = prestige
    return spec


def regional_cup_spec(
    *,
    name: str,
    abbreviation: str,
    region: LeagueRegion,
    entry_config: dict,
    stages: list[dict],
    phase: str = "intl_phase_ii",
    qualifier_spots: list[dict] | None = None,
    wbc_qualifiers: list[dict] | None = None,
    recurrence_years: int = 1,
) -> dict:
    """Regional national cup (nations drawn from region_nations.csv at seed)."""
    return international_tournament_spec(
        name=name,
        abbreviation=abbreviation,
        phase=phase,
        entry_config=entry_config,
        stages=stages,
        qualifier_spots=qualifier_spots,
        wbc_qualifiers=wbc_qualifiers,
        recurrence_years=recurrence_years,
    )


def wbc_winner_qualifier_spot(*, notes: str | None = None) -> dict:
    return {
        "target_tournament_id": None,
        "qualifier_type": "tournament_winner",
        "spots": 1,
        "notes": notes or "World Baseball Classic berth for the tournament champion.",
    }


def national_groups_entry_config(groups: list[dict]) -> dict:
    """Entry config with explicit group assignments (nation_names resolved at seed)."""
    return {"groups": groups}


def national_flat_entry_config(nation_names: list[str] | tuple[str, ...]) -> dict:
    """Flat national entry list (nation_names resolved to DB ids at seed)."""
    return {"nation_names": list(nation_names)}


def all_nations_round_robin_entry_config(
    *,
    group_count: int = 6,
    draw: str = "pots",
    seeding_order: str = "national_ranking",
) -> dict:
    """All seeded nations split into groups at seed time.

    draw="pots": rank nations (Elo), then deal one from each pot into each group
    so finish-strength bands are balanced across pools.
    draw="round_robin": assign by Nation.id order (legacy).
    """
    return {
        "source": "all_nations",
        "draw": draw,
        "group_count": group_count,
        "group_names": _group_names(group_count),
        "seeding": {"order": seeding_order},
    }


def all_nations_flat_entry_config() -> dict:
    """All seeded nations as a flat entry list (no pool groups)."""
    return {"source": "all_nations", "draw": "flat"}


def qualifiers_entry_config() -> dict:
    """Entries populated from downstream QualifierSpot rows at assembly time."""
    return {"source": "qualifiers"}


def round_robin_stage(
    *,
    stage_number: int,
    name: str,
    group_name: str = "Wildcard Group",
    advancement_rules: list[dict] | None = None,
    seeding: dict | None = None,
) -> dict:
    groups = [{"name": group_name}]
    config: dict = {"groups": groups, "group_name": group_name}
    if seeding is not None:
        config["seeding"] = seeding
    return {
        "stage_number": stage_number,
        "name": name,
        "format": "round_robin",
        "config": config,
        "groups": groups,
        "advancement_rules": advancement_rules or [],
    }


# --- The Euro (EURO) ---
EURO_GROUP_COUNT = 2
EURO_GROUP_NAMES = _group_names(EURO_GROUP_COUNT)
EURO_ADVANCE_PER_GROUP = 12
EURO_AUTO_ADVANCE_PER_GROUP = 4
EURO_PLAY_IN_MIDDLE_RANKS = [5, 6, 7, 8]
EURO_PLAY_IN_BOTTOM_RANKS = [9, 10, 11, 12]
EURO_PLAY_IN_TEAMS = EURO_GROUP_COUNT * (
    len(EURO_PLAY_IN_MIDDLE_RANKS) + len(EURO_PLAY_IN_BOTTOM_RANKS)
)
EURO_BRACKET_TEAMS = EURO_GROUP_COUNT * EURO_AUTO_ADVANCE_PER_GROUP + EURO_PLAY_IN_TEAMS // 2
EURO_WINNERS_SEEDS = EURO_GROUP_COUNT * EURO_AUTO_ADVANCE_PER_GROUP
EURO_ENTRY_BY_FINISH = {
    str(rank): "winners"
    for rank in range(1, EURO_AUTO_ADVANCE_PER_GROUP + 1)
}


def the_euro_spec() -> dict:
    play_in_ranks = EURO_PLAY_IN_MIDDLE_RANKS + EURO_PLAY_IN_BOTTOM_RANKS
    return regional_cup_spec(
        name="The Euro",
        abbreviation="EURO",
        region=LeagueRegion.EUROPE,
        entry_config=regional_nations_entry_config(LeagueRegion.EUROPE, group_count=EURO_GROUP_COUNT),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=EURO_GROUP_NAMES,
                games_per_pair=1,
                advancement_rules=[
                    top_n_from_each_group(spots=EURO_AUTO_ADVANCE_PER_GROUP, to_stage=3),
                    *ranks_from_each_group(ranks=play_in_ranks, to_stage=2),
                ],
            ),
            single_elim_stage(
                stage_number=2,
                name="Play-in",
                team_count=EURO_PLAY_IN_TEAMS,
                games=7,
                pairing="cross_group_play_in",
                middle_ranks=EURO_PLAY_IN_MIDDLE_RANKS,
                bottom_ranks=EURO_PLAY_IN_BOTTOM_RANKS,
                advance_after_round=1,
                advancement_rules=[round_winners_rule(round_number=1, to_stage=3)],
            ),
            double_elim_stage(
                stage_number=3,
                name="Championship Bracket",
                team_count=EURO_BRACKET_TEAMS,
                seeding=bracket_seeding(initial="split_bracket", reseed_each_round=True),
                winners_seeds=EURO_WINNERS_SEEDS,
                entry_by_finish=EURO_ENTRY_BY_FINISH,
            ),
        ],
        wbc_qualifiers=[wbc_winner_qualifier_spot(notes="World Baseball Classic berth for The Euro champion.")],
    )


# --- Africa Cup (AFRC) ---
AFRC_GROUP_COUNT = 2
AFRC_GROUP_NAMES = _group_names(AFRC_GROUP_COUNT)
AFRC_ADVANCE_PER_GROUP = 8
AFRC_BRACKET_TEAMS = AFRC_GROUP_COUNT * AFRC_ADVANCE_PER_GROUP
# Dual-pool reverse pairings (Euro play-in style): 1a vs 8b, 2a vs 7b, …, 1b vs 8a.
AFRC_HOST_RANKS = list(range(1, AFRC_ADVANCE_PER_GROUP // 2 + 1))
AFRC_GUEST_RANKS = list(range(AFRC_ADVANCE_PER_GROUP // 2 + 1, AFRC_ADVANCE_PER_GROUP + 1))


def afrc_spec() -> dict:
    return regional_cup_spec(
        name="Africa Cup",
        abbreviation="AFRC",
        region=LeagueRegion.AFRICA,
        entry_config=regional_nations_entry_config(LeagueRegion.AFRICA, group_count=AFRC_GROUP_COUNT),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=AFRC_GROUP_NAMES,
                games_per_pair=1,
                advancement_rules=[top_n_from_each_group(spots=AFRC_ADVANCE_PER_GROUP, to_stage=2)],
            ),
            single_elim_stage(
                stage_number=2,
                name="Championship Bracket",
                team_count=AFRC_BRACKET_TEAMS,
                games=7,
                pairing="cross_group_play_in",
                middle_ranks=AFRC_HOST_RANKS,
                bottom_ranks=AFRC_GUEST_RANKS,
                # Pool finish stays as seed (1–8 per group); labels render as 1a/8b.
                seeding=bracket_seeding(initial="pool_rank", reseed_each_round=False),
            ),
        ],
        wbc_qualifiers=[wbc_winner_qualifier_spot(notes="World Baseball Classic berth for the Africa Cup champion.")],
    )


# --- West Asia Cup (WAC) ---
WAC_ADVANCE = 12
WAC_BRACKET_TEAMS = 12
WAC_PLAY_IN_BYES = 4


def wac_spec() -> dict:
    return regional_cup_spec(
        name="West Asia Cup",
        abbreviation="WAC",
        region=LeagueRegion.WESTERN_ASIA,
        entry_config=regional_nations_entry_config(LeagueRegion.WESTERN_ASIA),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=["Group A"],
                games_per_pair=1,
                advancement_rules=[top_n_from_each_group(spots=WAC_ADVANCE, to_stage=2)],
            ),
            single_elim_stage(
                stage_number=2,
                name="Championship Bracket",
                team_count=WAC_BRACKET_TEAMS,
                games=7,
                seeding=bracket_seeding(initial="last_round", reseed_each_round=True),
                play_in_byes=WAC_PLAY_IN_BYES,
            ),
        ],
        wbc_qualifiers=[wbc_winner_qualifier_spot(notes="World Baseball Classic berth for the West Asia Cup champion.")],
    )


# --- American Cup (AMRC) ---
AMRC_NATION_NAMES: tuple[str, ...] = ("USA", "Canada", "First Nations", "Greenland")


def amrc_spec() -> dict:
    return regional_cup_spec(
        name="American Cup",
        abbreviation="AMRC",
        region=LeagueRegion.ANGLO_AMERICA,
        entry_config=national_flat_entry_config(AMRC_NATION_NAMES),
        stages=[
            triple_elim_stage(
                stage_number=1,
                name="Championship Bracket",
                team_count=4,
                seeding=bracket_seeding(initial="random", shuffle_within_band=False),
            ),
        ],
        wbc_qualifiers=[wbc_winner_qualifier_spot(notes="World Baseball Classic berth for the American Cup champion.")],
    )


# --- Pacific International League (PIL) ---
PIL_GROUP_NATIONS: list[dict] = [
    {
        "name": "Group A",
        "nation_names": [
            "American Samoa", "East Timor", "Laos", "Nauru", "Palau", "Singapore", "Tonga",
        ],
    },
    {
        "name": "Group B",
        "nation_names": [
            "Australia", "Fiji", "Malaysia", "New Caledonia", "Papua New Guinea", "Solomon Islands", "Tuvalu",
        ],
    },
    {
        "name": "Group C",
        "nation_names": [
            "Brunei", "Guam", "Marshall Islands", "New Zealand", "Philippines", "Tahiti & French Polynesia", "Vanuatu",
        ],
    },
    {
        "name": "Group D",
        "nation_names": [
            "Cambodia", "Indonesia", "Micronesia", "Niue", "Myanmar", "Thailand", "Vietnam",
        ],
    },
    {
        "name": "Group E",
        "nation_names": [
            "Cook Islands", "Kiribati", "Northern Marianas", "Samoa", "Rapa Nui", "Tokelau", "Wallis & Futuna",
        ],
    },
]


PIL_DIRECT_ADVANCE = 3
PIL_WILDCARD_RANK = 4
PIL_WILDCARD_ADVANCE = 1
PIL_BRACKET_TEAMS = len(PIL_GROUP_NATIONS) * PIL_DIRECT_ADVANCE + PIL_WILDCARD_ADVANCE


def pacific_international_league_spec() -> dict:
    group_names = [group["name"] for group in PIL_GROUP_NATIONS]
    return regional_cup_spec(
        name="Pacific International League",
        abbreviation="PIL",
        region=LeagueRegion.PACIFIC,
        entry_config=national_groups_entry_config(PIL_GROUP_NATIONS),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=group_names,
                games_per_pair=1,
                advancement_rules=[
                    top_n_from_each_group(spots=PIL_DIRECT_ADVANCE, to_stage=3),
                    rank_n_from_each_group(rank=PIL_WILDCARD_RANK, to_stage=2),
                ],
            ),
            round_robin_stage(
                stage_number=2,
                name="Wildcard Group",
                advancement_rules=[top_n_from_each_group(spots=PIL_WILDCARD_ADVANCE, to_stage=3)],
            ),
            single_elim_stage(
                stage_number=3,
                name="Championship Bracket",
                team_count=PIL_BRACKET_TEAMS,
                games=7,
                seeding=bracket_seeding(initial="last_round"),
            ),
        ],
        wbc_qualifiers=[
            wbc_winner_qualifier_spot(notes="World Baseball Classic berth for the Pacific International League champion."),
        ],
    )


# --- Big Ten (Eastern Asia) ---
def _nation_names_for_region(region: LeagueRegion) -> tuple[str, ...]:
    id_by_name = nation_id_by_name()
    name_by_csv_id = {csv_id: name for name, csv_id in id_by_name.items()}
    return tuple(
        name_by_csv_id[csv_id]
        for csv_id in nation_source_ids_for_league_region(region)
        if csv_id in name_by_csv_id
    )


BIG_TEN_FINAL_GAMES = 7
# Round-robin winner starts the final up 1-0 (needs 3 game wins; lower seed needs 4).
BIG_TEN_FINAL_HANDICAP_WINS = 1


def big_ten_spec() -> dict:
    return regional_cup_spec(
        name="Big Ten",
        abbreviation="BT",
        region=LeagueRegion.EASTERN_ASIA,
        entry_config=national_flat_entry_config(_nation_names_for_region(LeagueRegion.EASTERN_ASIA)),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=["Group A"],
                games_per_pair=3,
                advancement_rules=[top_n_from_each_group(spots=2, to_stage=2)],
            ),
            single_elim_stage(
                stage_number=2,
                name="Championship Final",
                team_count=2,
                games=BIG_TEN_FINAL_GAMES,
                seeding=bracket_seeding(initial="last_round"),
                higher_seed_series_handicap=BIG_TEN_FINAL_HANDICAP_WINS,
            ),
        ],
        wbc_qualifiers=[wbc_winner_qualifier_spot(notes="World Baseball Classic berth for the Big Ten champion.")],
    )


# --- World Cup ---
# 247 nations → 19 groups of 13.
# Stage 1 top 3 → Stage 5 (57). Ranks 4–6 → Stage 2 (57).
# Stage 2: 3×19; winners → Stage 5 (60). Ranks 2–9 → Stage 3 (24).
# Stage 3: 6×4 BO1 double-elim; winners → Stage 4 (6).
#   Pot seeding: tiers of 8 from Stage-2 finish (unique seeds 1–24), then
#   4 brackets of (1,2,2,3) + 2 of (1,1,3,3) with lowest 1's / highest 3's.
# Stage 4: 6-team RR; top 4 → Stage 5 (64).
WORLD_CUP_GROUP_COUNT = 19
WORLD_CUP_GROUP_NAMES = _group_names(WORLD_CUP_GROUP_COUNT)
WORLD_CUP_STAGE1_DIRECT_RANKS = 3
WORLD_CUP_STAGE1_PLAYIN_RANKS = [4, 5, 6]
WORLD_CUP_STAGE2_GROUP_COUNT = 3
WORLD_CUP_STAGE2_GROUP_NAMES = _group_names(WORLD_CUP_STAGE2_GROUP_COUNT)
WORLD_CUP_STAGE2_DIRECT = 1
WORLD_CUP_STAGE2_PLAYIN_RANKS = list(range(2, 10))  # 2–9 → stage 3
WORLD_CUP_STAGE3_BRACKETS = 6
WORLD_CUP_STAGE3_TEAMS_PER_BRACKET = 4
WORLD_CUP_STAGE3_TEAMS = WORLD_CUP_STAGE3_BRACKETS * WORLD_CUP_STAGE3_TEAMS_PER_BRACKET
WORLD_CUP_STAGE3_OPENING_SEED_ALLOCATION = "world_cup_pots"
WORLD_CUP_STAGE4_ADVANCE = 4
WORLD_CUP_BRACKET_TEAMS = (
    WORLD_CUP_GROUP_COUNT * WORLD_CUP_STAGE1_DIRECT_RANKS
    + WORLD_CUP_STAGE2_GROUP_COUNT * WORLD_CUP_STAGE2_DIRECT
    + WORLD_CUP_STAGE4_ADVANCE
)
# Legacy aliases kept for older tests / imports during migration.
WORLD_CUP_DIRECT_ADVANCE = WORLD_CUP_STAGE1_DIRECT_RANKS
WORLD_CUP_WILDCARD_RANK = WORLD_CUP_STAGE1_PLAYIN_RANKS[0]
WORLD_CUP_WILDCARD_ADVANCE = WORLD_CUP_STAGE4_ADVANCE


def world_cup_spec(*, award_wbc_berth: bool = True) -> dict:
    """World Cup template. Set award_wbc_berth=False until WBC exists in the world."""
    band_seeding = bracket_seeding(
        initial="last_round",
        order_band_by_stage_record=True,
        reseed_each_round=True,
    )
    stage3_seeding = bracket_seeding(
        initial="last_round",
        order_band_by_stage_record=True,
        reseed_each_round=False,
    )
    return international_tournament_spec(
        name="World Cup",
        abbreviation="WC",
        phase="intl_phase_i",
        entry_config=all_nations_round_robin_entry_config(group_count=WORLD_CUP_GROUP_COUNT),
        recurrence_years=2,
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=WORLD_CUP_GROUP_NAMES,
                games_per_pair=1,
                seeding=band_seeding,
                advancement_rules=[
                    top_n_from_each_group(spots=WORLD_CUP_STAGE1_DIRECT_RANKS, to_stage=5),
                    *ranks_from_each_group(
                        ranks=WORLD_CUP_STAGE1_PLAYIN_RANKS,
                        to_stage=2,
                    ),
                ],
            ),
            pool_play_stage(
                stage_number=2,
                name="Second Round",
                group_names=WORLD_CUP_STAGE2_GROUP_NAMES,
                games_per_pair=1,
                seeding=band_seeding,
                advancement_rules=[
                    top_n_from_each_group(spots=WORLD_CUP_STAGE2_DIRECT, to_stage=5),
                    *ranks_from_each_group(
                        ranks=WORLD_CUP_STAGE2_PLAYIN_RANKS,
                        to_stage=3,
                    ),
                ],
            ),
            double_elim_stage(
                stage_number=3,
                name="Playoff Brackets",
                team_count=WORLD_CUP_STAGE3_TEAMS,
                games=1,
                grand_final_games=1,
                independent_bracket_count=WORLD_CUP_STAGE3_BRACKETS,
                teams_per_bracket=WORLD_CUP_STAGE3_TEAMS_PER_BRACKET,
                opening_seed_allocation=WORLD_CUP_STAGE3_OPENING_SEED_ALLOCATION,
                seeding=stage3_seeding,
                advancement_rules=[
                    winners_rule(spots=WORLD_CUP_STAGE3_BRACKETS, to_stage=4),
                ],
            ),
            round_robin_stage(
                stage_number=4,
                name="Final Qualifying Group",
                group_name="Final Qualifying Group",
                seeding=band_seeding,
                advancement_rules=[
                    top_n_from_each_group(spots=WORLD_CUP_STAGE4_ADVANCE, to_stage=5),
                ],
            ),
            double_elim_stage(
                stage_number=5,
                name="Final Bracket",
                team_count=WORLD_CUP_BRACKET_TEAMS,
                games=3,
                grand_final_games=7,
                seeding=band_seeding,
            ),
        ],
        wbc_qualifiers=(
            [wbc_winner_qualifier_spot(notes="World Baseball Classic berth for the World Cup champion.")]
            if award_wbc_berth
            else []
        ),
    )


# --- World Baseball Classic (WBC) ---
WBC_POOL_ADVANCE = 4
WBC_BRACKET_TEAMS = 4


def wbc_spec() -> dict:
    return international_tournament_spec(
        name="World Baseball Classic",
        abbreviation="WBC",
        phase="intl_phase_iii",
        entry_config=qualifiers_entry_config(),
        recurrence_years=4,
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Pool Stage",
                group_names=["Group A"],
                games_per_pair=3,
                advancement_rules=[top_n_from_each_group(spots=WBC_POOL_ADVANCE, to_stage=2)],
            ),
            double_elim_stage(
                stage_number=2,
                name="Championship Bracket",
                team_count=WBC_BRACKET_TEAMS,
                seeding=bracket_seeding(initial="last_round"),
            ),
        ],
    )


# --- Olympics (OLY) ---
OLYMPICS_BRACKET_TEAMS = 256


def olympics_spec() -> dict:
    """All-nations BO1 single-elim Olympics; random draw, fixed bracket, every 4 years."""
    return international_tournament_spec(
        name="Olympics",
        abbreviation="OLY",
        phase="intl_phase_i",
        entry_config=all_nations_flat_entry_config(),
        stages=[
            single_elim_stage(
                stage_number=1,
                name="Olympic Tournament",
                team_count=OLYMPICS_BRACKET_TEAMS,
                games=1,
                seeding=bracket_seeding(
                    initial="random",
                    shuffle_within_band=False,
                    reseed_each_round=False,
                ),
            ),
        ],
        recurrence_years=4,
        prestige=10,
    )


# --- Super Test youth international matrix (SIM-392) ---
# Curated 16-nation field so U18/U21 roster fills stay playable (not all-nations).
YOUTH_FIELD_NATIONS: tuple[str, ...] = (
    "USA",
    "Canada",
    "Japan",
    "South Korea",
    "Mexico",
    "Dominican Republic",
    "Puerto Rico",
    "Cuba",
    "Venezuela",
    "Taiwan",
    "Australia",
    "Nicaragua",
    "Panama",
    "Colombia",
    "Italy",
    "Germany",
)
YOUTH_GROUP_COUNT = 4
YOUTH_ADVANCE_PER_GROUP = 2
YOUTH_BRACKET_TEAMS = YOUTH_GROUP_COUNT * YOUTH_ADVANCE_PER_GROUP
YOUTH_GROUP_NAMES = _group_names(YOUTH_GROUP_COUNT)


def _youth_groups_entry_config(nation_names: tuple[str, ...] = YOUTH_FIELD_NATIONS) -> dict:
    """Deal curated youth nations into named pools (A–D)."""
    groups = [{"name": name, "nation_names": []} for name in YOUTH_GROUP_NAMES]
    for index, nation_name in enumerate(nation_names):
        groups[index % YOUTH_GROUP_COUNT]["nation_names"].append(nation_name)
    return national_groups_entry_config(groups)


def worldwide_fight_spec() -> dict:
    """U18 WorldWide Fight — pool → single-elim (product youth template; Super Test only)."""
    return international_tournament_spec(
        name="WorldWide Fight",
        abbreviation="WWF",
        phase="intl_phase_ii",
        entry_config=_youth_groups_entry_config(),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=YOUTH_GROUP_NAMES,
                games_per_pair=1,
                advancement_rules=[
                    top_n_from_each_group(spots=YOUTH_ADVANCE_PER_GROUP, to_stage=2),
                ],
            ),
            single_elim_stage(
                stage_number=2,
                name="Championship Bracket",
                team_count=YOUTH_BRACKET_TEAMS,
                games=7,
                seeding=bracket_seeding(initial="pool_rank"),
            ),
        ],
        recurrence_years=2,
        age_band="u18",
        prestige=6,
    )


def u21_world_cup_spec() -> dict:
    """U21 World Cup — two pools → best-of-series final (youth + best_of_series format)."""
    # Two pools of eight from the same curated field (I-11 best_of_series coverage).
    u21_group_names = _group_names(2)
    groups = [{"name": name, "nation_names": []} for name in u21_group_names]
    for index, nation_name in enumerate(YOUTH_FIELD_NATIONS):
        groups[index % 2]["nation_names"].append(nation_name)
    return international_tournament_spec(
        name="U21 World Cup",
        abbreviation="U21",
        phase="intl_phase_ii",
        entry_config=national_groups_entry_config(groups),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=u21_group_names,
                games_per_pair=1,
                advancement_rules=[top_n_from_each_group(spots=1, to_stage=2)],
            ),
            {
                "stage_number": 2,
                "name": "Championship Final",
                "format": "best_of_series",
                "config": {
                    "team_count": 2,
                    "matchups": [{"games": 7}],
                },
                "advancement_rules": [],
            },
        ],
        recurrence_years=2,
        age_band="u21",
        prestige=7,
    )


# --- United Southern American Pennant (USAP) ---
USAP_ADVANCE = 8
USAP_BRACKET_TEAMS = 8
USAP_WINNERS_SEEDS = 4
USAP_ENTRY_BY_FINISH = {
    str(rank): ("winners" if rank <= 4 else "losers")
    for rank in range(1, USAP_ADVANCE + 1)
}


def united_southern_american_pennant_spec() -> dict:
    return regional_cup_spec(
        name="United Southern American Pennant",
        abbreviation="USAP",
        region=LeagueRegion.SOUTH_AMERICA,
        entry_config=regional_nations_entry_config(LeagueRegion.SOUTH_AMERICA, group_count=1),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Group Stage",
                group_names=["Group A"],
                games_per_pair=2,
                advancement_rules=[top_n_from_each_group(spots=USAP_ADVANCE, to_stage=2)],
            ),
            double_elim_stage(
                stage_number=2,
                name="Championship Bracket",
                team_count=USAP_BRACKET_TEAMS,
                seeding=bracket_seeding(initial="split_bracket"),
                winners_seeds=USAP_WINNERS_SEEDS,
                entry_by_finish=USAP_ENTRY_BY_FINISH,
            ),
        ],
        wbc_qualifiers=[
            wbc_winner_qualifier_spot(notes="World Baseball Classic berth for the USAP champion."),
        ],
    )


MAC_STAGE1_POOL_COUNT = 2
MAC_STAGE1_ADVANCE_PER_POOL = 12
MAC_STAGE2_POOL_COUNT = 4
MAC_STAGE2_ADVANCE_PER_POOL = 2
MAC_BRACKET_TEAMS = 8


def middle_america_cup_spec() -> dict:
    """Middle America Cup — 38 C. America & Caribbean nations."""
    return regional_cup_spec(
        name="Middle America Cup",
        abbreviation="MAC",
        region=LeagueRegion.CENTRAL_AMERICA_AND_CARIBBEAN,
        entry_config=regional_nations_entry_config(
            LeagueRegion.CENTRAL_AMERICA_AND_CARIBBEAN,
            group_count=MAC_STAGE1_POOL_COUNT,
        ),
        stages=[
            pool_play_stage(
                stage_number=1,
                name="Opening Groups",
                group_names=_group_names(MAC_STAGE1_POOL_COUNT),
                games_per_pair=2,
                advancement_rules=[
                    top_n_from_each_group(spots=MAC_STAGE1_ADVANCE_PER_POOL, to_stage=2),
                ],
            ),
            pool_play_stage(
                stage_number=2,
                name="Final Groups",
                group_names=_group_names(MAC_STAGE2_POOL_COUNT),
                games_per_pair=3,
                advancement_rules=[
                    top_n_from_each_group(spots=MAC_STAGE2_ADVANCE_PER_POOL, to_stage=3),
                ],
            ),
            double_elim_stage(
                stage_number=3,
                name="Championship Bracket",
                team_count=MAC_BRACKET_TEAMS,
                # All eight finalists open in the winners bracket (no losers-side entry band).
                seeding=bracket_seeding(initial="last_round"),
            ),
        ],
        wbc_qualifiers=[
            wbc_winner_qualifier_spot(
                notes="World Baseball Classic berth for the Middle America Cup champion.",
            ),
        ],
    )


def single_division_entry_config(*, spots: int = 4) -> dict:
    """Entry rules for a one-division league: top N by league standing."""
    return {
        "rules": [
            {
                "scope": "league",
                "scope_id": None,
                "selection": "top_n",
                "spots": spots,
                "after": 0,
            }
        ],
        "seeding": {
            "order": "rule_order",
            "bracket": "standard",
            "wildcards_seeded_last": False,
        },
    }


def two_division_champions_two_wildcards_entry_config(
    division_names: tuple[str, str],
    wildcard_spots: int = 2,
    wildcards_seeded_last: bool = True,
) -> dict:
    """Entry rules: two division champions plus two league wildcards."""
    return {
        "rules": [
            {
                "scope": "division",
                "division_name": division_names[0],
                "selection": "top_n",
                "spots": 1,
                "after": 0,
            },
            {
                "scope": "division",
                "division_name": division_names[1],
                "selection": "top_n",
                "spots": 1,
                "after": 0,
            },
            {
                "scope": "league",
                "scope_id": None,
                "selection": "wildcard",
                "spots": wildcard_spots,
                "after": 0,
            },
        ],
        "seeding": {
            "order": "rule_order",
            "bracket": "standard",
            "wildcards_seeded_last": wildcards_seeded_last,
        },
    }


def league_playoff_bracket_config(
    *,
    team_count: int = 4,
    avoid_divisional_matchups: bool = False,
    encourage_divisional_matchups: bool = False,
    series_home_pattern: str | None = None,
    games_per_round: int | None = None,
    reseed_each_round: bool = True,
    independent_bracket_count: int | None = None,
    teams_per_bracket: int | None = None,
    opening_seed_allocation: str | None = None,
) -> dict:
    games = games_per_round if games_per_round is not None else int(PLAYOFF_BRACKET_DEFAULTS["games_per_round"])
    # Independent pods force a fixed tree (no cross-pod reseed).
    independent = independent_bracket_count is not None and int(independent_bracket_count) > 1
    effective_reseed = False if independent else reseed_each_round
    if independent and teams_per_bracket:
        round_count = int(math.log2(int(teams_per_bracket))) if int(teams_per_bracket) >= 2 else 0
    else:
        round_count = int(math.log2(team_count)) if team_count >= 2 else 0
    config = {
        "team_count": team_count,
        "seeded": PLAYOFF_BRACKET_DEFAULTS["seeded"],
        "home_advantage": PLAYOFF_BRACKET_DEFAULTS["home_advantage"],
        "seeding": bracket_seeding(
            # Plain: honor entry_config seeds (division winners first via
            # wildcards_seeded_last). Do not re-rank by raw league table or a
            # strong wildcard can leapfrog a weaker division champion.
            initial="preserve_entry_seeds",
            reseed_each_round=effective_reseed,
            reseed_metric="entry_seed",
        ),
        "rounds": [
            {"round": round_number, "games": games}
            for round_number in range(1, round_count + 1)
        ],
    }
    if avoid_divisional_matchups:
        config["avoid_divisional_matchups"] = True
    elif encourage_divisional_matchups:
        config["encourage_divisional_matchups"] = True
    if series_home_pattern:
        config["series_home_pattern"] = series_home_pattern
    if independent:
        config["independent_bracket_count"] = int(independent_bracket_count)
        if teams_per_bracket is not None:
            config["teams_per_bracket"] = int(teams_per_bracket)
        config["opening_seed_allocation"] = opening_seed_allocation or "contiguous"
        config["default_games"] = games
    return config


def league_playoff_uses_subleague_pods(subleague_count: int, team_count: int) -> bool:
    """True when 2/4 subleagues can run equal independent pods until Final 2/4."""
    if subleague_count not in {2, 4}:
        return False
    if team_count < 2 or team_count % subleague_count != 0:
        return False
    per_pod = team_count // subleague_count
    # Each pod must itself be a single-elim field (power of two, at least a series).
    return per_pod >= 2 and (per_pod & (per_pod - 1)) == 0


def split_wildcard_spots_across_subleagues(
    wildcard_spots: int,
    subleague_count: int,
    *,
    require_even: bool = True,
) -> list[int]:
    """Evenly split wildcards across subleagues (R1). R2 floor+remainder when allowed."""
    spots = max(0, int(wildcard_spots))
    count = max(1, int(subleague_count))
    if count <= 1:
        return [spots] if spots else []
    if spots <= 0:
        return [0] * count
    base, remainder = divmod(spots, count)
    if remainder and require_even:
        raise ValueError(
            f"wildcard_spots ({spots}) must be divisible by subleague count ({count}) "
            "so each subleague gets the same number of wildcards."
        )
    # R2: first `remainder` subleagues (stable authoring order) get +1.
    return [base + (1 if index < remainder else 0) for index in range(count)]


def league_playoff_spec(
    league_abbr: str,
    *,
    abbreviation: str,
    entry_config: dict,
    bracket_config: dict | None = None,
    stages: list[dict] | None = None,
    gac_qualifiers: list[dict] | None = None,
) -> dict:
    """Template for a league postseason tournament with explicit entry and bracket config."""
    if stages is None:
        if bracket_config is None:
            raise ValueError("league_playoff_spec requires bracket_config or stages.")
        stages = [
            {
                "stage_number": 1,
                "name": "Playoffs",
                "format": "single_elim",
                "config": bracket_config,
            }
        ]
    if gac_qualifiers is None:
        gac_qualifiers = [
            {"qualifier_type": "tournament_winner", "spots": 1},
            {"qualifier_type": "league_at_large", "spots": 1},
        ]
    return {
        "name": f"{league_abbr} Playoffs",
        "abbreviation": abbreviation,
        "type": "postseason_i",
        "team_source": "club",
        "phase": "postseason_i",
        "league_abbreviation": league_abbr,
        "is_recurring": True,
        "recurrence_years": 1,
        "entry_config": entry_config,
        "stages": stages,
        "gac_qualifiers": list(gac_qualifiers),
    }


def two_subleague_pods_entry_config(
    *,
    subleague_divisions: tuple[tuple[str, str], tuple[str, str]],
    wildcard_spots: int = 2,
) -> dict:
    """Division winners + wildcards split across two subleagues (contiguous pods)."""
    sub_names = [pair[0] for pair in subleague_divisions]
    rules: list[dict] = []
    for subleague_name, division_name in subleague_divisions:
        rules.append(
            {
                "scope": "division",
                "subleague_name": subleague_name,
                "division_name": division_name,
                "selection": "top_n",
                "spots": 1,
                "after": 0,
            }
        )
    splits = split_wildcard_spots_across_subleagues(
        wildcard_spots, len(sub_names), require_even=True
    )
    for subleague_name, spots in zip(sub_names, splits):
        if spots <= 0:
            continue
        rules.append(
            {
                "scope": "subleague",
                "subleague_name": subleague_name,
                "scope_id": None,
                "selection": "wildcard",
                "spots": spots,
                "after": 0,
            }
        )
    team_count = sum(int(rule.get("spots") or 0) for rule in rules)
    seeding: dict = {
        "order": "rule_order",
        "bracket": "standard",
        "wildcards_seeded_last": True,
    }
    if league_playoff_uses_subleague_pods(len(sub_names), team_count):
        seeding["group_by_subleague"] = True
    return {"rules": rules, "seeding": seeding}


def subleague_pods_playoff_stages(
    *,
    team_count: int,
    pod_count: int = 2,
    series_length: int = 7,
) -> list[dict]:
    """Independent subleague pods → Final 2/4 (P-03 / P-08)."""
    if pod_count not in {2, 4}:
        raise ValueError("pod_count must be 2 or 4.")
    if team_count < pod_count or team_count % pod_count != 0:
        raise ValueError("team_count must be divisible by pod_count.")
    teams_per_bracket = team_count // pod_count
    pod_config = league_playoff_bracket_config(
        team_count=team_count,
        games_per_round=series_length,
        independent_bracket_count=pod_count,
        teams_per_bracket=teams_per_bracket,
        opening_seed_allocation="contiguous",
        reseed_each_round=False,
    )
    finals_name = "Final 2" if pod_count == 2 else "Final 4"
    finals_config = league_playoff_bracket_config(
        team_count=pod_count,
        games_per_round=series_length,
    )
    return [
        {
            "stage_number": 1,
            "name": "Subleague Playoffs",
            "format": "single_elim",
            "config": pod_config,
            "advancement_rules": [winners_rule(spots=pod_count, to_stage=2)],
        },
        {
            "stage_number": 2,
            "name": finals_name,
            "format": "single_elim",
            "config": finals_config,
        },
    ]


def three_division_champions_one_wildcard_entry_config(
    division_names: tuple[str, str, str],
) -> dict:
    """Three division winners + one league wildcard (4-team field for ESL2)."""
    rules: list[dict] = [
        {
            "scope": "division",
            "division_name": name,
            "selection": "top_n",
            "spots": 1,
            "after": 0,
        }
        for name in division_names
    ]
    rules.append(
        {
            "scope": "league",
            "scope_id": None,
            "selection": "wildcard",
            "spots": 1,
            "after": 0,
        }
    )
    return {
        "rules": rules,
        "seeding": {
            "order": "rule_order",
            "bracket": "standard",
            "wildcards_seeded_last": True,
        },
    }


def build_super_test_tournament_specs() -> list[dict]:
    """SIM-390 playoffs + SIM-392 intl matrix over eight-league cups/GAC + labs.

    Top tiers keep a 16-path GAC: seven playoff leagues × (winner + at-large) plus
    LSAB table berths (2). Lab / lower playoffs omit GAC qualifiers (Phase 5 expands).
    Phase 6 appends Olympics + U18/U21 youth (eight-league TEMPLATE stays unchanged).
    """
    no_gac: list[dict] = []
    playoffs = [
        # P-01 + P-04 baseline
        league_playoff_spec(
            "PBL",
            abbreviation="PBLP",
            entry_config=two_division_champions_two_wildcards_entry_config(
                ("Archipelago", "Peninsula")
            ),
            bracket_config=league_playoff_bracket_config(avoid_divisional_matchups=True),
        ),
        # P-02 top-N (no division winners)
        league_playoff_spec(
            "TAL",
            abbreviation="TALP",
            entry_config=single_division_entry_config(spots=4),
            bracket_config=league_playoff_bracket_config(team_count=4),
        ),
        # P-05 encourage divisional matchups
        league_playoff_spec(
            "ESL",
            abbreviation="ESLP",
            entry_config=two_division_champions_two_wildcards_entry_config(("East", "West")),
            bracket_config=league_playoff_bracket_config(encourage_divisional_matchups=True),
        ),
        # P-01 control (no avoid/encourage)
        league_playoff_spec(
            "ABC",
            abbreviation="ABCP",
            entry_config=two_division_champions_two_wildcards_entry_config(("Desert", "Safari")),
            bracket_config=league_playoff_bracket_config(),
        ),
        # P-04 avoid (keep)
        league_playoff_spec(
            "BFA",
            abbreviation="BFAP",
            entry_config=two_division_champions_two_wildcards_entry_config(("Ocean", "Gulf")),
            bracket_config=league_playoff_bracket_config(avoid_divisional_matchups=True),
        ),
        # P-03 + P-08: 2-subleague pods → Final 2 (Super Test NABL structure)
        league_playoff_spec(
            "NABL",
            abbreviation="NABLP",
            entry_config=two_subleague_pods_entry_config(
                subleague_divisions=(("East", "Atlantic"), ("West", "Pacific")),
                wildcard_spots=2,
            ),
            stages=subleague_pods_playoff_stages(team_count=4, pod_count=2),
        ),
        league_playoff_spec(
            "CCAA",
            abbreviation="CCAAP",
            entry_config=two_division_champions_two_wildcards_entry_config(("Inland", "Coastal")),
            bracket_config=league_playoff_bracket_config(),
        ),
        # LSAB: no playoff tournament (P-06) — table GAC berths on league spec.
        # Lower / lab shapes (no GAC berths yet — Phase 5).
        league_playoff_spec(
            "NORD",
            abbreviation="NORDP",
            entry_config=single_division_entry_config(spots=4),
            bracket_config=league_playoff_bracket_config(team_count=4),
            gac_qualifiers=no_gac,
        ),
        league_playoff_spec(
            "NORD2",
            abbreviation="NORD2P",
            entry_config=single_division_entry_config(spots=4),
            bracket_config=league_playoff_bracket_config(team_count=4),
            gac_qualifiers=no_gac,
        ),
        league_playoff_spec(
            "ESL2",
            abbreviation="ESL2P",
            entry_config=three_division_champions_one_wildcard_entry_config(
                ("North", "Central", "South")
            ),
            bracket_config=league_playoff_bracket_config(team_count=4),
            gac_qualifiers=no_gac,
        ),
        league_playoff_spec(
            "NABL2",
            abbreviation="NABL2P",
            entry_config=two_division_champions_two_wildcards_entry_config(("North", "South")),
            bracket_config=league_playoff_bracket_config(),
            gac_qualifiers=no_gac,
        ),
        league_playoff_spec(
            "LSAB2",
            abbreviation="LSAB2P",
            entry_config=two_division_champions_two_wildcards_entry_config(("Andes", "Amazon")),
            bracket_config=league_playoff_bracket_config(encourage_divisional_matchups=True),
            gac_qualifiers=no_gac,
        ),
    ]
    shared = [
        copy.deepcopy(spec)
        for spec in TEMPLATE_TOURNAMENT_SPECS
        if not spec.get("league_abbreviation")
    ]
    # SIM-392: types/stages not on eight-league — Olympics + youth U18/U21.
    # Regional cups / WBC / EURO play-in / MAC multi-pool already come from shared.
    # league_cup club path is authored by super_test_gac (STEC/STLC/STPC).
    phase6 = [
        olympics_spec(),
        worldwide_fight_spec(),
        u21_world_cup_spec(),
    ]
    return playoffs + shared + phase6


TOURNAMENT_SPECS: list[dict] = [
    league_playoff_spec(
        "PBL",
        abbreviation="PBLP",
        entry_config=two_division_champions_two_wildcards_entry_config(("Archipelago", "Peninsula")),
        bracket_config=league_playoff_bracket_config(avoid_divisional_matchups=True),
    ),
    league_playoff_spec(
        "TAL",
        abbreviation="TALP",
        entry_config=two_division_champions_two_wildcards_entry_config(("North", "South")),
        bracket_config=league_playoff_bracket_config(),
    ),
    league_playoff_spec(
        "ESL",
        abbreviation="ESLP",
        entry_config=two_division_champions_two_wildcards_entry_config(("East", "West")),
        bracket_config=league_playoff_bracket_config(),
    ),
    league_playoff_spec(
        "ABC",
        abbreviation="ABCP",
        entry_config=two_division_champions_two_wildcards_entry_config(("Desert", "Safari")),
        bracket_config=league_playoff_bracket_config(),
    ),
    league_playoff_spec(
        "BFA",
        abbreviation="BFAP",
        entry_config=two_division_champions_two_wildcards_entry_config(("Ocean", "Gulf")),
        bracket_config=league_playoff_bracket_config(avoid_divisional_matchups=True),
    ),
    league_playoff_spec(
        "NABL",
        abbreviation="NABLP",
        entry_config=two_division_champions_two_wildcards_entry_config(("East", "West")),
        bracket_config=league_playoff_bracket_config(avoid_divisional_matchups=True),
    ),
    league_playoff_spec(
        "CCAA",
        abbreviation="CCAAP",
        entry_config=two_division_champions_two_wildcards_entry_config(("Inland", "Coastal")),
        bracket_config=league_playoff_bracket_config(),
    ),
    league_playoff_spec(
        "LSAB",
        abbreviation="LSABP",
        entry_config=two_division_champions_two_wildcards_entry_config(("Andes", "Amazon")),
        bracket_config=league_playoff_bracket_config(),
    ),
    {
        "name": "Global Assembly of Champions",
        "abbreviation": "GAC",
        "type": "gac",
        "team_source": "club",
        "phase": "postseason_ii",
        "league_abbreviation": None,
        "is_recurring": True,
        "recurrence_years": 1,
        "stages": [
            {
                "stage_number": 1,
                "name": "Championship Bracket",
                "format": "single_elim",
                "config": dict(GAC_BRACKET_CONFIG),
            }
        ],
        "gac_qualifiers": [],
    },
    the_euro_spec(),
    afrc_spec(),
    wac_spec(),
    amrc_spec(),
    pacific_international_league_spec(),
    big_ten_spec(),
    # world_cup_spec() gated out until redesigned for 256 nations (SIM-11).
    middle_america_cup_spec(),
    united_southern_american_pennant_spec(),
    wbc_spec(),
]

# --- Seed profile ---
# "commissioner" (default): empty club world (nations only; WC deferred until redesign).
# "full" / "eight-league": eight Top clubs, empty RELEGATION_RULES (pytest).
# "super-test": eight clubs + labs + playoffs + GAC matrix + intl Phase 6 matrix.
# Override with env OOTP_SEED_PROFILE=full|commissioner|super-test

TEMPLATE_LEAGUE_SPECS: list[dict] = LEAGUE_SPECS
TEMPLATE_TOURNAMENT_SPECS: list[dict] = TOURNAMENT_SPECS

_SEED_PROFILE = os.environ.get("OOTP_SEED_PROFILE", "commissioner").strip().lower()

if _SEED_PROFILE in {"super-test", "super_test"}:
    LEAGUE_SPECS = build_super_test_league_specs()
    TOURNAMENT_SPECS = build_super_test_tournament_specs()
    RELEGATION_RULES = list(SUPER_TEST_RELEGATION_RULES)
elif _SEED_PROFILE != "full":
    LEAGUE_SPECS = []
    TOURNAMENT_SPECS = []


# Built-in .sim template ids → seed profile key used by temporary_seed_profile.
BUILTIN_TEMPLATES: list[dict[str, str]] = [
    {
        "id": "empty",
        "filename": "empty.sim",
        "name": "Empty World",
        "profile": "empty",
        "description": "Nations only — no leagues or tournaments.",
    },
    {
        "id": "eight-league",
        "filename": "eight-league.sim",
        "name": "Eight League Universe",
        "profile": "full",
        "description": "Full eight-league world with cups and playoffs.",
    },
    {
        # SIM-388–392: shell + labs + playoffs + GAC + intl matrix (seed from profile).
        "id": "super-test",
        "filename": "super-test.sim",
        "name": "Super Test Template",
        "profile": "super-test",
        "description": (
            "Play-while-test world from Eight League Universe plus pro/reg structure "
            "labs, playoff matrix, SIM-391 GAC recipe kinds + forced-backfill cups "
            "(via backend/super_test_gac.py), and SIM-392 Olympics + U18/U21 youth "
            "alongside baseline regional cups and WBC."
        ),
    },
]


@contextmanager
def temporary_seed_profile(profile: str) -> Iterator[None]:
    """Temporarily swap LEAGUE_SPECS / TOURNAMENT_SPECS / RELEGATION_RULES for seeding."""
    import backend.postseason_seed as postseason_seed
    import backend.seed as seed_module

    profile_key = profile.strip().lower()
    old_league = LEAGUE_SPECS
    old_tourn = TOURNAMENT_SPECS
    old_rules = RELEGATION_RULES
    old_seed_league = seed_module.LEAGUE_SPECS
    old_seed_rules = seed_module.RELEGATION_RULES
    old_ps_tourn = postseason_seed.TOURNAMENT_SPECS

    if profile_key in {"empty", "commissioner", "world-cup-only", "world_cup", "world-cup"}:
        # Commissioner / legacy WC template ids seed nations only until WC is redesigned.
        new_league: list[dict] = []
        new_tourn: list[dict] = []
        new_rules: list[dict] = []
    elif profile_key in {"olympics", "olympics-only", "olympics_only"}:
        new_league = []
        new_tourn = [olympics_spec()]
        new_rules = []
    elif profile_key in {"full", "eight-league", "eight_league"}:
        new_league = list(TEMPLATE_LEAGUE_SPECS)
        new_tourn = list(TEMPLATE_TOURNAMENT_SPECS)
        new_rules = list(TEMPLATE_RELEGATION_RULES)
    elif profile_key in {"super-test", "super_test"}:
        new_league = build_super_test_league_specs()
        new_tourn = build_super_test_tournament_specs()
        new_rules = list(SUPER_TEST_RELEGATION_RULES)
    else:
        raise ValueError(f"Unknown seed profile: {profile}")

    globals()["LEAGUE_SPECS"] = new_league
    globals()["TOURNAMENT_SPECS"] = new_tourn
    globals()["RELEGATION_RULES"] = new_rules
    seed_module.LEAGUE_SPECS = new_league
    seed_module.RELEGATION_RULES = new_rules
    postseason_seed.TOURNAMENT_SPECS = new_tourn
    try:
        yield
    finally:
        globals()["LEAGUE_SPECS"] = old_league
        globals()["TOURNAMENT_SPECS"] = old_tourn
        globals()["RELEGATION_RULES"] = old_rules
        seed_module.LEAGUE_SPECS = old_seed_league
        seed_module.RELEGATION_RULES = old_seed_rules
        postseason_seed.TOURNAMENT_SPECS = old_ps_tourn