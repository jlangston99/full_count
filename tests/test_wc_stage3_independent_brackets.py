"""Sim regression for World Cup stage-3 independent 4-team DE brackets."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.seed_data import world_cup_spec
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def test_world_cup_stage3_independent_brackets_produce_six_champions() -> None:
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(24)).all()
        assert len(teams) == 24
        stage_spec = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 3)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WC Stage3 Independent Brackets",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        **stage_spec,
                        "advancement_rules": [],
                    }
                ],
            },
        )
        stage = db.scalar(
            select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
        )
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

        for _ in range(80):
            result = simulate_bracket_round(db, stage.id)
            db.commit()
            db.refresh(stage)
            if stage.status == "complete" or result.get("status") == "complete":
                break

        db.refresh(stage)
        assert stage.status == "complete"
        config = stage.config or {}
        champions = list((config.get("me_state") or {}).get("champion_team_ids") or [])
        single = (config.get("me_state") or {}).get("champion_team_id")
        if single is not None and single not in champions:
            champions.append(single)
        assert len(champions) == 6
    finally:
        db.close()
