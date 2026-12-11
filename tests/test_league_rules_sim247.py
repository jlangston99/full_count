"""FILE GUIDE
SIM-247 on-field rules: league toggles for ghost runner + mercy, engine branches,
and play-by-play placement text. Defaults preserve pre-rule-pack behavior.
"""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import Game, GameLog, League
from backend.seed import reset_database, seed_database
from backend.sim import engine as sim_engine
from backend.sim.engine import simulate_game
from backend.sim.log_writer import describe_ghost_runner


client = TestClient(app)


def _scheduled_game(db) -> Game:
    game = db.query(Game).filter(Game.status == "scheduled", Game.league_id.isnot(None)).first()
    if game is None:
        game = db.query(Game).filter(Game.league_id.isnot(None)).first()
        assert game is not None
        game.status = "scheduled"
        game.home_score = 0
        game.away_score = 0
        game.inning_scores = None
        db.commit()
    return game


def test_league_rule_defaults_off_preserve_old_behavior() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        league = db.query(League).first()
        assert league is not None
        assert league.extra_inning_ghost_runner is False
        assert league.mercy_rule_enabled is False
        assert int(league.ghost_runner_from_inning) == 10
        assert int(league.mercy_rule_after_inning) == 7
        assert int(league.mercy_rule_run_diff) == 10
    finally:
        db.close()

    response = client.get(f"/api/leagues/{league.id}")
    assert response.status_code == 200
    body = response.json()
    assert body["extra_inning_ghost_runner"] is False
    assert body["mercy_rule_enabled"] is False


def test_patch_league_enables_ghost_and_mercy_rules() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        league = db.query(League).first()
        assert league is not None
        league_id = league.id
    finally:
        db.close()

    response = client.patch(
        f"/api/leagues/{league_id}",
        json={
            "extra_inning_ghost_runner": True,
            "ghost_runner_from_inning": 10,
            "mercy_rule_enabled": True,
            "mercy_rule_after_inning": 5,
            "mercy_rule_run_diff": 12,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["extra_inning_ghost_runner"] is True
    assert body["ghost_runner_from_inning"] == 10
    assert body["mercy_rule_enabled"] is True
    assert body["mercy_rule_after_inning"] == 5
    assert body["mercy_rule_run_diff"] == 12


def test_mercy_rule_ends_game_early_with_ended_reason() -> None:
    """After mercy_after inning, a large lead stops the game; linescore stores ended_reason."""
    seed_database()
    db = SessionLocal()
    try:
        game = _scheduled_game(db)
        league = db.get(League, game.league_id)
        assert league is not None
        league.mercy_rule_enabled = True
        league.mercy_rule_after_inning = 5
        league.mercy_rule_run_diff = 10
        db.commit()

        def _mercy_halves(*args, **kwargs) -> tuple[int, int]:
            batting_index = kwargs["batting_index"]
            lineup = kwargs["lineup"]
            # Away piles on; home never scores — mercy after inning 5 top.
            runs = 10 if kwargs["half"] == "top" else 0
            return runs, (batting_index + 1) % len(lineup)

        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_mercy_halves):
            result = simulate_game(db, game.id, write_logs=False, flush=False)

        assert result["away_score"] >= 50
        assert result["home_score"] == 0
        assert game.inning_scores is not None
        assert game.inning_scores.get("ended_reason") == "mercy_rule"
        played = max(len(game.inning_scores.get("away") or []), len(game.inning_scores.get("home") or []))
        assert played == 5
    finally:
        db.close()


def test_ghost_runner_mentioned_in_play_by_play() -> None:
    """With ghost runner on, extras place a runner on 2B and log the placement."""
    seed_database()
    db = SessionLocal()
    try:
        game = _scheduled_game(db)
        league = db.get(League, game.league_id)
        assert league is not None
        league.extra_inning_ghost_runner = True
        league.ghost_runner_from_inning = 10
        db.commit()

        real_half = sim_engine._simulate_half_inning

        def _half(*args, **kwargs):
            inning = kwargs["inning"]
            half = kwargs["half"]
            place_ghost = kwargs.get("place_ghost_runner", False)
            batting_index = kwargs["batting_index"]
            lineup = kwargs["lineup"]
            # Use the real half-inning when ghost placement is active so PBP is written.
            if place_ghost and inning >= 10 and half == "top":
                return real_half(*args, **kwargs)
            # Force a home win in bottom of 10 after scoreless regulation / scoreless top 10.
            if inning >= 10 and half == "bottom":
                return 1, (batting_index + 1) % len(lineup)
            return 0, (batting_index + 1) % len(lineup)

        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_half):
            simulate_game(db, game.id, write_logs=True, flush=True)

        logs = db.query(GameLog).filter(GameLog.game_id == game.id).all()
        ghost_texts = [row.event_text for row in logs if "Automatic runner" in (row.event_text or "")]
        assert ghost_texts, "Expected PBP to mention automatic/ghost runner placement"
        assert any("second base" in text.lower() for text in ghost_texts)
    finally:
        db.close()


def test_describe_ghost_runner_copy() -> None:
    assert "second base" in describe_ghost_runner("Alex Runner").lower()
    assert "Alex Runner" in describe_ghost_runner("Alex Runner")
