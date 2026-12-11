"""FILE GUIDE
Slim tournament detail payloads: default GET /api/tournaments/{id} omits full
game trees; ?include_games=1 restores them. In-memory cache invalidates on write.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Nation, TournamentStage
from backend.creation import create_tournament_from_payload
from backend.seed import seed_database
from backend.serializers import tournament_stage_payload
from backend.tournament_detail_cache import (
    clear_tournament_detail_cache,
    get_tournament_detail,
    invalidate_tournament_detail,
    set_tournament_detail,
)


client = TestClient(app)


def setup_function() -> None:
    clear_tournament_detail_cache()


def test_tournament_stage_payload_can_omit_games() -> None:
    """include_games=False keeps standings/entries but clears game arrays."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(4)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Slim Stage Payload Cup",
                "type": "international",
                "season": 2027,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [n.id for n in nations]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pools",
                        "format": "pool_play",
                        "groups": [{"name": "Pool A"}, {"name": "Pool B"}],
                        "config": {"games_per_pair": 1},
                    }
                ],
            },
        )
        db.flush()
        stage = db.scalar(
            select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
        )
        assert stage is not None

        full = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        slim = tournament_stage_payload(db, stage, tournament=tournament, include_games=False)

        assert full["games_included"] is True
        assert slim["games_included"] is False
        assert slim["bracket_games"] == []
        assert all(group["games"] == [] for group in slim["groups"])
        assert "game_count" in slim
        assert "bracket_game_count" in slim
        for group in slim["groups"]:
            assert "game_count" in group
            assert "standings" in group
    finally:
        db.close()


def test_get_tournament_defaults_to_slim_payload() -> None:
    """GET /api/tournaments/{id} omits games unless include_games=1."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Slim Detail API Cup",
                "type": "international",
                "season": 2028,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [n.id for n in nations]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"team_count": 2},
                    }
                ],
            },
        )
        db.commit()
        tournament_id = tournament.id
    finally:
        db.close()

    slim = client.get(f"/api/tournaments/{tournament_id}")
    assert slim.status_code == 200, slim.text
    slim_body = slim.json()
    assert slim_body.get("games_included") is False
    assert slim_body["stages"]
    assert slim_body["stages"][0]["games_included"] is False
    assert slim_body["stages"][0]["bracket_games"] == []

    full = client.get(f"/api/tournaments/{tournament_id}?include_games=1")
    assert full.status_code == 200
    full_body = full.json()
    assert full_body.get("games_included") is True
    assert full_body["stages"][0]["games_included"] is True


def test_tournament_detail_cache_round_trip_and_invalidate() -> None:
    """In-memory cache stores copies and drops them on invalidate."""
    clear_tournament_detail_cache()
    payload = {"id": 99, "stages": [{"bracket_games": [{"id": 1}]}]}
    set_tournament_detail(99, include_games=False, payload=payload)
    cached = get_tournament_detail(99, include_games=False)
    assert cached == payload
    cached["stages"][0]["bracket_games"].append({"id": 2})
    assert get_tournament_detail(99, include_games=False) == payload

    invalidate_tournament_detail(99)
    assert get_tournament_detail(99, include_games=False) is None
