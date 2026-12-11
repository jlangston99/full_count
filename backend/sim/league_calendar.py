# =============================================================================
# FILE GUIDE — backend/sim/league_calendar.py
# =============================================================================
# What this file does:
#   Keeps the "league phase" calendar in sync with the actual schedule. The
#   league phase should end on the same day as the last regular-season game.
#
# In plain English:
#   When you generate a schedule, the season calendar needs to know how long
#   the league portion lasts. This file counts scheduled games and updates
#   the calendar's end day so simulation does not end the league too early
#   or run past the final game date.
# =============================================================================

from __future__ import annotations

from datetime import date

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.models import Game, SeasonCalendar


# -----------------------------------------------------------------------------
# Internal helpers
# -----------------------------------------------------------------------------


def _season_epoch(season: int) -> date:
    """Return January 1 of the given season year (day 1 of the in-game calendar)."""
    return date(season, 1, 1)


def _league_calendar_row(db: Session, season: int) -> SeasonCalendar | None:
    """Load the SeasonCalendar row for the league phase of a season."""
    return db.scalar(
        select(SeasonCalendar).where(and_(SeasonCalendar.season == season, SeasonCalendar.phase == "league"))
    )


# -----------------------------------------------------------------------------
# Public API — league phase length
# -----------------------------------------------------------------------------


def compute_league_phase_end_day(db: Session, season: int) -> int:
    """League phase length follows the last scheduled regular-season game day."""
    row = _league_calendar_row(db, season)
    start_day = row.start_day if row is not None and row.start_day is not None else 1
    max_date = db.scalar(
        select(func.max(Game.date)).where(and_(Game.season == season, Game.game_type == "regular"))
    )
    if max_date is None:
        return start_day
    # Plain: Convert calendar date to "day number" counting from Jan 1 of that season.
    span = (max_date - _season_epoch(season)).days + 1
    return max(start_day, span)


def sync_league_phase_end_day(db: Session, season: int) -> int:
    """Recompute and save the league phase end day for one season."""
    end_day = compute_league_phase_end_day(db, season)
    row = _league_calendar_row(db, season)
    if row is not None:
        row.end_day = end_day
    return end_day


def sync_league_phase_end_days(db: Session) -> bool:
    """Recompute league end days for every season that has regular games."""
    seasons = db.scalars(select(Game.season).where(Game.game_type == "regular").distinct()).all()
    changed = False
    for season in seasons:
        row = _league_calendar_row(db, season)
        if row is None:
            continue
        end_day = compute_league_phase_end_day(db, season)
        if row.end_day != end_day:
            row.end_day = end_day
            changed = True
    return changed
