"""FILE GUIDE
This file checks home-field behavior for teams that play in more than one
city. It verifies city-name parsing, geography matching, and alternating
home venues across a season (for example San Antonio and Austin).
"""

from __future__ import annotations

import random
from datetime import date

from backend.database import SessionLocal
from backend.home_venue import HomeVenueRotator, resolve_home_venue_city
from backend.models import Game, League, Team
from backend.seed import reset_database
from backend.sim.schedule import generate_league_schedule
from backend.team_location import parse_home_cities, resolve_team_city, team_home_cities
from sqlalchemy import select


# ---------------------------------------------------------------------------
# Multi-city name parsing and geography
# ---------------------------------------------------------------------------

def test_parse_home_cities() -> None:
    """A slash-separated home string lists multiple cities; a single city returns none."""
    # Plain: "San Antonio / Austin" should split into two city names
    assert parse_home_cities("San Antonio / Austin") == ["San Antonio", "Austin"]
    # Plain: one city alone does not count as a multi-city home
    assert parse_home_cities("Sydney") == []


def test_multi_city_geography_match() -> None:
    """Each listed home city for a multi-city team should match known geography data."""
    assert resolve_team_city("USA", "San Antonio / Austin")[1] is True
    assert resolve_team_city("USA", "San Antonio")[1] is True
    assert resolve_team_city("USA", "Austin")[1] is True


# ---------------------------------------------------------------------------
# Alternating venues across a real schedule
# ---------------------------------------------------------------------------

def test_hill_country_home_games_alternate_venues() -> None:
    """Hill Country Shoguns home games should alternate between San Antonio and Austin."""
    reset_database()
    db = SessionLocal()
    try:
        league = db.scalar(select(League).where(League.abbreviation == "NABL"))
        hill = db.scalar(select(Team).where(Team.abbreviation == "HCS"))
        assert league is not None and hill is not None
        # Plain: this team is configured with two home cities
        assert team_home_cities(hill) == ["San Antonio", "Austin"]

        generate_league_schedule(db, league.id, season=2000, start_date=date(2000, 4, 1), rng=random.Random(7))
        db.commit()

        home_games = db.scalars(
            select(Game)
            .where(
                Game.league_id == league.id,
                Game.season == 2000,
                Game.home_team_id == hill.id,
                Game.game_type == "regular",
            )
            .order_by(Game.date, Game.id)
        ).all()
        assert len(home_games) >= 4

        venues = [resolve_home_venue_city(db, game, hill) for game in home_games]
        # Plain: home sites should flip A-B-A-B for the first four home dates
        assert venues[0] == "San Antonio"
        assert venues[1] == "Austin"
        assert venues[2] == "San Antonio"
        assert venues[3] == "Austin"
        assert all(game.home_venue_city in {"San Antonio", "Austin"} for game in home_games)
    finally:
        db.close()


def test_home_venue_rotator_cycles() -> None:
    """The rotator helper should assign consecutive home games to different cities."""
    reset_database()
    db = SessionLocal()
    try:
        hill = db.scalar(select(Team).where(Team.abbreviation == "HCS"))
        assert hill is not None
        rotator = HomeVenueRotator()
        game_a = Game(
            league_id=hill.league_id,
            home_team_id=hill.id,
            away_team_id=hill.id,
            date=date(2000, 4, 1),
            season=2000,
        )
        game_b = Game(
            league_id=hill.league_id,
            home_team_id=hill.id,
            away_team_id=hill.id,
            date=date(2000, 4, 2),
            season=2000,
        )
        rotator.apply(game_a, hill)
        rotator.apply(game_b, hill)
        # Plain: back-to-back home games should not use the same city
        assert game_a.home_venue_city == "San Antonio"
        assert game_b.home_venue_city == "Austin"
    finally:
        db.close()
