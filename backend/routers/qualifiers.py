"""
FILE GUIDE — Tournament qualifier berths (general)
==================================================

API area: Slots that award teams passage into future tournaments (by season).

Example URLs:
  GET   /api/qualifiers/{season}
  GET   /api/qualifiers/{season}?target_tournament_id=12
  PATCH /api/qualifiers/{spot_id}

Who calls it:
  - Tournament.jsx — season-wide berths table (`#berths` section).
  - TournamentBerthsPanel.jsx — manual team assignment dropdown per row.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import QualifierSpot
from backend.serializers import qualifier_spot_payload, qualifier_spot_payloads


router = APIRouter(prefix="/api/qualifiers", tags=["qualifiers"])


# =============================================================================
# List berths by season
# =============================================================================


@router.get("/{season}")
def get_season_qualifiers(
    season: int,
    target_tournament_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict]:
    """
    Return all qualifier spots targeting a season (optionally one tournament).

    The berths panel shows each row's source (standing rule, prior tournament),
    destination tournament, assigned team or TBD, and confirmation status.
    """
    query = select(QualifierSpot).where(QualifierSpot.target_season == season)
    if target_tournament_id is not None:
        query = query.where(QualifierSpot.target_tournament_id == target_tournament_id)
    spots = list(db.scalars(query.order_by(QualifierSpot.id)).all())
    # Plain: list of berth objects with team/tournament names resolved for display.
    return qualifier_spot_payloads(db, spots)


# =============================================================================
# Assign a team to a berth
# =============================================================================


@router.patch("/{spot_id}")
def assign_qualifier(spot_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Manually set which team holds a qualifier spot.

    After PATCH the row in the berths table shows the selected club/nation as
    confirmed instead of open or auto-filled. Body: `{ "team_id": <int> }`.
    """
    spot = db.get(QualifierSpot, spot_id)
    if spot is None:
        raise HTTPException(status_code=404, detail="Qualifier spot not found.")
    # Plain: write team_id from JSON body; mark berth confirmed.
    spot.assigned_team_id = payload["team_id"]
    spot.status = "confirmed"
    spot.fill_state = "in"
    db.commit()
    db.refresh(spot)
    return qualifier_spot_payload(db, spot)
