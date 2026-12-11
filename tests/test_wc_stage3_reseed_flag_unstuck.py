"""Independent Stage 3 brackets must advance WR1 → WR2/LR1 even if reseed was left on."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.seed_data import world_cup_spec
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def test_wc_stage3_advances_past_wr1_when_reseed_flag_stuck_on() -> None:
    """reseed_each_round=True must not block independent B{n}- wave 1 scheduling."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(24)).all()
        stage_spec = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 3)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WC Stage3 Reseed Stuck Flag",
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

        # Reproduce the live bug: WR1 complete under reseed_each_round=True with
        # no winners_reseeded_rounds (B-prefix slots were invisible to reseed helpers).
        first = simulate_bracket_round(db, stage.id)
        db.commit()
        assert first.get("games", 0) >= 12
        assert not first.get("stuck")

        db.refresh(stage)
        config = dict(stage.config or {})
        seeding = dict(config.get("seeding") or {})
        seeding["reseed_each_round"] = True
        config["seeding"] = seeding
        state = dict(config.get("me_state") or {})
        state.pop("winners_reseeded_rounds", None)
        state.pop("losers_reseeded_rounds", None)
        config["me_state"] = state
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        second = simulate_bracket_round(db, stage.id)
        db.commit()
        assert not second.get("stuck"), second
        assert second.get("games", 0) >= 12

        db.refresh(stage)
        assert (stage.config or {}).get("seeding", {}).get("reseed_each_round") is False
        wave = ((stage.config or {}).get("me_state") or {}).get("current_wave_index")
        assert wave >= 2
    finally:
        db.close()
