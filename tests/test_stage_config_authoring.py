"""FILE GUIDE
SIM-24: create + update tournament stages using the structured-form config
payloads for every stage format (pool_play, swiss, single/double/triple elim,
best_of_series). Mirrors CreateTournament / EditTournament authoring output.
"""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload, update_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Nation, TournamentGroup, TournamentStage
from backend.seed import seed_database


# ---------------------------------------------------------------------------
# Structured form config fixtures (same shapes buildStageConfig emits)
# ---------------------------------------------------------------------------

FORMAT_STAGE_SPECS = {
    "pool_play": {
        "name": "Pools",
        "format": "pool_play",
        "config": {
            "games_per_pair": 2,
            "groups": [{"name": "Group A"}, {"name": "Group B"}],
        },
        "groups": [{"name": "Group A"}, {"name": "Group B"}],
    },
    "swiss": {
        "name": "Swiss",
        "format": "swiss",
        "config": {"rounds": 5, "groups": [{"name": "Swiss A"}]},
        "groups": [{"name": "Swiss A"}],
    },
    "single_elim": {
        "name": "Single Elim",
        "format": "single_elim",
        "config": {
            "team_count": 8,
            "seeded": True,
            "default_games": 1,
            "rounds": [
                {"round": 1, "games": 3},
                {"round": 2, "games": 5},
                {"round": 3, "games": 7},
            ],
        },
        "groups": [],
    },
    "double_elim": {
        "name": "Double Elim",
        "format": "double_elim",
        "config": {
            "team_count": 8,
            "seeded": True,
            "default_games": 1,
            "rounds": [{"round": 1, "games": 3}, {"round": 2, "games": 5}],
        },
        "groups": [],
    },
    "triple_elim": {
        "name": "Triple Elim",
        "format": "triple_elim",
        "config": {"team_count": 8, "seeded": True, "default_games": 7},
        "groups": [],
    },
    "best_of_series": {
        "name": "Series",
        "format": "best_of_series",
        "config": {"matchups": [{"games": 7}]},
        "groups": [],
    },
}


def _base_payload(name: str, stage_spec: dict, nation_ids: list[int]) -> dict:
    return {
        "name": name,
        "type": "international",
        "team_source": "national",
        "season": 2097,
        "phase": "intl_phase_i",
        "entry_config": {"nation_ids": nation_ids},
        "stages": [
            {
                "stage_number": 1,
                "name": stage_spec["name"],
                "format": stage_spec["format"],
                "status": "pending",
                "config": stage_spec["config"],
                "groups": stage_spec["groups"],
                "advancement_rules": [],
            }
        ],
    }


def _assert_config_shape(format_name: str, config: dict) -> None:
    if format_name == "pool_play":
        assert config.get("games_per_pair") == 2
        assert [g["name"] for g in config.get("groups") or []] == ["Group A", "Group B"]
    elif format_name == "swiss":
        assert config.get("rounds") == 5
        assert [g["name"] for g in config.get("groups") or []] == ["Swiss A"]
    elif format_name == "single_elim":
        assert config.get("team_count") == 8
        assert config.get("seeded") is True
        assert config.get("rounds") == [
            {"round": 1, "games": 3},
            {"round": 2, "games": 5},
            {"round": 3, "games": 7},
        ]
    elif format_name == "double_elim":
        assert config.get("team_count") == 8
        assert config.get("rounds") == [{"round": 1, "games": 3}, {"round": 2, "games": 5}]
    elif format_name == "triple_elim":
        assert config.get("team_count") == 8
        assert config.get("default_games") == 7
    elif format_name == "best_of_series":
        assert config.get("matchups") == [{"games": 7}]
    else:
        raise AssertionError(f"unknown format {format_name}")


# ---------------------------------------------------------------------------
# Create path (mirrors CreateTournament payload)
# ---------------------------------------------------------------------------

def test_create_tournament_structured_config_all_formats() -> None:
    """POST-shaped payloads for every stage format should persist config keys."""
    seed_database()
    db = SessionLocal()
    try:
        nation_ids = list(db.scalars(select(Nation.id).order_by(Nation.id).limit(4)))
        assert len(nation_ids) >= 2

        for format_name, stage_spec in FORMAT_STAGE_SPECS.items():
            tournament = create_tournament_from_payload(
                db,
                _base_payload(f"SIM24 Create {format_name}", stage_spec, nation_ids[:2]),
            )
            db.flush()
            stage = db.scalars(
                select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
            ).one()
            assert stage.format == format_name
            _assert_config_shape(format_name, stage.config or {})
            if format_name in {"pool_play", "swiss"}:
                group_names = [g.name for g in stage.groups]
                expected = [g["name"] for g in stage_spec["groups"]]
                assert group_names == expected
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Edit path (mirrors EditTournament stagesToPayload after field edits)
# ---------------------------------------------------------------------------

