"""
FILE GUIDE — home stadium city for games
========================================
What this file does:
    Decides which city hosts a home game. Single-city clubs use their city;
    multi-city clubs (e.g. "San Antonio / Austin") rotate venues game by game.

Who calls it:
    `game_venue.py` and `ballpark.py` when stamping or displaying where a game is played.

Key concepts:
    - home_venue_city: stored on the Game row once assigned.
    - Rotator: counts home games per team to pick the next city in the list.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from backend.models import Game, Team
from backend.team_location import parse_home_cities, team_city_label, team_home_cities


# --- Section: Multi-city rotation ---

class HomeVenueRotator:
    """Assign rotating home venues for multi-city clubs (one venue per home game)."""

    def __init__(self) -> None:
        self._counts: dict[int, int] = defaultdict(int)

    def next_venue(self, home_team: Team) -> str | None:
        """Pick the next home city for a multi-city club, or None if single-city."""
        cities = team_home_cities(home_team)
        if len(cities) < 2:
            return None
        index = self._counts[home_team.id]
        self._counts[home_team.id] += 1
        return cities[index % len(cities)]

    def apply(self, game: Game, home_team: Team | None) -> None:
        """Write the chosen venue city onto a newly created home game."""
        if home_team is None:
            return
        venue = self.next_venue(home_team)
        if venue:
            game.home_venue_city = venue


# --- Section: Venue resolution ---


def games_before_clause(game: Game):
    """SQL filter for games scheduled before ``game`` in date/id order.

    Unpersisted games (``id is None``) only compare by date — ``Game.id < None``
    is invalid in SQLAlchemy and raises ArgumentError.
    """
    if game.id is not None:
        return or_(
            Game.date < game.date,
            and_(Game.date == game.date, Game.id < game.id),
        )
    return Game.date < game.date


def home_game_index(db: Session, game: Game, team_id: int) -> int:
    """How many prior home games this team has in the same season and competition."""
    prior_filters = [
        Game.home_team_id == team_id,
        Game.season == game.season,
        games_before_clause(game),
    ]
    if game.league_id is not None:
        prior_filters.append(Game.league_id == game.league_id)
    elif game.tournament_id is not None:
        prior_filters.append(Game.tournament_id == game.tournament_id)

    return (
        db.scalar(
            select(func.count(Game.id)).where(and_(*prior_filters))
        )
        or 0
    )


def resolve_home_venue_city(db: Session, game: Game, home_team: Team | None) -> str | None:
    """Determine home city from schedule order when not already set on the game."""
    if home_team is None:
        return None
    if game.home_venue_city:
        return game.home_venue_city

    cities = team_home_cities(home_team)
    if len(cities) < 2:
        return None
    # Plain: rotate through cities based on how many home games came before this one
    return cities[home_game_index(db, game, home_team.id) % len(cities)]


def venue_label(city: str | None, country: str | None) -> str | None:
    """Format city and country for display (e.g. 'Tokyo, Japan')."""
    if not city:
        return None
    if country:
        return f"{city}, {country}"
    return city
