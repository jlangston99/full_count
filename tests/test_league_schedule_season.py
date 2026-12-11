"""FILE GUIDE
This file checks that GET /api/leagues/{id}/schedule can be limited to one
season. The Wins by game chart requests the current season so prior-year
finals never enter the series payload.
"""

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Game
from backend.seed import seed_database


client = TestClient(app)


def test_league_schedule_season_query_excludes_other_seasons() -> None:
    """?season= should return only that season's games; omitting it still returns all."""
    seed_database()
    db = SessionLocal()
    try:
        game = db.scalar(select(Game).where(Game.league_id.is_not(None)))
        assert game is not None
        league_id = game.league_id
        current_season = game.season
        prior_season = current_season - 1
        db.add(
            Game(
                league_id=league_id,
                home_team_id=game.home_team_id,
                away_team_id=game.away_team_id,
                date=date(prior_season, 4, 1),
                season=prior_season,
                home_score=5,
                away_score=3,
                status="final",
                game_type="regular",
            )
        )
        db.commit()
    finally:
        db.close()

    scoped = client.get(f"/api/leagues/{league_id}/schedule?season={current_season}")
    assert scoped.status_code == 200
    scoped_rows = scoped.json()
    assert scoped_rows
    assert all(row["season"] == current_season for row in scoped_rows)

    unscoped = client.get(f"/api/leagues/{league_id}/schedule")
    assert unscoped.status_code == 200
    seasons = {row["season"] for row in unscoped.json()}
    assert current_season in seasons
    assert prior_season in seasons

    prior = client.get(f"/api/leagues/{league_id}/schedule?season={prior_season}")
    assert prior.status_code == 200
    prior_rows = prior.json()
    assert prior_rows
    assert all(row["season"] == prior_season for row in prior_rows)
