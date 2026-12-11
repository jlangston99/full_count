"""
FILE GUIDE — Offseason retirement class API (SIM-232)
=====================================================

Commissioner-facing retirement class report for a given season.

Example URLs:
  GET /api/offseason/2001/retirements
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.sim.retirement import retirement_class_report


router = APIRouter(prefix="/api/offseason", tags=["offseason"])


@router.get("/{season}/retirements")
def get_retirement_class(season: int, db: Session = Depends(get_db)) -> dict:
    """Return the retirement class report for ``season`` (names, ages, teams, overall)."""
    if season < 1:
        raise HTTPException(status_code=400, detail="Season must be a positive year.")
    return retirement_class_report(db, season)
