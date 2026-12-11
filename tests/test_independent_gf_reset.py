"""Independent 4-team DE brackets must play GF-M2 when the LB champ wins GF-M1."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.sim.multi_elim_sim import (
    _me_state,
    _save_stage_config,
    ensure_multi_elim_config,
    repair_skipped_grand_final_resets,
    simulate_multi_elim_wave,
)
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def _create_independent_stage(db, *, bracket_count: int = 2) -> TournamentStage:
    teams = db.scalars(select(Team).order_by(Team.id).limit(bracket_count * 4)).all()
    assert len(teams) == bracket_count * 4
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "Independent GF Reset",
            "type": "international",
            "team_source": "national",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Playoff Brackets",
                    "format": "double_elim",
                    "config": {
                        "team_count": bracket_count * 4,
                        "seeded": True,
                        "default_games": 1,
                        "grand_final_games": 1,
                        "independent_bracket_count": bracket_count,
                        "teams_per_bracket": 4,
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
    db.commit()
    initialize_stage(db, stage.id)
    db.commit()
    db.refresh(stage)
    return stage


def _prefixes(stage: TournamentStage) -> list[str]:
    count = int((stage.config or {}).get("independent_bracket_count") or 0)
    return [f"B{index}-" for index in range(count)]


def _run_until_semifinals_done(db, stage: TournamentStage) -> None:
    """Advance until every bracket has WR and LR finals decided (GF1 not yet)."""
    prefixes = _prefixes(stage)
    for _ in range(40):
        db.refresh(stage)
        winners = ((stage.config or {}).get("me_state") or {}).get("slot_winners") or {}
        if all(
            f"{prefix}W-R2-M1" in winners and f"{prefix}L-R2-M1" in winners for prefix in prefixes
        ):
            # Stop before GF1 is decided so we can force outcomes.
            if any(f"{prefix}GF-M1" not in winners for prefix in prefixes):
                return
            return
        if stage.status == "complete":
            raise AssertionError("stage completed before GF setup")
        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
    raise AssertionError("failed to reach winners/losers finals")


def test_independent_brackets_play_gf2_when_lb_wins_gf1() -> None:
    """LB GF1 win in one bracket schedules GF2; WB GF1 win in another crowns immediately."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_independent_stage(db, bracket_count=2)
        _run_until_semifinals_done(db, stage)
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = _me_state(config)

        wr0 = int(state["slot_winners"]["B0-W-R2-M1"])
        lr0 = int(state["slot_winners"]["B0-L-R2-M1"])
        wr1 = int(state["slot_winners"]["B1-W-R2-M1"])
        lr1 = int(state["slot_winners"]["B1-L-R2-M1"])

        # Place both brackets on the GF-M1 wave with forced outcomes:
        # B0 → LB wins (needs reset), B1 → WB wins (no reset).
        waves = config.get("me_waves") or blueprint.waves
        gf1_index = next(i for i, wave in enumerate(waves) if "B0-GF-M1" in wave)
        state["current_wave_index"] = gf1_index
        state["slot_teams"]["B0-GF-M1"] = [wr0, lr0]
        state["slot_teams"]["B1-GF-M1"] = [wr1, lr1]
        state["slot_winners"].pop("B0-GF-M1", None)
        state["slot_winners"].pop("B1-GF-M1", None)
        state["slot_winners"].pop("B0-GF-M2", None)
        state["slot_winners"].pop("B1-GF-M2", None)
        state["champion_team_ids"] = []
        state["champion_team_id"] = None
        state["grand_final_reset_needed_by_prefix"] = {}
        state.pop("grand_final_reset_prepared_by_prefix", None)
        config["series_wins"] = {
            **{
                key: value
                for key, value in (config.get("series_wins") or {}).items()
                if not key.endswith(("GF-M1", "GF-M2"))
            },
            "B0-GF-M1": {str(lr0): 1, str(wr0): 0},
            "B1-GF-M1": {str(wr1): 1, str(lr1): 0},
        }
        stage.status = "in_progress"
        flag_modified(stage, "config")
        _save_stage_config(stage, config)
        db.commit()

        # Delete any already-scheduled GF games so the wave re-processes from series_wins.
        for game in db.scalars(
            select(TournamentGame).where(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot.in_(
                    ["B0-GF-M1", "B1-GF-M1", "B0-GF-M2", "B1-GF-M2"]
                ),
            )
        ).all():
            db.delete(game)
        db.commit()

        # First wave call consumes decided GF1 series and flags B0 reset / crowns B1.
        simulate_multi_elim_wave(db, stage, write_logs=False)
        db.commit()
        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert state.get("slot_winners", {}).get("B0-GF-M1") == lr0
        assert state.get("slot_winners", {}).get("B1-GF-M1") == wr1
        assert (state.get("grand_final_reset_needed_by_prefix") or {}).get("B0-") is True
        assert int(wr1) in {int(c) for c in (state.get("champion_team_ids") or [])}
        assert int(lr0) not in {int(c) for c in (state.get("champion_team_ids") or [])}

        # Next wave(s) should schedule and complete B0-GF-M2; B1-GF-M2 stays unused.
        for _ in range(8):
            db.refresh(stage)
            state = (stage.config or {}).get("me_state") or {}
            if state.get("slot_winners", {}).get("B0-GF-M2") is not None and stage.status == "complete":
                break
            simulate_multi_elim_wave(db, stage, write_logs=False)
            db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert state.get("slot_winners", {}).get("B0-GF-M2") is not None
        assert set(state.get("slot_teams", {}).get("B0-GF-M2") or []) == {wr0, lr0}
        gf2_games = db.scalars(
            select(TournamentGame).where(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot == "B0-GF-M2",
            )
        ).all()
        assert gf2_games
        # Unused reset slot for B1 must not have been required.
        assert not (state.get("grand_final_reset_needed_by_prefix") or {}).get("B1-")
        champions = {int(c) for c in (state.get("champion_team_ids") or [])}
        assert len(champions) == 2
        assert int(state["slot_winners"]["B0-GF-M2"]) in champions
        assert wr1 in champions
        assert stage.status == "complete"
    finally:
        db.close()


def test_repair_skipped_independent_gf_reset_queues_gf2() -> None:
    """In-progress stages that wrongly crowned an LB GF1 winner get a reset queued."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_independent_stage(db, bracket_count=2)
        _run_until_semifinals_done(db, stage)
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = _me_state(config)
        wr0 = int(state["slot_winners"]["B0-W-R2-M1"])
        lr0 = int(state["slot_winners"]["B0-L-R2-M1"])
        state["slot_teams"]["B0-GF-M1"] = [wr0, lr0]
        state["slot_winners"]["B0-GF-M1"] = lr0
        config.setdefault("series_wins", {})["B0-GF-M1"] = {str(lr0): 1, str(wr0): 0}
        # Emulate the old bug: crown LB immediately with no reset flag.
        state["champion_team_ids"] = [lr0]
        state["champion_team_id"] = None
        state["grand_final_reset_needed_by_prefix"] = {}
        stage.status = "in_progress"
        flag_modified(stage, "config")
        _save_stage_config(stage, config)
        db.commit()

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        assert repair_skipped_grand_final_resets(db, stage, blueprint, config) is True
        db.commit()
        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert state["grand_final_reset_needed_by_prefix"].get("B0-") is True
        assert lr0 not in {int(c) for c in (state.get("champion_team_ids") or [])}
        assert set(state["slot_teams"]["B0-GF-M2"]) == {lr0, wr0}
    finally:
        db.close()
