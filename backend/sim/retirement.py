# =============================================================================
# FILE GUIDE — backend/sim/retirement.py
# =============================================================================
# What this file does:
#   Player retirement rules, commissioner overrides, offseason class reports,
#   and a Hall of Fame export hook for future World building.
#
# In plain English:
#   Old or weak players leave the game each offseason. Commissioners can force
#   a retirement or postpone one year. Retired players stay in History with
#   career pages but drop off active rosters.
# =============================================================================

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Player, PlayerSkills, PlayerSeasonStats, Team
from backend.transaction_log import log_transaction

# Tunable thresholds (A1) — change without touching call sites.
RETIREMENT_CONFIG: dict[str, int] = {
    "max_age": 40,
    "weak_overall_threshold": 25,
    "weak_min_age": 32,
}


def should_retire(
    player: Player,
    overall: int,
    *,
    retirement_season: int | None = None,
    config: dict[str, int] | None = None,
) -> bool:
    """
    Return True if the player should retire under current rules.

    Respects ``retirement_postponed_until_season``: when set, auto-retirement is
    skipped for retirement seasons at or before that value (one-year postpone).
    """
    postponed_until = getattr(player, "retirement_postponed_until_season", None)
    if (
        postponed_until is not None
        and retirement_season is not None
        and int(retirement_season) <= int(postponed_until)
    ):
        return False

    cfg = {**RETIREMENT_CONFIG, **(config or {})}
    age = int(player.age)
    if age >= cfg["max_age"]:
        return True
    if overall < cfg["weak_overall_threshold"] and age >= cfg["weak_min_age"]:
        return True
    return False


def apply_retirement(
    db: Session,
    player: Player,
    *,
    retirement_season: int,
    overall: int | None = None,
    source: str = "ai",
    detail_suffix: str | None = None,
) -> str:
    """
    Mark a player retired, clear postpone flag, and write a transaction log row.

    Returns the player name for summary lists.
    """
    player.is_active = False
    player.player_status = "retired"
    player.retired_season = retirement_season
    if hasattr(player, "retirement_postponed_until_season"):
        player.retirement_postponed_until_season = None

    team = db.get(Team, player.team_id) if player.team_id else None
    team_label = f"{team.name} {team.nick_name}".strip() if team else "Free agent"
    detail = f"Retired after age {player.age} · last club {team_label}"
    if detail_suffix:
        detail = f"{detail} · {detail_suffix}"

    payload: dict = {"position": player.position, "age": player.age}
    if overall is not None:
        payload["overall"] = overall

    log_transaction(
        db,
        season=retirement_season,
        event_type="retire",
        headline=f"{player.name} retires",
        detail=detail,
        team_id=player.team_id,
        player_id=player.id,
        nation_id=player.nation_id,
        payload=payload,
        source=source,
    )
    return player.name


def force_retire_player(db: Session, player_id: int, *, season: int) -> dict:
    """Commissioner force-retire an active player (audit source=commissioner)."""
    player = db.get(Player, player_id)
    if player is None:
        raise ValueError("Player not found.")
    if not player.is_active:
        raise ValueError("Player is already inactive.")

    skills = db.scalar(
        select(PlayerSkills)
        .where(PlayerSkills.player_id == player_id)
        .order_by(PlayerSkills.season.desc())
        .limit(1)
    )
    overall = int(skills.overall) if skills and skills.overall is not None else None
    name = apply_retirement(
        db,
        player,
        retirement_season=season,
        overall=overall,
        source="commissioner",
        detail_suffix="commissioner force",
    )
    db.flush()
    return {
        "action": "force",
        "player_id": player.id,
        "player_name": name,
        "season": season,
        "is_active": player.is_active,
        "retired_season": player.retired_season,
    }


