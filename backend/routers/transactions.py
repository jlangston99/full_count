"""
FILE GUIDE — Transaction ledger API (SIM-261 / SIM-232)
==============================================

Chronological roster moves: retirements, signings, releases, and trades. There is no draft.
Commissioner retirement overrides (force / postpone).

Example URLs:
  GET /api/transactions?limit=50
  GET /api/transactions?team_id=3&event_type=retire
  GET /api/transactions?player_id=42&season=2001
  POST /api/transactions/override/retire
  POST /api/transactions/override/trade
  POST /api/transactions/override/ownership-move
  POST /api/transactions/override/sign
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import String, cast, desc, or_, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Nation, Player, Team, TransactionLog
from backend.serializers import transaction_payload
from backend.sim.free_agency import apply_sign_override
from backend.sim.ownership import execute_ownership_move
from backend.sim.retirement import force_retire_player, postpone_retirement
from backend.sim.trades import execute_trade, undo_trade
from backend.team_records import resolve_season


router = APIRouter(prefix="/api/transactions", tags=["transactions"])


def _parse_date(value: str | None, *, end_of_day: bool = False) -> datetime | None:
    if not value:
        return None
    parsed = date.fromisoformat(value)
    if end_of_day:
        return datetime.combine(parsed, time.max.replace(microsecond=0), tzinfo=timezone.utc)
    return datetime.combine(parsed, time.min, tzinfo=timezone.utc)


@router.get("")
def list_transactions(
    season: int | None = None,
    team_id: int | None = None,
    player_id: int | None = None,
    nation_id: int | None = None,
    event_type: str | None = Query(default=None, alias="type"),
    from_date: str | None = Query(default=None, description="ISO date (YYYY-MM-DD), inclusive"),
    to_date: str | None = Query(default=None, description="ISO date (YYYY-MM-DD), inclusive"),
    limit: int = Query(default=100, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Return filtered transaction log entries, newest first."""
    query = select(TransactionLog)
    if season is not None:
        query = query.where(TransactionLog.season == season)
    if team_id is not None:
        # Trade rows store one team_id plus both clubs in the payload.
        blob = cast(TransactionLog.payload, String)
        tid = int(team_id)
        query = query.where(
            or_(
                TransactionLog.team_id == tid,
                blob.contains(f'"from_team_ids": [{tid}]'),
                blob.contains(f'"from_team_ids":[{tid}]'),
                blob.contains(f'"to_team_ids": [{tid}]'),
                blob.contains(f'"to_team_ids":[{tid}]'),
            )
        )
    if player_id is not None:
        query = query.where(TransactionLog.player_id == player_id)
    if nation_id is not None:
        query = query.where(TransactionLog.nation_id == nation_id)
    if event_type:
        query = query.where(TransactionLog.event_type == event_type)

    start = _parse_date(from_date)
    end = _parse_date(to_date, end_of_day=True)
    if start is not None:
        query = query.where(TransactionLog.created_at >= start)
    if end is not None:
        query = query.where(TransactionLog.created_at <= end)

    rows = db.scalars(
        query.order_by(desc(TransactionLog.created_at), desc(TransactionLog.id)).offset(offset).limit(limit)
    ).all()

    team_ids = {row.team_id for row in rows if row.team_id is not None}
    player_ids = {row.player_id for row in rows if row.player_id is not None}
    nation_ids = {row.nation_id for row in rows if row.nation_id is not None}

    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    players = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    } if player_ids else {}
    nations = {
        nation.id: nation
        for nation in db.scalars(select(Nation).where(Nation.id.in_(nation_ids))).all()
    } if nation_ids else {}

    return [
        transaction_payload(row, team=teams.get(row.team_id), player=players.get(row.player_id), nation=nations.get(row.nation_id))
        for row in rows
    ]


@router.get("/seasons")
def list_transaction_seasons(db: Session = Depends(get_db)) -> list[int]:
    """Distinct seasons present in the transaction log."""
    rows = db.scalars(select(TransactionLog.season).distinct().order_by(TransactionLog.season.desc())).all()
    if rows:
        return list(rows)
    current = resolve_season(db, None)
    return [current] if current else []


