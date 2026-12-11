"""SIM-329: clone drafts prefill Create League / Create Tournament and POST assigns a new id."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.main import app
from backend.models import (
    CurrentSeasonState,
    Player,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
)
from backend.seed import reset_database


client = TestClient(app)


def setup_module() -> None:
    reset_database()


def _clock_season() -> int:
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        return int(state.season)


def test_league_clone_template_defaults_to_placeholders_and_post_assigns_new_id() -> None:
    leagues = client.get("/api/leagues").json()
    source = next(row for row in leagues if int(row.get("team_count") or 0) >= 2)
    source_id = source["id"]
    detail = client.get(f"/api/leagues/{source_id}").json()
    source_team_ids = {team["id"] for team in detail["teams"]}

    template = client.get(f"/api/leagues/{source_id}/clone-template")
    assert template.status_code == 200, template.text
    body = template.json()
    assert body["name"] == detail["name"]
    assert body["abbreviation"] == detail["abbreviation"]
    assert body["region"] == detail["region"]
    assert "id" not in body
    assert "standings" not in body
    assert body["schedule"]["config_type"]
    assert body["subleagues"]
    assert len(body["teams"]) == detail["team_count"]
    assert all(team.get("name") == "" for team in body["teams"])
    assert all("id" not in team for team in body["teams"])
    assert any(team.get("division") for team in body["teams"])

    copied = client.get(f"/api/leagues/{source_id}/clone-template", params={"copy_clubs": "1"})
    assert copied.status_code == 200, copied.text
    copied_body = copied.json()
    assert {team["name"] for team in copied_body["teams"]} == {team["name"] for team in detail["teams"]}
    assert all("id" not in team for team in copied_body["teams"])

    payload = dict(copied_body)
    payload["name"] = "SIM329 Clone League"
    payload["abbreviation"] = "S329"
    created = client.post("/api/leagues", json=payload)
    assert created.status_code == 200, created.text
    new_id = created.json()["id"]
    assert new_id != source_id

    new_detail = client.get(f"/api/leagues/{new_id}").json()
    source_after = client.get(f"/api/leagues/{source_id}").json()
    assert source_after["name"] == detail["name"]
    assert {team["id"] for team in source_after["teams"]} == source_team_ids
    new_team_ids = {team["id"] for team in new_detail["teams"]}
    assert new_team_ids
    assert new_team_ids.isdisjoint(source_team_ids)
    assert {team["name"] for team in new_detail["teams"]} == {team["name"] for team in detail["teams"]}

    with SessionLocal() as db:
        source_players = int(
            db.scalar(select(func.count(Player.id)).where(Player.team_id.in_(source_team_ids))) or 0
        )
        new_players = int(
            db.scalar(select(func.count(Player.id)).where(Player.team_id.in_(new_team_ids))) or 0
        )
    assert new_players == 0
    assert source_players > 0

    blank = dict(body)
    blank["name"] = "SIM329 Placeholder League"
    blank["abbreviation"] = "S329P"
    blank_created = client.post("/api/leagues", json=blank)
    assert blank_created.status_code == 200, blank_created.text
    blank_id = blank_created.json()["id"]
    blank_detail = client.get(f"/api/leagues/{blank_id}").json()
    assert blank_detail["team_count"] == 0
    assert client.get(f"/api/leagues/{source_id}").json()["team_count"] == detail["team_count"]


def test_tournament_clone_template_is_a_new_season_on_a_new_id() -> None:
    listed = client.get("/api/tournaments").json()
    source = None
    for row in listed:
        detail = client.get(f"/api/tournaments/{row['id']}")
        if detail.status_code != 200:
            continue
        payload = detail.json()
        if payload.get("stages"):
            source = payload
            break
    assert source is not None
    source_id = source["id"]

    def _game_count(db, tournament_id: int) -> int:
        return int(
            db.scalar(
                select(func.count(TournamentGame.id))
                .join(TournamentStage, TournamentGame.stage_id == TournamentStage.id)
                .where(TournamentStage.tournament_id == tournament_id)
            )
            or 0
        )

    with SessionLocal() as db:
        source_games = _game_count(db, source_id)
        source_entries = int(
            db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.tournament_id == source_id)) or 0
        )

    template = client.get(f"/api/tournaments/{source_id}/clone-template")
    assert template.status_code == 200, template.text
    body = template.json()
    assert body["season"] == _clock_season()
    assert body["name"] == source["name"]
    assert body["stages"]
    assert "entries" not in body
    assert "games" not in body
    assert "family_key" not in body
    assert body.get("legacy_awarded") in (None, False)
    for stage in body["stages"]:
        config = stage.get("config") or {}
        assert "series_wins" not in config
        assert "me_state" not in config
        for group in config.get("groups") or []:
            assert "team_ids" not in group

    payload = dict(body)
    payload["name"] = "SIM329 Clone Cup"
    payload["abbreviation"] = "S329C"
    payload["season"] = int(body["season"]) + 1
    created = client.post("/api/tournaments", json=payload)
    assert created.status_code == 200, created.text
    new_id = created.json()["id"]
    assert new_id != source_id
    assert created.json()["season"] == int(body["season"]) + 1

    with SessionLocal() as db:
        new_row = db.get(Tournament, new_id)
        assert new_row is not None
        assert new_row.season == int(body["season"]) + 1
        assert _game_count(db, new_id) == 0
        assert int(db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.tournament_id == new_id)) or 0) == 0
        assert _game_count(db, source_id) == source_games
        assert int(db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.tournament_id == source_id)) or 0) == source_entries
        still = db.get(Tournament, source_id)
        assert still is not None
        assert still.name == source["name"]


def test_clone_template_missing_ids_are_404() -> None:
    assert client.get("/api/leagues/999999/clone-template").status_code == 404
    assert client.get("/api/tournaments/999999/clone-template").status_code == 404
