"""SIM-207: independent double-elim without grand finals (WB+LB dual advance)."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentAdvancementRule, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.sim.bracket_seeding import _by_source_group_seed_map
from backend.sim.multi_elim_bracket import (
    blueprint_for_format,
    build_independent_double_elim_blueprint,
)
from backend.sim.multi_elim_sim import (
    _champion_team_ids,
    _expected_champion_count,
    _losers_bracket_final_key,
    _me_state,
    _winners_bracket_final_key,
    advance_wb_and_lb_enabled,
    ensure_multi_elim_config,
)
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def test_independent_16x8_no_gf_blueprint() -> None:
    blueprint = build_independent_double_elim_blueprint(
        bracket_count=16,
        teams_per_bracket=8,
        opening_seed_allocation="contiguous",
        no_grand_finals=True,
    )
    assert blueprint.team_count == 128
    assert blueprint.grand_final_slots == []
    assert not any("GF-" in key for key in blueprint.slots)
    assert any(key.startswith("B0-W-") for key in blueprint.slots)
    assert any(key.startswith("B15-L-") for key in blueprint.slots)

    # Contiguous: bracket 0 owns seeds 1–8
    b0_seeds = {
        source.seed
        for key, slot in blueprint.slots.items()
        if key.startswith("B0-")
        for source in (slot.source_a, slot.source_b)
        if source.kind == "seed" and source.seed is not None
    }
    assert b0_seeds == set(range(1, 9))


def test_blueprint_for_format_honors_no_grand_finals() -> None:
    blueprint = blueprint_for_format(
        "double_elim",
        128,
        independent_bracket_count=16,
        teams_per_bracket=8,
        opening_seed_allocation="contiguous",
        no_grand_finals=True,
    )
    assert blueprint.grand_final_slots == []
    assert _expected_champion_count(
        {
            "independent_bracket_count": 16,
            "no_grand_finals": True,
        }
    ) == 32


def test_existing_6x4_gf_independent_brackets_unchanged() -> None:
    blueprint = build_independent_double_elim_blueprint(bracket_count=6, teams_per_bracket=4)
    assert len(blueprint.grand_final_slots) == 12
    assert any(key.endswith("GF-M1") for key in blueprint.slots)


def test_by_source_group_seed_map_is_contiguous_per_group() -> None:
    class _Entry:
        def __init__(self, team_id: int, group_id: int, entry_id: int):
            self.team_id = team_id
            self.group_id = group_id
            self.id = entry_id

    selected = [
        (_Entry(101, 10, 1), 1),
        (_Entry(102, 10, 2), 2),
        (_Entry(201, 20, 3), 1),
        (_Entry(202, 20, 4), 2),
    ]
    seed_map = _by_source_group_seed_map(selected, start_seed=1)
    assert seed_map == {101: 1, 102: 2, 201: 3, 202: 4}


def _create_no_gf_independent_stage(db, *, bracket_count: int = 2) -> TournamentStage:
    teams = db.scalars(select(Team).order_by(Team.id).limit(bracket_count * 4)).all()
    assert len(teams) == bracket_count * 4
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "No GF Dual Advance",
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
                        "independent_bracket_count": bracket_count,
                        "teams_per_bracket": 4,
                        "no_grand_finals": True,
                        "advance_wb_and_lb": True,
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
                            "spots": bracket_count * 2,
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


def test_no_gf_independent_brackets_record_two_champions_each() -> None:
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_no_gf_independent_stage(db, bracket_count=2)
        assert advance_wb_and_lb_enabled(stage.config or {})
        blueprint = ensure_multi_elim_config(db, stage)
        assert blueprint.grand_final_slots == []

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
        assert len(champions) == 4
        assert _expected_champion_count(config) == 4

        for prefix in ("B0-", "B1-"):
            wr = state["slot_winners"][_winners_bracket_final_key(blueprint, prefix)]
            lr = state["slot_winners"][_losers_bracket_final_key(blueprint, "L", prefix)]
            assert int(wr) in champions
            assert int(lr) in champions
            assert int(wr) != int(lr)

        assert not any("GF-" in key for key in (state.get("slot_winners") or {}))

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
        assert len(advanced) == 4
        rule = db.scalar(
            select(TournamentAdvancementRule).where(
                TournamentAdvancementRule.from_stage_id == stage.id
            )
        )
        assert rule is not None
        assert rule.qualifier_type == "winner"
        assert int(rule.spots) == 4
    finally:
        db.close()
