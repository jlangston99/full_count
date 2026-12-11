"""
FILE GUIDE — Club power rankings
================================

API area: Worldwide club Elo table for the Club Rankings page (SIM-304).

Example URLs:
  GET /api/club-rankings

Who calls it:
  - ClubRankings.jsx — one table of clubs ordered by global power rank,
    with league checkbox filters applied in the browser.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.club_power_ratings import worldwide_club_power_rankings
from backend.database import get_db


router = APIRouter(prefix="/api/club-rankings", tags=["club-rankings"])


@router.get("")
def get_club_rankings(db: Session = Depends(get_db)) -> dict:
    """
    Return every club worldwide, ordered by global power rank.

    League checkboxes on the page hide rows; the rank in each row stays the
    worldwide rank. National teams are not included. Power matches standings Power.
    """
    return worldwide_club_power_rankings(db)
