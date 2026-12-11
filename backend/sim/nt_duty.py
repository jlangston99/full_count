"""
SIM-310 — club players on a national-team roster are unavailable to their club.

Same idea as the IL flag: a status on the player, lineup AI skips them, and a
transaction records the move. ``team_id`` stays on the club. Nothing here
sets a salary or writes a release / free-agent signing.

The flag is set for every in-progress senior national tournament (World Cup,
Olympics, and later events that use ``team_source='national'``), including
when the calendar already keeps international play away from the league.
Youth events are skipped. National-team lineups still use these players.
"""

from __future__ import annotations

import os
from typing import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.models import Player, Team, Tournament, TournamentEntry
from backend.roster_utils import active_players_for_team, resolve_nation_for_team
from backend.transaction_log import log_transaction

_STAMP = "sim310_nt_duty_stamp"
CALL_UP_EVENT = "call_up"
RETURN_EVENT = "nt_return"


def duty_status_label(nation_name: str) -> str:
    """Box and transaction wording: ``with [Nation]``."""
    return f"with {nation_name}"


def is_on_nt_duty(player: Player) -> bool:
    return getattr(player, "nt_duty_nation_id", None) is not None


def exclude_on_nt_duty(players: Iterable[Player]) -> list[Player]:
    """
    Drop players currently with a national team.

    If every candidate is away, return the original list so a scheduled game
    can still be built.
    """
    players_list = list(players)
    available = [player for player in players_list if not is_on_nt_duty(player)]
    return available if available else players_list


def _readonly() -> bool:
    return os.environ.get("OOTP_SIM_WORKER_READONLY") == "1"


def _stamp(db: Session, season: int) -> tuple:
    rows = db.execute(
        select(Tournament.id, Tournament.status).where(
            Tournament.season == int(season),
            Tournament.team_source == "national",
            or_(Tournament.age_band.is_(None), Tournament.age_band == ""),
        )
    ).all()
    return tuple(sorted((int(row[0]), str(row[1])) for row in rows))


def sync_national_tournament_duty(db: Session, season: int | None) -> int:
    """
    Call up club players on each in-progress senior national roster, and send
    home anyone whose tournament is no longer active.

    Returns how many players were newly flagged or released. A repeated call
    in the same session with the same tournament statuses does nothing.
    Parallel-day workers do not write.
    """
    if season is None or _readonly():
        return 0
    season = int(season)
    key = (season, _stamp(db, season))
    if db.info.get(_STAMP) == key:
        return 0
    changed = _apply_duty(db, season)
    db.info[_STAMP] = key
    return changed


def duty_notes_for_clubs(db: Session, *teams: Team | None) -> list[str]:
    """Lines for a club box: ``Name is with Nation``."""
    notes: list[str] = []
    seen: set[int] = set()
    for team in teams:
        if team is None or team.league_id is None:
            continue
        for player in active_players_for_team(db, team):
            if player.id in seen:
                continue
            status = getattr(player, "nt_duty_status", None)
            if not status:
                continue
            seen.add(player.id)
            notes.append(f"{player.name} is {status}")
    notes.sort()
    return notes


def _active_tournaments(db: Session, season: int) -> list[Tournament]:
    return list(
        db.scalars(
            select(Tournament).where(
                Tournament.season == int(season),
                Tournament.team_source == "national",
                Tournament.status == "in_progress",
                or_(Tournament.age_band.is_(None), Tournament.age_band == ""),
            )
        ).all()
    )


def _club_team_ids(db: Session, team_ids: set[int]) -> set[int]:
    if not team_ids:
        return set()
    return set(
        db.scalars(
            select(Team.id).where(Team.id.in_(team_ids), Team.league_id.is_not(None))
        ).all()
    )


def _desired_assignments(db: Session, season: int) -> dict[int, tuple[Player, object, Tournament]]:
    """player id → (player, nation, tournament) for club players who should be away."""
    desired: dict[int, tuple[Player, object, Tournament]] = {}
    for tournament in _active_tournaments(db, season):
        from backend.nt_switch import national_pool_players

        entries = db.scalars(
            select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)
        ).all()
        seen_teams: set[int] = set()
        for entry in entries:
            if entry.team_id in seen_teams:
                continue
            seen_teams.add(entry.team_id)
            team = db.get(Team, entry.team_id)
            if team is None or team.league_id is not None:
                continue
            nation = resolve_nation_for_team(db, team)
            if nation is None:
                continue
            pool = national_pool_players(db, nation.id, tournament.season)
            club_ids = _club_team_ids(
                db, {player.team_id for player in pool if player.team_id is not None}
            )
            for player in pool:
                if player.id in desired or player.team_id not in club_ids:
                    continue
                desired[player.id] = (player, nation, tournament)
    return desired


def _place_on_duty(db: Session, player: Player, nation, tournament: Tournament, season: int) -> bool:
    """Flag the player. Returns True when this call writes a new call-up."""
    status = duty_status_label(nation.name)
    already = (
        getattr(player, "nt_duty_nation_id", None) == nation.id
        and getattr(player, "nt_duty_status", None) == status
    )
    player.nt_duty_nation_id = nation.id
    player.nt_duty_tournament_id = tournament.id
    player.nt_duty_status = status
    if already:
        return False
    log_transaction(
        db,
        season=season,
        event_type=CALL_UP_EVENT,
        headline=f"{player.name} called up — {status}",
        detail=tournament.name,
        team_id=player.team_id,
        player_id=player.id,
        nation_id=nation.id,
        payload={
            "status": status,
            "tournament_id": tournament.id,
            "tournament_name": tournament.name,
        },
        source="sim",
    )
    return True


def _release_duty(db: Session, player: Player, season: int) -> None:
    """Clear the flag. The club assignment is unchanged and no signing is logged."""
    status = getattr(player, "nt_duty_status", None) or "national team duty"
    nation_id = getattr(player, "nt_duty_nation_id", None)
    tournament_id = getattr(player, "nt_duty_tournament_id", None)
    club_id = player.team_id
    player.nt_duty_nation_id = None
    player.nt_duty_tournament_id = None
    player.nt_duty_status = None
    log_transaction(
        db,
        season=season,
        event_type=RETURN_EVENT,
        headline=f"{player.name} returned to club roster",
        detail=status,
        team_id=club_id,
        player_id=player.id,
        nation_id=nation_id,
        payload={
            "status": status,
            "tournament_id": tournament_id,
            "returned": True,
        },
        source="sim",
    )


def _apply_duty(db: Session, season: int) -> int:
    desired = _desired_assignments(db, season)
    changed = 0
    for player, nation, tournament in desired.values():
        if _place_on_duty(db, player, nation, tournament, season):
            changed += 1

    flagged = list(
        db.scalars(select(Player).where(Player.nt_duty_nation_id.is_not(None))).all()
    )
    for player in flagged:
        if player.id in desired:
            continue
        tournament = (
            db.get(Tournament, player.nt_duty_tournament_id)
            if player.nt_duty_tournament_id is not None
            else None
        )
        if (
            tournament is not None
            and tournament.status == "in_progress"
            and int(tournament.season) != int(season)
        ):
            continue
        _release_duty(db, player, season)
        changed += 1

    if changed:
        db.info.pop("sim298_roster_memo", None)
        db.flush()
    return changed