def postpone_retirement(db: Session, player_id: int, *, season: int) -> dict:
    """
    Skip auto-retirement for ``season`` (one year).

    Sets ``retirement_postponed_until_season = season`` so the offseason pass
    that retires into that season will not retire the player.
    """
    player = db.get(Player, player_id)
    if player is None:
        raise ValueError("Player not found.")
    if not player.is_active:
        raise ValueError("Cannot postpone retirement for an inactive player.")

    player.retirement_postponed_until_season = int(season)
    log_transaction(
        db,
        season=season,
        event_type="retire",
        headline=f"{player.name} retirement postponed",
        detail=f"Commissioner postponed auto-retirement through season {season}",
        team_id=player.team_id,
        player_id=player.id,
        nation_id=player.nation_id,
        payload={
            "action": "postpone",
            "retirement_postponed_until_season": season,
            "age": player.age,
            "position": player.position,
        },
        source="commissioner",
    )
    db.flush()
    return {
        "action": "postpone",
        "player_id": player.id,
        "player_name": player.name,
        "season": season,
        "retirement_postponed_until_season": player.retirement_postponed_until_season,
        "is_active": player.is_active,
    }


def retirement_class_report(db: Session, season: int) -> dict:
    """
    Offseason retirement class for commissioner review (B1).

    Lists players with ``retired_season == season`` plus age, last team, and
    career WAR proxy (latest overall rating).
    """
    players = db.scalars(
        select(Player).where(Player.retired_season == season).order_by(Player.name, Player.id)
    ).all()
    if not players:
        return {"season": season, "count": 0, "retirements": []}

    player_ids = [player.id for player in players]
    team_ids = {player.team_id for player in players if player.team_id is not None}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}

    skills_by_player: dict[int, PlayerSkills] = {}
    for row in db.scalars(select(PlayerSkills).where(PlayerSkills.player_id.in_(player_ids))).all():
        existing = skills_by_player.get(row.player_id)
        if existing is None or row.season > existing.season:
            skills_by_player[row.player_id] = row

    retirements: list[dict] = []
    for player in players:
        team = teams.get(player.team_id) if player.team_id else None
        skills = skills_by_player.get(player.id)
        overall = int(skills.overall) if skills and skills.overall is not None else None
        retirements.append(
            {
                "player_id": player.id,
                "name": player.name,
                "age": player.age,
                "position": player.position,
                "team_id": player.team_id,
                "team_name": f"{team.name} {team.nick_name}".strip() if team else None,
                "overall": overall,
                "retired_season": player.retired_season,
                "is_active": player.is_active,
            }
        )

    return {"season": season, "count": len(retirements), "retirements": retirements}


def hall_of_fame_export(db: Session) -> list[dict]:
    """
    Lightweight retired-player export (legacy hook).

    Full induction lives in ``backend.hall_of_fame`` (SIM-240).
    """
    players = db.scalars(
        select(Player)
        .where(Player.retired_season.is_not(None))
        .order_by(Player.retired_season.desc(), Player.name)
    ).all()
    if not players:
        return []

    player_ids = [player.id for player in players]
    stats_rows = db.scalars(
        select(PlayerSeasonStats).where(PlayerSeasonStats.player_id.in_(player_ids))
    ).all()
    seasons_by_player: dict[int, list[PlayerSeasonStats]] = {}
    for row in stats_rows:
        seasons_by_player.setdefault(row.player_id, []).append(row)

    skills_by_player: dict[int, PlayerSkills] = {}
    for row in db.scalars(select(PlayerSkills).where(PlayerSkills.player_id.in_(player_ids))).all():
        existing = skills_by_player.get(row.player_id)
        if existing is None or row.season > existing.season:
            skills_by_player[row.player_id] = row

    export: list[dict] = []
    for player in players:
        career = seasons_by_player.get(player.id) or []
        skills = skills_by_player.get(player.id)
        export.append(
            {
                "player_id": player.id,
                "name": player.name,
                "retired_season": player.retired_season,
                "position": player.position,
                "age": player.age,
                "career_seasons": len(career),
                "career_games": sum(int(row.games or 0) for row in career),
                "overall": int(skills.overall) if skills and skills.overall is not None else None,
            }
        )
    return export
