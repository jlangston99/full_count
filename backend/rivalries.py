"""
FILE GUIDE — Commissioner-authored rival pairs (SIM-307)
========================================================
What this file does:
    Stores and lists rivalries the commissioner names between two clubs.
    Pairs are unordered and stay as written until the commissioner removes them.
    Nothing here reads games, standings, playoff meetings, or photo finishes.

Who calls it:
    Team profile and the team rivals routes.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.models import RivalPair, Team
from backend.team_scope import is_club_team


class RivalryRefused(Exception):
    """The pair cannot be stored or removed. ``reason`` is a stable code."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def _ordered_ids(team_id: int, rival_team_id: int) -> tuple[int, int]:
    if team_id < rival_team_id:
        return team_id, rival_team_id
    return rival_team_id, team_id


def _club_or_refuse(db: Session, team_id: int) -> Team:
    team = db.get(Team, team_id)
    if team is None:
        raise RivalryRefused("team_not_found", "Team not found.")
    if not is_club_team(team):
        raise RivalryRefused("not_a_club", "Rivalries are between clubs. National teams are skipped.")
    return team


def rival_identity(team: Team, *, pair_id: int) -> dict[str, Any]:
    """Identity fields for one side of an authored pair."""
    nick = team.nick_name or ""
    return {
        "pair_id": pair_id,
        "team_id": team.id,
        "name": team.name,
        "nick_name": team.nick_name,
        "display_name": f"{team.name} {nick}".strip(),
        "abbreviation": team.abbreviation,
        "city": team.city,
    }


def _find_pair(db: Session, team_id: int, rival_team_id: int) -> RivalPair | None:
    low_id, high_id = _ordered_ids(team_id, rival_team_id)
    return db.scalar(
        select(RivalPair).where(
            RivalPair.team_low_id == low_id,
            RivalPair.team_high_id == high_id,
        )
    )


def list_authored_rivals(db: Session, team_id: int) -> list[dict[str, Any]]:
    """Return the other club in each pair the commissioner stored for this club."""
    rows = list(
        db.scalars(
            select(RivalPair).where(
                or_(RivalPair.team_low_id == team_id, RivalPair.team_high_id == team_id)
            )
        ).all()
    )
    other_ids = [row.team_high_id if row.team_low_id == team_id else row.team_low_id for row in rows]
    if not other_ids:
        return []
    clubs = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(other_ids))).all()
    }
    items = []
    for row in rows:
        other_id = row.team_high_id if row.team_low_id == team_id else row.team_low_id
        other = clubs.get(other_id)
        if other is None:
            continue
        items.append(rival_identity(other, pair_id=row.id))
    items.sort(key=lambda item: (item["display_name"].lower(), item["team_id"]))
    return items


def rivals_block(db: Session, team: Team) -> dict[str, Any]:
    """Profile block. Clubs list authored rivals; everyone else gets an empty n/a block."""
    if not is_club_team(team):
        return {"status": "n/a", "items": []}
    return {"status": "live", "items": list_authored_rivals(db, team.id)}


def author_rival_pair(db: Session, *, team_id: int, rival_team_id: int) -> dict[str, Any]:
    """Create one commissioner pair, or return the pair that is already stored."""
    team = _club_or_refuse(db, team_id)
    rival = _club_or_refuse(db, rival_team_id)
    if team.id == rival.id:
        raise RivalryRefused("self_rival", "A club cannot be its own rival.")
    existing = _find_pair(db, team.id, rival.id)
    already = existing is not None
    row = existing
    if row is None:
        low_id, high_id = _ordered_ids(team.id, rival.id)
        row = RivalPair(team_low_id=low_id, team_high_id=high_id)
        db.add(row)
        db.flush()
    return {
        "pair_id": row.id,
        "team_low_id": row.team_low_id,
        "team_high_id": row.team_high_id,
        "team_id": team.id,
        "rival_team_id": rival.id,
        "rival": rival_identity(rival, pair_id=row.id),
        "already_authored": already,
    }


def remove_rival_pair(db: Session, *, team_id: int, rival_team_id: int) -> dict[str, Any]:
    """Delete one commissioner pair. Missing teams and missing pairs are refused."""
    team = _club_or_refuse(db, team_id)
    rival = _club_or_refuse(db, rival_team_id)
    row = _find_pair(db, team.id, rival.id)
    if row is None:
        raise RivalryRefused("pair_not_found", "That rivalry is not authored.")
    pair_id = row.id
    db.delete(row)
    db.flush()
    return {
        "removed": True,
        "pair_id": pair_id,
        "team_id": team.id,
        "rival_team_id": rival.id,
    }