def test_edit_tournament_structured_config_all_formats() -> None:
    """PATCH-shaped updates should rewrite stage config for every format."""
    seed_database()
    db = SessionLocal()
    try:
        nation_ids = list(db.scalars(select(Nation.id).order_by(Nation.id).limit(4)))
        assert len(nation_ids) >= 2

        # Start as pool_play, then rotate through each format like the Edit form.
        created = create_tournament_from_payload(
            db,
            _base_payload("SIM24 Edit Base", FORMAT_STAGE_SPECS["pool_play"], nation_ids[:2]),
        )
        db.flush()
        tournament_id = created.id

        for format_name, stage_spec in FORMAT_STAGE_SPECS.items():
            updated = update_tournament_from_payload(
                db,
                tournament_id,
                {
                    "name": f"SIM24 Edit {format_name}",
                    "type": "international",
                    "team_source": "national",
                    "season": 2097,
                    "phase": "intl_phase_i",
                    "entry_config": {"nation_ids": nation_ids[:2]},
                    "stages": [
                        {
                            "stage_number": 1,
                            "name": stage_spec["name"],
                            "format": stage_spec["format"],
                            "status": "pending",
                            "config": stage_spec["config"],
                            "groups": stage_spec["groups"],
                            "advancement_rules": [],
                        }
                    ],
                },
            )
            db.flush()
            stage = db.scalars(
                select(TournamentStage).where(TournamentStage.tournament_id == updated.id)
            ).one()
            assert stage.format == format_name
            _assert_config_shape(format_name, stage.config or {})
    finally:
        db.close()


def test_edit_preserves_runtime_config_keys_when_reauthoring() -> None:
    """Authoring-managed keys update while runtime extras can still be posted through."""
    seed_database()
    db = SessionLocal()
    try:
        nation_ids = list(db.scalars(select(Nation.id).order_by(Nation.id).limit(2)))
        created = create_tournament_from_payload(
            db,
            _base_payload("SIM24 Runtime Extra", FORMAT_STAGE_SPECS["single_elim"], nation_ids),
        )
        db.flush()
        stage = db.scalars(
            select(TournamentStage).where(TournamentStage.tournament_id == created.id)
        ).one()
        stage.config = {
            **(stage.config or {}),
            "series_wins": {"1": {"10": 2, "11": 1}},
            "slot_meta": {"1": {"label": "QF"}},
        }
        db.flush()

        update_tournament_from_payload(
            db,
            created.id,
            {
                "name": "SIM24 Runtime Extra",
                "type": "international",
                "team_source": "national",
                "season": 2097,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": nation_ids},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Single Elim",
                        "format": "single_elim",
                        "status": "pending",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "rounds": [{"round": 1, "games": 3}],
                            "series_wins": {"1": {"10": 2, "11": 1}},
                            "slot_meta": {"1": {"label": "QF"}},
                        },
                        "groups": [],
                        "advancement_rules": [],
                    }
                ],
            },
        )
        db.flush()
        stage = db.scalars(
            select(TournamentStage).where(TournamentStage.tournament_id == created.id)
        ).one()
        assert stage.config["rounds"] == [{"round": 1, "games": 3}]
        assert stage.config["series_wins"] == {"1": {"10": 2, "11": 1}}
        assert stage.config["slot_meta"] == {"1": {"label": "QF"}}
    finally:
        db.close()


def test_edit_drops_groups_removed_from_the_stage() -> None:
    """A leftover group (for example a Swiss group on a pool stage) is deleted on save."""
    seed_database()
    db = SessionLocal()
    try:
        nation_ids = list(db.scalars(select(Nation.id).order_by(Nation.id).limit(2)))
        created = create_tournament_from_payload(
            db,
            _base_payload("SIM24 Drop Group", FORMAT_STAGE_SPECS["pool_play"], nation_ids),
        )
        db.flush()
        stage = db.scalars(
            select(TournamentStage).where(TournamentStage.tournament_id == created.id)
        ).one()
        db.add(TournamentGroup(stage_id=stage.id, name="WWF Swiss"))
        db.flush()

        update_tournament_from_payload(
            db,
            created.id,
            {
                "name": "SIM24 Drop Group",
                "type": "international",
                "team_source": "national",
                "season": 2097,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": nation_ids},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pools",
                        "format": "pool_play",
                        "status": "pending",
                        "config": {
                            "games_per_pair": 2,
                            "groups": [{"name": "Group A"}, {"name": "Group B"}],
                        },
                        "groups": [{"name": "Group A"}, {"name": "Group B"}],
                        "advancement_rules": [],
                    }
                ],
            },
        )
        db.flush()
        names = list(
            db.scalars(
                select(TournamentGroup.name)
                .where(TournamentGroup.stage_id == stage.id)
                .order_by(TournamentGroup.name)
            ).all()
        )
        assert names == ["Group A", "Group B"]
    finally:
        db.close()
