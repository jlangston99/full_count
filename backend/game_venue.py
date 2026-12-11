"""
FILE GUIDE — assign venue when games are created
================================================
What this file does:
    When a new game is scheduled, stamps the city and country where it will be
    played. Tournament games may use rotating host cities; league games use the
    home team's ballpark (with multi-city rotation when applicable).

Who calls it:
    Schedule generation and tournament setup code in the simulation engine.

Key concepts:
    - TournamentVenueRotator: picks from tournament.host_cities by rotation mode.
    - HomeVenueRotator: alternates cities for clubs that split home games.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.home_venue import HomeVenueRotator, games_before_clause
from backend.models import Ballpark, Game, Team, Tournament
from backend.team_ballpark import HOME_VENUE_NEUTRAL, HOME_VENUE_OPPONENT, HOME_VENUE_OWN
from backend.team_location import team_city_label, team_home_cities
from backend.tournament_host_selection import apply_edition_host_venue
from backend.ballpark_rotation import resolve_team_home_ballpark


# --- Section: Tournament host rotation ---

class TournamentVenueRotator:
    """Assign host cities for tournament games."""

    def __init__(self) -> None:
        self._game_counts: dict[int, int] = defaultdict(int)

    def apply(self, db: Session, game: Game, tournament: Tournament) -> None:
        """Set home_venue_city and venue_country from the tournament's host city pool."""
        host_cities = tournament.host_cities or []
        if not host_cities:
            return
        rotation = tournament.host_city_rotation or "per_event"
        city_count = len(host_cities)

        if rotation == "per_game":
            if game.id is not None:
                prior = db.scalar(
                    select(func.count(Game.id)).where(
                        and_(
                            Game.tournament_id == tournament.id,
                            Game.season == game.season,
                            games_before_clause(game),
                        )
                    )
                )
                index = int(prior or 0) % city_count
            else:
                index = self._game_counts[tournament.id] % city_count
                self._game_counts[tournament.id] += 1
        elif rotation == "yearly":
            step = max(1, tournament.recurrence_years or 1)
            index = (game.season // step) % city_count
        else:
            # Plain: per_event — stable pick from tournament id + season
            index = (tournament.season + tournament.id) % city_count

        host = host_cities[index]
        game.home_venue_city = host["city"]
        game.venue_country = host["country"]


# --- Section: Module-level rotators ---

_home_rotator = HomeVenueRotator()
_tournament_rotator = TournamentVenueRotator()

NEUTRAL_SITE_LABEL = "Neutral site"


def _home_policy(team: Team | None) -> str:
    if team is None:
        return HOME_VENUE_OWN
    return getattr(team, "home_venue_policy", None) or HOME_VENUE_OWN


def _stamp_opponent_or_neutral(db: Session, game: Game, home_team: Team) -> bool:
    """Stamp venue when the nominal home club has no stadium of its own. Returns True if handled."""
    policy = _home_policy(home_team)
    if policy == HOME_VENUE_OWN:
        return False
    if policy == HOME_VENUE_NEUTRAL:
        game.home_venue_city = NEUTRAL_SITE_LABEL
        game.venue_country = None
        return True

    away = db.get(Team, game.away_team_id) if game.away_team_id else None
    if away is None or _home_policy(away) != HOME_VENUE_OWN:
        game.home_venue_city = NEUTRAL_SITE_LABEL
        game.venue_country = None
        return True
    if away.ballpark_id:
        park = db.get(Ballpark, away.ballpark_id)
        if park is not None:
            game.home_venue_city = park.city
            game.venue_country = park.country
            return True
    cities = team_home_cities(away)
    label = cities[0] if cities else (away.city or "").strip()
    game.home_venue_city = label or None
    game.venue_country = away.country
    return True


def stamp_game_venue(
    db: Session,
    game: Game,
    *,
    home_team: Team | None = None,
    home_rotator: HomeVenueRotator | None = None,
    stage: Any | None = None,
) -> None:
    """Persist venue city/country on a newly created game.

    Pass `home_rotator` when stamping a whole schedule so the rotation starts
    fresh and follows the caller's ordering instead of process-lifetime counts.
    """
    home_team = home_team or (db.get(Team, game.home_team_id) if game.home_team_id else None)

    if game.tournament_id:
        tournament = db.get(Tournament, game.tournament_id)
        if tournament is not None:
            if apply_edition_host_venue(db, game, tournament, stage=stage):
                return
            if tournament.host_cities:
                _tournament_rotator.apply(db, game, tournament)
                return

    if home_team is None:
        return

    if not game.tournament_id and _stamp_opponent_or_neutral(db, game, home_team):
        return

    from backend.ballpark_rotation import home_ballparks_for_team

    rotation_offset = 0
    # Unflushed schedule rows share no id yet, so count them in the rotator.
    if game.id is None and len(home_ballparks_for_team(db, home_team)) >= 2:
        rotator = home_rotator or _home_rotator
        rotation_offset = rotator._counts[home_team.id]
        rotator._counts[home_team.id] += 1

    rotated_park = resolve_team_home_ballpark(
        db, game, home_team, rotation_offset=rotation_offset
    )
    if rotated_park is not None:
        game.home_venue_city = rotated_park.city
        game.venue_country = rotated_park.country
        return

    (home_rotator or _home_rotator).apply(game, home_team)
    game.venue_country = home_team.country
    if game.home_venue_city:
        return

    cities = team_home_cities(home_team)
    if cities:
        return

    label = team_city_label(home_team)
    if label and " / " not in label:
        game.home_venue_city = label
