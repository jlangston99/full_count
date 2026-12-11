"""Endpoint query-count and payload-size smoke checks for hot navigation paths."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.database import engine
from backend.main import app
from backend.perf import count_queries
from backend.seed import seed_database


client = TestClient(app)


def setup_module() -> None:
    seed_database()


def _get(path: str) -> tuple[object, int, int]:
    with count_queries(engine) as counter:
        response = client.get(path)
    assert response.status_code == 200, path
    payload = response.json()
    size = len(json.dumps(payload))
    return payload, counter.statements, size


def test_list_teams_query_count_is_bounded() -> None:
    payload, statements, size = _get("/api/teams")
    assert isinstance(payload, list)
    assert len(payload) >= 1
    # One season resolve + leagues + one club record scan — not one scan per team.
    assert statements < 40, statements
    assert size < 2_000_000


def test_list_players_query_count_is_bounded() -> None:
    payload, statements, size = _get("/api/players?limit=50&stat=ops_plus")
    assert isinstance(payload, list)
    assert len(payload) <= 50
    assert statements < 25, statements
    assert size < 1_500_000


def test_team_schedule_preview_is_smaller_than_full() -> None:
    teams = client.get("/api/teams").json()
    team_id = teams[0]["id"]
    preview, preview_statements, preview_size = _get(f"/api/teams/{team_id}/schedule?preview=1")
    full, full_statements, full_size = _get(f"/api/teams/{team_id}/schedule")
    assert len(preview) <= 16
    assert len(full) >= len(preview)
    assert preview_size <= full_size
    assert preview_statements <= full_statements + 5


def test_team_roster_avoids_full_stats_table_scan() -> None:
    teams = client.get("/api/teams").json()
    team_id = teams[0]["id"]
    payload, statements, _size = _get(f"/api/teams/{team_id}/roster")
    assert isinstance(payload, list)
    assert statements < 20, statements


def test_team_picker_is_cheaper_than_full_list() -> None:
    picker, picker_statements, picker_size = _get("/api/teams/picker")
    full, full_statements, full_size = _get("/api/teams")
    assert isinstance(picker, list) and isinstance(full, list)
    assert picker_statements <= full_statements
    assert picker_size <= full_size
    assert picker
    assert "ballparks" not in picker[0]
    assert "abbreviation" in picker[0]
    assert "logo_path" in picker[0]


def test_tournament_detail_default_is_smaller_than_full_games() -> None:
    """Slim tournament detail omits game trees; full flag restores them."""
    tournaments = client.get("/api/tournaments").json()
    if not tournaments:
        return
    tournament_id = tournaments[0]["id"]
    slim, _slim_statements, slim_size = _get(f"/api/tournaments/{tournament_id}")
    full, _full_statements, full_size = _get(f"/api/tournaments/{tournament_id}?include_games=1")
    assert slim.get("games_included") is False
    assert full.get("games_included") is True
    for stage in slim.get("stages") or []:
        assert stage.get("bracket_games") == []
        for group in stage.get("groups") or []:
            assert group.get("games") == []
    full_game_rows = 0
    for stage in full.get("stages") or []:
        full_game_rows += len(stage.get("bracket_games") or [])
        for group in stage.get("groups") or []:
            full_game_rows += len(group.get("games") or [])
    if full_game_rows:
        assert slim_size < full_size
    else:
        # Extra count fields can make empty slim slightly larger than empty full.
        assert slim_size <= full_size + 2_000


def test_league_hub_returns_composite_payload() -> None:
    leagues = client.get("/api/leagues").json()
    league_id = leagues[0]["id"]
    payload, statements, _size = _get(f"/api/leagues/{league_id}/hub")
    assert "league" in payload
    assert "standings" in payload
    assert "stats" in payload
    assert "schedule" in payload
    assert "divisions" in payload
    assert "relegation_rules" in payload
    assert statements < 120, statements
