# =============================================================================
# FILE GUIDE — backend/sim/career_curve.py
# =============================================================================
# What this file does:
#   Age bounds, youth-event rules, and amateur pool sizing (SIM-229).
#   The offseason skill math lives in backend.sim.development (SIM-230 / SIM-291)
#   and uses these bounds so ages 15–18 stay off the fast-growth table.
#
# In plain English:
#   Nobody is created younger than 15. 60 is only a hard ceiling — typical
#   retirement is still much earlier. From 15 through 18, skills barely move.
#   After that, each player grows on their own shape (early, steady, or late)
#   until their own peak, then declines steady, mid, or steep. There is no U15.
# =============================================================================

from __future__ import annotations

import math
from datetime import date

# Intake and every persisted age stay inside this range.
MIN_PLAYER_AGE = 15
MAX_PLAYER_AGE = 60

# Inclusive. The offseason a player turns 19 is the first accelerated tick.
# development.YOUTH_AGE_MAX tracks this value.
SLOW_GROWTH_MAX_AGE = 18

# One-time backfill ages 15–20 so U21 has players immediately. Annual intake
# after that is age 15 only; those players age forward in the shared loop.
# The constant name is historical. This world has no draft.
PRE_DRAFT_MAX_AGE = 20

# Youngest international youth event is U18. U15 is not a real event.
YOUTH_EVENT_MAX_AGE = {"U18": 18, "U21": 21}

# Inclusive. Amateurs this age or younger stay in the youth pool for U18/U21.
# The offseason they are older, they enter free agency. There is no draft.
AMATEUR_POOL_MAX_AGE = YOUTH_EVENT_MAX_AGE["U21"]

# SIM-229 C1. Documented here so intake and tests share one formula.
POOL_MIN = 30
POOL_MAX = 80


def advance_age(age: int) -> tuple[int, bool]:
    """
    Add one year, but never past 60.

    Returns ``(new_age, hit_ceiling)``. A player already at 60 does not become
    61; the caller retires them. Typical retirements still happen via SIM-232
    well before this ceiling.
    """
    current = int(age)
    if current >= MAX_PLAYER_AGE:
        return MAX_PLAYER_AGE, True
    return current + 1, False


def youth_event_max_age(event: str) -> int:
    """
    Age cap for an international youth event.

    U15 is rejected. The youngest event is U18; U21 is the next window.
    """
    key = (event or "").strip().upper()
    if key == "U15":
        raise ValueError(
            "There is no U15 tournament. The youngest international youth event is U18."
        )
    if key not in YOUTH_EVENT_MAX_AGE:
        raise ValueError(f"Unknown youth event {event!r}. Use U18 or U21.")
    return YOUTH_EVENT_MAX_AGE[key]


def youth_events_for_age(age: int) -> list[str]:
    """Events an amateur of this age can be selected for. Never includes U15."""
    years = int(age)
    events: list[str] = []
    if MIN_PLAYER_AGE <= years <= YOUTH_EVENT_MAX_AGE["U18"]:
        events.append("U18")
    if MIN_PLAYER_AGE <= years <= YOUTH_EVENT_MAX_AGE["U21"]:
        events.append("U21")
    return events


def birth_date_for_season_age(age: int, season: int) -> date:
    """
    January 1 of the birth year that makes ``age`` true on 31 December of ``season``.

    Used when a player is created with an integer age and no calendar birthday yet.
    """
    return date(int(season) - int(age), 1, 1)


def offseason_cutoff(season: int) -> date:
    """
    Age-as-of date for youth events: 31 December of the tournament season.

    That is the offseason of that year. A birthday during the season counts.
    ``age_year`` is inclusive, so a player who is 18 on this date can play U18.
    """
    return date(int(season), 12, 31)


def age_as_of_offseason(birth_date: date, season: int) -> int:
    """Completed years on the offseason cutoff. This is the youth eligibility age."""
    cutoff = offseason_cutoff(season)
    years = cutoff.year - birth_date.year
    if (cutoff.month, cutoff.day) < (birth_date.month, birth_date.day):
        years -= 1
    return years


def amateur_backfill_skill_bonus(age: int) -> int:
    """
    Extra points on a one-time older amateur (19–20).

    Ages 15–18 stay on the raw draw: that window does not really progress.
    A 19- or 20-year-old backfill has already had a couple of growth years.
    """
    if int(age) <= SLOW_GROWTH_MAX_AGE:
        return 0
    return (int(age) - SLOW_GROWTH_MAX_AGE) * 2


def amateurs_per_age_year(*, population: int, baseball_quality: int) -> int:
    """
    Amateurs created per nation per age year (SIM-229 C1). Clamped to [30, 80].

    Population uses log10 so a nation around 1 million people sits on the floor
    and a nation around 1 billion sits on the ceiling::

        base = 30 + 50 * clamp((log10(pop) - 6) / 3, 0, 1)

    Missing or zero population uses the floor (30). Baseball quality 0–6 adds
    up to +8, then the total is clamped to [30, 80] again.
    """
    pop = int(population or 0)
    if pop <= 0:
        base = float(POOL_MIN)
    else:
        logp = math.log10(max(pop, 1))
        span = max(0.0, min(1.0, (logp - 6.0) / 3.0))
        base = POOL_MIN + (POOL_MAX - POOL_MIN) * span
    quality = max(0, min(6, int(baseball_quality or 0)))
    total = base + (8.0 * quality / 6.0)
    return int(max(POOL_MIN, min(POOL_MAX, round(total))))
