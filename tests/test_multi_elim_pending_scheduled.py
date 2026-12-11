"""Regression: scheduled-but-unplayed multi-elim games must be returned to the wave sim."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Game, Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.sim.multi_elim_sim import _schedule_slot_games, simulate_multi_elim_wave
from backend.sim.tournament_engine import initialize_stage


def _create_double_elim_stage(db, *, team_count: int = 4) -> TournamentStage:
    teams = db.scalars(select(Team).order_by(Team.id).limit(team_count)).all()
    assert len(teams) == team_count
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "Pending Scheduled Wave",
            "type": "international",
            "team_source": "national",
            "season": 2099,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Bracket",
                    "format": "double_elim",
                    "config": {
                        "team_count": team_count,
                        "seeded": True,
                        "default_games": 1,
                        "seeding": {"initial": "seed", "reseed_each_round": False},
                    },
                    "groups": [],
                    "advancement_rules": [],
                }
            ],
        },
    )
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    assert stage is not None
    for index, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=index,
                status="active",
            )
        )
    db.flush()
    initialize_stage(db, stage.id)
    db.flush()
    db.refresh(stage)
    return stage


def test_schedule_slot_games_returns_existing_scheduled_game() -> None:
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_double_elim_stage(db)
        first = simulate_multi_elim_wave(db, stage, write_logs=False)
        assert first["games"] > 0
        db.flush()
        db.refresh(stage)

        # Advance into wave 1 so W-R2 / L slots exist, then reopen one as scheduled.
        second = simulate_multi_elim_wave(db, stage, write_logs=False)
        assert second["games"] > 0
        db.flush()
        db.refresh(stage)

        config = dict(stage.config or {})
        wave = (config.get("me_waves") or [])[1]
        slot_key = next(key for key in wave if key.startswith("W-R2-") or "-R2-" in key or key.startswith("L"))
        row = db.scalar(
            select(TournamentGame).where(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot == slot_key,
            )
        )
        assert row is not None
        game = db.get(Game, row.game_id)
        assert game is not None

        game.status = "scheduled"
        game.home_score = 0
        game.away_score = 0
        game.inning_scores = None
        teams = (config.get("me_state") or {}).get("slot_teams", {}).get(slot_key) or [
            game.home_team_id,
            game.away_team_id,
        ]
        config.setdefault("series_wins", {})[slot_key] = {str(teams[0]): 0, str(teams[1]): 0}
        winners = (config.get("me_state") or {}).setdefault("slot_winners", {})
        winners.pop(slot_key, None)
        (config.get("me_state") or {})["current_wave_index"] = 1
        stage.config = config
        flag_modified(stage, "config")
        db.flush()

        before = db.scalar(
            select(func.count()).select_from(TournamentGame).where(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot == slot_key,
            )
        )
        returned = _schedule_slot_games(
            db,
            stage,
            slot_key=slot_key,
            team_a_id=int(teams[0]),
            team_b_id=int(teams[1]),
            wave_number=2,
            series_length=1,
            config=dict(stage.config or {}),
        )
        assert [item.id for item in returned] == [row.id]
        after = db.scalar(
            select(func.count()).select_from(TournamentGame).where(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot == slot_key,
            )
        )
        assert after == before == 1

        payload = simulate_multi_elim_wave(db, stage, write_logs=False)
        assert payload["games"] >= 1
        db.refresh(game)
        assert game.status == "final"
    finally:
        db.rollback()
        db.close()
