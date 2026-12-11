"""
FILE GUIDE — Storylines API (SIM-238)
=====================================
Multi-day narrative arcs for Home and entity pages.

  GET /api/storylines?season=&status=active&league_id=&team_id=&tournament_id=
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.storylines import list_storylines

router = APIRouter(prefix="/api/storylines", tags=["storylines"])


@router.get("")
def get_storylines(
    season: int | None = Query(default=None),
    status: str | None = Query(default="active"),
    league_id: int | None = Query(default=None),
    team_id: int | None = Query(default=None),
    tournament_id: int | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> dict:
    """List storylines, defaulting to active arcs for the live news desk."""
    items = list_storylines(
        db,
        season=season,
        status=status or None,
        league_id=league_id,
        team_id=team_id,
        tournament_id=tournament_id,
        limit=limit,
    )
    return {"storylines": items, "count": len(items)}
