"""
Shared tiebreaker criterion ids for pool/Swiss stages and league playoff ties.

Omit the ``tiebreakers`` key from config → pool engines use the Default ladder
(mini_table → h2h → game). When present, value is an ordered list of criterion
ids walked until ties break.
"""

from __future__ import annotations

from typing import Any

# Criterion ids accepted in stage.config["tiebreakers"] / entry_config["tiebreakers"].
H2H = "h2h"
RUN_DIFF = "run_diff"
RUNS_SCORED = "runs_scored"
RUNS_ALLOWED = "runs_allowed"
MINI_TABLE = "mini_table"
GAME = "game"
RUNS_PER_OUT = "runs_per_out"
RUNS_ALLOWED_PER_IP = "runs_allowed_per_ip"
RUNS_SCORED_PER_AB = "runs_scored_per_ab"
DRAW = "draw"
SEED = "seed"  # Legacy alias for DRAW (still accepted in stored payloads).

# Map legacy / alternate ids onto canonical criterion ids before validation.
CRITERION_ALIASES: dict[str, str] = {
    SEED: DRAW,
}

VALID_CRITERIA: frozenset[str] = frozenset(
    {
        H2H,
        RUN_DIFF,
        RUNS_SCORED,
        RUNS_ALLOWED,
        MINI_TABLE,
        GAME,
        RUNS_PER_OUT,
        RUNS_ALLOWED_PER_IP,
        RUNS_SCORED_PER_AB,
        DRAW,
    }
)

# Named presets for Create/Edit Tournament and League UI (SIM-416).
PRESET_DEFAULT: list[str] = [MINI_TABLE, H2H, GAME]
PRESET_NO_GAMES: list[str] = [
    MINI_TABLE,
    H2H,
    RUN_DIFF,
    RUNS_SCORED,
    RUNS_ALLOWED_PER_IP,
    RUNS_SCORED_PER_AB,
    DRAW,
]

PRESETS: dict[str, list[str]] = {
    "default": list(PRESET_DEFAULT),
    "no_games": list(PRESET_NO_GAMES),
}


def canonicalize_criterion(raw: str) -> str | None:
    """Return a canonical criterion id, or None if unknown."""
    key = raw.strip()
    if not key:
        return None
    key = CRITERION_ALIASES.get(key, key)
    if key not in VALID_CRITERIA:
        return None
    return key


def parse_tiebreakers(config: dict[str, Any] | None) -> list[str] | None:
    """
    Read an ordered criteria list from a config dict.

    Returns None when the key is omitted or null (callers use Default ladder).
    Unknown ids are dropped; aliases (seed→draw) are canonicalized; duplicates
    are ignored (first wins). An explicit empty list means "no authored
    criteria" after filtering → treat as omit.
    """
    if not isinstance(config, dict) or "tiebreakers" not in config:
        return None
    raw = config.get("tiebreakers")
    if raw is None:
        return None
    if not isinstance(raw, list):
        return None
    ordered: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        key = canonicalize_criterion(item)
        if key is None or key in seen:
            continue
        ordered.append(key)
        seen.add(key)
    return ordered


def normalize_tiebreakers(raw: Any) -> list[str] | None:
    """
    Normalize a payload value into a stored criteria list, or None to omit the key.

    None / missing → omit. Non-list → omit. Empty after filtering → omit (Default).
    """
    if raw is None:
        return None
    if not isinstance(raw, list):
        return None
    parsed = parse_tiebreakers({"tiebreakers": raw})
    if not parsed:
        return None
    return parsed


def effective_pool_tiebreakers(config: dict[str, Any] | None) -> list[str]:
    """
    Criteria ladder used for pool/Swiss ranking.

    Authored list when present; otherwise the Default preset
    (mini_table → h2h → game).
    """
    authored = parse_tiebreakers(config if isinstance(config, dict) else None)
    if authored is not None:
        return authored
    return list(PRESET_DEFAULT)