@router.post("/override/retire")
def post_retirement_override(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Commissioner retirement override (SIM-232).

    Body:
      - player_id: int (required)
      - action: \"force\" | \"postpone\" (required)
      - season: int (optional; defaults to current world season)
    """
    player_id = payload.get("player_id")
    action = str(payload.get("action") or "").strip().lower()
    if player_id is None:
        raise HTTPException(status_code=400, detail="player_id is required.")
    if action not in {"force", "postpone"}:
        raise HTTPException(status_code=400, detail="action must be 'force' or 'postpone'.")

    season = payload.get("season")
    if season is None:
        season = resolve_season(db, None)
    if season is None:
        raise HTTPException(status_code=400, detail="season is required when no current season exists.")

    try:
        if action == "force":
            result = force_retire_player(db, int(player_id), season=int(season))
        else:
            result = postpone_retirement(db, int(player_id), season=int(season))
        db.commit()
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/override/trade")
def post_trade_override(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Commissioner forced trade (SIM-225).

    Body (execute):
      - from_team_id, to_team_id: int
      - player_ids_out: players leaving from_team_id (1–3)
      - player_ids_in: players leaving to_team_id (1–3)
      - season: optional

    Body (undo): undo_transaction_id reverses that trade through the same swap.
    Fairness and the per-window cap do not apply. Veto in v1 is this reverse trade.
    """
    season = payload.get("season")
    if season is None:
        season = resolve_season(db, None)
    if season is None:
        raise HTTPException(status_code=400, detail="season is required when no current season exists.")

    try:
        undo_id = payload.get("undo_transaction_id")
        if undo_id is not None:
            result = undo_trade(db, int(undo_id), season=int(season))
        else:
            if payload.get("from_team_id") is None or payload.get("to_team_id") is None:
                raise ValueError("from_team_id and to_team_id are required.")
            result = execute_trade(
                db,
                season=int(season),
                from_team_id=int(payload["from_team_id"]),
                to_team_id=int(payload["to_team_id"]),
                player_ids_out=[int(player_id) for player_id in payload.get("player_ids_out") or []],
                player_ids_in=[int(player_id) for player_id in payload.get("player_ids_in") or []],
                source="commissioner",
            )
        db.commit()
        return result
    except (TypeError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/override/ownership-move")
def post_ownership_move(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Parent-forced roster move between a club and a club it owns (SIM-227).

    Body:
      - from_team_id, to_team_id: int
      - player_ids_out: players leaving from_team_id
      - player_ids_in: players leaving to_team_id (may be empty)
      - season: optional

    The parent can force the move with nobody coming back. Open spots are
    signed from the free-agent pool.
    """
    season = payload.get("season")
    if season is None:
        season = resolve_season(db, None)
    if season is None:
        raise HTTPException(status_code=400, detail="season is required when no current season exists.")
    if payload.get("from_team_id") is None or payload.get("to_team_id") is None:
        raise HTTPException(status_code=400, detail="from_team_id and to_team_id are required.")

    try:
        result = execute_ownership_move(
            db,
            season=int(season),
            from_team_id=int(payload["from_team_id"]),
            to_team_id=int(payload["to_team_id"]),
            player_ids_out=[int(player_id) for player_id in payload.get("player_ids_out") or []],
            player_ids_in=[int(player_id) for player_id in payload.get("player_ids_in") or []],
            source="commissioner",
        )
        db.commit()
        return result
    except (TypeError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/override/sign")
def post_sign_override(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Commissioner free-agency override (SIM-224).

    Body:
      - player_id: int (required)
      - action: \"sign\" | \"release\" (required)
      - team_id: int (required when action is sign)
      - season: int (optional; defaults to the current world season)

    A sign puts the player on that club. A release clears the club and
    marks them a free agent. Both rows use source=commissioner.
    """
    player_id = payload.get("player_id")
    action = str(payload.get("action") or "").strip().lower()
    if player_id is None:
        raise HTTPException(status_code=400, detail="player_id is required.")
    if action not in {"sign", "release"}:
        raise HTTPException(status_code=400, detail="action must be 'sign' or 'release'.")
    if action == "sign" and payload.get("team_id") is None:
        raise HTTPException(status_code=400, detail="team_id is required to sign a player.")

    season = payload.get("season")
    if season is None:
        season = resolve_season(db, None)
    if season is None:
        raise HTTPException(status_code=400, detail="season is required when no current season exists.")

    try:
        result = apply_sign_override(
            db,
            player_id=int(player_id),
            action=action,
            season=int(season),
            team_id=int(payload["team_id"]) if action == "sign" else None,
        )
        db.commit()
        return result
    except (TypeError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
