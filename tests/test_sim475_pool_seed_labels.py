"""SIM-475: historical pool-seeded brackets serialize A1/B3 labels from prior pool play."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGroup, TournamentStage
from backend.seed import reset_database, seed_database
from backend.serializers import tournament_stage_payload


def test_historical_pool_bracket_labels_use_group_place_without_stored_maps() -> None:
    """A completed-style bracket with numeric seeds still labels A1 from the prior pool table."""
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        assert len(teams) == 8
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-475 Label Cup",
                "type": "league_cup",
                "team_source": "club",
                "season": 2004,
                "phase": "offseason",
                "entry_config": {"team_ids": [team.id for team in teams]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pools",
                        "format": "pool_play",
                        "config": {
                            "groups": [{"name": "Group A"}, {"name": "Group B"}],
                            "games_per_pair": 1,
                        },
                        "groups": [{"name": "Group A"}, {"name": "Group B"}],
                    },
                    {
                        "stage_number": 2,
                        "name": "Bracket",
                        "format": "single_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "seeding": {
                                "initial": "pool_rank",
                                "pool_placement": "POOL_AVOID",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        pool_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        bracket_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        groups = list(
            db.scalars(
                select(TournamentGroup)
                .where(TournamentGroup.stage_id == pool_stage.id)
                .order_by(TournamentGroup.id)
            ).all()
        )
        assert len(groups) == 2
        for index, team in enumerate(teams):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=pool_stage.id,
                    group_id=groups[0].id if index < 4 else groups[1].id,
                    team_id=team.id,
                    seed=index + 1,
                    status="active",
                )
            )
        # Historical bracket entries kept global seeds and never stored pool maps.
        for index, team in enumerate(teams):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=bracket_stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=index + 1,
                    status="active",
                )
            )
        db.commit()

        pool_payload = tournament_stage_payload(db, pool_stage, tournament=tournament, include_games=False)
        pool_labels = {
            entry["team"]["id"]: entry["seed_label"]
            for group in pool_payload["groups"]
            for entry in group["entries"]
        }
        assert pool_labels[teams[0].id].startswith("A")
        assert pool_labels[teams[4].id].startswith("B")
        assert all(label and label[0] in {"A", "B"} and label[1:].isdigit() for label in pool_labels.values())

        bracket_payload = tournament_stage_payload(
            db, bracket_stage, tournament=tournament, include_games=False
        )
        assert (bracket_stage.config or {}).get("entry_pool_groups") in (None, {})
        labels = {row["team"]["id"]: row["seed_label"] for row in bracket_payload["entries"]}
        seeds = {row["team"]["id"]: row["seed"] for row in bracket_payload["entries"]}
        assert seeds[teams[0].id] == 1
        assert labels[teams[0].id] == pool_labels[teams[0].id]
        assert labels[teams[4].id] == pool_labels[teams[4].id]
        assert all(label and label[0] in {"A", "B"} and label[1:].isdigit() for label in labels.values())
        assert all(not str(label).startswith("#") for label in labels.values())
    finally:
        db.close()
