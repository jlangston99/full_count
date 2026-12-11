"""Parallel best-of series → next-stage advancement (WC 3rd-place playoffs)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    Team,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGroup,
    TournamentStage,
)
from backend.seed import seed_database
from backend.sim.tournament_engine import (
    _ensure_best_of_series_groups,
    repair_best_of_series_group_advancement,
    simulate_pool_stage,
)


def test_best_of_series_group_advance_fills_loser_pool() -> None:
    """Three parallel series: winners → bracket, losers → pool (stage 2→3)."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(6)).all()
        assert len(teams) == 6
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "BoS Group Advance",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_iii",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "3rd Place Playoffs",
                        "format": "best_of_series",
                        "config": {"matchups": [{"games": 1}]},
                        "advancement_rules": [],
                    },
                    {
                        "stage_number": 2,
                        "name": "Final Spot Qualifier",
                        "format": "pool_play",
                        "config": {"games_per_pair": 1, "groups": [{"name": "Group A"}]},
                        "advancement_rules": [
                            {"qualifier_type": "top_n", "spots": 1, "to_stage": 3},
                        ],
                    },
                    {
                        "stage_number": 3,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {"team_count": 4, "default_games": 1},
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

        groups = []
        for name in ("Group A", "Group B", "Group C"):
            group = TournamentGroup(stage_id=stage1.id, name=name)
            db.add(group)
            groups.append(group)
        db.flush()

        # Intentionally leave group_id unset — the live-save failure mode.
        for team in teams:
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage1.id,
                    group_id=None,
                    team_id=team.id,
                    seed=3,
                    status="active",
                )
            )
        for group in groups:
            db.add(
                TournamentAdvancementRule(
                    from_stage_id=stage1.id,
                    to_stage_id=stage3.id,
                    from_group_id=group.id,
                    qualifier_type="top_n",
                    spots=1,
                )
            )
            db.add(
                TournamentAdvancementRule(
                    from_stage_id=stage1.id,
                    to_stage_id=stage2.id,
                    from_group_id=group.id,
                    qualifier_type="rank_n",
                    spots=2,
                )
            )
        stage1.config = {
            "matchups": [{"games": 1}],
            "series_wins": {
                "S1": {str(teams[0].id): 1, str(teams[1].id): 0},
                "S2": {str(teams[2].id): 1, str(teams[3].id): 0},
                "S3": {str(teams[4].id): 1, str(teams[5].id): 0},
            },
        }
        flag_modified(stage1, "config")
        stage1.status = "complete"
        # Ghost-empty destination like the live save.
        stage2.status = "complete"
        db.commit()

        assert repair_best_of_series_group_advancement(db)
        db.commit()

        stage2_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id))
        )
        stage3_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage3.id))
        )
        assert len(stage2_entries) == 3
        assert {e.team_id for e in stage2_entries} == {teams[1].id, teams[3].id, teams[5].id}
        assert len(stage3_entries) == 3
        assert {e.team_id for e in stage3_entries} == {teams[0].id, teams[2].id, teams[4].id}
        db.refresh(stage2)
        assert stage2.status == "pending"
    finally:
        db.close()


def test_empty_pool_does_not_ghost_complete() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Empty Pool Guard",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_iii",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Waiting Pool",
                        "format": "pool_play",
                        "config": {"games_per_pair": 1, "groups": [{"name": "Group A"}]},
                        "advancement_rules": [],
                    }
                ],
            },
        )
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        result = simulate_pool_stage(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert result.get("waiting_for_entries") is True
        assert stage.status != "complete"
    finally:
        db.close()


def test_ensure_best_of_series_groups_maps_series_slots() -> None:
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(4)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "BoS Group Map",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_iii",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Series",
                        "format": "best_of_series",
                        "config": {
                            "matchups": [{"games": 1}],
                            "series_wins": {
                                "S1": {str(teams[0].id): 1, str(teams[1].id): 0},
                                "S2": {str(teams[2].id): 1, str(teams[3].id): 0},
                            },
                        },
                        "advancement_rules": [],
                    }
                ],
            },
        )
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        groups = []
        for name in ("Group A", "Group B"):
            group = TournamentGroup(stage_id=stage.id, name=name)
            db.add(group)
            groups.append(group)
        db.flush()
        for team in teams:
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=1,
                    status="active",
                )
            )
        db.commit()
        db.refresh(stage)
        _ensure_best_of_series_groups(db, stage)
        db.commit()
        by_team = {
            e.team_id: e.group_id
            for e in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))
        }
        assert by_team[teams[0].id] == groups[0].id
        assert by_team[teams[1].id] == groups[0].id
        assert by_team[teams[2].id] == groups[1].id
        assert by_team[teams[3].id] == groups[1].id
    finally:
        db.close()
