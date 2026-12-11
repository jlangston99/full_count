"""FILE GUIDE
Verify that runs scored are credited to season stats (not only RBI / box score R).
"""

from backend.database import SessionLocal
from backend.models import BoxScoreLinePlayer, Game, PlayerSeasonStats
from backend.seed import seed_database
from backend.sim.engine import repair_player_runs_from_box_scores, simulate_game


def test_simulate_game_credits_runs_to_season_stats() -> None:
    """After a real game, batting season.runs should include each batter's box-score R."""
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled", Game.tournament_id.is_(None)).first()
        if game is None:
            game = db.query(Game).filter(Game.tournament_id.is_(None)).first()
            assert game is not None
            game.status = "scheduled"
            game.home_score = 0
            game.away_score = 0
            game.inning_scores = None
            db.commit()

        # Snapshot runs before the game so we can measure the delta.
        before = {
            row.player_id: row.runs
            for row in db.query(PlayerSeasonStats).filter(PlayerSeasonStats.season == game.season).all()
        }

        result = simulate_game(db, game.id, write_logs=False, flush=True)
        total_score = int(result["home_score"]) + int(result["away_score"])
        assert total_score > 0

        lines = (
            db.query(BoxScoreLinePlayer)
            .filter(
                BoxScoreLinePlayer.game_id == game.id,
                BoxScoreLinePlayer.is_pitcher.is_(False),
                BoxScoreLinePlayer.r > 0,
            )
            .all()
        )
        assert lines, "Expected at least one batter with runs scored in the box score"

        for line in lines:
            stats = (
                db.query(PlayerSeasonStats)
                .filter(
                    PlayerSeasonStats.player_id == line.player_id,
                    PlayerSeasonStats.season == game.season,
                )
                .one()
            )
            prior = before.get(line.player_id, 0)
            assert stats.runs == prior + line.r
    finally:
        db.close()


def test_repair_player_runs_from_box_scores_fills_zero_runs() -> None:
    """Repair path rebuilds runs from batting box lines when season.runs was left at 0."""
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled", Game.tournament_id.is_(None)).first()
        assert game is not None
        simulate_game(db, game.id, write_logs=False, flush=True)

        # Plain: wipe runs to simulate the historical bug, then repair from boxes
        for stats in db.query(PlayerSeasonStats).filter(PlayerSeasonStats.season == game.season).all():
            stats.runs = 0
        db.commit()

        updated = repair_player_runs_from_box_scores(db)
        db.commit()
        assert updated > 0

        lines = (
            db.query(BoxScoreLinePlayer)
            .filter(
                BoxScoreLinePlayer.game_id == game.id,
                BoxScoreLinePlayer.is_pitcher.is_(False),
                BoxScoreLinePlayer.r > 0,
            )
            .all()
        )
        assert lines
        for line in lines:
            stats = (
                db.query(PlayerSeasonStats)
                .filter(
                    PlayerSeasonStats.player_id == line.player_id,
                    PlayerSeasonStats.season == game.season,
                )
                .one()
            )
            assert stats.runs >= line.r
    finally:
        db.close()
