"""
FILE GUIDE — Franchise retired numbers (SIM-308)
================================================
What this file does:
    Retires the uniform a player wore most for one franchise, after five or
    more seasons with that club. The commissioner action and Hall of Fame
    induction both use this. National teams are skipped. The honor is stored
    on the franchise (team id), so a relocation keeps it.

Who calls it:
    Team profile, the team retired-numbers route, the player page, and
    Hall of Fame induction.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import CurrentSeasonState, Player, PlayerSeasonStats, RetiredNumber, Team
from backend.team_scope import is_national_team

# Locked rule: both the commissioner action and Hall of Fame auto-retire.
MIN_TENURE_YEARS = 5


class RetirementRefused(Exception):
    """The honor cannot be stored. ``reason`` is a stable code; ``detail`` is for the commissioner."""

    def __init__(
        self,
        reason: str,
        detail: str,
        *,
        years: int | None = None,
        number: int | None = None,
        franchise_id: int | None = None,
    ) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.years = years
        self.number = number
        self.franchise_id = franchise_id


def stable_uniform_number(player_id: int, franchise_id: int) -> int:
    """1–99 number used only when no season with this franchise recorded a uniform."""
    return (int(player_id) * 31 + int(franchise_id) * 17) % 99 + 1


def most_worn_number(rows: list[PlayerSeasonStats], player_id: int, franchise_id: int) -> int:
    """Number worn in the most seasons for this franchise.

    Seasons with no recorded uniform do not vote. A tie goes to the number worn
    in the latest of those seasons. If nothing was recorded, the stable number
    for this player and franchise is used.
    """
    counts: dict[int, int] = {}
    latest_season: dict[int, int] = {}
    for row in rows:
        if row.uniform_number is None:
            continue
        number = int(row.uniform_number)
        counts[number] = counts.get(number, 0) + 1
        season = int(row.season)
        if season >= latest_season.get(number, -1):
            latest_season[number] = season
    if not counts:
        return stable_uniform_number(player_id, franchise_id)
    best = max(counts.values())
    tied = [number for number, count in counts.items() if count == best]
    tied.sort(key=lambda number: (latest_season[number], number), reverse=True)
    return tied[0]


def _tenure_years(rows: list[PlayerSeasonStats]) -> int:
    return len({int(row.season) for row in rows})


def _team_name(team: Team | None, franchise_id: int) -> str:
    if team is None:
        return f"Franchise {franchise_id}"
    return f"{team.name} {team.nick_name}".strip()


def _season_rows(db: Session, player_id: int, franchise_id: int) -> list[PlayerSeasonStats]:
    return list(
        db.scalars(
            select(PlayerSeasonStats).where(
                PlayerSeasonStats.player_id == player_id,
                PlayerSeasonStats.team_id == franchise_id,
            )
        ).all()
    )


def _resolve_season_retired(
    db: Session,
    rows: list[PlayerSeasonStats],
    explicit: int | None,
) -> int:
    if explicit is not None:
        return int(explicit)
    state = db.get(CurrentSeasonState, 1)
    if state is not None and state.season is not None:
        return int(state.season)
    if rows:
        return max(int(row.season) for row in rows)
    return 0


def retired_number_payload(
    db: Session,
    row: RetiredNumber,
    *,
    player: Player | None = None,
    team: Team | None = None,
    already_retired: bool = False,
) -> dict[str, Any]:
    """Plaque fields for the team page and the player page."""
    player = player or db.get(Player, row.player_id)
    team = team if team is not None else db.get(Team, row.franchise_id)
    return {
        "id": row.id,
        "franchise_id": row.franchise_id,
        "team_id": row.franchise_id,
        "team_name": _team_name(team, row.franchise_id),
        "team_abbreviation": team.abbreviation if team else None,
        "number": int(row.number),
        "player_id": row.player_id,
        "player_name": player.name if player else None,
        "season_retired": int(row.season_retired),
        "season": int(row.season_retired),
        "already_retired": already_retired,
    }


def list_for_franchise(db: Session, franchise_id: int) -> list[dict[str, Any]]:
    """Retired numbers for one franchise, lowest number first."""
    rows = list(
        db.scalars(
            select(RetiredNumber)
            .where(RetiredNumber.franchise_id == franchise_id)
            .order_by(RetiredNumber.number, RetiredNumber.player_id)
        ).all()
    )
    if not rows:
        return []
    player_ids = {row.player_id for row in rows}
    players = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    }
    team = db.get(Team, franchise_id)
    return [
        retired_number_payload(db, row, player=players.get(row.player_id), team=team)
        for row in rows
    ]


def list_for_player(db: Session, player_id: int) -> list[dict[str, Any]]:
    """Clubs that retired this player's number."""
    rows = list(
        db.scalars(
            select(RetiredNumber)
            .where(RetiredNumber.player_id == player_id)
            .order_by(RetiredNumber.season_retired, RetiredNumber.franchise_id)
        ).all()
    )
    if not rows:
        return []
    team_ids = {row.franchise_id for row in rows}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    }
    player = db.get(Player, player_id)
    return [
        retired_number_payload(db, row, player=player, team=teams.get(row.franchise_id))
        for row in rows
    ]


