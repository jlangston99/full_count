"""FILE GUIDE
Regression tests for bulk-simming a World Cup style final bracket (64-team
double elim with reseed_each_round) from the middle of the bracket to the end,
including across a simulated backend restart (startup repairs must not wipe
played results or leave the bracket unable to advance).
"""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.seed_data import world_cup_spec
from backend.sim.tournament_engine import (
    initialize_stage,
    repair_stuck_bracket_stages,
    simulate_bracket_round,
)


MID_BRACKET_STEPS = 8
MAX_BULK_STEPS = 200


def _create_wc_style_bracket(db) -> TournamentStage:
    """Create a 64-team double-elim stage using the real World Cup final-bracket config."""
    teams = db.scalars(select(Team).order_by(Team.id).limit(64)).all()
    assert len(teams) == 64
    stage_config = dict(
        next(stage for stage in world_cup_spec()["stages"] if stage["name"] == "Final Bracket")["config"]
    )
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "WC Stage3 Bulk Sim Regression",
            "type": "international",
            "team_source": "national",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Final Bracket",
                    "format": "double_elim",
                    "config": stage_config,
                    "groups": [],
                }
            ],
        },
    )
    db.commit()
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    assert stage is not None
    for seed, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.commit()
    initialize_stage(db, stage.id)
    db.commit()
    return stage


def _sim_to_mid_bracket(db, stage) -> None:
    """Advance far enough that winners R1/R2 are decided and R3 is under way."""
    for _ in range(MID_BRACKET_STEPS):
        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
    db.refresh(stage)
    state = (stage.config or {}).get("me_state") or {}
    assert int(state.get("current_wave_index", 0)) >= 2
    assert any(key.startswith("W-R2-M") for key in state.get("slot_winners") or {})


def _bulk_sim_to_stage_end(db, stage) -> int:
    """Loop simulate_bracket_round like the milestone bulk sim; fail on no-progress."""
    previous_snapshot = None
    for step in range(MAX_BULK_STEPS):
        db.refresh(stage)
        if stage.status == "complete":
            return step
        payload = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert not payload.get("stuck"), f"bracket reported stuck at step {step}: {payload}"
        state = (stage.config or {}).get("me_state") or {}
        snapshot = (
            int(state.get("current_wave_index", 0)),
            len(state.get("slot_winners") or {}),
            int(payload.get("games") or 0),
        )
        if payload.get("games") == 0 and not payload.get("round_complete"):
            assert snapshot != previous_snapshot, (
                f"bulk sim made no progress at step {step}: {snapshot}"
            )
        previous_snapshot = snapshot
    raise AssertionError(f"stage did not complete within {MAX_BULK_STEPS} bulk steps")


def test_world_cup_stage3_bulk_sim_from_mid_bracket_completes() -> None:
    """Bulk sim from mid-bracket must reach a champion without stalling."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_wc_style_bracket(db)
        _sim_to_mid_bracket(db, stage)
        _bulk_sim_to_stage_end(db, stage)
        db.refresh(stage)
        assert stage.status == "complete"
        assert (stage.config or {}).get("me_state", {}).get("champion_team_id") is not None
    finally:
        db.close()


def test_world_cup_stage3_bulk_sim_survives_startup_repairs_mid_bracket() -> None:
    """Startup repairs (refresh_reseed_slot_teams) mid-bracket must keep played
    results and leave the bracket able to bulk sim to completion."""
    from backend.sim.multi_elim_sim import ensure_multi_elim_config, refresh_reseed_slot_teams

    seed_database()
    db = SessionLocal()
    try:
        stage = _create_wc_style_bracket(db)
        _sim_to_mid_bracket(db, stage)

        state_before = (stage.config or {}).get("me_state") or {}
        winners_before = dict(state_before.get("slot_winners") or {})
        winners_games_before = {
            row.id
            for row in db.scalars(
                select(TournamentGame).where(TournamentGame.stage_id == stage.id)
            ).all()
            if (row.bracket_slot or "").startswith("W-")
        }
        assert winners_before, "expected decided slots mid-bracket"

        # Plain: mimic what backend startup repairs do to in-progress brackets.
        blueprint = ensure_multi_elim_config(db, stage)
        refresh_reseed_slot_teams(db, stage, blueprint, stage.config or {})
        repair_stuck_bracket_stages(db)
        db.commit()
        db.refresh(stage)

        state_after = (stage.config or {}).get("me_state") or {}
        winners_after = dict(state_after.get("slot_winners") or {})
        for slot_key, winner_id in winners_before.items():
            assert winners_after.get(slot_key) == winner_id, (
                f"repair lost decided result for {slot_key}"
            )
        winners_games_after = {
            row.id
            for row in db.scalars(
                select(TournamentGame).where(TournamentGame.stage_id == stage.id)
            ).all()
            if (row.bracket_slot or "").startswith("W-")
        }
        assert winners_games_before <= winners_games_after, "repair deleted winners-bracket games"

        _bulk_sim_to_stage_end(db, stage)
        db.refresh(stage)
        assert stage.status == "complete"
        assert (stage.config or {}).get("me_state", {}).get("champion_team_id") is not None
    finally:
        db.close()
