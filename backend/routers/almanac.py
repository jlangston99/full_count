"""
FILE GUIDE — almanac archive API
================================
GET /api/almanac/years
GET /api/almanac/year/{year}
GET /api/almanac/league/{id}/season/{year}
GET /api/almanac/tournament/{id}

League and tournament routes serve edition archives. The year routes serve
the frozen world yearbook (SIM-295), including narrative blurbs stored on
the snapshot.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.almanac import get_league_season_almanac, get_tournament_almanac
from backend.database import get_db
from backend.models import League, Tournament
from backend.yearbook import get_yearbook, list_yearbook_seasons

router = APIRouter(prefix="/api/almanac", tags=["almanac"])


@router.get("/years")
def get_yearbook_years(db: Session = Depends(get_db)) -> dict:
    """List seasons that have a frozen yearbook snapshot, newest first."""
    return {"seasons": list_yearbook_seasons(db)}


@router.get("/year/{year}")
def get_yearbook_for_season(year: int, db: Session = Depends(get_db)) -> dict:
    """Return the frozen yearbook for one completed season, blurbs included."""
    payload = get_yearbook(db, year, backfill=True)
    if payload is None:
        raise HTTPException(status_code=404, detail="Yearbook snapshot not available for this season.")
    return payload


@router.get("/league/{league_id}/season/{year}")
def get_league_almanac(league_id: int, year: int, db: Session = Depends(get_db)) -> dict:
    """Return archived league-season summary: champion, standings, leaders, awards."""
    league = db.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")
    payload = get_league_season_almanac(db, league_id=league_id, season=year)
    if payload is None:
        raise HTTPException(status_code=404, detail="Almanac not available for this league and season.")
    return payload


@router.get("/tournament/{tournament_id}")
def get_tournament_almanac_route(tournament_id: int, db: Session = Depends(get_db)) -> dict:
    """Return archived tournament edition: champion, stages, leaders, awards."""
    tournament = db.get(Tournament, tournament_id)
    if tournament is None:
        raise HTTPException(status_code=404, detail="Tournament not found.")
    payload = get_tournament_almanac(db, tournament_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Almanac not available for this tournament edition.")
    return payload
