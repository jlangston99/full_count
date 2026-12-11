"""Bracket API should preview WR2/LR1 as soon as WR1 is decided — not only after finish."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.seed_data import world_cup_spec
from backend.serializers import _bracket_games_payload
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def test_wc_stage3_bracket_payload_shows_r1_before_games() -> None:
    """Initialized pot brackets should expose all 12 WR1 matchups before any game exists."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(24)).all()
        stage_spec = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 3)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WC Stage3 Preview Before Games",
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
        db.refresh(stage)

        payload = _bracket_games_payload(db, stage, [])
        slots = {row["bracket_slot"] for row in payload}
        assert len([s for s in slots if "W-R1" in s]) == 12
        for bracket_index in range(6):
            assert f"B{bracket_index}-W-R1-M1" in slots
            assert f"B{bracket_index}-W-R1-M2" in slots
        assert all((row.get("game") or {}).get("away_team") for row in payload if "W-R1" in row["bracket_slot"])
        assert all((row.get("game") or {}).get("home_team") for row in payload if "W-R1" in row["bracket_slot"])
    finally:
        db.close()


def test_wc_stage3_bracket_payload_previews_wr2_lr1_after_wr1() -> None:
    """After WR1 finishes, upcoming WR2/LR1 pairings must appear even if reseed flag is stuck on."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(24)).all()
        stage_spec = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 3)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WC Stage3 Preview After WR1",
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

        result = simulate_bracket_round(db, stage.id)
        db.commit()
        assert result.get("games", 0) >= 12

        db.refresh(stage)
        config = dict(stage.config or {})
        seeding = dict(config.get("seeding") or {})
        seeding["reseed_each_round"] = True
        config["seeding"] = seeding
        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)

        wr1_games = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.bracket_slot.like("%W-R1%"),
                )
            )
        )
        payload = _bracket_games_payload(db, stage, wr1_games)
        slots = {row["bracket_slot"] for row in payload}
        assert len([s for s in slots if "W-R1" in s]) == 12
        assert len([s for s in slots if "W-R2" in s]) == 6
        assert len([s for s in slots if "L-R1" in s]) == 6
        for bracket_index in range(6):
            assert f"B{bracket_index}-W-R2-M1" in slots
            assert f"B{bracket_index}-L-R1-M1" in slots
    finally:
        db.close()
