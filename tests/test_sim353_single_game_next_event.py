"""SIM-353: interactive tournament rounds must not world-repair every playoff."""

from __future__ import annotations

from unittest.mock import patch

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import CurrentSeasonState, Game, Tournament, TournamentStage
from backend.seed import seed_database
from backend.sim import calendar as calendar_mod


def setup_module() -> None:
    seed_database()


def test_mid_series_club_round_skips_assemble_and_world_repair() -> None:
    """Once a club playoff has a final game, the next round should just sim."""
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.team_source == "club",
                Tournament.entry_config.is_not(None),
            )
        )
        if tournament is None:
            return

        stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        )
        if stage is None:
            return
        stage.status = "in_progress"
        # Mark the event as underway so assemble is skipped.
        existing_final = db.scalar(
            select(Game).where(Game.tournament_id == tournament.id, Game.status == "final")
        )
        if existing_final is None:
            # Lightweight marker game — rolled back at end of test.
            marker = Game(
                season=tournament.season,
                date=state.current_date,
                home_team_id=1,
                away_team_id=2,
                home_score=3,
                away_score=1,
                status="final",
                game_type="tournament",
                tournament_id=tournament.id,
            )
            db.add(marker)
        db.flush()

        with (
            patch.object(calendar_mod, "assemble_tournament_entries") as assemble,
            patch(
                "backend.sim.postseason_entries.repair_unstarted_league_playoff_entries"
            ) as repair,
            patch(
                "backend.team_records.recalculate_team_records_from_games"
            ) as recalc,
            patch.object(
                calendar_mod,
                "simulate_bracket_round",
                return_value={"games": 1, "status": "in_progress"},
            ),
            patch.object(
                calendar_mod,
                "simulate_pool_stage",
                return_value={"games": 1, "status": "in_progress"},
            ),
            patch.object(
                calendar_mod,
                "simulate_swiss_round",
                return_value={"games": 1, "status": "in_progress"},
            ),
            patch.object(
                calendar_mod,
                "simulate_swiss_pool_race_round",
                return_value={"games": 1, "status": "in_progress"},
            ),
            patch.object(calendar_mod, "repair_unfinished_swiss_pool_race"),
            patch("backend.storylines.update_tournament_run_storylines"),
        ):
            calendar_mod._run_one_tournament_round(db, state, tournament, bulk=False)

            assemble.assert_not_called()
            repair.assert_not_called()
            recalc.assert_not_called()
    finally:
        db.rollback()
        db.close()


def test_club_round_source_no_longer_imports_world_repair() -> None:
    """Guard: the hot path must not call world-wide playoff repair."""
    import inspect

    source = inspect.getsource(calendar_mod._run_one_tournament_round)
    assert "repair_unstarted_league_playoff_entries" not in source
    assert "recalculate_team_records_from_games" not in source
