"""
FILE GUIDE — Calendar & latest results
======================================

API area: Season timeline and the most recent simulation headline.

Example URLs:
  GET /api/calendar/{season}     — ordered list of season phases (league, playoffs, etc.)
  GET /api/results/latest        — headline from the last sim step (score, champion, etc.)

Who calls it:
  - Calendar.jsx — draws the season phase bar for a chosen year.
  - Home.jsx, NextEventResults.jsx, lib/season.js — show "what just happened" after sim.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import SimulationResult
from backend.sim.digest import build_latest_digest
from backend.sim.league_calendar import sync_league_phase_end_day


router = APIRouter(prefix="/api", tags=["calendar"])


# =============================================================================
# Season calendar
# =============================================================================


@router.get("/calendar/{season}")
def get_calendar(season: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return the year list in play order.

    Each row is an event (offseason, a cup, the Big XII family, league, playoffs,
    or GAC). League rows still carry the regular-season day range.
    """
    from backend.models import CurrentSeasonState
    from backend.sim.season_schedule import schedule_payload

    sync_league_phase_end_day(db, season)
    db.flush()
    state = db.get(CurrentSeasonState, 1)
    current_id = None
    if state is not None and int(state.season) == int(season):
        current_id = state.current_schedule_id
    payload = schedule_payload(db, season, current_id=current_id)
    db.commit()
    return payload


@router.patch("/calendar/{season}/order")
def reorder_calendar(season: int, payload: dict, db: Session = Depends(get_db)) -> list[dict]:
    """Move one event up or down, or replace the whole year order."""
    from backend.models import CurrentSeasonState
    from backend.sim.season_schedule import move_schedule_row, reorder_schedule, schedule_payload

    try:
        if payload.get("order"):
            reorder_schedule(db, season, [int(row_id) for row_id in payload["order"]])
        else:
            direction = str(payload.get("direction") or "")
            row_id = payload.get("id")
            if row_id is None:
                raise ValueError("id is required.")
            move_schedule_row(db, season, int(row_id), direction)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    state = db.get(CurrentSeasonState, 1)
    current_id = state.current_schedule_id if state is not None and int(state.season) == int(season) else None
    return schedule_payload(db, season, current_id=current_id)


# =============================================================================
# Latest simulation result
# =============================================================================


@router.get("/results/latest")
def get_latest_results(db: Session = Depends(get_db)) -> dict | None:
    """
    Return the newest simulation result row, or null if nothing has been simmed yet.

    The Home page and Next Event panel use this for a short headline (e.g. final
    score, tournament round complete). `payload` may hold box score snippets or
    highlight bullets depending on result_type.
    """
    row = db.scalar(select(SimulationResult).order_by(desc(SimulationResult.created_at)))
    if row is None:
        # Plain: no sim history — frontend shows empty / placeholder state.
        return None
    # Plain: flatten DB row into JSON; created_at as ISO string for display.
    # SIM-508 adds a bounded digest scoped to the newest completed sim job.
    return {
        "id": row.id,
        "season": row.season,
        "result_type": row.result_type,
        "headline": row.headline,
        "payload": row.payload,
        "created_at": row.created_at.isoformat(),
        "digest": build_latest_digest(
            db,
            season=int(row.season),
            result_payload=row.payload if isinstance(row.payload, dict) else None,
            result_created_at=row.created_at,
        ),
    }