def list_candidates(db: Session, franchise_id: int) -> list[dict[str, Any]]:
    """Players who logged a season with this franchise, for the commissioner picker."""
    rows = list(
        db.scalars(
            select(PlayerSeasonStats).where(PlayerSeasonStats.team_id == franchise_id)
        ).all()
    )
    by_player: dict[int, list[PlayerSeasonStats]] = defaultdict(list)
    for row in rows:
        by_player[int(row.player_id)].append(row)
    if not by_player:
        return []
    players = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_(by_player))).all()
    }
    candidates: list[dict[str, Any]] = []
    for player_id, seasons in by_player.items():
        years = _tenure_years(seasons)
        player = players.get(player_id)
        candidates.append(
            {
                "player_id": player_id,
                "player_name": player.name if player else f"Player {player_id}",
                "years": years,
                "most_worn_number": most_worn_number(seasons, player_id, franchise_id),
                "eligible": years >= MIN_TENURE_YEARS,
            }
        )
    candidates.sort(key=lambda item: (-int(item["years"]), str(item["player_name"]), int(item["player_id"])))
    return candidates


def retired_numbers_block(db: Session, team: Team) -> dict[str, Any]:
    """Team-profile payload. National teams stay n/a and are not honored."""
    if is_national_team(team):
        return {
            "items": [],
            "status": "n/a",
            "message": None,
            "min_years": MIN_TENURE_YEARS,
            "candidates": [],
        }
    return {
        "items": list_for_franchise(db, team.id),
        "status": "live",
        "message": None,
        "min_years": MIN_TENURE_YEARS,
        "candidates": list_candidates(db, team.id),
    }


def _persist_unrecorded_number(rows: list[PlayerSeasonStats], number: int) -> None:
    """Write the stable number onto seasons that never recorded a uniform."""
    if any(row.uniform_number is not None for row in rows):
        return
    for row in rows:
        row.uniform_number = number


def retire_player_number(
    db: Session,
    *,
    franchise_id: int,
    player_id: int,
    season_retired: int | None = None,
) -> dict[str, Any]:
    """Retire the most-worn number for this player on this franchise.

    Raises ``RetirementRefused`` when the player has fewer than five seasons
    with the club, the club is a national team, or that number is already
    retired for someone else. A second request for the same player returns
    the existing plaque.
    """
    team = db.get(Team, franchise_id)
    if team is None:
        raise RetirementRefused("team_not_found", "Team not found.", franchise_id=franchise_id)
    if is_national_team(team):
        raise RetirementRefused(
            "national_team",
            "National teams do not retire numbers.",
            franchise_id=franchise_id,
        )
    player = db.get(Player, player_id)
    if player is None:
        raise RetirementRefused("player_not_found", "Player not found.", franchise_id=franchise_id)

    existing = db.scalar(
        select(RetiredNumber).where(
            RetiredNumber.franchise_id == franchise_id,
            RetiredNumber.player_id == player_id,
        )
    )
    if existing is not None:
        return retired_number_payload(db, existing, player=player, team=team, already_retired=True)

    rows = _season_rows(db, player_id, franchise_id)
    years = _tenure_years(rows)
    if years < MIN_TENURE_YEARS:
        raise RetirementRefused(
            "under_5_years",
            (
                f"{player.name} played {years} season(s) for this franchise. "
                f"Retiring a number requires {MIN_TENURE_YEARS} or more."
            ),
            years=years,
            franchise_id=franchise_id,
        )

    number = most_worn_number(rows, player_id, franchise_id)
    _persist_unrecorded_number(rows, number)

    taken = db.scalar(
        select(RetiredNumber).where(
            RetiredNumber.franchise_id == franchise_id,
            RetiredNumber.number == number,
        )
    )
    if taken is not None and taken.player_id != player_id:
        other = db.get(Player, taken.player_id)
        other_name = other.name if other else f"player {taken.player_id}"
        raise RetirementRefused(
            "number_taken",
            f"Number {number} is already retired for {other_name} on this franchise.",
            years=years,
            number=number,
            franchise_id=franchise_id,
        )

    row = RetiredNumber(
        franchise_id=franchise_id,
        number=number,
        player_id=player_id,
        season_retired=_resolve_season_retired(db, rows, season_retired),
    )
    db.add(row)
    db.flush()
    return retired_number_payload(db, row, player=player, team=team, already_retired=False)


def retire_on_hall_of_fame(
    db: Session,
    player: Player,
    *,
    season_retired: int,
) -> dict[str, Any]:
    """Apply the same retirement to every club where this player has five seasons.

    National teams are skipped. A short tenure or a number already taken is
    recorded as a refusal and does not undo the induction.
    """
    rows = list(
        db.scalars(
            select(PlayerSeasonStats).where(PlayerSeasonStats.player_id == player.id)
        ).all()
    )
    by_team: dict[int, list[PlayerSeasonStats]] = defaultdict(list)
    for row in rows:
        if row.team_id is None:
            continue
        by_team[int(row.team_id)].append(row)

    team_ids = list(by_team)
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}

    retired: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    def _years(team_id: int) -> int:
        return _tenure_years(by_team[team_id])

    for team_id in sorted(by_team, key=lambda item: (-_years(item), item)):
        team = teams.get(team_id)
        if team is not None and is_national_team(team):
            skipped.append(
                {
                    "franchise_id": team_id,
                    "player_id": player.id,
                    "reason": "national_team",
                    "years": _years(team_id),
                }
            )
            continue
        try:
            plaque = retire_player_number(
                db,
                franchise_id=team_id,
                player_id=player.id,
                season_retired=season_retired,
            )
        except RetirementRefused as exc:
            refused.append(
                {
                    "franchise_id": team_id,
                    "player_id": player.id,
                    "reason": exc.reason,
                    "years": exc.years,
                    "number": exc.number,
                    "detail": exc.detail,
                }
            )
            continue
        retired.append(plaque)

    return {
        "player_id": player.id,
        "retired": retired,
        "refused": refused,
        "skipped": skipped,
    }
