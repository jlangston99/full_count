"""
FILE GUIDE — Commissioner franchise map API (SIM-241)
=====================================================

Expansion, relocation, and realignment with FranchiseEvent audit log.

Example URLs:
  GET  /api/commissioner/franchise-events?team_id=3
  POST /api/commissioner/franchise-events
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.franchise_events import (
    apply_franchise_event,
    franchise_event_payload,
    list_franchise_events,
)

router = APIRouter(prefix="/api/commissioner", tags=["commissioner"])


@router.get("/franchise-events")
def get_franchise_events(
    team_id: int | None = None,
    event_type: str | None = Query(default=None, alias="type"),
    league_id: int | None = None,
    limit: int = Query(default=100, le=500),
    db: Session = Depends(get_db),
) -> list[dict]:
    """List franchise map events (expansion / relocation / realignment)."""
    rows = list_franchise_events(
        db,
        team_id=team_id,
        event_type=event_type,
        league_id=league_id,
        limit=limit,
    )
    return [franchise_event_payload(row) for row in rows]


@router.post("/franchise-events")
def post_franchise_event(payload: dict, db: Session = Depends(get_db)) -> dict:
    """
    Apply a franchise map change.

    Body requires ``event_type``: expansion | relocation | realignment.
    Outside offseason, pass ``acknowledge_mid_season: true`` (returns a warning).
    """
    return apply_franchise_event(db, payload)
