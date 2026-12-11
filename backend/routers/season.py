"""
FILE GUIDE — Current season clock
=================================

API area: What year/phase/day the simulation is on, and which years have data.

Example URLs:
  GET /api/season/state
  GET /api/season/years

Who calls it:
  - App.jsx shell, Home.jsx, Players.jsx, History.jsx, lib/season.js — season
    label in header, phase for SimMenu bulk options, year dropdowns.
  - SimMenu.jsx reads `current_phase` to swap "sim to midseason" vs "sim to
    next round" options.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, union
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.league_edit_guards import is_offseason, next_event_enters_offseason
from backend.models import CurrentSeasonState, Game, PlayerSeasonStats, TeamSeasonHistory
from backend.sim.calendar import get_season_progress_metrics, offseason_needs_confirm
from backend.sim_clock import clock_fields
from backend import world_io


router = APIRouter(prefix="/api/season", tags=["season"])


# =============================================================================
# Live season state
# =============================================================================


@router.get("/state")
def get_season_state(db: Session = Depends(get_db)) -> dict:
    """
    Return the simulation clock: season year and Day X of that year.

    Across the app the user sees "Day 42, 2006" in the header. SIM-339: ``day``
    and ``game_number`` are season-monotonic (not phase-local); ``current_date``
    stays on the payload for the engine; the UI must not show months.
    Includes ``save_name`` (active save display name) for sidebar branding.
    """
    if not world_io.has_active_world():
        raise HTTPException(status_code=409, detail="No active world. Create or load a world first.")
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        raise HTTPException(status_code=404, detail="Current season state is not initialized.")
    metrics = get_season_progress_metrics(db, state)
    clock = clock_fields(state.current_date, state.season, fallback_day=state.phase_day)
    # Plain: merge DB state row with computed progress fields for the UI.
    from backend.sim.season_schedule import active_event_fields

    event_fields = active_event_fields(db, state)
    payload = {
        "season": state.season,
        "current_phase": state.current_phase,
        "phase_day": state.phase_day,
        **event_fields,
        "current_date": state.current_date.isoformat() if state.current_date else None,
        **clock,
        "paused_for_review": state.paused_for_review,
        "save_name": world_io.get_active_save_name(db),
        "is_offseason": is_offseason(db),
        "offseason_pending": offseason_needs_confirm(state) if is_offseason(db) else False,
        "next_advance_enters_offseason": next_event_enters_offseason(db),
        **metrics,
    }
    db.commit()
    return payload


# =============================================================================
# Seasons with recorded data
# =============================================================================


@router.get("/years")
def get_season_years(db: Session = Depends(get_db)) -> list[int]:
    """
    Return distinct season years that appear in games, stats, or history.

    Year pickers on Leaderboards, Standings, and Calendar use this so the user
    can browse any season that has at least some rows in the database.
    Pre-epoch years (before 2000) are excluded — baseball starts at epoch.
    """
    from backend.sim_clock import EPOCH_YEAR

    stmt = union(
        select(Game.season.label("season")),
        select(PlayerSeasonStats.season.label("season")),
        select(TeamSeasonHistory.season.label("season")),
    ).subquery()
    seasons = {
        row
        for row in db.scalars(select(stmt.c.season).distinct())
        if row is not None and int(row) >= EPOCH_YEAR
    }
    state = db.get(CurrentSeasonState, 1)
    if state is not None and int(state.season) >= EPOCH_YEAR:
        seasons.add(state.season)
    # Plain: sorted integers newest-first, e.g. [2026, 2025, ...].
    return sorted(seasons, reverse=True)
