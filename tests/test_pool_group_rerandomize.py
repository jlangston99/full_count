"""FILE GUIDE
SIM-49: pool/Swiss groups are redrawn each playing unless Keep groups is on.
Pinned config.groups[].team_ids stay put. Recurrence does not copy last year's
auto pots. Group names/counts stay as authored.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Game, Team, TournamentEntry, TournamentGame, TournamentGroup, TournamentStage
from backend.seed import reset_database
from backend.sim.tournament_engine import initialize_stage
from backend.tournament_recurrence import build_clone_payload, flatten_entry_config_auto_pots


def _group_names(db, stage) -> list[str]:
    return [group.name for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()]


def _membership(db, stage) -> dict[int, str]:
    groups = {group.id: group.name for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))}
    entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    return {entry.team_id: groups[entry.group_id] for entry in entries if entry.group_id is not None}


def _make_pool_tournament(db, *, name: str, season: int, teams: list[Team], keep_groups: bool = False, pinned: dict[str, list[int]] | None = None):
    group_specs = [{"name": "Group A"}, {"name": "Group B"}]
    if pinned:
        group_specs = [{"name": name, "team_ids": list(ids)} for name, ids in pinned.items()]
    config = {
        "groups": group_specs,
        "games_per_pair": 1,
    }
    if keep_groups:
        config["keep_groups"] = True
    tournament = create_tournament_from_payload(
        db,
        {
            "name": name,
            "type": "international",
            "team_source": "club",
            "season": season,
            "phase": "preseason_phase_i",
            "is_recurring": True,
            "recurrence_years": 1,
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Group Stage",
                    "format": "pool_play",
                    "config": config,
                    "groups": [{"name": spec["name"]} for spec in group_specs],
                    "advancement_rules": [
                        {
                            "from_group": "Group A",
                            "qualifier_type": "top_n",
                            "spots": 1,
                            "to_stage": 2,
                        }
                    ],
                },
                {
                    "stage_number": 2,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"team_count": 2, "seeded": True, "default_games": 1},
                },
            ],
        },
    )
    db.flush()
    stage = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 1,
        )
    )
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
    db.flush()
    return tournament, stage


def test_flatten_entry_config_auto_pots_drops_grouped_nations() -> None:
    """Recurrence helper should flatten last year's nation pots into a flat list."""
    flattened = flatten_entry_config_auto_pots(
        {
            "seeding": {"order": "config_order"},
            "groups": [
                {"name": "Group A", "nation_ids": [1, 2]},
                {"name": "Group B", "nation_ids": [3, 4]},
            ],
        }
    )
    assert flattened is not None
    assert "groups" not in flattened
    assert flattened["nation_ids"] == [1, 2, 3, 4]
    assert flattened["seeding"]["order"] == "config_order"


def test_two_editions_get_different_group_deals_by_default() -> None:
    """A new edition should not reuse last year's auto group membership."""
    reset_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(12)).all())
        assert len(teams) == 12
        first, first_stage = _make_pool_tournament(db, name="Redraw Cup", season=2000, teams=teams)
        initialize_stage(db, first_stage.id)
        db.flush()
        first_map = _membership(db, first_stage)
        assert set(_group_names(db, first_stage)) == {"Group A", "Group B"}
        assert len(first_map) == 12

        payload = build_clone_payload(db, first, season=2001)
        cloned_config = payload["stages"][0]["config"]
        assert cloned_config.get("keep_groups") in (None, False)
        for group in cloned_config.get("groups") or []:
            assert not group.get("team_ids")
        assert "groups" not in (payload.get("entry_config") or {})

        second = create_tournament_from_payload(db, payload)
        db.flush()
        second_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == second.id,
                TournamentStage.stage_number == 1,
            )
        )
        assert second_stage is not None
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=second.id,
                    stage_id=second_stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.flush()
        initialize_stage(db, second_stage.id)
        db.flush()
        second_map = _membership(db, second_stage)
        assert set(_group_names(db, second_stage)) == {"Group A", "Group B"}
        assert second_map != first_map
    finally:
        db.close()


