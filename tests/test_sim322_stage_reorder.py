"""SIM-322: reorder tournament stages by id without colliding on stage_number.

A legal reorder keeps groups and games on the stage row that owned them.
Only stage_number and number pointers change. The unique constraint
uq_stage_number_per_tournament must not fire.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from backend.creation import create_tournament_from_payload, update_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    BerthRecipe,
    Game,
    Nation,
    QualifierSpot,
    Team,
    TournamentAdvancementRule,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)
from backend.qualifier_targets import SELF_SERIES_KEY
from backend.seed import seed_database


def _cup_payload(name: str, nation_ids: list[int]) -> dict:
    return {
        "name": name,
        "type": "international",
        "team_source": "national",
        "season": 2097,
        "phase": "intl_phase_i",
        "entry_config": {"nation_ids": nation_ids},
        "abbreviation": "R322",
        "stages": [
            {
                "stage_number": 1,
                "name": "Pool",
                "format": "pool_play",
                "status": "pending",
                "config": {"games_per_pair": 1, "groups": [{"name": "Group A"}]},
                "groups": [{"name": "Group A"}],
                "advancement_rules": [
                    {"from_group": None, "qualifier_type": "top_n", "spots": 2, "to_stage": 2},
                ],
            },
            {
                "stage_number": 2,
                "name": "Knockout",
                "format": "single_elim",
                "status": "pending",
                "config": {"team_count": 4, "seeded": True, "default_games": 1},
                "groups": [],
                "advancement_rules": [
                    {"qualifier_type": "winner", "spots": 1, "to_stage": 3},
                ],
            },
            {
                "stage_number": 3,
                "name": "Final",
                "format": "single_elim",
                "status": "pending",
                "config": {"team_count": 2, "seeded": True, "default_games": 1},
                "groups": [],
                "advancement_rules": [],
            },
        ],
    }


def _stages_by_name(db, tournament_id: int) -> dict[str, TournamentStage]:
    rows = db.scalars(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament_id)
        .order_by(TournamentStage.stage_number)
    ).all()
    return {row.name: row for row in rows}


def _stage_body(stage: TournamentStage, stage_number: int, rules: list[dict], groups: list[dict] | None = None) -> dict:
    return {
        "id": stage.id,
        "stage_number": stage_number,
        "name": stage.name,
        "format": stage.format,
        "status": stage.status or "pending",
        "config": stage.config or {},
        "groups": groups if groups is not None else [],
        "advancement_rules": rules,
    }


def _create_cup(db, name: str):
    nation_ids = list(db.scalars(select(Nation.id).order_by(Nation.id).limit(4)))
    assert len(nation_ids) >= 2
    tournament = create_tournament_from_payload(db, _cup_payload(name, nation_ids[:2]))
    db.flush()
    return tournament, nation_ids[0]


def test_reorder_three_stage_cup_both_directions_keeps_stage_identity() -> None:
    """Knockout moves up, then down. Groups stay on the pool row. Pointers follow."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, nation_id = _create_cup(db, "SIM322 Reorder Cup")
        original = _stages_by_name(db, tournament.id)
        pool_id = original["Pool"].id
        knockout_id = original["Knockout"].id
        final_id = original["Final"].id

        # Knockout up: Knockout, Pool, Final. Pool still advances to knockout. Knockout still to final.
        update_tournament_from_payload(
            db,
            tournament.id,
            {
                "stages": [
                    _stage_body(original["Knockout"], 1, [{"qualifier_type": "winner", "spots": 1, "to_stage": 3}]),
                    _stage_body(
                        original["Pool"],
                        2,
                        [{"from_group": None, "qualifier_type": "top_n", "spots": 2, "to_stage": 1}],
                        [{"name": "Group A"}],
                    ),
                    _stage_body(original["Final"], 3, []),
                ],
                "qualifier_spots": [
                    {
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                        "target_series_key": SELF_SERIES_KEY,
                        "edition": "this",
                        "source_stage_number": 3,
                    }
                ],
                "berth_recipes": [
                    {
                        "kind": "champion",
                        "edition": "this",
                        "target_series_key": SELF_SERIES_KEY,
                        "source_stage_number": 1,
                        "spots": 1,
                    }
                ],
                "host_sites": [
                    {"nation_id": nation_id, "stage_scope": "stage", "stage_number": 2},
                ],
            },
        )
        db.flush()

        moved_up = _stages_by_name(db, tournament.id)
        assert [moved_up["Knockout"].stage_number, moved_up["Pool"].stage_number, moved_up["Final"].stage_number] == [1, 2, 3]
        assert moved_up["Pool"].id == pool_id
        assert moved_up["Knockout"].id == knockout_id
        assert moved_up["Final"].id == final_id
        pool_groups = db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == pool_id)).all()
        assert [group.name for group in pool_groups] == ["Group A"]
        assert db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == knockout_id)).all() == []
        pool_rule = db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == pool_id)
        ).one()
        assert pool_rule.to_stage_id == knockout_id
        knockout_rule = db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == knockout_id)
        ).one()
        assert knockout_rule.to_stage_id == final_id
        assert tournament.host_sites[0]["stage_number"] == 2
        recipes = db.scalars(select(BerthRecipe).where(BerthRecipe.source_tournament_id == tournament.id)).all()
        assert len(recipes) == 1
        assert recipes[0].source_stage_number == 1

        # Knockout down from the new order (index 0 → 2): Pool, Final, Knockout.
        current = _stages_by_name(db, tournament.id)
        update_tournament_from_payload(
            db,
            tournament.id,
            {
                "stages": [
                    _stage_body(
                        current["Pool"],
                        1,
                        [{"from_group": None, "qualifier_type": "top_n", "spots": 2, "to_stage": 3}],
                        [{"name": "Group A"}],
                    ),
                    _stage_body(current["Final"], 2, []),
                    _stage_body(current["Knockout"], 3, [{"qualifier_type": "winner", "spots": 1, "to_stage": 2}]),
                ],
                "qualifier_spots": [
                    {
                        "qualifier_type": "tournament_winner",
                        "spots": 1,
                        "target_series_key": SELF_SERIES_KEY,
                        "edition": "this",
                        "source_stage_number": 2,
                    }
                ],
                "berth_recipes": [
                    {
                        "kind": "champion",
                        "edition": "this",
                        "target_series_key": SELF_SERIES_KEY,
                        "source_stage_number": 3,
                        "spots": 1,
                    }
                ],
                "host_sites": [
                    {"nation_id": nation_id, "stage_scope": "stage", "stage_number": 1},
                ],
            },
        )
        db.flush()

        moved_down = _stages_by_name(db, tournament.id)
        assert [moved_down["Pool"].stage_number, moved_down["Final"].stage_number, moved_down["Knockout"].stage_number] == [1, 2, 3]
        assert moved_down["Pool"].id == pool_id
        assert moved_down["Knockout"].id == knockout_id
        pool_groups = db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == pool_id)).all()
        assert [group.name for group in pool_groups] == ["Group A"]
        pool_rule = db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == pool_id)
        ).one()
        assert pool_rule.to_stage_id == knockout_id
        knockout_rule = db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == knockout_id)
        ).one()
        assert knockout_rule.to_stage_id == final_id
        assert tournament.host_sites[0]["stage_number"] == 1
        recipes = db.scalars(select(BerthRecipe).where(BerthRecipe.source_tournament_id == tournament.id)).all()
        assert len(recipes) == 1
        assert recipes[0].source_stage_number == 3
        spot = db.scalars(
            select(QualifierSpot).where(
                QualifierSpot.source_tournament_id == tournament.id,
                QualifierSpot.recipe_id.is_(None),
            )
        ).one()
        assert spot.source_stage_number == 2
    finally:
        db.close()


