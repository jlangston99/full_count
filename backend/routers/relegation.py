"""
FILE GUIDE — Relegation playoffs (WIP)
======================================

API area: Promotion/relegation playoff series rows (home/away, winner).

Example URLs:
  GET /api/relegation-playoffs

Who calls it:
  - Documented in `docs/api-reference.md` and `docs/promotion-relegation.md`.
  - No dedicated frontend page yet; standings show zones via relegation-rules
    on the leagues router instead.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import RelegationPlayoff


router = APIRouter(prefix="/api", tags=["relegation"])


# =============================================================================
# Relegation playoff list
# =============================================================================


@router.get("/relegation-playoffs")
def list_relegation_playoffs(db: Session = Depends(get_db)) -> list[dict]:
    """
    Return every relegation playoff matchup in the database.

    When a UI is built, the user would see home vs away teams, series status,
    and which club won the playoff to stay up or go down.
    """
    rows = db.scalars(select(RelegationPlayoff)).all()
    # Plain: flat rows — ids, season, teams, status, winner (no nested team names yet).
    return [
        {
            "id": row.id,
            "rule_id": row.rule_id,
            "season": row.season,
            "home_team_id": row.home_team_id,
            "away_team_id": row.away_team_id,
            "tournament_id": row.tournament_id,
            "status": row.status,
            "winner_team_id": row.winner_team_id,
        }
        for row in rows
    ]
