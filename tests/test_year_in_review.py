"""SIM-237: world year-in-review snapshot from almanac facts."""

from __future__ import annotations

from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.models import Base, LeagueSeasonAlmanac, Player, PlayerSeasonStats, Team, YearInReview
from backend.sim.relegation import process_season_end
from backend.year_in_review import (
    assert_review_awards_match_almanac,
    get_year_in_review,
    write_year_in_review,
)
from fastapi.testclient import TestClient

from backend.main import app


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def test_year_in_review_written_at_season_end() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Review League",
                "abbreviation": "REV",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 4},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "Alpha", "nick_name": "A", "abbreviation": "ALA", "country": "Germany", "city": "Berlin"},
                    {"name": "Beta", "nick_name": "B", "abbreviation": "BET", "country": "Germany", "city": "Munich"},
                ],
            },
        )
        teams = db.scalars(select(Team).where(Team.league_id == league.id)).all()
        teams[0].wins, teams[0].losses = 3, 1
        teams[1].wins, teams[1].losses = 1, 3
        player = Player(
            name="Review MVP",
            team_id=teams[0].id,
            position="1B",
            age=26,
            debut_age=22,
            peak_age=28,
            bats="R",
            throws="R",
        )
        db.add(player)
        db.flush()
        db.add(
            PlayerSeasonStats(
                player_id=player.id,
                season=2000,
                team_id=teams[0].id,
                games=4,
                pa=20,
                ab=18,
                hits=8,
                hr=2,
                bb=2,
                so=3,
                avg=0.444,
                obp=0.500,
                slg=0.722,
                ops=1.222,
                ops_plus=150,
            )
        )
        db.commit()

        result = process_season_end(2000, db)
        db.commit()
        assert result.get("year_in_review") is True

        row = db.scalar(select(YearInReview).where(YearInReview.season == 2000))
        assert row is not None
        payload = row.payload
        assert payload["kind"] == "year_in_review"
        assert payload["season"] == 2000
        league_champs = payload["sections"]["champions"]["league_champions"]
        assert any(item.get("team_abbreviation") == "ALA" for item in league_champs)
        assert any(item.get("league_id") == league.id for item in league_champs)

        almanac = db.scalar(
            select(LeagueSeasonAlmanac).where(
                LeagueSeasonAlmanac.league_id == league.id,
                LeagueSeasonAlmanac.season == 2000,
            )
        )
        assert almanac is not None
        assert (almanac.payload or {}).get("champion", {}).get("abbreviation") == "ALA"

        assert_review_awards_match_almanac(db, 2000)
    finally:
        db.close()


def test_year_in_review_api_endpoint() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "API Review League",
                "abbreviation": "ARL",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "One", "nick_name": "O", "abbreviation": "ONE", "country": "Germany", "city": "Berlin"},
                    {"name": "Two", "nick_name": "T", "abbreviation": "TWO", "country": "Germany", "city": "Hamburg"},
                ],
            },
        )
        teams = db.scalars(select(Team).where(Team.league_id == league.id)).all()
        teams[0].wins, teams[0].losses = 2, 0
        teams[1].wins, teams[1].losses = 0, 2
        db.commit()
        process_season_end(2000, db)
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    response = client.get("/api/review/season/2000")
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "year_in_review"
    assert body["season"] == 2000
    assert body["sections"]["champions"]["league_champions"]
    assert "awards" in body["sections"]

    seasons = client.get("/api/review/seasons")
    assert seasons.status_code == 200
    assert 2000 in seasons.json()["seasons"]


def test_year_in_review_rebuild() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Rebuild League",
                "abbreviation": "RBL",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "One", "nick_name": "O", "abbreviation": "ONE", "country": "Germany", "city": "Berlin"},
                    {"name": "Two", "nick_name": "T", "abbreviation": "TWO", "country": "Germany", "city": "Cologne"},
                ],
            },
        )
        teams = db.scalars(select(Team).where(Team.league_id == league.id)).all()
        teams[0].wins, teams[0].losses = 2, 0
        teams[1].wins, teams[1].losses = 0, 2
        db.commit()
        process_season_end(2000, db)
        db.commit()

        row = db.scalar(select(YearInReview).where(YearInReview.season == 2000))
        assert row is not None
        db.delete(row)
        db.commit()
        assert get_year_in_review(db, 2000, backfill=False) is None

        rebuilt = write_year_in_review(db, 2000)
        db.commit()
        assert rebuilt is not None
        assert rebuilt.payload["sections"]["champions"]["league_champions"]
    finally:
        db.close()
