"""FILE GUIDE
This file checks season filtering in the API. Standings for past years should
use real game results or archived history, national teams should be hidden from
default team lists, and optional flags should include national teams when asked.
"""

from fastapi.testclient import TestClient

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, Game, Nation, Team, TeamSeasonHistory, Tournament
from backend.seed import reset_database, seed_database
from backend.sim.engine import simulate_game
from backend.sim.national_entries import assemble_national_entries
from backend.team_records import build_team_record_lookup
from sqlalchemy import select

from tests.helpers import remove_orphan_national_teams


client = TestClient(app)


# ---------------------------------------------------------------------------
# Season year list and standings by season
# ---------------------------------------------------------------------------

def test_season_years_includes_current_season_before_stats_exist() -> None:
    """Season year list should include the current season even before stats exist."""
    seed_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        state.season = 2001
        db.commit()
    finally:
        db.close()

    years = client.get("/api/season/years")
    # Plain: verify expected outcome
    assert years.status_code == 200
    assert years.json()[0] == 2001
    assert 2000 in years.json()


def test_standings_for_prior_season_uses_finalized_games() -> None:
    """Standings for a past season should reflect finalized game results."""
    seed_database()
    db = SessionLocal()
    try:
        game = db.scalar(select(Game).where(Game.status != "final", Game.league_id.is_not(None)))
        # Plain: verify expected outcome
        assert game is not None
        simulate_game(db, game.id)
        db.commit()
        team_ids = {game.home_team_id, game.away_team_id}

        lookup = build_team_record_lookup(db, season=2000, team_ids=team_ids)
        # Plain: verify expected outcome
        assert lookup[game.home_team_id] != (0, 0) or lookup[game.away_team_id] != (0, 0)
    finally:
        db.close()

    response = client.get("/api/standings?season=2000")
    # Plain: verify expected outcome
    assert response.status_code == 200
    rows = response.json()
    # Plain: verify expected outcome
    assert rows
    assert any(row["wins"] + row["losses"] > 0 for row in rows)


# ---------------------------------------------------------------------------
# Data integrity — no orphan history rows
# ---------------------------------------------------------------------------

def test_fresh_seed_has_no_orphan_prior_season_history() -> None:
    """A fresh seed should not leave team history rows for seasons with no games."""
    seed_database()
    db = SessionLocal()
    try:
        game_seasons = set(db.scalars(select(Game.season).distinct()).all())
        orphans = db.scalars(
            select(TeamSeasonHistory).where(~TeamSeasonHistory.season.in_(game_seasons) if game_seasons else True)
        ).all()
        # Plain: verify expected outcome
        assert orphans == []
    finally:
        db.close()


def test_standings_for_prior_season_falls_back_to_team_season_history() -> None:
    """Standings for seasons without games should fall back to archived team season history."""
    seed_database()
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.league_id.is_not(None)))
        # Plain: verify expected outcome
        assert team is not None
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=1999,
                league_id=team.league_id,
                division_id=team.division_id,
                wins=90,
                losses=72,
                final_standing=1,
                movement="stayed",
            )
        )
        db.commit()

        lookup = build_team_record_lookup(db, season=1999, team_ids={team.id})
        # Plain: verify expected outcome
        assert lookup[team.id] == (90, 72)
        team_id = team.id
    finally:
        db.close()

    response = client.get("/api/standings?season=1999")
    # Plain: verify expected outcome
    assert response.status_code == 200
    row = next(item for item in response.json() if item["id"] == team_id)
    # Plain: verify expected outcome
    assert row["wins"] == 90
    assert row["losses"] == 72


def test_news_does_not_invent_league_table_finish_headlines() -> None:
    """Archived #1 finishes (including 0-0 seed years) stay off the news wire."""
    seed_database()
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.league_id.is_not(None)))
        assert team is not None
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=1999,
                league_id=team.league_id,
                division_id=team.division_id,
                wins=0,
                losses=0,
                final_standing=1,
                movement="stayed",
            )
        )
        db.commit()
        team_name = team.name
    finally:
        db.close()

    news = client.get("/api/news?limit=50")
    assert news.status_code == 200
    assert not any(item.get("type") == "league_champion" for item in news.json())
    assert not any("finish #" in (item.get("headline") or "") for item in news.json())
    assert not any(team_name in (item.get("headline") or "") and "1999" in str(item.get("detail") or "") for item in news.json())


