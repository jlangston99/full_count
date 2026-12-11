"""SIM-265: stage-to-stage advancement fixes (Worldwide Fight / bracket winners)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentAdvancementRule, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.sim.multi_elim_sim import ensure_multi_elim_config
from backend.sim.tournament_engine import (
    initialize_stage,
    repair_best_of_series_group_advancement,
    simulate_bracket_round,
)


def _create_three_stage_independent_fixture(
    db,
    *,
    stage_format: str = "single_elim",
    bracket_count: int = 2,
    winner_spots: int = 1,
) -> tuple[TournamentStage, TournamentStage, TournamentStage]:
    teams_per_bracket = 4
    team_count = bracket_count * teams_per_bracket
    teams = db.scalars(select(Team).order_by(Team.id).limit(team_count)).all()
    assert len(teams) == team_count
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "SIM-265 Independent Advance",
            "type": "international",
            "team_source": "national",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Opening Pool",
                    "format": "pool_play",
                    "config": {"games_per_pair": 1, "groups": [{"name": "Pool A"}]},
                    "groups": [{"name": "Pool A"}],
                    "advancement_rules": [{"qualifier_type": "top_n", "spots": team_count, "to_stage": 2}],
                },
                {
                    "stage_number": 2,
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
                            "qualifier_type": "winner",
                            "spots": winner_spots,
                            "to_stage": 3,
                        }
                    ],
                },
                {
                    "stage_number": 3,
                    "name": "Final Bracket",
                    "format": "single_elim",
                    "config": {"team_count": bracket_count, "seeded": True, "default_games": 1},
                    "groups": [],
                    "advancement_rules": [],
                },
            ],
        },
    )
    stage1 = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 1,
        )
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
    assert stage1 and stage2 and stage3
    for index, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage2.id,
                team_id=team.id,
                seed=index,
                status="active",
            )
        )
    db.commit()
    initialize_stage(db, stage2.id)
    db.commit()
    return stage1, stage2, stage3


def test_independent_bracket_winner_spots_one_still_fills_stage_3() -> None:
    seed_database()
    db = SessionLocal()
    try:
        _, stage2, stage3 = _create_three_stage_independent_fixture(
            db, bracket_count=4, winner_spots=1
        )
        ensure_multi_elim_config(db, stage2)

        for _ in range(40):
            db.refresh(stage2)
            if stage2.status == "complete":
                break
            simulate_bracket_round(db, stage2.id, write_logs=False)
            db.commit()
        db.refresh(stage2)
        assert stage2.status == "complete"

        advanced = db.scalars(
            select(TournamentEntry).where(TournamentEntry.stage_id == stage3.id)
        ).all()
        assert len(advanced) == 4
    finally:
        db.close()


def test_top_n_ungrouped_bracket_does_not_select_zero() -> None:
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(4)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Ungrouped Bracket Top N",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "single_elim",
                        "config": {"team_count": 4, "seeded": True, "default_games": 1},
                        "groups": [],
                        "advancement_rules": [
                            {"qualifier_type": "top_n", "spots": 1, "to_stage": 2},
                        ],
                    },
                    {
                        "stage_number": 2,
                        "name": "Next",
                        "format": "single_elim",
                        "config": {"team_count": 1, "seeded": True, "default_games": 1},
                        "groups": [],
                        "advancement_rules": [],
                    },
                ],
            },
        )
        stage1 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        stage2 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        assert stage1 and stage2
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage1.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage1.id)
        db.commit()

        for _ in range(20):
            db.refresh(stage1)
            if stage1.status == "complete":
                break
            simulate_bracket_round(db, stage1.id, write_logs=False)
            db.commit()
        db.refresh(stage1)
        assert stage1.status == "complete"

        advanced = db.scalars(
            select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)
        ).all()
        assert len(advanced) == 1
    finally:
        db.close()


def test_play_in_winner_qualifier_advances_round_winners() -> None:
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Play-in Winner Advance",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Play-in",
                        "format": "single_elim",
                        "config": {
                            "team_count": 4,
                            "seeded": True,
                            "default_games": 1,
                            "advance_after_round": 1,
                        },
                        "groups": [],
                        "advancement_rules": [
                            {"qualifier_type": "winner", "spots": 2, "to_stage": 2},
                        ],
                    },
                    {
                        "stage_number": 2,
                        "name": "Championship",
                        "format": "single_elim",
                        "config": {"team_count": 2, "seeded": True, "default_games": 1},
                        "groups": [],
                    },
                ],
            },
        )
        play_in = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        championship = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        assert play_in and championship
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=play_in.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()

        for _ in range(20):
            db.refresh(play_in)
            if play_in.status == "complete":
                break
            simulate_bracket_round(db, play_in.id, write_logs=False)
            db.commit()
        db.refresh(play_in)
        assert play_in.status == "complete"

        championship_ids = {
            entry.team_id
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == championship.id)
            )
        }
        assert len(championship_ids) == 2
    finally:
        db.close()


def test_repair_worldwide_fight_shape_empty_stage_3() -> None:
    """Complete bracket source + ghost-empty stage 3 is repaired on load."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(8)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WorldWide Fight Repair",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Group Stage",
                        "format": "pool_play",
                        "config": {"games_per_pair": 1, "groups": [{"name": "Group A"}]},
                        "groups": [{"name": "Group A"}],
                        "advancement_rules": [],
                    },
                    {
                        "stage_number": 2,
                        "name": "Qualifying Bracket",
                        "format": "single_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "independent_bracket_count": 2,
                            "teams_per_bracket": 4,
                            "opening_seed_allocation": "contiguous",
                            "seeding": {"initial": "seed", "reseed_each_round": False},
                        },
                        "groups": [],
                        "advancement_rules": [
                            {"qualifier_type": "top_n", "spots": 2, "to_stage": 3},
                        ],
                    },
                    {
                        "stage_number": 3,
                        "name": "WWF Final Bracket",
                        "format": "triple_elim",
                        "config": {"team_count": 4, "seeded": True, "default_games": 1},
                        "groups": [],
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
        assert stage2 and stage3
        for index, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage2.id,
                    team_id=team.id,
                    seed=index,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage2.id)
        db.commit()

        for _ in range(40):
            db.refresh(stage2)
            if stage2.status == "complete":
                break
            simulate_bracket_round(db, stage2.id, write_logs=False)
            db.commit()
        db.refresh(stage2)
        assert stage2.status == "complete"

        # Simulate the live failure: stage 3 ghost-completed with zero entries.
        stage3_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage3.id))
        )
        for entry in stage3_entries:
            db.delete(entry)
        stage3.status = "complete"
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)):
            if entry.status == "advanced":
                entry.status = "active"
        db.commit()

        assert repair_best_of_series_group_advancement(db)
        db.commit()
        db.refresh(stage3)

        repaired = db.scalars(
            select(TournamentEntry).where(TournamentEntry.stage_id == stage3.id)
        ).all()
        assert len(repaired) >= 2
        assert stage3.status == "pending"
    finally:
        db.close()
