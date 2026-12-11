"""FILE GUIDE
This file checks that simulated baseball games always end with a winner.
Even when every half-inning scores zero runs, the game should not finish tied.
"""

from unittest.mock import patch

from backend.database import SessionLocal
from backend.models import Game
from backend.seed import seed_database
from backend.sim import engine as sim_engine
from backend.sim.engine import simulate_game


# ---------------------------------------------------------------------------
# Helpers — force scoreless innings for tie-breaking tests
# ---------------------------------------------------------------------------

def _zero_half_inning(*args, **kwargs) -> tuple[int, int]:
    """Pretend each half-inning ends with no runs scored."""
    batting_index = kwargs["batting_index"]
    lineup = kwargs["lineup"]
    return 0, (batting_index + 1) % len(lineup)


# ---------------------------------------------------------------------------
# Game simulation — no ties allowed
# ---------------------------------------------------------------------------

def test_simulate_game_never_finishes_tied() -> None:
    """If regulation ends tied, extra innings should produce a home win rather than a draw."""
    seed_database()
    db = SessionLocal()
    try:
        # Plain: grab a scheduled game, or reset an existing one to 0-0 scheduled
        game = db.query(Game).filter(Game.status == "scheduled").first()
        if game is None:
            game = db.query(Game).first()
            assert game is not None
            game.status = "scheduled"
            game.home_score = 0
            game.away_score = 0
            game.inning_scores = None
            db.commit()

        # Plain: force every half-inning to score 0 and cap regulation at 9 innings
        with patch.object(sim_engine, "_simulate_half_inning", side_effect=_zero_half_inning):
            with patch.object(sim_engine, "MAX_INNINGS", 9):
                result = simulate_game(db, game.id, write_logs=False, flush=False)

        # Plain: the final score must not be tied, and home should win in extras
        assert result["home_score"] != result["away_score"]
        assert result["home_score"] > result["away_score"]
    finally:
        db.close()
