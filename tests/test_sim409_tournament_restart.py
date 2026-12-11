"""SIM-409: full-edition tournament Restart keeps structure and clears results."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified
from datetime import date

from backend.creation import create_tournament_from_payload, restart_tournament
from backend.database import SessionLocal
from backend.main import app
from backend.models import (
    CurrentSeasonState,
    Game,
    Player,
    PlayerMilestone,
    QualifierSpot,
    Team,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
)
from backend.seed import seed_database
from backend.sim.tournament_engine import (
    initialize_stage,
    simulate_bracket_round,
    simulate_pool_stage,
)


def _club_teams(db, count: int) -> list[Team]:
    teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(count)).all())
    assert len(teams) == count
    return teams


def _seed_stage_entries(db, tournament_id: int, stage_id: int, teams: list[Team]) -> None:
    for seed, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament_id,
                stage_id=stage_id,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.flush()


def test_restart_single_elim_clears_games_keeps_seeds_and_can_resim() -> None:
    """Bracket format: partial play + restart → no games, pending stage, sim works again."""
    seed_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 4)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-409 Restart Bracket",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Four",
                        "format": "single_elim",
                        "config": {
                            "team_count": 4,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": False,
                            },
                        },
                        "groups": [],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        _seed_stage_entries(db, tournament.id, stage.id, teams)
        db.commit()

        initialize_stage(db, stage.id)
        db.commit()
        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)

        game_count_before = (
            db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage.id).limit(1)) is not None
        )
        assert game_count_before
        seeds_before = {
            entry.team_id: entry.seed
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        }
        assert len(seeds_before) == 4

        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.season = 2006
        state.phase_day = 2149
        state.season_progress_day = 2149
        state.current_date = date(2006, 12, 31)
        db.commit()

        restart_tournament(db, tournament.id)
        db.commit()
        db.refresh(tournament)
        db.refresh(stage)

        assert tournament.status == "upcoming"
        assert stage.status == "pending"
        assert stage.current_bracket_round is None
        config = stage.config or {}
        assert "series_wins" not in config
        assert "slot_meta" not in config
        assert (
            db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage.id).limit(1)) is None
        )
        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        )
        assert len(entries) == 4
        assert {entry.team_id: entry.seed for entry in entries} == seeds_before
        assert all(entry.status == "active" for entry in entries)
        db.refresh(state)
        assert state.season == 2000
        assert state.phase_day == 1
        assert state.season_progress_day == 0
        assert state.current_date == date(2000, 1, 1)

        initialize_stage(db, stage.id)
        payload = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert payload is not None
        assert (
            db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage.id).limit(1)) is not None
        )
    finally:
        db.close()


def test_restart_pool_play_clears_progress_and_later_stage_entries() -> None:
    """Pool format: sim pool + advance entries, restart → stage 1 field kept, stage 2 cleared."""
    seed_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 4)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-409 Restart Pool",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Group Stage",
                        "format": "pool_play",
                        "config": {
                            "team_count": 4,
                            "groups": [{"name": "Pool A"}],
                        },
                        "groups": [{"name": "Pool A"}],
                        "advancement_rules": [
                            {"qualifier_type": "top_n", "spots": 2, "to_stage": 2},
                        ],
                    },
                    {
                        "stage_number": 2,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {
                            "team_count": 2,
                            "default_games": 1,
                        },
                        "groups": [],
                        "advancement_rules": [],
                    },
                ],
            },
        )
        db.commit()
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
        assert stage1 is not None and stage2 is not None
        _seed_stage_entries(db, tournament.id, stage1.id, teams)
        db.commit()

        initialize_stage(db, stage1.id)
        db.commit()
        for _ in range(8):
            db.refresh(stage1)
            if stage1.status == "complete":
                break
            simulate_pool_stage(db, stage1.id, write_logs=False)
            db.commit()
        db.refresh(stage1)
        assert stage1.status == "complete"

        stage2_entries_before = (
            db.scalar(
                select(TournamentEntry.id).where(TournamentEntry.stage_id == stage2.id).limit(1)
            )
            is not None
        )
        assert stage2_entries_before
        stage1_seeds = {
            entry.team_id: entry.seed
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage1.id)).all()
        }

        # Mark outbound berth filled so restart must clear the assignment.
        spot = QualifierSpot(
            target_season=2001,
            source_tournament_id=tournament.id,
            qualifier_type="tournament_winner",
            spots=1,
            assigned_team_id=teams[0].id,
            status="confirmed",
            fill_state="in",
        )
        db.add(spot)
        tournament.status = "complete"
        db.commit()
        spot_id = spot.id

        restart_tournament(db, tournament.id)
        db.commit()
        db.refresh(tournament)
        db.refresh(stage1)
        db.refresh(stage2)

        assert tournament.status == "upcoming"
        assert stage1.status == "pending"
        assert stage2.status == "pending"
        assert (
            db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage1.id).limit(1))
            is None
        )
        stage1_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage1.id)).all()
        )
        assert {entry.team_id: entry.seed for entry in stage1_entries} == stage1_seeds
        assert all(entry.status == "active" for entry in stage1_entries)
        assert (
            db.scalar(select(TournamentEntry.id).where(TournamentEntry.stage_id == stage2.id).limit(1))
            is None
        )

        cleared = db.get(QualifierSpot, spot_id)
        assert cleared is not None
        assert cleared.assigned_team_id is None
        assert cleared.status == "pending"
        assert cleared.fill_state == "pending"

        # Structure kept: both stages + can sim pool again.
        assert db.get(Tournament, tournament.id) is not None
        initialize_stage(db, stage1.id)
        simulate_pool_stage(db, stage1.id, write_logs=False)
        db.commit()
        db.refresh(stage1)
        assert stage1.status in {"in_progress", "complete"}
        assert (
            db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage1.id).limit(1))
            is not None
        )
    finally:
        db.close()


def test_restart_endpoint_returns_slim_payload_and_delete_still_removes() -> None:
    """API: POST restart is distinct from DELETE; delete still fully removes."""
    seed_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 4)
        # Avoid SIM-* / Test * names — those are filtered from tournament GET APIs.
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Restart Cup Edition",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "single_elim",
                        "config": {"team_count": 4, "default_games": 1},
                        "groups": [],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        _seed_stage_entries(db, tournament.id, stage.id, teams)
        db.commit()
        initialize_stage(db, stage.id)
        simulate_bracket_round(db, stage.id, write_logs=False)
        # Inject runtime state so restart must strip it.
        config = dict(stage.config or {})
        config["series_wins"] = {"R1-M1": {"1": 1, "2": 0}}
        stage.config = config
        flag_modified(stage, "config")
        tournament.status = "in_progress"
        db.commit()
        tournament_id = tournament.id
    finally:
        db.close()

    client = TestClient(app)
    # Same verb/path/body the Tournament.jsx Restart button uses via postJson.
    restarted = client.post(
        f"/api/tournaments/{tournament_id}/restart",
        json={},
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    assert restarted.status_code == 200, restarted.text
    body = restarted.json()
    assert body["id"] == tournament_id
    assert body["status"] == "upcoming"
    assert body["name"] == "Restart Cup Edition"

    detail = client.get(f"/api/tournaments/{tournament_id}?include_games=1")
    assert detail.status_code == 200
    stages = detail.json()["stages"]
    assert len(stages) == 1
    assert stages[0]["status"] == "pending"
    # Serializer may still emit empty bracket placeholders; no linked games remain.
    assert int(stages[0].get("bracket_game_count") or 0) == 0
    for slot in stages[0].get("bracket_games") or []:
        assert not slot.get("games")

    db = SessionLocal()
    try:
        stage_id = stages[0]["id"]
        assert (
            db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage_id).limit(1))
            is None
        )
    finally:
        db.close()

    deleted = client.delete(f"/api/tournaments/{tournament_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted_id"] == tournament_id
    assert client.get(f"/api/tournaments/{tournament_id}").status_code == 404


def test_restart_clears_games_with_player_milestone_fk() -> None:
    """SIM-409 UAT: Restart must not FK-fail when player_milestones.game_id points at purged games."""
    seed_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 4)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-409 Restart Milestone FK",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Four",
                        "format": "single_elim",
                        "config": {
                            "team_count": 4,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": False,
                            },
                        },
                        "groups": [],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        _seed_stage_entries(db, tournament.id, stage.id, teams)
        db.commit()
        initialize_stage(db, stage.id)
        simulate_bracket_round(db, stage.id, write_logs=True)
        db.commit()

        game = db.scalar(
            select(Game)
            .join(TournamentGame, TournamentGame.game_id == Game.id)
            .where(TournamentGame.stage_id == stage.id)
            .limit(1)
        )
        assert game is not None
        player = db.scalar(select(Player).limit(1))
        assert player is not None
        db.add(
            PlayerMilestone(
                dedupe_key=f"sim409-restart-fk:{game.id}:{player.id}",
                player_id=player.id,
                milestone_type="test_restart_fk",
                season=2000,
                game_id=game.id,
                team_id=game.home_team_id,
                payload={},
            )
        )
        db.commit()
        tournament_id = tournament.id
        game_id = game.id
        milestone_id = db.scalar(
            select(PlayerMilestone.id).where(PlayerMilestone.game_id == game_id)
        )
        assert milestone_id is not None

        restart_tournament(db, tournament_id)
        db.commit()
        db.expire_all()

        assert db.get(Game, game_id) is None
        milestone = db.get(PlayerMilestone, milestone_id)
        assert milestone is not None
        assert milestone.game_id is None
        assert (
            db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage.id).limit(1))
            is None
        )
    finally:
        db.close()


def test_restart_route_registered_in_openapi_ui_contract() -> None:
    """OpenAPI must expose POST /api/tournaments/{id}/restart (UI postJson path)."""
    schema = app.openapi()
    path = "/api/tournaments/{tournament_id}/restart"
    assert path in schema["paths"], f"missing {path} in OpenAPI — stale or unregistered router"
    assert "post" in schema["paths"][path]


def test_unknown_tournament_api_post_is_404_not_spa_405() -> None:
    """Unmatched /api/* POSTs must 404, not 405 from the SPA GET catch-all."""
    client = TestClient(app)
    response = client.post(
        "/api/tournaments/1/definitely-not-a-real-endpoint",
        json={},
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    assert response.status_code == 404, response.text
    assert response.status_code != 405
