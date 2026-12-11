"""
SIM-40 — Optional injuries (commissioner toggle; default off).

When disabled (default), the world behaves exactly as before. When enabled,
players can land on the IL for a stretch of calendar days and are excluded
from lineups until they recover.
"""

from __future__ import annotations

import random
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Player, TransactionLog, WorldMeta
from backend.transaction_log import log_transaction

# Per player who appeared in a game: chance to suffer an injury when toggle is on.
INJURY_CHANCE_PER_APPEARANCE = 0.004
MIN_IL_DAYS = 3
MAX_IL_DAYS = 28


def injuries_enabled(db: Session) -> bool:
    """Return whether the active world has optional injuries turned on."""
    meta = db.get(WorldMeta, 1)
    if meta is None:
        return False
    return bool(getattr(meta, "injuries_enabled", False))


def set_injuries_enabled(db: Session, enabled: bool) -> WorldMeta:
    """Commissioner toggle for optional injuries. Creates world_meta row if needed."""
    meta = db.get(WorldMeta, 1)
    if meta is None:
        meta = WorldMeta(id=1, name="Worldwide Federation", kind="save")
        db.add(meta)
        db.flush()
    meta.injuries_enabled = bool(enabled)
    db.flush()
    return meta


def is_injured(player: Player) -> bool:
    return int(getattr(player, "injury_days_remaining", 0) or 0) > 0


def filter_healthy(players: Iterable[Player]) -> list[Player]:
    """
    Drop players currently on the IL.

    If every candidate is injured, return the original list so lineups can still
    be built (better than crashing a scheduled game).
    """
    players_list = list(players)
    healthy = [player for player in players_list if not is_injured(player)]
    return healthy if healthy else players_list


def tick_injuries(db: Session) -> int:
    """
    Decrement IL days by one for every injured player. Returns how many are still injured.
    """
    injured = list(
        db.scalars(select(Player).where(Player.injury_days_remaining > 0)).all()
    )
    still = 0
    for player in injured:
        remaining = max(0, int(player.injury_days_remaining or 0) - 1)
        player.injury_days_remaining = remaining
        if remaining > 0:
            still += 1
        else:
            player.injury_status = None
    if injured:
        db.flush()
    return still


def place_on_il(
    db: Session,
    player: Player,
    *,
    days: int,
    season: int,
    status: str = "Injured",
    team_id: int | None = None,
) -> None:
    """Mark a player injured for ``days`` calendar days and log the transaction."""
    days = max(1, int(days))
    player.injury_days_remaining = days
    player.injury_status = status
    log_transaction(
        db,
        season=season,
        event_type="injury",
        headline=f"{player.name} placed on IL ({days} days)",
        detail=status,
        team_id=team_id if team_id is not None else player.team_id,
        player_id=player.id,
        payload={"days": days, "status": status},
        source="sim",
    )


def il_days_by_player(db: Session, season: int, player_id: int | None = None) -> dict[int, int]:
    """
    Sum IL days already logged for this season.

    Reads ``event_type='injury'`` transactions written by ``place_on_il``.
    Does not invent a second injury record. Missing or non-numeric ``days``
    payloads contribute nothing. Pass ``player_id`` to read one player.
    """
    query = select(TransactionLog).where(
        TransactionLog.season == season,
        TransactionLog.event_type == "injury",
    )
    if player_id is not None:
        query = query.where(TransactionLog.player_id == player_id)
    rows = db.scalars(query).all()
    totals: dict[int, int] = {}
    for row in rows:
        if row.player_id is None:
            continue
        payload = row.payload or {}
        raw_days = payload.get("days") if isinstance(payload, dict) else None
        try:
            days = int(raw_days or 0)
        except (TypeError, ValueError):
            days = 0
        if days <= 0:
            continue
        totals[row.player_id] = totals.get(row.player_id, 0) + days
    return totals


def roll_postgame_injuries(
    db: Session,
    *,
    season: int,
    players: list[Player],
    rng: random.Random,
    team_id_by_player: dict[int, int] | None = None,
) -> list[Player]:
    """Optionally injure players who appeared in a game. No-op when injuries are off."""
    if not injuries_enabled(db) or not players:
        return []
    injured: list[Player] = []
    team_map = team_id_by_player or {}
    for player in players:
        if is_injured(player):
            continue
        if rng.random() >= INJURY_CHANCE_PER_APPEARANCE:
            continue
        days = rng.randint(MIN_IL_DAYS, MAX_IL_DAYS)
        place_on_il(
            db,
            player,
            days=days,
            season=season,
            team_id=team_map.get(player.id, player.team_id),
        )
        injured.append(player)
    return injured
