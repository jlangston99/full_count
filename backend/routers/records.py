"""
FILE GUIDE — record books API (SIM-236)
=======================================
GET /api/records/league/{id}?scope=season|career&from_season=&to_season=
GET /api/records/tournament?class=World%20Cup&scope=season|career

Current holders plus recent break notes for commissioner record books.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import League
from backend.record_books import (
    SCOPE_CAREER,
    SCOPE_SEASON,
    get_league_record_book,
    get_tournament_record_book,
)

router = APIRouter(prefix="/api/records", tags=["records"])


@router.get("/league/{league_id}")
def get_league_records(
    league_id: int,
    scope: str | None = Query(default=None, pattern="^(season|career)$"),
    from_season: int | None = Query(default=None),
    to_season: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """Return current single-season and/or career holders for one league."""
    league = db.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")
    if scope is not None and scope not in {SCOPE_SEASON, SCOPE_CAREER}:
        raise HTTPException(status_code=400, detail="scope must be season or career.")
    return get_league_record_book(
        db,
        league_id=league_id,
        scope=scope,
        from_season=from_season,
        to_season=to_season,
    )


@router.get("/tournament")
def get_tournament_records(
    tournament_class: str = Query(alias="class", min_length=1),
    scope: str | None = Query(default=None, pattern="^(season|career)$"),
    from_season: int | None = Query(default=None),
    to_season: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """Return holders for a tournament class (recurring name)."""
    return get_tournament_record_book(
        db,
        tournament_class=tournament_class,
        scope=scope,
        from_season=from_season,
        to_season=to_season,
    )
