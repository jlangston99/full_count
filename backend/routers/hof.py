"""
FILE GUIDE — Hall of Fame API (SIM-240)
=======================================
Commissioner honor roll with visible induction rule.

  GET /api/hof
  GET /api/hof/rule
  GET /api/hof/players/{player_id}
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.hall_of_fame import HOF_FORMULA_DOCS, get_inductee_for_player, list_hall_of_fame
from backend.models import Player

router = APIRouter(prefix="/api/hof", tags=["hall-of-fame"])


@router.get("/rule")
def get_hof_rule() -> dict:
    """Commissioner-readable induction formula (deterministic, not a black box)."""
    return {"rule": HOF_FORMULA_DOCS}


@router.get("")
@router.get("/")
def get_hall_of_fame(db: Session = Depends(get_db)) -> dict:
    """Hall of Fame index: rule docs plus inductees grouped by class season."""
    return list_hall_of_fame(db)


@router.get("/players/{player_id}")
def get_hof_player(player_id: int, db: Session = Depends(get_db)) -> dict:
    """Plaque page for one inductee (career line, clubs, awards)."""
    player = db.get(Player, player_id)
    if player is None:
        raise HTTPException(status_code=404, detail="Player not found.")
    plaque = get_inductee_for_player(db, player_id)
    if plaque is None:
        raise HTTPException(status_code=404, detail="Player is not in the Hall of Fame.")
    return plaque
