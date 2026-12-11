"""
FILE GUIDE — year-in-review API (SIM-237)
=========================================
GET /api/review/season/{year}
GET /api/review/seasons

Serves the world year-in-review article snapshot; backfills from almanac facts when missing.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.year_in_review import get_year_in_review, list_year_in_review_seasons

router = APIRouter(prefix="/api/review", tags=["review"])


@router.get("/seasons")
def get_review_seasons(db: Session = Depends(get_db)) -> dict:
    """List seasons that have a stored year-in-review."""
    return {"seasons": list_year_in_review_seasons(db)}


@router.get("/season/{year}")
def get_review_for_season(year: int, db: Session = Depends(get_db)) -> dict:
    """Return the year-in-review article for one completed world season."""
    payload = get_year_in_review(db, year, backfill=True)
    if payload is None:
        raise HTTPException(status_code=404, detail="Year in review not available for this season.")
    return payload
