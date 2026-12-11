"""FILE GUIDE
Regression guards for simulation SQL volume: one league day and one tournament
round should stay within bounded statement counts when shared caches are used.
"""

from __future__ import annotations

from sqlalchemy import select

from backend.database import SessionLocal, engine
from backend.models import CurrentSeasonState, Tournament, TournamentStage
from backend.perf import count_queries
from backend.seed import reset_database, seed_database
from backend.sim.calendar import simulate_next_day
from backend.sim.commit import commit_simulation
from backend.sim.tournament_engine import simulate_bracket_round, simulate_pool_stage


def _force_league_phase(db) -> None:
    state = db.get(CurrentSeasonState, 1)
    assert state is not None
    state.current_phase = "league"
    state.phase_day = 1
    db.commit()


def test_league_day_query_count_is_bounded() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        _force_league_phase(db)
        with count_queries(engine) as counter:
            payload = simulate_next_day(db, bulk=True)
            commit_simulation(db)
        assert payload.get("games_simulated", 0) >= 0
        # Shared SimDayCache should keep a single day well below naive per-game fan-out.
        assert counter.statements < 3500, counter.statements
    finally:
        db.close()


def test_tournament_round_query_count_is_bounded() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        stage = db.scalar(
            select(TournamentStage)
            .join(Tournament, Tournament.id == TournamentStage.tournament_id)
            .where(TournamentStage.status.in_(("pending", "in_progress", "active")))
            .order_by(TournamentStage.id)
        )
        if stage is None:
            stage = db.scalar(select(TournamentStage).order_by(TournamentStage.id))
        assert stage is not None

        with count_queries(engine) as counter:
            if stage.format == "pool_play":
                simulate_pool_stage(db, stage.id, write_logs=False)
            else:
                simulate_bracket_round(db, stage.id, write_logs=False)
            commit_simulation(db, repair_brackets=True)
        assert counter.statements < 4000, counter.statements
    finally:
        db.close()
