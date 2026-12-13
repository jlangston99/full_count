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

import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from backend.almanac import get_league_season_almanac, get_tournament_almanac
from backend.database import get_db
from backend.models import League, Tournament
from backend.yearbook import get_yearbook, list_yearbook_seasons

router = APIRouter(prefix="/api/almanac", tags=["almanac"])

# Save identity is not in the URL; Vary keeps browser HTTP cache save-scoped.
SAVE_CACHE_VARY = "X-Full-Count-Save"
# Frozen snapshots may be reused by the browser; never marked immutable.
ARCHIVED_CACHE_CONTROL = "private, max-age=86400"
LIVE_CACHE_CONTROL = "no-store"


def archived_almanac_json(payload: dict) -> JSONResponse:
    """Return a completed almanac snapshot with save-scoped HTTP cache headers."""
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str)
    etag = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return JSONResponse(
        content=payload,
        headers={
            "Cache-Control": ARCHIVED_CACHE_CONTROL,
            "Vary": SAVE_CACHE_VARY,
            "ETag": f'"{etag}"',
        },
    )


def live_almanac_json(payload: dict) -> JSONResponse:
    """Catalog or in-progress almanac reads must not sit in the HTTP cache."""
    return JSONResponse(content=payload, headers={"Cache-Control": LIVE_CACHE_CONTROL})


@router.get("/years")
def get_yearbook_years(db: Session = Depends(get_db)) -> JSONResponse:
    """List seasons that have a frozen yearbook snapshot, newest first."""
    return live_almanac_json({"seasons": list_yearbook_seasons(db)})


@router.get("/year/{year}")
def get_yearbook_for_season(year: int, db: Session = Depends(get_db)) -> JSONResponse:
    """Return the frozen yearbook for one completed season, blurbs included."""
    payload = get_yearbook(db, year, backfill=True)
    if payload is None:
        raise HTTPException(status_code=404, detail="Yearbook snapshot not available for this season.")
    return archived_almanac_json(payload)


@router.get("/league/{league_id}/season/{year}")
def get_league_almanac(league_id: int, year: int, db: Session = Depends(get_db)) -> JSONResponse:
    """Return archived league-season summary: champion, standings, leaders, awards."""
    league = db.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")
    payload = get_league_season_almanac(db, league_id=league_id, season=year)
    if payload is None:
        raise HTTPException(status_code=404, detail="Almanac not available for this league and season.")
    return archived_almanac_json(payload)


@router.get("/tournament/{tournament_id}")
def get_tournament_almanac_route(tournament_id: int, db: Session = Depends(get_db)) -> JSONResponse:
    """Return archived tournament edition: champion, stages, leaders, awards."""
    tournament = db.get(Tournament, tournament_id)
    if tournament is None:
        raise HTTPException(status_code=404, detail="Tournament not found.")
    payload = get_tournament_almanac(db, tournament_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Almanac not available for this tournament edition.")
    if tournament.status == "complete":
        return archived_almanac_json(payload)
    return live_almanac_json(payload)
