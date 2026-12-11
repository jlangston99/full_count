"""SIM-339: header Day / Game are season-monotonic, not phase-local."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, Game, Tournament, TournamentGame, TournamentStage
from backend.seed import reset_database, seed_database
from backend.sim.calendar import (
    advance_next_event,
    bump_season_progress,
    get_season_progress_metrics,
    reset_season_progress,
)
from backend.models import SimulationResult
from backend.routers.news import _clock_from_sim_row
from backend.serializers import game_payload


def test_offseason_reports_day_zero_and_game_zero() -> None:
    reset_database()
    client = TestClient(app)
    payload = client.get("/api/season/state").json()
    assert payload["current_phase"] == "offseason"
    assert payload["day"] == 0
    assert payload["game_number"] == 0
    assert payload["season_progress_day"] == 0


def test_day_and_game_continue_across_phase_boundary() -> None:
    """Entering a new phase must not reset Day or show Game 0 after league games."""
    seed_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = "league"
        state.phase_day = 10
        state.season_progress_day = 80
        state.current_date = date(2000, 3, 20)
        db.commit()

        # Finalize some regular games so Game N is non-zero before the phase change.
        scheduled = list(
            db.scalars(
                select(Game).where(
                    Game.season == 2000,
                    Game.game_type == "regular",
                    Game.status == "scheduled",
                ).limit(5)
            ).all()
        )
        assert scheduled
        for game in scheduled:
            game.status = "final"
            game.home_score = 3
            game.away_score = 2
        db.commit()

        before = get_season_progress_metrics(db, state)
        assert before["day"] == 80
        assert before["game_number"] > 0
        games_before = before["game_number"]

        # Simulate a phase transition the way the calendar does: reset phase_day,
        # keep advancing the monotonic progress counter.
        state.current_phase = "postseason_i"
        state.phase_day = 1
        bump_season_progress(state)
        db.commit()

        after = get_season_progress_metrics(db, db.get(CurrentSeasonState, 1))
        assert after["day"] == 81
        assert after["game_number"] == games_before
        assert after["day"] > 79
        # Old phase-local counter would be 0 here; season feed must stay live.
        assert after["game_number"] > 0
    finally:
        db.close()
        reset_database()


def test_game_number_includes_tournament_finals_in_playoffs() -> None:
    """Playoff / cup finals continue the season Game feed instead of phase-local Game 0."""
    seed_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = "postseason_i"
        state.phase_day = 1
        state.season_progress_day = 200
        db.commit()

        baseline = get_season_progress_metrics(db, state)["game_number"]

        sample = db.scalar(select(Game).where(Game.season == 2000).limit(1))
        assert sample is not None
        home_id, away_id = sample.home_team_id, sample.away_team_id

        tournament = db.scalar(select(Tournament).where(Tournament.season == 2000).limit(1))
        assert tournament is not None
        tournament.phase = "postseason_i"
        stage = db.scalar(
            select(TournamentStage).where(TournamentStage.tournament_id == tournament.id).limit(1)
        )
        if stage is None:
            stage = TournamentStage(
                tournament_id=tournament.id,
                stage_number=1,
                name="Test",
                format="single_elim",
                status="in_progress",
            )
            db.add(stage)
            db.flush()

        cup_game = Game(
            season=2000,
            date=date(2000, 10, 1),
            status="final",
            game_type="tournament",
            home_team_id=home_id,
            away_team_id=away_id,
            home_score=4,
            away_score=1,
            tournament_id=tournament.id,
        )
        db.add(cup_game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                game_id=cup_game.id,
                round_number=1,
                home_team_id=cup_game.home_team_id,
                away_team_id=cup_game.away_team_id,
            )
        )
        db.commit()

        metrics = get_season_progress_metrics(db, db.get(CurrentSeasonState, 1))
        assert metrics["day"] == 200
        assert metrics["game_number"] == baseline + 1
        assert metrics["game_number"] > 0
    finally:
        db.close()
        reset_database()


def test_reset_season_progress_clears_counter() -> None:
    seed_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.season_progress_day = 999
        reset_season_progress(state)
        assert state.season_progress_day == 0
        state.current_phase = "offseason"
        db.commit()
        metrics = get_season_progress_metrics(db, state)
        assert metrics["day"] == 0
        assert metrics["game_number"] == 0
    finally:
        db.close()
        reset_database()


def test_league_advance_bumps_progress_day() -> None:
    seed_database()
    client = TestClient(app)
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = "league"
        state.phase_day = 1
        state.season_progress_day = 50
        state.current_date = date(2000, 1, 1)
        # Point schedule pointer at a league row when present.
        from backend.sim.season_schedule import ensure_season_schedule

        rows = ensure_season_schedule(db, 2000, bind=False)
        league_row = next((row for row in rows if row.kind == "league"), None)
        if league_row is not None:
            state.current_schedule_id = league_row.id
            league_row.status = "in_progress"
        db.commit()

        advance_next_event(db, bulk=True)
        db.commit()

        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert int(state.season_progress_day or 0) > 50

        payload = client.get("/api/season/state").json()
        assert payload["day"] == state.season_progress_day
        assert payload["game_number"] > 0
    finally:
        db.close()
        reset_database()


def test_calendar_year_rollover_does_not_advance_season_year() -> None:
    """SIM-511: long seasons keep Season 2000 after stored dates enter 2001."""
    reset_database()
    client = TestClient(app)
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = "postseason_i"
        state.phase_day = 367
        state.season_progress_day = 367
        state.current_date = date(2001, 1, 1)
        game = db.scalar(select(Game).where(Game.season == 2000).limit(1))
        assert game is not None
        game.date = date(2001, 1, 1)
        db.commit()

        state_payload = client.get("/api/season/state").json()
        assert state_payload["season"] == 2000
        assert state_payload["year"] == 2000
        assert state_payload["day"] == 367
        assert state_payload["display_day"] == "Day 367, 2000"

        payload = game_payload(db, game)
        assert payload["season"] == 2000
        assert payload["year"] == 2000
        assert payload["day"] == 367
        assert payload["display_day"] == "Day 367, 2000"
    finally:
        db.close()
        reset_database()


def test_news_clock_ignores_stale_calendar_year_in_payload() -> None:
    """SIM-511: news must not leak a pre-fix stored calendar-year rollover."""
    row = SimulationResult(
        season=2000,
        result_type="league_day",
        headline="Long season checkpoint",
        payload={},
    )

    clock = _clock_from_sim_row(
        row,
        {
            "day": 367,
            "year": 2001,
            "display_day": "Day 1, 2001",
        },
    )

    assert clock["season"] == 2000
    assert clock["year"] == 2000
    assert clock["day"] == 367
    assert clock["display_day"] == "Day 367, 2000"
