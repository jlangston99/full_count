from __future__ import annotations

"""
FILE GUIDE — rotate between multiple home/host ballparks
========================================================
What this file does:
    Picks which ballpark a home game or hosted tournament game uses when a team
    or tournament has multiple assigned stadiums.

Who calls it:
    game_venue.stamp_game_venue and ballpark.resolve_game_park_factors.
"""

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.home_venue import games_before_clause, home_game_index
from backend.models import Ballpark, Game, Team, TeamBallparkSlot, Tournament, TournamentBallparkSlot
from backend.team_location import team_home_cities


def team_ballpark_slots(db: Session, team_id: int) -> list[Ballpark]:
    rows = db.scalars(
        select(TeamBallparkSlot)
        .where(TeamBallparkSlot.team_id == team_id)
        .order_by(TeamBallparkSlot.slot_order)
    ).all()
    if not rows:
        return []
    parks = {
        park.id: park
        for park in db.scalars(
            select(Ballpark).where(Ballpark.id.in_([row.ballpark_id for row in rows]))
        ).all()
    }
    return [parks[row.ballpark_id] for row in rows if row.ballpark_id in parks]


def tournament_ballpark_slots(db: Session, tournament_id: int) -> list[Ballpark]:
    rows = db.scalars(
        select(TournamentBallparkSlot)
        .where(TournamentBallparkSlot.tournament_id == tournament_id)
        .order_by(TournamentBallparkSlot.slot_order)
    ).all()
    if not rows:
        return []
    parks = {
        park.id: park
        for park in db.scalars(
            select(Ballpark).where(Ballpark.id.in_([row.ballpark_id for row in rows]))
        ).all()
    }
    return [parks[row.ballpark_id] for row in rows if row.ballpark_id in parks]


def tournament_game_index(db: Session, game: Game, tournament_id: int) -> int:
    prior = db.scalar(
        select(func.count(Game.id)).where(
            and_(
                Game.tournament_id == tournament_id,
                Game.season == game.season,
                games_before_clause(game),
            )
        )
    )
    return int(prior or 0)


def home_ballparks_for_team(db: Session, home_team: Team) -> list[Ballpark]:
    """
    Parks this club rotates through.

    Two assigned slots win. A multi-city label with only one bound park still
    uses every city stadium, so San Antonio alone cannot pin Hill Country.
    """
    slots = team_ballpark_slots(db, home_team.id)
    if len(slots) >= 2:
        return slots
    from backend.team_ballpark import lookup_ballparks_for_team

    city_parks = lookup_ballparks_for_team(db, home_team)
    if len(city_parks) >= 2 and len(team_home_cities(home_team)) >= 2:
        return city_parks
    if len(slots) == 1:
        return slots
    if home_team.ballpark_id:
        park = db.get(Ballpark, home_team.ballpark_id)
        return [park] if park is not None else []
    return city_parks


def resolve_team_home_ballpark(
    db: Session,
    game: Game,
    home_team: Team | None,
    rotation_offset: int = 0,
) -> Ballpark | None:
    """Pick the home ballpark for this game, rotating when several parks exist."""
    if home_team is None:
        return None
    if (getattr(home_team, "home_venue_policy", None) or "own") != "own":
        return None
    slots = home_ballparks_for_team(db, home_team)
    if len(slots) >= 2:
        index = home_game_index(db, game, home_team.id) + max(0, rotation_offset)
        return slots[index % len(slots)]
    if len(slots) == 1:
        return slots[0]
    return None


def resolve_tournament_host_ballpark(db: Session, game: Game, tournament: Tournament) -> Ballpark | None:
    """Pick the host ballpark for this tournament game, rotating when multiple slots exist."""
    slots = tournament_ballpark_slots(db, tournament.id)
    if len(slots) >= 2:
        index = tournament_game_index(db, game, tournament.id)
        return slots[index % len(slots)]
    if len(slots) == 1:
        return slots[0]
    park_id = getattr(tournament, "host_ballpark_id", None)
    if park_id:
        return db.get(Ballpark, park_id)
    return None
