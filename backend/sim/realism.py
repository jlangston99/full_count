"""
SIM-40 / SIM-296 — Engine realism helpers.

Platoon PA modifiers, position defense, pitcher rest, and fielding subskills
(range, arm, glove) plus official-scorer error rates.
"""

from __future__ import annotations

import random
from datetime import timedelta

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

# BIP spray weights by defensive slot (DH never fields).
BIP_FIELDER_WEIGHTS: dict[str, float] = {
    "P": 1.0,
    "C": 2.5,
    "1B": 9.0,
    "2B": 14.0,
    "3B": 11.0,
    "SS": 16.0,
    "LF": 12.0,
    "CF": 18.0,
    "RF": 12.0,
    # SIM-301 alternate defense shapes.
    "LCF": 15.0,
    "RCF": 15.0,
    "4B": 12.0,
}

STARTER_REST_DAYS = 4
RELIEVER_REST_DAYS = 1


def _hand(value: str | None) -> str:
    raw = (value or "R").strip().upper()[:1]
    return raw if raw in {"L", "R", "S"} else "R"


def platoon_pa_modifiers(bats: str | None, throws: str | None) -> tuple[float, float, float]:
    """
    Return (walk_mult, strikeout_mult, contact_mult) for batter bats vs pitcher throws.

    Opposite-hand matchups help the batter; same-hand helps the pitcher. Switch
    hitters get a mild opposite-hand edge either way.
    """
    if not throws:
        return 1.0, 1.0, 1.0
    batter = _hand(bats)
    arm = _hand(throws)
    if arm not in {"L", "R"}:
        return 1.0, 1.0, 1.0
    if batter == "S":
        return 1.03, 0.96, 1.03
    if batter != arm:
        return 1.06, 0.92, 1.05
    return 0.95, 1.08, 0.96


def normalize_fielder_defense(defense_rating: float | int | None) -> float:
    """Map a defense grade onto the resolve_pa defense-rate scale."""
    return min(0.96, max(0.52, float(defense_rating or 50) / 88.0))


# How much range (vs glove) turns a ball in play into an out.
# CF/SS live on range. Elite range makes LF/RF, 2B, and 3B stand out.
# Catcher range is fielding the ball on the play (bunts, popped fouls), not footspeed.
RANGE_BIP_SHARE: dict[str, float] = {
    "CF": 0.70,
    "SS": 0.66,
    "C": 0.58,
    "LF": 0.52,
    "RF": 0.50,
    "2B": 0.48,
    "3B": 0.45,
    "1B": 0.22,
    "P": 0.18,
    "LCF": 0.66,
    "RCF": 0.66,
    "4B": 0.50,
}

# How much arm changes extra-base attempts and throw-outs.
# RF and 3B throw the long ones; a plus arm makes CF and SS elite.
ARM_PLAY_WEIGHT: dict[str, float] = {
    "RF": 1.00,
    "3B": 0.92,
    "CF": 0.74,
    "SS": 0.70,
    "LF": 0.40,
    "2B": 0.36,
    "C": 0.30,
    "1B": 0.16,
    "P": 0.12,
    "LCF": 0.70,
    "RCF": 0.85,
    "4B": 0.40,
}

FIELDING_SUBSKILLS = ("field_range", "arm", "glove")
_PITCHER_POSITIONS = frozenset({"P", "SP", "RP", "CL"})


def field_position(position: str | None) -> str:
    """Normalize a defensive slot. Pitcher roles share one fielding profile."""
    pos = str(position or "").strip().upper()
    if pos in _PITCHER_POSITIONS:
        return "P"
    return pos


def lineup_position(entry) -> str:
    """Defensive slot for a lineup entry (DH stays DH; SP/RP/CL become P)."""
    pos = (
        getattr(entry, "defensive_position", None)
        or getattr(getattr(entry, "player", None), "position", None)
        or ""
    )
    return field_position(pos) if str(pos).strip().upper() != "DH" else "DH"


def find_defender(defense_lineup: list | None, position: str):
    """Return the lineup entry playing ``position``, or None."""
    target = field_position(position)
    for entry in defense_lineup or []:
        if lineup_position(entry) == target:
            return entry
    return None


def _raw_skill(skills, name: str) -> float | None:
    if skills is None:
        return None
    value = skills.get(name) if isinstance(skills, dict) else getattr(skills, name, None)
    if value is None:
        return None
    return float(value)


def skill_or_defense(skills, name: str) -> float:
    """Subskill rating, or the headline defense grade when the subskill is unset."""
    value = _raw_skill(skills, name)
    if value is not None:
        return value
    defense = _raw_skill(skills, "defense")
    return defense if defense is not None else 50.0


def effective_range_rating(skills, position: str | None) -> float:
    """
    Range used on a play.

    Catchers do not borrow footspeed — range is fielding the ball in front of them.
    Everywhere else, speed is mixed in when a range grade is actually stored.
    """
    pos = field_position(position)
    explicit = _raw_skill(skills, "field_range")
    if explicit is None or pos == "C":
        return explicit if explicit is not None else skill_or_defense(skills, "defense")
    speed = _raw_skill(skills, "speed")
    if speed is None:
        return explicit
    return explicit * 0.78 + speed * 0.22


