"""Backend-only free-agency offer and advisory payroll-band endpoints (SIM-515)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.sim.free_agent_offers import (
    FreeAgentOfferNotFound,
    create_or_replace_offer,
    get_offer,
    list_offers_for_season,
    offer_to_dict,
    payroll_context_for_team,
)
from backend.team_records import resolve_season

router = APIRouter(prefix="/api/free-agency", tags=["free-agency"])


class OfferBody(BaseModel):
    """Create/replace payload. ``season`` may be omitted to use the live year."""

    model_config = ConfigDict(extra="forbid")

    team_id: int = Field(gt=0)
    player_id: int = Field(gt=0)
    season: int | None = Field(default=None, gt=0)
    years: int = Field(ge=1, le=8)
    aav: int | None = Field(default=None, gt=0)
    total: int | None = Field(default=None, gt=0)


def _raise_offer_error(exc: Exception) -> None:
    if isinstance(exc, FreeAgentOfferNotFound):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise exc


@router.post("/offers")
def create_offer(body: OfferBody, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Create or replace one club/player/season offer."""
    try:
        season = body.season if body.season is not None else resolve_season(db)
        offer = create_or_replace_offer(
            db,
            team_id=body.team_id,
            player_id=body.player_id,
            season=season,
            years=body.years,
            aav=body.aav,
            total=body.total,
        )
        db.info["pending_free_agent_offers"] = True
        return offer_to_dict(offer)
    except (FreeAgentOfferNotFound, ValueError) as exc:
        _raise_offer_error(exc)
        raise AssertionError("unreachable")


@router.get("/offers")
def list_offers(
    season: int | None = Query(default=None, gt=0),
    team_id: int | None = Query(default=None, gt=0),
    player_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List offers for a market, optionally filtered by club and/or player."""
    resolved = resolve_season(db, season)
    if team_id is not None and player_id is not None:
        offer = get_offer(db, team_id=team_id, player_id=player_id, season=resolved)
        rows = [offer_to_dict(offer)] if offer is not None else []
    else:
        rows = [
            offer_to_dict(offer)
            for offer in list_offers_for_season(
                db, resolved, team_id=team_id, player_id=player_id
            )
        ]
    return {"season": resolved, "count": len(rows), "offers": rows}


@router.get("/payroll-band")
def payroll_band(
    team_id: int = Query(gt=0),
    season: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Advisory payroll band plus the club/season's summed offered AAV."""
    try:
        resolved = resolve_season(db, season)
        return payroll_context_for_team(db, team_id, resolved)
    except (FreeAgentOfferNotFound, ValueError) as exc:
        _raise_offer_error(exc)
        raise AssertionError("unreachable")