"""
FILE GUIDE — Ballpark pages (park factors & tenants)
====================================================

API area: Stadium detail for commissioners — factors, dimensions, tenure history.

Example URLs:
  GET  /api/parks
  GET  /api/parks/{id}
  GET  /api/parks/by-team/{team_id}
  POST /api/parks
  PATCH /api/parks/{id}
  POST /api/parks/derive-factors
  POST /api/parks/derive-dimensions

Who calls it:
  - Ballpark.jsx park page
  - CreateBallpark.jsx / EditBallpark.jsx commissioner authoring
  - TeamDetail.jsx home-park context strip
  - Tournament host authoring (SIM-243)
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.ballpark_authoring import (
    assignment_payload,
    ballpark_edit_payload,
    city_default_payload,
    create_ballpark_from_payload,
    derive_dimensions_from_factors,
    derive_factors_from_dimensions,
    update_ballpark_from_payload,
)
from backend.park_adjustment import altitude_index
from backend.database import get_db
from backend.models import Ballpark, Team
from backend.team_ballpark import (
    average_ballpark_detail_payload,
    ballpark_detail_payload,
    lookup_ballpark_for_team,
)

router = APIRouter(prefix="/api/parks", tags=["parks"])


@router.get("")
def list_parks(
    db: Session = Depends(get_db),
    country: str | None = Query(None, description="Filter by country name"),
    q: str | None = Query(None, description="Search park name or city"),
    limit: int = Query(80, ge=1, le=200),
) -> list[dict]:
    """Searchable park list for tournament host and franchise pickers."""
    stmt = select(Ballpark).order_by(Ballpark.country, Ballpark.city, Ballpark.name)
    if country and country.strip():
        stmt = stmt.where(Ballpark.country == country.strip())
    needle = (q or "").strip()
    if needle:
        like = f"%{needle}%"
        stmt = stmt.where(
            or_(
                Ballpark.name.ilike(like),
                Ballpark.city.ilike(like),
                Ballpark.country.ilike(like),
            )
        )
    parks = db.scalars(stmt.limit(limit)).all()
    return [
        {
            "id": park.id,
            "name": park.name,
            "city": park.city,
            "country": park.country,
            "label": f"{park.name} — {park.city}, {park.country}",
            "altitude_ft": park.altitude_ft or 0,
            "altitude_factor": altitude_index(park.altitude_ft),
            "capacity": park.capacity,
            "logo_path": park.logo_path,
        }
        for park in parks
    ]


@router.get("/city-defaults")
def get_city_defaults(
    city: str = Query(..., description="City name"),
    country: str = Query(..., description="Country name"),
    db: Session = Depends(get_db),
) -> dict:
    """Optional generate-from-city defaults for the commissioner park form."""
    return city_default_payload(db, city, country)


@router.post("/derive-factors")
def derive_factors(payload: dict = Body(...)) -> dict:
    """Derive park factors from fence distances (dimensions-first authoring)."""
    return {
        "park_factors": derive_factors_from_dimensions(
            payload.get("fence_distances_ft"),
            fence_heights=payload.get("fence_heights_ft"),
        )
    }


@router.post("/derive-dimensions")
def derive_dimensions(payload: dict = Body(...)) -> dict:
    """Suggest fence distances from park factors (factors-first authoring)."""
    return {"fence_distances_ft": derive_dimensions_from_factors(payload.get("park_factors"))}


@router.post("")
def create_park(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Create a commissioner-authored ballpark."""
    ballpark = create_ballpark_from_payload(db, payload)
    db.commit()
    db.refresh(ballpark)
    detail = ballpark_detail_payload(db, ballpark)
    detail["assignments"] = assignment_payload(db, ballpark)
    return detail


@router.get("/by-team/{team_id}")
def get_park_by_team(team_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return the home park for a club (bound ballpark_id, else city lookup).

    Team Detail uses this for the park-context factor strip and park page link.
    """
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found.")
    ballpark = db.get(Ballpark, team.ballpark_id) if team.ballpark_id else None
    if ballpark is None:
        ballpark = lookup_ballpark_for_team(db, team)
    if ballpark is None:
        # Plain: no park bound and no city match — neutral 100 factors.
        return average_ballpark_detail_payload()
    return ballpark_detail_payload(db, ballpark)


@router.get("/{park_id}/edit")
def get_park_for_edit(park_id: int, db: Session = Depends(get_db)) -> dict:
    """Return ballpark fields for the commissioner edit form."""
    ballpark = db.get(Ballpark, park_id)
    if ballpark is None:
        raise HTTPException(status_code=404, detail="Ballpark not found.")
    return ballpark_edit_payload(db, ballpark)


@router.patch("/{park_id}")
def update_park(
    park_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
) -> dict:
    """Update a commissioner-authored ballpark."""
    ballpark = db.get(Ballpark, park_id)
    if ballpark is None:
        raise HTTPException(status_code=404, detail="Ballpark not found.")
    update_ballpark_from_payload(db, ballpark, payload)
    db.commit()
    db.refresh(ballpark)
    detail = ballpark_detail_payload(db, ballpark)
    detail["assignments"] = assignment_payload(db, ballpark)
    return detail


@router.get("/{park_id}")
def get_park(park_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return one ballpark: factors, fence distances, docs, and historical tenants.

    Park page shows how 100-indexed factors affect scoring and which clubs
    called the stadium home (including past tenants after relocation).
    """
    ballpark = db.get(Ballpark, park_id)
    if ballpark is None:
        raise HTTPException(status_code=404, detail="Ballpark not found.")
    return ballpark_detail_payload(db, ballpark)