def test_history_standings_for_prior_season_does_not_mutate_live_clock() -> None:
    """History standings for a past year leave CurrentSeasonState untouched (SIM-256)."""
    seed_database()
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.league_id.is_not(None)))
        assert team is not None
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.season = 2001
        league_id = team.league_id
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=2000,
                league_id=league_id,
                division_id=team.division_id,
                wins=88,
                losses=74,
                final_standing=2,
                movement="stayed",
            )
        )
        db.commit()
        team_id = team.id
    finally:
        db.close()

    before = client.get("/api/season/state")
    assert before.status_code == 200
    assert before.json()["season"] == 2001

    history = client.get(f"/api/history/standings/2000?league={league_id}")
    assert history.status_code == 200
    row = next(item for item in history.json() if item["id"] == team_id or item.get("team_id") == team_id)
    assert row["wins"] == 88
    assert row["losses"] == 74
    assert row.get("final_standing") == 2

    after = client.get("/api/season/state")
    assert after.status_code == 200
    assert after.json()["season"] == 2001



# ---------------------------------------------------------------------------
# National teams hidden from default API lists
# ---------------------------------------------------------------------------

def test_standings_excludes_national_teams_without_league() -> None:
    """Default standings API should not list national teams without a league."""
    reset_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "National Filter Test",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pool",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Pool A"}], "games_per_pair": 1},
                        "groups": [{"name": "Pool A"}],
                    }
                ],
            },
        )
        db.commit()

        assemble_national_entries(db, tournament)
        db.commit()

        national_team_ids = {
            team.id
            for team in db.scalars(select(Team).where(Team.league_id.is_(None))).all()
        }
        # Plain: verify expected outcome
        assert national_team_ids
    finally:
        db.close()

    response = client.get("/api/standings")
    # Plain: verify expected outcome
    assert response.status_code == 200
    returned_ids = {row["id"] for row in response.json()}
    # Plain: verify expected outcome
    assert national_team_ids.isdisjoint(returned_ids)
    remove_orphan_national_teams()


def test_teams_list_excludes_national_teams_without_league() -> None:
    """Default teams API should hide national teams and not mark clubs as national."""
    reset_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "National Filter Test",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pool",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Pool A"}], "games_per_pair": 1},
                        "groups": [{"name": "Pool A"}],
                    }
                ],
            },
        )
        db.commit()

        assemble_national_entries(db, tournament)
        db.commit()

        national_team_ids = {
            team.id
            for team in db.scalars(select(Team).where(Team.league_id.is_(None))).all()
        }
        # Plain: verify expected outcome
        assert national_team_ids
    finally:
        db.close()

    response = client.get("/api/teams")
    # Plain: verify expected outcome
    assert response.status_code == 200
    returned_ids = {row["id"] for row in response.json()}
    # Plain: verify expected outcome
    assert national_team_ids.isdisjoint(returned_ids)
    assert all(not row.get("is_national") for row in response.json())
    remove_orphan_national_teams()


def test_teams_list_include_national() -> None:
    """Teams API with include_national should list national teams with National league label."""
    reset_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "National Include Test",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pool",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Pool A"}], "games_per_pair": 1},
                        "groups": [{"name": "Pool A"}],
                    }
                ],
            },
        )
        db.commit()

        assemble_national_entries(db, tournament)
        db.commit()

        national_team_ids = {
            team.id
            for team in db.scalars(select(Team).where(Team.league_id.is_(None))).all()
        }
        # Plain: verify expected outcome
        assert national_team_ids
    finally:
        db.close()

    response = client.get("/api/teams?include_national=1")
    # Plain: verify expected outcome
    assert response.status_code == 200
    returned_ids = {row["id"] for row in response.json()}
    # Plain: verify expected outcome
    assert national_team_ids.issubset(returned_ids)
    assert any(row.get("is_national") for row in response.json())
    assert any(row.get("league_name") == "National" for row in response.json() if row.get("is_national"))
    remove_orphan_national_teams()
