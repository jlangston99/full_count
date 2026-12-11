"""World Cup stage-3 seeding from multiple rank_n advancement rules."""

from __future__ import annotations

from collections import Counter

from sqlalchemy import delete, select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    Team,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)
from backend.seed import seed_database
from backend.seed_data import world_cup_spec
from backend.sim.tournament_engine import (
    _advance_stage_entries,
    initialize_stage,
    repair_stuck_bracket_stages,
    simulate_bracket_round,
)


def test_rank_n_multi_rule_advance_assigns_unique_stage3_seeds() -> None:
    """Eight rank_n rules (2–9 × 3 groups) must yield seeds 1..24, not eight copies of 1–3."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(57)).all()
        assert len(teams) == 57
        stage2_spec = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 2)
        stage3_spec = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 3)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WC Stage2→3 Seed Continuity",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        **stage2_spec,
                        "stage_number": 2,
                        "advancement_rules": [],
                    },
                    {
                        **stage3_spec,
                        "stage_number": 3,
                        "advancement_rules": [],
                    },
                ],
            },
        )
        stage2 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        stage3 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 3,
            )
        )
        assert stage2 is not None and stage3 is not None

        db.execute(
            delete(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == stage2.id)
        )
        db.execute(delete(TournamentGroup).where(TournamentGroup.stage_id == stage2.id))
        db.flush()

        groups = []
        for name in ("Group A", "Group B", "Group C"):
            group = TournamentGroup(stage_id=stage2.id, name=name)
            db.add(group)
            groups.append(group)
        db.flush()

        for group_index, group in enumerate(groups):
            for place in range(1, 20):
                team = teams[group_index * 19 + (place - 1)]
                db.add(
                    TournamentEntry(
                        tournament_id=tournament.id,
                        stage_id=stage2.id,
                        group_id=group.id,
                        team_id=team.id,
                        seed=place,
                        status="active",
                    )
                )
        for rank in range(2, 10):
            db.add(
                TournamentAdvancementRule(
                    from_stage_id=stage2.id,
                    to_stage_id=stage3.id,
                    from_group_id=None,
                    to_group_id=None,
                    qualifier_type="rank_n",
                    spots=rank,
                )
            )
        stage2.status = "complete"
        db.commit()

        _advance_stage_entries(db, stage2)
        db.commit()

        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage3.id)).all()
        )
        assert len(entries) == 24
        seeds = sorted(entry.seed for entry in entries)
        assert seeds == list(range(1, 25)), seeds
    finally:
        db.close()


def test_repair_stuck_wc_stage3_reseeds_from_pool_ranks() -> None:
    """Unstarted stage 3 with duplicate seeds + entry_pool_ranks should get unique 1..24."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(24)).all()
        stage_spec = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 3)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WC Stage3 Duplicate Seed Repair",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [{**stage_spec, "advancement_rules": []}],
            },
        )
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        pool_ranks: dict[str, int] = {}
        for index, team in enumerate(teams):
            broken_seed = (index % 3) + 1
            pool_rank = 2 + (index // 3)
            pool_ranks[str(team.id)] = pool_rank
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=broken_seed,
                    status="active",
                )
            )
        config = dict(stage.config or {})
        config["entry_pool_ranks"] = pool_ranks
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        assert Counter(
            e.seed for e in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))
        ) == Counter({1: 8, 2: 8, 3: 8})

        assert repair_stuck_bracket_stages(db)
        db.commit()

        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)))
        seeds = sorted(entry.seed for entry in entries)
        assert seeds == list(range(1, 25))

        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)
        slot_teams = ((stage.config or {}).get("me_state") or {}).get("slot_teams") or {}
        filled = [
            teams_pair
            for teams_pair in slot_teams.values()
            if isinstance(teams_pair, list) and teams_pair[0] and teams_pair[1]
        ]
        assert len(filled) >= 6

        result = simulate_bracket_round(db, stage.id)
        db.commit()
        game_count = db.scalar(
            select(TournamentGame.id).where(TournamentGame.stage_id == stage.id).limit(1)
        )
        assert result.get("games", 0) > 0 or game_count is not None
    finally:
        db.close()
