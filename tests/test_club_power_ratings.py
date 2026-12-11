"""FILE GUIDE
SIM-248 club power ratings: every club starts at default Elo, club-game results
move ratings, and global competition ranks are exposed on standings.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from fastapi.testclient import TestClient

from backend.club_power_ratings import (
    DEFAULT_ELO,
    POWER_RATING_FORMULA_NOTE,
    apply_club_game_result,
    attach_power_ratings,
    ensure_all_club_power_ratings,
    expected_score,
    rating_lookup,
    rebuild_all_club_power_ratings,
    worldwide_club_power_rankings,
)
from backend.database import SessionLocal
from backend.main import app
from backend.models import ClubPowerRating, Game, Team
from backend.seed import seed_database


def test_expected_score_symmetric_at_equal_ratings() -> None:
    assert expected_score(1500.0, 1500.0) == 0.5


def test_ensure_creates_default_rating_for_every_club() -> None:
    seed_database()
    db = SessionLocal()
    try:
        ensure_all_club_power_ratings(db)
        db.commit()

        club_count = db.scalar(select(func.count()).select_from(Team).where(Team.league_id.is_not(None)))
        ratings = db.scalars(select(ClubPowerRating)).all()
        assert club_count is not None and club_count > 0
        assert len(ratings) == club_count
        assert all(row.rating == DEFAULT_ELO for row in ratings)
        assert all(row.games_played == 0 for row in ratings)
    finally:
        db.close()


def test_regular_club_game_updates_power_ratings() -> None:
    seed_database()
    db = SessionLocal()
    try:
        rebuild_all_club_power_ratings(db)
        clubs = list(
            db.scalars(select(Team).where(Team.league_id.is_not(None)).order_by(Team.id).limit(2)).all()
        )
        assert len(clubs) == 2
        assert clubs[0].league_id == clubs[1].league_id

        home_before = db.get(ClubPowerRating, clubs[0].id)
        away_before = db.get(ClubPowerRating, clubs[1].id)
        assert home_before is not None and away_before is not None
        home_rating = home_before.rating
        away_rating = away_before.rating

        game = Game(
            league_id=clubs[0].league_id,
            tournament_id=None,
            home_team_id=clubs[0].id,
            away_team_id=clubs[1].id,
            date=date.today(),
            season=2097,
            home_score=5,
            away_score=2,
            status="final",
            game_type="regular",
        )
        db.add(game)
        db.flush()

        assert apply_club_game_result(db, game)
        db.flush()

        home_after = db.get(ClubPowerRating, clubs[0].id)
        away_after = db.get(ClubPowerRating, clubs[1].id)
        assert home_after is not None and away_after is not None
        assert home_after.rating > home_rating
        assert away_after.rating < away_rating
        assert home_after.games_played == 1
        assert away_after.games_played == 1
    finally:
        db.close()


def test_rating_lookup_assigns_global_competition_ranks() -> None:
    seed_database()
    db = SessionLocal()
    try:
        rebuild_all_club_power_ratings(db)
        league_ids = list(
            db.scalars(select(Team.league_id).where(Team.league_id.is_not(None)).distinct()).all()
        )
        assert len(league_ids) >= 2
        league_a, league_b = league_ids[0], league_ids[1]
        clubs_a = list(
            db.scalars(select(Team).where(Team.league_id == league_a).order_by(Team.id).limit(2)).all()
        )
        clubs_b = list(
            db.scalars(select(Team).where(Team.league_id == league_b).order_by(Team.id).limit(1)).all()
        )
        assert len(clubs_a) == 2 and len(clubs_b) == 1

        for row in db.scalars(select(ClubPowerRating)).all():
            row.rating = DEFAULT_ELO
        db.flush()

        top = db.get(ClubPowerRating, clubs_b[0].id)
        tied_a = db.get(ClubPowerRating, clubs_a[0].id)
        tied_b = db.get(ClubPowerRating, clubs_a[1].id)
        assert top is not None and tied_a is not None and tied_b is not None
        top.rating = 1800.0
        tied_a.rating = 1600.0
        tied_b.rating = 1600.0
        db.flush()

        scoped = rating_lookup(db, league_id=league_a)
        assert scoped[clubs_a[0].id]["power_rank"] == 2
        assert scoped[clubs_a[1].id]["power_rank"] == 2
        assert clubs_b[0].id not in scoped

        global_lookup = rating_lookup(db)
        assert global_lookup[clubs_b[0].id]["power_rank"] == 1
        default_ranks = {
            payload["power_rank"]
            for payload in global_lookup.values()
            if payload["power_rating"] == DEFAULT_ELO
        }
        assert default_ranks == {4}
    finally:
        db.close()


def test_attach_power_ratings_enriches_standings_rows() -> None:
    seed_database()
    db = SessionLocal()
    try:
        ensure_all_club_power_ratings(db)
        club = db.scalar(select(Team).where(Team.league_id.is_not(None)))
        assert club is not None
        rows = [{"id": club.id, "league_id": club.league_id, "name": club.name}]
        enriched = attach_power_ratings(db, rows, league_id=club.league_id)
        assert enriched[0]["power_rating"] == DEFAULT_ELO
        assert enriched[0]["power_rank"] >= 1
        assert enriched[0]["power_games"] == 0
    finally:
        db.close()


def test_non_final_game_does_not_change_club_power() -> None:
    seed_database()
    db = SessionLocal()
    try:
        ensure_all_club_power_ratings(db)
        clubs = list(
            db.scalars(select(Team).where(Team.league_id.is_not(None)).order_by(Team.id).limit(2)).all()
        )
        assert len(clubs) == 2
        before = {row.team_id: (row.rating, row.games_played) for row in db.scalars(select(ClubPowerRating)).all()}
        game = Game(
            league_id=clubs[0].league_id,
            tournament_id=None,
            home_team_id=clubs[0].id,
            away_team_id=clubs[1].id,
            date=date.today(),
            season=2097,
            home_score=0,
            away_score=0,
            status="scheduled",
            game_type="regular",
        )
        db.add(game)
        db.flush()
        assert apply_club_game_result(db, game) is False
        after = {row.team_id: (row.rating, row.games_played) for row in db.scalars(select(ClubPowerRating)).all()}
        assert before == after
    finally:
        db.close()


def test_worldwide_club_rankings_use_global_rank_and_skip_nationals() -> None:
    seed_database()
    db = SessionLocal()
    try:
        rebuild_all_club_power_ratings(db)
        league_ids = list(
            db.scalars(select(Team.league_id).where(Team.league_id.is_not(None)).distinct()).all()
        )
        assert len(league_ids) >= 2
        league_a, league_b = league_ids[0], league_ids[1]
        club_a = db.scalar(select(Team).where(Team.league_id == league_a).order_by(Team.id))
        club_b = db.scalar(select(Team).where(Team.league_id == league_b).order_by(Team.id))
        assert club_a is not None and club_b is not None

        for row in db.scalars(select(ClubPowerRating)).all():
            row.rating = DEFAULT_ELO
        top = db.get(ClubPowerRating, club_b.id)
        second = db.get(ClubPowerRating, club_a.id)
        assert top is not None and second is not None
        top.rating = 1800.0
        second.rating = 1600.0
        national = Team(
            name="Testland",
            nick_name="",
            abbreviation="TST",
            country="Testland",
            league_id=None,
        )
        db.add(national)
        db.flush()
        db.add(ClubPowerRating(team_id=national.id, rating=2000.0, games_played=3))
        db.flush()

        lookup = rating_lookup(db)
        payload = worldwide_club_power_rankings(db)
        clubs = payload["clubs"]
        club_count = db.scalar(
            select(func.count()).select_from(Team).where(Team.league_id.is_not(None))
        )
        assert club_count is not None and len(clubs) == club_count
        assert national.id not in {row["id"] for row in clubs}
        assert national.id not in lookup
        assert payload["formula_note"] == POWER_RATING_FORMULA_NOTE
        assert all(not row["is_national"] for row in clubs)
        assert all(row["league_id"] is not None for row in clubs)
        assert [row["power_rank"] for row in clubs] == sorted(row["power_rank"] for row in clubs)
        for row in clubs:
            assert row["power_rank"] == lookup[row["id"]]["power_rank"]
            assert row["power_rating"] == lookup[row["id"]]["power_rating"]
        assert clubs[0]["id"] == club_b.id
        assert clubs[0]["power_rank"] == 1
        assert clubs[0]["league_id"] == league_b
        league_ids_listed = {league["id"] for league in payload["leagues"]}
        assert league_a in league_ids_listed and league_b in league_ids_listed
    finally:
        db.close()


def test_club_rankings_api_matches_standings_power() -> None:
    seed_database()
    client = TestClient(app)
    response = client.get("/api/club-rankings")
    assert response.status_code == 200
    body = response.json()
    assert "Elo" in body["formula_note"]
    assert body["leagues"]
    assert body["clubs"]
    assert all(not club["is_national"] for club in body["clubs"])

    sample = body["clubs"][0]
    standings = client.get(f"/api/leagues/{sample['league_id']}/standings")
    assert standings.status_code == 200
    standing_row = next(row for row in standings.json() if row["id"] == sample["id"])
    assert standing_row["power_rating"] == sample["power_rating"]
    assert standing_row["power_rank"] == sample["power_rank"]
