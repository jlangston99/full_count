"""SIM-209: independent multi-brackets for single and triple elim."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentAdvancementRule, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.sim.multi_elim_bracket import (
    blueprint_for_format,
    build_independent_single_elim_blueprint,
    build_independent_triple_elim_blueprint,
)
from backend.sim.multi_elim_sim import (
    _champion_team_ids,
    _expected_champion_count,
    _me_state,
    _winners_bracket_final_key,
    ensure_multi_elim_config,
)
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def test_independent_single_elim_blueprint_stripes_seeds() -> None:
    blueprint = build_independent_single_elim_blueprint(bracket_count=4, teams_per_bracket=4)
    assert blueprint.format == "single_elim"
    assert blueprint.team_count == 16
    assert blueprint.grand_final_slots == []
    assert not any(slot.tree != "W" for slot in blueprint.slots.values())
    assert any(key.startswith("B0-W-") for key in blueprint.slots)
    assert any(key.startswith("B3-W-") for key in blueprint.slots)
    # No cross-bracket edges
    for slot in blueprint.slots.values():
        for source in (slot.source_a, slot.source_b):
            if source.slot:
                assert source.slot.startswith(slot.key.split("-", 1)[0] + "-") or source.slot.startswith(
                    "B"
                )


def test_independent_triple_elim_blueprint_prefixes() -> None:
    blueprint = build_independent_triple_elim_blueprint(bracket_count=2, teams_per_bracket=4)
    assert blueprint.format == "triple_elim"
    assert blueprint.team_count == 8
    assert any(key.startswith("B0-L1-") for key in blueprint.slots)
    assert any(key.startswith("B1-L2-") for key in blueprint.slots)
    assert any(key.endswith("GF-M1") for key in blueprint.grand_final_slots)
    assert len(blueprint.grand_final_slots) == 10  # 5 GF slots × 2 brackets


def test_blueprint_for_format_honors_independent_se_and_te() -> None:
    se = blueprint_for_format(
        "single_elim",
        16,
        independent_bracket_count=4,
        teams_per_bracket=4,
    )
    assert se.format == "single_elim"
    assert se.team_count == 16
    assert any(key.startswith("B2-") for key in se.slots)

    te = blueprint_for_format(
        "triple_elim",
        8,
        independent_bracket_count=2,
        teams_per_bracket=4,
    )
    assert te.format == "triple_elim"
    assert te.team_count == 8
    assert any(key.startswith("B1-GF-") for key in te.slots)


def test_classic_single_elim_blueprint_unchanged_without_independent() -> None:
    blueprint = blueprint_for_format("single_elim", 8)
    assert blueprint.team_count == 8
    assert not any(key.startswith("B") for key in blueprint.slots)
    assert all(key.startswith("W-") for key in blueprint.slots)


def _create_independent_stage(db, *, stage_format: str, bracket_count: int = 2) -> TournamentStage:
    teams_per_bracket = 4
    team_count = bracket_count * teams_per_bracket
    teams = db.scalars(select(Team).order_by(Team.id).limit(team_count)).all()
    assert len(teams) == team_count
    tournament = create_tournament_from_payload(
        db,
        {
            "name": f"Independent {stage_format}",
            "type": "international",
            "team_source": "national",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Mini Brackets",
                    "format": stage_format,
                    "config": {
                        "team_count": team_count,
                        "seeded": True,
                        "default_games": 1,
                        "independent_bracket_count": bracket_count,
                        "teams_per_bracket": teams_per_bracket,
                        "opening_seed_allocation": "contiguous",
                        "seeding": {"initial": "seed", "reseed_each_round": False},
                    },
                    "groups": [],
                    "advancement_rules": [
                        {
                            "to_stage": 2,
                            "from_group": None,
                            "to_group": None,
                            "qualifier_type": "winner",
                            "spots": bracket_count,
                        }
                    ],
                },
                {
                    "stage_number": 2,
                    "name": "Next Pool",
                    "format": "pool_play",
                    "config": {"games_per_pair": 1, "groups": [{"name": "Pool A"}]},
                    "groups": [{"name": "Pool A"}],
                    "advancement_rules": [],
                },
            ],
        },
    )
    stage = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 1,
        )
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
    db.refresh(stage)
    return stage


def test_independent_single_elim_records_n_champions() -> None:
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_independent_stage(db, stage_format="single_elim", bracket_count=2)
        blueprint = ensure_multi_elim_config(db, stage)
        assert blueprint.format == "single_elim"
        assert any(key.startswith("B0-W-") for key in blueprint.slots)

        for _ in range(40):
            db.refresh(stage)
            if stage.status == "complete":
                break
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
        db.refresh(stage)
        assert stage.status == "complete"

        config = stage.config or {}
        state = _me_state(config)
        champions = _champion_team_ids(state)
        assert len(champions) == 2
        assert _expected_champion_count(config) == 2
        for prefix in ("B0-", "B1-"):
            wr = state["slot_winners"][_winners_bracket_final_key(blueprint, prefix)]
            assert int(wr) in champions

        next_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == stage.tournament_id,
                TournamentStage.stage_number == 2,
            )
        )
        assert next_stage is not None
        advanced = db.scalars(
            select(TournamentEntry).where(TournamentEntry.stage_id == next_stage.id)
        ).all()
        assert len(advanced) == 2
        rule = db.scalar(
            select(TournamentAdvancementRule).where(
                TournamentAdvancementRule.from_stage_id == stage.id
            )
        )
        assert rule is not None
        assert int(rule.spots) == 2
    finally:
        db.close()


def test_independent_triple_elim_records_n_champions() -> None:
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_independent_stage(db, stage_format="triple_elim", bracket_count=2)
        blueprint = ensure_multi_elim_config(db, stage)
        assert blueprint.format == "triple_elim"
        assert any(key.startswith("B1-L2-") for key in blueprint.slots)

        for _ in range(120):
            db.refresh(stage)
            if stage.status == "complete":
                break
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
        db.refresh(stage)
        assert stage.status == "complete"

        config = stage.config or {}
        state = _me_state(config)
        champions = _champion_team_ids(state)
        assert len(champions) == 2
        assert _expected_champion_count(config) == 2

        next_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == stage.tournament_id,
                TournamentStage.stage_number == 2,
            )
        )
        assert next_stage is not None
        advanced = db.scalars(
            select(TournamentEntry).where(TournamentEntry.stage_id == next_stage.id)
        ).all()
        assert len(advanced) == 2
    finally:
        db.close()
