"""Regression: Stage 3 advances after WR1 when slot_teams were wiped."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.seed_data import world_cup_spec
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def test_wc_stage3_recovers_when_slot_teams_missing_after_wr1() -> None:
    """Missing me_slots/slot_teams after WR1 must not leave the wave stuck."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(24)).all()
        stage_spec = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 3)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WC Stage3 Slot Teams Repair",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [{**stage_spec, "advancement_rules": []}],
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
        db.commit()

        initialize_stage(db, stage.id)
        db.commit()

        first = simulate_bracket_round(db, stage.id)
        db.commit()
        assert first.get("games", 0) >= 6
        assert not first.get("stuck")

        db.refresh(stage)
        config = dict(stage.config or {})
        state = dict(config.get("me_state") or {})
        # Reproduce the live stuck shape: winners + series_wins kept, slot_teams cleared,
        # blueprint keys dropped (ensure rebuilds on next wave).
        state["slot_teams"] = {}
        config["me_state"] = state
        config.pop("me_slots", None)
        config.pop("me_waves", None)
        config.pop("me_team_count", None)
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        second = simulate_bracket_round(db, stage.id)
        db.commit()
        assert not second.get("stuck"), second
        assert second.get("games", 0) > 0 or second.get("round_complete")
    finally:
        db.close()
