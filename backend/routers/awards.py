"""
FILE GUIDE — Season awards API (SIM-234)
========================================
Queryable honor roll and commissioner-visible formula docs.

  GET /api/awards/formulas
  GET /api/awards/league/{league_id}/season/{season}
  GET /api/awards/tournament/{tournament_id}
  GET /api/awards/player/{player_id}
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.awards import (
    AWARD_FORMULA_DOCS,
    AWARD_TYPE_LABELS,
    list_league_awards,
    list_player_awards,
    list_tournament_awards,
)
from backend.database import get_db
from backend.models import League, Tournament

router = APIRouter(prefix="/api/awards", tags=["awards"])


@router.get("/formulas")
def get_award_formulas() -> dict:
    """Commissioner-readable award formulas (not a black box)."""
    return {
        "awards": [
            {
                "award_type": key,
                "short_label": AWARD_TYPE_LABELS.get(key, key),
                **docs,
            }
            for key, docs in AWARD_FORMULA_DOCS.items()
        ]
    }


@router.get("/league/{league_id}/season/{season}")
def get_league_season_awards(league_id: int, season: int, db: Session = Depends(get_db)) -> dict:
    league = db.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")
    awards = list_league_awards(db, league_id=league_id, season=season)
    return {
        "league_id": league_id,
        "league_name": league.name,
        "season": season,
        "awards": awards,
        "formulas": AWARD_FORMULA_DOCS,
    }


@router.get("/tournament/{tournament_id}")
def get_tournament_awards(tournament_id: int, db: Session = Depends(get_db)) -> dict:
    tournament = db.get(Tournament, tournament_id)
    if tournament is None:
        raise HTTPException(status_code=404, detail="Tournament not found.")
    awards = list_tournament_awards(db, tournament_id=tournament_id)
    return {
        "tournament_id": tournament_id,
        "tournament_name": tournament.name,
        "season": tournament.season,
        "awards": awards,
        "formulas": AWARD_FORMULA_DOCS,
    }


@router.get("/player/{player_id}")
def get_player_awards(player_id: int, db: Session = Depends(get_db)) -> dict:
    return {"player_id": player_id, "awards": list_player_awards(db, player_id=player_id)}
