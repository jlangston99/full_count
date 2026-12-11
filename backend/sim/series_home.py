# =============================================================================
# FILE GUIDE — backend/sim/series_home.py
# =============================================================================
# What this file does:
#   Decides which team is "home" and which is "away" for each game in a
#   playoff or tournament series (best-of-3, best-of-5, best-of-7, etc.).
#
# In plain English:
#   In a 7-game series the pattern might be: home, home, away, away, home,
#   away, home. The higher seed usually gets more home games. This file
#   applies that pattern game by game.
#
# Example:
#   Game 3 of a best-of-5 with pattern "HAHAH" → higher seed is away.
# =============================================================================

from __future__ import annotations

# -----------------------------------------------------------------------------
# Default home/away patterns by series length
# H = higher seed at home, A = higher seed on the road
# -----------------------------------------------------------------------------

DEFAULT_SERIES_HOME_PATTERNS: dict[int, str] = {
    1: "H",
    3: "HAH",
    5: "HAHAH",
    7: "HHAAHAH",
}


def resolve_series_home_pattern(series_length: int, pattern: str | None = None) -> str:
    """Return the H/A home pattern for a series, using custom or default rules.

    Stage configs often store one ``series_home_pattern`` sized for ``default_games``.
    Individual slots can be shorter (e.g. BO1 with a leftover BO3 pattern) or longer
    (grand finals). Adapt rather than crash mid-sim:
      - longer pattern → use the prefix of length ``series_length``
      - shorter pattern → fall back to the canned default for that length
    """
    if series_length < 1:
        raise ValueError(f"series_length must be >= 1, got {series_length}.")
    if pattern:
        normalized = pattern.strip().upper()
        if normalized and any(char not in {"H", "A"} for char in normalized):
            raise ValueError("series_home_pattern may only contain H and A.")
        if len(normalized) == series_length:
            return normalized
        if len(normalized) > series_length:
            return normalized[:series_length]
        # Too short for this series — ignore and use length default below.
    default = DEFAULT_SERIES_HOME_PATTERNS.get(series_length)
    if default is None:
        # Unknown odd length (e.g. 9): higher seed hosts every game.
        return "H" * series_length
    return default


def home_team_id_for_series_game(
    *,
    higher_seed_team_id: int,
    lower_seed_team_id: int,
    game_number: int,
    series_length: int,
    pattern: str | None = None,
) -> tuple[int, int]:
    """Return (home_team_id, away_team_id) for one game in a seeded series."""
    resolved = resolve_series_home_pattern(series_length, pattern)
    # Plain: game_number is 1-based; pattern index is 0-based.
    side = resolved[game_number - 1]
    if side == "H":
        return higher_seed_team_id, lower_seed_team_id
    return lower_seed_team_id, higher_seed_team_id