def test_keep_groups_preserves_pots_across_editions() -> None:
    """Keep groups snapshots last edition membership into cloned team_ids."""
    reset_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        first, first_stage = _make_pool_tournament(
            db, name="Sticky Cup", season=2000, teams=teams, keep_groups=True
        )
        initialize_stage(db, first_stage.id)
        db.flush()
        first_map = _membership(db, first_stage)

        payload = build_clone_payload(db, first, season=2001)
        cloned_config = payload["stages"][0]["config"]
        assert cloned_config.get("keep_groups") is True
        cloned_ids = {
            group["name"]: set(group.get("team_ids") or [])
            for group in cloned_config.get("groups") or []
        }
        expected = {"Group A": set(), "Group B": set()}
        for team_id, name in first_map.items():
            expected[name].add(team_id)
        assert cloned_ids == expected

        second = create_tournament_from_payload(db, payload)
        db.flush()
        second_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == second.id,
                TournamentStage.stage_number == 1,
            )
        )
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=second.id,
                    stage_id=second_stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.flush()
        initialize_stage(db, second_stage.id)
        db.flush()
        assert _membership(db, second_stage) == first_map
    finally:
        db.close()


def test_pinned_team_stays_in_authored_group() -> None:
    """config.groups[].team_ids pins stay put while the rest are redrawn."""
    reset_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        pinned_team = teams[0]
        tournament, stage = _make_pool_tournament(
            db,
            name="Pin Cup",
            season=2000,
            teams=teams,
            pinned={"Group A": [pinned_team.id], "Group B": []},
        )
        initialize_stage(db, stage.id)
        db.flush()
        membership = _membership(db, stage)
        assert membership[pinned_team.id] == "Group A"
        assert set(membership.values()) == {"Group A", "Group B"}
        assert set(_group_names(db, stage)) == {"Group A", "Group B"}
    finally:
        db.close()


def test_no_reshuffle_after_group_game_is_final() -> None:
    """Once any group game is complete, group membership stays put."""
    reset_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament, stage = _make_pool_tournament(db, name="Freeze Cup", season=2000, teams=teams)
        initialize_stage(db, stage.id)
        db.flush()
        before = _membership(db, stage)
        group_a = db.scalar(
            select(TournamentGroup).where(TournamentGroup.stage_id == stage.id, TournamentGroup.name == "Group A")
        )
        a_teams = [team_id for team_id, name in before.items() if name == "Group A"]
        game = Game(
            league_id=None,
            tournament_id=tournament.id,
            home_team_id=a_teams[0],
            away_team_id=a_teams[1],
            date=date(2000, 6, 1),
            season=2000,
            home_score=4,
            away_score=1,
            status="final",
            game_type="tournament",
        )
        db.add(game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                group_id=group_a.id,
                bracket_slot=None,
                game_id=game.id,
                round_number=1,
                home_team_id=a_teams[0],
                away_team_id=a_teams[1],
            )
        )
        db.flush()
        initialize_stage(db, stage.id)
        db.flush()
        assert _membership(db, stage) == before
        assert set(_group_names(db, stage)) == {"Group A", "Group B"}
    finally:
        db.close()


def test_swiss_rerandomizes_unless_keep_groups() -> None:
    """Swiss stages use the same redraw / Keep groups rules as pool play."""
    reset_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Swiss Redraw",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_i",
                "is_recurring": True,
                "recurrence_years": 1,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Swiss",
                        "format": "swiss",
                        "config": {
                            "groups": [{"name": "Swiss A"}, {"name": "Swiss B"}],
                            "rounds": 3,
                        },
                        "groups": [{"name": "Swiss A"}, {"name": "Swiss B"}],
                    }
                ],
            },
        )
        db.flush()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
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
        db.flush()
        initialize_stage(db, stage.id)
        db.flush()
        first_map = _membership(db, stage)
        payload = build_clone_payload(db, tournament, season=2001)
        for group in payload["stages"][0]["config"].get("groups") or []:
            assert not group.get("team_ids")
        assert set(first_map.values()) == {"Swiss A", "Swiss B"}
    finally:
        db.close()
