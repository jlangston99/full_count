"""
FILE GUIDE — standings tiebreaker notes
=======================================
What this file does:
    Builds pairwise regular-season head-to-head maps so standings tables can
    explain who won a W-L tie, which rule decided it, and who lost or stayed tied.

Who calls it:
    GET /api/standings and league hub/standings serializers after rows are built.

Out of scope:
    Simulated tiebreaker games; those stay on the playoff-entry path.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Game


def build_h2h_maps(db: Session, team_ids: set[int], *, season: int) -> dict[int, dict[str, dict[str, int]]]:
    """Wins and losses vs each other club in final regular-season games this year."""
    maps: dict[int, dict[str, dict[str, int]]] = {team_id: {} for team_id in team_ids}
    if len(team_ids) < 2:
        return maps
    games = db.scalars(
        select(Game).where(
            Game.season == season,
            Game.status == "final",
            Game.game_type == "regular",
            Game.league_id.is_not(None),
            Game.home_team_id.in_(team_ids),
            Game.away_team_id.in_(team_ids),
        )
    ).all()
    for game in games:
        home_id = game.home_team_id
        away_id = game.away_team_id
        if home_id == away_id or home_id not in maps or away_id not in maps:
            continue
        if (game.home_score or 0) == (game.away_score or 0):
            continue
        home_won = (game.home_score or 0) > (game.away_score or 0)
        _bump(maps, home_id, away_id, won=home_won)
        _bump(maps, away_id, home_id, won=not home_won)
    return maps


def attach_h2h_to_standings_rows(db: Session, rows: list[dict], *, season: int) -> list[dict]:
    """Add an ``h2h`` map to each standings row (same-league opponents only)."""
    if not rows:
        return rows
    grouped: dict[int | None, list[dict]] = defaultdict(list)
    for row in rows:
        if row.get("id") is None:
            continue
        grouped[row.get("league_id")].append(row)
    for league_rows in grouped.values():
        maps = build_h2h_maps(
            db,
            {int(row["id"]) for row in league_rows},
            season=season,
        )
        for row in league_rows:
            row["h2h"] = maps.get(int(row["id"]), {})
    return rows


def _bump(maps: dict[int, dict[str, dict[str, int]]], team_id: int, opponent_id: int, *, won: bool) -> None:
    key = str(opponent_id)
    slot = maps[team_id].setdefault(key, {"wins": 0, "losses": 0})
    if won:
        slot["wins"] += 1
    else:
        slot["losses"] += 1
