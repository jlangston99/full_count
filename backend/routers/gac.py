"""
FILE GUIDE — GAC (Global Amateur Championship) qualifiers
==========================================================

API area: Berth slots that feed into or out of GAC-style tournaments
(type `gac` on Tournament rows). Mirrors `/api/qualifiers` but scoped under
`/api/gac` for Postseason II / GAC workflows.

Example URLs:
  GET   /api/gac/qualifiers/{season}           — all GAC berths for a season
  GET   /api/gac/qualifiers/{season}?target_tournament_id=5
  PATCH /api/gac/qualifiers/{spot_id}          — assign a team to a berth

Who calls it:
  - Primarily tests and tooling today; the main Tournament page uses
    `/api/qualifiers/{season}` instead. GAC routes exist for dedicated GAC
    admin flows and API symmetry with the general qualifiers router.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import QualifierSpot, Tournament
from backend.serializers import qualifier_spot_payload, qualifier_spot_payloads


router = APIRouter(prefix="/api/gac", tags=["gac"])


def _qualifiers_for_season_query(season: int, target_tournament_id: int | None = None):
    query = select(QualifierSpot).where(QualifierSpot.target_season == season)
    if target_tournament_id is not None:
        query = query.where(
            or_(
                QualifierSpot.target_tournament_id == target_tournament_id,
                and_(
                    QualifierSpot.target_tournament_id.is_(None),
                    QualifierSpot.target_season == season,
                ),
            )
        )
    return query


# =============================================================================
# List GAC qualifier spots
# =============================================================================


@router.get("/qualifiers/{season}")
def get_gac_qualifiers(
    season: int,
    target_tournament_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict]:
    """
    List qualifier berths for a season, defaulting to the GAC tournament that year.

    In the berths UI the user sees rows: source rule, target tournament, assigned
    team (or TBD), and status. If no `target_tournament_id` query param is passed,
    the handler auto-picks the tournament whose type is `gac` for that season.
    """
    if target_tournament_id is None:
        gac_tournament = db.scalar(
            select(Tournament).where(and_(Tournament.season == season, Tournament.type == "gac"))
        )
        if gac_tournament is not None:
            target_tournament_id = gac_tournament.id

    spots = list(db.scalars(_qualifiers_for_season_query(season, target_tournament_id)).all())
    if target_tournament_id is not None:
        spots = [
            spot
            for spot in spots
            if spot.target_tournament_id == target_tournament_id
            or (spot.target_tournament_id is None and spot.target_season == season)
        ]
    # Plain: each spot expanded with team names, tournament labels, rule text.
    return qualifier_spot_payloads(db, spots)


# =============================================================================
# Assign a team to a GAC berth
# =============================================================================


@router.patch("/qualifiers/{spot_id}")
def assign_gac_qualifier(spot_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Manually lock a team into a GAC qualifier spot.

    After save the berth row shows the chosen club/nation as confirmed instead of
    open or auto-filled. Body must include `team_id` (integer).
    """
    spot = db.get(QualifierSpot, spot_id)
    if spot is None:
        raise HTTPException(status_code=404, detail="Qualifier spot not found.")
    # Plain: request body carries the team to assign; status flips to confirmed.
    spot.assigned_team_id = payload["team_id"]
    spot.status = "confirmed"
    spot.fill_state = "in"
    db.commit()
    db.refresh(spot)
    # Plain: return the updated berth in the same shape as GET list items.
    return qualifier_spot_payload(db, spot)