def test_reorder_with_games_keeps_games_on_the_same_stage_row() -> None:
    """A played knockout stays that row after it becomes stage 1. No-games cups reorder the same way."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, _nation_id = _create_cup(db, "SIM322 Played Cup")
        original = _stages_by_name(db, tournament.id)
        knockout_id = original["Knockout"].id
        teams = list(db.scalars(select(Team).limit(2)).all())
        assert len(teams) == 2
        game = Game(
            season=2097,
            date=date(2097, 6, 1),
            home_team_id=teams[0].id,
            away_team_id=teams[1].id,
            home_score=1,
            away_score=0,
            status="final",
            tournament_id=tournament.id,
            game_type="tournament",
        )
        db.add(game)
        db.flush()
        link = TournamentGame(
            stage_id=knockout_id,
            game_id=game.id,
            round_number=1,
            home_team_id=teams[0].id,
            away_team_id=teams[1].id,
        )
        db.add(link)
        db.flush()

        update_tournament_from_payload(
            db,
            tournament.id,
            {
                "stages": [
                    _stage_body(original["Knockout"], 1, [{"qualifier_type": "winner", "spots": 1, "to_stage": 3}]),
                    _stage_body(
                        original["Pool"],
                        2,
                        [{"from_group": None, "qualifier_type": "top_n", "spots": 2, "to_stage": 1}],
                        [{"name": "Group A"}],
                    ),
                    _stage_body(original["Final"], 3, []),
                ],
            },
        )
        db.flush()

        knockout = db.get(TournamentStage, knockout_id)
        assert knockout is not None
        assert knockout.stage_number == 1
        assert knockout.name == "Knockout"
        saved_link = db.scalars(select(TournamentGame).where(TournamentGame.game_id == game.id)).one()
        assert saved_link.stage_id == knockout_id
        pool_groups = db.scalars(
            select(TournamentGroup).where(TournamentGroup.stage_id == original["Pool"].id)
        ).all()
        assert [group.name for group in pool_groups] == ["Group A"]
    finally:
        db.close()