def bip_defense_rating(skills, position: str | None) -> float:
    """
    Grade fed to ``normalize_fielder_defense`` for one ball in play.

    Range and glove do the work, weighted by position. The headline defense
    grade still anchors the rating so it stays one of the main five skills.
    """
    pos = field_position(position)
    share = RANGE_BIP_SHARE.get(pos, 0.45)
    glove = skill_or_defense(skills, "glove")
    ranged = effective_range_rating(skills, pos)
    defense = skill_or_defense(skills, "defense")
    components = share * ranged + (1.0 - share) * glove
    return 0.25 * defense + 0.75 * components


def error_probability(skills, position: str | None) -> float:
    """
    Chance a would-be out is ruled an error.

    Low base rate. A poor glove boots the ball; a range miss adds a smaller share.
    About 2.8% at average grades (~0.5–0.6 errors per team game).
    """
    glove = skill_or_defense(skills, "glove")
    ranged = effective_range_rating(skills, position)
    prob = 0.028 + (50.0 - glove) / 850.0 + (50.0 - ranged) / 1700.0
    return min(0.065, max(0.005, prob))


def arm_extra_base_delta(skills, position: str | None) -> float:
    """Subtract from an extra-base attempt. Positive means a stronger arm."""
    arm = skill_or_defense(skills, "arm")
    weight = ARM_PLAY_WEIGHT.get(field_position(position), 0.35)
    return ((arm - 50.0) / 140.0) * weight


def arm_kill_probability(skills, position: str | None) -> float:
    """Chance a runner who tries the extra base is thrown out."""
    arm = skill_or_defense(skills, "arm")
    weight = ARM_PLAY_WEIGHT.get(field_position(position), 0.35)
    base = 0.035 + (arm - 50.0) / 450.0
    return min(0.28, max(0.008, base * (0.30 + 0.70 * weight)))


def catcher_steal_success_delta(arm: float) -> float:
    """Added to steal-success probability. A stronger arm throws more runners out."""
    return -((float(arm) - 50.0) / 220.0)


def catcher_framing_modifiers(glove: float) -> tuple[float, float]:
    """
    Catcher glove is receiving and framing.

    Returns (walk_mult, strikeout_mult). A plus glove steals a few more strikes.
    """
    delta = (float(glove) - 50.0) / 900.0
    return (1.0 - delta, 1.0 + delta)


def draw_fielding_subskills(
    rng: random.Random,
    *,
    defense: int,
    speed: int | None,
    max_pot: int,
    hard_cap: int | None = None,
) -> dict[str, int]:
    """
    Draw range, arm, and glove around the headline defense grade.

    Range leans toward speed for non-catchers. Defense itself is not replaced.
    """
    from backend.skill_draw import scaled_skill_draw

    glove = scaled_skill_draw(rng, defense, 6, max_pot=max_pot, hard_cap=hard_cap)
    arm = scaled_skill_draw(rng, defense, 7, max_pot=max_pot, hard_cap=hard_cap)
    range_mean = float(defense)
    if speed is not None:
        range_mean = 0.72 * float(defense) + 0.28 * float(speed)
    field_range = scaled_skill_draw(rng, range_mean, 6, max_pot=max_pot, hard_cap=hard_cap)
    return {"field_range": field_range, "arm": arm, "glove": glove}


def pick_bip_fielder(defense_lineup: list, rng: random.Random):
    """
    Sample which fielder handles a ball in play from the defensive nine.

    Weights follow typical BIP spray (SS/CF most often). Falls back to a uniform
    pick among non-DH fielders when positions are missing.
    """
    if not defense_lineup:
        return None
    weighted: list[tuple[object, float]] = []
    for entry in defense_lineup:
        pos = lineup_position(entry)
        if pos == "DH":
            continue
        weight = BIP_FIELDER_WEIGHTS.get(pos, 8.0)
        weighted.append((entry, weight))
    if not weighted:
        return rng.choice(list(defense_lineup))
    total = sum(w for _, w in weighted)
    roll = rng.random() * total
    cumulative = 0.0
    for entry, weight in weighted:
        cumulative += weight
        if roll <= cumulative:
            return entry
    return weighted[-1][0]


def recent_pitcher_ids_for_teams(
    db: Session,
    team_ids: list[int] | set[int],
    game_date,
    *,
    within_days: int = RELIEVER_REST_DAYS,
) -> dict[int, set[int]]:
    """
    Player IDs who pitched for each team in the ``within_days`` window before game_date.

    Used for starter rest (4 days) and reliever rest (1 day).
    """
    from backend.models import BoxScoreLinePlayer, Game

    ids = [int(tid) for tid in team_ids]
    result: dict[int, set[int]] = {tid: set() for tid in ids}
    if game_date is None or not ids or within_days < 1:
        return result
    rows = db.execute(
        select(BoxScoreLinePlayer.team_id, BoxScoreLinePlayer.player_id)
        .join(Game, Game.id == BoxScoreLinePlayer.game_id)
        .where(
            and_(
                BoxScoreLinePlayer.team_id.in_(ids),
                BoxScoreLinePlayer.is_pitcher.is_(True),
                Game.date < game_date,
                Game.date >= game_date - timedelta(days=within_days),
            )
        )
    ).all()
    for team_id, player_id in rows:
        result.setdefault(int(team_id), set()).add(int(player_id))
    return result
