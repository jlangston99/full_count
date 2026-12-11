"""Persist and query chronological transaction ledger rows (SIM-261)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.models import TransactionLog


def log_transaction(
    db: Session,
    *,
    season: int,
    event_type: str,
    headline: str,
    detail: str | None = None,
    team_id: int | None = None,
    player_id: int | None = None,
    nation_id: int | None = None,
    payload: dict | None = None,
    source: str = "ai",
) -> TransactionLog:
    """Append one transaction row. Source is ai (sim) or commissioner (manual override)."""
    merged_payload = {"source": source, **(payload or {})}
    row = TransactionLog(
        season=season,
        event_type=event_type,
        headline=headline,
        detail=detail,
        team_id=team_id,
        player_id=player_id,
        nation_id=nation_id,
        payload=merged_payload,
    )
    db.add(row)
    return row
