# =============================================================================
# FILE GUIDE — backend/two_way.py
# =============================================================================
# What this file does:
#   Shared helpers for two-way (hit + pitch) players — intake rate, dual skill
#   rows, and SQL filters so leaderboards include them on both sides.
#
# In plain English:
#   A two-way player is flagged on the player row and carries both batting and
#   pitching ratings. About 2% of new amateurs get the flag; the same-game rest
#   rule lives in the sim engine (pitch that day → no hitting that day, etc.).
# =============================================================================

from __future__ import annotations

import random
from typing import Any

from sqlalchemy import or_

from backend.models import Player

# ~1–3% amateur intake (SIM-231 B1).
TWO_WAY_INTAKE_RATE = 0.02
# Rare mid-career conversion when primary overall is already strong.
TWO_WAY_CONVERSION_RATE = 0.005
TWO_WAY_CONVERSION_OVERALL = 58

PITCHER_POSITIONS = frozenset({"SP", "RP", "CL"})
HITTER_SKILL_KEYS = ("contact", "power", "eye", "speed")
PITCHER_SKILL_KEYS = ("velocity", "control", "stuff", "stamina")


def is_two_way(player: Any) -> bool:
    """True when the player is flagged as a two-way athlete."""
    return bool(getattr(player, "is_two_way", False))


def has_batting_skills(skills: Any) -> bool:
    """True when at least one batting rating is populated."""
    return any(getattr(skills, key, None) is not None for key in HITTER_SKILL_KEYS)


def has_pitching_skills(skills: Any) -> bool:
    """True when at least one pitching rating is populated."""
    return any(getattr(skills, key, None) is not None for key in PITCHER_SKILL_KEYS)


def roll_two_way(rng: random.Random, *, rate: float = TWO_WAY_INTAKE_RATE) -> bool:
    """Return True when intake should create a two-way player."""
    return rng.random() < rate


def merge_two_way_skills(
    hitter_skills: dict[str, int | None],
    pitcher_skills: dict[str, int | None],
    *,
    compute_overall,
    max_pot: int = 80,
) -> dict[str, int | None]:
    """
    Combine batting and pitching skill maps into one dual-rated row.

    Defense prefers the stronger of the two draws; overall is recomputed.
    """
    merged: dict[str, int | None] = {
        "contact": hitter_skills.get("contact"),
        "power": hitter_skills.get("power"),
        "eye": hitter_skills.get("eye"),
        "speed": hitter_skills.get("speed"),
        "velocity": pitcher_skills.get("velocity"),
        "control": pitcher_skills.get("control"),
        "stuff": pitcher_skills.get("stuff"),
        "stamina": pitcher_skills.get("stamina"),
        "defense": max(
            int(hitter_skills.get("defense") or 40),
            int(pitcher_skills.get("defense") or 40),
        ),
    }
    try:
        merged["overall"] = compute_overall(merged, max_pot=max_pot)
    except TypeError:
        merged["overall"] = compute_overall(merged)
    defense = int(merged["defense"] or 40)
    for key in ("field_range", "arm", "glove"):
        merged[key] = max(
            int(hitter_skills.get(key) or defense),
            int(pitcher_skills.get(key) or defense),
        )
    return merged


def complementary_skills_for_conversion(
    position: str,
    rng: random.Random,
    *,
    max_pot: int = 80,
    clamp,
) -> dict[str, int | None]:
    """Seed the missing skill side when converting an existing player to two-way."""
    high = max(20, min(65, max_pot))
    if position in PITCHER_POSITIONS:
        return {
            "contact": clamp(rng.normalvariate(42, 10), 20, high),
            "power": clamp(rng.normalvariate(40, 10), 20, high),
            "eye": clamp(rng.normalvariate(40, 10), 20, high),
            "speed": clamp(rng.normalvariate(40, 10), 20, high),
        }
    stamina_mean = 50 if position == "DH" else 42
    return {
        "velocity": clamp(rng.normalvariate(42, 10), 20, high),
        "control": clamp(rng.normalvariate(40, 10), 20, high),
        "stuff": clamp(rng.normalvariate(42, 10), 20, high),
        "stamina": clamp(rng.normalvariate(stamina_mean, 10), 20, high),
    }


def leaderboard_position_filter(*, pitcher_positions: bool):
    """
    SQLAlchemy filter: traditional position class, plus all two-way players.

    Qualification (min PA / min IP) still drops empty dual lines.
    """
    if pitcher_positions:
        return or_(Player.position.in_(tuple(PITCHER_POSITIONS)), Player.is_two_way.is_(True))
    return or_(Player.position.notin_(tuple(PITCHER_POSITIONS)), Player.is_two_way.is_(True))
