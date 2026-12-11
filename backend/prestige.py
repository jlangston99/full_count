"""
FILE GUIDE — Prestige scale for leagues and tournaments
=======================================================
Creator-set importance (1–10). Used for Elo K-factor and Legacy ranking pots.
"""

from __future__ import annotations

PRESTIGE_MIN = 1
PRESTIGE_MAX = 10
PRESTIGE_DEFAULT = 5

# Seed defaults by abbreviation / known event name keys.
TOURNAMENT_PRESTIGE_DEFAULTS: dict[str, int] = {
    "WBC": 10,
    "World Baseball Classic": 10,
    "OLY": 10,
    "Olympics": 10,
    "World Cup": 9,
    "GAC": 8,
    "Global Assembly of Champions": 8,
    "Euro": 7,
    "AFRC": 6,
    "WAC": 6,
    "AMRC": 7,
    "PIL": 6,
    "Big Ten": 6,
    "USAP": 7,
    "Middle America": 6,
}

LEAGUE_PRESTIGE_DEFAULTS: dict[str, int] = {
    "NABL": 7,
    "PBL": 6,
    "TAL": 6,
    "ESL": 5,
    "ABC": 4,
    "BFA": 5,
    "CCAA": 6,
    "LSAB": 6,
}


def clamp_prestige(value: int | None, *, default: int = PRESTIGE_DEFAULT) -> int:
    """Clamp prestige into 1–10."""
    if value is None:
        return default
    return max(PRESTIGE_MIN, min(PRESTIGE_MAX, int(value)))


def k_factor_for_prestige(prestige: int | None) -> float:
    """Elo K-factor from prestige: ~18 at 1, ~40 at 10."""
    p = clamp_prestige(prestige)
    return 16.0 + p * 2.4


def pot_for_prestige(prestige: int | None) -> int:
    """Legacy placement pot size: 40 * prestige (40…400)."""
    return 40 * clamp_prestige(prestige)


def resolve_tournament_prestige_default(name: str | None, abbreviation: str | None = None) -> int:
    """Look up a seed default prestige for a known tournament."""
    if abbreviation and abbreviation.upper() in TOURNAMENT_PRESTIGE_DEFAULTS:
        return TOURNAMENT_PRESTIGE_DEFAULTS[abbreviation.upper()]
    if name:
        if name in TOURNAMENT_PRESTIGE_DEFAULTS:
            return TOURNAMENT_PRESTIGE_DEFAULTS[name]
        lower = name.lower()
        if "world baseball classic" in lower or abbreviation == "WBC":
            return 10
        if "olympics" in lower or abbreviation == "OLY":
            return 10
        if "world cup" in lower:
            return 9
        if "global assembly" in lower or abbreviation == "GAC":
            return 8
        if "playoff" in lower:
            return 4
    return PRESTIGE_DEFAULT


def resolve_league_prestige_default(abbreviation: str | None, name: str | None = None) -> int:
    """Look up a seed default prestige for a known league."""
    if abbreviation and abbreviation.upper() in LEAGUE_PRESTIGE_DEFAULTS:
        return LEAGUE_PRESTIGE_DEFAULTS[abbreviation.upper()]
    if name and name in LEAGUE_PRESTIGE_DEFAULTS:
        return LEAGUE_PRESTIGE_DEFAULTS[name]
    return PRESTIGE_DEFAULT
